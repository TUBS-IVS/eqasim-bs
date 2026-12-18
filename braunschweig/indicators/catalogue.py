"""The indicator catalogue: loading, validation, coverage check and the rendered views.

``catalogue.yml`` is the single source of every indicator (definition, unit, literature, model
link, assumptions), of the hypotheses of task MOB-06, of the crosswalk from the literature table
the project started from, of the simulation-output gaps, of the overarching SDG/IPCC frame and of
the delivery format (export contract) for the project knowledge graph. The Excel and Markdown files the
project partners read are rendered from it (``python -m braunschweig.indicators.catalogue``);
they are views and are never edited by hand.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

CATALOGUE_FILE = Path(__file__).with_name("catalogue.yml")

GROUPS = ("urban_structure", "travel_behaviour", "transport_system", "climate_impact")
STATUSES = (
    "computed",                   # computed by a stage of this package from every archive
    "pending_emission_factors",   # implemented; needs the HBEFA 5.1 tables (#688) to produce values
    "offline_possible",           # computable after the run from the archive, not implemented yet
    "needs_external_data",        # needs data the model does not hold (named in the entry)
    "not_in_phase_1",             # needs a further model (dispersion, health, accidents)
    "not_modellable",             # survey, finance or governance indicator; no model link
)
_REQUIRED = ("id", "group", "plan_task", "name_en", "name_de", "definition", "unit", "sources", "model")
_REQUIRED_MODEL = ("status", "method")
# How the model can produce a MOB-06 relation (see the comment above ``hypotheses`` in catalogue.yml).
MECHANISMS = ("input_inherited", "mechanistic", "emergent", "definitional")
_REQUIRED_CONFOUNDER = ("id", "name_de", "hypotheses", "statement", "model_treatment", "sources")
# Roles of the overarching frame: the Avoid-Shift-Improve framing of IPCC AR6 WGIII (chapter 5, section 5.1;
# chapter 10, section 10.1) plus outcome for the emission totals the three levers act on.
ASI_ROLES = ("avoid", "shift", "improve", "outcome")
_REQUIRED_FRAME = ("id", "applies_to", "asi_roles", "sdg_targets", "statement", "sources")
# What the present output holds of an export column: a long-table column, part of it, a value in
# the stage report only (not per row), or nothing.
CONTRACT_STATUSES = ("present", "partial", "dataset_level", "missing")
_REQUIRED_CONTRACT_COLUMN = ("column", "required", "content", "standard", "status")
# Every indicator carries one tier of the MS2.1 selection (ADR-0221, decisions of 2026-12-18); the tiers
# themselves are a top-level block of catalogue.yml, so their role and proposal anchor live beside the entries.
_REQUIRED_TIER = ("id", "name", "role", "proposal_anchor")


def load(path: Path = CATALOGUE_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        catalogue = yaml.safe_load(handle)
    validate_catalogue(catalogue)
    return catalogue


def validate_catalogue(catalogue: dict) -> None:
    """Raise ``ValueError`` naming every structural defect of the catalogue."""
    errors = []
    sources = set((catalogue.get("sources") or {}).keys())
    tier_errors, known_tiers = _tier_errors(catalogue.get("tiers"))
    errors += tier_errors
    used_tiers = set()
    seen = set()
    for entry in catalogue.get("indicators") or []:
        label = entry.get("id", "<no id>")
        errors += [f"{label}: missing {key}" for key in _REQUIRED if key not in entry]
        if label in seen:
            errors.append(f"{label}: duplicate id")
        seen.add(label)
        if entry.get("group") not in GROUPS:
            errors.append(f"{label}: group {entry.get('group')!r} not in {GROUPS}")
        model = entry.get("model") or {}
        errors += [f"{label}: model lacks {key}" for key in _REQUIRED_MODEL if key not in model]
        if model.get("status") not in STATUSES:
            errors.append(f"{label}: status {model.get('status')!r} not in {STATUSES}")
        errors += [f"{label}: unknown source {key!r}" for key in entry.get("sources") or [] if key not in sources]
        if "core" in entry:
            # The boolean core set of 2026-12-11 was replaced by the tiers on 2026-12-18 (ADR-0221).
            errors.append(f"{label}: key core is retired, use tier")
        if entry.get("tier") not in known_tiers:
            errors.append(f"{label}: tier {entry.get('tier')!r} not in {sorted(known_tiers)}")
        used_tiers.add(entry.get("tier"))
    errors += [f"tier {tier}: no indicator uses it" for tier in sorted(known_tiers - used_tiers)]
    indicator_ids = seen
    for hypothesis in catalogue.get("hypotheses") or []:
        for side in ("explanatory", "outcome"):
            reference = str(hypothesis.get(side, ""))
            if reference.partition(":")[0] not in indicator_ids:
                errors.append(f"hypothesis {hypothesis.get('id')}: {side} {reference!r} is no catalogue id")
        if hypothesis.get("expected_sign") not in ("+", "-"):
            errors.append(f"hypothesis {hypothesis.get('id')}: expected_sign must be + or -")
        errors += [f"hypothesis {hypothesis.get('id')}: unknown source {key!r}"
                   for key in hypothesis.get("sources") or [] if key not in sources]
        if hypothesis.get("mechanism") not in MECHANISMS:
            errors.append(f"hypothesis {hypothesis.get('id')}: mechanism {hypothesis.get('mechanism')!r} not in {MECHANISMS}")
        if not hypothesis.get("sources"):
            # MOB-06 asks for a literature basis per hypothesis; an unsourced one is an opinion.
            errors.append(f"hypothesis {hypothesis.get('id')}: no source")
    hypothesis_ids = {hypothesis.get("id") for hypothesis in catalogue.get("hypotheses") or []}
    for confounder in catalogue.get("confounders") or []:
        label = f"confounder {confounder.get('id', '<no id>')}"
        errors += [f"{label}: missing {key}" for key in _REQUIRED_CONFOUNDER if not confounder.get(key)]
        errors += [f"{label}: unknown hypothesis {key!r}" for key in confounder.get("hypotheses") or []
                   if key not in hypothesis_ids]
        errors += [f"{label}: unknown source {key!r}" for key in confounder.get("sources") or [] if key not in sources]
    for row in [*(catalogue.get("literature_crosswalk") or []), *(catalogue.get("framework_crosswalk") or [])]:
        target = row.get("maps_to")
        if target and target not in indicator_ids:
            errors.append(f"crosswalk {row.get('name')!r}: maps_to {target!r} is no catalogue id")
        if not target and not row.get("reason"):
            errors.append(f"crosswalk {row.get('name')!r}: neither maps_to nor reason")
        if row.get("source_key") and row["source_key"] not in sources:
            errors.append(f"crosswalk {row.get('name')!r}: unknown source {row['source_key']!r}")
    errors += _frame_errors(catalogue.get("overarching_frame") or [], indicator_ids, sources)
    errors += _contract_errors(catalogue.get("export_contract"), sources)
    if errors:
        raise ValueError("catalogue.yml is invalid:\n  " + "\n  ".join(errors))


def _tier_errors(tiers) -> tuple:
    """Defects of the ``tiers`` block and the set of valid tier ids.

    The block must be a non-empty list of mappings, each with every key of ``_REQUIRED_TIER`` and a
    unique, non-empty id. A row without an id is refused and never becomes a valid tier.
    """
    if not tiers:
        return ["tiers: no tiers defined"], set()
    if not isinstance(tiers, list) or not all(isinstance(tier, dict) for tier in tiers):
        return ["tiers: must be a list of mappings (id, name, role, proposal_anchor)"], set()
    errors = []
    known = set()
    for tier in tiers:
        identifier = tier.get("id")
        label = f"tier {identifier if identifier else '<no id>'}"
        errors += [f"{label}: missing {key}" for key in _REQUIRED_TIER if not tier.get(key)]
        if not identifier:
            continue
        if not isinstance(identifier, str):
            # Ids are sorted in messages and joined in the views: a number beside letters would
            # raise a TypeError there instead of a readable defect.
            errors.append(f"{label}: id must be a string, got {type(identifier).__name__}")
            continue
        if identifier in known:
            errors.append(f"{label}: duplicate id")
        known.add(identifier)
    return errors, known


def _frame_errors(rows: list, indicator_ids: set, sources: set) -> list:
    """Defects of the ``overarching_frame`` rows: each names a group or an indicator, known ASI roles and sources."""
    errors = []
    for row in rows:
        label = f"frame {row.get('id', '<no id>')}"
        errors += [f"{label}: missing {key}" for key in _REQUIRED_FRAME if not row.get(key)]
        if row.get("applies_to") not in set(GROUPS) | indicator_ids:
            errors.append(f"{label}: applies_to {row.get('applies_to')!r} is neither a group nor a catalogue id")
        errors += [f"{label}: role {role!r} not in {ASI_ROLES}" for role in row.get("asi_roles") or []
                   if role not in ASI_ROLES]
        errors += [f"{label}: unknown source {key!r}" for key in row.get("sources") or [] if key not in sources]
    return errors


def _contract_errors(contract, sources: set) -> list:
    """Defects of the ``export_contract`` block: a status note and complete column rows with a known status."""
    if contract is None:
        return []
    errors = [] if contract.get("status") else ["export_contract: missing status (delivery state)"]
    for row in contract.get("columns") or []:
        label = f"export column {row.get('column', '<no column>')!r}"
        errors += [f"{label}: missing {key}" for key in _REQUIRED_CONTRACT_COLUMN if not row.get(key)]
        if row.get("status") not in CONTRACT_STATUSES:
            errors.append(f"{label}: status {row.get('status')!r} not in {CONTRACT_STATUSES}")
        errors += [f"{label}: unknown source {key!r}" for key in row.get("sources") or [] if key not in sources]
    if not contract.get("columns"):
        errors.append("export_contract: no columns")
    return errors


def tier_ids(catalogue: dict) -> dict:
    """Indicator ids per tier of the MS2.1 selection (ADR-0221, decisions of 2026-12-18), in the order of ``tiers``."""
    by_tier = {tier["id"]: set() for tier in catalogue["tiers"]}
    for entry in catalogue["indicators"]:
        by_tier[entry["tier"]].add(entry["id"])
    return by_tier


def ids_with_status(catalogue: dict, status: str) -> set:
    return {entry["id"] for entry in catalogue["indicators"] if entry["model"]["status"] == status}


def check_coverage(catalogue: dict, produced: set, *, optional: set = frozenset(),
                   status: str = "computed") -> dict:
    """Raise when code and catalogue disagree; return the coverage summary for the report.

    Every id with ``status`` must be produced unless it is in ``optional`` (an input the archive
    may lack, logged by the caller); every produced id must be in the catalogue with that status.
    """
    expected = ids_with_status(catalogue, status)
    missing = sorted(expected - set(produced) - set(optional))
    unexpected = sorted(set(produced) - expected)
    if missing or unexpected:
        raise ValueError(f"catalogue and code disagree for status {status!r}: not produced {missing}, "
                         f"produced but not catalogued as {status!r} {unexpected}")
    by_status = {name: sorted(ids_with_status(catalogue, name)) for name in STATUSES}
    return {"produced": sorted(produced), "by_status": by_status}


# ---------------------------------------------------------------------------------------------
# Rendered views
# ---------------------------------------------------------------------------------------------

_STATUS_LABEL_DE = {
    "computed": "berechnet",
    "pending_emission_factors": "implementiert, wartet auf die HBEFA-5.1-Tabellen",
    "offline_possible": "nachträglich berechenbar (noch nicht implementiert)",
    "needs_external_data": "braucht externe Daten",
    "not_in_phase_1": "braucht weiteres Modell (nicht Phase I)",
    "not_modellable": "nicht modellierbar",
}


def _source_label(catalogue: dict, keys) -> str:
    return "; ".join(catalogue["sources"][key]["short"] for key in keys or [])


def indicator_rows(catalogue: dict) -> list:
    rows = []
    for entry in catalogue["indicators"]:
        model = entry["model"]
        rows.append({
            "ID": entry["id"],
            "Ebene": entry["tier"],
            "Aufgabe": entry["plan_task"],
            "Gruppe": entry["group"],
            "Name (DE)": entry["name_de"],
            "Name (EN)": entry["name_en"],
            "Definition": entry["definition"],
            "Einheit": entry["unit"],
            "Ausprägungen": entry.get("qualifiers", ""),
            "Raumebenen": ", ".join(entry.get("spatial_levels", [])),
            "Personengruppen": "ja" if entry.get("person_groups") else "nein",
            "EU-Pflichtindikator (VO 2026/1554)": entry.get("eu_umi", ""),
            "Quellen": _source_label(catalogue, entry["sources"]),
            "Modellstatus": _STATUS_LABEL_DE[model["status"]],
            "Rechenweg im Modell": model["method"],
            "Modell-Eingaben": ", ".join(model.get("inputs", [])),
            "Annahmen": " | ".join(entry.get("assumptions", [])),
            "Aussagegrenzen": entry.get("limitations", ""),
            "Begründung der Auswahl": entry.get("rationale", ""),
        })
    return rows


_CONTRACT_STATUS_LABEL_DE = {
    "present": "vorhanden (Spalte der Langtabelle)",
    "partial": "teilweise",
    "dataset_level": "nur im Stage-Bericht (nicht je Zeile)",
    "missing": "fehlt",
}


def _contract_frame(catalogue: dict, pd):
    """The export contract as a sheet; its first row repeats the delivery status so no reader misses it."""
    contract = catalogue.get("export_contract") or {"status": "", "columns": []}
    rows = [{"Spalte": "STATUS", "Pflicht": "", "Inhalt": contract["status"], "Motivierender Standard": "",
             "Stand im Modell-Output": "", "Anmerkung": "", "Quellen": ""}]
    rows += [{
        "Spalte": row["column"], "Pflicht": row["required"], "Inhalt": row["content"],
        "Motivierender Standard": row["standard"], "Stand im Modell-Output": _CONTRACT_STATUS_LABEL_DE[row["status"]],
        "Anmerkung": row.get("note", ""), "Quellen": _source_label(catalogue, row.get("sources")),
    } for row in contract["columns"]]
    return pd.DataFrame(rows)


def write_xlsx(catalogue: dict, path: Path) -> None:
    import pandas as pd

    sheets = {
        "Katalog": pd.DataFrame(indicator_rows(catalogue)),
        "Ebenen": pd.DataFrame([{
            "Ebene": tier["id"], "Name": tier["name"], "Rolle": tier["role"], "Bezug im Antrag": tier["proposal_anchor"],
            "Indikatoren": ", ".join(sorted(ids)),
        } for tier, ids in zip(catalogue["tiers"], tier_ids(catalogue).values())]),
        "Hypothesen (MOB-06)": pd.DataFrame([{
            "ID": h["id"], "Erklärend": h["explanatory"], "Wirkung auf": h["outcome"],
            "Erwartete Richtung": h["expected_sign"], "Wie das Modell sie erzeugt": h["mechanism"],
            "Begründung": h["statement"], "Quellen": _source_label(catalogue, h.get("sources")),
        } for h in catalogue.get("hypotheses", [])]),
        "Störgrößen (MOB-06)": pd.DataFrame([{
            "ID": c["id"], "Störgröße": c["name_de"], "Betrifft Hypothesen": ", ".join(c["hypotheses"]),
            "Befund": c["statement"], "Behandlung im Modell": c["model_treatment"],
            "Quellen": _source_label(catalogue, c.get("sources")),
        } for c in catalogue.get("confounders", [])]),
        "Literaturabgleich": pd.DataFrame([{
            "Quelle (Ausgangstabelle)": row["source"], "Indikator (Ausgangstabelle)": row["name"],
            "Katalog-ID": row.get("maps_to") or "", "Begründung / Anmerkung": row.get("reason", ""),
        } for row in catalogue.get("literature_crosswalk", [])]),
        "Abgleich Rahmenwerke": pd.DataFrame([{
            "Rahmenwerk": row["framework"], "Code": row["code"], "Indikator": row["name"],
            "Katalog-ID": row.get("maps_to") or "", "Begründung / Anmerkung": row.get("reason", ""),
            "Quelle": _source_label(catalogue, [row["source_key"]] if row.get("source_key") else []),
        } for row in catalogue.get("framework_crosswalk", [])]),
        "Rahmen SDG-IPCC": pd.DataFrame([{
            "ID": row["id"], "Gilt für": row["applies_to"], "Rolle (Avoid-Shift-Improve)": ", ".join(row["asi_roles"]),
            "SDG-Bezug": ", ".join(row["sdg_targets"]), "Aussage": row["statement"],
            "Quellen": _source_label(catalogue, row["sources"]),
        } for row in catalogue.get("overarching_frame", [])]),
        "Lieferformat (Export)": _contract_frame(catalogue, pd),
        "Output-Lücken": pd.DataFrame([{
            "ID": gap["id"], "Fehlt": gap["missing"], "Für Indikatoren": ", ".join(gap.get("indicators", [])),
            "Weg": gap["route"], "Simulation ändern?": gap["needs_simulation_change"],
            "Aufwand": gap["effort"],
        } for gap in catalogue.get("output_gaps", [])]),
        "Einstellungen": pd.DataFrame([{
            "Schlüssel": key, "Standardwert": "kein Standardwert" if value["default"] is None else str(value["default"]), "Begründung": value["reason"],
        } for key, value in catalogue.get("settings", {}).items()]),
        "Quellen": pd.DataFrame([{
            "Kürzel": key, "Kurz": value["short"], "Vollständige Angabe": value["reference"],
            "Link / DOI": value.get("url", ""), "Geprüft": value.get("checked", ""),
        } for key, value in catalogue["sources"].items()]),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name[:31], index=False)
            sheet = writer.sheets[name[:31]]
            sheet.freeze_panes = "B2"
            for column in sheet.columns:
                width = max(len(str(cell.value or "")) for cell in column)
                sheet.column_dimensions[column[0].column_letter].width = min(max(10, width * 0.9), 60)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Validate the indicator catalogue and render its views.")
    parser.add_argument("--xlsx", type=Path, help="write the Excel view to this path")
    args = parser.parse_args(argv)
    catalogue = load()
    counts = {status: len(ids_with_status(catalogue, status)) for status in STATUSES}
    tiers = {tier: len(ids) for tier, ids in tier_ids(catalogue).items()}
    print(f"catalogue valid: {len(catalogue['indicators'])} indicators {counts}; per tier {tiers}")
    if args.xlsx:
        write_xlsx(catalogue, args.xlsx)
        print(f"wrote {args.xlsx}")


if __name__ == "__main__":
    main()
