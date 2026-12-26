"""Compare the columns the model reads from two CleanCensus cell files, 100 m and 1 km.

Usage: python compare_cell_files.py COLUMNS.json PREVIOUS_100M NEW_100M PREVIOUS_1KM NEW_1KM OUT.csv

COLUMNS.json holds {"100m": [...], "1km": [...]}: the cleaned names that ``census_cell_columns`` and
``minor_child_square_columns`` of scripts/verify_braunschweig_inputs.py return for the production config.
OUT.csv has one row per column and area (the eight Kreise of the model region, Germany): both sums, half the sum of
the absolute differences per cell (what moves between cells or appears) and the number of cells that change by more
than 0.01. The 1 km rows cover Germany only, since the 1 km file has no municipal key. cells_without_household.csv in the
same folder counts the 100 m cells with residents and no household. Exits with 1 when a column is missing or the rows differ.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

REGION = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
HOUSEHOLDS = "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m_Gitter_adj"


def clean(name):  # like braunschweig.popsim.prepared_cells.clean_col_name
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss"), (" ", ""), (".", ""), (",", ""), ("-", "_")):
        name = name.replace(a, b)
    return name


def column(path, name):
    return pq.read_table(path, columns=[name]).column(0).to_pandas()


wanted = json.load(open(sys.argv[1], encoding="utf-8"))
rows, missing, empty = [], [], []
for level, old, new in (("100m", *sys.argv[2:4]), ("1km", *sys.argv[4:6])):
    names = [{clean(n): n for n in pq.ParquetFile(path).schema_arrow.names} for path in (old, new)]
    missing += [(level, c, "previous" if c not in names[0] else "new") for c in wanted[level]
                if c not in names[0] or c not in names[1]]
    key = f"GITTER_ID_{level}"
    if not column(old, names[0][key]).equals(column(new, names[1][key])):
        raise SystemExit(f"{level}: the rows of the two files differ")
    areas = {"Germany": slice(None)}
    if level == "100m":
        kreis = column(new, names[1]["RegionalSchlussel_ARS"]).astype(str).str[:5]
        areas = {"region": kreis.isin(REGION).to_numpy(), **areas}
        print("cells in the region:", int(areas["region"].sum()))
        people = column(new, names[1]["POP_TOTAL_100m_adj"]).fillna(0).to_numpy(float)
        for label, path, own in (("previous", old, names[0]), ("new", new, names[1])):
            households = column(path, own[HOUSEHOLDS]).fillna(0).to_numpy(float)
            for area, where in areas.items():
                h, p = households[where], people[where]
                small, large = (h <= 0) & (p > 0) & (p < 20), (h <= 0) & (p >= 20)
                for size, cells in (("below 20", small), ("20 and more", large)):
                    empty.append((label, area, size, int(cells.sum()), round(p[cells].sum())))
                print(f"{label:8s} {area:8s} cells with residents and no household: below 20 residents {small.sum():,} "
                      f"with {p[small].sum():,.0f} persons, from 20 on {large.sum():,} with {p[large].sum():,.0f} persons")
    for name in wanted[level]:
        if name not in names[0] or name not in names[1]:
            continue
        a, b = column(old, names[0][name]), column(new, names[1][name])
        if not pd.api.types.is_numeric_dtype(a) or not pd.api.types.is_numeric_dtype(b):
            different = int((a.astype(str) != b.astype(str)).sum())
            rows.append((level, "Germany", name, "", "", "", different))
            continue
        a, b = a.fillna(0).to_numpy(float), b.fillna(0).to_numpy(float)
        for area, where in areas.items():
            x, y = a[where], b[where]
            rows.append((level, area, name, round(x.sum(), 2), round(y.sum(), 2), round(np.abs(x - y).sum() / 2, 2),
                         int((np.abs(x - y) > 0.01).sum())))
table = pd.DataFrame(rows, columns=["level", "area", "column", "sum_previous", "sum_new", "moved", "cells_changed"])
table.to_csv(sys.argv[6], index=False)
pd.DataFrame(empty, columns=["file", "area", "residents", "cells", "persons"]).to_csv(
    Path(sys.argv[6]).with_name("cells_without_household.csv"), index=False)
changed = table[pd.to_numeric(table.cells_changed) > 0]
print("columns compared:", table.groupby(["level", "area"]).size().to_dict(), "| changed:",
      changed.groupby(["level", "area"]).size().to_dict(), "| missing:", missing)
changed = changed[changed.sum_new != ""].assign(topic=lambda t: t.column.str.replace(r"^[MF]_AGE_\d+$", "ages by sex", regex=True)
                                                .str.replace(r"^.*?_((?:Groesse_des_privaten|Tenure|Wohnung_Gebaeudetyp|Geb_Gebaeudetyp|Leerstand|Flaeche_der_Wohnung).*)$", r"\1", regex=True))
print(changed.groupby(["level", "area", "topic"])[["sum_previous", "sum_new", "moved"]].sum().round(0).to_string())
sys.exit(1 if missing else 0)
