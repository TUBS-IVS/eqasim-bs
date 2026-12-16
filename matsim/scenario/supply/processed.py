from collections import Counter, defaultdict
from contextlib import ExitStack
import gzip
import json
import logging
import os.path
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

import matsim.runtime.pt2matsim as pt2matsim

from braunschweig import synpp_tokens
from braunschweig.matsim.scenario import network_speed_cap, osm_road_attributes, osm_road_source, sumo_config

# Helpers whose code this stage runs (ADR-0194): ``pt2matsim`` is a declared stage it runs as a library
# (``pt2matsim.run``), so the DAG edge covers its output, not this code. The rest is what ``pt2matsim``
# imports and runs (the Git, Java and Maven launchers and the JVM watchdog), hashed by name.
_HELPER_MODULES = (pt2matsim, osm_road_source, sumo_config, osm_road_attributes, network_speed_cap)
_DEFERRED_HELPER_MODULE_NAMES = (
    "matsim.runtime.git",
    "matsim.runtime.java",
    "matsim.runtime.maven",
    "matsim.runtime.process_watchdog",
)
_SUMO_ASSIGNMENTS = {"bus": ("bus",), "tram": ("tram",), "rail": ("rail", "light_rail"),
                     "subway": ("subway",)}
_PRECHECK = "pt2matsim_bus_precheck"
_MAPPER = "org.matsim.pt2matsim.run.PublicTransitMapper"
_BUS_SOURCE = Path(__file__).with_name("BusReachability.java")
_ROUTER_PATCH = Path(__file__).with_name("ScheduleRoutersStandard.patch")
_ROUTER_SHA256 = "9058293b96692ed4cc293da66934282893f6bd95823d0f67682db47f5ff6175e"

def configure(context):
    context.stage("matsim.runtime.java")
    context.stage("matsim.runtime.pt2matsim")

    context.stage("matsim.scenario.supply.osm")
    context.stage("matsim.scenario.supply.gtfs")

    context.config("data_path")
    # Execution detail, not scientific config: changing it must not devalidate cached stages (upstream eqasim-france #438)
    context.config("processes", volatile = True)
    # MATSim CPU thread budget for the pt2matsim PublicTransitMapper. The PT
    # mapping is CPU-bound, so it should use the (potentially higher) MATSim
    # thread budget rather than the memory-bound synthesis worker count. Defaults
    # to None -> fall back to "processes", so existing configs are unchanged.
    # Declared here because the two-arg default form is only allowed in
    # configure(); execute() reads it with the one-arg form. pt2matsim mapping is
    # deterministic w.r.t. thread count, so the output network/schedule is
    # unchanged regardless of the value.
    context.config("matsim_threads", None)
    context.config("osm_road_enrichment", True)
    context.config(_PRECHECK, True)
    context.config(sumo_config.BUILDER_KEY, sumo_config.PT2MATSIM)

    # synpp scopes config per stage (issue #229): this stage's execute() calls
    # pt2matsim.run(), which reads pt2matsim_version and the java.run options from
    # THIS stage's context. Delegate to the helper's own configure() so the
    # declares cannot drift from what it actually reads -- without this the run
    # raises 'Config option pt2matsim_version is not requested' as soon as this
    # stage's cache is devalidated (2026-08-20 night run, eqasim-java 2.3.0 bump).
    pt2matsim.configure(context)

def validate(context):
    """Hash the helper modules this stage runs into the stage token (ADR-0194)."""
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    if _precheck_enabled(context):
        token["bus_precheck"] = {p.name: synpp_tokens.text_file_sha256(p)
                                 for p in (_BUS_SOURCE, _ROUTER_PATCH)}
    return token


def _precheck_enabled(context):
    enabled = context.config(_PRECHECK)
    if not isinstance(enabled, bool):
        raise ValueError(f"{_PRECHECK} must be a boolean")
    if enabled and context.config("pt2matsim_version") != "22.3":
        raise ValueError(f"{_PRECHECK} requires pt2matsim 22.3")
    return enabled


def _run_mapper(context):
    """Keep the original main class and a single JAR, including for the accelerated router."""
    if not _precheck_enabled(context):
        return pt2matsim.run(context, _MAPPER, ["config.xml"])

    from matsim.runtime import git, java

    checkout = Path(context.path("matsim.runtime.pt2matsim")).resolve() / "pt2matsim"
    router = checkout / "src/main/java/org/matsim/pt2matsim/mapping/networkRouter/ScheduleRoutersStandard.java"
    stock = checkout / "target/pt2matsim-22.3-shaded.jar"
    if not router.is_file() or synpp_tokens.text_file_sha256(router) != _ROUTER_SHA256:
        raise ValueError(f"{_PRECHECK} requires the original v22.3 router source at {router}. "
                         "Rebuild the runtime stage or disable the precheck for a JAR-only runtime.")

    # Never patch a shared upstream checkout. An extra classpath entry or a different
    # main class changed tied bus routes in a full-region replay.
    with TemporaryDirectory(dir=Path(context.path()).resolve()) as tmp:
        work = Path(tmp)
        local = work / router.name
        local.write_bytes(router.read_text(encoding="utf-8").encode("utf-8"))
        patch = work / _ROUTER_PATCH.name
        patch.write_bytes(_ROUTER_PATCH.read_text(encoding="utf-8").encode("utf-8"))
        git.run(context, ["apply", "--no-index", "--unidiff-zero", patch.name], cwd=work)
        java.run(context, "-m", ["jdk.compiler/com.sun.tools.javac.Main", "-proc:none",
                                 "-cp", stock, "-d", work, _BUS_SOURCE.resolve(), local], str(stock))
        mapper = work / stock.name
        shutil.copyfile(stock, mapper)
        java.run(context, "-m", ["jdk.jartool/sun.tools.jar.Main", "--update", "--file",
                                 mapper, "-C", work, "org"], str(stock))
        java.run(context, _MAPPER, ["config.xml"], str(mapper))

def _sumo_mapper_config(content):
    """Replace the v22.3 assignments by schedule mode, including the missing tram assignment."""
    root = ET.fromstring(content)
    module = root.find("module[@name='PublicTransitMapping']")
    if module is None:
        raise ValueError("Missing PublicTransitMapping module in pt2matsim template")
    for assignment in module.findall("parameterset[@type='transportModeAssignment']"):
        if assignment.find("param[@name='scheduleMode']").get("value") in _SUMO_ASSIGNMENTS:
            module.remove(assignment)
    for schedule_mode, network_modes in _SUMO_ASSIGNMENTS.items():
        assignment = ET.SubElement(module, "parameterset", type="transportModeAssignment")
        ET.SubElement(assignment, "param", name="networkModes", value=",".join(network_modes))
        ET.SubElement(assignment, "param", name="scheduleMode", value=schedule_mode)
    # Cleanup otherwise strips e.g. bike from unused SUMO links.
    module.find("param[@name='modesToKeepOnCleanUp']").set(
        "value", "car,car_passenger,truck,bike,bus,tram,rail,light_rail,subway,pt")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE config SYSTEM "http://www.matsim.org/files/dtd/config_v2.dtd">\n'
            + ET.tostring(root, encoding="unicode"))


def _restore_turns(path, turns, mapped):
    """pt2matsim 22.3 drops MATSim's typed turn attributes while rewriting links."""
    if not turns:
        return 0
    for key, (pair, attribute) in turns.items():
        if key not in mapped or mapped[key][0] != pair:
            raise ValueError(f"Mapper dropped or moved restricted link {key!r}")
        for mode, sequences in json.loads(attribute.text).items():
            for sequence in sequences:
                previous = None
                for target in (key, *sequence):
                    if target not in mapped or mode not in mapped[target][1]:
                        raise ValueError(f"Mapper broke {mode} restriction from {key!r} at {target!r}")
                    start, end = mapped[target][0]
                    if previous is not None and previous != start:
                        raise ValueError(f"Disconnected restriction from {key!r} at {target!r}")
                    previous = end

    def restore(link):
        key = link.attrib["id"]
        if key in turns:
            _, attribute = turns[key]
            attributes = link.find("attributes")
            if attributes is None:
                attributes = ET.SubElement(link, "attributes")
            current = attributes.find("attribute[@name='disallowedNextLinks']")
            if current is None:
                attributes.append(attribute)
            elif current.attrib != attribute.attrib or json.loads(current.text) != json.loads(attribute.text):
                raise ValueError(f"Conflicting turn restrictions on mapped link {key!r}")
        return True

    output = path.with_suffix(".turns.gz")
    with ExitStack() as stack:
        source = stack.enter_context(gzip.open(path, "rb"))
        osm_road_attributes._rewrite_links(source, osm_road_attributes._gzip_writer(stack, output), restore)
    output.replace(path)
    return len(turns)


def _mapping_report(input_network, input_schedule, directory):
    """Check paths against both networks because the mapper can add the schedule mode."""
    expected = Counter(route.findtext("transportMode") for route in osm_road_source._xml_records(
        input_schedule, "transitSchedule", {2: {"transitRoute"}}))
    routes = []
    required = defaultdict(set)
    for route in osm_road_source._xml_records(directory / "schedule.xml.gz", "transitSchedule",
                                              {2: {"transitRoute"}}):
        mode = route.findtext("transportMode")
        refs = [link.attrib["refId"] for link in route.iterfind("route/link")]
        if not mode or not refs:
            raise ValueError(f"Unmapped transit route {route.get('id')!r}")
        routes.append((route.attrib["id"], mode, refs))
        for key in refs:
            required[key].add(mode)
    counts = Counter(mode for _, mode, _ in routes)
    if counts != expected:
        raise ValueError(f"PT mapping changed route counts by mode: {expected} -> {counts}")

    artificial = set()
    original, endpoints = {}, {}
    turns, turn_links, mapped = {}, set(), {}
    for path in (input_network, directory / "network.xml.gz"):
        for link in osm_road_source._xml_records(path, "network", {2: {"node", "link"}}):
            if link.tag != "link":
                continue
            key = link.attrib["id"]
            pair = link.attrib["from"], link.attrib["to"]
            if path == input_network:
                attribute = link.find("attributes/attribute[@name='disallowedNextLinks']")
                if attribute is not None:
                    turns[key] = pair, attribute
                    turn_links.add(key)
                    for sequences in json.loads(attribute.text).values():
                        for sequence in sequences:
                            turn_links.update(sequence)
            if key not in required and (path == input_network or key not in turn_links):
                continue
            modes = {value.strip() for value in link.attrib["modes"].split(",")}
            if path != input_network and key in turn_links:
                mapped[key] = pair, modes
                if key not in required:
                    continue
            if path == input_network:
                original[key] = pair
            else:
                endpoints[key] = pair
                if "artificial" in modes:
                    if key in original:
                        raise ValueError(f"Artificial transit link collides with network link {key!r}")
                    artificial.add(key)
                elif original.get(key) != pair:
                    raise ValueError(f"Mapper changed or invented transit link {key!r}")
            for mode in required[key]:
                allowed = (mode,) if key in artificial else _SUMO_ASSIGNMENTS.get(mode, (mode,))
                if modes.isdisjoint(allowed):
                    raise ValueError(f"Transit link {key!r} in {path} does not permit {mode!r}")
    fallbacks = Counter()
    for route_id, mode, refs in routes:
        previous = None
        for key in refs:
            if key not in endpoints:
                raise ValueError(f"Missing link {key!r} on {mode} route {route_id!r}")
            start, end = endpoints[key]
            if previous is not None and previous != start:
                raise ValueError(f"Disconnected {mode} route {route_id!r} at link {key!r}")
            previous = end
        if not artificial.isdisjoint(refs):
            fallbacks[mode] += 1
    report = {
        "restricted_links": _restore_turns(directory / "network.xml.gz", turns, mapped),
        "artificial_links": len(artificial),
        "by_mode": {mode: {"routes": count, "routes_without_artificial": count - fallbacks[mode],
                           "routes_with_artificial": fallbacks[mode],
                           "share_with_artificial": fallbacks[mode] / count}
                    for mode, count in counts.items()},
    }
    if artificial:
        logging.getLogger(__name__).warning("Artificial transit links in SUMO mapping: %s", report)
    (directory / "supply_pt_mapping_report.json").write_text(json.dumps(report, indent=2, sort_keys=True),
                                                              encoding="utf-8")


def execute(context):
    sumo = context.config(sumo_config.BUILDER_KEY) == sumo_config.SUMO
    # Prepare input paths
    network_path = "%s/%s" % (
        context.path("matsim.scenario.supply.osm"),
        context.stage("matsim.scenario.supply.osm")
    )

    schedule_path = "%s/%s" % (
        context.path("matsim.scenario.supply.gtfs"),
        context.stage("matsim.scenario.supply.gtfs")["schedule_path"]
    )

    # Create and modify config file
    pt2matsim.run(context, "org.matsim.pt2matsim.run.CreateDefaultPTMapperConfig", [
        "config_template.xml"
    ])

    with open("%s/config_template.xml" % context.path()) as f_read:
        content = f_read.read()

        content = content.replace(
            '<param name="inputNetworkFile" value="" />',
            '<param name="inputNetworkFile" value="%s" />' % network_path
        )
        content = content.replace(
            '<param name="inputScheduleFile" value="" />',
            '<param name="inputScheduleFile" value="%s" />' % schedule_path
        )
        content = content.replace(
            '<param name="numOfThreads" value="2" />',
            '<param name="numOfThreads" value="%d" />'
            % (context.config("matsim_threads") or context.config("processes"))
        )
        content = content.replace(
            '<param name="outputNetworkFile" value="" />',
            '<param name="outputNetworkFile" value="network.xml.gz" />'
        )
        content = content.replace(
            '<param name="outputScheduleFile" value="" />',
            '<param name="outputScheduleFile" value="schedule.xml.gz" />'
        )
        content = content.replace(
            '<param name="outputStreetNetworkFile" value="" />',
            '<param name="outputStreetNetworkFile" value="road_network.xml.gz" />'
        )
        keep_modes = "car,car_passenger,truck"
        if context.config("osm_road_enrichment"):
            # The enriched importer supplies bus access explicitly, including on shared roads.
            keep_modes += ",bus"
            content = content.replace(
                '<param name="networkModes" value="car,bus" />',
                '<param name="networkModes" value="bus" />',
            )
        content = content.replace(
            '<param name="modesToKeepOnCleanUp" value="car" />',
            f'<param name="modesToKeepOnCleanUp" value="{keep_modes}" />',
        )

        if sumo:
            content = _sumo_mapper_config(content)

        with open("%s/config.xml" % context.path(), "w+") as f_write:
            f_write.write(content)

    # Run mapping process
    _run_mapper(context)

    assert(os.path.exists("%s/network.xml.gz" % context.path()))
    assert(os.path.exists("%s/schedule.xml.gz" % context.path()))
    if sumo:
        _mapping_report(Path(network_path), Path(schedule_path), Path(context.path()))

    return dict(
        network_path = "network.xml.gz",
        schedule_path = "schedule.xml.gz",
        #plausibility_path = "allPlausibilityWarnings.xml.gz"
    )
