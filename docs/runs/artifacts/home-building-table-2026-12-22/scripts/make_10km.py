"""Write the 10 km input table that CleanCensus needs to harmonize the buildings by type.

Same path as ``cleancensus.z22.run_merge_z22`` for ``level="10km"``, without the download:
the z22 table, then the Destatis supplement joined on the grid id, supplement columns that
z22 already provides dropped. Only the ZIP with the buildings by type is needed; CleanCensus
warns about every other ZIP it does not find.

Usage: make_10km.py Z22_10KM_DIR DESTATIS_DIR CELLS_1KM OUT_10KM
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from cleancensus.destatis_csv import merge_destatis_tables
from cleancensus.logsetup import setup_logging
from cleancensus.z22 import build_merged_table

LEVEL = "10km"
KEY = "GITTER_ID_10km"
# National totals of the official table (CleanCensus: header of cleancensus/z22.py).
EXPECTED_TOTALS = {
    "Insgesamt_Gebaeude_Geb_Gebaeudetyp_Groesse_10km-Gitter": 19_957_289,
    "FreiEFH_Geb_Gebaeudetyp_Groesse_10km-Gitter": 8_665_451,
    "MFH_13undmehrWohnungen_Geb_Gebaeudetyp_Groesse_10km-Gitter": 237_542,
}


def build(z22_dir: Path, destatis_dir: Path) -> pd.DataFrame:
    table = build_merged_table(LEVEL, z22_dir)
    supplement = merge_destatis_tables(LEVEL, destatis_dir)
    if supplement is None:
        raise SystemExit(f"no Destatis ZIP found in {destatis_dir}")
    overlap = [c for c in supplement.columns if c != KEY and c in table.columns]
    return table.merge(supplement.drop(columns=overlap), on=KEY, how="left")


def check(table: pd.DataFrame, cells_1km: Path) -> None:
    if table[KEY].duplicated().any() or table.columns.duplicated().any():
        raise SystemExit("duplicate grid ids or column names in the 10 km table")
    for column, expected in EXPECTED_TOTALS.items():
        total = table[column].sum()
        print(f"{column}: {total:,.0f} (expected {expected:,})")
        if total != expected:
            raise SystemExit(f"{column}: {total} instead of {expected}")
    needed = pd.read_parquet(cells_1km, columns=[KEY])[KEY].astype(str).str.strip().unique()
    missing = set(needed) - set(table[KEY])
    print(f"10 km squares named by the 1 km file: {len(needed):,}, not in the table: {len(missing):,}")
    if missing:
        raise SystemExit("the 1 km file names 10 km squares that the table does not have")


def main() -> None:
    z22_dir, destatis_dir, cells_1km, out = map(Path, sys.argv[1:])
    setup_logging("INFO")
    table = build(z22_dir, destatis_dir)
    check(table, cells_1km)
    pq.write_table(pa.Table.from_pandas(table), out)
    print(f"wrote {out.name}: {len(table):,} rows, {table.shape[1]} columns")


if __name__ == "__main__":     # merge_destatis_tables may start worker processes
    main()
