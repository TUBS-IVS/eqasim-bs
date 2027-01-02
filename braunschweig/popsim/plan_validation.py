"""Logical validation (and repair) of popsim_mid activity-chain plans.

Mirrors the invariants eqasim enforces on HTS trips (data/hts/hts.py) and adds
the ones eqasim only assumes (home chain-closure). Reports issues per person and
can repair fixable plans (delegating time repair to eqasim's fix_trip_times).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

# Hard import: the eqasim hts helpers are a non-negotiable dependency for time
# repair.  If the import fails, the module cannot function — fail loudly instead
# of falling back to a re-implementation.
from data.hts import hts  # noqa: E402

from braunschweig.popsim.closure_dwell import CLOSURE_GLOBAL_FALLBACK_WARN_RATE
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.popsim.mid_day_placement import (
    DAY_PLACEMENT_INCONSISTENT_COLUMN, MID_DAY_PLACEMENTS, MODE_CLOCK_ORDER, MODE_NEXT_DAY_FLAG,
    repair_placed_trip_times,
)

#: Column carrying the per-donor overnight open-day-end decision (issue #694). Defined HERE, the
#: low-level module every trip stage already hashes, and imported by
#: ``braunschweig.popsim.overnight_open_end``, so no stage reaches that module just by importing
#: this one.
KEEPS_OPEN_END_COLUMN = "keeps_open_end"

logger = logging.getLogger(__name__)

# How long (seconds) after the last arrival the synthetic return-home trip departs.
# Represents the minimum dwell time at the last activity before heading home.
HOME_CLOSURE_DWELL_S = 3600.0

# Absolute plan-time bound (seconds) = the simulated day. eqasim's GenerateConfig
# ends the qsim at 30:00 and braunschweig.matsim.simulation.plan_check asserts that
# the written config agrees with this constant (ADR-0146, issue #443). Chains
# crossing midnight may legitimately pass 24h via the +24h shift in
# hts.fix_trip_times; a chain beyond the simulated day cannot be lived in the
# simulation and is classified unfixable, so build_validated_trip_table replaces it
# with an attribute-matched donor chain instead. This is the
# authoritative constant; trips_stage imports it for its final backstop assertion,
# time_imputation and departure_time_model for their guards.
MAX_PLAN_TIME_SECONDS = 30 * 3600

#: Optional column of the trip table: minutes after the arrival of a trip at which its stay was reported to go on
#: still, because business trips inside the stay at work left the diary (``mid.leg_repairs`` rule 8, ADR-0316). Set
#: on a day's last trip only, NaN elsewhere. The closing way home starts after that moment.
REPORTED_STAY_MINUTES_COLUMN = "reported_stay_minutes"

# Above this share of persons routed to the resample because their repaired chain
# exceeds the bound, the bound and the donor pool disagree structurally (WARN);
# below it the resample is a routine tail effect (INFO). ASSUMPTION (ADR-0146):
# 1 % -- at 100 % the measured share was 0.2 % with the former 36 h bound.
BOUND_RESAMPLE_WARN_RATE = 0.01

# Above this share of appended closures needing the plan-time cap, the EMPIRICAL
# dwell distribution and the chains it is asked to close disagree badly enough to
# warrant a WARNING (a capped dwell is no longer the drawn one, so those rows stop
# being distributed like the observed durations). At or below it the cap is a
# routine tail effect and is reported at INFO. Controller ruling R19; the 5 % level
# is the one pre-registered in the design spec (section 2.3).
CLOSURE_CAP_WARN_RATE = 0.05

# Above this share of within-person chain links whose origin purpose had to be rewritten
# by enforce_purpose_chain_consistency, the trips were reordered on a large scale after
# the diary build and the chains no longer follow the diaries (WARN). ASSUMPTION (issue
# #258): 1 % -- the probe on 60,000 MiD 2023 donors measured 0.07 % of links before the
# departure-tie fix, nearly all of them on persons the resample replaces anyway.
PURPOSE_CHAIN_REPAIR_WARN_RATE = 0.01

# Performance switch shared by every stage that reaches PlanValidator.  Kept in
# this leaf module so the public validator and its synpp callers cannot drift.
KEY_VECTORIZED_PLAN_VALIDATION = "braunschweig.performance.plan_validation"
DEFAULT_VECTORIZED_PLAN_VALIDATION = True

# The only columns hts.fix_trip_times reads (it writes the two times), and the only
# ones hts.compute_activity_duration reads. Both helpers shift the whole frame they
# are given, so they run on these columns alone (ADR-0135);
# tests/test_popsim_plan_validation_memory.py pins that the narrow call equals the
# full-table one.
_FIX_TRIP_TIMES_COLUMNS = ("departure_time", "arrival_time", "is_first_trip", "is_last_trip")
_ACTIVITY_DURATION_COLUMNS = ("departure_time", "arrival_time", "is_last_trip")


@dataclass(frozen=True)
class RepairReport:
    """Summary of how ``repair_trips`` classified each person."""

    n_persons: int
    n_valid: int
    n_repaired: int
    n_unfixable: int
    repaired_persons: set
    unfixable_persons: set


@dataclass(frozen=True)
class PlanIssue:
    person_id: object
    code: str
    message: str


@dataclass(frozen=True)
class ValidationReport:
    n_persons: int
    n_invalid_persons: int
    issues: list
    issue_counts: dict

    @property
    def is_valid(self) -> bool:
        return self.n_invalid_persons == 0

    @property
    def n_invalid(self) -> int:
        return self.n_invalid_persons


def _eqasim_fix_trip_times(df_trips: pd.DataFrame) -> pd.DataFrame:
    """Delegate time repair to ``hts.fix_trip_times``.

    Ensures the columns required by the eqasim helper exist (``trip_id`` as a
    sortable integer, ``is_first_trip``, ``is_last_trip``) before calling it.
    The helper modifies its input in-place and also returns it; we return the
    result so callers receive the (possibly re-sorted) frame.

    ``hts.fix_trip_times`` uses ``shift()`` on the frame as passed, so the data
    must be sorted by ``(person_id, trip_id)`` before the call.  If only a
    string ``trip_key`` is available, a temporary integer order is derived from
    within-person rank to satisfy the sort requirement.

    Memory (ADR-0135): ``hts.fix_trip_times`` shifts the WHOLE frame it is given,
    up to once per repair round, but reads only :data:`_FIX_TRIP_TIMES_COLUMNS`
    and writes only the two times, without reordering rows. It therefore runs on a
    copy of those four columns and the repaired times are written back; on the
    wide MiD trip table every shift would otherwise copy all donor columns.
    """
    # Ensure an integer trip_id exists for compute_first_last / fix_trip_times.
    # sort_values returns a new frame, so nothing below writes into the caller's table.
    if "trip_id" not in df_trips.columns:
        # Derive a temporary integer order from within-person departure-time rank.
        df = df_trips.sort_values(["person_id", "departure_time"])
        df["trip_id"] = df.groupby("person_id").cumcount()
    else:
        df = df_trips.sort_values(["person_id", "trip_id"])

    # (Re-)derive is_first_trip / is_last_trip, which fix_trip_times relies on, so
    # they are consistent after any sort/append operations.
    df = hts.compute_first_last(df)

    times = hts.fix_trip_times(df[list(_FIX_TRIP_TIMES_COLUMNS)].copy())
    df["departure_time"] = times["departure_time"]
    df["arrival_time"] = times["arrival_time"]
    return df


def _repair_flag_placed_trip_times(df_trips: pd.DataFrame) -> pd.DataFrame:
    """The time repair of a table whose days the MiD next-day flag placed: never a 24 h shift.

    Same order and boundary flags as :func:`_eqasim_fix_trip_times`, then
    ``mid_day_placement.repair_placed_trip_times`` on the four columns it reads (ADR-0135), for the persons not
    marked yet (a marked person keeps its times). A person it finds inconsistent keeps its times and gets ``True`` in
    :data:`DAY_PLACEMENT_INCONSISTENT_COLUMN`, added to the marks already there (a mark is never cleared; a row
    without a value counts as unmarked), so every later validation reports the person unfixable even after a re-sort
    hides the diary-order conflict. No own duration is passed: the build already swapped what the own duration
    corroborates, and a later pass meets only those chains and stage-A chains, neither with a negative duration.
    """
    if "trip_id" not in df_trips.columns:
        df = df_trips.sort_values(["person_id", "departure_time"])
        df["trip_id"] = df.groupby("person_id").cumcount()
    else:
        df = df_trips.sort_values(["person_id", "trip_id"])
    df = hts.compute_first_last(df)
    marked = (df[DAY_PLACEMENT_INCONSISTENT_COLUMN] == True).to_numpy() \
        if DAY_PLACEMENT_INCONSISTENT_COLUMN in df.columns else np.zeros(len(df), dtype=bool)  # noqa: E712
    # A person marked by an earlier pass keeps its times: the build refused its repair (its own duration may have
    # contradicted a swap), so a later pass must not repair it now. Whole persons are left out, so the boundary flags
    # of the others stay valid.
    marked_person = df["person_id"].isin(set(df.loc[marked, "person_id"])).to_numpy()
    inconsistent = marked.copy()
    if (~marked_person).any():
        repair = repair_placed_trip_times(df.loc[~marked_person, list(_FIX_TRIP_TIMES_COLUMNS)])
        df.loc[~marked_person, "departure_time"] = repair.times["departure_time"]
        df.loc[~marked_person, "arrival_time"] = repair.times["arrival_time"]
        inconsistent[~marked_person] |= repair.inconsistent
    df[DAY_PLACEMENT_INCONSISTENT_COLUMN] = inconsistent
    return df


def _append_return_home(
    df_trips: pd.DataFrame, dwell_s: float, *, dwell_model=None,
    max_plan_time_seconds: float = MAX_PLAN_TIME_SECONDS,
    keep_open_end_column: str | None = None,
) -> pd.DataFrame:
    """Append a synthetic return-home trip for each person whose day does not end at home.

    For each person whose last trip (by departure_time order) has
    ``following_purpose != "home"`` -- and, when ``keep_open_end_column`` is given,
    whose last trip does NOT carry ``True`` in that column (an overnight open day end
    that is kept, issue #694) -- one row is appended with:

    - ``departure_time = last.arrival_time + dwell``, where ``dwell`` is
      ``dwell_model.draw(last.following_purpose, last.arrival_time)`` when a
      :class:`~braunschweig.popsim.closure_dwell.ClosureDwellModel` is given
      (drawn from what MiD donors actually report for the same purpose and
      arrival band), else the constant ``dwell_s``. Where
      :data:`REPORTED_STAY_MINUTES_COLUMN` holds a value, ``dwell`` is longer than it: the model draws from the
      observed stays that lasted longer (``ClosureDwellModel.draw``), and ``dwell_s`` is added to it.

      **The plan-time cap is an EMPIRICAL-path behaviour only** (controller
      ruling R19). Only a DRAWN dwell can be long enough to push a chain past
      ``max_plan_time_seconds`` that the constant would have left inside it, so
      the cap applies ONLY when an empirical model was given
      (``dwell_model.report["kind"] == "empirical"``). With ``fixed_1h`` or no
      model the behaviour is exactly what it was before issue #367: no cap, and
      a chain that ends up beyond the bound is left to the existing post-repair
      bound validation, which classifies the person unfixable so the caller replaces
      the chain (``trips.build_validated_trip_table`` cascade).
      Capping the constant path too would have made that path non-byte-identical
      and could produce a zero-duration final activity.

      When the cap does apply, ``dwell`` is reduced just enough to bring the
      appended arrival back to the bound, but never below the
      ``HOME_CLOSURE_DWELL_S`` floor: if even that floor would breach the bound
      (the outbound travel time alone already consumes the remaining budget), the
      row is NOT capped and goes to the same bound validation / resample as on the
      constant path - a plausible closing activity is worth more than a
      technically-inside-the-bound one-minute stop. The outbound ``travel_time``
      is never shortened, since that would misrepresent the return trip's actual
      duration. Each capped draw is counted (in ``dwell_model.report["n_capped"]``)
      and the rate is logged; it WARNs above :data:`CLOSURE_CAP_WARN_RATE` and is
      INFO otherwise.
    - ``arrival_time = departure_time + travel_time``
      where ``travel_time = last.arrival_time - last.departure_time`` (symmetric
      assumption: the return trip takes the same time as the outbound leg; if
      ``trip_duration`` is available and non-NaN that is preferred)
    - ``preceding_purpose = last.following_purpose``
    - ``following_purpose = "home"``
    - ``mode = last.mode`` if the column exists and the value is not missing, else
      ``"car"`` as a conservative default. The closures that needed this fill are counted
      against all appended return-home legs and logged as a primary-vs-fallback rate
      (``[plan_validation.return_home_mode]``; WARNING above the shared fallback
      threshold). Task 7 replaces unfixable persons by resampling.
    - ``is_first_trip = False``, ``is_last_trip = True``; the old last trip's
      ``is_last_trip`` is flipped to ``False``
    - ``is_synthetic_closure = True`` (new column, ``False`` on every original
      row) so downstream processing can identify synthetic rows without
      inspecting timing heuristics.
    - ``trip_key = f"{person_id}_closure"`` when the ``trip_key`` column exists
      on the input frame.
    - ``to_own_workplace = False`` when that column exists (the trip build's own-workplace
      marker, ``trips.OWN_WORKPLACE_COLUMN``; issue #709).
    - ``followed_by_dropped_leg = False`` when that column exists (the trip build's
      dropped-successor marker, ``trips.FOLLOWED_BY_DROPPED_LEG_COLUMN``; issue #709).
    - ``time_imputed = False`` when that column exists (the trip build's imputed-time
      marker, ``trips.TIME_IMPUTED_COLUMN``; issue #709).
    - ``keep_open_end_column = False`` when that column is given (the person's
      decision, so a later repair pass finds no null in it). Without it the
      column, if present, gets ``NaN`` like every other column (pre-#694 behaviour).

    All other columns are set to ``NaN`` / their dtype default. The caller must
    re-run ``hts.compute_activity_duration`` to keep ``activity_duration``
    consistent.

    Args:
        df_trips: Trip table (see module docstring for required columns).
        dwell_s: Constant dwell (seconds) used when ``dwell_model`` is ``None``.
        dwell_model: Optional ``ClosureDwellModel`` supplying an empirically
            drawn dwell time per (purpose, arrival time) instead of the constant.
            A ``fixed`` model draws the constant and is NOT capped (see above).
        max_plan_time_seconds: Plan-time bound (seconds) the appended arrival
            should not exceed on the EMPIRICAL path (see the capping rule above);
            normally the caller's ``PlanValidator.max_plan_time_seconds``.
        keep_open_end_column: Name of a boolean per-row column whose ``True`` on a
            person's last trip exempts the person from the closure; ``None`` (the
            default) closes every open day end. The caller validates the column.
    """
    # sort_values returns a new frame (the caller's table is never modified), and
    # ignore_index gives the fresh RangeIndex that .reset_index(drop=True) did,
    # without a further full copy of the table (ADR-0135).
    df = df_trips.sort_values(["person_id", "departure_time"], ignore_index=True)

    # The column must exist on every path (including the early-return below) so
    # callers can rely on it regardless of whether any closure was appended.
    # ADDITIVE ONLY: a second repair_trips pass on an already-repaired table
    # (e.g. trips._impute_nan_time_unfixable's stage-A re-repair, the normal
    # production path) must not reset an earlier pass's True flags back to
    # False, so the column is created (defaulting to False) only when absent.
    if "is_synthetic_closure" not in df.columns:
        df["is_synthetic_closure"] = False
    else:
        df["is_synthetic_closure"] = df["is_synthetic_closure"].fillna(False).astype(bool)

    # Identify the index of each person's last trip: the LAST row of the person in the
    # (person_id, departure_time) sort above. The multi-key sort is stable, so on a
    # departure-time tie (MiD reports 0-minute legs) the diary order decides. idxmax would
    # return the FIRST tied row instead and anchor the closure on a trip that is not the
    # last one, breaking the purpose chain (issue #258).
    last_rows = df.drop_duplicates("person_id", keep="last")

    # Performance (audit H, P1-F2): only the persons that do NOT end at home need a
    # closure, so the loop below visits just those last rows, in the same ascending
    # person_id order as before. The order matters: dwell_model.draw consumes RNG, so
    # draw calls must happen in exactly the former sequence with the same arguments.
    # The row values are read from per-column numpy arrays instead of one df.loc row
    # Series per person. Both give equal values (a scalar may differ in Python type,
    # e.g. int vs np.int64), and pd.DataFrame(rows_to_append) infers the column types
    # again, so the result is unchanged. Known exception outside production: a nullable
    # Int64 trip_id with a person whose trip_ids are all <NA> yields an object column
    # holding Python int instead of np.int64 (equal values); no stage builds one.
    needs_closure = (last_rows["following_purpose"] != "home").to_numpy()
    if keep_open_end_column is not None:
        needs_closure &= ~last_rows[keep_open_end_column].to_numpy(dtype=bool)
    closure_rows = last_rows.loc[needs_closure]
    closure_idx = closure_rows.index.to_numpy()
    # The appended rows take the ids as stored, so an integer person_id keeps its
    # dtype. Until audit H the ids passed through a pandas Index, which widened an
    # int32 column (np.arange ids on Windows) to int64 as a side effect; Linux
    # production ids are int64 already, so production output is unchanged.
    closure_person_ids = closure_rows["person_id"].to_numpy()
    closure_purposes = closure_rows["following_purpose"].to_numpy()
    closure_departures = closure_rows["departure_time"].to_numpy()
    closure_arrivals = closure_rows["arrival_time"].to_numpy()
    has_trip_duration = "trip_duration" in df.columns
    closure_trip_durations = closure_rows["trip_duration"].to_numpy() if has_trip_duration else None
    has_mode = "mode" in df.columns
    closure_modes = closure_rows["mode"].to_numpy() if has_mode else None
    closure_stay_s = (
        closure_rows[REPORTED_STAY_MINUTES_COLUMN].fillna(0).to_numpy(dtype=float) * 60.0
        if REPORTED_STAY_MINUTES_COLUMN in df.columns else None)
    has_trip_key = "trip_key" in df.columns
    # Per-person trip_id maximum computed once (a groupby, NaN skipped exactly like
    # Series.max) instead of one full-frame scan per closure. The value is only a
    # placeholder that keeps the sort stable; it is renumbered downstream.
    has_trip_id = "trip_id" in df.columns
    if has_trip_id:
        max_trip_id_by_person = df.groupby("person_id", sort=False)["trip_id"].max()
        closure_max_trip_ids = max_trip_id_by_person.reindex(closure_person_ids).to_numpy()
    else:
        closure_max_trip_ids = None

    rows_to_append = []
    idx_to_flip = []  # old last-trip indices that need is_last_trip -> False
    n_capped = 0
    n_cap_impossible = 0
    n_mode_filled = 0  # closures whose mode had to be filled with the "car" default
    # Ruling R19: only a DRAWN dwell can exceed the bound where the constant would
    # not have; capping the constant path would change the pre-#367 behaviour.
    cap_applies = dwell_model is not None and dwell_model.report.get("kind") == "empirical"

    for i, idx in enumerate(closure_idx):
        person_id = closure_person_ids[i]
        purpose = closure_purposes[i]
        last_arrival = float(closure_arrivals[i])

        # Symmetric travel-time estimate: same duration as the outbound trip.
        # Prefer explicit trip_duration if available and non-NaN; otherwise use
        # the difference of times recorded in the row.
        if has_trip_duration and not pd.isna(closure_trip_durations[i]):
            travel_time = float(closure_trip_durations[i])
        else:
            travel_time = max(0.0, last_arrival - float(closure_departures[i]))

        stay_s = float(closure_stay_s[i]) if closure_stay_s is not None else 0.0
        if dwell_model is None:
            dwell = dwell_s + stay_s
        elif stay_s > 0:
            dwell = dwell_model.draw(purpose, last_arrival, reported_stay_s=stay_s, rest_s=HOME_CLOSURE_DWELL_S)
        else:
            dwell = dwell_model.draw(purpose, last_arrival)

        dep = last_arrival + dwell
        arr = dep + travel_time

        if cap_applies and arr > max_plan_time_seconds:
            # Shrink the DRAWN dwell so the appended arrival respects the bound; the
            # outbound travel_time is preserved unchanged. The shrunk dwell must still
            # leave a plausible closing activity, so it is floored at
            # HOME_CLOSURE_DWELL_S; when the bound cannot accommodate even that floor,
            # the row is left UNCAPPED for the post-repair bound validation (which
            # resamples the person), exactly as on the constant path.
            capped_dwell = max_plan_time_seconds - travel_time - last_arrival
            if capped_dwell >= HOME_CLOSURE_DWELL_S + stay_s:
                dwell = capped_dwell
                dep = last_arrival + dwell
                arr = dep + travel_time
                n_capped += 1
                dwell_model.report["n_capped"] = dwell_model.report.get("n_capped", 0) + 1
            else:
                n_cap_impossible += 1

        if has_mode and not pd.isna(closure_modes[i]):
            mode = closure_modes[i]
        else:
            mode = "car"
            n_mode_filled += 1

        new_row = {col: np.nan for col in df.columns}
        new_row.update({
            "person_id": person_id,
            "departure_time": dep,
            "arrival_time": arr,
            "preceding_purpose": purpose,
            "following_purpose": "home",
            "mode": mode,
            "is_first_trip": False,
            "is_last_trip": True,
            "is_synthetic_closure": True,
        })
        if has_trip_key:
            new_row["trip_key"] = f"{person_id}_closure"
        # A synthetic return goes home, never to the own workplace (issue #709, ADR-0219): the
        # trip build's marker is False on it, not missing.
        if "to_own_workplace" in df.columns:
            new_row["to_own_workplace"] = False
        # It is no raw MiD leg, so no dropped raw leg follows it (trips.FOLLOWED_BY_DROPPED_LEG_COLUMN).
        if "followed_by_dropped_leg" in df.columns:
            new_row["followed_by_dropped_leg"] = False
        # Its times are invented, which is_synthetic_closure marks; the imputed-time marker
        # (trips.TIME_IMPUTED_COLUMN) is False on it, not missing.
        if "time_imputed" in df.columns:
            new_row["time_imputed"] = False
        if keep_open_end_column is not None:
            new_row[keep_open_end_column] = False
        # Carry over trip_id as a placeholder so sort remains stable; will be
        # re-derived by compute_first_last after appending.
        if has_trip_id:
            new_row["trip_id"] = closure_max_trip_ids[i] + 1

        rows_to_append.append(new_row)
        idx_to_flip.append(idx)

    if not rows_to_append:
        return df

    log_fallback_rate(
        logger, "plan_validation.return_home_mode", n_mode_filled, len(rows_to_append),
        what='appended return-home legs whose mode was missing and was filled with "car"',
    )

    if n_capped or n_cap_impossible:
        n_draws = len(rows_to_append)
        cap_rate = n_capped / max(n_draws, 1)
        # WARN only above the pre-registered rate (ruling R19): an occasional capped
        # tail draw is expected, a systematic one means the drawn distribution and the
        # chains being closed disagree.
        log = logger.warning if cap_rate > CLOSURE_CAP_WARN_RATE else logger.info
        log(
            "[popsim.plan_validation] home-closure dwell capped at the %.0fh plan-time "
            "bound for %d/%d (%.2f%%) appended return-home trips (empirical dwell model "
            "only; the dwell was reduced, never the outbound travel time, and never below "
            "the %.1fh floor); %d/%d (%.2f%%) could not be capped without breaching that "
            "floor and are left to the plan-time bound validation",
            max_plan_time_seconds / 3600.0, n_capped, n_draws, 100.0 * cap_rate,
            HOME_CLOSURE_DWELL_S / 3600.0,
            n_cap_impossible, n_draws, 100.0 * n_cap_impossible / max(n_draws, 1),
        )

    # Flip the old last trips to is_last_trip=False before the new rows claim True.
    df.loc[idx_to_flip, "is_last_trip"] = False

    new_df = pd.DataFrame(rows_to_append)
    df = pd.concat([df, new_df], ignore_index=True)
    return df.sort_values(["person_id", "departure_time"], ignore_index=True)


def _log_closure_dwell_rates(report: dict) -> None:
    """Log the closure-dwell fallback/capping rates as explicit ``n/total (rate)`` lines.

    Replaces logging the raw ``ClosureDwellModel.report`` dict verbatim: a rate
    line is directly actionable (CLAUDE.md "no silent fallbacks" — a rate must
    be observable, not just a count buried in a dict repr). Also WARNs when the
    global-fallback rate exceeds ``CLOSURE_GLOBAL_FALLBACK_WARN_RATE``: a
    majority global fallback means the purpose vocabulary of the donor trips
    used to build the model and the purposes seen among the closure rows
    disagree (mismatched taxonomies, or the model built from the wrong donor
    subset) — the closure dwell times are then not scientifically defensible.
    """
    n_draws = report.get("n_draws", 0)
    n_purpose_fallback = report.get("n_fallback_purpose_marginal", 0)
    n_global_fallback = report.get("n_fallback_global", 0)
    n_capped = report.get("n_capped", 0)
    n_reported = report.get("n_reported_stay", 0)
    n_reported_fallback = report.get("n_fallback_reported_stay", 0)
    n_cell_used = n_draws - n_purpose_fallback - n_global_fallback - n_reported_fallback

    def _rate(n: int, total: int) -> float:
        return 100.0 * n / total if total > 0 else 0.0

    logger.info(
        "[popsim.plan_validation] closure dwell: %d draws total, cell %d/%d (%.1f%%), "
        "purpose-marginal fallback %d/%d (%.1f%%), global fallback %d/%d (%.1f%%), "
        "capped %d/%d (%.1f%%)",
        n_draws,
        n_cell_used, n_draws, _rate(n_cell_used, n_draws),
        n_purpose_fallback, n_draws, _rate(n_purpose_fallback, n_draws),
        n_global_fallback, n_draws, _rate(n_global_fallback, n_draws),
        n_capped, n_draws, _rate(n_capped, n_draws),
    )
    if n_reported:
        logger.info(
            "[popsim.plan_validation] closure dwell after a reported end of the stay (ADR-0316): %d draws, %d (%.1f%%) "
            "from observed longer stays, %d (%.1f%%) one hour after the reported end (too few longer stays)",
            n_reported, n_reported - n_reported_fallback, _rate(n_reported - n_reported_fallback, n_reported),
            n_reported_fallback, _rate(n_reported_fallback, n_reported))
    if n_draws > 0 and (n_global_fallback / n_draws) > CLOSURE_GLOBAL_FALLBACK_WARN_RATE:
        logger.warning(
            "[popsim.plan_validation] closure dwell: global-fallback rate %.1f%% exceeds "
            "the %.0f%% warn threshold (CLOSURE_GLOBAL_FALLBACK_WARN_RATE) -- a majority "
            "global fallback means the purpose vocabulary of the donor trips used to "
            "build the closure dwell model and the purposes seen among the closure rows "
            "disagree; investigate before trusting these closure dwell times",
            100.0 * n_global_fallback / n_draws, 100.0 * CLOSURE_GLOBAL_FALLBACK_WARN_RATE,
        )


class PlanValidator:
    """Validate trip/activity chains for logical consistency.

    Checks (per person, on the time-sorted trips):
    - ``departure_after_arrival``: each trip departs at or before it arrives;
    - ``negative_activity_duration``: gap to the next trip is non-negative;
    - ``trip_overlap``: a trip does not arrive after the next trip departs;
    - ``not_time_sorted``: departure times are non-decreasing;
    - ``time_exceeds_bound``: no departure/arrival time exceeds
      ``max_plan_time_seconds`` (post-midnight-shift chains beyond the
      simulated day, 30 h by default, are routed to the resample);
    - (optional) ``home_closure``: the day starts and ends at home (Task 4).

    With ``keep_open_ends=True`` (issue #694) a person whose LAST trip carries
    ``True`` in :data:`KEEPS_OPEN_END_COLUMN`
    keeps an open day end: ``no_home_end`` is not raised for that person and
    ``repair_trips`` appends no return-home trip. Every other check, ``no_home_start``
    included, is unchanged. The column must then exist, hold only booleans without
    nulls, and carry one value per person (ValueError otherwise, never a silent
    default). These column checks run whenever ``keep_open_ends=True``, also with
    ``require_home_closure=False``, where the exemption itself has no effect
    because no home-end check or closure runs. With ``keep_open_ends=False`` (default) the
    column is ignored and the behaviour is exactly the pre-#694 one.

    ``mid_day_placement`` (issue #709 cleanup, ADR-0220) names how the table's days were placed:
    ``clock_order`` (default) repairs the times with ``hts.fix_trip_times``; ``next_day_flag`` (a MiD table placed
    by ``W_FOLGETAG`` in ``trips.build_trip_table``) repairs them without any 24 h shift
    (:func:`_repair_flag_placed_trip_times`). Whenever the table carries
    ``mid_day_placement.DAY_PLACEMENT_INCONSISTENT_COLUMN``, a person with a ``True`` there gets the issue
    ``day_placement_inconsistent`` (unfixable).
    """

    def __init__(self, *, require_home_closure: bool = True,
                 max_plan_time_seconds: float = MAX_PLAN_TIME_SECONDS,
                 vectorized: bool = True,
                 keep_open_ends: bool = False,
                 mid_day_placement: str = MODE_CLOCK_ORDER):
        if mid_day_placement not in MID_DAY_PLACEMENTS:
            raise ValueError(f"[popsim.plan_validation] mid_day_placement={mid_day_placement!r}; expected one of "
                             f"{MID_DAY_PLACEMENTS}")
        self.require_home_closure = require_home_closure
        self.max_plan_time_seconds = max_plan_time_seconds
        self.vectorized = vectorized
        self.keep_open_ends = keep_open_ends
        self.mid_day_placement = mid_day_placement

    def _require_open_end_column(self, df_trips: pd.DataFrame) -> None:
        """Fail fast when ``keep_open_ends`` is on but the decision column is unusable."""
        if KEEPS_OPEN_END_COLUMN not in df_trips.columns:
            raise ValueError(
                f"[popsim.plan_validation] keep_open_ends=True but the trip table has no "
                f"'{KEEPS_OPEN_END_COLUMN}' column ({len(df_trips)} rows); join the "
                f"overnight open-end decision onto every chain first")
        n_null = int(df_trips[KEEPS_OPEN_END_COLUMN].isna().sum())
        if n_null:
            raise ValueError(
                f"[popsim.plan_validation] keep_open_ends=True but '{KEEPS_OPEN_END_COLUMN}' "
                f"is null on {n_null} of {len(df_trips)} trip rows; every chain needs an "
                f"explicit True/False decision")
        n_not_boolean = int((~df_trips[KEEPS_OPEN_END_COLUMN].isin([True, False])).sum())
        if n_not_boolean:
            raise ValueError(
                f"[popsim.plan_validation] keep_open_ends=True but '{KEEPS_OPEN_END_COLUMN}' "
                f"holds a non-boolean value on {n_not_boolean} of {len(df_trips)} trip rows")

    @staticmethod
    def _require_consistent_open_end(sorted_trips: pd.DataFrame) -> None:
        """Fail fast when the decision differs between rows of one person.

        The decision is per chain; both validation paths and the closure append read it
        from the person's last row, so a chain whose rows disagree would be decided by
        whichever row sorts last. One vectorised pass over adjacent rows of the
        ``(person_id, departure_time)``-sorted frame finds every such person.
        """
        flags = sorted_trips[KEEPS_OPEN_END_COLUMN].to_numpy(dtype=bool)
        person_ids = sorted_trips["person_id"].to_numpy()
        if len(flags) < 2:
            return
        changes_within_person = (person_ids[1:] == person_ids[:-1]) & (flags[1:] != flags[:-1])
        if changes_within_person.any():
            n_persons = len(pd.unique(person_ids[1:][changes_within_person]))
            raise ValueError(
                f"[popsim.plan_validation] keep_open_ends=True but '{KEEPS_OPEN_END_COLUMN}' "
                f"differs between the trip rows of {n_persons} persons; the decision must be "
                f"one value per chain")

    def _keeps_open_end(self) -> bool:
        """Whether the open-end exemption applies (it only matters with home closure)."""
        return self.keep_open_ends and self.require_home_closure

    def validate_trips(self, df_trips: pd.DataFrame) -> ValidationReport:
        if self.keep_open_ends:
            self._require_open_end_column(df_trips)
        persons = df_trips["person_id"].nunique()
        sorted_trips = df_trips.sort_values(["person_id", "departure_time"])
        if self.keep_open_ends:
            # Shared by both paths below, so they cannot disagree on a mixed chain.
            self._require_consistent_open_end(sorted_trips)
        if self.vectorized:
            issues = self._check_person_arrays(sorted_trips)
        else:
            issues = []
            for person_id, group in sorted_trips.groupby("person_id", sort=False):
                issues.extend(self._check_person(person_id, group))
        invalid = {i.person_id for i in issues}
        counts: dict = {}
        for i in issues:
            counts[i.code] = counts.get(i.code, 0) + 1
        report = ValidationReport(persons, len(invalid), issues, counts)
        log = logger.warning if issues else logger.info
        log("[popsim.plan_validation] %d/%d persons invalid; issues %s",
            len(invalid), persons, counts)
        return report

    def _issue(self, person_id, code: str) -> PlanIssue:
        """Create an issue from the single authoritative diagnostic message table."""
        messages = {
            "nan_times": "a trip has a NaN departure or arrival time (MiD coded time 99/701)",
            "time_exceeds_bound": (
                f"a trip time exceeds the {self.max_plan_time_seconds:.0f}s "
                f"(~{self.max_plan_time_seconds / 3600.0:.0f}h) plan bound"
            ),
            "departure_after_arrival": "a trip arrives before it departs",
            "not_time_sorted": "departure times are not non-decreasing",
            "negative_activity_duration": "a between-trip activity has negative duration",
            "trip_overlap": "a trip arrives after the next trip departs",
            "day_placement_inconsistent": (
                "the reported times, placed on their day by the MiD next-day flag, stay inconsistent"
            ),
            "no_home_start": "the day does not start at home",
            "no_home_end": "the day does not end at home",
        }
        return PlanIssue(person_id, code, messages[code])

    @staticmethod
    def _group_any(row_flags: np.ndarray, group_sizes: np.ndarray) -> np.ndarray:
        """Reduce row flags over contiguous, sorted person ranges."""
        result = np.zeros(len(group_sizes), dtype=bool)
        nonempty_groups = group_sizes > 0
        nonempty_sizes = group_sizes[nonempty_groups]
        if len(nonempty_sizes):
            starts = np.concatenate(([0], np.cumsum(nonempty_sizes)[:-1]))
            result[nonempty_groups] = np.logical_or.reduceat(row_flags, starts)
        return result

    def _check_person_arrays(self, sorted_trips: pd.DataFrame) -> list:
        """Calculate per-person diagnostics without constructing group DataFrames."""
        group_sizes_series = sorted_trips.groupby("person_id", sort=False).size()
        # Index iteration preserves the scalar types yielded by pandas GroupBy
        # (e.g. built-in int for an int64 index, np.int64 for nullable Int64).
        # ``to_numpy`` coerces those cases in opposite directions.
        person_ids = list(group_sizes_series.index)
        group_sizes = group_sizes_series.to_numpy(dtype=np.intp)
        if len(group_sizes) == 0:
            return []
        if not group_sizes.any():
            if self.require_home_closure:
                raise IndexError("single positional indexer is out-of-bounds")
            return []

        # Missing identifiers are excluded by groupby and nunique in the reference path.
        grouped_rows = sorted_trips["person_id"].notna().to_numpy()
        dep = sorted_trips["departure_time"].to_numpy()[grouped_rows]
        arr = sorted_trips["arrival_time"].to_numpy()[grouped_rows]
        if self.require_home_closure:
            preceding = sorted_trips["preceding_purpose"].to_numpy()[grouped_rows]
            following = sorted_trips["following_purpose"].to_numpy()[grouped_rows]
            if self._keeps_open_end():
                keeps_open_end = sorted_trips[KEEPS_OPEN_END_COLUMN].to_numpy(dtype=bool)[grouped_rows]

        nan_times = self._group_any(np.isnan(dep), group_sizes) | self._group_any(
            np.isnan(arr), group_sizes)
        time_exceeds_bound = self._group_any(
            dep > self.max_plan_time_seconds, group_sizes
        ) | self._group_any(arr > self.max_plan_time_seconds, group_sizes)
        departure_after_arrival = self._group_any(arr < dep, group_sizes)

        not_time_sorted_rows = np.zeros(len(dep), dtype=bool)
        negative_activity_rows = np.zeros(len(dep), dtype=bool)
        trip_overlap_rows = np.zeros(len(dep), dtype=bool)
        nonempty_sizes = group_sizes[group_sizes > 0]
        if len(dep) > 1 and len(nonempty_sizes):
            same_person_as_previous = np.ones(len(dep) - 1, dtype=bool)
            group_end_positions = np.cumsum(nonempty_sizes)[:-1] - 1
            same_person_as_previous[group_end_positions] = False
            not_time_sorted_rows[1:] = same_person_as_previous & (dep[1:] < dep[:-1])
            gaps = dep[1:] - arr[:-1]
            negative_activity_rows[1:] = same_person_as_previous & (gaps < 0)
            trip_overlap_rows[1:] = same_person_as_previous & (arr[:-1] > dep[1:])

        flags = {
            "nan_times": nan_times,
            "time_exceeds_bound": time_exceeds_bound,
            "departure_after_arrival": departure_after_arrival,
            "not_time_sorted": self._group_any(not_time_sorted_rows, group_sizes),
            "negative_activity_duration": self._group_any(
                negative_activity_rows, group_sizes),
            "trip_overlap": self._group_any(trip_overlap_rows, group_sizes),
        }
        if DAY_PLACEMENT_INCONSISTENT_COLUMN in sorted_trips.columns:
            # Only True counts: a row not built from reported MiD times (a synthetic return) may carry no value.
            inconsistent_rows = (sorted_trips[DAY_PLACEMENT_INCONSISTENT_COLUMN] == True).to_numpy()  # noqa: E712
            flags["day_placement_inconsistent"] = self._group_any(inconsistent_rows[grouped_rows], group_sizes)
        else:
            flags["day_placement_inconsistent"] = np.zeros(len(group_sizes), dtype=bool)

        nonempty_starts = np.concatenate(([0], np.cumsum(nonempty_sizes)[:-1])) \
            if len(nonempty_sizes) else np.array([], dtype=np.intp)
        nonempty_ends = np.cumsum(nonempty_sizes) - 1
        first_positions = np.zeros(len(group_sizes), dtype=np.intp)
        last_positions = np.zeros(len(group_sizes), dtype=np.intp)
        nonempty_groups = group_sizes > 0
        first_positions[nonempty_groups] = nonempty_starts
        last_positions[nonempty_groups] = nonempty_ends

        issues = []
        code_order = (
            "nan_times", "time_exceeds_bound", "departure_after_arrival",
            "not_time_sorted", "negative_activity_duration", "trip_overlap",
            "day_placement_inconsistent",
        )
        for group_index, person_id in enumerate(person_ids):
            for code in code_order:
                if flags[code][group_index]:
                    issues.append(self._issue(person_id, code))
            if self.require_home_closure:
                if group_sizes[group_index] == 0:
                    # pandas' reference groupby includes unobserved categorical
                    # levels, whose empty group fails on group.iloc[0].
                    raise IndexError("single positional indexer is out-of-bounds")
                if preceding[first_positions[group_index]] != "home":
                    issues.append(self._issue(person_id, "no_home_start"))
                last_position = last_positions[group_index]
                if following[last_position] != "home" and not (
                        self._keeps_open_end() and keeps_open_end[last_position]):
                    issues.append(self._issue(person_id, "no_home_end"))
        return issues

    def _check_person(self, person_id, group: pd.DataFrame) -> list:
        out: list = []
        dep = group["departure_time"].to_numpy()
        arr = group["arrival_time"].to_numpy()
        # NaN times (MiD coded times 99 "keine Angabe" / 701 rbW are NaN'd by
        # mid_time_seconds).  All NaN comparisons below are False, so without an
        # explicit check a NaN-time person would silently pass every time check.
        # ANY NaN time makes the whole person unfixable (a mixed-NaN chain has no
        # reconstructible timeline), so one issue per person is sufficient.
        if np.isnan(dep).any() or np.isnan(arr).any():
            out.append(self._issue(person_id, "nan_times"))
        # Times beyond the absolute plan bound: the +24h midnight shift in
        # hts.fix_trip_times is legitimate, but a chain past the simulated day
        # (30 h) cannot be lived in the simulation and must be resampled.  NaN compares False,
        # so NaN-time persons are flagged by "nan_times" above, not here.
        if (dep > self.max_plan_time_seconds).any() or (arr > self.max_plan_time_seconds).any():
            out.append(self._issue(person_id, "time_exceeds_bound"))
        if (arr < dep).any():
            out.append(self._issue(person_id, "departure_after_arrival"))
        if len(dep) > 1 and (dep[1:] < dep[:-1]).any():
            out.append(self._issue(person_id, "not_time_sorted"))
        # activity duration = next departure - this arrival (all but last trip).
        if len(dep) > 1:
            gap = dep[1:] - arr[:-1]
            if (gap < 0).any():
                out.append(self._issue(person_id, "negative_activity_duration"))
            if (arr[:-1] > dep[1:]).any():
                out.append(self._issue(person_id, "trip_overlap"))
        if DAY_PLACEMENT_INCONSISTENT_COLUMN in group.columns and (
                group[DAY_PLACEMENT_INCONSISTENT_COLUMN] == True).any():  # noqa: E712
            out.append(self._issue(person_id, "day_placement_inconsistent"))
        if self.require_home_closure:
            first_origin = group.iloc[0]["preceding_purpose"]
            last_dest = group.iloc[-1]["following_purpose"]
            if first_origin != "home":
                out.append(self._issue(person_id, "no_home_start"))
            keeps_open_end = self._keeps_open_end() and bool(group.iloc[-1][KEEPS_OPEN_END_COLUMN])
            if last_dest != "home" and not keeps_open_end:
                out.append(self._issue(person_id, "no_home_end"))
        return out

    def repair_trips(
        self, df_trips: pd.DataFrame, *, dwell_s: float = HOME_CLOSURE_DWELL_S,
        dwell_model=None,
    ) -> tuple[pd.DataFrame, RepairReport]:
        """Enforce home-END closure (when require_home_closure) and classify per person.

        Pipeline:
        1. Validate before repair to identify which persons have issues.
        2. Delegate time repair to ``hts.fix_trip_times`` (eqasim helper), or, with
           ``mid_day_placement='next_day_flag'``, repair without any 24 h shift and mark the persons
           whose flag-placed times stay inconsistent (:func:`_repair_flag_placed_trip_times`).
        3. If ``require_home_closure``, append a synthetic return-home trip for
           every person whose day does not end at home, except (with
           ``keep_open_ends``) a person whose last trip carries ``True`` in
           ``KEEPS_OPEN_END_COLUMN``; that person keeps the open day end on every
           pass, and the appended closure rows carry ``False`` in the column.
        4. Re-run ``hts.compute_activity_duration`` so the appended trip is
           consistent with the rest of the chain.
        5. Validate after repair.
        6. Classify: ``valid`` = clean before; ``repaired`` = bad before, clean
           after; ``unfixable`` = still bad after repair.
        7. Log rates explicitly (no silent fallback).

        Returns (fixed_df, RepairReport).  Never filters the donor pool (preserves
        H_GEW weighting).  The unfixable set is what ``trips.build_validated_trip_table`` replaces.
        The returned frame always carries an ``is_synthetic_closure`` column
        (``True`` on appended return-home rows, ``False`` everywhere else,
        including when no closure at all was appended or ``require_home_closure``
        is disabled).

        Args:
            df_trips: Trip table with at least ``person_id``, ``departure_time``,
                ``arrival_time``, ``preceding_purpose``, ``following_purpose``,
                ``is_first_trip``, ``is_last_trip``.
            dwell_s: Dwell time (seconds) added after the last arrival before the
                synthetic return-home trip departs (default ``HOME_CLOSURE_DWELL_S``).
                Ignored when ``dwell_model`` is given.
            dwell_model: Optional ``braunschweig.popsim.closure_dwell.ClosureDwellModel``
                that draws the dwell time from observed donor activity durations
                (per following purpose and arrival band) instead of using the
                constant ``dwell_s``.

        Returns:
            Tuple of (repaired DataFrame, RepairReport).
        """
        # --- Step 1: validate before repair -----------------------------------
        before = self.validate_trips(df_trips)
        persons_with_issues_before = {i.person_id for i in before.issues}

        # --- Step 2: time repair: eqasim's helper, or without a day shift when the MiD next-day flag placed the
        # days (ADR-0220; the inconsistent persons are marked and reported unfixable by the validation below).
        if self.mid_day_placement == MODE_NEXT_DAY_FLAG:
            fixed = _repair_flag_placed_trip_times(df_trips)
        else:
            fixed = _eqasim_fix_trip_times(df_trips)

        # --- Step 2b: identify NaN-time persons (MiD coded times 99/701) -------
        # ANY NaN departure/arrival time makes the person unfixable: an all-NaN
        # person has no last arrival to anchor a return-home trip on, and a
        # mixed-NaN person would get a bogus return-home trip anchored on a
        # partial timeline.  These persons are therefore excluded from the
        # home-closure repair entirely; the explicit "nan_times" validation issue
        # routes them to the unfixable set, which the caller handles through the
        # trips.build_validated_trip_table cascade (stage A time imputation, then
        # stage B attribute-matched chain replacement).
        nan_time_rows = fixed["departure_time"].isna() | fixed["arrival_time"].isna()
        nan_time_persons = set(fixed.loc[nan_time_rows, "person_id"].unique())

        # --- Step 2c: identify persons whose POST-repair times exceed the bound.
        # hts.fix_trip_times legitimately shifts midnight-crossing trips by +24h,
        # but very late / multi-shift chains can end beyond MAX_PLAN_TIME_SECONDS
        # (the simulated day, 30 h).  Such chains are pathological-but-real repaired
        # chains, not coded-time leaks (those are NaN'd upstream).  Like NaN-time
        # persons they are excluded from the home-closure append (a return-home trip
        # anchored on an arrival beyond the bound would only extend the broken
        # timeline) and
        # flow to the unfixable set via the "time_exceeds_bound" validation
        # issue, which the caller replaces by an attribute-matched donor chain
        # (trips.build_validated_trip_table stage B).
        bound_rows = (
            (fixed["departure_time"] > self.max_plan_time_seconds)
            | (fixed["arrival_time"] > self.max_plan_time_seconds)
        )
        bound_persons = set(fixed.loc[bound_rows, "person_id"].unique())
        closure_excluded_persons = nan_time_persons | bound_persons

        # --- Step 3: home-end closure (NaN-time / out-of-bound persons excluded)
        n_closure_appended = 0
        n_kept_open = 0
        if self.require_home_closure:
            excluded_rows = fixed["person_id"].isin(closure_excluded_persons)
            closable = fixed[~excluded_rows]
            excluded = fixed[excluded_rows].copy()
            # Every frame released below is a full copy of the trip table; kept alive
            # through the closure append they made it the trips_stage's memory peak
            # (ADR-0135). The time-repaired frame is rebuilt by the concat below.
            del fixed
            # Count persons that need closure before appending.
            df_sorted = closable.sort_values(["person_id", "departure_time"])
            last_rows = df_sorted.groupby("person_id", sort=False).last()
            open_end = (last_rows["following_purpose"] != "home").to_numpy()
            if self._keeps_open_end():
                # Kept-open persons (issue #694) are exempt; validate_trips above has
                # already rejected a missing or null decision column.
                kept_open = open_end & last_rows[KEEPS_OPEN_END_COLUMN].to_numpy(dtype=bool)
            else:
                kept_open = np.zeros(len(open_end), dtype=bool)
            n_closure_appended = int((open_end & ~kept_open).sum())
            n_kept_open = int(kept_open.sum())
            del df_sorted, last_rows, open_end, kept_open
            closable = _append_return_home(
                closable, dwell_s, dwell_model=dwell_model,
                max_plan_time_seconds=self.max_plan_time_seconds,
                keep_open_end_column=KEEPS_OPEN_END_COLUMN if self._keeps_open_end() else None,
            )
            # The excluded (NaN-time / out-of-bound) rows never go through
            # _append_return_home this round, so the column may be absent (a
            # first pass) or already carry True flags from an EARLIER pass (a
            # second repair_trips call, e.g. the stage-A re-repair) — additive
            # only, never overwrite an existing True back to False.
            if "is_synthetic_closure" not in excluded.columns:
                excluded["is_synthetic_closure"] = False
            else:
                excluded["is_synthetic_closure"] = excluded["is_synthetic_closure"].fillna(False).astype(bool)
            fixed = pd.concat([closable, excluded], ignore_index=True)
            del closable, excluded
        else:
            # No closure repair at all (require_home_closure=False): the
            # column must still exist on every returned frame, so callers can
            # rely on it unconditionally — but additive only (see above).
            fixed = fixed.copy()
            if "is_synthetic_closure" not in fixed.columns:
                fixed["is_synthetic_closure"] = False
            else:
                fixed["is_synthetic_closure"] = fixed["is_synthetic_closure"].fillna(False).astype(bool)

        # --- Step 4: recompute trip_id / trip_index / trip_duration / activity_duration ----
        # After _append_return_home the appended row has NaN trip_index and trip_duration,
        # and the per-person max+1 trip_id can collide across persons (ENTD's trip_id is
        # globally unique via arange(len)).  Re-derive everything on the final sorted frame.
        # ignore_index: the fresh RangeIndex of .reset_index(drop=True) without a
        # further full copy of the table (ADR-0135).
        fixed = fixed.sort_values(["person_id", "departure_time"], ignore_index=True)
        # Global trip_id: 0..n-1 (mirrors entd/cleaned.py and build_trip_table).
        fixed["trip_id"] = range(len(fixed))
        # compute_first_last re-derives is_first/last_trip from the integer trip_id.
        fixed = hts.compute_first_last(fixed)
        # trip_duration: re-derived so the appended row gets a finite value.
        fixed["trip_duration"] = fixed["arrival_time"] - fixed["departure_time"]
        # activity_duration: NaN on the last trip of each person (correct and expected).
        # The helper shifts the whole frame it is given, so it gets only the columns it
        # reads (_ACTIVITY_DURATION_COLUMNS) and its result is written back.
        durations = fixed[list(_ACTIVITY_DURATION_COLUMNS)].copy()
        hts.compute_activity_duration(durations)  # modifies in-place, no return
        fixed["activity_duration"] = durations["activity_duration"]
        del durations
        # trip_index: per-person 0-based cumcount consumed by activities.py.
        # cumcount() yields int64, so no NaN and no float promotion.
        fixed["trip_index"] = fixed.groupby("person_id").cumcount()

        # --- Step 5: validate after repair ------------------------------------
        after = self.validate_trips(fixed)
        persons_with_issues_after = {i.person_id for i in after.issues}

        # --- Step 6: classify per person --------------------------------------
        # valid subtracts issues_after as well: a person can be clean BEFORE
        # repair yet pushed over the plan-time bound BY the +24h midnight shifts
        # in fix_trip_times; such a person is unfixable, not valid.
        all_persons = set(df_trips["person_id"].unique())
        valid_persons = all_persons - persons_with_issues_before - persons_with_issues_after
        repaired_persons = persons_with_issues_before - persons_with_issues_after
        unfixable_persons = persons_with_issues_after

        n_persons = len(all_persons)
        n_valid = len(valid_persons)
        n_repaired = len(repaired_persons)
        n_unfixable = len(unfixable_persons)

        # --- Step 7: log rates explicitly (no silent fallback) ----------------
        logger.info(
            "[popsim.plan_validation] repair: %d valid, %d repaired, %d unfixable "
            "(of %d total); home-end closure appended to %d persons "
            "(%.1f%% of pool); %d persons (%.1f%%) keep their open day end "
            "(overnight trip, keep_open_ends=%s); %d persons (%.1f%%) have NaN trip times "
            "(MiD coded times 99/701) and %d persons (%.1f%%) exceed the "
            "%.0fh plan-time bound after the midnight-shift repair; both groups "
            "were excluded from closure repair and routed to the resample",
            n_valid, n_repaired, n_unfixable, n_persons,
            n_closure_appended,
            100.0 * n_closure_appended / n_persons if n_persons > 0 else 0.0,
            n_kept_open,
            100.0 * n_kept_open / n_persons if n_persons > 0 else 0.0,
            self.keep_open_ends,
            len(nan_time_persons),
            100.0 * len(nan_time_persons) / n_persons if n_persons > 0 else 0.0,
            len(bound_persons),
            100.0 * len(bound_persons) / n_persons if n_persons > 0 else 0.0,
            self.max_plan_time_seconds / 3600.0,
        )
        bound_share = len(bound_persons) / n_persons if n_persons > 0 else 0.0
        if bound_share > BOUND_RESAMPLE_WARN_RATE:
            logger.warning(
                "[popsim.plan_validation] %d/%d persons (%.2f%%) exceed the %.0fh plan-time bound after the "
                "midnight-shift repair and are resampled; above the %.0f%% rate the bound and the donor pool "
                "disagree structurally", len(bound_persons), n_persons, 100.0 * bound_share,
                self.max_plan_time_seconds / 3600.0, 100.0 * BOUND_RESAMPLE_WARN_RATE)

        if dwell_model is not None:
            _log_closure_dwell_rates(dwell_model.report)

        report = RepairReport(
            n_persons=n_persons,
            n_valid=n_valid,
            n_repaired=n_repaired,
            n_unfixable=n_unfixable,
            repaired_persons=repaired_persons,
            unfixable_persons=unfixable_persons,
        )
        return fixed, report


def resample_chains(
    df_trips: pd.DataFrame,
    unfixable_persons,
    person_cells: dict,
    donor_chains: dict,
    *,
    rng,
    donor_weights: dict | None = None,
) -> pd.DataFrame:
    """Replace each unfixable person's chain with a same-cell donor's valid chain.

    Every unfixable person is guaranteed to survive: either their trips are
    replaced by a donor chain drawn from the same matching cell, or — as a
    last-resort fallback when no same-cell donor exists — they receive a
    minimal home-only plan (one row, preceding_purpose="home",
    following_purpose="home").  The fallback rate is counted and logged; a
    high rate signals cells without any valid donor chain and should be
    treated as a bug signal (not silently accepted).

    Args:
        df_trips: Full trip table.  Rows whose ``person_id`` is in
            ``unfixable_persons`` are removed and replaced.
        unfixable_persons: Iterable of person_ids whose chains must be
            resampled (typically ``RepairReport.unfixable_persons``).
        person_cells: Mapping ``person_id -> matching-cell key`` (same cell
            vocabulary as ``donor_chains``).
        donor_chains: Mapping ``cell key -> list[pd.DataFrame]``, each
            DataFrame being one donor's valid trip chain (without
            ``person_id``).
        rng: ``numpy.random.RandomState`` instance used for all draws.
            Must be seeded by the caller for determinism.
        donor_weights: Optional mapping ``cell key -> list[float]`` aligned
            with ``donor_chains[cell]``.  When provided, donors are drawn
            proportional to the given weights (e.g. MiD H_GEW donor weight)
            so the resample preserves the weighted activity-pattern
            distribution.  When ``None``, donors are drawn uniformly.

    Returns:
        A new DataFrame with the unfixable persons' rows replaced.  Row
        order is not guaranteed; callers should sort by
        ``(person_id, departure_time)`` if needed.
    """
    # Keep all trips that belong to NON-unfixable persons.
    kept = df_trips[~df_trips["person_id"].isin(unfixable_persons)].copy()

    new_rows: list[pd.DataFrame] = []
    n_resampled = 0
    n_home_only = 0

    # Sort the unfixable person IDs so the RNG draw order is deterministic
    # regardless of whether the caller passes a set (whose iteration order
    # varies with Python's hash randomisation) or a list.
    for person_id in sorted(unfixable_persons):
        cell = person_cells.get(person_id)
        pool = donor_chains.get(cell) if cell is not None else None

        if not pool:
            # No same-cell donor available.  Last-resort fallback: a single
            # home-only "stay" row (no outgoing trip).  This is observable
            # and counted below; a high rate signals a cell-coverage gap.
            n_home_only += 1
            new_rows.append(pd.DataFrame([{
                "person_id": person_id,
                "departure_time": float("nan"),
                "arrival_time": float("nan"),
                "preceding_purpose": "home",
                "following_purpose": "home",
                "is_first_trip": True,
                "is_last_trip": True,
                "mode": None,
            }]))
            continue

        # Weighted (or uniform) draw of a donor chain index.
        weights = None if donor_weights is None else donor_weights.get(cell)
        if weights is not None:
            probs = np.asarray(weights, dtype=float)
            if len(weights) != len(pool):
                raise ValueError(
                    f"[popsim.plan_validation] resample_chains: donor_weights for cell "
                    f"'{cell}' has {len(weights)} entries but donor_chains has {len(pool)} "
                    f"chains — lengths must match."
                )
            if probs.sum() <= 0.0:
                raise ValueError(
                    f"[popsim.plan_validation] resample_chains: donor_weights for cell "
                    f"'{cell}' sum to {probs.sum()} (must be > 0); cannot normalise."
                )
            probs = probs / probs.sum()
            choice = int(rng.choice(len(pool), p=probs))
        else:
            choice = int(rng.randint(len(pool)))

        chain = pool[choice].copy()
        chain["person_id"] = person_id
        new_rows.append(chain)
        n_resampled += 1

    # Observable fallback rate — no silent fallback.
    n_total = n_resampled + n_home_only
    logger.info(
        "[popsim.plan_validation] resample: %d/%d unfixable persons replaced from a "
        "same-cell donor; %d (%.1f%%) had NO same-cell donor and fell back to a "
        "home-only plan (a high rate signals cells without a valid donor chain).",
        n_resampled, n_total, n_home_only,
        100.0 * n_home_only / n_total if n_total > 0 else 0.0,
    )

    if new_rows:
        return pd.concat([kept, *new_rows], ignore_index=True)
    return kept


def _person_boundaries(df_trips: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """First/last-trip flags derived from ``person_id`` alone (the frame must be chain-sorted)."""
    person = df_trips["person_id"]
    is_first = person.ne(person.shift(1)).to_numpy()
    is_last = person.ne(person.shift(-1)).to_numpy()
    return is_first, is_last


def count_inconsistent_purpose_links(df_trips: pd.DataFrame) -> int:
    """Number of within-person links with ``following_purpose[i] != preceding_purpose[i+1]``.

    The frame must already be sorted in chain order (``person_id`` then the trip order);
    person boundaries are derived from ``person_id``, so a link never spans two persons.
    Same rule as eqasim's ``hts.check_activity_types``.
    """
    _, is_last = _person_boundaries(df_trips)
    following = df_trips["following_purpose"].to_numpy()
    preceding_next = df_trips["preceding_purpose"].shift(-1).to_numpy()
    return int(((following != preceding_next) & ~is_last).sum())


def enforce_purpose_chain_consistency(
    df_trips: pd.DataFrame,
    *,
    order_col: str = "trip_index",
    log_tag: str = "[popsim.plan_validation]",
    warn_rate: float = PURPOSE_CHAIN_REPAIR_WARN_RATE,
) -> pd.DataFrame:
    """Re-establish ``following_purpose[i] == preceding_purpose[i+1]`` the way eqasim does.

    The diary build enforces the chain once (``hts.fix_activity_types``, step 8 of
    ``trips.build_trip_table``), as every eqasim-france HTS cleaning stage does. Every step
    that runs AFTER it and reorders, inserts or replaces trips can break it again: the
    repair re-sorts by ``departure_time`` (MiD diaries whose ``W_ID`` order is not their
    time order) and appends home closures. This runs the same eqasim repair once more on
    the final chain order and then asserts the result like eqasim's ``hts.check``
    (issue #258, ADR-0174).

    Rule (eqasim): the LATER trip's origin is rewritten to the EARLIER trip's destination;
    each person's first trip keeps its ``preceding_purpose`` (home-start convention).
    The number of rewritten links is logged as a rate of all within-person links, and
    WARNs above ``warn_rate`` (fallback-transparency rule).

    Args:
        df_trips: Trip table with ``person_id``, ``order_col``, ``preceding_purpose``,
            ``following_purpose``, ``is_first_trip``, ``is_last_trip``.
        order_col: Column giving each person's trip order (default ``trip_index``,
            the order every downstream stage reads).
        log_tag: Prefix of the log lines (the calling stage).
        warn_rate: Share of rewritten links above which a WARNING is logged.

    Returns:
        A new frame sorted by ``(person_id, order_col)`` with a fresh RangeIndex.

    Raises:
        ValueError: if ``is_first_trip`` / ``is_last_trip`` disagree with the person
            boundaries (the eqasim rewrite would then copy a purpose ACROSS persons), or
            if any inconsistent link is left after the rewrite.
    """
    df = df_trips.sort_values(["person_id", order_col], kind="stable", ignore_index=True)

    is_first, is_last = _person_boundaries(df)
    n_stale = int((df["is_first_trip"].to_numpy(dtype=bool) != is_first).sum()
                  + (df["is_last_trip"].to_numpy(dtype=bool) != is_last).sum())
    if n_stale:
        raise ValueError(
            f"{log_tag} purpose chain: {n_stale} is_first_trip/is_last_trip flags disagree "
            f"with the person boundaries of the ({order_col}-sorted) trip table; refusing "
            f"to rewrite purposes, which would copy them across persons.")

    n_links = int((~is_last).sum())
    n_inconsistent = count_inconsistent_purpose_links(df)
    if n_inconsistent:
        # eqasim's own repair (data/hts/hts.py); it rewrites preceding_purpose in place.
        hts.fix_activity_types(df)
    rate = n_inconsistent / n_links if n_links else 0.0
    log = logger.warning if rate > warn_rate else logger.info
    log("%s purpose chain: rewrote the origin purpose of %d/%d within-person links "
        "(%.3f%%) to the previous trip's destination (eqasim fix_activity_types after the "
        "last reordering step; warn above %.1f%%)",
        log_tag, n_inconsistent, n_links, 100.0 * rate, 100.0 * warn_rate)

    n_remaining = count_inconsistent_purpose_links(df)
    if n_remaining:
        raise ValueError(
            f"{log_tag} purpose chain: {n_remaining} inconsistent links remain after "
            f"fix_activity_types; the chain cannot be lived as a sequence of activities.")
    return df
