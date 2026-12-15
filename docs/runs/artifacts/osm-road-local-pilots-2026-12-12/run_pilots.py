"""Probe archived movements with synthetic fixed car trips on the real Wolfsburg crop."""

import argparse
import csv
import gzip
import json
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from scripts.check_osm_road_replay_qsim import fixture_config, schema_root, write_xml
from scripts.osm_road_replay_events import event_attributes, measure


def sources(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return {row["id"]: (row["way"], row["a"], row["b"]) for row in csv.DictReader(stream)}


def road(link):
    return (link.findtext("attributes/attribute[@name='osm:way:id']"), link.get("from"), link.get("to"))


def car_links(network):
    indexed = defaultdict(list)
    for link in network.findall("links/link"):
        if "car" in link.get("modes").split(","):
            indexed[road(link)].append(link)
    return {k: v[0] for k, v in indexed.items() if len(v) == 1}


def test_routes(common, reference, pilots, turns):
    # Counts of simulated turns in the archived hour. For the other Sandkamp approach
    # and Hafenstrasse we assume continuation on the sole non-reversing successor.
    cases = []
    with pilots.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["screen"] == "turn_consecutive_hours":
                for role in ("slow", "free"):
                    cases.append((row["run_link"], row[f"{role}_successor"], int(row["hour"]),
                                  int(row[f"{role}_turns"])))
    with turns.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["source"] == "244746" and row["hour"] == "8" and row["target"] != "0":
                cases.append(("244746", row["target"], 8, int(row["turns"])))
    cases.extend([("244739", "604187", 8, 303), ("655977", None, 9, 530)])

    def exits(link):
        return sorted(k for k in common if k[1] == link[2] and k[2] != link[1])

    routes = {}
    excluded = []
    for source, target, hour, count in cases:
        origin = reference[source]
        if target is None and len(exits(origin)) != 1:
            raise ValueError(f"No unique continuation for {source}")
        successor = reference[target] if target else exits(origin)[0]
        if origin not in common or successor not in exits(origin):
            raise ValueError(f"Missing common directed movement {source} -> {target}")
        incoming = sorted(k for k in common if k[2] == origin[1] and k[1] != origin[2])
        onward = exits(successor)
        if not incoming or not onward:
            excluded.append(dict(source=source, target=target, hour=hour, vehicles=count,
                                 feeder_count=len(incoming), onward_count=len(onward)))
            continue
        routes[(source, target or "forward")] = (hour, count, [incoming[0], origin, successor, onward[0]])
    return routes, excluded


def make_plans(root, network, indexed, routes):
    coords = {node.get("id"): (node.get("x"), node.get("y")) for node in network.findall("nodes/node")}
    plans, facilities = ET.Element("population"), ET.Element("facilities")
    vehicles = schema_root("vehicleDefinitions", "vehicleDefinitions_v2.0.xsd")
    car = ET.SubElement(vehicles, "vehicleType", id="car")
    ET.SubElement(car, "length", meter="7.5")
    ET.SubElement(car, "networkMode", networkMode="car")
    samples = []
    for (source, target), (hour, count, path) in routes.items():
        ids = [indexed[key].get("id") for key in path]
        distance = sum(float(indexed[key].get("length")) for key in path)
        for i in range(count):
            # Even spacing within each movement. An identical mixed departure order in all arms.
            samples.append((int(3600 * hour + (i + 0.5) * 3600 / count), source, target, ids, path, distance))
    expected = {}
    facility_ids = set()
    for i, (depart, source, target, ids, path, distance) in enumerate(sorted(samples)):
        person_id, vehicle = str(i), f"{i}:car"
        ET.SubElement(vehicles, "vehicle", id=vehicle, type="car")
        person = ET.SubElement(plans, "person", id=person_id)
        attr = ET.SubElement(person, "attributes")
        ET.SubElement(attr, "attribute", {"class": "org.matsim.vehicles.PersonVehicles"},
                      name="vehicles").text = json.dumps({"car": vehicle})
        plan = ET.SubElement(person, "plan", selected="yes")
        for purpose, pos in (("home", 0), ("work", -1)):
            fid = purpose + ids[pos]
            x, y = coords[path[pos][2]]
            if fid not in facility_ids:
                fac = ET.SubElement(facilities, "facility", id=fid, linkId=ids[pos], x=x, y=y)
                ET.SubElement(fac, "activity", type=purpose)
                facility_ids.add(fid)
            act = ET.SubElement(plan, "activity", type=purpose, link=ids[pos], facility=fid, x=x, y=y)
            if purpose == "home":
                act.set("end_time", f"{depart//3600:02}:{depart%3600//60:02}:{depart%60:02}")
                free_s = round(sum(float(indexed[key].get("length")) / float(indexed[key].get("freespeed"))
                                   for key in path))
                planned = f"{free_s//3600:02}:{free_s%3600//60:02}:{free_s%60:02}"
                leg = ET.SubElement(plan, "leg", mode="car", trav_time=planned)
                ET.SubElement(leg, "route", type="links", start_link=ids[0], end_link=ids[-1],
                              distance=str(distance), trav_time=planned, vehicleRefId=vehicle).text = " ".join(ids)
        expected[vehicle] = (source, target, ids[1], ids[2])
    write_xml(root / "plans.xml", plans, "population_v6.dtd")
    write_xml(root / "vehicles.xml", vehicles)
    write_xml(root / "facilities.xml", facilities, "facilities_v1.dtd")
    write_xml(root / "schedule.xml", ET.Element("transitSchedule"), "transitSchedule_v2.dtd")
    return expected


def results(root, expected):
    path = root / "control/output_events.xml.gz"
    with gzip.open(path, "rb") as stream, (root / "forced_transfers.csv").open("w", newline="") as forced:
        counts = measure(event_attributes(stream), forced)
    entered, traversed = {}, {}
    durations, gaps = defaultdict(list), Counter()
    last_departure = {}
    with gzip.open(path, "rb") as stream:
        for event in event_attributes(stream):
            vehicle = event.get("vehicle")
            if vehicle not in expected or event["type"] != "entered link":
                continue
            source, target, approach, successor = expected[vehicle]
            t = float(event["time"])
            if event["link"] == approach:
                entered[vehicle] = t
            elif event["link"] == successor:
                elapsed = t - entered.pop(vehicle)
                traversed[vehicle] = elapsed
                durations[source, target].append(elapsed)
                if source in last_departure and t - last_departure[source] >= 10:
                    gaps[source, target] += 1
                last_departure[source] = t
    if set(traversed) != set(expected) or counts["completed_trips"] != len(expected):
        raise ValueError(f"Only {len(traversed)}/{len(expected)} expected movements. Trip counts: {counts}")
    return dict(counts=counts, movements=[
        dict(source=s, target=k, vehicles=len(times), mean_approach_s=round(float(np.mean(times)), 2),
             p95_approach_s=float(np.percentile(times, 95)), gaps_ge_10s=gaps[s, k])
        for (s, k), times in sorted(durations.items())
    ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("off_network", "on_network", "link_reference", "pilots", "turns", "template", "jar", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--java", default="java")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    # Apply the production topology/length preparation before binding fixed demand.
    # Empty inputs isolate the normal network processing from facility relocation.
    write_xml(out / "empty-facilities.xml", ET.Element("facilities"), "facilities_v1.dtd")
    write_xml(out / "empty-plans.xml", ET.Element("population"), "population_v6.dtd")
    networks, indices = {}, {}
    for name, file in (("off", args.off_network), ("on", args.on_network)):
        prepared = out / f"{name}-network.xml.gz"
        with (out / f"{name}-preparation.log").open("w") as log:
            subprocess.run([args.java, "-Xmx1g", "-Dmatsim.useLocalDtds=true", "-cp", str(args.jar.resolve()),
                            "org.eqasim.core.scenario.preparation.RunPreparation",
                            "--input-network-path", str(file.resolve()), "--output-network-path", str(prepared),
                            "--input-facilities-path", "empty-facilities.xml", "--output-facilities-path", f"{name}-facilities.xml",
                            "--input-population-path", "empty-plans.xml", "--output-population-path", f"{name}-plans.xml",
                            "--threads", "1", "--clean-enriched-road-modes", str(name == "on").lower()],
                           cwd=out, stdout=log, stderr=subprocess.STDOUT, check=True)
        with gzip.open(prepared, "rb") as stream:
            networks[name] = ET.parse(stream).getroot()
        indices[name] = car_links(networks[name])
    reference = sources(args.link_reference)
    routes, excluded = test_routes(indices["on"].keys() & indices["off"].keys(), reference,
                                  args.pilots, args.turns)
    (out / "excluded.json").write_text(json.dumps(excluded, indent=2))
    (out / "routes.json").write_text(json.dumps({f"{s}_{t}": v for (s,t), v in routes.items()}, indent=2))
    report = {}
    for arm, stress in (("off", False), ("on", False), ("off", True), ("on", True)):
        name = f"{arm}-{'stress' if stress else 'base'}"
        root = out / name
        root.mkdir()
        # Sensitivity assumption only: cap the ramp's discharge at 100 vehicles/hour.
        if stress:
            indices[arm][reference["371680"]].set("capacity", "100")
        write_xml(root / "network.xml", networks[arm], "network_v2.dtd")
        expected = make_plans(root, networks[arm], indices[arm], routes)
        fixture_config(args.template, root, "control")
        with (root / "qsim.log").open("w") as log:
            subprocess.run([args.java, "-Xmx1g", "-Dmatsim.useLocalDtds=true", "-cp", str(args.jar.resolve()),
                            "org.eqasim.braunschweig.RunSimulation", "--config-path", str(root / "config-control.xml")],
                           cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True)
        report[name] = results(root, expected)
        (out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
        print(name, report[name]["counts"], flush=True)


if __name__ == "__main__":
    main()
