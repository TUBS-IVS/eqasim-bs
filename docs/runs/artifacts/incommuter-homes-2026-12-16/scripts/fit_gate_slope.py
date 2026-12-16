#!/usr/bin/env python3
"""Fit the distance slope of the entry gate draw of external employees to the fastest gate on the car network.

``incommuter_home_choice.draw_gates`` weights a gate by capacity ** exponent * exp(slope * (km home-gate + km
gate-workplace)), straight lines in EPSG:25832. This script computes, for every driver with a real home of a replayed
in-commuter stage, the free-flow network time home - gate - workplace over every gate (the time lookup of the stage
itself, ADR-0217) and takes the slope that makes the fastest gate most likely (maximum likelihood).

The target is a model quantity: free-flow times without congestion, no observed gate counts. The access gaps between
home or workplace and the nearest link are not in the times; they do not depend on the gate.

Outputs in --out: gate_slope_fit.csv (log-likelihood per slope, fitted slope per arm) and gate_slope_effect.csv
(detour and extra time per gate rule).

    python fit_gate_slope.py --overlay RUN.yml --inputs-view VIEW --arm on=VIEW_ON --arm off=VIEW_OFF --out DIR

Run from the repository root of the code state, in the eqasim environment. Reads the views, writes only to --out.
"""
import argparse
import logging
import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar

STAGE = "braunschweig.synthesis.incommuters"
SWITCH = "braunschweig.incommuters.home_by_workplace_distance_enabled"
GRID = [round(-0.05 * k, 2) for k in range(1, 13)]


def km(ax, ay, bx, by):
    return np.hypot(ax - bx, ay - by) / 1000.0


def load_lookup(overlay, view, scratch):
    """The gates and the stage's own travel time lookup, from the inputs linked in ``view``."""
    from synpp.pipeline import ExecuteContext

    from braunschweig.synpp_fork import registry
    from braunschweig.synthesis import incommuters

    settings = registry.load_settings("configs/base_bs.yml", overlay)
    settings["config"][SWITCH] = True
    stage, = [s for s in registry.build_registry_from_settings(settings).values() if str(s["descriptor"]) == STAGE]
    context = ExecuteContext(stage["config"], stage["required_stages"], stage["aliases"], str(view),
                             stage["dependencies"], str(scratch), {}, logging.getLogger("fit_gate_slope"), {}, {})
    gates = context.stage("braunschweig.synthesis.cordon_gates")["gates"]
    return gates, incommuters._gate_time_lookup(context, gates)[0]


def log_likelihood(slope, log_capacity, way_km, chosen):
    score = log_capacity[None, :] + slope * way_km
    score -= score.max(axis=1, keepdims=True)
    return float((score[np.arange(len(chosen)), chosen] - np.log(np.exp(score).sum(axis=1))).mean())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--arm", action="append", required=True, help="NAME=VIEW_DIR")
    parser.add_argument("--inputs-view", required=True,
                        help="view whose linked inputs match this configuration (a replay without extra --set keys)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--capacity-exponent", type=float, default=1.0)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.path.insert(0, os.getcwd())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    views = dict(item.split("=", 1) for item in args.arm)

    gates, lookup = load_lookup(args.overlay, args.inputs_view, out)
    ids, gx, gy = gates.gate_id.to_numpy(), gates.geometry.x.to_numpy(), gates.geometry.y.to_numpy()
    capacity = pd.to_numeric(gates.capacity, errors="coerce").fillna(0.0).to_numpy(dtype=float)
    log_capacity = args.capacity_exponent * np.log(np.where(capacity <= 0, 1.0, capacity))

    fits, effects = [], []
    for arm, view in views.items():
        with open(Path(view) / "result.p", "rb") as handle:
            persons = pickle.load(handle)["gate_times"]
        persons = persons[persons.final_entry_mode.eq("car") & persons.home_x.notna()]
        hx, hy, wx, wy = (persons[c].to_numpy(dtype=float) for c in ("home_x", "home_y", "work_x", "work_y"))
        direct = km(hx, hy, wx, wy)
        way = km(hx[:, None], hy[:, None], gx, gy) + km(gx, gy, wx[:, None], wy[:, None])
        minutes = np.empty_like(way)
        for j, gate in enumerate(ids):
            same = np.full(len(persons), gate, dtype=object)
            minutes[:, j] = (lookup.evaluate(same, wx, wy).time_s.to_numpy(dtype=float)
                             + lookup.evaluate_outside(same, hx, hy).time_s.to_numpy(dtype=float)) / 60.0
        timed = np.isfinite(minutes).all(axis=1)
        logging.info("[%s] drivers with a real home %d, with a time over every gate %d (%.2f %%)", arm, len(persons),
                     timed.sum(), 100.0 * timed.mean())
        if timed.mean() < 0.95:
            raise SystemExit("fewer than 95 % of the drivers have a time over every gate")
        direct, way, minutes = direct[timed], way[timed], minutes[timed]
        fastest = minutes.argmin(axis=1)
        best = minutes.min(axis=1)

        fit = minimize_scalar(lambda s: -log_likelihood(s, log_capacity, way, fastest), bounds=(-2.0, -0.01),
                              method="bounded", options={"xatol": 1e-5})
        fits += [{"arm": arm, "kind": "grid", "slope_per_km": s, "n_drivers": len(way),
                  "mean_log_likelihood": log_likelihood(s, log_capacity, way, fastest)} for s in GRID]
        fits.append({"arm": arm, "kind": "fitted", "slope_per_km": fit.x, "n_drivers": len(way),
                     "mean_log_likelihood": -fit.fun})

        def effect(rule, weights=None, index=None):
            """Expected values over the draw probabilities (no random draw), or of one fixed gate per driver."""
            if index is not None:
                weights = np.zeros_like(way)
                weights[np.arange(len(way)), index] = 1.0
            mean = lambda values: float((weights * values).sum(axis=1).mean())  # noqa: E731
            extra = minutes - best[:, None]
            effects.append({
                "arm": arm, "gate_rule": rule, "n_drivers": len(way),
                "share_way_over_1_5_direct": mean(way > 1.5 * np.maximum(direct, 1.0)[:, None]),
                "mean_extra_minutes_over_fastest": mean(extra), "share_extra_over_10_min": mean(extra > 10),
                "share_extra_over_20_min": mean(extra > 20), "mean_minutes": mean(minutes)})

        position = pd.Series(np.arange(len(ids)), index=ids)
        effect("drawn in the replay", index=position.loc[persons.gate_id[timed]].to_numpy())
        effect("fastest gate", index=fastest)
        for slope in sorted(set(GRID + [round(float(fit.x), 2)]), reverse=True):
            score = log_capacity[None, :] + slope * way
            weights = np.exp(score - score.max(axis=1, keepdims=True))
            effect("slope %.2f" % slope, weights=weights / weights.sum(axis=1, keepdims=True))

    pd.DataFrame(fits).round(5).to_csv(out / "gate_slope_fit.csv", index=False)
    pd.DataFrame(effects).round(4).to_csv(out / "gate_slope_effect.csv", index=False)
    pd.set_option("display.width", 220)
    print(pd.DataFrame(fits).round(4).to_string())
    print(pd.DataFrame(effects).round(3).to_string())


if __name__ == "__main__":
    main()
