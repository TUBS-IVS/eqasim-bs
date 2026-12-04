"""Wiring test of eqasim's emission-events tool on an emissions view (issue #692).

Classification: wiring_proof. NOT a result. The HBEFA tables used here are the MATSim SAMPLE
tables, whose values are deliberately altered, and (pass B) copies of their rows under other
road-type names. Every emission number these runs write is meaningless and must never be quoted.
This driver therefore reads no emission value: it counts events, vehicles, links and times.

Tool under test: ``org.eqasim.core.components.emissions.RunComputeEmissionsEvents`` from the jar
the pipeline already builds. It loads the scenario from the config as it is, so the driver passes
the view's files as config overrides, and it writes into ``controller.outputDirectory``, so each
pass gets its own folder that holds a link to the archive's events. The archive is only read.

The tool replaces the road type of every link by its own rule (``SafeOsmHbefaMapping`` after a
pre-rule: no OSM class and every ``*_link`` class become ``unclassified``). The sample tables hold
one road-type family, so:

  A  the unchanged sample tables. Expected: the tool stops at the first road type they lack.
  B  wiring tables: every warm row of the sample tables repeated for every road type the tool's
     rule yields on this network, as replayed HERE with the port of ``OsmHbefaMapping``
     (``braunschweig.emissions.road_types``). If the tool then runs to the end, the replay named
     every road type the tool looked up; it does not prove the two agree link by link.

Standard library plus the repository's ``braunschweig.emissions.road_types``. Refuses to write
into an existing work folder.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import resource
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

TOOL_CLASS = "org.eqasim.core.components.emissions.RunComputeEmissionsEvents"
#: ``SafeOsmHbefaMapping.defaultType`` in eqasim-java-bs at ae6a10a.
EQASIM_DEFAULT_ROAD_TYPE = "URB/Access/30"
OSM_HIGHWAY_ATTRIBUTE = "osm:way:highway"
TABLE_FILES = {
    "cold_average": "sample_41_EFA_ColdStart_vehcat_2020average.csv",
    "warm_average": "sample_41_EFA_HOT_vehcat_2020average.csv",
    "cold_detailed": "sample_41_EFA_ColdStart_SubSegm_2020detailed.csv",
    "warm_detailed": "sample_41_EFA_HOT_SubSegm_2020detailed.csv",
}
TRAFFIC_SITUATION_COLUMN = "TrafficSit"
EMISSION_EVENT_TYPES = ("warmEmissionEvent", "coldEmissionEvent")
SECONDS_PER_DAY = 86400.0
README = (
    "wiring_proof (issue #692): computed with the MATSim SAMPLE tables, whose values are altered on\n"
    "purpose, and with copies of their rows under other road-type names. Every emission number below\n"
    "this folder is meaningless. Never quote one.\n"
)

_HEAD_ATTRIBUTE = re.compile(r'([\w:]+)="([^"]*)"')
_ATTRIBUTE_LINE = re.compile(r'<attribute name="([^"]+)"[^>]*>([^<]*)</attribute>')
_UNKNOWN_CLASS_LINE = re.compile(r"'([^']*)' not in hbefa map")
_FAILED_KEY = re.compile(r"Was not able to lookup emissions factor.*?efkey: ([^;]+); ([^;]+); ([^;]+); ([^;]+);")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def replay_road_types(network: Path, modes: frozenset[str], road_types_module) -> dict:
    """Replay the tool's road-type rule on every link; counts only."""
    all_links: Counter[str] = Counter()
    usable_links: Counter[str] = Counter()
    pre_rule = Counter()
    unknown_classes: Counter[str] = Counter()
    differs_from_port = Counter()
    head = None
    osm_class = None
    with gzip.open(network, "rt", encoding="utf-8") as reader:
        for line in reader:
            if "<link " in line:
                head = dict(_HEAD_ATTRIBUTE.findall(line))
                osm_class = None
            if head is not None and OSM_HIGHWAY_ATTRIBUTE in line:
                match = _ATTRIBUTE_LINE.search(line)
                if match and match.group(1) == OSM_HIGHWAY_ATTRIBUTE:
                    osm_class = match.group(2)
            if head is not None and ("</link>" in line or line.rstrip().endswith("/>") and "<link " in line):
                speed = float(head["freespeed"])
                usable = bool(modes.intersection(head.get("modes", "").split(",")))
                # Pre-rule of RunComputeEmissionsEvents (eqasim-java-bs ae6a10a), in its order.
                tool_class = osm_class
                if not tool_class or not tool_class.strip():
                    tool_class = "unclassified"
                    pre_rule["no_osm_class_to_unclassified"] += 1
                if "_link" in tool_class:
                    tool_class = "unclassified"
                    pre_rule["link_class_to_unclassified"] += 1
                    if usable:
                        pre_rule["link_class_to_unclassified_usable"] += 1
                if tool_class == "living_street":
                    tool_class = "living"
                    pre_rule["living_street_to_living"] += 1
                try:
                    road_type, _ = road_types_module.osm_hbefa_road_type(tool_class, speed)
                except road_types_module.UnmappedRoadClass:
                    road_type = EQASIM_DEFAULT_ROAD_TYPE
                    unknown_classes[tool_class] += 1
                all_links[road_type] += 1
                if usable:
                    usable_links[road_type] += 1
                    try:
                        port_type, _ = road_types_module.osm_hbefa_road_type(osm_class or "", speed)
                    except road_types_module.UnmappedRoadClass:
                        port_type = "<port: unmapped class>"
                    if port_type != road_type:
                        differs_from_port[osm_class or "<none>"] += 1
                head = None
    return {
        "links": sum(all_links.values()),
        "usable_links": sum(usable_links.values()),
        "road_types_all_links": dict(sorted(all_links.items())),
        "road_types_usable_links": dict(sorted(usable_links.items())),
        "pre_rule_replacements": dict(sorted(pre_rule.items())),
        "classes_on_the_tool_default_road_type": dict(sorted(unknown_classes.items())),
        "usable_links_typed_differently_from_the_port_by_osm_class": dict(sorted(differs_from_port.items())),
    }


def write_wiring_tables(sample_dir: Path, target_dir: Path, road_types: list[str]) -> dict:
    """Copy the cold tables; repeat every warm row once per road type. Returns row counts."""
    target_dir.mkdir(parents=True)
    (target_dir / "WIRING_TABLES_README.txt").write_text(README, encoding="utf-8")
    counts = {}
    for key, name in TABLE_FILES.items():
        source = sample_dir / name
        target = target_dir / ("wiring_" + name)
        raw = source.read_bytes()
        if not key.startswith("warm"):
            target.write_bytes(raw)
            counts[key] = {"file": target.name, "rows": raw.count(b"\n") - 1, "copied_unchanged": True}
            continue
        text = raw.decode("latin-1")
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(newline)
        header = lines[0].split(";")
        column = header.index(TRAFFIC_SITUATION_COLUMN)
        rows = [line.split(";") for line in lines[1:] if line]
        families = {"/".join(row[column].split("/")[:3]) for row in rows}
        if len(families) != 1:
            raise ValueError(f"{source} holds {sorted(families)}; the wiring tables expect one road-type family")
        out = [lines[0]]
        for road_type in road_types:
            for row in rows:
                copy = list(row)
                copy[column] = road_type + "/" + row[column].split("/", 3)[3]
                out.append(";".join(copy))
        target.write_bytes((newline.join(out) + newline).encode("latin-1"))
        counts[key] = {"file": target.name, "rows": len(out) - 1, "sample_rows": len(rows),
                       "sample_road_type_family": sorted(families)[0], "road_types": len(road_types)}
    return counts


def run_tool(args, pass_dir: Path, tables: dict[str, Path]) -> dict:
    pass_dir.mkdir(parents=True)
    os.symlink(args.archive_events.resolve(), pass_dir / "output_events.xml.gz")
    command = [
        str(args.java), f"-Xmx{args.memory}", "-cp", str(args.jar), TOOL_CLASS,
        "--config-path", str(args.view / "output_config.xml"),
        "--hbefa-cold-avg", str(tables["cold_average"]),
        "--hbefa-hot-avg", str(tables["warm_average"]),
        "--hbefa-cold-detailed", str(tables["cold_detailed"]),
        "--hbefa-hot-detailed", str(tables["warm_detailed"]),
        f"--config:controller.outputDirectory={pass_dir}",
        f"--config:network.inputNetworkFile={args.view / 'output_network.xml.gz'}",
        f"--config:vehicles.vehiclesFile={args.view / 'output_vehicles.xml.gz'}",
        f"--config:transit.transitScheduleFile={args.view / 'output_transitSchedule.xml.gz'}",
        f"--config:transit.vehiclesFile={args.view / 'output_transitVehicles.xml.gz'}",
        "--config:plans.inputPlansFile=null",
        "--config:facilities.inputFacilitiesFile=null",
    ]
    log_path = pass_dir / "tool.log"
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    with log_path.open("wb") as log:
        exit_code = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, cwd=pass_dir).returncode
    seconds = time.monotonic() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    unknown = Counter()
    failed_key = None
    with log_path.open(encoding="utf-8", errors="replace") as log:
        for line in log:
            match = _UNKNOWN_CLASS_LINE.search(line)
            if match:
                unknown[match.group(1)] += 1
            if failed_key is None:
                match = _FAILED_KEY.search(line)
                if match:
                    # vehicle category, pollutant NAME, road type, traffic situation: no value.
                    failed_key = [part.strip() for part in match.groups()]
    return {
        "arguments": [part.replace(str(Path.home()), "~") for part in command[1:]],
        "exit_code": exit_code,
        "seconds": round(seconds, 1),
        "peak_resident_memory_gb_of_all_children_so_far": round(after.ru_maxrss / 1024 / 1024, 2),
        "child_cpu_seconds": round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 1),
        "log_lines_class_not_in_hbefa_map": dict(sorted(unknown.items())),
        "first_lookup_without_answer": failed_key,
    }


def scan_events(path: Path) -> dict:
    """Count events by type; for emission events vehicles, links, times and attribute NAMES only."""
    types: Counter[str] = Counter()
    vehicles: dict[str, set] = {name: set() for name in EMISSION_EVENT_TYPES}
    links: dict[str, set] = {name: set() for name in EMISSION_EVENT_TYPES}
    after_midnight: Counter[str] = Counter()
    attribute_names: dict[str, set] = {name: set() for name in EMISSION_EVENT_TYPES}
    time_range: dict[str, list] = {}
    truncated = False
    try:
        with gzip.open(path, "rt", encoding="utf-8") as reader:
            for line in reader:
                if "<event " not in line:
                    continue
                marker = line.find(' type="')
                if marker < 0:
                    continue
                event_type = line[marker + 7:line.index('"', marker + 7)]
                types[event_type] += 1
                if event_type in vehicles:
                    attributes = dict(_HEAD_ATTRIBUTE.findall(line))
                    vehicles[event_type].add(attributes.get("vehicleId"))
                    links[event_type].add(attributes.get("linkId"))
                    moment = float(attributes["time"])
                    bounds = time_range.setdefault(event_type, [moment, moment])
                    bounds[0], bounds[1] = min(bounds[0], moment), max(bounds[1], moment)
                    if moment >= SECONDS_PER_DAY:
                        after_midnight[event_type] += 1
                    attribute_names[event_type].update(attributes)
    except (EOFError, OSError, gzip.BadGzipFile):
        truncated = True
    emission = {}
    for name in EMISSION_EVENT_TYPES:
        if types.get(name):
            emission[name] = {
                "events": types[name],
                "distinct_vehicles": len(vehicles[name]),
                "distinct_links": len(links[name]),
                "first_time_seconds": time_range[name][0],
                "last_time_seconds": time_range[name][1],
                "events_from_24h_on": after_midnight[name],
                "attribute_names": sorted(attribute_names[name]),
            }
    return {
        "path": str(path).replace(str(Path.home()), "~"),
        "bytes": path.stat().st_size,
        "file_ends_early": truncated,
        "events": sum(types.values()),
        "events_by_type": dict(sorted(types.items())),
        "emission_events": emission,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", type=Path, required=True, help="tree that holds the braunschweig package")
    parser.add_argument("--view", type=Path, required=True, help="emissions view of braunschweig.emissions.inputs")
    parser.add_argument("--archive-events", type=Path, required=True)
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--java", type=Path, required=True)
    parser.add_argument("--sample-tables", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--memory", default="8g")
    parser.add_argument("--emitting-network-modes", default="car,truck")
    args = parser.parse_args(argv)
    for path in (args.archive_events, args.jar, args.java, args.view / "output_config.xml",
                 *[args.sample_tables / name for name in TABLE_FILES.values()]):
        if not path.is_file():
            parser.error(f"input file not found: {path}")
    if args.work.exists():
        parser.error(f"refusing to write into the existing folder {args.work}")
    sys.path.insert(0, str(args.repo))
    from braunschweig.emissions import road_types as road_types_module  # noqa: E402

    args.work.mkdir(parents=True)
    (args.work / "WIRING_PROOF_README.txt").write_text(README, encoding="utf-8")
    modes = frozenset(mode for mode in args.emitting_network_modes.split(",") if mode)
    result = {
        "classification": "wiring_proof",
        "tool": TOOL_CLASS,
        "inputs": {
            "jar": {"path": str(args.jar), "sha256": sha256_of(args.jar)},
            "view_network_sha256": sha256_of(args.view / "output_network.xml.gz"),
            "view_config_sha256": sha256_of(args.view / "output_config.xml"),
            "view_vehicles_sha256": sha256_of(args.view / "output_vehicles.xml.gz"),
            "archive_events": {"path": str(args.archive_events), "bytes": args.archive_events.stat().st_size},
            "sample_tables_sha256": {key: sha256_of(args.sample_tables / name) for key, name in TABLE_FILES.items()},
            "road_types_module_sha256": sha256_of(Path(road_types_module.__file__)),
        },
    }
    replay = replay_road_types(args.view / "output_network.xml.gz", modes, road_types_module)
    result["replayed_tool_road_types"] = replay
    print(f"[events-wiring] replay: {len(replay['road_types_all_links'])} road types on {replay['links']} links",
          flush=True)

    sample = {key: args.sample_tables / name for key, name in TABLE_FILES.items()}
    result["pass_a_sample_tables"] = run_tool(args, args.work / "pass_a_sample_tables", sample)
    print(f"[events-wiring] pass A exit {result['pass_a_sample_tables']['exit_code']}", flush=True)

    tables_dir = args.work / "wiring_tables"
    result["wiring_tables"] = write_wiring_tables(args.sample_tables, tables_dir, sorted(replay["road_types_all_links"]))
    wiring = {key: tables_dir / ("wiring_" + name) for key, name in TABLE_FILES.items()}
    result["pass_b_wiring_tables"] = run_tool(args, args.work / "pass_b_wiring_tables", wiring)
    print(f"[events-wiring] pass B exit {result['pass_b_wiring_tables']['exit_code']}", flush=True)

    result["archive_events_scan"] = scan_events(args.archive_events)
    for name in ("pass_a_sample_tables", "pass_b_wiring_tables"):
        output = args.work / name / "output_emissions_events.xml.gz"
        result[name]["output"] = scan_events(output) if output.is_file() else None
    archive_types = result["archive_events_scan"]["events_by_type"]
    output_b = result["pass_b_wiring_tables"]["output"]
    if output_b:
        other = {key: count for key, count in output_b["events_by_type"].items() if key not in EMISSION_EVENT_TYPES}
        result["pass_b_wiring_tables"]["output_repeats_every_archive_event"] = other == archive_types
        result["pass_b_wiring_tables"]["output_bytes_over_archive_events_bytes"] = round(
            output_b["bytes"] / args.archive_events.stat().st_size, 3)
    replayed_unknown = replay["classes_on_the_tool_default_road_type"]
    result["replay_matches_the_tool_log_on_unknown_classes"] = (
        replayed_unknown == result["pass_b_wiring_tables"]["log_lines_class_not_in_hbefa_map"])
    (args.work / "events_tool_wiring_result.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("WIRING_RESULT_BEGIN")
    print(json.dumps(result, indent=2, sort_keys=True))
    print("WIRING_RESULT_END")
    return 0


if __name__ == "__main__":
    sys.exit(main())
