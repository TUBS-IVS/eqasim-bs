"""One-day upper-bound sensitivity using only already documented childcare capacities."""

import geopandas as gpd
import numpy as np
import pandas as pd
from child_archive import get, old, root

from braunschweig.synthesis.locations import education_gravity as eg

e = get("education_gravity")
kids = e[e.routed_level == "kindergarten"][["person_id", "location_id"]].copy()
k = get("kita_facilities")
p = get("population.sampled")
kids = kids.merge(p[["person_id", "household_id", "age"]], validate="1:1", on="person_id").merge(
    get("home_cell")[["household_id", "geometry"]], on="household_id", validate="m:1"
)
kids = gpd.GeoDataFrame(kids, geometry="geometry", crs=k.crs)
assert len(kids) == (e.routed_level == "kindergarten").sum() and kids.age.lt(6).all()

from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist

sup = pd.read_csv(old / "eqasim-data/data/braunschweig/schools/kita_site_supplements.csv")
draw, sites = pd.read_pickle(root / "child_both.p")
assert np.array_equal(draw.person_id, kids.person_id)
assert sites.location_id.tolist() == [f"kita_{i}" for i in range(len(sites))]
assert sites.crs.to_epsg() == 25832
features = pd.read_pickle(root / "education_sites.p").query('education_type=="kindergarten"')
ids = sites[["geometry"]].merge(
    features[["geometry", "kita_source"]], on="geometry", how="left", validate="1:1"
)
assert ids.kita_source.iloc[[2, 3, 6, 23, 162, 600]].tolist() == [
    "way/27130233",
    "way/27756135",
    "way/32236340",
    "way/43955267",
    "node/13097358785",
    "way/93865923",
]
# Numeric IDs below are only the archived audit row numbers.
# Published comparison cases: provider_checks.md in the preceding #709 audit.
limits = {2: 30, 3: 78, 6: 30, 162: 84, 600: 165}
for r in sup.itertuples():
    if pd.isna(r.places):
        continue
    (j,) = np.flatnonzero((sites.geometry.x == r.x_25832) & (sites.geometry.y == r.y_25832))
    assert sites.iloc[j].weight_basis == "supplement"
    if j in (586, 729):
        continue  # conflicting 116/126 counts, or school-age only
    limits[j] = 25 if j == 725 else int(r.places)
assert len(limits) == 19
# Explicitly itemised groups only. No age split imposed on mixed/integrative groups.
split = {449: 15, 450: 15, 452: 15, 582: 15, 584: 15, 724: 30, 727: 30}
groups = np.arange(len(sites))
groups[23] = 3
ages = kids.age.to_numpy()
initial = pd.Index(sites.location_id).get_indexer(draw.location_id)
assert (initial >= 0).all()


def counts(where):
    return np.bincount(groups[where], minlength=len(groups))


def band_counts(where, band):
    return counts(where[(ages < 3) == band])


def total_violations(where, use_bands):
    totals = counts(where)
    young = band_counts(where, True)
    excess = {}
    for j, c in limits.items():
        n = max(0, totals[j] - c)
        if use_bands and j in split:
            n = max(0, young[j] - split[j]) + max(0, totals[j] - young[j] - (c - split[j]))
        if n > 0:
            excess[j] = int(n)
    return excess


summary = []
for rule in ("facility", "groups"):
    by_age = rule == "groups"
    excess = total_violations(initial, by_age)
    print(rule, "over", excess)
    # Candidates can stay within the documented limit, or move to another
    # age-compatible site within 8 km. Only use otherwise empty whole units
    # of estimated day attraction at unverified receivers. No new sites.
    selected = np.flatnonzero(np.isin(groups[initial], list(excess)))
    src = initial[selected]
    xy = eg._xy(kids)[selected]
    dist = cdist(xy, eg._xy(sites)) / 1000
    before = dist[np.arange(len(selected)), src]
    child_young = ages[selected] < 3
    spare = (np.floor(sites.capacity).astype(int).to_numpy() - counts(initial)).clip(min=0)
    spare[23] = 0
    spare[list(limits)] = 0
    inside = (
        (dist <= 8)
        & (ages[selected, None] >= sites.min_age.to_numpy())
        & (ages[selected, None] <= sites.max_age.to_numpy())
    )
    spare[~inside.any(axis=0)] = 0
    # Keep every change minimal in number, then minimise positive additional distance.
    # An 8 km upper bound per move makes one extra move more expensive than all detours.
    receivers = np.repeat(np.arange(len(groups)), spare)
    detour = (dist[:, receivers] - before[:, None]).clip(min=0)
    cost = np.where(inside[:, receivers], 8 * len(selected) + 1 + detour, np.inf)
    blocks = [cost]
    for j in excess:
        for band in [True, False] if by_age and j in split else [None]:
            keep = groups[src] == j
            if band is not None:
                keep &= child_young == band
            cap = limits[j] if band is None else (split[j] if band else limits[j] - split[j])
            blocks.append(np.repeat(np.where(keep, 0.0, np.inf)[:, None], cap, axis=1))
    i, col = linear_sum_assignment(np.hstack(blocks))
    assert np.array_equal(i, np.arange(len(selected)))
    move = col < len(receivers)
    final = initial.copy()
    final[selected[move]] = receivers[col[move]]
    assert not total_violations(final, by_age)
    assert move.sum() == sum(excess.values())
    assert (counts(final) - counts(initial) <= spare).all()
    after = dist[i, final[selected]]
    assert inside[i[move], final[selected[move]]].all()
    stats = dict(
        rule=rule,
        reviewed=len(limits),
        over_sites=len(excess),
        moved=move.sum(),
        recipients=len(set(final[selected[move]])),
        mean_before=before[move].mean(),
        mean_after=after[move].mean(),
        max_after=after[move].max(),
        estimated_receivers=int(move.sum()),
    )
    summary.append(stats)
    # Feasibility bound with stronger evidence for receiving sites. An
    # empty slot according to a weight does not establish a licensed vacancy.
    for evidence in ("explicit_age", "explicit_age_and_size"):
        slots = []
        destinations = []
        for j, site in enumerate(sites.itertuples()):
            if j in excess or j == 23 or site.service not in ("mixed", "preschool", "nursery"):
                continue
            if j not in limits and evidence == "explicit_age_and_size":
                continue
            if j in split and by_age:
                for band in [True, False]:
                    limit = split[j] if band else limits[j] - split[j]
                    n = limit - band_counts(initial, band)[j]
                    if n > 0:
                        destinations.extend([j] * n)
                        slots.extend([inside[:, j] & (child_young == band)] * n)
            else:
                n = limits[j] - counts(initial)[j] if j in limits else spare[j]
                if n > 0:
                    destinations.extend([j] * n)
                    slots.extend([inside[:, j]] * n)
        # Reuse stay columns. Each original child can stay or move to
        # an eligible receiving slot, or use a unit-cost dummy column.
        changes = np.where(np.column_stack(slots), 0.0, np.inf) if slots else np.empty((len(src), 0))
        big = 8 * len(src) + 1
        changes += big + (dist[:, destinations] - before[:, None]).clip(min=0)
        diag = np.hstack([changes, *blocks[1:], np.full((len(src), len(src)), big**2)])
        who, where = linear_sum_assignment(diag)
        unmet = int((where >= diag.shape[1] - len(src)).sum())
        accepted = where < len(destinations)
        changed_to = np.array(destinations, dtype=int)[where[accepted]]
        print(
            evidence,
            "sites",
            np.unique(changed_to, return_counts=True),
            "max",
            dist[who[accepted], changed_to].max(initial=0),
        )
        assert accepted.sum() + unmet == move.sum()
        stats[evidence + "_max_km"] = dist[who[accepted], changed_to].max(initial=0)
        stats[evidence] = move.sum() - unmet
    print(stats)
    print("known targets", {j: int(counts(final)[j]) for j in limits})
pd.DataFrame(summary).to_csv(root / "child_caps.csv", index=False, float_format="%.5f")
old_counts = counts(pd.Index(sites.location_id).get_indexer(kids.location_id))
out = pd.DataFrame(
    [
        dict(
            site=f"kita_{j}" if j != 3 else "kita_3+kita_23",
            limit=c,
            nursery_limit=split.get(j),
            archive=old_counts[j],
            both=counts(initial)[j],
            both_u3=band_counts(initial, True)[j],
            with_groups=counts(final)[j],
            with_groups_u3=band_counts(final, True)[j],
        )
        for j, c in limits.items()
    ]
)
out.to_csv(root / "child_caps_by_site.csv", index=False)
