"""Compare the technology-average rows of a converted detailed table with HBEFA's own technology export.

Usage (repository root, standard library only)::

    python compare_technology.py <HBEFA 5.1 export, fleet aggregation "technology"> <converted detailed table>

The export is the same query as the sub-segment export the table was converted from, at fleet
aggregation level technology (warm: hbefa51_2024_hot_technology_urban.csv, cold:
hbefa51_2024_cold_technology.csv, both written by the owner's auto-clicker on 2026-12-18). Join key
(technology, contrib component, traffic situation or ambient pattern) over the passenger-car rows of
both; relative difference |ours - HBEFA| / |HBEFA|, the absolute own value where HBEFA is 0. Prints
one JSON object per technology: values compared, largest EFA and speed difference, own rows without
an HBEFA row.
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from braunschweig.emissions import hbefa51

export, table = Path(sys.argv[1]), Path(sys.argv[2])
pollutants = hbefa51.load_pollutants()


def relative(own: float, reference: float) -> float:
    return abs(own - reference) / abs(reference) if reference else abs(own)


reference = {}
with export.open(newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle):
        if row["Vehicle category"] != "pass. car" or row["Pollutant"] not in pollutants:
            continue
        situation = row.get("Traffic situation") or row["Ambient cond. pattern"]
        reference[(row["Technology"], pollutants[row["Pollutant"]], situation)] = (float(row["EFA"]), float(row["v"]))

summary = defaultdict(lambda: {"compared": 0, "efa_max_relative": 0.0, "v_max_relative": 0.0, "without_hbefa_row": 0})
with table.open(newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle, delimiter=";"):
        if (row["SizeClasse"], row["EmConcept"]) != ("average", "average"):
            continue
        situation = row.get("TrafficSit") or row["AmbientCondPattern"]
        entry = summary[row["Technology"]]
        found = reference.get((row["Technology"], row["Component"], situation))
        if found is None:
            entry["without_hbefa_row"] += 1
            continue
        entry["compared"] += 1
        entry["efa_max_relative"] = max(entry["efa_max_relative"], relative(float(row["EFA"]), found[0]))
        if "V" in row:
            entry["v_max_relative"] = max(entry["v_max_relative"], relative(float(row["V"]), found[1]))
print(json.dumps({"hbefa_technologies": sorted({key[0] for key in reference}), "ours": summary}, indent=1))
