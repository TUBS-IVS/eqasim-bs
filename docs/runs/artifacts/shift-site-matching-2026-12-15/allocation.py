"""Recompute assigned classes for the external stock, without generating new diaries."""

import os
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import yaml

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
out = []
from braunschweig.synthesis.shift_days.resident_class_shares_stage import (
    residents_at_work,
)

for arm in ("archive", "pr792", "peine", "optimal", "campus_legacy", "campus"):
    baseline = arm in ("archive", "pr792")
    base = Path(arm)
    work = (get("workplace_exchange_stage") if baseline else pd.read_pickle(base / "work.p"))[0]
    loc = pl if baseline else pd.read_pickle(base / "places.p")
    if arm == "archive":
        shares = resident
    else:
        residents, missing, reasons = residents_at_work(pd.read_pickle(base / "day.p"), work, loc)
        shares = cls.resident_class_shares(
            residents, prior_strength=cfg["braunschweig.shift_days.resident_share_prior_strength"]
        )
        print(arm, "visits", len(residents) + missing, "no place", missing, "unreadable", reasons, flush=True)
        shares.to_csv(base / "calculated_shares.csv", index=False)
    a = ic._class_agents(
        p.person_id.to_numpy(), t.realised_district.to_numpy(), p.work_location_id.to_numpy(), loc
    )
    labels = cls.allocate_incommuter_classes(
        a, shares, random_seed=1234, site_floor_shares=floors, night=True
    ).to_numpy()
    focus = a.site_id.eq("vw_wolfsburg_stammwerk")
    for group, idx in [
        ("city", a.town.fillna("").str.startswith("03103")),
        ("plant", focus),
        ("hospital", a.site_id.eq("klinikum_peine")),
    ]:
        out.append(
            dict(
                arm=arm,
                scope=group,
                stock=idx.sum(),
                early=(labels[idx] == "early").sum(),
                late=(labels[idx] == "late").sum(),
                evening=(labels[idx] == "evening").sum(),
                different_from_archive=(labels[idx] != allocated[idx]).sum(),
            )
        )
df = pd.DataFrame(out)
print(df.to_string(index=False))
df.to_csv("external_allocations.csv", index=False)
