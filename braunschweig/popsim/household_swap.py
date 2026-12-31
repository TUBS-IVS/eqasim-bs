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

:func:`swap_households` runs the step on the merged PopulationSim output. Its groups are the
households of one PopulationSim batch, one 1 km square and one Kreis, so the totals PopulationSim
fitted per 1 km square and per Kreis stay as they are.
"""

from __future__ import annotations

import logging
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import sparse

from braunschweig.popsim.assembly import ARS_COLUMN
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
# ASSUMPTION: the values were chosen and approved in the design of the step. ADR-0282 owns the decision.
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
    ``target_gaps`` counts the missing target values that ``targets`` holds as 0 (:func:`_target_values`).
    """

    contributions: np.ndarray
    targets: np.ndarray
    weights: np.ndarray
    columns: tuple[str, ...]
    groups: tuple[str, ...]
    target_gaps: dict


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
    added up per age band and per employment band, the surroundings per tenure class, and ``persons``
    is the sum of the age bands. The
    household total is left out, because a swap never changes the number of households in a cell.

    ``cells`` holds the control columns under their names without geography suffix. The rows of
    ``contributions`` follow ``household_ids`` (seed ids, repeats allowed), those of ``targets``
    follow ``cells``. A missing target value counts as 0; the rate is logged and counted in ``target_gaps``.

    Raises ``ValueError`` for a 100 m control that belongs to no group, a band with only one sex, no
    household size or age control, a target column missing in ``cells`` and a requested household that
    occurs more than once in the seed; ``KeyError`` for a requested household missing in the seed.
    """
    controls, columns, groups = _grouped_controls(controls_df)
    left_out = [group for group in OPTIONAL_GROUPS if group not in groups]
    if left_out:
        logger.warning("[household_swap] no 100 m controls for %s: left out of the swap objective, "
                       "the swap does not steer them", left_out)
    names = [control.name for control in controls]
    objective_columns = [*dict.fromkeys(columns), "persons"]
    group_of = {**dict(zip(columns, groups)), "persons": "persons"}

    # Which control counts towards which column. Contributions and targets are added up with the
    # same table, so a column cannot mean different things on the two sides.
    membership = np.array([[column == target or (target == "persons" and group == "age")
                            for target in objective_columns] for column, group in zip(columns, groups)], dtype=float)

    rows = _seed_rows(seed_households[donor_col], household_ids)
    per_donor, _, _ = donor_control_matrix(controls, seed_households, seed_persons, donor_col=donor_col)
    target_values, target_gaps = _target_values(cells, names)
    column_groups = tuple(group_of[column] for column in objective_columns)
    return Objective(
        contributions=(per_donor @ membership)[rows],
        targets=target_values @ membership,
        weights=np.array([WEIGHTS[group] for group in column_groups]),
        columns=tuple(objective_columns),
        groups=column_groups,
        target_gaps=target_gaps)


def _group_and_column(name):
    """Return the group and the objective column of a 100 m control, or ``None`` for an unknown one.

    The two surroundings of a tenure class share one column, as the two sexes of an age band do: the
    building columns already count the surroundings, separate columns would count them twice.
    """
    if name.startswith(("M_AGE_", "F_AGE_")):
        return "age", name[len("M_"):]
    if name.startswith(("EMPLOYED_M_", "EMPLOYED_F_")):
        return "employed", "EMPLOYED_" + name[len("EMPLOYED_M_"):]
    if "_Groesse_des_privaten_Haushalts_" in name and not name.startswith("Insgesamt"):
        return "size", name
    if "_Tenure_" in name:
        return "tenure", name.partition("_surroundings_")[0]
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
    """Return the target columns of the cells with missing values as 0, and how many were missing.

    The counts (also logged) have the keys of the swap report: ``missing_target_values``,
    ``target_values`` (cells x controls) and ``missing_target_values_by_column``, which names only
    the controls that miss more than ``FALLBACK_WARN_THRESHOLD`` of their values.

    They cover only values still missing in ``cells``. A target that the stage summed from several
    census columns (for example building type or a fine age band) has none left:
    ``braunschweig.popsim.cells.sum_columns_logging_nan`` already took its gaps as 0 and only logs
    them (``[popsim.cells]``). A count of 0 therefore does not show that those sources were complete.
    """
    absent = [name for name in names if name not in cells.columns]
    if absent:
        raise ValueError(f"target columns missing in the cells: {absent}")
    values = cells[names].to_numpy(dtype=float, na_value=np.nan)
    missing = np.isnan(values)
    log_fallback_rate(logger, "household_swap.targets", missing.sum(), missing.size,
                      what="missing target values counted as 0")
    # A column with many gaps disappears in the rate over all columns.
    by_column = {}
    for name, count in zip(names, missing.sum(axis=0)):
        if count > FALLBACK_WARN_THRESHOLD * len(cells):
            by_column[name] = int(count)
            log_fallback_rate(logger, f"household_swap.targets.{name}", count, len(cells),
                              what="missing target values counted as 0")
    gaps = {"missing_target_values": int(missing.sum()), "target_values": int(missing.size),
            "missing_target_values_by_column": by_column}
    return np.where(missing, 0.0, values), gaps


def check_controls(controls_df) -> None:
    """Raise ``ValueError`` if :func:`build_objective` would refuse the 100 m controls of the run.

    Needs the control table only, so a run can stop before PopulationSim instead of after it.
    """
    _grouped_controls(controls_df)


def swap_households(combined, cells, controls_df, seed_households, seed_persons, *,
                    random_seed, num_workers, check_candidate=None) -> tuple[pd.DataFrame, dict]:
    """Swap whole households between the 100 m cells of the merged PopulationSim output.

    ``combined`` has one row per placed household with ``ZENSUS100m``, ``H_ID`` and ``source_batch``
    (``merge.merge_results``). ``cells`` holds per 100 m cell the 1 km square, the ARS and the control
    columns; ``controls_df`` and the seed tables are those of the run (see :func:`build_objective`).
    Returns a copy of ``combined`` in which only ``ZENSUS100m`` differs, and a report.

    Households trade places only within one batch, one 1 km square and one Kreis. Each group has its
    own random generator, seeded from ``random_seed``, the batch, the km coordinates of the square
    and, where a square of the batch lies in several Kreise, the Kreis. The result therefore depends
    neither on ``num_workers`` (number of processes) nor on any other generator of the run.

    The report counts ``households``, ``moved`` (rows whose cell changed), ``groups`` (searched) and
    ``groups_with_a_single_cell`` (nothing to swap), and gives the objective before and after over
    all cells with households, in total and per group of :data:`WEIGHTS`. It also counts the missing
    target values of these cells, which act as 0 (keys: :func:`_target_values`).

    The optional ``check_candidate`` receives the proposed table before any swap invariant
    can reject it, so a failed placement can still be compared with the batch controls.
    Raises ``ValueError`` or ``KeyError`` for unusable input and ``RuntimeError`` if the result fails
    the check of :func:`_check_swap`.
    """
    where = _household_cells(combined, cells)
    cell = where.index.get_indexer(combined["ZENSUS100m"])
    donors = pd.Index(combined["H_ID"].unique())
    donor = donors.get_indexer(combined["H_ID"])
    objective = build_objective(controls_df, where, seed_households, seed_persons, donors)
    without_persons = donors[~donors.isin(seed_persons["H_ID"])]
    if len(without_persons):
        raise ValueError(f"{len(without_persons)} placed household id(s) have no person in the seed and would "
                         f"count as empty, for example {without_persons[:MAX_LISTED_IDS].tolist()}")

    groups = _swap_groups(combined["source_batch"].to_numpy(), cell, where)
    parts_of_square = Counter((batch, square) for batch, square, _ in groups)
    tasks, places = [], []
    # Largest group first, so that no process is left alone with a large one at the end.
    for (batch, square, kreis), rows in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0])):
        own_cells, own_cell = np.unique(cell[rows], return_inverse=True)
        if len(own_cells) == 1:
            continue
        seed = [random_seed, int(batch), *_km_coordinates(square)]
        if parts_of_square[batch, square] > 1:
            seed.append(int(kreis))
        tasks.append((objective.contributions[donor[rows]], own_cell, objective.targets[own_cells],
                      objective.weights, seed))
        places.append((rows, own_cells))

    new_cell = cell.copy()
    for (rows, own_cells), own_cell in zip(places, _run_tasks(tasks, num_workers)):
        new_cell[rows] = own_cells[own_cell]
    cell_ids = where.index.to_series().astype(combined["ZENSUS100m"].dtype).array
    swapped = combined.assign(ZENSUS100m=cell_ids.take(new_cell))
    if check_candidate is not None:
        check_candidate(swapped)
    _check_swap(combined, swapped, where, _control_counts(controls_df, seed_households, seed_persons, donors), donors)

    before, after = (_objective_by_group(objective, assigned, donor) for assigned in (cell, new_cell))
    report = {
        "households": len(combined), "moved": int((new_cell != cell).sum()),
        "groups": len(tasks), "groups_with_a_single_cell": len(groups) - len(tasks),
        "objective_before": sum(before.values()), "objective_after": sum(after.values()),
        "objective_before_by_group": before, "objective_after_by_group": after,
        **objective.target_gaps}
    logger.info(
        "[household_swap] %d/%d households changed their 100 m cell (%.1f%%) in %d groups, %d groups with a "
        "single cell skipped; weighted deviation from the 100 m targets %.0f before, %.0f after",
        report["moved"], report["households"], 100.0 * report["moved"] / max(report["households"], 1),
        report["groups"], report["groups_with_a_single_cell"], report["objective_before"], report["objective_after"])
    return swapped, report


def _household_cells(combined, cells):
    """Return the rows of ``cells`` that hold households, indexed by cell id, with a ``kreis`` column."""
    used = cells[cells["ZENSUS100m"].isin(combined["ZENSUS100m"])]
    where = used.set_index("ZENSUS100m")
    lost = combined.loc[~combined["ZENSUS100m"].isin(where.index), "ZENSUS100m"].unique()
    if len(lost):
        raise ValueError(f"{len(lost)} cell(s) with households are missing in the cells, "
                         f"for example {lost[:MAX_LISTED_IDS].tolist()}")
    repeated = where.index[where.index.duplicated()].unique()
    if len(repeated):
        raise ValueError(f"{len(repeated)} cell(s) occur more than once in the cells, "
                         f"for example {repeated[:MAX_LISTED_IDS].tolist()}")
    # Same rule as stage.cell_attributes.derive_geo_kreis_from_ars, which this module cannot import
    # (the stage imports this module): pad a lost leading zero, refuse anything that is no number.
    ars = where[ARS_COLUMN].astype(str)
    invalid = where.index[where[ARS_COLUMN].isna() | ~ars.str.fullmatch(r"\d{1,12}")]
    if len(invalid):
        raise ValueError(f"{len(invalid)} cell(s) with households have no valid ARS ({ARS_COLUMN}), "
                         f"for example {invalid[:MAX_LISTED_IDS].tolist()}")
    return where.assign(kreis=ars.str.zfill(12).str[:5])


def _swap_groups(source_batch, cell, where):
    """Return the row numbers of the households of each (batch, 1 km square, Kreis).

    Raises ``ValueError`` for a missing batch or square: ``groupby`` would drop these households silently.
    """
    keys = pd.DataFrame({"batch": source_batch, "square": where["ZENSUS1km"].to_numpy()[cell],
                         "kreis": where["kreis"].to_numpy()[cell]})
    for key, column in (("batch", "source_batch"), ("square", "ZENSUS1km")):
        missing = int(keys[key].isna().sum())
        if missing:
            raise ValueError(f"{missing} household row(s) have no value in {column}, which the swap groups need")
    return dict(keys.groupby(["batch", "square", "kreis"]).indices)


def _km_coordinates(square):
    """Return the north and east coordinate in km of a square id like ``CRS3035RES1000mN3234000E4356000``."""
    north, east = square.rpartition("N")[2].split("E")
    return int(north) // 1000, int(east) // 1000


def _swap_task(task):
    """Swap within one group; runs in a worker process or, with one worker, in the calling process."""
    contributions, cell, targets, weights, seed = task
    return swap_group(contributions, cell, targets, weights, np.random.default_rng(seed))


def _run_tasks(tasks, num_workers):
    """Return the result of :func:`_swap_task` for each task, in the order of the tasks.

    An executor instead of ``multiprocessing.Pool``: it raises when a worker process is killed, the
    pool would wait for the lost result forever.
    """
    workers = min(num_workers, len(tasks))
    if workers <= 1:
        return [_swap_task(task) for task in tasks]
    with ProcessPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(_swap_task, tasks))


def _objective_by_group(objective, cell, donor):
    """Return the objective over all cells, split by the group of the columns."""
    totals = _count_matrix(cell, donor, len(objective.targets), len(objective.contributions)) @ objective.contributions
    per_column = np.abs(totals - objective.targets).sum(axis=0) * objective.weights
    groups = np.array(objective.groups)
    return {group: float(per_column[groups == group].sum()) for group in WEIGHTS if group in objective.groups}


def _count_matrix(rows, columns, n_rows, n_columns):
    """Return how often each pair of row and column number occurs, as a sparse matrix."""
    return sparse.csr_matrix((np.ones(len(rows), dtype=np.int64), (rows, columns)), shape=(n_rows, n_columns))


def _control_counts(controls_df, seed_households, seed_persons, donors):
    """Return what each donor adds to every single 100 m control, men and women separate (whole numbers)."""
    controls, _, _ = _grouped_controls(controls_df)
    counts, _, _ = donor_control_matrix(controls, seed_households, seed_persons)
    return counts[_seed_rows(seed_households["H_ID"], donors)]


def _check_swap(before, after, where, control_counts, donors):
    """Raise ``RuntimeError`` unless the swap only moved households within their groups.

    Compares the two household tables themselves and uses nothing the search kept track of:

    - the household count of each 100 m cell (this is also the household total, the one 100 m
      control that is not part of the objective),
    - per 1 km square the sum of every other 100 m control, men and women separate,
    - per batch, 1 km square and Kreis the household ids and how often each occurs.
    """
    changed = _changed_counts(before["ZENSUS100m"], after["ZENSUS100m"])
    if len(changed):
        raise RuntimeError(f"the swap changed the household count of {len(changed)} cell(s), "
                           f"for example {changed[:MAX_LISTED_IDS].tolist()}")

    squares, square_of_cell = np.unique(where["ZENSUS1km"].to_numpy(dtype=str), return_inverse=True)
    sums = [_count_matrix(square_of_cell[where.index.get_indexer(table["ZENSUS100m"])],
                          donors.get_indexer(table["H_ID"]), len(squares), len(donors)) @ control_counts
            for table in (before, after)]
    changed = squares[(sums[0] != sums[1]).any(axis=1)]
    if len(changed):
        raise RuntimeError(f"the swap changed the sums of the 100 m controls in {len(changed)} 1 km square(s), "
                           f"for example {changed[:MAX_LISTED_IDS].tolist()}")

    changed = _changed_counts(*(pd.MultiIndex.from_arrays([
        table["source_batch"], table["ZENSUS100m"].map(where["ZENSUS1km"]),
        table["ZENSUS100m"].map(where["kreis"]), table["H_ID"]]) for table in (before, after)))
    if len(changed):
        raise RuntimeError("the swap changed the household ids of a group; (batch, 1 km square, Kreis, H_ID) "
                           f"with another frequency, for example {changed[:MAX_LISTED_IDS].tolist()}")


def _changed_counts(before, after):
    """Return the values that do not occur equally often in both."""
    difference = after.value_counts().sub(before.value_counts(), fill_value=0)
    return difference.index[difference != 0]
