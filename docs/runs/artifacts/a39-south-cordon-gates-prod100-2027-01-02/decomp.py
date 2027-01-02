import pandas as pd,numpy as np
d=pd.read_pickle("who2.pkl");R="../bast-count-comparison-prod100-2026-12-08/"
v=pd.read_csv(R+"verdict_prod100_cold_20261205.csv",dtype={"DZ_Nr":str}).dropna(subset=["count_kfz"]).set_index("DZ_Nr");cnt=v.count_kfz-v.count_sv
e=d.assign(z=d.st.str.split()).explode("z").dropna(subset=["z"]);e["z"]=e.z.str[:4];e=e[e.z.isin(cnt.index)];e["h"]=pd.to_numeric(e.dep.str[:2],errors="coerce").fillna(0);e=e[e.h<24]
e["k"]=np.select([e.g!="resident",e.type!="inside"],["incommuter","resident over the border"],"resident inside")
t=e.groupby(["z","k"]).size().unstack(fill_value=0);t["count"]=cnt;t["name"]=v.DZ_Name;t["road"]=v.road
t["run"]=t.incommuter+t["resident over the border"]+t["resident inside"]
t["attend"]=t.run-t.incommuter*(1-33547/68630)
t["attend_car"]=t.attend-(t["resident inside"]+t["resident over the border"])*(1-41.2944/51.5838)
for c in("run","attend","attend_car"): t["d_"+c]=(100*(t[c]/t["count"]-1)).round(0)
print(t.sort_values(["road"])[["name","road","count","incommuter","resident over the border","resident inside","run","d_run","d_attend","d_attend_car"]].to_string())
for r in("A39","A2 "): 
    s=t[t.road.str.strip()==r.strip()];print(r,(s.run.sum()/s["count"].sum()-1).round(2),(s.attend.sum()/s["count"].sum()-1).round(2),(s.attend_car.sum()/s["count"].sum()-1).round(2))
t.to_csv("a39_decomposition.csv")
