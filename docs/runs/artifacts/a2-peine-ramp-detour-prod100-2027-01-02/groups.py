"""Through cars at Peine-Ost by user group and hour, and travel times by carriageway."""
import pandas as pd,sys
sys.path.insert(0,".");from corridor_trips import load,trips
p=pd.read_csv("persons.csv.gz",sep=";",dtype=str).set_index("person");p["subpopulation"]=p.subpopulation.fillna("resident")
rows=[];hh=[]
for f in sys.argv[1:]:
    t=trips(load(f));t=t[t.enter<86400].copy()
    t["person"]=t.vehicle.str.split(":").str[0]
    t["group"]=t.person.map(p.subpopulation).where(t.type=="car","truck")
    if f.startswith("joint"): t["group"]=t.type
    print("==",f);x=t.groupby(["type","way",t.through.fillna("local")]).size().unstack(fill_value=0);print(x);x.to_csv(f+"_ways.csv")
    th=t[t.through.notna()].copy();th["ramp"]=th.way.str.endswith("ramp");th["tt"]=th.leave-th.enter;th["run"]=f
    g=th.groupby(["run","group","through"]).agg(n=("ramp","size"),ramp=("ramp","sum"),ramp_share=("ramp","mean"));print(g.round(3));rows.append(g.reset_index())
    print(th.groupby(["type","through","ramp"]).tt.describe()[["count","mean","25%","50%","75%"]].round(1))
    th["hour"]=(th.enter//3600).astype(int);th["lane"]=th.type+"_"+th.ramp.map({True:"ramp",False:"main"})
    a=th.pivot_table(index=["run","through","hour"],columns="lane",values="tt",aggfunc="size",fill_value=0).add_prefix("n_")
    b=th.pivot_table(index=["run","through","hour"],columns="lane",values="tt",aggfunc="median").add_prefix("median_s_");hh.append(a.join(b).reset_index())
pd.concat(rows).round(4).to_csv("through_by_group.csv",index=False);H=pd.concat(hh);H.round(1).to_csv("through_by_hour.csv",index=False);print(H[H.run==sys.argv[1]].round(0).to_string(index=False))
