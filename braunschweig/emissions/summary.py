"""synpp stage: totals, shares and provenance of a post-run emissions calculation (#688).

Reads the outputs of ``braunschweig.emissions.events`` and the view and pre-check of
``braunschweig.emissions.inputs``; writes into its own stage directory:

* ``emissions_by_pollutant.csv``: per pollutant the total (whole simulated time), the part
  before 24:00, the after-24:00 share, the derived value per vehicle-km and the units of the
  total and of the per-vehicle-km value;
* ``emissions_by_vehicle_group.csv``: the total per pollutant and vehicle group with its unit,
  and the vehicle-km of the group (groups: ``braunschweig.emissions.totals``);
* ``emissions_by_vehicle_class.csv`` (issue 837): the total per pollutant and vehicle class
  (``car``, ``heavy_truck`` and ``unclassified``; classes: ``braunschweig.emissions.totals``), with
  the class's own whole-network vehicle-km and the value per vehicle-km over them; the classes
  add up to ``emissions_by_pollutant.csv``;
* ``emissions_vehicle_km_by_type.csv`` (issue 837): the whole-network vehicle-km per vehicle type
  (the same event count the quality groups are built from), with the type's group, HBEFA category
  and vehicle class;

The columns are named after mass pollutants (``total_kg``, ``before_24h_kg``,
``gram_per_vehicle_km``) and keep those names for their readers; for ``FC_MJ`` (GJ, MJ per
vehicle-km) and ``PN`` (thousand particles, particles per vehicle-km) the columns ``unit_total``
and ``unit_per_vehicle_km`` give the unit (``totals.COMPONENT_BASE_UNITS``).
* ``emissions_summary_report.json``: both tables plus what is needed to reproduce and to judge
  the result: archive, the sha256 and ``Case`` of each HBEFA table, the settings, the sample
  size, the fallback share by vehicle-km and the excluded groups.

Cordon cold-start correction (``emissions_cordon_cold_start_correction``, default on; ADR-0209
B9, ``braunschweig.emissions.cordon_cold_starts``): the tool gives the first departure of every
vehicle that enters at the study-area cordon a cold start, although it arrives warm. With the
correction on, the stage subtracts exactly what the tool emitted for those departures and writes
corrected copies of the tool's files beside its own outputs:

* ``emissions_per_link_cordon_corrected.csv`` and ``emissions_per_vehicle_type_cordon_corrected.csv``
  (the tool's layout; the result names them under ``files["per_link"]`` and
  ``files["per_vehicle_type"]``, which the indicators read instead of the tool's files);
* ``cordon_cold_starts_report.json``: departures by class, lookup levels, the subtracted amount per
  pollutant and group with its unit, route and 24:00 counts, the negative-value check;

and every total of the two tables above, and the report, are the corrected ones; the uncorrected
total and before-24:00 value stay as two more columns of ``emissions_by_pollutant.csv`` and in the
report. With the correction off every output is byte-identical to the stage without it.

All values are MODEL output computed with the configured HBEFA tables. The stage compares them
to nothing: there is no reference value in the repository, and a plausible total is not a
validated one.

The fallback share (fleet vehicle-km answered below the detailed table) is logged and, when
above zero, logged as a warning. It is bounded before the Java run, by vehicle types, in
``braunschweig.emissions.inputs``. Driving by a vehicle that is in no vehicles file, by an
excluded type, and by an emitting type without any emission are each warned about.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import time

from braunschweig import synpp_tokens
from braunschweig.emissions import cordon_cold_starts as _cordon
from braunschweig.emissions import table_keys as _table_keys
from braunschweig.emissions import totals as _totals
from braunschweig.emissions import vehicle_km as _vehicle_km

logger = logging.getLogger(__name__)

_LOG_TAG = "[emissions.summary]"

INPUTS_STAGE = "braunschweig.emissions.inputs"
EVENTS_STAGE = "braunschweig.emissions.events"
BY_POLLUTANT_FILE_NAME = "emissions_by_pollutant.csv"
BY_GROUP_FILE_NAME = "emissions_by_vehicle_group.csv"
BY_CLASS_FILE_NAME = "emissions_by_vehicle_class.csv"
VEHICLE_KM_BY_TYPE_FILE_NAME = "emissions_vehicle_km_by_type.csv"
REPORT_FILE_NAME = "emissions_summary_report.json"
CORRECTED_PER_LINK_FILE_NAME = "emissions_per_link_cordon_corrected.csv"
CORRECTED_PER_VEHICLE_TYPE_FILE_NAME = "emissions_per_vehicle_type_cordon_corrected.csv"
CORDON_REPORT_FILE_NAME = "cordon_cold_starts_report.json"

#: Subtract the tool's cold starts of the vehicles that enter at the cordon (owner decision 2026-12-18).
KEY_CORDON_CORRECTION = "emissions_cordon_cold_start_correction"
DEFAULT_CORDON_CORRECTION = True
#: Activity type of the plan element "outside the study area" that precedes an entry at the cordon.
KEY_CORDON_ACTIVITY_TYPE = "emissions_cordon_activity_type"
#: Activity type that starts a freight agent's plan.
KEY_FREIGHT_START_ACTIVITY_TYPE = "emissions_freight_start_activity_type"
#: Person attribute ``trip_type`` values of the freight agents whose start lies on the cordon.
KEY_FREIGHT_CORDON_TRIP_TYPES = "emissions_freight_cordon_trip_types"
#: Bound on the negative values of the corrected per-link file (share of the per-link total per pollutant).
KEY_MAX_NEGATIVE_LINK_SHARE = "emissions_max_negative_link_share"

#: Own-package helpers whose source shapes this stage's output (hashed by validate()).
_HELPER_MODULES = (_cordon, _table_keys, _totals, _vehicle_km)
#: Import closure of the helpers (ADR-0136).
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.emissions.hbefa_tables", "braunschweig.emissions.vehicle_types")


def validate(context):
    """synpp validation token over the helper sources."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    context.stage(INPUTS_STAGE)
    context.stage(EVENTS_STAGE)
    context.config(KEY_CORDON_CORRECTION, DEFAULT_CORDON_CORRECTION)
    context.config(KEY_CORDON_ACTIVITY_TYPE, _cordon.DEFAULT_CORDON_ACTIVITY_TYPE)
    context.config(KEY_FREIGHT_START_ACTIVITY_TYPE, _cordon.DEFAULT_FREIGHT_START_ACTIVITY_TYPE)
    context.config(KEY_FREIGHT_CORDON_TRIP_TYPES, list(_cordon.DEFAULT_FREIGHT_CORDON_TRIP_TYPES))
    context.config(KEY_MAX_NEGATIVE_LINK_SHARE, _totals.DEFAULT_MAX_NEGATIVE_LINK_SHARE)


def read_cordon_settings(context) -> dict | None:
    """The validated correction settings, or ``None`` when the correction is off."""
    enabled = context.config(KEY_CORDON_CORRECTION)
    if not isinstance(enabled, bool):
        # bool("false") is True: a quoted value in an overlay would switch the correction on.
        raise ValueError(f"{KEY_CORDON_CORRECTION}={enabled!r} must be true or false (a boolean)")
    if not enabled:
        return None
    texts = {}
    for key in (KEY_CORDON_ACTIVITY_TYPE, KEY_FREIGHT_START_ACTIVITY_TYPE):
        value = context.config(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key}={value!r} must be a non-empty activity type")
        texts[key] = value
    trip_types = context.config(KEY_FREIGHT_CORDON_TRIP_TYPES)
    if not isinstance(trip_types, (list, tuple)) or not all(isinstance(t, str) and t for t in trip_types):
        raise ValueError(f"{KEY_FREIGHT_CORDON_TRIP_TYPES} must be a list of trip types, got {trip_types!r}")
    share = context.config(KEY_MAX_NEGATIVE_LINK_SHARE)
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
        raise ValueError(f"{KEY_MAX_NEGATIVE_LINK_SHARE}={share!r} must be a share in [0, 1]")
    return {"cordon_activity_type": texts[KEY_CORDON_ACTIVITY_TYPE],
            "freight_start_activity_type": texts[KEY_FREIGHT_START_ACTIVITY_TYPE],
            "freight_cordon_trip_types": sorted(trip_types), "max_negative_link_share": float(share)}


def _cordon_correction(context, inputs, events, settings, grams, before_day_end):
    """Price the cordon cold starts, write the corrected copies; return corrected inputs and the report."""
    started = time.monotonic()
    archive = inputs["archive"]
    view = os.path.join(context.path(INPUTS_STAGE), inputs["view_path"])
    events_dir = context.path(EVENTS_STAGE)
    _cordon.check_tables_unchanged(inputs["tables"])
    cordon_settings = _cordon.CordonSettings(
        settings["cordon_activity_type"], settings["freight_start_activity_type"],
        tuple(settings["freight_cordon_trip_types"]), tuple(inputs["settings"]["emitting_network_modes"]))
    departures, departure_counts = _cordon.find_cordon_first_departures(archive, cordon_settings)
    routes, route_counts = _cordon.read_routes(os.path.join(archive, "output_experienced_plans.xml.gz"), departures)
    vehicle_types = {vehicle.decode("utf-8"): type_id.decode("utf-8")
                     for vehicle, type_id in _vehicle_km.read_vehicle_types(view).items()}
    lengths = {link.decode("utf-8"): length for link, length in _vehicle_km.read_link_lengths(view).items()}
    entries = {entry["type_id"]: entry for entry in inputs["lookups"]["types"]}
    priced_types = sorted({vehicle_types[d.vehicle_id] for d in departures if d.vehicle_id in vehicle_types
                           and vehicle_types[d.vehicle_id] in entries and not entries[vehicle_types[d.vehicle_id]]["excluded"]})
    factors = _cordon.cold_start_factors({kind: inputs["tables"][kind]["path"] for kind in ("cold_detailed", "cold_average")},
                                         [entries[type_id] for type_id in priced_types],
                                         inputs["settings"]["lookup_behavior"])
    subtraction = _cordon.compute_subtraction(departures, routes, lengths, vehicle_types, entries, factors,
                                              events["sample_size"])
    corrected_grams = _cordon.correct_per_vehicle_type(grams, subtraction["per_vehicle_type"])
    corrected_before = _cordon.correct_day_total(before_day_end, subtraction["before_day_end"])
    stage_dir = context.path()
    link_report = _cordon.write_corrected_per_link(
        os.path.join(events_dir, events["files"]["per_link"]), os.path.join(stage_dir, CORRECTED_PER_LINK_FILE_NAME),
        subtraction["per_link"], settings["max_negative_link_share"])
    _cordon.write_per_vehicle_type(os.path.join(stage_dir, CORRECTED_PER_VEHICLE_TYPE_FILE_NAME), corrected_grams)

    # Conservation: what was taken from the rows of the written per-link file is what leaves the day total.
    for component, value in subtraction["before_day_end"].items():
        written = link_report[component]["subtracted"]
        if abs(written - value) > 1e-9 * max(1.0, abs(value)):
            raise RuntimeError(f"{_LOG_TAG} cordon subtraction of {component}: {written!r} taken from the rows of the "
                               f"per-link file but {value!r} before 24:00; the correction lost a part")
    subtracted_by_type = {}
    for (type_id, component), value in subtraction["per_vehicle_type"].items():
        subtracted_by_type.setdefault(component, {})[type_id] = value
    report = {
        "stage": __name__,
        "classification": "model output; correction of a known model artefact, compared to no reference value",
        "method": "ADR-0209 B9: per cordon first departure, the contrib's class-13 cold start (0-1km factor on the "
                  "departure link; 1-2km minus 0-1km on the link left when the left length first exceeds 1000 m), "
                  "scaled by 1 / sample size, subtracted from the tool's files",
        "assumption": "every vehicle that enters at the cordon is warm; later departures after the cordon activity "
                      "keep their cold start (counted only)",
        "settings": settings,
        "sample_size": events["sample_size"],
        "departures": departure_counts,
        "routes": route_counts,
        "pricing": {"counts": subtraction["counts"],
                    "lookup_levels_by_type": {type_id: factors[type_id]["levels"] for type_id in priced_types}},
        "units": {component: _totals.component_units(component)["unit_total"]
                  for component in sorted(set(subtraction["before_day_end"]) | {c for _, c in subtraction["per_vehicle_type"]})},
        "subtracted_total_kg": {component: sum(by_type.values()) / 1000.0
                                for component, by_type in sorted(subtracted_by_type.items())},
        "subtracted_before_24h_kg": {component: value / 1000.0
                                     for component, value in sorted(subtraction["before_day_end"].items())},
        "subtracted_by_group_kg": {group: {component: value / 1000.0 for component, value in sorted(values.items())}
                                   for group, values in sorted(subtraction["by_group"].items())},
        "subtracted_by_vehicle_type_kg": {component: {type_id: value / 1000.0 for type_id, value in sorted(by_type.items())}
                                          for component, by_type in sorted(subtracted_by_type.items())},
        "per_link_file": {"source": os.path.join(events_dir, events["files"]["per_link"]),
                          "corrected": CORRECTED_PER_LINK_FILE_NAME, "by_pollutant": link_report},
        "per_vehicle_type_file": {"source": os.path.join(events_dir, events["files"]["per_vehicle_type"]),
                                  "corrected": CORRECTED_PER_VEHICLE_TYPE_FILE_NAME},
        "note": "kg columns are tool value / 1000: kg for mass components, GJ for FC_MJ, thousand particles for PN "
                "(see units). The tool's own files are not changed.",
    }
    with open(os.path.join(stage_dir, CORDON_REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    counts = subtraction["counts"]
    logger.info("%s cordon correction: %d first departures priced (%s), %d with a second part, %d parts after "
                "24:00; %d routes missing; %.0f s", _LOG_TAG,
                counts["cordon_departures"] - counts["excluded_type_departures"], counts["departures_by_group"],
                counts["with_second_part"], counts["first_part_after_day_end"] + counts["second_part_after_day_end"],
                counts["missing_routes"], time.monotonic() - started)
    return corrected_grams, corrected_before, report


def _write_csv(path: str, header: list, rows: list) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def execute(context):
    started = time.monotonic()
    inputs = context.stage(INPUTS_STAGE)
    events = context.stage(EVENTS_STAGE)
    events_dir = context.path(EVENTS_STAGE)
    cordon_settings = read_cordon_settings(context)
    grams = _totals.read_per_vehicle_type(os.path.join(events_dir, events["files"]["per_vehicle_type"]))
    before_day_end = _totals.read_total(os.path.join(events_dir, events["files"]["total"]))
    driven = _vehicle_km.vehicle_km_by_type(os.path.join(context.path(INPUTS_STAGE), inputs["view_path"]))
    cordon_report = uncorrected = None
    if cordon_settings is not None:
        uncorrected = _totals.summarize(grams, before_day_end, driven, inputs["lookups"]["types"],
                                        events["sample_size"])["pollutants"]
        grams, before_day_end, cordon_report = _cordon_correction(
            context, inputs, events, cordon_settings, grams, before_day_end)
    summary = _totals.summarize(grams, before_day_end, driven, inputs["lookups"]["types"], events["sample_size"])

    groups = summary["groups"]
    if summary["fallback_vehicle_km_share"] > 0:
        logger.warning(
            "%s %.1f%% of the fleet vehicle-km are answered below the detailed HBEFA table (types: %s)",
            _LOG_TAG, 100.0 * summary["fallback_vehicle_km_share"], inputs["lookups"]["fallback_types"][:10])
    if groups["excluded"]["vehicle_km_sample"] > 0:
        logger.warning(
            "%s excluded vehicle types drive %.1f sample vehicle-km and emit nothing by assumption",
            _LOG_TAG, groups["excluded"]["vehicle_km_sample"])
    if summary["unknown_vehicle_link_entries"] or groups["unknown"]["vehicle_km_sample"] > 0:
        logger.warning(
            "%s %d link entries (%.1f sample vehicle-km) come from vehicles in no vehicles file",
            _LOG_TAG, summary["unknown_vehicle_link_entries"], summary["unknown_vehicle_km_sample"])
    if summary["types_driving_without_emissions"]:
        logger.warning(
            "%s %d emitting vehicle types drive but have no emission in the tool's output: %s",
            _LOG_TAG, len(summary["types_driving_without_emissions"]), summary["types_driving_without_emissions"][:10])

    stage_dir = context.path()
    by_pollutant_header = ["pollutant", "total_kg", "before_24h_kg", "after_24h_share", "gram_per_vehicle_km",
                           "unit_total", "unit_per_vehicle_km"]
    by_pollutant_rows = [[pollutant, entry["total_kg"], entry["before_24h_kg"], entry["after_24h_share"],
                          entry["gram_per_vehicle_km"], entry["unit_total"], entry["unit_per_vehicle_km"]]
                         for pollutant, entry in summary["pollutants"].items()]
    if uncorrected is not None:
        # The corrected values fill the columns every reader uses; the tool's own values stay beside them.
        by_pollutant_header += ["total_kg_uncorrected", "before_24h_kg_uncorrected"]
        for row in by_pollutant_rows:
            row += [uncorrected[row[0]]["total_kg"], uncorrected[row[0]]["before_24h_kg"]]
    _write_csv(os.path.join(stage_dir, BY_POLLUTANT_FILE_NAME), by_pollutant_header, by_pollutant_rows)
    _write_csv(
        os.path.join(stage_dir, BY_GROUP_FILE_NAME),
        ["vehicle_group", "pollutant", "total_kg", "unit_total", "vehicle_km_scaled"],
        [[group, pollutant, kilograms, _totals.component_units(pollutant)["unit_total"], entry["vehicle_km_scaled"]]
         for group, entry in groups.items() for pollutant, kilograms in sorted(entry["kilograms"].items())],
    )
    _write_csv(
        os.path.join(stage_dir, BY_CLASS_FILE_NAME),
        ["vehicle_class", "pollutant", "total_kg", "unit_total", "vehicle_km_scaled", "gram_per_vehicle_km",
         "unit_per_vehicle_km"],
        [[name, pollutant, kilograms, _totals.component_units(pollutant)["unit_total"], entry["vehicle_km_scaled"],
          entry["per_vehicle_km"][pollutant], _totals.component_units(pollutant)["unit_per_vehicle_km"]]
         for name, entry in summary["vehicle_classes"].items()
         for pollutant, kilograms in sorted(entry["kilograms"].items())],
    )
    _write_csv(
        os.path.join(stage_dir, VEHICLE_KM_BY_TYPE_FILE_NAME),
        ["vehicle_type", "vehicle_group", "hbefa_category", "vehicle_class", "vehicle_km_sample", "vehicle_km_scaled"],
        [[type_id, entry["vehicle_group"], entry["hbefa_category"], entry["vehicle_class"], entry["vehicle_km_sample"],
          entry["vehicle_km_scaled"]] for type_id, entry in summary["vehicle_km_by_type"].items()],
    )
    report = {
        "stage": __name__,
        "classification": "model output; compared to no reference value",
        "archive": inputs["archive"],
        "hbefa_tables": inputs["tables"],
        "settings": inputs["settings"],
        # Null for a run without speed changes and turn lanes; names the cap the tool really used.
        "run_speeds": inputs["run_speeds"],
        "grid_size_meters": events["grid_size_meters"],
        "excluded_types": sorted(e["type_id"] for e in inputs["lookups"]["types"] if e["excluded"]),
        "fallback_types": inputs["lookups"]["fallback_types"],
        "units": {
            "total_kg": "tool value / 1000, whole simulated time, already scaled by 1 / sample size by the tool; kg "
                        "for mass components, the unit per pollutant is in column unit_total",
            "before_24h_kg": "before 24:00 (emissions_total.csv of the tool, tool value / 1000); kg for mass "
                             "components, the unit per pollutant is in column unit_total",
            "vehicle_km_sample": "vehicle-km of the sample, full link length per 'entered link' event",
            "vehicle_km_scaled": "vehicle_km_sample / sample size",
            "gram_per_vehicle_km": "derived: total over the scaled vehicle-km of all emitting types; g per "
                                   "vehicle-km for mass components, the unit is in column unit_per_vehicle_km",
            "vehicle_classes": "emissions_by_vehicle_class.csv: per class (HBEFA category of the type; unclassified "
                               "= an emitting type whose category has no class) the total and the value per "
                               "vehicle-km over the class's own scaled vehicle-km (empty when the class does not "
                               "drive); the classes add up to the total",
        },
        "summary": summary,
    }
    files = {"by_pollutant": BY_POLLUTANT_FILE_NAME, "by_vehicle_group": BY_GROUP_FILE_NAME,
             "by_vehicle_class": BY_CLASS_FILE_NAME, "vehicle_km_by_type": VEHICLE_KM_BY_TYPE_FILE_NAME}
    if cordon_report is not None:
        report["cordon_cold_start_correction"] = {
            "report": CORDON_REPORT_FILE_NAME,
            "settings": cordon_settings,
            "uncorrected_pollutants": uncorrected,
            "subtracted_total_kg": cordon_report["subtracted_total_kg"],
            "subtracted_before_24h_kg": cordon_report["subtracted_before_24h_kg"],
            "note": "summary, emissions_by_pollutant.csv, emissions_by_vehicle_group.csv and "
                    "emissions_by_vehicle_class.csv hold the corrected values; uncorrected_pollutants are the "
                    "tool's own totals",
        }
        files.update({"per_link": CORRECTED_PER_LINK_FILE_NAME, "per_vehicle_type": CORRECTED_PER_VEHICLE_TYPE_FILE_NAME,
                      "cordon_report": CORDON_REPORT_FILE_NAME})
    with open(os.path.join(stage_dir, REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("%s %d pollutants summarised in %.0f s; report %s", _LOG_TAG, len(summary["pollutants"]),
                time.monotonic() - started, os.path.join(stage_dir, REPORT_FILE_NAME))
    return {
        "summary": summary,
        "files": files,
        "report_path": REPORT_FILE_NAME,
    }
