"""Run 100% reporting-day stages against the trusted 11 December input archive."""

import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import yaml

from braunschweig.analysis.synthesis import work_time_classes_vs_srv as V
from braunschweig.synthesis.commute_day import state_stage, trips_day_stage
from braunschweig.synthesis.shift_days import workplace_exchange_stage as EX
from braunschweig.synthesis.shift_days import workplace_places_stage as PL

old = Path(os.environ["OLD"])
cache = old.parent / "cache"
arm = sys.argv[1]
folder = Path(arm).resolve()
assert arm in ("pr792", "peine", "optimal", "campus_legacy", "campus")
folder.mkdir(exist_ok=False)
base = yaml.safe_load(Path("configs/base_bs.yml").read_text())
cfg = base["config"]
cfg.update(yaml.safe_load((old.parent / "run.yml").read_text())["config"])
cfg["output_path"] = str(folder / "output")
cfg["data_path"] = str(old / cfg["data_path"])
for key in list(cfg):
    if key.endswith((".mid_dir", ".mid_raw_path")):
        cfg[key] = str(old / cfg[key])
aliases = base["aliases"]
t0 = time.time()


class Replay:
    def __init__(self):
        self.stages = {}
        self.paths = {}
        self.active = None

    def path(self, name=None):
        if name is None:
            return str(self.paths[self.active])
        name = aliases.get(name, name)
        if name in self.paths:
            return str(self.paths[name])
        (path,) = cache.glob(name + "__*.cache")
        return str(path)

    def set_info(self, key, info):
        (self.paths[self.active] / (key + ".json")).write_text(json.dumps(info, default=str))

    def config(self, key, *default, **options):
        if default:
            cfg.setdefault(key, default[0])
        return cfg[key]

    def stage(self, name, *args, **kwargs):
        if self.active is None:
            return
        name = aliases.get(name, name)
        if name not in self.stages:
            print("load", name, flush=True)
            (file,) = cache.glob(name + "__*.p")
            self.stages[name] = pd.read_pickle(file)
        return self.stages[name]

    def run(self, module):
        self.active = None
        module.configure(self)
        self.active = module.__name__
        root = folder / self.active
        root.mkdir(exist_ok=True)
        self.paths[self.active] = root
        start = time.time()
        print("run", self.active, flush=True)
        result = module.execute(self)
        self.stages[self.active] = result
        print("done", self.active, round(time.time() - start), round(time.time() - t0), flush=True)


r = Replay()
if arm != "pr792":
    cfg["braunschweig.shift_days.excluded_site_buildings"] = yaml.safe_load(Path("model.yml").read_text())[
        "config"
    ]["braunschweig.shift_days.excluded_site_buildings"]
    if arm in ("campus_legacy", "campus"):
        cfg["braunschweig.shift_days.excluded_site_buildings"].extend(
            ["DENIAL01000051ld", "DENIAL9100005LI9", "DENIAL9100005Na5"]
        )
    cfg["braunschweig.shift_days.exchange_sensitivity_weights"] = []
    cfg["braunschweig.shift_days.optimize_reservations"] = arm in ("optimal", "campus")
    r.run(PL)
    # Retain aggregate per-cell counts from the applied exchange for diagnosis.
    exchange = EX._exchange.exchange_pairs

    def record(*args, **kwargs):
        pairs = exchange(*args, **kwargs)
        if kwargs.get("site_reservations") is not None:
            pairs.attrs["reserved"].to_csv(folder / "reservations.csv", index=False)
        return pairs

    EX._exchange.exchange_pairs = record
    try:
        r.run(EX)
    finally:
        EX._exchange.exchange_pairs = exchange
    pd.to_pickle(r.stages[EX.__name__], folder / "work.p")
    pd.to_pickle(r.stages[PL.__name__], folder / "places.p")
    r.stages = {
        n: v
        for n, v in r.stages.items()
        if n
        in (
            PL.__name__,
            EX.__name__,
            aliases["synthesis.population.trips"],
            aliases["synthesis.population.spatial.home.locations"],
        )
    }

for mod, tag in [(state_stage, "state"), (trips_day_stage, "day")]:
    f = folder / (tag + ".p")
    r.run(mod)
    pd.to_pickle(r.stages[mod.__name__], f)
r.run(V)
