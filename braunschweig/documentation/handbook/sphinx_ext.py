"""The Sphinx extension of the handbook: the only module of the generator that needs Sphinx, loaded by ``conf.py``.

- the section of a part takes over the id of the ``<div class="hb-step" id="step-...">`` before it;
- ``data-tex`` becomes a formula in MathML; one that cannot be read is shown as missing and written to ``FORMULA_GAPS``;
- dates and decision numbers do not break at the end of a line, long names in code may;
- pages with ``noindex`` in their head ask search engines to skip them;
- the rule that lets a page change fade stands in front of all style sheets (see ``_fade_rule``);
- every page names the data files of the build, which the scripts load when they need them;
- every page ends with the commit and the date of the build and the link "Report an error";
- the search index reduces each word to its stem once and not at every occurrence, and what the head and the menu of all pages
  of a folder have in common is computed once per folder;
- the time of each phase of the build is logged.

Pages are read and written in parallel processes: nothing here changes the shared environment, and each page writes a file
of its own.
"""
from __future__ import annotations

import html
import json
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode

import latex2mathml.converter
from docutils import nodes
from sphinx.application import Sphinx
from sphinx.errors import ExtensionError
from sphinx.search.en import SearchEnglish
from sphinx.util.parallel import parallel_available

from braunschweig.documentation.handbook import REPO_URL, SITE_URL
from braunschweig.documentation.handbook.build import FORMULA_GAPS

_STEP = re.compile(r'<div class="hb-step" id="([^"]+)"></div>\s*')
_FORMULA = re.compile(r'<(div|span) class="hb-(eq|m)" data-tex="([^"]*)"></\1>')
_TAGS = re.compile(r"(<script.*?</script>|<svg.*?</svg>|<math.*?</math>|<[^>]+>)", re.S)
_KEEP_TOGETHER = re.compile(r"(\bADR-\d{4}\b|(?<![\w/-])\d{4}-\d\d-\d\d(?![\w-]))")
_LONG_NAME = re.compile(r'(<span class="pre">)([^<]{16,})(</span>)')


class English(SearchEnglish):
    """The English search with a memory: the same few thousand words occur on every page."""

    def __init__(self, options: dict) -> None:
        super().__init__(options)
        self.stem = lru_cache(maxsize=None)(super().stem)


def _name_sections(app: Sphinx, document: nodes.document) -> None:
    """Before the table of contents is collected, so that it links to the stable id of a part."""
    for mark in list(document.findall(nodes.raw)):
        found = _STEP.fullmatch(mark.astext())
        section = mark.next_node(nodes.section, ascend=True) if found else None
        if section is not None:
            section["ids"].insert(0, found[1])
            mark.parent.remove(mark)


def _mark_internal_links(app: Sphinx, document: nodes.document) -> None:
    """The links inside the site were resolved before Sphinx read the page; only the class of the link is missing."""
    for link in document.findall(nodes.reference):
        if not re.match(r"[a-z][a-z0-9+.-]*:|//", link.get("refuri", "")):
            link["internal"] = True


def _formulas(app: Sphinx, page: str, body: str) -> str:
    unreadable = []

    def convert(hit: re.Match) -> str:
        tex = html.unescape(hit[3])
        try:
            formula = latex2mathml.converter.convert(tex, display="block" if hit[2] == "eq" else "inline")
        except Exception as error:  # the converter has no common class for what it cannot read
            unreadable.append({"page": page, "message": f"the formula {tex!r} cannot be read ({type(error).__name__}): correct its TeX"})
            return '<span class="hb-gap">formula missing</span>'
        return f'<div class="hb-eq">{formula}</div>' if hit[2] == "eq" else formula

    body = _FORMULA.sub(convert, body)
    if unreadable:
        folder = Path(app.srcdir) / FORMULA_GAPS
        folder.mkdir(exist_ok=True)
        (folder / f"{page.replace('/', '--')}.json").write_text(json.dumps(unreadable), encoding="utf-8")
    return body


def _line_breaks(body: str) -> str:
    pieces = [piece if index % 2 else _KEEP_TOGETHER.sub(r'<span class="hb-nb">\1</span>', piece)
              for index, piece in enumerate(_TAGS.split(body))]
    return _LONG_NAME.sub(lambda hit: hit[1] + re.sub(r"([_./])(?=\w)", r"\1<wbr>", hit[2]) + hit[3], "".join(pieces))


def _build_note(app: Sphinx, page: str) -> str:
    commit = app.config.handbook_commit
    report = urlencode({"title": f"Handbook: error on the page {page}",
                        "body": f"Page: {SITE_URL}{page}.html\nCommit: {commit}\n\nWhat is wrong:\n"})
    return (f'<p class="hb-small hb-built">Built on {app.config.handbook_built} from the commit <a href="{REPO_URL}/commit/{commit}">'
            f'<code>{commit[:9]}</code></a>. <a href="{html.escape(f"{REPO_URL}/issues/new?{report}", quote=True)}">Report an error</a></p>')


def _share_between_pages(app: Sphinx) -> None:
    """Compute the tags of styles and scripts and the menu once per folder: they differ only by the path to the root.

    A page that is in the menu is marked there, so it gets a menu of its own. Nothing is kept from one build to the next.
    """
    shared: dict[tuple[str, str, str], str] = {}
    app.builder.templates.environment.auto_reload = False  # no template changes during a build

    def once(folder: str, name: str, compute: Callable[..., str]) -> Callable[..., str]:
        def look_up(*arguments: object, **options: object) -> str:
            key = (folder, name, repr((arguments, sorted(options.items()))))
            if key not in shared:
                shared[key] = compute(*arguments, **options)
            return shared[key]

        return look_up

    def share(app: Sphinx, page: str, template: str, context: dict, doctree: nodes.document | None) -> None:
        in_menu = "orphan" not in (context.get("meta") or {})
        for name in ("css_tag", "js_tag") if in_menu else ("css_tag", "js_tag", "toctree"):
            context[name] = once(page.rpartition("/")[0], name, context[name])

    app.connect("html-page-context", share, priority=100)  # before the theme builds its menu


@lru_cache(maxsize=None)
def _fade_rule(source: str) -> str:
    """The line of ``handbook.css`` about page changes, for the head of each page.

    Chrome gives the fade up, with an error in the console, when it reads any other style sheet of the new page before the
    one that holds the rule; which one comes first differs from one page change to the next.
    """
    lines = (Path(source) / "_static/handbook.css").read_text(encoding="utf-8").splitlines()
    rule = next((line for line in lines if "@view-transition" in line), "")
    if not re.match(r"@media \(prefers-reduced-motion: no-preference\) \{ @view-transition \{.*\} \}$", rule):
        raise ExtensionError("docs/handbook/static/handbook.css must hold the rule for page changes in one line, '@media "
                             "(prefers-reduced-motion: no-preference) { @view-transition { navigation: auto; } }', because every "
                             f"page carries a copy of this line in its head; found: {rule or 'no @view-transition'}")
    return f"<style>{rule}</style>"


def _finish_page(app: Sphinx, page: str, template: str, context: dict, doctree: nodes.document | None) -> None:
    names = html.escape(json.dumps(app.config.handbook_data), quote=True)
    context["metatags"] = context.get("metatags", "") + f'\n{_fade_rule(str(app.srcdir))}\n<meta name="hb-data" content="{names}">'
    body = context.get("body")
    if not body:
        return
    if "data-tex=" in body:
        body = _formulas(app, page, body)
    context["body"] = _line_breaks(body + _build_note(app, page))
    if "noindex" in (context.get("meta") or {}):
        context["metatags"] += '\n<meta name="robots" content="noindex">'


def _log_phases(app: Sphinx) -> None:
    """Seconds from the start: pages read, all written (with the search index collected), everything finished."""
    start, phases = time.monotonic(), []

    def note(name: str) -> None:
        phases.append(f"{name} {time.monotonic() - start:.1f} s")

    app.connect("env-updated", lambda app, env: note("read until"))
    app.connect("html-collect-pages", lambda app: note("written until") or [])

    def report(app: Sphinx, error: Exception | None) -> None:
        note("finished at")
        processes = app.parallel if parallel_available else 1  # there are no parallel builds on Windows
        print(f"[handbook] Sphinx with {processes} process(es): {', '.join(phases)}", flush=True)

    app.connect("build-finished", report)


def setup(app: Sphinx) -> dict:
    app.add_config_value("handbook_commit", "", "html")
    app.add_config_value("handbook_built", "", "html")
    app.add_config_value("handbook_data", {}, "html")
    app.add_search_language(English)
    app.connect("doctree-read", _name_sections, priority=100)
    app.connect("doctree-read", _mark_internal_links)
    app.connect("builder-inited", _share_between_pages)
    app.connect("html-page-context", _finish_page)
    _log_phases(app)
    return {"parallel_read_safe": True, "parallel_write_safe": True}
