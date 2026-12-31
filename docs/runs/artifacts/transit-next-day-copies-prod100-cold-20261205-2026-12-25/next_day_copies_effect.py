"""TS02 and TS04 of prod100_cold_20261205 with and without the next-day departure copies (schedule side only).

Passenger-km per mode are those of run manifest indicators-ts06-ts04-prod100-cold-20261205-2026-12-18; the
events are not read again. Usage: python next_day_copies_effect.py <repo> <matsim_output> <out.json>
"""
import json
import sys

import pandas as pd

sys.path.insert(0, sys.argv[1])
from braunschweig.indicators import archive_tables as tables  # noqa: E402
from braunschweig.indicators import traffic, traffic_events  # noqa: E402

PASSENGER_KM = {"bus": 2708786.1434704787, "rail": 2498691.262363996, "tram": 242196.42381526143}

archive = sys.argv[2]
links = pd.read_csv(f"{archive}/output_links.csv.gz", sep=";", usecols=["link", "length"], dtype={"link": str})
lengths = links.set_index("link")["length"].astype(float)
vehicles = tables.read_transit_vehicles(archive)
result = {}
split = tables._split_next_day_copies
for label, rule in (("with_copies", lambda departures: (departures, [])), ("without_copies", split)):
    tables._split_next_day_copies = rule
    schedule = tables.read_transit_schedule(archive)
    offered = traffic_events.offered_capacity_km(schedule, vehicles, lengths).set_index("transit_mode")
    result[label] = {
        "departures": int(schedule["routes"]["n_departures"].sum()), "copies_left_out": schedule["next_day_copies"],
        "ts02_vehicle_km": {row["qualifier"]: row["value"] for row in traffic.transit_vehicle_km(schedule, links)},
        "capacity_km": offered["capacity_km"].to_dict(),
        "ts04_percent": {mode: 100.0 * km / offered["capacity_km"][mode] for mode, km in PASSENGER_KM.items()},
    }
with open(sys.argv[3], "w", encoding="utf-8") as handle:
    json.dump(result, handle, indent=2, sort_keys=True)
print(json.dumps(result, indent=1))
