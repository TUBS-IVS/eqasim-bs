"""Give weekend-surveyed donor households weekday plans by remapping their
``source_H_ID``/``source_P_ID`` to a matched weekday household (HH-first, then
person-level fallback). Sibling of ``member_completion``; runs after it.
"""
from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from braunschweig.popsim.attributes import (
    EMPLOYED_TAET,
    FINE_CHILD_AGE_BAND_EDGES,
    PT_SUBSCRIPTION_FKARTE,
    STUDENT_TAET,
    diary_match_classes,
    requires_driver_free_diary,
)
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.popsim.sampling import draw_prepared_choice, prepare_weighted_choice, weighted_choice
from braunschweig.popsim.stratum import cell_urban_class_from_rs7

logger = logging.getLogger(__name__)

# Soft keys ordered HIGH→LOW priority (dropped from the END first). ``size`` AND
# ``regiostar7`` are separate HARD keys (always required): equal size so the
# person-to-person role alignment is feasible, equal RegioStaR so the borrowed
# weekday plan comes from the SAME spatial type (distances / mode choice depend
# strongly on urbanity) -- user decision 2026-06-18.
SOFT_KEYS_BY_PRIORITY = ("car_class", "any_license", "any_pt", "hh_type5", "oek_status")
HARD_KEYS = ("size", "regiostar7")
#: Student status keys (A1 of the student design, ADR-0211). The household feature ``has_student`` is a soft key
#: that binds only a target household with a student aged :data:`HH_STUDENT_MIN_AGE_YEARS` or older and is
#: relaxed LAST (it sits in front of :data:`SOFT_KEYS_BY_PRIORITY`). The person key ``student``
#: (``P_TAET == STUDENT_TAET``, no age bound) binds a student target only and is likewise relaxed last.
STUDENT_KEY = "student"
HH_STUDENT_KEY = "has_student"
HH_STUDENT_MIN_AGE_YEARS = 18


def _car_class(n_cars: pd.Series) -> np.ndarray:
    n = pd.to_numeric(n_cars, errors="raise").astype(int)
    return np.where(n <= 0, "0", np.where(n == 1, "1", "2plus"))


def _is_adult_student(members: pd.DataFrame) -> pd.Series:
    """True for members with ``P_TAET == STUDENT_TAET`` aged :data:`HH_STUDENT_MIN_AGE_YEARS` or older (a
    missing age is not an adult). The one definition behind ``has_student``, the student-first pairing of
    :func:`align_members` and the ``household_pairs`` count."""
    return (members["P_TAET"].eq(STUDENT_TAET)
            & (pd.to_numeric(members["HP_ALTER"], errors="coerce") >= HH_STUDENT_MIN_AGE_YEARS))


def build_hh_features(households: pd.DataFrame, persons: pd.DataFrame, *,
                      student_key: bool = False) -> pd.DataFrame:
    """Household match features. With ``student_key`` the column :data:`HH_STUDENT_KEY` is added: True when a
    member has ``P_TAET == STUDENT_TAET`` and is at least :data:`HH_STUDENT_MIN_AGE_YEARS` old. Without it the
    frame is exactly today's (``persons`` then needs no ``P_TAET`` here)."""
    has_lic = persons.assign(_lic=persons["P_FSCHEIN"].eq(1)).groupby("H_ID")["_lic"].any()
    has_pt = persons.assign(
        _pt=persons["P_FKARTE"].isin(PT_SUBSCRIPTION_FKARTE)
    ).groupby("H_ID")["_pt"].any()
    feats = pd.DataFrame({
        "size": households["H_GR"].astype(int).to_numpy(),
        "hh_type5": households["hh_type5"].to_numpy(),
        "oek_status": households["oek_status"].to_numpy(),
        "regiostar7": households["RegioStaR7"].to_numpy(),
        "car_class": _car_class(households["H_ANZAUTO"]),
    }, index=households["H_ID"].to_numpy())
    feats.index.name = "H_ID"
    feats["any_license"] = has_lic.reindex(feats.index).fillna(False).to_numpy()
    feats["any_pt"] = has_pt.reindex(feats.index).fillna(False).to_numpy()
    feats["H_GEW"] = households.set_index("H_ID")["H_GEW"].reindex(feats.index).to_numpy()
    if student_key:
        has_student = persons.assign(_student=_is_adult_student(persons)).groupby("H_ID")["_student"].any()
        feats[HH_STUDENT_KEY] = has_student.reindex(feats.index).fillna(False).to_numpy(dtype=bool)
    return feats


def match_household(target_id, target_feats, weekday_feats, *, rng, weekday_by_key=None,
                    student_key: bool = False):
    """Find a weekday household of EQUAL size AND EQUAL RegioStaR (the hard keys),
    matching as many soft keys as possible (drop the lowest-priority soft key
    first). Returns ``(matched_H_ID, relaxation_level)`` or ``(None, None)`` if no
    weekday household shares the target's size and RegioStaR (caller then uses the
    person-level fallback). The match never crosses spatial type.

    ``weekday_by_key`` is an optional precomputed ``{(size, regiostar7): subframe}``
    lookup (``weekday_feats`` grouped on the two hard keys). When given, the pool is
    fetched in O(1) instead of re-scanning the full ``weekday_feats`` on every call
    (the dominant cost over tens of thousands of weekend households). The grouped
    subframe preserves ``weekday_feats``'s row order and ``weighted_choice`` draws
    over ``sorted(ids)``, so the result is BYTE-IDENTICAL to the boolean-mask path.

    ``student_key`` (A1, ADR-0211; needs :data:`HH_STUDENT_KEY` in both feature frames, see
    :func:`build_hh_features`): a target household WITH a student (``target_feats[HH_STUDENT_KEY]``) uses the
    ladder ``(HH_STUDENT_KEY, *SOFT_KEYS_BY_PRIORITY)``, so a donor household with a student is given up
    last; its ``level`` then counts up to ``len(SOFT_KEYS_BY_PRIORITY) + 1``. Every other target keeps today's
    ladder and today's level. Exactly one ``weighted_choice`` per call in every case, so the shared rng stream
    does not move. With ``student_key=False`` nothing differs from the pre-A1 function.
    """
    ladder = SOFT_KEYS_BY_PRIORITY
    if student_key:
        for frame_name, frame in (("target_feats", target_feats), ("weekday_feats", weekday_feats)):
            names = frame.index if isinstance(frame, pd.Series) else frame.columns
            if HH_STUDENT_KEY not in names:
                raise KeyError(f"match_household: student_key needs the feature {HH_STUDENT_KEY!r} in "
                               f"{frame_name} (build_hh_features(..., student_key=True))")
        if bool(target_feats[HH_STUDENT_KEY]):
            ladder = (HH_STUDENT_KEY,) + SOFT_KEYS_BY_PRIORITY
    if weekday_by_key is not None:
        pool = weekday_by_key.get(
            (target_feats["size"], target_feats["regiostar7"])
        )
        if pool is None or len(pool) == 0:
            return None, None
    else:
        pool = weekday_feats[
            (weekday_feats["size"] == target_feats["size"])
            & (weekday_feats["regiostar7"] == target_feats["regiostar7"])
        ]
        if len(pool) == 0:
            return None, None
    active = list(ladder)
    while True:
        narrowed = pool
        for key in active:
            narrowed = narrowed[narrowed[key] == target_feats[key]]
        if len(narrowed) > 0:
            ids = sorted(narrowed.index.tolist())
            level = len(ladder) - len(active)
            return weighted_choice(ids, narrowed.loc[ids, "H_GEW"].to_numpy(), rng=rng), level
        if not active:
            ids = sorted(pool.index.tolist())  # size + RegioStaR only
            return (weighted_choice(ids, pool.loc[ids, "H_GEW"].to_numpy(), rng=rng),
                    len(ladder))
        active.pop()  # drop the lowest-priority remaining soft key


AGE_BAND_EDGES = (-1, 5, 13, 17, 200)


def _split_child_age_range():
    """Inclusive age range of the coarse band the fine edges split, from the edges themselves.

    ``pd.cut`` bins are right-closed, so a coarse band ``(lower, upper]`` covers the ages
    ``lower + 1 .. upper``. The split band is the coarse band that contains the edge(s) the
    fine set adds (here: 9, inside the coarse ``(5, 13]`` band -> ages 6-13).
    """
    added = sorted(set(FINE_CHILD_AGE_BAND_EDGES) - set(AGE_BAND_EDGES))
    if not added:
        raise ValueError("FINE_CHILD_AGE_BAND_EDGES adds no edge to AGE_BAND_EDGES")
    lower = max(edge for edge in AGE_BAND_EDGES if edge < added[0])
    upper = min(edge for edge in AGE_BAND_EDGES if edge >= added[-1])
    return lower + 1, upper


#: The ONE coarse band (:data:`AGE_BAND_EDGES`) that :data:`FINE_CHILD_AGE_BAND_EDGES`
#: splits, as the inclusive age range ``(6, 13)``. The crossing counters
#: (:func:`count_pair_band_crossings` here, the diary counter in ``diary_plan_match``) report
#: over exactly the persons inside it -- the only ones the fine bands can move -- so the rate
#: is not diluted by adults, for whom the two edge sets are identical. Derived from the two
#: edge tuples rather than typed as literals, so it cannot drift away from them.
SPLIT_CHILD_AGE_RANGE = _split_child_age_range()


def _validate_age_band_edges(edges, *, what: str) -> list:
    """Return ``edges`` as a list after checking it is a usable ``pd.cut`` bin spec.

    Raises here, naming the parameter and the caller, rather than letting ``pd.cut``
    fail deep inside :func:`_person_keys` with a message that names neither.
    """
    values = list(edges)
    if len(values) < 2:
        raise ValueError(f"{what}: age_band_edges needs at least 2 edges, got {values}")
    if any(b <= a for a, b in zip(values, values[1:])):
        raise ValueError(f"{what}: age_band_edges must be strictly increasing, got {values}")
    return values


def age_band_index(ages: pd.Series, edges=AGE_BAND_EDGES) -> np.ndarray:
    """Band index of each age under ``edges`` (default: the coarse production bands)."""
    return pd.cut(ages, bins=list(edges), labels=False).to_numpy()


def align_members(target_members: pd.DataFrame, donor_members: pd.DataFrame, *,
                  age_band_edges=AGE_BAND_EDGES, passenger_key: bool = False, lift_free_never: bool = False,
                  student_key: bool = False):
    """Greedily pair each target member to a distinct donor member by
    (age band, sex), falling back to age band only, then any free donor.

    Each paired target member inherits its donor's plan source, so the bands decide
    whose recorded day a child receives: under the coarse :data:`AGE_BAND_EDGES` a
    first-grader and a 13-year-old are interchangeable here exactly as they were in the
    diary match (issue #386). Pass :data:`FINE_CHILD_AGE_BAND_EDGES` to separate them.

    The number of pairs returned is ``min(len(target_members), len(donor_members))``
    under ANY edge set -- every target member takes some free donor through the
    ``any_free`` fallback -- and this function consumes no rng. Changing the bands
    therefore changes WHICH donor a member is paired with without changing how many
    person-level fallback draws the caller makes afterwards, i.e. without moving the
    shared completion rng stream.

    ``passenger_key`` (ADR-0162): when True, each (age band, sex) and (age band) tier is
    first tried among the donors of the target's passenger access class
    (:func:`passenger_never_class`), so a member whose own answer is "never a car passenger"
    is paired with the donor whose day has no lift whenever the household offers one. It
    reorders the tiers only: the pair count and the rng are untouched.

    ``lift_free_never`` (ADR-0166, needs ``passenger_key`` and the donor column
    :data:`DONOR_LIFT_COLUMN`): a "never" target first looks for a donor whose handed-over diary
    has no car-passenger trip -- a lift-free "never" donor in its (age band, sex) and (age band)
    cell, then a lift-free donor of the other class in the same cells -- and only then falls
    back to the tiers above. The class key alone is not enough: a "never" respondent may
    report a lift themselves (ADR-0121), and a household may have no "never" member in the
    band at all. The age band stays the stronger key: no lift-free donor of another band is
    preferred. Targets of the other class keep the ``passenger_key`` tiers unchanged. Again a
    reordering only: pair count and rng are untouched.

    ``student_key`` (A1, ADR-0211; needs ``P_TAET`` in both member frames): a target member with
    ``P_TAET == STUDENT_TAET`` aged :data:`HH_STUDENT_MIN_AGE_YEARS` or older (a younger student goes through
    today's ladder, lead decision 13) is first paired with a free STUDENT donor member: of the same age band and sex,
    else of the same age band, else any student donor member (the student status outranks sex and age band;
    each tier runs over all student targets before the next, so a looser pair never takes the donor of an
    exact one). These pairs are made before the main loop, so an earlier non-student member cannot take the
    student donor first; a student target without any free student donor, and every non-student member, then
    goes through the tiers above in the target order as before. A household without a student target is therefore paired
    exactly as without the flag. Pair count and rng are untouched here too (the pairs are returned in target
    order).
    """
    _require_lift_free_refines_class_key(passenger_key, lift_free_never, what="align_members")
    d_band = age_band_index(donor_members["HP_ALTER"], edges=age_band_edges)
    d_sex = donor_members["HP_SEX"].to_numpy()
    used = np.zeros(len(donor_members), dtype=bool)
    t_band = age_band_index(target_members["HP_ALTER"], edges=age_band_edges)
    t_sex = target_members["HP_SEX"].to_numpy()
    if passenger_key:
        d_never = _require_passenger_class(donor_members, what="align_members donor members")
        t_never = _require_passenger_class(target_members, what="align_members target members")
    if lift_free_never:
        d_lift_free = ~_require_donor_lift(donor_members, what="align_members donor members")
    pairs = []
    student_pairs = {}
    if student_key:
        d_student = donor_members["P_TAET"].eq(STUDENT_TAET).to_numpy()
        # Only a student aged HH_STUDENT_MIN_AGE_YEARS or older is paired student-first: a younger student counts
        # only in the person path (lead decision 13) and goes through today's ladder here. A missing age is no
        # adult (NaN compares False), as in build_hh_features.
        t_student = _is_adult_student(target_members).to_numpy()
        # Tier by tier over ALL student targets, so a looser student pair never takes the student donor
        # an exact one would have used: (age band, sex), then age band, then student status alone.
        student_tiers = (lambda tpos: (d_band == t_band[tpos]) & (d_sex == t_sex[tpos]),
                         lambda tpos: d_band == t_band[tpos],
                         lambda tpos: np.ones(len(donor_members), dtype=bool))
        for tier in student_tiers:
            for tpos in np.flatnonzero(t_student):
                if int(tpos) in student_pairs:
                    continue
                cand = np.flatnonzero(~used & d_student & tier(tpos))
                if len(cand) > 0:
                    student_pairs[int(tpos)] = int(cand[0])
                    used[cand[0]] = True
    for tpos in range(len(target_members)):
        if tpos in student_pairs:
            pairs.append((tpos, student_pairs[tpos]))
            continue
        exact = np.flatnonzero(~used & (d_band == t_band[tpos]) & (d_sex == t_sex[tpos]))
        band_only = np.flatnonzero(~used & (d_band == t_band[tpos]))
        any_free = np.flatnonzero(~used)
        tiers = (exact, band_only, any_free)
        if passenger_key:
            same_class = d_never == t_never[tpos]
            tiers = (np.flatnonzero(~used & same_class & (d_band == t_band[tpos]) & (d_sex == t_sex[tpos])),
                     np.flatnonzero(~used & same_class & (d_band == t_band[tpos]))) + tiers
        if lift_free_never and t_never[tpos]:
            cell_sex = (d_band == t_band[tpos]) & (d_sex == t_sex[tpos])
            cell = d_band == t_band[tpos]
            tiers = (np.flatnonzero(~used & d_lift_free & d_never & cell_sex),
                     np.flatnonzero(~used & d_lift_free & d_never & cell),
                     np.flatnonzero(~used & d_lift_free & cell_sex),
                     np.flatnonzero(~used & d_lift_free & cell)) + tiers
        for cand in tiers:
            if len(cand) > 0:
                pairs.append((tpos, int(cand[0])))
                used[cand[0]] = True
                break
    return pairs


def count_pair_band_crossings(target_members: pd.DataFrame, donor_members: pd.DataFrame, pairs,
                              age_band_edges=AGE_BAND_EDGES) -> tuple:
    """``(n_pairs, n_crossed_coarse, n_in_split_child_band, n_crossed_fine_child_band, n_any_free)``.

    The fifth value, ``n_any_free``, is the number of pairs whose donor sits in a different band
    of the ACTIVE ``age_band_edges`` (pass the edges given to :func:`align_members`): the
    pairs that took the ``any_free`` tier and, with ``student_key``, the student-first pairs across
    age bands (the status outranks the band). Ages are read as floats (a missing age is NaN and
    counts as a crossing, as it matches no donor band in :func:`align_members`), so a nullable
    ``Int64`` age column with ``pd.NA`` does not raise.

    Observability for the third tier of :func:`align_members`: a member is paired with the
    first free donor of ANY age when no donor of the same age band is left, so the pair
    count alone hides how often a child inherits another age group's day. The tier is
    counted per pair AFTER the pairing, from the returned positions, so the pairing itself
    (and its rng-free determinism) is untouched. Every tier before ``any_free`` (the
    ``passenger_key`` and ``lift_free_never`` reorderings included) stays inside the target's
    band of the ACTIVE edge set, so without ``student_key`` a crossing of the active bands is exactly an
    ``any_free`` pair (the student tiers of ``student_key`` can cross bands too). A crossing of the inactive bands is not: with the coarse edges active, a fine
    crossing can also come from the in-band tiers (two children of the same coarse band).

    Both band systems are measured in BOTH arms of the ``fine_child_age_bands`` flag, as in
    ``diary_plan_match._count_fine_child_band_crossings``: the coarse crossings against
    :data:`AGE_BAND_EDGES` over all pairs, the fine crossings against
    :data:`FINE_CHILD_AGE_BAND_EDGES` over the pairs whose TARGET age lies in
    :data:`SPLIT_CHILD_AGE_RANGE` (outside it both edge sets agree, so adults
    would only dilute the rate).
    """
    if not pairs:
        return 0, 0, 0, 0, 0
    tpos = np.fromiter((t for t, _ in pairs), dtype=int, count=len(pairs))
    dpos = np.fromiter((d for _, d in pairs), dtype=int, count=len(pairs))
    t_ages = pd.Series(pd.to_numeric(target_members["HP_ALTER"].iloc[tpos], errors="coerce")
                       .to_numpy(dtype=float, na_value=np.nan))
    d_ages = pd.Series(pd.to_numeric(donor_members["HP_ALTER"].iloc[dpos], errors="coerce")
                       .to_numpy(dtype=float, na_value=np.nan))
    crossed_coarse = (age_band_index(t_ages, AGE_BAND_EDGES) != age_band_index(d_ages, AGE_BAND_EDGES))
    crossed_fine = (age_band_index(t_ages, FINE_CHILD_AGE_BAND_EDGES)
                    != age_band_index(d_ages, FINE_CHILD_AGE_BAND_EDGES))
    crossed_active = (age_band_index(t_ages, age_band_edges) != age_band_index(d_ages, age_band_edges))
    lower, upper = SPLIT_CHILD_AGE_RANGE
    t_float = t_ages.to_numpy(dtype=float)
    in_split = (t_float >= lower) & (t_float <= upper)  # NaN compares False: not in the split band
    return (len(pairs), int(crossed_coarse.sum()), int(in_split.sum()),
            int((crossed_fine & in_split).sum()), int(crossed_active.sum()))


PERSON_KEYS_BY_PRIORITY = ("has_license", "sex", "age_band", "employed", "has_pt")
#: Person key of the passenger access class (ADR-0162): True when the person's own MiD answer to
#: ``P_VAUTO`` (car available as driver OR passenger, ADR-0121) is 3 = "never".
PASSENGER_KEY = "passenger_never"
#: ``P_VAUTO`` code "never" (MiD 2023 B1 codebook, sheet Personen); 1/2 = anytime/occasionally.
P_VAUTO_NEVER = 3
#: :data:`PERSON_KEYS_BY_PRIORITY` with the passenger class right after the licence: both decide which
#: car modes the mode choice may offer, so they are the last keys the ladder gives up.
PERSON_KEYS_WITH_PASSENGER = ("has_license", PASSENGER_KEY, "sex", "age_band", "employed", "has_pt")
#: Donor column read by the lift-free preference for "never" passengers (ADR-0166): True when the diary the
#: donor row would hand over reports a non-rbW car-passenger trip (``passenger_availability.
#: car_passenger_diary_keys``). The plan matches set it on their own copies from ``car_passenger_diaries`` and
#: never return it.
DONOR_LIFT_COLUMN = "donor_diary_has_car_passenger_trip"
_PERSON_POOL_COLUMNS = (
    "H_ID", "P_ID", "HP_ALTER", "HP_SEX", "P_FSCHEIN", "P_TAET", "P_FKARTE", "P_GEW", "P_VAUTO",
    DONOR_LIFT_COLUMN,
)


def passenger_never_class(p_vauto: pd.Series) -> pd.Series:
    """True where ``P_VAUTO`` is 3 ("never"); False for 1/2 and for codes without an answer (9 item
    nonresponse, 206 proxy, 402 child not asked, missing), whose availability is imputed or derived
    later (ADR-0121): they are matched with the persons that do have access."""
    return pd.to_numeric(p_vauto, errors="coerce").eq(P_VAUTO_NEVER)


_P_VAUTO_MISSING = ("the passenger access key needs the MiD column P_VAUTO (loaded only with "
                    "mid_passenger_availability on)")


def _require_passenger_class(persons: pd.DataFrame, *, what: str) -> np.ndarray:
    if "P_VAUTO" not in persons.columns:
        raise KeyError(f"{what}: {_P_VAUTO_MISSING}")
    return passenger_never_class(persons["P_VAUTO"]).to_numpy()


def _require_donor_lift(persons: pd.DataFrame, *, what: str) -> np.ndarray:
    if DONOR_LIFT_COLUMN not in persons.columns:
        raise KeyError(f"{what}: the lift-free preference needs the donor column {DONOR_LIFT_COLUMN} (set by the "
                       "plan matches from car_passenger_diaries)")
    lift = persons[DONOR_LIFT_COLUMN]
    if lift.isna().any():
        raise ValueError(f"{what}: {int(lift.isna().sum())} donor(s) have no value in {DONOR_LIFT_COLUMN}")
    return lift.astype(bool).to_numpy()


def _require_lift_free_refines_class_key(passenger_key: bool, lift_free_never: bool, *, what: str) -> None:
    if lift_free_never and not passenger_key:
        raise ValueError(f"{what}: lift_free_never refines the passenger access key and needs passenger_key=True")


def _person_keys(persons: pd.DataFrame, *, age_band_edges=AGE_BAND_EDGES,
                 passenger_key: bool = False, lift_free_donors: bool = False,
                 student_key: bool = False) -> pd.DataFrame:
    """Match keys of ``persons``. With ``lift_free_donors`` (donor side of ADR-0166) a donor counts as "never"
    only when its handed-over diary is also lift-free, so a "never" target's exact cell holds only consistent
    donors; a "never" donor with a lift joins the other class. Targets are always keyed without it.
    With ``student_key`` (A1, ADR-0211) the column :data:`STUDENT_KEY` (``P_TAET == STUDENT_TAET``) is added."""
    keys = _base_person_keys(persons, age_band_edges=age_band_edges)
    if passenger_key:
        keys[PASSENGER_KEY] = _require_passenger_class(persons, what="match_person")
        if lift_free_donors:
            keys[PASSENGER_KEY] &= ~_require_donor_lift(persons, what="match_person")
    if student_key:
        keys[STUDENT_KEY] = persons["P_TAET"].eq(STUDENT_TAET).to_numpy()
    return keys


def _base_person_keys(persons: pd.DataFrame, *, age_band_edges) -> pd.DataFrame:
    return pd.DataFrame({
        "age_band": age_band_index(persons["HP_ALTER"], edges=age_band_edges),
        "sex": persons["HP_SEX"].to_numpy(),
        "has_license": persons["P_FSCHEIN"].eq(1).to_numpy(),
        # Canonical MiD employment (ILO-style `erwerb`), same single source of truth
        # as the Tier-3 employment control (attributes.EMPLOYED_TAET, control_spec.py):
        # P_TAET in {1, 2, 3, 4, 6, 8} = employed, incl. 8 = Azubi/Ausbildung.
        # 5 = Elternzeit and 7 = Wehr-/Bundesfreiwilligendienst/FSJ are NOT employed.
        "employed": persons["P_TAET"].isin(EMPLOYED_TAET).to_numpy(),
        "has_pt": persons["P_FKARTE"].isin(PT_SUBSCRIPTION_FKARTE).to_numpy(),
    }, index=persons.index)


def _scalar_age_band(age, edges):
    """Band index of ONE age, equal to ``age_band_index`` (``pd.cut``, right-closed bins).

    Band ``i`` holds ``edges[i] < age <= edges[i + 1]``; an age at or below the first edge,
    above the last one, or missing has no band (NaN), as in ``pd.cut``.
    """
    # pd.cut refuses a non-numeric age and the object column a None / pd.NA age yields in a
    # one-row frame; refuse them here too rather than coercing (a float NaN has no band).
    if age is None or age is pd.NA or not isinstance(age, (int, float, np.integer, np.floating, np.bool_)):
        raise TypeError(f"match_person: HP_ALTER must be numeric, got {age!r}")
    if np.isnan(float(age)):
        return np.nan
    position = int(np.searchsorted(np.asarray(edges, dtype=float), float(age), side="left"))
    if position == 0 or position == len(edges):
        return np.nan
    return position - 1


def _is_student_row(target_row: pd.Series) -> bool:
    """True when the row's ``P_TAET`` is :data:`STUDENT_TAET` (a missing code is not a student)."""
    code = target_row["P_TAET"]
    return False if pd.isna(code) else bool(code == STUDENT_TAET)


def _target_person_keys(target_row: pd.Series, *, age_band_edges, passenger_key: bool,
                        student_key: bool = False) -> dict:
    """Match keys of ONE target row, value-equal to ``_person_keys(pd.DataFrame([target_row])).iloc[0]``.

    The prepared path of :func:`match_person` reads the keys only for the candidate-cell
    lookup, which compares by value (``1 == 1.0 == np.int64(1)``) and treats a missing value
    as "matches no donor". This scalar form gives the same values and the same missing
    values without building a one-row DataFrame per call; the equivalence is pinned by
    tests/test_performance_donor_matching.py.
    """
    def _code_in(value, codes) -> bool:
        # Series.isin semantics for one value: a missing value is never in the code set.
        return False if pd.isna(value) else value in codes

    p_fschein = target_row["P_FSCHEIN"]
    keys = {
        "age_band": _scalar_age_band(target_row["HP_ALTER"], age_band_edges),
        "sex": target_row["HP_SEX"],
        "has_license": False if pd.isna(p_fschein) else bool(p_fschein == 1),
        "employed": _code_in(target_row["P_TAET"], EMPLOYED_TAET),
        "has_pt": _code_in(target_row["P_FKARTE"], PT_SUBSCRIPTION_FKARTE),
    }
    if passenger_key:
        if "P_VAUTO" not in target_row.index:
            raise KeyError(f"match_person: {_P_VAUTO_MISSING}")
        p_vauto = pd.to_numeric(target_row["P_VAUTO"], errors="coerce")
        keys[PASSENGER_KEY] = False if pd.isna(p_vauto) else bool(p_vauto == P_VAUTO_NEVER)
    if student_key:
        keys[STUDENT_KEY] = _is_student_row(target_row)
    return keys


@dataclass
class PreparedPersonPool:
    """Invariant donor features and bounded candidate indexes for one exact frame.

    The source frame is bound by identity and by exact snapshots of every column
    that can affect matching. Candidate indexes are created lazily for the finite
    subsets of :data:`PERSON_KEYS_BY_PRIORITY` requested by relaxation ladders. Each
    candidate cell that a target reaches caches its prepared weighted draw
    (:meth:`cell_choice`), keyed by the match keys and the target's key values.
    """
    _source: pd.DataFrame = field(repr=False)
    age_band_edges: tuple
    _keys: pd.DataFrame = field(repr=False)
    _items: tuple = field(repr=False)
    _weights: np.ndarray = field(repr=False)
    _snapshot_index: pd.Index = field(repr=False)
    _snapshot_columns: dict = field(repr=False)
    passenger_key: bool = False
    lift_free_never: bool = False
    student_key: bool = False
    #: ``(H_ID, P_ID) -> donor has P_TAET == STUDENT_TAET``; filled only with ``student_key``.
    _student_by_item: dict = field(default_factory=dict, repr=False)
    _candidate_indexes: dict = field(default_factory=dict, repr=False)
    #: ``(match_keys, target_values) -> PreparedWeightedChoice | None`` per candidate key cell.
    _cell_choices: dict = field(default_factory=dict, repr=False)

    def validate(self, weekday_persons: pd.DataFrame, age_band_edges, passenger_key: bool = False,
                 lift_free_never: bool = False, student_key: bool = False) -> None:
        """Reject a prepared pool whose source, content, age bands or passenger key setting changed.

        The content check compares every snapshot column and is O(pool size), so
        :func:`match_person` does NOT run it per call (it runs only the O(1)
        :meth:`check_binding`). A caller that loops over ``match_person`` with a prepared
        pool runs this full check before and after its loop (the rule and its reason:
        ``docs/codebase/notes/performance-equivalence.md``).
        """
        self.check_binding(weekday_persons, age_band_edges, passenger_key, lift_free_never, student_key)
        current_columns = tuple(c for c in _PERSON_POOL_COLUMNS if c in weekday_persons.columns)
        if current_columns != tuple(self._snapshot_columns):
            raise ValueError(
                "match_person: weekday person pool changed since preparation")
        if not weekday_persons.index.equals(self._snapshot_index):
            raise ValueError(
                "match_person: weekday person pool changed since preparation")
        if any(not weekday_persons[column].equals(snapshot)
               for column, snapshot in self._snapshot_columns.items()):
            raise ValueError(
                "match_person: weekday person pool changed since preparation")

    def check_binding(self, weekday_persons: pd.DataFrame, age_band_edges, passenger_key: bool = False,
                      lift_free_never: bool = False, student_key: bool = False) -> None:
        """O(1) per-call check: same source object, age bands and passenger key settings."""
        if weekday_persons is not self._source:
            raise ValueError(
                "match_person: prepared_pool belongs to a different person pool")
        if tuple(age_band_edges) != self.age_band_edges:
            raise ValueError(
                "match_person: prepared_pool age_band_edges do not match the requested "
                "age_band_edges")
        if bool(passenger_key) != self.passenger_key:
            raise ValueError(
                f"match_person: prepared_pool was prepared with passenger_key={self.passenger_key}, "
                f"the call requests passenger_key={bool(passenger_key)}")
        if bool(lift_free_never) != self.lift_free_never:
            raise ValueError(
                f"match_person: prepared_pool was prepared with lift_free_never={self.lift_free_never}, "
                f"the call requests lift_free_never={bool(lift_free_never)}")
        if bool(student_key) != self.student_key:
            raise ValueError(
                f"match_person: prepared_pool was prepared with student_key={self.student_key}, "
                f"the call requests student_key={bool(student_key)}")

    def candidate_positions(self, target_keys: pd.Series, match_keys: tuple) -> tuple:
        """Return original row positions matching one relaxation-level key set."""
        if not match_keys:
            return tuple(range(len(self._keys)))
        index = self._candidate_indexes.get(match_keys)
        if index is None:
            index = {}
            columns = [self._keys[key].to_numpy() for key in match_keys]
            for position, values in enumerate(zip(*columns)):
                if any(pd.isna(value) for value in values):
                    continue
                index.setdefault(tuple(values), []).append(position)
            index = {key: tuple(positions) for key, positions in index.items()}
            self._candidate_indexes[match_keys] = index
        target_values = tuple(target_keys[key] for key in match_keys)
        if any(pd.isna(value) for value in target_values):
            return ()
        return index.get(target_values, ())

    def weighted_candidates(self, positions: tuple):
        """Return raw item/weight pairs in the source frame's original order."""
        return ([self._items[position] for position in positions],
                self._weights[list(positions)])

    def cell_choice(self, target_keys, match_keys: tuple):
        """Prepared weighted draw over the candidate cell of ``target_keys`` at ``match_keys``.

        Returns None for an empty cell. The canonical sort and the cumulative weights of
        :func:`~braunschweig.popsim.sampling.prepare_weighted_choice` are computed once per
        cell and cached; the cell is identified by the target's key VALUES, the same
        equality the candidate index lookup uses, so two targets sharing a cell share
        exactly the same candidate positions. ``match_keys=()`` is the whole pool.
        """
        target_values = tuple(target_keys[key] for key in match_keys)
        if any(pd.isna(value) for value in target_values):
            return None  # same as candidate_positions: a missing target key matches no donor
        cache_key = (match_keys, target_values)
        if cache_key not in self._cell_choices:
            positions = self.candidate_positions(target_keys, match_keys)
            self._cell_choices[cache_key] = (
                prepare_weighted_choice(*self.weighted_candidates(positions)) if positions else None)
        return self._cell_choices[cache_key]


def prepare_person_pool(weekday_persons, *, age_band_edges=AGE_BAND_EDGES, passenger_key: bool = False,
                        lift_free_never: bool = False, student_key: bool = False):
    """Prepare invariant donor features for repeated :func:`match_person` calls."""
    _require_lift_free_refines_class_key(passenger_key, lift_free_never, what="prepare_person_pool")
    edges = tuple(_validate_age_band_edges(
        age_band_edges, what="prepare_person_pool"))
    keys = _person_keys(weekday_persons, age_band_edges=edges, passenger_key=passenger_key,
                        lift_free_donors=lift_free_never, student_key=student_key)
    if len(weekday_persons):
        items = tuple(zip(weekday_persons["H_ID"], weekday_persons["P_ID"]))
        weights = weekday_persons["P_GEW"].to_numpy(copy=True)
    else:
        # match_person retains ownership of the established empty-pool error, so
        # preparation of an empty correctly-shaped frame must itself be harmless.
        items = ()
        weights = np.empty(0, dtype=float)
    snapshot_columns = {
        column: weekday_persons[column].copy(deep=True)
        for column in _PERSON_POOL_COLUMNS if column in weekday_persons.columns
    }
    return PreparedPersonPool(
        _source=weekday_persons,
        age_band_edges=edges,
        _keys=keys,
        _items=items,
        _weights=weights,
        _snapshot_index=weekday_persons.index.copy(deep=True),
        _snapshot_columns=snapshot_columns,
        passenger_key=bool(passenger_key),
        lift_free_never=bool(lift_free_never),
        student_key=bool(student_key),
        _student_by_item=(dict(zip(items, keys[STUDENT_KEY].tolist())) if student_key else {}),
    )


def _with_student_flag(h, p, level, student_key: bool, student_target: bool, student_by_item: dict):
    """The return value of :func:`match_person`: three values with the student key off (today's), four
    with it on (``donor_is_student`` is None unless the target is a student)."""
    if not student_key:
        return h, p, level
    return h, p, level, (bool(student_by_item[(h, p)]) if student_target else None)


def match_person(target_row, weekday_persons, *, rng, hard_keys=frozenset(),
                 age_band_edges=AGE_BAND_EDGES, prepared_pool=None, passenger_key: bool = False,
                 lift_free_never: bool = False, student_key: bool = False):
    """Draw ONE weekday donor person for ``target_row``, P_GEW-weighted.

    Matches on as many of ``PERSON_KEYS_BY_PRIORITY`` as possible, dropping the
    lowest-priority remaining SOFT key when no donor qualifies. Returns
    ``(H_ID, P_ID, relaxation_level)`` -- with ``student_key`` a fourth value, see below.

    ``hard_keys`` names keys that are NEVER relaxed (default: none). They are
    required on every candidate pool, and the ladder pops only the soft keys, in
    the same order as without them. When the soft keys are exhausted the draw comes
    from the hard-key-only pool; only when even THAT pool is empty does the
    whole-pool fallback of the unconditional ladder apply -- it still returns a
    donor rather than raising, and the CALLER is responsible for counting how often
    the boundary was crossed (see ``diary_plan_match.reassign_diaryless_plan_sources``,
    ``DiaryMatchReport.n_crossed_employment_boundary``).

    ``age_band_edges`` are the ``pd.cut`` bin edges behind the ``age_band`` key
    (default :data:`AGE_BAND_EDGES`, today's coarse 0-5 / 6-13 / 14-17 / 18+ bands).
    :data:`FINE_CHILD_AGE_BAND_EDGES` additionally separates 6-9 from 10-13 and is
    passed by all donor matchers by default (issue #386); the default coarse edges are
    the flag-OFF path, whose draw sequence is a byte-identity contract. Like ``hard_keys``, the parameter
    changes WHICH donor is drawn, never HOW MANY rng values are consumed.

    ``level`` counts SOFT-key relaxations, so its maximum is ``len(soft keys)``:
    with ``hard_keys`` empty that is ``len(PERSON_KEYS_BY_PRIORITY)`` (unchanged),
    with one hard key it is one less. Callers that log level histograms must
    therefore read them against the hard-key setting of the run.

    ``prepared_pool`` may hold features and candidate positions prepared explicitly
    by :func:`prepare_person_pool`. It is accepted only for the identical
    ``weekday_persons`` object, identical age bands and passenger key settings (checked on
    every call). That the pool CONTENT is unchanged is checked by
    :meth:`PreparedPersonPool.validate`, which a caller runs once before and once after its
    loop of calls, so a changed pool fails the pass rather than silently drawing from stale
    candidates. Each candidate cell's sorted items and cumulative weights are cached on
    the prepared pool, so a call draws with one ``rng.uniform`` and a binary search.

    ``passenger_key`` (ADR-0162): when True the ladder is :data:`PERSON_KEYS_WITH_PASSENGER`, which
    adds the passenger access class (:func:`passenger_never_class`, needs ``P_VAUTO``) as a soft key
    right after the licence. Like the other parameters it changes WHICH donor is drawn, never HOW
    MANY rng values are consumed; ``level`` then counts up to one more relaxation.

    ``lift_free_never`` (ADR-0166, needs ``passenger_key`` and the pool column
    :data:`DONOR_LIFT_COLUMN`): on the DONOR side the passenger key becomes "never AND a lift-free
    diary", so a "never" target's cell holds only donors whose day the mode choice can reproduce
    without a car-passenger option; a "never" donor with a lift moves to the other class. Same key
    position and the same one draw per call.

    ``student_key`` (A1, ADR-0211): for a STUDENT target (``P_TAET == STUDENT_TAET``, no age bound) the ladder
    gets the key :data:`STUDENT_KEY` (``P_TAET == STUDENT_TAET`` on the donor) IN FRONT, so a student donor is
    given up last; its ``level`` then counts up to one more relaxation. A target that is not a student keeps
    today's ladder, and exactly one draw is made per call for every target, so the shared rng stream does not
    move and the key only changes WHICH donor a student target gets. The hard employment key is untouched
    (a student is never employed, so the two never conflict). With the key on the return value is
    ``(H_ID, P_ID, level, donor_is_student)``: ``donor_is_student`` is True/False for a student target
    (primary path = a student donor, fallback = a non-student donor, counted by the callers) and ``None`` for
    any other target. With the key off the return value is the three-value tuple of today, so every existing
    caller and test is unchanged.

    BYTE-IDENTITY (mandatory): with the defaults ``hard_keys=frozenset()``,
    ``passenger_key=False``, ``student_key=False`` and
    ``age_band_edges=AGE_BAND_EDGES`` this function takes the same branches, builds
    the same pools in the same order and
    makes the same number of ``weighted_choice`` calls (exactly one, whichever
    branch returns) as the pre-``hard_keys`` implementation. Both callers --
    ``reassign_weekend_plan_sources`` and ``diary_plan_match.
    reassign_diaryless_plan_sources`` -- draw from ONE shared seeded RandomState
    whose draw sequence is a documented byte-identity contract (see the
    ``braunschweig.popsim.completed_donor`` module docstring); the frozen baseline in
    tests/test_weekend_plan_match.py::
    test_match_person_with_empty_hard_keys_reproduces_todays_draw_sequence pins it.
    """
    if len(weekday_persons) == 0:
        raise ValueError("empty weekday person pool; cannot match weekend person")
    _require_lift_free_refines_class_key(passenger_key, lift_free_never, what="match_person")
    keys_by_priority = PERSON_KEYS_WITH_PASSENGER if passenger_key else PERSON_KEYS_BY_PRIORITY
    student_target = bool(student_key) and _is_student_row(target_row)
    if student_target:
        keys_by_priority = (STUDENT_KEY,) + keys_by_priority
    if hard_keys:
        # A misspelled key would otherwise be silently dropped by the comprehensions
        # below, leaving the caller believing a boundary is guarded when it is not.
        unknown_keys = sorted(set(hard_keys) - set(keys_by_priority))
        if unknown_keys:
            raise ValueError(
                f"match_person: unknown hard match key(s) {unknown_keys}; valid keys are "
                f"{list(keys_by_priority)}")
    edges = _validate_age_band_edges(age_band_edges, what="match_person")
    hard = [key for key in keys_by_priority if key in hard_keys]
    soft = [key for key in keys_by_priority if key not in hard_keys]
    if prepared_pool is not None:
        if not isinstance(prepared_pool, PreparedPersonPool):
            raise TypeError("match_person: prepared_pool must be a PreparedPersonPool")
        # O(1) binding check only; the O(pool) content check is the caller's, once before and
        # once after its loop (PreparedPersonPool.validate).
        prepared_pool.check_binding(weekday_persons, edges, passenger_key, lift_free_never, student_key)
        tkeys = _target_person_keys(target_row, age_band_edges=edges, passenger_key=passenger_key,
                                    student_key=student_key)
        active = list(soft)
        while True:
            match_keys = tuple(
                key for key in keys_by_priority if key in hard or key in active)
            choice = prepared_pool.cell_choice(tkeys, match_keys)
            if choice is not None:
                h, p = draw_prepared_choice(choice, rng=rng)
                return _with_student_flag(h, p, len(soft) - len(active), student_key, student_target,
                                          prepared_pool._student_by_item)
            if not active:
                h, p = draw_prepared_choice(prepared_pool.cell_choice(tkeys, ()), rng=rng)
                hard_note = f" and no donor shares the hard key(s) {hard}" if hard else ""
                logger.debug(
                    "[weekend_plan_match] match_person hit the whole-pool size-only "
                    "fallback (all soft person keys dropped%s); drew weekday (%s, %s).",
                    hard_note, h, p)
                return _with_student_flag(h, p, len(soft), student_key, student_target,
                                          prepared_pool._student_by_item)
            active.pop()

    keys = _person_keys(weekday_persons, age_band_edges=edges, passenger_key=passenger_key,
                        lift_free_donors=lift_free_never, student_key=student_key)
    tkeys = _person_keys(pd.DataFrame([target_row]), age_band_edges=edges,
                         passenger_key=passenger_key, student_key=student_key).iloc[0]
    student_by_item = (dict(zip(zip(weekday_persons["H_ID"], weekday_persons["P_ID"]),
                                keys[STUDENT_KEY].tolist())) if student_target else {})
    hard_mask = pd.Series(True, index=weekday_persons.index)
    for key in hard:
        hard_mask &= keys[key] == tkeys[key]
    active = list(soft)
    while True:
        mask = hard_mask.copy()
        for key in active:
            mask &= keys[key] == tkeys[key]
        pool = weekday_persons[mask]
        if len(pool) > 0:
            level = len(soft) - len(active)
            h, p = weighted_choice(list(zip(pool["H_ID"], pool["P_ID"])),
                                   pool["P_GEW"].to_numpy(), rng=rng)
            return _with_student_flag(h, p, level, student_key, student_target, student_by_item)
        if not active:
            # Reached only when hard_mask excludes EVERY donor: with no hard keys an empty
            # `active` leaves the mask unrestricted, so the branch above returns first.
            # This line is therefore a reliable per-crossing record of a hard-key boundary
            # being given up (tests/test_weekend_plan_match.py pins both halves). The
            # hard_note conditional is kept as defence for a future caller that could make
            # the branch reachable without hard keys.
            h, p = weighted_choice(list(zip(weekday_persons["H_ID"], weekday_persons["P_ID"])),
                                   weekday_persons["P_GEW"].to_numpy(), rng=rng)
            hard_note = f" and no donor shares the hard key(s) {hard}" if hard else ""
            logger.debug(
                "[weekend_plan_match] match_person hit the whole-pool size-only "
                "fallback (all soft person keys dropped%s); drew weekday (%s, %s).",
                hard_note, h, p)
            return _with_student_flag(h, p, len(soft), student_key, student_target, student_by_item)
        active.pop()


@dataclass(frozen=True)
class StudentMatchCounts:
    """Primary-versus-fallback counts of one student match path (A1, ADR-0211).

    Primary path = the student target got a STUDENT donor; fallback = it was relaxed to a non-student donor
    (the student key is the last key the ladder gives up, so a fallback means the pool or the donor household
    offered no student at all). ``n_student_targets`` counts every student target re-drawn on the path
    (``P_TAET == STUDENT_TAET``, no age bound)."""

    n_student_targets: int = 0
    n_student_donor: int = 0
    n_non_student_donor: int = 0

    def __post_init__(self):
        if self.n_student_donor + self.n_non_student_donor != self.n_student_targets:
            raise ValueError(f"StudentMatchCounts: {self.n_student_donor} + {self.n_non_student_donor} "
                             f"does not add up to {self.n_student_targets} student targets")

    @property
    def student_donor_share(self):
        """Share of student targets with a student donor; ``None`` when the path had no student target."""
        return self.n_student_donor / self.n_student_targets if self.n_student_targets else None

    @property
    def fallback_share(self):
        """Share relaxed to a non-student donor; ``None`` when the path had no student target."""
        return self.n_non_student_donor / self.n_student_targets if self.n_student_targets else None


def log_student_match_counts(logger_, path: str, counts: StudentMatchCounts, *, warn_share=None) -> None:
    """Log the primary-versus-fallback rate of one student match path as ``[<path>] primary P/N, fallback F``.

    ``warn_share`` is the share of non-student donors above which the line is a WARNING. ``None`` (the
    default until the one-batch smoke has measured a defensible value) means no bound is set, and the line
    says so; the bound is never invented here. Whatever the bound, a path on which students were re-drawn
    and NONE got a student donor is always a WARNING: a 100 % fallback means the primary method is broken
    (an empty student pool, a wrong key), not that the ladder had to relax (CLAUDE.md "Fallback
    transparency", item 2)."""
    if counts.n_student_targets > 0 and counts.n_student_donor == 0:
        bound = "not set" if warn_share is None else f"{float(warn_share):.3f}"
        logger_.warning(
            "[%s] primary 0/%d (0.0%%), fallback %d (100.0%%): no student target got a student donor, so "
            "the primary method is not working on this path (empty student donor pool?); always a warning, "
            "whatever the bound (warn bound %s)", path, counts.n_student_targets, counts.n_student_targets, bound)
    elif warn_share is None:
        log_fallback_rate(logger_, path, counts.n_non_student_donor, counts.n_student_targets,
                          threshold=1.0,
                          what="student targets relaxed to a non-student donor; warn bound not set "
                               "(donor_match_student_fallback_warn_share is None): report only")
    else:
        log_fallback_rate(logger_, path, counts.n_non_student_donor, counts.n_student_targets,
                          threshold=float(warn_share),
                          what="student targets relaxed to a non-student donor")


@dataclass(frozen=True)
class WeekendMatchReport:
    """Result counts of :func:`reassign_weekend_plan_sources`.

    The ``n_paired_*`` / ``n_crossed_*`` / ``n_any_free_pairs`` counts cover household-aligned
    pairs only (:func:`align_members`); persons remapped through :func:`match_person` (surplus
    members, unmatched households, the safety-net sweep) are not in them.
    """

    n_weekend_households: int
    n_hh_matched: int
    n_person_fallback_households: int
    n_persons_remapped: int
    hh_match_level_counts: dict
    n_swept: int = 0
    #: Household-aligned member pairs (:func:`align_members`); denominator of the coarse crossing rate.
    n_paired_members: int = 0
    #: Pairs whose donor sits in a different COARSE age band (:data:`AGE_BAND_EDGES`), i.e. the pairs
    #: that took the any-age third tier under the coarse bands. Counted in both flag arms.
    n_crossed_coarse_age_band: int = 0
    #: Pairs whose TARGET age lies in :data:`SPLIT_CHILD_AGE_RANGE`: denominator of the
    #: fine crossing rate (same meaning as ``DiaryMatchReport.n_remapped_in_split_child_band``).
    n_paired_in_split_child_band: int = 0
    #: Of those, the pairs whose donor sits in a different FINE child age band, measured against the
    #: FINE edges in BOTH arms (same meaning as ``DiaryMatchReport.n_crossed_fine_child_age_band``).
    #: Run evidence for the size of the effect: ``docs/runs/fine-child-band-fallback-smoke-2026-11-11.yml``.
    n_crossed_fine_child_age_band: int = 0
    #: Pairs whose donor sits in a different band of the ACTIVE ``age_band_edges``: the pairs that took the
    #: ``any_free`` tier of :func:`align_members`, plus, with ``student_key``, the student-first pairs of an
    #: adult student with a student donor of another band (the student status outranks the age band there).
    #: The name is kept for the stable log key.
    n_any_free_pairs: int = 0
    #: A1 (ADR-0211), only with ``student_key``: :class:`StudentMatchCounts` per match path -- the keys are
    #: ``household_pairs`` (student members of a household-aligned pair), ``person_fallback`` (surplus members
    #: and unmatched households) and ``mixed_person_sweep``. ``None`` with the key off.
    student_counts: "dict | None" = None
    #: A1 (ADR-0211), only with ``student_key``: the relaxation levels of the households that matched on the
    #: STUDENT ladder, i.e. a household with a student aged 18 or older (``(has_student, *SOFT_KEYS_BY_PRIORITY)``,
    #: so the level runs up to ``len(SOFT_KEYS_BY_PRIORITY) + 1``). :attr:`hh_match_level_counts` then holds only the
    #: other households, whose ladder and level meaning are those of the key-off build, so the two never mix. ``None``
    #: with the key off (every household is in ``hh_match_level_counts``).
    student_hh_match_level_counts: "dict | None" = None


#: The match paths of :attr:`WeekendMatchReport.student_counts`.
STUDENT_PATHS_WEEKEND = ("household_pairs", "person_fallback", "mixed_person_sweep")


DIARY_CLASS_COLUMNS = ("education_role", "education_age_band", "employed")
# Treat regional centres in urban and rural regions as comparable settlement ranks.
_SETTLEMENT_RANK = {71: 0, 72: 1, 75: 1, 73: 2, 76: 2, 74: 3, 77: 3}


def _weekend_geographic_tiers(region):
    category = cell_urban_class_from_rs7(region)
    rank = _SETTLEMENT_RANK[int(region)]
    by_distance = {}
    for code, code_rank in _SETTLEMENT_RANK.items():
        distance = (cell_urban_class_from_rs7(code) != category, abs(code_rank - rank))
        by_distance.setdefault(distance, []).append(code)
    return tuple(by_distance[key] for key in sorted(by_distance))


@dataclass(frozen=True)
class IndividualDiaryDrawCounts:
    attempted: int
    matched: int
    exhausted: int


@dataclass(frozen=True, kw_only=True)
class CompatibleWeekendMatchReport(WeekendMatchReport):
    compatibility_draw_counts: dict[str, IndividualDiaryDrawCounts]


class CompatiblePersonPools:
    """Keep ordered eligibility subsets bound to their optional prepared matcher pools."""

    def __init__(self, persons, sources, *, prepare_kwargs, regions=None):
        self.persons = persons
        self.driver_free = ~sources["drives_private_car"].to_numpy(dtype=bool)
        self.by_class = sources.groupby(list(DIARY_CLASS_COLUMNS), sort=False).indices
        self.regions = regions
        self.prepare_kwargs = prepare_kwargs
        self.subsets = {}

    def select(self, profile, restricted, *, path, reason, matched, origin=None, tiers=None):
        key = (profile, restricted, origin)
        if key in self.subsets:
            return self.subsets[key]
        positions = self.by_class.get(profile, np.empty(0, dtype=int))
        n_class = len(positions)
        if restricted:
            positions = positions[self.driver_free[positions]]
        tier = None
        if tiers is not None and len(positions):
            regions = self.regions[positions]
            for tier, codes in enumerate(tiers):
                in_tier = np.isin(regions, codes)
                if in_tier.any():
                    positions = positions[in_tier]
                    break
            else:
                positions = positions[:0]
        if not len(positions):
            counts = IndividualDiaryDrawCounts(matched + 1, matched, 1)
            raise ValueError(
                f"{path}: exhausted compatible real weekday diaries; reason={reason}, class={profile}, "
                f"driver_free_required={restricted}, target_regiostar7={origin}, "
                f"base={len(self.persons)}, same_class={n_class}, eligible=0; "
                f"attempted={counts.attempted}, matched={counts.matched}, exhausted={counts.exhausted}"
            )
        subset = self.persons.iloc[positions]
        prepared = prepare_person_pool(subset, **self.prepare_kwargs) if self.prepare_kwargs is not None else None
        self.subsets[key] = (subset, prepared, tier)
        return self.subsets[key]

    def validate(self):
        for subset, prepared, _ in self.subsets.values():
            if prepared is not None:
                prepared.validate(subset, **self.prepare_kwargs)


def real_diary_sources(lookup, keys, *, error):
    """Align the immutable source facts to caller order, requiring real keys."""
    positions = lookup.index.get_indexer(keys)
    missing = int((positions < 0).sum())
    if missing:
        raise ValueError(error.format(missing))
    return lookup.iloc[positions]


def _weekday_households_by_profile(weekday_feats, member_positions, source_classes,
                                   source_regions, eligible, driver_free):
    """Index feasible source compositions and count driver-free slots per class."""
    by_profile = defaultdict(list)
    for hid, size, region in weekday_feats[["size", "regiostar7"]].itertuples():
        positions = member_positions[hid]
        if len(positions) != size or not eligible[positions].all():
            continue
        if not (source_regions[positions] == region).all():
            continue
        classes = Counter(source_classes[pos] for pos in positions)
        free = Counter(source_classes[pos] for pos in positions if driver_free[pos])
        by_profile[size, region, frozenset(classes.items())].append((hid, free))
    return by_profile


def _align_compatible_members(target_members, donor_members, target_classes, restricted,
                              source_classes, driver_free, **align_kwargs):
    """Spend driver-free slots on restricted members before offering unused slots."""
    target_by_class = defaultdict(list)
    donor_by_class = defaultdict(list)
    for pos, diary_class in enumerate(target_classes):
        target_by_class[diary_class].append(pos)
    for pos, diary_class in enumerate(source_classes):
        donor_by_class[diary_class].append(pos)

    if len(target_by_class) == 1 and not restricted.any():
        return align_members(target_members, donor_members, **align_kwargs)

    pairs = []
    for diary_class, targets in target_by_class.items():
        donors = donor_by_class[diary_class]
        restricted_targets = [pos for pos in targets if restricted[pos]]
        restricted_donors = [pos for pos in donors if driver_free[pos]]
        remaining_targets = [pos for pos in targets if not restricted[pos]]
        used = set()
        for subset, available in ((restricted_targets, restricted_donors), (remaining_targets, donors)):
            if not subset:
                continue
            unused = [pos for pos in available if pos not in used]
            for tpos, dpos in align_members(
                target_members.iloc[subset], donor_members.iloc[unused], **align_kwargs,
            ):
                pairs.append((subset[tpos], unused[dpos]))
                used.add(unused[dpos])
    return sorted(pairs)


def reassign_weekend_plan_sources(households, persons, *, rng, household_id="H_ID",
                                  fine_child_age_bands=True, precompute_matching=True,
                                  passenger_key=False, car_passenger_diaries=None,
                                  student_key=False, student_fallback_warn_share=None,
                                  diary_compatibility=None):
    """Give every weekend-reporting donor a matched WEEKDAY plan source.

    ``fine_child_age_bands`` (default True, issue #386): band 6-13-year-olds finely
    (6-9 / 10-13) wherever this pass matches on age -- the household-level member
    alignment (:func:`align_members`), the person-level fallback and the mixed-household
    sweep -- so a primary-school child cannot inherit a 13-year-old's school day. All
    three consume the same number of rng values under either edge set (``align_members``
    draws none and returns the same number of pairs; ``match_person`` draws exactly one
    per call), so the flag changes the ASSIGNMENT, never the draw sequence of the
    completion stream this pass shares with member completion and the diary match.

    ``precompute_matching`` prepares the invariant weekday person pool once on
    first use. ``False`` retains the repeated-filter baseline for exact A/B checks.

    ``passenger_key`` (default False, ADR-0162): keep the passenger access class
    (``P_VAUTO`` "never" or not) in the household member alignment and in every
    person-level match of this pass. Like the fine bands it changes the assignment, never
    the draw sequence.

    ``car_passenger_diaries`` (default None = off, ADR-0166): the (H_ID, P_ID) keys of the MiD
    diaries with a non-rbW car-passenger trip (``passenger_availability.car_passenger_diary_keys``).
    When given (only together with ``passenger_key``), a "never" passenger prefers a donor whose
    handed-over diary -- the donor row's CURRENT plan source, which for a member-completion filler
    is its mirror -- is lift-free, in the member alignment and in every person-level match. The
    lift flag lives on an internal column that the returned frame does not carry.

    ``student_key`` (default False, A1 of the student design, ADR-0211): a household with a student aged 18
    or older prefers a donor household with one (:func:`match_household`), student members are paired with
    student donor members first (:func:`align_members`) and every person-level match of a student target
    prefers a student donor (:func:`match_person`). Every call still draws exactly once, so the key changes
    WHICH donor is drawn for the student targets, never the draw sequence; with it off the function is
    byte-identical to the one before A1 (frames, trace columns and report). With it on the trace gains
    ``target_is_student`` and ``donor_is_student`` (the latter only for a student re-drawn in this pass),
    the report gains :attr:`WeekendMatchReport.student_counts`, and each path logs its primary (student
    donor) versus fallback (non-student donor) rate, a WARNING above ``student_fallback_warn_share``
    (``None`` = report only).

    diary_compatibility is an optional real-respondent lookup indexed by (H_ID, P_ID).
    Whole-household draws require a usable weekday diary of the target spatial type
    for each slot, equality of diary classes and enough driver-free days in each class.
    Individual draws use the first spatial tier with an eligible real respondent.
    """
    from braunschweig.popsim import day_type as _dt
    from braunschweig.popsim import seed as _seed
    from braunschweig.popsim.day_type import WEEKEND_KERNWO
    from braunschweig.popsim.seed import WEEKDAY_KERNWO

    age_band_edges = FINE_CHILD_AGE_BAND_EDGES if fine_child_age_bands else AGE_BAND_EDGES
    lift_free_never = car_passenger_diaries is not None
    _require_lift_free_refines_class_key(passenger_key, lift_free_never, what="reassign_weekend_plan_sources")
    output_columns = list(persons.columns)
    persons = persons.copy()
    if lift_free_never:
        # Before any remap the plan source of a weekday donor is the diary it would hand over.
        persons[DONOR_LIFT_COLUMN] = pd.MultiIndex.from_arrays(
            [persons["source_H_ID"], persons["source_P_ID"]]).isin(car_passenger_diaries)
    hh_dt = _dt.household_day_type(persons, household_id=household_id)
    # completed_donor_households (load_completed_donor) do NOT carry hh_type5 --
    # it is derived later in mid.project_completed_seed, which runs AFTER this
    # remap. Derive it here on a LOCAL copy using the same helper, so build_hh_features
    # never hits a KeyError. Behaviour is identical when hh_type5 is already present.
    if "hh_type5" not in households.columns:
        hh_type5 = _seed.derive_hh_type5(
            persons, household_id_col=household_id, age_col="HP_ALTER")
        households = households.join(
            hh_type5.rename("hh_type5"), on=household_id)
    feats = build_hh_features(households, persons, student_key=student_key)

    weekday_ids = hh_dt.index[hh_dt == "weekday"]
    weekend_ids = hh_dt.index[hh_dt == "weekend"]
    weekday_feats = feats.loc[feats.index.isin(weekday_ids)]

    # A1: Build the person-fallback pool from REAL (non-imputed) weekday-REPORTING
    # persons, not from all persons belonging to weekday households. This ensures
    # that weekend-reporting members of genuinely-mixed households (resolved to
    # "weekday" by majority vote) are never offered as weekday-plan donors.
    weekday_pool = persons[
        (~persons["member_imputed"].astype(bool))
        & persons["kernwo"].isin(WEEKDAY_KERNWO)
    ]

    prepared_pools = {}

    def prepared_for(edges):
        if not precompute_matching:
            return None
        key = tuple(edges)
        if key not in prepared_pools:
            prepared_pools[key] = prepare_person_pool(
                weekday_pool, age_band_edges=edges, passenger_key=passenger_key,
                lift_free_never=lift_free_never, student_key=student_key)
        return prepared_pools[key]

    def match_weekday_person(target_row, ridx, path):
        if diary_compatibility is None:
            pool, prepared = weekday_pool, prepared_for(age_band_edges)
        else:
            pos = target_positions.at[ridx]
            origin = target_regions[pos]
            pool, prepared, tier = compatible_pools.select(
                target_classes[pos], restricted[pos], path=f"weekend_plan_match.{path}",
                reason=path, matched=individual_matches[path], origin=origin, tiers=geographic_tiers[origin],
            )
        result = match_person(
            target_row, pool, rng=rng, age_band_edges=age_band_edges,
            prepared_pool=prepared, passenger_key=passenger_key, lift_free_never=lift_free_never,
            student_key=student_key,
        )
        if diary_compatibility is not None:
            individual_matches[path] += 1
            geography.at[ridx, "target_regiostar7"] = origin
            geography.at[ridx, "source_regiostar7"] = diary_compatibility.at[result[:2], "RegioStaR7"]
            geography.at[ridx, "geography_tier"] = tier
        return result

    grouped_persons = persons.groupby(household_id, sort=False)
    persons_by_hh = dict(tuple(grouped_persons))
    if diary_compatibility is not None:
        source_keys = pd.MultiIndex.from_frame(persons[["source_H_ID", "source_P_ID"]])
        if not diary_compatibility.index.is_unique:
            raise ValueError("weekend_plan_match: diary compatibility requires unique real respondent keys")
        sources = real_diary_sources(
            diary_compatibility, source_keys,
            error="weekend_plan_match: {} plan source(s) do not resolve to a real respondent",
        )
        own_keys = pd.MultiIndex.from_frame(weekday_pool[[household_id, "P_ID"]])
        own_sources = real_diary_sources(
            diary_compatibility, own_keys,
            error="weekend_plan_match: {} weekday donor(s) do not resolve to a real respondent",
        )
        eligible = own_sources["eligible_weekday"].to_numpy(dtype=bool)
        weekday_pool = weekday_pool.iloc[eligible]
        own_sources = own_sources.iloc[eligible]
        if lift_free_never:
            weekday_pool = weekday_pool.assign(**{
                DONOR_LIFT_COLUMN: own_sources.index.isin(car_passenger_diaries)
            })
        candidate_regions = own_sources["RegioStaR7"]
        for code in candidate_regions.unique():
            cell_urban_class_from_rs7(code)
        prepare_kwargs = dict(age_band_edges=age_band_edges, passenger_key=passenger_key,
                              lift_free_never=lift_free_never, student_key=student_key)
        compatible_pools = CompatiblePersonPools(
            weekday_pool, own_sources, regions=candidate_regions.astype(int).to_numpy(),
            prepare_kwargs=prepare_kwargs if precompute_matching else None,
        )
        target_positions = pd.Series(np.arange(len(persons)), index=persons.index)
        target_regions = persons[household_id].map(feats["regiostar7"]).to_numpy()
        geographic_tiers = {code: _weekend_geographic_tiers(code) for code in pd.unique(target_regions)}
        geography = pd.DataFrame(pd.NA, index=persons.index, dtype="Int64",
                                 columns=("target_regiostar7", "source_regiostar7", "geography_tier"))
        individual_matches = Counter()
        source_classes = list(sources[list(DIARY_CLASS_COLUMNS)].itertuples(index=False, name=None))
        target_classes = list(diary_match_classes(persons["P_TAET"], persons["HP_ALTER"])
                              .itertuples(index=False, name=None))
        driver_free = ~sources["drives_private_car"].to_numpy(dtype=bool)
        restricted = requires_driver_free_diary(persons["P_FSCHEIN"], persons["HP_ALTER"]).to_numpy()
        member_positions = grouped_persons.indices
        weekday_by_profile = _weekday_households_by_profile(
            weekday_feats, member_positions, source_classes, sources["RegioStaR7"].to_numpy(),
            sources["eligible_weekday"].to_numpy(dtype=bool), driver_free,
        )
        feasible_pools = {}
        jointly_observed = pd.Series(pd.NA, index=persons.index, dtype="boolean")
        n_jointly_observed = 0
        n_reused_slots = 0
    # default trace row = own plan (correct for weekday + filler bookkeeping below)
    resolution = pd.Series("own_plan", index=persons.index)
    match_level = pd.Series(np.nan, index=persons.index)
    resolution[persons["member_imputed"].to_numpy()] = "member_completion_filler"

    n_hh_matched = 0
    n_person_fallback = 0
    n_remapped = 0
    level_counts: dict = {}
    band_totals = np.zeros(5, dtype=int)  # pairs, coarse crossed, in split band, fine crossed, any_free
    # A1: student targets re-drawn per path -> [targets, with a student donor]; only filled with student_key.
    student_totals = {path: [0, 0] for path in STUDENT_PATHS_WEEKEND}
    target_is_student = (persons["P_TAET"].eq(STUDENT_TAET).to_numpy() if student_key
                         else np.zeros(len(persons), dtype=bool))
    donor_is_student = pd.Series(pd.NA, index=persons.index, dtype="boolean")
    # A1: rows of a household matched on the student ladder (its levels have another meaning, see the report).
    student_ladder = pd.Series(False, index=persons.index)
    student_level_counts: dict = {}

    def count_student(path, ridx, donor_student):
        """Record one re-drawn student target on ``path`` (``donor_student`` is the donor's student status)."""
        student_totals[path][0] += 1
        student_totals[path][1] += int(bool(donor_student))
        donor_is_student[ridx] = bool(donor_student)

    # Pre-group the weekday pool on the two HARD match keys (size, regiostar7) ONCE,
    # so match_household does an O(1) lookup per weekend household instead of
    # re-scanning weekday_feats each time (was O(n_weekend x n_weekday), the
    # dominant cost of this stage). Byte-identical: see match_household docstring.
    if diary_compatibility is None:
        weekday_by_key = {
            key: g for key, g in weekday_feats.groupby(["size", "regiostar7"], sort=False)
        }

    weekend_ids_sorted = sorted(weekend_ids)
    n_weekend_total = len(weekend_ids_sorted)
    progress_step = max(1, n_weekend_total // 10)  # ~10 plain-text heartbeats

    for loop_index, hid in enumerate(weekend_ids_sorted):
        if loop_index % progress_step == 0 and loop_index > 0:
            logger.info(
                "[weekend_plan_match] progress %d/%d weekend households (%.0f%%)",
                loop_index, n_weekend_total, 100.0 * loop_index / n_weekend_total,
            )
        target_members = persons_by_hh[hid].reset_index()  # keeps original index in 'index'
        target_hh = feats.loc[hid]
        if diary_compatibility is None:
            candidate_groups = weekday_by_key
        else:
            positions = member_positions[hid]
            classes = [target_classes[pos] for pos in positions]
            required_free = Counter(target_classes[pos] for pos in positions if restricted[pos])
            size_region = (target_hh["size"], target_hh["regiostar7"])
            profile = (*size_region, frozenset(Counter(classes).items()))
            pool_key = (profile, frozenset(required_free.items()))
            feasible = feasible_pools.get(pool_key)
            if feasible is None:
                ids = [
                    donor_id for donor_id, free in weekday_by_profile.get(profile, ())
                    if all(free[diary_class] >= count for diary_class, count in required_free.items())
                ]
                feasible = weekday_feats.loc[ids]
                if precompute_matching:
                    feasible_pools[pool_key] = feasible
            candidate_groups = {size_region: feasible}
        matched_id, level = match_household(
            hid, target_hh, weekday_feats, rng=rng, weekday_by_key=candidate_groups,
            student_key=student_key)
        uses_student_ladder = bool(student_key and target_hh[HH_STUDENT_KEY])
        if matched_id is not None:
            donor_members = persons_by_hh[matched_id].reset_index(drop=True)
            align_kwargs = dict(age_band_edges=age_band_edges, passenger_key=passenger_key,
                                lift_free_never=lift_free_never, student_key=student_key)
            if diary_compatibility is None:
                paired = align_members(target_members, donor_members, **align_kwargs)
            else:
                donor_positions = member_positions[matched_id]
                paired = _align_compatible_members(
                    target_members, donor_members, classes, restricted[positions],
                    [source_classes[pos] for pos in donor_positions], driver_free[donor_positions],
                    **align_kwargs,
                )
                used_sources = set(zip(donor_members["source_H_ID"], donor_members["source_P_ID"]))
                reused_slots = len(donor_members) - len(used_sources)
                joint = reused_slots == 0 and all(hid == matched_id for hid, _ in used_sources)
                jointly_observed.loc[target_members["index"]] = joint
                n_jointly_observed += int(joint)
                n_reused_slots += reused_slots
            band_totals += count_pair_band_crossings(
                target_members, donor_members, paired, age_band_edges=age_band_edges)
            target_adult_student = (_is_adult_student(target_members).to_numpy() if student_key else None)
            for tpos, dpos in paired:
                ridx = target_members.loc[tpos, "index"]
                persons.loc[ridx, "source_H_ID"] = donor_members.loc[dpos, "source_H_ID"]
                persons.loc[ridx, "source_P_ID"] = donor_members.loc[dpos, "source_P_ID"]
                resolution[ridx] = "hh_match"
                match_level[ridx] = level
                student_ladder[ridx] = uses_student_ladder
                n_remapped += 1
                if student_key and target_adult_student[tpos]:
                    count_student("household_pairs", ridx, donor_members.loc[dpos, "P_TAET"] == STUDENT_TAET)
            n_hh_matched += 1
            target_counts = student_level_counts if uses_student_ladder else level_counts
            target_counts[level] = target_counts.get(level, 0) + 1
            # An UNFILLABLE donor keeps H_GR larger than its real person count, so
            # align_members can run out of donor members and leave surplus weekend
            # persons unpaired. They would otherwise silently keep their WEEKEND
            # source (no-silent-fallback violation); route each to the person-level
            # fallback so no weekend plan leaks into the weekday population.
            paired_tpos = {tpos for tpos, _ in paired}
            for tpos in range(len(target_members)):
                if tpos in paired_tpos:
                    continue
                ridx = target_members.loc[tpos, "index"]
                trow = target_members.loc[tpos]
                sh, sp, plevel, *student_result = match_weekday_person(trow, ridx, "person_fallback")
                persons.loc[ridx, "source_H_ID"] = sh
                persons.loc[ridx, "source_P_ID"] = sp
                resolution[ridx] = "person_fallback"
                match_level[ridx] = plevel
                n_remapped += 1
                if student_result and student_result[0] is not None:
                    count_student("person_fallback", ridx, student_result[0])
        else:
            for tpos in range(len(target_members)):
                ridx = target_members.loc[tpos, "index"]
                trow = target_members.loc[tpos]
                sh, sp, plevel, *student_result = match_weekday_person(trow, ridx, "person_fallback")
                persons.loc[ridx, "source_H_ID"] = sh
                persons.loc[ridx, "source_P_ID"] = sp
                resolution[ridx] = "person_fallback"
                match_level[ridx] = plevel
                n_remapped += 1
                if student_result and student_result[0] is not None:
                    count_student("person_fallback", ridx, student_result[0])
            n_person_fallback += 1

    # A2: Safety-net sweep: resolve every person's plan-source to its donor's kernwo;
    # any person whose source is a weekend-diary donor (e.g. a weekend-reporting member
    # of a genuinely-mixed household that household_day_type resolved to "weekday" by
    # majority) gets a weekday plan. Makes the invariant "no person sources a weekend
    # plan" hold universally, regardless of household-level classification.
    real_persons = persons[~persons["member_imputed"].astype(bool)]
    donor_kernwo = real_persons.set_index([household_id, "P_ID"])["kernwo"]
    src_idx = pd.MultiIndex.from_arrays([persons["source_H_ID"], persons["source_P_ID"]])
    src_kernwo = pd.Series(donor_kernwo.reindex(src_idx).to_numpy(), index=persons.index)
    # Defense-in-depth (no silent fallback): a plan-source MUST resolve to a real donor
    # person. A NaN here means a person points at a source absent from the donor frame
    # (upstream corruption / a dropped donor); such a person would be silently skipped by
    # the weekend-source sweep below, so surface it loudly rather than hide it.
    n_unresolved = int(src_kernwo.isna().sum())
    # Observability only (audit package D): the primary path is "plan source resolves to a real
    # donor person"; an unresolved source is the failure the warning below reports. Raise-vs-warn
    # stays an open owner decision, so the warning is kept unchanged.
    log_fallback_rate(
        logger, "weekend_plan_match.plan_source_resolution", n_unresolved, len(persons),
        what="persons whose plan source does not resolve to a real donor person")
    if n_unresolved:
        logger.warning(
            "[weekend_plan_match] %d person(s) have a plan-source that does not resolve "
            "to a real donor person; they are not swept and may carry an inconsistent "
            "plan. This indicates upstream donor/source corruption.", n_unresolved)
    sweep_mask = src_kernwo.isin(WEEKEND_KERNWO)
    n_swept = 0
    for ridx in sorted(persons.index[sweep_mask].tolist()):  # deterministic order
        trow = persons.loc[ridx]
        sh, sp, plevel, *student_result = match_weekday_person(trow, ridx, "mixed_person_sweep")
        persons.loc[ridx, "source_H_ID"] = sh
        persons.loc[ridx, "source_P_ID"] = sp
        resolution[ridx] = "mixed_person_sweep"
        match_level[ridx] = plevel
        n_remapped += 1
        n_swept += 1
        if student_result and student_result[0] is not None:
            count_student("mixed_person_sweep", ridx, student_result[0])
    # The full content check of the prepared pool, once after all match_person calls (it was
    # prepared on first use, so its preparation is the "before" check); match_person itself
    # checks only the O(1) binding per call.
    for edges, prepared in prepared_pools.items():
        prepared.validate(weekday_pool, edges, passenger_key, lift_free_never, student_key)

    if lift_free_never:
        persons = persons[output_columns]
    donor_dt = persons[household_id].map(hh_dt)
    trace = pd.DataFrame({
        "H_ID": persons[household_id].to_numpy(),
        "P_ID": persons["P_ID"].to_numpy(),
        "donor_day_type": donor_dt.to_numpy(),
        "resolution": resolution.to_numpy(),
        "match_level": match_level.to_numpy(),
        "plan_source_H_ID": persons["source_H_ID"].to_numpy(),
        "plan_source_P_ID": persons["source_P_ID"].to_numpy(),
    })
    student_counts = None
    if student_key:
        trace["target_is_student"] = target_is_student
        trace["donor_is_student"] = donor_is_student.to_numpy()
        trace["hh_student_ladder"] = student_ladder.to_numpy()
        student_counts = {path: StudentMatchCounts(n_student_targets=t, n_student_donor=d,
                                                   n_non_student_donor=t - d)
                          for path, (t, d) in student_totals.items()}
    report_class = WeekendMatchReport
    compatibility_report = {}
    if diary_compatibility is not None:
        report_class = CompatibleWeekendMatchReport
        compatible_pools.validate()
        compatibility_draw_counts = {
            path: IndividualDiaryDrawCounts(individual_matches[path], individual_matches[path], 0)
            for path in ("person_fallback", "mixed_person_sweep")
        }
        compatibility_report["compatibility_draw_counts"] = compatibility_draw_counts
        trace = pd.concat([trace, geography.reset_index(drop=True)], axis=1)
        matched_geography = geography.dropna()
        log_fallback_rate(
            logger, "weekend_plan_match.compatible_geography", int(matched_geography["geography_tier"].gt(0).sum()),
            len(matched_geography), what="eligible individual draws requiring a wider spatial tier",
        )
        logger.info("[weekend_plan_match] compatible individual draws by path %s; geography counts %s",
                    compatibility_draw_counts, matched_geography.value_counts().sort_index().to_dict())
        trace["hh_jointly_observed"] = jointly_observed.array
        logger.info(
            "[weekend_plan_match] %d/%d household matches use jointly observed days, "
            "%d assembled; %d repeated respondent slots within matched households.",
            n_jointly_observed, n_hh_matched, n_hh_matched - n_jointly_observed, n_reused_slots,
        )
    report = report_class(
        n_weekend_households=len(weekend_ids),
        n_hh_matched=n_hh_matched,
        n_person_fallback_households=n_person_fallback,
        n_persons_remapped=n_remapped,
        hh_match_level_counts=level_counts,
        n_swept=n_swept,
        n_paired_members=int(band_totals[0]),
        n_crossed_coarse_age_band=int(band_totals[1]),
        n_paired_in_split_child_band=int(band_totals[2]),
        n_crossed_fine_child_age_band=int(band_totals[3]),
        n_any_free_pairs=int(band_totals[4]),
        student_counts=student_counts,
        student_hh_match_level_counts=student_level_counts if student_key else None,
        **compatibility_report,
    )
    for path, counts in (student_counts or {}).items():
        log_student_match_counts(logger, f"weekend_plan_match.student_donor.{path}", counts,
                                 warn_share=student_fallback_warn_share)
    log_fallback_rate(
        logger, "weekend_plan_match.align_members_any_free", report.n_any_free_pairs,
        report.n_paired_members,
        what="household-aligned member pairs whose donor sits in another band of the active age_band_edges "
             "(the any-age third tier, and with student_key also the student tiers that pair across age "
             "bands; person-level remaps are not counted)")
    logger.info(
        "[weekend_plan_match] %d weekend households: %d HH-matched, %d via "
        "person-fallback; %d persons remapped, %d swept by per-person safety net. "
        "HH match-level counts: %s",
        report.n_weekend_households, report.n_hh_matched,
        report.n_person_fallback_households, report.n_persons_remapped,
        report.n_swept, report.hh_match_level_counts,
    )
    if student_key:
        logger.info("[weekend_plan_match] HH match-level counts of the student households (student ladder, one "
                    "key longer, levels not comparable with the line above): %s",
                    report.student_hh_match_level_counts)
    # No silent fallback (audit package D): align_members' third tier pairs a member with a donor of
    # ANY age once no same-age-band donor is free. Reported as rates, mirroring DiaryMatchReport; no
    # threshold is asserted because the age band is a preference, not a hard key.
    logger.info(
        "[weekend_plan_match] coarse age band crossed by %d/%d household-aligned member pairs (%.2f%%); "
        "fine child age band crossed by %d/%d pairs of %d-%d-year-olds (%.2f%%); fine_child_age_bands=%s "
        "(both measured in BOTH arms, so the OFF arm reports today's rate)",
        report.n_crossed_coarse_age_band, report.n_paired_members,
        100.0 * report.n_crossed_coarse_age_band / max(report.n_paired_members, 1),
        report.n_crossed_fine_child_age_band, report.n_paired_in_split_child_band,
        SPLIT_CHILD_AGE_RANGE[0], SPLIT_CHILD_AGE_RANGE[1],
        100.0 * report.n_crossed_fine_child_age_band / max(report.n_paired_in_split_child_band, 1),
        fine_child_age_bands)
    if len(weekend_ids) and report.n_hh_matched == 0:
        logger.warning(
            "[weekend_plan_match] no weekend household matched at HH level; all "
            "%d fell back to person-level matching.", len(weekend_ids))
    if n_swept:
        logger.warning(
            "[weekend_plan_match] safety-net sweep caught %d person(s) sourcing "
            "weekend plans (mixed households resolved to weekday by majority); "
            "remapped each to a weekday-reporting donor.", n_swept)
    return persons, trace, report
