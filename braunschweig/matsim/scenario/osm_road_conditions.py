"""Dated OSM road conditions on the extended MATSim service clock."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from braunschweig.matsim.scenario import osm_road_attributes as attributes
from braunschweig.matsim.scenario.network_speed_cap import ROAD_MODES
from braunschweig.matsim.scenario.osm_road_source import DirectedSegment


_DAY_S = 24 * 3600
_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
_DAY = "(?:" + "|".join(_DAYS) + ")"
_DAY_RANGE = rf"{_DAY}(?:-{_DAY})?"
_CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
_WINDOW = re.compile(
    rf"(?:(?P<days>{_DAY_RANGE}(?:,{_DAY_RANGE})*)(?:\s+|$))?"
    rf"(?:(?P<start>{_CLOCK})-(?P<end>{_CLOCK}|24:00))?"
)
_RESERVATION_KEYS = {"lanes:bus", "lanes:psv"}
_LANE_ACCESS_KEYS = {"bus:lanes", "psv:lanes"}


def _clock_seconds(clock):
    hours, minutes = map(int, clock.split(":"))
    return hours * 3600 + minutes * 60


def service_intervals(expression: str, service_date: date, end_time_s: int):
    """Expand supported day lists/ranges and one local time range to half-open intervals.

    OSM assigns an overnight range to its starting weekday. Include yesterday
    so a range already in effect at simulation time zero is represented.
    The existing timetable repeats at +24 h and has no offset/fold metadata.
    A GTFS day spanning a civil clock change therefore has no verified mapping.
    """
    if type(service_date) is not date or type(end_time_s) is not int or end_time_s <= 0:
        raise ValueError("A resolved service date and positive integer simulation horizon are required")
    midnight = datetime.combine(service_date, time.min, tzinfo=ZoneInfo("Europe/Berlin"))
    if midnight.utcoffset() != (midnight + timedelta(seconds=end_time_s)).utcoffset():
        raise ValueError("unsupported service clock across a UTC offset change")
    window = _WINDOW.fullmatch(expression.strip())
    if not window or not any(window.groups()):
        raise ValueError(f"unsupported weekday or local-clock condition {expression!r}")

    weekdays = set(range(7))
    if window["days"]:
        weekdays.clear()
        for day_range in window["days"].split(","):
            days = day_range.split("-")
            first, last = _DAYS.index(days[0]), _DAYS.index(days[-1])
            weekdays.update((first + step) % 7 for step in range((last - first) % 7 + 1))

    start = _clock_seconds(window["start"]) if window["start"] else 0
    end = _clock_seconds(window["end"]) if window["end"] else _DAY_S
    if end == start:
        raise ValueError(f"unsupported zero-length or full-day interval {expression!r}")
    if end < start:
        end += _DAY_S
    intervals = []
    for day in range(-1, (end_time_s - 1) // _DAY_S + 1):
        if (service_date.weekday() + day) % 7 in weekdays:
            left = max(0, day * _DAY_S + start)
            right = min(end_time_s, day * _DAY_S + end)
            if left < right:
                intervals.append((left, right))
    return intervals


@dataclass
class _Clause:
    key: str
    raw: str
    value: str
    intervals: list


def _raw_clauses(raw):
    """Keep opening_hours separators within parentheses in the original condition."""
    start = depth = 0
    for index, character in enumerate(raw):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == ";" and depth == 0:
            yield raw[start:index].strip()
            start = index + 1
    yield raw[start:].strip()


def _clauses(key, raw, service_date, end_time_s):
    clauses, problems = [], []
    for clause in _raw_clauses(raw):
        value, _, condition = clause.partition("@")
        value, condition = value.strip(), condition.strip()
        if condition.startswith("(") and condition.endswith(")"):
            condition = condition[1:-1]
        try:
            if not value:
                raise ValueError("missing conditional value")
            intervals = service_intervals(condition, service_date, end_time_s)
        except ValueError as error:
            problems.append({"key": key, "clause": clause, "reason": str(error)})
        else:
            clauses.append(_Clause(key, clause, value, intervals))
    return clauses, problems


def _periods(clauses, end_time_s):
    """Split only at source boundaries. Keep source order within each tag."""
    boundaries = {0, end_time_s}
    for clause in clauses:
        for start, end in clause.intervals:
            boundaries.update((start, end))
    ordered = sorted(boundaries)
    for start, end in zip(ordered, ordered[1:]):
        active = [c for c in clauses if any(a <= start < b for a, b in c.intervals)]
        yield start, end, active


def _period_record(clause, start, end, status):
    return {"key": clause.key, "clause": clause.raw, "start_s": start,
            "end_s": end, "status": status}


def _reservation_records(segment, clauses, end_time_s, defaults, converter_modes, *, sumo=False):
    """Keep unconditional lane access; native change events cannot switch a bus lane.

    Identical unconditional/conditional counts need no change. Conflicting
    counts cannot establish how the bus and PSV descriptions overlap.
    """
    tags, direction = segment.way.tags, segment.direction
    records = []
    for start, end, active in _periods(clauses, end_time_s):
        if not active:
            continue
        matching = {c.key: c for c in active}
        effective = {**tags, **{c.key.removesuffix(":conditional"): c.value for c in matching.values()}}
        requested = attributes.derive_attributes(effective, direction, defaults, converter_modes, sumo=sumo)
        counts = set()
        for key in _RESERVATION_KEYS:
            count = effective.get(f"{key}:{direction}", effective.get(key))
            if count is not None:
                counts.add(count)
        for clause in active:
            base_key = clause.key.removesuffix(":conditional")
            if matching[clause.key] is not clause:
                status = "superseded_by_later_clause"
            elif base_key in requested.unresolved or "reserved_lanes" in requested.unresolved:
                status = "unresolved_reservation"
            elif f"{base_key}:{direction}" in effective:
                status = "superseded_by_directional_tag"
            elif len(counts) > 1:
                status = "conflicting_reservation_evidence"
            elif tags.get(base_key) == clause.value:
                status = "same_as_unconditional"
            else:
                status = "unsupported_timed_lane_access"
            record = _period_record(clause, start, end, status)
            if status in {"same_as_unconditional", "unsupported_timed_lane_access"}:
                record.update(requested_general_lanes=requested.general_lanes,
                              requested_modes=",".join(sorted(requested.modes)))
            records.append(record)
    return records


def _segment_clauses(segment, service_date, end_time_s):
    """Read way tags in the source direction and retain an audit of every excluded clause."""
    tags = segment.way.tags
    opposite = "backward" if segment.direction == "forward" else "forward"
    speeds, reservations, audit = [], [], []
    for key, raw in sorted(tags.items()):
        parts = key.split(":")
        if "conditional" not in parts or opposite in parts:
            continue
        base_key = key.removesuffix(":conditional")
        family = base_key.removesuffix(":" + segment.direction)
        if family not in (_RESERVATION_KEYS | _LANE_ACCESS_KEYS | {"maxspeed"}):
            for clause in _raw_clauses(raw):
                audit.append({"key": key, "clause": clause, "status": "unsupported_tag"})
            continue
        if base_key == family and f"{family}:{segment.direction}" in tags:
            for clause in _raw_clauses(raw):
                audit.append({"key": key, "clause": clause, "status": "superseded_by_directional_tag"})
            continue
        clauses, problems = _clauses(key, raw, service_date, end_time_s)
        for problem in problems:
            audit.append(dict(problem, status="unresolved_condition"))
        for clause in clauses:
            if not clause.intervals:
                audit.append({"key": key, "clause": clause.raw, "status": "outside_service_window"})
            elif family == "maxspeed":
                speeds.append(clause)
            else:
                reservations.append(clause)
    return speeds, reservations, audit


def _speed_steps(segment, clauses, base_ms, factor, cap_ms, end_time_s, bin_s, audit):
    """Apply directional and last-matching-clause precedence to numeric limits.

    A router caches free-flow fallback costs within its travel-time bins.
    Drop a whole excursion from base speed when either edge cannot be
    represented exactly. Later independent excursions remain eligible.
    """
    previous = base_ms
    pending = []
    changes = []
    for start, end, active in _periods(clauses, end_time_s):
        matching = {c.key: c for c in active}
        winner = matching.get(f"maxspeed:{segment.direction}:conditional", matching.get("maxspeed:conditional"))
        speed = base_ms
        selected = None
        if winner:
            for other in active:
                if other is not winner:
                    audit.append(_period_record(other, start, end, "superseded_by_matching_clause"))
            numeric = attributes._speed_ms(winner.value) if re.match(r"[.0-9]", winner.value) else None
            if numeric is None:
                audit.append(_period_record(winner, start, end, "unsupported_numeric_speed"))
            else:
                limited_ms = min(numeric * factor, cap_ms)
                if limited_ms > base_ms:
                    # SpeedyALT's static lower bound is length / unconditional free speed.
                    audit.append(_period_record(winner, start, end, "unsupported_above_router_speed_bound"))
                else:
                    speed = limited_ms
                    selected = winner
                    audit.append(_period_record(winner, start, end, "numeric_speed"))
        if speed != previous:
            pending.append({"time_s": start, "quantity": "freespeed_ms", "value": speed,
                            "key": selected.key if selected else None,
                            "clause": selected.raw if selected else None})
            previous = speed
        if pending and (speed == base_ms or end == end_time_s):
            if any(step["time_s"] % bin_s for step in pending):
                for step in pending:
                    audit.append(dict(step, status="unrepresentable_router_bin_boundary"))
            else:
                changes.extend(pending)
            pending = []
    return changes


def derive_road_conditions(source, audit_rows, class_defaults, *, service_date, end_time_s,
                           router_bin_s, cap_kmh):
    """Return chronological changes and per-source evidence for prepared-scenario binding.

    Pass the clipped OsmSource, decoded rows of the matching static JSONL
    audit and read_class_defaults from that converter config. Supply the actual
    GTFS date, QSim end time and free-flow router bin size (average getter).
    Values are absolute SI units. Mode-specific lane permissions stay static.
    """
    if type(end_time_s) is not int or end_time_s <= 0:
        raise ValueError("A positive integer simulation horizon in seconds is required")
    if not math.isfinite(router_bin_s) or router_bin_s <= 0:
        raise ValueError("A positive finite router bin size in seconds is required")
    if cap_kmh is not None and (not math.isfinite(cap_kmh) or cap_kmh <= 0):
        raise ValueError("The speed cap must be positive and finite or disabled")
    changes, audit = [], []
    conditional_links = 0
    changing_links = 0
    unresolved_links = 0
    for row in audit_rows:
        provenance = row["source"]
        way = source.ways.get(provenance["osm_way_id"])
        if way is None:
            if provenance["status"] == "resolved":
                raise ValueError(f"Static audit references missing OSM way {provenance['osm_way_id']}")
            continue
        tags = {key: value for key, value in way.tags.items() if "conditional" in key.split(":")}
        if "conditional_tags" in row and tags != row["conditional_tags"]:
            raise ValueError(f"Conditional tags differ from static audit on OSM way {way.way_id}")
        if not tags:
            continue
        conditional_links += 1
        if provenance["status"] != "resolved" or "after" not in row or row["removed"] or "class_profile" not in row:
            status = "removed_static_link" if row.get("removed") else "unresolved_static_link"
            unresolved_links += int(status == "unresolved_static_link")
            for key, raw in sorted(tags.items()):
                for clause in _raw_clauses(raw):
                    audit.append(dict(source=provenance, key=key, clause=clause, status=status))
            continue
        segment = DirectedSegment(way, provenance["start_index"], provenance["end_index"])
        identity = dict(segment.identity._asdict(), start_index=segment.start_index, end_index=segment.end_index)
        if any(provenance[k] != value for k, value in identity.items()):
            raise ValueError(f"Static audit/source segment mismatch on OSM way {way.way_id}")
        # Include the instant QSim ends without inventing a restoration at a clipped boundary.
        horizon = end_time_s + 1
        speeds, reservations, records = _segment_clauses(segment, service_date, horizon)
        sumo = row["class_profile"] == "sumo_native"
        if sumo:
            # Timed limits are absolute. No pt2matsim speed scaling or class
            # substitution, including for service ways without a class profile.
            native = row["before"]
            lanes = float(native["permlanes"])
            defaults = attributes.RoadClassDefaults(
                float(native["freespeed"]), lanes, float(native["capacity"]) / lanes, row["default_oneway"])
            modes = set(row["converter_modes"])
        else:
            defaults = (attributes._TRANSIT_DEFAULTS if row["class_profile"] == "pt2matsim_transit"
                        else class_defaults[row["highway"]])
            modes = set(row["before"]["modes"].split(","))
        records.extend(_reservation_records(segment, reservations, horizon, defaults, modes, sumo=sumo))
        if speeds:
            ambiguous = any(r["key"].startswith("maxspeed:") and r["status"] in
                            {"unresolved_condition", "unsupported_tag"} for r in records)
            qualifiers = {"lanes", "hgv", "psv", "bus", "motorcar", "motor_vehicle", "vehicle"}
            opposite = "backward" if segment.direction == "forward" else "forward"
            ambiguous |= any(k.startswith("maxspeed:") and opposite not in k.split(":")
                             and qualifiers.intersection(k.split(":")) for k in way.tags)
            if ambiguous:
                records.extend(dict(key=c.key, clause=c.raw, status="unresolved_competing_speed")
                               for c in speeds)
            else:
                road_modes = ROAD_MODES.intersection(row["after"]["modes"].split(","))
                cap_ms = cap_kmh / 3.6 if road_modes and cap_kmh is not None else math.inf
                steps = _speed_steps(segment, speeds, float(row["after"]["freespeed"]),
                                     defaults.freespeed_factor, cap_ms, horizon, router_bin_s, records)
                changing_links += int(bool(steps))
                changes.extend(dict(step, source=identity) for step in steps)
        unresolved_links += int(any(r["status"].startswith(
            ("unsupported", "unresolved", "unrepresentable", "conflicting")) for r in records))
        audit.extend(dict(record, source=identity, static_modes=row["after"]["modes"],
                          static_general_lanes=row["general_lanes"]) for record in records)
    changes.sort(key=lambda c: (c["time_s"], c["source"]["osm_way_id"],
                                c["source"]["start_index"], c["source"]["end_index"]))
    return {
        "changes": changes, "audit": audit, "links_with_conditional_tags": conditional_links,
        "links_with_changes": changing_links, "links_with_unresolved_conditions": unresolved_links,
        "unresolved_link_share": unresolved_links / conditional_links if conditional_links else None,
        "status_counts": dict(Counter(r["status"] for r in audit)),
    }
