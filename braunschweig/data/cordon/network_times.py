"""Free-flow car travel times of the in-commuters on the car network: gate to workplace, real home to gate (ADR-0217),
and real home to workplace without a gate (ADR-0262).

The in-commuters of ``braunschweig.synthesis.incommuters`` enter the simulated region at a road gate and drive to a
workplace inside it; most of them start at a real home in the ring around the region. Their home departure is the
work arrival minus the travel time; this module supplies both parts of that travel time as shortest-path times on the
car network without congestion (link length over link free speed, plus the time lost at a crossing), instead of the straight-line distance
times a detour factor at a fixed speed: the part inside the region (gate -> workplace, a forward search from the gate)
and the part outside it (real home -> gate, a reverse search to the gate). The eqasim scenario cutter times the
outside part of a cut car trip the same way: departure plus the routed time to the crossing link (ADR-0145).

A driver with a real home is routed from that home to the workplace, whatever gate was drawn for it. The third time
(real home -> workplace) is therefore the one its departure uses; the two parts over the gate stay for the in-commuters
without a real home and as the fallback (ADR-0262).

The network is the enlarged, pre-cut network of ``matsim.scenario.supply.processed`` (EPSG:25832, metres): the
network the simulation finally drives on is cut with the finished population, which holds these very agents, so it
cannot be an input of their synthesis (ADR-0217; ``scripts/check_gate_times_against_final_network.py`` measures the
difference of the inside part on the same pairs afterwards).

Rules (all distances in metres, all times in seconds):

* **Graph.** Directed; one edge per car link (``car`` in the link's ``modes``) with weight ``length / freespeed``, plus
  the crossing penalty where the link ends at a node with more than one incoming link. This is the rule of
  ``DefaultCrossingPenalty`` in eqasim-java-bs, by which the simulation drives (ADR-0320): it counts the links of every
  mode, and no link is exempt as the major one, because Java compares the capacity of a link with its own, too. Of
  two parallel links the faster one counts. A car link with a length or free speed of zero or less raises.
* **The gate's start.** ``ENTRY_END``: the end (to-) node of the gate's entry link, i.e. the vehicle has crossed into
  the region on that link. ``BOTH_ENDS``: the gate's link has no known driving direction; both of its nodes count and
  the smaller time wins (a flagged shortcut that ignores the driving direction on that one link). A gate whose start
  link is not a car link of the network starts, when its point is given, on the nearest car link (ties by link id),
  always under ``BOTH_ENDS`` (the nearest link may be the outbound twin); ``resolve_start_links`` flags it
  ``remapped``.
* **Inside: gate -> workplace** (:meth:`GateTimeLookup.evaluate`): forward search from the gate's start node(s); the
  workplace's time is the time TO the end node of its snap link nearer to it (ties: the smaller time). The gap from
  the workplace to its link (``gap_m``) is not part of the network time; the caller times it at the region's free
  speed (:func:`free_speed_kmh`), as the home gap at the ring's.
* **Outside: real home -> gate** (:meth:`GateTimeLookup.evaluate_outside`): reverse search (transposed graph) to the
  gate's start node(s), the same start rule; the home's time is the time FROM the end node of its snap link nearer to
  it (ties: the smaller time). A real home snaps within its own distance (``max_home_snap_distance_m``), because the
  ring of real origins reaches beyond the enlarged network and the simulation attaches such a home to its nearest
  link anyway; the gap from the home to its link (``gap_m``) is not part of the network time.
* **Direct: real home -> workplace** (:meth:`GateTimeLookup.evaluate_direct`): forward search from the home's node to
  the workplace's node, each chosen and limited as in the two parts above; no gate and no start rule is involved.
* **Snapping.** A workplace or home snaps to the nearest snap-candidate car link (the straight segment between its two
  nodes; ties by ``link_id``) within ``max_snap_distance_m``. Snap candidates mirror eqasim's facility placement, where
  the simulation attaches the activity: ``OSMFacilityPlacementVoter`` rejects every link whose ``osm:way:highway``
  contains one of :data:`EXCLUDED_SNAP_HIGHWAY_PARTS` (ADR-0167); a link without that attribute stays a candidate.
  The excluded links stay in the graph.
* **Reason.** ``snap_too_far`` when no snap candidate lies within the distance of the point (direct: of either point),
  ``unreachable`` when no path joins the node and the gate (direct: the two nodes), else ``ok``; the time is NaN unless
  ``ok``.

Pure: no random number is drawn. One Dijkstra search per gate (direct: per distinct home node) that occurs in a call,
evaluated one by one and dropped after use (one full-network time array in memory at a time).
"""
from __future__ import annotations

import gzip
import logging
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Mapping, Sequence

import numpy as np
import pandas as pd
import scipy.sparse
import shapely
from scipy.sparse.csgraph import dijkstra

logger = logging.getLogger(__name__)

OK, SNAP_TOO_FAR, UNREACHABLE = "ok", "snap_too_far", "unreachable"
ENTRY_END, BOTH_ENDS = "entry_end", "both_ends"

LINK_COLUMNS = ["link_id", "from_pos", "to_pos", "length_m", "freespeed_m_s", "time_s"]
#: Link attribute carrying the OSM road class of a link (written by pt2matsim).
HIGHWAY_ATTRIBUTE = "osm:way:highway"
#: Parts of ``osm:way:highway`` that eqasim's ``OSMFacilityPlacementVoter`` rejects for placing an activity (ADR-0167):
#: a link whose class contains one of them is no snap candidate for a workplace or a home.
EXCLUDED_SNAP_HIGHWAY_PARTS = ("motorway", "trunk", "_link")


def read_car_link_times(network_path: str, *, crossing_penalty_s: float = 0.0, highway_attribute: str = HIGHWAY_ATTRIBUTE,
                        ) -> tuple[np.ndarray, pd.DataFrame]:
    """Stream-parse a MATSim network XML(.gz) into node coordinates and the free-flow time of every car link.

    Returns ``(node_xy, links)``: ``node_xy`` is an ``n x 2`` float array of the node coordinates in the order of the
    file (a node's row is its position); ``links`` holds ``LINK_COLUMNS`` for the links whose ``modes`` contain
    ``car``, with ``from_pos``/``to_pos`` the node positions and ``time_s = length_m / freespeed_m_s`` plus
    ``crossing_penalty_s`` (seconds, 0 or more) into a node with more than one incoming link of any mode, and
    ``capacity_veh_per_h`` (converted from the network's ``capperiod``, default one hour) for the gate entry link
    selection (:func:`selection_links`) and ``highway`` (the link's ``highway_attribute``, None where absent)
    for the snap candidates. A car link with a length or a free speed of zero or less raises ``ValueError`` naming
    the link.
    """
    if not (np.isfinite(crossing_penalty_s) and crossing_penalty_s >= 0.0):
        raise ValueError("[network_times] crossing_penalty_s must be a finite number of seconds >= 0, got %r"
                         % (crossing_penalty_s,))
    opener = gzip.open if str(network_path).endswith(".gz") else open
    incoming: Counter[str] = Counter()
    positions: dict[str, int] = {}
    coordinates: list[tuple[float, float]] = []
    rows = []
    capacity_period_s = 3600.0
    with opener(network_path, "rb") as handle:
        for event, elem in ET.iterparse(handle, events=("start", "end")):
            if event == "start":
                if elem.tag == "links" and elem.get("capperiod"):
                    hours, minutes, seconds = (float(part) for part in elem.get("capperiod").split(":"))
                    capacity_period_s = hours * 3600.0 + minutes * 60.0 + seconds
                continue
            if elem.tag == "node":
                positions[elem.get("id")] = len(coordinates)
                coordinates.append((float(elem.get("x")), float(elem.get("y"))))
                elem.clear()
            elif elem.tag == "link":
                incoming[elem.get("to")] += 1
                modes = {mode.strip() for mode in (elem.get("modes") or "").split(",")}
                if "car" in modes:
                    link_id, source, target = elem.get("id"), elem.get("from"), elem.get("to")
                    if source not in positions or target not in positions:
                        raise ValueError("[network_times] car link %s references an unknown node in %s"
                                         % (link_id, network_path))
                    length_m, freespeed_m_s = float(elem.get("length")), float(elem.get("freespeed"))
                    if not (length_m > 0.0 and freespeed_m_s > 0.0):
                        raise ValueError("[network_times] car link %s has length %r m and free speed %r m/s; both must "
                                         "be > 0 for a free-flow time (network %s)"
                                         % (link_id, length_m, freespeed_m_s, network_path))
                    highway = next((attr.text for attr in elem.iter("attribute")
                                    if attr.get("name") == highway_attribute), None)
                    rows.append((link_id, positions[source], positions[target], length_m, freespeed_m_s,
                                 float(elem.get("capacity")), highway))
                elem.clear()
    if not rows:
        raise ValueError("[network_times] no car link parsed from %s" % network_path)
    links = pd.DataFrame(rows, columns=LINK_COLUMNS[:-1] + ["capacity_veh_per_h", "highway"])
    links["time_s"] = links["length_m"] / links["freespeed_m_s"]
    if crossing_penalty_s > 0.0:
        is_crossing = np.zeros(len(coordinates), dtype=bool)
        is_crossing[[positions[node] for node, count in incoming.items() if count > 1 and node in positions]] = True
        penalised = is_crossing[links["to_pos"].to_numpy()]
        links.loc[penalised, "time_s"] += float(crossing_penalty_s)
        logger.info("[network_times] %d of %d car links (%.1f %%) end at a crossing and take %.1f s longer",
                    int(penalised.sum()), len(links), 100.0 * penalised.mean(), crossing_penalty_s)
    links["capacity_veh_per_h"] *= 3600.0 / capacity_period_s
    return np.asarray(coordinates, dtype=float).reshape(-1, 2), links[LINK_COLUMNS + ["capacity_veh_per_h", "highway"]]


def is_snap_candidate(highway, excluded_parts: Sequence[str] = EXCLUDED_SNAP_HIGHWAY_PARTS) -> np.ndarray:
    """True per link where an activity may be attached: no ``osm:way:highway`` value, or one that contains none of
    ``excluded_parts`` (the rule of eqasim's ``OSMFacilityPlacementVoter``, ADR-0167)."""
    values = pd.Series(highway, dtype=object)
    excluded = np.zeros(len(values), dtype=bool)
    present = values.notna().to_numpy()
    for part in excluded_parts:
        excluded[present] |= values[present].astype(str).str.contains(part, regex=False).to_numpy()
    return ~excluded


def free_speed_kmh(node_xy: np.ndarray, links: pd.DataFrame, region, *, inside: bool,
                   excluded_parts: Sequence[str] = EXCLUDED_SNAP_HIGHWAY_PARTS) -> dict:
    """The length-weighted mean free speed (km/h) of the snap-candidate car links inside the region (``inside=True``,
    v_region) or in the ring around it (``inside=False``, v_ring) (ADR-0217): the speed the access gap of a workplace
    (v_region) or a real home (v_ring) to its snap link is timed with.

    Membership test: the link's midpoint (the middle of the straight segment between its two nodes) is inside
    ``region`` (``shapely.contains_xy``; the union of the region's municipalities, EPSG:25832), or for the ring is
    NOT; a midpoint on the region's boundary counts as outside. Every link of the network file lies inside the network
    extent, so outside the region means in the ring. Snap candidates are the links of :func:`is_snap_candidate` (no
    motorway, trunk or ``*_link``), as for the snap itself. Returns ``{"speed_kmh", "n_links", "length_km"}``; raises
    ``ValueError`` when no such link exists.
    """
    from_xy, to_xy = node_xy[links["from_pos"].to_numpy()], node_xy[links["to_pos"].to_numpy()]
    mid_x, mid_y = (from_xy[:, 0] + to_xy[:, 0]) / 2.0, (from_xy[:, 1] + to_xy[:, 1]) / 2.0
    highway = links["highway"].to_numpy() if "highway" in links.columns else np.full(len(links), None)
    in_region = shapely.contains_xy(region, mid_x, mid_y)
    selected = is_snap_candidate(highway, excluded_parts) & (in_region if inside else ~in_region)
    length_m = links["length_m"].to_numpy(dtype=float)[selected]
    if not len(length_m):
        side, what = ("inside", "workplace") if inside else ("outside", "home")
        raise ValueError(f"[network_times] no snap-candidate car link lies {side} the region: the free speed for the "
                         f"{what} access gap cannot be computed (a wrong region polygon or CRS?)")
    speed_m_s = links["freespeed_m_s"].to_numpy(dtype=float)[selected]
    return {"speed_kmh": float((length_m * speed_m_s).sum() / length_m.sum() * 3.6),
            "n_links": int(len(length_m)), "length_km": float(length_m.sum() / 1000.0)}


def selection_links(node_xy: np.ndarray, links: pd.DataFrame) -> pd.DataFrame:
    """The car links of :func:`read_car_link_times` in the schema of
    ``braunschweig.data.cordon.gate_facility_links.read_car_links``, so the gate entry link selection runs on the
    same single parse. Node ids are the node positions (the selection only compares them for equality); every row
    allows car (only car links are kept, and the selection keeps only car links)."""
    from_xy, to_xy = node_xy[links["from_pos"].to_numpy()], node_xy[links["to_pos"].to_numpy()]
    return pd.DataFrame({"link_id": links["link_id"].astype(str).to_numpy(),
                         "from_node": links["from_pos"].to_numpy(), "to_node": links["to_pos"].to_numpy(),
                         "from_x": from_xy[:, 0], "from_y": from_xy[:, 1], "to_x": to_xy[:, 0], "to_y": to_xy[:, 1],
                         "capacity_veh_per_h": links["capacity_veh_per_h"].to_numpy(dtype=float),
                         "allows_car": True})


def build_time_graph(n_nodes: int, links: pd.DataFrame) -> scipy.sparse.csr_matrix:
    """Directed ``n_nodes x n_nodes`` graph weighted by ``time_s``; of two parallel links the faster one counts."""
    fastest = links.groupby(["from_pos", "to_pos"], sort=True)["time_s"].min()
    return scipy.sparse.csr_matrix(
        (fastest.to_numpy(dtype=float),
         (fastest.index.get_level_values(0).to_numpy(), fastest.index.get_level_values(1).to_numpy())),
        shape=(int(n_nodes), int(n_nodes)))


def times_from(graph, sources: Sequence[int]) -> np.ndarray:
    """Seconds to every node from the nearer of ``sources``; infinity where no path exists. On the transposed graph:
    seconds FROM every node to the nearer of ``sources``."""
    return dijkstra(graph, directed=True, indices=np.asarray(list(sources), dtype=int), min_only=True)


def gate_start_rules(gates, selection=None) -> tuple[dict, dict]:
    """Where the search of each gate starts, from the gate link selection of ADR-0167.

    ``gates`` is the ``gates`` frame of ``braunschweig.synthesis.cordon_gates`` (``gate_id``, ``link_id``: the
    representative crossing link); ``selection`` the output of
    ``braunschweig.data.cordon.gate_facility_links.select_gate_facility_links``. A gate the selection resolves
    (status ``linked``: an inward entry link with a feeding carriageway) starts at the end of its ``entry_link_id``
    (``ENTRY_END``); every other gate on both ends of its own link (``BOTH_ENDS``). ``selection=None`` (the
    facilities stage does not pin the gate homes to an entry link): every gate under ``BOTH_ENDS``. Returns
    ``(gate_links, start_rule)`` keyed by gate id, link ids as strings.
    """
    own_link = dict(zip(gates["gate_id"], gates["link_id"].astype(str)))
    gate_links, start_rule = {}, {}
    resolved = ({} if selection is None else
                {row.gate_id: str(row.entry_link_id) for row in selection.itertuples(index=False)
                 if row.status == "linked" and pd.notna(row.entry_link_id)})
    for gate_id, link_id in own_link.items():
        if gate_id in resolved:
            gate_links[gate_id], start_rule[gate_id] = resolved[gate_id], ENTRY_END
        else:
            gate_links[gate_id], start_rule[gate_id] = link_id, BOTH_ENDS
    return gate_links, start_rule


class GateTimeLookup:
    """Free-flow car times between a gate and a point, or between two points, on one network (module docstring for the
    rules).

    ``gate_links`` maps a gate id to its start link id, ``start_rule`` a gate id to ``ENTRY_END`` or ``BOTH_ENDS``
    (``None``: ``BOTH_ENDS`` for every gate). ``gate_points`` (optional, gate id -> ``(x, y)``) lets a gate whose
    link is missing from this network start on the nearest car link under ``BOTH_ENDS``; without it a missing gate
    link raises. ``snap_excluded_highway_parts``: the ``osm:way:highway`` parts that make a link no snap candidate.
    """

    def __init__(self, node_xy: np.ndarray, links: pd.DataFrame, gate_links: Mapping[object, str], *,
                 max_snap_distance_m: float, start_rule: Mapping[object, str] | None = None,
                 gate_points: Mapping[object, tuple[float, float]] | None = None,
                 snap_excluded_highway_parts: Sequence[str] = EXCLUDED_SNAP_HIGHWAY_PARTS,
                 max_home_snap_distance_m: float | None = None):
        if not float(max_snap_distance_m) > 0.0:
            raise ValueError("[network_times] max_snap_distance_m must be > 0, got %r" % (max_snap_distance_m,))
        self.node_xy = np.asarray(node_xy, dtype=float)
        self.links = links.reset_index(drop=True).assign(link_id=lambda df: df["link_id"].astype(str))
        self.graph = build_time_graph(len(self.node_xy), self.links)
        self.gate_links = {g: str(link) for g, link in gate_links.items()}
        self.start_rule = dict(start_rule) if start_rule is not None else {}
        for gate_id, rule in self.start_rule.items():
            if rule not in (ENTRY_END, BOTH_ENDS):
                raise ValueError("[network_times] unknown start rule %r of gate %r" % (rule, gate_id))
        self.gate_points = dict(gate_points) if gate_points is not None else {}
        self.max_snap_distance_m = float(max_snap_distance_m)
        # A real home may lie beyond the enlarged network's extent (the ring of origins reaches farther): it snaps within
        # its own, larger distance; the gap to its link is timed by the caller (ADR-0217). None: the workplace distance.
        self.max_home_snap_distance_m = (self.max_snap_distance_m if max_home_snap_distance_m is None
                                         else float(max_home_snap_distance_m))
        if not self.max_home_snap_distance_m > 0.0:
            raise ValueError("[network_times] max_home_snap_distance_m must be > 0, got %r" % (max_home_snap_distance_m,))
        self.snap_excluded_highway_parts = tuple(snap_excluded_highway_parts)
        self._row_by_link = dict(zip(self.links["link_id"], range(len(self.links))))
        segments = shapely.linestrings(np.stack([
            self.node_xy[self.links["from_pos"].to_numpy()], self.node_xy[self.links["to_pos"].to_numpy()]], axis=1))
        # Every car link may carry a gate's start; only the snap candidates may carry a workplace or a home.
        self._all_rows = np.arange(len(self.links))
        self._all_tree = shapely.STRtree(segments)
        highway = self.links["highway"] if "highway" in self.links.columns else pd.Series([None] * len(self.links))
        self._snap_rows = np.flatnonzero(is_snap_candidate(highway.to_numpy(), self.snap_excluded_highway_parts))
        self._snap_tree = shapely.STRtree(segments[self._snap_rows])
        self._reverse_graph = None
        self._start_link_by_gate: dict[object, str] = {}

    def rule_of(self, gate_id) -> str:
        """The start rule in effect: ``BOTH_ENDS`` for a remapped start, else the given rule."""
        if self.start_link_of(gate_id) != self.gate_links.get(gate_id):
            return BOTH_ENDS
        return self.start_rule.get(gate_id, BOTH_ENDS)

    def start_link_of(self, gate_id) -> str:
        """The link the search of ``gate_id`` starts on (its gate link, or the nearest car link when remapped)."""
        if gate_id not in self._start_link_by_gate:
            link_id = self.gate_links.get(gate_id)
            if link_id is None:
                raise KeyError("[network_times] gate %r has no gate link" % (gate_id,))
            if link_id not in self._row_by_link:
                if gate_id not in self.gate_points:
                    raise KeyError("[network_times] gate link %s of gate %r is not a car link of this network and "
                                   "no gate point was given to start on the nearest one" % (link_id, gate_id))
                x, y = self.gate_points[gate_id]
                link_id = self._nearest_links(np.array([x]), np.array([y]), np.inf, snap=False)[0][0]
            self._start_link_by_gate[gate_id] = link_id
        return self._start_link_by_gate[gate_id]

    def resolve_start_links(self) -> pd.DataFrame:
        """``[gate_id, gate_link_id, start_link_id, start_rule, remapped]`` for every gate of ``gate_links``;
        ``remapped``: the gate link is not a car link of this network and the search starts on the car link nearest
        to the gate point instead, under ``BOTH_ENDS``."""
        rows = [(g, link, self.start_link_of(g), self.rule_of(g), self.start_link_of(g) != link)
                for g, link in self.gate_links.items()]
        return pd.DataFrame(rows, columns=["gate_id", "gate_link_id", "start_link_id", "start_rule", "remapped"])

    def _gate_times(self, gate_id, *, reverse: bool) -> np.ndarray:
        """One Dijkstra search from (forward) or to (reverse) the gate's start node(s); not kept, so at most one
        full-network array is held."""
        row = self.links.iloc[self._row_by_link[self.start_link_of(gate_id)]]
        sources = [row["to_pos"]] if self.rule_of(gate_id) == ENTRY_END else [row["from_pos"], row["to_pos"]]
        if not reverse:
            return times_from(self.graph, sources)
        if self._reverse_graph is None:
            self._reverse_graph = self.graph.transpose().tocsr()
        return times_from(self._reverse_graph, sources)

    def _nearest_links(self, x: np.ndarray, y: np.ndarray, max_distance_m: float, *,
                       snap: bool) -> tuple[np.ndarray, np.ndarray]:
        """Nearest link id per point (ties by link id) among the snap candidates (``snap``) or all car links;
        ``None`` where none lies within ``max_distance_m``."""
        tree, rows = (self._snap_tree, self._snap_rows) if snap else (self._all_tree, self._all_rows)
        points = shapely.points(x, y)
        out = np.full(len(points), None, dtype=object)
        out_distance_m = np.full(len(points), np.nan)
        if not len(rows):
            return out, out_distance_m
        query = dict(all_matches=True, return_distance=True)
        if np.isfinite(max_distance_m):
            query["max_distance"] = max_distance_m
        (point_idx, tree_idx), distance_m = tree.query_nearest(points, **query)
        if len(point_idx):
            hits = pd.DataFrame({"point": point_idx, "link_id": self.links["link_id"].to_numpy()[rows[tree_idx]],
                                 "distance_m": distance_m})
            hits = hits[hits["distance_m"] <= max_distance_m] if np.isfinite(max_distance_m) else hits
            best = hits.sort_values(["point", "distance_m", "link_id"], kind="mergesort").drop_duplicates("point")
            out[best["point"].to_numpy()] = best["link_id"].to_numpy()
            out_distance_m[best["point"].to_numpy()] = best["distance_m"].to_numpy()
        return out, out_distance_m

    def _link_ends(self, snap_link_ids, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Both end nodes of each point's snap link and the point's distance (m) to them, two ``k x 2`` arrays."""
        rows = self.links.iloc[[self._row_by_link[link] for link in snap_link_ids]]
        ends = np.column_stack([rows["from_pos"].to_numpy(), rows["to_pos"].to_numpy()])
        return ends, np.hypot(self.node_xy[ends, 0] - x[:, None], self.node_xy[ends, 1] - y[:, None])

    @staticmethod
    def _time_at_nearer_end(node_times: np.ndarray, distance: np.ndarray) -> np.ndarray:
        """Of the times at both end nodes the one at the node nearer to the point; on a tie the smaller time."""
        return np.where(distance[:, 0] < distance[:, 1], node_times[:, 0],
                        np.where(distance[:, 1] < distance[:, 0], node_times[:, 1], node_times.min(axis=1)))

    def _times_at_points(self, gate_ids, x, y, *, reverse: bool, max_distance_m: float) -> pd.DataFrame:
        gate_ids = np.asarray(gate_ids, dtype=object)
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        n = len(gate_ids)
        snap, gap_m = self._nearest_links(x, y, max_distance_m, snap=True)
        time_s = np.full(n, np.nan)
        reason = np.full(n, SNAP_TOO_FAR, dtype=object)
        snapped = np.flatnonzero(snap != None)  # noqa: E711 (element-wise on an object array)
        if len(snapped):
            ends, end_distance = self._link_ends(snap[snapped], x[snapped], y[snapped])
            for gate_id in pd.unique(gate_ids[snapped]):
                at_gate = gate_ids[snapped] == gate_id
                node_times = self._gate_times(gate_id, reverse=reverse)[ends[at_gate]]
                time_s[snapped[at_gate]] = self._time_at_nearer_end(node_times, end_distance[at_gate])
            reached = np.isfinite(time_s[snapped])
            reason[snapped] = np.where(reached, OK, UNREACHABLE)
            time_s[snapped[~reached]] = np.nan
        return pd.DataFrame({"time_s": time_s, "reason": reason, "snap_link_id": snap, "gap_m": gap_m})

    def evaluate(self, gate_ids: np.ndarray, work_x: np.ndarray, work_y: np.ndarray) -> pd.DataFrame:
        """Inside part, per agent: ``time_s`` (gate -> the workplace's snap link), ``reason``, ``snap_link_id`` (None
        when too far), ``gap_m`` (the distance from the workplace to that link, which the network time does not
        cover), ``start_link_id``, ``start_rule``. Index = agent position."""
        details = self._times_at_points(gate_ids, work_x, work_y, reverse=False,
                                        max_distance_m=self.max_snap_distance_m)
        details["start_link_id"] = [self.start_link_of(g) for g in gate_ids]
        details["start_rule"] = [self.rule_of(g) for g in gate_ids]
        return details

    def evaluate_outside(self, gate_ids: np.ndarray, home_x: np.ndarray, home_y: np.ndarray) -> pd.DataFrame:
        """Outside part, per agent: ``time_s`` (the network time from the home's snap link to the gate's start),
        ``reason``, ``snap_link_id`` and ``gap_m`` (the distance from the home to that link, which the network time
        does not cover). Homes snap within ``max_home_snap_distance_m``."""
        return self._times_at_points(gate_ids, home_x, home_y, reverse=True,
                                     max_distance_m=self.max_home_snap_distance_m)

    def evaluate_direct(self, home_x: np.ndarray, home_y: np.ndarray, work_x: np.ndarray,
                        work_y: np.ndarray) -> pd.DataFrame:
        """The way home -> workplace without a gate, per person: ``time_s`` (the network time from the home's snap link
        to the workplace's), ``reason``, ``home_gap_m`` and ``work_gap_m`` (the distances to these links, which the
        network time does not cover; NaN where that point is too far). Homes snap within ``max_home_snap_distance_m``,
        workplaces within ``max_snap_distance_m``; ``snap_too_far`` when either does not. Index = person position."""
        home_x, home_y, work_x, work_y = (np.asarray(v, dtype=float) for v in (home_x, home_y, work_x, work_y))
        home_snap, home_gap_m = self._nearest_links(home_x, home_y, self.max_home_snap_distance_m, snap=True)
        work_snap, work_gap_m = self._nearest_links(work_x, work_y, self.max_snap_distance_m, snap=True)
        n = len(home_x)
        time_s = np.full(n, np.nan)
        reason = np.full(n, SNAP_TOO_FAR, dtype=object)
        snapped = np.flatnonzero((home_snap != None) & (work_snap != None))  # noqa: E711 (element-wise on object arrays)
        if len(snapped):
            start, start_distance = self._link_ends(home_snap[snapped], home_x[snapped], home_y[snapped])
            ends, end_distance = self._link_ends(work_snap[snapped], work_x[snapped], work_y[snapped])
            # A home equally near to both ends of its link starts at both and keeps the smaller time.
            is_start = start_distance <= start_distance[:, ::-1]
            best_s = np.full(len(snapped), np.inf)
            for node in np.unique(start[is_start]):
                at_node = ((start == node) & is_start).any(axis=1)
                node_times = times_from(self.graph, [node])[ends[at_node]]
                best_s[at_node] = np.minimum(best_s[at_node],
                                             self._time_at_nearer_end(node_times, end_distance[at_node]))
            reached = np.isfinite(best_s)
            reason[snapped] = np.where(reached, OK, UNREACHABLE)
            time_s[snapped[reached]] = best_s[reached]
        return pd.DataFrame({"time_s": time_s, "reason": reason, "home_gap_m": home_gap_m, "work_gap_m": work_gap_m})

    def times_s(self, gate_ids: np.ndarray, work_x: np.ndarray, work_y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """``(time_s, reason)`` of the inside part per agent (module docstring); draws no random number."""
        details = self.evaluate(gate_ids, work_x, work_y)
        return details["time_s"].to_numpy(dtype=float), details["reason"].to_numpy(dtype=object)
