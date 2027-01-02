import pandas as pd,sys
d=pd.read_csv(sys.argv[1]);d=d[d.iteration!="iteration"];d[["iteration","n"]]=d[["iteration","n"]].astype(int)
p=d.pivot_table(index=["arm","type","iteration"],columns="link",values="n",fill_value=0)
b=p.xs(0,level="iteration")
# ramp vehicles above iteration 0 = vehicles that leave the main carriageway (local users stay on the ramp in iteration 0)
q=p.reset_index();
for s in("east","west"):
    q[s+"_detour_share"]=[1-r[s+"_main"]/b.loc[(r.arm,r.type),s+"_main"] for _,r in q.iterrows()]
last=q[q.iteration.isin([0,1,3,5,10,q.iteration.max()])]
print(last[last.type=="car"].round(3).to_string(index=False));print(q[(q.type=="truck")&(q.iteration==q.iteration.max())].round(3).to_string(index=False))
