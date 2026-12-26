"""One streaming pass over ``output_events`` for the event-based transport-system indicators.

* **TS06** road vehicle-km per zone by the relation of each vehicle trip to THAT zone. A vehicle
  trip is one traffic interval of a road vehicle ('vehicle enters traffic' to 'vehicle leaves
  traffic'), of every road vehicle of the archive whose network mode is in ``ROAD_NETWORK_MODES``
  (residents, cordon agents and freight alike; transit vehicles are left out, they are TS02/TS04).
  Its metres are the lengths of the links it enters (MATSim's leg-distance convention: the
  departure link is not counted, the arrival link is). A link belongs to the zone of its first
  vertex (``link_zones``, as TS01). Per zone Z of every zone system, the metres on the links of Z
  are classed ``internal`` (both trip ends in Z), ``start_end`` (exactly one end in Z) or
  ``through`` (neither end in Z), and scaled by 1 / sample size.

  Where a trip end lies (``ENDPOINT_RULES``):

  - ``outside_activity``: the activity before the trip (for the start) or after it (for the end)
    is the eqasim cordon activity ``outside`` (``OUTSIDE_ACTIVITY_TYPE``). Its link is where the
    plan was cut at the model border, not where the trip begins or ends, so the end lies outside
    every zone. Stage activities (type ending in ``interaction``) are skipped: the adjacent
    activity is the nearest non-stage activity.
  - ``freight_trimmed``: a freight agent ``freight_<category>_<n>`` whose plan the extraction tool
    trimmed at the extraction polygon (``docs/features/freight.md``): incoming trips at their
    start, outgoing at their end, transit at both. The real end lies outside the polygon, hence
    outside the municipality union and every zone in it. The category is used for nothing else.
  - ``geometric`` (the primary rule): every other end lies in the zone of its link (a link outside
    the municipality union is outside every zone, never the cordon buffer).
  - ``end_activity_missing``: a trip whose driver starts no further activity before the events end
    (stuck agents) is placed by its last link, as ``geometric``; counted and warned.

  The sum of the three relations of a zone is the zone's vehicle-km from the events. It is set
  against TS01 (``vol_car`` / ``vol_truck`` of ``output_links``) in a **conservation check**: it
  shows that no kilometre was lost or invented, it cannot show that an end was classed wrongly (a
  misclassified trip keeps its kilometres).

* **TS04** transit occupancy per transit mode, study area: passenger-km over capacity-km offered.
  The archives of this model simulate public transport with eqasim's schedule-based transit engine,
  not with vehicles in the QSim: no transit vehicle enters a link and nobody enters a transit
  vehicle. Every passenger ride is one ``pt_transit`` event (eqasim ``PublicTransitEvent``) with its
  line, route and in-vehicle ``travelDistance`` (metres); its mode is the ``transportMode`` of that
  route in the schedule. Passenger-km per mode = the sum of ``travelDistance``, scaled by 1 / sample
  size (passengers are a sample). Capacity-km offered per mode, from the schedule alone: for every
  departure, the length of its route's links times the capacity (seats + standing room of the type
  in ``output_transitVehicles``) of its vehicle; the schedule is complete whatever the sample, so
  they are not scaled. The next-day copies of the early departures are no supply of the day and left
  out by ``read_transit_schedule``; rides on them count, so one day of demand meets one day of supply. The engine places no capacity limit on the passengers, so a value above
  100 % is possible and means demand above the places offered, not crowding the model simulated.
  A boarding of a scheduled vehicle (QSim transit) raises: that source is not read here and the
  passenger-km would be missing.

Nothing here touches the strict C1 car reconciliation of ``vehicle_events``; that pass stays as it is.
"""
from __future__ import annotations

import gzip
import logging
import math
import re
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from xml.parsers import expat

import numpy as np
import pandas as pd

from braunschweig.emissions.vehicle_km import DAY_END_SECONDS
from braunschweig.indicators import zones as _zones

logger = logging.getLogger(__name__)
_LOG_TAG = "[indicators.traffic_events]"

ROAD_NETWORK_MODES = ("car", "truck")
RELATIONS = ("internal", "start_end", "through")
#: eqasim's cordon activity: the plan was cut at the model border (``braunschweig.analysis.stuck_agents``).
OUTSIDE_ACTIVITY_TYPE = "outside"
#: Freight categories of ``braunschweig.freight.extraction.TRIP_CATEGORIES`` and which ends the
#: extraction tool trimmed at the extraction polygon: (start trimmed, end trimmed).
FREIGHT_TRIMMED_ENDS = {"internal": (False, False), "incoming": (True, False), "outgoing": (False, True),
                        "transit": (True, True)}
_FREIGHT_ID = re.compile(r"^freight_([a-z]+)_\d+$")
ENDPOINT_RULES = ("geometric", "outside_activity", "freight_trimmed", "end_activity_missing")
TS06_UNIT = "vehicle-km per average working day"
TS04_UNIT = "%"
#: Finalised link entries kept before they are added to the zone sums in one vectorised step.
_FLUSH_ENTRIES = 2_000_000


def freight_trimmed_ends(person: str) -> tuple:
    """(start trimmed, end trimmed) of a person; (False, False) for every non-freight agent.

    A ``freight_`` id whose category is unknown raises: its trimmed ends would be guessed.
    """
    if not person.startswith("freight_"):
        return False, False
    match = _FREIGHT_ID.match(person)
    if not match or match.group(1) not in FREIGHT_TRIMMED_ENDS:
        raise ValueError(f"freight agent id {person!r} does not name a category of {sorted(FREIGHT_TRIMMED_ENDS)} "
                         "(freight_<category>_<n>); its trimmed ends are unknown")
    return FREIGHT_TRIMMED_ENDS[match.group(1)]


@dataclass
class ZoneCodes:
    """Integer zone codes of every link per zone system; code 0 is outside the territory."""

    systems: list
    labels: list  # per system: array of zone ids, index = code (index 0 = UNASSIGNED)
    codes: np.ndarray  # (n_links, n_systems) int32


def zone_codes(link_zones: pd.DataFrame, zone_systems: list) -> ZoneCodes:
    labels, columns = [], []
    for system in zone_systems:
        values = link_zones[system].astype(str).to_numpy()
        names = np.array([_zones.UNASSIGNED] + sorted(set(values) - {_zones.UNASSIGNED}), dtype=object)
        lookup = {name: index for index, name in enumerate(names)}
        columns.append(np.fromiter((lookup[value] for value in values), dtype=np.int32, count=len(values)))
        labels.append(names)
    codes = np.column_stack(columns) if columns else np.zeros((len(link_zones), 0), dtype=np.int32)
    return ZoneCodes(list(zone_systems), labels, codes)


@dataclass(slots=True)
class _Interval:
    mode: int
    vehicle: str
    person: str
    start_link: int  # -1 = outside every zone
    start_rule: str
    links: list = field(default_factory=list)
    end_link: int = -1
    metres: float = 0.0


@dataclass
class EventScan:
    """Sums of one pass; every distance in metres and unscaled (sample)."""

    relation_metres: list | None  # per zone system: array (n_modes, n_codes, 3)
    ts06_counts: dict | None
    transit: pd.DataFrame | None  # per transit mode: passenger metres and pt_transit rides (sample)
    ts04_counts: dict | None


class _RelationSums:
    def __init__(self, codes: ZoneCodes, lengths: np.ndarray):
        self.codes, self.lengths = codes, lengths
        self.sums = [np.zeros((len(ROAD_NETWORK_MODES), len(labels), len(RELATIONS))) for labels in codes.labels]
        self.links, self.owner = array("i"), array("i")
        self.modes, self.starts, self.ends = array("i"), array("i"), array("i")

    def add(self, interval: _Interval) -> None:
        if not interval.links:
            return
        number = len(self.modes)
        self.modes.append(interval.mode)
        self.starts.append(interval.start_link)
        self.ends.append(interval.end_link)
        self.links.extend(interval.links)
        self.owner.extend([number] * len(interval.links))
        if len(self.links) >= _FLUSH_ENTRIES:
            self.flush()

    def _endpoint_codes(self, links: np.ndarray) -> np.ndarray:
        codes = self.codes.codes[np.where(links >= 0, links, 0)]
        codes[links < 0] = 0
        return codes

    def flush(self) -> None:
        if not len(self.links):
            return
        links = np.frombuffer(self.links, dtype=np.int32)
        owner = np.frombuffer(self.owner, dtype=np.int32)
        modes = np.frombuffer(self.modes, dtype=np.int32)[owner]
        starts = self._endpoint_codes(np.frombuffer(self.starts, dtype=np.int32))[owner]
        ends = self._endpoint_codes(np.frombuffer(self.ends, dtype=np.int32))[owner]
        metres = self.lengths[links]
        for index, labels in enumerate(self.codes.labels):
            zone = self.codes.codes[links, index]
            at_start, at_end = zone == starts[:, index], zone == ends[:, index]
            relation = np.where(at_start & at_end, 0, np.where(at_start | at_end, 1, 2))
            flat = (modes * len(labels) + zone) * len(RELATIONS) + relation
            self.sums[index] += np.bincount(flat, weights=metres, minlength=self.sums[index].size).reshape(
                self.sums[index].shape)
        self.links, self.owner = array("i"), array("i")
        self.modes, self.starts, self.ends = array("i"), array("i"), array("i")


def scan_events(events_path, link_ids: list, lengths: np.ndarray, *, persons: set, codes: ZoneCodes | None,
                scheduled_vehicles: set, route_modes: dict | None) -> EventScan:
    """Stream ``events_path`` once; TS06 sums when ``codes`` is given, TS04 sums when ``route_modes`` is.

    ``link_ids`` and ``lengths`` (metres) are aligned with the rows of ``codes.codes``.
    ``scheduled_vehicles`` are the vehicle ids of the schedule's departures: never a road vehicle of
    TS06, whatever network mode their type declares. ``route_modes`` maps ``(line_id, route_id)`` of
    the schedule to the route's transport mode.
    """
    link_index = {link: index for index, link in enumerate(link_ids)}
    lengths = np.asarray(lengths, dtype=float)
    length_of = lengths.tolist()
    study = (codes.codes[:, codes.systems.index("study_area")] if codes is not None
             else np.zeros(len(link_ids), dtype=np.int32)).tolist()
    mode_index = {mode: index for index, mode in enumerate(ROAD_NETWORK_MODES)}
    ts06, ts04 = codes is not None, route_modes is not None

    sums = _RelationSums(codes, lengths) if ts06 else None
    active: dict = {}  # road vehicle -> open interval
    pending: dict = {}  # driver -> intervals that left traffic, waiting for the next activity
    after_outside: set = set()  # persons whose last non-stage activity was the cordon activity
    other_modes: dict = {}  # vehicle -> network mode of road vehicles outside ROAD_NETWORK_MODES
    aborted: list = []  # intervals of vehicles MATSim removed as stuck ('vehicle aborts')
    c = {"intervals": [0, 0], "intervals_without_links": [0, 0], "metres": [0.0, 0.0],
         "metres_after_day_end": [0.0, 0.0], "metres_after_day_end_in_territory": [0.0, 0.0],
         "intervals_other_network_modes": {}, "intervals_unfinished": 0}
    endpoints = {rule: 0 for rule in ENDPOINT_RULES}
    rule_intervals = {rule: 0 for rule in ENDPOINT_RULES}
    rule_vehicles = {rule: set() for rule in ENDPOINT_RULES}
    vehicles = [set(), set()]

    transit_modes = sorted(set((route_modes or {}).values()))
    t_passenger = {mode: 0.0 for mode in transit_modes}
    t_rides = {mode: 0 for mode in transit_modes}
    t = {"scheduled_vehicle_boardings": 0, "scheduled_vehicle_link_entries": 0}
    order = 0

    def finish(interval: _Interval, end_rule: str) -> None:
        start_rule = interval.start_rule
        for rule in {start_rule, end_rule}:
            rule_intervals[rule] += 1
            rule_vehicles[rule].add(interval.vehicle)
        endpoints[start_rule] += 1
        endpoints[end_rule] += 1
        if end_rule in ("outside_activity", "freight_trimmed"):
            interval.end_link = -1
        sums.add(interval)

    def close_pending(person: str, activity_type: str | None) -> None:
        intervals = pending.pop(person, None)
        if not intervals:
            return
        for interval in intervals:
            if freight_trimmed_ends(person)[1]:
                rule = "freight_trimmed"
            elif activity_type is None:
                rule = "end_activity_missing"
            elif activity_type == OUTSIDE_ACTIVITY_TYPE:
                rule = "outside_activity"
            else:
                rule = "geometric"
            finish(interval, rule)

    def event(tag, attrs):
        nonlocal order
        if tag != "event":
            return
        order += 1
        kind = attrs["type"]
        if kind == "entered link":
            vehicle = attrs["vehicle"]
            if vehicle in scheduled_vehicles:
                t["scheduled_vehicle_link_entries"] += 1
                return
            if not ts06:
                return
            interval = active.get(vehicle)
            if interval is None:
                if vehicle in other_modes:
                    return
                raise ValueError(f"event {order}: vehicle {vehicle} entered link {attrs['link']} outside a traffic "
                                 "interval and is no transit vehicle")
            index = link_index.get(attrs["link"])
            if index is None:
                raise ValueError(f"event {order}: {vehicle} entered link {attrs['link']}, not in output_links")
            metres = length_of[index]
            interval.links.append(index)
            interval.metres += metres
            if float(attrs["time"]) >= DAY_END_SECONDS:
                c["metres_after_day_end"][interval.mode] += metres
                if study[index]:
                    c["metres_after_day_end_in_territory"][interval.mode] += metres
            return
        if kind == "left link":
            return
        if kind == "pt_transit":
            if ts04:
                mode = route_modes.get((attrs["line"], attrs["route"]))
                if mode is None:
                    raise ValueError(f"event {order}: pt_transit of {attrs['person']} on line {attrs['line']} route "
                                     f"{attrs['route']}, which the schedule does not hold")
                distance = float(attrs["travelDistance"])
                if not math.isfinite(distance) or distance < 0:
                    raise ValueError(f"event {order}: invalid pt_transit travelDistance {attrs['travelDistance']}")
                t_passenger[mode] += distance
                t_rides[mode] += 1
            return
        if kind == "PersonEntersVehicle":
            if attrs["vehicle"] in scheduled_vehicles and attrs["person"] in persons:
                t["scheduled_vehicle_boardings"] += 1
            return
        if not ts06:
            return
        if kind == "actend":
            if not attrs["actType"].endswith("interaction"):
                if attrs["actType"] == OUTSIDE_ACTIVITY_TYPE:
                    after_outside.add(attrs["person"])
                else:
                    after_outside.discard(attrs["person"])
            return
        if kind == "actstart":
            if not attrs["actType"].endswith("interaction"):
                close_pending(attrs["person"], attrs["actType"])
            return
        if kind == "vehicle aborts":
            interval = active.pop(attrs["vehicle"], None)
            if interval is not None:
                aborted.append(interval)
            return
        if kind not in ("vehicle enters traffic", "vehicle leaves traffic"):
            return
        vehicle = attrs["vehicle"]
        if vehicle in scheduled_vehicles:
            return
        mode = attrs.get("networkMode", "")
        if kind == "vehicle enters traffic":
            if mode not in mode_index:
                other_modes[vehicle] = mode
                c["intervals_other_network_modes"][mode] = c["intervals_other_network_modes"].get(mode, 0) + 1
                return
            if vehicle in active:
                raise ValueError(f"event {order}: {vehicle} entered traffic twice without leaving it")
            other_modes.pop(vehicle, None)
            person = attrs["person"]
            index = link_index.get(attrs["link"])
            if index is None:
                raise ValueError(f"event {order}: {vehicle} entered traffic on link {attrs['link']}, not in output_links")
            if freight_trimmed_ends(person)[0]:
                rule, index = "freight_trimmed", -1
            elif person in after_outside:
                rule, index = "outside_activity", -1
            else:
                rule = "geometric"
            active[vehicle] = _Interval(mode_index[mode], vehicle, person, index, rule)
            vehicles[mode_index[mode]].add(vehicle)
            return
        if vehicle in other_modes:
            return
        interval = active.pop(vehicle, None)
        if interval is None or interval.person != attrs["person"]:
            raise ValueError(f"event {order}: {vehicle} left traffic without a matching entry by {attrs['person']}")
        index = link_index.get(attrs["link"])
        if index is None:
            raise ValueError(f"event {order}: {vehicle} left traffic on link {attrs['link']}, not in output_links")
        interval.end_link = index
        c["intervals"][interval.mode] += 1
        c["metres"][interval.mode] += interval.metres
        c["intervals_without_links"][interval.mode] += not interval.links
        pending.setdefault(interval.person, []).append(interval)

    parser = expat.ParserCreate()
    parser.StartElementHandler = event
    opener = gzip.open if str(events_path).endswith(".gz") else open
    with opener(events_path, "rb") as source:
        parser.ParseFile(source)

    ts06_counts = None
    if ts06:
        for person in list(pending):
            close_pending(person, None)
        for interval in [*aborted, *active.values()]:
            # Removed as stuck, or still in traffic when the events end: its last link is its end.
            c["intervals_unfinished"] += 1
            c["intervals"][interval.mode] += 1
            c["metres"][interval.mode] += interval.metres
            c["intervals_without_links"][interval.mode] += not interval.links
            interval.end_link = interval.links[-1] if interval.links else interval.start_link
            finish(interval, "end_activity_missing")
        sums.flush()
        ts06_counts = {
            "events": order,
            "intervals": dict(zip(ROAD_NETWORK_MODES, c["intervals"])),
            "intervals_without_links": dict(zip(ROAD_NETWORK_MODES, c["intervals_without_links"])),
            "vehicles": {mode: len(found) for mode, found in zip(ROAD_NETWORK_MODES, vehicles)},
            "vehicle_km_unscaled": {mode: metres / 1000.0 for mode, metres in zip(ROAD_NETWORK_MODES, c["metres"])},
            "vehicle_km_after_day_end_unscaled": dict(zip(ROAD_NETWORK_MODES,
                                                          (m / 1000.0 for m in c["metres_after_day_end"]))),
            "vehicle_km_after_day_end_in_territory_unscaled": dict(zip(
                ROAD_NETWORK_MODES, (m / 1000.0 for m in c["metres_after_day_end_in_territory"]))),
            "intervals_other_network_modes": c["intervals_other_network_modes"],
            "intervals_unfinished": c["intervals_unfinished"],
            "endpoints_by_rule": endpoints,
            "intervals_by_rule": rule_intervals,
            "vehicles_by_rule": {rule: len(found) for rule, found in rule_vehicles.items()},
        }
    transit, ts04_counts = None, None
    if ts04:
        if t["scheduled_vehicle_boardings"] or t["scheduled_vehicle_link_entries"]:
            raise ValueError(f"{events_path}: scheduled transit vehicles move in the QSim ({t['scheduled_vehicle_link_entries']} "
                             f"link entries, {t['scheduled_vehicle_boardings']} boardings); TS04 reads only eqasim's "
                             "pt_transit events and would miss these passengers")
        if not sum(t_rides.values()):
            raise ValueError(f"{events_path} holds no pt_transit event; TS04 has no passenger source")
        transit = pd.DataFrame({"transit_mode": transit_modes,
                                "passenger_metres": [t_passenger[mode] for mode in transit_modes],
                                "rides": [t_rides[mode] for mode in transit_modes]})
        ts04_counts = {"pt_transit_rides": int(sum(t_rides.values()))}
    return EventScan(sums.sums if ts06 else None, ts06_counts, transit, ts04_counts)


def relation_rows(scan: EventScan, codes: ZoneCodes, scale: float) -> list:
    """TS06 rows: per zone system, zone with road kilometres and mode, the three relations (scaled)."""
    rows = []
    for index, system in enumerate(codes.systems):
        sums = scan.relation_metres[index]
        labels = codes.labels[index]
        for mode_number, mode in enumerate(ROAD_NETWORK_MODES):
            for code in np.flatnonzero(sums[mode_number].sum(axis=1) > 0):
                if code == 0:
                    continue  # outside the territory, as for TS01
                for relation_number, relation in enumerate(RELATIONS):
                    rows.append({"indicator_id": "TS06", "qualifier": f"{mode}/{relation}", "zone_system": system,
                                 "zone_id": str(labels[code]),
                                 "value": float(sums[mode_number, code, relation_number]) / 1000.0 * scale,
                                 "unit": TS06_UNIT})
    return rows


def conservation_check(ts06_rows: list, ts01_rows: list, limit: float) -> dict:
    """Set the TS06 vehicle-km of every zone (sum of its relations) against its TS01 value.

    A conservation check only: it shows that the event pass lost or invented no kilometre, never
    that an end was classed right. Raises when the study-area sum of a mode differs from TS01 by
    more than ``limit`` (relative); the per-zone spread of every zone system goes to the report.
    """
    ts06 = pd.DataFrame(ts06_rows, columns=["zone_system", "zone_id", "qualifier", "value"])
    ts06["mode"] = ts06["qualifier"].str.split("/").str[0]
    ts06 = ts06.groupby(["zone_system", "mode", "zone_id"])["value"].sum()
    ts01 = pd.DataFrame([row for row in ts01_rows if row["qualifier"] in ROAD_NETWORK_MODES],
                        columns=["zone_system", "zone_id", "qualifier", "value"])
    ts01 = ts01.rename(columns={"qualifier": "mode"}).groupby(["zone_system", "mode", "zone_id"])["value"].sum()
    both = pd.concat({"ts06": ts06, "ts01": ts01}, axis=1).fillna(0.0)
    report, failures = {"max_relative_difference": limit}, []
    for (system, mode), frame in both.groupby(level=["zone_system", "mode"]):
        positive = frame[frame["ts01"] > 0]
        relative = (positive["ts06"] - positive["ts01"]) / positive["ts01"]
        total01, total06 = float(frame["ts01"].sum()), float(frame["ts06"].sum())
        entry = {
            "ts01_vehicle_km": total01, "ts06_vehicle_km": total06,
            "relative_difference_of_sum": (total06 - total01) / total01 if total01 else None,
            "zones": int(len(frame)),
            "zones_without_ts01": int((frame["ts01"] <= 0).sum()),
            "min_relative_difference": float(relative.min()) if len(relative) else None,
            "max_relative_difference": float(relative.max()) if len(relative) else None,
            "absolute_difference_share": float((frame["ts06"] - frame["ts01"]).abs().sum()) / total01 if total01 else None,
        }
        report[f"{system}/{mode}"] = entry
        logger.info("%s TS06 conservation %s/%s: %.1f vehicle-km from events, %.1f from TS01 (%+.3f%%); zones "
                    "%+.2f%% to %+.2f%%", _LOG_TAG, system, mode, total06, total01,
                    100.0 * (entry["relative_difference_of_sum"] or 0.0),
                    100.0 * (entry["min_relative_difference"] or 0.0), 100.0 * (entry["max_relative_difference"] or 0.0))
        if system == "study_area" and total01 and abs(entry["relative_difference_of_sum"]) > limit:
            failures.append(f"{mode} {100.0 * entry['relative_difference_of_sum']:+.3f}%")
        elif system == "study_area" and not total01 and total06 > 0:
            # No relative difference exists; kilometres from the events against none in TS01 is a failure, not +0 %.
            failures.append(f"{mode} {total06:.1f} vehicle-km against 0 in TS01")
    if failures:
        raise ValueError(f"TS06 conservation check: the study-area vehicle-km from the events differ from TS01 by "
                         f"{', '.join(failures)} (bound indicators_ts06_max_conservation_difference_share={limit}); "
                         "the event pass lost or invented kilometres")
    return report


def offered_capacity_km(schedule: dict, vehicles: pd.DataFrame, link_lengths_m: pd.Series) -> pd.DataFrame:
    """Capacity-km offered per transit mode: per departure, route length x capacity of its vehicle.

    ``vehicles`` is ``archive_tables.read_transit_vehicles``; ``link_lengths_m`` maps link id to
    metres. A departure vehicle missing from ``output_transitVehicles``, a route link missing from
    the network, or a type without a positive capacity raises.
    """
    capacity = vehicles.set_index("vehicle_id", verify_integrity=True)["capacity"]
    routes = schedule["routes"]
    missing_links = {link for ids in routes["link_ids"] for link in ids} - set(link_lengths_m.index)
    if missing_links:
        raise ValueError(f"{len(missing_links)} links of transit routes are not in output_links, "
                         f"e.g. {sorted(missing_links)[:5]}")
    used = {vehicle for ids in routes["vehicle_ids"] for vehicle in ids}
    missing = sorted(used - set(capacity.index))
    if missing:
        raise ValueError(f"{len(missing)} scheduled transit vehicles are not in output_transitVehicles, e.g. {missing[:5]}")
    empty = sorted({vehicle for vehicle in used if not capacity[vehicle] > 0})
    if empty:
        raise ValueError(f"scheduled transit vehicles without a positive capacity (seats + standing room): {empty[:5]}")
    rows = []
    for ids, vehicle_ids, mode in zip(routes["link_ids"], routes["vehicle_ids"], routes["transport_mode"]):
        route_km = float(link_lengths_m.reindex(list(ids)).sum()) / 1000.0
        rows.append((mode, route_km * float(capacity.reindex(list(vehicle_ids)).sum()), route_km * len(vehicle_ids)))
    frame = pd.DataFrame(rows, columns=["transit_mode", "capacity_km", "vehicle_km"])
    return frame.groupby("transit_mode", as_index=False)[["capacity_km", "vehicle_km"]].sum()


def occupancy_rows(scan: EventScan, offered: pd.DataFrame, scale: float) -> list:
    """TS04 rows per transit mode: scaled passenger-km over unscaled capacity-km offered, in %."""
    rows = []
    capacity = offered.set_index("transit_mode")["capacity_km"]
    for row in scan.transit.itertuples(index=False):
        capacity_km = float(capacity.get(row.transit_mode, 0.0))
        if capacity_km <= 0:
            if row.passenger_metres > 0:
                # Passengers on a mode that offers no capacity: dropping the mode would hide them.
                raise ValueError(f"TS04: transit mode {row.transit_mode!r} carries {row.passenger_metres:.0f} passenger "
                                 "metres (sample) but offers no capacity-km in the schedule")
            continue
        passenger_km = row.passenger_metres / 1000.0 * scale
        rows.append({"indicator_id": "TS04", "qualifier": str(row.transit_mode), "zone_system": "study_area",
                     "zone_id": _zones.STUDY_AREA_ID, "value": 100.0 * passenger_km / capacity_km, "unit": TS04_UNIT,
                     "numerator": passenger_km, "denominator": capacity_km})
    return rows


def ts04_report(scan: EventScan, offered: pd.DataFrame, scale: float) -> dict:
    """Passenger-km (unscaled and scaled), rides, capacity-km and vehicle-km offered per transit mode."""
    offered = offered.set_index("transit_mode")
    per_mode = {}
    for row in scan.transit.itertuples(index=False):
        per_mode[str(row.transit_mode)] = {
            "pt_transit_rides_unscaled": int(row.rides),
            "passenger_km_unscaled": row.passenger_metres / 1000.0,
            "passenger_km_scaled": row.passenger_metres / 1000.0 * scale,
            "capacity_km_offered": float(offered["capacity_km"].get(row.transit_mode, 0.0)),
            "vehicle_km_offered": float(offered["vehicle_km"].get(row.transit_mode, 0.0)),
        }
    return {**scan.ts04_counts, "per_mode": per_mode, "passenger_km_scale": scale, "capacity_km_scale": 1.0,
            "source": "pt_transit events (eqasim schedule-based transit engine); capacity from the schedule"}


def log_endpoint_rules(counts: dict) -> None:
    """Endpoint rules as rates (CLAUDE.md "Fallback transparency"); warn on the stuck-trip fallback."""
    total = sum(counts["endpoints_by_rule"].values())
    if not total:
        logger.warning("%s TS06: no road vehicle trip in the events", _LOG_TAG)
        return
    parts = ", ".join(f"{rule} {count}/{total} ({100.0 * count / total:.2f}%)"
                      for rule, count in counts["endpoints_by_rule"].items())
    logger.info("%s TS06 trip ends by rule: %s; vehicles by rule %s", _LOG_TAG, parts, counts["vehicles_by_rule"])
    missing = counts["endpoints_by_rule"]["end_activity_missing"]
    if missing:
        logger.warning("%s TS06: %d trip ends without a following activity (stuck agents; %d intervals removed as "
                       "stuck or still in traffic at the end) were placed by their last link", _LOG_TAG, missing,
                       counts["intervals_unfinished"])
    if counts["intervals_other_network_modes"]:
        logger.info("%s TS06: intervals of other network modes left out: %s", _LOG_TAG,
                    counts["intervals_other_network_modes"])
