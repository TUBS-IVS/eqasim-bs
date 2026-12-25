# ADR-0237 · 2026-12-13 · A model-free merge gate merges low-risk pull requests

- **Status:** active
- **Who decided what:** the owner (the co-maintainer), 2026-12-13, in chat: small pull requests should merge without any
  click, the proposed boundary is fine as a start, and waiting for the Claude review without making it a required
  check is fine. The implementing session (Claude) designed the mechanism below. Two end reviews and one outside
  review shaped decisions 2 to 6; the second end review replaced the first mechanism, a standing auto-merge request
  (see "Rejected options"). The pull request of this record lists their findings. The second maintainer has not
  agreed to the boundary yet; issue [#797](https://github.com/TUBS-IVS/eqasim-bs/issues/797) holds that open point.
- **Numbering:** ADR-0237 is the next free id. Checked on 2026-12-13: the highest record on `main` is ADR-0236, and no
  open pull request adds a higher one.
- **Relates to:** ADR-0150 (CI is the regression gate), ADR-0168 and ADR-0236 (generated views, required checks),
  ADR-0171 and ADR-0175 (the Claude review's rounds and tiers).
- **To reverse:** delete `.github/workflows/merge-gate.yml`, or remove the secret `MERGE_GATE_TOKEN`. The gate holds
  no state, so nothing is left behind.

## Context

- Since 2026-12-12 `main` requires three checks (both regression platforms, the documentation check). Every merge is
  still a click by a maintainer, also for documentation, tests and post-simulation analysis.
- GitHub's own auto-merge does not fit: it merges as soon as the REQUIRED checks pass, which can be before the
  advisory Claude review (`docs/codebase/notes/claude-pr-review.md`) has finished, and it stays enabled when a person
  with write access pushes a later commit that adds a model change.
- Events caused by a workflow's own token start no workflow run for a push. A merge on behalf of that token would
  start neither the regression run on `main` nor the rebuild of the generated views.

## Decision

1. **Two classes, decided without a model.** A pull request is *automatic* only if it passes every condition of
   `manual_reasons` in `scripts/merge_gate.py`: every changed file is in the automatic paths of
   `.github/merge-gate.yml` and none is an exception, it comes from a branch of this repository, targets the default
   branch, is no draft, does not carry the manual label, and its "Behaviour change?" section holds text. Its author
   must have write access (`evaluate`): anyone can open a pull request between two branches of a public repository,
   and only a person who could merge by hand may have a merge done for them. Everything else is *manual* and merges
   as before, by a person. The rule is an allow-list: a path it does not name is manual.
2. **The starting boundary is an ASSUMPTION** taken from the paths the owner's post-simulation pull requests
   touched, not from a measurement of which changes are safe. The lists live in the rule file only. The reviews
   narrowed the first boundary, which held model inputs and model code:
   - model inputs kept under `docs/` are exceptions, and a test fails when model code names a new one;
   - under `tests/` only Python files are automatic. Fixtures and data can be pinned expected outputs, and a
     configuration file there can switch tests off;
   - what code outside the post-simulation packages depends on inside them is manual (`ExternalUse` in
     `scripts/merge_gate.py`, computed on `main` at every evaluation, so no list is kept): a file that code imports,
     directly, through another file of the packages or by its name in a string; a file of another kind in the
     directory of such a module (a table it may read); and a new file that would take such a module's place on
     import. On 2026-12-13 these were 32 Python files (28 of `braunschweig/analysis`, 4 of `braunschweig/emissions`)
     and 10 other files beside them.
3. **An automatic pull request waits until it is ready** (`waiting_reasons`):
   - every check of `required_checks` has a run by GitHub Actions on the head commit and all its runs passed. The
     gate reads the checks itself; it does not rely on the ruleset, which a maintainer can switch off;
   - no workflow run for the head commit is unfinished. A check of a newer run on the same commit (a re-run, a
     reopened pull request) does not exist until the jobs it needs have finished, so the older run's success would
     be read in its place. The second review replayed #791 (closed and reopened on 2026-12-12) and found exactly that;
   - the newest run of the workflow `Model handbook` for the head commit, if there is one, did not fail and was not
     cancelled. The workflow cannot be a required check, because it has no run for a pull request that touches none
     of its paths. (Amended 2026-12-24, decided by the owner: before, a failed run held nothing.)
   - every run of the review workflow for the head commit has finished successfully. A review run also ends
     successfully when the review decided not to read the change (a draft, the round limit, a skip label). For the
     paths in `review_required_paths` the review's record must therefore show a complete round on the head commit
     itself;
   - the review holds no open finding. A finding is settled when the review's record marks it resolved (the review
     found it fixed) or when its thread was resolved on GitHub (a person accepted the answer). Of the last 40 merged
     pull requests on 2026-12-13, 22 had findings, and in 5 of them (#738, #744, #745, #759, #791) the record marked
     findings resolved while their threads were still open, so the thread state alone would have kept them waiting;
   - no other review thread is unresolved, no person requested changes, and the branch has no conflict.
4. **The gate merges in the run that found the pull request ready, and keeps no standing request.** Everything is
   read first; the merge is the last step and names the head commit that was read, so GitHub refuses it when the
   head has moved. The pull request is read once more just before the merge, so a label or a draft state set during
   the evaluation (about ten seconds) still holds. A run that fails, is cancelled or never starts merges nothing.
   GitHub's ruleset still applies to the merge. The gate runs for a finished check or review run; it does not run for
   an event that starts one, so that it does not act ahead of that run. (Amended 2026-12-14: it ran also for an
   edited description and a removed label through `pull_request_target`; that trigger was removed, see
   "Consequences".)
5. **The gate cannot be widened from a pull request.** Workflow, script and rule are read from `main`; all three are
   manual paths, and critical paths of the Claude review.
6. **The gate acts with a token of its own** (`MERGE_GATE_TOKEN`), never with the workflow token. The token lives in
   a deployment environment that only runs of `main` may use, and only the script step sees it (what the token must
   be: `docs/codebase/notes/merge-gate.md`, "The token"). That job runs
   no code but the checkout action, pinned to a commit, and the script, which uses the standard library only: the
   rule file is therefore restricted to a form the script reads without a YAML library. Without the token the gate
   only reports its decision.

## Rejected options

- **A standing auto-merge request by the gate** (the first mechanism, never on `main`): the gate enabled GitHub's
  auto-merge once the review had finished, marked the request as its own, and withdrew it when the pull request no
  longer qualified. Each review found another way for the withdrawal to be lost (a displaced run, any error before
  the last step, an expired token), and a lost withdrawal merges. It also merged at once, without any check, on a
  switched-off ruleset. With no standing request these defects have nothing to act on.
- **Make the Claude review a required check.** Every pull request would then wait for it, and a missing API key or an
  exhausted budget would block every merge, also the manual ones. The review was kept advisory on purpose.
- **Code owners with a required code-owner review for the manual class.** An author cannot approve their own pull
  request, so each maintainer's model changes would need the other's approval: a four-eyes rule nobody asked for.
- **A person enables auto-merge per pull request.** It is one click less than merging, not none, and it does not wait
  for the review or notice a later commit.
- **Merge with the workflow token.** No extra secret, but the resulting merge starts no workflow on `main`.
- **Count every mention of a module in a string as an import.** It made 71 files "used by other code" instead of 32,
  all through three sentences in help texts and a documentation pointer. Only a string that is a module reference
  as a whole counts.
- **Treat the `run:` list of a configuration as an importer.** The production overlay runs eight analysis stages.
  They are post-simulation outputs of that run; counting them would make most of the analysis manual. An alias that
  puts a post-simulation module in the place of a model stage is another matter, and a test fails on one.

## Consequences and limits

- **Not yet active.** The gate merges only once `MERGE_GATE_TOKEN` exists. Until then every decision is visible in
  the job summary of the `Merge gate` workflow and nothing changes.
- **Activation acts at once and for every author.** With the token set, the next event on a pull request that is
  automatic and ready merges it. That holds for pull requests of both maintainers.
- **Not tested end to end.** The decision ran report-only against the pull requests open on 2026-12-13 (#769 and #796
  ready, #766 waiting for two findings, seven manual), and the calls to GitHub ran against a fake. Not verified,
  because they need the token and the workflow on `main`: that a fine-grained token with these two permissions may
  merge; that the environment admits runs of the `workflow_run` trigger (its ref is `main`); that a merge by the token starts the workflows on `main`. Each of these fails closed: the run fails and nothing
  merges. Verified since: the workflow token may read an author's permission on the repository. Run 49179555122
  (`workflow_dispatch` on `main`, 2026-12-13, without the gate's token) classed #769 automatic and ready, which needs
  that read; the workflow declares the same token permissions for every trigger. Observed on 2026-12-14, after the
  token was set (13:46 UTC): the environment admits `workflow_run` runs (16 succeeded). Every one of them evaluated
  nothing, because the API's `head=OWNER:BRANCH` filter returns no pull request on this repository (a fork); the gate
  now filters the open pull requests itself. All 6 `pull_request_target` runs ended in `startup_failure` with no job.
  Probable cause, not confirmed: GitHub blocks `pull_request_target` by default in public repositories since
  2026-12-02 unless an Actions event policy allows it. The owner chose to remove the trigger rather than allow the
  event (allowing it would admit it for every workflow, 2026-12-14); an edited description or a removed label now
  needs a manual dispatch.
- **Every gate run is recorded as a deployment** to the environment `merge-gate`, which fills that list of the
  repository. That is the price of a secret only `main` can read.
- **A merge can be missed, never forced.** When the run after the last finished check fails, the pull request stays
  open until the next event or a manual dispatch of the workflow.
- **Some events do not wake the gate:** an edited description, a removed label, resolving a review thread by hand,
  and a person's review. Dispatch the
  workflow with the pull request number, or merge by hand.
- **The wait for a newer run is not airtight.** When a pull request is reopened and, within the seconds GitHub needs
  to create the new runs, someone dispatches the gate or a check run started before the close finishes, the gate can
  still read the older run's success. That commit
  had passed the checks before, against an older `main`.
- **States that stay with a person although the change is automatic:**
  - a finding the author rejected stays open in the review's record. The pull request becomes ready when its thread
    is resolved by hand; a rejected finding without a thread never does;
  - a head commit that is only a merge of `main` gets no review round (the review skips it as unchanged), so a pull
    request that changes code or tests waits after `git sync-main` until the review is forced with its label
    `claude-review`;
  - a failed or cancelled review run for the head commit (59 failed and 3 cancelled of 766 runs up to 2026-12-13)
    blocks until someone runs it again.
- **A fixed finding counts as settled on the review's word.** A person who disagrees inside that thread is not seen;
  the label `merge:manual` or a review that requests changes holds the pull request.
- **The gate reads the review's record** (`claude-pr-review:state`, schema 1 of TUBS-IVS/claude-pr-review). A record
  of another schema or shape counts as unreadable and the pull request waits; nothing merges wrongly.
- **The import guard reads Python source.** It does not see a module name built from separate strings, a file read
  from another directory than the module's own, or a configuration that names a module (except the alias test).
- **A tool may read a file under `docs/`.** The test that keeps model inputs out of `docs/**` covers pipeline code,
  not `scripts/`. One builder reads a run artifact there by default (`MODEL_LEVEL_DEFAULT` in
  `scripts/build_student_balance.py`); a change to that artifact reaches the model only when a person runs the
  builder and commits its output under `eqasim-data/`, which is manual.
- **`required_checks` repeats the ruleset.** A check added to the ruleset only is still enforced by GitHub, which
  then refuses the merge and the run fails visibly. A renamed check makes every automatic pull request wait.
- **Data-gated tests are not seen.** CI skips tests that need restricted data (ADR-0150). A post-simulation change
  whose only covering tests skip in CI is classed automatic all the same. Until a scheduled run on a machine with the
  data exists, the author's local run of those tests remains the only evidence, as before.
- **Documentation branches without a review.** The review skips a `docs/` branch that touches no critical path. Such a
  pull request, if it changes only documentation, merges with neither a review nor a click. That includes documents
  that state rules, such as `docs/codebase/TESTING.md`.
- **A branch need not be up to date.** The gate does not change that; the merge queue of issue #797 does. With a
  merge queue on `main`, the gate must add the pull request to the queue instead of merging it; that change belongs
  to that step.
- **The generated-views pull request stays manual.** Bringing it into the automatic class is step 6 of issue #797.
- **The repository option `allow_auto_merge`** was switched on for the first mechanism (step 1 of issue #797). The
  gate no longer uses it. It only offers maintainers the "Enable auto-merge" button.

## Amendment 2026-12-14 · tools under `scripts/` no longer make a post-simulation file manual

- **Who decided what:** the owner (the co-maintainer), 2026-12-14, in chat: the gate sends pull requests to a person too
  often, more automatic merges are wanted. The implementing session (Claude) measured the cause and chose the change
  below; the owner confirms it by merging this amendment's pull request.
- **Measured cause.** The import guard of decision 2 searched `scripts/` for importers. Of the 160 Python files of
  the three post-simulation packages, 33 were manual on `main` (2026-12-14, `externally_used`); 26 of them only
  because a tool under `scripts/` imports them (diagnostics such as `scripts/run_noise_bands.py` and
  `scripts/validate_bs_10pct/io.py`, target builders such as `scripts/build_participation_target.py`). Of the owner's
  last 31 pull requests, 7 were manual by the guard alone; 5 of them (#764, #767, #768, #805, #806) become
  automatic with this change, #734 and #744 stay manual.
- **Decision.** `scripts` joins `import_guard_ignored_roots`. A tool there reaches the model only when a person runs
  it and commits its output to a manual path (`eqasim-data/`, `configs/`), the same argument "A tool may read a file
  under `docs/`" above makes. The scripts a production launch executes (`scripts/isolated_run.py` and the
  launcher, stale-stage and input-check scripts it runs, named by its constants) import nothing of the packages and
  no helper module under `scripts/`; a test in `tests/test_merge_gate.py` fails when that changes, and the scan for
  model inputs under `docs/` reads these scripts too. Still manual: 7 files that model code under `braunschweig/`
  depends on (`spatial.py`, `json_output.py`, `verbindungen_validation.py` of the analysis, four files of the
  emissions package).
- **Limit.** A changed analysis function can change what a builder writes the next time someone runs it. That output
  is reviewed when it is committed, in a manual pull request, but the reviewer sees the data change, not that the
  analysis change caused it.
- **To reverse:** remove `scripts` from `import_guard_ignored_roots` in `.github/merge-gate.yml`, delete the test
  `test_pipeline_runners_under_ignored_scripts_depend_on_no_post_simulation_file`, and drop the sentence on the
  launch scripts from the import-guard rule in `docs/codebase/notes/merge-gate.md`.
