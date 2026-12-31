"""Finished populations of two cell files against the same published census values (aggregates only).

    python -B compare_cell_files.py OUT_DIR TARGETS NAME_A CACHE_A SIZES_A NAME_B CACHE_B SIZES_B     (from an eqasim-bs checkout)

CACHE_* is the synpp working directory of one run up to braunschweig.synthesis.locations.home_cell (trusted files of
these runs only). TARGETS is the fixed table of the 43,598 modelled 100 m cells with the published census values and the
masks of the yardstick (run popsim-household-margins-v8). SIZES_* is a parquet file with the six unrounded household-size
targets of the arm. Every measure uses the same cells, masks and published values in both arms.

Phases: "population" = output of braunschweig.popsim.stage (after swap and income balance), "homes" = the same households
at their home point. Intervals: 95 %, paired, 1 km squares resampled with replacement (the solver works per square), so
they cover the scatter between squares and of the random draw inside them, not a second seed.
"""
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from braunschweig.analysis.popsim_validation import cell_yardstick as cy

OUT, TARGETS = Path(sys.argv[1]), sys.argv[2]
ARMS = {sys.argv[3]: (Path(sys.argv[4]), sys.argv[5]), sys.argv[6]: (Path(sys.argv[7]), sys.argv[8])}
A, B = ARMS
MEMBERS = [f"members{i}" for i in range(1, 7)]
OBSERVED = [f"observed_size_{i}" for i in range(1, 7)]
DRAWS, SEED = 2000, 20261230
OUT.mkdir(parents=True, exist_ok=True)


def load(cache, stage):
    paths = list(cache.glob(stage + "__*.p"))
    assert len(paths) == 1, (cache, stage, paths)
    with paths[0].open("rb") as handle:
        return pickle.load(handle)


def aggregate(cache):
    """Households by size, persons and the sum of ages per 100 m cell, for both phases."""
    data = load(cache, "braunschweig.popsim.stage")[["person_id", "household_id", "household_size", "age", "ZENSUS100m"]]
    assert data.person_id.is_unique
    roster = data.groupby("household_id").agg(persons=("age", "size"), age_sum=("age", "sum"), cell=("ZENSUS100m", "first"),
                                              size=("household_size", "first"), cells=("ZENSUS100m", "nunique"))
    assert (roster.persons == roster["size"]).all() and (roster.cells == 1).all()
    people = load(cache, "synthesis.population.sampled")
    links = people[["census_household_id", "household_id"]].drop_duplicates().set_index("census_household_id", verify_integrity=True)
    assert len(links) == len(roster) and links.household_id.is_unique
    homes = cy.cell_of_homes(load(cache, "braunschweig.synthesis.locations.home_cell"))
    home = pd.Series(homes.cell.reindex(links.household_id.loc[roster.index].astype(str)).to_numpy(), roster.index)
    assert home.notna().all()
    size = roster.persons.clip(upper=6)
    table = pd.DataFrame({**{f"members{i}": (size == i).astype(int) for i in range(1, 7)}, "persons": roster.persons, "age_sum": roster.age_sum})
    count = dict(households=len(roster), persons=int(roster.persons.sum()))
    return {"population": table.groupby(roster.cell).sum(), "homes": table.groupby(home).sum()}, count


ref = pd.read_parquet(TARGETS)
assert len(ref) == 43598 and ref.index.is_unique and ref.m1_mask.sum() == 37877 and ref.m2_mask.sum() == 10770
published = ref.v8_rawh.gt(0)
assert published.sum() == 38327
ref.loc[published, OBSERVED] = ref.loc[published, OBSERVED].fillna(0)  # a blank class of a published cell is a zero
own = {}
for name, (_, path) in ARMS.items():
    present = pq.ParquetFile(path).schema_arrow.names  # the exported targets write 100m_Gitter, the cell files 100m-Gitter
    key = "ZENSUS100m" if "ZENSUS100m" in present else "GITTER_ID_100m"
    wanted = [c if c in present else c.replace("100m-Gitter", "100m_Gitter") for c in cy.SIZE_TARGET_COLUMNS]
    t = pq.read_table(path, columns=[key, *wanted]).to_pandas().set_index(key, verify_integrity=True)
    own[name] = t.reindex(ref.index)[wanted].to_numpy(float)
    assert np.isfinite(own[name]).all(), name
AREAS = {"all": np.ones(len(ref), bool), "ladder": ref.group_ladder.to_numpy(bool), "city": (ref.kreis == "03101").to_numpy(),
         "outside": (ref.kreis != "03101").to_numpy()}
square = pd.factorize(ref.ZENSUS1km)[0]
rng = np.random.default_rng(SEED)
weights = rng.multinomial(square.max() + 1, np.full(square.max() + 1, 1 / (square.max() + 1)), size=DRAWS).astype(np.float32)


def errors(cells):
    """Absolute error per cell for the additive measures; NaN where nothing is published."""
    sizes, persons = cells[MEMBERS].to_numpy(float), cells.persons.to_numpy(float)
    result = {
        "residents_published": np.abs(persons - ref.v8_rawp.where(ref.v8_rawp > 0).to_numpy(float)),
        "residents_target": np.abs(persons - ref.v8_p.to_numpy(float)),
        "households_target": np.abs(sizes.sum(1) - ref.v8_hi.to_numpy(float)),
        "sizes_published": np.abs(sizes - ref[OBSERVED].to_numpy(float, na_value=np.nan)).sum(1),
        f"sizes_target_{A}": np.abs(sizes - own[A]).sum(1), f"sizes_target_{B}": np.abs(sizes - own[B]).sum(1)}
    for i in range(6):
        result[f"size{i + 1}_published"] = np.abs(sizes[:, i] - ref[OBSERVED[i]].to_numpy(float, na_value=np.nan))
    result["size5plus_published"] = np.abs(sizes[:, 4:].sum(1) - ref[OBSERVED[4:]].to_numpy(float, na_value=np.nan).sum(1))
    return result


def denominators():
    obs = ref[OBSERVED].to_numpy(float, na_value=np.nan)
    d = {"residents_published": ref.v8_rawp.where(ref.v8_rawp > 0).to_numpy(float), "residents_target": ref.v8_p.to_numpy(float),
         "households_target": ref.v8_hi.to_numpy(float), "sizes_published": obs.sum(1),
         f"sizes_target_{A}": own[A].sum(1), f"sizes_target_{B}": own[B].sum(1), "size5plus_published": obs[:, 4:].sum(1)}
    return {**d, **{f"size{i + 1}_published": obs[:, i] for i in range(6)}}


def m1_draws(age, pub, residents, w):
    """cell_yardstick._m1 for many weightings at once."""
    out = np.empty(len(w))
    for i in range(0, len(w), 200):
        k = w[i:i + 200] * residents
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


totals, rows, receipts = denominators(), [], {}
arms = {name: aggregate(cache) for name, (cache, _) in ARMS.items()}
for phase in ("population", "homes"):
    cells = {}
    for name, (tables, count) in arms.items():
        table = tables[phase]
        outside = table[~table.index.isin(ref.index)]
        cells[name] = table.reindex(ref.index, fill_value=0)
        cells[name].to_parquet(OUT / f"cells_{name}_{phase}.parquet")
        receipts[f"{name} {phase}"] = {**count, "households_outside": int(outside[MEMBERS].sum().sum()), "persons_outside": int(outside.persons.sum()),
                                       "cells_with_wrong_household_count": int((cells[name][MEMBERS].sum(1) != ref.v8_hi).sum())}
    both = (cells[A].persons > 0) & (cells[B].persons > 0)
    err = {name: errors(c) for name, c in cells.items()}
    for area, inside in AREAS.items():
        # Additive measures: summed absolute error, and the same in percent of the reference.
        for measure, total in totals.items():
            valid = inside & np.isfinite(total)
            x, y = (np.nansum(err[n][measure][valid]) for n in (A, B))
            t = total[valid].sum()
            gap = np.bincount(square[valid], (err[B][measure] - err[A][measure])[valid], minlength=weights.shape[1])
            boot = weights @ gap
            rows.append(dict(phase=phase, area=area, measure=measure, cells=int(valid.sum()), reference=t, **{A: x, B: y},
                             **{f"{A}_percent": 100 * x / t, f"{B}_percent": 100 * y / t}, change=y - x,
                             low=np.percentile(boot, 2.5), high=np.percentile(boot, 97.5), change_percent=100 * (y - x) / x if x else np.nan,
                             better=int((err[B][measure] < err[A][measure] - 1e-9)[valid].sum()), worse=int((err[B][measure] > err[A][measure] + 1e-9)[valid].sum())))
        for measure in ("mean_age_years", "mean_size_percent"):
            mask = inside & both.to_numpy() & ref["m1_mask" if measure == "mean_age_years" else "m2_mask"].to_numpy(bool)
            r = ref[mask]
            value, draw = {}, {}
            for name in (A, B):
                c = cells[name][mask]
                if measure == "mean_age_years":
                    args = (c.age_sum / c.persons + 0.5).to_numpy(), r.observed_mean_age.to_numpy(float), r.v8_rawp.to_numpy(float)
                    value[name], draw[name] = cy._m1(*args)[0], m1_draws(*args, weights[:, square[mask]])
                else:
                    args = (c.persons / c[MEMBERS].sum(1)).to_numpy(), r.v8_mean.to_numpy(float), r.v8_rawh.to_numpy(float)
                    value[name], draw[name] = cy._m2(*args), m2_draws(*args, weights[:, square[mask]])
            d = draw[B] - draw[A]
            rows.append(dict(phase=phase, area=area, measure=measure, cells=int(mask.sum()), **value, change=value[B] - value[A],
                             low=np.percentile(d, 2.5), high=np.percentile(d, 97.5), change_percent=100 * (value[B] / value[A] - 1)))
result = pd.DataFrame(rows)
result.to_csv(OUT / "metrics.csv", index=False, float_format="%.6f")
(OUT / "receipts.json").write_text(json.dumps(receipts, indent=1))
pd.set_option("display.width", 250, "display.max_columns", 40, "display.max_rows", 200)
print(json.dumps(receipts, indent=1))
show = result[result.area.isin(["all", "ladder"])].drop(columns=["reference", "better", "worse"])
print(show.round(3).to_string(index=False))
