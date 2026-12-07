"""Work-time classes of a person's day at the own workplace (issue #709, shift-days part 1).

One set of pure rules, used by the SrV table extraction, the PopulationSim seed and the analyses
of the shift-days feature, so that the SrV reference, the MiD donor seed and the synthetic trip
table classify a day by the SAME definition. No file-system access, no synpp dependency.

Vocabulary
----------
* A **stay** is one stay at the person's own workplace: ``arrival_min`` (minutes after midnight;
  NaN when the day starts at the workplace), ``departure_min`` (NaN when the day ends there) and
  ``terminal`` (True when the stay is the last thing the day reports: no later trip of any
  kind).
* The class of a person (:data:`CLASSES`) is ``evening``, ``late``, ``early`` or ``other``
  (priority order of :data:`SHIFT_CLASSES`). ``morning`` is a separate flag (a stay without
  arrival and a departure in :data:`MORNING_DEPARTURE`), never a class.

Rules (all bounds inclusive whole minutes after midnight)
---------------------------------------------------------
A time counts in the whole minute it falls in (rounded down): the trip table gives minutes as seconds / 60,
so 23:59:30 is the minute 23:59 and inside a window that ends at 23:59, and a stay length is the difference of
the two whole minutes. SrV and the MiD seed give whole minutes, which this leaves as they are.

* ``early`` / ``late``: ONE stay meets arrival, departure and stay length of :data:`EARLY` /
  :data:`LATE` at the same time; two stays never combine into one class.
* ``evening``: the person's last stay has an arrival in :data:`EVENING_ARRIVAL` (20:00 to 23:59)
  and either is ``terminal`` without a departure (the day ends at the workplace) or is closed by a
  readable departure after midnight (``departure_min >= 1440``: a night shift that ends with the
  return home on the next day). An evening arrival with a departure before midnight is not an
  evening day. Owner's decision of 2026-12-05 (ADR-0219, amendment of that date): the night shift
  closed after midnight counts, and the window runs to 23:59 (before: 23:00, open stays only).
  Minutes after midnight run past 1440 on the next day in all three readers (SrV ``E_BEGINN``
  as delivered, MiD by ``W_FOLGETAG``, the trip table in absolute seconds), so the bound is one
  comparison. A stay whose closing leg is unreadable or imputed is still censored (below), never
  an evening day.
* A stay after which the reported sequence breaks (the next trip is missing or invalid, or does
  not start at the workplace) is CENSORED: it is not returned, it is counted in
  ``stays.attrs["n_censored"]``, and it makes nobody an evening day. So is a stay whose opening
  MiD leg had its IMMEDIATE raw successor dropped by the trip build (the bool column
  :data:`FOLLOWED_BY_DROPPED_LEG`, ADR-0219 decision 2).
* The MiD legs of the seed (:func:`stays_from_mid_legs`) and the model's trip table
  (:func:`stays_from_trip_table`, which carries the same column from the trip build) decide every
  stay by ONE function, :func:`stay_outcomes`: a leg counts only with BOTH its clock times (the SrV
  two-clock rule), so an opening leg without them opens no stay and a closing leg without them
  censors the stay, in both readers. A trip or leg with the bool column :data:`TIME_IMPUTED` counts as
  unreadable too: on the trip table a time of it was imputed; on the seed's MiD legs it marks every leg the
  trip build imputes a time of (``braunschweig.popsim.trips.mark_time_imputed_legs``, the same predicate), so
  both readers censor the same stays (ADR-0219, "Known limit (imputed times)").
* A person without a stay is absent from :func:`classify_persons`; callers treat absent as
  ``other``.

Assumptions (explicit, not measured here)
-----------------------------------------
* ASSUMPTION: the class bounds are values set for the shift days of issue
  TUBS-IVS/eqasim-bs#709 from typical early, late and night duty times (:data:`EARLY`,
  :data:`LATE`, :data:`EVENING_ARRIVAL`, :data:`MORNING_DEPARTURE`); they are module constants,
  not data-derived thresholds.
* An SrV trip is VALID for the stay rules when both clock times ``E_BEGINN`` and ``E_ANKUNFT``
  are present and non-negative (SrV negative codes = missing; :func:`srv_trip_times_valid`). A
  trip without them breaks the sequence; such trips are counted in
  ``attrs["n_trips_invalid_time"]``.
* SrV ``E_WEG_GUELTIG`` (codebook ``SrV2023_Datenkodierung_SciUse.xlsx``, sheet ``Tabelle1``,
  variable ``E_WEG_GUELTIG``, type LOG: -1 = "Ja", 0 = "Nein"; the raw delivery file
  ``SrV2023_Wege.csv`` stores it as ``WAHR`` / ``FALSCH``) is NOT a validity filter here. Its
  codebook label says it judges the trip's duration AND length (length below 100 km); the stay
  rules need the clock times only, so a trip the flag rejects for its length still opens or
  closes a stay. The MiD reader (:func:`stays_from_mid_legs`) and the trip table
  (:func:`stays_from_trip_table`) likewise drop only unreadable times. This is the same decision
  as the SrV participation aggregates (module docstring of
  ``scripts/build_srv_participation_aggregate.py``: the flag judges the usability of the length,
  not whether a trip happened). The column stays required and decoded
  (:func:`_srv_valid_flag` reads exactly ``WAHR`` / ``FALSCH``, bool, -1 and 0 and raises on any
  other value, missing included); its counts are a diagnostic only: trips with the flag False
  (``attrs["n_trips_flag_false"]``) and, among them, the trips with both clock times, which the
  stay rules use (``attrs["n_trips_flag_false_with_times"]``).
* MiD ``W_FOLGETAG`` is the MiD 2023 B1 codeplan variable "Ankunftszeit am Folgetag" (sheet
  ``Wege``): 0 no, 1 yes, 701 not collected for the summaries of regular occupational trips
  (rbW). The day of every readable clock comes from it alone (:func:`mid_next_day_offsets`, the ONE
  rule, shared with the trip build's coded-time imputation): a leg's ARRIVAL is on the following
  day when the leg or an earlier leg of the person carries 1; its DEPARTURE is on the following day
  when an earlier leg carries 1, or when its own leg carries 1 and does not cross midnight (its
  departure clock is not after its arrival clock: a trip departing after midnight). Never 2880. The
  next day is never guessed from the order of the clock times.
* The MiD legs passed to :func:`stays_from_mid_legs` must already be reduced by
  :func:`braunschweig.popsim.trips.legs_kept_by_the_trip_build` and marked by
  :func:`braunschweig.popsim.trips.mark_dropped_followers` (the one definition of the marker,
  which the trip build also writes onto the trip table); the filtered frame alone no longer shows
  which later legs the trip build dropped. They are then marked by
  :func:`braunschweig.popsim.trips.mark_time_imputed_legs` (:data:`TIME_IMPUTED`).

Fallback transparency: censored stays, invalid trips and times are counted in the returned
frame's ``.attrs`` together with the denominator (stays or trips considered) and logged as rates
"x/N (p%)"; nothing is read as a default, and an unknown code or flag value raises. These
functions only COUNT: a limit on a high censored or invalid rate (and the raise above it) belongs
to the callers (the SrV extraction, the seed, the trip-table consumers of the shift-days tasks),
which know what rate is defensible for their purpose.
"""
from __future__ import annotations

import logging
from typing import Sequence

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

SHIFT_CLASSES = ("evening", "late", "early")  # priority order
CLASSES = SHIFT_CLASSES + ("other",)
MORNING = "morning"  # a flag of SrV and of the model's trip table, never a seed class

#: Inclusive bounds in minutes after midnight.
EARLY = {"arrival": (270, 420), "departure": (780, 900), "stay": (420, 600)}
LATE = {"arrival": (750, 900), "departure": (1230, 1380), "stay": (360, 600)}
EVENING_ARRIVAL = (1200, 1439)  # 20:00 to 23:59; 1440 (00:00 the next day) is outside
MORNING_DEPARTURE = (300, 450)

#: ``E_WEG_GUELTIG`` encodings of the SrV codebook (see module docstring).
SRV_VALID_FLAG_VALUES = ("WAHR", "-1")
SRV_INVALID_FLAG_VALUES = ("FALSCH", "0")
#: SrV purpose code of the own workplace (``V_ZWECK`` / ``E_START_ZWECK``).
SRV_WORK_CODE = 1
#: MiD ``W_ZWECK`` code of the own workplace.
MID_WORK_CODE = 1
#: ``W_FOLGETAG`` codes: 1 = arrival on the following day; 0 no and 701 (rbW, not collected) are not.
MID_NEXT_DAY_CODE = 1
MID_NEXT_DAY_KNOWN_CODES = (0, 1, 701)

#: Bool column of MiD legs and of the trip table: the IMMEDIATE raw successor of the leg was dropped by the
#: trip build, so a stay it opens is censored. Written by ``braunschweig.popsim.trips.mark_dropped_followers``
#: (the same name as ``trips.FOLLOWED_BY_DROPPED_LEG_COLUMN``; not imported, so the trip build stays out of
#: this module's import closure; tests/test_work_time_class_control.py ties the two).
FOLLOWED_BY_DROPPED_LEG = "followed_by_dropped_leg"

#: Bool column of the trip table: a time of the trip was imputed by the trip build (cascade stage A), so the trip is
#: no reported observation and counts as unreadable (:func:`stay_outcomes`). Written by
#: ``braunschweig.popsim.trips`` (``trips.TIME_IMPUTED_COLUMN``, the same name; not imported for the reason above;
#: tests/test_work_time_class_control.py ties the two). On the seed's MiD legs the same column marks every leg the
#: trip build will impute a time of (``trips.mark_time_imputed_legs``).
TIME_IMPUTED = "time_imputed"

_MINUTES_PER_DAY = 1440
_STAY_COLUMNS = ("arrival_min", "departure_min", "terminal")


def _within(values: pd.Series, bounds: tuple) -> pd.Series:
    """Inclusive range test on whole minutes (:func:`_whole_minutes`); NaN is False."""
    return values.between(bounds[0], bounds[1])


def _whole_minutes(values: pd.Series) -> pd.Series:
    """The whole minute each time falls in (rounded down; NaN stays NaN): the module's time resolution, so a
    trip-table time a few seconds past the last minute of a window (seconds / 60) is not lost in the gap
    between two inclusive whole-minute bounds. Whole minutes (SrV, MiD) are unchanged."""
    return np.floor(values.astype(float))


def _ordered_stays(stays: pd.DataFrame, keys: list) -> pd.DataFrame:
    """The stays in the order the person rule reads them: by person, then by arrival, a stay without arrival
    first. The last row of a person is the person's LAST stay, the only one that can make an evening day."""
    return stays.sort_values(keys + ["arrival_min"], na_position="first", kind="stable")


def last_stays(stays: pd.DataFrame, keys: Sequence[str]) -> pd.DataFrame:
    """One row per person: the LAST stay as :func:`classify_persons` chooses it (the one owner of that choice).

    ``stays`` needs the ``keys`` columns and ``arrival_min``. A caller that must know how a person's evening day
    ends (open, or closed by a departure after midnight) reads it from this row.
    """
    keys = list(keys)
    frame = _ordered_stays(stays, keys)
    return frame[~frame.duplicated(subset=keys, keep="last")]


def _shift_masks(arrival: pd.Series, departure: pd.Series) -> tuple:
    """``(is_late, is_early)`` masks of stays with arrival, departure and stay length (whole minutes)."""
    length = departure - arrival
    late = (_within(arrival, LATE["arrival"]) & _within(departure, LATE["departure"])
            & _within(length, LATE["stay"]))
    early = (_within(arrival, EARLY["arrival"]) & _within(departure, EARLY["departure"])
             & _within(length, EARLY["stay"]))
    return late, early


def _evening_mask(arrival: pd.Series, departure: pd.Series, terminal: pd.Series) -> pd.Series:
    """Stays that make an evening day when they are the person's last (module docstring): an arrival in
    :data:`EVENING_ARRIVAL` and either open at the end of the day or closed after midnight."""
    open_at_day_end = terminal & departure.isna()
    closed_after_midnight = departure >= _MINUTES_PER_DAY
    return _within(arrival, EVENING_ARRIVAL) & (open_at_day_end | closed_after_midnight)


def classify_stay(arrival_min: float, departure_min: float) -> str:
    """Class of ONE stay with both times: ``evening``, ``late``, ``early`` or ``other`` (that priority).

    The rule :func:`classify_persons` applies to a single stay with a departure: ``evening`` when the
    arrival lies in :data:`EVENING_ARRIVAL` and the departure after midnight (a night shift closed by a
    readable departure). An open evening stay needs the end of the day (``terminal``), which one stay
    does not show, so a NaN time (an open stay included) gives ``other`` here.

    Parameters
    ----------
    arrival_min, departure_min:
        Minutes after midnight.
    """
    arrival = _whole_minutes(pd.Series([float(arrival_min)]))
    departure = _whole_minutes(pd.Series([float(departure_min)]))
    if bool(_evening_mask(arrival, departure, pd.Series([False])).iloc[0]):
        return "evening"
    late, early = _shift_masks(arrival, departure)
    if bool(late.iloc[0]):
        return "late"
    if bool(early.iloc[0]):
        return "early"
    return "other"


def classify_persons(stays: pd.DataFrame, keys: Sequence[str], *, log: bool = True) -> pd.DataFrame:
    """One row per person key with ``work_time_class`` (one of :data:`CLASSES`) and ``morning``.

    Parameters
    ----------
    stays:
        One row per stay at the own workplace: the ``keys`` columns, ``arrival_min``,
        ``departure_min`` and ``terminal`` (see the module docstring). Censored stays must not be
        in the frame (the ``stays_from_*`` functions do not return them).
    keys:
        Columns identifying a person.
    log:
        Log the class counts (default). False for a caller that classifies a subset for its own count,
        so the run log keeps one "persons classified" line per real classification.

    Returns
    -------
    pd.DataFrame
        ``keys`` + ``work_time_class`` + ``morning`` (True when a stay has no arrival and a
        departure in :data:`MORNING_DEPARTURE`). A person without a stay is absent.
    """
    keys = list(keys)
    missing = [c for c in keys + list(_STAY_COLUMNS) if c not in stays.columns]
    if missing:
        raise KeyError(f"classify_persons: stays lack the column(s) {missing}")
    if stays.empty:
        return pd.DataFrame(columns=keys + ["work_time_class", "morning"])

    frame = _ordered_stays(stays, keys)
    arrival = _whole_minutes(frame["arrival_min"])
    departure = _whole_minutes(frame["departure_min"])
    late, early = _shift_masks(arrival, departure)
    morning = arrival.isna() & _within(departure, MORNING_DEPARTURE)
    evening_stay = _evening_mask(arrival, departure, frame["terminal"].astype(bool))
    # Only the person's LAST stay can be an evening day (the order of _ordered_stays, shared with last_stays).
    is_last = ~frame.duplicated(subset=keys, keep="last")
    flags = pd.DataFrame({
        "evening": evening_stay & is_last, "late": late, "early": early, "morning": morning,
    })
    for key in keys:
        flags[key] = frame[key].to_numpy()
    per_person = flags.groupby(keys, sort=True, dropna=False).any().reset_index()
    condition = [per_person[c].to_numpy() for c in SHIFT_CLASSES]
    per_person["work_time_class"] = np.select(condition, list(SHIFT_CLASSES), default="other")
    result = per_person[keys + ["work_time_class", "morning"]]
    if log:
        logger.info("[work_time_classes] %d persons classified: %s; morning flag %d",
                    len(result), result["work_time_class"].value_counts().to_dict(),
                    int(result["morning"].sum()))
    return result


def _numeric_minutes(values: pd.Series) -> pd.Series:
    """Minutes as float; a negative value (SrV missing code) is NaN."""
    numeric = pd.to_numeric(values, errors="coerce").astype(float)
    return numeric.where(numeric >= 0)


def _srv_valid_flag(values: pd.Series) -> pd.Series:
    """Decode ``E_WEG_GUELTIG`` to bool: WAHR/True/-1 True ("Ja"), FALSCH/False/0 False; else raise."""
    def text(value):
        if isinstance(value, (bool, np.bool_)):
            return "WAHR" if value else "FALSCH"
        if isinstance(value, (int, float, np.integer, np.floating)) and not pd.isna(value):
            return str(int(value)) if float(value) == int(value) else str(value)
        return str(value).strip().upper() if not pd.isna(value) else "<missing>"
    decoded = values.map(text)
    known = SRV_VALID_FLAG_VALUES + SRV_INVALID_FLAG_VALUES
    unknown = decoded[~decoded.isin(known)]
    if len(unknown):
        counts = unknown.value_counts().to_dict()
        raise ValueError(f"stays_from_srv: E_WEG_GUELTIG has unknown value(s) {counts}; expected "
                         f"one of {known} (SrV codebook: -1 Ja, 0 Nein; file: WAHR/FALSCH)")
    return decoded.isin(SRV_VALID_FLAG_VALUES)


def srv_trip_times_valid(trips: pd.DataFrame) -> pd.Series:
    """Bool per SrV trip: both ``E_BEGINN`` and ``E_ANKUNFT`` present and non-negative.

    The validity rule of the stay builder (see the module docstring); ``E_WEG_GUELTIG`` is not
    part of it.
    """
    missing = [c for c in ("E_BEGINN", "E_ANKUNFT") if c not in trips.columns]
    if missing:
        raise KeyError(f"srv_trip_times_valid: trips lack the column(s) {missing}")
    return _numeric_minutes(trips["E_BEGINN"]).notna() & _numeric_minutes(trips["E_ANKUNFT"]).notna()


def _rate(count: int, total: int) -> str:
    """``"x/N (p%)"`` for the fallback-transparency logs."""
    return f"{count}/{total} ({100.0 * count / total:.1f}%)" if total else f"{count}/0 (n/a)"


def _stays_frame(rows: list, keys: Sequence[str], extra: Sequence[str] = ()) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=list(keys) + list(_STAY_COLUMNS) + list(extra))


def stays_from_srv(trips: pd.DataFrame) -> pd.DataFrame:
    """Stays at the own workplace from SrV trips (keys ``HHNR``, ``PNR``).

    Columns read: ``HHNR, PNR, WNR, V_ZWECK, E_START_ZWECK, E_BEGINN, E_ANKUNFT, E_WEG_GUELTIG``
    and, when present, ``V_ZIEL_AGS`` / ``V_START_AGS`` for the workplace municipality.

    A valid trip (both clock times, :func:`srv_trip_times_valid`) with ``V_ZWECK == 1`` opens a
    stay at ``E_ANKUNFT``. The trip with the next ``WNR`` closes it at its ``E_BEGINN`` when it is
    valid and its ``E_START_ZWECK == 1``; when that trip is missing, invalid or starts elsewhere
    the stay is censored; when no later trip exists at all the stay is open and ``terminal``. A
    valid first trip (``WNR == 1``) with ``E_START_ZWECK == 1`` gives a stay without arrival ending
    at its ``E_BEGINN``. ``E_WEG_GUELTIG`` is decoded and counted, never used as a filter.

    Returns
    -------
    pd.DataFrame
        ``HHNR, PNR, arrival_min, departure_min, terminal, workplace_ags``; ``attrs`` carry
        ``n_trips``, ``n_trips_invalid_time`` (a missing or negative ``E_BEGINN`` /
        ``E_ANKUNFT``), the diagnostic ``n_trips_flag_false`` (``E_WEG_GUELTIG`` says "Nein") and
        ``n_trips_flag_false_with_times`` (of those, the trips with both clock times),
        ``n_first_trips_from_work`` and ``n_first_trips_from_work_invalid`` (a first trip from
        work without both times, so no morning stay is built), ``n_stays_considered`` (valid trips
        to work plus valid first trips from work) and ``n_censored``. ``workplace_ags`` keeps a
        missing municipality as an empty value (NaN), so a join on it does not drop the stay.
    """
    keys = ["HHNR", "PNR"]
    required = keys + ["WNR", "V_ZWECK", "E_START_ZWECK", "E_BEGINN", "E_ANKUNFT", "E_WEG_GUELTIG"]
    missing = [c for c in required if c not in trips.columns]
    if missing:
        raise KeyError(f"stays_from_srv: trips lack the column(s) {missing}")
    has_destination = "V_ZIEL_AGS" in trips.columns
    has_start = "V_START_AGS" in trips.columns
    if not (has_destination and has_start):
        logger.warning("[work_time_classes] SrV trips lack %s: the workplace municipality is "
                       "empty for the stays that need it",
                       [c for c, present in (("V_ZIEL_AGS", has_destination),
                                             ("V_START_AGS", has_start)) if not present])

    t = trips.copy()
    t["WNR"] = pd.to_numeric(t["WNR"], errors="raise").astype(int)
    flag_true = _srv_valid_flag(t["E_WEG_GUELTIG"])
    t["starts_work"] = pd.to_numeric(t["E_START_ZWECK"], errors="coerce") == SRV_WORK_CODE
    t["to_work"] = pd.to_numeric(t["V_ZWECK"], errors="coerce") == SRV_WORK_CODE
    t["dep"] = _numeric_minutes(t["E_BEGINN"])
    t["arr"] = _numeric_minutes(t["E_ANKUNFT"])
    t["valid"] = srv_trip_times_valid(t)
    n_trips_invalid_time = int((~t["valid"]).sum())
    n_flag_false = int((~flag_true).sum())
    n_flag_false_with_times = int((~flag_true & t["valid"]).sum())
    t["dest_ags"] = t["V_ZIEL_AGS"] if has_destination else np.nan
    t["start_ags"] = t["V_START_AGS"] if has_start else np.nan
    t = t.sort_values(keys + ["WNR"], kind="stable").reset_index(drop=True)
    last_wnr = t.groupby(keys, dropna=False)["WNR"].transform("max")

    following = t[keys + ["WNR", "valid", "starts_work", "dep"]].copy()
    following["WNR"] = following["WNR"] - 1
    following = following.rename(columns={"valid": "valid_next", "starts_work": "starts_work_next",
                                          "dep": "dep_next"})
    following["has_next"] = True
    joined = t.merge(following, on=keys + ["WNR"], how="left")
    joined["has_next"] = joined["has_next"].fillna(False).astype(bool)
    joined["last_wnr"] = last_wnr.to_numpy()

    n_censored = 0
    rows = []
    openers = joined[joined["valid"] & joined["to_work"]]
    first_from_work = joined["starts_work"] & (joined["WNR"] == 1)
    n_first_from_work = int(first_from_work.sum())
    n_first_invalid = int((first_from_work & ~joined["valid"]).sum())
    n_considered = len(openers) + int((first_from_work & joined["valid"]).sum())
    # Stays opened by an arrival at the own workplace.
    for r in openers.itertuples(index=False):
        record = r._asdict()
        if record["has_next"]:
            if not (record["valid_next"] and record["starts_work_next"]):
                n_censored += 1
                continue
            departure, terminal = record["dep_next"], False
        elif record["last_wnr"] > record["WNR"]:
            n_censored += 1
            continue
        else:
            departure, terminal = np.nan, True
        rows.append([record["HHNR"], record["PNR"], record["arr"], departure, terminal,
                     record["dest_ags"]])
    # Stays that were already running when the day began (first trip leaves the workplace).
    for r in joined[joined["valid"] & first_from_work].itertuples(index=False):
        rows.append([r.HHNR, r.PNR, np.nan, r.dep, False, r.start_ags])

    out = _stays_frame(rows, keys, extra=["workplace_ags"])
    out["terminal"] = out["terminal"].astype(bool)
    out.attrs.update(n_censored=n_censored, n_trips=len(t), n_trips_invalid_time=n_trips_invalid_time,
                     n_trips_flag_false=n_flag_false, n_trips_flag_false_with_times=n_flag_false_with_times,
                     n_first_trips_from_work=n_first_from_work,
                     n_first_trips_from_work_invalid=n_first_invalid,
                     n_stays_considered=n_considered)
    logger.info("[work_time_classes] SrV stays: %d returned of %d considered; censored (broken "
                "sequence) %s; trips without both clock times %s; first trips from work without "
                "both clock times %s", len(out), n_considered, _rate(n_censored, n_considered),
                _rate(n_trips_invalid_time, len(t)), _rate(n_first_invalid, n_first_from_work))
    logger.info("[work_time_classes] SrV E_WEG_GUELTIG diagnostic (not a filter): flag Nein %s; of "
                "them with both clock times and used by the stay rules %s",
                _rate(n_flag_false, len(t)), _rate(n_flag_false_with_times, n_flag_false))
    return out


def _mid_clock_minutes(hours: pd.Series, minutes: pd.Series) -> pd.Series:
    """Minutes after midnight from MiD hour and minute; codes outside the clock range are NaN."""
    hours = pd.to_numeric(hours, errors="coerce").astype(float)
    minutes = pd.to_numeric(minutes, errors="coerce").astype(float)
    valid = hours.between(0, 23) & minutes.between(0, 59)
    return (hours * 60.0 + minutes).where(valid)


def mid_next_day_flags(codes: pd.Series) -> pd.Series:
    """1 where MiD ``W_FOLGETAG`` says the arrival is on the following day, 0 for 0 and 701, NaN where the value
    is missing; any other value raises (the next day is never guessed)."""
    numeric = pd.to_numeric(codes, errors="coerce")
    unknown = codes[numeric.notna() & ~numeric.isin(MID_NEXT_DAY_KNOWN_CODES)
                    | (numeric.isna() & codes.notna())]
    if len(unknown):
        raise ValueError(f"W_FOLGETAG has unknown value(s) {unknown.astype(str).value_counts().to_dict()}; expected "
                         f"one of {MID_NEXT_DAY_KNOWN_CODES}. The next day is never guessed from clock times.")
    return (numeric == MID_NEXT_DAY_CODE).astype(float).where(numeric.notna())


def mid_next_day_offsets(next_day: pd.Series, departure_clock: pd.Series, arrival_clock: pd.Series,
                         person_keys: list, *, day_length: float,
                         duration: pd.Series | None = None) -> tuple[pd.Series, pd.Series]:
    """Day offsets (0 or 1) of the departure and the arrival clock of every MiD leg, from ``W_FOLGETAG`` alone.

    The ONE rule (module docstring) for the PopulationSim seed (:func:`stays_from_mid_legs`) and the trip build's
    coded-time imputation (``braunschweig.popsim.time_imputation.plan_chain_imputation``). The rows must be sorted
    by person and diary order; ``person_keys`` are Series (or arrays) aligned with them.

    Parameters
    ----------
    next_day:
        :func:`mid_next_day_flags` (1 / 0; NaN counts as 0 here, the callers refuse a missing flag where it
        matters).
    departure_clock, arrival_clock:
        Clock times (``day_length`` units after midnight), NaN where unreadable.
    day_length:
        1440 for minutes, 86400 for seconds.
    duration:
        Own leg duration in the same unit; decides the departure day of a flagged leg whose arrival clock is
        unreadable (it departs on the following day when departure + duration stays before midnight). Without it,
        or without a usable value, that departure day is NaN.

    Returns
    -------
    tuple[pd.Series, pd.Series]
        Departure and arrival day offsets aligned with the input (float; NaN where undetermined).
    """
    flag = next_day.fillna(0).astype(int)
    crossed_incl = flag.groupby(person_keys, dropna=False).cummax()
    crossed_before = crossed_incl.groupby(person_keys, dropna=False).shift(1).fillna(0).astype(int)
    arrival_day = crossed_incl.astype(float)
    departure_day = crossed_before.astype(float)
    own = (flag == 1) & (crossed_before == 0)
    both = departure_clock.notna() & arrival_clock.notna()
    departure_day = departure_day.mask(own & both, (departure_clock <= arrival_clock).astype(float))
    only_departure = departure_clock.notna() & arrival_clock.isna()
    if duration is not None:
        ends_before_midnight = (departure_clock + duration < day_length).astype(float).where(duration.notna())
        departure_day = departure_day.mask(own & only_departure, ends_before_midnight)
    else:
        departure_day = departure_day.mask(own & only_departure, np.nan)
    return departure_day, arrival_day


#: Outcomes of :func:`stay_outcomes`.
STAY_INVALID_TIME = "invalid_time"
STAY_CENSORED = "censored"
STAY_CLOSED = "closed"
STAY_OPEN = "open"


def stay_outcomes(opener_readable, followed_by_dropped_leg, has_closer, closer_readable, *,
                  opener_time_imputed, closer_time_imputed) -> np.ndarray:
    """What becomes of the stay each leg to the own workplace opens: the ONE rule of both stay readers.

    :func:`stays_from_mid_legs` (the seed) and :func:`stays_from_trip_table` (the reporting day) call this
    with their own columns, so one diary gets one answer in both (ADR-0219 decision 2). A leg is READABLE
    only with both its clock times (departure and arrival; the SrV two-clock rule,
    :func:`srv_trip_times_valid`) and only when they were not imputed (:data:`TIME_IMPUTED`: the trip build
    filled them in for a leg the seed reads as unreadable; ADR-0219, "Known limit (imputed times)"). Checked in
    this order, per opening leg:

    1. the opening leg is not readable: :data:`STAY_INVALID_TIME` (no stay);
    2. its immediate raw successor was dropped by the trip build (:data:`FOLLOWED_BY_DROPPED_LEG`):
       :data:`STAY_CENSORED`;
    3. no closing leg (the opening leg is the person's last kept leg, or only a synthetic return follows
       it in the trip table): :data:`STAY_OPEN` (the stay is ``terminal``);
    4. the closing leg is readable: :data:`STAY_CLOSED` at its departure; else :data:`STAY_CENSORED` (a
       readable departure of a leg without a readable arrival is no observed end of the stay).

    Parameters are bool arrays of one length (one entry per opening leg); ``closer_readable`` and
    ``closer_time_imputed`` are ignored where ``has_closer`` is False. ``opener_time_imputed`` /
    ``closer_time_imputed`` make a leg with both times unreadable (the :data:`TIME_IMPUTED` column of both
    readers). Returns an object array of the four outcome constants.
    """
    opener_readable = (np.asarray(opener_readable, dtype=bool)
                       & ~np.asarray(opener_time_imputed, dtype=bool))
    followed = np.asarray(followed_by_dropped_leg, dtype=bool)
    has_closer = np.asarray(has_closer, dtype=bool)
    closer_readable = (np.asarray(closer_readable, dtype=bool)
                       & ~np.asarray(closer_time_imputed, dtype=bool))
    return np.select([~opener_readable, followed, ~has_closer, closer_readable],
                     [STAY_INVALID_TIME, STAY_CENSORED, STAY_OPEN, STAY_CLOSED],
                     default=STAY_CENSORED).astype(object)


def stays_from_mid_legs(legs: pd.DataFrame, *, household_col: str = "H_ID",
                        person_col: str = "P_ID", log: bool = True,
                        mid_day_placement: str | None = None) -> pd.DataFrame:
    """Stays at the own workplace from MiD legs (see the module docstring for the contract).

    ``legs`` carries ``W_ID, W_ZWECK, W_SZS, W_SZM, W_AZS, W_AZM, W_FOLGETAG``, the bool
    column :data:`FOLLOWED_BY_DROPPED_LEG` of ``braunschweig.popsim.trips.mark_dropped_followers`` and the bool
    column :data:`TIME_IMPUTED` of ``braunschweig.popsim.trips.mark_time_imputed_legs`` (a marked leg counts as
    unreadable: the trip build imputes a time of it). A leg with
    ``W_ZWECK == 1`` opens a stay at its arrival (plus 1440 once the person's legs up to and
    including it have arrived on the following day; never 2880); the person's next kept leg closes it at its
    departure; with no next leg the stay is open and ``terminal``. A stay whose opening leg is
    ``followed_by_dropped_leg`` (its immediate raw successor was dropped by the trip build) is
    censored, whether or not a later kept leg exists.

    Clock validity mirrors the SrV two-clock rule (:func:`srv_trip_times_valid`): a leg is
    readable only when BOTH its start and its arrival time are real clock values (hour 0-23,
    minute 0-59; the codeplan codes 99 "keine Angabe" and 701 "bei rbW nicht erhoben" of
    ``W_SZS, W_SZM, W_AZS, W_AZM`` and anything else outside the range are not). A work leg that
    is not readable opens no stay (``n_invalid_times``). A stay whose closing leg is not
    readable is censored: neither open nor closed (``n_censored``).

    ``log`` (default True) logs the stay counts; False for a caller that reads a subset for its own count.

    ``mid_day_placement`` is the trip build's day placement (config key
    ``braunschweig.population.popsim.mid_day_placement``; ``None`` = ``next_day_flag``; ADR-0220). With
    ``next_day_flag`` the placed clocks of a person with every time readable are repaired by the trip build's own
    function (``braunschweig.popsim.mid_day_placement.repair_placed_trip_times``: the same-day swap, corroborated by
    the own duration in ``mid_day_placement.OWN_DURATION_SECONDS_COLUMN`` when the legs carry it, and the overlap
    cut), so a repaired time gives the same stay on both sides; every stay of a person it calls inconsistent (the trip
    build replaces that chain) is censored and counted (``attrs["n_censored_day_placement"]``, part of
    ``n_censored``). ``clock_order`` keeps the placed clocks unrepaired (the seed before ADR-0220).

    Returns
    -------
    pd.DataFrame
        ``household_col, person_col, arrival_min, departure_min, terminal``; ``attrs`` carry
        ``n_censored``, ``n_invalid_times`` and ``n_stays_considered`` (legs to the workplace).
        An unknown ``W_FOLGETAG`` value (not 0, 1, 701; missing included) raises, and so does a
        ``followed_by_dropped_leg`` or ``time_imputed`` that is not complete bool or 0/1.
    """
    keys = [household_col, person_col]
    required = keys + ["W_ID", "W_ZWECK", "W_SZS", "W_SZM", "W_AZS", "W_AZM", "W_FOLGETAG",
                       FOLLOWED_BY_DROPPED_LEG, TIME_IMPUTED]
    missing = [c for c in required if c not in legs.columns]
    if missing:
        raise KeyError(f"stays_from_mid_legs: legs lack the column(s) {missing}; W_FOLGETAG is "
                       "never guessed from clock times, followed_by_dropped_leg comes from "
                       "braunschweig.popsim.trips.mark_dropped_followers and time_imputed from "
                       "braunschweig.popsim.trips.mark_time_imputed_legs")
    t = legs.sort_values(keys + ["W_ID"], kind="stable").reset_index(drop=True)
    t["followed_by_dropped_leg"] = _dropped_successor_flags(t, caller="stays_from_mid_legs")
    t["rewritten"] = _require_complete_bool(t, TIME_IMPUTED, caller="stays_from_mid_legs")
    folgetag = pd.to_numeric(t["W_FOLGETAG"], errors="coerce")
    unknown = t["W_FOLGETAG"][~folgetag.isin(MID_NEXT_DAY_KNOWN_CODES)]
    if len(unknown):
        raise ValueError(
            f"stays_from_mid_legs: W_FOLGETAG has unknown value(s) "
            f"{unknown.astype(str).value_counts().to_dict()} (missing included); expected one of "
            f"{MID_NEXT_DAY_KNOWN_CODES}. The next day is never guessed from clock times.")
    # The day of every clock from W_FOLGETAG alone (the rule shared with the trip build's imputation).
    departure_clock = _mid_clock_minutes(t["W_SZS"], t["W_SZM"])
    arrival_clock = _mid_clock_minutes(t["W_AZS"], t["W_AZM"])
    departure_day, arrival_day = mid_next_day_offsets(
        mid_next_day_flags(t["W_FOLGETAG"]), departure_clock, arrival_clock, [t[k] for k in keys],
        day_length=_MINUTES_PER_DAY)
    t["arrival"] = arrival_clock + _MINUTES_PER_DAY * arrival_day
    t["departure"] = departure_clock + _MINUTES_PER_DAY * departure_day
    t["day_placement_inconsistent"] = _repair_like_the_trip_build(t, keys, mid_day_placement)
    t["leg_readable"] = t["arrival"].notna() & t["departure"].notna()
    group = t.groupby(keys, dropna=False)
    t["next_departure"] = group["departure"].shift(-1)
    t["next_readable"] = group["leg_readable"].shift(-1)
    t["has_next"] = group["W_ID"].shift(-1).notna()
    t["next_rewritten"] = group["rewritten"].shift(-1).fillna(False).astype(bool)

    rows = []
    to_work = pd.to_numeric(t["W_ZWECK"], errors="coerce") == MID_WORK_CODE
    n_considered = int(to_work.sum())
    openers = t[to_work].copy()
    # The rule shared with stays_from_trip_table (stay_outcomes). A stay of a person the day placement calls
    # inconsistent is censored like one whose closing leg was dropped: the trip build replaces that chain.
    openers["outcome"] = stay_outcomes(
        openers["leg_readable"], openers["followed_by_dropped_leg"] | openers["day_placement_inconsistent"],
        openers["has_next"],
        openers["next_readable"].fillna(False).astype(bool),
        opener_time_imputed=openers["rewritten"], closer_time_imputed=openers["next_rewritten"])
    n_invalid = int((openers["outcome"] == STAY_INVALID_TIME).sum())
    n_censored = int((openers["outcome"] == STAY_CENSORED).sum())
    n_censored_day_placement = int(((openers["outcome"] == STAY_CENSORED)
                                    & openers["day_placement_inconsistent"]).sum())
    for r in openers[openers["outcome"].isin([STAY_CLOSED, STAY_OPEN])].itertuples(index=False):
        closed = r.outcome == STAY_CLOSED
        rows.append([getattr(r, household_col), getattr(r, person_col), r.arrival,
                     r.next_departure if closed else np.nan, not closed])
    out = _stays_frame(rows, keys)
    out["terminal"] = out["terminal"].astype(bool)
    out.attrs["n_censored"] = n_censored
    out.attrs["n_censored_day_placement"] = n_censored_day_placement
    out.attrs["n_invalid_times"] = n_invalid
    out.attrs["n_stays_considered"] = n_considered
    if log:
        logger.info("[work_time_classes] MiD stays: %d returned of %d considered; censored (a dropped "
                    "closing leg, an unreadable closing leg or inconsistent placed times) %s, of which inconsistent "
                    "placed times %s; dropped for an invalid time %s", len(out), n_considered,
                    _rate(n_censored, n_considered), _rate(n_censored_day_placement, n_considered),
                    _rate(n_invalid, n_considered))
    return out


def _repair_like_the_trip_build(t: pd.DataFrame, keys: list, mid_day_placement: str | None) -> np.ndarray:
    """Repair the placed ``departure`` / ``arrival`` minutes of ``t`` (sorted by person and ``W_ID``) in place with
    the trip build's function, under ``next_day_flag``; return the per-leg inconsistency mark (all False under
    ``clock_order``). The repair works in seconds; minutes convert exactly."""
    from braunschweig.popsim.mid_day_placement import (
        MODE_NEXT_DAY_FLAG, OWN_DURATION_SECONDS_COLUMN, repair_placed_trip_times, resolve_mid_day_placement,
    )
    if resolve_mid_day_placement(mid_day_placement) != MODE_NEXT_DAY_FLAG or t.empty:
        return np.zeros(len(t), dtype=bool)
    position = t.groupby(keys, dropna=False, sort=False).cumcount().to_numpy()
    size = t.groupby(keys, dropna=False, sort=False)["W_ID"].transform("size").to_numpy()
    repair = repair_placed_trip_times(pd.DataFrame({
        "departure_time": t["departure"].to_numpy(dtype=float) * 60.0,
        "arrival_time": t["arrival"].to_numpy(dtype=float) * 60.0,
        "is_first_trip": position == 0, "is_last_trip": position == size - 1}),
        own_duration_s=(t[OWN_DURATION_SECONDS_COLUMN].to_numpy(dtype=float)
                        if OWN_DURATION_SECONDS_COLUMN in t.columns else None))
    t["departure"] = repair.times["departure_time"].to_numpy() / 60.0
    t["arrival"] = repair.times["arrival_time"].to_numpy() / 60.0
    return repair.inconsistent


def _require_complete_bool(trips: pd.DataFrame, column: str,
                           caller: str = "stays_from_trip_table") -> pd.Series:
    """The column as bool; only real bool values or 0/1 pass, anything else raises."""
    if column not in trips.columns:
        raise KeyError(f"{caller}: trips lack the column '{column}'")
    values = trips[column]
    if values.isna().any():
        raise ValueError(
            f"{caller}: column '{column}' has {int(values.isna().sum())} missing "
            "value(s); a missing flag is never read as False (it would turn an invented "
            "departure into an observed one)")

    def is_flag(value):
        if isinstance(value, (bool, np.bool_)):
            return True
        return isinstance(value, (int, float, np.integer, np.floating)) and value in (0, 1)

    bad = values[~values.map(is_flag)]
    if len(bad):
        raise ValueError(
            f"{caller}: column '{column}' has non-boolean value(s) "
            f"{bad.astype(str).value_counts().to_dict()}; only bool or 0/1 are accepted "
            "(the string 'False' would read as True)")
    return values.astype(bool)


def _dropped_successor_flags(frame: pd.DataFrame, *, caller: str) -> pd.Series:
    """The :data:`FOLLOWED_BY_DROPPED_LEG` column of MiD legs or trips as complete bool (else raise).

    Step 2 of :func:`stay_outcomes`, the rule both stay builders apply: a stay opened by a leg or trip
    with the flag has lost its closing leg to the trip build, so the next kept leg is not its end and
    the end of the day (or a synthetic return) is not an observation (ADR-0219 decision 2). It is censored.
    """
    return _require_complete_bool(frame, FOLLOWED_BY_DROPPED_LEG, caller=caller)


#: Causes of :func:`unclassified_stay_causes`.
CAUSE_CENSORED_STAY = "censored_stay"
CAUSE_UNREADABLE_TIME = "unreadable_time"


def unclassified_stay_causes(trips: pd.DataFrame, classes: pd.DataFrame, *, prepared: tuple | None = None) -> pd.Series:
    """Why a person with a trip to the own workplace has no class: one entry per such person absent from ``classes``.

    :func:`stays_from_trip_table` returns a stay for every trip to the own workplace that has readable times and is
    not censored, so every such trip of an unclassified person was censored or had an unreadable time. Each trip
    takes the outcome the builder gave it (:func:`stay_outcomes`, read from the same prepared table): an
    unreadable opening trip is an unreadable time, even with the flag; :data:`FOLLOWED_BY_DROPPED_LEG` or an
    unreadable closing trip is a censored stay. So a trip lands in the same bucket as in ``n_invalid_times`` /
    ``n_censored`` of :func:`stays_from_trip_table`. :data:`CAUSE_CENSORED_STAY` when at least one trip of the person
    is censored, else :data:`CAUSE_UNREADABLE_TIME`. Callers count the two causes apart (fallback
    transparency).

    Parameters
    ----------
    trips:
        The trip table :func:`stays_from_trip_table` read (the same required columns).
    classes:
        :func:`classify_persons` on those stays (``person_id``).
    prepared:
        :func:`prepare_trip_table` of ``trips``, when the caller already has it (the one it passed to
        :func:`stays_from_trip_table`): the table is then copied and sorted once for both.

    Returns
    -------
    pd.Series
        Cause per person, index ``person_id``, sorted.
    """
    openers = _prepared_trip_table(trips, prepared, caller="unclassified_stay_causes")[1]
    frame = pd.DataFrame({"person_id": openers["person_id"].to_numpy(),
                          "censored": (openers["outcome"] == STAY_CENSORED).to_numpy()})
    per_person = frame.groupby("person_id", sort=True)["censored"].any()
    per_person = per_person[~per_person.index.isin(set(classes["person_id"]))]
    return pd.Series(np.where(per_person.to_numpy(dtype=bool), CAUSE_CENSORED_STAY, CAUSE_UNREADABLE_TIME),
                     index=per_person.index, name="cause", dtype=object)


def prepare_trip_table(trips: pd.DataFrame, *, caller: str = "prepare_trip_table") -> tuple:
    """``(table, openers)`` of a trip table: the sorted table with the readers' ``tt_*`` columns, and its trips
    to the own workplace with their ``outcome`` (:func:`stay_outcomes`; a trip with :data:`TIME_IMPUTED` counts as
    unreadable).

    The one preparation behind :func:`stays_from_trip_table` and :func:`unclassified_stay_causes`, so the
    cause of an unclassified person is read from the outcome the builder itself used. A trip is readable
    with both ``departure_time`` and ``arrival_time``; the closing trip of a stay is the person's next
    trip unless that is a synthetic closure (a synthetic return is not an observation).

    A caller that needs both the stays and the causes prepares once and passes the result to both as
    ``prepared`` (one copy and one sort of the trip table instead of two); each function prepares for
    itself without it. ``caller`` names the function in the error messages.
    """
    key = "person_id"
    required = [key, "trip_index", "departure_time", "arrival_time"]
    missing = [c for c in required if c not in trips.columns]
    if missing:
        raise KeyError(f"{caller}: trips lack the column(s) {missing}")
    t = trips.copy()
    t["tt_own"] = _require_complete_bool(t, "to_own_workplace", caller=caller)
    t["tt_closure"] = _require_complete_bool(t, "is_synthetic_closure", caller=caller)
    t["tt_dropped_next"] = _dropped_successor_flags(t, caller=caller)
    t["tt_imputed"] = _require_complete_bool(t, TIME_IMPUTED, caller=caller)
    t["tt_morning"] = (_require_complete_bool(t, "is_morning_return", caller=caller)
                     if "is_morning_return" in t.columns else False)
    t = t.sort_values([key, "trip_index"], kind="stable").reset_index(drop=True)
    t["tt_arr"] = pd.to_numeric(t["arrival_time"], errors="coerce") / 60.0
    t["tt_dep"] = pd.to_numeric(t["departure_time"], errors="coerce") / 60.0
    t["tt_readable"] = t["tt_arr"].notna() & t["tt_dep"].notna()
    group = t.groupby(key, dropna=False)
    t["tt_has_next"] = group[key].shift(-1).notna()
    t["tt_next_dep"] = group["tt_dep"].shift(-1)
    t["tt_next_readable"] = group["tt_readable"].shift(-1).fillna(False).astype(bool)
    t["tt_next_closure"] = group["tt_closure"].shift(-1).fillna(False).astype(bool)
    t["tt_next_imputed"] = group["tt_imputed"].shift(-1).fillna(False).astype(bool)
    t["tt_first"] = ~t.duplicated(subset=[key], keep="first")
    openers = t[t["tt_own"]].copy()
    openers["outcome"] = stay_outcomes(
        openers["tt_readable"], openers["tt_dropped_next"], openers["tt_has_next"] & ~openers["tt_next_closure"],
        openers["tt_next_readable"], opener_time_imputed=openers["tt_imputed"],
        closer_time_imputed=openers["tt_next_imputed"])
    return t, openers


def _prepared_trip_table(trips: pd.DataFrame, prepared: tuple | None, *, caller: str) -> tuple:
    """``prepared`` when given (checked to have the rows of ``trips``), else :func:`prepare_trip_table` of ``trips``."""
    if prepared is None:
        return prepare_trip_table(trips, caller=caller)
    table, openers = prepared
    if len(table) != len(trips):
        raise ValueError(f"{caller}: the prepared table has {len(table)} rows but the trip table {len(trips)}; it "
                         "was prepared from another trip table")
    return table, openers


def stays_from_trip_table(trips: pd.DataFrame, *, prepared: tuple | None = None, log: bool = True) -> pd.DataFrame:
    """Stays at the own workplace from the ``synthesis.population.trips`` contract.

    Needs ``person_id, trip_index, departure_time, arrival_time`` (seconds) and the bool columns
    ``to_own_workplace``, ``is_synthetic_closure``, :data:`FOLLOWED_BY_DROPPED_LEG` and
    :data:`TIME_IMPUTED` (all written by the trip build); ``is_morning_return`` is optional (a table without the column has
    none). A trip with ``to_own_workplace`` opens a stay, decided by :func:`stay_outcomes`, the rule
    of :func:`stays_from_mid_legs`: a trip without both times opens none; a trip with
    :data:`FOLLOWED_BY_DROPPED_LEG` censors it; otherwise the person's next trip closes it at its
    departure when it has both times and censors it when it does not, unless that trip is a
    synthetic closure, which leaves the stay open (and ``terminal``). A missing value in a flag
    column raises. A person's first trip that is a morning return gives a stay without arrival
    ending at the trip's departure.

    A trip with :data:`TIME_IMPUTED` counts as a trip without its times (its times are finite but not
    reported; the seed cannot read the same leg), so an imputed opening trip opens no stay, an imputed
    closing trip censors it and an imputed morning return gives none (ADR-0219, "Known limit (imputed
    times)"); :func:`imputed_time_class_effect` counts the persons whose class this changes.

    ``prepared``: :func:`prepare_trip_table` of ``trips``, when the caller shares it with
    :func:`unclassified_stay_causes`; the result is the same with and without it. ``log`` (default True) logs the
    stay counts; False for a caller that reads a subset for its own count.

    Returns
    -------
    pd.DataFrame
        ``person_id, arrival_min, departure_min, terminal``; ``attrs`` carry ``n_censored`` (stays
        whose opening trip is :data:`FOLLOWED_BY_DROPPED_LEG` or whose closing trip lacks a time),
        ``n_invalid_times`` (opening trips and morning returns without their times),
        ``n_stays_considered`` (trips to the own workplace plus morning-return first trips) and
        ``n_morning_returns_not_first`` (``is_morning_return`` on a non-first trip: not a stay,
        counted).
    """
    key = "person_id"
    t, openers = _prepared_trip_table(trips, prepared, caller="stays_from_trip_table")
    n_invalid = int((openers["outcome"] == STAY_INVALID_TIME).sum())
    n_censored = int((openers["outcome"] == STAY_CENSORED).sum())
    n_not_first = int((t["tt_morning"] & ~t["tt_first"]).sum())
    n_considered = int(t["tt_own"].sum() + (t["tt_morning"] & t["tt_first"]).sum())
    rows = []
    for r in openers[openers["outcome"].isin([STAY_CLOSED, STAY_OPEN])].itertuples(index=False):
        closed = r.outcome == STAY_CLOSED
        rows.append([getattr(r, key), r.tt_arr, r.tt_next_dep if closed else np.nan, not closed])
    for r in t[t["tt_first"] & t["tt_morning"]].itertuples(index=False):
        if pd.isna(r.tt_dep) or r.tt_imputed:
            n_invalid += 1
            continue
        rows.append([getattr(r, key), np.nan, r.tt_dep, False])
    out = _stays_frame(rows, [key])
    out["terminal"] = out["terminal"].astype(bool)
    out.attrs["n_censored"] = n_censored
    out.attrs["n_invalid_times"] = n_invalid
    out.attrs["n_stays_considered"] = n_considered
    out.attrs["n_morning_returns_not_first"] = n_not_first
    if log:
        logger.info("[work_time_classes] trip-table stays: %d returned of %d considered; censored (a "
                    "dropped or an unreadable closing leg) %s; dropped for an invalid time %s; "
                    "is_morning_return on a non-first trip (not a stay) %d", len(out), n_considered,
                    _rate(n_censored, n_considered), _rate(n_invalid, n_considered), n_not_first)
    return out


def imputed_time_class_effect(trips: pd.DataFrame) -> dict:
    """How many persons the rule "an imputed time is unreadable" (:data:`TIME_IMPUTED`) gives another class.

    For the callers' fallback-transparency log: classifies the persons with at least one imputed trip twice, by the
    rule and with their imputed times read as observations, and compares. Returns ``persons_with_imputed_time``
    (persons with an imputed trip), ``became_unreadable`` (classified when the imputed times are read, any class
    ``other`` included, without a class by the rule: such a person counts as ``other``), ``lost_shift_class`` (the
    part of ``became_unreadable`` whose class as read is early, late or evening: only these lose a class, since a
    person read as ``other`` stays ``other``), ``class_changed`` (a class both ways, a different one) and
    ``became_classified`` (the reverse of ``became_unreadable``; the rule only removes stays, so a value above 0
    means the rule is broken). Only the persons with an imputed trip are prepared again, not the whole table, and
    without logging the stays and classes of that subset (their denominators are not the caller's).
    """
    imputed = _require_complete_bool(trips, TIME_IMPUTED, caller="imputed_time_class_effect")
    persons = pd.unique(trips.loc[imputed.to_numpy(), "person_id"])
    counts = {"persons_with_imputed_time": int(len(persons)), "became_unreadable": 0, "lost_shift_class": 0,
              "class_changed": 0, "became_classified": 0}
    if not len(persons):
        return counts
    subset = trips[trips["person_id"].isin(set(persons))]
    by_rule = classify_persons(stays_from_trip_table(subset, log=False), ["person_id"], log=False)
    as_observed = classify_persons(stays_from_trip_table(subset.assign(**{TIME_IMPUTED: False}), log=False),
                                   ["person_id"], log=False)
    joined = (pd.DataFrame({"person_id": persons})
              .merge(by_rule[["person_id", "work_time_class"]].rename(columns={"work_time_class": "by_rule"}),
                     on="person_id", how="left")
              .merge(as_observed[["person_id", "work_time_class"]].rename(columns={"work_time_class": "as_observed"}),
                     on="person_id", how="left"))
    rule, observed = joined["by_rule"], joined["as_observed"]
    counts["became_unreadable"] = int((rule.isna() & observed.notna()).sum())
    counts["lost_shift_class"] = int((rule.isna() & observed.isin(SHIFT_CLASSES)).sum())
    counts["became_classified"] = int((rule.notna() & observed.isna()).sum())
    counts["class_changed"] = int((rule.notna() & observed.notna() & (rule != observed)).sum())
    return counts


def log_imputed_time_class_effect(trips: pd.DataFrame, *, log_tag: str) -> dict:
    """:func:`imputed_time_class_effect` of ``trips``, logged under the caller's tag as rates of the persons with an
    imputed trip; raises when the rule gave a class to a person it can only take one from (a broken rule)."""
    counts = imputed_time_class_effect(trips)
    n = counts["persons_with_imputed_time"]
    logger.info("%s imputed trip times (time_imputed) read as unreadable: %d persons with an imputed trip; their "
                "class changed for %s; they lost an early, late or evening class (counted as other) for %s; "
                "without a class by the rule but with one as read, other included: %s", log_tag, n,
                _rate(counts["class_changed"], n), _rate(counts["lost_shift_class"], n),
                _rate(counts["became_unreadable"], n))
    if counts["became_classified"]:
        raise AssertionError("%s %d persons gained a work-time class by reading imputed times as unreadable; the "
                             "rule only removes stays" % (log_tag, counts["became_classified"]))
    return counts
