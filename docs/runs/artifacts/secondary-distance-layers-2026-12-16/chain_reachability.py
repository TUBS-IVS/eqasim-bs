"""Share of bounded chains whose desired distances cannot connect their two fixed ends.

Reads inputs.pkl of measure_arms.py from the private scratch directory SCR (rule ``pr``). A chain is out
of reach when its desired distances sum to at least 50 m less than the straight line between its ends.
"""
import os
import pickle

import numpy as np

with open(os.environ["SCR"] + "/inputs.pkl", "rb") as stream:
    inputs, draws, _ = pickle.load(stream)
legs = inputs.legs.assign(end_x=inputs.plans_df.to_x.to_numpy(float), end_y=inputs.plans_df.to_y.to_numpy(float),
                          rule=draws.kind.to_numpy())
chains = legs.groupby("problem_idx").agg(
    from_x=("origin_x", "first"), from_y=("origin_y", "first"), to_x=("end_x", "last"), to_y=("end_y", "last"),
    desired_km=("desired_km", "sum"), all_walk=("mode", lambda modes: modes.eq("walk").all()))
gap_km = np.hypot(chains.to_x - chains.from_x, chains.to_y - chains.from_y) / 1000
chains = chains.assign(missing_km=(gap_km - chains.desired_km).clip(lower=0))[gap_km > 0.001]
print(chains.groupby("all_walk").missing_km.agg(chains="size", out_of_reach=lambda km: (km > 0.05).mean(), mean_missing_km="mean"))
