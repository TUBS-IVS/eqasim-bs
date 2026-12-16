"""Check the real register error against a maximum flow for each paired day draw."""

import os

import pandas as pd
from child_archive import Context, cfg, root

from braunschweig.synthesis.regular_locations import stage as r

ctx = Context()
r.configure(ctx)
ctx.configured = True
assert r._education_active(ctx)
import geopandas as gp
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import breadth_first_order, maximum_flow
from scipy.spatial.distance import cdist

from braunschweig.synthesis.regular_locations import school_allocation as school

persons = ctx.stage(r.ENRICHED_STAGE)
zones = ctx.stage(r.HOME_ZONES_STAGE)[["household_id", "departement_id", "commune_id"]].drop_duplicates()
orig = ctx.stage("braunschweig.synthesis.shift_days.workplace_exchange_stage")[1]
day = orig.copy()

case = os.environ["CASE"]
draw, facilities = pd.read_pickle(root / f"child_{case}.p")
ctx.overrides[r.KITA] = facilities
where = day.routed_level == "kindergarten"
chosen = draw.set_index("person_id").loc[day.loc[where, "person_id"]]
assert len(chosen) == where.sum() == 43519
for col in ["geometry", "location_id"]:
    day.loc[where, col] = chosen[col].values
if case == "archive":
    pd.testing.assert_frame_equal(day, orig, check_exact=True)

work = ctx.stage(r.__name__)["register"]
shortfall = 0
try:
    r._add_education(ctx, work, persons, zones, day, cfg["random_seed"])
except ValueError as exc:
    if not str(exc).startswith("kindergarten: shortfall "):
        raise
    print(exc)
    shortfall = int(str(exc).split()[2])
del work
roles = r.education_roles.classify_education_roles(persons, day)
selected = roles.education_supplement_eligible | roles.education_regular_level.eq("university").fillna(
    False
)
people = persons[persons.person_id.isin(roles.loc[selected, "person_id"])][
    ["person_id", "age", "household_id"]
]
points = ctx.stage(r.HOME_LOCATIONS_STAGE)
homes = gp.GeoDataFrame(
    people.merge(points[["household_id", "geometry"]], on="household_id", how="left", validate="m:1"),
    geometry="geometry",
    crs=points.crs,
)
homes["origin"] = homes.household_id.map(zones.set_index("household_id").commune_id).str[:5]
assert homes.crs.to_epsg() == 25832
idx = roles.set_index("person_id")
risk = idx.education_supplement_eligible & idx.education_role.isin(
    ["kindergarten", "pupil", "apprentice"]
)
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
rows = []


def bound(sites, people, cap, km, label, radius, save=False):
    n, m = km.shape
    if "min_age" in sites:
        ages = people.age.to_numpy()[:, None]
        valid = (
            (ages >= sites.min_age.to_numpy())
            & (ages <= sites.max_age.to_numpy())
            & (sites.capacity.to_numpy() > 0)
        )
        assert valid.any(axis=1).all()
        km[~valid] = np.inf
    allowed = km <= radius
    outside = np.flatnonzero(~allowed.any(axis=1))
    allowed[outside, km[outside].argmin(axis=1)] = True
    i, j = np.where(allowed)
    source = n + m
    sink = source + 1
    who = np.arange(n)
    where = np.arange(m) + n
    graph = csr_matrix(
        (
            np.r_[np.ones(n, dtype=int), np.full(len(i), 2, dtype=int), cap],
            (np.r_[np.full(n, source), i, where], np.r_[who, n + j, np.full(m, sink)]),
        ),
        shape=(sink + 1, sink + 1),
    )
    sol = maximum_flow(graph, source, sink)
    lack = n - sol.flow_value
    row = dict(
        treatment=case,
        case=label,
        radius_km=radius,
        retained=len(keepers),
        new=n,
        quota=int(cap.sum()),
        isolated=int((~(allowed[:, cap > 0]).any(axis=1)).sum()),
        shortfall=int(lack),
        outside=len(outside),
        leftover=int(cap.sum() - sol.flow_value),
    )
    print(row, flush=True)
    rows.append(row)
    if save:
        graph = graph - sol.flow
        graph.eliminate_zeros()
        reach = breadth_first_order(graph, source, directed=True, return_predecessors=False)
        subset = people.iloc[np.flatnonzero(np.isin(who, reach))]
        recipients = sites.iloc[np.flatnonzero(np.isin(where, reach))]
        assert len(subset) - cap[np.isin(where, reach)].sum() == lack
        row["constrained"] = len(subset)
        row["reachable"] = int(cap[np.isin(where, reach)].sum())
        print(
            "short side", len(subset), len(recipients), int(cap[np.isin(where, reach)].sum()), flush=True
        )
        a = pd.DataFrame(
            {"needed": people.origin.value_counts(), "in_constrained_set": subset.origin.value_counts()}
        )
        a = a.fillna(0).astype(int).sort_index()
        print(a)
        a.to_csv(root / f"child_{case}_origins.csv", index_label="origin")
        evidence = pd.DataFrame(
            {"target": target, "retained": held, "residual": cap, "constrained": np.isin(where, reach)}
        )
        evidence.to_csv(root / f"child_{case}_quota.csv")
        print(
            "all quota, fixed above, positive residual",
            (target.sum(), (held - target).clip(lower=0).sum(), (cap > 0).sum()),
        )


level = "kindergarten"
sites = facilities
sites = sites.set_index("location_id").sort_index()
keepers = idx.loc[fixed.eq(level), "education_regular_location_id"]
need = sub.loc[levels.replace({school.BBS_ADULT: "bbs"}).eq(level)]
assert keepers.isin(sites.index).all()
target = school._largest_remainder(len(keepers) + len(need), sites.capacity, rng)
held = keepers.value_counts().reindex(sites.index, fill_value=0)
cap = (target - held).clip(lower=0).to_numpy(dtype=int)
km = cdist(school._xy(need), school._xy(sites)) / 1000
radius = cfg["education_gravity_max_radius_km_by_level"][level]

assert len(keepers) == 35663 and len(need) == 11419 and radius == 8
bound(sites, need, cap, km, "retain", radius, True)
assert rows[0]["shortfall"] == shortfall
if case == "archive":
    assert shortfall == 1343
if case in ("both", "half"):
    # Vary only the residual register search. Keep the 8 km day draw,
    # retained memberships and quotas fixed in each case.
    for limit in [5, 6, 10, 12, 15, 20]:
        bound(sites, need, cap, km, "retain", limit)
    pd.DataFrame(rows).sort_values("radius_km").to_csv(root / f"child_{case}_radius.csv", index=False)
    rows = rows[:1]
# Optimistic bound if all retained places could move. This violates retention for diagnosis.
allkids = persons[persons.person_id.isin(keepers.index.union(need.index))]
allhomes = allkids[["person_id", "household_id", "age"]].merge(
    points[["household_id", "geometry"]], on="household_id", validate="m:1"
)
allhomes = gp.GeoDataFrame(allhomes, geometry="geometry", crs=points.crs)
assert len(allhomes) == 47082
del km
keepers = keepers.iloc[0:0]
bound(
    sites,
    allhomes,
    target.to_numpy(dtype=int),
    cdist(school._xy(allhomes), school._xy(sites)) / 1000,
    "free_reassignment",
    radius,
)

pd.DataFrame(rows).to_csv(root / f"child_{case}_bounds.csv", index=False)
