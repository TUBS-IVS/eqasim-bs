import pickle,sys,heapq
N,L=pickle.load(open(sys.argv[1]+".pkl","rb"))
out={};inn={}
for i,l in L.items():
    if "car" in l["modes"].split(","): out.setdefault(l["from"],[]).append(i); inn.setdefault(l["to"],[]).append(i)
tt=lambda i:L[i]["length"]/L[i]["freespeed"]
def sp(s,t,cost,ban=()):
    D={s:0};P={};Q=[(0,s)];done=set()
    while Q:
        d,n=heapq.heappop(Q)
        if n in done: continue
        done.add(n)
        if n==t: break
        for i in out.get(n,[]):
            if i in ban: continue
            m=L[i]["to"];c=d+cost(i)
            if c<D.get(m,1e18): D[m]=c;P[m]=i;heapq.heappush(Q,(c,m))
    r=[];n=t
    while n!=s: i=P[n];r.append(i);n=L[i]["from"]
    return r[::-1]
def show(r):
    print(f"  len {sum(L[i]['length'] for i in r):.0f} m, free {sum(map(tt,r)):.1f} s, links {len(r)}")
    last=None
    for i in r:
        l=L[i];a=l["a"];print("   ",i,a.get("osm:way:highway"),a.get("osm:way:id"),f'L={l["length"]:.0f} v={l["freespeed"]*3.6:.0f} n={l["permlanes"]:.0f} c={l["capacity"]:.0f} incoming={len(inn[l["to"]])} {l["from"]}->{l["to"]} xy={N[l["from"]]}')
if len(sys.argv)>2: cases=eval(sys.argv[2])
else: cases=[("east",L["541549"]["from"],L["541553"]["to"],{"312077"}),("west",L["541554"]["from"],L["541548"]["to"],{"541551"})]
for n,s,t,b in cases:
    print("==",n,"motorway");show(sp(s,t,tt))
    print("==",n,"best alternative");show(sp(s,t,tt,b))
