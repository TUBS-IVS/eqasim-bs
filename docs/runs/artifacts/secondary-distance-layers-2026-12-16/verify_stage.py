"""The committed stage code on the cached 100 % run: former settings (``off``) against the new ones (``new``).

Same directory, SCR and TRIPS as measure_arms.py, with the commit of this change on PYTHONPATH.
``off`` asserts that layers, desired distances and solver seed equal those of commit 721a316e3.
"""

import sys,os,json,pickle,time,dataclasses,logging,tempfile,numpy as np,pandas as pd,yaml
S=os.environ["SCR"]
from scripts import calibrate_secondary_scorer as cal
from braunschweig.popsim import distance_distributions as dd
from braunschweig.synthesis.locations import secondary_chainsolvers as sc
logging.basicConfig(level=logging.INFO,format="%(message)s")
C="../cache"; BASE=yaml.safe_load(open(C+"/.merged_config.yml"))
def prepare(tag):
    run=dict(BASE,config=dict(BASE["config"]))
    if tag=="off": run["config"].update(secondary_distance_region_factors=False,secondary_distance_legacy_mode_factors=True)
    ctx=cal.CachedStageContext(C,run,sc.configure)
    dctx=cal.CachedStageContext(C,run,dd.configure); dctx.path=lambda:S+"/report_"+tag; os.makedirs(S+"/report_"+tag,exist_ok=True)
    D=dd.execute(dctx); ctx._stages["braunschweig.popsim.distance_distributions"]=D
    old=pd.read_pickle(__import__("glob").glob(C+"/braunschweig.popsim.distance_distributions__*.p")[0])
    same=all(np.array_equal(a["cdf"],b["cdf"]) and np.array_equal(a["values"],b["values"]) for p in old for m in old[p] for a,b in zip(old[p][m]["distributions"],D[p][m]["distributions"])); print("layers equal to the cached stage:",same,"keys",set(old)==set(D)); assert same
    with open(os.environ["TRIPS"],"rb") as f: t=pd.DataFrame(pickle.load(f),index=pickle.load(f))
    n="synthesis.population.trips.final"; ctx._stages[ctx._aliases.get(n,n)]=t
    cols=("H_ID P_ID W_ID W_ZWECK W_ZWD W_GEW hvm_imp kernwo W_RBW W_SZS W_SZM W_AZS W_AZM wegmin_imp1 wegkm_imp W_SO1 W_FOLGETAG").split(); memo={}
    def loader(d):
        if d not in memo: memo[d]=pd.read_csv(os.path.join(d,"MiD2023_Wege.csv"),usecols=cols,low_memory=False)
        return memo[d]
    sc._shared_mid_wege_loader=lambda:loader
    inp=cal.prepare_inputs(ctx); st={k:v for k,v in inp.diagnostics["subtype_draws"].items() if k.startswith(("region","anchor"))}; print("COUNTS",tag,st)
    if tag=="off":
        ref=pickle.load(open(S+"/inputs.pkl","rb"))[0]; assert ref.plans_df.distance_meters.equals(inp.plans_df.distance_meters) and ref.base_seed==inp.base_seed; print("OFF reproduces the PR plan distances and seed exactly")
    inp.solver_settings=dataclasses.replace(inp.solver_settings,configured_procs=int(os.environ.get("W","26"))); return inp,st
cov=cal.load_covered_municipalities(cal.DEFAULT_SRV_COVERED_MUNICIPALITIES); srv=cal.load_srv_destination_shares(cal.DEFAULT_SRV_DESTINATION_SHARES); w12=cal.load_w12_band_shares("eqasim-data/data/braunschweig/mid")
rs=pd.read_csv(S+"/rs7.csv",dtype={"ags":str}).set_index("ags").rs7
for tag in sys.argv[1:]:
    inp,st=prepare(tag); spec=cal.scorer_spec_for(inp,{"secondary_scorer_attr_transform":"log","secondary_scorer_weights_by_potential":None})
    res,failed=cal.solve_plans(inp,spec); l=cal.measure_legs(inp,res,failed); tr=cal.model_trips(l,cov,inp.fixed_legs,home_ags_by_household=inp.home_ags_by_household)
    cmp=cal.leave_home_comparison(srv,cal.destination_shares(tr,"weight",min_cell_trips=30,n_replicates=50,seed=1))
    l["rs7"]=l.home_municipality.map(rs)
    R=dict(tag=tag,counts=st,emd=cal.w12_emd_by_purpose(l,w12),leave=json.loads(cmp.to_json(orient="records")),
      rs7=json.loads(l.groupby(["rs7","srv_activity_group"]).agg(n=("realised_km","size"),km=("realised_km","mean"),want=("desired_km","mean")).reset_index().to_json(orient="records")),
      kreis=json.loads(l[l.home_municipality.isin(cov)].assign(k=lambda x:x.home_municipality.str[:5]).groupby(["k","srv_activity_group"]).agg(n=("realised_km","size"),km=("realised_km","mean"),med=("realised_km","median"),want=("desired_km","mean")).reset_index().to_json(orient="records")),
      mode=json.loads(l.groupby(["main_purpose","mode"]).agg(n=("realised_km","size"),km=("realised_km","mean"),want=("desired_km","mean")).reset_index().to_json(orient="records")))
    json.dump(R,open(f"{S}/impl_{tag}.json","w"),default=float); print("IMPL",tag,R["emd"],flush=True)
