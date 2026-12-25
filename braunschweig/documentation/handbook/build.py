"""Write the pages of the handbook as Markdown and turn them into the site with Sphinx.

``prepare`` computes every page first and writes only when all of them are there, so a build that fails leaves the last
one as it was. The folder of a build holds:

- ``source/``: the pages, ``conf.py``, ``_static/`` and ``build.json`` (commit and date of the build, names of the data files);
- ``html/``: the site, written by ``build_html``;
- ``gaps.json``: what is missing on the pages, a list of page, part and message;
- ``pages.json``: the pages that the check in the browser opens, a list of path and kind;
- the file ``MARKER``, without which a folder is never emptied.

All links inside the site are resolved here and not by Sphinx: a link to something that is not part of the build
becomes plain text, so it can never cause a warning, and Sphinx does not have to look up thousands of targets.
Standard library only; Sphinx runs as a program of its own.
"""
from __future__ import annotations

import hashlib
import html
import importlib.util
import json
import logging
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Iterable, Mapping

from braunschweig.documentation.handbook import GROUPS, HANDBOOK
from braunschweig.documentation.handbook.assignment import JAVA_AREA
from braunschweig.documentation.handbook.chapter_pages import README_PICTURES, chapter_page, message_text, problem_note, written_page
from braunschweig.documentation.handbook.history import java_merges_of
from braunschweig.documentation.handbook.issues import fetch_open_issues
from braunschweig.documentation.handbook.record_pages import RECORDS, record_pages
from braunschweig.documentation.handbook.search_index import entries
from braunschweig.documentation.handbook.site import Site, SitePage, load_site, page_of
from braunschweig.documentation.schema import MODEL_AREAS

logger = logging.getLogger("braunschweig")

DEFAULT_TARGET = f"{HANDBOOK}/_build"
REQUIREMENTS = f"{HANDBOOK}/requirements.txt"
SOURCE = "source"
HTML = "html"
GAPS = "gaps.json"
PAGES = "pages.json"
MARKER = ".handbook-build"
#: Written by ``sphinx_ext.py`` into the source folder, one file per page with a formula that cannot be read.
FORMULA_GAPS = "formula-gaps"
#: The files of the generator itself (settings of Sphinx, styles, fonts) come from the checkout of this module.
GENERATOR_ROOT = Path(__file__).resolve().parents[3]
FONTS = "braunschweig/analysis/readme_showcase/fonts"
#: What Sphinx needs beside the standard library, as modules.
PACKAGES = ("sphinx", "myst_parser", "furo", "latex2mathml")


class BuildError(RuntimeError):
    """The site cannot be built; the message says why and what to do."""


@dataclass(frozen=True)
class Gap:
    """Something that is missing on a page: its address, the part of the chapter (or "") and what to change."""

    page: str
    part: str
    message: str


@dataclass(frozen=True)
class Prepared:
    pages: int
    gaps: tuple[Gap, ...]


def today() -> str:
    return date.today().isoformat()


# -- links inside the site ---------------------------------------------------------------------------------------------

#: Blocks of code and code in a line stay as they are; the content of a directive (```{note}) is text of the page.
_LINK = re.compile(r"""
    ^[ \t]*(?P<ticks>`{3,}|~{3,})(?![ \t]*\{)[^\n]*\n(?:.*?\n)??[ \t]*(?P=ticks)[^\n]*$
  | (?<!`)(?P<tick>`{1,2})(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=tick)(?!`)
  | <a\b[^<>]*?\sdata-ref="/(?P<own>[^"]*)"[^<>]*>(?P<words>.*?)</a>
  | \]\((?P<target>/[^)\s\#]*\.md(?:\#[^)\s]*)?|\#[^)\s]*)\)
""", re.M | re.S | re.X)
_HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*$", re.M)
_CODE_BLOCK = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[^\n]*$", re.M | re.S)


def _anchors(text: str) -> set[str]:
    """The anchors of a page: ids in own HTML, and of each heading the two that MyST and docutils give it."""
    found = set(re.findall(r'\sid="([^"]+)"', text))
    seen: Counter[str] = Counter()
    for heading in _HEADING.findall(_CODE_BLOCK.sub("", text)):
        words = html.unescape(re.sub(r"<[^>]*>", "", re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])*)\]\([^)]*\)", r"\1", heading)))
        slug = re.sub(r"[^\w\- ]", "", words.lower().replace(" ", "-"))
        found |= {f"{slug}-{seen[slug]}" if seen[slug] else slug, re.sub(r"^[^a-z]+|-+$", "", re.sub(r"[^a-z0-9]+", "-", words.lower()))}
        seen[slug] += 1
    return found


class _Links:
    """Turns ``/model/fleet.md#step-drive`` into the relative address of the built page, for all pages of one build."""

    def __init__(self, pages: Iterable[SitePage]) -> None:
        self._texts = {page.path: page.text for page in pages}
        self._known: dict[str, set[str]] = {}
        self.resolved = 0
        self.plain: Counter[str] = Counter()

    def _address(self, page: str, target: str) -> str | None:
        path, _, anchor = target.partition("#")
        path = path.strip("/").removesuffix(".md") or page
        if path not in self._texts:
            return None
        if anchor:
            if path not in self._known:
                self._known[path] = _anchors(self._texts[path])
            if html.unescape(anchor) not in self._known[path]:
                return None
        relative = "" if path == page and anchor else posixpath.relpath(path, posixpath.dirname(page) or ".") + ".html"
        return f"{relative}#{anchor}" if anchor else relative

    def resolve(self, page: SitePage) -> str:
        """The text of a page with relative links; a link to something that is missing leaves only its words."""
        text, changes = page.text, []
        for hit in _LINK.finditer(text):
            target = hit["target"] or hit["own"]
            if target is None:
                continue
            address = self._address(page.path, target)
            self.resolved += address is not None
            if address is None:
                self.plain[target] += 1
            if hit["own"] is not None:
                changes.append((hit.start(), hit.end(), f"<span>{hit['words']}</span>" if address is None else
                                hit[0].replace(f'data-ref="/{hit["own"]}"', f'href="{address}"', 1)))
            elif address is not None:
                changes.append((hit.start(), hit.end(), f"]({address})"))
            else:
                changes += [(hit.start(), hit.end(), ""), _opening_bracket(text, hit.start())]
        pieces, position = [], 0
        for start, end, new in sorted(changes):
            pieces += [text[position:start], new]
            position = end
        return "".join([*pieces, text[position:]])


def _opening_bracket(text: str, end: int) -> tuple[int, int, str]:
    """The bracket that opens the words of the link whose closing bracket stands at ``end``, to be removed."""
    depth, position = 1, end
    while depth and position:
        position -= 1
        depth += {"]": 1, "[": -1}.get(text[position], 0)
    return (position, position + 1, "") if not depth else (end, end, "")


# -- pages -------------------------------------------------------------------------------------------------------------

def index_page(site: Site, paths: set[str]) -> SitePage:
    """A plain start page with the chapters in their groups, the lists of the records and the menu of the site."""
    inline = site.linker.inline
    chapters = sorted(site.handbook.chapters.values(), key=lambda chapter: (GROUPS.index(chapter.group), chapter.order))
    unreadable = [area for area in MODEL_AREAS if area not in site.handbook.chapters]
    lines = ["# eqasim-bs model handbook", "",
             "This handbook describes how the individual parts of the model work, which data they are based on, which assumptions "
             "were made and how the results compare with observed data.", ""]
    # What belongs to no page of its own, among it a written page whose file cannot be read.
    problems = [problem for path, found in site.problems.items() if path not in paths for problem in found]
    lines += [problem_note(message_text(problem.message)) + "\n" for problem in problems]
    for group in GROUPS:
        lines += [f"## {group}", "", *(f"- {site.chapter(chapter.area)}: {inline(chapter.card)}" for chapter in chapters if chapter.group == group), ""]
    if unreadable:
        lines += ["## Chapters that cannot be shown", "", *(f"- {site.chapter(area)}" for area in unreadable), ""]
    lines += ["## Records of the model", "", "Each part of the model is documented by records, which are maintained together with the code.", "",
              *(f"- [{title}](/reference/{kind}/index.md)" for kind, title in RECORDS.items()), ""]
    written = {page.id: inline(page.title) for page in site.handbook.pages.values() if page.id != "index"}
    if written:
        lines += ["## Handbook", "", *(f"- [{title}](/{name}.md)" for name, title in written.items()), ""]
    menu = {"Model": {f"model/{area}": inline(site.chapter_title(area)) for area in [chapter.area for chapter in chapters] + unreadable},
            "Records": {f"reference/{kind}/index": title for kind, title in RECORDS.items()}, "Handbook": written}
    for caption, entries in menu.items():
        listed = [f"{title} <{path}>" for path, title in entries.items() if path in paths]
        if listed:
            lines += ["```{toctree}", ":hidden:", f":caption: {caption}", "", *listed, "```", ""]
    return SitePage("index", "\n".join(lines), gaps=tuple(problems))


def site_pages(site: Site, area: str | None) -> list[SitePage]:
    """Every page of the build, the start page last because its menu names only pages that exist."""
    if area:  # the gaps of the other chapters belong to a full build
        site.problems = {f"model/{area}": site.problems.get(f"model/{area}", [])}
        pages = [chapter_page(site, area)]
    else:
        pages = [*record_pages(site), *(chapter_page(site, name) for name in MODEL_AREAS),
                 *(written_page(site, page) for page in site.handbook.pages.values() if page.id != "index")]
    return [*pages, index_page(site, {page.path for page in pages})]


def _front_matter(page: SitePage) -> str:
    """The settings of a page for Sphinx: a record page is in no menu, an index page needs no list of its headings."""
    is_index = posixpath.basename(page.path) == "index"
    settings = [name for name, holds in (("orphan", page.path.startswith("reference/") and not is_index),
                                         ("hide-toc", is_index), ("noindex", not page.indexed)) if holds]
    return "---\n" + "".join(f"{name}: true\n" for name in settings) + "---\n" if settings else ""


# -- the folder of a build ---------------------------------------------------------------------------------------------

def _require_own_folder(target: Path) -> None:
    """A folder with content that is no earlier build is never touched."""
    if target.exists() and not (target / MARKER).is_file() and (not target.is_dir() or any(target.iterdir())):
        raise BuildError(f"{target} exists and is no build of the handbook (it has no file {MARKER}), so it is not emptied: "
                         "name a new or an empty folder")


def _empty(target: Path) -> None:
    """Remove the last build. The marker stays until the end, so that an interrupted build can be repeated."""
    target.mkdir(parents=True, exist_ok=True)
    (target / MARKER).write_text("This folder is written by 'handbook build', which empties it first.\n", encoding="utf-8")
    for path in target.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.name != MARKER:
            path.unlink()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _write_json(path: Path, content: object) -> None:
    _write(path, json.dumps(content, indent=1, ensure_ascii=False) + "\n")


def write_gaps(target: Path, gaps: Iterable[Gap]) -> None:
    _write_json(target / GAPS, [asdict(gap) for gap in gaps])


def write_data(target: Path, name: str, content: object) -> str:
    """Write data that a script loads when it needs them (``hbLoad`` in ``handbook.js``); returns the address below ``target``.

    The file is a script and not JSON, because a browser does not read JSON from a site that was opened from the disk. Its
    name holds the checksum of the content, so that a browser never mixes the data of two builds.
    """
    words = json.dumps(content, separators=(",", ":"), sort_keys=True).replace("</", "<\\/")  # ASCII; no text can end the script
    path = f"_static/data/{name}.{hashlib.sha256(words.encode()).hexdigest()[:8]}.js"
    _write(target / path, f"hbData({json.dumps(name)},{words});\n")
    return path


def page_kind(path: str) -> str:
    """``chapter``, ``index`` (the list of a kind of record), the folder of a record such as ``features``, otherwise ``page``."""
    folder, _, name = path.rpartition("/")
    if folder.startswith("reference/"):
        return "index" if name == "index" else folder.removeprefix("reference/")
    return "chapter" if folder == "model" else "page"


def pages_to_check(texts: Mapping[str, str]) -> list[dict[str, str]]:
    """What the check in the browser opens: every page except the records, and of each kind of record its longest page."""
    longest: dict[str, str] = {}
    pages = []
    for path, text in texts.items():
        kind = page_kind(path)
        if kind in ("chapter", "index", "page"):
            pages.append({"path": path, "kind": kind})
        elif kind not in longest or len(text) > len(texts[longest[kind]]):
            longest[kind] = path
    return pages + [{"path": path, "kind": kind} for kind, path in longest.items()]


def _copy_static(site: Site, source: Path, texts: Mapping[str, str]) -> None:
    """Styles, scripts and fonts, and those pictures of the README that a page shows."""
    shutil.copy(GENERATOR_ROOT / HANDBOOK / "conf.py", source / "conf.py")
    shutil.copytree(GENERATOR_ROOT / HANDBOOK / "static", source / "_static")
    shutil.copytree(GENERATOR_ROOT / FONTS, source / "_static/fonts")
    pictures = {name for text in texts.values() for name in re.findall(r'"(?:\.\./)*_static/readme/([\w-]+\.svg)"', text)}
    for name in sorted(pictures):
        (source / "_static/readme").mkdir(exist_ok=True)
        shutil.copy(site.root / README_PICTURES / name, source / "_static/readme" / name)


def prepare(repo_root: str | Path, target: Path, *, area: str | None = None, offline: bool = False) -> Prepared:
    """Write the Markdown of the whole site, or of the chapter ``area`` alone, into ``target``.

    Raises ``IssuesUnavailable`` and ``HistoryError`` if GitHub or the history of git do not answer completely; with
    ``offline`` nothing is read from the network and the pages say what is not included.
    """
    start, target = time.monotonic(), Path(target)
    if area is not None and area not in MODEL_AREAS:
        raise BuildError(f"there is no chapter '{area}': the chapters are {', '.join(MODEL_AREAS)}")
    _require_own_folder(target)
    issues = None if offline else fetch_open_issues(os.environ.get("GITHUB_TOKEN"))
    site = load_site(repo_root, issues, None, with_gaps=True, network=not offline)
    matsim = site.handbook.chapters.get(JAVA_AREA)
    if not offline and area in (None, JAVA_AREA) and matsim and matsim.written and matsim.written_against_java:
        site.java = java_merges_of(matsim)
    read = time.monotonic()
    pages = site_pages(site, area)
    links = _Links(pages)
    texts = {page.path: links.resolve(page) for page in pages}
    if len(texts) != len(pages):
        twice = [path for path, count in Counter(page.path for page in pages).items() if count > 1]
        raise BuildError(f"two pages have the address {', '.join(twice)}: rename the page below {HANDBOOK}/pages/")
    plain = sum(links.plain.values())
    logger.info("[handbook] %d links inside the site resolved, %d lead to nothing in this build and became plain text%s", links.resolved,
                plain, f": {', '.join(sorted(links.plain)[:5])}" if plain and not area else "")
    made = time.monotonic()
    _empty(target)
    for page in pages:
        _write(target / SOURCE / f"{page.path}.md", _front_matter(page) + texts[page.path])
    _copy_static(site, target / SOURCE, texts)
    found = [asdict(entry) for entry in entries(site) if entry.path.partition("#")[0].removesuffix(".html") in texts]
    data = {"index": write_data(target / SOURCE, "index", found)}
    _write_json(target / SOURCE / "build.json", {"commit": site.commit, "built": today(), "data": data})
    _write_json(target / PAGES, pages_to_check(texts))
    gaps = tuple(Gap(page.path if page.path != "index" else page_of(problem.file), problem.part, problem.message)
                 for page in pages for problem in page.gaps)
    write_gaps(target, gaps)
    end = time.monotonic()
    logger.info("[handbook] %d pages with %d gaps in %.1f s: repository read in %.1f s, pages made in %.1f s, written in %.1f s",
                len(pages), len(gaps), end - start, read - start, made - read, end - made)
    return Prepared(len(pages), gaps)


# -- Sphinx ------------------------------------------------------------------------------------------------------------

def missing_packages() -> list[str]:
    return [name for name in PACKAGES if importlib.util.find_spec(name) is None]


def build_html(source: Path, target: Path) -> int:
    """Run Sphinx with this Python on a prepared folder; returns its exit code, which is not 0 after any warning."""
    start = time.monotonic()
    paths = [str(GENERATOR_ROOT), *filter(None, [os.environ.get("PYTHONPATH")])]
    command = [sys.executable, "-m", "sphinx", "-b", "html", "-W", "--keep-going", "-q", "-E", "-j", "auto",
               "-d", str(target.parent / "doctrees"), str(source), str(target)]
    code = subprocess.run(command, check=False, env={**os.environ, "PYTHONPATH": os.pathsep.join(paths), "PYTHONUTF8": "1"}).returncode
    logger.info("[handbook] Sphinx ended with %d after %.1f s", code, time.monotonic() - start)
    return code


def formula_gaps(source: Path) -> list[Gap]:
    """The formulas that Sphinx could not convert; the page shows each as missing."""
    return [Gap(entry["page"], "", entry["message"]) for path in sorted((source / FORMULA_GAPS).glob("*.json"))
            for entry in json.loads(path.read_text(encoding="utf-8"))]
