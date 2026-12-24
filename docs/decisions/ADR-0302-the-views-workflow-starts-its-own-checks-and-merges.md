# ADR-0302 · 2026-12-30 · The generated-views workflow starts its own checks and merges when they pass

- **Status:** active on merge of its pull request. The first rebuild after that merge is the trial (see "Not verified").
- **Who decided what:** the owner (the co-maintainer), 2026-12-24, in chat: approved the design with the workflow token
  instead of a GitHub App. The implementing session (Claude) worked out the details below.
- **Numbering:** checked on 2026-12-30 across all local and remote branches; the highest number in use was ADR-0301.
- **Amends:** ADR-0168 (decision 2, when the rebuild starts and how it merges) and ADR-0236 (section "Generated
  views"). It is step 6 of issue [#797](https://github.com/TUBS-IVS/eqasim-bs/issues/797) without the App of step 3.

## Context

- Since 2026-12-12 `main` requires three checks. GitHub creates the runs of a pull request that the workflow token
  opened or updated in a state that waits for a person's approval (ADR-0236). Pull request #815 was opened on
  2026-12-16 and was still open on 2026-12-24 without a single check: every merge renewed it and asked for a new
  approval.
- GitHub documents one way around this for the workflow token: "`workflow_dispatch` and `repository_dispatch` events
  always create workflow runs" ([GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token)).

## Decision

1. **The workflow starts `tests.yml` and `docs.yml` itself** on `bot/generated-views` by `workflow_dispatch` and
   requests GitHub's auto-merge. GitHub merges when the three required checks have passed.
2. **It runs after a green regression run on `main`,** not at the push. The suite then finds main's green result for
   the same inputs (ADR-0165) and is not computed again for the bot branch.
3. **A started documentation check is as strict as one on a pull request.** Its result counts for the same commit, so
   it compares with `origin/main` and runs both guards that need a base (views untouched, no secrets).
4. **On the bot branch the guard is reversed:** the documentation check fails when the branch changes anything outside
   `docs/generated/` (`--only-views`). Nothing else can reach `main` through a branch that merges without a person.
5. **The merge gate is not involved** (ADR-0237). `docs/generated/**` stays manual there.

## Rejected options

- **The token of the merge gate** (`MERGE_GATE_TOKEN`). Only the gate's script may see it; here a job that runs the
  generator would hold it.
- **A GitHub App.** It needs an organization owner and a key to look after. It remains the way if the trial fails, and
  it may still be needed for the merge queue of issue #797.
- **Exempting the views from the required checks.** That needs a bypass in the ruleset for everything the workflow
  token does.

## Consequences

- The views on `main` are behind for the length of the regression run plus the bot's own checks. The state shows as a
  D1 warning, as before.
- When the regression run on `main` fails, no rebuild starts. The next green run or a manual start catches up.
- A merge by the workflow token starts no workflow on `main` (as in ADR-0168), so there is no loop.
- The commit named in the auto-merge request is checked when the request is made, not at the merge. A person with
  write access could push to the bot branch afterwards. Decision 4 limits such a commit to the views, and the next
  rebuild overwrites it.
- If something is refused, the workflow run fails or the pull request stays open. Nothing merges unchecked.
- No model output changes.

## Not verified

ASSUMPTION, to be confirmed by the first rebuild after the merge: the ruleset counts checks of a run started by
`workflow_dispatch` for the pull request of the same commit, and it accepts an auto-merge requested with the workflow
token. If not, the pull request stays open as before.
