"""Planned against driven times of the car legs of a full run, from its tables (eqasim-bs#772, ADR-0320).

The n-th car leg of a person in <it>.detailed_travel_time_comparison.csv (planned) is joined with the n-th car leg in
output_legs.csv.gz (driven), because the events of a full run are too large for planned_against_driven.py. Seconds.

Usage: python full_run_gap.py <output folder of MATSim> <last iteration> > full_run_gap.json
"""
import json
import sys

import pandas as pd


def seconds(times):
    parts = times.str.split(":", expand=True).astype(float)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def summary(legs):
    gap = legs["driven"] - legs["planned"]
    return {"car_legs": len(legs), "median_s": round(gap.median(), 1), "mean_s": round(gap.mean(), 1),
            "p10_s": round(gap.quantile(0.1), 1), "p90_s": round(gap.quantile(0.9), 1),
            "driven_to_planned": round(legs["driven"].sum() / legs["planned"].sum(), 3)}


def main(folder, iteration):
    planned = pd.read_csv(f"{folder}/ITERS/it.{iteration}/{iteration}.detailed_travel_time_comparison.csv", sep=";",
                          usecols=["person_id", "mode", "planned_travel_time"], dtype={"person_id": str})
    driven = pd.read_csv(f"{folder}/output_legs.csv.gz", sep=";", usecols=["person", "dep_time", "trav_time", "mode"],
                         dtype={"person": str})
    planned = planned[planned["mode"] == "car"].rename(columns={"planned_travel_time": "planned", "person_id": "person"})
    driven = driven[driven["mode"] == "car"].copy()
    driven["driven"], driven["hour"] = seconds(driven["trav_time"]), seconds(driven["dep_time"]) // 3600
    for table in (planned, driven):
        table["number"] = table.groupby("person").cumcount()
    legs = planned.merge(driven, on=["person", "number"], how="outer", indicator=True)
    both = legs[legs["_merge"] == "both"]
    print(json.dumps({"iteration": int(iteration), "planned_without_a_drive": int((legs["_merge"] == "left_only").sum()),
                      "driven_without_a_plan": int((legs["_merge"] == "right_only").sum()), "all": summary(both),
                      "by_hour_of_departure": {int(hour): summary(part) for hour, part in both.groupby("hour")}}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
