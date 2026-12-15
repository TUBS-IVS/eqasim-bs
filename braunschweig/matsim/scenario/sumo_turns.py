"""Restore general via-node restrictions on the directed SUMO road graph."""

from collections import defaultdict
from itertools import pairwise
import json
from typing import NamedTuple
from xml.etree import ElementTree as ET

from braunschweig.matsim.scenario.osm_road_source import _xml_records


_ROAD_MODES = ("car", "car_passenger", "truck")
_TURN_CLASS = "org.matsim.core.network.turnRestrictions.DisallowedNextLinks"


class _Step(NamedTuple):
    """One directed OSM segment at a turn, optionally a surviving boundary link."""

    way: int
    start: int
    end: int
    link: str | None = None


def _joined_sections(source, sumo_path, via_nodes):
    """Recover internal OSM sections only between certified members of the same join."""
    members = {}
    sections = defaultdict(list)
    uncertain = set()
    if sumo_path is None or not via_nodes:
        return members, sections, uncertain

    retained = set()
    non_motor = set()
    for record in _xml_records(sumo_path, "net", {1: {"type", "junction"}}):
        key = record.attrib["id"]
        if record.tag == "type":
            allowed = set(record.get("allow", "").split())
            if allowed and allowed <= {"pedestrian", "bicycle"}:
                non_motor.add(key.removeprefix("highway."))
            continue
        if key.isdecimal():
            retained.add(int(key))
        nodes = {int(value) for param in record.iterfind("param[@key='origId']")
                 for value in param.attrib["value"].split() if value.isdecimal()}
        retained.update(nodes)
        if not nodes.isdisjoint(via_nodes):
            for node in nodes:
                if members.setdefault(node, key) != key:
                    raise ValueError(f"OSM node {node} belongs to conflicting SUMO junctions")

    if not members:
        return members, sections, uncertain
    for way in source.ways.values():
        if "highway" not in way.tags or members.keys().isdisjoint(way.node_ids):
            continue
        # A walking or cycling path is not a motor bypass. If OSM may
        # override this type for a road mode, retain the potential route.
        if way.tags["highway"] in non_motor and not any(
                k.partition(":")[0] in {"access", "vehicle", "motor_vehicle", "motorcar", "hgv", "goods"}
                for k in way.tags):
            continue
        nodes = way.node_ids
        # A shape point may lie between members, but another retained
        # junction on that way is evidence against an internal section.
        positions = (i for i, node in enumerate(nodes) if node in retained)
        for i, j in pairwise(positions):
            key = members.get(nodes[i])
            if key is None or key != members.get(nodes[j]) or nodes[i] == nodes[j]:
                continue
            span = nodes[i:j + 1]
            default = "yes" if way.tags.get("junction") == "roundabout" else "no"
            oneway = way.tags.get("oneway", default)
            if (oneway not in {"yes", "1", "true", "-1", "no", "0", "false"}
                    or "oneway:conditional" in way.tags or any(node not in source.nodes for node in span)):
                # Missing a possible bypass is as hazardous as assuming a
                # reversible section is permanently available in both directions.
                uncertain.add(key)
                continue
            for start, end in pairwise(span):
                if oneway != "-1":
                    sections[key].append(_Step(way.way_id, start, end))
                if oneway not in {"yes", "1", "true"}:
                    sections[key].append(_Step(way.way_id, end, start))
    return members, sections, uncertain


def _reachable_exits(entry, successors, approach, target, only):
    """Classify boundary exits by all paths through one joined junction.

    States distinguish paths bypassing the approach, following the rule and
    violating it. A cycle cannot create unbounded work. Immediately reversing
    a hidden section is not a second route around a mandatory turn.
    """
    exits = {"bypass": set(), "allowed": set(), "forbidden": set()}
    pending = [(entry, "bypass")]
    visited = set()
    while pending:
        current, state = pending.pop()
        if (current, state) in visited:
            continue
        visited.add((current, state))
        for step in successors[current.end]:
            if (current.link is None and step.link is None
                    and current.way == step.way and current.start == step.end):
                continue
            following = state
            if current == approach and state != "forbidden":
                following = "allowed" if (step == target) == only else "forbidden"
            if step.link is None:
                pending.append((step, following))
            else:
                exits[following].add(step.link)
    return exits


def _forced_approach(entry, approach, successors):
    """Does the only internal continuation follow the named way right up to the via?"""
    seen = set()
    current = entry
    while current != approach:
        if current in seen or current.way != approach.way:
            return False
        seen.add(current)
        onward = [step for step in successors[current.end] if step.link is None
                  and not (current.way == step.way and current.start == step.end)]
        if len(onward) != 1:
            return False
        current, = onward
    return True


def _joined_bans(entries, exits, sections, approach, target, only, bans):
    successors = defaultdict(list)
    for step in (*sections, *exits):
        successors[step.start].append(step)
    matched = alternative = False
    for entry in entries:
        if approach.link is not None and entry != approach:
            continue
        paths = _reachable_exits(entry, successors, approach, target, only)
        if only and not paths["allowed"]:
            # An internal mandatory section without a proven exit cannot
            # justify closing the entire junction to this approach.
            continue
        forbidden = paths["forbidden"]
        proven = forbidden - paths["allowed"] - paths["bypass"]
        alternative |= proven != forbidden
        if only and target.link is not None and _forced_approach(entry, approach, successors):
            # The required exit is itself a boundary link. Even an opposite
            # carriageway with no directed path from the via is not a legal
            # alternative. Exits before the via remain available.
            proven.update(step.link for step in exits if step != target and step.link not in paths["bypass"])
        if proven:
            bans[entry.link].update(proven)
            matched = True
    if matched:
        return "matched_joined_partial" if alternative else "matched_joined"
    return "alternative_internal_path" if alternative else "no_representable_ban"


class ViaNodeTurns:
    """Index restriction endpoints and the exits of combined SUMO junctions."""

    def __init__(self, source, counts, sumo_path=None, *, via_way_nodes=()):
        self.rules = []
        self.audit = {}
        self.arrivals = defaultdict(list)
        self.departures = defaultdict(list)
        self.via_nodes = set()
        self.routing = defaultdict(set)
        for rule in source.restrictions.values():
            tags = rule.tags
            members = {member.role: member for member in rule.members}
            prefix, _, direction = tags.get("restriction", "").partition("_")
            if (not rule.is_complete or len(rule.members) != 3 or members["via"].element_type != "node"
                    or tags.get("type") != "restriction" or "except" in tags
                    or any(key.startswith("restriction:") for key in tags)
                    or prefix not in {"only", "no"}
                    or direction not in {"left_turn", "right_turn", "straight_on", "u_turn"}):
                counts["osm_turn_relations_unsupported"] += 1
                self.audit[rule.relation_id] = "unsupported_via_node_rule"
                continue
            via = members["via"].ref
            self.via_nodes.add(via)
            self.rules.append((rule.relation_id, members["from"].ref, via, members["to"].ref, prefix, direction))
        self.members, self.sections, self.uncertain = _joined_sections(
            source, sumo_path, self.via_nodes.union(via_way_nodes))
        for node, junction in self.members.items():
            if node in self.via_nodes:
                self.routing[node].add(junction)

    def observe(self, binding):
        segment = binding.segment
        if segment is None:
            return
        identity = segment.identity
        start, end = identity.start_osm_node, identity.end_osm_node
        if end in self.via_nodes:
            self.routing[end].add(binding.to_node)
        if end in self.via_nodes or self.members.get(end) == binding.to_node:
            self.arrivals[binding.to_node].append(_Step(
                identity.osm_way_id, segment.node_ids[-2], end, binding.link_id))
        if start in self.via_nodes or str(start) != binding.from_node or self.members.get(start) == binding.from_node:
            self.departures[binding.from_node].append(_Step(
                identity.osm_way_id, start, segment.node_ids[1], binding.link_id))

    def contracted_way_obstacle(self, junction, way, start, end):
        """Return why a via-way prohibition cannot become a single turn, if anything."""
        if junction in self.uncertain:
            return "uncertain_internal_direction"
        steps = self.sections[junction]
        blocked = _Step(way, start, end)
        if blocked not in steps:
            return "unproven_contracted_via_way"
        # Removing the prohibited segment must disconnect the two endpoints.
        # Otherwise a direct ban would also remove a legal parallel route.
        onward = defaultdict(set)
        for step in steps:
            if step != blocked:
                onward[step.start].add(step.end)
        pending = [start]
        seen = {start}
        while pending:
            for node in onward[pending.pop()] - seen:
                if node == end:
                    return "alternative_internal_path"
                seen.add(node)
                pending.append(node)
        return None

    def _resolve(self, origin, via, target, prefix, direction, bans):
        junctions = self.routing[via]
        if len(junctions) != 1:
            return "ambiguous_junction" if junctions else "unresolved_approach"
        junction, = junctions
        entries, exits = self.arrivals[junction], self.departures[junction]
        sections = self.sections[junction]
        approaches = [step for step in (*entries, *sections) if step.way == origin and step.end == via]
        targets = [step for step in (*exits, *sections) if step.way == target and step.start == via]
        if junction in self.uncertain and not (any(step.link for step in approaches)
                                               and any(step.link for step in targets)):
            return "uncertain_internal_section"
        if len(approaches) != 1:
            return "ambiguous_approach" if approaches else "unresolved_approach"
        approach, = approaches
        if origin == target and direction == "u_turn":
            targets = [step for step in targets if step.end == approach.start]
        if len(targets) != 1:
            return "ambiguous_target" if targets else "unresolved_target"
        departure, = targets
        if approach.link is None or departure.link is None:
            return _joined_bans(entries, exits, sections, approach, departure, prefix == "only", bans)
        if prefix == "no":
            bans[approach.link].add(departure.link)
        else:
            bans[approach.link].update(step.link for step in exits if step != departure)
        return "matched_direct"

    def resolve(self, counts):
        """Require both the OSM via node and the actual routing junction to match."""
        bans = defaultdict(set)
        for key, origin, via, target, prefix, direction in self.rules:
            status = self._resolve(origin, via, target, prefix, direction, bans)
            self.audit[key] = status
            if status.startswith("matched_"):
                counts["osm_turn_relations_matched"] += 1
            else:
                counts["osm_turn_relations_unmatched"] += 1
        return bans


def update(link, roads, bans, counts):
    """Keep valid native rules and add only proven common prohibitions for each mode."""
    key = link.attrib["id"]
    turns = link.find("attributes/attribute[@name='disallowedNextLinks']")
    if turns is None and key not in bans:
        return
    modes = roads[key].modes.split(",")
    kept = {}
    if turns is not None:
        for mode, sequences in json.loads(turns.text).items():
            valid = [seq for seq in sequences if mode in modes
                     and all(mode in roads[target].modes.split(",") for target in seq)]
            counts["obsolete_turn_restrictions"] += len(sequences) - len(valid)
            if valid:
                kept[mode] = valid
    for path in sorted(bans.get(key, ())):
        sequence = list(path)
        for mode in _ROAD_MODES:
            if (mode in modes and sequence not in kept.get(mode, ())
                    and all(mode in roads[target].modes.split(",") for target in sequence)):
                kept.setdefault(mode, []).append(sequence)
                counts["osm_turns_added_" + mode] += 1
    attrs = link.find("attributes")
    if kept:
        if turns is None:
            turns = ET.SubElement(attrs, "attribute", name="disallowedNextLinks", attrib={"class": _TURN_CLASS})
        turns.text = json.dumps(kept, separators=(",", ":"))
    elif turns is not None:
        attrs.remove(turns)
