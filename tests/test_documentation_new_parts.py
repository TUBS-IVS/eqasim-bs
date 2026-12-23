"""A new module or setting needs a record, a note or a package README (check R9-new-parts, ADR-0077).

Defects caught: a gap that slips through because a longer name or a decision record counts as naming the part, an
old gap that blocks an unrelated branch, and a missing origin/main that passes as "nothing new".
"""
from __future__ import annotations

import subprocess

import pytest

from braunschweig.documentation import checks


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.org", *args],
                   cwd=repo, check=True, capture_output=True)


@pytest.fixture
def branch(tmp_path):
    """A repository whose branch changes one setting of main and adds one setting and one module."""
    for folder in ("docs/registry/features", "docs/registry/stages", "docs/registry/data", "docs/runs",
                   "docs/decisions", "docs/codebase/notes", "docs/features", "configs", "braunschweig/travel"):
        (tmp_path / folder).mkdir(parents=True)
    config = tmp_path / checks.BASE_CONFIG
    config.write_text("config:\n  old_setting: 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "main")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    config.write_text("config:\n  old_setting: 2\n  braunschweig.travel.time_limit_s: 30\n", encoding="utf-8")
    (tmp_path / "braunschweig/travel/model.py").write_text("LIMIT = 30\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "branch")
    return tmp_path


def _new_parts(repo):
    found = checks.check_new_parts(checks.CheckContext(str(repo), use_dag_extraction=False))
    return {finding.record: finding.severity for finding in found}


@pytest.mark.parametrize("home, text, missing", [
    ("docs/codebase/notes/travel.md", "", {"braunschweig/travel/model.py", "braunschweig.travel.time_limit_s"}),
    ("docs/codebase/notes/travel.md", "`braunschweig/travel/model.py` stops after `braunschweig.travel.time_limit_s`.", set()),
    ("docs/registry/features/travel.yml", "code_paths:\n- braunschweig/travel/model.py\nnotes: see travel.time_limit_s", set()),
    ("braunschweig/travel/README.md", "`model.py` reads braunschweig.travel.enabled and .time_limit_s.", set()),
    ("braunschweig/README.md", "`travel/model.py` stops after `time_limit_s` seconds.", set()),
    # A longer name and a file of the same name elsewhere are other parts; a decision record describes no part.
    ("docs/codebase/notes/travel.md", "braunschweig/travel/model.pyx, braunschweig.travel.time_limit_s.maximum",
     {"braunschweig/travel/model.py", "braunschweig.travel.time_limit_s"}),
    ("docs/codebase/notes/travel.md", "braunschweig/travel/ uses braunschweig/home/model.py and time_limit_s.",
     {"braunschweig/travel/model.py"}),
    ("docs/decisions/travel.md", "braunschweig/travel/model.py braunschweig.travel.time_limit_s",
     {"braunschweig/travel/model.py", "braunschweig.travel.time_limit_s"}),
])
def test_a_new_module_and_a_new_setting_need_a_record_or_a_note(branch, monkeypatch, home, text, missing):
    monkeypatch.setattr(checks.registries, "load_features", lambda root: [])
    monkeypatch.setattr(checks.adr_module, "load_adrs", lambda root: [])
    (branch / home).write_text(text, encoding="utf-8")
    assert {part for part, severity in _new_parts(branch).items() if severity == checks.FAIL} == missing


def test_new_parts_are_not_judged_without_main(branch):
    _git(branch, "update-ref", "-d", "refs/remotes/origin/main")
    assert set(_new_parts(branch).values()) == {checks.SKIP}
