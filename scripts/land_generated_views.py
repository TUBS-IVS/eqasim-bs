"""Run the required checks on the branch of the generated-views workflow and merge it when they pass (ADR-0302).

    python scripts/land_generated_views.py --repo OWNER/NAME --branch bot/generated-views --sha <commit> --pr <url>

GitHub holds the checks of a pull request that the workflow token opened until a person approves them. It runs a
workflow that this token starts by hand (``workflow_dispatch``), but does not count the result for the ruleset of
``main``. This script therefore

1. starts the workflows in ``CHECK_WORKFLOWS`` on the branch and waits for them,
2. reads the result of every required check from the jobs of exactly those runs,
3. reports each one as a commit status under the name of the check, only if ALL of them passed,
4. merges the pull request, bound to the commit that was checked.

If anything is missing, fails or takes too long, it reports no status, merges nothing and exits 1. The names of the
required checks come from ``.github/merge-gate.yml``. Only the standard library and ``gh`` are used.

Exit codes: 0 merged; 1 not merged (the reason is printed).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import merge_gate  # noqa: E402  (needs the repository root on the path)

#: Workflows that together contain every required check as a job.
CHECK_WORKFLOWS = ("tests.yml", "docs.yml")
POLL_SECONDS = 15
#: A started run must be listed by then; it normally is within seconds.
APPEAR_SECONDS = 300
#: Covers a full regression run, for the case that main's green result cannot be reused (ADR-0165).
FINISH_SECONDS = 75 * 60
#: The wait ends when GitHub could not be read for this long; a shorter fault is survived.
UNREADABLE_SECONDS = 300
#: GitHub may need a moment to see the new statuses before it allows the merge.
MERGE_ATTEMPTS = 6

Run = Callable[..., str]


class NotLanded(RuntimeError):
    """The pull request was not merged; the message says why."""


def gh(*args: str) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        # For a refused REST call the reason is in the answer, which gh prints to the standard output.
        reason = " ".join((result.stderr + " " + result.stdout).split())
        raise NotLanded(f"gh {' '.join(args[:4])} failed ({result.returncode}): {reason}")
    return result.stdout


def wait_for_runs(run: Run, repo: str, branch: str, sha: str,
                  sleep=time.sleep, clock=time.monotonic) -> List[dict]:
    """The completed run of every check workflow, started by hand on ``branch`` for exactly ``sha``.

    All workflows share one time limit, so the wait ends before the job that contains it is stopped.
    """
    start, finished = clock(), {}
    last_read = start
    while True:
        for workflow in CHECK_WORKFLOWS:
            if workflow in finished:
                continue
            path = (f"repos/{repo}/actions/workflows/{workflow}/runs"
                    f"?event=workflow_dispatch&branch={branch}&head_sha={sha}&per_page=20")
            try:
                listed = json.loads(run("api", path))["workflow_runs"]
            except NotLanded as error:
                if clock() - last_read > UNREADABLE_SECONDS:
                    raise
                print(f"[generated-views] read error, trying again: {error}")
                continue
            last_read = clock()
            newest = max((found for found in listed if found["head_sha"] == sha), key=lambda found: found["id"],
                         default=None)
            if newest is not None and newest["status"] == "completed":
                finished[workflow] = newest
            elif newest is None and clock() - start > APPEAR_SECONDS:
                raise NotLanded(f"{workflow}: no started run for {sha} after {APPEAR_SECONDS} s")
        missing = [workflow for workflow in CHECK_WORKFLOWS if workflow not in finished]
        if not missing:
            return [finished[workflow] for workflow in CHECK_WORKFLOWS]
        if clock() - start > FINISH_SECONDS:
            raise NotLanded(f"{', '.join(missing)} did not finish within {FINISH_SECONDS} s")
        sleep(POLL_SECONDS)


def passed_checks(run: Run, repo: str, finished: List[dict], required: List[str]) -> Dict[str, str]:
    """Address of the passed job of every required check; raises if one is missing or did not pass."""
    results: Dict[str, List[dict]] = {}
    for workflow_run in finished:
        jobs = json.loads(run("api", f"repos/{repo}/actions/runs/{workflow_run['id']}/jobs?filter=latest&per_page=100"))
        for job in jobs["jobs"]:
            results.setdefault(job["name"], []).append(job)
    problems = []
    for name in required:
        jobs = results.get(name, [])
        if len(jobs) != 1:
            problems.append(f"'{name}' was reported {len(jobs)} times")
        elif jobs[0]["conclusion"] != "success":
            problems.append(f"'{name}' ended with {jobs[0]['conclusion']}: {jobs[0]['html_url']}")
    problems += [f"{found['html_url']} ended with {found['conclusion']}"
                 for found in finished if found["conclusion"] != "success"]
    if problems:
        raise NotLanded("; ".join(problems))
    return {name: results[name][0]["html_url"] for name in required}


def _is_merged(run: Run, path: str) -> bool:
    try:
        return json.loads(run("api", path))["merged"]
    except NotLanded as error:
        print(f"[generated-views] state of the pull request unknown, trying again: {error}")
        return False


def merge(run: Run, repo: str, pull_request: str, sha: str, sleep=time.sleep) -> None:
    """Merge the pull request if its head is still ``sha``.

    The REST call returns GitHub's own reason for a refusal; ``gh pr merge`` replaces it with a fixed text.
    """
    path = f"repos/{repo}/pulls/{pull_request.rstrip('/').rsplit('/', 1)[-1]}"
    for attempt in range(1, MERGE_ATTEMPTS + 1):
        try:
            run("api", "--method", "PUT", f"{path}/merge", "-f", f"sha={sha}", "-f", "merge_method=merge")
            print(f"[generated-views] merged {pull_request} at {sha}")
            return
        except NotLanded as error:
            if _is_merged(run, path):
                print(f"[generated-views] {pull_request} is already merged")
                return
            if attempt == MERGE_ATTEMPTS:
                raise NotLanded(f"every required check passed and was reported, but GitHub refused the merge: {error}")
            sleep(POLL_SECONDS)


def land(run: Run, repo: str, branch: str, sha: str, pull_request: str,
         sleep=time.sleep, clock=time.monotonic) -> None:
    required = merge_gate.load_config()["required_checks"]
    for workflow in CHECK_WORKFLOWS:
        run("workflow", "run", workflow, "--repo", repo, "--ref", branch)
    finished = wait_for_runs(run, repo, branch, sha, sleep, clock)
    for name, address in passed_checks(run, repo, finished, required).items():
        run("api", "--method", "POST", f"repos/{repo}/statuses/{sha}", "-f", "state=success", "-f", f"context={name}",
            "-f", f"target_url={address}", "-f", "description=Passed in the run started by the views workflow")
        print(f"[generated-views] passed: {name} ({address})")
    merge(run, repo, pull_request, sha, sleep)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name, text in (("repo", "OWNER/NAME"), ("branch", "the branch of the workflow"),
                       ("sha", "full id of the commit the workflow pushed"), ("pr", "address of the pull request")):
        parser.add_argument(f"--{name}", required=True, help=text)
    args = parser.parse_args(argv)
    try:
        land(gh, args.repo, args.branch, args.sha, args.pr)
    except NotLanded as error:
        print(f"::error::The rebuilt views were not merged: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
