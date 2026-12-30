"""Tests for the VerBindungen data layer (#124 P1).

Covers the download-script pure helpers, the loader parsing helpers and the
loader stage invariants on small synthetic fixtures. No network, no large data.

Run with::

    python scripts/run_tests.py tests/test_verbindungen_data.py -v
"""
from __future__ import annotations

import os
import pathlib
import sys

import pandas as pd
import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))


# --- download script helpers ------------------------------------------------

def test_a_missing_or_changed_file_is_unpacked_and_an_accepted_one_is_kept(tmp_path):
    from download_verbindungen import _sha256_of, needs_unpacking
    target = tmp_path / "present.csv"
    assert needs_unpacking(str(target), ("0" * 64,), force=False) is True
    target.write_bytes(b"hello")
    good = _sha256_of(str(target))
    assert needs_unpacking(str(target), ("0" * 64, good), force=False) is False
    assert needs_unpacking(str(target), ("0" * 64,), force=False) is True
    assert needs_unpacking(str(target), (good,), force=True) is True


def _package(tmp_path, monkeypatch, leave_out=()):
    """A small package in the layout of the ministry, with its pins, in place of the 0.63 GB one."""
    import hashlib
    import zipfile

    import download_verbindungen as script
    members = {name: name.encode() for name in (*script.SHAPE_MEMBERS, *script.FILES)
               if name != script.SHAPE_ZIP and name not in leave_out}
    path = tmp_path / script.PACKAGE_NAME
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    with zipfile.ZipFile(path) as package:
        script.unpack(package, script.SHAPE_ZIP, str(tmp_path / "expected.zip"))
    pins = {name: (hashlib.sha256(name.encode()).hexdigest(),) for name in script.FILES}
    pins[script.SHAPE_ZIP] = (script._sha256_of(str(tmp_path / "expected.zip")),)
    monkeypatch.setattr(script, "FILES", pins)
    monkeypatch.setattr(script, "PACKAGE_SHA256", script._sha256_of(str(path)))
    monkeypatch.setattr(script, "download", lambda *a: pytest.fail("the package is there, nothing to download"))
    return script


def test_the_package_in_the_folder_gives_all_files_under_the_names_the_stages_read(tmp_path, monkeypatch):
    import zipfile
    script = _package(tmp_path, monkeypatch)
    assert script.main(["--dest", str(tmp_path)]) == 0
    assert all((tmp_path / name).is_file() for name in script.FILES)
    with zipfile.ZipFile(tmp_path / script.SHAPE_ZIP) as archive:
        assert sorted(archive.namelist()) == sorted(script.SHAPE_MEMBERS)
    provenance = (tmp_path / "PROVENANCE.md").read_text(encoding="utf-8")
    assert "31.12.2019" in provenance and "LICENSE_FREE_USE_OPEN_DATA" in provenance
    assert script.PACKAGE_URL in provenance and all(name in provenance for name in script.FILES)


def test_a_package_without_one_of_the_tables_fails_and_names_it(tmp_path, monkeypatch, capsys):
    name = "SvBaGeB_Statisch_WO_Verkehrszellen.csv"
    script = _package(tmp_path, monkeypatch, leave_out=(name,))
    assert script.main(["--dest", str(tmp_path)]) == 2
    assert f"{name}: missing" in capsys.readouterr().err
    assert name not in (tmp_path / "PROVENANCE.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("checked_version", [True, False])
def test_a_missing_package_is_downloaded_and_another_version_only_warns(tmp_path, monkeypatch, capsys,
                                                                        checked_version):
    script = _package(tmp_path, monkeypatch)
    if not checked_version:
        monkeypatch.setattr(script, "PACKAGE_SHA256", "0" * 64)
    asked = []

    def fake_download(url, target):
        asked.append(url)
        target.write_bytes((tmp_path / script.PACKAGE_NAME).read_bytes())
        return script._sha256_of(str(target)), target.stat().st_size
    monkeypatch.setattr(script, "download", fake_download)
    destination = tmp_path / "empty"
    assert script.main(["--dest", str(destination)]) == 0  # the files are checked one by one
    assert asked == [script.PACKAGE_URL]
    assert all((destination / name).is_file() for name in script.FILES)
    assert ("differs from the version" in capsys.readouterr().out) is not checked_version


# --- zones loader -----------------------------------------------------------

ZGB_SCOPE = ["03101", "03151"]


def _load_fixture_cells(tmp_path):
    import geopandas as gpd
    from tests.fixtures.verbindungen_fixtures import write_cells_shapefile_zip
    zip_path = write_cells_shapefile_zip(tmp_path)
    return gpd.read_file(f"zip://{zip_path}!verbindungen-verkehrszellen.shp")


def test_parse_ags_list_splits_pads_dedupes():
    from braunschweig.data.verbindungen.zones import parse_ags_list
    assert parse_ags_list("03101000") == ["03101000"]
    assert parse_ags_list("03151001,03151002") == ["03151001", "03151002"]
    assert parse_ags_list("02000000,02000000") == ["02000000"]  # dedupe
    assert parse_ags_list(" 3101000 ") == ["03101000"]          # pad + strip


def test_parse_ags_list_drops_dbf_truncation_fragments():
    # The DBF ags_0 field truncates at 254 chars; a cut-off trailing segment
    # must be DROPPED, never zero-padded into a fake AGS code.
    from braunschweig.data.verbindungen.zones import parse_ags_list
    assert parse_ags_list("03151001,03") == ["03151001"]
    assert parse_ags_list("07233055,07233") == ["07233055"]  # 5-digit fragment


def test_cell_kreis_id_raises_on_mixed_kreise():
    from braunschweig.data.verbindungen.zones import cell_kreis_id
    assert cell_kreis_id(["03151001", "03151002"]) == "03151"
    with pytest.raises(ValueError):
        cell_kreis_id(["03151001", "03101000"])


def test_build_zones_frames_clips_scope_and_maps_communes(tmp_path):
    from braunschweig.data.verbindungen.zones import build_zones_frames
    from tests.fixtures.verbindungen_fixtures import make_municipalities_gdf
    gdf_raw = _load_fixture_cells(tmp_path)
    df_cells, df_cell_commune, stats = build_zones_frames(
        gdf_raw, make_municipalities_gdf(), scope=ZGB_SCOPE,
        max_fallback_share=0.60,
    )
    # vg250-9 (09999) and vg250-99 (09999, DBF-truncated ags_0) are out of
    # scope; the truncated cell must be clipped away, not crash the stage.
    assert set(df_cells["cell_id"]) == {"stadtteil-1", "stadtteil-2", "vg250-3"}
    assert "vg250-99" not in set(df_cells["cell_id"])
    assert df_cells.crs.to_epsg() == 25832
    assert bool(df_cells.set_index("cell_id").loc["stadtteil-1", "is_stadtteil"]) is True
    assert df_cells.set_index("cell_id").loc["vg250-3", "kreis_id"] == "03151"
    # direct AGS matches: 03101000 -> 031010001000 (both stadtteil cells),
    # 03151001 -> 031510000001
    mapping = df_cell_commune.set_index(["cell_id", "commune_id"])
    assert ("stadtteil-1", "031010001000") in mapping.index
    assert ("vg250-3", "031510000001") in mapping.index
    # geometric fallback: AGS 03151002 has no dict match; commune 031510029999
    # lies inside vg250-3 and must be recovered via the fallback with the flag.
    assert ("vg250-3", "031510029999") in mapping.index
    assert bool(mapping.loc[("vg250-3", "031510029999"), "via_fallback"]) is True
    # 3 primary AGS matches (03101000 x2 + 03151001), 1 fallback (03151002).
    assert stats["n_ags_primary"] == 3 and stats["n_ags_fallback"] == 1
    # full commune coverage: every in-scope fixture commune is reachable from
    # at least one cell (nothing silently dropped from the mapping).
    assert set(df_cell_commune["commune_id"]) == {
        "031010001000", "031510000001", "031510029999"}


def test_build_zones_frames_raises_above_fallback_bound(tmp_path):
    from braunschweig.data.verbindungen.zones import build_zones_frames
    from tests.fixtures.verbindungen_fixtures import make_municipalities_gdf
    gdf_raw = _load_fixture_cells(tmp_path)
    with pytest.raises(RuntimeError):
        build_zones_frames(gdf_raw, make_municipalities_gdf(), scope=ZGB_SCOPE,
                           max_fallback_share=0.10)


def test_build_zones_frames_raises_on_uncovered_commune(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from braunschweig.data.verbindungen.zones import build_zones_frames
    from tests.fixtures.verbindungen_fixtures import make_municipalities_gdf
    gdf_raw = _load_fixture_cells(tmp_path)
    # A 4th in-scope commune (Kreis prefix 03151) far OUTSIDE every fixture
    # cell: its AGS-8 (ars_to_ags8('031510099000') = '03151000') matches no
    # cell AGS and its representative point falls in no cell polygon, so it
    # can never appear in df_cell_commune -> the coverage check must raise.
    far_away = gpd.GeoDataFrame(
        {"commune_id": ["031510099000"]},
        geometry=[box(700000.0, 5900000.0, 701000.0, 5901000.0)],
        crs="EPSG:25832",
    )
    df_mun = pd.concat([make_municipalities_gdf(), far_away], ignore_index=True)
    with pytest.raises(RuntimeError, match="coverage"):
        build_zones_frames(gdf_raw, df_mun, scope=ZGB_SCOPE,
                           max_fallback_share=0.60)


# --- work_od loader ----------------------------------------------------------

def test_clip_qzm_keeps_internal_and_reports_boundary(tmp_path):
    from braunschweig.data.verbindungen.work_od import clip_qzm_to_cells, read_qzm_csv
    from tests.fixtures.verbindungen_fixtures import write_qzm_csv
    p = tmp_path / "qzm.csv"
    write_qzm_csv(p, [
        ("stadtteil-1", "stadtteil-1", 100),
        ("stadtteil-1", "vg250-3", 20),
        ("stadtteil-1", "vg250-999", 30),   # outbound (dest outside)
        ("vg250-999", "vg250-3", 40),       # inbound (origin outside)
        ("vg250-777", "vg250-888", 50),     # fully external
    ])
    df = read_qzm_csv(str(p))
    clipped, stats = clip_qzm_to_cells(df, {"stadtteil-1", "stadtteil-2", "vg250-3"})
    assert len(clipped) == 2
    assert clipped["commuters"].sum() == 120
    assert stats["outbound_commuters"] == 30
    assert stats["inbound_commuters"] == 40
    assert list(clipped.columns) == ["origin_cell_id", "destination_cell_id", "commuters"]


def test_clip_qzm_raises_on_empty_internal_result(tmp_path):
    from braunschweig.data.verbindungen.work_od import clip_qzm_to_cells, read_qzm_csv
    from tests.fixtures.verbindungen_fixtures import write_qzm_csv
    p = tmp_path / "qzm.csv"
    write_qzm_csv(p, [("vg250-777", "vg250-888", 50)])
    df = read_qzm_csv(str(p))
    with pytest.raises(RuntimeError):
        clip_qzm_to_cells(df, {"stadtteil-1"})


def test_read_qzm_rejects_censoring_violation(tmp_path):
    from braunschweig.data.verbindungen.work_od import read_qzm_csv
    from tests.fixtures.verbindungen_fixtures import write_qzm_csv
    p = tmp_path / "qzm.csv"
    write_qzm_csv(p, [("stadtteil-1", "stadtteil-1", 5)])  # < 10 impossible upstream
    with pytest.raises(RuntimeError):
        read_qzm_csv(str(p))


# --- margins loader ----------------------------------------------------------

def test_read_statisch_parses_semicolon_and_dominanz(tmp_path):
    from braunschweig.data.verbindungen.margins import read_statisch_csv
    from tests.fixtures.verbindungen_fixtures import write_statisch_csv
    p = tmp_path / "wo.csv"
    write_statisch_csv(p, [
        {"WO_verb_zell_id": "stadtteil-1", "SvB_aGeB": 5240},
        {"WO_verb_zell_id": "vg250-3", "SvB_aGeB": "*"},
    ])
    df = read_statisch_csv(str(p), value_name="workers_at_home")
    df = df.set_index("cell_id")
    assert int(df.loc["stadtteil-1", "workers_at_home"]) == 5240
    assert pd.isna(df.loc["vg250-3", "workers_at_home"])


def test_read_statisch_rejects_unparseable_values(tmp_path):
    # '*' is the ONLY documented Dominanz suppression marker; any other
    # unparseable token is a data-quality regression and must fail loudly
    # (naming the file and the offending token), never be silently NA'd.
    from braunschweig.data.verbindungen.margins import read_statisch_csv
    from tests.fixtures.verbindungen_fixtures import write_statisch_csv
    p = tmp_path / "wo.csv"
    write_statisch_csv(p, [
        {"WO_verb_zell_id": "stadtteil-1", "SvB_aGeB": 5240},
        {"WO_verb_zell_id": "vg250-3", "SvB_aGeB": "abc"},
    ])
    with pytest.raises(RuntimeError) as exc_info:
        read_statisch_csv(str(p), value_name="workers_at_home")
    assert "abc" in str(exc_info.value)
    assert "wo.csv" in str(exc_info.value)


def test_build_margins_frame_raises_on_duplicate_cell_id_in_wo():
    # A duplicate cell_id in the WO source (data-quality regression upstream)
    # must raise -- a naive left-merge would otherwise silently fan out the
    # joined row instead of corrupting every downstream margin invisibly.
    from braunschweig.data.verbindungen.margins import build_margins_frame
    df_wo = pd.DataFrame({
        "cell_id": ["stadtteil-1", "stadtteil-1"],
        "workers_at_home": pd.array([100, 110], dtype="Int64"),
    })
    df_ao = pd.DataFrame({
        "cell_id": ["stadtteil-1"],
        "workers_at_workplace": pd.array([80], dtype="Int64"),
    })
    with pytest.raises(RuntimeError, match="duplicate cell_id"):
        build_margins_frame(df_wo, df_ao, cell_ids=["stadtteil-1", "stadtteil-2"])


def test_margins_outer_merge_covers_all_cells(tmp_path):
    from braunschweig.data.verbindungen.margins import build_margins_frame, read_statisch_csv
    from tests.fixtures.verbindungen_fixtures import write_statisch_csv
    wo, ao = tmp_path / "wo.csv", tmp_path / "ao.csv"
    write_statisch_csv(wo, [{"WO_verb_zell_id": "stadtteil-1", "SvB_aGeB": 100}])
    # AO file uses the same id column name convention with AO prefix
    write_statisch_csv(ao, [{"WO_verb_zell_id": "stadtteil-2", "SvB_aGeB": 50}])
    df = build_margins_frame(
        read_statisch_csv(str(wo), "workers_at_home"),
        read_statisch_csv(str(ao), "workers_at_workplace"),
        cell_ids=["stadtteil-1", "stadtteil-2", "vg250-3"],
    )
    df = df.set_index("cell_id")
    assert int(df.loc["stadtteil-1", "workers_at_home"]) == 100
    assert pd.isna(df.loc["vg250-3", "workers_at_home"])
    assert int(df.loc["stadtteil-2", "workers_at_workplace"]) == 50
    assert len(df) == 3


# --- config wiring -----------------------------------------------------------

_VERBINDUNGEN_WIRED_CONFIGS = [
    # dev fixture (wired in #124 phase 1) + the three composed scale configs
    # (the stage fail-earlies on missing reference files by design, so wiring
    # must follow the data).
    ("configs/fixtures/config_popsim_mid_braunschweig.yml", None),
    ("configs/base_bs.yml", "configs/overlays/test_1pct.yml"),
    ("configs/base_bs.yml", "configs/overlays/test_25pct.yml"),
    ("configs/base_bs.yml", "configs/overlays/test_100pct.yml"),
]


@pytest.mark.parametrize("base_name,overlay_name", _VERBINDUNGEN_WIRED_CONFIGS)
def test_configs_run_verbindungen_validation(base_name, overlay_name):
    import yaml
    if overlay_name is None:
        with open(REPO_ROOT / base_name, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
    else:
        from braunschweig.config_compose import compose
        cfg = compose(str(REPO_ROOT / base_name), str(REPO_ROOT / overlay_name))
    assert "braunschweig.analysis.verbindungen_validation" in cfg["run"], (base_name, overlay_name)


# --- comparison zones (anchor geography, #193) -------------------------------

def test_build_comparison_zones_collapses_stadtteil_to_parent(tmp_path):
    from braunschweig.data.verbindungen.zones import (
        build_comparison_zones, build_zones_frames,
    )
    from tests.fixtures.verbindungen_fixtures import make_municipalities_gdf
    gdf_raw = _load_fixture_cells(tmp_path)
    df_cells, df_cell_commune, _ = build_zones_frames(
        gdf_raw, make_municipalities_gdf(), scope=ZGB_SCOPE,
        max_fallback_share=0.60,
    )
    df_zone_map, df_cell_zone, df_zones = build_comparison_zones(
        df_cells, df_cell_commune)
    # Fixture: stadtteil-1 + stadtteil-2 share parent 031010001000 -> ONE zone
    # named by the parent commune; vg250-3 stays a zone under its own cell id.
    assert set(df_zones["zone_id"]) == {"031010001000", "vg250-3"}
    zm = df_zone_map.set_index("commune_id")["zone_id"]
    assert zm["031010001000"] == "031010001000"
    assert zm["031510000001"] == "vg250-3"
    assert zm["031510029999"] == "vg250-3"
    # each commune mapped exactly once; each cell mapped exactly once
    assert df_zone_map["commune_id"].is_unique
    assert df_cell_zone["cell_id"].is_unique
    cz = df_cell_zone.set_index("cell_id")["zone_id"]
    assert cz["stadtteil-1"] == "031010001000" and cz["stadtteil-2"] == "031010001000"
    # dissolved geometry: the parent zone covers BOTH stadtteil boxes
    z = df_zones.set_index("zone_id")
    st_area = df_cells.set_index("cell_id").loc[["stadtteil-1", "stadtteil-2"]].geometry.area.sum()
    assert abs(z.loc["031010001000"].geometry.area - st_area) / st_area < 1e-9
    assert z.loc["031010001000", "kreis_id"] == "03101"
    assert df_zones.crs.to_epsg() == 25832


def test_build_comparison_zones_raises_on_multi_kreis_zone():
    import geopandas as gpd
    from shapely.geometry import box
    from braunschweig.data.verbindungen.zones import build_comparison_zones
    # Corrupted input: one vg250 zone whose cells claim two different Kreise.
    df_cells = gpd.GeoDataFrame({
        "cell_id": ["vg250-1"], "kreis_id": ["03101"],
        "is_stadtteil": [False],
        "centroid_x": [0.5], "centroid_y": [0.5],
    }, geometry=[box(0, 0, 1, 1)], crs="EPSG:25832")
    df_cc = pd.DataFrame({
        "cell_id": ["vg250-1", "vg250-1"],
        "commune_id": ["031010001000", "031510001000"],  # spans two Kreise
        "via_fallback": [False, False],
    })
    # kreis comes from df_cells (single) so this passes; the guard fires on the
    # OTHER direction: a stadtteil parent commune appearing under two Kreise.
    df_cells2 = gpd.GeoDataFrame({
        "cell_id": ["stadtteil-1", "stadtteil-2"],
        "kreis_id": ["03101", "03151"],   # inconsistent parents
        "is_stadtteil": [True, True],
        "centroid_x": [0.5, 1.5], "centroid_y": [0.5, 0.5],
    }, geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1)], crs="EPSG:25832")
    df_cc2 = pd.DataFrame({
        "cell_id": ["stadtteil-1", "stadtteil-2"],
        "commune_id": ["031010001000", "031010001000"],
        "via_fallback": [False, False],
    })
    with pytest.raises(RuntimeError, match="kreis"):
        build_comparison_zones(df_cells2, df_cc2)
