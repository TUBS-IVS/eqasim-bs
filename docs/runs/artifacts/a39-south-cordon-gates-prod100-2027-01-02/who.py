import pandas as pd,pickle
N,L=pickle.load(open("cold.pkl","rb"))
d=pd.read_csv("station_legs.csv.gz",sep=";",names=["p","dep","s","e","st"],dtype=str)
p=pd.read_csv("persons.csv.gz",sep=";",dtype=str).set_index("person");d["g"]=d.p.map(p.subpopulation).fillna("resident");d["out"]=d.p.map(p.isOutside)
mid=lambda i:((N[L[i]["from"]][0]+N[L[i]["to"]][0])/2,(N[L[i]["from"]][1]+N[L[i]["to"]][1])/2)
d["sx"],d["sy"]=zip(*d.s.map(mid));d["ex"],d["ey"]=zip(*d.e.map(mid));d.to_pickle("who.pkl");print(len(d))
for z,n in(("3476","Binder"),("3475","Baddeckenstedt"),("3474","Osterlinde"),("3473","Lichtenberg"),("3470","Thiede"),("3335","Rueningen"),("3419","B6 Bergmuehle"),("3484","A2 Watenb"),("3306","A2 Peine")):
    x=d[d.st.str.contains(z)];print("==",n,len(x),x.g.value_counts().to_dict())
    for c in("s","e"):
        t=x[c].value_counts();print("  top",c,[(i,int(k),[round(v/1000,1) for v in mid(i)],L[i]["a"].get("osm:way:highway")) for i,k in t.head(6).items()])
