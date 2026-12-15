"""Checks on the boundary between cached plans, survey diaries and the offline audit."""
import pandas as pd
import pytest

from braunschweig.analysis.synthesis import home_office_archive as archive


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
