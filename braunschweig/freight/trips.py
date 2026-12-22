"""Read the ZGB-relevant freight plans into a tidy trips table + gpkg.

Consumes the extraction stage output (Task 4) -- a MATSim plans file where each
person is one long-haul freight trip (activities ``freight_start`` ->
``freight_end`` + a ``truck`` leg). Emits:

- a tidy DataFrame with one row per trip (the injection-hook input), and
- ``freight_trips.gpkg`` -- an inspectable GeoDataFrame of the origin points in
  EPSG:25832 (the v3 CRS), so the freight demand is traceable inside eqasim.
- ``freight_trips_report.json`` -- per category the persons read, skipped and removed.

Trips the extraction tool could not cut at the study-area boundary are removed
(``uncut_trips``, ADR-0281): their outer end lies up to hundreds of kilometres
outside the simulated network.

The plans are parsed with a streaming ``xml.etree`` pass rather than the
``matsim`` Python package (matsim-tools): in the pipeline run environment the
repo-local ``matsim`` package (eqasim's ``matsim.runtime`` etc.) occupies the
``matsim`` namespace when run from the repo root, which SHADOWS the pip
``matsim-tools`` -- so ``matsim.plan_reader`` is not importable there (verified).
The ET parse is equally simple, dependency-free, and robust to that collision.

Sampling-rate independent: this is the full ZGB-relevant set; the injection hook
samples it per run.
"""
import csv
import gzip
import json
import logging
import os
import xml.etree.ElementTree as ET

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import Point

from braunschweig import synpp_tokens
from braunschweig.data.cordon import network as cordon_network
from braunschweig.freight import extraction

# Helpers whose code this stage runs (ADR-0194): ``extraction`` is a declared stage whose constants this
# stage reads, so the DAG edge covers its output, not this code. The rest is what ``extraction`` imports
# and runs (the study area, the tool jar and the Java and Maven launchers), hashed by name.
_HELPER_MODULES = (extraction, cordon_network)
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.data.spatial.cordon",
    "braunschweig.freight.extraction_tool",
    "matsim.runtime.java",
    "matsim.runtime.maven",
    "matsim.runtime.process_watchdog",
)

logger = logging.getLogger(__name__)

OUTPUT_GPKG = "freight_trips.gpkg"
REPORT_NAME = "freight_trips_report.json"
# Study-area polygon the extraction stage writes into its cache directory and passes to the tool. The name is
# repeated here because extraction.py has no constant for it and an edit there recomputes the hour-long routing.
STUDY_AREA_NAME = "study_area.shp"
# The trip ends the extraction tool cuts at the study-area boundary, as column prefixes per category.
CUT_ENDS = {"internal": (), "incoming": ("origin",), "outgoing": ("destination",),
            "transit": ("origin", "destination")}
# Rounding tolerance for "the end IS a boundary-link midpoint", no model parameter: cut and uncut ends are separated
# by orders of magnitude (midpoint distances in run freight-uncut-trips-prod100-2026-12-22).
CUT_END_TOLERANCE_M = 1.0
# ASSUMPTION (guard, not calibrated): a few times the shares measured in the same run.
DEFAULT_UNCUT_TRIP_MAXIMUM_SHARE = 0.01
TRIP_COLUMNS = (
    "person_id", "origin_x", "origin_y",
    "destination_x", "destination_y", "departure_time", "trip_type",
)
# Default CRS, used only when the caller does not supply ``freight_crs`` via
# ``context.config`` (the synpp stage always does; kept as a fallback default
# for direct/legacy callers of ``execute``-adjacent helpers).
FREIGHT_CRS = "EPSG:25832"
# The extraction tool tags each person with its category under this attribute
# name (matsim application contrib ExtractRelevantFreightTrips: constant
# GEOGRAPHICAL_TRIP_TYPE); older variants used "trip_type". Both are accepted.
TRIP_TYPE_ATTRIBUTES = ("trip_type", "geographical_Trip_Type")


def _seconds_of_day(clock):
    """Parse a MATSim activity end_time into seconds.

    MATSim writes times as an 'HH:MM:SS' (24h+) clock string; accept a plain
    float seconds value too, in case a writer emits the raw double.
    """
    text = str(clock)
    if ":" in text:
        hours, minutes, seconds = (int(part) for part in text.split(":"))
        return hours * 3600 + minutes * 60 + seconds
    return int(float(text))


def parse_freight_trips(plans_path, default_trip_type=None, allow_empty=False, stats=None):
    """Stream the plans file into a tidy one-row-per-trip DataFrame.

    Each freight person is EXACTLY two activities (start/end) and one leg. The
    start activity carries the departure ``end_time``. The trip category comes
    from a person attribute when present (the matsim 2026 build writes
    ``geographical_Trip_Type``; the older 2025.0-PR3568 build wrote no category
    attribute); in either case the caller passes ``default_trip_type`` -- the
    category the file was extracted with. Without either, rows are labelled ``unknown`` and a
    warning is emitted (fallback-transparency rule). Raises on an empty file
    unless ``allow_empty`` (a single extraction category may legitimately be
    empty; the caller decides). ``stats``, when given, is a dict that receives
    the number of persons read and the counts of the three fallbacks below.

    Fallback transparency (CLAUDE.md "no silent fallbacks"):

    - a person with FEWER than 2 activities cannot yield an origin/destination
      pair and is skipped entirely; skipped persons are counted and logged as a
      WARNING if any occur (this should never happen for a well-formed
      extraction output, so a nonzero count signals a broken upstream tool run);
    - a person with MORE than 2 activities (unexpected -- the extraction tool is
      documented to emit exactly start/end) is still processed by picking the
      FIRST and LAST activity (selection logic unchanged), but is counted
      separately and logged as a WARNING so an unexpected multi-activity plan is
      visible rather than silently truncated;
    - a start activity with a missing/empty ``end_time`` falls back to departure
      time 0; such rows are counted and logged as a WARNING (mirroring the
      existing ``trip_type``-unknown pattern below).
    """
    records = []
    n_too_few_activities = 0
    n_too_many_activities = 0
    n_missing_end_time = 0
    opener = gzip.open if str(plans_path).endswith(".gz") else open
    with opener(plans_path, "rb") as f:
        for _event, element in ET.iterparse(f, events=("end",)):
            if element.tag != "person":
                continue
            activities = element.findall(".//activity")
            if len(activities) < 2:
                n_too_few_activities += 1
                element.clear()
                continue
            if len(activities) > 2:
                n_too_many_activities += 1
            start, end = activities[0], activities[-1]
            trip_type = None
            attributes = element.find("attributes")
            if attributes is not None:
                for attribute in attributes.findall("attribute"):
                    if attribute.get("name") in TRIP_TYPE_ATTRIBUTES:
                        trip_type = attribute.text
                        break
            end_time = start.get("end_time")
            if not end_time:
                n_missing_end_time += 1
            records.append({
                "person_id": element.get("id"),
                "origin_x": float(start.get("x")),
                "origin_y": float(start.get("y")),
                "destination_x": float(end.get("x")),
                "destination_y": float(end.get("y")),
                "departure_time": _seconds_of_day(end_time) if end_time else 0,
                "trip_type": trip_type or default_trip_type or "unknown",
            })
            element.clear()

    if stats is not None:
        stats["persons_read"] = len(records) + n_too_few_activities
        stats["persons_with_too_few_activities_skipped"] = n_too_few_activities
        stats["persons_reduced_to_first_and_last_activity"] = n_too_many_activities
        stats["trips_with_missing_end_time_set_to_0"] = n_missing_end_time

    if n_too_few_activities > 0:
        logger.warning(
            "[freight.trips] %d person(s) in %s have fewer than 2 activities "
            "(docstring expects exactly 2) and were skipped entirely",
            n_too_few_activities, plans_path,
        )
    if n_too_many_activities > 0:
        logger.warning(
            "[freight.trips] %d person(s) in %s have more than 2 activities "
            "(docstring expects exactly 2); the FIRST and LAST activity were "
            "used as origin/destination",
            n_too_many_activities, plans_path,
        )

    if not records and not allow_empty:
        raise RuntimeError("no freight trips parsed from %s" % plans_path)
    df = pd.DataFrame.from_records(records, columns=list(TRIP_COLUMNS))

    if n_missing_end_time > 0:
        logger.warning(
            "[freight.trips] %d/%d trips have a missing/empty start end_time "
            "and were assigned departure_time=0", n_missing_end_time, len(df))

    unknown = int((df["trip_type"] == "unknown").sum())
    if unknown > 0:
        logger.warning("[freight.trips] %d/%d trips have no trip_type attribute",
                       unknown, len(df))
    return df


def boundary_link_midpoints(network_path, study_area, crs):
    """Midpoints of the links with exactly one node inside ``study_area``, and the number of links read.

    This is the boundary set of MATSim's ``ExtractRelevantFreightTrips``, which places the end of a cut trip on
    the coordinate of the crossed link, i.e. its midpoint (``Link.getCoord``). That holds for the pinned MATSim
    build; newer sources use the inner node of the link instead, so this function has to change with such an
    update (until then the share limit of ``execute`` stops the run, ADR-0281). ``network_path`` is the network
    the tool routed on, ``study_area`` the polygon it was given; both in ``crs`` (metres).
    """
    links = cordon_network.read_matsim_links(network_path, crs=crs)
    # Two nodes per link, in link order: rows 2i (from) and 2i + 1 (to).
    nodes = shapely.get_coordinates(links.geometry.to_numpy())
    shapely.prepare(study_area)
    inside = shapely.contains_xy(study_area, nodes[:, 0], nodes[:, 1])
    is_boundary = inside[0::2] != inside[1::2]
    if not is_boundary.any():
        raise RuntimeError("[freight.trips] no link of %s crosses the study-area boundary; network and study area "
                           "do not match (check freight_crs and freight_network_path)" % network_path)
    logger.info("[freight.trips] %d of %d links of the freight network cross the study-area boundary",
                int(is_boundary.sum()), len(links))
    return shapely.points((nodes[0::2] + nodes[1::2])[is_boundary] / 2.0), len(links)


def midpoint_distance_m(df, end, midpoints):
    """Distance of one trip end (``origin`` or ``destination``) to the closest of ``midpoints``, in metres."""
    ends = shapely.points(df[end + "_x"], df[end + "_y"])
    return shapely.distance(ends, midpoints[shapely.STRtree(midpoints).nearest(ends)])


def uncut_trips(df, category, midpoints):
    """Boolean mask of the trips in ``df`` that the extraction tool did not cut at the study-area boundary.

    The tool cuts a route at its first link that crosses the boundary. MATSim's router leaves the start and the end
    link out of the route, so a trip whose inner end lies ON a crossing link has no such link in its route. The tool
    then silently keeps the first (incoming) or last (outgoing) route link, up to hundreds of kilometres away. Without
    a crossing link the whole route stays on the side of that far end, i.e. outside the study area.
    """
    uncut = pd.Series(False, index=df.index)
    for end in CUT_ENDS[category]:
        uncut |= midpoint_distance_m(df, end, midpoints) > CUT_END_TOLERANCE_M
    return uncut


def configure(context):
    context.stage("braunschweig.freight.extraction")
    # The network the extraction routed on; its boundary links tell cut from uncut trips.
    context.stage("braunschweig.data.freight.german_wide")
    # Read via context.config so a config override (e.g. a differently-projected
    # network) is honoured; mirrors braunschweig.freight.extraction.configure,
    # which declares the same option with the same default. FREIGHT_CRS is kept
    # as the module-level default value only (not read directly here) so the two
    # stages cannot silently diverge.
    context.config("freight_crs", FREIGHT_CRS)
    # Largest share of uncut trips per category (0..1) that is removed; above it the stage fails, because the
    # tool or this check no longer fits the inputs (another CRS, network or MATSim version).
    context.config("freight_uncut_trip_maximum_share", DEFAULT_UNCUT_TRIP_MAXIMUM_SHARE)


def validate(context):
    """Hash the helper modules this stage runs into the stage token (ADR-0194)."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")


def _log_extraction_count_cross_check(extraction_path, category, n_realized):
    """Best-effort info log comparing the realized trip count to the extraction
    stage's own per-category count (``freight_extraction_summary.csv``), when
    that summary is present in the extraction stage's cache directory. This is
    an observational cross-check, not a fallback -- the summary may be absent
    for an older cached extraction run, in which case the check is skipped
    silently (nothing to compare against).
    """
    # Share the file name constant with the producer so a rename cannot silently
    # break this cross-check on one side only.
    summary_path = os.path.join(extraction_path, extraction.SUMMARY_NAME)
    if not os.path.exists(summary_path):
        return
    with open(summary_path, encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter=";")
        expected = {row["trip_type"]: int(row["count"]) for row in reader}
    if category in expected:
        n_expected = expected[category]
        logger.info(
            "[freight.trips] category %s: %d trips parsed vs %d reported by "
            "the extraction stage%s",
            category, n_realized, n_expected,
            "" if n_realized == n_expected else " (MISMATCH)",
        )


def execute(context):
    # The extraction stage runs the tool once per category and returns
    # {category: plans_filename}. Each per-category run renumbers persons from
    # freight_0, so the ids collide across files -- rewrite them to
    # freight_<category>_<n> (unique AND self-documenting in every downstream
    # table, events file and analysis).
    outputs = context.stage("braunschweig.freight.extraction")
    extraction_path = context.path("braunschweig.freight.extraction")
    freight_crs = context.config("freight_crs")

    midpoints = None
    report = {"freight_network_links": None, "boundary_links": None, "categories": {}, "uncut_person_ids": []}
    frames = []
    for category, plans_name in outputs.items():
        df_category = parse_freight_trips(
            "%s/%s" % (extraction_path, plans_name),
            default_trip_type=category, allow_empty=True,
            stats=report["categories"].setdefault(category, {}))
        _log_extraction_count_cross_check(extraction_path, category, len(df_category))
        if len(df_category) == 0:
            logger.warning("[freight.trips] category %s is empty", category)
            report["categories"][category].update(uncut_trips_removed=0, trips_kept=0)
            continue
        df_category["person_id"] = [
            "freight_%s_%s" % (category, person_id.removeprefix("freight_"))
            for person_id in df_category["person_id"]
        ]

        uncut = pd.Series(False, index=df_category.index)
        if CUT_ENDS[category]:
            if midpoints is None:
                study_area = gpd.read_file("%s/%s" % (extraction_path, STUDY_AREA_NAME)).geometry.iloc[0]
                midpoints, report["freight_network_links"] = boundary_link_midpoints(
                    context.stage("braunschweig.data.freight.german_wide")["network_path"], study_area, freight_crs)
                report["boundary_links"] = len(midpoints)
            uncut = uncut_trips(df_category, category, midpoints)
            maximum_share = float(context.config("freight_uncut_trip_maximum_share"))
            logger.log(
                logging.WARNING if uncut.any() else logging.INFO,
                "[freight.trips] category %s: %d/%d trips (%.2f %%) were not cut at the study-area boundary and are "
                "removed; their route lies outside the study area", category, uncut.sum(), len(uncut),
                100.0 * uncut.mean())
            if uncut.mean() > maximum_share:
                raise RuntimeError(
                    "[freight.trips] category %s: %.2f %% of the trips were not cut at the study-area boundary, above "
                    "freight_uncut_trip_maximum_share = %.2f %%. Check that freight_crs, the freight network and the "
                    "MATSim version of the extraction tool still match (ADR-0281)."
                    % (category, 100.0 * uncut.mean(), 100.0 * maximum_share))
        report["uncut_person_ids"] += df_category.loc[uncut, "person_id"].tolist()
        report["categories"][category].update(
            uncut_trips_removed=int(uncut.sum()), trips_kept=int((~uncut).sum()))
        frames.append(df_category[~uncut])

    if not frames:
        raise RuntimeError("no freight trips parsed from any extraction category")
    df = pd.concat(frames, ignore_index=True)

    if df["person_id"].duplicated().any():
        raise RuntimeError("duplicate freight person ids after category merge")
    logger.info("[freight.trips] %d ZGB-relevant freight trips; by type: %s",
                len(df), df["trip_type"].value_counts().to_dict())

    with open("%s/%s" % (context.path(), REPORT_NAME), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    geometry = [Point(xy) for xy in zip(df["origin_x"], df["origin_y"])]
    gdf = gpd.GeoDataFrame(df.copy(), geometry=geometry, crs=freight_crs)
    gdf.to_file("%s/%s" % (context.path(), OUTPUT_GPKG), driver="GPKG")

    return df
