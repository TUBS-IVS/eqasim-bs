# tests/test_preprocess_lod2_heights.py
import pandas as pd
import pytest
from shapely.geometry import box
import importlib.util, json, pathlib, zipfile
spec = importlib.util.spec_from_file_location(
    "pp_lod2", pathlib.Path("scripts/preprocess_lod2_heights.py"))
pp = importlib.util.module_from_spec(spec); spec.loader.exec_module(pp)


def test_build_heights_parquet(tmp_path):
    index = {"features": [
        {"properties": {"tile_id": "T1", "shp": "http://x/T1"}, "geometry": box(0, 0, 1, 1).__geo_interface__},
        {"properties": {"tile_id": "T2", "shp": "http://x/T2"}, "geometry": box(9, 9, 10, 10).__geo_interface__},
    ]}
    def fake_dl(url, dest): open(dest, "w").write("z")
    def fake_reader(zip_path):  # returns a DBF-like attribute frame per tile
        return pd.DataFrame({"gml_id": ["DENILDa", "DENILDa", "DENILDb"],
                             "externRef": ["q$$$DENIALa", "q$$$DENIALa", "q$$$DENIALb"],
                             "measHeight": [9.0, 9.0, 3.0], "roofType": ["1000"] * 3})
    out = str(tmp_path / "lod2_heights.parquet")
    meta = pp.build_heights_parquet(index, box(0.5, 0.5, 2, 2), str(tmp_path / "cache"), out,
                                    downloader=fake_dl, reader=fake_reader, max_workers=1)
    df = pd.read_parquet(out)
    assert meta["n_tiles"] == 1 and meta["n_failed"] == 0       # only T1 intersects
    assert meta["n_buildings"] == 2
    assert set(df["OI"]) == {"DENIALa", "DENIALb"}
    assert list(df.columns) == ["OI", "height_m", "roofType"]


def test_build_heights_parquet_survives_parse_failure(tmp_path):
    # Two tiles that both intersect the region; one raises on read, one succeeds.
    index = {"features": [
        {"properties": {"tile_id": "GOOD", "shp": "http://x/GOOD"}, "geometry": box(0, 0, 1, 1).__geo_interface__},
        {"properties": {"tile_id": "BAD",  "shp": "http://x/BAD"},  "geometry": box(0, 0, 1, 1).__geo_interface__},
    ]}
    def fake_dl(url, dest): open(dest, "w").write("z")
    def fake_reader(zip_path):
        if "BAD" in zip_path:
            raise RuntimeError("simulated corrupt tile")
        return pd.DataFrame({"gml_id": ["DEgood"],
                             "externRef": ["q$$$DENIALgood"],
                             "measHeight": [5.0], "roofType": ["1000"]})
    out = str(tmp_path / "lod2_heights.parquet")
    meta = pp.build_heights_parquet(index, box(0.5, 0.5, 2, 2), str(tmp_path / "cache"), out,
                                    downloader=fake_dl, reader=fake_reader, max_workers=1)
    df = pd.read_parquet(out)
    # Run must not crash; good tile's building must appear; n_buildings reflects only parsed rows
    assert meta["n_failed"] == 1        # the tile that cannot be read counts like a failed download
    assert meta["n_buildings"] == 1
    assert set(df["OI"]) == {"DENIALgood"}
    written = json.loads((tmp_path / "lod2_heights.meta.json").read_text(encoding="utf-8"))
    assert written["n_failed"] == 1 and written["failed_tiles"] == ["BAD"]
    # The broken archive is gone, so a repeated run fetches it again.
    assert sorted(path.name for path in (tmp_path / "cache").iterdir()) == ["GOOD.zip"]


def test_a_missing_reader_library_does_not_delete_the_tiles(tmp_path):
    index = {"features": [
        {"properties": {"tile_id": "T1", "shp": "http://x/T1"}, "geometry": box(0, 0, 1, 1).__geo_interface__}]}
    def fake_dl(url, dest): open(dest, "w").write("z")
    def fake_reader(zip_path):
        raise ImportError("no pyogrio")
    with pytest.raises(ImportError):
        pp.build_heights_parquet(index, box(0.5, 0.5, 2, 2), str(tmp_path / "cache"),
                                 str(tmp_path / "out.parquet"), downloader=fake_dl, reader=fake_reader, max_workers=1)
    assert (tmp_path / "cache" / "T1.zip").exists()


def _region_with(*tile_ids):
    return {"features": [{"properties": {"tile_id": t, "shp": f"http://x/{t}"},
                          "geometry": box(0, 0, 1, 1).__geo_interface__} for t in tile_ids]}


def _heights(oi):
    return pd.DataFrame({"gml_id": ["DEx"], "externRef": [f"q$$${oi}"], "measHeight": [5.0], "roofType": ["1000"]})


def _build(tmp_path, tile_ids, downloader, reader):
    return pp.build_heights_parquet(_region_with(*tile_ids), box(0.5, 0.5, 2, 2), str(tmp_path / "cache"),
                                    str(tmp_path / "lod2_heights.parquet"), downloader=downloader, reader=reader,
                                    max_workers=1)


def test_a_run_with_failed_tiles_keeps_the_heights_that_are_there(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pp.L.time, "sleep", lambda seconds: None)
    out = tmp_path / "lod2_heights.parquet"
    pd.DataFrame({"OI": ["DENIold"], "height_m": [7.0], "roofType": ["1000"]}).to_parquet(out, index=False)

    def one_fails(url, dest):
        if "BAD" in url:
            raise OSError("server is down")
        open(dest, "w").write("z")
    meta = _build(tmp_path, ["GOOD", "BAD"], one_fails, lambda path: _heights("DENIALnew"))
    assert meta["n_failed"] == 1 and "was kept" in capsys.readouterr().out
    assert list(pd.read_parquet(out)["OI"]) == ["DENIold"] and not (tmp_path / "lod2_heights.meta.json").exists()

    def all_fail(url, dest):
        raise OSError("server is down")
    for tile in (tmp_path / "cache").iterdir():
        tile.unlink()
    with pytest.raises(RuntimeError, match="no LoD2 tile"):
        _build(tmp_path, ["GOOD", "BAD"], all_fail, lambda path: _heights("DENIALnew"))
    assert list(pd.read_parquet(out)["OI"]) == ["DENIold"]


@pytest.mark.parametrize("n_failed,code", [(0, 0), (2, 1)])
def test_main_ends_with_an_error_while_tiles_fail(tmp_path, monkeypatch, n_failed, code):
    index = tmp_path / "index.geojson"
    index.write_text('{"features": []}', encoding="utf-8")
    monkeypatch.setattr(pp, "use_readable_certificates", lambda: None)
    monkeypatch.setattr(pp, "_region_from_alkis", lambda path: None)
    monkeypatch.setattr(pp, "build_heights_parquet", lambda *args, **kwargs: {"n_failed": n_failed})
    assert pp.main(["--index-url", str(index)]) == code


def test_a_sound_archive_with_other_contents_is_not_deleted(tmp_path):
    def sound_zip(url, dest):
        with zipfile.ZipFile(dest, "w") as archive:
            archive.writestr("tile.shp", "x")

    def reader(path):
        if "OTHER" in path:
            raise KeyError("measHeight")
        return _heights("DENIALa")
    meta = _build(tmp_path, ["GOOD", "OTHER"], sound_zip, reader)
    assert meta["n_failed"] == 1
    assert sorted(path.name for path in (tmp_path / "cache").iterdir()) == ["GOOD.zip", "OTHER.zip"]


def test_a_tile_with_a_damaged_directory_entry_does_not_stop_the_run(tmp_path):
    def damaged_zip(url, dest):
        with zipfile.ZipFile(dest, "w") as archive:
            archive.writestr("tile.shp", "x")
        if "BAD" in url:
            content = bytearray(pathlib.Path(dest).read_bytes())
            content[content.index(b"PK\x01\x02") + 10] = 99  # compression method in the central directory
            pathlib.Path(dest).write_bytes(content)

    def reader(path):
        if "BAD" in path:
            raise RuntimeError("cannot be read")
        return _heights("DENIALa")
    with pytest.raises(NotImplementedError):  # what zipfile says about such an archive
        damaged_zip("BAD", tmp_path / "x.zip")
        zipfile.ZipFile(tmp_path / "x.zip").testzip()
    meta = _build(tmp_path, ["BAD", "GOOD"], damaged_zip, reader)
    assert meta["n_failed"] == 1
    assert [path.name for path in (tmp_path / "cache").iterdir()] == ["GOOD.zip"]


def test_a_disk_error_does_not_delete_the_tile(tmp_path, monkeypatch):
    def locked(path):
        raise PermissionError("in use")
    monkeypatch.setattr(pp.zipfile, "ZipFile", locked)
    assert pp._archive_is_broken(str(tmp_path / "x.zip")) is False
