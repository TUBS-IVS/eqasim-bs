"""The merges of ``main``, the lines ``Handbook-checked`` in them, and which merges a chapter does not reflect yet.

A line in a commit message records that somebody compared a chapter with a change:

- ``Handbook-checked: fleet`` closes the merge that holds the line, for this chapter;
- ``Handbook-checked: fleet #870 4c7fb1fb6`` closes the named earlier merges, by number or by commit; a merge of the
  Java repository is named ``eqasim-java-bs#70``.

The own commits of a merge M are ``M^1..M``. Commits that the branch took over from ``main`` are reachable from M^1 and
therefore not among them, so a line of somebody else never closes M. A squash merge holds its commits in its message.

A merge that is open but not listed would let a page claim that a text is up to date. Whatever makes the answer
unsure therefore raises ``HistoryError``: a shallow clone, a folder without its own git repository, no
``origin/main``, a commit that does not exist, a list of merges that ends too early.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence

import yaml

from braunschweig.config_compose import deep_merge
from braunschweig.documentation.checks import BASE_CONFIG, PRODUCTION_OVERLAY
from braunschweig.documentation.handbook import JAVA_URL, REPO_URL
from braunschweig.documentation.handbook.chapters import CHAPTERS, Chapter
from braunschweig.documentation.schema import MODEL_AREAS

if TYPE_CHECKING:
    from braunschweig.documentation.handbook.assignment import Assignment

logger = logging.getLogger("braunschweig")

MAIN = "refs/remotes/origin/main"
REPOSITORY = REPO_URL.rsplit("/", 1)[1]
JAVA_REPOSITORY = JAVA_URL.rsplit("/", 1)[1]
#: The Java code of the model; other files of that repository concern no chapter.
JAVA_CODE = ("core/src/main/", "braunschweig/src/main/")
_CONFIGS = tuple(path.replace(os.sep, "/") for path in (BASE_CONFIG, PRODUCTION_OVERLAY))
#: Seconds until a git command, which may wait for the network, counts as failed.
_TIMEOUT_SECONDS = 600


class HistoryError(RuntimeError):
    """The history cannot answer which merges are open; the message says what is missing and how to get it."""


class NoMainError(HistoryError):
    """There is no ``origin/main`` at all, so there is nothing to compare with."""


@dataclass(frozen=True)
class Checked:
    """One line ``Handbook-checked``; no items = the merge that holds the line."""

    area: str
    items: tuple[str, ...]


@dataclass(frozen=True)
class Merge:
    """One step of ``main``: a merge commit, a squash merge or a direct commit (``number`` is None).

    ``commit`` and ``date`` (UTC) are empty for the branch that ``branch_change`` describes: it is no merge yet.
    """

    commit: str
    date: str
    number: int | None
    title: str
    files: tuple[str, ...]
    settings: tuple[str, ...]
    checked: tuple[Checked, ...]
    repository: str = REPOSITORY

    @property
    def label(self) -> str:
        """The name that a line ``Handbook-checked`` uses for it."""
        if self.number is None:
            return self.commit[:9]
        return f"#{self.number}" if self.repository == REPOSITORY else f"{self.repository}#{self.number}"

    def is_named_by(self, item: str) -> bool:
        """``item`` is the number or, with at least 7 characters, the beginning of the commit id."""
        return bool(self.commit) and (item == self.label or ("#" not in item and self.commit.startswith(item)))


# -- git ---------------------------------------------------------------------------------------------------------------

def _run(root: str | Path, *arguments: str, stdin: bytes | None = None) -> bytes:
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # never wait for a password
    try:
        completed = subprocess.run(["git", *arguments], cwd=root, input=stdin, capture_output=True, check=False,
                                   env=environment, timeout=_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as error:
        raise HistoryError(f"git {arguments[0]} did not run in {root}: {error}") from error
    if completed.returncode != 0:
        reason = " ".join(completed.stderr.decode("utf-8", "replace").split())
        raise HistoryError(f"git {arguments[0]} failed: {reason or f'exit code {completed.returncode}'}")
    return completed.stdout


def git(root: str | Path, *arguments: str) -> str:
    """The output of a git command without the white space around it; raises ``HistoryError`` if it fails."""
    return _run(root, *arguments).decode("utf-8", "replace").strip()


def git_paths(root: str | Path, *arguments: str) -> list[str]:
    """The paths that a git command lists; it needs the option ``-z``, so that no name is quoted."""
    return [path for path in _run(root, *arguments).decode("utf-8", "replace").split("\0") if path]


def _exists(root: str | Path, commit: str) -> bool:
    try:
        return bool(git(root, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"))
    except HistoryError:
        return False


def _main(root: str | Path) -> str:
    """The commit of ``origin/main``, after checking that its history is complete."""
    try:
        shallow, folder, main = git(root, "rev-parse", "--is-shallow-repository", "--show-prefix", f"{MAIN}^{{commit}}").split("\n")
    except HistoryError as error:
        try:
            git(root, "rev-parse", "--git-dir")
        except HistoryError:
            raise NoMainError(f"{root} is no git repository (a downloaded ZIP has no history): use a clone") from error
        raise NoMainError("there is no origin/main, which holds the merges: run git fetch origin main") from error
    if folder:  # the folder lies inside another repository, whose history says nothing about it
        raise NoMainError(f"{root} is no git repository of its own (a downloaded ZIP has no history): use a clone")
    if shallow == "true":
        raise HistoryError("the clone is shallow, so older merges are missing: run git fetch --unshallow, or check out "
                           "with fetch-depth: 0 in a workflow")
    return main


# -- the lines in the messages -----------------------------------------------------------------------------------------

_LINE = re.compile(r"\s*(?:[*+-]\s+)?handbook[-_ ]checked\s*:", re.IGNORECASE)
_CHECKED = re.compile(r"\s*(?:[*+-]\s+)?Handbook-checked:\s*(\w+)(?:[\s,]+(.*))?", re.IGNORECASE)
_ITEM = re.compile(rf"#[1-9]\d*|{re.escape(JAVA_REPOSITORY)}#[1-9]\d*|[0-9a-f]{{7,40}}")


def is_item(text: str) -> bool:
    """Whether a line ``Handbook-checked`` can name a merge like this."""
    return _ITEM.fullmatch(text) is not None


def parse_checked(message: str) -> tuple[list[Checked], list[str]]:
    """The lines ``Handbook-checked`` of a commit message, and those that were not understood."""
    understood, misread = [], []
    for line in message.splitlines():
        if not _LINE.match(line):
            continue
        hit = _CHECKED.fullmatch(line)
        items = tuple(item for item in re.split(r"[\s,]+", hit[2] or "") if item) if hit else ()
        if hit and hit[1] in MODEL_AREAS and all(map(is_item, items)):
            understood.append(Checked(hit[1], items))
        else:
            misread.append(line.strip())
    return understood, misread


# -- the production configuration --------------------------------------------------------------------------------------

#: The C loader reads the base configuration in 0.02 s instead of 0.4 s, with the same result.
_YamlLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _Configurations:
    """The settings of the production configuration at a commit; each version of a file is parsed once."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)
        self._parsed: dict[bytes, dict] = {}
        self._files: dict[str, bytes] = {}

    def load(self, commits: Iterable[str]) -> None:
        """Fetch the files of all commits with one git command."""
        names = [f"{commit}:{path}" for commit in commits for path in _CONFIGS]
        if not names:
            return
        output = _run(self._root, "cat-file", "--batch", stdin="".join(f"{name}\n" for name in names).encode())
        position = 0
        for name in names:
            end = output.index(b"\n", position)
            header, position = output[position:end], end + 1
            if header.endswith(b" missing"):  # the file did not exist yet
                self._files[name] = b""
                continue
            size = int(header.rsplit(b" ", 1)[1])
            self._files[name] = output[position:position + size]
            position += size + 1

    def at(self, commit: str) -> dict:
        return self._settings([(self._files[f"{commit}:{path}"], f"{path} at {commit[:9]}") for path in _CONFIGS])

    def in_working_copy(self) -> dict:
        files = [self._root / path for path in _CONFIGS]
        return self._settings([(file.read_bytes() if file.is_file() else b"", str(file)) for file in files])

    def _settings(self, files: Sequence[tuple[bytes, str]]) -> dict:
        base, overlay = (self._parse(content, place) for content, place in files)
        return deep_merge(base, overlay)[0].get("config") or {}

    def _parse(self, content: bytes, place: str) -> dict:
        if content not in self._parsed:
            try:
                document = yaml.load(content, _YamlLoader) or {}  # a SafeLoader
            except yaml.YAMLError as error:
                raise HistoryError(f"{place} is not valid YAML, so its changed settings are unknown: {error}") from error
            if not isinstance(document, dict):
                raise HistoryError(f"{place} is no mapping, so its changed settings are unknown")
            self._parsed[content] = document
        return self._parsed[content]


def _same(old: object, new: object) -> bool:
    """Equal in type and value: for Python ``True == 1``, for a setting this is a change."""
    if type(old) is not type(new):
        return False
    if isinstance(old, dict):
        return old.keys() == new.keys() and all(_same(value, new[key]) for key, value in old.items())
    if isinstance(old, list):
        return len(old) == len(new) and all(map(_same, old, new))
    return repr(old) == repr(new)


def _changed_settings(old: Mapping, new: Mapping) -> tuple[str, ...]:
    return tuple(sorted(str(key) for key in old.keys() | new.keys()
                        if key not in old or key not in new or not _same(old[key], new[key])))


# -- the main line ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Commit:
    id: str
    parents: tuple[str, ...]
    date: str
    message: str
    files: tuple[str, ...]


def _log(root: str | Path, *arguments: str) -> list[_Commit]:
    # Renames are not looked for: a renamed file then counts as deleted and added, that is under both names, as it
    # should, and in a clone without file contents (--filter=blob:none) nothing has to be fetched.
    output = _run(root, "-c", "log.showRoot=true", "-c", "log.showSignature=false", "log", "-z", "--encoding=UTF-8",
                  "--no-renames", "--format=%x1e%H%x1f%P%x1f%ct%x1f%B%x1f", *arguments, "--").decode("utf-8", "replace")
    commits = []
    for record in output.split("\x1e")[1:]:
        try:
            commit, parents, seconds, rest = record.split("\x1f", 3)
            message, files = rest.rsplit("\x1f", 1)
            date = datetime.fromtimestamp(int(seconds), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError as error:
            raise HistoryError(f"the output of git log cannot be read near {record[:60]!r}") from error
        commits.append(_Commit(commit, tuple(parents.split()), date, message,
                               tuple(sorted({path for path in files.replace("\n", "\0").split("\0") if path}))))
    return commits


def _line(root: str | Path, tip: str, since: str | None = None, limit: int | None = None) -> list[_Commit]:
    """The first-parent line of ``tip`` with the changes against the first parent, newest first."""
    return _log(root, "--first-parent", "-m", "--name-only", *([f"--max-count={limit}"] if limit is not None else []),
                tip, *([f"^{since}"] if since else []))


_MERGE_SUBJECT = re.compile(r"Merge pull request #(\d+) from \S+")
_SQUASH_SUFFIX = re.compile(r"\s*\(#(\d+)\)\s*$")


def _describe(message: str) -> tuple[int | None, str, str]:
    """Number and title of the pull request, and the message without the number that GitHub appends to the subject."""
    subject, _, body = message.strip().partition("\n")
    if hit := _MERGE_SUBJECT.match(subject):
        title = next((line.strip() for line in body.split("\n") if line.strip()), subject)
        return int(hit[1]), title, message
    if hit := _SQUASH_SUFFIX.search(subject):
        title = subject[:hit.start()]
        return int(hit[1]), title, f"{title}\n{body}"
    return None, subject, message


def _own_messages(root: str | Path, line: Sequence[_Commit]) -> dict[str, list[str]]:
    """The messages of ``M^1..M`` without M itself, for each commit M of the line (newest first)."""
    if not any(len(commit.parents) > 1 for commit in line):
        return {}
    before = [f"^{parent}" for parent in line[-1].parents[:1]]
    known = {commit.id: commit for commit in _log(root, "--no-patch", line[0].id, *before)}
    messages, seen = {}, set()
    for commit in reversed(line):  # what an older merge brought is reachable from M^1 and does not belong to M
        seen.add(commit.id)
        waiting, own = list(commit.parents[1:]), []
        while waiting:
            identifier = waiting.pop()
            if identifier not in seen and identifier in known:
                seen.add(identifier)
                own.append(known[identifier].message)
                waiting += known[identifier].parents
        messages[commit.id] = own
    return messages


def read_merges(repo_root: str | Path, since: str | None = None, limit: int | None = None) -> list[Merge]:
    """The merges of ``origin/main``, newest first; with ``since`` only those that this commit does not contain."""
    main = _main(repo_root)
    try:
        line = _line(repo_root, main, since, limit)
    except HistoryError as error:
        if since is None or _exists(repo_root, since):
            raise
        raise HistoryError(f"the commit {since} does not exist in this repository: name a commit of main") from error
    own_messages = _own_messages(repo_root, line)
    configurations = _Configurations(repo_root)
    touched = [commit for commit in line if not set(_CONFIGS).isdisjoint(commit.files)]
    configurations.load(dict.fromkeys(name for commit in touched for name in (commit.id, *commit.parents[:1])))
    settings = {commit.id: _changed_settings(configurations.at(commit.parents[0]) if commit.parents else {},
                                             configurations.at(commit.id)) for commit in touched}
    merges = []
    for commit in line:
        number, title, message = _describe(commit.message)
        checked: list[Checked] = []
        for text in (message, *own_messages.get(commit.id, ())):
            understood, misread = parse_checked(text)
            checked += understood
            for wrong in misread:
                logger.info("[handbook] %s holds a line that is not understood and closes nothing: %s", commit.id[:9], wrong)
        merges.append(Merge(commit.id, commit.date, number, title, commit.files, settings.get(commit.id, ()), tuple(checked)))
    return merges


@lru_cache(maxsize=256)  # two commit ids have one answer, and most chapters share a few starts
def _came_after(root: str | Path, tip: str, start: str) -> tuple[str, ...]:
    """The commits of the first-parent line of ``tip`` that came after ``start``, newest first.

    A merge came after ``start`` if ``start`` does not contain it: whoever wrote the text at ``start`` had not seen it.
    On the main line these are all later merges. A commit of a branch contains what main had when the branch began or
    last took over main; what main got after that came after it. The one exception is the merge that brought ``start``
    itself to main: its change was in front of the writer.
    """
    line = [entry.split() for entry in git(root, "rev-list", "--first-parent", "--parents", tip, f"^{start}").splitlines()]
    after = [entry[0] for entry in line]
    if line and line[-1][1:2] != [start]:  # ``start`` is no commit of the main line itself
        descendants = set(git(root, "rev-list", "--ancestry-path", tip, f"^{start}").splitlines())
        brought = [commit for commit in after if commit in descendants][-1:]
        after = [commit for commit in after if commit not in brought]
    return tuple(after)


# -- the Java repository ----------------------------------------------------------------------------------------------

def read_java_merges(since: str, clone: Path) -> list[Merge]:
    """The merges of eqasim-java-bs after ``since`` that change the code of the model, newest first.

    ``clone`` is made without file contents if it does not exist, and otherwise brought up to date. Of the changed
    files only those below ``JAVA_CODE`` are kept.
    """
    if clone.exists():
        _run(clone, "fetch", "-q", "origin")
    else:
        clone.parent.mkdir(parents=True, exist_ok=True)
        _run(clone.parent, "clone", "-q", "--filter=blob:none", "--no-checkout", JAVA_URL, str(clone))
    main = _main(clone)
    if not _exists(clone, since):
        raise HistoryError(f"written_against_java names the commit {since}, which does not exist in {JAVA_REPOSITORY}: "
                           "name a commit of its main")
    after = set(_came_after(clone, main, since))
    merges = []
    for commit in _line(clone, main, since):
        files = tuple(path for path in commit.files if path.startswith(JAVA_CODE))
        if files and commit.id in after:
            number, title, _ = _describe(commit.message)
            merges.append(Merge(commit.id, commit.date, number, title, files, (), (), JAVA_REPOSITORY))
    return merges


def java_merges_of(chapter: Chapter) -> list[Merge]:
    """The merges of the Java repository after ``written_against_java`` of the chapter, from a clone that is thrown away."""
    if not chapter.written_against_java:
        raise HistoryError(f"{chapter.file}: written_against_java is missing, so the open merges of the Java repository "
                           "are unknown: add the commit of its main that the text was written against")
    with tempfile.TemporaryDirectory(prefix="handbook-java-") as folder:
        return read_java_merges(chapter.written_against_java, Path(folder) / "clone")


# -- the branch -------------------------------------------------------------------------------------------------------

def _branch_messages(root: str | Path) -> list[str]:
    """The messages of the commits that are not on main."""
    return [commit.message for commit in _log(root, "--no-patch", "HEAD", f"^{MAIN}")]


def branch_change(repo_root: str | Path) -> Merge | None:
    """What this branch changes since ``origin/main``, uncommitted and new files included; None if it changes nothing.

    What the branch took over from main is no change of the branch.
    """
    _main(repo_root)
    base = git(repo_root, "merge-base", MAIN, "HEAD")
    files = {*git_paths(repo_root, "diff", "-z", "--name-only", "--no-renames", base, "--"),
             *git_paths(repo_root, "ls-files", "-z", "--others", "--exclude-standard")}
    messages = _branch_messages(repo_root)
    if not files and not messages:
        return None
    settings: tuple[str, ...] = ()
    if not files.isdisjoint(_CONFIGS):
        configurations = _Configurations(repo_root)
        configurations.load([base])
        settings = _changed_settings(configurations.at(base), configurations.in_working_copy())
    return Merge("", "", None, "this branch", tuple(sorted(files)), settings,
                 tuple(line for message in messages for line in parse_checked(message)[0]))


def misread_lines(repo_root: str | Path) -> list[str]:
    """The lines ``Handbook-checked`` of this branch that were not understood and therefore close nothing."""
    return [line for message in _branch_messages(repo_root) for line in parse_checked(message)[1]]


# -- open merges ------------------------------------------------------------------------------------------------------

def _require_start(root: str | Path, chapter: Chapter) -> None:
    if not _exists(root, str(chapter.written_against)):
        raise HistoryError(f"{chapter.file}: written_against names the commit {chapter.written_against}, which does not "
                           "exist here. A commit of a branch disappears with a squash merge: name a commit of main "
                           "(git merge-base HEAD origin/main)")


def merges_since_written(repo_root: str | Path, chapters: Sequence[Chapter]) -> list[Merge]:
    """The merges of main that ``open_merges`` needs for these written chapters, read once for all of them."""
    starts = sorted({str(chapter.written_against) for chapter in chapters})
    try:
        # What the last common ancestor contains is contained in every start.
        since = git(repo_root, "merge-base", "--octopus", *starts)
    except HistoryError:
        _main(repo_root)
        for chapter in chapters:
            _require_start(repo_root, chapter)
        raise
    return read_merges(repo_root, since=since)


def open_merges(chapter: Chapter, merges: Sequence[Merge], assignment: Assignment) -> list[Merge]:
    """The merges that concern the chapter, came after its text was written and are not reflected, in their order.

    ``merges`` holds the merges of main, newest first and back to ``written_against``; a shorter list raises
    ``HistoryError``. "Came after" is defined in ``_came_after``. The result of ``branch_change`` can stand in front: it
    counts as the newest merge. Merges of the Java repository can stand anywhere; they concern only the chapter matsim,
    and whoever leaves them out has to say so. A chapter without a text has no open merges.

    A merge is settled by a change of the chapter folder, by a bare line in one of its own commits, or by a later merge
    that names it. For a merge of the Java repository, "later" goes by the date.
    """
    if not chapter.written:
        return []
    root = assignment.context.repo_root
    main = _main(root)
    try:
        after = set(_came_after(root, main, str(chapter.written_against)))
    except HistoryError:
        _require_start(root, chapter)  # says so if this commit is the reason
        raise
    missing = after.difference(merge.commit for merge in merges)
    if missing:
        raise HistoryError(f"{chapter.file}: the given merges do not reach back to written_against, {len(missing)} are "
                           "missing: read them with since=written_against")
    named = [(position, merge, item) for position, merge in enumerate(merges) if merge.repository == REPOSITORY
             for line in merge.checked if line.area == chapter.area for item in line.items]

    def is_open(position: int, merge: Merge) -> bool:
        if merge.repository != REPOSITORY:
            return not any(merge.is_named_by(item) and (not later.commit or later.date >= merge.date)
                           for _, later, item in named)
        return ((merge.commit in after or not merge.commit)
                and not any(path.startswith(f"{CHAPTERS}/{chapter.area}/") for path in merge.files)
                and Checked(chapter.area, ()) not in merge.checked
                and not any(place < position and merge.is_named_by(item) for place, _, item in named))

    return [merge for position, merge in enumerate(merges)
            if is_open(position, merge) and chapter.area in assignment.areas_of_change(merge)]
