"""Read the displacement per vehicle type from the snapshot of the KBA list SV 4.2 (ADR-0295)."""

from __future__ import annotations

import json
from pathlib import Path

TABLE = "fleet_displacement.json"
SCHEMA_VERSION = 1
SOURCE = {
    "publisher": "Kraftfahrt-Bundesamt, Flensburg",
    "edition": "SV 4.2, 15 August 2025",
    "url": "https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf",
    "sha256": "cebc672913b49944535a6ac6b35b6aa28b658259abd8ecd21959d32042684b27",
}
#: All types of the list, and those with an empty field: the electric cars and a few others.
EXPECTED_COUNTS = {"types": 37_382, "types_without_displacement": 824}


def read(path: str | Path) -> dict[tuple[str, str, int], int]:
    """Largest displacement in cm3 by HSN, TSN and kW; a type without one is missing.

    A file of another schema or edition, or with unusable rows, raises ``ValueError``.
    """
    path = Path(path)
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        about = {name: snapshot.pop(name) for name in ("schema_version", "source", "counts")}
        rows = snapshot["rows"]
        displacements = {(hsn, tsn, power_kw): displacement_ccm for hsn, tsn, power_kw, displacement_ccm in rows}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"{path}: no snapshot of scripts/build_fleet_displacement.py") from exc
    if about != {"schema_version": SCHEMA_VERSION, "source": SOURCE, "counts": EXPECTED_COUNTS}:
        raise ValueError(f"{path}: not the reviewed snapshot of KBA {SOURCE['edition']}, run scripts/build_fleet_displacement.py")
    if (len(displacements) != len(rows) or len(rows) != EXPECTED_COUNTS["types"] - EXPECTED_COUNTS["types_without_displacement"]
            or not all(type(displacement_ccm) is int and displacement_ccm > 0 for displacement_ccm in displacements.values())):
        raise ValueError(f"{path}: repeated, missing or unusable rows of KBA {SOURCE['edition']}")
    return displacements
