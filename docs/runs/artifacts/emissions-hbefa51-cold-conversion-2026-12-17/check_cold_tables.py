"""Check the converted HBEFA 5.1 cold tables (run manifest emissions-hbefa51-cold-conversion-2026-12-17).

Usage (repository root, standard library only)::

    python check_cold_tables.py <cold vehicle-category export> <folder with the four converted tables>

1. average table against HBEFA's own vehicle-category export: joined on (vehicle category, component,
   ambient pattern); relative difference |ours - HBEFA| / |HBEFA|, the absolute own value where HBEFA is 0;
2. the key index of all four tables, read by the replay of the contrib parser, with its duplicate check;
3. sign of the factors and of the second event the contrib derives, (1-2km) - (0-1km), in both tables.
"""
import csv
import json
import sys
from pathlib import Path

from braunschweig.emissions import hbefa51, table_keys

export, folder = Path(sys.argv[1]), Path(sys.argv[2])
NAMES = {
    "cold_average": "EFA_ColdStart_vehcat_hbefa51_2024_average.csv",
    "cold_detailed": "EFA_ColdStart_subsegm_hbefa51_2024_detailed.csv",
    "warm_average": "EFA_HOT_vehcat_hbefa51_2024_average.csv",
    "warm_detailed": "EFA_HOT_subsegm_hbefa51_2024_detailed.csv",
}
PATHS = {kind: folder / name for kind, name in NAMES.items()}


def rows(path, delimiter=";"):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter=delimiter))


result = {}
pollutants = hbefa51.load_pollutants()
own = {(r["VehCat"], r["Component"], r["AmbientCondPattern"]): float(r["EFA_weighted"]) for r in rows(PATHS["cold_average"])}
hbefa = {(r["Vehicle category"], pollutants[r["Pollutant"]], r["Ambient cond. pattern"]): float(r["EFA"])
         for r in rows(export, ",") if r["Pollutant"] in pollutants}
differences = {key: abs(own[key] - value) / abs(value) if value else abs(own[key])
               for key, value in hbefa.items() if key in own}
worst = max(differences, key=differences.get)
result["vehicle_category_export"] = {
    "joined": len(differences), "only_ours": len(own.keys() - hbefa.keys()), "only_hbefa": len(hbefa.keys() - own.keys()),
    "max_relative_difference": differences[worst], "at": worst}

index = table_keys.read_table_keys(PATHS)
table_keys.check_table_keys(index)
result["keys"] = {kind: {"rows": entry["data_rows"], "duplicates": entry["duplicate_rows"],
                         "components": len(entry["components"])} for kind, entry in index.items()}

for kind, value_column in (("cold_average", "EFA_weighted"), ("cold_detailed", "EFA")):
    table = {}
    for r in rows(PATHS[kind]):
        _, parking, distance = r["AmbientCondPattern"].split(",")
        key = (r["VehCat"], r.get("Technology"), r.get("EmConcept"), r.get("SizeClasse"), r["Component"], parking)
        table.setdefault(key, {})[distance] = float(r[value_column])
    negative = [key for key, pair in table.items() if min(pair.values()) < 0]
    negative_second = [key for key, pair in table.items() if pair["1-2km"] < pair["0-1km"]]
    result[f"signs_{kind}"] = {
        "pairs": len(table), "negative_factor": len(negative), "negative_second_event": len(negative_second),
        "negative_factor_components": sorted({key[4] for key in negative}),
        "negative_second_event_components": sorted({key[4] for key in negative_second}),
        "negative_concepts": sorted({str(key[2]) for key in negative + negative_second})}
print(json.dumps(result, indent=1, ensure_ascii=True))
