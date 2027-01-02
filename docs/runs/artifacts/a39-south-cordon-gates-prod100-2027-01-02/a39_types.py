import pickle,pandas as pd,numpy as np
d,ic,c,t=pickle.load(open("a39.pkl","rb"));N,L=pickle.load(open("cold.pkl","rb"))
# gate links: start/end links whose end lies at the edge of the cut network for persons flagged outside -> use motorway/trunk/primary starts used by >=150 legs of outside persons
out=d[d.out=="true"];cnt=pd.concat([out.s,out.e]).value_counts();g={i for i,k in cnt.items() if k>=60 and L[i]["a"].get("osm:way:highway") in("motorway","trunk","primary","secondary")}
d["gate_s"]=d.s.isin(g);d["gate_e"]=d.e.isin(g);d["type"]=np.select([d.gate_s&d.gate_e,d.gate_s|d.gate_e],["gate-gate","gate-inside"],"inside")
C={"3476":("Binder",16360),"3475":("Baddeckenstedt",25846),"3474":("Osterlinde",26018),"3473":("Lichtenberg",31289),"3472":("Lebenstedt",29784),"3471":("Uefingen",38335),"3470":("Thiede",45670),"3335":("Rueningen",53374),"3427":("A36 Floethe",24623),"3419":("B6 Bergmuehle",13722),"3484":("A2 Watenb",70990),"3306":("A2 Peine",66225)}
for z,(n,k) in C.items():
    x=d[d.st.str.contains(z)];print(f"{n:16s} light count {k:6d} model {len(x):6d} excess {len(x)-k:6d}",pd.crosstab(x.g,x.type).to_dict("index"))
x=d[d.st.str.contains("3475")];print("gate links at Baddeckenstedt",pd.concat([x.s[x.gate_s],x.e[x.gate_e]]).value_counts().head(14).rename(lambda i:f"{i} {[round(v/1000) for v in N[L[i]['from']]]}").to_dict())
d.to_pickle("who2.pkl")
