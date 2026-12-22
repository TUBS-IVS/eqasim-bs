"""Household swap inside one group of cells: conservation, improvement, determinism, bookkeeping."""

import numpy as np
import pytest

from braunschweig.popsim.household_swap import MAX_CANDIDATES, MAX_PASSES, STOP_SHARE, group_objective, swap_group

# Group sizes in this file stay below MAX_CANDIDATES, so the default compares each household with
# the whole group; the small value makes the group larger than the limit and forces the draw.
ALL_CANDIDATES_AND_SAMPLED = pytest.mark.parametrize("max_candidates", [MAX_CANDIDATES, 10])


def random_group(seed, households=200, cells=12):
    """Return (contributions, cell, targets, weights) of a synthetic group; all arrays are read-only.

    Columns: household size 1 to 4 (one-hot), persons in three age bands, persons in total. The
    targets are the totals of a hidden second assignment plus noise, so the start is far from the
    targets and a perfect fit does not exist. Read-only arrays turn any mutation into an error.
    """
    rng = np.random.default_rng(seed)
    size = rng.integers(1, 5, households)
    ages = np.array([rng.multinomial(persons, [0.2, 0.5, 0.3]) for persons in size])
    contributions = np.column_stack([size[:, None] == np.arange(1, 5), ages, size]).astype(float)
    cell = rng.integers(0, cells, households)
    targets = cell_totals(contributions, rng.permutation(cell), cells) + rng.normal(0, 0.5, (cells, 8))
    weights = np.array([3.0] * 4 + [1.4] * 3 + [1.0])
    group = (contributions, cell, targets, weights)
    for array in group:
        array.flags.writeable = False
    return group


def cell_totals(contributions, cell, cells):
    return np.array([contributions[cell == c].sum(axis=0) for c in range(cells)])


def swap_with_recomputed_objective(contributions, cell, targets, weights, rng, max_candidates):
    """Slow reference for swap_group: prices every candidate by the objective of the whole group."""
    n = len(cell)
    for _ in range(MAX_PASSES):
        swaps = 0
        for i in rng.permutation(n):
            candidates = np.arange(n) if n <= max_candidates else rng.integers(0, n, max_candidates)
            best, best_objective = None, group_objective(contributions, cell, targets, weights)
            for j in candidates[cell[candidates] != cell[i]]:
                trial = cell.copy()
                trial[i], trial[j] = cell[j], cell[i]
                objective = group_objective(contributions, trial, targets, weights)
                if objective < best_objective:
                    best, best_objective = trial, objective
            if best is not None:
                cell = best
                swaps += 1
        if swaps < STOP_SHARE * n:
            break
    return cell


def test_swap_reaches_the_perfect_assignment():
    # columns: one-person household, four-person household, seniors, children
    contributions = np.array([[1, 0, 1, 0], [0, 1, 0, 2], [1, 0, 1, 0], [0, 1, 0, 2]], float)
    cell = np.array([0, 0, 1, 1])
    targets = np.array([[2, 0, 2, 0], [0, 2, 0, 4]], float)
    # Both cells hold [1, 1, 1, 2] at the start: 3*1 + 2*1 + 1*1 + 1*2 = 8 weighted deviation each.
    assert group_objective(contributions, cell, targets, np.array([3, 2, 1, 1])) == 16
    new = swap_group(contributions, cell, targets, np.ones(4), np.random.default_rng(1))
    assert group_objective(contributions, new, targets, np.ones(4)) == 0


@ALL_CANDIDATES_AND_SAMPLED
def test_counts_per_cell_and_group_totals_are_kept(max_candidates):
    contributions, cell, targets, weights = random_group(3)
    new = swap_group(contributions, cell, targets, weights, np.random.default_rng(3), max_candidates=max_candidates)
    np.testing.assert_array_equal(np.bincount(new, minlength=12), np.bincount(cell, minlength=12))
    np.testing.assert_array_equal(cell_totals(contributions, new, 12).sum(axis=0), contributions.sum(axis=0))
    # Without this line a function that swaps nothing would pass.
    assert group_objective(contributions, new, targets, weights) < group_objective(contributions, cell, targets, weights)


@ALL_CANDIDATES_AND_SAMPLED
def test_objective_never_gets_worse(max_candidates):
    for seed in range(20):
        c, cell, t, w = random_group(seed, households=60, cells=6)
        new = swap_group(c, cell, t, w, np.random.default_rng(seed), max_candidates=max_candidates)
        assert group_objective(c, new, t, w) <= group_objective(c, cell, t, w)


@ALL_CANDIDATES_AND_SAMPLED
def test_running_totals_match_a_recomputation_from_scratch(max_candidates):
    # Whole numbers make both ways of pricing a swap exact, so ties are broken identically.
    c, cell, t, w = random_group(4, households=30, cells=4)
    t, w = np.rint(t), np.rint(w)
    new = swap_group(c, cell, t, w, np.random.default_rng(4), max_candidates=max_candidates)
    expected = swap_with_recomputed_objective(c, cell, t, w, np.random.default_rng(4), max_candidates)
    np.testing.assert_array_equal(new, expected)
    assert (new != cell).any()


@pytest.mark.parametrize("contribution_type", [np.int64, np.uint8])
def test_integer_inputs_give_the_float_result(contribution_type):
    # uint8 wraps around when a larger household is subtracted from a smaller one.
    c, cell, t, w = random_group(5)
    t = np.rint(t)
    as_float = swap_group(c, cell, t, w, np.random.default_rng(5))
    as_integer = swap_group(c.astype(contribution_type), cell, t.astype(int), w, np.random.default_rng(5))
    np.testing.assert_array_equal(as_integer, as_float)


def test_single_cell_group_is_untouched():
    new = swap_group(np.ones((5, 2)), np.zeros(5, int), np.zeros((1, 2)), np.ones(2), np.random.default_rng(0))
    np.testing.assert_array_equal(new, np.zeros(5, int))


@ALL_CANDIDATES_AND_SAMPLED
def test_same_seed_same_result(max_candidates):
    c, cell, t, w = random_group(1)
    a, b = (swap_group(c, cell, t, w, np.random.default_rng(5), max_candidates=max_candidates) for _ in range(2))
    np.testing.assert_array_equal(a, b)


@pytest.mark.parametrize("change, message", [
    ({"cell": np.array([0, 1, -1])}, "cell numbers"),
    ({"cell": np.array([0, 1, 2])}, "cell numbers"),
    ({"cell": np.array([0, 1])}, "one integer cell number per household"),
    ({"targets": np.zeros((2, 3))}, "columns"),
    ({"weights": np.ones(1)}, "columns"),
    # Unchecked, a missing target silently blocks the swaps of every household compared with its cell.
    ({"targets": np.array([[1.0, np.nan], [1.0, 1.0]])}, "targets"),
])
def test_invalid_input_is_refused(change, message):
    valid = {"contributions": np.ones((3, 2)), "cell": np.array([0, 1, 1]), "targets": np.ones((2, 2)),
             "weights": np.ones(2)}
    with pytest.raises(ValueError, match=message):
        swap_group(**{**valid, **change}, rng=np.random.default_rng(0))
