"""Acceptance rule for district controls and the evaluation of two PopulationSim runs (#709)."""
import os
import shutil
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.population_validation import control_acceptance as ca
from braunschweig.popsim import control_spec as cs
from braunschweig.popsim.trips_stage import _donor_diary_frame
from scripts import evaluate_work_time_class_runs as script

D1, D2 = "03101", "03102"


def _margin(ars5, control, category, level, expression, share, *, tier="hard", base="",
            min_age=np.nan, max_age=np.nan, reason=""):
    return {"ars5": ars5, "control": control, "category": category, "level": level, "tier": tier,
            "target_share": share, "expression": expression, "base_expression": base,
            "min_age": min_age, "max_age": max_age, "reason": reason}


@pytest.mark.parametrize("target, passing, failing", [
    (0.015, 0.0175, 0.0185),   # floor 0.3 pp
    (0.046, 0.0505, 0.0510),   # relative bound 0.46 pp
    (0.40, 0.409, 0.411),      # cap 1.0 pp
])
def test_meets_target_takes_fractions_and_uses_floor_relative_bound_and_cap(target, passing, failing):
    assert ca.meets_target(passing, target)
    assert not ca.meets_target(failing, target)
    assert not ca.meets_target(float("nan"), target)


def test_effective_number_of_equal_and_of_unequal_weights():
    assert ca.effective_number(np.array([5.0, 5.0, 5.0, 5.0])) == pytest.approx(4.0)
    assert ca.effective_number(np.array([3.0, 1.0, 0.0, 0.0])) == pytest.approx(1.6)
    assert ca.effective_number(np.array([])) == 0.0


def test_a_household_control_counts_households_not_persons():
    households = pd.DataFrame({"H_ID": [1, 2], "ars5": [D1, D1], "number_of_cars": [0, 1]})
    persons = pd.DataFrame({"H_ID": [1, 2, 2, 2, 2], "P_ID": [1, 1, 2, 3, 4]})
    margins = pd.DataFrame([_margin(D1, "number_of_cars", "0", "household", "(households.number_of_cars == 0)", 0.5)])
    fit = ca.control_fit(households, persons, margins)
    assert fit.loc[0, "realised_share"] == pytest.approx(0.50)  # not 1 person of 5 = 0.20
    assert fit.loc[0, "n_units"] == 2
    assert fit.loc[0, "meets_target"]


def test_a_control_is_judged_on_its_own_universe():
    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    persons = pd.DataFrame({"H_ID": [1, 1, 1], "P_ID": [1, 2, 3], "ars5": [D1] * 3,
                            "HP_ALTER": [20, 30, 10], "flag": [1, 0, 1]})
    margins = pd.DataFrame([_margin(D1, "c", "yes", "person", "(persons.flag == 1)", 0.5, min_age=14)])
    fit = ca.control_fit(households, persons, margins)
    assert fit.loc[0, "realised_share"] == pytest.approx(0.5)  # the child with flag 1 changes nothing
    assert fit.loc[0, "n_units"] == 2


def test_the_school_margins_are_evaluated_although_they_are_no_registry_entries():
    census = pd.DataFrame({"ARS_kreis": [D1, D2], "SCHULABS_STP__21": [30, 10], "SCHULABS_STP__22": [20, 10],
                           "SCHULABS_STP__23": [25, 40], "SCHULABS_STP__24": [25, 40]})
    margins = ca.margins_for_entries([], "unused", kreis_table=census)
    school = margins[margins["control"].str.startswith("schulabschluss_")]
    assert sorted(school["control"].unique()) == ["schulabschluss_high", "schulabschluss_low", "schulabschluss_mid"]
    low = school[(school["control"] == "schulabschluss_low") & (school["ars5"] == D1)]
    assert low["target_share"].iloc[0] == pytest.approx(0.5)  # 50 of the 100 completed degrees
    assert (school["tier"] == ca.CENSUS_TIER).all() and school["active"].all()
    assert (school["min_age"] == cs.TIER3_PERSON_MIN_AGE).all()
    off = ca.margins_for_entries([], "unused", kreis_table=census, census_controls_active=False)
    assert not off["active"].any()  # measured against the census, but no control of the solve

    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    # four completed degrees aged 15+ (2, 2, 3, 4), one without a completed degree (1), one 14-year-old below the cutoff
    persons = pd.DataFrame({"H_ID": [1] * 6, "P_ID": range(6), "ars5": [D1] * 6,
                            "HP_ALTER": [15, 40, 50, 60, 70, 14], "bildung1": [2, 2, 3, 4, 1, 2]})
    fit = ca.control_fit(households, persons, school)
    by = fit.set_index(["ars5", "control"])
    assert by.loc[(D1, "schulabschluss_low"), "realised_share"] == pytest.approx(0.5)
    assert by.loc[(D1, "schulabschluss_mid"), "realised_share"] == pytest.approx(0.25)
    assert by.loc[(D1, "schulabschluss_low"), "meets_target"]
    assert by.loc[(D1, "schulabschluss_low"), "n_units"] == 4
    assert len(fit) == len(school)
    # the second district has no placed person: a row with a reason, not a missing row
    assert (fit.loc[fit["ars5"] == D2, "reason"] != "").all()


def test_thirty_persons_who_borrow_one_diary_are_one_effective_diary():
    own = pd.DataFrame({"H_ID": range(30), "P_ID": 1, "source_H_ID": 7, "source_P_ID": 1,
                        "ars5": D1, "work_time_class": "early"})
    other = pd.DataFrame({"H_ID": [100, 101, 102, 103], "P_ID": 1, "source_H_ID": [8, 8, 8, 9],
                          "source_P_ID": 1, "ars5": D2, "work_time_class": "early"})
    out = ca.diaries_behind(pd.concat([own, other]), "work_time_class", ("early", "late"))
    row = out.set_index(["ars5", "category"])
    assert row.loc[(D1, "early"), "n_persons"] == 30
    assert row.loc[(D1, "early"), "n_diaries"] == 1
    assert row.loc[(D1, "early"), "n_effective_diaries"] == pytest.approx(1.0)
    assert row.loc[(D2, "early"), "n_diaries"] == 2
    assert row.loc[(D2, "early"), "n_effective_diaries"] == pytest.approx(16 / 10)  # diary counts 3 and 1
    assert row.loc[(D1, "late"), "n_diaries"] == 0  # an empty class is a zero row, not a missing one


@pytest.mark.parametrize("persons", [
    # the plan source wins, and several placed persons share a diary
    pd.DataFrame({"H_ID": [1, 2, 3, 4], "P_ID": [1, 1, 1, 1], "source_H_ID": [9, 9, 8, 8],
                  "source_P_ID": [1, 1, 1, 2]}),
    # no plan-source columns: the person's own pair
    pd.DataFrame({"H_ID": [1, 1, 2], "P_ID": [1, 2, 1]}),
    # only one of the two source columns: the own pair, as _donor_diary_frame
    pd.DataFrame({"H_ID": [1, 2], "P_ID": [1, 1], "source_H_ID": [5, 5]}),
])
def test_diary_resolution_agrees_with_the_donor_diary_frame_on_which_columns_win(persons):
    household_key, person_key, _ = ca.diary_keys(persons)
    mine = set(zip(household_key, person_key))
    theirs = _donor_diary_frame(persons)
    assert mine == set(zip(theirs["H_ID"], theirs["P_ID"]))
    assert len(household_key) == len(persons)  # every row keeps its own pair, none removed


def test_a_margin_that_cannot_be_evaluated_is_a_row_with_a_reason():
    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    persons = pd.DataFrame({"H_ID": [1], "P_ID": [1], "ars5": [D1], "HP_ALTER": [30], "flag": [1]})
    margins = pd.DataFrame([
        _margin(D1, "ok", "yes", "person", "(persons.flag == 1)", 1.0),
        _margin(D1, "no_column", "yes", "person", "(persons.absent_column == 1)", 0.5),
        _margin(D2, "no_unit", "yes", "person", "(persons.flag == 1)", 0.5),
        _margin(D1, "no_target", "yes", "person", "(persons.flag == 1)", np.nan),
    ])
    fit = ca.control_fit(households, persons, margins).set_index("control")
    assert list(fit.index) == ["ok", "no_column", "no_unit", "no_target"]
    assert fit.loc["ok", "meets_target"] and fit.loc["ok", "reason"] == ""
    for name in ("no_column", "no_unit", "no_target"):
        assert fit.loc[name, "reason"] != ""
        assert not fit.loc[name, "meets_target"]


def _fit(rows):
    frame = pd.DataFrame(rows, columns=["ars5", "control", "category", "tier", "target_share",
                                        "realised_share", "meets_target", "reason"])
    return frame.assign(file_share=frame["target_share"], realised_share_home=frame["realised_share"],
                        district_basis=ca.DISTRICT_BASIS_SOLVE)


def _row(control, category, tier, met, ars5=D1, reason="", target=0.2):
    realised = target if met else target + 0.05
    return [ars5, control, category, tier, target, realised, met, reason]


def _diaries(early=40.0, late=40.0, ars5=D1):
    return pd.DataFrame({"ars5": [ars5, ars5], "category": ["early", "late"], "n_persons": [50, 50],
                         "n_diaries": [40, 40], "n_effective_diaries": [early, late]})


def test_point_four_fails_only_when_a_hard_control_turns_from_met_to_missed():
    off = _fit([_row("a", "x", "hard", True), _row("b", "x", "hard", False), _row("c", "x", "hard", True),
                _row("d", "x", "hard", False), _row("e", "x", "soft", True),
                _row("work_time_class", "early", "hard", False)])
    on = _fit([_row("a", "x", "hard", False), _row("b", "x", "hard", False), _row("c", "x", "hard", True),
               _row("d", "x", "hard", True), _row("e", "x", "soft", False),
               _row("work_time_class", "early", "hard", True)])
    result = ca.evaluate_control_runs(off, on, _diaries())
    four = result[result["point"] == 4].set_index("control")
    assert list(four.index) == ["a", "b", "c", "d"]  # soft controls and the new control are not point 4
    assert list(four["passed"]) == [False, True, True, True]
    assert "already misses" in four.loc["b", "reason"]  # listed beside, not hidden
    one = result[result["point"] == 1]
    assert one["passed"].all() and len(one) == 1


def test_a_control_missing_in_one_run_is_a_failed_row_with_a_reason():
    off = _fit([_row("a", "x", "hard", True)])
    on = _fit([_row("a", "x", "hard", True), _row("work_time_class", "early", "hard", True)])
    result = ca.evaluate_control_runs(off, on, _diaries())
    row = result[(result["point"] == 1)].iloc[0]
    assert not row["passed"] and "without the control" in row["reason"]


def test_fewer_than_thirty_effective_diaries_fail_point_three():
    off = _fit([_row("work_time_class", "early", "hard", True)])
    on = _fit([_row("work_time_class", "early", "hard", True)])
    result = ca.evaluate_control_runs(off, on, _diaries(early=29.9, late=30.0))
    three = result[result["point"] == 3].set_index("category")
    assert not three.loc["early", "passed"]
    assert three.loc["late", "passed"]  # exactly thirty passes
    assert three.loc["early", "bound"] == ca.MIN_EFFECTIVE_DIARIES


def _school_fields(low, mid, high):
    return {"schulabschluss_low_KREIS": low, "schulabschluss_mid_KREIS": mid, "schulabschluss_high_KREIS": high}


def test_point_two_judges_the_school_mix_on_the_census_share_not_on_the_solve_share():
    # census 20 / 30 / 50 % over the completed degrees; the batch rescaled its totals to 30 / 30 / 40 %
    census = pd.DataFrame({"ARS_kreis": [D1], "SCHULABS_STP__21": [20], "SCHULABS_STP__22": [0],
                           "SCHULABS_STP__23": [30], "SCHULABS_STP__24": [50]})
    margins = ca.margins_for_entries([], "unused", kreis_table=census)
    solve = pd.DataFrame(_school_fields([30.0], [30.0], [40.0]), index=pd.Index([D1], name="ars5"))
    margins = ca.apply_solve_targets(margins, solve)
    # the population matches the solve exactly: 3 low, 3 mid, 4 high
    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    persons = pd.DataFrame({"H_ID": 1, "P_ID": range(10), "ars5": D1, "HP_ALTER": 40,
                            "bildung1": [2] * 3 + [3] * 3 + [4] * 4})
    fit_on = ca.control_fit(households, persons, margins)
    # The OFF population matches the census. Swapping the two runs must change the verdict.
    off_persons = persons.assign(bildung1=[2] * 2 + [3] * 3 + [4] * 5)
    fit_off = ca.control_fit(households, off_persons, margins)
    two = ca.evaluate_control_runs(fit_off, fit_on, _diaries()).query("point == 2").set_index("control")
    assert two.index.is_unique and two["met_off"].all()
    assert dict(two["passed"]) == {"schulabschluss_high": False, "schulabschluss_low": False,
                                   "schulabschluss_mid": True}
    assert two.loc["schulabschluss_low", "value"] == pytest.approx(10.0)  # 30 % realised against 20 % census
    assert two.loc["schulabschluss_low", "bound"] == pytest.approx(ca.meets_target_bound_pp(0.2))
    assert set(two["target_basis"]) == {"census"}
    # the realised-versus-solve comparison is reported beside it, not used for the verdict
    assert two.loc["schulabschluss_low", "solve_value"] == pytest.approx(0.0)
    assert bool(two.loc["schulabschluss_low", "solve_met"])


def test_weekday_partition_is_judged_on_all_eight_solved_cells(tmp_path):
    entry = next(e for e in ca.kac.REGISTRY if e.name == "own_work_by_status")
    path = tmp_path / entry.target_csv_relpath
    path.parent.mkdir(parents=True)
    path.write_text("ars5,full_time_own,part_time_own,marginal_own,apprentice_own,other\n"
                    "03101,.3,.1,.04,.02,.54\nGesamt,.3,.1,.04,.02,.54\n")
    margins = pd.DataFrame(ca._entry_margins(entry, tmp_path, None, [D1]))
    counts = dict(full_time_own=30, part_time_own=10, marginal_core_own=3, apprentice_own=2,
                  other=46, marginal_edge_own=1, marginal_core_other=6, marginal_edge_other=2)
    solved = pd.DataFrame({f"{entry.name}_{k}_KREIS": [v] for k, v in counts.items()}, index=[D1])
    fit = ca.apply_solve_targets(margins, solved).set_index("category")
    assert fit.target_share.to_dict() == pytest.approx({k: v / 100 for k, v in counts.items()})
    assert fit.file_share.dropna().to_dict() == pytest.approx(
        {"full_time_own": .3, "part_time_own": .1, "apprentice_own": .02})


def test_a_solved_student_control_is_judged_on_the_batch_targets_without_the_optional_file():
    entry = next(e for e in ca.kac.REGISTRY if e.name == "student_education_18_29")
    census = pd.DataFrame({"ARS_kreis": [D1], "SCHULABS_STP__21": [1], "SCHULABS_STP__22": [1],
                           "SCHULABS_STP__23": [1], "SCHULABS_STP__24": [1]})
    margins = ca.margins_for_entries([entry], "unused", kreis_table=census, student_targets=None)
    labels = [label for label, _ in entry.categories]
    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    persons = pd.DataFrame({"H_ID": 1, "P_ID": range(8), "ars5": D1, "HP_ALTER": 20, "bildung1": 4,
                            "student_education_18_29": labels * 2})  # 25 % in each category
    solved = pd.DataFrame({**{f"student_education_18_29_{c}_KREIS": [5.0] for c in labels},
                           **_school_fields([0.0], [0.0], [1.0])}, index=pd.Index([D1], name="ars5"))
    fit = ca.control_fit(households, persons, ca.apply_solve_targets(margins, solved))
    four = ca.evaluate_control_runs(fit, fit, _diaries()).query("point == 4")
    assert len(four) == 4 and four["passed"].all() and (four["reason"] == "").all()
    student = fit[fit["control"] == "student_education_18_29"]
    assert student["note"].str.contains("student targets file not given").all()  # kept as provenance
    # no comparison target at all (the batch did not solve the control): still a failure with its reason
    unsolved = ca.control_fit(households, persons, ca.apply_solve_targets(
        margins, solved.drop(columns=[f"student_education_18_29_{c}_KREIS" for c in labels])))
    four = ca.evaluate_control_runs(unsolved, unsolved, _diaries()).query("point == 4")
    assert not four["passed"].any() and four["reason"].str.contains("student targets file not given").all()


# --------------------------------------------------------------------------- #
# The real stage output: one person-level frame keyed by household_id / person_id
# --------------------------------------------------------------------------- #

def _stage_frame():
    """Shaped like ``braunschweig.popsim.stage.execute``: two clones of donor household 1 in different
    districts (same ``H_ID``, different ``household_id``), and one household of another donor."""
    rows = []
    for household_id, donor, district, cars, members, cell in [
            (f"{D1}_1_0", 1, D1, 0, [1, 2], "c1"), (f"{D2}_1_0", 1, D2, 0, [1, 2], "c2"),
            (f"{D2}_2_0", 2, D2, 1, [1], "c3")]:
        for p in members:
            rows.append({"household_id": household_id, "person_id": f"{household_id}_{p}", "H_ID": donor,
                         "P_ID": p, "source_H_ID": donor, "source_P_ID": p, "departement_id": district,
                         "ZENSUS100m": cell, "age": 40, "number_of_cars": cars})
    return pd.DataFrame(rows)


def test_the_stage_output_is_split_by_placed_household_and_clones_keep_their_own_district():
    households, persons = ca.split_stage_population(_stage_frame())
    assert len(households) == 3 and len(persons) == 5  # not one household per donor H_ID
    assert households.set_index("household_id")["ars5"].to_dict() == {
        f"{D1}_1_0": D1, f"{D2}_1_0": D2, f"{D2}_2_0": D2}
    margins = pd.DataFrame([
        _margin(D1, "number_of_cars", "0", "household", "(households.number_of_cars == 0)", 1.0),
        _margin(D2, "number_of_cars", "0", "household", "(households.number_of_cars == 0)", 0.5)])
    fit = ca.control_fit(households, persons, margins).set_index("ars5")
    assert fit.loc[D1, "n_units"] == 1 and fit.loc[D1, "realised_share"] == pytest.approx(1.0)
    assert fit.loc[D2, "n_units"] == 2 and fit.loc[D2, "realised_share"] == pytest.approx(0.5)
    # persons take the district from their placed household, not from the first clone of their donor
    assert persons.groupby("ars5").size().to_dict() == {D1: 2, D2: 3}
    seed = pd.DataFrame({"H_ID": [1, 2], "P_ID": [1, 1], "flag": [1, 0]})
    attached = ca.attach_seed_columns(persons[persons["P_ID"] == 1], seed, ["H_ID", "P_ID"], name="t")
    assert list(attached["flag"]) == [1, 1, 0]  # a donor's value reaches each of its clones


def test_a_placed_household_in_two_districts_raises():
    frame = _stage_frame()
    frame.loc[2, "departement_id"] = D1  # one member of the first D2 clone sits in D1
    with pytest.raises(ValueError, match="more than one district"):
        ca.split_stage_population(frame)


def test_a_person_without_a_district_raises():
    frame = _stage_frame()
    frame.loc[0, "departement_id"] = None
    with pytest.raises(ValueError, match="no value"):
        ca.split_stage_population(frame)


def test_seed_columns_match_across_id_dtypes_and_an_unmatched_donor_raises():
    persons = pd.DataFrame({"H_ID": [1, 1, 2], "P_ID": [1, 2, 1]})  # int64 ids of the stage output
    seed = pd.DataFrame({"H_ID": ["1.0", "1.0", "2.0"], "P_ID": [1.0, 2.0, 1.0],  # float text of the batch seed
                         "trip_class": [0, 1, 2], "bildung1": [2, None, 4]})
    attached = ca.attach_seed_columns(persons, seed, ["H_ID", "P_ID"], name="t")
    assert list(attached["trip_class"]) == [0, 1, 2] and list(attached.index) == [0, 1, 2]
    # a missing value INSIDE a matched row is no unmatched unit; a missing row is
    with pytest.raises(ValueError, match="no seed row"):
        ca.attach_seed_columns(pd.concat([persons, pd.DataFrame({"H_ID": [3], "P_ID": [1]})], ignore_index=True),
                               seed, ["H_ID", "P_ID"], name="t")


def test_a_donor_key_that_is_numeric_on_one_side_only_raises_naming_both_dtypes():
    persons = pd.DataFrame({"H_ID": [1, 2], "P_ID": [1, 1]})  # whole numbers: int64
    seed = pd.DataFrame({"H_ID": ["1", "2"], "P_ID": ["1", "x2"], "trip_class": [0, 1]})  # one id is text
    with pytest.raises(ValueError, match=r"'P_ID' reads as int64.*but as (object|str)"):
        ca.attach_seed_columns(persons, seed, ["H_ID", "P_ID"], name="t")


def _write_batch(work_dir, index, households, persons):
    data = work_dir / f"batch_{index:03d}" / "data"
    data.mkdir(parents=True)
    pd.DataFrame(households).to_csv(data / "seed_households.csv", index=False)
    pd.DataFrame(persons).to_csv(data / "seed_persons.csv", index=False)


def test_the_batch_seed_drops_identical_duplicates_keeps_stratified_subsets_and_refuses_conflicts(tmp_path):
    full_h = {"H_ID": [1, 2], "oek_status": [1, 3]}
    full_p = {"H_ID": [1.0, 2.0], "P_ID": [1, 1], "bildung1": [2, 4]}
    # without stratification every batch holds the full seed
    same = tmp_path / "same"
    for i in (0, 1):
        _write_batch(same, i, full_h, full_p)
    households, persons = ca.read_batch_seed(same)
    assert len(households) == 2 and len(persons) == 2
    # stratified: each batch holds a subset
    strat = tmp_path / "strat"
    _write_batch(strat, 0, {"H_ID": [1], "oek_status": [1]}, {"H_ID": [1.0], "P_ID": [1], "bildung1": [2]})
    _write_batch(strat, 1, {"H_ID": [2], "oek_status": [3]}, {"H_ID": [2.0], "P_ID": [1], "bildung1": [4]})
    households, persons = ca.read_batch_seed(strat)
    assert sorted(households["H_ID"]) == [1, 2] and len(persons) == 2
    # the same key with different values is a conflict
    clash = tmp_path / "clash"
    _write_batch(clash, 0, full_h, full_p)
    _write_batch(clash, 1, {"H_ID": [1, 2], "oek_status": [1, 5]}, full_p)
    with pytest.raises(ValueError, match="different values"):
        ca.read_batch_seed(clash)
    with pytest.raises(FileNotFoundError):
        ca.read_batch_seed(tmp_path / "none")


def test_persons_without_a_district_are_joined_through_household_id_not_h_id():
    households, persons = ca.split_stage_population(_stage_frame())
    joined = ca._persons_with_district(households, persons.drop(columns=["ars5"]))
    assert joined.groupby("ars5").size().to_dict() == {D1: 2, D2: 3}


_WTC = [f"work_time_class_{c}_KREIS" for c in ("early", "late", "evening", "other")]
_SCHOOL = [f"schulabschluss_{c}_KREIS" for c in ("low", "mid", "high")]


def _write_solve(work_dir, index, fields, totals):
    """One batch folder's control list (KREIS rows) and its KREIS control totals."""
    batch = work_dir / f"batch_{index:03d}"
    (batch / "configs").mkdir(parents=True, exist_ok=True)
    (batch / "data").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"target": [f"{f}_target" for f in fields], "geography": "KREIS", "seed_table": "persons",
                  "importance": 1000, "control_field": fields, "expression": "persons.P_ID > 0"}).to_csv(
        batch / "configs" / "controls.csv", index=False)
    pd.DataFrame(totals).to_csv(batch / "data" / "control_totals_KREIS.csv", index=False)


def test_the_solve_targets_replace_the_file_shares_summed_over_the_kreis_parts_of_all_batches(tmp_path):
    fields = _WTC + _SCHOOL
    # D1 is split over both batches, D2 lies in the second only; the KREIS id has a leading zero.
    _write_solve(tmp_path, 0, fields, {"KREIS": [D1], **dict(zip(fields, [[v] for v in (10, 5, 5, 80, 10, 20, 20)]))})
    _write_solve(tmp_path, 1, fields, {"KREIS": [D1, D2], **dict(zip(fields, (
        [10, 1], [15, 1], [0, 1], [75, 97], [10, 25], [20, 25], [30, 50])))})
    solve = ca.read_solve_kreis_targets(tmp_path)
    assert solve.loc[D1, "work_time_class_early_KREIS"] == 20 and solve.loc[D2, "work_time_class_other_KREIS"] == 97
    margins = pd.DataFrame([
        {**_margin(k, "work_time_class", c, "person", "x", 0.05), "active": True}
        for k in (D1, D2) for c in ("early", "late", "evening", "other")]
        + [{**_margin(k, f"schulabschluss_{c}", "yes", "person", "x", 0.3, tier="tier3"), "active": True}
           for k in (D1, D2) for c in ("low", "mid", "high")]
        + [{**_margin(D1, "trip_class", "a", "person", "x", 0.4), "active": True}])
    out = ca.apply_solve_targets(margins, solve).set_index(["ars5", "control", "category"])
    # D1 work_time_class totals 20, 20, 5, 155 of 200; school 20, 40, 50 of 110
    assert out.loc[(D1, "work_time_class", "early"), "target_share"] == pytest.approx(0.1)
    assert out.loc[(D1, "work_time_class", "other"), "target_share"] == pytest.approx(0.775)
    assert out.loc[(D2, "work_time_class", "late"), "target_share"] == pytest.approx(0.01)
    assert out.loc[(D1, "schulabschluss_high", "yes"), "target_share"] == pytest.approx(50 / 110)
    assert (out["file_share"].loc[out.index.get_level_values("control") == "work_time_class"] == 0.05).all()
    assert out.loc[(D1, "work_time_class", "early"), "active"]
    # a margin that was no control of this solve keeps the file share, is inactive and says why
    absent = out.loc[(D1, "trip_class", "a")]
    assert not absent["active"] and absent["target_share"] == 0.4 and "not a control" in absent["reason"]
    # batches that solved different control sets cannot be one run
    _write_solve(tmp_path, 2, _WTC, {"KREIS": [D2], **{f: [1] for f in _WTC}})
    with pytest.raises(ValueError, match="different control"):
        ca.read_solve_kreis_targets(tmp_path)


def test_diary_keys_refuse_completed_members_without_their_plan_source():
    persons = pd.DataFrame({"H_ID": [1, 1], "P_ID": [1, 2], "member_imputed": [False, True]})
    with pytest.raises(ValueError, match="member_imputed"):
        ca.diary_keys(persons)
    _, _, used = ca.diary_keys(persons.assign(member_imputed=False))  # no filler: the own pair is the diary
    assert used == "(H_ID, P_ID)"


# --------------------------------------------------------------------------- #
# The script: class derivation for the evaluation and the whole run
# --------------------------------------------------------------------------- #

def _wege():
    # donor 1/1 works a late duty (14:00 to 22:00); donor 3/1 only makes a business trip (purpose 2)
    return pd.DataFrame({
        "H_ID": [1, 1, 3, 3], "P_ID": [1, 1, 1, 1], "W_ID": [1, 2, 1, 2], "W_ZWECK": [1, 8, 2, 8],
        "hvm_imp": 1, "wegkm_imp": 5.0, "wegmin_imp1": 20, "W_RBW": 0, "W_SO1": 1,
        "W_SZS": [13, 22, 5, 14], "W_SZM": [30, 0, 30, 0], "W_AZS": [14, 22, 6, 14], "W_AZM": [0, 30, 0, 30],
        "W_FOLGETAG": 0, "HP_ALTER": 40, "MODE": 4})


_DERIVE = dict(exclude_rbw_legs=True, drop_leading_arrive_home_leg=True, min_donor_match_share=0.5, name="t",
               time_imputation_mode="keep_readable")


def test_the_class_is_derived_through_the_own_key_and_through_the_plan_source():
    own = pd.DataFrame({"H_ID": [1, 3], "P_ID": [1, 1]})
    assert list(script.ensure_work_time_class(own, _wege(), **_DERIVE)["work_time_class"]) == ["late", "other"]
    # placed persons of other donor ids execute the diary of their plan source
    via_source = pd.DataFrame({"H_ID": [8, 9], "P_ID": [1, 1], "source_H_ID": [1, 3], "source_P_ID": [1, 1]})
    assert list(script.ensure_work_time_class(via_source, _wege(), **_DERIVE)["work_time_class"]) == ["late", "other"]


def test_a_present_class_column_is_not_derived_again_and_a_missing_wege_file_raises():
    persons = pd.DataFrame({"H_ID": [1], "P_ID": [1], "work_time_class": ["early"]})
    assert script.ensure_work_time_class(persons, None, **_DERIVE) is persons
    with pytest.raises(ValueError, match="mid-wege"):
        script.ensure_work_time_class(persons.drop(columns="work_time_class"), None, **_DERIVE)


def test_an_id_mismatch_with_the_wege_table_raises_instead_of_reading_everybody_as_other():
    persons = pd.DataFrame({"H_ID": [100, 101], "P_ID": [1, 1]})  # no donor occurs in the Wege table
    with pytest.raises(ValueError, match="id columns or their dtype"):
        script.ensure_work_time_class(persons, _wege(), **_DERIVE)


def _configured_kreis_fields(work_time_class: str) -> list:
    """The KREIS control fields of the registry entries the default config resolves to (fixture only: a
    real batch solves exactly these, so the pair check of the script finds a consistent pair)."""
    from braunschweig.popsim.stage import config_keys as ck
    view = script._ConfigView(script.read_popsim_config(script.DEFAULT_CONFIG), {}).with_values(
        **{ck.KEY_WORK_TIME_CLASS_CONTROL: work_time_class})
    return [f"{e.name}_{label}_KREIS" for e in script.active_kreis_entries(view, "mid") for label, _ in e.categories]


def _writer_solve_dir(tmp_path, run: str):
    """A batch dir whose control names come from the real producers: the registry entries' controls rendered
    by ``control_spec.render_catalog_csv`` (``controls.csv``) and the totals columns keyed by
    ``controls_builder._kreis_controls_map`` (what ``assemble_batch_folder`` writes), plus the tier-3 school
    controls. Returns the work dir and the configured registry entry names."""
    from braunschweig.popsim.stage import config_keys as ck
    from braunschweig.popsim.stage.controls_builder import _kreis_controls_map
    view = script._ConfigView(script.read_popsim_config(script.DEFAULT_CONFIG), {}).with_values(
        **{ck.KEY_WORK_TIME_CLASS_CONTROL: run})
    entries = script.active_kreis_entries(view, "mid")
    school = [c for c in cs.tier3_controls() if c.geography == "KREIS" and c.name.startswith("schulabschluss_")]
    controls = cs.attribute_kreis_controls(entries) + school
    work_dir = tmp_path / f"{run}_writer_work"
    batch = work_dir / "batch_000"
    (batch / "configs").mkdir(parents=True)
    (batch / "data").mkdir()
    cs.render_catalog_csv(controls, "mid").to_csv(batch / "configs" / "controls.csv", index=False)
    totals = {"KREIS": [D1], **{field: [10] for field in _kreis_controls_map(controls)}}
    pd.DataFrame(totals).to_csv(batch / "data" / "control_totals_KREIS.csv", index=False)
    return work_dir, [e.name for e in entries]


def test_the_pair_check_accepts_the_control_names_the_batch_writer_produces(tmp_path):
    """Point 0 on batch dirs named by the real writer path, not by the registry the check itself reads."""
    solves, configured = {}, {}
    for run in ("off", "on"):
        work_dir, configured[run] = _writer_solve_dir(tmp_path, run)
        solves[run] = ca.read_solve_kreis_targets(work_dir)
    assert not any(c.startswith("work_time_class_") for c in solves["off"].columns)
    assert any(c.startswith("work_time_class_") for c in solves["on"].columns)
    rows = ca.check_run_pair(solves["off"], solves["on"], configured_off=configured["off"],
                             configured_on=configured["on"])
    assert not rows.empty and rows["passed"].all(), rows["reason"].tolist()


@pytest.fixture(scope="module")
def cli_template(tmp_path_factory):
    """Build the consistent OFF/ON batch outputs once; each CLI test can corrupt its own copy."""
    import pickle
    tmp_path = tmp_path_factory.mktemp("control_acceptance")
    census = tmp_path / "census"
    census.mkdir()
    districts = [D1, D2]
    pd.DataFrame({"ARS_kreis": districts, "ERWERBSTAT_KURZ_STP__11": 100}).to_parquet(
        census / "kreis_erwerbsstatus.parquet")
    pd.DataFrame({"ARS_kreis": districts, "SCHULABS_STP__21": 10, "SCHULABS_STP__22": 10, "SCHULABS_STP__23": 30,
                  "SCHULABS_STP__24": 50}).to_parquet(census / "kreis_schulabschluss.parquet")
    pd.DataFrame({"ARS_kreis": districts, **{f"BERUFABS_AUSF_STP__{i}": 10 for i in (2, 11, 12, 13, 14, 15, 16, 17)}}
                 ).to_parquet(census / "kreis_berufl_abschluss.parquet")
    for run in ("off", "on"):
        with open(tmp_path / f"{run}.p", "wb") as handle:
            pickle.dump(_stage_frame(), handle)
    wege = tmp_path / "wege.csv"
    base = _wege()  # donors 1/1 (late) and 3/1; the stage fixture's donors 1/2 and 2/1 get a business-trip day
    pd.concat([base, base[base["H_ID"] == 3].assign(H_ID=2),
               base[base["H_ID"] == 3].assign(H_ID=1, P_ID=2)]).to_csv(wege, index=False)
    for run in ("off", "on"):  # the stage's batch folders; the persons file carries the household id as float text
        data = tmp_path / f"{run}_work" / "batch_000" / "data"
        data.mkdir(parents=True)
        pd.DataFrame({"H_ID": [1, 2], "oek_status": [1, 3]}).to_csv(data / "seed_households.csv", index=False)
        pd.DataFrame({"H_ID": [1.0, 1.0, 2.0], "P_ID": [1, 2, 1], "bildung1": [2, 3, 4]}).to_csv(
            data / "seed_persons.csv", index=False)
        # what the batch solved: the configured registry controls and the school controls in both runs, the
        # work-time classes only with the control
        solved = _configured_kreis_fields(run) + _SCHOOL
        assert (set(_WTC) <= set(solved)) == (run == "on")
        _write_solve(tmp_path / f"{run}_work", 0, solved, {"KREIS": districts, **{f: [10, 20] for f in solved}})
        # the solve geography (no border cell here) and the households the batch placed
        pd.DataFrame({"ZENSUS100m": ["c1", "c2", "c3"], "ZENSUS1km": ["p1", "p2", "p3"], "STAAT": 1, "WELT": 1,
                      "KREIS": [D1, D2, D2]}).to_csv(data / "geo_cross_walk.csv", index=False)
        _write_batch_output(tmp_path / f"{run}_work", _stage_frame())
    # Only the checkout and its committed config are fixed. Every call still
    # reads both stage files, the batch folders, controls and CLI overrides.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(script, "read_popsim_config", cache(script.read_popsim_config))
        patch.setattr(script, "evaluation_commit", cache(script.evaluation_commit))
        yield tmp_path


@pytest.fixture
def cli_inputs(cli_template, tmp_path):
    shutil.copytree(cli_template, tmp_path, dirs_exist_ok=True)
    return _cli_paths(tmp_path)


def _cli_paths(tmp_path):
    data_root = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
    common = ["--data", str(data_root), "--kreis-controls", str(tmp_path / "census"),
              "--out-dir", str(tmp_path / "out"), "--mid-wege", str(tmp_path / "wege.csv")]
    work_dirs = {run: str(tmp_path / f"{run}_work") for run in ("off", "on")}
    return common, {run: str(tmp_path / f"{run}.p") for run in ("off", "on")}, work_dirs


def _write_batch_output(work_dir, stage_frame):
    """``batch_000/output/final_expanded_household_ids.csv``: one row per placed household (cell, donor)."""
    output = Path(work_dir) / "batch_000" / "output"
    output.mkdir(parents=True, exist_ok=True)
    placed = stage_frame.drop_duplicates("household_id")
    placed[["ZENSUS100m", "H_ID"]].to_csv(output / "final_expanded_household_ids.csv", index=False)


def _pair_args(stages, work_dirs, off="off", on="on"):
    return ["--off", stages[off], "--off-work-dir", work_dirs[off], "--on", stages[on], "--on-work-dir", work_dirs[on]]


@pytest.fixture(scope="module")
def evaluated_pair(cli_template, tmp_path_factory):
    """Run the default evaluation once, including the files a later call must replace."""
    tmp_path = tmp_path_factory.mktemp("evaluated_pair")
    shutil.copytree(cli_template, tmp_path, dirs_exist_ok=True)
    common, stages, work_dirs = _cli_paths(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    notes = out / "notes.md"
    notes.write_text("notes of another tool", encoding="utf-8")
    # most districts of the committed targets hold no placed person here, so rows fail: the default exit
    # status says so, and --diagnostics-only writes the same reports with status 0
    assert script.main(_pair_args(stages, work_dirs) + common) == script.EXIT_ACCEPTANCE_FAILED == 4  # not 1: a crash
    failed_default = pd.read_csv(out / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert (~failed_default["passed"]).any()
    assert (out / script.OWNERSHIP_MARKER).is_file()
    assert notes.read_text(encoding="utf-8") == "notes of another tool"
    assert "Verdict: FAILED" in (out / "summary.md").read_text(encoding="utf-8")
    assert len(script.POINT_OUTPUTS) == 5 and all((out / name).is_file() for name in script.POINT_OUTPUTS)
    return tmp_path


@pytest.fixture
def previous_evaluation(evaluated_pair, tmp_path):
    """Each second call starts with an untouched copy of the complete first run."""
    shutil.copytree(evaluated_pair, tmp_path, dirs_exist_ok=True)
    return _cli_paths(tmp_path)


def test_the_script_evaluates_two_stage_outputs_end_to_end(tmp_path, previous_evaluation):
    common, stages, work_dirs = previous_evaluation
    out = tmp_path / "out"
    districts = [D1, D2]
    notes = out / "notes.md"
    failed_default = pd.read_csv(out / "acceptance_populationsim.csv", dtype={"ars5": str})
    (out / "control_fit_on.csv").write_text("stale", encoding="utf-8")
    status = script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"])
    assert status == 0
    assert notes.read_text(encoding="utf-8") == "notes of another tool"
    for name in ("margins_used_off.csv", "margins_used_on.csv", "control_fit_off.csv", "control_fit_on.csv", "diaries_on.csv",
                 "acceptance_populationsim.csv", "summary.md"):
        assert (out / name).is_file()
    margins = pd.read_csv(out / "margins_used_on.csv", dtype={"ars5": str})
    school = margins[margins["control"].str.startswith("schulabschluss_")]
    assert len(school) and school["active"].all()  # solved in both runs
    solved_school = school[school["ars5"].isin(districts)]  # the other districts have no solve row: a reason
    assert solved_school["target_share"].tolist() == pytest.approx([1 / 3] * 6)  # the solve's 10 of 30 per district
    assert school.loc[~school["ars5"].isin(districts), "reason"].str.contains("no KREIS control total").all()
    wtc = {run: pd.read_csv(out / f"margins_used_{run}.csv", dtype={"ars5": str}).query("control == 'work_time_class'")
           for run in ("off", "on")}
    assert wtc["on"]["active"].all() and not wtc["off"]["active"].any()  # the two runs' real control sets
    fit_csv = pd.read_csv(out / "control_fit_on.csv", dtype={"ars5": str})
    fit_on = fit_csv.set_index(["ars5", "control", "category"])
    # the seed column bildung1 reached the placed persons through the batch seed (3 persons of donor 1/2, 1/1, ...)
    assert fit_on.loc[(D1, "schulabschluss_low", "yes"), "n_units"] > 0
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "not covered by it" in summary and str(tmp_path) not in summary
    # the off run's work-time class margins are listed apart as expected, not as unusable targets
    unusable, expected_part = summary.split("## Margins without a usable target")[1].split("## Expected absence")
    assert not [row for row in unusable.splitlines()
                if "work_time_class" in row and "not a control of this run's solve" in row]
    assert "(the control is off in that run)" in expected_part.splitlines()[0]
    assert f"Run without the control: {len(wtc['off'])} margins, expected" in expected_part
    assert "on.p (sha256 " in summary and "commit of the evaluation code: " in summary
    # independent runs with identical populations stay valid and are told apart by their provenance
    assert "byte-identical" in summary and "batch outputs of the work directory, run with the control: sha256" in summary
    assert "District geography: solve district" in summary
    assert set(fit_csv["district_basis"]) == {ca.DISTRICT_BASIS_SOLVE} and "realised_share_home" in fit_csv
    assert "control_tiers: tier0,tier1,tier2,tier3" in summary and "exclude_rbw_legs (class derivation): True" in summary
    acceptance = pd.read_csv(out / "acceptance_populationsim.csv", dtype={"ars5": str})
    pd.testing.assert_frame_equal(acceptance, failed_default)
    assert set(acceptance["point"]) == {0, 1, 2, 3, 4}
    roster = acceptance.query("point == 0 and scope == 'member roster'")
    assert roster["passed"].tolist() == [True] and "all 5 placed persons" in roster["reason"].iloc[0]
    assert acceptance.query("point == 0")["passed"].all()  # a real OFF/ON pair
    identity = acceptance.query("point == 0 and scope == 'run identity'")
    assert len(identity) == 1 and identity["reason"].str.contains("all 3 placed households").all()
    assert set(acceptance.query("point in (1, 4)")["district_basis"]) == {ca.DISTRICT_BASIS_SOLVE}
    assert set(acceptance.query("point == 3")["district_basis"]) == {ca.DISTRICT_BASIS_HOME}
    assert "Verdict: FAILED" in summary


@pytest.mark.parametrize("case", ["same_on_run_twice", "configured_controls_differ_from_solved"])
def test_the_script_rejects_a_pair_that_is_no_off_on_pair(tmp_path, cli_inputs, case):
    common, stages, work_dirs = cli_inputs
    if case == "same_on_run_twice":
        # the run WITH the control passed as both arms: no population without the control was evaluated
        args, expected = _pair_args(stages, work_dirs, off="on"), "work_time_class"
    else:
        # point 4 would cover a configured control list the batches did not solve
        args = _pair_args(stages, work_dirs) + ["--set", "braunschweig.population.popsim.number_of_cars_kreis_control=off"]
        expected = "number_of_cars"
    # --diagnostics-only covers failed rows, never an invalid pair
    assert script.main(args + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    pair = acceptance[(acceptance["point"] == 0) & (acceptance["scope"] == "run pair")]
    assert len(pair) and not pair["passed"].any() and pair["reason"].str.contains(expected).any()
    assert "Verdict: INVALID PAIR" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


def test_the_summary_lists_beside_point_four_only_controls_that_already_miss_without_the_control(tmp_path):

    def full(rows):
        return _fit(rows).reindex(columns=list(ca.FIT_COLUMNS)).fillna("")

    off = full([_row("misses_off", "x", "hard", False), _row("fails_on_only", "x", "hard", True)])
    on = full([_row("misses_off", "x", "hard", False),
               _row("fails_on_only", "x", "hard", False, reason="no eligible unit in the district")])
    acceptance = ca.evaluate_control_runs(off, on, _diaries())
    summary_path = tmp_path / "summary.md"
    script.write_summary(summary_path, acceptance, off, on, on, {})
    text = summary_path.read_text(encoding="utf-8")
    listed = text.split("## Hard controls that miss already")[1].split("## Margins without a usable target")[0]
    assert "already misses the target with the control off" in listed
    assert "no eligible unit" not in listed  # a failure caused by the ON run is not an "already missing" control


def test_the_evaluation_view_defaults_equal_the_stage_defaults():
    from braunschweig.popsim.stage import config_keys as ck
    view = script._ConfigView({}, {})
    assert view.config(ck.KEY_CONTROL_TIERS) == ck.DEFAULT_CONTROL_TIERS
    assert view.config(ck.KEY_CONTROLS_SOURCE) == ck.DEFAULT_CONTROLS_SOURCE
    assert view.config(ck.KEY_STUDENT_EDUCATION_ROLE_SPLIT) == ck.DEFAULT_STUDENT_EDUCATION_ROLE_SPLIT
    assert view.config(ck.KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT) == ck.DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT
    assert (view.config(ck.KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES)
            == ck.DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES)
    # A run config with the own-work control on but without the two split keys resolves its entries.
    on = view.with_values(**{ck.KEY_OWN_WORK_BY_STATUS_CONTROL: "on"})
    assert "own_work_by_status" in [e.name for e in script.active_kreis_entries(on, "mid")]


def test_a_group_with_nan_age_bounds_is_computed_once_for_repeated_margins(monkeypatch):
    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    persons = pd.DataFrame({"H_ID": [1, 1], "P_ID": [1, 2], "ars5": [D1, D1], "HP_ALTER": [30, 40], "flag": [1, 0]})
    margins = pd.DataFrame([_margin(D1, "a", "yes", "person", "(persons.flag == 1)", 0.5),
                            _margin(D1, "a", "no", "person", "(persons.flag == 1)", 0.5)])
    calls = []
    original = ca._flags
    monkeypatch.setattr(ca, "_flags", lambda *args: calls.append(args[0]) or original(*args))
    fit = ca.control_fit(households, persons, margins)
    assert calls.count("(persons.flag == 1)") == 1  # the second margin hits the cache
    assert list(fit["realised_share"]) == [0.5, 0.5]


# --------------------------------------------------------------------------- #
# The census denominator of the school mix must be complete
# --------------------------------------------------------------------------- #

def test_an_incomplete_census_denominator_fails_the_school_comparisons_of_its_district(tmp_path):
    """One source count of the low category missing in one district.

    The real loader reads the parquet; the remaining counts 10 / 30 / 50 and a population with that very
    mix must not pass, because the district's denominator and all three shares are unknown.
    """
    from braunschweig.popsim.mid import load_kreis_control_table
    census = tmp_path / "census"
    census.mkdir()
    pd.DataFrame({"ARS_kreis": [D1, D2], "ERWERBSTAT_KURZ_STP__11": 100}).to_parquet(
        census / "kreis_erwerbsstatus.parquet")
    pd.DataFrame({"ARS_kreis": [D1, D2], "SCHULABS_STP__21": [np.nan, 5.0], "SCHULABS_STP__22": [10.0, 5.0],
                  "SCHULABS_STP__23": [30.0, 0.0], "SCHULABS_STP__24": [50.0, 90.0]}).to_parquet(
        census / "kreis_schulabschluss.parquet")
    pd.DataFrame({"ARS_kreis": [D1, D2], **{f"BERUFABS_AUSF_STP__{i}": 10 for i in (2, 11, 12, 13, 14, 15, 16, 17)}}
                 ).to_parquet(census / "kreis_berufl_abschluss.parquet")
    table = load_kreis_control_table(census)  # the real loader accepts the file
    margins = ca.margins_for_entries([], "unused", kreis_table=table)
    school = margins[margins["control"].str.startswith("schulabschluss_")].set_index(["ars5", "control"])
    for control in ("schulabschluss_low", "schulabschluss_mid", "schulabschluss_high"):
        row = school.loc[(D1, control)]
        assert pd.isna(row["target_share"])
        assert "SCHULABS_STP__21" in row["reason"] and "1 of 4" in row["reason"]
    # a measured zero (SCHULABS_STP__23 of D2) stays a valid count: 10 low, 0 mid, 90 high
    assert school.loc[(D2, "schulabschluss_mid"), "target_share"] == 0.0
    assert school.loc[(D2, "schulabschluss_low"), "target_share"] == pytest.approx(0.1)
    assert school.loc[(D2, "schulabschluss_low"), "reason"] == ""
    # a population with the mix of the remaining counts (1 low, 3 mid, 5 high) fails point 2 in D1
    households = pd.DataFrame({"H_ID": [1, 2], "ars5": [D1, D2]})
    persons = pd.DataFrame({"H_ID": [1] * 9 + [2] * 10, "P_ID": range(19), "ars5": [D1] * 9 + [D2] * 10,
                            "HP_ALTER": 40, "bildung1": [2] + [3] * 3 + [4] * 5 + [2] + [4] * 9})
    fit = ca.control_fit(households, persons, margins)
    two = ca.evaluate_control_runs(fit, fit, _diaries()).query("point == 2").set_index(["ars5", "control"])
    assert not two.loc[D1, "passed"].any()
    assert two.loc[D1, "reason"].str.contains("SCHULABS_STP__21").all()
    assert two.loc[D2, "passed"].all()  # positive control: the complete district passes


# --------------------------------------------------------------------------- #
# Solve-based margins on the district geography the solve used
# --------------------------------------------------------------------------- #

def _border_case(tmp_path):
    """A 20-person cell in D1, its 10-person sibling in D2 (same 1 km parent), and
    a separate 20-person cell in D2; all ten early workers live in the sibling. The crosswalk comes from the
    production builder (dominant district per 1 km parent, population-weighted) and the home district from
    the production zone derivation; the crosswalk is written and read back as the stage's batch file."""
    from braunschweig.popsim import folders
    from braunschweig.popsim.assembly import ARS_COLUMN, derive_zone_ids
    cells = pd.DataFrame({"ZENSUS100m": ["a", "b", "c"], "ZENSUS1km": ["p1", "p1", "p2"],
                          ARS_COLUMN: [f"{D1}0000000", f"{D2}0000000", f"{D2}0000000"],
                          "POP_TOTAL_100m_adj": [20.0, 10.0, 20.0]})
    crosswalk = folders.build_geo_crosswalk(cells, id_col_100m="ZENSUS100m", parent_col="ZENSUS1km",
                                            ars_col=ARS_COLUMN, resolve_parent_kreis=True,
                                            kreis_weight_col="POP_TOTAL_100m_adj")
    data = tmp_path / "work" / "batch_000" / "data"
    data.mkdir(parents=True)
    crosswalk.to_csv(data / "geo_cross_walk.csv", index=False)  # as folders.write_popsim_folder writes it
    rows = []
    for cell, n, klass in (("a", 20, "other"), ("b", 10, "early"), ("c", 20, "other")):
        ars = cells.set_index("ZENSUS100m").loc[cell, ARS_COLUMN]
        for i in range(n):
            rows.append({"household_id": f"{cell}_{i}_0", "person_id": f"{cell}_{i}_0_1", "H_ID": i, "P_ID": 1,
                         "ZENSUS100m": cell, ARS_COLUMN: ars, "HP_ALTER": 40, "work_time_class": klass})
    frame = derive_zone_ids(pd.DataFrame(rows))
    margins = pd.DataFrame([{**_margin(k, "work_time_class", c, "person", f"(persons.work_time_class == '{c}')",
                                       0.2, min_age=14), "active": True}
                            for k in (D1, D2) for c in ("early", "other")])
    solve = pd.DataFrame({"work_time_class_early_KREIS": [10.0, 0.0], "work_time_class_other_KREIS": [20.0, 20.0]},
                         index=pd.Index([D1, D2], name="ars5"))
    return tmp_path / "work", frame, ca.apply_solve_targets(margins, solve)


def test_solve_margins_are_counted_on_the_district_geography_of_the_solve(tmp_path):
    work_dir, frame, margins = _border_case(tmp_path)
    crosswalk = ca.read_solve_crosswalk(work_dir)
    households, persons = ca.split_stage_population(frame, solve_crosswalk=crosswalk)
    assert persons.groupby(ca.SOLVE_DISTRICT_COLUMN).size().to_dict() == {D1: 30, D2: 20}  # the solve geography
    assert persons.groupby("ars5").size().to_dict() == {D1: 20, D2: 30}  # the actual home districts
    fit = ca.control_fit(households, persons, margins, solve_district_column=ca.SOLVE_DISTRICT_COLUMN)
    early = fit[fit["category"] == "early"].set_index("ars5")
    # exact on the solve geography: 10 of 30 in D1, 0 of 20 in D2
    assert early.loc[D1, "realised_share"] == pytest.approx(10 / 30) and early.loc[D1, "n_units"] == 30
    assert early.loc[D2, "realised_share"] == 0.0 and early.loc[D2, "n_units"] == 20
    assert fit["meets_target"].all() and (fit["reason"] == "").all()
    assert (fit["district_basis"] == ca.DISTRICT_BASIS_SOLVE).all()
    # the actual home districts are kept beside it: 0 of 20 in D1, 10 of 30 in D2
    assert early.loc[D1, "realised_share_home"] == 0.0
    assert early.loc[D2, "realised_share_home"] == pytest.approx(1 / 3)
    one = ca.evaluate_control_runs(fit, fit, _diaries()).query("point == 1")
    assert len(one) == len(early) * 2  # both classes in each district
    assert one["passed"].all() and (one["district_basis"] == ca.DISTRICT_BASIS_SOLVE).all()
    # the counter-proof: counted by the home district, as before, both early targets fail
    home = ca.control_fit(households, persons, margins)
    assert not home.loc[home["category"] == "early", "meets_target"].any()
    assert (home["district_basis"] == ca.DISTRICT_BASIS_HOME).all()


def test_a_missing_crosswalk_or_an_unknown_placed_cell_raises(tmp_path):
    work_dir, frame, _ = _border_case(tmp_path)
    crosswalk = ca.read_solve_crosswalk(work_dir)
    with pytest.raises(ValueError, match="not in the solve's geo_cross_walk"):
        ca.split_stage_population(frame.assign(ZENSUS100m=frame["ZENSUS100m"].replace({"c": "z"})),
                                  solve_crosswalk=crosswalk)
    with pytest.raises(KeyError, match="ZENSUS100m"):
        ca.split_stage_population(frame.drop(columns="ZENSUS100m"), solve_crosswalk=crosswalk)
    (work_dir / "batch_000" / "data" / "geo_cross_walk.csv").unlink()
    with pytest.raises(FileNotFoundError, match="geo_cross_walk.csv"):
        ca.read_solve_crosswalk(work_dir)


def test_point_two_judges_the_census_on_the_home_district_and_the_solve_columns_on_the_solve_district():
    row = _row("schulabschluss_low", "yes", "tier3", True)  # realised on the solve geography = target 0.2
    fit = _fit([row]).assign(realised_share_home=0.30)  # the actual home district holds 30 %
    two = ca.evaluate_control_runs(fit, fit, _diaries()).query("point == 2").iloc[0]
    assert not two["passed"] and two["value"] == pytest.approx(10.0)  # census verdict on the home district
    assert two["solve_value"] == pytest.approx(0.0) and bool(two["solve_met"])  # solve part on the solve district
    assert "home district" in two["district_basis"] and "solve district" in two["district_basis"]



# --------------------------------------------------------------------------- #
# Point 0: one stage population cannot be both arms
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("alias", ["same_path", "other_spelling", "hard_link"])
def test_the_script_refuses_one_stage_cache_file_as_both_runs(tmp_path, cli_inputs, alias):
    """--off and --on name one file while the two work dirs are right."""
    common, stages, work_dirs = cli_inputs
    on = Path(stages["on"])
    if alias == "same_path":
        off = on
    elif alias == "other_spelling":
        off = on.parent / "on_work" / ".." / on.name
    else:
        off = tmp_path / "linked.p"
        os.link(on, off)
    stages = {**stages, "off": str(off)}
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    identity = acceptance.query("point == 0 and scope == 'run identity'")
    assert not identity["passed"].any() and identity["reason"].str.contains("same stage cache file").any()
    assert "Verdict: INVALID PAIR" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


def test_the_script_checks_each_stage_cache_file_against_its_own_work_directory(tmp_path, cli_inputs):
    """A stage file of another run (here: one more household than the off solve placed) is no pair member, and no
    override flag accepts it: the households per cell and the clones per donor are compared in both directions."""
    import pickle
    common, stages, work_dirs = cli_inputs
    other = pd.concat([_stage_frame(), _stage_frame().iloc[[4]].assign(household_id=f"{D2}_2_1",
                                                                      person_id=f"{D2}_2_1_1")], ignore_index=True)
    with open(tmp_path / "other.p", "wb") as handle:
        pickle.dump(other, handle)
    stages = {**stages, "off": str(tmp_path / "other.p")}
    for flags in ([], ["--allow-control-signature-mismatch"]):
        status = script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", *flags])
        assert status == script.EXIT_INVALID_PAIR
        acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
        reasons = acceptance.query("point == 0 and not passed")["reason"]
        assert reasons.str.contains("run without the control does not hold the population of its work directory").any()
        assert reasons.str.contains("1 household(s) more", regex=False).any()
        assert reasons.str.contains("4 placed households").any()
        assert "accepted by an override flag" not in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


def test_a_stage_cache_file_of_another_crosswalk_is_an_invalid_pair_not_a_crash(tmp_path, cli_inputs):
    """A placed cell its own work directory's crosswalk lacks (the stage file of another solve) fails point 0 with
    exit 3 and the reports, instead of raising before point 0 is written."""
    common, stages, work_dirs = cli_inputs
    crosswalk = Path(work_dirs["off"]) / "batch_000" / "data" / "geo_cross_walk.csv"
    cells = pd.read_csv(crosswalk, dtype=str)
    cells.assign(ZENSUS100m=cells["ZENSUS100m"].replace({"c3": "c9"})).to_csv(crosswalk, index=False)
    out = tmp_path / "out"
    assert script.main(_pair_args(stages, work_dirs) + common) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(out / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}  # points 1 to 4 need the solve district of every placed cell
    geography = acceptance.query("scope == 'solve geography'")
    assert len(geography) == 1 and not geography["passed"].any()
    reason = geography["reason"].iloc[0]
    assert "run without the control" in reason and "['c3']" in reason and "geo_cross_walk.csv" in reason
    assert acceptance.query("scope == 'run identity'")["passed"].tolist() == [True]  # the households match
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "Verdict: INVALID PAIR" in summary and "points 1 to 4 were not computed" in summary
    assert not (out / "control_fit_off.csv").exists()


def test_a_work_directory_without_batch_output_fails_point_zero_unless_accepted(tmp_path, cli_inputs):
    """Without batch output the stage file cannot be shown to belong to its run: an invalid pair by default; the
    explicit flag accepts it and names the gap in the reason."""
    common, stages, work_dirs = cli_inputs
    shutil.rmtree(Path(work_dirs["off"]) / "batch_000" / "output")
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    identity = acceptance.query("point == 0 and scope == 'run identity'")
    assert not identity["passed"].any()
    assert identity["reason"].str.contains("run without the control holds no batch output").any()
    status = script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", "--allow-missing-batch-output"])
    assert status == 0
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    identity = acceptance.query("point == 0 and scope == 'run identity'")
    assert identity["passed"].tolist() == [True]
    assert identity["reason"].str.contains("accepted by --allow-missing-batch-output").all()


def test_the_script_refuses_two_stage_cache_files_with_one_synpp_name(tmp_path, cli_inputs):
    common, stages, work_dirs = cli_inputs
    name = "braunschweig.popsim.stage__" + "0" * 32 + ".p"
    for run in ("off", "on"):
        (tmp_path / f"cache_{run}").mkdir()
        shutil.copyfile(stages[run], tmp_path / f"cache_{run}" / name)
    stages = {run: str(tmp_path / f"cache_{run}" / name) for run in ("off", "on")}
    assert script.main(_pair_args(stages, work_dirs) + common) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert acceptance.query("point == 0 and not passed")["reason"].str.contains("synpp name").any()


def test_the_script_needs_the_crosswalk_of_each_run(cli_inputs):
    common, stages, work_dirs = cli_inputs
    (Path(work_dirs["on"]) / "batch_000" / "data" / "geo_cross_walk.csv").unlink()
    with pytest.raises(FileNotFoundError, match="geo_cross_walk.csv"):
        script.main(_pair_args(stages, work_dirs) + common)


# --------------------------------------------------------------------------- #
# Point 0: the stage population is the one its own solve placed, after the income placement
# --------------------------------------------------------------------------- #

def _slot_stage(slots):
    """The person-level stage frame of placed slots (``cell``, ``ars5``, ``H_ID``); household ids from the stage's
    own ``expand.assign_synthetic_household_ids``. Donor 3 has two members, donors 1 and 2 one each."""
    from braunschweig.popsim.expand import assign_synthetic_household_ids
    households = assign_synthetic_household_ids(slots.rename(columns={"cell": "ZENSUS100m"}))
    rows = []
    for h in households.itertuples(index=False):
        for p in ([1, 2] if h.H_ID == 3 else [1]):
            rows.append({"household_id": h.household_id, "person_id": f"{h.household_id}_{p}", "H_ID": h.H_ID,
                         "P_ID": p, "source_H_ID": h.H_ID, "source_P_ID": p, "departement_id": h.ars5,
                         "ZENSUS100m": h.ZENSUS100m, "age": 40, "number_of_cars": 0})
    return pd.DataFrame(rows)


def _write_slot_pair(cli_inputs):
    """The CLI fixture with both runs rebuilt on the two-district slot fixture of tests/test_placement_income.py
    (``_two_kreis_slots``: donors 1 and 2 share a control signature, donor 3 has its own), placed in three cells.

    The batch outputs hold the donors BEFORE the income placement; the stage files hold the donors the real
    ``placement_income.reallocate_slots`` assigned. Returns the CLI arguments, the paths, the slots with the
    assigned donors and the number of slots the allocator moved."""
    import pickle
    from braunschweig.popsim.placement_income import reallocate_slots
    common, stages, work_dirs = cli_inputs
    slots = pd.DataFrame({"H_ID": [1, 2, 1, 2, 3, 3], "ars5": [D1, D1, D2, D2, D1, D2],
                          "cell": ["c1", "c1", "c2", "c2", "c1", "c3"]})
    assignment, diag = reallocate_slots(
        slots[["H_ID", "ars5"]], signatures=pd.Series({1: ("a",), 2: ("a",), 3: ("b",)}),
        expected_income_eur=pd.Series({1: 1000.0, 2: 5000.0, 3: 3000.0}), target_factor={D1: 0.8, D2: 1.2})
    placed = slots.assign(H_ID=assignment.to_numpy())
    for run in ("off", "on"):
        data = Path(work_dirs[run]) / "batch_000" / "data"
        pd.DataFrame({"H_ID": [1, 2, 3], "oek_status": [1, 3, 2]}).to_csv(data / "seed_households.csv", index=False)
        pd.DataFrame({"H_ID": [1.0, 2.0, 3.0, 3.0], "P_ID": [1, 1, 1, 2], "bildung1": [2, 3, 4, 2]}).to_csv(
            data / "seed_persons.csv", index=False)
        slots.rename(columns={"cell": "ZENSUS100m"})[["ZENSUS100m", "H_ID"]].to_csv(
            Path(work_dirs[run]) / "batch_000" / "output" / "final_expanded_household_ids.csv", index=False)
        with open(stages[run], "wb") as handle:
            pickle.dump(_slot_stage(placed), handle)
    return common, stages, work_dirs, placed, int(diag["n_moved"])


def _point_zero(tmp_path):
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    return acceptance[acceptance["point"] == 0]


def _replace_stage(path, frame):
    import pickle
    with open(path, "wb") as handle:
        pickle.dump(frame, handle)


def test_a_stage_the_income_placement_reassigned_is_the_population_of_its_own_solve(tmp_path, cli_inputs):
    """The default income placement reassigns donors between cells of one control signature after the batch CSV
    was written: such a stage passes point 0 without any override, while a population of the same size from
    another solve fails with every override, and one that breaks the control composition of a cell fails by
    default."""
    common, stages, work_dirs, placed, n_moved = _write_slot_pair(cli_inputs)
    args = _pair_args(stages, work_dirs) + common + ["--diagnostics-only"]
    # the fixture really exercises the allocator: donors moved, and one donor cloned twice into one cell
    assert n_moved > 0 and placed.duplicated(["cell", "H_ID"]).any()
    assert placed["H_ID"].tolist() != [1, 2, 1, 2, 3, 3]

    assert script.main(args) == 0
    identity = _point_zero(tmp_path).query("scope == 'run identity'")
    assert len(identity) == 1 and identity["passed"].all()
    assert f"{n_moved} moved between cells" in identity["reason"].iloc[0]
    assert "accepted by an override flag" not in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")

    # another solve's population with the same cells and the same number of households: other clone counts
    foreign = _slot_stage(placed.assign(H_ID=[1, 1, 1, 2, 3, 3]))
    _replace_stage(stages["on"], foreign)
    for flags in ([], ["--allow-control-signature-mismatch"]):
        assert script.main(args + flags) == script.EXIT_INVALID_PAIR
        reasons = _point_zero(tmp_path).query("scope == 'run identity' and not passed")["reason"]
        assert reasons.str.contains("run with the control does not hold the population").any()
        assert reasons.str.contains("clones per donor").any()

    # the same donors and the same households per cell, but a donor of another control signature in a cell
    swapped = placed.copy()
    swapped.loc[[3, 5], "H_ID"] = swapped.loc[[5, 3], "H_ID"].to_numpy()  # c2 gets donor 3, c3 a one-person donor
    assert sorted(swapped["H_ID"]) == sorted(placed["H_ID"])
    _replace_stage(stages["on"], _slot_stage(swapped))
    assert script.main(args) == script.EXIT_INVALID_PAIR
    reasons = _point_zero(tmp_path).query("scope == 'run identity' and not passed")["reason"]
    assert reasons.str.contains("control signature").any() and not reasons.str.contains("clones per donor").any()
    # only this unverified level has an override; it is recorded on the row and in the summary
    assert script.main(args + ["--allow-control-signature-mismatch"]) == 0
    note = _point_zero(tmp_path).query("scope == 'run identity'")["reason"].iloc[0]
    assert "accepted by --allow-control-signature-mismatch" in note
    assert "point-0 checks accepted by an override flag" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("missing", ["a_household", "one_of_two_clones_in_one_cell"])
def test_a_stage_that_lacks_households_of_its_solve_fails_point_zero(tmp_path, cli_inputs, missing):
    """A truncated stage (every remaining household is a row of the batch outputs) is no pair member: the
    comparison runs in both directions with multiplicities, and no override accepts it."""
    common, stages, work_dirs, placed, _ = _write_slot_pair(cli_inputs)
    if missing == "a_household":
        kept = placed.drop(index=5)
    else:
        kept = placed.drop(index=placed.index[placed.duplicated(["cell", "H_ID"])][0])
    _replace_stage(stages["on"], _slot_stage(kept))
    for flags in ([], ["--allow-control-signature-mismatch"]):
        status = script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", *flags])
        assert status == script.EXIT_INVALID_PAIR
        reasons = _point_zero(tmp_path).query("scope == 'run identity' and not passed")["reason"]
        assert reasons.str.contains("lacks 1 household").any(), reasons.tolist()


@pytest.mark.parametrize("kreis", ["", "99999"])
def test_a_populated_cell_without_a_district_of_the_solve_fails_point_zero(tmp_path, cli_inputs, kreis):
    """A placed cell the crosswalk knows but gives no district, or a district outside the run's KREIS control
    totals, would drop its persons from every solve-based share: the pair is invalid before any share is counted."""
    common, stages, work_dirs = cli_inputs
    crosswalk = Path(work_dirs["on"]) / "batch_000" / "data" / "geo_cross_walk.csv"
    cells = pd.read_csv(crosswalk, dtype=str)
    cells.loc[cells["ZENSUS100m"] == "c1", "KREIS"] = kreis
    cells.to_csv(crosswalk, index=False)
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}
    geography = acceptance.query("scope == 'solve geography' and not passed")
    assert len(geography) == 1
    reason = geography["reason"].iloc[0]
    # the two persons of the placed household in c1 would not be counted in any district of the solve
    assert "run with the control" in reason and "2 of 5 persons" in reason and "['c1']" in reason


@pytest.mark.parametrize("damage", ["donor_absent_from_the_seed", "unmapped_cell", "crash"])
def test_a_second_call_leaves_no_report_of_the_first_call_in_the_output_directory(
        tmp_path, previous_evaluation, damage):
    """A failed stage identity, an invalid geography or a crash in a reused --out-dir: the verdict and the reports
    of the earlier call are gone, so the directory holds only evidence of the latest call."""
    common, stages, work_dirs = previous_evaluation
    out = tmp_path / "out"
    args = _pair_args(stages, work_dirs) + common
    if damage == "donor_absent_from_the_seed":
        frame = _stage_frame()
        frame.loc[frame["household_id"] == f"{D2}_2_0", "H_ID"] = 99  # the cell ids stay valid
        _replace_stage(stages["on"], frame)
    elif damage == "unmapped_cell":
        crosswalk = Path(work_dirs["off"]) / "batch_000" / "data" / "geo_cross_walk.csv"
        cells = pd.read_csv(crosswalk, dtype=str)
        cells.assign(ZENSUS100m=cells["ZENSUS100m"].replace({"c3": "c9"})).to_csv(crosswalk, index=False)
    else:
        (Path(work_dirs["on"]) / "batch_000" / "data" / "seed_persons.csv").unlink()
    if damage == "crash":
        with pytest.raises(FileNotFoundError, match="seed_persons.csv"):
            script.main(args)
        assert not (out / "summary.md").exists() and not (out / "acceptance_populationsim.csv").exists()
    else:
        assert script.main(args) == script.EXIT_INVALID_PAIR
        summary = (out / "summary.md").read_text(encoding="utf-8")
        assert "Verdict: INVALID PAIR" in summary and "Verdict: FAILED" not in summary
        assert "points 1 to 4 were not computed" in summary
        acceptance = pd.read_csv(out / "acceptance_populationsim.csv", dtype={"ars5": str})
        assert set(acceptance["point"]) == {0} and not acceptance["passed"].all()
    assert not [name for name in script.POINT_OUTPUTS if (out / name).exists()]


def test_the_signatures_read_from_a_batch_folder_split_the_donors_as_the_income_placement_does(tmp_path):
    """Point 0 rebuilds each donor's control signature from the run's own controls.csv and batch seed. It must
    give the donor partition of ``placement_income.donor_control_signatures`` for the same controls (the
    placement exchanges donors inside that partition), read through the real writer of ``controls.csv``; an
    expression that does not evaluate is an error, never a signature."""
    from braunschweig.popsim.placement_income import donor_control_signatures
    controls = [
        cs.CatalogControl(name="hh2", geography=cs.GEO_100M, seed_table="households", importance=1000,
                          census_source=("hh2",), seed_expressions={"mid": "(households.H_GR == 2)"}),
        cs.CatalogControl(name="m3039", geography=cs.GEO_KREIS, seed_table="persons", importance=1000,
                          census_source=("m3039",),
                          seed_expressions={"mid": "(persons.HP_ALTER > 29)&(persons.HP_ALTER < 40)"})]
    # donors 1 and 2: two members, one aged 30-39; donor 3: two members, both 30-39; donor 4: one member
    households = pd.DataFrame({"H_ID": [1, 2, 3, 4], "H_GR": [2, 2, 2, 1]})
    persons = pd.DataFrame({"H_ID": [1.0, 1.0, 2.0, 2.0, 3.0, 3.0, 4.0], "P_ID": [1, 2, 1, 2, 1, 2, 1],
                            "HP_ALTER": [30, 45, 31, 50, 32, 33, 70]})
    batch = tmp_path / "batch_000" / "configs"
    batch.mkdir(parents=True)
    cs.render_catalog_csv(controls, "mid").to_csv(batch / "controls.csv", index=False)
    read = ca.solve_control_signatures(tmp_path, households, persons)
    placement = donor_control_signatures(controls, households, persons.assign(H_ID=persons["H_ID"].astype(int)))
    donors = [1, 2, 3, 4]
    assert ({(a, b) for a in donors for b in donors if read[str(a)] == read[str(b)]}
            == {(a, b) for a in donors for b in donors if placement.loc[a] == placement.loc[b]})
    assert read["1"] == read["2"] and read.nunique() == 3  # by hand: 1 and 2 alike, 3 and 4 each apart

    pd.DataFrame({"target": ["x_target"], "geography": "KREIS", "seed_table": "households", "importance": 1,
                  "control_field": ["x"], "expression": ["households.no_such_column == 1"]}).to_csv(
        batch / "controls.csv", index=False)
    with pytest.raises(ca.ControlSignatureError, match="no_such_column"):
        ca.solve_control_signatures(tmp_path, households, persons)


def test_the_cli_refuses_to_overwrite_an_unowned_summary(tmp_path, cli_inputs, capsys):
    common, stages, work_dirs = cli_inputs
    out = tmp_path / "out"
    out.mkdir()
    (out / "summary.md").write_text("notes of another tool", encoding="utf-8")
    args = _pair_args(stages, work_dirs) + common
    with pytest.raises(SystemExit) as refused:
        script.main(args)
    assert refused.value.code == 2
    assert "summary.md" in capsys.readouterr().err
    assert (out / "summary.md").read_text(encoding="utf-8") == "notes of another tool"
    assert [path.name for path in out.iterdir()] == ["summary.md"]  # nothing written, nothing claimed


@pytest.mark.parametrize("damage", ["expression_fails", "donor_missing_from_the_seed"])
def test_signatures_that_cannot_be_built_fail_point_zero_with_and_without_the_override(tmp_path, cli_inputs, damage):
    """The override covers a mismatch of the control signatures per cell, not signatures that cannot be built: a
    control expression that does not evaluate, or a placed donor without a row in the batch seed (which would
    crash later in the seed join), is an invalid pair with exit 3 either way."""
    common, stages, work_dirs = cli_inputs
    if damage == "expression_fails":
        path = Path(work_dirs["on"]) / "batch_000" / "configs" / "controls.csv"
        pd.read_csv(path).assign(expression="persons.no_such_column > 0").to_csv(path, index=False)
        expected = "no_such_column"
    else:
        # the batch placed donor 99 and the stage holds it (the donors agree), but the batch seed has no row for it
        frame = _stage_frame()
        frame.loc[frame["household_id"] == f"{D2}_2_0", ["H_ID", "source_H_ID"]] = 99
        _replace_stage(stages["on"], frame)
        _write_batch_output(work_dirs["on"], frame)
        expected = "without a row in the batch seed"
    for flags in ([], ["--allow-control-signature-mismatch"]):
        status = script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", *flags])
        assert status == script.EXIT_INVALID_PAIR
        identity = _point_zero(tmp_path).query("scope == 'run identity'")
        assert not identity["passed"].any() and identity["reason"].str.contains(expected).any()
        assert "accepted by an override flag" not in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


def test_a_stage_person_without_a_home_district_fails_point_zero(tmp_path, cli_inputs):
    """A placed person without departement_id cannot be counted on the home district: an invalid pair with its
    point-0 row and exit 3, not a crash that leaves no verdict."""
    common, stages, work_dirs = cli_inputs
    frame = _stage_frame()
    frame["departement_id"] = frame["departement_id"].astype(object)
    frame.loc[0, "departement_id"] = None
    _replace_stage(stages["on"], frame)
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}
    home = acceptance.query("scope == 'home district'")
    assert len(home) == 1 and not home["passed"].any()
    assert "run with the control" in home["reason"].iloc[0] and "1 of 5 persons" in home["reason"].iloc[0]
    assert "Verdict: INVALID PAIR" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("damage, expected", [
    # every two-person household keeps only member 1: the households are intact, the persons are not
    ("truncated", "1 member(s) of the donor roster missing"),
    # member 1 in place of member 2 with its own person_id: the person count is right, the roster is not
    ("substituted", "1 member(s) repeated"),
    # a member the donor household does not have (another donor's person)
    ("foreign", "not in the donor roster"),
])
def test_a_stage_that_drops_or_repeats_household_members_fails_point_zero(tmp_path, cli_inputs, damage, expected):
    """Point 0 compares the members of every placed household with its donor's roster in the batch seed (with
    multiplicity): a stage with intact households but missing, repeated or foreign members is an invalid pair
    before any share is computed. The end-to-end comparison checks the intact roster."""
    common, stages, work_dirs = cli_inputs
    args = _pair_args(stages, work_dirs) + common + ["--diagnostics-only"]
    frame = _stage_frame()
    second = frame["P_ID"] == 2  # member 2 of the two clones of donor 1
    if damage == "truncated":
        frame = frame[~(second & (frame["household_id"] == f"{D1}_1_0"))]
    elif damage == "substituted":
        frame.loc[second & (frame["household_id"] == f"{D1}_1_0"), ["P_ID", "source_P_ID"]] = 1
    else:
        frame.loc[(frame["household_id"] == f"{D2}_2_0"), ["P_ID", "source_P_ID"]] = 2
    _replace_stage(stages["on"], frame)
    assert script.main(args) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}
    reasons = acceptance.query("scope == 'member roster' and not passed")["reason"]
    # a substituted or foreign member also leaves the replaced roster member missing
    assert len(reasons) == (1 if damage == "truncated" else 2), reasons.tolist()
    assert reasons.str.contains("run with the control").all() and not reasons.str.contains("without the control").any()
    assert reasons.str.contains(expected, regex=False).any(), reasons.tolist()
    assert (damage == "truncated") or reasons.str.contains("missing").any()
    assert "Verdict: INVALID PAIR" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("home", ["99999", "03241", "", "   "])
def test_a_home_district_outside_the_census_evaluation_fails_point_zero(tmp_path, cli_inputs, home):
    """A blank home district was padded to ``00000`` and a foreign one (``99999``, or a real district outside the
    evaluated region) passed: its persons silently left the census and diary denominators of their real district.
    Every placed person must be counted in a district of the evaluation, before point 2 is computed."""
    common, stages, work_dirs = cli_inputs
    frame = _stage_frame()
    frame["departement_id"] = frame["departement_id"].astype(object)
    frame.loc[frame["household_id"] == f"{D1}_1_0", "departement_id"] = home
    _replace_stage(stages["on"], frame)
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}
    reasons = acceptance.query("scope == 'home district' and not passed")["reason"]
    assert len(reasons) >= 1 and reasons.str.contains("run with the control").all()
    # the two persons of the placed household in D1 cannot be counted in a district of the evaluation
    assert reasons.str.contains("2 of 5 persons").any(), reasons.tolist()
    if home.strip():
        assert reasons.str.contains(home).any()
    else:
        assert reasons.str.contains("no home district").any() and not reasons.str.contains("00000").any()


def test_a_border_cell_counted_in_another_solve_district_keeps_a_valid_home_district(tmp_path, cli_inputs):
    """Positive control: a 100 m cell whose 1 km parent lies mostly in the neighbouring district is solved there
    (crosswalk KREIS) while its persons keep their own home district; both are districts of the evaluation."""
    common, stages, work_dirs = cli_inputs
    for run in ("off", "on"):
        crosswalk = Path(work_dirs[run]) / "batch_000" / "data" / "geo_cross_walk.csv"
        cells = pd.read_csv(crosswalk, dtype=str)
        cells.loc[cells["ZENSUS100m"] == "c2", "KREIS"] = D1  # home district of the household in c2: D2
        cells.to_csv(crosswalk, index=False)
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == 0
    point_zero = _point_zero(tmp_path)
    assert point_zero["passed"].all() and "home district" in set(point_zero["scope"])
    home = point_zero.query("scope == 'home district'")["reason"].iloc[0]
    assert "5 of 5" in home or "all 5" in home, home


@pytest.mark.parametrize("damage", ["no_P_ID_column", "missing_P_ID_value"])
def test_a_stage_without_readable_member_keys_fails_point_zero(tmp_path, cli_inputs, damage):
    """A stage whose members cannot be keyed (no P_ID column, a missing P_ID) cannot be compared with the donor
    rosters: a failed point-0 row and exit 3, not a crash without a verdict."""
    common, stages, work_dirs = cli_inputs
    frame = _stage_frame()
    if damage == "no_P_ID_column":
        frame = frame.drop(columns="P_ID")
    else:
        frame["P_ID"] = frame["P_ID"].astype(float)
        frame.loc[0, "P_ID"] = np.nan
    _replace_stage(stages["on"], frame)
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}
    reasons = acceptance.query("scope == 'member roster' and not passed")["reason"]
    assert len(reasons) == 1 and "run with the control" in reasons.iloc[0] and "P_ID" in reasons.iloc[0]
    # the same holds for the donor household key, which the CLI's run identity check reads first
    assert "H_ID" in " ".join(ca.member_roster_problems(_stage_frame().drop(columns="H_ID"),
                                                        pd.DataFrame({"H_ID": [1], "P_ID": [1]})))


@pytest.mark.parametrize("damage", ["no_target_files", "unreadable_census_table"])
def test_margins_that_cannot_be_built_fail_point_zero_instead_of_crashing(tmp_path, cli_inputs, damage):
    """Point 0 accounts for every home district against the districts of the margins; when the targets or the
    census Kreis table cannot be read, that check has no districts: a failed point-0 row with the cause, exit 3."""
    common, stages, work_dirs = cli_inputs
    if damage == "no_target_files":
        empty = tmp_path / "empty_data"
        empty.mkdir()
        common[common.index("--data") + 1] = str(empty)
    else:
        census = Path(common[common.index("--kreis-controls") + 1])
        (census / "kreis_schulabschluss.parquet").write_bytes(b"not a parquet file")
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only"]) == script.EXIT_INVALID_PAIR
    acceptance = pd.read_csv(tmp_path / "out" / "acceptance_populationsim.csv", dtype={"ars5": str})
    assert set(acceptance["point"]) == {0}
    reasons = acceptance.query("scope == 'home district' and not passed")["reason"]
    assert len(reasons) == 1 and "cannot be built" in reasons.iloc[0], reasons.tolist()
    assert "Verdict: INVALID PAIR" in (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")


def _mode_sensitive_wege():
    """Donor 7/1: an early duty (05:30-06:00 to work, 14:00-14:30 home), then a shopping leg leaving 18:00 whose
    arrival is MiD code 99 (own duration 30 min). keep_readable imputes only that arrival (early stays early);
    whole_chain rewrites the chain, so the seed reads every leg as unreadable (other). Donors 8/1 to 11/1 have the
    same early duty fully reported (the seed requires somebody in a shift class and bounds the unclassified
    stays)."""
    h_ids = [7, 7, 7] + [h for h in (8, 9, 10, 11) for _leg in (1, 2)]
    return pd.DataFrame({
        "H_ID": h_ids, "P_ID": 1, "W_ID": [1, 2, 3] + [1, 2] * 4, "W_ZWECK": [1, 8, 4] + [1, 8] * 4, "hvm_imp": 1,
        "wegkm_imp": 5.0, "wegmin_imp1": 30.0, "W_RBW": 0, "W_SO1": 1, "W_SZS": [5, 14, 18] + [5, 14] * 4,
        "W_SZM": [30, 0, 0] + [30, 0] * 4, "W_AZS": [6, 14, 99] + [6, 14] * 4, "W_AZM": [0, 30, 99] + [0, 30] * 4,
        "W_FOLGETAG": 0, "HP_ALTER": 40, "MODE": 4})


@pytest.mark.parametrize("mode, expected", [("whole_chain", "other"), ("keep_readable", "early")])
def test_the_derived_class_follows_the_runs_imputation_mode(mode, expected):
    """PR #722 second review: the class derived for a run without a stored class (the control-off run) must use
    the stage-A mode the runs used, as the stored class of the other run did; with whole_chain the same diary is
    other, with keep_readable early, so a defaulted mode would compare different classes for identical diaries."""
    from braunschweig.popsim.mid.participation import derive_work_time_class_seed
    wege = _mode_sensitive_wege()
    stored = derive_work_time_class_seed(
        pd.DataFrame({"H_ID": [7, 8, 9, 10, 11], "P_ID": 1, "HP_ALTER": 40}), wege, exclude_rbw_legs=True,
        drop_leading_arrive_home_leg=True, max_unclassified_stay_share=1.0, time_imputation_mode=mode)
    derived = script.ensure_work_time_class(pd.DataFrame({"H_ID": [7, 8, 9, 10, 11], "P_ID": 1}), wege,
                                            **{**_DERIVE, "time_imputation_mode": mode})
    assert derived["work_time_class"].tolist() == stored["work_time_class"].tolist() == [expected] + ["early"] * 4


def test_the_script_records_the_imputation_mode_and_refuses_an_unknown_one(tmp_path, cli_inputs):
    """The evaluation resolves the stage-A mode like its other settings (--set over the yml over the stage
    default), writes it into summary.md, and raises on a value the stage does not know and on a pair the stages
    refuse: whole_chain with the default day placement next_day_flag (ADR-0220) or with inserted ways out (ADR-0279,
    on in the default yml); whole_chain with clock_order and without them runs."""
    common, stages, work_dirs = cli_inputs
    no_insertion = ["--set", "braunschweig.population.popsim.insert_missing_outbound_legs=false"]
    key = "braunschweig.population.popsim.time_imputation_mode"
    placement = "braunschweig.population.popsim.mid_day_placement"
    with pytest.raises(ValueError, match="clock_order"):
        script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", "--set", f"{key}=whole_chain",
                                                              *no_insertion])
    with pytest.raises(ValueError, match="insert_missing_outbound_legs"):
        script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", "--set", f"{key}=whole_chain",
                                                              "--set", f"{placement}=clock_order"])
    assert script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", "--set",
                                                                  f"{key}=whole_chain", "--set",
                                                                  f"{placement}=clock_order", *no_insertion]) == 0
    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "time_imputation_mode (class derivation): whole_chain" in summary
    repairs = next(line for line in summary.splitlines() if "MiD leg repairs (class derivation)" in line)
    assert "merge_home_stages=True" in repairs and "insert_missing_outbound_legs" not in repairs
    with pytest.raises(ValueError, match="time_imputation_mode"):
        script.main(_pair_args(stages, work_dirs) + common + ["--diagnostics-only", "--set", f"{key}=sometimes"])


def test_pair_isolates_the_changed_control_and_preserves_other_targets(tmp_path):
    """Both arms keep shift controls. A different employment total invalidates the comparison."""
    work, names = _writer_solve_dir(tmp_path, "on")
    on = ca.read_solve_kreis_targets(work)
    control = "student_work_leg"
    off = on.drop(columns=[c for c in on if c.startswith(f"{control}_")])

    def passed():
        rows = ca.check_run_pair(off, on, configured_off=[n for n in names if n != control],
                                 configured_on=names, control=control)
        return not rows.empty and rows["passed"].all()

    assert passed()
    off["work_by_employment_employed_work_KREIS"] += 1
    assert not passed()
