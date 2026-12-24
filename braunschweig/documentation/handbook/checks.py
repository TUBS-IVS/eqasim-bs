"""The checks of the handbook (H1 to H6), called as one function by ``braunschweig.documentation.checks``.

H1 is the format of the files below ``docs/handbook/chapters/`` and ``pages/``: every model area has exactly one
chapter, and every head and every part is valid. A missing folder ``docs/handbook`` fails as well: in this repository
it is part of the checkout, and a repository without it has no handbook to check.

H2 is the numbers in the texts: every one is found at its source, every stated relation holds, every mark exists and no
number is typed, neither into a text nor into a sentence of a head.
It covers the chapters that have a text, with their parts, and the written pages. Of a chapter without a text it reads
the head only, because the start page shows it.

H6 names the chapters whose text may be behind: those whose code, settings or tables this branch changes, and those
with open merges. It always warns, because a text that is behind never stops a pull request. It covers this repository
only: the merges of eqasim-java-bs need the network and are listed by ``handbook open matsim``.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Sequence

from braunschweig.documentation.checks import FAIL, OK, SKIP, WARN, CheckContext, Finding
from braunschweig.documentation.handbook import HANDBOOK
from braunschweig.documentation.handbook.assignment import Assignment
from braunschweig.documentation.handbook.chapters import CHAPTER_FILE, Chapter, Handbook, Problem, load_handbook
from braunschweig.documentation.handbook.history import (HistoryError, Merge, NoMainError, branch_change,
                                                         merges_since_written, misread_lines, open_merges)
from braunschweig.documentation.handbook.numbers import Sources, functions_of, numbers_of, text_problems

logger = logging.getLogger("braunschweig")

H1 = "H1-chapters"
H2 = "H2-numbers"
H6 = "H6-open-merges"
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


def gap_problems(handbook: Handbook, sources: Sources) -> List[Problem]:
    """Whatever fails in H1 to H5, for the pages: each of them is a gap that the site shows."""
    return [*handbook.problems, *number_problems(handbook, sources)[0]]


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


def check_open_merges(handbook: Handbook, context: CheckContext) -> List[Finding]:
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
        assignment = Assignment(context, handbook)
        for chapter in chapters:
            opened = open_merges(chapter, merges, assignment)
            if branch in opened:
                findings.append(Finding(chapter.file, H6, WARN, (
                    f"this branch changes what the chapter {chapter.area} describes ({_touched(chapter, branch, assignment)}). "
                    f"Read these texts and correct them in this branch, or record that they need no change: {command} "
                    f"checked {chapter.area}")))
            merged = [merge.label for merge in opened if merge.commit]
            if merged:
                findings.append(Finding(chapter.file, H6, WARN, (
                    f"{len(merged)} merge(s) are not reflected in the text yet: {_some(merged)}. {command} open "
                    f"{chapter.area} lists them")))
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


def check_handbook(context: CheckContext) -> List[Finding]:
    """Run all checks of the handbook."""
    handbook = load_handbook(context.repo_root)
    return (check_chapters(handbook) + check_numbers(handbook, context.repo_root)
            + check_open_merges(handbook, context))
