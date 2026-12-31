"""Exact 100 m targets: regional cut of v10 against the national v10 file, and what the candidate changes.

    python -I compare_targets.py NATIONAL_TARGETS REGIONAL_TARGETS CANDIDATE_TARGETS CANDIDATE_CELLS V10_CELLS

NATIONAL_TARGETS: exact targets the control run of 2026-12-30 built from the national v10 file. REGIONAL_TARGETS: the same
export from the regional cut of that file. CANDIDATE_TARGETS: the export from the candidate file. CANDIDATE_CELLS and
V10_CELLS: the two regional cell files. Every check stops the script. Aggregated census targets only.
"""
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

national, regional, candidate, candidate_cells, v10_cells = sys.argv[1:]
KEY, CELL = "ZENSUS100m", "GITTER_ID_100m"
a, b, c = (pd.read_parquet(p) for p in (national, regional, candidate))


def differing(x, y):
    """Columns of two frames with the same layout whose values differ (NaN equal to NaN)."""
    out = []
    for name in x.columns:
        u, v = x[name].to_numpy(), y[name].to_numpy()
        same = np.array_equal(u, v, equal_nan=True) if u.dtype.kind == "f" else np.array_equal(u, v)
        if not same:
            out.append(name)
    return out


for label, frame in (("regional cut of v10", b), ("candidate", c)):
    assert list(frame.columns) == list(a.columns), label
    assert len(frame) == len(a) and frame[KEY].tolist() == a[KEY].tolist(), (label, "cells or their order differ")
    assert all(frame[n].dtype == a[n].dtype for n in a.columns), label
bad = differing(a, b)
print(f"national v10 against its regional cut: {len(a)} cells in the same order, {a.shape[1]} columns, columns that differ: {len(bad)}")
assert not bad, bad[:5]

sizes = [n for n in a.columns if "Groesse_des_privaten_Haushalts" in n]
changed = differing(a, c)
print(f"candidate against v10: columns that differ: {len(changed)}")
for name in changed:
    print(f"   {name}: {int((np.abs(c[name] - a[name]) > 1e-9).sum())} cells, change of the sum {float(c[name].sum() - a[name].sum()):+.6f}")
assert set(changed) <= set(sizes), sorted(set(changed) - set(sizes))
six = [n for n in sizes if n[0] in "123456" and "_adj" not in n]
assert len(six) == 6 and set(six) <= set(changed), six
assert all(abs(float(c[n].sum() - a[n].sum())) < 1e-6 for n in six)

# The size targets are the values of the cell file: candidate and v10.
for label, targets, path in (("candidate", c, candidate_cells), ("v10", a, v10_cells)):
    present = pq.ParquetFile(path).schema_arrow.names
    raw = [n.replace("100m_Gitter", "100m-Gitter").removesuffix("_ZENSUS100m") for n in six]
    raw = [n if n in present else next(p for p in present if p.replace("-", "_") == n.replace("-", "_")) for n in raw]
    cells = pq.read_table(path, columns=[CELL, *raw]).to_pandas().set_index(CELL, verify_integrity=True)
    assert set(targets[KEY]) <= set(cells.index)
    gap = np.abs(targets[six].to_numpy(float) - cells.loc[targets[KEY], raw].to_numpy(float))
    print(f"size targets of {label} against its cell file: {len(targets)} of {len(cells)} cells are modelled, largest difference {float(np.nanmax(gap)):.3e}")
    assert float(np.nanmax(gap)) < 1e-6
print("columns of the size block in the export:", sizes)
