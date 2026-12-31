"""Spread between two runs that differ in the random seed only, and the limit derived from it (issue #938).

One full run is one random draw. Whether a third run is worse than the first can only be said against the
difference that chance alone makes. Two runs give a single difference per measure for the whole region, which is a
poor estimate; the solver areas are solved independently, so their differences are used one by one:

* ``d`` of an area is the summed error of the second run minus that of the first;
* the spread is the square root of the sum of the squared ``d``. ASSUMPTION: the areas are independent and the
  expected difference of an area is zero. Then the spread estimates the standard deviation of the difference
  between two equal runs for the whole region.

A random effect that all areas share (for example from the completed donors) is not in the spread. The observed
difference of the region therefore enters the limit as well (:func:`upper_limit`).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

COLUMNS = ("measure", "area", "error", "reference")


def _by_measure_and_area(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    missing = [c for c in COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"[run_spread] the {name} run lacks column(s) {missing}")
    if frame.empty or frame[["measure", "area"]].isna().any().any():
        raise ValueError(f"[run_spread] the {name} run is empty or has a row without measure or area")
    table = frame.assign(area=frame["area"].astype(str)).set_index(["measure", "area"])[["error", "reference"]].astype(float)
    if table.index.has_duplicates:
        raise ValueError(f"[run_spread] doubled rows in the {name} run: {table.index[table.index.duplicated()][:5].tolist()}")
    if not np.isfinite(table.to_numpy()).all():
        raise ValueError(f"[run_spread] the {name} run has missing or infinite values: "
                         f"{table.index[~np.isfinite(table.to_numpy()).all(axis=1)][:5].tolist()}")
    return table


def area_spread(first: pd.DataFrame, second: pd.DataFrame) -> pd.DataFrame:
    """Sums and spread of every measure of two runs.

    Args:
        first, second: one row per measure and area with ``measure``, ``area``, ``error`` (summed error of the area) and
            ``reference`` (summed reference of the area, 0 for a plain count).

    Returns:
        One row per measure, in the order of ``first``: ``measure``, ``first`` and ``second`` (summed error),
        ``reference`` and ``reference_second`` (summed reference of each run), ``difference`` (second minus first),
        ``spread`` and ``areas`` (number of areas). Everything is in the unit of ``error``.

    Raises:
        ValueError: the runs have different measures or areas, a row is doubled, or a value is missing or infinite.
    """
    one, two = _by_measure_and_area(first, "first"), _by_measure_and_area(second, "second")
    only = one.index.symmetric_difference(two.index)
    if len(only):
        raise ValueError(f"[run_spread] {len(only)} row(s) exist in one run only, e.g. {only[:5].tolist()}")
    two = two.reindex(one.index)
    table = pd.DataFrame({"first": one.error, "second": two.error, "reference": one.reference, "reference_second": two.reference,
                          "squared": (two.error - one.error) ** 2, "areas": 1})
    table = table.groupby(level="measure", sort=False).sum()
    table["difference"] = table["second"] - table["first"]
    table["spread"] = np.sqrt(table.pop("squared"))
    return table.reset_index()[["measure", "first", "second", "reference", "reference_second", "difference", "spread", "areas"]]


def relative_to_reference(table: pd.DataFrame) -> pd.DataFrame:
    """The table of :func:`area_spread` as values = summed error / summed reference.

    Columns ``measure``, ``value_first``, ``value_second`` (each over its own reference), ``difference`` (of the two
    values) and ``spread`` (over the reference of the first run). The unit is that of error over reference: a
    share, or years where the error is weighted with the reference.
    """
    if not (table[["reference", "reference_second"]] > 0).all().all():
        raise ValueError("[run_spread] measures without a positive reference: "
                         f"{table.measure[~(table[['reference', 'reference_second']] > 0).all(axis=1)].tolist()}")
    first, second = table["first"] / table.reference, table["second"] / table.reference_second
    return pd.DataFrame({"measure": table.measure, "value_first": first, "value_second": second,
                         "difference": second - first, "spread": table.spread / table.reference})


def upper_limit(first: float, difference: float, spread: float, *, factor: float = 3.0, relative_floor: float = 0.01,
                absolute_floor: float = 0.0) -> float:
    """Largest value of a third run that still counts as "not worse" than ``first``.

    ``first`` plus the largest of ``factor`` times the spread, the absolute observed difference, ``relative_floor`` times
    ``first`` and ``absolute_floor``. All values are in the same unit. ASSUMPTION: the factor and both floors are set, not measured.
    """
    values = (first, difference, spread, factor, relative_floor, absolute_floor)
    if not all(math.isfinite(v) for v in values) or min(first, spread, factor, relative_floor, absolute_floor) < 0:
        raise ValueError(f"[run_spread] no limit from {values}: finite values are needed, all but the difference not negative")
    return first + max(factor * spread, abs(difference), relative_floor * first, absolute_floor)
