"""Corridor of external commuters on the nationwide network (fastest free-flow way) against the corridor in the simulated plans."""
import numpy as np,pandas as pd,sys
from scipy.sparse import csr_matrix;from scipy.sparse.csgraph import dijkstra,connected_components;from scipy.spatial import cKDTree
z=np.load("gnet.npz");xy,a,b,c=z["xy"],z["a"],z["b"],z["c"]
box=(xy[:,0]>100000)&(xy[:,0]<1100000)&(xy[:,1]>5150000)&(xy[:,1]<6200000);keep=box[a]&box[b];a,b,c=a[keep],b[keep],c[keep]
n=len(xy);o=np.lexsort((c,b,a));a,b,c=a[o],b[o],c[o];f=np.r_[True,(a[1:]!=a[:-1])|(b[1:]!=b[:-1])];G=csr_matrix((c[f],(a[f],b[f])),shape=(n,n))
_,lab=connected_components(G,directed=True,connection="strong");big=np.flatnonzero(lab==np.bincount(lab).argmax());T=cKDTree(xy[big]);snap=lambda p:big[T.query(p)[1]]
S={"Baddeckenstedt":(582660,5774850),"B6 Bergmuehle":(580860,5773630),"A2 Peine":(582600,5800070),"A7 south (Seesen)":(576000,5752000),"A2 east (Beienrode)":(627750,5795500)}
near={k:set(cKDTree(xy).query_ball_point(v,1500 if "A7" not in k else 3000)) for k,v in S.items()}
# only motorway-like links count for a station: speed above 80 km/h
fast=set(np.r_[a[f][c[f]>0],b[f][c[f]>0]])
rng=np.random.default_rng(1);gem=pd.read_csv("gem.csv.gz",dtype={"ars5":str});ic=pd.read_csv("ic.csv.gz",dtype={"ars5":str});ic=ic[ic["mode"]=="car"].copy();far=(ic.entry_kind=="road_gate").values
idx=gem.groupby("ars5").indices
for i in np.flatnonzero(far):
    j=idx[ic.ars5.iat[i]];w=gem.ewz.values[j].clip(1);k=rng.choice(j,p=w/w.sum());ic.iat[i,ic.columns.get_loc("hx")]=gem.x.values[k];ic.iat[i,ic.columns.get_loc("hy")]=gem.y.values[k]
ic["kind"]=np.where(far,"far commuter (gate drawn)","home within 45 km");ic["pid"]=ic.person_id-16
cm=pd.read_csv("commutes.csv.gz").drop_duplicates("person_id");gx=pd.read_csv("out_res.csv");cm=cm[cm.person_id.isin(gx.p)];q=pd.DataFrame(dict(pid=cm.person_id,hx=cm.wx,hy=cm.wy,wx=cm.hx,wy=cm.hy));q["kind"]=np.where(np.hypot(q.hx-q.wx,q.hy-q.wy)>45000,"resident, workplace beyond 45 km","resident, workplace within 45 km")
P=pd.concat([ic[["pid","hx","hy","wx","wy","kind"]],q]);P["cl"]=(P.wx//6000).astype(int).astype(str)+"_"+(P.wy//6000).astype(int).astype(str)
P["hn"]=snap(P[["hx","hy"]].values);P["tc"]=0;cl=P.groupby("cl")[["wx","wy"]].median();cl=cl[P.cl.value_counts().reindex(cl.index)>=1];cn=snap(cl.values);print(len(P),"persons",len(cl),"clusters",flush=True)
res={k:np.zeros(len(P),bool) for k in S};pos=P.groupby("cl").indices
for m,(name,node) in enumerate(zip(cl.index,cn)):
    D,pr=dijkstra(G,indices=node,return_predecessors=True)
    flag={}
    for i in pos[name]:
        h=P.hn.values[i]
        if h not in flag:
            s=set();u=h
            while u!=node and u>=0:
                for k in S:
                    if u in near[k]: s.add(k)
                u=pr[u]
            flag[h]=s
        for k in flag[h]: res[k][i]=True
for k in S: P["nat "+k]=res[k]
P.to_pickle("corr_nat.pkl")
print(P.groupby("kind")[["nat "+k for k in S]].mean().round(3).to_string());print(P.kind.value_counts())
