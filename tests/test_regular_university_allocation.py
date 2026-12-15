"""Resident university stock and modelled in-commuters use independent balances."""
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from braunschweig.data.cordon import plans
from braunschweig.synthesis.regular_locations.education_roles import classify_education_roles
from braunschweig.synthesis.regular_locations.university_allocation import (
    allocate_regular_universities, modelled_student_incommuters,
)


def resident_inputs():
    # A pupil retains a university, a student retains a school, a visitor has no membership.
    persons = pd.DataFrame({"person_id": range(11), "P_TAET": [9, 10, 10, 10, 10, 10, 10, 10, 10, 10, 1],
                            "age": 21, "household_id": range(11)})
    homes = gpd.GeoDataFrame(persons, geometry=gpd.points_from_xy(
        [0, 0, 0, 0, 100000, 0, 0, 100000, 100000, 0, 0], np.zeros(11)), crs=25832)
    day = pd.DataFrame({"person_id": [0, 1, 2, 9, 10], "location_id": ["a", "a", "a", "school", "a"],
                        "routed_level": ["university"] * 3 + ["oberstufe", "university"],
                        "destination_id": ["A", "A", "A", None, "A"]})
    zones = persons[["household_id"]].assign(departement_id=["03101"] * 5 + ["03102"] * 6)
    facilities = gpd.GeoDataFrame({"location_id": ["a", "b"], "destination_id": ["A", "B"],
                                   "scope": ["local", "surrounding"], "capacity": [1, 1]},
                                  geometry=gpd.points_from_xy([0, 100000], [0, 0]), crs=25832)
    od = pd.DataFrame({"home_ars5": ["03101"] * 2 + ["03102"] * 2 + ["03241"],
                       "home_in_region": [True] * 4 + [False], "destination_id": ["A", "B", "A", "B", "A"],
                       "students_persons": [2, 3, 2, 2, 200]})
    return classify_education_roles(persons, day), homes, zones, day, facilities, od


def test_resident_stock_overage_and_outbound_assignment():
    args = resident_inputs()
    people, cells = allocate_regular_universities(*args, random_seed=1234)
    people = people.set_index("person_id")
    assert set(people.index) == set(range(9))
    assert people.destination_id.to_dict() == dict(enumerate("AAABBAABB"))
    assert people.education_regular_location_id.to_dict() == dict(enumerate("aaabbaabb"))
    first = cells[cells.home_ars5.eq("03101")].set_index("destination_id")
    assert first.loc["A", ["target", "retained", "fixed_overage", "achieved"]].tolist() == [2, 3, 1, 3]
    assert first.loc["B", "target_minus_achieved"] == 1
    assert cells.groupby("home_ars5").achieved.sum().to_dict() == {"03101": 5, "03102": 4}
    shuffled = [frame.sample(frac=1, random_state=5) for frame in args]
    repeated, _ = allocate_regular_universities(*shuffled, random_seed=1234)
    pd.testing.assert_frame_equal(people, repeated.set_index("person_id"))


def test_missing_building_preserves_row_demand_and_identifies_site():
    roles, homes, zones, day, facilities, od = resident_inputs()
    people, cells = allocate_regular_universities(roles, homes, zones, day, facilities.iloc[:1], od, 1234)
    missing = people[people.education_regular_location_id.isna()]
    assert len(missing) == 4
    assert set(missing.destination_id) == {"B"}
    assert set(missing.unresolved_reason) == {"no_building"}
    assert cells.unresolved.sum() == 4
    assert cells.achieved.sum() == 5


def test_modelled_students_share_a_building_and_keep_their_own_day_locations():
    ids = np.array([901, 903])
    zeros = np.zeros(2)
    frames = {"persons": pd.DataFrame({"person_id": ids, "orig_ars5": ["03241", "03159"],
                                       "destination_id": "A", "education_building_id": "building"}),
              "activities": plans.build_incommuter_activities(ids, zeros, zeros, zeros, zeros,
                                                               middle_purpose="education"),
              "locations": plans.build_incommuter_locations(ids, zeros, zeros, zeros, zeros,
                                                            ["ic_edu_901", "ic_edu_903"], "EPSG:25832")}
    people = modelled_student_incommuters(frames)
    assert people.groupby(["destination_id", "education_regular_location_id"]).size().to_dict() == {("A", "building"): 2}
    assert people.set_index("person_id").education_day_location_id.to_dict() == {901: "ic_edu_901", 903: "ic_edu_903"}
    assert people.set_index("person_id").home_ars5.to_dict() == {901: "03241", 903: "03159"}
    assert modelled_student_incommuters({"persons": pd.DataFrame()}).empty
    frames["persons"] = pd.concat([frames["persons"]] * 2)
    with pytest.raises(ValueError):
        modelled_student_incommuters(frames)


def test_unsupported_home_kreis_and_empty_stock():
    roles, homes, zones, day, facilities, od = resident_inputs()
    zones.loc[zones.household_id.eq(8), "departement_id"] = "03103"
    people, cells = allocate_regular_universities(roles, homes, zones, day, facilities, od, 1234)
    missing = people.loc[people.person_id.eq(8)].iloc[0]
    assert missing.unresolved_reason == "no_supported_site"
    assert pd.isna(missing.destination_id)
    row = cells.loc[cells.home_ars5.eq("03103")].iloc[0]
    assert row.unresolved == 1 and row.achieved == 0
    empty, balance = allocate_regular_universities(roles.iloc[:0], homes, zones, day, facilities, od, 1234)
    assert empty.empty and balance.achieved.sum() == 0


def test_only_student_has_no_supported_site():
    roles, homes, zones, day, facilities, od = resident_inputs()
    roles = roles.loc[roles.person_id.eq(8)]
    zones.loc[zones.household_id.eq(8), "departement_id"] = "03103"

    people, cells = allocate_regular_universities(roles, homes, zones, day, facilities, od, 1234)

    assert people.person_id.tolist() == [8]
    assert people.unresolved_reason.item() == "no_supported_site"
    assert pd.isna(people.destination_id.item())
    row = cells.loc[cells.home_ars5.eq("03103")]
    assert pd.isna(row.destination_id.item())
    assert row.unresolved.item() == 1
    assert row.achieved.item() == 0
