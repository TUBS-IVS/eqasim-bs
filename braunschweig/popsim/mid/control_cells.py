"""Control-cell loading and control-total construction for the popsim mid stage.

- ``control_base_columns``  -- the control_field base columns from the control spec
- ``load_control_cells``    -- a TARGETED load of only the needed cell columns
- ``filter_zgb_cells``      -- restrict the national grid to the ZGB Kreise
- ``build_control_totals``  -- per-geography suffixed, hierarchically integerized

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.

``SUFFIX_100M`` / ``SUFFIX_1KM`` moved here alongside ``build_control_totals``
(their only consumer in the original module) rather than staying in
``__init__.py``: submodules must not import from the package ``__init__``
(#267 split constraint), so a constant used exclusively by one moved function
travels with it. Both are re-exported from ``__init__.py`` so the public
namespace is unchanged.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable, Mapping, Sequence, Union

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from braunschweig.popsim import cells as cellmod
from braunschweig.popsim import controls as ctrl
from braunschweig.popsim import prepared_cells
from braunschweig.popsim.household_less_cells import move_persons_to_household_cells

logger = logging.getLogger(__name__)

SUFFIX_100M = "_ZENSUS100m"
SUFFIX_1KM = "_ZENSUS1km"

# Cell columns always loaded in addition to the control bases: the population
# total (for parent selection / diagnostics), the ARS key (for the ZGB filter),
# and RegioStaR7 (for Phase 4B donor stratification by urban/rural class).
_EXTRA_CELL_COLUMNS = ("POP_TOTAL_100m_adj", "RegionalSchlussel_ARS", "RegioStaR7")
_ARS_COLUMN = "RegionalSchlussel_ARS"


# --------------------------------------------------------------------------- #
# Control spec
# --------------------------------------------------------------------------- #

def control_base_columns(controls_df: pd.DataFrame, geography: str) -> list[str]:
    """Return the distinct control_field base names for a geography (suffix off).

    The control spec's ``control_field`` is ``<base>_<geography>`` (e.g.
    ``M_AGE_0_9_agg_ZENSUS100m``); the base (``M_AGE_0_9_agg``) is the prepared
    cell column the control counts.
    """
    rows = controls_df[controls_df["geography"] == geography]
    suffix = f"_{geography}"
    bases = [
        cf[: -len(suffix)] if cf.endswith(suffix) else cf
        for cf in rows["control_field"]
    ]
    return list(dict.fromkeys(bases))


# --------------------------------------------------------------------------- #
# Cells
# --------------------------------------------------------------------------- #

def load_control_cells(
    parquet_path: Union[str, Path],
    base_cols: Sequence[str],
) -> pd.DataFrame:
    """Load ONLY the needed columns of the prepared cell parquet (performant).

    Reads the grid id + the control base columns + the population total + the ARS
    key (matching cleaned names back to the raw parquet columns), instead of all
    ~570 columns x 3.1 M rows. Attaches ``ZENSUS1km`` / ``STAAT`` / ``WELT``.
    """
    raw_cols = pq.ParquetFile(parquet_path).schema.names
    clean_to_raw: dict[str, str] = {}
    for raw in raw_cols:
        clean_to_raw.setdefault(prepared_cells.clean_col_name(raw), raw)

    id_raw = raw_cols[0]  # GITTER_ID_100m is the first column
    raw_needed = [id_raw]
    for clean in [*base_cols, *_EXTRA_CELL_COLUMNS]:
        raw = clean_to_raw.get(clean)
        if raw is not None and raw not in raw_needed:
            raw_needed.append(raw)

    # RegioStaR7 is optional (graceful): older prepared-cell parquets do not
    # carry it. Without it the stage-B chain matching loses its spatial key and
    # falls back to the 4-key attribute list, so the absence is logged (info,
    # not warn -- the load itself is fully usable).
    if "RegioStaR7" not in clean_to_raw:
        logger.info(
            "[popsim.mid] cells parquet %s carries no 'RegioStaR7' column; "
            "proceeding without it (synthetic persons get no home-cell RS7; "
            "stage-B chain matching falls back to the non-spatial key list).",
            parquet_path,
        )

    df = pd.read_parquet(parquet_path, columns=raw_needed)
    df.columns = [prepared_cells.clean_col_name(c) for c in df.columns]
    df = df.rename(columns={prepared_cells.clean_col_name(id_raw): "ZENSUS100m"})
    df["ZENSUS1km"] = df["ZENSUS100m"].map(cellmod.derive_1km_parent_id)
    df["STAAT"] = 1
    df["WELT"] = 1
    return df


def filter_zgb_cells_with_report(
    cells: pd.DataFrame,
    kreis_ars5: Iterable[str],
    *,
    ars_col: str = _ARS_COLUMN,
) -> tuple[pd.DataFrame, dict]:
    """Restrict the national grid to the cells whose Kreis (ARS-5) is in scope, with counts.

    The cell ARS is the 12-digit Regionalschluessel; the Kreis is its first five
    digits.

    Returns:
        ``(filtered, report)``: ``filtered`` is a copy of the in-scope cells; ``report`` holds
        ``cells_seen``, ``cells_kept``, ``cells_dropped`` (out-of-scope cells) and
        ``kreise_in_scope`` (the number of distinct Kreis codes asked for).

    Raises:
        ValueError: ``ars_col`` is absent from ``cells``.
    """
    if ars_col not in cells.columns:
        raise ValueError(
            f"cells frame has no ARS column {ars_col!r}; cannot filter to ZGB Kreise."
        )
    kreise = {str(k) for k in kreis_ars5}
    ars = cells[ars_col].astype(str).str.zfill(12)
    filtered = cells[ars.str[:5].isin(kreise)].copy()
    report = {
        "cells_seen": int(len(cells)),
        "cells_kept": int(len(filtered)),
        "cells_dropped": int(len(cells) - len(filtered)),
        "kreise_in_scope": len(kreise),
    }
    logger.info(
        "[popsim.mid] ZGB cell filter: kept %d of %d cells, dropped %d (outside %d Kreise)",
        report["cells_kept"], report["cells_seen"], report["cells_dropped"], len(kreise))
    return filtered, report


def filter_zgb_cells(
    cells: pd.DataFrame,
    kreis_ars5: Iterable[str],
    *,
    ars_col: str = _ARS_COLUMN,
) -> pd.DataFrame:
    """Restrict the national grid to the cells whose Kreis (ARS-5) is in scope.

    Same filter as ``filter_zgb_cells_with_report``, which also returns the counts.
    """
    return filter_zgb_cells_with_report(cells, kreis_ars5, ars_col=ars_col)[0]


# --------------------------------------------------------------------------- #
# Control totals (notebook-faithful: per-geography suffix, integerized)
# --------------------------------------------------------------------------- #

# ASSUMPTION: more than this share of the persons of a batch in cells without a household means that the household
# column is broken. Some persons always stay in such cells, because large ones (mostly homes) keep theirs by design;
# the highest share of a batch lies far below (docs/runs/cell-file-v8-2026-12-25.yml).
HOUSEHOLD_LESS_PERSONS_WARN_SHARE = 0.10


def _log_household_less_report(move_report: dict, persons: float) -> None:
    """Log the household-less-cell move; warn when many of all ``persons`` stay without one (no silent fallback)."""
    left = (move_report["large_cell_persons"]
            + move_report["persons_in_parents_without_households"])
    message = (
        "[popsim.controls] household-less cells: moved %.0f persons from %d cells; left: "
        "%d large cells (%.0f persons), %d cells in %d squares without households (%.0f persons)")
    args = (
        move_report["persons_moved"], move_report["donor_cells"],
        move_report["large_cells"], move_report["large_cell_persons"],
        move_report["stuck_cells"], move_report["parents_without_households"],
        move_report["persons_in_parents_without_households"])
    if left > HOUSEHOLD_LESS_PERSONS_WARN_SHARE * persons:
        logger.warning(
            message + ". %.0f of %.0f persons stay in cells without a household -- check the household column.",
            *args, left, persons)
    else:
        logger.info(message, *args)


def _rounded_parent_totals(work: pd.DataFrame, col: str, parent_col: str) -> dict:
    """``{parent: round(sum of col)}``, the default target of ``integerize_within_parents``."""
    return {parent: int(round(float(group[col].sum())))
            for parent, group in work.groupby(parent_col, sort=False)}


def _check_follow_columns(work: pd.DataFrame, base_cols: Sequence[str], follow_cols: Mapping[str, str]) -> None:
    """Raise ``ValueError`` when a control of ``follow_cols`` or a source column is absent."""
    not_base = [c for c in follow_cols if c not in base_cols]
    if not_base:
        raise ValueError(f"follow_cols names controls that are not among the base columns: {not_base}")
    absent = sorted({source for source in follow_cols.values() if source not in work.columns})
    if absent:
        raise ValueError(f"source column(s) {absent} of follow_cols are absent from the cells frame")


def _follow_sources(work: pd.DataFrame, follow_cols: Mapping[str, str], source_integers: Mapping[str, np.ndarray],
                    cell_col: str) -> dict[str, np.ndarray]:
    """``{control: integer target}``: the integer source where the float target is above 0, else 0.

    Raises ``ValueError`` naming the cells whose integer source is above 0 while not exactly one of
    its controls has a positive float target: the source would be lost or counted twice.
    """
    integers = {}
    for source, source_values in source_integers.items():
        controls = [c for c, s in follow_cols.items() if s == source]
        positive = work[controls].to_numpy(dtype="float64") > 0
        wrong = (source_values > 0) & (positive.sum(axis=1) != 1)
        if wrong.any():
            raise ValueError(
                f"[popsim.controls] {int(wrong.sum())} cell(s) have an integer {source!r} above 0 but not "
                f"exactly one positive target among {controls}, for example "
                f"{work.loc[wrong, cell_col].head(5).tolist()}")
        for position, control in enumerate(controls):
            integers[control] = np.where(positive[:, position], source_values, 0)
    return integers


def build_control_totals(
    per_cell_targets: pd.DataFrame,
    geo_crosswalk: pd.DataFrame,
    base_cols: Sequence[str],
    *,
    cell_col: str = "ZENSUS100m",
    parent_col: str = "ZENSUS1km",
    household_total_col: str | None = None,
    person_cols: Sequence[str] = (),
    threshold_cols: Sequence[str] | None = None,
    move_persons_max: float | None = None,
    report: dict | None = None,
    follow_cols: Mapping[str, str] | None = None,
) -> dict[str, pd.DataFrame]:
    """Build the four control-total tables with per-geography suffixed columns.

    Each base column is integerized within its 1 km parent (largest-remainder), so
    the integer 100 m values sum exactly to the 1 km total; the 100 m columns are
    suffixed ``_ZENSUS100m`` and the 1 km totals ``_ZENSUS1km``. STAAT / WELT carry
    only the geography key (no controls), matching the notebook + control spec.

    Household-less cells (#659): with ``move_persons_max`` set (a person count, e.g. 20), the
    persons of a cell without households and with fewer than ``move_persons_max`` persons over
    ``threshold_cols`` (default ``person_cols``) move to the household cells of the same 1 km
    parent before the person columns are integerized
    (``household_less_cells.move_persons_to_household_cells``). The household total column
    ``household_total_col`` is integerized first and its integer values drive the move; both it
    and ``person_cols`` must be base columns. The stage passes the 22 age x sex bands plus the
    ten ``EMPLOYED_*_agg`` columns as ``person_cols`` and the 22 age bands as
    ``threshold_cols``. A base column that is not in ``person_cols`` is NOT moved: it stays in
    the donor cell, so the caller must pass EVERY person-count column as ``person_cols`` (the
    stage passes the age bands and the employed grid). Raises ``ValueError`` when
    ``move_persons_max`` is not positive, ``person_cols`` is empty or a ``threshold_cols`` entry
    is not a base column. The person columns are integerised to their rounded PRE-move parent
    totals, so the move cannot shift a 1 km total through float drift; the report key
    ``max_parent_sum_change`` (integer 1 km total after the move minus before, largest absolute
    value over the person columns) is 0 by construction, and a non-zero value raises.
    The move report is written into ``report`` (updated in place) when given.
    With ``move_persons_max`` None the output is exactly that of the plain build.

    Controls that follow a source (#927): ``follow_cols`` maps a control column to a source column
    of ``per_cell_targets`` that need not be a control itself. The source is integerized like a
    control; the integer 100 m target of the control is that integer where its float target is
    above 0, else 0, and the 1 km value is the sum. So the controls that split one count (the
    surroundings of the households, owners or renters of a cell) add up to it exactly, which
    rounding each column alone does not give. A cell whose integer source is above 0 and that has
    not exactly one positive control for it raises. ``None`` leaves the output unchanged.
    """
    move_persons = move_persons_max is not None
    if move_persons:
        if move_persons_max <= 0:
            raise ValueError(f"move_persons_max must be positive, got {move_persons_max}")
        if not len(person_cols):
            raise ValueError(
                "move_persons_max needs person_cols (every person-count column to move); "
                "got none")
        not_base = [c for c in (household_total_col, *person_cols) if c not in base_cols]
        if household_total_col is None or not_base:
            raise ValueError(
                "move_persons_max needs household_total_col and person_cols among the base "
                f"columns; got household_total_col={household_total_col!r}, "
                f"not in base columns: {not_base}")
        bad_threshold = [c for c in (threshold_cols or ()) if c not in base_cols]
        if bad_threshold:
            raise ValueError(
                f"threshold_cols {bad_threshold} are not among the base columns / person_cols")
    parent_of = geo_crosswalk.set_index(cell_col)[parent_col]
    work = per_cell_targets.copy()
    work[parent_col] = work[cell_col].map(parent_of)

    # Zensus 2022 suppresses (Geheimhaltung) some per-cell aggregates: an inhabited
    # 100 m cell can carry a NaN in a control count column. largest_remainder_round
    # cannot integerize NaN, so the missing counts are filled with 0 (the cell
    # contributes no recorded units of that category to the control). This is made
    # observable per the no-silent-fallback policy: the affected cell count and rate
    # are logged, and a high rate (> 1 %) is flagged as a likely data/load problem
    # rather than genuine Zensus suppression.
    follow_cols = dict(follow_cols or {})
    _check_follow_columns(work, base_cols, follow_cols)
    extra_sources = [c for c in dict.fromkeys(follow_cols.values()) if c not in base_cols]
    n_cells = len(work)
    for col in [*base_cols, *extra_sources]:
        n_nan = int(work[col].isna().sum())
        if n_nan:
            rate = n_nan / n_cells if n_cells else 0.0
            message = (
                "[popsim.controls] control column %r has %d/%d (%.3f%%) NaN cells "
                "(Zensus suppression); filling with 0."
            )
            if rate > 0.01:
                logger.warning(
                    message + " High rate -- check the prepared cell parquet load.",
                    col, n_nan, n_cells, 100.0 * rate,
                )
            else:
                logger.info(message, col, n_nan, n_cells, 100.0 * rate)
            work[col] = work[col].fillna(0)

    if move_persons:
        # The integer households decide who is household-less; the float persons keep their
        # 1 km sums through the move, so the integerisation below rounds the same parent totals.
        published_households = work[household_total_col].astype("float64")
        households_int = ctrl.integerize_within_parents(
            work, value_col=household_total_col, parent_col=parent_col)
        work[household_total_col] = households_int
        # Rounded pre-move parent totals of the person columns: the integerisation below keeps
        # them, so float drift of the moved sums cannot flip a 1 km total by one.
        pre_move_totals = {col: _rounded_parent_totals(work, col, parent_col)
                           for col in person_cols}
        moved, move_report = move_persons_to_household_cells(
            work, parent_col=parent_col, households=households_int,
            person_cols=list(person_cols), threshold_cols=threshold_cols,
            max_persons=move_persons_max, published_households=published_households)
        work = moved
    else:
        pre_move_totals = {}

    def integers_of(col: str) -> np.ndarray:
        return ctrl.integerize_within_parents(
            work, value_col=col, parent_col=parent_col, targets=pre_move_totals.get(col)).to_numpy()

    source_integers = {source: integers_of(source) for source in dict.fromkeys(follow_cols.values())}
    following = _follow_sources(work, follow_cols, source_integers, cell_col)
    df_100m = pd.DataFrame({cell_col: work[cell_col].to_numpy()})
    for col in base_cols:
        df_100m[f"{col}{SUFFIX_100M}"] = (
            following[col] if col in following
            else source_integers[col] if col in source_integers else integers_of(col))

    if move_persons:
        max_change = 0
        parents = work[parent_col].to_numpy()
        for col, totals in pre_move_totals.items():
            after = df_100m[f"{col}{SUFFIX_100M}"].groupby(parents, sort=False).sum()
            change = (after - pd.Series(totals).reindex(after.index)).abs().max()
            max_change = max(max_change, int(change) if len(after) else 0)
        if max_change:
            raise RuntimeError(
                f"[popsim.controls] the household-less-cell move changed a 1 km person total by "
                f"{max_change}; the integerisation must keep the pre-move parent totals")
        move_report["max_parent_sum_change"] = max_change
        _log_household_less_report(move_report, float(work[list(threshold_cols or person_cols)].to_numpy().sum()))
        if report is not None:
            report.update(move_report)

    df_100m[parent_col] = work[parent_col].to_numpy()
    cols_100m = [f"{c}{SUFFIX_100M}" for c in base_cols]
    df_1km = df_100m.groupby(parent_col, sort=False)[cols_100m].sum().reset_index()
    df_1km = df_1km.rename(
        columns={f"{c}{SUFFIX_100M}": f"{c}{SUFFIX_1KM}" for c in base_cols}
    )

    return {
        "ZENSUS100m": df_100m.drop(columns=[parent_col]),
        "ZENSUS1km": df_1km,
        "STAAT": pd.DataFrame([{"STAAT": 1, "WELT": 1}]),
        "WELT": pd.DataFrame([{"WELT": 1}]),
    }
