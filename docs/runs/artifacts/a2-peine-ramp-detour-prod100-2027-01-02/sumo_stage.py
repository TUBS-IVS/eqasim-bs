"""Run the production stage matsim.scenario.supply.osm with road_network_builder=sumo on an OSM crop (no synpp, scratch only)."""
import sys,os,yaml,types,logging
logging.basicConfig(level=logging.INFO)
REPO,CROP,OUT,RUN=sys.argv[1:5];sys.path.insert(0,REPO);os.chdir(REPO)
base=yaml.safe_load(open("configs/base_bs.yml"))["config"];base.update(yaml.safe_load(open(RUN))["config"])
base.update(java_memory="6G",export_detailed_network=False,java_binary=os.path.expanduser("~/tools/jdk-25.0.3+9/bin/java"))
import matsim.scenario.supply.osm as stage
C=os.path.expanduser("~/prod100_sumo_20261219/prod-sumo/cache/")
P={"data.osm.cleaned":CROP,"matsim.runtime.pt2matsim":C+"matsim.runtime.pt2matsim__63258fbf8a6ba20f257ece51566899e8.cache"}
class Ctx:
    def config(self,k,default=None,volatile=False):
        if default is not None: base.setdefault(k,default)
        return base.get(k)
    def path(self,name=None): return OUT if name is None else P[name]
    def stage(self,name):
        return types.SimpleNamespace(crs="EPSG:25832") if name=="data.spatial.iris" else None
c=Ctx();stage.configure(c);import matsim.runtime.pt2matsim as q;q.configure(c);print({k:base[k] for k in base if "sumo" in k or "road" in k or "freespeed" in k});stage.execute(c)
