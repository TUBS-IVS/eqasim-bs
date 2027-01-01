"""Drivers on tours with fixed modes limited to the cars of their household (eqasim-bs#846).

With shared household cars a coordinator in the simulation gives the cars of a household to its drivers. It can change
the day of a driver only where the mode choice may change it. Two kinds of tours keep their modes for the whole run:
tours over the border, and tours with more trips than the mode choice handles (``max_tour_length`` of
``braunschweig.matsim.simulation.mode_choice_reach``). A household has no lawful day with more drivers on such tours at
one time than cars, with one who may not drive, or with one whose next drive starts where the car is not. These cases
are resolved here, before the simulation.

A third kind is known only after the routing: a tour whose places all lie in the area, but whose route leaves it. The
cut fixes it like a tour over the border. It is announced by a place near the border, that is outside the
municipalities, so rules 1 and 2 also hold for these tours. Where the route stays inside, the mode choice decides on
the tour again, so the rules do no harm, and the tour takes no car from the others (rule 3).

A fixed car tour is such a tour with a trip of mode ``car`` that touches the area; what happens entirely beyond the
border is not simulated, and all places there count as one. The car is away from the first departure of the tour to its
last arrival (seconds, at the times the population writer gives the day, which moves one that ends too late, ADR-0154); a
tour that does not start at home begins at minus infinity and one that does not end at home never ends, because the day is
cut there.

1. Every fixed car tour of a person who may not drive becomes a lift and occupies no car.
2. The car goes along when it is needed elsewhere. The diary days mix modes, and with the places of the model a driver
   may walk from the car to one place and drive on from there. The car is at home at the start of a tour from home, then
   where the last drive ended, and at home again at the end of a tour that ends there; for the tours it chooses the mode
   choice requires the same (``VehicleTourConstraint``). Where this does not hold, the trips since the last drive
   become ``car``, except a walk that ends where it started. If one of them is a trip at a rail gate (ADR-0141), the
   tour becomes a lift, also when the timetable check has made a lift of this trip.
3. The tours of a household are taken in the order of (start, ``person_id``): a tour keeps the car while fewer accepted
   tours than ``number_of_cars`` overlap it (touching times do not overlap), otherwise it becomes a lift.

A lift turns every ``car`` trip of the tour into ``car_passenger`` and leaves its other trips as they are.

ASSUMPTION (rule 2): the driver takes the car along instead of leaving it. The diary cannot say which, because the places
are those of the model. ASSUMPTION (rules 1 and 3): somebody outside the household drives, whom the model does not name,
and the lift adds no car to the traffic.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from braunschweig.synthesis.outside_tour_modes.config_keys import HOME_PURPOSE

#: Mirrors ``HouseholdCoordinator.eligible``, which accepts as a driver only a person with a licence, car availability
#: some or all and at least this age.
MINIMUM_DRIVER_AGE = 18
CAR_MODE = "car"
LIFT_MODE = "car_passenger"
#: The one place that stands for every location beyond the border.
_BEYOND = "beyond the border"
_TRIP_COLUMNS = ("person_id", "mode", "preceding_purpose", "following_purpose", "departure_time", "arrival_time")
_PERSON_COLUMNS = ("person_id", "household_id", "number_of_cars", "may_drive")


def _require_columns(frame: pd.DataFrame, columns, name: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"[outside_tour_modes] household cars: the {name} frame lacks the columns {missing}")


def driver_table(persons: pd.DataFrame, availability: pd.DataFrame) -> pd.DataFrame:
    """The ``persons`` input of ``limit_fixed_drivers`` from the enriched persons frame.

    ``availability`` is ``portal_trips.modes.mode_availability(persons)`` (same row order); ``may_drive`` is its
    ``can_car`` (licence and car availability) and an age of at least ``MINIMUM_DRIVER_AGE``. A missing age fails.
    """
    _require_columns(persons, ("person_id", "household_id", "number_of_cars", "age"), "persons")
    age = persons["age"].astype("float64").to_numpy()
    if np.isnan(age).any():
        raise ValueError(f"[outside_tour_modes] household cars: age is missing for {int(np.isnan(age).sum())} persons")
    may_drive = availability["can_car"].to_numpy(dtype=bool) & (age >= MINIMUM_DRIVER_AGE)
    return persons[["person_id", "household_id", "number_of_cars"]].assign(may_drive=may_drive)


def _validate_persons(persons: pd.DataFrame) -> None:
    _require_columns(persons, _PERSON_COLUMNS, "persons")
    if persons["person_id"].duplicated().any():
        raise ValueError("[outside_tour_modes] household cars: the persons frame has duplicated person_id values")
    if persons["household_id"].isna().any():
        raise ValueError("[outside_tour_modes] household cars: household_id is missing for "
                         f"{int(persons['household_id'].isna().sum())} persons")
    cars = pd.to_numeric(persons["number_of_cars"], errors="coerce").astype("float64").to_numpy()
    invalid = ~np.isfinite(cars) | (cars < 0) | (cars != np.floor(cars))
    if invalid.any():
        raise ValueError(f"[outside_tour_modes] household cars: number_of_cars of {int(invalid.sum())} persons is not "
                         "a non-negative whole number")
    if (persons.groupby("household_id", sort=False)["number_of_cars"].nunique() > 1).any():
        raise ValueError("[outside_tour_modes] household cars: number_of_cars differs between members of a household")
    if persons["may_drive"].dtype != bool:
        raise ValueError("[outside_tour_modes] household cars: may_drive must be a boolean column without gaps")


def _trips_without_the_car(car: np.ndarray, origins: list, destinations: list, from_home: bool, to_home: bool) -> list:
    """The numbers of the trips of one tour that its driver has to drive as well, so that the car is where it is needed.

    ``car`` flags the car trips, ``origins`` and ``destinations`` name their places (rule 2 of the module docstring).
    """
    place = origins[0] if from_home else None  # a day that starts elsewhere has the car where the first drive starts
    without_car, to_drive = [], []
    for number, (origin, destination) in enumerate(zip(origins, destinations)):
        if origin == destination == _BEYOND:
            continue
        if not car[number]:
            if origin != destination:
                without_car.append(number)
            continue
        if place not in (None, origin):
            to_drive += without_car
        place, without_car = destination, []
    if to_home and place not in (None, destinations[-1]):
        to_drive += without_car
    return to_drive


def limit_fixed_drivers(trips: pd.DataFrame, tour_ids: np.ndarray, outside: np.ndarray, persons: pd.DataFrame,
                        endpoints: pd.DataFrame, origin_outside: np.ndarray, dest_outside: np.ndarray,
                        rail_gate_leg: np.ndarray, near_border: np.ndarray, max_tour_length: int
                        ) -> tuple[pd.Series, dict]:
    """The new modes of ``trips`` (same index) and the report; see the module docstring for the rules.

    ``trips`` must be in the order of (``person_id``, ``trip_index``), and in the order of its rows: ``tour_ids``
    (home-based tour within the person), ``outside`` (leg of a tour over the border), ``endpoints`` (coordinates of
    ``tours.leg_endpoints``), ``origin_outside`` and ``dest_outside`` (origin or destination beyond the border),
    ``rail_gate_leg`` (leg at a rail gate, whatever its mode is now) and ``near_border`` (leg of a tour with a place outside
    the municipalities). ``persons`` needs ``person_id``, ``household_id``, ``number_of_cars`` (of the household) and the
    boolean ``may_drive``. ``max_tour_length`` is the number of trips up to which the mode choice changes a tour in the area.
    """
    _require_columns(trips, _TRIP_COLUMNS, "trips")
    _validate_persons(persons)
    if any(len(values) != len(trips) for values in (tour_ids, outside, endpoints, origin_outside, dest_outside,
                                                    rail_gate_leg, near_border)):
        raise ValueError("[outside_tour_modes] household cars: tour_ids, outside, endpoints, origin_outside, dest_outside, "
                         "rail_gate_leg and near_border must have one entry per trip")
    unknown = ~trips["person_id"].isin(persons["person_id"]).to_numpy()
    if unknown.any():
        raise ValueError(f"[outside_tour_modes] household cars: {trips.loc[unknown, 'person_id'].nunique()} persons "
                         f"of the trips have no row in persons (first: {trips.loc[unknown, 'person_id'].iloc[0]})")

    person = trips["person_id"].to_numpy()
    tour = np.asarray(tour_ids)
    car = trips["mode"].eq(CAR_MODE).to_numpy()
    origin_outside, dest_outside = np.asarray(origin_outside, dtype=bool), np.asarray(dest_outside, dtype=bool)
    beyond = origin_outside & dest_outside
    outside = np.asarray(outside, dtype=bool)
    too_long = pd.Series(tour).groupby([person, tour]).transform("size").to_numpy() > max_tour_length
    fixed = outside | too_long
    car_leg = car & (fixed | np.asarray(near_border, dtype=bool)) & ~beyond
    # every leg of these car tours (their other legs count for the times), numbered by tour
    legs = np.flatnonzero(pd.Series(car_leg).groupby([person, tour]).transform("any").to_numpy(dtype=bool))
    code = (pd.DataFrame({"person": person[legs], "tour": tour[legs]})
            .groupby(["person", "tour"], sort=False).ngroup().to_numpy(dtype=np.int64))
    first = legs[np.unique(code, return_index=True)[1]]
    last = legs[len(code) - 1 - np.unique(code[::-1], return_index=True)[1]]
    departure_s = trips["departure_time"].to_numpy(dtype=float)
    arrival_s = trips["arrival_time"].to_numpy(dtype=float)
    if not (np.isfinite(departure_s[legs]).all() and np.isfinite(arrival_s[legs]).all()):
        raise ValueError("[outside_tour_modes] household cars: a fixed car tour has a missing departure or arrival time")

    drivers = persons.set_index("person_id").loc[person[first]]
    from_home = trips["preceding_purpose"].eq(HOME_PURPOSE).to_numpy()[first]
    to_home = trips["following_purpose"].eq(HOME_PURPOSE).to_numpy()[last]
    tours = pd.DataFrame({
        "person_id": person[first], "household_id": drivers["household_id"].to_numpy(),
        "number_of_cars": drivers["number_of_cars"].to_numpy(),
        "start": np.where(from_home, departure_s[first], -np.inf), "end": np.where(to_home, arrival_s[last], np.inf)})
    may_drive = drivers["may_drive"].to_numpy(dtype=bool)
    needs_car = fixed[first]

    xy = endpoints[["ox", "oy", "dx", "dy"]].to_numpy(dtype=float)
    rail_gate_leg = np.asarray(rail_gate_leg, dtype=bool)
    mixed = may_drive & (np.bincount(code, weights=~car[legs], minlength=len(first)) > 0)
    to_drive, at_rail_gate = {}, np.zeros(len(first), dtype=bool)
    for number in np.flatnonzero(mixed):
        rows = np.arange(first[number], last[number] + 1)
        origins = [_BEYOND if origin_outside[row] else (xy[row, 0], xy[row, 1]) for row in rows]
        destinations = [_BEYOND if dest_outside[row] else (xy[row, 2], xy[row, 3]) for row in rows]
        driven = rows[_trips_without_the_car(car[rows], origins, destinations, from_home[number], to_home[number])]
        if rail_gate_leg[driven].any():
            at_rail_gate[number] = True
        elif len(driven):
            to_drive[number] = driven

    lifted = ~may_drive | at_rail_gate
    household, accepted = None, []
    for row in tours[~lifted & needs_car].sort_values(["household_id", "start", "person_id"], kind="mergesort").itertuples():
        if row.household_id != household:
            household, accepted = row.household_id, []
        if sum(start < row.end and row.start < end for start, end in accepted) < row.number_of_cars:
            accepted.append((row.start, row.end))
        else:
            lifted[row.Index] = True

    modes = trips["mode"].copy()
    lifted_legs = legs[lifted[code]]
    modes.iloc[lifted_legs[car[lifted_legs]]] = LIFT_MODE
    to_drive = {number: rows for number, rows in to_drive.items() if not lifted[number]}
    driven_legs = np.concatenate([np.empty(0, dtype=np.int64), *to_drive.values()])
    modes.iloc[driven_legs] = CAR_MODE
    without_car = may_drive & needs_car & (tours["number_of_cars"].to_numpy() == 0)
    report = {
        "fixed_car_tours": int(needs_car.sum()), "long_car_tours": int((needs_car & ~outside[first]).sum()),
        "near_border_car_tours": int((~needs_car).sum()),
        "tours_lifted": int(lifted.sum()),
        "persons_lifted": int(tours.loc[lifted, "person_id"].nunique()),
        "households_lifted": int(tours.loc[lifted, "household_id"].nunique()),
        "households_without_car": int(tours.loc[without_car, "household_id"].nunique()),
        "tours_lifted_not_allowed_to_drive": int((~may_drive).sum()),
        "persons_lifted_not_allowed_to_drive": int(tours.loc[~may_drive, "person_id"].nunique()),
        "tours_lifted_car_at_rail_gate": int(at_rail_gate.sum()),
        "tours_driven_throughout": len(to_drive), "legs_driven_throughout": int(len(driven_legs)),
    }
    return modes, report
