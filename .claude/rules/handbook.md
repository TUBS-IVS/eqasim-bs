---
paths:
  - "docs/handbook/**"
---

# Model handbook (path-scoped rule)

Claude Code loads this file when a file below `docs/handbook/` is read or edited. It names where each rule lives; it
repeats none of them.

- **How to work on the handbook:** `docs/codebase/notes/model-handbook.md` (modules, building, "Something new in the
  model", "Reading a chapter again", "A number", "A figure", "A table from a run").
- **Style of texts and figures:** `docs/codebase/notes/text-and-figure-style.md`.
- **Format of a chapter and of a part:** `braunschweig/documentation/handbook/chapters.py` (`SECTIONS` and the key tables).
- **Marks of a text** (`[[n:...]]` and the others): `MARKS` in `braunschweig/documentation/handbook/numbers.py`.
- **Bindings of a number** (where a value comes from, how it is shown): the docstring and `FORMS` of the same file.
- **Acceptance of a chapter:** section 12 of `docs/superpowers/specs/2026-12-23-model-handbook-design.md` (a local file
  of the design, not committed); a pull request that adds or rewrites a chapter carries that list with the evidence.
- **What the checks demand:** `python -m braunschweig.documentation check` (H1 to H6); every message names the file to
  change.
