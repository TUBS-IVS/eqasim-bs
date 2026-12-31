"""Drivers over the border limited to the cars of their household (eqasim-bs#846).

With shared household cars a coordinator in the simulation gives the cars of a household to its drivers. The mode of a
tour over the border is fixed for the whole run, so a household with more such drivers at one time than cars, or with
one who may not drive, would have no lawful day. Both cases are resolved here, where those modes are set.

A border car tour is an outside tour with a trip of mode ``car``. The car is away from the first departure of the tour
to its last arrival (seconds); a tour that does not start at home begins at minus infinity and one that does not end at
home never ends, because the day is cut there. First, every border car tour of a person who may not drive becomes a lift
and occupies no car. Then the tours of a household are taken in the order of (start, ``person_id``): a tour keeps the car
while fewer accepted tours than ``number_of_cars`` overlap it (touching times do not overlap), otherwise it becomes a
lift. A lift turns every ``car`` trip of the tour into ``car_passenger``.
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
_TRIP_COLUMNS = ("person_id", "mode", "preceding_purpose", "following_purpose", "departure_time", "arrival_time")
_PERSON_COLUMNS = ("person_id", "household_id", "number_of_cars", "may_drive")


def _require_columns(frame: pd.DataFrame, columns, name: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"[outside_tour_modes] household cars: the {name} frame lacks the columns {missing}")


def driver_table(persons: pd.DataFrame, availability: pd.DataFrame) -> pd.DataFrame:
    """The ``persons`` input of ``limit_border_drivers`` from the enriched persons frame.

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


def limit_border_drivers(trips: pd.DataFrame, tour_ids: np.ndarray, outside: np.ndarray,
                         persons: pd.DataFrame) -> tuple[pd.Series, dict]:
    """The new modes of ``trips`` (same index) and the report; see the module docstring for the rule.

    ``trips`` must be in the order of (``person_id``, ``trip_index``), and ``tour_ids`` (home-based tour within the
    person) and ``outside`` (leg of a tour over the border) in the order of its rows. ``persons`` needs ``person_id``,
    ``household_id``, ``number_of_cars`` (of the household) and the boolean ``may_drive``.
    """
    _require_columns(trips, _TRIP_COLUMNS, "trips")
    _validate_persons(persons)
    if len(tour_ids) != len(trips) or len(outside) != len(trips):
        raise ValueError("[outside_tour_modes] household cars: tour_ids and outside must have one entry per trip")
    unknown = ~trips["person_id"].isin(persons["person_id"]).to_numpy()
    if unknown.any():
        raise ValueError(f"[outside_tour_modes] household cars: {trips.loc[unknown, 'person_id'].nunique()} persons "
                         f"of the trips have no row in persons (first: {trips.loc[unknown, 'person_id'].iloc[0]})")

    person = trips["person_id"].to_numpy()
    tour = np.asarray(tour_ids)
    car = trips["mode"].eq(CAR_MODE).to_numpy()
    border_car_leg = car & np.asarray(outside, dtype=bool)
    # every leg of the border car tours (their other legs count for the times), numbered by tour
    legs = np.flatnonzero(pd.Series(border_car_leg).groupby([person, tour]).transform("any").to_numpy(dtype=bool))
    code = (pd.DataFrame({"person": person[legs], "tour": tour[legs]})
            .groupby(["person", "tour"], sort=False).ngroup().to_numpy(dtype=np.int64))
    first = legs[np.unique(code, return_index=True)[1]]
    last = legs[len(code) - 1 - np.unique(code[::-1], return_index=True)[1]]
    departure_s = trips["departure_time"].to_numpy(dtype=float)
    arrival_s = trips["arrival_time"].to_numpy(dtype=float)
    if not (np.isfinite(departure_s[legs]).all() and np.isfinite(arrival_s[legs]).all()):
        raise ValueError("[outside_tour_modes] household cars: a border car tour has a missing departure or arrival time")

    drivers = persons.set_index("person_id").loc[person[first]]
    tours = pd.DataFrame({
        "person_id": person[first], "household_id": drivers["household_id"].to_numpy(),
        "number_of_cars": drivers["number_of_cars"].to_numpy(),
        "start": np.where(trips["preceding_purpose"].eq(HOME_PURPOSE).to_numpy()[first], departure_s[first], -np.inf),
        "end": np.where(trips["following_purpose"].eq(HOME_PURPOSE).to_numpy()[last], arrival_s[last], np.inf)})
    may_drive = drivers["may_drive"].to_numpy(dtype=bool)
    lifted = ~may_drive
    household, accepted = None, []
    for row in tours[may_drive].sort_values(["household_id", "start", "person_id"], kind="mergesort").itertuples():
        if row.household_id != household:
            household, accepted = row.household_id, []
        if sum(start < row.end and row.start < end for start, end in accepted) < row.number_of_cars:
            accepted.append((row.start, row.end))
        else:
            lifted[row.Index] = True

    modes = trips["mode"].copy()
    lifted_legs = legs[lifted[code]]
    modes.iloc[lifted_legs[car[lifted_legs]]] = LIFT_MODE
    without_car = may_drive & (tours["number_of_cars"].to_numpy() == 0)
    report = {
        "border_car_tours": int(len(tours)), "tours_lifted": int(lifted.sum()),
        "persons_lifted": int(tours.loc[lifted, "person_id"].nunique()),
        "households_lifted": int(tours.loc[lifted, "household_id"].nunique()),
        "households_without_car": int(tours.loc[without_car, "household_id"].nunique()),
        "tours_lifted_not_allowed_to_drive": int((~may_drive).sum()),
        "persons_lifted_not_allowed_to_drive": int(tours.loc[~may_drive, "person_id"].nunique()),
    }
    return modes, report
