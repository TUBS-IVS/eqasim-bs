"""Regression cases for day-level protection and survey-cohort quota accounting."""

import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.commute_day import home_targets


def test_habits_rank_before_old_draw_without_excluding_unknown_or_explicit_no(tmp_path, caplog):
    # Attribute and initial diary donors differ. Own ids alone would give everyone a "no".
    raw = pd.DataFrame({
        "H_ID": 10, "P_ID": range(1, 9), "M_HOFF": [1] * 7 + [0], "arbwo": 1,
        "P_STARB1": 1, "starb2": 2, "P_ARB_ENTF": 5,
        "hoff1_diff": [5, 1, 3, 2, 4, 99, np.nan, 5]})
    raw.to_csv(tmp_path / home_targets.MID_PERSONS_FILE, sep=";", index=False)
    people = pd.DataFrame({
        "person_id": range(1, 11), "employed": True, "H_ID": 10, "P_ID": 1,
        "attribute_source_H_ID": 10, "attribute_source_P_ID": [1, 2, 3, 4, 5, 6, 1, 1, 8, 1],
        "source_H_ID": 10, "source_P_ID": [1, 3, 3, 4, 5, 1, 7, 2, 8, 1]})
    observed, habits = home_targets.diary_inputs(people, tmp_path, home_habits_enabled=True)
    assert set(observed.index) == {1, 2, 3, 4, 5, 6, 7, 8, 10}
    assert habits.to_dict() == {
        1: "no", 2: "whole_day", 3: "whole_day", 4: "other", 5: "other",
        6: "missing", 7: "missing", 8: "inconsistent", 9: "missing", 10: "no"}
    workers = people[["person_id"]].assign(assigned_distance_class="lt10")
    states = workers[["person_id"]].assign(commute_day_state="at_workplace", reason="old")
    states.loc[states.person_id.isin([1, 4]), "commute_day_state"] = "home"
    # Four measured slots. Keep 4 before the seeded tie between neutrals (6 wins).
    table = pd.DataFrame({"distance_class": ["lt10"], "share_at_home": [4 / 9]})
    args = (states, workers, observed, [], [], workers.person_id, table)
    legacy_rng = np.random.RandomState(1234)
    legacy, _ = home_targets.allocate(*args, legacy_rng)
    rng = np.random.RandomState(1234)
    adjusted, rows = home_targets.allocate(*args, rng, habits=habits)
    assert legacy.loc[legacy.commute_day_state.eq("home"), "person_id"].tolist() == [1, 4, 6, 7]
    assert adjusted.loc[adjusted.commute_day_state.eq("home"), "person_id"].tolist() == [2, 3, 4, 6]
    assert rng.random_sample() == legacy_rng.random_sample()
    measured = rows.set_index("cohort").loc["mid_comparable"]
    assert measured.eligible_missing == 2 and measured.selected_missing == 1
    assert measured.eligible_inconsistent == 1 and measured.selected_no == 0
    # Each cohort always emits its rate at INFO. Only warnings indicate a breached limit.
    caplog.clear()
    caplog.set_level(logging.WARNING, logger=home_targets.__name__)
    coverage = home_targets.habit_coverage(rows, {"mid_comparable": 0.3, "outside_reference": 0.99})
    assert coverage["mid_comparable"]["fallback_share"] == pytest.approx(3 / 9)
    assert coverage["outside_reference"]["fallback_share"] == 1
    assert any("mid_comparable" in message for message in caplog.messages)
    assert any("outside_reference" in message for message in caplog.messages)
    caplog.clear()
    home_targets.habit_coverage(rows, {"mid_comparable": 0.5, "outside_reference": 0.99})
    assert not any("mid_comparable" in message for message in caplog.messages)
    assert any("outside_reference" in message for message in caplog.messages)


def test_outside_cap_uses_first_present_draw_per_band_and_pooled_tail_probability():
    workers = pd.DataFrame({"person_id": range(1, 10), "assigned_distance_class":
                            ["100_200", "gt200", "100_200", "100_200", "gt200", "gt200",
                             "gt200", "gt200", "lt10"]})
    observed = workers.iloc[:2][["person_id"]].assign(
        distance_class="100_200", diary_state="at_workplace").set_index("person_id")
    states = workers[["person_id"]].assign(commute_day_state="at_workplace", reason="old")
    states.loc[states.person_id.isin([3, 5, 9]), "commute_day_state"] = "home"
    table = pd.DataFrame({"distance_class": ["100_200"], "share_at_home": [0.5]})
    args = (states, workers, observed, [3], [], workers.person_id, table)
    _, legacy = home_targets.allocate(*args, np.random.RandomState(1234))
    assert legacy.target.tolist() == [1, 1, 2, 1]
    adjusted, rows = home_targets.allocate(*args, np.random.RandomState(1234),
                                           habits=pd.Series(dtype=object))
    homes = adjusted.loc[adjusted.commute_day_state.eq("home") & adjusted.person_id.ne(3), "person_id"]
    report = home_targets.check_result(rows, homes, workers, observed)
    assert report.final_home.tolist() == [1, 0, 1, 1]
    assert report.cap_binding.tolist() == [False, True, True, False]
    assert report.zero_cap_binding.tolist() == [False, True, False, False]
    assert report.uncapped_target.tolist() == legacy.target.tolist()
    assert report.iloc[-1].target_source == "no_comparable_draw_pool_keep_existing_total"
    assert report.eligible_missing.tolist() == report.eligible_workers.tolist()

    # A cap cannot raise a lower estimate. All four >200 km candidates start at home.
    more_home = states.copy()
    more_home.loc[more_home.person_id.isin([6, 7, 8]), "commute_day_state"] = "home"
    _, lower = home_targets.allocate(more_home, *args[1:], np.random.RandomState(1234),
                                     habits=pd.Series(dtype=object))
    tail = lower.loc[lower.distance_class.eq("gt200")].squeeze()
    assert tail.baseline_home == 4 and tail.target == tail.uncapped_target == 2
    assert not tail.cap_binding

    with pytest.raises(ValueError, match="outside_reference/lt10"):
        home_targets.allocate(states, workers, observed, [3], [9], workers.person_id, table,
                              np.random.RandomState(1234), habits=pd.Series(dtype=object))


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


def test_single_denials_rank_after_unknown_habits_only_when_deprioritised(tmp_path):
    """#419 test state F, commute_day_deprioritise_single_no: a denial confirmed by only one of the two MiD
    sources (the other unknown or different) becomes single_no and ranks after unknown habits; the plain
    habit ranking keeps it among the unknowns. Same inputs as the habit test above."""
    raw = pd.DataFrame({
        "H_ID": 10, "P_ID": range(1, 9), "M_HOFF": [1] * 7 + [0], "arbwo": 1,
        "P_STARB1": 1, "starb2": 2, "P_ARB_ENTF": 5,
        "hoff1_diff": [5, 1, 3, 2, 4, 99, np.nan, 5]})
    raw.to_csv(tmp_path / home_targets.MID_PERSONS_FILE, sep=";", index=False)
    people = pd.DataFrame({
        "person_id": range(1, 11), "employed": True, "H_ID": 10, "P_ID": 1,
        "attribute_source_H_ID": 10, "attribute_source_P_ID": [1, 2, 3, 4, 5, 6, 1, 1, 8, 1],
        "source_H_ID": 10, "source_P_ID": [1, 3, 3, 4, 5, 1, 7, 2, 8, 1]})
    observed, plain = home_targets.diary_inputs(people, tmp_path, home_habits_enabled=True)
    _, ranked = home_targets.diary_inputs(people, tmp_path, home_habits_enabled=True, deprioritise_single_no=True)
    # 6: attribute unknown, diary "never"; 7: attribute "never", diary unknown; 8: attribute "never", diary
    # "parts of days". Agreed denials (1, 10) stay "no".
    assert (plain[6], plain[7], plain[8]) == ("missing", "missing", "inconsistent")
    assert (ranked[6], ranked[7], ranked[8]) == ("single_no",) * 3
    assert ranked.drop([6, 7, 8]).equals(plain.drop([6, 7, 8]))
    workers = people[["person_id"]].assign(assigned_distance_class="lt10")
    states = workers[["person_id"]].assign(commute_day_state="at_workplace", reason="old")
    states.loc[states.person_id.isin([1, 4]), "commute_day_state"] = "home"
    table = pd.DataFrame({"distance_class": ["lt10"], "share_at_home": [4 / 9]})
    args = (states, workers, observed, [], [], workers.person_id, table)
    before, _ = home_targets.allocate(*args, np.random.RandomState(1234), habits=plain)
    after, rows = home_targets.allocate(*args, np.random.RandomState(1234), habits=ranked,
                                        deprioritise_single_no=True)
    home_before = set(before.loc[before.commute_day_state.eq("home"), "person_id"])
    home_after = set(after.loc[after.commute_day_state.eq("home"), "person_id"])
    assert 6 in home_before and not home_after & {1, 6, 7, 8, 10}
    assert len(home_after) == len(home_before) == 4          # the target still holds
