"""Role mix of the non-students aged 18 to 29 of a synthetic population (issue #746, Task 4).

Role definition (shared with the seed and the SrV reference): student = own main status 10,
apprentice = 8, pupil = 9, other = every other non-student, status 99 or missing included. The
universe is every person aged 18 to 29 whose own ``P_TAET`` is not 10.

ASSUMPTION when the table is used as a control: the role mix is held at the level of the
recorded run; it is a model output, not an official school membership.
"""
from __future__ import annotations

import pandas as pd

from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.popsim.attributes import APPRENTICE_TAET, PUPIL_TAET, STUDENT_TAET

AGE_COLUMN = "HP_ALTER"
STATUS_COLUMN = "P_TAET"
# The role codes and the age range are the seed's (``kac.student_education_18_29_labels``, the 18-to-29 entry of
# ``kac.STUDENT_AGE_BOUNDS``), so the measured mix partitions exactly the persons the seed labels by role.
AGE_MIN, AGE_MAX = kac.STUDENT_AGE_BOUNDS[kac.STUDENT_EDUCATION_18_29]
STATUS_STUDENT = STUDENT_TAET
STATUS_APPRENTICE = APPRENTICE_TAET
STATUS_PUPIL = PUPIL_TAET
KREIS_CODE_LENGTH = 5

ROLE_MIX_COLUMNS = ("ars5", "non_students", "apprentices", "pupils",
                    "apprentice_share", "pupil_share")


def role_mix_by_kreis(persons: pd.DataFrame, kreis_column: str = "departement_id") -> pd.DataFrame:
    """Count non-students aged 18 to 29, apprentices and pupils per Kreis.

    The Kreis is the first five characters of ``kreis_column``. Shares are counts divided by the
    non-students of the Kreis. Raises ``ValueError`` on a missing column or an unreadable age.
    """
    missing = [c for c in (kreis_column, AGE_COLUMN, STATUS_COLUMN) if c not in persons.columns]
    if missing:
        raise ValueError("role mix: missing column(s) %s" % ", ".join(missing))
    age = pd.to_numeric(persons[AGE_COLUMN], errors="coerce")
    if age.isna().any():
        raise ValueError("role mix: %d persons with an unreadable %s"
                         % (int(age.isna().sum()), AGE_COLUMN))
    status = pd.to_numeric(persons[STATUS_COLUMN], errors="coerce")
    kreis = persons[kreis_column].astype(str).str.strip().str.slice(0, KREIS_CODE_LENGTH)

    in_universe = age.between(AGE_MIN, AGE_MAX) & (status != STATUS_STUDENT)
    frame = pd.DataFrame({
        "ars5": kreis[in_universe],
        "apprentice": (status[in_universe] == STATUS_APPRENTICE).astype(int),
        "pupil": (status[in_universe] == STATUS_PUPIL).astype(int),
    })
    grouped = frame.groupby("ars5", sort=True)
    out = pd.DataFrame({
        "non_students": grouped.size(),
        "apprentices": grouped["apprentice"].sum(),
        "pupils": grouped["pupil"].sum(),
    }).reset_index()
    out["apprentice_share"] = out["apprentices"] / out["non_students"]
    out["pupil_share"] = out["pupils"] / out["non_students"]
    return out[list(ROLE_MIX_COLUMNS)]
