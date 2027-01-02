"""Crop the cleaned OSM export to complete ways with a node in a lon/lat box. Usage: crop_osm.py IN.osm.gz OUT.osm.gz W S E N"""
import gzip,re,sys
src,out=sys.argv[1:3];w,s,e,n=map(float,sys.argv[3:])
rid=re.compile(r' id="(-?\d+)"');rla=re.compile(r' lat="([-\d.]+)"');rlo=re.compile(r' lon="([-\d.]+)"');rref=re.compile(r'<nd ref="(-?\d+)"')
def scan(f):
    buf=None
    for line in f:
        t=line.lstrip()
        if buf is None:
            if t.startswith(("<node","<way","<relation")):
                if "/>" in t: yield t[1:4],line
                else: buf=[line];k=t[1:4]
        else:
            buf.append(line)
            if t.startswith(("</node","</way","</relation")): yield k,"".join(buf);buf=None
inside=set();ways=[];need=set();rel=[]
with gzip.open(src,"rt",encoding="utf-8") as f:
    for k,x in scan(f):
        if k=="nod":
            la=float(rla.search(x)[1]);lo=float(rlo.search(x)[1])
            if s<=la<=n and w<=lo<=e: inside.add(rid.search(x)[1])
        elif k=="way":
            r=rref.findall(x)
            if not inside.isdisjoint(r): ways.append(x);need.update(r)
wid={rid.search(x)[1] for x in ways}
with gzip.open(src,"rt",encoding="utf-8") as f,gzip.open(out,"wt",encoding="utf-8") as o:
    o.write('<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6">\n')
    for k,x in scan(f):
        if k=="nod" and rid.search(x)[1] in need: o.write(x)
        elif k=="way": break
    for x in ways: o.write(x)
    o.write("</osm>\n")
print(len(ways),"ways",len(need),"nodes")
