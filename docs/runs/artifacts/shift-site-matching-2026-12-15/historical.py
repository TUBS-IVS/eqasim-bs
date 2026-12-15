"""Historic nursery counterfactual. Run via stdin in the trusted December 11 checkout."""

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml
from scipy.spatial.distance import cdist

from braunschweig.synthesis.locations import education_gravity as eg
from braunschweig.synthesis.locations import education_gravity_model as model


def get(name):
    (f,) = Path("../cache").glob("*." + name + "__*.p")
    return pd.read_pickle(f)


config = yaml.safe_load(Path("configs/base_bs.yml").read_text())["config"]
eg.configure(
    type(
        "Config", (), {"config": staticmethod(config.setdefault), "stage": staticmethod(lambda *a, **k: None)}
    )()
)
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
slope = eg.slope_vector_for_level(
    "kindergarten",
    home,
    config["education_gravity_slope_by_level_rs7"],
    config["education_gravity_slope_by_level"],
)
rad = config["education_gravity_max_radius_km_by_level"]["kindergarten"]
tol = config["education_gravity_tolerance"]
iterations = config["education_gravity_max_iterations"]
rng = np.random.RandomState(config["random_seed"])
rng.random_sample(
    int(e.routed_level.isin(["oberstufe", "bbs"]).sum() + e.routed_level.isin(eg._NDS_LEVELS).sum())
)
state = rng.get_state()
xy = eg._xy(kids)
orig, _ = model.assign_by_capacity_gravity(xy, eg._xy(k), k.capacity.values, slope, rad, iterations, tol, rng)
print(
    "baseline mismatches", (k.location_id.to_numpy()[orig] != kids.location_id.to_numpy()).sum(), flush=True
)
assert np.array_equal(k.location_id.to_numpy()[orig], kids.location_id.to_numpy())
b = get("building_potentials")
pnt = b.loc[b.source_building_id == "DENIAL6100001eLb"].centroid.item()
o = get("locations.education").query('education_type == "kindergarten" and commune_id == "031570006006"')
pe = k.geometry.to_wkb().isin(o.geometry.to_wkb()).to_numpy()
assert pe.sum() == 27 and np.isclose(k.capacity[pe].sum(), 2154) and k.distance(pnt).min() > 100
# LSN places are a denominator, each facility's capacity is an attraction weight.
cap = k.capacity.to_numpy().copy()
cap[pe] *= (cap[pe].sum() - 13) / cap[pe].sum()
cap = np.r_[cap, 13.0]
assert np.isclose(cap.sum(), k.capacity.sum())
dist = cdist(xy, np.vstack([eg._xy(k), [pnt.x, pnt.y]])) / 1000
age = kids.age.to_numpy()


def simulate(nursery_only):
    rng.set_state(state)
    d = dist.copy()
    if nursery_only:
        d[age >= 3, -1] = np.inf
    slopevec = np.broadcast_to(np.asarray(slope), (len(xy),))[:, None]
    friction = np.where(d <= rad, np.exp(slopevec * d), 0.0)
    missing = np.flatnonzero(friction.sum(axis=1) == 0)
    nearest = np.argmin(d[missing], axis=1)
    friction[missing, nearest] = np.exp(slopevec[missing, 0] * d[missing, nearest])
    target = len(xy) * cap / cap.sum()
    flow = model.balance_doubly_constrained(
        np.ones(len(xy)), target, friction, max_iterations=iterations, tolerance=tol
    )
    choice = model._draw_from_rows(flow, rng)
    mask = choice == len(k)
    if nursery_only:
        assert (age[mask] < 3).all()
    print(
        "U3 only",
        nursery_only,
        "n",
        mask.sum(),
        "3+",
        (age[mask] >= 3).sum(),
        "mean km",
        dist[mask, -1].mean(),
        "expected",
        (flow[:, -1] / flow.sum(axis=1)).sum(),
        "changed",
        (orig != choice).sum(),
        "eligible within radius",
        (d[:, -1] <= rad).sum(),
        "max row error",
        abs(flow.sum(axis=1) - 1).max(),
        "mean before/after km",
        dist[np.arange(len(xy)), orig].mean(),
        dist[np.arange(len(xy)), choice].mean(),
    )
    # Demand scaled to attendance, rounded once. Reuse the same uniform draw
    # to rank eligible children by their probability of visiting the new site.
    # Hold the original destinations of everyone else fixed.
    if nursery_only:
        limit = min(13, round((flow[:, -1] / flow.sum(axis=1)).sum()))
        prob = flow[:, -1] / flow.sum(axis=1)
        rng.set_state(state)
        uniform = rng.random_sample(len(xy))
        ids = np.flatnonzero(prob > 0)
        pick = ids[np.argsort((1 - uniform[ids]) / prob[ids], kind="stable")[:limit]]
        bounded = orig.copy()
        bounded[pick] = len(k)
        assert len(pick) == limit and (age[pick] < 3).all()
        print(
            "bounded historical, age max",
            age[pick].max(),
            "assigned",
            len(pick),
            "control changes",
            (orig != bounded).sum(),
            "mean km to nursery",
            dist[pick, -1].mean(),
            "mean old km",
            dist[pick, orig[pick]].mean(),
            "from other Peine sites",
            pe[orig[pick]].sum(),
        )


simulate(False)
simulate(True)
