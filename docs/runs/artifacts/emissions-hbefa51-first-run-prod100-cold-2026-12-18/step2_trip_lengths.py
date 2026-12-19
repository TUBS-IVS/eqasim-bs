"""#688 step 2 sizing (ADR-0209 B5/B9): trip lengths of the REAL vehicle starts, by parking class (read-only).

The contrib emits cold-start excess only up to 2 km. Before deciding on a correction beyond 2 km, this counts the
starts that would get one: every departure of an emitting network vehicle except the cordon first departures
(B9 takes those out), split by vehicle group and parking class, binned by MATSim leg distance. No emission
factor is read; the bins are combined with HBEFA's trip-length ratios elsewhere (outside the repo, licence).

Groups: ``truck_first`` (freight first departure not at the cordon; freight agents make one trip),
``car_first_inside`` (first departure, not after ``outside``), ``car_later_after_outside`` (later departure
after ``outside``: B9 leaves it, Gemini finding 10 says a step-2 correction must exclude it; counted apart),
``car_later`` (other later departures). Parking class of a later departure as in the contrib:
h = max(1, int((departure - previous arrival of the vehicle) / 3600)), >= 12 -> 13; first departures 13.

Usage: step2_trip_lengths.py <matsim_output dir> <out json>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BINS_KM = [0, 1, 2, 3, 4, 5, 10, 20, np.inf]
LABELS = ["0-1", "1-2", "2-3", "3-4", "4-5", "5-10", "10-20", ">20"]


def seconds(clock: pd.Series) -> pd.Series:
    parts = clock.str.split(":", expand=True).astype(int)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def main() -> None:
    run, out = Path(sys.argv[1]), Path(sys.argv[2])
    legs = pd.read_csv(run / "output_legs.csv.gz", sep=";",
                       usecols=["person", "trip_id", "dep_time", "trav_time", "distance", "network_mode", "vehicle_id"],
                       dtype={"person": str, "trip_id": str, "network_mode": str, "vehicle_id": str})
    legs = legs[legs["network_mode"].isin(["car", "truck"]) & legs["vehicle_id"].notna()].copy()
    legs["dep_s"] = seconds(legs["dep_time"])
    legs["arr_s"] = legs["dep_s"] + seconds(legs["trav_time"])
    legs["activity_number"] = legs["trip_id"].str.rsplit("_", n=1).str[1].astype(int)
    acts = pd.read_csv(run / "output_activities.csv.gz", sep=";", usecols=["person", "activity_number", "activity_type"],
                       dtype={"person": str, "activity_type": str})
    legs = legs.merge(acts, on=["person", "activity_number"], how="left")
    persons = pd.read_csv(run / "output_persons.csv.gz", sep=";", usecols=["person", "trip_type"], dtype=str)
    legs = legs.merge(persons, on="person", how="left")
    legs = legs.sort_values(["vehicle_id", "dep_s"], kind="mergesort")
    legs["first"] = ~legs["vehicle_id"].duplicated()
    previous_arrival = legs.groupby("vehicle_id")["arr_s"].shift(1)
    hours = ((legs["dep_s"] - previous_arrival) / 3600.0).fillna(12.0).clip(lower=0).astype(int).clip(lower=1)
    legs["parking_class"] = np.where(legs["first"], 13, np.where(hours >= 12, 13, hours))
    freight = legs["vehicle_id"].str.startswith("freight")
    cordon_first = legs["first"] & ((legs["activity_type"] == "outside")
                                    | ((legs["activity_type"] == "freight_start")
                                       & legs["trip_type"].isin(["incoming", "transit"])))
    group = np.select(
        [cordon_first, freight & legs["first"], freight, legs["first"], legs["activity_type"] == "outside"],
        ["cordon_first_removed_by_B9", "truck_first", "truck_later", "car_first_inside", "car_later_after_outside"],
        default="car_later")
    legs["group"] = group
    legs["parking"] = np.where(legs["parking_class"] == 13, ">12h",
                               np.where(legs["parking_class"] == 1, "0-1h(class1)", "1-12h"))
    legs["bin"] = pd.cut(legs["distance"] / 1000.0, BINS_KM, labels=LABELS, right=False)
    table = (legs.groupby(["group", "parking", "bin"], observed=True)
             .agg(starts=("vehicle_id", "size"), mean_km=("distance", lambda d: d.mean() / 1000.0)).reset_index())
    report = {"run_folder": str(run), "classification": "model structure count; no emission factor, no reference",
              "starts_by_group": legs["group"].value_counts().to_dict(),
              "bins": table.to_dict(orient="records")}
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
