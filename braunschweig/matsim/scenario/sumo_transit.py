"""Compose directed SUMO roads with complementary pt2matsim infrastructure."""

from collections import Counter, defaultdict
from contextlib import ExitStack
import gzip
import logging
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from braunschweig.matsim.scenario.network_speed_cap import ROAD_MODES
from braunschweig.matsim.scenario.osm_road_attributes import _gzip_writer
from braunschweig.matsim.scenario.osm_road_source import _xml_records


_LOG = logging.getLogger(__name__)
# pt2matsim v22.3 reuses existing pt_<stop ID> links as artificial stops.
# Keep both the physical links and their dedicated nodes outside that namespace.
SUPPLEMENT_PREFIX = "supplement_"
_ORIGINAL = {"from": "sumo:origFrom", "to": "sumo:origTo"}
_TRACK = {"tram": "tram", "rail": "rail", "light_rail": "rail", "subway": "subway"}


def _attr(link, name):
    return link.findtext(f"attributes/attribute[@name='{name}']")


def _modes(link):
    return {mode.strip() for mode in link.attrib["modes"].split(",") if mode.strip()}


def _span(link):
    """Use half-open OSM position intervals in a separate index for each direction."""
    way = _attr(link, "osm:way:id")
    try:
        start, end = (int(_attr(link, f"osm:way:{name}Index")) for name in ("start", "end"))
        if way is None or min(start, end) < 0 or start == end:
            raise ValueError
        int(way)
    except (ValueError, TypeError) as error:
        raise ValueError(f"Missing or invalid directed PT source on link {link.get('id')!r}") from error
    return (way, start < end), (min(start, end), max(start, end))


def _covered(span, intervals):
    start, end = span
    for left, right in sorted(intervals):
        if left > start:
            break
        start = max(start, right)
    return start >= end


def _candidates(path):
    tracks = []
    shared = defaultdict(dict)
    connectors = []
    for link in _xml_records(path, "network", {2: {"node", "link"}}):
        if link.tag != "link":
            continue
        modes = _modes(link)
        road = _attr(link, "osm:way:highway")
        railway = _attr(link, "osm:way:railway")
        track = _TRACK.get(railway)
        if track:
            key, span = _span(link)
            if road or modes & ROAD_MODES:
                # v22.3 retains the railway tag but can emit just car and bus modes.
                shared[key][span, railway] = (link.attrib["from"], link.attrib["to"])
            else:
                # The converter encodes all trams as rail. Do not send trains onto tram tracks.
                link.set("modes", track)
                tracks.append(link)
        if road and "bus" in modes and not modes & ROAD_MODES:
            connectors.append(link)
    return tracks, shared, connectors


def _bind(link, side, routing):
    original = link.attrib[side]
    if routing == original:
        return
    link.set(side, routing)
    ET.SubElement(link.find("attributes"), "attribute", name=_ORIGINAL[side],
                  attrib={"class": "java.lang.Long"}).text = original


def _share_track(link, railway):
    existing = _attr(link, "osm:way:railway")
    if existing is None:
        ET.SubElement(link.find("attributes"), "attribute", name="osm:way:railway",
                      attrib={"class": "java.lang.String"}).text = railway
    elif existing != railway:
        raise ValueError(f"Conflicting railway tags on shared link {link.get('id')!r}")
    link.set("modes", ",".join(sorted(_modes(link) | {_TRACK[railway]})))


def _attached(connectors, incoming, outgoing):
    """Find chains reachable from, or leading to, a permitted directed bus link."""
    attached = set()
    for side, other, seeds in (("from", "to", incoming), ("to", "from", outgoing)):
        adjacency = defaultdict(list)
        for link in connectors:
            adjacency[link.attrib[side]].append(link)
        pending = list(seeds.intersection(adjacency))
        while pending:
            for link in adjacency.pop(pending.pop(), ()):
                attached.add(link)
                pending.append(link.attrib[other])
    return [link for link in connectors if link in attached]


def _native_tram_key(link):
    """Non-highway tramways have origId but no directed road positions."""
    if _attr(link, "osm:way:startIndex") is not None:
        return _span(link)[0]
    way = _attr(link, "sumo:origId")
    signed = re.fullmatch(r"(-?)([0-9]+)(?:#[0-9]+)?", link.attrib["id"])
    if not signed or signed[2] != way:
        raise ValueError(f"Unproven SUMO tramway direction on link {link.get('id')!r}, origId={way!r}")
    # The sign identifies direction. The split suffix is never an OSM position.
    return way, not signed[1]


def _tram_spans(edges, positions, forward):
    """Only a connected, directed native path between known positions covers a PT interval."""
    successors = defaultdict(set)
    bounds = defaultdict(set)
    spans = []
    for edge in edges:
        successors[edge.attrib["from"]].add(edge.attrib["to"])
        if _attr(edge, "osm:way:startIndex") is not None:
            spans.append(_span(edge)[1])
        for side, name in _ORIGINAL.items():
            original = _attr(edge, name) or edge.attrib[side]
            indices = positions.get(original, ())
            if len(indices) == 1:
                bounds[edge.attrib[side]].update(indices)
    for node, starts in bounds.items():
        pending = list(successors[node])
        seen = {node}
        while pending:
            other = pending.pop()
            if other in seen:
                continue
            seen.add(other)
            if other not in bounds:
                pending.extend(successors[other])
                continue
            # Multiple original nodes can be contracted into the same junction.
            for start in starts:
                for end in bounds[other]:
                    if start != end and (start < end) == forward:
                        spans.append((min(start, end), max(start, end)))
    return spans


def _merge_tramways(tracks, native, counts):
    """Use native bus/tram edges even where the two converters split the way differently."""
    positions = defaultdict(lambda: defaultdict(set))
    for link in tracks:
        key, span = _span(link)
        if key in native and link.get("modes") == "tram":
            start, end = span if key[1] else span[::-1]
            positions[key][link.attrib["from"]].add(start)
            positions[key][link.attrib["to"]].add(end)

    spans = {key: _tram_spans(edges, positions[key], key[1]) for key, edges in native.items()}

    keep = []
    for link in tracks:
        key, (start, end) = _span(link)
        if key not in native or link.get("modes") != "tram":
            keep.append(link)
        elif _covered((start, end), spans[key]):
            counts["tram_links_replaced"] += 1
        elif not spans[key] or any(left < end and right > start for left, right in spans[key]):
            # A contracted junction can remove the common endpoint. Do not
            # create an unverified parallel tram link or guess its attachment.
            counts["tram_links_unresolved"] += 1
        else:
            keep.append(link)
    return keep


def _joined_members(sumo_path):
    """Include internal gap boundaries, which need not be PT endpoints."""
    members = defaultdict(set)
    if sumo_path is not None:
        for junction in _xml_records(sumo_path, "net", {1: {"junction"}}):
            for param in junction.iterfind("param[@key='origId']"):
                for original in param.attrib["value"].split():
                    members[original].add(junction.attrib["id"])
    return members


def _joined_chain(span, endpoints, forward, edges, members):
    """Prove a partial interval using only directed source positions and junction memberships.

    Walk in ascending OSM index order, swapping both ends for reverse travel.
    A missing interval is internal only if *both* boundary nodes belong to
    the same unique SUMO junction at the actual connection. Never infer a
    contraction just because two links meet or a cluster ID looks familiar.
    """
    start, end = span
    first, last = ("from", "to") if forward else ("to", "from")
    origin, destination = endpoints if forward else endpoints[::-1]
    parts = [(part, edge) for part, edge in edges if part[0] < end and start < part[1]]
    if not parts or not members:
        return []
    parts.sort(key=lambda pair: pair[0])

    def boundary(index, node, next_index, next_node, routing):
        if index == next_index:
            return node == next_node and members.get(node, {node}) == {routing}
        return (index < next_index and node != next_node
                and members.get(node) == members.get(next_node) == {routing})

    routing = parts[0][1].attrib[first]
    for (left, right), edge in parts:
        source = _attr(edge, _ORIGINAL[first]) or edge.attrib[first]
        if edge.attrib[first] != routing or not boundary(start, origin, left, source, routing):
            return []
        routing = edge.attrib[last]
        origin = _attr(edge, _ORIGINAL[last]) or routing
        start = right
    if not boundary(start, origin, end, destination, routing):
        return []
    return [edge for _, edge in parts]


def compose(*, road_path: Path, pt_path: Path, output_path: Path, sumo_path: Path | None = None,
            removed_bike_links: set[str] | None = None) -> dict:
    """Compose on all roads. Supply an empty set to omit and audit bike-only links at export."""
    if output_path.resolve() in {road_path.resolve(), pt_path.resolve()}:
        raise ValueError("Transit composition requires a separate output file")
    tracks, shared, connectors = _candidates(pt_path)
    candidates = {link.attrib[side] for link in connectors for side in _ORIGINAL}
    bus_ways = {_span(link)[0][0] for link in connectors}
    counts = Counter(road_links=0, bus_road_links=0, native_tram_links=0, native_tram_blocked=0,
                     tram_links_replaced=0, tram_links_unresolved=0,
                     bus_connectors_added=0, bus_connectors_covered=0, bus_connectors_unresolved=0,
                     bus_connectors_unattached=0, bus_connectors_blocked=0, shared_track_unresolved=0)
    # A connector can end at an interior member of a contracted junction.
    # Such a member cannot be recovered from incident road links alone.
    members = _joined_members(sumo_path) if candidates or shared else {}
    joined = defaultdict(set)
    for original in candidates:
        for routing in members.get(original, ()):
            joined[routing].add(original)
    counts.update(bus_connectors_contracted=0, track_links_contracted=0)
    counts.update(bus_connectors_covered_via_junctions=0, shared_track_covered_via_junctions=0)
    aliases = defaultdict(set)
    incoming, outgoing = set(), set()
    covered = defaultdict(list)
    permitted = defaultdict(list)
    uncertain = set()
    shared_links = {}
    native_trams = defaultdict(list)
    track_nodes = {}
    matched = defaultdict(list)
    directed = defaultdict(list)
    bike_nodes, other_nodes = set(), set()
    if removed_bike_links:
        raise ValueError("Expected an empty set for removed bike links")
    for link in _xml_records(road_path, "network", {2: {"node", "link"}}):
        if link.tag == "node":
            for original in joined.get(link.attrib["id"], ()):
                aliases[original].add(link.attrib["id"])
            if link.attrib["id"] in candidates:
                aliases[link.attrib["id"]].add(link.attrib["id"])
            continue
        counts["road_links"] += 1
        modes = _modes(link)
        if removed_bike_links is not None:
            if modes == {"bike"}:
                removed_bike_links.add(link.attrib["id"])
                bike_nodes.update((link.attrib["from"], link.attrib["to"]))
            else:
                other_nodes.update((link.attrib["from"], link.attrib["to"]))
        for side, name in _ORIGINAL.items():
            routing = link.attrib[side]
            original = _attr(link, name) or routing
            if original in candidates:
                aliases[original].add(routing)
            # Another member of a joined junction can anchor the connector.
            if "bus" in modes and (routing in candidates or routing != original):
                (outgoing if side == "from" else incoming).add(routing)
        counts["bus_road_links"] += "bus" in modes
        if _attr(link, "type") == "railway.tram":
            key = _native_tram_key(link)
            native_trams[key].append(link)
            counts["native_tram_links"] += 1
            if _attr(link, "sumo:allowsTram") == "false":
                counts["native_tram_blocked"] += 1
            else:
                shared_links[link.attrib["id"]] = "tram"
                for side, name in _ORIGINAL.items():
                    original = _attr(link, name) or link.attrib[side]
                    _track_node(track_nodes, "tram", original, link.attrib[side])
            if key not in shared and key[0] not in bus_ways:
                continue
        way = _attr(link, "osm:way:id")
        if not way or _attr(link, "sumo:sourceStatus") not in (None, "resolved"):
            uncertain.update((_attr(link, "sumo:origId") or "").split())
            continue
        if way not in bus_ways and (way, True) not in shared and (way, False) not in shared:
            continue
        key, span = _span(link)
        directed[key].append((span, link))
        if way in bus_ways:
            covered[key].append(span)
            if "bus" in modes:
                permitted[key].append(span)
        if key in shared:
            intervals = shared[key]
            if not _covered(span, [part for part, _ in intervals]):
                continue
            railway, = {tag for _, tag in intervals}
            if railway == "tram" and _attr(link, "sumo:allowsTram") == "false":
                continue
            shared_links[link.attrib["id"]] = railway
            matched[key].append(span)
            for side, name in _ORIGINAL.items():
                original = _attr(link, name) or link.attrib[side]
                _track_node(track_nodes, _TRACK[railway], original, link.attrib[side])
    if native_trams:
        tracks = _merge_tramways(tracks, native_trams, counts)
    counts["shared_track_links"] = len(shared_links)

    # A connector may only fill a completely missing interval. Never duplicate a
    # native road, including a partial overlap with a bus prohibition.
    missing = []
    for link in connectors:
        key, (start, end) = _span(link)
        intervals = covered[key]
        if _covered((start, end), intervals):
            counts["bus_connectors_covered"] += 1
            counts["bus_connectors_blocked"] += not _covered((start, end), permitted[key])
            continue
        if key[0] in uncertain or any(len(aliases[link.attrib[side]]) > 1 for side in _ORIGINAL):
            counts["bus_connectors_unresolved"] += 1
            continue
        if any(left < end and right > start for left, right in intervals):
            endpoints = link.attrib["from"], link.attrib["to"]
            chain = _joined_chain((start, end), endpoints, key[1], directed[key], members)
            if chain and all("bus" in _modes(edge) for edge in chain):
                counts["bus_connectors_covered"] += 1
                counts["bus_connectors_covered_via_junctions"] += 1
            else:
                counts["bus_connectors_unresolved"] += 1
                counts["bus_connectors_blocked"] += bool(chain)
            continue
        loop = link.get("from") == link.get("to")
        for side in _ORIGINAL:
            original = link.attrib[side]
            _bind(link, side, next(iter(aliases[original]), original))
        if link.get("from") == link.get("to"):
            counts["bus_connectors_unresolved" if loop else "bus_connectors_contracted"] += 1
            continue
        missing.append(link)
    added = _attached(missing, incoming, outgoing)
    counts["bus_connectors_added"] = len(added)
    counts["bus_connectors_unattached"] = len(missing) - len(added)
    new_nodes = {}
    for link in added:
        railway = _attr(link, "osm:way:railway")
        if railway in _TRACK:
            _share_track(link, railway)
            key, span = _span(link)
            matched[key].append(span)
        for side, name in _ORIGINAL.items():
            node = link.attrib[side]
            original = _attr(link, name) or node
            if not aliases[original]:
                new_nodes[node] = original
            if railway in _TRACK:
                _track_node(track_nodes, _TRACK[railway], original, node)
    for key, entries in shared.items():
        for (span, railway), endpoints in entries.items():
            if _covered(span, matched[key]):
                continue
            chain = _joined_chain(span, endpoints, key[1], directed[key], members)
            if (key[0] not in uncertain and chain
                    and all(shared_links.get(edge.attrib["id"]) == railway for edge in chain)):
                counts["shared_track_covered_via_junctions"] += 1
            else:
                counts["shared_track_unresolved"] += 1

    # A crossing with the same OSM node is not a switch. Connect dedicated
    # track to roads only at the ends of explicitly shared track of this mode.
    separate = []
    for link in tracks:
        loop = link.get("from") == link.get("to")
        for side in _ORIGINAL:
            original = link.attrib[side]
            routing = track_nodes.get((link.get("modes"), original))
            if routing is None:
                routing = SUPPLEMENT_PREFIX + "rail_" + original
                new_nodes[routing] = original
            _bind(link, side, routing)

        if not loop and link.get("from") == link.get("to"):
            counts["track_links_contracted"] += 1
        else:
            separate.append(link)
    counts["track_links_added"] = len(separate)
    additions = separate + added
    if removed_bike_links is not None:
        # A bike-only road may have gained a tram or rail mode during composition.
        # Keep the endpoints of every supplement, including bus-only approaches.
        removed_bike_links.difference_update(shared_links)
        bike_nodes.difference_update(other_nodes, track_nodes.values())
        bike_nodes.difference_update(link.attrib[side] for link in additions for side in _ORIGINAL)
        counts["bike_only_links_removed"] = len(removed_bike_links)
        counts["bike_only_nodes_removed"] = len(bike_nodes)
    _write(road_path, pt_path, output_path, shared_links, new_nodes, additions,
           removed_bike_links or set(), bike_nodes)
    if (counts["shared_track_unresolved"] or counts["tram_links_unresolved"]
            or counts["bus_connectors_unresolved"] or counts["bus_connectors_unattached"]):
        _LOG.warning("Incomplete PT infrastructure on SUMO roads: %s", dict(counts))
    counts["bus_connector_candidates"] = len(connectors)
    return {**counts, "bus_connector_share_added": len(added) / len(connectors) if connectors else None}


def _track_node(nodes, mode, original, routing):
    if nodes.setdefault((mode, original), routing) != routing:
        raise ValueError(f"Ambiguous {mode} attachment for OSM node {original}")


def _write(road_path, pt_path, output_path, shared_links, new_nodes, additions, removed_links, removed_nodes):
    """Stream native sections and attributes, keeping one link start per line for the cap."""
    extra_ids = set()
    for link in additions:
        key = SUPPLEMENT_PREFIX + link.attrib["id"]
        if key in extra_ids:
            raise ValueError(f"Duplicate PT link ID {key!r}")
        extra_ids.add(key)
        link.set("id", key)
    by_source = defaultdict(list)
    for key, original in new_nodes.items():
        by_source[original].append(key)

    with ExitStack() as stack:
        source = stack.enter_context(gzip.open(road_path, "rb"))
        target = _gzip_writer(stack, output_path)
        target.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<!DOCTYPE network SYSTEM "http://www.matsim.org/files/dtd/network_v2.dtd">\n')

        def emit(element):
            element.tail = None
            target.write(ET.tostring(element, encoding="unicode") + "\n")

        parents = []
        for event, element in ET.iterparse(source, events=("start", "end")):
            if event == "start":
                if not parents or len(parents) == 1 and element.tag in {"nodes", "links"}:
                    attrs = "".join(f" {k}={quoteattr(v)}" for k, v in element.attrib.items())
                    target.write(f"<{element.tag}{attrs}>\n")
                parents.append(element)
                continue
            parents.pop()
            if element.tag == "nodes" and len(parents) == 1:
                if by_source:
                    for node in _xml_records(pt_path, "network", {2: {"node", "link"}}):
                        if node.tag == "link":
                            break
                        for key in by_source.pop(node.attrib["id"], ()):
                            node.set("id", key)
                            emit(node)
                    if by_source:
                        raise ValueError(f"Missing PT node {next(iter(by_source))!r}")
                target.write("</nodes>\n")
            elif element.tag == "links" and len(parents) == 1:
                for link in additions:
                    emit(link)
                target.write("</links>\n")
            elif not parents:
                target.write("</network>\n")
            elif len(parents) == 1 or len(parents) == 2 and parents[-1].tag in {"nodes", "links"}:
                key = element.get("id")
                if (element.tag == "node" and key in new_nodes) or (element.tag == "link" and key in extra_ids):
                    raise ValueError(f"PT {element.tag} ID collides with SUMO: {key!r}")
                if element.tag == "link" and key in shared_links:
                    _share_track(element, shared_links[key])
                if not ((element.tag == "node" and key in removed_nodes)
                        or (element.tag == "link" and key in removed_links)):
                    emit(element)
                parents[-1].remove(element)
