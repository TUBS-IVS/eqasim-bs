"""Report household sizes in newly occupied cells and on common targets, after the decision checks.

Run with Python in the eqasim environment. Pass the control run root and the published
100 m file used by evaluate_arms.py. The pickle files must be trusted stage outputs.
Print one aggregate CSV. The modelled mean age uses completed years plus 0.5.
"""

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(sys.argv[1])
CELL = "ZENSUS100m"
ARMS = ("prev_off", "prev_on", "new_off", "new_on")
PUBLISHED = ["GITTER_ID_100m", "Einwohner_Bevoelkerungszahl_100m-Gitter",
             "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter",
             "DurchschnHHGroesse_Durchschn_Haushaltsgroesse_100m-Gitter",
             "Durchschnittsalter_Durchschnittsalter_100m-Gitter"]


def targets(arm):
    frame = pd.read_parquet(ROOT / f"exact_targets_{arm}.parquet").set_index(CELL, verify_integrity=True)
    names = sorted(c for c in frame if "Groesse_des_privaten_Haushalts" in c and "Insgesamt" not in c)
    assert [c[0] for c in names] == list("123456")
    return frame[names].astype(float)


def population(arm, ids):
    path, = (ROOT / arm / "cache").glob("braunschweig.popsim.stage__*.p")
    with path.open("rb") as stream:
        people = pickle.load(stream)[[CELL, "household_id", "age"]]
    assert people[CELL].isin(ids).all() and people.notna().all().all()
    households = people.groupby("household_id")
    assert households[CELL].nunique().max() == 1
    counts = pd.crosstab(households[CELL].first(), households.size().clip(upper=6))
    counts = counts.reindex(index=ids, columns=range(1, 7), fill_value=0)
    cells = people.groupby(CELL)
    return (counts.to_numpy(), cells.size().reindex(ids, fill_value=0),
            cells.age.sum().reindex(ids, fill_value=0))


old, new = targets("prev_off"), targets("new_off")
assert old.index.difference(new.index).empty and new.index.difference(old.index).empty
new = new.loc[old.index]
published = pd.read_parquet(sys.argv[2], columns=PUBLISHED).set_index(PUBLISHED[0]).loc[old.index]
published.columns = ["residents", "households", "mean_size", "mean_age"]
data = {arm: population(arm, old.index) for arm in ARMS}
occupied = {arm: n > 0 for arm, (_, n, _) in data.items()}
for name in ("prev", "new"):
    assert occupied[name + "_off"].equals(occupied[name + "_on"])
added = ~occupied["prev_on"] & occupied["new_on"]
common = occupied["prev_on"] & occupied["new_on"]
m2 = (common & (published.households >= 15) & (published.mean_size > 0) & (published.mean_age > 0)
      & (published.residents - published.households * published.mean_size <= 10))
groups = {"all": np.ones(len(old), bool), "newly_occupied": added, "other": ~added, "m2": m2}
rows = []
for arm, (sizes, persons, ages) in data.items():
    exact = old if arm.startswith("prev") else new
    for group, mask in groups.items():
        h = int(sizes[mask].sum())
        p = int(persons[mask].sum())
        target = exact.loc[mask].to_numpy()
        absolute = np.abs(sizes[mask] - target).sum()
        reference = new.loc[mask].to_numpy()
        rows.append(dict(arm=arm, group=group, cells=int(mask.sum()), households=h, persons=p,
                         persons_per_household=p / h if h else None,
                         model_mean_age_years=ages[mask].sum() / p + 0.5 if p else None,
                         own_target=target.sum(), own_abs_error=absolute,
                         own_wape_percent=100 * absolute / target.sum() if target.sum() else None,
                         v8_wape_percent=100 * np.abs(sizes[mask] - reference).sum() / reference.sum()))
pd.DataFrame(rows).to_csv(sys.stdout, index=False, float_format="%.9f")
