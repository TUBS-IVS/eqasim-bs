"""MATSim population writer with cross-cordon in-commuter injection (terminal).

Overrides matsim.scenario.population: loads the resident synthesis frames, and -- when
cordon_enabled -- concatenates the injected in-commuter frames before the SAME prepare +
write. Two independent in-commuter sources are merged: the SvB cross-cordon commuters
(braunschweig.synthesis.incommuters) and the student in-commuters
(braunschweig.synthesis.student_incommuters, #140 Task 5), both contributing persons,
activities, locations, trips, and vehicles (Task 5 review fix, 2026-07-18: the student
stage now also builds a vehicles frame -- see student_incommuters._inject -- so both
sources are merged into ``raw["vehicles"]`` identically; this frame drives the
per-person ``PersonVehicles`` attribute written by ``add_person`` below, so a missing
merge here would leave in-commuters unroutable even if vehicles.xml is otherwise
correct). Terminal injection downstream of the whole synthesis chain, so there is no
alias cycle and the resident chain stays resident-only. OFF -> both in-commuter frames
empty -> byte-identical output.

Reporting-day view (ADR-0104, issue #244): the plans written here must describe the day
the simulation actually runs, so the pre-assignment trips/activities that the vendored
``load_raw`` reads are replaced by ``synthesis.population.trips.simulated`` (the
``trips.final`` day with the outside-tour modes judged against SrV, ADR-0145, #453; with
``braunschweig.outside_tour_modes.enabled`` false it is ``trips.final`` unchanged) and
``synthesis.population.activities.simulated`` (the same eqasim transform as
``activities.final``, run on the simulated trips, whose outside tours the pt check of
ADR-0159 may move), and the drawn ``commute_day_state`` is merged
into the resident persons frame so ``matsim.scenario.population.add_person`` emits it as
the person attribute ``commuteDayState``. With ``commute_day_state_enabled`` false both
``.final`` aliases are pass-throughs and no state column exists -> byte-identical plans.

General day absence (ADR-0110, issue #370), independent of the commute-day model above: the
drawn ``day_absence_state`` (``braunschweig.synthesis.day_absence.absence_stage``, EXACTLY one
row per enriched person on both its enabled and disabled path) is merged into the resident
persons frame the SAME way, so ``add_person`` emits it as ``dayAbsenceState``. With
``day_absence_enabled`` false no such column is merged -> byte-identical plans.

Zone-based parking costs (issue #436), the alternative to the legacy 8 km ring
(``enable_urban_parking``; both flags on is rejected in ``configure``): with
``parking_zones_enabled`` the frames AFTER the in-commuter merge are handed to
``braunschweig.parking.attach`` -- the zone of every activity location, the resident zone of every
home and the free-parking draw of the work/education activities, and, since parking cost zones v2
(spec Amendment C3), the resident parking district of every activity location and of every home --
so ``add_person`` emits ``parkingZone`` / ``parkingFree`` / ``parkingDistrict`` on activities and
``residentParkingZone`` / ``residentParkingDistrict`` on persons, in-commuters included. The districts
are a second layer, independent of the zones. With the flag false the zones stage is not even
declared and no column is attached -> byte-identical plans.

Cost per kilometre of the own car (issue #930): with ``driving_cost_per_car_enabled`` the cars after the in-commuter
merge are priced (``braunschweig.costs.attach.add_vehicle_costs``, as in the vehicles writer) and every person gets the
person attribute ``drivingCostPerKm`` (``attach_driving_cost``). Off -> no column -> byte-identical plans.
"""
from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

import matsim.scenario.population as base
from braunschweig import synpp_tokens
from braunschweig.costs import attach as _cost_attach
from braunschweig.matsim.scenario import day_end_margin as _day_end_margin
from braunschweig.parking import free_draw_options as _free_draw_options
from braunschweig.popsim import plan_validation as _plan_validation
from braunschweig.synthesis.commute_day import day_view as _day_view
from braunschweig.synthesis.commute_day.day_view import StageOverrideContext
from braunschweig.synthesis.incommuter_merge import _base as _incommuter_merge_base
from braunschweig.synthesis.incommuter_merge._base import (assert_unique_ids,
                                                            concat_frame)

logger = logging.getLogger(__name__)

_LOG_TAG = "[commute day population]"

#: Module whose source this stage's cache token must cover (see :func:`validate`): the VENDORED
#: writer, not this wrapper alone. synpp hashes only THIS module's source, so an edit to the
#: vendored ``matsim.scenario.population`` (``load_raw``, ``prepare_frames``, ``write_population``,
#: ``add_person``/``OPTIONAL_PERSON_FIELDS``) would otherwise leave a stale cached plans.xml.gz in
#: place although the writer that produced it changed (final-review fix wave, Important finding
#: 8; same mechanism as ``braunschweig.synthesis.commute_day.output_day.validate``).
#: ``day_view`` owns :class:`StageOverrideContext`, i.e. WHICH frames the vendored ``load_raw``
#: is handed in place of the pre-assignment ones, and ``incommuter_merge._base`` owns
#: ``assert_unique_ids`` / ``concat_frame``, i.e. how the incommuter rows are appended and which
#: id collisions are rejected. Both therefore decide the CONTENT of the written plans while
#: leaving this file's own source untouched; both were module-level imports outside the token
#: until the #327 gate was re-run (this stage acquired its ``validate()`` only afterwards).
#: ``day_end_margin`` moves the days that end too close to the end of the simulated day earlier, and
#: ``plan_validation`` owns that end (``MAX_PLAN_TIME_SECONDS``): both decide the written times (eqasim-bs#465).
_HELPER_MODULES = (base, _day_view, _incommuter_merge_base, _free_draw_options, _day_end_margin, _plan_validation,
                   _cost_attach)

#: Hashed by dotted NAME: the rest of this stage's import closure, i.e. the modules its helpers
#: import, whose code this stage runs without importing it itself. The gate in
#: tests/test_audit_synpp_helper_hash.py keeps this list complete (ADR-0136).
#: ``braunschweig.parking.attach`` (imported inside :func:`execute` only when parking_zones_enabled)
#: decides which zone, resident zone and free-parking value every plan element carries, and
#: ``braunschweig.parking.zones`` supplies its point-in-polygon test (``assign_zones``), so both shape
#: the CONTENT of the parking attributes written here. Hashed unconditionally, like the module
#: objects above: the code part of a token must not depend on a flag.
#: ``braunschweig.popsim.closure_dwell`` and ``data.hts.hts`` are imported by ``plan_validation`` (hashed above for
#: the end of the simulated day the day-end margin uses, eqasim-bs#465).
_DEFERRED_HELPER_MODULE_NAMES = (
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "matsim.writers",
    "braunschweig.parking.attach",
    "braunschweig.parking.zones",
    "braunschweig.popsim.closure_dwell",
    "data.hts.hts",
    # The costs per car (issue #930): what braunschweig.costs.attach runs.
    "braunschweig.costs.driving_costs",
    "braunschweig.costs.switch",
    "braunschweig.data.kba.fleet_tables",
    "braunschweig.synthesis.vehicles.residential_parking",
    "braunschweig.synthesis.vehicles.age_income",
    "braunschweig.synthesis.vehicles.holder",
)

#: Reporting-day view of the day (ADR-0104, issue #244). The MATSim plans must carry the day
#: the simulation runs, so the pre-assignment trips/activities the vendored ``load_raw`` reads
#: are replaced by these before the frames are prepared. Pass-throughs when
#: ``commute_day_state_enabled`` is false.
#: The trips are the simulated day (trips.final with the outside-tour modes judged against SrV,
#: ADR-0145, and the pt check of ADR-0159, which may move an outside tour's times).
DAY_TRIPS_STAGE = "synthesis.population.trips.simulated"
#: The activities of the simulated trips (ADR-0159): the pt check of the outside tours may move a tour's times.
DAY_ACTIVITIES_STAGE = "synthesis.population.activities.simulated"
STATE_STAGE = "braunschweig.synthesis.commute_day.state_stage"

#: The two stage names the VENDORED ``matsim.scenario.population.load_raw`` reads and that the
#: shim answers with the reporting-day frames instead.
BASE_TRIPS_STAGE = "synthesis.population.trips"
BASE_ACTIVITIES_STAGE = "synthesis.population.activities"

KEY_COMMUTE_DAY_STATE_ENABLED = "commute_day_state_enabled"
DEFAULT_COMMUTE_DAY_STATE_ENABLED = True

#: Person column carrying the drawn state; ``matsim.scenario.population.OPTIONAL_PERSON_FIELDS``
#: emits it as the MATSim person attribute ``commuteDayState`` (java.lang.String) for the
#: persons that have one, and writes no attribute at all for the persons that do not.
STATE_COLUMN = "commute_day_state"

#: The loop switch of the secondary location stage (issue #679). With it on, the location frame must
#: carry the out-and-back stroll marker. A literal rather than an import of its home
#: braunschweig.popsim.stage.config_keys (KEY_/DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT), whose import
#: closure would enter this stage's synpp token; tests/test_population_stroll_attribute.py pins both.
KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT = "secondary_loop_zero_displacement"
DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT = False

#: General day-absence flag (issue #370) and the stage it reads when on -- independent of
#: KEY_COMMUTE_DAY_STATE_ENABLED. Same names as
#: braunschweig.synthesis.commute_day.trips_day_stage.KEY_DAY_ABSENCE_ENABLED / ABSENCE_STAGE.
KEY_DAY_ABSENCE_ENABLED = "day_absence_enabled"
DEFAULT_DAY_ABSENCE_ENABLED = True
ABSENCE_STAGE = "braunschweig.synthesis.day_absence.absence_stage"

#: Person column carrying the drawn absence state; ``matsim.scenario.population.
#: OPTIONAL_PERSON_FIELDS`` emits it as the MATSim person attribute ``dayAbsenceState``
#: (java.lang.String) for the persons that have one.
ABSENCE_STATE_COLUMN = "day_absence_state"

#: Zone-based parking costs (issue #436) and the stage they read when on. Default off: the flag
#: is switched on in the canonical configuration, not here. Mutually exclusive with
#: KEY_URBAN_PARKING, the legacy 8 km ring declared by the vendored ``base.declare_writer_inputs``.
KEY_PARKING_ZONES_ENABLED = "parking_zones_enabled"
DEFAULT_PARKING_ZONES_ENABLED = False
KEY_URBAN_PARKING = "enable_urban_parking"
ZONES_STAGE = "braunschweig.parking.zones_stage"

#: Sensitivity arm of the free-parking draw: a share difference (unitless, valid range [-1, 1])
#: added to the SrV free-parking share of every workplace class before the draw clips the
#: probability to [0, 1]. 0.0 keeps the observed shares. Declared only when the flag is on.
KEY_FREE_SHIFT = "parking_workplace_free_share_shift"
DEFAULT_FREE_SHIFT = 0.0

#: The two options of the free-parking draw added by parking cost zones v2 (spec Amendment D5, D6), declared only when
#: the flag is on, validated by ``braunschweig.parking.free_draw_options`` (hashed above, imported by name so the stage
#: token covers it): the explicit mapping workplace class -> SrV class whose share the draw uses
#: (ASSUMPTION A1-b), and the share of the campus work/education persons who park free (ASSUMPTION C2, valid range
#: [0, 1]). The code defaults switch both OFF (the v1 draw); configs/base_bs.yml states the production values.
KEY_PROXY_CLASSES = _free_draw_options.KEY_PROXY_CLASSES
KEY_CAMPUS_FREE_SHARE = _free_draw_options.KEY_CAMPUS_FREE_SHARE

#: Parking cost zones v3 (spec A5, assumption E1): mark the owners of a BEV/PHEV car as exempt from the street fee where
#: a zone grants it (``braunschweig.parking.attach.attach_ev_exemption``; written as the person attribute
#: ``parkingEvExempt``). A boolean switch, declared only when the zones are on; on by default, so that a configuration
#: reproducing the v2 prices states ``false`` explicitly.
KEY_PARKING_EV_EXEMPTION_ENABLED = "parking_ev_exemption_enabled"
DEFAULT_PARKING_EV_EXEMPTION_ENABLED = True

#: Frame columns ``braunschweig.parking.attach`` adds and ``matsim.scenario.population`` writes:
#: activity attributes ``parkingZone`` / ``parkingFree`` / ``parkingDistrict``, person attributes
#: ``residentParkingZone`` / ``residentParkingDistrict``.
PARKING_ZONE_COLUMN = "parking_zone"
PARKING_FREE_COLUMN = "parking_free"
RESIDENT_PARKING_ZONE_COLUMN = "resident_parking_zone"
PARKING_DISTRICT_COLUMN = "parking_district"
RESIDENT_PARKING_DISTRICT_COLUMN = "resident_parking_district"
PARKING_EV_EXEMPT_COLUMN = "parking_ev_exempt"
#: The purpose of the activities at the household home (they never pay, H1), and the mode of the initial plan's
#: car-driver legs; only the own-district coverage rate reads them.
HOME_PURPOSE = "home"
CAR_MODE = "car"
#: The identifying columns of the frames the attach functions extend, which must come back unchanged:
#: an activity is keyed by (person_id, activity_index), a person by person_id.
ACTIVITY_KEY_COLUMNS = ("person_id", "activity_index")
PERSON_KEY_COLUMNS = ("person_id",)

_PARKING_LOG_TAG = "[parking population]"


def validate(context):
    """synpp validation token: structured token over the vendored writer's source.

    synpp hashes only THIS module's source, so an edit to the vendored
    ``matsim.scenario.population`` this wrapper delegates to (``load_raw``, ``prepare_frames``,
    ``write_population``, ``add_person``/``OPTIONAL_PERSON_FIELDS``) would otherwise leave a stale
    cached ``plans.xml.gz`` in place although the writer that produced it changed. The token folds
    that source in, so a vendored-writer edit devalidates the stage exactly like an edit here
    (same mechanism as ``braunschweig.synthesis.commute_day.output_day.validate``).

    The deferred helpers (:data:`_DEFERRED_HELPER_MODULE_NAMES`) follow, imported by name. One that
    cannot be imported or read -- an absent one included -- raises rather than being skipped:
    skipping it would silently reuse a stale ``plans.xml.gz`` exactly when the helper is broken.

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it). With the
    costs per car on, it also holds the digest of the committed price table (issue #930).
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    files = _cost_attach.table_files(context)
    if files:
        token["files"] = files
    return token


def configure(context):
    # The vendored writer's declarations only: its own configure() additionally rejects
    # KEY_PARKING_ZONES_ENABLED, because the plain writer attaches no parking attribute; this
    # wrapper attaches them (execute) and declares the flag itself below.
    base.declare_writer_inputs(context)
    context.config("household_vehicle_sharing_enabled", False)
    _cost_attach.configure_driving_costs(context)
    context.stage(DAY_TRIPS_STAGE)
    context.stage(DAY_ACTIVITIES_STAGE)
    context.config(KEY_COMMUTE_DAY_STATE_ENABLED, DEFAULT_COMMUTE_DAY_STATE_ENABLED)
    # Declared only when the model is on, exactly like the cordon block below: a workflow that
    # runs with the model off (every configs/fixtures/* config, whose reporting-day aliases are
    # pass-throughs of the pre-assignment stages) must not carry the whole donor/state chain in
    # its DAG for a value it never writes.
    if context.config(KEY_COMMUTE_DAY_STATE_ENABLED):
        context.stage(STATE_STAGE)
    # issue #370: the general day-absence draw is independent of the commute-day model above, so
    # it gets its own flag and its own gate -- the same trade-off.
    context.config(KEY_DAY_ABSENCE_ENABLED, DEFAULT_DAY_ABSENCE_ENABLED)
    if context.config(KEY_DAY_ABSENCE_ENABLED):
        context.stage(ABSENCE_STAGE)
    # issue #679: read in execute to check that the stroll marker reached the location frame.
    context.config(KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT, DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT)
    context.config("cordon_enabled", False)
    if context.config("cordon_enabled"):
        context.stage("braunschweig.synthesis.incommuters")
        context.stage("braunschweig.synthesis.student_incommuters")
    # Day-end margin (eqasim-bs#465): checked here, before any stage runs.
    context.config(_day_end_margin.KEY_ENABLED, _day_end_margin.DEFAULT_ENABLED)
    if context.config(_day_end_margin.KEY_ENABLED):
        _day_end_margin.check_margin(
            context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S, _day_end_margin.DEFAULT_LAST_ARRIVAL_MARGIN_S),
            _plan_validation.MAX_PLAN_TIME_SECONDS)
    # Zone-based parking costs (issue #436), declared only when on -- the same trade-off as the
    # blocks above: a workflow with the model off carries neither the zones stage nor its keys.
    context.config(KEY_PARKING_ZONES_ENABLED, DEFAULT_PARKING_ZONES_ENABLED)
    if context.config(KEY_PARKING_ZONES_ENABLED):
        # KEY_URBAN_PARKING was declared by base.declare_writer_inputs above. The zone tariffs and the
        # legacy ring fees are alternative parking-cost models for the same stays, so the pair
        # is a configuration error, raised here before any stage runs.
        if context.config(KEY_URBAN_PARKING):
            raise ValueError(
                f"{_PARKING_LOG_TAG} {KEY_PARKING_ZONES_ENABLED} and {KEY_URBAN_PARKING} are both "
                f"true, but the zone tariffs ({KEY_PARKING_ZONES_ENABLED}) and the legacy 8 km "
                f"ring fees ({KEY_URBAN_PARKING}, isParis attributes) must never be combined: set "
                f"{KEY_URBAN_PARKING}: false to run the zone model, or "
                f"{KEY_PARKING_ZONES_ENABLED}: false to reproduce the legacy ring.")
        context.stage(ZONES_STAGE)
        _require_free_share_shift(context.config(KEY_FREE_SHIFT, DEFAULT_FREE_SHIFT))
        _free_draw_options.require_proxy_classes(
            context.config(KEY_PROXY_CLASSES, _free_draw_options.default_proxy_classes()))
        _free_draw_options.require_campus_free_share(
            context.config(KEY_CAMPUS_FREE_SHARE, _free_draw_options.DEFAULT_CAMPUS_FREE_SHARE))
        context.config("random_seed")
        _require_ev_exemption_flag(
            context.config(KEY_PARKING_EV_EXEMPTION_ENABLED, DEFAULT_PARKING_EV_EXEMPTION_ENABLED))


def _require_ev_exemption_flag(value):
    """Return ``parking_ev_exemption_enabled`` as a bool, raising unless it is one.

    A switch that decides whether electric cars are exempt from street fees must not be set by a truthy text such as
    ``"false"`` (which would read as True), so only a real boolean is accepted.
    """
    if not isinstance(value, bool):
        raise ValueError(
            f"{_PARKING_LOG_TAG} {KEY_PARKING_EV_EXEMPTION_ENABLED} must be a boolean (true: owners of a BEV/PHEV "
            f"are exempt where a zone grants it, ASSUMPTION E1; false: no exemption); got {value!r}.")
    return value


def _require_free_share_shift(value):
    """Return ``parking_workplace_free_share_shift`` as a float, raising unless it lies in [-1, 1].

    The shift is a difference of shares: a value beyond +-1 could only saturate the clipped
    free-parking probability, so it is almost certainly a unit error (percentage points instead
    of a share difference) and is rejected at configure time.
    """
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not -1.0 <= value <= 1.0):
        raise ValueError(
            f"{_PARKING_LOG_TAG} {KEY_FREE_SHIFT} must be a number in [-1, 1] (a difference of "
            f"free-parking shares, {DEFAULT_FREE_SHIFT} keeps the SrV-observed shares); got "
            f"{value!r}.")
    return float(value)


def attach_commute_day_state(persons, states):
    """Left-join ``commute_day_state`` onto the resident persons frame.

    One row per worker on the ``states`` side, so persons without an assigned workplace keep a
    missing value and ``matsim.scenario.population.add_person`` writes NO ``commuteDayState``
    attribute for them (never a substituted one). The coverage rate is logged and a coverage of
    zero raises, because an all-missing column is a broken ``person_id`` join rather than a
    population in which nobody works (CLAUDE.md "Fallback transparency").
    """
    if STATE_COLUMN in persons.columns:
        raise ValueError(
            f"{_LOG_TAG} the persons frame already carries a {STATE_COLUMN!r} column; merging "
            "the state stage on top of it would produce two ambiguous columns.")
    merged = persons.merge(states[["person_id", STATE_COLUMN]], on="person_id", how="left",
                           validate="one_to_one")  # one row per person on BOTH sides
    n_with_state = int(merged[STATE_COLUMN].notna().sum())
    logger.info("%s %d/%d resident persons (%.1f%%) carry a reporting-day state written as the "
                "MATSim attribute 'commuteDayState'; the remainder have no assigned workplace "
                "and get no attribute", _LOG_TAG, n_with_state, len(merged),
                100.0 * n_with_state / max(len(merged), 1))
    if n_with_state == 0:
        raise ValueError(
            f"{_LOG_TAG} not one of the {len(merged)} resident persons was matched to a row of "
            f"the state frame ({len(states)} rows); this is a broken person_id join, not a "
            "population without workers.")
    return merged


def attach_day_absence_state(persons, absence):
    """Left-join ``day_absence_state`` onto the resident persons frame.

    Unlike ``attach_commute_day_state`` (worker-only), ``absence`` carries EXACTLY one row per
    enriched person on both the enabled and disabled path
    (``braunschweig.synthesis.day_absence.absence_stage``), so a healthy join covers every
    resident; any uncovered remainder is a person_id mismatch with the absence stage, not a
    person without a day-absence state. The coverage rate is logged and a coverage of zero
    raises, because an all-missing column is a broken ``person_id`` join rather than a
    population in which nobody is ever absent (CLAUDE.md "Fallback transparency").
    """
    if ABSENCE_STATE_COLUMN in persons.columns:
        raise ValueError(
            f"{_LOG_TAG} the persons frame already carries a {ABSENCE_STATE_COLUMN!r} column; "
            "merging the absence stage on top of it would produce two ambiguous columns.")
    merged = persons.merge(absence[["person_id", ABSENCE_STATE_COLUMN]], on="person_id",
                           how="left", validate="one_to_one")  # one row per person on BOTH sides
    n_with_state = int(merged[ABSENCE_STATE_COLUMN].notna().sum())
    logger.info("%s %d/%d resident persons (%.1f%%) carry a day-absence state written as the "
                "MATSim attribute 'dayAbsenceState'", _LOG_TAG, n_with_state, len(merged),
                100.0 * n_with_state / max(len(merged), 1))
    if n_with_state == 0:
        raise ValueError(
            f"{_LOG_TAG} not one of the {len(merged)} resident persons was matched to a row of "
            f"the absence frame ({len(absence)} rows); this is a broken person_id join, not a "
            "population without absences.")
    return merged


def _require_attach_result(before, after, column, producer, keys, tag=_PARKING_LOG_TAG):
    """Return ``after`` if ``producer`` kept every row of ``before`` with its ``keys`` and added ``column``.

    Each ``braunschweig.parking.attach`` function and ``braunschweig.costs.attach.attach_driving_cost`` ADDS one
    column to a copy of the frame it is handed:
    same rows, same order. A changed row count is a duplicating or dropping join inside it (e.g. one
    location matched to two zones); a changed key at an unchanged count is a duplicating-and-dropping
    or a mismatching join. Either would silently duplicate, lose or mislabel plan elements in the
    written population, so it raises instead. ``keys`` are the identifying columns of the frame
    (:data:`ACTIVITY_KEY_COLUMNS` or :data:`PERSON_KEY_COLUMNS`); they are compared row by row, which
    implies an unchanged key set, with column-wise comparisons that stay cheap on a full population.
    """
    if len(after) != len(before):
        raise ValueError(
            f"{tag} {producer} returned {len(after)} rows for {len(before)} input "
            "rows; the attributes must be attached row-preserving, and a changed count "
            "is a duplicating or dropping join.")
    for key in keys:
        if key not in after.columns:
            raise ValueError(
                f"{tag} {producer} dropped the key column {key!r}; the "
                "attributes must be attached to the rows as handed.")
        expected = before[key].reset_index(drop=True)
        found = after[key].reset_index(drop=True)
        unchanged = expected.eq(found).fillna(False).to_numpy(dtype=bool)
        if not unchanged.all():
            changed = np.flatnonzero(~unchanged)
            first = int(changed[0])
            raise ValueError(
                f"{tag} {producer} changed the key column {key!r} in {len(changed)} of "
                f"{len(before)} rows (first at position {first}: {expected.iloc[first]!r} -> "
                f"{found.iloc[first]!r}); the attributes must be attached to the rows as "
                "handed and in their order, so a changed key is a duplicating, dropping or "
                "mismatching join.")
    if column not in after.columns:
        raise ValueError(
            f"{tag} {producer} did not add the {column!r} column that "
            "matsim.scenario.population writes as a MATSim attribute.")
    return after


def _own_district_stay_counts(activities, persons, trips):
    """(non-home activities, of them in the district of the person's home, of those reached by car in the initial plan).

    An "own-district stay" is a non-home activity whose ``parking_district`` equals the ``resident_parking_district`` of
    its person (both set): the stays assumption R2 can exempt. "Reached by car" reads the initial plan's trip into the
    activity (``trips`` row ``trip_index`` k leads to activity ``activity_index`` k + 1, the pairing of
    ``matsim.scenario.population.add_person``) with mode ``car``: a car-DRIVER leg of the plan the simulation starts from,
    before the mode choice of the run, so the count is an exposure indicator and no forecast of the priced stays.
    """
    missing = [column for column in ("person_id", "trip_index", "mode") if column not in trips.columns]
    if missing:
        raise ValueError(
            f"{_PARKING_LOG_TAG} the trips frame lacks the column(s) {missing}; the own-district coverage rate pairs "
            "every trip with the activity it leads to.")
    non_home = (activities["purpose"] != HOME_PURPOSE).to_numpy()
    person_district = activities["person_id"].map(
        persons.set_index("person_id")[RESIDENT_PARKING_DISTRICT_COLUMN])
    activity_district = activities[PARKING_DISTRICT_COLUMN]
    own = (non_home & activity_district.notna().to_numpy() & person_district.notna().to_numpy()
           & (activity_district == person_district).to_numpy())
    car_legs = trips.loc[trips["mode"] == CAR_MODE, ["person_id", "trip_index"]]
    reached_by_car = pd.MultiIndex.from_arrays([activities["person_id"], activities["activity_index"]]).isin(
        pd.MultiIndex.from_arrays([car_legs["person_id"], car_legs["trip_index"] + 1]))
    return int(non_home.sum()), int(own.sum()), int((own & reached_by_car).sum())


def _log_parking_coverage(activities, persons, resident_person_ids, trips):
    """Log ONCE per population how many plan elements carry each parking attribute.

    An activity without ``parkingZone`` lies outside every zone and parks free, and a person
    without ``residentParkingZone`` is a resident of no zone: both are modelled states, but their
    rates are the evidence that the zone join worked (CLAUDE.md "Fallback transparency").
    In-commuters (persons absent from the resident enriched frame) are counted separately,
    because zoned residents next to not one zoned in-commuter activity is the signature of a
    broken in-commuter locations join -- that case is logged as a warning.
    """
    has_zone = activities[PARKING_ZONE_COLUMN].notna()
    is_incommuter = ~activities["person_id"].isin(resident_person_ids)
    n_activities = len(activities)
    n_zoned = int(has_zone.sum())
    n_incommuter = int(is_incommuter.sum())
    n_incommuter_zoned = int((has_zone & is_incommuter).sum())
    n_free = int(activities[PARKING_FREE_COLUMN].eq(True).sum())
    n_persons = len(persons)
    n_resident = int(persons[RESIDENT_PARKING_ZONE_COLUMN].notna().sum())
    logger.info(
        "%s parkingZone on %d/%d activities (%.1f%%), in-commuter activities with a parkingZone: "
        "%d/%d; parkingFree=true on %d activities; residentParkingZone on %d/%d persons "
        "(%.1f%%). Activities without a parkingZone lie outside every zone and park free "
        "(assumption Z1).", _PARKING_LOG_TAG, n_zoned, n_activities,
        100.0 * n_zoned / max(n_activities, 1), n_incommuter_zoned, n_incommuter, n_free,
        n_resident, n_persons, 100.0 * n_resident / max(n_persons, 1))
    if n_incommuter > 0 and n_incommuter_zoned == 0 and n_zoned > 0:
        logger.warning(
            "%s none of the %d in-commuter activities carries a parkingZone although %d resident "
            "activities do; check the in-commuter locations handed to attach_parking_zones -- an "
            "all-unzoned in-commuter set is the signature of a broken join rather than of "
            "in-commuters who never enter a zone.", _PARKING_LOG_TAG, n_incommuter, n_zoned)

    # The resident parking districts (spec Amendment C3), a second layer: their own coverage line, so that the zone
    # line above stays what it was. The own-district stays are the exposure of assumption R2.
    n_districted = int(activities[PARKING_DISTRICT_COLUMN].notna().sum())
    n_incommuter_districted = int((activities[PARKING_DISTRICT_COLUMN].notna() & is_incommuter).sum())
    n_resident_district = int(persons[RESIDENT_PARKING_DISTRICT_COLUMN].notna().sum())
    n_non_home, n_own, n_own_by_car = _own_district_stay_counts(activities, persons, trips)
    logger.info(
        "%s parkingDistrict on %d/%d activities (%.1f%%), in-commuter activities with a parkingDistrict: %d/%d; "
        "residentParkingDistrict on %d/%d persons (%.1f%%). Own-district stays (assumption R2): %d/%d non-home "
        "activities lie in the district of the person's home (%.1f%%); reached by car in the initial plan: %d. "
        "Activities without a parkingDistrict lie outside every district, and a person without a "
        "residentParkingDistrict gets no district exemption.", _PARKING_LOG_TAG, n_districted, n_activities,
        100.0 * n_districted / max(n_activities, 1), n_incommuter_districted, n_incommuter, n_resident_district,
        n_persons, 100.0 * n_resident_district / max(n_persons, 1), n_own, n_non_home,
        100.0 * n_own / max(n_non_home, 1), n_own_by_car)


#: Person column of the MATSim subpopulation, set by the in-commuter synthesis stages and written by the vendored
#: writer as the person attribute ``subpopulation`` (eqasim-bs#566).
SUBPOPULATION_COLUMN = "subpopulation"


def _with_subpopulation_column(persons):
    """Return ``persons`` with a ``subpopulation`` column; one the frame lacks is added as all missing (residents)."""
    if SUBPOPULATION_COLUMN in persons.columns:
        return persons
    return persons.assign(**{SUBPOPULATION_COLUMN: pd.Series(None, index=persons.index, dtype=object)})


def _require_incommuter_subpopulations(merged_persons, incommuter_persons):
    """Raise ValueError unless every merged in-commuter person carries a subpopulation label (eqasim-bs#566).

    An in-commuter without a label would be written into the default subpopulation and run the residents'
    mode choice instead of its fixed-mode strategy, which nothing downstream would report.
    """
    # A skipped in-commuter stage returns a zero-column frame, which contributes no id.
    id_columns = [frame["person_id"] for frame in incommuter_persons if "person_id" in frame.columns]
    incommuter_ids = pd.concat(id_columns, ignore_index=True) if id_columns else []
    labels = merged_persons.loc[merged_persons["person_id"].isin(incommuter_ids), SUBPOPULATION_COLUMN]
    n_unlabelled = int(labels.isna().sum())
    if n_unlabelled:
        raise ValueError(
            "%s %d/%d injected in-commuters carry no subpopulation; braunschweig.synthesis.incommuters and "
            "braunschweig.synthesis.student_incommuters set it for every person, so a missing label means the "
            "in-commuter frames lost the column upstream (eqasim-bs#566)." % (_LOG_TAG, n_unlabelled, len(labels)))
    logger.info("%s subpopulation labels of the injected in-commuters: %s", _LOG_TAG,
                dict(sorted(labels.value_counts().items())))


#: The location columns of the loop switch (issue #679) and the attributes the writer makes of them.
_LOOP_SWITCH_COLUMNS = (
    (base.OUT_AND_BACK_STROLL_COLUMN, base.OUT_AND_BACK_STROLL_ATTRIBUTE),
    (base.LOOP_STROLL_COLUMN, base.LOOP_STROLL_ATTRIBUTE),
    (base.LOOP_TRIP_DIARY_DISTANCE_COLUMN, base.LOOP_TRIP_DIARY_DISTANCE_ATTRIBUTE),
)


def _require_stroll_marker(locations, loop_switch):
    """Raise ValueError when the loop switch is on but the location frame lacks a column of it.

    Only the day-view location join (braunschweig.synthesis.commute_day.spatial_locations_day) carries
    ``is_out_and_back_stroll``, ``is_loop_stroll`` and ``loop_trip_diary_distance_km``; a pipeline whose
    ``synthesis.population.spatial.locations`` is the plain vendored join drops them, and the plans would
    then carry no ``outAndBackStroll`` at all, so the Java stroll rule would silently never fire, and no
    loop marker or length for the analyses.
    """
    missing = [column for column, _attribute in _LOOP_SWITCH_COLUMNS if column not in locations.columns]
    if loop_switch and missing:
        raise ValueError(
            "%s %s is true, but the location frame (synthesis.population.spatial.locations) has no %s "
            "column(s), so the attribute(s) %s could not be written. Likely cause: the location stage of "
            "this pipeline does not carry them (the plain vendored join instead of "
            "braunschweig.synthesis.commute_day.spatial_locations_day). Alias that stage, or set %s: false."
            % (_LOG_TAG, KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT, missing,
               [attribute for column, attribute in _LOOP_SWITCH_COLUMNS if column in missing],
               KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT))


def _with_bool_stroll_column(locations):
    """``locations`` with the loop switch's columns: both markers as bool columns (False) and the loop
    trip diary length as a float column (NaN), where the frame carries none."""
    if locations is None or len(locations) == 0:
        return locations
    locations = locations.copy()
    for column in (base.OUT_AND_BACK_STROLL_COLUMN, base.LOOP_STROLL_COLUMN):
        if column not in locations.columns:
            locations[column] = False
    if base.LOOP_TRIP_DIARY_DISTANCE_COLUMN not in locations.columns:
        locations[base.LOOP_TRIP_DIARY_DISTANCE_COLUMN] = np.nan
    return locations


def _injected_rows_without_stroll(locations, injected_person_ids):
    """``locations`` with the injected agents' stroll flags set to False (issue #679).

    The stroll markers ``is_out_and_back_stroll`` and ``is_loop_stroll`` come from the secondary
    location stage of the RESIDENTS; the in-commuter frames never carry them, so ``concat_frame``
    leaves them missing on their rows. An injected agent's plan is not solved by that stage and has
    no stroll, so those rows become False (counted in the log). A missing value on a resident row is
    left alone: the writer raises on it. Called only when the columns are present (switch on).
    """
    injected = locations["person_id"].isin(injected_person_ids).to_numpy()
    locations = locations.copy()
    n_injected = int(injected.sum())
    # The loop marker of the same stage (is_loop_stroll) is treated alike: an injected plan has no loop.
    # Its diary length stays NaN on those rows (no attribute).
    for column in (base.OUT_AND_BACK_STROLL_COLUMN, base.LOOP_STROLL_COLUMN):
        filled = locations[column].where(~injected, False)
        if not filled.isna().any():
            filled = filled.astype(bool)
        locations[column] = filled
    logger.info("%s %s and %s set to False on %d/%d location rows of injected agents (in-commuters carry "
                "no stroll)", _LOG_TAG, base.OUT_AND_BACK_STROLL_COLUMN, base.LOOP_STROLL_COLUMN, n_injected,
                len(locations))
    return locations


def execute(context):
    output_path = "%s/population.xml.gz" % context.path()
    enable_urban_parking = bool(context.config("enable_urban_parking"))
    write_income_eur = bool(context.config("write_income_eur"))
    parking_zones_enabled = bool(context.config(KEY_PARKING_ZONES_ENABLED))
    driving_costs_enabled = context.config(_cost_attach.KEY_ENABLED)
    # The vendored load_raw reads the PRE-ASSIGNMENT trips/activities by name; the shim answers
    # those two names with the reporting-day frames instead, so the finished day reaches the
    # writer without the pre-assignment pickles ever being unpickled and dropped (both are full
    # population-sized frames on a 100 % run). Every other stage name it reads goes to the real
    # context unchanged. This happens BEFORE the in-commuter injection below, so the injected
    # frames are aligned against the same schema either way.
    raw = base.load_raw(StageOverrideContext(context, {
        BASE_TRIPS_STAGE: context.stage(DAY_TRIPS_STAGE),
        BASE_ACTIVITIES_STAGE: context.stage(DAY_ACTIVITIES_STAGE),
    }))
    _require_stroll_marker(raw["locations"], context.config(KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT))
    if bool(context.config(KEY_COMMUTE_DAY_STATE_ENABLED)):
        raw["persons"] = attach_commute_day_state(
            raw["persons"], context.stage(STATE_STAGE)["states"])
    else:
        # No column -> matsim.scenario.population.effective_person_fields is unchanged -> no
        # commuteDayState attribute -> byte-identical plans.
        logger.info("%s %s is false -- no commuteDayState attribute is written.",
                    _LOG_TAG, KEY_COMMUTE_DAY_STATE_ENABLED)

    if bool(context.config(KEY_DAY_ABSENCE_ENABLED)):
        raw["persons"] = attach_day_absence_state(
            raw["persons"], context.stage(ABSENCE_STAGE)["absence"])
    else:
        # No column -> matsim.scenario.population.effective_person_fields is unchanged -> no
        # dayAbsenceState attribute -> byte-identical plans.
        logger.info("%s %s is false -- no dayAbsenceState attribute is written.",
                    _LOG_TAG, KEY_DAY_ABSENCE_ENABLED)

    # The resident persons, captured BEFORE the in-commuter merge below, so the parking coverage
    # log can count the injected in-commuters separately and the mean of the residents' cars excludes theirs.
    resident_person_ids = (raw["persons"]["person_id"].to_numpy()
                           if parking_zones_enabled or driving_costs_enabled else None)

    if context.config("cordon_enabled"):
        inc = context.stage("braunschweig.synthesis.incommuters")
        student_inc = context.stage("braunschweig.synthesis.student_incommuters")
        # Loud safety net (CLAUDE.md no-silent-corruption): the student stage's
        # household_id block is offset above the resident+SvB range by a fixed
        # assumption (student_incommuters._ID_OFFSET_ABOVE_RESIDENTS), not a
        # hard dependency on the SvB stage's actual count -- verify the two
        # in-commuter household_id blocks never actually overlap.
        assert_unique_ids([inc["persons"], student_inc["persons"]], "household_id",
                         "braunschweig.matsim.scenario.population (SvB vs student "
                         "in-commuter households)")
        # concat_frame aligns the in-commuter rows onto the RESIDENT columns, so the MATSim subpopulation that
        # only the in-commuter frames carry would be dropped (eqasim-bs#566); the residents get the column
        # first, as missing values, which the writer leaves out (default subpopulation).
        raw["persons"] = _with_subpopulation_column(raw["persons"])
        raw["persons"] = concat_frame(raw["persons"], inc["persons"], "person_id")
        raw["persons"] = concat_frame(raw["persons"], student_inc["persons"], "person_id")
        _require_incommuter_subpopulations(raw["persons"], [inc["persons"], student_inc["persons"]])
        # person_id must be globally unique across residents + both in-commuter
        # sources; unlike household_id this holds even for multi-member resident
        # households, so it is checked on the full merged frame directly.
        assert_unique_ids([raw["persons"]], "person_id",
                         "braunschweig.matsim.scenario.population (merged persons)")
        raw["activities"] = concat_frame(raw["activities"], inc["activities"],
                                         ["person_id", "activity_index"])
        raw["activities"] = concat_frame(raw["activities"], student_inc["activities"],
                                         ["person_id", "activity_index"])
        # The stroll marker is a bool column on the resident frame; an injected frame without it would
        # be reindexed to float NaN and turn the concatenated column float (pandas FutureWarning), so
        # it gets an explicit bool False column first (_injected_rows_without_stroll then only counts).
        inc_locations, student_locations = inc["locations"], student_inc["locations"]
        stroll_column = base.OUT_AND_BACK_STROLL_COLUMN
        if stroll_column in raw["locations"].columns:
            inc_locations = _with_bool_stroll_column(inc_locations)
            student_locations = _with_bool_stroll_column(student_locations)
        raw["locations"] = concat_frame(raw["locations"], inc_locations,
                                        ["person_id", "activity_index"])
        raw["locations"] = concat_frame(raw["locations"], student_locations,
                                        ["person_id", "activity_index"])
        raw["trips"] = concat_frame(raw["trips"], inc["trips"],
                                    ["person_id", "trip_index"])
        raw["trips"] = concat_frame(raw["trips"], student_inc["trips"],
                                    ["person_id", "trip_index"])
        # Both in-commuter sources contribute vehicles (Task 5 review fix): this
        # frame drives the per-person "vehicles" (PersonVehicles) attribute written
        # by add_person below, which MATSim's router uses to resolve a vehicle id
        # per mode -- missing an entry here aborts routing for that agent/mode,
        # exactly like a missing vehicles.xml row (see braunschweig.matsim.scenario
        # .vehicles for the corresponding vehicles.xml merge).
        raw["vehicles"] = concat_frame(raw["vehicles"], inc["vehicles"], "owner_id")
        raw["vehicles"] = concat_frame(raw["vehicles"], student_inc["vehicles"],
                                       "owner_id")
        if base.OUT_AND_BACK_STROLL_COLUMN in raw["locations"].columns:
            raw["locations"] = _injected_rows_without_stroll(
                raw["locations"], pd.concat([inc["persons"]["person_id"], student_inc["persons"]["person_id"]]))

    # Zone-based parking costs (issue #436). Attached AFTER the in-commuter merge so injected
    # in-commuters carry parkingZone / parkingFree exactly like residents. The order is fixed by
    # the data flow: the resident zone is read from the zoned home activities, and the free-parking
    # draw needs the zone of every work/education activity. The module is imported here rather
    # than at module level, so the OFF path never imports it; validate() hashes it by name.
    if parking_zones_enabled:
        import braunschweig.parking.attach as attach

        release = context.stage(ZONES_STAGE)
        zoned_activities = attach.attach_parking_zones(
            raw["activities"], raw["locations"], release["zones"])
        raw["activities"] = _require_attach_result(
            raw["activities"], zoned_activities, PARKING_ZONE_COLUMN, "attach_parking_zones",
            ACTIVITY_KEY_COLUMNS)
        persons_with_zone = attach.attach_resident_zones(
            raw["persons"], raw["activities"], release["tariffs"])
        raw["persons"] = _require_attach_result(
            raw["persons"], persons_with_zone, RESIDENT_PARKING_ZONE_COLUMN,
            "attach_resident_zones", PERSON_KEY_COLUMNS)
        drawn_activities = attach.draw_parking_free(
            raw["activities"], release["tariffs"], release["workplace_shares"],
            int(context.config("random_seed")), shift=float(context.config(KEY_FREE_SHIFT)),
            proxy_classes=_free_draw_options.require_proxy_classes(context.config(KEY_PROXY_CLASSES)),
            campus_free_share=_free_draw_options.require_campus_free_share(context.config(KEY_CAMPUS_FREE_SHARE)))
        raw["activities"] = _require_attach_result(
            raw["activities"], drawn_activities, PARKING_FREE_COLUMN, "draw_parking_free",
            ACTIVITY_KEY_COLUMNS)
        # The resident parking districts (spec Amendment C3): a second layer on the same merged frames. Attached
        # after the zone columns only by convention; neither layer reads the other.
        districted_activities = attach.attach_parking_districts(
            raw["activities"], raw["locations"], release["districts"])
        raw["activities"] = _require_attach_result(
            raw["activities"], districted_activities, PARKING_DISTRICT_COLUMN, "attach_parking_districts",
            ACTIVITY_KEY_COLUMNS)
        persons_with_district = attach.attach_resident_districts(raw["persons"], raw["activities"])
        raw["persons"] = _require_attach_result(
            raw["persons"], persons_with_district, RESIDENT_PARKING_DISTRICT_COLUMN,
            "attach_resident_districts", PERSON_KEY_COLUMNS)
        # The EV exemption of the zones of parking cost zones v3 (spec A5, assumption E1): read from the owner's
        # vehicles AFTER the in-commuter merge, so the in-commuters' cars count like the residents'. With the switch
        # off the function logs and returns the persons unchanged: no column, no attribute.
        ev_exemption_enabled = _require_ev_exemption_flag(context.config(KEY_PARKING_EV_EXEMPTION_ENABLED))
        persons_with_exemption = attach.attach_ev_exemption(raw["persons"], raw["vehicles"], ev_exemption_enabled)
        if ev_exemption_enabled:
            raw["persons"] = _require_attach_result(
                raw["persons"], persons_with_exemption, PARKING_EV_EXEMPT_COLUMN, "attach_ev_exemption",
                PERSON_KEY_COLUMNS)
        _log_parking_coverage(raw["activities"], raw["persons"], resident_person_ids, raw["trips"])
    else:
        # No column -> matsim.scenario.population.effective_activity_fields and
        # effective_person_fields are unchanged -> no parking attribute -> byte-identical plans.
        logger.info("%s %s is false -- no parkingZone, parkingFree, parkingDistrict, residentParkingZone, "
                    "residentParkingDistrict or parkingEvExempt attribute is written.", _PARKING_LOG_TAG, KEY_PARKING_ZONES_ENABLED)

    # Cost per kilometre of the own car (issue #930): from the merged vehicles, all cars of a household still among
    # them (the reduction to one car per owner follows below).
    if driving_costs_enabled:
        car_counts, person_counts = {}, {}
        raw["vehicles"] = _cost_attach.add_vehicle_costs(context, raw["vehicles"], resident_person_ids,
                                                         report=car_counts)
        persons_with_cost = _cost_attach.attach_driving_cost(raw["persons"], raw["vehicles"], report=person_counts)
        raw["persons"] = _require_attach_result(
            raw["persons"], persons_with_cost, _cost_attach.COST_COLUMN, "attach_driving_cost", PERSON_KEY_COLUMNS,
            tag=_LOG_TAG)
        context.set_info("driving_costs", {"cars": car_counts, "persons": person_counts})
    else:
        logger.info("%s %s is false -- no drivingCostPerKm attribute is written.", _LOG_TAG, _cost_attach.KEY_ENABLED)

    # Day-end margin (eqasim-bs#465): after the in-commuter merge, so residents, portal trips and both in-commuter
    # sources follow one rule. Off -> the frames are untouched -> byte-identical plans.
    if context.config(_day_end_margin.KEY_ENABLED):
        raw["activities"], raw["trips"], day_end_report = _day_end_margin.shift_late_days(
            raw["activities"], raw["trips"], bound_s=float(_plan_validation.MAX_PLAN_TIME_SECONDS),
            margin_s=context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S))
        _day_end_margin.log_report(day_end_report)
    else:
        logger.info("%s %s is false -- the days are written with the synthesis times.", _LOG_TAG,
                    _day_end_margin.KEY_ENABLED)

    if context.config("household_vehicle_sharing_enabled"):
        # MATSim PersonVehicles is a mode-to-ID map. Preserve one compatibility
        # entry, the main car if the fleet names one, leaving the full fleet to the native household references.
        raw["vehicles"] = base.driven_vehicles(raw["vehicles"]).drop_duplicates(["owner_id", "mode"])
    df_persons, df_activities, df_trips, df_vehicles = base.prepare_frames(
        raw["persons"], raw["activities"], raw["locations"], raw["trips"], raw["vehicles"])
    return base.write_population(output_path, df_persons, df_activities, df_trips,
                                df_vehicles, enable_urban_parking, context,
                                write_income_eur=write_income_eur)
