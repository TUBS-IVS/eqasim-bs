"""The night shift day: the synthetic return home moves to the morning (issue #709, ADR-0219 decision 13).

A diary that ends at the own workplace in the evening is closed by a synthetic return home after a drawn dwell
(ADR-0108). For a night shift that return never happened that way: the worker comes home the next morning. This
module takes the synthetic return of such a day from the end of the day and puts it at its start, so the simulated
day starts at the own workplace, brings the worker home in the morning and ends at the workplace again. It runs in
the reporting-day view only (``braunschweig.synthesis.commute_day.trips_day_stage``), so the trip build, the
commute distances, the work assignment and the exchange never see a day that starts at work.

Who (:func:`night_day_persons`): the persons whose class on the trip table is ``evening``
(``braunschweig.calibration.work_time_classes``, whose module docstring owns the rule) with an OPEN evening stay
(the last stay at the own workplace is followed only by the synthetic return, no readable closing departure) AND
whose last trip is a synthetic closure. A person of the class without a closure (a day ADR-0214 keeps open
overnight) has nothing to move. A person whose evening stay is closed by a readable departure after midnight
already has the end of the night shift in the day (a real return home, or a later trip the plan repair closes with
a synthetic return from elsewhere): nothing moves, a synthetic return is never put on top of that real end. A stay
whose closing MiD leg the trip build dropped (``followed_by_dropped_leg``) is censored by the classifier, so such a
day is no evening day and its synthetic return stays at the end of the day.

What (:func:`place_closures_in_the_morning`), for each such person whose workplace has a place:

1. the closure is the person's last row; its travel time is ``arrival_time - departure_time``;
2. a departure is drawn from the committed SrV distribution of the morning departures from the own workplace
   (``reference``: ``bin_start_min, bin_end_min, share``; data record
   ``srv2023_morning_departure_from_workplace``). It must satisfy
   ``departure + travel time + min_home_stay_s <= first own departure``: every bin is cut at that limit and drawn
   with a probability proportional to its share times the fraction of its whole seconds that remain; then a
   uniform whole second inside what remains. ``bin_end_min`` is exclusive except for the last bin, which includes
   its right end (07:30 in the committed table);
3. nothing remains: the person's rows stay unchanged (outcome ``no_departure_fits``);
4. otherwise the closure row moves to the start of the day with the drawn departure, ``arrival_time = departure +
   travel time``, ``preceding_purpose = "work"``, ``following_purpose = "home"`` and ``is_morning_return = True``;
   ``is_synthetic_closure`` stays True, ``to_own_workplace`` False, the mode unchanged. The person's rows are
   numbered again in time order and the chain columns are recomputed as the plan repair does after it appends a
   closure (``plan_validation.PlanValidator.repair_trips``, step 4): ``trip_index``, ``is_first_trip``,
   ``is_last_trip``, and, where the frame carries them, ``trip_duration = arrival - departure`` and
   ``activity_duration = next departure - arrival`` (NaN on the last trip).

The person's first own trip must start at ``home`` (the plan repair guarantees it for every day it closes); a moved
day that does not raises, because the chain ``following[i] == preceding[i + 1]`` would break at the moved row.

Every person of the class gets exactly one outcome (:data:`OUTCOMES`): ``moved``, ``without_place`` (the
workplace is external or synthetic, or the person has none), ``no_departure_fits``, ``open_by_overnight_rule`` or
``returned_after_midnight`` (the evening stay is closed by a readable departure after midnight; nothing moved). Only
the first three are night days to place: the share checks (:func:`unplaced_share`, :func:`without_place_share`)
count neither of the last two.

Draws: one generator per person, seeded with ``random_seed + SEED_OFFSET`` and the SHA-256 digest of the person id
(as ``exchange._cell_generator`` keys its cells), so the result does not depend on the row order nor on the other
persons.

ASSUMPTIONS (ADR-0219): the morning return belongs to the previous night, assumed to be like the coming one (a
steady state); the SrV distribution is regional (its base, in the table header, is too small for a split by district or kind of
place); the minimum stay at home before the first own trip is a parameter (:data:`DEFAULT_MIN_HOME_STAY_S`), not an observed value.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os

import numpy as np
import pandas as pd

from braunschweig.calibration import work_time_classes as _work_time_classes

logger = logging.getLogger(__name__)

_LOG_TAG = "[night return]"

MORNING_RETURN_COLUMN = "is_morning_return"
OUTCOMES = ("moved", "without_place", "no_departure_fits", "open_by_overnight_rule", "returned_after_midnight")
MOVED, WITHOUT_PLACE, NO_DEPARTURE_FITS, OPEN_BY_OVERNIGHT_RULE, RETURNED_AFTER_MIDNIGHT = OUTCOMES

KEY_ENABLED = "braunschweig.shift_days.morning_return_enabled"
DEFAULT_ENABLED = True
#: Seconds the worker stays at home at least between the arrival of the morning return and the first own departure.
KEY_MIN_HOME_STAY_S = "braunschweig.shift_days.morning_return_min_home_stay_s"
DEFAULT_MIN_HOME_STAY_S = 300.0
#: Share (0..1) of ``no_departure_fits`` among ``moved + no_departure_fits`` above which the stage stops.
KEY_MAX_UNPLACED_SHARE = "braunschweig.shift_days.morning_return_max_unplaced_share"
DEFAULT_MAX_UNPLACED_SHARE = 0.10
#: Share (0..1) of ``without_place`` among the night days (``moved + without_place + no_departure_fits``) above which
#: the stage stops; it warns from a third of it, and a share of 1.0 (no night day with a place) always stops it.
#: ASSUMPTION: a parameter set here (ADR-0219 decision 13; default in configs/base_bs.yml), not a measured
#: share: night workers at an external or synthetic workplace legitimately have no place, a broken join of
#: the places leaves every night day without one.
KEY_MAX_WITHOUT_PLACE_SHARE = "braunschweig.shift_days.morning_return_max_without_place_share"
DEFAULT_MAX_WITHOUT_PLACE_SHARE = 0.5
#: The morning-departure table, relative to ``data_path`` (an absolute path is kept).
KEY_REFERENCE_PATH = "braunschweig.shift_days.morning_departure_reference_path"
DEFAULT_REFERENCE_PATH = "braunschweig/srv/srv2023_morning_departure_from_workplace.csv"

#: File the reporting-day stage writes the outcome frame to, in its ``context.path()``.
OUTCOME_FILE_NAME = "night_day_outcomes.csv"

#: Added to the pipeline's ``random_seed`` for the draws of the morning return (own stream).
SEED_OFFSET = 77003

_REFERENCE_COLUMNS = ("bin_start_min", "bin_end_min", "share")
_REQUIRED_COLUMNS = ("person_id", "trip_index", "departure_time", "arrival_time", "preceding_purpose",
                     "following_purpose", "is_first_trip", "is_last_trip", "to_own_workplace",
                     "is_synthetic_closure", "followed_by_dropped_leg", "time_imputed")
_SHARE_SUM_TOLERANCE = 1e-6
_HOME = "home"
_WORK = "work"


def load_reference(path: str) -> pd.DataFrame:
    """The committed morning-departure table (comment lines start with ``#``), checked by :func:`check_reference`."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"{_LOG_TAG} morning-departure reference not found: {path} "
                                f"(set {KEY_REFERENCE_PATH})")
    return check_reference(pd.read_csv(path, comment="#"))


def check_reference(reference: pd.DataFrame) -> pd.DataFrame:
    """The ``bin_start_min, bin_end_min, share`` columns, sorted; raises on a gap, an empty bin or shares not summing to 1."""
    missing = [c for c in _REFERENCE_COLUMNS if c not in reference.columns]
    if missing:
        raise KeyError(f"{_LOG_TAG} the morning-departure reference lacks the column(s) {missing}")
    table = reference[list(_REFERENCE_COLUMNS)].astype(float).sort_values("bin_start_min").reset_index(drop=True)
    if table.empty or table.isna().any().any():
        raise ValueError(f"{_LOG_TAG} the morning-departure reference is empty or has missing values")
    if (table["bin_end_min"] <= table["bin_start_min"]).any() or (table["share"] < 0).any():
        raise ValueError(f"{_LOG_TAG} the morning-departure reference has an empty bin or a negative share")
    if (table["bin_start_min"].iloc[1:].to_numpy() != table["bin_end_min"].iloc[:-1].to_numpy()).any():
        raise ValueError(f"{_LOG_TAG} the bins of the morning-departure reference are not contiguous")
    if abs(float(table["share"].sum()) - 1.0) > _SHARE_SUM_TOLERANCE:
        raise ValueError(f"{_LOG_TAG} the shares of the morning-departure reference sum to "
                         f"{float(table['share'].sum())!r}, not 1")
    return table


def _evening_persons_and_closure(trips: pd.DataFrame):
    """``(evening_open, returned, closes)``: the persons of class ``evening`` whose evening stay is open, those whose
    evening stay is closed by a readable departure after midnight, and the persons whose last trip is a synthetic
    closure."""
    stays = _work_time_classes.stays_from_trip_table(trips)
    classes = _work_time_classes.classify_persons(stays, ["person_id"])
    # An imputed trip time is no observation (ADR-0219, "Known limit (imputed times)"): count whom that changes.
    _work_time_classes.log_imputed_time_class_effect(trips, log_tag=_LOG_TAG)
    evening = pd.Index(classes.loc[classes["work_time_class"] == "evening", "person_id"])
    # The evening stay is the person's last stay as classify_persons chooses it (work_time_classes.last_stays);
    # of an evening person it is either open (no departure) or closed after midnight.
    last_stay = _work_time_classes.last_stays(stays, ["person_id"])
    closed = pd.Index(last_stay.loc[last_stay["departure_min"].notna(), "person_id"])
    returned = evening[evening.isin(closed)]
    evening_open = evening[~evening.isin(closed)]
    ordered = trips.sort_values(["person_id", "trip_index"], kind="stable")
    last = ordered.drop_duplicates("person_id", keep="last")
    closes = pd.Index(last.loc[last["is_synthetic_closure"].astype(bool), "person_id"])
    return evening_open, returned, closes


def night_day_persons(trips: pd.DataFrame) -> pd.Index:
    """The persons of class ``evening`` with an open evening stay whose last trip is a synthetic closure (see the
    module docstring)."""
    evening_open, _returned, closes = _evening_persons_and_closure(trips)
    return evening_open[evening_open.isin(closes)]


def person_generator(person_id, random_seed: int) -> np.random.Generator:
    """The generator of one person's draw: seeded with ``random_seed + SEED_OFFSET`` and the SHA-256 digest of the
    person id, so it depends neither on the row order nor on the other persons (also used by the night days of the
    commuters from outside, with their own offset added to ``random_seed``)."""
    words = np.frombuffer(hashlib.sha256(str(person_id).encode("utf-8")).digest()[:16], dtype="<u4")
    return np.random.default_rng([int(random_seed) + SEED_OFFSET] + [int(word) for word in words])


def bin_seconds(reference: pd.DataFrame):
    """First and last whole second of every bin of a checked reference (:func:`check_reference`); the last bin
    includes its right end."""
    start = (reference["bin_start_min"].to_numpy() * 60.0).astype(np.int64)
    end = (reference["bin_end_min"].to_numpy() * 60.0).astype(np.int64) - 1
    end[-1] += 1
    return start, end


def draw_departure(limit_s: float, start_s: np.ndarray, end_s: np.ndarray, share: np.ndarray,
                   rng: np.random.Generator):
    """A whole-second departure no later than ``limit_s``, or ``None`` when no second of any bin remains."""
    if not math.isfinite(limit_s):
        return None
    upper = np.minimum(end_s, math.floor(limit_s))
    remaining = np.maximum(upper - start_s + 1, 0)
    weight = share * remaining / (end_s - start_s + 1)
    total = float(weight.sum())
    if total <= 0.0:
        return None
    chosen = int(rng.choice(len(weight), p=weight / total))
    return int(rng.integers(start_s[chosen], upper[chosen], endpoint=True))


def _recompute_chain(out: pd.DataFrame, persons) -> pd.DataFrame:
    """Re-derive the chain columns of the rows of ``persons`` (plan repair, step 4); other rows stay as they are.

    ``out`` is sorted by ``person_id, trip_index`` with a fresh index; the moved row already carries a
    ``trip_index`` below the person's first, so the sort put it first.
    """
    mask = out["person_id"].isin(persons).to_numpy()
    rows = out.loc[mask]
    group = rows.groupby("person_id", sort=False)
    position = group.cumcount().to_numpy()
    size = group["person_id"].transform("size").to_numpy()
    out.loc[mask, "trip_index"] = position.astype(out["trip_index"].dtype)
    out.loc[mask, "is_first_trip"] = position == 0
    out.loc[mask, "is_last_trip"] = position == size - 1
    if "trip_duration" in out.columns:
        out.loc[mask, "trip_duration"] = (rows["arrival_time"] - rows["departure_time"]).to_numpy()
    if "activity_duration" in out.columns:
        out.loc[mask, "activity_duration"] = (group["departure_time"].shift(-1) - rows["arrival_time"]).to_numpy()
    return out


def place_closures_in_the_morning(trips: pd.DataFrame, persons_with_place: pd.Index, reference: pd.DataFrame, *,
                                  min_home_stay_s: float, random_seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(trips_out, outcomes)``; see the module docstring.

    ``trips_out`` is sorted by ``person_id, trip_index`` with a fresh index and carries :data:`MORNING_RETURN_COLUMN`
    (False except on the moved rows); every person not moved keeps its rows unchanged. ``outcomes`` has one row per
    person of class ``evening``: ``person_id, outcome`` with ``outcome`` one of :data:`OUTCOMES`. The input is not
    modified.
    """
    missing = [c for c in _REQUIRED_COLUMNS if c not in trips.columns]
    if missing:
        raise KeyError(f"{_LOG_TAG} trips lack the column(s) {missing}")
    if MORNING_RETURN_COLUMN in trips.columns:
        raise ValueError(f"{_LOG_TAG} trips already carry {MORNING_RETURN_COLUMN!r}: the rule was applied before")
    if min_home_stay_s < 0:
        raise ValueError(f"{_LOG_TAG} {KEY_MIN_HOME_STAY_S} must be >= 0, got {min_home_stay_s!r}")
    reference = check_reference(reference)
    start_s, end_s = bin_seconds(reference)
    share = reference["share"].to_numpy(dtype=float)

    evening, returned, closes = _evening_persons_and_closure(trips)
    out = trips.sort_values(["person_id", "trip_index"], kind="stable", ignore_index=True)
    out[MORNING_RETURN_COLUMN] = False

    outcome = {}
    for person_id in returned:
        outcome[person_id] = RETURNED_AFTER_MIDNIGHT
    for person_id in evening[~evening.isin(closes)]:
        outcome[person_id] = OPEN_BY_OVERNIGHT_RULE
    night = evening[evening.isin(closes)]
    with_place = set(persons_with_place)
    persons = out["person_id"].to_numpy()
    first_position = pd.Series(np.arange(len(out))).groupby(persons, sort=False).first()
    last_position = pd.Series(np.arange(len(out))).groupby(persons, sort=False).last()
    departure_time = out["departure_time"].to_numpy()
    arrival_time = out["arrival_time"].to_numpy()
    preceding = out["preceding_purpose"].to_numpy()
    moved_persons, moved_positions, moved_departures, moved_arrivals = [], [], [], []
    for person_id in sorted(night, key=str):
        if person_id not in with_place:
            outcome[person_id] = WITHOUT_PLACE
            continue
        first, last = int(first_position[person_id]), int(last_position[person_id])
        if preceding[first] != _HOME:
            raise ValueError(f"{_LOG_TAG} the day of person {person_id!r} does not start at home "
                             f"({preceding[first]!r}); the morning return would break the purpose chain")
        travel_s = arrival_time[last] - departure_time[last]
        if not (pd.notna(travel_s) and travel_s >= 0):
            raise ValueError(f"{_LOG_TAG} the closure of person {person_id!r} has no valid travel time ({travel_s!r})")
        limit_s = float(departure_time[first]) - float(travel_s) - float(min_home_stay_s)
        departure = draw_departure(limit_s, start_s, end_s, share, person_generator(person_id, random_seed))
        if departure is None:
            outcome[person_id] = NO_DEPARTURE_FITS
            continue
        moved_persons.append(person_id)
        moved_positions.append(last)
        moved_departures.append(departure)
        moved_arrivals.append(departure + travel_s)
        outcome[person_id] = MOVED

    if moved_positions:
        # The index is a fresh RangeIndex, so the positions are the labels.
        rows = np.asarray(moved_positions)
        out.loc[rows, "departure_time"] = np.asarray(moved_departures)
        out.loc[rows, "arrival_time"] = np.asarray(moved_arrivals)
        out.loc[rows, "preceding_purpose"] = _WORK
        out.loc[rows, "following_purpose"] = _HOME
        out.loc[rows, MORNING_RETURN_COLUMN] = True
        # Below every trip index of the person: the sort puts the moved row first.
        out.loc[rows, "trip_index"] = out["trip_index"].min() - 1
        out = out.sort_values(["person_id", "trip_index"], kind="stable", ignore_index=True)
        out = _recompute_chain(out, moved_persons)
    outcomes = pd.DataFrame({"person_id": list(outcome.keys()), "outcome": list(outcome.values())},
                            columns=["person_id", "outcome"])
    outcomes = outcomes.sort_values("person_id", key=lambda s: s.astype(str), kind="stable", ignore_index=True)
    return out, outcomes


def outcome_counts(outcomes: pd.DataFrame) -> dict:
    """``{outcome: count}`` for every outcome of :data:`OUTCOMES` (zeros included) plus ``n_evening``."""
    counts = {name: int((outcomes["outcome"] == name).sum()) for name in OUTCOMES}
    counts["n_evening"] = int(len(outcomes))
    return counts


def unplaced_share(counts: dict) -> float | None:
    """``no_departure_fits / (moved + no_departure_fits)``, or ``None`` when no person was eligible."""
    eligible = counts[MOVED] + counts[NO_DEPARTURE_FITS]
    return counts[NO_DEPARTURE_FITS] / eligible if eligible else None


def without_place_share(counts: dict) -> float | None:
    """``without_place / (moved + without_place + no_departure_fits)``, or ``None`` when there is no night day.

    The fallback rate of the rule: a night day without a place keeps its return at the end of the day.
    """
    night_days = counts[MOVED] + counts[WITHOUT_PLACE] + counts[NO_DEPARTURE_FITS]
    return counts[WITHOUT_PLACE] / night_days if night_days else None
