"""synpp stage: compute the catalogue indicators of a finished run from its archive.

Reads the MATSim run archive ``<output_path>/matsim_output`` (read-only, like the post-run
emissions of ADR-0209) and the municipality polygons and RegioStaR types of the pipeline; writes
into its own stage directory:

* ``indicators_long.csv.gz``: one row per indicator x qualifier x zone x person group, with
  value, unit, numerator, denominator and the sampled person count (``aggregate.LONG_COLUMNS``);
* ``indicator_relations_gemeinde.csv``: rank correlations across municipalities between the
  urban-structure indicators and the behaviour indicators (task MOB-06; descriptive, ecological,
  never causal);
* ``indicators_report.json``: archive provenance, sample size, settings, every count of records
  that were dropped or could not be assigned, the catalogue digest and which catalogue ids were
  computed;
* ``link_zones.csv.gz``: the zone of every network link in every zone system (column ``link`` plus
  one column per ``zones.ZONE_SYSTEMS``; a link belongs to the zone of its first vertex, links
  outside the municipality union are ``zones.UNASSIGNED``) and ``zone_areas.csv`` (``zone_system``,
  ``zone_id``, ``area_km2`` of the polygon-based systems; a grid cell is 1 km2): the spatial key
  the climate stage joins the per-link emissions to (CI14).

Optional zone system ``settlement_type`` (TOPOI settlement types; ``zones`` module docstring): off
by default. With ``indicators_settlement_units_path`` set, every point assignment gains the column
``settlement_type``, the long table gains rows with ``zone_system = settlement_type``,
``link_zones.csv.gz`` the column ``settlement_type`` and ``zone_areas.csv`` the type areas; the
report gains the block ``settlement_units`` (layer path, sha256, version, unit and type counts, and
for resident homes and links the counts inside a unit, outside every unit and unassigned; for links
also the share of car vehicle-km on links starting inside a unit). Off, every output has the same
content as a run without the option (the gzip files carry their write time, so bytes differ).

Optional US07 qualifier ``network`` (walking distance on an OSM walk network, ``walk_network``): off
by default. With ``indicators_pt_walk_network_enabled`` the stage reads the OSM extract, adds the rows
``US07`` / ``network`` and the report block ``walk_network`` (extract identity and data date, snap
counts, the three US07 qualifiers side by side). Off, nothing new is read and every output keeps its
content.

The stage refuses to finish when an indicator the catalogue marks ``computed`` was not produced,
or when it produced an id the catalogue does not hold: the catalogue and the code cannot drift.

Event-based indicators (``traffic_events``; one extra streaming pass over ``output_events``), each
behind its own switch, both on by default: ``TS06`` road vehicle-km per zone by relation to the zone
(``indicators_ts06_enabled``) and ``TS04`` transit occupancy per mode (``indicators_ts04_enabled``;
also needs ``output_transitVehicles``, else TS04 is skipped with a warning). On, the report gains the
blocks ``ts06`` (trips, vehicles and trip ends per endpoint rule, kilometres after the day end, the
conservation check against TS01) and ``ts04`` (passenger-, capacity- and vehicle-km per mode). Off, no
pass runs and the long table has the same content as before the switches existed.

Climate indicators that need emission factors are computed by ``braunschweig.indicators.climate``
on top of this stage and ``braunschweig.emissions.summary``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.analysis import matsim_archive as _matsim_archive
from braunschweig.emissions import inputs as _emissions_inputs
from braunschweig.indicators import aggregate as _aggregate
from braunschweig.indicators import archive_tables as _tables
from braunschweig.indicators import behaviour as _behaviour
from braunschweig.indicators import catalogue as _catalogue
from braunschweig.indicators import eu_umi as _eu_umi
from braunschweig.indicators import groups as _groups
from braunschweig.indicators import relations as _relations
from braunschweig.indicators import structure as _structure
from braunschweig.indicators import traffic as _traffic
from braunschweig.indicators import traffic_events as _traffic_events
from braunschweig.indicators import vehicle_events as _vehicle_events
from braunschweig.indicators import walk_network as _walk_network
from braunschweig.indicators import zones as _zones

logger = logging.getLogger(__name__)
_LOG_TAG = "[indicators.compute]"

_ORDER_AFTER_STAGES = (_matsim_archive.ARCHIVE_PRODUCER_STAGE,)

MUNICIPALITIES_STAGE = "data.spatial.municipalities"
REGIOSTAR_STAGE = "braunschweig.data.bbsr.regiostar"
LONG_FILE_NAME = "indicators_long.csv.gz"
RELATIONS_FILE_NAME = "indicator_relations_gemeinde.csv"
REPORT_FILE_NAME = "indicators_report.json"
LINK_ZONES_FILE_NAME = "link_zones.csv.gz"
ZONE_AREAS_FILE_NAME = "zone_areas.csv"

#: Config keys and defaults. Every default that is a modelling choice is an ASSUMPTION recorded
#: with its reason in ``catalogue.yml`` (section ``settings``).
DEFAULTS = {
    "indicators_modes": ["car", "car_passenger", "pt", "bicycle", "walk", "outside", "truck"],
    "indicators_age_band_limits_years": [18, 30, 65],
    "indicators_child_age_limit_years": 14,
    "indicators_min_persons_per_cell": 30,
    "indicators_grid_group_dimensions": ["all"],
    "indicators_pt_bus_access_meters": 500.0,
    "indicators_pt_rail_access_meters": 1000.0,
    "indicators_pt_min_departures_per_day": 0,
    # leisure and other are excluded: in the synthetic facilities they are mostly residential
    # buildings (private visits); measured in run manifest indicators-prod100-20260925-2026-12-04.
    "indicators_proximity_activity_types": ["shop", "education"],
    "indicators_proximity_threshold_meters": 1000.0,
    "indicators_mix_activity_types": ["work", "education", "shop"],
    "indicators_low_emission_technologies": ["electricity", "plug-in hybrid petrol/electricity"],
    "indicators_max_unassigned_share": 0.01,
    "indicators_max_residents_without_home_share": 0.01,
    "indicators_max_lost_driver_share": _vehicle_events.MAX_LOST_DRIVER_SHARE,
    "indicators_pt_detour_factor": 1.3,
    "indicators_jobs_radius_meters": 7500.0,
    "indicators_eu_su1_mode_classes": {
        "walk": "walking", "bicycle": "cycling", "car": "individual_motorised",
        "car_passenger": "individual_motorised", "pt": "public_transport",
        "outside": "unknown_leaves_model", "truck": "other", "other": "other",
    },
    "indicators_eu_ac1_peak_windows_seconds": [[25200, 28800], [57600, 61200]],
    # Event-based indicators (traffic_events): one streaming pass over output_events when either is on.
    "indicators_ts06_enabled": True,
    "indicators_ts04_enabled": True,
    # Bound on |TS06 - TS01| / TS01 of the study-area vehicle-km per mode (a share, not %).
    "indicators_ts06_max_conservation_difference_share": 0.01,
    **{  # the optional settlement_type zone system; SETTLEMENT_UNIT_KEYS
        "indicators_settlement_units_path": None,
        "indicators_settlement_units_layer_name": None,
        "indicators_settlement_units_type_column": None,
        "indicators_settlement_units_version": None,
        "indicators_settlement_units_max_home_outside_share": 0.1,
        "indicators_settlement_units_min_link_inside_share": 0.1,
    },
    **{  # the optional walk-network qualifier "network" of US07; WALK_NETWORK_KEYS
        "indicators_pt_walk_network_enabled": False,
        "indicators_pt_walk_network_osm_path": None,
        "indicators_pt_walk_network_max_snap_meters": 100.0,
        "indicators_pt_walk_network_max_far_snap_share": 0.05,
    },
}

#: Keys of the optional settlement_type zone system. They are read by read_settlement_unit_settings
#: and reported in the report block ``settlement_units`` only when the system is on, so that the
#: outputs of a run without it keep their content (``settings`` of the report included).
SETTLEMENT_UNIT_KEYS = (
    "indicators_settlement_units_path",
    "indicators_settlement_units_layer_name",
    "indicators_settlement_units_type_column",
    "indicators_settlement_units_version",
    "indicators_settlement_units_max_home_outside_share",
    "indicators_settlement_units_min_link_inside_share",
)

#: Keys of the optional walk-network qualifier ``network`` of US07 (issue 834). Like the settlement
#: unit keys they are read by read_walk_network_settings and reported (report block ``walk_network``)
#: only when the qualifier is on; off, nothing new is read and every output keeps its content.
WALK_NETWORK_KEYS = (
    "indicators_pt_walk_network_enabled",
    "indicators_pt_walk_network_osm_path",
    "indicators_pt_walk_network_max_snap_meters",
    "indicators_pt_walk_network_max_far_snap_share",
)
#: Read only for a run with shared household cars, and reported with its check (report block ``counts.c1``), so that the
#: outputs of a run without them keep their content.
LOST_DRIVER_KEY = "indicators_max_lost_driver_share"
#: Without indicators_pt_walk_network_osm_path the walk network comes from <data_path>/<osm_network_path>,
#: the OSM extract the pipeline builds the road network from; this is the default of that key in
#: eqasim_common.data.osm.chunked (production sets it in configs/base_bs.yml).
OSM_NETWORK_PATH_DEFAULT = "osm/niedersachsen-latest.osm.pbf"

#: Own and imported helpers whose source shapes this stage's output (hashed by validate()).
#: matsim_archive and emissions.inputs give the archive path, sample size and identity.
_HELPER_MODULES = (_aggregate, _tables, _behaviour, _catalogue, _eu_umi, _groups, _relations, _structure, _traffic,
                   _traffic_events, _walk_network, _zones, _matsim_archive, _emissions_inputs)
#: Import closure of the helpers (ADR-0136): zones uses the ARS->AGS key of the RegioStaR stage
#: module; emissions.inputs imports the rest of the emission view code.
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.emissions.hbefa_tables",
    "braunschweig.emissions.road_types",
    "braunschweig.emissions.run_speeds",
    "braunschweig.emissions.table_keys",
    "braunschweig.emissions.vehicle_types",
    "braunschweig.emissions.vehicle_km",
    "braunschweig.emissions.view",
    "braunschweig.indicators.vehicle_events",
)


def validate(context):
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")
    token["files"] = {_catalogue.CATALOGUE_FILE.name: synpp_tokens.text_file_sha256(_catalogue.CATALOGUE_FILE)}
    token["archive"] = _emissions_inputs.archive_identity(context.config("output_path"))
    layer_path = context.config("indicators_settlement_units_path")
    if layer_path:
        # The layer is a read input: a changed file must re-run the stage.
        token["files"]["settlement_units"] = layer_sha256(layer_path)
    walk = read_walk_network_settings(context)
    if walk is not None:
        # The OSM extract is a read input when the network qualifier is on.
        token["files"]["walk_network_osm"] = synpp_tokens.file_sha256(walk["osm_path"])
    return token


def configure(context):
    context.stage(MUNICIPALITIES_STAGE)
    context.stage(REGIOSTAR_STAGE)
    context.config("output_path")
    values = {key: context.config(key, default) for key, default in DEFAULTS.items()}
    if values["indicators_pt_walk_network_enabled"] and not values["indicators_pt_walk_network_osm_path"]:
        # Only then the walk network comes from the pipeline's OSM extract: off, no new key is declared.
        context.config("data_path")
        context.config("osm_network_path", OSM_NETWORK_PATH_DEFAULT)


def read_settings(context) -> dict:
    settings = {key[len("indicators_"):]: context.config(key) for key in DEFAULTS
                if key not in SETTLEMENT_UNIT_KEYS and key not in WALK_NETWORK_KEYS and key != LOST_DRIVER_KEY}
    for key in ("pt_bus_access_meters", "pt_rail_access_meters", "proximity_threshold_meters",
                "jobs_radius_meters", "pt_detour_factor"):
        if not isinstance(settings[key], (int, float)) or settings[key] <= 0:
            raise ValueError(f"indicators_{key} must be a positive number of metres, got {settings[key]!r}")
    for key in ("max_unassigned_share", "max_residents_without_home_share"):
        share = settings[key]
        if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
            raise ValueError(f"indicators_{key} must lie in [0, 1], got {share!r}")
    for key in ("modes", "proximity_activity_types", "mix_activity_types", "grid_group_dimensions"):
        if not isinstance(settings[key], (list, tuple)) or not settings[key]:
            raise ValueError(f"indicators_{key} must be a non-empty list, got {settings[key]!r}")
    unknown = set(settings["grid_group_dimensions"]) - set(_groups.GROUP_DIMENSIONS)
    if unknown:
        raise ValueError(f"indicators_grid_group_dimensions holds unknown dimensions {sorted(unknown)}")
    for key in ("ts06_enabled", "ts04_enabled"):
        if not isinstance(settings[key], bool):
            raise ValueError(f"indicators_{key} must be true or false, got {settings[key]!r}")
    share = settings["ts06_max_conservation_difference_share"]
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
        raise ValueError(f"indicators_ts06_max_conservation_difference_share must lie in [0, 1], got {share!r}")
    return settings


def event_indicators(archive, settings: dict, links: pd.DataFrame, link_zones: pd.DataFrame, zone_systems: list,
                     persons: pd.DataFrame, schedule: dict, scale: float, ts01_rows: list, optional: set) -> tuple:
    """TS06 and TS04 rows and report blocks from one pass over output_events (``traffic_events``).

    An indicator whose switch is off, or TS04 without ``output_transitVehicles``, goes into
    ``optional`` (the coverage check then does not expect it) and gets no row and no report block.
    """
    rows, blocks = [], {}
    ts06_on = settings["ts06_enabled"]
    ts04_on = settings["ts04_enabled"]
    if not ts06_on:
        logger.info("%s TS06 off (indicators_ts06_enabled=false)", _LOG_TAG)
        optional.add("TS06")
    if not ts04_on:
        logger.info("%s TS04 off (indicators_ts04_enabled=false)", _LOG_TAG)
        optional.add("TS04")
    elif not (Path(archive) / _tables.TRANSIT_VEHICLES_FILE).exists():
        logger.warning("%s %s is missing from the archive: TS04 is not computed", _LOG_TAG,
                       Path(archive) / _tables.TRANSIT_VEHICLES_FILE)
        optional.add("TS04")
        ts04_on = False
    if not (ts06_on or ts04_on):
        return rows, blocks
    started = time.monotonic()
    scheduled = {vehicle for ids in schedule["routes"]["vehicle_ids"] for vehicle in ids} | schedule["next_day_vehicle_ids"]
    codes = _traffic_events.zone_codes(link_zones, zone_systems) if ts06_on else None
    offered, route_modes = None, None
    if ts04_on:
        offered = _traffic_events.offered_capacity_km(schedule, _tables.read_transit_vehicles(archive),
                                                      links.set_index("link")["length"].astype(float))
        routes = schedule["routes"]
        route_modes = dict(zip(zip(routes["line_id"], routes["route_id"]), routes["transport_mode"]))
    scan = _traffic_events.scan_events(
        Path(archive) / "output_events.xml.gz", links["link"].tolist(), links["length"].astype(float).to_numpy(),
        persons=set(persons["person"]), codes=codes, scheduled_vehicles=scheduled, route_modes=route_modes)
    seconds = time.monotonic() - started
    logger.info("%s event pass for%s%s in %.0f s", _LOG_TAG, " TS06" if ts06_on else "", " TS04" if ts04_on else "",
                seconds)
    if ts06_on:
        ts06_rows = _traffic_events.relation_rows(scan, codes, scale)
        _traffic_events.log_endpoint_rules(scan.ts06_counts)
        conservation = _traffic_events.conservation_check(
            ts06_rows, ts01_rows, settings["ts06_max_conservation_difference_share"])
        blocks["ts06"] = {**scan.ts06_counts, "conservation_check_against_ts01": conservation,
                          "event_pass_seconds": seconds}
        rows.extend(ts06_rows)
    if ts04_on:
        rows.extend(_traffic_events.occupancy_rows(scan, offered, scale))
        blocks["ts04"] = {**_traffic_events.ts04_report(scan, offered, scale), "event_pass_seconds": seconds}
    return rows, blocks


def read_settlement_unit_settings(context):
    """Settings of the optional settlement_type zone system, or ``None`` when no layer is configured.

    With a layer, the type column and the version text are required (the version is the layer's
    provenance in the report; ADR-0221 D14 leaves the layer and its version to the partner work
    package) and the bound on resident homes outside every unit must lie in [0, 1].
    """
    settings = {key[len("indicators_settlement_units_"):]: context.config(key) for key in SETTLEMENT_UNIT_KEYS}
    if not settings["path"]:
        return None
    for key in ("type_column", "version"):
        if not isinstance(settings[key], str) or not settings[key].strip():
            raise ValueError(f"indicators_settlement_units_{key} must be a non-empty text when "
                             f"indicators_settlement_units_path is set, got {settings[key]!r}")
    for key in ("max_home_outside_share", "min_link_inside_share"):
        share = settings[key]
        if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
            raise ValueError(f"indicators_settlement_units_{key} must lie in [0, 1], got {share!r}")
    return settings


def read_walk_network_settings(context):
    """Settings of the walk-network qualifier ``network`` of US07, or ``None`` when it is off.

    On, the OSM extract is ``indicators_pt_walk_network_osm_path`` or, without it,
    ``<data_path>/<osm_network_path>`` (the pipeline's road-network source); it must exist. The snap
    bound is a positive number of metres, the bound on the share of homes beyond it lies in [0, 1].
    """
    enabled = context.config("indicators_pt_walk_network_enabled")
    if not isinstance(enabled, bool):
        raise ValueError(f"indicators_pt_walk_network_enabled must be true or false, got {enabled!r}")
    if not enabled:
        return None
    settings = {key[len("indicators_pt_walk_network_"):]: context.config(key) for key in WALK_NETWORK_KEYS}
    if settings["osm_path"]:
        settings["osm_path_source"] = "indicators_pt_walk_network_osm_path"
    else:
        settings["osm_path"] = os.path.join(context.config("data_path"), context.config("osm_network_path"))
        settings["osm_path_source"] = "data_path/osm_network_path"
    if not Path(settings["osm_path"]).is_file():
        raise FileNotFoundError(f"walk network: the OSM extract {settings['osm_path']} ({settings['osm_path_source']}) "
                                "does not exist; set indicators_pt_walk_network_osm_path or switch "
                                "indicators_pt_walk_network_enabled off")
    snap = settings["max_snap_meters"]
    if isinstance(snap, bool) or not isinstance(snap, (int, float)) or snap <= 0:
        raise ValueError(f"indicators_pt_walk_network_max_snap_meters must be a positive number of metres, got {snap!r}")
    share = settings["max_far_snap_share"]
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
        raise ValueError(f"indicators_pt_walk_network_max_far_snap_share must lie in [0, 1], got {share!r}")
    return settings


def us07_comparison(long: pd.DataFrame, zone_systems: list) -> dict:
    """US07 straight line, detour and network side by side per zone (group ``all``), and their range.

    For the report; the 1 km grid is left out (too many cells to read). Per zone system: the values
    of every zone, and minimum and maximum over the zones that are not low-sample.
    """
    names = {"": "straight_line", "detour": "detour", "network": "network"}
    rows = long[(long["indicator_id"] == "US07") & (long["group_dimension"] == "all")
                & long["qualifier"].isin(list(names)) & (long["zone_id"] != _zones.UNASSIGNED)]
    comparison = {}
    for system in zone_systems:
        if system == "grid_1km":
            continue
        part = rows[rows["zone_system"] == system]
        table = part.pivot(index="zone_id", columns="qualifier", values="value").rename(columns=names)
        reliable = part[~part["low_sample"].astype(bool)].pivot(
            index="zone_id", columns="qualifier", values="value").rename(columns=names)
        comparison[system] = {
            "unit": "%",
            "zones": {str(zone): {name: float(value) for name, value in values.items()}
                      for zone, values in table.to_dict(orient="index").items()},
            "range_over_zones_not_low_sample": {
                name: {"min": float(reliable[name].min()), "max": float(reliable[name].max())}
                for name in reliable.columns} if len(reliable) else {},
        }
    return comparison


def layer_sha256(path) -> str:
    """sha256 of a settlement unit layer: one file (e.g. GeoPackage), a shapefile with its sibling
    files of the same stem (.dbf holds the type ids), or every file of a layer directory (e.g. an
    Esri file geodatabase).

    Several files are hashed over their names and raw bytes in sorted order, so a renamed or
    changed member changes the digest.
    """
    path = Path(path)
    if path.is_file() and path.suffix.lower() != ".shp":
        return synpp_tokens.file_sha256(path)
    if path.is_file():
        root, members = path.parent, [p for p in path.parent.iterdir() if p.is_file() and p.stem == path.stem]
    elif path.is_dir():
        root, members = path, [p for p in path.rglob("*") if p.is_file()]
    else:
        raise FileNotFoundError(f"indicators_settlement_units_path: {path} does not exist")
    digest = hashlib.sha256()
    for member in sorted(members):
        digest.update(member.relative_to(root).as_posix().encode("utf-8"))
        digest.update(synpp_tokens.file_sha256(member).encode("ascii"))
    return digest.hexdigest()


def check_home_outside_share(home_counts: dict, limit: float, layer_path) -> None:
    """Raise when more resident homes than ``limit`` lie in no settlement unit.

    Homes are buildings and settlement units are merged building footprints: almost every home
    must lie in a unit. A high share means a wrong layer, a wrong CRS or a layer that covers only
    part of the study area.
    """
    share = home_counts["outside_settlement_units_share"]
    if share > limit:
        raise ValueError(
            f"settlement_type: {100.0 * share:.2f}% of the resident homes lie in no settlement unit of {layer_path} "
            f"(bound indicators_settlement_units_max_home_outside_share={limit}); check the layer, its CRS and its "
            "coverage of the study area")


def link_inside_shares(link_zones: pd.DataFrame, links: pd.DataFrame, limit: float) -> dict:
    """Share of the territory's links that start inside a settlement unit, by count and by car vehicle-km.

    A link is placed by its first vertex; a unit is merged building footprints, which often hold no
    road space. Below ``limit`` the link-based values by settlement type (TS01, CI14, US06, US10)
    describe only a small part of the traffic, so the stage warns (it does not raise: the layer may be
    right and the roads simply lie between the footprints).
    """
    column = link_zones[_zones.SETTLEMENT_TYPE_SYSTEM].to_numpy()
    territory = column != _zones.UNASSIGNED
    inside = territory & (column != _zones.OUTSIDE_SETTLEMENT_UNITS)
    vehicle_km = (links["vol_car"].astype(float) * links["length"].astype(float) / 1000.0).to_numpy()
    territory_km = float(vehicle_km[territory].sum())
    shares = {
        "inside_share_of_territory_links": float(inside.sum()) / territory.sum() if territory.sum() else 0.0,
        "inside_share_of_territory_car_vehicle_km": float(vehicle_km[inside].sum()) / territory_km if territory_km else 0.0,
        "min_link_inside_share": limit,
    }
    logger.info("%s settlement_type, links in the territory: %.2f%% start inside a unit, carrying %.2f%% of the car "
                "vehicle-km", _LOG_TAG, 100.0 * shares["inside_share_of_territory_links"],
                100.0 * shares["inside_share_of_territory_car_vehicle_km"])
    if min(shares["inside_share_of_territory_links"], shares["inside_share_of_territory_car_vehicle_km"]) < limit:
        logger.warning("%s settlement_type: below %.0f%% of the territory's links or car vehicle-km start inside a "
                       "settlement unit (indicators_settlement_units_min_link_inside_share); TS01, CI14, US06 and "
                       "US10 by settlement type describe only the traffic on links starting inside a unit",
                       _LOG_TAG, 100.0 * limit)
    return shares


def _settlement_type_counts(label: str, zones: pd.DataFrame) -> dict:
    """Counts and shares of points inside a settlement unit, outside every unit and unassigned."""
    column = zones[_zones.SETTLEMENT_TYPE_SYSTEM]
    total = int(len(column))
    unassigned = int((column == _zones.UNASSIGNED).sum())
    outside = int((column == _zones.OUTSIDE_SETTLEMENT_UNITS).sum())
    inside = total - unassigned - outside
    counts = {"total": total, "inside_settlement_unit": inside, "outside_settlement_units": outside,
              "unassigned": unassigned}
    for key in ("inside_settlement_unit", "outside_settlement_units", "unassigned"):
        counts[f"{key}_share"] = counts[key] / total if total else 0.0
    logger.info("%s settlement_type, %s: inside a unit %d/%d (%.2f%%), outside every unit %d (%.2f%%), "
                "unassigned %d (%.2f%%)", _LOG_TAG, label, inside, total, 100.0 * counts["inside_settlement_unit_share"],
                outside, 100.0 * counts["outside_settlement_units_share"], unassigned, 100.0 * counts["unassigned_share"])
    return counts


def check_residents_have_homes(counts: dict, limit: float) -> None:
    """Raises when more than ``limit`` of the persons without a subpopulation have no home in the archive.

    A resident keeps the home activity when eqasim cuts the plan at the area border; the home of most
    in-commuters lies beyond it and becomes an ``outside`` activity (78 % of them on prod100_cold_20261205, 4.5 % of all
    residents and in-commuters). Many persons without both are thus the in-commuters of an archive that did not label
    them (before ADR-0182), and would count as residents.

    A test of a share, not of a person: it finds an archive whose in-commuters are unlabelled as a whole. It does not
    find a few of them (below ``limit`` the homeless are left out and counted), nor those who keep a home in the cut
    plan (22 % on that archive): in an archive that passes, they would count as residents."""
    without, residents = counts["residents_without_home"], counts["residents"]
    if without > limit * residents:
        raise ValueError(f"{without} of {residents} persons without a subpopulation have no home activity (bound "
                         f"indicators_max_residents_without_home_share={limit}); the archive probably holds in-commuters "
                         "without the subpopulation 'incommuter' (runs before ADR-0182), so its residents cannot be told "
                         "apart")


def _check_unassigned(label: str, zones: pd.DataFrame, limit: float, counts: dict) -> None:
    unassigned = int((zones["gemeinde"] == _zones.UNASSIGNED).sum())
    share = unassigned / len(zones) if len(zones) else 0.0
    counts[f"{label}_outside_municipalities"] = unassigned
    counts[f"{label}_total"] = int(len(zones))
    logger.info("%s %s: primary %d/%d inside a municipality (%.2f%%), unassigned %d (%.2f%%)", _LOG_TAG, label,
                len(zones) - unassigned, len(zones), 100.0 * (1 - share), unassigned, 100.0 * share)
    if share > limit:
        raise ValueError(f"{label}: {100.0 * share:.2f}% lie in no municipality polygon (bound "
                         f"indicators_max_unassigned_share={limit}); the polygons do not cover the archive")


def execute(context):
    started = time.monotonic()
    settings = read_settings(context)
    output_path = context.config("output_path")
    archive = _matsim_archive.resolve_matsim_archive(output_path)
    if archive is None:
        raise ValueError(_matsim_archive.archive_missing_reason(output_path))
    sample_size = _emissions_inputs.archive_sample_size(archive)
    if sample_size is None or not 0.0 < sample_size <= 1.0:
        raise ValueError(f"{archive}/output_config.xml names no usable eqasim sampleSize ({sample_size!r})")
    scale = 1.0 / sample_size
    catalogue = _catalogue.load()
    counts = {}

    municipalities = _zones.build_municipalities(context.stage(MUNICIPALITIES_STAGE), context.stage(REGIOSTAR_STAGE))
    areas = _zones.zone_areas_km2(municipalities)

    settlement = read_settlement_unit_settings(context)
    zone_systems = _zones.active_zone_systems(settlement is not None)
    units, settlement_report = None, None
    if settlement is not None:
        units, unit_counts = _zones.read_settlement_units(settlement["path"], settlement["type_column"],
                                                          settlement["layer_name"])
        type_areas, unit_counts["units_outside_municipalities"] = _zones.settlement_type_areas_km2(units, municipalities)
        areas.update(type_areas)
        settlement_report = {
            "path": str(settlement["path"]), "layer_name": settlement["layer_name"],
            "sha256": layer_sha256(settlement["path"]), "version": settlement["version"],
            "type_column": settlement["type_column"],
            "max_home_outside_share": settlement["max_home_outside_share"],
            "min_link_inside_share": settlement["min_link_inside_share"],
            **unit_counts, "points_in_several_units": 0,
            "type_area_km2": {zone_id: area for (_system, zone_id), area in sorted(type_areas.items())},
        }
        logger.info("%s settlement_type zone system on: %s (version %s), %d units of %d types, %d invalid geometries "
                    "repaired, %d units wholly outside the municipalities", _LOG_TAG, settlement["path"],
                    settlement["version"], unit_counts["units"], unit_counts["types"],
                    unit_counts["invalid_geometries_repaired"], unit_counts["units_outside_municipalities"])
        if unit_counts["invalid_geometries_repaired"]:
            logger.warning("%s %d settlement units had an invalid geometry and were repaired with make_valid",
                           _LOG_TAG, unit_counts["invalid_geometries_repaired"])

    def assign(x, y):
        zones = _zones.assign_points(x, y, municipalities)
        if units is not None:
            types, in_several = _zones.settlement_types_of_points(
                x, y, units, zones["study_area"].to_numpy() != _zones.UNASSIGNED)
            zones[_zones.SETTLEMENT_TYPE_SYSTEM] = types
            settlement_report["points_in_several_units"] += in_several
        return zones

    persons = _tables.read_persons(archive)
    residents = persons[_groups.resident_mask(persons)].reset_index(drop=True)
    counts["persons_in_archive"], counts["residents"] = int(len(persons)), int(len(residents))
    activities = _tables.read_activities(archive)
    home, home_counts = _groups.home_locations(activities, residents)
    counts.update(home_counts)
    counts["residents_without_home"] = int(len(residents) - len(home))
    logger.info("%s homes: %d from the activities, %d from the plan's first activity (persons without any "
                "activity row), %d without a home", _LOG_TAG, home_counts["homes_from_activities"],
                home_counts["homes_from_plan_first_activity"], counts["residents_without_home"])
    if counts["residents_without_home"]:
        logger.warning("%s %d residents have no home and are left out of every per-resident indicator",
                       _LOG_TAG, counts["residents_without_home"])
    check_residents_have_homes(counts, settings["max_residents_without_home_share"])
    residents = residents[residents["person"].isin(set(home["person"]))].reset_index(drop=True)
    home = home.set_index("person").loc[residents["person"]].reset_index()
    home_zones = assign(home["home_x"].to_numpy(), home["home_y"].to_numpy())
    _check_unassigned("resident homes", home_zones, settings["max_unassigned_share"], counts)
    if settlement_report is not None:
        settlement_report["resident_homes"] = _settlement_type_counts("resident homes", home_zones)
        check_home_outside_share(settlement_report["resident_homes"], settlement["max_home_outside_share"],
                                 settlement["path"])

    trips, legs = _tables.read_trips(archive), _tables.read_legs(archive)
    cut_counts = _behaviour.cut_trip_counts(trips, legs, set(residents["person"].astype(str)))
    counts["residents_with_trip_across_border"] = int(_groups.cross_border_mask(residents).sum())
    counts.update(cut_counts)
    logger.info("%s trips cut at the area border (%d residents): %d of %d rows count as trips (%d of them of mode "
                "outside); not counted: %d pieces between two crossings (their km and time are kept) and %d connectors "
                "of mode outside; %.0f km and %.0f h of connector legs left out of distances and times", _LOG_TAG,
                counts["residents_with_trip_across_border"], cut_counts["resident_trips_counted"],
                cut_counts["resident_trip_rows"], cut_counts["resident_trips_of_mode_outside_counted"],
                cut_counts["resident_trip_pieces_between_crossings"],
                cut_counts["resident_outside_connectors_not_counted"], cut_counts["resident_outside_legs_km_left_out"],
                cut_counts["resident_outside_legs_hours_left_out"])
    metrics = _behaviour.person_metrics(residents, trips, legs, settings["modes"])
    schedule = _tables.read_transit_schedule(archive)
    counts["transit_departures"] = int(schedule["routes"]["n_departures"].sum())
    counts["transit_next_day_copies_left_out"] = schedule["next_day_copies"]
    counts["transit_next_day_suffix_without_original"] = schedule["next_day_suffix_without_original"]
    facilities = _tables.read_facilities(archive)
    stops = _structure.stop_service(schedule)
    workplaces = activities[activities["activity_type"] == "work"].drop_duplicates(["person", "facility_id"])
    structure_metrics = _structure.person_metrics(home, stops, facilities, settings, workplaces, scale)
    walk = read_walk_network_settings(context)
    walk_report = None
    if walk is not None:
        walk_report = {key: walk[key] for key in ("osm_path", "osm_path_source", "max_snap_meters",
                                                  "max_far_snap_share")}
        walk_report["source"] = _walk_network.source_record(walk["osm_path"])
        logger.info("%s walk network on: %s (%s), data date %s", _LOG_TAG, walk["osm_path"], walk["osm_path_source"],
                    walk_report["source"]["osmosis_replication_timestamp"])
        # A walk of length D stays within D of the home: the box widened by the largest access distance is exact.
        margin = max(settings["pt_bus_access_meters"], settings["pt_rail_access_meters"])
        graph, walk_report["read"] = _walk_network.read_osm_walk_graph(
            walk["osm_path"], _walk_network.bounding_box(home["home_x"], home["home_y"], margin), _zones.MODEL_CRS)
        access, walk_report["access"] = _walk_network.network_access(
            graph, home["home_x"].to_numpy(), home["home_y"].to_numpy(), stops,
            bus_distance_meters=settings["pt_bus_access_meters"],
            rail_distance_meters=settings["pt_rail_access_meters"],
            min_departures_per_day=settings["pt_min_departures_per_day"], max_snap_meters=walk["max_snap_meters"],
            straight_line_access=structure_metrics["transit_access"].to_numpy())
        _walk_network.check_far_snap_share(walk_report["access"], walk["max_far_snap_share"], walk["osm_path"])
        structure_metrics["transit_access_network"] = access
    fleet = _tables.read_vehicle_fleet(archive)
    lost_driver_limit = context.config(LOST_DRIVER_KEY)
    if isinstance(lost_driver_limit, bool) or not isinstance(lost_driver_limit, (int, float)) or not 0.0 <= lost_driver_limit <= 1.0:
        raise ValueError(f"{LOST_DRIVER_KEY} must lie in [0, 1], got {lost_driver_limit!r}")
    execution = _traffic.reconcile_c1_events(archive, fleet=fleet, allow_legacy=True,
                                             max_lost_driver_share=lost_driver_limit)
    if execution is None:
        fleet_metrics = _traffic.fleet_person_metrics(
            metrics["person"], metrics["person"].map(legs.loc[legs["mode"] == "car", "person"].value_counts()).fillna(0),
            fleet,
            settings["low_emission_technologies"])
    else:
        expected = legs.loc[legs["mode"] == "car", "person"].value_counts()
        # The legs table leaves out a drive that MATSim gave up in traffic.
        observed = execution.legs.loc[execution.legs["exit_s"].notna(), "person"].value_counts()
        resident_ids = persons.loc[_groups.resident_mask(persons), "person"]
        difference = expected.sub(observed, fill_value=0).reindex(resident_ids, fill_value=0)
        if difference.ne(0).any():
            raise ValueError(f"C1 car legs minus traffic entries per resident: {difference[difference != 0].head()}")
        counts["c1"] = dict(execution.summary, max_lost_driver_share=lost_driver_limit)
        fleet_metrics = _traffic.realized_fleet_person_metrics(
            metrics["person"], execution, settings["low_emission_technologies"])

    groups_frame = _groups.person_groups(residents, child_age_limit_years=settings["child_age_limit_years"],
                                         age_band_limits_years=settings["age_band_limits_years"])
    counts["income_quintile_shares"] = groups_frame["income_quintile"].value_counts(normalize=True).sort_index().to_dict()
    counts["residents_with_unknown_income"] = int((groups_frame["income_quintile"] == "unknown").sum())
    if counts["residents_with_unknown_income"]:
        logger.warning("%s %d residents have no household income and form the income group 'unknown'",
                       _LOG_TAG, counts["residents_with_unknown_income"])
    person_frame = pd.concat([
        home_zones.reset_index(drop=True),
        groups_frame.drop(columns="person"),
        metrics.reset_index(drop=True),
        structure_metrics.drop(columns="person").reset_index(drop=True),
        fleet_metrics.drop(columns="person").reset_index(drop=True),
    ], axis=1)
    ratios = [*_behaviour.ratios(settings["modes"]), *_structure.ratios(settings, network=walk is not None),
              *_traffic.fleet_ratios()]
    metric_columns = sorted({column for ratio in ratios for column in (ratio.numerator, ratio.denominator)})
    sums = _aggregate.cell_sums(person_frame, metric_columns, zone_systems,
                                list(_groups.GROUP_DIMENSIONS), list(settings["grid_group_dimensions"]))
    person_rows = _aggregate.ratios_to_long(sums, ratios, settings["min_persons_per_cell"])

    links = _tables.read_links(archive)
    link_coordinates = _structure.link_from_node_coordinates(links)
    link_zones = assign(link_coordinates["x"].to_numpy(), link_coordinates["y"].to_numpy())
    counts["links_outside_municipalities"] = int((link_zones["gemeinde"] == _zones.UNASSIGNED).sum())
    counts["links_total"] = int(len(links))
    if settlement_report is not None:
        settlement_report["links"] = _settlement_type_counts("links", link_zones)
        settlement_report["links"].update(
            link_inside_shares(link_zones, links, settlement["min_link_inside_share"]))
    workplace_zones = assign(workplaces["coord_x"].to_numpy(), workplaces["coord_y"].to_numpy())
    facility_zones = assign(facilities["x"].to_numpy(), facilities["y"].to_numpy())
    for label, frame in (("workplaces", workplace_zones), ("facility_types", facility_zones)):
        counts[f"{label}_outside_municipalities"] = int((frame["gemeinde"] == _zones.UNASSIGNED).sum())
        counts[f"{label}_total"] = int(len(frame))
    facility_zones["activity_type"] = facilities["activity_type"].to_numpy()
    nodes, counts["intersections_without_position"] = _structure.intersection_nodes(links)
    node_zones = assign(nodes["x"].to_numpy(), nodes["y"].to_numpy())
    lane_frame = link_zones.copy()
    lane_frame["lane_km"] = _traffic.lane_km(links)
    ts01_rows = _traffic.road_vehicle_km(links, link_zones, scale, zone_systems)
    total_rows = [
        *_structure.zone_totals(residents_zones=home_zones, workplaces_zones=workplace_zones,
                                facility_zones=facility_zones, node_zones=node_zones, lane_km_zones=lane_frame,
                                areas=areas, scale=scale, mix_types=list(settings["mix_activity_types"]),
                                zone_systems=zone_systems),
        *ts01_rows,
        *_traffic.transit_vehicle_km(schedule, links),
        *_eu_umi.su1_rows(person_frame, settings["eu_su1_mode_classes"], [*settings["modes"], "other"], scale,
                          zone_systems),
    ]
    hour_rows, hour_counts = _behaviour.departure_hour_rows(
        trips[_behaviour.counted_trips(trips)], pd.concat([residents[["person"]], home_zones], axis=1), settings["modes"], scale, zone_systems)
    total_rows.extend(hour_rows)
    counts.update(hour_counts)
    logger.info("%s MB18: %d resident trips by departure hour, %d of them after 24:00 (last hour %d); %d trips of "
                "residents whose home lies in no municipality are in no row", _LOG_TAG,
                hour_counts["mb18_resident_trips"], hour_counts["mb18_departures_after_24h"],
                hour_counts["mb18_last_hour"], hour_counts["mb18_trips_of_residents_outside_municipalities"])
    fleet_rows, fleet_counts = _eu_umi.su2_rows(
        fleet, pd.concat([residents[["person"]], home_zones], axis=1), scale, zone_systems)
    access_rows, access_counts = _eu_umi.ac1_rows(schedule, settings["eu_ac1_peak_windows_seconds"])
    total_rows.extend(fleet_rows)
    total_rows.extend(access_rows)
    counts.update(fleet_counts)
    counts.update(access_counts)
    congestion_file = Path(archive) / _tables.TRAFFIC_BY_ROAD_TYPE_FILE
    if congestion_file.exists():
        total_rows.extend(_traffic.congestion_passthrough(congestion_file))
    else:
        logger.warning("%s %s is missing: TS03 is not computed for this archive", _LOG_TAG, congestion_file)
    counts["ts03_source_present"] = congestion_file.exists()
    optional = {"TS03"}
    # Last, so that with both switches off every earlier row keeps its place in the long table.
    event_rows, event_blocks = event_indicators(archive, settings, links, link_zones, zone_systems, persons, schedule,
                                                scale, ts01_rows, optional)
    total_rows.extend(event_rows)

    long = pd.concat([person_rows, _aggregate.totals_to_long(total_rows)], ignore_index=True)
    produced = set(long["indicator_id"])
    if fleet_counts["fleet_cars_of_residents"] == 0:
        # An archive without household-fleet cars (fleet model off: ids <person>:car, default_car)
        # has no CI13; that is a property of the archive, not a drift of the catalogue.
        logger.warning("%s the archive has no fleet car of a resident (ids <person>:car:<n>): CI13 not computed",
                       _LOG_TAG)
        optional.add("CI13")
    coverage = _catalogue.check_coverage(catalogue, produced, optional=optional)

    relations = _relations.gemeinde_correlations(long, catalogue)
    stage_dir = Path(context.path())
    long.to_csv(stage_dir / LONG_FILE_NAME, index=False)
    relations.to_csv(stage_dir / RELATIONS_FILE_NAME, index=False)
    link_zone_table = pd.concat([links[["link"]].reset_index(drop=True),
                                 link_zones[zone_systems].reset_index(drop=True)], axis=1)
    link_zone_table.to_csv(stage_dir / LINK_ZONES_FILE_NAME, index=False)
    pd.DataFrame([{"zone_system": system, "zone_id": zone_id, "area_km2": area}
                  for (system, zone_id), area in sorted(areas.items())],
                 columns=["zone_system", "zone_id", "area_km2"]).to_csv(stage_dir / ZONE_AREAS_FILE_NAME, index=False)
    report = {
        "stage": __name__,
        "classification": "model output; compared to no reference value",
        "archive": str(archive),
        "archive_info": _emissions_inputs.archive_identity(output_path),
        "sample_size": sample_size,
        "scale_applied_to_totals": scale,
        "settings": settings,
        "counts": counts,
        "catalogue_sha256": synpp_tokens.text_file_sha256(_catalogue.CATALOGUE_FILE),
        "coverage": coverage,
        "rows": int(len(long)),
        "low_sample_rows": int(long["low_sample"].sum()),
        "crs": {"model": _zones.MODEL_CRS, "grid": _zones.GRID_CRS},
    }
    report.update(event_blocks)
    if settlement_report is not None:
        # Only when on: a run without the zone system keeps the report content unchanged.
        if settlement_report["points_in_several_units"]:
            logger.warning("%s %d assigned points lie in more than one settlement unit (overlapping units); each took "
                           "the first unit of the layer", _LOG_TAG, settlement_report["points_in_several_units"])
        report["settlement_units"] = settlement_report
    if walk_report is not None:
        # Only when on: a run without the qualifier keeps the report content unchanged.
        walk_report["us07_comparison"] = us07_comparison(long, zone_systems)
        report["walk_network"] = walk_report
    with open(stage_dir / REPORT_FILE_NAME, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True, default=_json_default)
    logger.info("%s %d rows, %d indicators, %d residents in %.0f s; report %s", _LOG_TAG, len(long), len(produced),
                counts["residents"], time.monotonic() - started, stage_dir / REPORT_FILE_NAME)
    return {"long_path": LONG_FILE_NAME, "relations_path": RELATIONS_FILE_NAME, "report_path": REPORT_FILE_NAME,
            "link_zones_path": LINK_ZONES_FILE_NAME, "zone_areas_path": ZONE_AREAS_FILE_NAME,
            "sample_size": sample_size, "residents": counts["residents"],
            "residents_scaled": counts["residents"] * scale}


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (set, tuple)):
        return sorted(value)
    raise TypeError(f"not JSON serialisable: {type(value)}")
