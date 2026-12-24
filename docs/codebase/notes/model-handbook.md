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
  `braunschweig/documentation/checks.py`; H1 (chapters and parts), H2 (numbers in the texts)
  and H6 (texts that may be behind, always a warning) so far.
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

`docs/handbook/conf.py`, `requirements.txt` and `static/` are the settings, the pinned packages and the styles of the site.

Tests: `tests/test_handbook_chapters.py`, `tests/test_handbook_numbers.py`,
`tests/test_handbook_history.py`, `tests/test_handbook_issues.py`, `tests/test_handbook_pages.py`,
`tests/test_handbook_build.py`, `tests/test_handbook_site_check.py`. The small repository that all handbook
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

## Keeping a text up to date

Check H6 names the chapters and parts whose code, settings or tables a branch changes. Read the named text and correct
it in the same branch. If nothing has to change, record that with an empty commit:

    python -m braunschweig.documentation handbook checked fleet

`handbook open fleet` lists the merges of main that the text does not reflect yet, and `handbook checked fleet 870 873`
closes them after reading. Most shells take an unquoted `#870` for a comment, so write the bare number or quote it.

`written_against` in the head of a chapter names a commit of `main` (`git merge-base HEAD origin/main`). A commit of the
branch itself disappears when the pull request is merged as a squash, and the open merges are then unknown.

## Files

The format of a chapter file and of a part file (keys, sections, order of parts) is defined once, in
`braunschweig/documentation/handbook/chapters.py` (`SECTIONS`, the key tables of chapter and part); check H1 reports
every deviation with the file to change and how. A chapter without a text is only a head.
