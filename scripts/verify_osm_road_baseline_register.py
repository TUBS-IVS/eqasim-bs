"""Verify the frozen iteration-57 register against its directed MATSim network."""

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

EXPECTED_SCREENS = {"turn_consecutive_hours": 35, "excess_occupancy": 8, "capacity_screen": 53}
EXPECTED_WOLFSBURG = 77


def verify(register_path, network_path):
    with register_path.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        required_columns = {"screen", "municipality", "run_link", "osm_way"}
        missing_columns = required_columns - set(reader.fieldnames or [])
        if missing_columns:
            raise ValueError(f"{register_path}: missing columns {sorted(missing_columns)}")
        rows = list(reader)

    way_by_link = {}
    for row in rows:
        link_id, way_id = row["run_link"], row["osm_way"]
        if not (link_id and link_id.isdecimal() and way_id and way_id.isdecimal() and int(way_id) > 0):
            raise ValueError(f"{register_path}: invalid directed link / OSM way pair {link_id!r} / {way_id!r}")
        if link_id in way_by_link:
            raise ValueError(f"{register_path}: duplicate directed link {link_id}")
        way_by_link[link_id] = way_id

    screens = Counter(row["screen"] for row in rows)
    wolfsburg = sum(row["municipality"] == "Wolfsburg" for row in rows)
    if screens != EXPECTED_SCREENS or wolfsburg != EXPECTED_WOLFSBURG:
        raise ValueError(f"{register_path}: unexpected screen totals {dict(screens)} or Wolfsburg total {wolfsburg}")

    matched = set()
    with gzip.open(network_path, "rb") as network:
        for _, element in ET.iterparse(network, events=("end",)):
            if element.tag == "link":
                link_id = element.attrib["id"]
                if link_id in way_by_link:
                    actual_way = element.findtext("./attributes/attribute[@name='osm:way:id']")
                    if link_id in matched or actual_way != way_by_link[link_id]:
                        raise ValueError(f"{network_path}: duplicate link or incorrect OSM way for link {link_id}"
                                         f" (expected {way_by_link[link_id]}, found {actual_way})")
                    matched.add(link_id)
                element.clear()
            elif element.tag in {"node", "nodes"}:
                element.clear()
    if missing_links := way_by_link.keys() - matched:
        raise ValueError(f"{network_path}: missing directed links {sorted(missing_links)}")
    return {"directed_links": len(matched), "screens": dict(screens), "wolfsburg": wolfsburg}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", type=Path, required=True)
    parser.add_argument("--network", type=Path, required=True, help="Archived output_network.xml.gz")
    args = parser.parse_args()
    try:
        summary = verify(args.register, args.network)
    except (ValueError, OSError, ET.ParseError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
