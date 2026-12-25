"""Independent check of the household swap x denoised targets comparison (aggregates only, no person records).

Written without cell_yardstick.py and evaluate_arms.py, so that an error in them would show here.
    python -B independent_check.py ROOT > independent_check.txt
ROOT holds the arms ref0, arm0, arm1, arm2, arm3, arm3e (pickled output of braunschweig.popsim.stage; trusted files of
these runs only), exact_targets_ARM.parquet and the two national cell files cells_plain_100m / cells_denoised_100m.
Nothing is written but the printed figures.
"""
import glob
import pickle
import sys
import warnings

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

warnings.filterwarnings("ignore")
pd.set_option("display.width", 200, "display.max_columns", 30)
ROOT = sys.argv[1].rstrip("/") + "/"
ARMS = ["ref0", "arm1", "arm2", "arm3", "arm3e", "arm0"]
LADDER = [0, 13, 28, 32]
CITY = "03101"
PUBLISHED = {
    "age": "Durchschnittsalter_Durchschnittsalter_100m-Gitter",
    "size": "DurchschnHHGroesse_Durchschn_Haushaltsgroesse_100m-Gitter",
    "pop": "Einwohner_Bevoelkerungszahl_100m-Gitter",
    "hh": "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter",
}
AGES = [f"AGE_{i}" for i in range(101)]
OWNER, RENTER = "EigentuemerHH_Tenure_100m_Gitter", "MieterHH_Tenure_100m_Gitter"
BUILDING = ["building_type_" + x for x in ("ein_zweifamilienhaus", "mehrfamilienhaus", "sonstiges")]
SQUARE = ["source_batch", "ZENSUS1km", "KREIS"]


def cells(name, published=True):
    """Published values and mean age of the target ages per 100 m cell, read in parts."""
    file = pq.ParquetFile(ROOT + name)
    ars = next(c for c in file.schema_arrow.names if c.startswith("RegionalSchl"))
    parts = []
    for part in file.iter_batches(batch_size=400_000, columns=["GITTER_ID_100m", ars, *PUBLISHED.values(), *AGES]):
        d = part.to_pandas()
        persons = d[AGES].to_numpy(float)
        total = persons.sum(axis=1)
        out = pd.DataFrame({"cell": d.GITTER_ID_100m, "ars": d[ars].astype(str).str.zfill(12),
                            "target_age": np.divide(persons @ (np.arange(101) + 0.5), total,
                                                    out=np.full(len(total), np.nan), where=total > 0)})
        parts.append(out.join(d[list(PUBLISHED.values())].rename(columns={v: k for k, v in PUBLISHED.items()})))
    return pd.concat(parts, ignore_index=True).set_index("cell")


def valid(c):
    """Published households, age and size, and at most 10 residents outside private households."""
    return c[(c.hh > 0) & (c.age > 0) & (c["size"] > 0) & (c["pop"] - c["size"] * c.hh <= 10)]


def errors(published, model, weight):
    """Absolute error of the mean age per cell after one constant offset."""
    gap = (published - model).to_numpy(float)
    return np.abs(gap - np.average(gap, weights=weight))


def m1(v, model):
    w = v["pop"].to_numpy(float)
    return np.average(errors(v.age, model.reindex(v.index), w), weights=w)


def m2(v, s):
    big = v[v.hh >= 15]
    s = s.reindex(big.index)
    return 100 * ((s.n / s.h - big["size"]).abs() * big.hh).sum() / (big["size"] * big.hh).sum()


def load(arm):
    path, = glob.glob(f"{ROOT}{arm}/cache/braunschweig.popsim.stage__*.p")
    with open(path, "rb") as handle:
        d = pickle.load(handle)
    return d[["household_id", "H_ID", "P_ID", "ZENSUS100m", *SQUARE, "age", "sex", "employed", "P_TAET", "housing_tenure",
              "building_type_3class", "household_size"]].copy()


plain, denoised = cells("cells_plain_100m.parquet"), cells("cells_denoised_100m.parquet")
people = {arm: load(arm) for arm in ARMS}
model = {}
for arm, d in people.items():
    g = d.groupby("ZENSUS100m")
    model[arm] = pd.DataFrame({"n": g.size(), "h": g.household_id.nunique(), "age": g.age.mean() + 0.5})
kreise = set(people["ref0"].KREIS.astype(int).astype(str).str.zfill(5))
walk = pd.concat([pd.read_csv(p, dtype=str).assign(batch=i) for i, p in enumerate(sorted(glob.glob(
    ROOT + "ref0/eqasim-bs/eqasim-data/popsim_work_allfeat_opt/batch_*/data/geo_cross_walk.csv")))])
walk = walk.set_index("ZENSUS100m")
assert walk.index.is_unique

v = valid(plain[plain.ars.str[:5].isin(kreise)])
v = v[v.index.isin(set.intersection(*[set(m.index) for m in model.values()]))]
v = v.assign(batch=walk.batch.reindex(v.index), square=walk.ZENSUS1km.reindex(v.index))
areas = {"ladder": v[v.batch.isin(LADDER)], "region": v, "city": v[v.ars.str[:5] == CITY],
         "outside": v[v.ars.str[:5] != CITY], **{f"batch {b}": v[v.batch == b] for b in LADDER}}

print("1. Error of the mean age per cell (years) / persons per household (%)")
print(pd.DataFrame({name: {arm: "%.3f / %.2f" % (m1(a, model[arm].age), m2(a, model[arm])) for arm in ARMS}
                    for name, a in areas.items()}).T.assign(cells=[len(a) for a in areas.values()]).to_string())

print("\n2a. Change of the age error against ref0, 95 % range, 1 km squares drawn 2,000 times with replacement")
rng = np.random.default_rng(1)
for name in ("ladder", "region"):
    a = areas[name]
    w = a["pop"].to_numpy(float)
    code, squares = pd.factorize(a.square)
    summed = {arm: np.bincount(code, w * errors(a.age, model[arm].age.reindex(a.index), w), len(squares)) for arm in ARMS}
    draws = rng.multinomial(len(squares), np.ones(len(squares)) / len(squares), size=2000)
    for arm, base in (("arm1", "ref0"), ("arm2", "ref0"), ("arm3", "ref0"), ("arm0", "ref0"), ("arm3", "arm0")):
        low, high = 100 * (np.percentile((draws @ summed[arm]) / (draws @ summed[base]), [2.5, 97.5]) - 1)
        print("   %-7s %s against %s %+.1f %% [%+.1f; %+.1f], %d squares" % (
            name, arm, base, 100 * (summed[arm].sum() / summed[base].sum() - 1), low, high, len(squares)))

print("\n2b. The same change per batch; every batch is a solve of its own")
per_batch = pd.DataFrame({arm: {b: m1(a, model[arm].age) for b, a in v.groupby("batch")} for arm in ARMS})
for arm in ("arm1", "arm2", "arm3"):
    r = 100 * (per_batch[arm] / per_batch.ref0 - 1)
    print("   %s lower in %d of %d, at least 20 %% lower in %d, change from %.1f to %.1f %%, mean %.1f, standard error %.1f" % (
        arm, (r < 0).sum(), len(r), (r <= -20).sum(), r.max(), r.min(), r.mean(), r.std(ddof=1) / np.sqrt(len(r))))


def sums(d, key):
    """Counts per zone: persons, households, sizes, sex x age band, tenure, building type, employed."""
    hh = d.drop_duplicates("household_id")
    zone, zone_hh = d[key].astype(str).agg("|".join, axis=1), hh[key].astype(str).agg("|".join, axis=1)
    band = d.sex.astype(str) + pd.cut(d.age, [0, 10, 15, 18, 20, 30, 40, 50, 60, 70, 80, 200], right=False).astype(str)
    return pd.concat([zone.value_counts().rename("persons"), zone_hh.value_counts().rename("households"),
                      pd.crosstab(zone_hh, hh.household_size.clip(upper=6)).add_prefix("size "), pd.crosstab(zone, band),
                      pd.crosstab(zone_hh, hh.housing_tenure.astype(str)).add_prefix("tenure "),
                      pd.crosstab(zone_hh, hh.building_type_3class.astype(str)).add_prefix("building "),
                      d.employed.astype(int).groupby(zone).sum()], axis=1).fillna(0)


print("\n3. Sums with and without the swap: columns that differ (summed absolute difference)")
for off, on in (("ref0", "arm1"), ("arm2", "arm3")):
    for name, key in (("square", SQUARE), ("Kreis", ["KREIS"])):
        gap = sums(people[off], key).sub(sums(people[on], key), fill_value=0).abs().sum()
        print("  ", off, "->", on, "per", name, {k: int(x) for k, x in gap.items() if x > 0} or "none")

print("\n4. Where the difference in the employed comes from (ref0, arm1)")
for name, key in (("square", SQUARE), ("Kreis", ["KREIS"])):
    count = pd.concat([people[a].drop_duplicates("household_id").groupby([*key, "H_ID"]).size() for a in ("ref0", "arm1")],
                      axis=1).fillna(0)
    print("   survey households that differ per %s: %d of %d" % (name, (count[0] - count[1]).abs().sum() / 2, count[0].sum()))
flags = pd.concat([people[a][["H_ID", "P_ID", "employed"]] for a in ("ref0", "arm1")]).groupby(["H_ID", "P_ID"]).employed
one_flag = flags.mean().ge(0.5).astype(int)
for name, key in (("square", SQUARE), ("Kreis", ["KREIS"])):
    x, y = (pd.Series(one_flag.reindex(pd.MultiIndex.from_frame(people[a][["H_ID", "P_ID"]])).to_numpy()).groupby(
        [people[a][k].to_numpy() for k in key]).sum() for a in ("ref0", "arm1"))
    print("   difference in the employed per %s with ONE flag per survey person: %d" % (name, x.sub(y, fill_value=0).abs().sum()))
varying = one_flag.index[flags.nunique() > 1]
answers = people["ref0"].drop_duplicates(["H_ID", "P_ID"]).set_index(["H_ID", "P_ID"]).P_TAET
print("   survey persons whose flag differs between their copies: %d of %d, without an answer (P_TAET 99): %d" % (
    len(varying), len(one_flag), answers.reindex(varying).eq(99).sum()))
print("   employed in total:", {a: int(people[a].employed.sum()) for a in ("ref0", "arm1")})
print("   Persons without an answer get a random draw per copy (popsim.attributes.map_employed). The draws fall differently")
print("   once the copies stand in other cells. The exchange of households by the income balance explains almost nothing.")

print("\n5. Why ref0 (new file) fits the age worse than arm0 (production file)")
old, new = (pd.read_parquet(f"{ROOT}exact_targets_{a}.parquet").set_index("ZENSUS100m") for a in ("arm0", "ref0"))
old = old.reindex(new.index)
groups = {"households": [c for c in new if c.startswith("Insgesamt_Haushalte")],
          "sizes": [c for c in new if "Groesse_des_privaten" in c and not c.startswith("Insgesamt")],
          "sex x age band": [c for c in new if c[:6] in ("M_AGE_", "F_AGE_") and c.endswith("_agg")],
          "tenure": [OWNER, RENTER], "building type": BUILDING, "employed": [c for c in new if c.startswith("EMPLOYED")]}
for name, columns in groups.items():
    gap = (old[columns] - new[columns]).abs().sum().sum()
    print("   target %-14s summed change %7.0f = %.1f %%" % (name, gap, 100 * gap / old[columns].sum().sum()))
total = (new[OWNER] + new[RENTER]).reindex(v.index).clip(lower=1e-9)
tenure = (new[OWNER] - old[OWNER]).abs().reindex(v.index) / total > 0.1
building = (new[BUILDING] - old[BUILDING]).abs().sum(axis=1).reindex(v.index) / 2 / total > 0.1
w = v["pop"].astype(float)
error = pd.DataFrame({a: errors(v.age, model[a].age.reindex(v.index), w.to_numpy()) for a in ARMS}, index=v.index)
label = tenure.map({True: "tenure changed", False: "tenure same"}) + " / " + building.map(
    {True: "building changed", False: "building same"})
table = error.mul(w, axis=0).groupby(label).sum().div(w.groupby(label).sum(), axis=0)[["arm0", "ref0", "arm1", "arm3"]]
print(table.assign(loss=table.ref0 - table.arm0, cells=label.value_counts()).round(3).to_string())
print("   changed = share moved by more than 10 points; a comparison of groups of cells, not a run of its own")

print("\n6. Age targets against the published mean age, all of Germany (targets only, no PopulationSim)")
g = valid(plain).assign(denoised=denoised.target_age)
g = g[g.target_age.notna() & g.denoised.notna()]


def row(name, part):
    a, b = m1(part, part.target_age), m1(part, part.denoised)
    return {"area": name, "cells": len(part), "plain": round(a, 3), "denoised": round(b, 3), "change %": round(100 * (b / a - 1), 1)}


ours = g.ars.str[:5].isin(kreise)
rows = [row("study region", g[ours]), row("Germany without Lower Saxony", g[g.ars.str[:2] != "03"])]
rows += [row("Land " + land, part) for land, part in g[~ours].groupby(g.ars.str[:2]) if land != "00"]
print(pd.DataFrame(rows).to_string(index=False))
elsewhere = g[g.ars.str[:2] != "03"]
change = np.array([m1(p, p.denoised) / m1(p, p.target_age) - 1 for _, p in elsewhere.groupby(elsewhere.ars.str[:5]) if len(p) > 200])
print("   Kreise outside Lower Saxony with more than 200 valid cells: %d, better in %d, change from %.1f to %.1f %%, median %.1f" % (
    len(change), (change < 0).sum(), 100 * change.max(), 100 * change.min(), 100 * np.median(change)))
