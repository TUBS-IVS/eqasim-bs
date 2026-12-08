#!/usr/bin/env python3
"""Measurement helper for issue #693. NOT pipeline code. Reads the network only, no volumes.

Step 2 of the BASt count comparison: match every selected count station to one network link per
direction. The rule is fixed here, before any model volume is read:

* Candidates: links that allow mode car whose osm:way:highway is in the class set of the station's
  road class (BASt Str_Kl): A -> motorway; B -> trunk, primary, secondary, motorway. Ramps
  (*_link) are never candidates.
* Distance: perpendicular distance of the station point to the straight segment from-node -> to-node
  (MATSim links are straight between nodes).
* Direction a: the nearest candidate. Direction b: the nearest candidate whose bearing differs from
  that of direction a by more than 135 degrees. Both must lie within --max-distance metres;
  otherwise the station is NOT matched (no verdict, listed as unmatched).
* Labels Ri1 / Ri2: Hi_Ri1 and Hi_Ri2 are compass letters of the BASt file. The link whose bearing is
  closer to the bearing of Hi_Ri1 is Ri1. If the two links are equally close (difference below
  --label-tolerance degrees) the labels are 'unassigned' (directions are reported only).
* Flags (written, not acted on): a further candidate in the same direction within
  --parallel-distance metres of the chosen one (parallel carriageway or distributor lane whose
  traffic would be missing). Only a link the station lies beside counts: the foot of the
  perpendicular from the station must fall inside the link, not at its end, and the link must not share
  a node with the chosen one (such links are the previous or next section of the same road). And a chosen link longer than --long-link metres.
"""
import argparse
import csv
import gzip
import math
import re

NODE = re.compile(r'<node id="([^"]+)" x="([^"]+)" y="([^"]+)"')
LINK = re.compile(r'<link id="([^"]+)" from="([^"]+)" to="([^"]+)" length="([^"]+)"[^>]* modes="([^"]+)"')
HIGHWAY = re.compile(r'name="osm:way:highway" class="java.lang.String">([^<]+)<')
NAME = re.compile(r'name="osm:way:name" class="java.lang.String">([^<]+)<')
CLASSES = {"A": {"motorway"}, "B": {"trunk", "primary", "secondary", "motorway"}}
COMPASS = {"N": 0.0, "NO": 45.0, "O": 90.0, "SO": 135.0, "S": 180.0, "SW": 225.0, "W": 270.0, "NW": 315.0}


def read_network(path):
    nodes, links, current = {}, {}, None
    with gzip.open(path, "rt", encoding="utf-8") as reader:
        for line in reader:
            if "<node " in line:
                m = NODE.search(line)
                nodes[m.group(1)] = (float(m.group(2)), float(m.group(3)))
            elif "<link " in line:
                m = LINK.search(line)
                current = {"id": m.group(1), "from": m.group(2), "to": m.group(3),
                           "length": float(m.group(4)), "modes": set(m.group(5).split(",")),
                           "highway": "", "name": ""}
                links[current["id"]] = current
            elif current is not None and "osm:way:highway" in line:
                current["highway"] = HIGHWAY.search(line).group(1)
            elif current is not None and "osm:way:name" in line:
                current["name"] = NAME.search(line).group(1)
            elif "</link>" in line:
                current = None
    return nodes, links


def shares_node(a, b):
    """Consecutive sections of the same road meet in a node; they are not a parallel carriageway."""
    return bool({a["from"], a["to"]} & {b["from"], b["to"]})


def projection(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    norm = dx * dx + dy * dy
    return 0.0 if norm == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / norm))


def segment_distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = projection(px, py, ax, ay, bx, by)
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def bearing(ax, ay, bx, by):
    return math.degrees(math.atan2(bx - ax, by - ay)) % 360.0


def angle(a, b):
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", required=True)
    parser.add_argument("--network", required=True)
    parser.add_argument("--max-distance", type=float, default=150.0)
    parser.add_argument("--parallel-distance", type=float, default=50.0)
    parser.add_argument("--long-link", type=float, default=5000.0)
    parser.add_argument("--label-tolerance", type=float, default=20.0)
    parser.add_argument("--out", required=True)
    parser.add_argument("--candidates-out", required=True)
    args = parser.parse_args()

    nodes, links = read_network(args.network)
    print("network: %d nodes, %d links" % (len(nodes), len(links)))
    geometry = {}
    for link in links.values():
        if "car" not in link["modes"] or link["highway"].endswith("_link"):
            continue
        ax, ay = nodes[link["from"]]
        bx, by = nodes[link["to"]]
        geometry[link["id"]] = (ax, ay, bx, by, bearing(ax, ay, bx, by))

    with open(args.stations, encoding="utf-8") as handle:
        stations = list(csv.DictReader(handle))
    out_rows, candidate_rows = [], []
    for st in stations:
        px, py = float(st["Koor_UTM32_E"]), float(st["Koor_UTM32_N"])
        classes = CLASSES[st["Str_Kl"]]
        cands = []
        for link_id, (ax, ay, bx, by, b) in geometry.items():
            if links[link_id]["highway"] not in classes:
                continue
            if abs(ax - px) > 6000 and abs(bx - px) > 6000:
                continue
            d = segment_distance(px, py, ax, ay, bx, by)
            if d <= 3 * args.max_distance:
                cands.append((d, link_id, b))
        cands.sort()

        def passes_station(link_id):
            """True if the foot of the perpendicular from the station lies inside the link, not at an end."""
            ax, ay, bx, by, _ = geometry[link_id]
            return 0.001 < projection(px, py, ax, ay, bx, by) < 0.999
        for d, link_id, b in cands[:8]:
            candidate_rows.append([st["DZ_Nr"], link_id, links[link_id]["highway"], links[link_id]["name"],
                                   "%.1f" % d, "%.0f" % b, "%.0f" % links[link_id]["length"]])
        row = {"DZ_Nr": st["DZ_Nr"], "DZ_Name": st["DZ_Name"], "Str_Kl": st["Str_Kl"], "Str_Nr": st["Str_Nr"],
               "matched": "no", "link_a": "", "link_b": "", "distance_a_m": "", "distance_b_m": "",
               "bearing_a": "", "bearing_b": "", "highway_a": "", "highway_b": "", "length_a_m": "",
               "length_b_m": "", "label_a": "", "label_b": "", "flags": ""}
        within = [c for c in cands if c[0] <= args.max_distance]
        if within:
            first = within[0]
            second = next((c for c in within if angle(c[2], first[2]) > 135.0), None)
            if second is not None:
                flags = []
                for chosen in (first, second):
                    for c in within:
                        if c[1] != chosen[1] and angle(c[2], chosen[2]) < 45.0 and c[0] - chosen[0] < args.parallel_distance \
                                and c[1] not in (first[1], second[1]) and passes_station(c[1])                                 and not shares_node(links[c[1]], links[chosen[1]]):
                            flags.append("parallel_candidate:%s(%.0fm)" % (c[1], c[0]))
                    if not passes_station(chosen[1]):
                        flags.append("station_at_link_end:%s" % chosen[1])
                    if links[chosen[1]]["length"] > args.long_link:
                        flags.append("long_link:%s" % chosen[1])
                h1 = COMPASS.get(st["Hi_Ri1"].strip())
                label_a, label_b = "unassigned", "unassigned"
                if h1 is not None and abs(angle(first[2], h1) - angle(second[2], h1)) >= args.label_tolerance:
                    label_a, label_b = ("Ri1", "Ri2") if angle(first[2], h1) < angle(second[2], h1) else ("Ri2", "Ri1")
                row.update({"matched": "yes", "link_a": first[1], "link_b": second[1],
                            "distance_a_m": "%.1f" % first[0], "distance_b_m": "%.1f" % second[0],
                            "bearing_a": "%.0f" % first[2], "bearing_b": "%.0f" % second[2],
                            "highway_a": links[first[1]]["highway"], "highway_b": links[second[1]]["highway"],
                            "length_a_m": "%.0f" % links[first[1]]["length"],
                            "length_b_m": "%.0f" % links[second[1]]["length"],
                            "label_a": label_a, "label_b": label_b, "flags": ";".join(sorted(set(flags)))})
        out_rows.append(row)
        print(" | ".join(str(row[k]) for k in ("DZ_Nr", "DZ_Name", "Str_Kl", "Str_Nr", "matched", "distance_a_m",
                                                "distance_b_m", "bearing_a", "bearing_b", "label_a", "length_a_m",
                                                "length_b_m", "flags")))
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(out_rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(out_rows)
    with open(args.candidates_out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["DZ_Nr", "link_id", "highway", "name", "distance_m", "bearing_deg", "length_m"])
        writer.writerows(candidate_rows)
    print("matched %d of %d stations" % (sum(r["matched"] == "yes" for r in out_rows), len(out_rows)))


if __name__ == "__main__":
    main()
