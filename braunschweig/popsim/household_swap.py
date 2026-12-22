"""Swap whole households between the cells of one group so that each cell fits its targets better.

A group is a set of small cells (100 m cells of one square) whose households are already chosen.
The step takes two households from different cells and exchanges their cells whenever that
lowers the group's objective: the weighted sum, over all cells and columns, of the absolute
deviation between what the households of a cell add up to and the target of the cell.

What the step leaves alone:

- No household is added, removed or changed. Only the cell a household is assigned to changes,
  so every total over the whole group stays the same.
- Households only trade places, so the number of households in each cell stays the same.

The search is a local one: it stops when hardly any household finds a better place, or after a
fixed number of passes. That is not necessarily the best possible assignment. The result depends on
the random generator (order of the households, drawn candidates) and is reproducible for the same
generator state.

The columns of the objective come from the 100 m controls PopulationSim was given:
:func:`build_objective` derives what each household contributes, the targets and the weights.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from braunschweig.popsim.fallback_rates import FALLBACK_WARN_THRESHOLD, log_fallback_rate
from braunschweig.popsim.mid.control_cells import control_base_columns
from braunschweig.popsim.placement_income import donor_control_matrix

logger = logging.getLogger(__name__)

# A household is compared with every household of the group up to this group size; in a larger
# group it is compared with this many households drawn at random (with replacement).
MAX_CANDIDATES = 500
# Upper limit for the number of passes over all households of the group.
MAX_PASSES = 14
# The search ends after a pass with fewer swaps than this share of the group's households.
STOP_SHARE = 0.002
# A swap must lower the objective by more than this, so that rounding noise never counts as a gain.
MIN_IMPROVEMENT = 1e-9

# Weight of one unit of deviation (one household or one person) per group of columns.
# ASSUMPTION: chosen, not estimated. The approved design fixes the values; they were tested, together
# with the denoised targets, on an archived 100 % run. The reason belongs to the ADR of the swap.
WEIGHTS = {"size": 3.0, "age": 1.4, "persons": 1.0, "employed": 1.4, "tenure": 2.0, "building": 2.0}
# Groups without which the objective is refused; "persons" is the sum of the age bands.
REQUIRED_GROUPS = ("size", "age")
# Groups that a run may have switched off (control tier or employment grid not active).
OPTIONAL_GROUPS = ("employed", "tenure", "building")
# At most this many household ids are listed in an error message.
MAX_LISTED_IDS = 10


@dataclass(frozen=True)
class Objective:
    """What the swap minimises: household contributions, cell targets and weights in the same columns.

    ``contributions`` has one row per household and ``targets`` one row per cell; ``weights``,
    ``columns`` (names) and ``groups`` (keys of :data:`WEIGHTS`) have one entry per column.
    """

    contributions: np.ndarray
    targets: np.ndarray
    weights: np.ndarray
    columns: tuple[str, ...]
    groups: tuple[str, ...]


@dataclass(frozen=True)
class _SeedControl:
    """One row of the PopulationSim control table in the form ``donor_control_matrix`` reads."""

    name: str
    seed_table: str
    expression: str

    def expression_for(self, seed: str) -> str:
        """Return the expression; the control table is already rendered for the seed of the run."""
        return self.expression


def swap_group(contributions, cell, targets, weights, rng, *, max_candidates=MAX_CANDIDATES,
               max_passes=MAX_PASSES, stop_share=STOP_SHARE) -> np.ndarray:
    """Return the new cell number of each household after swapping households within one group.

    ``contributions`` (N households x K columns) is what each household adds to its cell, ``cell``
    (N) its current cell number from 0 to C-1, ``targets`` (C cells x K) the wanted cell totals and
    ``weights`` (K) the weight of one unit of deviation per column. The inputs are not modified.

    In each pass every household, in random order, makes the single best swap among its candidates
    if that swap lowers the objective. The number and the order of the draws from ``rng`` are part
    of the contract, because a different sequence gives a different assignment: per pass one
    permutation and, only in a group larger than ``max_candidates``, one candidate draw per household.
    """
    contributions, cell, targets, weights = _checked_inputs(contributions, cell, targets, weights)
    cell = cell.copy()
    total = _cell_totals(contributions, cell, targets)
    current = _cost(total - targets, weights)
    n = len(cell)
    for _ in range(max_passes):
        swaps = 0
        for i in rng.permutation(n):
            a = cell[i]
            others = np.arange(n) if n <= max_candidates else rng.integers(0, n, max_candidates)
            others = others[cell[others] != a]
            if not len(others):
                continue
            b = cell[others]
            offered = contributions[others]
            without_i = total[a] - targets[a] - contributions[i]
            change = (_cost(without_i + offered, weights)
                      + _cost(total[b] - targets[b] - offered + contributions[i], weights)
                      - current[a] - current[b])
            best = int(change.argmin())
            if change[best] < -MIN_IMPROVEMENT:
                j, cj = others[best], b[best]
                total[a] += contributions[j] - contributions[i]
                total[cj] += contributions[i] - contributions[j]
                cell[i], cell[j] = cj, a
                current[a] = _cost(total[a] - targets[a], weights)
                current[cj] = _cost(total[cj] - targets[cj], weights)
                swaps += 1
        if swaps < stop_share * n:
            break
    return cell


def group_objective(contributions, cell, targets, weights) -> float:
    """Return the weighted sum of absolute deviations from the targets over all cells of the group.

    The arguments are those of :func:`swap_group`; 0 means that every cell meets every target.
    """
    contributions, cell, targets, weights = _checked_inputs(contributions, cell, targets, weights)
    return float(_cost(_cell_totals(contributions, cell, targets) - targets, weights).sum())


def _cost(deviation, weights):
    """Weighted absolute deviation, summed over the columns (the last axis)."""
    return (np.abs(deviation) * weights).sum(-1)


def _cell_totals(contributions, cell, targets):
    """Sum the contributions of the households of each cell, in the shape of ``targets``."""
    total = np.zeros_like(targets)
    np.add.at(total, cell, contributions)
    return total


def _checked_inputs(contributions, cell, targets, weights):
    """Return the inputs with the numeric ones as floats, or raise ``ValueError``.

    Floats keep small or unsigned integer types from wrapping around in the differences. The checks
    cover input that numpy would accept silently: a negative cell number counts from the end, and a
    missing value is picked as the best swap but never accepted, so that no household with a
    candidate in that cell would swap at all.
    """
    contributions, targets, weights = (np.asarray(values, dtype=float) for values in (contributions, targets, weights))
    cell = np.asarray(cell)
    if contributions.ndim != 2 or targets.ndim != 2 or weights.shape != contributions.shape[1:] \
            or targets.shape[1:] != contributions.shape[1:]:
        raise ValueError(
            "contributions, targets and weights must have the same columns, got shapes "
            f"{contributions.shape}, {targets.shape} and {weights.shape}")
    if cell.shape != contributions.shape[:1] or not np.issubdtype(cell.dtype, np.integer):
        raise ValueError(
            "cell must hold one integer cell number per household, got "
            f"shape {cell.shape} and type {cell.dtype} for {len(contributions)} households")
    if np.any((cell < 0) | (cell >= len(targets))):
        raise ValueError(
            f"cell numbers must lie between 0 and {len(targets) - 1}, got {cell.min()} to {cell.max()}")
    for name, values in (("contributions", contributions), ("targets", targets), ("weights", weights)):
        if not np.isfinite(values).all():
            raise ValueError(
                f"{name} must be finite, got {np.count_nonzero(~np.isfinite(values))} missing or infinite values")
    return contributions, cell, targets, weights


def build_objective(controls_df, cells, seed_households, seed_persons, household_ids, *,
                    donor_col="H_ID") -> Objective:
    """Build the swap objective from the 100 m controls of a PopulationSim run.

    ``controls_df`` is the control table of the run (``control_spec.render_catalog_csv``); only its
    ``ZENSUS100m`` rows are used. The contributions evaluate the expressions of that table, so
    they count like PopulationSim when the seed tables are those of the run. Men and women are
    added up per age band and per employment band, and ``persons`` is the sum of the age bands. The
    household total is left out, because a swap never changes the number of households in a cell.

    ``cells`` holds the control columns under their names without geography suffix. The rows of
    ``contributions`` follow ``household_ids`` (seed ids, repeats allowed), those of ``targets``
    follow ``cells``. A missing target value counts as 0 and the rate is logged.

    Raises ``ValueError`` for a 100 m control that belongs to no group, a band with only one sex, no
    household size or age control, a target column missing in ``cells`` and a requested household that
    occurs more than once in the seed; ``KeyError`` for a requested household missing in the seed.
    """
    controls, columns, groups = _grouped_controls(controls_df)
    names = [control.name for control in controls]
    objective_columns = [*dict.fromkeys(columns), "persons"]
    group_of = {**dict(zip(columns, groups)), "persons": "persons"}

    # Which control counts towards which column. Contributions and targets are added up with the
    # same table, so a column cannot mean different things on the two sides.
    membership = np.array([[column == target or (target == "persons" and group == "age")
                            for target in objective_columns] for column, group in zip(columns, groups)], dtype=float)

    rows = _seed_rows(seed_households[donor_col], household_ids)
    per_donor, _, _ = donor_control_matrix(controls, seed_households, seed_persons, donor_col=donor_col)
    column_groups = tuple(group_of[column] for column in objective_columns)
    return Objective(
        contributions=(per_donor @ membership)[rows],
        targets=_target_values(cells, names) @ membership,
        weights=np.array([WEIGHTS[group] for group in column_groups]),
        columns=tuple(objective_columns),
        groups=column_groups)


def _group_and_column(name):
    """Return the group and the objective column of a 100 m control, or ``None`` for an unknown one."""
    if name.startswith(("M_AGE_", "F_AGE_")):
        return "age", name[len("M_"):]
    if name.startswith(("EMPLOYED_M_", "EMPLOYED_F_")):
        return "employed", "EMPLOYED_" + name[len("EMPLOYED_M_"):]
    if "_Groesse_des_privaten_Haushalts_" in name and not name.startswith("Insgesamt"):
        return "size", name
    if "_Tenure_" in name:
        return "tenure", name
    if name.startswith("building_type_"):
        return "building", name
    return None


def _grouped_controls(controls_df):
    """Return the 100 m controls of the objective with the column and the group of each."""
    rows = controls_df[controls_df["geography"] == "ZENSUS100m"]
    names = control_base_columns(controls_df, "ZENSUS100m")
    if len(names) != len(rows):
        repeated = rows.loc[rows["control_field"].duplicated(), "control_field"].tolist()
        raise ValueError(f"100 m controls must be unique, repeated: {repeated}")
    controls = [_SeedControl(name, row.seed_table, row.expression)
                for name, row in zip(names, rows.itertuples(index=False))
                if not name.startswith("Insgesamt_Haushalte")]
    assigned = {control.name: _group_and_column(control.name) for control in controls}
    unknown = [name for name, found in assigned.items() if found is None]
    if unknown:
        raise ValueError(f"100 m controls without a group in the swap objective: {unknown}; "
                         "assign them in household_swap or the swap would worsen them unnoticed")
    groups = [group for group, _ in assigned.values()]
    columns = [column for _, column in assigned.values()]

    absent = [group for group in REQUIRED_GROUPS if group not in groups]
    if absent:
        raise ValueError(f"the swap objective needs 100 m controls for {absent}, the control table has none")
    one_sex = [name for name, (group, column) in assigned.items()
               if group in ("age", "employed") and columns.count(column) != 2]
    if one_sex:
        raise ValueError(f"100 m controls without the same band of the other sex: {one_sex}; "
                         "the swap objective adds up both sexes of a band")
    left_out = [group for group in OPTIONAL_GROUPS if group not in groups]
    if left_out:
        logger.warning("[household_swap] no 100 m controls for %s: left out of the swap objective, "
                       "the swap does not steer them", left_out)
    return controls, columns, groups


def _seed_rows(donors, household_ids):
    """Return the seed row number of each requested household id."""
    donors, household_ids = pd.Index(donors), pd.Index(household_ids)
    first = ~donors.duplicated()
    repeated = donors[~first].unique()
    ambiguous = repeated[repeated.isin(household_ids)]
    if len(ambiguous):
        raise ValueError(f"{len(ambiguous)} household id(s) occur more than once in the seed, "
                         f"for example {ambiguous[:MAX_LISTED_IDS].tolist()}")
    position = donors[first].get_indexer(household_ids)
    missing = household_ids[position < 0].unique()
    if len(missing):
        raise KeyError(f"{len(missing)} household id(s) are missing in the seed, "
                       f"for example {missing[:MAX_LISTED_IDS].tolist()}")
    return np.flatnonzero(first)[position]


def _target_values(cells, names):
    """Return the target columns of the cells with missing values as 0, and log how many were missing."""
    absent = [name for name in names if name not in cells.columns]
    if absent:
        raise ValueError(f"target columns missing in the cells: {absent}")
    values = cells[names].to_numpy(dtype=float, na_value=np.nan)
    missing = np.isnan(values)
    log_fallback_rate(logger, "household_swap.targets", missing.sum(), missing.size,
                      what="missing target values counted as 0")
    # A column that is mostly empty disappears in the rate over all columns.
    for name, count in zip(names, missing.sum(axis=0)):
        if count > FALLBACK_WARN_THRESHOLD * len(cells):
            log_fallback_rate(logger, f"household_swap.targets.{name}", count, len(cells),
                              what="missing target values counted as 0")
    return np.where(missing, 0.0, values)
