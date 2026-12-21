"""Per-district fit of the own-workplace cells on the solve geography (sum over batches). Aggregates only."""
import sys
from pathlib import Path
import pandas as pd
work = Path(sys.argv[1])
targets, realised = [], []
for b in sorted(work.glob("batch_*")):
    t = pd.read_csv(b / "data/control_totals_KREIS.csv", dtype={"KREIS": str})
    own = [c for c in t if c.startswith("own_work_by_status_")]
    targets.append(t[["KREIS", *own]])
    hh = pd.read_csv(b / "output/synthetic_households.csv", usecols=["H_ID", "KREIS"], dtype={"KREIS": str})
    seed = pd.read_csv(b / "data/seed_persons.csv", usecols=["H_ID", "HP_ALTER", "own_work_by_status"])
    seed = seed.loc[seed.HP_ALTER >= 14]
    per = seed.merge(hh, on="H_ID")  # one row per placed person
    realised.append(per.groupby(["KREIS", "own_work_by_status"]).size().unstack(fill_value=0))
T = pd.concat(targets).assign(KREIS=lambda d: d.KREIS.str.zfill(5)).groupby("KREIS").sum()
T.columns = [c.removeprefix("own_work_by_status_").removesuffix("_KREIS") for c in T]
R = pd.concat(realised).fillna(0); R.index = R.index.astype(str).str.zfill(5); R = R.groupby(level=0).sum().reindex(columns=T.columns, fill_value=0)
rows = []
for stem in ("full_time", "part_time", "marginal", "apprentice"):
    for week in ("core", "edge"):
        o, n = f"{stem}_{week}_own", f"{stem}_{week}_other"
        if o not in T:
            continue
        for k in T.index:
            t = T.at[k, o] / (T.at[k, o] + T.at[k, n]); r = R.at[k, o] / (R.at[k, o] + R.at[k, n])
            rows.append(dict(cell=f"{stem}_{week}", kreis=k, target=100 * t, realised=100 * r, dev=100 * (r - t)))
f = pd.DataFrame(rows)
print(f.groupby("cell").dev.agg(lambda s: s.abs().max()).round(3).to_string())
tot = pd.DataFrame({"target": T.sum(), "realised": R.sum()})
tot["rel_err_pct"] = 100 * (tot.realised / tot.target - 1)
print(tot.round(3).to_string())
