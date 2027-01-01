"""The archive of the 2025 control run gives its verdict again, and damaged evidence gives none (ADR-0314)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RUN = Path(__file__).resolve().parents[1] / "docs/runs/artifacts/popsim-2025-home-100pct-2027-01-01"


@pytest.fixture
def archive(tmp_path):
    folder = tmp_path / "run"
    shutil.copytree(RUN, folder)
    (folder / "verdict.json").unlink()
    return folder


def _judge(folder):
    return subprocess.run([sys.executable, str(folder / "judge.py"), str(folder)], capture_output=True, text=True, encoding="utf-8")


def _change(path, edit):
    content = json.loads(path.read_text(encoding="utf-8"))
    edit(content)
    path.write_text(json.dumps(content), encoding="utf-8")


def test_the_archive_gives_the_recorded_verdict(archive):
    found = _judge(archive)
    assert found.returncode == 0, found.stderr
    verdict = json.loads((archive / "verdict.json").read_text(encoding="utf-8"))
    assert verdict == json.loads((RUN / "verdict.json").read_text(encoding="utf-8"))
    assert verdict["passed"] and {row[0] for row in verdict["rows"]} == set(range(1, 9))


@pytest.mark.parametrize("damage, complaint", [
    ("limit", "limits changed"), ("rules", "not the rules"), ("reviewed cells", "not the reviewed cells"), ("series", "not complete"),
    ("number", "not complete"), ("count", "rule 3 are not complete"), ("counts", "rule 3 are not complete")])
def test_damaged_evidence_gives_no_verdict(archive, damage, complaint):
    if damage == "limit":
        _change(archive / "limits.json", lambda d: d.update(rule_6=9.0))
    elif damage == "rules":
        (archive / "rules.yml").write_text("other rules", encoding="utf-8")
    elif damage == "reviewed cells":
        with (archive / "reviewed_cells.csv").open("a", encoding="utf-8") as stream:
            stream.write("another,cell\n")
    elif damage == "series":
        _change(archive / "metrics-2025.json", lambda d: d["county_wape"]["03157"].pop("student_work_leg"))
    elif damage == "count":
        _change(archive / "metrics-2025.json", lambda d: d["households_in_another_municipality"].pop("home_points_more_than_100_m_outside"))
    elif damage == "counts":
        for year in (2022, 2025):
            _change(archive / f"metrics-{year}.json", lambda d: d.update(persons_lost_or_doubled={}))
    else:
        _change(archive / "metrics-2025.json", lambda d: d["county_wape"]["03157"].update(student_work_leg=float("nan")))
    found = _judge(archive)
    assert found.returncode != 0 and complaint in found.stderr
    assert not (archive / "verdict.json").exists()


def test_a_missed_rule_fails_the_verdict(archive):
    _change(archive / "metrics-2025.json", lambda d: d.update(replacement_solutions=1))
    found = _judge(archive)
    assert found.returncode == 1 and "at least one rule fails" in found.stdout
    assert not json.loads((archive / "verdict.json").read_text(encoding="utf-8"))["passed"]
