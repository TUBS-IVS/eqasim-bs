"""Resident education roles and fixed day memberships for the regular location register (#203)."""

from __future__ import annotations

import logging

import pandas as pd

from braunschweig.calibration.mid_student_reference import P_TAET_CODES, P_TAET_NO_ANSWER
from braunschweig.data.schools.typing import SCHOOL_LEVELS
from braunschweig.synthesis.locations.education_routing import (
    ADULT_EDUCATION, APPRENTICE_P_TAET, BBS_ADULT, PUPIL_P_TAET, STUDENT_P_TAET, UNIVERSITY,
)

logger = logging.getLogger(__name__)

# MiD 2023 Personen, P_TAET: 16 attends daycare; 15 is a child who does not attend.
_ROLE_BY_STATUS = {16: "kindergarten", PUPIL_P_TAET: "pupil", APPRENTICE_P_TAET: "apprentice",
                   STUDENT_P_TAET: "student"}

# A pupil may be routed to either upper-secondary track. Only the vocational track matches an apprenticeship.
_DAY_LEVELS_BY_ROLE = {
    "kindergarten": ("kindergarten",),
    "pupil": (*SCHOOL_LEVELS, BBS_ADULT),
    "apprentice": ("bbs", BBS_ADULT),
    "student": (UNIVERSITY,),
    "none": (ADULT_EDUCATION,),
}


def classify_education_roles(persons: pd.DataFrame, day_education: pd.DataFrame) -> pd.DataFrame:
    """Return one row per enriched resident, in input order, before any supplementary allocation.

    Read person_id, age and P_TAET from persons and person_id, location_id and routed_level from
    the final education frame (second result of synthesis.population.spatial.primary.locations).
    Both inputs must have unique, non-null person IDs. A resident may be absent from the day frame.

    School age (6 through 15) takes precedence over a missing or contradictory status. A day
    assignment never creates a role. Any institutional day location of a role holder is retained
    at its actual routed level, even when the role disagrees. Adult education is always a visit.
    Only role holders without a retained membership enter the supplement.
    """
    residents = persons[["person_id", "age", "P_TAET"]].set_index("person_id", verify_integrity=True)
    day = day_education[["person_id", "location_id", "routed_level"]].set_index("person_id", verify_integrity=True)
    if residents.index.hasnans or day.index.hasnans:
        raise ValueError("Missing person_id in the education register inputs")
    unknown = day.index.difference(residents.index)
    if len(unknown):
        raise ValueError(f"Education day assignment for {len(unknown)} unknown resident(s), e.g. {unknown[0]!r}")
    if day["location_id"].isna().any():
        raise ValueError("An education day assignment is missing its location_id")
    known_levels = {level for levels in _DAY_LEVELS_BY_ROLE.values() for level in levels}
    invalid_levels = day.loc[~day["routed_level"].isin(known_levels), "routed_level"]
    if not invalid_levels.empty:
        raise ValueError(f"Invalid routed_level in education day assignment: {invalid_levels.unique()!r}")

    status = pd.to_numeric(residents["P_TAET"], errors="raise")
    invalid = status.notna() & ~status.isin(P_TAET_CODES | {P_TAET_NO_ANSWER})
    if invalid.any():
        raise ValueError(f"Invalid resident P_TAET: {status[invalid].unique()!r}")
    age = pd.to_numeric(residents["age"], errors="raise")
    if age.isna().any():
        raise ValueError("Missing resident age for school-age classification")
    role = status.map(_ROLE_BY_STATUS).fillna("none").astype("string")
    by_age = age.between(6, 15) & role.ne("pupil")
    role = role.mask(by_age, "pupil")
    source = pd.Series("activity_status", index=residents.index, dtype="string")
    source = source.mask(status.isna() | status.eq(P_TAET_NO_ANSWER), "status_unknown").mask(by_age, "school_age")

    day = day.reindex(residents.index).astype("string")
    level = day["routed_level"]
    has_role = role.ne("none")
    retained = has_role & level.notna() & level.ne(ADULT_EDUCATION)
    eligible = has_role & ~retained
    compatible = pd.Series(False, index=residents.index)
    for role_name, levels in _DAY_LEVELS_BY_ROLE.items():
        compatible |= role.eq(role_name) & level.isin(levels)
    conflict = level.notna() & ~compatible

    result = pd.DataFrame({
        "education_role": role,
        "education_role_source": source,
        "education_day_location_id": day["location_id"],
        "education_day_level": level,
        "education_day_level_conflict": conflict.astype(bool),
        "education_regular_location_id": day["location_id"].where(retained),
        "education_regular_level": level.where(retained),
        "education_supplement_eligible": eligible.astype(bool),
    })
    n_roles = int(has_role.sum())
    logger.info(
        "[regular education roles] %d residents, %d role holders: %d from status, %d from school age (%.1f%%); "
        "%d retained, %d supplement eligible; %d role/day level conflicts, %d adult-education day assignments",
        len(residents), n_roles, n_roles - by_age.sum(), by_age.sum(),
        100.0 * by_age.sum() / n_roles if n_roles else 0.0, retained.sum(), eligible.sum(),
        conflict.sum(), level.eq(ADULT_EDUCATION).sum(),
    )
    return result.reset_index()
