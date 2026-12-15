"""Cross-check the archived shift perimeters and childcare destinations. Aggregate outputs only."""

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

D = Path("eqasim-data/data/braunschweig")
C = Path("../cache")


def get(name):
    (f,) = C.glob("*." + name + "__*.p")
    return pd.read_pickle(f)


b = get("building_potentials")
k = get("kita_facilities")
x = get("workplace_exchange_stage")[0]
ic = get("incommuters")["persons"]
w = get("locations.work")
pl = get("workplace_places_stage")
e = get("education_gravity").query('routed_level == "kindergarten"')
s = pd.read_csv(D / "svb/workplace_pinned_sites.csv", dtype={"ags": str})
ss = s.dropna(subset=["building_ids"]).copy()
ss["building_ids"] = ss.building_ids.str.split("|", regex=False)
pins = ss.explode("building_ids")
assert pins.building_ids.is_unique and b.building_id.is_unique
assert b.crs.to_epsg() == k.crs.to_epsg() == 25832
g = pins.merge(b, left_on="building_ids", right_on="source_building_id", how="left", validate="1:1")
assert g.building_id.notna().all()
w = w.merge(pl[["location_id", "site_id", "place_type"]], on="location_id", validate="1:1")
w["residents"] = w.location_id.map(x.location_id.value_counts()).fillna(0).astype(int)
w["outside"] = w.location_id.map(ic.work_location_id.value_counts()).fillna(0).astype(int)
assert ic.work_location_id.isin(w.location_id).all()
wp = w[w.site_id != ""]
assert (wp.site_id == wp.building_id.map(g.set_index("building_id").site_id)).all()
print(
    "sites, mapped, pins, AGS mismatches",
    len(s),
    len(ss),
    len(g),
    (g.ags != g.commune_id.str[:5] + g.commune_id.str[-3:]).sum(),
)
g = g.merge(wp.groupby("building_id")[["residents", "outside"]].sum(), how="left", on="building_id").fillna(
    {"residents": 0, "outside": 0}
)
types = pd.read_csv(D / "svb/shift_place_types.csv", comment="#")
g["place_type"] = g.bosserhof_class_clean.map(types.set_index("bosserhof_class").place_type)
g["hospital"] = g.site_id.isin(g[g.bosserhof_class_clean == "hospitals"].site_id)
g["review"] = np.where(g.hospital, g.place_type != "care", ~g.place_type.isin(["production", "logistics"]))
print(
    g.groupby(["hospital", "place_type"])[["residents", "outside"]].agg(
        {"residents": ["size", "sum"], "outside": "sum"}
    )
)
print(
    g[g.review]
    .groupby(["site_id", "bosserhof_class_clean"])
    .agg(n=("building_id", "size"), res=("residents", "sum"), ext=("outside", "sum"))
    .to_string()
)
k["assigned"] = k.location_id.map(e.location_id.value_counts()).fillna(0).astype(int)
assert k.assigned.sum() == len(e)
kg = b[b.bosserhof_class_clean == "kindergartens"].copy()
dist, ix = cKDTree(np.c_[k.geometry.x, k.geometry.y]).query(np.c_[kg.centroid.x, kg.centroid.y])
kg["dist"] = dist
kg["kita"] = k.location_id.to_numpy()[ix]
kg["children_at_nearest"] = k.assigned.to_numpy()[ix]
kg["site"] = kg.source_building_id.map(g.set_index("source_building_id").site_id)
kg["positive"] = kg.potential_kindergarten.gt(0)
kg["peine"] = kg.commune_id == "031570006006"
print(
    kg[kg.site.notna()][["site", "source_building_id", "dist", "kita", "children_at_nearest"]].to_string(
        index=False
    )
)
print(
    kg.groupby(["peine", "positive"]).dist.agg(
        n="size",
        beyond50=lambda s: (s > 50).sum(),
        beyond100=lambda s: (s > 100).sum(),
        beyond250=lambda s: (s > 250).sum(),
    )
)
print("sites total, empty, children, capacity", len(k), (k.assigned == 0).sum(), len(e), k.capacity.sum())
o = get("locations.education").query('education_type == "kindergarten" and commune_id == "031570006006"')
pe = k[k.geometry.to_wkb().isin(o.geometry.to_wkb())]
print(
    "Peine OSM, final, empty, capacity, children",
    len(o),
    len(pe),
    (pe.assigned == 0).sum(),
    pe.capacity.sum(),
    pe.assigned.sum(),
)
print(
    "closest pair",
    cKDTree(np.c_[pe.geometry.x, pe.geometry.y]).query(np.c_[pe.geometry.x, pe.geometry.y], 2)[0][:, 1].min(),
)
print(
    "kita floors",
    g[g.bosserhof_class_clean == "kindergartens"][
        ["site_id", "source_building_id", "residents", "outside"]
    ].to_string(index=False),
)
from scipy.spatial import cKDTree

from braunschweig.data.schools.kita_facilities import lsn_unit

lsn = pd.read_csv(D / "schools/nds_kitas_zgb.csv", dtype={"lsn_code": str}).set_index("lsn_code")
sup = pd.read_csv(D / "schools/kita_site_supplements.csv", dtype={"lsn_code": str})
pois = get("locations.education").query('education_type=="kindergarten"').copy()


def code(c):
    s = lsn_unit(c)
    return s if s in lsn.index else c[2:5]


pois["unit"] = pois.commune_id.map(code)
lst = []
for unit, row in lsn.sort_index().iterrows():
    o = pois[pois.unit == unit]
    s = sup[sup.lsn_code == unit]
    sites = s[["x_25832", "y_25832"]].to_numpy() if len(s) else np.c_[o.geometry.x, o.geometry.y]
    ds, i = cKDTree(np.c_[k.geometry.x, k.geometry.y]).query(sites)
    assert np.max(ds) < 0.001
    # Coincident points can have separate rows. Reconcile all copies exactly once.
    ps = k.iloc[cKDTree(sites).query(np.c_[k.geometry.x, k.geometry.y])[0] < 0.001]
    assert len(ps) == len(sites) and np.isclose(ps.capacity.sum(), row.plaetze)
    bkg = kg[kg.positive & kg.commune_id.map(code).eq(unit)]
    lst.append(
        dict(
            code=unit,
            area=row["name"],
            register=int(row.einrichtungen),
            osm=len(o),
            supplied=len(s),
            destinations=len(ps),
            capacity=int(row.plaetze),
            assigned=int(ps.assigned.sum()),
            empty=int(ps.assigned.eq(0).sum()),
            gap100=int((bkg.dist > 100).sum()),
            generic_buildings=len(bkg),
            near10=0 if len(ps) < 2 else len(cKDTree(sites).query_pairs(10)),
        )
    )
units = pd.DataFrame(lst)
assert units.destinations.sum() == len(k) and units.assigned.sum() == len(e)
units["difference"] = units.destinations - units.register
print(
    "units",
    len(units),
    "fewer,more,equal",
    (units.difference < 0).sum(),
    (units.difference > 0).sum(),
    (units.difference == 0).sum(),
)
print(units.select_dtypes("number").sum())
print(units.nlargest(10, "gap100").to_string(index=False))
print("weight-based empties:", k[k.assigned == 0].capacity.describe().to_dict())
print("Kita under 3 and zero:", ((k.capacity < 3) & (k.assigned == 0)).sum())
print("Peine observed versus candidate nearest cases")
print(
    kg[kg.positive & kg.peine & (kg.dist > 100)][
        ["source_building_id", "dist", "kita", "children_at_nearest"]
    ].to_string(index=False)
)
outside = kg[kg.positive & ~kg.commune_id.map(code).isin(lsn.index)]
print("Outside LSN units", outside[["commune_id", "source_building_id", "dist"]].to_string(index=False))
assert units.generic_buildings.sum() + len(outside) == kg.positive.sum()
import os

out = Path(os.environ["RUN"])
units.to_csv(out / "district_kita_audit.csv", index=False)
audit = (
    g.groupby(["site_id", "bosserhof_class_clean", "place_type", "review"])
    .agg(buildings=("building_id", "size"), residents=("residents", "sum"), external=("outside", "sum"))
    .reset_index()
)
audit[["residents", "external"]] = audit[["residents", "external"]].astype(int)
assert audit.buildings.sum() == 1537
audit.to_csv(out / "site_audit.csv", index=False)
