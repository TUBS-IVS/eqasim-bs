"""Guards over the documentation checker (braunschweig.documentation.checks).

The decisive test runs the FULL deterministic check battery over the real
repository and requires zero FAIL findings -- a renamed test, a dead flag, an
unreachable 'active' claim, a stale generated view or an uncommitted 'committed'
reference breaks the suite instead of degrading silently (readiness-register
design generalized). WARN findings are the honest unproven states and must stay
reportable without failing.

DAG re-extraction (K4) is excluded here: it needs the full scientific stack and
minutes of configure() work; the committed-snapshot guards live in
test_documentation_dag.py and K4 runs in the CLI when synpp is available.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from braunschweig.documentation import checks, render

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def context():
    return checks.CheckContext(REPO_ROOT, use_dag_extraction=False)


@pytest.fixture(scope="module")
def findings(context):
    return checks.run_all_checks(context)


def test_no_fail_findings(findings):
    failures = [finding for finding in findings if finding.severity == checks.FAIL]
    details = "\n".join(str(finding) for finding in failures)
    assert not failures, f"documentation check FAILs:\n{details}"


@pytest.mark.parametrize("strict, severity", [(False, checks.WARN), (True, checks.FAIL)])
def test_a_stale_view_warns_on_a_branch_and_fails_in_strict_mode(context, monkeypatch, strict, severity):
    # ADR-0168: a branch keeps main's views, so staleness there is expected; main's workflow
    # checks with strict_views after its rebuild, where a stale view is a defect.
    monkeypatch.setattr(context, "strict_views", strict)
    monkeypatch.setattr(context, "read_repo_text", lambda path: "stale\n")
    stale = checks.check_generated_freshness(context)
    assert len(stale) == len(render.render_all(context))
    assert {finding.severity for finding in stale} == {severity}


def test_registry_counts_hold_the_migration_baseline(context):
    assert len(context.features) >= 69
    assert len(context.stages) >= 114
    assert len(context.datasets) >= 52
    assert len(context.adrs) >= 76
    assert len(context.manifests) >= 20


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


def test_canonical_production_config_resolves(context):
    values = context.config_values
    assert values, "the canonical production config must compose in the dev env"
    assert values.get("braunschweig.population.method") == "popsim_mid"
    assert values.get("mode_choice") is False, (
        "mode_choice flipped in the canonical config -- if intentional, this is a "
        "major model change: update the registries and the ADR record first")


def test_issue_255_state_is_encoded(context):
    """The readiness branch's core discovery stays encoded until issue #255 is
    resolved: the seven legacy enrichment features must not claim production."""
    seven = {"economic_status_bayes", "household_income_distribution",
             "pt_subscription_conditioned", "driving_licence_enrichment",
             "consistent_car_availability", "income_aware_cars",
             "reactivated_person_attributes"}
    for feature in context.features:
        if feature["feature"] in seven:
            assert feature["production"]["enabled"] is False
            assert feature["pipelines"]["popsim_mid"] != "active"


def test_render_is_deterministic(context):
    first = render.render_all(context)
    second = render.render_all(context)
    assert first == second
    assert set(first) == {"STATUS.md", "PIPELINE.md", "STAGES.md", "FEATURES.md",
                          "DATA.md", "LINEAGE.md", "DECISIONS.md", "RUNS.md"}
    for text in first.values():
        assert text.startswith("<!-- THIS FILE IS GENERATED.")


def _dataset(production="required", committed=False, entry=None):
    verification = {"verifier_entry": entry} if entry else {}
    return {"dataset": "synthetic", "requirements": {"production": production},
            "storage": {"committed": committed}, "verification": verification}


@pytest.mark.parametrize("record, expected", [
    (_dataset(), checks.FAIL),
    (_dataset(production="optional"), checks.OK),
    (_dataset(committed=True), checks.OK),
    (_dataset(entry="H1a"), checks.OK),
])
def test_verifier_entry_rule_fails_only_a_required_uncommitted_record_without_entry(record, expected):
    from types import SimpleNamespace
    result = checks.check_verifier_entries(SimpleNamespace(datasets=[record]))
    assert {finding.severity for finding in result} == {expected}
    if expected == checks.FAIL:
        assert result[0].record == "synthetic"
