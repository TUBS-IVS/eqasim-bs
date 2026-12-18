#!/usr/bin/env python3
"""Detour of the rejected option "new homes with the gate drawn from the Kreis": homes and workplaces of arm on with the
gate the same person has in arm off (the Kreis gate draw is the same in both arms). Drivers of arm on with a real home
who are also visitors in arm off, straight lines in EPSG:25832.

    python kreis_gate_new_homes.py --on VIEW_ON --off VIEW_OFF --out DIR
"""
import argparse
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
for name in ("on", "off", "out"):
    parser.add_argument("--" + name, required=True)
args = parser.parse_args()
sys.path.insert(0, ".")
read = lambda view: pickle.load(open(Path(view) / "result.p", "rb"))["gate_times"]  # noqa: E731
on, off = read(args.on), read(args.off)
on = on[on.final_entry_mode.eq("car") & on.home_x.notna()]
both = on.merge(off[["person_id", "gate_x", "gate_y", "work_x", "work_y"]], on="person_id", suffixes=("", "_off"))
same_work = (both.work_x == both.work_x_off) & (both.work_y == both.work_y_off)
if not same_work.all():
    raise SystemExit("%d persons with another workplace in arm off: not the same persons" % (~same_work).sum())


def share(gate):
    km = lambda ax, ay, bx, by: np.hypot(both[ax] - both[bx], both[ay] - both[by]) / 1000.0  # noqa: E731
    way = km("home_x", "home_y", "gate_x" + gate, "gate_y" + gate) + km("gate_x" + gate, "gate_y" + gate, "work_x", "work_y")
    return float((way > 1.5 * km("home_x", "home_y", "work_x", "work_y").clip(lower=1.0)).mean())


table = pd.DataFrame([{"homes": "workplace rule", "gate": name, "n_drivers": len(both), "n_drivers_arm_on": len(on),
                       "share_way_over_1_5_direct": round(share(gate), 4)}
                      for name, gate in (("from the Kreis (arm off)", "_off"), ("from home and workplace (arm on)", ""))])
table.to_csv(Path(args.out) / "kreis_gate_new_homes.csv", index=False)
print(table.to_string())
