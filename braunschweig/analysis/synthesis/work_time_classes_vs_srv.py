"""synpp stage: work-time classes on the plans against SrV 2023 and the control target (issue #709, ADR-0219 decision 11).

The shift-days feature steers the work-time class (``early``, ``late``, ``evening``, ``other``; the rules are owned by
:mod:`braunschweig.calibration.work_time_classes`) through a PopulationSim control, keeps it through the
first-departure model (ADR-0224), moves the persons with a shift day towards shift places and floor sites
(ADR-0219 decision 10, ADR-0225), moves the closure of night days to the morning (decision 13) and gives the commuters
from outside early and late days (decision 14). This stage measures on the plans what arrives, per person and step,
and evaluates the pre-registered acceptance points 5 to 8 and the cross-check by destination of ADR-0219 decision 11.
It reads cached synthesis stages and stage reports only (no simulation) and writes report files only.

Steps per person (:func:`class_by_step`): the class as PopulationSim counted it (the seed column ``work_time_class``
of the population); in the trip table BEFORE the first-departure model (every trip moved back by the person's
:data:`~braunschweig.popsim.departure_time_model.OFFSET_COLUMN`, read with
:func:`~braunschweig.popsim.departure_time_model.classes_at_offset`); in the trip table as built; on the reporting day.
Where the day is gone the value is the reason (:data:`DAY_GONE_REASONS`), never a gap: ``commute_day_absence``,
``general_absence`` and ``home_office_day`` in the precedence of
:func:`braunschweig.synthesis.commute_day.plan_replacement.build_day_trips`, and ``no_trips`` for a person without a
row in the table. A person whose day is gone is outside the numerator AND the denominator of every share on the
reporting day (and of the retention step that removed the day); the reason is counted beside the share.

Bases (the SrV bases of ``scripts/extract_srv_work_time_classes.py``): the comparison by home district counts the
persons of the control's universe with a WORK-PURPOSE trip on the reporting day (business-only days included, class
``other``); the comparison by destination, the place table and the diaries count the persons with a trip to the OWN
workplace that day. An assigned workplace alone is neither.

Fallback transparency: persons without a home district, residents at work whose workplace has no place, destinations
outside the region and commuters from outside without a readable work stay are counted, logged as rates and written to
:data:`REPORT_NAME`. A report of a feature that is ON but missing raises (FileNotFoundError / KeyError naming it); a
feature that is OFF gives an empty table and a note, never an error.

Outputs under ``<output_path>/<work_time_classes_output_subdir>/``: ``class_by_step.csv``, ``retention.csv``,
``by_home.csv``, ``by_destination.csv``, ``places.csv`` (with a ``#`` header line: the floors are an ASSUMPTION),
``diaries.csv``, ``night_days.csv``, ``from_outside.csv``, ``acceptance.csv``, ``summary.md``, ``provenance.json``;
``work_time_classes_vs_srv_report.json`` in ``context.path()``. ``summary.md`` names the numerator and denominator of
every table.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os

import numpy as np
import pandas as pd

from braunschweig import provenance as run_provenance
from braunschweig import synpp_tokens
from braunschweig.analysis.population_validation import control_acceptance as _control_acceptance
from braunschweig.calibration import srv_distance_targets as _srv_distance_targets
from braunschweig.calibration import work_time_classes as _wtc
from braunschweig.popsim import departure_time_model as _departure_time_model
from braunschweig.popsim import kreis_attribute_control as _kac
from braunschweig.popsim.stage import config_keys as _config_keys
from braunschweig.synthesis.shift_days import night_return as _night_return
from braunschweig.synthesis.shift_days import place_fit as _place_fit
from braunschweig.synthesis.shift_days import places as _places
from scripts import extract_srv_work_time_classes as _srv_tables

LOGGER = logging.getLogger("braunschweig.analysis.synthesis.work_time_classes_vs_srv")
_LOG_TAG = "[work_time_classes_vs_srv]"

KEY_SUBDIR = "work_time_classes_output_subdir"
DEFAULT_SUBDIR = "analysis/work_time_classes_vs_srv"
REPORT_NAME = "work_time_classes_vs_srv_report.json"

# Stages read.
ENRICHED_STAGE = "synthesis.population.enriched"
TRIPS_STAGE = "synthesis.population.trips"
DAY_TRIPS_STAGE = "braunschweig.synthesis.commute_day.trips_day_stage"
HOME_ZONES_STAGE = "synthesis.population.spatial.home.zones"
WORKPLACES_STAGE = "synthesis.population.spatial.primary.locations"
STATE_STAGE = "braunschweig.synthesis.commute_day.state_stage"
EXCHANGE_STAGE = "braunschweig.synthesis.shift_days.workplace_exchange_stage"
INCOMMUTERS_STAGE = "braunschweig.synthesis.incommuters"

# Literals pinned against their owners by tests/test_work_time_classes_vs_srv.py
# (test_the_pinned_literals_are_their_owners_own): importing the reporting-day stage, the exchange stage, the
# in-commuter stage or their helpers would put their whole closure (the trip build, the assignment, the cordon)
# into this stage's token, as braunschweig.analysis.synthesis.work_participation_by_kreis does for the same keys.
#: ``workplace_exchange_stage.PLACES_STAGE``
PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
#: ``trips_day_stage.ABSENCE_STAGE``
ABSENCE_STAGE = "braunschweig.synthesis.day_absence.absence_stage"
#: ``braunschweig.synthesis.incommuters.REPORT_FILE``
INCOMMUTER_REPORT_FILE = "incommuters_report.json"
#: ``workplaceEXCHANGE_BY_SITE_NAME`` and ``.SITE_FLOORS_NAME``
EXCHANGE_BY_SITE_NAME = "exchange_by_site.csv"
EXCHANGE_SITE_FLOORS_NAME = "exchange_site_floors.csv"
#: ``plan_replacement.STATE_ABSENT``, ``.STATE_HOME`` and ``.STATE_PRESENT_GENERAL``
STATE_ABSENT, STATE_HOME, STATE_PRESENT_GENERAL = "absent", "home", "present"

# Switches, read with the keys and defaults of their owners (the summary names each with its state).
#: ``trips_day_stage.KEY_ENABLED`` / ``DEFAULT_ENABLED`` and ``.KEY_DAY_ABSENCE_ENABLED`` / ``DEFAULT_DAY_ABSENCE_ENABLED``
KEY_COMMUTE_DAY_STATE_ENABLED, DEFAULT_COMMUTE_DAY_STATE_ENABLED = "commute_day_state_enabled", True
KEY_DAY_ABSENCE_ENABLED, DEFAULT_DAY_ABSENCE_ENABLED = "day_absence_enabled", True
KEY_MORNING_RETURN_ENABLED = _night_return.KEY_ENABLED
#: ``workplace_exchange_stage.KEY_ENABLED`` and ``.KEY_SITE_FLOORS_ENABLED``, declared there with a literal default
#: True (``workplace_exchange_stage.configure``).
KEY_EXCHANGE_ENABLED, DEFAULT_EXCHANGE_ENABLED = "braunschweig.shift_days.exchange_enabled", True
KEY_SITE_FLOORS_ENABLED, DEFAULT_SITE_FLOORS_ENABLED = "braunschweig.shift_days.site_floors_enabled", True
#: ``incommuter_classes.KEY_ENABLED`` / ``DEFAULT_ENABLED``
KEY_INCOMMUTER_CLASSES_ENABLED = "braunschweig.incommuters.shift_days_enabled"
DEFAULT_INCOMMUTER_CLASSES_ENABLED = True
KEY_CORDON_ENABLED = "cordon_enabled"
DEFAULT_CORDON_ENABLED = False  # the in-commuter stage's own default (braunschweig.synthesis.incommuters.configure)
KEY_KEEP_WORK_TIME_CLASS = _config_keys.KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS
KEY_WORK_TIME_CLASS_CONTROL = _config_keys.KEY_WORK_TIME_CLASS_CONTROL
#: ``incommuter_classes.KEY_SITE_FLOOR_SHARES_ENABLED`` / ``DEFAULT_SITE_FLOOR_SHARES_ENABLED``: the commuters from
#: outside take the floor share at the floor sites. Recorded in the summary only: the in-commuter report's expectation
#: already holds the floor share where the switch is on.
KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED = "braunschweig.incommuters.site_floor_shares_enabled"
DEFAULT_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED = True
#: The night days of the commuters from outside, a later part of issue #709 that this code state does not declare:
#: read with the default None and reported as "not available" then.
KEY_INCOMMUTER_NIGHT_DAYS_ENABLED = "braunschweig.incommuters.night_days_enabled"
SWITCH_KEYS = (KEY_KEEP_WORK_TIME_CLASS, KEY_WORK_TIME_CLASS_CONTROL, KEY_EXCHANGE_ENABLED, KEY_SITE_FLOORS_ENABLED,
               KEY_MORNING_RETURN_ENABLED, KEY_INCOMMUTER_CLASSES_ENABLED, KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED,
               KEY_INCOMMUTER_NIGHT_DAYS_ENABLED, KEY_COMMUTE_DAY_STATE_ENABLED, KEY_DAY_ABSENCE_ENABLED,
               KEY_CORDON_ENABLED)

# Vocabulary.
CLASSES = _wtc.CLASSES
SHIFT_CLASSES = _wtc.SHIFT_CLASSES
OTHER = "other"
HOME_OFFICE_DAY = "home_office_day"
COMMUTE_DAY_ABSENCE = "commute_day_absence"
GENERAL_ABSENCE = "general_absence"
NO_TRIPS = "no_trips"
DAY_GONE_REASONS = (COMMUTE_DAY_ABSENCE, GENERAL_ABSENCE, HOME_OFFICE_DAY, NO_TRIPS)
COLUMN_COUNTED = "class_popsim"
COLUMN_BEFORE = "class_trips_before_time_model"
COLUMN_BUILT = "class_trips_built"
COLUMN_DAY = "class_reporting_day"
#: (step, column before the step, column after it): a change is charged to a step only where both were read.
STEPS = (("trip_build", COLUMN_COUNTED, COLUMN_BEFORE),
         ("first_departure_model", COLUMN_BEFORE, COLUMN_BUILT),
         ("reporting_day", COLUMN_BUILT, COLUMN_DAY))
REGION_CODE = "03ZGB"
TARGET_REGION_CODE = "Gesamt"
#: Destination groups of the SrV destination table, owned by its builder (``GROUPS``); never re-typed here.
DESTINATION_GROUPS = _srv_tables.GROUPS
#: Groups the cross-check judges (ADR-0219 decision 11); the others are only flagged.
CROSS_CHECK_JUDGED_GROUPS = ("wolfsburg", "salzgitter")

# Pre-registered bounds (ADR-0219 decision 11 and the round-two design, section 7.5).
POINT_RETENTION, POINT_PLACES, POINT_NIGHT, POINT_OUTSIDE = "5", "6", "7", "8"
POINT_CROSS_CHECK = "cross_check_destination"
POINT_TIME_MODEL = "time_model_keeps_class"
MIN_RETENTION_SHARE = 0.90
MIN_EXPECTED_PERSONS_PLACE = 20.0
MIN_EXPECTED_PERSONS_SITE = 5.0
MIN_MORNING_RETURN_SHARE = 0.90
MIN_OUTSIDE_AGENTS = 200
OUTSIDE_BOUND_FLOOR = 0.01       # 1.0 percentage point, as a fraction
OUTSIDE_BOUND_RELATIVE = 0.20    # 20 % of the expected share
MAX_CLASS_CHANGES_BY_TIME_MODEL = 0
_BOUND_SLACK = 1e-12
ACCEPTANCE_COLUMNS = ("point", "scope", "value", "bound", "unit", "passed", "note")

_SRV_DIRECTORY = ("braunschweig", "srv")
SRV_HOME_TABLE = _srv_tables.TABLE_HOME
SRV_DESTINATION_TABLE = _srv_tables.TABLE_DESTINATION
_TARGET_ENTRY = next(entry for entry in _kac.REGISTRY if entry.name == _control_acceptance.WORK_TIME_CLASS_CONTROL)
MIN_AGE_YEARS = _kac.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

#: synpp hashes only this module's source: every module whose code shapes a number written here is folded in.
#: ``_srv_tables`` (the builder of the committed SrV tables) owns the destination groups and the Wilson interval;
#: ``_kac`` the target path and the control's universe; ``_night_return`` the outcome file and the outcomes;
#: ``_places`` the columns of the places frame.
_HELPER_MODULES = (_wtc, _departure_time_model, _control_acceptance, _kac, _config_keys, _night_return, _place_fit,
                   _places, _srv_tables, _srv_distance_targets, run_provenance)

#: Hashed by dotted NAME: the rest of this stage's import closure, the modules its helpers import (the
#: first-departure model's trip-build helpers, the district-control registry behind ``control_acceptance``), whose
#: code this stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
#: ``braunschweig.popsim.trips_stage`` is a declared stage reached through ``departure_time_model`` (ADR-0194).
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.calibration.reported_time_precision",
    "braunschweig.calibration.srv_departure_times",
    "braunschweig.calibration.srv_plan_structure",
    "braunschweig.constants",
    "braunschweig.data.building_potentials_release",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.data.mid.status_by_kreis",
    "braunschweig.gravity.friction",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.cells",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.control_spec",
    "braunschweig.popsim.diary_facts",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.merge",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.popsim.minor_child_targets",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.overnight_open_end",
    "braunschweig.popsim.ownership_grid",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.sources",
    "braunschweig.popsim.sources.base",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.trips_stage",
    "braunschweig.popsim.unused_mid_wege_columns",
    "braunschweig.population.methods",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.resources",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)

# A stage module the imports of the helpers reach although this stage never runs its code (ADR-0136).
_TOKEN_CLOSURE_BOUNDARIES = {
    "braunschweig.data.building_potentials": (
        "reached only through place_fit.read_candidate_buildings (the pilot fit's reader), which this stage "
        "never calls; it reads only place_fit.SHIFT_PLACE_TYPES and places.PLACE_COLUMNS"
    ),
}


def validate(context):
    """Structured token over the helper modules plus the CRLF-neutral content hash of the three committed tables
    ``execute`` reads (target, SrV by home district, SrV by destination); a missing table raises at DAG time."""
    token = synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    files = {}
    for path in reference_paths(context.config("data_path")).values():
        if not os.path.isfile(path):
            raise RuntimeError("%s validate(): the committed table %s was not found" % (_LOG_TAG, path))
        files[os.path.basename(path)] = synpp_tokens.text_file_sha256(path)
    token["files"] = files
    return token


def configure(context):
    for stage in (ENRICHED_STAGE, TRIPS_STAGE, DAY_TRIPS_STAGE, HOME_ZONES_STAGE, WORKPLACES_STAGE, PLACES_STAGE):
        context.stage(stage)
    context.config("output_path")
    context.config("data_path")
    context.config("sampling_rate")
    context.config(KEY_SUBDIR, DEFAULT_SUBDIR)
    # The removed days are read from the stages the reporting-day stage reads, only while their switch is on.
    if context.config(KEY_COMMUTE_DAY_STATE_ENABLED, DEFAULT_COMMUTE_DAY_STATE_ENABLED):
        context.stage(STATE_STAGE)
    if context.config(KEY_DAY_ABSENCE_ENABLED, DEFAULT_DAY_ABSENCE_ENABLED):
        context.stage(ABSENCE_STAGE)
    context.config(KEY_MORNING_RETURN_ENABLED, _night_return.DEFAULT_ENABLED)
    if context.config(KEY_EXCHANGE_ENABLED, DEFAULT_EXCHANGE_ENABLED):
        context.stage(EXCHANGE_STAGE)
    context.config(KEY_SITE_FLOORS_ENABLED, DEFAULT_SITE_FLOORS_ENABLED)
    classes_on = context.config(KEY_INCOMMUTER_CLASSES_ENABLED, DEFAULT_INCOMMUTER_CLASSES_ENABLED)
    if context.config(KEY_CORDON_ENABLED, DEFAULT_CORDON_ENABLED) and classes_on:
        context.stage(INCOMMUTERS_STAGE)
    context.config(KEY_KEEP_WORK_TIME_CLASS, _config_keys.DEFAULT_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS)
    # The control's default is held in config_keys' table of district-control defaults (the PopulationSim stage
    # declares the key with it); read from there so the two can never disagree.
    context.config(KEY_WORK_TIME_CLASS_CONTROL,
                   _config_keys._KREIS_CONTROL_DEFAULT[_control_acceptance.WORK_TIME_CLASS_CONTROL])
    context.config(KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED, DEFAULT_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED)
    context.config(KEY_INCOMMUTER_NIGHT_DAYS_ENABLED, None)


# --------------------------------------------------------------------------- inputs

def reference_paths(data_path) -> dict:
    """Paths of the committed tables: the control target and the two SrV class tables."""
    srv = os.path.join(str(data_path), *_SRV_DIRECTORY)
    return {"target": os.path.join(str(data_path), _TARGET_ENTRY.target_csv_relpath),
            "srv_home": os.path.join(srv, SRV_HOME_TABLE),
            "srv_destination": os.path.join(srv, SRV_DESTINATION_TABLE)}


def _read_committed(path: str, columns, key: str) -> pd.DataFrame:
    if not os.path.isfile(path):
        raise FileNotFoundError("%s the committed table %s was not found" % (_LOG_TAG, path))
    table = pd.read_csv(path, comment="#", dtype={key: str})
    missing = [column for column in columns if column not in table.columns]
    if missing:
        raise ValueError("%s the committed table %s lacks the column(s) %s" % (_LOG_TAG, path, missing))
    return table


def load_references(data_path) -> dict:
    """The three committed tables, checked: the target must name every district of the region."""
    paths = reference_paths(data_path)
    target = _read_committed(paths["target"], ("ars5",) + CLASSES, "ars5")
    missing = sorted(set(_srv_distance_targets.ZGB_KREISE) - set(target["ars5"]))
    if missing:
        raise ValueError("%s the target %s has no row for the district(s) %s" % (_LOG_TAG, paths["target"], missing))
    srv_columns = ["n_persons", "n_effective", "share_morning"] + [
        "%s_%s" % (prefix, cls) for cls in CLASSES for prefix in ("share", "ci95_low", "ci95_high")]
    home = _read_committed(paths["srv_home"], ["code", "level"] + srv_columns, "code")
    destination = _read_committed(paths["srv_destination"], ["unit_kind", "unit_id"] + srv_columns, "unit_id")
    groups = set(destination.loc[destination["unit_kind"] == "group", "unit_id"])
    absent = [name for name, _ in DESTINATION_GROUPS if name not in groups]
    if absent:
        raise ValueError("%s the SrV destination table has no group row(s) %s" % (_LOG_TAG, absent))
    return {"target": target, "srv_home": home, "srv_destination": destination, "paths": paths}


def surveyed_districts(srv_home: pd.DataFrame) -> list:
    """The districts SrV surveyed: the district rows of the committed home table with respondents."""
    rows = srv_home[(srv_home["level"] == "kreis") & (pd.to_numeric(srv_home["n_persons"]) > 0)]
    return sorted(rows["code"].astype(str))


def _require(frame: pd.DataFrame, columns, what: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise KeyError("%s %s lacks the column(s) %s; got %s" % (_LOG_TAG, what, missing, list(frame.columns)))


def _rate(count, total) -> str:
    return "%d/%d (%.1f%%)" % (count, total, 100.0 * count / total if total else 0.0)


def home_districts(home_zones: pd.DataFrame) -> pd.Series:
    """``household_id -> 5-digit district`` from ``departement_id`` of the home zones; a malformed or missing code is
    left out (the caller counts the persons without a district)."""
    _require(home_zones, ("household_id", "departement_id"), "the home zones")
    codes = home_zones["departement_id"].astype(object)
    valid = codes.map(lambda value: isinstance(value, str) and len(value) == 5 and value.isdigit())
    frame = pd.DataFrame({"household_id": home_zones["household_id"].to_numpy(), "ars5": codes.to_numpy()})[
        valid.to_numpy()].drop_duplicates()
    if frame["household_id"].duplicated().any():
        raise ValueError("%s the home zones give a household two districts" % _LOG_TAG)
    return frame.set_index("household_id")["ars5"]


def workplaces_with_places(work: pd.DataFrame, places: pd.DataFrame) -> pd.DataFrame:
    """``person_id, location_id, has_place, place_type, is_shift_place, town, site_id`` of every assigned workplace.

    A workplace the places frame does not know raises: the places stage covers every work candidate, so a miss is a
    broken join, never a workplace without a place."""
    _require(work, ("person_id", "location_id"), "the workplaces")
    _require(places, _places.PLACE_COLUMNS, "the places")
    frame = pd.DataFrame({"person_id": work["person_id"].to_numpy(), "location_id": work["location_id"].to_numpy()})
    frame = frame.merge(places[list(_places.PLACE_COLUMNS)].drop_duplicates("location_id"),
                        on="location_id", how="left")
    unknown = frame["has_place"].isna()
    if unknown.any():
        raise ValueError("%s %d workplace(s) are not in the places frame (first: %s); the places and the workplaces "
                         "belong to different runs" % (_LOG_TAG, int(unknown.sum()),
                                                       frame.loc[unknown, "location_id"].iloc[0]))
    frame["site_id"] = frame["site_id"].fillna("").astype(str)
    frame["town"] = frame["town"].astype(str)
    return frame


def _in_region(towns: pd.Series) -> pd.Series:
    return towns.astype(str).str[:5].isin(_srv_distance_targets.ZGB_KREISE)


# --------------------------------------------------------------------------- class per person and step

def _offsets(trips: pd.DataFrame) -> pd.Series:
    if _departure_time_model.OFFSET_COLUMN not in trips.columns:
        raise KeyError("%s the trip table lacks %s: the class before the first-departure model cannot be read"
                       % (_LOG_TAG, _departure_time_model.OFFSET_COLUMN))
    grouped = trips.groupby("person_id", sort=True)[_departure_time_model.OFFSET_COLUMN]
    varying = grouped.nunique(dropna=False) > 1
    if varying.any():
        raise ValueError("%s %d person(s) carry more than one first-departure offset (first: %s); the model applies "
                         "one offset per person" % (_LOG_TAG, int(varying.sum()), varying[varying].index[0]))
    return grouped.first().astype(float)


def class_by_step(persons: pd.DataFrame, trips: pd.DataFrame, day_trips: pd.DataFrame, *, districts: pd.Series,
                  states: pd.DataFrame | None = None, absence: pd.DataFrame | None = None,
                  counted_available: bool = True) -> pd.DataFrame:
    """One row per person: the class at the four steps (module docstring) and the reporting-day bases.

    ``persons``: ``person_id, household_id, age`` and, with ``counted_available``, the seed column ``work_time_class``.
    ``states``: the commute-day states (``person_id, commute_day_state, donor_id``) or None when that switch is off;
    ``absence``: the general day absence (``person_id, day_absence_state``) or None. Returns ``person_id,
    household_id, home_ars5, in_control_universe`` (age at least the control's minimum age), the four class columns
    (:data:`COLUMN_COUNTED` ... :data:`COLUMN_DAY`; NaN in :data:`COLUMN_COUNTED` when the control is off),
    ``morning_reporting_day``, ``work_purpose_trip_reporting_day`` and ``own_workplace_trip_reporting_day``.
    """
    _require(persons, ("person_id", "household_id", "age"), "the persons")
    ids = persons["person_id"]
    if ids.duplicated().any():
        raise ValueError("%s the persons frame repeats a person id" % _LOG_TAG)
    out = pd.DataFrame({"person_id": ids.to_numpy(), "household_id": persons["household_id"].to_numpy()})
    out["home_ars5"] = out["household_id"].map(districts)
    out["in_control_universe"] = pd.to_numeric(persons["age"], errors="coerce").to_numpy() >= MIN_AGE_YEARS
    if counted_available:
        _require(persons, ("work_time_class",), "the persons (the control is on)")
        counted = persons["work_time_class"]
        bad = counted.isna() | ~counted.isin(CLASSES)
        if bad.any():
            raise ValueError("%s %d person(s) carry no work-time class of %s as PopulationSim counted it"
                             % (_LOG_TAG, int(bad.sum()), CLASSES))
        out[COLUMN_COUNTED] = counted.to_numpy(dtype=object)
    else:
        out[COLUMN_COUNTED] = np.nan

    offsets = _offsets(trips)
    before = _departure_time_model.classes_at_offset(trips, -offsets)
    built = _departure_time_model.classes_at_offset(trips, offsets * 0.0)
    out[COLUMN_BEFORE] = out["person_id"].map(before).fillna(NO_TRIPS).to_numpy(dtype=object)
    out[COLUMN_BUILT] = out["person_id"].map(built).fillna(NO_TRIPS).to_numpy(dtype=object)

    _require(day_trips, ("person_id", "following_purpose", "to_own_workplace"), "the reporting-day trips")
    stays = _wtc.stays_from_trip_table(day_trips)
    per_person = _wtc.classify_persons(stays, ["person_id"]).set_index("person_id")
    present = set(day_trips["person_id"])
    day_class = out["person_id"].map(per_person["work_time_class"])
    day_class = day_class.where(day_class.notna(), np.where(out["person_id"].isin(present), OTHER, NO_TRIPS))
    morning = out["person_id"].map(per_person["morning"]).fillna(False).astype(bool)
    work_trip = set(day_trips.loc[day_trips["following_purpose"] == "work", "person_id"])
    own_trip = set(day_trips.loc[day_trips["to_own_workplace"].astype(bool), "person_id"])

    reason = pd.Series(np.nan, index=out.index, dtype=object)
    commute_absent, home_office, general_absent = set(), set(), set()
    if states is not None:
        _require(states, ("person_id", "commute_day_state", "donor_id"), "the commute-day states")
        state = states["commute_day_state"]
        commute_absent = set(states.loc[state == STATE_ABSENT, "person_id"])
        home_office = set(states.loc[(state == STATE_HOME) & states["donor_id"].notna(),
                                     "person_id"])
    if absence is not None:
        _require(absence, ("person_id", "day_absence_state"), "the general day absence")
        general_absent = set(absence.loc[absence["day_absence_state"] != STATE_PRESENT_GENERAL,
                                         "person_id"])
    still_present = (commute_absent | general_absent) & present
    if still_present:
        raise ValueError("%s %d absent person(s) still have trips on the reporting day (first: %s); the reporting-day "
                         "trips and the absence frames belong to different runs"
                         % (_LOG_TAG, len(still_present), sorted(still_present)[0]))
    # The precedence of plan_replacement.build_day_trips: commute-day absence, then general absence, then the
    # home-office replacement (a generally absent person gets no donor day).
    for name, members in ((NO_TRIPS, out["person_id"][~out["person_id"].isin(present)]),
                          (HOME_OFFICE_DAY, home_office), (GENERAL_ABSENCE, general_absent),
                          (COMMUTE_DAY_ABSENCE, commute_absent)):
        reason[out["person_id"].isin(set(members))] = name
    gone = reason.notna()
    out[COLUMN_DAY] = np.where(gone, reason, day_class).astype(object)
    out["morning_reporting_day"] = morning.to_numpy() & ~gone.to_numpy()
    out["work_purpose_trip_reporting_day"] = out["person_id"].isin(work_trip).to_numpy() & ~gone.to_numpy()
    out["own_workplace_trip_reporting_day"] = out["person_id"].isin(own_trip).to_numpy() & ~gone.to_numpy()
    counts = out[COLUMN_DAY].value_counts().to_dict()
    LOGGER.info("%s %d persons; reporting day: %s", _LOG_TAG, len(out), counts)
    return out


def retention(steps: pd.DataFrame) -> pd.DataFrame:
    """Per class and step, over the control's universe: of the persons PopulationSim counted in the class, how many
    keep it after the step (``share_kept_from_start``; the base of acceptance point 5), and of the persons in the class
    right before the step, how many keep it through the step (``share_kept_through_step``). A person whose day is gone
    after the step is outside both shares and counted in ``n_day_gone``; ``n_gained`` counts persons entering the
    class in the step."""
    universe = steps[steps["in_control_universe"].astype(bool)]
    rows = []
    for cls in CLASSES:
        counted = universe[universe[COLUMN_COUNTED] == cls]
        for step, before_column, after_column in STEPS:
            after_present = ~universe[after_column].isin(DAY_GONE_REASONS)
            counted_present = counted[~counted[after_column].isin(DAY_GONE_REASONS)]
            in_class = universe[universe[before_column] == cls]
            kept_base = in_class[after_present.loc[in_class.index]]
            before_present = ~universe[before_column].isin(DAY_GONE_REASONS) & universe[before_column].notna()
            n_kept_start = int((counted_present[after_column] == cls).sum())
            n_kept_step = int((kept_base[after_column] == cls).sum())
            rows.append({
                "work_time_class": cls, "step": step, "column_before": before_column, "column_after": after_column,
                "n_counted": len(counted), "n_counted_present": len(counted_present),
                "n_kept_from_start": n_kept_start,
                "share_kept_from_start": n_kept_start / len(counted_present) if len(counted_present) else np.nan,
                "n_in_class_before_present": len(kept_base), "n_kept_through_step": n_kept_step,
                "share_kept_through_step": n_kept_step / len(kept_base) if len(kept_base) else np.nan,
                "n_day_gone": int(len(in_class) - len(kept_base)),
                "n_gained": int((before_present & (universe[before_column] != cls) & after_present
                                 & (universe[after_column] == cls)).sum())})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- comparisons

def _share(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else np.nan


def _srv_row(table: pd.DataFrame, key_column: str, key) -> pd.Series | None:
    rows = table[table[key_column].astype(str) == str(key)]
    return rows.iloc[0] if len(rows) else None


def compare_by_home(steps: pd.DataFrame, target: pd.DataFrame, srv_home: pd.DataFrame) -> pd.DataFrame:
    """Per home district (and the region) and class: the target and the share as PopulationSim counted it (shares of
    the control's universe, ``meets_target`` by ``control_acceptance.meets_target``); the share on the reporting day
    and the SrV share with its interval (shares of the persons with a work-purpose trip that day); the persons whose
    day is gone, by reason. A ``morning`` row per district gives the days that start at the own workplace. The two
    levels stay in separate columns and are never subtracted from each other."""
    universe = steps[steps["in_control_universe"].astype(bool)]
    target = target.assign(ars5=target["ars5"].astype(str)).set_index("ars5")
    rows = []
    for code in list(_srv_distance_targets.ZGB_KREISE) + [REGION_CODE]:
        people = universe if code == REGION_CODE else universe[universe["home_ars5"] == code]
        base = people[people["work_purpose_trip_reporting_day"].astype(bool)]
        srv = _srv_row(srv_home, "code", code)
        target_code = TARGET_REGION_CODE if code == REGION_CODE else code
        gone = {"n_day_gone_" + reason: int((people[COLUMN_DAY] == reason).sum()) for reason in DAY_GONE_REASONS}
        for cls in CLASSES + (_wtc.MORNING,):
            is_morning = cls == _wtc.MORNING
            target_share = np.nan if is_morning or target_code not in target.index else float(
                target.loc[target_code, cls])
            n_class_counted = int((people[COLUMN_COUNTED] == cls).sum())
            share_counted = np.nan if is_morning else _share(n_class_counted, len(people))
            if people[COLUMN_COUNTED].isna().all():
                share_counted = np.nan
            in_class = base["morning_reporting_day"].astype(bool) if is_morning else base[COLUMN_DAY] == cls
            n_class_day = int(in_class.sum())
            share_day = _share(n_class_day, len(base))
            srv_share = np.nan if srv is None else float(srv["share_" + cls])
            low = np.nan if srv is None or is_morning else float(srv["ci95_low_" + cls])
            high = np.nan if srv is None or is_morning else float(srv["ci95_high_" + cls])
            rows.append({
                "ars5": code, "work_time_class": cls, "target_share": target_share,
                "n_universe_popsim": len(people), "n_class_popsim": np.nan if is_morning else n_class_counted,
                "share_popsim": share_counted,
                "meets_target": (np.nan if np.isnan(target_share) or np.isnan(share_counted)
                                 else _control_acceptance.meets_target(share_counted, target_share)),
                "n_base_reporting_day": len(base), "n_class_reporting_day": n_class_day,
                "share_reporting_day": share_day, "share_srv": srv_share, "ci95_low_srv": low, "ci95_high_srv": high,
                "n_persons_srv": np.nan if srv is None else int(srv["n_persons"]),
                "n_effective_srv": np.nan if srv is None else float(srv["n_effective"]),
                "difference_reporting_day_minus_srv": share_day - srv_share,
                "below_interval": bool(share_day < low) if not np.isnan(low) and not np.isnan(share_day) else np.nan,
                "above_interval": bool(share_day > high) if not np.isnan(high) and not np.isnan(share_day) else np.nan,
                **gone})
    return pd.DataFrame(rows)


def exchange_towns(site_floors: pd.DataFrame | None, by_site: pd.DataFrame | None) -> pd.DataFrame | None:
    """``town, shift_class, persons_before, persons_without_floors, persons_after`` of the exchange: the town rows of
    ``exchange_site_floors.csv`` with the floors on, else the town and place-type rows of ``exchange_by_site.csv``
    summed over the place types (no ``persons_without_floors``); None without the exchange."""
    if site_floors is not None:
        rows = site_floors[site_floors["grouping"] == "town"]
        return pd.DataFrame({"town": rows["id"].astype(str).to_numpy(), "shift_class": rows["shift_class"].to_numpy(),
                             **{name: pd.to_numeric(rows[name]).to_numpy() for name in
                                ("persons_before", "persons_without_floors", "persons_after")}})
    if by_site is not None:
        rows = by_site[by_site["grouping"] == "town_place_type"]
        summed = rows.groupby(["town", "work_time_class"])[["persons_before", "persons_after"]].sum().reset_index()
        return pd.DataFrame({"town": summed["town"].astype(str), "shift_class": summed["work_time_class"],
                             "persons_before": summed["persons_before"], "persons_without_floors": np.nan,
                             "persons_after": summed["persons_after"]})
    return None


EXCHANGE_BASE = ("persons of the class with a place in the towns of the group before the exchange, after the exchange "
                 "without floors (computed, never applied) and after it; all residents of every home district, "
                 "counted on the assigned workplace by the exchange stage (exchange_site_floors.csv or "
                 "exchange_by_site.csv); counts, never divided by the SrV base")


def compare_by_destination(steps: pd.DataFrame, workplaces: pd.DataFrame, srv_destination: pd.DataFrame, *,
                           surveyed: list, towns: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per destination group of the SrV table and class: model residents of the surveyed districts with a trip to the
    own workplace on the reporting day, located by the town of their assigned workplace, against the SrV share with
    its interval (signed difference, ``below_interval``, ``above_interval``). The exchange's person counts per group
    stand beside it in their own columns (``exchange_*``, base in ``exchange_base``)."""
    universe = steps[steps["in_control_universe"].astype(bool) & steps["home_ars5"].isin(surveyed)
                     & steps["own_workplace_trip_reporting_day"].astype(bool)]
    located = universe.merge(workplaces[["person_id", "town"]], on="person_id", how="left")
    kreis = located["town"].astype(str).str[:5]
    groups = srv_destination[srv_destination["unit_kind"] == "group"]
    rows = []
    for name, kreise in DESTINATION_GROUPS:
        base = located[kreis.isin(kreise).to_numpy()]
        srv = _srv_row(groups, "unit_id", name)
        group_towns = None if towns is None else towns[towns["town"].str[:5].isin(kreise)]
        for cls in CLASSES:
            n_class = int((base[COLUMN_DAY] == cls).sum())
            share = _share(n_class, len(base))
            low, high = float(srv["ci95_low_" + cls]), float(srv["ci95_high_" + cls])
            row = {"group": name, "district_codes": "|".join(kreise), "work_time_class": cls,
                   "n_base_model": len(base), "n_class_model": n_class, "share_model": share,
                   "share_srv": float(srv["share_" + cls]), "ci95_low_srv": low, "ci95_high_srv": high,
                   "n_persons_srv": int(srv["n_persons"]), "n_effective_srv": float(srv["n_effective"]),
                   "difference_model_minus_srv": share - float(srv["share_" + cls]),
                   "below_interval": bool(share < low) if len(base) else np.nan,
                   "above_interval": bool(share > high) if len(base) else np.nan}
            for column in ("persons_before", "persons_without_floors", "persons_after"):
                if group_towns is None or cls not in SHIFT_CLASSES:
                    row["exchange_" + column] = np.nan
                else:
                    values = group_towns.loc[group_towns["shift_class"] == cls, column]
                    row["exchange_" + column] = float(values.sum()) if values.notna().any() else np.nan
            row["exchange_base"] = EXCHANGE_BASE if group_towns is not None and cls in SHIFT_CLASSES else ""
            rows.append(row)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- places, diaries

def residents_at_work(steps: pd.DataFrame, workplaces: pd.DataFrame) -> pd.DataFrame:
    """Residents with a trip to the own workplace on the reporting day, with their workplace and class."""
    at_work = steps[steps["own_workplace_trip_reporting_day"].astype(bool)][["person_id", COLUMN_DAY]]
    return at_work.merge(workplaces, on="person_id", how="inner").rename(columns={COLUMN_DAY: "work_time_class"})


def incommuters_at_work(frames: dict | None, places: pd.DataFrame) -> pd.DataFrame | None:
    """``person_id, work_time_class`` and the place columns of every commuter from outside, the class read from the
    work activity of the FINAL plan (``work_time_classes.classify_stay``; ``unreadable`` without both times)."""
    if frames is None:
        return None
    persons, activities = frames["persons"], frames["activities"]
    if not len(persons):
        return pd.DataFrame(columns=["person_id", "work_time_class"] + list(_places.PLACE_COLUMNS))
    _require(persons, ("person_id", "work_location_id"), "the persons of the commuters from outside")
    _require(activities, ("person_id", "purpose", "start_time", "end_time"),
             "the activities of the commuters from outside")
    work = activities[activities["purpose"] == "work"].drop_duplicates("person_id").set_index("person_id")
    start = persons["person_id"].map(work["start_time"]).astype(float).to_numpy()
    end = persons["person_id"].map(work["end_time"]).astype(float).to_numpy()
    classes = [_wtc.classify_stay(a / 60.0, d / 60.0) if np.isfinite(a) and np.isfinite(d) else "unreadable"
               for a, d in zip(start, end)]
    frame = pd.DataFrame({"person_id": persons["person_id"].to_numpy(), "work_time_class": classes,
                          "location_id": persons["work_location_id"].to_numpy()})
    frame = frame.merge(places[list(_places.PLACE_COLUMNS)].drop_duplicates("location_id"),
                        on="location_id", how="left")
    frame["site_id"] = frame["site_id"].fillna("").astype(str)
    return frame


FLOOR_COLUMNS = ("share_source", "floor_share", "base_persons", "floor_persons", "slots", "reserved", "paired",
                 "shortfall", "paired_shortfall", "binding", "persons_before", "persons_without_floors",
                 "persons_after")


def _floor_name(column: str) -> str:
    return column if column.startswith("floor_") else "floor_" + column


def place_table(at_work: pd.DataFrame, assigned: pd.DataFrame, *, incommuters: pd.DataFrame | None = None,
                site_floors: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per town and place type, and per site (every site with persons and every floor site), and shift class: the
    residents at work on the reporting day and their class share with a 95 % Wilson interval (describes the sampling
    of synthetic persons only), the residents assigned there whether or not they attend, the commuters from outside at
    work there (apart), the expected persons of the class at the town's rate, the town's background share (residents
    at work at ordinary places), ``judged`` (from :data:`MIN_EXPECTED_PERSONS_PLACE` expected persons for a shift-place
    type, :data:`MIN_EXPECTED_PERSONS_SITE` for a site) and ``not_assessable`` (no ordinary place in the town). A floor
    site carries its floor per class (``floor_*``, from ``exchange_site_floors.csv``; an ASSUMPTION)."""
    placed = at_work[at_work["has_place"].astype(bool)]
    assigned = assigned[assigned["has_place"].astype(bool)]
    floors = None
    if site_floors is not None:
        floors = site_floors[site_floors["grouping"] == "site"].set_index(["id", "shift_class"])
    town_people = {town: group for town, group in placed.groupby("town")}
    groupings = [("town_place_type", ["town", "place_type"])]
    keys = {"town_place_type": sorted(set(map(tuple, pd.concat([placed, assigned])[["town", "place_type"]]
                                                .drop_duplicates().to_numpy())))}
    sites = set(placed.loc[placed["site_id"] != "", "site_id"]) | set(assigned.loc[assigned["site_id"] != "",
                                                                                   "site_id"])
    if floors is not None:
        sites |= set(floors.index.get_level_values(0))
    keys["site"] = sorted((site,) for site in sites)
    groupings.append(("site", ["site_id"]))
    rows = []
    for grouping, columns in groupings:
        for key in keys[grouping]:
            def select(frame, key=key, columns=columns):
                if frame is None or not len(frame):
                    return frame.iloc[0:0] if frame is not None else None
                mask = np.ones(len(frame), dtype=bool)
                for column, value in zip(columns, key):
                    mask &= (frame[column].astype(str) == str(value)).to_numpy()
                return frame[mask]
            here, here_assigned = select(placed), select(assigned)
            here_outside = select(incommuters)
            towns = sorted(set(here["town"]) | set(here_assigned["town"]))
            town_frame = pd.concat([town_people[t] for t in towns if t in town_people]) if towns else placed.iloc[0:0]
            background = town_frame[~town_frame["is_shift_place"].astype(bool)]
            place_type = key[1] if grouping == "town_place_type" else ""
            for cls in SHIFT_CLASSES:
                n_class = int((here["work_time_class"] == cls).sum())
                share = _share(n_class, len(here))
                low, high = _srv_tables.wilson_interval(share, len(here)) if len(here) else (np.nan, np.nan)
                town_share = _share(int((town_frame["work_time_class"] == cls).sum()), len(town_frame))
                expected = len(here) * town_share if len(town_frame) else np.nan
                not_assessable = len(background) == 0
                minimum = MIN_EXPECTED_PERSONS_SITE if grouping == "site" else MIN_EXPECTED_PERSONS_PLACE
                judged = bool(not not_assessable and not np.isnan(expected) and expected >= minimum
                              and (grouping == "site" or place_type in _place_fit.SHIFT_PLACE_TYPES))
                row = {"grouping": grouping, "town": key[0] if grouping == "town_place_type" else "|".join(towns),
                       "place_type": place_type, "site_id": key[0] if grouping == "site" else "",
                       "work_time_class": cls, "n_residents_assigned": len(here_assigned),
                       "n_residents_at_work": len(here), "n_residents_at_work_class": n_class,
                       "share_class": share, "ci95_low": low, "ci95_high": high,
                       "n_incommuters_at_work": 0 if here_outside is None else len(here_outside),
                       "n_incommuters_at_work_class": 0 if here_outside is None else int(
                           (here_outside["work_time_class"] == cls).sum()),
                       "town_share_class": town_share, "expected_persons_class": expected,
                       "n_background_at_work": len(background),
                       "background_share_class": _share(int((background["work_time_class"] == cls).sum()),
                                                        len(background)),
                       "not_assessable": not_assessable, "judged": judged}
                for column in FLOOR_COLUMNS:
                    value = np.nan
                    if grouping == "site" and floors is not None and (key[0], cls) in floors.index:
                        value = floors.loc[(key[0], cls), column]
                    row[_floor_name(column)] = value
                rows.append(row)
    return pd.DataFrame(rows)


def diaries(steps: pd.DataFrame, persons: pd.DataFrame, at_work: pd.DataFrame, floor_sites) -> pd.DataFrame:
    """Per home district and class (reporting-day class, control's universe, day present) and per floor site and class
    (residents at work there): the persons, their distinct diaries (``control_acceptance.diary_keys``) and the
    effective number of diaries (``control_acceptance.effective_number`` over the persons per diary). Persons with a
    shift class keep the diary's times, so few diaries mean repeated arrival times."""
    household, person, _ = _control_acceptance.diary_keys(persons.reset_index(drop=True))
    keys = pd.DataFrame({"person_id": persons["person_id"].to_numpy(), "h": household.to_numpy(),
                         "p": person.to_numpy()})
    rows = []

    def summarise(grouping, ident, members):
        per_diary = members.merge(keys, on="person_id").groupby(["h", "p"]).size()
        rows.append({"grouping": grouping, "id": ident, "work_time_class": cls, "n_persons": int(per_diary.sum()),
                     "n_diaries": int(len(per_diary)),
                     "n_effective_diaries": _control_acceptance.effective_number(per_diary.to_numpy())})

    universe = steps[steps["in_control_universe"].astype(bool) & steps[COLUMN_DAY].isin(CLASSES)]
    for code in _srv_distance_targets.ZGB_KREISE:
        for cls in CLASSES:
            summarise("home_district", code, universe[(universe["home_ars5"] == code) & (universe[COLUMN_DAY] == cls)])
    for site in sorted(floor_sites):
        for cls in SHIFT_CLASSES:
            summarise("floor_site", site, at_work[(at_work["site_id"] == site) & (at_work["work_time_class"] == cls)])
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- night days, commuters from outside

NIGHT_COLUMNS = ["grouping", "id", "n_evening_days"] + ["n_" + name for name in _night_return.OUTCOMES]


def night_days(outcomes: pd.DataFrame | None, steps: pd.DataFrame, workplaces: pd.DataFrame) -> pd.DataFrame:
    """Per region, home district and town of the workplace: the persons with an evening day of the night-day rule and
    their outcome (``night_return.OUTCOMES``: moved, without place, no fitting departure, kept open by the overnight
    rule, returned after midnight); the outcomes add up to the evening days. Empty with the morning return off."""
    if outcomes is None:
        return pd.DataFrame(columns=NIGHT_COLUMNS)
    _require(outcomes, ("person_id", "outcome"), "the night-day outcomes")
    unknown = sorted(set(outcomes["outcome"]) - set(_night_return.OUTCOMES))
    if unknown:
        raise ValueError("%s unknown night-day outcome(s) %s" % (_LOG_TAG, unknown))
    frame = outcomes.merge(steps[["person_id", "home_ars5"]], on="person_id", how="left").merge(
        workplaces[["person_id", "town"]], on="person_id", how="left")
    frame["home_ars5"] = frame["home_ars5"].fillna("unknown")
    frame["town"] = frame["town"].fillna("no_workplace")
    rows = []
    for grouping, column in (("region", None), ("home_district", "home_ars5"), ("workplace_town", "town")):
        parts = [("region", frame)] if column is None else list(frame.groupby(column, sort=True))
        for ident, part in parts:
            rows.append({"grouping": grouping, "id": ident, "n_evening_days": len(part),
                         **{"n_" + name: int((part["outcome"] == name).sum()) for name in _night_return.OUTCOMES}})
    return pd.DataFrame(rows, columns=NIGHT_COLUMNS)


OUTSIDE_COLUMNS = ["district", "work_time_class", "n_agents", "expected", "allocated", "emitted", "final",
                   "expected_share", "allocated_share", "emitted_share", "final_share", "difference_final_minus_expected",
                   "bound", "judged", "expectation_source"]
EXPECTATION_SOURCE = ("expected per workplace district and class of the in-commuter report (shift_classes), the "
                      "expectation the allocation itself used (at a floor site the higher of the residents' share and "
                      "the floor share while braunschweig.incommuters.site_floor_shares_enabled is on, "
                      "incommuter_classes.expected_class_counts); denominator: the agents of the district (sum of "
                      "allocated)")


def from_outside(shift_report: dict | None) -> pd.DataFrame:
    """Per destination district (the realised workplace district of the in-commuter report) and class: the expected,
    allocated, emitted and final persons and their shares of the district's agents, the difference of the final from
    the expected share and its bound (``max(1.0 pp, 20 % of the expected share)``), ``judged`` from
    :data:`MIN_OUTSIDE_AGENTS` agents. Empty without the classes of the commuters from outside."""
    if shift_report is None:
        return pd.DataFrame(columns=OUTSIDE_COLUMNS)
    rows = pd.DataFrame(shift_report["by_district_and_class"])
    if rows.empty:
        return pd.DataFrame(columns=OUTSIDE_COLUMNS)
    _require(rows, ("district", "class", "expected", "allocated", "emitted", "final"),
             "the in-commuter report shift_classes.by_district_and_class")
    rows["district"] = rows["district"].astype(str)
    agents = rows.groupby("district")["allocated"].sum()
    out = pd.DataFrame({"district": rows["district"], "work_time_class": rows["class"]})
    out["n_agents"] = rows["district"].map(agents).astype(int).to_numpy()
    for column in ("expected", "allocated", "emitted", "final"):
        out[column] = rows[column].to_numpy()
        out[column + "_share"] = (rows[column] / out["n_agents"].where(out["n_agents"] > 0)).to_numpy()
    out["difference_final_minus_expected"] = out["final_share"] - out["expected_share"]
    out["bound"] = np.maximum(OUTSIDE_BOUND_FLOOR, OUTSIDE_BOUND_RELATIVE * out["expected_share"])
    out["judged"] = out["n_agents"] >= MIN_OUTSIDE_AGENTS
    out["expectation_source"] = EXPECTATION_SOURCE
    return out[OUTSIDE_COLUMNS]


# --------------------------------------------------------------------------- acceptance

def _row(point, scope, value, bound, unit, passed, note=""):
    return {"point": point, "scope": scope, "value": value, "bound": bound, "unit": unit, "passed": passed,
            "note": note}


def evaluate_acceptance(*, retention: pd.DataFrame, places: pd.DataFrame, night_days: pd.DataFrame,
                        from_outside: pd.DataFrame, by_destination: pd.DataFrame,
                        class_by_step: pd.DataFrame) -> pd.DataFrame:
    """The pre-registered points 5 to 8 of ADR-0219 decision 11, the cross-check by destination and the run-time
    condition that the first-departure model changes no class (round-two design, section 7.5); one row per judged
    scope with ``point, scope, value, bound, unit, passed, note``. ``passed`` is empty where nothing is judged (an
    unjudged destination group, a switched-off feature), with the reason in ``note``."""
    rows = []
    if len(retention):
        mapping = retention[retention["step"] == "first_departure_model"].set_index("work_time_class")
        for cls in SHIFT_CLASSES:
            value = float(mapping.loc[cls, "share_kept_from_start"]) if cls in mapping.index else np.nan
            rows.append(_row(POINT_RETENTION, cls, value, MIN_RETENTION_SHARE, "share of persons counted in the class",
                             None if np.isnan(value) else bool(value >= MIN_RETENTION_SHARE - _BOUND_SLACK),
                             "" if not np.isnan(value) else "class as PopulationSim counted it not available"))
    if len(places):
        judged = places[places["judged"].astype(bool)]
        for _, place in judged.iterrows():
            scope = ("site:%s:%s" % (place["site_id"], place["work_time_class"]) if place["grouping"] == "site" else
                     "town:%s/%s:%s" % (place["town"], place["place_type"], place["work_time_class"]))
            rows.append(_row(POINT_PLACES, scope, float(place["share_class"]), float(place["background_share_class"]),
                             "class share at the place against the town's background share",
                             bool(place["share_class"] > place["background_share_class"])))
    if len(night_days):
        region = night_days[night_days["grouping"] == "region"].iloc[0]
        moved, unplaced = int(region["n_" + _night_return.MOVED]), int(region["n_" + _night_return.NO_DEPARTURE_FITS])
        value = _share(moved, moved + unplaced)
        rows.append(_row(POINT_NIGHT, "region", value, MIN_MORNING_RETURN_SHARE,
                         "share of night days with a place that start with the morning return",
                         None if np.isnan(value) else bool(value >= MIN_MORNING_RETURN_SHARE - _BOUND_SLACK)))
    else:
        rows.append(_row(POINT_NIGHT, "region", np.nan, MIN_MORNING_RETURN_SHARE, "", None, "morning return off"))
    if len(from_outside):
        judged = from_outside[from_outside["judged"].astype(bool) & from_outside["work_time_class"].isin(
            ("early", "late"))]
        for _, row in judged.iterrows():
            value, bound = float(row["difference_final_minus_expected"]), float(row["bound"])
            rows.append(_row(POINT_OUTSIDE, "%s:%s" % (row["district"], row["work_time_class"]), value, bound,
                             "final share minus expected share (fraction); passed when |value| <= bound",
                             bool(abs(value) <= bound + _BOUND_SLACK)))
    if len(by_destination):
        for _, row in by_destination[by_destination["work_time_class"].isin(("early", "late"))].iterrows():
            share, low = float(row["share_model"]), float(row["ci95_low_srv"])
            flag = ("no model persons" if np.isnan(share) else "below_interval" if share < low else
                    "above_interval" if share > float(row["ci95_high_srv"]) else "inside_interval")
            passed = None
            if row["group"] in CROSS_CHECK_JUDGED_GROUPS:
                passed = False if np.isnan(share) else bool(share >= low - _BOUND_SLACK)
            rows.append(_row(POINT_CROSS_CHECK, "%s:%s" % (row["group"], row["work_time_class"]), share, low,
                             "model share against the lower end of the SrV interval", passed, flag))
    if len(class_by_step):
        both = class_by_step[class_by_step[COLUMN_BEFORE].isin(CLASSES) & class_by_step[COLUMN_BUILT].isin(CLASSES)]
        changed = int((both[COLUMN_BEFORE] != both[COLUMN_BUILT]).sum())
        rows.append(_row(POINT_TIME_MODEL, "region", changed, MAX_CLASS_CHANGES_BY_TIME_MODEL,
                         "persons whose class differs before and after the first-departure model",
                         bool(changed <= MAX_CLASS_CHANGES_BY_TIME_MODEL)))
    return pd.DataFrame(rows, columns=list(ACCEPTANCE_COLUMNS))


# --------------------------------------------------------------------------- reports of upstream stages

def _read_stage_csv(directory: str, name: str, feature: str) -> pd.DataFrame:
    path = os.path.join(str(directory), name)
    if not os.path.isfile(path):
        raise FileNotFoundError("%s %s is on but its report %s is missing at %s" % (_LOG_TAG, feature, name, path))
    return pd.read_csv(path, dtype={"id": str, "town": str, "site_id": str})


def read_incommuter_shift_report(directory: str) -> dict:
    path = os.path.join(str(directory), INCOMMUTER_REPORT_FILE)
    if not os.path.isfile(path):
        raise FileNotFoundError("%s the classes of the commuters from outside are on but %s is missing at %s"
                                % (_LOG_TAG, INCOMMUTER_REPORT_FILE, path))
    with open(path, encoding="utf-8") as handle:
        report = json.load(handle)
    if "shift_classes" not in report:
        raise KeyError("%s the classes of the commuters from outside are on but %s holds no shift_classes"
                       % (_LOG_TAG, path))
    return report["shift_classes"]


# --------------------------------------------------------------------------- report

def _state(value) -> str:
    return "not available" if value is None else str(value)


TABLE_BASES = (
    ("class_by_step.csv", "one row per person; the class at each step, or the reason the day is gone"),
    ("retention.csv", "share_kept_from_start = persons counted in the class by PopulationSim and still in it after "
     "the step / those of them whose day is present after the step; share_kept_through_step = persons in the class "
     "right before the step and still in it after / those of them whose day is present after the step"),
    ("by_home.csv", "share_popsim = persons of the class as counted / persons of the control's universe in the "
     "district; share_reporting_day and share_srv = persons of the class / persons of the universe with a "
     "work-purpose trip on the reporting day (days gone are outside both, counted in n_day_gone_*)"),
    ("by_destination.csv", "share_model = persons of the class / residents of the surveyed districts with a trip to "
     "the own workplace on the reporting day and a workplace in the group's districts; share_srv = the same base of "
     "SrV (corrected weight); exchange_* are counts with their own base (exchange_base)"),
    ("places.csv", "share_class = residents at work of the class / residents at work at the place; town_share_class "
     "and background_share_class over the residents at work in the town (all places / ordinary places); "
     "commuters from outside and assigned residents are separate counts"),
    ("diaries.csv", "n_effective_diaries = (sum of persons per diary)^2 / sum of squares"),
    ("night_days.csv", "outcome counts / persons with an evening day of the night-day rule"),
    ("from_outside.csv", "*_share = persons / agents of the destination district (sum of allocated)"),
    ("acceptance.csv", "value and bound as named in unit"),
)

LIMITS = (
    "This is a calibration to SrV by home district: the control target is built from the same SrV persons.",
    "The comparison by destination is the same survey in another cut; the same destination shares set the "
    "shift-place weight, so it checks the mechanism in the sample it was fitted on, not independently.",
    "The floors at the shift sites rest on a national sector statistic used for single sites (ASSUMPTION).",
    "The classes of the commuters from outside follow the residents at the same kind of place (ASSUMPTION).",
    "No simulation is read: every number describes the plans, not simulated arrivals.",
    "SrV year 2023; Wolfsburg residents are not surveyed (their target is an assumption).",
)


def summary_markdown(*, provenance: dict, retention_table: pd.DataFrame, acceptance: pd.DataFrame,
                     notes: list) -> str:
    """The human-readable report; every number in it is also in a CSV beside it."""
    lines = ["# Work-time classes on the plans against SrV 2023 and the control target", "",
             "Measured on the cached synthesis (no simulation). Nothing here is an independent validation.", "",
             "Generated at: %s" % provenance["generated_at"], "Pipeline commit: %s" % provenance["pipeline_commit"], "",
             "## Switches of the shift-days plan", ""]
    lines += ["- %s: %s" % (key, _state(value)) for key, value in provenance["switches"].items()]
    lines += ["", "## Limits", ""] + ["- " + text for text in LIMITS]
    if notes:
        lines += ["", "## Notes", ""] + ["- " + text for text in notes]
    lines += ["", "## Retention after the first-departure model (acceptance point 5)", "",
              "| class | counted | present | kept from start | share | kept through the model | share |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for _, row in retention_table[retention_table["step"] == "first_departure_model"].iterrows():
        lines.append("| %s | %d | %d | %d | %.4f | %d | %.4f |" % (
            row["work_time_class"], row["n_counted"], row["n_counted_present"], row["n_kept_from_start"],
            row["share_kept_from_start"], row["n_kept_through_step"], row["share_kept_through_step"]))
    lines += ["", "## Acceptance", "", "| point | scope | value | bound | passed | note |",
              "| --- | --- | ---: | ---: | --- | --- |"]
    for _, row in acceptance.iterrows():
        lines.append("| %s | %s | %s | %s | %s | %s |" % (row["point"], row["scope"], row["value"], row["bound"],
                                                       "" if row["passed"] is None else row["passed"], row["note"]))
    lines += ["", "## Numerators and denominators", ""] + ["- %s: %s" % pair for pair in TABLE_BASES]
    return "\n".join(lines) + "\n"


PLACES_HEADER = ("# places.csv: floor_* columns are the floors of exchange_site_floors.csv, an ASSUMPTION (national "
                 "sector shares applied to single sites; a floor is a minimum, not a count); the binomial interval "
                 "describes the sampling of synthetic persons only")


def write_outputs(directory: str, tables: dict, summary: str, provenance: dict) -> None:
    os.makedirs(directory, exist_ok=True)
    for name, table in tables.items():
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            if name == "places.csv":
                handle.write(PLACES_HEADER + "\n")
            table.to_csv(handle, index=False)
    with open(os.path.join(directory, "provenance.json"), "w", encoding="utf-8") as handle:
        json.dump(provenance, handle, indent=2, default=str)
    with open(os.path.join(directory, "summary.md"), "w", encoding="utf-8") as handle:
        handle.write(summary)


# --------------------------------------------------------------------------- stage

def execute(context):
    data_path, output_path = context.config("data_path"), context.config("output_path")
    out_dir = os.path.join(output_path, context.config(KEY_SUBDIR))
    switches = {key: context.config(key) for key in SWITCH_KEYS}
    references = load_references(data_path)
    notes = []

    persons = context.stage(ENRICHED_STAGE)
    trips = context.stage(TRIPS_STAGE)
    day_trips = context.stage(DAY_TRIPS_STAGE)
    districts = home_districts(context.stage(HOME_ZONES_STAGE))
    work = context.stage(WORKPLACES_STAGE)[0]
    places = context.stage(PLACES_STAGE)
    states = context.stage(STATE_STAGE)["states"] if switches[KEY_COMMUTE_DAY_STATE_ENABLED] else None
    absence = context.stage(ABSENCE_STAGE)["absence"] if switches[KEY_DAY_ABSENCE_ENABLED] else None

    control_on = str(switches[KEY_WORK_TIME_CLASS_CONTROL]).lower() == "on"
    counted_available = "work_time_class" in persons.columns
    if control_on and not counted_available:
        raise KeyError("%s %s is on but the population has no work_time_class column (the class as PopulationSim "
                       "counted it)" % (_LOG_TAG, KEY_WORK_TIME_CLASS_CONTROL))
    if not counted_available:
        notes.append("The population carries no work_time_class column (control off): the class as PopulationSim "
                     "counted it, the end-to-end retention and acceptance point 5 are not available.")

    steps = class_by_step(persons, trips, day_trips, districts=districts, states=states, absence=absence,
                          counted_available=counted_available)
    workplaces = workplaces_with_places(work, places)
    at_work = residents_at_work(steps, workplaces)

    site_floors = by_site = None
    if switches[KEY_EXCHANGE_ENABLED]:
        directory = context.path(EXCHANGE_STAGE)
        by_site = _read_stage_csv(directory, EXCHANGE_BY_SITE_NAME, KEY_EXCHANGE_ENABLED)
        if switches[KEY_SITE_FLOORS_ENABLED]:
            site_floors = _read_stage_csv(directory, EXCHANGE_SITE_FLOORS_NAME, KEY_SITE_FLOORS_ENABLED)
    else:
        notes.append("The workplace exchange is off: no exchange counts per town group.")
    if site_floors is None:
        notes.append("The floors at the shift sites are off (or the exchange is): places.csv carries no floor.")
    outcomes = None
    if switches[KEY_MORNING_RETURN_ENABLED]:
        outcomes = _read_stage_csv(context.path(DAY_TRIPS_STAGE), _night_return.OUTCOME_FILE_NAME,
                                   KEY_MORNING_RETURN_ENABLED)
    else:
        notes.append("The morning return is off: night_days.csv is empty and acceptance point 7 is not judged.")
    shift_report = frames = None
    if switches[KEY_INCOMMUTER_CLASSES_ENABLED] and switches[KEY_CORDON_ENABLED]:
        shift_report = read_incommuter_shift_report(context.path(INCOMMUTERS_STAGE))
        frames = context.stage(INCOMMUTERS_STAGE)
    else:
        notes.append("The classes of the commuters from outside are off (or the cordon is): from_outside.csv is "
                     "empty and acceptance point 8 is not judged.")

    outside_at_work = incommuters_at_work(frames, places)
    floor_sites = set() if site_floors is None else set(site_floors.loc[site_floors["grouping"] == "site", "id"])
    surveyed = surveyed_districts(references["srv_home"])
    tables = {
        "class_by_step.csv": steps,
        "retention.csv": retention(steps),
        "by_home.csv": compare_by_home(steps, references["target"], references["srv_home"]),
        "by_destination.csv": compare_by_destination(steps, workplaces, references["srv_destination"],
                                                     surveyed=surveyed, towns=exchange_towns(site_floors, by_site)),
        "places.csv": place_table(at_work, workplaces, incommuters=outside_at_work, site_floors=site_floors),
        "diaries.csv": diaries(steps, persons, at_work, floor_sites),
        "night_days.csv": night_days(outcomes, steps, workplaces),
        "from_outside.csv": from_outside(shift_report),
    }
    tables["acceptance.csv"] = evaluate_acceptance(
        retention=tables["retention.csv"], places=tables["places.csv"], night_days=tables["night_days.csv"],
        from_outside=tables["from_outside.csv"], by_destination=tables["by_destination.csv"], class_by_step=steps)

    # Fallback transparency: the persons and workplaces the tables cannot place, as rates.
    n_persons = len(steps)
    n_without_home = int(steps["home_ars5"].isna().sum())
    n_at_work = len(at_work)
    n_without_place = int((~at_work["has_place"].astype(bool)).sum())
    n_outside_region = int((~_in_region(at_work["town"])).sum())
    n_outside_unreadable = 0 if outside_at_work is None else int(
        (outside_at_work["work_time_class"] == "unreadable").sum())
    n_outside = 0 if outside_at_work is None else len(outside_at_work)
    for label, count, total in (("persons without a home district", n_without_home, n_persons),
                                ("residents at work whose workplace has no place", n_without_place, n_at_work),
                                ("residents at work whose destination lies outside the region", n_outside_region,
                                 n_at_work),
                                ("commuters from outside without a readable work stay", n_outside_unreadable,
                                 n_outside)):
        (LOGGER.warning if count else LOGGER.info)("%s %s: %s", _LOG_TAG, label, _rate(count, total))
    report = {"n_persons": n_persons, "n_persons_without_home_district": n_without_home,
              "n_residents_at_work": n_at_work, "n_workplaces_without_place": n_without_place,
              "n_destinations_outside_region": n_outside_region, "n_incommuters": n_outside,
              "n_incommuters_without_readable_work_stay": n_outside_unreadable,
              "share_persons_without_home_district": _share(n_without_home, n_persons),
              "share_workplaces_without_place": _share(n_without_place, n_at_work),
              "share_destinations_outside_region": _share(n_outside_region, n_at_work)}
    with open(os.path.join(str(context.path()), REPORT_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)

    provenance = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                  "pipeline_commit": run_provenance.git_commit(_REPO_ROOT),
                  "switches": switches,
                  "parameters": {"output_subdir": context.config(KEY_SUBDIR),
                                 "sampling_rate": float(context.config("sampling_rate")),
                                 "min_age_years": MIN_AGE_YEARS, "surveyed_districts": surveyed},
                  "inputs": {name: path for name, path in references["paths"].items()},
                  "counts": report}
    summary = summary_markdown(provenance=provenance, retention_table=tables["retention.csv"],
                               acceptance=tables["acceptance.csv"], notes=notes)
    write_outputs(out_dir, tables, summary, provenance)
    failed = tables["acceptance.csv"][tables["acceptance.csv"]["passed"].map(lambda v: v is False)]
    LOGGER.info("%s wrote %d tables to %s; acceptance rows %d, failed %d", _LOG_TAG, len(tables), out_dir,
                len(tables["acceptance.csv"]), len(failed))
    return {name.replace(".csv", ""): table for name, table in tables.items()}
