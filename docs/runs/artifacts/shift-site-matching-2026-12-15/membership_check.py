"""Independently verify the archived #793 capacity failure and the university allocation."""

import os
from pathlib import Path

import pandas as pd
import yaml

from braunschweig.synthesis.regular_locations import stage as r

old = Path(os.environ["OLD"])
cache = old.parent / "cache"
root = Path(os.environ["RUN"])
base = yaml.safe_load(Path("configs/base_bs.yml").read_text())
cfg = base["config"]
cfg.update(yaml.safe_load((old.parent / "run.yml").read_text())["config"])
cfg["data_path"] = str(old / cfg["data_path"])


class Context:
    configured = False

    def config(self, key, *default, **kwargs):
        if default:
            cfg.setdefault(key, default[0])
        return cfg[key]

    def stage(self, key, *args, **kwargs):
        if self.configured:
            name = base["aliases"].get(key, key)
            (f,) = cache.glob(name + "__*.p")
            return pd.read_pickle(f)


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
day = pd.read_pickle(root / "campus" / "work.p")[1]
orig = ctx.stage("braunschweig.synthesis.shift_days.workplace_exchange_stage")[1]
pd.testing.assert_frame_equal(day, orig, check_exact=True)
work = ctx.stage(r.__name__)["register"]
try:
    r._add_education(ctx, work, persons, zones, day, cfg["random_seed"])
except ValueError as exc:
    if str(exc) != "kindergarten: shortfall 1343 under the site quotas and distance rules":
        raise
    print(exc)
else:
    raise AssertionError("Expected the archived placement failure")
del work
roles = r.education_roles.classify_education_roles(persons, day)
selected = roles.education_supplement_eligible | roles.education_regular_level.eq("university").fillna(False)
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
rows = []


def bound(sites, people, cap, km, label, radius, save=False):
    n, m = km.shape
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
        level=level,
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
        print("short side", len(subset), len(recipients), int(cap[np.isin(where, reach)].sum()), flush=True)
        a = pd.DataFrame(
            {"needed": people.origin.value_counts(), "in_constrained_set": subset.origin.value_counts()}
        )
        a = a.fillna(0).astype(int).sort_index()
        print(a)
        a.to_csv(root / "membership_origins.csv", index_label="origin")
        evidence = pd.DataFrame(
            {"target": target, "retained": held, "residual": cap, "constrained": np.isin(where, reach)}
        )
        evidence.to_csv(root / "membership_quota.csv")
        print(
            "all quota, fixed above, positive residual",
            (target.sum(), (held - target).clip(lower=0).sum(), (cap > 0).sum()),
        )


schools = ctx.stage(r.SCHOOLS)
# Only the first quota vector is reached by the original job. After the failure
# the other levels are capacity diagnostics with independent tie ordering.
initial_state = rng.bit_generator.state
for level in ("kindergarten", *school.SCHOOL_LEVELS):
    sites = (
        ctx.stage(r.KITA)
        if level == "kindergarten"
        else schools[schools.level == level].rename(columns={"school_id": "location_id"})
    )
    sites = sites.set_index("location_id").sort_index()
    keepers = idx.loc[fixed.eq(level), "education_regular_location_id"]
    need = sub.loc[levels.replace({school.BBS_ADULT: "bbs"}).eq(level)]
    assert keepers.isin(sites.index).all()
    target = school._largest_remainder(len(keepers) + len(need), sites.capacity, rng)
    held = keepers.value_counts().reindex(sites.index, fill_value=0)
    cap = (target - held).clip(lower=0).to_numpy(dtype=int)
    km = cdist(school._xy(need), school._xy(sites)) / 1000
    radius = cfg["education_gravity_max_radius_km_by_level"][level]
    if not len(need):
        continue
    bound(
        sites,
        need,
        cap,
        km,
        "base" if level == "kindergarten" else "isolated",
        radius,
        level == "kindergarten",
    )
    if level == "kindergarten":
        assert rows[-1]["shortfall"] == 1343
        for limit in [10, 12, 15, 20, 25]:
            bound(sites, need, cap, km, "distance", limit)
        bound(
            sites,
            need,
            (np.ceil(sites.capacity).astype(int) - held).clip(lower=0).to_numpy(dtype=int),
            km,
            "unscaled_ceil",
            radius,
        )

pd.DataFrame(rows).to_csv(root / "membership_feasibility.csv", index=False)
uni, od = r.university_allocation.allocate_regular_universities(
    roles,
    homes,
    zones,
    day,
    ctx.stage(r.UNIVERSITIES),
    r.flows.load_od_table(r.gravity._od_table_path(ctx)),
    seed,
    fit_tolerance=cfg[r.gravity.KEY_FIT_TOLERANCE],
    fit_max_iterations=cfg[r.gravity.KEY_FIT_MAX_ITERATIONS],
)
print(
    "uni",
    len(uni),
    uni.unresolved_reason.value_counts(dropna=False).to_dict(),
    uni.education_regular_location_id.notna().sum(),
)
print(uni.groupby("destination_id").size().head(13))
rng.bit_generator.state = initial_state
rows = []
level = "kindergarten"
sites = ctx.stage(r.KITA).set_index("location_id").sort_index()
need = sub.loc[levels.eq(level)]
keepers = idx.loc[fixed.eq(level), "education_regular_location_id"]
target = school._largest_remainder(len(keepers) + len(need), sites.capacity, rng)
held = keepers.value_counts().reindex(sites.index, fill_value=0)
orig = pd.read_csv(root / "membership_quota.csv").set_index("location_id")
assert (
    orig.index.tolist() == sites.index.tolist()
    and (orig.target == target).all()
    and (orig.retained == held).all()
)


def distances(people):
    return cdist(school._xy(people), school._xy(sites)) / 1000


km = distances(need)
radius = cfg["education_gravity_max_radius_km_by_level"][level]
# One sensitivity only. LSN counts can include after-school care.
fulltarget = school._largest_remainder(round(sites.capacity.sum()), sites.capacity, rng)
assert fulltarget.sum() == 56084
bound(sites, need, (fulltarget - held).clip(lower=0).to_numpy(dtype=int), km, "LSN_total", radius)
# Optimistic bound if all retained places could move. This violates retention for diagnosis.
allkids = persons[persons.person_id.isin(keepers.index.union(need.index))]
allhomes = allkids[["person_id", "household_id"]].merge(
    points[["household_id", "geometry"]], on="household_id", validate="m:1"
)
allhomes = gp.GeoDataFrame(allhomes, geometry="geometry", crs=points.crs)
assert len(allhomes) == 47082
del km
keepers = keepers.iloc[0:0]
bound(sites, allhomes, target.to_numpy(dtype=int), distances(allhomes), "free_reassignment", radius)
pd.DataFrame(rows).to_csv(root / "membership_sensitivity.csv", index=False)
