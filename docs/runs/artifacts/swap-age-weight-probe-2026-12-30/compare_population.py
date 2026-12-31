"""Populations of several arms against the same published census values, before the home placement (aggregates only).

    python -B compare_population.py OUT_DIR TARGETS NAME CACHE [NAME CACHE ...]     (from an eqasim-bs checkout)

Like compare_cell_files.py of run popsim-cell-file-v10-100pct-2026-12-30 (same cells, masks, published values and paired
95 % intervals over resampled 1 km squares), but for any number of arms and only for the output of
braunschweig.popsim.stage (after swap and income balance). The first arm is the reference of every change.
"""
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.popsim_validation import cell_yardstick as cy

OUT, TARGETS = Path(sys.argv[1]), sys.argv[2]
ARMS = dict(zip(sys.argv[3::2], map(Path, sys.argv[4::2])))
assert len(ARMS) >= 2 and len(sys.argv) % 2 == 1, sys.argv
MEMBERS = [f"members{i}" for i in range(1, 7)]
OBSERVED = [f"observed_size_{i}" for i in range(1, 7)]
DRAWS, SEED = 2000, 20261230
OUT.mkdir(parents=True, exist_ok=True)


def aggregate(cache):
    """Households by size, persons and the sum of ages per 100 m cell."""
    paths = list(cache.glob("braunschweig.popsim.stage__*.p"))
    assert len(paths) == 1, (cache, paths)
    with paths[0].open("rb") as handle:
        data = pickle.load(handle)[["person_id", "household_id", "household_size", "age", "ZENSUS100m"]]
    assert data.person_id.is_unique
    roster = data.groupby("household_id").agg(persons=("age", "size"), age_sum=("age", "sum"), cell=("ZENSUS100m", "first"),
                                              size=("household_size", "first"), cells=("ZENSUS100m", "nunique"))
    assert (roster.persons == roster["size"]).all() and (roster.cells == 1).all()
    size = roster.persons.clip(upper=6)
    table = pd.DataFrame({**{f"members{i}": (size == i).astype(int) for i in range(1, 7)}, "persons": roster.persons, "age_sum": roster.age_sum})
    return table.groupby(roster.cell).sum(), dict(households=len(roster), persons=int(roster.persons.sum()))


ref = pd.read_parquet(TARGETS)
assert len(ref) == 43598 and ref.index.is_unique and ref.m1_mask.sum() == 37877 and ref.m2_mask.sum() == 10770
published = ref.v8_rawh.gt(0)
assert published.sum() == 38327
ref.loc[published, OBSERVED] = ref.loc[published, OBSERVED].fillna(0)  # a blank class of a published cell is a zero
AREAS = {"all": np.ones(len(ref), bool), "ladder": ref.group_ladder.to_numpy(bool), "city": (ref.kreis == "03101").to_numpy(),
         "outside": (ref.kreis != "03101").to_numpy()}
square = pd.factorize(ref.ZENSUS1km)[0]
rng = np.random.default_rng(SEED)
weights = rng.multinomial(square.max() + 1, np.full(square.max() + 1, 1 / (square.max() + 1)), size=DRAWS).astype(np.float32)
observed = ref[OBSERVED].to_numpy(float, na_value=np.nan)
residents = ref.v8_rawp.where(ref.v8_rawp > 0).to_numpy(float)
TOTALS = {"residents_published": residents, "sizes_published": observed.sum(1), "size5plus_published": observed[:, 4:].sum(1),
          **{f"size{i + 1}_published": observed[:, i] for i in range(6)}}


def errors(cells):
    """Absolute error per cell; NaN where nothing is published."""
    sizes, persons = cells[MEMBERS].to_numpy(float), cells.persons.to_numpy(float)
    result = {"residents_published": np.abs(persons - residents), "sizes_published": np.abs(sizes - observed).sum(1),
              "size5plus_published": np.abs(sizes[:, 4:].sum(1) - observed[:, 4:].sum(1))}
    for i in range(6):
        result[f"size{i + 1}_published"] = np.abs(sizes[:, i] - observed[:, i])
    return result


def m1_draws(age, pub, people, w):
    """cell_yardstick._m1 for many weightings at once."""
    out = np.empty(len(w))
    for i in range(0, len(w), 200):
        k = w[i:i + 200] * people
        total = k.sum(1, keepdims=True)
        gap = pub - age
        offset = (k * gap).sum(1, keepdims=True) / total
        out[i:i + 200] = (k * np.abs(gap - offset)).sum(1) / total[:, 0]
    return out


def m2_draws(size, pub, households, w):
    out = np.empty(len(w))
    for i in range(0, len(w), 200):
        k = w[i:i + 200] * households
        out[i:i + 200] = 100 * (k * np.abs(size - pub)).sum(1) / (k * pub).sum(1)
    return out


cells, receipts, rows = {}, {}, []
for name, cache in ARMS.items():
    table, count = aggregate(cache)
    outside = table[~table.index.isin(ref.index)]
    cells[name] = table.reindex(ref.index, fill_value=0)
    cells[name].to_parquet(OUT / f"cells_{name}_population.parquet")
    receipts[name] = {**count, "households_outside": int(outside[MEMBERS].sum().sum()), "persons_outside": int(outside.persons.sum()),
                      "cells_with_wrong_household_count": int((cells[name][MEMBERS].sum(1) != ref.v8_hi).sum())}
A = next(iter(ARMS))
err = {name: errors(c) for name, c in cells.items()}
for B in list(ARMS)[1:]:
    both = (cells[A].persons > 0) & (cells[B].persons > 0)
    for area, inside in AREAS.items():
        for measure, total in TOTALS.items():
            valid = inside & np.isfinite(total)
            x, y = (np.nansum(err[n][measure][valid]) for n in (A, B))
            t = total[valid].sum()
            gap = np.bincount(square[valid], (err[B][measure] - err[A][measure])[valid], minlength=weights.shape[1])
            boot = weights @ gap
            rows.append(dict(reference=A, arm=B, area=area, measure=measure, cells=int(valid.sum()), reference_value=x, value=y,
                             reference_percent=100 * x / t, percent=100 * y / t, change=y - x, low=np.percentile(boot, 2.5),
                             high=np.percentile(boot, 97.5), change_percent=100 * (y - x) / x if x else np.nan))
        for measure in ("mean_age_years", "mean_size_percent"):
            mask = inside & both.to_numpy() & ref["m1_mask" if measure == "mean_age_years" else "m2_mask"].to_numpy(bool)
            r = ref[mask]
            value, draw = {}, {}
            for n in (A, B):
                c = cells[n][mask]
                if measure == "mean_age_years":
                    args = (c.age_sum / c.persons + 0.5).to_numpy(), r.observed_mean_age.to_numpy(float), r.v8_rawp.to_numpy(float)
                    value[n], draw[n] = cy._m1(*args)[0], m1_draws(*args, weights[:, square[mask]])
                else:
                    args = (c.persons / c[MEMBERS].sum(1)).to_numpy(), r.v8_mean.to_numpy(float), r.v8_rawh.to_numpy(float)
                    value[n], draw[n] = cy._m2(*args), m2_draws(*args, weights[:, square[mask]])
            d = draw[B] - draw[A]
            rows.append(dict(reference=A, arm=B, area=area, measure=measure, cells=int(mask.sum()), reference_value=value[A],
                             value=value[B], change=value[B] - value[A], low=np.percentile(d, 2.5), high=np.percentile(d, 97.5),
                             change_percent=100 * (value[B] / value[A] - 1)))
result = pd.DataFrame(rows)
result.to_csv(OUT / "metrics.csv", index=False, float_format="%.6f")
(OUT / "receipts.json").write_text(json.dumps(receipts, indent=1))
pd.set_option("display.width", 250, "display.max_columns", 40, "display.max_rows", 300)
print(json.dumps(receipts, indent=1))
show = result[result.area.isin(["all", "ladder"]) & result.measure.isin(["residents_published", "sizes_published", "mean_age_years", "mean_size_percent"])]
print(show.drop(columns=["reference", "reference_percent", "percent"]).round(4).to_string(index=False))
