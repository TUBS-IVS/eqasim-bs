"""Read the year and the displacement per type code from the snapshot of the KBA list SV 4.2 (ADR-0295)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple, Optional

TABLE = "fleet_type_codes.json"
SCHEMA_VERSION = 1
SOURCE = {
    "publisher": "Kraftfahrt-Bundesamt, Flensburg",
    "edition": "SV 4.2, 15 August 2025",
    "url": "https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf",
    "sha256": "cebc672913b49944535a6ac6b35b6aa28b658259abd8ecd21959d32042684b27",
}
#: Year of the edition. A registered type whose code the list lacks got it later in this year.
EDITION_YEAR = 2025
#: All types of the list, and those with an empty displacement: the electric cars and a few others.
EXPECTED_COUNTS = {"types": 37_382, "types_without_displacement": 824}


class TypeCode(NamedTuple):
    #: Year in which the KBA assigned the code.
    year: int
    #: Largest displacement of the type in cm3, ``None`` where the list has none.
    displacement_ccm: Optional[int]


def read(path: str | Path) -> dict[tuple[str, str], TypeCode]:
    """Year and displacement by HSN and TSN; a file of another schema or edition, or with unusable rows, raises ``ValueError``."""
    path = Path(path)
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        about = {name: snapshot.pop(name) for name in ("schema_version", "source", "counts")}
        rows = snapshot["rows"]
        types = {(hsn, tsn): TypeCode(year, displacement_ccm) for hsn, tsn, year, displacement_ccm in rows}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"{path}: no snapshot of scripts/build_fleet_type_codes.py") from exc
    if about != {"schema_version": SCHEMA_VERSION, "source": SOURCE, "counts": EXPECTED_COUNTS}:
        raise ValueError(f"{path}: not the reviewed snapshot of KBA {SOURCE['edition']}, run scripts/build_fleet_type_codes.py")
    displacements = [known.displacement_ccm for known in types.values() if known.displacement_ccm is not None]
    if (not len(types) == len(rows) == EXPECTED_COUNTS["types"]
            or len(displacements) != EXPECTED_COUNTS["types"] - EXPECTED_COUNTS["types_without_displacement"]
            or not all(type(displacement_ccm) is int and displacement_ccm > 0 for displacement_ccm in displacements)
            or not all(type(known.year) is int and 0 < known.year <= EDITION_YEAR for known in types.values())):
        raise ValueError(f"{path}: repeated, missing or unusable rows of KBA {SOURCE['edition']}")
    return types
