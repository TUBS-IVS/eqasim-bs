"""The workflow that rebuilds the generated views and lands them without a click (ADR-0302).

What these tests guard: the bot starts every required check itself (GitHub holds the runs of a pull request that
the workflow token opened); the documentation check is as strict in a started run as on a pull request; a finished
test run of a pull request neither starts a rebuild nor displaces a waiting one; and no secret is involved.
Only PyYAML and pytest are needed, as in the documentation workflow.
"""
import re
from pathlib import Path

import yaml

from scripts import merge_gate as gate

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
BOT_BRANCH = "bot/generated-views"


def workflow(name):
    """A workflow file as a dictionary; YAML 1.1 reads the bare key `on` as the boolean True."""
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(name):
    return workflow(name)[True]


def flat(text):
    return " ".join(str(text).split())


def documentation_step(name):
    (found,) = [step for step in workflow("docs.yml")["jobs"]["documentation-check"]["steps"]
                if step.get("name", "").startswith(name)]
    return found


def rebuild_script():
    """The shell text of all steps in their order, without comment lines."""
    steps = workflow("generated-views.yml")["jobs"]["rebuild"]["steps"]
    lines = "\n".join(step.get("run", "") for step in steps).splitlines()
    return "\n".join(line for line in lines if not line.strip().startswith("#"))


# --- when a rebuild starts ----------------------------------------------------------------------------------------

def test_a_rebuild_follows_the_regression_run_on_main():
    # The suite then finds main's green result for the bot branch and is not computed a second time (ADR-0165).
    started_by = triggers("generated-views.yml")
    assert set(started_by) == {"workflow_run", "workflow_dispatch"}
    assert started_by["workflow_run"] == {
        "workflows": [workflow("tests.yml")["name"]], "types": ["completed"], "branches": ["main"]}


def test_only_a_green_push_run_of_main_or_a_person_starts_the_job():
    # `branches: [main]` compares the branch name only, so a fork's pull request from its own `main` passes it.
    condition = flat(workflow("generated-views.yml")["jobs"]["rebuild"]["if"])
    assert condition == ("github.event_name == 'workflow_dispatch' || "
                         "(github.event.workflow_run.event == 'push' && "
                         "github.event.workflow_run.conclusion == 'success')")


def test_a_run_that_rebuilds_nothing_displaces_no_waiting_rebuild():
    concurrency = workflow("generated-views.yml")["concurrency"]
    condition = flat(workflow("generated-views.yml")["jobs"]["rebuild"]["if"])
    assert flat(concurrency["group"]) == (
        "generated-views-${{ (" + condition + ") && 'main' || github.run_id }}")
    assert concurrency["cancel-in-progress"] is False


# --- the bot starts its checks and merges -------------------------------------------------------------------------

def test_the_bot_starts_every_required_check():
    dispatched = re.findall(r"gh workflow run (\S+) --ref \"\$BOT_BRANCH\"", rebuild_script())
    names = set()
    for name in dispatched:
        assert "workflow_dispatch" in triggers(name), f"{name} cannot be started by the bot"
        names |= {job.get("name", key) for key, job in workflow(name)["jobs"].items()}
    assert set(gate.load_config()["required_checks"]) <= names


def test_the_bot_pushes_then_starts_the_checks_then_asks_for_the_merge():
    script = rebuild_script()
    order = [script.index(part) for part in (
        "documentation check --quiet --no-dag --strict-views", "git push --force", "gh workflow run", "gh pr merge")]
    assert order == sorted(order)
    assert '--auto --merge --match-head-commit "$head"' in script
    assert "autoMergeRequest" in script  # a request that is still open from the last rebuild is kept, not repeated


def test_the_bot_works_with_the_workflow_token_only():
    text = (WORKFLOWS / "generated-views.yml").read_text(encoding="utf-8")
    assert "secrets." not in text and "environment:" not in text
    assert workflow("generated-views.yml")["permissions"] == {
        "contents": "write", "pull-requests": "write", "actions": "write"}


# --- the documentation check in a started run ---------------------------------------------------------------------

def test_a_started_documentation_check_compares_with_main():
    assert "workflow_dispatch" in triggers("docs.yml")
    environment = workflow("docs.yml")["jobs"]["documentation-check"]["env"]
    assert flat(environment["BASE"]) == "${{ github.event.pull_request.base.sha || 'origin/main' }}"
    for name in ("Generated views untouched", "Only generated views", "No server access data"):
        step = documentation_step(name)
        assert '--base "$BASE"' in step["run"]
        assert "workflow_dispatch" in flat(step["if"])


def test_exactly_one_of_the_two_view_guards_runs():
    bot = flat(workflow("docs.yml")["jobs"]["documentation-check"]["env"]["IS_VIEWS_BOT"])
    assert BOT_BRANCH in bot and "github-actions[bot]" in bot and "github.repository" in bot
    others, own = documentation_step("Generated views untouched"), documentation_step("Only generated views")
    assert "env.IS_VIEWS_BOT != 'true'" in flat(others["if"]) and "--only-views" not in others["run"]
    assert "env.IS_VIEWS_BOT == 'true'" in flat(own["if"]) and "--only-views" in own["run"]
