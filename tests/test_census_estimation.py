"""Annual preparation is opt-in. Test the files the existing stage actually reads."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from braunschweig.analysis.popsim_validation import controls as validation
from braunschweig.data.census import estimation as annual
from braunschweig.popsim import mid, minor_child_targets as children, school_age, stage
from braunschweig.popsim import zensus_employment_age as employment
from braunschweig.popsim.stage.config_keys import (
    KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE, KEY_KREIS_CONTROLS, KEY_STUDENT_EMPLOYMENT_CONCEPT,
    KEY_WORK_DIR,
)
from braunschweig.synthesis.locations import home_residuals


@pytest.fixture
def annual_bundle(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[1]
    doc = annual.config_compose.compose(repo / "configs/base_bs.yml", repo / "configs/overlays/bs_2025.yml")
    cfg = doc["config"]
    release = json.loads((repo / "configs/releases/bs-2025.json").read_text())
    original = annual.bundle_id(release)
    assert cfg[annual.RELEASE] == "bs-2025-" + original
    assert original in doc["working_directory"] and original in cfg[annual.KEY_WORK_DIR]
    monkeypatch.chdir(tmp_path)
    cfg["data_path"] = str(repo / "eqasim-data/data")
    for name in release["prepared_sha256"]:
        release["prepared_sha256"][name] = hashlib.sha256(name.encode()).hexdigest()
    tag = annual.bundle_id(release)
    assert original != tag
    for key in (annual.RELEASE, annual.KEY_CELLS_100M, annual.KEY_CELLS_1KM, KEY_KREIS_CONTROLS, KEY_WORK_DIR):
        cfg[key] = cfg[key].replace(original, tag)
    doc["working_directory"] = doc["working_directory"].replace(original, tag)
    home = Path(cfg[annual.KEY_CELLS_100M]).parent
    (home / "kreis_controls").mkdir(parents=True)
    for name in release["prepared_sha256"]:
        (home / name).write_bytes(name.encode())
    return doc, release, home


def test_production_receipt_rejects_mixed_inputs(annual_bundle):
    doc, release, home = annual_bundle
    cfg = doc["config"]
    annual.check_production(cfg, release)
    for key, value in [(annual.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS, True), (KEY_WORK_DIR, "old"),
                       ("cache_share_export", True)]:
        with pytest.raises(ValueError, match=key):
            annual.check_production(cfg | {key: value}, release)
    for override in [{"cache_share_enabled": True}, {annual.KEY_CELLS_1KM: "old.parquet"},
                     {annual.KEY_KREISE: ["03101"]}, {annual.RELEASE: "unknown"},
                     {annual.KEY_STUDENT_EMPLOYMENT_CONCEPT: False}, {annual.KEY_EMPLOYMENT_GRID: "off"}]:
        with pytest.raises(ValueError):
            annual.check_production(cfg | override, release)
    for override in [{"controls": 0}, {"evidence_sha256": {}}, {"national_release": True},
                     {"source_manifest_sha256": None}, {"decisions_sha256": "0"*64},
                     {"student_table_sha256": "0"*64}]:
        with pytest.raises(ValueError):
            annual.check_production(cfg, release | override)
    students = Path(annual.student_level.STUDENT_LEVEL_TABLE_RELPATH)
    students.parent.mkdir(parents=True)
    rows = (Path(cfg["data_path"]) / students).read_bytes().replace(b"\r\n", b"\n")
    for ending in (b"\n", b"\r\n"):
        students.write_bytes(rows.replace(b"\n", ending))
        annual.check_production(cfg | {"data_path": "."}, release)
    students.write_bytes(b"stale")
    with pytest.raises(ValueError, match="Student employment"):
        annual.check_production(cfg | {"data_path": "."}, release)
    (home / "kreis_controls/kreis_schulabschluss.parquet").write_bytes(b"stale")
    with pytest.raises(ValueError, match="checksum"):
        annual.check_production(cfg, release)


def test_launcher_stops_before_synpp_for_stale_or_missing_tables(annual_bundle, monkeypatch, caplog):
    from braunschweig import logging_setup, resources
    from scripts import run_synpp

    doc, release, home = annual_bundle
    path = Path("annual.yml")
    path.write_text(yaml.safe_dump(doc))
    monkeypatch.setattr(annual, "read_release", lambda: release)
    monkeypatch.setattr(logging_setup, "setup_logging", lambda **kwargs: None)

    class Verified(Exception):
        pass

    def stop_after_check(config):
        raise Verified

    monkeypatch.setattr(resources, "build_report", stop_after_check)
    with caplog.at_level("INFO"), pytest.raises(Verified):
        run_synpp.main([str(path)])
    assert release["source_manifest_sha256"] in caplog.text
    grid = home / "private_100m.parquet"
    grid.write_bytes(b"replaced")
    with pytest.raises(ValueError, match="checksum"):
        run_synpp.main([str(path)])
    release["prepared_sha256"][grid.name] = annual.digest(grid)
    with pytest.raises(ValueError, match=annual.RELEASE):
        run_synpp.main([str(path)])
    release["prepared_sha256"][grid.name] = hashlib.sha256(grid.name.encode()).hexdigest()
    grid.unlink()
    with pytest.raises(FileNotFoundError, match="DATA_LAYOUT"):
        run_synpp.main([str(path)])


def county_inputs(tmp_path, parent):
    """Two census cells, only one of which still appears in the annual grid."""
    data = tmp_path / "braunschweig/popsim"
    data.mkdir(parents=True)
    census = {annual.CELL: ["CRS3035RES100mN3238000E4355000", "CRS3035RES100mN3240000E4355000"],
              "POP_TOTAL_100m_adj": 60.,
              annual.ARS: "031010000000", annual.TWO_PERSON: [3., 1.]}
    for sex in "MF":
        for age in range(101):
            census[f"{sex}_AGE_{age}"] = 5. if age in (16, 25, 35, 45, 55, 65) else 0.
    pd.DataFrame(census).to_parquet(data / "population.parquet")
    square = pd.DataFrame({name: [0.] for name in children.SQUARE_COLUMNS})
    square[annual.PARENT] = parent
    square[children.LONE_PARENT_SOURCES[0]] = 5.
    square.to_parquet(data / "families.parquet")
    pd.DataFrame([("03101", sex, age, n) for sex in "MF"
                  for age, n in zip(employment.KREIS_AGE_CLASSES, (1, 1, 1, 1, 1, 0.5, 0.5))],
                 columns=["region", "sex", "age_class", "employed_persons"]).to_csv(
        data / employment.KREIS_EMPLOYED_BY_AGE_FILE, index=False)
    pd.DataFrame([("03101", f"{lo}_{hi}", 4., 16., .25) for lo, hi in school_age.BANDS],
                 columns=["kreis", "age_band", "n_with", "n_completed", "share_with"]).to_csv(
        school_age.path(tmp_path), index=False)
    pd.DataFrame({"ARS_kreis": ["03101"], "ERWERBSTAT_KURZ_STP__11_M": 30.,
                  "ERWERBSTAT_KURZ_STP__11_W": 24.}).to_parquet(data / "kreis_erwerbsstatus.parquet")
    pd.DataFrame({"ARS_kreis": ["03101"], "SCHULABS_STP__21": 20., "SCHULABS_STP__22": 5.,
                  "SCHULABS_STP__23": 47., "SCHULABS_STP__24": 24.}).to_parquet(
        data / "kreis_schulabschluss.parquet")
    training = {f"BERUFABS_AUSF_STP__{code}": [12.] for code in (2, *range(11, 18))}
    pd.DataFrame({"ARS_kreis": ["03101"], **training}).to_parquet(data / "kreis_berufl_abschluss.parquet")
    return {annual.KEY_CELLS_100M: str(data / "population.parquet"),
            annual.KEY_CELLS_1KM: str(data / "families.parquet"), KEY_KREIS_CONTROLS: str(data),
            KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE: "zensus2022_kreis_by_sex",
            KEY_STUDENT_EMPLOYMENT_CONCEPT: False, "data_path": str(tmp_path)}


def test_private_grid_keeps_private_teen_bands_and_does_not_change_default_run(tmp_path):
    ids = ["CRS3035RES100mN3238000E4355000", "CRS3035RES100mN3238100E4355000"]
    parent = "CRS3035RES1000mN3238000E4355000"
    town = "031010000000"
    fields = {annual.CELL: ids, annual.ARS: town, annual.PARENT: parent, "year": 2025,
              "has_reference_2022": [True, False], "RegioStaR7": [72, 72],
              "POP_TOTAL_100m_adj": [3., 1.], "private_estimate": [2., 1.],
              "outside_estimate": [1., 0.], "M_AGE_15_17_agg": [2., 0.]}
    fields.update({f"private_{sex}_AGE_{age}": 0. for sex in "MF" for age in range(101)})
    fields["private_M_AGE_16"] = [1., 0.]
    fields["private_F_AGE_40"] = [1., 1.]
    fields["Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj"] = [1., 1.]
    raw = "Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter"
    fields[raw + "_adj"] = [8., 7.]
    fields["dwellings"] = [8., 7.]
    fields[annual.BY_TYPE] = [4., 0.]
    fields["reference_2022_" + annual.TWO_PERSON] = [1., 0.]
    squares = pd.DataFrame({name: [0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = parent
    squares[children.COUPLE_SOURCES[0]] = 1.
    units = pd.DataFrame(dict(ars=[town], parent=[parent], households=[2.]), index=["pool"])
    units = units.assign(hh_2=1., hh_3=0., hh_4=0., hh_5=0., hh_6plus=0.,
                         size_6plus_members=0., private_estimate=3., adults=2.)
    keys = pd.DataFrame(dict(cell_id=ids, control_id="pool", parent=parent, ars=town,
                             resolution="1km_within_ars"))
    tables = {"cells_100m": pd.DataFrame(fields), "cells_1km": squares, "control_keys": keys,
              "household_controls": units,
              "with_minors_soft": pd.DataFrame(dict(with_minors_by_size=[1.]), index=units.index)}
    checks = {}
    for name, table in tables.items():
        path = tmp_path / (name + ".parquet")
        table.to_parquet(path)
        checks[path.name] = annual.digest(path)
    manifest = dict(method="district_calibration", year=2025, reference_date="2025-12-31",
                    conflicts=dict(unresolved_cells=0, unassigned_ars=[]), outputs_sha256=checks,
                    release_status="draft", release_blockers=["external_preprocessing"],
                    conflict_status="clear",
                    family_warnings=0, population=dict(private_estimate=3, outside_estimate=1, households=2))
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    base = {"config": {**county_inputs(tmp_path, parent),
                       annual.KEY_METHOD: "popsim_mid", annual.KEY_KREISE: ["03101"],
                       "sampling_rate": 1., "braunschweig.home_residuals": True,
                       annual.KEY_FAMILY_CONTROLS: "minor_child_1km", KEY_WORK_DIR: "original"}}
    output = tmp_path / "annual"
    reference = tmp_path / "census.parquet"
    columns = set(annual.HOME_SIGNAL_COLUMNS)
    historical = pd.DataFrame({key: [1.] for key in columns})
    historical[annual.CELL] = ids[:1]
    historical[raw] = 4.
    historical.to_parquet(reference, index=False)
    report = annual.prepare(tmp_path, output, 2025, base, reference)
    assert report["cells_without_reference"] == 1
    assert report["release_status"] == "draft"
    assert report["conflict_status"] == "clear"
    assert report["release_blockers"] == ["external_preprocessing"]
    assert set(report["missing_optional_income_columns"]) == (
        set(annual.tilt_extra_load_columns(True, [])) - set(map(annual.clean_col_name, fields)))
    restored = pd.read_parquet(output / "private_100m.parquet")
    assert restored[annual.HOME_SIGNAL_COLUMNS[-1]].notna().tolist() == [True, False]
    assert report["pooled_cells"] == 2 and report["with_minors"] == 1
    assert base["config"][KEY_WORK_DIR] == "original"
    assert report["bounded_squares"] == 0
    assert report["reference_families_with_minors"] == 5
    assert report["population_basis"]["production_only_cells"] == 1
    assert report["population_basis"]["two_person_absolute_difference_common_cells"] == 2.
    config = yaml.safe_load((output / "run.yml").read_text())["config"]
    assert not config["cache_share_enabled"] and config[KEY_WORK_DIR] != "original"
    home = home_residuals.read_grid(config[annual.KEY_CELLS_100M], [town])
    assert home.loc[ids[0], "dwellings"] == 4 and pd.isna(home.loc[ids[1], "dwellings"])
    cells = mid.load_control_cells(config[annual.KEY_CELLS_100M], ["M_AGE_15_17_agg"] + [
        f"{sex}_AGE_{age}" for sex in "MF" for age in range(16, 101)])
    context = type("Context", (), {"config": staticmethod(config.__getitem__)})()
    targets = stage._inject_employment_grid_columns(context, cells, True)
    np.testing.assert_allclose(targets.EMPLOYED_M_16_29_agg, [.5, 0])
    np.testing.assert_allclose(targets.EMPLOYED_F_40_49_agg, [.4, .4])
    districts = mid.load_kreis_control_table(config[KEY_KREIS_CONTROLS])
    np.testing.assert_allclose(districts.filter(like="BERUFABS_AUSF_STP__").sum(axis=1), [2.4])
    school = school_age.add_targets(districts, config["data_path"])
    np.testing.assert_allclose(school.school_age_high_40_49, [.4])
    np.testing.assert_allclose(school.school_age_other_completed_40_49, [1.2])
    np.testing.assert_allclose(school.school_age_high_50_59, [0.])
    np.testing.assert_allclose(school.SCHULABS_STP__24, [.6])
    inputs = validation.ValidationInputs("unused", output / "private_100m.parquet",
                                         output / "families_1km.parquet", output / "kreis_controls")
    shares = validation.employed_target(inputs).set_index("category")
    assert shares.loc["employed", "target_share"] == pytest.approx(1.3 / 3)
    grades = validation.schulabschluss_target(inputs).set_index("category")
    assert grades.loc["high", "target_share"] == pytest.approx(.25)
    np.testing.assert_array_equal(cells.POP_TOTAL_100m_adj, [2, 1])
    np.testing.assert_array_equal(cells.M_AGE_15_17_agg, [1, 0])
    assert pd.read_parquet(config[annual.KEY_CELLS_1KM])[children.FAMILY_TABLE_HOUSEHOLDS].sum() == 2
    with pytest.raises(ValueError, match="December"):
        annual.verify(tmp_path, 2024)
    tables["cells_100m"].loc[1, "RegioStaR7"] = np.nan
    path = tmp_path / "cells_100m.parquet"
    tables["cells_100m"].to_parquet(path)
    checks[path.name] = annual.digest(path)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="RegioStaR7"):
        annual.prepare(tmp_path, tmp_path / "bad", 2025, base, reference)
    assert not (tmp_path / "bad").exists()
    (tmp_path / "control_keys.parquet").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        annual.verify(tmp_path, 2025)


def test_education_uses_the_dominant_county_of_each_square_but_jobs_use_cell_counties():
    grid = pd.DataFrame({
        annual.CELL: [f"CRS3035RES100mN{north}E4355000" for north in (3238000, 3238100, 3239000)],
        annual.ARS: ["031010000000", "031020000000", "031020000000"],
        "POP_TOTAL_100m_adj": [9., 3., 12.], "M_AGE_55": [9., 3., 12.]})
    raw, resolved, changes = annual.county_populations(grid, ["03101", "03102"], ["M_AGE_55"])
    assert raw.M_AGE_55.tolist() == [9., 15.]
    assert resolved.M_AGE_55.tolist() == [12., 12.]
    assert changes == {"cells": 1, "persons": 3.}


@pytest.mark.parametrize("defect", ["employment", "completed", "vocational", "missing age", "missing sex"])
def test_impossible_or_incomplete_census_rates_stop_preparation(tmp_path, defect):
    options = county_inputs(tmp_path, "A")
    options[annual.KEY_KREISE] = ["03101"]
    data = tmp_path / "braunschweig/popsim"
    if defect == "employment":
        path = data / "kreis_erwerbsstatus.parquet"
        levels = pd.read_parquet(path)
        levels["ERWERBSTAT_KURZ_STP__11_M"] = 61.
        levels.to_parquet(path)
    elif defect == "completed":
        path = school_age.path(tmp_path)
        degrees = pd.read_csv(path, dtype={"kreis": str})
        degrees.loc[0, ["n_with", "n_completed"]] = [6., 24.]
        degrees.to_csv(path, index=False)
    elif defect == "vocational":
        path = data / "kreis_berufl_abschluss.parquet"
        training = pd.read_parquet(path)
        training["BERUFABS_AUSF_STP__2"] = 37.
        training.to_parquet(path)
    elif defect == "missing age":
        path = data / employment.KREIS_EMPLOYED_BY_AGE_FILE
        pd.read_csv(path, dtype={"region": str}).iloc[1:].to_csv(path, index=False)
    else:
        path = data / "population.parquet"
        frame = pd.read_parquet(path)
        frame.loc[0, "F_AGE_55"] = np.nan
        frame.to_parquet(path)
    with pytest.raises(ValueError, match="03101"):
        grid = pd.read_parquet(data / "population.parquet").iloc[:1]
        annual.county_targets(options, grid, 2025, grid[annual.TWO_PERSON])


def test_no_student_deduction_without_an_employment_grid(tmp_path):
    options = county_inputs(tmp_path, "A")
    options[annual.KEY_KREISE] = ["03101"]
    options[annual.KEY_EMPLOYMENT_GRID] = "off"
    options[KEY_STUDENT_EMPLOYMENT_CONCEPT] = True
    grid = pd.read_parquet(tmp_path / "braunschweig/popsim/population.parquet").iloc[:1]
    _, _, audit = annual.county_targets(options, grid, 2025, grid[annual.TWO_PERSON])
    employed = [row for row in audit if row["control"] == "employed"]
    assert employed and all(row["net_target"] == row["target"] for row in employed)


def test_missing_required_home_signal_still_stops_the_import(tmp_path):
    reference = tmp_path / "census.parquet"
    pd.DataFrame({annual.CELL: ["A"], **{c: 1. for c in annual.HOME_SIGNAL_COLUMNS}}).to_parquet(reference)
    with pytest.raises(ValueError, match="Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume"):
        annual.add_reference(pd.DataFrame(), pd.DataFrame(), reference)


def test_absent_family_split_is_reported_without_repeating_a_pool():
    squares = pd.DataFrame({name: [0., 0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = ["A", "B"]
    squares[children.COUPLE_SOURCES[0]] = [2., 0.]
    units = pd.DataFrame(dict(parent=["A", "A", "B"], households=[4., 1., 2.]))
    units = units.assign(hh_2=0., hh_3=[1., 0., 1.], hh_4=0., hh_5=0., hh_6plus=0.,
                         size_6plus_members=0., private_estimate=[6.,1.,4.], adults=[5.,1.,3.])
    soft = pd.DataFrame(dict(with_minors_by_size=[1., 0., 1.]))
    result, report = annual.family_grid(squares, units, soft)
    assert result[children.COUPLE_SOURCES[0]].tolist() == [1., 1.]
    assert report == dict(reference_families_with_minors=2., missing_reference_squares=0,
                          squares=2, regional_split_rate=.5, regional_split_warning=True,
                          regional_split_squares=1, regional_split_households=1.,
                          regional_within_type={kind: dict(squares=0, households=0.)
                                                for kind in ("one_adult", "multi_adult")},
                          with_minors=2., bounded_squares=0)
    with pytest.raises(ValueError, match="Misaligned"):
        annual.family_grid(squares, units, soft.iloc[::-1])
    result, report = annual.family_grid(squares.iloc[:1], units, soft)
    assert report["missing_reference_squares"] == report["regional_split_squares"] == 1
    assert result[children.COUPLE_SOURCES[0]].tolist() == [1., 1.]


def test_family_split_never_asks_a_two_person_household_for_two_adults_and_a_child():
    units = pd.DataFrame(dict(hh_2=[2.,0.], hh_3=[1.,1.], hh_4=0., hh_5=0., hh_6plus=0.,
                              size_6plus_members=0., private_estimate=[7.,3.], adults=[4.,1.]))
    low, high = annual.multi_bounds(units, pd.Series([3., 1.]))
    np.testing.assert_array_equal(low, [1.,0.])
    np.testing.assert_array_equal(high, [1.,0.])


def test_partial_family_fallback_is_distinct_from_an_empty_square():
    squares = pd.DataFrame({name: [0., 0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = ["A", "B"]
    squares[children.COUPLE_SOURCES[0]] = [1., 0.]
    squares[children.LONE_PARENT_SOURCES[0]] = [0., 1.]
    units = pd.DataFrame(dict(parent=["A", "B"], households=1., hh_2=[1., 0.], hh_3=[0., 1.],
                              hh_4=0., hh_5=0., hh_6plus=0., size_6plus_members=0.,
                              private_estimate=[2., 3.], adults=[1., 2.]))
    soft = pd.DataFrame(dict(with_minors_by_size=[1., 1.]))
    _, report = annual.family_grid(squares, units, soft)
    assert report["regional_split_squares"] == 0
    for kind in ("one_adult", "multi_adult"):
        assert report["regional_within_type"][kind] == dict(squares=1, households=1.)
