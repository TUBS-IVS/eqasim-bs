import pandas as pd,numpy as np
P=pd.read_pickle("corr_nat.pkl");d=pd.read_pickle("who2.pkl");S={"Baddeckenstedt":"3475","B6 Bergmuehle":"3419","A2 Peine":"3306","A2 east (Beienrode)":"3421"}
drv=set(d.p);r=[]
b=d[d.type!="inside"]
for k,z in S.items():
    u=set(b.p[b.st.str.contains(z)]);P["mod "+k]=P.pid.isin(u)
for kind,g in P.groupby("kind"):
    for k in S: r.append(dict(group=kind,persons=len(g),station=k,national=int(g["nat "+k].sum()),model=int(g["mod "+k].sum()),both=int((g["nat "+k]&g["mod "+k]).sum())))
r=pd.DataFrame(r);r["model_minus_national"]=r.model-r.national;print(r.to_string(index=False));r.to_csv("corridor_compare.csv",index=False)
f=P[P.kind=="far commuter (gate drawn)"];f=f.assign(l=pd.read_csv("ic.csv.gz",dtype={"ars5":str}).assign(pid=lambda x:x.person_id-16).set_index("pid").ars5.reindex(f.pid).str[:2].values)
print(f.groupby("l")[["nat Baddeckenstedt","mod Baddeckenstedt","nat A2 Peine","mod A2 Peine"]].sum().astype(int).assign(n=f.groupby("l").size()).sort_values("n",ascending=False).head(9))
a=pd.read_csv("anchors.csv.gz");c=a[(a["kind"]=="road")&(a["mode"]=="car")];print("portal car stays",len(c));g=pd.read_csv("gates.csv").set_index("gate_id");print(c.gate_id.value_counts().head(14).rename(lambda i:f"{i} {g.road_class[i]} {g.x[i]/1000:.0f},{g.y[i]/1000:.0f}").to_dict());print("by class",c.gate_id.map(g.road_class).value_counts().to_dict())
