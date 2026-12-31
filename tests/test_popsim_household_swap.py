"""Household swap: the swap inside one group of cells, and the objective built from the controls."""

import json
import logging
from collections import Counter

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import household_swap, stage
from braunschweig.popsim.assembly import ARS_COLUMN
from braunschweig.popsim.household_swap import (
    MAX_CANDIDATES, MAX_PASSES, MIN_IMPROVEMENT, STOP_SHARE, WEIGHTS, build_objective, group_objective, swap_group,
    swap_households)
from braunschweig.popsim.placement_income import donor_control_matrix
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


# --- swap_households ---------------------------------------------------------------------------

# (batch, square, Kreis, number of cells). The second square lies in three Kreise; its single cell
# in 03157 has no partner, so 4 of the 5 groups are swapped.
REGION_PARTS = ((0, "N3234000E4356000", "03101", 6), (0, "N3235000E4356000", "03101", 4),
                (0, "N3235000E4356000", "03158", 4), (0, "N3235000E4356000", "03157", 1),
                (1, "N3234000E4357000", "03158", 5))
HOUSEHOLDS_PER_CELL = 8


@pytest.fixture(scope="module")
def region(inputs):
    """Arguments of swap_households: two batches, three squares, one of them across Kreis borders.

    The targets of a cell are what the households of a hidden second assignment add up to; it
    shuffles the households inside each part, so every part can reach its targets.
    """
    rng = np.random.default_rng(0)
    size = rng.integers(1, 5, 60)
    ids = rng.permutation(np.arange(100, 160))
    seed_households = pd.DataFrame({"H_ID": ids, "H_GR": size, "H_MIETE": rng.integers(1, 3, 60),
                                    "haustyp": rng.integers(1, 5, 60), "H_GEW": 1.0})
    persons = size.sum()
    seed_persons = pd.DataFrame({"H_ID": np.repeat(ids, size), "HP_ALTER": rng.integers(0, 95, persons),
                                 "HP_SEX": rng.integers(1, 3, persons), "P_TAET": rng.choice([1, 2, 9], persons)})

    controls = [household_swap._SeedControl(row.control_field.removesuffix("_ZENSUS100m"), row.seed_table, row.expression)
                for row in inputs["controls_df"].itertuples() if row.geography == "ZENSUS100m"]
    per_donor, donors, names = donor_control_matrix(controls, seed_households, seed_persons)
    combined, cells = [], []
    for batch, square, kreis, count in REGION_PARTS:
        north, east = int(square[1:8]), int(square[9:])
        own_cells = [f"CRS3035RES100mN{north + 100 * k}E{east + 100 * int(kreis[-1])}" for k in range(count)]
        households = rng.choice(ids, count * HOUSEHOLDS_PER_CELL)
        hidden = per_donor[donors.get_indexer(rng.permutation(households))]
        cells.append(pd.DataFrame(hidden.reshape(count, HOUSEHOLDS_PER_CELL, -1).sum(axis=1), columns=names).assign(
            ZENSUS100m=own_cells, ZENSUS1km=f"CRS3035RES1000m{square}", **{ARS_COLUMN: f"{kreis}0000000"}))
        combined.append(pd.DataFrame({"ZENSUS100m": np.repeat(own_cells, HOUSEHOLDS_PER_CELL), "H_ID": households,
                                      "ZENSUS1km": f"CRS3035RES1000m{square}", "source_batch": batch}))
    return {"combined": pd.concat(combined, ignore_index=True), "cells": pd.concat(cells, ignore_index=True),
            "controls_df": inputs["controls_df"], "seed_households": seed_households, "seed_persons": seed_persons}


def region_objective(region, combined):
    """The objective of the whole region, from the public functions on a table of placed households."""
    objective = build_objective(region["controls_df"], region["cells"], region["seed_households"],
                                region["seed_persons"], combined["H_ID"].to_numpy())
    cell = pd.Index(region["cells"]["ZENSUS100m"]).get_indexer(combined["ZENSUS100m"])
    return group_objective(objective.contributions, cell, objective.targets, objective.weights)


def test_only_the_cell_column_changes(region):
    out, report = swap_households(**region, random_seed=1, num_workers=1)
    before = region["combined"]
    pd.testing.assert_frame_equal(out.drop(columns="ZENSUS100m"), before.drop(columns="ZENSUS100m"))
    assert list(out.columns) == list(before.columns)
    assert report["moved"] == int((out["ZENSUS100m"] != before["ZENSUS100m"]).sum()) > 0
    assert report["objective_after"] < report["objective_before"]


def test_report_counts_and_objective(region):
    out, report = swap_households(**region, random_seed=1, num_workers=1)
    assert json.loads(json.dumps(report)) == report
    assert (report["households"], report["groups"], report["groups_with_a_single_cell"]) == (160, 4, 1)
    for moment, combined in (("before", region["combined"]), ("after", out)):
        assert report[f"objective_{moment}"] == pytest.approx(region_objective(region, combined))
        by_group = report[f"objective_{moment}_by_group"]
        assert set(by_group) == set(WEIGHTS)
        assert sum(by_group.values()) == pytest.approx(report[f"objective_{moment}"])


def test_report_counts_the_missing_target_values(region):
    # 20 cells with households x 43 controls. A cell without households is no target of the swap.
    cells = pd.concat([region["cells"], region["cells"].iloc[[0]].assign(
        ZENSUS100m="CRS3035RES100mN3234900E4356900", M_AGE_20_29_agg=np.nan)], ignore_index=True)
    _, report = swap_households(**{**region, "cells": cells}, random_seed=1, num_workers=1)
    assert (report["missing_target_values"], report["target_values"]) == (0, 860)
    assert report["missing_target_values_by_column"] == {}

    zeros = cells.copy()
    zeros.loc[3, "M_AGE_20_29_agg"] = 0.0                # 1 of 20 cells: not above the threshold of 5 %
    zeros.loc[[2, 8, 15], "building_type_sonstiges"] = 0.0
    gaps = zeros.copy()
    gaps.loc[3, "M_AGE_20_29_agg"] = np.nan
    gaps.loc[[2, 8, 15], "building_type_sonstiges"] = np.nan
    out, report = swap_households(**{**region, "cells": gaps}, random_seed=1, num_workers=1)
    assert json.loads(json.dumps(report)) == report
    assert (report["missing_target_values"], report["target_values"]) == (4, 860)
    assert report["missing_target_values_by_column"] == {"building_type_sonstiges": 3}
    # Counting changes nothing: a missing target still acts as 0.
    pd.testing.assert_frame_equal(
        out, swap_households(**{**region, "cells": zeros}, random_seed=1, num_workers=1)[0])


def test_result_does_not_depend_on_the_number_of_workers(region):
    # Slower than the other tests: a real pool, whose processes import the module on Windows.
    a, _ = swap_households(**region, random_seed=1, num_workers=1)
    b, _ = swap_households(**region, random_seed=1, num_workers=3)
    pd.testing.assert_frame_equal(a, b)


def test_swaps_stay_inside_square_batch_and_kreis(region):
    out, _ = swap_households(**region, random_seed=1, num_workers=1)
    where = region["cells"].set_index("ZENSUS100m")
    kreis = where[ARS_COLUMN].str[:5]
    assert (out["ZENSUS100m"].map(where["ZENSUS1km"]) == region["combined"]["ZENSUS1km"]).all()
    assert (out["ZENSUS100m"].map(kreis) == region["combined"]["ZENSUS100m"].map(kreis)).all()


def test_each_group_has_its_own_random_stream(region, monkeypatch):
    # The two Kreis parts of one square would otherwise share a stream.
    first_draws = []

    def record(contributions, cell, targets, weights, rng):
        first_draws.append(rng.random())
        return cell

    monkeypatch.setattr(household_swap, "swap_group", record)
    swap_households(**region, random_seed=7, num_workers=1)
    seeds = [(7, 0, 3234, 4356), (7, 0, 3235, 4356, 3101), (7, 0, 3235, 4356, 3158), (7, 1, 3234, 4357)]
    assert sorted(first_draws) == sorted(np.random.default_rng(seed).random() for seed in seeds)


def test_a_lost_household_stops_the_run(region, monkeypatch):
    monkeypatch.setattr(household_swap, "swap_group", lambda c, cell, *a, **k: np.zeros_like(cell))
    with pytest.raises(RuntimeError, match="household count"):
        swap_households(**region, random_seed=1, num_workers=1)


def test_failed_swap_writes_cell_evidence_before_invariant_check(region, monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(household_swap, "swap_group", lambda c, cell, *a, **k: np.zeros_like(cell))
    context = SimpleNamespace(path=lambda: tmp_path, set_info=lambda *args: None)
    targets = region["combined"]["ZENSUS100m"].value_counts()
    inputs = {key: value for key, value in region.items() if key != "combined"}
    with pytest.raises(RuntimeError, match="after_swap"):
        stage._swap_households_between_cells(
            context, SimpleNamespace(combined=region["combined"]), **inputs,
            random_seed=1, num_workers=1, targets=targets)
    counts = pd.read_csv(tmp_path / "household_counts_after_swap.csv")
    assert counts.difference.ne(0).any() and counts.difference.sum() == 0


@pytest.mark.parametrize("merged, message", [((0, 1), "100 m controls"), ((1, 3), "household ids")],
                         ids=["two squares", "two Kreise of one square"])
def test_a_wrong_grouping_stops_the_run(region, monkeypatch, merged, message):
    # Households trade cells across a border while every cell keeps its number of households.
    real_groups = household_swap._swap_groups

    def groups_with_two_merged(*args):
        groups = real_groups(*args)
        keep, drop = (sorted(groups)[position] for position in merged)
        groups[keep] = np.concatenate([groups[keep], groups.pop(drop)])
        return groups

    monkeypatch.setattr(household_swap, "_swap_groups", groups_with_two_merged)
    with pytest.raises(RuntimeError, match=message):
        swap_households(**region, random_seed=1, num_workers=1)


def without_persons(region):
    used = region["combined"]["H_ID"].iloc[0]
    return {"seed_persons": region["seed_persons"][region["seed_persons"]["H_ID"] != used]}, str(used)


def without_cell(region):
    used = region["combined"]["ZENSUS100m"].iloc[0]
    return {"cells": region["cells"][region["cells"]["ZENSUS100m"] != used]}, used


def without_ars(region):
    cells = region["cells"].copy()
    cells.loc[0, ARS_COLUMN] = None
    return {"cells": cells}, cells.loc[0, "ZENSUS100m"]


def without_batch(region):
    combined = region["combined"].copy()
    combined.loc[[0, 1, 2], "source_batch"] = None
    return {"combined": combined}, "3 household row.*source_batch"


def without_square(region):
    cells = region["cells"].copy()
    cells.loc[0, "ZENSUS1km"] = None
    return {"cells": cells}, f"{HOUSEHOLDS_PER_CELL} household row.*ZENSUS1km"


# Without the refusal, households without a batch or square belong to no group and never swap.
@pytest.mark.parametrize("broken", [without_persons, without_cell, without_ars, without_batch, without_square])
def test_broken_input_is_refused_and_named(region, broken):
    change, name = broken(region)
    with pytest.raises(ValueError, match=name):
        swap_households(**{**region, **change}, random_seed=1, num_workers=1)
