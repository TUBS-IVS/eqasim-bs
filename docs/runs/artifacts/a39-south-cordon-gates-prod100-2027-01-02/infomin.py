"""Trial of information minimisation (van Zuylen and Willumsen 1980): w = w0 * product of the factors of the stations on the way.
Adjustable: trips over the border of the region and seeded through traffic. Trips inside the region stay fixed."""
import pandas as pd,numpy as np
t=pd.read_csv("a39_decomposition.csv",dtype={"z":str}).set_index("z");cnt=t["count"]
d=pd.read_pickle("who2.pkl");h=pd.to_numeric(d.dep.str[:2],errors="coerce").fillna(0);d=d[h<24]
Z=list(cnt.index);ix={z:i for i,z in enumerate(Z)}
d["key"]=d.st.str.split().map(lambda s:tuple(sorted({ix[q[:4]] for q in s if q[:4] in ix})))
d["in_z"]=np.where(d.gate_s,(d.ex//5000).astype(int).astype(str)+"_"+(d.ey//5000).astype(int).astype(str),(d.sx//5000).astype(int).astype(str)+"_"+(d.sy//5000).astype(int).astype(str))
d["gate"]=np.where(d.gate_s,d.s,np.where(d.gate_e,d.e,"-"));d["grp"]=np.where(d.g!="resident","in",np.where(d.type=="inside","r_in","r_out"))
def prior(att,car):
    w=np.where(d.grp=="in",att,car)
    g=d.assign(w=w,adj=d.type!="inside").groupby(["adj","grp","gate","key"],observed=True).w.sum().reset_index();return g
TH=pd.read_csv("through.csv",dtype=str).fillna("");A39S={"3476","3475","3474","3473","3472","3471","3470","3335"}
def through(seed):
    r=[]
    for x in TH.itertuples():
        s=set(x.stations.split());s=s|(A39S if len(s&A39S)>=3 else set());s=(s-{"3419"}) if len(s&A39S)>=3 else s
        if {"3484","3485"}&s: s|={"3484","3485","3486","3306","3487"} if "A2 west" in (x[1],x[2]) or "A7 north" in(x[1],x[2]) else set()
        k=tuple(sorted(ix[q] for q in s if q in ix))
        if k: r.append(dict(adj=True,grp="through",gate=x[1]+" > "+x[2],key=k,w=seed))
    return pd.DataFrame(r)
def solve(g,use,it=300):
    K=g.key.values;M=np.zeros((len(Z),len(g)),bool)
    for j,k in enumerate(K): M[list(k),j]=True
    w0=g.w.values.astype(float);adj=g.adj.values;X=np.ones(len(Z));w=w0.copy()
    for _ in range(it):
        for a in use:
            v=w[M[a]].sum();va=w[M[a]&adj].sum();need=cnt.iloc[a]-(v-va)
            f=np.clip(need/va,.05,20) if va>0 and need>0 else .05 if va>0 else 1
            w[M[a]&adj]*=f;X[a]*=f
    return w,M@w
def err(v,s): return 100*np.abs(v[s]/cnt.values[s]-1).mean()
al=np.arange(len(Z))
for nm,att,car,seed in(("run as it is, no through traffic",1,1,0),("attendance and car share corrected, no through traffic",33547/68630,41.2944/51.5838,0),("attendance and car share corrected, with through traffic",33547/68630,41.2944/51.5838,1000)):
    g=prior(att,car);g=pd.concat([g,through(seed)],ignore_index=True) if seed else g
    w1,v1=solve(g,[],0);w,v=solve(g,al);loo=[solve(g,[a for a in al if a!=i],60)[1][i] for i in al];loo=np.array(loo)
    print("==",nm);print(" mean abs deviation: before %.0f %%, fitted %.0f %%, left-out station %.0f %%"%(err(v1,al),err(v,al),100*np.abs(loo/cnt.values-1).mean()))
    print(pd.DataFrame(dict(before=w1,after=w)).groupby(g.grp).sum().round(0).to_string())
q=g.assign(before=w1,after=w);b=q[q.grp.isin(["in","r_out"])].groupby("gate")[["before","after"]].sum();import pickle;N,L=pickle.load(open("cold.pkl","rb"));b["where"]=[f"{L[i]['a'].get('osm:way:highway')} {N[L[i]['from']][0]/1000:.0f},{N[L[i]['from']][1]/1000:.0f}" if i in L else "route leaves at an unlisted road" for i in b.index];print(b.sort_values("before",ascending=False).head(14).round(0).to_string());print(q[q.grp=="through"][["gate","before","after"]].round(0).sort_values("after",ascending=False).head(10).to_string())
pd.DataFrame(dict(station=t.name,road=t.road,count=cnt,before=v1,after=v,left_out=loo)).round(0).to_csv("infomin_trial.csv")
