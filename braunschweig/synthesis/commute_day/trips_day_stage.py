"""synpp stage: the reporting-day trips table (ADR-0104, issue #244, Phase B Task 4; issue #370, Task 4).

Aliased to ``synthesis.population.trips.final``: the REPORTING-DAY view of the population's day,
built from the pre-assignment ``synthesis.population.trips`` view by
:func:`braunschweig.synthesis.commute_day.plan_replacement.build_day_trips` (which owns every
replacement rule and documents it). The pre-assignment view itself is left untouched, so the
commute distances and primary locations derived from it -- and therefore the ASSIGNED distance
class the state draw depends on -- cannot become circular.

Two independent flags gate what is composed into the reporting day:

* ``commute_day_state_enabled`` (:data:`KEY_ENABLED`) -- the commute-day state/donor replacement
  (ADR-0104, Phase B).
* ``day_absence_enabled`` (:data:`KEY_DAY_ABSENCE_ENABLED`) -- the general day-absence draw
  (issue #370), read from :data:`ABSENCE_STAGE`.

Since issue #123 Task 4 (ADR-0114) the stage also selects the START-TIME model applied to the
SPLICED rows, from the same five ``departure_time_*`` config keys the pre-assignment trip build
(``braunschweig.popsim.trips_stage``) reads -- both must resolve the same model, or a home-office
person's day would follow a different start-time distribution than everybody else's. The receiving
persons' attributes come from the ALREADY declared ``synthesis.population.enriched`` frame (ruling
A-R13), so no second population stage enters this stage's DAG. For ``srv_mapped`` the stage also
builds the model's RANKING CONTEXT (ruling A-R18) from that same enriched frame and the
pre-assignment trips it is already reading: the POPULATION's raw first departures per mapping cell,
so a spliced person's quantile is computed in the population's distribution of their cell instead
of among the few home-office persons replaced in this run.

With BOTH flags FALSE and the morning return of the night shift day
(``braunschweig.shift_days.morning_return_enabled``, issue #709) off, the stage returns the
pre-assignment frame ITSELF (the very same object, not a copy), so the reporting-day view is
byte-identical to the pre-assignment one and the alias is a pure pass-through. With the morning
return on (the production default) it returns a COPY of that frame in which the synthetic return of
every night day with a place has moved to the morning (:func:`_apply_morning_return`). With only one flag on, the other input is replaced by an empty placeholder
(:func:`empty_states` / :func:`empty_matches` / :func:`_empty_donor_trips`, or ``None`` for the
general absence frame) so :func:`build_day_trips` sees a consistent, schema-correct call either
way -- see :func:`execute`.
"""
from __future__ import annotations

import logging
import math
import os

import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.analysis import json_output as _json_output
from braunschweig.calibration import reported_time_precision as _reported_time_precision
from braunschweig.calibration import srv_departure_times as _srv_departure_times
from braunschweig.calibration import srv_plan_structure as _srv_plan_structure
from braunschweig.calibration import work_time_classes as _work_time_classes
from braunschweig.popsim import departure_time_model as _departure_time_model
from braunschweig.popsim import overnight_open_end as _overnight_open_end
from braunschweig.popsim import plan_validation as _plan_validation
from braunschweig.popsim import trips_stage as _trips_stage
from braunschweig.popsim.mid import csv_format as _mid_csv_format
from braunschweig.synthesis import escort_duty as _escort_duty
from braunschweig.popsim.trips_stage import CONTRACT
from braunschweig.synthesis.commute_day import plan_replacement as _plan_replacement
from braunschweig.synthesis.commute_day.plan_replacement import (DepartureTimeSettings,
                                                                 build_day_trips)
from braunschweig.synthesis.shift_days import night_return as _night_return

logger = logging.getLogger(__name__)

_LOG_TAG = "[commute day trips]"

#: Pure modules whose source this stage's cache token must cover (see :func:`validate`): every
#: plan-replacement rule lives in ``plan_replacement``, not here, and since issue #123 Task 4 the
#: replaced rows' start times come from ``departure_time_model``. ``validate()`` hashes these
#: NON-transitively, so the five CROSS-PACKAGE modules ``departure_time_model`` itself imports at
#: module level, and whose content decides the realised times, are named here too: the
#: reporting-precision half widths, the reference table's bin geometry, the harmonised group rule
#: the mapping cell is keyed on, ``plan_validation`` -- whose ``MAX_PLAN_TIME_SECONDS`` is the
#: upper bound the spliced offsets are CLIPPED to on the derounded/srv_mapped branch, so moving it
#: moves this stage's times -- and ``work_time_classes``, the class rules the model's class guard
#: keeps (issue #709, ADR-0224), so a changed class window changes which offset is applied. None of
#: the five is an own-package sibling, so
#: ``tests/test_synpp_helper_hash_invariant.py`` (scoped to own-package siblings) cannot catch a
#: missing one -- this comment is the guard. (``braunschweig.popsim.attributes`` is deliberately
#: absent: only ``persons_from_mid_schema`` reads it, and this stage uses the SYNTHETIC-schema
#: adapter. ``braunschweig.analysis.json_output`` is deliberately absent TOO, for a different
#: reason: it decides only how the :data:`INFO_KEY` diagnostics are RENDERED, never one value of
#: the returned frame, so folding it in would devalidate this stage -- and, at 100 % scale, hours
#: of everything downstream of it -- on a pure formatting change. The price is that a CACHED
#: stage keeps the pipeline.json entry it wrote when it last ran, which is the correct reading of
#: a cached stage anyway.)
# _escort_duty owns the escort-leg rule _plan_replacement reads for its stranded-children
# diagnostic (#425); hashing _plan_replacement alone would not cover an edit to that rule.
# _trips_stage is the declared stage ``braunschweig.popsim.trips_stage`` imported as a library
# (``CONTRACT``): the DAG edge covers its output, not this code (ADR-0194).
# _night_return owns the morning-return rule of the night shift day (issue #709, ADR-0219).
# _work_time_classes is read twice: as the class definition _night_return selects the night days
# by, and as the class rules the departure-time model's class guard keeps (ADR-0224; one of the
# five modules above). Both are cross-package, so the own-package sibling gate cannot catch a
# missing entry.
_HELPER_MODULES = (_plan_replacement, _departure_time_model, _reported_time_precision,
                   _srv_departure_times, _srv_plan_structure, _plan_validation, _escort_duty,
                   _trips_stage, _overnight_open_end, _mid_csv_format, _night_return, _work_time_classes)

#: Helper modules this stage reaches only through FUNCTION-LEVEL imports, hashed by dotted
#: NAME because there is no module object at this file's top level to list above.
#: ``config_keys`` owns every KEY_/DEFAULT_ constant ``configure`` declares and ``execute``
#: reads: a changed DEFAULT_ there changes the parameters this stage's trips were built
#: under while leaving every module the tuple above covers untouched (#327 gate).
_DEFERRED_HELPER_MODULE_NAMES = (
    # Weekend diary matching reuses the RegioStaR-2 mapping.
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.popsim.stratum",
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.popsim.stage.config_keys",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.calibration.srv_distance_targets",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.gravity.friction",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.missing",
    "braunschweig.population.methods",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.resources",
    "data.hts.hts",
    # Declared stages this stage runs as libraries, and their imports (ADR-0194): the DAG edge covers their
    # output, not this code. ``state_stage`` is imported inside ``execute`` (``STATE_COLUMNS``); ``trips_stage``
    # is hashed through ``_HELPER_MODULES`` above. ``braunschweig.analysis.json_output`` stays out on purpose
    # (EXPECTED_UNCOVERED in tests/test_audit_synpp_helper_hash.py).
    "braunschweig.synthesis.commute_day.state_stage",
    "braunschweig.synthesis.commute_day.home_targets",
    "braunschweig.synthesis.day_absence.absence",
    "braunschweig.calibration.srv_absence",
    "braunschweig.calibration.commute_day_state_reference",
    "braunschweig.constants",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.diary_facts",
    "braunschweig.popsim.diary_plan_match",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.sources",
    "braunschweig.popsim.sources.base",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.unused_mid_wege_columns",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.synthesis.commute_day.donor_pool",
    "braunschweig.synthesis.commute_day.matching",
    "braunschweig.synthesis.commute_day.state",
    "data.hts.entd.cleaned",
    "synthesis.population.matched",
)

#: ``context.set_info`` key under which this stage reports its diagnostics (issue #378).
#:
#: synpp persists a stage's info into the working directory's ``pipeline.json``, keyed by that
#: stage's own hash (``"<stage name>__<md5 of its config>"``), and keeps it across runs in which
#: the stage is cached rather than re-executed. That makes it a STRUCTURED, machine-readable home
#: for the R8/R9 counters that ADR-0104 check 4 previously had to quote out of a committed log
#: excerpt -- and it costs nothing, whereas returning the diagnostics alongside the frame would
#: mean either breaking every consumer of the ``synthesis.population.trips.final`` alias or
#: adding a pass-through stage that caches a second copy of the reporting-day trips (3.4 M rows
#: at 100 % scale). ``scripts/extract_commute_day_diagnostics.py`` reads it back.
#:
#: ONE namespaced key holding the whole payload, not one key per counter: synpp's verbose run
#: FLATTENS every stage's info into a single dict, where bare names like ``n_trips_added`` would
#: collide with another stage's.
INFO_KEY = "commute_day_trips_diagnostics"

KEY_ENABLED = "commute_day_state_enabled"
DEFAULT_ENABLED = True

#: General day-absence flag (issue #370): whether the absence stage's persons are removed from the
#: reporting day next to the commute-day ``absent`` ones. Independent of :data:`KEY_ENABLED`.
KEY_DAY_ABSENCE_ENABLED = "day_absence_enabled"
DEFAULT_DAY_ABSENCE_ENABLED = True
#: The general day-absence synpp stage this module reads when :data:`KEY_DAY_ABSENCE_ENABLED` is on.
ABSENCE_STAGE = "braunschweig.synthesis.day_absence.absence_stage"

#: ``commute_day_state`` value whose persons get a donor's day spliced in.
STATE_HOME = "home"
#: Columns :func:`build_day_trips` needs on its ``matches`` argument.
MATCH_COLUMNS = ("person_id", "donor_id", "coarsening_level")

#: The places of the workplaces (issue #709, ADR-0219 decision 9) and the assigned workplaces (the alias
#: of the work assignment, the exchange of ADR-0219 decision 10) the morning return reads while
#: ``braunschweig.shift_days.morning_return_enabled`` is on.
MORNING_RETURN_PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
MORNING_RETURN_WORKPLACES_STAGE = "synthesis.population.spatial.primary.locations"


def validate(context):
    """synpp validation token: structured token over the pure helper modules' sources.

    synpp hashes only THIS module's source, so an edit to a helper module it imports would
    otherwise leave the cached stage output in place although the rules that produced it
    changed. The token folds those sources in, so a helper edit devalidates the stage exactly
    like an edit here (same mechanism as
    ``braunschweig.synthesis.locations.secondary_chainsolvers.validate``).

    A deferred module that fails to import raises rather than being skipped: skipping it
    would keep the stale cache alive exactly when the helper is broken.

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it), plus
    ``files``: the content hash of the SrV departure-time reference when the configured model
    reads it (:func:`braunschweig.popsim.departure_time_model.reference_file_token`; a missing
    table raises), so a rebuilt reference devalidates the spliced days.
    """
    from braunschweig.popsim.stage.config_keys import KEY_DEPARTURE_TIME_MODEL

    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    token["files"] = _departure_time_model.reference_file_token(
        context.config("data_path"), str(context.config(KEY_DEPARTURE_TIME_MODEL)))
    # The morning-departure table of the night shift day (issue #709), hashed by content as git
    # stores it while the morning return is on; a missing table raises at DAG time.
    token["morning_departure_reference"] = None
    if bool(context.config(_night_return.KEY_ENABLED)):
        path = _morning_reference_path(context)
        if not os.path.isfile(path):
            raise RuntimeError(f"{_LOG_TAG} morning-departure reference not found: {path} "
                               f"(set {_night_return.KEY_REFERENCE_PATH})")
        token["morning_departure_reference"] = synpp_tokens.text_file_sha256(path)
    return token


def _morning_reference_path(context) -> str:
    """The morning-departure table: relative to ``data_path``, an absolute path is kept."""
    return os.path.join(str(context.config("data_path")),
                        str(context.config(_night_return.KEY_REFERENCE_PATH)))


def configure(context):
    # All four upstream stages are declared UNCONDITIONALLY (including ABSENCE_STAGE): this is a
    # STABLE declaration list, a local convention of THIS stage, not a limitation of the test
    # harness (corrected wording, final-review fix wave, Important finding 7 -- the recorders
    # used across tests/test_commute_day_stages.py were EXTENDED with config overrides by Tasks
    # 6/7 of the #370 SDD plan, so "the stub cannot record a conditional declare" is no longer an
    # accurate justification for anything written after those tasks). state_stage and
    # home_office_donors_stage were ALREADY declared unconditionally here before this feature
    # existed (KEY_ENABLED's own OFF path is likewise trivial, see execute()), and ABSENCE_STAGE's
    # OFF path (_disabled_frame in absence_stage.py) is equally cheap, so keeping the whole list
    # unconditional avoids a branch here for a stage whose DAG cost when unused is negligible.
    # This is THIS stage's own convention, not a repo-wide rule: sibling consumers of the SAME
    # stages -- braunschweig.analysis.synthesis.plan_structure_vs_srv,
    # braunschweig.analysis.synthesis.work_participation_by_kreis,
    # braunschweig.synthesis.commute_day.output_day, braunschweig.matsim.scenario.population --
    # gate their OWN declarations on the flag in configure(), and that stays legitimate: a
    # workflow that never enables the model there must not carry the donor/state/absence chain in
    # its DAG at all.
    context.stage("synthesis.population.trips")
    context.stage("braunschweig.synthesis.commute_day.state_stage")
    context.stage("braunschweig.synthesis.commute_day.home_office_donors_stage")
    context.stage(ABSENCE_STAGE)
    # Ruling R10 (final-review fix wave, spec 2.1 point 4): declared EXPLICITLY, even though the
    # absence stage above already reads it -- synpp does not transitively expose a dependency's
    # own dependencies, so this stage must declare it itself to pass it on to
    # build_day_trips's escort-coherence diagnostics (n_children_with_absent_escorter).
    context.stage("synthesis.population.enriched")
    context.config("random_seed")
    context.config(KEY_ENABLED, DEFAULT_ENABLED)
    context.config(KEY_DAY_ABSENCE_ENABLED, DEFAULT_DAY_ABSENCE_ENABLED)
    # Departure-time model of the SPLICED rows (issue #123 Task 4, ADR-0114). Declared with the
    # SAME five shared constants braunschweig.popsim.trips_stage declares, so the reporting day
    # and the pre-assignment day it is built from always resolve the same start-time model --
    # two different models would give a home-office person a day drawn from a different
    # start-time distribution than everybody else's.
    #
    # Ruling A-R13: NO synthesis.population.sampled dependency is added for the receiving
    # persons' attributes. synthesis.population.enriched -- already declared above for the
    # escort-coherence diagnostic -- carries the harmonised ``age`` / ``employed`` columns the
    # SYNTHETIC-schema adapter needs, so declaring a second population stage would only widen
    # this stage's DAG for data it already has.
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS, DEFAULT_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS,
        DEFAULT_DEPARTURE_TIME_MIN_MODEL_N, DEFAULT_DEPARTURE_TIME_MIN_REFERENCE_N,
        DEFAULT_DEPARTURE_TIME_MODEL, KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS,
        KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS, KEY_DEPARTURE_TIME_MIN_MODEL_N,
        KEY_DEPARTURE_TIME_MIN_REFERENCE_N, KEY_DEPARTURE_TIME_MODEL,
    )
    context.config(KEY_DEPARTURE_TIME_MODEL, DEFAULT_DEPARTURE_TIME_MODEL)
    context.config(KEY_DEPARTURE_TIME_MIN_REFERENCE_N, DEFAULT_DEPARTURE_TIME_MIN_REFERENCE_N)
    context.config(KEY_DEPARTURE_TIME_MIN_MODEL_N, DEFAULT_DEPARTURE_TIME_MIN_MODEL_N)
    context.config(KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS,
                   DEFAULT_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS)
    # Class guard (issue #709): the trip build declares the same key with the same default.
    context.config(KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS,
                   DEFAULT_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS)
    # Root of the committed reference data; the SrV departure-time reference the "srv_mapped"
    # model maps onto is read from <data_path>/braunschweig/srv in execute().
    context.config("data_path")
    # The night shift day (issue #709, ADR-0219): the places of the places stage and the assigned
    # workplaces are requested whenever the morning return is on, whatever the two flags above
    # say. Only the places are read, never the place weights, so the morning return runs on a
    # buildings release without an approved weights table.
    morning_on = context.config(_night_return.KEY_ENABLED, _night_return.DEFAULT_ENABLED)
    if morning_on:
        context.stage(MORNING_RETURN_PLACES_STAGE)
        context.stage(MORNING_RETURN_WORKPLACES_STAGE)
    limits = {
        _night_return.KEY_MIN_HOME_STAY_S: context.config(
            _night_return.KEY_MIN_HOME_STAY_S, _night_return.DEFAULT_MIN_HOME_STAY_S),
        _night_return.KEY_MAX_UNPLACED_SHARE: context.config(
            _night_return.KEY_MAX_UNPLACED_SHARE, _night_return.DEFAULT_MAX_UNPLACED_SHARE),
        _night_return.KEY_MAX_WITHOUT_PLACE_SHARE: context.config(
            _night_return.KEY_MAX_WITHOUT_PLACE_SHARE, _night_return.DEFAULT_MAX_WITHOUT_PLACE_SHARE),
    }
    if morning_on:
        _morning_return_limits(limits.get)
    context.config(_night_return.KEY_REFERENCE_PATH, _night_return.DEFAULT_REFERENCE_PATH)


def _morning_return_limits(read) -> dict:
    """The three limits of the morning return, read with ``read(key)`` and checked before any day is
    processed (called by :func:`configure` at DAG time and by :func:`_apply_morning_return` first).

    Raises
    ------
    ValueError
        A share limit that is not a finite number in [0, 1], or a minimum home stay that is not a
        finite, non-negative number of seconds. A NaN limit compares false with every share and a
        percentage such as 30 exceeds every share: either would switch the failure check off silently.
    """
    values = {}
    for key, upper in ((_night_return.KEY_MAX_UNPLACED_SHARE, 1.0),
                       (_night_return.KEY_MAX_WITHOUT_PLACE_SHARE, 1.0),
                       (_night_return.KEY_MIN_HOME_STAY_S, math.inf)):
        raw = read(key)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = math.nan
        if not (math.isfinite(value) and 0.0 <= value <= upper):
            bound = "a finite share in [0, 1]" if upper == 1.0 else "a finite, non-negative number of seconds"
            raise ValueError(f"{_LOG_TAG} {key} must be {bound}, got {raw!r}")
        values[key] = value
    return values


def matches_from_states(states):
    """The donor matches carried by the state frame: ``home`` persons with a donor.

    ``braunschweig.synthesis.commute_day.state_stage`` already downgraded every ``home`` person
    WITHOUT a donor to ``at_workplace``, so both conditions together are the state frame's own
    statement of "this person's day is to be replaced by that donor's day" -- re-deriving it here
    from either condition alone would silently diverge from the state stage's decision.
    """
    is_replaced = (states["commute_day_state"] == STATE_HOME) & states["donor_id"].notna()
    return states.loc[is_replaced, list(MATCH_COLUMNS)].reset_index(drop=True)


def empty_states():
    """An empty ``states`` frame with the state stage's own schema, for the commute-OFF path.

    Imported lazily to avoid a module-level import cycle (``state_stage`` does not import this
    module, but importing it from the top level here would still tie both modules' import order
    together unnecessarily for a schema this function alone needs).
    """
    from braunschweig.synthesis.commute_day.state_stage import STATE_COLUMNS
    return pd.DataFrame({column: pd.Series(dtype=object) for column in STATE_COLUMNS})


def empty_matches():
    """An empty ``matches`` frame with :data:`MATCH_COLUMNS`, for the commute-OFF path."""
    return pd.DataFrame(columns=list(MATCH_COLUMNS))


def _empty_donor_trips():
    """An empty ``donor_trips`` frame satisfying :func:`build_day_trips`'s column check.

    Columns: ``donor_id`` plus the CONTRACT columns (minus ``person_id``, which names the
    RECEIVING person, not the donor) plus the donor extras ``euclidean_distance``, ``trip_key``,
    ``is_synthetic_closure``, ``to_own_workplace``, ``followed_by_dropped_leg`` and ``time_imputed`` (issue #709) -- exactly what ``plan_replacement._require_columns`` checks for the
    ``donor_trips`` argument (CONTRACT columns plus ``_DONOR_EXTRA_COLUMNS``). Used only on the
    commute-OFF path, where there are no donors to splice in at all.
    """
    columns = ("donor_id",) + tuple(c for c in CONTRACT if c != "person_id") + (
        "euclidean_distance", "trip_key", "is_synthetic_closure", "to_own_workplace", "followed_by_dropped_leg",
        "time_imputed")
    return pd.DataFrame({column: pd.Series(dtype=object) for column in columns})


def _departure_time_settings(context, persons: pd.DataFrame, trips: pd.DataFrame,
                             n_replaced: int) -> DepartureTimeSettings:
    """Build the :class:`DepartureTimeSettings` for this run from the four declared config keys.

    The SrV reference is loaded through
    :func:`braunschweig.popsim.departure_time_model.load_reference_for_model`, the same helper
    the pre-assignment trip build uses, so a missing file aborts BOTH stages with the same
    message naming the path and the key -- never a silent fall back to the eqasim jitter.
    ``persons`` is the enriched population (ruling A-R13); the plan replacement restricts it to
    the replaced persons itself.

    The RANKING CONTEXT (rulings A-R18 / A-R20) is built here, from the PRE-ASSIGNMENT ``trips``
    view and those same enriched persons. It is the POPULATION's raw first departures per mapping
    cell, so a spliced person's quantile is computed in the population's distribution of their
    cell -- the same base the pre-assignment trip build ranks in -- rather than among the handful
    of home-office persons this run happened to replace. Nothing circular is introduced: the
    context reads only the pre-assignment view's RAW (pre-model) times and the person attributes
    this stage already depends on.

    It is built LAZILY, on two conditions, and the log line says which of them decided:

    * ``srv_mapped`` only -- the two other models rank nothing, and the dispatch REJECTS a context
      they would ignore, exactly as ``load_reference_for_model`` returns no reference for them;
    * ``n_replaced > 0`` -- with nothing spliced the model never runs, so a groupby over the whole
      population's trips would be pure cost.

    The reference is still resolved FIRST and unconditionally: a misconfigured run (an unknown
    model, or ``srv_mapped`` without its committed table) must abort whenever this stage runs at
    all, not only when the state draw happens to produce a replaced person.
    """
    from braunschweig.popsim.stage.config_keys import (
        KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS, KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS,
        KEY_DEPARTURE_TIME_MIN_MODEL_N, KEY_DEPARTURE_TIME_MIN_REFERENCE_N,
        KEY_DEPARTURE_TIME_MODEL,
    )
    model = str(context.config(KEY_DEPARTURE_TIME_MODEL))
    if model not in _departure_time_model.MODELS:
        raise ValueError(
            f"{_LOG_TAG} {KEY_DEPARTURE_TIME_MODEL}={model!r} is not a known departure-time "
            f"model; expected one of {list(_departure_time_model.MODELS)}.")
    # The reference is resolved BEFORE the context is built: a misconfigured run (a missing
    # committed table) must abort on the configuration, not after a groupby over the whole
    # population's trips.
    reference = _departure_time_model.load_reference_for_model(
        context.config("data_path"), model, config_key=KEY_DEPARTURE_TIME_MODEL)
    ranking_context, base_reason = None, "this model ranks nothing"
    if model == _departure_time_model.MODEL_SRV_MAPPED:
        if n_replaced > 0:
            ranking_context = _departure_time_model.build_ranking_context(trips, persons)
        else:
            base_reason = "no person is spliced in this run, so the model never runs"
    settings = DepartureTimeSettings(
        model=model,
        reference=reference,
        min_reference_n=int(context.config(KEY_DEPARTURE_TIME_MIN_REFERENCE_N)),
        min_model_n=int(context.config(KEY_DEPARTURE_TIME_MIN_MODEL_N)),
        max_median_shift_hours=float(context.config(KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS)),
        persons=persons,
        ranking_context=ranking_context,
        keep_work_time_class=bool(context.config(KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS)))
    logger.info("%s departure-time model for the spliced rows: %s (min_reference_n=%d, "
                "min_model_n=%d, max_median_shift_hours=%.2f, keep_work_time_class=%s); "
                "ranking context: %s", _LOG_TAG,
                settings.model, settings.min_reference_n, settings.min_model_n,
                settings.max_median_shift_hours, settings.keep_work_time_class,
                "not built (%s)" % base_reason if ranking_context is None
                else "%d population person(s), for %d person(s) to be spliced"
                     % (len(ranking_context), n_replaced))
    return settings


def _report_info(context, day_trips, commute_on, absence_on, diagnostics, morning_return=None):
    """Report this run's reporting-day diagnostics under :data:`INFO_KEY` (issue #378).

    ``diagnostics`` is :func:`~braunschweig.synthesis.commute_day.plan_replacement.build_day_trips`'
    dict, or ``None`` on the pass-through path where no replacement is performed at all. It stays
    ``None`` there rather than becoming a block of zeros: a reader must be able to tell "this run
    replaced nobody" apart from "this stage never ran", and zero counters would assert the former
    as a measured result (CLAUDE.md "No invented reference values").

    Every value goes through :func:`braunschweig.analysis.json_output.json_safe` first. synpp
    serialises the whole meta with a plain ``json.dump(meta, f)`` once the stage returns, and the
    two failure modes differ: a numpy scalar raises ``TypeError`` there and aborts a 100 % run
    AFTER all of its work, while a ``NaN`` passes (``allow_nan`` defaults true) and writes a bare
    ``NaN`` literal that every strict JSON reader afterwards rejects. ``json_safe`` closes both,
    and is the same strict-JSON rule the analysis side-cars follow, so the two cannot drift.

    ``morning_return`` is the outcome count of the night shift day (:func:`_apply_morning_return`),
    or ``None`` when the morning return is off (for the same reason as ``diagnostics``).
    """
    context.set_info(INFO_KEY, _json_output.json_safe({
        "commute_day_state_enabled": commute_on,
        "day_absence_enabled": absence_on,
        "n_trips_reporting_day": len(day_trips),
        "n_persons_reporting_day": int(day_trips["person_id"].nunique()),
        "diagnostics": diagnostics,
        "morning_return": morning_return,
    }))


def _persons_with_place(context) -> pd.Index:
    """The persons whose assigned workplace has a place (a building inside the region, ADR-0219 decision 9).

    A workplace without a row in the places stage raises: the places stage covers every work
    candidate, so a missing row means a broken join, never "no place".
    """
    work = context.stage(MORNING_RETURN_WORKPLACES_STAGE)[0]
    places = context.stage(MORNING_RETURN_PLACES_STAGE)
    place = places.drop_duplicates("location_id").set_index("location_id")["has_place"]
    unknown = sorted(set(work["location_id"]) - set(place.index), key=str)
    if unknown:
        raise ValueError("%s workplace(s) %s have no row in %s" % (_LOG_TAG, unknown[:5],
                                                                  MORNING_RETURN_PLACES_STAGE))
    has_place = place.loc[work["location_id"]].astype(bool).to_numpy()
    return pd.Index(work["person_id"].to_numpy()[has_place])


def _check_without_place(counts: dict, limit: float) -> None:
    """The fallback rate of the morning return: night days whose workplace has no place keep the return at
    the end of the day. Logged as a rate; warns from a third of ``limit``; raises above ``limit`` and always
    at a share of 1.0, which means the places join is broken rather than that every night worker works
    outside the region."""
    share = _night_return.without_place_share(counts)
    if share is None:
        return
    night_days = counts[_night_return.MOVED] + counts[_night_return.WITHOUT_PLACE] + counts[
        _night_return.NO_DEPARTURE_FITS]
    message = ("%s night days without a place (the return stays at the end of the day): %d of %d (%.1f %%; "
               "%s=%.2f)" % (_LOG_TAG, counts[_night_return.WITHOUT_PLACE], night_days, 100.0 * share,
                             _night_return.KEY_MAX_WITHOUT_PLACE_SHARE, limit))
    if share > limit or share >= 1.0:
        raise ValueError(message + ": above the limit, or no night day has a place; the join of the "
                         "workplaces to the places stage is likely broken")
    (logger.warning if share >= limit / 3.0 else logger.info)(message)


def _apply_morning_return(context, day_trips):
    """The night shift day (issue #709, ADR-0219 decision 13): the synthetic return of a
    night worker's day moves to the morning (:mod:`braunschweig.synthesis.shift_days.night_return`).

    Writes the outcome frame (one row per person of class ``evening``) to
    :data:`~braunschweig.synthesis.shift_days.night_return.OUTCOME_FILE_NAME` in ``context.path()``,
    logs the counts, and raises when the share of eligible persons without a fitting departure
    exceeds ``braunschweig.shift_days.morning_return_max_unplaced_share`` or the share of night days
    without a place exceeds ``braunschweig.shift_days.morning_return_max_without_place_share``
    (:func:`_check_without_place`). The limits are checked first (:func:`_morning_return_limits`),
    before any day is processed. Returns
    ``(trips, counts)``.
    """
    limits = _morning_return_limits(context.config)
    reference = _night_return.load_reference(_morning_reference_path(context))
    trips, outcomes = _night_return.place_closures_in_the_morning(
        day_trips, _persons_with_place(context), reference,
        min_home_stay_s=limits[_night_return.KEY_MIN_HOME_STAY_S],
        random_seed=int(context.config("random_seed")))
    outcomes.to_csv(os.path.join(context.path(), _night_return.OUTCOME_FILE_NAME), index=False)
    counts = _night_return.outcome_counts(outcomes)
    share = _night_return.unplaced_share(counts)
    moved, eligible = counts[_night_return.MOVED], counts[_night_return.MOVED] + counts[_night_return.NO_DEPARTURE_FITS]
    logger.info("%s night days: %d of %d start with a morning return (%s); %d without a place; %d kept "
                "open by the overnight rule; %d evening days closed by a readable departure after midnight "
                "(nothing moved)", _LOG_TAG, moved, eligible,
                "%.1f %%" % (100.0 * moved / eligible) if eligible else "no eligible person",
                counts[_night_return.WITHOUT_PLACE], counts[_night_return.OPEN_BY_OVERNIGHT_RULE],
                counts[_night_return.RETURNED_AFTER_MIDNIGHT])
    _check_without_place(counts, limits[_night_return.KEY_MAX_WITHOUT_PLACE_SHARE])
    limit = limits[_night_return.KEY_MAX_UNPLACED_SHARE]
    if share is not None and share > limit:
        raise ValueError(
            "%s %d of %d night days (%.1f %%) have no fitting departure for a morning return, above "
            "%s=%.2f: the first own trips of these days leave too early for the morning-departure "
            "table, or the table does not fit the day" % (
                _LOG_TAG, counts[_night_return.NO_DEPARTURE_FITS], eligible, 100.0 * share,
                _night_return.KEY_MAX_UNPLACED_SHARE, limit))
    return trips, counts


def execute(context):
    trips = context.stage("synthesis.population.trips")
    commute_on = bool(context.config(KEY_ENABLED))
    absence_on = bool(context.config(KEY_DAY_ABSENCE_ENABLED))
    morning_on = bool(context.config(_night_return.KEY_ENABLED))

    if not commute_on and not absence_on:
        if not morning_on:
            logger.info("%s %s and %s are both false -- the reporting-day trips are the "
                        "pre-assignment trips (%d rows, unchanged).", _LOG_TAG, KEY_ENABLED,
                        KEY_DAY_ABSENCE_ENABLED, len(trips))
            _report_info(context, trips, commute_on, absence_on, None)
            return trips
        # Only the morning return is on: it is applied to a COPY of the pre-assignment frame
        # (the frame of the upstream stage is never modified); no chain repair runs, because
        # the rule keeps the chain of every moved day itself (night_return module docstring).
        logger.info("%s %s and %s are both false -- the reporting-day trips are the "
                    "pre-assignment trips (%d rows) with the morning return of the night days.",
                    _LOG_TAG, KEY_ENABLED, KEY_DAY_ABSENCE_ENABLED, len(trips))
        day_trips, morning_return = _apply_morning_return(context, trips.copy())
        _report_info(context, day_trips, commute_on, absence_on, None, morning_return)
        return day_trips

    # issue #370: the general day-absence frame is independent of the commute-day model, so it is
    # read regardless of commute_on, whenever the absence model itself is on.
    general_absence = context.stage(ABSENCE_STAGE)["absence"] if absence_on else None
    # Ruling R10: always fetched (regardless of either flag) and forwarded to build_day_trips's
    # escort-coherence diagnostics -- cheap (already cached by the absence stage's own
    # dependency) and keeps the diagnostic available whenever this stage actually runs.
    persons = context.stage("synthesis.population.enriched")

    if commute_on:
        state_output = context.stage("braunschweig.synthesis.commute_day.state_stage")
        donor_attributes, donor_trips, _donor_diagnostics = context.stage(
            "braunschweig.synthesis.commute_day.home_office_donors_stage")
        states = state_output["states"]
        matches = matches_from_states(states)
    else:
        # commute_day_state_enabled is false but day_absence_enabled is true: nobody is
        # commute-absent or home-replaced, only the general-absence removal applies. Empty
        # placeholders keep build_day_trips's column contract satisfied without touching the
        # state/donor stage outputs at all (mirrors the identity-pass-through spirit of the
        # commute-OFF path: no commute-day computation is performed).
        states, matches, donor_trips, donor_attributes = (
            empty_states(), empty_matches(), _empty_donor_trips(), None)

    # Resolved on BOTH remaining paths, including the absence-only one where nothing is spliced
    # and the model therefore never runs: a misconfigured model (unknown name, or srv_mapped
    # without its committed reference) must abort whenever this stage runs at all, not only when
    # the state draw happens to produce a replaced person. The ranking context, by contrast, is
    # built only when the match count says at least one day WILL be spliced (ruling A-R20 fix
    # round, review Minor 7) -- it costs a groupby over the whole population's trips and is read
    # by nothing when no chain is replaced.
    departure_time = _departure_time_settings(context, persons, trips, len(matches))
    # Ruling R9: the attributes carry the donor pool's is_immobile flag (no row in the raw MiD
    # Wege file at all), which is what lets build_day_trips tell an EXPECTED immobile donor day
    # apart from a donor_id join failure -- both look like "no rows for this donor" in
    # donor_trips alone. n_trips == 0 is not the decider (see plan_replacement.build_day_trips).
    day_trips, diagnostics = build_day_trips(trips, states, matches, donor_trips,
                                             random_seed=int(context.config("random_seed")),
                                             donor_attributes=donor_attributes,
                                             general_absence=general_absence,
                                             persons=persons,
                                             departure_time=departure_time)
    # Issue #258 (ADR-0174): this stage is the last one that changes chains on the Phase B
    # path (absent days removed, donor days spliced in), so the purpose chain is enforced and
    # asserted here once more, as eqasim's hts.check does after its last cleaning step.
    day_trips = _plan_validation.enforce_purpose_chain_consistency(day_trips, log_tag=_LOG_TAG)
    # The night shift day (issue #709, ADR-0219) runs AFTER the chain repair: replaced and removed
    # days are settled, and the repair cannot silently rewrite a moved day -- the rule keeps the
    # chain of every moved day itself (work -> home first, then the day that starts at home) and
    # raises for a day that does not start at home.
    morning_return = None
    if morning_on:
        day_trips, morning_return = _apply_morning_return(context, day_trips)
    logger.info("%s reporting-day trips: %d rows for %d persons (from %d rows for %d persons); "
                "%s=%s, %s=%s; diagnostics: %s", _LOG_TAG, len(day_trips),
                day_trips["person_id"].nunique(), len(trips), trips["person_id"].nunique(),
                KEY_ENABLED, commute_on, KEY_DAY_ABSENCE_ENABLED, absence_on, diagnostics)
    _report_info(context, day_trips, commute_on, absence_on, diagnostics, morning_return)
    return day_trips
