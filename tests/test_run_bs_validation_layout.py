"""The validation driver must read the directories the canonical overlays write."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

from braunschweig.analysis.synpp_cache import production_aliases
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


PRIVATE = {"private_households": {"enabled": True, "report": {"private_residents": 1000.0}}}
ALL_RESIDENTS = {"private_households": {"enabled": False, "report": None}}
BEFORE_ADR_0312 = {"zgb_cell_filter": {}}


def _write_cache(folder: Path, behind: dict | None, others: list[dict]) -> None:
    """Cache of a run whose output was computed from the PopulationSim stage with the report ``behind``, and newer variants."""
    index = {}
    for age, report in enumerate([behind, *others]):
        if report is not None:
            name = f"braunschweig.popsim.stage__{age}"
            path = folder / f"{name}.cache" / "census_filtered_report.json"
            path.parent.mkdir()
            path.write_text(json.dumps(report), encoding="utf-8")
            os.utime(path, (1e9 + age, 1e9 + age))
            index[name] = {"updated": 1e9 + age, "dependencies": {}}
    if behind is not None:
        output = f"{production_aliases()['synthesis.output']}__x"  # production redirects the name of the stage
        (folder / f"{output}.p").touch()
        index["synthesis.population.sampled__x"] = {"updated": 1e9, "dependencies": {"braunschweig.popsim.stage__0": 1e9}}
        index[output] = {"updated": 1e9, "dependencies": {"synthesis.population.sampled__x": 1e9}}
    (folder / "pipeline.json").write_text(json.dumps(index), encoding="utf-8")


@pytest.mark.parametrize("rate_pct, layout, behind, others, note, private_residents", [
    (100, "auto", PRIVATE, [], "private households", 1000.0),
    (25, "canonical", PRIVATE, [ALL_RESIDENTS], "private households", 1000.0),  # the shared cache brings other variants
    (100, "auto", ALL_RESIDENTS, [PRIVATE], "", None),
    (100, "auto", BEFORE_ADR_0312, [PRIVATE], "", None),
    (1, "auto", None, [PRIVATE], "unknown", None),  # nothing says which report belongs to the output files
    (100, "2025", ALL_RESIDENTS, [], "31 December 2025", None),
    (10, "auto", PRIVATE, [], "", None), (25, "legacy", PRIVATE, [], "", None)])
def test_the_run_itself_says_whom_its_population_counts(
        tmp_path, monkeypatch, caplog, rate_pct, layout, behind, others, note, private_residents):
    """The references count all residents. An old run in the same folders must not get the note of today's settings."""
    from scripts import run_bs_validation
    from scripts.validate_bs_10pct import config

    for name in ("SAMPLING_RATE", "OUTPUT_DIR", "CACHE_DIR", "PREFIX", "REPORT_NOTE", "PRIVATE_RESIDENTS"):
        monkeypatch.setattr(config, name, getattr(config, name))  # restored after the test
    monkeypatch.setattr(run_bs_validation, "rate_layout", lambda *args: (tmp_path, tmp_path, "run_"))
    _write_cache(tmp_path, behind, others)
    with caplog.at_level("INFO", logger="run_bs_validation"):
        run_bs_validation._patch_config(rate_pct, layout)
    assert note in config.REPORT_NOTE and bool(config.REPORT_NOTE) is bool(note)
    assert config.PRIVATE_RESIDENTS == private_residents
    if private_residents:  # the reference can be traced
        assert "1,000" in caplog.text and "braunschweig.popsim.stage__0.cache" in caplog.text


@pytest.mark.parametrize("damage, reason", [
    ("pipeline.json", "pipeline.json"), ("braunschweig.popsim.stage__0.cache/census_filtered_report.json", "census_filtered_report.json")])
def test_an_incomplete_cache_leaves_the_population_unknown(tmp_path, caplog, damage, reason):
    from scripts.run_bs_validation import REPORT_NOTES, population_basis

    _write_cache(tmp_path, PRIVATE, [ALL_RESIDENTS])
    (tmp_path / damage).unlink()
    assert population_basis(100, "auto", tmp_path) == (REPORT_NOTES["unknown"], None)
    assert reason in caplog.text


WHOLE_RUN = """
import sys
from pathlib import Path
import pandas as pd
from scripts import run_bs_validation as run

folder, set_folders = Path(sys.argv[1]), run._patch_config
run.rate_layout = lambda *args: (folder, folder, "run_")

def set_folders_then_replace_the_slow_parts(rate, layout):
    out = set_folders(rate, layout)
    from scripts.validate_bs_10pct import bootstrap, plots, report
    plots.render_all = lambda out_dir: {}
    report.build_report = lambda plot_files, out_dir: out_dir / "report.html"
    report._build_json_payload = lambda **kwargs: {"od_fit": None}
    report.diagnostics.regression_guard_status = lambda *args: pd.DataFrame()
    bootstrap.run = dict
    return out

run._patch_config = set_folders_then_replace_the_slow_parts
sys.argv = ["run_bs_validation", "--rate", "100"]
raise SystemExit(run.main())
"""


def test_a_whole_run_ends_with_the_summary(tmp_path):
    """From the command line to report.json, in a process of its own, because the report modules keep the first folders."""
    _write_cache(tmp_path, PRIVATE, [ALL_RESIDENTS])
    done = subprocess.run([sys.executable, "-c", WHOLE_RUN, str(tmp_path)], cwd=REPO, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    summary = json.loads((tmp_path / "validation" / "report.json").read_text(encoding="utf-8"))
    assert summary["private_residents"] == 1000.0 and "private households" in summary["note"]


@pytest.mark.parametrize("note, private_residents, persons, status, value", [
    ("", None, 978.6, "fail", 2.14),  # all residents, against the official table
    ("Private households.", 980.0, 978.6, "ok", 0.14),
    ("Private households.", 980.0, 862.4, "fail", 12.0),  # a real loss of persons
    ("Another year.", None, 978.6, "not comparable", 2.14)])
def test_the_total_is_judged_against_the_people_the_run_counts(monkeypatch, note, private_residents, persons, status, value):
    """Without the residents of homes the total misses the official one by construction, which once hid every other loss."""
    from scripts.validate_bs_10pct import config, diagnostics

    monkeypatch.setattr(config, "REPORT_NOTE", note)
    monkeypatch.setattr(config, "PRIVATE_RESIDENTS", private_residents)
    report_json = {"population": [{"ars5": "TOTAL", "deviation_pct": (persons / 1000 - 1) * 100, "synth_expanded": persons}],
                   "mode_share": [], "trip_summary": {"trips_per_person": 3.1, "mean_distance_km": 12.6}}
    guard = diagnostics.regression_guard_status(report_json, {"r2": 0.5}).set_index("kpi")
    assert guard.loc["population_total_pct", "status"] == status
    assert guard.loc["population_total_pct", "value"] == pytest.approx(value, abs=0.005)
    assert guard.loc["trips_per_person_pct", "status"] == "ok" and guard.loc["od_top200_r2", "status"] == "fail"


@pytest.mark.parametrize("private_residents, shown, badge", [(None, "-2.1 %", "warn"), (980.0, "-0.1 %", "ok")])
def test_the_card_at_the_top_uses_the_same_reference_as_the_guard(monkeypatch, private_residents, shown, badge):
    from scripts.validate_bs_10pct import config, report

    monkeypatch.setattr(config, "PRIVATE_RESIDENTS", private_residents)
    card = report._population_card({"deviation_pct": -2.14, "synth_expanded": 978.6})
    assert f'<span class="badge {badge}">{shown}</span>' in card


@pytest.mark.parametrize("note, private_residents", [("Another population.", None), ("Private households.", 980.0), ("", None)])
def test_the_note_and_the_reference_reach_the_report_and_the_summary(tmp_path, monkeypatch, note, private_residents):
    from scripts.validate_bs_10pct import bootstrap, report

    monkeypatch.setattr(report, "REPORT_NOTE", note)
    monkeypatch.setattr(report, "PRIVATE_RESIDENTS", private_residents)
    monkeypatch.setattr(report, "_build_json_payload", lambda **kwargs: {"od_fit": None})
    monkeypatch.setattr(report.diagnostics, "regression_guard_status", lambda *args: pd.DataFrame())
    monkeypatch.setattr(bootstrap, "run", dict)
    summary = json.loads(report.write_json_summary(tmp_path).read_text(encoding="utf-8"))
    assert summary.get("note", "") == note and summary.get("private_residents") == private_residents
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
