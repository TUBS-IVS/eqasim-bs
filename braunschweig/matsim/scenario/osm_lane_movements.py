"""Derive lane movements from directed OSM geometry and turn markings."""

import gzip
import json
import logging
import math
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

from pyproj import Transformer

from braunschweig.matsim.scenario.osm_road_attributes import lane_access_keys
from braunschweig.matsim.scenario.osm_road_source import LinkSource, iter_link_sources


_ARROW_ANGLES = {
    "sharp_left": 135, "left": 90, "slight_left": 45, "through": 0,
    "slight_right": -45, "right": -90, "sharp_right": -135,
}


class UnresolvedMovement(ValueError):
    """OSM evidence cannot support a complete lane assignment for the approach."""


def match_lane_arrows(markings, successor_angles_deg, angle_tolerance_deg=22.5):
    """Match driver-order arrows to permitted outgoing segments, positive angles left.

    Assumption: supported arrows describe the seven non-reversing compass sectors
    relative to the final approach tangent. Require a unique candidate strictly
    inside the sector, and cover all permitted exits. A shallow or staggered fork
    can therefore remain unresolved even when its arrow count matches.
    """
    if not 0 < angle_tolerance_deg <= 22.5:
        raise ValueError("angle_tolerance_deg must be in (0, 22.5]")
    if any(not math.isfinite(angle) for angle in successor_angles_deg.values()):
        raise UnresolvedMovement("missing_geometry")
    lanes = []
    covered = set()
    for lane in markings.split("|"):
        successors = []
        for token in lane.split(";"):
            arrow = token.strip()
            if arrow in ("", "none"):
                raise UnresolvedMovement("unmarked_lane")
            if arrow not in _ARROW_ANGLES:
                raise UnresolvedMovement("unsupported_arrow")
            candidates = [
                successor for successor, angle in successor_angles_deg.items()
                if abs(angle - _ARROW_ANGLES[arrow]) < angle_tolerance_deg
            ]
            if not candidates:
                raise UnresolvedMovement("missing_successor")
            if len(candidates) != 1:
                raise UnresolvedMovement("ambiguous_successor")
            if candidates[0] not in successors:
                successors.append(candidates[0])
        covered.update(successors)
        lanes.append(tuple(successors))
    if covered != set(successor_angles_deg):
        raise UnresolvedMovement("uncovered_successor")
    return tuple(lanes)

@dataclass(frozen=True, slots=True)
class _Link:
    source: LinkSource
    network_modes: frozenset
    length_m: float
    lanes: float
    capacity_per_hour: float
    sumo: bool

    @property
    def modes(self):
        """Modes that can share a QSim lane, including scheduled transit."""
        return self.network_modes - {"bike"} if self.sumo else self.network_modes

    @property
    def segment(self):
        return self.source.segment


def _period_seconds(value):
    fields = value.split(":")
    if len(fields) == 1:
        seconds = float(value)
    else:
        hours, minutes, seconds_part = map(float, fields)
        seconds = 3600 * hours + 60 * minutes + seconds_part
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"Invalid network capacity period {value!r}")
    return seconds


class _Network:
    """Index the effective pre-mapping network, including unresolved neighbours."""

    def __init__(self, source, path, audit_path):
        records = iter_link_sources(source, path)
        self.links = {}
        self.incoming = defaultdict(list)
        self.outgoing = defaultdict(list)
        self.by_way = defaultdict(list)
        opener = gzip.open if str(path).endswith(".gz") else open
        with opener(path, "rb") as stream:
            for event, elem in ET.iterparse(stream, events=("start", "end")):
                if event == "start" and elem.tag in {"nodes", "links"}:
                    section = elem
                if event == "start" and elem.tag == "links":
                    period = _period_seconds(elem.get("capperiod", "01:00:00"))
                if event != "end" or elem.tag not in {"node", "link"}:
                    continue
                if elem.tag == "link":
                    record = next(records)
                    if record.link_id != elem.get("id") or record.link_id in self.links:
                        raise ValueError("Inconsistent network link identity")
                    link = _Link(record, frozenset(m.strip() for m in elem.attrib["modes"].split(",")),
                                 float(elem.attrib["length"]), float(elem.attrib["permlanes"]),
                                 float(elem.attrib["capacity"]) * 3600 / period,
                                 sumo=elem.find("attributes/attribute[@name='sumo:allowsBus']") is not None)
                    self.links[record.link_id] = link
                    self.incoming[record.to_node].append(link)
                    self.outgoing[record.from_node].append(link)
                    self.by_way[record.osm_way_id].append(link)
                section.remove(elem)
        if next(records, None) is not None:
            raise ValueError("Unconsumed network source records")
        self.static_issues, self.conditional_exits = _static_issues(self, audit_path)


def _static_issues(network, audit_path):
    """Check all audited modes, then retain only conflicts relevant to lane movements."""
    expected = {key for key, link in network.links.items() if link.source.status != "not_road"}
    issues = {}
    conditional_exits = set()
    with gzip.open(audit_path, "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row["link_id"]
            if row.get("removed"):
                if key in network.links:
                    raise ValueError(f"Static audit says surviving link {key} was removed")
                if _access_varies(row["conditional_tags"], sumo=row.get("class_profile") == "sumo_native"):
                    conditional_exits.add(row["source"]["from_node"])
                continue
            if key not in expected:
                raise ValueError(f"Unexpected or duplicate static audit link {key}")
            expected.remove(key)
            link = network.links[key]
            identity = row["source"]
            if (identity["osm_way_id"], identity["from_node"], identity["to_node"]) != (
                    link.source.osm_way_id, link.source.from_node, link.source.to_node):
                raise ValueError(f"Static audit disagrees with source of link {key}")
            if link.segment and (identity["start_index"], identity["end_index"]) != (
                    link.segment.start_index, link.segment.end_index):
                raise ValueError(f"Static audit disagrees with source positions of link {key}")
            after = row.get("after")
            if after and (set(after["modes"].split(",")) != link.network_modes or after["permlanes"] != link.lanes):
                raise ValueError(f"Static audit disagrees with modes or lanes of link {key}")
            unresolved = row["unresolved"]
            problems = {k: unresolved[k]["reason"] for k in lane_access_keys(unresolved, sumo=link.sumo)
                        if k.split(":")[0] != "maxspeed"}
            if problems:
                issues[key] = problems
    if expected:
        raise ValueError(f"Missing static audit for {len(expected)} surviving road links")
    return issues, conditional_exits


def _way_sequence_links(network, way_ids):
    """Find directed links on complete from/via(s)/to paths, across split via ways.

    Intersect forward reachability with paths that can reach the last way.
    Continuing on one via way requires adjacent source positions in travel order.
    """
    starts = [(0, link.source.link_id) for link in network.by_way[way_ids[0]] if link.segment]
    reached = set(starts)
    queue = deque(starts)
    predecessors = defaultdict(set)
    ends = set()
    while queue:
        step, link_id = queue.popleft()
        if step == len(way_ids) - 1:
            ends.add((step, link_id))
            continue
        link = network.links[link_id]
        for other in network.outgoing[link.source.to_node]:
            if not other.segment or not link.modes & other.modes:
                continue
            if other.source.osm_way_id == way_ids[step + 1]:
                next_step = step + 1
            elif (step and other.source.osm_way_id == way_ids[step]
                  and link.segment.end_index == other.segment.start_index
                  and link.segment.direction == other.segment.direction):
                next_step = step
            else:
                continue
            state = (next_step, other.source.link_id)
            predecessors[state].add((step, link_id))
            if state not in reached:
                reached.add(state)
                queue.append(state)
    queue = deque(ends)
    valid = set(ends)
    while queue:
        for previous in predecessors[queue.popleft()] - valid:
            valid.add(previous)
            queue.append(previous)
    return {link_id for step, link_id in valid if step < len(way_ids) - 1}


def _restriction_index(source, network):
    index = defaultdict(list)
    for relation in source.restrictions.values():
        members = relation.members
        origins = [m.ref for m in members if m.role == "from" and m.element_type == "way"]
        via = [m for m in members if m.role == "via"]
        targets = [m.ref for m in members if m.role == "to" and m.element_type == "way"]
        relevant = {link.source.link_id for way_id in origins for link in network.by_way[way_id]}
        if len(via) == 1 and via[0].element_type == "node":
            # SUMO can join several OSM nodes into one routing junction.
            # A via-node relation belongs to the original directed endpoint.
            if origins:
                relevant = {key for key in relevant if network.links[key].segment
                            and network.links[key].segment.identity.end_osm_node == via[0].ref}
            else:
                relevant = {link.source.link_id for link in network.incoming[str(via[0].ref)]}
        else:
            relevant.update(link.source.link_id for m in via if m.element_type == "way"
                            for link in network.by_way[m.ref])
        reason = None
        if not relation.is_complete or len(origins) != 1 or len(targets) != 1:
            reason = "incomplete_restriction"
        elif via[0].element_type == "way":
            seq = [origins[0], *(m.ref for m in via), targets[0]]
            matched = _way_sequence_links(network, seq)
            reason = "disconnected_via_way"
            if matched:
                relevant = matched
                reason = "via_way_history"
        for link_id in relevant:
            index[link_id].append((relation, reason, targets))
    return index


def _permitted_successors(link, neighbours, restrictions):
    for relation, reason, targets in restrictions:
        if reason:
            raise UnresolvedMovement(reason)
        tags = relation.tags
        kind = tags.get("restriction", "")
        if ("except" in tags or tags.get("type") != "restriction"
                or any(k.startswith("restriction:") for k in tags)
                or link.modes - {"car", "car_passenger", "truck", "bus", "pt"}):
            raise UnresolvedMovement("mode_or_time_specific_restriction")
        candidates = [s for s in neighbours if s.source.osm_way_id == targets[0] and s.segment
                      and s.segment.identity.start_osm_node == link.segment.identity.end_osm_node]
        if kind == "no_u_turn" and targets[0] == link.source.osm_way_id:
            candidates = [s for s in candidates if s.segment and
                          s.segment.node_ids[:2] == link.segment.node_ids[-2:][::-1]]
        known = {"left_turn", "right_turn", "straight_on", "u_turn"}
        prefix, _, direction = kind.partition("_")
        if prefix not in ("only", "no") or direction not in known or len(candidates) != 1:
            raise UnresolvedMovement("unsupported_turn_restriction")
        if prefix == "only":
            neighbours = candidates
        else:
            neighbours = [s for s in neighbours if s is not candidates[0]]
    return neighbours


def _oneway(segment):
    value = segment.way.tags.get("oneway")
    if value is not None:
        return value in {"yes", "1", "true", "-1"}
    return segment.way.tags.get("junction") == "roundabout" or segment.way.tags.get("highway") == "motorway"


def _directional(segment, key):
    value = segment.directional_tag(key)
    if value is None and _oneway(segment):
        value = segment.way.tags.get(key)
    return value


def _explicit_count(segment):
    value = _directional(segment, "lanes")
    return int(value) if value and value.isascii() and value.isdigit() else None


def _reverse(left, right):
    return (right.segment and left.source.osm_way_id == right.source.osm_way_id
            and left.segment.start_index == right.segment.end_index
            and left.segment.end_index == right.segment.start_index)


def _storage(link, network, xy):
    """Follow a unique approach to an explicitly mapped increase in directional lanes."""
    current = link
    seen = set()
    distance = 0.0
    count = _explicit_count(link.segment)
    if count is None:
        raise UnresolvedMovement("unknown_separation_length")
    while current.source.link_id not in seen:
        seen.add(current.source.link_id)
        seg = current.segment
        distance += sum(math.dist(xy(a), xy(b)) for a, b in pairwise(seg.node_ids))
        before = [p for p in network.incoming[current.source.from_node]
                  if current.modes & p.modes and not _reverse(current, p)]
        if len(before) != 1 or not before[0].segment or before[0].source.link_id in network.static_issues:
            break
        prev, = before
        others = [p for p in network.outgoing[prev.source.to_node]
                  if p is not current and p.modes & prev.modes and not _reverse(prev, p)]
        if others or prev.segment.way.tags["highway"] != seg.way.tags["highway"]:
            break
        previous_count = _explicit_count(prev.segment)
        if previous_count is None:
            break
        if 0 < previous_count < count:
            return min(distance, link.length_m), seg.identity.start_osm_node, prev.segment
        if (previous_count != count or _directional(prev.segment, "turn:lanes")
                != _directional(seg, "turn:lanes")):
            break
        current = prev
    raise UnresolvedMovement("unknown_separation_length")


def _tangent(segment, xy, incoming):
    nodes = segment.node_ids
    endpoint = xy(nodes[-1] if incoming else nodes[0])
    for node in (reversed(nodes[:-1]) if incoming else nodes[1:]):
        point = xy(node)
        if point != endpoint:
            a, b = (point, endpoint) if incoming else (endpoint, point)
            return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    raise UnresolvedMovement("missing_geometry")


def _identity(segment):
    return {**segment.identity._asdict(), "start_index": segment.start_index, "end_index": segment.end_index}


def _access_varies(tags, *, sumo):
    # A native lane cannot grant a mode exception or express a schedule.
    access = {"access", "vehicle", "motor_vehicle", "motorcar", "bus", "psv", "hgv",
              "taxi", "hov", "bicycle", "oneway", "goods", "truck"}
    for key in lane_access_keys(tags, sumo=sumo):
        tokens = set(key.split(":"))
        if "conditional" in tokens and tokens & (access | {"lanes", "turn"}):
            return True
        if "lanes" in tokens and tokens & access:
            return True
        if "turn" in tokens and "lanes" in tokens and tokens - {"turn", "lanes", "forward", "backward"}:
            return True
    return False


def _oneway_in_travel_direction(segment):
    value = segment.way.tags.get("oneway")
    if value == "-1":
        return segment.direction == "backward"
    return segment.direction == "forward" and _oneway(segment)


def _sign_tokens(value):
    if value and value.strip() == "none":
        return set()
    return {token.strip() for token in (value or "").split(";") if token.strip()}


def _conditional_signage(segment):
    return any("conditional" in k.split(":") and k.split(":")[0] in {"ref", "destination"}
               for k in segment.way.tags)


def _signed_storage(link, network, mainline_lanes, xy):
    """Bound storage by the final signed segment and check its upstream cross-section."""
    incoming = [p for p in network.incoming[link.source.from_node] if p.modes & link.modes]
    outgoing = [s for s in network.outgoing[link.source.from_node] if s.modes & link.modes]
    if len(incoming) != 1 or len(outgoing) != 1 or link.source.from_node in network.conditional_exits:
        raise UnresolvedMovement("unconfirmed_signed_length")
    previous = incoming[0]
    prior, seg = previous.segment, link.segment
    sign_keys = ("turn:lanes", "destination:ref:lanes", "destination:lanes")
    if (not prior or previous.source.link_id in network.static_issues
            or _access_varies(prior.way.tags, sumo=previous.sumo)
            or _conditional_signage(prior) or not _oneway_in_travel_direction(prior) or "car" not in previous.modes
            or prior.way.way_id == seg.way.way_id or prior.way.tags.get("highway") != "motorway"
            or _directional(prior, "ref") != _directional(seg, "ref")
            or _explicit_count(prior) != previous.lanes):
        raise UnresolvedMovement("unconfirmed_signed_length")
    if previous.lanes == link.lanes and all(_directional(prior, k) == _directional(seg, k) for k in sign_keys):
        evidence = "repeated_signs"
    elif (previous.lanes == mainline_lanes and not any(_directional(prior, k) for k in sign_keys)
          and prior.end_index == (len(prior.way.node_ids) - 1 if prior.direction == "forward" else 0)
          and seg.start_index == (0 if seg.direction == "forward" else len(seg.way.node_ids) - 1)):
        evidence = "mapped_widening"
    else:
        raise UnresolvedMovement("unconfirmed_signed_length")
    distance = min(link.length_m, sum(math.dist(xy(a), xy(b)) for a, b in pairwise(seg.node_ids)))
    return distance, prior, evidence


def _signed_motorway_groups(link, allowed, angles, tolerance, record):
    """Match disjoint lane signs and arrows to the motorway and its connected exit."""
    seg = link.segment
    by_class = {s.segment.way.tags.get("highway"): s for s in allowed}
    if (len(allowed) != 2 or set(by_class) != {"motorway", "motorway_link"} or record["restriction_ids"]
            or any("car" not in s.modes or not _oneway_in_travel_direction(s.segment) for s in (link, *allowed))):
        raise UnresolvedMovement("unsupported_signed_junction")
    main, ramp = by_class["motorway"], by_class["motorway_link"]
    segments = (seg, main.segment, ramp.segment)
    if any(_conditional_signage(segment) for segment in segments):
        raise UnresolvedMovement("conditional_signage")
    counts = [_explicit_count(s.segment) for s in (main, ramp)]
    if any(not count or count != s.lanes for s, count in zip((main, ramp), counts)) or sum(counts) != link.lanes:
        raise UnresolvedMovement("signed_exit_lane_count_mismatch")
    main_angle, ramp_angle = (angles[s.source.link_id] for s in (main, ramp))
    if abs(main_angle) >= tolerance or not abs(main_angle) < abs(ramp_angle) <= _ARROW_ANGLES["slight_left"]:
        raise UnresolvedMovement("ambiguous_signed_exit_geometry")
    left = ramp_angle > 0
    branches = [(ramp, counts[1]), (main, counts[0])] if left else [(main, counts[0]), (ramp, counts[1])]
    names = (_directional(seg, "destination:lanes") or "").split("|")
    ref_sign = _directional(seg, "destination:ref:lanes")
    refs = ref_sign.split("|") if ref_sign is not None else [None] * len(names)
    if len(refs) != link.lanes or len(names) != link.lanes or (ref_sign is None and not all(map(_sign_tokens, names))):
        raise UnresolvedMovement("incomplete_lane_signage")
    main_refs = _sign_tokens(_directional(seg, "ref")) & _sign_tokens(_directional(main.segment, "ref"))
    main_names = _sign_tokens(_directional(main.segment, "destination"))
    ramp_names = _sign_tokens(_directional(ramp.segment, "destination"))
    ramp_refs = _sign_tokens(_directional(ramp.segment, "destination:ref")) | _sign_tokens(_directional(ramp.segment, "ref"))
    record["signage"] = {"destination:ref:lanes": ref_sign, "destination:lanes": "|".join(names),
                         "mainline_refs": sorted(main_refs), "ramp_destinations": sorted(ramp_names),
                         "mainline_destinations": sorted(main_names), "ramp_refs": sorted(ramp_refs)}
    if not main_refs or not ramp_names or main_refs & ramp_refs:
        raise UnresolvedMovement("ambiguous_branch_signage")
    lane_branches = [s for s, count in branches for _ in range(count)]
    for s, arrow, ref, name in zip(lane_branches, record["markings"].split("|"), refs, names):
        labels, routes = _sign_tokens(name), _sign_tokens(ref)
        if s is ramp:
            matches = (arrow.strip() == ("slight_left" if left else "slight_right")
                       and labels <= ramp_names and routes <= ramp_refs)
            if ref_sign is None:
                matches = matches and labels.isdisjoint(main_names)
        else:
            signed_mainline = labels <= main_names if ref_sign is None else bool(routes) and routes <= main_refs
            matches = arrow.strip() in {"", "none", "through"} and signed_mainline and labels.isdisjoint(ramp_names)
        if not labels or not matches:
            raise UnresolvedMovement("conflicting_lane_signage")

    return [((s.source.link_id,), count) for s, count in branches], counts[0]


def _derive(link, network, restrictions, markings, xy, tolerance, record):
    if _access_varies(link.segment.way.tags, sumo=link.sumo):
        raise UnresolvedMovement("conditional_or_lane_specific_access")
    if not markings:
        raise UnresolvedMovement("undirected_or_missing_markings")
    if len(markings.split("|")) != link.lanes or _explicit_count(link.segment) != link.lanes:
        raise UnresolvedMovement("directional_lane_count_mismatch")
    if not all(math.isfinite(v) and v > 0 for v in (link.length_m, link.capacity_per_hour)):
        raise UnresolvedMovement("invalid_approach_supply")
    node = link.source.to_node
    adjacent = network.outgoing[node]
    if node in network.conditional_exits or any(
            other.segment and _access_varies(other.segment.way.tags, sumo=other.sumo) for other in adjacent):
        raise UnresolvedMovement("conditional_or_lane_specific_access")
    static_issues = {s.source.link_id: network.static_issues[s.source.link_id]
                     for s in (link, *adjacent) if s.source.link_id in network.static_issues}
    if static_issues:
        record["static_issues"] = static_issues
        raise UnresolvedMovement("unresolved_static_attributes")
    neighbours = [other for other in adjacent if other.modes & link.modes]
    allowed = _permitted_successors(link, neighbours, restrictions)
    if any(not other.segment for other in allowed):
        raise UnresolvedMovement("unresolved_successor_source")
    if len(allowed) < 2:
        raise UnresolvedMovement("no_permitted_split")
    last_index = len(link.segment.way.node_ids) - 1 if link.segment.direction == "forward" else 0
    if link.segment.end_index != last_index:
        raise UnresolvedMovement("intermediate_way_junction")
    incoming = _tangent(link.segment, xy, True)
    angles = {other.source.link_id: (_tangent(other.segment, xy, False) - incoming + 180) % 360 - 180
              for other in allowed}
    record["connected_successors"] = [
        {**_identity(s.segment), "angle_deg": angles[s.source.link_id], "modes": sorted(s.modes & link.modes)}
        for s in allowed
    ]
    try:
        assignments = match_lane_arrows(markings, angles, tolerance)
        if len({frozenset(ids) for ids in assignments}) == 1:
            raise UnresolvedMovement("no_lane_specific_split")
        distance, widening_node, previous = _storage(link, network, xy)
        record["widening_node"] = widening_node
        groups = [(ids, 1) for ids in assignments]
        method = "turn_arrows"
    except UnresolvedMovement as error:
        # A shallow fork can put both successors in the through arrow's angular sector.
        if (str(error) not in {"unmarked_lane", "ambiguous_successor", "missing_successor", "unknown_separation_length"}
                or link.segment.way.tags.get("highway") != "motorway"
                or not any(_directional(link.segment, k) for k in ("destination:lanes", "destination:ref:lanes"))):
            raise
        record["arrow_rule_reason"] = str(error)
        groups, mainline_lanes = _signed_motorway_groups(link, allowed, angles, tolerance, record)
        distance, previous, record["storage_evidence"] = _signed_storage(link, network, mainline_lanes, xy)
        method = "signed_motorway_exit"
    if not math.isfinite(distance) or distance <= 0:
        raise UnresolvedMovement("unknown_separation_length")
    lanes = []
    position = 1
    for ids, count in groups:
        successors = []
        for link_id in ids:
            successor = network.links[link_id]
            successors.append({**_identity(successor.segment), "modes": sorted(successor.modes & link.modes)})
        lanes.append({"position_from_left": position, "represented_lanes": count,
                      "capacity_veh_per_hour": link.capacity_per_hour * count / link.lanes,
                      "successors": successors})
        position += count
    record.update(status="generated", method=method, lanes=lanes, starts_at_meter_from_link_end=distance,
                  approach_length_m=link.length_m, approach_capacity_veh_per_hour=link.capacity_per_hour,
                  upstream_source=_identity(previous))


def derive_lane_movements(source, network_path, audit_path, *, angle_tolerance_deg=22.5,
                          unresolved_warning_share=0.9):
    """Evaluate every marked directed approach against its effective task 3 network.

    Return JSON-compatible evidence for preparation. The directed OSM identity
    plus the two occurrence indices distinguish loops. Converter link IDs are
    diagnostic only. An unresolved record carries no partial lane definition.
    """
    if not 0 <= unresolved_warning_share <= 1:
        raise ValueError("unresolved_warning_share must be in [0, 1]")
    network = _Network(source, network_path, audit_path)
    restrictions = _restriction_index(source, network)
    transformer = Transformer.from_crs(4326, 25832, always_xy=True)

    @lru_cache(maxsize=65536)
    def xy(node):
        position = source.nodes[node]
        return transformer.transform(position.longitude, position.latitude, errcheck=True)

    records = []
    reasons = Counter()
    for link in network.links.values():
        way = source.ways.get(link.source.osm_way_id)
        if not way or not any(k == "turn:lanes" or k.startswith("turn:lanes:") for k in way.tags):
            continue
        record = {"converter_link_id": link.source.link_id, "osm_way_id": way.way_id}
        try:
            if not link.segment:
                raise UnresolvedMovement(link.source.status)
            markings = _directional(link.segment, "turn:lanes")
            other_direction = "backward" if link.segment.direction == "forward" else "forward"
            turn_keys = {k for k in way.tags if k == "turn:lanes" or k.startswith("turn:lanes:")}
            if turn_keys == {f"turn:lanes:{other_direction}"}:
                continue
            applicable = restrictions[link.source.link_id]
            record.update(source=_identity(link.segment), markings=markings,
                          restriction_ids=sorted(r.relation_id for r, _, _ in applicable))
            _derive(link, network, applicable, markings, xy, angle_tolerance_deg, record)
        except UnresolvedMovement as exc:
            reason = str(exc)
            record.update(status="unresolved", reason=reason)
            reasons[reason] += 1
        records.append(record)
    total = len(records)
    unresolved = sum(reasons.values())
    methods = Counter(r["method"] for r in records if r["status"] == "generated")
    summary = {"evaluated": total, "generated": total - unresolved, "generated_by_method": dict(methods), "unresolved": unresolved,
               "unresolved_share": unresolved / total if total else None, "reasons": dict(reasons)}
    logger = logging.getLogger(__name__)
    log = logger.warning if unresolved and unresolved / total >= unresolved_warning_share else logger.info
    log("Generated %d/%d marked approaches; unresolved %d (%s)", total - unresolved, total, unresolved, reasons)
    return {"summary": summary, "approaches": records,
            "parameters": {"angle_tolerance_deg": angle_tolerance_deg, "length_crs": "EPSG:25832",
                           "unresolved_warning_share": unresolved_warning_share}}
