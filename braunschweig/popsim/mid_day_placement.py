"""Day placement of the reported MiD trip times by MiD's next-day flag (issue #709 cleanup, ADR-0220).

The MiD Wege file reports every trip's departure and arrival as a clock time (``W_SZS/W_SZM``, ``W_AZS/W_AZM``;
``braunschweig.popsim.trips.mid_time_seconds``) and, per trip, whether the ARRIVAL is on the following day
(``W_FOLGETAG``, MiD 2023 B1 codeplan, sheet ``Wege``: "Ankunftszeit am Folgetag", 0 no, 1 yes, 701 not collected
for the summaries of regular occupational trips). The trip build places every readable clock on its day from that
flag alone, by the ONE rule the PopulationSim seed's stays and stage A also use
(``braunschweig.calibration.work_time_classes.mid_next_day_offsets``; the rule is written out in that module's
docstring): absolute time = clock + 24 h x the clock's day offset (applied by ``trips._place_trip_days_by_next_day_flag``,
which keeps this module free of the trip build's imports). No time is moved to another day without the flag.

:func:`repair_placed_trip_times` then repairs, per person in diary order, only what the flag cannot explain:

1. **Clear swap.** A trip whose departure is after its arrival on their placed days, and whose swapped times fit
   between the previous trip's arrival and the next trip's departure (the condition of step 1.1 of
   ``data.hts.hts.fix_trip_times``), has its two times swapped with that function's helper
   ``swap_departure_arrival_times`` only when the swapped reading's duration agrees with the trip's own duration
   ``wegmin_imp1`` within :data:`SWAP_DURATION_TOLERANCE_SECONDS`, or when no usable own duration is given (then the
   swap is the only reading consistent with the flag). An own duration that contradicts the swap (it fits a
   midnight crossing the flag does not report) leaves the trip as it is, and step 2 calls the chain inconsistent.
2. **No day guess.** A trip still ending before it starts, or ending before the previous trip starts (the two
   conditions under which ``fix_trip_times`` swaps despite conflicts or adds 24 h: its steps 1.2, 1.3 and 2), is not
   moved. The person's chain is ``inconsistent``.
3. **Sub-day overlaps.** For every other person ``fix_trip_times`` runs unchanged: on these chains its swap and
   midnight steps find nothing by the selection above, so only its overlap repairs act (an arrival after the next
   departure is cut to that departure; a trip inside the next one is moved to its start).
4. **Classification.** A chain that still has a trip ending before it starts or starting before the previous
   arrival is ``inconsistent`` as well.

An ``inconsistent`` person keeps its placed times and is marked in :data:`DAY_PLACEMENT_INCONSISTENT_COLUMN`; the
``PlanValidator`` reports the marker as the issue ``day_placement_inconsistent``, so the person is unfixable and goes
the existing route (``trips.build_validated_trip_table``: the attribute-matched replacement of stage B). A person with
an unreadable time is placed but not repaired here: stage A owns that chain (it reads the same clocks and flags,
``time_imputation.chain_evidence``). A missing ``W_FOLGETAG`` column or a missing value raises
(:func:`require_next_day_flags`), like the seed's stays and stage A; a value outside the codebook raises
(``work_time_classes.mid_next_day_flags``). The next day is never guessed.

Every person is counted by one outcome (:data:`OUTCOMES`); the counts and rates are logged by
:func:`log_placement_report`, which warns when the inconsistent persons exceed the configured share of the persons
with every time readable (config key ``braunschweig.population.popsim.mid_day_placement_inconsistent_warn_share``).

Modes (config key ``braunschweig.population.popsim.mid_day_placement``; meaning and the combination with
``braunschweig.population.popsim.time_imputation_mode``: ``braunschweig.popsim.stage.config_keys``):
``next_day_flag`` (default) is the rule above; ``clock_order`` is the OFF path, the clock-order midnight repair of
``fix_trip_times`` for every diary, byte-identical to the trip build of commit d5a71328
(``tests/fixtures/mid_day_placement_clock_order_base_d5a71328.csv``). Sources without the flag (ENTD) never reach
the MiD trip build; their days come from their own clock-order repair.

Pure pandas; no synpp.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

# The eqasim trip-time helpers (step 1.1 swap, the overlap repairs) are reused, never re-implemented.
from data.hts import hts

logger = logging.getLogger(__name__)

#: Modes (config key ``braunschweig.population.popsim.mid_day_placement``).
MODE_NEXT_DAY_FLAG = "next_day_flag"
MODE_CLOCK_ORDER = "clock_order"
MID_DAY_PLACEMENTS = (MODE_NEXT_DAY_FLAG, MODE_CLOCK_ORDER)
DEFAULT_MID_DAY_PLACEMENT = MODE_NEXT_DAY_FLAG

#: Warn bound in [0, 1] on the share of the persons with every time readable that are inconsistent. ASSUMPTION:
#: 1 %; it only sets a log level (config key ``braunschweig.population.popsim.mid_day_placement_inconsistent_warn_share``).
DEFAULT_INCONSISTENT_WARN_SHARE = 0.01

#: Largest difference in seconds between a swapped trip's duration and its own duration ``wegmin_imp1`` at which the
#: own duration corroborates the swap (step 1 of the module docstring). ASSUMPTION: 15 minutes, a parameter set here,
#: not a measured value: reported clock times are often rounded to 5 or 15 minutes.
SWAP_DURATION_TOLERANCE_SECONDS = 900.0

#: Column of MiD legs read by the seed's stays (``work_time_classes.stays_from_mid_legs``): the leg's own duration in
#: seconds, ``wegmin_imp1`` x 60 where usable, NaN where not (written by ``mid.participation``), so the seed corroborates
#: a swap with the same own duration as the trip build (step 1 of the module docstring).
OWN_DURATION_SECONDS_COLUMN = "own_duration_seconds"

#: The MiD Wege column holding the next-day flag.
NEXT_DAY_FLAG_COLUMN = "W_FOLGETAG"

#: Bool column of the trip table in the ``next_day_flag`` mode: True on every trip of a person whose reported times,
#: placed by the flag, stay inconsistent (step 2 or 4 of the module docstring). Read by
#: ``braunschweig.popsim.plan_validation.PlanValidator`` (issue ``day_placement_inconsistent``); only True counts
#: (a row the trip build did not build from reported MiD times, e.g. a synthetic return, may carry no value).
DAY_PLACEMENT_INCONSISTENT_COLUMN = "day_placement_inconsistent"

#: Per-person outcomes of the placement.
OUTCOME_PLACED = "placed_by_flag"
OUTCOME_SWAP_REPAIRED = "swap_repaired"
OUTCOME_OVERLAP_REPAIRED = "overlap_repaired"
OUTCOME_INCONSISTENT = "inconsistent"
OUTCOME_UNREADABLE = "unreadable_left_to_stage_a"
OUTCOMES = (OUTCOME_PLACED, OUTCOME_SWAP_REPAIRED, OUTCOME_OVERLAP_REPAIRED, OUTCOME_INCONSISTENT,
            OUTCOME_UNREADABLE)

_SECONDS_PER_DAY = 86400.0


def resolve_mid_day_placement(value: str | None) -> str:
    """The mode, ``None`` = :data:`DEFAULT_MID_DAY_PLACEMENT`; an unknown value raises."""
    mode = DEFAULT_MID_DAY_PLACEMENT if value is None else str(value)
    if mode not in MID_DAY_PLACEMENTS:
        raise ValueError(f"[popsim.mid_day_placement] mid_day_placement={mode!r} (config key "
                         f"braunschweig.population.popsim.mid_day_placement); expected one of {MID_DAY_PLACEMENTS}")
    return mode


def require_next_day_flags(frame: pd.DataFrame, *, where: str, id_columns: tuple = ("person_id",)) -> None:
    """Raise when ``frame`` has no :data:`NEXT_DAY_FLAG_COLUMN` or a row without a value (the next day is never
    guessed, the policy of the seed's stays and of stage A). The message names the column, the number of rows and up
    to five of them by ``id_columns`` (those present)."""
    if NEXT_DAY_FLAG_COLUMN not in frame.columns:
        raise KeyError(f"{where}: mid_day_placement=next_day_flag needs the MiD Wege column {NEXT_DAY_FLAG_COLUMN!r} "
                       f"(the next-day flag); the table has none ({len(frame)} rows). Load it with the MiD delivery "
                       "(mid.MID_WEGE_REQUIRED_COLS), or set braunschweig.population.popsim.mid_day_placement to "
                       "clock_order for the legacy rule.")
    missing = frame[NEXT_DAY_FLAG_COLUMN].isna().to_numpy()
    if missing.any():
        columns = [c for c in id_columns if c in frame.columns]
        examples = frame.loc[missing, columns].head(5).to_dict("records") if columns else []
        raise ValueError(f"{where}: {int(missing.sum())} of {len(frame)} rows have no {NEXT_DAY_FLAG_COLUMN!r} value, "
                         f"e.g. {examples}; the next day is never guessed from the clock times.")


def resolve_inconsistent_warn_share(value: float | None) -> float:
    """The warn bound, ``None`` = :data:`DEFAULT_INCONSISTENT_WARN_SHARE`; outside [0, 1] raises."""
    share = DEFAULT_INCONSISTENT_WARN_SHARE if value is None else float(value)
    if not 0.0 <= share <= 1.0:
        raise ValueError(f"[popsim.mid_day_placement] mid_day_placement_inconsistent_warn_share={share!r} must lie in "
                         "[0, 1] (a share of the placed persons)")
    return share


@dataclass(frozen=True)
class PlacementRepair:
    """Result of :func:`repair_placed_trip_times`, aligned with its input rows."""

    times: pd.DataFrame
    inconsistent: np.ndarray        # bool per row: the person's chain stays inconsistent
    swapped: np.ndarray             # bool per row: step 1 swapped this trip's times
    overlap_repaired: np.ndarray    # bool per row: an overlap repair of fix_trip_times changed this trip
    unreadable_person: np.ndarray   # bool per row: the person has a trip without both times (left to stage A)


def _person_any(flags: np.ndarray, block: np.ndarray) -> np.ndarray:
    """Spread a per-row flag over the rows of its person (``block`` = person number per row)."""
    if len(flags) == 0:
        return flags.astype(bool)
    per_person = np.zeros(block.max() + 1, dtype=bool)
    np.logical_or.at(per_person, block, flags)
    return per_person[block]


def _shift(values: np.ndarray, periods: int) -> np.ndarray:
    out = np.full(len(values), np.nan)
    if periods > 0:
        out[periods:] = values[:-periods]
    else:
        out[:periods] = values[-periods:]
    return out


def _diary_order_violations(dep: np.ndarray, arr: np.ndarray, first: np.ndarray) -> np.ndarray:
    """Bool per row: the trip ends before it starts, or starts before the previous trip of the person arrives."""
    with np.errstate(invalid="ignore"):
        return (arr < dep) | (~first & (dep < _shift(arr, 1)))


def repair_placed_trip_times(times: pd.DataFrame, own_duration_s=None) -> PlacementRepair:
    """Repair placed times without any day shift (steps 1-4 of the module docstring).

    ``times`` holds ``departure_time``, ``arrival_time`` (seconds, already placed on their day), ``is_first_trip``
    and ``is_last_trip`` in person and diary order (each person's rows contiguous). ``own_duration_s`` is each trip's
    own duration in seconds (``wegmin_imp1`` x 60 where usable, NaN where not; ``None`` = none usable), aligned with
    the rows; it decides whether a swap is corroborated (step 1). Returns a copy with the repaired times and the
    per-row flags; ``times`` is not modified.
    """
    # A positional index: the eqasim helpers align their masks and shifts on it.
    df = times[["departure_time", "arrival_time", "is_first_trip", "is_last_trip"]].reset_index(drop=True)
    first = df["is_first_trip"].to_numpy(dtype=bool)
    last = df["is_last_trip"].to_numpy(dtype=bool)
    block = np.cumsum(first) - 1
    dep = df["departure_time"].to_numpy(dtype=float)
    arr = df["arrival_time"].to_numpy(dtype=float)
    unreadable_person = _person_any(np.isnan(dep) | np.isnan(arr), block)
    readable = ~unreadable_person

    # Step 1: the clear swap of fix_trip_times step 1.1, on the persons with every time readable, when the own
    # duration corroborates the swapped reading or no own duration is usable.
    own = (np.full(len(df), np.nan) if own_duration_s is None else np.asarray(own_duration_s, dtype=float))
    with np.errstate(invalid="ignore"):
        swap = readable & (dep > arr)
        swap &= (arr > _shift(arr, 1)) | first
        swap &= (dep < _shift(dep, -1)) | last
        own_usable = np.isfinite(own) & (own > 0)
        swap &= ~own_usable | (np.abs((dep - arr) - own) <= SWAP_DURATION_TOLERANCE_SECONDS)
    hts.swap_departure_arrival_times(df, pd.Series(swap, index=df.index))
    dep = df["departure_time"].to_numpy(dtype=float)
    arr = df["arrival_time"].to_numpy(dtype=float)

    # Step 2: the conditions under which fix_trip_times would swap despite conflicts or add 24 h (its steps 1.2,
    # 1.3 and 2). The flag has placed the day, so such a chain is not moved: it is inconsistent.
    with np.errstate(invalid="ignore"):
        day_guess = (dep > arr) | (~first & (_shift(dep, 1) > arr) & (_shift(arr, 1) > arr))
    inconsistent = readable & _person_any(day_guess, block)

    # Step 3: fix_trip_times unchanged on the remaining readable persons; its swap and midnight steps find nothing
    # there by the selection above, so only its overlap repairs act.
    eligible = readable & ~inconsistent
    overlap_repaired = np.zeros(len(df), dtype=bool)
    if eligible.any():
        subset = df.loc[eligible].copy()
        # Copies: fix_trip_times writes into the frame it is given, which a plain to_numpy() would only view.
        before_dep = subset["departure_time"].to_numpy(dtype=float, copy=True)
        before_arr = subset["arrival_time"].to_numpy(dtype=float, copy=True)
        fixed = hts.fix_trip_times(subset)
        after_dep = fixed["departure_time"].to_numpy(dtype=float)
        after_arr = fixed["arrival_time"].to_numpy(dtype=float)
        if (np.abs(after_dep - before_dep) >= _SECONDS_PER_DAY).any() or (after_arr - before_arr >= _SECONDS_PER_DAY).any():
            raise RuntimeError("[popsim.mid_day_placement] fix_trip_times moved a flag-placed trip by a day although "
                               "its day-guess steps were excluded; the selection and fix_trip_times disagree")
        overlap_repaired[eligible] = (after_dep != before_dep) | (after_arr != before_arr)
        df.loc[eligible, "departure_time"] = after_dep
        df.loc[eligible, "arrival_time"] = after_arr
        dep = df["departure_time"].to_numpy(dtype=float)
        arr = df["arrival_time"].to_numpy(dtype=float)

    # Step 4: whatever the overlap repairs left inconsistent.
    inconsistent |= readable & _person_any(_diary_order_violations(dep, arr, first), block)
    repaired = df[["departure_time", "arrival_time"]].set_axis(times.index)
    return PlacementRepair(times=repaired, inconsistent=inconsistent,
                           swapped=swap, overlap_repaired=overlap_repaired & ~inconsistent,
                           unreadable_person=unreadable_person)


def placement_report(person_ids: pd.Series, repair: PlacementRepair, arrival_day_offset_positive: np.ndarray) -> dict:
    """Counts per outcome (one per person) and the persons placed across midnight by the flag."""
    frame = pd.DataFrame({
        "person": person_ids.to_numpy(), "inconsistent": repair.inconsistent, "swapped": repair.swapped,
        "overlap": repair.overlap_repaired, "unreadable": repair.unreadable_person,
        "next_day": arrival_day_offset_positive})
    per_person = frame.groupby("person", sort=False).any()
    outcome = np.select(
        [per_person["unreadable"], per_person["inconsistent"], per_person["swapped"], per_person["overlap"]],
        [OUTCOME_UNREADABLE, OUTCOME_INCONSISTENT, OUTCOME_SWAP_REPAIRED, OUTCOME_OVERLAP_REPAIRED],
        default=OUTCOME_PLACED)
    counts = {name: int((outcome == name).sum()) for name in OUTCOMES}
    readable = ~per_person["unreadable"]
    return {"n_persons": int(len(per_person)), "outcomes": counts,
            "n_placed_on_next_day": int((per_person["next_day"] & readable).sum())}


def log_placement_report(report: dict, *, warn_share: float, log_tag: str) -> None:
    """Log the outcome rates; WARNING when the inconsistent persons exceed ``warn_share`` of the persons with every
    time readable (the persons this step places and repairs)."""
    n_readable = report["n_persons"] - report["outcomes"][OUTCOME_UNREADABLE]
    n_inconsistent = report["outcomes"][OUTCOME_INCONSISTENT]
    share = n_inconsistent / n_readable if n_readable else 0.0

    def rate(n: int, total: int) -> str:
        return f"{n}/{total} ({100.0 * n / total if total else 0.0:.2f}%)"

    log = logger.warning if share > warn_share else logger.info
    log("%s MiD day placement by the next-day flag W_FOLGETAG: of %d persons with every time readable, placed as "
        "reported %s, clear swap repaired %s, overlap repaired %s, inconsistent (not moved; unfixable, stage B) %s "
        "(warn above %.1f%%), placed across midnight by the flag %s; %d persons with an unreadable time left to "
        "stage A",
        log_tag, n_readable, rate(report["outcomes"][OUTCOME_PLACED], n_readable),
        rate(report["outcomes"][OUTCOME_SWAP_REPAIRED], n_readable),
        rate(report["outcomes"][OUTCOME_OVERLAP_REPAIRED], n_readable), rate(n_inconsistent, n_readable),
        100.0 * warn_share, rate(report["n_placed_on_next_day"], n_readable), report["outcomes"][OUTCOME_UNREADABLE])


def drop_inconsistent_persons(trips: pd.DataFrame, *, warn_share: float, log_tag: str, pool: str,
                              person_col: str = "person_id") -> tuple[pd.DataFrame, np.ndarray]:
    """``trips`` without the persons marked in :data:`DAY_PLACEMENT_INCONSISTENT_COLUMN`, and their ids.

    For a donor or dwell pool built straight from ``trips.build_trip_table`` (no stage-B replacement follows): a
    marked person's placed times stay inconsistent, so none of them may seed a pool. The dropped persons are
    counted against all persons of ``trips`` and logged as a rate, WARNING above ``warn_share`` (the placement's
    bound). A table without the column (``clock_order``) is returned unchanged.
    """
    if DAY_PLACEMENT_INCONSISTENT_COLUMN not in trips.columns:
        return trips, np.array([], dtype=object)
    marked = (trips[DAY_PLACEMENT_INCONSISTENT_COLUMN] == True).to_numpy()  # noqa: E712
    dropped = pd.unique(trips.loc[marked, person_col])
    n_persons = int(trips[person_col].nunique())
    share = len(dropped) / n_persons if n_persons else 0.0
    log = logger.warning if share > warn_share else logger.info
    log("%s %s: dropped %d/%d persons (%.2f%%) whose times, placed by the next-day flag, stay inconsistent "
        "(ADR-0220; warn above %.1f%%)", log_tag, pool, len(dropped), n_persons, 100.0 * share, 100.0 * warn_share)
    return trips.loc[~trips[person_col].isin(dropped)], dropped


def log_clock_order_rule(n_persons: int, *, log_tag: str) -> None:
    """Log the configured OFF path with its rate: the clock-order repair of ``fix_trip_times`` places every person of
    the table, no next-day flag is read."""
    logger.info("%s MiD day placement: mid_day_placement=clock_order, the clock-order midnight repair of "
                "fix_trip_times places %d/%d persons (100.00%%); no next-day flag is read", log_tag, n_persons, n_persons)
