"""The workflow of the model handbook and the rules around it.

What these tests guard: the merge gate hears of this workflow (it waits for every run of a commit); chapter
text is merged by a person; a gap on a page ends in a failed run only after the site was built and kept; and the
workflow can never become a required check or publish anything (publication is a later task).
Only PyYAML and pytest are needed, as in the documentation workflow.
"""
import re
from pathlib import Path

import pytest
import yaml

from scripts import merge_gate as gate

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
CONFIG = gate.load_config()
REPOSITORY = "TUBS-IVS/eqasim-bs"

FILLED_BODY = "## Behaviour change?\nNone: documentation only.\n"


def workflow(name):
    """A workflow file as a dictionary; YAML 1.1 reads the bare key `on` as the boolean True."""
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def step(job, uses):
    (found,) = [entry for entry in workflow("handbook.yml")["jobs"][job]["steps"]
                if entry.get("uses", "").startswith(uses)]
    return found


def named_step(job, name):
    (found,) = [entry for entry in workflow("handbook.yml")["jobs"][job]["steps"] if entry.get("name") == name]
    return found


def _pull():
    return {
        "number": 7, "state": "open", "merged": False, "title": "A title", "body": FILLED_BODY, "draft": False,
        "user": {"login": "a-maintainer"}, "labels": [], "changed_files": 1, "mergeable": True,
        "head": {"sha": "a" * 40, "repo": {"full_name": REPOSITORY}},
        "base": {"ref": "main", "repo": {"full_name": REPOSITORY, "default_branch": "main"}},
    }


# --- the merge gate and the rule around chapter text ------------------------------------------------------------

def test_the_merge_gate_is_woken_by_this_workflow():  # it waits for every run of a commit, so it must hear of this one
    assert workflow("handbook.yml")["name"] in workflow("merge-gate.yml")[True]["workflow_run"]["workflows"]
    assert (REPO / gate.HANDBOOK_WORKFLOW_PATH).is_file()  # by this path the gate finds the run that must not have failed


def test_chapter_text_is_merged_by_a_person():
    assert gate.manual_reasons(_pull(), ["docs/handbook/chapters/fleet/owner.md"], CONFIG)


@pytest.mark.parametrize("path", [
    "docs/handbook/chapters/fleet/chapter.md", "docs/handbook/pages/start.md", "docs/handbook/static/handbook.css",
    "docs/handbook/data/base_map.csv", "docs/handbook/conf.py", "docs/handbook/requirements.txt",
])
def test_everything_below_the_handbook_folder_is_merged_by_a_person(path):
    reasons = gate.manual_reasons(_pull(), [path], CONFIG)
    assert len(reasons) == 1 and f"`{path}`" in reasons[0]


def test_the_workflow_is_no_required_check_of_the_gate():
    # It is skipped for pull requests that touch no handbook path, and a skipped required check blocks them.
    document = workflow("handbook.yml")
    names = {document["name"], *document["jobs"], *(job.get("name") for job in document["jobs"].values())}
    assert not names & set(CONFIG["required_checks"])
    assert not any("handbook" in check.lower() for check in CONFIG["required_checks"])


def test_the_workflow_has_no_trigger_of_a_merge_queue():
    assert "merge_group" not in workflow("handbook.yml")[True]


# --- triggers, permissions, concurrency -------------------------------------------------------------------------

def test_it_runs_on_main_at_night_by_hand_and_for_pull_requests_that_change_what_the_site_is_made_of():
    triggers = workflow("handbook.yml")[True]
    assert set(triggers) == {"push", "schedule", "workflow_dispatch", "pull_request"}
    assert triggers["push"] == {"branches": ["main"]}
    assert triggers["schedule"] == [{"cron": "17 3 * * *"}]
    assert triggers["pull_request"]["branches"] == ["main"]
    assert triggers["pull_request"]["paths"] == ["docs/**", "configs/**", "braunschweig/documentation/**",
                                                 "braunschweig/config_compose.py",
                                                 "braunschweig/analysis/readme_showcase/fonts/**",
                                                 "CITATION.cff", ".github/workflows/handbook.yml"]


def test_it_reads_the_repository_and_the_issues_and_writes_nothing():
    document = workflow("handbook.yml")
    assert document["permissions"] == {"contents": "read", "issues": "read"}
    assert all("permissions" not in job for job in document["jobs"].values())
    assert "pages" not in str(document["permissions"]) and "id-token" not in (WORKFLOWS / "handbook.yml").read_text()


def test_a_newer_run_replaces_a_waiting_one_and_stops_only_the_run_of_the_same_pull_request():
    concurrency = workflow("handbook.yml")["concurrency"]
    # One group for main and for every other ref, one per pull request. A run that is already building
    # on main is never cancelled: a push, a night run and a hand run share the group of the ref.
    assert "github.event.pull_request.number || github.ref" in concurrency["group"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


# --- the build -----------------------------------------------------------------------------------------------------

def test_the_build_sees_the_whole_history():
    assert step("build", "actions/checkout")["with"]["fetch-depth"] == 0


def test_the_build_runs_python_313_with_the_pip_cache_of_the_pinned_packages():
    setup = step("build", "actions/setup-python")["with"]
    assert str(setup["python-version"]) == "3.13" and setup["cache"] == "pip"
    assert setup["cache-dependency-path"] == "docs/handbook/requirements.txt"
    install = named_step("build", "Install the packages of the site")["run"]
    assert "-r docs/handbook/requirements.txt" in install


def test_the_job_with_sphinx_runs_the_sphinx_tests_and_cannot_skip_them():
    test = named_step("build", "Test the generator with Sphinx")
    assert "tests/test_handbook_build.py -k test_sphinx" in test["run"] and test["env"] == {"HANDBOOK_REQUIRE_SPHINX": "1"}
    assert re.search(r'"pytest==[\d.]+"', test["run"]) and "continue-on-error" not in test and "if" not in test
    assert "HANDBOOK_REQUIRE_SPHINX" in (REPO / "tests/test_handbook_build.py").read_text(encoding="utf-8")


def test_the_actions_are_versioned_like_those_of_the_other_workflows():
    used = {entry["uses"] for job in workflow("handbook.yml")["jobs"].values() for entry in job["steps"]
            if "uses" in entry}
    assert used and all(re.fullmatch(r"actions/[a-z-]+@v\d+", action) for action in used)


def test_the_issue_reader_gets_the_token_of_the_run():
    build = named_step("build", "Build the site")
    assert build["env"]["GITHUB_TOKEN"] == "${{ github.token }}"  # the name issues.py reads
    assert "GITHUB_TOKEN" in (REPO / "braunschweig/documentation/handbook/build.py").read_text(encoding="utf-8")


def test_exit_code_3_sets_the_output_and_every_other_failure_stops_the_job():
    build = named_step("build", "Build the site")
    script = build["run"]
    assert "python -m braunschweig.documentation handbook build" in script
    assert re.search(r'\[ "\$code" -eq 3 \]', script) and 'gaps=true' in script and '"$GITHUB_OUTPUT"' in script
    assert re.search(r'\[ "\$code" -ne 0 \].*\bexit "\$code"', script, re.S), "exit code 1 must still fail the job"
    assert "continue-on-error" not in build and build["id"] == "build"
    assert workflow("handbook.yml")["jobs"]["build"]["outputs"] == {"gaps": "${{ steps.build.outputs.gaps }}"}


def test_the_site_is_checked_and_kept_for_seven_days_also_when_there_are_gaps():
    steps = workflow("handbook.yml")["jobs"]["build"]["steps"]
    check = named_step("build", "Check the built site")
    assert "handbook check --site" in check["run"] and "if" not in check  # a failure stops the job
    upload = step("build", "actions/upload-artifact")
    assert upload["with"]["retention-days"] == 7 and upload["with"]["path"].split() == [
        "docs/handbook/_build/html", "docs/handbook/_build/gaps.json", "docs/handbook/_build/pages.json"]
    assert "if" not in upload  # reached after exit code 3, which does not fail the build step
    assert steps.index(named_step("build", "Build the site")) < steps.index(check) < steps.index(upload)


def test_a_gap_ends_in_a_failed_run_after_the_site_was_built():  # review focus 4
    jobs = workflow("handbook.yml")["jobs"]
    assert jobs["complete"]["needs"] == ["build"] and "needs.build.outputs.gaps" in str(jobs["complete"]["steps"])
    (final,) = jobs["complete"]["steps"]
    assert "exit 1" in final["run"] and "true" in final["run"]


def test_the_browser_check_runs_for_pull_requests_and_for_main():
    job = workflow("handbook.yml")["jobs"]["browser"]
    assert job["needs"] == ["build"] and "if" not in job and "check --browser" in str(job["steps"])


def test_the_browser_gets_the_site_where_the_command_looks_for_it():
    download = step("browser", "actions/download-artifact")["with"]
    assert download["name"] == step("build", "actions/upload-artifact")["with"]["name"]
    assert download["path"] == "docs/handbook/_build"  # the common folder of what was uploaded, which the artifact leaves out
    assert "node --test" in str(workflow("handbook.yml")["jobs"]["browser"]["steps"])


def test_nothing_is_published_by_this_workflow():
    text = (WORKFLOWS / "handbook.yml").read_text(encoding="utf-8")
    assert not re.search(r"deploy-pages|upload-pages-artifact|configure-pages|environment:", text)
