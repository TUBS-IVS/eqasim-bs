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
  `braunschweig/documentation/checks.py`; H1 (chapters and parts) and H2 (numbers in the texts) so far.
- `braunschweig/documentation/handbook/numbers.py`: binds a name in a text, `[[n:name]]`, to its source, checks the
  relations a sentence rests on and finds numbers that are typed into a text. The kinds of sources are listed in its
  docstring, the forms a value is shown in are `FORMS`, the marks of a text are `MARKS`, the names with digits every
  text may use are `COMMON_NAMES`.

Tests: `tests/test_handbook_chapters.py`, `tests/test_handbook_numbers.py`. The small repository that all handbook
tests share (fixture `repo`) is `tests/handbook_repository.py`.

## Files

The format of a chapter file and of a part file (keys, sections, order of parts) is defined once, in
`braunschweig/documentation/handbook/chapters.py` (`SECTIONS`, the key tables of chapter and part); check H1 reports
every deviation with the file to change and how. A chapter without a text is only a head.
