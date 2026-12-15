"""Freeze the day and regular childcare cohorts from the trusted #709 archive."""

import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from child_archive import Context, cfg, get, old, root

from braunschweig.data.mid.school_distance import build_target_table
from braunschweig.synthesis.locations import education_gravity as eg
from braunschweig.synthesis.regular_locations import school_allocation as school, stage as r

out = Path(os.environ["OUT"])
ctx = Context()
r.configure(ctx)
eg.configure(ctx)
ctx.configured = True
config = cfg
e = get("education_gravity")
kids = e[e.routed_level == "kindergarten"][["person_id", "location_id"]].copy()
k = get("kita_facilities")
p = get("population.sampled")
kids = kids.merge(p[["person_id", "household_id", "age"]], validate="1:1", on="person_id").merge(
    get("home_cell")[["household_id", "geometry"]], on="household_id", validate="m:1"
)
kids = gpd.GeoDataFrame(kids, geometry="geometry", crs=k.crs)
assert len(kids) == (e.routed_level == "kindergarten").sum() and kids.age.lt(6).all()
zones = get("spatial.municipalities")[["commune_id", "geometry"]].to_crs(k.crs)
z = gpd.sjoin(kids, zones, how="left", predicate="within").drop_duplicates("person_id")
rs = get("bbsr.regiostar").set_index("commune_id").regiostar7
home = z.commune_id.map(eg.ars_to_ags8).map(rs).fillna(-1).astype(int)
rad = config["education_gravity_max_radius_km_by_level"]["kindergarten"]
tol = config["education_gravity_tolerance"]
iterations = config["education_gravity_max_iterations"]
rng = np.random.RandomState(config["random_seed"])
rng.random_sample(
    int(e.routed_level.isin(["oberstufe", "bbs"]).sum() + e.routed_level.isin(eg._NDS_LEVELS).sum())
)
state = rng.get_state()
xy = eg._xy(kids)

ages = kids.age.to_numpy()
assert len(ages) == 43519 and rad == 8

targets = build_target_table(
    pd.read_csv(old / "eqasim-data/data/braunschweig/mid/mid2023_T43_school_distance_by_rs7.csv")
)
targets = targets[targets.level == "kindergarten"].set_index("regiostar7").target_km
work = pd.DataFrame({"rs7": home.to_numpy()})
work["target"] = work.rs7.map(targets)
assert work.target.notna().all()

base_day, sites = pd.read_pickle(root / "child_both.p")
assert np.array_equal(base_day.person_id, kids.person_id)
kids["home_rs7"] = home.to_numpy()
kids["target"] = work.target.to_numpy()
kids["baseline"] = base_day.location_id.to_numpy()
persons = ctx.stage(r.ENRICHED_STAGE)
zones = ctx.stage(r.HOME_ZONES_STAGE)[["household_id", "commune_id"]].drop_duplicates()
day = ctx.stage("braunschweig.synthesis.shift_days.workplace_exchange_stage")[1]
roles = r.education_roles.classify_education_roles(persons, day)
selected = roles.education_supplement_eligible | roles.education_regular_level.eq("university").fillna(False)
people = persons[persons.person_id.isin(roles.loc[selected, "person_id"])][
    ["person_id", "age", "household_id"]
]
points = ctx.stage(r.HOME_LOCATIONS_STAGE)
homes = gpd.GeoDataFrame(
    people.merge(points[["household_id", "geometry"]], on="household_id", how="left", validate="m:1"),
    geometry="geometry",
    crs=points.crs,
)
homes["origin"] = homes.household_id.map(zones.set_index("household_id").commune_id).str[:5]
assert homes.crs.to_epsg() == 25832
idx = roles.set_index("person_id")
risk = idx.education_supplement_eligible & idx.education_role.isin(["kindergarten", "pupil", "apprentice"])
sub = homes.set_index("person_id").loc[idx.index[risk]].sort_index()
role = idx.education_role.reindex(sub.index)
levels = sub.age.map(school.age_to_level).mask(role.eq("kindergarten"), "kindergarten")
levels = levels.mask(
    role.eq("apprentice") | (role.eq("pupil") & sub.age.ge(school.ADULT_MIN_AGE)), school.BBS_ADULT
)
seed = cfg["random_seed"]
rng = np.random.default_rng(np.random.SeedSequence([seed, school._SCHOOL_STREAM]))
upper = levels.eq("upper_secondary")
share = school.bbs_share_vector(
    sub.loc[upper, "age"], r.gravity._resolve_bbs_share_by_age(ctx), cfg["education_bbs_share"]
)
levels.loc[upper] = np.where(rng.random(upper.sum()) < share, "bbs", "oberstufe")
fixed = idx.education_regular_level.replace({school.BBS_ADULT: "bbs"})
need = sub.loc[levels.eq("kindergarten")].copy()
need["home_rs7"] = (
    need.household_id.map(zones.set_index("household_id").commune_id)
    .map(eg.ars_to_ags8)
    .map(rs)
    .fillna(-1)
    .astype(int)
)
kids["retained"] = kids.person_id.isin(idx.index[idx.education_regular_level.eq("kindergarten")])
assert kids.retained.sum() == 35663 and len(need) == 11419 and not need.index.isin(kids.person_id).any()
kids["role"] = kids.person_id.map(idx.education_role)
print(kids.groupby(["retained", "role"]).size())
kids.groupby(["retained", "role", "age"]).size().rename("children").to_csv(out / "roles.csv")
features = pd.read_pickle(root / "education_sites.p").query('education_type=="kindergarten"')
catalog = sites.merge(
    features[["geometry", "kita_source", "commune_id"]], on="geometry", how="left", validate="1:1"
)
from braunschweig.data.schools.kita_facilities import lsn_unit

catalog["lsn_code"] = (
    catalog.commune_id.astype(object)
    .fillna("")
    .map(lambda x: x[2:5] if x[2:5] in ("101", "102", "103") else lsn_unit(x))
)
sup = pd.read_csv(old / "eqasim-data/data/braunschweig/schools/kita_site_supplements.csv")
catalog["kita_source"] = catalog.kita_source.astype(object)
for row in sup.itertuples():
    key = (catalog.geometry.x == row.x_25832) & (catalog.geometry.y == row.y_25832)
    assert key.sum() == 1
    catalog.loc[key, ["lsn_code", "kita_source"]] = [
        str(row.lsn_code),
        f"supplement/{row.lsn_code}/{row.establishment}",
    ]
assert catalog.kita_source.is_unique and catalog.kita_source.notna().all()
buildings = get("building_potentials")
p = buildings.loc[buildings.source_building_id.eq("DENIAL6100001eLb")]
assert len(p) == 1
centre = p.geometry.iloc[0].centroid
assert catalog.geometry.distance(centre).min() > 809
pd.to_pickle((kids, need, catalog, centre, state, rng), out / "frozen.p")
print("Prepared", len(kids), len(need), len(catalog))
