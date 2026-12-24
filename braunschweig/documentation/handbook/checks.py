"""The checks of the handbook (H1 to H6), called as one function by ``braunschweig.documentation.checks``.

H1 is the format of the files below ``docs/handbook/chapters/`` and ``pages/``: every model area has exactly one
chapter, and every head and every part is valid. A missing folder ``docs/handbook`` fails as well: in this repository
it is part of the checkout, and a repository without it has no handbook to check.

H2 is the numbers in the texts: every one is found at its source, every stated relation holds, every mark exists and no
number is typed, neither into a text nor into a sentence of a head.
It covers the chapters that have a text, with their parts, and the written pages.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List

from braunschweig.documentation.checks import FAIL, OK, CheckContext, Finding
from braunschweig.documentation.handbook import HANDBOOK
from braunschweig.documentation.handbook.chapters import Chapter, Handbook, load_handbook
from braunschweig.documentation.handbook.numbers import Sources, functions_of, numbers_of, text_problems

logger = logging.getLogger("braunschweig")

H1 = "H1-chapters"
H2 = "H2-numbers"


def check_chapters(handbook: Handbook) -> List[Finding]:
    """H1: one FAIL for each wrong, missing or double chapter file and each wrong part or page."""
    findings = [Finding(problem.file, H1, FAIL, f"{problem.file}: {problem.message}") for problem in handbook.problems]
    if not findings:
        parts = sum(len(chapter.parts) for chapter in handbook.chapters.values())
        findings.append(Finding(HANDBOOK, H1, OK, f"{len(handbook.chapters)} chapters with {parts} parts and "
                                                  f"{len(handbook.pages)} pages are valid"))
    return findings


def check_numbers(handbook: Handbook, repo_root: str | Path) -> List[Finding]:
    """H2: one FAIL for each number without its source, broken relation, typed number and mark that does not exist."""
    sources = Sources(repo_root)
    items = [*(chapter for chapter in handbook.chapters.values() if chapter.written), *handbook.pages.values()]
    problems, texts, count = [], 0, 0
    for item in items:
        parts = item.parts if isinstance(item, Chapter) else ()
        numbers = numbers_of(item, sources, functions_of(item.area) if isinstance(item, Chapter) else {})
        problems += [*numbers.problems, *text_problems(item)]
        texts += 1 + len(parts)
        count += sum(len(text.numbers or {}) for text in (item, *parts))
    logger.info("[handbook] %d numbers in %d texts, %d problems", count, texts, len(problems))
    if not problems:
        return [Finding(HANDBOOK, H2, OK, f"{count} numbers in {texts} texts are found at their sources")]
    return [Finding(problem.file, H2, FAIL, f"{problem.file}: {problem.message}") for problem in problems]


def check_handbook(context: CheckContext) -> List[Finding]:
    """Run all checks of the handbook."""
    handbook = load_handbook(context.repo_root)
    return check_chapters(handbook) + check_numbers(handbook, context.repo_root)
