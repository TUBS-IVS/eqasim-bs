# braunschweig/analysis/analysis_suite.py
"""Collector synpp stage: write all analysis/validation artifacts on every run.

Default-ON. Reuses the existing analysis orchestrators (no reinvented logic).
MATSim-dependent and popsim-dependent sub-analyses are skipped with a loud log
when their inputs are absent; a failing sub-analysis is caught and recorded and
never aborts the (expensive) run. See
docs/superpowers/specs/2026-07-01-auto-analysis-suite-design.md.
"""
from __future__ import annotations

import json
import logging
import traceback
from pathlib import Path

from braunschweig import synpp_tokens
from braunschweig.analysis.matsim_archive import ARCHIVE_PRODUCER_STAGE

LOGGER = logging.getLogger("braunschweig.analysis.analysis_suite")

# Ordering only, read by the synpp fork's run() (ADR-0177): when matsim.output is part of the same
# invocation, execute after it, because execute() reads the archive it writes. Not a dependency, so
# an analysis-only invocation does not recompute the simulation (issue #354, ADR-0101).
_ORDER_AFTER_STAGES = (ARCHIVE_PRODUCER_STAGE,)

KEY_ENABLED = "analysis_suite_enabled"
# Pure signal ("this run has MATSim outputs"), NEVER a stage dependency: the
# sim outputs are read from the <output_path>/matsim_output archive written by
# matsim.output, so an analysis-only invocation never recomputes the simulation
# chain (issue #354; see braunschweig.analysis.matsim_archive).
KEY_INCLUDE_MATSIM = "simwrapper_include_matsim"
KEY_POPULATION_VALIDATION = "analysis_population_validation"
KEY_MID_VALIDATION = "analysis_mid_validation"
KEY_POPSIM_VALIDATION = "analysis_popsim_validation"
KEY_INTEGERIZER_QUALITY = "analysis_integerizer_quality"
KEY_EDUCATION_VALIDATION = "analysis_education_validation"
KEY_HOUSEHOLD_COMPOSITION = "analysis_household_composition"
KEY_DASHBOARD = "analysis_dashboard"
KEY_STUCK_AGENTS = "analysis_stuck_agents"
# Share of stuck residents (fraction, 0-1) above which the stuck analysis warns; default single-sourced from
# stuck_agents.STUCK_WARN_SHARE (ADR-0146).
KEY_STUCK_WARN_SHARE = "analysis_stuck_warn_share"
# Share of the drivers of shared household cars with a failed drive (fraction, 0-1) above which the same analysis warns;
# default single-sourced from stuck_agents.CAR_WARN_SHARE (ADR-0311).
KEY_HOUSEHOLD_CAR_WARN_SHARE = "analysis_household_car_warn_share"
KEY_WORK_DIR = "braunschweig.population.popsim.work_dir"
KEY_METHOD = "braunschweig.population.method"
# True -> the building_type target is validated on the household basis, False -> dwellings
# (mirrors the popsim stage key; default as in the stage).
KEY_BUILDING_TYPE_TO_HOUSEHOLDS = "braunschweig.population.popsim.building_type_targets_to_households"
# The tenure target is validated with the owner households limited to the dwellings of the cell
# when the run limited them (issue #657; mirrors the two popsim stage keys, same defaults; production
# has the limit off because the denoised cell file carries the correction, ADR-0293).
KEY_TENURE_OWNER_LIMITED = "braunschweig.population.popsim.tenure_owner_limited_to_dwellings"
KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE = (
    "braunschweig.population.popsim.tenure_min_households_outside_dwellings")
# The family rows are scored against the run's family controls (issue #659; mirrors the popsim
# stage key, same default).
KEY_FAMILY_CONTROLS = "braunschweig.population.popsim.family_controls"
# The control definitions of #927: the validation and the cell errors use those of the run
# (mirror the popsim stage keys, same defaults).
KEY_BUILDING_TYPE_CONTROL = "braunschweig.population.popsim.building_type_control"
KEY_SEED_RESOLVE_VOCATIONAL_DEGREE = "braunschweig.population.popsim.seed_resolve_vocational_degree"
KEY_LONE_PARENT_FURTHER_ADULT_SHARE = "braunschweig.population.popsim.lone_parent_further_adult_share"
KEY_PRIVATE_HOUSEHOLDS_ONLY = "braunschweig.population.popsim.private_households_only"
KEY_CELLS_100M = "braunschweig.population.popsim.cells_100m_path"
KEY_CELLS_1KM = "braunschweig.population.popsim.cells_1km_path"
KEY_KREIS_CONTROLS = "braunschweig.population.popsim.kreis_controls_dir"
# Issue #96 minor-employment plausibility guard (population_validation). The
# default bound is single-sourced from controls.DEFAULT_MINOR_EMPLOYMENT_MAX_RATE
# (imported lazily where needed to keep stage import light).
KEY_MINOR_EMP_MAX_RATE = "analysis_minor_employment_max_rate"  # fraction, under-15 employed share
KEY_MINOR_EMP_RAISE = "analysis_minor_employment_raise"        # bool: raise vs warn on exceed


#: Hashed by dotted NAME (see :func:`validate`): first the sub-analyses ``configure()`` and
#: ``execute()`` import, then the rest of their import closure.
_DEFERRED_HELPER_MODULE_NAMES = (
    # Weekend diary matching reuses the RegioStaR-2 mapping.
    "braunschweig.popsim.stratum",
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.analysis.population_validation.controls",
    "braunschweig.analysis.population_validation.population_source",
    "braunschweig.analysis.matsim_archive",
    "braunschweig.analysis.population_validation.run_population_validation",
    "braunschweig.analysis.run_mid_validation",
    "braunschweig.analysis.run_household_composition",
    "braunschweig.analysis.popsim_validation.run_popsim_control_validation",
    "braunschweig.analysis.run_integerizer_quality",
    "braunschweig.analysis.run_education_validation",
    # The cache lookup of the education gate and loader (aliased stage names).
    "braunschweig.analysis.synpp_cache",
    "braunschweig.analysis.dashboard.build_dashboard",
    "braunschweig.analysis.stuck_agents",
    # The rest of the import closure: modules the sub-analyses import, whose code this
    # stage runs without importing it itself. The static walk over-approximates (ADR-0136).
    "braunschweig.analysis.dashboard.comparisons",
    "braunschweig.analysis.dashboard.html_template",
    "braunschweig.analysis.dashboard.mid_reference",
    "braunschweig.analysis.dashboard.paths",
    "braunschweig.analysis.dashboard.run_metrics",
    "braunschweig.analysis.dashboard.run_records",
    "braunschweig.analysis.dashboard.spatial_metrics",
    "braunschweig.analysis.fleet_filter",
    "braunschweig.analysis.freight_filter",
    "braunschweig.analysis.integerizer_quality.cell_error",
    "braunschweig.analysis.integerizer_quality.cell_geometry",
    "braunschweig.analysis.integerizer_quality.report",
    "braunschweig.analysis.integerizer_quality.zone_feasibility",
    # The loop-length rule of the dashboard metrics (issue #679).
    "braunschweig.analysis.loop_trip_distances",
    "braunschweig.analysis.noise_bands",
    "braunschweig.analysis.pipeline_trips_file",
    # The per-cell measures of the popsim validation (mean age, persons per household).
    "braunschweig.analysis.popsim_validation.cell_yardstick",
    "braunschweig.analysis.popsim_validation.controls",
    "braunschweig.analysis.population_validation.control_validation",
    "braunschweig.analysis.population_validation.fleet_age_status",
    "braunschweig.analysis.population_validation.fleet_evaluation",
    "braunschweig.analysis.population_validation.geo_export",
    "braunschweig.analysis.population_validation.participation_fit",
    "braunschweig.analysis.population_validation.quality_assessment",
    "braunschweig.analysis.population_validation.trip_coherence",
    "braunschweig.analysis.population_validation.validation_chart",
    "braunschweig.analysis.spatial",
    "braunschweig.data.bbsr.regiostar",  # spatial reads its RegioStaR sheet (ADR-0180)
    "braunschweig.calibration.circuity",
    "braunschweig.calibration.metrics",
    "braunschweig.calibration.business_trips",
    "braunschweig.popsim.diary_facts",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.constants",
    "braunschweig.data.census.households_size_age",
    "braunschweig.data.census.households_type",
    "braunschweig.data.census.population",
    # The popsim validation holds the targets of a 2025 run against the digests of its release (ADR-0314).
    "braunschweig.data.census.release",
    "braunschweig.data.cordon.network",
    # Fleet evaluation uses the canonical catalogue fuel mapping and its imports.
    "braunschweig.data.kba.feasible_fuels",
    "braunschweig.data.kba.fleet_tables",
    "braunschweig.data.kba.hsn_tsn",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.school_distance",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.data.mid.status_by_kreis",
    "braunschweig.gravity.friction",
    # plan_check imports mode_choice_reach (ReachSettings), which imports config_modules (#678).
    "braunschweig.matsim.config_modules",
    "braunschweig.matsim.simulation.mode_choice_reach",
    "braunschweig.matsim.simulation.plan_check",
    "braunschweig.matsim.simulation.plan_check_limits",
    "braunschweig.popsim.attributes",
    # popsim_validation.controls rescales the building-type targets with it (#647).
    "braunschweig.popsim.building_type_targets",
    "braunschweig.popsim.cells",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.control_groups",
    "braunschweig.popsim.control_spec",
    "braunschweig.popsim.controls",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.diary_plan_match",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.folders",
    # Reached through popsim.mid.control_cells (household-less move, #659).
    "braunschweig.popsim.household_less_cells",
    "braunschweig.popsim.kreis_attribute_control",
    "braunschweig.popsim.member_completion",
    # Reached through popsim.control_spec and popsim_validation.controls (minor-child controls, #659).
    "braunschweig.popsim.minor_child_targets",
    "braunschweig.popsim.mid.control_cells",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.popsim.mid.donor",
    "braunschweig.popsim.mid.leg_repairs",
    "braunschweig.popsim.mid.kreis_controls",
    "braunschweig.popsim.mid.participation",
    "braunschweig.popsim.mid_p9",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.ownership_grid",
    "braunschweig.popsim.passenger_availability",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.prepared_cells",
    # popsim_validation.controls takes the persons outside private households out of the cells with it (#938).
    "braunschweig.popsim.private_households",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.seed",
    # popsim_validation.controls limits the owner targets with it (#657).
    "braunschweig.popsim.tenure_targets",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.popsim.zensus_employment_age",
    # population_source joins the check table with it (issue #771).
    "braunschweig.population.check_attributes",
    "braunschweig.population.socioprofessional_class",
    # cell_yardstick takes the 100 m cell id of a home point from home_cell (building_cell_id);
    # the other four are what home_cell itself imports.
    "braunschweig.synthesis.locations.building_typing",
    "braunschweig.synthesis.locations.cell_building_signals",
    "braunschweig.synthesis.locations.home_cell",
    "braunschweig.synthesis.locations.home_matcher",
    "braunschweig.synthesis.locations.home_residuals",
    "braunschweig.synthesis.portal_trips.config_keys",
    "braunschweig.synthesis.vehicles.power",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)

def validate(context):
    """synpp validation token: structured token over the sources of every module this stage runs (#454).

    synpp hashes only THIS module's source, and every sub-analysis here is imported lazily
    inside ``execute()``. Without this token an edit to a sub-analysis would leave the cached
    suite result in place, so the reports would silently describe old code. The modules are hashed by
    dotted NAME, which keeps the stage import light; the closure gate in
    tests/test_audit_synpp_helper_hash.py keeps the list complete (ADR-0136).

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it), plus
    ``files``: the digests of the VG250 archive (dataset id ``vg250_ew``) and of the RegioStaR
    sheet (``regiostar``) that the sub-analyses read
    through ``braunschweig.analysis.spatial``. Without the archive the sub-analyses that need it are
    recorded FAILED and the suite runs on, so a missing one is a logged warning and ``None`` (``spatial.vg250_archive_digest(strict=False)``); with the
    suite disabled the archive is never read and the digest is ``None``.
    """
    token = synpp_tokens.source_token(
        (), _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    from braunschweig.analysis import spatial  # a deferred helper, so source_token imported it already
    token["files"] = (spatial.input_file_digests(strict=False) if context.config(KEY_ENABLED)
                      else dict.fromkeys(spatial.INPUT_DATASET_IDS))
    return token


def configure(context):
    context.config(KEY_ENABLED, True)
    context.config(KEY_POPULATION_VALIDATION, True)
    context.config(KEY_MID_VALIDATION, True)
    context.config(KEY_POPSIM_VALIDATION, True)
    context.config(KEY_INTEGERIZER_QUALITY, True)
    context.config(KEY_EDUCATION_VALIDATION, True)
    context.config(KEY_HOUSEHOLD_COMPOSITION, True)
    context.config(KEY_DASHBOARD, True)
    context.config(KEY_STUCK_AGENTS, True)
    context.config("output_path")
    context.config("sampling_rate")
    context.config(KEY_INCLUDE_MATSIM, False)
    context.config(KEY_WORK_DIR, None)
    context.config(KEY_METHOD, None)
    context.config(KEY_BUILDING_TYPE_TO_HOUSEHOLDS, True)
    from braunschweig.popsim.tenure_targets import DEFAULT_MIN_HOUSEHOLDS_OUTSIDE
    context.config(KEY_TENURE_OWNER_LIMITED, False)
    context.config(KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE, DEFAULT_MIN_HOUSEHOLDS_OUTSIDE)
    context.config(KEY_FAMILY_CONTROLS, "zensus_family5")
    context.config(KEY_BUILDING_TYPE_CONTROL, "own_dwelling")
    context.config(KEY_SEED_RESOLVE_VOCATIONAL_DEGREE, False)
    context.config(KEY_LONE_PARENT_FURTHER_ADULT_SHARE, 0.0)
    context.config(KEY_PRIVATE_HOUSEHOLDS_ONLY, False)
    context.config(KEY_CELLS_100M, None)
    context.config(KEY_CELLS_1KM, None)
    context.config(KEY_KREIS_CONTROLS, "")
    context.config("analysis_working_directory", None)
    from braunschweig.analysis.population_validation.controls import (
        DEFAULT_MINOR_EMPLOYMENT_MAX_RATE,
    )
    context.config(KEY_MINOR_EMP_MAX_RATE, DEFAULT_MINOR_EMPLOYMENT_MAX_RATE)
    context.config(KEY_MINOR_EMP_RAISE, False)
    from braunschweig.analysis.stuck_agents import CAR_WARN_SHARE, STUCK_WARN_SHARE
    context.config(KEY_STUCK_WARN_SHARE, STUCK_WARN_SHARE)
    context.config(KEY_HOUSEHOLD_CAR_WARN_SHARE, CAR_WARN_SHARE)
    if not context.config(KEY_ENABLED):
        return
    context.stage("synthesis.output")


def _run(summary, name, enabled, ready, reason_if_not_ready, fn):
    """Invoke sub-analysis `fn` with RAN/SKIPPED/FAILED logging + summary record."""
    if not enabled:
        LOGGER.info("[analysis_suite] %s: SKIPPED (flag off)", name)
        summary["skipped"].append({"analysis": name, "reason": "flag off"})
        return
    if not ready:
        LOGGER.warning("[analysis_suite] %s: SKIPPED (%s)", name, reason_if_not_ready)
        summary["skipped"].append({"analysis": name, "reason": reason_if_not_ready})
        return
    try:
        fn()
        LOGGER.info("[analysis_suite] %s: RAN", name)
        summary["ran"].append(name)
    except Exception as exc:  # noqa: BLE001 - one broken analysis must not lose the run
        LOGGER.error("[analysis_suite] %s: FAILED: %s\n%s", name, exc, traceback.format_exc())
        summary["failed"].append({"analysis": name, "error": str(exc)})


def _control_gap_text(report):
    """Text naming the controls a validation report could not measure or measured with empty values, or None.

    Reads report["control_coverage"] (ADR-0283): ``not_measured``, and ``empty_values`` for the controls that WERE
    measured (a control with rows that still has persons with an empty value in a column it reads; an unmeasured
    control is named once, as not measured). ``empty_values_not_checked`` is no gap. A runner that returns None, or a
    report without the keys, yields None for the part it lacks: the suite never aborts for a coverage gap.
    """
    coverage = report.get("control_coverage") if isinstance(report, dict) else None
    coverage = coverage or {}
    parts = []
    missing = coverage.get("not_measured") or []
    if missing:
        details = ", ".join(f"{m['control']} ({m['reason']})" for m in missing)
        parts.append(f"{len(missing)} of {coverage['expected']} controls not measured: {details}")
    unmeasured = {m["control"] for m in missing}
    empty = [e for e in coverage.get("empty_values") or [] if e["control"] not in unmeasured]
    if empty:
        details = ", ".join(f"{e['control']} ({e['persons']} persons, {100 * e['share']:.1f} %)" for e in empty)
        parts.append(f"controls measured with empty values: {details}")
    return "; ".join(parts) or None


def execute(context):
    if not context.config(KEY_ENABLED):
        LOGGER.info("[analysis_suite] disabled (%s=False)", KEY_ENABLED)
        return None

    from braunschweig.analysis.population_validation import population_source as PS

    output_path = Path(context.config("output_path"))
    if not list(output_path.glob("*_persons.csv")):
        raise FileNotFoundError(
            f"[analysis_suite] no *_persons.csv in {output_path}; run output malformed")
    prefix = PS._detect_prefix(output_path)

    # MATSim outputs come from the <output_path>/matsim_output archive written
    # by matsim.output (config-derived), never from a stage edge (#354). When
    # the archive is absent, the MATSim-consuming sub-analyses skip LOUDLY with
    # this named reason via the _run readiness contract below.
    from braunschweig.analysis.matsim_archive import (
        archive_missing_reason, resolve_matsim_archive)
    sim_cache = None
    sim_missing_reason = "MATSim not included (simwrapper_include_matsim=False)"
    if context.config(KEY_INCLUDE_MATSIM):
        archive = resolve_matsim_archive(output_path)
        if archive is not None:
            sim_cache = str(archive)
        else:
            sim_missing_reason = archive_missing_reason(output_path)
            LOGGER.warning("[analysis_suite] %s", sim_missing_reason)

    method = context.config(KEY_METHOD)
    is_popsim = bool(method) and "popsim" in str(method)
    work_dir = context.config(KEY_WORK_DIR)
    sampling_rate = float(context.config("sampling_rate"))
    working_directory = context.config("analysis_working_directory")

    summary = {
        "output_path": str(output_path), "prefix": prefix,
        "ran": [], "skipped": [], "failed": [],
    }

    # ExecuteContext.config() takes the key alone; all defaults are declared in
    # configure() (see tests/test_execute_context_config_contract.py).
    def _pop():
        from braunschweig.analysis.population_validation import run_population_validation as R
        argv = ["--run-output-dir", str(output_path), "--prefix", prefix,
                "--minor-employment-max-rate",
                str(context.config(KEY_MINOR_EMP_MAX_RATE))]
        if context.config(KEY_MINOR_EMP_RAISE):
            argv.append("--minor-employment-raise")
        # Student entries (ADR-0211): the popsim stage writes their targets into its stage directory
        # in the synpp working directory, which --run-output-dir does not cover, so the suite names
        # the file. Without it the student fit is skipped and education_18plus stays in the universe
        # fit although the student entries replaced it. Only PopulationSim runs have student entries.
        if is_popsim:
            student_targets, reason = None, "working_directory not set (analysis_working_directory)"
            if working_directory and not Path(working_directory).is_dir():
                reason = f"analysis_working_directory {working_directory} is not a directory"
            elif working_directory:
                student_targets, reason = R.student_targets_candidate(
                    R.popsim_stage_directories(working_directory, recursive=False))
                if student_targets is None:
                    reason += f" in {working_directory}"
                elif not student_targets.is_file():
                    student_targets, reason = None, (
                        f"no {R.STUDENT_TARGETS_FILE} in {student_targets.parent} "
                        "(expected when the run has no student entry)")
            if student_targets is not None:
                LOGGER.info("[analysis_suite] population_validation: student targets %s", student_targets)
                argv += ["--student-targets", str(student_targets)]
            else:
                LOGGER.warning("[analysis_suite] population_validation.student_fit: SKIPPED (%s)", reason)
                summary["skipped"].append({"analysis": "population_validation.student_fit", "reason": reason})
        report = R.run(R._parse_args(argv))
        # The validation catches a failing student fit itself (it logs the error and reports None, or
        # an empty list for a fit without cells), so the suite names it: the targets were given, yet
        # the report carries no student fit.
        if (is_popsim and student_targets is not None and isinstance(report, dict)
                and not report.get("student_participation_fit")):
            kept = report.get("education_18plus_kept_without_steering") or 0
            error = ("the student targets were given but the fit has no rows; see the population_validation "
                     "log (it needs the realised trips, and P_TAET from the population check table beside the "
                     "persons file)")
            if kept:
                error += (f"; {kept} education_18plus row(s) stay in participation_universe_fit.csv "
                          "although that control did not steer the run (report.json: "
                          "education_18plus_kept_without_steering)")
            LOGGER.error("[analysis_suite] population_validation.student_fit: FAILED: %s", error)
            summary["failed"].append({"analysis": "population_validation.student_fit", "error": error})
        # The general validation has source-dependent gaps, so an unmeasured control is a named skip.
        gap = _control_gap_text(report)
        if gap:
            LOGGER.warning("[analysis_suite] population_validation.controls: %s", gap)
            summary["skipped"].append({"analysis": "population_validation.controls", "reason": gap})
    _run(summary, "population_validation",
         context.config(KEY_POPULATION_VALIDATION), True, "", _pop)

    def _mid():
        from braunschweig.analysis import run_mid_validation as R
        argv = ["--output-dir", str(output_path), "--prefix", prefix]
        if sim_cache:
            argv += ["--sim-cache", sim_cache]
        R.main(argv)
    _run(summary, "mid_validation",
         context.config(KEY_MID_VALIDATION), True, "", _mid)
    if context.config(KEY_MID_VALIDATION) and not sim_cache:
        # Without --sim-cache, mid_validation writes no modal split (mode_share_*.csv, the MiD P12_1
        # commute comparison) and logs that only at INFO; record the missing block as a named skip
        # so the summary never claims the whole sub-analysis ran (finding C4, fallback transparency).
        LOGGER.warning("[analysis_suite] mid_validation.modal_split: SKIPPED (%s)", sim_missing_reason)
        summary["skipped"].append({"analysis": "mid_validation.modal_split", "reason": sim_missing_reason})

    def _hh():
        from braunschweig.analysis import run_household_composition as R
        R.main(["--output-dir", str(output_path), "--prefix", prefix])
    _run(summary, "household_composition",
         context.config(KEY_HOUSEHOLD_COMPOSITION), True, "", _hh)

    building_type_control = context.config(KEY_BUILDING_TYPE_CONTROL)

    def _popsim():
        from braunschweig.analysis.popsim_validation import run_popsim_control_validation as R
        basis = "households" if context.config(KEY_BUILDING_TYPE_TO_HOUSEHOLDS) else "dwellings"
        if building_type_control == "surroundings":
            basis = "surroundings"
        argv = ["--run-output-dir", str(output_path), "--prefix", prefix,
                "--building-type-target-basis", basis,
                "--tenure-min-households-outside",
                str(context.config(KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE)),
                "--family-controls", str(context.config(KEY_FAMILY_CONTROLS)),
                "--sampling-rate", str(sampling_rate)]
        for key, option in ((KEY_CELLS_100M, "--cells-100m"), (KEY_CELLS_1KM, "--cells-1km"),
                            (KEY_KREIS_CONTROLS, "--kreis-controls-dir")):
            path = context.config(key)
            if path:
                argv.extend([option, str(path)])
        argv.append("--tenure-owner-limited-to-dwellings"
                    if context.config(KEY_TENURE_OWNER_LIMITED)
                    else "--no-tenure-owner-limited-to-dwellings")
        # always explicit: the CLI defaults are the production values, not the run's
        argv.append("--vocational-from-15" if context.config(KEY_SEED_RESOLVE_VOCATIONAL_DEGREE)
                    else "--no-vocational-from-15")
        argv += ["--lone-parent-further-adult-share",
                 str(context.config(KEY_LONE_PARENT_FURTHER_ADULT_SHARE))]
        argv.append("--private-households-only" if context.config(KEY_PRIVATE_HOUSEHOLDS_ONLY)
                    else "--no-private-households-only")
        report = R.run(R._parse_args(argv))
        # PopulationSim runs are expected to measure every control of the registry: a gap is a failure.
        gap = _control_gap_text(report)
        if gap:
            LOGGER.error("[analysis_suite] popsim_validation.controls: %s", gap)
            summary["failed"].append({"analysis": "popsim_validation.controls", "error": gap})
    _run(summary, "popsim_validation",
         context.config(KEY_POPSIM_VALIDATION), is_popsim, "not a popsim run", _popsim)

    # the controls are evaluated with their MiD expressions, so an ENTD seed cannot be scored
    iq_ready = (context.config(KEY_METHOD) == "popsim_mid" and bool(work_dir) and Path(work_dir).is_dir())
    def _iq():
        from braunschweig.analysis import run_integerizer_quality as R
        argv = ["--work-dir", work_dir, "--output-dir", str(output_path),
                "--building-type-control", str(building_type_control)]
        R.main(argv)
    _run(summary, "integerizer_quality",
         context.config(KEY_INTEGERIZER_QUALITY), iq_ready,
         "not a popsim_mid run, or its work_dir does not exist", _iq)

    # education_validation uniquely reads synpp CACHE stage pickles (named
    # "<stage>__<hash>.p"), not the output dir. Gate on the cache dir existing AND
    # carrying the stages education loads, so an unset/stale/incomplete cache SKIPS
    # cleanly (loud, with the missing stage named) instead of failing red. The gate
    # resolves each required stage as the loader does (synpp_cache: the requested name
    # or its configs/base_bs.yml alias; the PopulationSim configs alias the home stage
    # to braunschweig.synthesis.locations.home_cell, which a name-only glob missed).
    # It runs only when the analysis is on. A cache without a usable home stage is a
    # named skip (education validation not applicable). An unexpected error while
    # resolving (an unreadable config, a bug in synpp_cache) is a code or config error,
    # not a missing input: it is re-raised inside the sub-analysis so that _run logs it
    # at ERROR with its traceback and records it in summary["failed"], and the suite
    # still runs on to the stuck analysis and the dashboard.
    edu_ready, edu_reason, edu_gate_error = False, "", None
    if not context.config(KEY_EDUCATION_VALIDATION):
        pass  # _run records the flag-off skip
    elif not (bool(working_directory) and Path(working_directory).is_dir()):
        edu_reason = "working_directory not set (analysis_working_directory)"
    else:
        try:
            from braunschweig.analysis.run_education_validation import REQUIRED_STAGES as edu_required_stages
            from braunschweig.analysis.synpp_cache import find_cached_stage
            edu_unresolved = [reason for path, reason in (find_cached_stage(working_directory, s)
                                                          for s in edu_required_stages)
                              if path is None]
            edu_ready = not edu_unresolved
            edu_reason = "" if edu_ready else f"education cache not usable ({edu_unresolved[0]})"
        except Exception as exc:  # noqa: BLE001 - re-raised in _edu so _run records it as FAILED
            edu_gate_error = exc
            edu_ready = True
    def _edu():
        if edu_gate_error is not None:
            raise edu_gate_error
        from braunschweig.analysis import run_education_validation as R
        R.main(["--working-directory", str(working_directory),
                "--sampling-rate", str(sampling_rate),
                "--output-dir", str(output_path / "analysis" / "education_validation")])
    _run(summary, "education_validation",
         context.config(KEY_EDUCATION_VALIDATION), edu_ready, edu_reason, _edu)

    # The summary this writes under analysis/stuck/ is reused by the dashboard (run_records.assemble_run_record),
    # so the multi-GB events file is streamed once per suite run; keep this sub-analysis BEFORE the dashboard.
    def _stuck():
        from braunschweig.analysis import stuck_agents as _stuck_module
        _stuck_module.write_stuck_outputs(Path(sim_cache), output_path / "analysis" / "stuck",
                                          warn_share=float(context.config(KEY_STUCK_WARN_SHARE)),
                                          car_warn_share=float(context.config(KEY_HOUSEHOLD_CAR_WARN_SHARE)))
    _run(summary, "stuck_agents",
         context.config(KEY_STUCK_AGENTS), bool(sim_cache), sim_missing_reason, _stuck)

    def _dash():
        import sys as _sys
        from braunschweig.analysis.dashboard import build_dashboard as R
        argv = ["build_dashboard", "--output-dir", str(output_path),
                "--sim-cache", sim_cache, "--sample-rate", str(sampling_rate)]
        old = _sys.argv[:]
        _sys.argv = argv
        try:
            R.main()
        finally:
            _sys.argv = old
    _run(summary, "dashboard",
         context.config(KEY_DASHBOARD), bool(sim_cache), sim_missing_reason, _dash)

    out_summary = output_path / "analysis" / "analysis_suite_summary.json"
    out_summary.parent.mkdir(parents=True, exist_ok=True)
    out_summary.write_text(json.dumps(summary, indent=2))
    LOGGER.info("[analysis_suite] ran=%s skipped=%d failed=%d -> %s",
                summary["ran"], len(summary["skipped"]), len(summary["failed"]), out_summary)
    return str(out_summary)
