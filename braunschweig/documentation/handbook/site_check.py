"""The checks of the built site, from the files alone: what a reader would stumble over and what must not go online.

- every link and every loaded file inside the site exists, with its anchor and in the exact spelling of its name;
- nothing is loaded from another server (a link that a reader follows may lead anywhere);
- no page shows a home path, a network share or an e-mail address;
- no mark or markup of the generator is left over outside code.

Standard library only.
"""
from __future__ import annotations

import logging
import posixpath
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from braunschweig.documentation.handbook.text import SHARE

logger = logging.getLogger("braunschweig")

#: The attribute of a tag that names a file which the browser loads on its own.
_LOADED = {"script": "src", "img": "src", "source": "src", "iframe": "src", "video": "src", "audio": "src", "embed": "src",
           "object": "data", "track": "src", "input": "src"}
#: A ``link`` with one of these is loaded; others, such as ``canonical``, only name an address.
_LOADED_RELATIONS = {"stylesheet", "icon", "preload", "modulepreload", "prefetch", "manifest", "preconnect", "dns-prefetch"}
#: Tags that do not separate words: a path or address may run through them.
_INLINE = {"a", "abbr", "b", "code", "em", "i", "mark", "small", "span", "strong", "sub", "sup", "wbr"}
_CODE = {"code", "pre"}
_STYLE_LOADS = re.compile(r"""(?:url\(\s*|@import\s+)["']?((?:https?:)?//[^"')\s]+)""")
_OTHER_SERVER = re.compile(r"(?:https?:)?//")
_HAS_SCHEME = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*:")
#: A home path starts a path, unlike ``spatial/home/locations.py``.
_HOME = re.compile(r"(?<![\w.-])/(?:home|Users)/\w[\w.-]*|\b[A-Za-z]:[\\/]Users[\\/]\w+")
#: Also a path on a drive that stands for a share, such as X:\\projects.
_SHARE = re.compile(rf"(?:{SHARE})[\w$.-]*|(?<!\w)[A-Za-z]:[\\/](?![\\/]|Users[\\/])[\w.-]+")
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
#: A record may show the signs ``:::`` as typed; the containers of the generator are named.
_LEFT_OVER = re.compile(r"\[\[\w[^\n]{0,40}|\[(?:n|tab|t|eq|m|picture|fig|f):[^\n\]]*\]|:{3,}[ ]?(?:\{container\}|hb-)[^\n]{0,40}|\]\(/[^\n)]{0,60}")


class _Page(HTMLParser):
    """What one page contains: its ids, what it links to and loads, and its text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.loads: list[str] = []
        self.text: list[str] = []  # everything a reader sees, code included
        self.attribute_text: list[str] = []
        self.prose: list[str] = []  # without code
        self.left_over: list[str] = []
        self._code = 0
        self._hidden = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag not in _INLINE:
            self.text.append("\n")
            self.prose.append("\n")
        self._code += tag in _CODE
        if tag in ("script", "style"):
            self._hidden = tag
        for name in ("id", "name"):
            if name in attributes:
                self.ids.add(attributes[name])
        for name in ("data-ref", "data-tex"):
            if name in attributes:
                self.left_over.append(f'{name}="{attributes[name]}"')
        if tag in ("a", "area", "use"):
            self.links.append(attributes.get("href", ""))
        if tag == "link" and _LOADED_RELATIONS.intersection(attributes.get("rel", "").lower().split()):
            self.loads.append(attributes.get("href", ""))
        if tag in _LOADED:
            self.loads.append(attributes.get(_LOADED[tag], ""))
        self.loads += [entry.split()[0] for entry in attributes.get("srcset", "").split(",") if entry.strip()]
        self.loads += _STYLE_LOADS.findall(attributes.get("style", ""))
        self.attribute_text += attributes.values()

    def handle_endtag(self, tag: str) -> None:
        if tag not in _INLINE:
            self.text.append("\n")
            self.prose.append("\n")
        if tag in _CODE and self._code:
            self._code -= 1
        if tag == self._hidden:
            self._hidden = ""

    def handle_data(self, data: str) -> None:
        if self._hidden == "style":
            self.loads += _STYLE_LOADS.findall(data)
        elif not self._hidden:
            self.text.append(data)
            self.prose.append("\0" if self._code else data)


def _shortened(items: list[str], length: int = 5) -> str:
    """Each item once, with its number if it occurs several times."""
    counted = [f"{item} ({count} times)" if count > 1 else item for item, count in Counter(items).items()]
    return ", ".join(counted[:length]) + (f" and {len(counted) - length} more" if len(counted) > length else "")


def _target(page: str, url: str) -> tuple[str, str]:
    """The file inside the site and the anchor that a link of ``page`` names."""
    path, _, anchor = url.partition("#")
    path = unquote(path.partition("?")[0])
    if not path:
        return page, unquote(anchor)
    target = posixpath.normpath(posixpath.join("/" if path.startswith("/") else posixpath.dirname(page), path))
    if path.endswith("/") or target == ".":
        target = posixpath.normpath(f"{target}/index.html")
    return target, unquote(anchor)


def problems(folder: Path) -> list[str]:
    """What is wrong with the site in ``folder``, one message per page and kind; empty for a correct site."""
    folder = Path(folder)
    files = {path.relative_to(folder).as_posix(): path for path in folder.rglob("*") if path.is_file()}
    if "index.html" not in files:
        return [f"{folder} holds no index.html, so it is no built site: run 'handbook build' first"]
    pages: dict[str, _Page] = {}
    for name in sorted(name for name in files if name.endswith(".html")):
        pages[name] = _Page()
        pages[name].feed(files[name].read_text(encoding="utf-8"))
        pages[name].close()
    found: list[str] = []
    links = 0
    for name, page in pages.items():
        dead, anchors, servers = [], [], []
        for url in page.loads:
            if _OTHER_SERVER.match(url):
                servers.append(url)
            elif url and not _HAS_SCHEME.match(url) and _target(name, url)[0] not in files:
                dead.append(url)
        for url in page.links:
            if not url or _HAS_SCHEME.match(url) or _OTHER_SERVER.match(url):
                continue
            links += 1
            target, anchor = _target(name, url)
            if target not in files:
                dead.append(url)
            elif anchor and target in pages and anchor not in pages[target].ids:
                anchors.append(url)
        shown = "".join(page.text) + "\n" + "\n".join(page.attribute_text)
        for kind, items in (("dead link to", dead), ("missing anchor", anchors), ("loads from another server:", servers),
                            ("shows a home path:", _HOME.findall(shown)),
                            ("shows a network share or a drive:", _SHARE.findall(shown)), ("shows an e-mail address:", _ADDRESS.findall(shown)),
                            ("left over from the generator:", page.left_over + _LEFT_OVER.findall("".join(page.prose)))):
            if items:
                found.append(f"{name}: {kind} {_shortened(items)}")
    for name in sorted(name for name in files if name.endswith(".css")):
        servers = _STYLE_LOADS.findall(files[name].read_text(encoding="utf-8"))
        if servers:
            found.append(f"{name}: loads from another server: {_shortened(servers)}")
    logger.info("[handbook] site check: %d pages, %d links inside the site, %d problem(s)", len(pages), links, len(found))
    return found
