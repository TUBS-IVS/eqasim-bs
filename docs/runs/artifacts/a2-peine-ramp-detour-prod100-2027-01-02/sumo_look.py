import pickle,math,heapq
N,L=pickle.load(open("sumo.pkl","rb"));C,CL=pickle.load(open("cold.pkl","rb"))
rel=[l for l in L.values() if "car" in l["modes"].split(",")]
t=lambda l:str(l["a"].get("osm:way:highway") or l["a"].get("type"))
print(len(L),list(L.values())[0])
import collections;print(collections.Counter((t(l),round(l["freespeed"]*3.6)) for l in rel if "motorway" in t(l)).most_common(20))
def near(x,y,cand): return min(cand,key=lambda n:math.hypot(N[n][0]-x,N[n][1]-y))
mw={n for l in rel if t(l).endswith("motorway") for n in(l["from"],l["to"])}
out={};inn={}
for l in rel: out.setdefault(l["from"],[]).append(l)
for l in L.values(): inn.setdefault(l["to"],[]).append(l)
def sp(s,t_,ban=()):
    D={s:0};P={};Q=[(0,s)];dn=set()
    while Q:
        d,n=heapq.heappop(Q)
        if n in dn: continue
        dn.add(n)
        if n==t_: break
        for l in out.get(n,[]):
            if l["id"] in ban: continue
            c=d+l["length"]/l["freespeed"]
            if c<D.get(l["to"],1e18): D[l["to"]]=c;P[l["to"]]=l;heapq.heappush(Q,(c,l["to"]))
    if t_ not in P: return None
    r=[];n=t_
    while n!=s: r.append(P[n]);n=P[n]["from"]
    return r[::-1]
for nm,a,b in(("east","541549","541553"),("west","541554","541548")):
    s=near(*C[CL[a]["from"]],mw);e=near(*C[CL[b]["to"]],mw)
    print("==",nm,[round(math.dist(N[s],C[CL[a]["from"]])),round(math.dist(N[e],C[CL[b]["to"]]))])
    m=sp(s,e)
    def show(r,k):
        if not r: print(k,None);return
        pen=sum(4.2 for l in r if len(inn[l["to"]])!=1)
        print(k,f'len {sum(l["length"] for l in r):.0f} free {sum(l["length"]/l["freespeed"] for l in r):.1f}s penalty {pen:.1f} at80 {sum(l["length"]/min(l["freespeed"],80/3.6) for l in r):.1f}s')
        for l in r: print("   ",l["id"],t(l),f'L={l["length"]:.0f} v={l["freespeed"]*3.6:.0f} n={l["permlanes"]:.0f} c={l["capacity"]:.0f} in={len(inn[l["to"]])} {l["modes"]}')
    show(m,"best"); 
    if m:
        mm=[l for l in m if t(l).endswith("motorway")];mid=mm[len(mm)//2]; show(sp(s,e,{mid["id"]}),"alternative")
