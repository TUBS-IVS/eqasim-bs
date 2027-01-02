"""Gates and motorway corridors of the persons from beyond the ring, old and new gate choice (#829).

Car persons only, one way per person: gate -> workplace for commuters from beyond the ring, origin -> gate for residents'
trips beyond the ring. The way runs on the nationwide main-road network at free flow; a station counts a person when the
way passes a node within 1,500 m of it. ``direct`` is the fastest way home -> work (origin -> outside point) without any
gate. Network gnet.npz and the station points: ../a39-south-cordon-gates-prod100-2027-01-02/corridor.py.

    python evaluate.py REPLAY_DIR GNET.npz GATES.csv GEMEINDEN.csv.gz OUT_DIR
"""
import multiprocessing
import os
import pickle
import sys

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

replay, net, gates_csv, gem_csv, out = sys.argv[1:6]
sys.path.insert(0, os.getcwd())
STATIONS = {"A39 Baddeckenstedt": (582660, 5774850), "B6 Bergmuehle": (580860, 5773630), "A2 Peine": (582600, 5800070),
            "A2 Beienrode": (627750, 5795500)}
z = np.load(net)
xy, a, b, c = z["xy"], z["a"], z["b"], z["c"]
box = (xy[:, 0] > 100000) & (xy[:, 0] < 1100000) & (xy[:, 1] > 5150000) & (xy[:, 1] < 6200000)
keep = box[a] & box[b]
a, b, c = a[keep], b[keep], c[keep]
order = np.lexsort((c, b, a))
a, b, c = a[order], b[order], c[order]
first = np.r_[True, (a[1:] != a[:-1]) | (b[1:] != b[:-1])]
graph = csr_matrix((c[first], (a[first], b[first])), shape=(len(xy), len(xy)))
_, label = connected_components(graph, directed=True, connection="strong")
big = np.flatnonzero(label == np.bincount(label).argmax())
tree = cKDTree(xy[big])
all_nodes = cKDTree(xy)
mark = np.zeros((len(xy), len(STATIONS)), dtype=bool)
for k, point in enumerate(STATIONS.values()):
    mark[all_nodes.query_ball_point(point, 1500), k] = True


def nearest(points):
    return big[tree.query(points)[1]]


def passes(sources, targets, matrix):
    """Station flags of the fastest way between the nearest of ``sources`` and each target."""
    _, previous, _ = dijkstra(matrix, indices=sources, return_predecessors=True, min_only=True)
    previous = np.where(previous < 0, np.arange(len(previous)), previous)        # the start points to itself
    flags = mark.copy()
    while True:                                                                  # pointer jumping: doubles the covered way
        flags |= flags[previous]
        following = previous[previous]
        if (following == previous).all():
            return flags[targets]
        previous = following


gates = pd.read_csv(gates_csv).set_index("gate_id")
gate_nodes = {g: big[n] if len(n := tree.query_ball_point((r.x, r.y), 250)) else nearest([(r.x, r.y)])
              for g, r in gates.iterrows()}
reverse = graph.T.tocsr()


def via_gate(gate_ids, inside_xy, matrix):
    nodes, flags = nearest(inside_xy), np.zeros((len(gate_ids), len(STATIONS)), dtype=bool)
    groups = pd.Series(range(len(gate_ids))).groupby(np.asarray(gate_ids)).indices
    return parallel([(gate_nodes[gate], nodes[rows], matrix is reverse, rows) for gate, rows in groups.items()], flags)


def work(task):
    sources, targets, backwards, rows = task
    return rows, passes(sources, targets, reverse if backwards else graph)


def parallel(tasks, flags):
    with multiprocessing.get_context("fork").Pool(6) as pool:
        for rows, result in pool.imap_unordered(work, tasks):
            flags[rows] = result
    return flags


rows, usage = [], []


def report(group, arm, flags, gate_ids):
    rows.append({"group": group, "arm": arm, "persons": len(flags), **dict(zip(STATIONS, flags.sum(axis=0)))})
    if gate_ids is not None:
        counts = pd.Series(gate_ids).value_counts()
        usage.append(counts.rename(("commuters_" if group.startswith("commuters") else "residents_trips_") + arm))
        rows[-1]["motorway_gate"] = int(counts[counts.index.map(gates.road_class) == "motorway"].sum())


def direct(inside_xy, outside_xy, matrix):
    """Fastest way without a gate; inside places are grouped to 5 km cells to keep the number of searches small."""
    cell = pd.Series([f"{x // 5000:.0f}_{y // 5000:.0f}" for x, y in inside_xy])
    flags, outside = np.zeros((len(cell), len(STATIONS)), dtype=bool), nearest(outside_xy)
    return parallel([(nearest([np.median(inside_xy[members], axis=0)]), outside[members], matrix is reverse, members)
                     for members in cell.groupby(cell).indices.values()], flags)


def commuters():
    frames = {}
    for arm in ("straight_line", "travel_time"):
        with open(os.path.join(replay, arm, "result.p"), "rb") as handle:
            result = pickle.load(handle)
        # Who comes on this day; both frames hold these persons in the same order.
        people = result["validation"].assign(person_id=result["persons"]["person_id"].to_numpy())
        locations = result["locations"]
        work = locations[locations["activity_index"] == 1].set_index("person_id").geometry
        frames[arm] = people.assign(wx=work.reindex(people.person_id).x.to_numpy(), wy=work.reindex(people.person_id).y.to_numpy())
        frames[arm].attrs["gate_choice"] = result.get("gate_choice")
    old, new = frames["straight_line"], frames["travel_time"]
    print("persons", len(old), len(new), "| gate choice", new.attrs["gate_choice"], "| same persons",
          old.person_id.tolist() == new.person_id.tolist(), "| same modes", float((old["mode"] == new["mode"]).mean()))
    gemeinden = pd.read_csv(gem_csv, dtype={"ars5": str})
    for arm, people in frames.items():
        far = people[people.entry_kind == "road_gate"]          # car, no Gemeinde of the home Kreis in the ring
        report("commuters from beyond the ring", arm, via_gate(far.gate_id, far[["wx", "wy"]].to_numpy(), graph), far.gate_id)
    rng = np.random.default_rng(1)
    by_kreis = gemeinden.groupby("ars5").indices
    home = np.array([gemeinden.loc[rng.choice(by_kreis[k], p=(w := gemeinden.ewz.to_numpy()[by_kreis[k]].clip(1)) / w.sum()),
                                   ["x", "y"]].to_numpy(dtype=float) for k in far.ars5.astype(str)])
    report("commuters from beyond the ring", "direct", direct(far[["wx", "wy"]].to_numpy(), home, reverse), None)


if os.path.exists(os.path.join(replay, "travel_time", "result.p")):
    commuters()
stays = pd.read_csv(os.path.join(replay, "portal_gates.csv.gz"))
stays = stays[stays["mode"] == "car"].reset_index(drop=True)
origin = stays[["origin_x", "origin_y"]].to_numpy()
for arm in ("straight_line", "travel_time"):
    report("residents' car trips beyond the ring", arm, via_gate(stays["gate_" + arm], origin, reverse), stays["gate_" + arm])
report("residents' car trips beyond the ring", "direct", direct(origin, stays[["point_x", "point_y"]].to_numpy(), graph), None)
table = pd.DataFrame(rows)
table.columns = table.columns.str.lower().str.replace(" ", "_")
table.to_csv(os.path.join(out, "corridors.csv"), index=False)
print(table.to_string())
use = pd.concat(usage, axis=1).fillna(0).astype(int)
use.insert(0, "road_class", use.index.map(gates.road_class))
use.rename_axis("gate_id").sort_index().to_csv(os.path.join(out, "gate_usage.csv"))
print(use.to_string())
