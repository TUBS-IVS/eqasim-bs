# Contributing to eqasim-bs

This project is **research software**: correctness, reproducibility, traceability, and
clarity outrank speed. Codex starts with [AGENTS.md](AGENTS.md); Claude continues
to use [CLAUDE.md](CLAUDE.md). This file is the practical workflow contract for
humans and AI agents alike.

## The one canonical feature workflow

Every non-trivial feature/fix follows the **same** loop. (For Claude sessions this maps
onto the `superpowers` skill chain, named in brackets.)

1. **Start** — check which skills/conventions apply before acting `[using-superpowers]`.
2. **Brainstorm** — agree the design first; write a spec to
   `docs/superpowers/specs/YYYY-MM-DD-*.md` `[brainstorming]`.
3. **Plan** — write a step-by-step execution plan to `docs/superpowers/plans/YYYY-MM-DD-*.md`
   `[writing-plans]`.
4. **Isolate** — work on a branch/worktree off `main`; parallel agents get **separate
   worktrees**, never one working dir `[using-git-worktrees]`. Every subagent dispatch
   names its model and the task's expected size per
   [subagent-budget](docs/codebase/notes/subagent-budget.md).
5. **Implement TDD** — red → green → refactor. New behaviour is **flag-gated, default-ON**
   with an explicit byte-identical **OFF-path test** `[test-driven-development]`.
6. **Verify** — follow the [required agent verification gate](docs/codebase/TESTING.md#required-agent-verification-gate):
   use the shared runner in the locked environment, run the affected tests locally
   (data-gated ones on a checkout with the data), let CI run the full suite on the PR,
   record evidence, and require both Linux/Windows CI checks before merge (ADR-0150).
   Linux validation is the norm, not a special case for import shadowing —
   a Windows-only pass is not evidence for data-gated goldens; compare SKIP counts,
   not only failures, per
   [linux-parity-testing](docs/codebase/notes/linux-parity-testing.md). Add the
   relevant real-data smoke when model changes require it
   `[verification-before-completion]`.
7. **Review** — request a review before merging `[requesting-code-review]`.
8. **Land** — open the PR **always with `gh pr create --repo TUBS-IVS/eqasim-bs --base main`**,
   written out (base = the fork, never the `eqasim-org/eqasim-bavaria` upstream; why not the
   old `git pr` alias: `docs/codebase/notes/issue-and-pr-conventions.md`); after merge, delete the branch + prune
   the worktree `[finishing-a-development-branch]`.
9. **Record** — update the **model registries** for what changed (new/changed stage →
   `docs/registry/stages/`, feature → `docs/registry/features/`, dataset →
   `docs/registry/data/` + `scripts/verify_braunschweig_inputs.py` + the record's `distribution` block),
   add an **ADR** (`docs/decisions/ADR-NNNN-*.md`) for any substantive decision, add a
   **run manifest** (`docs/runs/<run_id>.yml`) if a significant run happened, then
   `python -m braunschweig.documentation check` (0 FAIL; it also names the parts of the model handbook, `docs/handbook/`, to read again: correct them in the same branch or run `python -m braunschweig.documentation handbook checked <chapter>`). Never commit `docs/generated/*`:
   main's `generated-views` workflow rebuilds and commits them after the merge (ADR-0168). Update `SESSION_LOG.md` (local) and close the
   issue (no Project board: ADR-0208). See
   [docs/DOCUMENTATION_GOVERNANCE.md](docs/DOCUMENTATION_GOVERNANCE.md) for the full
   ownership model.

`/close` enforces step 9 at session end; where the maintainer's retro automation is installed
([agent-process-automation](docs/codebase/notes/agent-process-automation.md)), the record
checklist is injected after every PR and the session retro proposes what is missing. (`PROJECT_STATUS.md`, `PROJECT_BACKLOG.md` and
the `RUNS.md` ledger are retired pointer stubs — never write status/backlog/run rows there.)

## Branches & PRs

- Branch naming mirrors the issue type: `fix/` (Bug), `feature/` (Feature), `analysis/`
  (Analysis), `docs/` (Decision → the ADR, and documentation), `chore/` (Task), `test/`
  (test-only). Shape: `<prefix>/i<issue>-<slug>`, which is also the worktree name.
- PR title says what the change does and ends in `(#NN)` / `(closes #NN)`; the PR carries
  its issue's `step:`/`area:` labels (never `prio:`) and repeats the issue's `**Stages:**`
  line. Full rule:
  [docs/codebase/notes/issue-and-pr-conventions.md](docs/codebase/notes/issue-and-pr-conventions.md).
- **PRs and issues live only on the fork `TUBS-IVS/eqasim-bs`.** The GitHub web UI defaults
  a PR base to the upstream — always switch it there; on the command line use
  `gh pr create --repo TUBS-IVS/eqasim-bs --base main`.
- See open vs merged branches at a glance: `git branch-status`.
- Bring `main` into a branch with `git sync-main`: it merges, sets `docs/generated/*` to main's state and runs
  the documentation check (setup: `git config alias.sync-main '!python scripts/sync_main.py'`;
  [merging-main](docs/codebase/notes/merging-main.md), ADR-0165, ADR-0168).
- Auto-delete-on-merge is enabled; `main` requires a PR (admin override retained).

## Newly discovered work: fix it now, or issue it

**Quick fixes are fixed immediately, without an issue**: small and self-contained (one concern, a few files, about an
hour or less, no owner decision, no change to scientific results beyond correcting an evident bug). Bugs go through
`superpowers:systematic-debugging` (root cause first, failing test first); the fix lands on the current branch when it
belongs to the current work, otherwise on a small `fix/` or `chore/` branch whose PR needs no issue. When unsure, ask
"fix now or issue?". **Larger work gets an issue** - multi-step work, a design or owner decision, a change of model
behaviour or scientific results, missing data, or anything that cannot be done now:
**propose it first**, then open a GitHub
issue **in `TUBS-IVS/eqasim-bs`** with its native type (Bug / Feature / Analysis / Decision /
Task), one `step:*` and one or two `area:*` labels, and a `Stages:` line naming the registry
stage ids; the title reads `<stage or attribute>: <finding>`. The body opens with the
plain-language head — an `In short` line, `## Problem` as short bullets, `## Why it matters`,
`## Done when` — written in everyday words so it is understood in thirty seconds without
opening this repository; everything technical follows under `## Details`. The full rule is
[docs/codebase/notes/issue-and-pr-conventions.md](docs/codebase/notes/issue-and-pr-conventions.md).
Nothing incidental gets forgotten. Decisions graduate into an ADR under `docs/decisions/`.

## Non-negotiable rules (summary — see AGENTS.md or CLAUDE.md)

- **English** for all code/comments/docs/commit messages; German only in chat.
- **No silent fallbacks**: every fallback logs its primary-vs-fallback rate, and the primary
  path is tested. A high fallback rate is a bug signal.
- **No invented reference values**: a target/reference must trace to a committed source,
  else it is labelled `ASSUMPTION`. **Convergence is not validation.**
- **All parameters configurable** (no hard-coded paths/seeds/thresholds/CRS); **all outputs
  traceable**; **all inputs validated** (fail early with a clear message).
- **Never push without explicit confirmation.**
- Units explicit in names (`distance_meters`, `travel_time_seconds`); CSV columns snake_case.

## Running a smoke

```powershell
python scripts/run_synpp.py configs/fixtures/config_local_braunschweig.yml   # 1% local, conda env eqasim
```

See [docs/ONBOARDING.md](docs/ONBOARDING.md) for the full environment + run guide.

### After touching a PopulationSim control

Two layers, cheapest first (issue #282). Both are required before claiming a control works.

**1. Specification checks — seconds, no PopulationSim, no data:**

```powershell
python scripts/run_tests.py tests/test_control_fit_smoke.py -q
```

These run against the ACTIVE catalog and registry and catch the defects a real run would only
reveal hours in: categories that do not partition the seed universe (a person counted twice or
dropped from a total that is supposed to be partitioned), a `census_source` column that is
neither in the cell parquet nor produced by the aggregation map (PopulationSim fails with
`<field> not in index`), and a target table that is not normalised or misses a Kreis. The
reusable checks live in `braunschweig.analysis.population_validation.control_fit_smoke`.

**2. Numerical smoke — one Kreis, full control set:**

```powershell
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/smoke_kreis_control_fit.yml
```

Do NOT reach for a low `sampling_rate` to make this cheap: under `popsim_mid` the balancing
covers the FULL population regardless of the rate, which only trims the MATSim extract
afterwards. Shrinking the REGION is what reduces the work. The overlay runs Braunschweig only
and stops at `data.census.filtered` (population synthesis, no locations/trips/MATSim).

**Delete the smoke cache before any code-change comparison.** synpp hashes only a stage
module's own source; the helper surface rides on each stage's `validate()` token. Since
ADR-0136 that token covers the stage's whole static import closure, but it still cannot see
data files, dynamic imports or a stage without a `validate()`
(`docs/codebase/notes/synpp-helper-hash-audit.md`). A behaviour change outside the token does
NOT devalidate a warm cache, so an A/B on one silently compares two identical populations --
observed live on 2026-08-19, when the licence-floor and W_ZWECK fixes, one import level below
the token of that time, left the popsim stage hash byte-identical
(`docs/runs/smoke-control-fit-03101-v2-2026-08-19.yml`). `rm -rf` the run's cache directory
(never the shared `cache_shared` store) between the two arms of any code-change A/B.
