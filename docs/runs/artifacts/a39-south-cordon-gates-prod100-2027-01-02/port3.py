import pickle,glob,sys,os,pandas as pd,traceback
sys.path.insert(0,os.path.expanduser("~/prod100_i748_joint_20261211b/eqasim-bs"));C=os.path.expanduser("~/prod100_i748_joint_20261211b/cache/")
o=pickle.load(open(glob.glob(C+"braunschweig.synthesis.portal_trips.stage__*.p")[0],"rb"));a=o["anchors"];a["gx"]=a.geometry.x;a["gy"]=a.geometry.y;a.drop(columns="geometry").to_csv("anchors.csv.gz",index=False);print(len(a))
for f in sorted(glob.glob(C+"*gemeinden*.p")+glob.glob(C+"*external*.p")+glob.glob(C+"*secondary_candidates*.p")+glob.glob(C+"*spatial.kreis*.p")):
    try:
        q=pickle.load(open(f,"rb"));print(os.path.basename(f)[:70],type(q).__name__,getattr(q,"shape",""),list(getattr(q,"columns",q if isinstance(q,dict) else []))[:14])
    except Exception as e: print(f[-60:],str(e)[:100])
