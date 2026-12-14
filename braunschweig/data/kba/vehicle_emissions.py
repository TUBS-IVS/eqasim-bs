"""Read the edition-locked B29 KBA fuel and emission-code snapshot."""

from __future__ import annotations

import json
import re
from pathlib import Path

TABLE = "fleet_emissions.json"
SCHEMA_VERSION = 1
SOURCES = {
    "sv221": {
        "publisher": "Kraftfahrt-Bundesamt, Flensburg",
        "edition": "SV 2.2.1, 15 September 2026",
        "url": "https://www.kba.de/SharedDocs/Downloads/DE/SV/sv221_m1_schad_pdf.pdf?__blob=publicationFile",
        "sha256": "78de1cdd11265e2d7ea475a72ce15aa40b83cc559bec0e55c91d5bb320ee89f4",
    },
    "sv1": {
        "publisher": "Kraftfahrt-Bundesamt, Flensburg",
        "edition": "SV 1, March 2025",
        "url": "https://www.kba.de/SharedDocs/Downloads/DE/Statistik/SV/sv1_2025_03_pdf.pdf?__blob=publicationFile",
        "sha256": "38927f1ca4b94a9c70ebac4447a99d7f1c61c22a5efb619c60be8b652702e843",
    },
}
EXPECTED_COUNTS = {
    "source_rows": 85_080,
    "rows_without_code": 48,
    "unmatched_rows": 0,
    "distinct_coded_combinations": 35_679,
    "coded_type_pairs": 20_739,
    "technical_keys": 20_762,
}

# KBA SV 1 (March 2025), pp. 52, 88–90. Years are the inclusive calendar
# years of ordinary first-registration cutoffs ("Erstzulassungsfähig bis").
# A cutoff does not establish when any particular variant first used a code.
STAGES: dict[str, tuple[str, int | None]] = {
    # Directive 98/69/EC, Annex I, lines A and B. The table covers the
    # heavier M vehicles under N1 classes I–III as well as ordinary M.
    # https://unece.org/fileadmin/DAM/trans/doc/2002/wp29grpe/TRANS-WP29-GRPE-44-inf06e.pdf#page=19
    "0444": ("euro3", 2005),
    "0445": ("euro3", 2005),
    "0446": ("euro3", 2005),
    "0447": ("euro3", 2006),
    "0448": ("euro3", 2006),
    "0449": ("euro3", 2006),
    "0450": ("euro3", 2006),
    "0451": ("euro3", 2006),
    "0452": ("euro3", 2006),
    "0453": ("euro3", 2005),
    "0454": ("euro3", 2005),
    "0455": ("euro3", 2005),
    "0456": ("euro3", 2006),
    "0457": ("euro3", 2006),
    "0458": ("euro3", 2006),
    "0459": ("euro3", 2006),
    "0460": ("euro3", 2006),
    "0461": ("euro3", 2006),
    "0462": ("euro4", 2010),
    "0463": ("euro4", 2010),
    "0464": ("euro4", 2010),
    "0465": ("euro4", 2010),
    "0466": ("euro4", 2010),
    "0467": ("euro4", 2010),
    "0468": ("euro4", 2010),
    "0469": ("euro4", 2010),
    "0470": ("euro4", 2010),
    # Regulation (EC) No 692/2008, Annex I, Appendix 6, Table 1, M / N1 class I.
    # https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02008R0692-20190901
    "35A0": ("euro5", 2012),
    "35F0": ("euro5", 2013),
    "35J0": ("euro5", 2015),
    "36N0": ("euro6ab", 2012),
    "36Q0": ("euro6ab", 2013),
    "36T0": ("euro6ab", 2015),
    "36W0": ("euro6ab", 2018),
    "36ZA": ("euro6c", 2018),
    "36ZD": ("euro6c", 2018),
    "36ZG": ("euro6dtemp", 2018),
    "36ZJ": ("euro6d", 2018),
    # Regulation (EU) 2017/1151, Annex I, Appendix 6, Table 1, M / N1 class I.
    # https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02017R1151-20200125
    "36AA": ("euro6c", 2018),
    "36AD": ("euro6c", 2019),
    "36AG": ("euro6dtemp", 2019),
    "36AJ": ("euro6d", 2019),
    "36AM": ("euro6d", 2020),
    "36BA": ("euro6ab", 2018),
    "36BG": ("euro6dtemp", 2019),
    "36CG": ("euro6dtemp", 2019),
    "36DG": ("euro6dtemp", 2020),
    # Regulation (EU) 2023/443, Annex I, amendments to Appendix 6: AP and the 6e family.
    # https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32023R0443
    "36AP": ("euro6d", 2024),
    "36EA": ("euro6e", 2025),
    "36EB": ("euro6e", 2027),  # Euro 6e-bis
    "36EC": ("euro6e", None),  # Euro 6e-bis-FCM
}

Lookup = dict[tuple[str, str, int], dict[str, tuple[str, ...]]]
_HSN_OR_FUEL = re.compile(r"[0-9]{4}")
_TSN = re.compile(r"[A-Z0-9]{3}")
_CODE = re.compile(r"[A-Z0-9]{4,6}")


def stage_metadata() -> dict[str, list[str | int | None]]:
    return {code: list(stage) for code, stage in STAGES.items()}


def lookup_counts(lookup: Lookup) -> dict[str, int]:
    coded_pairs = {(hsn, tsn) for (hsn, tsn, _), fuels in lookup.items() if any(fuels.values())}
    return {
        "distinct_coded_combinations": sum(
            len(codes) for fuels in lookup.values() for codes in fuels.values()
        ),
        "coded_type_pairs": len(coded_pairs),
        "technical_keys": len(lookup),
    }


def read(path: str | Path) -> Lookup:
    """Return raw fuel and distinct code evidence keyed by HSN, TSN and kW.

    A fuel with no published code has an empty tuple. Unknown and exceptional
    raw codes are retained and have no corresponding entry in STAGES.
    """
    path = Path(path)
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: invalid KBA snapshot JSON") from exc
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{path}: unsupported KBA snapshot schema")
    if snapshot.get("sources") != SOURCES:
        raise ValueError(f"{path}: unexpected KBA snapshot source provenance")
    if snapshot.get("stages") != stage_metadata():
        raise ValueError(f"{path}: stale KBA snapshot emission-stage map")
    if snapshot.get("counts") != EXPECTED_COUNTS:
        raise ValueError(f"{path}: unexpected KBA extraction counts")

    rows = snapshot.get("rows")
    if not isinstance(rows, list):
        raise ValueError(f"{path}: missing KBA snapshot rows")
    lookup: Lookup = {}
    for number, row in enumerate(rows, start=1):
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError(f"{path}: invalid KBA snapshot row {number}")
        hsn, tsn, kw, fuel, codes = row
        if (not isinstance(hsn, str) or not _HSN_OR_FUEL.fullmatch(hsn)
                or not isinstance(tsn, str) or not _TSN.fullmatch(tsn)
                or type(kw) is not int or not 1 <= kw <= 9999
                or not isinstance(fuel, str) or not _HSN_OR_FUEL.fullmatch(fuel)
                or not isinstance(codes, list)
                or any(not isinstance(code, str) or not _CODE.fullmatch(code) for code in codes)
                or codes != sorted(set(codes))):
            raise ValueError(f"{path}: invalid KBA snapshot row {number}")
        fuels = lookup.setdefault((hsn, tsn, kw), {})
        if fuel in fuels:
            raise ValueError(f"{path}: duplicate KBA snapshot key at row {number}")
        fuels[fuel] = tuple(codes)

    if any(EXPECTED_COUNTS[key] != count for key, count in lookup_counts(lookup).items()):
        raise ValueError(f"{path}: KBA snapshot rows disagree with extraction counts")
    return lookup
