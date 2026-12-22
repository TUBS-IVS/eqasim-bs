"""Optional school-corrected weight of ``scripts/extract_srv_primary_distance_targets.py`` (issue #357).

The default run must stay the plain-weight extraction that produced the four committed tables; only
``--school-weight-factors`` switches the correction on. The raw SrV files are local-only, so the two
tests on the real data skip in CI and in a fresh worktree; ``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name
another ``eqasim-data/data/braunschweig`` folder that holds them (the variable the other data-gated SrV
tests read). The two tests on a synthetic raw directory run everywhere.
"""
import hashlib
import importlib.util
import os
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(REPO / "eqasim-data" / "data" / "braunschweig")))
RAW_SRV = DATA / "srv" / "srv2023_raw"
RAW_FILES = ("SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv")
COMMITTED = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
FACTORS = COMMITTED / "srv2023_school_weight_factors.csv"
TABLES = ("srv2023_commute_distance_by_kreis.csv", "srv2023_education_distance_by_kreis_level.csv",
          "srv2023_commute_distance_quantiles_by_kreis.csv", "srv2023_commute_distance_sensitivity_by_kreis.csv")
COMMUTE, EDUCATION, QUANTILES, SENSITIVITY = TABLES
COMMITTED_DATE = "2026-09-04"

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


def _differs(plain, corrected, columns):
    """True when any value of ``columns`` differs between two tables of the same rows (NaN equals NaN)."""
    a, b = plain[columns], corrected[columns]
    return bool((~((a == b) | (a.isna() & b.isna()))).any().any())


# ----------------------------------------------------------------------------- real microdata
# Each run reads the full raw files and bootstraps 500 replicates per cell (about 20 seconds); no
# fixture can show that the committed tables are what the committed code makes of the raw data.
@pytest.fixture(scope="module")
def default_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("default_run")
    assert _extractor().main(["--raw", str(RAW_SRV), "--out-dir", str(out),
                              "--generated-on", COMMITTED_DATE]) == 0
    return out


@pytest.fixture(scope="module")
def corrected_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("corrected_run")
    assert _extractor().main(["--raw", str(RAW_SRV), "--out-dir", str(out), "--generated-on", COMMITTED_DATE,
                              "--school-weight-factors", str(FACTORS)]) == 0
    return out


@needs_raw
def test_default_run_reproduces_the_committed_tables_byte_for_byte(default_run):
    for name in TABLES:
        assert _lf(default_run / name) == _lf(COMMITTED / name), name


@needs_raw
def test_school_weight_changes_adults_only(corrected_run):
    # Only persons aged 20 to 69 have a factor, and the only education level with such persons is
    # university: every other education row keeps its plain-weight values, the work-based tables do not.
    plain, corrected = _table(COMMITTED / EDUCATION), _table(corrected_run / EDUCATION)
    university = plain["education_level"] == "university"
    assert university.any() and (~university).any()
    columns = [c for c in plain.columns if c.startswith(("share_", "emd_noise_95")) or c == "mean_km"]
    pd.testing.assert_frame_equal(corrected.loc[~university, columns], plain.loc[~university, columns],
                                  check_exact=True)
    shares = [c for c in plain.columns if c.startswith("share_")]
    assert _differs(plain[university], corrected[university], shares)

    plain_work, corrected_work = _table(COMMITTED / COMMUTE), _table(corrected_run / COMMUTE)
    assert _differs(plain_work, corrected_work, [c for c in plain_work.columns if c.startswith("share_")])
    assert _differs(plain_work, corrected_work, [c for c in plain_work.columns if c.startswith("emd_noise_95")])

    plain_quantiles, corrected_quantiles = _table(COMMITTED / QUANTILES), _table(corrected_run / QUANTILES)
    assert _differs(plain_quantiles, corrected_quantiles, ["distance_km_euclid_raw", "distance_km_euclid_shrunk"])

    plain_sensitivity, corrected_sensitivity = _table(COMMITTED / SENSITIVITY), _table(corrected_run / SENSITIVITY)
    keys = ["variant", "level_geo", "code"]
    pd.testing.assert_frame_equal(corrected_sensitivity[keys], plain_sensitivity[keys])
    sensitivity_shares = [c for c in plain_sensitivity.columns if c.startswith("share_")]
    for variant in plain_sensitivity["variant"].unique():
        rows = plain_sensitivity["variant"] == variant
        assert _differs(plain_sensitivity[rows], corrected_sensitivity[rows], sensitivity_shares), variant

    for name in (COMMUTE, EDUCATION):
        counts = [c for c in _table(COMMITTED / name).columns if c.startswith("n_persons")]
        pd.testing.assert_frame_equal(_table(corrected_run / name)[counts], _table(COMMITTED / name)[counts],
                                      check_exact=True)


@pytest.mark.parametrize("explicit_out_dir", [False, True], ids=["default_out_dir", "committed_out_dir"])
def test_school_weight_run_refuses_the_committed_output_folder(explicit_out_dir, tmp_path, capsys):
    # The corrected tables carry the names of the committed plain-weight ones, so the guard must fire
    # before anything is read or written (the raw folder here is empty, which would raise another error).
    extractor = _extractor()
    out_dir = ["--out-dir", str(extractor.OUT_DEFAULT)] if explicit_out_dir else []
    with pytest.raises(SystemExit) as stop:
        extractor.main(["--raw", str(tmp_path), "--school-weight-factors", str(FACTORS), *out_dir])
    assert stop.value.code == 2
    assert "would overwrite the committed plain-weight tables" in capsys.readouterr().err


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
    raw, factors = synthetic_raw
    return (_run(raw, tmp_path_factory.mktemp("synthetic_plain")),
            _run(raw, tmp_path_factory.mktemp("synthetic_corrected"), "--school-weight-factors", str(factors)))


def test_school_weight_multiplies_each_trip_once(synthetic_runs):
    # Kreis 03101 has the worker aged 30 (factor 2.0, 3 km, one trip each way) and the child aged 10
    # (no factor, 12 km), both with trip weight 100. Hand-computed band shares 0_5 and 10_20 of the work
    # table: plain 100 / 200 and 100 / 200; corrected 200 / 300 and 100 / 300. A factor applied twice
    # would give 400 / 500 and 100 / 500.
    def shares(out):
        row = _table(out / COMMUTE).query("level_geo == 'kreis' and code == '03101'")
        assert len(row) == 1
        return float(row["share_all_0_5"].iloc[0]), float(row["share_all_10_20"].iloc[0])

    plain, corrected = synthetic_runs
    assert shares(plain) == pytest.approx((0.5, 0.5))
    assert shares(corrected) == pytest.approx((2 / 3, 1 / 3))


def test_corrected_header_names_the_factor_file(synthetic_runs, synthetic_raw):
    plain, corrected = synthetic_runs
    factor_file = synthetic_raw[1]
    digest = hashlib.sha256(factor_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    for name in TABLES:
        for out, factors_named in ((plain, False), (corrected, True)):
            header = [line for line in (out / name).read_text(encoding="utf-8").splitlines()
                      if line.startswith("#")]
            text = "\n".join(header)
            assert (factor_file.name in text) is factors_named, (name, out.name)
            assert ("SHA256" in text) is factors_named, (name, out.name)
            if factors_named:
                assert digest in text, name

    # the plain-weight sentence must not stay in the header of corrected numbers
    for name in TABLES[:3]:
        for out, factors_named in ((plain, False), (corrected, True)):
            weight = [line for line in (out / name).read_text(encoding="utf-8").splitlines()
                      if line.startswith("# Weight:")]
            assert len(weight) == 1 and ("school factor" in weight[0]) is factors_named, (name, out.name)


def test_missing_factor_file_stops_before_any_table_is_written(synthetic_raw, tmp_path):
    with pytest.raises(FileNotFoundError, match="factor file missing"):
        _run(synthetic_raw[0], tmp_path / "out", "--school-weight-factors", str(tmp_path / "absent.csv"))
    assert not (tmp_path / "out").exists()
