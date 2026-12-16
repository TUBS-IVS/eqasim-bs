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
