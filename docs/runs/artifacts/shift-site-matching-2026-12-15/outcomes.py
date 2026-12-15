"""Aggregate reporting-day comparisons and realised reservation counts, without person records."""

import os
from pathlib import Path

import pandas as pd

old = Path(os.environ["OLD"])
rows = []
all_sites = []
for arm in ("archive", "pr792", "peine", "optimal"):
    base = old / "eqasim-data/output_bs_100pct_allfeat_popsim" if arm == "archive" else Path(arm) / "output"
    places = pd.read_csv(base / "analysis/work_time_classes_vs_srv/places.csv", comment="#")
    rows.append(
        places[
            (places.site_id == "klinikum_peine") & (places.work_time_class == "early") & places.judged
        ].assign(arm=arm)
    )
    if arm not in ("peine", "optimal"):
        continue
    res = pd.read_csv(Path(arm) / "reservations.csv")
    assert (res.drawn <= res.reserved).all() and (res.paired <= res.drawn).all()
    res["covered"] = ~res.cell.str.startswith("03103")
    res["band"] = res.cell.str.split("|", regex=False).str[1].astype(int)
    res["arm"] = arm
    all_sites.append(res)
pin = pd.concat(rows)[
    [
        "arm",
        "grouping",
        "n_residents_at_work",
        "n_residents_at_work_class",
        "share_class",
        "comparison",
        "n_background_at_work",
        "background_share_class",
    ]
]
print(pin.to_string(index=False))
assert len(pin) == 4
pin.to_csv("peine.csv", index=False)
a = pd.concat(all_sites)


def totals(df, keys):
    return df.groupby(keys)[["reserved", "drawn", "paired"]].sum()


print(totals(a, ["arm", "shift_class"]))
vw = a[(a.site_id == "vw_wolfsburg_stammwerk") & (a.shift_class == "late")]
print(totals(vw, ["arm", "covered"]))
print(totals(vw[vw.covered], ["arm", "band"]))
records = totals(a, ["arm", "site_id", "shift_class"]).reset_index()
records.to_csv("reservations.csv", index=False)
delta = records.pivot(index=["site_id", "shift_class"], columns="arm", values="paired").fillna(0)
change = delta.optimal - delta.peine
print("deltas", (change < 0).sum(), (change == 0).sum(), (change > 0).sum(), change.sum())
print(change.nsmallest(4))
