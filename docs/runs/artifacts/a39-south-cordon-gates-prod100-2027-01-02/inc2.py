import pickle,glob,sys,pandas as pd,os,geopandas as gpd
sys.path.insert(0,os.path.expanduser("~/prod100_i748_joint_20261211b/eqasim-bs"))
C=os.path.expanduser("~/prod100_i748_joint_20261211b/cache/")
def rd(n): return pickle.load(open(glob.glob(C+n+"__*.p")[0],"rb"))
i=rd("braunschweig.synthesis.incommuters");l=i["locations"];x=l.geometry.apply(lambda g:g.x);y=l.geometry.apply(lambda g:g.y);l=l.assign(x=x,y=y)
h=l[l.activity_index==0].set_index("person_id");w=l[l.activity_index==1].set_index("person_id")
o=pd.DataFrame(dict(hx=h.x,hy=h.y,wx=w.x,wy=w.y));v=i["validation"].set_index(i["persons"].person_id.values);o=o.join(v[["ars5","mode","entry_kind","gate_id","day_kind"]]);o.to_csv("ic.csv.gz")
rd("braunschweig.data.census.pendler").to_csv("pendler.csv.gz",index=False)
g=rd("braunschweig.synthesis.cordon_gates")["gates"];g["x"]=g.geometry.x;g["y"]=g.geometry.y;g.drop(columns="geometry").to_csv("gates.csv",index=False)
P=os.path.expanduser("~/prod100_cold_20261205/eqasim-bs/eqasim-data/output_bs_100pct_allfeat_popsim/braunschweig_100pct_allfeat_popsim_commutes_pre_portal.gpkg")
c=gpd.read_file(P);print(c.columns.tolist(),len(c));b=c.geometry
c["hx"]=b.apply(lambda q:q.coords[0][0]);c["hy"]=b.apply(lambda q:q.coords[0][1]);c["wx"]=b.apply(lambda q:q.coords[-1][0]);c["wy"]=b.apply(lambda q:q.coords[-1][1]);c.drop(columns="geometry").to_csv("commutes.csv.gz",index=False)
