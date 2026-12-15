"""Restore general via-node restrictions on the directed SUMO road graph."""

from collections import defaultdict
import json
from xml.etree import ElementTree as ET


_ROAD_MODES = ("car", "car_passenger", "truck")
_TURN_CLASS = "org.matsim.core.network.turnRestrictions.DisallowedNextLinks"


class ViaNodeTurns:
    """Index restriction endpoints and the exits of combined SUMO junctions."""

    def __init__(self, source, counts):
        self.rules = []
        self.arrivals = defaultdict(list)
        self.departures = defaultdict(list)
        self.via_nodes = set()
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
                continue
            via = members["via"].ref
            self.via_nodes.add(via)
            self.rules.append((members["from"].ref, via, members["to"].ref, prefix, direction))

    def observe(self, binding):
        segment = binding.segment
        if segment is None:
            return
        identity = segment.identity
        if identity.end_osm_node in self.via_nodes:
            self.arrivals[identity.osm_way_id, identity.end_osm_node].append(binding)
        # A joined junction can also have exits on other original OSM nodes.
        if identity.start_osm_node in self.via_nodes or str(identity.start_osm_node) != binding.from_node:
            self.departures[binding.from_node].append(binding)

    def resolve(self, counts):
        """Require both the OSM via node and the actual routing junction to match."""
        bans = defaultdict(set)
        for origin, via, target, prefix, direction in self.rules:
            arrivals = self.arrivals[origin, via]
            if len(arrivals) != 1:
                counts["osm_turn_relations_unmatched"] += 1
                continue
            incoming = arrivals[0]
            outgoing = self.departures[incoming.to_node]
            candidates = [link for link in outgoing if link.osm_way_id == target
                          and link.segment.identity.start_osm_node == via]
            if origin == target and direction == "u_turn":
                candidates = [link for link in candidates
                              if link.segment.node_ids[:2] == incoming.segment.node_ids[-2:][::-1]]
            if len(candidates) != 1:
                counts["osm_turn_relations_unmatched"] += 1
                continue
            counts["osm_turn_relations_matched"] += 1
            if prefix == "no":
                bans[incoming.link_id].add(candidates[0].link_id)
            else:
                # Match the mandatory exit at the via node, then exclude every
                # other exit available from the actual MATSim junction.
                bans[incoming.link_id].update(link.link_id for link in outgoing if link is not candidates[0])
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
