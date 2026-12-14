"""Plan-frame builders for cross-cordon in-commuter agents.

Ported from the proven ``feature/cordon-incommuters`` branch (verbatim, region-
neutral): given per-agent times and coordinates they build the resident-schema
trips/activities/locations frames so injected in-commuters concatenate cleanly
with the synthesized residents. They are generic -- the gate-based design simply
passes the GATE coordinates as the "home" point and the gate network-entry time
as ``depart_home_s`` (see ``braunschweig.data.cordon.gate_entry``). Mode + donor
timing helpers are included too.

See ``docs/superpowers/specs/2026-06-05-cross-cordon-external-demand-design.md``.
"""
from __future__ import annotations

import geopandas as gpd
import logging
import numpy as np
import pandas as pd
from shapely.geometry import Point

LOGGER = logging.getLogger(__name__)


def assign_fixed_mode(distance_km, reference, band_of, rng):
    """Fixed travel mode per agent, drawn from the mode distribution of the
    agent's commute-distance band. ``reference`` maps band -> {mode: prob};
    ``band_of(d)`` maps a distance to its band; ``rng`` a numpy Generator.
    Returns a list of modes in input order."""
    out = []
    for d in distance_km:
        dist = reference[band_of(float(d))]
        modes = list(dist.keys())
        probs = np.array([dist[m] for m in modes], dtype=float)
        probs = probs / probs.sum()
        probs[-1] = max(0.0, 1.0 - probs[:-1].sum())   # clamp float residue
        out.append(modes[int(rng.choice(len(modes), p=probs))])
    return out


def assign_fixed_mode_per_agent(distance_km, references, band_of, rng):
    """Fixed travel mode per agent, each drawn from that agent's OWN mode reference.

    Like :func:`assign_fixed_mode`, but ``references`` is a per-agent list of
    ``{band: {mode: prob}}`` dicts (one per agent, in the same order as
    ``distance_km``). Used by the in-commuter synthesis to draw each agent's mode from
    its origin Bundesland's reference. The inner draw logic is identical to
    ``assign_fixed_mode``, so passing a homogeneous list ``[R] * n`` reproduces
    ``assign_fixed_mode(distance_km, R, band_of, rng)`` exactly (same rng consumption,
    agent-sequential). Returns a list of modes in input order.

    Raises ValueError if ``references`` and ``distance_km`` differ in length.
    """
    distance_km = list(distance_km)
    references = list(references)
    if len(references) != len(distance_km):
        raise ValueError(
            f"references length {len(references)} != distance_km length "
            f"{len(distance_km)}")
    out = []
    for d, reference in zip(distance_km, references):
        dist = reference[band_of(float(d))]
        modes = list(dist.keys())
        probs = np.array([dist[m] for m in modes], dtype=float)
        probs = probs / probs.sum()
        probs[-1] = max(0.0, 1.0 - probs[:-1].sum())   # clamp float residue
        out.append(modes[int(rng.choice(len(modes), p=probs))])
    return out


def select_commuter_donors(hts_persons, hts_trips, person_col):
    """HTS persons usable as in-commuter donors: employed AND with a home->work
    trip. Returns the qualifying subset; raises ValueError if none qualify."""
    work_person_ids = set(hts_trips.loc[hts_trips["following_purpose"] == "work", person_col])
    qualifies = hts_persons["employed"] & hts_persons[person_col].isin(work_person_ids)
    donors = hts_persons[qualifies].reset_index(drop=True)
    if donors.empty:
        raise ValueError("no commuter donors: no employed HTS person has a home-to-work trip")
    return donors


def sample_donors(donors, n, rng):
    """Sample ``n`` donor rows WITH REPLACEMENT (commuters far exceed the pool).
    Returns a fresh-indexed DataFrame preserving all donor columns."""
    idx = rng.integers(0, len(donors), size=n)
    return donors.iloc[idx].reset_index(drop=True)


def redraw_times_within_bound(donor_pool, n, rng, times_of, *, bound_s, max_attempts, draw=None):
    """Draw ``n`` donors and re-draw those whose day ends after ``bound_s`` (s).

    ``times_of(donors, positions)`` returns the per-agent time arrays of the donor frame ``donors`` standing for
    the agent ``positions`` (int array); the LAST array is the chain end (return arrival, s). The initial draw is
    ``sample_donors(donor_pool, n, rng)`` (same rng consumption as a plain draw when nothing is late). Late means a
    finite end after ``bound_s``; NaN ends count as fitting (imputation runs later). Late agents are re-sampled
    with ``sample_donors`` for up to ``max_attempts`` rounds; the re-drawn donors REPLACE those agents' rows in the
    returned donor frame, so persons follow the final donor. What is still late afterwards is left unchanged
    (no clamp) and counted ``n_unfit``; the caller moves such days as a whole. ``draw(positions)`` replaces the
    default draw: it returns the fresh-indexed donor rows for the int array ``positions`` (first all agents,
    then each round only the late ones), so a caller can draw per agent instead of from the whole pool.

    Returns ``(donors, times, stats)`` with stats ``{"n", "n_redrawn", "n_attempts_max", "n_unfit"}``.
    """
    if max_attempts < 0:
        raise ValueError(f"redraw_times_within_bound: max_attempts must be >= 0, got {max_attempts}")
    if draw is None:
        def draw_rows(positions):
            return sample_donors(donor_pool, len(positions), rng)
    else:
        def draw_rows(positions):
            rows = draw(positions)
            if len(rows) != len(positions):
                raise ValueError(f"redraw_times_within_bound: draw returned {len(rows)} donor rows for "
                                 f"{len(positions)} agent positions; it must return one row per position")
            return rows
    positions = np.arange(n)
    donors = draw_rows(positions)
    times = [np.asarray(a, dtype=float).copy() for a in times_of(donors, positions)]

    def _late():
        with np.errstate(invalid="ignore"):
            return np.flatnonzero(times[-1] > bound_s)

    late = _late()
    redrawn = np.zeros(n, dtype=bool)
    attempts = 0
    while len(late) and attempts < max_attempts:
        attempts += 1
        fresh = draw_rows(late)
        fresh_times = times_of(fresh, late)
        # Concat + positional take keeps every column's dtype, extension dtypes (categorical, nullable) included
        # (a to_numpy round trip would lose them; both frames come from the same pool, so categories agree).
        combined = pd.concat([donors.reset_index(drop=True), fresh.reset_index(drop=True)], ignore_index=True)
        take = np.arange(n)
        take[late] = n + np.arange(len(late))
        donors = combined.iloc[take].set_axis(donors.index)
        for old, new in zip(times, fresh_times):
            old[late] = np.asarray(new, dtype=float)
        redrawn[late] = True
        late = _late()
    stats = {"n": int(n), "n_redrawn": int(redrawn.sum()), "n_attempts_max": int(attempts),
             "n_unfit": int(len(late))}
    rate = 100.0 * stats["n_redrawn"] / n if n else 0.0
    message = (f"[braunschweig.cordon.plans] in-commuter day bound {bound_s:.0f} s: primary "
               f"{n - stats['n_redrawn']}/{n} fit at the first draw, re-drawn {stats['n_redrawn']} ({rate:.1f}%, "
               f"max attempts used {attempts}/{max_attempts}), still unfit {stats['n_unfit']}")
    if stats["n_unfit"] or rate > 5.0:
        LOGGER.warning(message)
    else:
        LOGGER.info(message)
    return donors, tuple(times), stats


def empty_day_bound(bound_s=None):
    """The ``day_bound`` report of a stage that built no agents (stage off, or zero agents drawn).

    Same keys as the report on the normal path, all counts 0, so a consumer can always read
    ``frames["day_bound"]``; ``bound_s`` is ``None`` when the stage did not resolve its bound (stage off).
    """
    return {"n": 0, "n_redrawn": 0, "n_attempts_max": 0, "n_unfit": 0,
            "bound_s": None if bound_s is None else float(bound_s), "n_days_moved": 0, "n_still_late": 0}


def impute_incommuter_times(depart_home_s, arrive_mid_s, depart_mid_s, arrive_home_s,
                            middle_purpose="work", *, repair_chronology=True):
    """Complete item-nonresponse in donor Home->MIDDLE->Home timings.

    An HTS donor whose return trip is untimed (or whose first/last-trip fallback in
    :func:`extract_activity_times` lands on a NaN-timed trip) leaves ``depart_mid_s``
    (the middle-activity END) -- and rarely the other three -- NaN. The population writer
    then omits the activity ``end_time`` and MATSim's PlanRouter aborts with "undefined
    activity end time" (a non-final activity MUST carry an end time).

    Following :mod:`braunschweig.popsim.missing`, the missing values are imputed from
    positive-duration pools within the SAME subpopulation using a
    FIXED-seed RNG so the fill is deterministic and never consumes from the caller's RNG
    (runs with no missing times stay byte-identical, and downstream income/fleet draws are
    unaffected). Called once in :func:`assemble_incommuter_core_frames` so the trips and
    activities frames share the same completed times. Returns the four completed float
    arrays (seconds since midnight). With ``repair_chronology=True`` (default),
    a home arrival before the REPAIRED middle departure is imputed too; negative
    first departure/middle arrival times are repaired. OFF reproduces the legacy
    arrays and RNG draws. Fully valid inputs are unchanged, including next-day
    arrivals. Pools are computed sequentially and may include previously repaired
    anchors. Repair and duration-pool/fixed-assumption rates are logged.
    """
    dh = np.asarray(depart_home_s, dtype=float).copy()
    am = np.asarray(arrive_mid_s, dtype=float).copy()
    dm = np.asarray(depart_mid_s, dtype=float).copy()
    ah = np.asarray(arrive_home_s, dtype=float).copy()
    if repair_chronology and (any(a.ndim != 1 for a in (dh, am, dm, ah)) or
                              not dh.shape == am.shape == dm.shape == ah.shape):
        raise ValueError("[incommuters] time arrays must be one-dimensional and equally sized")
    n = len(am)
    rng = np.random.RandomState(20260723)  # local + deterministic; does NOT touch caller RNG

    def _sample(pool, k, default, label):
        pool = pool[np.isfinite(pool) & (pool > 0)]
        log = LOGGER.info if pool.size else LOGGER.warning
        log("[incommuters] %s duration imputation: duration pool %d/%d (%.1f%%), "
            "direct fixed assumption %d/%d (%.1f%%); pool may include repaired anchors; "
            "empty-pool assumption %.0f seconds",
            label, int(k) if pool.size else 0, k, 100.0 if pool.size else 0.0,
            0 if pool.size else int(k), k, 0.0 if pool.size else 100.0, default)
        return rng.choice(pool, int(k)) if pool.size else np.full(int(k), float(default))

    def _log_repair(label, mask):
        k = int(mask.sum())
        log = LOGGER.warning if k else LOGGER.info
        log("[incommuters] %s (%s): primary %d/%d (%.1f%%), fallback %d/%d (%.1f%%)",
            label, middle_purpose, n - k, n, 100.0 * (n - k) / max(n, 1),
            k, n, 100.0 * k / max(n, 1))

    default_dur = (8.0 if middle_purpose == "work" else 6.0) * 3600.0
    m = ~np.isfinite(am)                                    # middle start (rare)
    if repair_chronology:
        m |= am < 0
    _log_repair("middle arrival", m)
    if m.any():
        finite_am = am[np.isfinite(am)]
        if repair_chronology:
            finite_am = finite_am[finite_am >= 0]
        if not finite_am.size:
            LOGGER.warning("[incommuters] middle arrival: observed pool 0/%d (0.0%%), "
                           "assumption %d/%d (100.0%%); ASSUMPTION: 08:00",
                           int(m.sum()), int(m.sum()), int(m.sum()))
        am[m] = rng.choice(finite_am, int(m.sum())) if finite_am.size else 8.0 * 3600.0
    m_end = ~(np.isfinite(dm - am) & ((dm - am) > 0))       # middle end (common, router-critical)
    _log_repair("middle departure", m_end)
    if m_end.any():
        dm[m_end] = am[m_end] + _sample(dm - am, m_end.sum(), default_dur, "middle activity")
    m = ~(np.isfinite(dh) & (dh <= am))                    # first-activity (home) end
    if repair_chronology:
        m |= dh < 0
    _log_repair("home departure", m)
    if m.any():
        dh[m] = np.maximum(0.0, am[m] - _sample(am - dh, m.sum(), 3600.0, "outbound"))
    m = ~np.isfinite(ah)                                   # last-activity (home) start
    if repair_chronology:
        m |= ah < dm
    _log_repair("home arrival", m)
    if m.any():
        ah[m] = dm[m] + _sample(ah - dm, m.sum(), 3600.0, "return")
    if repair_chronology and not (
            np.isfinite(np.stack((dh, am, dm, ah))).all() and
            ((0 <= dh) & (dh <= am) & (am < dm) & (dm <= ah)).all()):
        raise ValueError("[incommuters] time repair failed to produce finite chronological plans")
    return dh, am, dm, ah


def build_incommuter_trips(person_ids, depart_home_s, arrive_work_s,
                           depart_work_s, arrive_home_s, middle_purpose="work"):
    """Trips frame for a Home->MIDDLE->Home day (2 trips/agent) in the upstream
    resident trips schema. Times in seconds since midnight. ``mode`` is attached
    by the caller. ``middle_purpose`` is "work" for SvB commuters and "education"
    for students (see :func:`build_incommuter_activities`). Sorted by
    (person_id, trip_index)."""
    person_ids = np.asarray(person_ids)
    n = len(person_ids)
    depart_home_s = np.asarray(depart_home_s, dtype=float)
    arrive_work_s = np.asarray(arrive_work_s, dtype=float)
    depart_work_s = np.asarray(depart_work_s, dtype=float)
    arrive_home_s = np.asarray(arrive_home_s, dtype=float)
    outbound = pd.DataFrame({
        "person_id": person_ids, "trip_index": 0,
        "departure_time": depart_home_s, "arrival_time": arrive_work_s,
        "preceding_purpose": "home", "following_purpose": middle_purpose,
        "is_first_trip": True, "is_last_trip": False,
        "trip_duration": arrive_work_s - depart_home_s,
        "activity_duration": depart_work_s - arrive_work_s,
    })
    inbound = pd.DataFrame({
        "person_id": person_ids, "trip_index": 1,
        "departure_time": depart_work_s, "arrival_time": arrive_home_s,
        "preceding_purpose": middle_purpose, "following_purpose": "home",
        "is_first_trip": False, "is_last_trip": True,
        "trip_duration": arrive_home_s - depart_work_s,
        "activity_duration": np.full(n, np.nan),
    })
    trips = pd.concat([outbound, inbound], ignore_index=True)
    return trips.sort_values(["person_id", "trip_index"]).reset_index(drop=True)


def build_incommuter_activities(person_ids, depart_home_s, arrive_work_s,
                                depart_work_s, arrive_home_s, middle_purpose="work"):
    """Activities frame for a Home->MIDDLE->Home day (3 activities/agent) in the
    upstream resident activities schema. First activity start_time and last
    end_time are NaN (day open/close). ``middle_purpose`` is "work" for SvB
    commuters and "education" for students. Sorted by (person_id, activity_index)."""
    person_ids = np.asarray(person_ids)
    n = len(person_ids)
    depart_home_s = np.asarray(depart_home_s, dtype=float)
    arrive_work_s = np.asarray(arrive_work_s, dtype=float)
    depart_work_s = np.asarray(depart_work_s, dtype=float)
    arrive_home_s = np.asarray(arrive_home_s, dtype=float)
    home_start = pd.DataFrame({
        "person_id": person_ids, "activity_index": 0, "trip_index": 0,
        "purpose": "home", "start_time": np.full(n, np.nan), "end_time": depart_home_s,
        "is_first": True, "is_last": False, "duration": np.full(n, np.nan),
    })
    work = pd.DataFrame({
        "person_id": person_ids, "activity_index": 1, "trip_index": 1,
        "purpose": middle_purpose, "start_time": arrive_work_s, "end_time": depart_work_s,
        "is_first": False, "is_last": False, "duration": depart_work_s - arrive_work_s,
    })
    home_end = pd.DataFrame({
        "person_id": person_ids, "activity_index": 2, "trip_index": -1,
        "purpose": "home", "start_time": arrive_home_s, "end_time": np.full(n, np.nan),
        "is_first": False, "is_last": True, "duration": np.full(n, np.nan),
    })
    acts = pd.concat([home_start, work, home_end], ignore_index=True)
    return acts.sort_values(["person_id", "activity_index"]).reset_index(drop=True)


def build_incommuter_night_frames(person_ids, home_x, home_y, work_x, work_y, work_location_id,
                                  depart_work_morning_s, arrive_home_morning_s, depart_home_evening_s,
                                  arrive_work_evening_s, modes, crs):
    """Trips, activities and locations of a NIGHT day of in-commuters (issue #709): Work -> Home -> Work.

    The residents' form of the night shift day (ADR-0219 decision 13): the day starts at the workplace (the end of
    the previous night), brings the worker home in the morning and ends at the workplace again (the coming night).
    Activities ``work`` (start NaN, end = morning departure), ``home`` (morning arrival to evening departure),
    ``work`` (from the evening arrival, end NaN); trips work -> home (``trip_index`` 0) and home -> work (1), each
    with the agent's mode. Locations: the work point with ``work_location_id`` at the first and the last activity, the
    home point with the home placeholder ``-1`` in between. Same columns and dtypes as the Home -> Work -> Home
    builders (:func:`build_incommuter_trips`, :func:`build_incommuter_activities`,
    :func:`build_incommuter_locations`); times in seconds after midnight, validated chronological (raises otherwise).
    The four time arrays are taken as given: no imputation (the caller builds complete night days).

    Returns dict[trips, activities, locations], each sorted by person and index.
    """
    person_ids = np.asarray(person_ids)
    n = len(person_ids)
    d_m = np.asarray(depart_work_morning_s, dtype=float)
    a_m = np.asarray(arrive_home_morning_s, dtype=float)
    d_e = np.asarray(depart_home_evening_s, dtype=float)
    a_e = np.asarray(arrive_work_evening_s, dtype=float)
    times = np.stack((d_m, a_m, d_e, a_e)) if n else np.zeros((4, 0))
    if not (np.isfinite(times).all() and ((0 <= d_m) & (d_m <= a_m) & (a_m < d_e) & (d_e <= a_e)).all()):
        raise ValueError("[incommuters] a night day needs finite, chronological times: morning departure <= morning "
                         "arrival < evening departure <= evening arrival, from 0 s")
    morning = pd.DataFrame({
        "person_id": person_ids, "trip_index": 0,
        "departure_time": d_m, "arrival_time": a_m,
        "preceding_purpose": "work", "following_purpose": "home",
        "is_first_trip": True, "is_last_trip": False,
        "trip_duration": a_m - d_m,
        "activity_duration": d_e - a_m,
    })
    evening = pd.DataFrame({
        "person_id": person_ids, "trip_index": 1,
        "departure_time": d_e, "arrival_time": a_e,
        "preceding_purpose": "home", "following_purpose": "work",
        "is_first_trip": False, "is_last_trip": True,
        "trip_duration": a_e - d_e,
        "activity_duration": np.full(n, np.nan),
    })
    trips = pd.concat([morning, evening], ignore_index=True)
    trips = trips.sort_values(["person_id", "trip_index"]).reset_index(drop=True)
    trips["mode"] = np.repeat(np.asarray(modes), 2)
    work_start = pd.DataFrame({
        "person_id": person_ids, "activity_index": 0, "trip_index": 0,
        "purpose": "work", "start_time": np.full(n, np.nan), "end_time": d_m,
        "is_first": True, "is_last": False, "duration": np.full(n, np.nan),
    })
    home = pd.DataFrame({
        "person_id": person_ids, "activity_index": 1, "trip_index": 1,
        "purpose": "home", "start_time": a_m, "end_time": d_e,
        "is_first": False, "is_last": False, "duration": d_e - a_m,
    })
    work_end = pd.DataFrame({
        "person_id": person_ids, "activity_index": 2, "trip_index": -1,
        "purpose": "work", "start_time": a_e, "end_time": np.full(n, np.nan),
        "is_first": False, "is_last": True, "duration": np.full(n, np.nan),
    })
    activities = pd.concat([work_start, home, work_end], ignore_index=True)
    activities = activities.sort_values(["person_id", "activity_index"]).reset_index(drop=True)
    home_x, home_y = np.asarray(home_x, dtype=float), np.asarray(home_y, dtype=float)
    work_x, work_y = np.asarray(work_x, dtype=float), np.asarray(work_y, dtype=float)
    work_location_id = list(work_location_id)
    rows = []
    for i, pid in enumerate(person_ids):
        rows.append((pid, 0, work_location_id[i], Point(work_x[i], work_y[i])))
        rows.append((pid, 1, -1, Point(home_x[i], home_y[i])))
        rows.append((pid, 2, work_location_id[i], Point(work_x[i], work_y[i])))
    locations = pd.DataFrame(rows, columns=["person_id", "activity_index", "location_id", "geometry"])
    locations = locations.sort_values(["person_id", "activity_index"]).reset_index(drop=True)
    return {"trips": trips, "activities": activities,
            "locations": gpd.GeoDataFrame(locations, geometry="geometry", crs=crs)}


def straight_line_distance_km(x1, y1, x2, y2):
    """Euclidean distance (metric CRS, metres) in KILOMETRES. Scalars or arrays."""
    dx = np.asarray(x2, dtype=float) - np.asarray(x1, dtype=float)
    dy = np.asarray(y2, dtype=float) - np.asarray(y1, dtype=float)
    return np.sqrt(dx * dx + dy * dy) / 1000.0


def build_incommuter_locations(person_ids, home_x, home_y, work_x, work_y,
                               work_location_id, crs):
    """Per-activity location GeoDataFrame for Home->Work->Home days (3 rows/agent).
    Home activities carry location_id = -1 (eqasim home placeholder) at the home
    (gate) point; work carries the work-pool id. object-dtype location_id matches
    the resident spatial-locations convention. Sorted by (person_id, activity_index)."""
    person_ids = np.asarray(person_ids)
    home_x = np.asarray(home_x, dtype=float)
    home_y = np.asarray(home_y, dtype=float)
    work_x = np.asarray(work_x, dtype=float)
    work_y = np.asarray(work_y, dtype=float)
    work_location_id = list(work_location_id)
    rows = []
    for i, pid in enumerate(person_ids):
        rows.append((pid, 0, -1, Point(home_x[i], home_y[i])))
        rows.append((pid, 1, work_location_id[i], Point(work_x[i], work_y[i])))
        rows.append((pid, 2, -1, Point(home_x[i], home_y[i])))
    frame = pd.DataFrame(rows, columns=["person_id", "activity_index", "location_id", "geometry"])
    frame = frame.sort_values(["person_id", "activity_index"]).reset_index(drop=True)
    return gpd.GeoDataFrame(frame, geometry="geometry", crs=crs)


def extract_activity_times(trips, purpose="work"):
    """Donor Home->PURPOSE->Home timings (seconds since midnight) from HTS ``trips``:
    (depart_home, arrive_mid, depart_mid, arrive_home). Generalises
    ``extract_commute_times`` (purpose='work'); same first/last-trip fallback so
    four anchors are returned. They can be incomplete or unordered and must pass
    through :func:`impute_incommuter_times` before plan-frame construction."""
    t = trips.sort_values("departure_time").reset_index(drop=True)
    outbound = t[(t["preceding_purpose"] == "home") & (t["following_purpose"] == purpose)]
    inbound = t[(t["preceding_purpose"] == purpose) & (t["following_purpose"] == "home")]
    first = t.iloc[0]
    last = t.iloc[-1]
    ob = outbound.iloc[0] if len(outbound) else first
    ib = inbound.iloc[-1] if len(inbound) else last
    return (float(ob["departure_time"]), float(ob["arrival_time"]),
            float(ib["departure_time"]), float(ib["arrival_time"]))


def select_student_donors(hts_persons, hts_trips, person_col):
    """HTS persons usable as student in-commuter donors: studying AND with a
    home->education trip. Mirrors :func:`select_commuter_donors`. Raises
    ValueError if none qualify."""
    edu_person_ids = set(
        hts_trips.loc[hts_trips["following_purpose"] == "education", person_col])
    qualifies = hts_persons["studies"] & hts_persons[person_col].isin(edu_person_ids)
    donors = hts_persons[qualifies].reset_index(drop=True)
    if donors.empty:
        raise ValueError(
            "no student donors: no studying HTS person has a home-to-education trip")
    return donors


def extract_commute_times(trips):
    """Donor Home->Work->Home timings; see :func:`extract_activity_times`."""
    return extract_activity_times(trips, purpose="work")
