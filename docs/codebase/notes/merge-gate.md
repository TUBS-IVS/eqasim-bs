# Merge gate (automatic merges of low-risk pull requests)

Why it exists, what was rejected and what it cannot guarantee:
[ADR-0237](../../decisions/ADR-0237-a-model-free-merge-gate-merges-low-risk-pull-requests.md).
This note says how to work with it.

## What it does

The workflow `Merge gate` evaluates a pull request after every finished check or review run, and when it is
dispatched by hand with the pull request's number (needed after an edited description or a removed label,
ADR-0237). It writes its decision, with the reasons, to the job summary:

- **manual**: a person merges, as before. The summary names the files or the condition that made it manual (also:
  the author has no write access to the repository).
- **automatic, waiting**: a required check has not passed on the head commit, a workflow run for it is still
  unfinished, the newest run of `Model handbook` for it failed or was cancelled, the review has not read the head
  commit or holds an open finding, another review thread is unresolved, a person requested changes, or the branch
  conflicts with `main`.
- **automatic, ready**: the gate merges the pull request in that run, at the commit it evaluated, and says so in one
  comment on the pull request.

The gate keeps nothing between runs. A later commit is simply evaluated again on its own checks and review.

## The three files

| File | Holds |
|---|---|
| `.github/merge-gate.yml` | The rule: automatic paths, the exceptions inside them, the packages checked for importers, the paths that need a review round, the required checks, the required description section, the manual label, the review workflow, the merge method. |
| `scripts/merge_gate.py` | The decision (`manual_reasons`, `externally_used`, `waiting_reasons`) and the calls to GitHub (`evaluate`). Standard library and `gh` only. |
| `.github/workflows/merge-gate.yml` | The triggers; runs the script from `main` with the token. |

## Rules for maintainers

- **Change the boundary in `.github/merge-gate.yml` only**, in a pull request a person merges (the file is a manual
  path). A path the rule does not name is manual; add a path to `automatic_paths` only when a change there cannot
  alter model results or the checks themselves.
- **Keep the rule file in its simple form**: comment lines on their own, `key: "text"`, and `key:` followed by
  `  - "text"` items. The gate reads it without a YAML library and fails on any other line.
- **What other code depends on inside the post-simulation packages is manual**, without any list: the gate finds the
  importers on `main`. That covers the imported file, other files in its directory that are no Python (a table it may
  read), and a new file that would be imported in its place. To make such a file automatic, remove the import, not
  the check. Importers under the top-level directories of `import_guard_ignored_roots` do not count; the scripts a
  production launch executes must not import these packages, which a test pins (ADR-0237, amendment 2026-12-14).
- **A model input does not belong under `docs/`.** Where one lives there, it must be an exception in `manual_paths`;
  `tests/test_merge_gate.py` fails when model code names a path under `docs/` that is neither an exception nor
  reviewed as no input. The same file fails when a config alias puts a post-simulation module in the place of a
  model stage.
- **`required_checks` must name the required checks of the ruleset on `main`.** When a required check is added,
  removed or renamed there, change the list in the same step.
- **To keep one pull request manual**, add the label `merge:manual`.
- **To see why a pull request did not merge**, open the newest `Merge gate` run, or run
  `python scripts/merge_gate.py evaluate --repo TUBS-IVS/eqasim-bs --pr <number>` (report only; needs `gh`).
- **To evaluate again** after editing the description, removing the `merge:manual` label, resolving a review thread
  by hand or a person's review (none of these wakes the gate), dispatch the `Merge gate` workflow with the pull request number.
- **Answer review findings as before** (`Fixed ...` / `Rejected: ...`, [claude-pr-review](claude-pr-review.md)).
  After rejecting a finding, resolve its thread by hand and dispatch the workflow, or merge by hand.
- **A pull request can wait although nothing is wrong with it.** The ADR lists these states and what clears each
  ("States that stay with a person although the change is automatic"); merging by hand is always possible.
- **The workflow must never check out a pull request's code**, put an event value into a shell line, or gain a step
  that installs or runs anything but the script: it runs with a secret for untrusted content.
  `tests/test_merge_gate.py` pins this.
- **The token** is the secret `MERGE_GATE_TOKEN` of the environment `merge-gate`, whose deployment branch rule admits
  `main` only (contents: write and pull requests: write on this repository). It must not be the workflow token, and
  not a repository-level secret, which a workflow on any branch could read. Never write it into the repository
  ([secret-scan](secret-scan.md)).
- **To switch the gate off**, remove the token (the gate then only reports) or delete the workflow. Nothing else
  needs undoing.
