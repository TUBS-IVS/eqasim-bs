"""Tests for braunschweig.analysis.popsim_validation.cell_yardstick.

The three number examples of M1, M2 and the slope are the same as in the CleanCensus
implementation of the yardstick, so both implementations of these measures stay equal.
"""
from __future__ import annotations

import logging

import geopandas as gpd
from shapely.geometry import Point

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.population_validation.population_source import PopulationFrames
from braunschweig.analysis.popsim_validation import cell_yardstick as Y
from braunschweig.analysis.popsim_validation import run_popsim_control_validation as RV

AGE = Y.PUBLISHED_AGE_COLUMN
SIZE = Y.PUBLISHED_SIZE_COLUMN
POP = Y.PUBLISHED_POPULATION_COLUMN
HH = Y.PUBLISHED_HOUSEHOLDS_COLUMN


def _cells(ids, ars, *, age, size, pop, hh, size_targets=None):
    frame = pd.DataFrame({
        "cell": ids, Y.ARS_COLUMN: ars, AGE: age, SIZE: size, POP: pop, HH: hh})
    for column in Y.SIZE_TARGET_COLUMNS:
        frame[column] = 0.0
    for column, values in (size_targets or {}).items():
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


def test_rows_city_outside_and_validity():
    persons = pd.DataFrame({
        "cell": ["c1"] * 4 + ["c2"] * 2 + ["c3"] * 2,
        "household_id": ["a", "a", "b", "b", "c", "c", "d", "d"],
        "age": [10, 30, 20, 40, 50, 60, 70, 80]})
    cells = _cells(
        ["c1", "c2", "c3", "c4"],
        ["031010000000", "031010000000", "031580000000", "031580000000"],
        age=[25.5, 55.5, 75.5, 30.0], size=[2.0, 2.0, 2.0, 2.0],
        pop=[4.0, 2.0, 2.0, 4.0], hh=[2.0, 1.0, 1.0, 0.0])
    table = Y.cell_yardstick(persons, cells).set_index("row")
    assert list(table.index) == ["all", "city", "outside"]
    assert list(table.columns) == [
        "m1_years", "m1_small_years", "m2_percent", "slope", "size_target_wape_percent", "cells"]
    # c4 has no published households and no persons: not valid.
    assert table.loc["all", "cells"] == 3
    assert table.loc["city", "cells"] == 2
    assert table.loc["outside", "cells"] == 1
    # Modelled mean age (age + 0.5) equals the published one in every valid cell.
    assert table.loc["all", "m1_years"] == pytest.approx(0.0)


def test_age_error_that_the_offset_cannot_remove():
    # Modelled mean ages: c1 (10 + 30) / 2 + 0.5 = 20.5, c2 (40 + 58) / 2 + 0.5 = 49.5.
    # Published - modelled: c1 23.5 - 20.5 = +3, c2 48.5 - 49.5 = -1. Weights: residents 36 and 12.
    # One offset for both cells: (36 * 3 - 12 * 1) / 48 = 2, which leaves |3 - 2| = 1 and |-1 - 2| = 3.
    # M1 = (36 * 1 + 12 * 3) / 48 = 1.5. Only c2 has at most 10 households: M1-klein = 3.
    # Wrong variants give: no offset 2.5, an offset per cell 0, equal weights (also the modelled
    # persons, 2 and 2) 2, the published households (12 and 6) 16/9.
    persons = pd.DataFrame({"cell": ["c1", "c1", "c2", "c2"], "household_id": ["a", "a", "b", "b"],
                            "age": [10, 30, 40, 58]})
    cells = _cells(["c1", "c2"], ["031010000000"] * 2, age=[23.5, 48.5], size=[3.0, 2.0],
                   pop=[36.0, 12.0], hh=[12.0, 6.0])
    row = Y.cell_yardstick(persons, cells).set_index("row").loc["all"]
    assert row["m1_years"] == pytest.approx(1.5)
    assert row["m1_small_years"] == pytest.approx(3.0)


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
    assert not np.isnan(row["size_target_wape_percent"])  # does not need the age column


def test_region_is_the_study_area_and_a_stray_household_elsewhere_changes_no_row():
    # c2 has size targets but no modelled person, in a study-area Kreis without any modelled home;
    # c3 lies in a Kreis outside the study area. c1 is the only cell with a home in the region.
    persons = pd.DataFrame({"cell": ["c1"], "household_id": ["a"], "age": [30]})
    cells = _cells(["c1", "c2", "c3"], ["031010000000", "031580000000", "032410000000"],
                   age=[30.5] * 3, size=[1.0] * 3, pop=[1.0, 1.0, 5.0], hh=[1.0, 1.0, 5.0],
                   size_targets={Y.SIZE_TARGET_COLUMNS[0]: [1.0, 1.0, 5.0]})
    report = Y.cell_yardstick_report(persons, cells)
    row = report.table.set_index("row").loc["all"]
    # modelled: one household of size 1 in c1, none in c2. |1-1| + |0-1| = 1 over 1 household.
    assert row["size_target_wape_percent"] == pytest.approx(100.0)
    assert row["cells"] == 1            # valid cells need persons: only c1
    assert report.region_cells == 2 and report.cells_without_model == 1

    # Defect caught: one home in a foreign Kreis pulled every cell of that Kreis into the rows.
    stray = pd.DataFrame({"cell": ["c3", "c3", None], "household_id": ["b", "b", "c"], "age": [70, 72, 5]})
    with_stray = Y.cell_yardstick_report(pd.concat([persons, stray], ignore_index=True), cells)
    pd.testing.assert_frame_equal(with_stray.table, report.table)
    assert with_stray.unmatched == {"cells": 1, "persons": 3, "households": 2}
    assert with_stray.outside_region == {"cells": 1, "persons": 2, "households": 1}


def test_nothing_matched_gives_a_not_available_section_and_no_rows():
    persons = pd.DataFrame({"cell": [None, "zz"], "household_id": ["a", "b"], "age": [1, 2]})
    cells = _cells(["c1"], ["031010000000"], age=[15.5], size=[2.0], pop=[2.0], hh=[1.0])
    report = Y.cell_yardstick_report(persons, cells)
    assert report.table.empty and not report.matched
    assert "not available" in Y.markdown_section(report)


def test_unmatched_rate_logged_as_info_when_zero_and_warning_otherwise(caplog):
    cells = _cells(["c1"], ["031010000000"], age=[15.5], size=[2.0], pop=[2.0], hh=[1.0])
    ok = pd.DataFrame({"cell": ["c1"], "household_id": ["a"], "age": [10]})
    with caplog.at_level(logging.INFO):
        Y.cell_yardstick_report(ok, cells)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    caplog.clear()
    bad = pd.DataFrame({"cell": ["c1", None], "household_id": ["a", "b"], "age": [10, 20]})
    with caplog.at_level(logging.INFO):
        Y.cell_yardstick_report(bad, cells)
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("ABOVE" in m for m in warned)   # 50 % unmatched is above the 5 % threshold


def test_cell_of_homes_uses_the_home_point_and_flags_missing_points():
    from pyproj import Transformer

    east, north = 605123.0, 5790456.0
    homes = gpd.GeoDataFrame({"household_id": [7, 8]},
                             geometry=[Point(east, north), None], crs="EPSG:25832")
    cells = Y.cell_of_homes(homes)
    x, y = Transformer.from_crs(25832, 3035, always_xy=True).transform(east, north)
    assert cells.loc["7", "cell"] == f"CRS3035RES100mN{int(y // 100) * 100}E{int(x // 100) * 100}"
    assert cells.loc["8", "cell"] is None


def test_homes_on_a_cell_edge_are_reported_as_cell_ambiguous(tmp_path):
    # The home stage clamps a home onto the edge of its cell; 101 lies on the southern edge, 102
    # 5 mm beyond a western one, 103 in the middle of its cell.
    homes = gpd.GeoDataFrame({"household_id": [101, 102, 103]}, crs="EPSG:3035", geometry=[
        Point(4356050, 3234000), Point(4355999.995, 3234050), Point(4356050, 3234050)])
    persons = pd.DataFrame({"household_id": [101, 102, 103], "age": [30, 30, 30]})
    parquet = tmp_path / "cells.parquet"
    _cells(["CRS3035RES100mN3234000E4356000"], ["031010000000"], age=[30.5], size=[1.0],
           pop=[3.0], hh=[3.0]).to_parquet(parquet)
    section = Y.write_cell_yardstick(persons, homes, parquet, tmp_path)
    line, = [text for text in section.splitlines() if "cell ambiguous" in text]
    assert "2 of 3 households (66.7 %)" in line


def test_write_cell_yardstick_end_to_end_from_a_parquet(tmp_path):
    from pyproj import Transformer

    east, north = 605123.0, 5790456.0
    x, y = Transformer.from_crs(25832, 3035, always_xy=True).transform(east, north)
    cell = f"CRS3035RES100mN{int(y // 100) * 100}E{int(x // 100) * 100}"
    other = "CRS3035RES100mN1E1"
    # Raw names as in the real file: every census column has the hyphen, the published totals and
    # means next to prepared neighbours (POP_TOTAL_100m, *_adj) that must not be read for them, the
    # size columns are fractional control targets; umlaut in the ARS name. The other cell lies
    # outside the study area.
    frame = pd.DataFrame({
        "GITTER_ID_100m": [cell, other],
        "RegionalSchl\u00fcssel_ARS": ["031010000000", "032410000000"],
        "POP_TOTAL_100m": [99.5, 99.5], "POP_TOTAL_100m_adj": [99.6, 99.6],
        AGE: [30.5, 40.0], SIZE: [2.0, 2.0], POP: [2.0, 2.0], HH: [1.0, 1.0],
        HH + "_adj": [99.7, 99.7],
    })
    for column in Y.SIZE_TARGET_COLUMNS:
        frame[column] = 0.0
    frame[Y.SIZE_TARGET_COLUMNS[0]] = [0.5, 7.5]
    frame[Y.SIZE_TARGET_COLUMNS[1]] = [1.25, 7.5]
    parquet = tmp_path / "cells.parquet"
    frame.to_parquet(parquet)
    loaded = Y.load_yardstick_cells(parquet)
    assert set(loaded.columns) >= {"cell", Y.ARS_COLUMN, AGE, SIZE, POP, HH}
    assert loaded[POP].tolist() == [2.0, 2.0] and loaded[HH].tolist() == [1.0, 1.0]

    persons = pd.DataFrame({"household_id": [101, 101], "age": [30, 29]})   # integer ids
    homes = gpd.GeoDataFrame({"household_id": [101]}, geometry=[Point(east, north)],
                             crs="EPSG:25832")
    section = Y.write_cell_yardstick(persons, homes, parquet, tmp_path)
    table = pd.read_csv(tmp_path / "cell_yardstick.csv").set_index("row")
    assert table.loc["all", "cells"] == 1
    assert table.loc["all", "m1_years"] == pytest.approx(0.0)    # (30.5 + 29.5) / 2 = 30 vs 30.5
    assert "Cell yardstick" in section and "03101" in section
    assert "not available" not in section
    # Modelled: one household of size 2. (|0 - 0.5| + |1 - 1.25|) / 1 household.
    assert table.loc["all", "size_target_wape_percent"] == pytest.approx(75.0)

    # Without the published residents the prepared total is no substitute: the column is reported.
    frame.drop(columns=POP).to_parquet(parquet)
    assert f"not available: census column `{POP}`" in Y.write_cell_yardstick(persons, homes, parquet, tmp_path)


@pytest.mark.parametrize("cell_file_exists, sampling_rate", [(True, None), (False, None), (True, 0.25)])
def test_validation_summary_contains_the_yardstick(tmp_path, monkeypatch, caplog, cell_file_exists, sampling_rate):
    # The control evaluation is stubbed to "no targets"; only the way into summary.md is tested.
    homes = gpd.GeoDataFrame({"household_id": [101]}, geometry=[Point(4356050, 3234050)], crs="EPSG:3035")
    frames = PopulationFrames(
        persons=pd.DataFrame({"household_id": [101, 101], "age": [30, 29]}),
        households=pd.DataFrame({"household_id": [101]}), homes=homes, vehicles=None,
        source_kind="run_output", source_path=str(tmp_path), prefix="test_")
    monkeypatch.setattr(RV.PS, "load_population", lambda **kwargs: frames)
    monkeypatch.setattr(RV.spatial, "load_kreise", lambda crs: None)
    monkeypatch.setattr(RV.spatial, "assign_geographies",
                        lambda homes, kreise: homes.assign(ars5="03101", commune_id="03101000"))
    monkeypatch.setattr(RV.CV, "evaluate_all", lambda *args: pd.DataFrame())
    monkeypatch.setattr(RV, "DATA_PATH", str(tmp_path))
    if cell_file_exists:
        parquet = tmp_path / RV.C._PARQUET_SUBPATH
        parquet.parent.mkdir(parents=True)
        _cells(["CRS3035RES100mN3234000E4356000"], ["031010000000"], age=[30.5], size=[2.0],
               pop=[2.0], hh=[1.0]).to_parquet(parquet)

    argv = ["--run-output-dir", str(tmp_path), "--analysis-out", str(tmp_path / "out")]
    if sampling_rate is not None:
        argv += ["--sampling-rate", str(sampling_rate)]
    with caplog.at_level(logging.WARNING):
        RV.run(RV._parse_args(argv))

    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    computed = cell_file_exists and sampling_rate is None
    assert summary.count("## Cell yardstick") == 1
    assert ("not available" in summary) != computed
    assert ("m1_years" in summary) == computed
    assert (tmp_path / "out" / "cell_yardstick.csv").exists() == computed
    if sampling_rate is not None:
        # A sample holds only a part of the households of a cell; the reason is in log and summary.
        assert "sampling rate 0.25" in summary and "sampling rate 0.25" in caplog.text


@pytest.mark.parametrize("rate", ["0", "-0.1", "1.5", "nan", "all"])
def test_sampling_rate_outside_its_range_is_refused(rate, capsys):
    with pytest.raises(SystemExit):
        RV._parse_args(["--sim-cache", "x", "--sampling-rate", rate])
    assert "--sampling-rate" in capsys.readouterr().err
