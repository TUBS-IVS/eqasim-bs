"""Synthetic, in-memory evidence for the reporting-day audit."""

import pandas as pd
import pytest

from braunschweig.analysis.synthesis import home_office_audit as audit


def _diary(household, worked=1, derived=1, mentions="A", core=2):
    return {
        "H_ID": household, "P_ID": 1, "P_STARB1": worked, "starb2": derived,
        "kernwo": core, "ST_WOTAG": 3 if core == 2 else 1, "M_HOFF": 1,
        **{f"P_STARB2_{letter}": int(letter in mentions) if mentions is not None else 110
           for letter in "ABCDEF"},
    }


@pytest.fixture
def archive():
    people = pd.DataFrame({
        "person_id": [10, 11, 12, 13, 14, 15],
        "hts_id": [7, 7, 8, 8, 7, 8],
        "age": [20, 45, 39, 43, 61, None],
        "bildung1": [2, 3, 4, 5, 1, None],
        "kreis": "03101",
        "commute_day_state": [None, "", "home", "at_workplace", "absent", "absent"],
        "day_absence_state": ["present", "absent_household", "present", "present",
                              "present", "absent_individual"],
    })
    states = people.loc[2:, ["person_id", "commute_day_state"]].assign(
        donor_id=pd.array([99, None, None, None], dtype="Int64"))
    absence = people[["person_id", "day_absence_state"]].iloc[::-1]
    original = pd.DataFrame([_diary(70), _diary(80, derived=2, mentions="B")])
    original["source_person_id"] = [7, 8]
    replacements = pd.DataFrame([dict(_diary(90, core=1), HP_ID=99, age=40, bildung1=2)])
    return people, states, absence, original, replacements


def test_missing_commute_field_is_not_a_lost_person(archive):
    rows = audit.resolve_sources(*archive).set_index("person_id")
    assert rows.index.is_unique and len(rows) == len(archive[0])
    assert rows.loc[10, "origin"] == "original"
    assert rows.loc[11, "origin"] == "general_absence"
    assert rows.loc[14, "origin"] == "commute_absence"
    assert rows.loc[15, "origin"] == "general_absence"
    assert rows.loc[[11, 14, 15], "effective_P_STARB1"].isna().all()
    assert rows.loc[[10, 11, 14], "original_H_ID"].tolist() == [70, 70, 70]
    assert rows.loc[15, "age_band"] == "outside"
    assert rows.loc[15, "school_class"] == "other"


def test_actual_replacement_wins_once(archive):
    rows = audit.resolve_sources(*archive).set_index("person_id")
    assert rows.loc[[12, 13], "origin"].tolist() == ["replacement", "original"]
    assert rows.loc[[12, 13], "original_H_ID"].tolist() == [80, 80]
    assert rows.loc[[12, 13], "effective_H_ID"].tolist() == [90, 80]
    assert rows.loc[12, "original_P_STARB2_A"] == 0
    assert rows.loc[12, "effective_P_STARB2_A"] == 1
    assert rows.loc[12, "effective_kernwo"] == 1


@pytest.mark.parametrize("table", [3, 4])
def test_ambiguous_source_fails(archive, table):
    frames = list(archive)
    frames[table] = pd.concat([frames[table], frames[table].iloc[:1]])
    with pytest.raises(ValueError, match="donor"):
        audit.resolve_sources(*frames)


def test_missing_donor_is_not_a_survey_skip(archive):
    people, states, absence, original, replacements = archive
    with pytest.raises(ValueError, match="donor"):
        audit.resolve_sources(people, states, absence, original.iloc[:1], replacements)
    with pytest.raises(ValueError, match="donor"):
        audit.resolve_sources(people, states, absence, original, replacements.iloc[:0])
    with pytest.raises(ValueError, match="donor"):
        audit.resolve_sources(people, states.assign(donor_id=None), absence, original, replacements)


def test_replacement_cannot_change_education(archive):
    rows = audit.resolve_sources(*archive).set_index("person_id")
    assert rows.loc[12, "school_class"] == "with"
    assert rows.loc[12, "age_band"] == "30_39"
    assert rows.loc[[10, 11, 13, 14], "school_class"].tolist() == [
        "without", "without", "other", "other"]


def test_missing_absence_or_different_commute_field_fails(archive):
    people, states, absence, original, replacements = archive
    with pytest.raises(ValueError, match="absence"):
        audit.resolve_sources(people, states, absence.iloc[:-1], original, replacements)
    with pytest.raises(ValueError, match="commute"):
        audit.resolve_sources(people, states.drop(index=3), absence, original, replacements)


def _visits(people):
    return pd.DataFrame({
        "person_id": people["person_id"], "own_arrival": False, "business_trip": False,
        "work_in_progress": False, "broad_work_arrival": False,
    })


def _retained(diaries):
    original = pd.DataFrame(diaries).rename_axis("source_person_id").reset_index()
    people = pd.DataFrame({
        "person_id": original["source_person_id"], "hts_id": original["source_person_id"],
        "age": 35, "bildung1": 4, "kreis": "03101",
        "commute_day_state": pd.NA, "day_absence_state": "present",
    })
    states = pd.DataFrame(columns=["person_id", "commute_day_state", "donor_id"])
    replacements = original.iloc[:0].rename(columns={"source_person_id": "HP_ID"})
    return audit.resolve_sources(people, states, people[["person_id", "day_absence_state"]],
                                 original, replacements)


def test_daily_truth_table():
    # No journey to work also covers days with private trips only.
    cases = {
        # diary, real work evidence, class, full home possible, conflict
        "home_shopping": (_diary(1), None, "full_home", True, False),
        "mixed_visit": (_diary(2, 1, 2, "AB"), "own_arrival", "own_trip", False, False),
        "business_only": (_diary(3, 1, 99, None), "business_trip", "neither", False, False),
        "morning_return": (_diary(4, 1, 2, "B"), "work_in_progress", "neither", False, False),
        "unknown": (_diary(5, 202, 202, None), None, "unknown", True, False),
        "no_location": (_diary(6, 1, 99, None), None, "unknown", True, False),
        "other": (_diary(7, 1, 3, "C"), None, "neither", False, False),
        "off": (_diary(8, 2, 409, None), None, "neither", False, False),
        "contradiction": (_diary(9), "own_arrival", "own_trip", False, True),
        "night": (_diary(10), "work_in_progress", "neither", False, True),
        "mixed": (_diary(11, 1, 96, "AE"), None, "neither", False, False),
        "legacy_only": (_diary(12), "broad_work_arrival", "full_home", True, False),
        "no_work_visit": (_diary(13, 2, 409, None), "own_arrival", "own_trip", False, True),
        "partial": (dict(_diary(14), P_STARB2_E=pd.NA), None, "unknown", True, False),
        "skip_visit": (_diary(15, 9, 410, None), "own_arrival", "own_trip", False, False),
        "no_answer": (_diary(16, 1, 99, "F"), None, "unknown", True, False),
        "home_and_nonresponse": (_diary(17, 1, 99, "AF"), None, "unknown", True, False),
    }
    sources = _retained([case[0] for case in cases.values()])
    visits = _visits(sources)
    for i, (_, evidence, *_) in enumerate(cases.values()):
        if evidence:
            visits.loc[i, evidence] = True
    days = audit.classify_days(sources, visits.iloc[::-1]).set_index("person_id")
    for i, (name, (_, _, outcome, possible, conflict)) in enumerate(cases.items()):
        assert days.loc[i, "srv_class"] == outcome, name
        assert days.loc[i, "full_home_possible"] == possible, name
        assert days.loc[i, "conflict"] == conflict, name
    assert days.index[days["own_arrival"]].tolist() == [1, 8, 12, 14]
    assert days.index[days["mid_mixed"]].tolist() == [1, 10]
    assert days.loc[[1, 8, 10, 16], "mid_any_home"].all()
    assert not days.loc[15, "mid_location_known"]
    assert not days.loc[[15, 16], "mid_other"].any()


def test_survey_denominators_are_distinct():
    sources = _retained([_diary(1), _diary(2, 1, 2, "AB"), _diary(3, 1, 99, None),
                         _diary(4, 2, 409, None), _diary(5, 206, 206, None)]).convert_dtypes()
    days = audit.classify_days(sources, _visits(sources).convert_dtypes())
    assert days["srv_in_scope"].sum() == 5
    assert days["mid_worked"].count() == 4
    assert days["mid_worked"].sum() == 3
    assert days["mid_location_known"].sum() == 2
    assert days["mid_any_home"].sum() == 2
    assert days["mid_usual"].sum() == 1
    assert days["srv_class"].value_counts().to_dict() == {"full_home": 1, "unknown": 2, "neither": 2}
    assert days["full_home_possible"].sum() == 3


def test_external_or_uncovered_people_do_not_become_regional_controls():
    districts = ["03101", "03102", "03151", "03153", "03154", "03157", "03158",
                 "03103", "03241", None, "03101"]
    sources = _retained([_diary(i) for i in range(len(districts))])
    sources["kreis"] = districts
    sources.loc[10, "original_kernwo"] = 1
    days = audit.classify_days(sources, _visits(sources))
    assert days["srv_in_scope"].tolist() == [True] * 7 + [False] * 4


def test_denominators_reconcile_across_education_and_age(archive):
    people, states, absence, original, replacements = archive
    people = people.assign(age=[19, 20, 29, 30, 69, 70], bildung1=[2, 2, 4, None, 3, 4])
    sources = audit.resolve_sources(people, states, absence, original, replacements)
    days = audit.classify_days(sources, _visits(people))
    assert days["age_band"].tolist() == ["outside", "20_29", "20_29", "30_39", "60_69", "outside"]
    assert days.loc[days["age_band"] != "outside", "school_class"].tolist() == [
        "without", "with", "other", "without"]
    assert days["srv_in_scope"].sum() == 6
    assert days["srv_class"].tolist() == ["full_home", "neither", "full_home",
                                         "neither", "neither", "neither"]
    assert days["mid_worked"].isna().tolist() == [False, True, False, False, True, True]


def test_immobile_replacement_needs_its_own_work_evidence(archive):
    people, states, absence, original, replacements = archive
    replacements = replacements.assign(**_diary(90, 202, 202, None))
    sources = audit.resolve_sources(people, states, absence, original, replacements)
    days = audit.classify_days(sources, _visits(people)).set_index("person_id")
    assert days.loc[12, "srv_class"] == "unknown"
    assert days.loc[12, "full_home_possible"]
    assert not days.loc[12, "mid_any_home"]


def test_missing_visits_are_not_zero_trips(archive):
    sources = audit.resolve_sources(*archive)
    visits = _visits(sources)
    with pytest.raises(ValueError, match="visits"):
        audit.classify_days(sources, visits.iloc[1:])
    with pytest.raises(ValueError, match="own_arrival"):
        audit.classify_days(sources, visits.assign(own_arrival="False"))


def test_text_codes_do_not_silently_discard_survey_evidence():
    sources = _retained([_diary(1), _diary(2, 1, 2, "AB")])
    code_columns = ["original_kernwo", "effective_P_STARB1", "effective_starb2",
                    "effective_P_STARB2_A", "effective_P_STARB2_B"]
    sources[code_columns] = sources[code_columns].astype("string")
    days = audit.classify_days(sources, _visits(sources))
    assert days["srv_in_scope"].all()
    assert days["srv_class"].tolist() == ["full_home", "neither"]
    assert days["mid_mixed"].tolist() == [False, True]


def test_upper_bound_excludes_explicit_negative_home_response():
    sources = _retained([dict(_diary(1, 1, 99, None), P_STARB2_A=0), _diary(2, 1, 99, None)])
    days = audit.classify_days(sources, _visits(sources))
    assert days["full_home_possible"].tolist() == [False, True]
    assert days["srv_class"].tolist() == ["neither", "unknown"]


def test_only_effective_raw_work_legs_dispute_a_home_day(archive):
    people, states, absence, original, replacements = archive
    people = people.assign(chain_source_id=[7, 7, 7, 7, 7, 8])
    people.loc[people.person_id.eq(12), "hts_id"] = 7
    original = original.assign(raw_own=[True, False], raw_business=False)
    replacements = replacements.assign(raw_own=False, raw_business=False)
    sources = audit.resolve_sources(people, states, absence, original, replacements)
    days = audit.classify_days(sources, _visits(people)).set_index("person_id")
    assert days.loc[[10, 13], "origin"].tolist() == ["original", "chain_repair"]
    assert days.index[days.conflict].tolist() == [10, 13]
    assert days.loc[[10, 13], "srv_class"].eq("unknown").all()
    assert days.loc[[10, 13], "full_home_possible"].all()
    assert not days.own_arrival.any()
    assert pd.isna(days.loc[11, "effective_raw_own"])
    assert days.loc[12, "srv_class"] == "full_home"

    replacements["raw_business"] = True
    sources = audit.resolve_sources(people, states, absence, original, replacements)
    days = audit.classify_days(sources, _visits(people)).set_index("person_id")
    assert days.loc[12, "conflict"] and days.loc[12, "full_home_possible"]
    assert days.loc[12, "srv_class"] == "unknown"
    assert not days.loc[12, "business_trip"]


def test_missing_raw_field_is_unavailable_without_erasing_other_evidence():
    sources = _retained([dict(_diary(1), raw_business=True), dict(_diary(2), raw_business=False)])
    days = audit.classify_days(sources, _visits(sources))
    assert days.conflict.tolist() == [True, False]
    assert days.effective_raw_own.isna().all()
    assert days.original_raw_own.isna().all()


def test_chain_repair_changes_only_the_executed_diary(archive):
    people, states, absence, original, replacements = archive
    people = people.copy()
    people["chain_source_id"] = people.hts_id
    people.loc[people.person_id.isin([10, 11, 12]), "chain_source_id"] = people.loc[
        people.person_id.eq(12), "hts_id"].iloc[0]
    rows = audit.resolve_sources(people, states, absence, original, replacements).set_index("person_id")
    assert rows.loc[10, "original_H_ID"] == 70
    assert rows.loc[10, "effective_H_ID"] == 80
    assert rows.loc[10, "origin"] == "chain_repair"
    assert pd.isna(rows.loc[11, "effective_H_ID"])
    assert rows.loc[12, "effective_H_ID"] == 90
