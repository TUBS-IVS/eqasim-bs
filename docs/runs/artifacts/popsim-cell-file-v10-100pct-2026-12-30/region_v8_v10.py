"""What changes between two cell files inside the model region (read only, aggregates only).

    python -I region_v8_v10.py CELLS_A CELLS_B TARGETS
TARGETS is any parquet file indexed by the 100 m cells of the region.
"""
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

A, B, TARGETS = sys.argv[1:]
cells = pd.read_parquet(TARGETS).index
names = pq.ParquetFile(A).schema_arrow.names
key = "GITTER_ID_100m"
assert key in names and names == pq.ParquetFile(B).schema_arrow.names
want = pd.Index(cells)
pd.set_option("display.width", 220, "display.max_rows", 400, "display.max_colwidth", 90)


def groups(path):
    f = pq.ParquetFile(path)
    hits = []
    for g in range(f.metadata.num_row_groups):
        ids = f.read_row_group(g, columns=[key]).column(0).to_pandas()
        hit = ids.isin(want).to_numpy()
        if hit.any():
            hits.append((g, hit))
    return f, hits


files = {p: groups(p) for p in (A, B)}


def load(path, cols):
    f, hits = files[path]
    parts = [f.read_row_group(g, columns=[key, *cols]).to_pandas()[hit] for g, hit in hits]
    return pd.concat(parts).set_index(key, verify_integrity=True).loc[cells]


others = [n for n in names if n != key]
rows = []
for i in range(0, len(others), 80):
    cols = others[i:i + 80]
    a, b = load(A, cols), load(B, cols)
    for c in cols:
        x, y = a[c], b[c]
        if pd.api.types.is_numeric_dtype(x):
            x, y = (v.to_numpy(dtype=float, na_value=np.nan) for v in (x, y))
            missing = int((np.isnan(x) != np.isnan(y)).sum())
            d = np.abs(np.nan_to_num(x) - np.nan_to_num(y))
            if missing or (d > 1e-9).any():
                rows.append((c, int((d > 1e-9).sum()), d.sum(), np.nansum(x), np.nansum(y), missing))
        elif not x.astype(str).equals(y.astype(str)):
            rows.append((c, int((x.astype(str) != y.astype(str)).sum()), np.nan, np.nan, np.nan, 0))
print("region cells", len(cells), "| columns compared", len(others), "| columns that differ", len(rows))
print(pd.DataFrame(rows, columns=["column", "cells", "abs_change", "sum_a", "sum_b", "null_changes"]).round(2).to_string(index=False))
