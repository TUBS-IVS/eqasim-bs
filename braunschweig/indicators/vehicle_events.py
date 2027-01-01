"""Reconcile one iteration of MATSim car events with the C1 household inventory."""
from __future__ import annotations

import gzip
import logging
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, fields
from operator import attrgetter
from pathlib import Path
from xml.parsers import expat

import pandas as pd

from braunschweig.emissions.vehicle_km import DAY_END_SECONDS
from braunschweig.emissions.vehicle_types import FLEET_TYPE_PREFIX
from braunschweig.indicators import archive_tables, groups

logger = logging.getLogger(__name__)

#: Household attribute of ``output_households.xml.gz`` (Boolean true, absent otherwise): the Java coordinator found no
#: lawful car use for the whole day, so every member drives an own ``default_car`` (``<person>:car`` or
#: ``<person>:routing``) instead of a household car, licence or not (#846).
UNRESOLVED_ATTRIBUTE = "householdCarsUnresolved"
#: Mode of the ways beyond the border of the simulated area, which the scenario cut leaves in a day.
OUTSIDE_MODE = "outside"
HOME = "home"
#: ASSUMPTION: largest share of the resident drivers whom MATSim may give up with a household car, or who may wait for
#: such a car in vain. Above it the run is refused, because the car use of the others is no longer that of their plans.
#: The full run prod100_cold_20261205 gave up 120 residents in any mode, against 384,960 households with a car trip
#: (0.03 %).
MAX_LOST_DRIVER_SHARE = 0.001


@dataclass
class CarExecution:
    """One row per car traffic interval, in entry order. All distances are unscaled."""

    legs: pd.DataFrame
    summary: dict


def _inventory(path):
    members, cars, counts, unresolved = {}, {}, {}, set()
    with gzip.open(path, "rb") as source:
        for _, household in ET.iterparse(source):
            if household.tag.split("}")[-1] != "household":
                continue
            hid = household.attrib["id"]
            count = household.find("./{*}attributes/{*}attribute[@name='householdVehicleCountV1']")
            refs = household.findall("./{*}vehicles/{*}vehicleDefinitionId")
            mark = household.find(f"./{{*}}attributes/{{*}}attribute[@name='{UNRESOLVED_ATTRIBUTE}']")
            if mark is not None:
                if mark.get("class") != "java.lang.Boolean" or (mark.text or "").strip() != "true":
                    raise ValueError(f"household {hid}: {UNRESOLVED_ATTRIBUTE} must be the Boolean true or absent")
                if count is None:
                    raise ValueError(f"household {hid}: {UNRESOLVED_ATTRIBUTE} without household cars inventory")
                unresolved.add(hid)
            if count is None and not refs:  # External households and legacy archives.
                household.clear()
                continue
            if (count is None or count.get("class") != "java.lang.Integer"
                    or not (count.text or "").strip().isdigit() or int(count.text) != len(refs)):
                raise ValueError(f"household {hid}: householdVehicleCountV1 disagrees with {len(refs)} cars")
            if hid in counts:
                raise ValueError(f"duplicate household {hid}")
            counts[hid] = len(refs)
            for index, elements in ((members, household.findall("./{*}members/{*}personId")), (cars, refs)):
                for element in elements:
                    key = element.attrib["refId"]
                    if key in index:
                        raise ValueError(f"duplicate {key} in households {index[key]} and {hid}")
                    index[key] = hid
            household.clear()
    return members, cars, counts, unresolved


def unresolved_household_ids(path) -> set:
    """The ids of the households of ``output_households.xml.gz`` that carry ``householdCarsUnresolved``."""
    return _inventory(path)[3]


def _drivers(archive, members):
    columns = ["person", "householdId", "age", "hasLicense", "carAvailability", "subpopulation"]
    persons = pd.read_csv(archive / archive_tables.PERSONS_FILE, sep=";", usecols=columns,
                          dtype=str, keep_default_na=False).set_index("person", verify_integrity=True)
    residents = persons[groups.resident_mask(persons)]
    if residents["householdId"].to_dict() != members:
        raise ValueError("C1 household membership disagrees with resident persons in output_persons")
    eligible = (residents["hasLicense"].eq("yes") & residents["carAvailability"].isin(["some", "all"])
                & (pd.to_numeric(residents["age"]) >= 18))
    return set(persons.index), set(residents.index[eligible])


def _link_lengths(archive):
    lengths = {}
    with gzip.open(archive / "output_network.xml.gz", "rb") as source:
        for _, element in ET.iterparse(source):
            if element.tag.split("}")[-1] == "link":
                length = float(element.attrib["length"])
                if not math.isfinite(length) or length < 0:
                    raise ValueError(f"invalid length for link {element.attrib['id']}")
                lengths[element.attrib["id"]] = length
            element.clear()
    return lengths


@dataclass(slots=True)
class _Leg:
    entry_event: int
    person: str
    vehicle_id: str
    type_id: str
    resident: bool
    start_link: str
    end_link: str
    enter_s: float
    standstill_s: float | None
    exit_s: float | None = None
    meters: float = 0.0
    meters_after_day_end: float = 0.0


def _follow_up(unresolved_uses, lost) -> tuple[dict, set]:
    """The cars whose driver got lost with that driver, and the drivers who waited for one of them in vain.

    ``unresolved_uses`` are the planned uses of household cars that did not happen, as (event, car, person, reason), per
    car in the planned order. MATSim gives up a person who does not finish the day (``stuckAndAbort``), for example one
    who misses the last bus. If that person had a household car, it stays where it is, and later uses of it fail as well.
    Anything else is an error of the hand-over.
    """
    cars, waiting = {}, set()
    for order, car, person, reason in unresolved_uses:
        if car in cars:
            if person != cars[car]:  # the lost driver may have had more drives to do
                waiting.add(person)
        elif person in lost and reason in ("notRequested", "notParked"):
            cars[car] = person
        else:
            raise ValueError(f"event {order}: unresolved household vehicle {car} for {person}: {reason}")
    return cars, waiting


def _car_legs(archive, members, cars, persons, eligible, unresolved, types, max_lost_driver_share):
    lengths = _link_lengths(archive)

    # Keep one mutable row per traffic interval, never the individual link events.
    rows = []
    active, parked, drivers = {}, {}, {}
    departures, arrivals = {}, {}
    order = 0
    # Cars that left the area with their driver, and the place where the driver last came back in (None: not yet). As in
    # the Java class CarLocation, a car goes along when the way outside starts at the place its driver parked it for.
    # A place is the facility of an activity: the link alone does not tell a workplace from a border point beside it.
    last_car, outside, stands, car_place = {}, {}, {}, {}
    parking, coming_in, handed = {}, {}, {}
    lost, lost_in_traffic, unresolved_uses, open_cars = set(), set(), [], set()
    counts = {"ready_requests": 0, "delayed_requests": 0, "resource_wait_s": 0.0, "entries_from_outside": 0,
              "entries_from_outside_elsewhere": 0}

    def event(tag, attrs):
        nonlocal order
        if tag != "event":
            return
        order += 1
        kind = attrs["type"]
        if kind == "entered link":
            vehicle = attrs["vehicle"]
            if vehicle not in types:
                return  # Transit, freight and other network modes.
            if vehicle not in active:
                raise ValueError(f"event {order}: {vehicle} entered a link without a driver")
            leg = active[vehicle]
            link = attrs["link"]
            if link not in lengths:
                raise ValueError(f"event {order}: unknown link {link} for {vehicle}")
            time = float(attrs["time"])
            if not math.isfinite(time) or time < leg.enter_s:
                raise ValueError(f"event {order}: invalid link entry time {time} for {vehicle}")
            leg.end_link = link
            leg.meters += lengths[link]
            if time >= DAY_END_SECONDS:
                leg.meters_after_day_end += lengths[link]
            return
        if kind == "householdVehicleOpen" or attrs.get("reason") == "afterHorizon":
            open_cars.add(attrs["vehicle"])
            return
        if kind == "householdVehicleUnresolved":
            unresolved_uses.append((order, attrs["vehicle"], attrs["person"], attrs["reason"]))
            return
        if kind == "householdVehicleReady":
            wait = float(attrs["resourceWait"])
            if (attrs["vehicle"] not in cars or members.get(attrs["person"]) != cars[attrs["vehicle"]]
                    or not math.isfinite(wait) or wait < 0
                    or not math.isclose(float(attrs["time"]) - float(attrs["requestTime"]), wait, abs_tol=1e-6)):
                raise ValueError(f"event {order}: invalid household vehicle wait for {attrs['vehicle']}")
            counts["ready_requests"] += 1
            counts["delayed_requests"] += int(wait > 0)
            counts["resource_wait_s"] += wait
            handed[attrs["person"]] = attrs["vehicle"]
            return
        if kind in ("actstart", "actend"):
            person = attrs["person"]
            if person in members and not attrs["actType"].endswith("interaction"):
                stands[person] = place = attrs.get("facility", attrs["link"])
                if kind == "actstart":
                    if person in parking:  # a car that is home waits for the next driver
                        car_place[parking.pop(person)] = None if attrs["actType"] == HOME else place
                    if person in coming_in:
                        outside[coming_in.pop(person)] = place
            return
        if kind not in ("departure", "arrival", "stuckAndAbort", "vehicle enters traffic", "vehicle leaves traffic"):
            return
        person = attrs["person"]
        resident = person in members
        if kind == "stuckAndAbort":
            if resident:
                lost.add(person)
                if person in drivers:
                    lost_in_traffic.add(person)
            return
        if kind in ("departure", "arrival"):
            if resident and attrs.get("legMode") == OUTSIDE_MODE:
                car = last_car.get(person)
                if car not in parked or parked[car].person != person:
                    return  # another member has driven the car since
                if kind == "arrival":
                    if car in outside:
                        coming_in[person] = car
                elif car in outside or car_place.get(car) == stands[person]:
                    outside[car] = None
                return
            if not resident or attrs.get("legMode") != "car":
                return
            if kind == "departure":
                if person in departures or person in drivers or person in arrivals:
                    raise ValueError(f"event {order}: overlapping car departures for {person}")
                departures[person] = attrs["link"]
            elif arrivals.pop(person, None) != attrs["link"]:
                raise ValueError(f"event {order}: {person} arrived without a matching car exit on {attrs['link']}")
            return
        vehicle = attrs["vehicle"]
        if attrs["networkMode"] != "car" and vehicle not in types:
            return
        link, time = attrs["link"], float(attrs["time"])
        where = f"event {order}: {person} / {vehicle} on link {link}"
        if vehicle not in types or attrs["networkMode"] != "car" or person not in persons:
            raise ValueError(f"{where}: unknown car or driver, or wrong network mode")
        if link not in lengths or not math.isfinite(time):
            raise ValueError(f"{where}: invalid link or traffic time")
        if kind == "vehicle enters traffic":
            if vehicle in active or person in drivers:
                raise ValueError(f"{where}: overlapping use")
            # A marked household has no lawful car use for the day: each member drives the own routing car, so
            # neither the default_car refusal nor the licence check applies, and no household car may move.
            marked = members.get(person) in unresolved
            if marked:
                if types[vehicle] != "default_car" or vehicle not in (f"{person}:car", f"{person}:routing"):
                    raise ValueError(f"{where}: member of an unresolved household not on the own default_car")
            elif resident and types[vehicle] == "default_car":
                raise ValueError(f"{where}: resident using default_car")
            if not marked and members.get(person) != cars.get(vehicle):
                raise ValueError(f"{where}: unauthorized household loan")
            if resident and not marked and person not in eligible:
                raise ValueError(f"{where}: ineligible resident driver")
            if resident and departures.pop(person, None) != link:
                raise ValueError(f"{where}: missing or mismatched departure")
            previous = parked.get(vehicle)
            entered = (outside.get(vehicle) is not None and previous.person == person
                       and outside[vehicle] == stands.get(person))
            # The routing cars of a marked household follow no hand-over, so they may start where they were not left.
            if previous and ((resident and not marked and not entered
                              and (previous.end_link != link or vehicle in outside))
                             or previous.exit_s > time):
                raise ValueError(f"{where}: last exit by {previous.person} on link {previous.end_link} at {previous.exit_s}")
            counts["entries_from_outside"] += int(entered)
            counts["entries_from_outside_elsewhere"] += int(entered and previous.end_link != link)
            outside.pop(vehicle, None)
            handed.pop(person, None)
            leg = _Leg(order, person, vehicle, types[vehicle], resident, link, link, time,
                       time - previous.exit_s if previous and not entered else None)
            active[vehicle] = leg
            drivers[person] = vehicle
            rows.append(leg)
        else:
            leg = active.pop(vehicle, None)
            if not leg or leg.person != person or leg.end_link != link or time < leg.enter_s:
                raise ValueError(f"{where}: unmatched traffic exit")
            leg.exit_s = time
            parked[vehicle] = leg
            last_car[person] = vehicle
            if resident:
                parking[person] = vehicle
            del drivers[person]
            if resident:
                arrivals[person] = link

    parser = expat.ParserCreate()
    parser.StartElementHandler = event
    with gzip.open(archive / "output_events.xml.gz", "rb") as source:
        parser.ParseFile(source)
    lost_cars, waiting = _follow_up(unresolved_uses, lost)
    # The simulation can end between the hand-over of a car, or the departure with a routing car, and the traffic.
    lost_in_traffic |= {person for person in departures
                        if person in lost and (person in handed or members[person] in unresolved)}
    affected = lost_in_traffic | waiting | set(lost_cars.values())
    drove = {leg.person for leg in rows if leg.resident} | waiting | lost_in_traffic
    counts.update(open_reservations=len(open_cars), cars_of_lost_drivers=len(lost_cars),
                  drivers_waiting_for_a_lost_one=len(waiting), drivers_lost_in_traffic=len(lost_in_traffic),
                  lost_driver_share=len(affected) / len(drove) if drove else 0.0)
    if affected:
        message = (f"[vehicle_events] MATSim gave up {len(affected)} of {len(drove)} resident drivers "
                   f"({100.0 * counts['lost_driver_share']:.3f} %) with a household car or left them waiting for one: in "
                   f"traffic {len(lost_in_traffic)}, household cars left somewhere {len(lost_cars)}, waiting in vain "
                   f"{len(waiting)}; limit {max_lost_driver_share}")
        if counts["lost_driver_share"] > max_lost_driver_share:
            raise ValueError(message)
        logger.warning(message)
    departures = {person: link for person, link in departures.items() if person not in waiting | lost_in_traffic}
    drivers = {person: car for person, car in drivers.items() if person not in lost_in_traffic}
    for label, pending in (("departure", departures), ("traffic", drivers), ("arrival", arrivals)):
        if pending:
            raise ValueError(f"unfinished {label} for {len(pending)} drivers, e.g. {next(iter(pending.items()))}")
    columns = [field.name for field in fields(_Leg)]
    legs = pd.DataFrame.from_records(map(attrgetter(*columns), rows), columns=columns).astype({"resident": bool})
    return legs, counts


def reconcile_c1_events(archive: str | Path, *, fleet=None, allow_legacy=False,
                        max_lost_driver_share=MAX_LOST_DRIVER_SHARE) -> CarExecution | None:
    """Audit the final iteration of a run archive, independently of emissions generation.

    The indicator stage also accepts old archives without C1 household records. Direct
    callers require C1 by default. Standstill runs from traffic exit to the next entry
    of the same vehicle. It is missing for the first use and for a car that comes back into
    the area from outside, and does not measure waiting. A car may only start where it was
    left or, after leaving the area with its driver, where that driver came back in
    (``entries_from_outside`` in the summary counts these, ``entries_from_outside_elsewhere``
    those on another link than the exit). ``exit_s`` is missing for a drive that MATSim gave up
    in traffic. What follows from persons whom MATSim gave up is counted (``_follow_up``) and
    refused above ``max_lost_driver_share`` of the resident drivers. Every other use that did
    not happen is refused.
    """
    archive = Path(archive)
    path = archive / "output_households.xml.gz"
    members, cars, counts, unresolved = _inventory(path) if path.exists() else ({}, {}, {}, set())
    if not counts:
        config = archive / "output_config.xml"
        if allow_legacy and (not config.exists() or ET.parse(config).find(
                ".//module[@name='braunschweigHouseholdVehicles']") is None):
            return None
        raise ValueError(f"Missing C1 inventory in {path} (householdVehicleCountV1)")
    persons, eligible = _drivers(archive, members)
    if fleet is None:
        fleet = archive_tables.read_vehicle_fleet(archive)
    fleet = fleet.set_index("vehicle_id", verify_integrity=True)
    types = fleet.loc[fleet.network_mode == "car", "type_id"].to_dict()
    for vehicle in cars:
        if vehicle not in types or not types[vehicle].startswith(FLEET_TYPE_PREFIX):
            raise ValueError(f"household {cars[vehicle]}: unknown or placeholder car {vehicle}")
    incomplete = fleet.index.isin(cars) & (fleet.hbefa_technology.eq("") | fleet.hbefa_concept.eq(""))
    if incomplete.any():
        raise ValueError(f"incomplete HBEFA technology or concept for {fleet.index[incomplete][:5].tolist()}")
    logger.log(logging.WARNING if unresolved else logging.INFO,
               "[vehicle_events] household cars: resolved %d/%d households (%.3f%%), unresolved on routing cars %d "
               "(%.3f%%)", len(counts) - len(unresolved), len(counts), 100.0 * (1 - len(unresolved) / len(counts)),
               len(unresolved), 100.0 * len(unresolved) / len(counts))
    legs, event_counts = _car_legs(archive, members, cars, persons, eligible, unresolved, types,
                                   max_lost_driver_share)
    legs["hbefa_technology"] = legs.vehicle_id.map(fleet.hbefa_technology)
    legs["hbefa_concept"] = legs.vehicle_id.map(fleet.hbefa_concept)
    resident = legs.loc[legs.resident]
    external = legs.loc[~legs.resident]
    # Household cars only: the routing cars of unresolved households are no stock.
    on_stock = resident.loc[resident.vehicle_id.isin(cars)]
    per_car = on_stock.groupby("vehicle_id").person.nunique()
    total = legs.meters.sum()
    return CarExecution(legs, {
        **event_counts,
        "stock": len(cars), "cars_used": len(per_car), "unused_cars": len(cars) - len(per_car),
        "eligible_non_drivers": len(eligible - set(resident.person)),
        "unresolved_households": len(unresolved),
        "drivers_per_car": per_car.reindex(list(cars), fill_value=0).value_counts().to_dict(),
        "one_car_households_multiple_drivers": sum(counts[cars[v]] == 1 for v in per_car[per_car > 1].index),
        "drivers_using_multiple_cars": int((resident.groupby("person").vehicle_id.nunique() > 1).sum()),
        "resident_meters_by_type": resident.groupby("type_id").meters.sum().to_dict(),
        "external_meters_by_type": external.groupby("type_id").meters.sum().to_dict(),
        "default_car_distance_share": legs.loc[legs.type_id == "default_car", "meters"].sum() / total if total else None,
    })
