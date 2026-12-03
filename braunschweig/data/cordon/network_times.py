"""Free-flow car travel time from a cordon road gate to a workplace (ADR-0217).

The in-commuters of ``braunschweig.synthesis.incommuters`` enter the simulated region at a road gate and drive to a
workplace inside it. Their home departure is the work arrival minus the travel time; this module supplies the part
of that travel time inside the region as the shortest-path time on the car network at free speed (link length over
link free speed, no congestion), instead of the straight-line distance times a detour factor at a fixed speed.

The network is the enlarged, pre-cut network of ``matsim.scenario.supply.processed`` (EPSG:25832, metres): the
network the simulation finally drives on is cut with the finished population, which holds these very agents, so it
cannot be an input of their synthesis (ADR-0217; ``scripts/check_gate_times_against_final_network.py`` measures the
difference on the same pairs afterwards).

Rules (all distances in metres, all times in seconds):

* **Graph.** Directed; one edge per car link (``car`` in the link's ``modes``) with weight ``length / freespeed``; of
  two parallel links the faster one. A car link with a length or free speed of zero or less raises.
* **Start at the gate.** ``ENTRY_END``: the search starts at the end (to-) node of the gate's entry link, i.e. the
  vehicle has crossed into the region on that link. ``BOTH_ENDS``: the gate's link has no known driving direction;
  the search starts at both of its nodes and the smaller time counts (a flagged shortcut that ignores the driving
  direction on that one link).
* **End at the workplace.** The workplace snaps to the nearest car link (the straight segment between its two nodes;
  ties by ``link_id``) within ``max_snap_distance_m``; its time is the time to the end node of that link nearer to the
  workplace (ties: the smaller time).
* **Reason.** ``snap_too_far`` when no car link lies within ``max_snap_distance_m``, ``unreachable`` when the node
  cannot be reached from the gate, else ``ok``; the time is NaN unless ``ok``.

Pure: no random number is drawn. One Dijkstra search per gate that occurs, kept inside the lookup object.
"""
from __future__ import annotations

import gzip
import logging
import xml.etree.ElementTree as ET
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


def read_car_link_times(network_path: str) -> tuple[np.ndarray, pd.DataFrame]:
    """Stream-parse a MATSim network XML(.gz) into node coordinates and the free-flow time of every car link.

    Returns ``(node_xy, links)``: ``node_xy`` is an ``n x 2`` float array of the node coordinates in the order of the
    file (a node's row is its position); ``links`` holds ``LINK_COLUMNS`` for the links whose ``modes`` contain
    ``car``, with ``from_pos``/``to_pos`` the node positions and ``time_s = length_m / freespeed_m_s``. A car link
    with a length or a free speed of zero or less raises ``ValueError`` naming the link.
    """
    opener = gzip.open if str(network_path).endswith(".gz") else open
    positions: dict[str, int] = {}
    coordinates: list[tuple[float, float]] = []
    rows = []
    with opener(network_path, "rb") as handle:
        for _event, elem in ET.iterparse(handle, events=("end",)):
            if elem.tag == "node":
                positions[elem.get("id")] = len(coordinates)
                coordinates.append((float(elem.get("x")), float(elem.get("y"))))
                elem.clear()
            elif elem.tag == "link":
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
                    rows.append((link_id, positions[source], positions[target], length_m, freespeed_m_s))
                elem.clear()
    if not rows:
        raise ValueError("[network_times] no car link parsed from %s" % network_path)
    links = pd.DataFrame(rows, columns=LINK_COLUMNS[:-1])
    links["time_s"] = links["length_m"] / links["freespeed_m_s"]
    return np.asarray(coordinates, dtype=float).reshape(-1, 2), links


def build_time_graph(n_nodes: int, links: pd.DataFrame) -> scipy.sparse.csr_matrix:
    """Directed ``n_nodes x n_nodes`` graph weighted by ``time_s``; of two parallel links the faster one counts."""
    fastest = links.groupby(["from_pos", "to_pos"], sort=True)["time_s"].min()
    return scipy.sparse.csr_matrix(
        (fastest.to_numpy(dtype=float),
         (fastest.index.get_level_values(0).to_numpy(), fastest.index.get_level_values(1).to_numpy())),
        shape=(int(n_nodes), int(n_nodes)))


def times_from(graph, sources: Sequence[int]) -> np.ndarray:
    """Seconds to every node from the nearer of ``sources``; infinity where no path exists."""
    return dijkstra(graph, directed=True, indices=np.asarray(list(sources), dtype=int), min_only=True)


def gate_start_rules(gates, selection) -> tuple[dict, dict]:
    """Where the search of each gate starts, from the gate link selection of ADR-0167.

    ``gates`` is the ``gates`` frame of ``braunschweig.synthesis.cordon_gates`` (``gate_id``, ``link_id``: the
    representative crossing link); ``selection`` the output of
    ``braunschweig.data.cordon.gate_facility_links.select_gate_facility_links``. A gate the selection resolves
    (status ``linked``: an inward entry link with a feeding carriageway) starts at the end of its ``entry_link_id``
    (``ENTRY_END``); every other gate on both ends of its own link (``BOTH_ENDS``). Returns
    ``(gate_links, start_rule)`` keyed by gate id, link ids as strings.
    """
    own_link = dict(zip(gates["gate_id"], gates["link_id"].astype(str)))
    gate_links, start_rule = {}, {}
    resolved = {row.gate_id: str(row.entry_link_id) for row in selection.itertuples(index=False)
                if row.status == "linked" and pd.notna(row.entry_link_id)}
    for gate_id, link_id in own_link.items():
        if gate_id in resolved:
            gate_links[gate_id], start_rule[gate_id] = resolved[gate_id], ENTRY_END
        else:
            gate_links[gate_id], start_rule[gate_id] = link_id, BOTH_ENDS
    return gate_links, start_rule


class GateTimeLookup:
    """Free-flow car time from a gate to a workplace on one network (module docstring for the rules).

    ``gate_links`` maps a gate id to its start link id, ``start_rule`` a gate id to ``ENTRY_END`` or ``BOTH_ENDS``
    (``None``: ``BOTH_ENDS`` for every gate). ``gate_points`` (optional, gate id -> ``(x, y)``) lets a gate whose
    link is missing from this network start on the car link nearest to its point under the same rule (used by the
    check against the simulation's network); without it a missing gate link raises.
    """

    def __init__(self, node_xy: np.ndarray, links: pd.DataFrame, gate_links: Mapping[object, str], *,
                 max_snap_distance_m: float, start_rule: Mapping[object, str] | None = None,
                 gate_points: Mapping[object, tuple[float, float]] | None = None):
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
        self._row_by_link = dict(zip(self.links["link_id"], range(len(self.links))))
        self._segments = shapely.linestrings(np.stack([
            self.node_xy[self.links["from_pos"].to_numpy()], self.node_xy[self.links["to_pos"].to_numpy()]], axis=1))
        self._tree = shapely.STRtree(self._segments)
        self._times_by_gate: dict[object, np.ndarray] = {}
        self._start_link_by_gate: dict[object, str] = {}

    def rule_of(self, gate_id) -> str:
        return self.start_rule.get(gate_id, BOTH_ENDS)

    def start_link_of(self, gate_id) -> str:
        """The link the search of ``gate_id`` starts on (its gate link, or the nearest car link when remapped)."""
        if gate_id not in self._start_link_by_gate:
            link_id = self.gate_links.get(gate_id)
            if link_id is None:
                raise KeyError("[network_times] gate %r has no gate link" % (gate_id,))
            if link_id not in self._row_by_link:
                if gate_id not in self.gate_points:
                    raise KeyError("[network_times] gate link %s of gate %r is not a car link of this network"
                                   % (link_id, gate_id))
                x, y = self.gate_points[gate_id]
                link_id = self._nearest_links(np.array([x]), np.array([y]), np.inf)[0]
            self._start_link_by_gate[gate_id] = link_id
        return self._start_link_by_gate[gate_id]

    def _gate_times(self, gate_id) -> np.ndarray:
        if gate_id not in self._times_by_gate:
            row = self.links.iloc[self._row_by_link[self.start_link_of(gate_id)]]
            sources = [row["to_pos"]] if self.rule_of(gate_id) == ENTRY_END else [row["from_pos"], row["to_pos"]]
            self._times_by_gate[gate_id] = times_from(self.graph, sources)
        return self._times_by_gate[gate_id]

    def _nearest_links(self, x: np.ndarray, y: np.ndarray, max_distance_m: float) -> np.ndarray:
        """Nearest car link id per point (ties by link id); ``None`` where none lies within ``max_distance_m``."""
        points = shapely.points(x, y)
        query = dict(all_matches=True, return_distance=True)
        if np.isfinite(max_distance_m):
            query["max_distance"] = max_distance_m
        (point_idx, link_idx), distance_m = self._tree.query_nearest(points, **query)
        out = np.full(len(points), None, dtype=object)
        if len(point_idx):
            hits = pd.DataFrame({"point": point_idx, "link_id": self.links["link_id"].to_numpy()[link_idx],
                                 "distance_m": distance_m})
            hits = hits[hits["distance_m"] <= max_distance_m] if np.isfinite(max_distance_m) else hits
            best = hits.sort_values(["point", "distance_m", "link_id"], kind="mergesort").drop_duplicates("point")
            out[best["point"].to_numpy()] = best["link_id"].to_numpy()
        return out

    def evaluate(self, gate_ids: np.ndarray, work_x: np.ndarray, work_y: np.ndarray) -> pd.DataFrame:
        """Per agent: ``time_s``, ``reason``, ``snap_link_id`` (None when too far), ``start_link_id``,
        ``start_rule``. Index = agent position."""
        gate_ids = np.asarray(gate_ids, dtype=object)
        work_x, work_y = np.asarray(work_x, dtype=float), np.asarray(work_y, dtype=float)
        n = len(gate_ids)
        snap = self._nearest_links(work_x, work_y, self.max_snap_distance_m)
        time_s = np.full(n, np.nan)
        reason = np.full(n, SNAP_TOO_FAR, dtype=object)
        snapped = np.flatnonzero(snap != None)  # noqa: E711 (element-wise on an object array)
        if len(snapped):
            rows = self.links.iloc[[self._row_by_link[link] for link in snap[snapped]]]
            ends = np.column_stack([rows["from_pos"].to_numpy(), rows["to_pos"].to_numpy()])
            end_distance = np.hypot(self.node_xy[ends, 0] - work_x[snapped, None],
                                    self.node_xy[ends, 1] - work_y[snapped, None])
            for gate_id in pd.unique(gate_ids[snapped]):
                at_gate = gate_ids[snapped] == gate_id
                node_times = self._gate_times(gate_id)[ends[at_gate]]
                distance = end_distance[at_gate]
                nearer = np.where(distance[:, 0] < distance[:, 1], node_times[:, 0],
                                  np.where(distance[:, 1] < distance[:, 0], node_times[:, 1], node_times.min(axis=1)))
                time_s[snapped[at_gate]] = nearer
            reached = np.isfinite(time_s[snapped])
            reason[snapped] = np.where(reached, OK, UNREACHABLE)
            time_s[snapped[~reached]] = np.nan
        return pd.DataFrame({
            "time_s": time_s, "reason": reason, "snap_link_id": snap,
            "start_link_id": [self.start_link_of(g) for g in gate_ids],
            "start_rule": [self.rule_of(g) for g in gate_ids]})

    def times_s(self, gate_ids: np.ndarray, work_x: np.ndarray, work_y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """``(time_s, reason)`` per agent (module docstring); draws no random number."""
        details = self.evaluate(gate_ids, work_x, work_y)
        return details["time_s"].to_numpy(dtype=float), details["reason"].to_numpy(dtype=object)
