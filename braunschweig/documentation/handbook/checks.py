"""The checks of the handbook (H1 to H6), called as one function by ``braunschweig.documentation.checks``.

H1 is the format of the files below ``docs/handbook/chapters/`` and ``pages/``: every model area has exactly one
chapter, and every head and every part is valid. A missing folder ``docs/handbook`` fails as well: in this repository
it is part of the checkout, and a repository without it has no handbook to check.

H2 is the numbers in the texts: every one is found at its source, every stated relation holds, every mark exists and no
number is typed, neither into a text nor into a sentence of a head.
It covers the chapters that have a text, with their parts, and the written pages. Of a chapter without a text it reads
the head only, because the start page shows it.

H3 is the names: every feature, step, data set, setting, table, README picture, decision and run that a head or a text
names exists, every word in backticks is a name of the model, a path or a word of the code files of the chapter, and the
section "Validation" names a run manifest.

H4 is completeness: in a chapter with a text, every active feature, production step and data set of the area belongs to
a part and has a plain title, and no data set marked ``not_used`` is read by a step. A data set that no chapter has is a
warning until all chapters have a text, and a failure after that.

H5 is the tables of ``docs/handbook/data/``: each has a record and each record a table, the data sets of a table are
known and may be redistributed, the run of a result table has a manifest, and the tables are small enough for the
repository.

H3 and H4 examine only chapters that have a text, H5 every table. H6 names the chapters whose text may be behind: those whose code, settings or tables this branch changes, and those
with open merges. It warns as well for a result table whose run is older than the reference run of the README. It always warns, because a
text that is behind never stops a pull request. It covers this repository
only and needs no network: the merges of eqasim-java-bs are listed by ``handbook open matsim``, and the commit messages of
squash merges are not read, which the warning says.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Iterable, List, Mapping, Sequence

from braunschweig.documentation.checks import FAIL, OK, SKIP, WARN, CheckContext, Finding
from braunschweig.documentation.handbook import HANDBOOK, README_FACTS, README_PICTURES
from braunschweig.documentation.handbook.assignment import Assignment
from braunschweig.documentation.handbook.chapters import (CHAPTER_FILE, CHAPTERS, Chapter, Handbook, Part, Problem,
                                                          load_handbook, split_sections)
from braunschweig.documentation.handbook.history import (HistoryError, Merge, NoMainError, branch_change,
                                                         merges_since_written, misread_lines, open_merges,
                                                         unread_messages)
from braunschweig.documentation.handbook.numbers import Sources, functions_of, numbers_of, text_problems
from braunschweig.documentation.handbook.tables import RECORD_SUFFIX, TABLE_SUFFIX, TABLES, TableRecord, load_table_records
from braunschweig.documentation.schema import MODEL_AREAS

logger = logging.getLogger("braunschweig")

H1 = "H1-chapters"
H2 = "H2-numbers"
H3 = "H3-names"
H4 = "H4-complete"
H5 = "H5-tables"
H6 = "H6-open-merges"
#: What one table and all tables together may weigh in the repository.
MAX_TABLE_BYTES = 1_000_000
MAX_TABLES_BYTES = 10_000_000
_NOTE = 'docs/codebase/notes/model-handbook.md'
#: A message names this many files or merges; the command ``handbook open`` lists all.
_NAMED = 6


def check_chapters(handbook: Handbook) -> List[Finding]:
    """H1: one FAIL for each wrong, missing or double chapter file and each wrong part or page."""
    findings = [Finding(problem.file, H1, FAIL, f"{problem.file}: {problem.message}") for problem in handbook.problems]
    if not findings:
        parts = sum(len(chapter.parts) for chapter in handbook.chapters.values())
        findings.append(Finding(HANDBOOK, H1, OK, f"{len(handbook.chapters)} chapters with {parts} parts and "
                                                  f"{len(handbook.pages)} pages are valid"))
    return findings


def number_problems(handbook: Handbook, sources: Sources) -> tuple[List[Problem], int, int]:
    """What H2 finds, and how many numbers in how many texts it examined."""
    items = [*(chapter for chapter in handbook.chapters.values() if chapter.written), *handbook.pages.values()]
    # The start page shows the head of every chapter, also of one without a text.
    problems = [problem for chapter in handbook.chapters.values() if not chapter.written for problem in text_problems(chapter)]
    texts = count = 0
    for item in items:
        parts = item.parts if isinstance(item, Chapter) else ()
        numbers = numbers_of(item, sources, functions_of(item.area) if isinstance(item, Chapter) else {})
        problems += [*numbers.problems, *text_problems(item)]
        texts += 1 + len(parts)
        count += sum(len(text.numbers or {}) for text in (item, *parts))
    logger.info("[handbook] %d numbers in %d texts, %d problems", count, texts, len(problems))
    return problems, count, texts


def gap_problems(handbook: Handbook, sources: Sources, context: CheckContext, assignment: Assignment) -> List[tuple[str, Problem]]:
    """Whatever fails in H1 to H5, for the pages: each of them is a gap that the site shows.

    Each comes with the area of the chapter that shows it. The area is "" for a problem that belongs to the page of its
    own file, and for one that concerns no chapter, such as a table that no text reads; its message then names the file.

    While a part cannot be read, nobody knows what it names. "Belongs to no part" is then left out for its chapter; the
    broken part itself is the gap.
    """
    problems = [("", problem) for problem in (*handbook.problems, *number_problems(handbook, sources)[0])]
    if not handbook.chapters:  # nothing can be compared with the records, as in ``check_handbook``
        return problems
    tables, table_problems = load_table_records(context.repo_root)
    findings = [*check_names(handbook, context, tables), *check_complete(handbook, context, assignment),
                *check_tables(context, tables, table_problems)]
    broken = {problem.file.rpartition("/")[0] for problem in handbook.problems if problem.part}
    unknown = [finding for finding in findings if finding.check == H4 and finding.severity == FAIL
               and finding.record.startswith(f"{CHAPTERS}/") and finding.record.rpartition("/")[0] in broken]
    if unknown:
        logger.warning("[handbook] %d finding(s) of H4 are not shown as gaps, because a part of their chapter cannot be read: %s",
                       len(unknown), ", ".join(sorted(broken)))
    for finding in findings:
        if finding in unknown:
            continue
        # The renderer shows a picture that does not exist as missing in its place and reports it itself.
        if finding.severity != FAIL or _NO_PICTURE in finding.message:
            continue
        if finding.record.startswith(f"{CHAPTERS}/"):
            name = Path(finding.record).name
            problems.append(("", Problem(finding.record, "" if name == CHAPTER_FILE else Path(name).stem,
                                         finding.message.removeprefix(f"{finding.record}: "))))
        else:
            areas = _areas_of_record(finding.record, context, assignment) & set(handbook.chapters)
            problems += [(area, Problem(finding.record, "", finding.message)) for area in sorted(areas) or [""]]
    return problems


def _areas_of_record(file: str, context: CheckContext, assignment: Assignment) -> set[str]:
    """The chapters that a record of the registries, or a table with its record, belongs to."""
    folder, name = os.path.split(file)
    ident = os.path.splitext(name)[0]
    if folder == TABLES:
        return set(assignment.areas_of_file(f"{TABLES}/{ident}{TABLE_SUFFIX}") | assignment.areas_of_file(file))
    if folder == "docs/registry/features":
        return {record["area"] for record in context.features if record["feature"] == ident}
    if folder == "docs/registry/stages":
        return {record["layer"] for record in context.stages if record["stage"] == ident}
    if folder == "docs/registry/data":
        areas = set(assignment.areas_of_dataset(ident))
        return areas if areas != {"not_used"} else {stage["layer"] for stage in _stages_reading(context, ident)}
    return set()


def _stages_reading(context: CheckContext, dataset: str) -> List[Mapping]:
    """The steps that read a data set, by their own record or by the record of the data set."""
    used_by = next((record.get("used_by") or () for record in context.datasets if record["dataset"] == dataset), ())
    return [stage for stage in context.stages if dataset in (stage.get("inputs") or ()) or stage["stage"] in used_by]


def check_numbers(handbook: Handbook, repo_root: str | Path) -> List[Finding]:
    """H2: one FAIL for each number without its source, broken relation, typed number and mark that does not exist."""
    problems, count, texts = number_problems(handbook, Sources(repo_root))
    if not problems:
        return [Finding(HANDBOOK, H2, OK, f"{count} numbers in {texts} texts are found at their sources")]
    return [Finding(problem.file, H2, FAIL, f"{problem.file}: {problem.message}") for problem in problems]


def _some(names: Sequence[str]) -> str:
    return ", ".join(names[:_NAMED]) + (f" and {len(names) - _NAMED} more" if len(names) > _NAMED else "")


def _touched(chapter: Chapter, branch: Merge, assignment: Assignment) -> str:
    """Which part describes which changed file or setting."""
    places: dict[str, list[str]] = {}
    for reason in assignment.areas_of_change(branch)[chapter.area]:
        parts = (assignment.parts_of_file(chapter.area, reason) if reason in branch.files
                 else assignment.parts_of_setting(chapter.area, reason))
        for place in [f"{part}.md" for part in parts] or [f"{CHAPTER_FILE} (in no part)"]:
            places.setdefault(place, []).append(reason)
    return "; ".join(f"{place}: {_some(reasons)}" for place, reasons in places.items())


def check_open_merges(handbook: Handbook, context: CheckContext, assignment: Assignment | None = None) -> List[Finding]:
    """H6: one WARN per chapter that this branch touches, per chapter with open merges and per misread line."""
    chapters = [chapter for chapter in handbook.chapters.values() if chapter.written]
    if not chapters:
        return []
    root = context.repo_root
    findings = []
    command = "python -m braunschweig.documentation handbook"
    try:
        branch = branch_change(root)
        merges = [*([branch] if branch else []), *merges_since_written(root, chapters)]
        assignment = assignment or Assignment(context, handbook)
        for chapter in chapters:
            opened = open_merges(chapter, merges, assignment)
            if branch in opened:
                findings.append(Finding(chapter.file, H6, WARN, (
                    f"this branch changes what the chapter {chapter.area} describes ({_touched(chapter, branch, assignment)}). "
                    f"Read these texts and correct them in this branch, or record that they need no change: {command} "
                    f"checked {chapter.area}")))
            merged = [merge.label for merge in opened if merge.commit]
            if merged:
                unread = unread_messages(opened, merges)
                fewer = f" and reads the commit messages of {unread} squash merge(s), which may settle some of them" if unread else ""
                findings.append(Finding(chapter.file, H6, WARN, (
                    f"{len(merged)} merge(s) are not reflected in the text yet: {_some(merged)}. {command} open "
                    f"{chapter.area} lists them{fewer}")))
        findings += [Finding(HANDBOOK, H6, WARN, (
            f"a commit of this branch holds a line that is not understood and closes nothing: '{line}'. Write "
            "'Handbook-checked: <chapter>' or 'Handbook-checked: <chapter> #870 #873'"))
                     for line in (misread_lines(root) if branch else ())]
    except NoMainError as error:
        return [Finding(HANDBOOK, H6, SKIP, f"open merges are unknown: {error}")]
    except HistoryError as error:  # the build of the site stops here; tests in a shallow clone must be able to go on
        return [Finding(HANDBOOK, H6, WARN, f"open merges are unknown: {error}")]
    logger.info("[handbook] %d merges read for %d chapters, %d findings", len(merges), len(chapters), len(findings))
    return findings


# -- H3: names -------------------------------------------------------------------------------------------------------

_SPAN = re.compile(r"(?<![\w`\\])(`+)(?![\s`])((?:(?!\1)[^\n])+?)(?<![\s`])\1(?![\w`])")
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_PICTURE = re.compile(r"\[\[picture:([^\]\n]*)\]\]")
#: How the message about a picture that does not exist begins.
_NO_PICTURE = "the mark [[picture:"
_DECISION = re.compile(r"ADR-\d{4}")
_CODE_SUFFIXES = (".py", ".java", ".yml", ".yaml", ".md", ".json", ".csv", ".txt", ".xml", ".js", ".mjs")


def _outside_code_blocks(text: str) -> str:
    """The text without its fenced blocks of code, which no check reads."""
    lines, fenced, kept = text.split("\n"), None, []
    for line in lines:
        fence = _FENCE.match(line)
        if fence and fenced is None:
            fenced = fence[1][0] * len(fence[1])
        elif fence and fenced and fence[1].startswith(fenced) and not line.strip(" \t" + fence[1][0]):
            fenced = None
        elif fenced is None:
            kept.append(line)
    return "\n".join(kept)


class _Known:
    """What exists, read once for all chapters: the records, the settings, the tables, the runs and the decisions."""

    def __init__(self, context: CheckContext, tables: Sequence[TableRecord]) -> None:
        self.context = context
        self.features = {record["feature"] for record in context.features}
        self.steps = {record["stage"] for record in context.stages}
        self.datasets = {record["dataset"] for record in context.datasets}
        self.runs = set(context.manifest_ids)
        self.decisions = set(context.adr_ids)
        self.settings = set(context.config_values or {})
        folder = Path(context.repo_root) / TABLES
        self.tables = {path.stem for path in folder.glob(f"*{TABLE_SUFFIX}")} if folder.is_dir() else set()
        self.tables |= {record.name for record in tables}
        self.words = {*self.features, *self.steps, *self.datasets, *self.runs, *self.decisions, *self.settings,
                      *self.tables}
        self._code: dict[str, str] = {}

    def path_exists(self, path: str) -> bool:
        path = path.rstrip("/")
        return bool(path) and (self.context.exists(path) or bool(self.context.is_tracked(path) and "*" in path))

    def code_of(self, chapter: Chapter) -> str:
        """The text of the code files that the parts of a chapter name; a folder counts for all files below it."""
        if chapter.area not in self._code:
            root, texts = Path(self.context.repo_root), []
            for part in chapter.parts:
                for entry in part.code:
                    target = root / entry
                    files = ([Path(folder) / name for folder, _, names in os.walk(target) for name in names]
                             if target.is_dir() else [target])
                    texts += [self.context.read_text(str(file)) for file in files
                              if file.suffix in _CODE_SUFFIXES and file.is_file()]
            self._code[chapter.area] = "\n".join(texts)
        return self._code[chapter.area]

    def is_name(self, word: str, chapter: Chapter) -> bool:
        word = word.strip()
        if word in self.words or ("/" in word and " " not in word and self.path_exists(word)):
            return True
        code = self.code_of(chapter)
        return bool(word) and word in code and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", code) is not None


def _names_in_head(part: Part, known: _Known, has_settings: bool) -> List[str]:
    """What a head of a part names that does not exist, a message each."""
    unknown = []

    def look(key: str, names: Iterable[str], exists: set[str], what: str, where: str) -> None:
        unknown.extend(f"'{key}' names '{name}', which is no {what}: use an id from {where}, or remove it"
                       for name in names if name not in exists)

    look("features", part.features, known.features, "feature", "docs/registry/features/")
    look("steps", part.steps, known.steps, "step", "docs/registry/stages/")
    look("data", part.data, known.datasets, "data set", "docs/registry/data/")
    look("sources", [source["data"] for source in part.sources], known.datasets, "data set", "docs/registry/data/")
    if has_settings:
        look("settings", part.settings or {}, known.settings, "setting", "configs/base_bs.yml or the production overlay")
    unknown += [f"'tables' names '{name}', which is no file: name a table of {TABLES}/, or remove it"
                for name in part.tables if not known.path_exists(name)]
    unknown += [f"'code' names '{name}', which is no file or folder of the repository: correct the path"
                for name in part.code if not known.path_exists(name)]
    return unknown


def _names_in_text(text: str, file: str, chapter: Chapter, known: _Known) -> List[Finding]:
    free = _outside_code_blocks(text)
    messages = [f"{_NO_PICTURE}{name}]] needs the picture {README_PICTURES}/{name}.svg, which does not exist: name "
                "one of the pictures of the README" for name in _PICTURE.findall(free)
                if not known.path_exists(f"{README_PICTURES}/{name}.svg")]
    messages += [f"the text names the decision {number}, which does not exist in docs/decisions/: correct the number"
                 for number in dict.fromkeys(_DECISION.findall(free)) if number not in known.decisions]
    unknown = dict.fromkeys(match[2] for match in _SPAN.finditer(free) if not known.is_name(match[2], chapter))
    messages += [f"`{word}` stands in backticks, but is no feature, step, data set, setting, table, decision, run, path "
                 "or word of the code files of this chapter: write it without backticks, or name its code file under "
                 "'code' in the head of the part that describes it" for word in unknown]
    return [Finding(file, H3, FAIL, f"{file}: {message}") for message in messages]


def check_names(handbook: Handbook, context: CheckContext, tables: Sequence[TableRecord]) -> List[Finding]:
    """H3: one FAIL for each name in a head or a text that does not exist, and for a Validation without a run."""
    chapters = [chapter for chapter in handbook.chapters.values() if chapter.written]
    if not chapters:
        return [Finding(HANDBOOK, H3, OK, "no chapter has a text yet, so there are no names to check")]
    known = _Known(context, tables)
    findings: List[Finding] = []
    has_settings = bool(known.settings)
    if not has_settings and any(part.settings for chapter in chapters for part in chapter.parts):
        findings.append(Finding(HANDBOOK, H3, SKIP, "the settings named in the parts are not checked: the production "
                                                    "configuration cannot be composed (see the warning above)"))
    count = 0
    for chapter in chapters:
        for part in chapter.parts:
            findings += [Finding(part.file, H3, FAIL, f"{part.file}: {message}")
                         for message in _names_in_head(part, known, has_settings)]
        for item in (chapter, *chapter.parts):
            findings += _names_in_text(item.body, item.file, chapter, known)
            count += 1
        if chapter.comparison == "validation":
            section = split_sections(chapter.body).get("Validation", "")
            if not any(run in section for run in known.runs):
                findings.append(Finding(chapter.file, H3, FAIL, (
                    f"{chapter.file}: the section 'Validation' names no run manifest. Name the id of the run that the "
                    "comparison rests on, as in docs/runs/<id>.yml, or change 'comparison' to 'input'")))
    if not findings:
        findings.append(Finding(HANDBOOK, H3, OK, f"the names in {len(chapters)} chapters with {count} texts exist"))
    logger.info("[handbook] H3: %d names read in %d texts, %d findings", len(known.words), count, len(findings))
    return findings


# -- H4: completeness ------------------------------------------------------------------------------------------------

def _datasets_by_area(context: CheckContext, assignment: Assignment) -> tuple[dict[str, list[str]], list[str]]:
    """The data sets of each area, and those that no chapter has."""
    by_area: dict[str, list[str]] = defaultdict(list)
    without = []
    for record in context.datasets:
        areas = assignment.areas_of_dataset(record["dataset"])
        without += [] if areas else [record["dataset"]]
        for area in areas:
            by_area[area].append(record["dataset"])
    return by_area, without


def check_complete(handbook: Handbook, context: CheckContext, assignment: Assignment) -> List[Finding]:
    """H4: one FAIL for each active feature, production step and data set that no part names, and for a missing title."""
    findings: List[Finding] = []
    by_area, without = _datasets_by_area(context, assignment)
    written = [chapter for chapter in handbook.chapters.values() if chapter.written]
    where = 'Add it to {key} of the part that describes it, or write a new part (' + _NOTE + ', "Something new in the model").'

    def missing(chapter: Chapter, kind: str, name: str, key: str) -> Finding:
        folder = chapter.file.rpartition("/")[0]
        return Finding(chapter.file, H4, FAIL, f"{folder}: the {kind} '{name}' belongs to no part. " + where.format(key=key))

    for chapter in written:
        area = chapter.area
        named_features = {name for part in chapter.parts for name in part.features}
        named_steps = {name for part in chapter.parts for name in part.steps}
        named_data = {name for part in chapter.parts for name in (*part.data, *(source["data"] for source in part.sources))}
        for record in sorted((r for r in context.features if r["area"] == area and r["lifecycle"] == "active"),
                             key=lambda r: r["feature"]):
            if record["feature"] not in named_features:
                findings.append(missing(chapter, "active feature", record["feature"], "'features'"))
            if not record.get("plain_title"):
                findings.append(_plain(record["feature"], "features"))
        for record in sorted((r for r in context.stages if r["layer"] == area and r["production"]), key=lambda r: r["stage"]):
            if record["stage"] not in named_steps:
                findings.append(missing(chapter, "production step", record["stage"], "'steps'"))
            if not record.get("plain_title"):
                findings.append(_plain(record["stage"], "stages"))
        for name in sorted(by_area.get(area, ())):
            record = next(r for r in context.datasets if r["dataset"] == name)
            if name not in named_data:
                findings.append(missing(chapter, "data set", name, "'data' or 'sources'"))
            if not record.get("plain_title"):
                findings.append(_plain(name, "data"))
    stages_reading = {record["dataset"]: sorted(stage["stage"] for stage in _stages_reading(context, record["dataset"]))
                      for record in context.datasets if record.get("area") == "not_used"}
    for name, steps in sorted(stages_reading.items()):
        if steps:
            findings.append(Finding(f"docs/registry/data/{name}.yml", H4, FAIL, (
                f"docs/registry/data/{name}.yml: the data set is marked 'not_used', but the step(s) {', '.join(steps)} "
                "read it. Set 'area' to the area of the step, or remove the data set from 'inputs' and 'used_by' of the step")))
    if without:
        severity = FAIL if len(written) == len(MODEL_AREAS) else WARN
        later = "" if severity == FAIL else f" ({len(written)} of {len(MODEL_AREAS)} chapters have a text yet; this fails as soon as all have)"
        findings.append(Finding(HANDBOOK, H4, severity, (
            f"{len(without)} data set(s) belong to no chapter: {_some(sorted(without))}. Set 'area' in "
            f"docs/registry/data/<id>.yml to the model area whose chapter describes the data set, or to 'not_used'{later}")))
    if not findings:
        findings.append(Finding(HANDBOOK, H4, OK, f"{len(written)} chapters with a text name all their features, steps and data sets"))
    return findings


def _plain(name: str, folder: str) -> Finding:
    file = f"docs/registry/{folder}/{name}.yml"
    return Finding(file, H4, FAIL, f"{file}: the record has no plain title. Add 'plain_title' and 'plain_text' (a title and "
                                   "a sentence in plain English that the handbook shows)")


# -- H5: tables ------------------------------------------------------------------------------------------------------

def check_tables(context: CheckContext, tables: Sequence[TableRecord], record_problems: Sequence[Problem]) -> List[Finding]:
    """H5: one FAIL for each table without a record, record without a table, unknown or restricted data set, missing run,
    missing script and table that is too large."""
    root = Path(context.repo_root)
    findings = [Finding(problem.file, H5, FAIL, f"{problem.file}: {problem.message}") for problem in record_problems]
    folder = root / TABLES
    files = sorted(path.name for path in folder.iterdir() if path.is_file()) if folder.is_dir() else []
    records = {record.name: record for record in tables}
    bad_records = {Path(problem.file).stem for problem in record_problems}
    present = {name[:-len(TABLE_SUFFIX)] for name in files if name.endswith(TABLE_SUFFIX)}
    findings += [Finding(f"{TABLES}/{name}", H5, FAIL, f"{TABLES}/{name}: only tables ({TABLE_SUFFIX}) and their records "
                                                       f"({RECORD_SUFFIX}) belong in this folder: move or remove the file")
                 for name in files if not name.endswith((TABLE_SUFFIX, RECORD_SUFFIX))]
    findings += [Finding(f"{TABLES}/{name}{TABLE_SUFFIX}", H5, FAIL, (
        f"{TABLES}/{name}{TABLE_SUFFIX}: the table has no record. Write {TABLES}/{name}{RECORD_SUFFIX} with kind, description, "
        f'columns, datasets and command ({_NOTE}, "A table from a run")')) for name in sorted(present - set(records) - bad_records)]
    findings += [Finding(record.file, H5, FAIL, f"{record.file}: the record has no table {record.table}. Add the table or "
                                                "remove the record") for name, record in sorted(records.items()) if name not in present]
    licensing = {item["dataset"]: item["licensing"]["redistribution"] for item in context.datasets}
    runs = {item["id"] for item in context.manifests}
    sizes = {}
    for name, record in sorted(records.items()):
        for dataset in record.datasets:
            if dataset not in licensing:
                findings.append(Finding(record.file, H5, FAIL, f"{record.file}: the data set '{dataset}' is unknown. Use an id of "
                                                               "docs/registry/data/ in 'datasets'"))
            elif licensing[dataset] != "allowed":
                findings.append(Finding(record.file, H5, FAIL, (
                    f"{record.file}: the data set '{dataset}' has licensing.redistribution '{licensing[dataset]}', so "
                    "values of it must not be committed. Remove the table, or aggregate it so far that the data set is "
                    "no longer named in 'datasets' (only an allowed one may stay)")))
        if record.run is not None and record.run not in runs:
            findings.append(Finding(record.file, H5, FAIL, f"{record.file}: the run '{record.run}' has no manifest "
                                                           f"docs/runs/{record.run}.yml. Name a recorded run or record this one"))
        findings += [Finding(record.file, H5, FAIL, f"{record.file}: the script '{script}' does not exist. Correct 'scripts'")
                     for script in record.scripts if not (root / script).is_file()]
        if name in present:
            sizes[name] = (root / record.table).stat().st_size
            if sizes[name] > MAX_TABLE_BYTES:
                findings.append(Finding(record.table, H5, FAIL, (
                    f"{record.table}: the table has {sizes[name]:,} bytes, more than 1 MB. Aggregate it further or "
                    "write fewer columns")))
    if sum(sizes.values()) > MAX_TABLES_BYTES:
        findings.append(Finding(TABLES, H5, FAIL, (
            f"the tables of {TABLES}/ have {sum(sizes.values()):,} bytes together, more than 10 MB. Remove tables that no "
            "text uses, or aggregate them further")))
    if not findings:
        findings.append(Finding(HANDBOOK, H5, OK, f"{len(tables)} tables have a record, known data sets that may be "
                                                  f"redistributed, and a size below the limits"))
    return findings


def check_old_tables(context: CheckContext, tables: Sequence[TableRecord]) -> List[Finding]:
    """H6: one WARN for each result table whose run is older than the reference run of the README."""
    results = [record for record in tables if record.kind == "result" and record.run]
    if not results:
        return []
    dates = {item["id"]: str(item["date"]) for item in context.manifests}
    try:
        reference = json.loads(context.read_repo_text(README_FACTS))["run"]["id"]
        reference_date = date.fromisoformat(dates[reference])
    except (ValueError, KeyError, TypeError) as error:
        return [Finding(HANDBOOK, H6, SKIP, f"result tables are not compared with the reference run: {README_FACTS} "
                                            f"names no run with a manifest and a date ({type(error).__name__}: {error})")]
    findings = []
    for record in results:
        try:
            older = date.fromisoformat(dates[record.run]) < reference_date
        except (KeyError, ValueError):
            continue  # H5 reports a run without manifest
        if older:
            findings.append(Finding(record.file, H6, WARN, (
                f"the table {record.table} comes from the run {record.run} of {dates[record.run]}, older than the "
                f"reference run {reference} of {reference_date}. Make the table again from the newer run "
                f"({record.command}), or check that the old values still hold")))
    return findings


def check_handbook(context: CheckContext) -> List[Finding]:
    """Run all checks of the handbook. The records are read once and shared by the checks."""
    handbook = load_handbook(context.repo_root)
    if not handbook.chapters:  # H1 fails; nothing can be compared with the records
        return (check_chapters(handbook) + check_numbers(handbook, context.repo_root) + [
            Finding(HANDBOOK, check, SKIP, "not checked: no chapter could be read, see H1") for check in (H3, H4, H5)])
    tables, table_problems = load_table_records(context.repo_root)
    assignment = Assignment(context, handbook)
    return (check_chapters(handbook) + check_numbers(handbook, context.repo_root)
            + check_names(handbook, context, tables) + check_complete(handbook, context, assignment)
            + check_tables(context, tables, table_problems)
            + check_open_merges(handbook, context, assignment) + check_old_tables(context, tables))
