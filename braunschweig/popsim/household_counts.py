"""Check expanded households against the integer controls supplied to PopulationSim."""

from pathlib import Path

import pandas as pd

from braunschweig.popsim.folders import GEO_100M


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
