"""The validation driver must read the directories the canonical overlays write."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
import yaml

from scripts.run_bs_validation import CANONICAL_RATES, LEGACY_FIXTURES, rate_layout

REPO = Path(__file__).resolve().parents[1]
OVERLAY = {1: "test_1pct.yml", 25: "test_25pct.yml", 100: "test_100pct.yml"}


@pytest.mark.parametrize("rate_pct", CANONICAL_RATES)
def test_layout_matches_the_canonical_overlay(rate_pct: int):
    overlay = yaml.safe_load(
        (REPO / "configs" / "overlays" / OVERLAY[rate_pct]).read_text(encoding="utf-8"))
    out_dir, cache_dir, prefix = rate_layout(rate_pct, REPO)

    assert out_dir == REPO / overlay["config"]["output_path"]
    assert cache_dir == REPO / overlay["working_directory"]
    assert prefix == overlay["config"]["output_prefix"]


@pytest.mark.parametrize("rate_pct, layout", [(1, "legacy"), (10, "auto"), (25, "legacy")])
def test_legacy_layout_matches_the_legacy_fixture(rate_pct: int, layout: str):
    """10 % has no overlay; --layout legacy reads a run of the legacy fixture (the analysis README recipe)."""
    fixture = yaml.safe_load(
        (REPO / "configs" / "fixtures" / LEGACY_FIXTURES[rate_pct]).read_text(encoding="utf-8"))
    out_dir, _, prefix = rate_layout(rate_pct, REPO, layout)

    assert out_dir == REPO / fixture["config"]["output_path"]
    assert prefix == fixture["config"]["output_prefix"]


def test_legacy_layout_refuses_a_rate_without_fixture():
    with pytest.raises(ValueError, match="no legacy fixture"):
        rate_layout(100, REPO, "legacy")


@pytest.mark.parametrize("rate_pct, layout, noted", [
    (100, "2025", True), (100, "auto", True), (25, "canonical", True), (10, "auto", False), (25, "legacy", False)])
def test_a_report_says_when_its_references_count_other_people(tmp_path, monkeypatch, rate_pct, layout, noted):
    """The references count all residents, the runs of the overlays residents of private households only (ADR-0312)."""
    from scripts import run_bs_validation
    from scripts.validate_bs_10pct import config

    for name in ("SAMPLING_RATE", "OUTPUT_DIR", "CACHE_DIR", "PREFIX", "REPORT_NOTE"):
        monkeypatch.setattr(config, name, getattr(config, name))  # restored after the test
    monkeypatch.setattr(run_bs_validation, "rate_layout", lambda *args: (tmp_path, tmp_path, "run_"))
    run_bs_validation._patch_config(rate_pct, layout)
    assert ("private households" in config.REPORT_NOTE) is noted


@pytest.mark.parametrize("note, status", [("Another population.", "not comparable"), ("", "fail")])
def test_the_total_is_not_judged_against_a_reference_that_counts_other_people(monkeypatch, note, status):
    """Without the residents of homes the total misses the tolerance by construction; that is no error of the run."""
    from scripts.validate_bs_10pct import config, diagnostics

    monkeypatch.setattr(config, "REPORT_NOTE", note)
    report_json = {"population": [{"ars5": "TOTAL", "deviation_pct": -2.14}], "mode_share": [],
                   "trip_summary": {"trips_per_person": 3.1, "mean_distance_km": 12.6}}
    guard = diagnostics.regression_guard_status(report_json, {"r2": 0.5}).set_index("kpi")
    assert guard.loc["population_total_pct", "status"] == status
    assert guard.loc["population_total_pct", "value"] == pytest.approx(2.14)
    assert guard.loc["trips_per_person_pct", "status"] == "ok" and guard.loc["od_top200_r2", "status"] == "fail"


@pytest.mark.parametrize("note", ["Another population.", ""])
def test_the_note_reaches_the_report_and_the_summary(tmp_path, monkeypatch, note):
    from scripts.validate_bs_10pct import bootstrap, report

    monkeypatch.setattr(report, "REPORT_NOTE", note)
    monkeypatch.setattr(report, "_build_json_payload", lambda **kwargs: {"od_fit": None})
    monkeypatch.setattr(report.diagnostics, "regression_guard_status", lambda *args: pd.DataFrame())
    monkeypatch.setattr(bootstrap, "run", dict)
    summary = json.loads(report.write_json_summary(tmp_path).read_text(encoding="utf-8"))
    assert summary.get("note", "") == note
    assert (note in report._note_html()) and bool(report._note_html()) is bool(note)


def test_annual_validation_cannot_read_the_census_run():
    overlay = yaml.safe_load((REPO / "configs/overlays/bs_2025.yml").read_text(encoding="utf-8"))
    annual = rate_layout(100, REPO, "2025")
    assert annual == (REPO / overlay["config"]["output_path"], REPO / overlay["working_directory"],
                      overlay["config"]["output_prefix"])
    assert all(a != b for a, b in zip(annual, rate_layout(100, REPO)))
    with pytest.raises(ValueError, match="rate 100"):
        rate_layout(25, REPO, "2025")


def test_canonical_layout_refuses_a_rate_without_overlay():
    with pytest.raises(ValueError, match="no canonical overlay"):
        rate_layout(10, REPO, "canonical")
