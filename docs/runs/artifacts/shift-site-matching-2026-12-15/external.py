"""Reproduce the external-worker attendance replay from #792. Keep the candidate diaries fixed."""

import os
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import yaml

from braunschweig.synthesis import external_worker_days as ext
from braunschweig.synthesis import incommuters as ic
from braunschweig.synthesis.shift_days import incommuter_classes as cls

old = Path(os.environ["OLD"])


def get(name):
    (file,) = (old.parent / "cache").glob("*." + name + "__*.p")
    return pd.read_pickle(file)


cfg = yaml.safe_load(Path("configs/base_bs.yml").read_text())["config"]
cfg["data_path"] = str(old / cfg["data_path"])
floors = ic._read_site_floor_shares(ic._floor_table_paths(SimpleNamespace(config=cfg.__getitem__)))
frames = get("synthesis.incommuters")
v = frames["validation"]
p = frames["persons"]
t = frames["gate_times"]
assert (p.person_id.to_numpy() == t.person_id.to_numpy()).all()
pl = get("workplace_places_stage")
resident = get("resident_class_shares_stage")
agents = ic._class_agents(
    p.person_id.to_numpy(), t.realised_district.to_numpy(), p.work_location_id.to_numpy(), pl
)
allocated = cls.allocate_incommuter_classes(
    agents, resident, random_seed=1234, site_floor_shares=floors, night=True
).to_numpy()
km, miss = ic._agent_commute_km(
    t.home_x,
    t.home_y,
    t.work_x,
    t.work_y,
    t.entry_kind == "real_origin",
    v.ars5.to_numpy(),
    get("cordon_gemeinden"),
    ic.ROUTED_DETOUR_FACTOR,
)
assert not miss
ext.apply(frames, km, allocated, pd.read_csv("external.csv", comment="#", dtype={"land": str}), 1234)
d = frames["employment_days"].merge(
    pl[["location_id", "town", "site_id"]], left_on="work_location_id", right_on="location_id", validate="m:1"
)
d["wolfsburg"] = d.town.str.startswith("03103")
d["vw"] = d.site_id.eq("vw_wolfsburg_stammwerk")
d["late"] = d.plan_class.eq("late")
d["late_visiting"] = d.late & d.workplace_visit
print("total", len(d), d.workplace_visit.sum())
for name, q in [("city", d[d.wolfsburg]), ("plant", d[d.vw])]:
    print(name, len(q), q.workplace_visit.sum(), q.loc[q.workplace_visit].plan_class.value_counts().to_dict())
    print(
        q.groupby("ars5")[["workplace_visit", "late", "late_visiting"]]
        .agg({"workplace_visit": ["size", "sum"], "late": "sum", "late_visiting": "sum"})
        .sort_values(("late_visiting", "sum"), ascending=False)
        .head(8)
        .to_string()
    )
assert (
    len(d) == 68630
    and d.vw.sum() == 9365
    and d[d.vw].workplace_visit.sum() == 4682
    and d[d.vw].late_visiting.sum() == 783
)
print(frames["day_quota_audit"].to_string(index=False)[:590])
