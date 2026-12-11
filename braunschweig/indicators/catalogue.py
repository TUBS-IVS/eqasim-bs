"""The indicator catalogue: loading, validation, coverage check and the rendered views.

``catalogue.yml`` is the single source of every indicator (definition, unit, literature, model
link, assumptions), of the hypotheses of task MOB-06, of the crosswalk from the literature table
the project started from, and of the simulation-output gaps. The Excel and Markdown files the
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


def load(path: Path = CATALOGUE_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        catalogue = yaml.safe_load(handle)
    validate_catalogue(catalogue)
    return catalogue


def validate_catalogue(catalogue: dict) -> None:
    """Raise ``ValueError`` naming every structural defect of the catalogue."""
    errors = []
    sources = set((catalogue.get("sources") or {}).keys())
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
    if errors:
        raise ValueError("catalogue.yml is invalid:\n  " + "\n  ".join(errors))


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


def write_xlsx(catalogue: dict, path: Path) -> None:
    import pandas as pd

    sheets = {
        "Katalog": pd.DataFrame(indicator_rows(catalogue)),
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
        } for row in catalogue.get("framework_crosswalk", [])]),
        "Output-Lücken": pd.DataFrame([{
            "ID": gap["id"], "Fehlt": gap["missing"], "Für Indikatoren": ", ".join(gap.get("indicators", [])),
            "Weg": gap["route"], "Simulation ändern?": gap["needs_simulation_change"],
            "Aufwand": gap["effort"],
        } for gap in catalogue.get("output_gaps", [])]),
        "Einstellungen": pd.DataFrame([{
            "Schlüssel": key, "Standardwert": str(value["default"]), "Begründung": value["reason"],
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
    print(f"catalogue valid: {len(catalogue['indicators'])} indicators {counts}")
    if args.xlsx:
        write_xlsx(catalogue, args.xlsx)
        print(f"wrote {args.xlsx}")


if __name__ == "__main__":
    main()
