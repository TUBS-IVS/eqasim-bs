"""The workflow that rebuilds the generated views and lands them without a click (ADR-0302).

What these tests guard: the workflow can start every required check itself; a finished test run of a pull request
neither starts a rebuild nor displaces a waiting one; the job may take as long as the wait it contains; and no secret
is involved. The checking and merging itself is tested in tests/test_land_generated_views.py.
Only PyYAML and pytest are needed, as in the documentation workflow.
"""
from pathlib import Path

import yaml

from scripts import land_generated_views as lander
from scripts import merge_gate

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"


def workflow(name):
    """A workflow file as a dictionary; YAML 1.1 reads the bare key `on` as the boolean True."""
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(name):
    return workflow(name)[True]


def flat(text):
    return " ".join(str(text).split())


def rebuild_script():
    """The shell text of all steps in their order, without comment lines."""
    steps = workflow("generated-views.yml")["jobs"]["rebuild"]["steps"]
    lines = "\n".join(step.get("run", "") for step in steps).splitlines()
    return "\n".join(line for line in lines if not line.strip().startswith("#"))


def test_a_rebuild_follows_the_regression_run_on_main():
    # The suite then finds main's green result for the bot branch and is not computed a second time (ADR-0165).
    started_by = triggers("generated-views.yml")
    assert set(started_by) == {"workflow_run", "workflow_dispatch"}
    assert started_by["workflow_run"] == {
        "workflows": [workflow("tests.yml")["name"]], "types": ["completed"], "branches": ["main"]}


def test_only_a_green_run_of_main_or_a_person_starts_the_job():
    # `branches: [main]` compares the branch name only, so a fork's pull request from its own `main` passes it.
    # A run of the suite that a person started on main counts like the one of a push.
    condition = flat(workflow("generated-views.yml")["jobs"]["rebuild"]["if"])
    assert condition == ("github.event_name == 'workflow_dispatch' || "
                         "(github.event.workflow_run.event != 'pull_request' && "
                         "github.event.workflow_run.conclusion == 'success')")


def test_a_run_that_rebuilds_nothing_displaces_no_waiting_rebuild():
    concurrency = workflow("generated-views.yml")["concurrency"]
    condition = flat(workflow("generated-views.yml")["jobs"]["rebuild"]["if"])
    assert flat(concurrency["group"]) == (
        "generated-views-${{ (" + condition + ") && 'main' || github.run_id }}")
    assert concurrency["cancel-in-progress"] is False


def test_the_started_workflows_contain_every_required_check():
    names = set()
    for name in lander.CHECK_WORKFLOWS:
        assert "workflow_dispatch" in triggers(name), f"{name} cannot be started by the workflow"
        names |= {job.get("name", key) for key, job in workflow(name)["jobs"].items()}
    assert set(merge_gate.load_config()["required_checks"]) <= names


def test_the_rebuilt_tree_is_checked_then_pushed_then_landed():
    script = rebuild_script()
    order = [script.index(part) for part in (
        "documentation check --quiet --no-dag --strict-views", "git push --force", "scripts/land_generated_views.py")]
    assert order == sorted(order)
    assert "gh pr merge" not in script and "/merge" not in script  # only the script merges, after it has read the results


def test_the_job_may_take_as_long_as_the_wait_for_the_checks():
    minutes = workflow("generated-views.yml")["jobs"]["rebuild"]["timeout-minutes"]
    assert minutes * 60 > lander.FINISH_SECONDS


def test_the_workflow_uses_the_workflow_token_only():
    text = (WORKFLOWS / "generated-views.yml").read_text(encoding="utf-8")
    assert "secrets." not in text and "environment:" not in text
    assert workflow("generated-views.yml")["permissions"] == {
        "contents": "write", "pull-requests": "write", "actions": "write", "statuses": "write"}
