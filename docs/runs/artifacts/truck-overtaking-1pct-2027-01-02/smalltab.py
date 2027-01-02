import pickle
N,L=pickle.load(open("small.pkl","rb"));_,C=pickle.load(open("cold.pkl","rb"));inn={}
for l in L.values(): inn.setdefault(l["to"],[]).append(l)
corr={(C[x.split("\t")[0]]["from"],C[x.split("\t")[0]]["to"]):x.split("\t")[0] for x in open("corr_links.tsv").read().split("\n") if x}
n=0;m={}
with open("small_links.tsv","w",newline="\n") as f:
    for i,l in L.items():
        if not {"car","truck"}&set(l["modes"].split(",")): continue
        k=corr.get((l["from"],l["to"]));n+=k is not None
        if k: m[i]=k
        f.write(f'{i}\t{l["length"]}\t{l["freespeed"]}\t{4.2 if len(inn[l["to"]])!=1 else 0.0}\t{int(k is not None)}\n')
pickle.dump(m,open("small_map.pkl","wb"));print("corridor links found",n)
