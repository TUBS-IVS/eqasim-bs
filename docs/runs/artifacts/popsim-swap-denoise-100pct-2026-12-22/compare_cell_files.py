"""Compare two CleanCensus 100 m cell files with the production file, for the ZGB-8 cells.

    python compare_cell_files.py PRODUCTION WITHOUT_DENOISING WITH_DENOISING OUT.csv
One row per column of the production file: presence in the other files, sums and summed absolute differences.
Exits 1 if the denoised file lacks a column of the production file.
"""
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

KEY, ARS = "GITTER_ID_100m", "RegionalSchl\u00fcssel_ARS"
KREISE = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
paths = dict(zip(("production", "plain", "denoised"), sys.argv[1:4]))
names = {k: pq.ParquetFile(p).schema_arrow.names for k, p in paths.items()}
region = pd.read_parquet(paths["production"], columns=[KEY, ARS])
region = region[region[ARS].astype(str).str.zfill(12).str[:5].isin(KREISE)][KEY]


def read(kind, columns):
    frame = pd.read_parquet(paths[kind], columns=[KEY] + columns).set_index(KEY)
    assert frame.index.is_unique, kind
    frame = frame.reindex(region)
    flags = frame.columns[frame.dtypes == bool]
    return frame.astype({c: float for c in flags})  # flags cannot be subtracted


rows, columns = [], [c for c in names["production"] if c != KEY]
for start in range(0, len(columns), 40):
    block = columns[start:start + 40]
    base = read("production", block)
    others = {k: read(k, [c for c in block if c in names[k]]) for k in ("plain", "denoised")}
    for column in block:
        row = {"column": column, "numeric": pd.api.types.is_numeric_dtype(base[column])}
        a = base[column]
        row["sum_production"] = a.sum() if row["numeric"] else np.nan
        for kind, frame in others.items():
            row[f"in_{kind}"] = column in frame
            if column in frame and row["numeric"] and pd.api.types.is_numeric_dtype(frame[column]):
                b = frame[column]
                row[f"sum_{kind}"] = b.sum()
                row[f"abs_difference_{kind}"] = (a.fillna(0) - b.fillna(0)).abs().sum()
                row[f"missing_differs_{kind}"] = int((a.isna() != b.isna()).sum())
            elif column in frame:
                row[f"abs_difference_{kind}"] = int((a.astype(str) != frame[column].astype(str)).sum())
        rows.append(row)
table = pd.DataFrame(rows)
table.to_csv(sys.argv[4], index=False)
print("cells", len(region), "| columns", {k: len(v) for k, v in names.items()})
for kind in ("plain", "denoised"):
    print(kind, "missing columns:", table.loc[~table[f"in_{kind}"], "column"].tolist())
    print(kind, "columns that differ by more than 1e-6 of their sum:",
          int((table[f"abs_difference_{kind}"] > 1e-6 * table.sum_production.abs().clip(lower=1)).sum()))
sys.exit(0 if table.in_denoised.all() else 1)
