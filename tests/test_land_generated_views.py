"""The step that checks and merges the rebuilt views without a person (ADR-0302).

What these tests guard: a check is reported as passed only if the run started for exactly this commit passed it, and
nothing is reported or merged when any required check is missing, failed or late. GitHub is replaced by a fake that
answers the same `gh` calls.
"""
import json

import pytest

from scripts import land_generated_views as lander
from scripts import merge_gate

SHA = "a" * 40
PULL_REQUEST = "https://github.com/o/r/pull/1"


class GitHub:
    """Answers the calls of the script; ``conclusions`` maps a job name to its result."""

    def __init__(self, conclusions=None, run_sha=SHA, polls_until_done=1, refused_merges=0):
        self.conclusions = {
            "tests.yml": {"plan": "success", "regression (ubuntu-24.04)": "success",
                          "regression (windows-latest)": "success", "Linux shard": "skipped"},
            "docs.yml": {"documentation-check": "success"}}
        for workflow in self.conclusions.values():
            workflow.update({name: result for name, result in (conclusions or {}).items() if name in workflow})
        self.run_sha, self.polls_left, self.refused_merges = run_sha, polls_until_done, refused_merges
        self.started, self.statuses, self.merges, self.now = [], {}, [], 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def __call__(self, *args):
        if args[:2] == ("workflow", "run"):
            self.started.append((args[2], args[args.index("--ref") + 1]))
            return ""
        if args[:2] == ("pr", "merge"):
            if self.refused_merges:
                self.refused_merges -= 1
                raise lander.NotLanded("the base branch policy prohibits the merge")
            self.merges.append(args[2:])
            return ""
        if args[:2] == ("pr", "view"):
            return json.dumps({"state": "OPEN"})
        if args[:3] == ("api", "--method", "POST"):
            fields = dict(value.split("=", 1) for flag, value in zip(args[4:], args[5:]) if flag == "-f")
            assert args[3] == f"repos/o/r/statuses/{SHA}" and fields["state"] == "success"
            self.statuses[fields["context"]] = fields["target_url"]
            return ""
        path = args[1]
        if "/workflows/" in path:
            workflow = path.split("/workflows/")[1].split("/")[0]
            self.polls_left -= 1
            passed = all(result in ("success", "skipped") for result in self.conclusions[workflow].values())
            return json.dumps({"workflow_runs": [{
                "id": list(self.conclusions).index(workflow), "head_sha": self.run_sha, "event": "workflow_dispatch",
                "status": "completed" if self.polls_left < 0 else "in_progress", "html_url": f"run/{workflow}",
                "conclusion": "success" if passed else "failure"}]})
        workflow = list(self.conclusions)[int(path.split("/runs/")[1].split("/")[0])]
        return json.dumps({"jobs": [{"name": name, "conclusion": result, "html_url": f"job/{name}"}
                                    for name, result in self.conclusions[workflow].items()]})

    def land(self):
        lander.land(self, "o/r", "bot/generated-views", SHA, PULL_REQUEST, self.sleep, self.clock)


def test_passed_checks_are_reported_and_the_checked_commit_is_merged():
    github = GitHub()
    github.land()
    assert github.started == [("tests.yml", "bot/generated-views"), ("docs.yml", "bot/generated-views")]
    assert github.statuses == {name: f"job/{name}" for name in merge_gate.load_config()["required_checks"]}
    assert github.merges == [(PULL_REQUEST, "--merge", "--match-head-commit", SHA)]


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", None])
@pytest.mark.parametrize("check", ["regression (windows-latest)", "documentation-check"])
def test_one_check_that_did_not_pass_reports_nothing_and_merges_nothing(check, result):
    github = GitHub({check: result})
    with pytest.raises(lander.NotLanded, match="ended with"):
        github.land()
    assert not github.statuses and not github.merges


def test_a_missing_required_check_reports_nothing():
    github = GitHub()
    del github.conclusions["docs.yml"]["documentation-check"]
    with pytest.raises(lander.NotLanded, match="reported 0 times"):
        github.land()
    assert not github.statuses and not github.merges


def test_a_run_for_another_commit_does_not_count():
    github = GitHub(run_sha="b" * 40)
    with pytest.raises(lander.NotLanded, match="no started run"):
        github.land()
    assert not github.statuses and not github.merges


def test_a_run_that_never_finishes_ends_the_wait():
    github = GitHub(polls_until_done=10**6)
    with pytest.raises(lander.NotLanded, match="did not finish"):
        github.land()
    assert not github.statuses and not github.merges


def test_the_merge_is_tried_again_and_a_lasting_refusal_is_an_error():
    github = GitHub(refused_merges=2)
    github.land()
    assert len(github.merges) == 1
    github = GitHub(refused_merges=lander.MERGE_ATTEMPTS)
    with pytest.raises(lander.NotLanded, match="GitHub refused the merge"):
        github.land()
    assert not github.merges
