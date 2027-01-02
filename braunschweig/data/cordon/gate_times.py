"""Free-flow car times between the road gates and places far outside the region, on a nationwide network (#829, ADR-0322).

A person who lives or spends the day beyond the 45 km ring enters and leaves the simulation at a road gate. The network of
the simulation ends at the ring, so the gate has to be chosen without it. The straight line sends such persons over
small roads and the wrong motorway: the way from the Ruhr area to Braunschweig led over the A7 and the A39 instead of
the A2. Here the gate is the one with the shortest car time over the whole way, there and back.

Rules (EPSG:25832, metres, seconds):

* **Network.** A MATSim network of the main roads of the country (motorway, trunk, primary and their ramps). Time of a
  link is length over free speed, with the free speed capped. No congestion.
* **Gate.** A gate lies on every link of its road class (ramps included) whose distance is at most
  ``GATE_LINK_SPREAD_M`` above that of the nearest one, so both carriageways of a motorway count. Two extra nodes per
  gate split these links where the gate projects onto them: one to arrive at, one to leave from. Both gates of a
  motorway (one per direction) thereby get the same times and no detour for a U-turn.
* **Places.** A place outside or inside the region is the nearest node of a two-way trunk or primary road, from which
  both directions can be driven. The way to that node is the same for every gate and does not matter for the choice.
  Kept nodes: all inside the region and the nearest one of each external place given to :func:`build_gate_times`.
* **Choice.** The gate with the smallest time there and back. Gates within ``TIE_S`` of it count as equal: a way that crosses
  the border more than once takes the last crossing before the place inside, and of the carriageways of one road the one
  with the larger capacity.

ASSUMPTION: everyone drives the fastest way at free flow. No observed entry points of commuters exist to test it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import geopandas as gpd
import numpy as np
import pandas as pd
import scipy.sparse
import shapely
from scipy.spatial import cKDTree

from braunschweig.data.cordon.network_times import OK, SNAP_TOO_FAR, UNREACHABLE, build_time_graph, times_from

logger = logging.getLogger(__name__)
_LOG_TAG = "[gate_times]"

#: Link attribute with the road class in the german-wide-freight network.
NATIONAL_HIGHWAY_ATTRIBUTE = "type"
#: Choice of the gate of persons from beyond the ring, one key for in-commuters and trips beyond the ring.
KEY_GATE_CHOICE = "cordon_gate_choice"
TRAVEL_TIME, STRAIGHT_LINE = "travel_time", "straight_line"
#: Reason of a person whose outside place has no coordinates, beside those of ``network_times``.
PLACE_UNKNOWN = "place_unknown"
DEFAULT_GATE_CHOICE = TRAVEL_TIME
#: Largest share of persons without a time before the stage stops. ASSUMPTION: chosen, not sourced.
KEY_MAX_FALLBACK_SHARE = "cordon_gate_time_max_fallback_share"
DEFAULT_MAX_FALLBACK_SHARE = 0.05
#: The limit does not apply to fewer persons than this (a small sample would stop on single cases).
FALLBACK_LIMIT_MIN_PERSONS = 100
#: Largest distance of a place to its node (m). ASSUMPTION: chosen. The main-road network is coarse: 99 % of the German
#: Gemeinden lie within 14 km of such a node, most of the others are islands.
KEY_MAX_SNAP_DISTANCE = "cordon_gate_time_max_snap_distance_m"
DEFAULT_MAX_SNAP_DISTANCE_M = 20_000.0
#: Largest distance of a gate to a link of its road class (m). ASSUMPTION: chosen. The gates of the region lie within 223 m.
KEY_MAX_GATE_DISTANCE = "cordon_gate_time_max_gate_distance_m"
DEFAULT_MAX_GATE_DISTANCE_M = 500.0
#: Distance between the carriageways of one road that still belong to one gate (m). ASSUMPTION: chosen, not varied in a run.
#: It must cover the width of a motorway and stay below the distance to the next road of the same class. In the report.
GATE_LINK_SPREAD_M = 50.0
#: Times this close count as equal (s). ASSUMPTION: chosen, not varied in a run. It is meant to be above the difference
#: between two carriageways of one road, which was not measured. In the report.
TIE_S = 5.0
_TWO_WAY_CLASSES = ("trunk", "primary")


def validate_gate_choice(value) -> str:
    if value not in (TRAVEL_TIME, STRAIGHT_LINE):
        raise ValueError(f"{KEY_GATE_CHOICE} must be {TRAVEL_TIME} or {STRAIGHT_LINE}, got {value!r}")
    return value


def validate_distance_m(key, value) -> float:
    if isinstance(value, bool) or not 0.0 < float(value) < np.inf:
        raise ValueError(f"{key} must be a distance in metres above 0, got {value!r}")
    return float(value)


def validate_max_fallback_share(value) -> float:
    if isinstance(value, bool) or not 0.0 <= float(value) <= 1.0:
        raise ValueError(f"{KEY_MAX_FALLBACK_SHARE} must be in [0, 1], got {value!r}")
    return float(value)


@dataclass(frozen=True)
class GateTimes:
    """Times between the gates (rows) and the kept nodes (columns). ``to_gate_s``: node to gate; ``from_gate_s``: back."""

    gate_ids: list
    capacity: np.ndarray
    node_xy: np.ndarray
    to_gate_s: np.ndarray
    from_gate_s: np.ndarray
    max_snap_distance_m: float
    report: dict = field(default_factory=dict)

    def _snap(self, xy):
        distance, node = cKDTree(self.node_xy).query(np.asarray(xy, dtype=float))
        return node, distance <= self.max_snap_distance_m

    def way_times(self, outside_xy, inside_xy) -> np.ndarray:
        """Seconds from the outside place over each gate to the inside place and back, persons x gates."""
        outside, inside = self._snap(outside_xy)[0], self._snap(inside_xy)[0]
        return (self.to_gate_s[:, outside] + self.from_gate_s[:, inside]
                + self.to_gate_s[:, inside] + self.from_gate_s[:, outside]).T

    def _inside_times(self, inside_xy) -> np.ndarray:
        """Seconds between each gate and the inside place, there and back, persons x gates."""
        inside = self._snap(inside_xy)[0]
        return (self.from_gate_s[:, inside] + self.to_gate_s[:, inside]).T

    def fastest_gates(self, outside_xy, inside_xy) -> pd.DataFrame:
        """``[gate_id, time_s, reason]`` per person; ``gate_id`` is None and ``time_s`` NaN unless ``reason`` is ok.

        A way that touches the region, leaves it and enters again has the same time over each of its gates. The last one
        before the inside place wins: from there on the way lies in the simulated network. Among the carriageways of one
        road the larger capacity decides.
        """
        outside_xy, inside_xy = np.asarray(outside_xy, dtype=float), np.asarray(inside_xy, dtype=float)
        if outside_xy.shape != inside_xy.shape or not np.isfinite(inside_xy).all():
            raise ValueError(f"{_LOG_TAG} one row per person each, and the inside places need finite coordinates")
        known = np.isfinite(outside_xy).all(axis=1)          # a person whose outside place nobody knows has no time
        outside_xy = np.where(known[:, None], outside_xy, 0.0)
        n = len(outside_xy)
        out = pd.DataFrame({"gate_id": np.full(n, None, dtype=object), "time_s": np.full(n, np.nan),
                            "reason": np.full(n, OK, dtype=object)})
        if n == 0:
            return out
        near = self._snap(outside_xy)[1] & self._snap(inside_xy)[1]
        times = self.way_times(outside_xy, inside_xy)
        best = times.min(axis=1)
        out.loc[~np.isfinite(best), "reason"] = UNREACHABLE
        out.loc[~near, "reason"] = SNAP_TOO_FAR
        out.loc[~known, "reason"] = PLACE_UNKNOWN
        ok = (out["reason"] == OK).to_numpy()
        part_inside = self._inside_times(inside_xy)[ok]
        fastest = times[ok] <= best[ok, None] + TIE_S
        last = np.where(fastest, part_inside, np.inf)
        candidates = last <= last.min(axis=1, keepdims=True) + TIE_S
        # Gates in the order of preference among equals; argmax finds the first candidate.
        order = sorted(range(len(self.gate_ids)), key=lambda g: (-self.capacity[g], str(self.gate_ids[g])))
        first = np.argmax(candidates[:, order], axis=1)
        out.loc[ok, "gate_id"] = np.array(self.gate_ids, dtype=object)[np.array(order)[first]]
        out.loc[ok, "time_s"] = best[ok]
        return out


def _two_way_nodes(links) -> np.ndarray:
    """Nodes of a trunk or primary link that also exists in the opposite direction."""
    main = links[links["highway"].isin(_TWO_WAY_CLASSES)]
    pairs = pd.MultiIndex.from_arrays([main["from_pos"], main["to_pos"]])
    two_way = pairs.isin(pd.MultiIndex.from_arrays([main["to_pos"], main["from_pos"]]))
    return np.unique(main.loc[two_way, ["from_pos", "to_pos"]].to_numpy())


def _gate_links(gates, node_xy, links, max_gate_distance_m):
    """``[gate, link, share]``: the links each gate lies on, ``share`` the part of the link up to the gate."""
    segments = shapely.linestrings(np.stack([node_xy[links["from_pos"]], node_xy[links["to_pos"]]], axis=1))
    tree = shapely.STRtree(segments)
    highway = links["highway"].to_numpy()
    rows, distances, missing = [], {}, []
    for g, gate in enumerate(gates.itertuples(index=False)):
        near = tree.query(gate.geometry, predicate="dwithin", distance=max_gate_distance_m + GATE_LINK_SPREAD_M)
        if isinstance(getattr(gate, "road_class", None), str):
            near = near[np.isin(highway[near], (gate.road_class, f"{gate.road_class}_link"))]
        distance = shapely.distance(segments[near], gate.geometry)
        if not len(near) or distance.min() > max_gate_distance_m:
            missing.append(str(gate.gate_id))
            continue
        distances[str(gate.gate_id)] = round(float(distance.min()), 1)
        for link in near[distance <= distance.min() + GATE_LINK_SPREAD_M]:
            share = float(shapely.line_locate_point(segments[link], gate.geometry, normalized=True))
            rows.append((g, int(link), share))
    if missing:
        raise ValueError(f"{_LOG_TAG} {len(missing)} of {len(gates)} gates have no road of their class within "
                         f"{max_gate_distance_m:.0f} m in the nationwide network: {', '.join(missing)}")
    return pd.DataFrame(rows, columns=["gate", "link", "share"]), distances


def build_gate_times(node_xy, links, gates, outside_xy, region, *, max_speed_kmh=None,
                     max_snap_distance_m=DEFAULT_MAX_SNAP_DISTANCE_M,
                     max_gate_distance_m=DEFAULT_MAX_GATE_DISTANCE_M) -> GateTimes:
    """Search the times of every gate to and from the kept nodes (module docstring).

    ``node_xy`` and ``links`` come from ``network_times.read_car_link_times`` with the road class in ``highway``;
    ``gates`` is the gate frame of ``braunschweig.synthesis.cordon_gates``; ``outside_xy`` the external places (n x 2);
    ``region`` the cordon polygon. Two searches per gate; only the kept nodes stay in memory.
    """
    if len(gates) == 0:
        raise ValueError(f"{_LOG_TAG} no road gate: the gate stage returned none")
    links = links.reset_index(drop=True)
    speed = links["freespeed_m_s"].to_numpy(dtype=float)
    limit = np.inf if max_speed_kmh is None else float(max_speed_kmh) / 3.6
    links = links.assign(time_s=links["length_m"].to_numpy(dtype=float) / np.minimum(speed, limit))
    places = _two_way_nodes(links)
    if not len(places):
        raise ValueError(f"{_LOG_TAG} the nationwide network has no two-way trunk or primary road (wrong attribute?)")
    inside = places[shapely.contains_xy(region, node_xy[places, 0], node_xy[places, 1])]
    nearest = places[np.unique(cKDTree(node_xy[places]).query(np.asarray(outside_xy, dtype=float))[1])]
    kept = np.union1d(inside, nearest)

    on, distances = _gate_links(gates, node_xy, links, max_gate_distance_m)
    n, k = len(node_xy), len(gates)
    time_s = links["time_s"].to_numpy()[on["link"]]
    source = np.r_[links["from_pos"].to_numpy()[on["link"]], n + k + on["gate"].to_numpy()]
    target = np.r_[n + on["gate"].to_numpy(), links["to_pos"].to_numpy()[on["link"]]]
    split = pd.DataFrame({"from_pos": source, "to_pos": target,
                          "time_s": np.r_[on["share"] * time_s, (1.0 - on["share"]) * time_s]})
    # A weight of exactly 0 would read as "no link" in a sparse matrix (a gate at the end of a link).
    split["time_s"] = split["time_s"].clip(lower=1e-6)
    graph = build_time_graph(n + 2 * k, pd.concat([links[["from_pos", "to_pos", "time_s"]], split], ignore_index=True))
    reverse = graph.transpose().tocsr()
    to_gate = np.stack([times_from(reverse, [n + g])[kept] for g in range(k)])
    from_gate = np.stack([times_from(graph, [n + k + g])[kept] for g in range(k)])
    report = {"parameters": {"max_speed_kmh": None if max_speed_kmh is None else float(max_speed_kmh),
                             "max_snap_distance_m": float(max_snap_distance_m),
                             "max_gate_distance_m": float(max_gate_distance_m),
                             "gate_link_spread_m": GATE_LINK_SPREAD_M, "tie_s": TIE_S},
              "links": int(len(links)), "links_capped": int((speed > limit).sum()), "nodes_inside": int(len(inside)),
              "nodes_outside": int(len(np.setdiff1d(nearest, inside))), "gate_distance_m": distances,
              "nodes_without_any_gate": int((~np.isfinite(to_gate + from_gate).any(axis=0)).sum())}
    logger.info("%s %d gates (at most %.0f m off a road), %d nodes inside and %d outside, %d of them without a way to "
                "any gate", _LOG_TAG, k, max(distances.values()), report["nodes_inside"], report["nodes_outside"],
                report["nodes_without_any_gate"])
    capacity = pd.to_numeric(gates["capacity"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    return GateTimes(gates["gate_id"].tolist(), capacity, node_xy[kept], to_gate, from_gate, float(max_snap_distance_m),
                     report)


def empty_counts() -> dict:
    """The counts of :func:`choose` for nobody: an enabled choice without affected persons is visible in the report."""
    return {"travel_time": 0, **{f"fallback_{reason}": 0 for reason in (SNAP_TOO_FAR, UNREACHABLE, PLACE_UNKNOWN)}}


def choose(times: GateTimes, outside_xy, inside_xy, fallback, *, max_fallback_share, label):
    """The gate per person by travel time, else from ``fallback(rows)``; returns ``(gate_ids, counts)``.

    ``rows`` are the positions without a time, those with an unknown outside place (NaN) included. Logs the primary and fallback rate and raises above
    ``max_fallback_share`` from ``FALLBACK_LIMIT_MIN_PERSONS`` persons on.
    """
    chosen = times.fastest_gates(outside_xy, inside_xy)
    gate_ids = chosen["gate_id"].to_numpy(dtype=object).copy()
    rows = np.flatnonzero((chosen["reason"] != OK).to_numpy())
    if len(rows):
        gate_ids[rows] = fallback(rows)
    n = len(chosen)
    counts = {**empty_counts(), "travel_time": n - len(rows)}
    counts.update({f"fallback_{reason}": int(number) for reason, number in chosen["reason"][rows].value_counts().items()})
    share = len(rows) / n if n else 0.0
    message = (f"{_LOG_TAG} {label}: gate by travel time (primary) {n - len(rows)}/{n} ({100.0 * (1.0 - share):.1f}%), "
               f"former rule (fallback) {len(rows)} ({100.0 * share:.1f}%): no main road near the place "
               f"{counts['fallback_snap_too_far']}, no way {counts['fallback_unreachable']}, place unknown "
               f"{counts['fallback_place_unknown']}")
    if n >= FALLBACK_LIMIT_MIN_PERSONS and share > max_fallback_share:
        raise RuntimeError(f"{message}; above {KEY_MAX_FALLBACK_SHARE} = {max_fallback_share}")
    logger.log(logging.WARNING if share > 0.01 else logging.INFO, message)
    return gate_ids, counts


def draw_homes_by_population(orig_ars, gemeinden: gpd.GeoDataFrame, rng: np.random.Generator):
    """A Gemeinde of the home Kreis per person, drawn by population: ``(x, y, known)``; NaN for an unknown Kreis.

    For persons from beyond the ring, whose Gemeinde no source gives. ``gemeinden`` has ``ars5``, ``ewz`` and a polygon
    or point; the representative point is the place.
    """
    kreis = pd.Series(list(orig_ars), dtype=object).astype(str).str.zfill(5)
    points = gemeinden.geometry.representative_point()
    px, py = points.x.to_numpy(), points.y.to_numpy()
    people = pd.to_numeric(gemeinden["ewz"], errors="coerce").fillna(0.0).clip(lower=0.0).to_numpy(dtype=float)
    by_kreis = pd.Series(np.arange(len(gemeinden))).groupby(gemeinden["ars5"].astype(str).str.zfill(5).to_numpy()).indices
    x, y = np.full(len(kreis), np.nan), np.full(len(kreis), np.nan)
    for ars, rows in sorted(kreis.groupby(kreis).indices.items()):
        places = by_kreis.get(ars)
        if places is None or people[places].sum() <= 0.0:
            continue
        drawn = places[rng.choice(len(places), size=len(rows), p=people[places] / people[places].sum())]
        x[rows], y[rows] = px[drawn], py[drawn]
    return x, y, np.isfinite(x)
