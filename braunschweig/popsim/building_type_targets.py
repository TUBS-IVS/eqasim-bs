"""Building-type and tenure control targets that count HOUSEHOLDS (issues #647 and #927).

The module holds the targets of both modes of ``building_type_control``
(``control_spec.BUILDING_TYPE_CONTROL_MODES``): the own-dwelling rescale described first and the
targets by surroundings described last.

Own dwelling (issue #647). The Zensus 2022 100 m grid reports the building type of the DWELLINGS in a cell (the
``*_Wohnung_Gebaeudetyp_Groesse_100m_Gitter`` columns). Summed over the three building-type
classes they exceed the household total of the cell (vacant and second dwellings, dwellings
of institutional households), so PopulationSim, whose seed counts one household per row,
cannot meet them. This module rescales the three class targets of every cell to the cell's
household total, keeping the dwelling SHARES::

    target_k = households * dwellings_k / sum_j(dwellings_j)

The result is float; the existing per-column integerisation within the 1 km parent
(``braunschweig.popsim.controls.integerize_within_parents``) runs on it afterwards and
rounds each column separately, so the integer columns of a cell may differ from the household
total by that rounding.

Fallback tiers (primary first), counted and logged per cell and per household (rate rule:
``docs/codebase/notes/popsim-fallback-rates.md``):

1. own shares: the cell has households and dwellings (primary);
2. 1 km shares: the cell has households but no dwelling count, so it takes the dwelling
   shares of its 1 km parent;
3. Kreis shares: the 1 km parent has no dwelling count either.

A cell with households and no share at any level raises; a cell without households gets 0.
The raw dwelling source columns are never modified (``ownership_grid`` reads them).

The two ASSUMPTIONS of this rescale (share rule, NaN class count) are stated in ADR-0198,
decision 5. Cells whose class vector is partly NaN are counted and logged
(``partial_nan_*`` rate lines).

Surroundings (issue #927). MiD ``haustyp`` codes the settlement block a household lives in, not its
own building, so ``add_surroundings_targets`` gives every cell ONE kind of surroundings and puts all
its households there. ASSUMPTION: the 100 m cell stands for the MiD settlement block. The kind comes
from the number of BUILDINGS (``one_two_family_surroundings``), with the same tiers as above: own
counts, sums of the 1 km parent, sums of the Kreis. Tenure is controlled within the surroundings, so
the targets of the two household columns and of the four tenure columns lie on the same side.
"""

from __future__ import annotations

import logging
from typing import Sequence

import numpy as np
import pandas as pd

from braunschweig.popsim import control_spec, folders
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.synthesis.locations.cell_building_signals import BUILDING_COUNT_COLS

logger = logging.getLogger(__name__)

#: Stage tag of every log line of this module.
LOG_TAG = "popsim.building_type_targets"

#: Parent levels tried, in order, for a cell with households but no dwelling count.
DEFAULT_PARENT_COLS: tuple[str, ...] = (folders.GEO_1KM, folders.GEO_KREIS)

#: Household columns (and control names) of the two kinds of surroundings: one- and two-family
#: houses (MiD ``haustyp`` 1) and every other block (``haustyp`` 2 to 4).
SURROUNDINGS_ONE_TWO_FAMILY = "building_type_surroundings_one_two_family"
SURROUNDINGS_OTHER = "building_type_surroundings_other"

_OWNER_COLUMN, _RENTER_COLUMN = (name for name, _ in control_spec._TIER2_TENURE_ENTRIES)

#: Tenure control within the surroundings -> (tenure column of the cells, surroundings column). The
#: names keep the parts by which ``household_swap``, ``control_groups`` and
#: ``control_spec.importance_group_for_field`` recognise a tenure control.
TENURE_BY_SURROUNDINGS: dict[str, tuple[str, str]] = {
    "EigentuemerHH_Tenure_surroundings_one_two_family": (_OWNER_COLUMN, SURROUNDINGS_ONE_TWO_FAMILY),
    "EigentuemerHH_Tenure_surroundings_other": (_OWNER_COLUMN, SURROUNDINGS_OTHER),
    "MieterHH_Tenure_surroundings_one_two_family": (_RENTER_COLUMN, SURROUNDINGS_ONE_TWO_FAMILY),
    "MieterHH_Tenure_surroundings_other": (_RENTER_COLUMN, SURROUNDINGS_OTHER),
}

#: The six columns :func:`add_surroundings_targets` adds.
SURROUNDINGS_COLUMNS: tuple[str, ...] = (
    *TENURE_BY_SURROUNDINGS, SURROUNDINGS_ONE_TWO_FAMILY, SURROUNDINGS_OTHER)


def _numeric_nonnegative(frame: pd.DataFrame, columns: Sequence[str], what: str) -> np.ndarray:
    """Return ``frame[columns]`` as a float64 matrix, NaN (Zensus suppression) read as 0."""
    values = frame[list(columns)].apply(pd.to_numeric, errors="coerce").to_numpy(dtype="float64")
    values = np.nan_to_num(values, nan=0.0)
    if (values < 0).any():
        raise ValueError(
            f"[{LOG_TAG}] {int((values < 0).any(axis=1).sum())} cell(s) carry a negative {what}; "
            "counts cannot be negative. Check the prepared-cell source."
        )
    return values


def _shares_by_tier(cells: pd.DataFrame, counts: np.ndarray, columns: Sequence[str], households: np.ndarray,
                    needed: np.ndarray, levels: Sequence[str]):
    """Class shares of the ``needed`` rows: own counts first, then the sums of each parent level.

    ``counts`` holds one column per class (``columns``). Returns ``(shares, tier_counts,
    tier_households, pending)``: ``shares`` is 0 outside ``needed`` and in the ``pending`` rows,
    which have no count at any level; the two dicts hold the cells and households per tier used.
    """
    count_sum = counts.sum(axis=1)
    own = needed & (count_sum > 0)
    pending = needed & ~own

    shares = np.zeros_like(counts)
    shares[own] = counts[own] / count_sum[own][:, None]
    tier_counts: dict[str, int] = {"own": int(own.sum())}
    tier_households: dict[str, float] = {"own": float(households[own].sum())}

    count_frame = pd.DataFrame(counts, index=cells.index, columns=list(columns))
    for level in levels:
        if not pending.any():
            break
        parent_counts = count_frame.groupby(cells[level], sort=False).transform("sum")
        parent_sum = parent_counts.sum(axis=1).to_numpy(dtype="float64")
        usable = pending & (np.nan_to_num(parent_sum, nan=0.0) > 0)
        parent_values = parent_counts.to_numpy(dtype="float64")
        shares[usable] = parent_values[usable] / parent_sum[usable][:, None]
        tier_counts[level] = int(usable.sum())
        tier_households[level] = float(households[usable].sum())
        pending = pending & ~usable
    return shares, tier_counts, tier_households, pending


def _partly_nan(cells: pd.DataFrame, columns: Sequence[str], has_households: np.ndarray) -> np.ndarray:
    """Cells with households whose ``columns`` are partly, but not all, NaN."""
    is_nan = np.isnan(cells[list(columns)].apply(pd.to_numeric, errors="coerce").to_numpy(dtype="float64"))
    return has_households & is_nan.any(axis=1) & ~is_nan.all(axis=1)


def _tier_text(tier_counts: dict, tier_households: dict) -> str:
    """``"<tier>: <cells> cells / <households> households, ..."`` for the log."""
    return ", ".join(f"{name}: {tier_counts[name]} cells / {tier_households[name]:.0f} households"
                     for name in tier_counts)


def rescale_building_type_to_households(
    cells: pd.DataFrame,
    building_type_cols: Sequence[str],
    household_total_col: str = control_spec.HH_TOTAL_CENSUS_COLUMN,
    parent_cols: Sequence[str] = DEFAULT_PARENT_COLS,
) -> pd.DataFrame:
    """Rescale the building-type columns to the household total; see the ``_with_report`` variant.

    Returns:
        A copy of ``cells`` with FLOAT ``building_type_cols`` (the first value of
        ``rescale_building_type_to_households_with_report``).
    """
    return rescale_building_type_to_households_with_report(
        cells, building_type_cols, household_total_col, parent_cols)[0]


def rescale_building_type_to_households_with_report(
    cells: pd.DataFrame,
    building_type_cols: Sequence[str],
    household_total_col: str = control_spec.HH_TOTAL_CENSUS_COLUMN,
    parent_cols: Sequence[str] = DEFAULT_PARENT_COLS,
) -> tuple[pd.DataFrame, dict]:
    """Rescale the dwelling-based building-type columns of ``cells`` to the household total.

    Args:
        cells: 100 m cells carrying ``building_type_cols`` (dwelling counts per class),
            ``household_total_col`` and the ``parent_cols`` that are available.
        building_type_cols: the building-type class columns to rescale, e.g. the three
            ``building_type_*`` derived columns.
        household_total_col: the household count per cell.
        parent_cols: parent levels tried in this order for a cell with households but no
            dwelling count; a level absent from ``cells`` is skipped and named in the log.

    Returns:
        ``(result, report)``. ``result`` is a copy of ``cells`` whose ``building_type_cols`` are
        FLOAT targets ``household_total * dwellings_k / sum_k(dwellings)``; cells with a household
        total of 0 or NaN get 0. ``report`` (JSON-safe) holds ``cells_seen``,
        ``cells_with_households``, ``share_tiers`` (per tier ``own`` and per parent level used:
        ``cells`` and ``households``), ``fallback_cells`` and ``fallback_households`` (everything
        not on the ``own`` tier), ``partial_nan_cells`` and ``partial_nan_households`` (cells whose
        class vector is partly NaN, read as 0), ``target_sum_over_household_total_before`` and
        ``..._after`` (``None`` when the frame has no households) and ``levels_unavailable``.

    Raises:
        ValueError: a required column is absent, a count is negative, or a cell with
            households has no dwelling count at its own level or at any parent level.
    """
    building_type_cols = list(building_type_cols)
    required = [*building_type_cols, household_total_col]
    missing = [c for c in required if c not in cells.columns]
    if missing:
        raise ValueError(f"[{LOG_TAG}] required column(s) absent from the cells frame: {missing}")
    if not building_type_cols:
        raise ValueError(f"[{LOG_TAG}] no building-type columns given")

    levels = [c for c in parent_cols if c in cells.columns]
    unavailable = [c for c in parent_cols if c not in cells.columns]

    households = _numeric_nonnegative(cells, [household_total_col], household_total_col)[:, 0]
    dwellings = _numeric_nonnegative(cells, building_type_cols, "building-type dwelling count")
    dwelling_sum = dwellings.sum(axis=1)

    has_households = households > 0
    shares, tier_counts, tier_households, pending = _shares_by_tier(
        cells, dwellings, building_type_cols, households, has_households, levels)

    if pending.any():
        examples = cells.index[pending][:5].tolist()
        raise ValueError(
            f"[{LOG_TAG}] {int(pending.sum())} cell(s) with households have no dwelling count at "
            f"their own level or at any parent level {levels} (row labels e.g. {examples}); "
            "the building-type target cannot be derived. Fix the prepared-cell source."
        )

    targets = households[:, None] * shares
    targets[~has_households] = 0.0

    n_with_households = int(has_households.sum())
    n_fallback_cells = n_with_households - tier_counts["own"]
    household_total = float(households[has_households].sum())
    n_fallback_households = int(round(household_total - tier_households["own"]))
    log_fallback_rate(
        logger, f"{LOG_TAG}.cells", n_fallback_cells, n_with_households,
        what="cells without an own dwelling count took the dwelling shares of a parent level",
    )
    log_fallback_rate(
        logger, f"{LOG_TAG}.households", n_fallback_households, int(round(household_total)),
        what="households in those cells",
    )
    # Partly suppressed class vectors (some classes NaN, some reported) take the own-share
    # tier with NaN read as 0 (ASSUMPTION, ADR-0198 decision 5); counted so that this
    # assumption is never silent.
    partly_nan = _partly_nan(cells, building_type_cols, has_households)
    log_fallback_rate(
        logger, f"{LOG_TAG}.partial_nan_cells", int(partly_nan.sum()), n_with_households,
        what="cells with households whose building-type vector is partly NaN (NaN read as 0)",
    )
    log_fallback_rate(
        logger, f"{LOG_TAG}.partial_nan_households", int(round(float(households[partly_nan].sum()))),
        int(round(household_total)),
        what="households in those cells",
    )
    tier_text = _tier_text(tier_counts, tier_households)
    all_households = float(households.sum())
    ratio_before = float(dwelling_sum.sum()) / all_households if all_households else float("nan")
    ratio_after = float(targets.sum()) / all_households if all_households else float("nan")
    logger.info(
        "[%s] shares by level (%s); target sum / household total: before %.4f (dwellings), "
        "after %.4f; levels unavailable in the frame: %s",
        LOG_TAG, tier_text, ratio_before, ratio_after, unavailable or "none",
    )

    result = cells.copy()
    for position, column in enumerate(building_type_cols):
        result[column] = targets[:, position].astype("float64")
    report = {
        "cells_seen": int(len(cells)),
        "cells_with_households": n_with_households,
        "share_tiers": {
            name: {"cells": tier_counts[name], "households": tier_households[name]}
            for name in tier_counts
        },
        "fallback_cells": n_fallback_cells,
        "fallback_households": n_fallback_households,
        "partial_nan_cells": int(partly_nan.sum()),
        "partial_nan_households": int(round(float(households[partly_nan].sum()))),
        "target_sum_over_household_total_before": None if not all_households else ratio_before,
        "target_sum_over_household_total_after": None if not all_households else ratio_after,
        "levels_unavailable": list(unavailable),
    }
    return result, report


def one_two_family_surroundings(cells: pd.DataFrame, parent_cols: Sequence[str] = DEFAULT_PARENT_COLS,
                                household_total_col: str = control_spec.HH_TOTAL_CENSUS_COLUMN,
                                ) -> tuple[pd.Series, dict]:
    """Whether the surroundings of each cell are one/two-family houses (issue #927).

    ``True`` where the cell has at least as many one/two-family buildings as apartment buildings and
    at least as many as other buildings (a tie counts as one/two-family). The counts are buildings,
    not dwellings. A cell without a building count takes the sums of its 1 km parent, then of its
    Kreis (``parent_cols``; a level absent from ``cells`` is skipped and named in the log).

    Args:
        cells: 100 m cells with the ten columns of ``cell_building_signals.BUILDING_COUNT_COLS``
            (buildings), ``household_total_col`` (households) and the available ``parent_cols``.

    Returns:
        ``(flags, report)``. ``flags`` is a bool Series on the index of ``cells``. ``report``
        (JSON-safe) counts the cells with households in the keys of
        :func:`rescale_building_type_to_households_with_report` (``share_tiers`` holds the tier the
        building counts come from), plus ``one_two_family_cells`` and ``one_two_family_households``.
        A cell without households follows the same tiers but is not counted; without a building at any
        level its flag is ``True`` (a tie of zeros) and never an error.

    Raises:
        ValueError: a column is absent, a count is negative, or a cell with households has no
            building count at any level.
    """
    class_cols = [list(columns) for columns in BUILDING_COUNT_COLS.values()]
    building_cols = [column for columns in class_cols for column in columns]
    missing = [c for c in (*building_cols, household_total_col) if c not in cells.columns]
    if missing:
        raise ValueError(f"[{LOG_TAG}] surroundings: required column(s) absent from the cells frame: {missing}")
    levels = [c for c in parent_cols if c in cells.columns]
    unavailable = [c for c in parent_cols if c not in cells.columns]

    households = _numeric_nonnegative(cells, [household_total_col], household_total_col)[:, 0]
    counts = np.column_stack([
        _numeric_nonnegative(cells, columns, "building count").sum(axis=1) for columns in class_cols])
    has_households = households > 0
    shares, tier_counts, tier_households, pending = _shares_by_tier(
        cells, counts, list(BUILDING_COUNT_COLS), households, has_households, levels)
    if pending.any():
        examples = cells.index[pending][:5].tolist()
        raise ValueError(
            f"[{LOG_TAG}] {int(pending.sum())} cell(s) with households have no building count at "
            f"their own level or at any parent level {levels} (row labels e.g. {examples}); "
            "their surroundings cannot be derived. Fix the prepared-cell source.")
    # The flag of a cell without households steers no household, but a tenure count left in such a
    # cell must still lie on one side, so it follows the same tiers (outside the counts above).
    shares += _shares_by_tier(cells, counts, list(BUILDING_COUNT_COLS), households, ~has_households, levels)[0]
    one_two, apartment, other = (shares[:, list(BUILDING_COUNT_COLS).index(name)]
                                 for name in ("efh_zfh", "mfh", "sonst"))
    flags = (one_two >= apartment) & (one_two >= other)

    n_with_households = int(has_households.sum())
    household_total = float(households[has_households].sum())
    n_fallback_cells = n_with_households - tier_counts["own"]
    n_fallback_households = int(round(household_total - tier_households["own"]))
    partly_nan = _partly_nan(cells, building_cols, has_households)
    partial_nan_households = int(round(float(households[partly_nan].sum())))
    for name, count, total, what in (
            ("cells", n_fallback_cells, n_with_households,
             "cells without an own building count took the building counts of a parent level"),
            ("households", n_fallback_households, int(round(household_total)), "households in those cells"),
            ("partial_nan_cells", int(partly_nan.sum()), n_with_households,
             "cells with households whose building counts are partly NaN (NaN read as 0)"),
            ("partial_nan_households", partial_nan_households, int(round(household_total)),
             "households in those cells")):
        log_fallback_rate(logger, f"{LOG_TAG}.surroundings.{name}", count, total, what=what)
    in_one_two = has_households & flags
    logger.info(
        "[%s] surroundings by level (%s): one/two-family in %d of %d cells with households "
        "(%.0f of %.0f households); levels unavailable in the frame: %s",
        LOG_TAG, _tier_text(tier_counts, tier_households), int(in_one_two.sum()), n_with_households,
        float(households[in_one_two].sum()), household_total, unavailable or "none")
    report = {
        "cells_seen": int(len(cells)),
        "cells_with_households": n_with_households,
        "share_tiers": {name: {"cells": tier_counts[name], "households": tier_households[name]}
                        for name in tier_counts},
        "fallback_cells": n_fallback_cells,
        "fallback_households": n_fallback_households,
        "partial_nan_cells": int(partly_nan.sum()),
        "partial_nan_households": partial_nan_households,
        "one_two_family_cells": int(in_one_two.sum()),
        "one_two_family_households": float(households[in_one_two].sum()),
        "levels_unavailable": list(unavailable),
    }
    return pd.Series(flags, index=cells.index), report


def add_surroundings_targets(cells: pd.DataFrame, household_total_col: str = control_spec.HH_TOTAL_CENSUS_COLUMN,
                             parent_cols: Sequence[str] = DEFAULT_PARENT_COLS) -> tuple[pd.DataFrame, dict]:
    """Add the six household targets by surroundings (:data:`SURROUNDINGS_COLUMNS`) to the cells.

    Of the two household columns one holds the household total of the cell, the other 0. Each of the
    four tenure columns holds the owner or renter households of the cell (the current values of the
    tenure columns, so after the owner limit when it runs) where its surroundings apply, else 0. A
    missing household total counts 0 households; a missing tenure count stays missing on its side, so
    the later steps count it like that of the plain tenure control.

    Returns:
        ``(result, report)``: a copy of ``cells`` with six float columns and the report of
        :func:`one_two_family_surroundings`.

    Raises:
        ValueError: a tenure column is absent or negative, and the errors of
            :func:`one_two_family_surroundings`.
    """
    tenure_cols = [_OWNER_COLUMN, _RENTER_COLUMN]
    missing = [c for c in tenure_cols if c not in cells.columns]
    if missing:
        raise ValueError(f"[{LOG_TAG}] surroundings: required column(s) absent from the cells frame: {missing}")
    _numeric_nonnegative(cells, tenure_cols, "tenure household count")
    flags, report = one_two_family_surroundings(cells, parent_cols, household_total_col)
    applies = {SURROUNDINGS_ONE_TWO_FAMILY: flags, SURROUNDINGS_OTHER: ~flags}
    households = pd.Series(
        _numeric_nonnegative(cells, [household_total_col], household_total_col)[:, 0], index=cells.index)

    result = cells.copy()
    for column, here in applies.items():
        result[column] = households.where(here, 0.0)
    for column, (tenure_col, surroundings_col) in TENURE_BY_SURROUNDINGS.items():
        tenure = pd.to_numeric(cells[tenure_col], errors="coerce").astype("float64")
        result[column] = tenure.where(applies[surroundings_col], 0.0)
    return result, report


def surroundings_follow_columns(base_cols: Sequence[str]) -> dict[str, str]:
    """``{control column: source column}`` of the six controls present in ``base_cols``.

    The ``follow_cols`` of ``mid.control_cells.build_control_totals``: the integer target of a control
    is the integer household total, owner or renter count of its cell.
    """
    sources = {SURROUNDINGS_ONE_TWO_FAMILY: control_spec.HH_TOTAL_CENSUS_COLUMN,
               SURROUNDINGS_OTHER: control_spec.HH_TOTAL_CENSUS_COLUMN,
               **{name: tenure_col for name, (tenure_col, _) in TENURE_BY_SURROUNDINGS.items()}}
    return {name: source for name, source in sources.items() if name in set(base_cols)}
