"""A new module or setting needs a record, a note or a package README (check R9-new-parts, ADR-0077).

Defects caught: a gap that slips through because a longer name, another file of the same name, a setting or a decision
record counts as naming the module, an old gap that blocks an unrelated branch, and a comparison that git could not
make and that passes as "nothing new".
"""
from __future__ import annotations

import subprocess

import pytest

from braunschweig.documentation import checks

MODULE, SETTING = "braunschweig/matsim/model.py", "braunschweig.matsim.model.time_limit_s"


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.org", *args],
                   cwd=repo, check=True, capture_output=True)


@pytest.fixture
def branch(tmp_path):
    """The branch changes one setting of main and adds a setting and a module that overrides an inherited one."""
    for folder in ("docs/registry/features", "docs/registry/stages", "docs/registry/data", "docs/runs",
                   "docs/decisions", "docs/codebase/notes", "docs/features", "configs", "matsim",
                   "braunschweig/home", "braunschweig/matsim"):
        (tmp_path / folder).mkdir(parents=True)
    for inherited in ("matsim/model.py", "braunschweig/home/model.py"):
        (tmp_path / inherited).write_text("", encoding="utf-8")
    config = tmp_path / checks.BASE_CONFIG
    config.write_text("config:\n  old_setting: 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "main")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    config.write_text(f"config:\n  old_setting: 2\n  {SETTING}: 30\n", encoding="utf-8")
    (tmp_path / MODULE).write_text("LIMIT = 30\n\n\ndef compute_limit():\n    enabled = True\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "branch")
    return tmp_path


def _new_parts(repo):
    found = checks.check_new_parts(checks.CheckContext(str(repo), use_dag_extraction=False))
    return {finding.record: finding.severity for finding in found}


@pytest.mark.parametrize("home, text, missing", [
    ("docs/codebase/notes/travel.md", "", {MODULE, SETTING}),
    ("docs/codebase/notes/travel.md", f"`{MODULE}` stops after `{SETTING}`.", set()),
    ("docs/codebase/notes/travel.md", f"[The model](../../../{MODULE}) stops after time_limit_s seconds.", set()),
    ("docs/registry/features/travel.yml", f"code_paths:\n- {MODULE}\nnotes: see model.time_limit_s", set()),
    ("docs/registry/features/travel.yml", "braunschweig.matsim.model.compute_limit reads .time_limit_s", set()),
    ("braunschweig/matsim/README.md", "`model.py` reads braunschweig.matsim.model.enabled and .time_limit_s.", set()),
    ("braunschweig/README.md", "`matsim/model.py` stops after `time_limit_s` seconds.", set()),
    # Longer names, a group of settings and a file of the same name elsewhere are other parts.
    ("docs/codebase/notes/travel.md", f"{MODULE}x, time_limit_s.maximum, braunschweig.matsim.model.*", {MODULE, SETTING}),
    ("docs/codebase/notes/travel.md", "braunschweig/ replaces matsim/model.py and adds time_limit_s.", {MODULE}),
    ("docs/codebase/notes/travel.md", "braunschweig/matsim/ uses the model.py of the homes and time_limit_s.", {MODULE}),
    # A setting starts with the name of its module, also one that only the code or another config knows.
    ("docs/codebase/notes/travel.md", f"The setting {SETTING}.", {MODULE}),
    ("docs/codebase/notes/travel.md", "braunschweig.matsim.model.enabled switches .time_limit_s on.", {MODULE}),
    # A decision record describes no part.
    ("docs/decisions/travel.md", f"{MODULE} {SETTING}", {MODULE, SETTING}),
])
def test_a_new_module_and_a_new_setting_need_a_record_or_a_note(branch, monkeypatch, home, text, missing):
    monkeypatch.setattr(checks.registries, "load_features", lambda root: [])
    monkeypatch.setattr(checks.adr_module, "load_adrs", lambda root: [])
    (branch / home).write_text(text, encoding="utf-8")
    assert {part for part, severity in _new_parts(branch).items() if severity == checks.FAIL} == missing


def test_new_parts_are_not_judged_without_main(branch):
    _git(branch, "update-ref", "-d", "refs/remotes/origin/main")
    assert set(_new_parts(branch).values()) == {checks.SKIP}


def test_new_parts_are_not_judged_when_git_cannot_compare(branch):
    (branch / ".git/index").write_bytes(b"broken")
    assert set(_new_parts(branch).values()) == {checks.SKIP}


def test_a_new_inherited_module_is_not_named_by_its_override():
    files = ["matsim/model.py", MODULE]
    assert checks._names_path("`matsim/model.py` and ../matsim/model.py", "matsim/model.py", files)
    assert not checks._names_path(f"`{MODULE}`", "matsim/model.py", files)
