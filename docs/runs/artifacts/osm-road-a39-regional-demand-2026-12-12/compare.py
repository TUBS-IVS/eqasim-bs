"""Compare the same trips by scheduled boundary time and fixed onward movement."""
import argparse
import csv
import gzip
import json
from pathlib import Path
from statistics import mean

from scripts.osm_road_replay_events import event_attributes


def cohort(demand):
    selected = {}
    with gzip.open(demand / "trips.csv.gz", "rt") as source:
        for i, trip in enumerate(csv.DictReader(source)):
            start = int(trip["departure_s"])
            links = trip["archive_links"].split()
            if 7 * 3600 <= start < 9 * 3600 and "347" in links[1:-1]:
                successor = links[links.index("347") + 1]
                selected[str(i)] = (successor, start, f'{i}:{trip["mode"]}')
    return selected


def compare(run, approach, selected):
    vehicles = {v: p for p, (_, _, v) in selected.items()}
    entry, elapsed, durations = {}, {}, {}
    with gzip.open(run / "control/output_events.xml.gz", "rb") as stream:
        for e in event_attributes(stream):
            kind, link = e["type"], e.get("link")
            pid = vehicles.get(e.get("vehicle"))
            if pid is not None and link == approach:
                if kind == "entered link":
                    entry[pid] = float(e["time"])
                elif kind == "left link":
                    elapsed[pid] = float(e["time"]) - entry.pop(pid)
            pid = e.get("person")
            if pid in selected and kind == "arrival":
                durations[pid] = float(e["time"]) - selected[pid][1]
    if not run.name.startswith("stress-") and (set(elapsed) != set(selected) or set(durations) != set(selected)):
        raise ValueError(f"Incomplete cohort in {run.name}")
    rows = []
    for successor in sorted({s for s, _, _ in selected.values()}):
        group = [p for p, (s, _, _) in selected.items() if s == successor]
        traversals = [elapsed[p] for p in group if p in elapsed]
        arrivals = [durations[p] for p in group if p in durations]
        rows.append(dict(run=run.name, archive_successor=successor, vehicles=len(group),
                         traversed=len(traversals), arrived=len(arrivals),
                         mean_approach_s=round(mean(traversals), 2) if traversals else None,
                         mean_completed_local_trip_s=round(mean(arrivals), 2) if arrivals else None))
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("demand", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("runs", type=Path, nargs="+")
    args = p.parse_args()
    selected = cohort(args.demand)
    bindings = json.loads((args.demand / "links.json").read_text())
    rows = []
    for run in args.runs:
        mode = "off" if run.name == "qsim-off" else "on"
        rows.extend(compare(run, bindings["347"][mode], selected))
    with args.output.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
