"""The page of a chapter: the written text with its marks replaced, and the generated sections between.

The outline is the one of the accepted fleet chapter: lead, strip with key figures and state of the text, opening
figure, purpose, methodology with one section per part, settings, assumptions, comparison, limitations, known problems,
records, history. A chapter without a text shows the generated sections only.

A gap is a problem of the checks H1 to H5 (``Site.problems``) or a mark whose target does not exist. It never stops the
page: a missing number, table, picture or part is shown in its place (class ``hb-gap``), a relation that no longer holds
below the title of its part, everything else at the state of the text.

Markup for the style sheet and ``sphinx_ext.py``: ``hb-fact`` (number with its source), ``hb-cap`` (caption of a table),
``hb-strip`` (key figures), ``<div class="hb-step" id="step-<part>">`` directly before the heading of a part, whose section takes
over the id, and ``<div class="hb-eq" data-tex="...">`` and ``<span class="hb-m" data-tex="...">``, which become formulas.

Standard library only.
"""
from __future__ import annotations

import html
import logging
import re
from typing import Iterable, Mapping, Sequence

from braunschweig.documentation.handbook import JAVA_URL, README_PICTURES, REPO_URL
from braunschweig.documentation.handbook.assignment import JAVA_AREA
from braunschweig.documentation.handbook.chapters import Chapter, Page, Part, Problem, split_sections
from braunschweig.documentation.handbook.history import JAVA_REPOSITORY, REPOSITORY, Merge, open_merges, unread_messages
from braunschweig.documentation.handbook.numbers import fill_formula, replace_marks, show
from braunschweig.documentation.handbook.record_pages import (NO_EXPLANATION, code, container, feature_status, issue_item,
                                                              list_cell, setting_anchor, setting_explanation, setting_value,
                                                              shortened, storage_badge)
from braunschweig.documentation.handbook.site import Site, SitePage
from braunschweig.documentation.handbook.text import first_sentence, inert, public, shift_headings, table

logger = logging.getLogger("braunschweig")

NOT_WRITTEN = ("The explanation of this part of the model has not been written yet. The following lists are generated from "
               "the records.")
SETTINGS_PAGE = "/reference/settings/index.md"
#: The section of the text that the parts follow.
METHODOLOGY = "Methodology"
HISTORY_LENGTH = 10
#: More open merges than this are listed in a block that opens on a click.
OPEN_MERGES_IN_LINE = 10

#: Private-use characters hold the place of finished HTML while the text around it is turned into Markdown with links.
_INLINE, _BLOCK, _END = "\ue000", "\ue001", "\ue002"
_HELD = re.compile(f"[{_INLINE}{_BLOCK}]([0-9]+){_END}")
_HELD_BLOCK = re.compile(f"{_BLOCK}[0-9]+{_END}")
_CODE_SPAN = re.compile(r"(?<![`\\])(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)", re.S)
_LIST_SIGNS = re.compile(r"[ \t]*(?:(?:[-*+]|[0-9]+[.)]|>)[ \t]+)*")
_NAME = re.compile(r"[\w-]+")


# -- small pieces ------------------------------------------------------------------------------------------------------

def gap(words: str) -> str:
    return f'<span class="hb-gap">{html.escape(words)}</span>'


def fact(site: Site, shown: str, source: str) -> str:
    """A number of a text, linked to its source at the commit of this build."""
    name = html.escape(source.rsplit("/", 1)[-1], quote=True)
    return f'<a class="hb-fact" href="{html.escape(site.linker.blob(source), quote=True)}" title="Source: {name}">{inert(shown)}</a>'


def strip(items: Iterable[tuple[object, str]]) -> str:
    """Key figures side by side, each with its words; a figure may be finished HTML."""
    cells = "".join(f"<div><b>{value}</b><span>{html.escape(words)}</span></div>" for value, words in items)
    return f'<div class="hb-strip hb-panel hb-viz">{cells}</div>'


def listed(items: Sequence[str]) -> str:
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def message_text(message: str) -> str:
    """The message of a check for the page; a mark that it names stands as code."""
    pieces = re.split(r"(\[\[[^\n]*?\]\]|\[\[|\]\])", public(message))
    return "".join(f"<code>{inert(piece)}</code>" if index % 2 else inert(piece) for index, piece in enumerate(pieces))


# -- the text ----------------------------------------------------------------------------------------------------------

class TextRenderer:
    """Turns the texts of a chapter or a page into Markdown and collects what is missing in them.

    ``texts`` is every text in the order of the page: tables are numbered in this order.
    """

    def __init__(self, site: Site, item: Chapter | Page, path: str, texts: Iterable[str]) -> None:
        self.site = site
        self.numbers = site.numbers(item)
        self.path = path
        self.gaps: list[Problem] = []
        #: Names of numbers and marks that the page shows as missing in their place.
        self.shown_as_missing: set[str] = set()
        self._places = {str(key): f"{SETTINGS_PAGE}#{setting_anchor(key)}" for key in site.settings}
        self._tables: dict[str, int] = {}
        for text in texts:
            replace_marks(text, self._count_table, lambda left: left)
        self._captions: set[str] = set()

    def _count_table(self, mark: str, content: str) -> str:
        name, bar, _ = content.partition("|")
        if mark == "tab" and bar:
            self._tables.setdefault(name, len(self._tables) + 1)
        return ""

    def missing_number(self, name: str) -> str:
        self.shown_as_missing.add(name)
        return gap("number missing")

    def render(self, text: str, file: str, part: str = "", level: int = 1) -> str:
        """The Markdown of one text; its headings are placed below a heading of ``level``."""
        values = self.numbers.of(part)
        held: list[str] = []

        def hold(markup: str, block: bool = False) -> str:
            held.append(markup)
            return f"{_BLOCK if block else _INLINE}{len(held) - 1}{_END}"

        def missing(kind: str, message: str) -> str:
            problem = Problem(file, part, message)
            if problem not in self.gaps:
                self.gaps.append(problem)
            return gap(f"{kind} missing")

        def leftover(words: str) -> str:
            self.shown_as_missing.add(words)
            return hold(gap("number or reference missing"))

        def caption(name: str, words: str) -> str:
            if name in self._captions:
                missing("table", f"the table '{name}' occurs twice in this chapter: give one of them another name")
            self._captions.add(name)

            def in_caption(words: str) -> str:
                self.shown_as_missing.add(words)
                return _INLINE

            pieces = replace_marks(words, lambda mark, content: _INLINE, in_caption).split(_INLINE)
            shown = gap("number or reference missing").join(map(inert, pieces))
            return f'<p class="hb-cap" id="tab-{name}"><span class="hb-no">Table {self._tables[name]}.</span> {shown}</p>'

        def replace(mark: str, content: str) -> str:
            if mark == "n":
                return hold(fact(self.site, values[content].shown, values[content].source) if content in values
                            else self.missing_number(content))
            if mark in ("eq", "m"):
                tex = fill_formula(content.strip(), values)
                if tex is None:
                    names = [name for name in re.findall(r"<(\w+)>", content) if name not in values]
                    return hold([self.missing_number(name) for name in names][0])
                attributes = f'class="hb-{mark}" data-tex="{inert(tex)}"'
                return hold(f"<div {attributes}></div>", block=True) if mark == "eq" else hold(f"<span {attributes}></span>")
            if mark == "tab":
                name, bar, words = content.partition("|")
                if not (bar and words.strip() and _NAME.fullmatch(name)):
                    return hold(missing("table", f"the mark [[tab:{content}]] needs a name and a caption: write "
                                                 "[[tab:<name>|<caption>]] above the table"))
                return hold(caption(name, words), block=True)
            if mark == "t":
                if content not in self._tables or not _NAME.fullmatch(content):
                    return hold(missing("table", f"the text refers to the table '{content}', which it does not have: write "
                                                 f"[[tab:{content}|<caption>]] above the table"))
                return hold(f'<a class="hb-nb" href="#tab-{content}">Table {self._tables[content]}</a>')
            if mark == "picture":
                picture = self.picture(content)
                return hold(picture, block=True) if picture else hold(missing("picture", (
                    f"there is no picture {README_PICTURES}/{content}.svg: name one of the pictures of the README")))
            return hold(missing("figure", f"the figure '{content}' does not exist"))

        text = replace_marks(re.sub(f"[{_INLINE}{_BLOCK}{_END}]", "", text), replace, leftover)
        text = _CODE_SPAN.sub(_open_code, text)
        text = self.site.linker.markdown(text, file.rpartition("/")[0], places=self._places)
        text = "\n".join(map(_free_blocks, text.split("\n")))
        return shift_headings(_HELD.sub(lambda hit: held[int(hit[1])], text), level).strip()

    def picture(self, name: str) -> str | None:
        """A picture of the README with its version for the phone; its description comes from the file itself."""
        folder = self.site.root / README_PICTURES
        if not _NAME.fullmatch(name) or not (folder / f"{name}.svg").is_file():
            return None
        source = (folder / f"{name}.svg").read_text(encoding="utf-8")
        words = [html.unescape(found[1]).strip() for tag in ("title", "desc")
                 if (found := re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", source, re.S))]
        address = f'{"../" * self.path.count("/")}_static/readme/{name}'
        phone = (f'<source media="(max-width: 600px)" srcset="{address}-phone.svg">' if (folder / f"{name}-phone.svg").is_file() else "")
        return f'<picture>{phone}<img class="hb-photo" src="{address}.svg" alt="{inert(". ".join(filter(None, words)))}"></picture>'


def _open_code(hit: re.Match) -> str:
    """Backticks around finished HTML are no code, or the page would show the HTML as text."""
    fence = len(hit[1]) >= 3 and hit.string[:hit.start()].rpartition("\n")[2].strip() == ""
    if fence or not _HELD.search(hit[2]):
        return hit[0]
    ticks = "&#96;" * len(hit[1])
    return f"{ticks}{hit[2]}{ticks}"


def _free_blocks(line: str) -> str:
    """A formula or caption of its own ends the paragraph before it, and Markdown goes on behind the empty line."""
    if not _HELD_BLOCK.search(line) or line.lstrip().startswith("|"):  # in a table a new line would end the row
        return line
    signs = _LIST_SIGNS.match(line)[0]
    margin = re.sub(r"[^>\s]", " ", signs)
    pieces = [piece.strip() for piece in re.split(f"({_HELD_BLOCK.pattern})", line[len(signs):])]
    pieces = [piece for piece in pieces if piece]
    first = f"{signs}{pieces[0]}"
    lines = [first, *(f"{margin}{piece}" for piece in pieces[1:])]
    empty = margin.rstrip()
    return f"{empty}\n" * (not signs.strip()) + f"\n{empty}\n".join(lines) + f"\n{empty}"


def problem_note(text: str) -> str:
    return container("hb-gap", text)


def relation_note(renderer: TextRenderer, problem: Problem, file: str) -> str:
    sentence = renderer.render(problem.sentence, file, problem.part).replace("\n", " ")
    return problem_note(f"It is no longer certain that the following statement is correct: “{sentence}”")


# -- facts about an area -----------------------------------------------------------------------------------------------

class _Area:
    """The records of one area, and the links to the parts that describe them."""

    def __init__(self, site: Site, area: str, parts: Sequence[Part]) -> None:
        self.site, self.area, self.parts = site, area, parts
        self.number = {part.id: index for index, part in enumerate(parts, 1)}
        self.features = [f for f in site.context.features if f["area"] == area]
        self.steps = [s for s in site.context.stages if s["layer"] == area]
        named = {name for part in parts for name in (*part.data, *(source["data"] for source in part.sources))}
        self.data = [d for d in site.context.datasets
                     if d["dataset"] in named or area in site.assignment.areas_of_dataset(d["dataset"])]
        self.active = [f for f in self.features if f["lifecycle"] == "active"]
        self.compared = sum(f["validation"]["state"] == "measured_vs_reference" for f in self.active)

    def links(self, parts: Iterable[str]) -> str:
        return ", ".join(f"[{self.number[part]}](#step-{part})" for part in parts if part in self.number) or "–"

    def table(self, head: Sequence[str], rows: Iterable[tuple[Sequence[str], Sequence[str]]]) -> str:
        """Rows with the ids of their parts, in the order of the parts; without parts the column is left out."""
        def place(row) -> int:
            return min((self.number[part] for part in row[0] if part in self.number), default=len(self.parts) + 1)
        if not self.parts:
            return table(head, [cells for _, cells in rows])
        return table(["Part", *head], [[self.links(parts), *cells] for parts, cells in sorted(rows, key=place)])

    def key_figures(self) -> list[tuple[object, str]]:
        parts = [(len(self.parts), "parts")] if self.parts else []
        return [*parts, (len(self.data), "data sets"), (len(self.active), "active features"),
                (self.compared, "features compared with independent data")]

    def neighbours(self) -> str:
        before, after = (sorted(side.get(self.area, ())) for side in self.site.neighbours)
        sentences = []
        if before:
            sentences.append(f"This part of the model builds on the chapter{'s' if len(before) > 1 else ''} "
                             f"{listed([self.site.chapter(area) for area in before])}.")
        if after:
            whose = "Its results" if before else "The results of this part of the model"
            sentences.append(f"{whose} are used in the chapter{'s' if len(after) > 1 else ''} "
                             f"{listed([self.site.chapter(area) for area in after])}.")
        return " ".join(sentences)


# -- generated sections ------------------------------------------------------------------------------------------------

def settings_section(records: _Area) -> str:
    site, assignment = records.site, records.site.assignment
    sentences = {key: (part, sentence) for part in reversed(records.parts) for key, sentence in (part.settings or {}).items()}
    keys = [key for part in records.parts for key in part.settings or {}]
    keys += sorted(key for key in {*map(str, site.settings), *site.features_of_setting}
                   if records.area in assignment.areas_of_setting(key))
    rows = []
    for key in dict.fromkeys(keys):
        value = setting_value(site, key)
        name = f"[{code(key)}]({SETTINGS_PAGE}#{setting_anchor(key)})" if key in site.settings else code(key)
        words = site.linker.markdown(sentences[key][1]) if key in sentences else setting_explanation(site, key) or NO_EXPLANATION
        rows.append((assignment.parts_of_setting(records.area, key),
                     [words, name, code(shortened(value)) if value is not None else "default"]))
    if not rows:
        return "No setting of the production configuration belongs to this part of the model."
    return records.table(["Explanation", "Setting", "Value in production"], rows)


def problems_section(site: Site, area: str) -> str:
    if site.issues is None:
        return ("The known problems are not included in this build, because they are read from GitHub when the site is "
                "published.")
    issues = site.issues_by_area.get(area)
    if not issues:
        return "No open issue is assigned to this chapter."
    return ("The following open issues of the repository are assigned to this chapter. The texts are shown as their authors "
            "wrote them.\n\n" + "\n".join(issue_item(site, issue) for issue in issues))


def records_section(records: _Area) -> str:
    site, linker = records.site, records.site.linker

    def described(record: Mapping, text: object) -> str:
        return linker.markdown(record.get("plain_text") or first_sentence(text))

    def parts_with(kind: str, ident: str) -> list[str]:
        return [part.id for part in records.parts
                if ident in getattr(part, kind) or (kind == "data" and ident in {source["data"] for source in part.sources})]

    def title(record: Mapping) -> str:
        return (record.get("plain_title") or record["title"]).lower()

    features = [(parts_with("features", f["feature"]),
                 [list_cell(site, f, linker.address("features", f["feature"]), f["feature"]), described(f, f["description"]), feature_status(f)])
                for f in sorted(records.features, key=lambda f: (f["lifecycle"] != "active", title(f)))]
    steps = [(parts_with("steps", s["stage"]),
              [list_cell(site, s, linker.address("steps", s["stage"]), s["stage"]), described(s, s["description"]), "yes" if s["production"] else "no"])
             for s in sorted(records.steps, key=lambda s: (not s["production"], title(s)))]
    data = [(parts_with("data", d["dataset"]),
             [list_cell(site, d, linker.address("data", d["dataset"]), d["dataset"]), described(d, d.get("provider")), storage_badge(d)])
            for d in sorted(records.data, key=title)]
    blocks = [f"**{name}**\n\n{records.table(head, rows)}" for name, head, rows in (
        ("Features", ["Feature", "Description", "Status and validation"], features),
        ("Calculation steps", ["Step", "Description", "In production"], steps),
        ("Data sets", ["Data set", "Description", "Stored"], data)) if rows]
    return "\n\n".join(blocks) or "No record is assigned to this chapter."


def merge_link(merge: Merge) -> str:
    url = REPO_URL if merge.repository == REPOSITORY else JAVA_URL
    return f"[{merge.label}]({url}/{f'pull/{merge.number}' if merge.number is not None else f'commit/{merge.commit}'})"


def history_section(site: Site, area: str) -> str:
    merges = [merge for merge in site.merges if area in site.assignment.areas_of_change(merge)][:HISTORY_LENGTH]
    java = f" The merges of the Java code ({JAVA_REPOSITORY}) are not part of this list." if area == JAVA_AREA else ""
    if not merges:
        return f"None of the last {len(site.merges)} merges of the model concerns this chapter.{java}"
    rows = []
    for merge in merges:
        numbers = sorted({number for path in merge.files for number in re.findall(r"^docs/decisions/ADR-(\d{4})", path)})
        decisions = [f"[ADR-{number}]({site.linker.decision(number)})" for number in numbers if site.linker.decision(number)]
        rows.append([merge.date[:10], merge_link(merge), inert(public(merge.title)), ", ".join(decisions[:5]) or "–"])
    intro = (f"The following table lists the last {len(rows)} merges that concern this chapter." if len(rows) == HISTORY_LENGTH
             else f"Of the last {len(site.merges)} merges of the model, {len(rows)} concern{'s' if len(rows) == 1 else ''} this chapter.")
    return f"{intro}{java}\n\n{table(['Date', 'Merge', 'Title', 'Decisions'], rows)}"


def state_of_text(site: Site, chapter: Chapter) -> str:
    """The date the text was written against, and the merges it does not reflect yet, by number and with links."""
    start = str(chapter.written_against)
    known = [*site.merges, *(site.java or ())]
    merges = open_merges(chapter, known, site.assignment)
    unread = unread_messages(merges, known)
    # ``open_merges`` cannot notice that the Java merges are missing, so the page says it.
    left_out = chapter.area == JAVA_AREA and site.java is None
    where = " of this repository" if left_out else ""
    words = [f"The text was written against the code of {show(site.commit_date(start), 'date')} "
             f"([{code(start[:9])}]({REPO_URL}/commit/{start}))."]
    links = ", ".join(map(merge_link, merges))
    block = ""
    if not merges:
        words.append(f"All later merges{where} that concern this chapter are reflected in it.")
    else:
        count = f"{len(merges)} merge{'s' if len(merges) > 1 else ''}{where} that concern{'' if len(merges) > 1 else 's'} this chapter"
        verb = "are" if len(merges) > 1 else "is"
        if len(merges) <= OPEN_MERGES_IN_LINE:
            words.append(f"Since then, {count} {verb} not reflected in the text yet: {links}.")
        else:
            words.append(f"Since then, {count} {verb} not reflected in the text yet.")
            block = f'\n\n<details class="hb-data"><summary>Merges that are not reflected yet</summary>\n\n{links}\n\n</details>'
    if unread:
        logger.info("[handbook] chapter %s: the commit messages of %d squash merges were not read, so some of its %d open merges may be "
                    "settled", chapter.area, unread, len(merges))
        words.append(f"The commit messages of {unread} squash merge{'s were' if unread > 1 else ' was'} not read in this build, so some of "
                     "these merges may already be reflected.")
    if left_out:
        words.append(f"The merges of the Java code ({JAVA_REPOSITORY}) are not included in this build, so it is unknown "
                     "whether the text reflects them.")
    return " ".join(words) + block


# -- the page ----------------------------------------------------------------------------------------------------------

def _part_sections(site: Site, chapter: Chapter, renderer: TextRenderer, problems: Sequence[Problem]) -> list[str]:
    """One numbered section per part, then the parts whose file cannot be read."""
    out = []
    for number, part in enumerate(chapter.parts, 1):
        notes = [relation_note(renderer, problem, part.file) for problem in problems if problem.part == part.id and problem.sentence]
        out += [f'<div class="hb-step" id="step-{part.id}"></div>', f"### {number}. {site.linker.inline(part.title)}", *notes,
                renderer.render(part.body, part.file, part.id, level=3)]
    readable = {part.id for part in chapter.parts}
    out += [problem_note(f"The part `{problem.part}` cannot be shown, because its file cannot be read: {message_text(problem.message)}")
            for problem in problems if problem.part and problem.part not in readable]
    return out


def _split_at_figure(lead: str) -> tuple[str, str]:
    """The lead before and from its opening figure, in front of which the key figures stand."""
    found = re.search(r"^\[\[fig:", lead, re.M)
    return (lead[:found.start()], lead[found.start():]) if found else (lead, "")


def written_chapter(site: Site, chapter: Chapter, problems: Sequence[Problem]) -> SitePage:
    path, records = f"model/{chapter.area}", _Area(site, chapter.area, chapter.parts)
    texts = split_sections(chapter.body)  # the lead under "", then the sections in their order
    in_order = [text for name, text in texts.items() for text in
                ([text, *(part.body for part in chapter.parts)] if name == METHODOLOGY else [text])]
    renderer = TextRenderer(site, chapter, path, in_order)
    before, opening = (renderer.render(text, chapter.file) for text in _split_at_figure(texts[""]))
    headline = []
    if chapter.headline:
        name, values = chapter.headline["number"], renderer.numbers.of("")
        headline = [(fact(site, values[name].shown, values[name].source) if name in values else renderer.missing_number(name),
                     chapter.headline["label"])]
    sections = []
    for name, text in texts.items():
        if name:
            sections += [f"## {name}", renderer.render(text, chapter.file, level=2)]
        if name == METHODOLOGY:
            sections += _part_sections(site, chapter, renderer, problems)
            sections += ["## Settings", settings_section(records)]
    # Only now it is known which numbers the page shows as missing.
    readable = {part.id for part in chapter.parts}
    notes = [relation_note(renderer, problem, chapter.file) for problem in problems if not problem.part and problem.sentence]
    notes += [problem_note(message_text(problem.message)) for problem in problems
              if not problem.sentence and problem.missing not in renderer.shown_as_missing
              and not (problem.part and problem.part not in readable)]
    blocks = [f"# {site.linker.inline(chapter.title)}", before, strip([*headline, *records.key_figures()]), records.neighbours(),
              state_of_text(site, chapter), *notes, opening, *sections, *_last_sections(site, records)]
    return SitePage(path, _joined(blocks), gaps=(*problems, *renderer.gaps))


def _last_sections(site: Site, records: _Area) -> list[str]:
    return ["## Known problems and planned work", problems_section(site, records.area),
            "## Features, steps and data", records_section(records), "## History", history_section(site, records.area)]


def _joined(blocks: Iterable[str]) -> str:
    return "\n\n".join(block.strip("\n") for block in blocks if block.strip()) + "\n"


def chapter_page(site: Site, area: str) -> SitePage:
    """The page of an area: with its text, without one, or with a note that its file cannot be read."""
    path = f"model/{area}"
    chapter, problems = site.handbook.chapters.get(area), site.problems.get(path, [])
    if chapter and chapter.written:
        return written_chapter(site, chapter, problems)
    records = _Area(site, area, ())
    if chapter:
        lead = [container("hb-lead", site.linker.inline(chapter.card) + ("" if chapter.card.endswith(".") else ".")),
                strip(records.key_figures()), records.neighbours(), *(problem_note(message_text(p.message)) for p in problems), NOT_WRITTEN]
    else:
        lead = [*(problem_note(f"The text of this chapter cannot be shown, because its file cannot be read: {message_text(p.message)}")
                  for p in problems), strip(records.key_figures()), records.neighbours()]
    blocks = [f"# {site.linker.inline(site.chapter_title(area))}", *lead, "## Settings", settings_section(records),
              *_last_sections(site, records)]
    return SitePage(path, _joined(blocks), gaps=tuple(problems))


def written_page(site: Site, page: Page) -> SitePage:
    """A page of ``docs/handbook/pages/`` with its marks replaced."""
    problems = site.problems.get(page.id, [])
    renderer = TextRenderer(site, page, page.id, [page.body])
    text = renderer.render(page.body, page.file)
    notes = [relation_note(renderer, problem, page.file) if problem.sentence else problem_note(message_text(problem.message))
             for problem in problems if problem.sentence or problem.missing not in renderer.shown_as_missing]
    return SitePage(page.id, _joined([f"# {site.linker.inline(page.title)}", *notes, text]), gaps=(*problems, *renderer.gaps))
