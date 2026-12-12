"""End-to-end tests of scripts/prepare_workplace_potentials.py (#709, ADR-0216) on a synthetic fixture.

Fixture (EPSG:25832, 1 km municipal squares east of each other, 100 m building squares): municipality
m1 (AGS 03151001) holds buildings DENI01 (weight 10) and DENI02 (30), m2 (03151002) holds DENI03 (20),
and an unincorporated square (03151501) holds DENI04 (7). The municipal employees are m1 300, m2 100
(the unincorporated area has no value); the district total is 1000. So 7 stays with the unincorporated
area, 993 is split 744.75 : 248.25, and a pinned site of 100 on DENI02 leaves 644.75 for DENI01.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import re
import shutil
import sys
import zipfile
from functools import cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import pytest
import yaml
from shapely.geometry import box

from braunschweig import synpp_tokens
from braunschweig.data import building_potentials as stage

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prepare_workplace_potentials.py"
X0, Y0 = 600000.0, 5800000.0
MEMBER = "ebenen/DE_VG250.gpkg"
ID = ["DENI01", "DENI02", "DENI03", "DENI04"]
SOURCE_URL = "https://example.org/headcount-report.pdf"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("prepare_workplace_potentials_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass of the script looks its module up by name
    spec.loader.exec_module(module)
    # The committed base and overlays are fixed for the module. Each test of
    # alternate bounds supplies its own config path under a private tmp_path.
    module.production_config_value = cache(module.production_config_value)
    return module


def _square(x, y, size):
    return box(X0 + x, Y0 + y, X0 + x + size, Y0 + y + size)


def _write_inputs(root: Path, weights=(10.0, 30.0, 20.0, 7.0), outside_building=False, with_gen=True,
                  outside_weight=0.0, zero_weight_area_building=False, bad_ars=False,
                  free_building_in_first_municipality=False) -> dict:
    """Write the delivered potentials, polygon archive, pinned sites and district table.

    ``outside_building`` adds DENI05 (``outside_weight``) 2 km east of every polygon: it can only be placed
    by the nearest-polygon fallback. ``zero_weight_area_building`` adds a fourth municipal square (AGS
    03151502, no municipal value) holding DENI06 of weight 0, ``free_building_in_first_municipality`` adds
    DENI07 (weight 60) to municipality 03151001 so that a site there leaves a free building. ``with_gen=False`` leaves the municipal name
    column out of the polygon layer, ``bad_ars=True`` gives one polygon an ARS of 11 digits.
    """
    potentials = root / "08_redistribution.gpkg"
    rows = [  # id, zone_no, name, floor area, storeys, x, weight
        ("DENI01", 1, "a", 100.0, 1, 100, weights[0]), ("DENI02", 1, None, 200.0, 2, 300, weights[1]),
        ("DENI03", 2, "c", 100.0, 1, 1100, weights[2]), ("DENI04", None, "d", 50.0, 1, 2100, weights[3])]
    if outside_building:
        rows.append(("DENI05", None, "e", 10.0, 1, 5100, outside_weight))
    if zero_weight_area_building:
        rows.append(("DENI06", None, "f", 10.0, 1, 3100, 0.0))
    if free_building_in_first_municipality:
        rows.append(("DENI07", 1, "g", 10.0, 1, 500, 60.0))
    n = len(rows)
    buildings = gpd.GeoDataFrame({
        "building_id": [r[0] for r in rows], "zone_no": pd.array([r[1] for r in rows], dtype="Int64"),
        "name": [r[2] for r in rows], "label_en": ["office"] * n, "bosserhof_class": ["offices"] * n,
        "storeys": [r[4] for r in rows], "floor_area_m2": [r[3] for r in rows],
        WORK: [r[6] for r in rows],
        **{c: [1.0] * n for c in stage.SOURCE_TO_POTENTIAL if c != WORK},
        "value_assumed": [""] * n,
    }, geometry=[_square(r[5], 100, 100) for r in rows], crs="EPSG:25832")
    buildings.to_file(potentials, layer="buildings", driver="GPKG")
    zones = gpd.GeoDataFrame({"NO": [1, 2], "NAME": ["zone one", "zone two"], "target_Workers": [40.0, 0.0]},
                             geometry=[_square(0, 0, 1000), _square(1000, 0, 1000)], crs="EPSG:25832")
    zones.to_file(potentials, layer="zones", driver="GPKG")

    ars = ["031510001001", "031510002002", "03151000050" if bad_ars else "031510000501"]
    names = ["Alpha", "Beta", "Gamma"]
    squares = [_square(0, 0, 1000), _square(1000, 0, 1000), _square(2000, 0, 1000)]
    if zero_weight_area_building:
        ars.append("031510000502")
        names.append("Delta")
        squares.append(_square(3000, 0, 1000))
    municipal = gpd.GeoDataFrame({"ARS": ars, **({"GEN": names} if with_gen else {})},
                                 geometry=squares, crs="EPSG:25832")
    gpkg = root / "DE_VG250.gpkg"
    municipal.to_file(gpkg, layer="vg250_gem", driver="GPKG")
    archive = root / "vg250.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(gpkg, MEMBER)

    pinned = root / "pinned.csv"
    pd.DataFrame([
        {"site_id": "site_x", "ags": "03151001", "building_ids": "DENI02", "headcount": "100",
         "status": "apply", "reference_year": "2025", "headcount_unit": "persons", "bound": "reported",
         "source": SOURCE_URL, "note": "", "below_delivered_weight_accepted": ""},
        {"site_id": "site_r", "ags": "03151002", "building_ids": "", "headcount": "",
         "status": "review", "reference_year": "", "headcount_unit": "", "bound": "",
         "source": "https://example.org/review-source", "note": "outline not found",
         "below_delivered_weight_accepted": ""},
    ]).to_csv(pinned, index=False)
    table = root / "kreis.csv"
    pd.DataFrame({"kreis": ["03151"], "employed_2025": [1000], "source": ["test"]}).to_csv(table, index=False)
    workbook, priors = root / "workbook.xlsx", root / "priors.csv"
    workbook.write_bytes(b"workbook stand-in")
    priors.write_bytes(b"priors stand-in")
    return {"potentials": potentials, "archive": archive, "pinned": pinned, "table": table,
            "workbook": workbook, "priors": priors}


WORK = "assigned_Workers"


def _employees(*args, **kwargs):
    """The municipal employees of the fixture; m2 stands for an estimated cell."""
    return pd.DataFrame({"ags": ["03151001", "03151002"], "kreis": ["03151", "03151"],
                         "weight": [300, 100], "estimated": [False, True]})


ESTIMATOR_LEDGER = pd.DataFrame([{"kreis": "03151", "ags": "03151002", "district_total": 400, "disclosed_sum": 300,
                                  "residual": 100, "prior_value": 1.0, "share": 1.0, "estimate": 100}])


def _stub_reader(script, frame_of):
    """A read_municipal_employees stand-in returning ``frame_of(...)`` with the fixture's estimator results."""
    def read(*args, **kwargs):
        return script.MunicipalEmployees(frame_of(*args, **kwargs), ESTIMATOR_LEDGER, "2025-06-30", {
            "cells_estimated": 1, "estimated_weight": 100.0, "in_scope_weight": 400.0, "estimated_share": 0.25,
            "limit_share": kwargs.get("max_estimated_share")})
    return read


def _run(script, monkeypatch, root, inputs, release_id="t1", extra=(), employees=_employees):
    monkeypatch.setattr(script, "read_municipal_employees", _stub_reader(script, employees))
    out = root / "releases" / release_id
    code = script.main([
        "--release-id", release_id, "--potentials", str(inputs["potentials"]),
        "--employees-workbook", str(inputs["workbook"]), "--suppressed-priors", str(inputs["priors"]),
        "--pinned-sites", str(inputs["pinned"]), "--municipalities-zip", str(inputs["archive"]),
        "--municipalities-member", MEMBER, "--kreise", "03151",
        "--kreis-totals-table", str(inputs["table"]), "--out-dir", str(out), *extra])
    assert code == 0
    return out


@pytest.fixture(scope="module")
def standard_inputs(tmp_path_factory):
    """Build the standard GeoPackages and reference tables once for this module."""
    return _write_inputs(tmp_path_factory.mktemp("workplace_inputs"))


@pytest.fixture
def inputs(standard_inputs, tmp_path):
    """Each test that edits a layer or a table gets private copies of the input files."""
    return {key: Path(shutil.copyfile(path, tmp_path / path.name)) for key, path in standard_inputs.items()}


@pytest.fixture(scope="module")
def release_dir(script, tmp_path_factory, standard_inputs):
    """Default release for tests that only read its generated files."""
    root = tmp_path_factory.mktemp("workplace_release")
    with pytest.MonkeyPatch.context() as patch:
        return _run(script, patch, root, standard_inputs)


def test_release_holds_every_delivered_row_and_column_and_changes_only_the_work_weight(standard_inputs, release_dir):
    release_path = release_dir / "workplace_potentials.gpkg"
    assert [name for name, _ in pyogrio.list_layers(release_path)] == ["buildings"]
    delivered = gpd.read_file(standard_inputs["potentials"], layer="buildings")
    release = gpd.read_file(release_path, layer="buildings")
    assert release.crs == delivered.crs and list(release.columns) == list(delivered.columns)
    for column in delivered.columns.drop(WORK):
        assert release[column].equals(delivered[column]), column
    assert release.geometry.to_wkb().equals(delivered.geometry.to_wkb())
    # DENI04 (unincorporated, no municipal value) keeps its weight; 993 = 1000 - 7 is split 3:1.
    assert release[WORK].tolist() == [644.75, 100.0, 248.25, 7.0]
    assert not (release[WORK] == delivered[WORK]).all()


def test_release_refuses_an_existing_directory(script, monkeypatch, tmp_path, inputs):
    (tmp_path / "releases" / "t1").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        _run(script, monkeypatch, tmp_path, inputs)


def test_release_json_lists_every_input_and_output_with_its_hash(script, monkeypatch, tmp_path, inputs):
    # A committed table in a Windows checkout has CRLF line endings: its recorded hash must be the one of the
    # committed (LF) text, as in the cache tokens of the stages.
    lf = inputs["pinned"].read_bytes().replace(b"\r\n", b"\n")
    inputs["pinned"].write_bytes(lf.replace(b"\n", b"\r\n"))
    out = _run(script, monkeypatch, tmp_path, inputs)
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert manifest["release_id"] == "t1" and manifest["parameters"]["max_site_share"] == 0.9
    assert set(manifest["inputs"]) == {"potentials", "employees_workbook", "suppressed_priors",
                                       "pinned_sites", "municipalities_zip", "kreis_totals_table"}
    written = {p.name for p in out.iterdir()} - {"release.json"}
    assert set(manifest["outputs"]) == written >= {
        "workplace_potentials.gpkg", "building_changes.csv", "municipality_ledger.csv", "zone_sums.csv",
        "pinned_sites_applied.csv", "suppressed_cells_ledger.csv", "HANDOVER.md"}
    files = {"potentials": inputs["potentials"], "employees_workbook": inputs["workbook"],
             "suppressed_priors": inputs["priors"], "pinned_sites": inputs["pinned"],
             "municipalities_zip": inputs["archive"], "kreis_totals_table": inputs["table"]}
    records = [(files[name], record) for name, record in manifest["inputs"].items()]
    records += [(out / name, record) for name, record in manifest["outputs"].items()]
    for path, record in records:
        as_text = record in manifest["inputs"].values() and path.suffix == ".csv"
        digest = synpp_tokens.text_file_sha256(path) if as_text else script.file_sha256(path)
        assert record["size_bytes"] == path.stat().st_size and record["sha256"] == digest, path.name
    assert manifest["inputs"]["pinned_sites"]["sha256"] == hashlib.sha256(lf).hexdigest()
    assert manifest["inputs"]["potentials"]["sha256"] == script.file_sha256(inputs["potentials"])
    assert manifest["no_total"] == {"count": 1, "ags": ["03151501"]}
    # The bounds of the employees stage come from the production config and are recorded.
    production = yaml.safe_load(script.DEFAULT_PRODUCTION_CONFIG.read_text(encoding="utf-8"))["config"]
    assert manifest["parameters"]["max_estimated_share"] == production[script.MAX_ESTIMATED_SHARE_KEY]
    assert manifest["parameters"]["max_unexplained_residual_share"] == production[
        script.MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY]
    assert "base_bs.yml" in manifest["bounds_source"]["max_estimated_share"]
    assert manifest["municipal_employees"]["reference_date"] == "2025-06-30"
    assert manifest["municipal_employees"]["cells_estimated"] == 1
    assert manifest["no_building"]["count"] == 0


def test_handover_and_release_json_carry_no_absolute_paths(script, monkeypatch, tmp_path):
    # An input inside the repository root is recorded by its relative path, one outside by its file name.
    repo = tmp_path / "repo"
    repo.mkdir()
    inputs = _write_inputs(repo)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    shutil.copy(inputs["table"], outside / "kreis_outside.csv")
    inputs["table"] = outside / "kreis_outside.csv"
    monkeypatch.setattr(script, "REPO_ROOT", repo)
    out = _run(script, monkeypatch, repo, inputs)
    manifest_text = (out / "release.json").read_text(encoding="utf-8")
    texts = [manifest_text, (out / "HANDOVER.md").read_text(encoding="utf-8")]
    for text in texts:
        assert str(tmp_path) not in text and tmp_path.as_posix() not in text
        # drive letter (not the scheme of a URL), home directories, backslash paths
        assert not re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]|/Users/|/home/|\\Users\\|\\\\", text)
    manifest = json.loads(manifest_text)
    assert manifest["inputs"]["pinned_sites"]["path"] == "pinned.csv"
    assert manifest["inputs"]["potentials"]["path"] == "08_redistribution.gpkg"
    assert manifest["inputs"]["kreis_totals_table"]["path"] == "kreis_outside.csv"
    assert manifest["parameters"]["kreis_totals_table"] == "kreis_outside.csv"
    assert manifest["outputs"]["HANDOVER.md"]["path"] == "releases/t1/HANDOVER.md"


def test_release_reopens_with_the_model_loader(release_dir):
    loaded = stage.load_potentials(str(release_dir / "workplace_potentials.gpkg"))
    assert len(loaded) == len(ID) and loaded["potential_work"].sum() == pytest.approx(1000.0)


def test_two_runs_give_identical_weights(script, monkeypatch, tmp_path, standard_inputs, release_dir):
    first = release_dir
    second = _run(script, monkeypatch, tmp_path, standard_inputs, "t2")
    weights = [gpd.read_file(o / "workplace_potentials.gpkg", layer="buildings")[WORK].to_numpy()
               for o in (first, second)]
    assert np.array_equal(*weights)
    assert (first / "building_changes.csv").read_bytes() == (second / "building_changes.csv").read_bytes()


@pytest.fixture(scope="module")
def delivered_release(script, tmp_path_factory, standard_inputs):
    with pytest.MonkeyPatch.context() as patch:
        return _run(script, patch, tmp_path_factory.mktemp("delivered"), standard_inputs,
                    extra=("--kreis-totals", "delivered"))


def test_delivered_totals_keep_every_district_sum(delivered_release):
    totals = json.loads((delivered_release / "release.json").read_text(encoding="utf-8"))["totals"]
    assert totals["work_weight_after"] == pytest.approx(totals["work_weight_before"])


def test_unplaced_share_above_one_percent_raises(script, monkeypatch, tmp_path):
    # DENI03 has no weight, so the target of its municipality (a quarter of the district) has no building.
    inputs = _write_inputs(tmp_path, weights=(10.0, 30.0, 0.0, 7.0))
    with pytest.raises(RuntimeError, match="unplaced"):
        _run(script, monkeypatch, tmp_path, inputs)
    assert not (tmp_path / "releases").exists() or not any((tmp_path / "releases").iterdir())


def test_handover_names_the_pinned_and_the_review_sites(release_dir):
    text = " ".join((release_dir / "HANDOVER.md").read_text(encoding="utf-8").split())
    applied = pd.read_csv(release_dir / "pinned_sites_applied.csv")
    assert applied["site_id"].tolist() == ["site_x"] and applied["weight_after"].tolist() == [100.0]
    assert "site_x" in text and "site_r" in text and "https://example.org/review-source" in text
    assert "zone two" in text  # a delivered work target of zero in a municipality with employees
    assert "potentials pipeline" in text
    applied_section = text.split("## Pinned sites applied")[1].split("## Sites with status review")[0]
    assert SOURCE_URL in applied_section  # the source of an applied site is in the handover, not only the csv
    # District totals matter where a site is pinned, and where the fixed weight of a no_total area meets the
    # scaled rest of its Kreis (in-commuter workplaces are drawn over the whole destination Kreis).
    effect = text.split("Effect on the model:")[1].split("## Parameters")[0]
    assert "pinned sites" in effect.lower() and "`no_total`" in effect and "destination Kreis" in effect
    assert "embeds a write timestamp" in text
    assert "reference date 2025-06-30, read from the workbook" in text and "`is_estimated`" in text


def test_list_buildings_prints_the_positive_buildings_inside_an_outline(script, tmp_path, capsys, inputs):
    outline = gpd.GeoDataFrame({"Standort": ["Site A", "Site B"]},
                               geometry=[_square(50, 50, 400), _square(1050, 50, 400)],
                               crs="EPSG:25832").to_crs("EPSG:4326")
    outline_file = tmp_path / "outline.geojson"
    outline.to_file(outline_file, driver="GeoJSON")
    script.main(["--list-buildings", str(outline_file), "--site", "Site A",
                 "--potentials", str(inputs["potentials"]), "--municipalities-zip", str(inputs["archive"]),
                 "--municipalities-member", MEMBER, "--kreise", "03151"])
    assert "building_ids: DENI01|DENI02" in capsys.readouterr().out


def test_join_counts_are_recorded_and_every_fixture_building_is_on_the_primary_path(release_dir):
    manifest = json.loads((release_dir / "release.json").read_text(encoding="utf-8"))
    assert manifest["row_counts"]["n_buildings_primary"] == 4
    assert manifest["row_counts"]["n_buildings_nearest_fallback"] == 0
    assert manifest["parameters"]["max_nearest_municipality_share"] == 0.02
    assert "4 of 4 buildings lay inside a polygon and 0 (0.00%)" in " ".join(
        (release_dir / "HANDOVER.md").read_text(encoding="utf-8").split())


def test_a_building_outside_every_polygon_is_counted_as_nearest_fallback(script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path, outside_building=True, outside_weight=5.0)
    out = _run(script, monkeypatch, tmp_path, inputs, extra=("--max-nearest-municipality-share", "0.5"))
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    # the fallback building, its municipality and its weight are listed; the weight share is recorded
    listed = pd.read_csv(out / "nearest_municipality_buildings.csv", dtype={"ags": str})
    assert listed.to_dict("records") == [{"building_id": "DENI05", "ags": "03151501", "municipality_name": "Gamma",
                                          "weight_before": 5.0, "weight_after": 5.0}]
    assert manifest["nearest_fallback"]["buildings"] == 1
    assert manifest["nearest_fallback"]["work_weight"] == 5.0
    assert manifest["nearest_fallback"]["work_weight_share"] == pytest.approx(5.0 / 72.0)
    assert "carry 5.0 of the delivered work weight (6.94%)" in " ".join(
        (out / "HANDOVER.md").read_text(encoding="utf-8").split())
    assert manifest["row_counts"]["n_buildings_primary"] == 4
    assert manifest["row_counts"]["n_buildings_nearest_fallback"] == 1
    assert manifest["parameters"]["max_nearest_municipality_share"] == 0.5
    assert "1 (20.00%) were assigned to the nearest polygon" in " ".join(
        (out / "HANDOVER.md").read_text(encoding="utf-8").split())
    changes = pd.read_csv(out / "building_changes.csv", dtype={"ags": str}).set_index("building_id")
    assert changes.loc["DENI05", "ags"] == "03151501"  # nearest polygon: the unincorporated square


def test_a_nearest_fallback_share_above_the_bound_raises(script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path, outside_building=True)
    with pytest.raises(RuntimeError, match=r"1 of 5 buildings \(20.0% of the buildings\).*bound of 2.0%"):
        _run(script, monkeypatch, tmp_path, inputs)
    assert not (tmp_path / "releases").exists()


def test_a_heavy_building_on_the_fallback_raises_although_few_buildings_are_on_it(
        script, monkeypatch, tmp_path):
    # 1 of 5 buildings (20 %) is under the bound of 50 %, but it carries 100 of 167 work weight (60 %).
    inputs = _write_inputs(tmp_path, outside_building=True, outside_weight=100.0)
    with pytest.raises(RuntimeError, match=r"work weight.*bound of 50.0%"):
        _run(script, monkeypatch, tmp_path, inputs, extra=("--max-nearest-municipality-share", "0.5"))


def test_a_failure_while_the_release_is_written_leaves_no_directory_and_no_staging_folder(
        script, monkeypatch, tmp_path, inputs):

    def broken_loader(path):
        raise RuntimeError("the model loader refuses the release")

    monkeypatch.setattr(script.potentials_stage, "load_potentials", broken_loader)
    with pytest.raises(RuntimeError, match="model loader refuses"):
        _run(script, monkeypatch, tmp_path, inputs)
    releases = tmp_path / "releases"
    assert not (releases / "t1").exists()
    assert list(releases.iterdir()) == []  # no .t1.partial-* staging folder either


def test_a_directory_that_appears_before_the_final_rename_is_not_replaced(script, monkeypatch, tmp_path, inputs):
    original = script._write_release

    def write_then_collide(ctx, staging):
        original(ctx, staging)
        ctx.out_dir.mkdir()  # another run with the same id finishes first
        (ctx.out_dir / "foreign.txt").write_text("not ours", encoding="utf-8")

    monkeypatch.setattr(script, "_write_release", write_then_collide)
    with pytest.raises(FileExistsError, match="appeared"):
        _run(script, monkeypatch, tmp_path, inputs)
    releases = tmp_path / "releases"
    assert [p.name for p in releases.iterdir()] == ["t1"]
    assert [p.name for p in (releases / "t1").iterdir()] == ["foreign.txt"]


def test_the_unplaced_bound_is_a_flag_and_is_kept_in_the_manifest(script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path, weights=(10.0, 30.0, 0.0, 7.0))  # m2 has a target but no weight
    out = _run(script, monkeypatch, tmp_path, inputs, extra=("--max-unplaced-share", "0.5"))
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert manifest["parameters"]["max_unplaced_share_of_district"] == 0.5
    assert manifest["no_building"]["ags"] == ["03151002"]


def test_a_reference_year_that_is_not_a_year_raises_and_names_the_site(script, monkeypatch, tmp_path, inputs):
    table = pd.read_csv(inputs["pinned"], dtype=str, keep_default_na=False)
    table.loc[table["site_id"] == "site_x", "reference_year"] = "2025-12-31"
    table.to_csv(inputs["pinned"], index=False)
    with pytest.raises(ValueError, match="site_x"):
        _run(script, monkeypatch, tmp_path, inputs)


def test_ledger_and_pinned_table_name_the_municipalities(release_dir):
    ledger = pd.read_csv(release_dir / "municipality_ledger.csv", dtype={"ags": str})
    assert list(ledger.columns[:2]) == ["ags", "municipality_name"]
    assert ledger.set_index("ags")["municipality_name"].to_dict() == {
        "03151001": "Alpha", "03151002": "Beta", "03151501": "Gamma"}
    # the employee count behind every target and the estimate flag; the unincorporated area has no row
    assert ledger["employees"].tolist()[:2] == [300, 100] and pd.isna(ledger["employees"].iloc[2])
    assert ledger["is_estimated"].tolist() == [False, True, False]
    estimator = pd.read_csv(release_dir / "suppressed_cells_ledger.csv", dtype={"ags": str, "kreis": str})
    assert estimator["ags"].tolist() == ["03151002"] and estimator["estimate"].tolist() == [100]
    applied = pd.read_csv(release_dir / "pinned_sites_applied.csv", dtype={"ags": str})
    assert list(applied.columns[:3]) == ["site_id", "ags", "municipality_name"]
    assert applied["municipality_name"].tolist() == ["Alpha"]
    handover = (release_dir / "HANDOVER.md").read_text(encoding="utf-8")
    assert "Gamma" in handover and "Beta" in handover  # no_total area and the review site's municipality


def test_every_municipal_total_is_met_and_extreme_factors_are_listed(release_dir):
    ledger = pd.read_csv(release_dir / "municipality_ledger.csv", dtype={"ags": str, "fill_factor_flag": str},
                         keep_default_na=False, na_values=[""]).fillna({"fill_factor_flag": ""})
    ok = ledger[ledger["status"] == "ok"]
    assert len(ok) == 2 and ((ok["weight_after"] - ok["target"]).abs() <= 1e-6 * ok["target"]).all()
    # Alpha: 644.75 on a free weight of 10 (factor about 64); Beta about 12; Gamma has no factor.
    assert ledger.set_index("ags")["fill_factor_flag"].to_dict() == {
        "03151001": "above_2", "03151002": "above_2", "03151501": ""}
    handover = (release_dir / "HANDOVER.md").read_text(encoding="utf-8")
    section = handover.split("## Fill factors for review")[1].split("## Files")[0]
    assert "03151001" in section and "03151501" in section and "2 flagged" in section


def test_fill_factor_flags_cover_below_inside_edges_above_and_missing(script):
    factors = pd.Series([0.3, 0.5, 1.0, 2.0, 2.5, np.nan])
    assert script.fill_factor_flags(factors, 0.5, 2.0).tolist() == [
        "below_0.5", "", "", "", "above_2", ""]


def test_fill_factor_review_bounds_are_a_cli_option(script, monkeypatch, tmp_path, inputs):
    out = _run(script, monkeypatch, tmp_path, inputs,
               extra=("--fill-factor-review-bounds", "0.5", "100"))
    ledger = pd.read_csv(out / "municipality_ledger.csv", dtype={"ags": str}, keep_default_na=False)
    assert (ledger["fill_factor_flag"] == "").all()
    assert tuple(script.build_parser().parse_args([]).fill_factor_review_bounds) == (0.5, 2.0)
    # The bounds that flagged the ledger are part of the release's recorded parameters.
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert manifest["parameters"]["fill_factor_review_bounds"] == [0.5, 100.0]


def test_a_municipal_total_that_is_not_met_raises_and_names_the_municipality(script, monkeypatch, tmp_path, inputs):
    real = script.rules.apply_controls

    def broken(*args, **kwargs):
        controlled, ledger = real(*args, **kwargs)
        ledger.loc[ledger["ags"] == "03151001", "weight_after"] *= 1.5
        return controlled, ledger

    monkeypatch.setattr(script.rules, "apply_controls", broken)
    monkeypatch.setattr(script, "read_municipal_employees", _stub_reader(script, _employees))
    with pytest.raises(RuntimeError, match="03151001"):
        script.main([
            "--release-id", "t1", "--potentials", str(inputs["potentials"]),
            "--employees-workbook", str(inputs["workbook"]), "--suppressed-priors", str(inputs["priors"]),
            "--pinned-sites", str(inputs["pinned"]), "--municipalities-zip", str(inputs["archive"]),
            "--municipalities-member", MEMBER, "--kreise", "03151",
            "--kreis-totals-table", str(inputs["table"]), "--out-dir", str(tmp_path / "releases" / "t1")])


def test_a_polygon_layer_without_municipality_names_raises_and_names_the_layer(
        script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path, with_gen=False)
    with pytest.raises(ValueError, match="vg250_gem.*GEN"):
        _run(script, monkeypatch, tmp_path, inputs)


def test_the_handover_states_that_the_no_total_weight_mixes_two_universes_with_etr_totals(
        release_dir, delivered_release):
    etr = " ".join((release_dir / "HANDOVER.md").read_text(encoding="utf-8").split())
    delivered = " ".join((delivered_release / "HANDOVER.md").read_text(encoding="utf-8").split())
    assert "mixes the two universes" in etr and "no_total_weight_kept" in etr
    assert "mixes the two universes" not in delivered


def _write_genesis_workbook(tmp_path, reference_date_row="Stichtag: 30.06.2025"):
    """A tiny workbook in the layout of GENESIS 13111-01-03-5 and the priors table of its one `.` cell."""
    # Layout: eight header rows (the fourth one holds the reference date), then ags, name and six count columns.
    header = [[f"title line {i}"] + [None] * 7 for i in range(8)]
    header[3][0] = reference_date_row
    rows = [
        ["DG", "Deutschland", 0, 0, 0, 0, 0, 0],                # the real workbook starts with aggregate rows
        ["03101", "Braunschweig, Stadt", 500, 0, 0, 0, 0, 0],   # kreisfreie Stadt: a municipality
        ["03151", "Gifhorn, Landkreis", 910, 0, 0, 0, 0, 0],    # Landkreis total, not a municipality
        ["03151001", "Numeric", 900, 0, 0, 0, 0, 0],
        ["03151030", "Dot", ".", 0, 0, 0, 0, 0],                # suppressed: residual 910 - 900
        ["03151040", "Dash", "-", 0, 0, 0, 0, 0],               # disclosed zero
    ]
    workbook = tmp_path / "genesis.xlsx"
    pd.DataFrame(header + rows).to_excel(workbook, header=False, index=False)
    priors = tmp_path / "genesis_priors.csv"
    pd.DataFrame({"ags": ["03151030"], "name": ["Dot"], "prior_value": [1.0]}).to_csv(priors, index=False)
    return workbook, priors


def test_read_municipal_employees_reads_a_workbook_and_fills_the_suppressed_cell(script, tmp_path):
    workbook, priors = _write_genesis_workbook(tmp_path)
    result = script.read_municipal_employees(workbook, priors)
    out = result.frame.set_index("ags")
    assert result.reference_date == "2025-06-30"
    assert result.ledger[["ags", "residual", "estimate"]].to_dict("records") == [
        {"ags": "03151030", "residual": 10, "estimate": 10}]
    # 10 estimated of 1410 employees, under the bound of the production config
    assert result.estimated["estimated_weight"] == 10 and result.estimated["in_scope_weight"] == 1410
    assert out["weight"].to_dict() == {"03101000": 500, "03151001": 900, "03151030": 10, "03151040": 0}
    assert out["kreis"].to_dict() == {"03101000": "03101", "03151001": "03151", "03151030": "03151",
                                      "03151040": "03151"}
    assert out["estimated"].to_dict() == {"03101000": False, "03151001": False, "03151030": True,
                                          "03151040": False}


def test_the_no_total_count_of_the_manifest_is_the_count_of_the_ledger(script, monkeypatch, tmp_path):
    # Delta holds only a building of weight 0 and has no municipal value: the ledger lists it as no_total
    # (it takes nothing off the district total), and the manifest counts the same municipalities.
    out = _run(script, monkeypatch, tmp_path, _write_inputs(tmp_path, zero_weight_area_building=True))
    ledger = pd.read_csv(out / "municipality_ledger.csv", dtype={"ags": str})
    in_ledger = sorted(ledger.loc[ledger["status"] == "no_total", "ags"])
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert in_ledger == ["03151501", "03151502"]
    assert manifest["no_total"] == {"count": 2, "ags": in_ledger}


@pytest.mark.parametrize("spelling", ["DENI01|DENI02", "DENI01| DENI02 |DENI02", "DENI01|DENI01|DENI02"])
def test_building_ids_of_a_site_are_split_stripped_and_deduplicated_like_in_the_rules(
        script, monkeypatch, tmp_path, spelling):
    inputs = _write_inputs(tmp_path, free_building_in_first_municipality=True)
    table = pd.read_csv(inputs["pinned"], dtype=str, keep_default_na=False)
    table.loc[table["site_id"] == "site_x", "building_ids"] = spelling
    table.to_csv(inputs["pinned"], index=False)
    out = _run(script, monkeypatch, tmp_path, inputs)
    applied = pd.read_csv(out / "pinned_sites_applied.csv")
    assert applied["n_buildings"].tolist() == [2] and applied["weight_after"].tolist() == [100.0]
    weights = gpd.read_file(out / "workplace_potentials.gpkg", layer="buildings")[WORK].tolist()
    # 100 split 10 : 30 over the two buildings of the site; the free building carries the rest of the target
    assert weights[:2] == [25.0, 75.0] and weights[-1] == 644.75


def test_read_municipal_employees_refuses_a_municipality_listed_twice_after_normalising(script, tmp_path):
    # "03101" is normalised to "03101000", which the workbook lists as well: the same municipality twice.
    workbook, priors = _write_genesis_workbook(tmp_path)
    frame = pd.read_excel(workbook, header=None)
    extra = pd.DataFrame([["03101000", "Braunschweig again", 500, 0, 0, 0, 0, 0]], columns=frame.columns)
    pd.concat([frame, extra], ignore_index=True).to_excel(workbook, header=False, index=False)
    with pytest.raises(RuntimeError, match="Duplicate municipal AGS.*03101000"):
        script.read_municipal_employees(workbook, priors)


def test_read_municipal_employees_honours_the_kreise_argument(script, tmp_path):
    workbook, priors = _write_genesis_workbook(tmp_path)
    everything = script.read_municipal_employees(workbook, priors).frame
    only_gifhorn = script.read_municipal_employees(workbook, priors, kreise=("03151",)).frame
    assert "03101000" in set(everything["ags"])
    assert set(only_gifhorn["ags"]) == {"03151001", "03151030", "03151040"}


def test_delivered_ids_polygon_keys_and_municipalities_are_named_when_they_are_wrong(
        script, monkeypatch, tmp_path, inputs):
    duplicated = gpd.read_file(inputs["potentials"], layer="buildings")
    duplicated.loc[1, "building_id"] = "DENI01"
    duplicated.to_file(inputs["potentials"], layer="buildings", driver="GPKG")
    with pytest.raises(ValueError, match="DENI01"):
        script.read_delivered_buildings(inputs["potentials"])

    (tmp_path / "bad_ars_root").mkdir()
    bad = _write_inputs(tmp_path / "bad_ars_root", bad_ars=True)
    with pytest.raises(ValueError, match="03151000050"):
        script.read_municipal_polygons(bad["archive"], MEMBER, "vg250_gem", ("03151",))

    (tmp_path / "dup_root").mkdir()
    clean = _write_inputs(tmp_path / "dup_root")
    monkeypatch.setattr(script, "read_municipal_employees", _stub_reader(script, lambda *a, **k: pd.DataFrame(
        {"ags": ["03151001", "03151001"], "kreis": ["03151"] * 2, "weight": [3, 4], "estimated": [False] * 2})))
    with pytest.raises(RuntimeError, match="03151001"):
        script.main(["--release-id", "t9", "--potentials", str(clean["potentials"]),
                     "--employees-workbook", str(clean["workbook"]), "--suppressed-priors", str(clean["priors"]),
                     "--pinned-sites", str(clean["pinned"]), "--municipalities-zip", str(clean["archive"]),
                     "--municipalities-member", MEMBER, "--kreise", "03151",
                     "--kreis-totals-table", str(clean["table"]), "--out-dir", str(tmp_path / "out9")])


def _set_site(inputs, **values):
    table = pd.read_csv(inputs["pinned"], dtype=str, keep_default_na=False)
    for column, value in values.items():
        table.loc[table["site_id"] == "site_x", column] = value
    table.to_csv(inputs["pinned"], index=False)


def test_a_district_whose_total_reaches_no_building_raises_before_anything_is_written(
        script, monkeypatch, tmp_path, inputs):
    # No municipality has a positive value: every building keeps its weight (67 in all) and the district
    # total of 1000 would silently vanish from the release.
    _set_site(inputs, status="review")
    no_values = lambda *a, **k: _employees(None, None).assign(weight=0)  # noqa: E731
    with pytest.raises(RuntimeError, match=r"Kreis 03151: total 1,000.00, weight after 67.00"):
        _run(script, monkeypatch, tmp_path, inputs, employees=no_values)
    assert not (tmp_path / "releases").exists()


def test_the_unplaced_share_is_a_share_of_the_whole_district_total(script, monkeypatch, tmp_path):
    # 500 of the total of 1000 stays with the unincorporated area; m2 (no weighted building) gets
    # 500 x 15 / 1000 = 7.5 unplaced: 0.75 % of the district total (under the 1 % bound), although it is
    # 1.5 % of the 500 that is distributed.
    inputs = _write_inputs(tmp_path, weights=(10.0, 30.0, 0.0, 500.0))
    employees_985_15 = lambda *a, **k: _employees(None, None).assign(weight=[985, 15])  # noqa: E731
    out = _run(script, monkeypatch, tmp_path, inputs, employees=employees_985_15)
    district = json.loads((out / "release.json").read_text(encoding="utf-8"))["totals"]["per_district"][0]
    assert district["unplaced_target"] == pytest.approx(7.5)
    assert district["weight_after"] + district["unplaced_target"] == pytest.approx(1000.0)


def test_supplier_columns_named_like_the_join_keys_reach_the_release_unchanged(script, monkeypatch, tmp_path, inputs):
    delivered = gpd.read_file(inputs["potentials"], layer="buildings")
    delivered["ags"] = ["supplier-a", "supplier-b", "supplier-c", "supplier-d"]
    delivered["kreis"] = ["k1", "k2", "k3", "k4"]
    delivered.to_file(inputs["potentials"], layer="buildings", driver="GPKG")
    delivered = gpd.read_file(inputs["potentials"], layer="buildings")  # the column order of the file
    out = _run(script, monkeypatch, tmp_path, inputs)
    release = gpd.read_file(out / "workplace_potentials.gpkg", layer="buildings")
    assert list(release.columns) == list(delivered.columns)
    for column in delivered.columns.drop([WORK, "geometry"]):
        assert release[column].equals(delivered[column]), column
    assert release[WORK].tolist() == [644.75, 100.0, 248.25, 7.0]


@pytest.mark.parametrize("headcount, accepted, extra, conflict", [
    ("100", "", ("--max-site-share", "0.1"), "below its headcount"),  # cap 74.475 < lower bound 100
    ("20", "", (), "below its delivered weight"),                     # 20 < delivered 30
    ("20", "yes", ("--max-site-share", "0.01"), "below its headcount"),  # the mark never covers the cap
    ("20", "yes", (), None),                                          # the named exception
])
def test_a_rule_that_would_lower_a_lower_bound_site_stops_for_review(
        script, monkeypatch, tmp_path, headcount, accepted, extra, conflict, inputs):
    _set_site(inputs, bound="lower bound", headcount=headcount, below_delivered_weight_accepted=accepted)
    if conflict:
        with pytest.raises(RuntimeError, match=rf"site_x.*{conflict}"):
            _run(script, monkeypatch, tmp_path, inputs, extra=extra)
        assert not (tmp_path / "releases").exists()
    else:
        out = _run(script, monkeypatch, tmp_path, inputs, extra=extra)
        assert pd.read_csv(out / "pinned_sites_applied.csv")["weight_after"].tolist() == [20.0]


def test_the_lowering_mark_on_a_row_that_is_no_applied_lower_bound_raises(script, monkeypatch, tmp_path, inputs):
    _set_site(inputs, below_delivered_weight_accepted="yes")  # bound "reported": the mark means nothing
    with pytest.raises(ValueError, match="site_x"):
        _run(script, monkeypatch, tmp_path, inputs)


@pytest.mark.parametrize("case", ["no reference date", "estimated share above the bound", "unknown Kreis"])
def test_read_municipal_employees_refuses_what_it_cannot_read_safely(script, tmp_path, case):
    if case == "no reference date":
        workbook, priors = _write_genesis_workbook(tmp_path, reference_date_row="title line 3")
        with pytest.raises(ValueError, match="reference date"):
            script.read_municipal_employees(workbook, priors)
    elif case == "estimated share above the bound":
        workbook, priors = _write_genesis_workbook(tmp_path)  # 10 of 1410 = 0.71 % estimated
        with pytest.raises(RuntimeError, match="employees_max_estimated_weight_share"):
            script.read_municipal_employees(workbook, priors, max_estimated_share=0.005)
    else:
        # Which 5-digit rows are kreisfreie Staedte is known only for the model region.
        workbook, priors = _write_genesis_workbook(tmp_path)
        with pytest.raises(ValueError, match="03255"):
            script.read_municipal_employees(workbook, priors, kreise=("03151", "03255"))


def test_stage_bounds_missing_from_the_config_fall_back_to_the_stage_defaults(
        script, monkeypatch, tmp_path, caplog, inputs):
    # The employees stage owns the defaults of its two bounds; a config without the keys gives those with a
    # warning, and the release says so.
    from braunschweig.data.census import employees
    config = tmp_path / "config_without_bounds.yml"
    config.write_text("config:\n  data_path: somewhere\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="prepare_workplace_potentials"):
        out = _run(script, monkeypatch, tmp_path, inputs,
                   extra=("--production-config", str(config)))
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    for key in (script.MAX_ESTIMATED_SHARE_KEY, script.MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY):
        assert any(key in message and "default of the employees stage" in message for message in warned), key
    handover = " ".join((out / "HANDOVER.md").read_text(encoding="utf-8").split())
    assert "from default of braunschweig.data.census.employees" in handover
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert manifest["parameters"]["max_estimated_share"] == employees.DEFAULT_MAX_ESTIMATED_WEIGHT_SHARE
    assert manifest["parameters"]["max_unexplained_residual_share"] == \
        employees.DEFAULT_MAX_UNEXPLAINED_RESIDUAL_SHARE
    assert all("default of braunschweig.data.census.employees" in source
               for source in manifest["bounds_source"].values())


def test_a_bound_set_by_a_run_overlay_raises_unless_the_flag_overrides_it(script, monkeypatch, tmp_path, inputs):
    # The script reads only the base config: a run overlay that sets a bound makes its value ambiguous.
    config_dir = tmp_path / "configs"
    (config_dir / "overlays").mkdir(parents=True)
    config = config_dir / "base.yml"
    config.write_text(f"config:\n  {script.MAX_ESTIMATED_SHARE_KEY}: 0.02\n"
                      f"  {script.MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY}: 0.01\n", encoding="utf-8")
    (config_dir / "overlays" / "run_a.yml").write_text(
        f"config:\n  {script.MAX_ESTIMATED_SHARE_KEY}: 0.05\n", encoding="utf-8")
    with pytest.raises(ValueError, match="run_a.yml"):
        _run(script, monkeypatch, tmp_path, inputs, extra=("--production-config", str(config)))
    out = _run(script, monkeypatch, tmp_path, inputs, extra=(
        "--production-config", str(config), "--max-estimated-share", "0.05", "--max-unexplained-residual-share", "0.01"))
    handover = " ".join((out / "HANDOVER.md").read_text(encoding="utf-8").split())
    assert "bound 0.05, from a command-line override" in handover

def test_workplace_release_once(script, monkeypatch, tmp_path):
    from scripts import prepare_building_potentials_2025 as candidate

    inputs = _write_inputs(tmp_path, weights=(10.0, 30.0, 20.0, 7.0),
                           free_building_in_first_municipality=True)
    raw = gpd.read_file(inputs["potentials"], layer="buildings")
    raw["building_id"] = raw["building_id"].replace({"DENI01": "way/123"})
    hospital = raw.loc[raw.building_id.eq("DENI03")].copy()
    hospital["building_id"] = "hospital"
    hospital[WORK] = 0.0
    hospital["bosserhof_class"] = "hospitals"
    hospital.geometry = [_square(1300, 100, 100)]
    raw = pd.concat([raw, hospital], ignore_index=True)
    raw.to_file(inputs["potentials"], layer="buildings", index=False)
    gpd.GeoDataFrame({"poi_id": ["node/1"]}, geometry=[_square(50, 50, 10).centroid],
                     crs=raw.crs).to_file(inputs["potentials"], layer="pois", index=False)
    frozen = _run(script, monkeypatch, tmp_path, inputs)
    monkeypatch.setattr(candidate.workplace, "read_municipal_employees", _stub_reader(
        candidate.workplace, _employees))
    monkeypatch.setattr(candidate.workplace, "REGION_KREISE", ("03151",))

    pd.DataFrame([{
        "source_id": "doc", "publisher": "Fixture", "document": "Site records", "record": "page 1",
        "locator": SOURCE_URL, "retrieved_on": "2025-12-31", "sha256": "",
    }]).to_csv(tmp_path / "sources.csv", index=False)
    daily = "assigned_Retail_Daily"
    uses = pd.DataFrame([
        {"decision_id": decision, "site_id": decision, "branch_id": decision, "purpose": purpose,
         "valid_from": "2025-01-01", "valid_until": "", "observed_on": "2025-12-31",
         "quantity": quantity, "unit": unit, "scope": "building", "method": method,
         "disposition": disposition, "source_ids": "doc", "coverage": coverage,
         "old_component": "", "reason": "Fixture site record"}
        for decision, purpose, quantity, unit, method, disposition, coverage in [
            ("shop", daily, "100", "sales_m2", "measured", "accepted", "complete"),
            ("hospital", WORK, "", "jobs", "presence", "review", "partial"),
        ]
    ])
    uses.to_csv(tmp_path / "uses.csv", index=False)
    pd.DataFrame([
        ("shop", "way/123", "1", "same premises"),
        ("hospital", "hospital", "1", "same premises"),
    ], columns=["decision_id", "building_id", "share", "match_basis"]).to_csv(tmp_path / "links.csv", index=False)

    manifest = {
        "version": 1, "delivery": {"path": str(inputs["potentials"]), "vintage": "fixture raw"},
        "effective": {"path": str(frozen / "workplace_potentials.gpkg"), "vintage": "fixture calibration"},
        "sources": "sources.csv", "site_uses": "uses.csv", "site_buildings": "links.csv",
        "statistical_references": {"work": "SvB and ETR fixture", "school": "fixture", "childcare": "fixture"},
        "workplace": {
            "employees_workbook": str(inputs["workbook"]), "suppressed_priors": str(inputs["priors"]),
            "pinned_sites": str(inputs["pinned"]), "municipalities_zip": str(inputs["archive"]),
            "municipalities_member": MEMBER, "kreis_totals_table": str(inputs["table"]),
        },
    }
    manifest_path = tmp_path / "manifest.json"

    def build(release_id):
        out = tmp_path / release_id
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        assert candidate.main(["--as-of", "2025-12-31", "--manifest", str(manifest_path),
                               "--release-id", release_id, "--out-dir", str(out)]) == 0
        return out

    def weights(path):
        return gpd.read_file(path, layer="buildings").set_index("building_id")[WORK].sort_index()

    replay = build("replay")
    pd.testing.assert_series_equal(weights(replay / candidate.GPKG),
                                   weights(frozen / "workplace_potentials.gpkg"), check_exact=True)

    pins = pd.read_csv(inputs["pinned"], dtype=str, keep_default_na=False)
    pins.loc[0, ["building_ids", "headcount", "bound"]] = ["way/123|DENI02", "150", "lower bound"]
    pins.loc[1, ["site_id", "building_ids", "bound"]] = ["hospital", "hospital", "presence only"]
    pins.to_csv(tmp_path / "reviewed_pins.csv", index=False)
    manifest["workplace"]["reviewed_pins"] = "reviewed_pins.csv"
    reviewed = build("reviewed")

    workplace = reviewed / "workplace"
    result = gpd.read_file(workplace / "workplace_potentials.gpkg", layer="buildings").set_index("building_id")
    pd.testing.assert_series_equal(result[WORK].sort_index(), weights(reviewed / candidate.GPKG), check_exact=True)
    assert result.loc["way/123", daily] == 100
    assert result.loc[["way/123", "DENI02"], WORK].sum() == pytest.approx(150)
    assert result.loc["DENI07", WORK] == pytest.approx(594.75)
    assert result.loc["DENI03", WORK] == pytest.approx(248.25)
    assert result.loc["hospital", WORK] == 0

    applied = pd.read_csv(workplace / "pinned_sites_applied.csv").set_index("site_id")
    assert applied.index.tolist() == ["site_x"]
    assert applied.loc["site_x", "n_buildings"] == 2
    assert applied.loc["site_x", "weight_before"] == 40
    assert applied.loc["site_x", "bound"] == "lower bound"
    ledger = pd.read_csv(workplace / "municipality_ledger.csv", dtype={"ags": str}).set_index("ags")
    assert ledger.loc["03151002", "employees"] == 100
    assert bool(ledger.loc["03151002", "is_estimated"])
    assert ledger.loc["03151001", "weight_after"] == pytest.approx(744.75)
    assert set(pyogrio.list_layers(reviewed / "workplace_input.gpkg")[:, 0]) == {"buildings", "zones", "pois"}

    # The production path: the manifest gives reviewed updates, the build merges them into the pinned sites.
    updates = pins.iloc[[0, 1]].copy()
    updates["site_id"] = ["site_x", "site_r"]
    updates.loc[1, ["ags", "building_ids", "headcount", "status", "reference_year", "headcount_unit", "bound"]] = [
        "03151002", "hospital", "", "review", "2025", "none (presence only)", "presence only"]
    updates.to_csv(tmp_path / "pin_updates.csv", index=False)
    del manifest["workplace"]["reviewed_pins"]
    manifest["workplace"]["pin_updates"] = "pin_updates.csv"
    updated = build("updated")
    merged = pd.read_csv(updated / "pinned_sites_reviewed.csv", dtype=str, keep_default_na=False)
    # Both original sites are replaced by their update. One review row is presence-only without a headcount
    # (as in the committed pin updates): the present headcounts are still written as whole numbers ("150",
    # never "150.0") and the missing one as an empty cell.
    assert merged["site_id"].tolist() == ["site_x", "site_r"]
    assert merged["headcount"].tolist() == ["150", ""]
    assert "150.0" not in (updated / "pinned_sites_reviewed.csv").read_text(encoding="utf-8")
    reread = candidate.workplace.read_pinned_sites(updated / "pinned_sites_reviewed.csv")
    assert reread["headcount"].isna().tolist() == [False, True]
    assert merged["building_ids"].tolist() == ["way/123|DENI02", "hospital"]
    work = json.loads((updated / "workplace" / "release.json").read_text(encoding="utf-8"))
    # Outside the repository root the release records the file name only: no staging directory in it.
    assert work["inputs"]["pinned_sites"]["path"] == "pinned_sites_reviewed.csv"


def test_release_records_the_published_path_of_staged_inputs_not_the_staging_one(script, monkeypatch, tmp_path):
    # An enclosing release stages the potentials and a merged pinned-sites table and renames the staging
    # directory afterwards: the workplace release must name the final paths (#748 review finding).
    repo = tmp_path / "repo"
    repo.mkdir()
    inputs = _write_inputs(repo)
    monkeypatch.setattr(script, "REPO_ROOT", repo)
    monkeypatch.setattr(script, "read_municipal_employees", _stub_reader(script, _employees))
    staging = repo / "releases" / ".enclosing.tmp123" / "candidate"
    staging.mkdir(parents=True)
    staged_pins = staging / "pinned_sites_reviewed.csv"
    shutil.copy(inputs["pinned"], staged_pins)
    published = repo / "releases" / "enclosing"
    args = script.build_parser().parse_args([
        "--release-id", "t1", "--potentials", str(inputs["potentials"]),
        "--employees-workbook", str(inputs["workbook"]), "--suppressed-priors", str(inputs["priors"]),
        "--pinned-sites", str(staged_pins), "--municipalities-zip", str(inputs["archive"]),
        "--municipalities-member", MEMBER, "--kreise", "03151",
        "--kreis-totals-table", str(inputs["table"]), "--out-dir", str(staging / "workplace")])
    script.run_release(args, published_dir=published / "workplace", published_pinned_sites=published / staged_pins.name)
    manifest = json.loads((staging / "workplace" / "release.json").read_text(encoding="utf-8"))
    assert manifest["inputs"]["pinned_sites"]["path"] == "releases/enclosing/pinned_sites_reviewed.csv"
    assert manifest["inputs"]["pinned_sites"]["sha256"] == synpp_tokens.text_file_sha256(staged_pins)
    assert "tmp123" not in (staging / "workplace" / "release.json").read_text(encoding="utf-8")
