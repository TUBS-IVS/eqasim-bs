# ADR-0274 · 2026-12-21 · The Claude PR review samples data tables and runs the deep tier on Fable 5.2

- **Status:** active
- **Who decided what:** the owner (the co-maintainer), 2026-12-21, in chat: asked what the review costs and how it gets
  cheaper at equal or better quality, then approved the three changes below (the sampling rule with the run-artifact
  tables left out of the diff, Fable 5.2 on the deep tier, CSV tables as supporting paths). He postponed a replay
  measurement on past pull requests, and with it every change that trades quality for cost (see "Rejected options").
  The implementing session (Claude) chose the wording of the prompt and the exact paths.
- **Numbering:** ADR-0274 is the next free id. Checked on 2026-12-21 across all local and remote branches: the highest
  record on `main` is ADR-0272, and the branch `feature/i842-results-page` (PR #852, open) holds ADR-0273.
- **Relates to:** ADR-0171 (rounds), ADR-0175 (three tiers), ADR-0176 (the central repository), ADR-0181 (no cost in
  any output), ADR-0237 (the merge gate waits for the review).

## Context

All counts below were taken on 2026-12-21 from what the review itself publishes: the run records and findings records
of its runs (the artifacts `claude-review-cost-*` and `claude-review-findings-*`), the state block of its summary
comment on each pull request, and the gate's decision line in the job log. No cost is quoted here (ADR-0181); the cost
is in the Anthropic Console.

- **An incomplete round can make the next push a whole review again.** A round whose result says
  `coverage_complete: false` does not move the reviewed commit (ADR-0171; "Rounds" in the central
  `docs/how-it-works.md`). While no round of a pull request is complete, every push is read as a whole pull request
  again, under the first-round rules, not as an interdiff.
- **The model samples long data tables, and says so.** Since the central v1.5.0 (2026-11-12) 233 rounds called the
  model (39 deep, 115 full, 79 light). 22 of them ended incomplete (10 deep, 11 full, 1 light). The summaries of the
  deep and full ones name the same cause: code, tests, documentation and manifests were read in full, the rows of long
  CSV or JSON tables were sampled and searched (PR #649, #669, #757, #820, #653, #661, #671, #673, #824).
- **What that led to.** 15 later rounds were whole reviews after an incomplete round (7 deep, 8 full). PR #649, #669
  and #757 each got three whole deep reviews and PR #653, #661 and #673 three whole full reviews; these used up
  `rereview.max_rounds`, so on those pull requests no round checked a fix against the interdiff.
- **Where the table rows are.** In the 54 pull requests looked at (the 49 with a deep round and five of the full ones
  above), 340,170 changed lines were in CSV, JSON, text or log files outside the ignored paths: 76 % under
  `docs/runs/artifacts/`, 23 % under `eqasim-data/data/braunschweig/`.
- **What the review finds in tables.** Of 504 findings in the findings records, 290 are on Python files, 115 on YAML,
  88 on Markdown, 6 on PowerShell, 3 on CSV and 2 on JSON. The three CSV findings are two missing or wrong provenance
  headers and one unit that a later stage misreads; one of the three is on a table under `docs/runs/artifacts/`.
- **Why a run is deep.** Of 61 deep decisions read from the gate logs, 45 name the size of the change (44 times 1000
  changed lines or more, once 25 files or more), seven the number or the changed lines of structure files, and nine a
  structure file that was added, deleted or renamed (five of those nine changes were also large).
- **The deep tier is the larger part of the review's cost** (Anthropic Console, December 2026 to the 21st; ADR-0181
  keeps the amount out of this record). Anthropic lists Fable 5.2 at 20 % less per token than Fable 5.1, input and
  output alike (Anthropic model price list, read on 2026-12-21 from the Claude API reference shipped with Claude Code,
  table of 2026-11-03).

## Decision

1. **A sampled data table counts as read.** `.github/claude-review-prompt.md` tells the model that the rows of a long
   machine-written data table in the diff (a CSV or TSV table, a JSON array of records, a log) count as read when it
   read the header, sampled the rows and checked the table with targeted searches. The prompt states this as the one
   exception to reading every line. The summary names the sampled tables, or their folders when there are many. JSON
   and YAML files that hold configuration, verdicts or provenance are not data tables and are read in full.
   `coverage_complete` is false when part of the code, configuration, tests or documentation in the diff was skipped,
   or when a data table was left without reading its header and sampling it.
2. **The CSV tables of run artifacts are left out of the diff.** `ignored_paths` gains
   `docs/runs/artifacts/**/*.csv`. The files stay in the checkout, and the prompt tells the model to open one when a
   finding depends on it, for example to check a figure a run manifest quotes.
3. **CSV tables are supporting paths.** `supporting_paths` gains `**/*.csv`: their changed lines and files no longer
   count towards the deep tier's size thresholds. They still count for the full tier and are still in the diff.
4. **The deep tier runs on `claude-fable-5-2`** instead of `claude-fable-5-1`. The effort stays `xhigh` on every tier
   (the owner's choice of 2026-11-04).

## Why nothing is hidden

- The summary comment of every round names the tables the model sampled, so a reader sees what was not read line by
  line. Before this change the same sampling happened; it was reported as an incomplete round.
- The review step logs the files it leaves out of the diff by count and path ("The review run and the posting" in
  the central `docs/how-it-works.md`), and the gate's reason names the share of supporting files.
- Only the tables of run artifacts leave the diff. Of the 1,897 files under `docs/runs/artifacts/` at `main`
  3db7e2ea7, 660 are CSV; the 302 Python and 75 shell scripts, the 66 YAML files, the 44 Markdown files and the 352
  JSON files stay in the diff. Verdicts, provenance records and summaries among the JSON files are read in full; a
  JSON array of records may be sampled like a table (decision 1).

## Rejected options

- **Leave all of `docs/runs/artifacts/` out:** the scripts and the verdict and provenance files there say how a run
  was produced and what it proved; they are what a review of a run manifest needs.
- **Leave the reference tables under `eqasim-data/` out:** they are inputs of the model, a wrong value there is a
  defect, and two of the three CSV findings were on such tables. They stay in the diff and are sampled.
- **Narrow `structure_paths`:** only eight of the 61 deep decisions rest on the structure paths alone, that is on a
  change that was not also large: four of the nine structure-file events and four of the seven decisions by the number
  or the changed lines of structure files.
- **Lower the effort, run the deep tier on the full tier's model, or run the full tier on a smaller model:** each
  trades quality for cost, and the run records cannot tell by how much: the mix of runs changed with v1.5.0, so the
  rounds before and after are not comparable. A replay of past pull requests under each setting would measure it
  (the 450 findings their authors answered `Fixed` are the reference); the owner postponed that measurement.
- **The Batch API:** a review is a loop of tool calls, which a batch request cannot run.
- **Shorten long data tables in the diff file itself** (header, first rows and a row count): the cleaner fix, because
  the model would then read the whole file it is handed. It changes the central script and needs a release of
  TUBS-IVS/claude-pr-review; the prompt rule above works without one.

## Consequences and limits

- **Tier decisions, replayed without a model call.** The first deep round of each of the 49 pull requests with a deep
  review was classified again by the central `classify` (v1.5.0) on the commit that round read, once with the config
  of `main` 3db7e2ea7 and once with this one. Twelve of them are full-tier changes with `main`'s config already (they
  ran before `supporting_paths` existed). Of the other 37, one changes: PR #841 goes from deep to full (4,199 changed
  lines in 21 files, 3,909 of them in supporting files instead of 1,274). The other 36 stay deep, so decision 3 is a
  small step.
- **How much leaves the diff.** In the final state of the 54 pull requests looked at, 18 changed CSV tables under
  `docs/runs/artifacts/`: 217,109 of 515,778 changed lines outside the paths ignored so far (42 %), most of them in
  PR #673 (175,674 lines), then #649 (9,850) and #667 (7,928).
- **No review has run on this configuration yet.** The API credit balance was empty on 2026-12-21 (the run on PR
  #850 failed with "Credit balance is too low"), so the effect on rounds and findings is expected, not observed.
- **Whether the model follows the exception is not known yet.** The central script still tells it to read all of the
  diff file (`diff_block`), and the description of `coverage_complete` in `FINDINGS_SCHEMA` still says "true only if
  the whole diff handed in was read". The prompt names both and states the exception; the share of incomplete rounds
  in the next run records shows whether that is enough. If it is not, the central texts need the same exception.
- **The merge gate (ADR-0237) sees three changes.**
  - More rounds count as complete. A pull request that touches `review_required_paths` needs a complete round on its
    head commit, so one whose tables were only sampled can now merge without a person; before, such a round was
    incomplete and a person merged.
  - A push that changes only CSV tables under `docs/runs/artifacts/` gets no review round, like a push of any other
    ignored file. On a pull request that touches `review_required_paths` the merge gate then keeps waiting for a
    complete round on the head commit, until another push, the force label or a person's merge. A push that also
    changes the run manifest or a script is reviewed as before.
  - A pull request that changes nothing but such tables gets no review at all and, as a documentation change, can
    merge without a person.
- **A defect inside a run-artifact table can be missed** when nothing in the diff points the model to it, for
  example a missing provenance header (one such finding so far). The scripts that write the tables and the manifests
  that quote them are still in the diff.
- **Fable 5.2 may use a different number of tokens per review.** ASSUMPTION: about the same as Fable 5.1, so the
  lower price per token lowers the cost of a deep run. Anthropic notes that this does not hold on every workload; the
  Console shows it after the first deep runs.
- **Not changed here:** a forced review and a push review of the same pull request minutes apart both read the whole
  pull request (PR #810, 2026-12-15); that is the central queueing rule (one concurrency group per label event).

## Evidence

- `.github/claude-review.yml` (`ignored_paths`, `supporting_paths`, `tiers.deep.model`) and
  `.github/claude-review-prompt.md` on this branch.
- The pull requests named above: their summary comments hold the rounds (tier, complete or not) and name the sampled
  tables.
- `docs/how-it-works.md` and `CHANGELOG.md` of TUBS-IVS/claude-pr-review at v1.5.0 (rounds, the reviewed commit,
  `supporting_paths`, `ignored_paths`).
