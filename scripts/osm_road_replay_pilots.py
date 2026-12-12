"""Measure the two pilot approaches and eight storage sites at every clock hour.

Run as python -m scripts.osm_road_replay_pilots. Inputs are evaluation-only. Unchanged
directed IDs are required for fixed-plan arms; report reidentified links in the routed run.
"""

import argparse
import csv
import gzip
import math
from collections import defaultdict
from pathlib import Path

from scripts.audit_osm_road_replay_routes import elements
from scripts.osm_road_replay_events import event_attributes


def summarize(events, sites, approaches, end_s):
    hours = defaultdict(lambda: dict(completed_entries=0, elapsed_s=0, exits=0, occupancy_s=0,
                                     through_occupancy_s=0, peak_vehicles=0))
    turns = defaultdict(lambda: dict(turns=0, long_gaps=0))
    active, leaving, last_exit = {}, {}, {}
    presence = defaultdict(int)
    last_change = {}

    def integrate(link, start, end, through):
        while start < end:
            hour = int(start // 3600)
            boundary = min(end, (hour + 1) * 3600)
            bucket = hours[link, hour]
            bucket["occupancy_s"] += boundary - start
            if through:
                bucket["through_occupancy_s"] += boundary - start
            start = boundary

    def change_presence(link, time, delta):
        # A nonempty link may cross an hour boundary without an event in that hour.
        previous = last_change.get(link, time)
        if time > previous and presence[link]:
            for hour in range(int(previous // 3600), math.ceil(time / 3600)):
                bucket = hours[link, hour]
                bucket["peak_vehicles"] = max(bucket["peak_vehicles"], presence[link])
        presence[link] += delta
        last_change[link] = time

    for event in events:
        kind = event["type"]
        link = event.get("link")
        if kind not in {"entered link", "left link", "vehicle enters traffic", "vehicle leaves traffic"}:
            continue
        vehicle = event["vehicle"]
        if kind == "entered link" and vehicle in leaving:
            source, departure, gap = leaving.pop(vehicle)
            if departure != float(event["time"]):
                raise ValueError(f"Unpaired turn for {vehicle} at {departure}")
            pair = turns[source, link, int(departure // 3600)]
            pair["turns"] += 1
            pair["long_gaps"] += int(gap >= 10)
        if link not in sites:
            continue
        time = float(event["time"])
        if kind in {"entered link", "vehicle enters traffic"}:
            if vehicle in active:
                raise ValueError(f"Duplicate monitored entry for {vehicle} at {time}")
            active[vehicle] = link, time, kind == "entered link"
            change_presence(link, time, 1)
            continue
        source, entry, through = active.pop(vehicle)
        if source != link or time < entry:
            raise ValueError(f"Unpaired monitored exit for {vehicle} at {time}")
        integrate(link, entry, time, through)
        change_presence(link, time, -1)
        bucket = hours[link, int(entry // 3600)]
        bucket["completed_entries"] += 1
        bucket["elapsed_s"] += time - entry
        hours[link, int(time // 3600)]["exits"] += 1
        if link in approaches:
            gap = time - last_exit.get(link, time)
            last_exit[link] = time
            if kind == "left link":
                leaving[vehicle] = link, time, gap
    if leaving:
        raise ValueError(f"{len(leaving)} movements without receiving link")
    for link, entry, through in active.values():
        if end_s < entry:
            raise ValueError("QSim horizon precedes an open traversal")
        integrate(link, entry, end_s, through)
    for link in {v[0] for v in active.values()}:
        change_presence(link, end_s, 0)
    return hours, turns


def locations(register, archive, candidate):
    with register.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    pilots = [row for row in rows if row["screen"] == "turn_consecutive_hours"
              and row["osm_way"] in {"332527823", "166234564"}]
    storage = [row for row in rows if row["screen"] == "excess_occupancy"]
    if len(pilots) != 2 or len(storage) != 8:
        raise ValueError("Expected the two pilot approaches and eight archived storage cases")
    primary = {row["run_link"]: row["osm_way"] for row in pilots + storage}
    approaches = {row["run_link"] for row in pilots}
    receivers = {row[key] for row in pilots for key in ("slow_successor", "comparison_successor")}

    def signature(e):
        return (e.attrib["from"], e.attrib["to"], e.findtext("attributes/attribute[@name='osm:way:id']"))

    baseline = {e.attrib["id"]: signature(e) for e in elements(archive, "link")}
    if any(baseline[link][2] != way for link, way in primary.items()):
        raise ValueError("Register does not match the archived directed network")
    upstream_nodes = {baseline[link][0] for link in primary}
    watched = primary.keys() | receivers | {link for link, (_, to, _) in baseline.items() if to in upstream_nodes}
    sites = {}
    for e in elements(candidate, "link"):
        link = e.attrib["id"]
        if link in watched:
            if signature(e) != baseline[link]:
                raise ValueError(f"Changed directed identity for watched link {link}")
            length = float(e.attrib["length"])
            sites[link] = length / float(e.attrib["freespeed"]), length * float(e.attrib["permlanes"]) / 7.5
    if missing := watched - sites.keys():
        raise ValueError(f"Unmatched watched links: {sorted(missing)}")
    return sites, approaches, pilots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("register", "archived_network", "output_directory", "new_results_directory"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--end-s", type=int, required=True, help="effective QSim horizon in seconds")
    args = parser.parse_args()
    sites, approaches, pilots = locations(args.register, args.archived_network,
                                         args.output_directory / "output_network.xml.gz")
    with gzip.open(args.output_directory / "output_events.xml.gz", "rb") as stream:
        hours, turns = summarize(event_attributes(stream), sites, approaches, args.end_s)
    results = args.new_results_directory
    results.mkdir(parents=True, exist_ok=False)
    with (results / "link_hours.csv").open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(("link", "hour", "completed_entries", "exits", "mean_delay_s", "geometric_spaces",
                         "mean_vehicles", "through_mean_vehicles", "peak_vehicles"))
        for link, (free_s, spaces) in sorted(sites.items()):
            for h in range((args.end_s + 3599) // 3600):
                b = hours[link, h]
                count = b["completed_entries"]
                writer.writerow((link, h, count, b["exits"], b["elapsed_s"] / count - free_s if count else "",
                                 spaces, b["occupancy_s"] / 3600, b["through_occupancy_s"] / 3600,
                                 b["peak_vehicles"]))
    with (results / "movements.csv").open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(("from_link", "to_link", "hour", "turns", "long_gaps"))
        for row in pilots:
            for key in ("slow_successor", "comparison_successor"):
                for h in range((args.end_s + 3599) // 3600):
                    pair = turns[row["run_link"], row[key], h]
                    writer.writerow((row["run_link"], row[key], h, pair["turns"], pair["long_gaps"]))


if __name__ == "__main__":
    main()
