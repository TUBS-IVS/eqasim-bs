"""The persons behind the cars (#929): the distance of a person's day and the owner of a household's private car."""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.synthesis.vehicles import car_matching as cm
from braunschweig.synthesis.vehicles.day_distance import person_days

#: Home, a place 10 km away, home: 20 km between the places, 26.0 km with the factor 1.3.
OUT_AND_BACK = [(0, 0), (10_000, 0), (0, 0)]


def _locations(places_of):
    """``places_of``: person -> one point (x, y) in metres per activity, ``None`` for a missing geometry."""
    rows = [(person, index, None if place is None else Point(*place))
            for person, places in places_of.items() for index, place in enumerate(places)]
    return gpd.GeoDataFrame(pd.DataFrame(rows, columns=["person_id", "activity_index", "geometry"]),
                            geometry="geometry", crs="EPSG:25832")


def _reported(*rows):
    """``rows``: person, purpose, metres. The purpose ``work`` leads to the own workplace, ``business`` does not; the trip table
    calls both ``work`` and tells them apart by its marker."""
    trips = pd.DataFrame(rows, columns=["person_id", "following_purpose", "euclidean_distance"])
    return trips.assign(to_own_workplace=trips.following_purpose.eq("work"),
                        following_purpose=trips.following_purpose.replace("business", "work"))


def _final(*rows):
    return pd.DataFrame(rows, columns=["person_id", "portal_leg"])


def test_the_distance_of_the_day_and_the_work_of_the_reported_day():
    locations = _locations({1: OUT_AND_BACK, 2: OUT_AND_BACK, 3: [(0, 0)], 4: OUT_AND_BACK})
    # Person 2 works over the border: the places end at the gate, the final day calls the destination "outside".
    final = _final((1, False), (1, False), (2, True), (2, True), (4, False), (4, False))
    reported = _reported((1, "work", 90_000.0), (1, "home", 90_000.0), (2, "work", 50_000.0), (2, "home", 50_000.0),
                         (4, "leisure", 10_000.0), (4, "home", 10_000.0))

    # The order of the rows carries no meaning; activity_index does.
    days = person_days(locations.iloc[::-1], final, reported, detour_factor=1.3)

    assert days.index.name == "person_id"
    assert days.day_km.to_dict() == pytest.approx({1: 26.0, 2: 130.0, 3: 0.0, 4: 26.0})
    assert days.works.to_dict() == {1: True, 2: True, 3: False, 4: False}
    report = days.attrs["report"]
    assert report["persons"] == 4 and report["persons_without_trip"] == 1
    assert report["persons_over_the_border"] == 1 and report["persons_without_distance"] == 0
    json.dumps(report)


def test_only_the_own_workplace_makes_a_working_day():
    # 1 makes one business trip, 2 has an own workplace over the border, which the gates replaced, 3 makes both kinds of trips.
    locations = _locations({1: OUT_AND_BACK, 2: OUT_AND_BACK, 3: OUT_AND_BACK})
    final = _final((1, False), (1, False), (2, True), (2, True), (3, False), (3, False))
    reported = _reported((1, "business", 10_000.0), (1, "home", 10_000.0), (2, "work", 60_000.0), (2, "home", 60_000.0),
                         (3, "work", 5_000.0), (3, "business", 5_000.0), (3, "home", 10_000.0))

    days = person_days(locations, final, reported, detour_factor=1.3)

    assert cm.day_codes(days.day_km.to_numpy(), days.works.to_numpy()).tolist() == ["home_50", "work_more", "work_50"]
    assert days.attrs["report"]["persons_at_work_but_not_at_the_own_workplace"] == 1
    with pytest.raises(ValueError, match="to_own_workplace"):
        person_days(locations, final, reported.drop(columns="to_own_workplace"), detour_factor=1.3)


def test_missing_places_and_distances_are_counted_and_never_read_as_zero():
    # 1 has trips and no place, 2 a missing place, 3 a missing place and a missing length, 4 crosses the border with
    # one length missing, 5 stays at home.
    locations = _locations({2: [(0, 0), None, (0, 0)], 3: [(0, 0), None, (0, 0)], 4: OUT_AND_BACK, 5: [None]})
    final = _final((1, False), (2, False), (3, False), (4, True))
    reported = _reported((1, "work", 10_000.0), (1, "home", 10_000.0), (2, "shop", 5_000.0), (2, "home", 5_000.0),
                         (3, "shop", 5_000.0), (3, "home", np.nan), (4, "work", 60_000.0), (4, "home", np.nan))

    days = person_days(locations, final, reported, detour_factor=1.3)

    assert days.day_km.to_dict() == pytest.approx({1: 26.0, 2: 13.0, 3: np.nan, 4: 78.0, 5: 0.0}, nan_ok=True)
    report = days.attrs["report"]
    assert {key: report[key] for key in (
        "persons_without_location", "persons_with_missing_geometry", "persons_from_reported_distances",
        "persons_without_distance", "persons_over_the_border_with_missing_reported_distance")} == {
        "persons_without_location": 1, "persons_with_missing_geometry": 3, "persons_from_reported_distances": 2,
        "persons_without_distance": 1, "persons_over_the_border_with_missing_reported_distance": 1}
    assert report["portal_leg_column_present"]


def test_without_the_portal_rewrite_nobody_crosses_the_border():
    days = person_days(_locations({1: OUT_AND_BACK}), pd.DataFrame({"person_id": [1, 1]}),
                       _reported((1, "work", 90_000.0), (1, "home", 90_000.0)), detour_factor=1.3)
    assert days.day_km.to_dict() == pytest.approx({1: 26.0})
    assert not days.attrs["report"]["portal_leg_column_present"]
    assert days.attrs["report"]["persons_over_the_border"] == 0


def _cars(*rows):
    """``rows``: household, slot, holder, segment, today's owner."""
    return pd.DataFrame(rows, columns=["household_id", "car_slot", "holder_type", "segment", "owner_id"])


def _persons(*rows):
    """``rows``: household, person, age, licence."""
    return pd.DataFrame(rows, columns=["household_id", "person_id", "age", "has_license"])


def _owners(cars, persons, day_km):
    result, report = cm.private_owners_by_day(cars, persons, pd.Series(day_km, dtype=float))
    assert result.index.equals(cars.index)
    return result.owner_id.tolist(), result.is_main.tolist(), report


@pytest.mark.parametrize("day_km, owner", [({70: 5.0, 45: 60.0}, 45), ({70: 30.0, 45: 30.0}, 70)])
def test_the_private_car_goes_to_the_longest_day_and_to_the_oldest_at_equal_days(day_km, owner):
    # The persons are named by their age; a child and an adult without a licence never own.
    persons = _persons((1, 45, 45, True), (1, 70, 70, True), (1, 16, 16, True), (1, 50, 50, False))
    owners, is_main, report = _owners(_cars((1, 0, "private", "suv", 70)), persons, day_km | {16: 99.0, 50: 99.0})
    assert owners == [owner] and is_main == [True]
    assert report == {"changed_owners": int(owner != 70), "households_without_licensed_adult": 0, "adults_without_day": 0}


def test_cars_go_round_the_adults_by_their_day():
    persons = _persons((1, 11, 50, True), (1, 12, 40, True),  # company car and private car
                       (2, 21, 40, True),  # motorhome and small car, one adult
                       (3, 31, 60, True), (3, 32, 30, True),  # motorhome and small car, two adults
                       (4, 41, 50, True),  # a motorhome alone
                       (5, 51, 50, True), (5, 52, 40, True),  # both have a company car
                       (6, 61, 50, True), (6, 62, 40, True))  # three private cars
    cars = _cars((1, 0, "company", "suv", 11), (1, 1, "private", "suv", 11),
                 (2, 0, "private", "wohnmobile", 21), (2, 1, "other", "minis", 21),
                 (3, 0, "private", "wohnmobile", 31), (3, 1, "private", "minis", 32),
                 (4, 0, "private", "wohnmobile", 41),
                 (5, 0, "private", "suv", 51), (5, 1, "company", "suv", 51), (5, 2, "company", "minis", 52),
                 (5, 3, "private", "suv", 52), (5, 4, "company", "suv", 52),
                 (6, 0, "private", "suv", 61), (6, 1, "private", "suv", 62), (6, 2, "private", "suv", 61))
    day_km = {11: 80.0, 12: 1.0, 21: 3.0, 31: 5.0, 32: 40.0, 41: 0.0, 51: 2.0, 52: 9.0, 61: 4.0, 62: 8.0}

    owners, is_main, report = _owners(cars, persons, day_km)

    assert owners == [11, 12,
                      21, 21,
                      31, 32,
                      41,
                      52, 51, 52, 51, 52,
                      62, 61, 62]
    assert is_main == [True, True,
                       False, True,
                       True, True,
                       True,
                       False, True, True, False, False,
                       True, True, False]
    assert report["households_without_licensed_adult"] == 0

    # The order of the rows of both frames carries no meaning, and the index of the cars is kept.
    shuffled = cars.sample(frac=1.0, random_state=3)
    result, _ = cm.private_owners_by_day(shuffled, persons.sample(frac=1.0, random_state=4), pd.Series(day_km))
    pd.testing.assert_frame_equal(result.loc[cars.index],
                                  pd.DataFrame({"owner_id": owners, "is_main": is_main}, index=cars.index))


def test_a_household_without_licensed_adult_keeps_its_owners_and_a_missing_day_is_counted():
    persons = _persons((1, 11, 50, False), (1, 12, 17, True), (2, 21, 70, True), (2, 22, 45, True))
    cars = _cars((1, 0, "private", "suv", 11), (1, 1, "private", "minis", 11), (2, 0, "private", "suv", 21))

    owners, is_main, report = _owners(cars, persons, {22: 1.0})

    assert owners == [11, 11, 22] and is_main == [True, False, True]
    assert report == {"changed_owners": 1, "households_without_licensed_adult": 1, "adults_without_day": 1}
