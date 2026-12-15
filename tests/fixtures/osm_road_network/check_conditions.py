"""Replay dated conditions from the existing static OSM stage and clipped source."""
import argparse
from datetime import date
import gzip
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from braunschweig.matsim.scenario.osm_road_attributes import read_class_defaults
from braunschweig.matsim.scenario.osm_road_conditions import derive_road_conditions
from braunschweig.matsim.scenario.osm_road_source import read_osm_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("osm", type=Path)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--end-time-s", type=int, required=True)
    parser.add_argument("--router-bin-s", type=float, required=True)
    args = parser.parse_args()
    report = json.loads((args.stage / "supply_osm_report.json").read_text(encoding="utf-8"))
    with gzip.open(args.stage / "supply_osm_links.jsonl.gz", "rt", encoding="utf-8") as audit:
        result = derive_road_conditions(
            read_osm_source(args.osm), map(json.loads, audit), read_class_defaults(args.stage / "config.xml"),
            service_date=args.date, end_time_s=args.end_time_s, router_bin_s=args.router_bin_s,
            cap_kmh=report["car_max_freespeed_kmh"],
        )
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f'{result["links_with_conditional_tags"]} links with conditional tags, '
          f'{len(result["changes"])} changes, audit intervals by status: {result["status_counts"]}')


if __name__ == "__main__":
    main()
