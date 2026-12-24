"""What the quick search finds and what the preview of a link shows: one entry per chapter, part, page, record and setting.

The build writes the entries as the data file ``index`` (``build.write_data``), and ``docs/handbook/static/quick.js`` reads
them in the browser. An entry holds text without markup; the script shows it as text and never as HTML.
Standard library only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, Mapping

from braunschweig.documentation.handbook.record_pages import (COMMENT_LIMIT, RECORDS, VALID, committed, decision_state, sample_rate,
                                                              setting_anchor, shortened, step_kind, storage_kind, value_text)
from braunschweig.documentation.handbook.site import Site
from braunschweig.documentation.handbook.text import first_sentence, public

#: The kinds of entries. With equally good matches, the quick search shows them in this order.
KINDS = ("chapter", "part", "page", "feature", "step", "data", "setting", "decision", "run")


@dataclass(frozen=True)
class Entry:
    """``title`` is the plain title ("" if the record has none), ``path`` the address inside the site with its anchor,
    ``tone`` the color of the state in the tables (a class of ``.hb-badge``), "" for the neutral one."""

    kind: str
    title: str
    technical: str
    text: str
    ident: str
    state: str
    path: str
    tone: str = ""


def words_of(text: object) -> str:
    """Record text as plain words in one line: links leave their words, code its content; paths of machines are replaced."""
    text = re.sub(r"!?\[([^\[\]]*)\]\([^)\s]*\)", r"\1", str(text or ""))
    return public(" ".join(re.sub(r"\*\*|`+", "", text).split()))


def _record(site: Site, kind: str, folder: str, record: Mapping, ident: str, state: str,
            tone: str = "") -> Entry:
    return Entry(kind, words_of(record.get("plain_title")), words_of(record["title"]),
                 words_of(first_sentence(record.get("plain_text") or record.get("description"))), ident, state,
                 _address(site, folder, ident), tone)


def _address(site: Site, folder: str, ident: str) -> str:
    return site.linker.address(folder, ident).strip("/").removesuffix(".md") + ".html"


def _handbook(site: Site) -> Iterator[Entry]:
    for area, chapter in site.handbook.chapters.items():
        yield Entry("chapter", words_of(chapter.title), "", words_of(chapter.card), area,
                    "" if chapter.written else "not written yet", f"model/{area}.html")
        for part in chapter.parts if chapter.written else ():
            yield Entry("part", words_of(part.title), "", words_of(part.text), part.id, "", f"model/{area}.html#step-{part.id}")
    yield Entry("page", "Start page", "", "", "index", "", "index.html")
    for page in site.handbook.pages.values():
        if page.id != "index":
            yield Entry("page", words_of(page.title), "", "", page.id, "", f"{page.id}.html")
    for folder, title in RECORDS.items():
        yield Entry("page", title, "", "", folder, "", f"reference/{folder}/index.html")


def entries(site: Site) -> list[Entry]:
    """Every chapter, part, page, record and setting, with the address of its page."""
    context = site.context
    found = list(_handbook(site))
    found += [_record(site, "feature", "features", feature, feature["feature"], *VALID[feature["validation"]["state"]])
              for feature in context.features]
    found += [_record(site, "step", "steps", stage, stage["stage"], "in production" if stage["production"] else "not in production",
                      step_kind(stage))
              for stage in context.stages]
    found += [_record(site, "data", "data", dataset, dataset["dataset"],
                      "in the repository" if committed(dataset) else "kept locally", storage_kind(dataset))
              for dataset in context.datasets]
    for key in sorted(site.settings, key=str):
        note = site.setting_comments.get(str(key), "")
        found.append(Entry("setting", "", "", words_of(first_sentence(note, COMMENT_LIMIT)), str(key),
                           f"in production: {shortened(value_text(site.settings[key]))}",
                           f"reference/settings/index.html#{setting_anchor(key)}"))
    for record in context.adrs:
        found.append(Entry("decision", "", words_of(record.title), "", record.id, f"{decision_state(site, record)}, {record.date or 'no date'}",
                           _address(site, "decisions", record.path.rsplit("/", 1)[-1].removesuffix(".md"))))
    for run in context.manifests:
        purpose = ", ".join(str(name).replace("_", " ") for name in run.get("classification") or [])
        found.append(Entry("run", "", "", words_of(f"Purpose: {purpose or 'not recorded'}. Sample: {sample_rate(run)}."), str(run["id"]),
                           f"{(run.get('status') or {}).get('execution')}, {run.get('date')}", _address(site, "runs", run["id"])))
    return found
