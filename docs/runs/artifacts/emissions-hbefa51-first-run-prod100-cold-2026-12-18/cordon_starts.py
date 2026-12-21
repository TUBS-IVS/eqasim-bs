"""#688: count vehicle starts at the study-area cordon in a MATSim output (read-only).

The MATSim emissions contrib gives every vehicle's FIRST departure of the day a cold start with
the longest parking time; later departures get the parking time since the vehicle's previous
arrival. In the cut-out Braunschweig scenario a vehicle that comes from outside the study area
(in-commuting car with an ``outside`` activity, incoming or transit freight truck whose
``freight_start`` lies on the cordon) really arrives warm, yet its first departure in the
simulation is at the cordon. This script counts those departures; it changes nothing.

Classes per network-vehicle departure (legs of a network mode with a vehicle id):
* ``first_from_outside``: first departure of the vehicle, preceding activity ``outside``;
* ``first_freight_cordon``: first departure, preceding activity ``freight_start``, person
  attribute ``trip_type`` in {incoming, transit} (origin outside the area);
* ``first_freight_inside``: first departure, ``freight_start``, other trip types;
* ``first_inside``: first departure from any other activity;
* ``later_from_outside``: a later departure from an ``outside`` activity (parking time = time
  spent outside the area, so the contrib's cold-start factor depends on that stay).

Also counted: network legs that start and end on the same link (``within_one_link_legs``). The
contrib sees no 'entered link' event for them and computes no warm emission for them; their
``distance`` is MATSim's leg distance.

Inputs (MATSim standard output, semicolon CSV): output_legs.csv.gz, output_activities.csv.gz,
output_persons.csv.gz of the run folder given as argv[1]. Output: JSON to argv[2].
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd

FREIGHT_CORDON_TRIP_TYPES = {"incoming", "transit"}


def seconds(clock: pd.Series) -> pd.Series:
    """'HH:MM:SS' (hours may exceed 24) to seconds."""
    parts = clock.str.split(":", expand=True).astype(int)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def main() -> None:
    run, out = Path(sys.argv[1]), Path(sys.argv[2])
    started = time.time()
    legs = pd.read_csv(run / "output_legs.csv.gz", sep=";",
                       usecols=["person", "trip_id", "dep_time", "distance", "mode", "network_mode", "start_link",
                                "end_link", "vehicle_id"],
                       dtype={"person": str, "start_link": str, "end_link": str, "vehicle_id": str})
    mode_counts = legs["mode"].value_counts().to_dict()
    legs = legs[legs["network_mode"].notna() & legs["vehicle_id"].notna()
                & ~legs["mode"].isin(["pt"])].copy()
    legs["dep_s"] = seconds(legs["dep_time"])
    # trip "<person>_<k>" lies between activity k and k+1 (1-based activity_number).
    legs["preceding_activity_number"] = legs["trip_id"].str.rsplit("_", n=1).str[1].astype(int)
    # a trip may hold several network legs (rare); the leg order inside a trip follows dep_time.
    acts = pd.read_csv(run / "output_activities.csv.gz", sep=";",
                       usecols=["person", "activity_number", "activity_type", "link_id"],
                       dtype={"person": str, "link_id": str})
    legs = legs.merge(acts.rename(columns={"activity_number": "preceding_activity_number",
                                           "activity_type": "preceding_activity_type",
                                           "link_id": "preceding_link"}),
                      on=["person", "preceding_activity_number"], how="left")
    unmatched = int(legs["preceding_activity_type"].isna().sum())
    persons = pd.read_csv(run / "output_persons.csv.gz", sep=";", usecols=["person", "trip_type", "subpopulation"],
                          dtype={"person": str, "trip_type": str, "subpopulation": str})
    legs = legs.merge(persons, on="person", how="left")

    legs = legs.sort_values(["vehicle_id", "dep_s"])
    legs["is_first"] = ~legs.duplicated("vehicle_id", keep="first")
    legs["vehicle_group"] = legs["mode"].where(~legs["vehicle_id"].str.startswith("freight"), "freight_truck")

    def classify(row_first, act, trip_type):
        if row_first:
            if act == "outside":
                return "first_from_outside"
            if act == "freight_start":
                return "first_freight_cordon" if trip_type in FREIGHT_CORDON_TRIP_TYPES else "first_freight_inside"
            return "first_inside"
        return "later_from_outside" if act == "outside" else "later_other"

    legs["start_class"] = [classify(f, a, t) for f, a, t in
                           zip(legs["is_first"], legs["preceding_activity_type"], legs["trip_type"])]
    table = (legs.groupby(["vehicle_group", "start_class"]).agg(departures=("vehicle_id", "size"),
                                                                 leg_km=("distance", lambda d: d.sum() / 1000.0))
             .reset_index())
    freight_first = legs[legs["is_first"] & (legs["vehicle_group"] == "freight_truck")]
    # Legs that start and end on the same link: the contrib sees no 'entered link' event for them and
    # computes no warm emission ("enters and leaves traffic without having entered link").
    same_link = legs["start_link"].astype(str) == legs["end_link"].astype(str)
    within_link = (legs[same_link].groupby("vehicle_group")
                   .agg(legs=("vehicle_id", "size"), leg_km=("distance", lambda d: d.sum() / 1000.0))
                   .reset_index().to_dict(orient="records"))
    all_km = legs.groupby("vehicle_group")["distance"].sum().div(1000.0).to_dict()
    report = {
        "run_folder": str(run),
        "classification": "model structure count; no emission value, no reference",
        "legs_by_mode_all": {str(k): int(v) for k, v in mode_counts.items()},
        "network_vehicle_legs": int(len(legs)),
        "vehicles": int(legs["vehicle_id"].nunique()),
        "legs_without_preceding_activity": unmatched,
        "freight_first_departures_by_trip_type": freight_first["trip_type"].fillna("missing").value_counts().to_dict(),
        "cordon_first_departure_links_top": legs[legs["start_class"].isin(["first_from_outside", "first_freight_cordon"])]
            ["preceding_link"].value_counts().head(15).to_dict(),
        "by_group_and_class": table.to_dict(orient="records"),
        "within_one_link_legs": within_link,
        "network_leg_km_by_group": all_km,
        "seconds": round(time.time() - started, 1),
    }
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(table.to_string(index=False))
    print(json.dumps({k: v for k, v in report.items() if k != "by_group_and_class"}, indent=2, default=str))


if __name__ == "__main__":
    main()
