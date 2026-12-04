"""The first-departure reference with the school-corrected SrV weight (issue #709, shift days, task 6).

Covers ``scripts/extract_srv_departure_times.py`` (flags ``--school-weight-factors`` and
``--plain-weight``) and ``scripts/compare_srv_departure_time_references.py``.

Two persons of one district and age band, one with a university entrance qualification and
factor 2, one without and factor 1, each with one first trip of weight 5, run through the real
``main()`` on a tiny raw directory: the plain run weights the two trips alike, the corrected run
2 : 1. The reference as it was before the correction is pinned in
``tests/fixtures/srv2023_departure_time_reference_plain_weight.csv.gz`` (its data rows, taken from the
committed file before the corrected one replaced it); the data-gated test regenerates it from the raw
microdata with ``--plain-weight``. The raw SrV files are local-only, so that test skips in CI and in a
fresh worktree; ``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name another ``eqasim-data/data/braunschweig``
folder that holds them.
"""
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "srv2023_departure_time_reference_plain_weight.csv.gz"
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(REPO / "eqasim-data" / "data" / "braunschweig")))
RAW_SRV = DATA / "srv" / "srv2023_raw"
RAW_FILES = ("SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv")
TABLE = "srv2023_departure_time_reference.csv"
CSV = dict(sep=";", decimal=",", encoding="cp1252", index=False)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EXTRACT = _load("extract_srv_departure_times")
COMPARE = _load("compare_srv_departure_time_references")


def _data_rows(path) -> pd.DataFrame:
    return pd.read_csv(path, comment="#", dtype=str, keep_default_na=False, encoding="utf-8")


def _first_work_shares(path) -> dict:
    """bin -> share_derounded of the first work departures of segment employed (non-zero bins)."""
    table = pd.read_csv(path, comment="#")
    cell = table[(table["segment"] == "employed") & (table["purpose"] == "work") & (table["position"] == "first")]
    return cell[cell["share_derounded"] > 0].set_index("bin_15min")["share_derounded"].to_dict()


def _tiny_raw(raw):
    raw.mkdir()
    pd.DataFrame({
        "HHNR": [1, 1], "PNR": [1, 2], "V_ALTER": [35, 35], "V_ERW": [9, 9], "V_GESCHLECHT": [1, 2],
        "E_ANZ_WEGE": [2, 2], "E_ANZ_WEGE2": [2, 2], "GEWICHT_P_ZENSUS": [3.0, 3.0],
        "STICHTAG_WTAG": [2, 2], "GEWICHT_P_WERKTAG": [-6.0, -6.0], "V_SCHULAB": [3, 1],
    }).to_csv(raw / "SrV2023_Personen.csv", **CSV)
    # first departures 08:01 and 09:01, to the minute (a de-rounded offset of 0), bins 32 and 36; each
    # person then returns home (a later trip, which also gives the activity-duration table a leg)
    pd.DataFrame({
        "HHNR": [1, 1, 1, 1], "PNR": [1, 2, 1, 2], "WNR": [1, 1, 2, 2], "V_ZWECK": [1, 1, 19, 19],
        "E_START_ZWECK": [19, 19, 1, 1], "E_BEGINN": [481, 541, 1000, 1060],
        "E_ANKUNFT": [511, 571, 1030, 1090], "GEWICHT_W_ZENSUS": [5.0] * 4,
    }).to_csv(raw / "SrV2023_Wege.csv", **CSV)
    pd.DataFrame({"HHNR": [1], "AGS": ["03101015"]}).to_csv(raw / "SrV2023_Haushalte.csv", **CSV)
    factors = raw.parent / "factors.csv"
    pd.DataFrame({"kreis": ["03101"] * 2, "age_band": ["30_39"] * 2, "sex": ["m", "f"],
                  "school_class": ["with", "without"], "factor": [2.0, 1.0], "n_persons": [1, 1]}).to_csv(
        factors, index=False)
    return factors


def test_the_corrected_run_weights_the_trips_by_the_factor_and_the_plain_run_does_not(tmp_path):
    factors = _tiny_raw(tmp_path / "raw")
    common = ["--raw", str(tmp_path / "raw"), "--source-commit", "test"]
    assert EXTRACT.main(common + ["--plain-weight", "--out-dir", str(tmp_path / "plain")]) == 0
    assert EXTRACT.main(common + ["--school-weight-factors", str(factors), "--out-dir", str(tmp_path / "corrected")]) == 0
    assert _first_work_shares(tmp_path / "plain" / TABLE) == pytest.approx({32: 0.5, 36: 0.5})
    # trip weights 10 and 5: the man with the qualification counts double
    assert _first_work_shares(tmp_path / "corrected" / TABLE) == pytest.approx({32: 2 / 3, 36: 1 / 3})
    header = (tmp_path / "corrected" / TABLE).read_text(encoding="utf-8").split("\n# Rows")[0]
    assert "school-corrected" in header and "factors.csv" in header and str(tmp_path) not in header
    assert "school-corrected" not in (tmp_path / "plain" / TABLE).read_text(encoding="utf-8").split("\n# Rows")[0]


def test_both_weight_options_at_once_are_refused(tmp_path):
    factors = _tiny_raw(tmp_path / "raw")
    with pytest.raises(SystemExit):
        EXTRACT.main(["--raw", str(tmp_path / "raw"), "--out-dir", str(tmp_path / "out"), "--plain-weight",
                      "--school-weight-factors", str(factors)])


@pytest.mark.skipif(not all((RAW_SRV / name).is_file() for name in RAW_FILES),
                    reason="the SrV raw microdata is local-only (set EQASIM_BS_SHIFT_DAYS_DATA_DIR)")
def test_the_plain_weight_flag_reproduces_the_reference_as_it_was(tmp_path):
    assert EXTRACT.main(["--raw", str(RAW_SRV), "--out-dir", str(tmp_path), "--source-commit", "test",
                         "--plain-weight"]) == 0
    new = _data_rows(tmp_path / TABLE)
    pinned = pd.read_csv(FIXTURE, dtype=str, keep_default_na=False, encoding="utf-8")
    assert list(new.columns) == list(pinned.columns) and len(new) == len(pinned)
    for column in new.columns:
        is_float = pinned[column].str.fullmatch(r"-?\d+\.\d+(?:[eE][+-]?\d+)?|-?\d+[eE][+-]?\d+")
        if is_float.any():
            assert np.allclose(pd.to_numeric(new.loc[is_float, column]), pd.to_numeric(pinned.loc[is_float, column]),
                               rtol=1e-9, atol=1e-12, equal_nan=True), column
        assert new.loc[~is_float, column].equals(pinned.loc[~is_float, column]), column


def _cell(shares_by_bin, n=40):
    bins = np.arange(112)
    share = np.zeros(112)
    for b, value in shares_by_bin.items():
        share[b] = value
    return pd.DataFrame({"universe": "at_home_zero", "segment": "employed", "purpose": "work", "position": "first",
                         "bin_15min": bins, "share_derounded": share, "share_as_reported": share,
                         "n_unweighted": n})


def test_the_comparison_reports_the_three_shares_and_the_earth_movers_distance():
    # plain: half at 08:00, half at 09:00 (bins 32, 36); corrected: two thirds and one third.
    # Cumulative difference 1/6 on the four bins 32..35: 4 x 15 min x 1/6 = 10 min.
    plain, corrected = _cell({32: 0.5, 36: 0.5}), _cell({32: 2 / 3, 36: 1 / 3})
    row = COMPARE.compare_first_departures(plain, corrected).iloc[0]
    assert row["segment"] == "employed" and row["purpose"] == "work" and row["n_unweighted"] == 40
    assert row["share_before_0600_plain"] == row["share_before_0600_corrected"] == 0.0
    assert row["share_0600_to_0859_plain"] == pytest.approx(0.5)
    assert row["share_0600_to_0859_corrected"] == pytest.approx(2 / 3)
    assert row["share_from_1200_plain"] == row["share_from_1200_corrected"] == 0.0
    assert row["emd_minutes"] == pytest.approx(10.0)
    # a distribution moved from 05:45 (bin 23) to 12:00 (bin 48) is 25 bins = 375 min away and changes the
    # shares at both borders; an empty cell stays empty (NaN) in the comparison
    far = COMPARE.compare_first_departures(_cell({23: 1.0}), _cell({48: 1.0})).iloc[0]
    assert (far["share_before_0600_plain"], far["share_before_0600_corrected"]) == (1.0, 0.0)
    assert (far["share_from_1200_plain"], far["share_from_1200_corrected"]) == (0.0, 1.0)
    assert far["emd_minutes"] == pytest.approx(375.0)
    empty = _cell({}, n=0).assign(share_derounded=np.nan, share_as_reported=np.nan)
    assert np.isnan(COMPARE.compare_first_departures(empty, empty).iloc[0]["emd_minutes"])


def test_the_factor_table_hash_in_the_header_is_the_same_for_a_crlf_and_an_lf_copy(tmp_path):
    # git stores LF, a Windows checkout holds CRLF: one commit must give one header
    lines = ["kreis,age_band,sex,school_class,factor,n_persons", "03101,30_39,m,with,2.0,1"]
    lf, crlf = tmp_path / "lf" / "factors.csv", tmp_path / "crlf" / "factors.csv"
    lf.parent.mkdir()
    crlf.parent.mkdir()
    lf.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    crlf.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    assert EXTRACT._weight_header_lines(lf) == EXTRACT._weight_header_lines(crlf)
