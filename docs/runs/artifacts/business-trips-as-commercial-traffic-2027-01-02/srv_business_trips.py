"""What the same rule (ADR-0316, business trips between two stays at work) would change in SrV 2023.

Writes aggregates only. Start and destination purposes are reported in SrV (E_START_ZWECK, V_ZWECK; 1 own workplace,
2 other place of work), so the rule needs no reading of the sequence.

    python srv_business_trips.py --raw <srv2023_raw> --out-dir <folder>
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.getcwd())

from braunschweig.calibration.business_trips import business_trip_between_work_stays  # noqa: E402
from braunschweig.calibration.work_time_classes import classify_persons, stays_from_srv  # noqa: E402

PERSON = ["HHNR", "PNR"]
WORK, BUSINESS = [1, 2], 2
CLASSES = {"trips_0": (0, 0), "trips_1_2": (1, 2), "trips_3_4": (3, 4), "trips_5plus": (5, 999)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    options = dict(sep=";", decimal=",", encoding="cp1252", low_memory=False)
    trips = pd.read_csv(args.raw / "SrV2023_Wege.csv", usecols=PERSON + [
        "WNR", "V_ZWECK", "E_START_ZWECK", "E_BEGINN", "E_ANKUNFT", "E_WEG_GUELTIG", "E_HVM_5", "GEWICHT_W_ZENSUS"], **options)
    persons = pd.read_csv(args.raw / "SrV2023_Personen.csv", usecols=PERSON + ["E_ANZ_WEGE", "GEWICHT_P_ZENSUS"], **options)
    trips = trips.sort_values(PERSON + ["WNR"]).reset_index(drop=True)
    at_work = trips["V_ZWECK"].isin(WORK) & trips["E_START_ZWECK"].isin(WORK)
    dropped = business_trip_between_work_stays(trips["E_START_ZWECK"], trips["V_ZWECK"])
    # One stay at work: the trip that opened it and the dropped ones behind it; it is at the own workplace if any is.
    stay = (~dropped).cumsum()
    own = trips["V_ZWECK"].eq(1).groupby(stay).transform("any") & trips["V_ZWECK"].isin(WORK)
    after = trips.assign(V_ZWECK=trips["V_ZWECK"].mask(own, 1))[~dropped]
    previous = after.groupby(PERSON)["V_ZWECK"].shift(1)
    after = after.assign(E_START_ZWECK=after["E_START_ZWECK"].mask(after["E_START_ZWECK"].eq(BUSINESS) & previous.eq(1), 1),
                         WNR=after.groupby(PERSON).cumcount() + 1)
    weight, rows = trips["GEWICHT_W_ZENSUS"], []
    for name, chosen in (("trips_to_another_place_of_work", trips["V_ZWECK"].eq(BUSINESS)),
                         ("trips_between_two_stays_at_work", at_work), ("trips_dropped_by_the_rule", dropped)):
        rows.append((name, int(chosen.sum()), weight[chosen].sum() / weight.sum(), None))
    for name, purposes in (("trips_to_work_or_business", WORK), ("trips_home", [19])):
        rows.append((name, int(trips["V_ZWECK"].isin(purposes).sum()), *[
            t.loc[t["V_ZWECK"].isin(purposes), "GEWICHT_W_ZENSUS"].sum() / t["GEWICHT_W_ZENSUS"].sum() for t in (trips, after)]))
    for mode in sorted(trips["E_HVM_5"].unique()):
        shares = [t.loc[t["E_HVM_5"].eq(mode), "GEWICHT_W_ZENSUS"].sum() / t["GEWICHT_W_ZENSUS"].sum() for t in (trips, after)]
        rows.append((f"mode_share_E_HVM_5_{mode}", int(trips["E_HVM_5"].eq(mode).sum()), *shares))
    removed = trips[dropped].groupby(PERSON).size().rename("removed").reset_index()
    valid = persons.merge(removed, on=PERSON, how="left").fillna({"removed": 0})
    valid = valid[valid["E_ANZ_WEGE"].ge(0) & valid["GEWICHT_P_ZENSUS"].ge(0)]
    for name, bounds in CLASSES.items():
        classes = [count.between(*bounds) for count in (valid["E_ANZ_WEGE"], valid["E_ANZ_WEGE"] - valid["removed"])]
        rows.append((f"persons_{name}", int(classes[0].sum()),
                     *[valid.loc[c, "GEWICHT_P_ZENSUS"].sum() / valid["GEWICHT_P_ZENSUS"].sum() for c in classes]))
    classified = [valid.merge(classify_persons(stays_from_srv(t), PERSON), on=PERSON, how="left")["work_time_class"]
                  for t in (trips, after)]
    for name in ("early", "late", "evening", "other"):
        rows.append((f"persons_work_time_class_{name}", int(classified[0].eq(name).sum()),
                     *[valid["GEWICHT_P_ZENSUS"].to_numpy()[c.eq(name)].sum() / valid["GEWICHT_P_ZENSUS"].sum() for c in classified]))
    table = pd.DataFrame(rows, columns=["measure", "n_unweighted", "share_as_delivered", "share_with_the_rule"])
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with (args.out_dir / "srv_business_trips.csv").open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("# Source: SrV 2023 Braunschweig and RGB, all delivered municipalities (local raw delivery); aggregates only.\n")
        handle.write("# Trips weighted with GEWICHT_W_ZENSUS, persons (valid E_ANZ_WEGE) with GEWICHT_P_ZENSUS.\n")
        table.round(5).to_csv(handle, index=False, lineterminator="\n")
    print(table.to_string())


if __name__ == "__main__":
    main()
