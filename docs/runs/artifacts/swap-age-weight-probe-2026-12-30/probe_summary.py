"""Read the swap probe against its plan (plan.yml). Written before the probe results were seen.

    python -I probe_summary.py PROBE_EVAL_DIR

PROBE_EVAL_DIR holds yardstick.csv and group_errors_100m.csv of evaluate_arms.py and compare/metrics.csv of
compare_population.py. Prints the measures of the plan for the recorded v8 and v10 arms and the two probe arms and the
reading that the plan fixed.
"""
import sys
from pathlib import Path

import pandas as pd

E = Path(sys.argv[1])
pd.set_option("display.width", 220, "display.max_columns", 40, "display.max_rows", 200)
ARMS = {"v8_on": "v8, age 1.4", "v10_on": "v10, age 1.4", "v10a28_on": "v10, age 2.8", "v10a42_on": "v10, age 4.2"}
y = pd.read_csv(E / "yardstick.csv")
y = y[(y.cells_used == "common") & y.arm.isin(ARMS) & y.area.isin(["all", "ladder"])]
table = y.pivot_table(index="arm", columns="area", values=["m1_years", "m2_percent"]).reindex(list(ARMS))
print("1. Mean-age error (years) and error in persons per household (percent), yardstick of evaluate_arms.py")
print(table.round(4).rename(index=ARMS).to_string(), "\n")

g = pd.read_csv(E / "group_errors_100m.csv")
g = g[(g.targets == "exact") & (g.targets_of == g.arm) & g.arm.isin(ARMS) & g.area.isin(["all", "ladder"])]
groups = g.pivot_table(index="group", columns=["area", "arm"], values="wape_percent")
groups = groups.reindex(columns=[(a, arm) for a in ("all", "ladder") for arm in ARMS])
print("2. 100 m WAPE from the arm's own targets, percent")
print(groups.round(3).rename(columns=ARMS, level=1).to_string(), "\n")

m = pd.read_csv(E / "compare" / "metrics.csv")
keep = m[(m.area == "all") & m.measure.isin(["residents_published", "sizes_published", "mean_age_years", "mean_size_percent"])]
print("3. Against the published census values, region, change against v8 with paired 95 % interval")
print(keep[["arm", "measure", "cells", "reference_value", "value", "change", "low", "high", "change_percent"]].round(4).to_string(index=False), "\n")

print("4. Reading fixed in plan.yml")


def one(arm, measure):
    row = m[(m.arm == arm) & (m.area == "all") & (m.measure == measure)]
    assert len(row) == 1, (arm, measure, len(row))
    return row.iloc[0]


base = groups["all"]["v10_on"]
for arm in ("a28", "a42"):
    full = f"v10{arm}_on"
    age_v8, age = table.loc["v8_on", ("m1_years", "all")], table.loc[full, ("m1_years", "all")]
    res, size = one(arm, "residents_published"), one(arm, "sizes_published")
    shown = age <= age_v8 and res.high < 0 and size.value <= 1.03 * size.reference_value
    worse = {k: 100 * (groups["all"][full][k] / base[k] - 1) for k in groups.index
             if k in ("tenure", "building_type", "employed") and groups["all"][full][k] > 1.03 * base[k]}
    print(f"   {ARMS[full]}: mean age {age:.4f} against v8 {age_v8:.4f} ({'at most v8' if age <= age_v8 else 'above v8'}); "
          f"residents change [{res.low:,.0f}, {res.high:,.0f}] ({'below zero' if res.high < 0 else 'not below zero'}); "
          f"published sizes {size.value:,.0f} against the limit {1.03 * size.reference_value:,.0f} "
          f"({'within' if size.value <= 1.03 * size.reference_value else 'above'})")
    if not shown:
        print("      -> the higher age weight alone does not remove the loss")
    elif worse:
        print("      -> effect shown, but as a trade-off: " + ", ".join(f"{k} +{v:.1f} %" for k, v in worse.items()))
    else:
        print("      -> effect of the synthesis shown, no control more than 3 % worse than v10 with production weights")
