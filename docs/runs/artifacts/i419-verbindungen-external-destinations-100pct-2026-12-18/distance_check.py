"""Distance-matching follow-up of the VerBindungen external-destination run (#419).

Compares, for workers with an external (EXT) workplace, the donor commute distance with the assigned
straight-line home-work distance in the OFF and the ON arm (pre-registered in the run manifest
``docs/runs/i419-verbindungen-external-destinations-100pct-2026-12-18.yml``). Writes aggregates only.

    python distance_check.py --off OFF.p --on ON.p --homes HOMES.p --persons PERSONS.p \
        --distance COMMUTE_DISTANCE.p --out distance.json
"""

import argparse
import json
import pickle

import numpy as np
import pandas as pd

MAX_SPEARMAN_DROP = 0.05       # pre-registered, ASSUMPTION
MAX_MEDIAN_DEVIATION_RATIO = 1.10  # pre-registered, ASSUMPTION


def load(path):
    with open(path, "rb") as handle:
        return pickle.load(handle)


def arm(work, home_xy, donor):
    """Per external worker: donor and assigned straight-line distance in metres."""
    external = work.loc[work.commune_id.astype(str).str.startswith("EXT")].set_index("person_id").sort_index()
    frame = pd.DataFrame({"x": external.geometry.x, "y": external.geometry.y}, index=external.index)
    frame = frame.join(home_xy, how="left").join(donor, how="left")
    if frame[["hx", "hy"]].isna().any().any():
        raise ValueError("External worker without a home location")
    frame["assigned_m"] = np.hypot(frame.x - frame.hx, frame.y - frame.hy)
    return frame


def measures(frame):
    finite = frame.loc[np.isfinite(frame.commute_distance)]
    deviation_km = (finite.assigned_m - finite.commute_distance).abs() / 1000.0
    return {"external_workers": int(len(frame)), "with_donor_distance": int(len(finite)),
            "spearman": float(finite.assigned_m.rank().corr(finite.commute_distance.rank())),
            "median_abs_deviation_km": float(deviation_km.median()),
            "p90_abs_deviation_km": float(deviation_km.quantile(0.9)),
            "median_assigned_km": float(finite.assigned_m.median() / 1000.0),
            "median_donor_km": float(finite.commute_distance.median() / 1000.0)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("off", "on", "homes", "persons", "distance", "out"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    homes = load(args.homes).set_index("household_id")
    persons = load(args.persons).set_index("person_id")
    household = persons.household_id
    home_xy = pd.DataFrame({"hx": homes.geometry.x.reindex(household.to_numpy()).to_numpy(),
                            "hy": homes.geometry.y.reindex(household.to_numpy()).to_numpy()},
                           index=household.index)
    donor = load(args.distance)["work"].drop_duplicates("person_id").set_index("person_id").commute_distance
    off = measures(arm(load(args.off)[0], home_xy, donor))
    on = measures(arm(load(args.on)[0], home_xy, donor))
    checks = {"spearman_drop_le_0_05": off["spearman"] - on["spearman"] <= MAX_SPEARMAN_DROP,
              "median_deviation_ratio_le_1_10":
                  on["median_abs_deviation_km"] / off["median_abs_deviation_km"] <= MAX_MEDIAN_DEVIATION_RATIO}
    result = {"off": off, "on": on, "checks": checks, "keeps_distance_matching": all(checks.values())}
    with open(args.out, "w") as handle:
        json.dump(result, handle, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
