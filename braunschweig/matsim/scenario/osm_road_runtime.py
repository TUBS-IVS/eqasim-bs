"""Bind OSM-derived road inputs to the directed links in a MATSim scenario."""

import gzip
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET


def service_date(gtfs_date, gtfs_result):
    """Use the exact service date of the converted transit schedule."""
    if gtfs_date in ("dayWithMostServices", "dayWithMostTrips"):
        if not gtfs_result.get("selected_service_date"):
            raise ValueError(f"Missing pt2matsim selected_service_date for {gtfs_date}")
        return date.fromisoformat(gtfs_result["selected_service_date"])
    if gtfs_date == "all":
        return None
    return datetime.strptime(str(gtfs_date), "%Y%m%d").date()


@dataclass(frozen=True, slots=True)
class RuntimeLink:
    way_id: str | None
    from_node: str
    to_node: str
    length_m: float
    modes: frozenset[str]
    start_index: str | None = None
    end_index: str | None = None
    original_from: str | None = None
    original_to: str | None = None

    @property
    def osm_endpoints(self):
        # Joined junctions still use from_node/to_node for lane adjacency.
        return (self.way_id, self.original_from or self.from_node, self.original_to or self.to_node,
                self.start_index, self.end_index)


def read_network_links(path):
    """Keep the directed endpoints, physical length and modes, also for artificial links."""
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    links = {}
    with opener(path, "rb") as stream:
        for _, element in ET.iterparse(stream):
            if element.tag == "link":
                attrs = element.attrib
                values = {a.attrib["name"]: a.text for a in element.iterfind("attributes/attribute")}
                links[attrs["id"]] = RuntimeLink(
                    values.get("osm:way:id"), attrs["from"], attrs["to"],
                    float(attrs["length"]), frozenset(attrs.get("modes", "car").split(",")),
                    values.get("osm:way:startIndex"), values.get("osm:way:endIndex"),
                    values.get("sumo:origFrom"), values.get("sumo:origTo"),
                )
            if element.tag in ("link", "node"):
                element.clear()
    return links


def rebind_links(converted, actual):
    """Match by OSM way, directed endpoints and positions, even if MATSim IDs change.

    A missing or ambiguous identity provides no evidence of a match. Artificial PT links
    have no source way. Their own IDs and topology still matter when checking lane successors.
    """
    actual_by_osm_endpoints = defaultdict(list)
    for link_id, link in actual.items():
        if link.way_id is not None:
            actual_by_osm_endpoints[link.osm_endpoints].append(link_id)
    source_by_osm_endpoints = defaultdict(list)
    for link_id, link in converted.items():
        if link.way_id is not None:
            source_by_osm_endpoints[link.osm_endpoints].append(link_id)

    bound, unbound = {}, {}
    for identity, source_ids in source_by_osm_endpoints.items():
        actual_ids = actual_by_osm_endpoints.get(identity, ())
        if len(source_ids) == len(actual_ids) == 1:
            bound[source_ids[0]] = actual_ids[0]
        else:
            for source_id in source_ids:
                unbound[source_id] = "ambiguous" if actual_ids else "missing"
    return bound, unbound


@dataclass(frozen=True, slots=True)
class LaneBranch:
    represented_lanes: float
    start_from_end_m: float
    capacity_fraction: float
    successors: tuple[str, ...]


def index_source_links(converted):
    """Find converter link records by durable OSM identity for this scenario only."""
    by_identity = defaultdict(list)
    for link_id, link in converted.items():
        if link.way_id is not None and link.start_index is not None and link.end_index is not None:
            by_identity[link.osm_endpoints].append(link_id)
    return by_identity


def converter_link_id(source, source_index):
    identity = tuple(str(source[key]) for key in ("osm_way_id", "start_osm_node", "end_osm_node",
                                                "start_index", "end_index"))
    ids = source_index.get(identity, ())
    if len(ids) != 1:
        raise ValueError(f"Derived OSM input has no unique converter segment for {identity}")
    return ids[0]


def lane_assignments(movement_report, source_index):
    """Translate task 4 branches to the common native writer contract."""
    assignments = {}
    for approach in movement_report["approaches"]:
        if approach["status"] != "generated":
            continue
        approach_id = converter_link_id(approach["source"], source_index)
        assignments[approach_id] = [
            LaneBranch(lane["represented_lanes"], approach["starts_at_meter_from_link_end"],
                       lane["capacity_veh_per_hour"] / approach["approach_capacity_veh_per_hour"],
                       tuple(converter_link_id(successor, source_index) for successor in lane["successors"]))
            for lane in approach["lanes"]
        ]
    return assignments


def read_transit_successors(path):
    """The mapper's scheduled transitions, including its artificial links."""
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    successors = defaultdict(set)
    with opener(path, "rb") as stream:
        for _, element in ET.iterparse(stream):
            if element.tag == "route":
                links = [link.attrib["refId"] for link in element.findall("link")]
                for current, following in zip(links, links[1:]):
                    successors[current].add(following)
            if element.tag in ("route", "transitRoute", "transitLine"):
                element.clear()
    return successors


def bind_lane_rows(assignments, ids, actual, transit_successors, *, routed_modes, ambiguous=frozenset()):
    """Return native lane rows and the outcome for every source approach with a lane proposal."""
    outgoing = defaultdict(list)
    for link_id, link in actual.items():
        outgoing[link.from_node].append(link_id)
    rows, audit = [], {}
    for source_id, branches in assignments.items():
        approach_id = ids.get(source_id)
        if approach_id is None:
            audit[source_id] = "ambiguous_approach" if source_id in ambiguous else "missing_approach"
            continue
        approach = actual[approach_id]
        separation_lengths = {branch.start_from_end_m for branch in branches}
        if len(separation_lengths) != 1 or not 0 < next(iter(separation_lengths)) <= approach.length_m:
            audit[source_id] = "split_position_not_representable"
            continue
        if any(ambiguous.intersection(branch.successors) for branch in branches):
            audit[source_id] = "ambiguous_successor"
            continue
        destinations = [tuple(ids[s] for s in branch.successors if s in ids) for branch in branches]
        union = {target for targets in destinations for target in targets}
        if any(actual[target].from_node != approach.to_node for target in union):
            audit[source_id] = "nonadjacent_successor"
            continue
        if any(not targets for targets in destinations):
            audit[source_id] = "lane_without_successor"
            continue
        expected = set(transit_successors.get(approach_id, ()))
        expected.update(target for target in outgoing[approach.to_node]
                        if approach.modes & actual[target].modes & routed_modes)
        if not expected <= union:
            # Native lanes do not change the road router. Keep every continuation it can assign.
            audit[source_id] = "uncovered_successor"
            continue
        if len({frozenset(targets) for targets in destinations}) < 2:
            audit[source_id] = "no_separate_movements"
            continue
        pruned = any(len(targets) != len(branch.successors) for branch, targets in zip(branches, destinations))
        audit[source_id] = "applied_after_pruning" if pruned else "applied"
        for branch, targets in zip(branches, destinations):
            rows.append((approach_id, branch.represented_lanes, branch.start_from_end_m, branch.capacity_fraction,
                         *targets))
    return rows, audit


def native_writer_arguments(directory, config_name, artifact_prefix, *, lanes=(), changes=()):
    """Materialize the resolved native writer rows in the config directory.

    Without rows, the caller leaves the existing MATSim config and files untouched.
    """
    arguments = []
    for rows, option, basename in ((lanes, "lane", "lanes"), (changes, "change", "network_changes")):
        if not rows:
            continue
        stem = artifact_prefix + basename
        rows_name = stem + ".tsv"
        with (Path(directory) / rows_name).open("w", encoding="utf-8", newline="\n") as stream:
            for row in rows:
                stream.write("\t".join(map(str, row)) + "\n")
        arguments.extend((f"--{option}-rows", rows_name, f"--{option}-file", stem + ".xml.gz"))
    return ["--config-path", config_name, *arguments] if arguments else []


def bind_speed_changes(changes, source_index, ids):
    rows = []
    for change in changes:
        if change["quantity"] != "freespeed_ms":
            raise ValueError(f"Unsupported native network change {change['quantity']!r}")
        source_id = converter_link_id(change["source"], source_index)
        if source_id in ids:
            rows.append((ids[source_id], change["time_s"], "freespeed_m_s", change["value"]))
    return rows
