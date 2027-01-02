"""Station sequence of the fastest way between motorway and trunk gates on the nationwide network (seed routes of through traffic)."""
import numpy as np,pandas as pd,itertools
from scipy.sparse import csr_matrix;from scipy.sparse.csgraph import dijkstra,connected_components;from scipy.spatial import cKDTree
z=np.load("gnet.npz");xy,a,b,c=z["xy"],z["a"],z["b"],z["c"]
box=(xy[:,0]>540000)&(xy[:,0]<680000)&(xy[:,1]>5690000)&(xy[:,1]<5890000);k=box[a]&box[b];a,b,c=a[k],b[k],c[k];u=np.unique(np.r_[a,b]);m=np.zeros(len(xy),int);m[u]=np.arange(len(u));a,b=m[a],m[b];X=xy[u]
o=np.lexsort((c,b,a));a,b,c=a[o],b[o],c[o];f=np.r_[True,(a[1:]!=a[:-1])|(b[1:]!=b[:-1])];G=csr_matrix((c[f],(a[f],b[f])),shape=(len(u),)*2)
_,l=connected_components(G,directed=True,connection="strong");big=np.flatnonzero(l==np.bincount(l).argmax())
v=pd.Series(0,index=range(len(u)));L=np.hypot(*(X[a[f]]-X[b[f]]).T)/c[f];sp=np.zeros(len(u));np.maximum.at(sp,a[f],L);fast=big[sp[big]>27]
T=cKDTree(X[fast]);E={"A2 west":(540500,5808500),"A2 east":(675000,5781000),"A7 south":(569000,5725000),"A7 north":(560000,5825000),"A36 south-east":(640000,5740000),"A39 north (Wolfsburg)":(617000,5826000)}
st=pd.read_csv("stxy.csv",dtype={"z":str});ks=cKDTree(X);near={r.z:set(ks.query_ball_point((r.x,r.y),700)) for r in st.itertuples()}
n={k:fast[T.query(p)[1]] for k,p in E.items()};rows=[]
for s in n:
    D,p=dijkstra(G,indices=n[s],return_predecessors=True)
    for t in n:
        if s==t: continue
        path=[];q=n[t]
        while q!=n[s] and q>=0: path.append(q);q=p[q]
        on=[x for x,w in near.items() if sum(1 for y in path if y in w)>=2];rows.append((s,t,round(D[n[t]]/60)," ".join(on)))
pd.DataFrame(rows,columns=["from","to","minutes","stations"]).to_csv("through.csv",index=False);print(pd.DataFrame(rows).to_string())
