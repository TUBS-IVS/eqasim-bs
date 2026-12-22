"""Tests for the scripts/verify_braunschweig_inputs.py --check-urls mode.

Covers the two pure, network-free parts of that mode:

- ``url_from_source``: which ``Input.source`` strings yield a checkable URL. The
  field is documentation prose in the general case, so this classification decides
  how much of the catalog the weekly CI check actually probes -- getting it wrong
  silently shrinks the check instead of failing it.
- ``probe_url``'s memoisation: several inputs legitimately share one source page
  (the six A3 ENTD files, both regionalstatistik tables, both Pendleratlas
  exports, both INKAR entries), so the probe must run ONCE per distinct URL. Tested
  with an injected cache, so no request is made.

The network half (HEAD -> ranged GET, retries) is deliberately not unit-tested
here: it is exercised end-to-end by running the mode, and mocking requests would
only assert the mock.
"""
import importlib.util
import os

import pandas as pd
import pytest

_SCRIPT_PATH = os.path.join(
    os.path.dirname(__file__), "..", "scripts", "verify_braunschweig_inputs.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location("verify_braunschweig_inputs", _SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("source,expected", [
    # A bare URL (A1/A2/B1 shape).
    ("https://www.kba.de/DE/Statistik/x_node.html",
     "https://www.kba.de/DE/Statistik/x_node.html"),
    # A URL carrying a query string must not be truncated (B1/B2 shape).
    ("https://www.regionalstatistik.de/genesis/online?operation=statistic&code=13111",
     "https://www.regionalstatistik.de/genesis/online?operation=statistic&code=13111"),
    # A URL followed by a parenthesised hint (B11/B12 shape): the hint is dropped,
    # the URL is still checked. Testing the WHOLE string for "no whitespace" would
    # misclassify these six catalog entries as prose.
    ("https://www.bmv.de/x.xlsx (run python scripts/download_regiostar.py)",
     "https://www.bmv.de/x.xlsx"),
    # Trailing punctuation must not become part of the URL.
    ("https://x.de, alternatively the mirror at https://y.de", "https://x.de"),
    ("https://x.de.", "https://x.de"),
    ("https://x.de;", "https://x.de"),
    # Pure prose -> no URL (B10 shape).
    ("infas mobility report - provided by ZGB / BMDV (non-commercial).", None),
    ("Generated locally by scripts/extract_mid_tables.py from B10.", None),
    # A URL that appears only LATER in the prose is NOT extracted: the leading token
    # is the documented convention, and scanning prose would fetch whatever an
    # unrelated sentence happens to mention.
    ("see https://x.de", None),
    # Degenerate inputs must not raise.
    ("", None),
    ("   ", None),
    # A non-http scheme is not a checkable download source.
    ("ftp://x.de/file.zip", None),
])
def test_url_from_source_classification(source, expected):
    verify = _load_script()
    assert verify.url_from_source(source) == expected


def test_url_from_source_resolves_every_catalog_entry_without_raising():
    """Every real INPUTS entry must classify cleanly (a URL or an explicit None)."""
    verify = _load_script()
    for inp in verify.INPUTS:
        result = verify.url_from_source(inp.source)
        assert result is None or result.startswith(("http://", "https://"))


def test_the_parking_release_entries_are_listed_and_only_the_unread_one_is_optional():
    """D5-D8, D10 and D11 (the garage dataset, parking cost zones v2 spec Amendment E1) are read by
    braunschweig.parking.zones_stage (required); D9 (the paid-share cells) is committed but read by no stage yet
    (optional). All of them are MATSim-only and carry a prose source that --check-urls skips: D6-D9 are committed (no
    download); D5, D10 and D11 rest on sources not cleared for redistribution, are NOT in the repository and name the
    request route (issue #436, owner decision 2026-10-08)."""
    verify = _load_script()
    entries = {inp.name.split()[0]: inp for inp in verify.INPUTS if inp.name.split()[0] in (
        "D5", "D6", "D7", "D8", "D9", "D10", "D11")}
    assert sorted(entries) == ["D10", "D11", "D5", "D6", "D7", "D8", "D9"]
    assert {name for name, inp in entries.items() if inp.optional} == {"D9"}
    restricted = {"D5", "D10", "D11"}
    assert {name for name, inp in entries.items() if inp.restricted} == restricted
    assert all(inp.matsim_only and verify.url_from_source(inp.source) is None for inp in entries.values())
    assert all(("(committed)" in inp.name) == (name not in restricted) for name, inp in entries.items())
    for name in restricted:
        # the message of a missing file names the data record and the route to obtain it
        assert "available on request" in entries[name].source and "TUBS-IVS/eqasim-bs" in entries[name].source
        assert "docs/registry/data/parking_" in entries[name].source and "nothing to download" in entries[name].source
    assert entries["D11"].rel_path == "braunschweig/parking/parking_garages_2026.geojson"
    assert "parking_garages_2026" in entries["D11"].source and "parking_garages_path" in entries["D11"].notes
    assert "No stage reads it yet" not in entries["D11"].notes


def test_probe_url_is_memoised_per_distinct_url():
    """A second input sharing a source page reuses the probe instead of re-requesting.

    Guards the amplification defect: without this, the six A3 ENTD entries hit one
    French host six times with up to four requests each, and a single outage
    produced six identical required-unreachable lines.
    """
    verify = _load_script()
    url = "https://example.invalid/shared-source"
    # Pre-seeded cache: a real request would need the network, so a cache hit is the
    # only way this returns at all -- which is exactly what is being asserted.
    cache = {url: {"ok": True, "detail": "HEAD 200 (attempt 1)", "saw_http_status": True}}

    first = verify.probe_url(url, cache)
    second = verify.probe_url(url, cache)

    assert first["ok"] is True and second["ok"] is True
    # The reuse is visible in the output, not silent (CLAUDE.md fallback transparency).
    assert "reused for this URL" in first["detail"]
    assert "reused for this URL" in second["detail"]
    # The cached entry itself is not mutated by being read.
    assert cache[url]["detail"] == "HEAD 200 (attempt 1)"


def test_check_url_skips_restricted_and_generated_without_probing():
    """Skips are reported with a reason and never touch the network."""
    verify = _load_script()
    empty_cache: dict = {}

    restricted = verify.Input(
        name="X", rel_path="x", source="https://example.invalid/x", restricted=True)
    generated = verify.Input(
        name="Y", rel_path="y", source="https://example.invalid/y", generated=True)
    prose = verify.Input(
        name="Z", rel_path="z", source="obtained by hand from the agency")

    for inp, reason in [(restricted, "restricted delivery"),
                        (generated, "generated locally"),
                        (prose, "not-a-URL")]:
        result = verify.check_url(inp, empty_cache)
        assert result["status"] == "SKIPPED"
        assert reason in result["detail"]
        assert result["url"] == ""
    # No probing happened at all, so nothing was cached.
    assert empty_cache == {}


@pytest.mark.parametrize("missing", [None, "release.json", "building_changes.csv"])
def test_the_building_release_entry_needs_the_release_files_beside_the_geopackage(tmp_path, missing):
    """F5 is OK only for a complete release: the exchange stage refuses a GeoPackage without its release.json and
    building_changes.csv (ADR-0219 decision 9), so a populated but incomplete directory must not pass the preflight,
    and the message names the missing file."""
    verify = _load_script()
    entry = next(inp for inp in verify.INPUTS if inp.name.split()[0] == "F5")
    release_dir = tmp_path / os.path.dirname(entry.rel_path)
    release_dir.mkdir(parents=True)
    for name in (os.path.basename(entry.rel_path), "release.json", "building_changes.csv"):
        if name != missing:
            (release_dir / name).write_bytes(b"x")
    result = verify.check(entry, str(tmp_path))
    if missing is None:
        assert result["status"] == "OK"
    else:
        assert result["status"] == "MISSING" and result["detail"] == "missing beside the file: " + missing


def test_building_heights_need_the_file_and_the_footprint_key(tmp_path):
    """C1 and C4 pass only when the LoD2 heights can be joined. The full runs of December 2026 had neither the heights
    file nor the OI key in the ALKIS parquet, and the preflight reported every input as present."""
    verify = _load_script()
    entries = {inp.name.split()[0]: inp for inp in verify.INPUTS}
    footprints, heights = entries["C1"], entries["C4"]
    assert not heights.optional and not heights.matsim_only
    assert verify.check(heights, str(tmp_path))["status"] == "MISSING"

    def write(entry, frame):
        path = tmp_path / entry.rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(path)
        return verify.check(entry, str(tmp_path))

    old = pd.DataFrame({"AGS": ["03101000"], "GFK": ["31001_1010"], "area_m2": [80.0], "activity": ["residential"],
                        "geometry": [b""]})
    without_key = write(footprints, old)
    assert without_key["status"] == "MISSING" and "OI" in without_key["detail"]
    assert write(footprints, old.assign(OI="DENIALa"))["status"] == "OK"
    rows = pd.DataFrame({"OI": ["DENIALa"], "height_m": [9.5]})
    # The preprocessing writes a file with the right columns and no row when every tile download fails.
    empty = write(heights, rows.iloc[:0])
    assert empty["status"] == "MISSING" and "no rows" in empty["detail"]
    assert write(heights, rows)["status"] == "OK"


def test_an_unreadable_parquet_is_missing_with_a_reason(tmp_path):
    """A truncated copy fails the preflight and not the stage hours later."""
    verify = _load_script()
    entry = next(inp for inp in verify.INPUTS if inp.name.split()[0] == "C4")
    path = tmp_path / entry.rel_path
    path.parent.mkdir(parents=True)
    path.write_bytes(b"PAR1 truncated")
    result = verify.check(entry, str(tmp_path))
    assert result["status"] == "MISSING" and "unreadable" in result["detail"]


def _csv_entry(verify, name="data.csv", **kwargs):
    return verify.Input(name="X", rel_path=name, source="prose", **kwargs)


def _check_bytes(verify, tmp_path, content, **kwargs):
    entry = _csv_entry(verify, **kwargs)
    (tmp_path / entry.rel_path).write_bytes(content)
    return verify.check(entry, str(tmp_path))


@pytest.mark.parametrize("content", [
    b"a,b\n1,2\n",
    b"a;b\n1;2\n",
    b"\xef\xbb\xbfa;b\n1;2\n",
    b"# comment\n# another\na,b\n1,2\n",
])
def test_csv_with_either_delimiter_bom_and_comments_is_ok(tmp_path, content):
    verify = _load_script()
    assert _check_bytes(verify, tmp_path, content, required_columns=["a", "b"])["status"] == "OK"


@pytest.mark.parametrize("content,fragment", [
    (b"a;c\n1;2\n", "missing column(s): b"),
    (b"a;b\n", "no rows"),
    (b"", "file empty"),
    (b"\xff\xfe\x00\x80broken\n1\n", "unreadable"),
])
def test_csv_problems_are_missing_with_a_reason(tmp_path, content, fragment):
    verify = _load_script()
    result = _check_bytes(verify, tmp_path, content, required_columns=["a", "b"])
    assert result["status"] == "MISSING" and fragment in result["detail"]


def test_zero_byte_file_is_missing_for_any_entry_and_for_glob_required_files(tmp_path):
    verify = _load_script()
    plain = verify.Input(name="X", rel_path="x.bin", source="prose")
    (tmp_path / "x.bin").write_bytes(b"")
    assert verify.check(plain, str(tmp_path)) == {
        **verify.check(plain, str(tmp_path)), "status": "MISSING", "detail": "file empty"}
    folder = verify.Input(name="Y", rel_path="d", source="prose", glob=True, required_files=["f.txt"])
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_bytes(b"")
    result = verify.check(folder, str(tmp_path))
    assert result["status"] == "MISSING" and "empty" in result["detail"] and "f.txt" in result["detail"]


def test_gz_without_gzip_magic_is_missing_and_real_gz_is_ok(tmp_path):
    import gzip
    verify = _load_script()
    entry = _csv_entry(verify, "data.csv.gz", required_columns=["a"])
    (tmp_path / "data.csv.gz").write_bytes(b"a\n1\n")
    assert verify.check(entry, str(tmp_path))["status"] == "MISSING"
    (tmp_path / "data.csv.gz").write_bytes(gzip.compress(b"a;b\n1;2\n"))
    assert verify.check(entry, str(tmp_path))["status"] == "OK"
    other = verify.Input(name="Z", rel_path="o.xml.gz", source="prose")
    (tmp_path / "o.xml.gz").write_bytes(b"<xml/>")
    assert verify.check(other, str(tmp_path))["status"] == "MISSING"


def test_column_source_adds_columns_and_a_failing_source_is_missing_not_ok(tmp_path):
    verify = _load_script()
    (tmp_path / "data.csv").write_bytes(b"a,b\n1,2\n")

    def raises():
        raise ImportError("no module named nothing")

    bad = verify.check(_csv_entry(verify, column_source=raises), str(tmp_path))
    assert bad["status"] == "MISSING" and "no module named nothing" in bad["detail"]
    ok = verify.check(_csv_entry(verify, required_columns=["a"], column_source=lambda: ["b"]), str(tmp_path))
    assert ok["status"] == "OK"
    gap = verify.check(_csv_entry(verify, required_columns=["a"], column_source=lambda: ["z"]), str(tmp_path))
    assert gap["status"] == "MISSING" and gap["detail"] == "missing column(s): z"


def test_clean_names_compares_cleaned_file_names_for_csv_and_parquet(tmp_path):
    verify = _load_script()
    (tmp_path / "data.csv").write_bytes("Größe m;Anteil-x\n1;2\n".encode("utf-8"))
    pd.DataFrame({"Größe m": [1], "Anteil-x": [2]}).to_parquet(tmp_path / "data.parquet")
    for name in ("data.csv", "data.parquet"):
        entry = _csv_entry(verify, name, required_columns=["Grossem", "Anteil_x"], clean_names=True)
        assert verify.check(entry, str(tmp_path))["status"] == "OK", name
        raw = _csv_entry(verify, name, required_columns=["Anteil_x"])
        assert verify.check(raw, str(tmp_path))["status"] == "MISSING", name


def test_repo_root_helper_puts_the_repo_root_on_sys_path():
    import sys
    verify = _load_script()
    root = verify.add_repo_root_to_path()
    assert os.path.isdir(os.path.join(root, "braunschweig")) and root in sys.path
