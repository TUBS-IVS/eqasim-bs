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
fixed number of passes. That is not necessarily the best possible assignment. The result depends on the random generator (order of the
households, drawn candidates) and is reproducible for the same generator state.
"""

from __future__ import annotations

import numpy as np

# A household is compared with every household of the group up to this group size; in a larger
# group it is compared with this many households drawn at random (with replacement).
MAX_CANDIDATES = 500
# Upper limit for the number of passes over all households of the group.
MAX_PASSES = 14
# The search ends after a pass with fewer swaps than this share of the group's households.
STOP_SHARE = 0.002
# A swap must lower the objective by more than this, so that rounding noise never counts as a gain.
MIN_IMPROVEMENT = 1e-9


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
            raise ValueError(f"{name} must be finite, got {np.count_nonzero(~np.isfinite(values))} missing or infinite values")
    return contributions, cell, targets, weights
