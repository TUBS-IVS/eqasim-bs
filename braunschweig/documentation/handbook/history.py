"""The merges of ``main``, the lines ``Handbook-checked`` in them, and which merges a chapter does not reflect yet.

A line in a commit message records that somebody compared a chapter with a change:

- ``Handbook-checked: fleet`` closes the merge that holds the line, for this chapter;
- ``Handbook-checked: fleet #870 4c7fb1fb6`` closes the named earlier merges, by number or by commit; a merge of the
  Java repository is named ``eqasim-java-bs#70``.

The own commits of a merge commit M are ``M^1..M``. Commits that the branch took over from ``main`` are reachable from
M^1 and therefore not among them, so a line of somebody else never closes M.

A squash merge drops the commits of its branch, and on GitHub its message need not hold theirs. They are read from
``refs/pull/<number>/head`` of origin instead (``with_commit_messages``), which needs the network. ``read_merges`` does
not read them and marks the merge as ``unread``: it then counts as open unless its own message says otherwise, and
whoever shows the answer says how many messages are missing (``unread_messages``). The missing lines could only close
merges, so an answer without them never lists too few.

A merge that is open but not listed would let a page claim that a text is up to date. Whatever makes the answer
unsure therefore raises ``HistoryError``: a shallow clone, a folder without its own git repository, no
``origin/main``, a commit that does not exist or does not lie on main, a list of merges that ends too early, an origin
that does not give the commits of a squash merge.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, replace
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
    ``unread`` is a squash merge the commits of whose branch were not read, so ``checked`` may lack lines.
    """

    commit: str
    date: str
    number: int | None
    title: str
    files: tuple[str, ...]
    settings: tuple[str, ...]
    checked: tuple[Checked, ...]
    repository: str = REPOSITORY
    unread: bool = False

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


def _lines_of(messages: Iterable[str], commit: str) -> list[Checked]:
    """The lines of the messages that belong to the merge ``commit``; one that is not understood is logged."""
    checked: list[Checked] = []
    for text in messages:
        understood, misread = parse_checked(text)
        checked += understood
        for wrong in misread:
            logger.info("[handbook] %s holds a line that is not understood and closes nothing: %s", commit[:9], wrong)
    return checked


def read_merges(repo_root: str | Path, since: str | None = None, limit: int | None = None) -> list[Merge]:
    """The merges of ``origin/main``, newest first; with ``since`` only those that this commit does not contain.

    Needs no network. The commits of a squash merge are not read, see ``with_commit_messages``.
    """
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
        checked = _lines_of((message, *own_messages.get(commit.id, ())), commit.id)
        merges.append(Merge(commit.id, commit.date, number, title, commit.files, settings.get(commit.id, ()), tuple(checked),
                            unread=number is not None and len(commit.parents) == 1))
    return merges


# -- the commits of squash merges -------------------------------------------------------------------------------------

_PULL_HEAD = re.compile(r"([0-9a-f]{40,64})\trefs/pull/([1-9]\d*)/head")


def _pull_heads(root: str | Path) -> dict[int, str]:
    """The last commit of every pull request that origin knows, by its number."""
    listed = git(root, "ls-remote", "origin", "refs/pull/*/head").splitlines()
    heads = {int(hit[2]): hit[1] for hit in map(_PULL_HEAD.fullmatch, listed) if hit}
    if not heads:
        raise HistoryError("origin lists no pull requests (refs/pull/<number>/head), as a repository on GitHub does")
    return heads


def _missing(root: str | Path, commits: Iterable[str]) -> set[str]:
    """Those of the commits that this repository does not hold."""
    output = _run(root, "cat-file", "--batch-check", stdin="".join(f"{commit}\n" for commit in commits).encode()).decode()
    return {line.split()[0] for line in output.splitlines() if line.endswith(" missing")}


def _fetch_pulls(root: str | Path, heads: Mapping[int, str]) -> None:
    """Get the commits of these pull requests, those that are missing here with one fetch; no ref and no file changes."""
    missing = _missing(root, dict.fromkeys(heads.values()))
    if not missing:
        return
    numbers = [number for number, head in heads.items() if head in missing]
    # An empty --refmap keeps a refspec of the user's own configuration from updating refs along the way.
    _run(root, "fetch", "--quiet", "--no-write-fetch-head", "--refmap=", "--no-tags", "--no-prune", "--no-auto-maintenance",
         "--no-recurse-submodules", "--stdin", "origin", stdin="".join(f"refs/pull/{number}/head\n" for number in numbers).encode())
    if _missing(root, missing):
        raise HistoryError("origin did not give the commits of all pull requests it lists: run the command again")
    logger.info("[handbook] the commits of %d pull requests were fetched, those of %d were here", len(numbers), len(heads) - len(numbers))


class _Graph:
    """Commits by their id, with what each of them contains; what is not in it lies before all of them."""

    def __init__(self, commits: Iterable[_Commit]) -> None:
        self.commits = {commit.id: commit for commit in commits}
        self._contained: dict[str, frozenset[str]] = {}

    def contained(self, tip: str) -> frozenset[str]:
        """``tip`` and its ancestors."""
        if tip not in self._contained:
            found, waiting = set(), [tip]
            while waiting:
                commit = waiting.pop()
                if commit in self.commits and commit not in found:
                    found.add(commit)
                    waiting += self.commits[commit].parents
            self._contained[tip] = frozenset(found)
        return self._contained[tip]

    def branch(self, tip: str, among: frozenset[str] | None = None) -> tuple[list[str], str]:
        """The commits made on the branch of ``tip``, that is its first-parent line, and the commit it started from.

        The line ends where it leaves the graph, or ``among`` if that is given.
        """
        line = []
        while tip in (self.commits if among is None else among):
            line.append(tip)
            tip = next(iter(self.commits[tip].parents), "")
        return line, tip


def _merged_as_squash(root: str | Path, start: str, end: str) -> set[int]:
    """The numbers of the pull requests that were merged as a squash after ``start`` and up to ``end`` on main."""
    line = _log(root, "--no-patch", "--first-parent", end, *([f"^{start}"] if start else []))
    return {number for commit in line if len(commit.parents) == 1 and (number := _describe(commit.message)[0]) is not None}


def _made_on_branches(root: str | Path, start: str, heads: Mapping[int, str]) -> set[str]:
    """The commits made on the branches of these pull requests (their first-parent lines), without what ``start`` contains."""
    if not heads:
        return set()
    _fetch_pulls(root, heads)
    asked = [*dict.fromkeys(heads.values()), *([f"^{start}"] if start else [])]
    return set(_run(root, "rev-list", "--first-parent", "--stdin", stdin="".join(f"{commit}\n" for commit in asked).encode()).decode().split())


def _files_of_branch(root: str | Path, main: str, head: str) -> set[str]:
    """The files that the branch ``head`` changed since it last took over ``main``; empty if that place is not one commit."""
    bases = git(root, "merge-base", "--all", main, head).split()
    return set(git_paths(root, "diff", "--name-only", "--no-renames", "-z", bases[0], head)) if len(bases) == 1 else set()


def with_commit_messages(repo_root: str | Path, merges: Sequence[Merge]) -> list[Merge]:
    """The merges with the lines that the commits of the squash merges among them hold; needs the network.

    ``merges`` is a piece of the main line without gaps, newest first. The own commits of a squash merge M are those that
    the last commit of its pull request contains and M^1 does not. Which of their lines count:

    - a line that names merges, because it says itself what it closes, unless M changes a file that the pull request does
      not: M is then no squash of it, for example a direct commit that names an open pull request;
    - a line without a number, which closes M, only if M changes exactly the files of the pull request, and only from a
      commit that was made on its branch, that is a commit of its first-parent line. A branch that began on the branch of
      another pull request shares the first commits with it. They belong to the other one if M contains all of it, if it
      was merged before M, or if it has a lower number, also while it is open.

    In doubt a merge stays open although somebody has read it, which the page shows. What origin cannot tell is left: if
    the other pull request was opened later than M's and went on after M's branch began on it, or if its commits were
    replaced since, the shared commits count as those of M. A number that is no pull request belongs to a direct commit
    that names an issue: it has no commits.
    """
    unread = [merge for merge in merges if merge.unread]
    if not unread:
        return list(merges)
    try:
        pulls = _pull_heads(repo_root)
        heads = {merge.commit: pulls[merge.number] for merge in unread if merge.number in pulls}
        _fetch_pulls(repo_root, {merge.number: heads[merge.commit] for merge in unread if merge.commit in heads})
        lines = _lines_of_pulls(repo_root, merges, heads, pulls)
    except HistoryError as error:
        raise HistoryError(f"the commit messages of {len(unread)} squash merge(s) cannot be read from origin, so it is unknown "
                           f"which merges the texts reflect: {error}") from error
    without = [merge.label for merge in unread if merge.commit not in heads]
    logger.info("[handbook] the commit messages of %d squash merges were read, %d of them hold lines; %d commits name a number that is "
                "no pull request%s", len(heads), sum(map(bool, lines.values())), len(without), f": {', '.join(without[:5])}" if without else "")
    return [replace(merge, checked=tuple(dict.fromkeys((*merge.checked, *lines.get(merge.commit, ())))), unread=False)
            if merge.unread else merge for merge in merges]


def _lines_of_pulls(root: str | Path, merges: Sequence[Merge], heads: Mapping[str, str],
                    pulls: Mapping[int, str]) -> dict[str, list[Checked]]:
    """The lines that count for each squash merge of ``heads`` (merge -> last commit of its pull request)."""
    oldest = merges[-1].commit
    graph = _Graph(_log(root, "--no-patch", merges[0].commit, *dict.fromkeys(heads.values()), f"^{oldest}^@"))
    main_line = {merge.commit for merge in merges}
    changed = {merge.commit: set(merge.files) for merge in merges}
    # What each merge of the list brought to main, also a merge commit: (number, last commit), the oldest first.
    brought: list[tuple[str, int | None, str]] = []
    for merge in reversed(merges):
        head = heads.get(merge.commit) or next(iter(graph.commits[merge.commit].parents[1:]), "")
        if head:
            brought.append((merge.commit, merge.number, head))
    found = {}
    for place, (commit, number, head) in enumerate(brought):
        if commit not in heads:
            continue
        contained = graph.contained(head)
        from_main = set().union(*(graph.contained(parent) for parent in graph.commits[commit].parents),
                                *(graph.contained(other) for other in contained & main_line))
        own = contained - from_main
        lines = _lines_of((graph.commits[name].message for name in own), commit)
        if not lines:
            found[commit] = []
            continue
        files = _files_of_branch(root, graph.commits[commit].parents[0], head)
        counted = [line for line in lines if line.items] if changed[commit] <= files else []
        branch, start = graph.branch(head, own)
        others = {other for other in pulls.values() if other in own and other != head}
        others |= {other for position, (_, other_number, other) in enumerate(brought)
                   if position < place or (other_number is not None and number is not None and other_number < number)}
        foreign = {name for other in others for name in graph.branch(other)[0]}
        bare = [name for name in branch if name not in foreign and any(not line.items for line in _bare(graph, name))]
        if bare and changed[commit] == files:  # rare, so only now the pull requests outside the list are looked at
            parent = next(iter(graph.commits[oldest].parents), "")
            others = {other for other in pulls if other < number and pulls[other] != head}
            others |= _merged_as_squash(root, start, parent) & pulls.keys() if parent else set()
            taken_over = _made_on_branches(root, start, {other: pulls[other] for other in others})
            counted += [line for name in bare if name not in taken_over for line in _bare(graph, name)]
        found[commit] = list(dict.fromkeys(counted))
        left_out = set(lines) - set(counted)
        if left_out:
            logger.info("[handbook] %s: %d of %d lines (%s) are not surely about this merge and close nothing", commit[:9],
                        len(left_out), len(set(lines)), ", ".join(sorted({line.area for line in left_out})))
    return found


def _bare(graph: _Graph, commit: str) -> list[Checked]:
    return [line for line in parse_checked(graph.commits[commit].message)[0] if not line.items]


@lru_cache(maxsize=256)  # two commit ids have one answer, and most chapters share a few starts
def _came_after(root: str | Path, tip: str, start: str) -> tuple[str, ...]:
    """The commits of the first-parent line of ``tip`` that came after ``start``, newest first.

    A merge came after ``start`` if ``start`` does not contain it: whoever wrote the text at ``start`` had not seen it.
    On the main line these are all later merges. A commit of a branch contains what main had when the branch began or
    last took over main; what main got after that came after it. The one exception is the merge that brought ``start``
    itself to main: its change was in front of the writer. A ``start`` that main does not contain is a ``HistoryError``.
    """
    line = [entry.split() for entry in git(root, "rev-list", "--first-parent", "--parents", tip, f"^{start}").splitlines()]
    after = [entry[0] for entry in line]
    if start != tip and (not line or line[-1][1:2] != [start]):  # ``start`` is no commit of the main line itself
        descendants = set(git(root, "rev-list", "--ancestry-path", tip, f"^{start}").splitlines())
        brought = [commit for commit in after if commit in descendants][-1:]
        if not brought:
            raise HistoryError(f"the commit {start} does not lie on main")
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
    try:
        after = set(_came_after(clone, main, since))
    except HistoryError as error:
        raise HistoryError(f"written_against_java: {error} of {JAVA_REPOSITORY}. A commit of a branch disappears with a squash "
                           "merge: name a commit of its main") from error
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
    start = str(chapter.written_against)
    wrong = "does not exist here"
    if _exists(root, start):
        if git(root, "rev-list", "--max-count=1", start, f"^{MAIN}") == "":
            return
        wrong = "does not lie on origin/main"
    raise HistoryError(f"{chapter.file}: written_against names the commit {start}, which {wrong}. A commit of a branch "
                       "disappears with a squash merge: name a commit of main (git merge-base HEAD origin/main)")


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


def with_needed_messages(chapters: Sequence[Chapter], merges: Sequence[Merge], assignment: Assignment) -> list[Merge]:
    """``merges`` (as ``open_merges`` takes them), with the commit messages that decide what is open for these chapters.

    A line can only close merges. So nothing is fetched while nothing is open without it, and otherwise only for the
    squash merges that could close one of the open ones. Raises ``HistoryError`` if origin does not answer.
    """
    opened = [merge for chapter in chapters for merge in open_merges(chapter, merges, assignment)]
    needed = _able_to_close(opened, merges)
    if not any(merge.unread for merge in needed):
        return list(merges)
    first, last = (merges.index(merge) for merge in (needed[0], needed[-1]))
    line = [merge for merge in merges[first:last + 1] if merge.repository == REPOSITORY]
    read = {merge.commit: merge for merge in with_commit_messages(assignment.context.repo_root, line)}
    return [read.get(merge.commit, merge) for merge in merges]


def _able_to_close(opened: Sequence[Merge], merges: Sequence[Merge]) -> list[Merge]:
    """The merges of this repository whose lines can close one of the open merges, in their order."""
    places = {merge.commit: place for place, merge in enumerate(merges)}
    last = max((places[merge.commit] for merge in opened if merge.repository == REPOSITORY), default=-1)
    java = min((merge.date for merge in opened if merge.repository != REPOSITORY), default=None)
    return [merge for place, merge in enumerate(merges) if merge.repository == REPOSITORY and merge.commit
            and (place <= last or (java is not None and merge.date >= java))]


def unread_messages(opened: Sequence[Merge], merges: Sequence[Merge]) -> int:
    """How many squash merges could close one of the open merges by a line in a commit message that was not read."""
    return sum(merge.unread for merge in _able_to_close(opened, merges))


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
