# Model handbook: how to work on it

The handbook describes the model in one chapter per model area. It is built from files below `docs/handbook/`
and from the records of the registries; issue 884 is the umbrella. This note names every module of
`braunschweig/documentation/handbook/` with one line on what it does (check R9 reads it), and a new module gets its
line in the pull request that adds it.

## Modules

`braunschweig/documentation/handbook/` imports the standard library and PyYAML only, except `sphinx_ext.py` and the
modules of `tables/` that make tables.

- `braunschweig/documentation/handbook/__init__.py`: the paths and addresses of the handbook and the five groups of
  the start page.
- `braunschweig/documentation/handbook/chapters.py`: reads and validates `docs/handbook/chapters/<area>/chapter.md`,
  the part files beside it and `docs/handbook/pages/`; a wrong file becomes a `Problem`, never an exception.
- `braunschweig/documentation/handbook/checks.py`: the checks of the handbook, called as one function from
  `braunschweig/documentation/checks.py`; H1 (chapters and parts), H2 (numbers in the texts), H3 (names), H4
  (completeness), H5 (tables) and H6 (texts that may be behind, always a warning).
- `braunschweig/documentation/handbook/numbers.py`: binds a name in a text, `[[n:name]]`, to its source, checks the
  relations a sentence rests on and finds numbers that are typed into a text. The kinds of sources are listed in its
  docstring, the forms a value is shown in are `FORMS`, the marks of a text are `MARKS`, the names with digits every
  text may use are `COMMON_NAMES`.
- `braunschweig/documentation/handbook/assignment.py`: which chapter and which part a file, a setting or a data set
  belongs to, from the records and the heads of the chapters. The rules are in its docstring.
- `braunschweig/documentation/handbook/history.py`: reads the merges of `origin/main` and the lines
  `Handbook-checked: <chapter>` in them, and says which merges a chapter does not reflect yet. An incomplete history
  is an error (`HistoryError`), never an empty list.
- `braunschweig/documentation/handbook/cli.py`: the commands `python -m braunschweig.documentation handbook ...`.
- `braunschweig/documentation/handbook/issues.py`: reads the open GitHub issues with an `area:*` label for the known
  problems and assigns them to chapters. An incomplete or empty answer is an error (`IssuesUnavailable`), never an empty list.
- `braunschweig/documentation/handbook/text.py`: the text of a page: `inert` shows text of others as typed, `public` replaces paths of
  single machines, the name of the run server and e-mail addresses, `Linker` turns record text into Markdown with links.
- `braunschweig/documentation/handbook/site.py`: the facts all page builders share (records, chapters, settings of the composed
  production configuration, the merges of main, read at first use) and `SitePage`, the type of a finished page.
- `braunschweig/documentation/handbook/record_pages.py`: writes the pages of features, calculation steps, data sets, decisions
  and runs, their index pages, the settings page and the page of known problems.
- `braunschweig/documentation/handbook/chapter_pages.py`: writes the page of a chapter: its text with the marks replaced, the
  generated sections between, and every gap in its place.
- `braunschweig/documentation/handbook/build.py`: writes all pages and the menu as Markdown, resolves the links inside the
  site and calls Sphinx.
- `braunschweig/documentation/handbook/sphinx_ext.py`: the Sphinx extension, the only module that needs Sphinx: formulas,
  anchors of the parts, line breaks, `noindex`, the note at the end of each page.
- `braunschweig/documentation/handbook/site_check.py`: looks through the built site for dead links and anchors, files of
  other servers, home paths, e-mail addresses and leftovers of the generator.
- `braunschweig/documentation/handbook/tables/__init__.py`: reads and validates the records of the committed tables
  (`TableRecord`, `load_table_records`). The modules of `tables/` that make a table come later and need the model environment.

`docs/handbook/conf.py`, `requirements.txt` and `static/` are the settings, the pinned packages and the styles of the site.

Tests: `tests/test_handbook_chapters.py`, `tests/test_handbook_numbers.py`,
`tests/test_handbook_history.py`, `tests/test_handbook_issues.py`, `tests/test_handbook_pages.py`,
`tests/test_handbook_build.py`, `tests/test_handbook_site_check.py`, `tests/test_handbook_checks.py` (H3 to H5),
`tests/test_handbook_workflow.py` (the workflow and the rules of the merge gate around it). The small repository that all handbook
tests share (fixture `repo`) is `tests/handbook_repository.py`.

## Building the site

In an environment with Python 3.13 or newer (Sphinx needs it, the model environment is older):

    python -m pip install -r docs/handbook/requirements.txt
    python -m braunschweig.documentation handbook build
    python -m braunschweig.documentation handbook check

The site is `docs/handbook/_build/html/index.html`. `handbook build` ends with 0 if the site is complete, with 3 if something
is missing on a page (shown there and listed in `_build/gaps.json`) and with 1 if there is no new site. It reads the open
issues from GitHub; with `--offline` it does not, and the pages say so. While you write a chapter, build only its page with
`handbook build --chapter fleet`; links to pages that are not built are then plain text. `--pages-only` writes the
Markdown and does not need Sphinx. `handbook check --site` looks through the built site only.

## The workflow

`.github/workflows/handbook.yml` (`Model handbook`) builds the site on every push to `main`, every night, by hand and for
pull requests that change `docs/**`, `configs/**`, `braunschweig/documentation/**`, `CITATION.cff` or the workflow itself.
It keeps the site for seven days as an artifact and publishes nothing. A newer run replaces a waiting one on `main` and
stops an older one of the same pull request.

- **Gaps.** `handbook build` ends with 3 when a page has a gap. The job then goes on, checks and keeps the site, and the job
  `complete` marks the run as failed. Exit code 1 stops the build job at once. `gaps.json` in the artifact lists the gaps.
- **Never a required check.** For a pull request that touches none of the paths above the run is skipped, and a skipped
  required check blocks the pull request. The merge gate lists the workflow by name, so that it waits for the run of a commit.
- **Who merges.** Everything below `docs/handbook/` is a manual path of the merge gate: a person merges it.
  The tables in `docs/handbook/data/` are not machine-diffed (`.gitattributes`) and not reviewed line by line by the automatic review.
- **Regression input key.** The texts, pages, styles and scripts below `docs/handbook/` do not change the key; the tables do,
  because a regression test reads them (`scripts/regression_input_key.py`).
- **A new test file** `tests/test_handbook_*.py` is added to `docs.yml` in the same pull request, unless it needs the model
  environment (`tests/test_handbook_tables.py`).

Why the handbook is a site and why a text that is behind stops nobody: ADR-0294.

## Something new in the model

A pull request that adds a feature, a calculation step, a data set or a setting also has to put it into the handbook.
Check H4 fails until it is there; it looks only at chapters that already have a text. The steps:

1. Write the records as usual: a feature in `docs/registry/features/`, a step in `docs/registry/stages/`, a data set in
   `docs/registry/data/`. Give each record its area (`area` of a feature and a data set, `layer` of a step) and a
   `plain_title` and `plain_text`, which the handbook shows. Without them H4 fails.
2. Open the folder of the area: `docs/handbook/chapters/<area>/`. If `chapter.md` has no text yet, you are done here; the
   generated lists of the site show the new record anyway.
3. Find the part (a file beside `chapter.md`) that describes the thing. If none does, write a new part: a file
   `<name>.md` with a head between two lines `---` and a text below it. The head needs `title`, `order` and `text`;
   the keys that are allowed are defined in `braunschweig/documentation/handbook/chapters.py`, and any part of the
   chapter is an example.
4. Name it in the head of that part: a feature under `features`, a step under `steps`. A data set goes under `data`,
   or under `sources` (with `label` and `group`) if the part shows it as a source of the data.
5. A setting of `configs/base_bs.yml` is explained under `settings` of the part (the name and one sentence for a reader).
   A setting that a feature lists in `production.flags` is found through that feature; it needs this only if the text
   explains it.
6. If the text says something different now, change the text. A number in a text is never typed: see "A number".
7. Run `python -m braunschweig.documentation check` and read H3 to H6. H3 also fails for a word in backticks that is no
   name of the model, no path and no word of the code files that the parts name under `code`.
8. If the new thing needs no sentence yet, the commit says so with a line `Handbook-checked: <chapter>`.

## Reading a chapter again

Check H6 names the chapters and parts whose code, settings or tables a branch changes. Read the named text and correct
it in the same branch. If nothing has to change, record that with an empty commit:

    python -m braunschweig.documentation handbook checked fleet

`handbook open fleet` lists the merges of main that the text does not reflect yet, and `handbook checked fleet 870 873`
closes them after reading. Most shells take an unquoted `#870` for a comment, so write the bare number or quote it.

`written_against` in the head of a chapter names a commit of `main` (`git merge-base HEAD origin/main`). A commit of the
branch itself disappears when the pull request is merged as a squash, and the open merges are then unknown.

## A number

A number in a text comes from its source and is never typed. Bind it under `numbers` in the head (of the chapter for
all its parts, of a part for that part) and write `[[n:<name>]]` in the text. A binding reads a table, a field of a
file, a passage of a file by a pattern, a count or a function of the chapter; the kinds are listed in the docstring of
`braunschweig/documentation/handbook/numbers.py`, the forms a value is shown in are `FORMS` there. `relations` state
what a sentence rests on (`holds` and `sentence`), so that the page says when it no longer holds. Check H2 reports a
number without source, a typed number and a binding nobody uses. A table of `docs/handbook/data/` is a source like any
file; its record must exist (H5).

## A figure

A text shows a figure with `[[fig:<name>]]` and refers to it with `[[f:<name>]]`. A figure is made by a function of the
chapter in `braunschweig/documentation/handbook/figures/<area>.py` and holds its data as a table of values, which is
also on the page without scripts. Until a figure exists, its mark shows a gap in its place. Pictures of the README are
shown with `[[picture:<name>]]` and checked by H3.

## A table from a run

A table that a text or a figure reads is committed as `docs/handbook/data/<name>.csv` with `<name>.yml` beside it. The
record has `kind` (`base_map`, `computed` or `result`), `description`, `columns` (each with its meaning), `datasets`
(the data sets whose values it holds or was computed from; empty for a pure output of the model) and `command` (how to
make it again). A `result` table, read from a run, also has `scripts`, `run` (the id of its run manifest in
`docs/runs/`), `sample`, `collected` (a date) and `inputs` (each with `file` and `sha256`).

Check H5 fails if a table has no record or a record no table, if a data set is unknown or its
`licensing.redistribution` is not `allowed`, if the run has no manifest, a script does not exist, or a table is larger
than 1 MB or all tables together are larger than 10 MB. Only aggregated values belong here. Check H6 warns when the
run of a result table is older than the reference run of `docs/assets/readme/facts.json` (the field `date` of both
manifests); make the table again with its `command`.

## Acceptance of a chapter

A pull request that adds or rewrites a chapter carries this list with the evidence for each point:

1. H1 to H5 pass and the site builds without warnings.
2. Every comparison states what is counted on both sides, the year, and whether the other side is input data, a calibration
   target or an independent observation.
3. Before a difference is called unexplained, the open issues and branches were searched for it.
4. The assumptions and limitations named in the decisions, records and run manifests of the area are included.
5. A second agent that did not write the text has checked every statement about the model against the code and every number
   against its meaning. Its findings are fixed or answered in the pull request.
6. The page was looked at on a wide screen and at phone width, in the light and the dark theme, and with reduced motion. All
   controls work, and the console shows no error.
7. The text follows the [style rules](text-and-figure-style.md).
8. The maintainer has merged it.

## Files

The format of a chapter file and of a part file (keys, sections, order of parts) is defined once, in
`braunschweig/documentation/handbook/chapters.py` (`SECTIONS`, the key tables of chapter and part); check H1 reports
every deviation with the file to change and how. A chapter without a text is only a head.
