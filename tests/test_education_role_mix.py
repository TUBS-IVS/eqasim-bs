"""Role mix of the non-students aged 18 to 29 per Kreis (issue #746, Task 4).

The by-hand test uses ten synthetic persons; the committed-table test reads the recorded run's
measurement (written by ``scripts/measure_education_role_mix.py`` on a private run cache).
"""
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.calibration.education_role_mix import ROLE_MIX_COLUMNS, role_mix_by_kreis

REPO = Path(__file__).resolve().parents[1]
COMMITTED = (REPO / "eqasim-data" / "data" / "braunschweig" / "calibration"
             / "education_role_mix_2026-12-07" / "role_mix_18_29_by_kreis.csv")


def _persons():
    # (departement_id, HP_ALTER, P_TAET); the Kreis id may be longer than five characters.
    rows = [
        ("03101", 18, 8),      # apprentice
        ("03101", 29, 9),      # pupil
        ("03101", 25, 3),      # other non-student
        ("03101", 22, 10),     # student: outside the universe
        ("03101", 30, 8),      # aged 30: outside the universe
        ("031020001", 19, 9),  # pupil
        ("031020001", 20, 9),  # pupil
        ("031020001", 28, 99),  # status 99 counts as other non-student
        ("031020001", 17, 9),  # aged 17: outside the universe
        ("031020001", 24, 8),  # apprentice
    ]
    return pd.DataFrame(rows, columns=["departement_id", "HP_ALTER", "P_TAET"])


def test_role_mix_by_hand():
    out = role_mix_by_kreis(_persons())
    assert tuple(out.columns) == ROLE_MIX_COLUMNS
    out = out.set_index("ars5")
    assert list(out.index) == ["03101", "03102"]
    assert out.loc["03101", ["non_students", "apprentices", "pupils"]].tolist() == [3, 1, 1]
    assert out.loc["03102", ["non_students", "apprentices", "pupils"]].tolist() == [4, 1, 2]
    assert out.loc["03101", "apprentice_share"] == pytest.approx(1 / 3)
    assert out.loc["03102", "pupil_share"] == pytest.approx(0.5)


def test_role_mix_refuses_a_missing_column():
    with pytest.raises(ValueError, match="P_TAET"):
        role_mix_by_kreis(_persons().drop(columns="P_TAET"))


def test_role_mix_refuses_an_unreadable_age():
    persons = _persons()
    persons["HP_ALTER"] = persons["HP_ALTER"].astype(float)
    persons.loc[0, "HP_ALTER"] = float("nan")
    with pytest.raises(ValueError, match="HP_ALTER"):
        role_mix_by_kreis(persons)


def test_committed_role_mix_is_complete():
    table = pd.read_csv(COMMITTED, comment="#", dtype={"ars5": str})
    assert tuple(table.columns) == ROLE_MIX_COLUMNS
    assert sorted(table["ars5"]) == ["03101", "03102", "03103", "03151", "03153", "03154",
                                     "03157", "03158"]
    for column in ("apprentice_share", "pupil_share"):
        assert ((table[column] > 0) & (table[column] < 1)).all()
    assert (table["apprentices"] + table["pupils"] < table["non_students"]).all()
