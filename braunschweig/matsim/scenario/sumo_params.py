"""Apply the Berlin network parameter recipe to MATSim links imported from SUMO."""

from __future__ import annotations

import csv
import gzip
import logging
import math
import re
import shutil
import subprocess
from collections import Counter
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from braunschweig import synpp_tokens
from braunschweig.matsim.scenario.network_speed_cap import ROAD_MODES
from matsim.runtime import java

APPLY_NETWORK_PARAMS_CLASS = "org.matsim.application.prepare.network.params.ApplyNetworkParams"
BERLIN_MODEL_CLASS = "org.matsim.prepare.network.BerlinNetworkParams"
HBS_MODEL_CLASS = "org.matsim.application.prepare.network.params.hbs.HBSNetworkParams"
BERLIN_REFERENCE_REVISION = "a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2"

_BERLIN_JUNCTIONS = {"priority", "right_before_left", "traffic_light"}
# All three Berlin speed predictors read these fields. The two unsignalized
# capacity predictors use the same inputs. Speed and usable lanes have shared
# checks, and the signalized capacity predictor reads six extra fields.
_BERLIN_NUMERIC = ("length", "change_speed", "change_num_lanes", "num_to_links", "junction_inc_lanes",
                   "priority_lower", "priority_equal", "priority_higher", "is_primary_or_higher",
                   "is_secondary_or_higher", "is_motorway", "is_link")
_BERLIN_SIGNAL_CAPACITY_NUMERIC = ("num_conns", "num_response", "num_foes", "num_left", "num_right", "num_straight")
_HBS_ROADS = ("residential", "living_street")
_HBS_BOUND = "0.3"  # Berlin Makefile at BERLIN_REFERENCE_REVISION
_LOG = logging.getLogger(__name__)
_DOCTYPE = b'<!DOCTYPE network SYSTEM "http://www.matsim.org/files/dtd/network_v2.dtd">\n'
_LOG_CONFIG = """<Configuration>
  <Appenders>
    <Console name="Captured" target="SYSTEM_OUT">
      <PatternLayout pattern="%level %c{1}: %msg%n"/>
    </Console>
  </Appenders>
  <Loggers><Root level="warn"><AppenderRef ref="Captured"/></Root></Loggers>
</Configuration>
"""
_BOUND_WARNINGS = {
    "Increasing capacity per lane": "capacity_lower",
    "Reducing capacity per lane": "capacity_upper",
    "Increasing speed factor": "speed_lower",
    "Reducing speed factor": "speed_upper",
    "Increasing speed on": "speed_lower",
    "Reducing speed on": "speed_upper",
}
_WARNING_SUMMARY = re.compile(r"Observed (\d+) warnings out of (\d+) links")
_ATTRIBUTE_PATH = "attributes/attribute[@name='{}']"


def _open(path: Path, mode: str, **kwargs):
    return (gzip.open if path.suffix == ".gz" else open)(path, mode, **kwargs)


def _read_network(path: Path) -> ET.Element:
    with _open(path, "rb") as source:
        root = ET.parse(source).getroot()
    if root.tag != "network" or root.find("nodes") is None or root.find("links") is None:
        raise ValueError(f"Invalid MATSim network: {path}")
    return root


def _write_network(root: ET.Element, path: Path, compresslevel=9):
    ET.indent(root, space="\t")  # The downstream speed cap reads one link start tag per line.
    def write(target):
        target.write(b'<?xml version="1.0" encoding="UTF-8"?>\n' + _DOCTYPE)
        ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=False)

    with path.open("wb") as raw:
        if path.suffix == ".gz":
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=compresslevel) as compressed:
                write(compressed)
        else:
            write(raw)


def _number(value: str | None, link_id: str, field: str, *, positive=False) -> float:
    number = math.nan
    try:
        # Python accepts digit separators and non-ASCII digits that Java would
        # parse as a categorical value and silently convert to zero.
        if value is not None and value.isascii() and "_" not in value:
            number = float(value)
    except ValueError:
        pass
    if not math.isfinite(number) or (positive and number <= 0):
        raise ValueError(f"Link {link_id!r} has invalid {field}: {value!r}")
    return number


def _read_applicability(features_path, links, params, hbs):
    """Keep SUMO junction/road features and reject Java's missing-feature defaults."""
    motorized = {link_id for link_id, link in links.items()
                 if ROAD_MODES.intersection(mode.strip() for mode in link.attrib["modes"].split(","))}
    selected = {"berlin": set(), "hbs": set()}
    unsupported_berlin = Counter()
    hbs_signalized = 0
    seen = set()
    with _open(features_path, "rt", encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        required = {"linkId", "highway_type", "junction_type", "speed", "num_lanes"}
        header = reader.fieldnames or []
        if not required.issubset(header) or len(header) != len(set(header)):
            raise ValueError(f"Invalid SUMO feature header in {features_path}. Required columns: {sorted(required)}")
        for row in reader:
            link_id = row["linkId"]
            if not link_id or link_id in seen or None in row or None in row.values():
                raise ValueError(f"Malformed or duplicate SUMO feature row {reader.line_num} for {link_id!r}")
            seen.add(link_id)
            if link_id not in motorized:
                continue
            link = links[link_id]
            highway, junction = row["highway_type"], row["junction_type"]
            if not highway or not junction:
                raise ValueError(f"Link {link_id!r} needs both a highway_type and junction_type in the SUMO features")
            berlin_applies = params == "berlin" and junction in _BERLIN_JUNCTIONS
            hbs_road = hbs and highway in _HBS_ROADS
            hbs_applies = hbs_road and junction != "traffic_light"
            if params == "berlin" and not berlin_applies:
                unsupported_berlin[junction] += 1
            hbs_signalized += int(hbs_road and not hbs_applies)
            if not (berlin_applies or hbs_applies):
                continue
            lanes = _number(row["num_lanes"], link_id, "num_lanes", positive=True)
            permlanes = _number(link.get("permlanes"), link_id, "permlanes", positive=True)
            if not lanes.is_integer() or lanes != permlanes:
                raise ValueError(f"Link {link_id!r}: num_lanes {lanes} does not match usable permlanes {permlanes}")
            _number(row["speed"], link_id, "feature speed (m/s)", positive=True)
            if berlin_applies:
                allowed_speed = link.find(_ATTRIBUTE_PATH.format("allowed_speed"))
                if allowed_speed is None or allowed_speed.get("class") != "java.lang.Double":
                    raise ValueError(f"Link {link_id!r} requires a java.lang.Double allowed_speed attribute (m/s)")
                _number(allowed_speed.text, link_id, "allowed_speed (m/s)", positive=True)
                predictor_fields = _BERLIN_NUMERIC
                if junction == "traffic_light":
                    predictor_fields += _BERLIN_SIGNAL_CAPACITY_NUMERIC
                for field in predictor_fields:
                    _number(row.get(field), link_id, field)
                selected["berlin"].add(link_id)
            if hbs_applies:
                if "is_merging_into" not in row:
                    raise ValueError(f"Link {link_id!r} requires the HBS feature is_merging_into")
                _number(row.get("length"), link_id, "feature length (m)", positive=True)
                _number(row.get("curvature"), link_id, "feature curvature")
                _number(row.get("is_secondary_or_higher"), link_id, "is_secondary_or_higher")
                network_type = link.findtext(_ATTRIBUTE_PATH.format("type"), default="")
                # The MATSim command filters HBS by the network type (or a CSV column named 'type').
                actual_highway = row.get("type", network_type.removeprefix("highway."))
                if actual_highway != highway:
                    raise ValueError(f"Link {link_id!r}: HBS highway_type {highway!r} differs from type {actual_highway!r}")
                selected["hbs"].add(link_id)
    missing = motorized - seen
    if missing:
        raise ValueError(f"SUMO features missing for {len(missing)} motorized road links: {sorted(missing)[:5]}")
    unsupported = sum(unsupported_berlin.values())
    if unsupported:
        _LOG.warning("Berlin models skipped %d/%d motorized road links with unsupported SUMO junction types: %s",
                     unsupported, len(motorized), dict(unsupported_berlin))
    return selected, {
        "network_links": len(links),
        "motorized_road_links": len(motorized),
        "feature_rows": len(seen),
        "feature_rows_without_link": len(seen - links.keys()),
        "berlin_unsupported_junctions": dict(unsupported_berlin),
        "berlin_unsupported_share": unsupported / len(motorized) if motorized else 0.0,
        "hbs_signalized_road_links": hbs_signalized,
    }


def _read_model_warnings(log_path, eligible_links, model, decrease_only):
    """Count bound hits and fail on Java's recoverable per-link errors."""
    bounds = Counter()
    problems = []
    observed = None
    with log_path.open(encoding="utf-8", errors="replace") as source:
        for line in source:
            if not line.startswith("WARN ApplyNetworkParams: "):
                continue
            match = _WARNING_SUMMARY.search(line)
            if match:
                observed, total = map(int, match.groups())
                if total != eligible_links:
                    problems.append(f"MATSim reported {total} links instead of {eligible_links}")
                continue
            for prefix, kind in _BOUND_WARNINGS.items():
                if prefix in line:
                    bounds[kind] += 1
                    break
            else:
                if len(problems) < 5:
                    problems.append(line.strip()[:400])
    # Berlin warns at most once per link in its summary, even if it bounded both values.
    # HBS can log a bound hit and still decline the result because of --decrease-only.
    if observed is None or observed > sum(bounds.values()) or (not decrease_only and bool(bounds) != bool(observed)):
        problems.append(f"MATSim warning summary {observed!r} is inconsistent with bounds {dict(bounds)}")
    if problems:
        raise ValueError(f"{model} failed to apply parameters: {' | '.join(problems)}")
    if bounds:
        _LOG.warning("%s bound adjustments on %d eligible links: %s", model, eligible_links, dict(bounds))
    return observed, dict(bounds)


def _run_model(context, root, links, selected, features_path, classpath, work, pass_name, compresslevel):
    decrease_only = pass_name == "hbs"
    model = HBS_MODEL_CLASS if decrease_only else BERLIN_MODEL_CLASS
    stats = {"model": model, "eligible_links": len(selected), "capacity_increased_links": 0,
             "capacity_decreased_links": 0, "freespeed_changed_links": 0, "warning_links": 0, "bound_warnings": {}}
    if not selected:
        return stats

    # Apply only on supported motorized links. Merge back parameter values so the MATSim
    # writer cannot change the permissions, geometry, attributes or IDs of other links.
    projection = ET.Element(root.tag, root.attrib)
    for section in root:
        if section.tag != "links":
            projection.append(section)
            continue
        subset = ET.SubElement(projection, "links", section.attrib)
        for link_id, link in links.items():
            if link_id not in selected:
                continue
            marker_path = _ATTRIBUTE_PATH.format("speed_factor")
            if not decrease_only and link.find(marker_path) is not None:
                # Require the marker to have been written by this model invocation.
                link = deepcopy(link)
                link.find("attributes").remove(link.find(marker_path))
            subset.append(link)
    model_input = work / f"{pass_name}-input.xml.gz"
    model_output = work / f"{pass_name}-result.xml.gz"
    log_path = work / f"{pass_name}.log"
    log_config = work / "log4j2.xml"
    log_config.write_text(_LOG_CONFIG, encoding="utf-8")
    _write_network(projection, model_input, compresslevel)
    arguments = ["capacity"] if decrease_only else ["freespeed", "capacity"]
    arguments += ["--network", str(model_input), "--output", str(model_output),
                  "--input-features", str(features_path), "--model", model]
    if decrease_only:
        arguments += ["--road-types", ",".join(_HBS_ROADS), "--capacity-bounds", _HBS_BOUND, "--decrease-only"]
    with log_path.open("wb") as target:
        try:
            java.run(context, APPLY_NETWORK_PARAMS_CLASS, arguments, class_path=classpath, cwd=work, stdout=target,
                     vm_arguments=[f"-Dlog4j2.configurationFile={log_config.as_uri()}"])
        except subprocess.CalledProcessError as error:
            target.flush()
            with log_path.open("rb") as source:
                source.seek(max(0, log_path.stat().st_size - 4000))
                tail = source.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"MATSim {model} failed with exit code {error.returncode}\n{tail}") from error
    stats["warning_links"], stats["bound_warnings"] = _read_model_warnings(log_path, len(selected), model, decrease_only)

    modeled = _read_network(model_output).findall("./links/link")
    if len(modeled) != len(selected) or {link.get("id") for link in modeled} != selected:
        raise ValueError(f"{model} returned a different set of link IDs")
    for result in modeled:
        link_id = result.attrib["id"]
        link = links[link_id]
        capacity = _number(result.get("capacity"), link_id, "model capacity (veh/h)", positive=True)
        before = _number(link.get("capacity"), link_id, "input capacity (veh/h)", positive=True)
        if decrease_only and capacity > before:
            raise ValueError(f"HBS increased capacity on link {link_id!r}: {before} to {capacity} veh/h")
        stats["capacity_increased_links"] += int(capacity > before)
        stats["capacity_decreased_links"] += int(capacity < before)
        link.set("capacity", result.attrib["capacity"])
        if not decrease_only:
            speed = _number(result.get("freespeed"), link_id, "model freespeed (m/s)", positive=True)
            marker = result.find(_ATTRIBUTE_PATH.format("speed_factor"))
            if marker is None or _number(marker.text, link_id, "speed_factor") != speed:
                raise ValueError(f"Berlin speed model did not emit a matching speed_factor for {link_id!r}")
            stats["freespeed_changed_links"] += int(speed != float(link.attrib["freespeed"]))
            link.set("freespeed", result.attrib["freespeed"])
            attributes = link.find("attributes")
            previous = attributes.find(_ATTRIBUTE_PATH.format("speed_factor"))
            if previous is not None:
                attributes.remove(previous)
            attributes.append(marker)
    return stats


def apply(context, *, network_path: Path, features_path: Path, output_path: Path, classpath: str,
          params: str, hbs: bool, compresslevel=9) -> dict:
    """Write a distinct MATSim network and return JSON-serializable model evidence.

    Model inputs are the native SUMO link features keyed by MATSim link ID, with
    ``num_lanes`` aligned to the usable MATSim lanes and ``allowed_speed`` on the
    link in m/s before calling. The caller handles OSM corrections and the final
    configured free-speed cap. HBS runs independently, after Berlin if selected.
    With neither model selected the network is copied byte for byte.
    """
    if params not in {"native", "berlin"} or type(hbs) is not bool:
        raise ValueError("Expected SUMO params 'native' or 'berlin' and a boolean hbs option")
    if not network_path.is_file():
        raise FileNotFoundError(f"Missing SUMO network: {network_path}")
    for source in (network_path, features_path):
        if source.resolve() == output_path.resolve() or (
            output_path.exists() and source.exists() and output_path.samefile(source)
        ):
            raise ValueError(f"SUMO parameter output must differ from its input: {source}")
    network_path, features_path, output_path = (path.resolve() for path in (network_path, features_path, output_path))
    # The corrected input lives in the builder's temporary directory.
    report = {"params": params, "hbs_enabled": hbs,
              "network_input_sha256": synpp_tokens.file_sha256(network_path), "passes": {}}
    with TemporaryDirectory(prefix="sumo-params-", dir=output_path.parent) as temp:
        work = Path(temp)
        target = work / output_path.name
        if params == "native" and not hbs:
            if (network_path.suffix == ".gz") != (output_path.suffix == ".gz"):
                raise ValueError("A byte-identical native copy must keep the original compression")
            shutil.copyfile(network_path, target)
        else:
            if not isinstance(classpath, str) or not classpath.strip():
                raise ValueError("SUMO network models require a MATSim classpath string")
            root = _read_network(network_path)
            elements = root.findall("./links/link")
            links = {link.attrib["id"]: link for link in elements}
            if not links or len(links) != len(elements):
                raise ValueError(f"Empty network or duplicate link IDs in {network_path}")
            selected, applicability = _read_applicability(features_path, links, params, hbs)
            report.update(features_input=str(features_path), classpath=classpath,
                          berlin_reference_revision=BERLIN_REFERENCE_REVISION, applicability=applicability)
            for pass_name, enabled in (("berlin", params == "berlin"), ("hbs", hbs)):
                if enabled:
                    report["passes"][pass_name] = _run_model(
                        context, root, links, selected[pass_name], features_path, classpath, work, pass_name,
                        compresslevel)
            _write_network(root, target, compresslevel)
        target.replace(output_path)
    return report
