"""synpp stage: work-time classes on the plans against SrV 2023 and the control target (issue #709, ADR-0219 decision 11).

The shift-days feature steers the work-time class (``early``, ``late``, ``evening``, ``other``; the rules are owned by
:mod:`braunschweig.calibration.work_time_classes`) through a PopulationSim control, keeps it through the
first-departure model (ADR-0224), moves the persons with a shift day towards shift places and floor sites
(ADR-0219 decision 10, ADR-0225), moves the closure of night days to the morning (decision 13) and gives the commuters
from outside early and late days (decision 14). This stage measures on the plans what arrives, per person and step,
and evaluates the pre-registered acceptance points 5 to 8 and the cross-check by destination of ADR-0219 decision 11.
It reads cached synthesis stages, stage reports and the MiD Wege file only (no simulation) and writes report files.

Steps per person (:func:`class_by_step`):

1. the class as PopulationSim counted it (:func:`counted_classes`): the population carries no seed column, so the
   class is derived from the donor diary every person executes, exactly as the PopulationSim seed derives it
   (``mid.participation.derive_work_time_class_seed`` over the MiD Wege with the trip build's flags, mapped through
   the plan source by ``mid.participation.map_category_from_plan_source``; the diary key is
   ``control_acceptance.diary_keys`` of ``synthesis.population.sampled``, the frame the trip build reads). With the
   control off it is the class the control would have counted (the summary says so);
2. in the trip table BEFORE the first-departure model (every trip moved back by the person's
   :data:`~braunschweig.popsim.departure_time_model.OFFSET_COLUMN`, read with
   :func:`~braunschweig.popsim.departure_time_model.classes_at_offset`);
3. in the trip table as built;
4. on the reporting day.

Where a trip table holds no row of the person the value is ``no_trips``. On the reporting day the reasons
``commute_day_absence``, ``general_absence`` and ``home_office_day`` (:data:`REMOVED_DAY_REASONS`, in the precedence
of :func:`braunschweig.synthesis.commute_day.plan_replacement.build_day_trips`) name a REMOVED day: such a person is
outside the numerator AND the denominator of every share on the reporting day and of the retention of the step that
removed the day, and is counted by reason beside the share. ``no_trips`` is no removal: in retention it is a loss
charged to the step whose table holds no row for the shift classes; a day without trips is class ``other``, so for
``other`` it counts as kept and only appears in ``n_lost_no_trips`` (:func:`retention`).

Bases (the SrV bases of ``scripts/extract_srv_work_time_classes.py``): the comparison by home district counts the
persons of the control's universe with a WORK-PURPOSE trip on the reporting day (business-only days included, class
``other``); the comparison by destination, the place table and the diaries count the persons with a trip to the OWN
workplace that day. An assigned workplace alone is neither. The SrV region row (``03ZGB``) covers the surveyed
districts only, so the region row of the model is built from the residents of those districts too.

The place table (:func:`place_table`) follows the rule of the December plan: a town and place type is compared with
the town's ordinary places; a site whose buildings are all shift places is compared with the ordinary places of its
town WITHOUT the site's own buildings; at a site with both kinds of buildings a row of its shift-type buildings is
compared with the site's own ordinary buildings, and the whole site is shown beside, not judged.

Fallback transparency: persons without a home district, persons without a diary key, residents with a trip to the
own workplace but no assigned workplace, residents at work whose workplace has no place, destinations outside the
region, commuters from outside whose workplace the places frame does not know and those without a readable work stay
are counted, logged as rates (a warning above :data:`WARN_FALLBACK_SHARE`) and written to :data:`REPORT_NAME`;
nothing is dropped by a silent inner join. A report of a feature that is ON but missing raises (FileNotFoundError /
KeyError naming it); a feature that is OFF gives an empty table and a note, never an error.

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
from braunschweig.analysis import json_output as _json_output
from braunschweig.analysis.population_validation import control_acceptance as _control_acceptance
from braunschweig.calibration import srv_absence as _srv_absence
from braunschweig.calibration import srv_distance_targets as _srv_distance_targets
from braunschweig.calibration import work_time_classes as _wtc
from braunschweig.popsim import departure_time_model as _departure_time_model
from braunschweig.popsim import kreis_attribute_control as _kac
from braunschweig.popsim.mid import donor as _mid_donor
from braunschweig.popsim.mid import participation as _participation
from braunschweig.popsim.stage import config_keys as _config_keys
from braunschweig.synthesis.shift_days import incommuter_classes as _incommuter_classes
from braunschweig.synthesis.shift_days import night_return as _night_return
from braunschweig.synthesis.shift_days import place_fit as _place_fit
from braunschweig.synthesis.shift_days import places as _places
# Read for GROUPS, TABLE_HOME and TABLE_DESTINATION only: the builder of the committed SrV tables owns the destination
# groups and the table names, and must stay byte-identical (its code digest is in the tables' headers), so they cannot
# move into a package module. Importing it runs its module level, which puts the repository root on sys.path when it
# is missing (a no-op in a pipeline run from the repository root) and imports its helpers (hashed below).
from scripts import extract_srv_work_time_classes as _srv_tables

LOGGER = logging.getLogger("braunschweig.analysis.synthesis.work_time_classes_vs_srv")
_LOG_TAG = "[work_time_classes_vs_srv]"

KEY_SUBDIR = "work_time_classes_output_subdir"
DEFAULT_SUBDIR = "analysis/work_time_classes_vs_srv"
REPORT_NAME = "work_time_classes_vs_srv_report.json"
#: Share of a fallback (module docstring) above which its rate is logged as a warning. ASSUMPTION: a parameter set
#: here, not a measured share; each rate is in the report whatever its size.
WARN_FALLBACK_SHARE = 0.01
#: Share of the distinct executed diaries without any MiD Wege row above which the stage warns. Such a diary is
#: legitimately ``other`` (a donor without a trip on the survey day), so the bound sits above the share a correct join
#: gives, while a partial id mismatch between the plan source and the Wege keys pushes it up. ASSUMPTION: a parameter
#: set here, not a measured share.
WARN_DIARIES_WITHOUT_WEGE_SHARE = 0.4

# Stages read. The four module paths below are pinned by tests/test_work_time_classes_vs_srv.py
# (test_the_pinned_literals_are_their_owners_own: each is an importable stage module).
ENRICHED_STAGE = "synthesis.population.enriched"
SAMPLED_STAGE = "synthesis.population.sampled"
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
#: ``workplace_exchange_stage.BY_SITE_NAME`` and ``.SITE_FLOORS_NAME``
EXCHANGE_BY_SITE_NAME = "exchange_by_site.csv"
EXCHANGE_SITE_FLOORS_NAME = "exchange_site_floors.csv"
#: The ``grouping`` values and columns read from the two exchange reports (``workplace_exchange_stage._by_site`` and
#: ``_site_floor_table``).
FLOOR_GROUPING_SITE, FLOOR_GROUPING_TOWN, BY_SITE_GROUPING_TOWN_PLACE_TYPE = "site", "town", "town_place_type"
FLOOR_COLUMNS = ("share_source", "floor_share", "base_persons", "floor_persons", "slots", "reserved", "paired",
                 "shortfall", "paired_shortfall", "binding", "persons_before", "persons_without_floors",
                 "persons_after")
FLOOR_KEY_COLUMNS = ("grouping", "id", "shift_class")
BY_SITE_COLUMNS = ("grouping", "town", "work_time_class", "persons_before", "persons_after")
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
#: The in-commuter stage's key and default (``braunschweig.synthesis.incommuters.configure``).
KEY_CORDON_ENABLED, DEFAULT_CORDON_ENABLED = "cordon_enabled", False
KEY_KEEP_WORK_TIME_CLASS = _config_keys.KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS
KEY_WORK_TIME_CLASS_CONTROL = _config_keys.KEY_WORK_TIME_CLASS_CONTROL
#: ``incommuter_classes.KEY_SITE_FLOOR_SHARES_ENABLED`` / ``DEFAULT_SITE_FLOOR_SHARES_ENABLED``: the commuters from
#: outside take the floor share at the floor sites. Recorded in the summary only: the in-commuter report's expectation
#: already holds the floor share where the switch is on.
KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED = "braunschweig.incommuters.site_floor_shares_enabled"
DEFAULT_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED = True
#: The night days of the commuters from outside (ADR-0232): the key and default of their owner
#: (``incommuter_classes.KEY_NIGHT_DAYS_ENABLED`` / ``DEFAULT_NIGHT_DAYS_ENABLED``). Recorded in the summary.
KEY_INCOMMUTER_NIGHT_DAYS_ENABLED = _incommuter_classes.KEY_NIGHT_DAYS_ENABLED
DEFAULT_INCOMMUTER_NIGHT_DAYS_ENABLED = _incommuter_classes.DEFAULT_NIGHT_DAYS_ENABLED
SWITCH_KEYS = (KEY_KEEP_WORK_TIME_CLASS, KEY_WORK_TIME_CLASS_CONTROL, KEY_EXCHANGE_ENABLED, KEY_SITE_FLOORS_ENABLED,
               KEY_MORNING_RETURN_ENABLED, KEY_INCOMMUTER_CLASSES_ENABLED, KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED,
               KEY_INCOMMUTER_NIGHT_DAYS_ENABLED, KEY_COMMUTE_DAY_STATE_ENABLED, KEY_DAY_ABSENCE_ENABLED,
               KEY_CORDON_ENABLED)
#: The MiD donor directory and source, read with the trip build's keys (``braunschweig.popsim.trips_stage.configure``
#: declares the directory without a default and the source with ``"mid"``).
KEY_MID_DIR = "braunschweig.population.popsim.mid_dir"
KEY_SOURCE, DEFAULT_SOURCE = _config_keys.KEY_SOURCE, "mid"
#: The trip-build flags the seed derivation needs, read with the shared keys and defaults of ``config_keys`` (the
#: trip build and the PopulationSim stage read the same).
SEED_FLAG_KEYS = ((_config_keys.KEY_EXCLUDE_RBW_LEGS, _config_keys.DEFAULT_EXCLUDE_RBW_LEGS),
                  (_config_keys.KEY_DROP_LEADING_ARRIVE_HOME_LEG, _config_keys.DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG),
                  (_config_keys.KEY_TIME_IMPUTATION_MODE, _config_keys.DEFAULT_TIME_IMPUTATION_MODE),
                  (_config_keys.KEY_MID_DAY_PLACEMENT, _config_keys.DEFAULT_MID_DAY_PLACEMENT))

# Vocabulary.
CLASSES = _wtc.CLASSES
SHIFT_CLASSES = _wtc.SHIFT_CLASSES
OTHER = "other"
HOME_OFFICE_DAY = "home_office_day"
COMMUTE_DAY_ABSENCE = "commute_day_absence"
GENERAL_ABSENCE = "general_absence"
NO_TRIPS = "no_trips"
#: Reasons of a removed reporting day: outside numerator and denominator (module docstring).
REMOVED_DAY_REASONS = (COMMUTE_DAY_ABSENCE, GENERAL_ABSENCE, HOME_OFFICE_DAY)
DAY_GONE_REASONS = REMOVED_DAY_REASONS + (NO_TRIPS,)
COLUMN_COUNTED = "class_popsim"
COLUMN_BEFORE = "class_trips_before_time_model"
COLUMN_BUILT = "class_trips_built"
COLUMN_DAY = "class_reporting_day"
#: (step, column before the step, column after it): a change is charged to a step only where both were read.
STEPS = (("trip_build", COLUMN_COUNTED, COLUMN_BEFORE),
         ("first_departure_model", COLUMN_BEFORE, COLUMN_BUILT),
         ("reporting_day", COLUMN_BUILT, COLUMN_DAY))
REGION_CODE = "03ZGB"
#: Destination groups of the SrV destination table, owned by its builder (``GROUPS``); never re-typed here.
DESTINATION_GROUPS = _srv_tables.GROUPS
#: Groups the cross-check judges (ADR-0219 decision 11); the others are only flagged.
CROSS_CHECK_JUDGED_GROUPS = ("wolfsburg", "salzgitter")

# The registered acceptance bounds: their one record is the as-built paragraph of ADR-0219 decision 11 (registered
# on 3 December 2026, unchanged; the zero bound of the time model added on 10 December 2026).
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
NOT_ASSESSABLE = "not assessable: "

# Place-table comparisons (``comparison`` column of places.csv).
COMPARE_TOWN = "town_ordinary_places"
COMPARE_TOWN_WITHOUT_SITE = "town_ordinary_places_without_the_site"
COMPARE_SITE_ORDINARY = "the_site_s_ordinary_buildings"
COMPARE_NONE_MIXED = "not_judged: whole site beside its shift-type buildings"
COMPARE_NONE_ORDINARY = "not_judged: no shift-type building"
COMPARE_NONE_EMPTY = "not_judged: nobody at work"
COMPARE_NONE_DISTRIBUTION = "not_judged: distribution over the place types"
COMPARE_NONE_ORDINARY_TYPE = "not_judged: the ordinary places themselves"

_SRV_DIRECTORY = ("braunschweig", "srv")
SRV_HOME_TABLE = _srv_tables.TABLE_HOME
SRV_DESTINATION_TABLE = _srv_tables.TABLE_DESTINATION
_TARGET_ENTRY = next(entry for entry in _kac.REGISTRY if entry.name == _control_acceptance.WORK_TIME_CLASS_CONTROL)
MIN_AGE_YEARS = _kac.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

#: synpp hashes only this module's source: every module whose code shapes a number written here is folded in.
#: ``_participation`` and ``_mid_donor`` derive the class as PopulationSim counted it from the MiD Wege; ``_srv_tables``
#: (the builder of the committed SrV tables) owns the destination groups; ``_srv_absence`` the binomial interval;
#: ``_kac`` the target path and the control's universe; ``_night_return`` the outcome file and the outcomes;
#: ``_places`` the columns of the places frame.
_HELPER_MODULES = (_wtc, _departure_time_model, _control_acceptance, _kac, _config_keys, _mid_donor, _participation,
                   _night_return, _place_fit, _places, _srv_tables, _srv_absence, _srv_distance_targets,
                   run_provenance, _json_output, _incommuter_classes)

#: Hashed by dotted NAME: the rest of this stage's import closure, the modules its helpers import (the
#: first-departure model's and the seed derivation's trip-build helpers, the district-control registry behind
#: ``control_acceptance``, the helpers of the SrV table builder), whose code this stage runs without importing it
#: itself (tests/test_audit_synpp_helper_hash.py, ADR-0136). ``braunschweig.popsim.trips_stage`` is a declared stage
#: reached through ``departure_time_model`` (ADR-0194).
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.calibration.reported_time_precision",
    "braunschweig.calibration.srv_departure_times",
    "braunschweig.calibration.srv_participation_universe",
    "braunschweig.calibration.srv_plan_structure",
    "braunschweig.calibration.srv_school_weight",
    "braunschweig.constants",
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.data.building_potentials_release",
    # imported by incommuter_classes (the commute times of its donor pools); the plan-class rule this stage calls
    # does not run it
    "braunschweig.data.cordon.plans",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.data.mid.status_by_kreis",
    "braunschweig.generated_table_digest",
    "braunschweig.gravity.friction",
    "braunschweig.popsim.attributes",
    # Reached through control_spec (the controls by surroundings, #927), with folders, controls and
    # cell_building_signals below.
    "braunschweig.popsim.building_type_targets",
    "braunschweig.popsim.cells",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.control_spec",
    "braunschweig.popsim.controls",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.diary_facts",
    "braunschweig.popsim.diary_plan_match",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.folders",
    "braunschweig.popsim.member_completion",
    "braunschweig.popsim.merge",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.calibration.business_trips",
    "braunschweig.popsim.mid.leg_repairs",
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.popsim.minor_child_targets",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.overnight_open_end",
    "braunschweig.popsim.ownership_grid",
    "braunschweig.popsim.passenger_availability",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.sources",
    "braunschweig.popsim.sources.base",
    "braunschweig.popsim.stratum",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.trips_stage",
    "braunschweig.popsim.unused_mid_wege_columns",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.synthesis.locations.cell_building_signals",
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
    ``execute`` reads (target, SrV by home district, SrV by destination); a missing table raises at DAG time. The MiD
    Wege file is no part of the token, as in the trip build that reads the same file: a changed delivery does not
    devalidate a cached result by itself."""
    token = synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    token["files"] = reference_digests(context.config("data_path"))
    return token


def configure(context):
    for stage in (ENRICHED_STAGE, SAMPLED_STAGE, TRIPS_STAGE, DAY_TRIPS_STAGE, HOME_ZONES_STAGE, WORKPLACES_STAGE,
                  PLACES_STAGE):
        context.stage(stage)
    context.config("output_path")
    context.config("data_path")
    context.config("sampling_rate")
    context.config(KEY_SUBDIR, DEFAULT_SUBDIR)
    context.config(KEY_MID_DIR)
    context.config(KEY_SOURCE, DEFAULT_SOURCE)
    _config_keys.configure_mid_leg_repairs(context)
    for key, default in SEED_FLAG_KEYS:
        context.config(key, default)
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
    context.config(KEY_INCOMMUTER_NIGHT_DAYS_ENABLED, DEFAULT_INCOMMUTER_NIGHT_DAYS_ENABLED)


# --------------------------------------------------------------------------- inputs

def reference_paths(data_path) -> dict:
    """Paths of the committed tables: the control target and the two SrV class tables."""
    srv = os.path.join(str(data_path), *_SRV_DIRECTORY)
    return {"target": os.path.join(str(data_path), _TARGET_ENTRY.target_csv_relpath),
            "srv_home": os.path.join(srv, SRV_HOME_TABLE),
            "srv_destination": os.path.join(srv, SRV_DESTINATION_TABLE)}


def reference_digests(data_path) -> dict:
    """``{file name: CRLF-neutral content sha256}`` of the three committed tables; a missing table raises."""
    digests = {}
    for path in reference_paths(data_path).values():
        if not os.path.isfile(path):
            raise RuntimeError("%s the committed table %s was not found" % (_LOG_TAG, path))
        digests[os.path.basename(path)] = synpp_tokens.text_file_sha256(path)
    return digests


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


def _share(numerator, denominator) -> float:
    return numerator / denominator if denominator else np.nan


def log_fallback(label: str, count: int, total: int, warn_share: float = WARN_FALLBACK_SHARE) -> dict:
    """Log a fallback as a rate (a warning above ``warn_share``, default :data:`WARN_FALLBACK_SHARE`) and return it
    for the report."""
    share = _share(count, total)
    warn = count > 0 and share > warn_share
    (LOGGER.warning if warn else LOGGER.info)("%s %s: %s%s", _LOG_TAG, label, _rate(count, total),
                                              " (above %.1f%%)" % (100 * warn_share) if warn else "")
    return {"count": int(count), "total": int(total), "share": share, "warn_share": float(warn_share),
            "above_warn_share": bool(warn)}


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
    frame = frame.merge(places[list(_places.PLACE_COLUMNS)].drop_duplicates("location_id"), on="location_id",
                        how="left")
    unknown = frame["has_place"].isna()
    if unknown.any():
        raise ValueError("%s %d workplace(s) are not in the places frame (first: %s); the places and the workplaces "
                         "belong to different runs" % (_LOG_TAG, int(unknown.sum()),
                                                       frame.loc[unknown, "location_id"].iloc[0]))
    frame["site_id"] = frame["site_id"].fillna("").astype(str)
    frame["town"] = frame["town"].astype(str)
    frame["place_type"] = frame["place_type"].astype(str)
    frame["has_place"] = frame["has_place"].astype(bool)
    frame["is_shift_place"] = frame["is_shift_place"].astype(bool)
    return frame


def _in_region(towns: pd.Series) -> pd.Series:
    return towns.astype(str).str[:5].isin(_srv_distance_targets.ZGB_KREISE)


# --------------------------------------------------------------------------- the class as PopulationSim counted it

def counted_classes(persons: pd.DataFrame, wege: pd.DataFrame, *, exclude_rbw_legs: bool,
                    drop_leading_arrive_home_leg: bool, time_imputation_mode: str, mid_day_placement: str
                    ) -> tuple[pd.Series, dict]:
    """``(class per person_id, counts)``: the class of the donor diary each person executes, derived as the
    PopulationSim seed derives it.

    ``persons``: ``synthesis.population.sampled`` (``person_id`` and the diary keys of
    ``control_acceptance.diary_keys``: ``source_H_ID, source_P_ID`` where present, else ``H_ID, P_ID``). The distinct
    diaries form the donor frame of ``mid.participation.derive_work_time_class_seed`` (age ``HP_ALTER`` from the Wege,
    a required column of ``mid.donor.load_mid_wege``); its class is mapped onto every person by
    ``mid.participation.map_category_from_plan_source``, which raises on an unresolved plan source. A person without
    a diary key gets NaN and is counted; a diary without any Wege row is ``other`` (the classifier's rule), counted
    as a rate with a warning above :data:`WARN_DIARIES_WITHOUT_WEGE_SHARE`.
    """
    _require(persons, ("person_id",), "the sampled persons")
    household_key, person_key, used = _control_acceptance.diary_keys(persons.reset_index(drop=True))
    keyed = (household_key.notna() & person_key.notna()).to_numpy()
    counts = {"without_diary_key": log_fallback("persons without a diary key (no class as counted)",
                                                int((~keyed).sum()), len(persons))}
    donors = pd.DataFrame({"H_ID": household_key[keyed].to_numpy(), "P_ID": person_key[keyed].to_numpy()}
                          ).drop_duplicates().reset_index(drop=True)
    donor_index = pd.MultiIndex.from_arrays([donors["H_ID"], donors["P_ID"]])
    legs = wege.drop_duplicates(["H_ID", "P_ID"]).set_index(["H_ID", "P_ID"])
    with_legs = donor_index.isin(legs.index)
    LOGGER.info("%s class as counted: %d distinct diaries keyed by %s", _LOG_TAG, len(donors), used)
    counts["diaries_without_wege_row"] = log_fallback(
        "executed diaries without a MiD Wege row (class 'other'; a high rate means the plan-source keys and the Wege "
        "keys do not match)", int((~with_legs).sum()), len(donors), WARN_DIARIES_WITHOUT_WEGE_SHARE)
    donors["HP_ALTER"] = legs["HP_ALTER"].reindex(donor_index).to_numpy()
    derived = _participation.derive_work_time_class_seed(
        donors, wege, exclude_rbw_legs=bool(exclude_rbw_legs),
        drop_leading_arrive_home_leg=bool(drop_leading_arrive_home_leg),
        time_imputation_mode=time_imputation_mode, mid_day_placement=mid_day_placement)
    by_diary = pd.Series(derived["work_time_class"].to_numpy(),
                         index=pd.MultiIndex.from_arrays([derived["H_ID"], derived["P_ID"]]))
    mapped = _participation.map_category_from_plan_source(
        persons.reset_index(drop=True)[keyed], by_diary, household_id="H_ID", person_id="P_ID",
        name="work_time_class (as counted, analysis)")
    classes = pd.Series(np.nan, index=persons["person_id"].to_numpy(), dtype=object)
    classes[keyed] = mapped.to_numpy(dtype=object)
    return classes, counts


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


def class_by_step(persons: pd.DataFrame, counted: pd.Series, trips: pd.DataFrame, day_trips: pd.DataFrame, *,
                  districts: pd.Series, states: pd.DataFrame | None = None,
                  absence: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per person: the class at the four steps (module docstring) and the reporting-day bases.

    ``persons``: ``person_id, household_id, age`` (``synthesis.population.enriched``); ``counted``: the class as
    PopulationSim counted it per ``person_id`` (:func:`counted_classes`). ``states``: the commute-day states
    (``person_id, commute_day_state, donor_id``) or None when that switch is off; ``absence``: the general day absence
    (``person_id, day_absence_state``) or None. Returns ``person_id, household_id, home_ars5, in_control_universe``
    (age at least the control's minimum age), the four class columns (:data:`COLUMN_COUNTED` ... :data:`COLUMN_DAY`),
    ``morning_reporting_day``, ``work_purpose_trip_reporting_day`` and ``own_workplace_trip_reporting_day``.
    """
    _require(persons, ("person_id", "household_id", "age"), "the persons")
    ids = persons["person_id"]
    if ids.duplicated().any():
        raise ValueError("%s the persons frame repeats a person id" % _LOG_TAG)
    out = pd.DataFrame({"person_id": ids.to_numpy(), "household_id": persons["household_id"].to_numpy()})
    out["home_ars5"] = out["household_id"].map(districts)
    out["in_control_universe"] = pd.to_numeric(persons["age"], errors="coerce").to_numpy() >= MIN_AGE_YEARS
    values = out["person_id"].map(counted)
    unknown = values.notna() & ~values.isin(CLASSES)
    if unknown.any():
        raise ValueError("%s %d person(s) carry a class as counted outside %s" % (_LOG_TAG, int(unknown.sum()), CLASSES))
    out[COLUMN_COUNTED] = values.to_numpy(dtype=object)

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
        home_office = set(states.loc[(state == STATE_HOME) & states["donor_id"].notna(), "person_id"])
    if absence is not None:
        _require(absence, ("person_id", "day_absence_state"), "the general day absence")
        general_absent = set(absence.loc[absence["day_absence_state"] != STATE_PRESENT_GENERAL, "person_id"])
    still_present = (commute_absent | general_absent) & present
    if still_present:
        raise ValueError("%s %d absent person(s) still have trips on the reporting day (first: %s); the reporting-day "
                         "trips and the absence frames belong to different runs"
                         % (_LOG_TAG, len(still_present), sorted(still_present)[0]))
    # The precedence of plan_replacement.build_day_trips: commute-day absence, then general absence, then the
    # home-office replacement (a generally absent person gets no donor day); the later assignment wins.
    for name, members in ((NO_TRIPS, set(out["person_id"][~out["person_id"].isin(present)])),
                          (HOME_OFFICE_DAY, home_office), (GENERAL_ABSENCE, general_absent),
                          (COMMUTE_DAY_ABSENCE, commute_absent)):
        reason[out["person_id"].isin(members)] = name
    gone = reason.notna()
    out[COLUMN_DAY] = np.where(gone, reason, day_class).astype(object)
    out["morning_reporting_day"] = morning.to_numpy() & ~gone.to_numpy()
    out["work_purpose_trip_reporting_day"] = out["person_id"].isin(work_trip).to_numpy() & ~gone.to_numpy()
    out["own_workplace_trip_reporting_day"] = out["person_id"].isin(own_trip).to_numpy() & ~gone.to_numpy()
    LOGGER.info("%s %d persons; reporting day: %s", _LOG_TAG, len(out), out[COLUMN_DAY].value_counts().to_dict())
    return out


def retention(steps: pd.DataFrame) -> pd.DataFrame:
    """Per class and step, over the control's universe.

    ``share_kept_from_start``: of the persons PopulationSim counted in the class, the share still in it after the step
    (the base of acceptance point 5). ``share_kept_through_step``: of the persons in the class right before the step,
    the share still in it after the step, so a loss is charged to the step that caused it. Only a removed reporting
    day (:data:`REMOVED_DAY_REASONS`) leaves both denominators; it is counted by reason (``n_day_removed_*``). A person
    without a row in the table after the step (``no_trips``) stays in both denominators and is counted in
    ``n_lost_no_trips``: for a shift class a loss of that step; for ``other`` it is kept, because a day without trips
    IS class ``other`` (an immobile donor diary is ``other`` as PopulationSim counts it). ``n_gained`` counts persons
    entering the class in the step."""
    universe = steps[steps["in_control_universe"].astype(bool)]
    rows = []
    for cls in CLASSES:
        counted = universe[universe[COLUMN_COUNTED] == cls]
        for step, before_column, after_column in STEPS:
            after = universe[after_column]
            kept_after = ~after.isin(REMOVED_DAY_REASONS)
            counted_base = counted[kept_after.loc[counted.index]]
            in_class = universe[universe[before_column] == cls]
            step_base = in_class[kept_after.loc[in_class.index]]
            before_known = universe[before_column].isin(CLASSES)
            # A day without trips is class other: kept for other, a loss for a shift class.
            keeps = (cls, NO_TRIPS) if cls == OTHER else (cls,)
            n_kept_start = int(counted_base[after_column].isin(keeps).sum())
            n_kept_step = int(step_base[after_column].isin(keeps).sum())
            row = {"work_time_class": cls, "step": step, "column_before": before_column,
                   "column_after": after_column, "n_counted": len(counted), "n_counted_base": len(counted_base),
                   "n_kept_from_start": n_kept_start, "share_kept_from_start": _share(n_kept_start, len(counted_base)),
                   "n_in_class_before": len(in_class), "n_in_class_before_base": len(step_base),
                   "n_kept_through_step": n_kept_step,
                   "share_kept_through_step": _share(n_kept_step, len(step_base)),
                   "n_lost_no_trips": int((step_base[after_column] == NO_TRIPS).sum()),
                   "n_gained": int((before_known & (universe[before_column] != cls) & (after == cls)).sum())}
            for reason in REMOVED_DAY_REASONS:
                row["n_day_removed_" + reason] = int((in_class[after_column] == reason).sum())
            rows.append(row)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- comparisons

def _srv_row(table: pd.DataFrame, key_column: str, key) -> pd.Series | None:
    rows = table[table[key_column].astype(str) == str(key)]
    return rows.iloc[0] if len(rows) else None


def compare_by_home(steps: pd.DataFrame, target: pd.DataFrame, srv_home: pd.DataFrame, *,
                    surveyed: list) -> pd.DataFrame:
    """Per home district and class, and the region row: the FILE-level target (``file_target_share``, the committed
    table) and the share as PopulationSim counted it (shares of the control's universe on the HOME district); the share
    on the reporting day
    and the SrV share with its interval (shares of the persons with a work-purpose trip that day); the persons whose
    day is gone, by reason. A ``morning`` row gives the days that start at the own workplace. The region row
    (``03ZGB``) is SrV's region, the SURVEYED districts: its model side is built from their residents, and it has no
    target (the target is set per district). The two levels stay in separate columns, never subtracted.

    No ``meets_target`` here: the solve does not use the file-level target as it stands (with the census employment
    level it multiplies early, late and evening per district part by the change of the work persons,
    ``employment_level.follow_work_level_with_work_time_classes``) and counts on the solve's district geography, not
    the home district. The control fit is judged on the PopulationSim run against the solve's own targets by
    ``scripts/evaluate_work_time_class_runs.py`` (registered point 1)."""
    universe = steps[steps["in_control_universe"].astype(bool)]
    target = target.assign(ars5=target["ars5"].astype(str)).set_index("ars5")
    rows = []
    for code in list(_srv_distance_targets.ZGB_KREISE) + [REGION_CODE]:
        is_region = code == REGION_CODE
        people = universe[universe["home_ars5"].isin(surveyed)] if is_region else universe[universe["home_ars5"] == code]
        model_universe = ("residents of the surveyed districts %s" % "|".join(surveyed) if is_region
                          else "residents of the district")
        base = people[people["work_purpose_trip_reporting_day"].astype(bool)]
        srv = _srv_row(srv_home, "code", code)
        gone = {"n_day_gone_" + reason: int((people[COLUMN_DAY] == reason).sum()) for reason in DAY_GONE_REASONS}
        counted_known = people[people[COLUMN_COUNTED].notna()]
        for cls in CLASSES + (_wtc.MORNING,):
            is_morning = cls == _wtc.MORNING
            file_target_share = (np.nan if is_morning or is_region or code not in target.index
                                 else float(target.loc[code, cls]))
            n_class_counted = int((counted_known[COLUMN_COUNTED] == cls).sum())
            share_counted = np.nan if is_morning else _share(n_class_counted, len(counted_known))
            in_class = base["morning_reporting_day"].astype(bool) if is_morning else base[COLUMN_DAY] == cls
            n_class_day = int(in_class.sum())
            share_day = _share(n_class_day, len(base))
            srv_share = np.nan if srv is None else float(srv["share_" + cls])
            low = np.nan if srv is None or is_morning else float(srv["ci95_low_" + cls])
            high = np.nan if srv is None or is_morning else float(srv["ci95_high_" + cls])
            judged_interval = not np.isnan(low) and not np.isnan(share_day)
            rows.append({
                "ars5": code, "work_time_class": cls, "model_universe": model_universe, "file_target_share": file_target_share,
                "n_universe_popsim": len(counted_known), "n_class_popsim": np.nan if is_morning else n_class_counted,
                "share_popsim": share_counted,
                "n_base_reporting_day": len(base), "n_class_reporting_day": n_class_day,
                "share_reporting_day": share_day, "share_srv": srv_share, "ci95_low_srv": low, "ci95_high_srv": high,
                "n_persons_srv": np.nan if srv is None else int(srv["n_persons"]),
                "n_effective_srv": np.nan if srv is None else float(srv["n_effective"]),
                "difference_reporting_day_minus_srv": share_day - srv_share,
                "below_interval": bool(share_day < low) if judged_interval else np.nan,
                "above_interval": bool(share_day > high) if judged_interval else np.nan,
                **gone})
    return pd.DataFrame(rows)


def exchange_towns(site_floors: pd.DataFrame | None, by_site: pd.DataFrame | None) -> pd.DataFrame | None:
    """``town, shift_class, persons_before, persons_without_floors, persons_after`` of the exchange: the town rows of
    ``exchange_site_floors.csv`` with the floors on, else the town and place-type rows of ``exchange_by_site.csv``
    summed over the place types (no ``persons_without_floors``); None without the exchange."""
    if site_floors is not None:
        rows = site_floors[site_floors["grouping"] == FLOOR_GROUPING_TOWN]
        return pd.DataFrame({"town": rows["id"].astype(str).to_numpy(), "shift_class": rows["shift_class"].to_numpy(),
                             **{name: pd.to_numeric(rows[name]).to_numpy() for name in
                                ("persons_before", "persons_without_floors", "persons_after")}})
    if by_site is not None:
        _require(by_site, BY_SITE_COLUMNS, EXCHANGE_BY_SITE_NAME)
        rows = by_site[by_site["grouping"] == BY_SITE_GROUPING_TOWN_PLACE_TYPE]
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
    stand beside it in their own columns (``exchange_*``, base in ``exchange_base``). A resident without an assigned
    workplace is in no group (counted in the stage report)."""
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

def residents_at_work(steps: pd.DataFrame, workplaces: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """``(residents at work, n without an assigned workplace)``: residents with a trip to the own workplace on the
    reporting day, with their workplace and class. A resident with that trip but no assigned workplace has no place in
    any table; they are counted, never dropped silently."""
    at_work = steps[steps["own_workplace_trip_reporting_day"].astype(bool)][["person_id", COLUMN_DAY]]
    frame = at_work.merge(workplaces, on="person_id", how="left", indicator=True)
    without = frame["_merge"] == "left_only"
    frame = frame[~without].drop(columns="_merge").rename(columns={COLUMN_DAY: "work_time_class"})
    return frame.reset_index(drop=True), int(without.sum())


def incommuters_at_work(frames: dict | None, places: pd.DataFrame) -> tuple[pd.DataFrame | None, dict]:
    """``(frame, counts)``: ``person_id, work_time_class`` and the place columns of every commuter from outside, the
    class read from the work activities of the FINAL plan by the rule of the in-commuter stage
    (``incommuter_classes.plan_work_time_classes``: the person rule over all work stays, the last one open to the end
    of a night day; ``unreadable`` where a work activity lacks a time the rule needs). An agent whose workplace the
    places frame does not know is kept without a place and counted."""
    if frames is None:
        return None, {}
    columns = ["person_id", "work_time_class"] + list(_places.PLACE_COLUMNS)
    persons, activities = frames["persons"], frames["activities"]
    if not len(persons):
        return pd.DataFrame(columns=columns), {"without_place_row": log_fallback(
            "commuters from outside whose workplace the places frame does not know", 0, 0)}
    _require(persons, ("person_id", "work_location_id"), "the persons of the commuters from outside")
    _require(activities, ("person_id", "purpose", "start_time", "end_time", "is_first", "is_last"),
             "the activities of the commuters from outside")
    plan_class = _incommuter_classes.plan_work_time_classes(activities, persons["person_id"].to_numpy())
    readable = plan_class != _incommuter_classes.UNREADABLE_CLASS
    frame = pd.DataFrame({"person_id": persons["person_id"].to_numpy(), "work_time_class": plan_class,
                          "location_id": persons["work_location_id"].to_numpy()})
    frame = frame.merge(places[list(_places.PLACE_COLUMNS)].drop_duplicates("location_id"), on="location_id",
                        how="left", indicator=True)
    unknown = frame["_merge"] == "left_only"
    counts = {"without_place_row": log_fallback("commuters from outside whose workplace the places frame does not "
                                                "know", int(unknown.sum()), len(frame)),
              "unreadable_work_stay": log_fallback("commuters from outside without a readable work stay",
                                                   int((~readable).sum()), len(frame))}
    frame = frame.drop(columns="_merge")
    frame["has_place"] = frame["has_place"].fillna(False).astype(bool)
    frame["is_shift_place"] = frame["is_shift_place"].fillna(False).astype(bool)
    for column in ("town", "site_id", "place_type"):
        frame[column] = frame[column].fillna("").astype(str)
    return frame, counts


def _floor_name(column: str) -> str:
    return column if column.startswith("floor_") else "floor_" + column


def _class_counts(frame: pd.DataFrame | None) -> tuple[int, dict]:
    if frame is None or not len(frame):
        return 0, {}
    return len(frame), frame["work_time_class"].value_counts().to_dict()


def place_table(at_work: pd.DataFrame, assigned: pd.DataFrame, *, incommuters: pd.DataFrame | None = None,
                site_floors: pd.DataFrame | None = None, sampling_rate: float = 1.0) -> pd.DataFrame:
    """Per shift class and grouping (the rule of the module docstring):

    * ``town_place_type``: residents at work at a place type of a town against the town's ordinary places (judged for
      the shift-place types from :data:`MIN_EXPECTED_PERSONS_PLACE` expected persons of the class);
    * ``site``: the whole site; judged against the ordinary places of its town(s) without the site's own buildings
      when all its buildings with persons at work are shift places, otherwise shown, not judged;
    * ``site_shift_buildings``: at a site with both kinds of buildings, its shift-type buildings against the site's own
      ordinary buildings (judged); sites are judged from :data:`MIN_EXPECTED_PERSONS_SITE` expected persons;
    * ``place_type``: the region's residents at work of the class by place type (``share_of_class``), not judged.

    Columns: the residents at work (raw and scaled by the sampling rate) and of the class, the class share with a 95 %
    Wilson interval on the raw counts (``srv_absence.wilson_interval``; it describes the sampling of synthetic persons
    only), the residents assigned there whether or not they attend, the commuters from outside at work there (apart),
    the expected persons of the class (``expected_rate``: at the rate of the row's town(s), the December rule; for the
    shift-type buildings of a mixed site at the rate of their comparison, the site's own ordinary buildings, so the
    threshold and the comparison rest on one base), ``comparison`` with the background's persons and class share,
    ``judged`` and ``not_assessable`` (no background persons). Site rows of a floor site carry its
    floor per class (``floor_*``, from ``exchange_site_floors.csv``; an ASSUMPTION)."""
    placed = at_work[at_work["has_place"]]
    assigned = assigned[assigned["has_place"]]
    outside = None if incommuters is None else incommuters[incommuters["has_place"]]
    floors = None
    if site_floors is not None:
        floors = site_floors[site_floors["grouping"] == FLOOR_GROUPING_SITE].set_index(["id", "shift_class"])
    scale = 1.0 / float(sampling_rate) if sampling_rate else np.nan
    by_town = dict(tuple(placed.groupby("town")))
    town_frames = {}
    rows = []

    def towns_frame(towns):
        """The residents at work in ``towns``, built once per tuple of towns."""
        key = tuple(towns)
        if key not in town_frames:
            parts = [by_town[t] for t in key if t in by_town]
            town_frames[key] = pd.concat(parts) if parts else placed.iloc[0:0]
        return town_frames[key]

    def add(grouping, key, here, here_assigned, here_outside, towns, background, comparison, minimum, judge,
            expected_at_comparison_rate=False):
        town_frame = towns_frame(towns)
        n_here, here_classes = _class_counts(here)
        n_town, town_classes = _class_counts(town_frame)
        n_background, background_classes = _class_counts(background)
        n_outside, outside_classes = _class_counts(here_outside)
        for cls in SHIFT_CLASSES:
            n_class = int(here_classes.get(cls, 0))
            low, high = _srv_absence.wilson_interval(n_class, n_here)
            town_share = _share(int(town_classes.get(cls, 0)), n_town)
            background_share = _share(int(background_classes.get(cls, 0)), n_background)
            rate = background_share if expected_at_comparison_rate else town_share
            expected = n_here * rate if not np.isnan(rate) else np.nan
            not_assessable = n_background == 0
            judged = bool(judge and not not_assessable and not np.isnan(expected) and expected >= minimum)
            row = {"grouping": grouping, "town": key.get("town", "|".join(towns)),
                   "place_type": key.get("place_type", ""), "site_id": key.get("site_id", ""),
                   "work_time_class": cls, "n_residents_assigned": 0 if here_assigned is None else len(here_assigned),
                   "n_residents_at_work": n_here, "n_residents_at_work_scaled": n_here * scale,
                   "n_residents_at_work_class": n_class, "n_residents_at_work_class_scaled": n_class * scale,
                   "share_class": _share(n_class, n_here), "ci95_low": low, "ci95_high": high,
                   "n_incommuters_at_work": n_outside, "n_incommuters_at_work_class": int(outside_classes.get(cls, 0)),
                   "n_incommuters_at_work_scaled": n_outside * scale,
                   "town_share_class": town_share, "expected_persons_class": expected,
                   "expected_rate": "comparison" if expected_at_comparison_rate else "town",
                   "comparison": comparison, "n_background_at_work": n_background,
                   "background_share_class": background_share,
                   "not_assessable": not_assessable, "judged": judged}
            for column in FLOOR_COLUMNS:
                value = np.nan
                if grouping == "site" and floors is not None and (key["site_id"], cls) in floors.index:
                    value = floors.loc[(key["site_id"], cls), column]
                row[_floor_name(column)] = value
            rows.append(row)

    # Towns and place types: against the town's ordinary places.
    assigned_groups = dict(tuple(assigned.groupby(["town", "place_type"])))
    here_groups = dict(tuple(placed.groupby(["town", "place_type"])))
    outside_groups = {} if outside is None else dict(tuple(outside.groupby(["town", "place_type"])))
    for town, place_type in sorted(set(assigned_groups) | set(here_groups)):
        here = here_groups.get((town, place_type), placed.iloc[0:0])
        town_frame = by_town.get(town, placed.iloc[0:0])
        is_shift_type = place_type in _place_fit.SHIFT_PLACE_TYPES
        add("town_place_type", {"town": town, "place_type": place_type}, here,
            assigned_groups.get((town, place_type)), outside_groups.get((town, place_type)), [town],
            town_frame[~town_frame["is_shift_place"]],
            COMPARE_TOWN if is_shift_type else COMPARE_NONE_ORDINARY_TYPE, MIN_EXPECTED_PERSONS_PLACE, is_shift_type)
    # Sites.
    site_here = dict(tuple(placed[placed["site_id"] != ""].groupby("site_id")))
    site_assigned = dict(tuple(assigned[assigned["site_id"] != ""].groupby("site_id")))
    site_outside = {} if outside is None else dict(tuple(outside[outside["site_id"] != ""].groupby("site_id")))
    sites = set(site_here) | set(site_assigned)
    if floors is not None:
        sites |= set(floors.index.get_level_values(0))
    for site in sorted(sites):
        here = site_here.get(site, placed.iloc[0:0])
        here_assigned = site_assigned.get(site)
        towns = sorted(set(here["town"]) | set(here_assigned["town"] if here_assigned is not None else []))
        shift = here[here["is_shift_place"]]
        ordinary = here[~here["is_shift_place"]]
        if not len(here):
            add("site", {"site_id": site}, here, here_assigned, site_outside.get(site), towns, placed.iloc[0:0],
                COMPARE_NONE_EMPTY, MIN_EXPECTED_PERSONS_SITE, False)
        elif len(shift) and len(ordinary):
            add("site", {"site_id": site}, here, here_assigned, site_outside.get(site), towns, ordinary,
                COMPARE_NONE_MIXED, MIN_EXPECTED_PERSONS_SITE, False)
            outside_site = site_outside.get(site)
            add("site_shift_buildings", {"site_id": site}, shift,
                None if here_assigned is None else here_assigned[here_assigned["is_shift_place"]],
                None if outside_site is None else outside_site[outside_site["is_shift_place"]], towns, ordinary,
                COMPARE_SITE_ORDINARY, MIN_EXPECTED_PERSONS_SITE, True, expected_at_comparison_rate=True)
        elif len(shift):
            town_frame = towns_frame(towns)
            background = town_frame[~town_frame["is_shift_place"] & (town_frame["site_id"] != site)]
            add("site", {"site_id": site}, here, here_assigned, site_outside.get(site), towns, background,
                COMPARE_TOWN_WITHOUT_SITE, MIN_EXPECTED_PERSONS_SITE, True)
        else:
            add("site", {"site_id": site}, here, here_assigned, site_outside.get(site), towns, placed.iloc[0:0],
                COMPARE_NONE_ORDINARY, MIN_EXPECTED_PERSONS_SITE, False)
    table = pd.DataFrame(rows)
    # The region's residents at work of each class by place type (where the shift days sit).
    distribution = []
    for place_type, group in sorted(placed.groupby("place_type")):
        for cls in SHIFT_CLASSES:
            n_class = int((group["work_time_class"] == cls).sum())
            distribution.append({"grouping": "place_type", "town": "", "place_type": place_type, "site_id": "",
                                 "work_time_class": cls, "n_residents_at_work": len(group),
                                 "n_residents_at_work_scaled": len(group) * scale,
                                 "n_residents_at_work_class": n_class, "n_residents_at_work_class_scaled": n_class * scale,
                                 "share_class": _share(n_class, len(group)),
                                 "share_of_class": _share(n_class, int((placed["work_time_class"] == cls).sum())),
                                 "comparison": COMPARE_NONE_DISTRIBUTION, "judged": False, "not_assessable": False})
    return pd.concat([table, pd.DataFrame(distribution)], ignore_index=True)


def diaries(steps: pd.DataFrame, persons: pd.DataFrame, at_work: pd.DataFrame, floor_sites) -> pd.DataFrame:
    """Per home district and class (reporting-day class, control's universe, day present) and per floor site and class
    (residents at work there): the persons, their distinct diaries (``control_acceptance.diary_keys`` of the sampled
    persons) and the effective number of diaries (``control_acceptance.effective_number`` over the persons per diary).
    Persons with a shift class keep the diary's times, so few diaries mean repeated arrival times. Persons without a
    diary key are left out (counted by :func:`counted_classes`)."""
    household, person, _ = _control_acceptance.diary_keys(persons.reset_index(drop=True))
    keys = pd.DataFrame({"person_id": persons["person_id"].to_numpy(), "h": household.to_numpy(),
                         "p": person.to_numpy()}).dropna()
    rows = []

    def summarise(grouping, ident, work_class, members):
        per_diary = members[["person_id"]].merge(keys, on="person_id").groupby(["h", "p"]).size()
        rows.append({"grouping": grouping, "id": ident, "work_time_class": work_class,
                     "n_persons": int(per_diary.sum()), "n_diaries": int(len(per_diary)),
                     "n_effective_diaries": _control_acceptance.effective_number(per_diary.to_numpy())})

    universe = steps[steps["in_control_universe"].astype(bool) & steps[COLUMN_DAY].isin(CLASSES)]
    for code in _srv_distance_targets.ZGB_KREISE:
        for work_class in CLASSES:
            summarise("home_district", code, work_class,
                      universe[(universe["home_ars5"] == code) & (universe[COLUMN_DAY] == work_class)])
    for site in sorted(floor_sites):
        for work_class in SHIFT_CLASSES:
            summarise("floor_site", site, work_class,
                      at_work[(at_work["site_id"] == site) & (at_work["work_time_class"] == work_class)])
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
    condition that the first-departure model changes no class (all bounds recorded in the as-built paragraph of
    ADR-0219 decision 11); one row per judged
    scope with ``point, scope, value, bound, unit, passed, note``. Points 5 to 8 always write at least one row; where
    nothing can be judged ``passed`` is empty and ``note`` starts with "not assessable: " and names why."""
    rows = []
    unit_retention = "share of persons counted in the class"
    if len(retention):
        mapping = retention[retention["step"] == "first_departure_model"].set_index("work_time_class")
        for cls in SHIFT_CLASSES:
            value = float(mapping.loc[cls, "share_kept_from_start"]) if cls in mapping.index else np.nan
            if np.isnan(value):
                rows.append(_row(POINT_RETENTION, cls, value, MIN_RETENTION_SHARE, unit_retention, None,
                                 NOT_ASSESSABLE + "nobody counted in the class"))
            else:
                rows.append(_row(POINT_RETENTION, cls, value, MIN_RETENTION_SHARE, unit_retention,
                                 bool(value >= MIN_RETENTION_SHARE - _BOUND_SLACK)))
    else:
        rows.append(_row(POINT_RETENTION, "all", np.nan, MIN_RETENTION_SHARE, unit_retention, None,
                         NOT_ASSESSABLE + "no retention table"))
    unit_places = "class share at the place against the share of its comparison (column comparison of places.csv)"
    judged = places[places["judged"].astype(bool)] if len(places) else places
    for _, place in judged.iterrows():
        scope = ("town:%s/%s:%s" % (place["town"], place["place_type"], place["work_time_class"])
                 if place["grouping"] == "town_place_type" else
                 "%s:%s:%s" % (place["grouping"], place["site_id"], place["work_time_class"]))
        rows.append(_row(POINT_PLACES, scope, float(place["share_class"]), float(place["background_share_class"]),
                         unit_places, bool(place["share_class"] > place["background_share_class"]),
                         place["comparison"]))
    if not len(judged):
        rows.append(_row(POINT_PLACES, "all", np.nan, np.nan, unit_places, None,
                         NOT_ASSESSABLE + "no place or site reaches its expected-persons threshold with a comparison"))
    unit_night = "share of night days with a place that start with the morning return"
    region = night_days[night_days["grouping"] == "region"] if len(night_days) else night_days
    if len(region):
        moved = int(region.iloc[0]["n_" + _night_return.MOVED])
        unplaced = int(region.iloc[0]["n_" + _night_return.NO_DEPARTURE_FITS])
        value = _share(moved, moved + unplaced)
        rows.append(_row(POINT_NIGHT, "region", value, MIN_MORNING_RETURN_SHARE, unit_night,
                         None if np.isnan(value) else bool(value >= MIN_MORNING_RETURN_SHARE - _BOUND_SLACK),
                         NOT_ASSESSABLE + "no night day with a place" if np.isnan(value) else ""))
    else:
        rows.append(_row(POINT_NIGHT, "region", np.nan, MIN_MORNING_RETURN_SHARE, unit_night, None,
                         NOT_ASSESSABLE + "the morning return is off"))
    unit_outside = "final share minus expected share (fraction); passed when |value| <= bound"
    outside = (from_outside[from_outside["judged"].astype(bool) & from_outside["work_time_class"].isin(
        ("early", "late"))] if len(from_outside) else from_outside)
    for _, row in outside.iterrows():
        value, bound = float(row["difference_final_minus_expected"]), float(row["bound"])
        rows.append(_row(POINT_OUTSIDE, "%s:%s" % (row["district"], row["work_time_class"]), value, bound,
                         unit_outside, bool(abs(value) <= bound + _BOUND_SLACK)))
    if not len(outside):
        why = ("no destination district with at least %d commuters from outside" % MIN_OUTSIDE_AGENTS
               if len(from_outside) else "the classes of the commuters from outside are off")
        rows.append(_row(POINT_OUTSIDE, "all", np.nan, np.nan, unit_outside, None, NOT_ASSESSABLE + why))
    if len(by_destination):
        for _, row in by_destination[by_destination["work_time_class"].isin(("early", "late"))].iterrows():
            share, low = float(row["share_model"]), float(row["ci95_low_srv"])
            scope = "%s:%s" % (row["group"], row["work_time_class"])
            unit = "model share against the lower end of the SrV interval"
            if np.isnan(share):
                rows.append(_row(POINT_CROSS_CHECK, scope, share, low, unit, None, NOT_ASSESSABLE +
                                 "no model resident of the surveyed districts works in the group"))
                continue
            flag = ("below_interval" if share < low else "above_interval" if share > float(row["ci95_high_srv"])
                    else "inside_interval")
            passed = bool(share >= low - _BOUND_SLACK) if row["group"] in CROSS_CHECK_JUDGED_GROUPS else None
            rows.append(_row(POINT_CROSS_CHECK, scope, share, low, unit, passed, flag))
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


def read_site_floors(directory: str) -> pd.DataFrame:
    table = _read_stage_csv(directory, EXCHANGE_SITE_FLOORS_NAME, KEY_SITE_FLOORS_ENABLED)
    _require(table, FLOOR_KEY_COLUMNS + FLOOR_COLUMNS, EXCHANGE_SITE_FLOORS_NAME)
    return table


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


def read_mid_wege(mid_dir, source: str, **leg_repairs) -> pd.DataFrame:
    """The MiD Wege the trip build reads (``mid.donor.load_mid_wege``); another donor source is refused, because the
    class as counted is defined on MiD legs only."""
    if source != DEFAULT_SOURCE:
        raise ValueError("%s %s=%r: the class as PopulationSim counted it is derived from the MiD Wege only"
                         % (_LOG_TAG, KEY_SOURCE, source))
    return _mid_donor.load_mid_wege(mid_dir, **leg_repairs)


# --------------------------------------------------------------------------- report

def _state(value) -> str:
    return "not available" if value is None else str(value)


TABLE_BASES = (
    ("class_by_step.csv", "one row per person; the class at each step, or the reason the day is gone"),
    ("retention.csv", "share_kept_from_start = persons counted in the class by PopulationSim and still in it after "
     "the step / those of them whose reporting day is not removed; share_kept_through_step = persons in the class "
     "right before the step and still in it after / those of them whose reporting day is not removed (a person "
     "without trip rows, n_lost_no_trips, is a loss for a shift class and kept for other)"),
    ("by_home.csv", "share_popsim = persons of the class as counted / persons of the control's universe on the home "
     "district (named in model_universe), beside the file-level target file_target_share (no meets_target: the "
     "control fit is judged against the solve's targets by scripts/evaluate_work_time_class_runs.py); "
     "share_reporting_day and share_srv = persons of the class / persons of the universe with a "
     "work-purpose trip on the reporting day (removed days are outside both, counted in n_day_gone_*); the region row "
     "is the surveyed districts on both sides"),
    ("by_destination.csv", "share_model = persons of the class / residents of the surveyed districts with a trip to "
     "the own workplace on the reporting day and a workplace in the group's districts; share_srv = the same base of "
     "SrV (corrected weight); exchange_* are counts with their own base (exchange_base)"),
    ("places.csv", "share_class = residents at work of the class / residents at work at the place; "
     "background_share_class over the persons of the comparison named in comparison; town_share_class over the "
     "residents at work in the town; share_of_class (place_type rows) = residents at work of the class at the place "
     "type / all residents at work of the class; commuters from outside and assigned residents are separate counts"),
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
    "The class as PopulationSim counted it is re-derived here from the executed donor diaries with the seed's own "
    "derivation; with the control off it is the class the control would have counted.",
    "Left out against the December plan: the school mix (judged on the PopulationSim runs by "
    "scripts/evaluate_work_time_class_runs.py).",
    "No control fit here (registered point 1): the solve rescales the file-level target per district part with the "
    "census employment level and counts on its own district geography, not the home district; "
    "scripts/evaluate_work_time_class_runs.py judges the fit on the PopulationSim run against the solve's targets. "
    "by_home.csv shows the file-level target beside the counted share for reading only.",
)


def summary_markdown(*, provenance: dict, retention_table: pd.DataFrame, acceptance: pd.DataFrame,
                     places: pd.DataFrame, notes: list) -> str:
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
              "| class | counted | base | kept from start | share | kept through the model | share |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for _, row in retention_table[retention_table["step"] == "first_departure_model"].iterrows():
        lines.append("| %s | %d | %d | %d | %.4f | %d | %.4f |" % (
            row["work_time_class"], row["n_counted"], row["n_counted_base"], row["n_kept_from_start"],
            row["share_kept_from_start"], row["n_kept_through_step"], row["share_kept_through_step"]))
    lines += ["", "## Where the shift days sit (residents at work, places.csv rows place_type)", "",
              "| class | place type | persons of the class | share of the class |", "| --- | --- | ---: | ---: |"]
    if len(places):
        for _, row in places[places["grouping"] == "place_type"].iterrows():
            lines.append("| %s | %s | %d | %.4f |" % (row["work_time_class"], row["place_type"],
                                                    row["n_residents_at_work_class"], row["share_of_class"]))
    lines += ["", "## Acceptance", "", "| point | scope | value | bound | passed | note |",
              "| --- | --- | ---: | ---: | --- | --- |"]
    for _, row in acceptance.iterrows():
        lines.append("| %s | %s | %s | %s | %s | %s |" % (row["point"], row["scope"], row["value"], row["bound"],
                                                       "" if row["passed"] is None else row["passed"], row["note"]))
    lines += ["", "## Numerators and denominators", ""] + ["- %s: %s" % pair for pair in TABLE_BASES]
    return "\n".join(lines) + "\n"


PLACES_HEADER = ("# places.csv: floor_* columns are the floors of exchange_site_floors.csv, an ASSUMPTION (national "
                 "sector shares applied to single sites; a floor is a minimum, not a count); the binomial interval "
                 "describes the sampling of synthetic persons only; *_scaled = raw count / sampling rate")


def write_json_report(path: str, payload: dict) -> str:
    """Write ``payload`` as strict JSON: a non-finite number (a share of an empty base) becomes null
    (``json_output.write_json``, ``allow_nan=False``), never a bare NaN another reader would reject."""
    return _json_output.write_json(path, payload)


def write_outputs(directory: str, tables: dict, summary: str, provenance: dict) -> None:
    os.makedirs(directory, exist_ok=True)
    for name, table in tables.items():
        with open(os.path.join(directory, name), "w", encoding="utf-8", newline="") as handle:
            if name == "places.csv":
                handle.write(PLACES_HEADER + "\n")
            table.to_csv(handle, index=False)
    write_json_report(os.path.join(directory, "provenance.json"), provenance)
    with open(os.path.join(directory, "summary.md"), "w", encoding="utf-8") as handle:
        handle.write(summary)


# --------------------------------------------------------------------------- stage

def execute(context):
    data_path, output_path = context.config("data_path"), context.config("output_path")
    out_dir = os.path.join(output_path, context.config(KEY_SUBDIR))
    sampling_rate = float(context.config("sampling_rate"))
    switches = {key: context.config(key) for key in SWITCH_KEYS}
    flags = {key: context.config(key) for key, _ in SEED_FLAG_KEYS}
    references = load_references(data_path)
    notes = []
    fallbacks = {}

    persons = context.stage(ENRICHED_STAGE)
    sampled = context.stage(SAMPLED_STAGE)
    trips = context.stage(TRIPS_STAGE)
    day_trips = context.stage(DAY_TRIPS_STAGE)
    districts = home_districts(context.stage(HOME_ZONES_STAGE))
    work = context.stage(WORKPLACES_STAGE)[0]
    places = context.stage(PLACES_STAGE)
    states = context.stage(STATE_STAGE)["states"] if switches[KEY_COMMUTE_DAY_STATE_ENABLED] else None
    absence = context.stage(ABSENCE_STAGE)["absence"] if switches[KEY_DAY_ABSENCE_ENABLED] else None

    wege = read_mid_wege(context.config(KEY_MID_DIR), context.config(KEY_SOURCE),
                         **_config_keys.mid_leg_repair_options(context))
    counted, counted_counts = counted_classes(
        sampled, wege, exclude_rbw_legs=flags[_config_keys.KEY_EXCLUDE_RBW_LEGS],
        drop_leading_arrive_home_leg=flags[_config_keys.KEY_DROP_LEADING_ARRIVE_HOME_LEG],
        time_imputation_mode=flags[_config_keys.KEY_TIME_IMPUTATION_MODE],
        mid_day_placement=flags[_config_keys.KEY_MID_DAY_PLACEMENT])
    del wege
    fallbacks.update(counted_counts)
    if str(switches[KEY_WORK_TIME_CLASS_CONTROL]).lower() != "on":
        notes.append("The work-time class control is off: class_popsim is the class the control would have counted "
                     "(the class of the executed donor diary), not a steered one.")

    steps = class_by_step(persons, counted, trips, day_trips, districts=districts, states=states, absence=absence)
    fallbacks["without_home_district"] = log_fallback("persons without a home district",
                                                      int(steps["home_ars5"].isna().sum()), len(steps))
    workplaces = workplaces_with_places(work, places)
    at_work, n_without_workplace = residents_at_work(steps, workplaces)
    n_own_trip = int(steps["own_workplace_trip_reporting_day"].sum())
    fallbacks["own_workplace_trip_without_workplace"] = log_fallback(
        "residents with a trip to the own workplace but no assigned workplace", n_without_workplace, n_own_trip)
    fallbacks["workplace_without_place"] = log_fallback("residents at work whose workplace has no place",
                                                        int((~at_work["has_place"]).sum()), len(at_work))
    fallbacks["destination_outside_region"] = log_fallback(
        "residents at work whose destination lies outside the region", int((~_in_region(at_work["town"])).sum()),
        len(at_work))

    site_floors = by_site = None
    if switches[KEY_EXCHANGE_ENABLED]:
        directory = context.path(EXCHANGE_STAGE)
        by_site = _read_stage_csv(directory, EXCHANGE_BY_SITE_NAME, KEY_EXCHANGE_ENABLED)
        if switches[KEY_SITE_FLOORS_ENABLED]:
            site_floors = read_site_floors(directory)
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
        if "employment_days" in frames:
            notes.append("from_outside.csv compares allocated shifts and candidate plans for the employment stock "
                         "before attendance selection. places.csv counts external workplace visitors after selection.")
    else:
        notes.append("The classes of the commuters from outside are off (or the cordon is): from_outside.csv is "
                     "empty and acceptance point 8 is not judged.")
    outside_at_work, outside_counts = incommuters_at_work(frames, places)
    fallbacks.update({"incommuters_" + key: value for key, value in outside_counts.items()})

    floor_sites = (set() if site_floors is None else
                   set(site_floors.loc[site_floors["grouping"] == FLOOR_GROUPING_SITE, "id"]))
    surveyed = surveyed_districts(references["srv_home"])
    tables = {
        "class_by_step.csv": steps,
        "retention.csv": retention(steps),
        "by_home.csv": compare_by_home(steps, references["target"], references["srv_home"], surveyed=surveyed),
        "by_destination.csv": compare_by_destination(steps, workplaces, references["srv_destination"],
                                                     surveyed=surveyed, towns=exchange_towns(site_floors, by_site)),
        "places.csv": place_table(at_work, workplaces, incommuters=outside_at_work, site_floors=site_floors,
                                  sampling_rate=sampling_rate),
        "diaries.csv": diaries(steps, sampled, at_work, floor_sites),
        "night_days.csv": night_days(outcomes, steps, workplaces),
        "from_outside.csv": from_outside(shift_report),
    }
    tables["acceptance.csv"] = evaluate_acceptance(
        retention=tables["retention.csv"], places=tables["places.csv"], night_days=tables["night_days.csv"],
        from_outside=tables["from_outside.csv"], by_destination=tables["by_destination.csv"], class_by_step=steps)

    report = {"n_persons": len(steps), "n_residents_at_work": len(at_work), "fallbacks": fallbacks,
              "warn_fallback_share": WARN_FALLBACK_SHARE}
    write_json_report(os.path.join(str(context.path()), REPORT_NAME), report)

    provenance = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                  "pipeline_commit": run_provenance.git_commit(_REPO_ROOT),
                  "switches": switches,
                  "parameters": {"output_subdir": context.config(KEY_SUBDIR), "sampling_rate": sampling_rate,
                                 "min_age_years": MIN_AGE_YEARS, "surveyed_districts": surveyed,
                                 "seed_flags": flags},
                  # Relative to data_path: no local path in anything the stage writes.
                  "inputs": {name: os.path.relpath(path, str(data_path)).replace(os.sep, "/")
                             for name, path in references["paths"].items()},
                  "input_digests": reference_digests(data_path),
                  "counts": report}
    summary = summary_markdown(provenance=provenance, retention_table=tables["retention.csv"],
                               acceptance=tables["acceptance.csv"], places=tables["places.csv"], notes=notes)
    write_outputs(out_dir, tables, summary, provenance)
    passed = tables["acceptance.csv"]["passed"]
    n_failed = int(sum(1 for value in passed if value is not None and not pd.isna(value) and not bool(value)))
    LOGGER.info("%s wrote %d tables to %s; acceptance rows %d, failed %d", _LOG_TAG, len(tables), out_dir,
                len(passed), n_failed)
    return {name.replace(".csv", ""): table for name, table in tables.items()}
