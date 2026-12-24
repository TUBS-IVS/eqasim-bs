"""The checks of the handbook (H1 to H6), called as one function by ``braunschweig.documentation.checks``.

H1 is the format of the files below ``docs/handbook/chapters/`` and ``pages/``: every model area has exactly one
chapter, and every head and every part is valid. A missing folder ``docs/handbook`` fails as well: in this repository
it is part of the checkout, and a repository without it has no handbook to check.
"""
from __future__ import annotations

from typing import List

from braunschweig.documentation.checks import FAIL, OK, CheckContext, Finding
from braunschweig.documentation.handbook import HANDBOOK
from braunschweig.documentation.handbook.chapters import Handbook, load_handbook

H1 = "H1-chapters"


def check_chapters(handbook: Handbook) -> List[Finding]:
    """H1: one FAIL for each wrong, missing or double chapter file and each wrong part or page."""
    findings = [Finding(problem.file, H1, FAIL, f"{problem.file}: {problem.message}") for problem in handbook.problems]
    if not findings:
        parts = sum(len(chapter.parts) for chapter in handbook.chapters.values())
        findings.append(Finding(HANDBOOK, H1, OK, f"{len(handbook.chapters)} chapters with {parts} parts and "
                                                  f"{len(handbook.pages)} pages are valid"))
    return findings


def check_handbook(context: CheckContext) -> List[Finding]:
    """Run all checks of the handbook."""
    handbook = load_handbook(context.repo_root)
    return check_chapters(handbook)
