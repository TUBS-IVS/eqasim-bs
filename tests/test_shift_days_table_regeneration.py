"""The committed shift-days reference tables regenerate from the raw data (issue #709, part 1).

Data-gated: the SrV scientific-use files, the census JSON and the building release 2025c are
local-only and gitignored, so this test skips with a reason in a checkout without them (CI and a
fresh worktree). Where they are present it runs the three builders' ``main()`` into ``tmp_path`` and
asserts that every data row equals the committed table. The ``#`` header lines may differ in their
wording and build date, but every SHA-256 digest they name (the code that built the table, the input
files) must be the committed one, so a header that names a stale code or input digest fails.
Numeric columns are compared with a tight relative tolerance (``RTOL``, ``ATOL``: the raking and
the matrix inverse may differ in the last digit on another BLAS), all other columns exactly.

``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name another ``eqasim-data/data/braunschweig`` folder that
holds the raw inputs (for a worktree whose own data folder has no gitignored files); the committed
tables are always read from this checkout.

Also covers ``place_fit.read_candidate_buildings`` on a tiny fixture of the real file formats.
"""
import importlib.util
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.shift_days import place_fit as F

REPO = Path(__file__).resolve().parents[1]
COMMITTED = REPO / "eqasim-data" / "data" / "braunschweig"
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(COMMITTED)))
RAW_SRV = DATA / "srv" / "srv2023_raw"
CENSUS = DATA / "popsim" / "raw_zensus2022_2000S-2038" / "2000S-2038_ALTGR2_GEOLK4.json"
RELEASE = DATA / "buildings" / "releases" / "2025c" / "workplace"
RAW_INPUTS = [RAW_SRV / name for name in ("SrV2023_Personen.csv", "SrV2023_Haushalte.csv", "SrV2023_Wege.csv")] + [
    CENSUS, RELEASE / "workplace_potentials.gpkg", RELEASE / "building_changes.csv"]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass of a script resolves its module through sys.modules
    spec.loader.exec_module(module)
    return module


#: tolerance for numeric columns (last-digit differences of another BLAS); everything else is exact
RTOL, ATOL = 1e-9, 1e-12


def _data_rows(path: Path) -> pd.DataFrame:
    """The table without its ``#`` header lines, every cell as text (a blank stays a blank)."""
    return pd.read_csv(path, comment="#", dtype=str, keep_default_na=False, encoding="utf-8")


def _column_differs(new: pd.Series, committed: pd.Series) -> bool:
    """True when the columns differ: numeric ones beyond ``RTOL`` / ``ATOL``, other ones in any cell."""
    # Only cells written as a decimal number or with an exponent are floating-point results; integers and
    # identifiers ("03101" against "3101") must match as text.
    is_float = committed.str.contains(r"[.eE]", regex=True) & (committed != "")
    if not is_float.any():
        return not new.equals(committed)
    try:
        new_numeric = pd.to_numeric(new[is_float], errors="raise").to_numpy(float)
        committed_numeric = pd.to_numeric(committed[is_float], errors="raise").to_numpy(float)
    except (ValueError, TypeError):
        return not new.equals(committed)
    if not np.allclose(new_numeric, committed_numeric, rtol=RTOL, atol=ATOL, equal_nan=True):
        return True
    return not new[~is_float].equals(committed[~is_float])


#: a SHA-256 digest named in a header line (code or input file)
_DIGEST = re.compile(r"\b[0-9a-f]{64}\b")


def _header_digests(path: Path) -> list:
    """The SHA-256 digests the ``#`` header lines of a table name, in order."""
    with open(path, encoding="utf-8") as handle:
        return [digest for line in handle if line.startswith("#") for digest in _DIGEST.findall(line)]


def _tables_differ(new: Path, committed: Path) -> bool:
    if _header_digests(new) != _header_digests(committed):
        return True
    new_rows, committed_rows = _data_rows(new), _data_rows(committed)
    if list(new_rows.columns) != list(committed_rows.columns) or len(new_rows) != len(committed_rows):
        return True
    return any(_column_differs(new_rows[c], committed_rows[c]) for c in new_rows.columns)


def test_the_table_comparison_allows_a_last_digit_but_nothing_else(tmp_path):
    def write(name, text):
        (tmp_path / name).write_text("# header " + name + "\n" + text, encoding="utf-8")
        return tmp_path / name

    head = "unit,share,flag\n"
    base = write("a.csv", head + "u1,0.123456789012345,True\nu2,,False\n")
    assert not _tables_differ(write("b.csv", head + "u1,0.12345678901235,True\nu2,,False\n"), base)
    assert _tables_differ(write("c.csv", head + "u1,0.1235,True\nu2,,False\n"), base)
    assert _tables_differ(write("d.csv", head + "u1,0.123456789012345,True\nu2,0.5,False\n"), base)
    assert _tables_differ(write("e.csv", head + "u1,0.123456789012345,False\nu2,,False\n"), base)
    assert _tables_differ(write("f.csv", head + "u1,0.123456789012345,True\n"), base)
    # integer and identifier cells compare as text: a leading zero is a difference
    ids = write("g.csv", "code,n,share\n03101,12,0.5\n03102,7,0.25\n")
    assert not _tables_differ(write("h.csv", "code,n,share\n03101,12,0.5000000000001\n03102,7,0.25\n"), ids)
    assert _tables_differ(write("i.csv", "code,n,share\n3101,12,0.5\n03102,7,0.25\n"), ids)
    assert _tables_differ(write("j.csv", "code,n,share\n03101,13,0.5\n03102,7,0.25\n"), ids)
    # a header that names another code or input digest is stale, whatever its date says
    stamped = write("k.csv", "# Code: x.py text sha256 " + "a" * 64 + "\n" + head + "u1,0.5,True\n")
    assert not _tables_differ(write("l.csv", "# Built today; Code: x.py text sha256 " + "a" * 64 + "\n" + head
                                    + "u1,0.5,True\n"), stamped)
    assert _tables_differ(write("m.csv", "# Code: x.py text sha256 " + "b" * 64 + "\n" + head + "u1,0.5,True\n"),
                          stamped)


@pytest.mark.skipif(not all(p.is_file() for p in RAW_INPUTS),
                    reason="local-only raw inputs (SrV 2023 raw files, census 2000S-2038 JSON, building release "
                           "2025c) are not in this checkout")
def test_the_committed_tables_regenerate_from_the_raw_data(tmp_path):
    # Runs the full builders on the real SrV and building data (tens of seconds): the contract is that
    # the committed tables are what the committed code makes of the raw data, which no fixture can show.
    built = {"srv": tmp_path / "srv", "svb": tmp_path / "svb"}
    school = _load("build_srv_school_weight")
    assert school.main(["--raw", str(RAW_SRV), "--census", str(CENSUS), "--out-dir", str(built["srv"])]) == 0
    extract = _load("extract_srv_work_time_classes")
    assert extract.main(["--raw", str(RAW_SRV), "--out-dir", str(built["srv"]),
                         "--factors", str(built["srv"] / school.FACTOR_TABLE)]) == 0
    estimate = _load("estimate_shift_place_weight")
    assert estimate.main(["--buildings", str(RELEASE / "workplace_potentials.gpkg"),
                          "--building-municipalities", str(RELEASE / "building_changes.csv"),
                          "--building-release-label", "buildings release 2025c", "--out-dir", str(built["svb"]),
                          "--destination-table", str(built["srv"] / extract.TABLE_DESTINATION)]) == 0
    pairs = [(built["srv"] / school.CENSUS_TABLE, COMMITTED / "popsim" / school.CENSUS_TABLE)]
    tables = {"srv": [school.FACTOR_TABLE, extract.TABLE_HOME, extract.TABLE_DESTINATION, extract.TABLE_WOLFSBURG,
                      extract.TABLE_MORNING],
              "svb": [estimate.FULL_TABLE, estimate.WITHOUT_TABLE, estimate.LEAVE_ONE_OUT_TABLE]}
    pairs += [(built[folder] / name, COMMITTED / folder / name) for folder, names in tables.items() for name in names]
    differing = [committed.name for new, committed in pairs if _tables_differ(new, committed)]
    assert differing == []


def test_candidate_buildings_keep_the_ags_as_text_and_take_the_work_weight(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box

    columns = ["assigned_Workers", "assigned_School", "assigned_University", "assigned_Kindergarten",
               "assigned_Retail_Daily", "assigned_Retail_Non_Daily", "assigned_Leisure", "value_business",
               "value_errands", "value_sports", "value_meetup", "value_lessons"]
    data = {"building_id": ["DENIAL01000002A1", "way/12", "DENIAL01000001B2"], "zone_no": [3.0, 3.0, 7.0],
            "name": ["a", "b", "c"], "label_en": ["x", "y", "z"],
            "bosserhof_class": ["Industrial operations / Production", "Hospitals", "retail (small-scale)"],
            "storeys": [2.0, 1.0, 3.0], "floor_area_m2": [100.0, 50.0, 80.0], "value_assumed": ["a", "b", "c"]}
    for column in columns:
        data[column] = [0.0, 0.0, 0.0]
    data["assigned_Workers"] = [12.5, 0.0, 3.0]
    buildings = tmp_path / "workplace_potentials.gpkg"
    gpd.GeoDataFrame(data, geometry=[box(0, 0, 1, 1), box(2, 0, 3, 1), box(4, 0, 5, 1)],
                     crs="EPSG:25832").to_file(buildings, layer="buildings", driver="GPKG")
    ledger = tmp_path / "building_changes.csv"   # the release ledger is comma-separated ASCII
    ledger.write_text("building_id,ags,zone_no,weight_before,weight_after,reason\n"
                      "DENIAL01000002A1,03101000,310166901,10.9,11.8,scaled\n"
                      "way/12,03153019,315300101,0.0,0.0,scaled\n", encoding="ascii")
    out = F.read_candidate_buildings(buildings, ledger).set_index("building_id")
    assert out.loc["DENIAL01000002A1", "municipality"] == "03101000"
    assert out.loc["way/12", "municipality"] == "03153019"
    assert pd.isna(out.loc["DENIAL01000001B2", "municipality"])     # not in the ledger: no municipality
    assert out["work_weight"].to_dict() == {"DENIAL01000002A1": 12.5, "way/12": 0.0, "DENIAL01000001B2": 3.0}
    assert out.loc["DENIAL01000002A1", "bosserhof_class"] == "industrial operations production"


def test_the_generated_table_digest_ignores_only_the_build_date(tmp_path):
    """PR #722 reviews: a downstream header names its generated inputs by a digest that leaves out only the DATE
    of the input's '# Built <date> by <producer> (text sha256 ...)' line (the real header format of
    srv2023_school_weight_factors.csv), so a rebuild on another day keeps the digest, while a changed data row, a
    changed producer or code digest on that same line, or a changed digest in another header line changes it."""
    from braunschweig.generated_table_digest import generated_table_sha256
    sha_a, sha_b = "a" * 64, "b" * 64

    def write(name, built, row="u1,0.5", code="Inputs: x.csv sha256 " + "c" * 64):
        path = tmp_path / name
        path.write_text(f"# Table header\n# {built}\n# {code}\nunit,share\n{row}\n", encoding="utf-8")
        return generated_table_sha256(path)

    def built(date="2026-12-04", script="scripts/build_srv_school_weight.py", script_sha=sha_a, module_sha=sha_a):
        return (f"Built {date} by {script} (text sha256 {script_sha}) with braunschweig/calibration/"
                f"srv_school_weight.py (text sha256 {module_sha})")

    base = write("a.csv", built())
    assert write("b.csv", built(date="2026-12-05")) == base
    assert write("c.csv", built(), row="u1,0.6") != base
    assert write("d.csv", built(), code="Inputs: x.csv sha256 " + "d" * 64) != base
    assert write("e.csv", built(script="scripts/other_builder.py")) != base
    assert write("f.csv", built(script_sha=sha_b)) != base
    assert write("g.csv", built(module_sha=sha_b)) != base


@pytest.mark.skipif(not all(p.is_file() for p in RAW_INPUTS[:4]),
                    reason="local-only raw inputs (SrV 2023 raw files, census 2000S-2038 JSON) are not in this checkout")
def test_a_rebuild_of_the_factor_table_on_another_day_keeps_the_downstream_digests(tmp_path):
    """The school-weight factor table built on two different days differs only in its Built line, and the SrV
    work-time-class exports name the same input digest for both (the defect: a header check that fails on the day
    after the build although nothing changed)."""
    from braunschweig.generated_table_digest import generated_table_sha256
    school = _load("build_srv_school_weight")
    extract = _load("extract_srv_work_time_classes")
    built = {}
    for day in ("2026-01-01", "2026-02-02"):
        out = tmp_path / day
        assert school.main(["--raw", str(RAW_SRV), "--census", str(CENSUS), "--out-dir", str(out),
                            "--build-date", day]) == 0
        built[day] = out / school.FACTOR_TABLE
    first, second = built.values()
    assert first.read_bytes() != second.read_bytes()
    assert generated_table_sha256(first) == generated_table_sha256(second)
    assert extract._digest_lines(RAW_SRV, first) == extract._digest_lines(RAW_SRV, second)
