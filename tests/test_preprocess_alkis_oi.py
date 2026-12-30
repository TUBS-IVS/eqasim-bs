# tests/test_preprocess_alkis_oi.py
import importlib.util, os, pathlib, zipfile

import pytest

spec = importlib.util.spec_from_file_location("pp_alkis", pathlib.Path("scripts/preprocess_alkis_landuse.py"))
pa = importlib.util.module_from_spec(spec); spec.loader.exec_module(pa)


def test_alkis_reads_oi():
    assert "OI" in pa.ALKIS_READ_COLUMNS
    assert pa.ALKIS_READ_COLUMNS == ["AGS", "OI", "GFK"]


def _archive(path, content, mtime):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("folder/landuse.gpkg", content)
    os.utime(path, (mtime, mtime))


def test_the_unpacked_landuse_belongs_to_the_archive(tmp_path):
    raw = tmp_path / "FS_LN_03_NI_260101.zip"
    _archive(raw, b"edition 2026", mtime=1_000_000)
    unpacked = pa.unpacked_geopackage(raw)
    assert unpacked.read_bytes() == b"edition 2026"
    # Same archive again: the unpacked file is used as it is.
    before = unpacked.stat().st_mtime_ns
    assert pa.unpacked_geopackage(raw) == unpacked and unpacked.stat().st_mtime_ns == before
    # An older archive of another size, and a newer one of the same size: both are unpacked again.
    _archive(raw, b"a longer edition", mtime=1_000_001)
    assert pa.unpacked_geopackage(raw).read_bytes() == b"a longer edition"
    os.utime(unpacked, (1_000_002, 1_000_002))
    _archive(raw, b"b longer edition", mtime=1_000_003)
    assert pa.unpacked_geopackage(raw).read_bytes() == b"b longer edition"
    assert not list(tmp_path.glob("*.part"))


def test_an_archive_without_a_geopackage_is_refused(tmp_path):
    raw = tmp_path / "x.zip"
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("readme.txt", "nothing")
    with pytest.raises(RuntimeError, match="No .gpkg"):
        pa.unpacked_geopackage(raw)
