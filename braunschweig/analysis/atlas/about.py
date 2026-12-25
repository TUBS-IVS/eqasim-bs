"""Data of the outward page "About the model" (German and English).

The method and what the model contains and lacks are texts (``text/strings.yml``). The data sources are read from
the Data Registry (``docs/registry/data/<id>.yml``: title, provider, vintage, licence) for the explicit list of
``views.yml about.data_sources``; a missing record stops the build. The validation state counts the comparisons of
the modeller pages per role (computed from their data, so the count cannot drift from what they show) and names no
reference value. The provenance block repeats the run identity of the data package.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import yaml

LOGGER = logging.getLogger(__name__)

REGISTRY_DIR = Path("docs") / "registry" / "data"
#: Longest vintage or licence text shown; a registry field is cut at its first sentence or clause and at this length
#: (the full text stays in the registry record, which the page names).
MAX_FIELD_CHARACTERS = 110
ROLES = ("model", "fit", "partial", "independent")


def _text(value) -> str | None:
    """A registry field as one line (multi-line YAML folded), or None when empty."""
    if value is None:
        return None
    line = " ".join(str(value).split())
    return line or None


def _short(value: str | None) -> str | None:
    """The first sentence or clause of a registry field, at most MAX_FIELD_CHARACTERS long ("..." when cut)."""
    if value is None:
        return None
    cut = min([i for i in (value.find(". "), value.find("; ")) if i > 0] or [len(value)])
    short = value[:cut].rstrip(".")
    if len(short) > MAX_FIELD_CHARACTERS:
        short = short[:MAX_FIELD_CHARACTERS].rsplit(" ", 1)[0]
    return short + ("\u2026" if len(short) < len(value.rstrip(".")) else "")


def data_sources(repo_root: Path, dataset_ids: list) -> list:
    rows = []
    for dataset_id in dataset_ids:
        path = Path(repo_root) / REGISTRY_DIR / f"{dataset_id}.yml"
        if not path.is_file():
            raise FileNotFoundError(f"Data Registry record {path} not found (views.yml about.data_sources)")
        with open(path, encoding="utf-8") as handle:
            record = yaml.safe_load(handle)
        rows.append({"id": dataset_id, "title": _text(record.get("title")), "provider": _text(record.get("provider")),
                     "vintage": _short(_text(record.get("vintage"))),
                     "licence": _short(_text((record.get("licensing") or {}).get("license")))})
    return rows


def validation_state(compare_page: dict, counts_page: dict) -> dict:
    """Comparisons per role on the modeller pages: those of the comparisons page, the BASt count comparison
    (independent: no stage reads the counts, its rule was pre-registered in its run manifest) and the cordon
    in-commuters against the BA commuter counts (fit: the agents are generated to them)."""
    counts = {role: int(compare_page["roles"].get(role, 0)) for role in ROLES}
    counts["independent"] += 1 if counts_page["n"] else 0
    counts["fit"] += 1 if (counts_page.get("cordon") or {}).get("origins") else 0
    # "comparisons" are those with reference data; model-only figures are listed beside them, not counted
    return {"by_role": counts, "total": sum(v for role, v in counts.items() if role != "model")}


def about_page(views, repo_root: Path, compare_page: dict, counts_page: dict, region_page: dict, provenance: dict) -> tuple:
    sources = data_sources(repo_root, views["about"]["data_sources"])
    state = validation_state(compare_page, counts_page)
    LOGGER.info("[atlas] about: %d data sources, %d comparisons on the modeller pages %s", len(sources),
                state["total"], state["by_role"])
    page = {"id": "about", "register": "outward", "sources": sources, "validation": state,
            "residents_excluded": region_page.get("residents_excluded", 0),
            "provenance": {"run_id": provenance["run_id"], "simulation_commits": provenance["simulation_commits"],
                           "indicator_manifest": provenance["indicator_manifest"],
                           "builder_commit": provenance["builder_commit"], "built": provenance["built"]}}
    table = pd.DataFrame(sources, columns=["id", "title", "provider", "vintage", "licence"])
    return page, table
