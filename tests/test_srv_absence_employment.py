"""Unit tests for the SrV absence of adults by employment status (issue #419, employment cells).

Synthetic prepared frames only; the raw SrV microdata is local-only and never read by a test.
"""
import pandas as pd
import pytest

from braunschweig.calibration import srv_absence_employment as E
from braunschweig.calibration.srv_student_reference import STUDENT_V_ERW


def _block(erw, band, age, n, n_absent, weight=1.0):
    return pd.DataFrame({"age": [age] * n, "band": [band] * n, "weight": [weight] * n,
                         "absent": [True] * n_absent + [False] * (n - n_absent), "erw": [erw] * n})


def _prepared(other_absent=40, young_not_employed_absent=40):
    return pd.concat([
        _block(9, "30-44", 35, 400, 40), _block(9, "45-64", 50, 100, 10, weight=3.0),
        _block(10, "45-64", 50, 300, 35), _block(11, "30-44", 35, 200, other_absent // 2),
        _block(8, "18-29", 20, 200, other_absent - other_absent // 2),
        _block(STUDENT_V_ERW, "18-29", 22, 300, 100),          # students: in no cell
        _block(-8, "30-44", 40, 50, 50),                       # unreadable: in no cell
        _block(5, "18-29", 25, 100, young_not_employed_absent), _block(2, "30-44", 40, 100, 31),
        _block(3, "45-64", 60, 200, 40), _block(3, "65-74", 70, 300, 40), _block(3, "75+", 80, 300, 45),
        _block(6, "6-17", 12, 500, 100),                       # minors: in no cell
    ], ignore_index=True)


def test_cells_rates_and_counts_from_raw_weights():
    table = E.build_absence_by_employment(_prepared(), STUDENT_V_ERW).set_index("cell")
    assert list(table.index) == [E.FULL_TIME_CELL, E.PART_TIME_CELL, E.OTHER_EMPLOYED_CELL,
                                 "not_employed:18-29", "not_employed:30-44", "not_employed:45-64",
                                 "not_employed:65-74", "not_employed:75+"]
    full = table.loc[E.FULL_TIME_CELL]
    assert (full.n_unweighted, full.n_absent_unweighted) == (500, 50)
    assert full.p_absent == pytest.approx((40 + 3 * 10) / (400 + 3 * 100))
    assert table.loc[E.OTHER_EMPLOYED_CELL, "v_erw_codes"] == "8|11"
    assert table.loc["not_employed:18-29", "v_erw_codes"] == "2|3|5"


def test_other_employed_below_floor_pools_into_part_time():
    table = E.build_absence_by_employment(_prepared(other_absent=20), STUDENT_V_ERW).set_index("cell")
    assert E.OTHER_EMPLOYED_CELL not in table.index
    assert table.loc[E.PART_TIME_CELL, "n_absent_unweighted"] == 35 + 20
    assert table.loc[E.PART_TIME_CELL, "v_erw_codes"] == "8|10|11"


def test_not_employed_bands_pool_upwards_and_tail_joins_previous_group():
    assert E.pool_bands({"18-29": 10, "30-44": 25, "45-64": 40, "65-74": 31, "75+": 5}) == [
        ["18-29", "30-44"], ["45-64"], ["65-74", "75+"]]
    table = E.build_absence_by_employment(_prepared(young_not_employed_absent=5), STUDENT_V_ERW)
    assert "not_employed:18-29..30-44" in set(table["cell"])


def test_full_time_below_floor_raises():
    prepared = _prepared()
    prepared.loc[prepared["erw"] == 9, "absent"] = False
    with pytest.raises(ValueError, match="full_time"):
        E.build_absence_by_employment(prepared, STUDENT_V_ERW)


def test_pool_bands_raises_without_support():
    with pytest.raises(ValueError, match="support floor"):
        E.pool_bands({"18-29": 3})
