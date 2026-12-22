"""Tests for braunschweig.analysis.popsim_validation.cell_yardstick.

The three number examples are the same as in the CleanCensus implementation of the yardstick,
so both implementations stay equal.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.popsim_validation import cell_yardstick as Y

AGE = Y.PUBLISHED_AGE_COLUMN
SIZE = Y.PUBLISHED_SIZE_COLUMN
POP = Y.PUBLISHED_POPULATION_COLUMN
HH = Y.PUBLISHED_HOUSEHOLDS_COLUMN


def _cells(ids, ars, *, age, size, pop, hh, size_counts=None):
    frame = pd.DataFrame({
        "cell": ids, Y.ARS_COLUMN: ars, AGE: age, SIZE: size, POP: pop, HH: hh})
    for column in Y.PUBLISHED_SIZE_CLASS_COLUMNS:
        frame[column] = 0.0
    for column, values in (size_counts or {}).items():
        frame[column] = values
    return frame


def test_weighted_age_error_after_offset():
    m1, _ = Y._m1(np.array([40.0, 50.0]), np.array([41.0, 49.0]), np.array([3.0, 1.0]))
    assert m1 == pytest.approx(0.75)


def test_household_size_error_percent():
    value = Y._m2(np.array([30 / 15, 20 / 10]), np.array([2.2, 2.0]), np.array([15.0, 10.0]))
    assert value == pytest.approx(5.6604, abs=1e-4)


def test_slope_of_published_on_modelled_age():
    slope = Y._slope(np.array([40.0, 50.0, 60.0]), np.array([38.0, 50.0, 62.0]),
                     np.array([1.0, 1.0, 1.0]))
    assert slope == pytest.approx(1.2)


def test_noise_floor_of_single_households():
    # Every cell holds exactly one household of size 1: published is 3 with 1/3, else 0.
    ids = ["c1", "c2"]
    persons = pd.DataFrame({"cell": ids, "household_id": ["a", "b"], "age": [30, 40]})
    cells = _cells(ids, ["031010000000"] * 2, age=[30.0, 40.0], size=[1.0, 1.0],
                   pop=[1.0, 1.0], hh=[1.0, 1.0])
    table = Y.cell_yardstick(persons, cells).set_index("row")
    assert table.loc["all", "size_noise_floor_percent"] == pytest.approx(133.33, abs=0.01)
    # published size counts are all 0 -> |0 - 1| / 1 per cell
    assert table.loc["all", "size_wape_percent"] == pytest.approx(100.0)


def test_rows_city_outside_and_validity():
    persons = pd.DataFrame({
        "cell": ["c1"] * 4 + ["c2"] * 2 + ["c3"] * 2,
        "household_id": ["a", "a", "b", "b", "c", "c", "d", "d"],
        "age": [10, 30, 20, 40, 50, 60, 70, 80]})
    cells = _cells(
        ["c1", "c2", "c3", "c4"],
        ["031010000000", "031010000000", "031560000000", "031560000000"],
        age=[25.5, 55.5, 75.5, 30.0], size=[2.0, 2.0, 2.0, 2.0],
        pop=[4.0, 2.0, 2.0, 4.0], hh=[2.0, 1.0, 1.0, 0.0])
    table = Y.cell_yardstick(persons, cells).set_index("row")
    assert list(table.index) == ["all", "city", "outside"]
    assert list(table.columns) == [
        "m1_years", "m1_small_years", "m2_percent", "slope", "size_wape_percent",
        "size_noise_floor_percent", "cells"]
    # c4 has no published households and no persons: not valid.
    assert table.loc["all", "cells"] == 3
    assert table.loc["city", "cells"] == 2
    assert table.loc["outside", "cells"] == 1
    # Modelled mean age (age + 0.5) equals the published one in every valid cell.
    assert table.loc["all", "m1_years"] == pytest.approx(0.0)


def test_cell_with_many_people_outside_private_households_is_not_valid():
    persons = pd.DataFrame({"cell": ["c1"] * 2, "household_id": ["a", "a"], "age": [10, 20]})
    # 40 people published, 1 household of 2 = 2 in private households: 38 > 10 outside.
    cells = _cells(["c1"], ["031010000000"], age=[15.5], size=[2.0], pop=[40.0], hh=[1.0])
    assert Y.cell_yardstick(persons, cells).set_index("row").loc["all", "cells"] == 0


def test_unmatched_cells_are_counted_and_logged(caplog):
    persons = pd.DataFrame({
        "cell": ["c1", "c1", "zz", "zz", "zz"], "household_id": ["a", "a", "b", "b", "c"],
        "age": [10, 20, 30, 40, 50]})
    cells = _cells(["c1"], ["031010000000"], age=[15.5], size=[2.0], pop=[2.0], hh=[1.0])
    with caplog.at_level(logging.WARNING):
        report = Y.cell_yardstick_report(persons, cells)
    assert report.unmatched == {"cells": 1, "persons": 3, "households": 2}
    assert "unmatched" in caplog.text
    assert "3" in Y.markdown_section(report)


def test_missing_census_column_is_reported():
    persons = pd.DataFrame({"cell": ["c1"] * 2, "household_id": ["a", "a"], "age": [10, 20]})
    cells = _cells(["c1"], ["031010000000"], age=[15.5], size=[2.0], pop=[2.0], hh=[1.0])
    cells = cells.drop(columns=[AGE])
    report = Y.cell_yardstick_report(persons, cells)
    text = Y.markdown_section(report)
    assert AGE in text and "not available" in text
    row = report.table.set_index("row").loc["all"]
    assert np.isnan(row["m1_years"]) and np.isnan(row["slope"])
    assert row["cells"] == 1
    assert not np.isnan(row["size_wape_percent"])  # does not need the age column


def test_cell_of_persons_from_column_or_household_id():
    with_column = pd.DataFrame({"ZENSUS100m": ["x"], "household_id": ["y_1_0"]})
    assert list(Y.cell_of_persons(with_column)) == ["x"]
    from_id = pd.DataFrame({"household_id": ["CRS3035RES100mN1E2_55_0"]})
    assert list(Y.cell_of_persons(from_id)) == ["CRS3035RES100mN1E2"]
