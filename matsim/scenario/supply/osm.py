import importlib
import json
import logging
import os
from pathlib import Path

import matsim.runtime.pt2matsim as pt2matsim

from braunschweig import synpp_tokens
from braunschweig.matsim.scenario import network_speed_cap, osm_road_attributes, osm_road_source, sumo_config

logger = logging.getLogger(__name__)

#: Config key of the car free speed cap in km/h (ADR-0218); ``null`` switches it off.
CAR_MAX_FREESPEED_KEY = "car_max_freespeed_kmh"
#: Code default of the cap; the production value and its source are in ``configs/base_bs.yml`` and ADR-0218.
DEFAULT_CAR_MAX_FREESPEED_KMH = 130.0
OSM_ROAD_ENRICHMENT_KEY = sumo_config.ENRICHMENT_KEY
_DIRECTED_CONVERTER = os.path.join("tools", "pt2matsim", "DirectedOsmNetworkConverter.java")

#: The file pt2matsim writes; the capped (or, with the cap off, renamed) network is ``network.xml.gz``.
_PT2MATSIM_NETWORK_FILE = "network_pt2matsim.xml.gz"
_STATIC_NETWORK_FILE = "network_static.xml.gz"
_NETWORK_FILE = "network.xml.gz"
_REPORT_FILE = "supply_osm_report.json"

# Helpers whose code this stage runs (ADR-0194): ``pt2matsim`` is a declared stage it runs as a library
# (``pt2matsim.run``), so the DAG edge covers its output, not this code. The rest is what ``pt2matsim``
# imports and runs (the Git, Java and Maven launchers and the JVM watchdog), hashed by name.
# ``network_speed_cap`` rewrites pt2matsim's output (ADR-0218).
_HELPER_MODULES = (pt2matsim, network_speed_cap, osm_road_source, osm_road_attributes, sumo_config)
_DEFERRED_HELPER_MODULE_NAMES = (
    "matsim.runtime.git",
    "matsim.runtime.java",
    "matsim.runtime.maven",
    "matsim.runtime.process_watchdog",
)

def configure(context):
    context.stage("matsim.runtime.java")
    context.stage("matsim.runtime.pt2matsim")
    context.stage("data.osm.cleaned")
    context.stage("data.spatial.iris")

    context.config("export_detailed_network", False)
    context.config(CAR_MAX_FREESPEED_KEY, DEFAULT_CAR_MAX_FREESPEED_KMH)
    context.config(OSM_ROAD_ENRICHMENT_KEY, True)
    context.config("eqasim_source_path", "")
    sumo_config.configure(context)

    # synpp scopes config per stage (issue #229): this stage's execute() calls
    # pt2matsim.run(), which reads pt2matsim_version and the java.run options from
    # THIS stage's context. Delegate to the helper's own configure() so the
    # declares cannot drift from what it actually reads -- without this the run
    # raises 'Config option pt2matsim_version is not requested' as soon as this
    # stage's cache is devalidated (2026-08-20 night run, eqasim-java 2.3.0 bump).
    pt2matsim.configure(context)

def validate(context):
    """Hash the helper modules this stage runs into the stage token (ADR-0194)."""
    sumo = sumo_config.settings(context)
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    if context.config(OSM_ROAD_ENRICHMENT_KEY):
        source = _directed_converter(context)
        if not os.path.isfile(source):
            raise RuntimeError(f"[supply.osm] Directed pt2matsim converter source not found: {source}")
        token["directed_converter"] = synpp_tokens.text_file_sha256(source)
    if sumo is not None:
        token["sumo_sources"] = _sumo_network().source_token()
        token["sumo_artifacts"] = sumo_config.artifact_token(sumo)
    return token


def _sumo_network():
    # This optional builder declares its source closure in its own token.
    return importlib.import_module("braunschweig.matsim.scenario.sumo_network")


def _directed_converter(context):
    source_path = context.config("eqasim_source_path")
    if not source_path:
        raise RuntimeError("[supply.osm] osm_road_enrichment requires eqasim_source_path")
    return os.path.abspath(os.path.join(source_path, _DIRECTED_CONVERTER))

def execute(context):
    sumo = sumo_config.settings(context)
    osm_path = "%s/output.osm.gz" % context.path("data.osm.cleaned")
    crs = context.stage("data.spatial.iris").crs
    enrichment = context.config(OSM_ROAD_ENRICHMENT_KEY)
    if not isinstance(enrichment, bool):
        raise ValueError(f"[supply.osm] {OSM_ROAD_ENRICHMENT_KEY} must be a boolean")
    config_path = os.path.join(context.path(), "config.xml")

    pt2matsim.run(context, "org.matsim.pt2matsim.run.CreateDefaultOsmConfig", 
        arguments=["config_template.xml"]
    )

    with open("%s/config_template.xml" % context.path()) as f_read:
        content = f_read.read()

        content = content.replace(
            '<param name="osmFile" value="null" />',
            '<param name="osmFile" value="%s" />' % osm_path
        )

        content = content.replace(
            '<param name="outputCoordinateSystem" value="null" />',
            '<param name="outputCoordinateSystem" value="{}" />'.format(crs)
        )

        content = content.replace(
            '<param name="outputNetworkFile" value="null" />',
            '<param name="outputNetworkFile" value="%s" />' % _PT2MATSIM_NETWORK_FILE
        )

        if context.config("export_detailed_network"):
            content = content.replace(
                '<param name="outputDetailedLinkGeometryFile" value="null" />',
                '<param name="outputDetailedLinkGeometryFile" value="detailed_network.csv" />',
            )

        content = content.replace(
            '</module>',
            """
                <parameterset type="routableSubnetwork">
                    <param name="allowedTransportModes" value="car" />
                    <param name="subnetworkMode" value="car_passenger" />
                </parameterset>
            </module>
            """
        )

        if enrichment:
            content = osm_road_attributes.add_busway_defaults(content)

        with open(config_path, "w+") as f_write:
            f_write.write(content)

    converter = (
        _directed_converter(context) if enrichment
        else "org.matsim.pt2matsim.run.Osm2MultimodalNetwork"
    )
    pt2matsim_path = os.path.join(context.path(), _PT2MATSIM_NETWORK_FILE)

    def convert_pt():
        pt2matsim.run(context, converter, arguments=["config.xml"])
        if not os.path.exists(pt2matsim_path):
            raise FileNotFoundError("[supply.osm] pt2matsim wrote no network at %s" % pt2matsim_path)

    parallel_pt = sumo is not None and sumo.optimize_io
    if not parallel_pt:
        convert_pt()
    network_path = os.path.join(context.path(), _NETWORK_FILE)

    cap_kmh = _car_max_freespeed_kmh(context)
    report = {
        CAR_MAX_FREESPEED_KEY: cap_kmh,
        sumo_config.BUILDER_KEY: sumo_config.SUMO if sumo is not None else sumo_config.PT2MATSIM,
    }
    cap_input = pt2matsim_path
    if enrichment:
        cap_input = os.path.join(context.path(), _STATIC_NETWORK_FILE)
        audit_path = os.path.join(context.path(), osm_road_attributes.STATIC_AUDIT_FILENAME)
        if sumo is not None:
            report.update(_sumo_network().build(
                context, sumo, Path(osm_path), Path(config_path), Path(pt2matsim_path),
                Path(cap_input), Path(audit_path), cap_kmh, crs, run_pt=convert_pt if parallel_pt else None))
            report[sumo_config.PARAMS_KEY] = sumo.params
            report[sumo_config.HBS_KEY] = sumo.hbs
            report[sumo_config.DROP_BIKE_ONLY_KEY] = sumo.drop_bike_only_links
            report[sumo_config.FAST_CLEANER_KEY] = sumo.fast_cleaner
            report[sumo_config.OPTIMIZE_IO_KEY] = sumo.optimize_io
            report[sumo_config.REPAIR_CURVATURE_KEY] = sumo.repair_curvature
            positions = report["sumo"]["source"]["counts"]
            logger.log(logging.WARNING if positions["unresolved_links"] else logging.INFO,
                       "[supply.osm] SUMO source positions: resolved %d of %d links, %d unresolved",
                       positions["resolved_links"], positions["links_seen"], positions["unresolved_links"])
        else:
            static_report = osm_road_attributes.enrich_network(
                osm_path, config_path, pt2matsim_path, cap_input, audit_path, cap_kmh)
            report[OSM_ROAD_ENRICHMENT_KEY] = static_report
        counts = report[OSM_ROAD_ENRICHMENT_KEY]["counts"]
        has_issues = counts["road_links_with_unresolved_values"] or counts["legacy_road_links"]
        log_level = logging.WARNING if has_issues else logging.INFO
        logger.log(log_level, "[supply.osm] static OSM road attributes: derived %d of %d road links, "
                   "%d use the converter fallback, %d have unresolved values (see %s)",
                   counts["derived_road_links"], counts["road_links_seen"], counts["legacy_road_links"],
                   counts["road_links_with_unresolved_values"], audit_path)
        os.remove(pt2matsim_path)

    if cap_kmh is None:
        os.replace(cap_input, network_path)
        logger.info("[supply.osm] car free speed cap off (%s: null)", CAR_MAX_FREESPEED_KEY)
    else:
        report.update(network_speed_cap.cap_car_freespeed(
            cap_input, network_path, cap_kmh, allow_no_road_modes=enrichment))
        os.remove(cap_input)
        logger.info("[supply.osm] car free speed cap %s km/h: capped %d of %d car links (%.1f %%), %.1f km",
                    report[CAR_MAX_FREESPEED_KEY], report["car_links_capped"], report["car_links_seen"],
                    100.0 * report["car_links_capped"] / (report["car_links_seen"] or 1), report["capped_length_km"])

    with open(os.path.join(context.path(), _REPORT_FILE), "w") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)

    return _NETWORK_FILE


def _car_max_freespeed_kmh(context):
    """The configured cap in km/h as a float, or ``None`` when it is switched off; raises on any other value."""
    value = context.config(CAR_MAX_FREESPEED_KEY)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        raise ValueError("[supply.osm] %s must be a number > 0 (km/h) or null (cap off), got %r"
                         % (CAR_MAX_FREESPEED_KEY, value))
    return float(value)
