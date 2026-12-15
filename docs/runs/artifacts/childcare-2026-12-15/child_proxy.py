"""Stress test only. Treating every attraction as a hard cap is an unverified assumption."""

import pandas as pd
from child_archive import Context, root

from braunschweig.synthesis.regular_locations import stage as r

ctx = Context()
r.configure(ctx)
ctx.configured = True
assert r._education_active(ctx)
import geopandas as gp
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_flow
from scipy.spatial.distance import cdist

from braunschweig.synthesis.regular_locations import school_allocation as school

persons = ctx.stage(r.ENRICHED_STAGE)
zones = ctx.stage(r.HOME_ZONES_STAGE)[["household_id", "departement_id", "commune_id"]].drop_duplicates()

day = ctx.stage("braunschweig.synthesis.shift_days.workplace_exchange_stage")[1]
draw, facilities = pd.read_pickle(root / "child_both.p")
ctx.overrides[r.KITA] = facilities
where = day.routed_level == "kindergarten"
chosen = draw.set_index("person_id").loc[day.loc[where, "person_id"]]
assert len(chosen) == where.sum() == 43519
for col in ["geometry", "location_id"]:
    day.loc[where, col] = chosen[col].values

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

extra = sub.loc[levels.eq("kindergarten")]
assert len(extra) == 11419 and not extra.index.isin(draw.person_id).any()
allkids = persons.loc[persons.person_id.isin(draw.person_id), ["person_id", "household_id", "age"]]
allhomes = (
    gp.GeoDataFrame(
        allkids.merge(points[["household_id", "geometry"]], on="household_id", validate="m:1"),
        geometry="geometry",
        crs=points.crs,
    )
    .set_index("person_id")
    .loc[draw.person_id]
)
assert len(allhomes) == 43519
combined = pd.concat([allhomes, extra])
regular = combined.loc[idx.index[idx.education_regular_level.eq("kindergarten")].union(extra.index)]
assert len(regular) == 47082 and combined.index.is_unique and len(combined) == 54938
sites = facilities.set_index("location_id").copy()
targets = school._largest_remainder(
    round(sites.capacity.sum()), sites.capacity, np.random.default_rng(1234)
)
used = draw.location_id.value_counts().reindex(sites.index, fill_value=0)
print("proxy only", int((used > targets).sum()), int((used - targets).clip(lower=0).sum()))
# Keep the separate capacity totals for the unknown facilities. Replace
# documented site capacities and age splits, merge the shared site once.
exact = pd.read_csv(root / "child_caps_by_site.csv")
sites["count"] = targets
sites.loc["kita_23", "count"] = 0
for row in exact.itertuples():
    key = row.site.split("+")[0]
    sites.loc[key, "count"] = row.limit
    if pd.notna(row.nursery_limit):
        sites.loc[key + "_u3"] = sites.loc[key]
        sites.loc[key + "_u3", ["max_age", "count"]] = [2, int(row.nursery_limit)]
        sites.loc[key, ["min_age", "count"]] = [3, int(row.limit - row.nursery_limit)]
# The shared cluster has two entrances. Use the closer of them for the travel bound.
keep = sites["count"].gt(0)
cap = sites.loc[keep, "count"].astype(int).to_numpy()
assert cap.min() > 0
rows = []
for label, people in [("day", allhomes), ("regular", regular), ("union", combined)]:
    km = cdist(school._xy(people), school._xy(sites)) / 1000
    km[:, 3] = np.minimum(km[:, 3], km[:, 23])
    age = people.age.to_numpy()[:, None]
    allowed = (
        (age >= sites.min_age.to_numpy())
        & (age <= sites.max_age.to_numpy())
        & (sites.capacity.to_numpy() > 0)
    )
    allowed[:, 23] = False
    km[~allowed] = np.inf
    n, m = km[:, keep].shape
    i, j = np.where(km[:, keep] <= 8)
    source = n + m
    sink = source + 1
    graph = csr_matrix(
        (
            np.r_[np.ones(n + len(i), dtype=int), cap],
            (
                np.r_[np.full(n, source), i, np.arange(m) + n],
                np.r_[np.arange(n), n + j, np.full(m, sink)],
            ),
        ),
        shape=(sink + 1, sink + 1),
    )
    count = maximum_flow(graph, source, sink).flow_value
    rows.append(
        dict(
            group=label,
            n=n,
            capacity=cap.sum(),
            without_option=(km[:, keep].min(axis=1) > 8).sum(),
            shortfall=n - count,
            unfilled=cap.sum() - count,
        )
    )
    print(rows[-1], flush=True)
    del km, graph
pd.DataFrame(rows).to_csv(root / "child_proxy.csv", index=False)
