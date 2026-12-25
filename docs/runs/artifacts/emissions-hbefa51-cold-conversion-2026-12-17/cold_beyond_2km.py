"""Size the cold-start excess the contrib cuts off beyond 2 km (ADR-0209 B5).

Usage (repository root, standard library only)::

    python cold_beyond_2km.py <hbefa51_2024_cold_triplength_vehcat.csv> <hbefa51_2024_hot_vehcat_urban.csv>
    python cold_beyond_2km.py <hbefa51_2024_cold_triplength_parking_t10_vehcat.csv> <hbefa51_2024_hot_vehcat_urban.csv>

The contrib applies the 1-2km cold factor to every trip of 2 km or more. The trip-length export
holds the patterns 211-215 (average temperature, average parking time, trip length 0-1, 1-2, 2-3,
3-4 and >20 km); the second export holds two parking classes at +10 degrees. The >20 km value is taken as
the full excess of a start. Per vehicle category, pollutant and ambient condition (temperature and
parking class, the pattern without its trip length) this prints:

* captured = EF(1-2km) / EF(>20km), the share of the full excess the contrib keeps;
* missing = EF(>20km) - EF(1-2km) in the export's unit per start (an upper bound for trips < 20 km);
* hot = the PLAIN mean of the hot factor over the urban traffic situations of the hot export (not
  weighted by vehicle-km: a rough scale only);
* missing_share_<L>km = missing / (hot * L + EF(>20km)), the missing part of a trip of L km. The
  lengths 5, 10 and 20 km are illustrative, not model values.
"""
import csv
import itertools
import json
import sys
from collections import defaultdict
from pathlib import Path

cold_path, hot_path = Path(sys.argv[1]), Path(sys.argv[2])
POLLUTANTS = ("NOx", "NO2", "CO", "HC", "Benzene", "CH4", "PM2.5-ex", "PN23-ex", "CO2(rep)")
LENGTHS_KM = (5, 10, 20)

cold = {}   # (category, pollutant, condition, trip length); the condition keeps the parking classes apart
with cold_path.open(newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle):
        condition, length = row["Ambient cond. pattern"].rsplit(",", 1)
        key = (row["Vehicle category"], row["Pollutant"], condition, length)
        if key in cold:
            raise ValueError(f"{cold_path.name}: second row for {key}")
        cold[key] = float(row["EFA"])
hot = defaultdict(list)
with hot_path.open(newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle):
        hot[(row["Vehicle category"], row["Pollutant"])].append(float(row["EFA"]))

result = {}
for category in sorted({key[0] for key in cold}):
    for pollutant, condition in itertools.product(POLLUTANTS, sorted({key[2] for key in cold})):
        if (category, pollutant, condition, ">20km") not in cold:
            continue
        full, short = (cold[(category, pollutant, condition, length)] for length in (">20km", "1-2km"))
        values = hot[(category, pollutant)]
        hot_mean = sum(values) / len(values)
        missing = full - short
        result[f"{category} | {pollutant} | {condition}"] = {
            "captured": short / full if full else None,
            "missing_per_start": missing,
            "hot_plain_mean_per_km": hot_mean,
            **{f"missing_share_{length}km": missing / (hot_mean * length + full) for length in LENGTHS_KM},
        }
print(json.dumps(result, indent=1))
