"""The commands of the handbook.

    python -m braunschweig.documentation handbook open [<chapter>]
    python -m braunschweig.documentation handbook checked <chapter> [870 ...]
    python -m braunschweig.documentation handbook build [--chapter <chapter>] [--pages-only] [--offline]
    python -m braunschweig.documentation handbook check [--site] [--browser [--page <address>] [--shots <folder>]]

``open`` lists the merges that a chapter does not reflect yet, with the files and settings that concern it.
``checked`` records in an empty commit that somebody read the text against a change and that nothing has to be
corrected: without numbers for what this branch changes, with numbers for open merges of main. A number is written 870
or '#870' in quotes (most shells take an unquoted # for the start of a comment), a merge of the Java repository
eqasim-java-bs#70, a merge without a number by its commit id.

``build`` writes the site to docs/handbook/_build/ and ends with 0 if it is complete, with 3 if something is missing on
its pages (listed in gaps.json) and with 1 if it was not built. ``check`` runs the checks H1 to H6 and looks through the
built site if there is one; it ends with 1 if something is wrong. ``check --site`` looks through the built site only, and
``check --browser`` uses its pages in a browser only: chapters, written pages, lists and one record of each kind, or the page
--page. --shots writes a picture of each of them, in the light and the dark theme.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from braunschweig.documentation.checks import FAIL, OK, CheckContext
from braunschweig.documentation.handbook import build, browser_check, site_check
from braunschweig.documentation.handbook.assignment import JAVA_AREA, Assignment
from braunschweig.documentation.handbook.chapters import Chapter, Handbook, load_handbook
from braunschweig.documentation.handbook.checks import check_handbook
from braunschweig.documentation.handbook.history import (HistoryError, Merge, branch_change, git, git_paths, is_item,
                                                         java_merges_of, merges_since_written, open_merges, with_needed_messages)
from braunschweig.documentation.handbook.issues import IssuesUnavailable
from braunschweig.documentation.handbook.site import SiteError

#: This checkout: the file is <root>/braunschweig/documentation/handbook/cli.py
REPO_ROOT = Path(__file__).resolve().parents[3]

#: The exit code of a site that was built although something is missing on its pages.
WITH_GAPS = 3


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


def _open(root: Path, chapters: Sequence[Chapter], assignment: Assignment) -> dict[str, list[Merge]]:
    """The open merges of each written chapter, with what the commits of this branch settle taken out; needs the network."""
    if not chapters:
        return {}
    branch = branch_change(root)
    merges = [*([branch] if branch else []), *merges_since_written(root, chapters)]
    for chapter in chapters:
        if chapter.area == JAVA_AREA:
            merges += java_merges_of(chapter)
    merges = with_needed_messages(chapters, merges, assignment)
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


def _build_command(root: Path, target: Path, area: str | None, pages_only: bool, offline: bool) -> int:
    missing = [] if pages_only else build.missing_packages()
    if missing:
        python = os.path.basename(sys.executable)
        raise CommandError(f"this Python has no {', '.join(missing)}. In an environment with Python 3.13 or newer run\n"
                           f"  {python} -m pip install -r {build.REQUIREMENTS}\n"
                           f"  {python} -m braunschweig.documentation handbook build\n"
                           "or add --pages-only to write the pages as Markdown only")
    prepared = build.prepare(root, target, area=area, offline=offline)
    gaps = prepared.gaps
    if not pages_only:
        code = build.build_html(target / build.SOURCE, target / build.HTML)
        if code != 0:
            raise CommandError(f"Sphinx ended with {code}. Its warnings above name the page below {target / build.SOURCE}; "
                               "correct the record or the text that the page shows")
        gaps += tuple(build.formula_gaps(target / build.SOURCE))
        build.write_gaps(target, gaps)
    for gap in gaps:
        print(f"gap on the page {gap.page}{f', part {gap.part}' if gap.part else ''}: {gap.message}", file=sys.stderr)
    print(f"{prepared.pages} pages with {len(gaps)} gap(s): {target / (build.SOURCE if pages_only else build.HTML)}")
    return WITH_GAPS if gaps else 0


def _check_command(root: Path, target: Path, site_only: bool, browser: bool, page: str | None, shots: str | None) -> int:
    folder = target / build.HTML
    wrong = 0
    if (page or shots) and not browser:
        raise CommandError("--page and --shots belong to --browser")
    if (site_only or browser) and not folder.is_dir():
        raise CommandError(f"there is no built site in {folder}: run 'handbook build' first")
    if browser:
        problems = browser_check.check_browser(folder, page, Path(shots) if shots else None)
        wrong += len(problems)
        for problem in problems:
            print(f"{FAIL} [browser] {problem}")
        if not site_only:
            print(f"{wrong} problem(s) in the browser")
            return 1 if wrong else 0
    if not (site_only or browser):
        for finding in check_handbook(CheckContext(str(root), use_dag_extraction=False)):
            wrong += finding.severity == FAIL
            if finding.severity != OK:
                print(finding)
    if folder.is_dir():
        problems = site_check.problems(folder)
        wrong += len(problems)
        for problem in problems:
            print(f"{FAIL} [site] {problem}")
    print(f"{wrong} problem(s){'' if folder.is_dir() else '; no built site was checked'}")
    return 1 if wrong else 0


def _target(root: Path, folder: str | None) -> Path:
    return Path(folder) if folder else root / build.DEFAULT_TARGET


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m braunschweig.documentation handbook", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("open", help="list the merges that a chapter does not reflect yet")
    listing.add_argument("chapter", nargs="?", help="a model area such as fleet; without it all chapters with a text")
    checked = commands.add_parser("checked", help="record that the text of a chapter needs no change")
    checked.add_argument("chapter")
    checked.add_argument("merges", nargs="*", help="open merges of main: 870, '#870', eqasim-java-bs#70 or a commit id")
    building = commands.add_parser("build", help="build the site")
    building.add_argument("--chapter", help="only the page of this chapter, without the pages of the records")
    building.add_argument("--pages-only", action="store_true", help="write the pages as Markdown and do not run Sphinx")
    building.add_argument("--offline", action="store_true", help="read nothing from the network; the pages say what is not included")
    checking = commands.add_parser("check", help="run the checks H1 to H6 and look through the built site")
    checking.add_argument("--site", action="store_true", help="look through the built site only")
    checking.add_argument("--browser", action="store_true", help="use the pages of the built site in a browser only")
    checking.add_argument("--page", help="with --browser: only this page, by its address inside the site, such as model/fleet")
    checking.add_argument("--shots", help="with --browser: a folder for a picture of each page")
    for command in (building, checking):
        command.add_argument("--target", help=f"the folder of the build, {build.DEFAULT_TARGET}/ by default")
    return parser


def main(argv: Sequence[str], repo_root: str | Path | None = None) -> int:
    """Run one command in ``repo_root`` (None = this checkout); returns 1 with a message on stderr if it cannot.

    The other exit codes of ``build`` and ``check`` are described at the top of this file.
    """
    arguments = _parser().parse_args(argv)
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    try:
        if arguments.command == "open":
            _open_command(root, arguments.chapter)
        elif arguments.command == "checked":
            _checked_command(root, arguments.chapter, arguments.merges)
        elif arguments.command == "build":
            return _build_command(root, _target(root, arguments.target), arguments.chapter, arguments.pages_only, arguments.offline)
        else:
            return _check_command(root, _target(root, arguments.target), arguments.site, arguments.browser, arguments.page, arguments.shots)
    except IssuesUnavailable as error:
        print(f"handbook {arguments.command}: {error}. To build without the known problems and the Java merges, add --offline",
              file=sys.stderr)
        return 1
    except HistoryError as error:
        print(f"handbook {arguments.command}: {error}", file=sys.stderr)
        if arguments.command == "build" and not arguments.offline:
            print("Without a connection to origin, --offline builds the site; its pages then say what was not read.", file=sys.stderr)
        return 1
    except (CommandError, SiteError, build.BuildError, browser_check.BrowserCheckError) as error:
        print(f"handbook {arguments.command}: {error}", file=sys.stderr)
        return 1
    return 0
