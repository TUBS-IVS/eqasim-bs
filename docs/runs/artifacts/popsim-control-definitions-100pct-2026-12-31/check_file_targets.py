"""Per batch: do the new 100 m targets add up to the household and owner/renter totals? usage: check_file_targets.py WORK_FOLDER..."""
import glob, os, sys
import pandas as pd
for w in sys.argv[1:]:
    ds = sorted(d for d in glob.glob(w + "/**/batch_*", recursive=True) if os.path.isdir(d))
    fr = []
    for d in ds:
        f = [p for p in glob.glob(d + "/**/*.csv", recursive=True) if "100m" in os.path.basename(p).lower() and "control_totals" in os.path.basename(p).lower()]
        fr += [pd.read_csv(p) for p in f[:1]]
    t = pd.concat(fr, ignore_index=True)
    hh = next(c for c in t if c.startswith("Insgesamt_Haushalte_Groesse"))
    s = [c for c in t if c.startswith("building_type_surroundings")]; ten = [c for c in t if "Tenure_surroundings" in c]
    print(w.split("/")[-3:], len(ds), "batches", len(t), "cells", "NaN", int(t[s + ten + [hh]].isna().sum().sum()))
    print(t[[hh] + s + ten].sum().to_string())
    print("cells: class sum != households", int((t[s].sum(axis=1) != t[hh]).sum()), "both classes > 0", int((t[s] > 0).all(axis=1).sum()))
    for c in s:
        side = c.split("surroundings_")[1]; o = [x for x in ten if side.split("_")[0] in x.split("surroundings_")[1]]
        print(side, "tenure cells outside the class:", int(((t[o].sum(axis=1) > 0) & (t[c] == 0) & (t[hh] > 0)).sum()))
