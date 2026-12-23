"""synpp stage: the reporting-day ``commute_day_state`` draw (ADR-0104, issue #244, Phase B Task 4).

Wires the pure modules of this package into the pipeline; every rule lives in them and is
documented there, never re-stated here:

* :func:`braunschweig.synthesis.commute_day.state.donor_distance_class_from_trips` -- the DONOR's
  commute-distance class, from the person's own pre-assignment trips (ADR-0104 Amendment 1: the
  donor's first valid work-trip length is the PRIMARY source; ``P_ARB_ENTF`` is a
  home-office-module question and is a cross-check only, never merged in here).
* :func:`braunschweig.synthesis.commute_day.state.assigned_distance_class` -- the ASSIGNED class,
  from the synthesised home/workplace geometry.
* :func:`braunschweig.synthesis.commute_day.state.draw_states` -- the seeded state draw.
* :func:`braunschweig.synthesis.commute_day.matching.match_home_office_donors` -- the donor for
  every person drawn to ``home``. Its ruling-R7 hard criterion needs ``has_education_location``
  per person, which this stage derives from the EDUCATION half of
  ``synthesis.population.spatial.primary.locations`` (see :func:`_persons_home_frame`).

Universe: every person with an assigned WORK location (the work half of
``synthesis.population.spatial.primary.locations``). A worker drawn to ``home`` for whom the
matching finds no donor at any coarsening level is DOWNGRADED to ``at_workplace`` with
``reason = "home_not_replaceable"`` -- ADR-0104's documented default -- and counted; above
``commute_day_max_not_replaceable_share`` of the ``home`` cohort the stage RAISES instead, because
a donor pool that cannot serve most of the cohort makes the drawn state shares meaningless rather
than merely sparse (CLAUDE.md "Fallback transparency").

Far no-travel rule (``commute_day_far_no_travel_enabled``, issue #357): nobody whose assigned workplace lies beyond
the far threshold travels there on the reporting day. These persons take no part in the home-office quota. Those at
home get a donor of their own, from the donors whose day has no ``work`` leg, because the model sends every ``work``
leg, a business trip included, to the assigned workplace. Without such a donor they become ``absent``
(``far_absent_no_donor``), never ``at_workplace``; see :func:`_settle_far_home_days` for the limits of that fallback.

Output: ``{"states": DataFrame, "diagnostics": dict}``. ``states`` carries EXACTLY one row per
worker (asserted) -- including the workers whose household has no home geometry, whom
``state.assigned_distance_class`` drops and who are recorded as ``at_workplace`` with
``reason = "no_home_geometry"`` rather than left out of the frame; columns are
:data:`STATE_COLUMNS`; see :func:`execute` for the diagnostics keys. With
``commute_day_state_enabled`` FALSE every worker gets ``at_workplace`` /
``reason = "disabled"`` and the diagnostics are ``{"enabled": False}``, so the stage stays
readable by its consumers without a branch of their own.
"""
from __future__ import annotations

import json
import logging
import os

import numpy as np
import pandas as pd

from braunschweig import constants as _constants
from braunschweig import synpp_tokens
from braunschweig.calibration import commute_day_state_reference as _state_reference
from braunschweig.popsim import chain_matching as _chain_matching
from braunschweig.popsim import overnight_open_end as _overnight_open_end
from braunschweig.popsim.mid import csv_format as _mid_csv_format
from braunschweig.synthesis import escort_duty as _escort_duty
from braunschweig.calibration.commute_day_state_reference import MID_CHILD_MAX_AGE
from braunschweig.calibration.commute_day_state_reference import load_workday_location_table
from braunschweig.constants import ROUTED_DETOUR_FACTOR
from braunschweig.popsim.chain_matching import derive_age_class
from braunschweig.synthesis.commute_day import matching as _matching
from braunschweig.synthesis.commute_day import home_targets as _home_targets
from braunschweig.synthesis.commute_day import state as _state
from braunschweig.synthesis.commute_day.matching import match_home_office_donors
from braunschweig.synthesis.commute_day.state import (
    COMMUTE_DAY_SEED_OFFSET,
    KEY_FAR_NO_TRAVEL,
    REASON_FAR_ABSENT_NO_DONOR,
    REASON_FAR_HOME_CHILD,
    WORK_FOLLOWING_PURPOSE,
    assigned_distance_class,
    configure_far_no_travel,
    donor_distance_class_from_trips,
    draw_states,
    far_no_travel_absent_share,
    is_far_commute,
)
from braunschweig.synthesis.day_absence import absence as _absence

logger = logging.getLogger(__name__)

_LOG_TAG = "[commute day state]"

#: Pure modules whose sources this stage's cache token must cover (see :func:`validate`); the
#: donor pool's own rules are covered by ``home_office_donors_stage``'s token, which this stage
#: consumes as an input.
# _state_reference owns the workday-location reference table and MID_CHILD_MAX_AGE;
# _constants owns ROUTED_DETOUR_FACTOR, with which this stage converts assigned commute
# distances; _chain_matching owns derive_age_class, the binning the donor match relies on.
# All three were module-level imports outside the token (#327 helper-hash re-audit).
# _escort_duty owns the escort-leg definition this stage's escort protection reads (#425).
# _overnight_open_end / _mid_csv_format: reached through trips_stage's open-day-end decision
# (issue #694); this stage runs that code, so an edit to either must rebuild its cache.
# _absence owns the child rule the far home days without a donor are checked against (#357).
_HELPER_MODULES = (_state, _matching, _home_targets, _state_reference, _constants, _chain_matching, _escort_duty,
                   _overnight_open_end, _mid_csv_format, _absence)

#: Hashed by dotted NAME: the rest of this stage's import closure, i.e. the modules its helpers
#: import, whose code this stage runs without importing it itself. The gate in
#: tests/test_audit_synpp_helper_hash.py keeps this list complete (ADR-0136).
_DEFERRED_HELPER_MODULE_NAMES = (
    # Weekend diary matching reuses the RegioStaR-2 mapping.
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.popsim.stratum",
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.diary_facts",
    "braunschweig.popsim.diary_plan_match",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.time_imputation",
    # time_imputation reads the MiD next-day rule (mid_next_day_offsets) from work_time_classes (issue #709).
    "braunschweig.calibration.work_time_classes",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.synthesis.commute_day.donor_pool",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
    # Declared stages this stage runs as libraries, and their imports (ADR-0194): the DAG edge covers their
    # output, not this code. ``popsim.trips_stage`` is the declared stage whose trip build the donor pool
    # reuses; the rest is the import closure the audit reports behind it.
    "braunschweig.popsim.trips_stage",
    "braunschweig.calibration.reported_time_precision",
    "braunschweig.calibration.srv_departure_times",
    "braunschweig.calibration.srv_distance_targets",
    "braunschweig.calibration.srv_plan_structure",
    "braunschweig.gravity.friction",
    # day_absence.absence reads the SrV absence bands and age bounds from srv_absence (#357).
    "braunschweig.calibration.srv_absence",
    "braunschweig.popsim.departure_time_model",
    "braunschweig.popsim.sources",
    "braunschweig.popsim.sources.base",
    "braunschweig.popsim.stage.config_keys",
    "braunschweig.popsim.unused_mid_wege_columns",
    "braunschweig.population.methods",
    "braunschweig.resources",
)

# --------------------------------------------------------------------------- config keys

KEY_ENABLED = "commute_day_state_enabled"
KEY_HOME_TARGETS = "commute_day_shift_home_targets_enabled"
KEY_HOME_HABITS = "commute_day_home_habits_enabled"
KEY_SINGLE_NO = "commute_day_deprioritise_single_no"
KEY_DAY_PROFILE = "commute_day_prefer_day_profile"
KEY_HABITS_WARN = "commute_day_home_habits_warn_share"
KEY_OUTSIDE_HABITS_WARN = "commute_day_home_habits_outside_warn_share"
PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
ABSENCE_STAGE = "braunschweig.synthesis.day_absence.absence_stage"
MID_DIR = "braunschweig.population.popsim.mid_dir"
DEFAULT_ENABLED = True
#: Assigned distance (km) above which a not-kept worker may become ``absent`` (a weekly/far
#: commuter who is simply not in the region on the reporting day) instead of ``home``.
KEY_FAR_THRESHOLD_KM = "commute_day_far_threshold_km"
DEFAULT_FAR_THRESHOLD_KM = 200.0
#: Share (0..1) of not-kept FAR workers that become ``absent`` rather than ``home``.
KEY_ABSENT_SHARE_FAR = "commute_day_absent_share_far"
DEFAULT_ABSENT_SHARE_FAR = 1.0
#: Above this share of the ``home`` cohort without any donor the stage raises (see the module
#: docstring).
KEY_MAX_NOT_REPLACEABLE_SHARE = "commute_day_max_not_replaceable_share"
DEFAULT_MAX_NOT_REPLACEABLE_SHARE = 0.5
#: Euclidean -> routed conversion for the ASSIGNED commute distance. Same key and default as
#: ``braunschweig.analysis.synthesis.work_participation_by_kreis`` (the Phase A measurement), so
#: the measured and the modelled assigned classes are built from the identical convention.
KEY_DETOUR = "cds_detour_factor"
DEFAULT_DETOUR_FACTOR = ROUTED_DETOUR_FACTOR

#: Subdirectory of ``data_path`` holding the committed MiD reference tables.
MID_REFERENCE_SUBDIR = ("braunschweig", "mid")

#: eqasim trip purpose marking an escort leg (issue #201); a person with such a leg on their own
#: pre-assignment day evidences presence at home and may become ``home`` but never ``absent``
#: (ADR-0104 Assumption 4). Re-exported from :mod:`braunschweig.synthesis.escort_duty` (issue
#: #425), which owns the definition; kept as a module attribute because callers and tests refer
#: to ``state_stage.ESCORT_PURPOSE``.
ESCORT_PURPOSE = _escort_duty.ESCORT_PURPOSE

#: Columns of the ``states`` frame this stage returns.
STATE_COLUMNS = ("person_id", "commute_day_state", "p_keep", "redraw_eligible", "reason",
                 "donor_id", "coarsening_level", "assigned_distance_class",
                 "donor_distance_class", "distance_km")

#: ``reason`` value of a ``home`` worker downgraded to ``at_workplace`` because the donor pool
#: held no replaceable day for them.
REASON_NOT_REPLACEABLE = "home_not_replaceable"
#: ``reason`` value of a worker the draw never saw because their household carries no home
#: geometry (``state.assigned_distance_class`` drops those; see :func:`execute`).
REASON_NO_HOME_GEOMETRY = "no_home_geometry"
#: ``reason`` value on the OFF path.
REASON_DISABLED = "disabled"

#: Offset on ``random_seed`` for the donor draw of the far home persons (far no-travel rule), a stream of its own,
#: so their number does not shift the donors of everybody else.
FAR_HOME_SEED_OFFSET = 7919
#: Above this share (0 to 1) of the far home persons without a donor the stage raises: they all become absent, on top
#: of the absent share of the rule, so more than a few would change that share. The default is an ASSUMPTION.
KEY_MAX_FAR_WITHOUT_DONOR = "commute_day_far_no_travel_max_without_donor_share"
DEFAULT_MAX_FAR_WITHOUT_DONOR = 0.02
#: Above this share (0 to 1) of the workers without a measurable commute distance the stage raises: the rule does not
#: cover them, so a broken join of the homes would let far persons travel unseen. The default is an ASSUMPTION.
KEY_MAX_UNKNOWN_DISTANCE = "commute_day_far_no_travel_max_unknown_distance_share"
DEFAULT_MAX_UNKNOWN_DISTANCE = 0.01
#: Counts of the far no-travel rule in the stage folder; written with the rule on only.
REPORT_NAME = "state_stage_report.json"

#: Below this share of workers whose DONOR class came from the primary source (a work-trip
#: length, ADR-0104 Amendment 1) the stage warns: a majority without a donor class means most
#: workers can never be re-drawn at all, which is a broken join far more often than a real
#: property of the population.
WARN_PRIMARY_DONOR_SOURCE_SHARE = 0.5


def validate(context):
    """synpp validation token: structured token over the pure helper modules' sources.

    synpp hashes only THIS module's source, so an edit to a helper module it imports would
    otherwise leave the cached stage output in place although the rules that produced it
    changed. The token folds those sources in, so a helper edit devalidates the stage exactly
    like an edit here (same mechanism as
    ``braunschweig.synthesis.locations.secondary_chainsolvers.validate``).

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it).
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    if context is not None and context.config(KEY_HOME_TARGETS) and context.config(KEY_ENABLED):
        token["home_quota_persons"] = synpp_tokens.file_sha256(
            os.path.join(context.config(MID_DIR), _mid_csv_format.MID_PERSONS_FILE))
        token["home_quota_reference"] = synpp_tokens.text_file_sha256(os.path.join(
            context.config("data_path"), *MID_REFERENCE_SUBDIR, _state_reference.WORKDAY_LOCATION_TABLE))
    return token


def configure(context):
    context.stage("synthesis.population.trips")
    context.stage("synthesis.population.enriched")
    context.stage("synthesis.population.spatial.home.locations")
    context.stage("synthesis.population.spatial.primary.locations")
    context.stage("braunschweig.synthesis.commute_day.home_office_donors_stage")
    context.config("random_seed")
    context.config(KEY_ENABLED, DEFAULT_ENABLED)
    fit_home = context.config(KEY_HOME_TARGETS, False)
    if fit_home and context.config(KEY_ENABLED):
        context.config(KEY_DAY_PROFILE, True)
        if context.config(KEY_HOME_HABITS, True):
            context.config(KEY_SINGLE_NO, True)
            # Only the warning level changes. The counts and allocation stay the same.
            limits = {
                KEY_HABITS_WARN: context.config(KEY_HABITS_WARN, 0.5, volatile=True),
                KEY_OUTSIDE_HABITS_WARN: context.config(KEY_OUTSIDE_HABITS_WARN, 0.99, volatile=True),
            }
            for key, limit in limits.items():
                if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 <= limit <= 1:
                    raise ValueError(f"{key} must be a fraction in [0, 1]")
        context.stage(PLACES_STAGE)
        context.stage(ABSENCE_STAGE)
        context.config(MID_DIR)
    configure_far_no_travel(context)
    if context.config(KEY_FAR_NO_TRAVEL, False):
        for key, default in ((KEY_MAX_FAR_WITHOUT_DONOR, DEFAULT_MAX_FAR_WITHOUT_DONOR),
                             (KEY_MAX_UNKNOWN_DISTANCE, DEFAULT_MAX_UNKNOWN_DISTANCE)):
            limit = context.config(key, default)
            # A limit of 1 would never raise; it is a percentage typed as a share.
            if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 <= limit < 1:
                raise ValueError(f"{key} must be a share from 0 to below 1, got {limit!r}")
    context.config(KEY_FAR_THRESHOLD_KM, DEFAULT_FAR_THRESHOLD_KM)
    context.config(KEY_ABSENT_SHARE_FAR, DEFAULT_ABSENT_SHARE_FAR)
    context.config(KEY_MAX_NOT_REPLACEABLE_SHARE, DEFAULT_MAX_NOT_REPLACEABLE_SHARE)
    context.config(KEY_DETOUR, DEFAULT_DETOUR_FACTOR)
    context.config("data_path")


def _require_columns(frame, columns, what):
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"{what} is missing the required column(s) {missing} "
                         f"(present: {sorted(frame.columns)[:20]})")


def _escort_person_ids(trips, donors):
    """Person ids with an escort leg on their own pre-assignment reporting day, plus this stage's
    own donor-pool guard.

    The RULE itself lives once, in :func:`braunschweig.synthesis.escort_duty.escort_person_ids`
    (both trip ends: the escorting person's outbound leg ARRIVES at the escort activity, the
    return leg DEPARTS from it, and either is evidence of the duty -- ADR-0104 Assumption 4). It
    was duplicated here and in ``plan_replacement`` until issue #425; the shared module is folded
    into this stage's cache token (:data:`_HELPER_MODULES`), so an edit to the definition
    devalidates this stage exactly as an inline copy would have.

    What stays here is the guard that is specific to THIS stage: a share of ZERO alongside a donor
    pool that DOES carry escorting donors is warned about, because ``has_active_escort`` is a HARD
    matching criterion -- in that situation every escorting donor is excluded for every person,
    which is what an ``escort_purpose: false`` run looks like (no leg ever carries the ``escort``
    purpose), not a population that genuinely escorts nobody.
    """
    escort_persons = _escort_duty.escort_person_ids(trips)
    n_escorting_donors = (int(donors["has_active_escort"].sum())
                          if "has_active_escort" in donors.columns else 0)
    if not escort_persons and n_escorting_donors > 0:
        logger.warning(
            "%s NO person carries an %r leg, yet %d donors in the pool do. has_active_escort is a "
            "HARD matching criterion, so those donors can never be matched to anyone -- this "
            "almost always means escort_purpose is OFF for the synthetic trips while the donor "
            "pool was built with it ON.", _LOG_TAG, ESCORT_PURPOSE, n_escorting_donors)
    return escort_persons


def _households_with_children(persons):
    """Household ids with at least one member aged ``<= MID_CHILD_MAX_AGE``.

    The same child-age bound the DONOR side uses (``donor_pool.donor_attributes`` reads
    ``MID_CHILD_MAX_AGE`` from the reference module), so the matching criterion means the same
    thing on both sides.
    """
    _require_columns(persons, ("household_id", "age"), "the enriched persons frame")
    is_child = pd.to_numeric(persons["age"], errors="coerce") <= MID_CHILD_MAX_AGE
    return set(persons.loc[is_child, "household_id"])


def _persons_home_frame(person_ids, workers, persons, escort_persons, education_person_ids):
    """Attribute frame for :func:`match_home_office_donors`, one row per ``home`` worker.

    Built from the enriched population so every criterion is the model's own attribute, never a
    guess: ``sex`` and ``age`` verbatim, ``age_class`` via
    :func:`braunschweig.popsim.chain_matching.derive_age_class` (the identical binning the donor
    side uses), ``household_size`` UNBINNED (the matching module bins both sides itself, ruling
    R1), ``has_car`` from ``number_of_cars > 0`` -- a missing/negative/non-numeric
    ``number_of_cars`` resolves to ``has_car = NaN`` ("unresolved"), never silently to ``False``
    (counted as ``n_car_unresolved``, logged; mirrors ``donor_pool.donor_attributes``'
    ``has_car`` / ``H_ANZAUTO`` treatment) -- ``has_children_u14`` from the ages of the
    person's own household members, ``has_active_escort`` from the person's own trips,
    ``has_education_location`` from ``education_person_ids`` (the person ids of the EDUCATION half
    of ``synthesis.population.spatial.primary.locations``; ruling R7 -- a person who has no
    education location cannot anchor a transplanted education activity), and ``has_license`` ONLY
    when the enriched frame carries it (the MiD donor pool does not, so the matching module then
    skips that soft criterion rather than inventing a value).
    """
    _require_columns(persons, ("person_id", "household_id", "sex", "age", "household_size",
                               "number_of_cars"), "the enriched persons frame")
    households_with_children = _households_with_children(persons)

    columns = ["person_id", "household_id", "sex", "age", "household_size", "number_of_cars"]
    if "has_license" in persons.columns:
        columns.append("has_license")
    frame = persons.loc[persons["person_id"].isin(person_ids), columns].copy()
    frame["age_class"] = derive_age_class(frame["age"].to_numpy())

    # ``number_of_cars`` missing/negative/non-numeric must resolve to has_car = NaN
    # ("unresolved"), never to False via a bare `> 0` (NaN > 0 is False in pandas, which would
    # silently read an unresolved value as a confirmed non-owner). has_car gates a HARD
    # criterion in match_home_office_donors, so the restrictive NaN reading is what that
    # criterion needs (mirrors donor_pool.donor_attributes' has_car / H_ANZAUTO treatment).
    number_of_cars = pd.to_numeric(frame["number_of_cars"], errors="coerce")
    car_value_unresolved = number_of_cars.isna() | (number_of_cars < 0)
    n_car_unresolved = int(car_value_unresolved.sum())
    if n_car_unresolved > 0:
        logger.warning(
            "%s cars: %d/%d 'home' persons have a missing/negative/non-numeric number_of_cars; "
            "has_car is NaN for them (never silently defaulted to False via > 0) -- check the "
            "enriched persons frame's number_of_cars column.", _LOG_TAG, n_car_unresolved,
            len(frame))
    frame["has_car"] = np.where(car_value_unresolved, np.nan, number_of_cars.gt(0))
    frame["has_children_u14"] = frame["household_id"].isin(households_with_children)
    frame["has_active_escort"] = frame["person_id"].isin(escort_persons)
    frame["has_education_location"] = frame["person_id"].isin(education_person_ids)
    frame = frame.merge(workers[["person_id", "assigned_distance_class"]], on="person_id",
                        how="left")

    if len(frame) != len(person_ids):
        requested = set(person_ids)
        absent = sorted(requested - set(frame["person_id"]))
        duplicated = sorted(frame.loc[frame["person_id"].duplicated(), "person_id"].unique())
        raise RuntimeError(
            f"{_LOG_TAG} the enriched population must carry EXACTLY one row per worker drawn to "
            f"'home', but {len(frame)} row(s) were found for {len(person_ids)} person(s): "
            f"missing {absent[:20]}, duplicated {duplicated[:20]}. Check the person_id join "
            "between the work locations and synthesis.population.enriched.")
    return frame


def _donor_source_by_assigned_class(workers):
    """Per-assigned-class rate at which the PRIMARY donor-distance source was available.

    ADR-0104 Amendment 1 duty: the donor class comes from the donor's own work-trip length, which
    a donor who worked at home or did not work that day simply does not have. That residual must
    be reported per class, never passed over silently -- a worker without a donor class is never
    re-drawn at all (``keep_probability`` returns 1.0), so an unnoticed collapse of this rate
    would silently disable the model for part of the population.

    Returns a dict, assigned class (``"unknown"`` for a missing class) ->
    ``{"n_workers", "n_donor_from_trip_length", "n_donor_missing", "share_primary"}``.
    """
    assigned = workers["assigned_distance_class"]
    # An assigned class of None/NaN is keyed as the literal "unknown" (never a null key, which
    # would neither survive a groupby nor serialise to JSON) -- the same convention
    # ``state.draw_states`` uses for its own ``by_assigned_class`` diagnostics.
    class_key = assigned.astype(object).where(assigned.notna(), "unknown")
    grouped = (workers["donor_distance_class"].notna()
               .groupby(class_key.rename("assigned_distance_class"))
               .agg(["size", "sum"]))
    return {
        str(label): {
            "n_workers": int(row["size"]),
            "n_donor_from_trip_length": int(row["sum"]),
            "n_donor_missing": int(row["size"]) - int(row["sum"]),
            "share_primary": int(row["sum"]) / max(int(row["size"]), 1),
        }
        for label, row in grouped.iterrows()
    }


def _placeholder_states(worker_ids, reason):
    """States rows for workers the draw never saw: ``at_workplace`` with the given ``reason``.

    Two callers: the OFF path (``reason = "disabled"``, every worker) and the workers dropped by
    ``state.assigned_distance_class`` for want of a home geometry
    (``reason = "no_home_geometry"``), who must still appear in the output -- a consumer joining
    on ``person_id`` would otherwise silently find no ``commute_day_state`` for them.
    """
    return pd.DataFrame({
        "person_id": np.asarray(worker_ids),
        "commute_day_state": "at_workplace",
        "p_keep": 1.0,
        "redraw_eligible": False,
        "reason": reason,
        "donor_id": np.nan,
        "coarsening_level": np.nan,
        "assigned_distance_class": None,
        "donor_distance_class": None,
        "distance_km": np.nan,
    })[list(STATE_COLUMNS)]


def _match_far_home_days(persons_home, donors, donor_trips, random_seed, donor_restrictions):
    """Donors for the far home persons, only from donors whose day has no ``work`` leg on either trip end.

    ``has_work_leg`` is the donor pool's own statement about its built chains; the check against ``donor_trips``
    afterwards stops the run if the two ever disagree, because such a day would send the person to the far workplace.
    MiD top-codes the usual distance at 200 km, so its donors end in the class ``100_200``. For this matching both top
    classes are one, as in the keep table (``state._GT200_TABLE_LABEL``); otherwise no far person has a donor of the
    own class and all of them fall to the level that ignores sex, age and household size.
    """
    _require_columns(donors, ("has_work_leg",), "the donor attributes frame")
    top_class = {"gt200": _state._GT200_TABLE_LABEL}
    without_work = donors.loc[~donors["has_work_leg"].fillna(True).astype(bool)].replace({"distance_class": top_class})
    persons_home = persons_home.replace({"assigned_distance_class": top_class})
    logger.info("%s far no-travel rule: %d/%d donors have a day without a work leg", _LOG_TAG, len(without_work),
                len(donors))
    matches, diagnostics = match_home_office_donors(
        persons_home, without_work, np.random.RandomState(random_seed + FAR_HOME_SEED_OFFSET), **donor_restrictions)
    has_work_end = (donor_trips["preceding_purpose"].eq(WORK_FOLLOWING_PURPOSE)
                    | donor_trips["following_purpose"].eq(WORK_FOLLOWING_PURPOSE))
    if matches["donor_id"].isin(donor_trips.loc[has_work_end, "donor_id"]).any():
        raise RuntimeError("A home-office day with a work leg was given to a person beyond the far threshold")
    return matches, diagnostics


def _settle_far_home_days(states, far_person_ids, released_ids, escort_persons, persons, absence, max_without_donor):
    """Make the far home persons without a donor absent; returns ``(states, number of them)``.

    Everybody else falls back to ``at_workplace`` without a donor (:data:`REASON_NOT_REPLACEABLE`); a far person must
    not travel. The fallback raises where the rule keeps a person at home: a released guardian, a person with escort
    duty, or an adult whose absence would leave a child alone after all (the day-absence stage has settled that
    question before this absence exists). It also raises above the share
    ``max_without_donor`` (:data:`KEY_MAX_FAR_WITHOUT_DONOR`).
    """
    far_home = states["person_id"].isin(far_person_ids) & states["commute_day_state"].eq("home")
    without_donor = far_home & states["donor_id"].isna()
    n_home, n_without = int(far_home.sum()), int(without_donor.sum())
    share = n_without / max(n_home, 1)
    logger.log(logging.WARNING if n_without else logging.INFO,
               "%s far no-travel rule: donor found for %d/%d far home persons (%.2f%%), %d (%.2f%%) without a donor "
               "become absent", _LOG_TAG, n_home - n_without, n_home, 100.0 * (n_home - n_without) / max(n_home, 1),
               n_without, 100.0 * share)
    if not n_without:
        return states, 0

    ids = states.loc[without_donor, "person_id"]
    generally_absent = _absence.absent_person_ids(absence)
    kept_home = ids[(ids.isin(released_ids) | ids.isin(escort_persons)) & ~ids.isin(generally_absent)]
    away = states.loc[states["commute_day_state"].eq("absent") | without_donor, "person_id"]
    lonely = _absence.release_far_guardians(persons, absence, away)
    if len(kept_home) or lonely:
        raise RuntimeError(
            f"{_LOG_TAG} {n_without} far home persons have no donor without a work leg and would become absent, but "
            f"{len(kept_home)} of them (released for a child, or with escort duty) must stay at home and "
            f"{len(lonely)} household(s) would leave a child without a present adult. Check the donor pool for the "
            "hard matching criteria (has_active_escort, has_children_u14, has_car, education leg).")
    if share > max_without_donor:
        raise RuntimeError(
            f"{_LOG_TAG} {n_without}/{n_home} far home persons ({100.0 * share:.1f}%) are left without a home-office "
            f"day, above {KEY_MAX_FAR_WITHOUT_DONOR} = {max_without_donor:.3f}; the absent share of the far no-travel rule "
            "would then follow the gaps of the donor pool.")
    states = states.copy()
    states.loc[without_donor, "commute_day_state"] = "absent"
    states.loc[without_donor, "reason"] = REASON_FAR_ABSENT_NO_DONOR
    return states, n_without


def execute(context):
    """Draw the reporting-day state of every worker.

    Diagnostics keys: ``enabled``; every key of
    :func:`braunschweig.synthesis.commute_day.state.draw_states` (``n_workers``,
    ``n_redraw_eligible``, ``n_donor_class_missing``, ``n_at_workplace``, ``n_home``,
    ``n_absent``, ``n_escort_protected``, ``by_assigned_class``); the matching diagnostics under
    ``matching`` (see :func:`braunschweig.synthesis.commute_day.matching.match_home_office_donors`);
    ``n_home_drawn`` / ``n_home_matched`` / ``n_home_not_replaceable`` /
    ``share_home_not_replaceable`` (the downgrade, see the module docstring);
    ``n_workers_without_home_geometry`` (workers the draw never saw, see below -- ``n_workers``
    counts only the DRAWN workers, so the two together are the full universe);
    ``donor_source_by_assigned_class`` (ADR-0104 Amendment 1, see
    :func:`_donor_source_by_assigned_class`); ``share_donor_source_primary`` (the same rate over
    all workers); and ``final_state_counts`` (state counts AFTER the downgrade -- the drawn counts
    in ``n_at_workplace`` / ``n_home`` / ``n_absent`` are the draw's own, before it).

    With the far no-travel rule ``far_no_travel`` holds the FINAL counts of the persons beyond the threshold:
    ``persons`` = ``absent`` + ``home``, ``escort_protected`` and ``released_for_child`` (kept at home by the rule),
    ``no_donor`` (absent for want of a donor), ``at_protected_shift`` (a far person with a planned shift at a shift
    place, for whom this rule wins over the shift protection), ``distance_unknown`` (workers outside the rule because
    their commute cannot be measured; not part of ``persons``) and their own ``matching`` diagnostics. The same block is
    written to :data:`REPORT_NAME` in the stage folder. ``matching``,
    ``home_office_by_distance`` and the quota counts then describe everybody else.
    """
    df_trips = context.stage("synthesis.population.trips")
    df_persons = context.stage("synthesis.population.enriched")
    df_home = context.stage("synthesis.population.spatial.home.locations")
    df_work, df_education = context.stage("synthesis.population.spatial.primary.locations")
    donor_attributes, donor_trips, _donor_diagnostics = context.stage(
        "braunschweig.synthesis.commute_day.home_office_donors_stage")

    _require_columns(df_work, ("person_id",), "the primary work locations frame")
    worker_ids = df_work["person_id"].to_numpy()

    if not bool(context.config(KEY_ENABLED)):
        logger.info("%s %s is false -- every one of the %d workers stays at_workplace.",
                    _LOG_TAG, KEY_ENABLED, len(worker_ids))
        return {"states": _placeholder_states(worker_ids, REASON_DISABLED),
                "diagnostics": {"enabled": False}}

    detour_factor = float(context.config(KEY_DETOUR))
    far_threshold_km = float(context.config(KEY_FAR_THRESHOLD_KM))
    absent_share_far = float(context.config(KEY_ABSENT_SHARE_FAR))
    far_no_travel_share = far_no_travel_absent_share(context)
    far_rule = far_no_travel_share is not None
    max_not_replaceable_share = float(context.config(KEY_MAX_NOT_REPLACEABLE_SHARE))
    random_seed = int(context.config("random_seed"))
    data_path = context.config("data_path")
    logger.info(
        "%s parameters: detour_factor=%.3f, far_threshold_km=%.1f, absent_share_far=%.3f, "
        "max_not_replaceable_share=%.3f, random_seed=%d (+%d offset)", _LOG_TAG, detour_factor,
        far_threshold_km, absent_share_far, max_not_replaceable_share, random_seed,
        COMMUTE_DAY_SEED_OFFSET)
    if far_rule:
        logger.info("%s far no-travel rule: nobody beyond %.1f km travels, absent share %.3f (absent_share_far is "
                    "unused)", _LOG_TAG, far_threshold_km, far_no_travel_share)

    table = load_workday_location_table(os.path.join(str(data_path), *MID_REFERENCE_SUBDIR))
    escort_persons = _escort_person_ids(df_trips, donor_attributes)

    donor_classes = donor_distance_class_from_trips(df_trips)
    assigned = assigned_distance_class(df_work, df_home,
                                       df_persons[["person_id", "household_id"]], detour_factor)
    workers = assigned.merge(donor_classes[["person_id", "donor_distance_class"]],
                             on="person_id", how="left")

    # state.assigned_distance_class DROPS workers whose household has no home geometry (it
    # cannot measure their commute), so the draw below never sees them. They still get a states
    # row -- at_workplace, reason "no_home_geometry" -- because a consumer joining on person_id
    # would otherwise find no commute_day_state for them at all and silently treat that absence
    # as its own default.
    workers_without_home_geometry = sorted(set(worker_ids) - set(workers["person_id"]))
    n_workers_without_home_geometry = len(workers_without_home_geometry)
    if n_workers_without_home_geometry > 0:
        logger.warning(
            "%s %d/%d workers (%.1f%%) have no home geometry and cannot be given an assigned "
            "commute distance; they are recorded as at_workplace with reason %r rather than "
            "dropped -- check the household_id join to synthesis.population.spatial.home.locations.",
            _LOG_TAG, n_workers_without_home_geometry, len(worker_ids),
            100.0 * n_workers_without_home_geometry / max(len(worker_ids), 1),
            REASON_NO_HOME_GEOMETRY)

    donor_source = _donor_source_by_assigned_class(workers)
    share_primary = (workers["donor_distance_class"].notna().sum() / max(len(workers), 1))
    logger.info("%s donor-distance source (ADR-0104 Amendment 1) per assigned class: %s",
                _LOG_TAG, {key: f"{cell['n_donor_from_trip_length']}/{cell['n_workers']} "
                                f"({100.0 * cell['share_primary']:.1f}%)"
                           for key, cell in sorted(donor_source.items())})
    if share_primary < WARN_PRIMARY_DONOR_SOURCE_SHARE:
        logger.warning(
            "%s only %.1f%% of workers have a PRIMARY donor distance (a work-trip length); below "
            "%.0f%% the model cannot re-draw the majority of the population, which usually "
            "signals a broken person_id/trips join rather than a real property of the population.",
            _LOG_TAG, 100.0 * share_primary, 100.0 * WARN_PRIMARY_DONOR_SOURCE_SHARE)

    rng = np.random.RandomState(random_seed + COMMUTE_DAY_SEED_OFFSET)
    states, diagnostics = draw_states(workers, table, rng, far_threshold_km=far_threshold_km,
                                      absent_share_far=absent_share_far,
                                      escort_persons=escort_persons,
                                      far_no_travel_absent_share=far_no_travel_share)
    # The persons the far no-travel rule decides about; they stay outside the home-office quota below.
    far_person_ids = (workers.loc[is_far_commute(workers["distance_km"], far_threshold_km), "person_id"] if far_rule
                      else workers["person_id"].iloc[:0])

    # Ruling R7: the EDUCATION half of synthesis.population.spatial.primary.locations names every
    # person who can anchor an education activity. A donor chain containing one may only be
    # transplanted onto such a person (see matching.match_home_office_donors).
    _require_columns(df_education, ("person_id",), "the primary education locations frame")
    education_person_ids = set(df_education["person_id"])
    logger.info("%s education anchors: %d persons have an assigned education location "
                "(%d workers in total)", _LOG_TAG, len(education_person_ids), len(worker_ids))

    quota_report = None
    donor_restrictions = {}
    if context.config(KEY_HOME_TARGETS):
        shift_sites = _home_targets.shift_sites(df_work, context.stage(PLACES_STAGE))
        protected = _home_targets.shift_days(df_trips, shift_sites)
        shift_diaries = _home_targets.shift_days(donor_trips.rename(columns={"donor_id": "person_id"}))
        donor_restrictions = {"shift_site_workers": shift_sites, "shift_diaries": shift_diaries}
        decisions = context.stage(ABSENCE_STAGE)
        if far_rule or "far_ids" in decisions:
            far = states.loc[states.commute_day_state.eq("absent"), "person_id"]
            released_ids = decisions["far_released_ids"] if far_rule else []
            if set(far) != set(decisions["far_ids"]).union(released_ids):
                raise ValueError("The far commuter set changed after workplace exchange")
            states.loc[states.person_id.isin(released_ids), ["commute_day_state", "reason"]] = [
                "home", REASON_FAR_HOME_CHILD]
        absence = decisions["absence"]
        absent = absence.loc[absence["day_absence_state"].ne("present"), "person_id"]
        use_habits = context.config(KEY_HOME_HABITS)
        single_no = use_habits and context.config(KEY_SINGLE_NO)
        profile = context.config(KEY_DAY_PROFILE)
        raw = _home_targets.read_answers(context.config(MID_DIR), use_habits, profile)
        observed, habits = _home_targets.diary_inputs(
            df_persons, context.config(MID_DIR), home_habits_enabled=use_habits,
            deprioritise_single_no=single_no, raw=raw)
        candidates = _persons_home_frame(states["person_id"], workers, df_persons,
                                         escort_persons, education_person_ids)
        # Set the far persons aside before the quota: allocate would first return them to the workplace. They leave
        # the diaries (observed) as well, because a person without a state is counted there by the DIARY distance.
        far_states = states[states.person_id.isin(far_person_ids)]
        states = states[~states.person_id.isin(far_person_ids)]
        observed = observed[~observed.index.isin(far_person_ids)]
        quota_workers = workers[~workers.person_id.isin(far_person_ids)]
        on_site = candidates.person_id.isin(shift_sites)
        non_shift_diaries = donor_attributes.loc[~donor_attributes.donor_id.isin(shift_diaries)]
        matchable = pd.concat([_home_targets.matchable_workers(candidates[on_site], non_shift_diaries),
                               _home_targets.matchable_workers(candidates[~on_site], donor_attributes)])
        own_work = df_trips.loc[df_trips["to_own_workplace"].eq(True), "person_id"]
        employed = df_persons.loc[df_persons["employed"], "person_id"]
        recipients = set(own_work).intersection(employed)
        recipients.update(states.loc[states.commute_day_state.eq("home"), "person_id"])
        eligible = matchable[matchable.isin(recipients) & ~matchable.isin(far_person_ids)]
        legacy_home = states.loc[states.commute_day_state.eq("home") & ~states.person_id.isin(absent),
                                 "person_id"]
        diagnostics["protected_shift_home_before"] = int(legacy_home.isin(protected).sum())
        diagnostics["comparable_employed_diaries"] = len(observed)
        diagnostics["employed_residents"] = int(df_persons.employed.sum())
        states, quota_report = _home_targets.allocate(
            states, quota_workers, observed, absent, protected, eligible, table, rng, habits=habits,
            deprioritise_single_no=single_no)
        if far_rule:
            states = pd.concat([states, far_states], ignore_index=True)
        if habits is not None and not quota_report.empty:
            diagnostics["home_habit_coverage"] = _home_targets.habit_coverage(quota_report, {
                "mid_comparable": context.config(KEY_HABITS_WARN),
                "outside_reference": context.config(KEY_OUTSIDE_HABITS_WARN),
            })
        persons_home = candidates[candidates.person_id.isin(
            states.loc[states.commute_day_state.eq("home"), "person_id"])]
        if profile:
            persons_home, donor_attributes = _home_targets.day_profiles(
                df_persons, persons_home, donor_attributes, raw)
            donor_restrictions["prefer_day_profile"] = True
    else:
        home_person_ids = states.loc[states["commute_day_state"] == "home", "person_id"]
        persons_home = _persons_home_frame(home_person_ids, workers, df_persons, escort_persons,
                                           education_person_ids)
    is_far_home = persons_home["person_id"].isin(far_person_ids)
    matches, matching_diagnostics = match_home_office_donors(
        persons_home[~is_far_home], donor_attributes, rng, **donor_restrictions)
    if far_rule:
        far_matches, far_matching_diagnostics = _match_far_home_days(
            persons_home[is_far_home], donor_attributes, donor_trips, random_seed, donor_restrictions)
        # An empty matches frame carries object columns, which must not reach the join below.
        filled = [frame for frame in (matches, far_matches) if len(frame)]
        matches = pd.concat(filled, ignore_index=True) if filled else matches

    states = states.merge(matches, on="person_id", how="left")
    states = states.merge(workers[["person_id", "assigned_distance_class",
                                   "donor_distance_class", "distance_km"]],
                          on="person_id", how="left")
    if far_rule:
        states, n_far_without_donor = _settle_far_home_days(
            states, far_person_ids, released_ids, escort_persons, df_persons, absence,
            float(context.config(KEY_MAX_FAR_WITHOUT_DONOR)))
        far_final = states.loc[states.person_id.isin(far_person_ids), "commute_day_state"]
        n_far_at_shift = int(far_person_ids.isin(protected).sum())
        # Without a distance the rule cannot decide; these workers keep their donor's day and may travel.
        n_distance_unknown = int(workers["distance_km"].isna().sum()) + n_workers_without_home_geometry
        diagnostics["far_no_travel"].update(
            absent=int(far_final.eq("absent").sum()), home=int(far_final.eq("home").sum()),
            released_for_child=len(released_ids), no_donor=n_far_without_donor, at_protected_shift=n_far_at_shift,
            distance_unknown=n_distance_unknown, matching=far_matching_diagnostics)
        with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8") as file:
            json.dump({"far_no_travel": diagnostics["far_no_travel"]}, file, indent=2)
        logger.info("%s far no-travel rule: %s", _LOG_TAG, {
            key: value for key, value in diagnostics["far_no_travel"].items() if key != "matching"})
        if n_distance_unknown:
            logger.warning("%s far no-travel rule: %d workers have no measurable commute distance, so the rule does not "
                           "cover them and they may travel.", _LOG_TAG, n_distance_unknown)
        max_unknown = float(context.config(KEY_MAX_UNKNOWN_DISTANCE))
        n_all_workers = len(workers) + n_workers_without_home_geometry
        if n_distance_unknown > max_unknown * n_all_workers:
            raise RuntimeError(f"{_LOG_TAG} {n_distance_unknown}/{n_all_workers} workers have no measurable commute "
                               f"distance, above {KEY_MAX_UNKNOWN_DISTANCE} = {max_unknown:.3f}. Check the join of the "
                               "home and work locations.")
        if n_far_at_shift:
            logger.warning("%s %d persons beyond the far threshold have a planned shift at a shift place; they do not "
                           "travel either. Shift places lie inside the region, so check the threshold (%.1f km).",
                           _LOG_TAG, n_far_at_shift, far_threshold_km)

    # ADR-0104's documented default for a home person the donor pool cannot serve: downgrade to
    # at_workplace, counted and reported -- never silently left as a 'home' person whose day was
    # not actually replaced (plan_replacement would keep their ORIGINAL commute day).
    is_not_replaceable = (states["commute_day_state"] == "home") & states["donor_id"].isna()
    n_home_drawn = int((states["commute_day_state"] == "home").sum())
    n_not_replaceable = int(is_not_replaceable.sum())
    if quota_report is not None:
        if (is_not_replaceable & ~states.person_id.isin(absent)).any():
            raise RuntimeError("The home-office quota includes a worker without a compatible donor")
        final_home = states.loc[states.commute_day_state.eq("home") & ~states.person_id.isin(absent)
                                & ~states.person_id.isin(far_person_ids), "person_id"]
        if final_home.isin(protected).any():
            raise RuntimeError("A protected shift received a home-office diary")
        diagnostics["protected_shift_home_after"] = 0
        if (matches.person_id.isin(shift_sites) & matches.donor_id.isin(shift_diaries)).any():
            raise RuntimeError("A home-office diary introduces a shift at a shift workplace")
        diagnostics["home_diaries_introducing_shift_at_shift_site"] = 0
        report = _home_targets.check_result(quota_report, final_home, workers, observed)
        report.to_csv(os.path.join(context.path(), "home_office_by_distance.csv"), index=False)
        diagnostics["home_office_by_distance"] = report.astype(object).where(report.notna(), None).to_dict("records")
    states.loc[is_not_replaceable, "commute_day_state"] = "at_workplace"
    states.loc[is_not_replaceable, "reason"] = REASON_NOT_REPLACEABLE
    share_not_replaceable = n_not_replaceable / max(n_home_drawn, 1)

    if n_workers_without_home_geometry > 0:
        states = pd.concat(
            [states, _placeholder_states(workers_without_home_geometry, REASON_NO_HOME_GEOMETRY)],
            ignore_index=True)
    states = states[list(STATE_COLUMNS)].sort_values("person_id").reset_index(drop=True)
    assert len(states) == len(worker_ids) and not states["person_id"].duplicated().any(), (
        f"{_LOG_TAG} the states frame must carry EXACTLY one row per worker: "
        f"{len(states)} rows for {len(worker_ids)} workers, "
        f"{int(states['person_id'].duplicated().sum())} duplicated person_id(s).")

    final_counts = states["commute_day_state"].value_counts().to_dict()
    n_states = len(states)
    # The draw's own denominator: workers that HAD an assigned distance (diagnostics["n_workers"]
    # from draw_states), which excludes the no-home-geometry rows appended above.
    n_drawn = int(diagnostics["n_workers"])
    diagnostics = dict(diagnostics)
    diagnostics["enabled"] = True
    diagnostics["matching"] = matching_diagnostics
    diagnostics["n_home_drawn"] = n_home_drawn
    diagnostics["n_home_matched"] = n_home_drawn - n_not_replaceable
    diagnostics["n_home_not_replaceable"] = n_not_replaceable
    diagnostics["share_home_not_replaceable"] = share_not_replaceable
    diagnostics["n_workers_without_home_geometry"] = n_workers_without_home_geometry
    diagnostics["donor_source_by_assigned_class"] = donor_source
    diagnostics["share_donor_source_primary"] = float(share_primary)
    diagnostics["final_state_counts"] = {str(key): int(value)
                                         for key, value in final_counts.items()}

    logger.info(
        "%s final states over %d workers (%d of them drawn): %s; re-draw eligible %.1f%% of the "
        "drawn, %d/%d home persons not replaceable (%.1f%%), coarsening levels used %s",
        _LOG_TAG, n_states, n_drawn,
        {key: f"{value} ({100.0 * value / max(n_states, 1):.1f}%)"
         for key, value in sorted(diagnostics["final_state_counts"].items())},
        100.0 * diagnostics["n_redraw_eligible"] / max(n_drawn, 1), n_not_replaceable,
        n_home_drawn, 100.0 * share_not_replaceable,
        {level: count for level, count in matching_diagnostics["matched_by_level"].items()
         if count > 0})

    if share_not_replaceable > max_not_replaceable_share:
        raise RuntimeError(
            f"{_LOG_TAG} {n_not_replaceable}/{n_home_drawn} persons drawn to 'home' "
            f"({100.0 * share_not_replaceable:.1f}%) have no donor at any coarsening level, above "
            f"the configured {KEY_MAX_NOT_REPLACEABLE_SHARE} = {max_not_replaceable_share:.3f}. "
            "The drawn home share would then be governed by the donor pool's gaps rather than by "
            "the model; check the donor pool size and the hard matching criteria "
            "(has_active_escort, has_children_u14, has_car) before raising the threshold.")

    return {"states": states, "diagnostics": diagnostics}
