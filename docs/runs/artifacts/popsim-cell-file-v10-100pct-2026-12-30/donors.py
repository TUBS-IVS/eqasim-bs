"""Second look at the two runs (read only). Part "donors": drawn donor households before the swap. Part "people": final populations."""
import glob, os, pickle, re, sys
import numpy as np, pandas as pd
R = os.path.expanduser("~/runs/popsim_cells_v10_20261230"); W = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
if sys.argv[1] == "donors":
    tot = 0; same = {"batch": 0, "kreis": 0, "1 km square": 0, "100 m cell": 0}
    keys = {"batch": ["H_ID"], "kreis": ["KREIS", "H_ID"], "1 km square": ["ZENSUS1km", "H_ID"], "100 m cell": ["ZENSUS100m", "H_ID"]}
    for b in sorted(glob.glob(f"{R}/v10_on/{W}/batch_*")):
        n = os.path.basename(b)
        x = pd.read_csv(f"{R}/v8_on/{W}/{n}/output/final_expanded_household_ids.csv")
        y = pd.read_csv(f"{b}/output/final_expanded_household_ids.csv")
        assert len(x) == len(y); tot += len(x)
        for name, k in keys.items():
            both = pd.concat([x.groupby(k).size(), y.groupby(k).size()], axis=1).fillna(0)
            same[name] += int(both.min(axis=1).sum())
    print("households drawn:", tot)
    for name, v in same.items():
        print(f"   the same donor household in the same {name}: {v} ({100 * v / tot:.2f} %)")
else:
    out = {}
    for arm in ("v8_on", "v10_on"):
        f = glob.glob(f"{R}/{arm}/cache/braunschweig.popsim.stage__*.p"); assert len(f) == 1, f
        d = pickle.load(open(f[0], "rb"))
        if arm == "v8_on":
            print("columns:", list(d.columns))
        age = pd.to_numeric(d.age)
        row = {"persons": len(d), "households": d.household_id.nunique(), "below 18": int((age < 18).sum()), "65 and more": int((age >= 65).sum())}
        for c in d.columns:
            if d[c].dtype == bool:
                row[c] = int(d[c].sum())
        out[arm] = row
        donor = [c for c in d.columns if re.search(r"H_ID|seed|donor|source|mid", c, re.I)]
        h = d.drop_duplicates("household_id")
        g = h.ZENSUS100m.str.extract(r"N(\d+)E(\d+)").astype(int) // 1000
        h = h.assign(square=g[0].astype(str) + "_" + g[1].astype(str))
        out[arm + " donors"] = (h, donor)
    print(pd.DataFrame({a: out[a] for a in ("v8_on", "v10_on")}).assign(diff=lambda t: t.v10_on - t.v8_on).to_string())
    (a, donor), (b, _) = out["v8_on donors"], out["v10_on donors"]
    assert "H_ID" in donor, donor  # the id of the seed household
    for c in ("H_ID",):
        for name, k in (("region", [c]), ("1 km square", ["square", c]), ("100 m cell", ["ZENSUS100m", c])):
            both = pd.concat([a.groupby(k).size(), b.groupby(k).size()], axis=1).fillna(0)
            print(f"   after the swap, same {c} in the same {name}: {int(both.min(axis=1).sum())} of {len(a)} ({100 * both.min(axis=1).sum() / len(a):.2f} %)")
