"""Other motorway sections where a parallel ramp road is almost as fast: volume on ramps used by-passing the carriageway (network screen, free flow)."""
import pickle,heapq,pandas as pd
N,L=pickle.load(open("cold.pkl","rb"))
hw=lambda l:l["a"].get("osm:way:highway")
car={i:l for i,l in L.items() if "car" in l["modes"].split(",") and hw(l) in("motorway","motorway_link")}
out={}
for l in car.values(): out.setdefault(l["from"],[]).append(l)
inn={}
for l in L.values(): inn.setdefault(l["to"],[]).append(l)
pen=lambda l:4.2 if len(inn[l["to"]])!=1 else 0
# upstream gore: motorway node with a motorway and a ramp successor; follow the carriageway up to 4 km, ramps only for the alternative
d=pd.read_csv("cold57_agg.csv.gz",dtype={"link":str},usecols=["link","bin","n_car","n_truck","tt_car"]);d=d[d.bin<96];V=d.groupby("link")[["n_car","n_truck","tt_car"]].sum()
d0=pd.read_csv("cold0_agg.csv.gz",dtype={"link":str},usecols=["link","bin","n_car"]);V0=d0[d0.bin<96].groupby("link").n_car.sum()
rows=[]
for n,o in out.items():
    m=[l for l in o if hw(l)=="motorway"];r=[l for l in o if hw(l)=="motorway_link"]
    if len(m)!=1 or not r or not any(hw(x)=="motorway" for x in inn.get(n,[])): continue
    main={};x=m[0];tt=tp=km=0;ls=[]
    while x and km<4000:
        km+=x["length"];tt+=x["length"]/x["freespeed"]+pen(x);ls.append(x["id"]);main[x["to"]]=(tt,km,len(ls));nx=[l for l in out.get(x["to"],[]) if hw(l)=="motorway"];x=nx[0] if len(nx)==1 else None
    D={n:0};P={};Q=[(0,n)];hit=None
    while Q:
        c,u=heapq.heappop(Q)
        if c>D[u]: continue
        if u in main and u!=n: hit=u;break
        for l in out.get(u,[]):
            if hw(l)!="motorway_link": continue
            z=c+l["length"]/l["freespeed"]+pen(l)
            if z<D.get(l["to"],1e9): D[l["to"]]=z;P[l["to"]]=l;heapq.heappush(Q,(z,l["to"]))
    if not hit: continue
    rl=[];u=hit
    while u!=n: rl.append(P[u]);u=P[u]["from"]
    k=main[hit][2];L80=sum(L[i]["length"]/min(L[i]["freespeed"],22.22)+pen(L[i]) for i in ls[:k])
    mid=max(ls[:k],key=lambda i:L[i]["length"]);rm=min(rl,key=lambda l:V.n_car.get(l["id"],0))["id"]
    rows.append(dict(x=round(N[n][0]),y=round(N[n][1]),main_link=mid,ramp_link_min=rm,main_m=round(main[hit][1]),main_free_s=main[hit][0],main_behind_truck_s=L80,ramp_free_s=D[hit],cars_main=V.n_car.get(mid,0),trucks_main=V.n_truck.get(mid,0),ramp_cars_it57=V.n_car.get(rm,0),ramp_cars_it0=V0.get(rm,0)))
t=pd.DataFrame(rows);t["ramp_faster_behind_truck"]=t.ramp_free_s<t.main_behind_truck_s
t=t.sort_values("ramp_cars_it57",ascending=False).round(1);t.to_csv("parallel_ramps.csv",index=False);print(len(t),t.ramp_faster_behind_truck.sum());print(t.head(28).to_string(index=False))
