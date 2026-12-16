"""Reproduce the legacy OSM-to-prepared-scenario control with real Java stages."""

import argparse
import gzip
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import geopandas as gpd
from shapely.geometry import box

from braunschweig.matsim import initial_mode_choice
from braunschweig.matsim.scenario import supply_gtfs
from braunschweig.matsim.scenario.day_end_margin import KEY_ROUTED_CHECK
from braunschweig.matsim.simulation import frozen_pt_walk_lift, plan_check, prepare
from matsim.scenario.supply import osm, processed

FIXTURE = Path(__file__).resolve().parent
CRS = "EPSG:25832"
GTFS_STAGE = "matsim.scenario.supply.gtfs"
# pt2matsim writes Java mode sets in an order that can vary between JVMs.
LINK_MODES = re.compile(rb'(<link\b[^>]*\bmodes=")([^"]+)(")')
OPTIONS = {
    "osm_road_enrichment": False,
    "pt2matsim_bus_precheck": False,
    "data_path": str(FIXTURE),
    "gtfs_date": "20261208",
    supply_gtfs.KEY_NEXT_DAY_HOURS: 6,
    "java_memory": "1G",
    "processes": 1,
    "matsim_threads": 1,
    "output_prefix": "fixture_",
    "sampling_rate": 1.0,
    "random_seed": 1234,
    "large_facility_access_enabled": False,
    "freight_enabled": False,
    KEY_ROUTED_CHECK: False,
    initial_mode_choice.KEY_ENABLED: False,
    frozen_pt_walk_lift.KEY_ENABLED: False,
    plan_check.KEY_ENABLED: False,
}


class FixtureContext:
    """Provide configured options and materialized upstream stage results."""

    def __init__(self, path, inputs, java):
        self.cache_path = str(path)
        path.mkdir()
        self.inputs = inputs
        self.settings = {}
        self.options = {**OPTIONS, "java_binary": java}

    def config(self, key, *default, volatile=False):
        if default or key in self.options:
            self.settings[key] = self.options.get(key, default[0] if default else None)
        return self.settings[key]

    def stage(self, name):
        return self.inputs[name][1]

    def path(self, name=None):
        return self.cache_path if name is None else self.inputs[name][0].as_posix()


def describe_run(paths):
    """Hash the files and require a connected, actually mapped bus route."""
    hashes = {"gzip_sha256": {}, "decompressed_sha256": {}, "comparison_sha256": {}}
    for label, path in paths.items():
        if path.suffix == ".gz":
            compressed = path.read_bytes()
            xml = gzip.decompress(compressed)
            hashes["gzip_sha256"][label] = hashlib.sha256(compressed).hexdigest()
            hashes["decompressed_sha256"][label] = hashlib.sha256(xml).hexdigest()
            if label.endswith("_network"):
                xml = LINK_MODES.sub(
                    lambda match: match[1] + b",".join(sorted(match[2].split(b","))) + match[3], xml
                )
            hashes["comparison_sha256"][label] = hashlib.sha256(xml).hexdigest()

    prepared = paths["config"].parent
    config = ET.parse(paths["config"])
    references = {}
    for module in config.findall("module"):
        for param in module.findall("param"):
            value = param.attrib["value"]
            if value.endswith((".xml", ".xml.gz")):
                relative = Path(value)
                if relative.is_absolute() or ".." in relative.parts or not (prepared / relative).is_file():
                    raise ValueError(f"{module.attrib['name']}.{param.attrib['name']}: {value} is not a local input")
                references[f"{module.attrib['name']}.{param.attrib['name']}"] = value
    needed_files = {f"fixture_{name}.xml.gz" for name in (
        "network", "transit_schedule", "transit_vehicles", "population", "households", "facilities", "vehicles",
    )}
    if not needed_files <= set(references.values()):
        raise ValueError(f"Missing scenario references: {needed_files - set(references.values())}")

    with gzip.open(paths["prepared_network"], "rb") as stream:
        links = {link.attrib["id"]: link.attrib for link in ET.parse(stream).findall("./links/link")}
    with gzip.open(paths["prepared_schedule"], "rb") as stream:
        schedule = ET.parse(stream)
    routes = schedule.findall("./transitLine/transitRoute")
    if len(routes) != 1 or len(routes[0].findall("./departures/departure")) != 1:
        raise ValueError("Expected one bus route with one departure")
    route_links = [links[link.attrib["refId"]] for link in routes[0].findall("./route/link")]
    if len(route_links) < 2 or any(a["to"] != b["from"] for a, b in zip(route_links, route_links[1:])):
        raise ValueError("The mapped bus route has no connected network path")
    if not all(stop.attrib["linkRefId"] in links for stop in schedule.findall("./transitStops/stopFacility")):
        raise ValueError("A transit stop has no prepared network link")

    return {**hashes, "relative_config_references": references}


def materialize_inputs(root, pt2matsim_jar, eqasim_jar, fixture=FIXTURE):
    root.mkdir()
    osm_input = root / "osm-input"
    osm_input.mkdir()
    (osm_input / "output.osm.gz").write_bytes(gzip.compress((fixture / "roads.osm").read_bytes(), mtime=0))
    gtfs_input = root / "gtfs-input"
    shutil.copytree(fixture / "gtfs", gtfs_input / "output")
    # The runtime expects the pt2matsim jar at this location below its stage directory.
    pt_target = root / "runtime" / "pt2matsim" / "target"
    pt_target.mkdir(parents=True)
    shutil.copyfile(pt2matsim_jar, pt_target / "pt2matsim-22.3-shaded.jar")
    zone = gpd.GeoDataFrame({"zone": ["1"]}, geometry=[box(602000, 5789000, 604000, 5792000)], crs=CRS)
    inputs = {
        "data.osm.cleaned": (osm_input, "output.osm.gz"),
        "data.gtfs.cleaned": (gtfs_input, None),
        "data.spatial.iris": (None, SimpleNamespace(crs=CRS)),
        "braunschweig.data.vrb.zones": (None, zone),
        "matsim.runtime.java": (None, None),
        "matsim.runtime.git": (None, None),
        "matsim.runtime.maven": (None, None),
        "matsim.runtime.pt2matsim": (root / "runtime", None),
        "matsim.runtime.eqasim": (eqasim_jar.parent, eqasim_jar.name),
    }
    for name in ("population", "households", "vehicles", "facilities"):
        filename = f"{name}.xml.gz"
        (root / filename).write_bytes(gzip.compress((fixture / f"{name}.xml").read_bytes(), mtime=0))
        inputs[f"matsim.scenario.{name}"] = (root, filename)
    return inputs


def run(root, pt2matsim_jar, eqasim_jar, java):
    inputs = materialize_inputs(root, pt2matsim_jar, eqasim_jar)
    for stage, module, directory in (
        ("matsim.scenario.supply.osm", osm, "converted"),
        (GTFS_STAGE, supply_gtfs, "timetable"),
        ("matsim.scenario.supply.processed", processed, "mapped"),
        ("matsim.simulation.prepare", prepare, "prepared"),
    ):
        path = root / directory
        context = FixtureContext(path, inputs, java)
        module.configure(context)
        inputs[stage] = (path, module.execute(context))
    return describe_run({
        "converted_network": root / "converted" / "network.xml.gz",
        "mapped_network": root / "mapped" / "network.xml.gz",
        "mapped_schedule": root / "mapped" / "schedule.xml.gz",
        "prepared_network": root / "prepared" / "fixture_network.xml.gz",
        "prepared_schedule": root / "prepared" / "fixture_transit_schedule.xml.gz",
        "config": root / "prepared" / inputs["matsim.simulation.prepare"][1],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pt2matsim-jar", required=True, type=Path)
    parser.add_argument("--eqasim-jar", required=True, type=Path)
    parser.add_argument("--java", default="java")
    parser.add_argument("--out", required=True, type=Path, help="New directory for two independent runs")
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir()
    results = []
    for index in (1, 2):
        result = run(output / f"run{index}", args.pt2matsim_jar.resolve(), args.eqasim_jar.resolve(), args.java)
        (output / f"run{index}.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        results.append(result)
    frozen = json.loads((FIXTURE / "off_reference.json").read_text(encoding="utf-8"))
    for index, result in enumerate(results, start=1):
        diff = [key for key, value in frozen.items() if result[key] != value]
        if diff:
            sys.exit(f"OFF run {index} disagrees with off_reference.json in {diff}. See {output / f'run{index}.json'}.")
    print(json.dumps(frozen, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
