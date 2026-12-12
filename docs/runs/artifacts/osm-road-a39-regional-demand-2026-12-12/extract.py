"""Extract a matched local road-demand replay from a regional MATSim event archive."""
import argparse
import csv
import gzip
import json
import math
import re
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET


def road_key(link):
    return link.findtext("attributes/attribute[@name='osm:way:id']"), link.get("from"), link.get("to")


def index_links(path, center, radius_m):
    with gzip.open(path, "rb") as stream:
        network = ET.parse(stream)
    nodes = {n.get("id"): (float(n.get("x")), float(n.get("y"))) for n in network.findall("nodes/node")}
    result = {}
    duplicates = set()
    for link in network.findall("links/link"):
        key = road_key(link)
        if "car" not in link.get("modes").split(",") or not key[0]:
            continue
        if any(math.dist(nodes[center], nodes[node]) > radius_m for node in key[1:]):
            continue
        if key in result:
            duplicates.add(key)
        result[key] = link
    for key in duplicates:
        del result[key]
    return result


def bindings(archive, prepared, center, radius_m):
    arms = [index_links(p, center, radius_m) for p in prepared]
    keys = arms[0].keys() & arms[1].keys()
    matches, duplicate = {}, set()
    with gzip.open(archive / "output_network.xml.gz", "rb") as stream:
        for _, link in ET.iterparse(stream, events=("end",)):
            if link.tag != "link":
                continue
            key = road_key(link)
            if key in keys and "car" in link.get("modes").split(","):
                if key in matches:
                    duplicate.add(key)
                matches[key] = link.get("id")
            link.clear()
    rows = {}
    for key, legacy in matches.items():
        if key in duplicate:
            continue
        off, on = [arm[key] for arm in arms]
        rows[legacy] = dict(off=off.get("id"), on=on.get("id"), way=key[0], a=key[1], b=key[2],
                            truck=all("truck" in l.get("modes").split(",") for l in (off, on)))
    return rows, dict(off=len(arms[0]), on=len(arms[1]), common=len(keys), matched=len(rows))


def local_events(path, links, horizon):
    # Filter by link before parsing the small fraction of regional XML records in the cut.
    wanted = {k.encode() for k in links}
    link_attr = re.compile(rb' link="([0-9]+)"')
    clock = re.compile(rb'<event time="([0-9.]+)"')
    kinds = {b'entered link', b'left link', b'vehicle enters traffic', b'vehicle leaves traffic'}
    with gzip.open(path, "rb") as stream:
        while block := stream.read(4 * 1024**2):
            block += stream.readline()
            first = clock.search(block)
            if first and float(first[1]) >= horizon:
                return
            for match in link_attr.finditer(block):
                if match[1] not in wanted:
                    continue
                start = block.rfind(b"\n", 0, match.start()) + 1
                end = block.find(b"\n", match.end())
                line = block[start:end]
                if not any(b'type="' + kind + b'"' in line for kind in kinds):
                    continue
                record = ET.fromstring(line)
                time = float(record.get("time"))
                if time >= horizon:
                    return
                yield time, record.get("type"), record.get("link"), record.get("vehicle")


def fragments(archive, links, until, horizon):
    current, ready = {}, []
    counts = Counter()

    def finish(vehicle):
        start, route, last_exit = current.pop(vehicle)
        if start is None or start >= until:
            counts["outside_departure_window"] += 1
        elif len(route) < 2:
            counts["single_link"] += 1
        elif last_exit is None:
            counts["open_last_link"] += 1
        else:
            ready.append((vehicle, start, route))

    for time, kind, link, vehicle in local_events(archive / "output_events.xml.gz", links, horizon):
        state = current.get(vehicle)
        if kind in {"entered link", "vehicle enters traffic"}:
            if state is not None and (kind == "vehicle enters traffic" or state[2] != time
                                      or links[state[1][-1]]["b"] != links[link]["a"]):
                finish(vehicle)
                state = None
            if state is None:
                current[vehicle] = [None, [link], None]
            else:
                state[1].append(link)
                state[2] = None
        elif state is not None and state[1][-1] == link:
            state[2] = time
            # Vehicles start at the downstream end of their first MATSim link.
            if len(state[1]) == 1:
                state[0] = time
            if kind == "vehicle leaves traffic":
                finish(vehicle)
    for vehicle in list(current):
        finish(vehicle)
    return ready, counts


def archive_types(path, wanted):
    definitions, vehicles = {}, {}
    with gzip.open(path, "rb") as stream:
        for _, elem in ET.iterparse(stream, events=("end",)):
            tag = elem.tag.rsplit("}", 1)[-1]
            if tag == "vehicleType":
                definitions[elem.get("id")] = elem
            if tag == "vehicle":
                if elem.get("id") in wanted:
                    vehicles[elem.get("id")] = elem.get("type")
                elem.clear()
    return vehicles, definitions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "off_network", "on_network", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--center-node", required=True)
    parser.add_argument("--radius-m", required=True, type=float)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    links, stats = bindings(args.archive, [args.off_network, args.on_network], args.center_node, args.radius_m)
    records, counts = fragments(args.archive, links, 10 * 3600, 12 * 3600)
    vehicle_types, definitions = archive_types(args.archive / "output_vehicles.xml.gz", {v for v, _, _ in records})
    modes = {t: d.find("{*}networkMode").get("networkMode") for t, d in definitions.items()
             if d.find("{*}networkMode") is not None}
    used = set()
    with gzip.open(args.output / "trips.csv.gz", "wt", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["departure_s", "vehicle_type", "mode", "archive_links"])
        for vehicle, start, route in records:
            kind = vehicle_types.get(vehicle)
            mode = modes.get(kind)
            if mode not in {"car", "truck"}:
                counts["outside_archived_road_fleet"] += 1
            elif mode == "truck" and not all(links[l]["truck"] for l in route):
                counts["truck_route_incompatible"] += 1
            else:
                writer.writerow([int(start), kind, mode, " ".join(route)])
                used.add(kind)
                counts[mode] += 1
    root = ET.Element("types")
    root.extend(definitions[t] for t in sorted(used))
    ET.ElementTree(root).write(args.output / "types.xml", encoding="utf-8")
    (args.output / "links.json").write_text(json.dumps(links))
    stats.update(fragments=dict(counts))
    (args.output / "coverage.json").write_text(json.dumps(stats, indent=2))
    print(stats)


if __name__ == "__main__":
    main()
