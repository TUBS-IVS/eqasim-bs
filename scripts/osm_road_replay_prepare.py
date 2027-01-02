"""Evaluation-only synpp alias binding frozen archives to matsim.simulation.run."""

import gzip
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from scripts import audit_osm_road_replay_routes as routes


FILES = {
    ("network", "inputNetworkFile"): "output_network.xml.gz",
    ("plans", "inputPlansFile"): "output_plans.xml.gz",
    ("facilities", "inputFacilitiesFile"): "output_facilities.xml.gz",
    ("households", "inputFile"): "output_households.xml.gz",
    ("vehicles", "vehiclesFile"): "output_vehicles.xml.gz",
    ("transit", "transitScheduleFile"): "output_transitSchedule.xml.gz",
    ("transit", "vehiclesFile"): "output_transitVehicles.xml.gz",
}
ROAD_FILES = {"static": None, "lanes": "laneDefinitionsFile", "timed": "inputChangeEventsFile"}


def configure(context):
    context.config("osm_replay_archive")
    context.config("osm_replay_arm")
    context.config("osm_replay_candidate_config", "")
    context.config("matsim_last_iteration")
    context.config("matsim_threads")
    context.config("matsim_qsim_threads")


def parameter(config, group, key):
    item = config.find(f"module[@name='{group}']/param[@name='{key}']")
    if item is None:
        raise ValueError(f"Missing MATSim parameter {group}.{key}")
    return item


def mode_parameter_file(config, archive):
    """The file with the mode parameters that the archived config names, if any.

    Archives before ADR-0318 name none; their replay uses the values built into the jar.
    """
    named = config.find("module[@name='eqasim']/param[@name='modeParametersPath']")
    if named is None or named.get("value") in (None, "", "null"):
        return {}
    return {("eqasim", "modeParametersPath"): archive / named.get("value")}


def bind(context):
    archive = Path(context.config("osm_replay_archive")).resolve(strict=True)
    output = archive / "matsim_output"
    arm = context.config("osm_replay_arm")
    if arm not in {"control", "wait", *ROAD_FILES}:
        raise ValueError(f"Unknown replay arm {arm}")
    config_path = output / "output_config.xml"
    config = ET.parse(config_path).getroot()
    files = {key: output / name for key, name in FILES.items()}
    for group, key in [("braunschweigParking", "tariffsPath"), ("vrbFare", "fareModelPath"),
                       ("vrbFare", "lineScopesPath")]:
        if (config.find(f"module[@name='{group}']") is not None
                and parameter(config, group, "enabled").get("value") == "true"):
            files[group, key] = archive / parameter(config, group, key).attrib["value"]
    files.update(mode_parameter_file(config, archive))
    expected = {
        ("eqasim", "sampleSize"): "1.0", ("global", "randomSeed"): "1234",
        ("qsim", "removeStuckVehicles"): "false", ("qsim", "stuckTime"): "10.0",
        ("qsim", "useLanes"): "false", ("network", "timeVariantNetwork"): "false",
        ("qsim", "endTime"): "30:00:00", ("controller", "firstIteration"): "0",
        ("global", "numberOfThreads"): str(context.config("matsim_threads")),
        ("qsim", "numberOfThreads"): str(context.config("matsim_qsim_threads")),
    }
    for (group, key), value in expected.items():
        if parameter(config, group, key).get("value") != value:
            raise ValueError(f"Archive differs at {group}.{key}, expected {value}")
    if context.config("matsim_last_iteration") != 0:
        raise ValueError("A fixed replay requires exactly one mobsim iteration")
    sources = {"effective_config": config_path, "route_checker": Path(routes.__file__)}
    if arm in ROAD_FILES:
        sources["archived_network"] = files["network", "inputNetworkFile"]
        candidate = Path(context.config("osm_replay_candidate_config")).resolve(strict=True)
        sources["candidate_config"] = candidate
        candidate_xml = ET.parse(candidate).getroot()
        for key in ["inputNetworkFile", ROAD_FILES[arm]]:
            if key:
                relative = parameter(candidate_xml, "network", key).attrib["value"]
                if relative == "null":
                    raise ValueError(f"Candidate does not contain {key} for arm {arm}")
                files["network", key] = candidate.parent / relative
        if arm == "lanes":
            parameter(config, "qsim", "useLanes").set("value", "true")
        if arm == "timed":
            parameter(config, "network", "timeVariantNetwork").set("value", "true")
    if arm == "wait":
        # Longer than the fixed 30-hour horizon; storage can clear normally.
        parameter(config, "qsim", "stuckTime").set("value", "108001")
    for (group, key), path in files.items():
        parameter(config, group, key).set("value", str(path.resolve(strict=True)))
    parameter(config, "qsim", "notifyAboutStuckVehicles").set("value", "true")
    parameter(config, "controller", "lastIteration").set("value", "0")
    parameter(config, "controller", "outputDirectory").set("value", "simulation_output")
    # firstIteration == lastIteration disables the between-iteration replanning step.
    # eqasim's single-plan startup check still requires a configured DMC strategy.
    sources.update({f"{group}.{key}": p for (group, key), p in files.items()})
    return config, sources


def fingerprints(files):
    result = {}
    for name, path in files.items():
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result[name] = digest.hexdigest()
    return result


def validate(context):
    _, files = bind(context)
    return fingerprints(files)


def execute(context):
    root = Path(context.path())
    config, files = bind(context)
    # Keep external input digests in the stage output. A file replaced at the same
    # path must change the content digest seen by the downstream simulation.
    (root / "input_sha256.json").write_text(json.dumps(fingerprints(files), indent=2), encoding="utf-8")
    with gzip.open(root / "incompatible_routes.csv.gz", "wt", encoding="utf-8", newline="") as out:
        report = routes.audit(files["network.inputNetworkFile"], files["plans.inputPlansFile"],
                              files.get("network.laneDefinitionsFile"), out, files.get("archived_network"),
                              files["transit.transitScheduleFile"])
    (root / "route_audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if report["incompatible_legs"]:
        raise ValueError(f"{report['incompatible_legs']} incompatible fixed legs; see {root}/incompatible_routes.csv.gz")
    if report["incompatible_transit_routes"] or report["incompatible_stop_links"]:
        raise ValueError(f"Frozen transit service is incompatible with replay network; see {root}/route_audit.json")
    name = "replay_config.xml"
    with (root / name).open("wb") as stream:
        stream.write(b'<?xml version="1.0" encoding="utf-8"?>\n'
                     b'<!DOCTYPE config SYSTEM "http://www.matsim.org/files/dtd/config_v2.dtd">\n')
        ET.ElementTree(config).write(stream, encoding="utf-8")
    return name
