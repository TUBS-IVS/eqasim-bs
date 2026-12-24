"""Text for the pages of the handbook: harmless text, links to records, tables.

Three kinds of text reach a page, and each has one way in:

- text of the records and of the files they name (written by the maintainers) goes through ``public`` and then
  ``Linker.markdown``: Markdown with links to records, files and issues, without paths of single machines;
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
_LOCAL_PATH = re.compile(rf"[A-Za-z]:\\{_PATH}|[A-Za-z]:/(?:Users|Documents and Settings)/{_PATH}"
                         rf"|(?<![\w.])/(?:home|Users)/[\w.-]+{_PATH}|(?<![\w./~-])~/{_PATH}")
_SERVER_NAME = re.compile(_SERVER_WORD)
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")


def public(text: str) -> str:
    """The text without what identifies a machine or a person: ``run server``, ``local path``, ``e-mail address``."""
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


_FENCE = re.compile(r"^(```|~~~)")


def shift_headings(markdown: str, by: int) -> str:
    """Place the headings of a text below a section of the given level, without gaps between levels."""
    out, fence, above = [], False, [(0, by)]
    for line in markdown.splitlines():
        if _FENCE.match(line.strip()):
            fence = not fence
        if not fence and re.match(r"#{1,6} ", line):
            level = len(line) - len(line.lstrip("#"))
            while above[-1][0] >= level:
                above.pop()
            above.append((level, above[-1][1] + 1))
            line = "#" * min(6, above[-1][1]) + line[level:]
        out.append(line)
    return re.sub(r"\n\s*(-{3,}|\*{3,}|_{3,})\s*\Z", "", "\n".join(out))


# -- links ---------------------------------------------------------------------------------------------------------------

_SPLIT = re.compile(
    r"(^```.*?^```[^\n]*$|^~~~.*?^~~~[^\n]*$|`(?:[^`\n]|\n(?!\s*\n))+`|!?\[(?:[^\[\]]|\[[^\]]*\])*\]\([^)\s]*\)"
    r"|<https?://[^>\s]+>|https?://[^\s)>\]|]+)", re.S | re.M)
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
        out = []
        for index, part in enumerate(_SPLIT.split(public(str(text)))):
            if index % 2 == 0:
                part = re.sub(r"<(?=[A-Za-z/!?])", "&lt;", part)
                part = re.sub(r"\{(?=[a-z][\w:.+-]*\}`)", "&#123;", part)
                part = re.sub(r"_(?=\{)|(?<=\})_", r"\\_", part)
                # a wildcard such as seed_*.py is no emphasis
                part = re.sub(r"(?<=[\w/.-])\*(?=[_/]|\.\w|\w*[_.]\w)|(?<=[_/])\*(?!\*)|(?<!\*)\*(?=[_.]\w)", r"\\*", part)
                part = re.sub(r"\bADR-\d{4}(?:/\d{4})+", lambda m: m.group(0)[:8] + "".join(
                    "/" + self._adr_link(number, number, own) for number in m.group(0)[9:].split("/")), part)
                part = _ADR.sub(lambda m: self._adr_link(m.group(1), m.group(0), own), part)
                part = _ISSUE.sub(lambda m: f"[#{m.group(1)}]({self.issue(m.group(1))})", part)
            elif _FENCE.match(part) or part.startswith("<http"):
                pass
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
                part = f"{link.group(1)}{link.group(2)}]({self.target(link.group(3), folder)})"
            out.append(part)
        return "".join(out)

    @staticmethod
    def inline(text: object) -> str:
        """A record text for a heading or a place where a link would be wrong: in one line, without machines, as written."""
        words = public(" ".join(str(text).split()))
        return re.sub(r"\{(?=[a-z][\w:.+-]*\}`)", "&#123;", re.sub(r"<(?=[A-Za-z/!?])", "&lt;", words))

    def _adr_link(self, number: str, text: str, own: str | None) -> str:
        target = self._decisions.get(number)
        return f"[{text}]({target})" if target and own not in (number, f"ADR-{number}") else text

    def text(self, value: object, folder: str = "docs") -> str:
        """Free text of a record: a string, or a list or mapping of them. Blocks with aligned columns stay as typed."""
        if value is None or value == "":
            return ""
        if isinstance(value, (list, tuple)):
            return "\n".join("- " + re.sub(r"\n\s*", " ", self.text(item, folder)).strip() for item in value)
        if isinstance(value, Mapping):
            return "\n".join(f"- **{str(key).replace('_', ' ')}:** " + re.sub(r"\n\s*", " ", self.text(item, folder)).strip()
                             for key, item in value.items() if item not in (None, "", []))
        blocks = []
        for block in re.split(r"\n\s*\n", str(value).strip("\n")):
            blocks.append(f"```text\n{public(block)}\n```" if _is_grid(block)
                          else self.markdown(re.sub(r"^#+ ", "", block, flags=re.M), folder))
        return "\n\n".join(blocks)

    def report_unresolved(self) -> None:
        if self.unresolved:
            logger.warning("[handbook] %d link(s) of record texts lead out of the repository and show its address instead: %s",
                           sum(self.unresolved.values()), ", ".join(sorted(self.unresolved)[:5]))
