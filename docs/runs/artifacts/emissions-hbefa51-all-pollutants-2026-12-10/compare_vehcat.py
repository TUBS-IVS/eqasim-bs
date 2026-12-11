"""Compare own vehicle-category averages with HBEFA's vehcat export (run manifest emissions-hbefa51-all-pollutants-2026-12-10).

Usage: python compare_vehcat.py <hbefa51 vehcat export.csv> <folder with the converted *average.csv>
Join key: (vehicle category, contrib component, traffic situation). Relative difference |own - hbefa| / |hbefa|;
where the HBEFA factor is 0 the absolute own value is taken instead. Standard library + braunschweig only.
"""
import collections
import csv
import glob
import sys

from braunschweig.emissions import hbefa51

pollutants = hbefa51.load_pollutants()
own = {}
with open(glob.glob(sys.argv[2] + "/*average.csv")[0], newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle, delimiter=";"):
        own[(row["VehCat"], row["Component"], row["TrafficSit"])] = (float(row["EFA_weighted"]), float(row["V_weighted"]))

rows = matched = missing = 0
worst = collections.defaultdict(lambda: (0.0, None))
worst_speed = 0.0
with open(sys.argv[1], encoding="utf-8", errors="replace", newline="") as handle:
    for row in csv.DictReader(handle):
        rows += 1
        if row["Pollutant"] not in pollutants:
            continue
        key = (row["Vehicle category"], pollutants[row["Pollutant"]], row["Traffic situation"])
        if key not in own:
            missing += 1
            continue
        matched += 1
        efa, speed = float(row["EFA"]), float(row["v"])
        own_efa, own_speed = own[key]
        relative = abs(own_efa - efa) / abs(efa) if efa else abs(own_efa)
        if relative > worst[key[1]][0]:
            worst[key[1]] = (relative, (key, efa, own_efa))
        worst_speed = max(worst_speed, abs(own_speed - speed))
print("rows", rows, "matched", matched, "not in own", missing, "own total", len(own))
print("max abs v diff", worst_speed)
for component, (relative, example) in sorted(worst.items(), key=lambda item: -item[1][0]):
    print(f"{component:20s} max rel {relative:.3e}  {example}")
