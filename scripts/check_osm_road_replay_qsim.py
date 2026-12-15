"""Exercise a blocked receiving link and a free turn in the production eqasim launcher.

All fixture quantities are synthetic. Each arm uses the same fixed routes and departures.
Supply the production prepared config (before RunSimulation) and its matching shaded jar.
"""

import argparse
import csv
import gzip
import io
import json
import subprocess
from pathlib import Path
from xml.etree import ElementTree as ET

from scripts.osm_road_replay_events import event_attributes, measure
from scripts.osm_road_replay_pilots import summarize


def write_xml(path, root, dtd=None):
    with path.open("wb") as stream:
        stream.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        if dtd:
            stream.write(f'<!DOCTYPE {root.tag} SYSTEM "http://www.matsim.org/files/dtd/{dtd}">\n'.encode())
        stream.write(ET.tostring(root, encoding="utf-8"))


def schema_root(tag, schema):
    namespace = "http://www.matsim.org/files/dtd"
    return ET.Element(tag, {"xmlns": namespace, "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                            "xsi:schemaLocation": f"{namespace} {namespace}/{schema}"})


def inputs(root):
    network = ET.Element("network")
    nodes = ET.SubElement(network, "nodes")
    for i, (x, y) in enumerate([(0, 0), (100, 0), (110, 0), (100, 10), (200, 0), (200, 10)]):
        ET.SubElement(nodes, "node", id=str(i), x=str(x), y=str(y))
    links = ET.SubElement(network, "links", capperiod="01:00:00", effectivecellsize="7.5")
    # One vehicle fits on the slow receiving link; its travel time is 100 seconds.
    for name, a, b, length, speed, lanes in [
            ("approach", 0, 1, 100, 10, 2), ("blocked", 1, 2, 7.5, 0.075, 1),
            ("free", 1, 3, 10, 10, 1), ("end-b", 2, 4, 90, 10, 1), ("end-f", 3, 5, 100, 10, 1),
            ("return-b", 4, 0, 200, 10, 1), ("return-f", 5, 0, 200, 10, 1)]:
        ET.SubElement(links, "link", {"from": str(a), "to": str(b)}, id=name, modes="car,truck",
                      length=str(length), freespeed=str(speed), permlanes=str(lanes),
                      capacity=str(36 if name == "blocked" else 1800 * lanes))
    write_xml(root / "network.xml", network, "network_v2.dtd")

    lanes = schema_root("laneDefinitions", "laneDefinitions_v2.0.xsd")
    approach = ET.SubElement(lanes, "lanesToLinkAssignment", linkIdRef="approach")
    for name in ("upstream", "blocked", "free"):
        lane = ET.SubElement(approach, "lane", id=name)
        leads = ET.SubElement(lane, "leadsTo")
        if name == "upstream":
            for dest in ("blocked", "free"):
                ET.SubElement(leads, "toLane", refId=dest)
        else:
            ET.SubElement(leads, "toLink", refId=name)
        upstream = name == "upstream"
        ET.SubElement(lane, "representedLanes", number="2" if upstream else "1")
        ET.SubElement(lane, "capacity", vehiclesPerHour="3600" if upstream else "1800")
        ET.SubElement(lane, "startsAt", meterFromLinkEnd="100" if upstream else "80")
        ET.SubElement(lane, "alignment").text = "1" if name == "free" else "0"
    write_xml(root / "lanes.xml", lanes)
    changes = schema_root("networkChangeEvents", "networkChangeEvents.xsd")
    for time, speed in [("08:00:20", "0.1"), ("08:10:00", "10")]:
        change = ET.SubElement(changes, "networkChangeEvent", startTime=time)
        ET.SubElement(change, "link", refId="free")
        ET.SubElement(change, "freespeed", type="absolute", value=speed)
    write_xml(root / "changes.xml", changes)

    vehicles = schema_root("vehicleDefinitions", "vehicleDefinitions_v2.0.xsd")
    vehicle_type = ET.SubElement(vehicles, "vehicleType", id="car")
    ET.SubElement(vehicle_type, "length", meter="7.5")
    ET.SubElement(vehicle_type, "networkMode", networkMode="car")
    population = ET.Element("population")
    facilities = ET.Element("facilities")
    for link, x, y, act in [("return-b", 0, 0, "home"), ("end-b", 200, 0, "work"), ("end-f", 200, 10, "work")]:
        ET.SubElement(ET.SubElement(facilities, "facility", id=link, linkId=link, x=str(x), y=str(y)),
                      "activity", type=act)
    for i, successor in enumerate(("blocked", "blocked", "free", "blocked", "free"), start=1):
        driver = str(i)
        vehicle = f"{i}:car"
        ET.SubElement(vehicles, "vehicle", id=vehicle, type="car")
        person = ET.SubElement(population, "person", id=driver)
        attrs = ET.SubElement(person, "attributes")
        ET.SubElement(attrs, "attribute", {"class": "org.matsim.vehicles.PersonVehicles"},
                      name="vehicles").text = json.dumps({"car": vehicle})
        plan = ET.SubElement(person, "plan", selected="yes")
        ET.SubElement(plan, "activity", type="home", link="return-b", facility="return-b", x="0", y="0",
                      end_time=f"08:00:{i:02}")
        planned_time = "00:01:49" if successor == "blocked" else "00:00:11"
        leg = ET.SubElement(plan, "leg", mode="car", trav_time=planned_time)
        destination = "end-f" if successor == "free" else "end-b"
        ET.SubElement(leg, "route", type="links", start_link="return-b", end_link=destination,
                      trav_time=planned_time, vehicleRefId=vehicle).text = f"return-b approach {successor} {destination}"
        ET.SubElement(plan, "activity", type="work", link=destination, facility=destination,
                      x="200", y="10" if successor == "free" else "0")
    write_xml(root / "plans.xml", population, "population_v6.dtd")
    write_xml(root / "vehicles.xml", vehicles)
    write_xml(root / "facilities.xml", facilities, "facilities_v1.dtd")
    write_xml(root / "schedule.xml", ET.Element("transitSchedule"), "transitSchedule_v2.dtd")


def fixture_config(template, root, arm):
    config = ET.parse(template).getroot()
    overrides = {
        "braunschweigParking": {"enabled": "false"}, "vrbFare": {"enabled": "false"},
        "network": {"inputNetworkFile": "network.xml",
                    "laneDefinitionsFile": "lanes.xml" if arm == "lanes" else "null",
                    "inputChangeEventsFile": "changes.xml" if arm == "timed" else "null",
                    "timeVariantNetwork": str(arm == "timed").lower()},
        "plans": {"inputPlansFile": "plans.xml"}, "facilities": {"inputFacilitiesFile": "facilities.xml"},
        "vehicles": {"vehiclesFile": "vehicles.xml"}, "households": {"inputFile": "null"},
        "transit": {"transitScheduleFile": "schedule.xml", "vehiclesFile": "vehicles.xml"},
        "qsim": {"useLanes": str(arm == "lanes").lower(), "notifyAboutStuckVehicles": "true",
                 "stuckTime": "108001" if arm == "wait" else "10", "numberOfThreads": "1"},
        "controller": {"firstIteration": "0", "lastIteration": "0", "writeEventsInterval": "1", "compressionType": "gzip",
                       "overwriteFiles": "failIfDirectoryExists", "outputDirectory": str(root / arm)},
        "global": {"numberOfThreads": "1"},
    }
    for group, params in overrides.items():
        module = config.find(f"module[@name='{group}']")
        for key, value in params.items():
            param = module.find(f"param[@name='{key}']")
            if param is None:
                param = ET.SubElement(module, "param", name=key)
            param.set("value", value)
    write_xml(root / f"config-{arm}.xml", config, "config_v2.dtd")


def run(template, jar, root, java):
    root = root.resolve()
    root.mkdir(exist_ok=False, parents=True)
    inputs(root)
    for arm in ("control", "lanes", "wait", "timed"):
        fixture_config(template, root, arm)
        with (root / f"{arm}.log").open("w") as log:
            subprocess.run([java, "-Xmx1g", "-Dmatsim.useLocalDtds=true", "-cp", str(jar.resolve()),
                            "org.eqasim.braunschweig.RunSimulation", "--config-path", str(root / f"config-{arm}.xml")],
                           cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True)
    return summarize_fixture(root)


def summarize_fixture(root):
    results = {}
    for arm in ("control", "lanes", "wait", "timed"):
        path = root / arm / "output_events.xml.gz"
        with gzip.open(path, "rb") as stream:
            transfers = io.StringIO()
            counts = measure(event_attributes(stream), transfers)
        transfers.seek(0)
        rows = list(csv.DictReader(transfers))
        with gzip.open(path, "rb") as stream:
            entries = {}
            arrivals = {}
            for event in event_attributes(stream):
                if event["type"] == "entered link" and event["link"] == "free":
                    entries[event["vehicle"]] = float(event["time"])
                if event["type"] == "arrival":
                    arrivals[event["person"]] = float(event["time"])
        with gzip.open(path, "rb") as stream:
            hours, turns = summarize(event_attributes(stream), {"approach", "blocked", "free"}, {"approach"}, 108000)
        approach = hours["approach", 8]
        receiving = hours["blocked", 8]
        results[arm] = dict(counts=counts, transfers=rows, free_entries_s=entries, arrivals_s=arrivals,
                            approach_excess_s=approach["elapsed_s"] / approach["completed_entries"] - 10,
                            blocked_turns=turns["approach", "blocked", 8]["turns"],
                            free_turns=turns["approach", "free", 8]["turns"],
                            blocked_peak_vehicles=receiving["peak_vehicles"],
                            blocked_through_vehicle_seconds=receiving["through_occupancy_s"])
    control, lanes, wait = (results[name] for name in ("control", "lanes", "wait"))
    assert control["transfers"] and not wait["transfers"]
    for arm in results.values():
        assert arm["counts"]["person_arrivals"] == 5 and arm["counts"]["aborted_person_events"] == 0
        assert arm["counts"]["completed_trips"] == 5 and arm["counts"]["unfinished_trips"] == 0
        assert arm["blocked_turns"] == 3 and arm["free_turns"] == 2
        assert set(arm["free_entries_s"]) == {"3:car", "5:car"}
        assert all(r["from_link"] == "approach" and r["to_link"] == "blocked" for r in arm["transfers"])
    assert lanes["free_entries_s"]["3:car"] < control["free_entries_s"]["3:car"]
    assert wait["blocked_peak_vehicles"] == 1 < control["blocked_peak_vehicles"]
    assert results["timed"]["arrivals_s"]["3"] > control["arrivals_s"]["3"]
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared_config", type=Path)
    parser.add_argument("jar", type=Path)
    parser.add_argument("new_directory", type=Path)
    parser.add_argument("--java", default="java")
    args = parser.parse_args()
    print(json.dumps(run(args.prepared_config, args.jar, args.new_directory, args.java), indent=2))
