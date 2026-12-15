"""Run a fixed morning boundary-demand replay on a prepared Wolfsburg network."""
import argparse
import csv
import gzip
import json
import subprocess
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from braunschweig.matsim.scenario import osm_road_runtime as runtime
from scripts.check_osm_road_replay_qsim import fixture_config, schema_root, write_xml
from scripts.osm_road_replay_events import event_attributes, measure
from scripts.osm_road_replay_pilots import summarize


def clock(seconds):
    return f"{seconds//3600:02}:{seconds%3600//60:02}:{seconds%60:02}"


def build_inputs(demand, network_path, root, arm, bindings, ramp_capacity):
    with gzip.open(network_path, "rb") as stream:
        network = ET.parse(stream)
    nodes = {n.get("id"): n.attrib for n in network.findall("nodes/node")}
    links = {l.get("id"): l for l in network.findall("links/link")}
    if ramp_capacity is not None:
        if ramp_capacity <= 0:
            raise ValueError("The stress-test ramp capacity must be positive")
        links[bindings["371680"][arm]].set("capacity", str(ramp_capacity))
    vehicles = schema_root("vehicleDefinitions", "vehicleDefinitions_v2.0.xsd")
    for definition in ET.parse(demand / "types.xml").getroot():
        for element in definition.iter():
            element.tag = element.tag.rsplit("}", 1)[-1]
        vehicles.append(definition)
    facilities, plans = ET.Element("facilities"), ET.Element("population")
    locations = {}
    counts = Counter()
    with gzip.open(demand / "trips.csv.gz", "rt") as source:
        for i, trip in enumerate(csv.DictReader(source)):
            mode = trip["mode"]
            ids = [bindings[l][arm] for l in trip["archive_links"].split()]
            route = [links[l] for l in ids]
            if any(mode not in l.get("modes").split(",") for l in route):
                raise ValueError(f"Forbidden {mode} route for replay trip {i}")
            if any(a.get("to") != b.get("from") for a, b in zip(route, route[1:])):
                raise ValueError(f"Disconnected route for replay trip {i}")
            pid = str(i)
            vid = f"{i}:{mode}"
            ET.SubElement(vehicles, "vehicle", id=vid, type=trip["vehicle_type"])
            person = ET.SubElement(plans, "person", id=pid)
            attrs = ET.SubElement(person, "attributes")
            ET.SubElement(attrs, "attribute", {"class": "org.matsim.vehicles.PersonVehicles"},
                          name="vehicles").text = json.dumps({mode: vid})
            plan = ET.SubElement(person, "plan", selected="yes")
            for purpose, link in (("home", route[0]), ("work", route[-1])):
                lid = link.get("id")
                fid = purpose + lid
                if fid not in locations:
                    xy = nodes[link.get("to")]
                    locations[fid] = dict(x=xy["x"], y=xy["y"])
                    facility = ET.SubElement(facilities, "facility", id=fid, linkId=lid, **locations[fid])
                    ET.SubElement(facility, "activity", type=purpose)
                act = ET.SubElement(plan, "activity", type=purpose, link=lid, facility=fid, **locations[fid])
                if purpose == "home":
                    act.set("end_time", clock(int(trip["departure_s"])))
                    distance = sum(float(l.get("length")) for l in route)
                    nominal = clock(round(sum(float(l.get("length")) / float(l.get("freespeed")) for l in route)))
                    leg = ET.SubElement(plan, "leg", mode=mode, trav_time=nominal)
                    ET.SubElement(leg, "route", type="links", start_link=ids[0], end_link=ids[-1],
                                  distance=str(distance), trav_time=nominal, vehicleRefId=vid).text = " ".join(ids)
            counts[mode] += 1
    write_xml(root / "network.xml", network.getroot(), "network_v2.dtd")
    write_xml(root / "plans.xml", plans, "population_v6.dtd")
    write_xml(root / "vehicles.xml", vehicles)
    write_xml(root / "facilities.xml", facilities, "facilities_v1.dtd")
    write_xml(root / "schedule.xml", ET.Element("transitSchedule"), "transitSchedule_v2.dtd")
    return counts


def report(root, bindings, arm, expected, stress=False):
    archive_ids = ("347", "371680", "552160")
    approach, ramp, through = [bindings[l][arm] for l in archive_ids]
    events = root / "control/output_events.xml.gz"
    with gzip.open(events, "rb") as stream, (root / "forced.csv").open("w", newline="") as out:
        counts = measure(event_attributes(stream), out)
    with gzip.open(events, "rb") as stream:
        hours, turns = summarize(event_attributes(stream), {approach, ramp, through}, {approach}, 108000)
    if counts["completed_trips"] + counts["unfinished_trips"] != sum(expected.values()):
        raise ValueError(f"Unaccounted trips: {counts}, inputs: {expected}")
    if not stress and (counts["aborted_person_events"] or counts["unfinished_trips"]):
        raise ValueError(f"Incomplete normal-discharge replay: {counts}")
    hourly = []
    for h in range(6, 10):
        row = dict(hour=h)
        for label, link in (("approach", approach), ("ramp", ramp), ("mainline", through)):
            bucket = hours[link, h]
            n = bucket["completed_entries"]
            row[label + "_entries"] = n
            row[label + "_mean_s"] = round(bucket["elapsed_s"] / n, 2) if n else None
            if label != "approach":
                row[label + "_turns"] = turns[approach, link, h]["turns"]
                row[label + "_long_gaps"] = turns[approach, link, h]["long_gaps"]
        hourly.append(row)
    result = dict(inputs=expected, counts=counts, hourly=hourly)
    (root / "result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("demand", "network", "template", "jar", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--arm", choices=("on", "off"), required=True)
    parser.add_argument("--converted", type=Path)
    parser.add_argument("--movements", type=Path)
    parser.add_argument("--stress-ramp-veh-per-hour", type=int)
    parser.add_argument("--java", default="java")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(exist_ok=False, parents=True)
    binding = json.loads((args.demand / "links.json").read_text())
    counts = build_inputs(args.demand, args.network, root, args.arm, binding, args.stress_ramp_veh_per_hour)
    fixture_config(args.template, root, "control")
    java = [args.java, "-Xmx3g", "-Dmatsim.useLocalDtds=true", "-cp", str(args.jar.resolve())]
    if args.arm == "on":
        source = runtime.read_network_links(args.converted)
        actual = runtime.read_network_links(args.network)
        ids, unbound = runtime.rebind_links(source, actual)
        assignments = runtime.lane_assignments(json.loads(args.movements.read_text()), runtime.index_source_links(source))
        lanes, audit = runtime.bind_lane_rows(assignments, ids, actual, {}, routed_modes={"car", "truck"},
                                              ambiguous={k for k, v in unbound.items() if v == "ambiguous"})
        (root / "lane_bindings.json").write_text(json.dumps(audit, indent=2))
        arguments = runtime.native_writer_arguments(root, "config-control.xml", "road_", lanes=lanes)
        if arguments:
            with (root / "lanes.log").open("w") as log:
                subprocess.run(java + ["org.eqasim.braunschweig.scenario.RunWriteOsmRoadInputs", *arguments],
                               cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True)
    with (root / "qsim.log").open("w") as log:
        subprocess.run(java + ["org.eqasim.braunschweig.RunSimulation", "--config-path", str(root / "config-control.xml")],
                       cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True)
    report(root, binding, args.arm, counts, stress=args.stress_ramp_veh_per_hour is not None)


if __name__ == "__main__":
    main()
