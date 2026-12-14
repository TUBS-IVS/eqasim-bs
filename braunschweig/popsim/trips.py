"""Map MiD Wege (trips) onto the synthetic persons -> eqasim activity chains.

Each synthetic popsim_mid person is a copy of a MiD donor person ``(H_ID, P_ID)``;
the donor's MiD Wege (trips) become that person's trip chain. This module maps the
MiD trip purpose and mode to the eqasim vocabulary and joins the donor Wege onto
the synthetic persons. Codes are grounded in the MiD 2023 codebook (Wege sheet),
documented inline, not invented.

The activity-chain construction proper (building the home/work/... activity
sequence with times and coordinates between consecutive trips) builds on the
trip records produced here.
"""

from __future__ import annotations

import logging
from collections import Counter

import numpy as np
import pandas as pd

from braunschweig.popsim.mid_day_placement import (
    DAY_PLACEMENT_INCONSISTENT_COLUMN, MODE_CLOCK_ORDER, MODE_NEXT_DAY_FLAG, NEXT_DAY_FLAG_COLUMN,
    log_clock_order_rule, log_placement_report, placement_report, repair_placed_trip_times,
    require_next_day_flags, resolve_inconsistent_warn_share, resolve_mid_day_placement,
)
from braunschweig.popsim.seed import MID_SEED_COLUMNS
from data.hts import hts

logger = logging.getLogger(__name__)

# MiD W_ZWECK (Wegezweck) -> eqasim activity type at the trip destination.
# Labels verbatim from the codeplan (MiD2023_Codeplaene_B1_Standard_v1.1.xlsx, sheet "Wege",
# variable W_ZWECK) -- NOT inferred from MiD's derived variables:
#    1 Erreichen der Arbeitsstaette          -> work
#    2 dienstlich/geschaeftlich               -> work
#    3 Erreichen der Ausbildungsstaette/Schule -> education
#    4 Einkauf                                -> shop
#    5 private Erledigungen                   -> other
#    6 Bringen oder Holen von Personen        -> other  (-> "escort" under the #201 flag)
#    7 Freizeitaktivitaet                     -> leisure
#    8 nach Hause                             -> home
#    9 Rueckweg vom vorherigen Weg            -> home
#   10 anderer Zweck                          -> other
#   11 Schule, auch Vorschule                 -> education
#   12 Kita/Kindergarten                      -> education
#   13 Begleitung Erwachsener                 -> other  (-> "escort" under the #201 flag)
#   14 Sport/Sportverein                      -> leisure
#   15 Freunde besuchen/treffen               -> leisure
#   16 Unterricht (nicht Schule)              -> leisure   <-- see the note below
#   99 keine Angabe                           -> other
#
# Codes 13-16 and 99 used to reach "other" through a silent fillna (issue #241): about 3 % of
# all donor legs (W_GEW-weighted) arrived at their purpose by fallback, with no counter and no
# log line, and MiD 2023 had introduced those codes without anything noticing.
#
# Code 16 deserves its reasoning stated: the codeplan label "Unterricht (nicht Schule)" is
# educational (music lessons, driving school, evening classes), yet it maps to LEISURE here,
# following MiD's own `zweck` derivation (16 -> 7 Freizeit). The reason is what `education`
# MEANS in eqasim: the person's ASSIGNED educational facility, which the primary-location
# machinery anchors (school / Kita). An evening class is not that facility, so anchoring it
# there would place the activity wrongly. See the ADR for the full argument.
#: MiD ``W_ZWECK`` 99 "keine Angabe": the respondent did not say why they travelled. The LEG is
#: real (a trip happened), so the trip build still gives it a purpose -- DEFAULT_PURPOSE "other",
#: the same bucket the map below assigns -- but it is a NON-ANSWER, not a behaviour, so it must
#: not feed any ESTIMATION: neither a purpose distance pool nor a subtype probability
#: (exclude_no_answer_purpose_legs, ADR-0117). 6,029 legs of the 2026-09 delivery carry it,
#: 4,271 of them in the weekday diary universe (0.58 % of its legs, 2.80 % of everything the
#: model calls "other"; measured 2026-09-11, ad hoc).
W_ZWECK_NO_ANSWER_CODE = 99

PURPOSE_BY_W_ZWECK = {
    1: "work",
    2: "work",
    3: "education",
    4: "shop",
    5: "other",
    6: "other",
    7: "leisure",
    8: "home",
    9: "home",
    10: "other",
    11: "education",
    12: "education",
    13: "other",
    14: "leisure",
    15: "leisure",
    16: "leisure",
    99: "other",
}
DEFAULT_PURPOSE = "other"

# The three codes whose mapping CHANGES the population relative to the pre-#241 behaviour
# (they used to land in "other" via the fallback). Flag-gated so the A/B can isolate the
# effect; with the flag off they are remapped to DEFAULT_PURPOSE explicitly, which keeps them
# COVERED so the coverage guard below stays meaningful in both modes.
ROUND_TRIP_LEISURE_W_ZWECK = frozenset({14, 15, 16})

# Escort (Begleitung) W_ZWECK codes (issue #201). Code 6 = Bringen/Holen; code 13
# is classified as escort by BOTH of MiD's own derived purpose variables
# (zweck: 13 -> 6; hwzweck1: 13 -> 7 = Begleitung; verified 2026-07-24 on the raw
# Wege table -- see docs/superpowers/specs/2026-07-24-escort-purpose-design.md).
# The semantic codeplan label of 13 is still to be confirmed (codeplan xlsx not in
# repo); the CATEGORY membership is established by the MiD-internal derivations.
# Deliberately separate from purpose_subtype.OTHER_ESCORT_ZWECK ({6}), which the
# escort-OFF path (secondary_other_subtype_split) continues to use unchanged.
#
# Issue #256 further splits this set: code 6 is the ACTIVE escort leg (the
# escorting adult's own trip) and code 13 is the PASSIVE leg (the escorted
# person's own trip -- 100% minors on the raw MiD file; pinned active/passive
# split shares in eqasim-data/data/braunschweig/mid/mid2023_escort_w_zweck_split.csv,
# derived by scripts/derive_escort_w_zweck_split.py). When escort_passive_education
# is ON (map_purpose below), code 13 is relabelled to "education" instead of
# "escort" because it is the child's own trip to their assigned Kita/school, not
# an escort trip in its own right; code 6 keeps mapping to "escort".
ESCORT_W_ZWECK = frozenset({6, 13})

#: MiD W_ZWECK 10 "anderer Zweck". MiD's own main-purpose derivation hwzweck1 folds it to 6 Freizeit for
#: 100 % of the legs (committed mid2023_w_zweck_by_hwzweck1.csv, ADR-0111); its W_ZWD is always a sentinel.
W_ZWECK_OTHER_CODE = 10
LEISURE_PURPOSE = "leisure"

#: The child's (passive escort leg's) purpose derived from the W_ZWECK of the ACCOMPANYING adult
#: leg the pairing found (issue #372, ADR-0112). Read as "the adult travelled for X, so the child
#: taken along arrived at X too".
#:
#: Two codes are deliberately ABSENT and resolved elsewhere in
#: :func:`passive_purpose_for_pairs`, because their child-side purpose depends on an active flag
#: rather than on the adult code alone: 6 (:data:`ADULT_ESCORT_W_ZWECK`, the adult's own
#: Bringen/Holen leg -- the child is then genuinely being brought somewhere of their own, so the
#: existing passive rule decides between "education" and "escort") and
#: :data:`W_ZWECK_OTHER_CODE` (10, which follows ``w_zweck_10_as_leisure`` exactly as the adult's
#: own leg does). Every OTHER documented W_ZWECK code is listed here explicitly, so a code the
#: MiD codeplan documents can never reach the fallback silently (the same coverage rule
#: ``PURPOSE_BY_W_ZWECK`` follows since issue #241).
#:
#: The three EDUCATION codes (3 Ausbildungsstaette, 11 Schule, 12 Kita) map the child to "other",
#: NOT to "education": eqasim's ``education`` purpose means the person's OWN assigned educational
#: facility, which the primary-location machinery anchors. A toddler taken along to an older
#: sibling's school is not at their own Kita, so anchoring them there would place the activity
#: wrongly -- the same argument PURPOSE_BY_W_ZWECK states for code 16.
PASSIVE_PURPOSE_BY_ADULT_W_ZWECK = {
    1: "other", 2: "other", 3: "other", 4: "shop", 5: "other", 7: "leisure",
    8: "home", 9: "home", 11: "other", 12: "other", 14: "leisure", 15: "leisure",
    16: "leisure", 99: "other",
}
#: MiD W_ZWECK 6 "Bringen oder Holen von Personen" -- the ACTIVE escort leg. A passive leg paired
#: with one keeps the ``escort_passive_education`` rule (see PASSIVE_PURPOSE_BY_ADULT_W_ZWECK).
ADULT_ESCORT_W_ZWECK = 6

#: Default maximum departure-time gap (MINUTES) between a passive escort leg and the candidate
#: adult leg it is paired with. MUST equal ``escort_pairing.DEFAULT_MAX_GAP_MINUTES``, which is
#: the OWNER of the value: that module cannot be imported here at module level (it imports
#: :func:`mid_time_seconds` from THIS module), and ``stage.config_keys`` -- which needs a literal
#: synpp default -- must stay a leaf. The three homes are pinned equal by
#: ``tests/test_popsim_trips.py::test_passive_pair_gap_default_agrees_across_its_three_homes``.
DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES = 15.0

#: Default minimum age (YEARS) a household member must have for their leg to count as a
#: candidate escorting adult in that pairing. MUST equal
#: ``escort_pairing.DEFAULT_ADULT_MIN_AGE``, which OWNS the value, for the same
#: import-direction reason as the gap default above; the three homes are pinned equal by
#: ``tests/test_popsim_trips.py::
#: test_passive_pair_adult_min_age_default_agrees_across_its_three_homes``.
DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS = 18


#: MiD W_ZWECK codes that mean "arrived at home" -- the destination a LEADING arrive-home leg
#: has (see :func:`leading_arrive_home_leg_index`). Same two codes ``PURPOSE_BY_W_ZWECK`` maps to
#: ``"home"``, derived from it so the two can never disagree.
HOME_W_ZWECK = frozenset(code for code, purpose in PURPOSE_BY_W_ZWECK.items() if purpose == "home")
#: MiD ``W_SO1`` (start situation of the reporting day's first recorded leg) = 2: the day begins
#: mid-trip and the first RECORDED leg only ARRIVES home, i.e. it precedes the observed window.
LEADING_ARRIVE_HOME_W_SO1 = 2
#: MiD ``W_RBW`` = 1: a "regelmaessiger beruflicher Weg" SUMMARY record, not an individually
#: reported diary leg (see ``time_imputation``'s module docstring for the audited background).
RBW_LEG_FLAG = 1


def rbw_leg_mask(wege: pd.DataFrame, *, rbw_col: str = "W_RBW") -> pd.Series:
    """Boolean mask of the rbW summary legs the trip build drops under ``exclude_rbw_legs``.

    The ONE definition of "this leg is an rbW summary record", used both by
    :func:`expand_persons_to_trips` (which drops them and counts the donors it empties) and by
    :func:`legs_kept_by_the_trip_build` (which the SEED derivations and the reference-derivation
    scripts use to reproduce the plan's leg universe). Raises ``KeyError`` naming the column when
    it is absent, rather than reading a missing flag as "not rbW".
    """
    if rbw_col not in wege.columns:
        raise KeyError(f"[popsim.trips] exclude_rbw_legs=True requires the MiD Wege column '{rbw_col}'")
    return wege[rbw_col] == RBW_LEG_FLAG


def leading_arrive_home_leg_index(
    wege: pd.DataFrame, *, household_col: str = "H_ID", person_col: str = "P_ID",
    trip_col: str = "W_ID", so1_col: str = "W_SO1", zweck_col: str = "W_ZWECK",
) -> pd.Index:
    """Index labels of the leading "arrive home from elsewhere" legs the trip build drops.

    A person's FIRST leg (by ``trip_col``) qualifies when it both arrives home
    (``zweck_col`` in :data:`HOME_W_ZWECK`) and started elsewhere
    (``so1_col`` == :data:`LEADING_ARRIVE_HOME_W_SO1`): such a leg is not the diary's actual
    first trip but a leftover record from before the observed window. The ONE definition, shared
    exactly like :func:`rbw_leg_mask`. Raises ``KeyError`` when ``so1_col`` is absent.
    """
    if so1_col not in wege.columns:
        raise KeyError(
            f"[popsim.trips] drop_leading_arrive_home_leg=True requires the MiD Wege column '{so1_col}'")
    ordered = wege.sort_values([household_col, person_col, trip_col])
    first = ordered.groupby([household_col, person_col], sort=False).head(1)
    return first.index[(first[so1_col] == LEADING_ARRIVE_HOME_W_SO1)
                       & first[zweck_col].isin(HOME_W_ZWECK)]


def private_car_driver_leg(wege: pd.DataFrame) -> pd.Series:
    """Identify MiD private-car drivers, including legs with a driver change."""
    mode = pd.to_numeric(wege["hvm_imp"], errors="coerce")
    car_role = pd.to_numeric(wege["pkw_fmf"], errors="coerce")
    return (mode.eq(4).fillna(False) & car_role.isin({1, 3})).astype(bool)


DIARY_PRIVATE_CAR_DRIVER_LEG = "diary_private_car_driver_leg"


def diary_private_car_driver_evidence(wege: pd.DataFrame) -> pd.Series:
    """Derive compact stage-B evidence before the raw car-role column is pruned."""
    missing = {"hvm_imp", "pkw_fmf"} - set(wege.columns)
    if missing:
        raise ValueError(f"[popsim.trips] MiD diary compatibility needs Wege columns {sorted(missing)}")
    # Nullable bool keeps generated closure rows separate from observed non-driving legs.
    return private_car_driver_leg(wege).astype("boolean")


def legs_kept_by_the_trip_build(
    wege: pd.DataFrame, *, exclude_rbw_legs: bool, drop_leading_arrive_home_leg: bool,
    household_col: str = "H_ID", person_col: str = "P_ID", trip_col: str = "W_ID",
) -> pd.DataFrame:
    """``wege`` reduced to the legs the trip build actually turns into plan legs.

    Applies :func:`rbw_leg_mask` and then :func:`leading_arrive_home_leg_index`, in the SAME
    order :func:`expand_persons_to_trips` applies them (the second rule reads "the person's first
    remaining leg", so the order is load-bearing). Every consumer that must reason about the
    realised plan on the RAW Wege table -- the ``education_flag`` seed's passive-escort pairing
    (``mid.participation``) and the committed-reference derivation
    (``scripts/derive_escort_w_zweck_split.py``) -- goes through this function instead of
    re-implementing the two rules, so a seed or a pinned reference cannot describe a different
    day than the plan (issue #372 fix round 1, controller rulings C-R12 / IMPORTANT 3).

    Does NOT log the emptied-donor counters :func:`expand_persons_to_trips` reports: those are
    about the SYNTHETIC persons' plans and need a persons frame, which the seed/reference callers
    do not have here. Returns a filtered view/copy; ``wege`` is not mutated.
    """
    out = wege
    if exclude_rbw_legs:
        out = out[~rbw_leg_mask(out)]
    if drop_leading_arrive_home_leg:
        out = out.drop(index=leading_arrive_home_leg_index(
            out, household_col=household_col, person_col=person_col, trip_col=trip_col))
    return out


#: Bool column of the trip table (issue #709, shift days, ADR-0219): True on a trip whose MiD leg goes
#: to the OWN workplace (``W_ZWECK == OWN_WORKPLACE_W_ZWECK``). The purpose ``work`` also covers business
#: trips (``W_ZWECK`` 2), so the work-time classes of the trip table read this marker instead. False
#: on a trip known not to go there and on a synthetic return (``plan_validation._append_return_home``).
#: Never missing: a lost marker raises (:func:`require_own_workplace_marker`) rather than reading as
#: False, which would turn a fault into a plausible class ``other``.
OWN_WORKPLACE_COLUMN = "to_own_workplace"
#: MiD codeplan ``W_ZWECK`` 1 (the trip to the own workplace; ``PURPOSE_BY_W_ZWECK`` maps it to
#: ``work`` together with the business trip, 2). The same code as
#: ``braunschweig.calibration.work_time_classes.MID_WORK_CODE``; not imported from there, so that
#: module stays out of the synpp hash closure of every stage that imports the trip build.
#: tests/test_work_time_class_control.py ties the two.
OWN_WORKPLACE_W_ZWECK = 1


def own_workplace_marker(wege: pd.DataFrame, *, zweck_col: str = "W_ZWECK") -> pd.Series:
    """The :data:`OWN_WORKPLACE_COLUMN` values of MiD legs: ``zweck_col == OWN_WORKPLACE_W_ZWECK`` as bool.

    Raises ``KeyError`` when ``zweck_col`` is absent and ``ValueError`` when a leg has no readable
    purpose code: such a leg cannot be said not to go to the own workplace.
    """
    if zweck_col not in wege.columns:
        raise KeyError(f"[popsim.trips] the own-workplace marker needs the MiD Wege column '{zweck_col}'")
    codes = pd.to_numeric(wege[zweck_col], errors="coerce")
    n_missing = int(codes.isna().sum())
    if n_missing:
        raise ValueError(
            f"[popsim.trips] {n_missing} leg(s) have no readable {zweck_col}; the own-workplace "
            "marker is never read as False for an unknown purpose")
    return (codes == OWN_WORKPLACE_W_ZWECK).astype(bool)


def _require_trip_marker(table: pd.DataFrame, column: str, *, where: str) -> pd.Series:
    """``table[column]`` as bool; raises ``ValueError`` naming ``where`` when the column is absent or
    holds a missing or non-boolean value (a marker of the trip build lost on the way)."""
    if column not in table.columns:
        raise ValueError(
            f"{where}: the trip table has no '{column}' column; the trip build always "
            "writes it, so it was lost upstream (issue #709, ADR-0219)")
    values = table[column]
    n_missing = int(values.isna().sum())
    if n_missing:
        raise ValueError(
            f"{where}: {n_missing} trip(s) have a missing '{column}' value; the marker "
            "must be True or False on every trip and is never read as False (issue #709, ADR-0219)")
    if pd.api.types.is_bool_dtype(values.dtype):
        # Vectorised path: a numpy bool column cannot hold another value, and a nullable 'boolean' column was
        # checked for NA above; the per-row check below is for object columns (0/1 ints, mixed values).
        return values.astype(bool)
    bad = values[~values.map(lambda v: isinstance(v, (bool, np.bool_)) or v in (0, 1))]
    if len(bad):
        raise ValueError(
            f"{where}: '{column}' has non-boolean value(s) "
            f"{bad.astype(str).value_counts().to_dict()}")
    return values.astype(bool)


def require_own_workplace_marker(table: pd.DataFrame, *, where: str) -> pd.Series:
    """The :data:`OWN_WORKPLACE_COLUMN` of ``table`` as bool; raises ``ValueError`` naming ``where``
    when the column is absent or holds a missing or non-boolean value (a marker lost on the way)."""
    return _require_trip_marker(table, OWN_WORKPLACE_COLUMN, where=where)


#: Bool column of the trip table (issue #709, shift days, ADR-0219 decision 2): True on a trip whose
#: IMMEDIATE successor in the donor's raw MiD diary (the raw leg with the next greater ``W_ID``) was
#: dropped by the trip build (:func:`legs_kept_by_the_trip_build`: an rbW summary leg, a leading
#: arrive-home leg). A stay at the own workplace opened by such a trip has lost its closing leg, so
#: neither the next KEPT trip (possibly hours later) nor the end of the day may close it: the
#: work-time classes censor it (``work_time_classes.stays_from_mid_legs`` for the PopulationSim seed,
#: ``work_time_classes.stays_from_trip_table`` for the reporting day; one rule). The SAME name and
#: meaning as the column :func:`mark_dropped_followers` writes on the seed's MiD legs. False on a
#: synthetic return (``plan_validation._append_return_home``). Never missing: a lost marker raises
#: (:func:`require_followed_by_dropped_leg_marker`) rather than reading as False, which would turn a
#: censored stay back into an evening or late day.
FOLLOWED_BY_DROPPED_LEG_COLUMN = "followed_by_dropped_leg"


def require_followed_by_dropped_leg_marker(table: pd.DataFrame, *, where: str) -> pd.Series:
    """The :data:`FOLLOWED_BY_DROPPED_LEG_COLUMN` of ``table`` as bool; raises ``ValueError`` naming
    ``where`` when the column is absent or holds a missing or non-boolean value."""
    return _require_trip_marker(table, FOLLOWED_BY_DROPPED_LEG_COLUMN, where=where)


#: Bool column of the trip table (issue #709, shift days, ADR-0219 "Known limit (imputed times)"): True on a trip
#: with at least one time written by the coded-time imputation of the trip build (cascade stage A,
#: :func:`_impute_nan_time_unfixable`; it keeps every readable time and marks only the legs it imputes, or every leg
#: of a person whose whole chain it rewrites, the rule of ``time_imputation.plan_chain_imputation``), so that trip
#: is no reported observation. The work-time classes read an imputed trip as unreadable
#: (``work_time_classes.stay_outcomes``), and the PopulationSim seed marks the same MiD legs with the same column
#: (:func:`mark_time_imputed_legs`, one predicate :func:`legs_with_imputed_times`), so both censor the same stays.
#: False on a trip with the reported MiD times and on a synthetic return
#: (``plan_validation._append_return_home``; ``is_synthetic_closure`` marks its invented times). A chain copied by
#: the attribute-matched replacement (stage B) keeps the donor chain's values. Never missing: a lost marker raises
#: (:func:`require_time_imputed_marker`) rather than reading as False, which would turn an imputed time back into an
#: observed shift.
TIME_IMPUTED_COLUMN = "time_imputed"


def require_time_imputed_marker(table: pd.DataFrame, *, where: str) -> pd.Series:
    """The :data:`TIME_IMPUTED_COLUMN` of ``table`` as bool; raises ``ValueError`` naming ``where`` when the
    column is absent or holds a missing or non-boolean value."""
    return _require_trip_marker(table, TIME_IMPUTED_COLUMN, where=where)


def legs_with_imputed_times(person_keys: pd.DataFrame, diary_order, departure_s, arrival_s, wegmin_minutes,
                            next_day_flags=None, *, max_plan_time_seconds: float,
                            mode: str | None = None) -> np.ndarray:
    """Bool per row: the trip build's coded-time imputation (cascade stage A) writes at least one time of this leg.

    The ONE predicate of the imputed legs, shared by :func:`_impute_nan_time_unfixable` (which rows of the trip
    table get :data:`TIME_IMPUTED_COLUMN`) and the PopulationSim seed (:func:`mark_time_imputed_legs`), so both
    censor the same stays (ADR-0219, "Known limit (imputed times)"). Per person, in ``diary_order``, it applies
    ``time_imputation.plan_chain_imputation``: the legs without both times of a person whose readable times stage
    A keeps, every leg of a person whose whole chain it rewrites (a fully coded chain, or the fallback the rule
    decides from the readable times, the own durations and the activity floor, without a random draw). A person
    whose chain stage A cannot impute goes to the stage-B replacement, which gives the person another donor's
    chain; this predicate marks that person's legs as for the whole-chain rewrite.

    Parameters
    ----------
    person_keys:
        One column per person key, aligned with the times.
    diary_order:
        Within-person leg order (MiD ``W_ID``).
    departure_s, arrival_s:
        Reported clock seconds after midnight (NaN = unreadable), as ``time_imputation.chain_evidence`` reads
        them on both sides.
    wegmin_minutes:
        Own leg duration ``wegmin_imp1`` in minutes.
    next_day_flags:
        MiD ``W_FOLGETAG`` as ``work_time_classes.mid_next_day_flags`` gives it (the day evidence of the clocks;
        ``time_imputation.chain_evidence``).
    max_plan_time_seconds:
        The plan bound of the trip build's ``PlanValidator``.
    mode:
        The stage-A mode (config key ``braunschweig.population.popsim.time_imputation_mode``); ``None`` =
        ``time_imputation.MODE_KEEP_READABLE``. In ``whole_chain`` every leg of a person with an unreadable leg is
        marked (the chain is rewritten whole).
    """
    from braunschweig.popsim.time_imputation import MODE_KEEP_READABLE, plan_chain_imputation

    mode = MODE_KEEP_READABLE if mode is None else mode

    departure_s = np.asarray(departure_s, dtype=float)
    arrival_s = np.asarray(arrival_s, dtype=float)
    wegmin_minutes = np.asarray(wegmin_minutes, dtype=float)
    next_day_flags = (np.full(len(departure_s), np.nan) if next_day_flags is None
                      else np.asarray(next_day_flags, dtype=float))
    out = np.zeros(len(departure_s), dtype=bool)
    unreadable = np.isnan(departure_s) | np.isnan(arrival_s)
    if not unreadable.any():
        return out
    keys = list(person_keys.columns)
    frame = person_keys.reset_index(drop=True).assign(
        _order=np.asarray(diary_order), _position=np.arange(len(out)), _unreadable=unreadable)
    affected = frame.groupby(keys, dropna=False)["_unreadable"].transform("any").to_numpy(dtype=bool)
    frame = frame[affected].sort_values(keys + ["_order"], kind="stable")
    # One block of consecutive rows per person (sorted by the keys above).
    person_codes = frame.groupby(keys, sort=False, dropna=False).ngroup().to_numpy()
    blocks = np.split(frame["_position"].to_numpy(), np.flatnonzero(np.diff(person_codes)) + 1)
    for positions in blocks:
        out[positions] = plan_chain_imputation(
            departure_s[positions], arrival_s[positions], wegmin_minutes[positions], next_day_flags[positions],
            max_plan_time_seconds=max_plan_time_seconds, mode=mode).imputed_legs
    return out


def mark_time_imputed_legs(kept_legs: pd.DataFrame, *, household_col: str = "H_ID",
                           person_col: str = "P_ID", trip_col: str = "W_ID",
                           max_plan_time_seconds: float | None = None,
                           time_imputation_mode: str | None = None) -> pd.DataFrame:
    """``kept_legs`` (the legs :func:`legs_kept_by_the_trip_build` returned) plus the bool column
    :data:`TIME_IMPUTED_COLUMN`: True on every leg the trip build's coded-time imputation writes a time of
    (:func:`legs_with_imputed_times` on the evidence ``time_imputation.chain_evidence`` reads, the reported clocks
    ``W_SZS/W_SZM`` and ``W_AZS/W_AZM`` and the next-day flag ``W_FOLGETAG``, the same reading the trip build's
    stage A makes of the same MiD columns on the trip table, and on ``wegmin_imp1``). The seed's counterpart of the
    trip table's marker, as :func:`mark_dropped_followers` is of ``followed_by_dropped_leg``.

    ``max_plan_time_seconds`` defaults to ``plan_validation.MAX_PLAN_TIME_SECONDS``, the bound of the trip build's
    validator. Without a ``wegmin_imp1`` column (not an MiD delivery) no leg can be filled, so every person with an
    unreadable leg is marked whole, as the trip build (which then skips stage A) leaves it to the replacement;
    that case is logged as a warning."""
    from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS
    from braunschweig.popsim.time_imputation import chain_evidence

    bound_s = float(MAX_PLAN_TIME_SECONDS if max_plan_time_seconds is None else max_plan_time_seconds)
    out = kept_legs.copy()
    departure, arrival, next_day_flags, _source = chain_evidence(out)
    departure_s, arrival_s = departure.to_numpy(), arrival.to_numpy()
    unreadable = np.isnan(departure_s) | np.isnan(arrival_s)
    if "wegmin_imp1" in out.columns:
        wegmin_minutes = out["wegmin_imp1"].astype(float).to_numpy()
    else:
        wegmin_minutes = np.full(len(out), np.nan)
        if unreadable.any():
            logger.warning("[popsim.trips] MiD legs carry no 'wegmin_imp1': no unreadable time can be filled, so "
                           "every leg of a person with one of the %d unreadable legs is marked %s",
                           int(unreadable.sum()), TIME_IMPUTED_COLUMN)
    out[TIME_IMPUTED_COLUMN] = legs_with_imputed_times(
        out[[household_col, person_col]], out[trip_col].to_numpy(), departure_s, arrival_s, wegmin_minutes,
        next_day_flags.to_numpy(), max_plan_time_seconds=bound_s, mode=time_imputation_mode)
    keys = [household_col, person_col]
    n_persons = int(out[keys].drop_duplicates().shape[0])
    n_unreadable = int(out.loc[unreadable, keys].drop_duplicates().shape[0])
    marked_persons = out.loc[out[TIME_IMPUTED_COLUMN], keys].drop_duplicates()
    readable_marked = out[TIME_IMPUTED_COLUMN].to_numpy() & ~unreadable
    n_whole = int(out.loc[readable_marked, keys].drop_duplicates().shape[0])
    logger.info("[popsim.trips] MiD legs: %d of %d persons (%.1f%%) have a kept leg without both clock times; %d "
                "legs of %d persons are marked %s (the legs stage A imputes; for %d persons whose whole chain it "
                "rewrites, their readable legs too)", n_unreadable, n_persons,
                100.0 * n_unreadable / n_persons if n_persons else 0.0, int(out[TIME_IMPUTED_COLUMN].sum()),
                len(marked_persons), TIME_IMPUTED_COLUMN, n_whole)
    return out


def mark_dropped_followers(raw_legs: pd.DataFrame, kept_legs: pd.DataFrame, *,
                           household_col: str = "H_ID", person_col: str = "P_ID",
                           trip_col: str = "W_ID") -> pd.DataFrame:
    """``kept_legs`` plus the bool column :data:`FOLLOWED_BY_DROPPED_LEG_COLUMN`.

    The ONE definition of "the immediate raw successor of this leg was dropped", used by the
    PopulationSim seed (``mid.participation.derive_work_time_class_seed``) and by the trip build
    (:func:`build_trip_table`), so the seed and the reporting day censor the same stays.

    True when the IMMEDIATE successor of the leg in the person's raw diary (the raw leg with the
    next greater ``trip_col``) is not in ``kept_legs``: the trip build dropped it (rbW summary
    leg, leading arrive-home leg, ...). A stay opened by such a leg has lost its closing leg, so
    the next KEPT leg (possibly hours later) must not close it (ADR-0219 decision 2). A dropped
    leg further down the diary does not mark the leg: its immediate successor still closes the
    stay. A kept leg without any kept successor but with a later dropped leg is always marked,
    because its immediate successor is then dropped. Must be computed on the RAW legs before the
    filter result is used, because the filtered frame alone no longer shows what was dropped.

    Parameters
    ----------
    raw_legs:
        The MiD legs before :func:`legs_kept_by_the_trip_build`.
    kept_legs:
        The legs that function returned (a subset of ``raw_legs`` by the three key columns); a
        kept leg that is not among the raw legs raises.
    """
    keys = [household_col, person_col, trip_col]
    person = [household_col, person_col]
    kept_keys = kept_legs[keys].drop_duplicates()
    raw_keys = raw_legs[keys].drop_duplicates()
    marked = raw_keys.merge(kept_keys, on=keys, how="left", indicator=True)
    marked["_kept"] = marked["_merge"] == "both"
    dropped = marked[~marked["_kept"]]
    marked = marked.sort_values(keys, kind="stable").reset_index(drop=True)
    # The raw successor's kept state; the person's last raw leg has no successor (NaN -> False).
    next_kept = marked.groupby(person, dropna=False)["_kept"].shift(-1)
    marked[FOLLOWED_BY_DROPPED_LEG_COLUMN] = next_kept.eq(False)
    out = kept_legs.copy()
    joined = out[keys].merge(marked[keys + [FOLLOWED_BY_DROPPED_LEG_COLUMN]], on=keys, how="left")
    n_unknown = int(joined[FOLLOWED_BY_DROPPED_LEG_COLUMN].isna().sum())
    if n_unknown:
        raise ValueError(
            f"[popsim.trips] mark_dropped_followers: {n_unknown} kept leg(s) are not among the raw "
            f"legs by {keys}; the kept legs must be a subset of the raw legs")
    out[FOLLOWED_BY_DROPPED_LEG_COLUMN] = joined[FOLLOWED_BY_DROPPED_LEG_COLUMN].astype(bool).to_numpy()
    logger.info("[popsim.trips] MiD legs: %d raw, %d kept, %d dropped; %d kept legs are "
                "followed by a dropped leg", len(raw_keys), len(kept_keys), len(dropped),
                int(out[FOLLOWED_BY_DROPPED_LEG_COLUMN].sum()))
    return out


def _followed_by_dropped_leg(trips: pd.DataFrame, mid_wege: pd.DataFrame, *, exclude_rbw_legs: bool,
                             drop_leading_arrive_home_leg: bool, household_col: str, person_col: str,
                             trip_col: str) -> np.ndarray:
    """The :data:`FOLLOWED_BY_DROPPED_LEG_COLUMN` values of the joined trip rows of ``trips``.

    Marks the raw ``mid_wege`` with :func:`mark_dropped_followers` against the legs the trip build
    keeps (:func:`legs_kept_by_the_trip_build` with the same two rules as
    :func:`expand_persons_to_trips`) and joins the marker on the donor keys
    ``(household_col, person_col, trip_col)`` the trip rows carry. A trip row without a marker
    raises: its leg is not a kept leg of the raw diary, so the join and the drop rules disagree.
    """
    keys = [household_col, person_col, trip_col]
    kept = legs_kept_by_the_trip_build(
        mid_wege, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        household_col=household_col, person_col=person_col, trip_col=trip_col)
    marked = mark_dropped_followers(mid_wege, kept[keys], household_col=household_col,
                                    person_col=person_col, trip_col=trip_col)
    joined = trips[keys].merge(marked.drop_duplicates(subset=keys), on=keys, how="left")
    n_missing = int(joined[FOLLOWED_BY_DROPPED_LEG_COLUMN].isna().sum())
    if n_missing or len(joined) != len(trips):
        raise ValueError(
            f"[popsim.trips] {n_missing} of {len(trips)} trip row(s) found no kept MiD leg by {keys} "
            f"for '{FOLLOWED_BY_DROPPED_LEG_COLUMN}'; the trip join and the drop rules of "
            "legs_kept_by_the_trip_build disagree")
    return joined[FOLLOWED_BY_DROPPED_LEG_COLUMN].astype(bool).to_numpy()


#: The model's ONE weekday definition: the SAME day filter the PopulationSim seed applies
#: (``seed.MID_SEED_COLUMNS.day_filter_values``, the MiD ``kernwo`` core-week codes; the seed
#: module's own alias for the value set is ``seed.WEEKDAY_KERNWO``). Read from the seed rather
#: than re-typed, so a change to the model's weekday universe cannot leave a second, silently
#: stale copy behind. Every MiD-based estimation of a WEEKDAY quantity uses this universe
#: (issue #373, ADR-0116).
WEEKDAY_DIARY_KERNWO = tuple(MID_SEED_COLUMNS.day_filter_values)

#: The two MiD Wege columns the weekday diary universe is defined on: the reporting-day code and
#: the rbW summary flag. Single source for both names -- the universe helpers check exactly these
#: (the first one overridable per call) and RAISE naming the missing one, so a delivery that
#: cannot express the universe fails instead of silently widening it.
WEEKDAY_DIARY_COLUMNS = ("kernwo", "W_RBW")


def weekday_diary_leg_mask(wege: pd.DataFrame, *, kernwo_col: str = "kernwo") -> pd.Series:
    """Boolean mask of the legs that form the WEEKDAY DIARY universe.

    True where the reporting day is in :data:`WEEKDAY_DIARY_KERNWO` AND the leg is not an rbW
    summary record (:func:`rbw_leg_mask`). This is the ONE definition of "the leg universe of
    one synthetic weekday" (issue #373, ADR-0116), shared by the secondary distance layers
    (``braunschweig.popsim.distance_distributions``), the three MiD-based subtype deciders
    (``braunschweig.synthesis.locations.secondary_chainsolvers.deciders``) and the two committed
    MiD reference extractions (``scripts/extract_mid_w_zwd_groups.py``,
    ``scripts/extract_mid_w_zweck_hwzweck1.py``), so a reference and the estimation it is
    compared against can never describe different days.

    ``kernwo_col`` values are coerced to numeric (a CSV delivery may hand the codes over as
    text); an uncoercible value counts as NOT weekday rather than raising, because a leg whose
    reporting day cannot be read must not be admitted to a weekday universe.

    Raises ``ValueError`` naming the column when ``kernwo_col`` or ``W_RBW`` is absent: the
    universe must never be applied silently to a frame that cannot express it (a missing
    ``kernwo`` would otherwise read as "every leg is a weekday leg").
    """
    is_weekday, is_rbw = _weekday_and_rbw_masks(wege, kernwo_col=kernwo_col)
    return is_weekday & ~is_rbw


def _weekday_and_rbw_masks(wege: pd.DataFrame, *, kernwo_col: str) -> tuple:
    """``(is_weekday, is_rbw)`` for the weekday diary universe -- the ONE place both are built.

    Kept private and shared by :func:`weekday_diary_leg_mask` and
    :func:`restrict_to_weekday_diary_legs` so the universe rule is expressed once and each
    caller walks the frame once: the public mask needs the conjunction, the logging wrapper
    needs the two drop reasons separately.
    """
    rbw_col = WEEKDAY_DIARY_COLUMNS[1]          # the rbW summary flag of the universe
    universe_columns = (kernwo_col, rbw_col)
    for column in universe_columns:
        if column not in wege.columns:
            raise ValueError(
                f"[popsim.trips] the weekday diary universe needs the MiD Wege column "
                f"{column!r} (universe columns: {universe_columns}); it is absent from "
                f"the frame (present: {list(wege.columns[:20])} ...)."
            )
    is_weekday = pd.to_numeric(wege[kernwo_col], errors="coerce").isin(WEEKDAY_DIARY_KERNWO)
    return is_weekday, rbw_leg_mask(wege, rbw_col=rbw_col)


def restrict_to_weekday_diary_legs(wege: pd.DataFrame, *, log_tag: str) -> pd.DataFrame:
    """``wege`` reduced to the weekday diary universe, with the kept rate logged.

    Applies :func:`weekday_diary_leg_mask` and logs ``kept n/total (rate)`` together with the
    two drop reasons at INFO -- a filter that shrinks an estimation universe must never be
    silent (CLAUDE.md "Fallback transparency"). The two reasons PARTITION the dropped legs:
    ``non-weekday`` counts every leg outside the day filter (rbW or not) and ``rbW`` counts the
    weekday legs dropped for being summary records, so kept + non-weekday + rbW == total.

    Raises ``ValueError`` when nothing is kept: a stage that would estimate on an empty frame
    must stop rather than fall back to something else (an empty result here means the delivery's
    ``kernwo`` / ``W_RBW`` contents are not what the universe assumes).

    Returns a filtered view/copy; ``wege`` is not mutated.
    """
    # One pass: the shared helper builds both masks (and raises when a universe column is
    # absent), the conjunction is the universe and the two complements are the drop reasons.
    is_weekday, is_rbw = _weekday_and_rbw_masks(wege, kernwo_col="kernwo")
    mask = is_weekday & ~is_rbw
    n_total = len(wege)
    n_kept = int(mask.sum())
    n_non_weekday = int((~is_weekday).sum())
    n_rbw = int((is_weekday & is_rbw).sum())
    logger.info(
        "%s weekday diary universe: kept %d/%d legs (%.1f%%); dropped %d non-weekday "
        "(kernwo outside %s), %d rbW summary records",
        log_tag, n_kept, n_total, 100.0 * n_kept / n_total if n_total else float("nan"),
        n_non_weekday, list(WEEKDAY_DIARY_KERNWO), n_rbw,
    )
    if n_kept == 0:
        raise ValueError(
            f"{log_tag} the weekday diary universe is EMPTY: none of {n_total} legs is a "
            f"weekday (kernwo in {list(WEEKDAY_DIARY_KERNWO)}) non-rbW leg; check the kernwo "
            "and W_RBW contents of the MiD delivery."
        )
    return wege[mask]


def passive_purpose_for_pairs(adult_codes, *, escort_passive_education: bool,
                              w_zweck_10_as_leisure: bool) -> np.ndarray:
    """The passive escort legs' purposes, derived from their paired adults' ``W_ZWECK`` codes.

    Pure vectorised lookup over :data:`PASSIVE_PURPOSE_BY_ADULT_W_ZWECK` with the two
    flag-dependent codes resolved on top (see that mapping's own documentation):
    :data:`ADULT_ESCORT_W_ZWECK` keeps the existing passive rule and
    :data:`W_ZWECK_OTHER_CODE` follows ``w_zweck_10_as_leisure``.

    Args:
        adult_codes: the paired adult legs' ``W_ZWECK`` codes, one per passive leg. Any
            array-like of integer-coercible codes.
        escort_passive_education: the value of the ``escort_passive_education`` trip-build flag
            for THIS run; decides what a child paired with an ACTIVE escort leg becomes
            (``"education"`` when on, ``"escort"`` otherwise).
        w_zweck_10_as_leisure: the value of the ``w_zweck_10_as_leisure`` trip-build flag for
            THIS run (issue #373, ADR-0111); decides what a child paired with an adult code-10
            leg becomes.

    Returns:
        ``np.ndarray`` of purpose strings, one per input code, in input order.

    A code outside the table -- including a MISSING one -- falls back to :data:`DEFAULT_PURPOSE`,
    COUNTED and NAMED in a warning (CLAUDE.md fallback transparency): every code the codeplan
    documents is mapped, so an unknown code means a NEW MiD code that must be added explicitly.

    ``explicit_round_trip_purposes`` is deliberately NOT threaded in: it is True in production
    and inert there, and its pre-#241 arm would send the ADULT's own leg for W_ZWECK 14/15/16
    back to ``"other"`` while this table still gives the child ``"leisure"`` -- an asymmetry that
    only matters on that A/B arm. ``braunschweig.popsim.trips_stage.configure`` therefore refuses
    the False arm until this function, the other-subtype decider and the leisure participation
    seed read the flag too.
    """
    # to_numeric(errors="coerce"), NOT astype(int): a NaN adult code (an unpaired row slipping
    # in, or a delivery with a blank W_ZWECK) would otherwise raise IntCastingNaNError instead of
    # reaching the counted, named fallback this function's contract promises.
    codes = pd.to_numeric(pd.Series(np.asarray(adult_codes)), errors="coerce")
    passive_rule = "education" if escort_passive_education else "escort"
    purpose = codes.map(PASSIVE_PURPOSE_BY_ADULT_W_ZWECK)
    purpose = purpose.where(codes != ADULT_ESCORT_W_ZWECK, passive_rule)
    purpose = purpose.where(codes != W_ZWECK_OTHER_CODE,
                            LEISURE_PURPOSE if w_zweck_10_as_leisure else DEFAULT_PURPOSE)
    unknown = purpose.isna()
    if bool(unknown.any()):
        # dropna() before sorting: a NaN code cannot be compared with an int, and it is reported
        # by its own count rather than as a sortable "code".
        # int(): to_numeric yields float64 as soon as one code is missing, and a codeplan code
        # reported as "77.0" reads like a different value than the "77" the codeplan documents.
        unknown_codes = sorted(int(code) for code in codes[unknown].dropna().unique())
        n_missing = int(codes[unknown].isna().sum())
        logger.warning(
            "[popsim.trips] passive pairing: adult W_ZWECK code(s) %s are not in "
            "PASSIVE_PURPOSE_BY_ADULT_W_ZWECK (plus %d leg(s) with no adult code at all); "
            "%d legs fall back to %r",
            unknown_codes, n_missing, int(unknown.sum()), DEFAULT_PURPOSE)
    return purpose.fillna(DEFAULT_PURPOSE).to_numpy()


def leisure_w_zweck_codes(*, w_zweck_10_as_leisure: bool) -> frozenset:
    """The W_ZWECK codes that mean 'leisure' under the active flags (single source for seeds and plans)."""
    codes = {code for code, purpose in PURPOSE_BY_W_ZWECK.items() if purpose == LEISURE_PURPOSE}
    if w_zweck_10_as_leisure:
        codes.add(W_ZWECK_OTHER_CODE)
    return frozenset(codes)


# MiD hvm_imp (imputed Hauptverkehrsmittel; handbook Kap. 4.2 mandates the
# imputed variant) -> eqasim canonical mode. hvm_imp is fully imputed (codes
# 1..5 only); any other code is a data/contract error and raises.
# 1 zu Fuss -> walk; 2 Fahrrad -> bicycle (canonical eqasim mode, not "bike");
# 3 MIV-Mitfahrer -> car_passenger; 4 MIV-Fahrer -> car; 5 OEPV -> pt.
MODE_BY_HVM = {
    1: "walk",
    2: "bicycle",
    3: "car_passenger",
    4: "car",
    5: "pt",
}


def map_purpose(wege: pd.DataFrame, *, zweck_col: str = "W_ZWECK",
                escort_purpose: bool = False,
                escort_passive_education: bool = False,
                explicit_round_trip_purposes: bool = True,
                w_zweck_10_as_leisure: bool = False,
                escort_passive_from_adult: bool = False,
                passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
                passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
                pairing_candidate_mask: pd.Series | None = None,
                ) -> pd.DataFrame:
    """Add the eqasim activity ``purpose`` from MiD ``W_ZWECK``.

    When ``escort_purpose`` is True (issue #201), W_ZWECK codes in
    ``ESCORT_W_ZWECK`` map to the dedicated ``"escort"`` purpose instead of
    ``"other"``; the override is applied on top of ``PURPOSE_BY_W_ZWECK`` so the
    OFF path stays byte-identical. The escort share is logged (W_GEW-weighted
    when the weight column is present) -- no silent re-mapping.

    When ``escort_passive_education`` is ALSO True (issue #256), the PASSIVE
    side of the escort pair (W_ZWECK 13 -- the escorted person's own leg) is
    relabelled to ``"education"`` instead of ``"escort"``: it is the child's own
    trip to their assigned Kita/school (anchored there downstream by the
    plan-based ``has_education_trip`` primary-location machinery, which covers
    both chain sides), not an escort trip in its own right. The ACTIVE side
    (W_ZWECK 6 -- the escorting adult's leg) keeps mapping to ``"escort"``.
    Requires ``escort_purpose`` to also be True (raises ``ValueError``
    otherwise, checked before the escort-specific remapping); default False
    keeps the #201 behaviour -- including the exact log line -- byte-identical.

    Parameters
    ----------
    wege:
        MiD Wege with at least ``zweck_col``. ``W_GEW`` (trip weight), if
        present, is used to log a weighted escort/passive share.
    zweck_col:
        Name of the MiD W_ZWECK column.
    escort_purpose:
        If True (issue #201), map ``ESCORT_W_ZWECK`` codes to ``"escort"``.
    escort_passive_education:
        If True (issue #256), further relabel the passive leg (W_ZWECK 13) to
        ``"education"``. Requires ``escort_purpose=True``.
    w_zweck_10_as_leisure:
        If True (issue #373, ADR-0111), remap W_ZWECK 10 ("anderer Zweck") to
        ``"leisure"`` instead of ``"other"``, following MiD's own hwzweck1
        fold (100 % of code-10 legs fold to 6 Freizeit; see the committed
        evidence table ``mid2023_w_zweck_by_hwzweck1.csv``). Default False
        keeps every existing caller byte-identical; the production value is set
        in ``configs/base_bs.yml``.
    escort_passive_from_adult:
        If True (issue #372, ADR-0112), a PAIRED passive escort leg (W_ZWECK
        13) takes the purpose derived from the accompanying adult's W_ZWECK
        (``passive_purpose_for_pairs`` over the pairing
        ``braunschweig.popsim.escort_pairing.pair_passive_legs`` finds)
        instead of the flat ``escort_passive_education`` relabel: the child is
        wherever the adult went, which is their own Kita/school for only ~21 %
        of the legs. An UNPAIRED passive leg keeps the existing mapping (the
        ``escort_passive_education`` rule), and the paired/unpaired split is
        logged. Requires ``escort_purpose=True`` (and, for the "education"
        reading of the adult's own escort leg, ``escort_passive_education``).
        Default False keeps every existing caller byte-identical, INCLUDING
        the output columns (the pairing columns are added only when the flag
        is on).
    passive_pair_max_gap_minutes:
        Maximum |departure-time gap| in MINUTES for a passive leg to count as
        paired with an adult leg; forwarded verbatim to ``pair_passive_legs``.
        Inert unless ``escort_passive_from_adult`` is True. Default
        :data:`DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES`.
    passive_pair_adult_min_age_years:
        Minimum age in YEARS (MiD ``HP_ALTER``) a household member must have for
        their leg to count as a candidate escorting adult; forwarded verbatim to
        ``pair_passive_legs`` as ``adult_min_age``. Unit: years; valid range
        > 0. Inert unless ``escort_passive_from_adult`` is True. Default
        :data:`DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS` (18, legal adulthood --
        the value this pairing used before the floor became configurable).
    pairing_candidate_mask:
        Issue #373 task 2 (ruling C-R20/C-R21). Optional boolean ``pd.Series``,
        indexed IDENTICALLY to ``wege`` (raises ``ValueError`` otherwise),
        restricting which legs the passive-escort PAIRING may consider -- as
        both a possible passive leg AND a possible candidate adult leg -- to
        ``wege[pairing_candidate_mask]``. Inert unless
        ``escort_passive_from_adult`` is True.

        This caller (``braunschweig.popsim.trips_stage`` via
        ``expand_persons_to_trips``) already restricts ``wege`` to
        :func:`legs_kept_by_the_trip_build` BEFORE calling this function, so
        its own pairing naturally sees only the legs the plan will realise.
        A caller that must keep every leg in its OWN output -- for example
        ``braunschweig.popsim.distance_distributions``, whose distance pool
        must include every leg regardless of the trip build's leg-drop flags
        -- has no such pre-filter to rely on, so without this mask its pairing
        could pick a leg the plan never realises (an excluded rbW summary leg
        or a dropped leading arrive-home leg) as the nearest-in-time adult
        candidate, resolving a purpose the plan does not.

        A passive leg OUTSIDE the mask is not considered for pairing at all
        and keeps the existing passive rule (the ``escort_passive_education``
        relabel applied above), exactly like an UNPAIRED leg -- the mask
        narrows the universe the pairing runs on, it does not change what an
        excluded leg's purpose falls back to. The DISTANCE POOL (or whatever
        else the caller does with ``wege``) is entirely unaffected by this
        mask: only the pairing's candidate universe is restricted, every row
        of ``wege`` is still returned. Default ``None`` reproduces today's
        behaviour byte-identically (the pairing considers every row of
        ``wege``).

    Returns
    -------
    pd.DataFrame
        ``wege`` with an added ``purpose`` column, plus -- only when
        ``escort_passive_from_adult`` is True -- the
        ``escort_pairing.PAIRING_COLUMNS`` traceability columns (which adult
        leg each passive leg was paired with, and why an unpaired one was not).

    Raises
    ------
    ValueError
        If ``escort_passive_education`` or ``escort_passive_from_adult`` is
        True while ``escort_purpose`` is False (there is no passive side to
        split off without the dedicated escort purpose being active), or if
        ``escort_passive_from_adult`` is True and ``wege`` lacks a column the
        pairing needs.
    """
    out = wege.copy()
    codes = out[zweck_col]
    mapped = codes.map(PURPOSE_BY_W_ZWECK)

    # Coverage guard (issue #241, CLAUDE.md fallback transparency): a code the table does not
    # know still falls back to DEFAULT_PURPOSE -- dropping the leg would be worse -- but it is
    # now COUNTED and named. A new MiD edition adding a code must not pass unnoticed again.
    unmapped = mapped.isna()
    if bool(unmapped.any()):
        if "W_GEW" in out.columns:
            weights = out["W_GEW"].astype(float)
            total = float(weights.sum())
            share = float(weights[unmapped].sum() / total) if total else 0.0
            basis = "W_GEW-weighted"
        else:
            share = float(unmapped.mean())
            basis = "unweighted"
        logger.warning(
            "[popsim.trips] map_purpose: W_ZWECK code(s) %s are not in PURPOSE_BY_W_ZWECK "
            "and fall back to %r -- %d/%d legs (%.2f%% %s). Every code the codeplan "
            "documents is mapped, so this means a NEW code: add it to the table explicitly "
            "instead of leaving it to the fallback (issue #241).",
            sorted(set(codes[unmapped].dropna().tolist())), DEFAULT_PURPOSE,
            int(unmapped.sum()), len(out), 100.0 * share, basis,
        )
    out["purpose"] = mapped.fillna(DEFAULT_PURPOSE)

    if not explicit_round_trip_purposes:
        # Pre-#241 behaviour for the A/B: the round-trip leisure codes go back to "other".
        reverted = codes.isin(ROUND_TRIP_LEISURE_W_ZWECK)
        out.loc[reverted, "purpose"] = DEFAULT_PURPOSE
        logger.info(
            "[popsim.trips] explicit_round_trip_purposes OFF: W_ZWECK %s reverted to %r "
            "(%d legs) -- pre-#241 assignment for the A/B",
            sorted(ROUND_TRIP_LEISURE_W_ZWECK), DEFAULT_PURPOSE, int(reverted.sum()))
    if w_zweck_10_as_leisure:
        is_code_10 = codes == W_ZWECK_OTHER_CODE
        out.loc[is_code_10, "purpose"] = LEISURE_PURPOSE
        if "W_GEW" in out.columns:
            total_weight = float(out["W_GEW"].astype(float).sum())
            share = float(out.loc[is_code_10, "W_GEW"].astype(float).sum() / total_weight) if total_weight else 0.0
            basis = "W_GEW-weighted"
        else:
            share = float(is_code_10.mean()) if len(out) else 0.0
            basis = "unweighted"
        logger.info("[popsim.trips] w_zweck_10_as_leisure ON: W_ZWECK 10 'anderer Zweck' -> 'leisure' for %d/%d legs "
                    "(%.2f%% %s), following MiD's hwzweck1 fold (ADR-0111)",
                    int(is_code_10.sum()), len(out), 100.0 * share, basis)
    if escort_passive_education and not escort_purpose:
        raise ValueError(
            "[popsim.trips] escort_passive_education requires escort_purpose to be ON "
            "(without a dedicated escort purpose there is no passive side to split off)."
        )
    if escort_passive_from_adult and not escort_purpose:
        raise ValueError(
            "[popsim.trips] escort_passive_from_adult requires escort_purpose to be ON "
            "(without a dedicated escort purpose there is no passive side to re-derive "
            "from the accompanying adult's leg)."
        )
    if escort_purpose:
        escort_mask = out[zweck_col].isin(ESCORT_W_ZWECK)
        out.loc[escort_mask, "purpose"] = "escort"
        # 13 is the ONLY code in ESCORT_W_ZWECK currently classified passive; if a
        # future code is ever added to ESCORT_W_ZWECK it must be explicitly
        # classified active-or-passive here too, not silently assumed active.
        passive_mask = out[zweck_col] == 13
        if escort_passive_education:
            # Issue #256: W_ZWECK 13 is the escorted person's OWN (passive) leg --
            # 100% minors on the raw file. It becomes the child's own education
            # trip, anchored at their own assigned Kita/school by the plan-based
            # primary machinery (has_education_trip covers both chain sides).
            out.loc[passive_mask, "purpose"] = "education"
        if "W_GEW" in out.columns:
            weights = out["W_GEW"].astype(float)
            total = float(weights.sum())
            share_active = float(weights[escort_mask & ~passive_mask].sum() / total) if total else 0.0
            share_passive = float(weights[passive_mask].sum() / total) if total else 0.0
            basis = "W_GEW-weighted"
        else:
            share_active = float((escort_mask & ~passive_mask).mean()) if len(out) else 0.0
            share_passive = float(passive_mask.mean()) if len(out) else 0.0
            basis = "unweighted"
        if escort_passive_education:
            logger.info(
                "[popsim.trips] escort_passive_education ON: active W_ZWECK 6 -> "
                "'escort' %d legs (%.2f%% %s); passive W_ZWECK 13 -> 'education' "
                "%d legs (%.2f%%) at the child's own school.",
                int((escort_mask & ~passive_mask).sum()), 100.0 * share_active, basis,
                int(passive_mask.sum()), 100.0 * share_passive,
            )
        else:
            logger.info(
                "[popsim.trips] escort_purpose ON: %d/%d legs (%.2f%% %s) mapped to "
                "'escort' (W_ZWECK in %s)",
                int(escort_mask.sum()), len(out), 100.0 * (share_active + share_passive),
                basis, sorted(ESCORT_W_ZWECK),
            )
    if escort_passive_from_adult:
        # Runs AFTER the escort block on purpose: every code-13 leg has already received the
        # passive rule, so the block below only has to OVERWRITE the legs it could pair, and an
        # unpaired leg keeps that rule without any second code path deciding it.
        #
        # Imported HERE rather than at module level: escort_pairing imports mid_time_seconds
        # from THIS module, so a module-level import would be a cycle.
        from braunschweig.popsim.escort_pairing import (
            PAIRING_COLUMNS, PASSIVE_W_ZWECK, REQUIRED_COLUMNS, STATUS_PAIRED,
            pair_passive_legs,
        )
        if zweck_col != "W_ZWECK":
            raise ValueError(
                f"[popsim.trips] escort_passive_from_adult=True is only defined for the MiD "
                f"purpose column 'W_ZWECK' (got zweck_col={zweck_col!r}); the pairing reads "
                "W_ZWECK directly to find the accompanying adult's leg.")
        missing = [column for column in REQUIRED_COLUMNS if column not in out.columns]
        if missing:
            raise ValueError(
                f"[popsim.trips] escort_passive_from_adult=True requires the MiD Wege column(s) "
                f"{missing}, which this frame does not carry (has {sorted(out.columns)[:20]} ...). "
                "map_purpose is called on the RAW Wege frame (before the synthetic-person join), "
                "so the household id, the member's age and the departure time needed to find the "
                "accompanying adult's leg must all still be present; load them or set "
                "escort_passive_from_adult to False.")

        if pairing_candidate_mask is None:
            # Today's behaviour, kept BYTE-IDENTICAL: the pairing considers every leg in
            # `out` as both a possible passive leg and a possible candidate adult leg.
            paired_frame, pairing = pair_passive_legs(
                out, max_gap_minutes=passive_pair_max_gap_minutes,
                adult_min_age=passive_pair_adult_min_age_years)
            is_paired = (paired_frame["passive_pair_status"] == STATUS_PAIRED).to_numpy()
            out.loc[is_paired, "purpose"] = passive_purpose_for_pairs(
                paired_frame.loc[is_paired, "passive_pair_adult_w_zweck"],
                escort_passive_education=escort_passive_education,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure)
            # Carried as extras so a downstream analysis can see WHICH adult leg a child's
            # purpose came from, and why an unpaired leg kept the passive rule.
            for column in PAIRING_COLUMNS:
                out[column] = paired_frame[column].values
            n_paired = int(is_paired.sum())
            n_passive = int(pairing["n_passive"])
        else:
            # Issue #373 task 2 (ruling C-R20/C-R21): restrict the pairing's CANDIDATE
            # UNIVERSE -- both the passive legs it tries to pair and the adult legs it may
            # pair them with -- to pairing_candidate_mask, without dropping any row from
            # `out` itself (see the parameter's docstring above for why a caller like
            # distance_distributions.run needs this: it must keep every leg for its own
            # distance pool, but its pairing should agree with the trip build's about which
            # legs even exist to be paired).
            if not pairing_candidate_mask.index.equals(out.index):
                raise ValueError(
                    "[popsim.trips] escort_passive_from_adult: pairing_candidate_mask must "
                    "be indexed identically to the Wege frame passed to map_purpose (got a "
                    "mismatched index); the mask restricts which passive AND candidate-adult "
                    "legs the pairing considers, so a misaligned index would silently pair "
                    "the wrong rows.")
            # MINOR 7 fix (cleanup wave fix round): a duplicate-labelled index makes the
            # `.loc[paired_frame.index, column] = ...` assignment below raise an opaque pandas
            # error ("Must have equal len keys and value when setting with an iterable") --
            # fail loudly and name the count up front instead, since `.loc` by label requires
            # a unique index to mean what this function assumes it means.
            if out.index.has_duplicates:
                duplicate_labels = out.index[out.index.duplicated(keep=False)].unique()
                raise ValueError(
                    f"[popsim.trips] escort_passive_from_adult: the Wege frame's index has "
                    f"{len(duplicate_labels)} duplicate label(s) (e.g. "
                    f"{sorted(duplicate_labels.tolist())[:10]}); pairing_candidate_mask "
                    "restricts rows by index label via .loc, which requires a unique index. "
                    "Call reset_index(drop=True) on the Wege frame before map_purpose.")
            # MINOR 6 fix (cleanup wave fix round): pd.Series.astype(bool) casts NaN to True
            # (NaN is a nonzero float), which would silently ADD a leg to the pairing's
            # candidate universe instead of failing loudly -- fail before that cast can happen.
            if pairing_candidate_mask.isna().any():
                n_nan = int(pairing_candidate_mask.isna().sum())
                raise ValueError(
                    f"[popsim.trips] escort_passive_from_adult: pairing_candidate_mask has "
                    f"{n_nan} NaN value(s); astype(bool) would silently cast a NaN to True, "
                    "including that leg in the pairing's candidate universe by accident. "
                    "Every entry must be an actual True/False.")
            mask = pairing_candidate_mask.astype(bool)
            candidates = out.loc[mask]
            paired_frame, pairing = pair_passive_legs(
                candidates, max_gap_minutes=passive_pair_max_gap_minutes,
                adult_min_age=passive_pair_adult_min_age_years)
            paired_status = paired_frame["passive_pair_status"] == STATUS_PAIRED
            is_paired_series = pd.Series(False, index=out.index)
            is_paired_series.loc[paired_status.index[paired_status]] = True
            is_paired = is_paired_series.to_numpy()
            out.loc[is_paired, "purpose"] = passive_purpose_for_pairs(
                paired_frame.loc[paired_status, "passive_pair_adult_w_zweck"],
                escort_passive_education=escort_passive_education,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure)
            # Every leg OUTSIDE the mask was never considered for pairing at all -- its
            # PAIRING_COLUMNS stay NaN (like a leg the None-mask path never sees any
            # differently than an unpaired one), distinguishing "not considered" from
            # "considered but unpaired" only via the (still available) mask itself.
            for column in PAIRING_COLUMNS:
                out[column] = np.nan
            out["passive_pair_status"] = out["passive_pair_status"].astype(object)
            for column in PAIRING_COLUMNS:
                out.loc[paired_frame.index, column] = paired_frame[column].values
            n_paired = int(is_paired.sum())
            n_passive = int(pairing["n_passive"])
            n_passive_total = int((out[zweck_col] == PASSIVE_W_ZWECK).sum())
            n_outside_mask = n_passive_total - n_passive
            if n_outside_mask:
                logger.info(
                    "[popsim.trips] escort_passive_from_adult pairing_candidate_mask ON: %d/%d "
                    "passive legs (%.1f%%) sit OUTSIDE the pairing's candidate universe and are "
                    "not considered for pairing at all -- they keep the existing passive rule "
                    "(%r).",
                    n_outside_mask, n_passive_total,
                    100.0 * n_outside_mask / n_passive_total if n_passive_total else 0.0,
                    "education" if escort_passive_education else "escort",
                )
        # MINOR 5 fix (cleanup wave fix round): restrict the RATE denominator to the exact
        # same set n_paired/n_passive already count over -- the whole frame when
        # pairing_candidate_mask is None (today's behaviour, byte-identical: pairing_universe
        # is then all-True, so this is a no-op), or the mask itself otherwise. Computing
        # is_passive_leg over the WHOLE frame while n_passive came from pair_passive_legs'
        # OWN mask-internal count (the masked branch above) silently understated share_paired
        # whenever a passive leg outside the mask carried weight: that leg was never even a
        # pairing candidate, so it must not inflate the denominator of "share of the legs the
        # pairing actually considered that got paired".
        if pairing_candidate_mask is None:
            pairing_universe = np.ones(len(out), dtype=bool)
            universe_description = "in the Wege frame"
        else:
            pairing_universe = mask.to_numpy()
            universe_description = "inside the pairing's candidate universe"
        is_passive_leg = (out[zweck_col] == PASSIVE_W_ZWECK).to_numpy() & pairing_universe
        if "W_GEW" in out.columns:
            weights = out["W_GEW"].astype(float).to_numpy()
            passive_weight = float(weights[is_passive_leg].sum())
            share_paired = float(weights[is_paired].sum() / passive_weight) if passive_weight else 0.0
            basis = "W_GEW-weighted"
        else:
            share_paired = (n_paired / n_passive) if n_passive else 0.0
            basis = "unweighted"
        # The resulting purposes of the RELABELLED legs: a distribution collapsed onto a single
        # purpose is the signature of a broken pairing (e.g. every adult leg resolving to the
        # same code), which the count alone would not show.
        distribution = out.loc[is_paired, "purpose"].value_counts().to_dict()
        logger.info(
            "[popsim.trips] escort_passive_from_adult ON: %d/%d passive legs %s (%.2f%% %s) take "
            "the paired adult's purpose %s; %d unpaired legs keep the passive rule (%r). "
            "Pairing outcome: %s",
            n_paired, n_passive, universe_description, 100.0 * share_paired, basis, distribution,
            n_passive - n_paired, "education" if escort_passive_education else "escort",
            {key: value for key, value in pairing.items() if key != "share_paired"},
        )
    return out


def map_mode(wege: pd.DataFrame, *, hvm_col: str = "hvm_imp") -> pd.DataFrame:
    """Add the eqasim ``mode`` from MiD imputed main mode ``hvm_imp``.

    Raises on any unmapped code (no silent walk fallback)."""
    out = wege.copy()
    mapped = out[hvm_col].map(MODE_BY_HVM)
    if mapped.isna().any():
        bad = out.loc[mapped.isna(), hvm_col].value_counts().to_dict()
        raise ValueError(f"[popsim.trips] unmapped {hvm_col} codes: {bad}")
    out["mode"] = mapped
    return out


def mid_time_seconds(wege: pd.DataFrame, hour_col: str, minute_col: str) -> pd.Series:
    """Seconds since midnight from MiD hour + minute columns.

    The MiD Wege time fields (W_SZS/W_SZM/W_AZS/W_AZM) carry missing/design
    codes OUTSIDE the valid clock range, audited against the raw data: 99
    ("keine Angabe", item non-response) and 701 ("bei regelmaessigen
    beruflichen Wegen nicht erhoben", design code for rbW summary records) in
    BOTH the hour and the minute fields. Any out-of-range value (hour not in
    0..23, minute not in 0..59) invalidates the time and returns NaN, so coded
    rows are NOT converted to multi-day timestamps that survive the downstream
    trip-time repairs; the owning person is then classified unfixable and
    replaced by the same-cell resample. A range check is used instead of an
    explicit code list because 9 is a VALID minute (and hour) — only values
    outside the clock range are codes.
    """
    hours = wege[hour_col].astype(float)
    minutes = wege[minute_col].astype(float)
    coded = (~hours.between(0, 23)) | (~minutes.between(0, 59))
    seconds = hours * 3600.0 + minutes * 60.0
    seconds[coded] = float("nan")
    return seconds


#: Warn threshold for the share of legs that keep NO travel time after the wegmin_imp1 rescue
#: of :func:`mid_travel_time_seconds` (coded clock time AND invalid wegmin_imp1; issue #160).
#: A rate above this almost always signals a broken wegmin_imp1 join/load rather than
#: genuinely unrecoverable legs. Heuristic, not a measured value.
CODED_TIME_DROP_WARN_RATE = 0.02


def mid_travel_time_seconds(wege: pd.DataFrame, *, log_tag: str,
                            log: logging.Logger | None = None) -> pd.Series:
    """Leg duration in seconds from the MiD clock times, rescued from ``wegmin_imp1``.

    ``arrival - departure`` of :func:`mid_time_seconds`, +24 h where negative (midnight
    crossing). The coded clock times (W_SZS/W_SZM/W_AZS/W_AZM design codes 99 and 701, NOT
    missing at random: rbW summary records of regular commuters) give NaN there; for those
    legs the duration is taken from ``wegmin_imp1`` (MiD's own imputed per-leg duration in
    minutes, valid in ``(0, time_imputation.WEGMIN_CODE_THRESHOLD)``). Legs whose
    ``wegmin_imp1`` is itself coded/missing, or when the column is absent, stay NaN.

    The observed/imputed/dropped counts and rates are logged; a dropped share above
    ``CODED_TIME_DROP_WARN_RATE`` is a WARNING. Returns a Series aligned to ``wege.index``;
    the caller decides what to do with the remaining NaN rows.
    """
    from braunschweig.popsim.time_imputation import WEGMIN_CODE_THRESHOLD

    log = log if log is not None else logger
    departure = mid_time_seconds(wege, "W_SZS", "W_SZM")
    arrival = mid_time_seconds(wege, "W_AZS", "W_AZM")
    travel_time = arrival - departure

    # Repair negative travel_time from midnight crossing: add 24 h.
    midnight_cross = travel_time < 0
    travel_time.loc[midnight_cross] += 24 * 3600

    coded_clock_time = travel_time.isna()
    if "wegmin_imp1" in wege.columns:
        wegmin_minutes = wege["wegmin_imp1"].astype(float)
        wegmin_is_valid = (
            wegmin_minutes.notna()
            & (wegmin_minutes > 0)
            & (wegmin_minutes < WEGMIN_CODE_THRESHOLD)
        )
        rescued = coded_clock_time & wegmin_is_valid
        travel_time.loc[rescued] = wegmin_minutes.loc[rescued] * 60.0
    else:
        # Loud because this column is always present in production
        # (mid.MID_WEGE_REQUIRED_COLS).
        rescued = pd.Series(False, index=wege.index)
        if coded_clock_time.any():
            log.warning(
                "%s %d rows have coded/missing clock "
                "times (W_SZS/W_AZS design codes 99/701) but 'wegmin_imp1' is not "
                "present in the input frame; none of these rows can be rescued and "
                "all keep a NaN travel time.",
                log_tag, int(coded_clock_time.sum()),
            )

    n_total_time = len(wege)
    n_rescued = int(rescued.sum())
    n_observed = n_total_time - int(coded_clock_time.sum())
    n_dropped_time = int(coded_clock_time.sum()) - n_rescued
    log.info(
        "%s travel_time source: observed (valid "
        "clock times) %d/%d (%.1f%%); imputed from wegmin_imp1 (coded W_SZS/"
        "W_AZS, design codes 99/701) %d/%d (%.1f%%); dropped (coded clock time "
        "AND invalid/missing wegmin_imp1) %d/%d (%.1f%%).",
        log_tag,
        n_observed, n_total_time, 100.0 * n_observed / n_total_time if n_total_time else 0.0,
        n_rescued, n_total_time, 100.0 * n_rescued / n_total_time if n_total_time else 0.0,
        n_dropped_time, n_total_time, 100.0 * n_dropped_time / n_total_time if n_total_time else 0.0,
    )
    if n_total_time > 0 and (n_dropped_time / n_total_time) > CODED_TIME_DROP_WARN_RATE:
        log.warning(
            "%s %.1f%% of trips were dropped because "
            "BOTH the clock time and wegmin_imp1 were coded/missing -- this exceeds "
            "the %.0f%% expected-rare threshold and likely signals a data or join "
            "problem rather than genuinely unrecoverable trips.",
            log_tag,
            100.0 * n_dropped_time / n_total_time,
            100.0 * CODED_TIME_DROP_WARN_RATE,
        )
    return travel_time


# Ordered tuple of columns that constitute the eqasim trip schema subset produced by
# build_trip_table.  Downstream stages (data/hts/hts.py fix/validate and
# synthesis/population/activities.py) expect exactly these columns; all other MiD
# Wege columns are carried through as extras.
EQASIM_TRIP_COLUMNS = (
    "person_id",
    "trip_id",
    "departure_time",
    "arrival_time",
    "trip_duration",
    "activity_duration",
    "preceding_purpose",
    "following_purpose",
    "is_first_trip",
    "is_last_trip",
    "mode",
)


def _attach_open_end_decision(
    trip_rows: pd.DataFrame,
    open_end_donors: pd.Series,
    *,
    household_col: str,
    person_col: str,
) -> pd.DataFrame:
    """Write each row's chain-donor decision into ``KEEPS_OPEN_END_COLUMN`` (issue #694).

    One vectorised index lookup on the donor keys ``(household_col, person_col)`` of
    the trip rows. Never defaults: a decision Series that is not a unique two-level
    bool index, or a chain donor missing from it, raises, because a defaulted value
    would silently close (or open) a day against the donor's own MiD answer.
    """
    # Local import, like the other plan_validation imports in this module. The column name lives
    # in plan_validation so this module never reaches overnight_open_end.
    from braunschweig.popsim.plan_validation import KEEPS_OPEN_END_COLUMN

    if not isinstance(open_end_donors.index, pd.MultiIndex) or open_end_donors.index.nlevels != 2:
        raise ValueError(
            "[popsim.trips] open_end_donors must be indexed by the donor "
            f"({household_col}, {person_col}) keys (a two-level MultiIndex); got "
            f"{type(open_end_donors.index).__name__} with {open_end_donors.index.nlevels} level(s)")
    if not pd.api.types.is_bool_dtype(open_end_donors.dtype):
        raise ValueError(
            f"[popsim.trips] open_end_donors must have dtype bool, got {open_end_donors.dtype}")
    if not open_end_donors.index.is_unique:
        n_duplicated = int(open_end_donors.index.duplicated().sum())
        raise ValueError(
            f"[popsim.trips] open_end_donors has {n_duplicated} duplicated donor keys; "
            "the decision must be one value per MiD donor")
    donor_keys = pd.MultiIndex.from_arrays(
        [trip_rows[household_col].to_numpy(), trip_rows[person_col].to_numpy()])
    positions = open_end_donors.index.get_indexer(donor_keys)
    missing = positions < 0
    if missing.any():
        missing_donors = donor_keys[missing].unique()
        raise ValueError(
            f"[popsim.trips] {len(missing_donors)} chain donor(s) ({int(missing.sum())} trip rows) "
            f"have no open-day-end decision in open_end_donors, e.g. {list(missing_donors[:5])}; "
            "the decision must cover every donor whose Wege build a chain")
    trip_rows[KEEPS_OPEN_END_COLUMN] = open_end_donors.to_numpy()[positions]
    flags_per_person = trip_rows.groupby("person_id", sort=False)[KEEPS_OPEN_END_COLUMN].first()
    n_persons = len(flags_per_person)
    n_flagged = int(flags_per_person.sum())
    logger.info(
        "[popsim.trips] open-day-end decision attached: %d/%d persons (%.2f%%) have a chain "
        "donor that keeps the open day end (kept-open count after repair is logged by the "
        "PlanValidator).",
        n_flagged, n_persons, 100.0 * n_flagged / max(n_persons, 1),
    )
    return trip_rows


def require_consistent_modes(mid_day_placement: str | None, time_imputation_mode: str | None) -> str:
    """The resolved day placement (config key ``braunschweig.population.popsim.mid_day_placement``); raises on the
    one inconsistent pair with the stage-A mode (``braunschweig.population.popsim.time_imputation_mode``).

    ``whole_chain`` is the base trip build (commit 8a13c796): it re-repairs the rewritten chains in the trip order
    of the first repair and relies on the clock-order midnight repair there, so it requires ``clock_order``.
    ``keep_readable`` works with both: with ``next_day_flag`` every reported clock of the table is placed by the one
    rule, with ``clock_order`` it is the trip build of commit d5a71328 (stage A by the flag, every other diary by
    clock order), the OFF path of the placement.
    """
    from braunschweig.popsim.time_imputation import MODE_KEEP_READABLE, MODE_WHOLE_CHAIN

    placement = resolve_mid_day_placement(mid_day_placement)
    stage_a = MODE_KEEP_READABLE if time_imputation_mode is None else str(time_imputation_mode)
    if stage_a == MODE_WHOLE_CHAIN and placement != MODE_CLOCK_ORDER:
        raise ValueError(
            f"[popsim.trips] time_imputation_mode={MODE_WHOLE_CHAIN!r} is the base trip build and needs "
            f"mid_day_placement={MODE_CLOCK_ORDER!r}, got {placement!r} (config keys "
            "braunschweig.population.popsim.time_imputation_mode and braunschweig.population.popsim.mid_day_placement)")
    return placement


def _place_trip_days_by_next_day_flag(df: pd.DataFrame, *, warn_share: float) -> pd.DataFrame:
    """Step 6 of :func:`build_trip_table` in the ``next_day_flag`` mode (``mid_day_placement`` module docstring).

    ``df`` is in person and diary order with the clock seconds of step 5 in ``departure_time`` / ``arrival_time``.
    Every clock gets the day offset of the shared rule ``work_time_classes.mid_next_day_offsets`` (the seed's stays
    and stage A use it too; the own ``wegmin_imp1`` decides the day of a flagged trip's departure when its arrival
    is unreadable); the times are then repaired without any day shift
    (``mid_day_placement.repair_placed_trip_times``). Writes the times and :data:`DAY_PLACEMENT_INCONSISTENT_COLUMN`
    and logs the outcome rates. A missing ``W_FOLGETAG`` column or value raises
    (``mid_day_placement.require_next_day_flags``), and so does a value outside the codebook.
    """
    from braunschweig.calibration.work_time_classes import mid_next_day_flags, mid_next_day_offsets
    from braunschweig.popsim.time_imputation import valid_wegmin_minutes

    require_next_day_flags(df, where="[popsim.trips] build_trip_table", id_columns=("person_id", "trip_key"))
    flags = mid_next_day_flags(df[NEXT_DAY_FLAG_COLUMN])
    duration = None
    if "wegmin_imp1" in df.columns:
        wegmin = df["wegmin_imp1"].astype(float)
        duration = (wegmin * 60.0).where(valid_wegmin_minutes(wegmin))
    departure_day, arrival_day = mid_next_day_offsets(
        flags, df["departure_time"], df["arrival_time"], [df["person_id"]], day_length=86400.0, duration=duration)
    departure = (df["departure_time"] + 86400.0 * departure_day).to_numpy(dtype=float)
    arrival = (df["arrival_time"] + 86400.0 * arrival_day).to_numpy(dtype=float)
    times = pd.DataFrame({"departure_time": departure, "arrival_time": arrival,
                          "is_first_trip": df["is_first_trip"].to_numpy(),
                          "is_last_trip": df["is_last_trip"].to_numpy()}, index=df.index)
    repair = repair_placed_trip_times(times, own_duration_s=None if duration is None else duration.to_numpy())
    df["departure_time"] = repair.times["departure_time"].to_numpy()
    df["arrival_time"] = repair.times["arrival_time"].to_numpy()
    df[DAY_PLACEMENT_INCONSISTENT_COLUMN] = repair.inconsistent
    with np.errstate(invalid="ignore"):
        on_next_day = arrival >= 86400.0
    log_placement_report(placement_report(df["person_id"], repair, on_next_day),
                         warn_share=warn_share, log_tag="[popsim.trips]")
    return df


def build_trip_table(
    persons: pd.DataFrame,
    mid_wege: pd.DataFrame,
    *,
    household_col: str = "H_ID",
    person_col: str = "P_ID",
    trip_col: str = "W_ID",
    escort_purpose: bool = False,
    escort_passive_education: bool = False,
    explicit_round_trip_purposes: bool = True,
    exclude_rbw_legs: bool = False,
    drop_leading_arrive_home_leg: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    open_end_donors: pd.Series | None = None,
    mid_day_placement: str | None = None,
    mid_day_placement_inconsistent_warn_share: float | None = None,
) -> pd.DataFrame:
    """Map MiD Wege onto synthetic persons into the eqasim trip schema (+ extras).

    Mirrors ``data/hts/entd/cleaned.py`` exactly, reusing the shared helpers from
    ``data/hts/hts.py`` in the same order as the ENTD path:

    0a. (optional, ``exclude_rbw_legs``) Drop rbW legs (``W_RBW == 1``) before
        the join; a donor person left with no legs is dropped (and counted).
    0b. (optional, ``drop_leading_arrive_home_leg``) Drop a donor person's first
        leg when it both arrives home and started elsewhere (``W_SO1 == 2``),
        applied after step 0a. Both steps run inside
        ``expand_persons_to_trips``, before the purpose/mode mapping.
    1. ``expand_persons_to_trips`` — join donor Wege onto synthetic persons, map
       purpose and mode, produce a string ``trip_key`` (``<person_id>_<W_ID>``) for
       traceability.
    2. Sort by ``(person_id, trip_col)``; assign an integer global ``trip_id``
       (0..n-1) so that ``hts.compute_first_last`` sorts trips correctly within
       each person.
    3. ``hts.compute_first_last`` — sorts by ``(person_id, trip_id)`` and sets
       ``is_first_trip`` / ``is_last_trip``.
    4. ``preceding_purpose``: per-person shift of ``following_purpose``.
       **ASSUMPTION**: MiD travel diaries start at home, so the first trip's
       ``preceding_purpose`` is hard-set to ``"home"``.  This is the standard
       diary-starts-at-home convention used throughout eqasim.  A log message
       reports the COUNT of first trips this assumption is applied to (the
       magnitude), and explicitly does NOT report a destination-based percentage
       because a first trip almost never has home as its destination — such a
       figure would look like validation while checking nothing about the
       origin.
    5. ``departure_time`` / ``arrival_time`` in float seconds since midnight via
       ``mid_time_seconds``.
    6. The day of every time. ``mid_day_placement='next_day_flag'`` (default): each readable
       clock is placed on its day by MiD's next-day flag ``W_FOLGETAG`` and the times are repaired
       without any 24 h shift; a person whose placed times stay inconsistent is marked in
       ``mid_day_placement.DAY_PLACEMENT_INCONSISTENT_COLUMN`` (the rule and the counted outcomes:
       ``braunschweig.popsim.mid_day_placement`` module docstring; ADR-0220); a missing ``W_FOLGETAG``
       column or value raises. ``clock_order`` (the OFF path): ``hts.fix_trip_times`` repairs negative
       durations (swap / +24 h midnight crossing guessed from the clock order) and overlapping trips.
    7. ``trip_duration = arrival_time - departure_time``; ``hts.compute_activity_duration``
       (NaN on last trip of each person).
    8. ``hts.fix_activity_types`` — enforces ``following_purpose[i] == preceding_purpose[i+1]``.
    9. Integer per-person ``trip_index`` = 0-based cumcount (the column consumed by
       ``synthesis/population/activities.py``).

    Produces one row per (synthetic person, MiD trip) with the columns listed in
    ``EQASIM_TRIP_COLUMNS`` (plus ``trip_key``, ``trip_index``, and all original
    MiD Wege columns) so that the eqasim trip-time fix/validation layer and
    activity-chain construction apply unchanged to popsim_mid trips.

    Parameters
    ----------
    persons:
        Synthetic persons with ``person_id`` + donor keys ``H_ID`` / ``P_ID``.
        One row per unique synthetic person is expected; duplicates on
        ``person_id`` are dropped before the join so that each unique synthetic
        person gets exactly one copy of the donor trip chain (avoids a
        person x wege cross-join that would produce duplicate trip_key values).
    mid_wege:
        MiD Wege keyed by ``(H_ID, P_ID)``.  All columns are preserved.
    household_col:
        Name of the household-ID column shared by ``persons`` and ``mid_wege``.
    person_col:
        Name of the within-household person-ID column shared by both frames.
    trip_col:
        Name of the within-person trip-sequence column in ``mid_wege`` (used to
        build the unique ``trip_key`` and to sort trips within each person).
    escort_purpose:
        If True (issue #201), W_ZWECK codes in ``ESCORT_W_ZWECK`` map to the
        dedicated ``"escort"`` purpose instead of ``"other"`` (forwarded to
        ``map_purpose`` via ``expand_persons_to_trips``). Default False keeps
        the OFF path byte-identical.
    escort_passive_education:
        If True (issue #256), the passive escort leg (W_ZWECK 13) maps to
        ``"education"`` instead of ``"escort"`` (forwarded to ``map_purpose``
        via ``expand_persons_to_trips``). Requires ``escort_purpose=True``.
        Default False keeps the OFF path byte-identical.
    explicit_round_trip_purposes:
        Issue #241 / ADR-0091: True (default, production) maps W_ZWECK 14/15/16 to
        ``"leisure"``, False reverts them to ``"other"`` for the A/B (forwarded to
        ``map_purpose`` via ``expand_persons_to_trips``).
    exclude_rbw_legs:
        If True, drop rbW legs (``W_RBW == 1``) before the join (forwarded to
        ``expand_persons_to_trips``); see that function's docstring for the
        rationale and the emptied-persons handling. Default False keeps the
        OFF path byte-identical.
    drop_leading_arrive_home_leg:
        If True, drop a donor person's leading "arrive home from elsewhere"
        leg (forwarded to ``expand_persons_to_trips``); see that function's
        docstring for the rationale. Default False keeps the OFF path
        byte-identical.
    w_zweck_10_as_leisure:
        If True (issue #373, ADR-0111), remap W_ZWECK 10 ("anderer Zweck") to
        ``"leisure"`` instead of ``"other"`` (forwarded to ``map_purpose`` via
        ``expand_persons_to_trips``). Default False keeps the OFF path
        byte-identical.
    escort_passive_from_adult:
        If True (issue #372, ADR-0112), a PAIRED passive escort leg (W_ZWECK
        13) takes the purpose derived from the accompanying adult's W_ZWECK
        instead of the flat ``escort_passive_education`` relabel; an UNPAIRED
        one keeps that relabel (forwarded to ``map_purpose`` via ``expand_persons_to_trips``). Requires
        ``escort_purpose=True``. Default False keeps the OFF path
        byte-identical.
    passive_pair_max_gap_minutes:
        Maximum |departure-time gap| in MINUTES for a passive leg to count as
        paired (forwarded to ``map_purpose`` via ``expand_persons_to_trips``). Inert unless
        ``escort_passive_from_adult`` is True.
    passive_pair_adult_min_age_years:
        Minimum age in YEARS for a household member's leg to count as a
        candidate escorting adult in that pairing (forwarded to ``map_purpose``
        via ``expand_persons_to_trips``). Unit: years; valid range > 0. Inert
        unless ``escort_passive_from_adult`` is True.
    open_end_donors:
        Optional overnight open-day-end decision per MiD donor (issue #694): a bool
        Series indexed by the donor ``(household_col, person_col)`` keys, as
        produced by ``braunschweig.popsim.overnight_open_end.keeps_open_end``.
        When given, every trip row gets the decision of the donor whose Wege
        built its chain (the effective join keys, i.e. the mirror donor for
        member-completion fillers) in ``KEEPS_OPEN_END_COLUMN``; a donor absent
        from the Series raises. ``None`` (default) adds no column.
    mid_day_placement:
        Day placement of step 6 (config key ``braunschweig.population.popsim.mid_day_placement``):
        ``next_day_flag`` (``None``, the default) or ``clock_order`` (byte-identical to the trip build
        of commit d5a71328).
    mid_day_placement_inconsistent_warn_share:
        Warn bound in [0, 1] of the placement's inconsistent persons (config key
        ``braunschweig.population.popsim.mid_day_placement_inconsistent_warn_share``); ``None`` uses
        ``mid_day_placement.DEFAULT_INCONSISTENT_WARN_SHARE``. It only sets a log level.

    Returns
    -------
    pd.DataFrame
        One row per (synthetic person, MiD trip) sorted by ``(person_id, trip_col)``,
        containing the full eqasim trip schema (see ``EQASIM_TRIP_COLUMNS``) plus
        ``trip_key`` (string traceability id), ``trip_index`` (per-person 0-based
        integer for activities.py), all original MiD Wege columns, the bool markers
        :data:`OWN_WORKPLACE_COLUMN`, :data:`FOLLOWED_BY_DROPPED_LEG_COLUMN` and
        :data:`TIME_IMPUTED_COLUMN` (False on every row here) (plus
        ``KEEPS_OPEN_END_COLUMN`` when ``open_end_donors`` is given, and
        ``DAY_PLACEMENT_INCONSISTENT_COLUMN`` in the ``next_day_flag`` mode).
    """
    placement = resolve_mid_day_placement(mid_day_placement)
    # One trip chain per unique synthetic person; avoids a person x wege cross-join
    # that would produce duplicate trip_key values when the caller passes a persons
    # frame that has already been exploded (e.g. one row per household member).
    persons = persons.drop_duplicates(subset="person_id")

    # Member completion (braunschweig.popsim.member_completion): a filler person
    # carries a synthetic (host H_ID, fresh P_ID) pair that does NOT exist in the
    # MiD Wege file, so joining on it would silently give fillers no trips. The
    # total traceability columns source_H_ID / source_P_ID reference the MIRROR
    # donor for fillers and the own ids for regular persons, so using them as the
    # effective join keys gives fillers the mirror's Wege and leaves everyone
    # else unchanged. Frames without the columns (legacy path) join as before.
    if "source_H_ID" in persons.columns and "source_P_ID" in persons.columns:
        persons = persons.assign(**{household_col: persons["source_H_ID"],
                                    person_col: persons["source_P_ID"]})

    # Step 1: join donor Wege, map purpose and mode.
    # expand_persons_to_trips produces a string trip_id (<person_id>_<W_ID>)
    # which we rename to trip_key for traceability; a global integer trip_id is
    # assigned below so hts.compute_first_last sorts correctly.
    df = expand_persons_to_trips(
        persons,
        mid_wege,
        household_col=household_col,
        person_col=person_col,
        trip_col=trip_col,
        escort_purpose=escort_purpose,
        escort_passive_education=escort_passive_education,
        explicit_round_trip_purposes=explicit_round_trip_purposes,
        exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
    )
    # The own-workplace marker (issue #709, ADR-0219), read off the kept legs' W_ZWECK; carried as
    # an extra column through every later step of the trip build.
    df[OWN_WORKPLACE_COLUMN] = own_workplace_marker(df).to_numpy()
    # The dropped-successor marker (issue #709, ADR-0219 decision 2), read off the RAW diary with the
    # same two drop rules expand_persons_to_trips applied and joined on the effective donor keys;
    # carried like the own-workplace marker.
    df[FOLLOWED_BY_DROPPED_LEG_COLUMN] = _followed_by_dropped_leg(
        df, mid_wege, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        household_col=household_col, person_col=person_col, trip_col=trip_col)
    # The imputed-time marker (issue #709, ADR-0219): the build writes the reported MiD clock times only (NaN where
    # coded); the coded-time imputation of build_validated_trip_table sets it. Carried like the markers above.
    df[TIME_IMPUTED_COLUMN] = False
    if open_end_donors is not None:
        # Joined on the same effective donor keys as the Wege above, so the
        # decision always belongs to the donor whose diary built the chain.
        df = _attach_open_end_decision(
            df, open_end_donors, household_col=household_col, person_col=person_col)

    # Step 2: sort by (person_id, trip_col); assign integer trip_id (0..n-1).
    df = df.sort_values(["person_id", trip_col]).reset_index(drop=True)
    df = df.rename(columns={"trip_id": "trip_key"})
    df["trip_id"] = range(len(df))

    # Step 3: hts.compute_first_last returns a (re-sorted) DataFrame with
    # is_first_trip / is_last_trip set.  It sorts by (person_id, trip_id), which
    # is correct because trip_id is now a global integer reflecting within-person
    # order from the sort above.
    df = hts.compute_first_last(df)

    # Step 4: purpose columns.
    # following_purpose = destination activity mapped from W_ZWECK.
    df["following_purpose"] = df["purpose"]
    # preceding_purpose = destination of the previous trip within the same person.
    df["preceding_purpose"] = df.groupby("person_id")["following_purpose"].shift(1)
    # ASSUMPTION: MiD travel diaries start at home (diary-starts-at-home convention).
    # The first trip of each person therefore departs from home regardless of what
    # W_ZWECK recorded.  This is standard eqasim behaviour (mirrors entd/cleaned.py).
    df.loc[df["is_first_trip"], "preceding_purpose"] = "home"

    # Make the home-start ASSUMPTION observable (no silent assumption). MiD records
    # no per-trip origin purpose (only the destination W_ZWECK), so the first trip's
    # origin CANNOT be validated from the data; we apply the diary-starts-at-home
    # convention to every person's first trip. Log the magnitude (how many first
    # trips this touches). The complementary, data-checkable quantity is the home-END
    # closure repair rate, logged by PlanValidator (the day's end IS in the data via
    # the W_ZWECK home codes 8/9). We deliberately do NOT report a destination-based
    # percentage here: a first trip's destination is almost never home, so such a
    # number would look like validation while checking nothing about the origin.
    n_first_trips = int(df["is_first_trip"].sum())
    logger.info(
        "[popsim.trips] home-start assumption applied to %d first trips "
        "(MiD has no per-trip origin purpose; diary-starts-at-home convention, "
        "mirrors entd/cleaned.py). Home-END closure is checked/repaired by PlanValidator.",
        n_first_trips,
    )

    # Step 5: trip times in seconds since midnight.
    df["departure_time"] = mid_time_seconds(df, "W_SZS", "W_SZM").to_numpy()
    df["arrival_time"] = mid_time_seconds(df, "W_AZS", "W_AZM").to_numpy()

    # Step 6: the day of every time. next_day_flag (default): the clocks are placed by MiD's next-day flag W_FOLGETAG
    # and repaired without any 24 h shift (mid_day_placement module docstring, ADR-0220); a missing flag column or
    # value raises. clock_order (the OFF path): fix_trip_times repairs negative durations (swap / +24h midnight
    # crossing) and overlapping trips; it mutates df in place and also returns it.
    if placement == MODE_NEXT_DAY_FLAG:
        df = _place_trip_days_by_next_day_flag(df, warn_share=resolve_inconsistent_warn_share(
            mid_day_placement_inconsistent_warn_share))
    else:
        log_clock_order_rule(int(df["person_id"].nunique()), log_tag="[popsim.trips]")
        df = hts.fix_trip_times(df)

    # Step 7: trip_duration and activity_duration (NaN on last trip of each person).
    df["trip_duration"] = df["arrival_time"] - df["departure_time"]
    hts.compute_activity_duration(df)

    # Step 8: fix_activity_types enforces following_purpose[i] == preceding_purpose[i+1].
    # Mutates df in place, returns None.
    hts.fix_activity_types(df)

    # Step 9: per-person 0-based trip_index consumed by synthesis/population/activities.py.
    df["trip_index"] = df.groupby("person_id").cumcount()

    return df


def expand_persons_to_trips(
    persons: pd.DataFrame,
    mid_wege: pd.DataFrame,
    *,
    household_col: str = "H_ID",
    person_col: str = "P_ID",
    trip_col: str = "W_ID",
    escort_purpose: bool = False,
    escort_passive_education: bool = False,
    explicit_round_trip_purposes: bool = True,
    exclude_rbw_legs: bool = False,
    drop_leading_arrive_home_leg: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
) -> pd.DataFrame:
    """Join the donor MiD Wege onto the synthetic persons -> one row per trip.

    Each synthetic person (``person_id``, referencing donor ``(H_ID, P_ID)``) gets
    the donor person's trips, with the purpose and mode mapped to the eqasim
    vocabulary and a unique ``trip_id`` (``<person_id>_<W_ID>``). Persons whose
    donor has no Wege are dropped (they make no trips).

    Parameters
    ----------
    persons:
        Synthetic persons with ``person_id`` + donor keys ``H_ID`` / ``P_ID``.
    mid_wege:
        MiD Wege keyed by ``(H_ID, P_ID)``.
    exclude_rbw_legs:
        If True, drop legs with ``W_RBW == 1`` (regelmaessiger beruflicher Weg --
        a regular-commuter summary record standing in for the diary leg, see
        ``time_imputation.py``'s module docstring) BEFORE the purpose/mode
        mapping. A donor person whose Wege become empty as a result is dropped
        from the table (same as a donor without Wege today) and COUNTED; if
        that count is > 0 a warning is logged with the hint that
        ``braunschweig.population.popsim.diary_plan_match`` should have
        remapped those persons upstream. The count is taken over the donors
        REFERENCED by ``persons`` (the synthetic universe), not over the whole
        Wege table: emptying a donor nobody sources their plan from has no
        effect on any plan, and counting those made the warning fire on every
        production run regardless of whether the remap worked (controller
        ruling R21). Default False keeps every existing caller byte-identical.
    drop_leading_arrive_home_leg:
        If True, drop each donor person's FIRST leg (by ``trip_col`` order)
        when it both arrives home (``W_ZWECK`` in {8, 9}) and started from
        elsewhere (``W_SO1 == 2``): such a leg is not the diary's actual first
        trip (which starts at home by the diary-starts-at-home convention),
        it is a leftover "arrive home" record from before the observed diary
        window. Applied AFTER ``exclude_rbw_legs``. A donor person whose Wege
        become empty as a result (their only leg WAS the dropped leading
        arrive-home leg) is dropped from the table and COUNTED the same way
        as ``exclude_rbw_legs`` (over the REFERENCED donors only, ruling R21);
        if that count is > 0 a warning is logged with the same diary-plan-match
        hint. Default False keeps every existing caller byte-identical.
    w_zweck_10_as_leisure:
        If True (issue #373, ADR-0111), remap W_ZWECK 10 ("anderer Zweck") to
        ``"leisure"`` instead of ``"other"`` (forwarded to ``map_purpose``).
        Default False keeps every existing caller byte-identical.
    escort_passive_from_adult:
        If True (issue #372, ADR-0112), a PAIRED passive escort leg (W_ZWECK
        13) takes the purpose derived from the accompanying adult's W_ZWECK
        instead of the flat ``escort_passive_education`` relabel; an UNPAIRED
        one keeps that relabel (forwarded to ``map_purpose``). Requires
        ``escort_purpose=True``. Default False keeps the OFF path
        byte-identical.
    passive_pair_max_gap_minutes:
        Maximum |departure-time gap| in MINUTES for a passive leg to count as
        paired (forwarded to ``map_purpose``). Inert unless
        ``escort_passive_from_adult`` is True.
    passive_pair_adult_min_age_years:
        Minimum age in YEARS for a household member's leg to count as a
        candidate escorting adult in that pairing (forwarded to
        ``map_purpose``). Unit: years; valid range > 0. Inert unless
        ``escort_passive_from_adult`` is True.

    Raises
    ------
    KeyError
        If ``exclude_rbw_legs`` is True and ``mid_wege`` lacks ``W_RBW``, or if
        ``drop_leading_arrive_home_leg`` is True and ``mid_wege`` lacks ``W_SO1``.
    """
    total = len(mid_wege)
    wege_in = mid_wege
    # The "emptied by the drop" counters below are about PLANS, so their universe is
    # the set of donors the synthetic persons actually source from -- not the whole MiD
    # Wege table, which also holds donors nobody references (controller ruling R21: a
    # whole-table count made the warning a permanent false alarm).
    referenced_donors = pd.MultiIndex.from_frame(
        persons[[household_col, person_col]].drop_duplicates()
    )

    def _n_referenced_donors_with_legs(frame: pd.DataFrame) -> int:
        """Number of REFERENCED donors that still have at least one leg in ``frame``."""
        if len(frame) == 0:
            return 0
        present = pd.MultiIndex.from_frame(frame[[household_col, person_col]].drop_duplicates())
        return int(present.isin(referenced_donors).sum())

    n_referenced = len(referenced_donors)
    if exclude_rbw_legs:
        # The rule itself lives in rbw_leg_mask (the ONE definition the seed derivations and the
        # reference-derivation scripts also use); only the emptied-donor counters below are
        # specific to this call site.
        is_rbw = rbw_leg_mask(wege_in)
        n_referenced_before = _n_referenced_donors_with_legs(wege_in)
        wege_in = wege_in[~is_rbw]
        n_emptied = n_referenced_before - _n_referenced_donors_with_legs(wege_in)
        logger.info("[popsim.trips] rbW legs dropped: %d/%d (%.2f%%); referenced donor persons emptied by "
                    "the drop: %d/%d (%.2f%%)",
                    int(is_rbw.sum()), total, 100.0 * is_rbw.sum() / max(total, 1),
                    n_emptied, n_referenced, 100.0 * n_emptied / max(n_referenced, 1))
        if n_emptied:
            logger.warning("[popsim.trips] %d donor persons referenced by this population have ONLY rbW legs "
                           "and become trip-less; with braunschweig.population.popsim.diary_plan_match on they "
                           "should have been remapped upstream (completed_donor) -- check the flags are "
                           "consistent", n_emptied)
    if drop_leading_arrive_home_leg:
        # Same split as above: leading_arrive_home_leg_index owns the rule, this call site owns
        # the counters. n_first is the population the drop RATE below is reported over.
        drop_idx = leading_arrive_home_leg_index(
            wege_in, household_col=household_col, person_col=person_col, trip_col=trip_col)
        n_first = wege_in[[household_col, person_col]].drop_duplicates().shape[0]
        n_referenced_before_arrive_home = _n_referenced_donors_with_legs(wege_in)
        wege_in = wege_in.drop(index=drop_idx)
        n_emptied_arrive_home = (
            n_referenced_before_arrive_home - _n_referenced_donors_with_legs(wege_in)
        )
        logger.info("[popsim.trips] leading arrive-home legs dropped: %d donor persons (%.2f%% of persons with Wege); "
                    "referenced donor persons emptied by the drop: %d/%d (%.2f%%)",
                    len(drop_idx), 100.0 * len(drop_idx) / max(n_first, 1),
                    n_emptied_arrive_home, n_referenced,
                    100.0 * n_emptied_arrive_home / max(n_referenced, 1))
        if n_emptied_arrive_home:
            logger.warning("[popsim.trips] %d donor persons referenced by this population have ONLY a leading "
                           "arrive-home leg and become trip-less; with "
                           "braunschweig.population.popsim.diary_plan_match on they should have been remapped "
                           "upstream (completed_donor) -- check the flags are consistent",
                           n_emptied_arrive_home)
    wege = map_mode(map_purpose(
        wege_in, escort_purpose=escort_purpose,
        escort_passive_education=escort_passive_education,
        explicit_round_trip_purposes=explicit_round_trip_purposes,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
    ))
    merged = persons.merge(
        wege, on=[household_col, person_col], how="inner", suffixes=("", "_weg")
    )
    merged["trip_id"] = (
        merged["person_id"].astype(str) + "_" + merged[trip_col].astype(str)
    )

    # Instrument the inner join: persons whose donor (H_ID, P_ID) has no Wege
    # row are silently dropped (they become trip-less home-only persons). A
    # low match rate almost always signals a broken donor-key join rather than
    # a genuinely immobile donor population, so log it as an explicit rate
    # (mirrors the ENTD twin, sources/entd.py build_trips).
    n_persons_total = len(persons)
    n_persons_with_trips = merged["person_id"].nunique() if n_persons_total > 0 else 0
    n_persons_without_trips = n_persons_total - n_persons_with_trips
    match_rate = n_persons_with_trips / max(n_persons_total, 1)
    logger.info(
        "[popsim.trips] expand_persons_to_trips: %d/%d persons (%.1f%%) have donor "
        "trips; %d persons without trips.",
        n_persons_with_trips, n_persons_total, 100.0 * match_rate, n_persons_without_trips,
    )
    if n_persons_total > 0 and match_rate < MIN_EXPECTED_TRIP_MATCH_RATE:
        logger.warning(
            "[popsim.trips] expand_persons_to_trips: donor-trip match rate %.1f%% is "
            "below the expected minimum %.1f%% -- this usually indicates a broken "
            "(H_ID, P_ID) join between synthetic persons and MiD Wege, not a "
            "genuinely immobile donor population.",
            100.0 * match_rate, 100.0 * MIN_EXPECTED_TRIP_MATCH_RATE,
        )

    return merged.reset_index(drop=True)


def build_validated_trip_table(
    persons: pd.DataFrame,
    mid_wege: pd.DataFrame,
    *,
    require_home_closure: bool = True,
    repair: bool = True,
    resample: bool = False,
    resample_cell_col: str | None = None,
    random_seed: int | None = None,
    escort_purpose: bool = False,
    escort_passive_education: bool = False,
    exclude_rbw_legs: bool = False,
    drop_leading_arrive_home_leg: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    dwell_model=None,
    vectorized_validation: bool = True,
    open_end_donors: pd.Series | None = None,
    time_imputation_whole_chain_fallback_warn_share: float | None = None,
    time_imputation_mode: str | None = None,
    mid_day_placement: str | None = None,
    mid_day_placement_inconsistent_warn_share: float | None = None,
    donor_match_education_role: bool = False,
    **kwargs,
):
    """Build the trip table, optionally repair + resample, return (table, ValidationReport).

    Thin convenience wrapper over build_trip_table + PlanValidator. When repair is
    True (default) the PlanValidator enforces home-end closure and logs its repair
    rates (the rates are emitted by repair_trips itself, so they remain observable
    even though the RepairReport is not returned here). When ``resample`` is True,
    unfixable persons go through a two-stage cascade:

    - Stage A (``time_imputation.impute_chain_times``): persons with the
      ``nan_times`` issue (MiD coded times 99/701 — the 701 rbW group are
      systematically REGULAR COMMUTERS) keep their OWN chain
      (purposes/modes/distances are real) and their readable times; only the
      missing times are imputed from the own ``wegmin_imp1`` and empirical
      same-purpose pools (rule: ``time_imputation`` module docstring); the
      affected persons are then re-repaired (home-end closure now applies).
    - Stage B (``_match_unfixable``): persons still unfixable after stage A
      have their whole chain replaced by the chain of an ATTRIBUTE-MATCHED
      valid donor (hierarchical-relaxation matching via
      ``synthesis.population.matched.match_donors`` on sex, age_class,
      employed, socioprofessional_class[, RegioStaR7]); behavioural
      similarity beats 100 m proximity (the legacy same-cell pool held only
      1-3 donors at 1 % sampling and 31.8 % of persons found none). The
      replaced rows carry ``chain_donor_id`` (the donor's person_id) for
      traceability. Persons that cannot be matched (no donor shares their
      ``sex``, the never-relaxed first key) become trip-less home-only
      persons — the rate is logged loudly and expected to be ~0. Persons
      frames without a ``sex`` column (minimal fixtures) fall back to the
      legacy same-cell resample (``plan_validation.resample_chains``) with a
      loud warning.

    The returned ValidationReport reflects the FINAL (post-repair, post-impute,
    post-resample) table.

    Parameters
    ----------
    persons:
        Synthetic persons with ``person_id`` + donor keys ``H_ID`` / ``P_ID``
        (+ ``resample_cell_col`` when ``resample`` is True).
    mid_wege:
        MiD Wege keyed by ``(H_ID, P_ID)``.
    require_home_closure:
        If True (default) the validator enforces home-end closure.
    repair:
        If True (default) repair fixable issues in the trip table before validation.
    resample:
        If True, replace unfixable persons' chains via the stage A/B cascade
        (time imputation, then attribute-matched donor chains).  Requires
        ``repair=True`` (the unfixable classification comes from the
        RepairReport) and a non-None ``random_seed`` (determinism is mandatory).
    resample_cell_col:
        Column in ``persons`` that defines the donor-matching cell (e.g.
        ``"ZENSUS100m"``).  Only used by the LEGACY same-cell resample path,
        which stage B falls back to when the persons frame carries no ``sex``
        column; on that path ``None`` means every unfixable person falls back
        to a home-only plan (logged loudly by resample_chains).
    random_seed:
        Seed for the stage A/B RNG streams (``np.random.RandomState``; see
        ``TIME_IMPUTATION_SEED_OFFSET`` / ``MATCHED_REPLACEMENT_SEED_OFFSET``).
    escort_purpose:
        If True (issue #201), W_ZWECK codes in ``ESCORT_W_ZWECK`` map to the
        dedicated ``"escort"`` purpose instead of ``"other"`` (forwarded to
        ``build_trip_table`` / ``map_purpose``). Default False keeps the OFF
        path byte-identical.
    escort_passive_education:
        If True (issue #256), the passive escort leg (W_ZWECK 13) maps to
        ``"education"`` instead of ``"escort"`` (forwarded to
        ``build_trip_table`` / ``map_purpose``). Requires ``escort_purpose=True``.
        Default False keeps the OFF path byte-identical.
    exclude_rbw_legs:
        If True, drop rbW legs (``W_RBW == 1``) before the join (forwarded to
        ``build_trip_table`` / ``expand_persons_to_trips``). Default False
        keeps the OFF path byte-identical.
    drop_leading_arrive_home_leg:
        If True, drop a donor person's leading "arrive home from elsewhere"
        leg (forwarded to ``build_trip_table`` / ``expand_persons_to_trips``).
        Default False keeps the OFF path byte-identical.
    w_zweck_10_as_leisure:
        If True (issue #373, ADR-0111), remap W_ZWECK 10 ("anderer Zweck") to
        ``"leisure"`` instead of ``"other"`` (forwarded to ``build_trip_table``
        / ``map_purpose``). Default False keeps the OFF path byte-identical.
    escort_passive_from_adult:
        If True (issue #372, ADR-0112), a PAIRED passive escort leg (W_ZWECK
        13) takes the purpose derived from the accompanying adult's W_ZWECK
        instead of the flat ``escort_passive_education`` relabel; an UNPAIRED
        one keeps that relabel (forwarded to ``build_trip_table`` / ``map_purpose``). Requires
        ``escort_purpose=True``. Default False keeps the OFF path
        byte-identical.
    passive_pair_max_gap_minutes:
        Maximum |departure-time gap| in MINUTES for a passive leg to count as
        paired (forwarded to ``build_trip_table`` / ``map_purpose``). Inert unless
        ``escort_passive_from_adult`` is True.
    passive_pair_adult_min_age_years:
        Minimum age in YEARS for a household member's leg to count as a
        candidate escorting adult in that pairing (forwarded to
        ``build_trip_table`` / ``map_purpose``). Unit: years; valid range > 0.
        Inert unless ``escort_passive_from_adult`` is True.
    dwell_model:
        Optional ``braunschweig.popsim.closure_dwell.ClosureDwellModel`` forwarded
        to every ``PlanValidator.repair_trips`` call this function makes
        (including the stage A re-repair inside ``_impute_nan_time_unfixable``,
        for which that re-repair is the ONLY home-end closure a stage A person
        gets) so the synthetic return-home trip's dwell time is drawn from
        observed donor activity durations instead of the constant
        ``HOME_CLOSURE_DWELL_S``. Default ``None`` keeps the constant-dwell
        behaviour.
    vectorized_validation:
        Use array-based per-person validation. ``False`` keeps the reference
        group-by implementation executable for exact output comparisons.
    open_end_donors:
        Optional overnight open-day-end decision per MiD donor (issue #694), see
        ``build_trip_table``. When given, every chain carries its CHAIN SOURCE's
        decision in ``KEEPS_OPEN_END_COLUMN`` (joined at the first build; the
        stage-A re-repair keeps each person's own rows, and a stage-B replacement
        copies the replacing chain's rows with that chain's value) and every
        ``PlanValidator`` here runs with ``keep_open_ends=True``. The column is an
        internal trip-table column; the trips output file selects its own columns
        (``synthesis.output.prepare_trip_output_frame``). ``None`` (default) adds
        no column and leaves the validator as before.
    time_imputation_whole_chain_fallback_warn_share:
        Warn bound in [0, 1] of stage A on its whole-chain fallback (config key
        ``braunschweig.population.popsim.time_imputation_whole_chain_fallback_warn_share``,
        read by the trips stage); ``None`` uses
        ``time_imputation.DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE``. It only sets a log level.
    time_imputation_mode:
        Stage-A mode (config key ``braunschweig.population.popsim.time_imputation_mode``, read by the trips
        stage): ``keep_readable`` (``None``, the default) or ``whole_chain`` (the base behaviour, byte-identical to
        commit 8a13c796 together with ``mid_day_placement='clock_order'``; meaning: ``time_imputation`` module
        docstring).
    mid_day_placement, mid_day_placement_inconsistent_warn_share:
        The day placement of the reported times and its warn bound (config keys
        ``braunschweig.population.popsim.mid_day_placement`` and ``..._inconsistent_warn_share``), see
        ``build_trip_table``. Every ``PlanValidator`` here repairs the times the same way (no 24 h shift on a
        table the next-day flag placed), and a person whose placed times stay inconsistent is unfixable and goes
        to stage B. ``whole_chain`` with ``next_day_flag`` raises (:func:`require_consistent_modes`).
    donor_match_education_role:
        Require compatible actual MiD diaries in stage B. Retain the raw driver
        evidence as a temporary leg marker used only during the trip build.
    **kwargs:
        Passed to build_trip_table (e.g., household_col, person_col, trip_col).

    Returns
    -------
    tuple[pd.DataFrame, ValidationReport]
        The built (and optionally repaired/resampled) trip table and the
        validation report reflecting the final state.
    """
    from braunschweig.popsim.plan_validation import (
        PlanValidator, enforce_purpose_chain_consistency, resample_chains,
    )

    if resample and not repair:
        raise ValueError(
            "[popsim.trips] resample=True requires repair=True: the unfixable-person "
            "classification that drives the resample comes from the RepairReport."
        )
    if resample and random_seed is None:
        raise ValueError(
            "[popsim.trips] resample=True requires an explicit random_seed "
            "(deterministic donor draws are mandatory)."
        )
    placement = require_consistent_modes(mid_day_placement, time_imputation_mode)
    if resample and resample_cell_col is not None and resample_cell_col not in persons.columns:
        raise ValueError(
            f"[popsim.trips] resample_cell_col '{resample_cell_col}' is not a column of "
            f"the persons frame (columns: {sorted(persons.columns)}). Pass None to "
            f"resample without cell matching (home-only fallback) or fix the column name."
        )

    if donor_match_education_role:
        _require_diary_recipient_columns(persons)
        missing = {"P_TAET", "HP_ALTER"} - set(mid_wege.columns)
        if missing:
            raise ValueError(f"[popsim.trips] MiD diary compatibility needs Wege columns {sorted(missing)}")
        if DIARY_PRIVATE_CAR_DRIVER_LEG not in mid_wege:
            driver_legs = diary_private_car_driver_evidence(mid_wege)
            mid_wege = mid_wege.drop(columns="pkw_fmf")
            mid_wege[DIARY_PRIVATE_CAR_DRIVER_LEG] = driver_legs
        elif "pkw_fmf" in mid_wege:
            mid_wege = mid_wege.drop(columns="pkw_fmf")

    table = build_trip_table(
        persons, mid_wege, escort_purpose=escort_purpose,
        escort_passive_education=escort_passive_education,
        exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
        open_end_donors=open_end_donors, mid_day_placement=placement,
        mid_day_placement_inconsistent_warn_share=mid_day_placement_inconsistent_warn_share, **kwargs,
    )
    # One validator for the first repair, the stage-A re-repair and the final
    # validation, so every pass applies the same open-end rule and the same day rule.
    validator = PlanValidator(
        require_home_closure=require_home_closure,
        vectorized=vectorized_validation,
        keep_open_ends=open_end_donors is not None,
        mid_day_placement=placement,
    )
    repair_report = None
    if repair:
        table, repair_report = validator.repair_trips(table, dwell_model=dwell_model)

    # Cascade stage A: time imputation for coded-time (nan_times) persons with a
    # usable own wegmin_imp1 (missing times only).  Runs AFTER the first repair (the nan_times
    # classification comes from its RepairReport) and BEFORE the resample; the
    # helper re-runs repair_trips on the imputed table so the now-timed chains
    # receive home-end closure, and returns the updated RepairReport whose
    # unfixable set drives stage B (_match_unfixable, attribute-matched replacement).
    if resample and repair_report is not None and repair_report.unfixable_persons:
        table, repair_report = _impute_nan_time_unfixable(
            table, repair_report, validator, random_seed=random_seed, dwell_model=dwell_model,
            whole_chain_fallback_warn_share=time_imputation_whole_chain_fallback_warn_share,
            mode=time_imputation_mode,
        )

    if resample and repair_report is not None and repair_report.unfixable_persons:
        table = _match_unfixable(
            table,
            persons,
            repair_report.unfixable_persons,
            resample_cell_col=resample_cell_col,
            random_seed=random_seed,
            resample_chains=resample_chains,
            donor_match_education_role=donor_match_education_role,
            diary_source_keys=(kwargs.get("household_col", "H_ID"), kwargs.get("person_col", "P_ID")),
        )

    # Issue #258 (ADR-0174): repair, closure append and resample all ran AFTER the
    # diary build's fix_activity_types and can re-break the purpose chain; enforce it
    # once more on the final chain order and assert it, as eqasim's hts.check does.
    table = enforce_purpose_chain_consistency(table, log_tag="[popsim.trips]")

    # Every row, synthetic returns and replaced chains included, must still carry the three markers.
    table[OWN_WORKPLACE_COLUMN] = require_own_workplace_marker(
        table, where="[popsim.trips] build_validated_trip_table").to_numpy()
    table[FOLLOWED_BY_DROPPED_LEG_COLUMN] = require_followed_by_dropped_leg_marker(
        table, where="[popsim.trips] build_validated_trip_table").to_numpy()
    table[TIME_IMPUTED_COLUMN] = require_time_imputed_marker(
        table, where="[popsim.trips] build_validated_trip_table").to_numpy()

    if donor_match_education_role:
        table = table.drop(columns=DIARY_PRIVATE_CAR_DRIVER_LEG)
    report = validator.validate_trips(table)
    return table, report


def _day_placement_marked_persons(table: pd.DataFrame) -> set:
    """The persons with a ``True`` in :data:`DAY_PLACEMENT_INCONSISTENT_COLUMN` (their times, placed by the next-day
    flag, stay inconsistent; ADR-0220); empty without the column (``clock_order``)."""
    if DAY_PLACEMENT_INCONSISTENT_COLUMN not in table.columns:
        return set()
    return set(table.loc[(table[DAY_PLACEMENT_INCONSISTENT_COLUMN] == True).to_numpy(), "person_id"].unique())  # noqa: E712


def _stage_b_donor_rows(table: pd.DataFrame, unfixable, *, log_tag: str) -> pd.DataFrame:
    """The rows of the persons that may give their chain in stage B: not unfixable and not marked inconsistent by the
    day placement (ADR-0220; such a person is unfixable after every repair pass, the exclusion keeps it out of the
    pool on every path). The marked persons outside the unfixable set are counted and logged."""
    marked = _day_placement_marked_persons(table)
    n_marked_extra = len(marked - set(unfixable))
    logger.info("%s stage B donor pool: %d persons marked inconsistent by the day placement are excluded, %d of them "
                "not in the unfixable set (ADR-0220)", log_tag, len(marked), n_marked_extra)
    return table[~table["person_id"].isin(set(unfixable) | marked)]


def _impute_nan_time_unfixable(
    table: pd.DataFrame,
    repair_report,
    validator,
    *,
    random_seed: int,
    dwell_model=None,
    whole_chain_fallback_warn_share: float | None = None,
    mode: str | None = None,
):
    """Cascade stage A: keep coded-time persons' own chains, impute only the missing times.

    Sequencing (documented because the order is load-bearing):

    1. Runs AFTER the first ``repair_trips`` because the ``nan_times``
       classification (which persons have MiD coded times 99/701) is derived
       from its output — a person is a stage A candidate iff they are in the
       unfixable set AND still carry a NaN departure/arrival time (the exact
       condition PlanValidator flags as ``nan_times``).
    2. ``impute_chain_times`` keeps every readable time and fills only the
       missing ones (``time_imputation.plan_chain_imputation`` decides per
       person: partial legs from the own ``wegmin_imp1``, runs of coded legs
       inside the gap between their readable neighbours; a fully coded chain,
       or one whose readable times cannot hold the coded legs, is rewritten
       whole as before). A whole chain needs a complete, code-free
       ``wegmin_imp1`` on every trip; a person stage A cannot impute stays NaN.
       ``time_imputed`` (:data:`TIME_IMPUTED_COLUMN`) is set on the rows the
       shared predicate :func:`legs_with_imputed_times` names for the imputed
       persons (checked against the rows written), and the trip order is
       re-derived from the completed times so the re-repair's midnight repair
       reads each imputed chain in diary order.
    3. The FULL table is then re-repaired: the imputed persons were excluded
       from the first home-end closure pass (NaN times), so the second pass
       closes their chains, recomputes trip_id/first-last/durations/trip_index
       globally, and re-classifies.  Re-repairing the full table (instead of a
       subset) is safe because repair_trips is a no-op for already-repaired
       chains (fix_trip_times leaves consistent times unchanged, closure only
       appends for non-home-ending persons, the recompute step is idempotent)
       and it avoids a fragile subset-concat-recompute sequence.
    4. The second RepairReport's unfixable set (imputation-skipped persons,
       plus any chain the closure append pushed past the plan bound) flows to
       stage B (``_match_unfixable``: attribute-matched replacement; the legacy
       same-cell resample only when the persons frame has no ``sex`` column).

    The stage A RNG is a child stream of the caller's ``random_seed``
    (``RandomState(random_seed + TIME_IMPUTATION_SEED_OFFSET)``) so the
    imputation draws are decorrelated from the resample and jitter streams,
    which both consume ``RandomState(random_seed)`` directly.

    ``dwell_model`` is forwarded to the re-repair's ``repair_trips`` call: for
    stage A persons the re-repair IS their only home-end closure (their NaN
    times excluded them from the first pass entirely), so without threading it
    here they would silently get the constant ``HOME_CLOSURE_DWELL_S`` even
    when the caller asked for the empirical model.
    """
    import numpy as np

    from braunschweig.popsim.time_imputation import (
        DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE,
        MODE_KEEP_READABLE,
        TIME_IMPUTATION_SEED_OFFSET,
        chain_evidence,
        impute_chain_times,
    )

    mode = MODE_KEEP_READABLE if mode is None else mode

    unreadable = (table["departure_time"].isna() | table["arrival_time"].isna()).to_numpy()
    nan_time_persons = (
        set(table.loc[unreadable, "person_id"].unique()) & repair_report.unfixable_persons
    )
    if not nan_time_persons:
        return table, repair_report

    if "wegmin_imp1" not in table.columns:
        # The MiD delivery always carries wegmin_imp1 (MID_WEGE_REQUIRED_COLS);
        # other donor sources (e.g. ENTD) do not.  Without it stage A cannot
        # run — observable, then the legacy stage B resample handles everyone.
        logger.warning(
            "[popsim.trips] stage A time imputation unavailable: column "
            "'wegmin_imp1' is missing from the trip table; %d nan-time persons "
            "go straight to the stage B resample.",
            len(nan_time_persons),
        )
        return table, repair_report

    # The shared predicate (legs_with_imputed_times), decided on the times before the imputation: the seed marks
    # the same legs of the MiD diaries (mark_time_imputed_legs).
    order_col = "W_ID" if "W_ID" in table.columns else "trip_index"
    candidate_rows = table["person_id"].isin(nan_time_persons).to_numpy()
    rule_marks = np.zeros(len(table), dtype=bool)
    candidates = table.loc[candidate_rows]
    if mode == MODE_KEEP_READABLE:
        # The same evidence reading as impute_chain_times and the seed (reported MiD clocks, W_FOLGETAG).
        clock_dep, clock_arr, next_day, _source = chain_evidence(candidates)
    else:
        clock_dep, clock_arr = candidates["departure_time"], candidates["arrival_time"]
        next_day = pd.Series(np.nan, index=candidates.index)
    rule_marks[candidate_rows] = legs_with_imputed_times(
        candidates[["person_id"]], candidates[order_col].to_numpy(), clock_dep.to_numpy(), clock_arr.to_numpy(),
        candidates["wegmin_imp1"].astype(float).to_numpy(), next_day.to_numpy(),
        max_plan_time_seconds=validator.max_plan_time_seconds, mode=mode)

    rng = np.random.RandomState(random_seed + TIME_IMPUTATION_SEED_OFFSET)
    # A person whose placed times stay inconsistent (ADR-0220) never seeds the anchor and dwell pools.
    table, imputation_report = impute_chain_times(
        table,
        nan_time_persons,
        rng=rng,
        max_plan_time_seconds=validator.max_plan_time_seconds,
        whole_chain_fallback_warn_share=(DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE
                                         if whole_chain_fallback_warn_share is None
                                         else whole_chain_fallback_warn_share),
        mode=mode,
        pool_excluded_persons=_day_placement_marked_persons(table),
    )

    if imputation_report.n_imputed == 0:
        # Nothing changed; keep the first report (and skip a redundant repair).
        return table, repair_report

    # impute_chain_times keeps every readable time and writes the missing ones; a trip with an imputed time carries
    # the marker (TIME_IMPUTED_COLUMN), every trip of a person whose whole chain it rewrote. The rows come from the
    # shared predicate, restricted to the persons stage A imputed (a skipped person goes to stage B, which replaces
    # the rows); impute_chain_times reports the rows it wrote. The raise below is a SELF-CONSISTENCY guard only: both
    # sides call the same plan (time_imputation.plan_chain_imputation) on the same rows, so it fires only if the
    # wrapper or the order column diverges (e.g. a later edit of one call site); it does not check the seed's time
    # path, which tests/test_work_time_class_control.py ties to build_trip_table and the first repair. Written
    # before the re-repair, so the synthetic return it appends gets False like every closure. A table without the
    # column (built outside build_trip_table) had no imputed time before this step.
    imputed_rows = rule_marks & table["person_id"].isin(imputation_report.imputed_persons).to_numpy()
    written_rows = imputation_report.imputed_legs.to_numpy(dtype=bool)
    if not np.array_equal(imputed_rows, written_rows):
        raise RuntimeError(
            f"[popsim.trips] stage A: the shared predicate legs_with_imputed_times marks {int(imputed_rows.sum())} "
            f"trips but impute_chain_times wrote times on {int(written_rows.sum())} (differing on "
            f"{int((imputed_rows != written_rows).sum())}); the seed's marker would no longer match the trip table")
    earlier = (require_time_imputed_marker(table, where="[popsim.trips] stage A time imputation").to_numpy()
               if TIME_IMPUTED_COLUMN in table.columns else np.zeros(len(table), dtype=bool))
    table[TIME_IMPUTED_COLUMN] = earlier | imputed_rows
    logger.info("[popsim.trips] stage A: %d trips of %d persons carry imputed times (%s)",
                int(imputed_rows.sum()), imputation_report.n_imputed, TIME_IMPUTED_COLUMN)

    # The first repair ordered each person's trips by departure time with the NaN times last, so a mixed chain's
    # unreadable legs sit at its end, and the re-repair's time repair (in trip_id order) would read a gap-filled leg
    # as following the person's last trip: the clock-order repair (hts.fix_trip_times) shifts it by 24 h, the
    # flag-placed repair (mid_day_placement) calls the chain inconsistent. Re-derive the order
    # from the now complete times: diary order for the imputed persons, unchanged for everyone else (their rows
    # are already in this order; the still-NaN rows of skipped persons stay last). Part of the keep_readable mode
    # only: the whole_chain mode reproduces the base trip build byte-identically, re-sort included.
    if mode == MODE_KEEP_READABLE:
        table = table.sort_values(["person_id", "departure_time"], kind="stable", ignore_index=True)
        table["trip_id"] = range(len(table))

    table, second_report = validator.repair_trips(table, dwell_model=dwell_model)
    return table, second_report


# Matching keys for the stage B attribute-matched chain replacement, in
# priority order: match_donors relaxes keys FROM THE END of this list, so the
# order encodes priority and the FIRST key (sex) is never relaxed.  Mirrors the
# ENTD diary-donor chain matching (braunschweig.popsim.sources.entd).  Keys
# missing from the persons frame are dropped with a logged warning.
# RegioStaR7 is the SYNTHETIC HOME's cell RS7, joined onto the merged
# PopulationSim output by braunschweig.popsim.stage.join_cell_attributes and
# expanded onto every person; older cell parquets without the column trigger
# the logged drop and the matching falls back to the non-spatial key list.
MATCHED_REPLACEMENT_COLUMNS = [
    "sex", "age_class", "employed", "socioprofessional_class", "RegioStaR7",
]

# Continuous matching columns derived from a differently-named raw column.
_MATCHED_REPLACEMENT_SOURCE_COLUMN = {"age_class": "age"}

# Child-stream offset for the stage B matching RNG: match_donors consumes
# RandomState(random_seed + MATCHED_REPLACEMENT_SEED_OFFSET), decorrelated from
# the jitter / legacy-resample streams (RandomState(random_seed)) and the
# stage A imputation stream (random_seed + TIME_IMPUTATION_SEED_OFFSET = 4159).
MATCHED_REPLACEMENT_SEED_OFFSET = 7211

# Below this donor-match rate, expand_persons_to_trips is assumed to be hitting a
# join defect (wrong key, format mismatch) rather than the expected small share of
# genuinely immobile / unmatched MiD donors. ASSUMPTION: chosen conservatively, not
# fitted to observed data; revisit if a legitimate high-immobility scenario trips it.
MIN_EXPECTED_TRIP_MATCH_RATE = 0.5


def _own_open_end_decisions(table: pd.DataFrame, unfixable_persons) -> pd.Series | None:
    """Each unfixable person's own open-day-end decision, read before their rows are replaced.

    ``None`` when the trip table carries no decision column (feature off). The
    decision is one value per chain (the PlanValidator enforces it), so the first
    row per person is the person's decision.
    """
    from braunschweig.popsim.plan_validation import KEEPS_OPEN_END_COLUMN

    if KEEPS_OPEN_END_COLUMN not in table.columns:
        return None
    rows = table.loc[table["person_id"].isin(set(unfixable_persons)), ["person_id", KEEPS_OPEN_END_COLUMN]]
    return rows.drop_duplicates(subset="person_id").set_index("person_id")[KEEPS_OPEN_END_COLUMN]


def _log_open_end_decision_changes(own_decisions: pd.Series | None, table: pd.DataFrame) -> None:
    """Log how many replaced persons got a chain whose open-day-end decision differs from their own.

    The decision follows the chain source (issue #694), so a replaced person takes the
    replacing chain's decision; this makes the size and direction of that switch
    observable. Persons without a replacement chain (home-only) are not counted.
    """
    from braunschweig.popsim.plan_validation import KEEPS_OPEN_END_COLUMN

    if own_decisions is None:
        return
    replaced = (
        table.loc[table["person_id"].isin(own_decisions.index), ["person_id", KEEPS_OPEN_END_COLUMN]]
        .drop_duplicates(subset="person_id").set_index("person_id")[KEEPS_OPEN_END_COLUMN]
    )
    own = own_decisions.reindex(replaced.index)
    # Compared with == so a (defective) null counts as neither direction instead of
    # being cast to True; the PlanValidator rejects nulls afterwards.
    n_open_to_closed = int(((own == True) & (replaced == False)).sum())  # noqa: E712
    n_closed_to_open = int(((own == False) & (replaced == True)).sum())  # noqa: E712
    n_changed = n_open_to_closed + n_closed_to_open
    n_replaced = len(replaced)
    logger.info(
        "[popsim.trips] stage B: replaced persons whose open-end decision changed: %d/%d (%.1f%%), "
        "open->closed %d, closed->open %d",
        n_changed, n_replaced, 100.0 * n_changed / max(n_replaced, 1),
        n_open_to_closed, n_closed_to_open,
    )


def _recompute_chain_ids(table: pd.DataFrame) -> pd.DataFrame:
    """Re-derive trip_id / first-last / durations / trip_index on the final frame.

    Same recompute sequence as ``PlanValidator.repair_trips`` step 4: replaced
    donor chains carry the DONOR's stale ``trip_id`` / ``trip_index``, which
    would otherwise collide with the kept persons' rows.
    """
    from data.hts import hts

    table = table.sort_values(["person_id", "departure_time"]).reset_index(drop=True)
    table["trip_id"] = range(len(table))
    table = hts.compute_first_last(table)
    table["trip_duration"] = table["arrival_time"] - table["departure_time"]
    hts.compute_activity_duration(table)  # modifies in-place, no return
    table["trip_index"] = table.groupby("person_id").cumcount()
    return table


def _require_diary_recipient_columns(persons: pd.DataFrame) -> None:
    missing = {"sex", "P_TAET", "HP_ALTER", "P_FSCHEIN"} - set(persons.columns)
    if missing:
        raise ValueError(f"[popsim.trips] MiD diary compatibility needs person columns {sorted(missing)}")


def _match_valid_chain_pool(targets, pool, columns, *, random_seed):
    """Apply the usual stage-B matching and first-key feasibility to one pool."""
    from braunschweig.popsim.chain_matching import effective_minimum_observations
    from synthesis.population.matched import match_donors

    n_unfixable = len(targets)
    unmatched = Counter(no_eligible_pool=0, below_first_key_minimum=0, matcher_failure=0)
    assignment = pd.DataFrame(columns=["person_id", "hts_id"])
    if len(pool) == 0:
        unmatched["no_eligible_pool"] = n_unfixable
        logger.warning(
            "[popsim.trips] stage B matching: the valid-chain donor pool is "
            "EMPTY; all %d unfixable persons become trip-less (home-only). "
            "This signals a broken trip table, not a tolerable fallback.",
            n_unfixable,
        )
    else:
        minimum_observations = effective_minimum_observations(len(pool))

        # Feasibility pre-filter on the FIRST key: match_donors never relaxes
        # it, and a single infeasible target would raise RuntimeError for the
        # whole call. Targets whose first-key value has too few donors are
        # left trip-less individually (logged below) instead of aborting all.
        first_key = columns[0]
        donor_counts = pool[first_key].value_counts()
        feasible_values = set(
            donor_counts[donor_counts >= minimum_observations].index
        )
        feasible = targets[first_key].isin(feasible_values)
        n_infeasible = int((~feasible).sum())
        unmatched["below_first_key_minimum"] = n_infeasible
        if n_infeasible > 0:
            logger.warning(
                "[popsim.trips] stage B matching: %d/%d unfixable persons are "
                "unmatchable (their '%s' value has < %d valid-chain donors) "
                "and become trip-less (home-only). A high rate signals a "
                "broken donor pool, not a tolerable fallback.",
                n_infeasible, n_unfixable, first_key, minimum_observations,
            )
        targets = targets.loc[feasible]

        if len(targets) > 0:
            try:
                assignment = match_donors(
                    targets[["person_id"] + columns],
                    pool[["hts_id", "weight"] + columns],
                    matching_columns=columns,
                    minimum_observations=minimum_observations,
                    random_seed=random_seed,
                )
            except RuntimeError:
                unmatched["matcher_failure"] = len(targets)
                # Belt-and-braces: the pre-filter above should prevent this;
                # if it fires anyway, leave the remaining persons trip-less
                # and report loudly rather than crashing the trips build.
                logger.error(
                    "[popsim.trips] stage B matching: match_donors failed at "
                    "full relaxation for %d unfixable persons; they become "
                    "trip-less (home-only). Investigate the donor pool.",
                    len(targets),
                )

    return assignment, unmatched


def _match_compatible_diaries(targets, pool, valid_table, columns, *, diary_source_keys, random_seed):
    """Use only the observed respondent's class and retained legs for eligibility."""
    from braunschweig.popsim.attributes import diary_match_classes, requires_driver_free_diary
    from braunschweig.popsim.chain_matching import effective_minimum_observations

    # These are the join keys on both sides, already set to the current diary
    # source by build_trip_table. Attributes on the Wege side have the _weg suffix.
    age, status = "HP_ALTER_weg", "P_TAET_weg"
    observed_columns = [*diary_source_keys, age, status, DIARY_PRIVATE_CAR_DRIVER_LEG]
    missing = set(observed_columns) - set(valid_table.columns)
    if missing:
        raise ValueError(f"[popsim.trips] MiD diary compatibility needs trip columns {sorted(missing)}")
    observed = valid_table.loc[~valid_table["is_synthetic_closure"], ["person_id", *observed_columns]]
    classes = diary_match_classes(observed[status], observed[age], allow_invalid_age=True)
    class_columns = list(classes)
    has_evidence = (
        observed[list(diary_source_keys)].notna().all(axis=1)
        & classes["education_age_band"].notna()
        & observed[DIARY_PRIVATE_CAR_DRIVER_LEG].isin([True, False])
    )
    incomplete = observed.loc[~has_evidence, "person_id"]
    identities = pd.concat([observed[["person_id", *diary_source_keys]], classes], axis=1).drop_duplicates()
    unique = identities.loc[
        ~identities["person_id"].duplicated(keep=False) & ~identities["person_id"].isin(incomplete)
    ].set_index("person_id")
    drivers = observed.loc[observed[DIARY_PRIVATE_CAR_DRIVER_LEG].eq(True), "person_id"]
    eligible = pool.loc[pool["hts_id"].isin(unique.index)]
    n_excluded = len(pool) - len(eligible)
    log = logger.warning if n_excluded else logger.info
    log(
        "[popsim.trips] stage B compatibility: excluded %d/%d valid-chain donors (%.1f%%) "
        "with missing or conflicting observed diary evidence.",
        n_excluded, len(pool), 100.0 * n_excluded / max(len(pool), 1),
    )

    groups = diary_match_classes(targets["P_TAET"], targets["HP_ALTER"])
    groups["driver_free"] = requires_driver_free_diary(targets["P_FSCHEIN"], targets["HP_ALTER"])
    # The soft employment key belongs to the synthetic donor. Preserve it for
    # the matcher, using the observed respondent's employment only for eligibility.
    eligible_classes = unique[class_columns].reindex(eligible["hts_id"])
    donors_by_class = eligible_classes.groupby(class_columns, sort=False).indices
    rng = np.random.RandomState(random_seed)
    assignments = []
    unmatched = Counter(no_eligible_pool=0, below_first_key_minimum=0, matcher_failure=0)
    full_pool_minimum = effective_minimum_observations(len(eligible))
    relaxed_classes = relaxed_persons = n_classes = 0
    for (*diary_class, driver_free), group in groups.groupby(class_columns + ["driver_free"], sort=True):
        n_classes += 1
        child_seed = int(rng.randint(0, 2**32, dtype=np.uint32))
        candidates = eligible.iloc[donors_by_class.get(tuple(diary_class), [])]
        if driver_free:
            candidates = candidates.loc[~candidates["hts_id"].isin(drivers)]
        if candidates.empty:
            unmatched["no_eligible_pool"] += len(group)
            logger.warning(
                "[popsim.trips] stage B compatibility: no eligible donors for %d unfixable persons "
                "(class %s, driver-free required: %s).",
                len(group), tuple(diary_class), driver_free,
            )
            continue
        # The first-key minimum is applied per class pool (ADR-0226); a class pool smaller than twice the
        # legacy minimum gets a lower floor. Counted here so the relaxation is visible next to the OFF path.
        if effective_minimum_observations(len(candidates)) < full_pool_minimum:
            relaxed_classes += 1
            relaxed_persons += len(group)
        assignment, group_unmatched = _match_valid_chain_pool(
            targets.loc[group.index], candidates, columns, random_seed=child_seed,
        )
        unmatched.update(group_unmatched)
        if not assignment.empty:
            assignments.append(assignment)
    (logger.warning if relaxed_persons else logger.info)(
        "[popsim.trips] stage B compatibility: first-key minimum %d of the eligible pool; %d/%d class pools "
        "below it apply a lower per-class minimum to %d/%d unfixable persons (%.1f%%).",
        full_pool_minimum, relaxed_classes, n_classes, relaxed_persons, len(targets),
        100.0 * relaxed_persons / max(len(targets), 1),
    )
    if assignments:
        return pd.concat(assignments, ignore_index=True), unmatched
    return pd.DataFrame(columns=["person_id", "hts_id"]), unmatched


def _match_unfixable(
    table: pd.DataFrame,
    persons: pd.DataFrame,
    unfixable_persons,
    *,
    resample_cell_col: str | None,
    random_seed: int,
    resample_chains,
    donor_match_education_role: bool = False,
    diary_source_keys: tuple[str, str] = ("H_ID", "P_ID"),
) -> pd.DataFrame:
    """Cascade stage B: replace unfixable persons' chains by attribute matching.

    Each unfixable person is matched to a VALID-chain donor person (post
    stage A) via the reusable hierarchical-relaxation matcher
    ``synthesis.population.matched.match_donors`` on
    ``MATCHED_REPLACEMENT_COLUMNS`` and inherits the matched donor's FULL
    final (post-repair) chain; the copied rows carry ``chain_donor_id`` (the
    donor's person_id) for traceability, consistent with the ENTD diary-donor
    chain matching convention (``braunschweig.popsim.sources.entd``).

    Replaces the legacy same-cell (``resample_cell_col``) draw: at 1 % sampling
    31.8 % of unfixable persons had NO same-cell donor (pool of 1-3 chains) and
    fell back to home-only plans — attribute similarity over the whole valid
    pool is both better-covered and behaviourally closer.  Home-only (=
    trip-less, no rows in the table) remains ONLY as the loudly-logged catch
    for match failures: persons whose ``sex`` value (the never-relaxed first
    key) has fewer donors than ``minimum_observations``, or — belt-and-braces —
    a ``RuntimeError`` from full-relaxation failure.

    Fallback transparency: when the persons frame carries no ``sex`` column at
    all (minimal unit-test fixtures), the matching is impossible and the
    legacy same-cell resample (``resample_chains``) handles everyone — logged
    loudly, never silent.

    Determinism: ``match_donors`` is seeded with
    ``random_seed + MATCHED_REPLACEMENT_SEED_OFFSET`` (see the constant's
    comment for the stream layout).
    """
    # Reusing the legacy statistical-matching machinery from the shared
    # synthesis tree is established practice in this package (see
    # braunschweig.popsim.sources.entd, which wraps the same helper).
    from braunschweig.popsim.chain_matching import derive_age_class

    unfixable = set(unfixable_persons)
    n_unfixable = len(unfixable)

    # One attribute row per unique synthetic person (like build_trip_table).
    persons_unique = persons.drop_duplicates(subset="person_id").copy()

    if donor_match_education_role:
        _require_diary_recipient_columns(persons_unique)
    if "sex" not in persons_unique.columns:
        logger.warning(
            "[popsim.trips] stage B: persons frame carries no 'sex' column, so "
            "attribute-matched chain replacement is impossible; falling back to "
            "the legacy same-cell resample for all %d unfixable persons.",
            n_unfixable,
        )
        return _resample_unfixable(
            table, persons, unfixable_persons,
            resample_cell_col=resample_cell_col,
            random_seed=random_seed,
            resample_chains=resample_chains,
        )

    # Read before the unfixable rows are dropped (after the legacy delegation above,
    # which logs the same rate itself).
    own_open_end_decisions = _own_open_end_decisions(table, unfixable)

    # Matching keys actually available on the persons frame; missing keys are
    # dropped with a logged warning (never silently).
    columns = []
    for column in MATCHED_REPLACEMENT_COLUMNS:
        source_column = _MATCHED_REPLACEMENT_SOURCE_COLUMN.get(column, column)
        if source_column not in persons_unique.columns:
            logger.warning(
                "[popsim.trips] stage B matching: key '%s' dropped because "
                "column '%s' is missing on the persons frame.",
                column, source_column,
            )
            continue
        if column == "age_class":
            persons_unique["age_class"] = derive_age_class(persons_unique["age"])
        columns.append(column)

    # Pool = persons with VALID chains after stage A (rows kept in the table
    # and not classified unfixable); one row per person, weight 1.0 (the
    # synthetic frame is already expanded), hts_id = their person_id.
    valid_table = _stage_b_donor_rows(table, unfixable, log_tag="[popsim.trips]")
    valid_chain_persons = set(valid_table["person_id"].unique())
    pool = persons_unique[
        persons_unique["person_id"].isin(valid_chain_persons)
    ].copy()
    pool = pool.rename(columns={"person_id": "hts_id"})
    pool["weight"] = 1.0

    targets = persons_unique[persons_unique["person_id"].isin(unfixable)]

    stage_b_seed = random_seed + MATCHED_REPLACEMENT_SEED_OFFSET
    if donor_match_education_role:
        assignment, unmatched = _match_compatible_diaries(
            targets, pool, valid_table, columns, diary_source_keys=diary_source_keys,
            random_seed=stage_b_seed,
        )
    else:
        assignment, unmatched = _match_valid_chain_pool(targets, pool, columns, random_seed=stage_b_seed)

    matched_ids = assignment["person_id"]
    n_matched = len(matched_ids)
    n_home_only = n_unfixable - n_matched
    if (not matched_ids.is_unique or not matched_ids.isin(unfixable).all()
            or sum(unmatched.values()) != n_home_only):
        raise RuntimeError("[popsim.trips] stage B matched and unmatched outcomes do not reconcile")

    # Matched persons inherit the matched donor's FULL final chain; the donor
    # is recorded per trip row as chain_donor_id (entd.py convention).
    replacement_rows = None
    if len(assignment) > 0:
        replacement_rows = valid_table.merge(
            assignment.rename(columns={"person_id": "_target_person_id"}),
            left_on="person_id",
            right_on="hts_id",
            how="inner",
        )
        replacement_rows["chain_donor_id"] = replacement_rows["hts_id"]
        replacement_rows["person_id"] = replacement_rows["_target_person_id"]
        replacement_rows = replacement_rows.drop(
            columns=["_target_person_id", "hts_id"]
        )

    log = logger.warning if n_home_only > 0 else logger.info
    log(
        "[popsim.trips] stage B: %d unfixable persons -> %d matched chains, "
        "%d home-only (trip-less persons without trip rows; expected ~0). Reasons: %s.",
        n_unfixable, n_matched, n_home_only, dict(unmatched),
        extra={"stage_b_unmatched": dict(unmatched)},
    )

    if replacement_rows is not None:
        table = pd.concat([valid_table, replacement_rows],
                          ignore_index=True, sort=False)
    else:
        # Everyone unmatched: only the valid persons keep rows (home-only
        # persons are trip-less by the eqasim stay-home convention).
        table = valid_table

    _log_open_end_decision_changes(own_open_end_decisions, table)
    return _recompute_chain_ids(table)


def _resample_unfixable(
    table: pd.DataFrame,
    persons: pd.DataFrame,
    unfixable_persons,
    *,
    resample_cell_col: str | None,
    random_seed: int,
    resample_chains,
) -> pd.DataFrame:
    """Replace unfixable persons' chains with same-cell donor chains; rebuild ids.

    Donor chains are the FINAL (post-repair) chains of the valid persons that
    live in the same ``resample_cell_col`` cell as an unfixable person; donor
    pools are only built for cells that actually contain unfixable persons (the
    full population can be ~1 M persons, so materialising every cell's pool
    would be wasteful).  Unfixable persons without any same-cell donor receive
    resample_chains' home-only fallback row (NaN times); those rows are dropped
    here — in the eqasim trips contract a stay-at-home person simply has no
    trips — and the drop count is logged.

    After the replacement, ``trip_id`` / ``is_first_trip`` / ``is_last_trip`` /
    ``trip_duration`` / ``activity_duration`` / ``trip_index`` are re-derived on
    the final sorted frame (same recompute sequence as
    ``PlanValidator.repair_trips`` step 4) because the donor chains carry the
    DONOR's ids, which would otherwise collide with the kept persons' rows.
    """
    import numpy as np

    # person -> cell mapping (one row per unique person, like build_trip_table).
    persons_unique = persons.drop_duplicates(subset="person_id")
    if resample_cell_col is not None:
        person_cells = dict(
            zip(persons_unique["person_id"], persons_unique[resample_cell_col])
        )
    else:
        person_cells = {}

    # Donor pools: valid persons' final chains, only for the cells that contain
    # at least one unfixable person.  Chains are stored WITHOUT person_id
    # (resample_chains assigns the recipient's person_id).
    needed_cells = {
        person_cells[p] for p in unfixable_persons if p in person_cells
    }
    donor_chains: dict = {cell: [] for cell in needed_cells}
    valid_table = _stage_b_donor_rows(table, unfixable_persons, log_tag="[popsim.trips]")
    # Sorted iteration over donor person ids for deterministic pool order.
    for person_id, chain in valid_table.sort_values(
        ["person_id", "departure_time"]
    ).groupby("person_id", sort=True):
        cell = person_cells.get(person_id)
        if cell in donor_chains:
            donor_chains[cell].append(chain.drop(columns=["person_id"]))

    own_open_end_decisions = _own_open_end_decisions(table, unfixable_persons)
    table = resample_chains(
        table,
        unfixable_persons,
        person_cells,
        donor_chains,
        rng=np.random.RandomState(random_seed),
    )

    # Drop home-only fallback rows (NaN times): in the trips contract a person
    # without trips simply has no rows; activities.py gives them a single home
    # activity.  Observable, not silent.
    nan_rows = table["departure_time"].isna() | table["arrival_time"].isna()
    if nan_rows.any():
        dropped_persons = table.loc[nan_rows, "person_id"].nunique()
        logger.warning(
            "[popsim.trips] %d resampled persons had no same-cell donor and become "
            "trip-less (home-only) persons; their %d placeholder rows are dropped "
            "from the trips table.",
            dropped_persons, int(nan_rows.sum()),
        )
        table = table[~nan_rows]

    # The home-only placeholder rows carry no open-day-end decision, so the concat
    # inside resample_chains turned the bool column into object; with them dropped,
    # restore bool. Only when no null is left: astype(bool) would turn a null into
    # True, and a null is a defect the PlanValidator must still see and reject.
    from braunschweig.popsim.plan_validation import KEEPS_OPEN_END_COLUMN
    if KEEPS_OPEN_END_COLUMN in table.columns and table[KEEPS_OPEN_END_COLUMN].notna().all():
        table = table.assign(**{KEEPS_OPEN_END_COLUMN: table[KEEPS_OPEN_END_COLUMN].astype(bool)})
    _log_open_end_decision_changes(own_open_end_decisions, table)

    # Re-derive ids and derived columns on the final frame: donor chains carry
    # the donor's trip_id / trip_index, which are stale for the recipient.
    return _recompute_chain_ids(table)
