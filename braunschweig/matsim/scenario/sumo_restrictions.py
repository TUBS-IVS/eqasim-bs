"""Separate general motor-vehicle turn rules from exceptions and trip-history rules."""

from collections import defaultdict
from dataclasses import replace


_OTHER_MODES = {"bicycle", "psv", "bus", "taxi", "foot", "tram"}
_VIA_PROHIBITIONS = {"no_left_turn", "no_right_turn", "no_straight_on", "no_u_turn"}


def _motor_rule(rule):
    """Only these exceptions leave all three modeled road modes subject to the rule."""
    if "except" in rule.tags:
        exceptions = {mode.strip() for mode in rule.tags["except"].split(";")}
        if exceptions <= _OTHER_MODES:
            return replace(rule, tags={k: v for k, v in rule.tags.items() if k != "except"})
    return rule


def _via_chain(links, entry, exit_node, start, end):
    """Follow one directed OSM way, allowing multiple consecutive SUMO links."""
    forward = entry < exit_node
    route = []
    position = entry
    node = start
    while position != exit_node:
        candidates = [b for b in links if b.from_node == node and b.segment.start_index == position
                      and ((position < b.segment.end_index <= exit_node) if forward
                           else (position > b.segment.end_index >= exit_node))]
        if len(candidates) != 1:
            return None
        link = candidates[0]
        route.append(link.link_id)
        position = link.segment.end_index
        node = link.to_node
    return route if node == end else None


class SpecialTurns:
    """Collect only links needed for explicit no-entry and single via-way relations."""

    def __init__(self, source):
        node_rules = {}
        self.audit = {}
        self.rules = []
        self.links = defaultdict(list)
        self.via_way_nodes = set()
        self.ways = source.ways
        for key, original in source.restrictions.items():
            rule = _motor_rule(original)
            if not rule.is_complete:
                self.audit[key] = "incomplete_relation"
                continue
            tags = rule.tags
            if (tags.get("type") != "restriction" or "except" in tags
                    or any(name.startswith("restriction:") for name in tags)):
                self.audit[key] = "conditional_or_mode_specific"
                continue
            origins = [m.ref for m in rule.members if m.role == "from"]
            targets = [m.ref for m in rule.members if m.role == "to"]
            via = [m for m in rule.members if m.role == "via"]
            kind = tags.get("restriction")
            if via[0].element_type == "node" and kind != "no_entry":
                node_rules[key] = rule
                continue
            via_way = via[0].element_type == "way"
            if (len(via) != 1 or len(targets) != 1
                    or via_way and (len(origins) != 1 or kind not in _VIA_PROHIBITIONS)):
                self.audit[key] = "unsupported_member_sequence"
                continue
            if via_way:
                self.via_way_nodes.update(source.ways[via[0].ref].node_ids)
            self.rules.append((key, origins, via[0], targets[0]))
            for member in rule.members:
                if member.element_type == "way":
                    self.links[member.ref] = []
        self.node_source = replace(source, restrictions=node_rules)

    def observe(self, binding):
        if binding.segment and binding.osm_way_id in self.links:
            self.links[binding.osm_way_id].append(binding)

    def _no_entry(self, origins, node, target, bans):
        departures = [b for b in self.links[target] if b.segment.identity.start_osm_node == node]
        if len(departures) != 1:
            return "unresolved_entry_target"
        exit_link = departures[0]
        approaches = [b for way in origins for b in self.links[way]
                      if b.segment.identity.end_osm_node == node and b.to_node == exit_link.from_node]
        if not approaches:
            return "unresolved_entry_approach"
        for link in approaches:
            bans[link.link_id].add((exit_link.link_id,))
        return "matched_no_entry"

    def _via_way(self, origin, via, target, bans, turns):
        way = self.ways[via]
        nodes = way.node_ids
        if not self.links[origin] or not self.links[target]:
            return "unresolved_via_endpoint"
        starts = set(nodes).intersection(self.ways[origin].node_ids)
        ends = set(nodes).intersection(self.ways[target].node_ids)
        if len(starts) != 1 or len(ends) != 1 or starts == ends:
            return "ambiguous_via_junctions"
        first, last = next(iter(starts)), next(iter(ends))
        if nodes.count(first) != 1 or nodes.count(last) != 1:
            return "ambiguous_via_junctions"
        incoming = [b for b in self.links[origin] if b.segment.identity.end_osm_node == first]
        outgoing = [b for b in self.links[target] if b.segment.identity.start_osm_node == last]
        if len(incoming) != 1 or len(outgoing) != 1:
            return "unresolved_via_endpoint"
        approach, departure = incoming[0], outgoing[0]
        i, j = nodes.index(first), nodes.index(last)
        if approach.to_node == departure.from_node and not self.links[via]:
            # Both original endpoints are independently bound to one routing
            # junction. Only a completely contracted, unambiguous via way qualifies.
            if len(nodes) != 2:
                return "ambiguous_contracted_via_way"
            obstacle = turns.contracted_way_obstacle(approach.to_node, via, first, last)
            if obstacle:
                return obstacle
            bans[approach.link_id].add((departure.link_id,))
            return "matched_contracted_via_way"
        chain = _via_chain(self.links[via], i, j, approach.to_node, departure.from_node)
        if not chain:
            return "unresolved_via_sequence"
        bans[approach.link_id].add((*chain, departure.link_id))
        return "matched_via_way"

    def resolve(self, counts, turns):
        bans = defaultdict(set)
        for key, origins, via, target in self.rules:
            if via.element_type == "node":
                status = self._no_entry(origins, via.ref, target, bans)
            else:
                status = self._via_way(origins[0], via.ref, target, bans, turns)
            self.audit[key] = status
        for status in self.audit.values():
            if status.startswith("matched_"):
                counts["osm_turn_relations_matched"] += 1
            elif status in {"incomplete_relation", "conditional_or_mode_specific", "unsupported_member_sequence"}:
                counts["osm_turn_relations_unsupported"] += 1
            else:
                counts["osm_turn_relations_unmatched"] += 1
        return bans
