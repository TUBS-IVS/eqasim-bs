#!/usr/bin/env python3
"""Compare four rules for the home Gemeinde of external employees on the pair set of the weight build:
every Gemeinde of the home Kreise that have a Gemeinde in the ring, against every workplace Gemeinde of the region (the
committed weight table keeps only the homes in the ring).

Same pairs, likelihood and held-out folds (one workplace Kreis at a time) as scripts/build_incommuter_origin_weights.py;
only the shape of the distance rule differs. Lower is better. Writes home_rules.csv.

    python compare_home_rules.py --source-dir DIR_OF_THE_THREE_CSV --data-path eqasim-data/data --out DIR  (repository root)
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

sys.path.insert(0, "scripts")
import build_incommuter_origin_weights as build  # noqa: E402

RULES = {"population only": (False, False), "population x exp(-slope km)": (True, False),
         "population x km^-exponent": (False, True), "population x exp(-slope km) x km^-exponent": (True, True)}


def fit(pairs, has_slope, has_exponent):
    def rule(theta):
        values = iter(theta)
        return {"exp_slope_per_km": next(values) if has_slope else 0.0,
                "power_exponent": next(values) if has_exponent else 0.0,
                "scale": float(np.exp(theta[-2])), "dispersion": float(np.exp(theta[-1]))}

    start = [0.06] * has_slope + [1.2] * has_exponent + [0.2 if has_slope or has_exponent else 0.0, 0.0]
    result = minimize(lambda theta: build.negative_log_likelihood(pairs, rule(theta)), start, method="Nelder-Mead",
                      options={"maxiter": 4000})
    if not result.success:
        raise RuntimeError(result.message)
    return rule(result.x), float(result.fun)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("source-dir", "data-path", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    _, pairs = build.load_pairs(args.source_dir, args.data_path, build.DEFAULT_SOURCE_BUFFER_M)
    kreise = sorted(pairs["dest_kreis"].unique())
    rows = []
    for name, shape in RULES.items():
        rule, in_sample = fit(pairs, *shape)
        held_out = sum(build.negative_log_likelihood(pairs[pairs["dest_kreis"] == kreis],
                                                     fit(pairs[pairs["dest_kreis"] != kreis], *shape)[0]) for kreis in kreise)
        rows.append({"rule": name, "n_pairs": len(pairs), **{key: round(value, 5) for key, value in rule.items()},
                     "negative_log_likelihood": round(in_sample, 1), "held_out_negative_log_likelihood": round(held_out, 1)})
    table = pd.DataFrame(rows)
    table.to_csv(args.out / "home_rules.csv", index=False, lineterminator="\n")
    print(table.to_string())


if __name__ == "__main__":
    main()
