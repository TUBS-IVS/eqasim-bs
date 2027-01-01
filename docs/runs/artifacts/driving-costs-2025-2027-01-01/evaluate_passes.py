"""Share of car driver trips and kilometres of car drivers after quick passes of the mode choice (issue #930).

Usage: python evaluate_passes.py PERSONS_CSV OUT_JSON NAME=PASS_FOLDER ...

PERSONS_CSV is the synthesis table ``<prefix>persons.csv`` (the residents), PASS_FOLDER holds ``output_trips.csv.gz`` of
one pass. ``car_share_percent`` is the share of the trips with mode ``car`` in all trips of the residents, the definition
of ``mode_shares`` in ``braunschweig.analysis.household_car_use``. ``changeable`` counts only trips whose mode the
choice may change: no end at an activity ``outside`` and no mode ``outside``.
"""
import json
import sys
from pathlib import Path

import pandas as pd


def figures(trips):
    car = trips["mode"].eq("car")
    return {"trips": int(len(trips)), "car_trips": int(car.sum()), "car_share_percent": 100.0 * float(car.mean()),
            "car_km": float(trips.loc[car, "vehicle_distance"].sum() / 1000.0),
            "mode_shares_percent": {m: 100.0 * float(s) for m, s in trips["mode"].value_counts(normalize=True).sort_index().items()}}


persons, out, *passes = sys.argv[1:]
residents = set(pd.read_csv(persons, sep=";", usecols=["person_id"], dtype=str)["person_id"])
result = {}
for item in passes:
    name, folder = item.split("=", 1)
    trips = pd.read_csv(Path(folder, "output_trips.csv.gz"), sep=";", dtype={"person_id": str},
                        usecols=["person_id", "vehicle_distance", "mode", "preceding_purpose", "following_purpose"])
    trips = trips[trips["person_id"].isin(residents)]
    fixed = trips[["mode", "preceding_purpose", "following_purpose"]].eq("outside").any(axis=1)
    result[name] = {"all": figures(trips), "changeable": figures(trips[~fixed])}
    print(f"{name:12s} car share {result[name]['all']['car_share_percent']:.3f} %  car km "
          f"{result[name]['all']['car_km']:.0f}, changeable {result[name]['changeable']['car_km']:.0f}")
Path(out).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
