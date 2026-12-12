"""Build the signed motorway-exit sensitivity variant for the local A39 experiment."""
import argparse
import gzip
import json
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

from braunschweig.matsim.scenario.osm_road_source import read_osm_source


SIGN_KEYS = ("ref", "lanes", "turn:lanes", "destination:ref:lanes", "destination:lanes")


def signed_split(record, ways, previous, links):
    if record.get("reason") != "unmarked_lane" or record["restriction_ids"]:
        return None
    approach = ways[record["osm_way_id"]]
    tags = approach.tags
    if (tags.get("oneway"), tags.get("highway"), record["source"]["direction"]) != ("yes", "motorway", "forward"):
        return None
    exits = record["connected_successors"]
    by_class = {ways[e["osm_way_id"]].tags.get("highway"): e for e in exits}
    if len(exits) != 2 or set(by_class) != {"motorway", "motorway_link"}:
        return None
    main, ramp = by_class["motorway"], by_class["motorway_link"]
    if any(e["direction"] != "forward" for e in exits):
        return None
    main_tags, ramp_tags = [ways[e["osm_way_id"]].tags for e in (main, ramp)]
    if not tags.get("ref") or main_tags.get("ref") != tags["ref"] or ramp_tags.get("ref") == tags["ref"]:
        return None
    if not (abs(main["angle_deg"]) < 22.5 and -45 <= ramp["angle_deg"] < min(0, main["angle_deg"])):
        return None
    refs = tags.get("destination:ref:lanes", "").split("|")
    destinations = tags.get("destination:lanes", "").split("|")
    arrows = record["markings"].split("|")
    n = len(refs)
    if n < 2 or tags.get("lanes") != str(n) or len(destinations) != n:
        return None
    if refs != [tags["ref"]] * (n - 1) + [""] or arrows != ["none"] * (n - 1) + ["slight_right"]:
        return None
    if main_tags.get("lanes") != str(n - 1) or ramp_tags.get("lanes") != "1":
        return None
    labels = [set(d.split(";")) for d in destinations]
    ramp_labels = set(ramp_tags.get("destination", "").split(";"))
    if any("" in label for label in labels) or not labels[-1] <= ramp_labels or any(label & ramp_labels for label in labels[:-1]):
        return None
    # The same lane signage must already apply on the incoming road. Model only
    # the final converted link, keeping storage and capacity bounded by that link.
    prior = previous[record["source"]["start_osm_node"]]
    if len(prior) != 1 or prior[0].tags.get("oneway") != "yes" or prior[0].tags.get("highway") != "motorway":
        return None
    if any(prior[0].tags.get(key) != tags.get(key) for key in SIGN_KEYS):
        return None
    link = links[record["converter_link_id"]]
    if float(link.get("permlanes")) != n:
        return None
    cap = float(link.get("capacity"))
    return dict(status="generated", source=record["source"], lanes=[
        dict(represented_lanes=lanes, capacity_veh_per_hour=cap * lanes / n, successors=[successor])
        for lanes, successor in ((n - 1, main), (1, ramp))
    ], approach_capacity_veh_per_hour=cap, starts_at_meter_from_link_end=float(link.get("length")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("osm", "network", "movements", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    ways = read_osm_source(args.osm).ways
    previous = defaultdict(list)
    for way in ways.values():
        if way.tags.get("highway"):
            previous[way.node_ids[-1]].append(way)
    with gzip.open(args.network, "rb") as stream:
        links = {e.get("id"): e for e in ET.parse(stream).findall("links/link")}
    report = json.loads(args.movements.read_text())
    changed = []
    for record in report["approaches"]:
        proposal = signed_split(record, ways, previous, links)
        if proposal:
            changed.append(record["converter_link_id"])
            record.update(proposal)
            del record["reason"]
    print("New signed split assignments:", changed)
    # The production summary describes the original proposals. Export the variant's assignments only.
    with args.output.open("x", encoding="utf-8") as out:
        json.dump({"approaches": report["approaches"], "added_converter_links": changed}, out)


if __name__ == "__main__":
    main()
