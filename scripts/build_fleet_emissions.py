"""Build the local B29 evidence lookup from the reviewed KBA PDF editions."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba import vehicle_emissions

_COLUMN_HEADER = re.compile(
    r"\AHSN Fahrzeughersteller TSN Handelsname *\nKraftstoff *\ncode *\nLeistung *\nkW *\n"
    r"Emissionscode *\n *1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 *\nFahrzeugklasse *\n"
)
_TABLE_TITLE = (
    "Verzeichnis des KBA, Schadstoff-Typprüfwerte - Klasse M1 - SV 2.2.1, "
    "Stand: 15. September 2026"
)
_MEASUREMENT = r"[+-]?[0-9]+(?:[.,][0-9]+)?"
_ROW = re.compile(
    r"([0-9]{4}) +.+? +([A-Z0-9]{3}) +(?:M1G?|0?1)(?: +.*?)? +([0-9]{4}) +([0-9]{1,4})"
    # A decimal first measurement can follow kW immediately if the code is blank.
    rf"(?: +([A-Z0-9]{{4,6}})(?: +{_MEASUREMENT})*| +[+-]?[0-9]+[.,][0-9]+(?: +{_MEASUREMENT})*)? *"
)


def verified_bytes(path: Path, provenance: Mapping[str, str]) -> bytes:
    """Content of a KBA document, if it is the edition with the recorded hash."""
    data = path.read_bytes()
    if sha256(data).hexdigest() != provenance["sha256"]:
        raise ValueError(f"{path}: unexpected SHA-256 for KBA {provenance['edition']}")
    return data


def _table_pages(source: bytes) -> Iterator[str]:
    import pypdfium2 as pdf

    with pdf.PdfDocument(source) as document:
        if len(document) != 2000:
            raise ValueError("Invalid KBA SV 2.2.1 layout: expected 2000 PDF pages")
        # Pages 18–1999 contain the table. The last page is the imprint.
        for index in range(17, len(document) - 1):
            page = document[index]
            try:
                yield page.get_textpage().get_text_range()
            finally:
                page.close()


def parse_pages(pages: Iterable[str]) -> tuple[vehicle_emissions.Lookup, dict[str, int]]:
    """Read the SV 2.2.1 table while discarding measured emissions and repeats."""
    keys: dict[tuple[str, str, int], dict[str, set[str]]] = {}
    source_rows = rows_without_code = 0
    for number, page in enumerate(pages, start=1):
        # PDFium emits U+FFFE for an unmatched glyph. Normalize line endings for
        # matching the multiline column header.
        page = "\n".join(page.replace("\ufffe", "").splitlines())
        _, title, body = page.partition(f"{_TABLE_TITLE} {number}\n")
        if not title or not _COLUMN_HEADER.match(page):
            raise ValueError(f"Invalid KBA SV 2.2.1 header on PDF page {number + 17}")
        for line in body.splitlines():
            if not line.strip():
                continue
            row = _ROW.fullmatch(line)
            if row is None:
                raise ValueError(f"Invalid KBA SV 2.2.1 row on PDF page {number + 17}: {line!r}")
            hsn, tsn, fuel, power, code = row.groups()
            kw = int(power)
            if kw == 0:
                raise ValueError(f"Invalid KBA SV 2.2.1 row on PDF page {number + 17}: zero kW")
            codes = keys.setdefault((hsn, tsn, kw), {}).setdefault(fuel, set())
            source_rows += 1
            if code is None:
                rows_without_code += 1
            else:
                codes.add(code)
    lookup = {
        key: {fuel: tuple(sorted(codes)) for fuel, codes in fuels.items()}
        for key, fuels in keys.items()
    }
    counts = {
        "source_rows": source_rows,
        "rows_without_code": rows_without_code,
        "unmatched_rows": 0,
        **vehicle_emissions.lookup_counts(lookup),
    }
    return lookup, counts


def write_snapshot(snapshot: Mapping, output: Path) -> None:
    """Write a JSON table in one step, so that an interrupted build leaves the old one."""
    payload = json.dumps(snapshot, separators=(",", ":"), sort_keys=True) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=output.parent, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(payload.encode("utf-8"))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def build(sv221: Path, sv1: Path, output: Path) -> dict[str, int]:
    """Check both source hashes and write a deterministic, versioned lookup."""
    source = verified_bytes(sv221, vehicle_emissions.SOURCES["sv221"])
    verified_bytes(sv1, vehicle_emissions.SOURCES["sv1"])
    lookup, counts = parse_pages(_table_pages(source))
    if counts != vehicle_emissions.EXPECTED_COUNTS:
        raise ValueError(f"Unexpected KBA SV 2.2.1 extraction counts: {counts}")

    write_snapshot({
        "schema_version": vehicle_emissions.SCHEMA_VERSION,
        "sources": vehicle_emissions.SOURCES,
        "stages": vehicle_emissions.stage_metadata(),
        "counts": counts,
        "rows": [
            [hsn, tsn, kw, fuel, codes]
            for (hsn, tsn, kw), fuels in sorted(lookup.items())
            for fuel, codes in sorted(fuels.items())
        ],
    }, output)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sv221", type=Path, required=True, help="KBA SV 2.2.1 PDF, 15 September 2026")
    parser.add_argument("--sv1", type=Path, required=True, help="KBA SV 1 PDF, March 2025")
    parser.add_argument("--output", type=Path, required=True, help="Destination for fleet_emissions.json")
    args = parser.parse_args()
    counts = build(args.sv221, args.sv1, args.output)
    digest = sha256(args.output.read_bytes()).hexdigest()
    print(f"{args.output}: {json.dumps(counts, sort_keys=True)}; SHA-256 {digest}")


if __name__ == "__main__":
    main()
