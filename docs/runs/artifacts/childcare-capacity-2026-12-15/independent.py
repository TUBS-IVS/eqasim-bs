"""Sampled-supply and independent capacity checks on the frozen destinations."""

from pathlib import Path
import os
import numpy as np
import pandas as pd
from child_archive import cfg, Context
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_flow
from scipy.spatial.distance import cdist
from braunschweig.data.schools.places import scale_kita_limits
from braunschweig.synthesis.locations import education_gravity as eg

out = Path(os.environ["OUT"])
kids, need, _, _, _, _ = pd.read_pickle(out / "frozen.p")
draw, sites, regular = pd.read_pickle(out / "P_private.p")
fixed = draw.loc[kids.retained.to_numpy()].set_index("person_id").location_id
assert (regular.loc[fixed.index] == fixed).all()


def check_flow(sites, fixed, fixed_ages, need):
    # Independent full bipartite graph. No initial placement, grouping or greedy repair.
    grp, keys = pd.factorize(sites.establishment_id)
    n, m = len(need), len(keys)
    caps = (
        sites.drop_duplicates("establishment_id")[["limit_total", "limit_u3", "limit_age3_5"]]
        .fillna(100000)
        .to_numpy(int)
    )
    retained = grp[pd.Index(sites.location_id).get_indexer(fixed)]
    np.add.at(caps[:, 0], retained, -1)
    np.add.at(caps, (retained, 1 + (fixed_ages >= 3).astype(int)), -1)
    assert (caps >= 0).all()
    d = cdist(eg._xy(need), eg._xy(sites))
    age = need.age.to_numpy()
    valid = (
        (age[:, None] >= sites.min_age.to_numpy())
        & (age[:, None] <= sites.max_age.to_numpy())
        & (sites.capacity.to_numpy() > 0)
    )
    d[~valid] = np.inf
    ok = d <= 8000
    outside = ~ok.any(axis=1)
    ok[outside, d[outside].argmin(axis=1)] = True
    a, b = np.nonzero(ok)
    source = n + 3 * m
    sink = source + 1
    i, j = np.arange(n), np.arange(m)
    rows = np.r_[np.full(n, source), a, n + j, n + m + j, n + 2 * m + j]
    cols = np.r_[i, n + grp[b] + m * (age[a] >= 3), n + 2 * m + j, n + 2 * m + j, np.full(m, sink)]
    vals = np.r_[np.ones(n + len(a), int), caps[:, 1], caps[:, 2], caps[:, 0]]
    graph = csr_matrix((vals, (rows, cols)), shape=(sink + 1, sink + 1))
    value = maximum_flow(graph, source, sink).flow_value
    assert value == n
    print("Independent maximum", value, "/", n)


check_flow(sites, fixed, kids.loc[kids.retained, "age"].to_numpy(), need)
check_flow(sites, [], np.array([], int), kids)
eg.configure(Context())
settings = dict(
    slope_by_level=cfg["education_gravity_slope_by_level"],
    slope_by_level_rs7=cfg["education_gravity_slope_by_level_rs7"],
    max_radius_km_by_level=cfg["education_gravity_max_radius_km_by_level"],
    max_iterations=cfg["education_gravity_max_iterations"],
    tolerance=cfg["education_gravity_tolerance"],
)
for rate in (0.01, 0.25):
    child = kids.sample(frac=rate, random_state=1234)
    sample = scale_kita_limits(sites, rate, 1234)
    sample["capacity"] *= rate
    result = eg.assign_education_locations(child, None, None, sample, settings, np.random.RandomState(1234))
    occupied = sample.set_index("location_id").loc[result.location_id].establishment_id.value_counts()
    limits = sample.groupby("establishment_id").limit_total.first().dropna()
    assert not (occupied.reindex(limits.index, fill_value=0) > limits).any()
    print("Subsample", rate, len(child), len(result), limits.sum())
