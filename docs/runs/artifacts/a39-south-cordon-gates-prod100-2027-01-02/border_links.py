"""Border links: links where a trip starts or ends at a facility outside_*. Updates who2.pkl, which decomp.py and infomin.py read."""
import numpy as np
import pandas as pd

trips = pd.read_csv("ptrips.csv.gz", sep=";", names=["p", "dep", "a0", "a1", "f0", "l0", "f1", "l1"], dtype=str)
links = set(trips.l0[trips.f0.str.startswith("outside", na=False)]) | set(trips.l1[trips.f1.str.startswith("outside", na=False)])
legs = pd.read_pickle("who2.pkl")
legs["gate_s"] = legs.s.isin(links) & (legs.out == "true")
legs["gate_e"] = legs.e.isin(links) & (legs.out == "true")
legs["type"] = np.select([legs.gate_s & legs.gate_e, legs.gate_s | legs.gate_e], ["gate-gate", "gate-inside"], "inside")
legs.to_pickle("who2.pkl")
