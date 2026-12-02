"""End-to-end tests of scripts/prepare_workplace_potentials.py (#709, ADR-0216) on a synthetic fixture.

Fixture (EPSG:25832, 1 km municipal squares east of each other, 100 m building squares): municipality
m1 (AGS 03151001) holds buildings DENI01 (weight 10) and DENI02 (30), m2 (03151002) holds DENI03 (20),
and an unincorporated square (03151501) holds DENI04 (7). The municipal employees are m1 300, m2 100
(the unincorporated area has no value); the district total is 1000. So 7 stays with the unincorporated
area, 993 is split 744.75 : 248.25, and a pinned site of 100 on DENI02 leaves 644.75 for DENI01.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import box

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
    spec.loader.exec_module(module)
    return module


def _square(x, y, size):
    return box(X0 + x, Y0 + y, X0 + x + size, Y0 + y + size)


def _write_inputs(root: Path, weights=(10.0, 30.0, 20.0, 7.0)) -> dict:
    """Write the delivered potentials, polygon archive, pinned sites and district table."""
    potentials = root / "08_redistribution.gpkg"
    n = len(ID)
    buildings = gpd.GeoDataFrame({
        "building_id": ID, "zone_no": pd.array([1, 1, 2, None], dtype="Int64"),
        "name": ["a", None, "c", "d"], "label_en": ["office"] * n, "bosserhof_class": ["offices"] * n,
        "storeys": [1, 2, 1, 1], "floor_area_m2": [100.0, 200.0, 100.0, 50.0],
        WORK: list(weights),
        **{c: [1.0] * n for c in stage.SOURCE_TO_POTENTIAL if c != WORK},
        "value_assumed": [""] * n,
    }, geometry=[_square(100, 100, 100), _square(300, 100, 100), _square(1100, 100, 100),
                 _square(2100, 100, 100)], crs="EPSG:25832")
    buildings.to_file(potentials, layer="buildings", driver="GPKG")
    zones = gpd.GeoDataFrame({"NO": [1, 2], "NAME": ["zone one", "zone two"], "target_Workers": [40.0, 0.0]},
                             geometry=[_square(0, 0, 1000), _square(1000, 0, 1000)], crs="EPSG:25832")
    zones.to_file(potentials, layer="zones", driver="GPKG")

    municipal = gpd.GeoDataFrame(
        {"ARS": ["031510001001", "031510002002", "031510000501"]},
        geometry=[_square(0, 0, 1000), _square(1000, 0, 1000), _square(2000, 0, 1000)], crs="EPSG:25832")
    gpkg = root / "DE_VG250.gpkg"
    municipal.to_file(gpkg, layer="vg250_gem", driver="GPKG")
    archive = root / "vg250.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(gpkg, MEMBER)

    pinned = root / "pinned.csv"
    pd.DataFrame([
        {"site_id": "site_x", "ags": "03151001", "building_ids": "DENI02", "headcount": "100",
         "status": "apply", "reference_year": "2025", "headcount_unit": "persons", "bound": "reported",
         "source": SOURCE_URL, "note": ""},
        {"site_id": "site_r", "ags": "03151002", "building_ids": "", "headcount": "",
         "status": "review", "reference_year": "", "headcount_unit": "", "bound": "",
         "source": "https://example.org/review-source", "note": "outline not found"},
    ]).to_csv(pinned, index=False)
    table = root / "kreis.csv"
    pd.DataFrame({"kreis": ["03151"], "employed_2025": [1000], "source": ["test"]}).to_csv(table, index=False)
    workbook, priors = root / "workbook.xlsx", root / "priors.csv"
    workbook.write_bytes(b"workbook stand-in")
    priors.write_bytes(b"priors stand-in")
    return {"potentials": potentials, "archive": archive, "pinned": pinned, "table": table,
            "workbook": workbook, "priors": priors}


WORK = "assigned_Workers"


def _employees(workbook, priors):
    return pd.DataFrame({"ags": ["03151001", "03151002"], "kreis": ["03151", "03151"],
                         "weight": [300, 100], "estimated": [False, False]})


def _run(script, monkeypatch, root, inputs, release_id="t1", extra=()):
    monkeypatch.setattr(script, "read_municipal_employees", _employees)
    out = root / "releases" / release_id
    code = script.main([
        "--release-id", release_id, "--potentials", str(inputs["potentials"]),
        "--employees-workbook", str(inputs["workbook"]), "--suppressed-priors", str(inputs["priors"]),
        "--pinned-sites", str(inputs["pinned"]), "--municipalities-zip", str(inputs["archive"]),
        "--municipalities-member", MEMBER, "--kreise", "03151",
        "--kreis-totals-table", str(inputs["table"]), "--out-dir", str(out), *extra])
    assert code == 0
    return out


def test_release_holds_every_delivered_row_and_column_and_changes_only_the_work_weight(
        script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path)
    out = _run(script, monkeypatch, tmp_path, inputs)
    release_path = out / "workplace_potentials.gpkg"
    assert [name for name, _ in pyogrio.list_layers(release_path)] == ["buildings"]
    delivered = gpd.read_file(inputs["potentials"], layer="buildings")
    release = gpd.read_file(release_path, layer="buildings")
    assert release.crs == delivered.crs and list(release.columns) == list(delivered.columns)
    for column in delivered.columns.drop(WORK):
        assert release[column].equals(delivered[column]), column
    assert release.geometry.to_wkb().equals(delivered.geometry.to_wkb())
    # DENI04 (unincorporated, no municipal value) keeps its weight; 993 = 1000 - 7 is split 3:1.
    assert release[WORK].tolist() == [644.75, 100.0, 248.25, 7.0]
    assert not (release[WORK] == delivered[WORK]).all()


def test_release_refuses_an_existing_directory(script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path)
    (tmp_path / "releases" / "t1").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        _run(script, monkeypatch, tmp_path, inputs)


def test_release_json_lists_every_input_and_output_with_its_hash(script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path)
    out = _run(script, monkeypatch, tmp_path, inputs)
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert manifest["release_id"] == "t1" and manifest["parameters"]["max_site_share"] == 0.9
    assert set(manifest["inputs"]) == {"potentials", "employees_workbook", "suppressed_priors",
                                       "pinned_sites", "municipalities_zip", "kreis_totals_table"}
    written = {p.name for p in out.iterdir()} - {"release.json"}
    assert set(manifest["outputs"]) == written >= {
        "workplace_potentials.gpkg", "building_changes.csv", "municipality_ledger.csv", "zone_sums.csv",
        "pinned_sites_applied.csv", "HANDOVER.md"}
    files = {"potentials": inputs["potentials"], "employees_workbook": inputs["workbook"],
             "suppressed_priors": inputs["priors"], "pinned_sites": inputs["pinned"],
             "municipalities_zip": inputs["archive"], "kreis_totals_table": inputs["table"]}
    records = [(files[name], record) for name, record in manifest["inputs"].items()]
    records += [(out / name, record) for name, record in manifest["outputs"].items()]
    for path, record in records:
        assert record["size_bytes"] == path.stat().st_size and record["sha256"] == script.file_sha256(path)
    assert manifest["no_total"] == {"count": 1, "ags": ["03151501"]}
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


def test_release_reopens_with_the_model_loader(script, monkeypatch, tmp_path):
    out = _run(script, monkeypatch, tmp_path, _write_inputs(tmp_path))
    loaded = stage.load_potentials(str(out / "workplace_potentials.gpkg"))
    assert len(loaded) == len(ID) and loaded["potential_work"].sum() == pytest.approx(1000.0)


def test_two_runs_give_identical_weights(script, monkeypatch, tmp_path):
    inputs = _write_inputs(tmp_path)
    first = _run(script, monkeypatch, tmp_path, inputs, "t1")
    second = _run(script, monkeypatch, tmp_path, inputs, "t2")
    weights = [gpd.read_file(o / "workplace_potentials.gpkg", layer="buildings")[WORK].to_numpy()
               for o in (first, second)]
    assert np.array_equal(*weights)
    assert (first / "building_changes.csv").read_bytes() == (second / "building_changes.csv").read_bytes()


def test_delivered_totals_keep_every_district_sum(script, monkeypatch, tmp_path):
    out = _run(script, monkeypatch, tmp_path, _write_inputs(tmp_path), extra=("--kreis-totals", "delivered"))
    totals = json.loads((out / "release.json").read_text(encoding="utf-8"))["totals"]
    assert totals["work_weight_after"] == pytest.approx(totals["work_weight_before"])


def test_unplaced_share_above_one_percent_raises(script, monkeypatch, tmp_path):
    # DENI03 has no weight, so the target of its municipality (a quarter of the district) has no building.
    inputs = _write_inputs(tmp_path, weights=(10.0, 30.0, 0.0, 7.0))
    with pytest.raises(RuntimeError, match="unplaced"):
        _run(script, monkeypatch, tmp_path, inputs)
    assert not (tmp_path / "releases").exists() or not any((tmp_path / "releases").iterdir())


def test_handover_names_the_pinned_and_the_review_sites(script, monkeypatch, tmp_path):
    out = _run(script, monkeypatch, tmp_path, _write_inputs(tmp_path))
    text = " ".join((out / "HANDOVER.md").read_text(encoding="utf-8").split())
    applied = pd.read_csv(out / "pinned_sites_applied.csv")
    assert applied["site_id"].tolist() == ["site_x"] and applied["weight_after"].tolist() == [100.0]
    assert "site_x" in text and "site_r" in text and "https://example.org/review-source" in text
    assert "zone two" in text  # a delivered work target of zero in a municipality with employees
    assert "potentials pipeline" in text


def test_list_buildings_prints_the_positive_buildings_inside_an_outline(script, tmp_path, capsys):
    inputs = _write_inputs(tmp_path)
    outline = gpd.GeoDataFrame({"Standort": ["Site A", "Site B"]},
                               geometry=[_square(50, 50, 400), _square(1050, 50, 400)],
                               crs="EPSG:25832").to_crs("EPSG:4326")
    outline_file = tmp_path / "outline.geojson"
    outline.to_file(outline_file, driver="GeoJSON")
    script.main(["--list-buildings", str(outline_file), "--site", "Site A",
                 "--potentials", str(inputs["potentials"]), "--municipalities-zip", str(inputs["archive"]),
                 "--municipalities-member", MEMBER, "--kreise", "03151"])
    assert "building_ids: DENI01|DENI02" in capsys.readouterr().out
