"""Corridor trace -> trips: through (motorway before to motorway behind the junction) by carriageway, user group, hour."""
import sys,pandas as pd,numpy as np
LT=pd.read_csv("corr_links.tsv",sep="\t",header=None,usecols=[0,1,2],names=["link","f","t"]).set_index("link")
E=("east",541549,541553,312077,541630);W=("west",541554,541548,541551,40002)
def load(f):
    d=pd.read_csv(f"{f}_trace.csv.gz");d=d.sort_values(["vehicle","enter"],kind="stable")
    new=(d.vehicle!=d.vehicle.shift())|(d.enter!=d.leave.shift())
    d["trip"]=new.cumsum();return d
def grp(v):
    if v.endswith(":truck"): return "truck"
    return "car"
def trips(d):
    g=d.groupby("trip");t=g.agg(vehicle=("vehicle","first"),enter=("enter","first"),leave=("leave","last"),first=("link","first"),last=("link","last"))
    for n,a,b,m,r in(E,W):
        on=set(d.trip[d.link==m]);rr=set(d.trip[d.link==r])
        t.loc[t.index.isin(on),"way"]=n+"_main";t.loc[t.index.isin(rr),"way"]=n+"_ramp"
        t.loc[(t["first"]==a)&(t["last"]==b),"through"]=n
    t["type"]=t.vehicle.str.endswith(":truck").map({True:"truck",False:"car"});return t
if __name__=="__main__":
    for f in sys.argv[1:]:
        t=trips(load(f));t=t[t.enter<86400]
        print("==",f);print(t.groupby(["type","way",t.through.fillna("local")]).size().unstack(fill_value=0))
        th=t[t.through.notna()].copy();th["ramp"]=th.way.str.endswith("ramp");th["tt"]=th.leave-th.enter
        print(th.groupby(["type","through"]).agg(n=("ramp","size"),ramp_share=("ramp","mean")).round(3))
        print(th.groupby(["type","through","ramp"]).tt.describe()[["count","mean","10%" if 0 else "25%","50%","75%"]].round(1))
