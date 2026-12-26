"""The merge gate decides which pull requests merge without a person (ADR-0237).

The defects these tests exist for: a change to the model, to a model input or to the gate itself
classed as automatic; a merge before the required checks passed or before the review has read the
commit; a merge although something could not be read; a merge of a commit other than the one
evaluated; and a workflow that runs code other than main's own with the gate's token.
"""
import ast
import json
import re
from pathlib import Path

import pytest
import yaml

from scripts import isolated_run
from scripts import merge_gate as gate

REPO = Path(__file__).resolve().parents[1]
REPOSITORY = "TUBS-IVS/eqasim-bs"
CONFIG = gate.load_config()
WORKFLOW = yaml.safe_load((REPO / ".github/workflows/merge-gate.yml").read_text(encoding="utf-8"))

FILLED_BODY = "## What & why\nx\n\n## Behaviour change?\nNone: report only.\n\n## Validation evidence\ny\n"
TEMPLATE_ONLY_BODY = "## Behaviour change?\n<!-- Is a flag involved? -->\n\n## Validation evidence\ny\n"
HEAD = "a" * 40
OLD_HEAD = "b" * 40


def _pull(body=FILLED_BODY, head_repository=REPOSITORY, base_ref="main", draft=False, labels=(), changed_files=1,
          mergeable=True):
    return {
        "number": 7, "state": "open", "merged": False, "title": "A title", "body": body, "draft": draft,
        "user": {"login": "a-maintainer"},
        "labels": [{"name": name} for name in labels], "changed_files": changed_files, "mergeable": mergeable,
        "head": {"sha": HEAD, "repo": {"full_name": head_repository} if head_repository else None},
        "base": {"ref": base_ref, "repo": {"full_name": REPOSITORY, "default_branch": "main"}},
    }


# --- class ------------------------------------------------------------------------------------

def test_documentation_test_code_and_post_simulation_analysis_are_automatic_and_code_needs_a_review_round():
    paths = ["docs/runs/some-run.yml", "docs/decisions/ADR-0001-x.md", "tests/test_x.py", "tests/sub/test_y.py",
             "braunschweig/analysis/report.py", "braunschweig/indicators/catalogue.yml",
             "braunschweig/emissions/events/stage.py"]
    assert gate.manual_reasons(_pull(), paths, CONFIG) == []
    # Only a documentation change may merge on a review run that did not read it.
    assert all(gate._matches_any(path, CONFIG["review_required_paths"])
               for path in paths if not path.startswith("docs/"))


@pytest.mark.parametrize("path", [
    # the model before and in the simulation
    "braunschweig/popsim/stage/__init__.py", "braunschweig/matsim/scenario/network.py",
    "synthesis/population/trips.py", "matsim/runtime/eqasim.py", "data/hts/mid/cleaned.py",
    "eqasim_common/pipeline.py", "configs/base_bs.yml", "configs/overlays/test_100pct.yml",
    # model inputs kept under docs/
    "docs/data/vrb-dated-price-inputs.json",
    # the backbone and the gate itself
    ".github/workflows/tests.yml", ".github/workflows/merge-gate.yml", ".github/merge-gate.yml",
    ".github/claude-review.yml", "scripts/merge_gate.py", "scripts/run_tests.py", "scripts/run_synpp.py",
    "CLAUDE.md", ".claude/rules/tests.md", "environment.yml", "environments/conda-lock.yml", "pytest.ini",
    # exceptions inside the automatic paths, also nested and in another case
    "docs/generated/STATUS.md", "tests/conftest.py", "tests/sub/conftest.py", "tests/Conftest.py",
    "tests/baselines/some_table.csv",
    # compiled code that Python would load in place of a source file
    "braunschweig/analysis/__pycache__/report.cpython-312.pyc", "braunschweig/emissions/table_keys.SO",
    # under tests/ only code is automatic: pinned outputs, data and a configuration that can switch tests off
    "tests/fixtures/fleet_v1_golden.parquet", "tests/data/popsim_input_consistency/README.md", "tests/pytest.ini",
    # the public setup contract
    "README.md",
])
def test_one_file_outside_the_automatic_class_makes_the_pull_request_manual(path):
    reasons = gate.manual_reasons(_pull(), ["docs/runs/some-run.yml", "tests/test_x.py", path], CONFIG)
    assert len(reasons) == 1 and f"`{path}`" in reasons[0]


@pytest.mark.parametrize("pull, expected", [
    (_pull(head_repository="someone/eqasim-bs"), "fork"),
    (_pull(head_repository=None), "fork"),  # the fork was deleted
    (_pull(base_ref="release"), "default branch"),
    (_pull(draft=True), "draft"),
    (_pull(labels=("area:tooling", CONFIG["manual_label"])), "label"),
    (_pull(body=TEMPLATE_ONLY_BODY), "Behaviour change?"),
    (_pull(body=None), "Behaviour change?"),
])
def test_a_pull_request_that_is_not_plainly_ours_and_described_is_manual(pull, expected):
    reasons = gate.manual_reasons(pull, ["tests/test_x.py"], CONFIG)
    assert len(reasons) == 1 and expected in reasons[0]


def test_a_pull_request_without_changed_files_is_manual():
    assert gate.manual_reasons(_pull(), [], CONFIG) == ["it changes no file"]


@pytest.mark.parametrize("pattern, path, expected", [
    ("docs/**", "docs/a/b/c.md", True),
    ("docs/**", "docsx/a.md", False),
    ("docs/**", "x/docs/a.md", False),  # anchored at the start
    ("tests/*.py", "tests/test_x.py", True),
    ("tests/*.py", "tests/sub/test_x.py", False),  # "*" stays within one segment
    ("tests/conftest.py", "tests/conftest_py", False),  # "." is literal
    ("a/?.txt", "a/b.txt", True),
    ("a/?.txt", "a//.txt", False),
])
def test_a_glob_is_anchored_and_its_single_star_stays_within_one_segment(pattern, path, expected):
    assert gate.path_matches(path, pattern) is expected


# --- files of the post-simulation packages that other code depends on ----------------------------

def _tree(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return [name for name in files if name.endswith(".py")]


def test_what_other_code_depends_on_is_found_through_every_kind_of_reference(tmp_path):
    python_files = _tree(tmp_path, {
        "pkg/__init__.py": "",
        "pkg/post/__init__.py": "",
        "pkg/post/direct.py": "from . import helper\n",
        "pkg/post/helper.py": "from .deep import leaf\n",
        "pkg/post/deep/__init__.py": "",
        "pkg/post/deep/leaf.py": "",
        "pkg/post/deep/table.csv": "a,b\n",
        "pkg/post/named.py": "",
        "pkg/post/entry.py": "",
        "pkg/post/by_path.py": "",
        "pkg/post/command.py": "",
        "pkg/post/chained.py": "",
        "pkg/post/plugins/__init__.py": "",
        "pkg/post/plugins/one.py": "",
        "pkg/post/bare/only.py": "",
        "pkg/post/alone.py": "import pkg.post.unused\n",
        "pkg/post/unused.py": "",
        "pkg/post/mentioned.py": "",
        "pkg/post/reports/summary.csv": "a,b\n",
        "pkg/model/stage.py": (
            "import importlib\nimport pkg\nimport pkg.post.bare.only\nfrom pkg.post import direct\n"
            "STAGE = 'pkg.post.named'\nENTRY = 'pkg.post.entry:Thing'\nFILE = 'pkg/post/by_path.py'\n"
            "COMMAND = 'python -m pkg.post.command --flag'\nHELP = 'See pkg.post.mentioned for the method.'\n"
            "def run(name):\n    pkg.post.chained.main()\n    importlib.import_module(f'pkg.post.plugins.{name}')\n"),
        "pkg/model/other.py": "import os\n",
        "tests/test_unused.py": "from pkg.post import unused\n",
    })
    use = gate.externally_used(tmp_path, python_files, ["pkg/post"], ["tests"])
    assert use.files == {
        "pkg/post/__init__.py", "pkg/post/direct.py", "pkg/post/helper.py", "pkg/post/deep/__init__.py",
        "pkg/post/deep/leaf.py", "pkg/post/named.py", "pkg/post/entry.py", "pkg/post/by_path.py",
        "pkg/post/command.py", "pkg/post/chained.py", "pkg/post/plugins/__init__.py", "pkg/post/plugins/one.py",
        "pkg/post/bare/only.py"}
    covered = {path: use.covers(path) for path in [
        "pkg/post/direct/__init__.py",       # a new package that would be imported in place of direct.py
        "pkg/post/direct/__init__.pyc",      # the same without a source file
        "pkg/post/deep/table.csv",           # a table beside a used module
        "pkg/post/plugins/two.py",           # a new module of a package that is completed at run time
        "pkg/post/Direct.py",                # direct.py itself where the file system ignores case
        "pkg/post/bare/__init__.py",         # would run on the import of bare/only.py; no such file yet
        "pkg/post/unused.py", "pkg/post/mentioned.py", "pkg/post/new_report.py", "pkg/post/reports/summary.csv"]}
    assert covered == {
        "pkg/post/direct/__init__.py": True, "pkg/post/direct/__init__.pyc": True, "pkg/post/deep/table.csv": True,
        "pkg/post/plugins/two.py": True, "pkg/post/Direct.py": True, "pkg/post/bare/__init__.py": True,
        "pkg/post/unused.py": False, "pkg/post/mentioned.py": False, "pkg/post/new_report.py": False,
        "pkg/post/reports/summary.csv": False}


def test_a_misnamed_package_or_an_empty_search_fails_instead_of_switching_the_guard_off(tmp_path):
    python_files = _tree(tmp_path, {"pkg/post/x.py": "", "pkg/model/stage.py": "import pkg.post.x\n"})
    with pytest.raises(ValueError, match="'pkg/pots' is no directory"):
        gate.externally_used(tmp_path, python_files, ["pkg/pots"], [])
    with pytest.raises(ValueError, match="no Python file outside"):
        gate.externally_used(tmp_path, python_files, ["pkg/post"], ["pkg"])


@pytest.fixture(scope="module")
def external():
    """Parses the repository's own Python files once (about five seconds): the premise below is
    about the real import graph, which no synthetic tree can stand in for."""
    return gate.externally_used(REPO, gate.tracked_python_files(REPO), CONFIG["import_guarded_packages"],
                                CONFIG["import_guard_ignored_roots"])


#: The files under scripts/ that a production launch executes, not a tool whose output a person
#: commits: the isolated launcher and every script it runs (its gate step and the synpp launcher,
#: which scripts/run_pipeline.sh runs after the same input check).
PIPELINE_RUNNERS = ("scripts/isolated_run.py", isolated_run.LAUNCHER_SCRIPT, isolated_run.EXPLAIN_SCRIPT,
                    isolated_run.INPUTS_SCRIPT)


def test_pipeline_runners_under_ignored_scripts_depend_on_no_post_simulation_file():
    """scripts/ is an ignored root of the import guard because a tool there reaches the model only
    through output a person commits to a manual path (ADR-0237, amendment 2026-12-14). The runners
    are the exception: they execute the pipeline. An import of a post-simulation file there would
    make that file model code the guard no longer sees."""
    assert "scripts" in CONFIG["import_guard_ignored_roots"]
    guarded = tuple(package + "/" for package in CONFIG["import_guarded_packages"])
    python_files = [path for path in gate.tracked_python_files(REPO)
                    if path.startswith(guarded) or path in PIPELINE_RUNNERS]
    assert all((REPO / runner).is_file() for runner in PIPELINE_RUNNERS)
    # The runner list is closed only while no runner imports a helper module under scripts/.
    helpers = sorted(f"{runner}: {name}" for runner in PIPELINE_RUNNERS
                     for node in ast.walk(ast.parse((REPO / runner).read_text(encoding="utf-8")))
                     for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                                  else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                     if name == "scripts" or name.startswith("scripts."))
    assert not helpers, f"a pipeline runner imports a scripts/ module; add it to PIPELINE_RUNNERS: {helpers}"
    use = gate.externally_used(REPO, python_files, CONFIG["import_guarded_packages"], [])
    assert (use.files, use.names, use.dynamic_packages) == (frozenset(), frozenset(), frozenset())


def test_post_simulation_files_that_model_code_depends_on_are_manual(external):
    """The premise of the automatic class is that these packages only read a finished run. Where
    a model stage imports one of their files, that file is model code (found in review: the
    emissions table keys read by the HBEFA input stage, the spatial constants of the analysis)."""
    assert {"braunschweig/emissions/hbefa_tables.py", "braunschweig/emissions/table_keys.py",
            "braunschweig/analysis/spatial.py", "braunschweig/analysis/json_output.py"} <= external.files
    assert all(gate._matches_any(path, CONFIG["automatic_paths"]) for path in external.files)
    for path in ("braunschweig/emissions/table_keys.py",            # the file itself
                 "braunschweig/emissions/table_keys/__init__.py",   # a package that would replace it
                 "braunschweig/emissions/vehicle_type_rules.csv",   # a table beside it
                 "braunschweig/analysis/__init__.py"):              # would run on every import below it
        reasons = gate.manual_reasons(_pull(), [path, "tests/test_x.py"], CONFIG, external)
        assert len(reasons) == 1 and "depends on" in reasons[0] and f"`{path}`" in reasons[0]
    assert gate.manual_reasons(_pull(), ["braunschweig/analysis/a_new_report.py"], CONFIG, external) == []


#: Paths under docs/ that code outside the automatic packages names without reading a model input
#: from them: a registry record named in an error message, a layout document and a maintenance note
#: named in a hint (the latter by the input check a launch runs), and the output folder of a
#: test-design tool.
DOCS_MENTIONS_THAT_ARE_NO_MODEL_INPUT = ("docs/registry/data/", "docs/population/DATA_LAYOUT.md", "docs/testing",
                                         "docs/codebase/notes/ci-data-availability-checks.md")
#: Top-level directories whose code the pipeline does not execute: tools a person runs, tests,
#: documentation. The exception are the PIPELINE_RUNNERS under scripts/, which the scan reads.
NOT_PIPELINE_CODE = ("scripts", "tests", "docs")


def test_model_code_reads_nothing_under_docs_that_could_merge_automatically():
    """`docs/**` is automatic, so a file there that the model reads must be a manual path."""
    excluded = ("braunschweig/documentation/",) + tuple(package + "/" for package in CONFIG["import_guarded_packages"])
    found = set()
    for path in gate.tracked_python_files(REPO):
        pipeline_code = path.split("/")[0] not in NOT_PIPELINE_CODE or path in PIPELINE_RUNNERS
        if pipeline_code and not path.startswith(excluded):
            found.update(re.findall(r"[\"'](docs/[^\"'\s{}]+)", (REPO / path).read_text(encoding="utf-8")))
    unexplained = sorted(literal for literal in found
                         if not gate._matches_any(literal, CONFIG["manual_paths"])
                         and not literal.startswith(DOCS_MENTIONS_THAT_ARE_NO_MODEL_INPUT))
    assert "docs/data/vrb-dated-price-inputs.json" in found, "the scan no longer sees the known fare input"
    assert not unexplained, (f"model code names {unexplained} under docs/: add the path to manual_paths in "
                             ".github/merge-gate.yml, or review it into DOCS_MENTIONS_THAT_ARE_NO_MODEL_INPUT.")


def test_no_configuration_puts_a_post_simulation_module_in_the_place_of_a_model_stage():
    """The import guard reads Python only. A config alias that maps a pipeline stage to a module
    of the automatic packages would make that module model code without the guard seeing it."""
    prefixes = tuple(package.replace("/", ".") for package in CONFIG["import_guarded_packages"])
    configs = sorted((REPO / "configs").rglob("*.yml"))
    aliased = {f"{path.relative_to(REPO).as_posix()}: {stage} -> {target}"
               for path in configs
               for stage, target in ((yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("aliases") or {}).items()
               if str(target).startswith(prefixes)}
    assert any("aliases:" in path.read_text(encoding="utf-8") for path in configs), "the scan no longer sees an alias"
    assert not aliased, (f"{sorted(aliased)}: a change to that module would merge without a person. Move the "
                         "module out of the automatic packages or make it a manual path in .github/merge-gate.yml.")


# --- readiness ----------------------------------------------------------------------------------

def _run(status="completed", conclusion="success"):
    return {"status": status, "conclusion": conclusion}


def _checks(**overrides):
    """One passed run of every required check; ``overrides`` replace a check's runs by its index."""
    runs = {name: [dict(_run(), name=name, app={"slug": gate.CHECK_APP})] for name in CONFIG["required_checks"]}
    for index, replacement in overrides.items():
        name = CONFIG["required_checks"][int(index.lstrip("_"))]
        runs[name] = [dict(run, name=name, app={"slug": run.get("app", gate.CHECK_APP)}) for run in replacement]
    return [run for name in runs for run in runs[name]]


def _state(round_sha=HEAD, complete=True, findings=()):
    return {"schema": 1, "rounds": [{"round": 1, "sha": round_sha, "complete": complete}],
            "findings": [{"status": status, "comment_id": comment_id} for status, comment_id in findings]}


def _thread(comment_id, resolved=False):
    return {"comment_id": comment_id, "resolved": resolved}


def _handbook(conclusion, day, id=1, status="completed", path=".github/workflows/handbook.yml", **run):
    return dict(_run(status, conclusion), id=id, name="Model handbook", path=path,
                created_at=f"2026-12-{day}T10:00:00Z", **run)


@pytest.mark.parametrize("arguments, expected", [
    (dict(), None),
    (dict(review_runs=[_run(), _run()], review_state=_state(), review_required=True), None),
    # the required checks: the gate reads them itself and does not rely on the ruleset
    (dict(check_runs=_checks(_0=[])), "`regression (ubuntu-24.04)` has no run"),
    (dict(check_runs=_checks(_1=[_run("in_progress", None)])), "`regression (windows-latest)` has not finished"),
    (dict(check_runs=_checks(_2=[_run(conclusion="failure")])), "`documentation-check` ended as failure"),
    (dict(check_runs=_checks(_2=[_run(conclusion="skipped")])), "`documentation-check` ended as skipped"),
    (dict(check_runs=_checks(_0=[_run(), _run(conclusion="cancelled")])), "ended as cancelled"),  # one of two runs
    (dict(check_runs=_checks(_0=[dict(_run(), app="some-other-app")])), "has no run"),  # a check of the same name
    # the review runs
    (dict(review_runs=[]), "no run"),
    (dict(review_runs=[_run(), _run("in_progress", None)]), "not finished"),
    (dict(review_runs=[_run("queued", None)]), "not finished"),
    (dict(review_runs=[_run(conclusion="failure")]), "failure"),
    (dict(review_runs=[_run(conclusion="cancelled")]), "cancelled"),
    # findings: settled by the review's record (fixed) or by a resolved thread (a person accepted the answer)
    (dict(review_state=_state(findings=[("resolved", 11)]), threads=[_thread(11)]), None),
    (dict(review_state=_state(findings=[("open", 11)]), threads=[_thread(11, resolved=True)]), None),
    (dict(review_state=_state(findings=[("resolved", 11), ("open", 12)]), threads=[_thread(11), _thread(12)]),
     "1 open finding"),
    (dict(review_state=_state(findings=[("open", None)])), "1 open finding"),  # not on a changed line: no thread
    (dict(review_state=_state(findings=[("dismissed", 11)]), threads=[_thread(11)]), "1 open finding"),
    (dict(review_state=_state(findings=[("resolved", 11)]), threads=[_thread(11), _thread(99)]),
     "1 review thread(s) that are no finding"),  # a person's own comment
    (dict(threads=[_thread(99)]), "1 review thread(s) that are no finding"),
    (dict(review_state_unreadable=True), "cannot be read"),
    # a successful run that did not read this commit: round limit, draft, skip label
    (dict(review_state=_state(round_sha=OLD_HEAD), review_required=True), "no complete round"),
    (dict(review_state=_state(complete=False), review_required=True), "no complete round"),
    (dict(review_state=None, review_required=True), "no complete round"),
    (dict(changes_requested=True), "requested changes"),
    (dict(conflicting=True), "conflicts"),
    # a newer run on the same commit (a re-run, a reopened pull request): its checks do not exist yet
    (dict(head_runs=[dict(_run(), id=1, name="Claude PR review"),
                     dict(_run("in_progress", None), id=2, name="Unit and integration tests")]),
     "have not finished: Unit and integration tests"),
    (dict(review_runs=[dict(_run("queued", None), id=1)], head_runs=[dict(_run("queued", None), id=1, name="r")]),
     "review run(s) for the head commit have not finished"),  # named once, as the review's
    # the gate's own run, started by an event on the pull request, carries the head commit and is
    # unfinished while it evaluates: waiting for it would never end
    (dict(head_runs=[dict(_run("in_progress", None), id=3, name="Merge gate", path=gate.GATE_WORKFLOW_PATH),
                     dict(_run("queued", None), id=4, name="Merge gate", path=gate.GATE_WORKFLOW_PATH + "@main")]),
     None),
    # the handbook: no required check, but its newest run for the commit, if there is one, must have succeeded
    (dict(head_runs=[_handbook("success", 24)]), None),
    (dict(head_runs=[_handbook("failure", 24)]), "newest run of `Model handbook` for the head commit ended as failure"),
    (dict(head_runs=[_handbook("cancelled", 24, path=".github/workflows/handbook.yml@main")]), "ended as cancelled"),
    (dict(head_runs=[_handbook("skipped", 24)]), None),
    (dict(head_runs=[_handbook("success", 24, id=2), _handbook("failure", 23)]), None),  # as GitHub lists them
    (dict(head_runs=[_handbook("success", 23), _handbook("failure", 24, id=2)]), "ended as failure"),
    # the older run was run again after the newer one: it keeps its id and the day it was created
    (dict(head_runs=[_handbook("failure", 24, id=2, run_started_at="2026-12-24T10:00:00Z"),
                     _handbook("success", 23, run_started_at="2026-12-25T10:00:00Z")]), None),
    (dict(head_runs=[_handbook(None, 24, id=2, status="in_progress"), _handbook("failure", 23)]),
     "have not finished: Model handbook"),  # named once: the older failure says nothing any more
    (dict(head_runs=[dict(_run(conclusion="failure"), id=9, name="Model handbook", path=".github/workflows/x.yml")]), None),
])
def test_an_automatic_pull_request_waits_for_its_checks_and_for_a_review_that_read_and_cleared_the_commit(
        arguments, expected):
    arguments = {"check_runs": _checks(), "required_checks": CONFIG["required_checks"], "review_runs": [_run()],
                 "threads": [], **arguments}
    reasons = gate.waiting_reasons(head_sha=HEAD, **arguments)
    if expected is None:
        assert reasons == []
    else:
        assert len(reasons) == 1 and expected in reasons[0]


def _record(state, author=gate.REVIEW_COMMENT_AUTHOR):
    text = state if isinstance(state, str) else json.dumps(state)
    return {"user": {"login": author}, "body": f"summary\n<!-- claude-pr-review:state {text} -->"}


def test_only_the_reviews_own_comment_is_its_record_and_an_unreliable_record_is_not_taken_for_an_empty_one():
    """A forged record must not clear findings, and a record that cannot be read must not read as
    "no finding": a documentation change may merge without any record."""
    forged = _record(_state(), author="someone")
    assert gate.parse_review_state([forged]) is None
    assert gate.parse_review_state([forged, _record(_state(findings=[("open", 1)]))])["findings"][0]["status"] == "open"
    for unreliable in ([_record("{not json}")], [_record(_state()), _record(_state())],
                       [_record(dict(_state(), schema=2))], [_record({"schema": 1, "rounds": []})]):
        with pytest.raises(ValueError):
            gate.parse_review_state(unreliable)


# --- one evaluation against a faked GitHub ---------------------------------------------------------

class FakeGitHub:
    """Answers the gate's ``gh`` calls from plain data and records every call made with the token."""

    def __init__(self, pull, files, runs=(_run(),), comments=(), threads=(), checks=None, failing=None, refusal=None,
                 permission="write", head_runs=(), review_decision=None, changed_during_evaluation=None):
        self.pull, self.files, self.runs, self.comments = pull, list(files), list(runs), list(comments)
        self.threads, self.checks = list(threads), _checks() if checks is None else checks
        self.failing, self.refusal, self.writes, self.reads = failing, refusal, [], []
        self.permission, self.head_runs, self.review_decision = permission, list(head_runs), review_decision
        self.changed_during_evaluation = changed_during_evaluation

    def __call__(self, arguments, token=None):
        joined = " ".join(arguments)
        if self.failing and self.failing in joined:
            raise RuntimeError(f"gh {joined} failed: HTTP 502")
        if "-X" in arguments:
            assert token == "gate-token", "a write without the gate's token"
            self.writes.append(arguments)
            if joined.split()[2] == "PUT":
                if self.refusal:
                    self.pull.update(self.refusal)
                    raise RuntimeError("gh api -X PUT failed: HTTP 405")
                self.pull.update(state="closed", merged=True)
            return "{}"
        assert token is None, "a read with the gate's token"
        self.reads.append(joined)
        if "graphql" in arguments:
            nodes = [{"isResolved": thread["resolved"], "comments": {"nodes": [{"databaseId": thread["comment_id"]}]}}
                     for thread in self.threads]
            return json.dumps({"data": {"repository": {"pullRequest": {
                "reviewDecision": self.review_decision, "reviewThreads": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}}})
        if "/collaborators/a-maintainer/permission" in joined:
            return json.dumps({"permission": self.permission})
        if "/actions/runs?" in joined:
            assert f"head_sha={HEAD}" in joined
            return json.dumps([{"total_count": len(self.head_runs), "workflow_runs": self.head_runs}])
        if "/files?" in joined:
            return json.dumps([self.files])
        if "/comments?" in joined:
            return json.dumps([self.comments])
        if "/check-runs?" in joined:
            assert f"commits/{HEAD}/" in joined
            return json.dumps([{"total_count": len(self.checks), "check_runs": self.checks}])
        if "/runs?" in joined:
            assert f"head_sha={HEAD}" in joined
            return json.dumps([{"total_count": len(self.runs), "workflow_runs": self.runs}])
        if joined.endswith("pulls?state=open&per_page=100"):
            # GitHub's own head filter returns nothing on this fork: the gate filters the open list itself
            return json.dumps([[_open_pull(5, "fix/other-branch", REPOSITORY),
                                _open_pull(6, "fix/a-branch", "someone/eqasim-bs"),
                                _open_pull(7, "fix/a-branch", REPOSITORY),
                                _open_pull(8, "fix/a-branch", None)]])
        if joined.endswith("pulls/7"):
            answer = json.dumps(self.pull)
            self.pull.update(self.changed_during_evaluation or {})
            return answer
        raise AssertionError(f"unexpected gh call: {joined}")


def _open_pull(number, branch, repository):
    return {"number": number, "head": {"ref": branch, "repo": {"full_name": repository} if repository else None}}


#: What code outside the post-simulation packages depends on, in the faked evaluations.
FAKE_EXTERNAL = gate.ExternalUse(frozenset({"braunschweig/analysis/spatial.py"}), frozenset(), frozenset())
REVIEWED = _record(_state())
TEST_FILE = [{"filename": "tests/test_x.py"}]


@pytest.fixture
def github(monkeypatch):
    def install(**arguments):
        fake = FakeGitHub(**arguments)
        monkeypatch.setattr(gate, "_gh", fake)
        monkeypatch.setattr(gate, "externally_used", lambda *_: FAKE_EXTERNAL)
        monkeypatch.setattr(gate, "tracked_python_files", lambda *_: [])
        monkeypatch.setenv(gate.TOKEN_VARIABLE, "gate-token")
        return fake
    return install


@pytest.mark.parametrize("arguments", [
    dict(),
    # a documentation change that the review did not read and left no record for
    dict(files=[{"filename": "docs/notes.md"}], comments=[]),
    # GitHub has not computed yet whether the branch conflicts: it refuses the merge itself if it does
    dict(pull=_pull(mergeable=None)),
])
def test_a_ready_pull_request_is_merged_at_the_commit_that_was_evaluated(github, arguments):
    fake = github(**{"pull": _pull(), "files": TEST_FILE, "comments": [REVIEWED], **arguments})
    report = gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    merge, note = fake.writes
    assert merge[:4] == ["api", "-X", "PUT", f"repos/{REPOSITORY}/pulls/7/merge"]
    assert f"sha={HEAD}" in merge and f"merge_method={CONFIG['merge_method']}" in merge
    assert note[:4] == ["api", "-X", "POST", f"repos/{REPOSITORY}/issues/7/comments"]
    assert "Done: merged." in report


@pytest.mark.parametrize("arguments, expected", [
    # renamed out of a manual path: the old name counts
    (dict(files=[{"filename": "docs/notes.yml", "previous_filename": "configs/base_bs.yml"}]), "`configs/base_bs.yml`"),
    # GitHub lists at most 3000 files; an unlisted file cannot be classed
    (dict(pull=_pull(changed_files=3001)), "1 of its 3001 changed files"),
    # the import guard's result reaches the class
    (dict(files=[{"filename": "braunschweig/analysis/spatial.py"}]), "depends on"),
    (dict(checks=_checks(_0=[_run("in_progress", None)])), "has not finished"),
    (dict(comments=[]), "no complete round"),
    (dict(comments=[_record("{not json}")], files=[{"filename": "docs/notes.md"}]), "cannot be read"),
    (dict(threads=[_thread(99)]), "no finding of the review"),
    (dict(pull=_pull(mergeable=False)), "conflicts"),
    (dict(review_decision="CHANGES_REQUESTED"), "requested changes"),
    (dict(head_runs=[dict(_run("queued", None), id=5, name="Unit and integration tests")]), "have not finished"),
    (dict(head_runs=[_handbook("failure", 24)]), "ended as failure"),
    # anyone can open a pull request between two branches of a public repository
    (dict(permission="read"), "`a-maintainer` has no write access"),
])
def test_a_pull_request_that_is_manual_or_not_ready_is_left_alone(github, arguments, expected):
    fake = github(**{"pull": _pull(), "files": TEST_FILE, "comments": [REVIEWED], **arguments})
    report = gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    assert expected in report and "Action: **none**" in report and fake.writes == []


@pytest.mark.parametrize("failing", ["/files?", "/collaborators/", "/comments?", "graphql", "/check-runs?",
                                     "/actions/runs?", "/workflows/"])
def test_an_evaluation_that_cannot_read_everything_merges_nothing(github, failing):
    """Found in review of an earlier design: the gate acted before it had read everything, so an
    error part-way left its effect standing. Now the merge is the last step and the only one."""
    fake = github(pull=_pull(), files=TEST_FILE, comments=[REVIEWED], failing=failing)
    with pytest.raises(RuntimeError, match="HTTP 502"):
        gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    assert fake.writes == []


def test_without_apply_or_without_the_token_nothing_is_written(github, monkeypatch):
    fake = github(pull=_pull(), files=TEST_FILE, comments=[REVIEWED])
    assert "Report only" in gate.evaluate(REPOSITORY, 7, CONFIG, apply=False)
    monkeypatch.delenv(gate.TOKEN_VARIABLE)
    assert "Not done: the secret" in gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    assert fake.writes == []


@pytest.mark.parametrize("pull, change, expected", [
    (_pull(), {"labels": [{"name": CONFIG["manual_label"]}]}, "label"),
    # GitHub had not computed the conflict at the first read (found by the review of this pull request)
    (_pull(mergeable=None), {"mergeable": False}, "conflicts"),
])
def test_what_changed_while_the_gate_was_reading_still_holds_the_pull_request(github, pull, change, expected):
    fake = github(pull=pull, files=TEST_FILE, comments=[REVIEWED], changed_during_evaluation=change)
    report = gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    assert "Not done, because during the evaluation" in report and expected in report and fake.writes == []


def test_review_threads_beyond_the_first_page_are_read(monkeypatch):
    """A pull request with more than 100 threads: an unresolved one on a later page must be seen."""
    pages = {None: ([{"isResolved": True, "comments": {"nodes": [{"databaseId": 1}]}}], "cursor-2"),
             "cursor-2": ([{"isResolved": False, "comments": {"nodes": []}}], None)}

    def answer(arguments, token=None):
        after = next((argument[len("after="):] for argument in arguments if argument.startswith("after=")), None)
        nodes, following = pages[after]
        return json.dumps({"data": {"repository": {"pullRequest": {"reviewDecision": "APPROVED", "reviewThreads": {
            "pageInfo": {"hasNextPage": following is not None, "endCursor": following}, "nodes": nodes}}}}})

    monkeypatch.setattr(gate, "_gh", answer)
    assert gate.fetch_review_threads(REPOSITORY, 7) == {
        "threads": [_thread(1, resolved=True), _thread(None)], "changes_requested": False}


@pytest.mark.parametrize("refusal, expected", [
    ({"head": {"sha": OLD_HEAD, "repo": {"full_name": REPOSITORY}}}, "the head moved"),  # a commit during the run
    ({"state": "closed", "merged": True}, "already merged"),  # a person or a second run was faster
    ({}, None),  # anything else is an error a person must see
])
def test_a_merge_github_refuses_is_reported_and_leaves_no_note(github, refusal, expected):
    fake = github(pull=_pull(), files=TEST_FILE, comments=[REVIEWED], refusal=refusal or {"mergeable": True})
    if expected is None:
        with pytest.raises(RuntimeError, match="GitHub refused the merge"):
            gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    else:
        assert expected in gate.evaluate(REPOSITORY, 7, CONFIG, apply=True)
    assert len(fake.writes) == 1, "only the refused merge, no note"


@pytest.mark.parametrize("head_repository, evaluated", [
    (REPOSITORY, True),
    ("someone/eqasim-bs", False),  # a fork's branch of the same name
    (None, False),                 # the fork is gone
])
def test_a_finished_check_run_leads_to_the_pull_requests_of_our_own_branch_only(
        github, capsys, monkeypatch, head_repository, evaluated):
    fake = github(pull=_pull(), files=TEST_FILE, comments=[REVIEWED])
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("MERGE_GATE_PR", raising=False)
    monkeypatch.delenv("MERGE_GATE_HEAD_REPOSITORY", raising=False)
    arguments = ["evaluate", "--repo", REPOSITORY, "--head-branch", "fix/a-branch"]
    assert gate.main(arguments + (["--head-repository", head_repository] if head_repository else [])) == 0
    out = capsys.readouterr().out
    assert ("Merge gate: #7" in out) is evaluated
    assert not any(f"Merge gate: #{other}" in out for other in (5, 6, 8))
    assert bool(fake.reads) is evaluated and fake.writes == []


# --- rule file and workflow -----------------------------------------------------------------------

def test_the_rule_is_read_without_a_yaml_library_exactly_as_a_yaml_library_reads_it():
    """The job that holds the merge token installs no package, so the gate has a reader of its own."""
    text = (REPO / ".github/merge-gate.yml").read_text(encoding="utf-8")
    assert gate.parse_rule(text) == yaml.safe_load(text)


@pytest.mark.parametrize("line", [
    'merge_method: merge',                  # a string without quotes
    'manual_paths: ["docs/generated/**"]',  # a flow list
    '  - "docs/**"',                        # an item without a list
    'manual_label: "merge:manual"  # why',  # a comment after a value
    'merge_method: "merge"\nmerge_method: "squash"',
])
def test_a_rule_line_the_reader_does_not_know_fails_the_gate(line):
    with pytest.raises(ValueError):
        gate.parse_rule(line)


def test_a_malformed_rule_fails_instead_of_classing_anything(tmp_path):
    text = (REPO / ".github/merge-gate.yml").read_text(encoding="utf-8")
    text = text.replace('merge_method: "merge"', 'merge_method: "fast-forward"').replace(
        'manual_label: "merge:manual"', 'surprise: "x"')
    text = text.replace('required_body_section: "Behaviour change?"', 'required_body_section: " "')
    for emptied in ("required_checks", "manual_paths", "review_required_paths"):
        text = re.sub(emptied + r':\n((  - "[^"]*"|  #[^\n]*)\n)+', emptied + ":\n", text)
    path = tmp_path / "merge-gate.yml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        gate.load_config(path)
    for expected in ("'manual_label'", "'merge_method'", "'required_checks' is empty", "'manual_paths' is empty",
                     "'review_required_paths' is empty", "'required_body_section' is empty", "unknown key 'surprise'"):
        assert expected in str(error.value)


def test_the_workflow_runs_nothing_but_mains_own_script_with_the_gates_token():
    """Its triggers hand a secret to a run for untrusted content: only main may be checked out,
    by an action pinned to a commit; event values reach the script through the environment; the
    workflow token only reads; the gate's token is in the environment of the one script step and
    in a deployment environment other branches cannot use; and no other step exists that could
    install or run anything else."""
    assert WORKFLOW["permissions"] == {"contents": "read", "pull-requests": "read", "actions": "read",
                                       "checks": "read"}
    (job,) = WORKFLOW["jobs"].values()
    assert "permissions" not in job and "env" not in job and "env" not in WORKFLOW
    assert job["environment"] == "merge-gate"
    checkout, script = job["steps"]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])
    assert checkout["with"] == {"ref": "${{ github.event.repository.default_branch }}", "persist-credentials": False}
    assert script["run"] == "python3 scripts/merge_gate.py evaluate --apply"
    assert script["env"]["MERGE_GATE_TOKEN"] == "${{ secrets.MERGE_GATE_TOKEN }}"
    assert script["env"]["GH_TOKEN"] == "${{ github.token }}"
    # A group would let one run displace another, and its name would come from a fork's values.
    assert "concurrency" not in WORKFLOW and "concurrency" not in job


def test_the_gate_wakes_for_the_workflows_that_exist_and_only_for_runs_of_a_pull_request():
    """A renamed workflow would silently never wake the gate, or never be waited for."""
    names = {yaml.safe_load(path.read_text(encoding="utf-8"))["name"]: path.name
             for path in (REPO / ".github/workflows").glob("*.yml")}
    triggers = WORKFLOW[True]  # YAML 1.1 reads the bare key `on` as the boolean True.
    # No pull request event: the gate must not run ahead of a check or review run, and the one event
    # without such a run (pull_request_target) is blocked by default in public repositories.
    assert set(triggers) == {"workflow_run", "workflow_dispatch"}
    watched = triggers["workflow_run"]["workflows"]
    assert set(watched) <= set(names) and len(watched) == 4
    assert names["Claude PR review"] == CONFIG["review_workflow_file"]
    assert "Claude PR review" in watched
    (job,) = WORKFLOW["jobs"].values()
    # Every finished run but one on main itself: the gate waits for a run a person dispatched on a
    # branch, so that run's end must wake it too.
    assert job["if"] == ("github.event_name != 'workflow_run' || "
                         "github.event.workflow_run.head_branch != github.event.repository.default_branch")
    assert (REPO / gate.GATE_WORKFLOW_PATH).is_file(), "the gate would wait for its own runs under another name"


@pytest.mark.parametrize("command_line, environment, expected", [
    # a manual run passes its input unchanged, and GitHub writes a number as "#769" (run 49178474015)
    ([], " #769 ", 769),
    (["--pr", "#7"], None, 7),
    (["--pr", "7"], "#769", 7),
])
def test_a_pull_request_number_is_read_with_or_without_its_hash(monkeypatch, command_line, environment, expected):
    evaluated = []
    if environment is None:
        monkeypatch.delenv("MERGE_GATE_PR", raising=False)
    else:
        monkeypatch.setenv("MERGE_GATE_PR", environment)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(gate, "load_config", lambda _path: CONFIG)
    monkeypatch.setattr(gate, "evaluate", lambda _repo, number, *_: evaluated.append(number) or "report")
    assert gate.main(["evaluate", "--repo", REPOSITORY, *command_line]) == 0
    assert evaluated == [expected]


@pytest.mark.parametrize("command_line, environment", [
    (["--pr", "PR 769"], None), (["--pr", "#"], None), (["--pr", "0"], None), ([], "769x"),
])
def test_an_input_that_is_no_pull_request_number_fails_with_a_message_that_names_it(
        monkeypatch, capsys, command_line, environment):
    monkeypatch.setenv("MERGE_GATE_PR", environment or "")
    monkeypatch.setattr(gate, "evaluate", lambda *_: pytest.fail("nothing may be evaluated"))
    with pytest.raises(SystemExit) as failure:
        gate.main(["evaluate", "--repo", REPOSITORY, *command_line])
    assert failure.value.code == 2
    assert "is not a pull request number" in capsys.readouterr().err
