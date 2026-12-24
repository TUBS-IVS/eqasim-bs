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

Tests: `tests/test_handbook_chapters.py`, `tests/test_handbook_numbers.py`,
`tests/test_handbook_history.py`, `tests/test_handbook_issues.py`, `tests/test_handbook_pages.py`. The small repository that all handbook
tests share (fixture `repo`) is `tests/handbook_repository.py`.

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
