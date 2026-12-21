"""#688: compare the two runs of the first real emissions calculation (StopAndGoFraction, AverageSpeed).

Read-only. For both methods reads <work>/<method>/stages/braunschweig.emissions.summary/
emissions_summary_report.json and <work>/<method>/stages/braunschweig.emissions.events/
emissions_per_vehicle_type.csv, and (optional) the cordon cold-start estimate JSON. Writes one JSON
with, per pollutant: total of each method, the relative difference AverageSpeed vs StopAndGoFraction,
g per vehicle-km, after-24:00 share; the heavy_truck part of each total; the estimated cordon cold
start as a share of the heavy_truck and car totals. Model output only, compared to no reference.

Usage: compare_methods.py <work dir> <out json> [<cordon estimate json>]
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

METHODS = ("StopAndGoFraction", "AverageSpeed")
# Cordon estimate: vehcat names of the HBEFA table -> how the vehicle types are grouped here.
HEAVY_TRUCK_TYPE = "heavy_truck"


def normalized(name: str) -> str:
    """Pollutant name without case and punctuation: HBEFA 'CO2(total)' and the tool's 'CO2_TOTAL' meet."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


def per_type_kg(path: Path) -> dict:
    """{pollutant: {"heavy_truck": kg, "other": kg}} from the tool's per-vehicle-type file (g)."""
    out: dict = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            part = "heavy_truck" if row["vehicleType"] == HEAVY_TRUCK_TYPE else "other"
            entry = out.setdefault(row["pollutant"], {"heavy_truck": 0.0, "other": 0.0})
            entry[part] += float(row["value"]) / 1000.0
    return out


def main() -> None:
    work, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    cordon = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else None
    reports, by_type = {}, {}
    for method in METHODS:
        stages = work / method / "stages"
        reports[method] = json.loads((stages / "braunschweig.emissions.summary" / "emissions_summary_report.json")
                                     .read_text(encoding="utf-8"))
        by_type[method] = per_type_kg(stages / "braunschweig.emissions.events" / "emissions_per_vehicle_type.csv")
    s0, s1 = (reports[m]["summary"] for m in METHODS)
    pollutants = {}
    for pollutant, a in s0["pollutants"].items():
        b = s1["pollutants"].get(pollutant)
        if b is None:
            continue
        entry = {
            "unit_total": a["unit_total"],
            "total": {METHODS[0]: a["total_kg"], METHODS[1]: b["total_kg"]},
            "relative_difference_averagespeed_vs_stopandgo":
                (b["total_kg"] - a["total_kg"]) / a["total_kg"] if a["total_kg"] else None,
            "per_vehicle_km": {METHODS[0]: a["gram_per_vehicle_km"], METHODS[1]: b["gram_per_vehicle_km"]},
            "after_24h_share": {METHODS[0]: a["after_24h_share"], METHODS[1]: b["after_24h_share"]},
            "heavy_truck_total": {m: by_type[m].get(pollutant, {}).get("heavy_truck") for m in METHODS},
            "other_total": {m: by_type[m].get(pollutant, {}).get("other") for m in METHODS},
        }
        if cordon:
            est = {normalized(k): v for k, v in cordon["estimated_cold_start_kg_by_component"].items()}
            est = est.get(normalized(pollutant), {})
            hgv, car = est.get("HGV"), est.get("pass. car")
            entry["cordon_cold_estimate"] = {"heavy_truck": hgv, "car": car}
            entry["cordon_cold_share_of_heavy_truck_total"] = {
                m: (hgv / entry["heavy_truck_total"][m]) if hgv is not None and entry["heavy_truck_total"][m] else None
                for m in METHODS}
            entry["cordon_cold_share_of_other_total"] = {
                m: (car / entry["other_total"][m]) if car is not None and entry["other_total"][m] else None
                for m in METHODS}
        pollutants[pollutant] = entry
    result = {
        "classification": "model output of two computation methods; compared to each other, not to a reference",
        "methods": list(METHODS),
        "fallback_vehicle_km_share": {m: reports[m]["summary"]["fallback_vehicle_km_share"] for m in METHODS},
        "average_table_by_choice_vehicle_km_share":
            {m: reports[m]["summary"]["average_table_by_choice_vehicle_km_share"] for m in METHODS},
        "emitting_vehicle_km_scaled": {m: reports[m]["summary"]["emitting_vehicle_km_scaled"] for m in METHODS},
        "unknown_vehicle_km_sample": {m: reports[m]["summary"]["unknown_vehicle_km_sample"] for m in METHODS},
        "types_driving_without_emissions":
            {m: reports[m]["summary"]["types_driving_without_emissions"] for m in METHODS},
        "hbefa_tables": {m: reports[m]["hbefa_tables"] for m in METHODS},
        "pollutants": pollutants,
    }
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(f"{'pollutant':14s} {'unit':18s} {'SaG':>14s} {'AvgSpd':>14s} {'diff':>7s} "
          f"{'SaG/vkm':>9s} {'AS/vkm':>9s} {'>24h':>6s} {'HGV share':>9s} {'cordon/HGV':>10s}")
    for p, e in pollutants.items():
        t0, t1 = e["total"][METHODS[0]], e["total"][METHODS[1]]
        d = e["relative_difference_averagespeed_vs_stopandgo"]
        hgv = e["heavy_truck_total"][METHODS[0]]
        cs = (e.get("cordon_cold_share_of_heavy_truck_total") or {}).get(METHODS[0])
        print(f"{p:14s} {e['unit_total']:18s} {t0:14.1f} {t1:14.1f} {(d or 0) * 100:6.1f}% "
              f"{e['per_vehicle_km'][METHODS[0]]:9.4f} {e['per_vehicle_km'][METHODS[1]]:9.4f} "
              f"{(e['after_24h_share'][METHODS[0]] or 0.0) * 100:5.2f}% "
              f"{(hgv / t0 * 100 if hgv and t0 else 0):8.1f}% {(cs or 0) * 100:9.1f}%")
    print(json.dumps({k: v for k, v in result.items() if k not in ("pollutants", "hbefa_tables")}, indent=2))


if __name__ == "__main__":
    main()
