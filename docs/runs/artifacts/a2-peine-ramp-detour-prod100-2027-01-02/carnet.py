import pickle,csv
N,L=pickle.load(open("cold.pkl","rb"));pen={x.split("\t")[0]:x.split("\t")[3] for x in open("cold_links.tsv")}
B={}
for r in csv.DictReader(open("../bast-count-comparison-prod100-2026-12-08/station_links.csv")):
    for k in("link_a","link_b"):
        if r[k]: B[r[k]]=r["DZ_Nr"]
ni={n:i for i,n in enumerate(N)}
with open("cold_carnet.tsv","w",newline="\n") as f:
    for i,l in L.items():
        if "car" in l["modes"].split(","):
            f.write(f'{i}\t{ni[l["from"]]}\t{ni[l["to"]]}\t{l["length"]}\t{l["freespeed"]}\t{pen[i]}\t{B.get(i,"-")}\t{l["a"].get("osm:way:highway")}\n')
