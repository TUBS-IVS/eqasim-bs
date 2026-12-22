"""Household swap: the swap inside one group of cells, and the objective built from the controls."""

import logging
from collections import Counter

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import stage
from braunschweig.popsim.household_swap import (
    MAX_CANDIDATES, MAX_PASSES, MIN_IMPROVEMENT, STOP_SHARE, WEIGHTS, build_objective, group_objective, swap_group)
from tests import popsim_control_build_fixture as control_build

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


def test_search_parameters_are_pinned():
    # A changed value gives a different population for the same seed, so it must be a visible decision.
    assert (MAX_CANDIDATES, MAX_PASSES, STOP_SHARE, MIN_IMPROVEMENT) == (500, 14, 0.002, 1e-9)


def test_group_as_large_as_the_limit_is_compared_in_full():
    # Golden assignment: with exactly max_candidates households nothing is drawn. A limit read as
    # "smaller than", or any other draw from the generator, gives a different one.
    c, cell, t, w = random_group(7, households=12, cells=3)
    new = swap_group(c, cell, np.rint(t), w, np.random.default_rng(7), max_candidates=12)
    np.testing.assert_array_equal(cell, [0, 1, 1, 0, 2, 0, 0, 0, 2, 2, 2, 0])
    np.testing.assert_array_equal(new, [1, 2, 2, 0, 0, 0, 2, 0, 0, 2, 0, 1])


def test_stop_share_ends_the_search_before_the_last_pass():
    c, cell, t, w = random_group(0, households=60, cells=6)
    stopped, one_pass, default = (
        swap_group(c, cell, t, w, np.random.default_rng(0), **options)
        for options in ({"stop_share": 1.0}, {"max_passes": 1}, {}))
    np.testing.assert_array_equal(stopped, one_pass)
    assert (stopped != default).any()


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


# --- build_objective ---------------------------------------------------------------------------

SIZE_SUFFIX = "_Groesse_des_privaten_Haushalts_100m_Gitter"
EMPLOYED_BANDS = ("16_29", "30_39", "40_49", "50_59", "60plus")


@pytest.fixture(scope="module")
def inputs():
    """Arguments of build_objective: the control list of a production run on synthetic cells and donors."""
    # The keys that decide which controls exist, with their values in configs/base_bs.yml.
    controls_df, _ = stage._build_control_frame(
        controls_source="catalog", controls_path=None, source_name="mid",
        control_tiers=("tier0", "tier1", "tier2", "tier3"), employment_grid_on=True, active_entries=[],
        importance_profile=control_build.IMPORTANCE_PROFILE, fine_teen_age_bands=True,
        ownership_grid_on=True, family_controls="minor_child_1km")
    cells = stage._add_aggregated_control_columns(
        control_build.make_cells(), control_build.CONTROL_SOURCE, control_build.SEED_NAME,
        control_build.CONTROL_TIERS, **control_build.AGGREGATE_KWARGS)
    for sex, share in (("M", 0.12), ("F", 0.1)):
        for band in EMPLOYED_BANDS:
            cells[f"EMPLOYED_{sex}_{band}_agg"] = share * cells["POP_TOTAL_100m_adj"]
    # Invented donors, ids unsorted. P_TAET 1 and 2 are employed, 9 is not.
    seed_households = pd.DataFrame(
        [(40, 2, 2, 1), (10, 1, 1, 3), (30, 4, 1, 4)], columns=["H_ID", "H_GR", "H_MIETE", "haustyp"]).assign(H_GEW=1.0)
    seed_persons = pd.DataFrame(
        [(30, 45, 1, 1), (40, 25, 1, 1), (30, 41, 2, 9), (10, 82, 2, 9), (30, 16, 1, 9), (40, 27, 2, 2), (30, 8, 2, 9)],
        columns=["H_ID", "HP_ALTER", "HP_SEX", "P_TAET"])
    return {"controls_df": controls_df, "cells": cells, "seed_households": seed_households,
            "seed_persons": seed_persons, "household_ids": np.array([30, 10, 30, 40])}


def without_controls(controls_df, part_of_name):
    """Drop the 100 m controls whose name contains the given text."""
    return controls_df[~(controls_df["control_field"].str.contains(part_of_name)
                         & (controls_df["geography"] == "ZENSUS100m"))]


def test_production_controls_give_the_contributions_of_each_household(inputs):
    objective = build_objective(**inputs)
    assert Counter(objective.groups) == {
        "size": 6, "age": 11, "persons": 1, "employed": 5, "tenure": 2, "building": 3}
    assert dict(zip(objective.groups, objective.weights)) == WEIGHTS
    family = {"AGE_40_49_agg": 2, "AGE_15_17_agg": 1, "AGE_0_9_agg": 1, "persons": 4, "EMPLOYED_40_49_agg": 1,
              f"4_Personen{SIZE_SUFFIX}": 1, "MieterHH_Tenure_100m_Gitter": 1, "building_type_sonstiges": 1}
    single = {"AGE_80_plus_agg": 1, "persons": 1, f"1_Person{SIZE_SUFFIX}": 1,
              "MieterHH_Tenure_100m_Gitter": 1, "building_type_mehrfamilienhaus": 1}
    couple = {"AGE_20_29_agg": 2, "persons": 2, "EMPLOYED_16_29_agg": 2, f"2_Personen{SIZE_SUFFIX}": 1,
              "EigentuemerHH_Tenure_100m_Gitter": 1, "building_type_ein_zweifamilienhaus": 1}
    rows = [{c: v for c, v in zip(objective.columns, row) if v} for row in objective.contributions]
    assert rows == [family, single, family, couple]


def test_targets_add_the_sexes_and_follow_the_order_of_the_cells(inputs):
    cells = inputs["cells"].iloc[::-1]
    objective = build_objective(**{**inputs, "cells": cells})
    targets = pd.DataFrame(objective.targets, columns=objective.columns, index=cells.index)
    np.testing.assert_allclose(targets["AGE_20_29_agg"], cells["M_AGE_20_29_agg"] + cells["F_AGE_20_29_agg"])
    np.testing.assert_allclose(targets["EMPLOYED_60plus_agg"], 0.22 * cells["POP_TOTAL_100m_adj"])
    # The age bands of the synthetic cells add up to all persons of the cell.
    np.testing.assert_allclose(targets["persons"], cells["POP_TOTAL_100m_adj"])
    for column in (f"3_Personen{SIZE_SUFFIX}", "MieterHH_Tenure_100m_Gitter", "building_type_sonstiges"):
        np.testing.assert_allclose(targets[column], cells[column])


@pytest.mark.parametrize("name", ["school_age_6_9", "POP_TOTAL_100m_adj"])
def test_unknown_control_is_refused(inputs, name):
    row = inputs["controls_df"].iloc[[0]].assign(control_field=f"{name}_ZENSUS100m", geography="ZENSUS100m")
    with pytest.raises(ValueError, match=name):
        build_objective(**{**inputs, "controls_df": pd.concat([inputs["controls_df"], row], ignore_index=True)})


@pytest.mark.parametrize("dropped, left", [("F_AGE_20_29_agg", "M_AGE_20_29_agg"),
                                           ("EMPLOYED_M_40_49_agg", "EMPLOYED_F_40_49_agg")])
def test_band_of_only_one_sex_is_refused(inputs, dropped, left):
    with pytest.raises(ValueError, match=left):
        build_objective(**{**inputs, "controls_df": without_controls(inputs["controls_df"], f"^{dropped}")})


@pytest.mark.parametrize("part_of_name, group", [("(?:Person|Personen|mehr)_Groesse", "size"), ("^[MF]_AGE_", "age")])
def test_household_size_and_age_are_required(inputs, part_of_name, group):
    with pytest.raises(ValueError, match=group):
        build_objective(**{**inputs, "controls_df": without_controls(inputs["controls_df"], part_of_name)})


def test_inactive_optional_groups_are_left_out_and_logged(inputs, caplog):
    controls_df = without_controls(inputs["controls_df"], "EMPLOYED_|_Tenure_|^building_type_")
    with caplog.at_level(logging.INFO):
        objective = build_objective(**{**inputs, "controls_df": controls_df})
    assert set(objective.groups) == {"size", "age", "persons"}
    assert sum(all(g in r.getMessage() for g in ("employed", "tenure", "building")) for r in caplog.records) == 1


def test_missing_target_counts_as_zero_and_is_logged(inputs, caplog):
    cells = inputs["cells"].copy()
    cells.loc[0, "M_AGE_20_29_agg"] = np.nan
    cells["building_type_sonstiges"] = np.nan
    with caplog.at_level(logging.INFO):
        objective = build_objective(**{**inputs, "cells": cells})
    column = objective.columns.index
    assert objective.targets[0, column("AGE_20_29_agg")] == pytest.approx(cells.loc[0, "F_AGE_20_29_agg"])
    assert (objective.targets[:, column("building_type_sonstiges")] == 0).all()
    # 8 cells x 43 controls: 22 age, 10 employed, 6 size, 2 tenure and 3 building columns.
    assert any("335/344" in r.getMessage() for r in caplog.records)
    # One column without any value is a small share of all targets; it must still be a warning.
    assert any(r.levelno == logging.WARNING and "building_type_sonstiges" in r.getMessage() for r in caplog.records)


def test_absent_target_column_is_named(inputs):
    with pytest.raises(ValueError, match="EMPLOYED_F_30_39_agg"):
        build_objective(**{**inputs, "cells": inputs["cells"].drop(columns="EMPLOYED_F_30_39_agg")})


def test_households_missing_in_the_seed_are_named_and_counted(inputs):
    with pytest.raises(KeyError, match="987654"):
        build_objective(**{**inputs, "household_ids": np.array([30, 987654])})
    with pytest.raises(KeyError, match="25 household") as error:
        build_objective(**{**inputs, "household_ids": np.repeat(np.arange(1000, 1025), 2)})
    assert "1000" in str(error.value) and "1024" not in str(error.value)


def test_repeated_donor_id_is_refused_only_where_it_is_used(inputs):
    seed_households = pd.concat([inputs["seed_households"], inputs["seed_households"].iloc[[1]]])
    with pytest.raises(ValueError, match="10"):
        build_objective(**{**inputs, "seed_households": seed_households})
    unused = {**inputs, "household_ids": np.array([40, 30])}
    np.testing.assert_array_equal(build_objective(**{**unused, "seed_households": seed_households}).contributions,
                                  build_objective(**unused).contributions)
