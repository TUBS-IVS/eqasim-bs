"""Measure the contradictions between the PopulationSim control tables of one batch (#658).

A PopulationSim batch carries control totals at three geographies: the KREIS table (targets
built from per-Kreis survey shares), the 1 km table and the 100 m cell table (Zensus grid).
Where two tables describe the same population, they can disagree: the KREIS persons of the
education controls need not add up to the persons of the 100 m age x sex bands of the same
Kreis, and a 100 m cell can hold persons but no household.  Such a disagreement cannot be
met by any weighting, so the balancer carries it as a permanent misfit.  This module only
MEASURES the disagreement; it changes no table.

Everything here is pure (no I/O).  The tables are as PopulationSim reads them: one column per
control field (control name plus geography suffix ``_KREIS``, ``_ZENSUS1km``, ``_ZENSUS100m``),
indexed by the zone id.  The ``cells`` frame may hold 100 m rows and 1 km rows together (each
column is filled only for the rows of its own geography); every column is mapped to its Kreis
through the geography crosswalk (columns ``ZENSUS100m``, ``ZENSUS1km``, ``KREIS``). The bounds of
the student entries compare two KREIS quantities of the same table instead (:func:`kreis_pairs`).

Pairs and checks whose columns are absent are left out and named in ``DataFrame.attrs["skipped"]``
and in a WARNING, never silently dropped.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.popsim.attributes import PT_TICKET_FLATRATE, pt_ticket_group4_of
from braunschweig.popsim.control_spec import (
    HH_TOTAL_CENSUS_COLUMN,
    _TIER1_HH_SIZE_ENTRIES, _TIER2_BUILDING_TYPE_ENTRIES, _TIER2_TENURE_ENTRIES,
    VOCATIONAL_CONTROL_PREFIX, backbone_age_bands, employment_grid_controls, surroundings_controls, tier3_controls)
from braunschweig.popsim.ownership_grid import BIKES_CATEGORIES, CARS_CATEGORIES

logger = logging.getLogger(__name__)
_TAG = "[popsim_input_consistency]"

SUFFIX_KREIS = "_KREIS"
SUFFIX_1KM = "_ZENSUS1km"
SUFFIX_100M = "_ZENSUS100m"
HH_TOTAL_COLUMN = HH_TOTAL_CENSUS_COLUMN + SUFFIX_100M
# Amounts below this are float noise, not a contradiction.
TOLERANCE = 1e-6
RELATIONS = ("equal", "at_least", "at_most", "ratio")

_BAND_LOWER = {label: (0 if lower is None else lower) for label, lower, _ in backbone_age_bands(True)}


def _band_columns(minimum_lower: int | None = None, below: int | None = None) -> tuple:
    """Age x sex band columns (M then F) whose lower age is >= ``minimum_lower`` and < ``below``."""
    return tuple(
        f"{sex}_AGE_{label}_agg{SUFFIX_100M}" for sex in ("M", "F")
        for label, lower in _BAND_LOWER.items()
        if (minimum_lower is None or lower >= minimum_lower) and (below is None or lower < below))


ALL_BAND_COLUMNS = _band_columns()
UNDER_18_COLUMNS = _band_columns(below=18)
FROM_18_COLUMNS = _band_columns(minimum_lower=18)
# The age ranges of the two student education entries (kac.STUDENT_AGE_BOUNDS): bands 18_19 and
# 20_29, and 30 upwards. Only the fine teen bands separate 18-19 from 10-17; without them the
# 18-29 pair is skipped (absent columns), never compared against the wrong bands.
FROM_18_TO_29_COLUMNS = _band_columns(minimum_lower=18, below=30)
FROM_30_COLUMNS = _band_columns(minimum_lower=30)
FROM_15_COLUMNS = _band_columns(minimum_lower=15)
FROM_10_COLUMNS = _band_columns(minimum_lower=10)
EMPLOYED_COLUMNS = tuple(c.name + SUFFIX_100M for c in employment_grid_controls())
SIZE_COLUMNS = tuple(base + SUFFIX_100M for base, _, _ in _TIER1_HH_SIZE_ENTRIES)
TENURE_COLUMNS = tuple(base + SUFFIX_100M for base, _ in _TIER2_TENURE_ENTRIES)
BUILDING_TYPE_COLUMNS = tuple(name + SUFFIX_100M for name, _, _ in _TIER2_BUILDING_TYPE_ENTRIES)
# The columns of the same two partitions in the "surroundings" mode of building_type_control (#927).
_SURROUNDINGS_COLUMNS = tuple(c.name + SUFFIX_100M for c in surroundings_controls())
SURROUNDINGS_TENURE_COLUMNS = tuple(c for c in _SURROUNDINGS_COLUMNS if "_Tenure_" in c)
SURROUNDINGS_BUILDING_TYPE_COLUMNS = tuple(c for c in _SURROUNDINGS_COLUMNS if "_Tenure_" not in c)
EMPLOYMENT_LABELS = tuple(kac._EMP_STATUS_CATEGORIES)

_REGISTRY = {control.name: control for control in kac.REGISTRY}


def _kreis_columns(*entry_names: str) -> tuple:
    return tuple(column + SUFFIX_KREIS for name in entry_names
                 for column in kac.control_columns(_REGISTRY[name]))


@dataclass(frozen=True)
class KreisFinePair:
    """One KREIS quantity against the grid quantity that must agree with it.

    ``relation``: ``equal`` (kreis == fine), ``at_least`` (kreis >= fine), ``at_most``
    (kreis <= fine) or ``ratio`` (kreis / fine is reported; no bound).
    """

    label: str
    kreis_controls: tuple
    fine_controls: tuple
    relation: str

    def __post_init__(self):
        if self.relation not in RELATIONS:
            raise ValueError(f"pair {self.label}: relation {self.relation!r} not in {RELATIONS}")


def _build_pairs() -> tuple:
    education = ("education_0_5", "education_6_17")
    work = [c for c in _kreis_columns("work_by_employment") if "_employed_" in c]
    pairs = [
        KreisFinePair("persons_0_17", _kreis_columns(*education), UNDER_18_COLUMNS, "equal"),
        KreisFinePair("persons_18plus", _kreis_columns("education_18plus"), FROM_18_COLUMNS, "equal"),
        KreisFinePair("persons_all", _kreis_columns("trip_class"), ALL_BAND_COLUMNS, "equal"),
        KreisFinePair("households", _kreis_columns("economic_status"), (HH_TOTAL_COLUMN,), "equal"),
        KreisFinePair("employed", ("employed" + SUFFIX_KREIS,), EMPLOYED_COLUMNS, "equal"),
        KreisFinePair("employed_survey", tuple(work), EMPLOYED_COLUMNS, "ratio"),
        KreisFinePair("persons_14plus_low", _kreis_columns("employment_status"),
                      FROM_15_COLUMNS, "at_least"),
        KreisFinePair("persons_14plus_high", _kreis_columns("employment_status"),
                      FROM_10_COLUMNS, "at_most"),
    ]
    for prefix, entry, grid, categories in (
            ("cars", "number_of_cars", "OWN_CARS", CARS_CATEGORIES),
            ("bicycles", "number_of_bicycles", "OWN_BIKES", BIKES_CATEGORIES)):
        for category in categories:
            pairs.append(KreisFinePair(
                f"{prefix}_{category}", (f"{entry}_{category}{SUFFIX_KREIS}",),
                (f"{grid}_{category}_agg{SUFFIX_1KM}",), "equal"))
    return tuple(pairs)


KREIS_FINE_PAIRS: tuple = _build_pairs()

# --- the student entries (A3 of the student design, ADR-0211) ----------------------------------
# The band columns above encode the age ranges of the two student education entries; a change of
# their bounds must change the bands too, so a drift fails at import, not as a wrong comparison.
if (kac.STUDENT_AGE_BOUNDS[kac.STUDENT_EDUCATION_18_29] != (18, 29)
        or kac.STUDENT_AGE_BOUNDS[kac.STUDENT_EDUCATION_30PLUS] != (30, None)):
    raise RuntimeError(
        f"input_consistency: the student education age ranges {kac.STUDENT_AGE_BOUNDS} no longer "
        "match FROM_18_TO_29_COLUMNS / FROM_30_COLUMNS; update the band columns of their pairs")

#: ``pt_ticket_group4`` labels of a flat-rate ticket, from the two owners (``attributes``:
#: which ticket types are flat-rate, and the four-group collapse), never typed again here.
FLATRATE_TICKET_GROUP4_LABELS = tuple(sorted({
    str(label) for label in pt_ticket_group4_of(pd.Series(sorted(PT_TICKET_FLATRATE)))}))
_STUDENT_EDUCATION_ENTRIES = (kac.STUDENT_EDUCATION_18_29, kac.STUDENT_EDUCATION_30PLUS)


def _build_student_pairs() -> dict:
    """``{entry name: pair}`` of the four student entries.

    The two education entries each partition the persons of their age range (``equal`` against
    the 100 m bands of that range). The two soft entries are bounds between two KREIS columns of
    the same table: the students with a work leg are among the non-employed persons with a work
    leg of ``work_by_employment`` (an adult student is never in an employed class: the seed
    derivation asserts it), and the students with a flat-rate ticket are among the flat-rate
    holders of ``pt_ticket_group4``.
    """
    return {
        kac.STUDENT_EDUCATION_18_29: KreisFinePair(
            "persons_18_29", _kreis_columns(kac.STUDENT_EDUCATION_18_29), FROM_18_TO_29_COLUMNS,
            "equal"),
        kac.STUDENT_EDUCATION_30PLUS: KreisFinePair(
            "persons_30plus", _kreis_columns(kac.STUDENT_EDUCATION_30PLUS), FROM_30_COLUMNS, "equal"),
        kac.STUDENT_WORK_LEG: KreisFinePair(
            "students_work_within_nonemployed_work",
            (f"{kac.STUDENT_WORK_LEG}_{kac.STUDENT_LABEL_STUDENT_WORK}{SUFFIX_KREIS}",),
            (f"work_by_employment_nonemployed_work{SUFFIX_KREIS}",), "at_most"),
        kac.STUDENT_SEASON_TICKET: KreisFinePair(
            "students_flatrate_within_flatrate",
            (f"{kac.STUDENT_SEASON_TICKET}_{kac.STUDENT_LABEL_STUDENT_FLATRATE}{SUFFIX_KREIS}",),
            tuple(f"pt_ticket_group4_{label}{SUFFIX_KREIS}" for label in FLATRATE_TICKET_GROUP4_LABELS),
            "at_most"),
    }


STUDENT_PAIRS: dict = _build_student_pairs()

#: The vocational degree controls against the persons from 15 (issue #927); measured only while
#: ``seed_resolve_vocational_degree`` makes every person from 15 fall into one of them.
VOCATIONAL_PAIR = KreisFinePair(
    "persons_15plus_vocational",
    tuple(c.name + SUFFIX_KREIS for c in tier3_controls() if c.name.startswith(VOCATIONAL_CONTROL_PREFIX)),
    FROM_15_COLUMNS, "equal")


def _student_education_pair(item) -> KreisFinePair:
    """The age-range pair of a student education entry given by REGISTRY name or as the active entry.

    An active entry sums ITS control columns, so the role variant of the 18-to-29 entry (ADR-0228)
    compares all eight cells with the persons aged 18 to 29, not the four registered ones."""
    if isinstance(item, str):
        return STUDENT_PAIRS[item]
    return replace(STUDENT_PAIRS[item.name],
                   kreis_controls=tuple(column + SUFFIX_KREIS for column in kac.control_columns(item)))


def kreis_pairs(active_entries, vocational_from_15: bool = False) -> tuple:
    """The pairs to measure for a run whose active KREIS entries are ``active_entries``.

    ``active_entries`` holds the active entries or their REGISTRY names. Exactly
    :data:`KREIS_FINE_PAIRS` when no student entry is active, so the table of such a run
    gains no row (not even a ``skipped`` one). With a student education entry the 18-plus pair
    (``education_18plus``, which that entry replaces) gives way to the age-range pair of each
    active education entry, in its place (over the columns of the active entry); the pair of each
    active soft student entry is appended. ``vocational_from_15``: :data:`VOCATIONAL_PAIR` is
    appended last.
    """
    by_name = {getattr(item, "name", item): item for item in active_entries}
    names = set(by_name)
    vocational = (VOCATIONAL_PAIR,) if vocational_from_15 else ()
    if not names & kac.STUDENT_ENTRY_NAMES:
        return KREIS_FINE_PAIRS + vocational
    education = [_student_education_pair(by_name[name]) for name in _STUDENT_EDUCATION_ENTRIES
                 if name in names]
    pairs = []
    for pair in KREIS_FINE_PAIRS:
        if pair.label == "persons_18plus" and education:
            pairs.extend(education)
        else:
            pairs.append(pair)
    pairs.extend(STUDENT_PAIRS[name] for name in (kac.STUDENT_WORK_LEG, kac.STUDENT_SEASON_TICKET)
                 if name in names)
    return tuple(pairs) + vocational


PAIR_COLUMNS = ["KREIS", "pair", "relation", "kreis_sum", "fine_sum", "diff", "rel_diff"]
CELL_CHECK_COLUMNS = ["check", "cells", "amount", "base"]
SUMMARY_COLUMNS = ["scope", "key", "check", "cells", "amount", "base", "share"]


def violation(relation: str, diff: float) -> float:
    """Size of the contradiction of one pair row; ``diff`` is ``kreis_sum - fine_sum``.

    A ``ratio`` pair has no bound, so it is never a contradiction (0.0).
    """
    if relation == "ratio":
        return 0.0
    if relation == "at_least":
        return max(-diff, 0.0)
    if relation == "at_most":
        return max(diff, 0.0)
    return abs(diff)


def _crosswalk_maps(crosswalk: pd.DataFrame) -> dict:
    """Zone id -> Kreis id (strings) for the 100 m and the 1 km geography."""
    maps = {}
    for suffix, column in ((SUFFIX_100M, "ZENSUS100m"), (SUFFIX_1KM, "ZENSUS1km")):
        if column not in crosswalk.columns or "KREIS" not in crosswalk.columns:
            raise ValueError(f"crosswalk lacks the columns {column!r} and 'KREIS' "
                             f"(has {list(crosswalk.columns)})")
        frame = crosswalk[[column, "KREIS"]].astype(str).drop_duplicates(column)
        maps[suffix] = frame.set_index(column)["KREIS"]
    return maps


def _pair_suffix(pair: KreisFinePair) -> str:
    """The one geography suffix of the fine controls of a pair (a pair never mixes geographies).

    ``_KREIS``: the "fine" side is another KREIS quantity of the same table (the bounds of the
    student entries); it is read from the KREIS table, per Kreis part, without the crosswalk.
    """
    suffixes = {SUFFIX_1KM if c.endswith(SUFFIX_1KM)
                else SUFFIX_KREIS if c.endswith(SUFFIX_KREIS) else SUFFIX_100M
                for c in pair.fine_controls}
    if len(suffixes) != 1:
        raise ValueError(f"pair {pair.label}: its fine controls mix the geographies "
                         f"{sorted(suffixes)}; one pair compares one geography")
    return suffixes.pop()


def _fine_sum_by_kreis(cells: pd.DataFrame, columns: tuple, kreis_map: pd.Series) -> pd.Series:
    total = cells[list(columns)].sum(axis=1)
    kreis_of = total.index.map(kreis_map)
    unmapped = pd.isna(kreis_of)
    lost = float(total[unmapped].abs().sum())
    if lost > TOLERANCE:
        logger.warning("%s %s: %.6g of the grid sum lies in zones missing from the crosswalk "
                       "and is not counted in any Kreis", _TAG, columns[0], lost)
    return total[~unmapped].groupby(np.asarray(kreis_of[~unmapped])).sum()


def _string_index(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    """Copy of ``frame`` with string zone ids; duplicate ids raise.

    Real control tables have unique zone ids by construction (one row per zone, built in
    ``braunschweig.popsim.folders.build_control_totals``), so a duplicate means the caller
    mixed two geographies in one frame and no sum would be right.
    """
    frame = frame.copy()
    frame.index = frame.index.astype(str)
    if frame.index.has_duplicates:
        raise ValueError(f"{name} has duplicate zone ids: {sorted(set(frame.index[frame.index.duplicated()]))[:5]}")
    return frame


def kreis_vs_fine(kreis: pd.DataFrame, cells: pd.DataFrame, crosswalk: pd.DataFrame,
                  pairs=KREIS_FINE_PAIRS, cells_1km: pd.DataFrame | None = None,
                  skip_log_level: int = logging.WARNING) -> pd.DataFrame:
    """Per Kreis and pair: the KREIS sum, the grid sum, their difference and relative difference.

    ``diff = kreis_sum - fine_sum``; ``rel_diff = diff / fine_sum`` (NaN for a zero grid sum),
    except for ``ratio`` pairs where ``rel_diff = kreis_sum / fine_sum`` is the ratio itself.
    ``_ZENSUS1km`` columns are read from ``cells_1km`` when it is given (so 1 km and 100 m zone
    ids can never collide), else from ``cells``.  A pair with an absent column is left out and
    named in ``.attrs["skipped"]`` (logged at ``skip_log_level``).  Kreis ids present in only one
    of the two sides are counted and logged at WARNING and kept, per geography suffix (1 km and
    100 m apart), in ``.attrs["kreis_without_grid"]`` (a Kreis of the KREIS table without grid
    zones: ``fine_sum`` 0) and ``.attrs["grid_without_kreis"]`` (grid zones of a Kreis missing
    from the KREIS table: dropped); both are ``{suffix: [Kreis ids]}``.
    """
    kreis = _string_index(kreis, "kreis table")
    cells = _string_index(cells, "cells")
    cells_1km = cells if cells_1km is None else _string_index(cells_1km, "cells_1km")
    maps = _crosswalk_maps(crosswalk)
    parts, skipped = [], []
    no_grid = {SUFFIX_1KM: set(), SUFFIX_100M: set()}
    no_kreis = {SUFFIX_1KM: set(), SUFFIX_100M: set()}
    for pair in pairs:
        suffix = _pair_suffix(pair)
        fine_frame = {SUFFIX_1KM: cells_1km, SUFFIX_KREIS: kreis}.get(suffix, cells)
        missing = ([c for c in pair.kreis_controls if c not in kreis.columns]
                   + [c for c in pair.fine_controls if c not in fine_frame.columns])
        if missing:
            skipped.append(pair.label)
            logger.debug("%s pair %s skipped, absent column(s): %s", _TAG, pair.label, missing)
            continue
        kreis_sum = kreis[list(pair.kreis_controls)].sum(axis=1)
        if suffix == SUFFIX_KREIS:
            # Both sides are rows of the same KREIS table: no zone to map, no unmatched Kreis.
            fine_sum = kreis[list(pair.fine_controls)].sum(axis=1)
        else:
            fine_by_kreis = _fine_sum_by_kreis(fine_frame, pair.fine_controls, maps[suffix])
            no_grid[suffix] |= set(kreis_sum.index) - set(fine_by_kreis.index)
            no_kreis[suffix] |= set(fine_by_kreis.index) - set(kreis_sum.index)
            fine_sum = fine_by_kreis.reindex(kreis_sum.index).fillna(0.0)
        diff = kreis_sum - fine_sum
        denominator = fine_sum.where(fine_sum != 0)
        rel = kreis_sum / denominator if pair.relation == "ratio" else diff / denominator
        parts.append(pd.DataFrame({
            "KREIS": kreis_sum.index, "pair": pair.label, "relation": pair.relation,
            "kreis_sum": kreis_sum.to_numpy(), "fine_sum": fine_sum.to_numpy(),
            "diff": diff.to_numpy(), "rel_diff": rel.to_numpy()}))
    table = (pd.concat(parts, ignore_index=True) if parts
             else pd.DataFrame(columns=PAIR_COLUMNS))
    table.attrs["skipped"] = skipped
    table.attrs["kreis_without_grid"] = {s: sorted(ids) for s, ids in no_grid.items()}
    table.attrs["grid_without_kreis"] = {s: sorted(ids) for s, ids in no_kreis.items()}
    if skipped:
        logger.log(skip_log_level, "%s kreis_vs_fine: %d of %d pairs skipped (absent columns): %s",
                   _TAG, len(skipped), len(list(pairs)), skipped)
    for suffix, ids in no_grid.items():
        if ids:
            logger.warning("%s kreis_vs_fine: %d Kreis of the KREIS table have no %s zone in the "
                           "crosswalk (grid sum counted as 0): %s", _TAG, len(ids), suffix[1:],
                           sorted(ids))
    for suffix, ids in no_kreis.items():
        if ids:
            logger.warning("%s kreis_vs_fine: %s zones of %d Kreis are missing from the KREIS "
                           "table and are not compared: %s", _TAG, suffix[1:], len(ids), sorted(ids))
    return table


CELL_CHECKS = ("size_partition", "tenure_partition", "building_type_partition",
               "persons_below_size_minimum", "persons_above_size_maximum",
               "persons_without_households", "households_without_persons")


def cell_contradictions(cells: pd.DataFrame, skip_log_level: int = logging.WARNING) -> pd.DataFrame:
    """Contradictions inside the 100 m cells: columns ``check, cells, amount, base``.

    ``cells`` = number of cells with the contradiction, ``amount`` = persons or households
    involved, ``base`` = all persons or households of the cells judged.  Rows without a
    household total (not 100 m cells) are ignored.  The size checks judge only cells with
    households AND persons; the other cases are the two ``..._without_...`` checks.  The
    persons of a cell are the sum of its age x sex bands; a 6+ household counts 6 persons
    at least and has no maximum.  A cell with a missing (NaN) value in a column a check needs
    is not judged by that check; the counts are in ``.attrs["nan_cells"]`` (check -> cells) and
    logged at WARNING.  A check with an absent column is named in ``.attrs["skipped"]``.
    The tenure and building-type partitions are judged on the columns by surroundings (#927) as
    soon as the table holds one of them, else on the plain ones.
    """
    if HH_TOTAL_COLUMN not in cells.columns:
        logger.log(skip_log_level, "%s cell_contradictions: no household total column %s; all "
                   "checks skipped: %s", _TAG, HH_TOTAL_COLUMN, list(CELL_CHECKS))
        empty = pd.DataFrame(columns=CELL_CHECK_COLUMNS)
        empty.attrs["skipped"] = list(CELL_CHECKS)
        empty.attrs["nan_cells"] = {}
        return empty
    frame = cells[cells[HH_TOTAL_COLUMN].notna()]
    rows, skipped, nan_cells = [], [], {}

    def prepare(check, columns):
        """The judged rows of ``frame`` for one check, or None if a column is absent."""
        needed = [HH_TOTAL_COLUMN, *columns]
        if any(c not in frame.columns for c in needed):
            skipped.append(check)
            return None
        valid = frame[needed].notna().all(axis=1)
        if not valid.all():
            nan_cells[check] = int((~valid).sum())
        return frame[valid]

    def add(check, mask, amount, base):
        rows.append({"check": check, "cells": int(mask.sum()),
                     "amount": float(amount[mask].sum()), "base": float(base)})

    def columns_of_run(plain, by_surroundings):
        return by_surroundings if any(c in frame.columns for c in by_surroundings) else plain

    for check, columns in (
            ("size_partition", SIZE_COLUMNS),
            ("tenure_partition", columns_of_run(TENURE_COLUMNS, SURROUNDINGS_TENURE_COLUMNS)),
            ("building_type_partition",
             columns_of_run(BUILDING_TYPE_COLUMNS, SURROUNDINGS_BUILDING_TYPE_COLUMNS))):
        part = prepare(check, columns)
        if part is not None:
            households = part[HH_TOTAL_COLUMN]
            gap = (part[list(columns)].sum(axis=1) - households).abs()
            add(check, gap > TOLERANCE, gap, households.sum())

    weights = np.arange(1, len(SIZE_COLUMNS) + 1, dtype=float)    # last class is 6+: counts 6
    for check in ("persons_below_size_minimum", "persons_above_size_maximum"):
        part = prepare(check, (*ALL_BAND_COLUMNS, *SIZE_COLUMNS))
        if part is None:
            continue
        households = part[HH_TOTAL_COLUMN]
        persons = part[list(ALL_BAND_COLUMNS)].sum(axis=1)
        minimum = pd.Series(part[list(SIZE_COLUMNS)].to_numpy() @ weights, index=part.index)
        judged = (households > 0) & (persons > 0)
        if check == "persons_below_size_minimum":
            gap = (minimum - persons).clip(lower=0.0)
            add(check, judged & (gap > TOLERANCE), gap, persons.sum())
        else:
            gap = (persons - minimum).clip(lower=0.0)
            open_class = part[SIZE_COLUMNS[-1]] > 0       # a 6+ household has no maximum
            add(check, judged & ~open_class & (gap > TOLERANCE), gap, persons.sum())
    for check in ("persons_without_households", "households_without_persons"):
        part = prepare(check, ALL_BAND_COLUMNS)
        if part is None:
            continue
        households = part[HH_TOTAL_COLUMN]
        persons = part[list(ALL_BAND_COLUMNS)].sum(axis=1)
        if check == "persons_without_households":
            add(check, (persons > 0) & (households <= 0), persons, persons.sum())
        else:
            add(check, (households > 0) & (persons <= 0), households, households.sum())
    table = pd.DataFrame(rows, columns=CELL_CHECK_COLUMNS)
    table.attrs["skipped"] = skipped
    table.attrs["nan_cells"] = nan_cells
    if skipped:
        logger.log(skip_log_level, "%s cell_contradictions: checks skipped (absent columns): %s",
                   _TAG, skipped)
    if nan_cells:
        logger.warning("%s cell_contradictions: cells with a missing value are not judged by "
                       "the check (check -> cells): %s", _TAG, nan_cells)
    return table


def summarize(kreis: pd.DataFrame, cells: pd.DataFrame, crosswalk: pd.DataFrame,
              cells_1km: pd.DataFrame | None = None,
              skip_log_level: int = logging.WARNING,
              pairs=KREIS_FINE_PAIRS) -> pd.DataFrame:
    """Both measurements in one long frame ``scope, key, check, cells, amount, base, share``.

    ``pairs``: the KREIS pairs to measure (:func:`kreis_pairs` of the run's active entries).

    ``scope="kreis"``: one row per Kreis (``key``) and pair (``check``); ``amount`` is the
    size of the contradiction (``violation``), ``cells`` is 1 if it exceeds the tolerance,
    ``base`` the grid sum.  A ``ratio`` pair is no contradiction: its rows are written with
    check ``ratio_reported``, ``amount = kreis_sum - fine_sum``, ``share`` = the ratio and
    ``cells`` 0.  ``scope="cell"``: one row per cell check (``key="all"``).  A Kreis id
    without grid zones or without a KREIS row gets a row with check ``kreis_without_grid`` /
    ``grid_without_kreis`` (key = Kreis id, NaN amount), a check with NaN-excluded cells a row
    ``nan_cells_excluded`` (key = check name, ``cells`` = their count).
    ``share = amount / base`` (NaN for a zero base).  Every skipped pair or check gets a row
    with check ``skipped``, ``key`` = its name and NaN amount, base and share; the names are
    also in ``.attrs["skipped"]``.
    """
    pairs = kreis_vs_fine(kreis, cells, crosswalk, pairs=pairs, cells_1km=cells_1km,
                          skip_log_level=skip_log_level)
    cell_rows = cell_contradictions(cells, skip_log_level=skip_log_level)
    ratio = (pairs["relation"] == "ratio").to_numpy()
    kreis_rows = pd.DataFrame({
        "scope": "kreis", "key": pairs["KREIS"],
        "check": np.where(ratio, "ratio_reported", pairs["pair"]),
        "amount": [d if r == "ratio" else violation(r, d)
                   for r, d in zip(pairs["relation"], pairs["diff"])],
        "base": pairs["fine_sum"]})
    kreis_rows["cells"] = ((kreis_rows["amount"] > TOLERANCE) & ~ratio).astype(int)
    cell_rows.insert(0, "key", "all")
    cell_rows.insert(0, "scope", "cell")
    long = pd.concat([kreis_rows, cell_rows], ignore_index=True)
    long["share"] = long["amount"] / long["base"].where(long["base"] != 0)
    ratio_rows = (long["check"] == "ratio_reported").to_numpy()
    long.loc[ratio_rows, "share"] = pairs["rel_diff"].to_numpy()[ratio]
    long.loc[ratio_rows, "cells"] = 0
    skipped_pairs = list(pairs.attrs["skipped"])
    skipped_checks = list(cell_rows.attrs["skipped"])
    skipped_rows = pd.DataFrame(
        [{"scope": "kreis", "key": name, "check": "skipped", "cells": 0, "amount": np.nan,
          "base": np.nan, "share": np.nan} for name in skipped_pairs]
        + [{"scope": "cell", "key": name, "check": "skipped", "cells": 0, "amount": np.nan,
            "base": np.nan, "share": np.nan} for name in skipped_checks])
    unmatched = sorted({k for ids in pairs.attrs["kreis_without_grid"].values() for k in ids})
    unmatched_grid = sorted({k for ids in pairs.attrs["grid_without_kreis"].values() for k in ids})
    extra_rows = pd.DataFrame(
        [{"scope": "kreis", "key": k, "check": "kreis_without_grid", "cells": 0, "amount": np.nan,
          "base": np.nan, "share": np.nan} for k in unmatched]
        + [{"scope": "kreis", "key": k, "check": "grid_without_kreis", "cells": 0, "amount": np.nan,
            "base": np.nan, "share": np.nan} for k in unmatched_grid]
        + [{"scope": "cell", "key": name, "check": "nan_cells_excluded", "cells": count,
            "amount": np.nan, "base": np.nan, "share": np.nan}
           for name, count in cell_rows.attrs["nan_cells"].items()])
    long = pd.concat([long, skipped_rows, extra_rows], ignore_index=True)[SUMMARY_COLUMNS]
    long["cells"] = long["cells"].fillna(0).astype(int)
    long.attrs["skipped"] = skipped_pairs + skipped_checks
    return long
