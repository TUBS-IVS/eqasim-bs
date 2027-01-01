"""Annual preparation is opt-in. Test the files the existing stage actually reads."""

import hashlib
import json
import logging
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
    KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE, KEY_KREIS_CONTROLS, KEY_PRIVATE_HOUSEHOLDS_ONLY, KEY_STUDENT_EMPLOYMENT_CONCEPT,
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
    monkeypatch.setattr(annual, "EMPLOYMENT_TABLE",
                        release["prepared_sha256"]["kreis_controls/kreis_erwerbsstatus.parquet"])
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


@pytest.mark.parametrize("key, value", [
    ("building_type_control", "own_dwelling"),
    ("seed_resolve_vocational_degree", False),
    ("seed_resolve_vocational_degree", 1),
    ("lone_parent_further_adult_share", 0.0),
    ("lone_parent_further_adult_share", "0.27"),
])
def test_annual_profile_preserves_mid_definitions(annual_bundle, key, value):
    doc, release, _ = annual_bundle
    with pytest.raises(ValueError, match=key):
        annual.check_production(doc["config"] | {"braunschweig.population.popsim." + key: value}, release)


def test_release_requires_reviewed_employment_factors_and_corresponding_output(annual_bundle):
    doc, release, _ = annual_bundle
    for wrong in (None, "0" * 64):
        edited = dict(release, employment_change_sha256=wrong)
        if wrong is None:
            del edited["employment_change_sha256"]
        with pytest.raises(ValueError, match="employment change"):
            annual.check_production(doc["config"], edited)
    edited = dict(release, prepared_sha256=release["prepared_sha256"] | {
        "kreis_controls/kreis_erwerbsstatus.parquet": "0" * 64})
    with pytest.raises(ValueError, match="employment change"):
        annual.check_production(doc["config"], edited)


def test_production_receipt_rejects_mixed_inputs(annual_bundle):
    doc, release, home = annual_bundle
    assert release["baseline_version"] == "cleancensus_2022"
    assert release["household_anchor"] == "anchored-change"
    cfg = doc["config"]
    annual.check_production(cfg, release)
    for key, value in [(annual.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS, True), (KEY_PRIVATE_HOUSEHOLDS_ONLY, True), (KEY_WORK_DIR, "old"),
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
    from braunschweig import logging_setup, provenance, resources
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

    # The checked input is written into the run provenance, before any stage runs.
    write = provenance.log_and_write_run_provenance

    def stop_after_provenance(*args, **kwargs):
        raise Verified(write(*args, **kwargs))

    with monkeypatch.context() as patch:
        patch.setattr(resources, "build_report", lambda config: None)
        patch.setattr(resources, "enforce_report", lambda report: None)
        patch.setattr(provenance, "log_and_write_run_provenance", stop_after_provenance)
        with pytest.raises(Verified) as stopped:
            run_synpp.main([str(path)])
    assert stopped.value.args[0]["regional_input"] == {
        "release": doc["config"][annual.RELEASE], "manifest_sha256": release["source_manifest_sha256"]}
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


OUTSIDE = "Pers_ausserhalb_HH_100m-Gitter"
AGE_COLUMNS = [f"{sex}_AGE_{age}" for sex in "MF" for age in range(101)]


def county_inputs(tmp_path, parent, codes=("03101",)):
    """Two census cells, only one of which still appears in the annual grid.

    Every county of ``codes`` gets the same county tables. Nobody lives outside private households
    until a test adds such residents with :func:`add_outside`.
    """
    data = tmp_path / "braunschweig/popsim"
    data.mkdir(parents=True)
    census = {annual.CELL: ["CRS3035RES100mN3238000E4355000", "CRS3035RES100mN3240000E4355000"],
              "POP_TOTAL_100m_adj": 60., OUTSIDE: 0.,
              annual.ARS: "031010000000", annual.TWO_PERSON: [3., 1.]}
    # 65 and 69 lie in one school band and one grid group, but in two published employment classes.
    # Age 15 belongs to the class 15-19 and to the degrees, but not to the grid group 16-29.
    residents = {15: 2., 16: 3., 25: 5., 35: 5., 45: 5., 55: 5., 65: 2.5, 69: 2.5}
    census.update({f"{sex}_AGE_{age}": residents.get(age, 0.) for sex in "MF" for age in range(101)})
    pd.DataFrame(census).to_parquet(data / "population.parquet")
    square = pd.DataFrame({name: [0.] for name in children.SQUARE_COLUMNS})
    square[annual.PARENT] = parent
    square[children.LONE_PARENT_SOURCES[0]] = 5.
    square.to_parquet(data / "families.parquet")
    pd.DataFrame([(code, sex, age, n) for code in codes for sex in "MF"
                  for age, n in zip(employment.KREIS_AGE_CLASSES, (1, 1, 1, 1, 1, 0.5, 0.5))],
                 columns=["region", "sex", "age_class", "employed_persons"]).to_csv(
        data / employment.KREIS_EMPLOYED_BY_AGE_FILE, index=False)
    pd.DataFrame([(code, f"{lo}_{hi}", 4., 16., .25) for code in codes for lo, hi in school_age.BANDS],
                 columns=["kreis", "age_band", "n_with", "n_completed", "share_with"]).to_csv(
        school_age.path(tmp_path), index=False)
    pd.DataFrame({"ARS_kreis": codes, "ERWERBSTAT_KURZ_STP__11_M": 30.,
                  "ERWERBSTAT_KURZ_STP__11_W": 24.}).to_parquet(data / "kreis_erwerbsstatus.parquet")
    pd.DataFrame({"ARS_kreis": codes, "SCHULABS_STP__21": 20., "SCHULABS_STP__22": 5.,
                  "SCHULABS_STP__23": 47., "SCHULABS_STP__24": 24.}).to_parquet(
        data / "kreis_schulabschluss.parquet")
    training = {f"BERUFABS_AUSF_STP__{code}": 12. for code in (2, *range(11, 18))}
    pd.DataFrame({"ARS_kreis": codes, **training}).to_parquet(data / "kreis_berufl_abschluss.parquet")
    return {annual.KEY_CELLS_100M: str(data / "population.parquet"),
            annual.KEY_CELLS_1KM: str(data / "families.parquet"), KEY_KREIS_CONTROLS: str(data),
            KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE: "zensus2022_kreis_by_sex",
            KEY_STUDENT_EMPLOYMENT_CONCEPT: False, "data_path": str(tmp_path),
            annual.KEY_KREISE: list(codes)}


def add_outside(private, persons):
    """A census-style grid: the ``private`` residents plus ``persons`` = {(row, age column): count}."""
    grid = private.copy()
    for (row, column), count in persons.items():
        for name in (column, OUTSIDE, "POP_TOTAL_100m_adj"):
            grid.loc[row, name] += count
    return grid


def two_counties(path):
    """Private residents of three cells. The second belongs to 03102 but its square is dominated by 03101."""
    private = pd.concat([pd.read_parquet(path).iloc[:1]] * 3, ignore_index=True)
    private[annual.CELL] = [f"CRS3035RES100mN{north}E4355000" for north in (3238000, 3238100, 3240000)]
    private[annual.ARS] = ["031010000000", "031020000000", "031020000000"]
    scaled = [*AGE_COLUMNS, "POP_TOTAL_100m_adj"]
    private[scaled] = private[scaled].mul([2., 1., 2.], axis=0)
    return private


def raw_annual(private, persons=()):
    """The raw export frame behind the ``private`` grid, with ``persons`` outside private households."""
    ages = private[AGE_COLUMNS].add_prefix("private_")
    grid = pd.concat([add_outside(private.assign(**{OUTSIDE: 0.}), dict(persons)), ages], axis=1)
    return grid.assign(outside_estimate=grid[OUTSIDE])


def county_targets(options, private, persons=(), *, cells=None):
    """Run the import for an annual ``private`` grid with ``persons`` outside private households."""
    cells = raw_annual(private, persons) if cells is None else cells
    return annual.county_targets(options, private, cells, 2025, private[annual.TWO_PERSON])


def audit_row(audit, control, sex, low, kreis="03101"):
    found = [row for row in audit if (row["kreis"], row["control"], row["sex"], row["age_min"])
             == (kreis, control, sex, low)]
    assert len(found) == 1
    return found[0]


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
    fields.update({name: fields["private_" + name] for name in AGE_COLUMNS})
    fields["F_AGE_80"] = [1., 0.]
    fields[annual.HOUSEHOLDS] = [1., 1.]
    fields.update({**dict.fromkeys(annual.SIZES, 0.), annual.TWO_PERSON: [1., 0.], annual.SIZES[0]: [0., 1.]})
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
                       annual.KEY_FAMILY_CONTROLS: "minor_child_1km", KEY_WORK_DIR: "original",
                       KEY_PRIVATE_HOUSEHOLDS_ONLY: True}}  # as in every census-date run (ADR-0312)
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
    assert report["consistency"]["cells"] == 2 and report["consistency"]["persons_short"] == 0.
    assert report["population_basis"]["production_only_cells"] == 1
    assert report["population_basis"]["two_person_absolute_difference_common_cells"] == 2.
    config = yaml.safe_load((output / "run.yml").read_text())["config"]
    assert not config["cache_share_enabled"] and config[KEY_WORK_DIR] != "original"
    # The prepared grid holds private residents only; with the census value the run would stop at it.
    assert config[KEY_PRIVATE_HOUSEHOLDS_ONLY] is False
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
        county_targets(options, grid)


def test_no_student_deduction_without_an_employment_grid(tmp_path):
    options = county_inputs(tmp_path, "A")
    options[annual.KEY_EMPLOYMENT_GRID] = "off"
    options[KEY_STUDENT_EMPLOYMENT_CONCEPT] = True
    grid = pd.read_parquet(tmp_path / "braunschweig/popsim/population.parquet").iloc[:1]
    _, _, audit = county_targets(options, grid)
    employed = [row for row in audit if row["control"] == "employed"]
    assert employed and all(row["net_target"] == row["target"] for row in employed)


def test_a_year_without_change_keeps_every_census_count(tmp_path, caplog):
    """Same residents in both grids, some of them outside private households: each target is its count.

    All residents outside private households live in the cell of 03102 whose square counts to 03101 for
    education, so jobs (cell county) and education (square county) need two estimates.
    """
    codes = ("03101", "03102")
    options = county_inputs(tmp_path, "A", codes)
    path = tmp_path / "braunschweig/popsim/population.parquet"
    private = two_counties(path)
    outside = {(1, "M_AGE_55"): 3., (1, "F_AGE_69"): 4.}
    add_outside(private, outside).to_parquet(path)

    with caplog.at_level(logging.WARNING, logger=annual.__name__):
        tables, basis, audit = county_targets(options, private, outside)

    data = tmp_path / "braunschweig/popsim"
    for name, columns in {
            "kreis_erwerbsstatus.parquet": ["ERWERBSTAT_KURZ_STP__11_M", "ERWERBSTAT_KURZ_STP__11_W"],
            "kreis_schulabschluss.parquet": [f"SCHULABS_STP__{i}" for i in (21, 22, 23, 24)],
            "kreis_berufl_abschluss.parquet": [f"BERUFABS_AUSF_STP__{i}" for i in (2, *range(11, 18))]}.items():
        census = pd.read_parquet(data / name).set_index("ARS_kreis")
        np.testing.assert_allclose(tables[name].set_index("ARS_kreis").loc[list(codes), columns],
                                   census.loc[list(codes), columns], err_msg=name)
    for lo, hi in school_age.BANDS:
        np.testing.assert_allclose(tables["kreis_schulabschluss.parquet"][f"school_age_high_{lo}_{hi}"], 4.)
    jobs, school = [{code: audit_row(audit, control, sex, 50, code) for code in codes}
                    for control, sex in (("employed", "M"), ("completed", "MF"))]
    assert [jobs[code]["residents_2022"] for code in codes] == [10., 18.]
    assert [jobs[code]["private_residents_2022"] for code in codes] == pytest.approx([10., 15.])
    assert [school[code]["residents_2022"] for code in codes] == [33., 20.]
    assert [school[code]["private_residents_2022"] for code in codes] == pytest.approx([30., 20.])
    # The profile of the annual grid served every county. The fallback did not fire.
    for estimate in basis["outside_private_households_2022"].values():
        assert estimate["residents"] == 7. and estimate["counties"] == 2
        assert estimate["fallback_counties"] == [] and estimate["fallback_rate"] == 0.
        assert estimate["ages_below_zero"] == 0
    assert basis["counts_limited_to_residents"] == []
    assert not caplog.records


def reassigned_counties(tmp_path, row, without_degree):
    """Run two counties whose vocational table counts 84 + ``without_degree`` persons in one county.

    Private residents aged 15+ by county of the cell: 120 in 03101 (row 0) and 180 in 03102 (row 1).
    For education a cell of 03102 with 60 of them, and with 8 more outside private households, counts
    to 03101: 180 and 120.
    """
    options = county_inputs(tmp_path, "A", ("03101", "03102"))
    data = tmp_path / "braunschweig/popsim"
    private, outside = two_counties(data / "population.parquet"), {(1, "M_AGE_69"): 8.}
    add_outside(private, outside).to_parquet(data / "population.parquet")
    path = data / "kreis_berufl_abschluss.parquet"
    training = pd.read_parquet(path)
    training.loc[row, "BERUFABS_AUSF_STP__2"] = without_degree
    training.to_parquet(path)
    return county_targets(options, private, outside)


def test_counts_above_the_reassigned_residents_are_limited_and_reported(tmp_path, caplog):
    """03102 counts 130 persons. Its own cells hold 180 private residents, its squares only 120."""
    with caplog.at_level(logging.WARNING, logger=annual.__name__):
        tables, basis, audit = reassigned_counties(tmp_path, 1, 46.)
    targets = tables["kreis_berufl_abschluss.parquet"].set_index("ARS_kreis").loc["03102"]
    assert targets.sum() == pytest.approx(120.)
    assert targets.BERUFABS_AUSF_STP__2 == pytest.approx(120 * 46 / 130)
    assert audit_row(audit, "vocational", "MF", 15, "03102")["persons_above_residents_2022"] == pytest.approx(10.)
    assert basis["counts_limited_to_residents"] == [
        {"kreis": "03102", "control": "vocational", "age_min": 15, "age_max": 100, "persons": pytest.approx(10.)}]
    assert len(caplog.records) == 1 and f"1/{len(audit)}" in caplog.records[0].getMessage()


@pytest.mark.parametrize("row, without_degree, kreis", [
    (0, 46., "03101"),  # 130 persons: above its own 120, below the 180 after it gained a cell.
    (1, 100., "03102"),  # 184 persons: above its own 180 private residents, below all 188 residents.
])
def test_counts_above_the_private_residents_of_the_county_itself_stop(tmp_path, row, without_degree, kreis):
    with pytest.raises(ValueError, match=f"Impossible vocational.*{kreis}"):
        reassigned_counties(tmp_path, row, without_degree)


def test_rates_use_the_census_residents_of_private_households(tmp_path):
    """Three residents outside private households, all old by the annual profile. Hand-computed.

    Census, all residents: 65 and 69 hold 5 persons per sex. Annual profile: one third each for men
    aged 69, women aged 65 and women aged 69, so one census person each. Men aged 15 double from 4 to 8
    while the 6 men aged 16 stay.
    """
    options = county_inputs(tmp_path, "A")
    path = tmp_path / "braunschweig/popsim/population.parquet"
    census = pd.read_parquet(path)
    census[OUTSIDE] = [3., 0.]
    census.to_parquet(path)
    private = census.assign(M_AGE_15=[4., 4.], M_AGE_65=[4., 0.], M_AGE_69=[8., 0.], F_AGE_65=[6., 0.], F_AGE_69=[6., 0.])
    tables, _, audit = county_targets(options, private, {
        (0, "M_AGE_69"): 2., (0, "F_AGE_65"): 2., (0, "F_AGE_69"): 2.})

    men = audit_row(audit, "employed", "M", 60)
    assert (men["residents_2022"], men["private_residents"]) == (10., 12.)
    assert men["private_residents_2022"] == pytest.approx(9.)
    assert men["rate_2022"] == pytest.approx(5 / 9)
    # Employed men: 2.5 of 5 aged 60-67, 2.5 of 4 aged 68+. Women: 2 of 4 in both classes.
    assert men["target"] == pytest.approx(4 * 2.5 / 5 + 8 * 2.5 / 4)
    assert audit_row(audit, "employed", "F", 60)["target"] == pytest.approx(6 * 2 / 4 + 6 * 2 / 4)
    assert audit_row(audit, "employed", "M", 30)["target"] == pytest.approx(5.)
    # Employed men aged 15-19: 5 of 10, now 14 residents. Men aged 20-29: 5 as before.
    assert audit_row(audit, "employed", "M", 16)["target"] == pytest.approx(14 * 5 / 10 + 5)
    school = tables["kreis_schulabschluss.parquet"].iloc[0]
    assert school.school_age_high_60_69 == pytest.approx(4 * 24 / 17)
    assert school.school_age_other_completed_60_69 == pytest.approx(12 * 24 / 17)
    assert school.school_age_high_50_59 == pytest.approx(4.)
    # Outside 20-69 only ages 15 and 16 have residents: 4 of 20 with the high degree, now 24 residents.
    assert school.SCHULABS_STP__24 == pytest.approx(4 * 4 + 4 * 24 / 17 + 4 * 24 / 20)
    training = tables["kreis_berufl_abschluss.parquet"].iloc[0]
    assert training.BERUFABS_AUSF_STP__2 == pytest.approx(12 * 128 / 117)


@pytest.mark.parametrize("defect, message", [
    ("census column", "Pers_ausserhalb_HH"), ("all-resident ages", "M_AGE_30"),
    ("private above all", "exceed"), ("other cells", "same cells"), ("total", "outside_estimate"),
    ("nobody employed", "No employed persons.*03101.*F")])
def test_unusable_inputs_stop_preparation(tmp_path, defect, message):
    options = county_inputs(tmp_path, "A")
    path = tmp_path / "braunschweig/popsim/population.parquet"
    private = pd.read_parquet(path)
    cells = raw_annual(private)
    if defect == "census column":
        private.drop(columns=OUTSIDE).to_parquet(path)
    elif defect == "all-resident ages":
        cells = cells.drop(columns="M_AGE_30")
    elif defect == "private above all":
        cells.loc[0, "M_AGE_35"] -= 1e-3
    elif defect == "other cells":
        cells = cells.iloc[::-1]
    elif defect == "nobody employed":
        reference = tmp_path / "braunschweig/popsim" / employment.KREIS_EMPLOYED_BY_AGE_FILE
        shape = pd.read_csv(reference, dtype={"region": str})
        shape.loc[shape.sex.eq("F"), "employed_persons"] = 0.
        shape.to_csv(reference, index=False)
    else:
        cells["outside_estimate"] = [1., 0.]
    with pytest.raises(ValueError, match=message):
        county_targets(options, private, cells=cells)


def test_a_county_without_an_annual_profile_uses_all_residents_and_is_reported(tmp_path, caplog):
    options = county_inputs(tmp_path, "A")
    path = tmp_path / "braunschweig/popsim/population.parquet"
    census = pd.read_parquet(path)
    census[OUTSIDE] = [12., 0.]
    census.to_parquet(path)
    with caplog.at_level(logging.WARNING, logger=annual.__name__):
        _, basis, audit = county_targets(options, census)
    # 12 of 120 residents live outside private households, a tenth of every age.
    assert audit_row(audit, "employed", "M", 16)["private_residents_2022"] == pytest.approx(14.4)
    assert audit_row(audit, "completed", "MF", 60)["private_residents_2022"] == pytest.approx(18.)
    for estimate in basis["outside_private_households_2022"].values():
        assert estimate["fallback_counties"] == ["03101"] and estimate["fallback_rate"] == 1.
    assert len(caplog.records) == 2 and all("1/1" in record.getMessage() for record in caplog.records)


def test_employment_is_projected_by_published_class_and_keeps_the_student_deduction(tmp_path):
    """60-67 doubles, 68+ stays. The pooled rate would also give the high rate of 60-67 to 68+."""
    options = county_inputs(tmp_path, "A")
    options.update({annual.KEY_EMPLOYMENT_GRID: "on", KEY_STUDENT_EMPLOYMENT_CONCEPT: True})
    data = tmp_path / "braunschweig/popsim"
    reference = data / employment.KREIS_EMPLOYED_BY_AGE_FILE
    shape = pd.read_csv(reference, dtype={"region": str})
    shape.loc[shape.age_class.eq("60-67"), "employed_persons"] = .9
    shape.loc[shape.age_class.eq("68+"), "employed_persons"] = .1
    shape.to_csv(reference, index=False)
    with open(data / "student_level_table.csv", "w", encoding="utf-8") as stream:
        stream.write("# omega=0.5\n")
        pd.DataFrame([("03101", sex, age, 1., .5) for sex in ("female", "male")
                      for age in ("18_19", "20_24", "25_29", "30plus")],
                     columns=["code", "sex", "age_group", "students_persons",
                              "students_counted_employed_persons"]).to_csv(stream, index=False)
    census = pd.read_parquet(data / "population.parquet")
    private = census.assign(M_AGE_65=5.)
    tables, _, audit = county_targets(options, private)

    # Men aged 60-67: 4.5 of 5 employed, now 10 residents. Men aged 68+: 0.5 of 5, unchanged.
    men = audit_row(audit, "employed", "M", 60)
    assert men["target"] == pytest.approx(4.5 / 5 * 10 + .5 / 5 * 5)
    assert men["target"] != pytest.approx(5 / 10 * 15)
    classes = {part["age_class"]: part for part in men["published_classes"]}
    assert list(classes) == ["60-67", "68+"]
    assert (classes["68+"]["age_min"], classes["68+"]["age_max"]) == (68, 100)
    assert [part["target"] for part in classes.values()] == pytest.approx([9., .5])
    # One row per county, sex and grid group, each with its own deduction and none counted twice.
    employed = [row for row in audit if row["control"] == "employed"]
    assert len(employed) == 2 * len(employment.AGE_GROUPS)
    assert {(row["age_min"], row["student_adjustment"]) for row in employed} == {
        (16, 1.5), (30, .5), (40, 0.), (50, 0.), (60, 0.)}
    levels = tables["kreis_erwerbsstatus.parquet"].iloc[0]
    assert levels.ERWERBSTAT_KURZ_STP__11 == pytest.approx(sum(row["net_target"] for row in employed))
    assert levels.ERWERBSTAT_KURZ_STP__11_M == pytest.approx(25 + 9.5)


def test_missing_or_changed_annual_source_is_not_a_constant_rate_request(tmp_path):
    from braunschweig.data.census.employment_change import SOURCES, read_counts

    with pytest.raises(FileNotFoundError):
        read_counts(tmp_path, [])
    for filename in SOURCES:
        (tmp_path / filename).write_text("wrong edition", encoding="utf-8")
    with pytest.raises(ValueError, match="Different employment source"):
        read_counts(tmp_path, [])


def test_employment_sources_are_read_by_county_sex_and_age(tmp_path, monkeypatch):
    """Two small files in the layout of the sources. Every count is different, so a swapped column or label shows."""
    from braunschweig.data.census import employment_change as change

    counties = [f"0310{k}" for k in range(1, 9)]
    men = {(c, a, y): 1000 * i + 10 * j + y for i, c in enumerate(counties, 1) for j, a in enumerate(change.AGES) for y in (2, 5)}
    women = {key: n + 7 for key, n in men.items()}
    row = lambda c, a, y: (men[c, a, y] + women[c, a, y], men[c, a, y], women[c, a, y])
    first, second = change.SOURCES
    lines = ["kreis;alter;insgesamt;maennlich;weiblich"]
    lines += [";".join(map(str, (c, label, *row(c, a, 2)))) for c in counties for a, label in zip(change.AGES, change.LABELS)]
    (tmp_path / first).write_text("\n".join(lines), encoding="utf-8")
    ages = ["unter 20 Jahre", "20 bis unter 25 Jahre", "25 bis unter 30 Jahre", "30 bis unter 50 Jahre", "50 bis unter 60 Jahre",
            "60 bis unter 65 Jahre", "65 Jahre und mehr"]
    lines = ["Sozialversicherungspflichtig Beschäftigte am Wohnort", "Stichtag;Kreis;Name;Alter;Insgesamt;männlich;weiblich"]
    lines += [";".join(map(str, ("30.06.2025", c, "Göttingen", label, *row(c, a, 5)))) for c in counties for a, label in zip(change.AGES, ages)]
    lines += ["30.06.2025;03101;Göttingen;Insgesamt;9;4;5", "30.06.2025;05000;Köln;unter 20 Jahre;9;4;5", "30.06.2024;03101;Göttingen;unter 20 Jahre;9;4;5"]
    (tmp_path / second).write_bytes("\n".join(lines).encode("latin-1"))
    monkeypatch.setattr(change, "SOURCES", {name: annual.digest(tmp_path / name) for name in (first, second)})
    monkeypatch.setattr(change, "TOTALS", tuple(sum(men[k] + women[k] for k in men if k[2] == y) for y in (2, 5)))
    found = change.read_counts(tmp_path, counties).set_index(["county", "sex", "age"])
    assert len(found) == 8 * 2 * 7 and found.index.is_unique
    for (county, age, year), n in men.items():
        column = {2: "base", 5: "target"}[year]
        assert found.at[(county, "M", age), column] == n and found.at[(county, "F", age), column] == n + 7
    monkeypatch.setattr(change, "TOTALS", (1, 2))
    with pytest.raises(ValueError, match="Incomplete 2022 or 2025"):
        change.read_counts(tmp_path, counties)


def test_rate_change_uses_expected_employment_and_the_open_oldest_band():
    from braunschweig.data.census.employment_change import factors
    # 80 + 20 expected, of whom 10 are aged 80. The oldest class must not grow with SV employment.
    ages = pd.DataFrame({f"{s}_AGE_{a}": 0. for s in "MF" for a in range(101)}, index=["03101"])
    for sex in "MF":
        for age in [15, 20, 25, 30, 50, 60, 65, 80]:
            ages[f"{sex}_AGE_{age}"] = 100.
    future = ages.copy()
    future["M_AGE_80"] = 300.
    records = pd.DataFrame([("03101", sex, age, old, new) for sex in "MF"
                            for age, old, new in [(15, 20, 10), (20, 15, 25), (25, 15, 15),
                                                  (30, 40, 42), (50, 35, 35), (60, 80, 88), (65, 10, 40)]],
                           columns=["county", "sex", "age", "base", "target"])
    scale, details = factors(records, ages, future)
    assert scale.loc[("03101", "M", "60plus")] == pytest.approx(1.08)
    assert scale.loc[("03101", "F", "60plus")] == pytest.approx(98 / 90)
    assert scale.loc[("03101", "M", "16_29")] == pytest.approx(1.)
    assert scale.loc[("03101", "F", "40_49")] == pytest.approx(1.05)
    assert all(r["factor"] == 1 for r in details if r["age"] == 65)
    for bad in [records.iloc[1:], pd.concat([records, records.iloc[:1]]), records.assign(base=0),
                records.assign(target=float("nan")), records.assign(target=2000)]:
        with pytest.raises(ValueError):
            factors(bad, ages, future)
    with pytest.raises(ValueError):
        factors(records, ages.assign(M_AGE_60=0.), future)


def test_rate_change_precedes_student_adjustment(tmp_path):
    options = county_inputs(tmp_path, "CRS3035RES1000mN3238000E4355000")
    options.update({annual.KEY_STUDENT_EMPLOYMENT_CONCEPT: True, annual.KEY_EMPLOYMENT_GRID: "on"})
    data = tmp_path / "braunschweig/popsim"
    with (data / "student_level_table.csv").open("w", encoding="utf-8") as stream:
        stream.write("# omega=0.5\n")
        pd.DataFrame([("03101", sex, age, 1., .5) for sex in ("female", "male")
                      for age in ("18_19", "20_24", "25_29", "30plus")],
                     columns=["code", "sex", "age_group", "students_persons",
                              "students_counted_employed_persons"]).to_csv(stream, index=False)
    grid = pd.read_parquet(data / "population.parquet")
    records = [(sex, age, 1., .9 if sex == "M" and age < 30 else 1.)
               for sex in "MF" for age in (15, 20, 25, 30, 50, 60, 65)]
    for sex in "MF":
        # Add residents in the two otherwise empty age groups of the test grid.
        grid[f"{sex}_AGE_20"] = grid[f"{sex}_AGE_60"] = 2.
        grid["POP_TOTAL_100m_adj"] += 4.
    grid.to_parquet(data / "population.parquet")
    frame = pd.DataFrame(records, columns=["sex", "age", "base", "target"]).assign(county="03101")
    tables, _, audit = annual.county_targets(options, grid, raw_annual(grid), 2025,
                                             grid[annual.TWO_PERSON], employment_change=frame)
    young = audit_row(audit, "employed", "M", 16)
    assert young["target"] == pytest.approx(9.)
    assert young["net_target"] == pytest.approx(7.5)
    assert audit_row(audit, "employed", "F", 16)["target"] == pytest.approx(8.)
    assert tables["kreis_erwerbsstatus.parquet"].ERWERBSTAT_KURZ_STP__11.iloc[0] == pytest.approx(49.)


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


def test_family_split_is_bounded_per_square_not_per_cell():
    """The family targets hold per square kilometer. Bounds per cell turned couples with children into lone parents."""
    squares = pd.DataFrame({name: [0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = ["A"]
    couple, lone = children.COUPLE_SOURCES[0], children.LONE_PARENT_SOURCES[0]
    squares[couple], squares[lone] = 2., 1.
    # First cell: two families, but no household above two persons. Second cell: one family, three households of three.
    units = pd.DataFrame(dict(parent="A", households=[4., 3.], hh_2=[3., 0.], hh_3=[0., 3.], hh_4=0., hh_5=0., hh_6plus=0.,
                              size_6plus_members=0., private_estimate=[7., 9.], adults=[5., 8.]))
    soft = pd.DataFrame(dict(with_minors_by_size=[2., 1.]))
    result, report = annual.family_grid(squares, units, soft)
    assert result[[couple, lone]].iloc[0].tolist() == [2., 1.]
    assert report["bounded_squares"] == 0
    # A single household of three in the whole square has room for one couple only.
    units.loc[1, ["households", "hh_3", "private_estimate", "adults"]] = [1., 1., 3., 2.]
    result, report = annual.family_grid(squares, units, soft)
    assert result[[couple, lone]].iloc[0].tolist() == [1., 2.]
    assert report["bounded_squares"] == 1


def consistent_estimate():
    """Two cells of one square: three adults and a child in two households, and one adult living alone."""
    grid = pd.DataFrame({annual.CELL: ["a", "b"], annual.PARENT: "A", "POP_TOTAL_100m_adj": [4., 1.], annual.HOUSEHOLDS: [2., 1.],
                         **dict.fromkeys([*annual.SIZES, *AGE_COLUMNS], 0.), annual.SIZES[0]: [1., 1.], annual.SIZES[2]: [1., 0.],
                         "M_AGE_40": [3., 1.], "F_AGE_7": [1., 0.]})
    families = pd.DataFrame({name: [0.] for name in children.SQUARE_COLUMNS})
    families[annual.PARENT] = ["A"]
    families[children.COUPLE_SOURCES[0]] = 1.
    return grid, families


def test_an_estimate_without_contradictions_is_reported_with_its_largest_gaps():
    grid, families = consistent_estimate()
    report = annual.check_consistency(grid, families, families)
    assert report == dict(cells=2, size_gap=0., persons_short=0., households_without_adult=0., families_above_minors=0.,
                          lone_parent_share=0., lone_parent_share_2022=0.)


@pytest.mark.parametrize("change, message", [
    ({annual.SIZES[0]: 2.}, "household sizes do not add up"),
    ({"POP_TOTAL_100m_adj": 3., "M_AGE_40": 2.}, "sizes need more residents"),
    ({"M_AGE_40": 1., "M_AGE_7": 2.}, "more households than adults"),
    ({"F_AGE_7": 0., "F_AGE_30": 1.}, "more families than minors"),
    ({"M_AGE_40": 2.}, "ages do not add up"),
])
def test_contradicting_cells_stop_the_import(change, message):
    grid, families = consistent_estimate()
    for column, value in change.items():
        grid.loc[0, column] = value
    with pytest.raises(ValueError, match=message):
        annual.check_consistency(grid, families, families)


def test_a_shift_from_couples_to_lone_parents_stops_the_import():
    """The reviewed 2025 estimate once moved 2,300 couples with children to lone parents and no check noticed."""
    grid, families = consistent_estimate()
    reference = families.copy()
    couple, lone = children.COUPLE_SOURCES[0], children.LONE_PARENT_SOURCES[0]
    reference[couple], reference[lone] = 78., 22.
    families[couple], families[lone] = .775, .225
    assert annual.check_consistency(grid, families, reference)["lone_parent_share"] == pytest.approx(.225)
    families[couple], families[lone] = .755, .245
    with pytest.raises(ValueError, match="lone parents"):
        annual.check_consistency(grid, families, reference)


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


def test_private_ages_below_zero_are_kept_and_counted():
    """The estimate is not cut off at zero, so the county total stays exact, and the report counts such ages."""
    residents = pd.DataFrame({"M_AGE_98": [1.], "M_AGE_99": [5.]}, index=["03101"])
    profile = pd.DataFrame({"M_AGE_98": [3.], "M_AGE_99": [0.]}, index=["03101"])
    private, report = annual.private_census_ages(residents, pd.Series([2.], index=["03101"]), profile, "test")
    assert private.loc["03101"].tolist() == [-1., 5.]
    assert report["ages_below_zero"] == 1 and report["persons_below_zero"] == 1.
    assert report["fallback_counties"] == [] and report["residents"] == 2.
