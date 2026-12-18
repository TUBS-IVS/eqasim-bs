"""Walking distance to public transport stops on an OSM walk network (US07 qualifier ``network``).

The counterpart of UN SDG 11.2.1 measures the walk to a stop along the street network; the
archived MATSim network is a simplified car network without footpaths (catalogue US06), so the
walk network comes from the pipeline's OSM extract. Reading the extract (pyrosm) is kept apart
from the distance computation (scipy), which works on any :class:`WalkGraph` and is tested on
hand-made graphs.

Method:

* **Walk network.** pyrosm ``OSM.get_network(network_type="walking")`` of the extract, clipped to
  the bounding box of the resident homes widened by the largest access distance (the box is turned
  into WGS84 for pyrosm). Each edge joins two OSM nodes; its length is the length of its geometry in
  the model CRS (EPSG:25832, UTM zone 32N; its scale error stays below 0.05 % in the study area).
  Edges are undirected (walking ignores one-way rules); of parallel edges the shortest is kept.
* **Snapping.** Homes and stops are joined to the nearest walk-network NODE by a straight line in
  the model CRS. That snap leg counts as walked distance at both ends.
* **Distance.** One Dijkstra run per stop class (``scipy.sparse.csgraph``) from a virtual source
  joined to the node of every eligible stop of the class by an edge of the stop's snap length, cut
  at the class's access distance.
* **Access.** A home has access when home snap + network distance <= access distance for the
  non-rail class (bus, tram and other modes; 500 m) or the rail class (1 km), with the same
  eligible stops (minimum departures per day) as the straight-line value.

Two properties make the clip and the comparison exact. A walk of length D from a home stays within
D of it in a straight line, so the widened box holds every path that can count. A network distance
is never shorter than the straight line between its ends (a segment is never shorter than its
chord), so network access implies straight-line access: :func:`network_access` raises otherwise.

Fallback transparency: no resident is dropped. A home farther than ``max_snap_meters`` from every
walk-network node is counted and reported (its snap leg is still walked, so it rarely reaches a
stop); above ``max_far_snap_share`` of the homes the input is wrong (extract, region or CRS) and
the stage raises. A home whose node no stop reaches within the access distance has no access and is
counted, as is a home on a network component other than the largest.
"""
from __future__ import annotations

import logging
import struct
import time
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sparse
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

logger = logging.getLogger(__name__)
_LOG_TAG = "[indicators.walk_network]"

#: pyrosm network type of the walk network.
NETWORK_TYPE = "walking"
#: Stop classes: (label, rail flag of ``structure.stop_service``).
STOP_CLASSES = (("bus_tram_other", False), ("rail", True))


@dataclass(frozen=True)
class WalkGraph:
    """Undirected walk network: node positions and one row per edge (shortest of parallel edges)."""
    node_xy: np.ndarray
    edge_from: np.ndarray
    edge_to: np.ndarray
    edge_length_meters: np.ndarray

    @property
    def n_nodes(self) -> int:
        return int(len(self.node_xy))

    def matrix(self, extra_from=(), extra_to=(), extra_length=(), n_extra_nodes: int = 0) -> sparse.csr_matrix:
        """Sparse adjacency (lengths in metres), optionally with extra nodes and edges.

        Zero-length edges stay explicit entries of the matrix, which ``scipy.sparse.csgraph``
        reads as edges of length 0 (tested).
        """
        size = self.n_nodes + n_extra_nodes
        rows = np.concatenate([self.edge_from, np.asarray(extra_from, dtype=np.int64)])
        cols = np.concatenate([self.edge_to, np.asarray(extra_to, dtype=np.int64)])
        data = np.concatenate([self.edge_length_meters, np.asarray(extra_length, dtype=float)])
        return sparse.coo_matrix((data, (rows, cols)), shape=(size, size)).tocsr()


def build_walk_graph(node_xy, edge_from, edge_to, edge_length_meters) -> WalkGraph:
    """A :class:`WalkGraph` from node positions and edges given as node indices.

    Self-loops are dropped (they never shorten a path); of edges joining the same two nodes the
    shortest is kept, so no length is summed by the sparse matrix.
    """
    node_xy = np.asarray(node_xy, dtype=float)
    if node_xy.ndim != 2 or node_xy.shape[1] != 2 or len(node_xy) == 0:
        raise ValueError(f"walk network: node_xy must be a non-empty (n, 2) array, got shape {node_xy.shape}")
    if not np.isfinite(node_xy).all():
        raise ValueError("walk network: node positions must be finite")
    frame = pd.DataFrame({"a": np.asarray(edge_from, dtype=np.int64), "b": np.asarray(edge_to, dtype=np.int64),
                          "length": np.asarray(edge_length_meters, dtype=float)})
    if frame.empty:
        raise ValueError("walk network: no edge")
    if ((frame[["a", "b"]] < 0) | (frame[["a", "b"]] >= len(node_xy))).any(axis=None):
        raise ValueError("walk network: an edge names a node index outside node_xy")
    if not np.isfinite(frame["length"]).all() or (frame["length"] < 0).any():
        raise ValueError("walk network: edge lengths must be finite and non-negative")
    frame = frame[frame["a"] != frame["b"]]
    low, high = np.minimum(frame["a"], frame["b"]), np.maximum(frame["a"], frame["b"])
    edges = pd.DataFrame({"a": low, "b": high, "length": frame["length"]}).groupby(["a", "b"], sort=True)["length"].min()
    return WalkGraph(node_xy=node_xy, edge_from=edges.index.get_level_values("a").to_numpy(np.int64),
                     edge_to=edges.index.get_level_values("b").to_numpy(np.int64),
                     edge_length_meters=edges.to_numpy(float))


def distribution(values) -> dict:
    """Count, mean and quantiles (metres) of snap distances, for the report."""
    values = np.asarray(values, dtype=float)
    if len(values) == 0:
        return {"count": 0}
    quantiles = np.quantile(values, [0.5, 0.95, 0.99])
    return {"count": int(len(values)), "mean": float(values.mean()), "p50": float(quantiles[0]),
            "p95": float(quantiles[1]), "p99": float(quantiles[2]), "max": float(values.max())}


def distances_from_stops(graph: WalkGraph, stop_nodes, stop_snap_meters, limit_meters: float) -> np.ndarray:
    """Walk distance from the nearest stop (snap leg included) to every node; ``inf`` beyond ``limit_meters``."""
    stop_nodes = np.asarray(stop_nodes, dtype=np.int64)
    if len(stop_nodes) == 0:
        return np.full(graph.n_nodes, np.inf)
    # One edge per node from the virtual source: the shortest snap leg of the stops on that node.
    legs = pd.Series(np.asarray(stop_snap_meters, dtype=float)).groupby(stop_nodes).min()
    source = graph.n_nodes
    matrix = graph.matrix(extra_from=np.full(len(legs), source), extra_to=legs.index.to_numpy(np.int64),
                          extra_length=legs.to_numpy(float), n_extra_nodes=1)
    distances = dijkstra(matrix, directed=False, indices=source, limit=float(limit_meters))
    return distances[:source]


def network_access(graph: WalkGraph, home_x, home_y, stops: pd.DataFrame, *, bus_distance_meters: float,
                   rail_distance_meters: float, min_departures_per_day: int, max_snap_meters: float,
                   straight_line_access=None) -> tuple:
    """1 where a stop lies within the access distance on the walk network, else 0; and the counts.

    ``stops`` has the columns of ``structure.stop_service`` (``x``, ``y``, ``departures_per_day``,
    ``rail``). A stop farther than its access distance in a straight line from every home cannot
    count (a walk is never shorter than the straight line): it is counted as out of reach and left
    out of the search and of the stop snap statistics, which would otherwise mix in the schedule's
    stops far outside the clipped walk network. ``straight_line_access`` (optional, same order as the homes) is checked: a home with
    network access but no straight-line access means a broken graph or CRS and raises.
    """
    started = time.monotonic()
    points = np.column_stack([np.asarray(home_x, dtype=float), np.asarray(home_y, dtype=float)])
    tree = cKDTree(graph.node_xy)
    home_snap, home_node = tree.query(points, k=1)
    home_tree = cKDTree(points)
    access = np.zeros(len(points), dtype=int)
    eligible = stops[stops["departures_per_day"] >= min_departures_per_day]
    _, labels = connected_components(graph.matrix(), directed=False)
    largest = np.bincount(labels).argmax()
    far = home_snap > max_snap_meters
    stats = {
        "walk_nodes": graph.n_nodes, "walk_edges": int(len(graph.edge_from)),
        "walk_components": int(labels.max() + 1),
        "walk_largest_component_node_share": float((labels == largest).mean()),
        "residents": int(len(points)),
        "resident_snap_meters": distribution(home_snap),
        "residents_snapped_farther_than_max": int(far.sum()),
        "residents_snapped_farther_than_max_share": float(far.mean()) if len(points) else 0.0,
        "residents_off_largest_component": int((labels[home_node] != largest).sum()),
        "max_snap_meters": float(max_snap_meters),
        "stop_classes": {},
    }
    for label, is_rail in STOP_CLASSES:
        distance = bus_distance_meters if not is_rail else rail_distance_meters
        subset = eligible[eligible["rail"].astype(bool) == is_rail]
        block = {"access_distance_meters": float(distance), "stops": int(len(subset))}
        if not subset.empty:
            nearest_home, _ = home_tree.query(subset[["x", "y"]].to_numpy(dtype=float), k=1)
            block["stops_out_of_reach_of_every_home"] = int((nearest_home > distance).sum())
            subset = subset[nearest_home <= distance]
        if subset.empty:
            block["residents_within"] = 0
            stats["stop_classes"][label] = block
            continue
        stop_snap, stop_node = tree.query(subset[["x", "y"]].to_numpy(dtype=float), k=1)
        network = distances_from_stops(graph, stop_node, stop_snap, distance)
        within = home_snap + network[home_node] <= distance
        access |= within.astype(int)
        far_stops = int((stop_snap > max_snap_meters).sum())
        if far_stops:
            # Kept (the snap leg is walked), but said, like the far-snapped homes.
            logger.warning("%s %d %s stops lie farther than %.0f m from every walk-network node; their snap leg is "
                           "walked", _LOG_TAG, far_stops, label, max_snap_meters)
        block.update({"stop_snap_meters": distribution(stop_snap),
                      "stops_snapped_farther_than_max": far_stops,
                      "residents_within": int(within.sum())})
        stats["stop_classes"][label] = block
    stats["residents_with_access"] = int(access.sum())
    stats["residents_without_access"] = int(len(access) - access.sum())
    if straight_line_access is not None:
        straight = np.asarray(straight_line_access, dtype=int)
        inconsistent = int(((access == 1) & (straight == 0)).sum())
        stats["residents_with_straight_line_but_not_network_access"] = int(((straight == 1) & (access == 0)).sum())
        if inconsistent:
            raise ValueError(f"walk network: {inconsistent} homes reach a stop on the network but not in a straight "
                             "line; a network distance cannot be shorter than the straight line (graph or CRS broken)")
    stats["seconds"] = round(time.monotonic() - started, 1)
    logger.info("%s residents: snap to the walk network p50 %.1f m, p95 %.1f m, max %.1f m; %d/%d (%.2f%%) farther "
                "than %.0f m; %d on a component other than the largest; access %d/%d (%.2f%%)", _LOG_TAG,
                stats["resident_snap_meters"].get("p50", np.nan), stats["resident_snap_meters"].get("p95", np.nan),
                stats["resident_snap_meters"].get("max", np.nan), stats["residents_snapped_farther_than_max"],
                len(points), 100.0 * stats["residents_snapped_farther_than_max_share"], max_snap_meters,
                stats["residents_off_largest_component"], stats["residents_with_access"], len(points),
                100.0 * stats["residents_with_access"] / len(points) if len(points) else 0.0)
    return access, stats


def check_far_snap_share(stats: dict, limit: float, osm_path) -> None:
    """Raise when more homes than ``limit`` lie farther than the snap bound from every walk node."""
    share = stats["residents_snapped_farther_than_max_share"]
    if share > limit:
        raise ValueError(
            f"walk network: {100.0 * share:.2f}% of the resident homes lie farther than {stats['max_snap_meters']:.0f} m "
            f"from every walk-network node of {osm_path} (bound indicators_pt_walk_network_max_far_snap_share={limit}); "
            "check that the extract covers the study area and the CRS")
    if share > 0:
        logger.warning("%s %d resident homes (%.2f%%) lie farther than %.0f m from every walk-network node; their "
                       "straight snap leg is walked", _LOG_TAG, stats["residents_snapped_farther_than_max"],
                       100.0 * share, stats["max_snap_meters"])


def bounding_box(x, y, margin_meters: float) -> tuple:
    """(minx, miny, maxx, maxy) of the points widened by ``margin_meters`` (model CRS)."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    return (float(x.min()) - margin_meters, float(y.min()) - margin_meters,
            float(x.max()) + margin_meters, float(y.max()) + margin_meters)


def read_osm_walk_graph(pbf_path, box_model_crs: tuple, model_crs: str) -> tuple:
    """The walk network of an OSM extract inside a box of the model CRS (pyrosm), and its counts."""
    import pyproj
    from pyrosm import OSM

    started = time.monotonic()
    minx, miny, maxx, maxy = box_model_crs
    transformer = pyproj.Transformer.from_crs(model_crs, "EPSG:4326", always_xy=True)
    lon, lat = transformer.transform([minx, minx, maxx, maxx], [miny, maxy, miny, maxy])
    box_wgs84 = [float(min(lon)), float(min(lat)), float(max(lon)), float(max(lat))]
    nodes, edges = OSM(str(pbf_path), bounding_box=box_wgs84).get_network(network_type=NETWORK_TYPE, nodes=True)
    if nodes is None or edges is None or len(nodes) == 0 or len(edges) == 0:
        raise ValueError(f"walk network: {pbf_path} holds no walkable way inside {box_wgs84} (WGS84)")
    nodes, edges = nodes.to_crs(model_crs), edges.to_crs(model_crs)
    index = pd.Index(nodes["id"].to_numpy())
    if not index.is_unique:
        raise ValueError(f"walk network: {pbf_path} gave duplicate node ids")
    edge_from, edge_to = index.get_indexer(edges["u"].to_numpy()), index.get_indexer(edges["v"].to_numpy())
    length = edges.geometry.length.to_numpy(dtype=float)
    usable = (edge_from >= 0) & (edge_to >= 0) & np.isfinite(length)
    counts = {"osm_nodes": int(len(nodes)), "osm_edges": int(len(edges)),
              "osm_edges_without_node_or_length": int((~usable).sum()),
              "box_model_crs": [float(value) for value in box_model_crs], "box_wgs84": box_wgs84}
    logger.info("%s %s: %d nodes, %d edges inside the box; primary %d/%d edges usable, %d without an end node or "
                "length", _LOG_TAG, pbf_path, len(nodes), len(edges), int(usable.sum()), len(edges),
                counts["osm_edges_without_node_or_length"])
    if counts["osm_edges_without_node_or_length"] > 0.01 * len(edges):
        raise ValueError(f"walk network: {counts['osm_edges_without_node_or_length']} of {len(edges)} edges of "
                         f"{pbf_path} have no end node or length; the pyrosm network is not usable")
    xy = np.column_stack([nodes.geometry.x.to_numpy(dtype=float), nodes.geometry.y.to_numpy(dtype=float)])
    graph = build_walk_graph(xy, edge_from[usable], edge_to[usable], length[usable])
    counts["seconds"] = round(time.monotonic() - started, 1)
    return graph, counts


def _varint(buffer: bytes, position: int) -> tuple:
    shift = value = 0
    while True:
        if position >= len(buffer):
            raise ValueError("truncated varint")
        byte = buffer[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7


def _protobuf_fields(buffer: bytes):
    position = 0
    while position < len(buffer):
        key, position = _varint(buffer, position)
        number, wire_type = key >> 3, key & 7
        if wire_type == 0:
            value, position = _varint(buffer, position)
        elif wire_type == 2:
            size, position = _varint(buffer, position)
            value, position = buffer[position:position + size], position + size
        elif wire_type in (1, 5):
            size = 8 if wire_type == 1 else 4
            value, position = buffer[position:position + size], position + size
        else:
            raise ValueError(f"unsupported protobuf wire type {wire_type}")
        yield number, value


def pbf_replication_timestamp(pbf_path) -> str | None:
    """The data date of an OSM PBF: ``osmosis_replication_timestamp`` of its header block (UTC, ISO 8601).

    ``None`` when the header carries no such field (not every tool writes it). Only the first blob
    of the file is read (OSM PBF format: 4-byte length, BlobHeader, Blob of type OSMHeader).
    """
    with open(pbf_path, "rb") as handle:
        header_size = struct.unpack(">I", handle.read(4))[0]
        header = dict(_protobuf_fields(handle.read(header_size)))
        if header.get(1) != b"OSMHeader" or 3 not in header:
            raise ValueError(f"{pbf_path} does not start with an OSMHeader blob")
        blob = dict(_protobuf_fields(handle.read(header[3])))
    if 1 in blob:
        block = blob[1]
    elif 3 in blob:
        block = zlib.decompress(blob[3])
    else:
        raise ValueError(f"{pbf_path}: the OSMHeader blob is neither raw nor zlib-compressed")
    for number, value in _protobuf_fields(block):
        if number == 32:
            return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def source_record(pbf_path) -> dict:
    """Identity of the extract for the report: path, size, sha256 and the header's data date."""
    from braunschweig import synpp_tokens

    path = Path(pbf_path)
    return {"path": str(path), "size_bytes": path.stat().st_size, "sha256": synpp_tokens.file_sha256(path),
            "osmosis_replication_timestamp": pbf_replication_timestamp(path), "network_type": NETWORK_TYPE}
