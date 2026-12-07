"""SrV 2023 work-time class tables and the distribution of morning departures (issue #709, shift days).

Writes four small aggregate tables into ``--out-dir`` (committed copies:
``eqasim-data/data/braunschweig/srv/``):

    srv2023_work_time_class_by_home_kreis.csv       class shares per home district + region row
    srv2023_work_time_class_by_destination.csv      class shares per work-destination unit
    srv2023_work_time_class_wolfsburg_inputs.csv    inputs for the unsurveyed Wolfsburg residents
    srv2023_morning_departure_from_workplace.csv    departures of morning starts at the workplace

The class of a person's day (``evening``, ``late``, ``early``, ``other``) and the ``morning`` flag
come from :mod:`braunschweig.calibration.work_time_classes`; persons come from
:func:`braunschweig.calibration.srv_school_weight.read_srv_persons` with the school-degree corrected
weight; the person universe of the district work control from
:mod:`braunschweig.calibration.srv_participation_universe`. This script owns the raw I/O, the three
population bases, the tables and their comment headers.

Three bases, one per question (each table header names its own)
---------------------------------------------------------------
1. ``by_home_kreis``: the persons the district work control counts as having a work trip: aged
   14 and over (``kreis_attribute_control.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS``), at home or mobile on
   the reporting day, readable employment status, and at least one trip with ``E_ZWECK_9`` 1 or 2
   (own workplace or other business trip). Early, late and evening need a stay at the own workplace;
   a person of the base without one is ``other``.
2. ``by_destination``: the same persons, located by ``V_ZIEL_AGS`` of the first trip to the own
   workplace (``V_ZWECK`` 1). Business-only days (no trip to the own workplace), workplaces outside
   the eight districts and workplaces without a municipality (``V_ZIEL_AGS`` -8) are rows of their own.
3. ``morning_departure_from_workplace``: every respondent with a valid weight whose FIRST reported
   trip has both clock times, starts at the own workplace (``E_START_ZWECK`` 1) and departs 05:00 to 07:30.

The night balance of the destination table (``n_evening_terminal`` / ``w_evening_terminal``) counts
TERMINAL evening stays only: an arrival in the evening window that ends the reported day at the
workplace. An evening stay closed by a readable departure after midnight is class ``evening`` in the
class shares, but not a terminal evening arrival: the balance sets the evening starts against the
morning starts (the night return of ``braunschweig.synthesis.shift_days.night_return``, which moves
only the open evening days), and a day that already ends with the return home is not one of them.

Codes (SrV codebook ``SrV2023_Datenkodierung_SciUse.xlsx``, sheet ``Tabelle1``): ``V_ZWECK`` 1 "Eigener
Arbeitsplatz", 2 "Anderer Dienstort/-weg"; ``E_START_ZWECK`` (purpose of the preceding trip) 1
"Eigener Arbeitsplatz"; ``E_ZWECK_9`` 1 "Eigener Arbeitsplatz", 2 "Anderer Dienstort/-weg";
``V_ZIEL_AGS`` / ``V_START_AGS`` text field with -8 "Nicht erhoben"; ``E_WEG_GUELTIG`` -1 Ja / 0 Nein
(file: WAHR / FALSCH).

Usage (eqasim env; point --raw at the local SrV raw folder):
    python scripts/extract_srv_work_time_classes.py --raw <srv2023_raw dir> --out-dir <dir>

Provenance: each header names the text sha256 of this script and of the modules it uses and the
sha256 of every SrV input file and of the factor table, never a commit (a table cannot name the
commit that adds its builder).

Fallback transparency: every exclusion is a counted rate in the log and the header; the rate of
censored stays (a broken trip sequence, see ``work_time_classes``) raises above
``--max-censored-rate``, and the rate of base-1 persons with a trip to the own workplace but no stay
(class ``other`` for want of a stay; by reason: censored, no valid opening trip) raises above
``--max-no-stay-rate``. A trip is valid for the stay rules when both clock times are present;
``E_WEG_GUELTIG`` is a counted diagnostic only (see ``work_time_classes``). Nothing is read as a
default: an unknown municipality code format raises.
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_participation_universe as U  # noqa: E402
from braunschweig.calibration import srv_school_weight as S  # noqa: E402
from braunschweig.calibration import work_time_classes as W  # noqa: E402
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE  # noqa: E402
from braunschweig.popsim import kreis_attribute_control as KAC  # noqa: E402
from braunschweig.generated_table_digest import generated_table_sha256  # noqa: E402
from braunschweig.synpp_tokens import file_sha256, text_file_sha256  # noqa: E402
from braunschweig.synthesis.shift_days import place_fit as PF  # noqa: E402
from braunschweig.synthesis.shift_days.place_fit import SAMPLE_LIMITS  # noqa: E402

logger = logging.getLogger("extract_srv_work_time_classes")

SCRIPT_PATH = Path(__file__).resolve()
# place_fit is listed because the sample-limits text of the destination header comes from it
MODULE_PATHS = tuple(Path(m.__file__).resolve() for m in (W, S, U, KAC, PF))
FACTORS_DEFAULT = REPO / "eqasim-data" / "data" / "braunschweig" / "srv" / "srv2023_school_weight_factors.csv"

TABLE_HOME = "srv2023_work_time_class_by_home_kreis.csv"
TABLE_DESTINATION = "srv2023_work_time_class_by_destination.csv"
TABLE_WOLFSBURG = "srv2023_work_time_class_wolfsburg_inputs.csv"
TABLE_MORNING = "srv2023_morning_departure_from_workplace.csv"

TRIPS_FILE = "SrV2023_Wege.csv"
TRIP_COLUMNS = ["HHNR", "PNR", "WNR", "V_ZWECK", "E_ZWECK_9", "E_START_ZWECK", "E_BEGINN", "E_ANKUNFT",
                "E_WEG_GUELTIG", "V_ZIEL_AGS", "V_START_AGS"]

#: Smallest number of raw surveyed workers (base 2) for a municipality to get a row of its own.
DEFAULT_MIN_MUNICIPALITY_WORKERS = 40
#: Highest share of censored stays (broken trip sequence) the extraction accepts; see ``main``.
DEFAULT_MAX_CENSORED_RATE = 0.05
#: Highest share of base-1 persons with a trip to the own workplace but no stay (censored or no
#: valid opening trip) the extraction accepts; chosen with a clear margin above the rate of the
#: 2023 delivery (the header of the by_home_kreis table states the measured rate).
DEFAULT_MAX_NO_STAY_RATE = 0.05
Z_95 = 1.96
SCHOOL_CLASSES = (S.SCHOOL_WITH, S.SCHOOL_WITHOUT)
#: Ages of the census school-degree table and of the school-weight correction (``srv_school_weight.AGE_BANDS``).
CENSUS_AGES = (S.AGE_BANDS[0][0], S.AGE_BANDS[-1][1])
GROUPS = (("wolfsburg", ("03103",)), ("salzgitter", ("03102",)), ("braunschweig", ("03101",)),
          ("other_zgb", tuple(k for k in ZGB_KREISE if k not in ("03101", "03102", "03103"))))

ASSUMPTIONS = (
    "ASSUMPTION 1: the class bounds (early, late, evening, morning) are the constants of "
    "braunschweig.calibration.work_time_classes, set for the shift days of issue #709 from typical duty "
    "times, not data-derived. ASSUMPTION 2: a person without a stay at the own workplace "
    "(business-only day, no valid sequence) is class other. ASSUMPTION 3: the school-degree bias of "
    "the corrected weight (srv2023_school_weight_factors.csv) is the same for workers as for all "
    "persons of an age band.")


# ----------------------------------------------------------------------------- statistics
def wilson_interval(share: float, n_effective: float, z: float = Z_95) -> tuple[float, float]:
    """Wilson score interval of a share on the Kish effective sample size.

    Parameters
    ----------
    share:
        Weighted share in [0, 1].
    n_effective:
        Kish effective sample size ``(sum w)^2 / sum w^2``; the design effect of the weight is
        carried by it, no bootstrap.
    z:
        Normal quantile (1.96 for 95 %).

    Returns
    -------
    tuple
        ``(low, high)``; ``(nan, nan)`` when the share is missing or ``n_effective`` is not positive.
    """
    if n_effective is None or not n_effective > 0 or share is None or np.isnan(share):
        return float("nan"), float("nan")
    n = float(n_effective)
    denominator = 1.0 + z * z / n
    centre = (share + z * z / (2.0 * n)) / denominator
    half = z * np.sqrt(share * (1.0 - share) / n + z * z / (4.0 * n * n)) / denominator
    low = 0.0 if share <= 0.0 else max(0.0, centre - half)
    high = 1.0 if share >= 1.0 else min(1.0, centre + half)
    return float(low), float(high)


def _kish(weight: pd.Series) -> float:
    w = weight.astype(float)
    squares = float((w ** 2).sum())
    return float(w.sum() ** 2 / squares) if squares > 0 else 0.0


def _share(weight: pd.Series, mask: pd.Series) -> float:
    total = float(weight.sum())
    return float(weight[mask].sum() / total) if total > 0 else float("nan")


def _summary(frame: pd.DataFrame, weight: str) -> dict:
    """``n_persons, n_effective`` and per class counts, shares (corrected and plain), 95 % interval."""
    unknown = sorted(set(frame["work_time_class"]) - set(W.CLASSES))
    if unknown:
        raise ValueError("work_time_class has unknown value(s) %s; expected %s" % (unknown, W.CLASSES))
    w, plain = frame[weight].astype(float), frame["weight_plain"].astype(float)
    n_effective = _kish(w)
    row = {"n_persons": int(len(frame)), "n_effective": n_effective}
    for cls in W.CLASSES:
        mask = frame["work_time_class"] == cls
        share = _share(w, mask)
        low, high = wilson_interval(share, n_effective)
        row.update({"n_" + cls: int(mask.sum()), "share_" + cls: share,
                    "share_plain_" + cls: _share(plain, mask),
                    "ci95_low_" + cls: low, "ci95_high_" + cls: high})
    if "morning" in frame.columns:
        morning = frame["morning"].astype(bool)
        row.update({"n_morning": int(morning.sum()), "share_morning": _share(w, morning)})
    return row


def conditional_shares(per_person: pd.DataFrame, group: str, weight: str, *, expected=None) -> pd.DataFrame:
    """Class shares among the persons of each value of ``group`` (one row per value).

    Parameters
    ----------
    per_person:
        One row per person of one base: ``work_time_class`` (one of ``CLASSES``), ``weight_plain``,
        the weight column ``weight`` names, ``group`` and optionally the bool ``morning``.
    group:
        Column to group by.
    weight:
        Name of the (corrected) weight column; shares named ``share_plain_*`` use ``weight_plain``.
    expected:
        Group values that must have a row even without a person (``n_persons`` 0, NaN shares, as the
        sibling SrV tables do); a value of the data outside ``expected`` raises.

    Returns
    -------
    pd.DataFrame
        ``group`` + ``n_persons, n_effective`` and per class ``n_*, share_*, share_plain_*,
        ci95_low_*, ci95_high_*`` (+ ``n_morning, share_morning``). Shares are conditional on the
        persons of the base, so the class shares of a row sum to 1.
    """
    for column in (group, weight, "weight_plain", "work_time_class"):
        if column not in per_person.columns:
            raise KeyError("conditional_shares: per_person lacks the column '%s'" % column)
    groups = {key: frame for key, frame in per_person.groupby(group, sort=True)}
    if expected is not None:
        outside = sorted(set(groups) - set(expected))
        if outside:
            raise ValueError("conditional_shares: group value(s) %s are not in the expected set %s"
                             % (outside, list(expected)))
        keys = list(expected)
    else:
        keys = sorted(groups)
    empty = per_person.iloc[0:0]
    rows = []
    for key in keys:
        rows.append({group: key, **_summary(groups.get(key, empty), weight)})
    return pd.DataFrame(rows)


def morning_departure_distribution(per_person: pd.DataFrame, weight: str, *, bin_minutes: int = 15) -> pd.DataFrame:
    """Weighted distribution of the morning departures from the workplace in quarter-hour bins.

    Parameters
    ----------
    per_person:
        One row per person with ``morning_departure_min`` (minutes after midnight; NaN = not a
        morning start) and the weight column ``weight`` names. Departures outside
        ``work_time_classes.MORNING_DEPARTURE`` (05:00 to 07:30, both ends included) count in no bin;
        their number is logged as a rate.
    weight:
        Weight column (corrected weight).
    bin_minutes:
        Bin width; the window must be a multiple of it.

    Returns
    -------
    pd.DataFrame
        ``bin_start_min, bin_end_min, n_persons, share``: one row per bin from 05:00 to 07:30
        (ten rows for 15 minutes); the last bin includes its upper end 07:30; the shares sum to 1.
        ``n_persons`` counts the eligible departures raw (the header's base). Raises when none is
        eligible or when their total weight is not finite and positive (naming their number).
    """
    low, high = W.MORNING_DEPARTURE
    if (high - low) % bin_minutes:
        raise ValueError("bin_minutes=%d does not divide the window %d-%d" % (bin_minutes, low, high))
    departure = pd.to_numeric(per_person["morning_departure_min"], errors="coerce")
    n_given = int(departure.notna().sum())
    inside = departure.between(low, high)
    n_inside = int(inside.sum())
    logger.info("[morning departure] %d/%d departures inside %d-%d min (%.1f%%); %d/%d outside and in no bin",
                n_inside, n_given, low, high, 100.0 * n_inside / n_given if n_given else float("nan"),
                n_given - n_inside, n_given)
    if n_inside == 0:
        raise ValueError("morning departures: no person departs between %d and %d min" % (low, high))
    n_bins = (high - low) // bin_minutes
    index = np.minimum(((departure[inside] - low) // bin_minutes).astype(int), n_bins - 1)
    w = pd.to_numeric(per_person.loc[inside, weight], errors="coerce").astype(float)
    if w.isna().any():
        raise ValueError("morning departures: %d persons have a missing weight" % int(w.isna().sum()))
    total_weight = float(w.sum())
    if not (np.isfinite(total_weight) and total_weight > 0):
        raise ValueError("morning departures: the %d eligible departure(s) inside %d-%d min have a total weight of %s; "
                         "a share needs a finite positive total weight" % (n_inside, low, high, total_weight))
    counts = np.bincount(index.to_numpy(), minlength=n_bins)
    weights = np.bincount(index.to_numpy(), weights=w.to_numpy(), minlength=n_bins)
    starts = low + bin_minutes * np.arange(n_bins)
    table = pd.DataFrame({"bin_start_min": starts, "bin_end_min": starts + bin_minutes,
                          "n_persons": counts.astype(int), "share": weights / weights.sum()})
    return table


# ----------------------------------------------------------------------------- destinations
def _destination_state(ags: pd.Series, present: pd.Series, column: str, *, absent_kind: str) -> pd.DataFrame:
    """Classify municipality codes: ``region``, ``outside``, ``unknown`` or ``absent_kind``.

    ``present`` marks the persons that have a trip at all; the others get ``absent_kind``. A code is
    ``unknown`` when missing or -8 ("Nicht erhoben"); any other value that is not eight digits
    raises (a new code format must be looked at, never guessed).
    """
    text = ags.astype("string").str.strip()
    unknown = present & (text.isna() | text.eq("-8").fillna(False).astype(bool))
    given = present & ~unknown
    malformed = given & ~text.str.fullmatch(r"\d{8}").fillna(False).astype(bool)
    if malformed.any():
        raise ValueError("%s: %d value(s) are neither an eight-digit AGS nor -8, e.g. %s"
                         % (column, int(malformed.sum()), sorted(set(text[malformed].astype(str)))[:3]))
    kreis = text.str[:5]
    outside = given & ~kreis.isin(ZGB_KREISE).fillna(False).astype(bool)
    region = given & ~outside
    kind = pd.Series(absent_kind, index=ags.index, dtype=object)
    kind[unknown], kind[outside], kind[region] = "unknown", "outside", "region"
    return pd.DataFrame({"workplace_ags": text.where(region).astype(object),
                         "dest_kreis": kreis.where(region).astype(object), "destination_kind": kind})


def _assign_units(frame: pd.DataFrame, municipalities: set) -> pd.DataFrame:
    """``unit_kind`` / ``unit_id`` of each person (municipality, district rest, or the kind itself)."""
    region = frame["destination_kind"] == "region"
    is_municipality = region & frame["workplace_ags"].isin(municipalities)
    unit_kind = frame["destination_kind"].where(~region, np.where(is_municipality, "municipality", "district_rest"))
    unit_id = frame["destination_kind"].astype(object).copy()
    unit_id[is_municipality] = frame.loc[is_municipality, "workplace_ags"]
    unit_id[region & ~is_municipality] = frame.loc[region & ~is_municipality, "dest_kreis"] + "_rest"
    return frame.assign(unit_kind=unit_kind, unit_id=unit_id)


# ----------------------------------------------------------------------------- frames
@dataclass
class Frames:
    """Per-person frames of the three bases plus the diagnostics of the build."""

    base_work_trip: pd.DataFrame        # bases 1 and 2: persons the work control counts as having a work trip
    work_universe: pd.DataFrame         # universe of the work control (for the regional work-trip rate)
    morning_starts: pd.DataFrame        # base 3: first trip leaves the workplace 05:00-07:30
    evening_terminals: pd.DataFrame     # persons whose day ends with an evening arrival at the workplace (terminal only)
    diagnostics: dict = field(default_factory=dict)


def _pid(frame: pd.DataFrame) -> pd.Series:
    return frame["HHNR"].astype(str) + "_" + frame["PNR"].astype(str)


def _rate(count: int, total: int) -> str:
    return "%d/%d (%.1f%%)" % (count, total, 100.0 * count / total) if total else "%d/0 (n/a)" % count


def work_time_frames(persons: pd.DataFrame, trips: pd.DataFrame, households: pd.DataFrame, *,
                     max_censored_rate: float = DEFAULT_MAX_CENSORED_RATE,
                     max_no_stay_rate: float = DEFAULT_MAX_NO_STAY_RATE) -> Frames:
    """Build the per-person frames of the three bases from SrV persons, trips and households.

    The selection of base 1 (``prepare_universe_persons``, age from
    ``kreis_attribute_control.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS``, a readable employment status, a
    trip with ``E_ZWECK_9`` in ``WORK_E_ZWECK_9``) is the rule of the district work control. Its
    age and employment narrowing is an inline step of
    ``srv_participation_universe.build_work_by_employment_aggregate``, with no function to import;
    it is not restated as an independent rule: ``_guard_universe_matches_the_work_control`` runs
    that aggregate on the same input and raises when its per-Kreis person counts differ from this
    selection's.

    Parameters
    ----------
    persons:
        :func:`srv_school_weight.read_srv_persons` result with the corrected ``weight``.
    trips:
        SrV trips with :data:`TRIP_COLUMNS`; the two AGS columns as text.
    households:
        ``HHNR, AGS``.
    max_censored_rate:
        Highest accepted share of censored stays (``stays.attrs``); above it the build raises.
    max_no_stay_rate:
        Highest accepted share, among the base-1 persons with a trip to the own workplace
        (``V_ZWECK`` 1), of those without any stay (class ``other`` for want of a stay); above it
        the build raises. Counted by reason: ``censored`` (a trip to work with both clock times
        exists, but every stay it opened was censored) and ``no valid opening trip`` (no trip to
        work has both clock times).
    """
    missing = [c for c in TRIP_COLUMNS if c not in trips.columns]
    if missing:
        raise KeyError("trips lack the column(s) %s" % missing)
    diag = {}
    people = persons.assign(pid=_pid(persons))
    if people["pid"].duplicated().any():
        raise ValueError("persons: duplicated HHNR/PNR")
    n_persons = len(people)
    no_weight = people["weight"].isna()
    diag["n_persons"], diag["n_persons_without_weight"] = n_persons, int(no_weight.sum())
    logger.info("[work time classes] persons read %d; without a weight %s (excluded from all bases)",
                n_persons, _rate(int(no_weight.sum()), n_persons))
    people = people[~no_weight]
    keep = people[["pid", "HHNR", "PNR", "kreis", "school_class", "weight", "weight_plain"]]

    # --- stays and classes (all persons with a stay)
    stays = W.stays_from_srv(trips)
    n_considered, n_censored = stays.attrs["n_stays_considered"], stays.attrs["n_censored"]
    rate_text = _rate(n_censored, n_considered)
    logger.info("[work time classes] censored stays (broken trip sequence) %s", rate_text)
    if n_considered == 0:
        raise ValueError("no stay at the own workplace could be built from %d trips" % len(trips))
    if n_censored / n_considered > max_censored_rate:
        raise ValueError("censored stays %s exceed the limit max_censored_rate=%.3f; the trip sequences "
                         "of the delivery are broken or the stay builder no longer reads them"
                         % (rate_text, max_censored_rate))
    diag.update(n_stays_considered=n_considered, n_stays=len(stays), n_censored=n_censored,
                **{key: stays.attrs[key] for key in (
                    "n_trips", "n_trips_invalid_time", "n_trips_flag_false", "n_trips_flag_false_with_times",
                    "n_first_trips_from_work", "n_first_trips_from_work_invalid")})
    keys = ["HHNR", "PNR"]
    classified = W.classify_persons(stays, keys)

    # --- universe and base 1 (the persons the work control counts as having a work trip)
    universe, universe_diag = U.prepare_universe_persons(persons[U.PERSON_COLUMNS], households)
    adults = universe[(universe["age"] >= KAC.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS) & universe["employed"].notna()]
    _guard_universe_matches_the_work_control(persons, trips, households, adults)
    work_pids, _ = U.persons_with_purpose(trips[U.LEG_COLUMNS], U.WORK_E_ZWECK_9)
    adults = adults[["pid", "kreis", "age"]].merge(keep.drop(columns="kreis"), on="pid", how="left", validate="1:1")
    if adults["weight"].isna().any():
        raise ValueError("%d universe persons have no corrected weight" % int(adults["weight"].isna().sum()))
    adults["has_work_trip"] = adults["pid"].isin(work_pids)
    base = adults[adults["has_work_trip"]].copy()
    diag.update(n_universe=universe_diag["n_universe"], n_adults=len(adults), n_base=len(base),
                universe_diag=universe_diag)
    logger.info("[work time classes] work-control universe %d persons, of them %s with a work-purpose trip "
                "(base 1)", len(adults), _rate(len(base), len(adults)))

    base = base.merge(classified, on=keys, how="left", validate="1:1")
    without_stay = base["work_time_class"].isna()
    n_no_stay = int(without_stay.sum())
    base["work_time_class"] = base["work_time_class"].fillna("other")
    base["morning"] = base["morning"].fillna(False).astype(bool)
    diag["n_base_without_stay"] = n_no_stay
    logger.info("[work time classes] base 1 persons without a stay at the own workplace (class other) %s",
                _rate(n_no_stay, len(base)))
    _count_work_trips_without_stay(base, without_stay, trips, diag, max_no_stay_rate)

    # --- destination of the first trip to the own workplace (base 2)
    numeric = {c: pd.to_numeric(trips[c], errors="coerce") for c in ("V_ZWECK", "WNR")}
    own = trips[numeric["V_ZWECK"] == W.SRV_WORK_CODE].assign(WNR=numeric["WNR"], pid=_pid(trips))
    first = own.sort_values(["pid", "WNR"], kind="stable").drop_duplicates("pid")
    ags_by_person = first.set_index("pid")["V_ZIEL_AGS"]
    n_outside_base = len(set(first["pid"]) - set(base["pid"]))
    diag["n_persons_with_own_workplace_trip"] = first["pid"].nunique()
    logger.info("[work time classes] persons with a trip to the own workplace outside base 1 (outside the "
                "universe, e.g. under 14): %s", _rate(n_outside_base, first["pid"].nunique()))
    has_trip = base["pid"].isin(ags_by_person.index)
    state = _destination_state(base["pid"].map(ags_by_person), has_trip, "V_ZIEL_AGS", absent_kind="business_only")
    base = pd.concat([base.reset_index(drop=True), state.reset_index(drop=True)], axis=1)
    kinds = base["destination_kind"].value_counts().to_dict()
    diag["destination_kinds"] = {k: int(v) for k, v in kinds.items()}
    logger.info("[work time classes] base 2 destinations: %s",
                ", ".join("%s %s" % (k, _rate(int(v), len(base))) for k, v in sorted(kinds.items())))

    # --- base 3 and the evening arrivals, over all respondents with a weight
    morning_stays = stays[stays["arrival_min"].isna() & stays["departure_min"].between(*W.MORNING_DEPARTURE)]
    if morning_stays.duplicated(keys).any():
        raise ValueError("a person has two morning stays")
    if len(morning_stays) != int(classified["morning"].sum()):
        raise ValueError("morning stays (%d) and the morning flag of classify_persons (%d) disagree"
                         % (len(morning_stays), int(classified["morning"].sum())))
    evening_stays = stays[stays["terminal"] & stays["arrival_min"].between(*W.EVENING_ARRIVAL)
                          & stays["departure_min"].isna()]
    if evening_stays.duplicated(keys).any():
        raise ValueError("a person has two terminal evening stays")
    morning = _respondent_frame(morning_stays, keep, "morning start")
    morning = morning.rename(columns={"departure_min": "morning_departure_min"})
    evening = _respondent_frame(evening_stays, keep, "evening arrival")
    morning = _with_state(morning, "V_START_AGS (workplace of the morning stay)")
    evening = _with_state(evening, "V_ZIEL_AGS (workplace of the evening stay)")
    diag.update(n_morning_starts=len(morning), n_evening_terminals=len(evening),
                n_morning_in_base=int(base["morning"].sum()))
    logger.info("[work time classes] morning starts %d (of them in base 1: %d); terminal evening arrivals %d",
                len(morning), int(base["morning"].sum()), len(evening))
    return Frames(base_work_trip=base, work_universe=adults, morning_starts=morning,
                  evening_terminals=evening, diagnostics=diag)


def _count_work_trips_without_stay(base: pd.DataFrame, without_stay: pd.Series, trips: pd.DataFrame,
                                   diag: dict, max_no_stay_rate: float) -> None:
    """Count base-1 persons with a trip to the own workplace but no stay, by reason; raise above the limit.

    Such a person is class ``other`` because no stay could be built, not because the stay was
    ordinary. ``censored``: a trip to work has both clock times (it opened a stay) but every
    stay it opened was censored; ``no valid opening trip``: no trip to work has both clock times.
    """
    to_work = pd.to_numeric(trips["V_ZWECK"], errors="coerce") == W.SRV_WORK_CODE
    opening = to_work & W.srv_trip_times_valid(trips)
    pids_to_work, pids_opening = set(_pid(trips[to_work])), set(_pid(trips[opening]))
    with_trip = base["pid"].isin(pids_to_work)
    no_stay = with_trip & without_stay
    censored = no_stay & base["pid"].isin(pids_opening)
    n_with, n_censored, n_no_opening = int(with_trip.sum()), int(censored.sum()), int((no_stay & ~censored).sum())
    n_no_stay = n_censored + n_no_opening
    diag.update(n_base_with_own_workplace_trip=n_with, n_base_no_stay_censored=n_censored,
                n_base_no_stay_no_valid_opening_trip=n_no_opening, max_no_stay_rate=max_no_stay_rate)
    text = "%s; censored %s; no valid opening trip %s" % (_rate(n_no_stay, n_with), _rate(n_censored, n_with),
                                                          _rate(n_no_opening, n_with))
    diag["no_stay_text"] = text
    logger.info("[work time classes] base 1 persons with a trip to the own workplace but no stay (class other): %s",
                text)
    if n_with and n_no_stay / n_with > max_no_stay_rate:
        raise ValueError("base 1 persons with a trip to the own workplace but no stay %s exceed the limit "
                         "max_no_stay_rate=%.3f; the trip times or sequences of the delivery are broken or the "
                         "stay builder no longer reads them" % (text, max_no_stay_rate))


def _respondent_frame(stays: pd.DataFrame, keep: pd.DataFrame, label: str) -> pd.DataFrame:
    """Stays of respondents with a valid weight; the others are counted."""
    merged = stays.merge(keep[["HHNR", "PNR", "weight", "weight_plain", "kreis"]], on=["HHNR", "PNR"],
                         how="left", validate="1:1")
    lost = int(merged["weight"].isna().sum())
    logger.info("[work time classes] %s: %s without a weight, excluded", label, _rate(lost, len(merged)))
    return merged[merged["weight"].notna()].reset_index(drop=True)


def _with_state(frame: pd.DataFrame, column: str) -> pd.DataFrame:
    """Add ``workplace_ags``, ``dest_kreis`` and ``destination_kind`` from the stay's ``workplace_ags``.

    ``column`` is the SrV field the stay's ``workplace_ags`` was read from, named in the error text.
    """
    present = pd.Series(True, index=frame.index)
    state = _destination_state(frame["workplace_ags"], present, column, absent_kind="unknown")
    return pd.concat([frame.drop(columns="workplace_ags"), state], axis=1)


def _guard_universe_matches_the_work_control(persons, trips, households, adults) -> None:
    """The per-person universe must have the person counts of the published work aggregate per Kreis."""
    table, _ = U.build_work_by_employment_aggregate(persons[U.PERSON_COLUMNS], trips[U.LEG_COLUMNS], households)
    expected = table[table["level"] == U.LEVEL_KREIS].set_index("code")["n_unweighted"]
    found = adults.groupby("kreis").size().reindex(expected.index, fill_value=0)
    if not (expected.astype(int) == found.astype(int)).all():
        raise ValueError("the person universe differs from build_work_by_employment_aggregate: expected %s, "
                         "found %s" % (expected.to_dict(), found.to_dict()))


# ----------------------------------------------------------------------------- tables
def home_kreis_table(frames: Frames) -> pd.DataFrame:
    """Class shares per home district (all eight, Wolfsburg as a zero row) and the region row."""
    base = frames.base_work_trip
    kreis = conditional_shares(base, "kreis", "weight", expected=ZGB_KREISE).rename(columns={"kreis": "code"})
    kreis.insert(1, "level", U.LEVEL_KREIS)
    region = conditional_shares(base.assign(region=U.REGION_CODE), "region", "weight").rename(columns={"region": "code"})
    region.insert(1, "level", U.LEVEL_TOTAL)
    return pd.concat([kreis, region], ignore_index=True)


def _night_columns(morning: pd.DataFrame, evening: pd.DataFrame) -> dict:
    return {"n_morning_start": int(len(morning)), "w_morning_start": float(morning["weight"].sum()),
            "n_evening_terminal": int(len(evening)), "w_evening_terminal": float(evening["weight"].sum())}


def destination_table(frames: Frames, *, min_municipality_workers: int = DEFAULT_MIN_MUNICIPALITY_WORKERS) -> pd.DataFrame:
    """Class shares and the night-balance counts per work-destination unit (see the module docstring).

    Units: ``group`` rows (overlap the others, for reading only), ``municipality`` rows for every
    municipality with at least ``min_municipality_workers`` raw surveyed workers, one
    ``district_rest`` row per district, and ``business_only``, ``outside``, ``unknown``.
    """
    base = frames.base_work_trip
    region = base[base["destination_kind"] == "region"]
    counts = region["workplace_ags"].value_counts()
    municipalities = set(counts[counts >= min_municipality_workers].index)
    logger.info("[work time classes] %d municipalities with >= %d surveyed workers get a row; the other %d "
                "go to their district rest", len(municipalities), min_municipality_workers,
                int(len(counts) - len(municipalities)))
    base, morning, evening = (_assign_units(f, municipalities)
                              for f in (base, frames.morning_starts, frames.evening_terminals))

    def row(kind: str, unit: str, selector) -> dict:
        b, m, e = selector(base), selector(morning), selector(evening)
        return {"unit_kind": kind, "unit_id": unit, **_summary(b, "weight"), **_night_columns(m, e)}

    rows = []
    for name, kreise in GROUPS:
        rows.append(row("group", name, lambda f, k=kreise: f[f["dest_kreis"].isin(k)]))
    for code in sorted(municipalities):
        rows.append(row("municipality", code, lambda f, c=code: f[(f["unit_kind"] == "municipality") & (f["unit_id"] == c)]))
    for kreis in ZGB_KREISE:
        rows.append(row("district_rest", kreis + "_rest",
                        lambda f, k=kreis: f[(f["unit_kind"] == "district_rest") & (f["unit_id"] == k + "_rest")]))
    for kind in ("business_only", "outside", "unknown"):
        rows.append(row(kind, kind, lambda f, k=kind: f[f["unit_kind"] == k]))
    table = pd.DataFrame(rows)
    parts = table[table["unit_kind"].isin(["municipality", "district_rest"])]
    if int(parts["n_persons"].sum()) != len(region):
        raise ValueError("municipality and district-rest rows hold %d persons, the region %d"
                         % (int(parts["n_persons"].sum()), len(region)))
    return table


def wolfsburg_inputs_table(frames: Frames) -> pd.DataFrame:
    """Per school class: regional work-trip rates and the early/late shares of the Wolfsburg workers.

    ``work_trip_rate`` is over the whole work-control universe (aged 14 and over);
    ``work_trip_rate_20_69`` applies the same rule to the persons aged :data:`CENSUS_AGES` only, the
    ages of the census school-degree table, so it is the rate to combine with a census school mix
    of those ages.

    Rows exist for the classes ``with`` and ``without`` only (the two classes Task 5 reads). Persons
    of every other school class (``S.SCHOOL_OTHER``: no completed or no known degree) are in neither
    row; they are counted, logged as a rate and returned in ``.attrs`` (``n_universe``,
    ``n_universe_other``, ``n_workers``, ``n_workers_other``) for the table header.
    """
    universe, base = frames.work_universe, frames.base_work_trip
    workers = base[base["dest_kreis"] == WOLFSBURG_KREIS]
    unknown = sorted(set(universe["school_class"]) - set(SCHOOL_CLASSES) - {S.SCHOOL_OTHER})
    if unknown:
        raise ValueError("wolfsburg inputs: unknown school class value(s) %s" % unknown)
    n_universe_other = int((~universe["school_class"].isin(SCHOOL_CLASSES)).sum())
    n_workers_other = int((~workers["school_class"].isin(SCHOOL_CLASSES)).sum())
    logger.info("[work time classes] wolfsburg inputs: school class other is in no row: universe %s, "
                "Wolfsburg workers %s", _rate(n_universe_other, len(universe)),
                _rate(n_workers_other, len(workers)))
    rows = []
    for school in SCHOOL_CLASSES:
        group = universe[universe["school_class"] == school]
        census_ages = group[group["age"].between(*CENSUS_AGES)]
        sub = workers[workers["school_class"] == school]
        summary = _summary(sub, "weight")
        rows.append({
            "school_class": school, "n_universe_persons": int(len(group)),
            "work_trip_rate": _share(group["weight"], group["has_work_trip"]),
            "work_trip_rate_20_69": _share(census_ages["weight"], census_ages["has_work_trip"]),
            "n_persons": summary["n_persons"], "n_effective": summary["n_effective"],
            **{key: summary[key] for cls in ("early", "late")
               for key in ("share_" + cls, "ci95_low_" + cls, "ci95_high_" + cls)}})
    table = pd.DataFrame(rows)
    table.attrs.update(n_universe=int(len(universe)), n_universe_other=n_universe_other,
                       n_workers=int(len(workers)), n_workers_other=n_workers_other)
    return table


def night_balance_summary(frames: Frames) -> dict:
    """Morning starts and terminal evening arrivals (an evening stay closed after midnight is not one), raw and
    weighted, for the lead only (stdout)."""
    out = {}
    for name, frame in (("morning_start", frames.morning_starts), ("evening_terminal", frames.evening_terminals)):
        inside = frame[frame["destination_kind"] == "region"]
        out[name] = {"n_persons": int(len(inside)), "weighted": float(inside["weight"].sum()),
                     "weighted_plain": float(inside["weight_plain"].sum()),
                     "n_all": int(len(frame)), "weighted_all": float(frame["weight"].sum())}
    return out


# ----------------------------------------------------------------------------- I/O
def _write(path: Path, header: list, table: pd.DataFrame) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for line in header:
            handle.write("# %s\n" % line)
        table.to_csv(handle, index=False, lineterminator="\n", float_format="%.10g")


def _common_header(digests: list, censored: str) -> list:
    return [
        "Class of a person's day at the own workplace (evening, late, early, other) and the morning flag, "
        "braunschweig.calibration.work_time_classes; weight = SrV GEWICHT_P_ZENSUS corrected for the school "
        "degree (srv2023_school_weight_factors.csv), share_plain_* uses the uncorrected weight",
        "Source: SrV 2023 Braunschweig + RGB scientific-use files (local only), average weekday; "
        "95 % intervals are Wilson intervals on the Kish effective sample size n_effective, no bootstrap",
        ASSUMPTIONS,
        "Censored stays (broken trip sequence; such a stay gives no class, so its person is counted as other "
        "unless another stay of the day gives one): %s" % censored,
        "Built %s by scripts/extract_srv_work_time_classes.py" % dt.date.today().isoformat(),
    ] + digests


def _digest_lines(raw: Path, factors: Path) -> list:
    inputs = ", ".join("%s sha256 %s" % (name, file_sha256(raw / name))
                       for name in (S.PERSONS_FILE, S.HOUSEHOLDS_FILE, TRIPS_FILE))
    code = ", ".join("%s text sha256 %s" % (p.relative_to(REPO).as_posix(), text_file_sha256(p))
                     for p in (SCRIPT_PATH,) + MODULE_PATHS)
    # The factor table is itself generated (dated header): its digest blanks only the build date, so a rebuild
    # on another day with the same inputs and code names the same digest (braunschweig.generated_table_digest).
    return ["Inputs: %s; %s sha256 with its build date blanked %s" % (inputs, factors.name,
                                                                  generated_table_sha256(factors)),
            "Code: %s" % code]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw", type=Path, required=True, help="folder of the SrV 2023 raw files")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--factors", type=Path, default=FACTORS_DEFAULT, help="school-weight factor table")
    parser.add_argument("--max-censored-rate", type=float, default=DEFAULT_MAX_CENSORED_RATE,
                        help="raise above this share of censored stays")
    parser.add_argument("--max-no-stay-rate", type=float, default=DEFAULT_MAX_NO_STAY_RATE,
                        help="raise above this share of base-1 persons with a trip to the own workplace but no stay")
    parser.add_argument("--min-municipality-workers", type=int, default=DEFAULT_MIN_MUNICIPALITY_WORKERS,
                        help="raw surveyed workers a destination municipality needs for a row of its own")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    csv_kwargs = dict(sep=";", decimal=",", encoding="cp1252", low_memory=False)

    persons = S.read_srv_persons(args.raw, args.factors)
    households = pd.read_csv(args.raw / S.HOUSEHOLDS_FILE, usecols=U.HOUSEHOLD_COLUMNS, **csv_kwargs)
    trips = pd.read_csv(args.raw / TRIPS_FILE, usecols=TRIP_COLUMNS,
                        dtype={"V_ZIEL_AGS": str, "V_START_AGS": str}, **csv_kwargs)
    frames = work_time_frames(persons, trips, households, max_censored_rate=args.max_censored_rate,
                              max_no_stay_rate=args.max_no_stay_rate)
    diag = frames.diagnostics
    censored = _rate(diag["n_censored"], diag["n_stays_considered"])
    common = _common_header(_digest_lines(args.raw, args.factors), censored)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    base_count = "%d persons of the %d in the work-control universe" % (diag["n_base"], diag["n_adults"])
    no_stay_line = ("Persons of base 1 with a trip to the own workplace (V_ZWECK 1) but no stay, counted as class "
                    "other: %s; censored = a trip to work with both clock times opened a stay that the next trip "
                    "did not close; no valid opening trip = no trip to work has both clock times; the build "
                    "raises above max_no_stay_rate=%g" % (diag["no_stay_text"], diag["max_no_stay_rate"]))
    validity_line = ("Trip validity for the stay rules = both clock times E_BEGINN and E_ANKUNFT present; "
                     "E_WEG_GUELTIG (judges duration and length) is no filter: %d of %d trips say Nein, %d of "
                     "them with both clock times and used" % (diag["n_trips_flag_false"], diag["n_trips"],
                                                             diag["n_trips_flag_false_with_times"]))
    home = home_kreis_table(frames)
    _write(args.out_dir / TABLE_HOME, [
        "SrV 2023 work-time classes per home district. Base 1 = the input of the district work control: "
        "persons aged %d and over, at home or mobile, readable employment status, with at least one trip "
        "of E_ZWECK_9 1 or 2 (the rule of srv_participation_universe.build_work_by_employment_aggregate); %s"
        % (KAC.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS, base_count),
        "Shares are conditional on the persons of the base; a person without a stay at the own workplace "
        "(business-only day, broken sequence) is class other. n_morning / share_morning count the persons "
        "of this base whose first trip leaves the workplace 05:00-07:30; a morning start without a "
        "work-purpose trip that day lies outside this base",
        "Rows: the eight districts (Wolfsburg 03103 is not surveyed: zero row, empty shares) and the "
        "region row 03ZGB, which is the estimate for the seven surveyed districts", no_stay_line,
        validity_line] + common, home)

    destination = destination_table(frames, min_municipality_workers=args.min_municipality_workers)
    _write(args.out_dir / TABLE_DESTINATION, [
        "SrV 2023 work-time classes per work-destination unit. Base 2 = the persons of base 1, located by "
        "V_ZIEL_AGS of the first trip to the own workplace (V_ZWECK 1); persons without such a trip "
        "(business-only days) are the row business_only, workplaces outside the eight districts the row "
        "outside, a municipality not asked (-8) the row unknown; nothing is dropped",
        "unit_kind: municipality = destination municipality with at least %d surveyed workers (raw "
        "n_persons); district_rest = the other municipalities of a district (unit_id <district>_rest); "
        "municipality and district_rest rows do not overlap and cover the region; group rows "
        "(wolfsburg, salzgitter, braunschweig, other_zgb) overlap them and are for reading only; a unit "
        "without a respondent has n_effective 0" % args.min_municipality_workers,
        "Night balance: n_morning_start / w_morning_start = raw persons / corrected weight of the persons "
        "of base 3 (all respondents whose first trip leaves the workplace 05:00-07:30) by the municipality "
        "(V_START_AGS) of that workplace; n_evening_terminal / w_evening_terminal = terminal evening "
        "arrivals by the municipality of that workplace (terminal only: an evening stay closed by a readable "
        "departure after midnight is class evening in the shares but not counted here); a person with both "
        "counts in both",
        SAMPLE_LIMITS, no_stay_line,
        validity_line] + common, destination)

    wolfsburg = wolfsburg_inputs_table(frames)
    _write(args.out_dir / TABLE_WOLFSBURG, [
        "SrV 2023 inputs for the residents of Wolfsburg (not surveyed), per school class. "
        "work_trip_rate = corrected-weight share of the persons of the work-control universe (aged %d and "
        "over, at home or mobile, readable employment status) of that class with a trip of E_ZWECK_9 1 or 2, "
        "regional; n_universe_persons is its raw base. work_trip_rate_20_69 = the same rule for the persons "
        "aged %d-%d only, the ages of the census school-degree table (zensus2022_school_degree_by_kreis_age.csv) "
        "and of the school-weight correction: it is the rate that matches a census school mix of ages %d-%d; "
        "work_trip_rate also holds ages the census mix and the correction do not cover. n_persons, n_effective, "
        "share_early and share_late are among the workers of base 1 whose workplace lies in Wolfsburg (03103)"
        % ((KAC.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,) + CENSUS_AGES + CENSUS_AGES),
        "Persons of school class other (V_SCHULAB 4, -9, -10: no completed or no known degree) are in neither "
        "row: %d of the %d persons of the universe and %d of the %d Wolfsburg workers (the sum of n_persons "
        "of the two rows plus %d is the number of Wolfsburg workers)"
        % (wolfsburg.attrs["n_universe_other"], wolfsburg.attrs["n_universe"],
           wolfsburg.attrs["n_workers_other"], wolfsburg.attrs["n_workers"],
           wolfsburg.attrs["n_workers_other"])] + common, wolfsburg)

    distribution = morning_departure_distribution(frames.morning_starts, "weight")
    _write(args.out_dir / TABLE_MORNING, [
        "SrV 2023 departures from the own workplace in the morning: base 3 = %d respondents (every "
        "respondent with a weight, wherever the workplace lies; no later trip to work is needed) whose "
        "FIRST reported trip has both clock times, starts at the own workplace and departs 05:00 to 07:30 (both ends "
        "included), so the table is regional" % int(distribution["n_persons"].sum()),
        "Kish effective sample size of base 3: n_effective %.1f of %d persons; one weight can be a large part "
        "of the total, so read single bins with that in mind"
        % (_kish(frames.morning_starts["weight"]), len(frames.morning_starts)),
        "One row per quarter hour, bin_end_min is exclusive except for the last bin, which includes "
        "07:30; share = corrected-weight share, the shares sum to 1; n_persons sums to the persons of base 3"]
        + common, distribution)

    region = home[home["level"] == U.LEVEL_TOTAL].iloc[0]
    print("by_home_kreis region row: n_persons %d, n_effective %.1f" % (region["n_persons"], region["n_effective"]))
    for _, r in home[home["level"] == U.LEVEL_KREIS].iterrows():
        print("  %s n=%d  " % (r["code"], r["n_persons"]) + "  ".join(
            "%s %.4f" % (c, r["share_" + c]) for c in W.CLASSES) + "  morning %.4f" % r["share_morning"])
    print("  region " + "  ".join("%s %.4f" % (c, region["share_" + c]) for c in W.CLASSES)
          + "  morning %.4f" % region["share_morning"])
    print("n of base 3: %d; censored stays %s" % (len(frames.morning_starts), censored))
    print("base 1 persons with a trip to the own workplace but no stay: %s" % diag["no_stay_text"])
    print("LEAD ONLY (not for a record): night balance, workplace inside the eight districts:")
    for name, values in night_balance_summary(frames).items():
        print("  %s: raw persons %d, weighted %.1f (plain weight %.1f); all respondents raw %d, weighted %.1f"
              % (name, values["n_persons"], values["weighted"], values["weighted_plain"], values["n_all"],
                 values["weighted_all"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
