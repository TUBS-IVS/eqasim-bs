"""Regression test for the predeclared #419 decision with protected intermediate cells."""

from pathlib import Path
import runpy

import numpy as np
import pandas as pd
import pytest


def test_retain_part_time_gain_without_displacing_error():
    check = runpy.run_path(str(Path(__file__).with_name("decision.py")))
    gaps = pd.DataFrame({"A": [4., 2., 4., 1., 3.],
                         "B": [3., 1., 1., 4., 4.],
                         "C": [4., 2., 1., 1., 2.]}, index=check["GROUPS"])
    judge = check["judge"]
    assert judge(gaps).all()
    gaps["C"] = [5., 3., 1.01, 2., 4.]
    assert not judge(gaps).any()
    gaps.loc["apprentice", "C"] = np.nan
    with pytest.raises(ValueError, match="finite"):
        judge(gaps)


def test_day_change_outside_legacy_employment_requires_executed_substitution():
    check = runpy.run_path(str(Path(__file__).with_name("decision.py")))
    people = pd.DataFrame({"person_id": [21, 22], "employed": [False, True],
                           "day_absence_state": ["present", "absent"], "commute_day_state": [None, None]})
    before = pd.DataFrame({"person_id": [22, 21], "own_arrival": [True, True], "business_trip": [False, False]})
    day = before.assign(own_arrival=False)
    data = {"people": people, "before": before, "day": day}
    states = pd.DataFrame({"person_id": [21, 22], "donor_id": [None, None]})
    with pytest.raises(ValueError, match="outside"):
        check["verify_resident_changes"](data, states)
    states.loc[0, "donor_id"] = 1
    check["verify_resident_changes"](data, states)
    states.loc[1, "donor_id"] = 2
    with pytest.raises(ValueError, match="absent"):
        check["verify_resident_changes"](data, states)
