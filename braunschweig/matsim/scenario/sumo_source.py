"""Capture directed OSM positions on the native SUMO MATSim graph."""

import gzip
import logging
import re
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from braunschweig.matsim.scenario.osm_road_attributes import _gzip_writer, _rewrite_links
from braunschweig.matsim.scenario.osm_road_source import (
    DirectedSegment,
    _EXPLICIT_ONEWAY,
    _numeric_id,
    _ordered_candidates,
    _xml_records,
    read_osm_source,
)


logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Edge:
    start: str
    end: str
    orig_id: str
    orig_from: str
    orig_to: str
    allows_bus: bool
    allows_tram: bool | None = None
    track_ends: tuple[int, int] | None = None
    status: str = ""
    highway: str | None = None
    segment: DirectedSegment | None = None


def _allows(element, inherited, mode):
    if "allow" in element.attrib and "disallow" in element.attrib:
        raise ValueError(f"Conflicting SUMO permissions on {element.tag} {element.get('id')!r}")
    if "allow" in element.attrib:
        return bool({mode, "all"}.intersection(element.attrib["allow"].split()))
    if "disallow" in element.attrib:
        return not {mode, "all"}.intersection(element.attrib["disallow"].split())
    return inherited


def _permits(element, lanes, defaults, mode):
    inherited = _allows(element, defaults.get(mode, True), mode)
    return any(_allows(lane, inherited, mode) for lane in lanes)


def _origins(element, key):
    # origId can occur on every lane as well as on the parent edge.
    return " ".join(dict.fromkeys(
        value for param in element.iter("param") if param.get("key") == key
        for value in param.attrib["value"].split()
    ))


def _read_edges(path):
    edges = {}
    types = {}
    members = {}
    retained = set()
    records = {1: {"type", "edge", "junction", "connection", "tlLogic"}}
    for element in _xml_records(path, "net", records):
        if element.tag == "type":
            # SUMO allows every vClass if none of type, edge or lane restricts it.
            types[element.attrib["id"]] = {m: _allows(element, True, m) for m in ("bus", "tram")}
        elif element.tag == "junction":
            origins = _origins(element, "origId")
            if origins:
                nodes = frozenset(_numeric_id(value) for value in origins.split())
                members[element.attrib["id"]] = nodes
                retained.update(nodes)
            elif (node := _numeric_id(element.attrib["id"])) is not None:
                retained.add(node)
        elif element.tag == "edge":
            key = element.attrib["id"]
            if key in edges:
                raise ValueError(f"Duplicate SUMO edge {key!r}")
            kind = element.get("type", "")
            defaults = types.get(kind, {})
            lanes = element.findall("lane")
            if not lanes:
                raise ValueError(f"SUMO edge {key!r} has no lanes")
            edge = _Edge(
                element.attrib["from"], element.attrib["to"], _origins(element, "origId"),
                _origins(element, "origFrom"), _origins(element, "origTo"),
                _permits(element, lanes, defaults, "bus"),
                _permits(element, lanes, defaults, "tram") if "railway.tram" in kind.split("|") else None,
            )
            edges[key] = edge
            for value in (edge.orig_from or edge.start, edge.orig_to or edge.end):
                node = _numeric_id(value)
                if node is not None:
                    retained.add(node)
    if not edges:
        raise ValueError(f"No SUMO road edges in {path}")
    return edges, members, retained


def _endpoint(routing_node, original, members, way):
    # The junction's origId lists the actual join members. Never parse a
    # cluster name or choose the geographically nearest junction member.
    joined = members.get(routing_node)
    if original:
        node = _numeric_id(original)
        if node is None:
            return None, "ambiguous_endpoint"
        if joined is not None and node not in joined:
            return None, "endpoint_conflict"
        if joined is None and _numeric_id(routing_node) not in (None, node):
            return None, "endpoint_conflict"
        return node, None
    if joined is not None:
        if None in joined:
            return None, "ambiguous_endpoint"
        candidates = joined.intersection(way.node_ids)
        if len(candidates) != 1:
            return None, "ambiguous_endpoint" if candidates else "endpoint_conflict"
        return next(iter(candidates)), None
    node = _numeric_id(routing_node)
    return node, None if node is not None else "missing_endpoint"


def _resolve(key, edge, source, members, retained):
    if not edge.orig_id:
        return "missing_orig_id", None
    if " " in edge.orig_id:
        return "ambiguous_orig_id", None
    way_id = _numeric_id(edge.orig_id)
    if way_id is None:
        return "invalid_orig_id", None
    way = source.ways.get(way_id)
    if way is None:
        return "missing_way", None
    if "highway" not in way.tags:
        # A bus may use a tram track through a joined junction. Preserve the
        # proven original nodes without claiming a directed highway segment.
        if way.tags.get("railway") == "tram":
            start, _ = _endpoint(edge.start, edge.orig_from, members, way)
            end, _ = _endpoint(edge.end, edge.orig_to, members, way)
            if (start in source.nodes and end in source.nodes and start != end
                    and start in way.node_ids and end in way.node_ids):
                edge.track_ends = (start, end)
        return "not_road", None
    # Facility placement excludes motorways, trunk roads and ramps by this
    # way-level class. It is independent of the direction of the segment.
    edge.highway = way.tags["highway"]
    start, error = _endpoint(edge.start, edge.orig_from, members, way)
    if error:
        return error, None
    end, error = _endpoint(edge.end, edge.orig_to, members, way)
    if error:
        return error, None

    # netconvert preserves shape points inside an edge but splits ways at
    # junctions. The signed native ID can disambiguate opposite directions on
    # a closed way. A #suffix is not an index into the OSM node list.
    candidates = list(_ordered_candidates(way, start, end, retained))
    if not candidates:
        return "no_segment", None
    oneway = _EXPLICIT_ONEWAY.get(way.tags.get("oneway", ""))
    if oneway:
        candidates = [s for s in candidates if s.direction == oneway]
    native = re.fullmatch(r"-?(\d+)(?:#\d+)?", key)
    if native and native[1] == edge.orig_id:
        direction = "backward" if key.startswith("-") else "forward"
        candidates = [s for s in candidates if s.direction == direction]
    if not candidates:
        return "direction_conflict", None
    if len(candidates) != 1:
        return "ambiguous_segment", None
    segment, = candidates
    if any(node not in source.nodes for node in segment.node_ids):
        return "missing_source_node", None
    return "resolved", segment


def _bind(edges, members, retained, source):
    by_position = {}
    for key, edge in edges.items():
        edge.status, edge.segment = _resolve(key, edge, source, members, retained)
        if edge.segment is not None:
            segment = edge.segment
            identity = (segment.way.way_id, segment.start_index, segment.end_index)
            previous = by_position.setdefault(identity, edge)
            if previous is not edge:
                # Neither occurrence can be uniquely rebound after mapping.
                previous.status = edge.status = "duplicate_segment"
                previous.segment = edge.segment = None


def _annotate_link(link, edge):
    attributes = link.find("attributes")
    if attributes is None:
        attributes = ET.SubElement(link, "attributes")
    existing = {attr.get("name") for attr in attributes.iterfind("attribute")}

    def add(name, value, kind="String"):
        if name in existing:
            raise ValueError(f"Native MATSim link {link.get('id')!r} already has {name}")
        ET.SubElement(attributes, "attribute", {"name": name, "class": "java.lang." + kind}).text = str(value)

    add("sumo:allowsBus", str(edge.allows_bus).lower(), "Boolean")
    add("sumo:sourceStatus", edge.status)
    if edge.orig_id:
        add("sumo:origId", edge.orig_id)
    if edge.allows_tram is not None:
        add("sumo:allowsTram", str(edge.allows_tram).lower(), "Boolean")
    if edge.highway:
        add("osm:way:highway", edge.highway)
    segment = edge.segment
    if segment is not None:
        add("osm:way:id", segment.way.way_id, "Long")
        add("osm:way:startIndex", segment.start_index, "Integer")
        add("osm:way:endIndex", segment.end_index, "Integer")
        start, end = segment.identity.start_osm_node, segment.identity.end_osm_node
    elif edge.track_ends is not None:
        start, end = edge.track_ends
    else:
        return
    if str(start) != edge.start:
        add("sumo:origFrom", start, "Long")
    if str(end) != edge.end:
        add("sumo:origTo", end, "Long")


def annotate(*, osm_path: Path, sumo_path: Path, network_path: Path, output_path: Path,
             osm_source=None, compresslevel=9) -> dict:
    """Write the native MATSim graph with directed source evidence and SUMO bus access."""
    if output_path.resolve() in {path.resolve() for path in (osm_path, sumo_path, network_path)}:
        raise ValueError("SUMO annotation requires a separate output file")
    edges, members, retained = _read_edges(sumo_path)
    _bind(edges, members, retained, osm_source if osm_source is not None else read_osm_source(osm_path))
    total = len(edges)
    counts = Counter(links_seen=total, resolved_links=0, unresolved_links=0, joined_links=0,
                     junction_membership_links=0, bus_allowed_links=0)
    reasons = Counter()

    def transform(link):
        key = link.attrib["id"]
        edge = edges.pop(key, None)
        if edge is None or (edge.start, edge.end) != (link.attrib["from"], link.attrib["to"]):
            raise ValueError(f"Native MATSim link {key!r} has no unique SUMO edge with matching endpoints")
        _annotate_link(link, edge)
        counts["bus_allowed_links"] += edge.allows_bus
        if edge.segment is None:
            counts["unresolved_links"] += 1
            reasons[edge.status] += 1
        else:
            counts["resolved_links"] += 1
            identity = edge.segment.identity
            joined_start = str(identity.start_osm_node) != edge.start
            joined_end = str(identity.end_osm_node) != edge.end
            counts["joined_links"] += joined_start or joined_end
            counts["junction_membership_links"] += (
                (joined_start and not edge.orig_from) or (joined_end and not edge.orig_to)
            )
        return True

    with ExitStack() as stack:
        source = stack.enter_context(gzip.open(network_path, "rb"))
        _rewrite_links(source, _gzip_writer(stack, output_path, compresslevel), transform)
    if edges:
        raise ValueError(f"Native MATSim network lacks {len(edges)} SUMO edges, including {next(iter(edges))!r}")
    if reasons:
        logger.warning("Unresolved OSM positions on %d of %d SUMO links: %s", counts["unresolved_links"], total,
                       dict(reasons))
    if counts["junction_membership_links"]:
        logger.warning("Used unique junction membership without explicit endpoints on %d of %d joined links",
                       counts["junction_membership_links"], counts["joined_links"])
    return {
        "counts": dict(counts),
        "shares": {key: counts[key] / total for key in
                   ("resolved_links", "unresolved_links", "junction_membership_links")},
        "unresolved_reasons": dict(reasons),
    }
