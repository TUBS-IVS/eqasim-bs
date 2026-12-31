"""Repeat only the exchange of arm ``on`` with several seeds, 40 and 80 rounds: is the change of check 7 chance (#929)?

Reads ``vehicles.pkl`` and ``places.pkl`` of ``replay_household_stage.py --arm on``: the household cars in the order of the
places, their stratum and the traits of the places. The cars start in a random order inside their stratum, so a run knows
nothing of the arrangement that the arm found. The comparison was fixed before the run: the relative change of the mean ratio
over the seeds, with the limit of check 7. The single value of check 7 stays as it is. Writes ``repeat_exchange.csv``
(aggregates only).
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

SEEDS, ROUNDS, LIMIT = range(1, 7), (40, 80), 0.02


def ratios(cars: pd.DataFrame, places: pd.DataFrame) -> dict:
    """The two ratios of check 4 for cars that stand at the places of the same row."""
    electric, van = cars["drive"].eq("bev").to_numpy(), cars["size"].eq("van").to_numpy()
    house, persons = places["house"].to_numpy(), places["persons"].to_numpy()
    return {"battery_electric_house_to_flat": electric[house == "one_two_family"].mean() / electric[house == "multi_family"].mean(),
            "van_4_plus_to_1_person": van[persons == "4_plus"].mean() / van[persons == "1"].mean()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arm-dir", type=Path, required=True, help="folder of arm on")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the branch")
    parser.add_argument("--output", type=Path, required=True, help="existing folder for the table")
    args = parser.parse_args()
    sys.path.insert(0, str(args.code_dir.resolve()))
    from braunschweig.synthesis.vehicles import car_matching as cm

    places = pd.read_pickle(args.arm_dir / "places.pkl").reset_index(drop=True)
    vehicles = pd.read_pickle(args.arm_dir / "vehicles.pkl")
    if not (vehicles["type_id"].iloc[:len(places)].ne("default_car").all()
            and vehicles["type_id"].iloc[len(places):].eq("default_car").all()):
        raise ValueError("The household cars do not stand before the routing cars in the order of the places")
    vehicles = vehicles.iloc[:len(places)].reset_index(drop=True)
    motorhome = vehicles["segment"].eq(cm.MOTORHOME_SEGMENT).to_numpy()
    fixed, fixed_places = cm.car_codes(vehicles[motorhome]), places[motorhome]
    cars, traits = cm.car_codes(vehicles[~motorhome]).reset_index(drop=True), places[~motorhome].reset_index(drop=True)
    stratum, factors = traits["stratum"].to_numpy(), cm.read_factors(args.code_dir / "eqasim-data/data")
    by_stratum = np.argsort(stratum, kind="stable")

    rows = []
    for rounds in ROUNDS:
        for seed in SEEDS:
            rng = np.random.default_rng(seed)
            start = np.empty(len(cars), dtype=int)
            start[by_stratum] = np.lexsort((rng.random(len(cars)), stratum))
            shuffled = cars.iloc[start].reset_index(drop=True)
            place, _ = cm.exchange(shuffled, traits[list(cm.TRAIT_CLASSES)], stratum, factors, rng, rounds=rounds)
            # All household cars count, as in check 4, so the motorhomes that never move are added again.
            rows.append(dict(rounds=rounds, seed=seed, **ratios(pd.concat([shuffled.iloc[place], fixed]),
                                                                pd.concat([traits, fixed_places]))))
            print(rows[-1], flush=True)
    table = pd.DataFrame(rows)
    table.to_csv(args.output / "repeat_exchange.csv", index=False, lineterminator="\n", float_format="%.5f")
    means, deviations = (getattr(table.drop(columns="seed").groupby("rounds"), name)() for name in ("mean", "std"))
    for ratio in means:
        change = abs(means.loc[80, ratio] / means.loc[40, ratio] - 1)
        print(f"{ratio}: mean {means.loc[40, ratio]:.4f} at 40 and {means.loc[80, ratio]:.4f} at 80 rounds, change {change:.4f} "
              f"(limit {LIMIT}) {'within' if change <= LIMIT else 'OUTSIDE'}; standard deviation between seeds, relative "
              f"{deviations.loc[40, ratio] / means.loc[40, ratio]:.4f} and {deviations.loc[80, ratio] / means.loc[80, ratio]:.4f}")


if __name__ == "__main__":
    main()
