"""The MiD completed-donor build, extracted from ``braunschweig.popsim.stage``.

Member completion + weekend-plan match are a sampling-independent, controls-
independent piece of the popsim_mid workflow: they depend ONLY on the MiD donor
data, the random seed, the seed day-filter, and the weekend-plan-match flag. This
module isolates that build so it can run as its own synpp stage (Tier B2) and be
shared across ALL runs via the cache_share store, instead of being recomputed
inside ``popsim.stage`` on every fresh cache.

Byte-identity is mandatory: member completion (``mid.load_completed_donor``) and
weekend-plan match (``weekend_plan_match.reassign_weekend_plan_sources``) share
ONE seeded RNG instance ``np.random.RandomState(random_seed + 74513)`` and MUST be
called in this exact order with that exact instance.

The diary plan match (``diary_plan_match.reassign_diaryless_plan_sources``, issue
#365, plan-structure-fix Task 3) and the plan-source diary fact attachment
(``diary_facts.attach_plan_source_facts``) run AFTER member completion + weekend
match, in that order, CONTINUING the same seeded RNG instance -- they are new
steps appended to the byte-identity contract above, never inserted before or
between the existing two. The stage now also depends on the MiD Wege (trip)
  table (``mid.load_mid_wege``) and the scientific flags that ``configure()`` declares
(among them diary_plan_match, exclude_holiday_plan_sources, exclude_rbw_legs,
drop_leading_arrive_home_leg, diary_match_hard_employment and
donor_match_fine_child_age_bands, which applies to member completion and the weekend
match as well and is therefore read regardless of diary_plan_match);
  ``braunschweig.performance.donor_matching`` additionally selects the default-ON
  prepared matching kernel without changing model behavior;
it remains sampling- and controls-independent, so it is still shareable across
runs via the cache_share store. The eight ``src_*`` plan-source fact columns are
attached to ``persons`` ALWAYS (even with diary_plan_match OFF) -- they are
facts about the plan source's diary, not behaviour, so the OFF path stays
byte-identical only in ``source_H_ID``/``source_P_ID``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Union

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.popsim import attributes, diary_facts, diary_plan_match
from braunschweig.popsim.mid import donor as mid_donor
from braunschweig.popsim import passenger_availability
from braunschweig.popsim import seed as seedmod
from braunschweig.popsim import weekend_plan_match

logger = logging.getLogger(__name__)

# RNG offset shared by member completion, weekend-plan match AND the diary plan
# match. Kept disjoint from the +74511 attribute-imputation stream in
# popsim.stage.build_persons. Must NOT change: it defines the donor draw
# (byte-identity contract).
COMPLETION_RNG_OFFSET = 74513
KEY_PERFORMANCE_DONOR_MATCHING = "braunschweig.performance.donor_matching"

# Filename of the weekend-plan-match trace persisted into this stage's cache dir.
WEEKEND_TRACE_FILE = "weekend_plan_match_trace.parquet"
# Filename of the diary-plan-match trace persisted into this stage's cache dir.
DIARY_TRACE_FILE = "diary_plan_match_trace.parquet"

# synpp hashes only THIS file's own source; every own-package sibling helper that
# shapes the donor build must therefore be folded into validate()'s token, or
# editing the sibling silently reuses this stage's stale cached output (same
# hazard documented in braunschweig.popsim.trips_stage.validate(), whose pattern
# this mirrors). diary_facts / diary_plan_match / weekend_plan_match and the MiD
# donor loaders (mid_donor) are bound module-level names in this file;
# member_completion is reached only transitively (via
# mid_donor.load_completed_donor -> member_completion.complete_members) and is not
# imported here directly, so it is named and imported lazily inside validate().
# seedmod (braunschweig.popsim.seed) is included because it OWNS WEEKDAY_KERNWO, the
# constant diary_plan_match.build_realisable_pool filters the remap donor pool with:
# changing it changes which donors this stage can draw from, so it must devalidate
# this stage's cache like any other build input.
_HELPER_MODULES = (
    diary_facts,
    diary_plan_match,
    passenger_availability,
    seedmod,
    weekend_plan_match,
    # braunschweig.popsim.mid.donor, whose load_completed_donor / load_mid_wege ARE this
    # stage's build. Imported from the submodule rather than through the popsim.mid package,
    # whose __init__ would pull every MiD submodule into this token (ADR-0136).
    mid_donor,
)
_DEFERRED_HELPER_MODULE_NAMES = (
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.popsim.member_completion",
    # Leaf module holding the KEY_* names AND (since issue #374) the DEFAULT_* values this
    # stage's configure() declares its plan-structure options with. Imported inside
    # configure()/execute() to avoid a heavy top-level import of the popsim stage package, and
    # hashed here for the same reason braunschweig.popsim.trips_stage hashes it: a renamed key or
    # a changed declared default must not serve a donor built under the old option surface.
    "braunschweig.popsim.stage.config_keys",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.calibration.business_trips",
    "braunschweig.popsim.mid.leg_repairs",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.stratum",
    "braunschweig.popsim.time_imputation",
    # time_imputation reads the MiD next-day rule (mid_next_day_offsets) from work_time_classes (issue #709).
    "braunschweig.calibration.work_time_classes",
    "braunschweig.popsim.trips",
    "braunschweig.population.methods",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.resources",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)


@dataclass
class CompletedDonor:
    """The completed MiD donor frames plus the build reports.

    ``households`` / ``persons`` are the attribute donor tables that feed BOTH the
    PopulationSim seed (via ``mid.project_completed_seed``) and the expansion (via
    ``assembly.build_persons``) -- ONE completion pass, so seed and expansion share
    the same fillers. The reports are returned so the consumer can ``set_info`` the
    fill rates on the run even when this stage is served from cache.
    """
    households: pd.DataFrame
    persons: pd.DataFrame
    completeness_report: seedmod.CompletenessReport
    completion_report: object
    weekend_report: Optional[object]
    diary_report: Optional[object] = None


def _build_diary_compatibility(households, persons, wege, facts, *, diary_plan_match_on,
                               exclude_holidays, exclude_rbw_legs, drop_leading_arrive_home_leg):
    """Snapshot each real respondent's own diary before plan-source remapping."""
    real = persons.loc[~persons["member_imputed"].astype(bool)]
    keys = pd.MultiIndex.from_frame(real[["H_ID", "P_ID"]])
    if not keys.is_unique or real[["H_ID", "P_ID"]].isna().any().any():
        raise ValueError("completed_donor: diary compatibility requires unique, non-null respondent keys")

    regions = real["H_ID"].map(households.set_index("H_ID")["RegioStaR7"])
    if regions.isna().any():
        raise ValueError("completed_donor: real diary respondent has no original household spatial type")

    classes = attributes.diary_match_classes(real["P_TAET"], real["HP_ALTER"])
    drivers = diary_facts.private_car_driver_diary_keys(
        wege, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
    )
    lookup = classes.assign(
        kernwo=real["kernwo"],
        RegioStaR7=regions,
        drives_private_car=keys.isin(drivers),
    )
    eligible = lookup["kernwo"].isin(seedmod.WEEKDAY_KERNWO)
    if diary_plan_match_on:
        own_sources = real[["H_ID", "P_ID"]].rename(columns={"H_ID": "source_H_ID", "P_ID": "source_P_ID"})
        lookup["diary_reason"] = diary_plan_match.classify_plan_sources(
            own_sources, real, facts, exclude_rbw_legs=exclude_rbw_legs,
            exclude_holidays=exclude_holidays, drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        )
        eligible &= lookup["diary_reason"].isin(
            [diary_plan_match.REASON_KEEP, diary_plan_match.REASON_KEEP_IMMOBILE],
        )
    lookup["eligible_weekday"] = eligible
    lookup.index = keys
    return lookup


def build_completed_donor(
    mid_dir: Union[str, Path],
    *,
    random_seed: int,
    seed_day_filter: Optional[Sequence[int]],
    weekend_plan_match_on: bool,
    trace_path: Optional[Union[str, Path]] = None,
    diary_plan_match_on: bool = True,
    exclude_holiday_plan_sources: bool = True,
    exclude_rbw_legs: bool = True,
    drop_leading_arrive_home_leg: bool = True,
    diary_match_hard_employment: bool = True,
    donor_match_fine_child_age_bands: bool = True,
    passenger_availability_enabled: bool = False,
    driver_preference_enabled: bool = False,
    diary_trace_path: Optional[Union[str, Path]] = None,
    precompute_matching: bool = True,
    donor_match_passenger_access: bool = True,
    donor_match_lift_free_never_passenger: bool = True,
    donor_match_student_status: bool = False,
    donor_match_education_role: bool = False,
    student_fallback_warn_share: Optional[float] = None,
    leg_repairs: Optional[dict] = None,
) -> CompletedDonor:
    """Build the completed MiD donor frames (member completion + weekend match +
    diary plan match), and attach the plan-source diary facts.

    Parameters
    ----------
    mid_dir:
        Directory with ``MiD2023_Haushalte.csv`` / ``MiD2023_Personen.csv`` /
        ``MiD2023_Wege.csv``.
    random_seed:
        Pipeline random seed. The single completion RNG is seeded with
        ``random_seed + COMPLETION_RNG_OFFSET``.
    seed_day_filter:
        The seed day filter when weekend-plan match is OFF (``None`` -> the loader's
        weekday default (1,2,3); an empty iterable -> no day filter). IGNORED when
        ``weekend_plan_match_on`` is True (that forces ALL reporting days, because
        the match needs weekend reporters in the donor).
    weekend_plan_match_on:
        When True, keep ALL reporting days and remap weekend reporters' plan sources
        to a matched weekday household; persist the trace to ``trace_path``.
    trace_path:
        Where to write the weekend-plan-match trace parquet (only when matching is
        on and a path is given). ``None`` -> trace not persisted (e.g. unit tests).
    diary_plan_match_on:
        When True (default), remap the plan source of any person whose source has
        no realisable MiD diary to a matched weekday donor with one
        (``diary_plan_match.reassign_diaryless_plan_sources``). REQUIRES the MiD
        person column ``mobil`` always, and ``feiertag`` additionally when
        ``exclude_holiday_plan_sources`` is True (fails fast BEFORE the Wege table
        is loaded, see below; ``mobil_diff`` is an optional diagnostic column that
        diary_plan_match never reads, so it is NOT required). OFF is byte-identical
        in ``source_H_ID``/``source_P_ID`` to today; the ``src_*`` fact columns are
        still attached (see below).
    exclude_holiday_plan_sources:
        When True (default) and ``diary_plan_match_on``, treat a plan source
        reported on a public holiday (``feiertag == 1``) as not realisable and
        remap it (SrV reference days exclude public holidays). Ignored when
        ``diary_plan_match_on`` is False.
    exclude_rbw_legs:
        When True (default) and ``diary_plan_match_on``, treat a plan source whose
        diary consists only of rbW summary legs as not realisable and remap it.
        Ignored when ``diary_plan_match_on`` is False.
    drop_leading_arrive_home_leg:
        When True (default) and ``diary_plan_match_on``, drop a diary's leading
        arrive-home leg when counting direct legs, and remap a plan source whose
        diary becomes empty after the drop. Ignored when ``diary_plan_match_on``
        is False.
    leg_repairs:
        ``config_keys.mid_leg_repair_options(context)``: the repairs the loader applies to
        the MiD Wege table (issue #375). None (default) reads the delivery as is.
    diary_match_hard_employment:
        When True (default) and ``diary_plan_match_on``, the ``employed`` match key
        is NEVER relaxed while re-drawing a plan source, so a person can only
        inherit the diary of a donor of their own employment class (issue #368).
        Ignored when ``diary_plan_match_on`` is False. Only the diary match is
        affected: the weekend-plan match above keeps the unconstrained ladder, and
        ``match_person`` draws exactly ONE weighted value per call either way, so the
        shared completion RNG stream is unchanged (byte-identity contract above).
    donor_match_fine_child_age_bands:
        When True (default), the fine child bands (6-9 / 10-13 instead of one 6-13 band)
        are used wherever THIS stage matches a person to a MiD donor by age, so a
        primary-school child can no longer inherit a 13-year-old's school day
        (issue #386). That is all THREE matchers of the donor build, not only the diary
        match: member completion's mirror role matching
        (``member_completion._match_present_members``), the weekend match's household
        member alignment (``weekend_plan_match.align_members``) plus its person-level
        fallback and mixed-household sweep, and the diary match's re-draw. Unlike the
        other diary flags it is therefore NOT ignored when ``diary_plan_match_on`` is
        False -- the first two matchers run regardless.
        None of the three consumes a different NUMBER of rng values under the fine
        bands (``align_members`` and ``_match_present_members`` draw none and return the
        same number of pairs; ``match_person`` draws exactly one per call), so the shared
        completion RNG stream stays at the same position and the byte-identity contract
        above is intact -- the flag changes WHICH donor is assigned, never the draw
        sequence.
    diary_trace_path:
        Where to write the diary-plan-match trace parquet (only when matching is
        on and a path is given). ``None`` -> trace not persisted (e.g. unit tests).
    precompute_matching:
        Prepare invariant person donor features and candidate indexes once per
        matching pool. ``False`` retains the executable repeated-filter baseline.
    donor_match_passenger_access:
        When True (default) AND ``passenger_availability_enabled`` (the only case in
        which the loader reads ``P_VAUTO``), the weekend match and the diary match keep
        the person's passenger access class (``P_VAUTO`` "never" or not) when they give
        it another respondent's diary (ADR-0162, eqasim-bs#465): a person whose own
        answer is "never a car passenger" must not inherit a day with lifts that the
        mode choice then cannot offer. A soft key (relaxed after the licence); the
        surviving crossings are counted and logged by
        :func:`count_passenger_class_crossings`. Same rng contract as the fine bands:
        the assignment changes, the draw sequence does not.
    donor_match_lift_free_never_passenger:
        When True (default) and the passenger key above is effective, a "never" passenger
        prefers a donor whose handed-over diary has no car-passenger trip
        (``passenger_availability.car_passenger_diary_keys``), in both plan matches
        (ADR-0166): the class key alone still hands a lift to a "never" person when the
        donor household has no "never" member in the age band or when a "never" donor
        reports a lift themselves. The persons that keep a lift in another respondent's
        diary are counted and logged as a rate. Same rng contract: the assignment
        changes, the draw sequence does not.
    donor_match_student_status:
        When True (A1 of the student design, ADR-0211; the production config default is ON, this
        function's own default is False so a bare call keeps the pre-A1 build), a household with a
        student aged 18 or older, a student member and a student person target prefer a student
        donor in the weekend match and the diary match, a key relaxed last. Every other target keeps
        its candidate set and every call still draws exactly once, so only the donor of the student
        targets (and of the other members of their household) changes, never the draw sequence. The
        students re-drawn, the share with a student donor (primary) and the share relaxed to a
        non-student donor (fallback) are counted per match path in the reports
        (``student_counts``), logged, and published as run info by :func:`student_run_info`.
    donor_match_education_role:
        Require compatible actual diary respondents in the enabled weekend and
        diary correction passes. The MiD stage defaults to True; direct callers opt in.
    student_fallback_warn_share:
        Share of student targets relaxed to a non-student donor, per path, above which the build
        logs a WARNING. ``None`` (default) = no bound set; the log says so. A path on which no student target
        got a student donor is a WARNING whatever the bound (the primary method is then broken). Ignored
        without ``donor_match_student_status``.

    Notes
    -----
    The MiD Wege (trip) table is loaded (``mid.load_mid_wege``) and its per-person
    diary facts (``diary_facts.compute_diary_facts``) computed UNCONDITIONALLY,
    regardless of ``diary_plan_match_on``: the eight ``src_*`` plan-source fact
    columns (``diary_facts.FACT_COLUMNS`` prefixed ``src_``) are attached to
    ``persons`` ALWAYS -- they are facts about the plan source's diary, not
    behaviour, so the OFF path stays byte-identical only in ``source_H_ID`` /
    ``source_P_ID`` (and downstream plans), not in the input files read. On the
    real MiD delivery, loading the full Wege table takes roughly a minute and
    ~2 GB; acceptable for a once-per-run shared stage. The ``mobil``/``feiertag``
    presence check therefore runs BEFORE this load (fail fast, not after paying
    for it). The eight ``src_*`` columns propagate unchanged into the synthetic
    persons frame downstream (``assembly.build_persons``); this is intentional --
    later tasks consume them there.
    """
    # ONE seeded RNG, shared by member completion, weekend match AND the diary plan
    # match (byte-identity).
    completion_rng = np.random.RandomState(random_seed + COMPLETION_RNG_OFFSET)
    # Weekend-plan match needs weekend reporters in the donor, so it forces ALL kernwo
    # days, overriding seed_day_filter (mirrors stage.execute exactly).
    day_filter = seedmod.ALL_REPORTING_KERNWO if weekend_plan_match_on else seed_day_filter

    passenger_key = bool(donor_match_passenger_access and passenger_availability_enabled)
    if donor_match_passenger_access and not passenger_availability_enabled:
        logger.info("[completed_donor] donor_match_passenger_access is on but the MiD passenger availability is "
                    "off (P_VAUTO is not loaded): the plan-source matchers run without the passenger key")
    lift_free_never = bool(donor_match_lift_free_never_passenger and passenger_key)
    if donor_match_lift_free_never_passenger and not passenger_key:
        logger.info("[completed_donor] donor_match_lift_free_never_passenger is on but the passenger key is not "
                    "effective: the plan-source matchers run without the lift-free preference")

    households, persons, completeness_report, completion_report = mid_donor.load_completed_donor(
        mid_dir, completion_rng=completion_rng, day_filter_values=day_filter,
        fine_child_age_bands=donor_match_fine_child_age_bands,
        include_passenger_availability=passenger_availability_enabled,
        include_driver_preference=driver_preference_enabled,
    )

    # Fail fast BEFORE the ~1 min / ~2 GB Wege load below (R9): mobil is required
    # whenever the diary plan match runs; feiertag is required ONLY when holiday
    # exclusion is active (that is the only consumer of it, diary_plan_match.
    # classify_plan_sources). mobil_diff is an optional diagnostic column that
    # diary_plan_match never reads, so it is deliberately NOT required here.
    if diary_plan_match_on:
        required_mobility_cols = ["mobil"] + (["feiertag"] if exclude_holiday_plan_sources else [])
        missing_mobility_cols = [c for c in required_mobility_cols if c not in persons.columns]
        if missing_mobility_cols:
            raise KeyError(
                f"[completed_donor] diary_plan_match requires MiD person column(s) {missing_mobility_cols} "
                "(see mid.donor.MID_PERSON_OPTIONAL_COLS); the MiD delivery in "
                f"{mid_dir} lacks them -- set braunschweig.population.popsim.diary_plan_match: false "
                "to run without the diary plan match."
            )

    # Load Wege before the weekend pass only when its matching inputs require them.
    use_diary_compatibility = donor_match_education_role and (weekend_plan_match_on or diary_plan_match_on)
    wege = mid_donor.load_mid_wege(mid_dir, **(leg_repairs or {})) if lift_free_never or use_diary_compatibility else None
    facts = None
    compatibility_kwargs = {}
    if use_diary_compatibility:
        facts = diary_facts.compute_diary_facts(wege)
        compatibility_kwargs["diary_compatibility"] = _build_diary_compatibility(
            households, persons, wege, facts, diary_plan_match_on=diary_plan_match_on,
            exclude_holidays=exclude_holiday_plan_sources, exclude_rbw_legs=exclude_rbw_legs,
            drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        )
    car_passenger_diaries = (passenger_availability.car_passenger_diary_keys(wege)
                             if lift_free_never else None)

    # The student arguments are passed ONLY when the key is on, so the call (and its test doubles) is exactly
    # the pre-A1 call with the key off.
    student_kwargs = (dict(student_key=True, student_fallback_warn_share=student_fallback_warn_share)
                      if donor_match_student_status else {})
    if donor_match_student_status:
        logger.info("[completed_donor] donor_match_student_status on: student targets prefer a student donor "
                    "in the weekend and the diary match; fallback warn bound %s",
                    "not set (report only)" if student_fallback_warn_share is None
                    else f"{student_fallback_warn_share:.3f}")

    weekend_report = None
    if weekend_plan_match_on:
        # completion_rng is DELIBERATELY shared with member completion above: the two
        # draws form one entangled seeded stream -- do NOT reseed it.
        persons, weekend_trace, weekend_report = weekend_plan_match.reassign_weekend_plan_sources(
            households, persons, rng=completion_rng,
            fine_child_age_bands=donor_match_fine_child_age_bands,
            precompute_matching=precompute_matching,
            passenger_key=passenger_key,
            car_passenger_diaries=car_passenger_diaries,
            **student_kwargs,
            **compatibility_kwargs,
        )
        if trace_path is not None:
            weekend_trace.to_parquet(trace_path)
        logger.info("[completed_donor] weekend_plan_match: %s", weekend_report)

    logger.info(
        "[completed_donor] built %d households / %d persons "
        "(member completion: %d households filled, %d persons added; completeness %.3f).",
        len(households), len(persons),
        completion_report.n_households_filled, completion_report.n_persons_added,
        completeness_report.completeness_rate,
    )

    # Diary facts are derived from the MiD Wege table UNCONDITIONALLY (needed both
    # for the diary plan match below AND for the src_* fact columns attached
    # unconditionally further down -- see the docstring Notes).
    if wege is None:
        wege = mid_donor.load_mid_wege(mid_dir, **(leg_repairs or {}))
    if facts is None:
        facts = diary_facts.compute_diary_facts(wege)

    diary_report = None
    if diary_plan_match_on:
        # completion_rng is DELIBERATELY shared with member completion + weekend
        # match above: all three draws form ONE entangled seeded stream -- do NOT
        # reseed it.
        persons, diary_trace, diary_report = diary_plan_match.reassign_diaryless_plan_sources(
            persons, persons, facts, rng=completion_rng,
            exclude_rbw_legs=exclude_rbw_legs,
            exclude_holidays=exclude_holiday_plan_sources,
            drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
            hard_employment=diary_match_hard_employment,
            fine_child_age_bands=donor_match_fine_child_age_bands,
            precompute_matching=precompute_matching,
            passenger_key=passenger_key,
            car_passenger_diaries=car_passenger_diaries,
            **student_kwargs,
            **compatibility_kwargs,
        )
        if diary_trace_path is not None:
            diary_trace.to_parquet(diary_trace_path)
        logger.info("[completed_donor] diary_plan_match: %s", diary_report)

    if "P_VAUTO" in persons.columns:
        n_foreign, n_crossed = count_passenger_class_crossings(persons)
        logger.info("[completed_donor] passenger access class (P_VAUTO never vs not) differs between person and "
                    "plan source for %d of %d persons with another respondent's diary (%.2f%%); passenger key %s",
                    n_crossed, n_foreign, 100.0 * n_crossed / max(n_foreign, 1), "on" if passenger_key else "off")

    # src_* plan-source fact columns are attached ALWAYS (facts, not behaviour).
    persons = diary_facts.attach_plan_source_facts(persons, facts)
    if passenger_availability_enabled:
        persons = passenger_availability.attach_car_passenger_diary_evidence(
            persons, wege
        )
        log_never_passenger_foreign_lifts(persons, lift_free_never=lift_free_never)

    return CompletedDonor(
        households=households,
        persons=persons,
        completeness_report=completeness_report,
        completion_report=completion_report,
        weekend_report=weekend_report,
        diary_report=diary_report,
    )


#: The student match paths of :func:`student_run_info`, in report order: the three weekend paths, then the diary
#: re-draw.
STUDENT_RUN_INFO_PATHS = (*weekend_plan_match.STUDENT_PATHS_WEEKEND, "diary_plan_match")


def student_run_info(weekend_report, diary_report) -> dict:
    """Run info of the A1 student match counts (ADR-0211), per match path: ``donor_match_student_<path>_targets``,
    ``..._student_donor_share`` (primary) and ``..._fallback_share``. A share is ``None`` when the path had no
    student target. Empty when neither report carries ``student_counts`` (the switch is off), so the run info of
    the OFF build is unchanged."""
    by_path = {}
    if weekend_report is not None and weekend_report.student_counts:
        by_path.update(weekend_report.student_counts)
    if diary_report is not None and diary_report.student_counts is not None:
        by_path["diary_plan_match"] = diary_report.student_counts
    info = {}
    for path in STUDENT_RUN_INFO_PATHS:
        if path in by_path:
            counts = by_path[path]
            info[f"donor_match_student_{path}_targets"] = counts.n_student_targets
            info[f"donor_match_student_{path}_student_donor_share"] = counts.student_donor_share
            info[f"donor_match_student_{path}_fallback_share"] = counts.fallback_share
    return info


def diary_compatibility_run_info(weekend_report, diary_report) -> dict:
    """Expose compatible draw counts only for passes running the compatibility rule."""
    return {
        f"donor_match_education_role_{path}_{outcome}": getattr(counts, outcome)
        for report in (weekend_report, diary_report)
        for path, counts in getattr(report, "compatibility_draw_counts", {}).items()
        for outcome in ("attempted", "matched", "exhausted")
    }


def count_passenger_class_crossings(persons: pd.DataFrame, household_id: str = "H_ID") -> tuple:
    """``(n_foreign, n_crossed)``: persons whose plan source is another MiD row, and of those the ones whose
    passenger access class (``weekend_plan_match.passenger_never_class`` of ``P_VAUTO``) differs from the class
    of the real donor person whose diary they carry (ADR-0162). A plan source that does not resolve to a real
    donor person is counted as crossed and warned, so a broken join cannot report "no crossings"."""
    real = persons[~persons["member_imputed"].astype(bool)]
    donor_class = weekend_plan_match.passenger_never_class(real["P_VAUTO"]).set_axis(
        pd.MultiIndex.from_arrays([real[household_id], real["P_ID"]]))
    foreign = ~(persons["source_H_ID"].eq(persons[household_id]) & persons["source_P_ID"].eq(persons["P_ID"]))
    remapped = persons[foreign]
    source_class = donor_class.reindex(pd.MultiIndex.from_arrays([remapped["source_H_ID"], remapped["source_P_ID"]]))
    n_unresolved = int(source_class.isna().sum())
    if n_unresolved:
        logger.warning("[completed_donor] %d plan source(s) do not resolve to a real donor person; counted as "
                       "passenger class crossings", n_unresolved)
    person_class = weekend_plan_match.passenger_never_class(remapped["P_VAUTO"]).to_numpy()
    resolved_class = source_class.astype("boolean").fillna(False).to_numpy(dtype=bool)
    crossed = source_class.isna().to_numpy() | (resolved_class != person_class)
    return int(foreign.sum()), int(crossed.sum())


def log_never_passenger_foreign_lifts(persons: pd.DataFrame, *, lift_free_never: bool,
                                      household_id: str = "H_ID") -> tuple:
    """Log and return ``(n_never_foreign, n_with_lift)``: persons whose own ``P_VAUTO`` answer is "never" and
    whose plan source is another MiD row, and of those the ones whose plan source reports a car-passenger trip
    (``passenger_availability.DIARY_EVIDENCE_COLUMN``) -- the conflict ADR-0162/ADR-0166 address. Logged in both
    arms of the lift-free preference so an A/B reads the residual directly; a member-completion filler copies
    its mirror's answer and diary, so its share is the ADR-0121 own-answer conflict and not a matching defect."""
    never = weekend_plan_match.passenger_never_class(persons["P_VAUTO"])
    foreign = ~(persons["source_H_ID"].eq(persons[household_id]) & persons["source_P_ID"].eq(persons["P_ID"]))
    lift = persons[passenger_availability.DIARY_EVIDENCE_COLUMN].astype(bool)
    n_never_foreign = int((never & foreign).sum())
    n_with_lift = int((never & foreign & lift).sum())
    logger.info("[completed_donor] %d of %d 'never' car passengers (%.2f%%) carry a lift in a plan source of another "
                "respondent; lift-free preference %s", n_with_lift, n_never_foreign,
                100.0 * n_with_lift / max(n_never_foreign, 1), "on" if lift_free_never else "off")
    return n_never_foreign, n_with_lift


def validate(context):
    """synpp validation token: structured token over the own-package + transitive helper modules.

    Same mechanism and boundary semantics as ``braunschweig.popsim.trips_stage.
    validate()`` (the pattern this mirrors): synpp's ``get_stage_hash`` hashes only
    THIS file's own source, so editing a sibling helper this stage's build actually
    depends on -- ``diary_facts``, ``diary_plan_match``, ``seed`` (which owns the
    ``WEEKDAY_KERNWO`` pool filter and the seed-column contract) and
    ``weekend_plan_match`` (own-package siblings imported directly above), the MiD
    donor loaders in ``mid.donor``, plus ``member_completion`` (reached only
    transitively, via ``mid.donor.load_completed_donor``) -- would otherwise silently
    reuse this stage's stale cached output on a partial rerun. A deferred module that fails to import
    raises rather than being skipped -- skipping it would keep the stale cache
    alive exactly when the code is broken.

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it).
    """
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")


def validate_student_fallback_warn_share(value):
    """Check the A1 warn bound (``donor_match_student_fallback_warn_share``, ADR-0211) and return it as a float.

    ``None`` (report only, no bound) passes unchanged; any other value must be a number in [0, 1] (a share of
    student targets). Raises ``ValueError`` naming the key otherwise, so a bad YAML value fails the DAG build
    instead of silently never (or always) warning."""
    from braunschweig.popsim.stage.config_keys import KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE
    if value is None:
        return None
    if isinstance(value, (bool, np.bool_)):   # YAML true would otherwise pass as 1.0
        raise ValueError(f"{KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE} must be null or a share in [0, 1], "
                         f"got the boolean {value!r}")
    try:
        share = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE} must be null or a share in [0, 1], "
                         f"got {value!r}") from None
    if not 0.0 <= share <= 1.0:   # also refuses NaN
        raise ValueError(f"{KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE} must be null or a share in [0, 1], "
                         f"got {value!r}")
    return share


def configure(context):
    """Declare the completed-donor config dependencies.

    This stage depends ONLY on the MiD donor data, the random seed, the seed
    day-filter, the weekend-plan-match flag, the diary-plan-match flags, and the
    donor-matching performance flag --
    NOT on controls, sampling, or work_dir. That narrow dependency set is what
    makes it shareable across ALL runs (incl. control-tier changes) via the
    cache_share store.
    """
    # From the LEAF module, not from the braunschweig.popsim.stage package that re-exports
    # it: the package's __init__ is this stage's own source dependency otherwise, and hashing
    # a ~3000-line downstream package would re-run this 49-minute donor build on every
    # unrelated popsim.stage edit. config_keys IS hashed (see
    # _DEFERRED_HELPER_MODULE_NAMES), so the narrower import is both cheaper and covered.
    from braunschweig.popsim.stage.config_keys import (
        KEY_DIARY_MATCH_HARD_EMPLOYMENT, KEY_DIARY_PLAN_MATCH,
        KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS, KEY_DROP_LEADING_ARRIVE_HOME_LEG,
        KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES, KEY_EXCLUDE_RBW_LEGS, KEY_MID,
        KEY_HOUSEHOLD_DRIVER_PREFERENCE, KEY_MID_PASSENGER_AVAILABILITY, KEY_SEED_DAY_FILTER, KEY_WEEKEND_PLAN_MATCH,
    )
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_DIARY_MATCH_HARD_EMPLOYMENT, DEFAULT_DIARY_PLAN_MATCH,
        DEFAULT_DONOR_MATCH_EDUCATION_ROLE, ENTD_REJECTED_KEYS, KEY_DONOR_MATCH_EDUCATION_ROLE, KEY_SOURCE,
        configure_mid_leg_repairs,
        DEFAULT_DONOR_MATCH_FINE_CHILD_AGE_BANDS, DEFAULT_DONOR_MATCH_PASSENGER_ACCESS,
        KEY_DONOR_MATCH_PASSENGER_ACCESS, DEFAULT_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER,
        KEY_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER,
        DEFAULT_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE, DEFAULT_DONOR_MATCH_STUDENT_STATUS,
        KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE, KEY_DONOR_MATCH_STUDENT_STATUS,
        DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG, DEFAULT_EXCLUDE_HOLIDAY_PLAN_SOURCES,
        DEFAULT_EXCLUDE_RBW_LEGS, DEFAULT_SEED_DAY_FILTER, DEFAULT_WEEKEND_PLAN_MATCH,
    )
    context.config(KEY_MID)
    source_name = context.config(KEY_SOURCE, "mid")
    configure_mid_leg_repairs(context, source=source_name)
    context.config(
        KEY_DONOR_MATCH_EDUCATION_ROLE,
        ENTD_REJECTED_KEYS[KEY_DONOR_MATCH_EDUCATION_ROLE] if source_name == "entd"
        else DEFAULT_DONOR_MATCH_EDUCATION_ROLE,
    )
    context.config("random_seed")
    context.config(KEY_SEED_DAY_FILTER, DEFAULT_SEED_DAY_FILTER)
    context.config(KEY_WEEKEND_PLAN_MATCH, DEFAULT_WEEKEND_PLAN_MATCH)
    # config_keys declares no DEFAULT_ constant for the passenger-availability flag, so the
    # literal default stays inline here until one is added.
    context.config(KEY_MID_PASSENGER_AVAILABILITY, True)
    context.config(KEY_HOUSEHOLD_DRIVER_PREFERENCE, False)
    context.config(KEY_DIARY_PLAN_MATCH, DEFAULT_DIARY_PLAN_MATCH)
    context.config(KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES, DEFAULT_EXCLUDE_HOLIDAY_PLAN_SOURCES)
    context.config(KEY_EXCLUDE_RBW_LEGS, DEFAULT_EXCLUDE_RBW_LEGS)
    context.config(KEY_DROP_LEADING_ARRIVE_HOME_LEG, DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG)
    # Issue #368: the un-relaxable employment boundary changes which donor a
    # diary-less plan source draws, so it belongs in THIS stage's config hash --
    # flipping it must rebuild the donor, not reuse the cached one. Declared here
    # only (like KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES): the popsim stage never reads it
    # and inherits the invalidation through its completed_donor stage dependency.
    context.config(KEY_DIARY_MATCH_HARD_EMPLOYMENT, DEFAULT_DIARY_MATCH_HARD_EMPLOYMENT)
    # Issue #386: same argument for the fine child age bands -- they change which donor a
    # diary-less child draws, so flipping them must rebuild the donor, not reuse the cache.
    context.config(KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS,
                   DEFAULT_DONOR_MATCH_FINE_CHILD_AGE_BANDS)
    # ADR-0162: the passenger access key changes which donor a remapped person draws, so it belongs in THIS
    # stage's config hash like the fine child bands.
    context.config(KEY_DONOR_MATCH_PASSENGER_ACCESS, DEFAULT_DONOR_MATCH_PASSENGER_ACCESS)
    # ADR-0166: the lift-free preference changes which donor a "never" passenger draws.
    context.config(KEY_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER, DEFAULT_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER)
    # ADR-0211 (A1): the student status key changes which donor a student target draws, so it belongs in THIS
    # stage's config hash. The warn bound only changes a log level, so it is declared volatile (precedent:
    # KEY_SOLVER_FALLBACK_ERROR_RATE in the popsim stage): changing it rebuilds neither the donor nor
    # PopulationSim. Its range is checked here, at DAG-build time.
    context.config(KEY_DONOR_MATCH_STUDENT_STATUS, DEFAULT_DONOR_MATCH_STUDENT_STATUS)
    validate_student_fallback_warn_share(context.config(
        KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE, DEFAULT_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE,
        volatile=True))
    context.config(KEY_PERFORMANCE_DONOR_MATCHING, True)


def execute(context) -> CompletedDonor:
    """Run the MiD completed-donor build and persist the weekend + diary traces.

    Returns a :class:`CompletedDonor`; ``popsim.stage`` consumes it via
    ``context.stage("completed_donor")`` and reuses the frames for BOTH the
    PopulationSim seed and the expansion donor tables.
    """
    # From the LEAF module, not from the braunschweig.popsim.stage package that re-exports
    # it: the package's __init__ is this stage's own source dependency otherwise, and hashing
    # a ~3000-line downstream package would re-run this 49-minute donor build on every
    # unrelated popsim.stage edit. config_keys IS hashed (see
    # _DEFERRED_HELPER_MODULE_NAMES), so the narrower import is both cheaper and covered.
    from braunschweig.popsim.stage.config_keys import (
        KEY_DIARY_MATCH_HARD_EMPLOYMENT, KEY_DIARY_PLAN_MATCH, KEY_DONOR_MATCH_EDUCATION_ROLE,
        KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS, KEY_DROP_LEADING_ARRIVE_HOME_LEG,
        KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES, KEY_EXCLUDE_RBW_LEGS, KEY_MID,
        KEY_HOUSEHOLD_DRIVER_PREFERENCE, KEY_MID_PASSENGER_AVAILABILITY, KEY_SEED_DAY_FILTER, KEY_WEEKEND_PLAN_MATCH,
    )
    mid_dir = context.config(KEY_MID)
    random_seed = int(context.config("random_seed"))
    # Same tri-state day-filter parsing as stage.execute: "off"/"all"/"none"/"" ->
    # no day filter (()), else None -> the loader's weekday default (1,2,3).
    _day_filter_cfg = str(context.config(KEY_SEED_DAY_FILTER)).strip().lower()
    seed_day_filter = () if _day_filter_cfg in ("off", "all", "none", "") else None
    weekend_plan_match_on = bool(context.config(KEY_WEEKEND_PLAN_MATCH))
    diary_plan_match_on = bool(context.config(KEY_DIARY_PLAN_MATCH))
    exclude_holiday_plan_sources = bool(context.config(KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES))
    exclude_rbw_legs = bool(context.config(KEY_EXCLUDE_RBW_LEGS))
    drop_leading_arrive_home_leg = bool(context.config(KEY_DROP_LEADING_ARRIVE_HOME_LEG))
    diary_match_hard_employment = bool(context.config(KEY_DIARY_MATCH_HARD_EMPLOYMENT))
    donor_match_fine_child_age_bands = bool(context.config(KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS))
    precompute_matching = bool(context.config(KEY_PERFORMANCE_DONOR_MATCHING))
    passenger_availability_enabled = bool(context.config(KEY_MID_PASSENGER_AVAILABILITY))
    from braunschweig.popsim.stage.config_keys import (
        KEY_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER, KEY_DONOR_MATCH_PASSENGER_ACCESS,
        KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE, KEY_DONOR_MATCH_STUDENT_STATUS, mid_leg_repair_options,
    )
    donor_match_passenger_access = bool(context.config(KEY_DONOR_MATCH_PASSENGER_ACCESS))
    donor_match_lift_free_never_passenger = bool(context.config(KEY_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER))
    donor_match_student_status = bool(context.config(KEY_DONOR_MATCH_STUDENT_STATUS))
    student_fallback_warn_share = validate_student_fallback_warn_share(
        context.config(KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE))

    donor_match_education_role = bool(context.config(KEY_DONOR_MATCH_EDUCATION_ROLE))

    result = build_completed_donor(
        mid_dir,
        random_seed=random_seed,
        seed_day_filter=seed_day_filter,
        weekend_plan_match_on=weekend_plan_match_on,
        trace_path=Path(context.path()) / WEEKEND_TRACE_FILE if weekend_plan_match_on else None,
        diary_plan_match_on=diary_plan_match_on,
        exclude_holiday_plan_sources=exclude_holiday_plan_sources,
        exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        diary_match_hard_employment=diary_match_hard_employment,
        donor_match_fine_child_age_bands=donor_match_fine_child_age_bands,
        passenger_availability_enabled=passenger_availability_enabled,
        driver_preference_enabled=context.config(KEY_HOUSEHOLD_DRIVER_PREFERENCE) is True,
        diary_trace_path=Path(context.path()) / DIARY_TRACE_FILE if diary_plan_match_on else None,
        precompute_matching=precompute_matching,
        donor_match_passenger_access=donor_match_passenger_access,
        donor_match_lift_free_never_passenger=donor_match_lift_free_never_passenger,
        donor_match_student_status=donor_match_student_status,
        student_fallback_warn_share=student_fallback_warn_share,
        donor_match_education_role=donor_match_education_role,
        leg_repairs=mid_leg_repair_options(context),
    )

    # Surface the build reports as run info (also set on the consumer in popsim.stage
    # so they are present on a cache hit, where this execute does not run).
    context.set_info("donor_match_education_role", donor_match_education_role)
    context.set_info("member_completion_filled", result.completion_report.n_households_filled)
    context.set_info("member_completion_persons_added", result.completion_report.n_persons_added)
    context.set_info("seed_completeness_rate", result.completeness_report.completeness_rate)
    if result.diary_report is not None:
        context.set_info("diary_plan_match_remapped", result.diary_report.n_remapped)
        context.set_info("diary_plan_match_share", result.diary_report.share_remapped)
        context.set_info("diary_plan_match_crossed_employment_boundary",
                         result.diary_report.n_crossed_employment_boundary)
        context.set_info("diary_plan_match_remapped_in_split_child_band",
                         result.diary_report.n_remapped_in_split_child_band)
        context.set_info("diary_plan_match_crossed_fine_child_age_band",
                         result.diary_report.n_crossed_fine_child_age_band)
    for key, value in student_run_info(result.weekend_report, result.diary_report).items():
        context.set_info(key, value)
    for key, value in diary_compatibility_run_info(result.weekend_report, result.diary_report).items():
        context.set_info(key, value)
    return result
