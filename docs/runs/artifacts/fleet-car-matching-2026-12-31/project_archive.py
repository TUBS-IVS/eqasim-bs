"""Checks 3 and 5 (#929): the exchange of the branch on the cars and simulated car kilometres of an archived full run.

The stored results of the replay have no traffic simulation, so the kilometres come from the output files of the last full
run (the trial's ``project_head.py`` and ``project_tail.py``). Read only. The functions of the branch are used as they are:
``private_owners_by_day``, ``_place_traits`` (with ``day_codes``), ``car_codes``, ``exchange``, ``read_factors``.

What the archive does not have, and what follows:

* no holder: every car counts as private, as in the trial. Company cars can then change their owner and place, which the
  model forbids, and the holder is no border of the exchange.
* no kind of house: the factor pairs of ``house`` are left out. They act on drive type, age and size of the car against the
  kind of house, not on the distance of the day, so the ratios by day are affected only indirectly.
* no 5 km electric cell and no marque group: the strata are district, municipality and economic status. Coarser strata give
  the exchange more freedom than the model has, so the ratios are probably a little higher than in the model.
* no straight lines between the places of a day: the distance of a person is the simulated distance of all modes, as in the
  trial (the model takes the straight lines times the detour factor).
* no marker of the own workplace: a person works with any simulated activity ``work``, business trips included. The model and
  the factors count only the own workplace.

Kilometres of a car are the simulated car kilometres of its person; a car its person does not drive has 0. Tables, only
aggregates: ``archive_kinds.csv`` (before, new owners only, exchange; also the strength 2.0 and seeds 1 to 3 as
information), ``archive_by_day.csv`` and ``archive.json`` with the values of checks 3 and 5. The check uses the committed
strength and seed 1234.
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
import time

import numpy as np
import pandas as pd

LOG = logging.getLogger("project_archive")

CHECK_SEED, NOISE_SEEDS, INFORMATION_STRENGTH = 1234, (1, 2, 3), 2.0
MIN_HOUSEHOLDS = 30
STRATA = ("kreis_ags5", "gemeinde", "economic_status")
TRIPS_PER_CHUNK = 1_500_000
LEFT_OUT = [
    "holder: all cars count as private", "factor pairs of house: the archive has no kind of house",
    "strata of the 5 km electric cell and the marque group: not in the files",
    "distance of a person: simulated distance of all modes instead of straight lines between places",
    "own workplace: work means the simulated activity work, business trips included, because the files hold no marker of it"]


def read_persons(folder: Path, prefix: str) -> pd.DataFrame:
    persons = pd.read_csv(folder / f"{prefix}persons.csv", sep=";", dtype={"person_id": str},
                          usecols=["person_id", "household_id", "age", "has_driving_license", "economic_status"])
    if persons["has_driving_license"].dtype != bool:
        raise ValueError(f"has_driving_license is {persons['has_driving_license'].dtype}, expected True and False")
    return persons


def read_cars(folder: Path, prefix: str, persons: pd.DataFrame) -> pd.DataFrame:
    """The household cars of the run with the household and economic status of their owner."""
    vehicles = pd.read_csv(folder / f"{prefix}vehicles.csv", sep=";", dtype={"owner_id": str, "kreis_ags5": str},
                           usecols=["owner_id", "mode", "type_id", "powertrain", "age", "segment", "kreis_ags5", "gemeinde"])
    is_car = vehicles["mode"].eq("car") & vehicles["type_id"].ne("default_car")
    known = vehicles["owner_id"].isin(persons["person_id"])
    LOG.info("[cars] %d household cars, %d of them without a person in persons.csv and left out", int(is_car.sum()),
             int((is_car & ~known).sum()))
    cars = vehicles[is_car & known].merge(
        persons[["person_id", "household_id", "economic_status"]], left_on="owner_id", right_on="person_id",
        validate="many_to_one").drop(columns="person_id").reset_index(drop=True)
    cars["car_slot"] = cars.groupby("household_id").cumcount()
    cars["holder_type"] = "private"
    return cars


def read_days(path: Path) -> pd.DataFrame:
    """Distance of all modes, car distance (km) and whether the person goes to work, per person of the simulated trips."""
    parts = []
    for chunk in pd.read_csv(path, sep=";", dtype={"person": str}, chunksize=TRIPS_PER_CHUNK,
                             usecols=["person", "traveled_distance", "main_mode", "end_activity_type"]):
        km = chunk["traveled_distance"] / 1000.0
        chunk = chunk.assign(day_km=km, car_km=km.where(chunk["main_mode"].eq("car"), 0.0),
                             works=chunk["end_activity_type"].eq("work"))
        parts.append(chunk.groupby("person").agg(day_km=("day_km", "sum"), car_km=("car_km", "sum"), works=("works", "max")))
    return pd.concat(parts).groupby(level=0).agg({"day_km": "sum", "car_km": "sum", "works": "max"})


def car_km(owners: pd.DataFrame, days: pd.DataFrame) -> np.ndarray:
    """Simulated car km of the car: those of its person if it is that person's main car, else 0."""
    km = days["car_km"].reindex(owners["owner_id"]).to_numpy(dtype=float)
    return np.where(owners["is_main"].to_numpy(dtype=bool), np.nan_to_num(km), 0.0)


def kinds_row(codes: pd.DataFrame, km: np.ndarray, households: np.ndarray, **label) -> dict:
    """Km per car and day by drive type and age of the car, the ratios of check 3 and the diesel share of the km."""
    row = dict(label, cars=len(codes))
    for column, classes in (("drive", ("petrol", "diesel", "hybrid", "phev", "bev")),
                            ("age", ("0_4", "5_9", "10_14", "15_19", "20_plus"))):
        values = codes[column].to_numpy()
        for name in classes:
            of_class = values == name
            enough = len(np.unique(households[of_class])) >= MIN_HOUSEHOLDS
            row[f"km_per_car_{column}_{name}"] = float(km[of_class].mean()) if enough else np.nan
    row["diesel_to_petrol"] = row["km_per_car_drive_diesel"] / row["km_per_car_drive_petrol"]
    row["bev_to_petrol"] = row["km_per_car_drive_bev"] / row["km_per_car_drive_petrol"]
    row["new_to_old"] = row["km_per_car_age_0_4"] / row["km_per_car_age_20_plus"]
    row["diesel_share_of_car_km"] = float(km[codes["drive"].to_numpy() == "diesel"].sum() / km.sum())
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="output folder of the archived run")
    parser.add_argument("prefix", help="file prefix of that run, e.g. braunschweig_..._")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the branch")
    parser.add_argument("--output", type=Path, required=True, help="folder of the tables")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    started = time.perf_counter()
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.code_dir.resolve()))
    from braunschweig.config_compose import compose
    from braunschweig.synthesis.vehicles import car_matching as cm
    from braunschweig.synthesis.vehicles.cars import household

    code_dir = args.code_dir.resolve()
    composed = compose(str(code_dir / "configs/base_bs.yml"), str(code_dir / "configs/overlays/test_100pct.yml"))
    rounds = composed["config"]["fleet_car_matching_rounds"]
    committed = cm.read_factors(code_dir / "eqasim-data/data")
    used = {pair: table for pair, table in committed.log.items() if pair[1] != "house"}

    persons = read_persons(args.folder, args.prefix)
    cars = read_cars(args.folder, args.prefix, persons)
    trips = read_days(args.folder / "matsim_output/output_trips.csv.gz")
    LOG.info("[trips] read after %.0f s", time.perf_counter() - started)
    days = persons[["person_id"]].join(trips, on="person_id").set_index("person_id")
    days[["day_km", "car_km"]] = days[["day_km", "car_km"]].fillna(0.0)  # no trip is a day of 0 km
    days["works"] = days["works"].fillna(False).astype(bool)
    total_car_km = days["car_km"].sum()

    # Ids are numbers in the model, where they break ties between adults.
    if persons["person_id"].str.fullmatch(r"-?\d+").all():
        persons["person_id"] = persons["person_id"].astype("int64")
        cars["owner_id"] = cars["owner_id"].astype("int64")
        days.index = days.index.astype("int64")
    adults = persons.rename(columns={"has_driving_license": "has_license"})[["household_id", "person_id", "age", "has_license"]]

    # Before: all days equal, so the oldest licensed adult takes the first car. After: the longest day first.
    oldest, _ = cm.private_owners_by_day(cars, adults, pd.Series(0.0, index=days.index))
    longest, owner_report = cm.private_owners_by_day(cars, adults, days["day_km"])
    km_before, km_after = car_km(oldest, days), car_km(longest, days)
    share_before, share_after = km_before.sum() / total_car_km, km_after.sum() / total_car_km
    cars["owner_id"] = longest["owner_id"]
    is_main = longest["is_main"].to_numpy(dtype=bool)

    traits, _ = household._place_traits(cars, is_main, days, persons, pd.Series(None, index=cars.index, dtype=object))
    codes = cm.car_codes(cars)
    strata = pd.DataFrame({name: pd.factorize(cars[name].to_numpy())[0] for name in STRATA})
    stratum = strata.groupby(list(strata.columns)).ngroup().to_numpy()
    takes_part = np.flatnonzero(cars["segment"].ne(cm.MOTORHOME_SEGMENT).to_numpy(dtype=bool))
    households = cars["household_id"].to_numpy()

    rows = [kinds_row(codes, km_before, households, step="before", strength=np.nan, seed=np.nan),
            kinds_row(codes, km_after, households, step="new owners only", strength=np.nan, seed=np.nan)]
    runs = [(committed.strength, CHECK_SEED), (INFORMATION_STRENGTH, CHECK_SEED),
            *[(committed.strength, seed) for seed in NOISE_SEEDS]]
    moved = {}
    by_day = []
    for strength, seed in runs:
        rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=household._CAR_MATCHING_SPAWN_KEY))
        place, report = cm.exchange(codes.iloc[takes_part], traits.iloc[takes_part], stratum[takes_part],
                                    cm.Factors(log=used, strength=strength), rng, rounds=rounds)
        source = np.arange(len(cars))
        source[takes_part] = takes_part[place]
        after = codes.iloc[source]
        rows.append(kinds_row(after, km_after, households, step="exchange", strength=strength, seed=seed))
        moved[f"strength {strength} seed {seed}"] = report["moved_share"]
        LOG.info("[exchange] strength %s seed %d after %.0f s", strength, seed, time.perf_counter() - started)
        if (strength, seed) == (committed.strength, CHECK_SEED):
            check_row = rows[-1]
            for name in cm.DAYS:
                at = traits["day"].to_numpy() == name
                if len(np.unique(households[at])) < MIN_HOUSEHOLDS:
                    continue
                by_day.append(dict(day=name, cars=int(at.sum()), households=len(np.unique(households[at])),
                                   car_km_per_car=float(km_after[at].mean()),
                                   diesel_share_before=float((codes["drive"].to_numpy()[at] == "diesel").mean()),
                                   diesel_share_after=float((after["drive"].to_numpy()[at] == "diesel").mean())))

    pd.DataFrame(rows).to_csv(args.output / "archive_kinds.csv", index=False, lineterminator="\n", float_format="%.5g")
    pd.DataFrame(by_day).to_csv(args.output / "archive_by_day.csv", index=False, lineterminator="\n", float_format="%.5g")
    result = dict(
        diesel_to_petrol=check_row["diesel_to_petrol"], bev_to_petrol=check_row["bev_to_petrol"],
        new_to_old=check_row["new_to_old"], household_car_km_share=float(share_after),
        household_car_km_share_oldest_first=float(share_before), strength=committed.strength, seed=CHECK_SEED, rounds=rounds,
        cars=len(cars), motorhomes_left_out=len(cars) - len(takes_part), strata=int(len(np.unique(stratum[takes_part]))),
        changed_owners=owner_report["changed_owners"], moved_share=moved, left_out=LEFT_OUT,
        noise={name: [row[name] for row in rows if row["step"] == "exchange" and row["strength"] == committed.strength]
               for name in ("diesel_to_petrol", "bev_to_petrol", "new_to_old")},
        seconds=round(time.perf_counter() - started, 1))
    (args.output / "archive.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("Left out:", "; ".join(LEFT_OUT))
    print(pd.DataFrame(rows).set_index(["step", "strength", "seed"]).T.to_string())
    print(f"share of the residents' car km in a car of the household: oldest first {share_before:.3f}, "
          f"longest day first {share_after:.3f}")
    LOG.info("done in %.0f s", time.perf_counter() - started)


if __name__ == "__main__":
    main()
