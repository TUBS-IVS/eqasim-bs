"""Check archived directed links and onward routes after the regular network preparation."""

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

import networkx as nx
from shapely.geometry import LineString, Point

from run_pilots import car_links, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("run_dir", "register", "link_reference", "parking_lots"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    ref = sources(args.link_reference)
    with args.register.open(encoding="utf-8-sig") as stream:
        cases = [{k: r[k] for k in ("run_link", "osm_way", "screen", "road")} for r in csv.DictReader(stream)]
    with args.parking_lots.open(encoding="utf-8-sig") as stream:
        p7 = next(row for row in csv.reader(stream, delimiter=";") if row[0] == "way/9251051")
    point = Point(float(p7[1]), float(p7[2]))
    gate_routes = []
    for arm in ("off", "on"):
        with gzip.open(args.run_dir / f"{arm}-network.xml.gz") as stream:
            network = ET.parse(stream)
        links = car_links(network)
        for case in cases:
            link = links.get(ref[case["run_link"]])
            case[f"{arm}_car_match"] = link is not None
            for key in ("length", "permlanes", "freespeed", "capacity"):
                case[f"{arm}_{key}"] = float(link.get(key)) if link is not None else None
        positions = {n.get("id"): (float(n.get("x")), float(n.get("y"))) for n in network.findall("nodes/node")}
        if arm == "off":
            proxy_distance, proxy = min(
                (LineString([positions[a], positions[b]]).distance(point), (way, a, b)) for way, a, b in links
            )
        destinations = [k for k in (proxy, (proxy[0], proxy[2], proxy[1])) if k in links]
        # A road link is a graph vertex, so an immediate reversal can be excluded
        # without preventing a later return to a node by another road.
        starting = defaultdict(list)
        for key in links:
            starting[key[1]].append(key)
        graph = nx.DiGraph()
        graph.add_nodes_from(links)
        for key in links:
            for nxt in starting[key[2]]:
                if nxt[2] != key[1]:
                    graph.add_edge(key, nxt, metres=float(links[nxt].get("length")))
        for id_ in ("244739", "244746"):
            gate = ref[id_]
            for nxt in sorted(graph.successors(gate)):
                reachable = nx.single_source_dijkstra_path_length(graph, nxt, weight="metres")
                distances = [float(links[nxt].get("length")) + reachable[d]
                             for d in destinations if d in reachable]
                gate_routes.append(dict(arm=arm, archive_gate=id_, next_way=nxt[0], next_start=nxt[1],
                                        next_end=nxt[2], proxy_way=proxy[0], proxy_start=proxy[1],
                                        proxy_end=proxy[2], centroid_offset_m=round(proxy_distance, 1),
                                        path_m=round(min(distances), 1) if distances else None))
    for label, rows in (("case_links", cases), ("gate_paths", gate_routes)):
        with (args.run_dir / f"{label}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(Counter((r["off_car_match"], r["on_car_match"]) for r in cases))
    print(json.dumps(gate_routes, indent=2))


if __name__ == "__main__":
    main()
