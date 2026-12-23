"""School-corrected weight of ``scripts/extract_srv_primary_distance_targets.py`` (issue #357, ADR-0285).

The default run is the school-corrected extraction that wrote the four committed tables (owner decision of
2026-12-23, ADR-0285); ``--plain-weight`` switches the correction off and reproduces the data rows of the
earlier tables, which every measurement taken before commit 9bcfaec40 used as its targets (ADR-0285 names
them). The raw SrV files are
local-only, so the three tests on the real data skip in CI and in a fresh worktree;
``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name another ``eqasim-data/data/braunschweig`` folder that holds them
(the variable the other data-gated SrV tests read). The tests on a synthetic raw directory run everywhere.
"""
import hashlib
import importlib.util
import os
import sys
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.calibration import srv_distance_targets as T
from braunschweig.calibration import srv_education_withheld_cells as withheld_cells
from braunschweig.calibration import srv_weight_options as weight_options

REPO = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(REPO / "eqasim-data" / "data" / "braunschweig")))
RAW_SRV = DATA / "srv" / "srv2023_raw"
RAW_FILES = ("SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv")
COMMITTED = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
FACTORS = COMMITTED / "srv2023_school_weight_factors.csv"
TABLES = ("srv2023_commute_distance_by_kreis.csv", "srv2023_education_distance_by_kreis_level.csv",
          "srv2023_commute_distance_quantiles_by_kreis.csv", "srv2023_commute_distance_sensitivity_by_kreis.csv")
COMMUTE, EDUCATION, QUANTILES, SENSITIVITY = TABLES
COMMITTED_DATE = "2026-12-23"
# SHA256 of the data rows (comment lines excluded, LF) of the four tables at commit 942c885e6: the plain-weight
# targets of every measurement taken before commit 9bcfaec40 (ADR-0285). A plain run must still produce exactly these;
# for the education table that holds before its small cells are withheld, and for its published cells afterwards.
PLAIN_DATA_ROWS_SHA256 = {
    COMMUTE: "30c5a29811b4adf651bcbc85bea54c8c253e20b37b070b11b10d485f18b79194",
    EDUCATION: "460a321541557296545e105b99d65e1d6eb9a110d74768e9639995f02b37232c",
    QUANTILES: "d092926dbf8126af1c117a0297572126e6b729848c0603f3186c39a14c3a9db9",
    SENSITIVITY: "25abec07bab8eb61a7c86c0084c2e9034dcb439feaf4d6109d2e76927af54bd0",
}

BEFORE_WITHHOLDING = "education_before_withholding.csv"
EDUCATION_KEPT = ["level_geo", "code", "source", "education_level", "comparable", "n_persons"]    # shown in every row

needs_raw = pytest.mark.skipif(not all((RAW_SRV / name).is_file() for name in RAW_FILES),
                               reason="the SrV raw microdata is local-only (set EQASIM_BS_SHIFT_DAYS_DATA_DIR)")


def _extractor():
    spec = importlib.util.spec_from_file_location(
        "extract_srv_primary_distance_targets", REPO / "scripts" / "extract_srv_primary_distance_targets.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _lf(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def _table(path):
    return pd.read_csv(path, comment="#", dtype={"code": str})


def _capture_education_before_withholding(extractor, out, patch):
    """Make ``extractor`` also write the education table as it is before the small cells are withheld (same writer, no
    header, into ``out``), and return a dict that receives the observations of that table."""
    seen = {}
    withhold = extractor.withheld_cells.withhold_small_cells

    def spy(table, observations):
        extractor._write(table, out / BEFORE_WITHHOLDING, [])
        seen["observations"] = observations
        return withhold(table, observations)

    patch.setattr(extractor.withheld_cells, "withhold_small_cells", spy)
    return seen


def _data_rows(path):
    """The bytes of a table without its comment lines, LF only (the header holds the date and the wording)."""
    return b"".join(line for line in _lf(path).splitlines(keepends=True) if not line.startswith(b"#"))


def _differs(plain, corrected, columns):
    """True when any value of ``columns`` differs between two tables of the same rows (NaN equals NaN)."""
    a, b = plain[columns], corrected[columns]
    return bool((~((a == b) | (a.isna() & b.isna()))).any().any())


# ----------------------------------------------------------------------------- real microdata
# Each run reads the full raw files and bootstraps 500 replicates per cell (about 20 seconds); no
# fixture can show that the committed tables are what the committed code makes of the raw data.
@pytest.fixture(scope="module")
def default_run_and_observations(tmp_path_factory):
    out, extractor = tmp_path_factory.mktemp("default_run"), _extractor()
    with pytest.MonkeyPatch.context() as patch:
        seen = _capture_education_before_withholding(extractor, out, patch)
        assert extractor.main(["--raw", str(RAW_SRV), "--out-dir", str(out), "--generated-on", COMMITTED_DATE]) == 0
    return out, seen["observations"]


@pytest.fixture(scope="module")
def default_run(default_run_and_observations):
    return default_run_and_observations[0]


@pytest.fixture(scope="module")
def plain_run(tmp_path_factory):
    out, extractor = tmp_path_factory.mktemp("plain_run"), _extractor()
    with pytest.MonkeyPatch.context() as patch:
        _capture_education_before_withholding(extractor, out, patch)
        assert extractor.main(["--raw", str(RAW_SRV), "--out-dir", str(out), "--generated-on", COMMITTED_DATE,
                               "--plain-weight"]) == 0
    return out


@needs_raw
def test_default_run_reproduces_the_committed_tables_byte_for_byte(default_run):
    for name in TABLES:
        assert _lf(default_run / name) == _lf(COMMITTED / name), name


@needs_raw
def test_plain_weight_run_reproduces_the_data_rows_of_the_earlier_targets(plain_run):
    # The header of a plain run differs from the old one (date, wording), the numbers must not.
    for name in TABLES:
        written = BEFORE_WITHHOLDING if name == EDUCATION else name
        assert hashlib.sha256(_data_rows(plain_run / written)).hexdigest() == PLAIN_DATA_ROWS_SHA256[name], name


@needs_raw
@pytest.mark.parametrize("run", ["default_run", "plain_run"])
def test_withholding_only_empties_cells_of_the_education_table(run, request):
    # Compared as text: a cell of the written table is the one before the withholding or empty.
    out = request.getfixturevalue(run)
    before, after = (pd.read_csv(out / name, comment="#", dtype=str, keep_default_na=False)
                     for name in (BEFORE_WITHHOLDING, EDUCATION))
    marked = after.pop("values_withheld") == "True"
    pd.testing.assert_frame_equal(after[EDUCATION_KEPT], before[EDUCATION_KEPT])
    values = [c for c in before.columns if c not in EDUCATION_KEPT]
    shrunk = [c for c in values if c.startswith("share_shrunk_")]
    assert (before[values] != "").all(axis=None)
    same = after[values] == before[values]
    assert (after.loc[marked, values] == "").all(axis=None)
    assert same.loc[~marked, [c for c in values if c not in shrunk]].all(axis=None)
    # an unmarked row lacks its shrunk shares completely or not at all, and never in a comparable level
    without_shrunk = ~marked & (after[shrunk] == "").all(axis=1)
    assert same.loc[~marked & ~without_shrunk, shrunk].all(axis=None)
    assert (before.loc[without_shrunk, "comparable"] == "False").all()
    assert (int(marked.sum()), int(without_shrunk.sum())) == (25, 2)


@needs_raw
def test_no_committed_education_value_rests_on_fewer_than_ten_households(default_run_and_observations):
    observations = default_run_and_observations[1]
    table = _table(COMMITTED / EDUCATION)
    values = [c for c in table.columns if c not in EDUCATION_KEPT + ["values_withheld"]]
    levels = [T.education_level_descriptive(p, a) for p, a in zip(observations["purpose_code"], observations["age"])]
    level = pd.Series(levels, index=observations.index)
    for row in table[table[values].notna().any(axis=1)].itertuples():
        of_level = level.isin(["oberstufe", "bbs"]) if row.education_level == "upper_secondary" \
            else level == row.education_level
        if row.level_geo == "zgb":
            of_area = True
        elif row.level_geo == "rs7" or row.source == T.PROXY_SOURCE:
            of_area = observations["regiostar7"] == (int(row.code) if row.level_geo == "rs7" else T.PROXY_RS7)
        else:
            of_area = observations["kreis"] == row.code
        assert observations.loc[of_level & of_area, "hhnr"].nunique() >= 10, (row.level_geo, row.education_level)


@needs_raw
def test_school_weight_changes_adults_only(plain_run):
    # Only persons aged 20 to 69 have a factor, and the only education level with such persons is
    # university: every other education row keeps its plain-weight values, the work-based tables do not.
    plain, corrected = _table(plain_run / EDUCATION), _table(COMMITTED / EDUCATION)
    university = plain["education_level"] == "university"
    assert university.any() and (~university).any()
    columns = [c for c in plain.columns if c.startswith(("share_", "emd_noise_95")) or c == "mean_km"]
    pd.testing.assert_frame_equal(corrected.loc[~university, columns], plain.loc[~university, columns],
                                  check_exact=True)
    shares = [c for c in plain.columns if c.startswith("share_")]
    assert _differs(plain[university], corrected[university], shares)

    plain_work, corrected_work = _table(plain_run / COMMUTE), _table(COMMITTED / COMMUTE)
    assert _differs(plain_work, corrected_work, [c for c in plain_work.columns if c.startswith("share_")])
    assert _differs(plain_work, corrected_work, [c for c in plain_work.columns if c.startswith("emd_noise_95")])

    plain_quantiles, corrected_quantiles = _table(plain_run / QUANTILES), _table(COMMITTED / QUANTILES)
    assert _differs(plain_quantiles, corrected_quantiles, ["distance_km_euclid_raw", "distance_km_euclid_shrunk"])

    plain_sensitivity, corrected_sensitivity = _table(plain_run / SENSITIVITY), _table(COMMITTED / SENSITIVITY)
    keys = ["variant", "level_geo", "code"]
    pd.testing.assert_frame_equal(corrected_sensitivity[keys], plain_sensitivity[keys])
    sensitivity_shares = [c for c in plain_sensitivity.columns if c.startswith("share_")]
    for variant in plain_sensitivity["variant"].unique():
        rows = plain_sensitivity["variant"] == variant
        assert _differs(plain_sensitivity[rows], corrected_sensitivity[rows], sensitivity_shares), variant

    for name in (COMMUTE, EDUCATION):
        counts = [c for c in _table(plain_run / name).columns if c.startswith("n_persons")]
        pd.testing.assert_frame_equal(_table(COMMITTED / name)[counts], _table(plain_run / name)[counts],
                                      check_exact=True)


@pytest.mark.parametrize("explicit_out_dir", [False, True], ids=["default_out_dir", "committed_out_dir"])
def test_plain_weight_run_refuses_the_committed_output_folder(explicit_out_dir, tmp_path, capsys):
    # The plain tables carry the names of the committed school-corrected ones, so the guard must fire
    # before anything is read or written (the raw folder here is empty, which would raise another error).
    extractor = _extractor()
    out_dir = ["--out-dir", str(extractor.OUT_DEFAULT)] if explicit_out_dir else []
    with pytest.raises(SystemExit) as stop:
        extractor.main(["--raw", str(tmp_path), "--plain-weight", *out_dir])
    assert stop.value.code == 2
    assert "would overwrite the committed school-corrected tables" in capsys.readouterr().err


# ----------------------------------------------------------------------------- withheld education cells
KINDERGARTEN, SEKUNDAR_1, OBERSTUFE, BBS = (3, 4), (5, 12), (5, 17), (6, 17)      # (purpose code, age)


def _education_observations(groups):
    """Observations from (Kreis, municipality type, (purpose, age), households, persons per household)."""
    rows = []
    for number, (kreis, type_code, (purpose, age), n_households, household_size) in enumerate(groups):
        for h in range(n_households):
            rows += [{"hhnr": 1000 * number + h, "kreis": kreis, "regiostar7": type_code, "purpose_code": purpose,
                      "age": float(age), "distance_km": 0.5 + h % 9, "weight": 1.0 + h % 3}] * household_size
    return pd.DataFrame(rows)


def _withheld_table(groups):
    observations = _education_observations(groups)
    before = T.build_education_table(observations, n_bootstrap=5)
    keys = ["level_geo", "code", "education_level"]
    after = withheld_cells.withhold_small_cells(before, observations)
    assert list(after.columns) == list(before.columns) + ["values_withheld"]
    return before.set_index(keys), after.set_index(keys), after.attrs["withheld"]


VALUES = [c for c in ["mean_km", "median_km", *(f"share_{b}" for b in T.EDUCATION_BAND_LABELS),
                      *(f"share_shrunk_{b}" for b in T.EDUCATION_BAND_LABELS), "emd_noise_95"]]
SHRUNK = [c for c in VALUES if c.startswith("share_shrunk_")]
RAW = [c for c in VALUES if c not in SHRUNK]


def test_cell_of_nine_households_loses_its_values_and_a_cell_of_ten_keeps_them():
    # Kreis 03151: 9 households with 18 persons. Kreis 03153: 10 households with 20 persons. The Wolfsburg row counts the
    # households of its pool: 5 in each of the two type-72 Kreise, so it is published while both of them are withheld.
    before, after, counts = _withheld_table([
        ("03151", 73, KINDERGARTEN, 9, 2), ("03153", 75, KINDERGARTEN, 10, 2),
        ("03101", 72, KINDERGARTEN, 5, 2), ("03102", 72, KINDERGARTEN, 5, 2)])
    level = "kindergarten"
    small = after.loc[("kreis", "03151", level)]
    assert (small["n_persons"], small["source"], small["comparable"], small["values_withheld"]) == (18, "srv", True, True)
    assert small[VALUES].isna().all()
    for key in (("kreis", "03153", level), ("rs7", "75", level), ("kreis", "03103", level), ("zgb", "zgb", level)):
        assert not after.loc[key, "values_withheld"]
        assert after.loc[key, VALUES].tolist() == before.loc[key, VALUES].tolist()
    assert set(after.index[after["values_withheld"]]) == {
        ("kreis", "03151", level), ("rs7", "73", level), ("kreis", "03101", level), ("kreis", "03102", level)}
    # a cell without respondents is not a withheld one
    assert not after.loc[("kreis", "03154", level), "values_withheld"]
    assert counts["n_small"] == 4 and counts["n_counterpart"] == 0


def test_the_other_half_of_upper_secondary_is_withheld_with_a_small_half():
    # upper_secondary minus the published half would give the withheld half
    _, after, counts = _withheld_table([
        ("03151", 73, OBERSTUFE, 12, 1), ("03151", 73, BBS, 9, 1),        # bbs small: oberstufe goes too
        ("03153", 75, OBERSTUFE, 9, 1), ("03153", 75, BBS, 12, 1),        # and the other way round
        ("03157", 74, OBERSTUFE, 12, 1), ("03157", 74, BBS, 10, 1),       # both large enough
        ("03158", 76, OBERSTUFE, 12, 1)])                                 # no bbs respondent: nothing to protect
    def withheld(code):
        return {level: bool(after.loc[("kreis", code, level), "values_withheld"])
                for level in ("upper_secondary", "oberstufe", "bbs")}

    assert withheld("03151") == withheld("03153") == {"upper_secondary": False, "oberstufe": True, "bbs": True}
    assert withheld("03157") == withheld("03158") == {"upper_secondary": False, "oberstufe": False, "bbs": False}
    assert after.loc[("kreis", "03151", "oberstufe"), VALUES].isna().all()
    assert (counts["n_small"], counts["n_counterpart"]) == (4, 4)         # Kreis and type row each


def test_shrunk_shares_that_reveal_a_withheld_pool_go_only_in_a_descriptive_level(caplog):
    # The dominant type of Kreis 03151 is 73 (its kindergarten persons), but its older persons live in type 74, so its
    # rows are large while the pool 73 they are shrunk toward is small in bbs (hence withheld in oberstufe too) and in
    # sekundar_1. The shrunk shares of a comparable level are targets: they stay, and the case is counted and logged.
    with caplog.at_level("WARNING"):
        before, after, counts = _withheld_table([
            ("03151", 73, KINDERGARTEN, 40, 1), ("03151", 74, OBERSTUFE, 12, 1), ("03151", 74, BBS, 12, 1),
            ("03151", 74, SEKUNDAR_1, 12, 1), ("03154", 73, OBERSTUFE, 12, 1), ("03154", 73, BBS, 9, 1),
            ("03154", 73, SEKUNDAR_1, 9, 1)])
    for level in ("oberstufe", "bbs"):
        assert after.loc[("rs7", "73", level), "values_withheld"]
        row = after.loc[("kreis", "03151", level)]
        assert not row["values_withheld"] and row[SHRUNK].isna().all()
        assert row[RAW].tolist() == before.loc[("kreis", "03151", level), RAW].tolist()
    # the pool of upper_secondary (21 households) is published, so its shrunk shares stay
    for level in ("upper_secondary", "sekundar_1"):
        assert after.loc[("kreis", "03151", level), VALUES].tolist() == before.loc[("kreis", "03151", level), VALUES].tolist()
    assert counts["n_shrunk_only"] == 2
    assert counts["n_comparable_shrunk_kept"] == 1
    assert "sekundar_1" in caplog.text


def test_observations_that_do_not_fit_the_table_raise():
    observations = _education_observations([("03151", 73, KINDERGARTEN, 12, 1), ("03153", 75, KINDERGARTEN, 12, 1)])
    table = T.build_education_table(observations, n_bootstrap=5)
    with pytest.raises(ValueError, match="persons"):
        withheld_cells.withhold_small_cells(table, observations.iloc[1:])


# ----------------------------------------------------------------------------- synthetic raw files
KREISE = ("03101", "03102", "03151", "03153", "03154", "03157", "03158")
WORK_DISTANCE_KM = {"adult": 3.0, "child": 12.0}   # bands 0_5 and 10_20 of the work table
TRIP_WEIGHT = 100.0
ADULT_FACTOR = 2.0


def _csv(frame, path):
    frame.to_csv(path, sep=";", decimal=",", encoding="cp1252", index=False)


def _trip(hhnr, pnr, wnr, outbound, purpose, home_ags, away_ags, km):
    return {"HHNR": hhnr, "PNR": pnr, "WNR": wnr,
            # a return trip starts at the purpose and ends at home; its own V_ZWECK is no purpose of interest
            "V_ZWECK": purpose if outbound else 19, "E_START_ZWECK": -7 if outbound else purpose,
            "V_START_LAGE": 1 if outbound else 2, "V_ZIEL_LAGE": 2 if outbound else 1,
            "V_START_AGS": home_ags if outbound else away_ags, "V_ZIEL_AGS": away_ags if outbound else home_ags,
            "V_LAENGE": km, "GIS_LAENGE": km, "GIS_LAENGE_GUELTIG": 1, "GEWICHT_W_ZENSUS": TRIP_WEIGHT,
            "REGIOSTAR7": 72, "STICHTAG_WTAG": 3}


@pytest.fixture(scope="module")
def synthetic_raw(tmp_path_factory):
    """Per Kreis one worker aged 30 (two work trips) and one student aged 25 (one university trip).

    Kreis 03101 also holds a child aged 10 with a work trip, which has no factor.
    """
    root = tmp_path_factory.mktemp("synthetic")
    raw = root / "raw"
    raw.mkdir()
    households, persons, trips = [], [], []

    def add_person(hhnr, age, school_degree):
        persons.append({"HHNR": hhnr, "PNR": 1, "V_ALTER": age, "V_ERW": 1, "E_ANZ_WEGE": 2,
                        "GEWICHT_P_ZENSUS": TRIP_WEIGHT, "MITTL_WERKTAG": 1, "V_GESCHLECHT": 1,
                        "V_SCHULAB": school_degree})

    factor_rows = []
    for i, kreis in enumerate(KREISE):
        home_ags, other_ags = int(kreis) * 1000, int(kreis) * 1000 + 1
        worker, student, child = 100 + 10 * i + 1, 100 + 10 * i + 2, 100 + 10 * i + 3
        for hhnr in (worker, student):
            households.append({"HHNR": hhnr, "AGS": home_ags})
        add_person(worker, 30, 1)
        add_person(student, 25, 3)
        # a work trip within the home Gemeinde and its return trip, so the weight must be applied once
        trips += [_trip(worker, 1, wnr, outbound, 1, home_ags, home_ags, WORK_DISTANCE_KM["adult"])
                  for wnr, outbound in ((1, True), (2, False))]
        trips.append(_trip(student, 1, 1, True, 6, home_ags, other_ags, 7.0))
        factor_rows += [
            {"kreis": kreis, "age_band": "30_39", "sex": "m", "school_class": "without",
             "factor": ADULT_FACTOR if kreis == "03101" else 1.0, "n_persons": 1},
            {"kreis": kreis, "age_band": "20_29", "sex": "m", "school_class": "with", "factor": 1.0,
             "n_persons": 1}]
        if kreis == "03101":
            households.append({"HHNR": child, "AGS": home_ags})
            add_person(child, 10, -9)
            trips.append(_trip(child, 1, 1, True, 1, home_ags, other_ags, WORK_DISTANCE_KM["child"]))
    _csv(pd.DataFrame(households), raw / "SrV2023_Haushalte.csv")
    _csv(pd.DataFrame(persons), raw / "SrV2023_Personen.csv")
    _csv(pd.DataFrame(trips), raw / "SrV2023_Wege.csv")
    factors = root / "synthetic_school_weight_factors.csv"
    factors.write_text("# synthetic factors for the extractor test\n"
                       + pd.DataFrame(factor_rows).to_csv(index=False, lineterminator="\n"), encoding="utf-8")
    return raw, factors


def _run(raw, out, *options):
    assert _extractor().main(["--raw", str(raw), "--out-dir", str(out), "--n-bootstrap", "5",
                              "--generated-on", COMMITTED_DATE, *options]) == 0
    return out


@pytest.fixture(scope="module")
def synthetic_runs(synthetic_raw, tmp_path_factory):
    """One run per way of choosing the weight: switched off, an explicit factor file, and no option at all.

    The default factor file is the committed one, which does not fit the synthetic persons, so the default of the
    shared weight options is pointed at the synthetic factors for the third run.
    """
    raw, factors = synthetic_raw
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(weight_options, "DEFAULT_FACTORS", factors)
        return {"plain": _run(raw, tmp_path_factory.mktemp("synthetic_plain"), "--plain-weight"),
                "explicit": _run(raw, tmp_path_factory.mktemp("synthetic_explicit"),
                                 "--school-weight-factors", str(factors)),
                "default": _run(raw, tmp_path_factory.mktemp("synthetic_default"))}


@pytest.mark.parametrize("arm, expected", [("plain", (0.5, 0.5)), ("explicit", (2 / 3, 1 / 3)),
                                           ("default", (2 / 3, 1 / 3))])
def test_school_weight_multiplies_each_trip_once(synthetic_runs, arm, expected):
    # Kreis 03101 has the worker aged 30 (factor 2.0, 3 km, one trip each way) and the child aged 10
    # (no factor, 12 km), both with trip weight 100. Hand-computed band shares 0_5 and 10_20 of the work
    # table: plain 100 / 200 and 100 / 200; corrected 200 / 300 and 100 / 300. A factor applied twice
    # would give 400 / 500 and 100 / 500. The run without any weight option must be the corrected one.
    row = _table(synthetic_runs[arm] / COMMUTE).query("level_geo == 'kreis' and code == '03101'")
    assert len(row) == 1
    assert (float(row["share_all_0_5"].iloc[0]), float(row["share_all_10_20"].iloc[0])) == pytest.approx(expected)


def test_corrected_header_names_the_factor_file(synthetic_runs, synthetic_raw):
    factor_file = synthetic_raw[1]
    digest = hashlib.sha256(factor_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    for name in TABLES:
        for arm, factors_named in (("plain", False), ("explicit", True), ("default", True)):
            header = [line for line in (synthetic_runs[arm] / name).read_text(encoding="utf-8").splitlines()
                      if line.startswith("#")]
            text = "\n".join(header)
            assert (factor_file.name in text) is factors_named, (name, arm)
            assert ("SHA256" in text) is factors_named, (name, arm)
            if factors_named:
                assert digest in text, (name, arm)

    # the plain-weight sentence must not stay in the header of corrected numbers
    for name in TABLES[:3]:
        for arm, factors_named in (("plain", False), ("explicit", True), ("default", True)):
            weight = [line for line in (synthetic_runs[arm] / name).read_text(encoding="utf-8").splitlines()
                      if line.startswith("# Weight:")]
            assert len(weight) == 1 and ("school factor" in weight[0]) is factors_named, (name, arm)


def test_missing_factor_file_stops_before_any_table_is_written(synthetic_raw, tmp_path):
    with pytest.raises(FileNotFoundError, match="factor file missing"):
        _run(synthetic_raw[0], tmp_path / "out", "--school-weight-factors", str(tmp_path / "absent.csv"))
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("options", [[], ["--plain-weight"]], ids=["default_weight", "plain_weight"])
def test_bias_check_writes_no_table_and_is_not_stopped_by_the_weight_guard(options, synthetic_raw, tmp_path,
                                                                           monkeypatch):
    # The check compares distances only. It must return 0 under either weight, also without --out-dir (the
    # committed folder, where a plain run would otherwise be refused), and leave the output folder untouched.
    # The default folder is redirected to an empty temporary one, so the call without --out-dir can never
    # touch the committed tables, whatever the check does.
    out = tmp_path / "out"
    default_out = tmp_path / "default_out"
    default_out.mkdir()
    extractor = _extractor()
    monkeypatch.setattr(extractor, "OUT_DEFAULT", default_out)
    assert extractor.main(["--raw", str(synthetic_raw[0]), "--bias-check", *options]) == 0
    assert list(default_out.iterdir()) == []
    assert extractor.main(["--raw", str(synthetic_raw[0]), "--out-dir", str(out), "--bias-check", *options]) == 0
    assert not out.exists()
