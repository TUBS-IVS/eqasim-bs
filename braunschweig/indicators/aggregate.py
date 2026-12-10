"""Aggregation of person-level metrics to the long indicator table.

Every person-based indicator is a ratio of two sums over the residents of a cell (zone system x
zone x group dimension x group value), so the table keeps both: ``numerator``, ``denominator``
and ``value = numerator / denominator * factor``. Sums over persons are SAMPLE sums; a ratio of
two sample sums needs no scaling, a total does (``scale``: 1 / sample size).

``n_persons_sample`` is the number of sampled residents in the cell; ``low_sample`` flags cells
below ``indicators_min_persons_per_cell``. Such cells are kept (dropping them would bias every
later aggregation), but they must not be read as reliable.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

LONG_COLUMNS = [
    "indicator_id", "qualifier", "zone_system", "zone_id", "group_dimension", "group_value",
    "value", "unit", "numerator", "denominator", "n_persons_sample", "low_sample",
]


@dataclass(frozen=True)
class Ratio:
    """``value = sum(numerator) / sum(denominator) * factor`` over the residents of a cell."""
    indicator_id: str
    qualifier: str
    numerator: str
    denominator: str
    unit: str
    factor: float = 1.0


def cell_sums(persons: pd.DataFrame, metrics: list, zone_systems: list, group_dimensions: list,
              grid_group_dimensions: list) -> pd.DataFrame:
    """Sums of ``metrics`` and the person count per cell.

    ``persons`` holds one row per resident with a column per zone system, per group dimension and
    per metric. The 1 km grid is only crossed with ``grid_group_dimensions`` to keep the table at
    a size people can open.
    """
    parts = []
    for system in zone_systems:
        dimensions = grid_group_dimensions if system == "grid_1km" else group_dimensions
        for dimension in dimensions:
            grouped = persons.groupby([system, dimension], observed=True, sort=True)
            sums = grouped[metrics].sum()
            sums["n_persons_sample"] = grouped.size()
            sums = sums.reset_index().rename(columns={system: "zone_id", dimension: "group_value"})
            sums.insert(0, "zone_system", system)
            sums.insert(2, "group_dimension", dimension)
            parts.append(sums)
    frame = pd.concat(parts, ignore_index=True)
    frame["zone_id"] = frame["zone_id"].astype(str)
    frame["group_value"] = frame["group_value"].astype(str)
    return frame


def ratios_to_long(sums: pd.DataFrame, ratios: list, min_persons_per_cell: int) -> pd.DataFrame:
    parts = []
    keys = ["zone_system", "zone_id", "group_dimension", "group_value", "n_persons_sample"]
    for ratio in ratios:
        numerator = sums[ratio.numerator].astype(float)
        denominator = sums[ratio.denominator].astype(float)
        with np.errstate(divide="ignore", invalid="ignore"):
            value = np.where(denominator > 0, numerator / denominator * ratio.factor, np.nan)
        part = sums[keys].copy()
        part["indicator_id"] = ratio.indicator_id
        part["qualifier"] = ratio.qualifier
        part["value"] = value
        part["unit"] = ratio.unit
        part["numerator"] = numerator.to_numpy()
        part["denominator"] = denominator.to_numpy()
        parts.append(part)
    frame = pd.concat(parts, ignore_index=True)
    frame["low_sample"] = frame["n_persons_sample"] < int(min_persons_per_cell)
    return frame[LONG_COLUMNS]


def totals_to_long(rows: list) -> pd.DataFrame:
    """Rows of totals that are not ratios over residents (network, schedule, fleet).

    Each row is a dict with ``indicator_id, qualifier, zone_system, zone_id, value, unit`` and
    optionally ``numerator, denominator``; the group is ``all`` and the person count is empty.
    """
    frame = pd.DataFrame(rows)
    for column, default in (("group_dimension", "all"), ("group_value", "all"), ("numerator", np.nan),
                            ("denominator", np.nan), ("n_persons_sample", np.nan), ("low_sample", False)):
        if column not in frame:
            frame[column] = default
    return frame[LONG_COLUMNS]
