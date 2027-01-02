"""Residents' car trips beyond the ring whose way crosses the border of the region at more than one place (#829).

    python ties.py GATE_TIMES_VIEW GATES.csv PORTAL_GATES.csv.gz      (run from the repository root)
"""
import os
import pickle
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())
view, gates_csv, portal_csv = sys.argv[1:4]
with open(os.path.join(view, "result.p"), "rb") as handle:
    times = pickle.load(handle)
xy = pd.read_csv(gates_csv).set_index("gate_id").loc[times.gate_ids, ["x", "y"]].to_numpy()
stays = pd.read_csv(portal_csv)
stays = stays[stays["mode"] == "car"]
way = times.way_times(stays[["point_x", "point_y"]].to_numpy(), stays[["origin_x", "origin_y"]].to_numpy())
equal = way <= way.min(axis=1, keepdims=True) + 5.0
spread = np.array([np.hypot(*(xy[row][:, None] - xy[row][None]).transpose(2, 0, 1)).max() if row.any() else 0.0 for row in equal])
several = spread > 1000.0
print("trips", len(way), "| equally fast gates more than 1 km apart:", int(several.sum()))
names = [", ".join(np.array(times.gate_ids)[row]) for row in equal[several]]
print(pd.Series(names).value_counts().head(10).to_string())
