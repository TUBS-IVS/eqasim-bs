"""Do the SUMO roads give the same gates, and does each gate find its road in the nationwide network (#829)?

    python gates_on_sumo_roads.py SUMO_NETWORK.xml.gz STAGE_CACHE NATIONWIDE_NETWORK.xml.gz      (run from the repository root)
"""
import glob
import os
import pickle
import sys

import numpy as np

sys.path.insert(0, os.getcwd())
from braunschweig.data.cordon import gate_times as T, network_times as N  # noqa: E402
from braunschweig.data.cordon.gates import dedupe_gates, derive_road_gates, select_major_gates  # noqa: E402
from braunschweig.data.cordon.network import read_matsim_links  # noqa: E402
from braunschweig.data.spatial.cordon import buffer_m_from_fraction, build_cordon_polygon  # noqa: E402

sumo_network, cache, nationwide = sys.argv[1:4]


def load(name):
    path, = glob.glob(os.path.join(cache, name + "__" + "?" * 32 + ".p"))
    with open(path, "rb") as handle:
        return pickle.load(handle)


municipalities = load("data.spatial.municipalities")
polygon = build_cordon_polygon(municipalities, buffer_m_from_fraction(municipalities, 0.10))
former = load("braunschweig.synthesis.cordon_gates")["gates"]
links = read_matsim_links(sumo_network, crs="EPSG:25832")
gates = select_major_gates(dedupe_gates(derive_road_gates(links, polygon), tolerance_m=100.0),
                           allowed_classes=("motorway", "trunk", "primary")).reset_index(drop=True)
gates["gate_id"] = [f"gate_{i:04d}" for i in range(len(gates))]
print("gates on the former roads", len(former), "on the SUMO roads", len(gates), gates.road_class.value_counts().to_dict())
print("largest distance to the nearest gate of the other network (m):",
      round(max(gates.geometry.apply(lambda p: former.distance(p).min()).max(),
                former.geometry.apply(lambda p: gates.distance(p).min()).max()), 1))
node_xy, roads = N.read_car_link_times(nationwide, highway_attribute=T.NATIONAL_HIGHWAY_ATTRIBUTE)
near = (np.abs(node_xy - np.array([600_000, 5_790_000])) < 90_000).all(axis=1)
roads = roads[near[roads.from_pos] & near[roads.to_pos]].reset_index(drop=True)
_, distances = T._gate_links(gates, node_xy, roads, T.DEFAULT_MAX_GATE_DISTANCE_M)      # raises for a gate without a road
print("largest distance of a gate to its road in the nationwide network (m):", max(distances.values()))
