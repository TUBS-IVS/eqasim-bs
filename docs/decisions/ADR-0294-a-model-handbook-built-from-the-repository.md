# ADR-0294 · 2026-12-24 · A model handbook built from the repository, with texts that are marked when they are behind

- **Status:** proposed. The kind of documentation (decision 1) was chosen by the maintainer; how the texts stay current (decision 2) was proposed with it and is confirmed by merging this record.
- **Numbering:** ADR-0293 is the highest on `main` and in every local worktree and branch (checked on 2026-12-24).
- **Issue:** #884.
- **Related:** [ADR-0077](ADR-0077-model-registry-and-documentation-system.md) (the registries the site reads), [ADR-0237](ADR-0237-a-model-free-merge-gate-merges-low-risk-pull-requests.md) (who merges), [ADR-0165](ADR-0165-generated-views-merge-by-rebuild-and-ci-reuses-a-green-regression-for-docs-only-changes.md) (which paths change the regression input key).

## Context

The registries, decision records and run manifests say what the model does and why, one record at a time. A reader who wants to understand an area as a whole, for example the fleet, has to assemble it from many records. Explanations written for that reader age as the code changes, and nobody notices.

## Decision

1. **The explanation is a website built from the repository.** One chapter per model area, written in files below `docs/handbook/`, with the generated lists of the registries between the paragraphs. The tool is Sphinx with the Furo theme, as on eqasim.org. Text goes through pull requests like code.
2. **A text that is behind is marked, never blocking.** The documentation check names the chapters and parts whose code, settings or tables a branch changes, and the author corrects the text or records that nothing has to change. A chapter shows on its page which merges of `main` it does not reflect yet. Check H6 only warns.
3. **A person merges every change below `docs/handbook/`.** No chapter text goes public that nobody has read.

How the pieces work (workflow, checks, commands, acceptance of a chapter) is in [the handbook note](../codebase/notes/model-handbook.md).

## Rationale

- **Why a site.** Search, formulas, filterable tables and an interactive map need a built site, and a reader of a chapter should not need the repository. The text stays reviewable because it is committed.
- **Why marked and not blocked.** A rule that blocks a pull request until the affected chapter changed fires on most merges. The designer measured it on 23 December 2026 on the last 150 merges of `main`: 74 touched the code of at least one chapter, 37 of three or more. That measurement is not reproduced in a committed file. A blocking rule would be answered by empty commit lines, which tell the reader nothing. A marked text is visible and stops nobody.
- **Why the history decides.** Whether a chapter reflects a merge is read from the commits (a change of the chapter folder or a line `Handbook-checked: <chapter>`), not from a "last checked" line in a file, which parallel branches would change at the same time.

## Rejected

- **A GitHub wiki.** Quick to set up, but its text bypasses pull requests, nothing in it is interactive, and search engines index it only for repositories with many stars.
- **An AI service that documents the repository** (such as DeepWiki). No effort, but the text is unchecked and has no figures or data of its own.
- **A blocking check** that requires a change of the affected chapter or a stated reason for every pull request. See the measurement above.
- **An AI that rewrites the affected text at every merge.** Always current, but every merge becomes a full session, and text that nobody read would go public. Catching up open merges in batches, by a person or a scheduled job that opens a pull request, stays possible within decision 2 and is tracked in #884.

## Consequences

- A chapter can be behind for some time, and the page says so.
- Chapter text, pages, styles and scripts are excluded from the regression input key, as the decision records are. The tables in `docs/handbook/data/` are not, because a regression test reads them.
- The workflow `Model handbook` builds the site and keeps it as an artifact. Publishing it is a later step with its own decision on the imprint and the privacy notice.

## Evidence

- Issue #884 and the pull requests that carry it.
- `.github/workflows/handbook.yml`, `.github/merge-gate.yml` (manual path `docs/handbook/**`), `scripts/regression_input_key.py`, `tests/test_handbook_workflow.py`.
- `braunschweig/documentation/handbook/`, the checks H1 to H6 and `docs/codebase/notes/model-handbook.md`.
