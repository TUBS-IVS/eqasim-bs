"""Write the task 4 movement audit from the materialized outputs of tasks 2 and 3."""

import argparse
import gzip
import json
from pathlib import Path

from braunschweig.matsim.scenario.osm_lane_movements import derive_lane_movements
from braunschweig.matsim.scenario.osm_road_source import read_osm_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--osm", type=Path, required=True, help="Clipped converter OSM XML or XML.gz")
    parser.add_argument("--supply", type=Path, required=True, help="Enabled supply.osm stage directory")
    parser.add_argument("--output", type=Path, required=True, help="Output movement audit (JSON.gz)")
    args = parser.parse_args()
    report = derive_lane_movements(read_osm_source(args.osm), args.supply / "network.xml.gz",
                                   args.supply / "supply_osm_links.jsonl.gz")
    with args.output.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as stream:
        stream.write(json.dumps(report, sort_keys=True, allow_nan=False).encode("utf-8"))
    print(json.dumps(report["summary"], sort_keys=True))


if __name__ == "__main__":
    main()
