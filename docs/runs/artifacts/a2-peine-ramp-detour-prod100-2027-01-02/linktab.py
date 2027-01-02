import pickle,sys
N,L=pickle.load(open(sys.argv[1]+".pkl","rb"))
inn={}
for i,l in L.items(): inn.setdefault(l["to"],[]).append(l["capacity"])
# DefaultCrossingPenalty of commit 8f0d5d75: link itself is among the in-links, so every multi-in-link node penalises all
corr=set("541549 541556 615120 615121 312077 312078 541558 541553 413139 541628 333369 615123 615122 541617 541630 284299 284300 541616 541629 333324 541618 541554 541557 541550 541551 541552 615126 615127 541548 250278 541609 591417 541607 541614 40002 40003 40004 615125 615124 541608 541615 541606".split())
n=0
with open(sys.argv[1]+"_links.tsv","w",newline="\n") as f:
    for i,l in L.items():
        if "car" not in l["modes"].split(",") and "truck" not in l["modes"].split(","): continue
        p=4.2 if len(inn[l["to"]])!=1 else 0.0; n+=p>0
        f.write(f'{i}\t{l["length"]}\t{l["freespeed"]}\t{p}\t{int(i in corr)}\n')
print(len(L),n)
