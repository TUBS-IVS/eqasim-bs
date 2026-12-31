"""Check expanded households against the integer controls supplied to PopulationSim."""

from pathlib import Path

import pandas as pd

from braunschweig.popsim.batch import HOUSEHOLD_MARGINS_RECORD, INTEGERIZER_PATH_RECORD
from braunschweig.popsim.folders import GEO_100M, GEO_1KM

# PopulationSim writes these columns in order. A truncated penultimate field
# can still parse as a valid integer when pandas pads the last field with NaN.
_MARGIN_COLUMNS = (
    "geography", "trace_label", "zones", "trigger", "path", "cell_floor_excess",
    "donor_floor_excess", "cell_diff", "donor_diff", "withdrawn_units", "reopened_units", "elapsed_s",
)


def compare_household_counts(targets: pd.Series, placed: pd.DataFrame) -> pd.DataFrame:
    """Count household instances in target order, including cells with no placements."""
    if not targets.index.is_unique or targets.index.hasnans:
        raise ValueError(f"Household targets need unique, non-null {GEO_100M} IDs.")
    if (not (pd.api.types.is_integer_dtype(targets) or pd.api.types.is_float_dtype(targets))
            or targets.isna().any() or (targets < 0).any() or (targets >= 2**63).any()
            or (targets % 1 != 0).any()):
        raise ValueError("Household targets must be finite non-negative integers in int64 range.")
    if GEO_100M not in placed:
        raise ValueError(f"Missing placement column {GEO_100M}.")
    cells = placed[GEO_100M]
    unknown = cells[~cells.isin(targets.index)]
    if not unknown.empty:
        raise ValueError(f"Unknown {GEO_100M} placements: {unknown.unique()[:5].tolist()}")
    result = targets.astype("int64").rename_axis(GEO_100M).to_frame("target_h")
    result["actual_h"] = cells.value_counts(sort=False).reindex(targets.index, fill_value=0)
    result["difference"] = result.actual_h - result.target_h
    return result


def read_batch_targets(work_dir, field: str, expected_cells: pd.Series) -> pd.Series:
    """Read the exact post-rounding controls, checking coverage independently of output."""
    tables = [
        pd.read_csv(path, usecols=[GEO_100M, field], dtype={GEO_100M: str}).set_index(GEO_100M)[field]
        for path in sorted(Path(work_dir).glob(f"batch_*/data/control_totals_{GEO_100M}.csv"))
    ]
    if not tables:
        raise ValueError(f"No {GEO_100M} household targets found in {work_dir}.")
    targets = pd.concat(tables, verify_integrity=True)
    if not expected_cells.is_unique or set(targets.index) != set(expected_cells):
        raise ValueError(f"Batch household targets do not cover the input {GEO_100M} cells exactly.")
    return targets


def _check_repair_paths(rows: pd.DataFrame, households: pd.DataFrame, outcomes: pd.Series, path: Path) -> None:
    """Validate a parent outcome against the fork's choice of repair path."""
    excess = rows[["cell_floor_excess", "donor_floor_excess"]]
    allocated = rows.trace_label.map(households["sum"])
    # An overfull cell already contains at least its target plus its excess.
    # Floors left after withdrawals occupy slots unavailable to reopened links.
    minimum = rows.trace_label.map(households["min"])
    retained = (minimum + rows.cell_floor_excess - rows.withdrawn_units).clip(lower=0)
    retained = retained.where(rows.cell_floor_excess.gt(0), 0)
    repaired = rows.trigger.isin(["floor_excess", "mismatch"])
    valid_path = (
        (rows.trigger.eq("valid") & rows.path.eq("unchanged") & rows.withdrawn_units.eq(0))
        | (rows.trigger.eq("empty") & rows.path.eq("empty") & rows.zones.eq(0))
        | (repaired & rows.path.isin(["ceil", "expanded", "reopened"]))
    )
    # Each margin bounds the floor sum by its total plus its excess.
    # A withdrawal can resolve excess in both margins at once.
    lower = excess.max(axis=1)
    # A single cell receives the entire donor total. Direct floor repairs
    # bypass the ordinary solver and therefore cannot be sequential fallbacks.
    single = rows.zones.eq(1)
    direct = rows.trigger.eq("floor_excess")
    if (not valid_path.all() or (direct != lower.gt(0)).any()
            or (rows.path.eq("expanded") & rows.trace_label.map(households["max"]).le(1)).any()
            or (single & rows.withdrawn_units.ne(rows.donor_floor_excess)).any()
            or (direct & rows.trace_label.map(outcomes).ne("simultaneous")).any()
            or (rows.withdrawn_units < lower).any()
            or (rows.withdrawn_units - excess.min(axis=1) > allocated).any()
            or (rows.path.eq("reopened") != rows.reopened_units.gt(0)).any()
            or (rows.reopened_units > allocated - retained).any()):
        raise ValueError(f"Inconsistent household repair record in {path}")


def _check_solver_calls(paths: pd.DataFrame, rows: pd.DataFrame, parents: pd.DataFrame, path: Path,
                        occupied: pd.Series) -> None:
    """Match the regular and retry calls to each occupied parent."""
    calls = paths.loc[paths.row_type.eq("call") & paths.kind.eq("simul")]
    initial = calls.loc[calls.trace_label.str.startswith(GEO_1KM + "_", na=False)]
    called = initial.set_index("trace_label").zones.sort_index()
    ordinary = rows.loc[rows.trigger.isin(["valid", "mismatch"])]
    needed = ordinary.set_index("trace_label").zones.sort_index()
    successful = ("OPTIMAL", "FEASIBLE")
    reported = parents.set_index("trace_label")
    first_success = initial.trace_label.map(reported.outcome).eq("simultaneous")
    if (not called.index.equals(needed.index) or not called.eq(needed).all()
            or initial.status.isna().any() or not initial.status.isin(successful).eq(first_success).all()):
        raise ValueError(f"Inconsistent household solver calls in {path}")

    retry = calls.loc[calls.trace_label.str.startswith("retry_" + GEO_1KM + "_", na=False)]
    retried = retry.set_index("trace_label").sort_index()
    retried.index = retried.index.str.removeprefix("retry_")
    is_retry = reported.outcome.isin(["retry_simultaneous", "sequential_retry_failed"])
    expected = reported.loc[is_retry].sort_index()
    # The fork retries only if at least two, but not all, zones were feasible.
    if (not retried.index.equals(expected.index) or not retried.zones.ge(2).all()
            or not retried.zones.lt(expected.zones).all() or not retried.zones.mod(1).eq(0).all()
            or not expected.rounded_zones.eq(expected.zones - retried.zones).all()
            or retried.status.isna().any()
            or not retried.status.isin(successful).eq(expected.outcome.eq("retry_simultaneous")).all()):
        raise ValueError(f"Inconsistent household solver retries in {path}")
    other = reported.loc[~is_retry]
    rounded = other.outcome.map({"simultaneous": 0, "sequential_no_infeasible_subzones": 0})
    rounded = rounded.mask(other.outcome.eq("smart_round_all_subzones"), other.zones)
    rounded = rounded.mask(other.outcome.eq("sequential_single_feasible_subzone"), other.zones - 1)
    if rounded.isna().any() or not other.rounded_zones.eq(rounded).all():
        raise ValueError(f"Inconsistent household rounded zone count in {path}")

    # A failed simultaneous solve first runs every occupied cell individually.
    # A failed backstopped attempt requires an ordinary call for the same cell.
    fallback = reported.loc[reported.outcome.ne("simultaneous")]
    labels = GEO_1KM + "_" + occupied
    labels = labels[labels.isin(fallback.index)]
    labels.index = labels + "_" + GEO_100M + "_" + labels.index
    singles = paths.loc[paths.row_type.eq("call") & paths.kind.eq("single")].set_index("trace_label").status
    prefix = GEO_1KM + "_"
    ordinary_calls = singles[singles.index.str.startswith(prefix, na=False)]
    backed = singles[singles.index.str.startswith("backstopped_" + prefix, na=False)]
    backed.index = backed.index.str.removeprefix("backstopped_")
    final = pd.concat([ordinary_calls, backed[backed.isin(successful)]])
    if (backed.index.has_duplicates or backed.isna().any() or not backed.index.isin(labels.index).all()
            or final.index.has_duplicates or final.isna().any()
            or not final.index.sort_values().equals(labels.index.sort_values())):
        raise ValueError(f"Inconsistent household single calls in {path}")
    failed = (~final.isin(successful)).groupby(labels).sum()
    if not fallback.rounded_zones.eq(failed.reindex(fallback.index)).all():
        raise ValueError(f"Inconsistent household single outcomes in {path}")


def summarize_repairs(work_dir, field: str) -> dict:
    """Count last-level repairs separately from solver fallbacks, including reused batches."""
    records = []
    for controls in sorted(Path(work_dir).glob(f"batch_*/data/control_totals_{GEO_100M}.csv")):
        path = controls.parent.parent / HOUSEHOLD_MARGINS_RECORD
        rows = pd.read_csv(path, dtype={"trace_label": str})
        if (tuple(rows.columns) != _MARGIN_COLUMNS or rows.isna().any().any()
                or not isinstance(rows.index, pd.RangeIndex)):
            raise ValueError(f"Incomplete household margin record in {path}")
        paths = pd.read_csv(controls.parent.parent / INTEGERIZER_PATH_RECORD,
                            usecols=["geography", "row_type", "kind", "trace_label", "zones", "outcome",
                                     "status", "rounded_zones"],
                            dtype={"trace_label": str})
        parents = paths.loc[paths.row_type.eq("outcome") & paths.geography.eq(GEO_100M)
                            & paths.outcome.ne("single_failed_smart_round")]
        # Either output can be truncated on retry. Derive the expected parent
        # labels and positive zone counts from the inputs, independently of both.
        walk = pd.read_csv(controls.with_name("geo_cross_walk.csv"), dtype=str,
                           usecols=[GEO_100M, GEO_1KM]).set_index(GEO_100M, verify_integrity=True)
        targets = pd.read_csv(controls, usecols=[GEO_100M, field], dtype={GEO_100M: str}).set_index(
            GEO_100M, verify_integrity=True)[field]
        if (set(walk.index) != set(targets.index) or walk[GEO_1KM].isna().any()
                or targets.isna().any() or (targets < 0).any() or (targets % 1 != 0).any()):
            raise ValueError(f"Invalid household control or crosswalk in {controls.parent}")
        occupied = walk.loc[targets[targets > 0].index, GEO_1KM]
        expected = (GEO_1KM + "_" + occupied).value_counts().sort_index()
        outcomes = parents.set_index("trace_label").zones.sort_index()
        actual = rows.set_index("trace_label").zones.sort_index()
        for recorded in (outcomes, actual):
            if not recorded.index.equals(expected.index) or not recorded.eq(expected).all():
                raise ValueError(f"Household records disagree with expected parent outcomes in {path}")
        if (rows.empty or not rows.geography.eq(GEO_100M).all() or rows.trace_label.isna().any()
                or rows.trace_label.duplicated().any()
                or not rows.trigger.isin(["valid", "empty", "floor_excess", "mismatch"]).all()
                or not rows[["cell_diff", "donor_diff"]].eq(0).all().all()):
            raise ValueError(f"Invalid household margin outcomes in {path}")
        units = rows[["withdrawn_units", "reopened_units", "cell_floor_excess", "donor_floor_excess"]]
        if units.isna().any().any() or (units < 0).any().any() or (units % 1 != 0).any().any():
            raise ValueError(f"Invalid household repair counts in {path}")
        _check_solver_calls(paths, rows, parents, path, occupied)
        households = targets.loc[occupied.index].groupby(GEO_1KM + "_" + occupied).agg(["sum", "min", "max"])
        _check_repair_paths(rows, households, parents.set_index("trace_label").outcome, path)
        records.append(rows)
    if not records:
        raise ValueError(f"No household margin records found in {work_dir}.")
    all_rows = pd.concat(records, ignore_index=True)
    triggers = all_rows.trigger.value_counts()
    excess = int(triggers.get("floor_excess", 0))
    mismatch = int(triggers.get("mismatch", 0))
    return {"parents": len(all_rows), "repaired": excess + mismatch, "floor_excess": excess,
            "mismatch": mismatch, "withdrawn_units": int(all_rows.withdrawn_units.sum()),
            "reopened_units": int(all_rows.reopened_units.sum())}


def check_household_counts(context, targets: pd.Series, placed: pd.DataFrame, phase: str) -> None:
    """Keep the per-cell evidence even when a mismatch stops the trial."""
    counts = compare_household_counts(targets, placed)
    path = Path(context.path()) / f"household_counts_{phase}.csv"
    counts.to_csv(path)
    wrong = int(counts.difference.ne(0).sum())
    absolute = int(counts.difference.abs().sum())
    context.set_info(f"popsim_household_counts_{phase}", {
        "cells": len(counts), "wrong_cells": wrong, "absolute_difference": absolute})
    if wrong:
        raise RuntimeError(
            f"Household counts {phase}: {wrong}/{len(counts)} cells differ, "
            f"absolute difference {absolute}. See {path}.")
