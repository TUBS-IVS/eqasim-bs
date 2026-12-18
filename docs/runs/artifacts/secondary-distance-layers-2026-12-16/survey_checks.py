"""MiD legs behind the pooled layers and the household cross-validation of the region factor.

Run from the archived run's checkout (inputs under ../cache) with this branch first on PYTHONPATH:
``python survey_checks.py <private scratch directory>``. Writes ``midlegs.pkl`` (restricted microdata,
keep private) and prints the symmetry of direct round trips and the held-out CRPS per option.
"""

import sys, yaml, numpy as np, pandas as pd, logging
sys.path.insert(0, ".")
from braunschweig.popsim import distance_distributions as dd
from braunschweig.popsim.mid import donor
from scripts import calibrate_secondary_scorer as cal
RUN = yaml.safe_load(open("../cache/.merged_config.yml"))
ctx = cal.CachedStageContext("../cache", RUN, dd.configure)
from braunschweig.popsim.stage import config_keys as K
from braunschweig.synthesis.portal_trips import config_keys as PK
w = donor.load_mid_wege(ctx.config("braunschweig.population.popsim.mid_dir"))
got = []
orig = dd._build_mode_distributions
dd._build_mode_distributions = lambda d: got.append(d) or {}
b = lambda k: bool(ctx.config(k))
dd.run(w, by_purpose=False, escort_purpose=b("escort_purpose"), explicit_round_trip_purposes=b("explicit_round_trip_purposes"),
  escort_passive_education=b(K.KEY_ESCORT_PASSIVE_EDUCATION), w_zweck_10_as_leisure=b(K.KEY_W_ZWECK_10_AS_LEISURE),
  escort_passive_from_adult=b(K.KEY_ESCORT_PASSIVE_FROM_ADULT), exclude_rbw_legs=b(K.KEY_EXCLUDE_RBW_LEGS),
  drop_leading_arrive_home_leg=b(K.KEY_DROP_LEADING_ARRIVE_HOME_LEG), weekday_legs_only=b(K.KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY),
  exclude_no_answer_purpose=b(K.KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS),
  max_distance_m=float(ctx.config(PK.KEY_MAX_ROUTABLE_DISTANCE_M)) if b(PK.KEY_ENABLED) else None)
d = got[0]
D0 = pd.read_pickle(__import__("glob").glob("../cache/braunschweig.popsim.distance_distributions__*.p")[0])
chk = sum(len(c["values"]) for c in D0["home"]["car"]["distributions"])
print("rows", len(d), "home/car rows", ((d.following_purpose=="home")&(d["mode"]=="car")).sum(), "cached", chk)
d = d.join(w[["H_ID","P_ID","W_ID","RegioStaR7","BLAND"]])
def wm(g): return pd.Series(dict(n=len(g), mean=np.average(g.distance,weights=g.weight)/1e3,
    med=g.distance.iloc[np.argsort(g.distance.values)].iloc[np.searchsorted(np.cumsum(g.weight.values[np.argsort(g.distance.values)]),g.weight.sum()/2)]/1e3))
pd.set_option("display.width",200,"display.max_rows",300)

d.to_pickle(sys.argv[1]+"/midlegs.pkl")
a=d.sort_values(["H_ID","P_ID","W_ID"]); k=a.groupby(["H_ID","P_ID"])
a=a.join(k.shift(1)[["W_ID","distance","preceding_purpose"]].add_prefix("prev_"))
rt=a[(a.following_purpose=="home")&(a.prev_W_ID==a.W_ID-1)&(a.prev_preceding_purpose=="home")&(a.prev_distance>0)]
gap=abs(np.log(rt.distance/rt.prev_distance))
print("direct round trips",len(rt),"equal length within 1%%: %.3f"%np.average(gap<np.log(1.01),weights=rt.weight))

# --- Held-out households: pooled layer, region factor (plain / shrunk), or own layer per region type.
# Loss fixed beforehand: weighted CRPS in metres, five folds by household.

from synthesis.population.spatial.secondary.distance_distributions import calculate_bounds
d=d.dropna(subset=["RegioStaR7"]); d=d[d.following_purpose.isin(["shop","leisure","other","home","escort"])]
rng=np.random.default_rng(1); hh=d.H_ID.unique(); d["fold"]=d.H_ID.map(pd.Series(rng.integers(0,5,len(hh)),index=hh))
def crps(vals,w,y):
    """E|X-y| - .5 E|X-X'| for the weighted empirical distribution vals,w at points y."""
    o=np.argsort(vals); v=vals[o]; p=w[o]/w.sum(); c=np.cumsum(p); m=np.cumsum(p*v); M=m[-1]
    i=np.searchsorted(v,y,side="right"); ci=np.where(i>0,c[np.maximum(i-1,0)],0); mi=np.where(i>0,m[np.maximum(i-1,0)],0)
    return y*(2*ci-1)+M-2*mi-np.sum(p*v*(2*c-p-1))
R=[]
for f in range(5):
  tr,te=d[d.fold!=f],d[d.fold==f]
  for (p,m),g in tr.groupby(["following_purpose","mode"]):
    h=te[(te.following_purpose==p)&(te["mode"]==m)]
    if not len(h): continue
    b=np.array(calculate_bounds(g.travel_time.values,200)); gb=np.searchsorted(b,g.travel_time.values); hb=np.searchsorted(b,h.travel_time.values)
    gv,gw,gr=g.distance.values,g.weight.values,g.RegioStaR7.values; hy,hr=h.distance.values,h.RegioStaR7.values
    pm=np.array([np.average(gv[gb==k],weights=gw[gb==k]) if (gb==k).any() else np.nan for k in range(len(b))])
    out={k:np.full(len(h),np.nan) for k in("pool","scale","scale_shrunk","own")}
    for r in np.unique(gr):
      q=gr==r; n=q.sum(); fac=(gw[q]*gv[q]).sum()/(gw[q]*pm[gb[q]]).sum() if n>=100 else 1.; fs=1+(fac-1)*n/(n+200)
      hq=hr==r
      if n>=200:
        ob=np.array(calculate_bounds(g.travel_time.values[q],200)); oi=np.searchsorted(ob,g.travel_time.values[q]); hi=np.searchsorted(ob,h.travel_time.values)
        for k in range(len(ob)):
          j=hq&(hi==k)
          if j.any(): out["own"][j]=crps(gv[q][oi==k],gw[q][oi==k],hy[j])
      for k in range(len(b)):
        j=hq&(hb==k)
        if not j.any(): continue
        z=gb==k
        out["pool"][j]=crps(gv[z],gw[z],hy[j]); out["scale"][j]=crps(gv[z]*fac,gw[z],hy[j]); out["scale_shrunk"][j]=crps(gv[z]*fs,gw[z],hy[j])
        if n<200: out["own"][j]=out["pool"][j]
    R.append(pd.DataFrame(dict(p=p,m=m,r=hr,w=h.weight.values,**out)))
R=pd.concat(R); print("uncovered",R.isna().any(axis=1).mean()); R=R.dropna(); ks=["pool","scale","scale_shrunk","own"]
W=lambda g:pd.Series({k:np.average(g[k],weights=g.w) for k in ks})
print("ALL",W(R).round(1).to_dict()); 
for by in("m","r","p"): 
    t=R.groupby(by).apply(W); print((t.div(t.pool,axis=0)).round(4).assign(pool_m=t.pool.round(0)))
t=R[R.m.isin(["car"])].groupby(["p","r"]).apply(W); print(t.div(t.pool,axis=0).round(3))
