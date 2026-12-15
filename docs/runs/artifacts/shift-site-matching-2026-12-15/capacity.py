"""Bounds for late placement with only within-cell, distance-compatible bilateral swaps."""

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching

from braunschweig.calibration.commute_day_state_reference import COMMUTE_CLASS_EDGES_KM
from braunschweig.synthesis.shift_days import exchange as ex
from braunschweig.synthesis.shift_days import places


def cached(name):
    (file,) = Path("../cache").glob("*." + name + "__*.p")
    return pd.read_pickle(file)


pl = cached("workplace_places_stage")
d = pd.read_csv(
    "eqasim-data/output_bs_100pct_allfeat_popsim/analysis/work_time_classes_vs_srv/class_by_step.csv"
).set_index("person_id")
exdir = next(Path("../cache").glob("*workplace_exchange_stage__*.cache"))
par = json.loads((exdir / "workplace_exchange_stage_report.json").read_text())["parameters"]
kw = dict(
    band_edges_km=COMMUTE_CLASS_EDGES_KM,
    far_threshold_km=par["far_threshold_km"],
    detour_factor=par["detour_factor"],
)
p = cached("primary.candidates")["persons"]
p = p[p.has_work_trip].merge(cached("home_cell")[["household_id", "geometry"]], on="household_id", how="left")
geo = gpd.GeoSeries(p.geometry)
p["home_x"] = geo.x
p["home_y"] = geo.y
p = p.rename(columns={"commune_id": "origin_zone"})
p[["cx", "cy"]] = p.groupby("origin_zone")[["home_x", "home_y"]].transform("mean")
old = cached("replacement_education_gravity")[0]
f = (
    pd.DataFrame(
        dict(
            person_id=old.person_id,
            location_id=old.location_id,
            work_x=gpd.GeoSeries(old.geometry).x,
            work_y=gpd.GeoSeries(old.geometry).y,
        )
    )
    .merge(p.drop(columns="geometry"), on="person_id", validate="1:1")
    .merge(pl, on="location_id", how="left", validate="m:1")
)
f["far_side"] = np.hypot(f.work_x - f.cx, f.work_y - f.cy) > par["far_class_min_distance_m"]
f["work_time_class"] = f.person_id.map(d.class_trips_built)
f = f.merge(places.place_weights(pl, par["weights"]), on="location_id", how="left", validate="m:1")
assert (f.person_id == old.person_id).all()

import os

folder = Path(os.environ["RUN"])
cells = pd.read_csv(folder / "optimal/reservations.csv")
site = "vw_wolfsburg_stammwerk"
rr = cells[
    (cells.shift_class == "late") & (cells.site_id == site) & ~cells.cell.str.startswith("03103")
].set_index("cell")
prep = ex.prepare_workers(f, **kw)
prep = prep[~prep.cell.str.startswith("03103")]
rows = []
for cell, group in prep.groupby("cell"):
    own = group.work_time_class.eq("late")
    vw = group.site_id.eq(site)
    city = group.town.str.startswith("03103")
    row = {
        "origin": cell[:5],
        "band": group.band.iloc[0],
        "supply": own.sum(),
        "city_now": (own & city).sum(),
        "vw_now": (own & vw).sum(),
    }
    for label, mask in [("city", city), ("vw", vw)]:
        a = group[own & ~mask]
        b = group[mask & group.work_time_class.eq("other")]
        row[label + "_max"] = int((own & mask).sum())
        if a.empty or b.empty:
            continue

        def compatible(src, dst):
            distance = ex.commute_distance_km(
                src.home_x.to_numpy()[:, None],
                src.home_y.to_numpy()[:, None],
                dst.work_x.to_numpy(),
                dst.work_y.to_numpy(),
                kw["detour_factor"],
            )
            return (ex.distance_band(distance, COMMUTE_CLASS_EDGES_KM) == row["band"]) & (
                ex.is_far_commute(distance, kw["far_threshold_km"])
                == src.far_threshold_side.to_numpy()[:, None]
            )

        fit = compatible(a, b) & compatible(b, a).T
        row[label + "_max"] += int(
            (maximum_bipartite_matching(csr_matrix(fit), perm_type="column") >= 0).sum()
        )
    if cell in rr.index:
        slot = rr.loc[cell]
        row.update(
            reserved=int(slot.drawn), served=int(slot.paired), upper=min(row["vw_max"], int(slot.drawn))
        )
    rows.append(row)
r = pd.DataFrame(rows).fillna(0).astype(int)
print(r.groupby("origin").sum().drop(columns="band").to_string())
print(r.groupby("band").sum().drop(columns="origin").to_string())
print(r.drop(columns=["band", "origin"]).sum().to_dict())
for key, other in (("origin", "band"), ("band", "origin")):
    r.groupby(key).sum().drop(columns=other).to_csv(folder / f"bounds_by_{key}.csv")
assert (r.upper >= r.served).all() and r.reserved.sum() == 2048
