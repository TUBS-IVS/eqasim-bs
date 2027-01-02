"""Car and truck speed by road class, and the ramp share at Peine-Ost, of the two 1 % runs."""
import pickle,pandas as pd
N,L=pickle.load(open("small.pkl","rb"));m=pickle.load(open("small_map.pkl","rb"))
P=pd.read_csv("small_links.tsv",sep="\t",header=None,names=["link","len","v","pen","c"],dtype={"link":str}).set_index("link")
from corridor_trips import trips
import corridor_trips as T
R=[]
for a in("old","new"):
    d=pd.read_csv(a+"_agg.csv.gz",dtype={"link":str});d=d[d.bin<96];d["len"]=d.link.map(P.len);d["free"]=d.len/d.link.map(P.v)+d.link.map(P.pen);d["hw"]=d.link.map(lambda i:L[i]["a"].get("osm:way:highway"))
    for h,g in list(d.groupby("hw"))+[("all",d)]:
        km=(g.n_car*g.len).sum()/1000;R.append(dict(run=a,road_class=h,car_km=km,truck_km=(g.n_truck*g.len).sum()/1000,car_kmh=km/(g.tt_car.sum()/3600),car_free_flow_kmh=km/((g.n_car*g.free).sum()/3600),truck_kmh=(g.n_truck*g.len).sum()/1000/max(g.tt_truck.sum()/3600,1e-9)))
    t=pd.read_csv(a+"_trace.csv.gz",dtype={"link":str});t["link"]=t.link.map(m).astype(int);t=t.sort_values(["vehicle","enter"],kind="stable");t["trip"]=((t.vehicle!=t.vehicle.shift())|(t.enter!=t.leave.shift())).cumsum()
    x=trips(t);x=x[(x.enter<86400)&x.through.notna()];x["ramp"]=x.way.str.endswith("ramp");x["tt"]=x.leave-x.enter;print(a);print(x.groupby(["type","through"]).agg(n=("ramp","size"),ramp=("ramp","sum"),median_s=("tt","median")))
r=pd.DataFrame(R).round(1);r.to_csv("speed_by_road_class_1pct.csv",index=False);print(r[r.road_class.isin(["motorway","trunk","primary","secondary","motorway_link","all"])].to_string(index=False))
