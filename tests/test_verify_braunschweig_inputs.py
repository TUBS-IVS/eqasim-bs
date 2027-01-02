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
import re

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
    import yaml
    verify = _load_script()
    entries = {inp.name.split()[0]: inp for inp in verify.INPUTS if inp.name.split()[0] in (
        "D5", "D6", "D7", "D8", "D9", "D10", "D11")}
    assert sorted(entries) == ["D10", "D11", "D5", "D6", "D7", "D8", "D9"]
    assert {name for name, inp in entries.items() if inp.optional} == {"D9"}
    restricted = {"D5", "D10", "D11"}
    assert {name for name, inp in entries.items() if inp.restricted} == restricted
    assert all(inp.matsim_only and verify.url_from_source(inp.source) is None for inp in entries.values())
    assert all(("(committed)" in inp.name) == (name not in restricted) for name, inp in entries.items())
    for name, dataset in (("D5", "parking_zones_2026"), ("D10", "parking_resident_districts_2026"),
                          ("D11", "parking_garages_2026")):
        # the request route lives in the record's steps (task 3.5), which the checklist prints; the entry keeps no copy
        assert entries[name].source == ""
        with open(os.path.join(_REPO_ROOT, "docs", "registry", "data", dataset + ".yml"), encoding="utf-8") as handle:
            record = yaml.safe_load(handle)
        assert record["verification"]["verifier_entry"] == name and record["distribution"]["route"] == "on_request"
        assert any("issues/new?template=data-request.yml" in (step.get("page") or "")
                   for step in record["distribution"]["steps"])
    assert entries["D11"].rel_path == "braunschweig/parking/parking_garages_2026.geojson"
    assert "parking_garages_path" in entries["D11"].notes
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


# --------------------------------------------------------------------------- #
# H1a, H1b, H2a-c: the prepared census cell files and the Kreis control tables
# --------------------------------------------------------------------------- #

_CENSUS_ENTRIES = ("H1a", "H1b", "H2a", "H2b", "H2c")
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))


def _entry(verify, name):
    return next(inp for inp in verify.INPUTS if inp.name.split()[0] == name)


def _required(entry):
    return list(entry.required_columns) + list(entry.column_source() if entry.column_source else [])


def _file_columns(entry):
    """The names a correct file carries: the exact ones where a stage reads by exact name, else the required ones."""
    from braunschweig.popsim.prepared_cells import clean_col_name
    exact = {clean_col_name(column): column for column in entry.raw_columns}
    return list(dict.fromkeys([exact.get(column, column) for column in _required(entry)] + list(entry.raw_columns)))


def _write_columns(tmp_path, entry, columns, n_rows=1):
    path = tmp_path / entry.rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({column: [1.0] * n_rows for column in columns}).to_parquet(path)


def test_census_entries_are_blocking_generated_and_name_the_cleancensus_source():
    verify = _load_script()
    paths = {
        "H1a": "braunschweig/popsim/cells/cleancensus_2022_100m.parquet",
        "H1b": "braunschweig/popsim/cells/cleancensus_2022_1km.parquet",
        "H2a": "braunschweig/popsim/kreis_controls/kreis_erwerbsstatus.parquet",
        "H2b": "braunschweig/popsim/kreis_controls/kreis_schulabschluss.parquet",
        "H2c": "braunschweig/popsim/kreis_controls/kreis_berufl_abschluss.parquet",
    }
    for name, rel_path in paths.items():
        entry = _entry(verify, name)
        assert entry.rel_path == rel_path
        assert entry.generated and not entry.optional and not entry.matsim_only and not entry.restricted
        assert "https://github.com/TUBS-IVS/cleancensus" in entry.source
    # only the cell files compare cleaned names (the raw ones carry umlauts and hyphens)
    assert {name for name in paths if _entry(verify, name).clean_names} == {"H1a", "H1b"}


@pytest.mark.parametrize("name", _CENSUS_ENTRIES)
def test_census_entry_needs_the_file_its_rows_and_every_required_column(tmp_path, name):
    verify = _load_script()
    entry = _entry(verify, name)
    columns = _file_columns(entry)
    assert verify.check(entry, str(tmp_path))["detail"] == "file missing"
    _write_columns(tmp_path, entry, columns, n_rows=0)
    assert "no rows" in verify.check(entry, str(tmp_path))["detail"]
    (tmp_path / entry.rel_path).write_bytes(b"")
    assert verify.check(entry, str(tmp_path))["detail"] == "file empty"
    _write_columns(tmp_path, entry, columns)
    assert verify.check(entry, str(tmp_path))["status"] == "OK"
    for dropped in {columns[0], columns[len(columns) // 2], columns[-1], *entry.raw_columns}:
        _write_columns(tmp_path, entry, [column for column in columns if column != dropped])
        result = verify.check(entry, str(tmp_path))
        assert result["status"] == "MISSING" and result["detail"].startswith("missing column(s): "), dropped


def test_a_cell_file_with_cleaned_names_fails_because_home_residuals_reads_the_exact_ones(tmp_path):
    from braunschweig.popsim.prepared_cells import clean_col_name
    verify = _load_script()
    entry = _entry(verify, "H1a")
    _write_columns(tmp_path, entry, list(dict.fromkeys(clean_col_name(c) for c in _file_columns(entry))))
    result = verify.check(entry, str(tmp_path))
    assert result["status"] == "MISSING" and "RegionalSchl\u00fcssel_ARS (exact name)" in result["detail"]


def test_census_cell_entries_accept_the_raw_names_of_the_cleancensus_files(tmp_path):
    """The real files carry umlauts and hyphens (read by name with the cleaned form); a file with the raw names of
    the columns that production reads must pass, so the check cannot raise a false alarm on a correct file."""
    verify = _load_script()
    entry = _entry(verify, "H1a")
    raw_by_clean = {"RegionalSchlussel_ARS": "RegionalSchl\u00fcssel_ARS",
                    "POP_TOTAL_100m_adj": "POP_TOTAL_100m_adj"}
    columns = [raw_by_clean.get(c, c.replace("_100m_Gitter", "_100m-Gitter")) for c in _file_columns(entry)]
    _write_columns(tmp_path, entry, columns)
    assert verify.check(entry, str(tmp_path))["status"] == "OK"


def test_the_flags_the_column_sources_use_are_those_of_the_production_config():
    """configs/base_bs.yml composed with configs/overlays/test_100pct.yml is the production state. The column
    sources hard-code the popsim switches that choose the census columns (so that they need no config at the
    preflight); every one must equal the composed value, and a toggle of a KREIS attribute control that the
    dictionary leaves out must be unset in the config, so that the stage's code default is what production uses."""
    from braunschweig.config_compose import compose
    from braunschweig.popsim.stage import config_keys as ck

    verify = _load_script()
    config = compose(os.path.join(_REPO_ROOT, "configs", "base_bs.yml"),
                     os.path.join(_REPO_ROOT, "configs", "overlays", "test_100pct.yml"))["config"]
    flags = verify.production_popsim_flags()

    def same(left, right):
        return str(left).strip().lower() == str(right).strip().lower()

    assert flags, "no flags"
    for key, value in flags.items():
        assert key in config and same(config[key], value), (key, config.get(key), value)
    assert ck.KEY_BUILDING_TYPE_CONTROL in flags
    toggles = set(ck._KREIS_CONTROL_TOGGLE_KEY.values())
    assert not [key for key in toggles - set(flags) if key in config], "a toggle set in the config is not a flag"
    # the donor source is the stage default (not set in the config), as the column sources assume
    assert config.get(ck.KEY_SOURCE, "mid") == "mid"


def _production_stage_inputs():
    """Arguments of ``stage._resolve_cell_load_columns`` as ``execute`` builds them from the composed config."""
    from braunschweig.config_compose import compose
    from braunschweig.popsim import school_age
    from braunschweig.popsim.stage import config_keys as ck
    from braunschweig.popsim.stage import controls_builder
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries

    config = compose(os.path.join(_REPO_ROOT, "configs", "base_bs.yml"),
                     os.path.join(_REPO_ROOT, "configs", "overlays", "test_100pct.yml"))["config"]
    defaults = {ck._KREIS_CONTROL_TOGGLE_KEY[name]: value for name, value in ck._KREIS_CONTROL_DEFAULT.items()}

    class Context:
        @staticmethod
        def config(key):
            return config[key] if key in config else defaults[key]

    from braunschweig.popsim import control_spec
    tier3 = [c for c in control_spec.tier3_controls() if c.expression_for("mid") is not None]
    tier3_names = list(controls_builder._kreis_controls_map(tier3))
    tier3_names += list(controls_builder._kreis_controls_map(school_age.controls()))
    return Context, config, active_kreis_entries(Context, "mid"), tier3_names


def test_h1a_equals_what_the_stage_requests_plus_the_other_readers_of_the_file(tmp_path, monkeypatch):
    """The stage's own resolver, run with the production arguments on a file that holds every candidate column,
    gives the columns the popsim stage reads; H1a adds only what the loader and the later stages read besides
    (``_EXTRA_CELL_COLUMNS``, the home matching signals, the residual-correction grid, the cell id). The income-tilt
    columns the resolver also asks for are not read in production: placement_income overrides the tilt."""
    from braunschweig.popsim import control_spec, ownership_grid, private_households
    from braunschweig.popsim.mid import control_cells
    from braunschweig.popsim.stage import _resolve_cell_load_columns, config_keys as ck, controls_builder, tilt_columns
    from braunschweig.synthesis.locations import cell_building_signals

    verify = _load_script()
    context, config, active, tier3_names = _production_stage_inputs()
    candidates = [f"{sex}_AGE_{year}" for sex in "MF" for year in range(controls_builder.SINGLE_YEAR_MAX_AGE + 1)]
    cells_path = tmp_path / "cells.parquet"
    present = [*candidates, *ownership_grid.DWELLING_INPUT_COLUMNS, *controls_builder.surroundings_source_columns(),
               private_households.OUTSIDE_COLUMN]
    pd.DataFrame({c: [1.0] for c in present}).to_parquet(cells_path)
    asked = _resolve_cell_load_columns(
        context, config[ck.KEY_CONTROLS_SOURCE], "mid", tuple(config[ck.KEY_CONTROL_TIERS].split(",")), [],
        True, cells_path, active, fine_teen_age_bands=True, ownership_grid_on=True,
        kreis_batch_apportionment=config[ck.KEY_KREIS_BATCH_APPORTIONMENT], tier3_control_names=tier3_names,
        tenure_owner_limited_to_dwellings=bool(config[ck.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS]),
        family_controls=config[ck.KEY_FAMILY_CONTROLS],
        building_type_control=config[ck.KEY_BUILDING_TYPE_CONTROL],
        private_households_only=config[ck.KEY_PRIVATE_HOUSEHOLDS_ONLY])
    # the household total of the tilt is a control column of every run; rent and owner quote are tilt-only
    tilt = {tilt_columns._TILT_RENT_COL, tilt_columns._TILT_QUOTE_COL}
    assert tilt <= set(asked) and config[ck.KEY_PLACEMENT_INCOME] is True
    expected = (set(asked) - tilt | set(control_cells._EXTRA_CELL_COLUMNS)
                | set(cell_building_signals.HOME_SIGNAL_COLUMNS) | {"GITTER_ID_100m"})
    # production has the owner limit off (the denoised cell file carries the correction, ADR-0293)
    assert control_spec.OWNER_QUOTE_DWELLING_COLUMN not in asked
    assert private_households.OUTSIDE_COLUMN in asked  # production counts private households only (ADR-0312)
    assert set(_required(_entry(verify, "H1a"))) == expected
    # primary path of the owner rule: with the key on, the dwelling column is required
    on = verify.census_cell_columns({**verify.production_popsim_flags(), ck.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS: True})
    assert control_spec.OWNER_QUOTE_DWELLING_COLUMN in on
    assert control_spec.OWNER_QUOTE_DWELLING_COLUMN not in verify.census_cell_columns()
    # an effective income tilt (placement_income off) makes its three columns required
    off = verify.census_cell_columns({**verify.production_popsim_flags(), ck.KEY_PLACEMENT_INCOME: False})
    assert tilt <= set(off) and not tilt & set(verify.census_cell_columns())


def test_census_cell_columns_follow_the_building_type_control():
    from braunschweig.popsim.stage import config_keys as ck, controls_builder
    verify = _load_script()
    surroundings = set(controls_builder.surroundings_source_columns())
    # without the tier-2 controls no other reader asks for the tenure counts, so the mode alone requires them
    flags = {**verify.production_popsim_flags(), ck.KEY_CONTROL_TIERS: "tier0"}
    own = set(verify.census_cell_columns({**flags, ck.KEY_BUILDING_TYPE_CONTROL: "own_dwelling"}))
    other = set(verify.census_cell_columns({**flags, ck.KEY_BUILDING_TYPE_CONTROL: "surroundings"}))
    assert surroundings <= other
    assert surroundings - own
    assert other - own <= surroundings


def test_census_cell_columns_do_not_require_the_report_only_building_totals():
    # the totals only serve a report; the previous production file has no adjusted total
    from braunschweig.synthesis.locations import cell_building_signals
    verify = _load_script()
    required = set(verify.census_cell_columns())
    assert not required & set(cell_building_signals.BUILDING_TOTAL_COLS)


def test_h1b_holds_the_minor_child_square_table_columns():
    from braunschweig.popsim import minor_child_targets
    verify = _load_script()
    assert set(_required(_entry(verify, "H1b"))) == set(minor_child_targets.SQUARE_COLUMNS)


def test_residual_grid_columns_are_those_home_residuals_reads_by_raw_name(monkeypatch):
    """``home_residuals.read_grid`` names its columns inside the function, so a change of the reader that the list of
    the preflight misses fails here."""
    from braunschweig.synthesis.locations import home_residuals
    verify = _load_script()
    asked = []

    def record(path, columns=None, **_):
        asked.extend(columns)
        raise RuntimeError("recorded")

    monkeypatch.setattr(pd, "read_parquet", record)
    with pytest.raises(RuntimeError, match="recorded"):
        home_residuals.read_grid("unused.parquet", [])
    assert sorted(asked) == sorted(verify.HOME_RESIDUAL_GRID_COLUMNS)
    assert _entry(verify, "H1a").raw_columns == list(verify.HOME_RESIDUAL_GRID_COLUMNS)


def test_the_kita_table_needs_the_column_the_supplement_check_raises_without():
    from braunschweig.data.schools import kita_facilities
    required = _required(_entry(_load_script(), "H6"))
    supplements = pd.DataFrame({"lsn_code": ["1"], "establishment": ["a"], "x_25832": [0.0], "y_25832": [0.0],
                                "places": [1]})
    table = pd.DataFrame({column: ["1"] for column in required if column != "einrichtungen"})
    with pytest.raises(ValueError, match="einrichtungen"):
        kita_facilities._check_supplements(supplements, table, {"1": 1.0})
    assert "einrichtungen" in required


def test_the_fleet_tables_production_switches_on_block_and_the_gtfs_folder_is_the_configured_one(tmp_path):
    from braunschweig.config_compose import compose
    verify = _load_script()
    config = compose(os.path.join(_REPO_ROOT, "configs", "base_bs.yml"),
                     os.path.join(_REPO_ROOT, "configs", "overlays", "test_100pct.yml"))["config"]
    for name, key in (("B20", "fleet_power_conditioning_enabled"), ("B26", "fleet_model_age_matching_enabled"),
                      ("B28", "fleet_adac_catalogue_enabled"), ("B29", "fleet_kba_emissions_enabled"),
                      ("B40", "fleet_powertrain_first_enabled")):
        assert config[key] is True and not _entry(verify, name).optional, name
    gtfs = _entry(verify, "D2")
    assert gtfs.rel_path == config["gtfs_path"]
    folder = tmp_path / gtfs.rel_path
    folder.mkdir()
    (folder / "readme.txt").write_text("x")
    assert verify.check(gtfs, str(tmp_path))["status"] == "MISSING"
    (folder / "feed.zip").write_bytes(b"x")
    assert verify.check(gtfs, str(tmp_path))["status"] == "OK"


def test_kreis_tables_hold_the_columns_of_their_topic_and_together_all_tier_three_sources():
    from braunschweig.popsim import control_spec
    verify = _load_script()
    expected = {
        "H2a": {"ARS_kreis", "ERWERBSTAT_KURZ_STP__11", "ERWERBSTAT_KURZ_STP__11_M", "ERWERBSTAT_KURZ_STP__11_W"},
        "H2b": {"ARS_kreis", "SCHULABS_STP__21", "SCHULABS_STP__22", "SCHULABS_STP__23", "SCHULABS_STP__24"},
        "H2c": {"ARS_kreis", *(f"BERUFABS_AUSF_STP__{n}" for n in (2, 11, 12, 13, 14, 15, 16, 17))},
    }
    assert {name: set(_required(_entry(verify, name))) for name in expected} == expected
    sources = {column for control in control_spec.tier3_controls() for column in control.census_source}
    assert sources <= set().union(*expected.values())


def test_the_registry_records_point_to_their_first_entry():
    import yaml
    for record, entry in (
            ("zensus2022_age_sex_size", "B38"), ("zensus2022_households_type", "B39"),
            ("building_potentials_redistribution", "F4"), ("zensus2022_grid_cells", "H1a"), ("cleancensus_kreis_controls", "H2a"), ("mid2023_b1", "H3a"),
            ("mid2023_home_office_day_donors", "H3b"), ("verbindungen", "H4a"), ("lsn_schools", "H5"),
            ("lsn_kitas", "H6"), ("hsn_tsn_lookup", "H7"), ("osm_cordon_ring", "H8a"),
            ("german_wide_freight_v3", "H9a"), ("buildings_with_households", "H10"), ("lsn_universities", "H11"),
            ("mikrozensus_pendler_modes", "H12a")):
        with open(os.path.join(_REPO_ROOT, "docs", "registry", "data", record + ".yml"), encoding="utf-8") as handle:
            assert yaml.safe_load(handle)["verification"]["verifier_entry"] == entry


# --------------------------------------------------------------------------- #
# H3 to H12: the remaining production datasets
# --------------------------------------------------------------------------- #

_CSV_ENTRIES = ("H3a", "H3b", "H3c", "H4b", "H4c", "H4d", "H5", "H6", "H7", "H12a", "H12b", "H12c", "H12d")


def _write_csv_with(tmp_path, entry, columns, rows=1, sep=","):
    path = tmp_path / entry.rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = list(columns) + [f"x{c}" for c in entry.required_column_suffixes]
    pd.DataFrame({c: ["1"] * rows for c in columns}).to_csv(path, index=False, sep=sep)


def _csv_columns(entry):
    return _required(entry) or []


def test_flags_blocking_and_where_each_remaining_entry_lives():
    verify = _load_script()
    flags = {"H3a": "restricted", "H3b": "restricted", "H3c": "restricted", "H8a": "matsim_only",
             "H8b": "matsim_only", "H9a": "matsim_only", "H9b": "matsim_only"}
    for name in ("H3a", "H3b", "H3c", "H4a", "H4b", "H4c", "H4d", "H5", "H6", "H7", "H8a", "H8b", "H9a", "H9b",
                 "H10", "H11", "H12a", "H12b", "H12c", "H12d"):
        entry = _entry(verify, name)
        assert entry.restricted == (flags.get(name) == "restricted"), name
        assert entry.matsim_only == (flags.get(name) == "matsim_only"), name
        assert entry.optional == (name in ("H10", "H11")), name
        assert entry.generated == (name in ("H5", "H6", "H7", "H8a", "H8b")), name


@pytest.mark.parametrize("name", _CSV_ENTRIES)
def test_csv_entries_need_the_file_a_row_and_every_required_column(tmp_path, name):
    verify = _load_script()
    entry = _entry(verify, name)
    columns = _csv_columns(entry)
    assert verify.check(entry, str(tmp_path))["detail"] == "file missing"
    _write_csv_with(tmp_path, entry, columns, rows=0)
    assert "no rows" in verify.check(entry, str(tmp_path))["detail"]
    _write_csv_with(tmp_path, entry, columns)
    assert verify.check(entry, str(tmp_path))["status"] == "OK"
    if columns:
        _write_csv_with(tmp_path, entry, columns[:-1])
        result = verify.check(entry, str(tmp_path))
        assert result["status"] == "MISSING" and result["detail"] == f"missing column(s): {columns[-1]}"
    if entry.required_column_suffixes:
        path = tmp_path / entry.rel_path
        pd.DataFrame({c: ["1"] for c in columns}).to_csv(path, index=False)
        assert "missing column(s): *_verb_zell_id" in verify.check(entry, str(tmp_path))["detail"]


def test_margin_csv_accepts_the_semicolon_file_with_an_index_column_and_either_id_prefix(tmp_path):
    verify = _load_script()
    entry = _entry(verify, "H4c")
    path = tmp_path / entry.rel_path
    path.parent.mkdir(parents=True)
    path.write_text(";wo_verb_zell_id;SvB_aGeB\n1;vg250-1;12\n", encoding="utf-8")
    assert verify.check(entry, str(tmp_path))["status"] == "OK"
    path.write_text(";ao_verb_zell_id;SvB_aGeB\n1;vg250-1;*\n", encoding="utf-8")
    assert verify.check(entry, str(tmp_path))["status"] == "OK"


def test_shapefile_zip_must_be_a_zip_holding_the_layer_file(tmp_path):
    import zipfile
    verify = _load_script()
    entry = _entry(verify, "H4a")
    path = tmp_path / entry.rel_path
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a zip")
    assert verify.check(entry, str(tmp_path))["detail"].startswith("unreadable zip")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("other.shp", b"x")
    assert verify.check(entry, str(tmp_path))["detail"].startswith("missing in the zip: verbindungen-verkehrszellen.shp")
    with zipfile.ZipFile(path, "w") as archive:
        for suffix in ("shp", "shx", "dbf", "prj"):
            archive.writestr(f"verbindungen-verkehrszellen.{suffix}", b"x")
    assert verify.check(entry, str(tmp_path))["status"] == "OK"
    path.write_bytes(b"")
    assert verify.check(entry, str(tmp_path))["detail"] == "file empty"


def test_cordon_osm_folder_needs_one_non_empty_file_of_the_kind_the_reader_globs(tmp_path):
    verify = _load_script()
    entry = _entry(verify, "H8b")
    folder = tmp_path / entry.rel_path
    assert verify.check(entry, str(tmp_path))["detail"] == "directory missing"
    folder.mkdir(parents=True)
    (folder / ".clip_signature").write_text("{}")
    assert verify.check(entry, str(tmp_path))["detail"] == "directory empty"
    (folder / "ring.osm.pbf").write_bytes(b"")
    (folder / "notes.txt").write_text("x")
    assert verify.check(entry, str(tmp_path))["status"] == "MISSING"
    # the reader (data.osm.cleaned.get_input_files) takes any name: not only the one the clip script writes
    (folder / "any-name.osm.pbf").write_bytes(b"x")
    assert verify.check(entry, str(tmp_path))["status"] == "OK"
    assert _entry(verify, "H8a").rel_path == "osm/germany-latest.zgb_ring.osm.pbf"


def test_freight_files_and_optional_files_need_content(tmp_path):
    import gzip
    verify = _load_script()
    for name in ("H9a", "H9b"):
        entry = _entry(verify, name)
        path = tmp_path / entry.rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"plain text")
        assert verify.check(entry, str(tmp_path))["detail"] == "unreadable gzip: bad magic bytes"
        path.write_bytes(gzip.compress(b"<plans/>"))
        assert verify.check(entry, str(tmp_path))["status"] == "OK"
    for name in ("H10", "H11"):
        entry = _entry(verify, name)
        path = tmp_path / entry.rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        assert verify.check(entry, str(tmp_path))["detail"] == "file missing"
        path.write_bytes(b"")
        assert verify.check(entry, str(tmp_path))["detail"] == "file empty"
        path.write_bytes(b"x")
        assert verify.check(entry, str(tmp_path))["status"] == "OK"


def test_paths_of_the_entries_are_those_the_reading_modules_name():
    from braunschweig.data.freight import german_wide
    from braunschweig.data.verbindungen import margins, work_od, zones
    verify = _load_script()
    assert _entry(verify, "H4a").rel_path == f"verbindungen/{zones.SHAPE_ZIP}"
    assert _entry(verify, "H4b").rel_path == f"verbindungen/{work_od.QZM_NAME}"
    assert _entry(verify, "H4c").rel_path == f"verbindungen/{margins.WO_NAME}"
    assert _entry(verify, "H4d").rel_path == f"verbindungen/{margins.AO_NAME}"
    assert _entry(verify, "H9a").rel_path == german_wide.DEFAULT_PLANS_PATH
    assert _entry(verify, "H9b").rel_path == german_wide.DEFAULT_NETWORK_PATH
    assert _required(_entry(verify, "H4b")) == ["wo_zell_id", "ao_zell_id", "gesamtpendler"]


def test_the_mid_flags_are_those_of_the_production_config():
    """Like the census flags: composed production config, or (for a key it leaves unset) the code default."""
    from braunschweig.config_compose import compose
    verify = _load_script()
    config = compose(os.path.join(_REPO_ROOT, "configs", "base_bs.yml"),
                     os.path.join(_REPO_ROOT, "configs", "overlays", "test_100pct.yml"))["config"]
    at_default = verify.mid_flags_at_code_default()
    flags = verify.production_mid_flags()
    assert at_default and set(at_default) <= set(flags)
    for key, value in flags.items():
        if key in at_default:
            assert key not in config and at_default[key] == value, key
        else:
            assert key in config and str(config[key]).strip().lower() == str(value).strip().lower(), key


def test_mid_columns_follow_the_production_switches_and_name_the_derived_ones_never():
    from braunschweig.popsim.mid import donor
    verify = _load_script()
    households = set(_required(_entry(verify, "H3a")))
    persons = set(_required(_entry(verify, "H3b")))
    wege = set(_required(_entry(verify, "H3c")))
    assert set(donor.MID_HOUSEHOLD_ATTR_COLS) <= households and {"HP_ALTER_1", "HP_ALTER_6"} <= households
    assert set(donor.MID_PERSON_ATTR_COLS) <= persons
    assert {"P_VAUTO", "mobil", "feiertag", "P_STREISE", "P_ARB_ENTF", "P_ARB_VM2_G", "kernwo", "arbwo",
            "hoff1_diff", "ST_WOTAG"} <= persons
    # tier 3 is on in production: its control expressions evaluate bildung1/bildung2 on the seed, and the seed loader
    # drops them silently when the file lacks them
    assert {"bildung1", "bildung2"} <= persons
    assert set(donor.MID_WEGE_REQUIRED_COLS) <= wege
    assert {"MODE", "W_SO2", "P_TAET", "pkw_fmf", "wegkm", "kernwo", "RegioStaR7", "W_GEW", "W_ZWD"} <= wege
    # switched off in production, or derived after loading: never required
    assert not {"P_NUTZ_AUTO", "P_FS_PKW", "PROXY_01", "mobil_diff"} & persons
    derived = {"trip_class", "hh_type5", "pt_ticket_group", "has_ebike", "number_of_bicycles", "source_H_ID"}
    assert not derived & (households | persons | wege)


def test_home_targets_columns_are_those_the_reader_requests(tmp_path, monkeypatch):
    """``home_targets.read_answers`` names its columns inside the function; H3b lists them, so a change of the
    reader that the list misses fails here."""
    from braunschweig.synthesis.commute_day import home_targets
    verify = _load_script()
    asked = []

    def record(path, **kwargs):
        asked.extend(kwargs["usecols"])
        return pd.DataFrame()

    persons = tmp_path / home_targets.MID_PERSONS_FILE
    persons.write_text("H_ID;P_ID\n1;1\n", encoding="utf-8")
    monkeypatch.setattr(pd, "read_csv", record)
    monkeypatch.setattr(home_targets, "detect_csv_separator", lambda path: ";")
    home_targets.read_answers(str(tmp_path), True, True)
    assert set(asked) <= set(_required(_entry(verify, "H3b")))


def test_the_committed_mikrozensus_tables_pass_and_load(tmp_path):
    """H12 has no generator: the files of this checkout must pass the check, and the reader must accept them."""
    from braunschweig.data.mikrozensus import reference
    verify = _load_script()
    data_path = os.path.join(_REPO_ROOT, "eqasim-data", "data")
    for name in ("H12a", "H12b", "H12c", "H12d"):
        result = verify.check(_entry(verify, name), data_path)
        assert result["status"] == "OK", (name, result["detail"])
    assert reference.load_commute_mode_by_distance(data_path)
    assert len(reference.load_national_distance(data_path))
    assert reference.load_bundesland_mode_margins(data_path)
    assert reference.load_bundesland_distance_margins(data_path)

# --------------------------------------------------------------------------- #
# Routes and versions from the dataset records (download guide, task 3.5)
# --------------------------------------------------------------------------- #

def _write_record(folder, dataset, entry, distribution=None):
    import yaml
    record = {"dataset": dataset, "acquisition": {"source": "https://example.invalid/recorded"},
              "verification": {"verifier_entry": entry}}
    if distribution is not None:
        record["distribution"] = distribution
    (folder / f"{dataset}.yml").write_text(yaml.safe_dump(record), encoding="utf-8")


def _run_main(verify, monkeypatch, capsys, inputs, *argv):
    import sys
    monkeypatch.setattr(verify, "INPUTS", inputs)
    monkeypatch.setattr(sys, "argv", ["verify_braunschweig_inputs.py", *argv])
    code = verify.main()
    return code, capsys.readouterr().out


def test_the_readme_explains_every_mark_of_the_check(tmp_path, monkeypatch, capsys):
    """Users decide by these marks what to obtain; the README once sent them to files that no run reads."""
    verify = _load_script()
    command = ("--matsim", "--pipeline", "popsim_mid", "--data-path", str(tmp_path))
    code, output = _run_main(verify, monkeypatch, capsys, verify.INPUTS, *command)
    assert code == 1
    marks = set(re.findall(r"^ *(\[[A-Z ?]+\])|^(--- .+ ---)$", output, re.M))
    _, complete = _run_main(verify, monkeypatch, capsys, [], *command)
    with open(os.path.join(_REPO_ROOT, "README.md"), encoding="utf-8") as readme:
        step = readme.read().split("### 4. Check of the input data")[1].split("### 5.")[0]
    printed = {tag or line for tag, line in marks} | {"[OK]", complete.splitlines()[-1]}
    assert set(re.findall(r"`([^`\n]+)`", step)) == printed


def test_full_sample_preflight_checks_only_the_configured_census_tables(tmp_path, monkeypatch, capsys):
    from dataclasses import replace
    from braunschweig.popsim import employment_grid, private_households, school_age
    from braunschweig.popsim.prepared_cells import clean_col_name

    verify = _load_script()
    inputs = [_entry(verify, key) for key in ("H1a", "H1b", "H2a", "H2b", "H2c")]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(verify, "stages_of", lambda paths: set())
    monkeypatch.setattr(verify, "load_ways", lambda *args: ({}, ""))
    args = ("--config", os.path.join(_REPO_ROOT, "configs/base_bs.yml"),
            os.path.join(_REPO_ROOT, "configs/overlays/bs_2025.yml"))
    cfg = verify.run_config(list(args[1:]))
    bundle = tmp_path / "eqasim-data/data/annual" / cfg["braunschweig.population.popsim.regional_release"]
    names = ["private_100m.parquet", "families_1km.parquet",
             *("kreis_controls/" + os.path.basename(inp.rel_path) for inp in inputs[2:])]
    employment = ["annual_target_year", *(f"annual_share_{sex}_{band}" for sex in ("M", "F")
                                          for band, _, _ in employment_grid.AGE_GROUPS)]
    school = [control.name for control in school_age.controls()]
    for inp, name, extra in zip(inputs, names, [[], [], employment, school, []]):
        # The 2025 grid holds private residents only, so it has no column of the persons outside private households.
        columns = [c for c in _file_columns(inp) if clean_col_name(c) != private_households.OUTSIDE_COLUMN]
        assert (len(columns) < len(_file_columns(inp))) is (verify.entry_key(inp) == "H1a")
        _write_columns(bundle, replace(inp, rel_path=name), columns + extra)
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *args)
    assert code == 0, output
    assert "H1a Configured 100 m cell file" in output and "CleanCensus 2022" not in output
    # A complete legacy table must never rescue a missing annual one.
    _write_columns(tmp_path / "eqasim-data/data", inputs[0], _file_columns(inputs[0]))
    (bundle / names[0]).unlink()
    # Keep the original county columns but omit the annual employment and education data.
    for index in (2, 3):
        _write_columns(bundle, replace(inputs[index], rel_path=names[index]), _file_columns(inputs[index]))
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *args)
    assert code == 1 and "private_100m.parquet" in output
    sections = _sections(output)
    assert set(sections) == {"H1a", "H2a", "H2b"}
    assert all(column in output for column in employment + school)
    assert all("on_request (data record bs_2025_private_households)" in block for block in sections.values())


def _sections(output):
    """The text of each ``[ ] name`` block of the download checklist, by the first word of the name."""
    blocks = output.split("\n[ ] ")[1:]
    return {block.split()[0]: block for block in blocks}


def _route_inputs(verify):
    return [verify.Input(name="T1 with steps", rel_path="t1.csv", source="prose one"),
            verify.Input(name="T2 record without block", rel_path="t2.csv", source="prose two"),
            verify.Input(name="T3 record without steps", rel_path="t3.csv", source="")]


def _route_records(folder):
    folder.mkdir()
    _write_record(folder, "dataset_one", "T1", {"route": "download", "steps": [
        {"action": "Open the portal.", "page": "https://example.invalid/portal"},
        {"action": "Save the file."}]})
    _write_record(folder, "dataset_two", "T2")
    _write_record(folder, "dataset_three", "T3", {"route": "generate"})


def test_a_missing_entry_names_the_route_and_the_steps_of_its_record(tmp_path, monkeypatch, capsys):
    """Route and steps (with their pages) come from the record; with no steps yet the recorded source stands in;
    an entry whose record has no block prints as before, and the exit code is the old one."""
    verify = _load_script()
    _route_records(tmp_path / "records")
    code, output = _run_main(verify, monkeypatch, capsys, _route_inputs(verify),
                             "--data-path", str(tmp_path / "data"), "--records-dir", str(tmp_path / "records"))
    sections = _sections(output)
    assert code == 1
    assert "Route:  download" in sections["T1"] and "Open the portal." in sections["T1"]
    assert "Step 1: Open the portal. (https://example.invalid/portal)" in sections["T1"]
    assert "Step 2: Save the file." in sections["T1"]
    assert "Source: prose one" in sections["T1"]
    assert "Route:" not in sections["T2"] and "Source: prose two" in sections["T2"]
    assert "Route:  generate" in sections["T3"] and "https://example.invalid/recorded" in sections["T3"]


@pytest.mark.parametrize("damage", ["no_folder", "broken_record", "wrong_shape"])
def test_unreadable_records_are_said_once_and_the_check_still_runs(tmp_path, monkeypatch, capsys, damage):
    """A fresh clone without records or a damaged record must neither hide the gap nor stop the check."""
    verify = _load_script()
    records = tmp_path / "records"
    if damage == "broken_record":
        _route_records(records)
        (records / "broken.yml").write_text("dataset: [unclosed", encoding="utf-8")
    elif damage == "wrong_shape":
        _route_records(records)
        _write_record(records, "broken", "T2", {"route": "download", "steps": "a text"})
    inputs = _route_inputs(verify)
    code, output = _run_main(verify, monkeypatch, capsys, inputs,
                             "--data-path", str(tmp_path / "data"), "--records-dir", str(records))
    assert code == 1
    assert len([line for line in output.splitlines() if "cannot name the routes" in line]) == 1
    assert all(f"[MISSING]    {inp.name}" in output for inp in inputs)
    if damage != "no_folder":
        assert "Route:  download" in _sections(output)["T1"]  # the readable records still serve


@pytest.mark.parametrize("optional, production, readers, pipeline, expected", [
    (False, "not_needed", (), "popsim_mid", False),
    (False, "not_needed", ("popsim_open",), "popsim_mid", False),
    (False, "not_needed", ("popsim_open",), "popsim_open", True),
    (False, "required", ("popsim_mid",), "popsim_mid", True),
    (False, "required", ("popsim_mid",), "simple_ipf_open", False),
    (False, "required", (), "popsim_mid", True),  # record and graph disagree: the strict answer counts
    (True, "optional", ("popsim_mid",), "popsim_mid", False),
    (True, "required", ("popsim_mid",), "popsim_mid", True),
    (True, "not_needed", ("simple_ipf_open",), "simple_ipf_open", True),
    (True, "not_needed", ("simple_ipf_open",), "popsim_mid", False),
])
def test_an_entry_is_required_only_for_a_pipeline_that_reads_it(optional, production, readers, pipeline, expected):
    verify = _load_script()
    inp = verify.Input(name="T1 table", rel_path="t1.csv", optional=optional)
    record = {"dataset": "d", "verification": {"verifier_entry": "T1"}, "requirements": {"production": production}}
    assert verify.is_required(inp, [record], {"d": readers}, pipeline) is expected
    assert verify.is_required(inp, [], {}, pipeline) is (not optional)  # no record: the entry decides


def test_a_production_start_drops_exactly_these_entries_and_adds_exactly_these():
    """A change of this list lets a production run start without a file, or stops it: look at the stages first."""
    verify = _load_script()
    records, problem = verify.load_records()
    ways, ways_problem = verify.load_ways()
    assert (problem, ways_problem) == ("", "")
    needed = {inp.name: verify.is_required(inp, records, ways, "popsim_mid") for inp in verify.INPUTS}
    dropped = {verify.entry_key(inp) for inp in verify.INPUTS if not inp.optional and not needed[inp.name]}
    added = {verify.entry_key(inp) for inp in verify.INPUTS if inp.optional and needed[inp.name]}
    assert dropped == {"A2", "A3", "B1b", "B4", "F9"}
    assert added == {"B21", "B22", "B23", "B24", "B27", "B33", "B34", "B35", "B36", "B37", "B41", "B42", "B43", "B44",
                     "B45", "B47"}


def test_entries_that_share_a_key_have_one_data_record():
    """Two branches that take the same free number merge without a conflict; each entry then names the record of the other, too."""
    verify = _load_script()
    records, _ = verify.load_records()
    entries, datasets = {}, {}
    for inp in verify.INPUTS:
        key = verify.entry_key(inp)
        entries.setdefault(key, []).append(inp.name)
        datasets.setdefault(key, set()).update(record["dataset"] for record in verify.records_of(inp, records))
    assert {key: names for key, names in entries.items() if len(names) > 1 and len(datasets[key]) > 1} == {}


def test_a_missing_file_production_does_not_read_does_not_stop_the_run(tmp_path, monkeypatch, capsys):
    verify = _load_script()
    (tmp_path / "records").mkdir()
    _write_record(tmp_path / "records", "unread", "T1", {"route": "download"})
    inputs = [verify.Input(name="T1 unread", rel_path="t1.csv", source="x")]
    argv = ("--data-path", str(tmp_path / "data"), "--records-dir", str(tmp_path / "records"))
    monkeypatch.setattr(verify, "load_ways", lambda *_: ({"unread": ("popsim_open",)}, ""))
    production = ("--pipeline", "popsim_mid")
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *argv, *production)
    assert code == 0 and "[NOT NEEDED] T1 unread" in output
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *argv, "--pipeline", "popsim_open")
    assert code == 1 and "[MISSING]    T1 unread" in output
    # a caller that names no workflow, or one that cannot be read, gets the strict list
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *argv)
    assert code == 1 and "[MISSING]    T1 unread" in output
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *argv, "--config", str(tmp_path / "absent.yml"))
    assert code == 1 and "cannot resolve the stages" in output
    monkeypatch.setattr(verify, "load_ways", lambda *_: ({}, "no graphs"))
    code, output = _run_main(verify, monkeypatch, capsys, inputs, *argv, *production)
    assert code == 1 and "counts as required" in output


@pytest.mark.parametrize("configs, workflow", [
    (("configs/base_bs.yml", "configs/overlays/test_100pct.yml"), "popsim_mid"),
    (("configs/fixtures/config_popsim_open_braunschweig.yml",), "popsim_open"),
    (("configs/fixtures/config_local_braunschweig_25pct.yml",), "simple_ipf_open"),
])
def test_the_workflow_comes_from_the_run_config_and_the_open_ones_ask_for_entd(configs, workflow):
    verify = _load_script()
    config = verify.run_config([os.path.join(_REPO_ROOT, path) for path in configs])
    assert verify.pipeline_of(config) == workflow
    records, _ = verify.load_records()
    ways, _ = verify.load_ways()
    entd = [inp for inp in verify.INPUTS if verify.entry_key(inp) == "A3"]
    assert entd and {verify.is_required(inp, records, ways, workflow) for inp in entd} == {workflow != "popsim_mid"}


# About 20 s per config: only the real stage graph shows whether the switches of a config reach the check, and no
# cheaper source than synpp knows the graph of a config that is not a stored one.
@pytest.mark.parametrize("config, freight", [("config_local_braunschweig.yml", True),
                                             ("config_popsim_mid_braunschweig.yml", False)])
def test_the_stages_of_the_config_decide_and_not_its_workflow(config, freight):
    """Freight is off in the full simple IPF configuration and on in production; these two configs differ from them."""
    pytest.importorskip("synpp")
    verify = _load_script()
    configs = [os.path.join(_REPO_ROOT, "configs", "fixtures", config)]
    records, _ = verify.load_records()
    workflow = verify.pipeline_of(verify.run_config(configs))
    ways, problem = verify.load_ways(workflow, verify.stages_of(configs))
    assert problem == ""

    def needed(run):
        return {verify.entry_key(inp) for inp in verify.INPUTS
                if verify.is_required(inp, records, ways, workflow, run=run)}
    assert {key: key in needed(True) for key in ("H9a", "H9b")} == {"H9a": freight, "H9b": freight}
    assert {key: key in needed(False) for key in ("H9a", "H9b")} == {"H9a": not freight, "H9b": not freight}


@pytest.mark.parametrize("optional, production, readers, expected", [
    (False, "required", ("popsim_mid",), False),  # production reads it, this smaller run does not
    (False, "required", (), True),  # record and stage records disagree: the strict answer counts
    (True, "not_needed", ("simple_ipf_open", "run"), True),  # a run that reads more than production
    (True, "optional", ("popsim_mid", "run"), False),
    (False, "not_needed", ("simple_ipf_open", "run"), True),
])
def test_a_mid_run_that_differs_from_production_is_judged_by_its_own_stages(optional, production, readers, expected):
    verify = _load_script()
    inp = verify.Input(name="T1 table", rel_path="t1.csv", optional=optional)
    record = {"dataset": "d", "verification": {"verifier_entry": "T1"}, "requirements": {"production": production}}
    assert verify.is_required(inp, [record], {"d": readers}, "popsim_mid", run=True) is expected


def test_without_a_workflow_everything_counts_that_some_workflow_needs():
    verify = _load_script()
    records, _ = verify.load_records()
    ways, _ = verify.load_ways()
    needed = {inp.name for inp in verify.INPUTS if verify.is_required(inp, records, ways, None)}
    assert {inp.name for inp in verify.INPUTS if not inp.optional} <= needed
    for workflow in verify.WORKFLOWS:
        assert {inp.name for inp in verify.INPUTS if verify.is_required(inp, records, ways, workflow)} <= needed


def test_a_run_is_not_asked_for_the_files_its_generated_inputs_were_built_from():
    """The simple IPF workflow reads the power table, not the MiD files it was built from."""
    verify = _load_script()
    records, _ = verify.load_records()
    ways, _ = verify.load_ways()
    needed = {verify.entry_key(inp) for inp in verify.INPUTS
              if verify.is_required(inp, records, ways, "simple_ipf_open")}
    assert "B20" in needed and not needed & {"H3a", "H3b", "H3c"}


def _version_inputs(verify):
    return [verify.Input(name=f"{key} {what}", rel_path=f"{key.lower()}.csv", source="prose", optional=key == "V5")
            for key, what in (("V1", "same file"), ("V2", "other file"), ("V3", "without files"),
                              ("V4", "no record"), ("V5", "absent"))]


def _version_records(folder):
    import hashlib
    folder.mkdir()
    sha = hashlib.sha256(b"abc").hexdigest()

    def files(name, digest):
        return {"route": "download", "version_used": {"label": "x", "files": [
            {"path": f"eqasim-data/data/{name}.csv", "sha256": digest, "bytes": 3}]}}
    _write_record(folder, "d1", "V1", files("v1", sha))
    _write_record(folder, "d2", "V2", files("v2", "0" * 64))
    _write_record(folder, "d3", "V3", {"route": "download", "version_used": {"label": "x"}})
    _write_record(folder, "d5", "V5", files("v5", sha))


def test_versions_compare_present_files_with_the_record_and_hash_only_on_request(tmp_path, monkeypatch, capsys):
    from braunschweig.documentation import distribution
    verify = _load_script()
    _version_records(tmp_path / "records")
    data = tmp_path / "data"
    data.mkdir()
    for name in ("v1", "v2", "v3", "v4"):
        (data / f"{name}.csv").write_bytes(b"abc")
    argv = ("--data-path", str(data), "--records-dir", str(tmp_path / "records"))

    def refuse(*args, **kwargs):
        raise AssertionError("a file was hashed without --versions")
    monkeypatch.setattr(distribution, "version_status", refuse)
    code, plain = _run_main(verify, monkeypatch, capsys, _version_inputs(verify), *argv)
    assert code == 0 and "VERSION" not in plain and "hashing" not in plain.lower()

    monkeypatch.undo()
    code, output = _run_main(verify, monkeypatch, capsys, _version_inputs(verify), *argv, "--versions")
    lines = {line.split("] ", 1)[1].split()[0]: line for line in output.splitlines()
             if line.lstrip().startswith("[") and "VERSION" in line}
    assert code == 0  # another version never fails the check
    assert "hashing" in output and "time" in output
    assert lines["V1"].lstrip().startswith("[SAME VERSION]")
    assert lines["V2"].lstrip().startswith("[OTHER VERSION]")
    assert "no recorded version" in lines["V3"].lower()
    assert "no recorded version" in lines["V4"].lower()
    assert "V5" not in lines  # an absent file has no version to compare


def test_entries_that_share_a_key_and_a_record_are_compared_by_path(tmp_path, monkeypatch, capsys):
    """Like the five ENTD files (one key) and the three MiD files (one record named by the first entry only)."""
    import hashlib
    verify = _load_script()
    (tmp_path / "records").mkdir()
    (tmp_path / "data").mkdir()
    for name in ("a", "b", "c"):
        (tmp_path / "data" / f"{name}.csv").write_bytes(b"abc")
    _write_record(tmp_path / "records", "shared", "K1", {"route": "apply", "version_used": {"label": "x", "files": [
        {"path": f"eqasim-data/data/{name}.csv", "sha256": hashlib.sha256(b"abc").hexdigest(), "bytes": 3}
        for name in ("a", "b", "c")]}})
    inputs = [verify.Input(name="K1 first", rel_path="a.csv", source="x"),
              verify.Input(name="K1 second", rel_path="b.csv", source="x"),
              verify.Input(name="K2 third", rel_path="c.csv", source="x")]
    argv = ("--data-path", str(tmp_path / "data"), "--records-dir", str(tmp_path / "records"), "--versions")
    _, output = _run_main(verify, monkeypatch, capsys, inputs, *argv)
    rows = [line.split() for line in output.splitlines() if "VERSION]" in line]
    assert [(row[0], row[3], row[-1]) for row in rows] == [
        ("[SAME", "first", "eqasim-data/data/a.csv"), ("[SAME", "second", "eqasim-data/data/b.csv"),
        ("[SAME", "third", "eqasim-data/data/c.csv")]
    (tmp_path / "data" / "c.csv").unlink()
    _, output = _run_main(verify, monkeypatch, capsys, inputs, *argv)
    assert "Route:  apply (data record shared)" in _sections(output)["K2"]


def test_the_two_census_tables_of_the_simple_ipf_workflow_are_optional_entries_of_their_records(tmp_path):
    """1000A-3082 and 1000A-2081 are read by the stages of the simple IPF workflow only (the production popsim
    pipeline does not need them), so a missing one is listed as optional and never blocks a production launch."""
    from braunschweig.data.census import households_size_age, households_type
    from braunschweig.documentation import distribution
    verify = _load_script()

    class _Recorder:
        def __init__(self):
            self.defaults = {}

        def config(self, key, default=None):
            self.defaults[key] = default

    recorder = _Recorder()
    households_size_age.configure(recorder)
    size_age, types = _entry(verify, "B38"), _entry(verify, "B39")
    assert size_age.rel_path == recorder.defaults["braunschweig.households_size_age_path"]
    assert types.rel_path == households_type.DEFAULT_HOUSEHOLDS_TYPE_PATH
    context = distribution.load_facts(_REPO_ROOT)
    for entry, dataset in ((size_age, "zensus2022_age_sex_size"), (types, "zensus2022_households_type")):
        assert entry.optional and not entry.matsim_only and not entry.generated and not entry.restricted
        assert distribution.pipelines_needing(dataset, context) == ("simple_ipf_open",)
        assert verify.check(entry, str(tmp_path))["status"] == "MISSING"
        (tmp_path / entry.rel_path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / entry.rel_path).write_bytes(b"PK")
        assert verify.check(entry, str(tmp_path))["status"] == "OK"


def test_census_cell_columns_ask_for_the_persons_outside_households_only_with_the_switch():
    from braunschweig.popsim import private_households
    from braunschweig.popsim.stage import config_keys as ck

    verify = _load_script()
    flags = verify.production_popsim_flags()
    assert flags[ck.KEY_PRIVATE_HOUSEHOLDS_ONLY] is True
    on = verify.census_cell_columns(flags)
    off = verify.census_cell_columns({**flags, ck.KEY_PRIVATE_HOUSEHOLDS_ONLY: False})
    assert private_households.OUTSIDE_COLUMN not in off
    assert sorted(set(on) - set(off)) == [private_households.OUTSIDE_COLUMN]


@pytest.mark.parametrize("overlay, asked", [("test_1pct.yml", True), ("test_100pct.yml", True), ("bs_2025.yml", False)])
def test_the_preflight_of_a_run_follows_the_runs_own_private_households_switch(overlay, asked):
    """The 2025 grid holds private residents only and has no column of the others. With the switch of the census
    runs the preflight would refuse a complete 2025 input (ADR-0312)."""
    from braunschweig.popsim import private_households

    verify = _load_script()
    config = verify.run_config([os.path.join(_REPO_ROOT, "configs", "base_bs.yml"),
                                os.path.join(_REPO_ROOT, "configs", "overlays", overlay)])
    required = _required(verify.configured_input(_entry(verify, "H1a"), config))
    assert (private_households.OUTSIDE_COLUMN in required) is asked
