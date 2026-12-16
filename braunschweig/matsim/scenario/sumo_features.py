"""Project SUMO movement features onto the surviving directed road links."""

import math
from collections import Counter, defaultdict
from itertools import pairwise

from braunschweig.matsim.scenario.osm_road_source import _xml_records


# MATSim 2026.0-2026w12 LinkProperties.createLinkProperties(). The first type in
# each pair is also the first entry that the pinned JDK's upstream extractor finds
# for that level when it writes is_merging_into.
_HIGHWAY_LEVELS = (
    ("motorway_link", "motorway"), ("trunk", "trunk_link"), ("primary_link", "primary"),
    ("secondary", "secondary_link"), ("tertiary_link", "tertiary"), ("unclassified",),
    ("residential",), ("living_street",),
)
_LEVEL = {highway: level for level, types in enumerate(_HIGHWAY_LEVELS, 1) for highway in types}


def _conflicts(node, matrix, connections, removed):
    responses, foes = defaultdict(int), defaultdict(int)
    if not matrix:
        return responses, foes

    lanes, requests = matrix
    by_lane = defaultdict(list)
    for connection in connections:
        source, _, lane, _ = connection
        by_lane[f"{source}_{lane}"].append(connection)
    # SUMO indexes the matrix by incLanes, then by connection within each lane.
    # The MATSim reader assigns XML ordinals instead, which can differ between
    # incoming edges. Use the actual SUMO indices when removing matrix entries.
    ordered = [connection for lane in lanes for connection in by_lane[lane]]
    if (len(ordered) != len(connections) or len(requests) != len(connections) or len(set(lanes)) != len(lanes)
            or any(index != str(i) or len(response) != len(ordered) or len(foe) != len(ordered)
                   for i, (index, response, foe) in enumerate(requests))):
        raise ValueError(f"SUMO junction {node!r} has inconsistent lanes, connections or request indices")
    surviving_bits = sum(1 << i for i, (source, target, _, _) in enumerate(ordered)
                         if source not in removed and target not in removed)
    for (source, target, _, direction), (_, response, foe) in zip(ordered, requests, strict=True):
        if source not in removed and target not in removed and direction != "t":
            responses[source] |= int(response, 2) & surviving_bits
            foes[source] |= int(foe, 2) & surviving_bits
    return responses, foes


def _movement_features(node, matrix, connections, removed):
    """Keep the extractor's distinctions between edges, lane connections and directions."""
    retained = defaultdict(list)
    for source, target, _, direction in connections:
        if source not in removed:
            directions = retained[source]
            if target not in removed:
                directions.append((target, direction))

    responses, foes = _conflicts(node, matrix, connections, removed)
    for source, turns in retained.items():
        directions = Counter()
        for _, direction in turns:
            directions.update(set(direction.lower()) - {"t"})
        yield source, dict(
            num_to_links=len({target for target, direction in turns if direction != "t"}),
            num_conns=min(6, len(turns)), num_response=min(12, responses[source].bit_count()),
            num_foes=min(12, foes[source].bit_count()), num_left=directions["l"], num_right=directions["r"],
            num_straight=directions["s"], dir_l=int(directions["l"] > 0), dir_r=int(directions["r"] > 0),
            dir_s=int(directions["s"] > 0), dir_multiple_s=int(directions["s"] > 1),
            dir_exclusive=int(all(count == 1 for count in directions.values())),
        )


def _priority_features(incoming):
    levels = {key: _LEVEL.get(highway, _LEVEL["unclassified"]) for key, highway in incoming.items()}
    ordered = sorted(set(levels.values()))
    has_ramp = any("link" in highway for highway in incoming.values())
    for key, level in levels.items():
        relative = len(ordered) - 1 - 2 * ordered.index(level)
        yield key, dict(priority_higher=int(relative > 0), priority_equal=int(relative == 0),
                        priority_lower=int(relative < 0), has_merging_link=int(has_ramp),
                        is_merging_into=_HIGHWAY_LEVELS[ordered[0] - 1][0] if ordered[0] < level else "")


def _recover_curvature(key, shape, length_m):
    """Reproduce MATSim 2026w12 calcCurvature in gon/km for a proven acos overflow."""
    error = f"Cannot recover SUMO curvature for link {key!r} from its edge shape"
    try:
        points = [tuple(map(float, xy.split(","))) for xy in shape.split()]
        vectors = [(u - x, v - y) for (x, y), (u, v) in pairwise(points)]
    except ValueError as exc:
        raise ValueError(error) from exc
    recovered = False
    gon = 0.0
    for (x, y), (u, v) in pairwise(vectors):
        scale = math.sqrt(x * x + y * y) * math.sqrt(u * u + v * v)
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError(error)
        cosine = (x * u + y * v) / scale
        if not math.isfinite(cosine) or abs(cosine) > 1 + 4 * math.ulp(1.0):
            raise ValueError(error)
        if abs(cosine) > 1:
            cosine = math.copysign(1.0, cosine)
            recovered = True
        gon += math.degrees(math.acos(cosine)) / 360 * 400
    if not recovered:
        raise ValueError(error)
    return gon / (length_m / 1000)


def read_updates(path, roads, faster_lanes, nan_lengths):
    """Return successor maxima and features affected by removals in the SUMO graph."""
    removed = {key for key, road in roads.items() if not road.modes}
    removed_incoming = {roads[key].to_node for key in removed}
    incoming = defaultdict(dict)
    matrices = {}
    connections = defaultdict(list)
    changed_junctions = set()
    maxima = {}
    updates = defaultdict(dict)
    for element in _xml_records(path, "net", {1: {"edge", "junction", "connection"}}):
        if element.tag == "edge":
            key = element.attrib["id"]
            road = roads[key]
            if road.modes and key in nan_lengths:
                updates[key]["curvature"] = _recover_curvature(key, element.get("shape", ""), nan_lengths[key])
            if road.modes and road.to_node in removed_incoming:
                highway = element.get("type", "").removeprefix("highway.")
                incoming[road.to_node][key] = highway
        elif element.tag == "junction":
            if not removed:
                continue
            requests = [(r.attrib["index"], r.attrib["response"], r.attrib["foes"])
                        for r in element.findall("request")]
            if requests:
                matrices[element.attrib["id"]] = (element.attrib["incLanes"].split(), requests)
        else:
            source, target, direction = (element.attrib[key] for key in ("from", "to", "dir"))
            if source not in roads or target not in roads:
                raise ValueError(f"Unknown link in SUMO connection {source!r} -> {target!r}")
            node = roads[source].to_node
            if removed:
                connections[node].append((source, target, element.get("fromLane"), direction))
            if source in removed or target in removed:
                changed_junctions.add(node)
            elif direction != "t":
                other = roads[target]
                lanes, speed = maxima.get(source, (0, 0))
                maximum = other.allowed_ms if other.explicit_speed else faster_lanes.get(target, other.allowed_ms)
                maxima[source] = max(lanes, other.lanes), max(speed, maximum)

    for node in changed_junctions:
        for key, features in _movement_features(node, matrices.get(node), connections[node], removed):
            updates[key].update(features)
    for approaches in incoming.values():
        for key, features in _priority_features(approaches):
            updates[key].update(features)
    return maxima, updates
