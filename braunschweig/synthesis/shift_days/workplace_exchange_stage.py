"""synpp stage: workplace exchange towards shift places (issue #709, ADR-0219 decision 10).

The alias ``synthesis.population.spatial.primary.locations`` points to this stage. It requests the stage the alias
pointed to before (:data:`WRAPPED_STAGE`) under its own name and returns the same tuple ``(df_work, df_education)``
with the work rows of each pair of :func:`braunschweig.synthesis.shift_days.exchange.exchange_pairs` exchanged:
``location_id``, ``geometry`` and the destination zone column (every column but ``person_id``) move together, the
row order and the index stay. Every consumer therefore sees the same workplaces. The education frame is passed
through untouched.

Inputs besides the wrapped stage: the homes and the work persons of the assignment (to rebuild the origin zone and
the far side exactly as ``synthesis.population.spatial.primary.locations.define_far_class_rank_ordering`` does),
``synthesis.population.trips`` (the work-time class of the person's own day through
``work_time_classes.stays_from_trip_table`` and ``classify_persons``; a worker without a classified stay at the own
workplace is ``other``, the rule of ADR-0219 decision 4, counted and bounded by ``exchange_max_unclassified_share``;
a worker with a trip there but no classified stay is counted by cause, censored stay or unreadable time),
the places of ADR-0219 decision 9 (:data:`PLACES_STAGE`), the desired commute distances (for the deviation
report only) and the committed place-weights table of the pilot fit the owner confirmed (decision 9).

The weights table belongs to one building release. Its header names the release id and the text sha256 (CRLF read
as LF, ``synpp_tokens.text_file_sha256``) of the release's ``building_changes.csv``, the way
``scripts/estimate_shift_place_weight.py`` hashes it: the release script writes that file with the platform's line
ending, so a raw-byte digest would refuse a release regenerated on another platform with identical content. The stage
reads ``release.json`` and ``building_changes.csv`` beside the configured building file and refuses the weights when
either differs or is missing (the delivered building file has no release). The configured GeoPackage itself is checked
against the raw-byte sha256 its own ``release.json`` lists under ``outputs``, so another release's GeoPackage copied
beside these release files is refused; the weights header does not pin the GeoPackage digest, because the file embeds
its write time and a release regenerated in place has another digest with identical columns. ``validate`` runs the
same check whenever the building file exists, so a mismatch or an incomplete release stops the DAG build, and
``execute`` runs it again.

Config keys (declared in :func:`configure`, read with one argument everywhere else):

- ``braunschweig.shift_days.exchange_enabled`` (default true): false returns the wrapped output unchanged and
  requests none of the other inputs.
- ``braunschweig.shift_days.place_weights_path``: the weights table, relative to ``data_path`` (an absolute path is
  kept); default the committed ``braunschweig/svb/shift_place_weights.csv``.
- ``braunschweig.shift_days.place_weight_override`` (default null): a mapping such as ``{late: 20}``; a weight of 0
  means shift places are never drawn for that class.
- ``braunschweig.shift_days.exchange_max_no_partner_share`` (default in configs/base_bs.yml): above this share of the persons of a
  class with a place that find no partner the stage raises (after writing its reports); from a third of it, it warns.
- ``braunschweig.shift_days.exchange_sensitivity_weights`` (default ``[1, 10]``): the late and evening weights of the
  sensitivity table (computed, never applied).
- ``braunschweig.shift_days.exchange_max_unclassified_share`` (default in configs/base_bs.yml): above this share of the workers with a
  place that carry no class from the trip table (no stay at the own workplace, so they count as ``other``) the stage
  raises before the exchange; from a third of it, it warns. ASSUMPTION: a parameter set here, not a measured share; a
  broken join of the trip table (every worker unclassified) must stop the stage, while days with business trips only
  are legitimately ``other``.
- ``braunschweig.shift_days.site_floors_enabled`` (default true): the floors of the documented shift sites
  (:mod:`braunschweig.synthesis.shift_days.site_floors`, issue #709 part 2). Each site of the site table gets a
  minimum number of persons per shift class from the national shift and night shares of its WZ division
  (ASSUMPTION: national division shares applied to a single site), each site of the table of site shift shares from
  its own documented shift-system counts (ASSUMPTION: counts of another year applied to the site's workers); the
  stage turns the floors into reserved slots per cell (``exchange.cell_supply``, ``site_floors.allocate_site_floors``)
  and the exchange draws and pairs those slots first. Nobody's day changes; flows and facility loads stay as
  assigned. A class whose shift-place weight is 0 gets no reservation (logged). false: the three tables below are not
  read and every output is byte-identical to the exchange without floors.
- ``braunschweig.shift_days.site_sectors_path`` (default ``braunschweig/svb/shift_site_sectors.csv``),
  ``braunschweig.shift_days.sector_shift_shares_path`` (default
  ``braunschweig/svb/mikrozensus_shift_work_by_division.csv``) and ``braunschweig.shift_days.site_shift_shares_path``
  (default ``braunschweig/svb/shift_site_shift_shares.csv``): the site table, the division shares and the site shift
  shares, relative to ``data_path`` like the weights table. A site of the site table or of the site shift shares that
  the pinned-sites table (``braunschweig.shift_days.sites_path``, the key and default of the places stage) does not
  know raises, and so does a site in both.
- ``braunschweig.shift_days.site_floors_warn_min_class_read_rate`` (0.5), ``..._warn_shortfall_rate`` (0.5),
  ``..._warn_unpaired_rate`` (null: derived from the no-partner limit) and ``..._max_iterations`` (1000), each
  prefixed ``site_floors``: the warning
  thresholds and the balancing limit of the floors, read only with the floors on (ASSUMPTION each: set, not
  measured; the meaning of each is at its constant below).
- Read from the assignment and the commute-day state with the same keys and defaults:
  ``primary_location_far_class_min_distance_m``, ``taz_work_location_choice``, ``commute_day_far_threshold_km``,
  ``cds_detour_factor``, ``random_seed``, ``building_potentials_path``.

Runtime guards, each raising (they hold by construction; they are no evidence of quality): workers per pair of origin
and destination zone, workers per ``location_id``, every row outside a pair, and for every exchanged person the
band and both far sides, recomputed with ``state.assigned_distance_class`` on the geometry before and after.

Outputs in ``context.path()``: ``workplace_exchange_stage_report.json``, ``exchange_diagnostics.csv``,
``exchange_by_site.csv`` and ``exchange_sensitivity.csv`` (columns described in :func:`execute`); with the floors on
also ``exchange_site_floors.csv`` (:func:`_site_floor_table`). With the floors on, the weight scenarios of
``exchange_sensitivity.csv`` carry the same reservations as the applied run, and a second exchange without
reservations is computed (never applied) for the column ``persons_without_floors``.
"""
import io
import json
import logging
import math
import os
import re

import geopandas as gpd
import numpy as np
import pandas as pd

import synthesis.population.spatial.primary.locations as base
from braunschweig import constants as _constants
from braunschweig import synpp_tokens
from braunschweig.calibration import commute_day_state_reference as _state_reference
from braunschweig.calibration import work_time_classes as _work_time_classes
from braunschweig.synthesis.commute_day import state as _state
from braunschweig.synthesis.shift_days import exchange as _exchange
from braunschweig.synthesis.shift_days import places as _places
from braunschweig.synthesis.shift_days import site_floors as _site_floors

logger = logging.getLogger(__name__)

_LOG_TAG = "[workplace exchange stage]"

WRAPPED_STAGE = "braunschweig.locations.synthesis.replacement_education_gravity"
PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"

KEY_ENABLED = "braunschweig.shift_days.exchange_enabled"
KEY_WEIGHTS_PATH = "braunschweig.shift_days.place_weights_path"
KEY_WEIGHT_OVERRIDE = "braunschweig.shift_days.place_weight_override"
KEY_MAX_NO_PARTNER_SHARE = "braunschweig.shift_days.exchange_max_no_partner_share"
KEY_SENSITIVITY_WEIGHTS = "braunschweig.shift_days.exchange_sensitivity_weights"
KEY_MAX_UNCLASSIFIED_SHARE = "braunschweig.shift_days.exchange_max_unclassified_share"
KEY_SITE_FLOORS_ENABLED = "braunschweig.shift_days.site_floors_enabled"
KEY_OPTIMIZE = "braunschweig.shift_days.optimize_reservations"
KEY_SITE_SECTORS_PATH = _site_floors.KEY_SITE_SECTORS_PATH
KEY_SECTOR_SHARES_PATH = _site_floors.KEY_SECTOR_SHARES_PATH
KEY_SITE_SHIFT_SHARES_PATH = _site_floors.KEY_SITE_SHIFT_SHARES_PATH
#: Same key and default as ``braunschweig.synthesis.shift_days.workplace_places_stage`` (tested): the pinned-sites
#: table, read here only to refuse a site of the site table that it does not know.
KEY_SITES_PATH = "braunschweig.shift_days.sites_path"
DEFAULT_SITES_PATH = os.path.join("braunschweig", "svb", "workplace_pinned_sites.csv")
DEFAULT_SITE_SECTORS_PATH = _site_floors.DEFAULT_SITE_SECTORS_PATH
DEFAULT_SECTOR_SHARES_PATH = _site_floors.DEFAULT_SECTOR_SHARES_PATH
DEFAULT_SITE_SHIFT_SHARES_PATH = _site_floors.DEFAULT_SITE_SHIFT_SHARES_PATH
#: Thresholds of the site floors, read only with the floors on (ASSUMPTION each: a parameter set, not measured).
#: ``site_floors.site_floors(warn_min_class_read_rate=...)``: warn when fewer workers of a floor site carry a class read
#: from the trip table.
KEY_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE = "braunschweig.shift_days.site_floors_warn_min_class_read_rate"
DEFAULT_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE = 0.5
#: ``site_floors.allocate_site_floors(warn_shortfall_rate=...)``: warn above this shortfall rate of a class.
KEY_SITE_FLOORS_WARN_SHORTFALL_RATE = "braunschweig.shift_days.site_floors_warn_shortfall_rate"
DEFAULT_SITE_FLOORS_WARN_SHORTFALL_RATE = 0.5
#: Warn when, for a class, at least this share of the reserved slots ends without a person of the class (the distance
#: rules rejected every pair, or the reservation was cut). ``None`` (the default): the level from which the stage
#: warns on persons without a partner, ``WARN_FRACTION_OF_LIMIT`` times the configured
#: ``exchange_max_no_partner_share``; an explicit value in [0, 1] overrides it.
KEY_SITE_FLOORS_WARN_UNPAIRED_RATE = "braunschweig.shift_days.site_floors_warn_unpaired_rate"
DEFAULT_SITE_FLOORS_WARN_UNPAIRED_RATE = None
#: ``site_floors.allocate_site_floors(max_iterations=...)``: passes of the balancing.
KEY_SITE_FLOORS_MAX_ITERATIONS = "braunschweig.shift_days.site_floors_max_iterations"
DEFAULT_SITE_FLOORS_MAX_ITERATIONS = _site_floors.DEFAULT_MAX_ITERATIONS
#: The floor tables digested by ``validate`` and named in the report (keys of :func:`_floor_paths`).
FLOOR_TABLE_NAMES = ("site_sectors_table", "sector_shares_table", "site_shift_shares_table")
#: ``binding`` in ``exchange_site_floors.csv`` of a class whose shift-place weight is 0: the stage reserves nothing
#: for it (the exchange never draws a slot of weight 0), in addition to the bindings of ``site_floors.BINDINGS``.
BINDING_CLASS_WEIGHT_ZERO = "class_weight_zero"
#: ASSUMPTION (see the module docstring): a parameter set here, not a measured share.
DEFAULT_MAX_UNCLASSIFIED_SHARE = 0.5
DEFAULT_WEIGHTS_PATH = os.path.join("braunschweig", "svb", "shift_place_weights.csv")
DEFAULT_MAX_NO_PARTNER_SHARE = 0.30
DEFAULT_SENSITIVITY_WEIGHTS = [1, 10]
#: Same key and default as ``braunschweig.synthesis.shift_days.workplace_places_stage``.
DEFAULT_BUILDING_POTENTIALS_PATH = "braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg"
#: Same keys and defaults as ``braunschweig.synthesis.commute_day.state_stage`` (tested).
KEY_FAR_THRESHOLD_KM = "commute_day_far_threshold_km"
DEFAULT_FAR_THRESHOLD_KM = 200.0
KEY_DETOUR = "cds_detour_factor"
DEFAULT_DETOUR_FACTOR = _constants.ROUTED_DETOUR_FACTOR
#: From a third of the limit the stage warns (ADR-0219 decision 10).
WARN_FRACTION_OF_LIMIT = 1.0 / 3.0

REPORT_NAME = "workplace_exchange_stage_report.json"
DIAGNOSTICS_NAME = "exchange_diagnostics.csv"
BY_SITE_NAME = "exchange_by_site.csv"
SENSITIVITY_NAME = "exchange_sensitivity.csv"
SITE_FLOORS_NAME = "exchange_site_floors.csv"
SITE_FLOOR_SITE_COLUMNS = ["share_source", "wz_division", "floor_share", "base_persons", "floor_persons", "slots",
                           "reserved", "drawn", "paired", "shortfall", "paired_shortfall", "binding", "floor_cut",
                           "balanced_fill"]
#: Whole-number columns of ``exchange_site_floors.csv``, written as nullable integers (empty in the town rows).
SITE_FLOOR_INTEGER_COLUMNS = ["persons_before", "persons_without_floors", "persons_after", "base_persons",
                              "floor_persons", "slots", "reserved", "drawn", "paired", "shortfall", "paired_shortfall"]
SITE_FLOOR_COLUMNS = (["grouping", "id", "shift_class", "persons_before", "persons_without_floors", "persons_after"]
                      + SITE_FLOOR_SITE_COLUMNS)
RELEASE_CHANGES_NAME = "building_changes.csv"
RELEASE_MANIFEST_NAME = "release.json"
_RELEASE_PATTERN = re.compile(r"buildings release ([^\s,;()]+)")
_CHANGES_PATTERN = re.compile(r"building_changes\.csv \(text sha256 ([0-9a-f]{64})\)")
_OWNERS_GATE = ("the owner's gate of the pilot fit of the place weights (issue #709, ADR-0219 decision 9: the owner confirms "
                "the three weights or writes others into the table) has not been passed for it")

#: Helper modules whose source shapes the result (hashed by ``validate``). ``base`` is the assignment whose far-class
#: rule this stage rebuilds and whose key declaration it calls.
_HELPER_MODULES = (_exchange, _places, _site_floors, _state, _state_reference, _work_time_classes, _constants, base)
#: Hashed by dotted name: imported by the helpers, run by this stage without being imported here (ADR-0136).
#: ``places`` imports ``place_fit`` and the release rules; ``base`` imports the candidates stage (and through it
#: the TAZ margins), which the wrapped stage hashes by name as well.
_DEFERRED_HELPER_MODULE_NAMES = (
    # work_time_classes (the seed's stay reader) repairs the placed clocks with the trip build's function (ADR-0220).
    "braunschweig.popsim.mid_day_placement", "data.hts.hts",
    "braunschweig.data.building_potentials_release",
    "braunschweig.synthesis.shift_days.place_fit",
    "synthesis.population.spatial.primary.candidates",
    "braunschweig.gravity.taz_margins",
)

# Stage modules the imports of the helpers reach although this stage never runs their code (ADR-0136): ``place_fit``
# imports the building stage lazily for its own ``read_candidate_buildings``, which only the pilot fit calls.
_TOKEN_CLOSURE_BOUNDARIES = {
    "braunschweig.data.building_potentials": (
        "reached only through place_fit.read_candidate_buildings (the pilot fit's reader), which this stage "
        "never calls; the places come from the output of braunschweig.synthesis.shift_days.workplace_places_stage"
    ),
}

ALL_CLASSES = _work_time_classes.SHIFT_CLASSES + (_exchange.OTHER,)


# --------------------------------------------------------------------------- weights table


def read_place_weights(path: str):
    """``(table, header)`` of the place-weights table: the rows below the ``#`` lines and, from the header, the
    ``release_id`` and the ``building_changes_sha256`` the weights were fitted on.

    Raises
    ------
    ValueError
        No ``shift_class`` / ``weight`` column, or a header that names no release or no digest.
    """
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    header = " ".join(line[1:].strip() for line in lines if line.startswith("#"))
    table = pd.read_csv(io.StringIO("\n".join(line for line in lines if not line.startswith("#"))))
    missing = {"shift_class", "weight"} - set(table.columns)
    if missing:
        raise ValueError("%s the place-weights table %s lacks the column(s) %s" % (_LOG_TAG, path, sorted(missing)))
    release, changes = _RELEASE_PATTERN.search(header), _CHANGES_PATTERN.search(header)
    if release is None or changes is None:
        raise ValueError("%s the header of %s names no building release or no text sha256 of building_changes.csv: the "
                         "weights cannot be tied to the building file they were fitted on" % (_LOG_TAG, path))
    return table, {"release_id": release.group(1), "building_changes_sha256": changes.group(1)}


def check_weights_belong_to_building_file(header: dict, building_file: str) -> dict:
    """The release of ``building_file`` (``release.json`` and ``building_changes.csv`` beside it) must be the one
    the weights were fitted on, and ``building_file`` must be the GeoPackage that release wrote. Returns
    ``{release_id, building_changes_sha256}`` of the run.

    Three checks, in this order: the release id of ``release.json`` against the weights header; the raw-byte sha256
    of ``building_file`` against the digest the local ``release.json`` lists for it under ``outputs`` (keyed by the
    file name), so a GeoPackage of another release copied beside these release files is refused while each build
    keeps its own embedded write time; and the text sha256 of ``building_changes.csv`` (line endings read as LF)
    against the weights header, which ties the fit to independently written releases with the same content.

    Raises
    ------
    ValueError
        A release file is missing (each missing one is named), another release id, a building file that is not the
        one its manifest lists (or a manifest that lists none), or another ``building_changes.csv``.
    """
    directory = os.path.dirname(building_file)
    changes = os.path.join(directory, RELEASE_CHANGES_NAME)
    manifest = os.path.join(directory, RELEASE_MANIFEST_NAME)
    missing = [name for name, path in ((RELEASE_MANIFEST_NAME, manifest), (RELEASE_CHANGES_NAME, changes))
               if not os.path.isfile(path)]
    if missing:
        raise ValueError(
            "%s the building file %s has no complete release beside it, so the place weights fitted on buildings "
            "release %s cannot be checked against it and are refused; point building_potentials_path at the release "
            "the weights were fitted on; missing: %s" % (_LOG_TAG, building_file, header["release_id"],
                                                         ", ".join(missing)))
    with open(manifest, encoding="utf-8") as handle:
        release = json.load(handle)
    release_id = release.get("release_id")
    if str(release_id) != header["release_id"]:
        raise ValueError("%s the building file belongs to release %s, the place weights were fitted on release %s: "
                         "weights fitted on one building file do not belong to another"
                         % (_LOG_TAG, release_id, header["release_id"]))
    building_name = os.path.basename(building_file)
    listed = ((release.get("outputs") or {}).get(building_name) or {}).get("sha256")
    if not listed:
        raise ValueError("%s %s of release %s lists no sha256 of %s under outputs: the building file cannot be tied to "
                         "the release" % (_LOG_TAG, manifest, release_id, building_name))
    building_digest = synpp_tokens.file_sha256(building_file)
    if building_digest != str(listed):
        raise ValueError("%s %s has sha256 %s, the release.json beside it lists %s for it: the building file is not "
                         "the one release %s wrote (another release's GeoPackage copied into its directory?)"
                         % (_LOG_TAG, building_name, building_digest, listed, release_id))
    digest = synpp_tokens.text_file_sha256(changes)
    if digest != header["building_changes_sha256"]:
        raise ValueError("%s %s of the building file has text sha256 %s, the place weights were fitted on %s: weights "
                         "fitted on one building file do not belong to another"
                         % (_LOG_TAG, RELEASE_CHANGES_NAME, digest, header["building_changes_sha256"]))
    return {"release_id": str(release_id), "building_changes_sha256": digest}


def class_weights(table: pd.DataFrame, override) -> dict:
    """One weight per class of ``places.WEIGHT_CLASSES``: the table's, then the override's (``None`` or a mapping).

    Raises
    ------
    ValueError
        A class without a finite weight in the table (names the owner's gate), a class listed twice, an override of
        an unknown class or with a negative or non-finite value.
    """
    if table["shift_class"].duplicated().any():
        raise ValueError("%s the place-weights table lists a class twice" % _LOG_TAG)
    by_class = dict(zip(table["shift_class"].astype(str), pd.to_numeric(table["weight"], errors="coerce")))
    missing = [name for name in _places.WEIGHT_CLASSES if not np.isfinite(by_class.get(name, np.nan))]
    if missing:
        raise ValueError("%s the place-weights table has no weight for the class(es) %s: %s; the exchange cannot run "
                         "(switch it off with %s false)" % (_LOG_TAG, missing, _OWNERS_GATE, KEY_ENABLED))
    weights = {name: float(by_class[name]) for name in _places.WEIGHT_CLASSES}
    for name, value in dict(override or {}).items():
        if name not in weights:
            raise ValueError("%s %s names the class %r; allowed: %s" % (_LOG_TAG, KEY_WEIGHT_OVERRIDE, name,
                                                                       list(_places.WEIGHT_CLASSES)))
        value = float(value)
        if not (value >= 0.0 and math.isfinite(value)):
            raise ValueError("%s %s sets class %s to %r; a weight must be finite and non-negative"
                             % (_LOG_TAG, KEY_WEIGHT_OVERRIDE, name, value))
        weights[name] = value
    return weights


# --------------------------------------------------------------------------- synpp


def _paths(context) -> dict:
    data_path = str(context.config("data_path"))
    return {"place_weights_table": os.path.join(data_path, context.config(KEY_WEIGHTS_PATH)),
            "building_file": os.path.join(data_path, context.config("building_potentials_path"))}


def _floor_paths(context) -> dict:
    """The tables of the site floors (an absolute path is kept by ``os.path.join``)."""
    data_path = str(context.config("data_path"))
    return {"site_sectors_table": os.path.join(data_path, context.config(KEY_SITE_SECTORS_PATH)),
            "sector_shares_table": os.path.join(data_path, context.config(KEY_SECTOR_SHARES_PATH)),
            "site_shift_shares_table": os.path.join(data_path, context.config(KEY_SITE_SHIFT_SHARES_PATH)),
            "pinned_sites_table": os.path.join(data_path, context.config(KEY_SITES_PATH))}


def _read_floor_tables(paths: dict) -> tuple:
    """``(site_sectors, sector_shares, site_shift_shares)`` after the checks: every table present, every site of the
    site table and of the site shift shares known to the pinned-sites table, no site in both (``site_floors``).

    Raises
    ------
    FileNotFoundError
        A table is missing (named).
    ValueError
        A site of the site table or of the site shift shares that the pinned-sites table does not list, a site in
        both, or a table the readers of :mod:`~braunschweig.synthesis.shift_days.site_floors` refuse.
    """
    for name, path in paths.items():
        if not os.path.isfile(path):
            raise FileNotFoundError("%s the %s of the site floors is missing: %s (switch the floors off with %s false)"
                                    % (_LOG_TAG, name.replace("_", " "), path, KEY_SITE_FLOORS_ENABLED))
    site_sectors = _site_floors.read_site_sectors(paths["site_sectors_table"])
    sector_shares = _site_floors.read_sector_shares(paths["sector_shares_table"])
    site_shift_shares = _site_floors.read_site_shift_shares(paths["site_shift_shares_table"])
    pinned = pd.read_csv(paths["pinned_sites_table"], dtype=str, keep_default_na=False)
    if "site_id" not in pinned.columns:
        raise ValueError("%s the pinned-sites table %s has no site_id column" % (_LOG_TAG, paths["pinned_sites_table"]))
    for table, name in ((site_sectors, "site_sectors_table"), (site_shift_shares, "site_shift_shares_table")):
        unknown = sorted(set(table["site_id"]) - set(pinned["site_id"]))
        if unknown:
            raise ValueError("%s site(s) %s of the %s %s are not in the pinned-sites table %s: a floor needs a "
                             "located site" % (_LOG_TAG, unknown, name.replace("_", " "), paths[name],
                                               paths["pinned_sites_table"]))
    both = sorted(set(site_sectors["site_id"]) & set(site_shift_shares["site_id"]))
    if both:
        raise ValueError("%s site(s) %s are in the site table %s and in the site shift shares %s; a site takes its "
                         "shares from one of them only" % (_LOG_TAG, both, paths["site_sectors_table"],
                                                           paths["site_shift_shares_table"]))
    return site_sectors, sector_shares, site_shift_shares


def configure(context):
    context.config("data_path")
    context.config("random_seed")
    context.config("building_potentials_path", DEFAULT_BUILDING_POTENTIALS_PATH)
    context.config("taz_work_location_choice", False)
    base.configure_assignment(context)  # primary_location_far_class_rank / _min_distance_m, with their defaults
    context.config(KEY_FAR_THRESHOLD_KM, DEFAULT_FAR_THRESHOLD_KM)
    context.config(KEY_DETOUR, DEFAULT_DETOUR_FACTOR)
    context.config(KEY_WEIGHTS_PATH, DEFAULT_WEIGHTS_PATH)
    context.config(KEY_WEIGHT_OVERRIDE, None)
    max_share = float(context.config(KEY_MAX_NO_PARTNER_SHARE, DEFAULT_MAX_NO_PARTNER_SHARE))
    if not 0.0 <= max_share <= 1.0:
        raise ValueError("%s %s must lie in [0, 1], got %r" % (_LOG_TAG, KEY_MAX_NO_PARTNER_SHARE, max_share))
    context.config(KEY_SENSITIVITY_WEIGHTS, list(DEFAULT_SENSITIVITY_WEIGHTS))
    max_unclassified = float(context.config(KEY_MAX_UNCLASSIFIED_SHARE, DEFAULT_MAX_UNCLASSIFIED_SHARE))
    if not 0.0 <= max_unclassified <= 1.0:
        raise ValueError("%s %s must lie in [0, 1], got %r" % (_LOG_TAG, KEY_MAX_UNCLASSIFIED_SHARE, max_unclassified))
    context.config(KEY_SITE_FLOORS_ENABLED, True)
    context.config(KEY_OPTIMIZE, False)
    context.config(KEY_SITE_SECTORS_PATH, DEFAULT_SITE_SECTORS_PATH)
    context.config(KEY_SECTOR_SHARES_PATH, DEFAULT_SECTOR_SHARES_PATH)
    context.config(KEY_SITE_SHIFT_SHARES_PATH, DEFAULT_SITE_SHIFT_SHARES_PATH)
    context.config(KEY_SITES_PATH, DEFAULT_SITES_PATH)
    context.config(KEY_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE, DEFAULT_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE)
    context.config(KEY_SITE_FLOORS_WARN_SHORTFALL_RATE, DEFAULT_SITE_FLOORS_WARN_SHORTFALL_RATE)
    context.config(KEY_SITE_FLOORS_WARN_UNPAIRED_RATE, DEFAULT_SITE_FLOORS_WARN_UNPAIRED_RATE)
    context.config(KEY_SITE_FLOORS_MAX_ITERATIONS, DEFAULT_SITE_FLOORS_MAX_ITERATIONS)
    if context.config(KEY_ENABLED, True):
        context.stage("synthesis.population.spatial.primary.candidates")
        context.stage("synthesis.population.spatial.commute_distance")
        context.stage("synthesis.population.spatial.home.locations")
        context.stage("synthesis.population.trips")
        context.stage(PLACES_STAGE)
    context.stage(WRAPPED_STAGE)
    # Not read here. synpp names a DAG node by the first name under which its breadth-first walk requests the
    # stage; the education pool is requested both as synthesis.locations.education (the alias the stage registry and
    # the feature records know) and as eqasim_common.locations.education. Requesting it at this depth, as the stage
    # behind the alias did before the exchange wrapped it, keeps its node name in the DAG snapshots.
    context.stage("synthesis.locations.education")


def validate(context):
    """Token: semantic digests of the helper modules; while ON also the text digests of the weights table and of the
    release's ``building_changes.csv`` (``None`` when it is missing).

    While ON and the building file exists, the weights are checked against its release here
    (:func:`check_weights_belong_to_building_file`; a missing ``release.json`` or ``building_changes.csv`` raises and
    is named), so weights fitted on another building file, or an incomplete release, stop the DAG build instead of
    failing after PopulationSim and the assignment. Without the building file (a DAG built without the data tree) the
    check is left to ``execute``, which refuses the weights with the reason.

    While ON with the site floors on, the site table, the division shares and the site shift shares enter the token
    as text digests (:data:`FLOOR_TABLE_NAMES`) and are checked here (:func:`_read_floor_tables`: a missing table, a
    site the pinned-sites table does not know or a site in both share tables stops the DAG build). With the floors
    off they are neither read nor digested: the ``files`` part of the token is then the one of the exchange without
    floors, and an edit of the floor tables does not invalidate a run without floors."""
    token = synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    if not bool(context.config(KEY_ENABLED)):
        token["files"] = None
        return token
    paths = _paths(context)
    if not os.path.isfile(paths["place_weights_table"]):
        raise RuntimeError("place-weights table not found: %s" % paths["place_weights_table"])
    changes = os.path.join(os.path.dirname(paths["building_file"]), RELEASE_CHANGES_NAME)
    if os.path.isfile(paths["building_file"]):
        _, header = read_place_weights(paths["place_weights_table"])
        check_weights_belong_to_building_file(header, paths["building_file"])
    token["files"] = {"place_weights_table": synpp_tokens.text_file_sha256(paths["place_weights_table"]),
                      "building_changes": synpp_tokens.text_file_sha256(changes) if os.path.isfile(changes) else None}
    if bool(context.config(KEY_SITE_FLOORS_ENABLED)):
        floor_paths = _floor_paths(context)
        _read_floor_tables(floor_paths)
        token["files"].update({name: synpp_tokens.text_file_sha256(floor_paths[name]) for name in FLOOR_TABLE_NAMES})
    return token


def _xy(geometry) -> tuple:
    points = gpd.GeoSeries(np.asarray(geometry, dtype=object))
    return points.x.to_numpy(dtype=float), points.y.to_numpy(dtype=float)


def _workers(df_work, persons, homes, places, trips, weights, *, origin_column, far_min_m):
    """The workers frame of ``exchange_pairs`` (one row per row of ``df_work``, same order) plus the report columns
    ``is_shift_place, place_type, town, site_id, district, home_known`` and the zone centre ``centre_x, centre_y``.

    The origin zone and the far side are rebuilt as ``define_far_class_rank_ordering`` builds them: the mean home of
    ALL persons with a work trip of the zone, in the order of the assignment's persons frame, and the straight line
    (``numpy.hypot``) from it to the workplace against ``far_min_m``.
    """
    work_persons = persons[persons["has_work_trip"].astype(bool)]
    work_persons = pd.merge(work_persons, homes[["household_id", "geometry"]].rename(columns={"geometry": "home"}),
                            how="left", on="household_id")
    home_known = work_persons["home"].notna().to_numpy()
    home_x = np.full(len(work_persons), np.nan)
    home_y = np.full(len(work_persons), np.nan)
    if home_known.any():
        home_x[home_known], home_y[home_known] = _xy(work_persons["home"][home_known])
    zones = work_persons[origin_column].to_numpy()
    xy = np.column_stack([home_x, home_y])
    centre = {zone: xy[index].mean(axis=0) for zone, index in
              pd.Series(zones).groupby(zones, sort=False).indices.items()}

    work_x, work_y = _xy(df_work["geometry"])
    frame = pd.DataFrame({"person_id": df_work["person_id"].to_numpy(),
                          "location_id": df_work["location_id"].to_numpy(), "work_x": work_x, "work_y": work_y})
    by_person = pd.DataFrame({"person_id": work_persons["person_id"].to_numpy(), "origin_zone": zones,
                              "home_x": home_x, "home_y": home_y, "home_known": home_known,
                              "district": work_persons["commune_id"].astype(str).str[:5].to_numpy()})
    frame = frame.merge(by_person, on="person_id", how="left", validate="one_to_one")
    if frame["origin_zone"].isna().any():
        raise ValueError("%s %d person(s) of the work assignment are not among its persons with a work trip (first: %s)"
                         % (_LOG_TAG, int(frame["origin_zone"].isna().sum()),
                            frame.loc[frame["origin_zone"].isna(), "person_id"].iloc[0]))
    frame["home_known"] = frame["home_known"].astype(bool)
    frame["centre_x"] = [centre[zone][0] for zone in frame["origin_zone"]]
    frame["centre_y"] = [centre[zone][1] for zone in frame["origin_zone"]]
    frame["far_side"] = np.hypot(frame["work_x"] - frame["centre_x"], frame["work_y"] - frame["centre_y"]) > far_min_m

    # One copy and sort of the trip table for the stays and for the causes of the unclassified workers below.
    prepared_trips = _work_time_classes.prepare_trip_table(trips)
    stays = _work_time_classes.stays_from_trip_table(trips, prepared=prepared_trips)
    classes = _work_time_classes.classify_persons(stays, ["person_id"])
    # An imputed trip time is no observation (ADR-0219, "Known limit (imputed times)"): count whom that changes.
    _work_time_classes.log_imputed_time_class_effect(trips, log_tag=_LOG_TAG)
    frame["work_time_class"] = frame["person_id"].map(dict(zip(classes["person_id"], classes["work_time_class"])))
    # A worker without a classified stay at the own workplace is `other` (ADR-0219 decision 4); counted and bounded
    # in execute(). A worker WITH a trip there but no classified stay is counted by cause (a censored stay: the trip
    # build dropped the closing leg or it is unreadable; or an unreadable time of the trip to the workplace), NaN for
    # every other worker.
    frame["class_from_trips"] = frame["work_time_class"].notna()
    frame["in_trip_table"] = frame["person_id"].isin(set(trips["person_id"]))
    frame["unclassified_cause"] = frame["person_id"].map(
        _work_time_classes.unclassified_stay_causes(trips, classes, prepared=prepared_trips))
    frame["work_time_class"] = frame["work_time_class"].fillna(_exchange.OTHER)

    place = places.drop_duplicates("location_id").set_index("location_id")
    unknown = sorted(set(frame["location_id"]) - set(place.index))
    if unknown:
        raise ValueError("%s workplace(s) %s have no row in %s" % (_LOG_TAG, unknown[:5], PLACES_STAGE))
    for column in ("has_place", "is_shift_place", "place_type", "town", "site_id"):
        frame[column] = place.loc[frame["location_id"], column].to_numpy()
    frame["has_place"] = frame["has_place"].astype(bool) & frame["home_known"]
    by_row = _places.place_weights(frame[["location_id", "is_shift_place"]], weights)
    for name in _work_time_classes.SHIFT_CLASSES:
        frame[_exchange.WEIGHT_COLUMN[name]] = by_row[_exchange.WEIGHT_COLUMN[name]].to_numpy()
    return frame


def _unclassified(workers: pd.DataFrame, max_share: float) -> dict:
    """Count the workers with a place that carry no class from the trip table, log the rate and apply the bound.

    Raises
    ------
    ValueError
        More than ``max_share`` of the workers with a place are unclassified (a broken join of the trip table, a
        lost own-workplace marker, a wrong person id type).
    """
    placed = workers["has_place_original"].to_numpy(bool)
    n = int(placed.sum())
    unclassified_mask = placed & ~workers["class_from_trips"].to_numpy(bool)
    unclassified = int(unclassified_mask.sum())
    in_trips = workers["in_trip_table"].to_numpy(bool)
    without_trips = int((placed & ~in_trips).sum())
    # The unclassified split into four parts that add up: no trip at all, trips but none to the own workplace (e.g.
    # business trips only), and with a trip there by cause (work_time_classes.unclassified_stay_causes): a censored
    # stay (closing leg dropped by the trip build or unreadable, ADR-0219 decision 2) or only unreadable times.
    cause = workers["unclassified_cause"]
    without_own = int((unclassified_mask & in_trips & cause.isna().to_numpy(bool)).sum())
    censored = int((unclassified_mask & cause.eq(_work_time_classes.CAUSE_CENSORED_STAY).to_numpy(bool)).sum())
    unreadable = int((unclassified_mask & cause.eq(_work_time_classes.CAUSE_UNREADABLE_TIME).to_numpy(bool)).sum())
    if without_trips + without_own + censored + unreadable != unclassified:
        raise AssertionError("%s the parts of the %d unclassified workers do not add up (%d + %d + %d + %d)"
                             % (_LOG_TAG, unclassified, without_trips, without_own, censored, unreadable))
    share = _share(unclassified, n) if n else 0.0
    counts = {"workers_with_place": n, "without_stay_at_own_workplace": unclassified, "share": share,
              "without_any_trip": without_trips, "without_trip_to_own_workplace": without_own,
              "with_censored_stay": censored, "with_unreadable_time": unreadable, "limit": max_share}
    logger.info("%s work-time class from the trip table: %d of %d workers with a place (%.1f%%) classified, %d (%.1f%%) "
                "without a classified stay at the own workplace and counted as other (%d without any trip, %d without a "
                "trip to the own workplace; with a trip there: %d with a censored stay, the closing leg dropped by "
                "the trip build or unreadable, %d with unreadable times only)", _LOG_TAG, n - unclassified, n, 100.0 * (1.0 - share),
                unclassified, 100.0 * share, without_trips, without_own, censored, unreadable)
    if share > max_share:
        raise ValueError("%s %d of %d workers with a place (%.1f%%) carry no work-time class from "
                         "synthesis.population.trips (%d have no trip at all), more than %s = %.2f: the join of the trip "
                         "table or its own-workplace marker is broken" % (_LOG_TAG, unclassified, n, 100.0 * share,
                                                                         without_trips, KEY_MAX_UNCLASSIFIED_SHARE,
                                                                         max_share))
    if unclassified and share >= WARN_FRACTION_OF_LIMIT * max_share:
        logger.warning("%s %.1f%% of the workers with a place carry no class from the trip table (limit %.0f%%)",
                       _LOG_TAG, 100.0 * share, 100.0 * max_share)
    return counts


def _with_weights(workers: pd.DataFrame, weights: dict) -> pd.DataFrame:
    out = workers.copy()
    by_row = _places.place_weights(out[["location_id", "is_shift_place"]], weights)
    for name in _work_time_classes.SHIFT_CLASSES:
        out[_exchange.WEIGHT_COLUMN[name]] = by_row[_exchange.WEIGHT_COLUMN[name]].to_numpy()
    return out


def _apply(df_work, permutation):
    """``df_work`` with every column but ``person_id`` taken from the row of the pair partner."""
    out = df_work.copy()
    for column in df_work.columns:
        if column != "person_id":
            # .values keeps an extension dtype (categorical zone ids, the geometry array with its CRS)
            out[column] = df_work[column].iloc[permutation].values
    return out


def _guards(before, after, workers, pairs, permutation, homes, persons, *, detour, far_threshold_km, far_min_m):
    """The runtime guards of ADR-0219 decision 10; each raises with the count of violations."""
    moving = [c for c in before.columns if c not in ("person_id", "location_id", "geometry")]
    origin = workers["origin_zone"].to_numpy()
    flows = lambda frame: pd.DataFrame({"origin": origin, **{c: frame[c].to_numpy() for c in moving}}) \
        .value_counts(dropna=False).sort_index()
    if not flows(before).equals(flows(after)):
        raise AssertionError("%s workers per pair of origin and destination zone changed" % _LOG_TAG)
    loads = lambda frame: frame["location_id"].value_counts(dropna=False).sort_index()
    if not loads(before).equals(loads(after)):
        raise AssertionError("%s workers per location_id changed" % _LOG_TAG)
    outside = permutation == np.arange(len(before))
    plain = [c for c in before.columns if c != "geometry"]
    if not (before[plain][outside].reset_index(drop=True).equals(after[plain][outside].reset_index(drop=True))
            and gpd.GeoSeries(before["geometry"][outside].values).geom_equals(
                gpd.GeoSeries(after["geometry"][outside].values)).all()):
        raise AssertionError("%s a row outside the pairs changed" % _LOG_TAG)
    members = set(pairs["person_id_a"]) | set(pairs["person_id_b"])
    if not members:
        return 0
    person_hh = persons[["person_id", "household_id"]]
    classes = []
    for frame in (before, after):
        subset = frame[frame["person_id"].isin(members)]
        assigned = _state.assigned_distance_class(subset, homes, person_hh, detour).set_index("person_id")
        x, y = _xy(subset["geometry"])
        centre = workers.set_index("person_id").loc[subset["person_id"], ["centre_x", "centre_y"]].to_numpy()
        side = pd.Series(np.hypot(x - centre[:, 0], y - centre[:, 1]) > far_min_m, index=subset["person_id"].to_numpy())
        classes.append(pd.DataFrame({
            "band": assigned["assigned_distance_class"].fillna("none"),
            "far_threshold_side": _state.is_far_commute(assigned["distance_km"], far_threshold_km),
            "far_side": side.reindex(assigned.index)}).sort_index())
    changed = (classes[0] != classes[1]).any(axis=1)
    if len(classes[0]) != len(members) or changed.any():
        raise AssertionError("%s %d exchanged person(s) changed their band or a far side (first: %s)"
                             % (_LOG_TAG, int(changed.sum()), changed[changed].index[:3].tolist()))
    return len(members)


def _share(numerator, denominator):
    return float(numerator) / denominator if denominator else float("nan")


def _rate(count: int, total: int) -> str:
    """``"x/N (p%)"`` for the fallback-transparency logs."""
    return "%d/%d (%.1f%%)" % (count, total, 100.0 * count / total) if total else "%d/0 (n/a)" % count


def _class_rows(workers, after_location, pairs, shift_after, free_draw, counts):
    rows = []
    open_ = pairs.attrs["no_partner"]
    for name in ALL_CLASSES:
        mask = workers["has_place"] & (workers["work_time_class"] == name)
        n = int(mask.sum())
        before = int((workers["is_shift_place"] & mask).sum())
        after = int((shift_after & mask).sum())
        values = {"persons_with_place": n, "at_shift_places_before": before, "at_shift_places_after": after,
                  "share_at_shift_places_before": _share(before, n), "share_at_shift_places_after": _share(after, n)}
        if name != _exchange.OTHER:
            n_open = int((open_["shift_class"] == name).sum())
            values.update({"expected_share_free_draw": free_draw[name],
                           "pairs": int((pairs["shift_class"] == name).sum()),
                           "drawn_stays": int((pairs.attrs["drawn_stays"]["shift_class"] == name).sum()),
                           "no_partner": n_open, "no_partner_share": _share(n_open, n),
                           **{"no_partner_" + reason: counts[name][reason] for reason in _exchange.REASONS}})
        rows.extend({"section": "class", "group": name, "metric": key, "value": value} for key, value in values.items())
    return rows


def _district_rows(workers, after_x, after_y, desired_m, detour):
    rows = []
    known = workers["home_known"].to_numpy()
    for label, x, y in (("before", workers["work_x"].to_numpy(), workers["work_y"].to_numpy()),
                        ("after", after_x, after_y)):
        straight_m = _exchange.commute_distance_km(workers["home_x"], workers["home_y"], x, y, 1.0) * 1000.0
        frame = pd.DataFrame({"district": workers["district"], "km": straight_m / 1000.0 * float(detour),
                              "deviation_km": np.abs(straight_m - desired_m) / 1000.0})[known]
        for district, group in frame.groupby("district", sort=True):
            for metric, value in (("persons", len(group)), ("assigned_distance_km_p10", group["km"].quantile(0.1)),
                                  ("assigned_distance_km_p50", group["km"].quantile(0.5)),
                                  ("assigned_distance_km_p90", group["km"].quantile(0.9)),
                                  ("abs_deviation_from_diary_km_p50", group["deviation_km"].quantile(0.5)),
                                  ("abs_deviation_from_diary_km_p90", group["deviation_km"].quantile(0.9))):
                rows.append({"section": "district_distance", "group": district, "metric": metric + "_" + label,
                             "value": float(value)})
    return rows


def _out_commuter_rows(workers, after_town):
    rows = []
    external_before = workers["town"].astype(str).str.startswith(_places.EXTERNAL_PREFIX).to_numpy()
    external_after = pd.Series(after_town).astype(str).str.startswith(_places.EXTERNAL_PREFIX).to_numpy()
    for name in ALL_CLASSES:
        mask = (workers["work_time_class"] == name).to_numpy()
        rows.append({"section": "out_commuters", "group": name, "metric": "persons_before",
                     "value": int((external_before & mask).sum())})
        rows.append({"section": "out_commuters", "group": name, "metric": "persons_after",
                     "value": int((external_after & mask).sum())})
    return rows


def _by_site(workers, after_place, pairs):
    """``exchange_by_site.csv``: persons per class at each site and at each town and place type, before and after;
    and per shift class the persons who end at an ordinary place, by reason."""
    rows = []
    placed = workers["has_place_original"].to_numpy()
    before = workers[["site_id", "town", "place_type", "work_time_class"]][placed]
    after = after_place[placed].assign(work_time_class=workers["work_time_class"][placed].to_numpy())
    for grouping, keys, frame_filter in (("site", ["site_id"], lambda f: f["site_id"] != _places.NO_SITE),
                                         ("town_place_type", ["town", "place_type"], lambda f: f["town"].notna())):
        count_before = before[frame_filter(before)].groupby(keys + ["work_time_class"]).size()
        count_after = after[frame_filter(after)].groupby(keys + ["work_time_class"]).size()
        table = pd.concat([count_before.rename("persons_before"), count_after.rename("persons_after")], axis=1)
        for key, row in table.fillna(0).astype(int).iterrows():
            values = dict(zip(keys + ["work_time_class"], key))
            rows.append({"grouping": grouping, "site_id": values.get("site_id", ""), "town": values.get("town", ""),
                         "place_type": values.get("place_type", ""), "reason": "",
                         "work_time_class": values["work_time_class"], "persons_before": int(row["persons_before"]),
                         "persons_after": int(row["persons_after"])})
    ordinary_after = ~after_place["is_shift_place"].astype(bool).to_numpy()
    person_row = pd.Series(np.arange(len(workers)), index=workers["person_id"].to_numpy())
    ended_drawn = pd.concat([pairs[["person_id_a", "shift_class"]].rename(columns={"person_id_a": "person_id"}),
                             pairs.attrs["drawn_stays"]])
    open_ = pairs.attrs["no_partner"]
    for name in _work_time_classes.SHIFT_CLASSES:
        for reason, ids in (("drawn_ordinary", ended_drawn.loc[ended_drawn["shift_class"] == name, "person_id"]),
                            ("no_partner", open_.loc[open_["shift_class"] == name, "person_id"])):
            n = int(ordinary_after[person_row.loc[ids.to_numpy()].to_numpy()].sum()) if len(ids) else 0
            rows.append({"grouping": "ends_at_ordinary_place", "site_id": "", "town": "", "place_type": "",
                         "reason": reason, "work_time_class": name, "persons_before": None, "persons_after": n})
    return pd.DataFrame(rows, columns=["grouping", "site_id", "town", "place_type", "reason", "work_time_class",
                                       "persons_before", "persons_after"])


def _sensitivity(workers, weights, values, pairs_in_use, kw, random_seed, site_reservations=None,
                 optimize_reservations=False):
    """``exchange_sensitivity.csv``: shares at shift places and persons without a partner per class without any
    exchange, with the weights in use and with each value as the weight of late and evening (never applied). The
    weight scenarios carry ``site_reservations`` (the reservations of the applied run, or ``None``)."""
    rows = []
    scenarios = [("no_exchange", None, None), ("weights_in_use", weights, pairs_in_use)]
    for value in values:
        scenarios.append(("late_evening_weight_%g" % float(value), dict(weights, late=float(value),
                                                                        evening=float(value)), None))
    shift = workers.set_index("location_id")["is_shift_place"]
    shift = shift[~shift.index.duplicated()]
    for scenario, scenario_weights, pairs in scenarios:
        if scenario_weights is not None and pairs is None:
            pairs = _exchange.exchange_pairs(_with_weights(workers, scenario_weights), random_seed=random_seed,
                                             site_reservations=site_reservations,
                                             optimize_reservations=optimize_reservations, **kw)
        location = workers.set_index("person_id")["location_id"] if pairs is None \
            else _exchange.final_locations(workers, pairs)
        at_shift = location.map(shift).astype(bool).to_numpy()
        for name in ALL_CLASSES:
            mask = (workers["has_place"] & (workers["work_time_class"] == name)).to_numpy()
            n_open = 0 if pairs is None else int((pairs.attrs["no_partner"]["shift_class"] == name).sum())
            rows.append({"scenario": scenario,
                         "weight_late": None if scenario_weights is None else scenario_weights["late"],
                         "weight_evening": None if scenario_weights is None else scenario_weights["evening"],
                         "work_time_class": name, "persons_with_place": int(mask.sum()),
                         "share_at_shift_places": _share((at_shift & mask).sum(), mask.sum()),
                         "pairs": 0 if pairs is None else int((pairs["shift_class"] == name).sum()),
                         "no_partner": n_open})
    return pd.DataFrame(rows)


def _site_reservations(workers, site_sectors, sector_shares, site_shift_shares, weights, kw, thresholds):
    """Floors, reservations and the classes without a reservation for a shift-place weight of 0.

    Returns ``(floors, reservations, zero_classes)``: :func:`site_floors.site_floors` on the workers (shares by
    division or by the site's own counts), the result of :func:`site_floors.allocate_site_floors` on
    :func:`exchange.cell_supply`. A class whose shift-place weight is 0 enters the allocation with a floor of 0 (the
    exchange never draws a slot of weight 0), so it reserves nothing and leaves the slots to the other classes; its
    floor stays in ``floors`` and is reported as open. ``thresholds``: :func:`_floor_thresholds`.
    """
    floors = _site_floors.site_floors(workers, site_sectors, sector_shares, site_shift_shares,
                                      warn_min_class_read_rate=thresholds["warn_min_class_read_rate"])
    zero_classes = [name for name in _work_time_classes.SHIFT_CLASSES if weights[name] == 0.0]
    for name in zero_classes:
        rows = floors["shift_class"] == name
        logger.warning("%s %s: the shift-place weight is 0, so no slot is reserved for this class; its floor of %d "
                       "persons at %d site(s) stays open", _LOG_TAG, name, int(floors.loc[rows, "floor_persons"].sum()),
                       int(rows.sum()))
    allocation_floors = floors[["site_id", "shift_class", "floor_persons"]].copy()
    allocation_floors.loc[allocation_floors["shift_class"].isin(zero_classes), "floor_persons"] = 0
    holders, own_slots, other_slots = _exchange.cell_supply(workers, **kw)
    reservations = _site_floors.allocate_site_floors(holders, own_slots, other_slots, allocation_floors,
                                                     max_iterations=thresholds["max_iterations"],
                                                     warn_shortfall_rate=thresholds["warn_shortfall_rate"])
    return floors, reservations, zero_classes


def _site_floor_table(workers, after_place, without_place, floors, reservations, reserved, zero_classes):
    """``exchange_site_floors.csv``.

    ``grouping`` ``site``: one row per site with workers and class (``id`` = ``site_id``); ``town``: one row per
    destination town and class (``id`` = town). ``persons_before``, ``persons_without_floors`` and
    ``persons_after``: persons of the class with a place at the site or town before the exchange, after the exchange
    without reservations (computed, never applied) and after the applied exchange. Site rows also carry the floor
    (``share_source`` ``division`` or ``site``, ``wz_division`` (empty for ``site``), ``floor_share, base_persons,
    floor_persons``; ``site_floors.site_floors``), the allocation
    (``slots, reserved, shortfall, binding, floor_cut, balanced_fill``; ``site_floors.allocate_site_floors``) and
    the exchange (``drawn``: slots reserved in the cells; ``paired``: of those, slots a person of the class ends on;
    ``paired_shortfall`` = ``floor_persons - paired``, the floor the run actually misses). A class with a shift-place
    weight of 0 shows ``reserved`` 0, ``shortfall`` = its floor and ``binding`` :data:`BINDING_CLASS_WEIGHT_ZERO`
    (its ``floor_cut`` compares its own floor with the slots). The whole-number columns are nullable integers
    (:data:`SITE_FLOOR_INTEGER_COLUMNS`), ``floor_cut`` a nullable boolean: the town rows leave them empty.
    """
    placed = workers["has_place_original"].to_numpy(bool)
    work_class = workers["work_time_class"].to_numpy()[placed]
    frames = {"persons_before": workers[["site_id", "town"]][placed].reset_index(drop=True),
              "persons_without_floors": without_place[["site_id", "town"]][placed].reset_index(drop=True),
              "persons_after": after_place[["site_id", "town"]][placed].reset_index(drop=True)}
    counts = {key: {column: pd.DataFrame({"id": frame[column].to_numpy(), "shift_class": work_class})
                    .value_counts() for column in ("site_id", "town")} for key, frame in frames.items()}
    sites = reservations.attrs["sites"].set_index(["site_id", "shift_class"])
    exchanged = reserved.groupby(["site_id", "shift_class"])[["drawn", "paired"]].sum()
    rows = []
    for floor in floors.itertuples(index=False):
        key = (floor.site_id, floor.shift_class)
        allocation = sites.loc[key]
        drawn, paired = (int(exchanged.loc[key, column]) if key in exchanged.index else 0
                         for column in ("drawn", "paired"))
        reserved_persons, binding = int(allocation["reserved"]), allocation["binding"]
        floor_cut = bool(allocation["floor_cut"])
        if floor.shift_class in zero_classes:
            # the allocation saw a floor of 0; the definition of site_floors on the class's own floor
            reserved_persons, binding = 0, BINDING_CLASS_WEIGHT_ZERO
            floor_cut = int(floor.floor_persons) > int(allocation["slots"])
        rows.append({"grouping": "site", "id": floor.site_id, "shift_class": floor.shift_class,
                     **{name: int(counts[name]["site_id"].get(key, 0)) for name in frames},
                     "share_source": floor.share_source, "wz_division": floor.wz_division,
                     "floor_share": float(floor.floor_share),
                     "base_persons": int(floor.base_persons), "floor_persons": int(floor.floor_persons),
                     "slots": int(allocation["slots"]), "reserved": reserved_persons, "drawn": drawn,
                     "paired": paired, "shortfall": int(floor.floor_persons) - reserved_persons,
                     "paired_shortfall": int(floor.floor_persons) - paired, "binding": binding,
                     "floor_cut": floor_cut, "balanced_fill": float(allocation["balanced_fill"])})
    towns = workers["town"][placed]
    for town in sorted(set(towns[towns.notna()].astype(str))):
        for name in _work_time_classes.SHIFT_CLASSES:
            rows.append({"grouping": "town", "id": town, "shift_class": name,
                         **{key: int(counts[key]["town"].get((town, name), 0)) for key in frames}})
    table = pd.DataFrame(rows, columns=SITE_FLOOR_COLUMNS)
    return table.astype({**{column: "Int64" for column in SITE_FLOOR_INTEGER_COLUMNS}, "floor_cut": "boolean"})


def _floor_thresholds(context, max_no_partner_share: float) -> dict:
    """The thresholds of the site floors from the config (read only with the floors on); raises outside their range.

    ``warn_unpaired_rate`` unset (``None``): ``WARN_FRACTION_OF_LIMIT * max_no_partner_share``, the level from which
    the stage warns on persons without a partner."""
    unpaired = context.config(KEY_SITE_FLOORS_WARN_UNPAIRED_RATE)
    thresholds = {"warn_min_class_read_rate": float(context.config(KEY_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE)),
                  "warn_shortfall_rate": float(context.config(KEY_SITE_FLOORS_WARN_SHORTFALL_RATE)),
                  "warn_unpaired_rate": (WARN_FRACTION_OF_LIMIT * float(max_no_partner_share) if unpaired is None
                                         else float(unpaired)),
                  "max_iterations": int(context.config(KEY_SITE_FLOORS_MAX_ITERATIONS))}
    for name in ("warn_min_class_read_rate", "warn_shortfall_rate", "warn_unpaired_rate"):
        if not 0.0 <= thresholds[name] <= 1.0:
            raise ValueError("%s braunschweig.shift_days.site_floors_%s must lie in [0, 1], got %r"
                             % (_LOG_TAG, name, thresholds[name]))
    if thresholds["max_iterations"] < 1:
        raise ValueError("%s %s must be at least 1, got %r" % (_LOG_TAG, KEY_SITE_FLOORS_MAX_ITERATIONS,
                                                              thresholds["max_iterations"]))
    return thresholds


def _log_site_floors(table: pd.DataFrame, warn_unpaired_rate: float) -> None:
    """One INFO line per class over the floor sites: floor persons, reserved, drawn and paired as rates of the floor,
    and the persons of the class at the floor sites before, without floors and after. A WARNING per class when more
    ``warn_unpaired_rate`` or more of its reserved slots end without a person of the class (``reserved - paired``;
    ``>=`` like the stage's other warnings, and only when there is such a slot)."""
    site = table[table["grouping"] == "site"]
    for name in _work_time_classes.SHIFT_CLASSES:
        rows = site[site["shift_class"] == name]
        floor = int(rows["floor_persons"].sum())
        rate = lambda value: _rate(int(value), floor)
        logger.info("%s %s: floor persons %d at %d site(s); reserved %s, drawn %s, with a person of the class %s of the "
                    "floor; persons of the class at the floor sites %d before, %d without floors, %d after", _LOG_TAG,
                    name, floor, len(rows), rate(rows["reserved"].sum()), rate(rows["drawn"].sum()),
                    rate(rows["paired"].sum()), int(rows["persons_before"].sum()),
                    int(rows["persons_without_floors"].sum()), int(rows["persons_after"].sum()))
        n_reserved = int(rows["reserved"].sum())
        unpaired = n_reserved - int(rows["paired"].sum())
        if unpaired and unpaired / n_reserved >= warn_unpaired_rate:
            logger.warning("%s %s: reserved slots without a person of the class %s, at or above %s = %.3f (see %s, "
                           "column paired_shortfall)", _LOG_TAG, name, _rate(unpaired, n_reserved),
                           KEY_SITE_FLOORS_WARN_UNPAIRED_RATE, warn_unpaired_rate, SITE_FLOORS_NAME)


def execute(context):
    """Exchange the workplaces and write the reports.

    ``exchange_diagnostics.csv`` (long format ``section, group, metric, value``): section ``class`` per class
    (persons with a place, at shift places and their share before and after, the share a free draw by the weights
    would give, pairs, persons staying on a drawn slot, persons without a partner by reason and their share);
    ``district_distance`` per home district (Kreis) the quantiles of the assigned distance (km, routed) and of the
    absolute deviation of the straight line from the diary's own commute distance before and after;
    ``out_commuters`` per class the persons at an external workplace before and after (equal by construction).
    ``exchange_by_site.csv``: see :func:`_by_site`. ``exchange_sensitivity.csv``: see :func:`_sensitivity`.
    """
    df_work, df_education = context.stage(WRAPPED_STAGE)
    if not bool(context.config(KEY_ENABLED)):
        logger.info("%s %s is false: the work assignment of %s is passed through unchanged (%d workers)",
                    _LOG_TAG, KEY_ENABLED, WRAPPED_STAGE, len(df_work))
        with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8") as handle:
            json.dump({"exchange_enabled": False, "workers": int(len(df_work))}, handle, indent=2, sort_keys=True)
        return df_work, df_education

    paths = _paths(context)
    table, header = read_place_weights(paths["place_weights_table"])
    provenance = check_weights_belong_to_building_file(header, paths["building_file"])
    override = context.config(KEY_WEIGHT_OVERRIDE)
    weights = class_weights(table, override)
    random_seed = int(context.config("random_seed"))
    detour = float(context.config(KEY_DETOUR))
    far_threshold_km = float(context.config(KEY_FAR_THRESHOLD_KM))
    far_min_m = float(context.config(base.FAR_CLASS_MIN_DISTANCE_KEY))
    max_share = float(context.config(KEY_MAX_NO_PARTNER_SHARE))
    sensitivity_values = list(context.config(KEY_SENSITIVITY_WEIGHTS) or [])
    origin_column = "home_taz_id" if bool(context.config("taz_work_location_choice")) else "commune_id"
    kw = dict(band_edges_km=_state_reference.COMMUTE_CLASS_EDGES_KM, far_threshold_km=far_threshold_km,
              detour_factor=detour)
    logger.info("%s weights %s (override %s), release %s, seed %d (+%d), detour %.3f, far threshold %.1f km, far "
                "class from %.0f m, limit of persons without a partner %.2f", _LOG_TAG, weights, override,
                provenance["release_id"], random_seed, _exchange.SEED_OFFSET, detour, far_threshold_km, far_min_m,
                max_share)

    persons = context.stage("synthesis.population.spatial.primary.candidates")["persons"]
    homes = context.stage("synthesis.population.spatial.home.locations")
    places = context.stage(PLACES_STAGE)
    workers = _workers(df_work, persons, homes, places, context.stage("synthesis.population.trips"), weights,
                       origin_column=origin_column, far_min_m=far_min_m)
    workers["has_place_original"] = places.drop_duplicates("location_id").set_index("location_id") \
        .loc[workers["location_id"], "has_place"].astype(bool).to_numpy()
    unclassified = _unclassified(workers, float(context.config(KEY_MAX_UNCLASSIFIED_SHARE)))
    n_no_home = int((workers["has_place_original"] & ~workers["home_known"]).sum())
    if n_no_home:
        logger.warning("%s %d of %d workers at a place (%.2f%%) have no home geometry and take no part",
                       _LOG_TAG, n_no_home, int(workers["has_place_original"].sum()),
                       100.0 * n_no_home / max(int(workers["has_place_original"].sum()), 1))

    floors_enabled = bool(context.config(KEY_SITE_FLOORS_ENABLED))
    reservations = None
    if floors_enabled:
        floor_paths = _floor_paths(context)
        thresholds = _floor_thresholds(context, max_share)
        site_sectors, sector_shares, site_shift_shares = _read_floor_tables(floor_paths)
        floors, reservations, zero_classes = _site_reservations(workers, site_sectors, sector_shares,
                                                                site_shift_shares, weights, kw, thresholds)
    optimize = floors_enabled and context.config(KEY_OPTIMIZE)
    pairs = _exchange.exchange_pairs(workers, random_seed=random_seed, site_reservations=reservations,
                                     optimize_reservations=optimize, **kw)
    permutation = _exchange.swap_permutation(df_work["person_id"], pairs)
    after = _apply(df_work, permutation)
    n_checked = _guards(df_work, after, workers, pairs, permutation, homes, persons, detour=detour,
                        far_threshold_km=far_threshold_km, far_min_m=far_min_m)

    after_place = workers[["location_id", "is_shift_place", "site_id", "town", "place_type"]].iloc[permutation] \
        .reset_index(drop=True)
    shift_after = after_place["is_shift_place"].astype(bool).to_numpy()
    counts = _exchange.no_partner_counts(pairs.attrs["no_partner"])
    free_draw = _exchange.expected_share_free_draw(workers, **kw)
    commute = context.stage("synthesis.population.spatial.commute_distance")["work"]
    desired_m = workers["person_id"].map(dict(zip(commute["person_id"], commute["commute_distance"]))) \
        .to_numpy(dtype=float)
    class_rows = _class_rows(workers, after_place, pairs, shift_after, free_draw, counts)
    diagnostics = pd.DataFrame(
        class_rows
        + _district_rows(workers, workers["work_x"].to_numpy()[permutation], workers["work_y"].to_numpy()[permutation],
                         desired_m, detour)
        + _out_commuter_rows(workers, after_place["town"].to_numpy()), columns=["section", "group", "metric", "value"])
    out_rows = diagnostics[diagnostics["section"] == "out_commuters"].pivot(index="group", columns="metric",
                                                                            values="value")
    if not (out_rows["persons_before"] == out_rows["persons_after"]).all():
        raise AssertionError("%s the out-commuters per class changed" % _LOG_TAG)
    sensitivity = _sensitivity(workers, weights, sensitivity_values, pairs, kw, random_seed,
                               site_reservations=reservations, optimize_reservations=optimize)
    if floors_enabled:
        # The exchange without reservations, computed and never applied: what the floors change.
        pairs_without = _exchange.exchange_pairs(workers, random_seed=random_seed, **kw)
        without_place = workers[["site_id", "town"]].iloc[
            _exchange.swap_permutation(df_work["person_id"], pairs_without)].reset_index(drop=True)
        floor_table = _site_floor_table(workers, after_place, without_place, floors, reservations,
                                        pairs.attrs["reserved"], zero_classes)

    by_class = {name: {row["metric"]: (None if isinstance(row["value"], float) and math.isnan(row["value"])
                                       else row["value"]) for row in class_rows if row["group"] == name}
                for name in _work_time_classes.SHIFT_CLASSES}
    open_ = pairs.attrs["no_partner"]
    report = {
        "exchange_enabled": True,
        "workers": int(len(workers)), "workers_at_a_place": int(workers["has_place_original"].sum()),
        "workers_without_home_geometry_at_a_place": n_no_home, "workers_in_the_exchange": int(workers["has_place"].sum()),
        "cells": int(pairs.attrs["cells"]["cell"].nunique()),
        "unclassified": unclassified,
        "by_class": by_class,
        "guards": {"exchanged_persons_checked": n_checked},
        "parameters": {"weights": weights, "override": override, "random_seed": random_seed,
                       "seed_offset": _exchange.SEED_OFFSET, "detour_factor": detour,
                       "far_threshold_km": far_threshold_km, "far_class_min_distance_m": far_min_m,
                       "origin_zone_column": origin_column, "max_no_partner_share": max_share,
                       "sensitivity_weights": sensitivity_values},
        "provenance": dict(provenance, place_weights_table=synpp_tokens.text_file_sha256(paths["place_weights_table"])),
    }
    if optimize:
        report["parameters"]["optimize_reservations"] = True
    if floors_enabled:
        site_rows = floor_table[floor_table["grouping"] == "site"]
        per_class = lambda column: {name: int(site_rows.loc[site_rows["shift_class"] == name, column].sum())
                                    for name in _work_time_classes.SHIFT_CLASSES}
        report["site_floors"] = {
            "digests": {name: synpp_tokens.text_file_sha256(floor_paths[name]) for name in FLOOR_TABLE_NAMES},
            "sites_without_workers": list(floors.attrs["site_ids_without_workers"]),
            "classes_with_weight_zero": zero_classes,
            "floor_persons": per_class("floor_persons"), "reserved": per_class("reserved"),
            "drawn": per_class("drawn"), "paired": per_class("paired"), "shortfall": per_class("shortfall"),
            "paired_shortfall": per_class("paired_shortfall"), "thresholds": thresholds,
            "allocation": {key: reservations.attrs[key] for key in ("taken_back_by_cell_limit",
                                                                     "refilled_after_cell_limit", "iterations",
                                                                     "converged")},
            # The weight scenarios of exchange_sensitivity.csv were drawn with the reservations of the applied run.
            "sensitivity_with_the_same_reservations": True,
        }
    out_dir = context.path()
    with open(os.path.join(out_dir, REPORT_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True, default=str)
    diagnostics.to_csv(os.path.join(out_dir, DIAGNOSTICS_NAME), index=False)
    _by_site(workers, after_place, pairs).to_csv(os.path.join(out_dir, BY_SITE_NAME), index=False)
    sensitivity.to_csv(os.path.join(out_dir, SENSITIVITY_NAME), index=False)
    if floors_enabled:
        floor_table.to_csv(os.path.join(out_dir, SITE_FLOORS_NAME), index=False)
        _log_site_floors(floor_table, thresholds["warn_unpaired_rate"])

    for name in _work_time_classes.SHIFT_CLASSES:
        info = by_class[name]
        n, n_open = info["persons_with_place"], info["no_partner"]
        share = _share(n_open, n) if n else 0.0
        logger.info("%s %s: %d persons with a place, at shift places %d -> %d (free draw %.3f), %d pairs, %d stay on a "
                    "drawn slot, without a partner %d (%.1f%%: too few slots %d, distance rules %d, partner taken %d)",
                    _LOG_TAG, name, n, info["at_shift_places_before"], info["at_shift_places_after"],
                    free_draw[name] if np.isfinite(free_draw[name]) else float("nan"), info["pairs"],
                    info["drawn_stays"], n_open, 100.0 * share, *[counts[name][r] for r in _exchange.REASONS])
        if share > max_share:
            cells = open_[open_["shift_class"] == name]["cell"].value_counts().head(5).to_dict()
            raise ValueError("%s %d of %d persons of class %s with a place (%.1f%%) find no partner, more than %s = %.2f; "
                             "the cells with the most such persons: %s (see %s)"
                             % (_LOG_TAG, n_open, n, name, 100.0 * share, KEY_MAX_NO_PARTNER_SHARE, max_share, cells,
                                DIAGNOSTICS_NAME))
        if share >= WARN_FRACTION_OF_LIMIT * max_share and n_open:
            logger.warning("%s %.1f%% of the persons of class %s find no partner (limit %.0f%%)", _LOG_TAG,
                           100.0 * share, name, 100.0 * max_share)
    return after, df_education
