"""Directed OSM provenance for pt2matsim and SUMO road links."""

import gzip
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from itertools import pairwise
from types import MappingProxyType
from typing import Iterator, Literal, Mapping, NamedTuple


Direction = Literal["forward", "backward"]
_EMPTY_TAGS: Mapping[str, str] = MappingProxyType({})
_WAY_ID_ATTRIBUTE = "osm:way:id"
_START_INDEX_ATTRIBUTE = "osm:way:startIndex"
_END_INDEX_ATTRIBUTE = "osm:way:endIndex"
_EXPLICIT_ONEWAY = {"yes": "forward", "true": "forward", "1": "forward", "-1": "backward"}


@dataclass(frozen=True, slots=True)
class OsmNode:
    longitude: float
    latitude: float
    tags: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class OsmWay:
    way_id: int
    node_ids: tuple[int, ...]
    tags: Mapping[str, str]


class RestrictionMember(NamedTuple):
    element_type: str
    ref: int
    role: str


@dataclass(frozen=True, slots=True)
class OsmRestriction:
    relation_id: int
    members: tuple[RestrictionMember, ...]
    tags: Mapping[str, str]
    missing_members: tuple[RestrictionMember, ...]

    @property
    def is_complete(self) -> bool:
        """Check source membership; movement rules still need to check topology and tags."""
        if self.missing_members:
            return False
        roles = {role: [] for role in ("from", "via", "to")}
        for member in self.members:
            if member.role not in roles:
                return False
            roles[member.role].append(member.element_type)
        return (
            bool(roles["from"] and roles["via"] and roles["to"])
            and all(kind == "way" for kind in roles["from"] + roles["to"])
            and (roles["via"] == ["node"] or all(kind == "way" for kind in roles["via"]))
        )


@dataclass(frozen=True, slots=True)
class OsmSource:
    nodes: Mapping[int, OsmNode]
    ways: Mapping[int, OsmWay]
    restrictions: Mapping[int, OsmRestriction]

    def complete_restrictions(self) -> Iterator[OsmRestriction]:
        """Yield candidates for movement checks, excluding partial and malformed relations."""
        return (restriction for restriction in self.restrictions.values() if restriction.is_complete)


class DirectedIdentity(NamedTuple):
    osm_way_id: int
    start_osm_node: int
    end_osm_node: int
    direction: Direction


@dataclass(frozen=True, slots=True)
class DirectedSegment:
    way: OsmWay
    start_index: int
    end_index: int

    @property
    def direction(self) -> Direction:
        return "forward" if self.start_index < self.end_index else "backward"

    @property
    def identity(self) -> DirectedIdentity:
        return DirectedIdentity(
            self.way.way_id, self.way.node_ids[self.start_index],
            self.way.node_ids[self.end_index], self.direction,
        )

    @property
    def node_ids(self) -> tuple[int, ...]:
        """All source nodes along the segment in travel order, including shape points."""
        if self.start_index < self.end_index:
            return self.way.node_ids[self.start_index:self.end_index + 1]
        return self.way.node_ids[self.end_index:self.start_index + 1][::-1]

    def directional_tag(self, key: str) -> str | None:
        """Read the explicit tag suffixed by direction in the source way's node order."""
        return self.way.tags.get(f"{key}:{self.direction}")


@dataclass(frozen=True, slots=True)
class LinkSource:
    link_id: str
    from_node: str
    to_node: str
    osm_way_id: int | None
    status: str
    segment: DirectedSegment | None = None
    candidates: tuple[DirectedSegment, ...] = ()
    match_method: str | None = None


def _xml_records(path, root_tag, record_paths):
    """Stream complete records and release each record after its consumer has read it."""
    opener = gzip.open if os.fspath(path).endswith(".gz") else open
    with opener(path, "rb") as stream:
        stack = []
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                if not stack and element.tag != root_tag:
                    raise ValueError(f"{path}: expected <{root_tag}>, got <{element.tag}>")
                stack.append(element)
                continue
            stack.pop()
            selected = len(stack) in record_paths and element.tag in record_paths[len(stack)]
            if selected:
                yield element
            # SUMO lists junctions before connections. Retaining those skipped
            # siblings makes every following remove() scan the entire junction list.
            if selected or len(stack) == 1:
                stack[-1].remove(element)


def _tags(element):
    return {tag.attrib["k"]: tag.attrib["v"] for tag in element.iterfind("tag")} or _EMPTY_TAGS


def read_osm_source(path) -> OsmSource:
    """Read the same clipped OSM XML or XML.gz snapshot passed to the converter."""
    nodes = {}
    ways = {}
    restrictions = {}
    for element in _xml_records(path, "osm", {1: {"node", "way", "relation"}}):
        osm_id = int(element.attrib["id"])
        tags = _tags(element)
        if element.tag == "node":
            nodes[osm_id] = OsmNode(float(element.attrib["lon"]), float(element.attrib["lat"]), tags)
        elif element.tag == "way":
            node_ids = tuple(int(node.attrib["ref"]) for node in element.iterfind("nd"))
            ways[osm_id] = OsmWay(osm_id, node_ids, tags)
        elif tags.get("type", "").split(":")[0] == "restriction":
            restrictions[osm_id] = (
                tags,
                tuple(RestrictionMember(member.attrib["type"], int(member.attrib["ref"]), member.attrib["role"])
                      for member in element.iterfind("member")),
            )

    available = {"node": nodes, "way": ways, "relation": restrictions}
    checked = {
        osm_id: OsmRestriction(
            osm_id, members, tags,
            tuple(member for member in members if member.ref not in available.get(member.element_type, ())),
        )
        for osm_id, (tags, members) in restrictions.items()
    }
    return OsmSource(nodes, ways, checked)


def _numeric_id(value):
    if value is not None:
        try:
            return int(value)
        except ValueError:
            pass
    return None


def _routing_id(value):
    """Keep numeric OSM IDs comparable to way nodes and joined junction names intact."""
    node_id = _numeric_id(value)
    return value if node_id is None else node_id


def _ordered_candidates(way, start, end, network_nodes):
    # pt2matsim uses OSM node IDs directly and ignores consecutive duplicates. Links
    # can skip removed shape nodes but cannot skip a node retained in the network.
    retained = (
        index for index, node_id in enumerate(way.node_ids)
        if node_id in network_nodes and (index == 0 or node_id != way.node_ids[index - 1])
    )
    for left, right in pairwise(retained):
        endpoints = (way.node_ids[left], way.node_ids[right])
        if endpoints == (start, end):
            yield DirectedSegment(way, left, right)
        if endpoints == (end, start):
            yield DirectedSegment(way, right, left)


def _associate(source, link, network_nodes, require_captured):
    start, end = link.attrib["from"], link.attrib["to"]
    attributes = {attribute.attrib["name"]: attribute.text for attribute in link.iterfind("attributes/attribute")}
    way_id = _numeric_id(attributes.get(_WAY_ID_ATTRIBUTE))
    sumo_status = attributes.get("sumo:sourceStatus")
    if sumo_status and sumo_status != "resolved":
        # A known way still matters for auditing conditional tags. Never retry
        # an unresolved SUMO occurrence via legacy endpoint matching.
        origin = _numeric_id(attributes.get("sumo:origId"))
        return LinkSource(link.attrib["id"], start, end, origin, sumo_status)
    provenance = (link.attrib["id"], start, end, way_id)
    if way_id is None:
        return LinkSource(*provenance, "missing_way_id")
    way = source.ways.get(way_id)
    if way is None:
        return LinkSource(*provenance, "missing_way")
    if "highway" not in way.tags:
        return LinkSource(*provenance, "not_road")
    if _routing_id(start) not in network_nodes or _routing_id(end) not in network_nodes:
        return LinkSource(*provenance, "missing_endpoint")
    # A joined SUMO junction is a routing node, while the positions refer
    # to the original OSM nodes on the two incident ways.
    start_id = _numeric_id(attributes.get("sumo:origFrom", start))
    end_id = _numeric_id(attributes.get("sumo:origTo", end))
    if start_id is None or end_id is None:
        return LinkSource(*provenance, "missing_endpoint")
    if sumo_status and _numeric_id(attributes.get("sumo:origId")) != way_id:
        return LinkSource(*provenance, "invalid_source_positions")

    direction = _EXPLICIT_ONEWAY.get(way.tags.get("oneway", ""))
    if _START_INDEX_ATTRIBUTE in attributes or _END_INDEX_ATTRIBUTE in attributes:
        start_index = _numeric_id(attributes.get(_START_INDEX_ATTRIBUTE))
        end_index = _numeric_id(attributes.get(_END_INDEX_ATTRIBUTE))
        if (
            start_index is None or end_index is None or start_index == end_index
            or not 0 <= start_index < len(way.node_ids) or not 0 <= end_index < len(way.node_ids)
            or (way.node_ids[start_index], way.node_ids[end_index]) != (start_id, end_id)
        ):
            return LinkSource(*provenance, "invalid_source_positions")
        segment = DirectedSegment(way, start_index, end_index)
        if direction and segment.direction != direction:
            return LinkSource(*provenance, "direction_conflict", candidates=(segment,))
        return _resolved_record(source, provenance, segment, "converter")
    if require_captured or sumo_status:
        return LinkSource(*provenance, "missing_source_positions")

    candidates = tuple(_ordered_candidates(way, start_id, end_id, network_nodes))
    if not candidates:
        return LinkSource(*provenance, "no_segment")
    eligible = tuple(candidate for candidate in candidates if not direction or candidate.direction == direction)
    if not eligible:
        return LinkSource(*provenance, "direction_conflict", candidates=candidates)
    if len(eligible) > 1:
        return LinkSource(*provenance, "ambiguous_segment", candidates=eligible)
    segment, = eligible
    return _resolved_record(source, provenance, segment, "ordered_topology")


def _resolved_record(source, provenance, segment, method):
    if any(node_id not in source.nodes for node_id in segment.node_ids):
        return LinkSource(*provenance, "missing_source_node", candidates=(segment,))
    return LinkSource(*provenance, "resolved", segment, match_method=method)


def iter_link_sources(source: OsmSource, network_path, *, require_captured=True) -> Iterator[LinkSource]:
    """Read pre-mapping converter links and report their directed provenance.

    MATSim link IDs only identify the output records. Legacy networks can opt in to
    ordered-topology matching. Ambiguous legacy occurrences remain unresolved.
    """
    for _, binding in iter_links_with_sources(source, network_path, require_captured=require_captured):
        yield binding


def iter_links_with_sources(source: OsmSource, network_path, *, require_captured=True):
    """Yield each XML link and its directed source together from a single read."""
    network_nodes = set()
    for element in _xml_records(network_path, "network", {2: {"node", "link"}}):
        if element.tag == "node":
            network_nodes.add(_routing_id(element.attrib["id"]))
        else:
            yield element, _associate(source, element, network_nodes, require_captured)
