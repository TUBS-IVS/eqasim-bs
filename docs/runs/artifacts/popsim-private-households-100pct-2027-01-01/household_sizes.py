"""Households and persons by household size, the three runs against the census. Written after the verdict; it judges nothing.

    python -B household_sizes.py RUN_ROOT HOUSEHOLDS_CSV PERSONS_ZIP OUT.csv    (from an eqasim-bs checkout, PYTHONPATH=.)

RUN_ROOT        holds the finished runs a, a2 and b and their unrounded targets; reads trusted files of these runs only
HOUSEHOLDS_CSV  census table 5000H-2001, households by size (data record zensus2022_households_size)
PERSONS_ZIP     census table 1000A-3082, persons by size of their household (data record zensus2022_age_sex_size)

OUT.csv has one row per county and size (6 = six and more) and the same rows for the region. Official numbers are the published totals of
the municipalities, added up. The size of a model household is the number of its persons, its county the one of its cell in PopulationSim.
households_target_ARM are the unrounded targets of the run; those of a2 equal those of a (check_targets.py).
"""
import io
import pickle
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd

from braunschweig.data.census import households_size_age as table

KREISE = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
WORK = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
CODES = dict(zip(table.HSHGR2_SIZE, range(1, 7)))
OF_THE_COUNTIES = re.compile(rb";(?:%s)\d{7};" % "|".join(KREISE).encode())


def official(handle, name, path):
    """Published value per county and size: total over every other attribute of the table."""
    text = handle.readline() + b"".join(line for line in handle if OF_THE_COUNTIES.search(line))
    rows = pd.read_csv(io.BytesIO(text), sep=";", dtype=str, encoding="utf-8-sig")
    attributes = {rows[f"{i}_variable_code"].iat[0]: f"{i}_variable_attribute_code" for i in range(2, 5) if f"{i}_variable_code" in rows}
    size = rows[attributes.pop("HSHGR2")]
    total = rows[list(attributes.values())].isna().all(axis=1)
    rows = rows.assign(county=rows["1_variable_attribute_code"].str[:5], size=size.map(CODES))[total & size.notna()].astype({"size": int})
    municipalities = rows["1_variable_attribute_code"].nunique()
    assert len(rows) == 6 * municipalities and sorted(rows.county.unique()) == KREISE and not rows.value.eq(table.NOT_PUBLISHED).any(), path
    hidden = rows[rows.value == table.PUBLISHED_ZERO].groupby("size").size().to_dict()
    print(f"{name}: {municipalities} municipalities; shown as '-' (nobody, or one or two) per size: {hidden}")
    return rows.assign(**{name: table._parse_value(rows.value, rows.value_q, path)}).groupby(["county", "size"])[name].sum()


def modelled(run):
    """Households and persons per county and size in the finished population of a run."""
    stage = list((run / "cache").glob("braunschweig.popsim.stage__*.p"))
    walk = pd.concat([pd.read_csv(p, dtype=str) for p in sorted((run / WORK).glob("batch_*/data/geo_cross_walk.csv"))])
    assert len(stage) == 1 and walk.ZENSUS100m.is_unique
    with stage[0].open("rb") as handle:
        people = pickle.load(handle)[["household_id", "ZENSUS100m"]]
    homes = people.groupby("household_id", sort=False).ZENSUS100m.agg(["size", "first"])
    print(f"{run.name}: {len(homes)} households, {len(people)} persons, largest household {homes['size'].max()}")
    county_of = walk.set_index("ZENSUS100m").KREIS.str.zfill(5)
    county = homes["first"].map(county_of)
    assert county.isin(KREISE).all()
    groups = homes["size"].groupby([county.rename("county"), homes["size"].clip(upper=6).rename("size")])
    result = pd.DataFrame({f"households_{run.name}": groups.size(), f"persons_{run.name}": groups.sum()})
    if run.name != "a2":
        target = pd.read_parquet(run.parent / f"exact_targets_{run.name}.parquet").set_index("ZENSUS100m")
        target = target[sorted(c for c in target if re.match(r"^[1-6]_Person", c))].set_axis(range(1, 7), axis=1)
        target = target.groupby(target.index.map(county_of)).sum().rename_axis("county").rename_axis("size", axis=1).stack()
        result[f"households_target_{run.name}"] = target.round(1)
    return result


root, households_csv, persons_zip, out = Path(sys.argv[1]), *sys.argv[2:]
with open(households_csv, "rb") as plain:
    parts = [official(plain, "households_census", households_csv)]
with zipfile.ZipFile(persons_zip) as archive, archive.open(archive.namelist()[0]) as packed:
    parts.append(official(packed, "persons_census", persons_zip))
result = pd.concat([*parts, *(modelled(root / arm) for arm in ("a", "a2", "b"))], axis=1)
assert len(result) == 48 and result.notna().all().all()
result = result.astype({c: int for c in result if "target" not in c})
region = pd.concat({"region": result.groupby(level="size").sum()}, names=["county"])
result = pd.concat([region, result])
result.to_csv(out, lineterminator="\n", float_format="%.1f")
print(result.loc["region"].to_string())
for smallest in (5, 6):
    large = result[result.index.get_level_values("size") >= smallest].groupby(level="county").sum()
    for kind in ("households", "persons"):
        gap = large[[f"{kind}_{arm}" for arm in ("a", "a2", "b")]].sub(large[f"{kind}_census"], axis=0)
        print(f"{kind}, {smallest} persons and more, run minus census: region {gap.loc['region'].to_dict()} | "
              f"absolute, summed over the counties {gap.drop('region').abs().sum().to_dict()}")
