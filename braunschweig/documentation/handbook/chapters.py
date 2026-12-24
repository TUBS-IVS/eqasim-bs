"""Read and validate the files below ``docs/handbook/``: chapters, their parts and the written pages.

A file is a head between two lines ``---`` (YAML) followed by the text. ``load_handbook`` never raises on a wrong
file: it collects one ``Problem`` per file with every error of that file and leaves the chapter or the part out.
Whether the names in a head exist (features, steps, data sets, settings) is for the later checks; here only the
format is checked. All classes are frozen; lists of a head are tuples, mappings stay mappings and must not be changed.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import yaml

from braunschweig.documentation.handbook import GROUPS, HANDBOOK
from braunschweig.documentation.schema import MODEL_AREAS

logger = logging.getLogger("braunschweig")

CHAPTERS = f"{HANDBOOK}/chapters"
PAGES = f"{HANDBOOK}/pages"
CHAPTER_FILE = "chapter.md"
#: The chapter that describes the Java code as a whole, because no record assigns its files.
JAVA_AREA = "matsim"
COMPARISONS = ("input", "validation")
#: The sections of the text of a chapter, in their order; the fourth depends on ``comparison``.
SECTIONS = ("Purpose and scope", "Methodology", "Assumptions", "Comparison with the input data", "Limitations")
_VALIDATION_SECTION = "Validation"
_COMMIT = re.compile(r"[0-9a-f]{40}")
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^## (.+?)\s*$")


@dataclass(frozen=True)
class Problem:
    """One wrong file: its path, the id of the part (empty for a chapter or a page) and what to change.

    ``missing`` is the name of a number without a value or a mark that does not exist, which the page shows as missing in
    its place. ``sentence`` is the sentence of a relation that no longer holds, which the page comments.
    """

    file: str
    part: str
    message: str
    missing: str = field(default="", compare=False)
    sentence: str = field(default="", compare=False)


@dataclass(frozen=True)
class Part:
    """One file of a chapter, which describes one step of the model."""

    area: str
    id: str
    file: str
    body: str
    title: str
    order: int
    text: str
    short: str | None = None
    gives: tuple[str, ...] = ()
    brief: str | None = None
    sources: tuple[Mapping[str, Any], ...] = ()
    data: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    settings: Mapping[str, str] | None = None
    code: tuple[str, ...] = ()
    tables: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    numbers: Mapping[str, Any] | None = None
    relations: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Chapter:
    """The chapter of one model area. Without a text it is only a head and is not ``written``."""

    area: str
    title: str
    card: str
    group: str
    order: int
    file: str
    body: str
    parts: tuple[Part, ...]
    written_against: str | None = None
    written_against_java: str | None = None
    comparison: str = "input"
    headline: Mapping[str, str] | None = None
    source_groups: Mapping[str, Mapping[str, str]] | None = None
    names: tuple[str, ...] = ()
    numbers: Mapping[str, Any] | None = None
    relations: tuple[Any, ...] = ()

    @property
    def written(self) -> bool:
        return bool(self.body.strip())


@dataclass(frozen=True)
class Page:
    """A written page of ``docs/handbook/pages/``."""

    id: str
    file: str
    title: str
    body: str
    names: tuple[str, ...] = ()
    numbers: Mapping[str, Any] | None = None
    relations: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Handbook:
    chapters: dict[str, Chapter]
    pages: dict[str, Page]
    problems: tuple[Problem, ...]


# -- YAML ------------------------------------------------------------------------------------------------------------

_PLAIN_INTEGER = re.compile(r"[-+]?(?:0|[1-9][0-9_]*)")


def unique_keys(pairs: Sequence[tuple[str, object]]) -> dict:
    """The pairs as a mapping; a key that occurs twice is a ``ValueError``, because one of its values would be lost."""
    keys = [key for key, _ in pairs]
    for key in keys:
        if keys.count(key) > 1:
            raise ValueError(f"the key '{key}' occurs twice in one mapping: keep one of them")
    return dict(pairs)


class _StrictLoader(yaml.SafeLoader):
    """The safe loader without its two silent misreadings.

    PyYAML keeps the last of two equal keys, and it reads ``1:30`` as 90 and ``0123`` as 83 (YAML 1.1). Here a double
    key is an error and such values stay text.
    """

    def construct_mapping(self, node, deep=False):
        unique_keys([(key.value, None) for key, _ in node.value if isinstance(key, yaml.ScalarNode)])
        return super().construct_mapping(node, deep)

    def construct_yaml_int(self, node):
        return super().construct_yaml_int(node) if _PLAIN_INTEGER.fullmatch(node.value) else node.value

    def construct_yaml_float(self, node):
        return node.value if ":" in node.value else super().construct_yaml_float(node)


_StrictLoader.add_constructor("tag:yaml.org,2002:int", _StrictLoader.construct_yaml_int)
_StrictLoader.add_constructor("tag:yaml.org,2002:float", _StrictLoader.construct_yaml_float)


def load_yaml(text: str) -> Any:
    """The content of a YAML text, for the heads and for the files that numbers come from.

    Raises ``ValueError`` for whatever is no valid YAML, for a double key and for a date that does not exist.
    """
    try:
        return yaml.load(text, _StrictLoader)  # a SafeLoader
    except (yaml.YAMLError, ValueError) as error:
        raise ValueError(" ".join(str(error).split())) from error


class _FileError(Exception):
    """A file that cannot be read as head and text; the message says what to change."""


def _split(text: str) -> tuple[Any, str]:
    lines = text.split("\n")
    if lines[0].rstrip() != "---":
        raise _FileError("the file does not start with a line ---: begin it with the head between two lines ---")
    end = next((index for index, line in enumerate(lines[1:], 1) if line.rstrip() == "---"), None)
    if end is None:
        raise _FileError("the head does not end with ---: close it with a line --- before the text")
    try:
        head = load_yaml("\n".join(lines[1:end]))
    except ValueError as error:
        raise _FileError(f"the head is not valid YAML: {error}") from error
    if not isinstance(head, dict) or any(not isinstance(key, str) for key in head):
        raise _FileError("the head must be a mapping with text keys")
    return head, "\n".join(lines[end + 1:]).strip()


def _read(root: Path, relative: str) -> tuple[dict, str]:
    try:
        # Universal newlines: a working copy with CRLF reads like one with LF.
        text = (root / relative).read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise _FileError(f"the file is not UTF-8 text ({error.reason}): save it as UTF-8") from error
    return _split(text)


# -- checks of single keys; each returns the message of an error or None ------------------------------------------

def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _text(key: str, value: object) -> str | None:
    return None if _is_text(value) else f"'{key}' must be a text that is not empty, got {value!r}"


def _optional_text(key: str, value: object) -> str | None:
    return None if value is None else _text(key, value)


def _integer(key: str, value: object) -> str | None:
    return None if isinstance(value, int) and not isinstance(value, bool) else f"'{key}' must be a whole number, got {value!r}"


def _texts(key: str, value: object) -> str | None:
    ok = isinstance(value, list) and all(_is_text(item) for item in value)
    return None if ok else f"'{key}' must be a list of texts, got {value!r}"


def _mapping(key: str, value: object) -> str | None:
    return None if isinstance(value, dict) else f"'{key}' must be a mapping, got {value!r}"


def _list(key: str, value: object) -> str | None:
    return None if isinstance(value, list) else f"'{key}' must be a list, got {value!r}"


def _text_mapping(key: str, value: object) -> str | None:
    ok = isinstance(value, dict) and all(_is_text(name) and _is_text(text) for name, text in value.items())
    return None if ok else f"'{key}' must map names to texts, got {value!r}"


def _records(required: tuple[str, ...], optional: tuple[str, ...] = ()) -> Callable[[str, object], str | None]:
    """A list of mappings with these keys."""
    def check(name: str, value: object) -> str | None:
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            return f"'{name}' must be a list of mappings, got {value!r}"
        for item in value:
            problem = _key_errors(item, required, optional)
            if problem:
                return f"'{name}': {problem}"
        return None
    return check


def _keyed(required: tuple[str, ...], optional: tuple[str, ...]) -> Callable[[str, object], str | None]:
    """A mapping of names to mappings with these keys."""
    def check(name: str, value: object) -> str | None:
        if not isinstance(value, dict) or any(not isinstance(item, dict) for item in value.values()):
            return f"'{name}' must map names to mappings, got {value!r}"
        for key, item in value.items():
            problem = _key_errors(item, required, optional)
            if problem:
                return f"'{name}' of '{key}': {problem}"
        return None
    return check


def _key_errors(head: Mapping[str, Any], required: tuple[str, ...], optional: tuple[str, ...]) -> str | None:
    unknown = sorted(set(head) - set(required) - set(optional))
    missing = [key for key in required if key not in head]
    messages = []
    if unknown:
        messages.append(f"unknown key(s) {unknown}; allowed: {sorted(set(required) | set(optional))}")
    if missing:
        messages.append(f"missing required key(s) {missing}")
    return "; ".join(messages) or None


def _errors(head: Mapping[str, Any], required: tuple[str, ...], optional: Mapping[str, Callable],
            checks: Mapping[str, Callable]) -> list[str]:
    """All errors of a head: the keys, then the value of each key that is there."""
    errors = [message for message in [_key_errors(head, required, tuple(optional))] if message]
    for key, check in {**checks, **optional}.items():
        if key in head:
            message = check(key, head[key])
            if message:
                errors.append(message)
    return errors


# -- chapters --------------------------------------------------------------------------------------------------------

_CHAPTER_REQUIRED = ("area", "title", "card", "group", "order")
def _anything(key: str, value: object) -> str | None:
    return None


def _comparison(key: str, value: object) -> str | None:
    return None if value in COMPARISONS else f"'{key}' must be 'input' or 'validation', got {value!r}"


def _headline(key: str, value: object) -> str | None:
    ok = value is None or (isinstance(value, dict) and set(value) == {"number", "label"}
                           and all(_is_text(item) for item in value.values()))
    return None if ok else f"'{key}' must be a mapping with the keys number and label, got {value!r}"


def _group(key: str, value: object) -> str | None:
    return None if value in GROUPS else f"'{value}' is not one of {list(GROUPS)}: set '{key}' to one of them"


# The commit hashes are checked together with the text of the chapter, in ``_commit_errors``.
_CHAPTER_OPTIONAL = {
    "written_against": _anything, "written_against_java": _anything, "comparison": _comparison,
    "headline": _headline, "source_groups": _keyed(("title",), ("note", "colour")), "names": _texts,
    "numbers": _mapping, "relations": _list,
}
_CHAPTER_CHECKS = {"area": _text, "title": _text, "card": _text, "order": _integer, "group": _group}


def _commit_errors(head: Mapping[str, Any], written: bool) -> list[str]:
    errors = []
    for key in ("written_against", "written_against_java"):
        value = head.get(key)
        if value is not None and not (isinstance(value, str) and _COMMIT.fullmatch(value)):
            errors.append(f"'{key}' must be a full commit hash of 40 hexadecimal digits, got {value!r}")
    if written and head.get("written_against") is None:
        errors.append("'written_against' is required as soon as the chapter has a text: add the commit that the text "
                      "was written against (git merge-base HEAD origin/main)")
    if written and head.get("area") == JAVA_AREA and head.get("written_against_java") is None:
        errors.append(f"'written_against_java' is required as soon as the chapter {JAVA_AREA} has a text, because it also "
                      "describes the Java code: add the commit of main of eqasim-java-bs that the text was written against")
    return errors


def _sections(body: str) -> list[tuple[str, str]]:
    """The text before the first heading with "" and each section with its heading; a heading in code is none."""
    found, lines, fenced = [("", [])], body.split("\n"), False
    for line in lines:
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced and (heading := _HEADING.match(line)):
            found.append((heading[1], []))
            continue
        found[-1][1].append(line)
    return [(name, "\n".join(text)) for name, text in found]


def split_sections(body: str) -> dict[str, str]:
    """The sections of the text of a valid chapter by their headings, in their order; the lead has the key ""."""
    return dict(_sections(body))


def _section_errors(body: str, comparison: object) -> list[str]:
    sections = list(SECTIONS)
    if comparison == "validation":
        sections[3] = _VALIDATION_SECTION
    found = [name for name, _ in _sections(body)[1:]]
    errors = []
    for name in sections:
        if name not in found:
            errors.append(f"section '{name}' is missing: add the heading '## {name}' to the text")
        elif found.count(name) > 1:
            errors.append(f"section '{name}' occurs twice: keep one heading '## {name}'")
    errors += [f"the heading '## {name}' is no section of a chapter: the sections are {sections}; parts and generated "
               "sections need no heading" for name in dict.fromkeys(found) if name not in sections]
    if not errors and found != sections:
        errors.append(f"the sections are in the wrong order: they must be {sections}")
    return errors


def _chapter(root: Path, area: str) -> tuple[Chapter, tuple[Problem, ...]]:
    relative = f"{CHAPTERS}/{area}/{CHAPTER_FILE}"
    head, body = _read(root, relative)
    errors = _errors(head, _CHAPTER_REQUIRED, _CHAPTER_OPTIONAL, _CHAPTER_CHECKS)
    if isinstance(head.get("area"), str) and head["area"] != area:
        errors.append(f"area '{head['area']}' does not match the folder '{area}': change 'area' or move the file")
    errors += _commit_errors(head, bool(body))
    if body:
        errors += _section_errors(body, head.get("comparison"))
    if errors:
        raise _FileError("; ".join(errors))
    parts, problems = _parts(root, area)
    return Chapter(area=area, title=head["title"], card=head["card"], group=head["group"], order=head["order"],
                   file=relative, body=body, parts=parts,
                   written_against=head.get("written_against"), written_against_java=head.get("written_against_java"),
                   comparison=head.get("comparison", "input"), headline=head.get("headline"),
                   source_groups=head.get("source_groups"), names=tuple(head.get("names", ())),
                   numbers=head.get("numbers"), relations=tuple(head.get("relations", ()))), problems


# -- parts -----------------------------------------------------------------------------------------------------------

_PART_REQUIRED = ("title", "order", "text")
_PART_OPTIONAL = {
    "short": _optional_text, "gives": _texts, "brief": _optional_text,
    "sources": _records(("data", "label", "group"), ()), "data": _texts, "steps": _texts, "features": _texts,
    "settings": _text_mapping, "code": _texts, "tables": _texts, "names": _texts, "numbers": _mapping,
    "relations": _list,
}
_PART_CHECKS = {"title": _text, "order": _integer, "text": _text}
_TUPLES = ("gives", "data", "steps", "features", "code", "tables", "names", "relations", "sources")


def _part(root: Path, area: str, name: str) -> Part:
    relative = f"{CHAPTERS}/{area}/{name}"
    head, body = _read(root, relative)
    errors = _errors(head, _PART_REQUIRED, _PART_OPTIONAL, _PART_CHECKS)
    if errors:
        raise _FileError("; ".join(errors))
    fields = {key: tuple(value) if key in _TUPLES else value for key, value in head.items()}
    return Part(area=area, id=name[:-len(".md")], file=relative, body=body, **fields)


def _parts(root: Path, area: str) -> tuple[tuple[Part, ...], tuple[Problem, ...]]:
    parts, problems = [], []
    for path in sorted((root / CHAPTERS / area).iterdir()):
        relative = f"{CHAPTERS}/{area}/{path.name}"
        if path.name == CHAPTER_FILE or path.name.startswith("."):
            continue
        if path.suffix != ".md" or not path.is_file():
            problems.append(Problem(relative, "", "only the chapter file and parts (.md files) belong in a chapter "
                                                  "folder: rename or remove this one"))
            continue
        try:
            parts.append(_part(root, area, path.name))
        except _FileError as error:
            problems.append(Problem(relative, path.stem, str(error)))
    # Equal orders are sorted by file name; ``sorted`` is stable and the list is in file name order already.
    return tuple(sorted(parts, key=lambda part: part.order)), tuple(problems)


# -- pages -----------------------------------------------------------------------------------------------------------

_PAGE_OPTIONAL = {"names": _texts, "numbers": _mapping, "relations": _list}


def _page(root: Path, name: str) -> Page:
    relative = f"{PAGES}/{name}"
    head, body = _read(root, relative)
    errors = _errors(head, ("title",), _PAGE_OPTIONAL, {"title": _text})
    if errors:
        raise _FileError("; ".join(errors))
    return Page(id=name[:-len(".md")], file=relative, title=head["title"], body=body,
                names=tuple(head.get("names", ())), numbers=head.get("numbers"),
                relations=tuple(head.get("relations", ())))


# -- the whole handbook ----------------------------------------------------------------------------------------------

def load_handbook(repo_root: str | Path) -> Handbook:
    """Read every chapter, part and page below ``docs/handbook/``; a wrong file is a ``Problem``, never an exception."""
    root = Path(repo_root)
    chapters: dict[str, Chapter] = {}
    pages: dict[str, Page] = {}
    problems: list[Problem] = []
    folder = root / CHAPTERS
    if not folder.is_dir():
        problems.append(Problem(CHAPTERS, "", f"the folder {CHAPTERS} is missing: create one folder per model area "
                                              f"{list(MODEL_AREAS)} with a file {CHAPTER_FILE} in each"))
    else:
        for path in sorted(folder.iterdir()):
            relative = f"{CHAPTERS}/{path.name}"
            if not path.is_dir() or path.name not in MODEL_AREAS:
                problems.append(Problem(relative, "", f"'{path.name}' is no model area: rename it to one of "
                                                      f"{list(MODEL_AREAS)} or remove it"))
        for area in MODEL_AREAS:
            relative = f"{CHAPTERS}/{area}/{CHAPTER_FILE}"
            if not (root / relative).is_file():
                problems.append(Problem(relative, "", f"the chapter of the area '{area}' is missing: create the file "
                                                      "with a head (area, title, card, group, order)"))
                continue
            try:
                chapters[area], part_problems = _chapter(root, area)
                problems += part_problems
            except _FileError as error:
                problems.append(Problem(relative, "", str(error)))
    if (root / PAGES).is_dir():
        for path in sorted((root / PAGES).glob("*.md")):
            try:
                pages[path.stem] = _page(root, path.name)
            except _FileError as error:
                problems.append(Problem(f"{PAGES}/{path.name}", "", str(error)))
    logger.info("[handbook] %d chapters, %d parts, %d pages, %d problems", len(chapters),
                sum(len(chapter.parts) for chapter in chapters.values()), len(pages), len(problems))
    return Handbook(chapters=chapters, pages=pages, problems=tuple(problems))
