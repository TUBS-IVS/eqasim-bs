"""Exercise real facilities and the resident school register on archived data."""

import os
from pathlib import Path
import pandas as pd
from child_archive import Context, cfg, root
from braunschweig.data.schools import kita_facilities as kt
from braunschweig.synthesis.regular_locations import stage as r

out = Path(os.environ["OUT"])
ctx = Context()
r.configure(ctx)
ctx.overrides["eqasim_common.locations.education"] = pd.read_pickle(root / "education_sites.p")
cfg["kita_service_areas"] = True
cfg["kita_estimated_limits"] = False  # Pin the original P arm when replaying on newer checkouts.
cfg["kita_capacity_limits"] = True
kt.configure(ctx)
ctx.configured = True
original_data = cfg["data_path"]
cfg["data_path"] = str(Path("eqasim-data/data").resolve())
cfg["nds_kitas_path"] = str(Path(original_data) / cfg["nds_kitas_path"])
for name in ("kita_site_supplements.csv",):
    path = Path("braunschweig/schools") / name
    pd.testing.assert_frame_equal(
        pd.read_csv(Path(original_data) / path), pd.read_csv(Path(cfg["data_path"]) / path)
    )
cfg["kita_capacity_limits"] = False
legacy = kt.execute(ctx)
pd.testing.assert_frame_equal(legacy, pd.read_pickle(root / "child_both.p")[1], check_exact=True)
cfg["kita_capacity_limits"] = True
assert kt.validate(ctx)["capacity_evidence_sha256"]
p = kt.execute(ctx)
draw, sites, regular = pd.read_pickle(out / "P_private.p")
sites = sites.drop(columns=["commune_id"])
pd.testing.assert_frame_equal(
    p.sort_values("location_id").reset_index(drop=True)[sites.columns],
    sites,
    check_exact=True,
    check_dtype=False,
)
print("Confirmed OFF catalogue and production input", len(p), float(p.register_capacity.sum()))
print("Service", p.service.value_counts().to_dict(), p.capacity_basis.value_counts().to_dict())
cfg["data_path"] = original_data
ctx.overrides[r.KITA] = p
persons = ctx.stage(r.ENRICHED_STAGE)
zones = ctx.stage(r.HOME_ZONES_STAGE)[["household_id", "departement_id", "commune_id"]].drop_duplicates()
day = ctx.stage("braunschweig.synthesis.shift_days.workplace_exchange_stage")[1].copy()
where = day.routed_level == "kindergarten"
chosen = draw.set_index("person_id").loc[day.loc[where, "person_id"]]
for col in ("geometry", "location_id"):
    day.loc[where, col] = chosen[col].values
work = ctx.stage(r.__name__)["register"]
result = r._add_education(ctx, work, persons, zones, day, cfg["random_seed"])
print("register result", type(result), len(result), [type(x).__name__ for x in result])

actual = result[0].set_index("person_id")
k = actual[actual.education_regular_level.eq("kindergarten")].education_regular_location_id
assert len(k) == 47082 and (k.loc[regular.index] == regular).all()
print("All regular childcare locations match the production call", len(k))
