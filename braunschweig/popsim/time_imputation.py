"""Cascade stage A: impute the missing times of MiD coded-time chains from own wegmin_imp1.

About 10 % of MiD 2023 Wege carry the design code 701 in all four time fields
("bei regelmaessigen beruflichen Wegen nicht erhoben" — rbW summary records of
systematically REGULAR COMMUTERS) and ~1 % the item-nonresponse code 99.
``braunschweig.popsim.trips.mid_time_seconds`` NaNs those times, so the owning
persons are classified ``nan_times``-unfixable.  Replacing their whole chain by
a same-cell donor (the previous behaviour) systematically dilutes work travel,
because the affected group is not missing-at-random.

Stage A therefore KEEPS the person's own chain — purposes, modes and the
MiD-imputed per-trip duration ``wegmin_imp1`` (minutes; fully populated and
code-free for all rbW rows, audited) and ``wegkm_imp`` distances are real —
and imputes ONLY the missing clock times.  Every readable reported time is kept
byte-identical.  Per person, in diary order (``W_ID``), a leg is *readable*
(both times), *partial* (one time) or *missing* (neither).  The reported
clocks are read from the MiD columns and placed on their reported day by MiD's
next-day flag ``W_FOLGETAG`` alone (``chain_evidence``,
``braunschweig.calibration.work_time_classes.mid_next_day_offsets``, the rule
the seed's stays use): never from the order of the clocks.  The rule is decided
by :func:`plan_chain_imputation` from the readable times, the own durations and
the activity floor alone (no random draw), so the PopulationSim seed computes
the same per-leg mask (``braunschweig.popsim.trips.legs_with_imputed_times``):

- partial leg: the missing time from the other and the own duration
  (``arr = dep + wegmin_imp1 * 60`` or ``dep = arr - wegmin_imp1 * 60``);
- a filled arrival must fall on the day the leg's flag reports, and a readable
  leg must not end before it starts on its reported days; otherwise reported
  day, clocks and own duration disagree and the whole chain is rewritten (no
  reported clock is ever moved to another day without the flag);
- a run of missing legs between two readable anchors (the previous arrival and
  the next departure) is placed inside that gap: the own trip durations plus
  activity dwells drawn from the empirical pool (below), scaled proportionally
  above the floor ``MIN_ACTIVITY_SECONDS`` so the run fits the gap exactly;
- a leading run is placed backwards from the first readable departure, a
  trailing run forwards from the last readable arrival; every drawn dwell is
  raised to the floor ``MIN_ACTIVITY_SECONDS``, the dwells are redrawn up to
  ``max_attempts`` times while the run leaves the day
  (``[0, max_plan_time_seconds]``), then scaled to end exactly at that edge
  (clamped there, so float rounding cannot cross it);
- a chain of missing legs only (the rbW 701 chains) is imputed whole:
  ``dep_0`` ~ the empirical first-departure pool of the VALID persons in the
  same table, grouped by the first trip's ``following_purpose``;
  ``arr_i = dep_i + wegmin_imp1_i * 60``; ``dep_{i+1} = arr_i +`` an empirical
  activity-duration draw grouped by ``following_purpose_i`` (the activity AT
  that trip's destination; a drawn dwell is used as drawn, as before the
  keep-readable rule, and the floor applies only to the dwell scaling below).

Whole-chain fallback: when a needed ``wegmin_imp1`` is missing or coded, the
readable (and partial-filled) times on their reported days are not ordered,
leave the day or contradict the flag, or a run
cannot hold its own durations plus the floors, the person's whole chain is
imputed as a chain of missing legs (every time rewritten).  A plan that needs
no draw (partial legs only) is filled even when no pool can be built; a plan
that needs an anchor or a dwell draw that cannot be made goes to stage B.
Each person is counted by its PLANNED outcome (no imputation needed, partial
only, gap filled, fully coded, whole-chain fallback) and by what was WRITTEN
or skipped, in one log summary (the trip build writes no per-run report
file); the share of the persons with a readable time whose readable times
were not kept (rewritten whole or skipped), from the successful writes, is
warned about above the configured bound (config key
``braunschweig.population.popsim.time_imputation_whole_chain_fallback_warn_share``,
default ``DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE``).

Modes (config key ``braunschweig.population.popsim.time_imputation_mode``):
``keep_readable`` (default) is the rule above; ``whole_chain`` is the OFF
path, the code path before the rule kept unchanged: every candidate's whole
chain rewritten in sorted person order on one stream, no end clamp, every
candidate skipped when no pool can be built, and no re-derived trip order in
the caller; it reproduces base commit 8a13c796 byte-identically
(``tests/fixtures/time_imputation_whole_chain_base_8a13c796.csv``). The
day evidence from ``W_FOLGETAG``, the trip-order re-derivation before the
re-repair (``trips._impute_nan_time_unfixable``) and the clamps belong to
``keep_readable`` only. Both breakdowns of the report (planned and skipped by
outcome) cover every candidate on every path, the empty-pool paths and the
candidates without rows (``absent_from_table``) included.

ASSUMPTION: first-departure anchors and between-trip activity durations are
transferable from the valid same-purpose reporters in the same trip table to
the coded-time persons.  Only the chain anchoring/dwell times are borrowed;
trip durations and distances remain the person's own MiD values.  When a
purpose group has no pool entries, the ungrouped pool is used and the fallback
is logged (no silent fallback).

Both pools are restricted to WITHIN-BOUND contributors: persons whose entire
chain stays within ``max_plan_time_seconds`` AND whose first departure is on
the survey day (< 24 h).  Valid-but-late chains (midnight-shifted diaries,
bound-exceeding reporters) would otherwise seed late anchors / very long
dwells that systematically overflow the reconstructed chains.  The exclusion
count is logged.

Whole chains that still overflow after the LAST redraw attempt are not skipped
blindly: a deterministic proportional dwell-scaling pass shrinks the drawn
activity durations (floored at ``MIN_ACTIVITY_SECONDS``) so the chain ends
exactly at the bound (clamped there).  Only truly impossible chains (the person's own fixed
trip durations alone exceed the bound, the dwell budget falls below the
floor, or a needed ``wegmin_imp1`` is missing/coded) are skipped to stage B.

Draw order: the whole chains (fully coded and fallback persons) are drawn
first, in sorted person order, on the caller's stream exactly as before the
keep-readable rule; the kept-readable persons draw afterwards from the same
stream.  A fully coded chain's draws therefore never depend on the mixed
chains that keep their readable times.

``activity_duration`` is intentionally NOT recomputed here: the caller re-runs
the standard recompute sequence (``hts.compute_activity_duration`` inside
``PlanValidator.repair_trips``) on the full table after imputation, which also
applies home-end closure to the now-timed chains.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# MiD numeric missing/design codes in wegmin_imp1 would start at 9994
# (9994 "unplausibel", 9995/9999-style non-response).  Audited: the rbW rows
# carry NO codes (range 1..343 minutes), but the guard keeps a future delivery
# from silently injecting code values as multi-day durations.
WEGMIN_CODE_THRESHOLD = 9994.0

# Child-stream offset for the stage A RNG: RandomState(random_seed + OFFSET).
# Arbitrary but fixed; decorrelates the imputation draws from the resample and
# jitter streams, which both consume RandomState(random_seed) directly.
TIME_IMPUTATION_SEED_OFFSET = 4159

# Minimum activity (dwell) duration in SECONDS the proportional dwell-scaling
# pass may shrink a drawn activity to (5 minutes).  ASSUMPTION: a shorter stay
# is not a meaningful out-of-home activity; the floor keeps scaled chains
# physically plausible while letting long drawn dwells absorb the compression.
MIN_ACTIVITY_SECONDS = 300.0

# A diary day starts on the survey day: anchors at or beyond 24 h come from
# midnight-shifted (repaired) chains and must not seed new first departures.
SECONDS_PER_DAY = 86400.0

# Default warn bound on the share of the candidates WITH a readable time whose readable times cannot be kept (the
# whole-chain fallback of plan_chain_imputation), in [0, 1].  The trips stage passes the config key
# braunschweig.population.popsim.time_imputation_whole_chain_fallback_warn_share (meaning and ASSUMPTION:
# braunschweig.popsim.stage.config_keys, whose default literal tests/test_popsim_time_imputation.py pins equal to
# this one); other callers of the trip build use this default.
DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE = 0.20

# Modes of stage A (config key braunschweig.population.popsim.time_imputation_mode; meaning: config_keys).
# keep_readable: the keep-readable rule of this module (default). whole_chain: the behaviour before it, every
# candidate's whole chain rewritten in sorted person order on one stream, byte-identical to base commit 8a13c796
# (tests/fixtures/time_imputation_whole_chain_base_8a13c796.csv); the seed then marks every leg of such a chain.
MODE_KEEP_READABLE = "keep_readable"
MODE_WHOLE_CHAIN = "whole_chain"
TIME_IMPUTATION_MODES = (MODE_KEEP_READABLE, MODE_WHOLE_CHAIN)

# Outcomes of plan_chain_imputation, one per person.
OUTCOME_NO_IMPUTATION = "no_imputation"
OUTCOME_PARTIAL_ONLY = "partial_only"
OUTCOME_GAP_FILLED = "gap_filled"
OUTCOME_FULLY_CODED = "fully_coded"
OUTCOME_WHOLE_CHAIN_FALLBACK = "whole_chain_fallback"
OUTCOME_WHOLE_CHAIN_MODE = "whole_chain_mode"
# A candidate without rows in the trip table (counted, never planned).
OUTCOME_ABSENT_FROM_TABLE = "absent_from_table"
OUTCOMES = (OUTCOME_NO_IMPUTATION, OUTCOME_PARTIAL_ONLY, OUTCOME_GAP_FILLED, OUTCOME_FULLY_CODED,
            OUTCOME_WHOLE_CHAIN_FALLBACK, OUTCOME_WHOLE_CHAIN_MODE, OUTCOME_ABSENT_FROM_TABLE)
_WHOLE_CHAIN_OUTCOMES = (OUTCOME_FULLY_CODED, OUTCOME_WHOLE_CHAIN_FALLBACK, OUTCOME_WHOLE_CHAIN_MODE)
_KEEP_READABLE_OUTCOMES = (OUTCOME_PARTIAL_ONLY, OUTCOME_GAP_FILLED)

# Kinds of a run of missing legs.
RUN_LEADING = "leading"
RUN_BETWEEN = "between"
RUN_TRAILING = "trailing"


@dataclass(frozen=True)
class ChainImputationPlan:
    """What stage A does with one person's chain; decided without a random draw (:func:`plan_chain_imputation`).

    ``imputed_legs`` is True on every leg that gets at least one imputed time (every leg on a whole chain).
    ``departure_s`` / ``arrival_s`` hold the readable clocks on their reported day (from ``W_FOLGETAG``) plus the
    partial-leg fills and NaN on the legs of a run (only meaningful for the keep-readable outcomes); ``runs`` lists
    ``(start, stop, kind)`` per run of missing legs (``stop`` exclusive)."""

    outcome: str
    imputed_legs: np.ndarray
    departure_s: np.ndarray
    arrival_s: np.ndarray
    runs: tuple = ()


#: The MiD clock columns (hour, minute of departure and arrival) the stage reads the reported clocks from.
MID_CLOCK_COLUMNS = ("W_SZS", "W_SZM", "W_AZS", "W_AZM")


def chain_evidence(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series, str]:
    """The reported clocks (seconds after midnight, NaN where coded) and MiD next-day flags of trip rows or MiD legs.

    The ONE reading of the evidence for :func:`plan_chain_imputation`, used on the trip table by the trip build and
    on the MiD legs by the PopulationSim seed (``braunschweig.popsim.trips.mark_time_imputed_legs``), so both plan
    on the same inputs. The clocks come from the MiD columns (``MID_CLOCK_COLUMNS`` through
    ``trips.mid_time_seconds``), never from the trip table's times, which the eqasim midnight repair may have moved
    or swapped. A frame without those columns (not a MiD table) gives its ``departure_time`` / ``arrival_time``
    modulo one day, and the returned source label says so (the caller logs it). The flags are
    ``work_time_classes.mid_next_day_flags`` of ``W_FOLGETAG`` (NaN where the column or a value is missing; an
    unknown code raises).

    Returns ``(departure_clock_s, arrival_clock_s, next_day_flags, clock_source)`` aligned with ``frame``.
    """
    from braunschweig.calibration.work_time_classes import mid_next_day_flags

    if all(column in frame.columns for column in MID_CLOCK_COLUMNS):
        from braunschweig.popsim.trips import mid_time_seconds
        departure = mid_time_seconds(frame, "W_SZS", "W_SZM").astype(float)
        arrival = mid_time_seconds(frame, "W_AZS", "W_AZM").astype(float)
        source = "MiD clock columns"
    else:
        departure = frame["departure_time"].astype(float) % SECONDS_PER_DAY
        arrival = frame["arrival_time"].astype(float) % SECONDS_PER_DAY
        source = "trip-table seconds modulo one day (no MiD clock columns)"
    flags = (mid_next_day_flags(frame["W_FOLGETAG"]) if "W_FOLGETAG" in frame.columns
             else pd.Series(np.nan, index=frame.index))
    return departure, arrival, flags, source


def valid_wegmin_minutes(wegmin_minutes) -> np.ndarray:
    """Bool per leg: ``wegmin_imp1`` is a usable own duration (finite, > 0, below the MiD code range)."""
    wegmin = np.asarray(wegmin_minutes, dtype=float)
    with np.errstate(invalid="ignore"):
        return np.isfinite(wegmin) & (wegmin > 0) & (wegmin < WEGMIN_CODE_THRESHOLD)


def plan_chain_imputation(departure_clock_s, arrival_clock_s, wegmin_minutes, next_day_flags=None, *,
                          max_plan_time_seconds: float, mode: str = MODE_KEEP_READABLE) -> ChainImputationPlan:
    """Decide how stage A imputes ONE person's chain (legs in diary order), without a random draw.

    The one definition of the keep-readable rule (module docstring), shared by :func:`impute_chain_times` and the
    PopulationSim seed (``braunschweig.popsim.trips.legs_with_imputed_times``), so both mark the same legs. The day
    of every readable clock comes from MiD's next-day flag through
    ``braunschweig.calibration.work_time_classes.mid_next_day_offsets`` (the rule the seed's stays use), never from
    the order of the clocks; the imputation is then planned on the resolved absolute times.

    Parameters
    ----------
    departure_clock_s, arrival_clock_s:
        Reported clock times per leg in seconds after midnight (``[0, 86400)``), NaN where the MiD time is coded
        (:func:`chain_evidence`).
    wegmin_minutes:
        Own per-leg duration ``wegmin_imp1`` in minutes; only the legs with a missing time need a usable one
        (:func:`valid_wegmin_minutes`).
    next_day_flags:
        ``W_FOLGETAG`` per leg as ``work_time_classes.mid_next_day_flags`` gives it (1, 0, NaN = missing). Required
        (no NaN) in the keep_readable mode for a chain with a readable clock: a missing flag raises.
    max_plan_time_seconds:
        Plan bound in seconds; a readable time beyond it, or a trailing run that cannot end within it, falls back
        to the whole chain.
    mode:
        ``MODE_KEEP_READABLE`` (the rule above) or ``MODE_WHOLE_CHAIN`` (the behaviour before it: every chain with
        an unreadable time is rewritten whole, outcome ``OUTCOME_WHOLE_CHAIN_MODE`` unless fully coded).
    """
    from braunschweig.calibration.work_time_classes import mid_next_day_offsets

    if mode not in TIME_IMPUTATION_MODES:
        raise ValueError(f"[popsim.time_imputation] unknown time imputation mode {mode!r}; expected one of "
                         f"{TIME_IMPUTATION_MODES}")
    dep_clock = np.asarray(departure_clock_s, dtype=float)
    arr_clock = np.asarray(arrival_clock_s, dtype=float)
    dep_missing = np.isnan(dep_clock)
    arr_missing = np.isnan(arr_clock)
    unreadable = dep_missing | arr_missing
    n_legs = len(dep_clock)
    if not unreadable.any():
        return ChainImputationPlan(OUTCOME_NO_IMPUTATION, np.zeros(n_legs, dtype=bool), dep_clock.copy(),
                                   arr_clock.copy())
    every_leg = np.ones(n_legs, dtype=bool)
    missing = dep_missing & arr_missing
    if missing.all():
        return ChainImputationPlan(OUTCOME_FULLY_CODED, every_leg, dep_clock.copy(), arr_clock.copy())
    if mode == MODE_WHOLE_CHAIN:
        return ChainImputationPlan(OUTCOME_WHOLE_CHAIN_MODE, every_leg, dep_clock.copy(), arr_clock.copy())

    def whole_chain() -> ChainImputationPlan:
        return ChainImputationPlan(OUTCOME_WHOLE_CHAIN_FALLBACK, every_leg, dep_clock.copy(), arr_clock.copy())

    if (unreadable & ~valid_wegmin_minutes(wegmin_minutes)).any():
        return whole_chain()
    flags = (np.full(n_legs, np.nan) if next_day_flags is None else np.asarray(next_day_flags, dtype=float))
    if np.isnan(flags).any():
        raise ValueError(
            "[popsim.time_imputation] a chain with a readable clock needs MiD's next-day flag W_FOLGETAG on every "
            "leg to place its clocks on their reported day; it is missing (the day is never guessed from the "
            "order of the clocks).")
    duration_s = np.asarray(wegmin_minutes, dtype=float) * 60.0

    # The reported day of every readable clock, from the flag alone (one person: one key).
    one_person = np.zeros(n_legs, dtype=int)
    departure_day, arrival_day = mid_next_day_offsets(
        pd.Series(flags), pd.Series(dep_clock), pd.Series(arr_clock), [one_person], day_length=SECONDS_PER_DAY,
        duration=pd.Series(duration_s))
    departure_day = departure_day.to_numpy()
    arrival_day = arrival_day.to_numpy()
    filled_dep = dep_clock + SECONDS_PER_DAY * departure_day
    filled_arr = arr_clock + SECONDS_PER_DAY * arrival_day
    partial_dep = dep_missing & ~arr_missing
    partial_arr = arr_missing & ~dep_missing
    filled_dep[partial_dep] = filled_arr[partial_dep] - duration_s[partial_dep]
    filled_arr[partial_arr] = filled_dep[partial_arr] + duration_s[partial_arr]

    # Reported day, clocks and own duration must agree: a filled arrival must fall on the day its flag reports,
    # and a readable leg must not end before it starts (a negative duration without a next-day flag). Otherwise
    # the chain is rewritten whole (as before the keep-readable rule) rather than any reported clock moved.
    filled_arrival_day = np.floor(filled_arr[partial_arr] / SECONDS_PER_DAY)
    if (filled_arrival_day != arrival_day[partial_arr]).any():
        return whole_chain()
    readable = ~unreadable
    if (filled_arr[readable] < filled_dep[readable]).any():
        return whole_chain()

    # The kept and partial-filled times must form an ordered day inside [0, bound]: any other chain cannot hold
    # imputed legs between its readable times, so it is rewritten whole.
    known = np.column_stack([filled_dep, filled_arr]).ravel()
    known = known[~np.isnan(known)]
    if known[0] < 0.0 or known[-1] > max_plan_time_seconds or (np.diff(known) < 0.0).any():
        return whole_chain()

    runs = []
    leg = 0
    while leg < n_legs:
        if not missing[leg]:
            leg += 1
            continue
        start = leg
        while leg < n_legs and missing[leg]:
            leg += 1
        stop = leg
        n_run = stop - start
        own_s = float(duration_s[start:stop].sum())
        if start == 0:
            kind = RUN_LEADING
            fits = filled_dep[stop] - own_s - n_run * MIN_ACTIVITY_SECONDS >= 0.0
        elif stop == n_legs:
            kind = RUN_TRAILING
            fits = filled_arr[start - 1] + own_s + n_run * MIN_ACTIVITY_SECONDS <= max_plan_time_seconds
        else:
            kind = RUN_BETWEEN
            fits = (filled_dep[stop] - filled_arr[start - 1]
                    >= own_s + (n_run + 1) * MIN_ACTIVITY_SECONDS)
        if not fits:
            return whole_chain()
        runs.append((start, stop, kind))
    outcome = OUTCOME_GAP_FILLED if runs else OUTCOME_PARTIAL_ONLY
    return ChainImputationPlan(outcome, unreadable.copy(), filled_dep, filled_arr, tuple(runs))


@dataclass(frozen=True)
class TimeImputationReport:
    """Summary of how ``impute_chain_times`` handled the candidate persons."""

    n_candidates: int
    n_imputed: int
    n_skipped: int
    imputed_persons: set
    skipped_persons: set
    # Chains saved by the deterministic dwell-scaling pass (counted within
    # n_imputed): the blind redraws all overflowed the plan bound, but
    # proportionally shrinking the drawn dwells made the chain fit.
    n_dwell_scaled: int = 0
    # Candidates WRITTEN by outcome of plan_chain_imputation (a person whose plan needed a draw that failed is in
    # skipped_by_outcome instead); n_no_imputation_needed counts the candidates without an unreadable time.
    n_no_imputation_needed: int = 0
    n_partial_only: int = 0
    n_gap_filled: int = 0
    n_fully_coded: int = 0
    n_whole_chain_fallback: int = 0
    n_whole_chain_mode: int = 0
    # Candidates by PLANNED outcome (decided before any draw) and the skipped ones by planned outcome.
    planned_outcomes: dict = field(default_factory=dict, compare=False)
    skipped_by_outcome: dict = field(default_factory=dict, compare=False)
    # Bool per row of the returned table: the row got at least one imputed time (every row of a whole chain).
    imputed_legs: pd.Series = field(default=None, compare=False)


def _first_trip_rows(valid: pd.DataFrame) -> pd.DataFrame:
    """One row per valid person: the first trip by departure time (stable)."""
    ordered = valid.sort_values(["person_id", "departure_time"], kind="mergesort")
    return ordered.drop_duplicates(subset="person_id", keep="first")


def _scaled_dwells(drawn_dwells, budget_s: float) -> np.ndarray:
    """The drawn dwells scaled proportionally so they sum to ``budget_s``, each at least the floor
    (``budget_s`` >= len * floor is the caller's precondition)."""
    dwells = np.asarray(drawn_dwells, dtype=float)
    remaining = budget_s - len(dwells) * MIN_ACTIVITY_SECONDS
    return MIN_ACTIVITY_SECONDS + dwells / dwells.sum() * remaining


def impute_chain_times(
    df_trips: pd.DataFrame,
    nan_time_persons,
    *,
    rng,
    max_plan_time_seconds: float,
    max_attempts: int = 5,
    whole_chain_fallback_warn_share: float = DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE,
    mode: str = MODE_KEEP_READABLE,
    pool_excluded_persons=None,
) -> tuple[pd.DataFrame, TimeImputationReport]:
    """Impute the missing departure/arrival times of coded-time persons (module docstring for the rule).

    Parameters
    ----------
    df_trips:
        Trip table with at least ``person_id``, ``departure_time``,
        ``arrival_time``, ``activity_duration``, ``following_purpose``,
        ``wegmin_imp1`` and a within-person order column (``W_ID`` preferred;
        ``trip_index`` as fallback).  ``W_ID`` is preferred because the
        repair pass sorts by ``(person_id, departure_time)`` with NaNs last,
        which scrambles ``trip_index`` for mixed-NaN (99-coded) chains, while
        ``W_ID`` always preserves the original MiD diary order.
    nan_time_persons:
        Person ids whose times are NaN and shall be imputed (stage A
        candidates).  These persons are excluded from the empirical pools.
    pool_excluded_persons:
        Further person ids that never seed the pools although their times are complete: the persons whose times,
        placed by MiD's next-day flag, stay inconsistent (``trips._impute_nan_time_unfixable`` passes them; ADR-0220).
        Counted in the outcome summary. ``None`` excludes nobody else.
    rng:
        Seeded ``numpy.random.RandomState``; all draws use it (determinism is
        mandatory; iteration over candidates is sorted, whole chains first).
    max_plan_time_seconds:
        Absolute plan bound; a reconstructed whole chain whose last arrival
        exceeds it is redrawn up to ``max_attempts`` times, then dwell-scaled,
        else the person is skipped (stage B / resample handles skipped persons).
    max_attempts:
        Maximum redraws per whole chain or leading/trailing run before the
        deterministic dwell scaling.
    whole_chain_fallback_warn_share:
        Share in [0, 1] of the candidates with a readable time above which the
        whole-chain fallback is logged as a warning (config key: module
        docstring); outside [0, 1] raises ``ValueError``.
    mode:
        ``MODE_KEEP_READABLE`` (default) or ``MODE_WHOLE_CHAIN`` (config key
        ``braunschweig.population.popsim.time_imputation_mode``): the latter
        runs the code path of base commit 8a13c796 unchanged (every candidate
        rewritten whole, sorted, one pass, no end clamp, every candidate
        skipped when no pool can be built).

    Returns
    -------
    tuple[pd.DataFrame, TimeImputationReport]
        A copy of ``df_trips`` with the imputed times written (readable times
        kept on their reported day, from ``W_FOLGETAG``; ``trip_duration``
        recomputed on the rows with an imputed time), plus the report
        (``imputed_legs`` marks those rows). ``activity_duration`` is left to
        the caller's standard recompute (see module docstring).
    """
    if not 0.0 <= whole_chain_fallback_warn_share <= 1.0:
        raise ValueError(
            "[popsim.time_imputation] whole_chain_fallback_warn_share must lie in [0, 1], got "
            f"{whole_chain_fallback_warn_share!r} (config key "
            "braunschweig.population.popsim.time_imputation_whole_chain_fallback_warn_share)")
    if mode not in TIME_IMPUTATION_MODES:
        raise ValueError(f"[popsim.time_imputation] unknown time imputation mode {mode!r} (config key "
                         f"braunschweig.population.popsim.time_imputation_mode); expected one of "
                         f"{TIME_IMPUTATION_MODES}")
    nan_time_persons = set(nan_time_persons)
    df = df_trips.copy()

    if "wegmin_imp1" not in df.columns:
        raise ValueError(
            "[popsim.time_imputation] column 'wegmin_imp1' is missing from the trip "
            "table; it is required to reconstruct coded-time chains (the caller must "
            "load it — see MID_WEGE_REQUIRED_COLS)."
        )
    if "W_ID" in df.columns:
        order_col = "W_ID"
    elif "trip_index" in df.columns:
        order_col = "trip_index"
    else:
        raise ValueError(
            "[popsim.time_imputation] no within-person trip order column found "
            "(need 'W_ID' or 'trip_index') — cannot reconstruct chains in diary order."
        )
    imputed_legs = pd.Series(False, index=df.index)

    # ------------------------------------------------------------------ pools
    # Valid persons = NOT stage A candidates AND no NaN time on any trip (this
    # also excludes other coded-time persons the caller did not pass).
    nan_rows = df["departure_time"].isna() | df["arrival_time"].isna()
    persons_with_nan = set(df.loc[nan_rows, "person_id"].unique())
    # Persons marked inconsistent by the day placement (ADR-0220) never seed the pools either.
    pool_excluded = set(pool_excluded_persons or ())
    n_pool_inconsistent = len(pool_excluded & (set(df["person_id"].unique()) - persons_with_nan
                                               - set(nan_time_persons)))
    valid = df[~df["person_id"].isin(set(nan_time_persons) | persons_with_nan | pool_excluded)]

    # Pool filter: only WITHIN-BOUND contributors feed the anchor and the
    # activity-duration pools — the entire chain must stay within the plan
    # bound AND the first departure must be on the survey day (< 24 h).
    # Valid-but-late chains (midnight-shifted diaries, bound-exceeding
    # reporters) would otherwise seed late anchors / overlong dwells that
    # systematically overflow the reconstructed chains (observed: 18.4 % of
    # stage A candidates skipped on the bound in the 1 % smoke).
    if not valid.empty:
        person_last_arrival = valid.groupby("person_id")["arrival_time"].max()
        person_first_departure = valid.groupby("person_id")["departure_time"].min()
        within_bound = (
            (person_last_arrival <= max_plan_time_seconds)
            & (person_first_departure < SECONDS_PER_DAY)
        )
        n_pool_total = int(len(within_bound))
        n_pool_excluded = int((~within_bound).sum())
        if n_pool_excluded:
            logger.info(
                "[popsim.time_imputation] pool filter: excluded %d/%d (%.1f%%) "
                "valid persons from the anchor/activity pools (first departure "
                ">= 24h or chain beyond the %.0fh plan bound).",
                n_pool_excluded, n_pool_total,
                100.0 * n_pool_excluded / n_pool_total,
                max_plan_time_seconds / 3600.0,
            )
        valid = valid[valid["person_id"].isin(within_bound[within_bound].index)]

    if valid.empty and mode == MODE_KEEP_READABLE:
        # No empirical pools: a plan that needs no draw (partial legs only) is still filled; a plan that needs an
        # anchor or a dwell draw is skipped to stage B and counted below.
        logger.warning(
            "[popsim.time_imputation] no within-bound valid persons available to build the empirical pools; of "
            "the %d candidates only those with partial legs alone can be imputed, the others go to stage B.",
            len(nan_time_persons))

    # (a) first-departure pool, grouped by the first trip's following_purpose.
    firsts = _first_trip_rows(valid)
    departure_pool_by_purpose = {
        purpose: group["departure_time"].to_numpy()
        for purpose, group in firsts.groupby("following_purpose")
    }
    departure_pool_all = firsts["departure_time"].to_numpy()

    # (b) activity-duration pool (non-NaN, > 0), grouped by following_purpose
    # = the activity AT that trip's destination.
    activities = valid.sort_values(["person_id", "departure_time"], kind="mergesort")
    activities = activities[
        activities["activity_duration"].notna() & (activities["activity_duration"] > 0)
    ]
    activity_pool_by_purpose = {
        purpose: group["activity_duration"].to_numpy()
        for purpose, group in activities.groupby("following_purpose")
    }
    activity_pool_all = activities["activity_duration"].to_numpy()

    # ------------------------------------------------------------- per person
    imputed_persons: set = set()
    skipped_persons: set = set()
    departure_fallback_purposes: set = set()
    activity_fallback_purposes: set = set()
    n_bound_giveups = 0
    n_bad_wegmin = 0
    n_dwell_scaled = 0
    n_no_pool = 0

    def activity_pool(purpose):
        pool = activity_pool_by_purpose.get(purpose)
        if pool is None or len(pool) == 0:
            activity_fallback_purposes.add(purpose)
            return activity_pool_all
        return pool

    candidate_rows = df[df["person_id"].isin(nan_time_persons)]
    groups = {person_id: group.sort_values(order_col, kind="mergesort")
              for person_id, group in candidate_rows.groupby("person_id")}
    # The reported clocks and next-day flags of the candidates (the evidence the plan reads; chain_evidence).
    if mode == MODE_WHOLE_CHAIN:
        # The base path reads nothing but which times are missing (no flag, no MiD clock column).
        evidence_dep = candidate_rows["departure_time"].astype(float)
        evidence_arr = candidate_rows["arrival_time"].astype(float)
        evidence_flag = pd.Series(np.nan, index=candidate_rows.index)
    else:
        evidence_dep, evidence_arr, evidence_flag, clock_source = chain_evidence(candidate_rows)
    if len(candidate_rows) and mode == MODE_KEEP_READABLE:
        logger.info("[popsim.time_imputation] reported clocks read from the %s; their day from W_FOLGETAG.",
                    clock_source)

    missing_from_table = nan_time_persons - set(groups)
    if missing_from_table:
        logger.warning(
            "[popsim.time_imputation] %d candidate persons have no rows in the trip "
            "table and are skipped: %s",
            len(missing_from_table), sorted(missing_from_table)[:10],
        )
        skipped_persons |= missing_from_table

    plans = {
        person_id: plan_chain_imputation(
            evidence_dep.loc[group.index].to_numpy(), evidence_arr.loc[group.index].to_numpy(),
            group["wegmin_imp1"].astype(float).to_numpy(), evidence_flag.loc[group.index].to_numpy(),
            max_plan_time_seconds=max_plan_time_seconds, mode=mode)
        for person_id, group in groups.items()
    }
    planned_outcomes = {outcome: 0 for outcome in OUTCOMES}
    for plan in plans.values():
        planned_outcomes[plan.outcome] += 1
    # A candidate without rows has no plan; it is planned and skipped as absent, so both breakdowns cover every
    # candidate.
    planned_outcomes[OUTCOME_ABSENT_FROM_TABLE] = len(missing_from_table)

    if valid.empty and mode == MODE_WHOLE_CHAIN:
        # No empirical pools can be built: every candidate must go to stage B (the base behaviour; the plans above
        # draw nothing, so the times and the stage-B routing stay those of base commit 8a13c796).
        logger.warning(
            "[popsim.time_imputation] no within-bound valid persons available to "
            "build the empirical pools; all %d candidates are skipped (routed to "
            "stage B); planned by outcome %s.",
            len(nan_time_persons), {k: v for k, v in planned_outcomes.items() if v},
        )
        report = TimeImputationReport(
            n_candidates=len(nan_time_persons), n_imputed=0,
            n_skipped=len(nan_time_persons), imputed_persons=set(),
            skipped_persons=set(nan_time_persons), imputed_legs=imputed_legs,
            n_no_imputation_needed=planned_outcomes[OUTCOME_NO_IMPUTATION],
            planned_outcomes=planned_outcomes, skipped_by_outcome=dict(planned_outcomes),
        )
        return df, report

    # Pass 1: whole chains (fully coded and fallback persons), drawn exactly as before the keep-readable rule. In
    # the whole_chain mode every candidate is drawn here, in sorted order, as base commit 8a13c796 did.
    whole_chain_persons = sorted(p for p in groups
                                 if mode == MODE_WHOLE_CHAIN or plans[p].outcome in _WHOLE_CHAIN_OUTCOMES)
    for person_id in whole_chain_persons:
        group = groups[person_id]
        wegmin = group["wegmin_imp1"].astype(float)
        # Require a complete, code-free own duration on EVERY trip; partial
        # chains cannot be reconstructed and go to stage B.
        if not valid_wegmin_minutes(wegmin.to_numpy()).all():
            skipped_persons.add(person_id)
            n_bad_wegmin += 1
            continue

        trip_durations_s = wegmin.to_numpy() * 60.0
        purposes = group["following_purpose"].tolist()

        first_departure_pool = departure_pool_by_purpose.get(purposes[0])
        if first_departure_pool is None:
            first_departure_pool = departure_pool_all
            departure_fallback_purposes.add(purposes[0])
        if len(first_departure_pool) == 0:
            # No anchor pool at all (no valid person; only reachable in the keep_readable mode, the whole_chain
            # mode returns early above): the chain needs an anchor draw, so it goes to stage B.
            skipped_persons.add(person_id)
            n_no_pool += 1
            continue

        chain = None
        last_attempt_state = None  # (anchor, drawn_dwells) of the last full draw
        for attempt in range(max_attempts):
            # Progressive anchor tightening: an overflow is most often caused
            # by a late anchor, and re-drawing from the FULL pool just repeats
            # that failure mode.  Attempt k therefore restricts the anchor
            # pool to values below its (1 - k/max_attempts) quantile, so the
            # last attempt draws from the earliest part of the distribution —
            # maximising the dwell budget left for the deterministic
            # dwell-scaling pass below.
            if attempt == 0:
                anchor_pool = first_departure_pool
            else:
                quantile = 1.0 - attempt / max_attempts
                cutoff = float(np.quantile(first_departure_pool, quantile))
                anchor_pool = first_departure_pool[first_departure_pool <= cutoff]
                if len(anchor_pool) == 0:
                    anchor_pool = np.array([float(np.min(first_departure_pool))])
            anchor = float(rng.choice(anchor_pool))
            departure = anchor
            drawn_dwells: list = []
            departures, arrivals = [], []
            for i, duration_s in enumerate(trip_durations_s):
                arrival = departure + duration_s
                departures.append(departure)
                arrivals.append(arrival)
                if i + 1 < len(trip_durations_s):
                    pool = activity_pool(purposes[i])
                    if len(pool) == 0:
                        # No activity-duration pool at all: cannot chain trips.
                        departures = None
                        break
                    dwell = float(rng.choice(pool))
                    drawn_dwells.append(dwell)
                    departure = arrival + dwell
            if departures is None:
                break
            last_attempt_state = (anchor, drawn_dwells)
            if arrivals[-1] <= max_plan_time_seconds:
                chain = (departures, arrivals)
                break

        if chain is None and last_attempt_state is not None:
            # Deterministic fit: the blind redraws all overflowed, but the
            # chain may still FIT by compressing the drawn dwells.  Allocate
            # the floor (MIN_ACTIVITY_SECONDS) to every activity, distribute
            # the remaining dwell budget proportionally to the drawn dwells —
            # the chain then ends exactly at the bound and every dwell stays
            # at or above the floor.  Only when even that is impossible (the
            # fixed trip durations alone exceed the bound, or the budget falls
            # below the floor) is the person skipped to stage B.
            anchor, drawn_dwells = last_attempt_state
            n_activities = len(trip_durations_s) - 1
            dwell_budget = (
                max_plan_time_seconds - anchor - float(np.sum(trip_durations_s))
            )
            if n_activities > 0 and dwell_budget > n_activities * MIN_ACTIVITY_SECONDS:
                scaled = _scaled_dwells(drawn_dwells, dwell_budget)
                departures, arrivals = [], []
                departure = anchor
                for i, duration_s in enumerate(trip_durations_s):
                    arrival = departure + duration_s
                    departures.append(departure)
                    arrivals.append(arrival)
                    if i + 1 < len(trip_durations_s):
                        departure = arrival + float(scaled[i])
                # The scaled chain ends at the bound up to float rounding; clamp it so a rounding error of the
                # summed dwells cannot push the person past the bound (and to stage B). Not in the whole_chain
                # mode, which reproduces the base behaviour byte-identically.
                if mode == MODE_KEEP_READABLE:
                    arrivals[-1] = min(arrivals[-1], max_plan_time_seconds)
                chain = (departures, arrivals)
                n_dwell_scaled += 1

        if chain is None:
            skipped_persons.add(person_id)
            n_bound_giveups += 1
            continue

        df.loc[group.index, "departure_time"] = chain[0]
        df.loc[group.index, "arrival_time"] = chain[1]
        imputed_legs.loc[group.index] = True
        imputed_persons.add(person_id)

    # Pass 2: keep every readable time; fill the partial legs and the runs of missing legs.
    keep_readable_persons = ([] if mode == MODE_WHOLE_CHAIN
                             else sorted(p for p in groups if plans[p].outcome in _KEEP_READABLE_OUTCOMES))
    for person_id in keep_readable_persons:
        group = groups[person_id]
        plan = plans[person_id]
        dep = plan.departure_s.copy()
        arr = plan.arrival_s.copy()
        duration_s = group["wegmin_imp1"].astype(float).to_numpy() * 60.0
        purposes = group["following_purpose"].tolist()
        filled = True
        for start, stop, kind in plan.runs:
            n_run = stop - start
            own_s = float(duration_s[start:stop].sum())
            # Dwell purposes: the activity at the destination of the leg BEFORE each drawn dwell.
            if kind == RUN_BETWEEN:
                dwell_purposes = purposes[start - 1:stop]
            elif kind == RUN_LEADING:
                dwell_purposes = purposes[start:stop]
            else:
                dwell_purposes = purposes[start - 1:stop - 1]
            pools = [activity_pool(purpose) for purpose in dwell_purposes]
            if any(len(pool) == 0 for pool in pools):
                filled = False
                break
            if kind == RUN_BETWEEN:
                # One draw, scaled so the run fills the gap between the readable anchors exactly.
                gap_s = dep[stop] - arr[start - 1]
                dwells = _scaled_dwells([float(rng.choice(pool)) for pool in pools], gap_s - own_s)
                time_s = arr[start - 1]
                for j in range(n_run):
                    time_s += dwells[j]
                    dep[start + j] = time_s
                    time_s += duration_s[start + j]
                    arr[start + j] = time_s
                continue
            placed = False
            dwells = None
            for _attempt in range(max_attempts):
                # Every dwell of a run keeps the activity floor (the plan's fit check assumed it).
                dwells = [max(float(rng.choice(pool)), MIN_ACTIVITY_SECONDS) for pool in pools]
                if kind == RUN_LEADING:
                    placed = dep[stop] - own_s - float(np.sum(dwells)) >= 0.0
                else:
                    placed = arr[start - 1] + own_s + float(np.sum(dwells)) <= max_plan_time_seconds
                if placed:
                    break
            if not placed:
                # The plan guarantees the floors fit: scale the last draw to end exactly at the day's edge.
                budget_s = (dep[stop] - own_s if kind == RUN_LEADING
                            else max_plan_time_seconds - arr[start - 1] - own_s)
                dwells = _scaled_dwells(dwells, budget_s)
                n_dwell_scaled += 1
            if kind == RUN_LEADING:
                time_s = dep[stop]
                for j in reversed(range(n_run)):
                    time_s -= dwells[j]
                    arr[start + j] = time_s
                    time_s -= duration_s[start + j]
                    dep[start + j] = time_s
                # Float rounding of the summed dwells must not start the day before midnight.
                dep[start] = max(dep[start], 0.0)
            else:
                time_s = arr[start - 1]
                for j in range(n_run):
                    time_s += dwells[j]
                    dep[start + j] = time_s
                    time_s += duration_s[start + j]
                    arr[start + j] = time_s
                # Float rounding of the summed dwells must not end the day past the bound (stage B would follow).
                arr[stop - 1] = min(arr[stop - 1], max_plan_time_seconds)
        if not filled:
            # No activity-duration pool at all: the run cannot be placed.
            skipped_persons.add(person_id)
            n_no_pool += 1
            continue
        # The readable times stay as the plan read them: byte-identical, or moved by 24 h where the plan reads a
        # leg after a run of coded legs on the next day; the missing ones are the filled values.
        df.loc[group.index, "departure_time"] = dep
        df.loc[group.index, "arrival_time"] = arr
        imputed_legs.loc[group.index[plan.imputed_legs]] = True
        imputed_persons.add(person_id)

    # Recompute trip_duration for the rows with an imputed time.
    if imputed_persons:
        mask = imputed_legs.to_numpy()
        df.loc[mask, "trip_duration"] = (
            df.loc[mask, "arrival_time"] - df.loc[mask, "departure_time"]
        )

    # -------------------------------------------------------------- reporting
    n_candidates = len(nan_time_persons)
    n_imputed = len(imputed_persons)
    n_skipped = len(skipped_persons)
    logger.info(
        "[popsim.time_imputation] imputed %d/%d (%.1f%%) coded-time persons from own "
        "wegmin_imp1 + empirical anchors; skipped %d (%.1f%%) -> stage B "
        "(%d missing/coded wegmin_imp1, %d exceeded the %.0fh plan bound after "
        "%d attempts + dwell scaling, %d without an activity pool, %d absent from the table); "
        "n_dwell_scaled=%d (%.1f%% of candidates saved by proportional dwell scaling); %d persons with complete "
        "times kept out of the pools because their placed times stay inconsistent (ADR-0220).",
        n_imputed, n_candidates,
        100.0 * n_imputed / n_candidates if n_candidates > 0 else 0.0,
        n_skipped,
        100.0 * n_skipped / n_candidates if n_candidates > 0 else 0.0,
        n_bad_wegmin, n_bound_giveups, max_plan_time_seconds / 3600.0,
        max_attempts, n_no_pool, len(missing_from_table),
        n_dwell_scaled,
        100.0 * n_dwell_scaled / n_candidates if n_candidates > 0 else 0.0,
        n_pool_inconsistent,
    )
    # Planned outcomes (decided before any draw) versus what was written: a plan that needed a draw which could not
    # be made (no pool, bound) is skipped to stage B and counted under its planned outcome.
    written = {outcome: 0 for outcome in OUTCOMES}
    for person_id in imputed_persons:
        written[plans[person_id].outcome] += 1
    skipped_by_outcome = {outcome: 0 for outcome in OUTCOMES}
    for person_id in skipped_persons & set(plans):
        skipped_by_outcome[plans[person_id].outcome] += 1
    skipped_by_outcome[OUTCOME_ABSENT_FROM_TABLE] = len(missing_from_table)
    # Primary (readable times kept) versus not kept (whole chain rewritten, or skipped to stage B) among the
    # candidates WITH a readable time, from the successful writes; a fully coded chain has none to keep.
    readable_outcomes = (OUTCOME_PARTIAL_ONLY, OUTCOME_GAP_FILLED, OUTCOME_WHOLE_CHAIN_FALLBACK, OUTCOME_WHOLE_CHAIN_MODE)
    n_with_readable = sum(planned_outcomes[outcome] for outcome in readable_outcomes)
    n_kept_readable = written[OUTCOME_PARTIAL_ONLY] + written[OUTCOME_GAP_FILLED]
    n_rewritten_readable = written[OUTCOME_WHOLE_CHAIN_FALLBACK] + written[OUTCOME_WHOLE_CHAIN_MODE]
    n_skipped_readable = sum(skipped_by_outcome[outcome] for outcome in readable_outcomes)
    not_kept_share = (1.0 - n_kept_readable / n_with_readable) if n_with_readable else 0.0
    # The whole_chain mode keeps no readable time by design: no warning there.
    warn = mode == MODE_KEEP_READABLE and not_kept_share > whole_chain_fallback_warn_share
    log = logger.warning if warn else logger.info
    # The stage-A outcome summary of the trip build (it writes no per-run report file): one line with every count.
    log("[popsim.time_imputation] stage A (%s mode) of %d candidates: planned no imputation needed %d, partial legs "
        "only %d, gap-filled %d, fully coded %d, whole-chain fallback %d, whole chain by mode %d; written partial %d, "
        "gap-filled %d, fully coded %d, whole-chain fallback %d, whole chain by mode %d; skipped to stage B %d/%d "
        "(%.1f%% of candidates). Among the %d with a readable time: kept readable %d (%.1f%%), rewritten whole %d, "
        "skipped %d (not kept %.1f%%; warn bound %.0f%%).",
        mode, n_candidates, planned_outcomes[OUTCOME_NO_IMPUTATION], planned_outcomes[OUTCOME_PARTIAL_ONLY],
        planned_outcomes[OUTCOME_GAP_FILLED], planned_outcomes[OUTCOME_FULLY_CODED],
        planned_outcomes[OUTCOME_WHOLE_CHAIN_FALLBACK], planned_outcomes[OUTCOME_WHOLE_CHAIN_MODE],
        written[OUTCOME_PARTIAL_ONLY], written[OUTCOME_GAP_FILLED], written[OUTCOME_FULLY_CODED],
        written[OUTCOME_WHOLE_CHAIN_FALLBACK], written[OUTCOME_WHOLE_CHAIN_MODE], n_skipped, n_candidates,
        100.0 * n_skipped / n_candidates if n_candidates else 0.0, n_with_readable, n_kept_readable,
        100.0 * n_kept_readable / n_with_readable if n_with_readable else 0.0, n_rewritten_readable,
        n_skipped_readable, 100.0 * not_kept_share, 100.0 * whole_chain_fallback_warn_share)
    if departure_fallback_purposes:
        logger.info(
            "[popsim.time_imputation] first-departure pool fell back to the ungrouped "
            "pool for purposes %s (no valid person starts the day with that purpose).",
            sorted(departure_fallback_purposes),
        )
    if activity_fallback_purposes:
        logger.info(
            "[popsim.time_imputation] activity-duration pool fell back to the "
            "ungrouped pool for purposes %s.",
            sorted(activity_fallback_purposes),
        )

    report = TimeImputationReport(
        n_candidates=n_candidates,
        n_imputed=n_imputed,
        n_skipped=n_skipped,
        imputed_persons=imputed_persons,
        skipped_persons=skipped_persons,
        n_dwell_scaled=n_dwell_scaled,
        n_no_imputation_needed=planned_outcomes[OUTCOME_NO_IMPUTATION],
        n_partial_only=written[OUTCOME_PARTIAL_ONLY],
        n_gap_filled=written[OUTCOME_GAP_FILLED],
        n_fully_coded=written[OUTCOME_FULLY_CODED],
        n_whole_chain_fallback=written[OUTCOME_WHOLE_CHAIN_FALLBACK],
        n_whole_chain_mode=written[OUTCOME_WHOLE_CHAIN_MODE],
        planned_outcomes=planned_outcomes,
        skipped_by_outcome=skipped_by_outcome,
        imputed_legs=imputed_legs,
    )
    return df, report
