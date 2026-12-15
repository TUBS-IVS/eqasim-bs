"""Run one arm from the common frozen population. Only aggregate outputs are publishable."""

import os
import resource
import sys
import time
from pathlib import Path

import geopandas as gp
import numpy as np
import pandas as pd
from child_archive import Context, cfg

from braunschweig.data.schools.kita_facilities import apply_kita_evidence
from braunschweig.synthesis.locations import education_gravity as eg
from braunschweig.synthesis.regular_locations import school_allocation as school

eg.configure(Context())
start = time.perf_counter()
out = Path(os.environ["OUT"])
case = sys.argv[1]
assert case in ("A", "B", "C", "D", "P", "Q")
kids, need, sites, centre, state, rng = pd.read_pickle(out / "frozen.p")
evidence = pd.read_csv("eqasim-data/data/braunschweig/schools/kita_capacity_evidence.csv")
unit = sites.groupby("lsn_code").register_capacity.sum()
if case in ("B", "C", "D"):
    # Historical scenario only. The existing all-age total stays unchanged.
    extra = dict(
        kita_source="building/DENIAL6100001eLb",
        lsn_code="157006",
        weight_basis="building",
        location_id="trollwald",
        geometry=centre,
        register_capacity=0.0,
        care_share=1.0,
        min_age=0,
        max_age=2,
        service="nursery",
        service_basis="historical",
        capacity=0.0,
    )
    sites = pd.concat(
        [sites, gp.GeoDataFrame([extra], geometry="geometry", crs=sites.crs)], ignore_index=True
    )
else:
    evidence = evidence[evidence.basis != "historical"]
if case != "A":
    sites = apply_kita_evidence(sites, evidence, estimate=case in ("C", "D", "P", "Q"))
    np.testing.assert_allclose(sites.groupby("lsn_code").register_capacity.sum(), unit)
slope = cfg["education_gravity_slope_by_level_rs7"].copy()
if case in ("B", "C", "Q"):
    # Undo the day-only factor to isolate capacity changes.
    slope["kindergarten"] = {k: v * 2 for k, v in slope["kindergarten"].items()}
settings = dict(
    slope_by_level=cfg["education_gravity_slope_by_level"],
    slope_by_level_rs7=slope,
    max_radius_km_by_level=cfg["education_gravity_max_radius_km_by_level"],
    max_iterations=cfg["education_gravity_max_iterations"],
    tolerance=cfg["education_gravity_tolerance"],
)
day_rng = np.random.RandomState()
day_rng.set_state(state)
draw = eg.assign_education_locations(kids, None, None, sites, settings, day_rng)
assert np.array_equal(draw.person_id, kids.person_id)
if case == "A":
    assert np.array_equal(draw.location_id, kids.baseline)
    sites = apply_kita_evidence(sites, evidence, estimate=False).assign(capacity=sites.capacity)
sites = sites.set_index("location_id").sort_index()
day = pd.Series(draw.location_id.to_numpy(), index=kids.person_id)
kids = kids.set_index("person_id")
fixed = day[kids.retained]
target = school._largest_remainder(len(fixed) + len(need), sites.capacity, rng)
residual = (target - fixed.value_counts().reindex(sites.index, fill_value=0)).clip(lower=0)
ages = pd.concat([kids.age, need.age], verify_integrity=True)


def score(label, assignment, homes):
    idx = sites.index.get_indexer(assignment)
    assert (idx >= 0).all() and assignment.index.is_unique
    selected = sites.iloc[idx]
    age = ages.loc[assignment.index].to_numpy()
    valid = (age >= selected.min_age.to_numpy()) & (age <= selected.max_age.to_numpy())
    xy = eg._xy(homes.loc[assignment.index])
    km = np.linalg.norm(eg._xy(selected) - xy, axis=1) / 1000
    if case != "A":
        assert valid.all()
        for h, a, d in zip(xy[km > 8], age[km > 8], km[km > 8]):
            pool = sites[(sites.min_age <= a) & (sites.max_age >= a) & (sites.capacity > 0)]
            assert abs(np.linalg.norm(eg._xy(pool) - h, axis=1).min() / 1000 - d) < 1e-8
    frame = sites.groupby("establishment_id").agg(
        weight=("capacity", "sum"),
        limit=("limit_total", "first"),
        nursery=("limit_u3", "first"),
        older=("limit_age3_5", "first"),
        basis=("capacity_basis", "first"),
    )
    frame["used"] = selected.establishment_id.value_counts().reindex(frame.index, fill_value=0)
    frame["u3"] = selected[age < 3].establishment_id.value_counts().reindex(frame.index, fill_value=0)
    frame["age3_5"] = frame.used - frame.u3
    frame["ratio"] = frame.used / frame.limit
    frame["excess"] = (frame.used - frame.limit).clip(lower=0)
    frame["age_excess"] = (frame.u3 - frame.nursery).clip(lower=0) + (frame.age3_5 - frame.older).clip(
        lower=0
    )
    frame.to_csv(out / f"{case}_{label}.csv", float_format="%.5f")
    if case != "A":
        assert frame.excess.sum() == 0 and frame.age_excess.sum() == 0
    unknown = frame.limit.isna() & frame.weight.gt(0)
    row = dict(
        case=case,
        ledger=label,
        n=len(assignment),
        u3=(age < 3).sum(),
        age_conflicts=(~valid).sum(),
        mean_km=km.mean(),
        median_km=np.median(km),
        p95_km=np.quantile(km, 0.95),
        beyond8=(km > 8).sum(),
        limited=frame.limit.count(),
        seats=frame.limit.sum(),
        occupied=frame.loc[~frame.limit.isna(), "used"].sum(),
        unused=(frame.limit - frame.used).clip(lower=0).sum(),
        empty=frame.ratio.eq(0).sum(),
        full=frame.ratio.eq(1).sum(),
        overflow=frame.excess.sum(),
        age_overflow=frame.age_excess.sum(),
        median_fill=frame.ratio.median(),
        p95_fill=frame.ratio.quantile(0.95),
        unverified=frame.loc[unknown, "used"].sum(),
        unknown_peak=frame.loc[unknown, "used"].max(),
        above_weight=(frame.loc[unknown, "used"] - frame.loc[unknown, "weight"]).clip(lower=0).sum(),
    )
    if label == "day":
        check = kids[["home_rs7", "target"]].assign(km=km).groupby("home_rs7").km
        row.update(
            changed=(assignment != kids.baseline).sum(),
            retained_changed=(fixed != kids.loc[fixed.index, "baseline"]).sum(),
            mid_mae=np.mean(abs(check.transform("mean") - kids.target)),
        )
    else:
        row["over_target"] = (
            (assignment.value_counts().reindex(sites.index, fill_value=0) - target).clip(lower=0).sum()
        )
    print(row)
    return row


rows = [score("day", day, kids)]
if case != "A":
    settings["slope_by_level_rs7"] = cfg["education_gravity_slope_by_level_rs7"]
    added, diag = school._draw_quotas(
        need,
        need.iloc[:0],
        sites,
        residual.to_numpy(int),
        settings,
        "kindergarten",
        rng,
        (sites.index.get_indexer(fixed), ages.loc[fixed.index]),
    )
    regular = pd.concat([fixed, added], verify_integrity=True)
    assert len(regular) == 47082 and regular.loc[fixed.index].equals(fixed)
    rows.append(score("regular", regular, pd.concat([kids, need])))
    rows[-1].update(diag["kindergarten"])
    pd.to_pickle((draw, sites.reset_index(), regular), out / f"{case}_private.p")
for row in rows:
    row.update(
        seconds=time.perf_counter() - start,
        peak_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
    )
pd.DataFrame(rows).to_csv(out / f"{case}_summary.csv", index=False, float_format="%.6f")
