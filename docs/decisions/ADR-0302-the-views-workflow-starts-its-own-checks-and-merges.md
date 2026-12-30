# ADR-0302 · 2026-12-30 · The generated-views workflow runs its own checks, reports them and merges when they pass

- **Status:** active on merge of its pull request. The first rebuild after that merge is the trial (see "Not verified").
- **Who decided what:** the owner (the co-maintainer), in chat: on 2026-12-24 to use the workflow token instead of a
  GitHub App, on 2026-12-30 that the workflow reports the results itself. The implementing session (Claude) worked out
  the details below.
- **Numbering:** checked on 2026-12-30 across all local and remote branches; the highest number in use was ADR-0301.
- **Amends:** ADR-0168 (decision 2, when the rebuild starts and how it merges) and ADR-0236 (section "Generated
  views"). It is step 6 of issue [#797](https://github.com/TUBS-IVS/eqasim-bs/issues/797) without the App of step 3.

## Context

- Since 2026-12-12 `main` requires three checks. GitHub creates the runs of a pull request that the workflow token
  opened or updated in a state that waits for a person's approval (ADR-0236). Pull request #815 was opened on
  2026-12-16 and merged on 2026-12-30, after a person had approved its runs; until then every merge had renewed it and
  asked for a new approval.
- The workflow token can start a workflow by `workflow_dispatch`
  ([GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token)). But GitHub does not count the
  checks of such a run for a ruleset. For results a workflow reports itself it recommends commit statuses
  ([required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)).

## Decision

1. **The workflow runs the required checks on its own branch and reports them.** `scripts/land_generated_views.py`
   starts the real workflows, waits for them and reads the result of each required check from the runs of exactly the
   commit it pushed. Only if all passed does it set one commit status per check, under the name of the check and with a
   link to the job.
2. **It then merges directly,** bound to that commit. It leaves no standing merge request, so a
   later push to the branch cannot be merged by it.
3. **It runs after a green regression run on `main`,** not at the push. The suite then finds main's green result for
   the same inputs (ADR-0165) and is not computed again for the bot branch.
4. **A pull request the views have overtaken is closed:** when the views on `main` are fresh, an open pull request of
   the workflow is out of date.
5. **The merge gate is not involved** (ADR-0237). `docs/generated/**` stays manual there.

## Rejected options

- **Only starting the checks and requesting auto-merge.** Built first and dropped before it was merged, because GitHub
  does not count the started checks (see Context).
- **The token of the merge gate** (`MERGE_GATE_TOKEN`). Only the gate's script may see it; here a job that runs the
  generator would hold it.
- **A GitHub App.** It needs an organization owner and a key to look after. It remains the way if the trial fails, and
  it may still be needed for the merge queue of issue #797.
- **Exempting the views from the required checks.** That needs a bypass in the ruleset for everything the workflow
  token does.

## Consequences

- The workflow vouches for its own checks. What limits this: the script and the required names come from `main`, the
  branch holds main plus the rebuilt views, and a missing, failed or late check reports nothing and fails the run.
- A started documentation check skips the steps that compare with a pull request's base, the search for credentials
  among them. The views are built from files on `main`, which passed that search in their own pull requests.
- The token gets two more permissions in this workflow: starting workflows and setting commit statuses.
- The views on `main` are behind for the length of the regression run plus the workflow's own checks. The state shows
  as a D1 warning, as before.
- When the regression run on `main` fails, no rebuild starts. The next green run or a manual start catches up.
- A merge by the workflow token starts no workflow on `main` (as in ADR-0168), so there is no loop. The handbook site
  is therefore not rebuilt for this merge; its next build on `main` or its nightly build includes the views.
- No model output changes.

## Not verified

ASSUMPTION, to be confirmed by the first rebuild after the merge: the ruleset, which accepts the required checks from
GitHub Actions only, accepts a commit status set with the workflow token as coming from there. If not, the workflow
run fails with GitHub's reason, and a person approves the runs of the pull request as before.
