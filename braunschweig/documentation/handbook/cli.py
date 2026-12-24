"""The commands of the handbook.

    python -m braunschweig.documentation handbook open [<chapter>]
    python -m braunschweig.documentation handbook checked <chapter> [870 ...]

``open`` lists the merges that a chapter does not reflect yet, with the files and settings that concern it.
``checked`` records in an empty commit that somebody read the text against a change and that nothing has to be
corrected: without numbers for what this branch changes, with numbers for open merges of main. A number is written 870
or '#870' in quotes (most shells take an unquoted # for the start of a comment), a merge of the Java repository
eqasim-java-bs#70, a merge without a number by its commit id.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from braunschweig.documentation.checks import CheckContext
from braunschweig.documentation.handbook.assignment import JAVA_AREA, Assignment
from braunschweig.documentation.handbook.chapters import Chapter, Handbook, load_handbook
from braunschweig.documentation.handbook.history import (HistoryError, Merge, branch_change, git, git_paths, is_item,
                                                         merges_since_written, open_merges, read_java_merges)

#: This checkout: the file is <root>/braunschweig/documentation/handbook/cli.py
REPO_ROOT = Path(__file__).resolve().parents[3]


class CommandError(RuntimeError):
    """A command that cannot be carried out; the message says why and what to do."""


def _handbook(root: Path) -> Handbook:
    handbook = load_handbook(root)
    if handbook.problems:  # a part that cannot be read names no files, so a list of open merges would be too short
        raise CommandError("correct these files first:\n" + "\n".join(
            f"  {problem.file}: {problem.message}" for problem in handbook.problems))
    return handbook


def _chapter(handbook: Handbook, area: str) -> Chapter:
    if area not in handbook.chapters:
        raise CommandError(f"there is no chapter '{area}': the chapters are {', '.join(handbook.chapters)}")
    return handbook.chapters[area]


def _java_merges(chapter: Chapter) -> list[Merge]:
    if not chapter.written_against_java:
        raise HistoryError(f"{chapter.file}: written_against_java is missing, so the open merges of the Java repository "
                           "are unknown: add the commit of its main that the text was written against")
    with tempfile.TemporaryDirectory(prefix="handbook-java-") as folder:
        return read_java_merges(chapter.written_against_java, Path(folder) / "clone")


def _open(root: Path, chapters: Sequence[Chapter], assignment: Assignment) -> dict[str, list[Merge]]:
    """The open merges of each written chapter, with what the commits of this branch settle taken out."""
    if not chapters:
        return {}
    branch = branch_change(root)
    merges = [*([branch] if branch else []), *merges_since_written(root, chapters)]
    for chapter in chapters:
        if chapter.area == JAVA_AREA:
            merges += _java_merges(chapter)
    return {chapter.area: [merge for merge in open_merges(chapter, merges, assignment) if merge.commit]
            for chapter in chapters}


def _open_command(root: Path, area: str | None) -> None:
    handbook = _handbook(root)
    chapters = [_chapter(handbook, area)] if area else list(handbook.chapters.values())
    written = [chapter for chapter in chapters if chapter.written]
    if not written:
        print(f"The chapter {area} has no text yet." if area else "No chapter has a text yet.")
    assignment = Assignment(CheckContext(str(root), use_dag_extraction=False), handbook)
    for area_of_chapter, merges in _open(root, written, assignment).items():
        print(f"{area_of_chapter}: {len(merges)} open merge(s)")
        for merge in merges:
            print(f"  {merge.label}  {merge.title}  ({merge.date[:10]})")
            for reason in assignment.areas_of_change(merge)[area_of_chapter]:
                print(f"      {reason}")


def _checked_command(root: Path, area: str, names: Sequence[str]) -> None:
    items = [f"#{name}" if name.isdigit() and len(name) < 7 else name for name in names]
    for item in items:
        if not is_item(item):
            raise CommandError(f"'{item}' names no merge: write 870, eqasim-java-bs#70 or a commit id of at least 7 characters")
    if git(root, "branch", "--show-current") == "main":
        raise CommandError("this is the branch main, which gets commits only by pull requests: switch to a branch first")
    staged = git_paths(root, "diff", "--cached", "--name-only", "-z")
    if staged:
        raise CommandError("these files are staged and would get into the commit, which has to stay empty; commit or "
                           "unstage them first:\n" + "\n".join(f"  {path}" for path in staged))
    handbook = _handbook(root)
    chapter = _chapter(handbook, area)
    assignment = Assignment(CheckContext(str(root), use_dag_extraction=False), handbook)
    if items:
        merges = _open(root, [chapter], assignment)[area] if chapter.written else []
        wrong = [item for item in items if not any(merge.is_named_by(item) for merge in merges)]
        if wrong:
            raise CommandError(f"not open for the chapter {area}: {', '.join(wrong)}. Open are: "
                               f"{', '.join(merge.label for merge in merges) or 'none'}")
    else:
        branch = branch_change(root)
        if branch is None or area not in assignment.areas_of_change(branch):
            # Probably an unquoted #870, which the shell has dropped; the line would close nothing and look as if it did.
            merges = _open(root, [chapter], assignment)[area] if chapter.written else []
            raise CommandError(f"this branch changes nothing that the chapter {area} describes. To close merges of main, "
                               f"name them (870, or '#870' in quotes). Open are: "
                               f"{', '.join(merge.label for merge in merges) or 'none'}")
    line = " ".join([f"Handbook-checked: {area}", *items])
    git(root, "commit", "--allow-empty", "-m", line)
    print(f"Recorded in {git(root, 'rev-parse', '--short', 'HEAD')}: {line}")
    print("It closes the named merges." if items else "It covers what this branch changes, and no earlier merge.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m braunschweig.documentation handbook", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("open", help="list the merges that a chapter does not reflect yet")
    listing.add_argument("chapter", nargs="?", help="a model area such as fleet; without it all chapters with a text")
    checked = commands.add_parser("checked", help="record that the text of a chapter needs no change")
    checked.add_argument("chapter")
    checked.add_argument("merges", nargs="*", help="open merges of main: 870, '#870', eqasim-java-bs#70 or a commit id")
    return parser


def main(argv: Sequence[str], repo_root: str | Path | None = None) -> int:
    """Run one command in ``repo_root`` (None = this checkout); returns 1 with a message on stderr if it cannot."""
    arguments = _parser().parse_args(argv)
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    try:
        if arguments.command == "open":
            _open_command(root, arguments.chapter)
        else:
            _checked_command(root, arguments.chapter, arguments.merges)
    except (CommandError, HistoryError) as error:
        print(f"handbook {arguments.command}: {error}", file=sys.stderr)
        return 1
    return 0
