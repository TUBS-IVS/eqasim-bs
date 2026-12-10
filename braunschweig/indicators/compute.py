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

The stage refuses to finish when an indicator the catalogue marks ``computed`` was not produced,
or when it produced an id the catalogue does not hold: the catalogue and the code cannot drift.

Climate indicators that need emission factors are computed by ``braunschweig.indicators.climate``
on top of this stage and ``braunschweig.emissions.summary``.
"""
from __future__ import annotations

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
    "indicators_pt_detour_factor": 1.3,
    "indicators_jobs_radius_meters": 7500.0,
    "indicators_eu_su1_mode_classes": {
        "walk": "walking", "bicycle": "cycling", "car": "individual_motorised",
        "car_passenger": "individual_motorised", "pt": "public_transport",
        "outside": "unknown_leaves_model", "truck": "other", "other": "other",
    },
    "indicators_eu_ac1_peak_windows_seconds": [[25200, 28800], [57600, 61200]],
}

#: Own and imported helpers whose source shapes this stage's output (hashed by validate()).
#: matsim_archive and emissions.inputs give the archive path, sample size and identity.
_HELPER_MODULES = (_aggregate, _tables, _behaviour, _catalogue, _eu_umi, _groups, _relations, _structure, _traffic,
                   _zones, _matsim_archive, _emissions_inputs)
#: Import closure of the helpers (ADR-0136): zones uses the ARS->AGS key of the RegioStaR stage
#: module; emissions.inputs imports the rest of the emission view code.
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.emissions.hbefa_tables",
    "braunschweig.emissions.road_types",
    "braunschweig.emissions.table_keys",
    "braunschweig.emissions.vehicle_types",
    "braunschweig.emissions.view",
)


def validate(context):
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")
    token["files"] = {_catalogue.CATALOGUE_FILE.name: synpp_tokens.text_file_sha256(_catalogue.CATALOGUE_FILE)}
    token["archive"] = _emissions_inputs.archive_identity(context.config("output_path"))
    return token


def configure(context):
    context.stage(MUNICIPALITIES_STAGE)
    context.stage(REGIOSTAR_STAGE)
    context.config("output_path")
    for key, default in DEFAULTS.items():
        context.config(key, default)


def read_settings(context) -> dict:
    settings = {key[len("indicators_"):]: context.config(key) for key in DEFAULTS}
    for key in ("pt_bus_access_meters", "pt_rail_access_meters", "proximity_threshold_meters",
                "jobs_radius_meters", "pt_detour_factor"):
        if not isinstance(settings[key], (int, float)) or settings[key] <= 0:
            raise ValueError(f"indicators_{key} must be a positive number of metres, got {settings[key]!r}")
    share = settings["max_unassigned_share"]
    if not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
        raise ValueError(f"indicators_max_unassigned_share must lie in [0, 1], got {share!r}")
    for key in ("modes", "proximity_activity_types", "mix_activity_types", "grid_group_dimensions"):
        if not isinstance(settings[key], (list, tuple)) or not settings[key]:
            raise ValueError(f"indicators_{key} must be a non-empty list, got {settings[key]!r}")
    unknown = set(settings["grid_group_dimensions"]) - set(_groups.GROUP_DIMENSIONS)
    if unknown:
        raise ValueError(f"indicators_grid_group_dimensions holds unknown dimensions {sorted(unknown)}")
    return settings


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

    def assign(x, y):
        return _zones.assign_points(x, y, municipalities)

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
    residents = residents[residents["person"].isin(set(home["person"]))].reset_index(drop=True)
    home = home.set_index("person").loc[residents["person"]].reset_index()
    home_zones = assign(home["home_x"].to_numpy(), home["home_y"].to_numpy())
    _check_unassigned("resident homes", home_zones, settings["max_unassigned_share"], counts)

    trips, legs = _tables.read_trips(archive), _tables.read_legs(archive)
    metrics = _behaviour.person_metrics(residents, trips, legs, settings["modes"])
    schedule = _tables.read_transit_schedule(archive)
    facilities = _tables.read_facilities(archive)
    stops = _structure.stop_service(schedule)
    workplaces = activities[activities["activity_type"] == "work"].drop_duplicates(["person", "facility_id"])
    structure_metrics = _structure.person_metrics(home, stops, facilities, settings, workplaces, scale)
    fleet = _tables.read_vehicle_fleet(archive)
    fleet_metrics = _traffic.fleet_person_metrics(
        metrics["person"], metrics.get("trips_car", pd.Series(0, index=metrics.index)), fleet,
        settings["low_emission_technologies"])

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
    ratios = [*_behaviour.ratios(settings["modes"]), *_structure.ratios(settings), *_traffic.fleet_ratios()]
    metric_columns = sorted({column for ratio in ratios for column in (ratio.numerator, ratio.denominator)})
    sums = _aggregate.cell_sums(person_frame, metric_columns, list(_zones.ZONE_SYSTEMS),
                                list(_groups.GROUP_DIMENSIONS), list(settings["grid_group_dimensions"]))
    person_rows = _aggregate.ratios_to_long(sums, ratios, settings["min_persons_per_cell"])

    links = _tables.read_links(archive)
    link_coordinates = _structure.link_from_node_coordinates(links)
    link_zones = assign(link_coordinates["x"].to_numpy(), link_coordinates["y"].to_numpy())
    counts["links_outside_municipalities"] = int((link_zones["gemeinde"] == _zones.UNASSIGNED).sum())
    counts["links_total"] = int(len(links))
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
    total_rows = [
        *_structure.zone_totals(residents_zones=home_zones, workplaces_zones=workplace_zones,
                                facility_zones=facility_zones, node_zones=node_zones, lane_km_zones=lane_frame,
                                areas=areas, scale=scale, mix_types=list(settings["mix_activity_types"]),
                                zone_systems=list(_zones.ZONE_SYSTEMS)),
        *_traffic.road_vehicle_km(links, link_zones, scale, list(_zones.ZONE_SYSTEMS)),
        *_traffic.transit_vehicle_km(schedule, links),
        *_eu_umi.su1_rows(person_frame, settings["eu_su1_mode_classes"], [*settings["modes"], "other"], scale,
                          list(_zones.ZONE_SYSTEMS)),
    ]
    fleet_rows, fleet_counts = _eu_umi.su2_rows(
        fleet, pd.concat([residents[["person"]], home_zones], axis=1), scale, list(_zones.ZONE_SYSTEMS))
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

    long = pd.concat([person_rows, _aggregate.totals_to_long(total_rows)], ignore_index=True)
    produced = set(long["indicator_id"])
    optional = {"TS03"}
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
                                 link_zones[list(_zones.ZONE_SYSTEMS)].reset_index(drop=True)], axis=1)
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
