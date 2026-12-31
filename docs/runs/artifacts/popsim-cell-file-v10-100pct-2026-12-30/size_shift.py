"""Where do the missed conditions of cell file v10 come from? Exploratory, written after the result was known.

    python -I size_shift.py TARGETS TARGETS_V8 TARGETS_V10 COMPARE_DIR OUT_CSV

TARGETS holds the published census values and the masks of the yardstick, TARGETS_V8 and TARGETS_V10 the unrounded 100 m
targets of the two arms, COMPARE_DIR the output of compare_cell_files.py. The summed errors are recomputed with the same
definitions and have to agree with metrics.csv. No interval is given: this explains a result, it does not decide anything.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

MEMBERS = [f"members{i}" for i in range(1, 7)]
OBSERVED = [f"observed_size_{i}" for i in range(1, 7)]
SIZES = ["1_Person", "2_Personen", "3_Personen", "4_Personen", "5_Personen", "6_Personen_und_mehr"]
SIZES = [f"{s}_Groesse_des_privaten_Haushalts_100m_Gitter" for s in SIZES]

ref = pd.read_parquet(sys.argv[1])
target = {a: pd.read_parquet(p, columns=["ZENSUS100m", *SIZES]).set_index("ZENSUS100m", verify_integrity=True).reindex(ref.index)[SIZES].to_numpy(float)
          for a, p in (("v8", sys.argv[2]), ("v10", sys.argv[3]))}
assert all(np.isfinite(t).all() for t in target.values())
compare = Path(sys.argv[4])
cells = {a: pd.read_parquet(compare / f"cells_{a}_population.parquet").reindex(ref.index) for a in target}
assert all(c.notna().all().all() for c in cells.values())
metrics = pd.read_csv(compare / "metrics.csv").query("phase == 'population' and area == 'all'").set_index("measure")

published = ref.v8_rawh.gt(0).to_numpy()
observed = ref[OBSERVED].fillna(0).to_numpy(float)
residents = ref.v8_rawp.where(ref.v8_rawp > 0).to_numpy(float)
moved = np.abs(target["v10"] - target["v8"]).sum(1) / 2  # households that change their size class
rows = []


def add(part, measure, cell_count, v8, v10):
    rows.append(dict(part=part, measure=measure, cells=int(cell_count), v8=v8, v10=v10, change=v10 - v8,
                     change_percent=100 * (v10 / v8 - 1) if v8 else np.nan))


# 1. How far do the targets themselves lie from the published sizes, and how far the population from its own targets?
for i in range(6):
    add("targets against published counts", f"size {i + 1}", published.sum(), *(np.abs(t[published, i] - observed[published, i]).sum() for t in target.values()))
add("targets against published counts", "six sizes", published.sum(), *(np.abs(t[published] - observed[published]).sum() for t in target.values()))
pop_error = {a: np.abs(cells[a][MEMBERS].to_numpy(float) - observed).sum(1) for a in target}
add("population against published counts", "six sizes", published.sum(), *(e[published].sum() for e in pop_error.values()))
add("population against own targets", "six sizes", len(ref), *(np.abs(cells[a][MEMBERS].to_numpy(float) - target[a]).sum() for a in target))
assert np.allclose(rows[-2]["v8"], metrics.loc["sizes_published", "v8"]) and np.allclose(rows[-2]["v10"], metrics.loc["sizes_published", "v10"])

# 2. Persons the targets ask for (six and more counted as six: a lower bound) against the published residents.
need = {a: t @ np.arange(1, 7) for a, t in target.items()}
known = np.isfinite(residents)
add("targets, persons at least needed", "above the published residents", known.sum(), *(np.clip(n - residents, 0, None)[known].sum() for n in need.values()))
for sign, name in ((1, "too many residents"), (-1, "too few residents")):
    add("population against published counts", name, known.sum(), *(np.clip(sign * (cells[a].persons.to_numpy(float) - residents), 0, None)[known].sum() for a in target))

# 3. Cells whose size targets move against cells whose size targets stay.
person_error = {a: np.abs(cells[a].persons.to_numpy(float) - residents) for a in target}
both = (cells["v8"].persons.to_numpy() > 0) & (cells["v10"].persons.to_numpy() > 0) & ref.m1_mask.to_numpy(bool)
age_error = {}
for a in target:
    gap = ref.observed_mean_age.to_numpy(float) - (cells[a].age_sum / cells[a].persons + 0.5).to_numpy(float)
    offset = (residents * gap)[both].sum() / residents[both].sum()
    age_error[a] = np.where(both, np.abs(gap - offset), np.nan)
    print(f"{a}: constant offset of the mean age {offset:.4f} years")
assert all(np.isclose((residents * age_error[a])[both].sum() / residents[both].sum(), metrics.loc["mean_age_years", a]) for a in target)
groups = {"all cells": np.ones(len(ref), bool), "size targets stay (below 0.05 households)": moved < 0.05,
          "0.05 to 0.5 households change class": (moved >= 0.05) & (moved < 0.5), "0.5 to 2 households": (moved >= 0.5) & (moved < 2),
          "2 and more households": moved >= 2}
for name, g in groups.items():
    add(name, "households that change class in the targets", g.sum(), 0.0, moved[g].sum())
    add(name, "published residents, summed deviation", (g & known).sum(), *(e[g & known].sum() for e in person_error.values()))
    add(name, "published sizes, summed deviation", (g & published).sum(), *(e[g & published].sum() for e in pop_error.values()))
    k = g & both
    add(name, "mean age, years", k.sum(), *((residents * e)[k].sum() / residents[k].sum() for e in age_error.values()))

# 4. Do the two populations differ above the 100 m cell?
for level, key in (("1 km square", ref.ZENSUS1km), ("Kreis", ref.kreis)):
    sums = {a: c.groupby(key.to_numpy()).sum() for a, c in cells.items()}
    gap = (sums["v10"] - sums["v8"]).abs()
    add(f"v10 against v8 per {level}", "persons, summed absolute difference", len(gap), 0.0, float(gap.persons.sum()))
    add(f"v10 against v8 per {level}", "six sizes, summed absolute difference", len(gap), 0.0, float(gap[MEMBERS].to_numpy().sum()))
gap = (cells["v10"] - cells["v8"]).abs()
add("v10 against v8 per 100 m cell", "persons, summed absolute difference", len(gap), 0.0, float(gap.persons.sum()))
add("v10 against v8 per 100 m cell", "six sizes, summed absolute difference", len(gap), 0.0, float(gap[MEMBERS].to_numpy().sum()))

table = pd.DataFrame(rows)
table.to_csv(sys.argv[5], index=False, float_format="%.4f")
pd.set_option("display.width", 220, "display.max_rows", 100, "display.max_colwidth", 60)
print(table.round(3).to_string(index=False))
