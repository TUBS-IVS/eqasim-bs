"""Regular workplaces of residents whose model day holds no trip to their own workplace (issue #203).

The register of regular locations gives every employed resident with a fixed workplace ONE regular work location,
kept apart from the model day. A resident whose day holds a trip to their own workplace keeps that day location
(``fixed``). Every other eligible resident (``supplement``) is drawn here from the gravity weights of
``data.od.weighted``. The register is a sink: no upstream frame and no existing random stream changes.

Why a residual and not the raw weights. The gravity model states how the WHOLE eligible cohort of a home zone spreads
over the workplace zones. The fixed members already sit in their cells; drawing the supplement persons from the raw
weights would fill those cells a second time. So, per home zone ``o``:

1. ``N_o`` = fixed + supplement persons of ``o``; ``E_od = N_o * w_od / sum_o(w)`` (:func:`expected_destination_counts`,
   with the float64 normalisation of ``synthesis.population.spatial.primary.candidates._normalize_weights``).
2. ``F_od`` = fixed persons ``o -> d``; residual ``R_od = max(E_od - F_od, 0)``.
3. The ``M_o`` supplement persons of ``o`` draw their destinations ``multinomial(M_o, R_o / sum(R_o))``.

No fixed person ever moves: a cell with more fixed members than expected is not corrected but stays visible in the
balance (``overfilled``, ``signed_difference > 0``). Fixed members on a cell without an OD row with a positive weight,
or of a home zone without OD rows, count in ``F`` and in the balance all the same, but lower no residual. Their share
among the fixed persons with a home zone is a fallback rate (CLAUDE.md "Fallback transparency"): logged always,
warned above ``MAX_FIXED_OFF_OD_SHARE``, and from ``FIXED_OFF_OD_RAISE_SHARE`` on it raises, because so many fixed
persons off the OD cells mean that the zone ids of the day locations and of the OD do not match. A business-only visitor (a work-related day location
that is not their own workplace) is a ``supplement`` person: that day location never counts in ``F``.

Why the persons already present count inside the destination. The location weights (``employees``) describe all
workers of a building, not only the supplement persons. The persons already there (fixed residents and in-commuters,
passed in by the caller as ``occupied``) therefore count against them, so that the buildings fill towards their
weight instead of receiving a second, independent share: ``T_d = A_d + added_d``,
``target_b = T_d * employees_b / sum_d(employees)``, ``r_b = max(target_b - A_b, 0)``, and the ``added_d`` persons draw
``multinomial(added_d, r_d / sum(r_d))``.

ASSUMPTION: a supplement person has no observed commute distance (their model day holds no trip to their workplace).
The drawn destinations of a home zone therefore go to its supplement persons in a random order, NOT ranked by
distance as in the primary-location assignment; likewise the drawn buildings of a destination go to its persons in a
random order.

Randomness. One generator per home zone and one per destination zone, seeded with ``random_seed +
REGULAR_WORK_SEED_OFFSET`` and the SHA-256 digest of the key ``origin:<o>`` / ``destination:<d>``, built as the
per-cell generator of ``braunschweig.synthesis.shift_days.exchange``. No global or shared stream is drawn from, so no
existing stream of the pipeline moves. Persons are taken sorted by ``person_id``, destinations and locations sorted
by their ids, so the result does not depend on the row order of any input.

Unresolved persons are a fallback in the sense of CLAUDE.md "Fallback transparency": ``no_home_zone`` (no home zone),
``no_od_support`` (the home zone has no OD row with a positive weight), ``no_candidate_in_destination`` (the drawn
zone holds no workplace with employees). They are counted per home zone in the balance and logged with their rate;
the caller enforces the bound.

``resolution`` names how precise the location is: ``building`` (a building of the building potentials),
``municipality`` (the synthetic centroid of a Gemeinde without buildings, ``fake``) or ``district`` (an external
workplace, ``commune_id`` starting with ``EXTERNAL_PREFIX`` in every zone system, as in
``braunschweig.synthesis.shift_days.places``); see ``braunschweig.locations.work``.
"""
from __future__ import annotations

import hashlib
import logging

import numpy as np
import pandas as pd

from braunschweig.synthesis.shift_days.places import EXTERNAL_PREFIX

logger = logging.getLogger(__name__)

_LOG_TAG = "[regular work allocation]"

#: Added to the pipeline's ``random_seed`` for the draws of this module (own stream; verified unused elsewhere).
REGULAR_WORK_SEED_OFFSET = 90431

FIXED = "fixed"
SUPPLEMENT = "supplement"
STATUSES = (FIXED, SUPPLEMENT)

RESOLUTIONS = ("building", "municipality", "district")
BUILDING, MUNICIPALITY, DISTRICT = RESOLUTIONS

UNRESOLVED_REASONS = ("no_home_zone", "no_od_support", "no_candidate_in_destination")
NO_HOME_ZONE, NO_OD_SUPPORT, NO_CANDIDATE = UNRESOLVED_REASONS

COHORT_COLUMNS = ("person_id", "origin_id", "status", "destination_id")
OD_COLUMNS = ("origin_id", "destination_id", "weight")
OCCUPIED_COLUMNS = ("location_id", "persons")
#: Workplace column that marks an external workplace (value starting with ``EXTERNAL_PREFIX``), in every zone system.
EXTERNAL_COLUMN = "commune_id"
EXPECTED_COLUMNS = ["origin_id", "destination_id", "expected"]
ASSIGNMENT_COLUMNS = ["person_id", "location_id", "destination_id", "resolution", "unresolved_reason"]
BALANCE_COLUMNS = ["origin_id", "destination_id", "expected", "fixed", "added", "signed_difference", "overfilled",
                   "unresolved", "unresolved_reason"]

#: Share of the fixed persons with a home zone whose (origin, destination) is NOT an OD cell with a positive weight,
#: above which the allocation warns. ASSUMPTION (not measured): the gravity OD of ``data.od.weighted`` spans the
#: workplace zones the residents of a home zone reach, so a fixed person off the OD cells is a rare day location
#: outside the modelled relations; a few percent are plausible behaviour, more points to a zone-id or OD-coverage
#: problem. Such persons stay in ``F`` and in the balance, but they lower the residual of no cell; where their zone id
#: only fails to match an OD key, the supplement then over-fills the cell they really sit in.
MAX_FIXED_OFF_OD_SHARE = 0.05
#: Share of fixed persons off the OD cells at and above which the allocation raises: half or more of the fixed
#: persons outside the OD is no behaviour but a mismatch between the zone ids of the day locations and of the OD
#: (e.g. ``"03101"`` against ``"3101"``), which would silently stop the subtraction of the fixed persons.
FIXED_OFF_OD_RAISE_SHARE = 0.5

#: Relative slack of the two "residual covers the draw" invariants: the normalised weights sum to 1 only up to
#: floating-point rounding, so ``sum(R_o)`` may fall short of ``M_o`` by a few ulps of ``N_o`` (likewise ``sum(r_d)``).
_SUM_RELATIVE_TOLERANCE = 1e-9


def _require_columns(frame: pd.DataFrame, columns, what: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError("%s %s lacks the column(s) %s" % (_LOG_TAG, what, missing))


def _normalized(values) -> np.ndarray:
    """float64 probability vector; an all-zero vector is returned unchanged.

    Mirrors ``synthesis.population.spatial.primary.candidates._normalize_weights`` (cast to float64, divide by the
    sum when it is positive), so that the expectation here uses the same per-origin probabilities as the gravity draw
    of the day locations. Copied, not imported: that stage module pulls in geopandas and the synpp token helpers.
    """
    weights = np.asarray(values).astype(np.float64)
    total = weights.sum()
    if total > 0.0:
        weights = weights / total
    return weights


def _keyed_generator(key: str, random_seed: int) -> np.random.Generator:
    """Generator of one origin or destination, built as ``exchange._cell_generator`` with this module's offset."""
    words = np.frombuffer(hashlib.sha256(key.encode("utf-8")).digest()[:16], dtype="<u4")
    return np.random.default_rng([int(random_seed) + REGULAR_WORK_SEED_OFFSET] + [int(word) for word in words])


def _validate_od(od: pd.DataFrame) -> None:
    _require_columns(od, OD_COLUMNS, "the OD frame")
    if od["origin_id"].isna().any() or od["destination_id"].isna().any():
        raise ValueError("%s the OD frame has %d row(s) without an origin or destination"
                         % (_LOG_TAG, int((od["origin_id"].isna() | od["destination_id"].isna()).sum())))
    weight = od["weight"].to_numpy(dtype=np.float64)
    if not np.all(np.isfinite(weight)) or np.any(weight < 0.0):
        raise ValueError("%s every OD weight must be finite and non-negative" % _LOG_TAG)
    duplicated = od.duplicated(["origin_id", "destination_id"])
    if duplicated.any():
        first = od.loc[duplicated, ["origin_id", "destination_id"]].head(3).values.tolist()
        raise ValueError("%s %d OD cell(s) appear twice (first: %s)" % (_LOG_TAG, int(duplicated.sum()), first))


def _expected_counts(cohort_by_origin: pd.Series, od: pd.DataFrame) -> pd.DataFrame:
    """``E_od = N_o * w_od / sum_o(w)`` for every OD row of an origin of ``cohort_by_origin`` (``od`` validated)."""
    frame = od.loc[od["origin_id"].isin(cohort_by_origin.index), ["origin_id", "destination_id", "weight"]]
    frame = frame.sort_values(["origin_id", "destination_id"], kind="mergesort").reset_index(drop=True)
    weight = frame["weight"].to_numpy()
    expected = np.zeros(len(frame), dtype=np.float64)
    # One normalisation per origin, on that origin's weights alone, exactly as the gravity draw normalises them.
    for origin, positions in frame.groupby("origin_id", sort=False).indices.items():
        expected[positions] = float(cohort_by_origin[origin]) * _normalized(weight[positions])
    frame["expected"] = expected
    return frame[EXPECTED_COLUMNS]


def expected_destination_counts(cohort_by_origin: pd.Series, od: pd.DataFrame) -> pd.DataFrame:
    """Expected number of cohort members per OD cell, ``E_od = N_o * w_od / sum_o(w)``.

    Parameters
    ----------
    cohort_by_origin : pandas.Series
        ``N_o``: persons of the whole eligible cohort (fixed + supplement) per home zone, indexed by origin id.
    od : pandas.DataFrame
        ``origin_id, destination_id, weight``: the work frame of ``data.od.weighted`` (``braunschweig.gravity.model``;
        ``weight`` is P(destination | origin), but any non-negative weights work: they are normalised per origin).

    Returns
    -------
    pandas.DataFrame
        ``origin_id, destination_id, expected`` (float64) for every OD row whose origin is in ``cohort_by_origin``,
        sorted by origin and destination. An origin whose weights are all zero gets ``expected = 0`` on its rows; an
        origin without OD rows gets no row.

    Raises
    ------
    ValueError
        On a missing column, a row without origin or destination, a negative or non-finite weight, an OD cell given
        twice, or a cohort count that is missing, negative or given twice for one origin.
    """
    _validate_od(od)
    if cohort_by_origin.index.hasnans or not cohort_by_origin.index.is_unique:
        raise ValueError("%s the cohort counts need one unique, non-null origin id per entry" % _LOG_TAG)
    counts = cohort_by_origin.to_numpy(dtype=np.float64)
    if not np.all(np.isfinite(counts)) or np.any(counts < 0.0):
        raise ValueError("%s every cohort count must be finite and non-negative" % _LOG_TAG)
    return _expected_counts(cohort_by_origin, od)


def _validate_cohort(cohort: pd.DataFrame) -> None:
    _require_columns(cohort, COHORT_COLUMNS, "the cohort")
    if cohort["person_id"].isna().any():
        raise ValueError("%s %d cohort row(s) have no person_id" % (_LOG_TAG, int(cohort["person_id"].isna().sum())))
    duplicated = cohort["person_id"].duplicated()
    if duplicated.any():
        raise ValueError("%s person id(s) %s appear twice in the cohort"
                         % (_LOG_TAG, cohort.loc[duplicated, "person_id"].head(5).tolist()))
    unknown = sorted(set(cohort["status"].dropna().astype(str)) - set(STATUSES))
    if unknown or cohort["status"].isna().any():
        raise ValueError("%s unknown status value(s) %s in the cohort (missing: %d); expected one of %s"
                         % (_LOG_TAG, unknown, int(cohort["status"].isna().sum()), STATUSES))
    no_destination = (cohort["status"] == FIXED) & cohort["destination_id"].isna()
    if no_destination.any():
        raise ValueError("%s %d fixed person(s) have no destination_id (first: %s); a fixed person is placed by the "
                         "zone of their day location" % (_LOG_TAG, int(no_destination.sum()),
                                                        cohort.loc[no_destination, "person_id"].head(3).tolist()))


def _prepare_workplaces(workplaces: pd.DataFrame, occupied: pd.DataFrame, zone_key: str) -> pd.DataFrame:
    """Workplaces sorted by zone and ``location_id``, with ``present`` (persons already there) and ``resolution``.

    Raises on a missing column, a missing or repeated ``location_id``, a workplace without zone or ``fake`` flag,
    a negative or non-finite ``employees``, an ``occupied`` location that is repeated, unknown or has a negative or
    non-finite ``persons``, and on a workplace without any resolution (no building, not ``fake``, not external).
    """
    # ``commune_id`` is required whatever the zone system: the external check reads it, as
    # ``braunschweig.synthesis.shift_days.places`` does; ``zone_key`` only maps the workplaces to the OD zones.
    columns = list(dict.fromkeys(["location_id", zone_key, EXTERNAL_COLUMN, "employees", "building_id", "fake"]))
    _require_columns(workplaces, columns, "the workplaces")
    _require_columns(occupied, OCCUPIED_COLUMNS, "the occupied frame")
    frame = workplaces[columns].copy()
    if frame["location_id"].isna().any() or frame["location_id"].duplicated().any():
        raise ValueError("%s every workplace needs one unique, non-null location_id" % _LOG_TAG)
    if frame[zone_key].isna().any() or frame["fake"].isna().any():
        raise ValueError("%s %d workplace(s) lack the zone %r or the fake flag"
                         % (_LOG_TAG, int((frame[zone_key].isna() | frame["fake"].isna()).sum()), zone_key))
    employees = frame["employees"].to_numpy(dtype=np.float64)
    if not np.all(np.isfinite(employees)) or np.any(employees < 0.0):
        raise ValueError("%s every workplace needs finite, non-negative employees" % _LOG_TAG)

    repeated = occupied["location_id"].duplicated()
    if repeated.any():
        raise ValueError("%s location(s) %s appear twice in the occupied frame"
                         % (_LOG_TAG, occupied.loc[repeated, "location_id"].head(5).tolist()))
    unknown = ~occupied["location_id"].isin(frame["location_id"])
    if unknown.any():
        raise ValueError("%s the occupied frame names location(s) %s that are not in the workplaces; the occupancy and "
                         "the workplaces belong to different runs"
                         % (_LOG_TAG, occupied.loc[unknown, "location_id"].head(5).tolist()))
    persons = occupied["persons"].to_numpy(dtype=np.float64)
    if not np.all(np.isfinite(persons)) or np.any(persons < 0.0):
        raise ValueError("%s every occupied count must be finite and non-negative" % _LOG_TAG)

    frame = frame.sort_values([zone_key, "location_id"], kind="mergesort").reset_index(drop=True)
    frame["present"] = frame["location_id"].map(occupied.set_index("location_id")["persons"]).fillna(0.0).astype(float)

    building = frame["building_id"].notna().to_numpy()
    fake = frame["fake"].astype(bool).to_numpy() & ~building
    external = frame[EXTERNAL_COLUMN].astype(str).str.startswith(EXTERNAL_PREFIX).to_numpy() & ~building & ~fake
    undefined = ~(building | fake | external)
    if undefined.any():
        raise ValueError("%s %d workplace(s) have no building, are no synthetic centroid and lie in no external zone, "
                         "so their resolution is undefined (first: %s); the work candidates must come from the "
                         "building potentials (work_building_potentials true)"
                         % (_LOG_TAG, int(undefined.sum()), frame.loc[undefined, "location_id"].head(3).tolist()))
    resolution = np.empty(len(frame), dtype=object)
    resolution[building] = BUILDING
    resolution[fake] = MUNICIPALITY
    resolution[external] = DISTRICT
    frame["resolution"] = resolution
    return frame


def _count_fixed_on_od(fixed: pd.DataFrame, od: pd.DataFrame) -> tuple[int, int]:
    """Fixed persons with a home zone on an OD cell with a positive weight (primary) and off the OD cells (fallback).

    Only a fixed person on such a cell lowers the residual of their home zone; one off the OD cells (no OD row, a
    zero weight, or a home zone without OD rows) stays in ``F`` and in the balance but leaves the residual untouched.
    Logs nothing; raises when the off-OD share reaches ``FIXED_OFF_OD_RAISE_SHARE`` (a zone-id mismatch).
    """
    supported = od.loc[od["weight"].to_numpy(dtype=np.float64) > 0.0, ["origin_id", "destination_id"]]
    on_od = pd.MultiIndex.from_frame(fixed[["origin_id", "destination_id"]]).isin(
        pd.MultiIndex.from_frame(supported))
    n_on, n_off = int(on_od.sum()), int((~on_od).sum())
    if n_off and n_off / (n_on + n_off) >= FIXED_OFF_OD_RAISE_SHARE:
        first = fixed.loc[~on_od, ["origin_id", "destination_id"]].drop_duplicates().head(3).values.tolist()
        raise ValueError(
            "%s %d of %d fixed person(s) with a home zone (%.1f%%) are off the OD cells (no OD row with a positive "
            "weight for their home and workplace zone; first: %s, OD destinations e.g. %s): the zone ids of the day "
            "locations and of the OD do not match, so the fixed persons would not lower the residual and the "
            "supplement would over-fill their cells" % (_LOG_TAG, n_off, n_on + n_off, _percent(n_off, n_on + n_off),
                                                        first, sorted(map(str, od["destination_id"].unique()))[:3]))
    return n_on, n_off


def _check_cover(residual_sum: float, n_drawn: int, n_scale: float, what: str) -> None:
    if residual_sum < n_drawn - _SUM_RELATIVE_TOLERANCE * max(1.0, n_scale):
        raise AssertionError("%s the residual of %s sums to %.12g, below the %d persons to draw; the residual "
                             "arithmetic is broken" % (_LOG_TAG, what, residual_sum, n_drawn))


def allocate_regular_work(cohort: pd.DataFrame, od: pd.DataFrame, workplaces: pd.DataFrame, occupied: pd.DataFrame, *,
                          zone_key: str, random_seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Draw the regular workplace of every supplement person and balance the result against the gravity expectation.

    Parameters
    ----------
    cohort : pandas.DataFrame
        ``person_id, origin_id, status, destination_id``: one row per employed resident with a fixed workplace.
        ``status`` is ``fixed`` (trip to the own workplace on the model day) or ``supplement``; ``destination_id`` is
        the zone of the day location of a fixed person (required) and is ignored for a supplement person (a
        business-only visitor may carry the zone of the visited site); ``origin_id`` is null without a home zone.
    od : pandas.DataFrame
        ``origin_id, destination_id, weight``: the work frame of ``data.od.weighted``.
    workplaces : pandas.DataFrame
        ``location_id, <zone_key>, commune_id, employees, building_id, fake`` of ``synthesis.locations.work``
        (``braunschweig.locations.work``): ``building_id`` nullable (set for a building of the building potentials),
        ``fake`` true for the synthetic centroid of a Gemeinde without buildings.
    occupied : pandas.DataFrame
        ``location_id, persons``: persons already at a location (fixed residents plus in-commuters); a location
        absent here holds nobody.
    zone_key : str
        The zone column of ``workplaces`` that the OD destinations refer to (``commune_id`` or ``taz_id``).
    random_seed : int
        The pipeline seed; the draws use ``random_seed + REGULAR_WORK_SEED_OFFSET`` and the origin / destination key.

    Returns
    -------
    assignments : pandas.DataFrame
        ``person_id, location_id, destination_id, resolution, unresolved_reason``: one row per supplement person,
        sorted by ``person_id``. An unresolved person has no location and no resolution; ``destination_id`` is the
        drawn zone for ``no_candidate_in_destination`` and null otherwise.
    balance : pandas.DataFrame
        ``origin_id, destination_id, expected, fixed, added, signed_difference, overfilled, unresolved,
        unresolved_reason`` with ``signed_difference = fixed + added - expected`` and ``overfilled = fixed >
        expected``: one row per (origin, destination) with a non-zero ``expected``, ``fixed`` or ``added`` (fixed
        persons without a home zone under a null origin), plus per origin and unresolved reason one row with a null
        destination carrying ``unresolved``. Per origin, ``fixed + added + unresolved`` sums to ``N_o``.

    Raises
    ------
    ValueError
        On invalid input (see the validation helpers) and when at least ``FIXED_OFF_OD_RAISE_SHARE`` of the fixed
        persons with a home zone are off the OD cells (a zone-id mismatch); AssertionError if a residual cannot cover
        its draw, which the
        construction rules out.
    """
    _validate_cohort(cohort)
    _validate_od(od)
    candidates = _prepare_workplaces(workplaces, occupied, zone_key)

    cohort = cohort[list(COHORT_COLUMNS)]
    is_fixed = (cohort["status"] == FIXED).to_numpy()
    has_origin = cohort["origin_id"].notna().to_numpy()

    fixed_on_od = _count_fixed_on_od(cohort.loc[is_fixed & has_origin], od)
    n_by_origin = cohort.loc[has_origin].groupby("origin_id").size()
    expected = _expected_counts(n_by_origin, od)
    fixed_cells = (cohort.loc[is_fixed & has_origin].groupby(["origin_id", "destination_id"]).size()
                   .rename("fixed").reset_index())

    # Residual per OD cell, in the (origin, destination) order of ``expected``.
    cells = expected.merge(fixed_cells, on=["origin_id", "destination_id"], how="left")
    cell_expected = cells["expected"].to_numpy()
    residual = np.maximum(cell_expected - cells["fixed"].fillna(0).to_numpy(dtype=np.float64), 0.0)
    cell_destination = cells["destination_id"].to_numpy()
    cells_of_origin = cells.groupby("origin_id", sort=False).indices

    # --- Destination zone of every supplement person with a home zone, one origin at a time.
    supplement = (cohort.loc[~is_fixed & has_origin, ["person_id", "origin_id"]]
                  .sort_values(["origin_id", "person_id"], kind="mergesort").reset_index(drop=True))
    destination = np.full(len(supplement), None, dtype=object)
    reason = np.full(len(supplement), None, dtype=object)
    for origin, persons in supplement.groupby("origin_id", sort=False).indices.items():
        rows = cells_of_origin.get(origin)
        if rows is None or not cell_expected[rows].sum() > 0.0:
            reason[persons] = NO_OD_SUPPORT
            continue
        n_supplement = len(persons)
        # The residual covers the draw: the normalised weights sum to 1, so sum_d E_od = N_o, and
        #   sum_d R_od >= sum_d (E_od - F_od) = N_o - sum_{d in OD} F_od >= N_o - F_o = M_o,
        # where F_o (all fixed members of o, including those on cells without an OD row) is >= the OD part.
        _check_cover(residual[rows].sum(), n_supplement, n_by_origin[origin], "origin %s" % origin)
        rng = _keyed_generator("origin:" + str(origin), random_seed)
        counts = rng.multinomial(n_supplement, _normalized(residual[rows]))
        drawn = np.repeat(cell_destination[rows], counts)
        # ``persons`` are sorted by person_id; the permutation decides who gets which drawn zone.
        destination[persons] = drawn[rng.permutation(n_supplement)]

    # --- Location of every person with a drawn zone, one destination at a time.
    location = np.full(len(supplement), None, dtype=object)
    resolution = np.full(len(supplement), None, dtype=object)
    with_zone = np.flatnonzero(pd.notna(destination))
    to_place = (pd.DataFrame({"position": with_zone, "person_id": supplement["person_id"].to_numpy()[with_zone],
                              "destination_id": destination[with_zone]})
                .sort_values(["destination_id", "person_id"], kind="mergesort").reset_index(drop=True))
    place_position = to_place["position"].to_numpy()
    candidates_of_zone = candidates.groupby(zone_key, sort=False).indices
    employees = candidates["employees"].to_numpy(dtype=np.float64)
    present = candidates["present"].to_numpy(dtype=np.float64)
    location_ids = candidates["location_id"].to_numpy()
    location_resolution = candidates["resolution"].to_numpy()
    for zone, rows in to_place.groupby("destination_id", sort=False).indices.items():
        positions = place_position[rows]  # sorted by person_id
        options = candidates_of_zone.get(zone)
        if options is None or not employees[options].sum() > 0.0:
            reason[positions] = NO_CANDIDATE
            continue
        n_added = len(rows)
        total = present[options].sum() + n_added
        open_weight = np.maximum(total * _normalized(employees[options]) - present[options], 0.0)
        # The open weight covers the draw: sum_b target_b = T_d, so
        #   sum_b r_b >= sum_b (target_b - A_b) = T_d - A_d = added_d.
        _check_cover(open_weight.sum(), n_added, total, "destination %s" % zone)
        rng = _keyed_generator("destination:" + str(zone), random_seed)
        counts = rng.multinomial(n_added, _normalized(open_weight))
        chosen = np.repeat(options, counts)[rng.permutation(n_added)]
        location[positions] = location_ids[chosen]
        resolution[positions] = location_resolution[chosen]

    homeless = cohort.loc[~is_fixed & ~has_origin, "person_id"].to_numpy()
    allocated = pd.DataFrame({
        "person_id": np.concatenate([supplement["person_id"].to_numpy(), homeless]),
        "origin_id": np.concatenate([supplement["origin_id"].to_numpy(), np.full(len(homeless), None, dtype=object)]),
        "location_id": np.concatenate([location, np.full(len(homeless), None, dtype=object)]),
        "destination_id": np.concatenate([destination, np.full(len(homeless), None, dtype=object)]),
        "resolution": np.concatenate([resolution, np.full(len(homeless), None, dtype=object)]),
        "unresolved_reason": np.concatenate([reason, np.full(len(homeless), NO_HOME_ZONE, dtype=object)]),
    })

    balance = _balance(expected, fixed_cells, cohort.loc[is_fixed & ~has_origin], allocated)
    _log_summary(allocated, balance, fixed_on_od)
    assignments = (allocated.sort_values("person_id", kind="mergesort").reset_index(drop=True)[ASSIGNMENT_COLUMNS])
    return assignments, balance


def _balance(expected: pd.DataFrame, fixed_cells: pd.DataFrame, fixed_homeless: pd.DataFrame,
             allocated: pd.DataFrame) -> pd.DataFrame:
    keys = ["origin_id", "destination_id"]
    placed = allocated[allocated["location_id"].notna()]
    added_cells = placed.groupby(keys).size().rename("added").reset_index()
    cells = expected.merge(fixed_cells, on=keys, how="outer").merge(added_cells, on=keys, how="outer")
    # Fixed persons without a home zone have no expectation; they stay visible under a null origin.
    homeless_cells = fixed_homeless.groupby("destination_id").size().rename("fixed").reset_index()
    homeless_cells.insert(0, "origin_id", None)
    cells = pd.concat([cells, homeless_cells], ignore_index=True)
    cells["expected"] = cells["expected"].fillna(0.0).astype(np.float64)
    cells["fixed"] = cells["fixed"].fillna(0).astype(np.int64)
    cells["added"] = cells["added"].fillna(0).astype(np.int64)
    cells = cells[(cells["expected"] != 0.0) | (cells["fixed"] != 0) | (cells["added"] != 0)].copy()
    cells["signed_difference"] = cells["fixed"] + cells["added"] - cells["expected"]
    cells["overfilled"] = cells["fixed"] > cells["expected"]
    cells["unresolved"] = np.int64(0)
    cells["unresolved_reason"] = None

    unresolved = (allocated[allocated["unresolved_reason"].notna()]
                  .groupby(["origin_id", "unresolved_reason"], dropna=False).size().rename("unresolved").reset_index())
    unresolved["destination_id"] = None
    unresolved["expected"] = 0.0
    unresolved["fixed"] = np.int64(0)
    unresolved["added"] = np.int64(0)
    unresolved["signed_difference"] = 0.0
    unresolved["overfilled"] = False
    unresolved["unresolved"] = unresolved["unresolved"].astype(np.int64)

    balance = pd.concat([cells[BALANCE_COLUMNS], unresolved[BALANCE_COLUMNS]], ignore_index=True)
    balance = balance.sort_values(["origin_id", "destination_id", "unresolved_reason"], na_position="last",
                                  kind="mergesort").reset_index(drop=True)
    for column in ("fixed", "added", "unresolved"):
        balance[column] = balance[column].astype(np.int64)
    balance["overfilled"] = balance["overfilled"].astype(bool)
    return balance


def _percent(part: int, whole: int) -> float:
    return 100.0 * part / whole if whole else 0.0


def _log_summary(allocated: pd.DataFrame, balance: pd.DataFrame, fixed_on_od: tuple[int, int]) -> None:
    n_supplement = len(allocated)
    n_assigned = int(allocated["location_id"].notna().sum())
    n_unresolved = n_supplement - n_assigned
    by_reason = allocated["unresolved_reason"].value_counts()
    by_resolution = allocated["resolution"].value_counts()
    # Fixed persons without a home zone have no expectation; they get their own warning below, not an overfill.
    overfilled = balance[balance["overfilled"] & balance["origin_id"].notna()]
    excess = float((overfilled["fixed"] - overfilled["expected"]).sum())
    logger.info(
        "%s supplement %d: assigned %d (%.1f%%), unresolved %d (%.1f%%: no home zone %d, no OD support %d, "
        "no candidate %d); overfilled cells %d (fixed above expectation by %.1f persons in total); "
        "resolution building %d / municipality %d / district %d",
        _LOG_TAG, n_supplement, n_assigned, _percent(n_assigned, n_supplement), n_unresolved,
        _percent(n_unresolved, n_supplement), int(by_reason.get(NO_HOME_ZONE, 0)), int(by_reason.get(NO_OD_SUPPORT, 0)),
        int(by_reason.get(NO_CANDIDATE, 0)), len(overfilled), excess, int(by_resolution.get(BUILDING, 0)),
        int(by_resolution.get(MUNICIPALITY, 0)), int(by_resolution.get(DISTRICT, 0)))
    n_on, n_off = fixed_on_od
    n_fixed = n_on + n_off
    logger.info("%s fixed persons with a home zone %d: on an OD cell %d (%.1f%%), off the OD cells %d (%.1f%%)",
                _LOG_TAG, n_fixed, n_on, _percent(n_on, n_fixed), n_off, _percent(n_off, n_fixed))
    if n_off and n_off / n_fixed > MAX_FIXED_OFF_OD_SHARE:
        logger.warning("%s %d of %d fixed person(s) (%.1f%%, above the bound of %.1f%%) are off the OD cells: they "
                       "stay at their day location but lower the residual of no cell, so where their zone id only "
                       "fails to match an OD key, the supplement over-fills the cell they really sit in; check the "
                       "zone ids and the OD coverage",
                       _LOG_TAG, n_off, n_fixed, _percent(n_off, n_fixed), 100.0 * MAX_FIXED_OFF_OD_SHARE)
    n_fixed_homeless = int(balance.loc[balance["origin_id"].isna(), "fixed"].sum())
    if n_fixed_homeless:
        logger.warning("%s %d fixed person(s) have no home zone: kept at their day location, counted under a null "
                       "origin in the balance without an expectation", _LOG_TAG, n_fixed_homeless)
