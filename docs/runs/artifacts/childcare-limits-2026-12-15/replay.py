"""Run facility, day and membership code on archived 100% data, no shared cache writes."""

import os
from pathlib import Path
import logging
import pandas as pd
from child_archive import cfg, Context, root
from braunschweig.data.schools import kita_facilities as kt
from braunschweig.synthesis.locations import education_gravity as eg
from braunschweig.synthesis.regular_locations import stage as r

v = Path(os.environ["V"])
out = Path(os.environ["OUT"])
logging.basicConfig(level=logging.INFO)


class Replay(Context):
    def path(self, key=None):
        return super().path(key) if key else str(v)


ctx = Replay()
r.configure(ctx)
eg.configure(ctx)
kt.configure(ctx)
ctx.configured = True
ctx.overrides["eqasim_common.locations.education"] = pd.read_pickle(root / "education_sites.p")
original_data = cfg["data_path"]
cfg["data_path"] = str(Path("eqasim-data/data").resolve())
cfg["nds_kitas_path"] = str(Path(original_data) / cfg["nds_kitas_path"])
assert cfg["kita_estimated_limits"] and cfg["sampling_rate"] == 1.0 and cfg["kita_capacity_limits"]
old_draw, old_sites, old_reg = pd.read_pickle(out / "P_private.p")
cfg["kita_estimated_limits"] = False
previous = kt.execute(ctx)
expected = old_sites.drop(columns=["commune_id"])
pd.testing.assert_frame_equal(
    previous.sort_values("location_id").reset_index(drop=True)[expected.columns],
    expected,
    check_exact=True,
    check_dtype=False,
)
assert "limit_estimated" not in previous
cfg["kita_estimated_limits"] = True
p = kt.execute(ctx)
assert p.limit_estimated.sum() == 741
p0 = p.sort_values("location_id").reset_index(drop=True)
assert p0.limit_estimated.sum() == 741
assert p0.loc[p0.limit_estimated, "limit_total"].sum() == 52766
print("CATALOGUES exact", len(p), float(p.register_capacity.sum()))
cfg["data_path"] = original_data
ctx.overrides[r.KITA] = p
full = eg.execute(ctx)
draw = full.loc[full.routed_level == "kindergarten"].copy()
loc = draw.set_index("person_id").location_id
print(
    "Changed day destinations",
    int((loc.loc[old_draw.person_id].to_numpy() != old_draw.location_id.to_numpy()).sum()),
)
assert len(loc) == 43519 and loc.index.is_unique and loc.notna().all()
xy = p.set_index("location_id").loc[draw.location_id].geometry
assert all(xy.reset_index(drop=True).geom_equals(draw.geometry.reset_index(drop=True)))


ctx.overrides.pop("eqasim_common.locations.education")
del full
persons = ctx.stage(r.ENRICHED_STAGE)
zones = ctx.stage(r.HOME_ZONES_STAGE)[["household_id", "departement_id", "commune_id"]].drop_duplicates()
day = ctx.stage("braunschweig.synthesis.shift_days.workplace_exchange_stage")[1].copy()
where = day.routed_level == "kindergarten"
chosen = draw.set_index("person_id").loc[day.loc[where, "person_id"]]
for col in ("geometry", "location_id"):
    day.loc[where, col] = chosen[col].values
work = ctx.stage(r.__name__)["register"]
result = r._add_education(ctx, work, persons, zones, day, cfg["random_seed"])
actual = result[0].set_index("person_id")
k = actual[actual.education_regular_level.eq("kindergarten")].education_regular_location_id
assert len(k) == 47082 and k.index.is_unique and k.notna().all()
retained = k.index.intersection(loc.index)
assert len(retained) == 35663 and (loc.loc[retained] == k.loc[retained]).all()
print("Changed memberships", int((k.loc[old_reg.index] != old_reg).sum()))
kids, need, *_ = pd.read_pickle(out / "frozen.p")
homes = pd.concat([kids.set_index("person_id"), need], verify_integrity=True)
for ledger, assignments in (("day", loc), ("regular", k)):
    origins = homes.loc[assignments.index]
    chosen = p.set_index("location_id").loc[assignments].set_axis(assignments.index)
    assert origins.age.between(chosen.min_age, chosen.max_age).all()
    assert chosen.capacity.gt(0).all()
    for mask, field in [
        (origins.age.notna(), "limit_total"),
        (origins.age.lt(3), "limit_u3"),
        (origins.age.ge(3), "limit_age3_5"),
    ]:
        counts = chosen.loc[mask, "establishment_id"].value_counts()
        limits = p.groupby("establishment_id")[field].first().reindex(counts.index)
        assert not counts.gt(limits).any()
    print(ledger, len(assignments), "at estimated sites", int(chosen.limit_estimated.sum()))
pd.to_pickle((draw, p, k), v / "production_private.p")
