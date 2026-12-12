# Merging `origin/main` (`scripts/sync_main.py`, `git sync-main`)

Maintenance rules for bringing `main` into a branch, for the generated views on a branch, and for the CI reuse of
a green regression result. Why they exist, the measured conflict counts and the rejected options are in ADR-0165 and
ADR-0168; the verification duties
are in [TESTING.md](../TESTING.md#required-agent-verification-gate). Nothing here repeats those.

## Setup, once per clone

The config lives in the shared `.git/config`, so one setup covers every worktree of the clone:

```bash
git config alias.sync-main '!python scripts/sync_main.py'
```

The first run of `scripts/sync_main.py` registers the merge driver `generated-view` itself. Run the alias with
the project environment active (`documentation check` needs `pyyaml`; the script uses its own interpreter).

## Use

| Situation | Command |
|---|---|
| bring `main` in before opening the PR, or when GitHub reports a conflict | `git sync-main` |
| the `docs.yml` step "Generated views untouched" fails | `git sync-main` (also when already up to date), push |
| it stopped with "conflicts outside the generated views" (exit 2) | resolve, `git add <files>`, `python scripts/sync_main.py --finish` |
| the DAG check is too slow or synpp is missing | add `--no-dag` (CI's `docs.yml` uses it too) |

It merges, sets `docs/generated/` to the merged main's state and commits; when the branch is already up to date it
still resets views the branch changed itself. It refuses a working tree with uncommitted tracked changes and a merge
already in progress. It never pushes.
At the end it says whether the merge changed the regression inputs (CI then runs the full suite) or not.

## Rules

- **Never commit `docs/generated/*.md` on a branch** (ADR-0168). `documentation build` is for reading fresh views
  locally; afterwards `git checkout -- docs/generated` (or simply do not stage them). `docs.yml` fails a pull request
  that changes them (`scripts/check_generated_views_untouched.py`), and check `D1-generated` only WARNs about a stale
  view on a branch; with `--strict-views` it FAILs.
- **Main's `generated-views` workflow** rebuilds the views after every push to `main` and opens or updates
  the bot PR from `bot/generated-views` ([ADR-0236](../../decisions/ADR-0236-distribute-regression-tests-across-isolated-processes.md)).
  A maintainer checks the diff and selects **Approve workflows to run** in the PR merge box when prompted.
  Merge the bot PR only after the current Windows, Linux and documentation checks pass. Never edit the bot branch.
  If a new push to `main` updates the PR, check the latest head again.
- **Missing bot checks.** Check the approval banner, Actions runs and merge conflicts first. If the rebuild
  failed, fix its cause and dispatch the generated-views workflow on `main`. If the bot PR has no runs or
  approval prompt despite a successful rebuild, a maintainer can close and reopen that PR to trigger both
  workflows. Leave it unmerged while any required check is missing. Stale views show up as D1 warnings.
- **Never hand-merge `docs/generated/*.md`.** A branch from before ADR-0168 may still conflict there:
  `git sync-main` takes main's side; never pick a side by hand.
- **The views are LF everywhere** (`.gitattributes`). A clone that still has CRLF copies from before the rule
  shows them as modified once; `documentation build` (or `git checkout -- docs/generated`) clears it.

## CI reuse of a green regression result

- `scripts/regression_input_key.py` prints the key of a commit; `tests.yml` looks it up in the Actions cache
  before installing the environment and stores it after a green run. A hit prints a notice and skips the suite;
  the job stays green.
- **Changing `REGRESSION_EXCLUDED_PREFIXES`** needs an ADR. Before adding a prefix, prove that no regression-only
  test reads it; `tests/test_regression_input_key.py` holds the guards and their reviewed exceptions
  (`NOT_A_READ`, `IMPORTS_DOCUMENTATION_WITHOUT_READING`).
- **A new test that reads `docs/generated/` or `docs/decisions/`** belongs in `docs.yml`'s pytest list, or the
  guard fails.
- **Force a full run** with the workflow's `workflow_dispatch` and `full_run: true`, e.g. after a runner-image or
  conda-channel change, which the key does not cover.
