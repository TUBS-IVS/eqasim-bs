import pandas as pd
R="../bast-count-comparison-prod100-2026-12-08/"  # relative to this folder
a=pd.read_csv("assign57.csv",dtype={"link":str,"station":str});a=a[a.station!="-"]
p=a.pivot_table(index="station",columns="field",values="volume_sample_scaled",aggfunc="sum",fill_value=0)
v=pd.read_csv(R+"verdict_prod100_cold_20261205.csv",dtype={"DZ_Nr":str}).set_index("DZ_Nr")
t=v[["DZ_Name","road","count_kfz","count_sv","model_kfz","model_sv"]].join(p);t["model_car"]=t.model_kfz-t.model_sv
t["count_light"]=t.count_kfz-t.count_sv
for c in "PF": t[c]=t[c].fillna(0)
t["car_change_F_vs_P"]=t.F-t.P;t["est_kfz"]=t.model_kfz+t.F-t.P
t["dev_now_pct"]=100*(t.model_kfz/t.count_kfz-1);t["dev_est_pct"]=100*(t.est_kfz/t.count_kfz-1)
t.round(1).to_csv("assignment_station_effect.csv");x=t[t.road.astype(str).str.contains("A")|t.DZ_Name.str.contains("A2")].dropna(subset=["count_kfz"]).sort_values("road")
print(x[["DZ_Name","road","count_kfz","model_kfz","model_sv","model_car","P","F","est_kfz","dev_now_pct","dev_est_pct"]].round(0).to_string())
y=t.dropna(subset=["count_kfz"]);print("corr P vs model_car",y.P.corr(y.model_car),"sum",y.P.sum()/y.model_car.sum())
