"""Checks on the boundary between cached plans, survey diaries and the offline audit."""
import runpy
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.analysis.synthesis import home_office_archive as archive


def test_habit_comparison_ignores_answers_outside_the_mid_module(tmp_path):
    script = Path(__file__).resolve().parents[1] / "docs/runs/artifacts/commute-day-habits-2026-12-15/compare.py"
    path = tmp_path / "MiD2023_Personen.csv"
    path.write_text("H_ID;P_ID;M_HOFF;hoff1_diff\n1;1;1;3\n2;1;0;5\n2;2;;1\n", encoding="latin1")
    codes = runpy.run_path(str(script))["read_habits"](path)
    assert codes.dropna().to_dict() == {(1, 1): 3}


def test_replay_reads_each_resident_once_and_keeps_non_worker_blanks():
    persons = pd.DataFrame({
        "person_id": [3, 1, 2], "hts_id": [10, 11, 12], "age": 38,
        "employed": [False, True, True], "household_id": 45,
    })
    absence = pd.DataFrame({
        "person_id": [1, 2, 3], "day_absence_state": ["present", "absent_individual", "present"],
    })
    states = pd.DataFrame({"person_id": [1, 3], "commute_day_state": ["home", "at_workplace"]})
    residents = archive.resident_projection(persons, absence, states)
    assert residents.person_id.tolist() == [3, 1, 2]
    assert residents.commute_day_state.iloc[:2].tolist() == ["at_workplace", "home"]
    assert pd.isna(residents.commute_day_state.iloc[2])
    assert residents.day_absence_state.iloc[2] == "absent_individual"
    with pytest.raises(ValueError, match="absence"):
        archive.resident_projection(persons, absence.iloc[1:], states)
    with pytest.raises(ValueError, match="commute"):
        archive.resident_projection(persons, absence, states.replace({"person_id": {3: 7}}))


def test_replay_refuses_a_protected_shift_conflict_or_missing_audit():
    evidence = {"protected_shift_home_after": 0, "home_diaries_introducing_shift_at_shift_site": 0}
    assert archive.verify_shift_protection(evidence) == evidence
    for field in evidence:
        with pytest.raises(ValueError, match="shift"):
            archive.verify_shift_protection({**evidence, field: 1})
        with pytest.raises(ValueError, match="shift"):
            archive.verify_shift_protection({k: v for k, v in evidence.items() if k != field})


def test_present_shift_protection_checks_the_complete_plan_and_excludes_general_absence():
    states = pd.DataFrame({"person_id": range(40), "reason": ["onsite_shift"] * 21 + ["other"] * 19,
                           "commute_day_state": "at_workplace"})
    residents = states[["person_id"]].assign(day_absence_state="present", hts_id=range(40))
    residents.loc[20, "day_absence_state"] = "absent_household"
    sources = pd.DataFrame({"source_person_id": range(40), "H_ID": range(40)})
    trips = pd.DataFrame({"person_id": range(20), "trip_index": 0, "preceding_purpose": "home",
                          "following_purpose": "work", "is_synthetic_closure": False, "to_own_workplace": True})
    diagnostics = {"protected_shift_home_before": 20}
    assert archive.shift_visits(states, residents, sources, trips, diagnostics) == {
        "protected_present_reassigned": 20, "protected_own_arrival": 20,
    }
    trips.loc[1, "is_synthetic_closure"] = True
    assert archive.shift_visits(states, residents, sources, trips, diagnostics)["protected_own_arrival"] is None
    with pytest.raises(ValueError, match="protected"):
        archive.shift_visits(states, residents, sources, trips, {"protected_shift_home_before": 21})


def test_final_visit_requires_a_physical_own_arrival():
    trips = pd.DataFrame({
        "person_id": [1, 2, 3, 4, 5, 6, 6],
        "trip_index": [0, 0, 0, 0, 0, 0, 1],
        "preceding_purpose": ["home", "work", "home", "home", "home", "home", "work"],
        "following_purpose": ["work", "home", "work", "outside", "work", "work", "home"],
        "to_own_workplace": [True, False, False, True, True, True, False],
        "portal_leg": [False, False, False, True, False, False, False],
        "is_synthetic_closure": [False, False, False, False, True, False, False],
    })
    visits = archive.trip_flags(trips, pd.Series(range(1, 8), name="person_id")).set_index("person_id")
    assert visits.index[visits.own_arrival].tolist() == [1, 6]
    assert visits.index[visits.business_trip].tolist() == [3]
    assert visits.index[visits.work_in_progress].tolist() == [2]
    assert visits.loc[5, "broad_work_arrival"]
    assert not visits.loc[7].any()
    with pytest.raises(ValueError, match="to_own_workplace"):
        archive.trip_flags(trips.drop(columns="to_own_workplace"), trips.person_id)


def test_education_only_and_mixed_apprentice_days():
    trips = pd.DataFrame({
        "person_id": [1, 2, 3, 3, 4, 4, 4],
        "trip_index": [0, 0, 0, 1, 0, 1, 2],
        "preceding_purpose": "home",
        "following_purpose": ["education", "work", "work", "education", "education", "education", "work"],
        "to_own_workplace": [False, True, True, False, False, False, False],
        "portal_leg": [False] * 4 + [True, False, False],
        "is_synthetic_closure": [False] * 5 + [True, False],
    })
    flags = archive.trip_flags(trips, pd.Series(range(1, 5)))
    assert flags.own_arrival.tolist() == [False, True, True, False]
    assert flags.education_arrival.tolist() == [True, False, True, False]


def test_apprentice_role_uses_recipient_attribute_keys():
    attrs = pd.DataFrame({
        "attribute_source_H_ID": [20, 10], "attribute_source_P_ID": [2, 1],
        "source_H_ID": [10, 20], "source_P_ID": [1, 2],
    })
    answers = pd.DataFrame({"H_ID": [10, 20, 20], "P_ID": [1, 1, 2], "P_TAET": [10, 9, 8]})
    assert archive.apprentice_role(attrs, answers).tolist() == [True, False]
    with pytest.raises(ValueError, match="attribute"):
        archive.apprentice_role(attrs, answers.iloc[:-1])


def test_absence_overrides_replacement_and_stale_counts_fail():
    people = pd.DataFrame({"person_id": [10, 11, 12, 13],
                           "commute_day_state": ["home", "home", "at_workplace", None],
                           "day_absence_state": ["present", "absent", "present", "present"]})
    states = people.iloc[:3, :2].assign(donor_id=[77., 88., None])
    stats = {"n_persons_replaced": 1, "n_home_unmatched": 0}
    actual = archive.executed_states(people, states, stats)
    assert actual.donor_id.dropna().tolist() == [77]
    with pytest.raises(ValueError, match="replaced"):
        archive.executed_states(people, states, {**stats, "n_persons_replaced": 2})
    with pytest.raises(ValueError, match="commute"):
        archive.executed_states(people, states.iloc[:2], stats)


def test_survey_baseline_never_guessed_from_filename_or_rate(tmp_path):
    path = tmp_path / "srv2023_work_participation_by_kreis.csv"
    path.write_text("# Unknown basis\nzgb,zgb,8016,0.1417722931\n", encoding="utf-8")
    assert archive.srv_variant(path) == "unknown"
    header = "# Weight: GEWICHT_P_ZENSUS (population expansion to Zensus 2022 counts).\n"
    path.write_text(header, encoding="utf-8")
    assert archive.srv_variant(path) == "plain"
    path.write_text(header + "# All estimates: multiply the base weight by the respondent's school factor (ADR-0253).\n"
                    + "# Factors: factors.csv, SHA256 (LF) " + "a" * 64 + ".\n", encoding="utf-8")
    assert archive.srv_variant(path) == "school_corrected"


def test_mixed_archive_is_rejected_before_unpickling(tmp_path):
    path = tmp_path / "stage.p"
    path.write_bytes(b"not the recorded file")
    with pytest.raises(ValueError, match="checksum"):
        archive._load_stage(tmp_path, "stage", {"stage": {"output_hash": {"pickle": "0" * 64}}})


def test_chain_repair_is_proven_by_synthetic_donor_and_its_diary():
    people = pd.DataFrame({"person_id": [7, 8, 9], "hts_id": [123, 123, 456]})
    trips = pd.DataFrame({"person_id": [7, 7, 9], "source_person_id": [456, 456, 456],
                          "chain_donor_id": [9, 9, None], "is_synthetic_closure": False})
    actual = archive.chain_sources(trips, people)
    assert actual.tolist() == [456, 123, 456]
    with pytest.raises(ValueError, match="chain"):
        archive.chain_sources(trips.assign(chain_donor_id=[8, 8, None]), people)

def test_synthetic_return_does_not_invent_a_second_diary_source():
    people = pd.DataFrame({"person_id": [7, 9], "hts_id": [123, 456]})
    trips = pd.DataFrame({"person_id": [7, 7], "source_person_id": [456, None],
                          "chain_donor_id": [9, 9], "is_synthetic_closure": [False, True]})
    assert archive.chain_sources(trips, people).tolist() == [456, 456]


def test_archive_checks_protect_nested_counts_and_district_gap():
    people = pd.DataFrame({
        "hts_id": range(100), "chain_source_id": range(100), "commute_day_state": None,
        "day_absence_state": "present", "kreis": "03101",
    })
    people.loc[:2, "kreis"] = None
    source = pd.DataFrame({
        "source_person_id": range(100), "H_ID": range(100), "raw_own": False,
        "raw_business": False, "P_STARB1": 1, "starb2": 2,
    })
    source.loc[:18, "raw_own"] = True
    source.loc[19:29, "raw_business"] = True
    source.loc[20:29, "starb2"] = 3
    source.loc[30:39, "P_STARB1"] = 202
    source.loc[30:39, "H_ID"] = 30
    flags = pd.DataFrame({
        "own_arrival": False, "broad_work_arrival": False,
        "work_in_progress": False, "any_travel": people.index != 0,
    })
    checks = archive._compare_source_trips(people, source, flags, flags, flags, source.H_ID)
    assert checks["own_among_usual_discrepancies"] is None
    assert checks["first_divergence"] is None
    assert checks["unknown_work_answer_codes"] is None
    assert checks["resolved_home"] is None

    people.loc[:9, "kreis"] = None
    source["H_ID"] = range(100)
    source.loc[10:19, ["raw_own", "raw_business"]] = [False, True]
    flags["any_travel"] = people.index >= 10
    checks = archive._compare_source_trips(people, source, flags, flags, flags, source.H_ID)
    assert checks["resolved_home"] == 90
    assert checks["own_among_usual_discrepancies"] == 10
    assert checks["first_divergence"] == {"no_built_trip": 10, "built_without_work": 20}
    assert checks["unknown_work_answer_codes"]["202"] == 10
