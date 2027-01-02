import pickle
N,L=pickle.load(open("cold.pkl","rb"))
ids=[x.split("\t") for x in open("cold_links.tsv").read().split("\n") if x]
with open("corr_links.tsv","w",newline="\n") as f:
    for i,_,_,p,c in ids:
        if c=="1":
            l=L[i];a=N[l["from"]];b=N[l["to"]]
            f.write("\t".join(map(str,[i,l["from"],l["to"],a[0],a[1],b[0],b[1],l["length"],l["freespeed"],l["capacity"],l["permlanes"],p,l["a"]["osm:way:highway"]]))+"\n")
