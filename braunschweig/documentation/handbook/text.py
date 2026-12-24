"""Text for the pages of the handbook: harmless text, links to records, tables.

Three kinds of text reach a page, and each has one way in:

- text of the records and of the files they name (written by the maintainers) goes through ``public`` and then
  ``Linker.markdown``: Markdown with links to records, files and issues, without paths of single machines. It is common
  Markdown only: what MyST adds to it (directives, roles, targets, comments) appears as typed. Directives are made
  harmless here, the rest is switched off for the whole site in ``docs/handbook/conf.py``;
- text of others (the title and the plain sentence of an issue, a git message) goes through ``inert``: it appears exactly
  as typed and nothing in it is read as Markdown or HTML;
- text of the generator itself is written as it should look.

Standard library only.
"""
from __future__ import annotations

import logging
import posixpath
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from braunschweig.documentation.checks import CheckContext
from braunschweig.documentation.handbook import REPO_URL

logger = logging.getLogger("braunschweig")

#: The name of the run server. It is also a first name; it is replaced where it stands as a word of its own.
SERVER = "felix"

# -- harmless text -------------------------------------------------------------------------------------------------------


def inert(text: str) -> str:
    """The text as typed, in one line: every sign that Markdown or HTML could read becomes ``&#n;``.

    Only letters, digits, blanks, commas and semicolons stay as they are. White space of any kind becomes one blank,
    and control and invisible format characters (among them the signs that reverse the direction of the text) are left
    out, because they cannot be shown as typed.
    """
    out = []
    for sign in " ".join(str(text).split()):
        if sign.isalnum() or sign in " ,;":
            out.append(sign)
        elif unicodedata.category(sign) not in ("Cc", "Cf"):
            out.append(f"&#{ord(sign)};")
    return "".join(out)


_PATH = r"(?:[^\s`'\"<>)\],;]*[^\s`'\"<>)\],;.:])?"
_SERVER_WORD = rf"(?<![\w./~-]){SERVER}(?![\w/-])"
_ON_SERVER = re.compile(rf"(?:[\w.-]+@)?{_SERVER_WORD}:{_PATH}|(?<![\w.])/home/{SERVER}(?![\w.-]){_PATH}")
#: A folder name with blanks goes on up to the next backslash: ``\\server\Urban Lab (UL)\x.csv``.
_BLANKS = r"(?:[ ][^\\:\n`]{1,60}\\(?!\\)[^\s`]*)*"
#: A network share, also as JSON writes it, and with the first backslash lost, which Markdown takes for an escape. The
#: server then needs a dot in its name, or every command of TeX would be one.
SHARE = r"(?<!\\)\\{2,4}[\w.-]+\\{1,2}[\w$]|(?<![\w\\])\\[\w-]+(?:\.[\w-]+)+\\{1,2}[\w$]"
_LOCAL_PATH = re.compile(rf"(?:{SHARE}){_PATH}{_BLANKS}|(?<!\w)[A-Za-z]:\\{_PATH}{_BLANKS}|(?<!\w)[A-Za-z]:/(?!/){_PATH}"
                         rf"|(?<![\w.])/(?:home|Users)/[\w.-]+{_PATH}|(?<![\w./~-])~/{_PATH}")
_SERVER_NAME = re.compile(_SERVER_WORD)
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")


def public(text: str) -> str:
    """The text without what identifies a machine or a person: ``run server``, ``local path``, ``e-mail address``.

    A path on a network share or on a drive with a letter is a ``local path`` like a home path.
    """
    text = _ON_SERVER.sub("run server", str(text))
    text = _LOCAL_PATH.sub("local path", text)
    text = _SERVER_NAME.sub("run server", text)
    return _ADDRESS.sub("e-mail address", text)


def slug(ident: str) -> str:
    return re.sub(r"[^\w.-]+", "-", str(ident)).replace(".", "-").lower()


def first_sentence(text: object, limit: int = 230) -> str:
    """The first sentence of a text, at most ``limit`` characters; a cut text ends with an ellipsis."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    for match in re.finditer(r"[.!?](?=\s+[A-Z(`]|$)", t):
        sentence = t[:match.end()]
        if sentence.count("`") % 2 == 0 and sentence.count("(") <= sentence.count(")") \
                and not re.search(r"\b(e\.g|i\.e|incl|approx|no|vs|cf)\.$", sentence):
            t = sentence
            break
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0]
        if t.count("`") % 2:
            t = t.rsplit("`", 1)[0].rstrip()
        t = re.sub(r"\[[^\]]*(\]\([^)]*)?$", "", t).rstrip(" ,;(") + " …"
    if t.count("(") > t.count(")") and not t.endswith("…"):
        t = t[:t.rindex("(")].rstrip(" ,;") + " …"
    return t


def cell(text: object) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("|", "\\|").strip()


def table(head: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
                     + ["| " + " | ".join(cell(c) for c in row) + " |" for row in rows]) + "\n"


# -- blocks of code and directives ---------------------------------------------------------------------------------------

#: What can stand before a fence: blanks, and the signs of lists and quotes around it.
_SIGNS = r"[ \t]*(?:(?:>|[-*+](?=[ \t])|[0-9]{1,9}[.)](?=[ \t]))[ \t]*)*"
_FENCE = re.compile(rf"({_SIGNS})(`{{3,}}|~{{3,}})(.*)")
_COLONS = re.compile(rf"^({_SIGNS})(:{{3,}})", re.M)


def _entities(signs: str) -> str:
    return "".join(f"&#{ord(sign)};" for sign in signs)


def _opening(line: str) -> tuple[str, str, str] | None:
    """The signs before a fence, the fence and the words behind it; None if the line opens no block of code."""
    hit = _FENCE.fullmatch(line)
    return hit.groups() if hit and not (hit[2][0] == "`" and "`" in hit[3]) else None


def blocks(text: str) -> list[tuple[bool, str]]:
    """The text in pieces of whole lines, each with whether it is a block of code; "\\n" joins them again.

    A fence that opens a directive (its words start with ``{``) is wrapped in a longer one, so that the page shows it as
    typed. A fence that is never closed, or whose list or quote ends before, becomes plain text: Markdown would take
    everything up to the end of the page for code.
    """
    lines, pieces, prose, place = text.split("\n"), [], [], 0
    while place < len(lines):
        opening = _opening(lines[place])
        if not opening:
            prose.append(lines[place])
            place += 1
            continue
        signs, fence, words = opening
        margin = re.sub(r"[^>\s]", " ", signs)
        end = next((number for number in range(place + 1, len(lines))
                    if re.fullmatch(rf"[ \t>]*{fence[0]}{{{len(fence)},}}[ \t]*", lines[number])), None)
        inside = lines[place + 1:end + 1] if end else []
        if not end or any(line.strip(" \t>") and not line.startswith(margin.rstrip()) for line in inside) \
                or (">" not in margin and margin and any(line.strip() and not line.startswith(margin) for line in inside)):
            prose.append(f"{signs}{_entities(fence)}{words}")
            place += 1
            continue
        if prose:
            pieces.append((False, "\n".join(prose)))
            prose = []
        block = lines[place:end + 1]
        if words.lstrip().startswith("{"):
            longer = "`" * (1 + max(3, *(len(run) for line in block for run in re.findall("`+", line) or [""])))
            block = [f"{signs}{longer}text", f"{margin}{fence}{words}", *block[1:], f"{margin}{longer}"]
        pieces.append((True, "\n".join(block)))
        place = end + 1
    if prose:
        pieces.append((False, "\n".join(prose)))
    return pieces


def _one_line(markdown: str) -> str:
    """The text in one line; a block of code becomes code in the line, without the word that names its language."""
    return re.sub(r"\n\s*", " ", re.sub(r"^(`{3,})text\n", r"\1 ", markdown, flags=re.M)).strip()


def shift_headings(markdown: str, by: int) -> str:
    """Place the headings of a text below a section of the given level, without gaps between levels."""
    out, fence, above = [], "", [(0, by)]
    for line in markdown.splitlines():
        opening = _opening(line)
        if fence and re.fullmatch(rf"[ \t>]*{fence[0]}{{{len(fence)},}}[ \t]*", line):
            fence = ""
        elif not fence and opening and not opening[2].lstrip().startswith("{"):  # in a directive stands text
            fence = opening[1]
        if not fence and re.match(r"#{1,6} ", line):
            level = len(line) - len(line.lstrip("#"))
            while above[-1][0] >= level:
                above.pop()
            above.append((level, above[-1][1] + 1))
            line = "#" * min(6, above[-1][1]) + line[level:]
        out.append(line)
    return re.sub(r"\n\s*(-{3,}|\*{3,}|_{3,})\s*\Z", "", "\n".join(out))


# -- links ---------------------------------------------------------------------------------------------------------------

#: What stays together: an escaped sign, code in a line, a link or picture, an address.
_TOKEN = re.compile(r"\\[\\`<]|(?<!`)(?P<ticks>`+)(?!`)(?:(?!\n[ \t>]*\n).)+?(?<!`)(?P=ticks)(?!`)"
                    r"|!?\[(?:[^\[\]]|\[[^\]]*\])*\]\([^)\s]*\)|<https?://[^<>\s]+>|https?://[^\s<)>\]|]+", re.S)
_CODE = re.compile(r"\\[\\`<]|(?<!`)(?P<ticks>`+)(?!`).+?(?<!`)(?P=ticks)(?!`)", re.S)
#: The second line of a table. A sign ``|`` ends a cell even inside code.
_TABLE_LINE = re.compile(r"^[ \t>]*(?:\|[ \t]*)?:?-+:?[ \t]*(?:\||$)", re.M)
_TAG = re.compile(r"<(?=[A-Za-z/!?])")
_ADR = re.compile(r"\bADR-(\d{4})\b")
_ISSUE = re.compile(r"(?<![\w/&\[#])#(\d{2,4})\b")
#: A page of the site as a link target; it is no path of the repository.
SITE_PAGE = re.compile(r"/(?:model|reference)/[^\s#]*\.md(?:#.*)?$")
CHAPTER_FILE = re.compile(r"docs/handbook/chapters/([a-z]+)/chapter\.md$")
WRITTEN_PAGE = re.compile(r"docs/handbook/pages/([\w-]+)\.md$")
CHAPTER_PART = re.compile(r"docs/handbook/chapters/([a-z]+)/(?!chapter\.md$)([\w-]+)\.md$")
KINDS = ("features", "steps", "data", "decisions", "runs")


def _is_grid(block: str) -> bool:
    lines = [line for line in block.splitlines() if line.strip()]
    return len(lines) > 1 and sum(bool(re.search(r"\S {3,}\S", line)) for line in lines) >= 2


def _paragraph(text: str, place: int) -> str:
    """The lines around a place, up to the empty lines before and after it."""
    before = [hit.end() for hit in re.finditer(r"\n[ \t>]*\n", text[:place])]
    after = re.search(r"\n[ \t>]*\n", text[place:])
    return text[before[-1] if before else 0:place + after.start() if after else len(text)]


def _without_tags(words: str) -> str:
    """The words of a link: HTML in them appears as typed, code stays as it is."""
    pieces, position = [], 0
    for hit in _CODE.finditer(words):
        pieces += [_TAG.sub("&lt;", words[position:hit.start()]), hit[0]]
        position = hit.end()
    return "".join([*pieces, _TAG.sub("&lt;", words[position:])])


class Linker:
    """Record text -> Markdown with links to records, files and issues.

    A mention that cannot be linked stays plain text. A link that leads out of the repository is replaced by the
    address of the repository and counted in ``unresolved``, so that nothing is lost without a trace.
    """

    def __init__(self, context: CheckContext, commit: str) -> None:
        self.context = context
        self.commit = commit
        self.root = Path(context.repo_root)
        self.unresolved: Counter[str] = Counter()
        self._pages: dict[str, str] = {}
        for kind, ids in (("features", (r["feature"] for r in context.features)), ("steps", (r["stage"] for r in context.stages)),
                          ("data", (r["dataset"] for r in context.datasets)), ("runs", (r["id"] for r in context.manifests))):
            for ident in ids:
                self._pages.setdefault(str(ident), self.address(kind, ident))
        self._decisions = {record.id[len("ADR-"):]: self.address("decisions", Path(record.path).stem) for record in context.adrs}
        self._decision_files = {Path(record.path).name: self.address("decisions", Path(record.path).stem) for record in context.adrs}
        self._detail: dict[str, str] = {}
        for feature in context.features:
            if feature.get("detail_doc"):
                self._detail.setdefault(feature["detail_doc"].split("#")[0], feature["feature"])

    @staticmethod
    def address(kind: str, ident: str) -> str:
        """The target of a link to the page of a record, in the form that Sphinx resolves for documents."""
        return f"/reference/{kind}/{slug(ident)}.md"

    def page(self, ident: str) -> str | None:
        return self._pages.get(ident)

    def decision(self, number: str) -> str | None:
        return self._decisions.get(number)

    def feature_of_detail(self, path: str) -> str | None:
        """The first feature whose ``detail_doc`` is this file: the page that shows its text."""
        return self._detail.get(path)

    def blob(self, path: str) -> str:
        path = path.strip("/")
        kind = "tree" if (self.root / path).is_dir() else "blob"
        return f"{REPO_URL}/{kind}/{self.commit}/{path}"

    def issue(self, number: int | str) -> str:
        return f"{REPO_URL}/issues/{number}"

    def target(self, url: str, folder: str = "docs") -> str:
        """Where a link of a record text leads: the page of a record, the part of a chapter, or the file in the repository."""
        if re.match(r"(https?:|mailto:|#)", url) or SITE_PAGE.match(url):
            return url
        path, _, anchor = url.partition("#")
        path = posixpath.normpath(posixpath.join(folder, path))
        name = posixpath.basename(path)
        part = CHAPTER_PART.match(path)
        if path.startswith("docs/decisions/") and name in self._decision_files:
            return self._decision_files[name]
        if path.startswith("docs/registry/") and name.endswith(".yml") and self.page(name[:-4]):
            return self.page(name[:-4])
        if path.startswith("docs/runs/") and name.endswith(".yml") and self.page(name[:-4]):
            return self.page(name[:-4])
        if part:
            return f"/model/{part.group(1)}.md#step-{part.group(2)}"
        if CHAPTER_FILE.match(path) or WRITTEN_PAGE.match(path):
            page = CHAPTER_FILE.sub(r"/model/\1.md", WRITTEN_PAGE.sub(r"/\1.md", path))
            return f"{page}#{anchor}" if anchor else page
        if path in self._detail:
            return self.address("features", self._detail[path])
        if path.startswith(".."):
            self.unresolved[url] += 1
            return REPO_URL
        return self.blob(path)

    def markdown(self, text: str, folder: str = "docs", own: str | None = None,
                 places: Mapping[str, str] | None = None) -> str:
        """Markdown with every record, decision, file and issue that the text mentions turned into a link.

        ``own`` is the number of the decision or the id of the record that the text belongs to; it is not linked to itself.
        ``places`` holds further names in backticks with their targets; the name of a record goes first.
        """
        if not text:
            return ""
        return "\n".join(piece if is_code else self._prose(piece, folder, own, places)
                         for is_code, piece in blocks(public(str(text))))

    def _prose(self, text: str, folder: str, own: str | None, places: Mapping[str, str] | None) -> str:
        """``markdown`` for text without blocks of code."""
        text = _COLONS.sub(lambda hit: hit[1] + _entities(hit[2]), text)
        out, position, pieces = [], 0, []
        for hit in _TOKEN.finditer(text):
            token = hit[0]
            if hit["ticks"] and re.search(r"(?<!\\)\|", token) and _TABLE_LINE.search(_paragraph(text, hit.start())):
                token = _TAG.sub("&lt;", token)
            pieces += [(False, text[position:hit.start()]), (True, token)]
            position = hit.end()
        for is_token, part in [*pieces, (False, text[position:])]:
            if not is_token:
                part = _TAG.sub("&lt;", part)
                part = re.sub(r"_(?=\{)|(?<=\})_", r"\\_", part)
                # a wildcard such as seed_*.py is no emphasis
                part = re.sub(r"(?<=[\w/.-])\*(?=[_/]|\.\w|\w*[_.]\w)|(?<=[_/])\*(?!\*)|(?<!\*)\*(?=[_.]\w)", r"\\*", part)
                part = re.sub(r"\bADR-\d{4}(?:/\d{4})+", lambda m: m.group(0)[:8] + "".join(
                    "/" + self._adr_link(number, number, own) for number in m.group(0)[9:].split("/")), part)
                part = _ADR.sub(lambda m: self._adr_link(m.group(1), m.group(0), own), part)
                part = _ISSUE.sub(lambda m: f"[#{m.group(1)}]({self.issue(m.group(1))})", part)
            elif part.startswith(("\\", "<http")):
                pass
            elif part.startswith("``"):
                part = re.sub(r"\s+", " ", part)
            elif part.startswith("`"):
                code = re.sub(r"\s+", " ", part[1:-1]).strip()
                target = self.page(code) if code != own else None
                if not target and places:
                    target = places.get(code)
                if not target:
                    path = code.split("::")[0].split(":")[0]
                    if "/" in path and re.fullmatch(r"[\w./-]+", path) and (self.root / path).exists():
                        target = self.blob(path)
                part = f"[`{code}`]({target})" if target else f"`{code}`"
            elif part.startswith("http"):
                tail = re.search(r"[.,;:]+$", part)
                cut = len(part) - (len(tail.group(0)) if tail else 0)
                part = f"<{part[:cut]}>{part[cut:]}"
            else:
                link = re.match(r"(!?\[)(.*)\]\(([^)\s]*)\)$", part, re.S)
                part = f"{link.group(1)}{_without_tags(link.group(2))}]({self.target(link.group(3), folder)})"
            out.append(part)
        return "".join(out)

    @staticmethod
    def inline(text: object) -> str:
        """A record text for a heading or a place where a link would be wrong: in one line, without machines, as written."""
        words = _COLONS.sub(lambda hit: hit[1] + _entities(hit[2]), public(" ".join(str(text).split())))
        opening = _opening(words)
        return _TAG.sub("&lt;", "".join([opening[0], _entities(opening[1]), opening[2]]) if opening else words)

    def _adr_link(self, number: str, text: str, own: str | None) -> str:
        target = self._decisions.get(number)
        return f"[{text}]({target})" if target and own not in (number, f"ADR-{number}") else text

    def text(self, value: object, folder: str = "docs") -> str:
        """Free text of a record: a string, or a list or mapping of them. Blocks with aligned columns stay as typed."""
        if value is None or value == "":
            return ""
        if isinstance(value, (list, tuple)):
            return "\n".join("- " + _one_line(self.text(item, folder)) for item in value)
        if isinstance(value, Mapping):
            return "\n".join(f"- **{str(key).replace('_', ' ')}:** " + _one_line(self.text(item, folder))
                             for key, item in value.items() if item not in (None, "", []))
        out = []
        for is_code, piece in blocks(public(str(value).strip("\n"))):
            for block in [piece] if is_code else re.split(r"\n\s*\n", piece):
                fence = "`" * max(3, *(len(run) + 1 for run in re.findall("`+", block) or [""]))
                out.append(block if is_code else f"{fence}text\n{block}\n{fence}" if _is_grid(block)
                           else self.markdown(re.sub(r"^#+ ", "", block, flags=re.M), folder))
        return "\n\n".join(out)

    def report_unresolved(self) -> None:
        if self.unresolved:
            logger.warning("[handbook] %d link(s) of record texts lead out of the repository and show its address instead: %s",
                           sum(self.unresolved.values()), ", ".join(sorted(self.unresolved)[:5]))
