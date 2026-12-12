"""Reconcile previously unresolved signed exits against two native corridor exports."""

import argparse
import csv
import gzip
import json
import math
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from braunschweig.matsim.scenario import osm_road_runtime as runtime
from braunschweig.matsim.scenario.osm_road_source import read_osm_source


def read_exports(directory):
    with gzip.open(directory / "road_lanes.xml.gz", "rb") as stream:
        return {e.attrib["linkIdRef"]: e for e in ET.parse(stream).findall(".//{*}lanesToLinkAssignment")}


def read_approaches(directory):
    rows = json.loads((directory / "movements.json").read_text(encoding="utf-8"))["approaches"]
    return {r["converter_link_id"]: r for r in rows}


def verify_groups(record, assignment, links, index):
    groups = [lane for lane in assignment if lane.find("{*}leadsTo/{*}toLink") is not None]
    groups.sort(key=lambda lane: int(lane.findtext("{*}alignment")))
    assert len(groups) == len(record["lanes"]) == 2
    for lane, expected in zip(groups, record["lanes"]):
        target, = lane.findall("{*}leadsTo/{*}toLink")
        successor, = expected["successors"]
        target_id = runtime.converter_link_id(successor, index)
        assert target.attrib["refId"] == target_id and "car" in links[target_id].modes
        assert float(lane.find("{*}representedLanes").attrib["number"]) == expected["represented_lanes"]
        assert math.isclose(float(lane.find("{*}capacity").attrib["vehiclesPerHour"]), expected["capacity_veh_per_hour"])
        assert math.isclose(float(lane.find("{*}startsAt").attrib["meterFromLinkEnd"]), record["starts_at_meter_from_link_end"])
    assert math.isclose(sum(g["capacity_veh_per_hour"] for g in record["lanes"]), record["approach_capacity_veh_per_hour"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("osm", "baseline", "treatment", "output_csv"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    before, after = (read_approaches(p) for p in (args.baseline, args.treatment))
    assert before.keys() == after.keys()
    old, new = (read_exports(p) for p in (args.baseline, args.treatment))
    # Both runs use the same converted and prepared links.
    links = runtime.read_network_links(args.treatment / "network.xml.gz")
    assert runtime.read_network_links(args.baseline / "network.xml.gz") == links
    for link_id, assignment in old.items():
        assert ET.tostring(assignment) == ET.tostring(new[link_id])
    index = runtime.index_source_links(links)
    osm = read_osm_source(args.osm)
    additions = set()
    rows = []
    for key, base in before.items():
        if base["status"] != "unresolved" or "arrow_rule_reason" not in base:
            continue
        record = after[key]
        source = base["source"]
        assert record["source"] == source
        way = osm.ways[source["osm_way_id"]]
        row = dict(osm_way_id=way.way_id, from_osm_node=source["start_osm_node"], to_osm_node=source["end_osm_node"],
                   direction=source["direction"], start_index=source["start_index"], end_index=source["end_index"],
                   motorway_ref=way.tags.get("ref"), prior_reason=base["reason"], outcome=record["status"],
                   remaining_reason=record.get("reason", ""))
        if record["status"] == "generated":
            link_id = runtime.converter_link_id(source, index)
            assert record["method"] == "signed_motorway_exit" and "car" in links[link_id].modes
            verify_groups(record, new[link_id], links, index)
            additions.add(link_id)
            signs = record["signage"]
            row.update(outcome="exported", sign_evidence="route_refs" if signs["destination:ref:lanes"] else "destinations",
                       storage_evidence=record["storage_evidence"], storage_m=round(record["starts_at_meter_from_link_end"], 2),
                       lanes_from_left="|".join(str(l["represented_lanes"]) for l in record["lanes"]),
                       ramp_destinations=";".join(signs["ramp_destinations"]))
        rows.append(row)
    assert additions == new.keys() - old.keys()
    fields = ("osm_way_id", "from_osm_node", "to_osm_node", "direction", "start_index", "end_index", "motorway_ref",
              "prior_reason", "outcome", "remaining_reason", "sign_evidence", "storage_evidence",
              "storage_m", "lanes_from_left", "ramp_destinations")
    with args.output_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(len(before), "marked approaches,", len(old), "prior exports retained,", len(new), "exports after review")
    print(Counter(r["outcome"] for r in rows), Counter(r["motorway_ref"] for r in rows if r["outcome"] == "exported"))


if __name__ == "__main__":
    main()
