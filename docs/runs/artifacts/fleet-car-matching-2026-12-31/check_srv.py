"""Check 6 (#929): the exchange with the committed factors on the households of SrV 2023, drive type only. Aggregates only.

SrV 2023 is a check and never an input. It knows the drive type of a car but not its age or size, and the region without
Wolfsburg. The procedure is that of the trial's ``strength.py`` (evidence folder of the design), which gave the trial's SrV
figures of the design, and is fixed here before any result: a sample of ``CARS`` cars drawn
with the household weight per seed in ``SEEDS``, strata by the HOLDER alone, ratio of the unweighted km per car of diesel
and petrol in the sample, mean over the seeds. The person of a car follows the model's rule as in ``srv_check.py``: licensed
adults in the order of their distance of the day, longest first, one car each in turn. Differences to the trial: the factors
and the strength are the committed ones, the rounds are those of the production config, and the exchange is that of the
branch (``car_matching.exchange``).

The MiD factors were fitted jointly with age and size of the car (and the kind of house) and are used here for the drive type
alone, with the persons and cars of the household and the day. A factor of drive type against the day is therefore the
relation at a given age and size; the part of the relation that goes through age and size (younger and larger cars for long
days) is missing, and no exchange here can move it. So the ratio is not the one the model's full exchange gives for SrV
households, and the check does not say in which direction the two differ.

Writes ``check_6_srv.json`` with the ratios. No record of the survey is printed or written.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
from pathlib import Path
import sys

import numpy as np
import pandas as pd

LOG = logging.getLogger("check_srv")

SEEDS, CARS = (0, 1, 2, 3), 40_000
REPO = Path(__file__).resolve().parents[4]
#: ``V_ANTRIEB``, named as the powertrains of the model.
DRIVE_OF_CODE = {1: "petrol", 2: "diesel", 3: "gas", 4: "phev", 5: "hybrid", 6: "bev", 7: "other"}
HOLDER_OF_CODE = {1: "private", 2: "company"}
#: Longest trip and the length from which a trip is not used, as in the trial.
TRIP_KM_AT_MOST, TRIP_KM_BELOW = 200, 951


def read(srv_path: Path, table: str, columns: list[str]) -> pd.DataFrame:
    return pd.read_csv(srv_path / f"SrV2023_{table}.csv", sep=";", encoding="cp1252", decimal=",", usecols=columns,
                       low_memory=False)


def cars_of_the_survey(srv_path: Path) -> pd.DataFrame:
    """One row per registered car with its drive type, holder, km of the day, and the day of its person by the model's rule."""
    households = read(srv_path, "Haushalte", ["HHNR", "GEWICHT_HH_ZENSUS", "V_ANZ_PERS", "V_ANZ_PKW"]
                      + [f"{name}{slot}" for name in ("V_ANTRIEB", "V_PKWART", "V_ZUL") for slot in (1, 2, 3)])
    trips = read(srv_path, "Wege", ["HHNR", "PNR", "V_HHPKW_F", "V_ZWECK", "V_LAENGE"])
    persons = read(srv_path, "Personen", ["HHNR", "PNR", "V_ALTER", "V_FUEHR_PKW"])
    trips["km"] = pd.to_numeric(trips["V_LAENGE"], errors="coerce")
    trips = trips[(trips["km"] > 0) & (trips["km"] < TRIP_KM_BELOW)]
    trips = trips.assign(km=trips["km"].clip(upper=TRIP_KM_AT_MOST))

    cars = pd.concat([pd.DataFrame({
        "HHNR": households["HHNR"], "slot": slot, "weight": households["GEWICHT_HH_ZENSUS"],
        "powertrain": households[f"V_ANTRIEB{slot}"].map(DRIVE_OF_CODE),
        "holder": households[f"V_PKWART{slot}"].map(HOLDER_OF_CODE), "registered": households[f"V_ZUL{slot}"],
        "cars": households["V_ANZ_PKW"], "persons": households["V_ANZ_PERS"]}) for slot in (1, 2, 3)])
    cars = cars[cars["registered"].isin([1, 2]) & cars["powertrain"].notna() & (cars["weight"] > 0)]
    used = trips[trips["V_HHPKW_F"].isin([1, 2, 3])].groupby(["HHNR", "V_HHPKW_F"])["km"].sum()
    used = used.reset_index().rename(columns={"V_HHPKW_F": "slot"})
    cars = cars.merge(used, on=["HHNR", "slot"], how="left")
    cars["km"] = cars["km"].fillna(0.0)

    day = trips.groupby(["HHNR", "PNR"])["km"].sum().rename("day").reset_index()
    work = trips[trips["V_ZWECK"] == 1][["HHNR", "PNR"]].drop_duplicates().assign(works=True)
    adults = persons[(persons["V_FUEHR_PKW"] == 1) & persons["V_ALTER"].between(18, 120)]
    adults = adults.merge(day, on=["HHNR", "PNR"], how="left").merge(work, on=["HHNR", "PNR"], how="left")
    adults["day"], adults["works"] = adults["day"].fillna(0.0), adults["works"].fillna(False).astype(bool)
    adults = adults.sort_values(["HHNR", "day"], ascending=[True, False])
    adults["turn"] = adults.groupby("HHNR").cumcount()

    cars = cars.sort_values(["HHNR", "slot"])
    number = cars["HHNR"].map(adults.groupby("HHNR").size())
    LOG.info("[survey] %d cars, %d of them in a household without a licensed adult: their day is none", len(cars),
             int(number.isna().sum()))
    cars["turn"] = cars.groupby("HHNR").cumcount() % number.fillna(1).astype(int)
    cars = cars.merge(adults[["HHNR", "turn", "day", "works"]], on=["HHNR", "turn"], how="left")
    cars["day"], cars["works"] = cars["day"].fillna(0.0), cars["works"].fillna(False).astype(bool)
    return cars.reset_index(drop=True)


def diesel_to_petrol(km: np.ndarray, drive: np.ndarray, weight: np.ndarray | None = None) -> float:
    mean = {name: np.average(km[drive == name], weights=None if weight is None else weight[drive == name])
            for name in ("diesel", "petrol")}
    return float(mean["diesel"] / mean["petrol"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--srv-path", type=Path, required=True, help="folder of the SrV 2023 tables, only read")
    parser.add_argument("--code-dir", type=Path, default=REPO)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    sys.path.insert(0, str(args.code_dir.resolve()))
    from braunschweig.config_compose import compose
    from braunschweig.synthesis.vehicles import car_matching as cm

    spec = importlib.util.spec_from_file_location("compare_car_matching", Path(__file__).with_name("compare_car_matching.py"))
    compare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(compare)
    code_dir = args.code_dir.resolve()
    composed = compose(str(code_dir / "configs/base_bs.yml"), str(code_dir / "configs/overlays/test_100pct.yml"))
    rounds = composed["config"]["fleet_car_matching_rounds"]
    committed = cm.read_factors(code_dir / "eqasim-data/data")
    restricted = cm.Factors(strength=committed.strength, log={
        pair: table for pair, table in committed.log.items() if pair[0] == "drive" and pair[1] != "house"})

    cars = cars_of_the_survey(args.srv_path)
    drive = cars["powertrain"].map(cm.DRIVE_OF_POWERTRAIN).to_numpy()
    weight = cars["weight"].to_numpy(dtype=float)
    km = cars["km"].to_numpy(dtype=float)
    day = cm.day_codes(cars["day"].to_numpy(), cars["works"].to_numpy(dtype=bool))
    persons = np.array(cm.PERSONS)[cars["persons"].clip(1, len(cm.PERSONS)).astype(int).to_numpy() - 1]
    number = np.array(cm.CARS)[cars["cars"].clip(1, len(cm.CARS)).astype(int).to_numpy() - 1]
    holder = pd.factorize(cars["holder"].fillna("unknown"))[0]
    # The factors of age and size are not used, so any one class of both does.
    codes = cm.car_codes(pd.DataFrame({"powertrain": cars["powertrain"], "age": 0, "segment": "kompaktklasse"}))
    traits = pd.DataFrame({"day": day, "house": "unknown", "persons": persons, "cars": number})

    per_seed = []
    for seed in SEEDS:
        rng = np.random.default_rng(seed)
        sample = rng.choice(len(cars), CARS, p=weight / weight.sum())
        row = dict(seed=seed, survey=diesel_to_petrol(km[sample], drive[sample]))
        # Without a factor every offered pair changes places: a random order within the holder.
        for name, factors in (("random_order", cm.Factors(log={}, strength=committed.strength)), ("exchange", restricted)):
            place, _ = cm.exchange(codes.iloc[sample], traits.iloc[sample], holder[sample], factors,
                                   np.random.default_rng(seed), rounds=rounds)
            row[name] = diesel_to_petrol(km[sample], drive[sample][place])
        per_seed.append(row)

    ratios = pd.DataFrame(per_seed).set_index("seed")
    value = float(ratios["exchange"].mean())
    limit_low, limit_high = compare.SRV_RATIO - compare.SRV_TOLERANCE, compare.SRV_RATIO + compare.SRV_TOLERANCE
    result = dict(
        survey_all_cars=diesel_to_petrol(km, drive, weight), survey=float(ratios["survey"].mean()),
        random_order=float(ratios["random_order"].mean()), exchange=value, per_seed=per_seed, strength=committed.strength,
        rounds=rounds, strata="holder", cars_in_sample=CARS, cars_of_the_survey=len(cars),
        households_of_the_survey=int(cars["HHNR"].nunique()))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "check_6_srv.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"diesel to petrol, km per car and day, SrV 2023 ({len(cars)} cars of {result['households_of_the_survey']} households)")
    print(f"  survey, all cars weighted   {result['survey_all_cars']:.3f}")
    print(f"  survey, samples             {result['survey']:.3f}")
    print(f"  random order within holder  {result['random_order']:.3f}")
    print(f"  exchange, committed factors {value:.3f}  (strength {committed.strength}, {rounds} rounds)")
    print(ratios.round(3).to_string())
    print(f"check 6: {value:.3f} in [{limit_low:.2f}, {limit_high:.2f}] ({compare.SRV_RATIO} +- {compare.SRV_TOLERANCE}): "
          f"{'passed' if limit_low <= value <= limit_high else 'FAILED'}")


if __name__ == "__main__":
    main()
