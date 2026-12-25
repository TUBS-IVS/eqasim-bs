# ADR-0296 · 2026-12-24 · The download guide is rendered from the dataset records

- **Status:** accepted (owner plan for the download guide, part 3).
- **Numbering:** checked across all branches and worktrees on 2026-12-24 with the status script of the plan; check id `D10` is free as well.
- **Issue:** #874.
- **Related:** [ADR-0168](ADR-0168-only-main-commits-the-generated-views.md) (generated views are built on main only).

## Context

A person who wants to run the model has to find out which inputs a way needs, where each one comes from and how to get it. The README held tables for this, and they drifted from the dataset records, which already hold provider, licence and the version the reference run read. Since task 3.1 a record can also hold a `distribution` block (route, account, numbered steps, the committed command that prepares a download, the version used, the day the steps were checked).

## Decision

1. **Input facts live only in the records.** The page `docs/generated/DOWNLOADS.md` (`render.render_downloads`) is rendered from them, for the three ways to run the model. It replaces the README tables; the README links to it. The block layout and how to add a dataset or record a new version: `docs/codebase/notes/download-guide.md`.
2. **No data is redistributed.** The page says where an input comes from and how to get it. Applying for access, creating an account and logging in stay with the person.
3. **Check `D10-download-guide`** (`checks.check_distribution_complete`) warns once per record that lists everything the page still lacks. It is WARN until the README tables are retired (task 3.9), where it takes the place of `D4` (the README mentions the dataset). Records that no pipeline reads are outside the page and the check.
4. **A view that main does not have yet is a warning on a branch.** A branch may not commit a generated view (ADR-0168), so the first branch that adds a page cannot satisfy the missing-view check. Check `D1-generated` now treats a missing view like a stale one: WARN on a branch, FAIL with `--strict-views` after main's rebuild.

## Consequences

- The page is only as complete as the records. Many records still lack steps or a recompute statement; the page shows what exists and says when steps are not tested yet, and `D10` lists the gaps.
- A person who wants to know why a dataset is on the page follows the link to its record.

## Rejected

- **A second hand-written list** (README or guide): it drifts from the records, as the README tables did.
- **A data mirror:** licences differ, and the providers replace files, so a mirror would turn into a second owner of the data.
- **Automatic log-in or application:** accounts and agreements belong to the person.
- **Committing the page on the branch:** ADR-0168 keeps generated views on main.
