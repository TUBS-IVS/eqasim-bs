"""The pages of the records: features, calculation steps, data sets, decisions, runs, settings and known problems.

Every record has one address ``reference/<kind>/<slug>``; each kind has an index page with a filter, the settings and the
known problems are one page each. The generator reads the records and writes Markdown for MyST; text of the records goes
through ``public`` and ``Linker``, text of issues through ``inert`` (see ``text.py``).

Markup that the style sheet and the Sphinx extension of the site must know (``docs/handbook/static``, task 2.6):

- containers (MyST colon fence): ``hb-filter of-<kind>`` around the table of an index, ``hb-subtitle`` for the technical title below
  the heading, ``hb-lead`` for the plain sentence, ``hb-small`` for the note on the source of a text, ``hb-gap`` for a
  missing text;
- ``<span class="hb-badge {good|warn|bad|info|mute|kind}">``, ``<span class="hb-id">`` for an id in small type in a list;
- the neighbours of a step: ``<div class="hb-around">`` with ``<a class="hb-ref" data-ref="/reference/steps/<slug>">``,
  which the extension turns into a relative link (``data-ref`` is a path as in ``/reference/...``, without ``.md``).

Standard library only.
"""
from __future__ import annotations

import html
import json
import logging
import re
from typing import Iterator, Mapping

from braunschweig.documentation.adr import AdrRecord
from braunschweig.documentation.handbook import REPO_URL
from braunschweig.documentation.handbook.issues import Issue
from braunschweig.documentation.handbook.site import Site, SiteError, SitePage
from braunschweig.documentation.handbook.text import (CHAPTER_PART, cell, first_sentence, inert, one_line, public,
                                                      shift_headings, slug, table)
from braunschweig.documentation.schema import MODEL_AREAS

logger = logging.getLogger("braunschweig")

NO_EXPLANATION = "No explanation is recorded for this setting."
#: A comment above a setting that is longer is cut after this many characters; the whole comment is in the file.
COMMENT_LIMIT = 400
KINDS = {"features": "Features", "steps": "Calculation steps", "data": "Data sets", "decisions": "Decisions", "runs": "Runs"}
#: The lists of the records in the menu, with their titles.
RECORDS = {"features": KINDS["features"], "steps": KINDS["steps"], "data": KINDS["data"], "settings": "Settings",
           "decisions": KINDS["decisions"], "runs": KINDS["runs"], "problems": "Known problems"}
LIFE = {"active": "good", "supported": "info", "experimental": "warn", "parked": "mute"}
#: The states of a comparison with observed data (schema.VALIDATION_STATES); they count as measured against a reference.
MEASURED = ("measured_vs_reference", "behaviourally_validated")
VALID = {"unvalidated": ("not validated", "warn"), "measured_vs_reference": ("measured against reference", "good"),
         "behaviourally_validated": ("behavior validated", "good"),
         "not_applicable": ("no validation needed", "mute")}
ADR_KIND = {"active": "good", "superseded": "mute", "superseded in part": "info", "rejected": "mute", "proposed": "warn", "experimental": "warn", "see text": "info"}
GENERAL = "General"


# -- small pieces ------------------------------------------------------------------------------------------------------

def badge(text: object, kind: str = "") -> str:
    return f'<span class="hb-badge {kind}">{html.escape(str(text), quote=True)}</span>'


def flat(text: object) -> str:
    return one_line(str(text))


def container(name: str, text: str) -> str:
    colons = ":" * max(3, *(len(run) + 1 for run in re.findall(":{3,}", text)), 0)  # a line of the text must not close it
    return f"{colons}{{container}} {name}\n{text}\n{colons}"


def order_of(area: str) -> int:
    return MODEL_AREAS.index(area) if area in MODEL_AREAS else len(MODEL_AREAS)


def value_text(value: object) -> str:
    """A setting as it stands in the configuration (a path or an address is replaced, as everywhere)."""
    if value is None:
        return "not set"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, Mapping)):
        return public(json.dumps(value, ensure_ascii=False, default=str))
    return public(str(value))


def code(text: str) -> str:
    return "`" + str(text).replace("`", "'") + "`"


def shortened(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


class _Addresses:
    """Each address once: two records that get the same one are an error, not a silent overwrite."""

    def __init__(self) -> None:
        self._owner: dict[str, str] = {}

    def claim(self, kind: str, ident: str) -> str:
        path = f"reference/{kind}/{slug(ident)}"
        if self._owner.setdefault(path, ident) != ident:
            raise SiteError(f"the {kind} '{self._owner[path]}' and '{ident}' both get the address {path}: rename one "
                            "of them, because their ids differ only in signs that an address cannot hold")
        return path


def index_page(kind: str, intro: str, head: list[str], rows: list[list[str]], indexed: bool = True) -> SitePage:
    body = f"# {KINDS[kind]}\n\n{intro}\n\n::::{{container}} hb-filter of-{kind}\n\n{table(head, rows)}\n::::\n"
    return SitePage(f"reference/{kind}/index", body, indexed)


def heading(site: Site, record: Mapping, own: str, badges: list[str]) -> list[str]:
    """The plain title is the heading, the technical title stands below it; a record without a plain title shows
    its technical title only."""
    inline = site.linker.inline
    plain = record.get("plain_title")
    lines = [f"# {inline(plain or record['title'])}", ""]
    if plain and inline(plain) != inline(record["title"]):
        lines += [container("hb-subtitle", inline(record["title"])), ""]
    lines += [" ".join(badges), ""]
    if record.get("plain_text"):
        lines += [container("hb-lead", site.linker.markdown(record["plain_text"], own=own)), ""]
    return lines


def list_cell(site: Site, record: Mapping, address: str, ident: str) -> str:
    """The plain title first as a link, the id below it in small type."""
    name = site.linker.inline(record.get("plain_title") or record["title"])
    return f'[{name}]({address})<br><span class="hb-id">{html.escape(ident)}</span>'


def feature_status(feature: Mapping) -> str:
    """The state of a feature and of its validation."""
    return f"{life(feature)} {validity(feature)}"


def committed(dataset: Mapping) -> bool:
    return bool((dataset.get("storage") or {}).get("committed"))


def storage_kind(dataset: Mapping) -> str:
    """The color of the place where a data set is kept, the same in the tables and in the previews."""
    return "good" if committed(dataset) else "warn"


def step_kind(stage: Mapping) -> str:
    """The color of whether a calculation step is in production, the same in the tables and in the previews."""
    return "good" if stage["production"] else "mute"


def storage_badge(dataset: Mapping) -> str:
    return badge("repository" if committed(dataset) else "local", storage_kind(dataset))


def life(record: Mapping) -> str:
    return badge(record["lifecycle"], LIFE.get(record["lifecycle"], ""))


def validity(record: Mapping) -> str:
    return badge(*VALID[record["validation"]["state"]])


def link(site: Site, kind: str, ident: str, title: str | None = None) -> str:
    return f"[{title or code(ident)}]({site.linker.address(kind, ident)})"


# -- features ----------------------------------------------------------------------------------------------------------

def method_text(site: Site, feature: Mapping) -> str:
    detail = feature.get("detail_doc")
    ident = feature["feature"]
    if not detail:
        return container("hb-gap", "The method of this feature has not been described yet.")
    path = detail.split("#")[0]
    linker = site.linker
    part = CHAPTER_PART.match(path)
    if part:
        area, part_id = part.groups()
        chapter = site.handbook.chapters.get(area)
        title = next((p.title for p in chapter.parts if p.id == part_id), part_id) if chapter else part_id
        return f"Described in the part [{linker.inline(title)}]({linker.target(path, '')}) of the chapter {site.chapter(area)}."
    if path.startswith("docs/decisions/"):
        return f"Described in [the decision]({linker.target(path, '')})."
    owner = linker.feature_of_detail(path)
    if owner and owner != ident:
        record = next(f for f in site.context.features if f["feature"] == owner)
        return f"Described together with {link(site, 'features', owner, linker.inline(record.get('plain_title') or record['title']))}."
    if not path.startswith("docs/features/") or not (site.root / path).is_file():
        return f"Described in [{code(path)}]({linker.blob(path)})."
    text = (site.root / path).read_text(encoding="utf-8")
    text = re.sub(r"\A\s*# [^\n]*\n", "", re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S))
    source = container("hb-small", f"Text from [{code(path)}]({linker.blob(path)}).")
    return source + "\n\n" + shift_headings(linker.markdown(text, path.rsplit("/", 1)[0], own=ident), 2)


def evidence_lines(site: Site, feature: Mapping) -> list[str]:
    linker, validation, evidence = site.linker, feature["validation"], feature.get("evidence") or {}
    out = []
    if validation.get("metric"):
        out.append("- **Measure:** " + flat(linker.text(validation["metric"])))
    if validation.get("runs"):
        out.append("- **Runs:** " + ", ".join(link(site, "runs", run) if linker.page(run) else code(run) for run in validation["runs"]))
    for key, label, main in (("off_path_byte_identical", "Result unchanged when switched off", "claimed"),
                             ("fallback_rate", "Fallbacks are counted", "instrumented"), ("reference", "Reference", "kind")):
        item = evidence.get(key) or {}
        if item.get(main) is None and not item.get("note"):
            continue
        word = {True: "yes", False: "no"}.get(item.get(main), str(item.get(main) or "").replace("_", " "))
        more = [f"shown by [{code(item['test'].split('::')[-1])}]({linker.blob(item['test'].split('::')[0])})" if item.get("test") else "",
                f"in the log as {code(item['log_marker'])}" if item.get("log_marker") else "",
                linker.markdown(code(item["path"])) if item.get("path") else ""]
        out.append(f"- **{label}:** " + ", ".join(part for part in [word] + more if part)
                   + ("." if item.get("note") else "") + (" " + flat(linker.markdown(item["note"])) if item.get("note") else ""))
    if validation.get("note"):
        out += ["", linker.text(validation["note"])]
    return out


def setting_value(site: Site, key: str) -> str | None:
    """The value in production; ``None`` if the configuration does not set it (the code default applies)."""
    if key in site.settings:
        return value_text(site.settings[key])
    flat_values = site.context.config_values or {}
    return value_text(flat_values[key]) if key in flat_values else None


def feature_page(site: Site, feature: Mapping, path: str) -> SitePage:
    linker, ident = site.linker, feature["feature"]
    on = feature["production"]["enabled"]
    lines = heading(site, feature, ident, [badge("Feature", "kind"), life(feature), badge("on in production" if on else "off in production", "good" if on else "mute"), validity(feature)])
    lines += [linker.text(feature["description"]), "", "| | |", "|---|---|", f"| Chapter | {site.chapter(feature['area'])} |",
              f"| Identifier | {code(ident)} |"]
    introduced = feature.get("introduced") or {}
    origin = [linker.markdown("#" + str(introduced["issue"]).lstrip("#")) if introduced.get("issue") else "",
              linker.markdown(str(introduced.get("adr") or "")),
              f"[PR #{introduced['pr']}]({REPO_URL}/pull/{introduced['pr']})" if str(introduced.get("pr") or "").isdigit() else ""]
    if any(origin):
        lines.append("| Introduced by | " + ", ".join(part for part in origin if part) + " |")
    lines.append("| Pipelines | " + cell(", ".join(f"{code(name)}: {str(use).replace('_', ' ')}" for name, use in (feature.get("pipelines") or {}).items())) + " |")
    if feature.get("stages"):
        lines.append("| Runs in | " + ", ".join(link(site, "steps", step, linker.inline(site.stage_titles[step])) if step in site.stage_titles else code(step)
                                               for step in feature["stages"]) + " |")
    flags = feature["production"].get("flags") or []
    if flags:
        wide = any(site.setting_comments.get(key) for key in flags)
        values = {key: setting_value(site, key) for key in flags}
        rows = [[code(key), code(shortened(values[key])) if values[key] is not None else "default",
                 linker.markdown(site.setting_comments.get(key, "")) or "–"][:3 if wide else 2] for key in flags]
        lines += ["", "## Settings", "", table(["Setting", "Value in production", "Meaning"][:3 if wide else 2], rows)]
    lines += ["", "## Method", "", method_text(site, feature)]
    evidence = evidence_lines(site, feature)
    if evidence:
        lines += ["", "## Evidence", ""] + evidence
    tests = (feature.get("evidence") or {}).get("tests")
    if tests:
        lines += ["", "## Tests", "", "\n".join(f"- [{code(test)}]({linker.blob(str(test).split('::')[0])})" for test in tests)]
    if feature.get("code_paths"):
        lines += ["", "## Code", "", "\n".join(f"- [{code(path_)}]({linker.blob(str(path_).split(':')[0])})" for path_ in feature["code_paths"])]
    return SitePage(path, "\n".join(lines))


def feature_index(site: Site) -> SitePage:
    records = sorted(site.context.features, key=lambda f: (order_of(f["area"]), (f.get("plain_title") or f["title"]).lower()))
    rows = [[list_cell(site, f, site.linker.address("features", f["feature"]), f["feature"]), site.chapter(f["area"]), life(f),
             badge("on", "good") if f["production"]["enabled"] else badge("off", "mute"), validity(f), "yes" if f.get("detail_doc") else "–"]
            for f in records]
    return index_page("features", "A feature is a part of the model that can be switched on or off individually.",
                      ["Feature", "Chapter", "Status", "Production", "Validation", "Method text"], rows)


# -- calculation steps -------------------------------------------------------------------------------------------------

def neighbours(site: Site, ident: str) -> str:
    before, after = site.calls
    if not before.get(ident) and not after.get(ident):
        return ""

    def items(steps) -> str:
        names = sorted(steps, key=lambda s: site.stage_titles[s].lower())
        return "".join(f'<li><a class="hb-ref" data-ref="/reference/steps/{slug(step)}">{html.escape(site.stage_titles[step])}</a></li>'
                       for step in names) or "<li>–</li>"
    return ('<div class="hb-around"><div><b>Reads from</b><ul>' + items(before.get(ident, ())) + '</ul></div><div class="me">'
            + html.escape(site.stage_titles[ident]) + '</div><div><b>Used by</b><ul>' + items(after.get(ident, ())) + "</ul></div></div>")


def feature_table(site: Site, features: list[Mapping]) -> str:
    return table(["Feature", "Description", "Status", "Validation"],
                 [[list_cell(site, f, site.linker.address("features", f["feature"]), f["feature"]),
                   site.linker.markdown(first_sentence(f.get("plain_text") or f["description"])), life(f), validity(f)]
                  for f in sorted(features, key=lambda f: (f["lifecycle"] != "active", (f.get("plain_title") or f["title"]).lower()))])


def data_table(site: Site, datasets: list[str]) -> str:
    by_id = {d["dataset"]: d for d in site.context.datasets}
    linker = site.linker
    return table(["Data set", "Provider", "Date", "Stored"],
                 [[list_cell(site, by_id[d], linker.address("data", d), d), linker.markdown(first_sentence(by_id[d].get("provider"), 70)),
                   linker.markdown(first_sentence(by_id[d].get("vintage"), 60)), "repository" if (by_id[d].get("storage") or {}).get("committed") else "local"]
                  for d in datasets if d in by_id])


def decision_table(site: Site, numbers: list[str]) -> str:
    by_number = {record.id[len("ADR-"):]: record for record in site.context.adrs}
    rows = [[f"[ADR-{n}]({site.linker.decision(n)})", by_number[n].date or "no date", site.linker.inline(by_number[n].title)]
            for n in dict.fromkeys(numbers) if n in by_number]
    return table(["Decision", "Date", "Title"], rows)


def stage_page(site: Site, stage: Mapping, path: str) -> SitePage:
    linker, ident = site.linker, stage["stage"]
    lineage = stage.get("lineage") or {}
    produced = stage["production"]
    badges = [badge("Calculation step", "kind"), badge("in production" if produced else "not in production", step_kind(stage))]
    if lineage.get("type"):
        badges.append(badge(lineage["type"], "info"))
    lines = heading(site, stage, ident, badges)
    lines += [linker.text(stage["description"]), "", neighbours(site, ident), "", "| | |", "|---|---|",
              f"| Chapter | {site.chapter(stage['layer'])} |", f"| Identifier | {code(ident)} |"]
    if lineage.get("upstream"):
        lines.append(f"| Taken from | {cell(linker.markdown(lineage['upstream']))} |")
    if stage.get("code"):
        lines.append("| Code | " + ", ".join(f"[{code(c)}]({linker.blob(str(c).split(':')[0])})" for c in stage["code"]) + " |")
    if lineage.get("notes"):
        lines += ["", linker.text(lineage["notes"])]
    if stage.get("inputs"):
        lines += ["", "## Data", "", data_table(site, stage["inputs"])]
    features = [f for f in site.context.features if f["feature"] in (stage.get("features") or ())]
    if features:
        lines += ["", "## Features", "", feature_table(site, features)]
    if stage.get("decisions"):
        lines += ["", "## Decisions", "", decision_table(site, re.findall(r"ADR-(\d{4})", " ".join(map(str, stage["decisions"]))))]
    if stage.get("notes"):
        lines += ["", "## Notes", "", linker.text(stage["notes"])]
    return SitePage(path, "\n".join(lines))


def stage_index(site: Site) -> SitePage:
    records = sorted(site.context.stages, key=lambda s: (order_of(s["layer"]), site.stage_titles[s["stage"]].lower(), s["stage"]))
    rows = [[list_cell(site, s, site.linker.address("steps", s["stage"]), s["stage"]), site.chapter(s["layer"]),
             badge("yes" if s["production"] else "no", step_kind(s)), str((s.get("lineage") or {}).get("type", ""))] for s in records]
    return index_page("steps", "Each calculation step uses the results of preceding steps and provides its own results to subsequent steps. "
                      "In the code, the calculation steps are referred to as stages.", ["Step", "Chapter", "In production", "Origin"], rows)


# -- data sets ---------------------------------------------------------------------------------------------------------

def dataset_chapters(site: Site, dataset: str) -> str:
    areas = site.assignment.areas_of_dataset(dataset)
    if areas == {"not_used"}:
        return "The model does not use this data set."
    return site.chapters(areas) if areas else "Not assigned to a chapter yet."


def data_page(site: Site, record: Mapping, path: str) -> SitePage:
    linker, ident = site.linker, record["dataset"]
    licence, storage = record.get("licensing") or {}, record.get("storage") or {}
    sharing = licence.get("redistribution") or "unknown"
    badges = [badge("Data set", "kind"), badge("in the repository", "good") if storage.get("committed") else badge("kept locally", "warn"),
              badge(f"sharing {sharing}", {"allowed": "good", "forbidden": "bad"}.get(sharing, "warn"))]
    badges += [badge(str(role).replace("_", " "), "info") for role in record.get("roles") or []]
    lines = heading(site, record, ident, badges)
    lines.append(f"- **Chapter:** {dataset_chapters(site, ident)}")
    for key, label in (("provider", "Provider"), ("vintage", "Date"), ("geography", "Area"), ("crs", "Coordinate system")):
        if record.get(key):
            lines.append(f"- **{label}:** " + flat(linker.markdown(str(record[key]).strip())))
    lines.append(f"- **Identifier:** {code(ident)}")
    used = site.steps_of_dataset.get(ident)
    if used:
        lines += ["", "## Used by", "", "\n".join(f"- {link(site, 'steps', s, linker.inline(site.stage_titles[s]))} "
                                                   f"({site.chapter(next(x['layer'] for x in site.context.stages if x['stage'] == s))})" for s in used)]
    for key, label in (("limitations", "Limitations"), ("notes", "Notes"), ("acquisition", "Acquisition"), ("storage", "Storage"),
                       ("verification", "Checks"), ("requirements", "Required for"), ("licensing", "License")):
        if record.get(key) not in (None, "", [], {}):
            lines += ["", f"## {label}", "", linker.text(record[key])]
    return SitePage(path, "\n".join(lines))


def data_index(site: Site) -> SitePage:
    linker = site.linker
    records = sorted(site.context.datasets, key=lambda d: (d.get("plain_title") or d["title"]).lower())
    rows = [[list_cell(site, d, linker.address("data", d["dataset"]), d["dataset"]), linker.markdown(first_sentence(d.get("provider"), 60)),
             linker.markdown(first_sentence(d.get("vintage"), 50)), storage_badge(d),
             str((d.get("licensing") or {}).get("redistribution") or "–"), str(len(site.steps_of_dataset.get(d["dataset"], ())) or "–")] for d in records]
    intro = ("The following data sets are recorded for the model. The last column gives the number of calculation steps that read each "
             "of them. Data that may not be published are described as well, but they are not included in the repository.")
    if (site.root / "docs/generated/DOWNLOADS.md").is_file():
        intro += f" Instructions for the data that the repository does not hold are in [{code('docs/generated/DOWNLOADS.md')}]({linker.blob('docs/generated/DOWNLOADS.md')})."
    return index_page("data", intro, ["Data set", "Provider", "Date", "Stored", "Sharing", "Steps"], rows)


# -- decisions ---------------------------------------------------------------------------------------------------------

_STATUS = re.compile(r"[^a-z]*(?:(superseded)|(rejected)|(experimental)|(proposed|proposal|draft|pending)"
                     r"|(accepted|active|implemented|enabled|adopted|decided|done|merged))\b")
_IN_PART = re.compile(r"superseded in part|partly superseded|\bpart [a-z]\b[^.]*\bis superseded")


def decision_kind(status: str) -> str:
    """The state that the first word of a status names; what follows it may speak of other decisions or of a part.

    Two remarks behind the first word change the state: a part that is superseded, and an acceptance that is still
    pending although the code exists. A status without a known first word is shown as "see text", never guessed.
    """
    low = status.lower()
    first = _STATUS.match(low)
    if not first:
        return "see text"
    kind = ("superseded", "rejected", "experimental", "proposed", "active")[first.lastindex - 1]
    if kind == "active" and _IN_PART.search(low):
        return "superseded in part"
    return "proposed" if kind == "active" and "acceptance pending" in low else kind


def decision_status(body: str) -> str:
    found = (re.search(r"\*\*Status:?\*\*:?\s*(.+?)(?:\n- \*\*|\n\n)", body, re.S)
             or re.search(r"^## Status\s*\n+(.+?)(?:\n\n|\n## )", body, re.S | re.M))
    return re.sub(r"\s+", " ", found.group(1)).strip() if found else ""


def decision_state(site: Site, record: AdrRecord) -> str:
    """The state of a decision in one word, as its page and its entry in the quick search show it."""
    body = site.context.read_repo_text(record.path).partition("\n")[2]
    return decision_kind(decision_status(body) or record.status or "")


def decisions(site: Site, addresses: _Addresses) -> Iterator[SitePage]:
    linker = site.linker
    rows = []
    for record in site.context.adrs:
        stem = record.path.rsplit("/", 1)[-1][:-len(".md")]
        path = addresses.claim("decisions", stem)
        number = record.id[len("ADR-"):]
        body = site.context.read_repo_text(record.path).partition("\n")[2]
        kind = decision_state(site, record)
        lines = [f"# {record.id}: {linker.inline(record.title)}", "",
                 " ".join([badge("Decision", "kind"), badge(kind, ADR_KIND[kind]), badge(record.date or "no date")]), "",
                 shift_headings(linker.markdown(body, "docs/decisions", own=number), 1)]
        used = site.decisions_used.get(number, ())
        if used:
            titles = {"features": {f["feature"]: f for f in site.context.features}, "steps": {s["stage"]: s for s in site.context.stages}}
            lines += ["", "## Related features and calculation steps", "",
                      "\n".join(f"- {link(site, k, i, linker.inline(titles[k][i].get('plain_title') or titles[k][i]['title']))} ({'feature' if k == 'features' else 'step'})"
                                for k, i in used)]
        yield SitePage(path, "\n".join(lines), indexed=False)
        rows.append((stem, [f"[{record.id}]({linker.address('decisions', stem)})", record.date or "no date", linker.inline(record.title), badge(kind, ADR_KIND[kind])]))
    rows.sort(key=lambda row: slug(row[0]), reverse=True)
    yield index_page("decisions", "Important modeling decisions are documented in architecture decision records (ADR), together with their "
                     "reasons and the rejected alternatives.", ["Decision", "Date", "Title", "Status"], [row for _, row in rows])


# -- runs --------------------------------------------------------------------------------------------------------------

def sample_rate(run: Mapping) -> str:
    rate = (run.get("sampling") or {}).get("rate")
    if isinstance(rate, (int, float)) and not isinstance(rate, bool):
        return f"{100 * rate:g} %"
    return public(str(rate)) if rate else "–"


def run_page(site: Site, run: Mapping, path: str) -> SitePage:
    linker, ident = site.linker, run["id"]
    repository, status, sampling = run.get("repository") or {}, run.get("status") or {}, run.get("sampling") or {}
    commit, state = str(repository.get("commit") or ""), str(status.get("execution"))
    kinds = [str(c).replace("_", " ") for c in run.get("classification") or []]
    lines = [f"# {linker.inline(ident)}", "", " ".join([badge("Run", "kind"), badge(run.get("date")), badge(state, "good" if state == "completed" else "warn")]
                                                       + [badge(k, "info") for k in kinds]), ""]
    if re.fullmatch(r"[0-9a-f]{7,40}", commit):
        lines.append(f"- **Code version:** [{code(commit[:9])}]({REPO_URL}/commit/{commit})")
    lines.append(f"- **Sample:** {sample_rate(run)}")
    if sampling.get("scope"):
        lines.append("- **Scope:** " + flat(linker.markdown(str(sampling["scope"]).strip())))
    for item in run.get("validation") or []:
        if not isinstance(item, Mapping):
            lines += ["", linker.text(item)]
            continue
        lines += ["", "## " + flat(linker.inline(item.get("metric") or "Result")), ""]
        if item.get("reference"):
            lines += ["**Compared with:** " + linker.text(item["reference"]).strip(), ""]
        lines += [linker.text(item.get("result")), "", linker.text(item.get("notes"))]
    for key, label in (("notes", "Notes"), ("source", "Execution"), ("features", "Features"), ("artifacts", "Files"), ("issues", "Issues"), ("decisions", "Decisions")):
        if run.get(key) not in (None, "", [], {}):
            lines += ["", f"## {label}", "", linker.text(run[key], "docs/runs")]
    return SitePage(path, "\n".join(lines), indexed=False)


def run_index(site: Site) -> SitePage:
    records = sorted(site.context.manifests, key=lambda r: str(r.get("date")), reverse=True)
    rows = [[link(site, "runs", r["id"], site.linker.inline(r["id"])), str(r.get("date")), ", ".join(str(c).replace("_", " ") for c in r.get("classification") or []),
             sample_rate(r), str((r.get("status") or {}).get("execution"))] for r in records]
    return index_page("runs", "The following simulation runs and tests were recorded with their code version, purpose and results.",
                      ["Run", "Date", "Purpose", "Sample", "Status"], rows)


# -- settings and known problems ---------------------------------------------------------------------------------------

def setting_anchor(key: object) -> str:
    return "setting-" + re.sub(r"[^\w-]", "-", str(key))


def setting_explanation(site: Site, key: str) -> str:
    """The comment above the setting, cut to its first sentence if it is long; empty if there is none."""
    words = site.setting_comments.get(key, "")
    return site.linker.markdown(first_sentence(words, COMMENT_LIMIT) if len(words) > COMMENT_LIMIT else words)


def settings_page(site: Site) -> SitePage:
    linker = site.linker
    rows = []
    by_id = {f["feature"]: f for f in site.context.features}
    for key in sorted(site.settings, key=str):
        users = site.features_of_setting.get(str(key), [])
        rows.append([f'<a id="{setting_anchor(key)}"></a>{code(key)}', code(value_text(site.settings[key])),
                     setting_explanation(site, str(key)) or NO_EXPLANATION,
                     ", ".join(link(site, "features", f, linker.inline(by_id[f].get("plain_title") or by_id[f]["title"])) for f in users if f in by_id) or "–",
                     site.chapters(site.assignment.areas_of_setting(str(key))) or "–"])
    intro = (f"This page lists the {len(rows)} settings of the production configuration: the base configuration with the overlay of the "
             f"production run. The explanation is the comment above the setting in [{code('configs/base_bs.yml')}]({linker.blob('configs/base_bs.yml')}).")
    body = f"# Settings\n\n{intro}\n\n::::{{container}} hb-filter\n\n{table(['Setting', 'Value in production', 'Meaning', 'Used by features', 'Chapter'], rows)}\n::::\n"
    return SitePage("reference/settings/index", body)


def issue_item(site: Site, issue: Issue) -> str:
    steps = ", ".join(link(site, "steps", step, site.linker.inline(site.stage_titles[step])) if step in site.stage_titles else inert(step) for step in issue.steps)
    lines = [f"- [#{issue.number}]({site.linker.issue(issue.number)}): {inert(public(issue.title))}" + ("<br>" if issue.short or steps else "")]
    if issue.short:
        lines.append(f"  {inert(public(issue.short))}" + ("<br>" if steps else ""))
    if steps:
        lines.append(f"  Steps: {steps}")
    return "\n".join(lines)


def problems_page(site: Site) -> SitePage:
    head = "# Known problems\n\n"
    if site.issues is None:
        return SitePage("reference/problems/index", head + "The list of known problems is not included in this build, because it is read from GitHub when "
                        "the site is published.\n")
    groups = {area or GENERAL: issues for area, issues in site.issues_by_area.items()}
    intro = (f"Open issues of the repository that a maintainer has assigned to a chapter with the label `area:<chapter>`. The texts are "
             f"shown as their authors wrote them. The issues are kept on [GitHub]({REPO_URL}/issues).\n\n")
    if not groups:
        return SitePage("reference/problems/index", head + intro + "No open issue carries an area label.\n")
    sections = [f"## {site.chapter_title(area) if area != GENERAL else GENERAL}\n\n" + "\n".join(issue_item(site, i) for i in groups[area])
                for area in sorted(groups, key=lambda a: (a == GENERAL, order_of(a)))]
    return SitePage("reference/problems/index", head + intro + "\n\n".join(sections) + "\n")


# -- all pages ---------------------------------------------------------------------------------------------------------

def record_pages(site: Site) -> Iterator[SitePage]:
    """Every page of the records, in a fixed order. A second address for one record is an error."""
    addresses = _Addresses()
    for feature in site.context.features:
        yield feature_page(site, feature, addresses.claim("features", feature["feature"]))
    yield feature_index(site)
    for stage in site.context.stages:
        yield stage_page(site, stage, addresses.claim("steps", stage["stage"]))
    yield stage_index(site)
    for dataset in site.context.datasets:
        yield data_page(site, dataset, addresses.claim("data", dataset["dataset"]))
    yield data_index(site)
    yield from decisions(site, addresses)
    for run in site.context.manifests:
        yield run_page(site, run, addresses.claim("runs", run["id"]))
    yield run_index(site)
    yield settings_page(site)
    yield problems_page(site)
    site.linker.report_unresolved()
