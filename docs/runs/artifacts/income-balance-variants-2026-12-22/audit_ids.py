"""Recount every control for saved assignments (per-district runs). Aggregates only."""
import pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
from braunschweig.popsim.control_groups import evaluate_expression
prepared, out = Path(sys.argv[1]), Path(sys.argv[2]); variants = sys.argv[3:]
P = pickle.load(open(prepared / "prepared.pkl", "rb"))
slots, ars, hh, pp, controls, crosswalk = (P[k] for k in ("slots", "ars", "hh", "pp", "controls", "crosswalk"))
per_donor = {}
for (level, table), part in controls.groupby(["geography", "seed_table"]):
    source = hh if table == "households" else pp
    hits = pd.DataFrame({r.control_field: np.asarray(evaluate_expression(r.expression, source), dtype=np.int64) for r in part.itertuples()})
    per_donor[(level, table)] = hits.groupby(source.H_ID.to_numpy()).sum()
codes = sorted(ars.unique())
for v in variants:
    changed = comparisons = moved = 0; missing = []
    for code in codes:
        f = out / f"{v}_{code}_ids.npy"
        if not f.exists():
            missing.append(code); continue
        keep = (ars == code).to_numpy(); sub = slots[keep]; new = np.load(f, allow_pickle=True)
        assert len(new) == len(sub)
        moved += int((sub.H_ID.to_numpy() != new).sum())
        geo = {"KREIS": sub.ZENSUS100m.map(crosswalk).to_numpy(), "ZENSUS100m": sub.ZENSUS100m.to_numpy(), "ZENSUS1km": sub.ZENSUS1km.to_numpy()}
        for (level, table), table_hits in per_donor.items():
            old = table_hits.reindex(sub.H_ID.to_numpy()).groupby(geo[level]).sum()
            fresh = table_hits.reindex(new).groupby(geo[level]).sum()
            assert old.index.equals(fresh.index)
            changed += int((old.to_numpy() != fresh.to_numpy()).sum()); comparisons += int(old.size)
    print(f"AUDIT {v}: {changed} changed of {comparisons} counts, {moved} slots with another donor, districts missing {missing}")
