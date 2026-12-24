#!/usr/bin/env python3
"""Displacement of every vehicle type, read from the KBA list SV 4.2 (ADR-0295).

The model adds vehicle types from two other lists of the KBA, which give their cars, rating and fuel but no displacement.
SV 4.2 lists the type codes of cars and buses that the KBA has assigned, with the largest displacement of each type.

Usage (writes the local table ``kba/derived/fleet_displacement.json``)::

    python scripts/build_fleet_displacement.py

Needs pypdfium2 and the PDF of 15 August 2025 in ``kba/raw``. Source and terms: docs/registry/data/fleet_displacement.yml.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba import fleet_tables as ft, vehicle_displacement
from scripts.build_fleet_emissions import verified_bytes, write_snapshot
from scripts.build_fleet_variant_power import sv42_lines

LOG = logging.getLogger("build_fleet_displacement")

#: KBA SV 4.2 of 15 August 2025, below ``braunschweig/kba``.
DOCUMENT = Path("raw") / "kba_sv42_20250815.pdf"

_DATE = r" [0-9]{4}-[0-9]{2}-[0-9]{2} "
#: Type code, maker and names, date of the code, class, body (some old types have none), fuel, rating and the other numbers.
_ROW = re.compile(rf"([0-9A-Z]{{4}}) ([0-9A-Z]{{3}}) .+?{_DATE}\S+(?: [A-Z]{{2}}| [0-9]{{4}})? [0-9]{{4}} ([0-9]+)((?: [0-9]+)*) *")
#: The number after an empty displacement is that of the axles, which is far smaller than any displacement.
_MOST_AXLES = 9


def displacements_of(lines: Iterable[str]) -> tuple[list[list], dict[str, int]]:
    """``[hsn, tsn, kW, cm3]`` of the types with a displacement, and how many types the list has with and without one."""
    types = {}
    for line in lines:
        if not re.search(_DATE, line):
            continue  # headers and explanations
        row = _ROW.fullmatch(line)
        if row is None or row[4] == "" or (row[1], row[2]) in types:
            raise ValueError(f"Unreadable or repeated type in KBA SV 4.2: {line!r}")
        types[row[1], row[2]] = int(row[3]), int(row[4].split()[0])
    rows = [[*code, power_kw, number] for code, (power_kw, number) in sorted(types.items()) if number > _MOST_AXLES]
    return rows, {"types": len(types), "types_without_displacement": len(types) - len(rows)}


def build(document: Path, output: Path) -> dict[str, int]:
    """Check the edition of the PDF and write the table; returns the counts."""
    verified_bytes(document, vehicle_displacement.SOURCE)
    rows, counts = displacements_of(sv42_lines(document))
    if counts != vehicle_displacement.EXPECTED_COUNTS:
        raise ValueError(f"Unexpected number of types in KBA SV 4.2: {counts}")
    write_snapshot(dict(schema_version=vehicle_displacement.SCHEMA_VERSION, source=vehicle_displacement.SOURCE, counts=counts,
                        rows=rows), output)
    vehicle_displacement.read(output)
    return counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data" / "data")
    parser.add_argument("--sv42", type=Path, default=None,
                        help=f"KBA SV 4.2 (default: <data-path>/braunschweig/kba/{DOCUMENT.as_posix()})")
    parser.add_argument("--output", type=Path, default=None,
                        help=f"default: <data-path>/braunschweig/kba/derived/{vehicle_displacement.TABLE}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    derived = args.data_path / ft.KBA_SUBDIR
    output = args.output or derived / vehicle_displacement.TABLE
    LOG.info("wrote %s: %s", output, build(args.sv42 or derived.parent / DOCUMENT, output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
