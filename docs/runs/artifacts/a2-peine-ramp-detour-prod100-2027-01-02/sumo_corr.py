import pickle
exec(open("sumo_look.py").read().split('for nm,a,b in')[0])
keep={}
for a,b in(("541549","541553"),("541554","541548")):
    s=CL[a]["from"];e=CL[b]["to"];m=sp(s,e);mm=[l for l in m if t(l).endswith("motorway")];mid=max(mm,key=lambda l:l["length"])
    for r in(m,sp(s,e,{mid["id"]})):
        for l in r: keep[l["id"]]=l
old=[x.split("\t") for x in open("corr_links.tsv").read().split("\n") if x]
on={x[1] for x in old}|{x[2] for x in old};nn={l["from"] for l in keep.values()}|{l["to"] for l in keep.values()}
print("old nodes missing in SUMO corridor",sorted(on-nn))
with open("corr_links_sumo.tsv","w",newline="\n") as f:
    for i,l in keep.items():
        a=N[l["from"]];b=N[l["to"]];f.write("\t".join(map(str,[i,l["from"],l["to"],a[0],a[1],b[0],b[1],l["length"],l["freespeed"],l["capacity"],l["permlanes"],4.2 if len(inn[l["to"]])!=1 else 0.0,t(l)]))+"\n")
import csv
import pandas as pd;from corridor_trips import load,trips
T=trips(load("cold57"));f={x[0]:x[1] for x in old};o={x[0]:x[2] for x in old}
miss=on-nn;T["fn"]=T["first"].astype(str).map(f);T["tn"]=T["last"].astype(str).map(o);print("trips",len(T),"with a missing end",(T.fn.isin(miss)|T.tn.isin(miss)).sum(),T.fn.value_counts().to_dict(),T.tn.value_counts().to_dict())
