"""Synthetic B5 checks. No survey files or simulation runs."""

import csv
import json
from itertools import count

import pandas as pd
import pytest

from scripts import estimate_household_driver_preference as b5


def test_sweep_groups_equal_gaps_and_keeps_all_best_intervals():
    # Response -0.5 -> 0 -> 0.25 -> 0.5. The first jump is indivisible.
    fit = b5.fit_intervals(0.125, -0.5, [0.5, 0.25, 1, 0.25], [0.125] * 4)
    assert fit["t_max"] == 0.5
    assert fit["best_intervals"] == [
        dict(lower=0.25, lower_closed=False, upper=0.5, contrast=0),
        dict(lower=0.5, lower_closed=False, upper=1, contrast=0.25),
    ]
    assert fit["candidate_b"] == 0.375


@pytest.mark.parametrize(
    "target, reason",
    [
        (-0.75, "zero_best"),
        (-0.25, "zero_best"),  # equal error after the first jump
        (0, "unbounded"),
        (0.75, "unreachable"),
    ],
)
def test_zero_gap_keeps_zero_as_an_attainable_point(target, reason):
    fit = b5.fit_intervals(target, -0.5, [0, 0], [0.125, 0.125])
    assert fit["candidate_b"] == 0 and fit["reason"] == reason
    if target == -0.25:
        assert fit["best_intervals"] == [
            dict(lower=0, lower_closed=True, upper=0, contrast=-0.5),
            dict(lower=0, lower_closed=False, upper=None, contrast=0),
        ]


def _inputs(tmp_path):
    """Two L gaps, both and neither. Switching the first gives an exact match."""

    snapshot, observed = tmp_path / "c1.csv", tmp_path / "survey.csv"
    with snapshot.open("w", newline="") as s, observed.open("w", newline="") as o:
        c1, survey = csv.writer(s), csv.writer(o)
        c1.writerow("run_id household_id source_id stratum weight outcome threshold srv_covered".split())
        survey.writerow("source source_id stratum weight outcome".split())
        for fold in ("train", "selection", "test"):
            ids = (str(i) for i in count() if b5.mid_fold(str(i)) == fold)
            for outcome, gap, target, weight in [
                ("L", 0.25, "H", 2),
                ("L", 0.5, "L", 1),
                ("both", "", "both", 1),
                ("neither", "", "neither", 1),
            ]:
                for _ in range(40):
                    donor = next(ids)
                    c1.writerow(["run1", donor, donor, "A", weight, outcome, gap, 1])
                    survey.writerow(["mid", donor, "A", weight, target])
                    if fold == "test":
                        survey.writerow(["srv", donor, "A", 10 * weight, target])
    return snapshot, observed


def test_frozen_comparison_uses_all_days_and_scores_boundaries(tmp_path, capsys):
    snapshot, observed = _inputs(tmp_path)
    b5.main([str(snapshot), str(observed)])
    report = json.loads(capsys.readouterr().out)
    assert report["run_id"] == "run1"
    assert report["fit"]["candidate_b"] == 0.375
    assert report["release_b"] == 0  # offline diagnostics cannot authorize a rollout
    assert report["reason"] == "external_checks_required"
    for fold in ("train", "selection", "test", "srv"):
        result = report[fold]
        assert result["observed"]["contrast"] == pytest.approx(0.2)
        assert result["neutral"]["contrast"] == pytest.approx(-0.6)
        assert result["adjusted"]["shares"] == pytest.approx(
            {"H": 0.4, "L": 0.2, "both": 0.2, "neither": 0.2}
        )
        assert result["adjusted"]["tv"] == pytest.approx(0)
        assert result["adjusted"]["mean_loss_switched"] == pytest.approx(0.25)
        assert result["switchable_share"] == pytest.approx(0.6)
        assert result["switchable_households"] == 80
        assert result["switchable_n_eff"] == pytest.approx(72)
        assert result["gain_ci"][0] > 0
    assert report["test"]["lower"]["switched_share"] == 0
    assert report["test"]["upper"]["switched_share"] == pytest.approx(0.4)


def test_only_train_fits_and_only_common_strata_receive_synthetic_mass(tmp_path):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    obs = pd.read_csv(observed, dtype=str)
    # B has identical C1 mass to A but much more survey mass and no drivers.
    second = c1.assign(stratum="B", household_id="b" + c1.household_id, outcome="neither", threshold="")
    pd.concat([c1, second]).to_csv(snapshot, index=False)
    obs.loc[(obs.source == "srv") | (obs.source_id.map(b5.mid_fold) == "test"), "outcome"] = "L"
    extra = obs.assign(stratum="B", source_id="b" + obs.source_id, weight=100, outcome="neither")
    outside = obs.assign(stratum="outside", source_id="out" + obs.source_id, weight=1000)
    pd.concat([obs, extra, outside]).to_csv(observed, index=False)
    report = b5.estimate(snapshot, observed)
    assert report["train"]["observed"]["contrast"] == pytest.approx(0.1)
    assert report["train"]["observed_coverage"] < 0.1
    assert report["fit"]["candidate_b"] == 0.375
    assert report["test"]["gain_ci"][1] < 0
    assert report["reason"] == "test_no_gain" and report["release_b"] == 0


def test_clones_do_not_create_independent_support(tmp_path):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    mask = (c1.source_id.map(b5.mid_fold) == "train") & (c1.threshold != "")
    c1.loc[mask, "source_id"] = c1.loc[mask, "source_id"].iloc[0]
    c1.to_csv(snapshot, index=False)
    report = b5.estimate(snapshot, observed)
    assert report["train"]["c1_coverage"] == 0
    assert report["reason"] == "train_weak_support"
    assert report["release_b"] == 0


@pytest.mark.parametrize(
    "change, message",
    [
        ({"threshold": "-1"}, "threshold"),
        ({"threshold": "nan"}, "threshold"),
        ({"outcome": "both"}, "threshold"),
        ({"weight": "0"}, "weight"),
        ({"source_id": ""}, "source_id"),
        ({"run_id": "another"}, "run_id"),
    ],
)
def test_bad_frozen_rows_are_errors(tmp_path, change, message):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    for name, value in change.items():
        c1.loc[0, name] = value
    c1.to_csv(snapshot, index=False)
    with pytest.raises(ValueError, match=message):
        b5.estimate(snapshot, observed)


def test_csv_round_trip_preserves_strict_boundary(tmp_path):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    train = c1.source_id.map(b5.mid_fold) == "train"
    c1.loc[train & (c1.threshold == "0.25"), "threshold"] = "0.25000000000000006"
    c1.to_csv(snapshot, index=False)
    report = b5.estimate(snapshot, observed)
    assert report["test"]["lower"]["switched_share"] == pytest.approx(0.4)


def test_fixed_l_winners_cannot_close_a_gap(tmp_path):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    c1.assign(threshold="").to_csv(snapshot, index=False)
    report = b5.estimate(snapshot, observed)
    assert report["reason"] == "no_switches"
    assert report["fit"]["candidate_b"] == 0
    assert report["train"]["switchable_n_eff"] == 0
    assert report["test"]["adjusted"] == report["test"]["neutral"]


def test_srv_uses_only_covered_test_households_and_cannot_retune(tmp_path):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    # No switch below the candidate remains in covered test households.
    c1.loc[c1.threshold == "0.25", "srv_covered"] = "0"
    c1.to_csv(snapshot, index=False)
    report = b5.estimate(snapshot, observed)
    assert report["fit"]["candidate_b"] == 0.375
    assert report["srv"]["adjusted"]["switched_share"] == 0
    assert report["reason"] == "srv_no_gain"


def test_integer_thresholds_and_zero_ties_in_cli_report(tmp_path, capsys):
    snapshot, observed = _inputs(tmp_path)
    c1 = pd.read_csv(snapshot, dtype=str, keep_default_na=False)
    c1["threshold"] = (c1.threshold != "0.25").astype(int)
    c1.assign(outcome="L").to_csv(snapshot, index=False)
    b5.main([str(snapshot), str(observed)])
    result = json.loads(capsys.readouterr().out)
    assert result["fit"]["candidate_b"] == 0.5
    assert result["test"]["neutral"]["switched_share"] == 0
    assert result["test"]["adjusted"]["switched_share"] == pytest.approx(0.4)


def test_missing_transfer_sample_is_not_a_neutral_result(tmp_path):
    snapshot, observed = _inputs(tmp_path)
    survey = pd.read_csv(observed)
    survey[survey.source == "mid"].to_csv(observed, index=False)
    with pytest.raises(ValueError, match="srv"):
        b5.estimate(snapshot, observed)
