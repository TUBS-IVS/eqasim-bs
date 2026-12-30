"""Small cells in the finished population: condition (6) of the control run and the cells that only the new file fills.

    python -B small_cells_population.py ROOT CELLS_100M CELLS_1KM ARM [ARM ...]
ROOT/ARM/cache holds the pickled output of braunschweig.popsim.stage (trusted files of these runs only) and
ROOT/exact_targets_ARM.parquet the unrounded targets. The two cell files only supply PUBLISHED census values, which are the
same in every version. Prints aggregates only and writes nothing else.

1. Condition (6): households per class of cells against the expected number. Expected = published mean of the class plus a
   correction estimated for Germany from published values only: the published 1 km value minus the published cells of the
   square is regressed on the number of its cells per class (weights 1 / sqrt(2 (cells + 1)), squares from 100 residents).
   Households in the wrong class = half the summed absolute difference over all classes.
2. Residents and households of small cells in the population against the published residents.
3. Mean age per cell against the published mean age, by group of cells.
"""
import glob
import os
import pickle
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

pd.set_option("display.width", 250, "display.max_columns", 40)
ROOT, FINE, COARSE, ARMS = sys.argv[1].rstrip("/") + "/", sys.argv[2], sys.argv[3], sys.argv[4:]
HH, POP = "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter", "Einwohner_Bevoelkerungszahl_100m-Gitter"
AGE = "Durchschnittsalter_Durchschnittsalter_100m-Gitter"
ZGB = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
ORDER = ["none, 3 res.", "none, 4-5", "none, 6-9", "none, 10-19", "none, 20+", "3", "4", "5", "6-9", "10-19", "20-49", "50+"]

ars = next(c for c in pq.ParquetFile(FINE).schema_arrow.names if c.endswith("_ARS"))
d = pq.read_table(FINE, columns=["GITTER_ID_100m", "GITTER_ID_1km", ars, HH, POP, AGE]).to_pandas()
d.columns = ["cell", "square", "ars", "h", "p", "age"]
d = d.set_index("cell")
d["ars"] = d.ars.astype(str).str.strip().str.zfill(12)
d[["h", "p"]] = d[["h", "p"]].fillna(0)
d = d[(d.p > 0) | (d.h > 0)]
with_number = pd.cut(d.h, [2.5, 3.5, 4.5, 5.5, 9.5, 19.5, 49.5, 1e9], labels=ORDER[5:]).astype(object)
without = pd.cut(d.p, [0, 3.5, 5.5, 9.5, 19.5, 1e9], labels=ORDER[:5]).astype(object)
d["k"] = with_number.where(d.h >= 3, without)
km = pq.read_table(COARSE, columns=["GITTER_ID_1km", HH.replace("100m", "1km")]).to_pandas().set_index("GITTER_ID_1km").iloc[:, 0]
x = pd.crosstab(d.square, d.k).reindex(columns=ORDER, fill_value=0).astype(float)
squares = d.groupby("square")
y = km.reindex(x.index) - squares.h.sum().reindex(x.index)
keep = y.notna() & (squares.p.sum().reindex(x.index) >= 100)
w = 1 / np.sqrt(2 * (x[keep].sum(axis=1).to_numpy() + 1))
extra = pd.Series(np.linalg.lstsq(x[keep].to_numpy() * w[:, None], y[keep].to_numpy() * w, rcond=None)[0], ORDER)
r = d[d.ars.str[:5].isin(ZGB)].copy()

model = {}
for arm in ARMS:
    path, = glob.glob(f"{ROOT}{arm}/cache/braunschweig.popsim.stage__*.p")
    with open(path, "rb") as handle:
        people = pickle.load(handle)[["household_id", "ZENSUS100m", "age"]]
    g = people.groupby("ZENSUS100m")
    m = pd.DataFrame({"n": g.size(), "hh": g.household_id.nunique(), "mean_age": g.age.mean() + 0.5})
    outside = ~m.index.isin(r.index)
    print("%-9s persons %d, households %d, cells %d, of these not among the inhabited cells of the census %d (%d persons)" % (
        arm, m.n.sum(), m.hh.sum(), len(m), outside.sum(), m.n[outside].sum()))
    model[arm] = m.reindex(r.index)
    model[arm][["n", "hh"]] = model[arm][["n", "hh"]].fillna(0)
    del people

groups = r.groupby("k")
t = pd.DataFrame({"cells": groups.size(), "published": groups.h.mean()}).reindex(ORDER)
t["expected"] = t.published + extra
for arm in ARMS:
    t[arm] = model[arm].hh.groupby(r.k).mean()
print("\n1. Households per cell, study region")
print(t.astype(float).round(2).to_string())
wrong = {arm: ((t[arm] - t.expected) * t.cells).abs().sum() / 2 for arm in ARMS}
print("   households in cells of the wrong class (condition 6):", {a: round(v) for a, v in wrong.items()})
if {"prev_on", "new_on"} <= set(ARMS):
    print("   new_on / prev_on = %.3f, limit 0.5" % (wrong["new_on"] / wrong["prev_on"]))

print("\n2. Residents and households of the population by group of cells")
r["group"] = np.where(r.h >= 3, np.where(r.h < 10, "published 3 to 9", "published 10 and more"),
                      np.where(r.p < 20, "none published, below 20 residents", "none published, 20 and more"))
for name, part in [*r.groupby("group"), *[("   of these: " + k, r[r.k == k]) for k in ORDER[:4]]]:
    expected = (extra.reindex(part.k).to_numpy() + part.h.to_numpy()).sum()
    print("  %s: %d cells, %d published residents, %d expected households" % (name, len(part), part.p.sum(), expected))
    for arm in ARMS:
        m = model[arm].reindex(part.index)
        print("     %-9s cells with persons %6d | persons %7d | summed deviation from the published residents %7d (%5.1f %%) | households %6d | persons per household %.2f" % (
            arm, (m.n > 0).sum(), m.n.sum(), (m.n - part.p).abs().sum(), 100 * (m.n - part.p).abs().sum() / part.p.sum(),
            m.hh.sum(), m.n.sum() / max(m.hh.sum(), 1)))

print("\n3. Mean age per cell against the published mean age (years, weighted by residents, after one constant offset per arm)")
for name, part in r[r.age > 0].groupby("group"):
    line = []
    for arm in ARMS:
        a = model[arm].mean_age.reindex(part.index)
        usable = a.notna()
        gap, weight = (part.age - a)[usable].to_numpy(), part.p[usable].to_numpy()
        line.append("%s %.2f (%d cells)" % (arm, np.average(np.abs(gap - np.average(gap, weights=weight)), weights=weight), usable.sum()) if usable.any() else arm + " -")
    print("   %-36s %s" % (name, " | ".join(line)))

print("\n4. Households with a target and in the population, cells without a published number and below 20 residents")
small = r.index[(r.h < 3) & (r.p < 20)]
for arm in ARMS:
    if not os.path.exists(f"{ROOT}exact_targets_{arm}.parquet"):
        print("   %-9s no file with exact targets" % arm)
        continue
    e = pd.read_parquet(f"{ROOT}exact_targets_{arm}.parquet").set_index("ZENSUS100m")
    total = next(c for c in e if c.startswith("Insgesamt_Haushalte"))
    sizes = [c for c in e if "Groesse_des_privaten" in c and not c.startswith("Insgesamt")]
    ages = [c for c in e if c[:6] in ("M_AGE_", "F_AGE_") and c.endswith("_agg")]
    e = e.reindex(small).fillna(0)
    print("   %-9s exact targets: households %.0f, households with a size %.0f, persons %.0f | population: households %d, persons %d" % (
        arm, e[total].sum(), e[sizes].sum().sum(), e[ages].sum().sum(), model[arm].hh.reindex(small).sum(), model[arm].n.reindex(small).sum()))
