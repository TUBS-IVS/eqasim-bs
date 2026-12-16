"""Apply directed OSM rules before modeling and record effective supply after composition."""

from collections import Counter
from contextlib import ExitStack, closing
import csv
from dataclasses import dataclass
import gzip
import json
import logging
import math
from pathlib import Path

from braunschweig.matsim.scenario import osm_road_attributes as attributes
from braunschweig.matsim.scenario import osm_road_source, sumo_restrictions, sumo_turns
from braunschweig.matsim.scenario.network_speed_cap import ROAD_MODES
from braunschweig.matsim.scenario.sumo_transit import SUPPLEMENT_PREFIX


_ATTRIBUTE = "attributes/attribute[@name='{}']"
_FIELDS = ("freespeed", "permlanes", "capacity", "modes")
_SUMO_RECORDS = {1: {"type", "edge", "junction", "connection", "tlLogic", "roundabout"}}
_CLASSES = {"passenger": "car", "truck": "truck", "bicycle": "bike", "bus": "bus"}
# MATSim 2026.0-2026w12 SumoNetworkFeatureExtractor.print clips only
# the speed feature. Neither the legal limit nor change_speed is clipped.
_MIN_FEATURE_SPEED_MS = 8.33


def _links(path):
    for element in osm_road_source._xml_records(path, "network", {2: {"node", "link"}}):
        if element.tag == "link":
            yield element


def _check_outputs(inputs, outputs):
    used = {path.resolve() for path in inputs}
    for path in outputs:
        if path.resolve() in used:
            raise ValueError(f"SUMO road preparation requires distinct output files: {path}")
        used.add(path.resolve())


def _positive(value, field, link_id):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number) or number <= 0 or field == "permlanes" and not number.is_integer():
        raise ValueError(f"Invalid {field} on SUMO link {link_id!r}: {value!r}")
    return number


def _modes(value):
    return {m.strip() for m in value.split(",") if m.strip()}


def _permitted(element, inherited):
    if "allow" in element.attrib:
        classes = element.attrib["allow"].split()
        return _CLASSES.keys() if "all" in classes else _CLASSES.keys() & classes
    if "disallow" in element.attrib:
        classes = element.attrib["disallow"].split()
        return set() if "all" in classes else _CLASSES.keys() - classes
    return inherited


def _lane_evidence(path):
    """The Java converter may fall back to type permissions even with lane allow lists."""
    types = {}
    denied = {}
    faster_lanes = {}
    for element in osm_road_source._xml_records(path, "net", _SUMO_RECORDS):
        if element.tag == "type":
            types[element.attrib["id"]] = _permitted(element, _CLASSES.keys())
        elif element.tag == "edge":
            key = element.attrib["id"]
            inherited = _permitted(element, types.get(element.get("type"), _CLASSES.keys()))
            lanes = element.findall("lane")
            if not lanes:
                raise ValueError(f"No SUMO lanes for {key!r}")
            # SUMO indexes from the right, OSM vectors start on the left in
            # travel direction, including when a way is digitized backwards.
            if any("index" in lane.attrib for lane in lanes):
                lanes.sort(key=lambda lane: int(lane.get("index", "-1")))
                if any(int(lane.get("index", "-1")) != i for i, lane in enumerate(lanes)):
                    raise ValueError(f"Inconsistent SUMO lane indices for {key!r}")
            permissions = [_permitted(lane, inherited) for lane in reversed(lanes)]
            allowed = set().union(*permissions)
            partial = {}
            if len(lanes) > 1:
                for vehicle in allowed - {"bicycle"}:
                    positions = [i for i, classes in enumerate(permissions) if vehicle not in classes]
                    if positions:
                        if "index" not in lanes[0].attrib:
                            raise ValueError(f"Missing SUMO lane indices on mixed-permission edge {key!r}")
                        partial[_CLASSES[vehicle]] = positions
            if key in denied:
                raise ValueError(f"Duplicate SUMO edge {key!r}")
            denied[key] = (tuple(_CLASSES[c] for c in _CLASSES.keys() - allowed), partial or None)
            # SumoNetworkFeatureExtractor uses lane zero for the link itself
            # but the fastest lane for the downstream change_speed maximum.
            speeds = [_positive(lane.get("speed"), "lane speed", key) for lane in lanes]
            if max(speeds) != speeds[0]:
                faster_lanes[key] = max(speeds)
    return denied, faster_lanes


def _native_modes(link, blocked):
    bus = link.find(_ATTRIBUTE.format("sumo:allowsBus"))
    if bus is None or bus.get("class") != "java.lang.Boolean" or bus.text not in {"true", "false"}:
        raise ValueError(f"Missing or invalid sumo:allowsBus on {link.get('id')!r}")
    modes = _modes(link.get("modes", "")) - {"ride", "bus"}
    if modes & {"car", "car_passenger"}:
        modes.update(("car", "car_passenger"))
    modes.difference_update(blocked)
    if "car" not in modes:
        modes.discard("car_passenger")
    if bus.text == "true":
        modes.add("bus")
    return modes


def _derive(link, binding, classes, blocked, partial):
    key = binding.link_id
    provenance, tags = attributes.directed_source(binding)
    before = {name: link.get(name, "") for name in _FIELDS}
    speed = link.find(_ATTRIBUTE.format("allowed_speed"))
    if speed is None or speed.get("class") != "java.lang.Double":
        raise ValueError(f"Missing java.lang.Double allowed_speed on {key!r}")
    allowed = _positive(speed.text, "allowed_speed", key)
    lanes = _positive(before["permlanes"], "permlanes", key)
    free = _positive(before["freespeed"], "freespeed", key)
    capacity = _positive(before["capacity"], "capacity", key)
    modes = _native_modes(link, blocked)
    highway = tags.get("highway") if tags else None
    # Only the implicit one-way convention comes from the common config.
    # Native supply is already directional, before any reservation deductions.
    oneway = highway in classes and classes[highway].oneway
    defaults = attributes.RoadClassDefaults(free, lanes, capacity / lanes, oneway)
    row = dict(link_id=key, source=provenance, before=before, class_profile="sumo_native",
               highway=highway, allowed_speed_before_ms=allowed, converter_modes=sorted(modes),
               default_oneway=oneway)
    after = dict(permlanes=lanes, capacity=capacity, freespeed=free, modes=",".join(sorted(modes)))
    if blocked:
        row["sumo_denied_modes"] = sorted(blocked)
    if tags is None:
        origin = link.findtext(_ATTRIBUTE.format("sumo:origId"))
        row.update(unresolved={"source": {"reason": binding.status, "value": origin}})
    else:
        result = attributes.derive_attributes(tags, provenance["direction"], defaults, modes,
                                              sumo=True, sumo_denied_lanes=partial)
        speed_rule = result.evidence["freespeed"]
        if speed_rule["kind"] == "explicit":
            allowed = result.freespeed_ms
            # MATSim LinkProperties.calculateSpeedIfSpeedTag with the factor
            # passed by ConvertSumoNetwork. The legal limit stays unscaled.
            factor = 0.9 if allowed < 51 / 3.6 else 1.0
            result.freespeed_ms = allowed * factor
            speed_rule["native_freespeed_factor"] = factor
            speed_rule["feature_speed_ms"] = max(_MIN_FEATURE_SPEED_MS, allowed)
        else:
            speed_rule["rule"] = "sumo_native"
        if result.network_lanes == lanes:
            result.capacity_veh_per_h = capacity
            result.evidence["capacity"].update(kind="defaulted", rule="sumo_native")
        after = attributes._output_values(result)
        row.update(total_lanes=result.total_lanes, general_lanes=result.general_lanes,
                   evidence=result.evidence, unresolved=result.unresolved, conditional_tags=result.conditional_tags)
    row.update(after=after, removed=not after["modes"], allowed_speed_ms=allowed,
               freespeed_before_cap_ms=after["freespeed"])
    return row


@dataclass(slots=True)
class _Road:
    to_node: str
    modes: str
    lanes: int
    capacity: float
    free_ms: float
    allowed_ms: float
    explicit_speed: bool


def _write_network(network_path, output_path, roads, bans, counts):
    def transform(link):
        road = roads[link.attrib["id"]]
        if not road.modes:
            return False
        link.attrib.update(modes=road.modes, permlanes=str(road.lanes), capacity=str(road.capacity),
                           freespeed=str(road.free_ms))
        link.find(_ATTRIBUTE.format("allowed_speed")).text = str(road.allowed_ms)
        sumo_turns.update(link, roads, bans, counts)
        return True

    with ExitStack() as stack:
        source = stack.enter_context(gzip.open(network_path, "rb"))
        attributes._rewrite_links(source, attributes._gzip_writer(stack, output_path), transform)


def _write_features(path, output_path, roads, faster_lanes, *, repair_curvature=True):
    """Keep the upstream SumoNetworkFeatureExtractor units, bounds and dead-end defaults."""
    from braunschweig.matsim.scenario import sumo_features

    incoming = Counter()
    for road in roads.values():
        if road.modes:
            incoming[road.to_node] += road.lanes
    seen = set()
    changed = Counter()
    with ExitStack() as stack:
        source = stack.enter_context(gzip.open(path, "rt", encoding="utf-8", newline=""))
        reader = csv.DictReader(source, strict=True)
        header = reader.fieldnames or []
        required = {"linkId", "num_lanes", "speed", "junction_inc_lanes", "change_speed", "change_num_lanes"}
        if not required <= set(header) or len(header) != len(set(header)):
            raise ValueError(f"Invalid SUMO feature header in {path}")
        # Keep only affected IDs so the existing SUMO XML pass can use their original shapes.
        nan_lengths = {}
        if repair_curvature and "curvature" in header and "length" in header:
            curve, length, key_id = map(header.index, ("curvature", "length", "linkId"))
            for fields in csv.reader(source, strict=True):
                if len(fields) == len(header) and fields[curve] == "NaN":
                    key = fields[key_id]
                    nan_lengths[key] = _positive(fields[length], "feature length", key)
            source.seek(0)
            reader = csv.DictReader(source, strict=True)
        maxima, topology = sumo_features.read_updates(path.with_name("sumo.net.xml"), roads, faster_lanes,
                                                       nan_lengths)
        writer = csv.DictWriter(attributes._gzip_writer(stack, output_path), header, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            key = row["linkId"]
            if key not in roads or key in seen or None in row or None in row.values():
                raise ValueError(f"Unknown, duplicate or malformed SUMO feature row for {key!r}")
            seen.add(key)
            _positive(row["speed"], "feature speed", key)
            _positive(row["num_lanes"], "permlanes", key)
            road = roads[key]
            if not road.modes:
                continue
            lanes, speed = maxima.get(key, (1, road.allowed_ms))
            updates = dict(num_lanes=road.lanes, junction_inc_lanes=min(12, incoming[road.to_node]),
                           change_num_lanes=max(-3, min(3, lanes - road.lanes)),
                           change_speed=speed - road.allowed_ms)
            updates.update(topology.get(key, {}))
            if key in nan_lengths and "curvature" not in updates:
                raise ValueError(f"Missing SUMO curvature geometry for {key!r}")
            if road.explicit_speed:
                updates["speed"] = max(_MIN_FEATURE_SPEED_MS, road.allowed_ms)
            for field, value in updates.items():
                if field not in row:
                    continue
                before = row[field] if isinstance(value, str) else float(row[field])
                if before != value:
                    changed[field] += 1
                    row[field] = value
            writer.writerow(row)
    if missing := roads.keys() - seen:
        raise ValueError(f"Missing SUMO features for {len(missing)} links: {sorted(missing)[:5]}")
    if changed["curvature"]:
        logging.getLogger(__name__).warning("Recovered SUMO curvature after acos roundoff on %d/%d feature rows",
                                            changed["curvature"], len(seen))
    return dict(changed)


def prepare(*, osm_path: Path, config_path: Path, network_path: Path, features_path: Path, output_path: Path,
            output_features_path: Path, audit_path: Path, osm_source=None, compresslevel=9,
            repair_curvature=True) -> dict:
    """Apply static OSM evidence once. The native CSV and sumo.net.xml share a directory."""
    sumo_path = features_path.with_name("sumo.net.xml")
    _check_outputs((osm_path, config_path, network_path, features_path, sumo_path),
                   (output_path, output_features_path, audit_path))
    classes = attributes.read_class_defaults(config_path)
    denied, faster_lanes = _lane_evidence(sumo_path)
    source = osm_source if osm_source is not None else osm_road_source.read_osm_source(osm_path)
    roads = {}
    counts = Counter(derived_road_links=0, legacy_road_links=0, road_links_with_unresolved_values=0,
                     removed_links=0, links_with_conditional_tags=0)
    special = sumo_restrictions.SpecialTurns(source)
    turns = sumo_turns.ViaNodeTurns(
        special.node_source, counts, sumo_path, via_way_nodes=special.via_way_nodes)
    reasons = Counter()
    changes = Counter()
    with ExitStack() as stack:
        audit = attributes._gzip_writer(stack, audit_path, compresslevel)
        bindings = stack.enter_context(closing(osm_road_source.iter_links_with_sources(source, network_path)))
        for link, binding in bindings:
            key = binding.link_id
            if not key or key != link.get("id") or key in roads:
                raise ValueError(f"Duplicate or inconsistent SUMO link identity {key!r}")
            if key not in denied:
                raise ValueError(f"No SUMO edge for MATSim link {key!r}")
            turns.observe(binding)
            special.observe(binding)
            blocked, partial = denied.pop(key)
            row = _derive(link, binding, classes, blocked, partial)
            if binding.segment is None and binding.osm_way_id in source.ways:
                tags = source.ways[binding.osm_way_id].tags
                row["conditional_tags"] = {k: v for k, v in tags.items() if "conditional" in k.split(":")}
            if blocked and _modes(row["before"]["modes"]).intersection(blocked):
                counts["restricted_by_sumo_lanes"] += 1
            values = row["after"]
            explicit = row.get("evidence", {}).get("freespeed", {}).get("kind") == "explicit"
            roads[key] = _Road(binding.to_node, values["modes"], int(values["permlanes"]), values["capacity"],
                               values["freespeed"], row["allowed_speed_ms"], explicit)
            if binding.status == "not_road":
                counts["non_road_links"] += 1
                counts["non_road_bus_links"] += "bus" in _modes(values["modes"])
                continue
            counts["links_with_partial_lane_restrictions"] += bool(partial)
            access = row.get("evidence", {}).get("access", {})
            counts["links_with_osm_motor_exceptions"] += any(
                d["allowed"] and not d["sumo_allowed"] for d in access.values())
            counts["legacy_road_links" if binding.segment is None else "derived_road_links"] += 1
            counts["removed_links"] += row["removed"]
            counts["links_with_conditional_tags"] += bool(row.get("conditional_tags"))
            counts["road_links_with_unresolved_values"] += bool(row["unresolved"])
            reasons.update(item["reason"] for item in row["unresolved"].values())
            for field, value in values.items():
                before = row["before"][field]
                different = _modes(before) != _modes(value) if field == "modes" else float(before) != value
                if different:
                    changes[field] += 1
            audit.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    if denied:
        raise ValueError(f"Missing MATSim links for {len(denied)} SUMO edges, including {next(iter(denied))!r}")
    bans = special.resolve(counts, turns)
    for approach, targets in turns.resolve(counts).items():
        bans[approach].update((target,) for target in targets)
    statuses = special.audit | turns.audit
    if statuses.keys() != source.restrictions.keys():
        raise ValueError("Incomplete OSM turn relation audit")
    turn_audit = {str(key): status for key, status in statuses.items()}
    del source, denied, turns, special, statuses
    if not roads:
        raise ValueError(f"Empty SUMO network: {network_path}")
    counts["links_seen"] = len(roads)
    total = counts["road_links_seen"] = len(roads) - counts["non_road_links"]
    counts["obsolete_turn_restrictions"] = 0
    _write_network(network_path, output_path, roads, bans, counts)
    feature_changes = _write_features(features_path, output_features_path, roads, faster_lanes,
                                      repair_curvature=repair_curvature)
    shares = {key: counts[key] / total if total else None for key in (
        "derived_road_links", "legacy_road_links", "road_links_with_unresolved_values")}
    if reasons:
        logging.getLogger(__name__).warning("Unresolved OSM values on %d/%d SUMO links: %s",
                                            counts["road_links_with_unresolved_values"], total, dict(reasons))
    return dict(counts=dict(counts), shares=shares, unresolved_reasons=dict(reasons),
                changes_before_cap=dict(changes), feature_changes=feature_changes, turn_relations=turn_audit)


@dataclass(slots=True)
class _Effective:
    start: str
    end: str
    identity: tuple
    values: dict
    modeled: bool


def _combined_roads(path):
    roads = {}
    for link in _links(path):
        key = link.attrib["id"]
        modes = _modes(link.attrib["modes"])
        if not modes:
            raise ValueError(f"Combined network link {key!r} has no modes")
        if (link.findtext(_ATTRIBUTE.format("sumo:sourceStatus")) == "not_road"
                or key.startswith(SUPPLEMENT_PREFIX) and modes <= {"rail", "tram", "subway", "pt"}):
            continue
        if key in roads:
            raise ValueError(f"Duplicate combined road link {key!r}")
        values = {field: _positive(link.get(field), field, key) for field in _FIELDS if field != "modes"}
        values["modes"] = ",".join(sorted(modes))
        identity = tuple(osm_road_source._numeric_id(link.findtext(_ATTRIBUTE.format(name), default))
                         for name, default in (
                             ("osm:way:id", None), ("osm:way:startIndex", None), ("osm:way:endIndex", None),
                             ("sumo:origFrom", link.attrib["from"]), ("sumo:origTo", link.attrib["to"])))
        roads[key] = _Effective(link.attrib["from"], link.attrib["to"], identity, values,
                                link.find(_ATTRIBUTE.format("speed_factor")) is not None)
    return roads


def _complete_row(row, road, cap_ms, counts):
    key, source = row["link_id"], row["source"]
    if source["status"] == "resolved":
        identity = tuple(source[name] for name in (
            "osm_way_id", "start_index", "end_index", "start_osm_node", "end_osm_node"))
        if identity != road.identity:
            raise ValueError(f"Combined network changed directed OSM source on {key!r}")
    if not key.startswith(SUPPLEMENT_PREFIX) and (source["from_node"], source["to_node"]) != (road.start, road.end):
        raise ValueError(f"Combined network changed SUMO endpoints on {key!r}")
    source.update(from_node=road.start, to_node=road.end)
    values = road.values
    previous = row.get("after")
    if previous:
        if previous["permlanes"] != values["permlanes"]:
            raise ValueError(f"Combined network changed usable lanes on {key!r}")
        if previous["modes"] != values["modes"]:
            row["modes_before_composition"] = previous["modes"]
            counts["changed_modes"] += 1
        for field in ("freespeed", "capacity"):
            if row.get("class_profile") == "sumo_native" and (values[field] != previous[field] or road.modeled):
                row.setdefault("evidence", {}).setdefault(field, {}).update(
                    model_input=previous[field], model_output=values[field],
                    model_rule="sumo_network_params")
                counts[f"modeled_{field}"] += 1
    row.update(after=values, removed=False, freespeed_before_cap_ms=values["freespeed"])
    if ROAD_MODES & _modes(values["modes"]) and values["freespeed"] > cap_ms:
        values["freespeed"] = cap_ms
        row.setdefault("evidence", {}).setdefault("freespeed", {})["final_rule"] = "car_max_freespeed_kmh"
        counts["capped_links"] += 1


def finalize(*, network_path: Path, draft_path: Path, pt_audit_path: Path, audit_path: Path,
             cap_kmh: float | None, removed_bike_links: set[str] | None = None) -> dict:
    """Bind the final audit to actual parameter outputs. The supply stage applies the cap once."""
    _check_outputs((network_path, draft_path, pt_audit_path), (audit_path,))
    if cap_kmh is not None and (not math.isfinite(cap_kmh) or cap_kmh <= 0):
        raise ValueError("Expected a positive speed cap in km/h or None")
    cap_ms = cap_kmh / 3.6 if cap_kmh is not None else math.inf
    roads = _combined_roads(network_path)
    counts = Counter(road_links=len(roads), supplemental_links=0, removed_links=0, capped_links=0)
    with ExitStack() as stack:
        audit = attributes._gzip_writer(stack, audit_path)
        for path, prefix in ((draft_path, ""), (pt_audit_path, SUPPLEMENT_PREFIX)):
            if prefix and not roads:
                break
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    key = prefix + row["link_id"]
                    if prefix and key not in roads:
                        continue
                    row["link_id"] = key
                    if not prefix and removed_bike_links and key in removed_bike_links:
                        if row.get("removed") or _modes(row["after"]["modes"]) != {"bike"}:
                            raise ValueError(f"Unexpected bike-only removal of {key!r}")
                        row.update(removed=True, removal_reason="bike_only", modes_before_composition="bike")
                        row["after"]["modes"] = ""
                        counts["bike_only_links_removed"] += 1
                    if row.get("removed"):
                        if key in roads:
                            raise ValueError(f"Removed link {key!r} survived composition")
                        counts["removed_links"] += 1
                        row.setdefault("conditional_tags", {})
                    else:
                        if key not in roads:
                            raise ValueError(f"Missing or duplicate combined road link {key!r}")
                        _complete_row(row, roads.pop(key), cap_ms, counts)
                        counts["supplemental_links"] += bool(prefix)
                    audit.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    if roads:
        raise ValueError(f"Missing static audit for {len(roads)} combined roads: {sorted(roads)[:5]}")
    return {"counts": dict(counts)}
