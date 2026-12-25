"""Concentration at the home of every resident and its distribution by person group (#760, ADR-0297 P7).

Pure functions. The value is the OUTDOOR annual-mean NOx increment at the home address: static, no activity
chain and no infiltration.

Facade rule: home coordinates are building centroids, and the GRAL authors advise against concentrations
directly at facades (Recommendation guide 21.09, section 2: one grid point shall lie between the point of
interest and the wall). A home therefore takes the value of the nearest outdoor cell whose neighbourhood of
``clearance_cells`` cells in every direction is outdoor too. The evaluation area selects the HOMES. The cell of a home
near its edge may lie up to the maximum distance beyond it: the nearest cell describes the home better than a farther
one, and the border strip is much wider than that distance.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.ndimage import binary_erosion
from scipy.spatial import cKDTree

from braunschweig.immission import domain as _domain
from braunschweig.indicators import groups as _groups

VALUE_COLUMNS = ["mean_increment_ug_m3", "p10_ug_m3", "p50_ug_m3", "p90_ug_m3"]
TABLE_COLUMNS = ["dimension", "group", "persons_study_area", "persons_evaluation_area", "persons_with_value",
                 "persons_without_value", "persons_shifted", *VALUE_COLUMNS, "mean_shift_distance_meters",
                 "below_minimum_group_size"]


def clear_cells(field: np.ndarray, clearance_cells: int) -> np.ndarray:
    """Outdoor (finite) cells whose square neighbourhood is outdoor; cells beyond the grid do not count."""
    outdoor = np.isfinite(field)
    if clearance_cells == 0:
        return outdoor
    size = 2 * clearance_cells + 1
    return binary_erosion(outdoor, structure=np.ones((size, size), dtype=bool), border_value=0)


def home_values(x, y, field: np.ndarray, domain: _domain.Domain, *, clearance_cells: int,
                maximum_distance_meters: float) -> pd.DataFrame:
    """One row per home: ``in_evaluation_area``, ``value_ug_m3``, ``shifted``, ``shift_distance_meters``.

    Homes outside the evaluation area (the border strip included) get no value. ``shifted`` marks a home
    whose own cell does not qualify; its shift distance runs from the home to the centre of the cell used
    (0 for a home that keeps its own cell). NaN value: no qualifying cell within the maximum distance.
    """
    cell = domain.concentration_cell
    if field.shape != domain.shape(cell):
        raise ValueError(f"concentration field has shape {field.shape}, expected {domain.shape(cell)}")
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    evaluated = np.asarray(domain.in_evaluation_area(x, y))
    value = np.full(x.size, np.nan)
    shifted = np.zeros(x.size, dtype=bool)
    distance = np.full(x.size, np.nan)

    clear = clear_cells(field, clearance_cells)
    index = np.flatnonzero(evaluated)
    row, column, _ = domain.cell_indices(x[index], y[index], cell)
    own = clear[row, column]
    value[index[own]] = field[row[own], column[own]]
    distance[index[own]] = 0.0
    moved = index[~own]
    shifted[moved] = True
    clear_rows, clear_columns = np.nonzero(clear)
    if moved.size and clear_rows.size:
        centre_x, centre_y = domain.cell_centres(cell)
        tree = cKDTree(np.column_stack([centre_x[clear_columns], centre_y[clear_rows]]))
        found_distance, found = tree.query(np.column_stack([x[moved], y[moved]]))
        near = found_distance <= maximum_distance_meters
        value[moved[near]] = field[clear_rows[found[near]], clear_columns[found[near]]]
        distance[moved[near]] = found_distance[near]
    return pd.DataFrame({"in_evaluation_area": evaluated, "value_ug_m3": value, "shifted": shifted,
                         "shift_distance_meters": distance})


def group_table(groups: pd.DataFrame, values: pd.DataFrame, *, minimum_group_persons: int) -> pd.DataFrame:
    """One row per dimension and group (``groups`` and ``values`` share the row order: one row per resident).

    Quantiles are linear interpolations over persons. A group with fewer than ``minimum_group_persons``
    persons with a value keeps its counts, gets no concentration statistic and is flagged.
    """
    if len(groups) != len(values):
        raise ValueError(f"{len(groups)} group rows against {len(values)} home values")
    groups, values = groups.reset_index(drop=True), values.reset_index(drop=True)
    rows = []
    for dimension in _groups.GROUP_DIMENSIONS:
        for name, part in values.groupby(groups[dimension], sort=True):
            evaluated = part[part["in_evaluation_area"]]
            present = evaluated[evaluated["value_ug_m3"].notna()]
            small = len(present) < minimum_group_persons
            if small or present.empty:
                statistics = [np.nan] * len(VALUE_COLUMNS)
            else:
                concentration = present["value_ug_m3"].to_numpy(dtype=float)
                statistics = [concentration.mean(), *np.quantile(concentration, [0.1, 0.5, 0.9])]
            rows.append([dimension, name, len(part), len(evaluated), len(present), len(evaluated) - len(present),
                         int(present["shifted"].sum()), *statistics, present["shift_distance_meters"].mean(), small])
    return pd.DataFrame(rows, columns=TABLE_COLUMNS)
