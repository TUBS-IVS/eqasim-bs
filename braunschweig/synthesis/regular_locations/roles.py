"""Regular work role of every resident, kept apart from what the person does on the model day (issue #203).

A resident has a *regular work role* when they hold a job or service post at a physical site. That is a
person-level fact; the model day only adds evidence about it (an own-workplace trip, a business trip).
Keeping the two apart lets a later register give every role holder ONE regular work location, also
the ones who do not commute on the sampled day.

Rules, applied in this order (the first match decides the role and its source):

* R1 -- any trip with the own-workplace marker (``trips.OWN_WORKPLACE_COLUMN``, MiD ``W_ZWECK`` 1)
  gives the role ``yes``. This is the strongest evidence, stronger than the ``employed`` flag: the
  survey activity code and the day diary disagree for some respondents (a student with a part-time
  job), and the diary trip is an observed event. A person who is not ``employed`` is flagged in
  ``employment_status_conflict``; so is an ``employed`` person whose readable ``P_TAET`` is outside
  ``EMPLOYED_TAET`` and outside 5/7 (the contradiction R2c flags). Both kinds are counted separately.
* R2 -- ``employed`` and ``P_TAET`` in ``EMPLOYED_TAET`` (apprentices, ``P_TAET`` 8, included).
* R2b -- ``P_TAET`` 5 (employed, currently on parental or care leave) and 7 (voluntary military or
  federal volunteer service) give the role ``yes`` whatever ``employed`` says. The MiD ``erwerb``
  definition counts both as not employed, but these persons hold a job or a service post at a
  physical site that they return to.
* R2c -- ``employed`` together with a readable ``P_TAET`` outside ``EMPLOYED_TAET`` and outside 5/7
  (for example a self-reported student who is flagged employed): the role is ``yes`` (the flag is
  an explicit statement), ``employment_status_conflict`` is set and counted. No raise: it is a
  property of the survey, not a fault of the pipeline.
* R3 -- ``employed`` but ``P_TAET`` 99 ("keine Angabe") or missing: role ``yes``, source
  ``employment_imputed`` (the status was imputed upstream, not observed).
* R4 -- everything else: role ``no``; the source is ``employment_status`` for a readable ``P_TAET``
  and ``employment_imputed`` for 99 or missing.

Day evidence (``work_day_trip``): ``own_workplace`` (R1), ``business_only`` (a trip with purpose
``work``, before or after, but no own-workplace trip: a visit to a work site that is not necessarily
the person's own) or ``none``. ``work_day_location_id`` is the location of the day work frame for
every person in it, business visitors included, and null otherwise; it is NOT the regular location
of a business visitor, which is why ``business_only`` persons stay eligible for the supplement.

Fixed workplace (``fixed_workplace_state`` / ``fixed_workplace_evidence``) is only defined for role
holders. A MiD respondent who reports no fixed workplace (mobile work, construction site, driver) keeps
the role but has no single site to register: the state ``no_fixed_workplace`` excludes them from the
supplementary allocation. An R1 person flagged "no fixed workplace" stays ``work_fixed``: the own-
workplace trip of the model day is the stronger evidence for the register; the state column still
shows the flag and the log counts these persons. Without a ``fixed_workplace`` frame the state is
``not_observed`` and ONE warning states the ASSUMPTION that every employed person has a fixed
workplace, so the over-assignment this can cause is not silent.

``work_supplement_eligible`` = role ``yes``, not ``work_fixed`` and state not ``no_fixed_workplace``:
the persons whose regular site is not yet known from the model day and who may get one from the
supplementary allocation.

MiD 2023 codeplan, Personen, ``P_TAET``: 5 "erwerbstaetig, aber momentan in Elternzeit, Pflegezeit ...",
7 "im freiwilligen Wehrdienst / im Bundesfreiwilligendienst ...", 99 "keine Angabe".
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from braunschweig.calibration.mid_student_reference import P_TAET_CODES, P_TAET_NO_ANSWER
from braunschweig.popsim.attributes import EMPLOYED_TAET
from braunschweig.popsim.trips import OWN_WORKPLACE_COLUMN

logger = logging.getLogger(__name__)

_LOG_TAG = "[regular work roles]"

ROLE_YES, ROLE_NO = "yes", "no"
ROLE_SOURCES = (
    "own_workplace_trip", "employment_status", "employment_imputed", "employment_on_leave", "voluntary_service",
)
DAY_TRIP_KINDS = ("own_workplace", "business_only", "none")
FIXED_WORKPLACE_STATES = ("fixed", "no_fixed_workplace", "not_observed")
FIXED_WORKPLACE_EVIDENCE = ("reported", "imputed")

# MiD 2023 codeplan, Personen, P_TAET: 5 "erwerbstaetig, aber momentan in Elternzeit, Pflegezeit ...",
# 7 "im freiwilligen Wehrdienst / im Bundesfreiwilligendienst ...".
ON_LEAVE_TAET = 5
VOLUNTARY_SERVICE_TAET = 7

_WORK_PURPOSE = "work"
_OUTPUT_COLUMNS = (
    "person_id", "work_role", "work_role_source", "employment_status_conflict", "work_day_trip",
    "work_day_location_id", "work_fixed", "fixed_workplace_state", "fixed_workplace_evidence",
    "work_supplement_eligible",
)


def _require_columns(frame: pd.DataFrame, columns: tuple[str, ...], name: str) -> None:
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise KeyError(f"{_LOG_TAG} {name} lacks required column(s) {missing}")


def _require_unique_ids(frame: pd.DataFrame, name: str) -> None:
    duplicated = frame["person_id"][frame["person_id"].duplicated()]
    if len(duplicated):
        raise ValueError(
            f"{_LOG_TAG} {name} has {len(duplicated)} duplicate person_id value(s), e.g. {duplicated.iloc[0]!r}")


def _require_bool(values: pd.Series, what: str) -> pd.Series:
    if not pd.api.types.is_bool_dtype(values.dtype) or bool(values.isna().any()):
        raise ValueError(f"{_LOG_TAG} {what} must be a bool column without missing values, got dtype {values.dtype}")
    return values.astype(bool)


def _read_taet(persons: pd.DataFrame) -> pd.Series:
    """``P_TAET`` as float (NaN allowed); raises for a value outside the documented codes and 99."""
    taet = pd.to_numeric(persons["P_TAET"], errors="coerce")
    unreadable = taet.isna() & persons["P_TAET"].notna()
    allowed = taet.isin(set(P_TAET_CODES) | {P_TAET_NO_ANSWER}) | taet.isna()
    bad = persons["P_TAET"][unreadable | ~allowed]
    if len(bad):
        raise ValueError(
            f"{_LOG_TAG} {len(bad)} resident(s) have a P_TAET outside the documented codes "
            f"{sorted(P_TAET_CODES)} and {P_TAET_NO_ANSWER}: {sorted(bad.astype(str).unique())[:10]}")
    return taet.astype(float)


def _day_evidence(persons: pd.DataFrame, trips: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Per resident: (has an own-workplace trip, has a work-purpose trip) as bool Series on persons' order."""
    _require_columns(trips, ("person_id", "preceding_purpose", "following_purpose", OWN_WORKPLACE_COLUMN), "trips")
    own_marker = _require_bool(trips[OWN_WORKPLACE_COLUMN], f"trips['{OWN_WORKPLACE_COLUMN}']")
    work_purpose = (trips["preceding_purpose"] == _WORK_PURPOSE) | (trips["following_purpose"] == _WORK_PURPOSE)
    unmatched = ~trips["person_id"].isin(persons["person_id"])
    if bool(unmatched.any()):
        logger.warning(
            "%s %d trip row(s) of %d distinct person(s) are not residents in persons; they are ignored and "
            "affect no classification", _LOG_TAG, int(unmatched.sum()), int(trips.loc[unmatched, "person_id"].nunique()))
    own_ids = trips.loc[own_marker, "person_id"]
    work_ids = trips.loc[work_purpose.to_numpy(), "person_id"]
    return persons["person_id"].isin(own_ids), persons["person_id"].isin(work_ids)


def classify_work_roles(
    persons: pd.DataFrame,
    trips: pd.DataFrame,
    day_work: pd.DataFrame,
    *,
    fixed_workplace: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Classify the regular work role of every resident (module docstring: the rules R1-R4).

    ``persons[person_id, employed, P_TAET]``; ``trips[person_id, preceding_purpose, following_purpose,
    to_own_workplace]``; ``day_work[person_id, location_id]`` (the work frame of the primary-location
    alias); ``fixed_workplace`` None or ``[person_id, no_fixed_workplace (bool),
    fixed_workplace_evidence ("reported"/"imputed")]``.

    Returns one row per ``persons`` row in the same order with the columns ``person_id, work_role,
    work_role_source, employment_status_conflict, work_day_trip, work_day_location_id, work_fixed,
    fixed_workplace_state, fixed_workplace_evidence, work_supplement_eligible``.

    Raises ``KeyError`` for a missing column and ``ValueError`` for a duplicate ``person_id`` (persons,
    day_work, fixed_workplace), a ``P_TAET`` outside the documented codes and 99, a non-bool flag column,
    an own-workplace trip of a person without a ``day_work`` row, a ``day_work`` person not in
    ``persons``, a role holder missing from a given ``fixed_workplace`` frame, a ``fixed_workplace`` row of a person not in
    ``persons`` or an evidence label
    outside :data:`FIXED_WORKPLACE_EVIDENCE`.
    """
    _require_columns(persons, ("person_id", "employed", "P_TAET"), "persons")
    _require_columns(day_work, ("person_id", "location_id"), "day_work")
    _require_unique_ids(persons, "persons")
    _require_unique_ids(day_work, "day_work")
    employed = _require_bool(persons["employed"], "persons['employed']")
    taet = _read_taet(persons)
    has_own_trip, has_work_trip = _day_evidence(persons, trips)

    unknown_day_work = day_work.loc[~day_work["person_id"].isin(persons["person_id"]), "person_id"]
    if len(unknown_day_work):
        raise ValueError(
            f"{_LOG_TAG} {len(unknown_day_work)} day_work person(s) are not in persons, "
            f"e.g. {unknown_day_work.iloc[0]!r}")
    has_day_work = persons["person_id"].isin(day_work["person_id"])
    no_day_work = persons.loc[has_own_trip & ~has_day_work, "person_id"]
    if len(no_day_work):
        raise ValueError(
            f"{_LOG_TAG} {len(no_day_work)} resident(s) with an own-workplace trip have no day_work row, "
            f"e.g. {no_day_work.iloc[0]!r}")

    # Role (rules R1-R4, first match wins); the masks are on the persons' row order.
    readable = taet.notna() & (taet != P_TAET_NO_ANSWER)
    in_employed = taet.isin(EMPLOYED_TAET)
    on_leave = taet == ON_LEAVE_TAET
    voluntary = taet == VOLUNTARY_SERVICE_TAET
    # The employed flag contradicts the activity code: a readable code outside EMPLOYED_TAET and outside 5/7.
    contradiction = employed & readable & ~in_employed & ~on_leave & ~voluntary
    r1 = has_own_trip
    r2 = ~r1 & employed & in_employed
    r2b = ~r1 & ~r2 & (on_leave | voluntary)
    r2c = ~r1 & contradiction
    r3 = ~r1 & ~r2 & ~r2b & ~r2c & employed
    role_yes = r1 | r2 | r2b | r2c | r3
    source = np.select(
        [r1, r2 | r2c, r2b & on_leave, r2b & voluntary, r3],
        ["own_workplace_trip", "employment_status", "employment_on_leave", "voluntary_service",
         "employment_imputed"],
        default=np.where(readable, "employment_status", "employment_imputed"),
    )
    conflict = (r1 & ~employed) | contradiction

    work_day_trip = np.select([has_own_trip, has_work_trip], ["own_workplace", "business_only"], default="none")
    location_by_person = day_work.set_index("person_id")["location_id"]
    day_location = persons["person_id"].map(location_by_person).astype("string")
    work_fixed = r1.copy()

    state, evidence = _fixed_workplace_columns(persons, role_yes, fixed_workplace)
    eligible = role_yes & ~work_fixed & (state != "no_fixed_workplace").fillna(False).astype(bool)

    result = pd.DataFrame({
        "person_id": persons["person_id"].to_numpy(),
        "work_role": np.where(role_yes, ROLE_YES, ROLE_NO),
        "work_role_source": source,
        "employment_status_conflict": conflict.to_numpy(dtype=bool),
        "work_day_trip": work_day_trip,
        "work_day_location_id": day_location.to_numpy(),
        "work_fixed": work_fixed.to_numpy(dtype=bool),
        "fixed_workplace_state": state.to_numpy(),
        "fixed_workplace_evidence": evidence.to_numpy(),
        "work_supplement_eligible": eligible.to_numpy(dtype=bool),
    }, index=persons.index)
    result = result.astype({"work_day_location_id": "string", "fixed_workplace_state": "string",
                            "fixed_workplace_evidence": "string"})
    _log_summary(result, own_trip=int(r1.sum()), status=int((r2 | r2c).sum()), imputed=int(r3.sum()),
                 on_leave=int((r2b & on_leave).sum()), voluntary=int((r2b & voluntary).sum()),
                 not_employed_own=int((r1 & ~employed).sum()), status_conflict=int(r2c.sum()),
                 status_conflict_own_trip=int((r1 & contradiction).sum()))
    return result[list(_OUTPUT_COLUMNS)].reset_index(drop=True)


def _fixed_workplace_columns(
    persons: pd.DataFrame, role_yes: pd.Series, fixed_workplace: pd.DataFrame | None,
) -> tuple[pd.Series, pd.Series]:
    """``(fixed_workplace_state, fixed_workplace_evidence)`` as nullable string Series on persons' index."""
    null = pd.Series(pd.NA, index=persons.index, dtype="string")
    if fixed_workplace is None:
        logger.warning(
            "%s no fixed-workplace information given: %d role holder(s) are treated as having a fixed workplace. "
            "ASSUMPTION: every employed person has a fixed workplace (over-assigns mobile workers a site).",
            _LOG_TAG, int(role_yes.sum()))
        return null.mask(role_yes, "not_observed"), null.copy()
    _require_columns(fixed_workplace, ("person_id", "no_fixed_workplace", "fixed_workplace_evidence"),
                     "fixed_workplace")
    _require_unique_ids(fixed_workplace, "fixed_workplace")
    flag = _require_bool(fixed_workplace["no_fixed_workplace"], "fixed_workplace['no_fixed_workplace']")
    labels = fixed_workplace["fixed_workplace_evidence"]
    bad_labels = labels[~labels.isin(FIXED_WORKPLACE_EVIDENCE)]
    if len(bad_labels):
        raise ValueError(
            f"{_LOG_TAG} fixed_workplace evidence label(s) {sorted(bad_labels.astype(str).unique())} are outside "
            f"{FIXED_WORKPLACE_EVIDENCE}")
    unknown = fixed_workplace.loc[~fixed_workplace["person_id"].isin(persons["person_id"]), "person_id"]
    if len(unknown):
        raise ValueError(
            f"{_LOG_TAG} {len(unknown)} fixed_workplace row(s) belong to persons not in persons, "
            f"e.g. {unknown.iloc[0]!r}; the frame is derived from the same residents, so this is a bug")
    missing = persons.loc[role_yes & ~persons["person_id"].isin(fixed_workplace["person_id"]), "person_id"]
    if len(missing):
        raise ValueError(
            f"{_LOG_TAG} {len(missing)} role holder(s) are missing from the fixed_workplace frame, "
            f"e.g. {missing.iloc[0]!r}")
    flag_by_person = pd.Series(flag.to_numpy(), index=fixed_workplace["person_id"].to_numpy())
    evidence_by_person = pd.Series(labels.to_numpy(), index=fixed_workplace["person_id"].to_numpy())
    person_flag = persons["person_id"].map(flag_by_person)
    state = pd.Series(np.where(person_flag.fillna(False).astype(bool), "no_fixed_workplace", "fixed"),
                      index=persons.index, dtype="string").where(role_yes)
    evidence = persons["person_id"].map(evidence_by_person).astype("string").where(role_yes)
    return state, evidence


def _log_summary(result: pd.DataFrame, *, own_trip: int, status: int, imputed: int, on_leave: int, voluntary: int,
                 not_employed_own: int, status_conflict: int, status_conflict_own_trip: int) -> None:
    """One info line with the role sources and every counted conflict (no silent reclassification)."""
    n = len(result)
    n_yes = int((result["work_role"] == ROLE_YES).sum())
    own_despite_flag = int((result["work_fixed"] & (result["fixed_workplace_state"] == "no_fixed_workplace")).sum())
    share = f"{100.0 * n_yes / n:.1f}%" if n else "n/a"
    logger.info(
        "%s residents %d: role yes %d (%s; own-workplace trip %d, status %d, imputed %d, on leave %d, "
        "voluntary service %d), no %d; business trips only %d; not employed with own-workplace trip %d; "
        "employed flag contradicts activity code %d (without own-workplace trip %d, with own-workplace trip %d); "
        "own-workplace trip despite no fixed workplace %d; supplement eligible %d",
        _LOG_TAG, n, n_yes, share, own_trip, status, imputed, on_leave, voluntary, n - n_yes,
        int((result["work_day_trip"] == "business_only").sum()), not_employed_own,
        status_conflict + status_conflict_own_trip, status_conflict, status_conflict_own_trip,
        own_despite_flag, int(result["work_supplement_eligible"].sum()),
    )
