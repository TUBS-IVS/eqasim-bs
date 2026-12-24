"""The facts that all page builders of the handbook share: the records, the chapters, the settings, the history.

``load_site`` reads the repository once. Everything that costs a git call or a parse is read when a page first needs it,
so that a test run without history can still build the pages that do not use it. ``issues`` and ``java`` are ``None``
where this build has no access to them (no network, no clone of the Java repository), and without ``network`` the commit
messages of squash merges are not read; a page then says so.
Standard library and PyYAML only.
"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Mapping, Sequence

from braunschweig.config_compose import compose
from braunschweig.documentation.checks import BASE_CONFIG, PRODUCTION_OVERLAY, CheckContext
from braunschweig.documentation.handbook.assignment import Assignment
from braunschweig.documentation.handbook.chapters import CHAPTERS, PAGES, Chapter, Handbook, Page, Problem, load_handbook
from braunschweig.documentation.handbook.checks import gap_problems
from braunschweig.documentation.handbook.history import Merge, git, merges_since_written, read_merges, with_needed_messages
from braunschweig.documentation.handbook.issues import Issue, areas_of
from braunschweig.documentation.handbook.numbers import Numbers, Sources, functions_of, numbers_of
from braunschweig.documentation.handbook.text import Linker
from braunschweig.documentation.schema import MODEL_AREAS

logger = logging.getLogger("braunschweig")

#: How many merges a page can show at least, also when no chapter has a text that needs more.
MERGES_SHOWN = 100


class SiteError(ValueError):
    """The pages cannot be built correctly; the message says what to change."""


@dataclass(frozen=True)
class SitePage:
    """One page of the site: ``path`` is its address without ``.md``; ``indexed`` False asks search engines to skip it.

    ``gaps`` is what is missing on this page; the page shows each of them.
    """

    path: str
    text: str
    indexed: bool = True
    gaps: tuple[Problem, ...] = ()


def page_of(file: str) -> str:
    """The address of the page that shows a file of the handbook; the start page for what belongs to no other page."""
    folder, _, rest = file[len(CHAPTERS) + 1:].partition("/")
    if file.startswith(f"{CHAPTERS}/") and rest and folder in MODEL_AREAS:
        return f"model/{folder}"
    if file.startswith(f"{PAGES}/"):
        return file[len(PAGES) + 1:].removesuffix(".md")
    return "index"


def read_comments(text: str) -> dict[str, str]:
    """The comment above each setting of the block ``config:`` of a YAML file, by the name of the setting.

    A comment is the lines starting with ``#`` directly above the key; a blank line ends it. Lines of the form
    ``# --- title ---`` are headings of a section and no explanation.
    """
    notes: dict[str, str] = {}
    pending: list[str] = []
    inside, indent = False, None
    for line in text.splitlines():
        stripped = line.strip()
        if not inside:
            inside = re.match(r"config:\s*(#.*)?$", line) is not None
            continue
        if line and not line[0].isspace() and not line.startswith("#"):
            break  # the next block of the file
        if stripped.startswith("#"):
            words = stripped.lstrip("#").strip()
            if words and not words.startswith("---"):
                pending.append(words)
        elif not stripped:
            pending = []
        else:
            key = re.match(r"(\s+)(?:\"([^\"]+)\"|'([^']+)'|([^\s#:][^:]*?)):(?:\s|$)", line)
            if key and indent in (None, len(key.group(1))):
                indent = len(key.group(1))
                if pending:
                    notes.setdefault(key.group(2) or key.group(3) or key.group(4), " ".join(pending))
            pending = []
    return notes


class Site:
    """The repository as the pages see it. ``merges`` is read at the first use; a ``HistoryError`` passes to the caller."""

    def __init__(self, context: CheckContext, handbook: Handbook, commit: str, built: str,
                 issues: Sequence[Issue] | None, java: Sequence[Merge] | None, network: bool = False) -> None:
        self.context = context
        self.handbook = handbook
        self.commit = commit
        self.built = built
        self.issues = None if issues is None else list(issues)
        self.java = None if java is None else list(java)
        self.network = network
        self.root = Path(context.repo_root)
        self.assignment = Assignment(context, handbook)
        self.sources = Sources(self.root)
        self.linker = Linker(context, commit)
        self._numbers: dict[str, Numbers] = {}

    # -- history -----------------------------------------------------------------------------------------------------

    @cached_property
    def merges(self) -> list[Merge]:
        """The merges of main: all that a chapter with a text has not seen yet, and at least ``MERGES_SHOWN``."""
        written = [chapter for chapter in self.handbook.chapters.values() if chapter.written]
        merges = merges_since_written(self.root, written) if written else []
        if len(merges) < MERGES_SHOWN:
            merges = read_merges(self.root, limit=MERGES_SHOWN)
        if self.network and written:
            merges = with_needed_messages(written, [*merges, *(self.java or ())], self.assignment)[:len(merges)]
        return merges

    def commit_date(self, commit: str) -> str:
        """The date of a commit, as in 2026-12-24."""
        return git(self.root, "show", "-s", "--format=%cs", commit)

    # -- chapters ----------------------------------------------------------------------------------------------------

    def chapter_title(self, area: str) -> str:
        chapter = self.handbook.chapters.get(area)
        return chapter.title if chapter else area.capitalize()  # the head of its file cannot be read

    def chapter(self, area: str) -> str:
        """A link to the page of the chapter."""
        return f"[{self.chapter_title(area)}](/model/{area}.md)"

    def chapters(self, areas) -> str:
        """Links to the chapters, in the order of the model areas."""
        return ", ".join(self.chapter(area) for area in sorted(areas, key=lambda a: MODEL_AREAS.index(a) if a in MODEL_AREAS else len(MODEL_AREAS)))

    def numbers(self, item: Chapter | Page) -> Numbers:
        """The numbers that the text of a chapter with its parts, or of a page, can use."""
        if item.file not in self._numbers:
            functions = functions_of(item.area) if isinstance(item, Chapter) else {}
            self._numbers[item.file] = numbers_of(item, self.sources, functions)
        return self._numbers[item.file]

    @cached_property
    def problems(self) -> dict[str, list[Problem]]:
        """What fails in the checks H1 to H5, by the address of the page that shows it."""
        problems: dict[str, list[Problem]] = defaultdict(list)
        for area, problem in gap_problems(self.handbook, self.sources, self.context, self.assignment):
            problems[f"model/{area}" if area else page_of(problem.file)].append(problem)
        return dict(problems)

    @cached_property
    def neighbours(self) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
        """Per area: the areas whose results it uses and the areas that use its results, by the production graph."""
        layers = {stage["stage"]: stage["layer"] for stage in self.context.stages}
        before, after = defaultdict(set), defaultdict(set)
        for step, others in self.calls[1].items():
            for other in others:
                if layers[step] != layers[other]:
                    before[layers[other]].add(layers[step])
                    after[layers[step]].add(layers[other])
        return dict(before), dict(after)

    @cached_property
    def issues_by_area(self) -> dict[str, list[Issue]]:
        """The open issues of each area by their number, "" for those of no area. Empty if they were not read."""
        area_of_step = {stage["stage"]: stage["layer"] for stage in self.context.stages}
        groups: dict[str, list[Issue]] = defaultdict(list)
        for issue in sorted(self.issues or (), key=lambda issue: issue.number):
            for area in areas_of(issue, area_of_step) or ("",):
                groups[area].append(issue)
        return dict(groups)

    # -- records -----------------------------------------------------------------------------------------------------

    @cached_property
    def stage_titles(self) -> dict[str, str]:
        """The title that a list shows for each step: the plain one where the record has it."""
        return {stage["stage"]: stage.get("plain_title") or stage["title"] for stage in self.context.stages}

    @cached_property
    def calls(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """Per step: the steps it reads from and the steps that use it, by the production graph."""
        before, after = defaultdict(list), defaultdict(list)
        unknown = set()
        for first, second in self.context.snapshots.get("production", {}).get("edges", ()):
            if first in self.stage_titles and second in self.stage_titles:
                before[second].append(first)
                after[first].append(second)
            else:
                unknown.update(name for name in (first, second) if name not in self.stage_titles)
        if unknown:
            logger.info("[handbook] %d node(s) of the production graph have no step record and are left out of the "
                        "neighbours of a step", len(unknown))
        return before, after

    @cached_property
    def decisions_used(self) -> dict[str, list[tuple[str, str]]]:
        """Per decision number: the features and steps whose record names it, as (kind, id)."""
        used: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for kind, key, records in (("features", "feature", self.context.features), ("steps", "stage", self.context.stages)):
            for record in records:
                text = json.dumps({k: v for k, v in record.items() if k != "_source"}, default=str)
                for number in set(re.findall(r"ADR-(\d{4})", text)):
                    used[number].add((kind, record[key]))
        return {number: sorted(items) for number, items in used.items()}

    @cached_property
    def steps_of_dataset(self) -> dict[str, list[str]]:
        """Per data set: the steps that read it (``inputs``) or that its record names (``used_by``)."""
        used: dict[str, set[str]] = defaultdict(set)
        for stage in self.context.stages:
            for dataset in stage.get("inputs") or ():
                used[dataset].add(stage["stage"])
        for dataset in self.context.datasets:
            used[dataset["dataset"]].update(name for name in dataset.get("used_by") or () if name in self.stage_titles)
        return {dataset: sorted(steps) for dataset, steps in used.items()}

    @cached_property
    def features_of_setting(self) -> dict[str, list[str]]:
        used: dict[str, list[str]] = defaultdict(list)
        for feature in self.context.features:
            for key in feature["production"].get("flags") or ():
                used[key].append(feature["feature"])
        return dict(used)

    # -- settings ----------------------------------------------------------------------------------------------------

    @cached_property
    def settings(self) -> Mapping[str, object]:
        """The settings of the composed production configuration (base plus overlay), by their names."""
        merged = compose(str(self.root / BASE_CONFIG), str(self.root / PRODUCTION_OVERLAY))
        return merged.get("config") or {}

    @cached_property
    def setting_comments(self) -> dict[str, str]:
        """The comment above each setting; the overlay explains only the settings that the base does not have."""
        comments: dict[str, str] = {}
        for path in (BASE_CONFIG, PRODUCTION_OVERLAY):
            for key, words in read_comments((self.root / path).read_text(encoding="utf-8")).items():
                comments.setdefault(key, words)
        return comments


def load_site(repo_root: str | Path, issues: Sequence[Issue] | None, java: Sequence[Merge] | None,
              with_gaps: bool = False, network: bool = False) -> Site:
    """Read the repository at ``repo_root``; with ``network`` the commit messages of squash merges come from origin.

    A chapter file with an error stops here, because its part of the site would be missing. With ``with_gaps`` it does
    not: the caller shows ``Site.problems`` in its place and reports it.
    """
    root = str(repo_root)
    handbook = load_handbook(root)
    if handbook.problems and not with_gaps:
        raise SiteError("correct these files first, or their pages are missing:\n" + "\n".join(
            f"  {problem.file}: {problem.message}" for problem in handbook.problems))
    context = CheckContext(root, use_dag_extraction=False)
    commit = git(root, "rev-parse", "HEAD")
    built = git(root, "log", "-1", "--format=%cs", "HEAD")
    return Site(context, handbook, commit, built, issues, java, network)
