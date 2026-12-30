"""synpp stage: the general day-absence state for every person (issue #370, ADR-0110).

Owns only the synpp plumbing and the guards; every rule lives in
:mod:`braunschweig.synthesis.day_absence.absence`. Output ``{"absence": frame, "diagnostics": dict}``
with EXACTLY one row per enriched person (asserted). OFF: every person ``present`` with reason
``disabled``, no reference file is read, diagnostics ``{"enabled": False}`` -- but the frame's
SCHEMA (dtypes) and its derived ``age_band`` / ``household_size_class`` attributes are identical to
the ON path (see :func:`_disabled_frame`), so a consumer never has to branch on the flag.

Escort protection (issue #425, ADR-0110 Amendment 2): with ``day_absence_escort_protection_enabled``
the stage ALSO declares ``synthesis.population.trips`` (the pre-assignment trips) and hands the
persons carrying an escort leg (:func:`braunschweig.synthesis.escort_duty.escort_person_ids`) to
the draw as ineligible for the individual stage. The input is declared ONLY when the flag is on
(the conditional-declaration pattern of :mod:`braunschweig.matsim.scenario.population`), so the
OFF path has exactly the inputs it had before and no new DAG edge.

Student cells (issue #140, ADR-0212 amending ADR-0110): with ``day_absence_student_cells_enabled``
(default ON) the individual stage runs per cell of :mod:`braunschweig.synthesis.day_absence.cells`
-- adult students by home area, the other adults by age band at the non-student rate, the adults of
unknown status (no readable P_TAET) and the persons under 18 by band. The stage then ALSO declares
``synthesis.population.spatial.home.zones`` (the home Kreis of each household) and the home-area key
of Phase 3, and requires ``P_TAET`` in the enriched
persons. The deviation guard and the log line run per cell. OFF: the band draw, byte-identical to
the code before the switch, with the inputs it had before.
"""
from __future__ import annotations

import json
import logging
import numbers
import os

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.calibration import srv_absence
from braunschweig.calibration import srv_absence_employment
from braunschweig.data.education import student_flows_inputs as flows_inputs
from braunschweig.synthesis import escort_duty
from braunschweig.synthesis.day_absence import absence as _absence
from braunschweig.synthesis.day_absence import cells
from braunschweig.synthesis.day_absence import employment_cells
from braunschweig.synthesis.day_absence.absence import (ABSENCE_COLUMNS, DAY_ABSENCE_SEED_OFFSET,
                                                          REASON_DISABLED, STATE_PRESENT, count_far_absences,
                                                          draw_absence, load_absence_reference,
                                                          rate_text, release_far_guardians)

logger = logging.getLogger(__name__)
_LOG_TAG = "[day absence]"
STAGE_NAME = "braunschweig.synthesis.day_absence.absence_stage"
#: Pure modules whose sources this stage's cache token must cover (see :func:`validate`). Both
#: modules are folded in: the draw rule itself lives in :mod:`absence` (the household/individual
#: composition, the overshoot guard), but the age-band edges/labels and the household-size-class
#: top live in :mod:`braunschweig.calibration.srv_absence` (:data:`AGE_BAND_LABELS`,
#: :data:`AGE_BAND_EDGES`, :data:`HOUSEHOLD_SIZE_CLASS_TOP`, :func:`age_band`,
#: :func:`household_size_class`) -- an edit there changes what a person is drawn AGAINST just as
#: much as an edit to :mod:`absence` changes HOW they are drawn, so both must devalidate the cache.
#: :mod:`braunschweig.synthesis.escort_duty` (issue #425) decides WHO is escort-protected, so an
#: edit to the escort-leg definition must devalidate the cache too. The cells path (issue #140) adds
#: :mod:`cells` and the leaf :mod:`braunschweig.data.education.student_flows_inputs`; they enter the
#: token only when the cells are ON (:data:`_CELLS_ONLY_HELPER_MODULES`), so the OFF token holds the
#: modules of the code before the switch (Ruling 10 of the Phase 4 plan).
_HELPER_MODULES = (
    _absence,
    srv_absence,
    escort_duty,
    cells,
    flows_inputs,
    employment_cells,
    srv_absence_employment,
)
_CELLS_ONLY_HELPER_MODULES = (
    cells,
    flows_inputs,
)
#: Issue #419 employment cells: their modules enter the token only with that switch on (and the cells
#: on), so a run with the switch off keeps the token of the code before it.
_EMPLOYMENT_ONLY_HELPER_MODULES = (
    employment_cells,
    srv_absence_employment,
)

#: Hashed by dotted NAME: the rest of this stage's import closure, i.e. the modules its helpers
#: import, whose code this stage runs without importing it itself. The gate in
#: tests/test_audit_synpp_helper_hash.py keeps this list complete (ADR-0136).
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.calibration.srv_distance_targets",
    "braunschweig.calibration.srv_plan_structure",
    "braunschweig.gravity.friction",
    "braunschweig.data.csv_header",
)
#: Imported only through :mod:`braunschweig.data.education.student_flows_inputs` (cells path).
_CELLS_ONLY_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.data.csv_header",
)

#: Pre-assignment trips, declared as an input ONLY when escort protection is on.
TRIPS_STAGE = "synthesis.population.trips"
#: One row per household with its home zone; the home Kreis of the student cells (cells path only).
HOME_ZONES_STAGE = "synthesis.population.spatial.home.zones"

KEY_ENABLED = "day_absence_enabled"
DEFAULT_ENABLED = True
KEY_HOUSEHOLD_STAGE = "day_absence_household_stage_enabled"
DEFAULT_HOUSEHOLD_STAGE = True
#: Issue #425 / ADR-0110 Amendment 2. CODE default False = byte-identical to PR #389 (arm 3);
#: configs/base_bs.yml sets true (the same code-default/config-default split as
#: KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE below).
KEY_ESCORT_PROTECTION = "day_absence_escort_protection_enabled"
DEFAULT_ESCORT_PROTECTION = False
KEY_MAX_BAND_DEVIATION_PP = "day_absence_max_band_deviation_pp"
DEFAULT_MAX_BAND_DEVIATION_PP = 1.0
#: Issue #388: minimum UNCLIPPED household size eligible for the individual residual stage. The
#: CONFIGURED default is 2 (households of size 1 carry the household-stage rate only, since the
#: SrV household-level clustering effect the individual residual corrects for is not well
#: identified for singles); the CODE default in draw_absence() stays 1 for byte-identical legacy
#: behaviour when this stage is bypassed (e.g. a direct absence.draw_absence() call in a test).
KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE = "day_absence_individual_stage_min_household_size"
DEFAULT_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE = 2
#: Issue #140 / ADR-0212: the individual stage per cell (students by home area, other adults by age
#: band at the non-student rate, adults of unknown status and persons under 18 by band) instead of per
#: age band. Default ON.
KEY_STUDENT_CELLS = "day_absence_student_cells_enabled"
DEFAULT_STUDENT_CELLS = True
#: Share of the adults without a readable P_TAET above which the cells path WARNS (the fallback of
#: :func:`braunschweig.synthesis.day_absence.cells.assign_cells`); ASSUMPTION, see
#: :data:`braunschweig.synthesis.day_absence.cells.DEFAULT_MAX_UNREADABLE_P_TAET_SHARE`.
KEY_MAX_UNREADABLE_P_TAET_SHARE = "day_absence_cells_max_unreadable_p_taet_share"
DEFAULT_MAX_UNREADABLE_P_TAET_SHARE = cells.DEFAULT_MAX_UNREADABLE_P_TAET_SHARE
#: Bands (on the cells path: cells) with fewer persons than this are not judged against the
#: deviation guard (sampling noise).
MIN_PERSONS_FOR_BAND_GUARD = 1000
#: The SrV tables every ON run reads (:func:`~braunschweig.synthesis.day_absence.absence.load_absence_reference`);
#: their digests enter the ON token on both paths.
_BAND_TABLES = (
    srv_absence.ABSENCE_BY_AGE_TABLE,
    srv_absence.ABSENCE_HOUSEHOLD_TABLE,
)
#: The SrV tables the cells path reads in addition; their digests enter the token with the cells ON.
_CELLS_TABLES = (
    srv_absence.ABSENCE_BY_AGE_TABLE,
    flows_inputs.PARAMETERS_TABLE,
    flows_inputs.PARAMETERS_BY_AREA_TABLE,
)
#: Subdirectory of ``data_path`` holding the committed SrV reference tables.
SRV_SUBDIR = ("braunschweig", "srv")
KEY_JOINT = "day_absence_joint_far_enabled"
#: Far no-travel rule of the commute-day state (issue #357). It makes more far commuters absent, so this stage
#: keeps one of them at home where a child would otherwise be left alone. Declared with the joint accounting only.
KEY_FAR_NO_TRAVEL = "commute_day_far_no_travel_enabled"
#: Accounting of the far commuters in the stage folder; written with that rule on only.
REPORT_NAME = "absence_stage_report.json"
#: Issue #419 test: adults who are not students drawn by employment status
#: (:mod:`braunschweig.synthesis.day_absence.employment_cells`). Applies only on the cells path. Default
#: ON (house rule for new features); configs/base_bs.yml switches it off until the owner adopts it.
KEY_EMPLOYMENT_CELLS = "day_absence_employment_cells_enabled"
DEFAULT_EMPLOYMENT_CELLS = True
#: Share of those adults of unknown employment status above which the employment cells WARN; ASSUMPTION,
#: see :data:`braunschweig.synthesis.day_absence.employment_cells.DEFAULT_MAX_UNKNOWN_SHARE`.
KEY_MAX_UNKNOWN_EMPLOYMENT_SHARE = "day_absence_employment_cells_max_unknown_share"
_EMPLOYMENT_TABLES = (srv_absence_employment.ABSENCE_BY_EMPLOYMENT_TABLE,)
INITIAL_PRIMARY = "braunschweig.locations.synthesis.initial_primary"


def validate(context):
    """synpp validation token: structured token over the pure helper modules' sources.

    synpp hashes only THIS module's source, so an edit to a helper module it imports would
    otherwise leave the cached stage output in place although the rules that produced it changed.
    The token folds those sources in, so a helper edit devalidates the stage exactly like an edit
    here (same mechanism as ``braunschweig.synthesis.commute_day.state_stage.validate``).

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it). With the stage
    ON the token is ``{"helpers": ..., "srv_files": ...}``: the CRLF-neutral digests of every SrV
    table the draw reads (:data:`_BAND_TABLES` on both paths, plus :data:`_CELLS_TABLES` with the
    student cells ON), so a rebuilt table devalidates the stage; a missing table stops the run at DAG
    time. With the cells ON the cells helpers also join the modules; with the cells OFF the modules
    are those of the code before the switch. With the stage OFF no file is read and the token is the
    module token alone.
    """
    cells_on = _cells_on(context)
    employment_on = _employment_on(context)
    excluded = (() if cells_on else _CELLS_ONLY_HELPER_MODULES) + (
        () if employment_on else _EMPLOYMENT_ONLY_HELPER_MODULES)
    helper_modules = tuple(module for module in _HELPER_MODULES if module not in excluded)
    deferred_names = _DEFERRED_HELPER_MODULE_NAMES if cells_on else tuple(
        name for name in _DEFERRED_HELPER_MODULE_NAMES if name not in _CELLS_ONLY_DEFERRED_HELPER_MODULE_NAMES)
    helpers = synpp_tokens.source_token(helper_modules, deferred_names, stage_label=__name__ + ".validate()")
    if not context.config(KEY_ENABLED):
        return helpers
    srv_dir = os.path.join(str(context.config("data_path")), *SRV_SUBDIR)
    files = {}
    for name in dict.fromkeys((*_BAND_TABLES, *(_CELLS_TABLES if cells_on else ()),
                               *(_EMPLOYMENT_TABLES if employment_on else ()))):
        path = os.path.join(srv_dir, name)
        if not os.path.isfile(path):
            raise RuntimeError(f"{_LOG_TAG} {KEY_ENABLED} is true but the SrV table {name} is missing: {path}")
        files[name] = synpp_tokens.text_file_sha256(path)
    return {"helpers": helpers, "srv_files": files}


def _cells_on(context) -> bool:
    """The cells path runs only when the stage itself and the cells switch are both on."""
    return bool(context.config(KEY_ENABLED)) and bool(context.config(KEY_STUDENT_CELLS))


def _employment_on(context) -> bool:
    """The employment cells refine the cells, so they run only on the cells path with their switch on."""
    return _cells_on(context) and bool(context.config(KEY_EMPLOYMENT_CELLS))


def configure(context):
    context.stage("synthesis.population.enriched")
    context.config("random_seed")
    context.config("data_path")
    context.config(KEY_ENABLED, DEFAULT_ENABLED)
    if context.config(KEY_JOINT, False):
        if not context.config(KEY_ENABLED):
            raise ValueError("Joint far accounting requires general day absence")
        context.stage(INITIAL_PRIMARY)
        context.config(KEY_FAR_NO_TRAVEL, False)
    context.config(KEY_HOUSEHOLD_STAGE, DEFAULT_HOUSEHOLD_STAGE)
    context.config(KEY_MAX_BAND_DEVIATION_PP, DEFAULT_MAX_BAND_DEVIATION_PP)
    context.config(KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE, DEFAULT_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE)
    # The trips are needed only to find escort legs; declare them -- and the DAG edge -- only on
    # the ON path (issue #425), so the OFF path keeps exactly the inputs it had before.
    context.config(KEY_ESCORT_PROTECTION, DEFAULT_ESCORT_PROTECTION)
    # Both flags, so the declaration matches exactly what execute() reads: with day_absence_enabled
    # false execute returns before ever touching the trips, and the edge would be dead weight.
    if context.config(KEY_ENABLED) and context.config(KEY_ESCORT_PROTECTION):
        context.stage(TRIPS_STAGE)
    # Issue #140: the home zones, the home areas and the fallback bound only on the cells path, so
    # the OFF path keeps its inputs (plus the switch itself) and gains no DAG edge.
    context.config(KEY_STUDENT_CELLS, DEFAULT_STUDENT_CELLS)
    if _cells_on(context):
        context.stage(HOME_ZONES_STAGE)
        context.config(flows_inputs.KEY_HOME_AREA_KREISE, flows_inputs.default_home_area_kreise())
        context.config(KEY_MAX_UNREADABLE_P_TAET_SHARE, DEFAULT_MAX_UNREADABLE_P_TAET_SHARE)
    context.config(KEY_EMPLOYMENT_CELLS, DEFAULT_EMPLOYMENT_CELLS)
    if _employment_on(context):
        context.config(KEY_MAX_UNKNOWN_EMPLOYMENT_SHARE, employment_cells.DEFAULT_MAX_UNKNOWN_SHARE)


def _disabled_frame(persons):
    """OFF-path frame: schema- and attribute-identical to the ON-path frame, without any I/O.

    ``household_size_class`` and ``age_band`` are derived with the SAME pure helpers
    :func:`~braunschweig.synthesis.day_absence.absence.draw_absence` itself calls
    (:func:`braunschweig.calibration.srv_absence.household_size_class` /
    :func:`~braunschweig.calibration.srv_absence.age_band`), so the OFF frame's dtypes never drift
    from the ON frame's -- a consumer must be able to treat the two paths identically (this is the
    schema-stability rule the OFF path must not violate).

    Unlike the ON path (:func:`~braunschweig.synthesis.day_absence.absence.draw_absence`, which
    RAISES on a missing age), a missing age here stays ``NaN`` in ``age_band`` rather than failing:
    the OFF path must never fail on data the ON path would reject. A non-zero count is logged.
    """
    household_sizes = persons.groupby("household_id")["person_id"].transform("size").to_numpy()
    household_size_class = srv_absence.household_size_class(household_sizes)
    age_band = srv_absence.age_band(persons["age"])
    n_missing_age = int(age_band.isna().sum())
    if n_missing_age > 0:
        logger.warning("%s %s is false -- %d/%d persons have no age and get age_band = NaN on the "
                       "disabled path (the enabled path would raise on this).", _LOG_TAG, KEY_ENABLED,
                       n_missing_age, len(persons))
    return pd.DataFrame({
        "person_id": persons["person_id"].to_numpy(), "household_id": persons["household_id"].to_numpy(),
        "day_absence_state": STATE_PRESENT, "age_band": age_band.to_numpy(),
        "household_size_class": household_size_class,
        "p_household": 0.0, "p_individual": 0.0, "reason": REASON_DISABLED})[list(ABSENCE_COLUMNS)]


def _validate_individual_stage_min_household_size(raw_value):
    """Validate ``day_absence_individual_stage_min_household_size``: a genuine integer >= 1.

    ``int(raw_value)`` alone would silently TRUNCATE a non-integral float (e.g. ``2.7`` -> ``2``),
    hiding a likely configuration typo (CLAUDE.md "fail early", "no silent fallbacks") -- only a
    ``numbers.Integral`` (covers plain ``int`` AND numpy integer types such as ``numpy.int64``, e.g.
    when a config value has round-tripped through a numpy/pandas-backed loader; never ``bool``,
    which is technically an ``int`` subtype but not a meaningful household-size count) or a
    ``float``/``numpy.floating`` with no fractional part (e.g. ``2.0``) is accepted.
    """
    error = ValueError(f"{_LOG_TAG} {KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE} must be an integer >= 1, "
                       f"got {raw_value!r}")
    if isinstance(raw_value, bool) or not isinstance(raw_value, (numbers.Integral, numbers.Real)):
        raise error
    if not isinstance(raw_value, numbers.Integral) and not float(raw_value).is_integer():
        raise error
    value = int(raw_value)
    if value < 1:
        raise error
    return value


def execute(context):
    """Draw the general day-absence state of every enriched person.

    Diagnostics keys on the ON path: ``enabled`` plus every key of
    :func:`braunschweig.synthesis.day_absence.absence.draw_absence` (``n_persons``,
    ``n_households``, ``n_absent_household``, ``n_absent_individual``, ``n_absent_total``,
    ``share_absent_total``, ``share_absent_in_fully_absent_households``, ``n_bands_overshoot``,
    ``n_bands_unreachable``, ``household_stage``, ``individual_stage_min_household_size``,
    ``n_persons_ineligible_individual_stage``, ``n_persons_ineligible_household_size``,
    ``n_persons_escort_protected``, ``by_band``, ``by_size_class``) plus ``n_band_guard_hits`` (see
    the deviation guard below) and ``escort_protection`` (the flag as read, issue #425). On the OFF
    path: ``{"enabled": False}`` only.

    Escort protection (issue #425): when ``day_absence_escort_protection_enabled`` is true the
    pre-assignment trips are read and every person with an escort leg becomes ineligible for the
    individual stage. Fallback transparency: the protected share is logged as a rate, and an EMPTY
    escort set next to a NON-EMPTY trips table WARNS -- that combination is the "escort purpose is
    off in the synthetic trips" defect class ``commute_day.state_stage`` warns about, not a
    population that escorts nobody.

    Student cells (issue #140, ADR-0212; ``day_absence_student_cells_enabled``): the frame gains
    ``absence_cell``; the diagnostics carry ``by_cell`` and ``n_cells_overshoot`` /
    ``n_cells_unreachable`` in place of the two band counts (``by_band`` stays as a report, see
    :func:`~braunschweig.synthesis.day_absence.absence.draw_absence`), ``n_cell_guard_hits`` in place
    of ``n_band_guard_hits``, ``student_cells`` (True), ``area_of_kreis`` (the home area of each
    Kreis) and the fallback count ``n_adults`` / ``n_adults_unreadable_p_taet`` /
    ``share_adults_unreadable_p_taet`` (adults of unknown status, drawn in ``<band>`` at the band's
    rate of all persons). A population without ``P_TAET`` is refused naming the key, and a household
    without a home zone raises (a broken join, no fallback).

    Far commuters (``day_absence_joint_far_enabled``): the result carries ``far_ids``, the commuters who are away
    without being in the absence frame, and the diagnostics their accounting (``joint``, ``combined_rate``,
    ``additional_far``). With ``commute_day_far_no_travel_enabled`` the persons of
    :func:`~braunschweig.synthesis.day_absence.absence.release_far_guardians` leave ``far_ids`` for
    ``far_released_ids``; the accounting then counts the remaining far set and ``joint`` their number
    (``released_for_child``) and the cells or bands in which they and the whole absent households exceed the reference rate
    (``units_without_slots``, all also in :data:`REPORT_NAME`; the overshoot count of the draw is from before the release). Their absence slots stay empty, and the general absence is not redrawn.
    """
    persons = context.stage("synthesis.population.enriched")
    for column in ("person_id", "household_id", "age"):
        if column not in persons.columns:
            raise ValueError(f"{_LOG_TAG} synthesis.population.enriched lacks {column!r}")
    if not bool(context.config(KEY_ENABLED)):
        logger.info("%s %s is false -- every one of the %d persons is present.", _LOG_TAG, KEY_ENABLED, len(persons))
        return {"absence": _disabled_frame(persons), "diagnostics": {"enabled": False}}
    student_cells = bool(context.config(KEY_STUDENT_CELLS))
    if student_cells and "P_TAET" not in persons.columns:
        raise ValueError(f"{_LOG_TAG} {KEY_STUDENT_CELLS} is true but synthesis.population.enriched has no "
                         "'P_TAET' column: the student cells need the activity code of the popsim_mid "
                         f"pipeline. Set {KEY_STUDENT_CELLS}: false to draw by age band.")
    random_seed = int(context.config("random_seed"))
    household_stage = bool(context.config(KEY_HOUSEHOLD_STAGE))
    max_dev_pp = float(context.config(KEY_MAX_BAND_DEVIATION_PP))
    individual_stage_min_household_size = _validate_individual_stage_min_household_size(
        context.config(KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE))
    escort_protection = bool(context.config(KEY_ESCORT_PROTECTION))
    reference = load_absence_reference(os.path.join(str(context.config("data_path")), *SRV_SUBDIR))
    logger.info("%s parameters: household_stage=%s, %s=%d, %s=%s, random_seed=%d (+%d offset), reference "
                "bands %s, sizes %s", _LOG_TAG, household_stage, KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE,
                individual_stage_min_household_size, KEY_ESCORT_PROTECTION, escort_protection, random_seed,
                DAY_ABSENCE_SEED_OFFSET, {b: round(v, 4) for b, v in reference.p_absent_by_band.items()},
                {k: round(v, 4) for k, v in reference.p_all_absent_by_size.items()})
    escort_protected_person_ids = None
    if escort_protection:
        trips = context.stage(TRIPS_STAGE)
        escort_protected_person_ids = escort_duty.escort_person_ids(trips)
        if not escort_protected_person_ids and len(trips) > 0:
            logger.warning("%s %s is true but NO person carries an %r leg although the trips table has %d "
                           "rows -- this almost always means the escort purpose is OFF in the synthetic "
                           "trips, not that nobody escorts; the gate is inert in this run.", _LOG_TAG,
                           KEY_ESCORT_PROTECTION, escort_duty.ESCORT_PURPOSE, len(trips))
    cell_rates = person_cells = area_of_kreis = None
    employment_counts = None
    if student_cells:
        area_of_kreis, cell_rates, person_cells = _student_cells(context, persons)
    # The P_TAET fallback counters below are read on the cells of assign_cells, before the employment cells
    # refine them: count_adults recognises only band, adult: and student: cells (#840 review).
    base_person_cells = person_cells
    if _employment_on(context):
        table = employment_cells.load_employment_table(
            os.path.join(str(context.config("data_path")), *SRV_SUBDIR))
        person_cells, employment_rates, employment_counts = employment_cells.refine_cells(
            person_cells, persons, table,
            max_unknown_share=float(context.config(KEY_MAX_UNKNOWN_EMPLOYMENT_SHARE)))
        cell_rates = {**cell_rates, **employment_rates}
        logger.info("%s employment cells ON (%s): rates (SrV) %s", _LOG_TAG, KEY_EMPLOYMENT_CELLS,
                    {cell: round(rate, 4) for cell, rate in employment_rates.items()})
    else:
        logger.info("%s employment cells: DISABLED (%s=%s, student cells %s); adults who are not students "
                    "are drawn per age band (ADR-0212 behaviour)", _LOG_TAG, KEY_EMPLOYMENT_CELLS,
                    bool(context.config(KEY_EMPLOYMENT_CELLS)), student_cells)
    rng = np.random.RandomState(random_seed + DAY_ABSENCE_SEED_OFFSET)
    far_ids = context.stage(INITIAL_PRIMARY)["far_ids"] if context.config(KEY_JOINT) else None
    absence, diagnostics = draw_absence(persons, reference, rng, household_stage=household_stage,
                                        individual_stage_min_household_size=individual_stage_min_household_size,
                                        escort_protected_person_ids=escort_protected_person_ids,
                                        cell_rates=cell_rates, cells=person_cells, far_person_ids=far_ids)
    assert len(absence) == len(persons) and not absence["person_id"].duplicated().any(), (
        f"{_LOG_TAG} the absence frame must carry exactly one row per person")
    # The deviation guard runs over the units the draw targets: the cells, or the age bands.
    unit_noun, by_unit = ("cell", diagnostics["by_cell"]) if student_cells else ("band", diagnostics["by_band"])
    released_ids = None
    if far_ids is not None and context.config(KEY_FAR_NO_TRAVEL):
        released_ids = release_far_guardians(persons, absence, far_ids)
        n_far_drawn, released = len(far_ids), set(released_ids)
        far_ids = [person_id for person_id in far_ids if person_id not in released]
        diagnostics["joint"] = {**count_far_absences(absence, diagnostics, far_ids),
                                "released_for_child": len(released_ids),
                                "units_without_slots": sum(
                                    entry["realised_household_rate"] * entry["n"] + entry["additional_far"]
                                    > entry["reference_rate"] * entry["n"] for entry in by_unit.values())}
        with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8") as file:
            json.dump({"far_drawn": n_far_drawn, "joint": diagnostics["joint"]}, file, indent=2)
        logger.info("%s far commuters: %d/%d (%.2f%%) stay at home instead of being absent, because a child would "
                    "be left without a present adult; %d remain absent. In %d %ss they and the whole absent households "
                    "still exceed the reference rate (the overshoot warnings above were written before)",
                    _LOG_TAG, len(released_ids), n_far_drawn,
                    100.0 * len(released_ids) / max(n_far_drawn, 1), len(far_ids),
                    diagnostics["joint"]["units_without_slots"], unit_noun)
    n_guard_hits = 0
    for band, cell in by_unit.items():
        # Compact per-band line (final-review fix wave, MINOR finding 5): includes
        # n_eligible_present so the individual-stage eligibility gate's effect on each band is
        # visible even when the deviation guard below does not fire.
        # The residual probability of the individual stage joins the line (it is NaN for a band drawn
        # in several cells, whose band entry is a report only).
        logger.info("%s %s %s: realised %s vs reference %.2f%% (n=%d, n_eligible=%d, residual_p=%.6f)", _LOG_TAG,
                    unit_noun, band, rate_text(cell), 100.0 * cell["reference_rate"], cell["n"],
                    cell["n_eligible_present"], cell["residual_p"])
        if cell["n"] >= MIN_PERSONS_FOR_BAND_GUARD:
            realised = cell.get("combined_rate", cell["realised_rate"])
            deviation_pp = 100.0 * (realised - cell["reference_rate"])
            if abs(deviation_pp) > max_dev_pp:
                n_guard_hits += 1
                logger.warning("%s %s %s realised %.2f%% vs reference %.2f%% (%.2f pp, n=%d) exceeds %s=%.2f pp",
                               _LOG_TAG, unit_noun, band, 100 * realised, 100 * cell["reference_rate"],
                               deviation_pp, cell["n"], KEY_MAX_BAND_DEVIATION_PP, max_dev_pp)
    # Fallback-transparency logging for the individual-stage eligibility gate (issue #388, CLAUDE.md
    # "no silent fallbacks"): a per-size-class realised-vs-SrV comparison and the ineligible share.
    for size_class, cell in diagnostics["by_size_class"].items():
        # The rate beside the SrV rate counts the far commuters when they are accounted for jointly; delta_pp of the
        # diagnostics stays the difference of the general absence alone.
        delta_pp = 100.0 * (cell.get("combined_rate", cell["realised_rate"]) - cell["reference_rate"])
        logger.info("%s size %d: realised %s vs SrV %.2f%% (delta %.2f pp, n=%d)", _LOG_TAG,
                   size_class, rate_text(cell), 100.0 * cell["reference_rate"], delta_pp, cell["n"])
    n_total = diagnostics["n_persons"]
    n_ineligible = diagnostics["n_persons_ineligible_individual_stage"]
    n_by_size = diagnostics["n_persons_ineligible_household_size"]
    n_by_escort = diagnostics["n_persons_escort_protected"]
    ineligible_rate = n_ineligible / n_total if n_total else float("nan")
    if escort_protection:
        logger.info("%s %d/%d (%.2f%%) persons are present but ineligible for the individual stage: %d by "
                   "household size below %s=%d, %d by escort protection", _LOG_TAG, n_ineligible, n_total,
                   100.0 * ineligible_rate, n_by_size, KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE,
                   individual_stage_min_household_size, n_by_escort)
    else:
        # An inactive gate is not named, so an OFF-path log never suggests escort protection ran.
        logger.info("%s %d/%d (%.2f%%) persons are present but ineligible for the individual stage "
                   "(household size below %s=%d)", _LOG_TAG, n_ineligible, n_total,
                   100.0 * ineligible_rate, KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE,
                   individual_stage_min_household_size)
    if escort_protection:
        # Fallback-transparency rate for the escort gate on its own (issue #425).
        n_present = n_total - diagnostics["n_absent_household"]
        # n_by_escort is the gate's MARGINAL effect (escort leg, not already excluded by household
        # size), which is what "how much did this gate change" means; the wording says so, because
        # "present persons with an escort leg" alone would be a larger, different number.
        logger.info("%s escort protection: %d/%d present persons (%.2f%%) are excluded from the "
                   "individual stage by escort protection (escort leg, not already excluded by "
                   "household size)", _LOG_TAG, n_by_escort, n_present,
                   100.0 * n_by_escort / max(n_present, 1))
    diagnostics = dict(diagnostics)
    diagnostics["enabled"] = True
    diagnostics["escort_protection"] = escort_protection
    if student_cells:
        n_adults, n_unknown_status = cells.count_adults(base_person_cells)
        diagnostics["student_cells"] = True
        diagnostics["area_of_kreis"] = dict(area_of_kreis)
        diagnostics["n_cell_guard_hits"] = n_guard_hits
        # The fallback of assign_cells (adults without a readable P_TAET, drawn at their band's rate).
        diagnostics["n_adults"] = n_adults
        diagnostics["n_adults_unreadable_p_taet"] = n_unknown_status
        diagnostics["share_adults_unreadable_p_taet"] = n_unknown_status / n_adults if n_adults else float("nan")
        if employment_counts is not None:
            diagnostics["employment_cells"] = employment_counts
    else:
        diagnostics["n_band_guard_hits"] = n_guard_hits
    result = {"absence": absence, "diagnostics": diagnostics}
    if far_ids is not None:
        result["far_ids"] = far_ids
    if released_ids is not None:
        result["far_released_ids"] = released_ids
    return result


def _student_cells(context, persons):
    """``(area_of_kreis, cell_rates, cells)`` of the cells path (issue #140, ADR-0212).

    The home Kreis of every person is the Kreis of the household's home zone
    (:func:`braunschweig.data.education.student_flows_inputs.home_kreis_by_household`, which raises
    on a household outside the region); a person whose household has no home zone raises -- a broken
    ``household_id`` join, not a person without a Kreis.
    """
    area_of_kreis = flows_inputs.area_by_kreis(context.config(flows_inputs.KEY_HOME_AREA_KREISE),
                                               flows_inputs.ZGB_KREISE)
    home_kreis = flows_inputs.home_kreis_by_household(context.stage(HOME_ZONES_STAGE))
    kreis = persons["household_id"].map(home_kreis)
    n_without = int(kreis.isna().sum())
    if n_without:
        raise ValueError(f"{_LOG_TAG} {n_without}/{len(persons)} persons live in a household without a home zone "
                         f"in {HOME_ZONES_STAGE}; first household_ids "
                         f"{persons.loc[kreis.isna(), 'household_id'].unique()[:5].tolist()}")
    srv_dir = os.path.join(str(context.config("data_path")), *SRV_SUBDIR)
    cell_rates = cells.load_cell_reference(srv_dir, area_of_kreis)
    person_cells = cells.assign_cells(persons.assign(kreis=kreis.to_numpy()), area_of_kreis,
                                      max_unreadable_share=float(context.config(KEY_MAX_UNREADABLE_P_TAET_SHARE)))
    logger.info("%s student cells: home areas %s; cell rates (SrV) %s", _LOG_TAG, area_of_kreis,
                {cell: round(rate, 4) for cell, rate in cell_rates.items()})
    return area_of_kreis, cell_rates, person_cells
