"""Planned against driven times of the car legs of one MATSim iteration (eqasim-bs#772, ADR-0320).

Reads the events and the table <it>.detailed_travel_time_comparison.csv of the last iteration of a run. The driven times come from the
departures and arrivals of the events, so runs with and without the repaired table are compared in the same way: the n-th
car leg of a plan belongs to the n-th drive of the person. Seconds throughout.

A plan of age 0 was routed at the start of this iteration, the others keep the times of an earlier one.

Usage: python planned_against_driven.py <output folder of MATSim> <last iteration> [<label>]
"""
import collections
import csv
import json
import math
import statistics
import sys
import xml.etree.ElementTree as ET

import zstandard


def drives(path):
    departed, finished = {}, collections.defaultdict(list)
    with open(path, "rb") as packed, zstandard.ZstdDecompressor().stream_reader(packed) as file:
        for _, event in ET.iterparse(file):
            if event.tag != "event":
                continue
            if event.get("legMode") == "car":
                person, time = event.get("person"), float(event.get("time"))
                if event.get("type") == "departure":
                    departed[person] = time
                elif event.get("type") == "arrival":
                    finished[person].append(time - departed.pop(person))
            event.clear()
    return finished


def summary(pairs):
    gaps = sorted(drive - plan for plan, drive in pairs)
    return {"car_legs": len(gaps), "median_s": round(statistics.median(gaps), 1), "mean_s": round(statistics.mean(gaps), 1),
            "p10_s": round(gaps[len(gaps) // 10], 1), "p90_s": round(gaps[len(gaps) * 9 // 10], 1),
            "driven_to_planned": round(sum(drive for _, drive in pairs) / sum(plan for plan, _ in pairs), 3)}


def main(folder, iteration, label=""):
    finished, legs = drives(f"{folder}/output_events.xml.zst"), collections.Counter()
    pairs, fresh, without_value, right_drive = [], [], 0, 0
    with open(f"{folder}/ITERS/it.{iteration}/{iteration}.detailed_travel_time_comparison.csv", encoding="utf-8") as file:
        for row in csv.DictReader(file, delimiter=";"):
            if row["mode"] != "car":
                continue
            person, number = row["person_id"], legs[row["person_id"]]
            legs[person] += 1
            in_table = float(row["tracked_travel_time"])
            without_value += math.isnan(in_table)
            if number >= len(finished[person]):
                continue
            pair = float(row["planned_travel_time"]), finished[person][number]
            # Two drives of a day can take the same time, so this is an upper bound for the old table.
            right_drive += in_table == pair[1]
            pairs.append(pair)
            if row["planned_age"] == "0":
                fresh.append(pair)
    count = sum(legs.values())
    print(json.dumps({
        "label": label, "iteration": int(iteration), "car_legs": count,
        "share_without_value_in_the_table": round(without_value / count, 4),
        "share_with_the_time_of_their_own_drive": round(right_drive / count, 4),
        "driven_minus_planned": {"all": summary(pairs), "routed_in_this_iteration": summary(fresh)}}))


if __name__ == "__main__":
    main(*sys.argv[1:])
