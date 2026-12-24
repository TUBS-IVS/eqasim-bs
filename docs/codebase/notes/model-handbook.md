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
  `Handbook-checked: <chapter>` in them and in the commits of squash merges, and says which merges a chapter does not
  reflect yet. An incomplete history is an error (`HistoryError`), never an empty list.
- `braunschweig/documentation/handbook/cli.py`: the commands `python -m braunschweig.documentation handbook ...`.
- `braunschweig/documentation/handbook/issues.py`: reads the open GitHub issues with an `area:*` label for the known
  problems and assigns them to chapters. An incomplete or empty answer is an error (`IssuesUnavailable`), never an empty list.
- `braunschweig/documentation/handbook/text.py`: the text of a page: `inert` shows text of others as typed, `public` replaces paths of
  single machines and of network shares, the name of the run server and e-mail addresses, `Linker` turns record text into Markdown
  with links. Record text is common Markdown: directives and other markup of MyST appear as typed.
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
- `braunschweig/documentation/handbook/search_index.py`: what the quick search finds and the preview of a link shows, one
  entry per chapter, part, page, record and setting.
- `braunschweig/documentation/handbook/browser_check.py`: serves the built site on this computer and starts
  `docs/handbook/tests/browser.mjs`, which uses its pages in a browser.
- `braunschweig/documentation/handbook/site_check.py`: looks through the built site for dead links and anchors, files of
  other servers, home paths, network shares, e-mail addresses and leftovers of the generator.
- `braunschweig/documentation/handbook/tables/__init__.py`: reads and validates the records of the committed tables
  (`TableRecord`, `load_table_records`). The modules of `tables/` that make a table come later and need the model environment.

`docs/handbook/conf.py`, `requirements.txt` and `static/` are the settings, the pinned packages, and the styles and scripts of
the site: `handbook.js` for figures, lists and data files, `quick.js` for the quick search and the previews of links.

Tests: `tests/test_handbook_chapters.py`, `tests/test_handbook_numbers.py`,
`tests/test_handbook_history.py`, `tests/test_handbook_issues.py`, `tests/test_handbook_pages.py`,
`tests/test_handbook_build.py`, `tests/test_handbook_search_index.py`, `tests/test_handbook_site_check.py`, `tests/test_handbook_checks.py` (H3 to H5),
`tests/test_handbook_workflow.py` (the workflow and the rules of the merge gate around it). The small repository that all handbook
tests share (fixture `repo`) is `tests/handbook_repository.py`. The scripts are tested with Node in
`docs/handbook/tests/*.test.mjs` (see "The check in the browser").

## Building the site

In an environment with Python 3.13 or newer (Sphinx needs it, the model environment is older):

    python -m pip install -r docs/handbook/requirements.txt
    python -m braunschweig.documentation handbook build
    python -m braunschweig.documentation handbook check

The site is `docs/handbook/_build/html/index.html`. `handbook build` ends with 0 if the site is complete, with 3 if something
is missing on a page (shown there and listed in `_build/gaps.json`) and with 1 if there is no new site. Whatever fails in H1 to
H5 is such a gap. It reads the open issues from GitHub and the commits of squash merges from origin; with `--offline` it does
not, and the pages say so. While you write a chapter, build only its page with
`handbook build --chapter fleet`; links to pages that are not built are then plain text. `--pages-only` writes the
Markdown and does not need Sphinx. `handbook check --site` looks through the built site only.

## Data for a script

A page builder writes data that a script shows with `build.write_data`. The file is a script with the checksum of its content in
its name, so it also loads from the disk and never mixes two builds. `build.json` names the file, every page carries the name in
its head, and `hbLoad("<name>")` in `handbook.js` loads it when it is needed, once per page. The entries of the quick search are
the data file `index`, which is loaded when the search is opened or a link to a record is reached for the first time.

## The check in the browser

    python -m braunschweig.documentation handbook check --browser
    python -m braunschweig.documentation handbook check --browser --page model/fleet --shots <folder>
    node --test "docs/handbook/tests/*.test.mjs"

The first command uses the built site like a reader, at 1280 x 900 and, by touch, at 375 x 812 pixels: every chapter, written
page and list, and the longest page of each kind of record (`_build/pages.json`). It scrolls to the end and presses every visible
control with the keyboard and with the pointer. What counts as a problem is defined in `checkPage` of
`docs/handbook/tests/browser.mjs`. The start page and one chapter are also opened from the disk, as in a downloaded site.
`--shots` keeps a picture of each page in both themes. The last command tests the scripts themselves.

- **Needed:** Node 20 or newer, and Chrome or Edge. The browser is searched in its usual places. The environment variable
  `HANDBOOK_BROWSER` names another one by the full path of its program; if that program does not exist, the check fails and
  never takes a different browser. Without Node or a browser both commands fail, they never skip.
- **The browser** is a process of its own without a window and with an empty profile, which is removed at the end. Windows of a
  browser that is already open are not touched.
- **Own steps of a page:** `docs/handbook/tests/pages/<name>.mjs` exports `async function (reader, problem)` and runs after the
  general check. The name is the area of a chapter, `lists` for every list of records, otherwise the name of the page. The class
  `Reader` in `browser.mjs` lists what a reader can do.
- **Time:** 68 seconds for the 28 pages at both sizes, several at the same time, on a laptop with Windows. On GitHub the
  whole job takes 74 seconds, 37 of them for the pages, and the job that builds the site 67 seconds, 31 of them for the
  build (first run, 2026-12-24). The goals are less than 5 minutes for the browser and at most 7 for build and publication.

## The workflow

`.github/workflows/handbook.yml` (`Model handbook`) builds the site on every push to `main`, every night, by hand and for
pull requests that change `docs/**`, `configs/**`, `braunschweig/documentation/**`, `braunschweig/config_compose.py`,
`braunschweig/analysis/readme_showcase/fonts/**`, `CITATION.cff` or the workflow itself.
Before the build it runs the tests that need Sphinx, which are skipped everywhere else (`HANDBOOK_REQUIRE_SPHINX`).
It keeps the site for seven days as an artifact and publishes nothing. The job `browser` then takes this artifact and runs both
commands of "The check in the browser", for pull requests and for `main`; Node and Chrome are part of the image of the runner. A newer run replaces a waiting one on `main` and
stops an older one of the same pull request.

- **Gaps.** `handbook build` ends with 3 when a page has a gap. The job then goes on, checks and keeps the site, and the job
  `complete` marks the run as failed. Exit code 1 stops the build job at once. `gaps.json` in the artifact lists the gaps.
- **Never a required check.** For a pull request that touches none of the paths above the run is skipped, and a skipped
  required check blocks the pull request. The merge gate lists the workflow by name, so that it waits for the run of a commit,
  and a run that failed, also because of a gap, or was cancelled keeps it from merging until a newer run succeeds.
- **Who merges.** Everything below `docs/handbook/` is a manual path of the merge gate: a person merges it.
  The tables `docs/handbook/data/*.csv` are not machine-diffed (`.gitattributes`) and not reviewed line by line by the automatic review; their records are.
- **Regression input key.** The texts, pages, styles and scripts below `docs/handbook/` do not change the key; the tables do,
  because a regression test reads them (`scripts/regression_input_key.py`).
- **A new test file** `tests/test_handbook_*.py` is added to `docs.yml` in the same pull request, unless it needs the model
  environment (`tests/test_handbook_tables.py`).

Why the handbook is a site and why a text that is behind stops nobody: ADR-0294.

## Something new in the model

A pull request that adds a feature, a calculation step, a data set or a setting also has to put it into the handbook.
For a feature, a step and a data set check H4 fails until it is there; it looks only at chapters that already have a text.
No check notices a new setting that no text explains, so step 5 rests on the author. The steps:

1. Write the records as usual: a feature in `docs/registry/features/`, a step in `docs/registry/stages/`, a data set in
   `docs/registry/data/`. Give each record a `plain_title` and `plain_text`, which the handbook shows; without them H4
   fails. A feature needs its `area` and a step its `layer`. A data set gets an `area` only if no step lists it: it
   belongs to the areas of the steps that read it, and an `area` in its record would replace them.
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
7. Run `python -m braunschweig.documentation check` and read H1 to H6. H3 also fails for a word in backticks that is no
   name of the model, no path and no word of the code files that the parts name under `code`.
8. After steps 3 to 5 the folder of the chapter has changed, which settles the merge, so no line `Handbook-checked` is
   needed. Such a line is for a change after which the text is still right, and it does not satisfy H4.

## Reading a chapter again

Check H6 names the chapters and parts whose code, settings or tables a branch changes. Read the named text and correct
it in the same branch. If nothing has to change, record that with an empty commit:

    python -m braunschweig.documentation handbook checked fleet

`handbook open fleet` lists the merges of main that the text does not reflect yet, and `handbook checked fleet 870 873`
closes them after reading. Most shells take an unquoted `#870` for a comment, so write the bare number or quote it.

A line also counts when the pull request is merged as a squash, although the commits of the branch are then not on
`main`: `handbook build` and `handbook open` read them from the pull request on GitHub (`refs/pull/<number>/head`), which
needs the network. A line that names merges always counts. A line without a number closes the merge only if its commit was
made on the branch of this pull request and not taken over from another one; the rule is in `with_commit_messages` of
`history.py`. If somebody removed the number from the title of a squash merge, its commits cannot be found and it stays
open; close it by its commit with `Handbook-checked: <chapter> <commit>`. If the commits cannot be read, the command stops. With `handbook build --offline` the merges stay open and
the page says how many commit messages were not read, and check H6, which needs no network, says so as well.

`written_against` in the head of a chapter names a commit of `main` (`git merge-base HEAD origin/main`). A commit of the
branch itself disappears when the pull request is merged as a squash, and the open merges are then unknown. The build
therefore refuses it, and H6 warns on the branch. The chapter `matsim` also needs `written_against_java`, a commit of the
main of eqasim-java-bs.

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
