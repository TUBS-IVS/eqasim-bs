"""Readers for the files of a MATSim run archive that the indicator stages use.

Every reader checks that the columns it needs are present and raises ``ValueError`` naming the
file and the missing columns: an archive written by another MATSim or eqasim version must fail
loudly, never yield an indicator computed from a silently empty column.

The XML readers (transit schedule, facilities, vehicles) stream with ``iterparse`` and keep only
what the indicators need, so a 100 % archive fits in memory.
"""
from __future__ import annotations

import gzip
import logging
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

PERSONS_FILE = "output_persons.csv.gz"
TRIPS_FILE = "output_trips.csv.gz"
LEGS_FILE = "output_legs.csv.gz"
ACTIVITIES_FILE = "output_activities.csv.gz"
LINKS_FILE = "output_links.csv.gz"
SCHEDULE_FILE = "output_transitSchedule.xml.gz"
FACILITIES_FILE = "output_facilities.xml.gz"
VEHICLES_FILE = "output_vehicles.xml.gz"
TRANSIT_VEHICLES_FILE = "output_transitVehicles.xml.gz"
#: Id suffix of the next-day copies, equal to ``braunschweig.matsim.scenario.transit_next_day.NEXT_DAY_VEHICLE_SUFFIX``
#: (pinned by a test; not imported, because that module pulls scenario code into the token of the indicator stages).
NEXT_DAY_SUFFIX = "_d2"
_DAY_SECONDS = 86400
TRAFFIC_BY_ROAD_TYPE_FILE = "analysis/traffic/traffic_stats_by_road_type_daily.csv"

PERSON_COLUMNS = [
    "person", "age", "sex", "employed", "carAvailability", "hasPtSubscription", "ptSubscriptionType",
    "householdId", "householdIncomeEur", "isOutside", "subpopulation",
    "first_act_type", "first_act_x", "first_act_y",
]
TRIP_COLUMNS = [
    "person", "trip_id", "dep_time", "trav_time", "traveled_distance", "main_mode",
    "start_activity_type", "end_activity_type",
]
LEG_COLUMNS = ["person", "trip_id", "trav_time", "distance", "mode", "transit_route"]
ACTIVITY_COLUMNS = ["person", "activity_type", "facility_id", "coord_x", "coord_y"]
LINK_COLUMNS = ["link", "from_node", "to_node", "length", "lanes", "modes", "vol_car", "vol_truck",
                "osm:way:highway", "geometry"]


def _read_csv(archive: Path, name: str, columns: list) -> pd.DataFrame:
    path = Path(archive) / name
    if not path.exists():
        raise ValueError(f"{path} is missing from the run archive")
    header = pd.read_csv(path, sep=";", nrows=0).columns
    missing = [column for column in columns if column not in header]
    if missing:
        raise ValueError(f"{path} lacks the columns {missing}; the indicators need them")
    return pd.read_csv(path, sep=";", usecols=columns, low_memory=False)


def read_persons(archive) -> pd.DataFrame:
    persons = _read_csv(archive, PERSONS_FILE, PERSON_COLUMNS)
    persons["person"] = persons["person"].astype(str)
    persons["householdId"] = persons["householdId"].astype(str)
    return persons


def read_trips(archive) -> pd.DataFrame:
    trips = _read_csv(archive, TRIPS_FILE, TRIP_COLUMNS)
    trips["person"] = trips["person"].astype(str)
    trips["trav_time_s"] = pd.to_timedelta(trips["trav_time"]).dt.total_seconds()
    return trips


def read_legs(archive) -> pd.DataFrame:
    legs = _read_csv(archive, LEGS_FILE, LEG_COLUMNS)
    legs["person"] = legs["person"].astype(str)
    legs["trav_time_s"] = pd.to_timedelta(legs["trav_time"]).dt.total_seconds()
    return legs


def read_activities(archive) -> pd.DataFrame:
    activities = _read_csv(archive, ACTIVITIES_FILE, ACTIVITY_COLUMNS)
    activities["person"] = activities["person"].astype(str)
    return activities


def read_links(archive) -> pd.DataFrame:
    links = _read_csv(archive, LINKS_FILE, LINK_COLUMNS)
    links["link"] = links["link"].astype(str)
    return links


def _iterparse(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as handle:
        yield from ET.iterparse(handle, events=("start", "end"))


def _seconds(clock: str) -> float:
    """``HH:MM:SS`` (hours may exceed 24) to seconds."""
    hours, minutes, seconds = clock.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _split_next_day_copies(departures: list) -> tuple:
    """Split ``(id, seconds, vehicle)`` departures into the timetable of the day and its next-day copies.

    ``braunschweig.matsim.scenario.transit_next_day`` repeats the early departures of the day at +24 h, so
    that late riders of the 30 h simulation still find a connection. They are no additional supply of a
    working day. A copy is recognised by its id AND by its original 24 h earlier on the same route.
    """
    times = {departure_id: seconds for departure_id, seconds, _ in departures}
    kept, copies = [], []
    for departure in departures:
        departure_id, seconds, _ = departure
        original = (times.get(departure_id[:-len(NEXT_DAY_SUFFIX)])
                    if departure_id is not None and departure_id.endswith(NEXT_DAY_SUFFIX) else None)
        is_copy = original is not None and seconds == original + _DAY_SECONDS
        (copies if is_copy else kept).append(departure)
    return kept, copies


def read_transit_schedule(archive) -> dict:
    """Stops and per-route service of the archived schedule.

    Returns ``{"stops": DataFrame[stop_id, x, y], "routes": DataFrame[route_id, line_id,
    transport_mode, n_departures, stop_ids, link_ids, stop_offsets_s, departure_times_s, vehicle_ids]}``.
    The tuples are in route order; ``stop_offsets_s`` is the departure (else arrival) offset of each stop
    from the route start, ``departure_times_s`` the start time of every departure and ``vehicle_ids``
    its vehicle (``vehicleRefId``).

    The next-day copies of the early departures (``_split_next_day_copies``) are left out of the routes:
    every indicator of the supply means one working day. ``"next_day_copies"`` holds their number and
    ``"next_day_vehicle_ids"`` their vehicles, which are transit vehicles too if they ever move.
    ``"next_day_suffix_without_original"`` counts the kept departures whose id carries the suffix although no
    original leaves 24 h earlier: above 0, the copy rule may no longer fit what ``transit_next_day`` writes.
    """
    path = Path(archive) / SCHEDULE_FILE
    if not path.exists():
        raise ValueError(f"{path} is missing from the run archive")
    stops, routes, next_day_vehicle_ids = [], [], []
    suffix_without_original = 0
    line_id = route = None
    departures = []
    for event, element in _iterparse(path):
        tag = _local(element.tag)
        if event == "start":
            if tag == "transitLine":
                line_id = element.get("id")
            elif tag == "transitRoute":
                route = {"route_id": element.get("id"), "line_id": line_id, "transport_mode": None,
                         "n_departures": 0, "stop_ids": [], "link_ids": [], "stop_offsets_s": [],
                         "departure_times_s": [], "vehicle_ids": []}
                departures = []
            continue
        if tag == "stopFacility":
            stops.append((element.get("id"), float(element.get("x")), float(element.get("y"))))
            element.clear()
        elif route is not None and tag == "transportMode":
            route["transport_mode"] = (element.text or "").strip()
        elif route is not None and tag == "stop":
            route["stop_ids"].append(element.get("refId"))
            offset = element.get("departureOffset") or element.get("arrivalOffset")
            route["stop_offsets_s"].append(_seconds(offset) if offset else None)
        elif route is not None and tag == "link":
            route["link_ids"].append(element.get("refId"))
        elif route is not None and tag == "departure":
            departures.append((element.get("id"), _seconds(element.get("departureTime")), element.get("vehicleRefId")))
        elif tag == "transitRoute":
            kept, copies = _split_next_day_copies(departures)
            route["n_departures"] = len(kept)
            route["departure_times_s"] = [seconds for _, seconds, _ in kept]
            route["vehicle_ids"] = [vehicle for _, _, vehicle in kept]
            next_day_vehicle_ids += [vehicle for _, _, vehicle in copies]
            suffix_without_original += sum(str(departure_id).endswith(NEXT_DAY_SUFFIX) for departure_id, _, _ in kept)
            for key in ("stop_ids", "link_ids", "stop_offsets_s", "departure_times_s", "vehicle_ids"):
                route[key] = tuple(route[key])
            routes.append(route)
            route = None
            element.clear()
    if not stops or not routes:
        raise ValueError(f"{path} holds {len(stops)} stops and {len(routes)} routes; the indicators need both")
    n_kept = sum(route["n_departures"] for route in routes)
    if suffix_without_original:
        logger.warning("[indicators.archive_tables] schedule: %d departures carry the next-day suffix %s but have no "
                       "original 24 h earlier on their route; they count as supply of the working day",
                       suffix_without_original, NEXT_DAY_SUFFIX)
    logger.info("[indicators.archive_tables] schedule: %d departures of the working day, %d next-day copies left out "
                "(%.1f%%)", n_kept, len(next_day_vehicle_ids),
                100.0 * len(next_day_vehicle_ids) / max(n_kept + len(next_day_vehicle_ids), 1))
    return {
        "stops": pd.DataFrame(stops, columns=["stop_id", "x", "y"]),
        "routes": pd.DataFrame(routes),
        "next_day_copies": len(next_day_vehicle_ids),
        "next_day_vehicle_ids": frozenset(next_day_vehicle_ids),
        "next_day_suffix_without_original": suffix_without_original,
    }


def read_facilities(archive) -> pd.DataFrame:
    """One row per (facility, activity type): ``facility_id, x, y, activity_type``."""
    path = Path(archive) / FACILITIES_FILE
    if not path.exists():
        raise ValueError(f"{path} is missing from the run archive")
    rows, current = [], None
    for event, element in _iterparse(path):
        tag = _local(element.tag)
        if event == "start":
            if tag == "facility":
                current = (element.get("id"), float(element.get("x")), float(element.get("y")))
            elif tag == "activity" and current is not None:
                rows.append((*current, element.get("type")))
            continue
        if tag == "facility":
            current = None
            element.clear()
    if not rows:
        raise ValueError(f"{path} holds no facility with an activity type")
    return pd.DataFrame(rows, columns=["facility_id", "x", "y", "activity_type"])


def read_vehicle_fleet(archive) -> pd.DataFrame:
    """One row per vehicle: ``vehicle_id, type_id, network_mode, hbefa_technology,
    hbefa_concept`` (the last two empty for a type without HBEFA engine information)."""
    path = Path(archive) / VEHICLES_FILE
    if not path.exists():
        raise ValueError(f"{path} is missing from the run archive")
    types, vehicles = {}, []
    current_type, attribute_name = None, None
    for event, element in _iterparse(path):
        tag = _local(element.tag)
        if event == "start":
            if tag == "vehicleType":
                current_type = {"type_id": element.get("id"), "network_mode": "",
                                "hbefa_technology": "", "hbefa_concept": ""}
            elif tag == "attribute":
                attribute_name = element.get("name")
            continue
        if tag == "attribute" and current_type is not None:
            if attribute_name == "HbefaTechnology":
                current_type["hbefa_technology"] = (element.text or "").strip()
            elif attribute_name == "HbefaEmissionsConcept":
                current_type["hbefa_concept"] = (element.text or "").strip()
        elif tag == "networkMode" and current_type is not None:
            current_type["network_mode"] = element.get("networkMode") or ""
        elif tag == "vehicleType":
            types[current_type["type_id"]] = current_type
            current_type = None
        elif tag == "vehicle":
            vehicles.append((element.get("id"), element.get("type")))
            element.clear()
    if not vehicles:
        raise ValueError(f"{path} holds no vehicle")
    frame = pd.DataFrame(vehicles, columns=["vehicle_id", "type_id"])
    unknown = sorted(set(frame["type_id"]) - set(types))
    if unknown:
        raise ValueError(f"{path}: vehicles of undeclared types {unknown[:5]}")
    type_frame = pd.DataFrame(types.values())
    return frame.merge(type_frame, on="type_id", how="left")


def read_transit_vehicles(archive) -> pd.DataFrame:
    """One row per transit vehicle: ``vehicle_id, type_id, seats, standing_room, capacity``.

    ``capacity`` = seats + standing room (persons) of the vehicle's type, as declared in
    ``output_transitVehicles``; a type without a ``capacity`` element, or a negative or missing
    number, raises.
    """
    path = Path(archive) / TRANSIT_VEHICLES_FILE
    if not path.exists():
        raise ValueError(f"{path} is missing from the run archive")
    capacities, vehicles, current_type = {}, [], None
    for event, element in _iterparse(path):
        tag = _local(element.tag)
        if event == "start":
            if tag == "vehicleType":
                current_type = element.get("id")
            elif tag == "capacity" and current_type is not None:
                try:
                    seats = int(element.get("seats"))
                    standing = int(element.get("standingRoomInPersons", "0"))
                except (TypeError, ValueError) as error:
                    raise ValueError(f"{path}: vehicle type {current_type} has no usable seats/standing room") from error
                if seats < 0 or standing < 0:
                    raise ValueError(f"{path}: vehicle type {current_type} has a negative capacity")
                capacities[current_type] = (seats, standing)
            continue
        if tag == "vehicleType":
            current_type = None
        elif tag == "vehicle":
            vehicles.append((element.get("id"), element.get("type")))
            element.clear()
    if not vehicles:
        raise ValueError(f"{path} holds no vehicle")
    frame = pd.DataFrame(vehicles, columns=["vehicle_id", "type_id"])
    unknown = sorted(set(frame["type_id"]) - set(capacities))
    if unknown:
        raise ValueError(f"{path}: vehicles of types without a declared capacity {unknown[:5]}")
    frame["seats"] = frame["type_id"].map(lambda type_id: capacities[type_id][0])
    frame["standing_room"] = frame["type_id"].map(lambda type_id: capacities[type_id][1])
    frame["capacity"] = frame["seats"] + frame["standing_room"]
    return frame
