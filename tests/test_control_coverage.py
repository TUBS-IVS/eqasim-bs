"""Which controls the PopulationSim validation measured, and why it did not measure the others (#771).

The validators used to skip a control whose person column is missing and say so only in the log. The coverage table
names every control with a target, whether it was measured and the reason if not. Most of what is tested here is the
guard that every declared column reaches the validator from a real run output, and the reasons in the run report.
"""
from __future__ import annotations

import dataclasses
import io
import logging
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.analysis.population_validation import control_validation as CV  # noqa: E402
from braunschweig.analysis.population_validation import controls as GENERAL  # noqa: E402
from braunschweig.analysis.population_validation.controls import Control  # noqa: E402
from braunschweig.analysis.population_validation.population_source import PopulationFrames  # noqa: E402
from braunschweig.analysis.population_validation.run_population_validation import (  # noqa: E402
    STUDENT_FIT_PERSON_COLUMNS)
from braunschweig.analysis.popsim_validation import controls as C  # noqa: E402
from braunschweig.analysis.popsim_validation import run_popsim_control_validation as RV  # noqa: E402
from braunschweig.popsim.control_spec import FAMILY_CONTROLS_MINOR_CHILD_1KM, FAMILY_CONTROLS_MODES  # noqa: E402
from braunschweig.population import check_attributes as check  # noqa: E402
from synthesis.output import (  # noqa: E402
    PERSON_OPTIONAL_OUTPUT_COLUMNS, select_household_output_columns, select_person_output_columns)

ARS = "031010000000"


def _persons():
    """Five persons in three households with every column any popsim control needs, each realisable."""
    return pd.DataFrame({
        "person_id": [1, 2, 3, 4, 5], "household_id": [1, 1, 1, 2, 3],
        "age": [40, 38, 10, 70, 30], "sex": ["male", "female", "male", "female", "male"],
        "household_size": [3, 3, 3, 1, 1], "housing_tenure": ["owner", "owner", "owner", "renter", "renter"],
        "hh_type5": ["paar_mit_kind"] * 3 + ["einpersonen"] * 2,
        "building_type_3class": ["mehrfamilienhaus"] * 3 + ["sonstiges"] * 2,
        "P_TAET": [1, 1, 9, 7, 1], "bildung1": [3, 3, 2, 4, 3], "bildung2": [1, 2, 5, 3, 1],
        "RegionalSchlussel_ARS": [ARS] * 5})


def _frames(persons, tmp_path):
    households = persons.drop_duplicates("household_id")[["household_id"]]
    homes = gpd.GeoDataFrame({"household_id": households["household_id"].to_numpy()}, crs="EPSG:3035",
                             geometry=[Point(4356050 + 100 * i, 3234050) for i in range(len(households))])
    return PopulationFrames(persons=persons, households=households, homes=homes, vehicles=None,
                            source_kind="run_output", source_path=str(tmp_path), prefix="test_")


def _geo(persons):
    return pd.DataFrame({"household_id": persons["household_id"].unique(), "ars5": "03101", "commune_id": "03101000"})


def _measured(control, frames, geo):
    """True when the extractor returns rows; an extractor that raises for the missing column counts as not measured."""
    try:
        return not control.realized(frames, geo).empty
    except (KeyError, ValueError):
        return False


def _uniform_target(categories):
    def target(data_path):
        return pd.DataFrame({"geo_id": "03101", "category": list(categories),
                             "target_share": 1.0 / len(categories)})
    return target


# --------------------------------------------------------------------------- the guard of the issue


@pytest.mark.parametrize("family_controls", FAMILY_CONTROLS_MODES)
def test_every_popsim_control_is_measurable_from_the_run_output(family_controls):
    registry = C.build_registry("unused", family_controls=family_controls)
    assert all(control.required_person_columns for control in registry), (
        "a control without declared person columns would never be reported as 'missing column(s)'")
    needed = {column for control in registry for column in control.required_person_columns}
    needed |= set(STUDENT_FIT_PERSON_COLUMNS)
    # The household columns are read from households.csv, which the household writer builds from the frame that
    # holds them: a column that select_household_output_columns drops is not reachable.
    reachable = (set(select_person_output_columns(PERSON_OPTIONAL_OUTPUT_COLUMNS, "is_urban_resident"))
                 | set(check.CHECK_ATTRIBUTE_COLUMNS)
                 | set(select_household_output_columns(check.HOUSEHOLD_CHECK_COLUMNS)))
    assert needed <= reachable, f"no run output carries {sorted(needed - reachable)}"


def test_declared_columns_are_the_ones_the_extractors_need():
    persons = _persons()
    frames, geo = _frames(persons, Path(".")), _geo(persons)
    for control in C.build_registry("unused", family_controls=FAMILY_CONTROLS_MINOR_CHILD_1KM):
        assert _measured(control, frames, geo), f"{control.name} returns nothing on a complete persons table"
        for column in control.required_person_columns:
            without = dataclasses.replace(frames, persons=persons.drop(columns=column))
            assert not _measured(control, without, geo), (
                f"{control.name} still measures without {column}: the declaration is too wide")
        # The converse: a column the extractor needs but the control does not declare would be missed by the
        # drop loop above, so drop everything else and see that the declared columns alone suffice.
        declared = list(control.required_person_columns)
        only = dataclasses.replace(frames, persons=persons[declared])
        assert _measured(control, only, geo), f"{control.name} needs more than its declared {declared}"


# --------------------------------------------------------------------------- the run report


def _popsim_run(tmp_path, monkeypatch, *, check_columns=None):
    """Full ``run()`` of the PopulationSim validation on a tiny population; targets are fixed uniform shares."""
    persons = _persons()
    frames = _frames(persons[["person_id", "household_id", "age", "sex"]], tmp_path)
    frames = dataclasses.replace(frames, households=persons.drop_duplicates("household_id")[
        ["household_id", "household_size", "housing_tenure"]])
    if check_columns is not None:
        check.write_check_table(persons.assign(**check_columns), tmp_path, "test_")
    monkeypatch.setattr(RV.PS, "load_population", lambda **kwargs: frames)
    monkeypatch.setattr(RV.spatial, "load_kreise", lambda crs: None)
    monkeypatch.setattr(RV.spatial, "assign_geographies",
                        lambda homes, kreise: homes.assign(ars5="03101", commune_id="03101000"))
    monkeypatch.setattr(RV, "DATA_PATH", str(tmp_path))
    real_registry = RV.C.build_registry
    monkeypatch.setattr(RV.C, "build_registry", lambda *args, **kwargs: [
        dataclasses.replace(control, target=_uniform_target(control.categories))
        for control in real_registry(*args, **kwargs)])
    out = tmp_path / "out"
    report = RV.run(RV._parse_args(["--run-output-dir", str(tmp_path), "--analysis-out", str(out)]))
    return report, out


def test_run_reports_measured_share_and_reasons(tmp_path, monkeypatch):
    report, out = _popsim_run(tmp_path, monkeypatch)
    coverage = report["control_coverage"]
    assert (coverage["measured"], coverage["expected"]) == (6, 11)
    assert coverage["share"] == pytest.approx(6 / 11)
    reasons = {row["control"]: row["reason"] for row in coverage["not_measured"]}
    assert set(reasons) == {"household_type", "building_type", "employed", "schulabschluss", "beruflabschluss"}
    assert reasons["household_type"] == "missing column(s): hh_type5"
    assert reasons["employed"] == "missing column(s): P_TAET, RegionalSchlussel_ARS"
    assert "Controls measured: 6 of 11 (54.5 %)" in (out / "summary.md").read_text(encoding="utf-8")
    table = pd.read_csv(out / "control_coverage.csv", keep_default_na=False)
    assert len(table) == 11 and list(table.columns) == [
        "control", "family", "measured", "reason", "persons_with_empty_values"]

    # With the check table beside the persons every control is measured.
    table_columns = {column: _persons()[column].to_numpy() for column in check.CHECK_ATTRIBUTE_COLUMNS}
    (tmp_path / "with_table").mkdir()
    report, out = _popsim_run(tmp_path / "with_table", monkeypatch, check_columns=table_columns)
    assert (report["control_coverage"]["measured"], report["control_coverage"]["expected"]) == (11, 11)
    assert report["control_coverage"]["not_measured"] == []
    assert report["control_coverage"]["empty_values"] == []
    # Every PopulationSim control declares its columns, so the empty-value count is checked for all of them.
    assert report["control_coverage"]["empty_values_not_checked"] == []
    assert "Controls measured: 11 of 11 (100.0 %)" in (out / "summary.md").read_text(encoding="utf-8")


def test_all_empty_column_is_not_measured(tmp_path, monkeypatch):
    table_columns = {column: _persons()[column].to_numpy() for column in check.CHECK_ATTRIBUTE_COLUMNS}
    table_columns["hh_type5"] = np.full(5, np.nan)
    report, _ = _popsim_run(tmp_path, monkeypatch, check_columns=table_columns)
    reasons = {row["control"]: row["reason"] for row in report["control_coverage"]["not_measured"]}
    assert reasons == {"household_type": CV.REASON_NO_COMPARABLE_ROWS}


@pytest.mark.parametrize("empty_rows, line", [
    ([0], "- empty values: `employed` (1 of 5 persons, 20.0 %)"),
    ([0, 1, 2, 3, 4], "- empty values: `employed` (5 of 5 persons, 100.0 %)"),
])
def test_empty_values_in_a_declared_column_are_reported_though_measured(tmp_path, monkeypatch, empty_rows, line):
    # An empty P_TAET is classed as not employed, so `employed` still has rows: it counts as measured (the meaning
    # of "measured" is unchanged), and the empty values are reported next to it.
    table_columns = {column: _persons()[column].to_numpy() for column in check.CHECK_ATTRIBUTE_COLUMNS}
    status = table_columns["P_TAET"].astype(float)
    status[empty_rows] = np.nan
    table_columns["P_TAET"] = status
    report, out = _popsim_run(tmp_path, monkeypatch, check_columns=table_columns)
    coverage = report["control_coverage"]
    assert (coverage["measured"], coverage["expected"], coverage["not_measured"]) == (11, 11, [])
    count = len(empty_rows)
    assert coverage["empty_values"] == [{"control": "employed", "persons": count, "share": count / 5}]
    assert line in (out / "summary.md").read_text(encoding="utf-8").splitlines()
    table = pd.read_csv(out / "control_coverage.csv", keep_default_na=False).set_index("control")
    assert table["persons_with_empty_values"].to_dict() == {
        name: (count if name == "employed" else 0) for name in table.index}


# --------------------------------------------------------------------------- the coverage functions


@pytest.mark.parametrize("target_kreise", [["3101"], []], ids=["key_without_leading_zero", "empty_target"])
def test_reason_names_the_target_side_when_no_target_matches(target_kreise):
    """Usable realised values with no target of the same Kreis: the reason must not blame the population alone."""
    persons = _persons()
    control = Control(
        "employed", "census", "kreis", ("a",),
        lambda frames, geo: pd.DataFrame({"geo_id": ["03101"], "category": ["a"], "synthetic_count": [5]}),
        lambda data_path: pd.DataFrame({"geo_id": pd.Series(target_kreise, dtype=object),
                                        "category": pd.Series(["a"] * len(target_kreise), dtype=object),
                                        "target_share": pd.Series([1.0] * len(target_kreise), dtype=float)}),
        required_person_columns=("P_TAET",))
    long = CV.evaluate_all([control], _frames(persons, Path(".")), _geo(persons), "unused")
    coverage = CV.control_coverage([control], long, persons)
    assert not coverage.loc[0, "measured"]
    assert "no matching target" in coverage.loc[0, "reason"]


def _control(name, *, target, required=()):
    return Control(name, "census", "kreis", ("a",), lambda frames, geo: pd.DataFrame(), target,
                   required_person_columns=tuple(required))


def test_nothing_measurable_still_reports_zero():
    persons = _persons()
    registry = [_control("one", target=_uniform_target("a"), required=("hh_type5",)),
                _control("two", target=_uniform_target("a"))]
    # evaluate_all returns a frame without any column when nothing was measured.
    nothing = pd.DataFrame()
    coverage = CV.control_coverage(registry, nothing, persons.drop(columns="hh_type5"))
    report = CV.coverage_report(coverage, len(persons))
    assert (report["measured"], report["expected"], report["share"]) == (0, 2, 0.0)
    assert [row["reason"] for row in report["not_measured"]] == [
        "missing column(s): hh_type5", CV.REASON_COLUMNS_NOT_DECLARED]
    assert report["empty_values"] == []
    assert report["empty_values_not_checked"] == ["two"]
    assert "Controls measured: 0 of 2 (0.0 %)" in "\n".join(CV.coverage_markdown(coverage, len(persons)))

    # Descriptive controls (no target) are not expected: with only those, there is no share.
    descriptive = CV.coverage_report(CV.control_coverage([_control("d", target=None)], nothing, persons), len(persons))
    assert (descriptive["measured"], descriptive["expected"], descriptive["share"]) == (0, 0, None)
    assert descriptive["not_measured"] == []
    assert CV.coverage_markdown(CV.control_coverage([], nothing, persons), len(persons))


def test_controls_without_declared_columns_are_not_checked_for_empty_values(caplog):
    # The general registry declares no columns: a count of 0 there would claim a check that never happened.
    persons = _persons()
    registry = [control for control in GENERAL.build_registry("eqasim-data/data") if control.target is not None]
    assert registry and not any(control.required_person_columns for control in registry)
    coverage = CV.control_coverage(registry, pd.DataFrame(), persons)
    assert coverage["persons_with_empty_values"].isna().all()
    report = CV.coverage_report(coverage, len(persons))
    assert report["empty_values"] == []
    assert report["empty_values_not_checked"] == list(coverage["control"])
    lines = CV.coverage_markdown(coverage, len(persons))
    assert f"- empty values not checked: {len(registry)} control(s) without declared columns" in lines
    with caplog.at_level(logging.INFO):
        CV.log_coverage({**report, "measured": report["expected"], "not_measured": []}, "test")
    message = caplog.records[-1].getMessage()
    assert f"empty values: not checked for {len(registry)} of {len(registry)} controls" in message
    assert "empty values in: none" not in message
    # Not checked alone is no reason to warn.
    assert caplog.records[-1].levelno == logging.INFO

    # A declaring control with a clean column is checked and gets a 0; a blank cell stays blank in the CSV.
    mixed = CV.control_coverage([_control("declared", target=_uniform_target("a"), required=("age",)),
                                 _control("undeclared", target=_uniform_target("a"))], pd.DataFrame(), persons)
    buffer = io.StringIO()
    mixed.to_csv(buffer, index=False)
    assert buffer.getvalue().splitlines()[1:] == [
        f"declared,census,False,{CV.REASON_NO_COMPARABLE_ROWS},0",
        f"undeclared,census,False,{CV.REASON_COLUMNS_NOT_DECLARED},"]
    assert pd.read_csv(io.StringIO(buffer.getvalue()))["persons_with_empty_values"].isna().tolist() == [False, True]
