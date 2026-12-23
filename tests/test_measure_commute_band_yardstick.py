"""The band shares behind the rule for far commuters (ADR-0288); expected values computed by hand."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
ARTIFACTS = REPO / "docs/runs/artifacts/commute-band-yardstick-2026-12-23"
_spec = importlib.util.spec_from_file_location("yardstick", ARTIFACTS / "measure_commute_band_yardstick.py")
Y = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(Y)


def _trip(person, number, purpose, km, start=809, main=1, weekday=1, business=0, state=3):
    return dict(HP_ID=person, W_ID=number, W_GEW=1.0, W_RBW=business, arbwo=weekday, W_SO1=start, W_ZWECK=purpose,
                hwzweck2=main, wegkm_imp=float(km), BLAND=state)


def test_whole_way_adds_the_stop_and_restarts_after_a_way_home():
    trips = pd.DataFrame([
        _trip(1, 1, 6, 8, start=1), _trip(1, 2, 1, 45),                              # stop on the way: 45 -> 53
        _trip(2, 1, 4, 3, start=1), _trip(2, 2, 8, 3), _trip(2, 3, 1, 20),           # home again: 20 only
        _trip(3, 1, 1, 30, start=2),                                                 # does not start at home: left out
        _trip(4, 1, 1, 70, start=1, weekday=2),                                      # weekend: left out
        _trip(5, 1, 1, 12, start=1), _trip(5, 2, 4, 1), _trip(5, 3, 1, 1),           # first arrival counts
    ])
    arrivals = Y.first_arrival_at_work(trips).set_index("HP_ID")
    assert arrivals.last_leg_km.to_dict() == {1: 45.0, 2: 20.0, 5: 12.0}
    assert arrivals.whole_way_km.to_dict() == {1: 53.0, 2: 20.0, 5: 12.0}


def test_band_edges_are_left_inclusive_and_weighted():
    km = [10.0] * 10 + [50.0] * 10 + [99.9] * 10 + [100.0] * 10
    rows = {r["band"]: r for r in Y.band_rows("s", "m", "x", km, [1.0] * 10 + [2.0] * 10 + [1.0] * 20)}
    assert rows["50_100"]["share"] == pytest.approx(30 / 50)
    assert rows["100_plus"]["share"] == pytest.approx(10 / 50)


def test_small_band_is_refused_and_an_empty_band_is_not():
    with pytest.raises(ValueError, match="only 3 records"):
        Y.band_rows("s", "m", "x", [1.0] * 50 + [60.0] * 3, [1.0] * 53)
    assert [r["share"] for r in Y.band_rows("s", "m", "x", [1.0] * 50, [1.0] * 50)] == [0.0, 0.0]


def test_printed_share_range_matches_the_registered_rule():
    low, high = Y.printed_share_range(1, 3853, 2, 2)
    assert (low, high) == (pytest.approx(0.0005, abs=1e-4), pytest.approx(0.0227, abs=1e-4))


def test_srv_interval_is_reproducible_and_empty_for_an_empty_band():
    observations = pd.DataFrame({"hhnr": np.repeat(np.arange(200), 2), "distance_km": [10.0, 60.0] * 20 + [10.0] * 360,
                                 "weight": 1.0})
    near, far = Y.srv_rows(observations, 200, 1)
    assert near["share"] == pytest.approx(0.05) and near["range_low"] < 0.05 < near["range_high"]
    assert np.isnan(far["range_low"]) and far["share"] == 0.0
    assert Y.srv_rows(observations, 200, 1)[0] == near


def test_business_trips_are_dropped_and_an_invalid_length_raises():
    work = [_trip(i, 1, 1, 60, start=1) for i in range(12)] + [_trip(i, 1, 1, 150, start=1) for i in range(20, 32)]
    business = [_trip(i, 2, 1, 300, business=1) for i in range(12)]
    rows = Y.mid_rows(pd.DataFrame(work + business))
    assert {r["n_records"] for r in rows} == {24}
    with pytest.raises(ValueError, match="outside"):
        Y.mid_rows(pd.DataFrame(work + [_trip(99, 1, 1, 9994, start=1)]))


def test_committed_table_reproduces_the_committed_srv_target():
    table = pd.read_csv(ARTIFACTS / "commute_band_shares.csv", comment="#")
    target = pd.read_csv(REPO / "eqasim-data/data/braunschweig/srv/srv2023_commute_distance_by_kreis.csv", comment="#")
    row = table[(table.measure == "srv_person_home_to_work") & (table.band == "50_100")].iloc[0]
    region = target[target.code == "zgb"].iloc[0]
    assert row.share == pytest.approx(region.share_all_50_100, abs=1e-6) and row.n_records == region.n_persons
    assert row.range_low < row.share < row.range_high
