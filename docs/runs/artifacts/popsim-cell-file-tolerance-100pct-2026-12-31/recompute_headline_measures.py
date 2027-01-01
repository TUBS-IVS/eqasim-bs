"""Independent recomputation of the headline measures of the control run of the tolerance variant.

    python -I nachrechnung.py PUBLISHED CELLS_V8_POPULATION CELLS_TOL_POPULATION CELLS_V8_HOMES CELLS_TOL_HOMES

PUBLISHED: table of the 43,598 modelled cells with the published census values and the masks of the yardstick.
CELLS_*: households by size, persons and the sum of ages per 100 m cell of a finished population (compare_cell_files.py).
Own code for the measures of conditions (1), (7), (9) and (10); it uses none of the evaluation scripts. Aggregates only.
"""
import sys

import numpy as np
import pandas as pd

ref = pd.read_parquet(sys.argv[1])
if "ZENSUS100m" in ref.columns:
    ref = ref.set_index("ZENSUS100m")
assert len(ref) == 43598 and ref.index.is_unique
names = ("v8 population", "tol population", "v8 homes", "tol homes")
cells = {n: pd.read_parquet(p).reindex(ref.index) for n, p in zip(names, sys.argv[2:6])}
MEMBERS = [f"members{i}" for i in range(1, 7)]
OBSERVED = [f"observed_size_{i}" for i in range(1, 7)]
published_households = ref.v8_rawh.gt(0).to_numpy()
published_residents = ref.v8_rawp.gt(0).to_numpy()
observed = ref[OBSERVED].fillna(0).to_numpy(float)
ladder = ref.group_ladder.to_numpy(bool)
print(f"cells with published households {published_households.sum()}, with published residents {published_residents.sum()}, ladder {ladder.sum()}")


def age_error(c, mask):
    """Mean absolute gap between the published and the modelled mean age per cell, weighted with the published residents,
    after the common offset is removed."""
    age = (c.age_sum / c.persons + 0.5).to_numpy(float)[mask]
    gap = ref.observed_mean_age.to_numpy(float)[mask] - age
    weight = ref.v8_rawp.to_numpy(float)[mask]
    offset = (weight * gap).sum() / weight.sum()
    return (weight * np.abs(gap - offset)).sum() / weight.sum()


for phase in ("population", "homes"):
    a, b = cells[f"v8 {phase}"], cells[f"tol {phase}"]
    assert a.persons.notna().all() and b.persons.notna().all()
    print(f"--- {phase}: households {int(a[MEMBERS].sum().sum())} and {int(b[MEMBERS].sum().sum())}, persons {int(a.persons.sum())} and {int(b.persons.sum())} in the modelled cells")
    for label, value in (("residents against published", lambda c: np.abs(c.persons.to_numpy(float) - ref.v8_rawp.to_numpy(float))[published_residents].sum()),
                         ("sizes against published", lambda c: np.abs(c[MEMBERS].to_numpy(float) - observed)[published_households].sum())):
        x, y = value(a), value(b)
        print(f"{label}: v8 {x:.0f}, tolerance {y:.0f}, change {y - x:+.0f} ({100 * (y / x - 1):+.3f} %)")
    both = ((a.persons > 0) & (b.persons > 0)).to_numpy() & ref.m1_mask.to_numpy(bool)
    for area, inside in (("region", np.ones(len(ref), bool)), ("ladder", ladder)):
        mask = both & inside
        x, y = age_error(a, mask), age_error(b, mask)
        print(f"mean age error, {area}, {mask.sum()} cells: v8 {x:.4f}, tolerance {y:.4f} years, change {100 * (y / x - 1):+.3f} %, limit {1.03 * x:.4f}, "
              f"{'holds' if y <= 1.03 * x else 'MISSED by %.4f years' % (y - 1.03 * x)}")
