"""Read-only: uncut trips of the synthesis against counting rules on the cut trips of output_trips."""
import sys
import pandas as pd
A = sys.argv[1]; m = A + "/matsim_output/"
pre = A + "/braunschweig_100pct_allfeat_popsim_"
p = pd.read_csv(m + "output_persons.csv.gz", sep=";", usecols=["person", "isOutside", "subpopulation"], dtype=str, keep_default_na=False)
res = p[p.subpopulation == ""]; fl = set(res.loc[res.isOutside.str.lower() == "true", "person"]); rs = set(res.person)
print(open(pre + "trips.csv").readline().strip())
u = pd.read_csv(pre + "trips.csv", sep=";", dtype={"person_id": str}); u = u[u.person_id.isin(rs)]
t = pd.read_csv(m + "output_trips.csv.gz", sep=";", usecols=["person", "main_mode", "start_activity_type", "end_activity_type"], dtype=str); t = t[t.person.isin(rs)]
so, eo = t.start_activity_type == "outside", t.end_activity_type == "outside"
rules = {"all rows": so | True, "mode != outside": t.main_mode != "outside", "one real end": ~(so & eo)}
truth = u.groupby("person_id").size()
for name, ids in (("flagged", fl), ("not flagged", rs - fl), ("all", rs)):
    print(f"\n{name}: n={len(ids)} uncut trips/person {truth.reindex(list(ids)).fillna(0).mean():.4f}")
    for r, keep in rules.items():
        c = t[keep].groupby("person").size().reindex(list(ids)).fillna(0)
        d = c - truth.reindex(list(ids)).fillna(0)
        print(f"  {r:16s} {c.mean():.4f}  exact {100*(d==0).mean():.1f} %  too many {100*(d>0).mean():.1f} %  too few {100*(d<0).mean():.1f} %")
tf, uf = t[~(so & eo) & t.person.isin(fl)], u[u.person_id.isin(fl)]
mc = "mode" if "mode" in uf else None
if mc: print("\nuncut modes (initial) flagged", uf[mc].value_counts(normalize=True).mul(100).round(1).to_dict())
print("rule 'one real end' final modes flagged", tf.main_mode.value_counts(normalize=True).mul(100).round(1).to_dict())
al = t[~(so & eo)]
print("ALL residents, rule one real end: trips/person", round(len(al) / len(rs), 4), al.main_mode.value_counts(normalize=True).mul(100).round(2).to_dict())
