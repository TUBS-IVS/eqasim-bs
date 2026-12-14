"""Early, late and night days for commuters from outside (issue #709, ADR-0219 decision 14).

SrV does not survey people who live outside the region. ASSUMPTION (ADR-0219 decision 14): a commuter from outside has
an early or a late day as often as the residents who work at the same kind of place in the same town; with the night
days on (:data:`KEY_NIGHT_DAYS_ENABLED`, owner's decision of 10 December 2026, issue #709) the same holds for a night
day (the class ``evening`` of ``work_time_classes``). This module holds the pure rules; ``resident_class_shares_stage``
counts the residents and ``braunschweig.synthesis.incommuters`` applies the classes. No file-system access, no synpp
dependency.

1. :func:`resident_class_shares`: the share with an early, a late and an evening day per town and place type, each
   pulled towards the share of the place type in the region, ``(n x raw + k x region) / (n + k)`` with ``k`` = prior
   strength (one ``k`` and one region fallback for the three classes).
2. :func:`expected_class_counts` and :func:`allocate_incommuter_classes`: the shares of the cell of an agent's
   workplace are its probabilities; the classes are allocated as ONE whole-number table of early, late and other per
   workplace district (every count its expectation rounded down or up, the counts of a cell add up to its agents, the
   district totals as close to the sums of the probabilities as a table allows), chosen by a seeded minimum-cost flow
   in which an entry with a larger fractional part is rounded up more often. With the night days off, ``evening`` is
   never allocated (ADR-0219 decision 14 as first built); its share stays in ``other``. With them on (``night=True``)
   the table has four columns, ``evening, early, late, other``, built by the same machinery; the probability of an
   evening day is the residents' evening share. With ``site_floor_shares`` the cell also holds the site of the
   workplace, and at a documented shift site the share of ``early`` and of ``late`` (and with the night days of
   ``evening``, from the site's night floor) is at least the floor share of the site (ADR-0225;
   ``site_floors.site_floor_shares``). The shares of a cell may not sum above 1 (raises).
3. :func:`donor_work_stays` and :func:`donor_pools`: a donor belongs to the pool of the class the times it gives the
   plan will have. An early or late donor gives the times of ONE stay entered from home (for the diary's first leg:
   as recorded by MiD ``W_SO1``) and left for home; an ordinary donor gives the four commute times of
   ``plans.extract_commute_times`` only if their work arrival and departure are both observed and classify as
   ``other``. With the night days on, an evening donor is a donor without ANY stay of class early or late (such a
   stay decides the donor first, admissible or not: its pool, a first-leg reason or
   ``shift_stay_not_from_home_to_home``) that today is left out as ``unclosed_stay`` or
   ``evening_stay_closed_after_midnight``, whose LAST stay at the own workplace (``work_time_classes.last_stays``)
   makes the person rule call the day ``evening`` (an arrival in the evening window, open at the end of the diary or
   closed by a readable departure after midnight) and was entered from home; it gives the times of that stay, of
   which the plan uses the arrival only (the night day itself is built in ``braunschweig.synthesis.incommuters``). Every other donor is in no pool
   (:data:`NOT_REPRESENTABLE`), counted by reason.

Fallback transparency: region fallbacks, cells without a prior, agents without a place and the donors that are not
representable are counted and returned (``attrs``) for the stage report; nothing is filled silently. The cells and
agents the floor share raises are counted per class and logged as a rate.
"""
from __future__ import annotations

import itertools
import logging

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from braunschweig.calibration import work_time_classes as _wtc
from braunschweig.data.cordon.plans import extract_commute_times

logger = logging.getLogger(__name__)

INCOMMUTER_CLASSES = ("early", "late", "other")
#: The class of a night day (``work_time_classes``), allocated only with the night days on.
NIGHT_CLASS = "evening"
#: The columns of the whole-number table with the night days on, in this order.
INCOMMUTER_CLASSES_WITH_NIGHT = (NIGHT_CLASS,) + INCOMMUTER_CLASSES
NOT_REPRESENTABLE = "not_representable"

#: Switch of the classes of the commuters from outside (default on; off: one donor pool, no allocation, today's frames
#: plus the column ``work_location_id``).
KEY_ENABLED = "braunschweig.incommuters.shift_days_enabled"
DEFAULT_ENABLED = True
#: Switch of the floor share at the documented shift sites (default on; only read with the classes on; off: the cell
#: of an agent is its district, town and place type, and the classes are the residents' mix alone). ASSUMPTION
#: (ADR-0225): the national sector shares, or the site-specific counts of the site table, hold as a minimum for a
#: single site, here for the commuters from outside as for the residents.
KEY_SITE_FLOOR_SHARES_ENABLED = "braunschweig.incommuters.site_floor_shares_enabled"
DEFAULT_SITE_FLOOR_SHARES_ENABLED = True
#: Switch of the night days of the commuters from outside (default on; only read with the classes on; off: no
#: ``evening`` class, the night donors stay out of every pool, and the frames are those without the switch).
#: ASSUMPTION (owner's decision of 10 December 2026, issue #709): a commuter from outside has a night day as often as
#: the residents at the same kind of place in the same town, at a documented shift site at least the site's night
#: floor share.
KEY_NIGHT_DAYS_ENABLED = "braunschweig.incommuters.night_days_enabled"
DEFAULT_NIGHT_DAYS_ENABLED = True
#: ``k`` of the pull of a town's share towards its place type in the region (persons). ASSUMPTION: a parameter set by
#: ADR-0219 decision 14, not calibrated; default in configs/base_bs.yml.
KEY_SHARE_PRIOR_STRENGTH = "braunschweig.shift_days.resident_share_prior_strength"
DEFAULT_SHARE_PRIOR_STRENGTH = 50.0
#: Smallest Kish effective size of the commute window of the early and the late donor pool. ASSUMPTION: set by
#: ADR-0219 decision 14 because MiD holds far fewer early and late diaries than ordinary ones; the ordinary pool keeps
#: ``braunschweig.incommuters.donor_min_effective_pool``.
KEY_SHIFT_DONOR_MIN_EFFECTIVE_POOL = "braunschweig.incommuters.shift_donor_min_effective_pool"
DEFAULT_SHIFT_DONOR_MIN_EFFECTIVE_POOL = 100.0

#: Offset of the allocation generator from ``random_seed`` (its own stream; the district is part of the key).
ALLOCATION_RNG_OFFSET = 55021
#: ``town`` of the region row of a place type in the shares frame.
REGION_TOWN = "*"
#: ``place_type`` key of an agent whose workplace has no place.
NO_PLACE = ""
#: ``site_id`` of an agent whose workplace is at no documented site (``places.NO_SITE``, repeated here so the pure
#: rules need no import of the places module).
NO_SITE = ""
#: The classes the floor share applies to with the night days off (the night class is then not allocated).
FLOOR_CLASSES = ("early", "late")
#: The classes the floor share applies to with the night days on (``evening`` takes the night floor of the site).
FLOOR_CLASSES_WITH_NIGHT = FLOOR_CLASSES + (NIGHT_CLASS,)

PRIOR_CELL = "cell"
PRIOR_REGION = "region_fallback"
PRIOR_NONE = "no_prior"
PRIOR_NO_PLACE = "no_place"

REASON_CONTRACTED = "contracted_stays"
REASON_NOT_HOME_TO_HOME = "shift_stay_not_from_home_to_home"
REASON_NO_STAY = "no_own_workplace_stay"
REASON_UNCLOSED = "unclosed_stay"
REASON_EVENING_CLOSED_AFTER_MIDNIGHT = "evening_stay_closed_after_midnight"
REASON_UNTIMED_LEG = "untimed_leg_after_arrival"
REASON_UNORDERED = "unordered_commute_times"
REASON_ORDER_DISAGREES = "trip_order_disagrees"
REASON_FIRST_LEG_NOT_FROM_HOME = "first_leg_not_from_home"
REASON_FIRST_LEG_START_UNKNOWN = "first_leg_start_unknown"
REASON_UNREADABLE = "unreadable_work_times"
REASONS = (REASON_CONTRACTED, REASON_NOT_HOME_TO_HOME, REASON_NO_STAY, REASON_UNCLOSED,
           REASON_EVENING_CLOSED_AFTER_MIDNIGHT, REASON_UNTIMED_LEG, REASON_UNORDERED, REASON_ORDER_DISAGREES, REASON_FIRST_LEG_NOT_FROM_HOME, REASON_FIRST_LEG_START_UNKNOWN,
           REASON_UNREADABLE)

#: MiD start situation of the diary's first recorded leg (carried on every leg by ``popsim.trips.build_trip_table``,
#: which keeps all Wege columns). MiD 2023 B1 codeplan, sheet ``Wege``, ``W_SO1`` ("Startort 1. Weg"): 1 zu Hause,
#: 2 anderer Ort, 9 keine Angabe, 701 bei rbW nicht erhoben, 809 ab 2. Weg nicht erhoben, 810 Person hat auch Wege im
#: Ausland (CATI/CAWI). Only 1 is a reported home origin and only 2 a reported other origin; every other value
#: (missing included) leaves the origin unknown. In both of the last cases the trip build's
#: ``preceding_purpose == "home"`` on the first leg is the diary-starts-at-home convention, not a reported origin.
START_SITUATION_COLUMN = "W_SO1"
START_SITUATION_HOME = 1
START_SITUATION_ELSEWHERE = 2

#: Share (0..1) above which a fallback of the classes is logged as a warning: agents on a region row, agents without a
#: prior, agents without a place (each over the agents), donors not representable (over the donors). ASSUMPTION: a
#: parameter set here (default in configs/base_bs.yml), not a measured share. Every agent without a prior
#: or without a place raises.
KEY_FALLBACK_WARN_SHARE = "braunschweig.incommuters.shift_class_fallback_warn_share"
DEFAULT_FALLBACK_WARN_SHARE = 0.25

#: The four times a donor gives the agent's plan (s after midnight), in the order of ``extract_commute_times``.
PLAN_TIME_COLUMNS = ("plan_depart_home_s", "plan_arrive_work_s", "plan_depart_work_s", "plan_arrive_home_s")

#: The columns of the shares frame :func:`expected_class_counts` reads without the night days; with them it also reads
#: :data:`NIGHT_SHARE_COLUMN`. :func:`resident_class_shares` returns both (:data:`RESIDENT_SHARE_COLUMNS`).
SHARE_COLUMNS = ["town", "place_type", "n_residents", "share_early", "share_late"]
NIGHT_SHARE_COLUMN = "share_evening"
RESIDENT_SHARE_COLUMNS = SHARE_COLUMNS + [NIGHT_SHARE_COLUMN]
#: Expectations closer than this to a whole number are that number (n x share in floating point).
_INTEGER_TOLERANCE = 1e-9
_INTEGRALITY_TOLERANCE = 1e-7


def _require(frame: pd.DataFrame, columns, where: str) -> None:
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise KeyError(f"{where}: the frame lacks the column(s) {missing}")


def incommuter_classes(night: bool) -> tuple:
    """The columns of the whole-number table: :data:`INCOMMUTER_CLASSES_WITH_NIGHT` with the night days on, else
    :data:`INCOMMUTER_CLASSES`."""
    return INCOMMUTER_CLASSES_WITH_NIGHT if night else INCOMMUTER_CLASSES


def _share_classes(night: bool) -> tuple:
    """The classes whose share the expectation reads from the shares frame (``other`` is the rest of the cell)."""
    return ("early", "late", NIGHT_CLASS) if night else ("early", "late")


# -- 1. resident shares ----------------------------------------------------------------------------------------


def resident_class_shares(residents: pd.DataFrame, *, prior_strength: float) -> pd.DataFrame:
    """Share with an early, a late and an evening day per town and place type, and per place type in the region.

    Parameters
    ----------
    residents:
        One row per resident with a stay at the own workplace on the reporting day and a workplace with a place:
        ``town, place_type, work_time_class`` (one of ``work_time_classes.CLASSES``).
    prior_strength:
        ``k`` (persons, finite, >= 0).

    Returns
    -------
    pd.DataFrame
        :data:`RESIDENT_SHARE_COLUMNS` (``town, place_type, n_residents, share_early, share_late, share_evening``): one row per
        pair that occurs, each share ``(n x raw + k x region) / (n + k)``, and one raw row per place type with
        ``town == REGION_TOWN``. A place type without a resident at work in the whole region has no row.
    """
    _require(residents, ("town", "place_type", "work_time_class"), "resident_class_shares")
    k = float(prior_strength)
    if not np.isfinite(k) or k < 0:
        raise ValueError(f"resident_class_shares: prior_strength must be finite and >= 0, got {prior_strength}")
    unknown = sorted(set(residents["work_time_class"]) - set(_wtc.CLASSES), key=str)
    if unknown:
        raise ValueError(f"resident_class_shares: unknown work-time class(es) {unknown}")
    if residents[["town", "place_type"]].isna().any().any():
        raise ValueError("resident_class_shares: a resident without town or place type (a broken places join)")
    frame = pd.DataFrame({"town": residents["town"].astype(str).to_numpy(),
                          "place_type": residents["place_type"].astype(str).to_numpy(),
                          "early": (residents["work_time_class"] == "early").to_numpy(dtype=float),
                          "late": (residents["work_time_class"] == "late").to_numpy(dtype=float),
                          NIGHT_CLASS: (residents["work_time_class"] == NIGHT_CLASS).to_numpy(dtype=float)})

    def summary(keys):
        grouped = frame.groupby(keys, sort=True)
        return pd.DataFrame({"n_residents": grouped.size(), "share_early": grouped["early"].mean(),
                             "share_late": grouped["late"].mean(),
                             "share_evening": grouped[NIGHT_CLASS].mean()}).reset_index()

    region = summary(["place_type"])
    pairs = summary(["town", "place_type"]).merge(region, on="place_type", suffixes=("", "_region"))
    n = pairs["n_residents"].to_numpy(dtype=float)
    for cls in ("early", "late", NIGHT_CLASS):
        raw, prior = pairs[f"share_{cls}"].to_numpy(), pairs[f"share_{cls}_region"].to_numpy()
        pairs[f"share_{cls}"] = (n * raw + k * prior) / (n + k)
    region.insert(0, "town", REGION_TOWN)
    out = pd.concat([pairs[RESIDENT_SHARE_COLUMNS], region[RESIDENT_SHARE_COLUMNS]], ignore_index=True)
    out["n_residents"] = out["n_residents"].astype("int64")
    return out


# -- 2. expectations and the joint allocation ------------------------------------------------------------------


def _agent_keys(agents: pd.DataFrame, *, with_site: bool = False) -> pd.DataFrame:
    _require(agents, ("agent_id", "district", "town", "place_type") + (("site_id",) if with_site else ()),
             "incommuter classes")
    if agents["agent_id"].duplicated().any():
        raise ValueError("incommuter classes: agent_id must be unique")
    place = agents["place_type"]
    no_place = place.isna() | (place.astype(str) == NO_PLACE)
    keys = pd.DataFrame({"agent_id": agents["agent_id"].to_numpy(),
                         "district": agents["district"].astype(str).to_numpy(),
                         "town": agents["town"].astype(str).to_numpy(),
                         "place_type": np.where(no_place, NO_PLACE, place.astype(str)).astype(object)})
    if with_site:
        if agents["site_id"].isna().any():
            raise ValueError(f"incommuter classes: site_id is missing for {int(agents['site_id'].isna().sum())} "
                             f"agent(s); an agent at no site has site_id {NO_SITE!r}")
        keys["site_id"] = agents["site_id"].astype(str).to_numpy()
    return keys


def _floor_by_site(site_floor_shares: pd.DataFrame, floor_classes=FLOOR_CLASSES) -> pd.DataFrame:
    """The floor share (fractions of 1) of every class of ``floor_classes`` per site, from ``site_id, shift_class,
    floor_share``.

    Raises ``ValueError`` for a site listed twice per class, a share outside [0, 1] or not finite, a site without a
    row for every class, and the site id :data:`NO_SITE`.
    """
    _require(site_floor_shares, ("site_id", "shift_class", "floor_share"), "expected_class_counts (site_floor_shares)")
    table = site_floor_shares[site_floor_shares["shift_class"].isin(floor_classes)]
    table = table.assign(site_id=table["site_id"].astype(str), floor_share=table["floor_share"].astype(float))
    if table.duplicated(["site_id", "shift_class"]).any():
        raise ValueError("expected_class_counts: site_floor_shares repeats a site and class")
    if (table["site_id"] == NO_SITE).any():
        raise ValueError(f"expected_class_counts: site_floor_shares lists the site id {NO_SITE!r} of workplaces at no site")
    share = table["floor_share"].to_numpy()
    if not (np.isfinite(share).all() and ((share >= 0) & (share <= 1)).all()):
        raise ValueError("expected_class_counts: a floor share is not a finite fraction in [0, 1]")
    by_site = table.pivot(index="site_id", columns="shift_class", values="floor_share").reindex(columns=list(floor_classes))
    if by_site.isna().any().any():
        raise ValueError(f"expected_class_counts: site_floor_shares lacks a floor share for {' or '.join(floor_classes)} "
                         f"at site(s) {sorted(by_site.index[by_site.isna().any(axis=1)])}")
    return by_site


def expected_class_counts(agents: pd.DataFrame, shares: pd.DataFrame, *,
                          site_floor_shares: pd.DataFrame | None = None, night: bool = False) -> pd.DataFrame:
    """Per district (the workplace district) and cell (``town``, ``place_type``): agents, shares and expectations.

    ``agents``: ``agent_id, district, town, place_type`` (``place_type`` missing or :data:`NO_PLACE` for a workplace
    without a place). A cell not in ``shares`` takes the region row of its place type (``region_fallback``); a place
    type without a region row (``no_prior``) and a workplace without a place (``no_place``) have both shares 0.

    ``site_floor_shares`` (``site_id, shift_class, floor_share``; ``site_floors.site_floor_shares``), default
    ``None``: ``agents`` then also carry ``site_id`` (:data:`NO_SITE` at no site) and the cell is (district, town,
    place type, site). In a cell at a site of the table the share of ``early`` and of ``late`` is the higher of the
    share above (the residents' mix, with its region fallback) and the floor share; ``other`` is the rest and a sum
    above 1 raises. Without it the cell, the order and the frame are those of the residents' mix alone.

    Returns ``district, town, place_type, prior, n_agents, share_early, share_late, expected_early, expected_late,
    expected_other`` sorted by district and cell; ``attrs`` count agents: ``n_agents``, ``n_cell``,
    ``n_region_fallback``, ``n_no_prior``, ``n_no_place``. With floor shares the frame has ``site_id`` (before
    ``prior``), ``residents_expected_early``, ``residents_expected_late`` (the expectations of the residents' mix
    alone) and ``floor_share_early``, ``floor_share_late`` (NaN outside the sites of the table); ``share_*`` and
    ``expected_*`` are the values with the floor, and ``attrs["site_floor"]`` holds per class of
    :data:`FLOOR_CLASSES` ``cells_raised``, ``cells_at_floor_sites``, ``agents_raised`` and
    ``agents_at_floor_sites`` (a cell is raised where the floor share is above the residents' share), and
    ``attrs["site_floor_coverage"]``: ``n_agents``, ``agents_at_floor_sites``, ``listed_sites``,
    ``listed_sites_with_agent`` and ``sites_without_agent`` (the listed sites no agent works at; a warning when
    the table is not empty and matches no agent).

    ``night`` (default ``False``: the frame above, the shares frame needs no ``share_evening``): the night days of
    the module docstring. The shares frame then needs ``share_evening`` (with the same region fallback), the frame
    gains ``share_evening`` and ``expected_evening`` (``expected_other`` is the rest after the three classes), with
    floor shares also ``residents_expected_evening`` and ``floor_share_evening`` (the night floor of the site from
    the ``evening`` rows of ``site_floor_shares``, which then must list it), and ``attrs["site_floor"]`` covers the
    classes of :data:`FLOOR_CLASSES_WITH_NIGHT`.
    """
    share_classes = _share_classes(night)
    share_columns = [f"share_{cls}" for cls in share_classes]
    floor_classes = FLOOR_CLASSES_WITH_NIGHT if night else FLOOR_CLASSES
    _require(shares, ["town", "place_type", "n_residents"] + share_columns, "expected_class_counts (shares)")
    with_site = site_floor_shares is not None
    keys = _agent_keys(agents, with_site=with_site)
    cell_keys = ["district", "town", "place_type"] + (["site_id"] if with_site else [])
    shares = shares.assign(town=shares["town"].astype(str), place_type=shares["place_type"].astype(str))
    is_region = shares["town"] == REGION_TOWN
    by_cell = shares[~is_region].set_index(["town", "place_type"])[share_columns]
    by_region = shares[is_region].set_index("place_type")[share_columns]
    if by_cell.index.duplicated().any() or by_region.index.duplicated().any():
        raise ValueError("expected_class_counts: the shares frame repeats a cell or a region row")
    cells = keys.groupby(cell_keys, sort=True).size().rename("n_agents").reset_index()
    cell_rows = dict(zip(by_cell.index, zip(*[by_cell[column] for column in share_columns])))
    region_rows = dict(zip(by_region.index, zip(*[by_region[column] for column in share_columns])))
    priors, values = [], {cls: [] for cls in share_classes}
    for town, place_type in zip(cells["town"], cells["place_type"]):
        if place_type == NO_PLACE:
            prior, row = PRIOR_NO_PLACE, None
        elif (town, place_type) in cell_rows:
            prior, row = PRIOR_CELL, cell_rows[(town, place_type)]
        elif place_type in region_rows:
            prior, row = PRIOR_REGION, region_rows[place_type]
        else:
            prior, row = PRIOR_NONE, None
        priors.append(prior)
        for k, cls in enumerate(share_classes):
            values[cls].append(0.0 if row is None else float(row[k]))
    cells.insert(len(cell_keys), "prior", priors)
    for cls in share_classes:
        cells[f"share_{cls}"] = values[cls]
    n = cells["n_agents"].to_numpy(dtype=float)
    if with_site:
        for cls in share_classes:
            cells[f"residents_expected_{cls}"] = n * cells[f"share_{cls}"].to_numpy()
        floor_stats, floor_coverage = _lift_to_floor_shares(cells, _floor_by_site(site_floor_shares, floor_classes),
                                                            floor_classes)
    bad = cells[share_columns[0]] < 0
    total = cells[share_columns[0]]
    for column in share_columns[1:]:
        bad = bad | (cells[column] < 0)
        total = total + cells[column]
    bad = bad | (total > 1 + 1e-12)
    if bad.any():
        width = len(cell_keys)
        named = [tuple(row[:width]) + tuple(f"{cls} {value:.4f}" for cls, value in zip(share_classes, row[width:]))
                 for row in cells.loc[bad, cell_keys + share_columns].itertuples(index=False)][:5]
        raise ValueError(f"expected_class_counts: shares outside [0, 1] or summing above 1 in {int(bad.sum())} cell(s)"
                         + (" (after the floor shares)" if with_site else "")
                         + f"; first cells ({', '.join(cell_keys)}, shares): {named}")
    rest = n
    for cls in share_classes:
        cells[f"expected_{cls}"] = n * cells[f"share_{cls}"].to_numpy()
        rest = rest - cells[f"expected_{cls}"]
    cells["expected_other"] = np.clip(rest, 0.0, None)
    by_prior = cells.groupby("prior")["n_agents"].sum()
    cells.attrs.update({"n_agents": int(n.sum()), **{
        f"n_{name}": int(by_prior.get(name, 0)) for name in (PRIOR_CELL, PRIOR_REGION, PRIOR_NONE, PRIOR_NO_PLACE)}})
    if with_site:
        cells.attrs["site_floor"] = floor_stats
        cells.attrs["site_floor_coverage"] = floor_coverage
    return cells


def _lift_to_floor_shares(cells: pd.DataFrame, floor: pd.DataFrame, floor_classes=FLOOR_CLASSES) -> tuple:
    """Raise ``share_<class>`` of ``cells`` (in place) for every class of ``floor_classes`` at the sites of ``floor``
    to the floor share where the residents' share is lower; adds ``floor_share_<class>``. Returns ``(stats,
    coverage)``, the two ``attrs`` of :func:`expected_class_counts` (``site_floor``, ``site_floor_coverage``), and logs
    both with their denominators; warns when the table lists sites and no agent works at one of them."""
    at_floor = cells["site_id"].isin(floor.index).to_numpy()
    n = cells["n_agents"].to_numpy(dtype=float)
    stats = {}
    with_agent = sorted(set(cells.loc[at_floor, "site_id"]))
    without_agent = sorted(set(floor.index) - set(with_agent))
    coverage = {"n_agents": int(n.sum()), "agents_at_floor_sites": int(n[at_floor].sum()),
                "listed_sites": int(len(floor)), "listed_sites_with_agent": len(with_agent),
                "sites_without_agent": without_agent}
    for cls in floor_classes:
        floor_share = cells["site_id"].map(floor[cls]).to_numpy(dtype=float)
        residents = cells[f"share_{cls}"].to_numpy()
        raised = at_floor & (floor_share > residents)
        cells[f"floor_share_{cls}"] = floor_share
        cells[f"share_{cls}"] = np.where(raised, floor_share, residents)
        stats[cls] = {"cells_raised": int(raised.sum()), "cells_at_floor_sites": int(at_floor.sum()),
                      "agents_raised": int(n[raised].sum()), "agents_at_floor_sites": int(n[at_floor].sum())}
        logger.info("[incommuter_classes] floor share of the shift sites, %s: raised in %s cells at floor sites and "
                    "for %s agents at floor sites; %s agents of all are at floor sites; %s listed sites have an agent "
                    "(ASSUMPTION: the floor share of the site is a minimum for commuters from outside, ADR-0225)", cls,
                    _ratio(stats[cls]["cells_raised"], stats[cls]["cells_at_floor_sites"]),
                    _ratio(stats[cls]["agents_raised"], stats[cls]["agents_at_floor_sites"]),
                    _ratio(coverage["agents_at_floor_sites"], coverage["n_agents"]),
                    _ratio(coverage["listed_sites_with_agent"], coverage["listed_sites"]))
    if coverage["listed_sites"] and not with_agent:
        logger.warning("[incommuter_classes] none of the %d listed floor sites has an agent: no floor share is applied "
                       "(a small sample, or the places carry none of the sites: check the site ids)",
                       coverage["listed_sites"])
    elif without_agent:
        logger.info("[incommuter_classes] listed floor sites without an agent: %s", without_agent)
    return stats, coverage


def _snap(values: np.ndarray) -> np.ndarray:
    rounded = np.round(values)
    return np.where(np.abs(values - rounded) < _INTEGER_TOLERANCE, rounded, values)


def _district_rng(random_seed: int, district: str) -> np.random.Generator:
    """The allocation generator of one district: keyed by ``random_seed + ALLOCATION_RNG_OFFSET`` and the district."""
    return np.random.default_rng([int(random_seed) + ALLOCATION_RNG_OFFSET, *str(district).encode("utf-8")])


def _solve_table(cost, low, high, rows, totals):
    """The round-up indicator of the cheapest table with row sums ``rows`` and class totals ``totals``, or ``None``.

    A transportation problem with 0/1 bounds: its constraint matrix is totally unimodular, so the vertex the dual
    simplex returns is whole-numbered (asserted).
    """
    free = high > low
    need_rows = rows - low.sum(axis=1)
    need_cols = totals - low.sum(axis=0)
    if (need_rows < 0).any() or (need_cols < 0).any():
        return None
    if (need_rows[~free.any(axis=1)] != 0).any() or (need_cols[~free.any(axis=0)] != 0).any():
        return None
    up = np.zeros(low.shape)
    if not free.any():
        return up
    index = np.argwhere(free)
    row_ids = [r for r in range(low.shape[0]) if free[r].any()]
    col_ids = [c for c in range(low.shape[1]) if free[:, c].any()]
    a_eq = np.zeros((len(row_ids) + len(col_ids), len(index)))
    for j, (r, c) in enumerate(index):
        a_eq[row_ids.index(r), j] = 1.0
        a_eq[len(row_ids) + col_ids.index(c), j] = 1.0
    b_eq = np.concatenate([need_rows[row_ids], need_cols[col_ids]]).astype(float)
    result = linprog(cost[free], A_eq=a_eq, b_eq=b_eq, bounds=(0.0, 1.0), method="highs-ds")
    if result.status == 2:
        return None
    if result.status != 0:
        raise RuntimeError(f"[incommuter_classes] the transportation problem failed: {result.message}")
    if not np.allclose(result.x, np.round(result.x), atol=_INTEGRALITY_TOLERANCE):
        raise RuntimeError("[incommuter_classes] the transportation problem returned a fractional table; the solver "
                           "must return a vertex")
    up[free] = np.round(result.x)
    return up


def _allocate_table(expected: np.ndarray, n_agents: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Whole-number table cells x classes (early, late, other; with the night days evening, early, late, other) of
    one district (see :func:`allocate_incommuter_classes`)."""
    expected = _snap(np.asarray(expected, dtype=float))
    low, high = np.floor(expected), np.ceil(expected)
    sums = _snap(expected.sum(axis=0))
    total = int(n_agents.sum())
    # Drawn first, one per cell and class, so the stream does not depend on which totals turn out feasible.
    draws = rng.exponential(size=expected.shape)
    fraction = expected - low
    cost = np.where(high > low, draws / np.where(fraction > 0, fraction, 1.0), 0.0)
    combos = sorted({combo for combo in itertools.product(*[sorted({np.floor(s), np.ceil(s)}) for s in sums])
                     if int(round(sum(combo))) == total})
    ties = rng.random(len(combos))
    deviation = [round(float(np.abs(np.asarray(combo) - sums).sum()), 9) for combo in combos]
    for position in sorted(range(len(combos)), key=lambda i: (deviation[i], ties[i])):
        up = _solve_table(cost, low, high, n_agents.astype(float), np.asarray(combos[position]))
        if up is not None:
            return (low + up).astype(int)
    raise RuntimeError("[incommuter_classes] no whole-number table meets the rounded district totals; with "
                       "expectations that add up per cell this cannot happen (check the shares)")


def allocate_incommuter_classes(agents: pd.DataFrame, shares: pd.DataFrame, *, random_seed: int,
                                site_floor_shares: pd.DataFrame | None = None, night: bool = False) -> pd.Series:
    """Early, late or other per agent: one whole-number table per district (the caller passes the workplace district), not draws.

    1. Per cell the three expectations ``n x share_early``, ``n x share_late`` and the rest (:func:`expected_class_counts`).
    2. Every count is its expectation rounded down or up (a zero expectation stays 0); the counts of a cell add up to
       its agents, so nobody gets two duties and no cell more shifts than people.
    3. Each class total is its fractional sum rounded down or up, the totals add up to the district's agents, and
       among the combinations for which a table exists the one closest to the fractional sums is taken (ties by the
       seed).
    4. Among those tables a seeded minimum-cost flow picks one: rounding up an entry costs ``E / fractional part``
       with ``E ~ Exp(1)``, so a larger fractional part is rounded up more often and a small cell has its chance.
    5. A seeded shuffle of a cell's agents (sorted by ``agent_id``) decides who gets which class.

    Cells and agents are sorted before any random number is drawn; the generator is keyed by
    ``random_seed + ALLOCATION_RNG_OFFSET`` and the district, so the result does not depend on the input order.
    Guaranteed: district totals exact and within one of their fractional sums; every cell within one of each
    expectation. NOT promised: that a cell meets its expectation on average over seeds (with whole totals it cannot
    in general); the fairness is measured (``attrs["cells"]``) and reported per run.

    ``site_floor_shares`` (default ``None``) is passed to :func:`expected_class_counts`: the cells then also hold the
    site, and the table of a district is built on these cells; without it everything above is as before.

    ``night`` (default ``False``) is passed to :func:`expected_class_counts`: the table then has the four columns of
    :data:`INCOMMUTER_CLASSES_WITH_NIGHT` (one exponential draw per cell and class), and everything above holds for
    them.

    Returns a Series indexed by ``agent_id`` (input order) with values in :data:`INCOMMUTER_CLASSES` (with the night
    days :data:`INCOMMUTER_CLASSES_WITH_NIGHT`); ``attrs["district_report"]`` (district, class, expected,
    allocated), ``attrs["cells"]`` (the expectation frame with the allocated counts) and ``attrs["counts"]`` (the
    prior counts of :func:`expected_class_counts`); with floor shares also ``attrs["site_floor"]`` and
    ``attrs["site_floor_coverage"]`` (the counts of that function).
    """
    classes_of_table = incommuter_classes(night)
    expected_columns = [f"expected_{cls}" for cls in classes_of_table]
    cells = expected_class_counts(agents, shares, site_floor_shares=site_floor_shares, night=night)
    cell_keys = ["district", "town", "place_type"] + (["site_id"] if site_floor_shares is not None else [])
    keys = _agent_keys(agents, with_site=site_floor_shares is not None).sort_values(cell_keys + ["agent_id"],
                                                                                   kind="stable")
    members = {key: group["agent_id"].to_numpy() for key, group in keys.groupby(cell_keys)}
    classes = {}
    allocated = np.zeros((len(cells), len(classes_of_table)), dtype=int)
    report = []
    for district, frame in cells.groupby("district", sort=True):
        rng = _district_rng(random_seed, district)
        table = _allocate_table(frame[expected_columns].to_numpy(), frame["n_agents"].to_numpy(), rng)
        allocated[frame.index.to_numpy()] = table
        for counts, *cell in zip(table, *[frame[column] for column in cell_keys[1:]]):
            ids = members[(district, *cell)]
            shuffled = ids[rng.permutation(len(ids))]
            labels = np.repeat(np.array(classes_of_table, dtype=object), counts)
            classes.update(zip(shuffled, labels))
        for k, cls in enumerate(classes_of_table):
            report.append({"district": district, "class": cls, "expected": float(frame[expected_columns[k]].sum()),
                           "allocated": int(table[:, k].sum())})
    out = pd.Series([classes[a] for a in agents["agent_id"]], index=pd.Index(agents["agent_id"], name="agent_id"),
                    name="incommuter_class", dtype=object)
    cells = cells.copy()
    for k, cls in enumerate(classes_of_table):
        cells[f"allocated_{cls}"] = allocated[:, k]
    out.attrs["district_report"] = pd.DataFrame(report, columns=["district", "class", "expected", "allocated"])
    out.attrs["cells"] = cells
    out.attrs["counts"] = {name: value for name, value in cells.attrs.items()
                           if name not in ("site_floor", "site_floor_coverage")}
    if site_floor_shares is not None:
        out.attrs["site_floor"] = cells.attrs["site_floor"]
        out.attrs["site_floor_coverage"] = cells.attrs["site_floor_coverage"]
    logger.info("[incommuter_classes] %d agents in %d districts: allocated %s; priors: cell %d, region fallback %d, "
                "no prior %d, no place %d", len(out), cells["district"].nunique(),
                out.value_counts().to_dict(), cells.attrs["n_cell"], cells.attrs["n_region_fallback"],
                cells.attrs["n_no_prior"], cells.attrs["n_no_place"])
    return out


#: The class of a finished plan whose work activities lack a time the classification needs (:func:`plan_work_time_classes`).
UNREADABLE_CLASS = "unreadable"


def plan_work_time_classes(activities: pd.DataFrame, person_ids) -> np.ndarray:
    """The work-time class of the FINISHED plan of every person of ``person_ids`` (that order), one rule for the
    in-commuter stage and the analyses that read its plans.

    The person rule (``work_time_classes.classify_persons``) over all work activities of the plan: arrival
    ``start_time``, departure ``end_time`` (s, read as minutes), ``terminal`` = ``is_last``. A work activity needs both
    times, except that the day's first activity may lack its start and the last its end: a night day of a commuter
    from outside (work, home, work) starts and ends at the workplace, so its last work stay is open to the end of the
    day and makes the day ``evening`` when it starts in the evening window. A day with one work activity between two
    home activities gets the class ``classify_stay`` gives that stay. A person with a work activity that lacks
    another time, or without a work activity, is :data:`UNREADABLE_CLASS`.

    ``activities`` needs ``person_id, purpose, start_time, end_time, is_first, is_last`` (the plan schema of
    ``braunschweig.data.cordon.plans``).
    """
    _require(activities, ("person_id", "purpose", "start_time", "end_time", "is_first", "is_last"),
             "plan_work_time_classes")
    work = activities[activities["purpose"] == "work"]
    arrival = work["start_time"].to_numpy(dtype=float)
    departure = work["end_time"].to_numpy(dtype=float)
    is_first = work["is_first"].to_numpy(dtype=bool)
    is_last = work["is_last"].to_numpy(dtype=bool)
    readable = (np.isfinite(arrival) | is_first) & (np.isfinite(departure) | is_last)
    unreadable = set(work["person_id"].to_numpy()[~readable])
    stays = pd.DataFrame({"person_id": work["person_id"].to_numpy(), "arrival_min": arrival / 60.0,
                          "departure_min": departure / 60.0, "terminal": is_last})
    by_rule = _wtc.classify_persons(stays[readable], ["person_id"], log=False)
    found = dict(zip(by_rule["person_id"], by_rule["work_time_class"]))
    return np.array([UNREADABLE_CLASS if pid in unreadable or pid not in found else found[pid]
                     for pid in person_ids], dtype=object)


def fairness_by_cell_size(cells: pd.DataFrame) -> list:
    """Expected against allocated per class, summed over the cells of each size (the measured fairness); the classes
    are those the cells were allocated (``allocated_<class>`` columns)."""
    allocated_classes = [cls for cls in INCOMMUTER_CLASSES_WITH_NIGHT if f"allocated_{cls}" in cells.columns]
    rows = []
    for size, frame in cells.groupby("n_agents", sort=True):
        row = {"cell_size": int(size), "n_cells": int(len(frame))}
        for cls in allocated_classes:
            row[f"expected_{cls}"] = float(frame[f"expected_{cls}"].sum())
            row[f"allocated_{cls}"] = int(frame[f"allocated_{cls}"].sum())
        rows.append(row)
    return rows


# -- 3. donor pools ---------------------------------------------------------------------------------------------


def _require_no_dropped_successor_nor_imputed_time(trips: pd.DataFrame) -> None:
    """Raise unless both markers of the stay rule of the reporting day are complete and False on every donor trip.

    :func:`donor_work_stays` keeps its own stay rule instead of ``work_time_classes.prepare_trip_table`` /
    ``stay_outcomes``: it needs the times of the trips into and out of a stay and where they lead, it keeps a stay
    whose closing leg has no departure time apart (``left_by_untimed_leg``, its own reason) and it reads an arrival
    or a departure alone, where ``stay_outcomes`` needs both clock times of a leg; routing it through that rule would
    move donors between the pools. The two rules agree on these markers only while no donor trip carries one: the
    donors' trip build (``braunschweig.data.hts.mid_donor``, ``trips.build_trip_table`` without the drop rules and
    without the time imputation) leaves both False. A True value means the donor trips come from another build,
    whose dropped legs or imputed times this rule would read as observed, so it raises.
    """
    for column in (_wtc.FOLLOWED_BY_DROPPED_LEG, _wtc.TIME_IMPUTED):
        flags = _wtc._require_complete_bool(trips, column, caller="donor_work_stays")
        if flags.any():
            raise ValueError(
                f"[incommuter_classes] donor_work_stays: {int(flags.sum())} of {len(flags)} donor trips carry "
                f"'{column}' = True; the donor stays read neither marker, so they need donor trips from the trip "
                "build without drop rules and time imputation (braunschweig.data.hts.mid_donor)")


def donor_work_stays(hts_trips: pd.DataFrame, person_col: str) -> pd.DataFrame:
    """One row per stay of a donor at the own workplace.

    A trip with ``to_own_workplace`` opens a stay; the donor's next trip in diary order (``trip_id``, else
    ``departure_time``) closes it when it starts at work; a synthetic return (``is_synthetic_closure``, optional
    column) closes nothing, so that stay has no departure.

    ``entered_from_home``: the entering trip's ``preceding_purpose`` is ``home``, except for a stay entered by the
    donor's first leg in diary order whose :data:`START_SITUATION_COLUMN` is not :data:`START_SITUATION_HOME`: the
    trip build writes ``home`` on every first leg (diary-starts-at-home convention), so only the recorded start
    situation tells whether that leg left home. Such a stay is marked ``first_leg_not_from_home`` (recorded
    :data:`START_SITUATION_ELSEWHERE`) or ``first_leg_start_unknown`` (any other value, missing included).

    Returns ``person, arrival_s, departure_s, trip_in_departure_s, trip_out_arrival_s, entered_from_home,
    left_for_home, left_by_untimed_leg, first_leg_not_from_home, first_leg_start_unknown, ends_day_open`` (seconds
    after midnight; NaN where a stay is not
    closed or is left by a leg without departure time; ``left_by_untimed_leg`` marks the second case, e.g. the MiD
    summary leg of regular business trips that follows the arrival at work). ``ends_day_open``: no trip follows the
    stay, or only a synthetic return (no observation): the ``terminal`` of ``work_time_classes``, read by the night
    pool of :func:`donor_pools`.

    The trips must carry ``followed_by_dropped_leg`` and ``time_imputed`` complete and False everywhere; else it
    raises (:func:`_require_no_dropped_successor_nor_imputed_time` says why this rule does not read them).
    """
    _require(hts_trips, (person_col, "preceding_purpose", "following_purpose", "departure_time", "arrival_time",
                         START_SITUATION_COLUMN), "donor_work_stays")
    t = hts_trips.copy()
    _require_no_dropped_successor_nor_imputed_time(t)
    t["_own"] = _wtc._require_complete_bool(t, "to_own_workplace", caller="donor_work_stays")
    t["_closure"] = (_wtc._require_complete_bool(t, "is_synthetic_closure", caller="donor_work_stays")
                     if "is_synthetic_closure" in t.columns else False)
    order = "trip_id" if "trip_id" in t.columns else "departure_time"
    t = t.sort_values([person_col, order], kind="stable").reset_index(drop=True)
    group = t.groupby(person_col, sort=False)
    t["_has_next"] = group[person_col].shift(-1).notna()
    t["_first_not_home"] = _first_leg_not_from_home(t, person_col)
    t["_first_unknown"] = _first_leg_start_unknown(t, person_col)
    for column in ("preceding_purpose", "following_purpose", "departure_time", "arrival_time", "_closure"):
        t["_next_" + column] = group[column].shift(-1)
    own = t[t["_own"]]
    closes = (own["_has_next"] & ~own["_next__closure"].fillna(False).astype(bool)
              & (own["_next_preceding_purpose"] == "work"))
    next_departure = pd.to_numeric(own["_next_departure_time"], errors="coerce")
    first_not_home = own["_first_not_home"].to_numpy(dtype=bool)
    first_unknown = own["_first_unknown"].to_numpy(dtype=bool)
    return pd.DataFrame({
        "person": own[person_col].to_numpy(),
        "arrival_s": pd.to_numeric(own["arrival_time"], errors="coerce").to_numpy(dtype=float),
        "departure_s": np.where(closes, next_departure, np.nan),
        "trip_in_departure_s": pd.to_numeric(own["departure_time"], errors="coerce").to_numpy(dtype=float),
        "trip_out_arrival_s": np.where(closes, pd.to_numeric(own["_next_arrival_time"], errors="coerce"), np.nan),
        "entered_from_home": ((own["preceding_purpose"] == "home").to_numpy(dtype=bool) & ~first_not_home
                              & ~first_unknown),
        "left_for_home": (closes & (own["_next_following_purpose"] == "home")).to_numpy(dtype=bool),
        "left_by_untimed_leg": (closes & next_departure.isna()).to_numpy(dtype=bool),
        "first_leg_not_from_home": first_not_home,
        "first_leg_start_unknown": first_unknown,
        "ends_day_open": (~own["_has_next"].astype(bool)
                          | own["_next__closure"].fillna(False).astype(bool)).to_numpy(dtype=bool),
    })


def _first_leg_start(ordered: pd.DataFrame, person_col: str) -> tuple:
    """``(first, start)`` per trip of ``ordered`` (sorted by person and diary order): whether it is the person's
    first leg, and its :data:`START_SITUATION_COLUMN` as a number (NaN when missing or not numeric)."""
    first = ~ordered[person_col].duplicated(keep="first")
    return first, pd.to_numeric(ordered[START_SITUATION_COLUMN], errors="coerce")


def _first_leg_not_from_home(ordered: pd.DataFrame, person_col: str) -> pd.Series:
    """Per trip of ``ordered``: the person's first leg with the recorded start :data:`START_SITUATION_ELSEWHERE`."""
    first, start = _first_leg_start(ordered, person_col)
    return first & (start == START_SITUATION_ELSEWHERE)


def _first_leg_start_unknown(ordered: pd.DataFrame, person_col: str) -> pd.Series:
    """Per trip of ``ordered``: the person's first leg whose start is neither recorded as home nor as elsewhere
    (``keine Angabe``, not collected, missing; see :data:`START_SITUATION_COLUMN`)."""
    first, start = _first_leg_start(ordered, person_col)
    return first & ~start.isin((START_SITUATION_HOME, START_SITUATION_ELSEWHERE))


def _minutes(seconds: float) -> float:
    return float(seconds) / 60.0


def _last_stay_class(own: pd.DataFrame) -> str:
    """``stay_class`` of the donor's LAST stay at the own workplace (rows of :func:`donor_work_stays` with
    ``stay_class``), chosen by ``work_time_classes.last_stays``, the choice of the person rule."""
    last = _wtc.last_stays(own.assign(arrival_min=own["arrival_s"].astype(float) / 60.0), ["person"])
    return str(last["stay_class"].iloc[0])


def _night_pool_or(own: pd.DataFrame, reason: str, nan4: tuple) -> tuple:
    """The pool result of a donor that today is left out under ``reason`` (``unclosed_stay`` or
    ``evening_stay_closed_after_midnight``), with the night days on.

    The person rule (``work_time_classes.classify_persons`` on the donor's stays, ``terminal`` = ``ends_day_open``)
    decides whether the day is ``evening``; the stay that makes it so is the donor's LAST stay
    (``work_time_classes.last_stays``, the rule's choice). Entered from home: the evening pool with the four times of
    that stay (departure and return NaN for an open stay). Entered by the diary's first leg whose start MiD records
    elsewhere or not at all: the first-leg reasons, as for the shift stays. Otherwise (not an evening day, or entered
    from another place): ``reason``.
    """
    frame = own.assign(arrival_min=own["arrival_s"].astype(float) / 60.0,
                       departure_min=own["departure_s"].astype(float) / 60.0,
                       terminal=own["ends_day_open"].astype(bool))
    person_class = _wtc.classify_persons(frame, ["person"], log=False)
    if person_class.empty or person_class["work_time_class"].iloc[0] != NIGHT_CLASS:
        return NOT_REPRESENTABLE, reason, nan4
    stay = _wtc.last_stays(frame, ["person"]).iloc[0]
    if bool(stay["entered_from_home"]):
        times = (stay["trip_in_departure_s"], stay["arrival_s"], stay["departure_s"], stay["trip_out_arrival_s"])
        return NIGHT_CLASS, "", tuple(float(v) for v in times)
    if bool(stay["first_leg_not_from_home"]):
        return NOT_REPRESENTABLE, REASON_FIRST_LEG_NOT_FROM_HOME, nan4
    if bool(stay["first_leg_start_unknown"]):
        return NOT_REPRESENTABLE, REASON_FIRST_LEG_START_UNKNOWN, nan4
    return NOT_REPRESENTABLE, reason, nan4


def _picked_commute_trips(ordered: pd.DataFrame) -> tuple:
    """The two trips the commute times come from when one donor's trips are read in the order of ``ordered``.

    Mirrors the selection of ``plans.extract_activity_times`` (purpose ``work``): the first way home -> work, else the
    first trip, and the last way work -> home, else the last trip. Returns ``(outbound, outbound_candidates, inbound,
    inbound_candidates)``; the candidates are the trips the pick was made among.
    """
    t = ordered.reset_index(drop=True)
    outbound = t[(t["preceding_purpose"] == "home") & (t["following_purpose"] == "work")]
    inbound = t[(t["preceding_purpose"] == "work") & (t["following_purpose"] == "home")]
    out_candidates = outbound if len(outbound) else t
    in_candidates = inbound if len(inbound) else t
    return out_candidates.iloc[0], out_candidates, in_candidates.iloc[-1], in_candidates


def _orders_agree(trips: pd.DataFrame) -> bool:
    """Whether the diary order (``trip_id``) and the departure order pick the same commute trips for one donor.

    :func:`donor_work_stays` reads the stays in diary order, ``extract_commute_times`` sorts by departure. Only the
    two trips the commute times come from (first way home -> work, last way work -> home) must be the same in both
    orders; a missing departure or a tie on any other trip does not matter (MiD gives the summary legs of regular
    business trips no departure). The pick is undefined, and disagrees, when a picked trip's departure is missing or
    tied with another trip it was picked among.
    """
    if "trip_id" not in trips.columns:
        return True
    by_departure = _picked_commute_trips(trips.sort_values("departure_time"))
    by_diary = _picked_commute_trips(trips.sort_values("trip_id", kind="stable"))
    if (by_departure[0]["trip_id"] != by_diary[0]["trip_id"]
            or by_departure[2]["trip_id"] != by_diary[2]["trip_id"]):
        return False
    for picked, candidates in ((by_departure[0], by_departure[1]), (by_departure[2], by_departure[3])):
        departure = pd.to_numeric(pd.Series([picked["departure_time"]]), errors="coerce").iloc[0]
        if np.isnan(departure):
            return False
        ties = pd.to_numeric(candidates["departure_time"], errors="coerce").to_numpy(dtype=float) == departure
        if ties.sum() > 1:
            return False
    return True


def _outbound_first_leg_reason(trips: pd.DataFrame, person_col: str) -> str:
    """The reason the way home -> work the commute times come from (diary order; :func:`_orders_agree` has checked
    that the departure order picks the same trip) gives no departure from home, or ``""``: it is the donor's first leg
    and its start was recorded elsewhere (:data:`REASON_FIRST_LEG_NOT_FROM_HOME`) or is unknown
    (:data:`REASON_FIRST_LEG_START_UNKNOWN`)."""
    order = "trip_id" if "trip_id" in trips.columns else "departure_time"
    ordered = trips.sort_values(order, kind="stable").reset_index(drop=True)
    outbound = _picked_commute_trips(ordered)[0]
    if outbound.name != 0:
        return ""
    if _first_leg_not_from_home(ordered, person_col).iloc[0]:
        return REASON_FIRST_LEG_NOT_FROM_HOME
    if _first_leg_start_unknown(ordered, person_col).iloc[0]:
        return REASON_FIRST_LEG_START_UNKNOWN
    return ""


def _check_admitted_times(pools: pd.DataFrame, person_col: str) -> None:
    """The final invariant of :func:`donor_pools`: no admitted donor emits a work departure that is not after its
    work arrival (both finite). The pool rules leave no such donor; a hit means the rules are broken, so it raises."""
    admitted = pools["pool"].to_numpy() != NOT_REPRESENTABLE
    arrive = pools["plan_arrive_work_s"].to_numpy(dtype=float)
    depart = pools["plan_depart_work_s"].to_numpy(dtype=float)
    with np.errstate(invalid="ignore"):
        reversed_days = admitted & np.isfinite(arrive) & np.isfinite(depart) & (depart <= arrive)
    if reversed_days.any():
        raise RuntimeError(
            f"[incommuter_classes] {int(reversed_days.sum())} admitted donors emit a work departure not after their "
            f"work arrival (e.g. {list(pools.loc[reversed_days, person_col][:5])}); the pool rules must leave them out")


def donor_pools(donors: pd.DataFrame, hts_trips: pd.DataFrame, person_col: str, *, night: bool = False) -> pd.DataFrame:
    """The pool of every donor and the four times it gives the agent's plan.

    * ``early`` / ``late``: the donor has a stay of that class (``classify_stay``) entered from home and left for
      home; with several, late before early (the classifier's priority) and the first such stay of that class in
      diary order. The four times are those of that stay.
    * ``other``: no stay is a shift, and the four times of ``extract_commute_times`` (first way home to work, last
      way work to home) have a work arrival and departure that classify as ``other``.
    * :data:`NOT_REPRESENTABLE`: ``contracted_stays`` (no stay is a shift but the four times look like one, e.g. two
      short stays), ``shift_stay_not_from_home_to_home``, ``no_own_workplace_stay`` (e.g. a business-only day),
      ``unclosed_stay`` (no shift stay from home to home and a stay at the own workplace that is never closed:
      typically a night duty that ends the diary, or a stay closed only by a synthetic return),
      ``evening_stay_closed_after_midnight`` (no shift stay from home to home, and the donor's LAST stay at the own
      workplace, chosen as the person rule chooses it (``work_time_classes.last_stays``), is one ``classify_stay``
      calls ``evening``: an arrival in the evening window closed by a readable departure after midnight, a night
      shift; without the night days commuters from outside get no night shift, ADR-0219 decision 14, with them see
      ``night`` below; an earlier such stay decides nothing,
      as in the person rule, and such a donor is left out by the later rules),
      ``untimed_leg_after_arrival`` (no shift stay from home to home and a stay at the own workplace left by a leg
      without departure time, e.g. the MiD summary leg of regular business trips: the stay has no end to classify),
      ``trip_order_disagrees`` (for the ordinary branch: the diary order and the departure order pick different
      commute trips, or a picked trip's departure is missing or tied, so the stays and the commute times would come
      from different trips; a disorder on any other trip does not count), ``unordered_commute_times`` (the
      commute times' work departure is not after their work arrival, e.g. a business visit before the own workplace
      or a diary that starts at work), ``first_leg_not_from_home`` (the shift stay left for home, or the ordinary
      branch's way home -> work, is entered by the diary's first leg and MiD ``W_SO1`` says that leg did not start at
      home: the trip build's ``home`` origin of a first leg is a convention, not a report),
      ``first_leg_start_unknown`` (the same, but ``W_SO1`` records no start situation: ``keine Angabe``, not
      collected or missing) and
      ``unreadable_work_times`` (for the ordinary branch: a stay at the own workplace without arrival time, or commute
      times without a finite work arrival and departure; ``classify_stay`` calls a missing time ``other``, so the
      class is unknown).

    Final invariant: an admitted donor whose emitted work departure is not after its work arrival raises (both
    finite); the rules above leave no such donor.

    ``night`` (default ``False``: everything above): the night days of the module docstring. A donor the rules above
    leave out as ``unclosed_stay`` or ``evening_stay_closed_after_midnight`` enters the pool ``evening`` when the
    person rule calls its day ``evening`` and its last stay at the own workplace was entered from home
    (:func:`_night_pool_or`). Those two reasons are reached only by a donor without any early or late stay: a donor
    with one (for example an early stay left for a shop, then an open evening stay entered from home) is decided by
    the earlier rules (here ``shift_stay_not_from_home_to_home``) and never enters the evening pool; its times are those of that stay (``plan_depart_work_s`` and ``plan_arrive_home_s`` NaN
    for an open stay). A last evening stay entered by a first leg that MiD records as not from home, or without a
    start, takes the first-leg reasons; any other such donor keeps its reason. The early, late and ordinary pools
    are the same as without the switch.

    The commute length a donor is matched on stays its person-level value (``mid_donor``: the first way from home to
    work), also when the shift is a later stay: a proxy at the level of the person (ADR-0219, decision 14).

    Returns ``donors`` (same rows and order) plus ``pool``, ``reason`` (empty for an admitted donor) and
    :data:`PLAN_TIME_COLUMNS`; ``attrs``: ``pools`` (donors per pool of :func:`incommuter_classes`) and
    ``not_representable`` (per reason).
    """
    _require(donors, (person_col,), "donor_pools")
    ids = set(donors[person_col])
    trips = hts_trips[hts_trips[person_col].isin(ids)]
    stays = donor_work_stays(trips, person_col)
    stays["stay_class"] = [_wtc.classify_stay(_minutes(a), _minutes(d))
                           for a, d in zip(stays["arrival_s"], stays["departure_s"])]
    stays_by = {pid: group for pid, group in stays.groupby("person", sort=False)}
    trips_by = {pid: group for pid, group in trips.groupby(person_col, sort=False)}
    nan4 = (np.nan,) * 4
    result = {}
    for pid in pd.unique(donors[person_col]):
        own = stays_by.get(pid)
        if own is None:
            result[pid] = (NOT_REPRESENTABLE, REASON_NO_STAY, nan4)
            continue
        shift = own[own["stay_class"].isin(("late", "early"))]
        home = shift[shift["entered_from_home"] & shift["left_for_home"]]
        if len(home):
            cls = "late" if (home["stay_class"] == "late").any() else "early"
            stay = home[home["stay_class"] == cls].iloc[0]
            times = (stay["trip_in_departure_s"], stay["arrival_s"], stay["departure_s"], stay["trip_out_arrival_s"])
            result[pid] = (cls, "", tuple(float(v) for v in times))
        elif (shift["first_leg_not_from_home"] & shift["left_for_home"]).any():
            # A shift stay left for home and entered by the diary's first leg, which did not start at home (MiD
            # W_SO1 == 2): the home -> work commute it would give was never reported.
            result[pid] = (NOT_REPRESENTABLE, REASON_FIRST_LEG_NOT_FROM_HOME, nan4)
        elif (shift["first_leg_start_unknown"] & shift["left_for_home"]).any():
            # The same, but W_SO1 records no start situation: a home origin is not known, so it is not assumed.
            result[pid] = (NOT_REPRESENTABLE, REASON_FIRST_LEG_START_UNKNOWN, nan4)
        elif len(shift):
            result[pid] = (NOT_REPRESENTABLE, REASON_NOT_HOME_TO_HOME, nan4)
        elif (own["departure_s"].isna() & ~own["left_by_untimed_leg"]).any():
            # A stay that is never closed (typically a night duty: an evening arrival that ends the diary, or a stay
            # closed only by a synthetic return): the commute times would return the outbound trip twice or a
            # departure nobody reported. Without the night days commuters from outside get no night shift (ADR-0219,
            # decision 14); with them an evening day entered from home is a night donor (_night_pool_or).
            result[pid] = (_night_pool_or(own, REASON_UNCLOSED, nan4) if night
                           else (NOT_REPRESENTABLE, REASON_UNCLOSED, nan4))
        elif _last_stay_class(own) == "evening":
            # The last stay is a night shift closed by a readable departure after midnight (the evening class of
            # work_time_classes). Without the night days: no night shift for commuters from outside (ADR-0219,
            # decision 14), so the donor is in no pool, counted apart from unclosed_stay (here the end of the night
            # is observed); with them a night donor when entered from home.
            result[pid] = (_night_pool_or(own, REASON_EVENING_CLOSED_AFTER_MIDNIGHT, nan4) if night
                           else (NOT_REPRESENTABLE, REASON_EVENING_CLOSED_AFTER_MIDNIGHT, nan4))
        elif own["departure_s"].isna().any():
            # A stay left by a leg without departure time (the MiD summary leg of regular business trips): the stay
            # has no end, so its class is unknown. Not a night duty; counted apart so the two causes stay readable.
            result[pid] = (NOT_REPRESENTABLE, REASON_UNTIMED_LEG, nan4)
        elif own["arrival_s"].isna().any():
            # A stay at the own workplace without an arrival time: classify_stay calls it ``other`` only because a
            # time is missing, so the donor's class is unknown (and the imputation would invent its arrival).
            result[pid] = (NOT_REPRESENTABLE, REASON_UNREADABLE, nan4)
        elif not _orders_agree(trips_by[pid]):
            # The stays (diary order) and the commute times (departure order) would come from different trips.
            result[pid] = (NOT_REPRESENTABLE, REASON_ORDER_DISAGREES, nan4)
        elif first_leg_reason := _outbound_first_leg_reason(trips_by[pid], person_col):
            # The commute times' way home -> work is the diary's first leg, which did not start at home (MiD
            # W_SO1 == 2) or has no recorded start situation: its departure is no known departure from home.
            result[pid] = (NOT_REPRESENTABLE, first_leg_reason, nan4)
        else:
            times = extract_commute_times(trips_by[pid])
            with np.errstate(invalid="ignore"):
                unordered = np.isfinite(times[1]) and np.isfinite(times[2]) and times[2] <= times[1]
            if not (np.isfinite(times[1]) and np.isfinite(times[2])):
                # The commute times have no work arrival or departure (e.g. picked from a business trip without a
                # time): the class of the day cannot be read.
                result[pid] = (NOT_REPRESENTABLE, REASON_UNREADABLE, nan4)
            elif unordered:
                # The last way work -> home lies before the first way home -> work (a business visit before the own
                # workplace, a diary that starts at work): the times are no day at all.
                result[pid] = (NOT_REPRESENTABLE, REASON_UNORDERED, nan4)
            elif _wtc.classify_stay(_minutes(times[1]), _minutes(times[2])) == "other":
                result[pid] = ("other", "", tuple(float(v) for v in times))
            else:
                result[pid] = (NOT_REPRESENTABLE, REASON_CONTRACTED, nan4)
    out = donors.copy()
    rows = [result[pid] for pid in donors[person_col]]
    out["pool"] = [r[0] for r in rows]
    out["reason"] = [r[1] for r in rows]
    for k, column in enumerate(PLAN_TIME_COLUMNS):
        out[column] = np.array([r[2][k] for r in rows], dtype=float)
    _check_admitted_times(out, person_col)
    unique = out.drop_duplicates(person_col)
    out.attrs["pools"] = {cls: int((unique["pool"] == cls).sum()) for cls in incommuter_classes(night)}
    out.attrs["not_representable"] = {reason: int((unique["reason"] == reason).sum()) for reason in REASONS}
    n = len(unique)
    n_out = sum(out.attrs["not_representable"].values())
    logger.info("[incommuter_classes] donor pools over %d donors: %s; not representable %d (%.1f%%): %s", n,
                out.attrs["pools"], n_out, 100.0 * n_out / max(n, 1), out.attrs["not_representable"])
    return out


def validate_fallback_warn_share(warn_share) -> float:
    """The value of :data:`KEY_FALLBACK_WARN_SHARE` as a float; raises ``ValueError`` outside [0, 1] or non-finite.
    Logs nothing, so ``configure`` can call it at every DAG build."""
    share = float(warn_share)
    if not np.isfinite(share) or not 0.0 <= share <= 1.0:
        raise ValueError(f"{KEY_FALLBACK_WARN_SHARE} must be in [0, 1], got {warn_share!r}")
    return share


def check_fallback_rates(counts: dict, not_representable: dict, n_donors: int, *, warn_share: float) -> dict:
    """The fallback rates of the classes as shares, logged; a warning above ``warn_share``.

    ``counts`` are the agent counts of :func:`expected_class_counts` (``attrs``), ``not_representable`` the donor
    counts per reason of :func:`donor_pools` over ``n_donors`` donors. Raises ``ValueError`` when every agent has no
    prior or no place: then no agent can get a shift day, which means a broken join of the places or the shares
    rather than a region without shift places.
    """
    share = validate_fallback_warn_share(warn_share)
    n_agents = int(counts.get("n_agents", 0))
    n_out = int(sum(not_representable.values()))
    rates = {name: (int(counts.get(name, 0)) / n_agents if n_agents else 0.0)
             for name in ("n_region_fallback", "n_no_prior", "n_no_place")}
    rates["donors_not_representable"] = n_out / n_donors if n_donors else 0.0
    message = ("[incommuter_classes] fallbacks: region row %s, no prior %s, no place %s of %d agents; donors not "
               "representable %s of %d (%s)" % (
                   _rate(counts.get("n_region_fallback", 0), n_agents), _rate(counts.get("n_no_prior", 0), n_agents),
                   _rate(counts.get("n_no_place", 0), n_agents), n_agents, _rate(n_out, n_donors), n_donors,
                   not_representable))
    if n_agents and int(counts.get("n_no_prior", 0)) + int(counts.get("n_no_place", 0)) == n_agents:
        raise ValueError(message + ": no agent has a prior and a place, so nobody can get a shift day; check the "
                         "places of the workplaces and the resident shares")
    high = [name for name, value in rates.items() if value > share]
    if high:
        logger.warning("%s; above %s=%.2f: %s", message, KEY_FALLBACK_WARN_SHARE, share, high)
    else:
        logger.info(message)
    return dict(rates, warn_share=share, above_warn_share=high)


def _ratio(count, total) -> str:
    """``"x of N (p%)"`` for the logs that name their denominator."""
    return "%d of %d (%.1f%%)" % (int(count), int(total), 100.0 * int(count) / total if total else 0.0)


def _rate(count, total) -> str:
    return "%d (%.1f%%)" % (int(count), 100.0 * int(count) / total if total else 0.0)
