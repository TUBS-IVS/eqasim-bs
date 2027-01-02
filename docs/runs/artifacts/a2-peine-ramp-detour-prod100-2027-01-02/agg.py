"""Delay behind trucks by road class and motorway from Reduce.java's link x 15-min table."""
import sys,pickle,pandas as pd,numpy as np
name,net=sys.argv[1],sys.argv[2]
N,L=pickle.load(open(net+".pkl","rb"));pen=pd.read_csv(net+"_links.tsv",sep="\t",header=None,names=["link","len","v","pen","c"],dtype={"link":str}).set_index("link")
d=pd.read_csv(name+"_agg.csv.gz",dtype={"link":str});d=d[d.bin<96]
d["len"]=d.link.map(pen.len);d["v"]=d.link.map(pen.v);d["pen"]=d.link.map(pen.pen);d["hw"]=d.link.map(lambda i:L[i]["a"].get("osm:way:highway"));d["free"]=d.len/d.v+d.pen
def s(g): 
    km=(g.n_car*g.len).sum()/1000;return pd.Series(dict(car_km=km,truck_km=(g.n_truck*g.len).sum()/1000,car_kmh=km/(g.tt_car.sum()/3600),free_kmh=km/((g.n_car*g.free).sum()/3600),truck_kmh=(g.n_truck*g.len).sum()/1000/max(g.tt_truck.sum()/3600,1e-9),delay_h=g.delay.sum()/3600,held_h=g.held_delay.sum()/3600,held_share_of_delay=g.held_delay.sum()/max(g.delay.sum(),1),held_trav_share=g.n_held.sum()/g.n_car.sum(),pen_h=(g.n_car*g.pen).sum()/3600))
r=d.groupby("hw").apply(s).sort_values("car_km",ascending=False).head(12);print(r.round(2).to_string());r.round(3).to_csv(name+"_by_class.csv")
print(s(d).round(2).to_string())
m=d[d.hw=="motorway"];print(m.groupby(m.bin//4).apply(s)[["car_km","car_kmh","free_kmh","held_share_of_delay","held_trav_share"]].round(2).to_string())
