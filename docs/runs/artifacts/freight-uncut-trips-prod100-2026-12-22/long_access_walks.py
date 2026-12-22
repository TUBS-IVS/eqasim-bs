"""Planned access and egress walks of the freight agents in a MATSim output, split by the trips the stage removes.

Usage: python long_access_walks.py <matsim_output dir> <stuck_agents.csv> <freight_trips_report.json>
"""
import csv
import gzip
import json
import re
import sys

output_dir, stuck_path, report_path = sys.argv[1:4]
removed = set(json.load(open(report_path))["uncut_person_ids"])
stuck = {row["person"] for row in csv.DictReader(open(stuck_path), delimiter=";") if row["subpopulation"] == "freight"}
longest_m, longest_h, person, selected = {}, {}, None, False
with gzip.open(output_dir + "/output_plans.xml.gz", "rt") as plans:
    for line in plans:
        if "<person id=" in line:
            person = line.split('"')[1]
        if not (person or "").startswith("freight_"):
            continue
        if "<plan " in line:
            selected = 'selected="yes"' in line
        if selected and '<route type="generic"' in line:
            distance_m = float(re.search(r'distance="([^"]+)"', line)[1])
            hours, minutes, seconds = (int(part) for part in re.search(r'trav_time="([^"]+)"', line)[1].split(":"))
            longest_m[person] = max(distance_m, longest_m.get(person, 0.0))
            longest_h[person] = max(hours + minutes / 60 + seconds / 3600, longest_h.get(person, 0.0))
over_1km = {p for p, d in longest_m.items() if d > 1000}
print(json.dumps({
    "freight_agents": len(longest_m),
    "stuck_freight_agents": len(stuck), "stuck_and_removed": len(stuck & removed),
    "stuck_longest_walk_km_min": round(min(longest_m[p] for p in stuck) / 1000, 1),
    "stuck_longest_walk_km_max": round(max(longest_m[p] for p in stuck) / 1000, 1),
    "stuck_longest_walk_h_min": round(min(longest_h[p] for p in stuck), 1),
    "stuck_longest_walk_h_max": round(max(longest_h[p] for p in stuck), 1),
    "agents_with_walk_over_1km": len(over_1km), "walk_over_1km_and_removed": len(over_1km & removed),
    "longest_walk_km_removed": round(max(longest_m[p] for p in removed) / 1000, 1),
    "longest_walk_km_kept": round(max(d for p, d in longest_m.items() if p not in removed) / 1000, 2),
}, indent=2))
