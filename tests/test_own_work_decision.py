"""Regression test for the predeclared #419 decision with protected intermediate cells."""

import json
from pathlib import Path
import runpy

import numpy as np
import pandas as pd
import pytest


ARTIFACT = Path(__file__).resolve().parents[1] / "docs/runs/artifacts/own-work-four-status-100pct-2026-12-16/decision.py"


def test_retain_part_time_gain_without_displacing_error():
    check = runpy.run_path(str(ARTIFACT))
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


def test_day_change_outside_legacy_employment_requires_executed_substitution(tmp_path):
    check = runpy.run_path(str(ARTIFACT))
    archive = check["archive"]
    cache = tmp_path / "cache"
    cache.mkdir()
    people = pd.DataFrame({"person_id": [21, 22], "employed": [False, True],
                           "day_absence_state": ["present", "absent"], "commute_day_state": ["home", "home"]})
    before = pd.DataFrame({"person_id": [22, 21], "own_arrival": [True, True], "business_trip": [False, False]})
    day = before.assign(own_arrival=False)
    state = archive.COMMUTE + "state_stage"
    trips = archive.COMMUTE + "trips_day_stage"
    keys = {key: {"key": key} for key in [state, trips]}
    states = people[["person_id", "commute_day_state"]].assign(donor_id=[1, 2])
    data = {"own_work": {"people": people, "before": before, "day": day},
            "states": states.iloc[1:].assign(donor_id=None), "provenance": {"stages": keys}}
    stats = {"n_persons_replaced": 1, "n_home_unmatched": 0}
    path = cache / (state + ".p")
    pd.to_pickle({"states": states}, path)
    meta = {state: {"output_hash": {"pickle": archive.sha256(path)}},
            trips: {"info": {"commute_day_trips_diagnostics": {"diagnostics": stats}}}}
    (cache / "pipeline.json").write_text(json.dumps(meta))
    check["verify_resident_changes"](data, tmp_path)
    day.loc[day.person_id.eq(22), "own_arrival"] = True
    with pytest.raises(ValueError, match="outside"):
        check["verify_resident_changes"](data, tmp_path)
