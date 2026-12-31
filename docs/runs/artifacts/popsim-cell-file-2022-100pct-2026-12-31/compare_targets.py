"""Do two cell files give PopulationSim the same exact 100 m targets? Reads only, prints aggregates.

    python -I compare_targets.py TARGETS_OF_THE_RUN TARGETS_OF_THE_NATIONAL_FILE
The targets come from export_exact_targets.py. Same cells in the same order are required.
"""
import sys

import numpy as np
import pandas as pd

a, b = (pd.read_parquet(p) for p in sys.argv[1:3])
assert list(a.columns) == list(b.columns) and len(a) == len(b), (a.shape, b.shape)
number = [c for c in a.columns if pd.api.types.is_numeric_dtype(a[c]) and pd.api.types.is_numeric_dtype(b[c])]
other = [c for c in a.columns if c not in number]
assert all(a[c].equals(b[c]) for c in other) and a.index.equals(b.index), "other cells or another order"
x, y = a[number].to_numpy(float), b[number].to_numpy(float)
assert (np.isnan(x) == np.isnan(y)).all()
gap = np.nan_to_num(np.abs(x - y))
print(f"{len(a)} cells, {len(number)} numeric columns, {len(other)} others identical")
size = np.array(["Groesse_des_privaten_Haushalts" in c for c in number])
for name, part in (("household sizes", size), ("all other columns", ~size)):
    g = gap[:, part]
    print(f"{name} ({part.sum()} columns): largest difference {g.max():.2e}, cells above 0.001: {(g.max(axis=1) > 1e-3).sum()}, summed absolute difference {g.sum():.4f}")
total = np.abs(np.nansum(x, axis=0) - np.nansum(y, axis=0))
print(f"largest difference of a column sum over the region: {total.max():.2e}")
