#!/usr/bin/env python3
"""Compare three replays of the in-commuter stage: main code, this branch switched off, this branch switched on.

Aggregates only, written to comparison.csv and by_gate.csv. The criteria were fixed in the plan of 2026-12-16 before
the replay ran. Straight lines in EPSG:25832; "registered" are all 68,630 external employees, "visitors" those who
travel to their workplace on the model day.

    python compare_incommuters.py --main VIEW --off VIEW --on VIEW --out DIR     (repository root, eqasim environment)
"""
import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SHORT_BANDS = ["lt10", "10_25", "25_50"]
PLANT = "vw_wolfsburg_stammwerk"


def load(view):
    with open(Path(view) / "result.p", "rb") as handle:
        return pickle.load(handle)


def differences(a, b, path="frames"):
    """Names of the entries that are not exactly equal (values, dtypes, order, keys)."""
    if type(a) is not type(b):
        return [path + ": type"]
    if isinstance(a, dict):
        if list(a) != list(b):
            return [path + ": keys"]
        return [d for key in a for d in differences(a[key], b[key], "%s.%s" % (path, key))]
    if isinstance(a, (pd.DataFrame, pd.Series)):
        check = pd.testing.assert_frame_equal if isinstance(a, pd.DataFrame) else pd.testing.assert_series_equal
        try:
            check(a, b, check_exact=True)
            return []
        except AssertionError:
            return [path]
    return [] if pickle.dumps(a) == pickle.dumps(b) else [path]


def measures(frames, report, commune, plant_ids):
    days, gates = frames["employment_days"], frames["gate_times"]
    visits = days.workplace_visit.astype(bool)
    plant = days.work_location_id.isin(plant_ids)
    out = {
        "registered persons": len(days),
        "registered persons with a real home": int(frames["stock_validation"].entry_kind.eq("real_origin").sum()),
        "registered persons below 50 km (routed), share": days.distance_class.isin(SHORT_BANDS).mean(),
        "visitors": int(visits.sum()),
        "visitors, share of registered": visits.mean(),
        "home office on a protected shift": int((days.protected_shift & days.day_state.isin(["home", "home_visit"])).sum()),
        "visitors at the Wolfsburg main plant": int((visits & plant).sum()),
        "registered at the Wolfsburg main plant": int(plant.sum()),
    }
    for name in ("early", "late", "evening"):
        out["visitors at the Wolfsburg main plant, %s shift" % name] = int(
            (visits & plant & days.allocated_class.eq(name)).sum())
    home = gates.home_x.notna()
    km = lambda a, b: np.hypot(gates[a + "_x"] - gates[b + "_x"], gates[a + "_y"] - gates[b + "_y"]) / 1000
    direct, way = km("home", "work"), km("home", "gate") + km("gate", "work")
    car = gates.final_entry_mode.eq("car")
    out["visitors by car, share"] = car.mean()
    out["drivers with a real home (visitors)"] = int((car & home).sum())
    out["mean home-work distance of these drivers (km, straight line)"] = direct[car & home].mean()
    out["way over the gate above 1.5 times the direct way, these drivers"] = (
        way > 1.5 * direct.clip(lower=1))[car & home].mean()
    out["way over the gate above 1.5 times the direct way, all registered drivers (stage report)"] = (
        report.get("home_choice", {}).get("detour_share_above_1_5"))
    for key in ("official", "fitted", "rule_only", "far"):
        out["home drawn: %s" % key] = report.get("home_choice", {}).get(key)
    arrival = frames["trips"].loc[frames["trips"].following_purpose.eq("work"), "arrival_time"] / 3600
    for low, high in ((4, 6), (6, 7), (7, 8), (8, 9), (9, 12), (12, 15), (15, 24)):
        out["arrivals at work %02d-%02d h, share" % (low, high)] = arrival.between(low, high, inclusive="left").mean()
    table = pd.crosstab(days.ars5.astype(str), commune.reindex(days.work_location_id).str[:5].to_numpy())
    return out, table


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("main", "off", "on", "out"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    sys.path.insert(0, ".")
    arms = {name: load(getattr(args, name)) for name in ("main", "off", "on")}
    view = Path(args.on)
    read = lambda stage: pickle.load(open(next(view.glob(stage + "__*.p")), "rb"))
    work = read("braunschweig.locations.work")
    commune = work.drop_duplicates("location_id").set_index("location_id").commune_id.astype(str)
    places = read("braunschweig.synthesis.shift_days.workplace_places_stage")
    plant_ids = set(places.loc[places.site_id.eq(PLANT), "location_id"])

    rows, tables, gates = {}, {}, {}
    for name in arms:
        with open(Path(getattr(args, name)) / "stage_output" / "incommuters_report.json", encoding="utf-8") as handle:
            rows[name], tables[name] = measures(arms[name], json.load(handle), commune, plant_ids)
        gates[name] = arms[name]["validation"].gate_id.value_counts()
    result = pd.DataFrame(rows).rename_axis("measure")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    result.to_csv(out / "comparison.csv")
    pd.DataFrame(gates).fillna(0).astype(int).rename_axis("gate_id").to_csv(out / "by_gate.csv")

    changed = differences(arms["main"], arms["off"])
    on = result["on"]
    share = on["registered persons below 50 km (routed), share"]
    visit_share = on["visitors, share of registered"]
    detour = on["way over the gate above 1.5 times the direct way, all registered drivers (stage report)"]
    checks = {
        "switch off equals main exactly": not changed,
        "persons per home and workplace Kreis equal": tables["off"].equals(tables["on"]),
        "persons with a real home equal in both arms (53,210)":
            result.loc["registered persons with a real home", ["off", "on"]].eq(53210).all(),
        "detour share not above 0.377": detour <= 0.377,
        "below 50 km 0.329 +- 0.015": abs(share - 0.329) <= 0.015,
        "visitors 0.489 +- 0.005": abs(visit_share - 0.489) <= 0.005,
        "no home office on a protected shift": on["home office on a protected shift"] == 0,
    }
    pd.Series({k: "pass" if v else "FAIL" for k, v in checks.items()}, name="result").rename_axis("criterion").to_csv(
        out / "criteria.csv")
    pd.set_option("display.width", 200, "display.max_colwidth", 100)
    print(result.to_string())
    print(pd.Series(checks).to_string())
    print("differing entries, main against off:", changed)


if __name__ == "__main__":
    main()
