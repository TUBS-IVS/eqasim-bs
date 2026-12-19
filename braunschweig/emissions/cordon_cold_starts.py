"""Take the false cold starts at the study-area cordon out of the emissions tool's output (#688, ADR-0209 B9).

The Braunschweig scenario is cut out of a larger region. A vehicle that comes from outside (an
in-commuting car whose plan starts with an ``outside`` activity, an incoming or transit freight
truck whose ``freight_start`` lies on the cordon) arrives warm, but its first departure in the
simulation is at the cordon, and the MATSim emissions contrib gives every first departure of a
vehicle a cold start with the longest parking class. This module computes exactly what the tool
emitted for those departures and subtracts it from the tool's per-vehicle-type file, per-link file
and day total (owner decision 2026-12-18, option A: Python subtraction after the run). The tool's
files stay untouched; corrected copies are written beside them by ``braunschweig.emissions.summary``.

What the tool does, read from the bytecode of the pinned contrib (``emissions-2026.0-2026w12``,
``ColdEmissionHandler``) and recorded in ADR-0209 B9:

* on ``vehicle enters traffic`` the parking time is the time since the vehicle's last ``vehicle
  leaves traffic``, or 43,200 s for its first departure of the run; parking class
  ``h = max(1, int(seconds / 3600))``, ``h >= 12`` becomes 13 (">12h"). A first departure is
  therefore always class 13;
* at that event it emits the ``0-1km`` factor of class ``h`` on the departure link (part 1);
* it then adds the length of every link the vehicle LEAVES, starting with the departure link; on
  the ``left link`` event where the sum first exceeds 1,000 m (strictly) it emits the ``1-2km``
  factor minus the ``0-1km`` factor on the link being left, at that time (part 2). The arrival link
  is never left. Nothing is emitted beyond 2 km;
* each component is looked up on its own, detailed table first
  (``braunschweig.emissions.table_keys.resolve_components``); every output is multiplied by
  ``1 / sample size``; the per-link file and the day total drop events from 24:00 on, the
  per-vehicle-type file does not.

The route of a cordon departure comes from ``output_experienced_plans.xml.gz`` (link ids from the
start to the end link; matched by person, departure time and start link). The time of part 2 is
not in any output file: it is approximated as ``departure + travel time x (length left at the
crossing - start link length) / leg distance`` (the start link is not driven, the vehicle departs at
its end; MATSim's leg distance counts the links after the start link). Only the 24:00 cut depends
on that time.

ASSUMPTION (owner decision 2026-12-18): every cordon first departure is warm, so its whole cold
start is removed. Later departures after an ``outside`` activity (the vehicle left the area and came
back) keep the parking time the tool computed from the time spent outside; they are counted only.

Factors stay in memory; the report carries counts and subtracted totals, no factor.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

import pandas as pd

from braunschweig.emissions import table_keys as _table_keys
from braunschweig.emissions import totals as _totals
from braunschweig.emissions import vehicle_km as _vehicle_km
from braunschweig.emissions.vehicle_types import HbefaKeys

logger = logging.getLogger("braunschweig.emissions.cordon_cold_starts")
_LOG_TAG = "[emissions.cordon_cold_starts]"

DEFAULT_CORDON_ACTIVITY_TYPE = "outside"
DEFAULT_FREIGHT_START_ACTIVITY_TYPE = "freight_start"
DEFAULT_FREIGHT_CORDON_TRIP_TYPES = ("incoming", "transit")

#: Parking class of every first departure (43,200 s -> 12 h -> ">12h" = 13 in the contrib).
FIRST_DEPARTURE_PARKING_CLASS = 13
#: Length the contrib's accumulated distance must exceed for part 2, in metres.
SECOND_PART_THRESHOLD_METERS = 1000.0
#: Largest difference between the route's link lengths and MATSim's leg distance that counts as equal.
ROUTE_LENGTH_TOLERANCE_METERS = 1.0
#: Highest share of cordon departures allowed without a route in the experienced plans, and with a route that
#: does not match its leg (start/end link or length).
MAX_MISSING_ROUTE_SHARE = 0.01
#: Highest share of first departures allowed without a preceding activity or (freight) without a trip type.
MAX_UNCLASSIFIED_SHARE = 0.01
#: Decimals of the tool's per-link file (AirPollutionAnalysis writes at most four, e.g. 131.7018). A corrected
#: cell is rounded to them: the tool's value carries a rounding error of up to 5e-5, so a link whose whole
#: emission was a cordon start would otherwise keep a float residue of either sign instead of zero.
TOOL_PER_LINK_DECIMALS = 4

#: Groups of cordon departures in the report.
GROUP_CAR = "first_from_cordon_activity"
GROUP_FREIGHT = "first_freight_cordon"

_PERSON = re.compile(rb'<person id="([^"]+)"')
_LEG = re.compile(rb'<leg [^>]*dep_time="([^"]+)"')
_ROUTE = re.compile(
    rb'<route type="links" start_link="([^"]+)" end_link="([^"]+)"(?: trav_time="([^"]*)")? distance="([^"]+)"[^>]*>'
    rb'([^<]*)</route>')


@dataclass(frozen=True)
class CordonSettings:
    """Which first departures count as cordon departures."""

    cordon_activity_type: str
    freight_start_activity_type: str
    freight_cordon_trip_types: tuple[str, ...]
    emitting_network_modes: tuple[str, ...]


@dataclass(frozen=True)
class CordonDeparture:
    """The first departure of one vehicle, made at the cordon (times in seconds, lengths in metres)."""

    group: str
    person: str
    vehicle_id: str
    departure_time_text: str
    departure_seconds: float
    start_link: str
    end_link: str
    leg_distance_meters: float


@dataclass(frozen=True)
class Route:
    """A link route of the experienced plans (link ids from the start to the end link)."""

    link_ids: tuple[str, ...]
    distance_meters: float
    travel_seconds: float | None


def clock_seconds(text: str) -> float:
    """``HH:MM:SS`` (hours may exceed 24) to seconds; raises ``ValueError`` for anything else."""
    hours, minutes, seconds = text.split(":")
    return int(hours) * 3600.0 + int(minutes) * 60.0 + float(seconds)


def find_cordon_first_departures(archive: str | Path, settings: CordonSettings) -> tuple[list[CordonDeparture], dict]:
    """The cordon first departures of the run archive and the counts of every class of first departure.

    Reads ``output_legs.csv.gz``, ``output_activities.csv.gz`` and ``output_persons.csv.gz`` (MATSim
    standard output, read-only). A vehicle's first departure is its earliest leg of an emitting
    network mode; the trip ``<person>_<k>`` starts after activity ``k`` of that person. Classes:
    cordon activity before it (car group), freight start with a cordon trip type (freight group),
    freight start with another trip type, any other activity, no activity found.
    """
    archive = Path(archive)
    legs = pd.read_csv(archive / "output_legs.csv.gz", sep=";",
                       usecols=["person", "trip_id", "dep_time", "distance", "network_mode", "start_link",
                                "end_link", "vehicle_id"],
                       dtype={"person": str, "trip_id": str, "dep_time": str, "network_mode": str,
                              "start_link": str, "end_link": str, "vehicle_id": str})
    legs_read = len(legs)
    legs = legs[legs["network_mode"].isin(settings.emitting_network_modes) & legs["vehicle_id"].notna()].copy()
    if legs.empty:
        raise ValueError(f"{archive / 'output_legs.csv.gz'} holds no leg of the emitting network modes "
                         f"{list(settings.emitting_network_modes)} with a vehicle")
    legs["departure_seconds"] = [clock_seconds(text) for text in legs["dep_time"]]
    legs["activity_number"] = legs["trip_id"].str.rsplit("_", n=1).str[1].astype(int)
    activities = pd.read_csv(archive / "output_activities.csv.gz", sep=";",
                             usecols=["person", "activity_number", "activity_type"],
                             dtype={"person": str, "activity_type": str})
    legs = legs.merge(activities, on=["person", "activity_number"], how="left", validate="many_to_one")
    legs = legs.sort_values(["vehicle_id", "departure_seconds"], kind="mergesort")
    is_first = ~legs["vehicle_id"].duplicated(keep="first")
    first = legs[is_first]
    later_from_cordon = int((~is_first & (legs["activity_type"] == settings.cordon_activity_type)).sum())

    from_freight_start = first["activity_type"] == settings.freight_start_activity_type
    trip_types = pd.Series(index=first.index, dtype=object)
    if from_freight_start.any():
        persons = pd.read_csv(archive / "output_persons.csv.gz", sep=";", nrows=0)
        if "trip_type" not in persons.columns:
            raise ValueError(f"{archive / 'output_persons.csv.gz'} has no column trip_type, but "
                             f"{int(from_freight_start.sum())} first departures start at "
                             f"'{settings.freight_start_activity_type}'; the cordon trucks cannot be told apart")
        persons = pd.read_csv(archive / "output_persons.csv.gz", sep=";", usecols=["person", "trip_type"],
                              dtype=str)
        trip_types = first["person"].map(persons.set_index("person")["trip_type"])
    cordon_freight = from_freight_start & trip_types.isin(settings.freight_cordon_trip_types)
    freight_without_trip_type = from_freight_start & (trip_types.isna() | (trip_types.astype(str).str.strip() == ""))
    cordon_car = first["activity_type"] == settings.cordon_activity_type
    without_activity = first["activity_type"].isna()

    departures = [
        CordonDeparture(GROUP_CAR if car else GROUP_FREIGHT, row.person, row.vehicle_id, row.dep_time,
                        float(row.departure_seconds), row.start_link, row.end_link, float(row.distance))
        for row, car in zip(first[cordon_car | cordon_freight].itertuples(index=False),
                            cordon_car[cordon_car | cordon_freight])
    ]
    counts = {
        "legs_read": int(legs_read),
        "emitting_network_legs": int(len(legs)),
        "vehicles": int(len(first)),
        "first_departures_by_class": {
            GROUP_CAR: int(cordon_car.sum()),
            GROUP_FREIGHT: int(cordon_freight.sum()),
            "first_freight_inside": int((from_freight_start & ~cordon_freight & ~freight_without_trip_type).sum()),
            "first_freight_without_trip_type": int(freight_without_trip_type.sum()),
            "first_other_activity": int((~cordon_car & ~from_freight_start & ~without_activity).sum()),
            "first_without_preceding_activity": int(without_activity.sum()),
        },
        "later_departures_after_cordon_activity_unchanged": later_from_cordon,
    }
    if counts["first_departures_by_class"]["first_freight_without_trip_type"]:
        logger.warning("%s %d freight first departures have no trip_type; they are treated as inside departures "
                       "(cold start kept)", _LOG_TAG, counts["first_departures_by_class"]["first_freight_without_trip_type"])
    for name in ("first_without_preceding_activity", "first_freight_without_trip_type"):
        share = counts["first_departures_by_class"][name] / max(1, len(first))
        if share > MAX_UNCLASSIFIED_SHARE:
            raise ValueError(f"{counts['first_departures_by_class'][name]} of {len(first)} first departures "
                             f"({100.0 * share:.1f}%) are {name}; the cordon departures cannot be told apart reliably "
                             "(wrong activity numbering or missing person attributes)")
    if counts["first_departures_by_class"]["first_without_preceding_activity"]:
        logger.warning("%s %d first departures have no preceding activity in output_activities; they are treated as "
                       "inside departures (cold start kept)", _LOG_TAG,
                       counts["first_departures_by_class"]["first_without_preceding_activity"])
    logger.info("%s %d of %d first departures start at the cordon (%d cars after '%s', %d freight %s); %d later "
                "departures after '%s' keep their cold start", _LOG_TAG, len(departures), len(first),
                counts["first_departures_by_class"][GROUP_CAR], settings.cordon_activity_type,
                counts["first_departures_by_class"][GROUP_FREIGHT], list(settings.freight_cordon_trip_types),
                later_from_cordon, settings.cordon_activity_type)
    return departures, counts


def read_routes(experienced_plans: str | Path, departures: Iterable[CordonDeparture]) -> tuple[dict, dict]:
    """The link routes of ``departures`` from the experienced plans, keyed by (person, dep_time, start link).

    A line scan (the file has one element per line, as MATSim writes it): the person id, the leg's
    ``dep_time`` and the ``<route type="links">`` line. Returns the routes and the count of keys
    that occur more than once (the first one is kept).
    """
    wanted = {(d.person, d.departure_time_text, d.start_link) for d in departures}
    wanted_legs = {(person, dep_time) for person, dep_time, _ in wanted}
    persons = {person for person, _, _ in wanted}
    routes: dict[tuple, Route] = {}
    duplicates = 0
    person = dep_time = None
    with gzip.open(experienced_plans, "rb") as reader:
        for line in reader:
            if b"<person id=" in line:
                match = _PERSON.search(line)
                person = match.group(1).decode("utf-8") if match else None
                dep_time = None
                continue
            if person not in persons:
                continue
            if b"<leg " in line:
                match = _LEG.search(line)
                dep_time = match.group(1).decode("utf-8") if match else None
            elif b'<route type="links"' in line:
                match = _ROUTE.search(line)
                if match is None:
                    if (person, dep_time) not in wanted_legs:
                        continue
                    raise ValueError(f"unreadable link route of person {person!r} in {experienced_plans}: "
                                     f"{line[:200]!r}")
                start, _end, travel, distance, ids = match.groups()
                key = (person, dep_time, start.decode("utf-8"))
                if key not in wanted:
                    continue
                if key in routes:
                    duplicates += 1
                    continue
                try:
                    travel_seconds = clock_seconds(travel.decode("utf-8")) if travel is not None else None
                except ValueError:
                    travel_seconds = None
                routes[key] = Route(tuple(ids.decode("utf-8").split()), float(distance), travel_seconds)
    return routes, {"routes_found": len(routes), "routes_wanted": len(wanted), "duplicate_route_keys": duplicates}


def cold_start_factors(table_paths: Mapping[str, str | Path], type_entries: Iterable[Mapping],
                       lookup_behavior: str) -> dict[str, dict]:
    """Per vehicle type: the factors of part 1 and part 2 of a class-13 cold start, per component.

    ``type_entries``: the pre-check entries (``type_id``, ``category``, ``technology``,
    ``size_class``, ``emissions_concept``, ``excluded``) of the types to price. Returns
    ``{type_id: {"part_1": {component: factor}, "part_2": {component: factor}, "levels": {level:
    components}}}`` with part 2 = factor(1-2km) - factor(0-1km). Raises ``ValueError`` when a
    component has no factor at any level (the tool would have stopped).
    """
    index = _table_keys.read_table_keys(table_paths, kinds=("cold_detailed", "cold_average"))
    answers_by_type = {}
    for entry in type_entries:
        keys = HbefaKeys(entry["category"], entry["technology"], entry["size_class"], entry["emissions_concept"])
        answers = {distance: _table_keys.resolve_components(
            index, "cold", keys, (FIRST_DEPARTURE_PARKING_CLASS, distance), lookup_behavior) for distance in (1, 2)}
        missing = sorted({name for by_component in answers.values() for name, answer in by_component.items()
                          if answer is None})
        if missing:
            raise ValueError(f"vehicle type {entry['type_id']!r}: no cold-start factor of class "
                             f"{FIRST_DEPARTURE_PARKING_CLASS} for {missing}; the tool cannot have run with these tables")
        answers_by_type[entry["type_id"]] = answers
    wanted = {(kind, key) for answers in answers_by_type.values() for by_component in answers.values()
              for _, kind, key in by_component.values()}
    values = _table_keys.read_cold_factors(table_paths, wanted)
    factors = {}
    for type_id, answers in answers_by_type.items():
        first = {name: values[(kind, key)][name] for name, (_, kind, key) in answers[1].items()}
        second = {name: values[(kind, key)][name] for name, (_, kind, key) in answers[2].items()}
        levels: dict[str, list] = {}
        for by_component in answers.values():
            for name, (level, _, _) in by_component.items():
                if name not in levels.setdefault(level, []):
                    levels[level].append(name)
        factors[type_id] = {"part_1": first, "part_2": {name: second[name] - first[name] for name in first},
                            "levels": {level: sorted(names) for level, names in sorted(levels.items())}}
    return factors


def compute_subtraction(departures: Iterable[CordonDeparture], routes: Mapping[tuple, Route],
                        link_lengths: Mapping[str, float], vehicle_types: Mapping[str, str],
                        type_entries: Mapping[str, Mapping], factors: Mapping[str, dict], sample_size: float,
                        day_end_seconds: float = _vehicle_km.DAY_END_SECONDS) -> dict:
    """What the tool emitted for the cordon departures, scaled by ``1 / sample_size`` like its outputs.

    Returns ``{"per_vehicle_type": {(type, component): value}, "per_link": {(link, component): value},
    "before_day_end": {component: value}, "by_group": {group: {component: value}}, "counts": {...}}``
    in the tool's units (grams for mass components). ``per_link`` and ``before_day_end`` hold only
    the parts emitted before ``day_end_seconds``. Raises ``ValueError`` for a cordon vehicle without
    a type, a route link not in the network, or more than ``MAX_MISSING_ROUTE_SHARE`` of the
    departures without a route.
    """
    if not 0.0 < sample_size <= 1.0:
        raise ValueError(f"sample size {sample_size!r} must lie in (0, 1]")
    scale = 1.0 / sample_size
    per_type: dict[tuple, float] = {}
    per_link: dict[tuple, float] = {}
    before: dict[str, float] = {}
    by_group: dict[str, dict] = {}
    counts = {"cordon_departures": 0, "excluded_type_departures": 0, "departures_by_group": {},
              "with_second_part": 0, "first_part_after_day_end": 0, "second_part_after_day_end": 0,
              "missing_routes": 0, "missing_route_second_parts_on_start_link": 0, "route_length_mismatches": 0,
              "route_end_mismatches": 0, "second_part_on_start_link": 0, "second_parts_without_travel_time": 0,
              "departures_by_type": {}}

    def add(type_id, group, link, time_seconds, part):
        for component, factor in part.items():
            if factor == 0.0:
                # Nothing to take: the tool may not even write a row for it (e.g. SO2, Pb with zero factors).
                continue
            value = factor * scale
            per_type[(type_id, component)] = per_type.get((type_id, component), 0.0) + value
            group_values = by_group.setdefault(group, {})
            group_values[component] = group_values.get(component, 0.0) + value
            if time_seconds < day_end_seconds:
                per_link[(link, component)] = per_link.get((link, component), 0.0) + value
                before[component] = before.get(component, 0.0) + value

    def length(link):
        try:
            return link_lengths[link]
        except KeyError:
            raise ValueError(f"link {link!r} of a cordon route is not in the network of the emissions view") from None

    for departure in departures:
        counts["cordon_departures"] += 1
        type_id = vehicle_types.get(departure.vehicle_id)
        if type_id is None:
            raise ValueError(f"cordon vehicle {departure.vehicle_id!r} (person {departure.person!r}) is in no "
                             "vehicles file of the emissions view; its cold start cannot be priced")
        entry = type_entries.get(type_id)
        if entry is None:
            raise ValueError(f"vehicle type {type_id!r} of cordon vehicle {departure.vehicle_id!r} is not in the "
                             "lookup pre-check of the inputs stage")
        if entry["excluded"]:
            counts["excluded_type_departures"] += 1
            continue
        counts["departures_by_group"][departure.group] = counts["departures_by_group"].get(departure.group, 0) + 1
        counts["departures_by_type"][type_id] = counts["departures_by_type"].get(type_id, 0) + 1
        type_factors = factors[type_id]
        start_length = length(departure.start_link)
        add(type_id, departure.group, departure.start_link, departure.departure_seconds, type_factors["part_1"])
        if departure.departure_seconds >= day_end_seconds:
            counts["first_part_after_day_end"] += 1

        route = routes.get((departure.person, departure.departure_time_text, departure.start_link))
        if route is None:
            counts["missing_routes"] += 1
        else:
            links = route.link_ids
            ends_match = bool(links) and links[0] == departure.start_link and links[-1] == departure.end_link
            # output_legs writes the distance cut to whole metres (measured: at most 0.99997 m below the route's);
            # the route's own link sum must match too.
            length_matches = (
                abs(route.distance_meters - departure.leg_distance_meters) <= ROUTE_LENGTH_TOLERANCE_METERS
                and abs(sum(length(link) for link in links[1:]) - route.distance_meters) <= ROUTE_LENGTH_TOLERANCE_METERS)
            counts["route_end_mismatches"] += not ends_match
            counts["route_length_mismatches"] += ends_match and not length_matches
            if not (ends_match and length_matches):
                route = None
        if route is None:
            # MATSim's leg distance counts the links after the start link and the end link; the tool counts the
            # links left (start link, not the end link). Without a route that belongs to the leg the link of
            # part 2 is unknown: it is put on the start link, at the departure, and counted.
            left_meters = start_length + departure.leg_distance_meters - length(departure.end_link)
            if left_meters / 1000.0 > SECOND_PART_THRESHOLD_METERS / 1000.0:
                counts["missing_route_second_parts_on_start_link"] += 1
                counts["with_second_part"] += 1
                if departure.departure_seconds >= day_end_seconds:
                    counts["second_part_after_day_end"] += 1
                add(type_id, departure.group, departure.start_link, departure.departure_seconds,
                    type_factors["part_2"])
            continue
        accumulated = 0.0
        # The contrib compares accumulated / 1000 > 1.0 (ColdEmissionHandler); the same arithmetic here.
        for position, link in enumerate(links[:-1]):
            accumulated += length(link)
            if accumulated / 1000.0 > SECOND_PART_THRESHOLD_METERS / 1000.0:
                driven = accumulated - start_length
                fraction = min(1.0, driven / route.distance_meters) if route.distance_meters > 0 else 0.0
                if route.travel_seconds is None:
                    # No travel time in the route: the crossing is put at the departure (counted).
                    counts["second_parts_without_travel_time"] += 1
                crossing = departure.departure_seconds + (route.travel_seconds or 0.0) * fraction
                counts["with_second_part"] += 1
                counts["second_part_on_start_link"] += position == 0
                if crossing >= day_end_seconds:
                    counts["second_part_after_day_end"] += 1
                add(type_id, departure.group, link, crossing, type_factors["part_2"])
                break

    priced = counts["cordon_departures"] - counts["excluded_type_departures"]
    missing_share = counts["missing_routes"] / priced if priced else 0.0
    counts["missing_route_share"] = missing_share
    if missing_share > MAX_MISSING_ROUTE_SHARE:
        raise ValueError(f"{counts['missing_routes']} of {priced} cordon departures ({100.0 * missing_share:.1f}%) have "
                         "no link route in the experienced plans (matched by person, dep_time and start link); the "
                         "per-link placement would be guessed for too many of them")
    if counts["missing_routes"]:
        logger.warning("%s %d of %d cordon departures (%.2f%%) have no route; part 1 on the start link as always, "
                       "part 2 (%d) on the start link too", _LOG_TAG, counts["missing_routes"], priced,
                       100.0 * missing_share, counts["missing_route_second_parts_on_start_link"])
    mismatch_share = (counts["route_length_mismatches"] + counts["route_end_mismatches"]) / priced if priced else 0.0
    if mismatch_share > MAX_MISSING_ROUTE_SHARE:
        raise ValueError(f"{counts['route_length_mismatches']} routes differ from their leg distance and "
                         f"{counts['route_end_mismatches']} do not run from start to end link, of {priced} cordon "
                         "departures; the routes do not belong to these legs, so part 2 would land on wrong links")
    if counts["route_length_mismatches"] or counts["route_end_mismatches"]:
        logger.warning("%s %d routes differ from their leg distance by more than %.0f m, %d do not run from the leg's "
                       "start to its end link", _LOG_TAG, counts["route_length_mismatches"],
                       ROUTE_LENGTH_TOLERANCE_METERS, counts["route_end_mismatches"])
    return {"per_vehicle_type": per_type, "per_link": per_link, "before_day_end": before, "by_group": by_group,
            "counts": counts}


def correct_per_vehicle_type(grams: Mapping[tuple, float], subtraction: Mapping[tuple, float]) -> dict[tuple, float]:
    """The per-vehicle-type values minus the subtraction; raises where more is taken than the tool wrote.

    A (type, component) the subtraction names but the tool's file lacks, or a value pushed below
    ``min(original, 0)`` beyond float rounding, means the replay and the tool disagree.
    """
    corrected = dict(grams)
    for key, value in subtraction.items():
        if key not in corrected:
            raise ValueError(f"the cordon correction prices {key} but the tool's per-vehicle-type file has no such row")
        original = corrected[key]
        corrected[key] = original - value
        if corrected[key] < min(original, 0.0) - max(1e-6, 1e-9 * abs(original)):
            raise ValueError(f"the cordon correction takes {value:.6g} from {key}, but the tool wrote only "
                             f"{original:.6g}; the replay of the cold start differs from the tool")
    return corrected


def correct_day_total(kilograms: Mapping[str, float], subtraction: Mapping[str, float]) -> dict[str, float]:
    """The tool's before-24:00 totals (tool unit / 1000) minus the before-24:00 subtraction (tool unit).

    The tool writes this file with four significant digits, so the check allows that rounding.
    """
    corrected = dict(kilograms)
    for component, value in subtraction.items():
        if component not in corrected:
            raise ValueError(f"the cordon correction prices {component} but the tool's total file has no such row")
        original = corrected[component]
        corrected[component] = original - value / 1000.0
        if corrected[component] < min(original, 0.0) - max(1e-6, 1e-3 * abs(original)):
            raise ValueError(f"the cordon correction takes {value / 1000.0:.6g} from the day total of {component}, "
                             f"which is only {original:.6g}; the replay of the cold start differs from the tool")
    return corrected


def write_corrected_per_link(source: str | Path, target: str | Path, subtraction: Mapping[tuple, float],
                             max_negative_share: float) -> dict:
    """Copy the tool's per-link file with the subtraction applied; untouched cells keep their text.

    A changed cell is rounded to the tool's precision (``TOOL_PER_LINK_DECIMALS``); residues that round to
    zero are counted per component (``residues_rounded_to_zero``). Negative values beyond that rounding
    (HBEFA's negative cold-start excess) are kept.

    Raises ``ValueError`` for a link or component the subtraction names but the file lacks, and
    through :func:`braunschweig.emissions.totals.check_negative_link_values` when the corrected
    file holds more negative value than allowed. Returns per component the subtracted sum, the
    links changed and the negative-value counts of the corrected file.
    """
    by_link: dict[str, dict] = {}
    for (link, component), value in subtraction.items():
        by_link.setdefault(link, {})[component] = value
    with Path(source).open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows = list(reader)
    column = {name: index for index, name in enumerate(header)}
    components = sorted({component for _, component in subtraction})
    absent = [name for name in components if name not in column]
    if absent:
        raise ValueError(f"{source} lacks the columns {absent} that the cordon correction prices")
    seen_links = set()
    subtracted = dict.fromkeys(components, 0.0)
    changed_links = dict.fromkeys(components, 0)
    residues_to_zero = dict.fromkeys(components, 0)
    for row in rows:
        values = by_link.get(row[0])
        if values is None:
            continue
        seen_links.add(row[0])
        for component, value in values.items():
            index = column[component]
            exact = float(row[index]) - value
            rounded = round(exact, TOOL_PER_LINK_DECIMALS) + 0.0  # + 0.0 turns -0.0 into 0.0
            residues_to_zero[component] += exact != 0.0 and rounded == 0.0
            row[index] = repr(rounded)
            subtracted[component] += value
            changed_links[component] += 1
    missing = sorted(set(by_link) - seen_links)
    if missing:
        raise ValueError(f"{len(missing)} links of cordon cold starts are not in {source} (e.g. {missing[:5]}); the "
                         "tool emitted nothing there, so the replay differs from the tool")
    report = {}
    for name in header[1:]:
        index = column[name]
        numbers = [float(row[index]) for row in rows]
        negatives = [number for number in numbers if number < 0]
        report[name] = _totals.check_negative_link_values(
            str(target), name, len(negatives), sum(negatives), sum(numbers), max_negative_share)
        report[name]["subtracted"] = subtracted.get(name, 0.0)
        report[name]["links_changed"] = changed_links.get(name, 0)
        report[name]["residues_rounded_to_zero"] = residues_to_zero.get(name, 0)
    with Path(target).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    return report


def write_per_vehicle_type(target: str | Path, grams: Mapping[tuple, float]) -> None:
    """Write ``{(type, component): value}`` in the tool's per-vehicle-type layout."""
    with Path(target).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["vehicleType", "pollutant", "value"])
        for (type_id, component), value in grams.items():
            writer.writerow([type_id, component, repr(float(value))])


def check_tables_unchanged(tables: Mapping[str, Mapping]) -> None:
    """Raise when a cold table on disk is not the file the tool ran with (``sha256`` of the inputs stage)."""
    for kind in ("cold_detailed", "cold_average"):
        entry = tables[kind]
        digest = hashlib.sha256()
        with Path(entry["path"]).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        if digest.hexdigest() != entry["sha256"]:
            raise ValueError(f"HBEFA table '{kind}' ({entry['path']}) has changed since the tool ran with it (sha256 "
                             f"{digest.hexdigest()[:12]}, recorded {entry['sha256'][:12]}); the cordon cold starts "
                             "would be priced with other factors than the tool used")
