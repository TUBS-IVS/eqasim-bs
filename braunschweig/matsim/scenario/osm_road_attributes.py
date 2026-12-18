"""Derive the static attributes of one directed pt2matsim road link from OSM."""

from collections import Counter
from contextlib import ExitStack, closing
from copy import deepcopy
from dataclasses import dataclass
import gzip
import io
import json
import math
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from braunschweig.matsim.scenario import osm_road_source
from braunschweig.matsim.scenario.network_speed_cap import ROAD_MODES


_KMH_PER_MS = 3.6
# Keep the speed conventions of pt2matsim v22.3, including its rounding for mph and knots.
_SYMBOLIC_KMH = {"de:urban": 50, "de:rural": 100, "de:living_street": 10, "walk": 10, "none": 200}
_SPEED_DIVISORS = {None: _KMH_PER_MS, "kmh": _KMH_PER_MS, "km/h": _KMH_PER_MS,
                   "kph": _KMH_PER_MS, "mph": 2.237, "knots": 1.944}
_SPEED = re.compile(r"(\d+(?:\.\d+)?|\.\d+)\s*(km/h|kmh|kph|mph|knots)?")
_ALLOW = {"yes", "designated", "permissive", "official"}
_DENY = {"no", "private"}
_GENERAL_ACCESS = ("motor_vehicle", "vehicle", "access")
_MODE_ACCESS = {
    "car": ("motorcar", *_GENERAL_ACCESS),
    "truck": ("hgv", *_GENERAL_ACCESS),
    "bus": ("bus", "psv", *_GENERAL_ACCESS),
}
_BUSWAY_CLASSES = {"busway", "bus_guideway"}
STATIC_AUDIT_FILENAME = "supply_osm_links.jsonl.gz"


@dataclass(frozen=True)
class RoadClassDefaults:
    freespeed_ms: float
    lanes: float
    lane_capacity_veh_per_h: float
    oneway: bool
    freespeed_factor: float = 1.0


# The v22.3 converter's ptDefaultParams applies to surviving service ways with transit.
_TRANSIT_DEFAULTS = RoadClassDefaults(50 / _KMH_PER_MS, 1, 9999, False)


@dataclass
class RoadAttributes:
    freespeed_ms: float
    total_lanes: float
    general_lanes: float
    network_lanes: float
    capacity_veh_per_h: float
    modes: set[str]
    evidence: dict
    unresolved: dict
    conditional_tags: dict[str, str]


def _parameters(element):
    return {param.attrib["name"]: param.attrib["value"] for param in element.findall("param")}


def add_busway_defaults(config):
    """Keep busway classes in v22.3 using the existing unclassified road assumptions."""
    root = ET.fromstring(config)
    module = root.find("./module[@name='OsmConverter']")
    rows = module.findall("./parameterset[@type='wayDefaultParams']")
    highway_rows = {_parameters(row)["osmValue"]: row for row in rows
                    if _parameters(row)["osmKey"] == "highway"}
    for highway in sorted(_BUSWAY_CLASSES - highway_rows.keys()):
        row = deepcopy(highway_rows["unclassified"])
        row.find("param[@name='osmValue']").set("value", highway)
        row.find("param[@name='allowedTransportModes']").set("value", "bus")
        module.append(row)
    # Keep the header of the generated MATSim config, including its DTD declaration.
    return config[:config.index("<config>")] + ET.tostring(root, encoding="unicode")


def read_class_defaults(config_path):
    """Use the converter's generated configuration so class defaults have one source."""
    module = ET.parse(config_path).find("./module[@name='OsmConverter']")
    if module is None:
        raise ValueError(f"No OsmConverter module in {config_path}")
    params = _parameters(module)
    scale_speed = params.get("scaleMaxSpeed") == "true"
    defaults = {}
    for row in module.findall("./parameterset[@type='wayDefaultParams']"):
        values = _parameters(row)
        if values["osmKey"] != "highway":
            continue
        entry = RoadClassDefaults(
            freespeed_ms=float(values["freespeed"]),
            lanes=float(values["lanes"]),
            lane_capacity_veh_per_h=float(values["laneCapacity"]),
            oneway=values["oneway"] == "true",
            freespeed_factor=float(values["freespeedFactor"]) if scale_speed else 1.0,
        )
        if not all(math.isfinite(value) and value > 0 for value in
                   (entry.freespeed_ms, entry.lanes, entry.lane_capacity_veh_per_h, entry.freespeed_factor)):
            raise ValueError(f"Invalid road class defaults for {values['osmValue']} in {config_path}")
        defaults[values["osmValue"]] = entry
    if not defaults:
        raise ValueError(f"No road class defaults in {config_path}")
    return defaults


def _record(kind, rule, **details):
    return {"kind": kind, "rule": rule, **details}


def _problem(unresolved, tags, key, reason):
    unresolved[key] = {"value": tags.get(key), "reason": reason}


def lane_access_keys(tags, *, sumo):
    """Keep general vehicle/access keys even when bicycle access inherited them."""
    for key in tags:
        # SUMO retains bike on the network, but QSim does not route it on road lanes.
        if sumo and key.partition(":")[0] == "bicycle":
            continue
        yield key


def _speed_ms(value):
    value = value.strip().lower()
    if value in _SYMBOLIC_KMH:
        return _SYMBOLIC_KMH[value] / _KMH_PER_MS
    match = _SPEED.fullmatch(value)
    if match:
        speed = float(match[1]) / _SPEED_DIVISORS[match[2]]
        if math.isfinite(speed) and speed > 0:
            return speed
    return None


def _speed(tags, direction, defaults, unresolved):
    speeds = {}
    for key in ("maxspeed", "maxspeed:forward", "maxspeed:backward"):
        if key in tags:
            speed = _speed_ms(tags[key])
            if speed is None:
                _problem(unresolved, tags, key, "unsupported_static_speed")
            else:
                speeds[key] = speed
    for key in (f"maxspeed:{direction}", "maxspeed"):
        if key in speeds:
            return speeds[key] * defaults.freespeed_factor, _record("explicit", key, value=tags[key])
    return defaults.freespeed_ms * defaults.freespeed_factor, _record("defaulted", "pt2matsim_class")


def _is_oneway(tags, defaults, unresolved):
    key = "oneway"
    value = tags.get(key)
    if value in {"yes", "1", "true", "-1"}:
        return True
    if value in {"no", "0", "false"}:
        return False
    if value is not None:
        _problem(unresolved, tags, key, "unsupported_oneway")
    return defaults.oneway or tags.get("junction") == "roundabout"


def _count(tags, key, minimum, unresolved):
    if key not in tags:
        return None
    value = tags[key].strip()
    if re.fullmatch(r"[0-9]{1,6}", value) and int(value) >= minimum:
        return int(value)
    _problem(unresolved, tags, key, "unsupported_lane_count")
    return None


def _directional_count(tags, key, direction, oneway, unresolved, *, whole_lanes=False):
    opposite = "backward" if direction == "forward" else "forward"
    directed_key = f"{key}:{direction}"
    opposite_key = f"{key}:{opposite}"
    minimum = int(key == "lanes")
    directed = _count(tags, directed_key, minimum, unresolved)
    other = _count(tags, opposite_key, minimum, unresolved)
    total = _count(tags, key, minimum, unresolved)
    center = _count(tags, f"{key}:both_ways", 0, unresolved) or 0
    if directed is not None:
        if total is not None and (directed + center > total or
                                  other is not None and not oneway and directed + other + center != total):
            _problem(unresolved, tags, key, "inconsistent_directional_counts")
        return directed, _record("explicit", directed_key, value=directed)
    if total is None:
        return None, None
    if oneway:
        return total, _record("explicit", key, value=total)
    available = total - center
    if other is not None:
        remainder = available - other
        if remainder >= minimum:
            return remainder, _record("inferred", "subtract_opposite_and_center", tags=[key, opposite_key])
    elif key == "lanes" and available == 1 and center == 0:
        return 1, _record("inferred", "one_shared_lane", tags=[key])
    elif available >= 2 * minimum:
        rule = "symmetric_split"
        if available % 2:
            _problem(unresolved, tags, key, "unknown_directional_split")
            if whole_lanes:
                return None, None
        return available / 2, _record("inferred", rule, tags=[key])
    _problem(unresolved, tags, key, "inconsistent_directional_counts")
    return None, None


def _lane_vector(tags, key, direction, total, oneway, unresolved):
    for candidate in (f"{key}:{direction}", key):
        if candidate not in tags:
            continue
        if candidate == key and not oneway:
            _problem(unresolved, tags, key, "undirected_lane_positions")
            return None
        values = [value.strip().lower() for value in tags[candidate].split("|")]
        if len(values) == total and all(value in _ALLOW | _DENY | {""} for value in values):
            return candidate, values
        _problem(unresolved, tags, candidate, "unsupported_lane_access_vector")
    return None


def _lane_access(tags, keys, direction, total, oneway, unresolved):
    """Resolve each lane independently so empty child entries inherit the parent restriction."""
    result = {}
    for key in keys:
        vector = _lane_vector(tags, f"{key}:lanes", direction, total, oneway, unresolved)
        if vector is not None:
            source, values = vector
            for index, value in enumerate(values):
                if value:
                    result.setdefault(index, (value in _ALLOW, source))
    return result


def _reserved_lanes(tags, direction, oneway, unresolved, *, whole_lanes=False):
    counts = {}
    sources = {}
    for mode in ("bus", "psv", "taxi"):
        counts[mode], sources[mode] = _directional_count(
            tags, f"lanes:{mode}", direction, oneway, unresolved, whole_lanes=whole_lanes)
    positive = {mode: count for mode, count in counts.items() if count}
    if len(set(positive.values())) > 1 or ("taxi" in positive and len(positive) > 1):
        _problem(unresolved, tags, "reserved_lane_overlap", "unknown_overlap_of_reservation_counts")
    # Counts have no lane positions. Take the largest implied reservation rather than counting a lane twice.
    return max(positive.values(), default=0), max(counts["bus"] or 0, counts["psv"] or 0), {
        mode: source for mode, source in sources.items() if source is not None
    }


def _way_access(tags, keys, direction, unresolved):
    pending = None
    for key in keys:
        for candidate in (f"{key}:{direction}", key):
            if candidate not in tags:
                continue
            value = tags[candidate].strip().lower()
            if value in _ALLOW | _DENY:
                if pending is not None:
                    allowed = False if value in _DENY else None
                    return allowed, {**pending, "fallback_rule": candidate}
                return value in _ALLOW, _record("explicit", candidate, value=tags[candidate])
            _problem(unresolved, tags, candidate, "access_requires_context")
            if pending is None:
                pending = _record("unresolved", candidate, value=tags[candidate])
    return None, pending or _record("defaulted", "converter_modes")


def derive_attributes(tags, direction, defaults, converter_modes, *, sumo=False, sumo_denied_lanes=None):
    """Resolve road supply in travel direction, using zero-based lane positions from the left."""
    if direction not in {"forward", "backward"}:
        raise ValueError(f"Unknown OSM direction {direction!r}")
    unresolved = {}
    speed, speed_evidence = _speed(tags, direction, defaults, unresolved)
    oneway = _is_oneway(tags, defaults, unresolved)
    total, lane_evidence = _directional_count(tags, "lanes", direction, oneway, unresolved, whole_lanes=sumo)
    if total is None:
        total, lane_evidence = defaults.lanes, _record("defaulted", "sumo_native" if sumo else "pt2matsim_class")
    reserved, bus_reserved, reservation_sources = _reserved_lanes(
        tags, direction, oneway, unresolved, whole_lanes=sumo)
    if reserved > total:
        _problem(unresolved, tags, "reserved_lanes", "reservation_exceeds_directional_total")
        reserved, bus_reserved = 0, 0

    modes = set(converter_modes)
    access_evidence = {}
    available = {}
    busway = tags.get("highway") in _BUSWAY_CLASSES
    for mode, keys in _MODE_ACCESS.items():
        allowed, evidence = _way_access(tags, keys, direction, unresolved)
        lane_keys = keys
        if sumo and allowed is False:
            # A general motor_vehicle:lanes=yes cannot reopen hgv=no or bus=no.
            restriction = evidence.get("fallback_rule", evidence["rule"]).split(":")[0]
            lane_keys = keys[:keys.index(restriction) + 1]
        lane_access = _lane_access(tags, lane_keys, direction, total, oneway, unresolved)
        if sumo:
            candidate = mode in converter_modes
        elif mode == "car":
            candidate = bool(modes & {"car", "car_passenger"})
        elif mode == "truck":
            candidate = "truck" in modes or "car" in converter_modes
        else:
            bus_access_tags = {"bus", "psv", f"bus:{direction}", f"psv:{direction}"}
            explicit_bus_access = allowed is True and evidence["rule"] in bus_access_tags
            bus_lane_access = any(allowed and tag.split(":")[0] in {"bus", "psv"}
                                  for allowed, tag in lane_access.values())
            candidate = mode in modes or busway or explicit_bus_access or bus_reserved > 0 or bus_lane_access

        explicit_mode_access = evidence["rule"] in (keys[0], f"{keys[0]}:{direction}")
        if busway and mode in {"car", "truck"} and not explicit_mode_access:
            allowed = False
            evidence = _record("inferred", "highway_busway")
            if sumo:
                lane_access = {i: item for i, item in lane_access.items() if item[1].split(":")[0] == keys[0]}
        if sumo:
            evidence["sumo_allowed"] = candidate
        denied = {index for index, (permit, _) in lane_access.items() if not permit}
        excluded = (sumo_denied_lanes or {}).get(mode, ())
        if excluded:
            evidence["sumo_denied_positions"] = [index + 1 for index in excluded]
            if total == defaults.lanes:
                denied.update(excluded)
            else:
                # The two lane orders cannot be overlaid. Bound supply by
                # each source separately without guessing which lanes overlap.
                _problem(unresolved, tags, "lanes", "sumo_osm_lane_count_mismatch")
        if allowed is False:
            usable = sum(permit and index not in denied for index, (permit, _) in lane_access.items())
        elif mode == "bus":
            usable = total - max(len(denied), reserved - bus_reserved)
        else:
            usable = total - max(reserved, len(denied))
        if excluded and total != defaults.lanes:
            usable = min(usable, defaults.lanes - len(excluded))
        # SUMO can apply the class default or access=no despite a more specific
        # OSM exception. A general access=yes or vehicle=yes is insufficient.
        if (sumo and not candidate and usable > 0 and mode in {"car", "truck"} and allowed is True
                and evidence["value"].strip().lower() == "yes"
                and evidence["rule"].split(":")[0] in {keys[0], "motor_vehicle"}):
            candidate = True
            evidence["override"] = "explicit_osm_motor_access"
        if lane_access:
            evidence["lane_access"] = {index + 1: {"allowed": allowed, "tag": source}
                                       for index, (allowed, source) in lane_access.items()}
        available[mode] = usable if candidate else 0
        access_evidence[mode] = {**evidence, "allowed": available[mode] > 0, "usable_lanes": available[mode]}
        if available[mode] <= 0:
            modes.discard(mode)
            if mode == "car":
                modes.discard("car_passenger")
        elif mode == "car" and sumo:
            modes.update(("car", "car_passenger"))
        elif mode != "car":
            modes.add(mode)

    if sumo and "bike" in modes:
        # A bus exception to access=no does not automatically permit bicycles.
        allowed, _ = _way_access(tags, ("bicycle", "vehicle", "access"), direction, unresolved)
        if allowed is False:
            modes.remove("bike")

    general = max(available["car"], available["truck"])
    network_lanes = general or available["bus"] or total
    evidence = {
        "freespeed": speed_evidence,
        "total_lanes": lane_evidence,
        "general_lanes": _record("inferred", "static_access_and_reservations",
                                 reserved_count=reserved, reservations=reservation_sources),
        "access": access_evidence,
        "capacity": _record("inferred", "usable_lanes_times_sumo_lane_capacity" if sumo
                            else "usable_lanes_times_pt2matsim_class_capacity",
                            lane_capacity_veh_per_h=defaults.lane_capacity_veh_per_h),
    }
    conditional = {key: value for key, value in tags.items() if "conditional" in key.split(":")}
    return RoadAttributes(speed, total, general, network_lanes, network_lanes * defaults.lane_capacity_veh_per_h,
                          modes, evidence, unresolved, conditional)


def _output_values(result):
    return {
        "freespeed": result.freespeed_ms,
        "permlanes": result.network_lanes,
        "capacity": result.capacity_veh_per_h,
        "modes": ",".join(sorted(result.modes)),
    }


def _gzip_writer(stack, path, compresslevel=9):
    raw = stack.enter_context(open(path, "wb"))
    compressed = stack.enter_context(gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0,
                                                  compresslevel=compresslevel))
    return stack.enter_context(io.TextIOWrapper(compressed, encoding="utf-8", newline="\n"))


def _count_evidence(counts, evidence):
    for quantity, detail in evidence.items():
        if "kind" in detail:
            counts[quantity][detail["kind"]] += 1
        else:
            for mode, access in detail.items():
                counts[f"{quantity}_{mode}"][access["kind"]] += 1


def directed_source(binding):
    """Use the same routing endpoints and directed OSM identity in both static audits."""
    provenance = {
        "status": binding.status,
        "osm_way_id": binding.osm_way_id,
        "from_node": binding.from_node,
        "to_node": binding.to_node,
    }
    if binding.segment is None:
        return provenance, None
    segment = binding.segment
    provenance.update(segment.identity._asdict(), match_method=binding.match_method,
                      start_index=segment.start_index, end_index=segment.end_index)
    return provenance, segment.way.tags


def enrich_network(osm_path, config_path, network_path, output_path, audit_path, cap_kmh, *,
                   osm_source=None, compresslevel=9):
    """Bind the unmodified converter links to their recorded source positions and enrich them."""
    defaults = read_class_defaults(config_path)
    source = osm_source if osm_source is not None else osm_road_source.read_osm_source(osm_path)
    with closing(osm_road_source.iter_link_sources(source, network_path)) as bindings:
        def resolve(link):
            binding = next(bindings, None)
            if binding is None or binding.link_id != link.get("id"):
                raise ValueError(f"Directed source reader is out of sync at link {link.get('id')!r}")
            if binding.status == "not_road":
                return None
            return directed_source(binding)

        report = rewrite_network(network_path, output_path, audit_path, resolve, defaults, cap_kmh,
                                 compresslevel=compresslevel)
        if next(bindings, None) is not None:
            raise ValueError("Directed source reader returned more links than the converter network contains")
        return report


def _rewrite_links(source, target, transform):
    """Write one link per start-tag line for the downstream legacy cap."""
    target.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<!DOCTYPE network SYSTEM "http://www.matsim.org/files/dtd/network_v2.dtd">\n')
    ancestors = []
    for event, element in ET.iterparse(source, events=("start", "end")):
        if event == "start":
            ancestors.append(element)
        depth = len(ancestors)
        section = depth == 1 or depth == 2 and element.tag in {"nodes", "links"}
        if event == "start":
            if section:
                attributes = "".join(f' {name}={quoteattr(value)}' for name, value in element.attrib.items())
                target.write(f"<{element.tag}{attributes}>\n")
            continue
        if section:
            target.write(f"</{element.tag}>\n")
        elif depth == 2 or depth == 3 and ancestors[-2].tag in {"nodes", "links"}:
            if element.tag != "link" or transform(element):
                element.tail = None
                target.write(ET.tostring(element, encoding="unicode") + "\n")
        else:
            ancestors.pop()
            continue
        ancestors.pop()
        if ancestors:
            ancestors[-1].remove(element)


def rewrite_network(network_path, output_path, audit_path, resolve, class_defaults, cap_kmh, *, compresslevel=9):
    """Apply static values and write the provenance of each resolved or unmatched road link.

    The directed source resolver receives the converter link XML element and returns
    its provenance and the source way's tags, or provenance and None for an
    unresolved link. It returns None for links outside the road enrichment.
    """
    counts = Counter()
    unresolved_reasons = Counter()
    evidence_counts = {quantity: Counter() for quantity in
                       ("freespeed", "total_lanes", "general_lanes", "capacity", "access_car",
                        "access_truck", "access_bus")}
    changed = Counter()
    unresolved_ways = set()

    def transform(link):
        counts["links_seen"] += 1
        source = resolve(link)
        if source is None:
            return True
        provenance, tags = source
        counts["road_links_seen"] += 1
        before = {key: link.attrib[key] for key in ("freespeed", "permlanes", "capacity", "modes")}
        modes = {mode.strip() for mode in before["modes"].split(",") if mode.strip()}
        highway = tags.get("highway") if tags is not None else None
        profile = "pt2matsim_class"
        defaults = class_defaults.get(highway)
        if defaults is None and highway == "service" and "pt" in modes:
            defaults = _TRANSIT_DEFAULTS
            profile = "pt2matsim_transit"
            counts["transit_default_road_links"] += 1
        row = {"link_id": link.attrib["id"], "source": provenance, "highway": highway, "before": before}
        keep = True
        if defaults is None:
            reason = provenance["status"] if tags is None else "unsupported_highway_class"
            row["unresolved"] = {"source": {"reason": reason, "value": highway}}
            counts["legacy_road_links"] += 1
        else:
            counts["derived_road_links"] += 1
            result = derive_attributes(tags, provenance["direction"], defaults, modes)
            values = _output_values(result)
            for key, value in values.items():
                different = (modes != result.modes) if key == "modes" else (float(before[key]) != value)
                if different:
                    changed[key] += 1
                    link.set(key, str(value))
            after = dict(values)
            if cap_kmh is not None and result.modes & ROAD_MODES and result.freespeed_ms > cap_kmh / _KMH_PER_MS:
                after["freespeed"] = cap_kmh / _KMH_PER_MS
                result.evidence["freespeed"]["final_rule"] = "car_max_freespeed_kmh"
            keep = bool(result.modes)
            counts["removed_links"] += int(not keep)
            counts["links_with_conditional_tags"] += int(bool(result.conditional_tags))
            row.update(class_profile=profile, after=after, removed=not keep,
                       freespeed_before_cap_ms=result.freespeed_ms, total_lanes=result.total_lanes,
                       general_lanes=result.general_lanes, evidence=result.evidence,
                       unresolved=result.unresolved, conditional_tags=result.conditional_tags)
            _count_evidence(evidence_counts, result.evidence)
        if row["unresolved"]:
            counts["road_links_with_unresolved_values"] += 1
            if provenance.get("osm_way_id") is not None:
                unresolved_ways.add(provenance["osm_way_id"])
            unresolved_reasons.update(item["reason"] for item in row["unresolved"].values())
        audit.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
        return keep

    with ExitStack() as stack:
        source = stack.enter_context(gzip.open(network_path, "rb"))
        network = _gzip_writer(stack, output_path, compresslevel)
        audit = _gzip_writer(stack, audit_path, compresslevel)
        _rewrite_links(source, network, transform)

    total = counts["road_links_seen"]
    count_keys = ("links_seen", "road_links_seen", "legacy_road_links", "derived_road_links",
                  "transit_default_road_links", "road_links_with_unresolved_values", "removed_links",
                  "links_with_conditional_tags")
    return {
        "counts": {key: counts[key] for key in count_keys},
        "shares": {key: counts[key] / total if total else None
                   for key in ("derived_road_links", "legacy_road_links", "road_links_with_unresolved_values")},
        "unresolved_ways": len(unresolved_ways),
        "unresolved_reasons": dict(unresolved_reasons),
        "evidence": {quantity: dict(count) for quantity, count in evidence_counts.items()},
        "changes_before_cap": dict(changed),
    }
