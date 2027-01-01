"""Drivers on tours with fixed modes limited to the cars of their household (eqasim-bs#846).

The modes of tours over the border and of very long tours are fixed for the whole run, so a household with more
simultaneous drivers on them than cars, with such a driver who may not drive, or with a drive that starts where the car
is not, has no lawful day in the household coordination.
"""
import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.outside_tour_modes.household_cars import limit_fixed_drivers


def day(inside=(), **tours):
    """One tour per person, ``(leaves home, is back home)`` in seconds, as the keywords of ``limit_fixed_drivers``.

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
    outside = ~trips["person_id"].isin(inside).to_numpy()
    to_work = trips["following_purpose"].eq("work").to_numpy()
    return dict(trips=trips, tour_ids=np.zeros(len(trips), dtype=int), outside=outside,
                endpoints=pd.DataFrame({"ox": 50.0 * ~to_work, "oy": 0.0, "dx": 50.0 * to_work, "dy": 0.0}, index=index),
                origin_outside=outside & ~to_work, dest_outside=outside & to_work, rail_gate_leg=np.zeros(len(trips), dtype=bool),
                near_border=np.zeros(len(trips), dtype=bool), max_tour_length=11)


def household(cars, persons=("a", "b"), may_not_drive=()):
    return pd.DataFrame({"person_id": list(persons), "household_id": 1, "number_of_cars": cars,
                         "may_drive": [person not in may_not_drive for person in persons]})


def of(modes, person):
    return set(modes[modes.index.str.startswith(person)])


def test_with_one_car_the_later_driver_gets_a_lift():
    modes, report = limit_fixed_drivers(**day(a=(21600, 57600), b=(25200, 61200)), persons=household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car_passenger"}
    assert report == {"fixed_car_tours": 2, "long_car_tours": 0, "near_border_car_tours": 0, "tours_lifted": 1, "persons_lifted": 1, "households_lifted": 1,
                      "households_without_car": 0, "tours_lifted_not_allowed_to_drive": 0,
                      "persons_lifted_not_allowed_to_drive": 0, "tours_lifted_car_at_rail_gate": 0,
                      "tours_driven_throughout": 0, "legs_driven_throughout": 0}


def test_a_tour_inside_the_region_is_left_alone():
    modes, report = limit_fixed_drivers(**day(inside=("b",), a=(21600, 57600), b=(25200, 61200)),
                                         persons=household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car"}
    assert report["fixed_car_tours"] == 1 and report["tours_lifted"] == 0


def test_a_car_that_is_back_can_leave_again():
    # b leaves in the second a is back: touching times do not overlap
    modes, report = limit_fixed_drivers(**day(a=(21600, 57600), b=(57600, 72000)), persons=household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car"}
    assert report["tours_lifted"] == 0


def test_every_car_of_the_household_is_given_out():
    modes, report = limit_fixed_drivers(**day(a=(21600, 57600), b=(25200, 61200), c=(28800, 64800)),
                                         persons=household(cars=2, persons=("a", "b", "c")))
    assert [of(modes, person) for person in "abc"] == [{"car"}, {"car"}, {"car_passenger"}]
    assert report["tours_lifted"] == 1


def test_a_household_without_a_car_drives_none():
    modes, report = limit_fixed_drivers(**day(a=(21600, 57600)), persons=household(cars=0))
    assert of(modes, "a") == {"car_passenger"}
    assert report["households_without_car"] == 1 and report["households_lifted"] == 1


@pytest.mark.parametrize("a, b", [
    ((18000, None), (72000, 79200)),   # a never returns: the car stays away for the evening
    ((None, 25200), (14400, 57600)),   # a's day starts away from home: the car is gone before b leaves
])
def test_a_day_that_is_cut_by_midnight_keeps_the_car_away(a, b):
    modes, report = limit_fixed_drivers(**day(a=a, b=b), persons=household(cars=1))
    assert of(modes, "a") == {"car"} and of(modes, "b") == {"car_passenger"}
    assert report["tours_lifted"] == 1


def test_a_person_who_may_not_drive_gets_a_lift_and_leaves_the_car_to_the_later_driver():
    modes, report = limit_fixed_drivers(**day(a=(21600, 57600), b=(25200, 61200)),
                                         persons=household(cars=1, may_not_drive=("a",)))
    assert of(modes, "a") == {"car_passenger"} and of(modes, "b") == {"car"}
    assert report["tours_lifted"] == 1 and report["households_without_car"] == 0
    assert report["tours_lifted_not_allowed_to_drive"] == 1 and report["persons_lifted_not_allowed_to_drive"] == 1


#: Places of a day; ``city`` and ``town`` lie beyond the border, ``gate`` is a stay at the border inside the area.
PLACES = {"home": 0.0, "shop": 1.0, "cafe": 2.0, "work": 3.0, "gate": 9.0, "city": 50.0, "town": 60.0}
PURPOSES = {"home": "home", "gate": "outside"}


def tour(text, person="a", start_s=21600.0, inside=False, near=False, rail_gate_modes=("pt",)):
    """One tour of a person as the keywords of ``limit_fixed_drivers``, from places and modes in turn. A trip at ``gate``
    with one of ``rail_gate_modes`` is one at a rail gate."""
    words = text.split()
    places, modes = words[::2], words[1::2]
    legs = pd.DataFrame({"person_id": person, "mode": modes, "origin": places[:-1], "destination": places[1:]})
    legs.index = [f"{person}{number}" for number in range(len(legs))]
    for name, column in (("preceding_purpose", "origin"), ("following_purpose", "destination")):
        legs[name] = legs[column].map(PURPOSES).fillna("leisure")
    legs["departure_time"] = start_s + 3600.0 * np.arange(len(legs))
    legs["arrival_time"] = legs["departure_time"] + 600.0
    return dict(trips=legs, tour_ids=np.zeros(len(legs), dtype=int), outside=np.full(len(legs), not (inside or near)),
                near_border=np.full(len(legs), near),
                endpoints=pd.DataFrame({"ox": legs["origin"].map(PLACES), "oy": 0.0,
                                        "dx": legs["destination"].map(PLACES), "dy": 0.0}),
                origin_outside=legs["origin"].isin(["city", "town"]).to_numpy(),
                dest_outside=legs["destination"].isin(["city", "town"]).to_numpy(),
                rail_gate_leg=((legs["origin"].eq("gate") | legs["destination"].eq("gate"))
                               & legs["mode"].isin(rail_gate_modes)).to_numpy(),
                max_tour_length=11)


def together(*tours):
    merged = {name: (pd.concat if isinstance(tours[0][name], pd.DataFrame) else np.concatenate)([t[name] for t in tours])
              for name in tours[0] if name != "max_tour_length"}
    return dict(merged, max_tour_length=11)


@pytest.mark.parametrize("planned, modes", [
    # The driver walks, rides or is driven on, and the next drive starts where the car is not.
    ("home car shop walk cafe car city car home", "car car car car"),
    ("home bicycle shop car city car home", "car car car"),
    ("home car city car shop walk cafe car home", "car car car car"),
    ("home pt city car home", "car car"),
    # The car would stay behind when the driver is back home.
    ("home car city car cafe car_passenger home", "car car car"),
    # Two different gates of the area's border.
    ("home car gate walk shop car home", "car car car"),
    # A walk that ends where it started needs no car.
    ("home walk shop walk shop car city car home", "car walk car car"),
])
def test_the_car_goes_along_when_it_is_needed_elsewhere(planned, modes):
    result, report = limit_fixed_drivers(**tour(planned), persons=household(cars=1))
    assert result.tolist() == modes.split()
    changed = sum(old != new for old, new in zip(planned.split()[1::2], modes.split()))
    assert (report["tours_driven_throughout"], report["legs_driven_throughout"]) == (1, changed)
    assert report["tours_lifted"] == 0


@pytest.mark.parametrize("planned", [
    "home car shop walk cafe walk shop car city car home",  # back at the car before the next drive
    "home car shop pt city pt shop car home",               # park and ride
    "home car city walk town car home",                     # nothing beyond the border is simulated
    "home pt city car town pt home",                        # a car that is only used there
    "home car shop walk cafe",                              # the day ends away from home, and so does the car
    "shop walk cafe car city car home",                     # it starts away from home: the car is where it is needed
    "city car home",
])
def test_a_day_whose_car_is_where_it_is_needed_keeps_its_modes(planned):
    result, report = limit_fixed_drivers(**tour(planned), persons=household(cars=1))
    assert result.tolist() == planned.split()[1::2]
    assert report["tours_driven_throughout"] == report["legs_driven_throughout"] == report["tours_lifted"] == 0


def test_a_tour_inside_the_area_counts_when_it_is_too_long_for_the_mode_choice():
    # 12 trips: driven to work, then by car all day and home. The mode choice re-chooses tours of up to 11 trips.
    planned = "home car_passenger work" + " car shop car work" * 5 + " car home"
    other = tour("home car city car home", person="b", start_s=25200.0)
    result, report = limit_fixed_drivers(**together(tour(planned, inside=True), other), persons=household(cars=1))
    assert result.tolist() == ["car"] * 12 + ["car_passenger"] * 2
    assert (report["fixed_car_tours"], report["long_car_tours"], report["legs_driven_throughout"]) == (2, 1, 1)
    shorter = together(tour(planned, inside=True), other) | {"max_tour_length": 12}
    result, report = limit_fixed_drivers(**shorter, persons=household(cars=1))
    assert result.tolist() == planned.split()[1::2] + ["car"] * 2
    assert (report["fixed_car_tours"], report["long_car_tours"]) == (1, 0)


def test_a_tour_near_the_border_may_be_cut_by_its_route_so_its_day_must_work_too():
    walks_on = tour("home car shop walk cafe car home", near=True)
    over = tour("home car city car home", person="b", start_s=25200.0)
    result, report = limit_fixed_drivers(**together(walks_on, over), persons=household(cars=1))
    # Its modes are chosen again unless its route leaves the area, so it takes no car from the tour over the border.
    assert result.tolist() == ["car"] * 5
    assert (report["fixed_car_tours"], report["near_border_car_tours"], report["tours_lifted"]) == (1, 1, 0)
    assert (report["tours_driven_throughout"], report["legs_driven_throughout"]) == (1, 1)
    result, report = limit_fixed_drivers(**together(walks_on, over), persons=household(cars=1, may_not_drive=("a",)))
    assert result.tolist() == ["car_passenger", "walk", "car_passenger", "car", "car"]
    assert report["tours_lifted_not_allowed_to_drive"] == 1


@pytest.mark.parametrize("at_the_gate", ["pt", "car_passenger"])  # a lift where the timetable check found no train
def test_no_car_drives_to_a_rail_gate_so_the_tour_becomes_a_lift_and_leaves_the_car_to_others(at_the_gate):
    rail = tour(f"home car shop {at_the_gate} gate {at_the_gate} cafe car home", rail_gate_modes=(at_the_gate,))
    later = tour("home car city car home", person="b", start_s=25200.0)
    result, report = limit_fixed_drivers(**together(rail, later), persons=household(cars=1))
    assert result.tolist() == ["car_passenger", at_the_gate, at_the_gate, "car_passenger", "car", "car"]
    assert report["tours_lifted_car_at_rail_gate"] == report["tours_lifted"] == 1
    assert report["tours_driven_throughout"] == 0


@pytest.mark.parametrize("abroad", ["home pt city car town pt home", "city car town pt home"])
def test_a_car_that_is_only_used_beyond_the_border_takes_none_from_the_household(abroad):
    later = tour("home car city car home", person="b", start_s=25200.0)
    result, report = limit_fixed_drivers(**together(tour(abroad), later), persons=household(cars=1))
    assert result.tolist() == abroad.split()[1::2] + ["car", "car"]
    assert report["fixed_car_tours"] == 1


def test_a_tour_that_gets_no_car_keeps_its_other_modes():
    result, report = limit_fixed_drivers(**tour("home car shop walk cafe car city car home"),
                                          persons=household(cars=0))
    assert result.tolist() == ["car_passenger", "walk", "car_passenger", "car_passenger"]
    assert report["tours_driven_throughout"] == 0 and report["tours_lifted"] == 1


@pytest.mark.parametrize("persons, message", [
    (household(cars=1).drop(columns="number_of_cars"), "number_of_cars"),
    (household(cars=1, persons=("a",)), "no row"),
    (household(cars=-1), "number_of_cars"),
    (household(cars=np.nan), "number_of_cars"),
    (household(cars=[1, 2]), "number_of_cars"),
])
def test_invalid_persons_fail(persons, message):
    with pytest.raises(ValueError, match=message):
        limit_fixed_drivers(**day(a=(21600, 57600), b=(25200, 61200)), persons=persons)
