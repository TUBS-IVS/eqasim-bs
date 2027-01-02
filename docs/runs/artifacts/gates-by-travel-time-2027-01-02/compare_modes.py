"""Modes and gates of the same commuters in the two arms of the replay (#829).

    python compare_modes.py REPLAY_DIR      (run from the repository root)
"""
import os
import pickle
import sys

sys.path.insert(0, os.getcwd())
frames = []
for arm in ("straight_line", "travel_time"):
    with open(os.path.join(sys.argv[1], arm, "result.p"), "rb") as handle:
        frames.append(pickle.load(handle))
for name in ("validation", "stock_validation"):                       # who comes on the day, all registered
    old, new = frames[0][name], frames[1][name]
    for group, rows in (("beyond the ring", old["entry_kind"] != "real_origin"), ("in the ring", old["entry_kind"] == "real_origin")):
        print(name, group, "persons", int(rows.sum()), "other mode", int((old["mode"] != new["mode"])[rows].sum()),
              "other gate", int((old["gate_id"] != new["gate_id"])[rows].sum()),
              "train", int((old["mode"] == "pt")[rows].sum()), int((new["mode"] == "pt")[rows].sum()))
