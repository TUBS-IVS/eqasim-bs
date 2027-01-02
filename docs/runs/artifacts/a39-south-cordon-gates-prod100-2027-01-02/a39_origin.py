import pandas as pd,numpy as np,pickle,sys;sys.stdout.reconfigure(line_buffering=True)
d=pd.read_pickle("who.pkl");d["p"]=pd.to_numeric(d.p,errors="coerce");d=d.dropna(subset=["p"]);d["p"]=d.p.astype(int)
ic=pd.read_csv("ic.csv.gz",dtype={"ars5":str});ic["p"]=ic.person_id-16;ic=ic.set_index("p")
N,L=pickle.load(open("cold.pkl","rb"));G={"345115","345119"}
t=d[d.g=="incommuter"].sort_values(["p","dep"]).drop_duplicates("p");t=t.join(ic,on="p");e=np.hypot(t.ex-t.wx,t.ey-t.wy);print("match check: share work within 1 km",(e<1000).mean(),"home-start within 1km",(np.hypot(t.sx-t.hx,t.sy-t.hy)<1000).mean())
KN={"03241":"Region Hannover","03254":"Hildesheim","03155":"Northeim","03159":"Goettingen","03255":"Holzminden","03252":"Hameln","03257":"Schaumburg","15085":"Harz","03351":"Celle","03151":"Gifhorn"}
for nm,z in(("A7 gate & Baddeckenstedt",G),):
    x=t[t.st.str.contains("3475")&(t.s.isin(z)|t.e.isin(z))];print(nm,len(x));k=x.ars5.map(KN).fillna(x.ars5);print(k.value_counts().head(12).to_dict());print(x.entry_kind.value_counts().to_dict())
    hz=x[x.ars5=="03241"];print("Hannover homes grid (10km)",hz.groupby([(hz.hx//10000*10).astype(int),(hz.hy//10000*10).astype(int)]).size().sort_values(ascending=False).head(8).to_dict())
    o=x[~x.ars5.isin(["03241","03254"])];print("others homes",o.groupby(["ars5",(o.hx//20000*20).astype(int),(o.hy//20000*20).astype(int)]).size().sort_values(ascending=False).head(12).to_dict())
a=t[t.st.str.contains("3306|3484")];print("A2 users by Kreis",a.ars5.map(KN).fillna(a.ars5).value_counts().head(10).to_dict())
c=pd.read_csv("commutes.csv.gz").drop_duplicates("person_id").set_index("person_id")
r=d[(d.g=="resident")&d.st.str.contains("3475")&(d.s.isin(G)|d.e.isin(G))].drop_duplicates("p").join(c,on="p");print("residents via gate",len(r),"with work",r.wx.notna().sum());rr=r.dropna(subset=["wx"]);print("work cells 20km",rr.groupby([(rr.wx//20000*20).astype(int),(rr.wy//20000*20).astype(int)]).size().sort_values(ascending=False).head(14).to_dict());rr["hk"]=0;print("home cells",rr.groupby([(rr.hx//20000*20).astype(int),(rr.hy//20000*20).astype(int)]).size().sort_values(ascending=False).head(8).to_dict())
p=pd.read_csv("pendler.csv.gz",dtype=str);print(p.head(2),p.columns.tolist());p["flow"]=p.flow.astype(float);Z={"03101","03102","03103","03151","03153","03154","03157","03158"}
for z in("03254","03241","03155","03159"):
    print(KN[z],"in",p[(p.orig_ars==z)&p.dest_ars.isin(Z)].groupby("dest_ars").flow.sum().to_dict(),"out",p[(p.dest_ars==z)&p.orig_ars.isin(Z)].groupby("orig_ars").flow.sum().to_dict())
pickle.dump((d,ic,c,t),open("a39.pkl","wb"))
