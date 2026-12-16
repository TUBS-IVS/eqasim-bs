"""Distance rules and distance weights on ONE fixed set of plans and uniforms of the 100 % run (#748).

Arms ``<distance rule>@<metres per point of ln(potential)>`` or ``@linear``. Rules: ``old`` (ends draw
from ``other``, mode factors on), ``pr`` (ADR-0026 ends, mode factors on), ``nofactor`` (mode factors
off), ``origin`` (home-bound ends by origin purpose), ``region`` (region factors for all modes),
``origin_region`` (both). Run from the archived checkout against commit 721a316e3 on PYTHONPATH, with
SCR = private scratch (midlegs.pkl of survey_checks.py, rs7.csv with columns ags,rs7) and TRIPS = the
projected trips.pkl of the 15 December replay: ``prepare`` once, then ``run <arm> ...``. The ``pr`` arm
asserts that it reproduces the stage's own distances.
"""

import sys, os, glob, json, pickle, time, logging, numpy as np, pandas as pd, yaml
S=os.environ["SCR"]; step=sys.argv[1]
from scripts import calibrate_secondary_scorer as cal
from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from braunschweig.synthesis.locations.secondary_chainsolvers import plans as pl, distance_sampling as ds
logging.basicConfig(level=logging.INFO,format="%(message)s")
C="../cache"; RUN=yaml.safe_load(open(C+"/.merged_config.yml"))
LEG=dict(car=0.,car_passenger=.1,pt=.5,bicycle=0.,walk=-.5)
def prepare():
    ctx=cal.CachedStageContext(C,RUN,sc.configure)
    with open(os.environ["TRIPS"],"rb") as f: t=pd.DataFrame(pickle.load(f),index=pickle.load(f))
    name="synthesis.population.trips.final"; ctx._stages[ctx._aliases.get(name,name)]=t; del t
    cols=("H_ID P_ID W_ID W_ZWECK W_ZWD W_GEW hvm_imp kernwo W_RBW W_SZS W_SZM W_AZS W_AZM wegmin_imp1 wegkm_imp W_SO1 W_FOLGETAG").split()
    memo={}
    def loader(d):
        if d not in memo: memo[d]=pd.read_csv(os.path.join(d,"MiD2023_Wege.csv"),usecols=cols,low_memory=False)
        return memo[d]
    sc._shared_mid_wege_loader=lambda:loader
    rec=[]; osample=pl._sample_leg_distance; ofix=pl._fixed_leg_distance; state={}
    class U:
        def __init__(s,u): s.u=u
        def random_sample(s): return s.u
    def sample(D,mode,tt,p,corr,rng):
        u=rng.random_sample(); rec.append((p,mode,tt,u,state.get("k","var"))); return osample(D,mode,tt,p,corr,U(u))
    def fix(problem,leg,o,dd,out_m,D,corr,rng,passive,stats):
        direct=leg["n_legs"]==2 and o==dd
        if direct:
            u=rng.random_sample(); rec.append(("other",leg["mode"],leg["travel_time"],u,"direct")); return ofix(problem,leg,o,dd,out_m,D,corr,U(u),passive,stats)
        state["k"]="end:"+str(problem["destination_purpose"])
        try: return ofix(problem,leg,o,dd,out_m,D,corr,rng,passive,stats)
        finally: state.pop("k")
    pl._sample_leg_distance=sample; pl._fixed_leg_distance=fix
    grabbed={}; ob=sc._build_shared_solve_state
    def build(*a,**k):
        r=ob(*a,**k); grabbed.update(D=r["distance_distributions"],fmap=r["escort_distance_factor_map"],flag=r["fixed_anchor_distances"]); return r
    sc._build_shared_solve_state=build
    inp=cal.prepare_inputs(ctx); assert grabbed["flag"]
    r=pd.DataFrame(rec,columns="layer mode tt u kind".split()); assert len(r)==len(inp.plans_df)
    r["prev_layer"]=r.layer.shift(); r["desired"]=inp.plans_df.distance_meters.to_numpy()
    with open(S+"/inputs.pkl","wb") as f: pickle.dump((inp,r,grabbed["fmap"]),f,protocol=5)
    print(r.kind.value_counts()); print("inputs",len(r))
def layers(D,factors,fmap):
    R=ds._resample_distributions(D,factors); return ds._synthesize_escort_type_layers(R,fmap) if fmap else R
def draw(L,layer,mode,tt,u):
    """The sampler's rule, vectorised per cell: value[#(u > cdf)]."""
    out=np.full(len(u),np.nan); f=pd.DataFrame(dict(l=layer,m=mode)); 
    for (l,m),ix in f.groupby(["l","m"]).indices.items():
        X=L[l][m]; b=(tt[ix][:,None]>X["bounds"][None,:]).sum(1)
        for k in np.unique(b):
            j=ix[b==k]; c=X["distributions"][k]; s=np.sort(c["cdf"]); out[j]=c["values"][np.minimum(np.searchsorted(s,u[j],side="left"),len(s)-1)]
    return out
def distances(arm,r,fmap,extra,rs7):
    D0=pd.read_pickle(glob.glob(C+"/braunschweig.popsim.distance_distributions__*.p")[0])
    F=LEG if arm in("old","pr") else dict.fromkeys(LEG,0.)
    L=layers(D0,F,fmap); tt=r.tt.to_numpy(float); u=r.u.to_numpy(); m=r["mode"].to_numpy(); lay=r.layer.to_numpy(object).copy()
    end=r.kind.str.startswith("end").to_numpy(); direct=r.kind.eq("direct").to_numpy()
    if arm in("old","old_nofactor"):
        lay[end|direct]="other"; return draw(L,lay,m,tt,u)
    if arm in("origin","origin_region"):
        home=r.kind.eq("end:home").to_numpy(); base=r.prev_layer.map(lambda x:"shop" if str(x).startswith("shop") else "escort" if str(x).startswith("escort") else "leisure" if str(x).startswith("leisure") else "other").to_numpy(object)
        key=np.array(["from:"+b for b in base],object); L={**L,**extra["from"]}
        ok=np.array([mm in L[kk] for kk,mm in zip(key,m)])&home; lay[ok]=key[ok]; print("origin layers used",ok.sum(),"of",home.sum())
    if arm in("region","origin_region"):
        out=np.empty(len(r)); base=draw(L,lay,m,tt,u)
        # regional level: ratio of that region's mean to the pooled mean in the same purpose, mode and time band
        K=extra["ratio"]; p=np.array([("home" if str(x).startswith("from:") else "shop" if str(x).startswith("shop") else "leisure" if str(x).startswith("leisure") else "escort" if str(x).startswith("escort") else "other" if str(x).startswith("other") else x) for x in lay],object)
        fac=np.array([K.get((a,b,c),1.) for a,b,c in zip(p,m,rs7)]); out=base*fac
    else: out=draw(L,lay,m,tt,u)
    d=np.flatnonzero(direct); out[d]=out[d-1]; return out
def make_extra():
    from braunschweig.popsim import distance_distributions as dd
    d=pd.read_pickle(S+"/midlegs.pkl"); D0=pd.read_pickle(glob.glob(C+"/braunschweig.popsim.distance_distributions__*.p")[0])
    h=d[d.following_purpose.eq("home")]; fr={"from:"+p:dd._build_mode_distributions(h[h.preceding_purpose.eq(p)]) for p in("shop","leisure","other","escort")}
    d["band"]=0
    for (p,m),g in d.groupby(["following_purpose","mode"]): d.loc[g.index,"band"]=np.searchsorted(D0[p][m]["bounds"],g.travel_time.values)
    d["wd"]=d.weight*d.distance; s=d.groupby(["following_purpose","mode","band"])[["wd","weight"]].transform("sum"); d["wp"]=d.weight*s.wd/s.weight
    g=d.groupby(["following_purpose","mode","RegioStaR7"]).agg(wd=("wd","sum"),wp=("wp","sum"),n=("wd","size")); g=g[g.n>=100]
    return {"from":fr,"ratio":(g.wd/g.wp).to_dict()}
def run():
    with open(S+"/inputs.pkl","rb") as f: inp,r,fmap=pickle.load(f)
    inp.solver_settings=__import__("dataclasses").replace(inp.solver_settings,configured_procs=int(os.environ.get("W","14")))
    extra=make_extra(); rs=pd.read_csv(S+"/rs7.csv",dtype={"ags":str}).set_index("ags").rs7; rs7=inp.legs.home_municipality.map(rs).to_numpy()
    print("home RS7 known",pd.notna(rs7).mean(),pd.Series(rs7).value_counts().to_dict())
    cov=cal.load_covered_municipalities(cal.DEFAULT_SRV_COVERED_MUNICIPALITIES); srv=cal.load_srv_destination_shares(cal.DEFAULT_SRV_DESTINATION_SHARES); w12=cal.load_w12_band_shares("eqasim-data/data/braunschweig/mid")
    r["direct_leg"]=r.kind.shift(-1).eq("direct").to_numpy()
    base=inp.plans_df.copy(); arms=[a.split("@") for a in sys.argv[2:]]; cache={}
    for arm,w in arms:
        out=f"{S}/res_{arm}_{w}.json"
        if os.path.exists(out): continue
        if arm not in cache:
            v=distances(arm,r,fmap,extra,rs7); assert np.isfinite(v).all()
            if arm=="pr": assert np.array_equal(v,r.desired.to_numpy()),"PR arm does not reproduce the stage"
            cache={arm:v}
        v=cache[arm]; inp.plans_df=base.assign(distance_meters=v); inp.legs["desired_km"]=v/1e3
        spec=cal.scorer_spec_for(inp,{"secondary_scorer_attr_transform":"linear","secondary_scorer_weights_by_potential":None} if w=="linear" else cal.selected_scorer_config({g:1/float(w) for g in cal.CALIBRATION_GROUPS}))
        t0=time.time(); res,failed=cal.solve_plans(inp,spec); legs=cal.measure_legs(inp,res,failed)
        legs["direct"]=legs.unique_leg_id.map(pd.Series(r.direct_leg.to_numpy(),index=inp.plans_df.unique_leg_id))
        g=cal.group_measures(legs,concentration_cell_m=1000.); tr=cal.model_trips(legs,cov,inp.fixed_legs,home_ags_by_household=inp.home_ags_by_household)
        cmp=cal.leave_home_comparison(srv,cal.destination_shares(tr,"weight",min_cell_trips=30,n_replicates=20,seed=1)); cmp=cmp[cmp.home_area.eq("all")]
        R=dict(arm=arm,weight=w,seconds=time.time()-t0,failed=len(failed),emd=cal.w12_emd_by_purpose(legs,w12),groups=g.reset_index().to_dict("records"),leave=json.loads(cmp.to_json(orient="records")))
        c=legs[legs.home_municipality.isin(cov)]; c=c.assign(out=c.destination_municipality!=c.home_municipality)
        R["covered"]=json.loads(c.groupby(["srv_activity_group","direct"]).agg(n=("out","size"),out=("out","mean"),km=("realised_km","mean"),med=("realised_km","median"),want=("desired_km","mean"),dev=("realised_km",lambda x:float(np.mean(abs(x-c.desired_km.loc[x.index]))))).reset_index().to_json(orient="records"))
        R["mode_km"]=json.loads(legs.groupby(["main_purpose","mode"]).agg(n=("realised_km","size"),km=("realised_km","mean"),want=("desired_km","mean")).reset_index().to_json(orient="records"))
        loc=inp.locations_df; size={}
        for grp,act in(("shop_daily","shop_daily"),("shop_non_daily","shop_non_daily")):
            size[grp]=shop_size(legs[legs.activity_type.eq(act)],loc,act)
        R["size"]=size; json.dump(R,open(out,"w"),default=float); print("DONE",arm,w,round(time.time()-t0),R["emd"],flush=True)
def shop_size(l,loc,act):
    q=loc.copy(); 
    idc=[c for c in q.columns if "ident" in c or c in("id","location_id")][0]
    ac=[c for c in q.columns if "act" in c][0]; pc=[c for c in q.columns if "pot" in c][0]
    if q[ac].map(type).eq(str).all() and not q[ac].str.contains(";").any(): p=q[q[ac].eq(act)].set_index(idc)[pc].astype(float)
    else:
        z=pd.DataFrame(dict(i=q[idc],a=q[ac].str.split(";") if q[ac].map(type).eq(str).all() else q[ac],p=q[pc].str.split(";") if q[pc].map(type).eq(str).all() else q[pc])).explode(["a","p"]); p=z[z.a.str.strip().eq(act)].set_index("i").p.astype(float)
    p.index=p.index.astype(str); n=l.location_id.value_counts().reindex(p.index).fillna(0); qs=pd.qcut(p.rank(method="first"),4,labels=[1,2,3,4])
    k=(p>0); b=pd.qcut(np.log(p[k]).rank(method="first"),20,labels=False); x=np.log(p[k].groupby(b).mean()); y=np.log(n[k].groupby(b).mean().clip(lower=1e-3))
    return dict(shops=len(p),visits=float(n.sum()),visit_share={int(i):float(v) for i,v in (n.groupby(qs,observed=True).sum()/n.sum()).items()},m2_share={int(i):float(v) for i,v in (p.groupby(qs,observed=True).sum()/p.sum()).items()},elasticity=float(np.polyfit(x,y,1)[0]),max_visits=float(n.max()),zero=float((n==0).mean()))
{"prepare":prepare,"run":run}[step]()
