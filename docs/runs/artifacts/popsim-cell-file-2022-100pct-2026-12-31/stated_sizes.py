"""Condition 7 split: published household sizes, numbers and blank classes apart (aggregates only).

    python -I stated_sizes.py TARGETS COMPARE_DIR
TARGETS and COMPARE_DIR (cells_ARM_PHASE.parquet) are the input table and the output folder of compare_cell_files.py. Same
cells, 1 km squares and bootstrap draws as there. A blank class of a cell with published households counts as zero.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ref, folder = pd.read_parquet(sys.argv[1]), Path(sys.argv[2])
assert len(ref) == 43598 and ref.index.is_unique
published = np.nan_to_num(ref[[f"observed_size_{i}" for i in range(1, 7)]].to_numpy(float, na_value=np.nan))
rows = ref.v8_rawh.gt(0).to_numpy()[:, None]
numbers, blank = rows & (published > 0), rows & (published == 0)
square = pd.factorize(ref.ZENSUS1km)[0]
n = square.max() + 1
weights = np.random.default_rng(20261230).multinomial(n, np.full(n, 1 / n), size=2000).astype(np.float32)
city = (ref.kreis == "03101").to_numpy()
print(f"{rows.sum():,} cells with published households, {numbers.sum():,} numbers, {blank.sum():,} blank classes")
print("summed absolute deviation v8 -> CleanCensus 2022, 95 % interval of the change, mean per number or blank class")
for phase in ("population", "homes"):
    model = [pd.read_parquet(folder / f"cells_{arm}_{phase}.parquet").reindex(ref.index)[[f"members{i}" for i in range(1, 7)]].to_numpy(float)
             for arm in ("v8", "neu")]
    for area, inside in (("region", np.ones(len(ref), bool)), ("city", city), ("outside", ~city)):
        for name, fields in (("numbers", numbers), ("blank classes", blank), ("both", rows & np.ones(6, bool))):
            used = fields & inside[:, None]
            old, new = (np.where(used, np.abs(m - published), 0).sum(1) for m in model)
            draws = weights @ np.bincount(square, new - old, n)
            print(f"{phase:10s} {area:8s} {name:14s} {old.sum():9,.0f} -> {new.sum():9,.0f} {new.sum() / old.sum() - 1:+7.2%} "
                  f"[{np.percentile(draws, 2.5):+,.0f}, {np.percentile(draws, 97.5):+,.0f}]  {old.sum() / used.sum():.3f} -> {new.sum() / used.sum():.3f}")
