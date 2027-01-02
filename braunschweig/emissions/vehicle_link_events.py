"""synpp stage: write emission events per vehicle, link and time with eqasim's tool (post-run emissions, #692).

Optional and off by default: no production ``run:`` list names this stage, and only the equally optional
``braunschweig.immission.sources`` (ADR-0297) depends on it, so leaving it out changes no stage hash and no output (ADR-0209). It runs
``org.eqasim.core.components.emissions.RunComputeEmissionsEvents`` from the pipeline jar
(``matsim.runtime.eqasim``); no Java code of this project is involved (ADR-0209, amendment A6).

How the tool behaves, measured on the 1 % archive (run manifests
``emissions-events-tool-wiring-1pct-2026-11-27`` and the named-pipe test of #692):

* it loads the whole scenario from a config and writes into ``controller.outputDirectory``, where it
  also reads ``output_events.xml.gz``. The stage points every input at the emissions view of
  ``braunschweig.emissions.inputs``, links the view's events into its own directory and makes that
  directory the output directory, so the run archive stays read-only;
* ``output_emissions_events.xml.gz`` holds every event of the run again plus one warm or cold
  emission event per vehicle and link (time, link, vehicle, one attribute per pollutant). Owner
  decision of 2026-12-04 in #692: the file is kept as the tool writes it, no filter;
* nothing is scaled by the sample size (the events are SAMPLE counts) and nothing is cut at 24:00;
* the tool types links by its own rule, not by the road types of the view: every ``*_link`` class
  becomes ``unclassified`` and every unknown class ``URB/Access/30``; links on the port's fallback
  road type are typed differently as well. The counts on ``*_link`` links are in run manifest
  ``emissions-events-tool-wiring-1pct-2026-11-27``; accepted by the owner on 2026-12-04 and stated,
  not corrected. The contrib part of the rule (``OsmHbefaMapping``) is pinned: the stage runs only
  on the jar the port was proven equal to (``braunschweig.emissions.road_type_proof``). The eqasim
  part (the ``*_link`` pre-rule, ``SafeOsmHbefaMapping``) is NOT pinned, because no proof record of
  those class files exists; the report records the sha256 of every eqasim emissions class file and
  of the jar, so a later reader can tell which tool version wrote the file;
* a run that changed free speeds: the view has twin links for those periods, and the emission events name
  them. The file is kept as it is; ``speed_period_links`` of ``braunschweig.emissions.inputs`` maps a twin
  to the link of the run and a reader has to apply it (``braunschweig.emissions.run_speeds``);
* a missing table key ends the tool inside the events, possibly after hours. The pre-check of
  ``braunschweig.emissions.inputs`` covers the view's road types, not the tool's ``unclassified``
  ramps; the report says so instead of claiming coverage.

Returns ``{"events_path", "report_path", "archive_sample_size"}``; paths are relative to the stage
directory.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import zipfile
from pathlib import Path

from braunschweig import synpp_tokens
from braunschweig.emissions import road_type_proof as _road_type_proof
from braunschweig.emissions import run_speeds as _run_speeds
from braunschweig.emissions import vehicle_km as _vehicle_km
from braunschweig.emissions import vehicle_types as _vehicle_types
from braunschweig.emissions import view as _view
import matsim.runtime.eqasim as eqasim
import matsim.runtime.java as java

logger = logging.getLogger(__name__)

_LOG_TAG = "[emissions.vehicle_link_events]"

INPUTS_STAGE = "braunschweig.emissions.inputs"
TOOL_CLASS = "org.eqasim.core.components.emissions.RunComputeEmissionsEvents"
TOOL_CLASS_FILE = TOOL_CLASS.replace(".", "/") + ".class"
REPORT_FILE_NAME = "vehicle_link_events_report.json"
#: Name the tool writes its output under (fixed by the tool) and reads the run's events from.
EVENTS_OUTPUT_FILE_NAME = "output_emissions_events.xml.gz"
RUN_EVENTS_FILE_NAME = "output_events.xml.gz"

#: Table option of the tool per table kind of ``braunschweig.data.hbefa``.
TABLE_ARGUMENTS = {
    "cold_average": "--hbefa-cold-avg",
    "warm_average": "--hbefa-hot-avg",
    "cold_detailed": "--hbefa-cold-detailed",
    "warm_detailed": "--hbefa-hot-detailed",
}
#: The averages are always required; the tool uses the detailed tables only when BOTH are named.
REQUIRED_TABLE_KINDS = ("cold_average", "warm_average")
DETAILED_TABLE_KINDS = ("cold_detailed", "warm_detailed")

#: Settings the tool fixes in code after reading the config (RunComputeEmissionsEvents, read in
#: eqasim-java-bs at ae6a10a): consistency level always ``consistent``; lookup
#: ``tryDetailedThenTechnologyAverageThenAverageTable`` with both detailed tables, else
#: ``directlyTryAverageTable``. The view's config cannot change them.
TOOL_CONSISTENCY_CHECK = "consistent"
TOOL_LOOKUP_WITH_DETAILED = "tryDetailedThenTechnologyAverageThenAverageTable"
TOOL_LOOKUP_AVERAGE_ONLY = "directlyTryAverageTable"

#: Files of the view the tool loads instead of the run's inputs named in the archived config.
_VIEW_INPUTS = {
    "network.inputNetworkFile": "output_network.xml.gz",
    "vehicles.vehiclesFile": "output_vehicles.xml.gz",
    "transit.transitScheduleFile": "output_transitSchedule.xml.gz",
    "transit.vehiclesFile": "output_transitVehicles.xml.gz",
}

#: ``view`` imports ``run_speeds``, ``vehicle_km`` and ``vehicle_types``: the closure is hashed whole (ADR-0136).
_HELPER_MODULES = (eqasim, java, _road_type_proof, _run_speeds, _vehicle_km, _vehicle_types, _view)
_DEFERRED_HELPER_MODULE_NAMES = ("matsim.runtime.process_watchdog",)
#: Stage modules the closure walk reaches through the hashed ``matsim.runtime.eqasim`` helper but
#: whose code this stage never runs (read by scripts/audit_synpp_helper_hash.py, ADR-0136).
_TOKEN_CLOSURE_BOUNDARIES = {
    "matsim.runtime.git": "only matsim.runtime.eqasim.execute/configure call git.run; this stage "
                          "calls eqasim.run, which calls java.run",
    "matsim.runtime.maven": "only matsim.runtime.eqasim.execute/configure call maven.run; this stage "
                            "calls eqasim.run, which calls java.run",
}


def validate(context):
    """synpp validation token: helper sources and the committed proof record."""
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")
    token["files"] = {
        path.name: synpp_tokens.text_file_sha256(path) for path in _road_type_proof.COMMITTED_PROOF_FILES
    }
    return token


def configure(context):
    context.stage(INPUTS_STAGE)
    context.stage("matsim.runtime.eqasim")
    context.stage("matsim.runtime.java")
    # eqasim.run -> java.run reads java_binary, java_memory and the hang-watchdog keys from this stage's context.
    java.configure(context)


def tool_arguments(view_dir, config_path, tables, output_dir):
    """Command-line arguments of the tool; every path absolute (the Java call runs in ``output_dir``)."""
    missing = [kind for kind in REQUIRED_TABLE_KINDS if kind not in tables]
    if missing:
        raise ValueError(f"{_LOG_TAG} braunschweig.data.hbefa names no {', '.join(missing)} table; the tool "
                         "needs both average tables")
    detailed = [kind for kind in DETAILED_TABLE_KINDS if kind in tables]
    if len(detailed) == 1:
        # The tool would ignore a lone detailed table without a word and answer from the averages.
        raise ValueError(f"{_LOG_TAG} braunschweig.data.hbefa names only the {detailed[0]} table; the tool uses "
                         "detailed tables only when both are named")
    unknown = sorted(set(tables) - set(TABLE_ARGUMENTS))
    if unknown:
        raise ValueError(f"{_LOG_TAG} unknown table kinds {unknown}; known: {sorted(TABLE_ARGUMENTS)}")
    arguments = ["--config-path", os.path.abspath(config_path)]
    for kind, option in TABLE_ARGUMENTS.items():
        if kind in tables:
            arguments += [option, os.path.abspath(tables[kind])]
    arguments.append(f"--config:controller.outputDirectory={os.path.abspath(output_dir)}")
    for key, file_name in _VIEW_INPUTS.items():
        arguments.append(f"--config:{key}={os.path.abspath(os.path.join(view_dir, file_name))}")
    # The view holds no plans and no facilities; the tool must not load the archived run's inputs.
    arguments += ["--config:plans.inputPlansFile=null", "--config:facilities.inputFacilitiesFile=null"]
    return arguments


#: Package of the tool and of ``SafeOsmHbefaMapping``; their class files decide the eqasim part of the rule.
_TOOL_PACKAGE_PREFIX = "org/eqasim/core/components/emissions/"


def tool_identity(jar_path):
    """sha256 of the jar and of every class file of the tool's package (recorded, not pinned)."""
    digest = hashlib.sha256()
    with open(jar_path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    with zipfile.ZipFile(jar_path) as jar:
        classes = {name: hashlib.sha256(jar.read(name)).hexdigest() for name in sorted(jar.namelist())
                   if name.startswith(_TOOL_PACKAGE_PREFIX) and name.endswith(".class")}
    return {"jar_sha256": digest.hexdigest(), "tool_class_sha256": classes}


def require_tool_settings(settings, tables):
    """The lookup and consistency level the tool will use; raise if the configured ones differ.

    The pre-check of ``braunschweig.emissions.inputs`` predicted the lookups for the configured
    behaviour; a file written with another one would not match its report.
    """
    lookup = TOOL_LOOKUP_WITH_DETAILED if all(kind in tables for kind in DETAILED_TABLE_KINDS) \
        else TOOL_LOOKUP_AVERAGE_ONLY
    for key, configured, used in (("lookup_behavior", settings["lookup_behavior"], lookup),
                                  ("consistency_check", settings["consistency_check"], TOOL_CONSISTENCY_CHECK)):
        if configured != used:
            raise ValueError(f"{_LOG_TAG} {key}={configured!r} is configured, but {TOOL_CLASS} fixes it to "
                             f"{used!r} with these tables; run this stage with {used!r} or leave it out")
    return {"lookup_behavior": lookup, "consistency_check": TOOL_CONSISTENCY_CHECK}


def require_tool_class(jar_path):
    """Raise unless the jar holds the tool; a jar without it would fail only inside Java."""
    with zipfile.ZipFile(jar_path) as jar:
        if TOOL_CLASS_FILE not in jar.namelist():
            raise RuntimeError(f"{_LOG_TAG} the pipeline jar {jar_path} does not hold {TOOL_CLASS}")


def execute(context):
    inputs = context.stage(INPUTS_STAGE)
    inputs_dir = os.path.abspath(context.path(INPUTS_STAGE))
    view_dir = os.path.join(inputs_dir, inputs["view_path"])
    with open(os.path.join(inputs_dir, inputs["report_path"]), encoding="utf-8") as handle:
        inputs_report = json.load(handle)
    tables = {kind: entry["path"] for kind, entry in inputs["tables"].items()}

    tool_settings = require_tool_settings(inputs["settings"], tables)
    jar_path = os.path.join(context.path("matsim.runtime.eqasim"), context.stage("matsim.runtime.eqasim"))
    require_tool_class(jar_path)
    # The tool applies the contrib's OsmHbefaMapping itself; the road-type difference stated in the
    # report was measured for the proven version only.
    road_type_proof = _road_type_proof.require_proven_jar(jar_path)
    tool = tool_identity(jar_path)

    stage_dir = os.path.abspath(context.path())
    for name in (RUN_EVENTS_FILE_NAME, EVENTS_OUTPUT_FILE_NAME):
        stale = os.path.join(stage_dir, name)
        if os.path.lexists(stale):
            # The stage directory is this stage's own; files of an earlier failed execution are replaced.
            logger.info("%s removing %s of an earlier execution", _LOG_TAG, stale)
            os.remove(stale)
    # Linked, not copied (GBs); the helper warns loudly if it has to copy.
    events_link_mode = _view._link_or_copy(Path(view_dir, RUN_EVENTS_FILE_NAME), Path(stage_dir))

    arguments = tool_arguments(view_dir, os.path.join(view_dir, "output_config.xml"), tables, stage_dir)
    logger.info("%s running %s %s", _LOG_TAG, TOOL_CLASS, " ".join(arguments))
    started = time.monotonic()
    eqasim.run(context, TOOL_CLASS, arguments)
    runtime_seconds = time.monotonic() - started

    output = os.path.join(stage_dir, EVENTS_OUTPUT_FILE_NAME)
    if not os.path.isfile(output) or os.path.getsize(output) == 0:
        raise RuntimeError(f"{_LOG_TAG} the tool finished without writing {EVENTS_OUTPUT_FILE_NAME} into {stage_dir}")
    road_types = inputs_report.get("road_types") or {}
    report = {
        "stage": __name__,
        "tool": TOOL_CLASS,
        "tool_identity": tool,
        "arguments": arguments,
        # The configured settings (method and high-speed handling reach the tool through the view's
        # config) and the two the tool fixes in code, checked equal before the call.
        "settings": inputs["settings"],
        "tool_fixed_settings": tool_settings,
        "archive": inputs["archive"],
        "archive_sample_size": inputs["archive_sample_size"],
        "twin_links_of_the_view": len(inputs["speed_period_links"]),
        # Null for a run without speed changes and turn lanes; names the cap the tool really used.
        "run_speeds": inputs["run_speeds"],
        "tables": inputs["tables"],
        "run_events_link_mode": events_link_mode,
        "runtime_seconds": runtime_seconds,
        "road_type_proof": road_type_proof,
        "output_size_bytes": os.path.getsize(output),
        # Drivable links the PORT put on its fallback road type (no OSM class or an unmapped one),
        # counted in braunschweig.emissions.inputs. The tool types them by its own rule instead (no
        # class -> unclassified by speed, unknown class -> URB/Access/30) and counts nothing itself.
        "port_road_type_fallback_links": road_types.get("fallback_links"),
        "port_road_type_fallback_length_share": road_types.get("fallback_length_share"),
        "note": "Sample counts, NOT scaled by 1 / sample size; no cut at 24:00. The file repeats every event of "
                "the run besides the emission events (owner decision 2026-12-04: no filter). Road types by the "
                "tool's own rule (*_link -> unclassified), not by the view: differs from "
                "braunschweig.emissions.events on *_link links and on the port's fallback links. The pre-check of braunschweig.emissions.inputs "
                "does not cover the tool's unclassified ramps.",
    }
    with open(os.path.join(stage_dir, REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("%s tool finished in %.0f s; %s holds %d bytes", _LOG_TAG, runtime_seconds,
                EVENTS_OUTPUT_FILE_NAME, report["output_size_bytes"])
    return {
        "events_path": EVENTS_OUTPUT_FILE_NAME,
        "report_path": REPORT_FILE_NAME,
        "archive_sample_size": inputs["archive_sample_size"],
    }
