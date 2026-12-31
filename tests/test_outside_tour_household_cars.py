"""Drivers over the border limited to the cars of their household (eqasim-bs#846).

The modes of tours over the border are fixed for the whole run, so a household with more simultaneous drivers over
the border than cars, or with such a driver who may not drive, has no lawful day in the household coordination.
"""
import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.outside_tour_modes.household_cars import limit_border_drivers


def day(inside=(), **tours):
    """One tour per person, ``(leaves home, is back home)`` in seconds, as ``(trips, tour_ids, outside)``.

    ``None`` as the departure: the day starts away from home (only the leg back). ``None`` as the return: the day
    ends away from home (only the leg there). ``inside`` names the persons whose tour stays in the region.
    """
    rows, index = [], []
    for person, (leaves_s, back_s) in tours.items():
        legs = []
        if leaves_s is not None:
            legs.append(("home", "work", leaves_s, leaves_s + 1800.0))
        if back_s is not None:
            legs.append(("work", "home", back_s - 1800.0, back_s))
        for number, (origin, destination, departure_s, arrival_s) in enumerate(legs):
            rows.append((person, "car", origin, destination, departure_s, arrival_s))
            index.append(f"{person}{number}")
    trips = pd.DataFrame(rows, columns=["person_id", "mode", "preceding_purpose", "following_purpose",
                                        "departure_time", "arrival_time"], index=index)
    return trips, np.zeros(len(trips), dtype=int), ~trips["person_id"].isin(inside).to_numpy()


def household(cars, persons=("a", "b"), may_not_drive=()):
    return pd.DataFrame({"person_id": list(persons), "household_id": 1, "number_of_cars": cars,
                         "may_drive": [person not in may_not_drive for person in persons]})


def of(modes, person):
    return set(modes[modes.index.str.startswith(person)])


def test_with_one_car_the_later_driver_gets_a_lift():
    modes, report = limit_border_drivers(*day(a=(21600, 57600), b=(25200, 61200)), household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car_passenger"}
    assert report == {"border_car_tours": 2, "tours_lifted": 1, "persons_lifted": 1, "households_lifted": 1,
                      "households_without_car": 0, "tours_lifted_not_allowed_to_drive": 0,
                      "persons_lifted_not_allowed_to_drive": 0}


def test_a_tour_inside_the_region_is_left_alone():
    modes, report = limit_border_drivers(*day(inside=("b",), a=(21600, 57600), b=(25200, 61200)), household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car"}
    assert report["border_car_tours"] == 1 and report["tours_lifted"] == 0


def test_a_car_that_is_back_can_leave_again():
    # b leaves in the second a is back: touching times do not overlap
    modes, report = limit_border_drivers(*day(a=(21600, 57600), b=(57600, 72000)), household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car"}
    assert report["tours_lifted"] == 0


def test_every_car_of_the_household_is_given_out():
    modes, report = limit_border_drivers(*day(a=(21600, 57600), b=(25200, 61200), c=(28800, 64800)),
                                         household(cars=2, persons=("a", "b", "c")))
    assert [of(modes, person) for person in "abc"] == [{"car"}, {"car"}, {"car_passenger"}]
    assert report["tours_lifted"] == 1


def test_a_household_without_a_car_drives_none():
    modes, report = limit_border_drivers(*day(a=(21600, 57600)), household(cars=0))
    assert of(modes, "a") == {"car_passenger"}
    assert report["households_without_car"] == 1 and report["households_lifted"] == 1


@pytest.mark.parametrize("a, b", [
    ((18000, None), (72000, 79200)),   # a never returns: the car stays away for the evening
    ((None, 25200), (14400, 57600)),   # a's day starts away from home: the car is gone before b leaves
])
def test_a_day_that_is_cut_by_midnight_keeps_the_car_away(a, b):
    modes, report = limit_border_drivers(*day(a=a, b=b), household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car_passenger"}
    assert report["tours_lifted"] == 1


def test_a_person_who_may_not_drive_gets_a_lift_and_leaves_the_car_to_the_later_driver():
    modes, report = limit_border_drivers(*day(a=(21600, 57600), b=(25200, 61200)),
                                         household(cars=1, may_not_drive=("a",)))
    assert of(modes, "a") == {"car_passenger"} and of(modes, "b") == {"car"}
    assert report["tours_lifted"] == 1 and report["households_without_car"] == 0
    assert report["tours_lifted_not_allowed_to_drive"] == 1 and report["persons_lifted_not_allowed_to_drive"] == 1


@pytest.mark.parametrize("persons, message", [
    (household(cars=1).drop(columns="number_of_cars"), "number_of_cars"),
    (household(cars=1, persons=("a",)), "no row"),
    (household(cars=-1), "number_of_cars"),
    (household(cars=np.nan), "number_of_cars"),
    (household(cars=[1, 2]), "number_of_cars"),
])
def test_invalid_persons_fail(persons, message):
    with pytest.raises(ValueError, match=message):
        limit_border_drivers(*day(a=(21600, 57600), b=(25200, 61200)), persons)
