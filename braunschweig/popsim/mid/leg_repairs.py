"""Repair the readings of the MiD 2023 Wege table that invented home-to-home trips (issue #375).

Applied inside ``mid.donor.load_mid_wege``, so the trip build, the PopulationSim seed, the donor
match, the distance layers and the subtype estimates all read the SAME diary. The evidence and the
rejected alternatives are in ADR-0279. In the order they run:

1. ``infer_day_start_away``: a day whose first leg leads home and departs before
   ``day_start_away_before_hour``, or that began abroad (``W_SO1`` 810 with ``W_SO2`` 2 or 3), did not start at home. ``W_SO1`` is set to 2
   ("elsewhere"), which the leading arrive-home rule of ``trips`` reads.
   ``infer_day_start_from_night_shift`` (a switch of its own, before rule 2): the same for a day whose first leg
   leads home and whose last leg reaches the own workplace in the arrival window of a night shift
   (``work_time_classes.EVENING_ARRIVAL``), at whatever hour the way home departs. That way home comes from
   the shift of the night before; rule 5 would otherwise put an invented way out before it.
2. ``return_legs_to_previous_origin``: ``W_ZWECK`` 9 ("Rueckweg vom vorherigen Weg") leads back to
   the place the previous leg STARTED from. ``trips.PURPOSE_BY_W_ZWECK`` maps it to "home", which is
   right only when that place was home. When it was not, the code is replaced by the code of the leg
   that had reached the place (work -> business -> 9 becomes work -> business -> work), so every rule
   keyed on ``W_ZWECK`` (purpose, own workplace, stay at work) treats the leg as a return there. Straight
   after an arrival at home it leads to the place that way home had started from. When the
   place is the unrecorded start of a day that began elsewhere, the model has it at home; the arrival at
   the real home that follows is then dropped, for the reason ``trips.leading_arrive_home_leg_index`` drops
   a first leg from elsewhere to home. Straight after such a first leg the person really is at home, so
   the leg back to the unrecorded start is a way out with purpose "no answer" (99).
3. ``drop_inserted_home_copies``: for paper questionnaires (``MODE`` 3) infas inserts return-home
   legs, some although the diary already had the way home. Of two arrivals home in a row, the one without
   clock times is dropped when the other has them (the inserted leg carries the times and the length of
   the way out, the respondent's row carries neither), else the second when it is an exact copy (same
   length ``wegkm_imp`` and main mode ``hvm_imp``). A few exact copies can be coincidences: the pattern
   exists, far more rarely, in the online diaries, where nothing was inserted.
4. ``merge_home_stages``: two legs home with at most ``home_stage_max_gap_minutes`` between them are stages
   of one way home; MiD counts a change of vehicle as one trip. Lengths and durations are added, the
   longest stage gives the mode.
5. ``insert_missing_outbound_legs``: a leg home that still starts at home has the length and duration of an
   ordinary ONE-WAY trip, so the diary lacks the way out. It is inserted with the same length, mode and
   duration, purpose "no answer" (99) and unanswered clock times, which the time imputation of the trip
   build fills. Inserted only where that imputation can keep every reported time.

Three rules for trips between two stays at the person's one place of work or school, which the model can
only give a length of 0 m (issue #901, evidence and rejected alternatives: ADR-0316). They run after rule 4:

6. ``merge_work_and_school_stages``: rule 4 for two legs with the same ``W_ZWECK`` 1, 3, 11 or 12 at most
   ``work_school_stage_max_gap_minutes`` apart. Two business legs (2) only when the mode changes between them:
   the same vehicle twice is a stop at a customer.
7. ``recode_way_home_reported_as_work_or_school``: a second leg to work (1) or to the same kind of school that
   follows a stay of at least ``way_home_min_stay_minutes``, has the length and the mode of the way there, which
   had started at home, and is not itself followed by a way home, is that way home. It gets code 8. It runs before
   rule 8 and so reads the legs as reported: a stay interrupted by a business trip is not one stay here, and such a
   way home keeps its code (three legs of the MiD 2023 delivery).
8. ``drop_business_legs_between_work_stays``: a leg between two stays at work with a business trip (code 2) at
   either end is commercial traffic inside the work activity, like the rbW records (ADR-0107), and is dropped. The
   stay before it lasts until the next leg that remains, which also takes over its next-day flag. When the
   dropped legs reach the own workplace (1) and the leg that opened the stay is a business trip, that leg gets
   code 1. Where the day ends with dropped legs, the kept leg carries the minutes until their last readable arrival
   (``plan_validation.REPORTED_STAY_MINUTES_COLUMN``), so the trip build does not send the person home before.
   The number and the length of the dropped legs stay on the person's rows
   (``BUSINESS_LEGS_COLUMN``, ``BUSINESS_KM_COLUMN``) for the business-traffic module (#371).

The counts of every rule go to the log and, with ``report_file``, to a JSON file beside the stage output.

Uses the rbW rule of ``trips`` and the planning rule of ``time_imputation``; no other model code.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.calibration.business_trips import (
    BUSINESS_CODE, OWN_WORKPLACE_CODE, business_trip_between_work_stays)
from braunschweig.calibration.work_time_classes import EVENING_ARRIVAL
from braunschweig.popsim.diary_facts import WEGKM_CODE_MIN
from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS, REPORTED_STAY_MINUTES_COLUMN
from braunschweig.popsim.time_imputation import (
    MID_CLOCK_COLUMNS, OUTCOME_GAP_FILLED, chain_evidence, plan_chain_imputation)
from braunschweig.popsim.trips import mid_time_seconds, rbw_leg_mask

logger = logging.getLogger(__name__)

HOME_CODE = 8              # W_ZWECK "nach Hause"
RETURN_CODE = 9            # W_ZWECK "Rueckweg vom vorherigen Weg"
STARTED_ELSEWHERE = 2      # W_SO1: the first leg of the day did not start at home
START_ASKED_ABROAD = 810   # W_SO1: the person has trips abroad, the start place is in W_SO2
STARTED_ABROAD = (2, 3)    # W_SO2: near the border / farther abroad
UNRECORDED_START = -1      # no W_ZWECK code: the place a day began at that was not home
NOT_FIRST_LEG = 809        # W_SO1 / W_SO2: not asked from the second leg on
EDUCATION_CODES = (3, 11, 12)  # W_ZWECK training place or school / school / Kita
#: Rule 7: bounds of the ratio of the two lengths that count as the same way. ASSUMPTION: the tolerance
#: of the length comparisons of ADR-0279.
SAME_LENGTH_RATIO = (0.8, 1.25)
PAPER_MODE = 3             # MODE: PAPI, the only mode with inserted return-home legs
UNREPORTED_KM = 9999.0     # wegkm: "keine Angabe"
NO_ANSWER = 99             # W_ZWECK, clock hours and minutes: "keine Angabe"
#: Column on the loaded table: legs of the reported trip count the repaired diary no longer has, net of
#: inserted ones (constant per person, negative when more were inserted). The reported count ``anzwege1``
#: does not know the repairs, so the trip_class seed subtracts it.
LEGS_REMOVED_COLUMN = "n_legs_removed"
#: Columns on the loaded table, only while rule 8 is on: number and kilometres of the person's dropped legs
#: (constant per person, 0 for a person without one).
BUSINESS_LEGS_COLUMN = "n_business_legs_removed"
BUSINESS_KM_COLUMN = "business_km_removed"
#: Warn when more than this share of the return legs has no recorded origin (they stay "home").
#: ASSUMPTION: about twice the share measured on the MiD 2023 B1 delivery; only gates a log level.
UNKNOWN_ORIGIN_WARN_SHARE = 0.25
#: What the detail columns of a leg with purpose "no answer" hold in the delivery, where the table has them.
#: Keyed by column-name prefix (paper value, value of the other modes): every purpose variable is set, also the ones
#: no code reads (``unused_mid_wege_columns``), so a later reader does not find the way home's purpose there.
NO_ANSWER_DETAILS = {"zweck": (99, 99), "hwzweck": (99, 99), "zweck_": (5, 5), "W_ZWD": (2202, 7705)}
_PERSON = ["household", "person"]


def _require(wege: pd.DataFrame, columns, option: str) -> None:
    missing = [column for column in columns if column not in wege.columns]
    if missing:
        raise ValueError(f"[popsim.mid] {option} needs the MiD Wege column(s) {missing}; the delivery lacks them. "
                         f"Set braunschweig.population.popsim.{option}: false to run without it.")


def _diary_order(wege: pd.DataFrame) -> pd.DataFrame:
    """The movement legs (no rbW summary records) in diary order, indexed by row position."""
    legs = pd.DataFrame({
        "household": wege["H_ID"].to_numpy(), "person": wege["P_ID"].to_numpy(),
        "leg": wege["W_ID"].to_numpy(), "code": wege["W_ZWECK"].to_numpy()})
    legs = legs[~rbw_leg_mask(wege).to_numpy()]
    return legs.sort_values(_PERSON + ["leg"], kind="stable")


def _with_clocks(legs: pd.DataFrame, wege: pd.DataFrame) -> pd.DataFrame:
    """``legs`` plus the reported clock times in minutes after midnight (NaN = unanswered)."""
    for name, hour, minute in (("departure", "W_SZS", "W_SZM"), ("arrival", "W_AZS", "W_AZM")):
        legs[name] = (mid_time_seconds(wege, hour, minute).to_numpy(dtype=float) / 60.0)[legs.index]
    return legs


def _before(legs: pd.DataFrame, column: str) -> pd.Series:
    return legs.groupby(_PERSON, sort=False)[column].shift(1)


def _home_again(legs: pd.DataFrame) -> pd.Series:
    """Legs home of a person the preceding leg had already brought home. After the return legs are resolved a
    remaining code 9 leads home, exactly like code 8."""
    return legs["code"].isin([HOME_CODE, RETURN_CODE]) & _before(legs, "code").isin([HOME_CODE, RETURN_CODE])


def _remove(wege: pd.DataFrame, positions) -> pd.DataFrame:
    keep = np.ones(len(wege), dtype=bool)
    keep[np.asarray(positions, dtype=int)] = False
    return wege[keep]


def _set_no_answer_details(legs: pd.DataFrame, rows: np.ndarray) -> None:
    """Give the legs at the positions ``rows`` the detail columns of a purpose "no answer", in place."""
    paper = pd.to_numeric(legs["MODE"]).to_numpy()[rows] == PAPER_MODE
    for prefix, (on_paper, otherwise) in NO_ANSWER_DETAILS.items():
        for column in legs.columns:
            if column == prefix or (prefix != "zweck" and column.startswith(prefix)):
                values = legs[column].to_numpy(copy=True)
                values[rows] = np.where(paper, on_paper, otherwise)
                legs[column] = values


def _infer_day_start_away(wege: pd.DataFrame, before_hour: float) -> tuple[pd.DataFrame, dict]:
    legs = _with_clocks(_diary_order(wege), wege)
    legs = legs[~legs.duplicated(_PERSON)]
    start = wege["W_SO1"].to_numpy()[legs.index]
    abroad = start == START_ASKED_ABROAD
    if abroad.any():
        _require(wege, ["W_SO2"], "infer_day_start_away")
        abroad &= np.isin(wege["W_SO2"].to_numpy()[legs.index], STARTED_ABROAD)
    night = (legs["code"].isin([HOME_CODE, RETURN_CODE]) & (legs["departure"] < 60 * before_hour)).to_numpy()
    night &= (start != STARTED_ELSEWHERE) & ~abroad
    logger.info("[popsim.mid] day start: of %d diaries %d began abroad and %d with a way home departing before %s:00; "
                "read as started elsewhere", len(legs), int(abroad.sum()), int(night.sum()), before_hour)
    values = wege["W_SO1"].to_numpy(copy=True)
    values[legs.index[abroad | night]] = STARTED_ELSEWHERE
    return wege.assign(W_SO1=values), {
        "diaries": len(legs), "began_abroad": int(abroad.sum()), "night_arrival_home": int(night.sum())}


def _infer_day_start_from_night_shift(wege: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    legs = _with_clocks(_diary_order(wege), wege)
    first, last = legs[~legs.duplicated(_PERSON)], legs[~legs.duplicated(_PERSON, keep="last")]
    # Both hold one row per person in the same order.
    evening = last["code"].eq(OWN_WORKPLACE_CODE).to_numpy() & last["arrival"].between(*EVENING_ARRIVAL).to_numpy()
    start = wege["W_SO1"].to_numpy()[first.index]
    returns = evening & first["code"].isin([HOME_CODE, RETURN_CODE]).to_numpy() & (start != STARTED_ELSEWHERE)
    logger.info("[popsim.mid] day start: of %d diaries that end with an evening arrival at the own workplace %d begin "
                "with a way home and were not read as started elsewhere; read as home from the night shift before",
                int(evening.sum()), int(returns.sum()))
    values = wege["W_SO1"].to_numpy(copy=True)
    values[first.index[returns]] = STARTED_ELSEWHERE
    return wege.assign(W_SO1=values), {
        "evening_work_last": int(evening.sum()), "morning_return_home": int(returns.sum())}


def _return_to_previous_origin(wege: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Replace ``W_ZWECK`` 9 by the code of the place it leads back to, where that is not home."""
    legs = _diary_order(wege)
    legs["start"] = wege["W_SO1"].to_numpy()[legs.index]
    has_return = legs["code"].eq(RETURN_CODE).groupby([legs["household"], legs["person"]]).transform("any")
    legs = legs[has_return]
    is_first = ~legs.duplicated(_PERSON)
    n_home = n_unknown = n_to_start = 0
    positions, codes, arrivals = [], [], []
    # A per-day stack of the places reached since home: an outbound leg adds its place, a return leg
    # removes the place it leaves, home empties the stack. ``left_for_home`` is the place the preceding leg had
    # started from when it led home or to the unrecorded start, which the model has at home (None: it led
    # somewhere else, or had started at home; UNRECORDED_START: it had started where the day began, elsewhere).
    places: list = []
    base_known, left_for_home = True, None
    at_unknown_start = False        # the preceding leg led back to the unrecorded start of the day
    for position, code, first, start in zip(legs.index, legs["code"], is_first, legs["start"]):
        if first:
            places, base_known, at_unknown_start, left_for_home = [], start != STARTED_ELSEWHERE, False, None
        was_at_unknown_start, at_unknown_start = at_unknown_start, False
        came_home_from, left_for_home = left_for_home, None
        if code == HOME_CODE:
            if was_at_unknown_start:
                arrivals.append(position)
            left_for_home = places[-1] if places else None if base_known else UNRECORDED_START
            places, base_known = [], True
        elif code != RETURN_CODE:
            places.append(code)
        else:
            left = None
            if came_home_from == UNRECORDED_START:
                # At the real home, which is where the model's day starts: a way out to a place the diary lacks.
                places = [NO_ANSWER]
                n_to_start += 1
            elif came_home_from is not None:
                places = [came_home_from]
            elif places:
                left = places.pop()
            if places:
                positions.append(position)
                codes.append(places[-1])
            elif base_known or first:
                # `first`: the day started away and this leg arrives home (trips.leading_arrive_home_leg_index).
                n_home += 1
                left_for_home = left if base_known else UNRECORDED_START
                base_known = True
            else:
                n_unknown += 1
                at_unknown_start, left_for_home = True, left
    total = len(positions) + n_home + n_unknown
    log = logger.warning if n_unknown > UNKNOWN_ORIGIN_WARN_SHARE * total else logger.info
    n_recorded = len(positions) - n_to_start
    log("[popsim.mid] return legs (W_ZWECK 9): %d; %d (%.1f%%) lead back to a recorded place other than home and "
        "take its purpose, %d lead from home back to the unrecorded start (purpose no answer), "
        "%d (%.1f%%) lead home, %d (%.1f%%) have no recorded origin (day started elsewhere) "
        "and stay home; %d arrivals home straight after those are dropped", total, n_recorded,
        100.0 * n_recorded / max(total, 1), n_to_start, n_home, 100.0 * n_home / max(total, 1), n_unknown,
        100.0 * n_unknown / max(total, 1), len(arrivals))
    values = wege["W_ZWECK"].to_numpy(copy=True)
    values[positions] = codes
    wege = wege.assign(W_ZWECK=values)
    unanswered = np.asarray(positions, dtype=int)[np.asarray(codes, dtype=int) == NO_ANSWER]
    if len(unanswered):
        _require(wege, ["MODE"], "return_legs_to_previous_origin")
        _set_no_answer_details(wege, unanswered)
    return _remove(wege, arrivals), {
        "return_legs": total, "led_to_a_recorded_place": n_recorded, "led_home": n_home,
        "unrecorded_origin": n_unknown, "led_to_the_unrecorded_start": n_to_start,
        "arrivals_dropped": len(arrivals)}


def _drop_inserted_home_copies(wege: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Drop the doubled return-home legs of the paper diaries (module docstring, rule 3)."""
    _require(wege, ["MODE"], "drop_inserted_home_copies")
    paper_rows = pd.to_numeric(wege["MODE"]).eq(PAPER_MODE).to_numpy()
    legs = _with_clocks(_diary_order(wege), wege)
    legs = legs[paper_rows[legs.index]]
    n_paper, n_again = len(legs), int(_home_again(legs).sum())
    legs["untimed"] = (legs["departure"].isna() | legs["arrival"].isna()).astype(float)
    again, untimed_before = _home_again(legs), _before(legs, "untimed")
    second = again & legs["untimed"].eq(1) & untimed_before.eq(0)
    first_of_next = (again & legs["untimed"].eq(0) & untimed_before.eq(1)).astype(float)
    first = first_of_next.groupby([legs["household"], legs["person"]], sort=False).shift(-1).eq(1)
    untimed = legs.index[second | first]
    legs = legs.drop(index=untimed)
    for column in ("wegkm_imp", "hvm_imp"):
        legs[column] = pd.to_numeric(wege[column]).to_numpy()[legs.index]
    copies = legs.index[_home_again(legs) & legs["wegkm_imp"].eq(_before(legs, "wegkm_imp"))
                        & legs["hvm_imp"].eq(_before(legs, "hvm_imp"))]
    log = logger.warning if len(untimed) + len(copies) == 0 else logger.info
    log("[popsim.mid] doubled return-home legs: of %d paper legs %d arrive home while already home; dropped %d "
        "without clock times next to a timed one and %d exact copies", n_paper, n_again, len(untimed), len(copies))
    return _remove(wege, untimed.append(copies)), {
        "paper_legs": n_paper, "already_home": n_again, "untimed_dropped": len(untimed), "copies_dropped": len(copies)}


def _same_purpose_again(legs: pd.DataFrame, wege: pd.DataFrame) -> pd.Series:
    """Legs to work or school after a leg with the same code; business legs only with another mode."""
    mode = pd.Series(pd.to_numeric(wege["hvm_imp"]).to_numpy()[legs.index], index=legs.index)
    changed = mode.ne(mode.groupby([legs["household"], legs["person"]], sort=False).shift(1))
    again = legs["code"].eq(_before(legs, "code"))
    return again & (legs["code"].isin([OWN_WORKPLACE_CODE, *EDUCATION_CODES]) | (legs["code"].eq(BUSINESS_CODE) & changed))


def _merge_stages(wege: pd.DataFrame, max_gap_minutes: float, *, fixed_places: bool) -> tuple[pd.DataFrame, dict]:
    """Rule 4 (ways home) or, with ``fixed_places``, rule 6 (ways to work or school)."""
    what = "one way to work or school" if fixed_places else "one way home"
    legs = _with_clocks(_diary_order(wege), wege)
    # Clock difference modulo one day: a change of vehicle can straddle midnight; an overlap gives almost a day.
    gap = (legs["departure"] - _before(legs, "arrival")) % 1440
    timed = legs["departure"].notna() & legs["arrival"].notna() & _before(legs, "departure").notna()
    again = _same_purpose_again(legs, wege) if fixed_places else _home_again(legs)
    stage = again & timed & (gap <= max_gap_minutes)

    def counts_of(codes, n_legs):
        counts = {"legs_merged": n_legs, "ways": len(codes)}
        if fixed_places:
            counts.update(ways_work=int(np.isin(codes, OWN_WORKPLACE_CODE).sum()),
                          ways_business=int(np.isin(codes, BUSINESS_CODE).sum()),
                          ways_education=int(np.isin(codes, EDUCATION_CODES).sum()))
        return counts

    if not stage.any():
        logger.warning("[popsim.mid] stages of %s: none found among %d legs", what, len(legs))
        return wege, counts_of([], 0)
    legs["way"] = (~stage).cumsum()
    legs["gap"] = gap.where(stage, 0.0)
    legs = legs[legs["way"].duplicated(keep=False)]
    out = wege.copy()
    first = legs.index[~legs["way"].duplicated()]
    last = legs.index[~legs["way"].duplicated(keep="last")]
    for column in ("wegkm_imp", "wegmin_imp1"):
        legs[column] = pd.to_numeric(wege[column]).to_numpy()[legs.index]
    way = legs.groupby("way", sort=False)
    longest = way["wegkm_imp"].idxmax().to_numpy()
    row = {column: position for position, column in enumerate(out.columns)}

    def put(column, values):
        out.iloc[longest, row[column]] = values

    values_of = {column: wege[column].to_numpy() for column in wege.columns}
    for column in ("W_ID", "W_SO1", "W_SO2", "W_SZS", "W_SZM"):
        if column in row:
            put(column, values_of[column][first])
    for column in ("W_AZS", "W_AZM"):
        put(column, values_of[column][last])
    if "W_FOLGETAG" in row:
        flags = pd.Series(values_of["W_FOLGETAG"][legs.index], index=legs.index)
        put("W_FOLGETAG", flags.groupby(legs["way"], sort=False).max().to_numpy())
    kilometres = way["wegkm_imp"].sum().to_numpy()
    minutes = (way["wegmin_imp1"].sum() + way["gap"].sum()).to_numpy()
    out = out.astype({"wegkm_imp": float})
    put("wegkm_imp", kilometres)
    put("wegmin_imp1", minutes)
    if "wegkm" in row:
        # The length of one stage alone would be wrong for the whole way, so the raw length takes the imputed sum too,
        # for a way home also where a stage had none: the reader of this column uses legs to work only. For those a
        # way with a stage of unreported length stays unreported.
        reported = pd.Series(pd.to_numeric(wege["wegkm"]).to_numpy(dtype=float)[legs.index], index=legs.index)
        complete = (reported.gt(0) & reported.lt(WEGKM_CODE_MIN)).groupby(legs["way"], sort=False).all().to_numpy()
        out = out.astype({"wegkm": float})
        put("wegkm", np.where(complete, kilometres, UNREPORTED_KM) if fixed_places else kilometres)
    counts = counts_of(values_of["W_ZWECK"][longest], len(legs))
    logger.info("[popsim.mid] stages of %s (at most %s min apart): %s", what, max_gap_minutes, counts)
    return _remove(out, legs.index.difference(longest)), counts


def _recode_way_home(wege: pd.DataFrame, min_stay_minutes: float) -> tuple[pd.DataFrame, dict]:
    """Give a way home that was reported as a way to work or school the code of a way home (rule 7)."""
    legs = _with_clocks(_diary_order(wege), wege)
    is_first = ~legs.duplicated(_PERSON)
    at_home = (is_first & (wege["W_SO1"].to_numpy()[legs.index] != STARTED_ELSEWHERE)) | _before(
        legs, "code").isin([HOME_CODE, RETURN_CODE])
    for column in ("wegkm_imp", "hvm_imp"):
        legs[column] = pd.to_numeric(wege[column]).to_numpy()[legs.index]
    legs["from_home"] = at_home.astype(float)
    following = legs.groupby(_PERSON, sort=False)["code"].shift(-1)
    stay = (legs["departure"] - _before(legs, "arrival")) % 1440
    again = (legs["code"].isin([OWN_WORKPLACE_CODE, *EDUCATION_CODES]) & legs["code"].eq(_before(legs, "code"))
             & (stay >= min_stay_minutes))
    way_home = (again & _before(legs, "from_home").eq(1)
                & (legs["wegkm_imp"] / _before(legs, "wegkm_imp")).between(*SAME_LENGTH_RATIO)
                & legs["hvm_imp"].eq(_before(legs, "hvm_imp")) & ~following.isin([HOME_CODE, RETURN_CODE]))
    counts = {"second_legs_after_such_a_stay": int(again.sum()),
              "work": int((way_home & legs["code"].eq(OWN_WORKPLACE_CODE)).sum()),
              "education": int((way_home & legs["code"].isin(EDUCATION_CODES)).sum())}
    log = logger.info if way_home.any() else logger.warning
    log("[popsim.mid] ways home reported as ways to work or school (stay of at least %s min, same length and "
        "mode as the way there): %s", min_stay_minutes, counts)
    values = wege["W_ZWECK"].to_numpy(copy=True)
    values[legs.index[way_home]] = HOME_CODE
    return wege.assign(W_ZWECK=values), counts


def _drop_business_legs(wege: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Drop the business legs between two stays at work and keep their sum on the person (rule 8)."""
    legs = _with_clocks(_diary_order(wege), wege)
    drop = business_trip_between_work_stays(_before(legs, "code"), legs["code"])
    # One stay: the leg that opened it and the dropped legs behind it.
    stay = (~drop).cumsum()
    reaches_own = (drop & legs["code"].eq(OWN_WORKPLACE_CODE)).groupby(stay, sort=False).transform("any")
    relabel = ~drop & legs["code"].eq(BUSINESS_CODE) & reaches_own
    values = wege["W_ZWECK"].to_numpy(copy=True)
    values[legs.index[relabel]] = OWN_WORKPLACE_CODE
    out = wege.assign(W_ZWECK=values)
    if "W_FOLGETAG" in wege:
        # "Arrival on the following day" holds for every later leg of the day, so it moves to the next kept leg.
        next_day = pd.to_numeric(wege["W_FOLGETAG"]).eq(1).to_numpy()[legs.index]
        carried = pd.Series(next_day & drop.to_numpy(), index=legs.index).groupby(stay, sort=False).transform("any")
        heads = pd.DataFrame({"household": legs["household"], "person": legs["person"], "carried": carried.astype(float)})[~drop]
        takes = heads.index[_before(heads, "carried").eq(1)]
        flags = wege["W_FOLGETAG"].to_numpy(copy=True)
        flags[takes] = 1
        out = out.assign(W_FOLGETAG=flags)
    # Days that end with dropped legs: how long the stay was still reported after the kept leg had arrived.
    last = legs[~legs.duplicated(_PERSON, keep="last")]
    last = last[drop[last.index]]
    positions = pd.Series(legs.index[~drop], index=stay[~drop]).reindex(stay[last.index]).to_numpy(dtype=int)
    arrival = legs["arrival"]
    if "W_FOLGETAG" in wege:
        # An arrival lies on the next day when its leg or an earlier one of the day carries the flag.
        crossed = pd.Series(pd.to_numeric(wege["W_FOLGETAG"]).eq(1).to_numpy()[legs.index], index=legs.index)
        arrival = arrival + 1440 * crossed.groupby([legs["household"], legs["person"]], sort=False).cummax()
    latest = arrival[drop].groupby(stay[drop]).max().reindex(stay[last.index]).to_numpy()
    reported = latest - arrival[positions].to_numpy()
    minutes = np.full(len(wege), np.nan)
    # A negative value means clock times out of order: no usable end of the stay.
    minutes[positions] = np.where(reported >= 0, reported, np.nan)
    out = out.assign(**{REPORTED_STAY_MINUTES_COLUMN: minutes})
    dropped = legs[drop]
    kilometres = pd.Series(pd.to_numeric(wege["wegkm_imp"]).to_numpy(dtype=float)[dropped.index], index=dropped.index)
    per_person = kilometres.groupby([dropped["household"], dropped["person"]]).agg(["size", "sum"])
    aligned = per_person.reindex(pd.MultiIndex.from_frame(wege[["H_ID", "P_ID"]])).fillna(0)
    out = out.assign(**{BUSINESS_LEGS_COLUMN: aligned["size"].to_numpy().astype(int),
                        BUSINESS_KM_COLUMN: aligned["sum"].to_numpy(dtype=float)})
    counts = {"business_legs": int(legs["code"].eq(BUSINESS_CODE).sum()), "between_work_stays": len(dropped),
              "persons": len(per_person), "kilometres": round(float(kilometres.sum()), 3),
              "kept_leg_takes_own_workplace": int(relabel.sum()), "days_ending_with_one": len(last),
              "of_these_without_usable_clock_times": int(np.isnan(minutes[positions]).sum())}
    log = logger.warning if not len(dropped) else logger.info
    log("[popsim.mid] business trips between two stays at work dropped (commercial traffic, #371): %s", counts)
    return _remove(out, dropped.index), counts


def _same_place_legs(wege: pd.DataFrame) -> dict:
    """How many legs still lead from work to work or from education to education: 0 m in the model."""
    legs = _with_clocks(_diary_order(wege), wege)
    timed = legs["departure"].notna() & _before(legs, "arrival").notna()
    counts = {}
    for name, codes in (("work_to_work", [OWN_WORKPLACE_CODE, BUSINESS_CODE]), ("education_to_education", list(EDUCATION_CODES))):
        same = legs["code"].isin(codes) & _before(legs, "code").isin(codes)
        counts[name] = {"timed": int((same & timed).sum()), "untimed": int((same & ~timed).sum())}
    return counts


def _insert_missing_outbound_legs(wege: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Insert the way out a leg from home to home lacks (module docstring, rule 5)."""
    _require(wege, ["MODE", "W_FOLGETAG"], "insert_missing_outbound_legs")
    legs = _diary_order(wege)
    is_first = ~legs.duplicated(_PERSON)
    arrives = legs["code"].isin([HOME_CODE, RETURN_CODE])
    from_elsewhere = is_first & arrives & (wege["W_SO1"].to_numpy()[legs.index] == STARTED_ELSEWHERE)
    # The trip build drops that leading leg, so the time plan below must not see it.
    candidate = arrives & (is_first | _home_again(legs)) & ~from_elsewhere
    n_candidates = int(candidate.sum())
    legs = legs.assign(candidate=candidate)[~from_elsewhere]
    legs = legs[legs["candidate"].groupby([legs["household"], legs["person"]], sort=False).transform("any")]
    departure, arrival, next_day, _source = chain_evidence(wege.iloc[legs.index])
    legs = legs.assign(departure=departure.to_numpy(), arrival=arrival.to_numpy(), next_day=next_day.to_numpy(),
                       minutes=pd.to_numeric(wege["wegmin_imp1"]).to_numpy(dtype=float)[legs.index])

    def reported_times_survive(day):
        return (not np.isnan(day["next_day"]).any() and plan_chain_imputation(
            day["departure"], day["arrival"], day["minutes"], day["next_day"],
            max_plan_time_seconds=MAX_PLAN_TIME_SECONDS).outcome == OUTCOME_GAP_FILLED)

    accepted = []
    codes = legs.groupby(_PERSON, sort=False).ngroup().to_numpy()
    columns = {name: legs[name].to_numpy(dtype=float) for name in ("departure", "arrival", "next_day", "minutes")}
    candidates, positions = legs["candidate"].to_numpy(), legs.index.to_numpy()
    for block in np.split(np.arange(len(legs)), np.flatnonzero(np.diff(codes)) + 1) if len(legs) else []:
        day, shift = {name: values[block] for name, values in columns.items()}, 0
        for offset in np.flatnonzero(candidates[block]):
            at = offset + shift
            new = {"departure": np.nan, "arrival": np.nan, "next_day": 0.0, "minutes": day["minutes"][at]}
            trial = {name: np.insert(values, at, new[name]) for name, values in day.items()}
            if reported_times_survive(trial):
                day, shift = trial, shift + 1
                accepted.append(positions[block[offset]])
    logger.info("[popsim.mid] ways out missing before a leg from home to home: %d; %d (%.1f%%) inserted (purpose and "
                "times unanswered), %d left as reported because the reported times leave no room", n_candidates,
                len(accepted), 100.0 * len(accepted) / max(n_candidates, 1), n_candidates - len(accepted))
    counts = {"missing": n_candidates, "inserted": len(accepted), "left_as_reported": n_candidates - len(accepted)}
    if not accepted:
        return wege, counts
    accepted = np.sort(np.asarray(accepted, dtype=int))
    new = wege.iloc[accepted].copy()
    new["W_ZWECK"] = NO_ANSWER
    for column in MID_CLOCK_COLUMNS:
        new[column] = NO_ANSWER
    new["W_FOLGETAG"] = 0
    _set_no_answer_details(new, np.arange(len(new)))
    old = wege.copy()
    # The leg behind an inserted way out is never the first one of the day any more.
    for column in ("W_SO1", "W_SO2"):
        if column in old:
            values = old[column].to_numpy(copy=True)
            values[accepted] = NOT_FIRST_LEG
            old[column] = values
    both = pd.concat([new.assign(_inserted=0), old.assign(_inserted=1)], ignore_index=True)
    both = both.sort_values(["H_ID", "P_ID", "W_ID", "_inserted"], kind="stable")
    inserted = both["_inserted"].eq(0).astype(int).groupby([both["H_ID"], both["P_ID"]], sort=False).cumsum()
    # Renumber: an inserted leg takes the number of the leg it precedes, everything from there on moves up.
    both["W_ID"] = both["W_ID"] + inserted - both["_inserted"].eq(0)
    return both.drop(columns="_inserted").reset_index(drop=True), counts


def repair_reported_legs(wege: pd.DataFrame, *, infer_day_start_away: bool = False,
                         day_start_away_before_hour: float | None = None,
                         infer_day_start_from_night_shift: bool = False,
                         return_legs_to_previous_origin: bool = False, drop_inserted_home_copies: bool = False,
                         merge_home_stages: bool = False,
                         home_stage_max_gap_minutes: float | None = None,
                         merge_work_and_school_stages: bool = False,
                         work_school_stage_max_gap_minutes: float | None = None,
                         recode_way_home_reported_as_work_or_school: bool = False,
                         way_home_min_stay_minutes: float | None = None,
                         drop_business_legs_between_work_stays: bool = False,
                         insert_missing_outbound_legs: bool = False,
                         report_file: str | Path | None = None) -> pd.DataFrame:
    """Return ``wege`` with the switched-on repairs applied; the input is never mutated.

    All off returns the input object itself. The order matters: whether a person is already home, which the
    rules 3 to 5 ask, depends on where the day began (1) and where a return leg led (2); a way out is missing
    only where no doubled leg (3) and no stage (4) explains the second arrival. Stages (6) come before the
    business trips (8), so a business trip with a change of vehicle keeps its whole length. Any switch adds
    ``LEGS_REMOVED_COLUMN``. The bounds have no default here (owner: ``popsim.stage.config_keys``).
    ``report_file`` receives the options and the counts of every rule as JSON.
    """
    for active, name, bound in ((infer_day_start_away, "day_start_away_before_hour", day_start_away_before_hour),
                                (merge_home_stages, "home_stage_max_gap_minutes", home_stage_max_gap_minutes),
                                (merge_work_and_school_stages, "work_school_stage_max_gap_minutes",
                                 work_school_stage_max_gap_minutes),
                                (recode_way_home_reported_as_work_or_school, "way_home_min_stay_minutes",
                                 way_home_min_stay_minutes)):
        if active and bound is None:
            raise ValueError(f"[popsim.mid] the switched-on leg repair needs {name}")
    if not (infer_day_start_away or infer_day_start_from_night_shift or return_legs_to_previous_origin
            or drop_inserted_home_copies or merge_home_stages or merge_work_and_school_stages
            or recode_way_home_reported_as_work_or_school or drop_business_legs_between_work_stays
            or insert_missing_outbound_legs):
        return wege
    person = ["H_ID", "P_ID"]
    reported = wege.groupby(person).size()
    n_read, counts = len(wege), {}
    if infer_day_start_away:
        wege, counts["infer_day_start_away"] = _infer_day_start_away(wege, day_start_away_before_hour)
    if infer_day_start_from_night_shift:
        wege, counts["infer_day_start_from_night_shift"] = _infer_day_start_from_night_shift(wege)
    if return_legs_to_previous_origin:
        wege, counts["return_legs_to_previous_origin"] = _return_to_previous_origin(wege)
    if drop_inserted_home_copies:
        wege, counts["drop_inserted_home_copies"] = _drop_inserted_home_copies(wege)
    if merge_home_stages:
        wege, counts["merge_home_stages"] = _merge_stages(wege, home_stage_max_gap_minutes, fixed_places=False)
    if merge_work_and_school_stages:
        wege, counts["merge_work_and_school_stages"] = _merge_stages(
            wege, work_school_stage_max_gap_minutes, fixed_places=True)
    if recode_way_home_reported_as_work_or_school:
        wege, counts["recode_way_home_reported_as_work_or_school"] = _recode_way_home(wege, way_home_min_stay_minutes)
    if drop_business_legs_between_work_stays:
        wege, counts["drop_business_legs_between_work_stays"] = _drop_business_legs(wege)
    if insert_missing_outbound_legs:
        wege, counts["insert_missing_outbound_legs"] = _insert_missing_outbound_legs(wege)
    if report_file is not None:
        # Counts over all reporting days of the delivery, before any filter of the calling stage.
        Path(report_file).write_text(json.dumps({
            "options": {"day_start_away_before_hour": day_start_away_before_hour,
                        "home_stage_max_gap_minutes": home_stage_max_gap_minutes,
                        "work_school_stage_max_gap_minutes": work_school_stage_max_gap_minutes,
                        "way_home_min_stay_minutes": way_home_min_stay_minutes},
            "legs_read": n_read, "legs_returned": len(wege), "repairs": counts,
            "legs_between_the_same_work_or_school_place": _same_place_legs(wege)}, indent=2), encoding="utf-8")
    kept = wege.groupby(person)["W_ID"].transform("size").to_numpy()
    before = reported.reindex(pd.MultiIndex.from_frame(wege[person])).to_numpy()
    return wege.assign(**{LEGS_REMOVED_COLUMN: (before - kept).astype(int)})
