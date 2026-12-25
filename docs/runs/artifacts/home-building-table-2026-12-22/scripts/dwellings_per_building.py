"""Dwellings per building of the ten building types, the source of ``fill_types.DWELLINGS_PER_BUILDING``.

Usage (the replayed commit on PYTHONPATH):
    python dwellings_per_building.py --cells RUN_TODAY/cells.parquet --official-buildings TABLE.zip \\
        --official-dwellings TABLE.zip

The region is every 1 km square with a cell of a replay (``cells.parquet`` of ``replay.py``). The factor of a type is
the sum of its published dwellings divided by the sum of its published buildings in the official 1 km tables. An
unpublished number counts 0. A one- or two-family building has 1 or 2 dwellings by definition, and the constant is the
definition. The factor must agree with it within ``DEFINITION_TOLERANCE``, because the tables contain noise. For the
other types the constant is the factor, rounded to three digits. The script fails if a constant does not fit.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from braunschweig.popsim.cells import derive_1km_parent_id
from fill_types import CLASSES, DWELLINGS_PER_BUILDING, read_official

DEFINITION_TOLERANCE = 0.02


def factors(cell_ids, buildings_zip, dwellings_zip):
    """Published buildings, published dwellings and their ratio per building type."""
    squares = {derive_1km_parent_id(cell) for cell in cell_ids}
    table = pd.DataFrame({name: read_official(path, squares, grid="1km")[list(DWELLINGS_PER_BUILDING)].sum()
                          for name, path in (("buildings", buildings_zip), ("dwellings", dwellings_zip))})
    return table.assign(dwellings_per_building=table.dwellings / table.buildings, constant=DWELLINGS_PER_BUILDING)


def main():
    parser = argparse.ArgumentParser(description="Dwellings per building of the ten building types.")
    for name in ("--cells", "--official-buildings", "--official-dwellings"):
        parser.add_argument(name, required=True, type=Path)
    args = parser.parse_args()
    table = factors(pd.read_parquet(args.cells, columns=["ZENSUS100m"]).ZENSUS100m,
                    args.official_buildings, args.official_dwellings)
    print(table.to_string())
    fits = {kind: abs(row.dwellings_per_building / row.constant - 1) <= DEFINITION_TOLERANCE
            if kind in CLASSES["geb_efh_zfh"] else float(f"{row.dwellings_per_building:.3g}") == row.constant
            for kind, row in table.iterrows()}
    if not all(fits.values()):
        raise SystemExit(f"the constants of fill_types.py do not fit: {fits}")
    print("all constants of fill_types.py fit")


if __name__ == "__main__":
    main()
