"""Report how the cars of the households are used in a finished run (#846).

Usage::

    python -m braunschweig.analysis.household_car_use --archive DIR --prefix P --out FILE

``DIR`` is the output directory of the run: the synthesis tables ``<prefix>persons.csv`` and ``<prefix>vehicles.csv``
lie in it, the MATSim files ``output_legs.csv.gz``, ``output_trips.csv.gz`` and ``output_households.xml.gz`` in its
``matsim_output`` directory. ``FILE`` receives the result of :func:`car_use` as JSON with sorted keys.
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import pandas as pd

from braunschweig.analysis.matsim_archive import ARCHIVE_DIR_NAME
from braunschweig.indicators import archive_tables
from braunschweig.indicators.vehicle_events import unresolved_household_ids

logger = logging.getLogger(__name__)

HOUSEHOLDS_FILE = "output_households.xml.gz"
#: Type of the car of a person without a car of their own, and of every member of an unresolved household.
PLAIN_CAR_TYPE = "default_car"
#: The routing cars the Java coordinator creates during the run are in no synthesis table; this suffix names them.
ROUTING_SUFFIX = ":routing"
#: Column of the vehicles table with the holder of a car (private, company or other).
HOLDER_COLUMN = "holder_type"
#: Column of the vehicles table that says whether a car is the one its owner drives (since ADR-0310).
MAIN_CAR_COLUMN = "owner_main_car"
#: Drive type of the kilometres on a routing car, which has none.
ROUTING_CAR = "routing_car"
#: Group of the persons who own no car.
NO_OWN_CAR = "no_own_car"
#: Classes of the vehicle age in years, and their lower bounds.
AGE_CLASSES = ("0-4", "5-9", "10-14", "15-19", "20+")
AGE_BOUNDS_YEARS = (0, 5, 10, 15, 20, float("inf"))
CHUNK_ROWS = 1_000_000
LEG_COLUMNS = ["person", "trip_id", "dep_time", "trav_time", "distance", "mode", "vehicle_id"]
TRIP_COLUMNS = ["person", "trip_id", "main_mode", "start_activity_type", "end_activity_type"]
HOME = "home"


def _existing(path: Path) -> Path:
    if not path.is_file():
        raise ValueError(f"{path} is missing; the car use report needs it")
    return path


def _read_residents(path: Path) -> pd.Series:
    """Household id per person id of the synthesis persons table."""
    persons = pd.read_csv(_existing(path), sep=";", usecols=["person_id", "household_id"], dtype=str)
    if persons.empty or persons.isna().any().any() or persons["person_id"].duplicated().any():
        raise ValueError(f"{path}: empty table, missing person or household id, or a person twice")
    logger.info("[household_car_use] read %d residents from %s", len(persons), path)
    return persons.set_index("person_id")["household_id"]


def _read_cars(path: Path, household_of: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame]:
    """All cars of the synthesis vehicles table, and those of them a resident owns (no ``default_car``), in its order."""
    header = pd.read_csv(_existing(path), sep=";", nrows=0).columns
    required = ["owner_id", "mode", "vehicle_id", "type_id", "powertrain", "age"]
    missing = [column for column in required if column not in header]
    if missing:
        raise ValueError(f"{path} lacks the columns {missing}; the car use report needs them")
    columns = required + [column for column in (HOLDER_COLUMN, MAIN_CAR_COLUMN) if column in header]
    table = pd.read_csv(path, sep=";", usecols=columns, dtype={"owner_id": str, "vehicle_id": str})
    cars = table.loc[table["mode"] == "car"]
    if cars["vehicle_id"].isna().any() or cars["vehicle_id"].duplicated().any():
        raise ValueError(f"{path}: missing or duplicate vehicle_id of a car")
    own = cars.loc[cars["type_id"] != PLAIN_CAR_TYPE]
    strangers = own.loc[~own["owner_id"].isin(household_of.index), "vehicle_id"]
    if len(strangers):
        raise ValueError(f"{path}: {len(strangers)} car(s) whose owner is no resident, e.g. {strangers.iloc[0]}")
    incomplete = own.loc[own[["powertrain", "age"]].isna().any(axis=1) | own["age"].lt(0), "vehicle_id"]
    if len(incomplete):
        raise ValueError(f"{path}: {len(incomplete)} car(s) without powertrain or a valid age, e.g. {incomplete.iloc[0]}")
    if HOLDER_COLUMN not in header:
        logger.warning("[household_car_use] %s has no column %s (an older table): the figures by holder are null",
                       path, HOLDER_COLUMN)
    elif own[HOLDER_COLUMN].isna().any():
        raise ValueError(f"{path}: {int(own[HOLDER_COLUMN].isna().sum())} car(s) without {HOLDER_COLUMN}")
    logger.info("[household_car_use] read %d cars from %s, %d of them own cars of residents", len(cars), path, len(own))
    return cars, own


def _read_car_legs(path: Path, household_of: pd.Series, cars: pd.DataFrame) -> pd.DataFrame:
    """The car legs of the residents, read in chunks; a car that is neither in the table nor a routing car fails."""
    parts = []
    for chunk in pd.read_csv(_existing(path), sep=";", usecols=LEG_COLUMNS, chunksize=CHUNK_ROWS,
                             dtype={"person": str, "trip_id": str, "vehicle_id": str}):
        parts.append(chunk.loc[(chunk["mode"] == "car") & chunk["person"].isin(household_of.index)])
    legs = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=LEG_COLUMNS)
    if legs.empty:
        raise ValueError(f"{path} holds no car leg of a resident")
    vehicle = legs["vehicle_id"].fillna("")
    unknown = legs.loc[~(vehicle.isin(cars["vehicle_id"]) | vehicle.str.endswith(ROUTING_SUFFIX))]
    if len(unknown):
        raise ValueError(f"{path}: {len(unknown)} car leg(s) of residents on a vehicle that is not in the vehicles table, "
                         f"e.g. person {unknown['person'].iloc[0]} on {unknown['vehicle_id'].iloc[0]}")
    if legs["distance"].isna().any() or legs["distance"].lt(0).any():
        raise ValueError(f"{path}: a car leg without a distance or with a negative one")
    logger.info("[household_car_use] read %d car legs of residents from %s", len(legs), path)
    return legs


def _cars_away_peak(legs: pd.DataFrame, trips: pd.DataFrame, household_of: pd.Series) -> pd.Series:
    """The largest number of cars away from home at one time, per household with a car leg.

    Cars are counted, not drivers. A car is away from the start of a trip until the end of a trip that ends at home, and
    since the start of the day if its first trip does not start at home. The tables count the wait for a car as travel
    time, so a car leaves at the earliest when its previous trip has ended. At equal times the return counts before the
    departure.
    """
    timed = legs.loc[legs["dep_time"].notna() & legs["trav_time"].notna()]
    if len(timed) < len(legs):
        logger.warning("[household_car_use] %d of %d car legs have no departure or travel time and do not count as a "
                       "car away (%.3f%%)", len(legs) - len(timed), len(legs), 100.0 * (1 - len(timed) / len(legs)))
    ends = trips.set_index("trip_id")[["start_activity_type", "end_activity_type"]].eq(HOME)
    unknown = ~timed["trip_id"].isin(ends.index)
    if unknown.any():
        logger.warning("[household_car_use] %d of %d car legs belong to a trip that did not end and count as away from "
                       "home (%.3f%%)", int(unknown.sum()), len(timed), 100.0 * unknown.mean())
    departure = pd.to_timedelta(timed["dep_time"]).dt.total_seconds()
    timed = timed.assign(departure_s=departure,
                         arrival_s=departure + pd.to_timedelta(timed["trav_time"]).dt.total_seconds(),
                         household=timed["person"].map(household_of),
                         from_home=timed["trip_id"].map(ends["start_activity_type"]).eq(True),
                         to_home=timed["trip_id"].map(ends["end_activity_type"]).eq(True))
    timed = timed.sort_values(["vehicle_id", "arrival_s", "departure_s"], kind="stable")
    previous = timed.groupby("vehicle_id")[["arrival_s", "to_home"]].shift()
    first = previous["arrival_s"].isna()
    leaves = timed["from_home"].where(first, previous["to_home"].eq(True))
    leaving = timed.assign(time_s=timed["departure_s"].clip(lower=previous["arrival_s"].fillna(-float("inf"))))[leaves]
    already_away = timed.loc[first & ~timed["from_home"], ["household"]].assign(time_s=-float("inf"))
    returning = timed.loc[timed["to_home"]].assign(time_s=timed["arrival_s"])
    columns = ["household", "time_s"]
    events = pd.concat([leaving[columns].assign(change=1), already_away.assign(change=1),
                        returning[columns].assign(change=-1)])
    events = events.sort_values(["household", "time_s", "change"])
    return events.groupby("household")["change"].cumsum().groupby(events["household"]).max()


def _km_per_day(kilometres: pd.Series, car_class: pd.Series, classes) -> dict:
    """Kilometres of the own cars of each class, divided by all cars of the class; ``None`` for a class without one."""
    cars = car_class.value_counts()
    driven = kilometres.groupby(car_class.reindex(kilometres.index)).sum()
    return {str(name): float(driven.get(name, 0.0) / cars[name]) if cars.get(name, 0) else None for name in classes}


def _read_trips(path: Path, household_of: pd.Series) -> pd.DataFrame:
    """The trips of the residents, read in chunks."""
    parts = []
    for chunk in pd.read_csv(_existing(path), sep=";", usecols=TRIP_COLUMNS, chunksize=CHUNK_ROWS,
                             dtype={"person": str, "trip_id": str}):
        parts.append(chunk.loc[chunk["person"].isin(household_of.index)])
    trips = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=TRIP_COLUMNS)
    if trips.empty:
        raise ValueError(f"{path} holds no trip of a resident")
    if trips["main_mode"].isna().any() or trips["trip_id"].duplicated().any():
        raise ValueError(f"{path}: a trip of a resident without main_mode, or a trip_id twice")
    logger.info("[household_car_use] read %d trips of residents from %s", len(trips), path)
    return trips


def _shares(trips: pd.DataFrame, modes: list) -> dict:
    counts = trips.groupby("main_mode")["trips"].sum().reindex(modes, fill_value=0)
    return {str(mode): float(value) for mode, value in (counts / counts.sum()).items()}


def _shares_by(trips: pd.DataFrame, car_of_person: pd.Series, modes: list) -> dict:
    group = trips["person"].map(car_of_person).fillna(NO_OWN_CAR)
    return {str(name): _shares(part, modes) for name, part in trips.groupby(group)}


def car_use(archive: Path, prefix: str) -> dict:
    """How the cars of the households are used by the residents of a run.

    A resident is a person of the synthesis persons table ``<prefix>persons.csv``, whether or not a trip of the person
    crosses the region border. An own car is a car of the vehicles table that is no ``default_car``; every other car a
    resident drives (``default_car`` and ``<person>:routing``) is a routing car. Distances are kilometres of the one
    simulated day, not scaled to the population, so a sample run compares like with like.

    Returns the plain counts ``drivers``, ``car_legs``, ``trips`` and ``unresolved_households``, the kilometres of all car
    legs ``car_km`` and

    * ``drivers_on_routing_car_share``, ``km_on_routing_car_share``: of the resident car drivers and kilometres;
    * ``households_with_car_trip``, ``households_over_stock`` (more cars away from home at one time than the
      household owns) and ``households_over_stock_unmarked`` (those without ``householdCarsUnresolved``). Cars are
      counted, so with shared cars the last one is zero as soon as every driver uses a car of the household. That no car
      serves two drivers at one time is checked by ``indicators.vehicle_events.reconcile_c1_events``;
    * ``km_share_by_drive``: share of the resident car kilometres by drive type, ``routing_car`` for routing cars;
    * ``km_per_day_by_drive``, ``km_per_day_by_age``, ``km_per_day_by_holder``: kilometres residents drive on their
      own cars of a class, divided by ALL own cars of residents of the class, used or not (``None`` for an age class
      without a car; routing cars are no cars of a household and have no such figure);
    * ``mode_shares`` of the residents' trips by ``main_mode``, and ``mode_shares_by_holder`` and
      ``mode_shares_by_drive`` by the main car of the person (``no_own_car`` for a person who owns none): the one that
      the fleet stage names in ``owner_main_car``. In an older table without this column it is the first company car, else
      the first own car in the order of the table.

    The two figures by holder are ``None`` for a vehicles table without ``holder_type``. A missing file, an unknown
    car of a resident or an incomplete own car raises ``ValueError``.
    """
    archive = Path(archive)
    matsim = archive / ARCHIVE_DIR_NAME
    household_of = _read_residents(archive / f"{prefix}persons.csv")
    cars, own = _read_cars(archive / f"{prefix}vehicles.csv", household_of)
    unresolved = unresolved_household_ids(_existing(matsim / HOUSEHOLDS_FILE))
    strangers = unresolved - set(household_of)
    if strangers:
        raise ValueError(f"{matsim / HOUSEHOLDS_FILE}: {len(strangers)} unresolved household(s) without a resident in "
                         f"the persons table, e.g. {sorted(strangers)[0]}")
    legs = _read_car_legs(matsim / archive_tables.LEGS_FILE, household_of, cars)
    all_trips = _read_trips(matsim / archive_tables.TRIPS_FILE, household_of)
    trips = all_trips.groupby(["person", "main_mode"]).size().rename("trips").reset_index()

    legs = legs.assign(km=legs["distance"] / 1000.0)
    on_routing_car = ~legs["vehicle_id"].isin(own["vehicle_id"])
    drivers = legs["person"].nunique()
    logger.info("[household_car_use] car legs on own cars %d/%d (%.1f%%), on routing cars %d (%.1f%%); unresolved "
                "households %d", int((~on_routing_car).sum()), len(legs), 100.0 * (~on_routing_car).mean(),
                int(on_routing_car.sum()), 100.0 * on_routing_car.mean(), len(unresolved))

    peak = _cars_away_peak(legs, all_trips, household_of)
    stock = own["owner_id"].map(household_of).value_counts()
    over = peak.index[peak > stock.reindex(peak.index, fill_value=0)]

    own = own.set_index("vehicle_id")
    kilometres = legs.loc[~on_routing_car].groupby("vehicle_id")["km"].sum()
    drive = legs["vehicle_id"].map(own["powertrain"]).fillna(ROUTING_CAR)
    drives = sorted(set(own["powertrain"]) | {ROUTING_CAR})
    km_by_drive = legs.groupby(drive)["km"].sum().reindex(drives, fill_value=0.0)
    if not km_by_drive.sum() > 0:
        raise ValueError(f"{matsim / archive_tables.LEGS_FILE}: the car legs of the residents have no distance")
    age = pd.cut(own["age"], AGE_BOUNDS_YEARS, right=False, labels=AGE_CLASSES).astype(str)

    modes = sorted(trips["main_mode"].unique())
    holder = HOLDER_COLUMN in own
    if MAIN_CAR_COLUMN in own:
        ranked = own.sort_values(MAIN_CAR_COLUMN, ascending=False, kind="stable")
    else:  # the rule of the fleet stage before it named the car (cars.household._owner_main_car)
        ranked = own.sort_values(HOLDER_COLUMN, key=lambda column: column.ne("company"), kind="stable") if holder else own
    main_car = ranked.drop_duplicates("owner_id").set_index("owner_id")
    return {
        "drivers": int(drivers),
        "car_legs": int(len(legs)),
        "car_km": float(legs["km"].sum()),
        "trips": int(trips["trips"].sum()),
        "unresolved_households": len(unresolved),
        "drivers_on_routing_car_share": float(legs.loc[on_routing_car, "person"].nunique() / drivers),
        "km_on_routing_car_share": float(legs.loc[on_routing_car, "km"].sum() / legs["km"].sum()),
        "households_with_car_trip": int(len(peak)),
        "households_over_stock": int(len(over)),
        "households_over_stock_unmarked": int((~over.isin(unresolved)).sum()),
        "km_share_by_drive": {str(name): float(value) for name, value in (km_by_drive / km_by_drive.sum()).items()},
        "km_per_day_by_drive": _km_per_day(kilometres, own["powertrain"], sorted(set(own["powertrain"]))),
        "km_per_day_by_age": _km_per_day(kilometres, age, AGE_CLASSES),
        "km_per_day_by_holder": (_km_per_day(kilometres, own[HOLDER_COLUMN], sorted(set(own[HOLDER_COLUMN])))
                                 if holder else None),
        "mode_shares": _shares(trips, modes),
        "mode_shares_by_holder": _shares_by(trips, main_car[HOLDER_COLUMN], modes) if holder else None,
        "mode_shares_by_drive": _shares_by(trips, main_car["powertrain"], modes),
    }


def main(argv: list | None = None) -> None:
    parser = argparse.ArgumentParser(description="Report how the cars of the households are used in a finished run.")
    parser.add_argument("--archive", type=Path, required=True, help="output directory of the run")
    parser.add_argument("--prefix", required=True, help="output prefix of the run, the start of the table file names")
    parser.add_argument("--out", type=Path, required=True, help="JSON file to write")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = car_use(args.archive, args.prefix)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        logger.warning("[household_car_use] overwriting %s", args.out)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    logger.info("[household_car_use] written %s", args.out)


if __name__ == "__main__":
    main()
