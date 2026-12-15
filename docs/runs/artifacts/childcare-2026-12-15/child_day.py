"""Paired childcare draw with archived schools, homes and random numbers."""

import pandas as pd
from child_archive import Context, cfg, get, old, root

from braunschweig.synthesis.regular_locations import stage as r

ctx = Context()
r.configure(ctx)
ctx.configured = True
assert r._education_active(ctx)
import geopandas as gpd
import numpy as np

from braunschweig.data.schools import kita_facilities as kt
from braunschweig.synthesis.locations import education_gravity as eg

ctx.configured = False
ctx.overrides["eqasim_common.locations.education"] = pd.read_pickle(root / "education_sites.p")
kt.configure(ctx)
eg.configure(ctx)
ctx.configured = True
config = cfg
cfg["kita_service_areas"] = False
legacy = kt.execute(ctx)
pd.testing.assert_frame_equal(legacy, get("kita_facilities"), check_exact=True)
cfg["kita_service_areas"] = True
corrected = kt.execute(ctx)
pd.testing.assert_frame_equal(
    legacy[["location_id", "geometry"]], corrected[["location_id", "geometry"]], check_exact=True
)
assert np.isclose(corrected.register_capacity.sum(), 56084)
print(corrected.iloc[[2, 3, 6, 137, 162, 507, 600, 601]].drop(columns="geometry").to_string(index=False))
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
areas = legacy.assign(capacity=corrected.register_capacity)
services = corrected.assign(capacity=legacy.capacity * corrected.care_share)
table = corrected.drop(columns="geometry").copy()
table["original"] = legacy.capacity
from braunschweig.data.mid.school_distance import build_target_table

targets = build_target_table(
    pd.read_csv(old / "eqasim-data/data/braunschweig/mid/mid2023_T43_school_distance_by_rs7.csv")
)
targets = targets[targets.level == "kindergarten"].set_index("regiostar7").target_km
work = pd.DataFrame({"rs7": home.to_numpy()})
work["target"] = work.rs7.map(targets)
assert work.target.notna().all()
half = {
    code: value / 2
    for code, value in config["education_gravity_slope_by_level_rs7"]["kindergarten"].items()
}
rows = []
for case, facilities in [
    ("archive", legacy),
    ("areas", areas),
    ("services", services),
    ("both", corrected),
    ("half", corrected),
]:
    rng.set_state(state)
    draw = eg.assign_education_locations(
        kids.assign(home_rs7=home.to_numpy()),
        None,
        None,
        facilities,
        {
            "slope_by_level": config["education_gravity_slope_by_level"],
            "slope_by_level_rs7": {"kindergarten": half}
            if case == "half"
            else config["education_gravity_slope_by_level_rs7"],
            "max_radius_km_by_level": config["education_gravity_max_radius_km_by_level"],
            "max_iterations": iterations,
            "tolerance": tol,
        },
        rng,
    )
    assert np.array_equal(draw.person_id, kids.person_id)
    if case == "archive":
        assert np.array_equal(draw.location_id, kids.location_id)
    index = pd.Index(facilities.location_id).get_indexer(draw.location_id)
    assert (index >= 0).all()
    dist = np.linalg.norm(xy - eg._xy(facilities)[index], axis=1) / 1000
    if case == "both":
        # Verify the exception against the entire eligible catalogue, independently
        # of the draw. Use completed ages and Euclidean metres in EPSG:25832.
        from scipy.spatial import cKDTree

        nearest = np.full(len(ages), np.inf)
        for age in np.unique(ages):
            use = ((facilities.min_age <= age) & (age <= facilities.max_age)
                   & (facilities.capacity > 0))
            nearest[ages == age] = cKDTree(eg._xy(facilities.loc[use])).query(xy[ages == age])[0] / 1000
        outside = dist > rad
        assert np.array_equal(outside, nearest > rad)
        np.testing.assert_allclose(dist[outside], nearest[outside], rtol=0, atol=1e-9)
        assert np.round(np.sort(dist[outside]), 3).tolist() == [8.058, 9.611, 9.723]
        print("Verified nearest eligible exceptions in km", np.round(np.sort(dist[outside]), 3))
    conflict = (ages < corrected.min_age.to_numpy()[index]) | (
        ages > corrected.max_age.to_numpy()[index]
    )
    if case in ("services", "both", "half"):
        assert not conflict.any()
    rows.append(
        dict(
            case=case,
            changed=int((draw.location_id.to_numpy() != kids.location_id.to_numpy()).sum()),
            conflicts=conflict.sum(),
            mean_km=dist.mean(),
            median_km=np.median(dist),
            p95_km=np.quantile(dist, 0.95),
            beyond8=(dist > 8).sum(),
            max_assigned=draw.location_id.value_counts().max(),
        )
    )
    print(rows[-1], flush=True)
    work[case] = dist
    if case != "half":
        table[case] = np.bincount(index, minlength=len(table))
        table[case + "_u3"] = np.bincount(index[ages < 3], minlength=len(table))
    pd.to_pickle((draw, facilities), root / ("child_" + case + ".p"))
table.to_csv(root / "child_sites.csv", index=False, float_format="%.4f")
pd.DataFrame(rows).to_csv(root / "child_days.csv", index=False, float_format="%.5f")

result = work.groupby("rs7")[["target", "archive", "areas", "services", "both"]].mean()
result["n"] = work.rs7.value_counts()
result["half"] = work.groupby("rs7").half.mean()
for case in ["archive", "areas", "services", "both", "half"]:
    print(
        case,
        "weighted absolute deviation of means (km)",
        np.average(abs(result[case] - result.target), weights=result.n),
    )
print("reference weighted by model", work.target.mean())
result.to_csv(root / "child_sensitivity.csv", float_format="%.6f")
