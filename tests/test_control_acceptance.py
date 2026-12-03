"""Acceptance rule for district controls and the evaluation of two PopulationSim runs (#709)."""
import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.population_validation import control_acceptance as ca
from braunschweig.popsim import control_spec as cs
from braunschweig.popsim.trips_stage import _donor_diary_frame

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
    assert (school["tier"] == ca.CENSUS_TIER).all()

    households = pd.DataFrame({"H_ID": [1], "ars5": [D1]})
    # four completed degrees aged 15+ (2, 2, 3, 4), one without a completed degree (1), one child (age 10)
    persons = pd.DataFrame({"H_ID": [1] * 6, "P_ID": range(6), "ars5": [D1] * 6,
                            "HP_ALTER": [30, 40, 50, 60, 70, 10], "bildung1": [2, 2, 3, 4, 1, 2]})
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
    return pd.DataFrame(rows, columns=["ars5", "control", "category", "tier", "target_share",
                                       "realised_share", "meets_target", "reason"])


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


def test_school_control_is_point_two_and_judged_on_the_run_with_the_control():
    off = _fit([_row("schulabschluss_low", "yes", "tier3", False)])
    on = _fit([_row("schulabschluss_low", "yes", "tier3", False)])
    result = ca.evaluate_control_runs(off, on, _diaries())
    two = result[result["point"] == 2]
    assert len(two) == 1 and not two["passed"].iloc[0]
    assert cs.TIER3_PERSON_MIN_AGE == 15
