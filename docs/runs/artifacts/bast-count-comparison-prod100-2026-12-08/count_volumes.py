#!/usr/bin/env python3
"""Measurement helper for issue #693. NOT pipeline code. Read-only on the archive.

Step 3 of the BASt count comparison: model volumes on the links matched to the count stations
(station_links.csv of match_links.py), from output_events.xml.gz of one archive. The convention was
fixed in run manifest bast-count-comparison-prod100-2026-12-08 before this script read any volume:

* volume of a link = number of "entered link" events on it with time < 86,400 s; entries at or after
  24:00 are counted in their own columns and are not part of the volume;
* vehicle groups: heavy_truck -> heavy; default_car and car_* -> light; any other type -> other
  (reported, part of the all-vehicle volume); a vehicle missing from the vehicles files -> unknown
  (reported; the script fails if any appears, because then the type mapping is incomplete);
* "vehicle enters traffic" / "vehicle leaves traffic" on a matched link are counted and reported
  (trips that start or end on the link without entering it are not in the volume);
* the archive's sampleSize must be 1.0 (the volumes are not scaled).

Lines are pre-filtered with grep -F on the exact link attribute of the matched links.
"""
import argparse
import collections
import csv
import gzip
import os
import re
import subprocess
import tempfile

ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')
VEHICLE = re.compile(r'<vehicle id="([^"]+)" type="([^"]+)"')
SAMPLE = re.compile(r'<param name="sampleSize" value="([^"]+)"')
DAY_SECONDS = 86400.0


def group_of(type_id):
    if type_id is None:
        return "unknown"
    if type_id == "heavy_truck":
        return "heavy"
    if type_id == "default_car" or type_id.startswith("car_"):
        return "light"
    return "other"


def read_types(path):
    types = {}
    with gzip.open(path, "rt", encoding="utf-8") as reader:
        for line in reader:
            match = VEHICLE.search(line)
            if match:
                types[match.group(1)] = match.group(2)
    return types


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, help="matsim_output directory")
    parser.add_argument("--links", required=True, help="station_links.csv")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    archive = args.archive.rstrip("/")

    with open(archive + "/output_config.xml", encoding="utf-8") as handle:
        sample = [float(m.group(1)) for m in SAMPLE.finditer(handle.read())]
    if not sample or any(abs(s - 1.0) > 1e-12 for s in sample):
        raise SystemExit("sampleSize is not 1.0: %s" % sample)

    link_ids = set()
    with open(args.links, encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["matched"] == "yes":
                link_ids.update([row["link_a"], row["link_b"]])
    types = read_types(archive + "/output_vehicles.xml.gz")
    print("vehicles %d, matched links %d" % (len(types), len(link_ids)), flush=True)

    counts = {link: collections.Counter() for link in link_ids}
    unknown_vehicles = set()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as patterns:
        for link in sorted(link_ids):
            patterns.write('link="%s"\n' % link)
    try:
        gunzip = subprocess.Popen(["gzip", "-dc", archive + "/output_events.xml.gz"], stdout=subprocess.PIPE)
        grep = subprocess.Popen(["grep", "-F", "-f", patterns.name], stdin=gunzip.stdout,
                                stdout=subprocess.PIPE, universal_newlines=True, encoding="utf-8")
        gunzip.stdout.close()
        for line in grep.stdout:
            event = dict(ATTRIBUTE.findall(line))
            link = event.get("link")
            if link not in counts:
                continue
            kind = event.get("type")
            if kind not in ("entered link", "vehicle enters traffic", "vehicle leaves traffic"):
                counts[link]["other_event:" + str(kind)] += 1
                continue
            vehicle = event.get("vehicle")
            group = group_of(types.get(vehicle))
            if group == "unknown":
                unknown_vehicles.add(vehicle)
            late = float(event["time"]) >= DAY_SECONDS
            if kind == "entered link":
                counts[link][("entered_after_24h_" if late else "entered_") + group] += 1
            elif kind == "vehicle enters traffic":
                counts[link]["enters_traffic"] += 1
            elif kind == "vehicle leaves traffic":
                counts[link]["leaves_traffic"] += 1
        grep_status, gunzip_status = grep.wait(), gunzip.wait()
    finally:
        os.unlink(patterns.name)
    if gunzip_status != 0 or grep_status not in (0, 1):
        raise SystemExit("decompression or filter failed: gzip %s grep %s" % (gunzip_status, grep_status))
    if unknown_vehicles:
        raise SystemExit("%d vehicles on station links are missing from output_vehicles.xml.gz, e.g. %s"
                         % (len(unknown_vehicles), sorted(unknown_vehicles)[:5]))

    columns = ["entered_light", "entered_heavy", "entered_other", "entered_after_24h_light",
               "entered_after_24h_heavy", "entered_after_24h_other", "enters_traffic", "leaves_traffic"]
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["link_id"] + columns)
        for link in sorted(link_ids, key=lambda x: (len(x), x)):
            writer.writerow([link] + [counts[link][c] for c in columns])
    others = collections.Counter()
    for link in link_ids:
        for key, value in counts[link].items():
            if key.startswith("other_event:"):
                others[key[len("other_event:"):]] += value
    print("other event types on the matched links (not counted): %s" % dict(others))
    print("written %s" % args.out)


if __name__ == "__main__":
    main()
