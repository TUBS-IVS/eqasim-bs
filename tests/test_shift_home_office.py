"""Regression cases for day-level protection and survey-cohort quota accounting."""

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.commute_day import home_targets


def test_reporting_day_target_includes_protected_absent_and_inherited_days():
    workers = pd.DataFrame({"person_id": [1, 2, 3, 4, 5, 6], "assigned_distance_class": "lt10"})
    states = pd.DataFrame({"person_id": workers.person_id, "commute_day_state": [
        "home", "at_workplace", "at_workplace", "absent", "home", "at_workplace"], "reason": "old"})
    # 1..4 and 7..8 carry comparable diaries. Person 7 already works at home, 8 is absent.
    observed = pd.DataFrame({"person_id": [1, 2, 3, 4, 7, 8],
                             "distance_class": "lt10",
                             "diary_state": ["at_workplace"] * 4 + ["at_home", "at_home"]}
                            ).set_index("person_id")
    table = pd.DataFrame({"distance_class": ["lt10"], "share_at_home": [0.5]})
    adjusted, rows = home_targets.allocate(states, workers, observed, [8], [1, 5],
                                           [1, 2, 3, 5, 6], table, np.random.RandomState(12))
    homes = adjusted.loc[adjusted.commute_day_state.eq("home"), "person_id"]
    assert set(homes) == {2, 3, 6}
    report = home_targets.check_result(rows, homes, workers, observed).set_index("cohort")
    assert report.loc["mid_comparable", "final_share"] == 0.5
    assert report.loc["outside_reference", "final_home"] == 1
    assert adjusted.set_index("person_id").at[4, "commute_day_state"] == "absent"
    with pytest.raises(ValueError, match="target infeasible"):
        home_targets.allocate(states, workers, observed, [8], [1, 2, 5], [3, 6],
                              table, np.random.RandomState(12))


def test_immutable_home_diary_above_rounded_band_target_is_infeasible():
    # Both residents have a fixed diary and no day workplace. Only one home day is allowed.
    workers = pd.DataFrame({"person_id": pd.Series(dtype=int), "assigned_distance_class": []})
    states = workers[["person_id"]].assign(commute_day_state="", reason="")
    observed = pd.DataFrame({"person_id": [1, 2], "distance_class": "lt10",
                             "diary_state": "at_home"}).set_index("person_id")
    table = pd.DataFrame({"distance_class": ["lt10"], "share_at_home": [0.5]})
    with pytest.raises(ValueError, match="mid_comparable/lt10: target 1, observed home days 2"):
        home_targets.allocate(states, workers, observed, [], [], [], table, np.random.RandomState(12))


def test_donor_education_and_car_constraints_apply_before_redistribution():
    people = pd.DataFrame({"person_id": [1, 2, 3], "has_car": [True, True, None],
                           "has_children_u14": False, "has_active_escort": False,
                           "has_education_location": [False, True, True]})
    donors = pd.DataFrame({"has_car": [True], "has_children_u14": False,
                           "has_active_escort": False, "has_education_leg": True})
    assert home_targets.matchable_workers(people, donors).tolist() == [2]


def test_original_early_shift_requires_the_final_assigned_shift_location():
    rows = []
    for pid, start, end in [(1, 6, 14), (2, 6, 14), (3, 10, 18)]:
        for i, hour in enumerate((start, end)):
            rows.append(dict(person_id=pid, trip_index=i, to_own_workplace=i == 0,
                             departure_time=3600 * hour - (600 if i == 0 else 0),
                             arrival_time=3600 * hour + (600 if i == 1 else 0),
                             is_synthetic_closure=False, followed_by_dropped_leg=False,
                             time_imputed=False))
    work = pd.DataFrame({"person_id": [1, 2, 3], "location_id": ["plant", "office", "plant"]})
    places = pd.DataFrame({"location_id": ["plant", "office"], "is_shift_place": [True, False]})
    assert home_targets.shift_days(pd.DataFrame(rows), home_targets.shift_sites(work, places)).tolist() == [1]


def test_observed_days_follow_executed_diary_and_survey_response(tmp_path):
    raw = pd.DataFrame({
        "H_ID": [10, 11, 12, 13], "P_ID": 1, "M_HOFF": [1, 1, 0, 1], "arbwo": 1,
        "P_STARB1": [1, 2, 1, 1], "starb2": [1, 409, 2, 99], "P_ARB_ENTF": 25})
    raw.to_csv(tmp_path / home_targets.MID_PERSONS_FILE, sep=";", index=False)
    people = pd.DataFrame({"person_id": [1, 2, 3, 4], "employed": True, "H_ID": 999,
                           "P_ID": 1, "source_H_ID": [10, 11, 12, 13], "source_P_ID": 1})
    days = home_targets.diary_days(people, tmp_path)
    assert days.diary_state.to_dict() == {1: "at_home", 2: "did_not_work"}
    assert days.distance_class.tolist() == ["25_50", "25_50"]
