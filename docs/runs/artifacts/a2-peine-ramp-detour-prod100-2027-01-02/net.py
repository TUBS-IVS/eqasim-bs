import gzip,sys,pickle
from xml.etree.ElementTree import iterparse
def load(p):
    N={};L={}
    cur=None
    for ev,e in iterparse(gzip.open(p),events=("start","end")):
        if ev=="start":
            if e.tag=="node": N[e.get("id")]=(float(e.get("x")),float(e.get("y")))
            elif e.tag=="link": cur=dict(e.attrib); cur["a"]={}
        else:
            if e.tag=="attribute" and cur is not None: cur["a"][e.get("name")]=e.text
            elif e.tag=="link":
                for k in("length","freespeed","capacity","permlanes"): cur[k]=float(cur[k])
                L[cur["id"]]=cur;cur=None
            if e.tag in("link","node"): e.clear()
    return N,L
if __name__=="__main__":
    for a in sys.argv[1:]: pickle.dump(load(a+".xml.gz"),open(a+".pkl","wb"))
