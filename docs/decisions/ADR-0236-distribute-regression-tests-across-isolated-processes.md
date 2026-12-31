# ADR-0236 · 2026-12-12 · Run the Windows and Linux regression suites in parallel by default

## Status

Active on merge of [PR #791](https://github.com/TUBS-IVS/eqasim-bs/pull/791) for [issue #786](https://github.com/TUBS-IVS/eqasim-bs/issues/786). This refines how CI produces the platform checks in ADR-0150 and preserves identical-input reuse under ADR-0165.

## Context

The time to the last required pull request check includes the queue, environment setup,
test execution, report validation and the separate documentation check. The serial
Windows job set that time in the paired measurement below. Running more jobs alone
also repeated environment setup and expensive test fixtures.

## Decision

Use four Windows runners and two Ubuntu runners on pull requests and pushes to
`main`. Each runner prepares one locked environment and starts four independent
processes through `scripts/run_tests.py`. The process layout changes only CI.
The local verification command and opt-in boundary for pipeline tests stay the same.

An Ubuntu planning job hashes the checked-out tree once and looks up separate Linux
and Windows green markers. Only an exact match for a platform skips its matrix.
The marker key names the tested platform even when its report is verified on Ubuntu.
The two required platform jobs run even if planning or execution fails. They accept
only successful verification of every expected report, a successful serial run or
an explicit hit for that platform. Only completed, green runs can publish a marker.

In **Actions**, select **Unit and integration tests**, then **Run workflow**.
Select `serial` for one process per platform. Check `full_run` to force either
layout to execute even for already verified inputs.

### Generated views

Amended by [ADR-0302](ADR-0302-the-views-workflow-starts-its-own-checks-and-merges.md): the workflow runs and reports the checks itself and merges, so nobody approves its pull request.

This amends the immediate bot merge in decision 2 of ADR-0168. The required
checks on `main` also apply to `bot/generated-views`. The workflow still
rebuilds and strictly checks the views. It leaves the bot PR open for a
maintainer to approve its workflows and merge the verified head. GitHub
[requires approval for PR runs created through the workflow token](https://docs.github.com/en/actions/concepts/security/github_token).
This preserves the existing token permissions. The [merge instructions](../codebase/notes/merging-main.md)
cover absent checks and updates to an open bot PR.

## Rationale

Partition whole files using per-platform [serial timings](https://github.com/TUBS-IVS/eqasim-bs/actions/runs/48982412761).
Each process collects its own files. Group consumers of expensive session fixtures,
cap numerical library threads in each process and give each process separate
pytest cache and report paths. Local checkout evidence has a single writer, so CI
workers leave it alone. The aggregate JUnit reports and verified manifests supply
the hosted evidence.

## Consequences

The platform jobs verify the expected file partition, run, attempt, commit,
exit codes, report digests and case counts. A missing, cancelled or failed group
cannot supply a green result. After a partial rerun, reports from an earlier
attempt cannot satisfy this check. Rerun all jobs to regenerate the complete set.
The planner reports files assigned the median and obsolete rows. When unmeasured
files reach one average worker's share, Actions warns once per platform. This
threshold only concerns load balance. Every discovered test file still runs.

To refresh `scripts/ci_test_weights.csv`, force a serial run and download both
platform JUnit reports from that run. For each test file, sum its testcase
`time` values including fixture setup. Convert seconds to integer milliseconds
after summing and write the `windows_ms` and `linux_ms` columns in path order.
Keep measured zeroes. Leave unmeasured files out and update the source run link
in `scripts/ci_test_shards.py`. Compare serial and parallel reports per platform
with `scripts/compare_pytest_junit.py` when changing the layout.

## Evidence

With the same head `ece3ce24`, base `ba218477`, runner images and warm environment
caches, the [serial reference](https://github.com/TUBS-IVS/eqasim-bs/actions/runs/49004143382)
took 16 min 4 s from the PR event to the last required check. Three parallel runs
took [3 min 56 s](https://github.com/TUBS-IVS/eqasim-bs/actions/runs/49005868628),
[3 min 41 s](https://github.com/TUBS-IVS/eqasim-bs/actions/runs/49006388151) and
[4 min 9 s](https://github.com/TUBS-IVS/eqasim-bs/actions/runs/49006829204).
Median total runner time including documentation was 19 min 19 s, compared with
25 min 46 s serially. The pilot forced regression execution before introducing
the shared marker lookup. These timings exclude cold environment installation.

All 15,089 JUnit records per platform matched the serial run by test identity,
multiplicity, outcome and skip reason. Windows skipped 408 cases and Linux 378.
Both excluded four opt-in pipeline tests. These comparisons concern the executed
tests and their outcomes. They do not measure line coverage.
