"""Build the trip table of one stored population twice, without and with the rules of ADR-0316, and compare.

The persons come from the pickled ``synthesis.population.sampled`` of a finished run; nothing of that run is written.
Both arms execute ``braunschweig.popsim.trips_stage`` and ``braunschweig.popsim.commute_distance`` of the code under
test with configs/base_bs.yml; only the three switches differ. PopulationSim is not solved again, so the persons
and their donors are the same in both arms. Only aggregates are written.

    python replay_trip_build.py --sampled <synthesis.population.sampled__*.p> --out-dir <folder>

Run from the repository root in the eqasim environment.
"""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, os.getcwd())

from braunschweig.popsim import commute_distance, trips_stage  # noqa: E402

SWITCHES = [f"braunschweig.population.popsim.{name}" for name in (
    "merge_work_and_school_stages", "recode_way_home_reported_as_work_or_school", "drop_business_legs_between_work_stays")]
STAGE_MAX_GAP_S = 600
PURPOSES = ("home", "work", "education")


class Context:
    """The part of a synpp context the trip build uses, for ``configure`` and ``execute``."""

    def __init__(self, values, persons, path):
        self.values, self.persons, self.directory, self.info = dict(values), persons, path, {}

    def config(self, key, *default, **_options):
        return self.values.setdefault(key, *default) if default else self.values[key]

    def stage(self, name, *args, **kwargs):
        return self.persons

    def path(self):
        return str(self.directory)

    def set_info(self, key, value):
        self.info[key] = value


def zero_length_trips(trips):
    """Trips between two stays at the one place of home, work or education, by purpose pair and cause."""
    same = trips["preceding_purpose"].eq(trips["following_purpose"]) & trips["following_purpose"].isin(PURPOSES)
    person = trips.groupby("person_id", sort=False)
    gap = trips["departure_time"] - person["arrival_time"].shift(1)
    business = trips["W_ZWECK"].eq(2) | person["W_ZWECK"].shift(1).eq(2)
    cause = np.select(
        [trips["following_purpose"].eq("work") & business, trips["following_purpose"].ne("home") & trips["time_imputed"],
         trips["following_purpose"].ne("home") & (gap <= STAGE_MAX_GAP_S)],
        ["business trip at either end", "no reported clock time", "at most 10 min between the trips"], "not explained")
    frame = pd.DataFrame({"purpose": trips["following_purpose"], "cause": cause, "km": trips["wegkm_imp"]})[same]
    return frame.groupby(["purpose", "cause"]).agg(trips=("km", "size"), diary_km=("km", "sum")).round(0).astype(int)


def describe(trips, distances):
    """Totals, purpose pairs, diary modes and the people who work, study or reach their own workplace."""
    rows = {"trips": len(trips), "persons_with_trips": trips["person_id"].nunique(),
            "diary_km": round(float(trips["wegkm_imp"].sum())), "trips_closing_the_day": int(trips["is_synthetic_closure"].sum())}
    for purpose in ("work", "education"):
        rows[f"persons_with_{purpose}"] = trips.loc[trips["following_purpose"].eq(purpose), "person_id"].nunique()
        rows[f"trips_home_to_{purpose}"] = int((trips["preceding_purpose"].eq("home") & trips["following_purpose"].eq(purpose)).sum())
        km = distances[purpose]["commute_distance"] / 1000
        rows[f"{purpose}_distance_persons"] = len(km)
        for name, value in (("mean", km.mean()), ("median", km.median()), ("p90", km.quantile(0.9))):
            rows[f"{purpose}_distance_{name}_km"] = round(float(value), 3)
    rows["persons_at_the_own_workplace"] = trips.loc[trips["to_own_workplace"], "person_id"].nunique()
    per_person = trips.groupby("person_id").size()
    for name, low, high in (("1_2", 1, 2), ("3_4", 3, 4), ("5plus", 5, 999)):
        rows[f"persons_with_{name}_trips"] = int(per_person.between(low, high).sum())
    for mode, share in trips["mode"].value_counts(normalize=True).items():
        rows[f"diary_mode_share_{mode}"] = round(float(share), 5)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sampled", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = yaml.safe_load(Path("configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
    persons = pd.read_pickle(args.sampled)
    totals, zero, own, distance = {}, {}, {}, {}
    for arm, active in (("off", False), ("on", True)):
        directory = args.out_dir / arm
        directory.mkdir(parents=True, exist_ok=True)
        context = Context({**config, **dict.fromkeys(SWITCHES, active)}, persons, directory)
        trips_stage.configure(context)
        trips = trips_stage.execute(context).sort_values(["person_id", "trip_index"]).reset_index(drop=True)
        distances = commute_distance.run(trips, random_seed=int(context.config("random_seed")))
        totals[arm], zero[arm] = describe(trips, distances), zero_length_trips(trips)
        own[arm] = set(trips.loc[trips["to_own_workplace"], "person_id"])
        distance[arm] = {p: distances[p].set_index("person_id")["commute_distance"] for p in ("work", "education")}
        del trips
    totals = pd.DataFrame(totals)
    for purpose in ("work", "education"):
        both = pd.concat([distance["off"][purpose], distance["on"][purpose]], axis=1, keys=["off", "on"])
        totals.loc[f"{purpose}_distance_persons_same_value", "on"] = int(np.isclose(both["off"], both["on"]).sum())
        totals.loc[f"{purpose}_distance_persons_lost", "on"] = int(both["on"].isna().sum())
        totals.loc[f"{purpose}_distance_persons_new", "on"] = int(both["off"].isna().sum())
    totals.loc["persons_at_the_own_workplace_lost", "on"] = len(own["off"] - own["on"])
    totals.rename_axis("measure").to_csv(args.out_dir / "trip_build_totals.csv", lineterminator="\n")
    pd.concat(zero, axis=1).fillna(0).astype(int).pipe(
        lambda t: t.set_axis([f"{measure}_{arm}" for arm, measure in t.columns], axis=1)).to_csv(
        args.out_dir / "trips_without_length.csv", lineterminator="\n")
    print(json.dumps({"persons": len(persons)}))


if __name__ == "__main__":
    main()
