"""The education register counts residents once, independently of their trips and work roles (#203)."""

import pandas as pd
import pytest

from braunschweig.popsim.trips import OWN_WORKPLACE_COLUMN
from braunschweig.synthesis.regular_locations.education_roles import classify_education_roles
from braunschweig.synthesis.regular_locations.roles import classify_work_roles


def test_retain_day_memberships_and_select_each_missing_member_once():
    persons = pd.DataFrame([
        ("no_kita", 5, 15), ("kita", 5, 16), ("first_school_age", 6, None),
        ("last_school_age", 15, 16), ("past_school_age", 16, 99), ("absent_pupil", 17, 9),
        ("pupil", 12, 9), ("apprentice", 17, 8), ("absent_apprentice", 20, 8),
        ("student", 24, 10), ("visitor", 45, 1), ("student_on_course", 28, 10), ("bbs_apprentice", 21, 8),
    ], columns=["person_id", "age", "P_TAET"])
    persons["employed"] = persons["P_TAET"].isin([1, 8])
    # Deliberately shuffled, including two people at the same actual facility.
    day = pd.DataFrame([
        ("visitor", "adult_42", "adult_education"), ("apprentice", "school_13", "oberstufe"),
        ("student", "uni_02", "university"), ("kita", "kita_07", "kindergarten"),
        ("pupil", "school_08", "sekundar_1"), ("student_on_course", "adult_42", "adult_education"),
        ("no_kita", "kita_07", "kindergarten"), ("bbs_apprentice", "bbs_05", "bbs_adult"),
    ], columns=["person_id", "location_id", "routed_level"])
    register = classify_education_roles(persons, day).set_index("person_id", verify_integrity=True)

    assert register.index.tolist() == persons["person_id"].tolist()
    assert register["education_role"].tolist() == [
        "none", "kindergarten", "pupil", "pupil", "none", "pupil",
        "pupil", "apprentice", "apprentice", "student", "none", "student", "apprentice",
    ]
    assert set(register.index[register["education_role_source"] == "school_age"]) == {
        "first_school_age", "last_school_age",
    }
    assert set(register.index[register["education_supplement_eligible"]]) == {
        "first_school_age", "last_school_age", "absent_pupil", "absent_apprentice", "student_on_course",
    }
    retained = register.dropna(subset=["education_regular_location_id"])
    assert set(retained[["education_regular_location_id", "education_regular_level"]].itertuples(name=None)) == {
        ("apprentice", "school_13", "oberstufe"), ("student", "uni_02", "university"),
        ("kita", "kita_07", "kindergarten"), ("pupil", "school_08", "sekundar_1"),
        ("bbs_apprentice", "bbs_05", "bbs_adult"),
    }
    pd.testing.assert_series_equal(register["education_day_location_id"].dropna().sort_index(),
                                   day.set_index("person_id")["location_id"].sort_index(),
                                   check_names=False, check_dtype=False)
    assert set(register.index[register["education_day_level_conflict"]]) == {
        "apprentice", "student_on_course", "no_kita",
    }
    assert register.at["visitor", "education_day_level"] == "adult_education"

    work_day = pd.DataFrame([("apprentice", "work_03")], columns=["person_id", "location_id"])
    trips = pd.DataFrame([("apprentice", "home", "work", True)],
                         columns=["person_id", "preceding_purpose", "following_purpose", OWN_WORKPLACE_COLUMN])
    work = classify_work_roles(persons, trips, work_day).set_index("person_id")
    assert work.at["apprentice", "work_fixed"] and work.at["apprentice", "work_day_location_id"] == "work_03"


@pytest.mark.parametrize("duplicate_frame", ["residents", "day"])
def test_duplicate_person_cannot_inflate_retained_or_supplement_counts(duplicate_frame):
    persons = pd.DataFrame({"person_id": [21, 22], "age": [8, 8], "P_TAET": [9, 9]})
    day = pd.DataFrame({"person_id": [21], "location_id": ["school_8"], "routed_level": ["grundschule"]})
    if duplicate_frame == "residents":
        persons = pd.concat([persons, persons.iloc[[1]]])
    else:
        day = pd.concat([day, day])
    with pytest.raises(ValueError, match="person_id"):
        classify_education_roles(persons, day)
