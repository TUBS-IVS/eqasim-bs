"""Verify fixed car and truck routes against directed links, modes and lane successors."""

import argparse
import csv
import gzip
import json
from collections import Counter
from itertools import zip_longest
from xml.etree import ElementTree as ET


def elements(path, tag):
    with open(path, "rb") as file:
        compressed = file.read(2) == b"\x1f\x8b"
        file.seek(0)
        stream = gzip.GzipFile(fileobj=file) if compressed else file
        stack = []
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                stack.append(element)
            else:
                if element.tag.rsplit("}", 1)[-1] == tag:
                    yield element
                    stack[-2].remove(element)
                    element.clear()
                stack.pop()


def identity(link):
    return link.attrib["from"], link.attrib["to"], link.findtext("attributes/attribute[@name='osm:way:id']")


def compare_selected(plans, replayed):
    """Compare selected plans of two MATSim exports in their common person order."""
    def fixed_fields(person):
        selected = person.findall("plan[@selected='yes']")
        if len(selected) != 1:
            raise ValueError(f"{person.get('id')} has {len(selected)} selected plans")
        for element in selected[0]:
            if element.tag == "activity":
                yield ("activity", *(element.get(k) for k in ("type", "link", "facility", "end_time", "max_dur")))
            elif element.tag == "leg":
                yield ("leg", element.get("mode"), element.get("dep_time"))
                route = element.find("route")
                if route is not None:
                    yield ("route", *(route.get(k) for k in ("type", "start_link", "end_link", "vehicleRefId")),
                           (route.text or "").strip())

    compared = changed = 0
    examples = []
    for before, after in zip_longest(elements(plans, "person"), elements(replayed, "person")):
        if before is None or after is None or before.attrib["id"] != after.attrib["id"]:
            raise ValueError("Selected plan exports differ in person roster or serialization order")
        compared += 1
        if list(fixed_fields(before)) != list(fixed_fields(after)):
            changed += 1
            if len(examples) < 10:
                examples.append(before.attrib["id"])
    return dict(compared_persons=compared, changed_persons=changed, first_changed_person_ids=examples)


def audit(network, plans, lanes=None, rejected=None, archived_network=None, schedule=None):
    reference = ({e.attrib["id"]: identity(e) for e in elements(archived_network, "link")}
                 if archived_network else {})
    links = {}
    changed = set()
    for e in elements(network, "link"):
        link = e.attrib["id"]
        source, target, way = identity(e)
        if archived_network and reference.get(link) != (source, target, way):
            changed.add(link)
        links[link] = source, target, frozenset(e.attrib["modes"].split(","))
    if not links:
        raise ValueError("Empty network")
    turns = {}
    if lanes:
        for e in elements(lanes, "lanesToLinkAssignment"):
            turns[e.attrib["linkIdRef"]] = {dest.attrib["refId"] for dest in e.findall(".//{*}toLink")}
        if not turns:
            raise ValueError("Empty lane definitions")
    defects = Counter()
    persons = network_legs = incompatible = 0
    writer = csv.writer(rejected) if rejected else None
    if writer:
        writer.writerow(("person", "leg_index", "mode", "reason", "link_or_movement"))
    for person in elements(plans, "person"):
        persons += 1
        selected = person.findall("plan[@selected='yes']")
        if len(selected) != 1:
            raise ValueError(f"{person.get('id')} has {len(selected)} selected plans")
        for index, leg in enumerate(selected[0].iterfind("leg")):
            mode = leg.attrib["mode"]
            if mode not in {"car", "truck"}:
                continue
            network_legs += 1
            route = leg.find("route")
            issues = {}
            if route is None or route.get("type") != "links":
                issues["missing_network_route"] = ""
            else:
                start, end = route.get("start_link"), route.get("end_link")
                sequence = (route.text or "").split()
                if not sequence and start and start == end:
                    sequence = [start]
                if not sequence or sequence[0] != start or sequence[-1] != end:
                    issues["route_endpoints"] = f"{start} {end}"
                last_link = last_node = None
                for link in sequence:
                    data = links.get(link)
                    if data is None:
                        issues.setdefault("missing_link", link)
                        last_link = last_node = None
                        continue
                    source, target, modes = data
                    if mode not in modes:
                        issues.setdefault("mode_forbidden", link)
                    if link in changed:
                        issues.setdefault("changed_directed_link", link)
                    if last_node and last_node != source:
                        issues.setdefault("disconnected", f"{last_link} {link}")
                    if last_link in turns and link not in turns[last_link]:
                        issues.setdefault("lane_turn_forbidden", f"{last_link} {link}")
                    last_link, last_node = link, target
            if issues:
                incompatible += 1
                defects.update(issues.keys())
                if writer:
                    for reason, location in issues.items():
                        writer.writerow((person.get("id"), index, mode, reason, location))
    if not persons or not network_legs:
        raise ValueError("No selected road demand")
    result = dict(persons=persons, network_legs=network_legs, incompatible_legs=incompatible, defects=dict(defects))
    if schedule:
        result.update(audit_transit(schedule, links, changed))
    return result


def audit_transit(schedule, links, changed):
    stops = 0
    missing_stops = 0
    for stop in elements(schedule, "stopFacility"):
        stops += 1
        missing_stops += int(stop.get("linkRefId") not in links or stop.get("linkRefId") in changed)
    routes = 0
    invalid = []
    for line in elements(schedule, "transitLine"):
        for route in line.findall("transitRoute"):
            routes += 1
            sequence = [e.attrib["refId"] for e in route.findall("route/link")]
            if (not sequence or any(link not in links or link in changed for link in sequence)
                    or any(links[a][1] != links[b][0] for a, b in zip(sequence, sequence[1:]))):
                invalid.append([line.attrib["id"], route.attrib["id"]])
    return dict(transit_routes=routes, stop_facilities=stops, incompatible_transit_routes=invalid,
                incompatible_stop_links=missing_stops)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network")
    parser.add_argument("plans")
    parser.add_argument("--lanes")
    parser.add_argument("--archived-network", help="compare directed identity when evaluating a candidate network")
    parser.add_argument("--replayed-plans", help="verify selected routes and scheduled times after the replay")
    parser.add_argument("--rejected", help="new .csv.gz for incompatible route records")
    args = parser.parse_args()
    if args.rejected:
        with gzip.open(args.rejected, "xt", encoding="utf-8", newline="") as output:
            result = audit(args.network, args.plans, args.lanes, output, args.archived_network)
    else:
        result = audit(args.network, args.plans, args.lanes, archived_network=args.archived_network)
    if args.replayed_plans:
        result.update(compare_selected(args.plans, args.replayed_plans))
    print(json.dumps(result, indent=2))
    raise SystemExit(int(bool(result["incompatible_legs"] or result.get("changed_persons"))))
