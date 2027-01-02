import gzip,re,numpy as np,pandas as pd,pickle,glob,sys,os
from scipy.sparse import csr_matrix;from scipy.sparse.csgraph import dijkstra;from scipy.spatial import cKDTree
sys.path.insert(0,os.path.expanduser("~/prod100_i748_joint_20261211b/eqasim-bs"));C=os.path.expanduser("~/prod100_i748_joint_20261211b/cache/")
g=pickle.load(open(glob.glob(C+"braunschweig.data.cordon_gemeinden__*.p")[0],"rb"));r=g.geometry.representative_point();pd.DataFrame(dict(ars5=g.ars5,ewz=g.ewz,x=r.x,y=r.y)).to_csv("gem.csv.gz",index=False)
F=os.path.expanduser("~/eqasim-bs/eqasim-data/data/braunschweig/freight/german-wide-freight-v3/germany-europe-network.xml.gz")
nr=re.compile(r'<node id="([^"]+)" x="([^"]+)" y="([^"]+)"');lr=re.compile(r'<link id="([^"]+)" from="([^"]+)" to="([^"]+)" length="([^"]+)" freespeed="([^"]+)"')
ix={};xy=[];a=[];b=[];c=[]
for line in gzip.open(F,"rt"):
    m=nr.search(line)
    if m: ix[m[1]]=len(xy);xy.append((float(m[2]),float(m[3])));continue
    m=lr.search(line)
    if m: a.append(ix[m[2]]);b.append(ix[m[3]]);c.append(float(m[4])/min(float(m[5]),130/3.6))
xy=np.array(xy);print("net",len(xy),len(a),xy.min(0),xy.max(0))
np.savez_compressed("gnet.npz",xy=xy,a=a,b=b,c=c)
