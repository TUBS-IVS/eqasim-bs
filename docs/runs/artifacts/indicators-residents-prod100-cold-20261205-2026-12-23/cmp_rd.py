"""Read-only: long table of the former against the corrected resident definition, and the report counts. Argument: the
folder that holds indicators_mb18/stage and indicators_rd/stage (a fixed path in the script as run).

Corrected after the recorded run: a row that only one table has is never "same". The script as run counted it as same
when its value was empty and so listed US04 as identical, which has one such row more (a grid cell). TS01, TS02, TS03 and
TS05 have none: they are identical in every row with and without the correction."""
import json, sys, pandas as pd
b=sys.argv[1].rstrip("/")+"/"
rd=lambda d: pd.read_csv(b+d+"/stage/indicators_long.csv.gz",keep_default_na=False,low_memory=False,dtype={"zone_id":str,"qualifier":str})
a,c=rd("indicators_mb18"),rd("indicators_rd")
for x in (a,c): x["value"]=pd.to_numeric(x["value"],errors="coerce")
K=["indicator_id","qualifier","zone_system","zone_id","group_dimension","group_value"]
m=a[K+["value"]].merge(c[K+["value"]],on=K,how="outer",suffixes=("_old","_new"),indicator=True)
m["same"]=(m.value_old-m.value_new).abs()<=1e-9*m.value_old.abs().clip(lower=1)
m.loc[m.value_old.isna()&m.value_new.isna()&(m._merge=="both"),"same"]=True
g=m.groupby("indicator_id").agg(rows=("same","size"),same=("same","sum"),new=("_merge",lambda s:(s=="right_only").sum()),gone=("_merge",lambda s:(s=="left_only").sum()))
print("identical indicators:",list(g[(g.rows==g.same)].index)); print(g[g.rows!=g.same].to_string())
print("gone:",m[m._merge=="left_only"].groupby(["indicator_id","qualifier"]).size().to_dict() if (m._merge=="left_only").any() else None)
s=m[(m.zone_system=="study_area")&(m.group_dimension=="all")&(~m.indicator_id.isin(["MB18","CI13"]))&(m.same==False)]
print(s[["indicator_id","qualifier","value_old","value_new"]].round(3).to_string(index=False))
r=json.load(open(b+"indicators_rd/stage/indicators_report.json"))["counts"]
print({k:v for k,v in r.items() if "resident" in k or "home" in k or "persons" in k or "mb18" in k})
