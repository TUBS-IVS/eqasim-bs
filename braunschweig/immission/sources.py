"""synpp stage: hourly NOx line sources of the model domain for GRAL (#760, ADR-0297 P2 and P3).

Level per link from the cordon-corrected per-link file of ``braunschweig.emissions.summary``, time shape from
the events of ``braunschweig.emissions.vehicle_link_events`` (``braunschweig.immission.hourly_link_emissions``),
geometry from ``output_links`` of the archive (``braunschweig.immission.line_sources``). Read-only on every
input; writes ``sources_report.json`` into its own stage directory.

Returns ``{"segments", "groups", "group_hour_factors", "pollutant"}``: the emission of a segment of group ``g``
in local hour ``h`` is ``emission_kg_per_hour_km * group_hour_factors[g - 1, h]``. Mode ``hourly`` (exact):
24 groups and the identity matrix; mode ``clusters``: the daily mean rate and one profile (mean 1) per cluster.

The values are MODEL output of one average working day; nothing is compared with an observation.
"""
from __future__ import annotations

import json
import logging
import os
import time

import numpy as np

from braunschweig import synpp_tokens
from braunschweig.emissions import cordon_cold_starts as _cordon
from braunschweig.emissions import summary as _summary
from braunschweig.emissions import totals as _totals
from braunschweig.immission import domain as _domain
from braunschweig.immission import hourly_link_emissions as _hourly
from braunschweig.immission import line_sources as _lines
from braunschweig.indicators import archive_tables as _archive_tables

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.sources]"

SUMMARY_STAGE = "braunschweig.emissions.summary"
EVENTS_STAGE = "braunschweig.emissions.events"
INPUTS_STAGE = "braunschweig.emissions.inputs"
VEHICLE_EVENTS_STAGE = "braunschweig.emissions.vehicle_link_events"
REPORT_FILE_NAME = "sources_report.json"

KEY_GROUP_MODE = "immission_source_group_mode"
KEY_CLUSTERS = "immission_profile_clusters"
KEY_SEED = "immission_random_seed"
KEY_LANE_WIDTH = "immission_lane_width_meters"
KEY_MINIMUM_COVERAGE = "immission_minimum_shape_coverage"
KEY_MAXIMUM_FALLBACK = "immission_maximum_shape_fallback_share"
KEY_MAXIMUM_CLIPPED = "immission_maximum_clipped_share"
KEY_MAXIMUM_UNPLACED = "immission_maximum_unplaced_share"
KEY_LENGTH_TOLERANCE = "immission_link_length_tolerance_share"

GROUP_MODES = ("hourly", "clusters")
DEFAULTS = {
    KEY_GROUP_MODE: "hourly",
    KEY_CLUSTERS: 8,
    KEY_SEED: 1234,
    KEY_LANE_WIDTH: 3.5,  # ASSUMPTION
    KEY_MINIMUM_COVERAGE: 0.1,  # ASSUMPTION
    KEY_MAXIMUM_FALLBACK: 0.02,  # ASSUMPTION
    KEY_MAXIMUM_CLIPPED: 0.001,  # ASSUMPTION
    KEY_MAXIMUM_UNPLACED: 0.001,  # ASSUMPTION; links without geometric extent (loops drawn as a point)
    KEY_LENGTH_TOLERANCE: 0.1,  # report only: geometric against attribute length
}

_HELPER_MODULES = (_hourly, _lines, _domain, _cordon, _summary, _totals, _archive_tables)
#: Import closure of the helpers (ADR-0136).
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.emissions.hbefa_tables", "braunschweig.emissions.table_keys",
                                 "braunschweig.emissions.vehicle_km", "braunschweig.emissions.vehicle_types")


def validate(context):
    """synpp validation token over the helper sources."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    for stage in (SUMMARY_STAGE, EVENTS_STAGE, INPUTS_STAGE, VEHICLE_EVENTS_STAGE):
        context.stage(stage)
    # The cordon settings of the summary stage decide which vehicles' first departures are dropped.
    context.config(_summary.KEY_CORDON_CORRECTION, _summary.DEFAULT_CORDON_CORRECTION)
    context.config(_summary.KEY_CORDON_ACTIVITY_TYPE, _cordon.DEFAULT_CORDON_ACTIVITY_TYPE)
    context.config(_summary.KEY_FREIGHT_START_ACTIVITY_TYPE, _cordon.DEFAULT_FREIGHT_START_ACTIVITY_TYPE)
    context.config(_summary.KEY_FREIGHT_CORDON_TRIP_TYPES, list(_cordon.DEFAULT_FREIGHT_CORDON_TRIP_TYPES))
    context.config(_summary.KEY_MAX_NEGATIVE_LINK_SHARE, _totals.DEFAULT_MAX_NEGATIVE_LINK_SHARE)
    _domain.configure(context)
    for key, default in DEFAULTS.items():
        context.config(key, default)


def read_settings(context) -> dict:
    """The validated ``immission_*`` settings of this stage."""
    values = {key: context.config(key) for key in DEFAULTS}
    if values[KEY_GROUP_MODE] not in GROUP_MODES:
        raise ValueError(f"{KEY_GROUP_MODE}={values[KEY_GROUP_MODE]!r} must be one of {GROUP_MODES}")
    for key, low, high in ((KEY_CLUSTERS, 1, _lines.MAXIMUM_SOURCE_GROUPS), (KEY_SEED, 0, 2 ** 32 - 1)):
        value = values[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{key}={value!r} must be an integer in [{low}, {high}]")
    for key, low, high in ((KEY_LANE_WIDTH, 0.5, 10.0), (KEY_MINIMUM_COVERAGE, 1e-6, 1.0),
                           (KEY_MAXIMUM_FALLBACK, 0.0, 1.0), (KEY_MAXIMUM_CLIPPED, 0.0, 1.0),
                           (KEY_MAXIMUM_UNPLACED, 0.0, 1.0), (KEY_LENGTH_TOLERANCE, 0.0, 1.0)):
        value = values[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError(f"{key}={value!r} must be a number in [{low}, {high}]")
    return values


def execute(context):
    started = time.monotonic()
    settings = read_settings(context)
    domain = _domain.read(context)
    cordon_settings = _summary.read_cordon_settings(context)
    summary = context.stage(SUMMARY_STAGE)
    if cordon_settings is None or "per_link" not in summary["files"]:
        raise ValueError(f"{_LOG_TAG} no cordon-corrected per-link file: {SUMMARY_STAGE} ran without "
                         f"{_summary.KEY_CORDON_CORRECTION}; the sources need it (ADR-0297 P2)")
    inputs = context.stage(INPUTS_STAGE)
    vehicle_events = context.stage(VEHICLE_EVENTS_STAGE)
    events_path = os.path.join(context.path(VEHICLE_EVENTS_STAGE), vehicle_events["events_path"])
    corrected_path = os.path.join(context.path(SUMMARY_STAGE), summary["files"]["per_link"])
    tool_path = os.path.join(context.path(EVENTS_STAGE), context.stage(EVENTS_STAGE)["files"]["per_link"])
    corrected = _hourly.read_per_link(corrected_path)

    links = _archive_tables.read_links(inputs["archive"])
    unlocated = corrected[~corrected.index.isin(links["link"]) & (corrected != 0)]
    if len(unlocated):
        raise ValueError(f"{_LOG_TAG} {len(unlocated)} links with NOx in {corrected_path} are not in output_links "
                         f"(e.g. {list(unlocated.index[:5])}); their emission cannot be placed")
    clipped = _lines.clip_links(links, domain, settings[KEY_LANE_WIDTH])
    if not clipped.link_ids:
        raise ValueError(f"{_LOG_TAG} no link of the network lies in the domain {domain.bounds}")
    with_value = _hourly.require_uncorrected_domain_links(
        _hourly.read_per_link(tool_path), corrected, clipped.link_ids)

    departures, _ = _cordon.find_cordon_first_departures(inputs["archive"], _cordon.CordonSettings(
        cordon_settings["cordon_activity_type"], cordon_settings["freight_start_activity_type"],
        tuple(cordon_settings["freight_cordon_trip_types"]), tuple(inputs["settings"]["emitting_network_modes"])))
    parsing = time.monotonic()
    events = _hourly.read_event_hours(events_path, clipped.link_ids, {d.vehicle_id for d in departures},
                                     inputs["speed_period_links"])
    parsing = time.monotonic() - parsing
    logger.info("%s read %d event lines in %.0f s; %d emission events on %d domain links; %d cold events of "
                "cordon first departures dropped", _LOG_TAG, events.counts["event_lines"], parsing,
                events.counts["emission_events_on_domain_links"], len(clipped.link_ids),
                events.counts["cordon_cold_events_dropped"])

    values = corrected.reindex(clipped.link_ids).fillna(0.0).to_numpy()
    sample_size = vehicle_events["archive_sample_size"]
    emissions = _hourly.hourly_emissions(values, events, sample_size, settings[KEY_MINIMUM_COVERAGE])
    shares = _hourly.shares_report(emissions, clipped.inside_fraction, settings[KEY_MAXIMUM_FALLBACK],
                                   settings[KEY_MAXIMUM_CLIPPED])
    # Links whose only events are from 24:00 on have no value in the per-link file, so no k: their emission is lost.
    after_only = (values == 0) & (events.late_grams.sum(axis=1) != 0)
    after_only_grams = float((events.late_grams.sum(axis=1) * clipped.inside_fraction)[after_only].sum()) / sample_size

    if settings[KEY_GROUP_MODE] == "hourly":
        segments, groups, factors = _lines.hourly_segments(clipped, emissions.grams)
        clustering = None
    else:
        segments, groups, factors, clustering = _lines.cluster_segments(
            clipped, emissions.grams, settings[KEY_CLUSTERS], settings[KEY_SEED])
        logger.info("%s %d profile clusters; %.2f%% of the emission in another hour than in the exact form",
                    _LOG_TAG, clustering["clusters"], 100.0 * clustering["misplaced_emission_share"])
    day_kilograms = _lines.require_conserved_mass(segments, factors, clipped, emissions.grams)

    length_off = np.abs(clipped.geometric_length - clipped.attribute_length) > (
        settings[KEY_LENGTH_TOLERANCE] * clipped.attribute_length)
    if length_off.any():
        logger.warning("%s %d of %d domain links differ by more than %.0f%% between geometric and attribute length; "
                       "the rate uses the geometric length", _LOG_TAG, int(length_off.sum()), len(length_off),
                       100.0 * settings[KEY_LENGTH_TOLERANCE])
    without_extent = corrected.reindex(clipped.counts["links_without_extent"]).fillna(0.0)
    unplaced = without_extent[without_extent != 0]
    # Absolute values: a negative link must not hide a positive one.
    unplaced_grams = float(unplaced.abs().sum())
    unplaced_share = unplaced_grams / (1000.0 * day_kilograms)
    if len(unplaced):
        logger.warning("%s %d of %d links without any geometric extent carry NOx (%.3g g before 24:00, %.4f%% of the "
                       "domain emission); no line source can hold it, they are left out", _LOG_TAG, len(unplaced),
                       len(without_extent), unplaced_grams, 100.0 * unplaced_share)
    if unplaced_share > settings[KEY_MAXIMUM_UNPLACED]:
        raise ValueError(f"{_LOG_TAG} links without any geometric extent (e.g. {list(unplaced.index[:5])}) hold "
                         f"{unplaced_share:.2%} of the domain emission and would be lost (bound "
                         f"{KEY_MAXIMUM_UNPLACED}={settings[KEY_MAXIMUM_UNPLACED]})")
    if after_only.any():
        logger.warning("%s %d domain links emit only from 24:00 on (%.3g g, scaled); they have no value up to "
                       "24:00 and are left out", _LOG_TAG, int(after_only.sum()), after_only_grams)
    after_only_share = after_only_grams / (1000.0 * day_kilograms)
    if after_only_share > settings[KEY_MAXIMUM_FALLBACK]:
        raise ValueError(f"{_LOG_TAG} links that emit only from 24:00 on hold {after_only_share:.2%} of the domain "
                         f"emission and would be lost (bound {KEY_MAXIMUM_FALLBACK}={settings[KEY_MAXIMUM_FALLBACK]})")

    report = {
        "stage": __name__,
        "classification": "model output of one average working day; compared to no reference value",
        "pollutant": _hourly.POLLUTANT,
        "domain": domain.as_dict(),
        "settings": settings,
        "inputs": {"archive": inputs["archive"], "events": events_path, "corrected_per_link": corrected_path,
                   "tool_per_link": tool_path, "sample_size": sample_size},
        "geometry": {**clipped.counts, "links_with_length_mismatch": int(length_off.sum()),
                     "length_mismatch_examples": [clipped.link_ids[i] for i in np.flatnonzero(length_off)[:10]],
                     "domain_links_with_a_per_link_value": with_value},
        "events": events.counts,
        "event_parsing_seconds": parsing,
        "events_over_corrected_before_24h": float(events.day_grams.sum() / sample_size / values.sum())
        if values.sum() else None,
        "emissions": shares,
        "links_only_after_24h": {"links": int(after_only.sum()), "grams_scaled": after_only_grams,
                                 "share_of_domain_emission": after_only_share},
        "links_without_extent_with_emission": {"links": list(unplaced.index), "grams_before_24h": unplaced_grams,
                                               "share_of_domain_emission": unplaced_share},
        "group_mode": settings[KEY_GROUP_MODE],
        "clusters": clustering,
        "segments": int(len(segments)),
        "segment_kilograms_per_day": day_kilograms,
        "units": {"emission_kg_per_hour_km": "kg NOx per hour and km of the group's factor 1",
                  "segment_kilograms_per_day": "kg NOx of the 24 hours inside the domain, after-24:00 part folded in"},
    }
    with open(os.path.join(context.path(), REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("%s %d segments in %d source groups, %.3f kg NOx per day (%.2f%% folded from after 24:00), %.0f s",
                _LOG_TAG, len(segments), len(groups), day_kilograms, 100.0 * shares["folded_after_24h_share"],
                time.monotonic() - started)
    return {"segments": segments, "groups": groups, "group_hour_factors": factors, "pollutant": _hourly.POLLUTANT}
