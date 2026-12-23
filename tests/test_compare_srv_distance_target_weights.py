"""Comparison of the SrV distance targets under plain and school-corrected weights (#357, Task 2).

Covers ``scripts/compare_srv_distance_target_weights.py``. Each test writes two small synthetic
target folders with hand-picked shrunk shares, so the expected EMD and band movement are
computed by hand. The real local-only SrV tables are compared by the script's own run, not here.
"""
import argparse
import importlib.util
import math
import sys
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.calibration import srv_distance_targets as T
from braunschweig.calibration import srv_weight_options as weights

REPO = Path(__file__).resolve().parents[1]
SCOPES = ("all", "inter", "intra")


def _load():
    name = "compare_srv_distance_target_weights"
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_arm(folder, shrunk, n_persons=100, noise=0.02, corrected=False, education_empty=None):
    """Write the four target tables of one arm; the commute ZGB row carries ``shrunk``.

    ``education_empty`` empties the education row as the extractor does: "withheld" every value, "shrunk" the shrunk shares.

    ``corrected`` adds the provenance lines the extractor writes under the school-corrected weight."""
    folder.mkdir(parents=True, exist_ok=True)
    labels = T.WORK_BAND_LABELS
    row = {"level_geo": "zgb", "code": "zgb", "source": "srv", "n_persons": n_persons,
           "n_persons_inter": n_persons, "n_persons_intra": n_persons,
           "mean_km": 10.0, "median_km": 8.0, "share_intra": 0.0}
    for s in SCOPES:
        row.update({f"share_{s}_{lbl}": v for lbl, v in zip(labels, shrunk)})
        row.update({f"share_{s}_shrunk_{lbl}": v for lbl, v in zip(labels, shrunk)})
        row[f"emd_noise_95_{s}"] = noise
    (folder / T.COMMUTE_TABLE).write_text(
        "\n".join([",".join(row), ",".join(str(row[k]) for k in row)]) + "\n", encoding="utf-8")

    edu_labels = T.EDUCATION_BAND_LABELS
    uniform = [1.0 / len(edu_labels)] * len(edu_labels)
    edu = {"level_geo": "zgb", "code": "zgb", "source": "srv", "education_level": "university",
           "comparable": True, "n_persons": n_persons, "mean_km": 5.0, "median_km": 4.0,
           "emd_noise_95": noise}
    edu.update({f"share_{lbl}": v for lbl, v in zip(edu_labels, uniform)})
    edu.update({f"share_shrunk_{lbl}": v for lbl, v in zip(edu_labels, uniform)})
    prefixes = {None: (), "shrunk": ("share_shrunk_",), "withheld": ("share_", "mean_km", "median_km", "emd_")}
    edu.update({key: "" for key in edu if key.startswith(prefixes[education_empty])})
    edu["values_withheld"], edu["shrunk_withheld"] = education_empty == "withheld", education_empty is not None
    (folder / T.EDUCATION_TABLE).write_text(
        "\n".join([",".join(edu), ",".join(str(edu[k]) for k in edu)]) + "\n", encoding="utf-8")

    sens = {"variant": "inter_zgb", "level_geo": "zgb", "code": "zgb", "source": "srv",
            "n_persons": n_persons, "emd_noise_95": noise}
    sens.update({f"share_{lbl}": v for lbl, v in zip(labels, shrunk)})
    sens.update({f"share_shrunk_{lbl}": v for lbl, v in zip(labels, shrunk)})
    (folder / T.SENSITIVITY_TABLE).write_text(
        "\n".join([",".join(sens), ",".join(str(sens[k]) for k in sens)]) + "\n", encoding="utf-8")

    quant = "level_geo,code,source,n_persons,percentile,distance_km_euclid_raw,distance_km_euclid_shrunk\n"
    (folder / T.QUANTILE_TABLE).write_text(quant, encoding="utf-8")
    note = weights.provenance(argparse.Namespace(plain_weight=not corrected, school_weight_factors=weights.DEFAULT_FACTORS))
    for name in (T.COMMUTE_TABLE, T.EDUCATION_TABLE, T.SENSITIVITY_TABLE, T.QUANTILE_TABLE):
        text = (folder / name).read_text(encoding="utf-8")
        (folder / name).write_text("".join(f"{line}\n" for line in ["# Weight: ...", *note]) + text, encoding="utf-8")


@pytest.fixture(scope="module")
def compare():
    return _load()


def _commute_all_zgb(result):
    row = result[(result["table"] == "commute") & (result["scope_or_level"] == "all")
                 & (result["level_geo"] == "zgb")]
    assert len(row) == 1
    return row.iloc[0]


def test_compare_arms_measures_emd_and_largest_band_move(tmp_path, compare):
    plain, corrected = tmp_path / "plain", tmp_path / "corrected"
    _write_arm(plain, (0.5, 0.3, 0.2, 0, 0, 0, 0))
    _write_arm(corrected, (0.4, 0.4, 0.2, 0, 0, 0, 0), corrected=True)
    row = _commute_all_zgb(compare.compare_arms(plain, corrected))
    # Cumulative difference is 0.1 up to the first band and 0 afterwards: EMD = 0.1 / (7 - 1).
    assert row["emd_shrunk"] == pytest.approx(0.1 / 6)
    assert row["max_change_pp"] == pytest.approx(10.0)
    assert row["n_persons"] == 100


def test_compare_arms_rejects_arms_with_different_person_counts(tmp_path, compare):
    plain, corrected = tmp_path / "plain", tmp_path / "corrected"
    _write_arm(plain, (0.5, 0.3, 0.2, 0, 0, 0, 0), n_persons=100)
    _write_arm(corrected, (0.4, 0.4, 0.2, 0, 0, 0, 0), n_persons=90, corrected=True)
    with pytest.raises(ValueError, match="person counts differ between arms"):
        compare.compare_arms(plain, corrected)


def test_zero_noise_gives_an_empty_ratio_not_infinity(tmp_path, compare):
    plain, corrected = tmp_path / "plain", tmp_path / "corrected"
    _write_arm(plain, (0.5, 0.3, 0.2, 0, 0, 0, 0), noise=0.0)
    _write_arm(corrected, (0.4, 0.4, 0.2, 0, 0, 0, 0), noise=0.0, corrected=True)
    row = _commute_all_zgb(compare.compare_arms(plain, corrected))
    assert math.isnan(row["emd_shrunk_over_noise"])


def test_rows_below_ten_persons_are_withheld_and_rows_of_ten_are_published(tmp_path, compare):
    plain, corrected, out = tmp_path / "plain", tmp_path / "corrected", tmp_path / "out.csv"
    values = [c for c in compare.OUT_COLUMNS
              if c not in ("table", "scope_or_level", "level_geo", "code", "source", "n_persons")]
    for n_persons in (9, 10):
        _write_arm(plain, (0.5, 0.3, 0.2, 0, 0, 0, 0), n_persons=n_persons)
        _write_arm(corrected, (0.4, 0.4, 0.2, 0, 0, 0, 0), n_persons=n_persons, corrected=True)
        assert compare.main(["--plain-dir", str(plain), "--corrected-dir", str(corrected), "--out", str(out)]) == 0
        table = pd.read_csv(out, comment="#")
        assert (table["n_persons"] == n_persons).all() and len(table) == 5       # rows and counts stay
        assert (table["values_withheld"] == (n_persons == 9)).all()
        row = _commute_all_zgb(table)
        assert row[values].isna().all() if n_persons == 9 else row[values].notna().all()
        # The education means are left out at every size, everything else of a published education row stays.
        education = table[table["table"] == "education"]
        assert len(education) == 1 and education[compare.MEAN_COLUMNS].isna().all(axis=None)
        assert education["emd_shrunk"].notna().all() == (n_persons == 10)


@pytest.mark.parametrize("education_empty", ["withheld", "shrunk"])
def test_education_row_withheld_in_the_input_is_withheld_in_the_comparison(tmp_path, compare, education_empty):
    # 100 persons, so the script's own person rule would publish the row; the household rule of the input decides.
    plain, corrected, out = tmp_path / "plain", tmp_path / "corrected", tmp_path / "out.csv"
    _write_arm(plain, (0.5, 0.3, 0.2, 0, 0, 0, 0), education_empty=education_empty)
    _write_arm(corrected, (0.4, 0.4, 0.2, 0, 0, 0, 0), corrected=True, education_empty=education_empty)
    assert compare.main(["--plain-dir", str(plain), "--corrected-dir", str(corrected), "--out", str(out)]) == 0
    table = pd.read_csv(out, comment="#")
    values = [c for c in compare.OUT_COLUMNS if c not in compare.KEY_COLUMNS]
    education = table["table"] == "education"
    assert table["values_withheld"].tolist() == education.tolist()
    assert (table.loc[education, "n_persons"] == 100).all()
    assert table.loc[education, values].isna().all(axis=None)


@pytest.mark.parametrize("arms", ["plain twice", "corrected twice", "swapped"])
def test_folders_that_do_not_hold_the_arm_they_are_passed_as_raise(tmp_path, compare, arms):
    # The same folder twice would report that the weighting changes nothing.
    plain, corrected = tmp_path / "plain", tmp_path / "corrected"
    _write_arm(plain, (0.5, 0.3, 0.2, 0, 0, 0, 0))
    _write_arm(corrected, (0.4, 0.4, 0.2, 0, 0, 0, 0), corrected=True)
    pair = {"plain twice": (plain, plain), "corrected twice": (corrected, corrected), "swapped": (corrected, plain)}[arms]
    with pytest.raises(ValueError, match="school factor"):
        compare.compare_arms(*pair)
