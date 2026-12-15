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
