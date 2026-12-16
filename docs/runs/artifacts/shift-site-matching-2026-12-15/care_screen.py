"""Spatial consistency of the archived education, employment and hospital targets."""

import os
from pathlib import Path

import geopandas as gp
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree


def get(s):
    (f,) = Path("../cache").glob("*." + s + "__*.p")
    return pd.read_pickle(f)


root = Path(os.environ["RUN"])
b = get("building_potentials")
k = get("kita_facilities")
u = get("university_facilities").query("scope=='local'").copy()
s = get("schools.facilities")
e = get("education_gravity")
w = get("locations.work")
before = get("workplace_places_stage")
after = pd.read_pickle(root / "campus" / "places.p")
assert before.location_id.is_unique and after.location_id.is_unique
pd.testing.assert_frame_equal(before.drop(columns="site_id"), after.drop(columns="site_id"))
chg = (
    before.loc[before.site_id.ne(after.site_id)]
    .merge(w[["location_id", "building_id", "employees"]], on="location_id")
    .merge(b.drop(columns="geometry"), on="building_id")
)
assert (
    len(chg) == 4
    and (chg.bosserhof_class_clean == "kindergartens").all()
    and (after.loc[before.site_id.ne(after.site_id), "site_id"] == "").all()
)
print(
    "Operational changes",
    chg[["source_building_id", "site_id", "employees", "place_type"]].to_string(index=False),
)
assert all(d.crs.to_epsg() == 25832 for d in [b, k, u, s])
for d in [k, u]:
    d["assigned"] = d.location_id.map(e.location_id.value_counts()).fillna(0).astype(int)


def dist(a, b):
    return cKDTree(np.c_[b.geometry.x, b.geometry.y]).query(np.c_[a.geometry.x, a.geometry.y])


def join(d):
    return gp.sjoin(d.reset_index(drop=True), b, how="left", predicate="within")


kj = join(k)
uj = join(u)
sj = join(s)
assert all(d.index.is_unique for d in (kj, sj, uj))
for frame in (kj, sj, uj):
    frame["building_id"] = frame.building_id.astype("Int64")
    assert frame.building_id.dropna().isin(b.building_id).all()


def members(df, pl):
    jobs = w.merge(pl[["location_id", "site_id"]], on="location_id", validate="1:1").query('site_id!=""')
    return df[df.building_id.notna()].merge(
        jobs[["building_id", "site_id"]].drop_duplicates(), on="building_id"
    )


assert all(members(df, after).empty for df in (kj, sj, uj))
assert len(members(kj, before)) == 3
print(
    "overlaps in campus buildings",
    len(set(kj.building_id.dropna()) & set(uj.building_id.dropna())),
    len(set(kj.building_id.dropna()) & set(sj.building_id.dropna())),
)
p = get("population.sampled")
kind = e[e.routed_level == "kindergarten"][["person_id", "location_id"]].merge(
    p[["person_id", "age"]], on="person_id", validate="1:1"
)
assert kind.age.between(0, 5).all() and len(kind) == 43519 and kind.location_id.isin(k.location_id).all()
kj["under3"] = kj.location_id.map(kind[kind.age < 3].location_id.value_counts()).fillna(0).astype(int)
kj["three_to_five"] = kj.assigned - kj.under3
kj["four_to_five"] = kj.location_id.map(kind[kind.age >= 4].location_id.value_counts()).fillna(0).astype(int)
kj["school_target"] = kj.building_id.isin(sj.building_id.dropna())
kj["university_target"] = kj.building_id.isin(uj.building_id.dropna())
kj["pinned_before"] = kj.location_id.isin(members(kj, before).location_id)
kj["pinned_after"] = kj.location_id.isin(members(kj, after).location_id)
dist_u, _ = dist(kj, u)
kj["university_m"] = dist_u.round(1)
areas = pd.read_pickle(root / "campus_multipolygons.p")
pts = pd.read_pickle(root / "campus_points.p")
areas["geometry"] = areas.geometry.make_valid()
area_types = ["university", "college", "school", "hospital", "clinic", "research_institute"]
areas["use"] = np.where(
    areas.amenity.isin(area_types),
    areas.amenity,
    np.where(
        areas.landuse.isin(["industrial", "commercial", "education", "institutional"]), areas.landuse, None
    ),
)
universe = get("spatial.municipalities").to_crs(25832).geometry.union_all()
places = areas[areas.use.notna() & areas.intersects(universe)].copy()
inside = gp.sjoin(k, places[["name", "use", "geometry"]], how="inner", predicate="within")

kj["area_types"] = kj.location_id.map(
    inside.groupby("location_id").use.agg(lambda x: "|".join(sorted(set(x))))
).fillna("")
pts["amenity"] = pts.other_tags.str.extract('"amenity"=>"([^"]*)"')
poi = pd.concat([areas, pts], ignore_index=True)
poi = poi[poi.intersects(universe)].copy()
poi["address"] = (
    poi.other_tags.str.extract('"addr:street"=>"([^"]*)"').fillna("").iloc[:, 0]
    + " "
    + poi.other_tags.str.extract('"addr:housenumber"=>"([^"]*)"').fillna("").iloc[:, 0]
)
poi["oid"] = poi.osm_way_id.fillna(poi.osm_id)
poi["x"] = poi.geometry.centroid.x
poi["y"] = poi.geometry.centroid.y
poi["dist_k"], j = cKDTree(np.c_[k.geometry.x, k.geometry.y]).query(poi[["x", "y"]])
poi["id"] = k.location_id.to_numpy()[j]
poi["assigned"] = k.assigned.to_numpy()[j]
poi["capacity"] = k.capacity.to_numpy()[j]
care = poi[poi.amenity.isin(["kindergarten", "childcare"]) | poi.building.eq("kindergarten")].copy()

# Use a 1 m limit for matching names. Larger offsets can belong to a
# neighbouring facility. The campus and school intersections are independent.
care = care[care.dist_k <= 1].copy()
care["name"] = care.name.fillna("")
care["area_label"] = care.name.str.contains(
    r"\bHort\b|\bSchulkindergarten\b|Wohngruppe|Schülerladen|[Hh]ort$|[Kk]inderhort", case=False
)
care["nursery_label"] = care.name.str.contains(r"krippe|kinderkrippe", case=False)
kj["review_name"] = kj.location_id.isin(care.loc[care.area_label, "id"])
kj["nursery_name"] = kj.location_id.isin(care.loc[care.nursery_label, "id"])
kj["flag"] = (
    kj.review_name
    | kj.nursery_name
    | kj.school_target
    | kj.university_target
    | kj.bosserhof_class_clean.isin(["schools", "universities"])
    | (kj.area_types != "")
    | kj.location_id.isin(
        ["kita_2", "kita_3", "kita_6", "kita_31", "kita_162", "kita_682", "kita_600", "kita_616"]
    )
)
kj["osm_name"] = kj.location_id.map(care.groupby("id").name.agg(lambda x: " | ".join(sorted(set(x) - {""}))))
kj["address"] = kj.location_id.map(
    care.groupby("id").address.agg(lambda x: " | ".join(sorted(set(x) - {" "})))
)
# Primary or area weights are selected over all sites of a reporting unit.
from braunschweig.data.building_potential_attach import attach_potential
from braunschweig.data.schools.kita_facilities import _unit_weights, lsn_unit

raw = get("locations.education").query('education_type=="kindergarten"').copy()
lsn = pd.read_csv(
    "eqasim-data/data/braunschweig/schools/nds_kitas_zgb.csv", dtype={"lsn_code": str}
).set_index("lsn_code")
sup = pd.read_csv("eqasim-data/data/braunschweig/schools/kita_site_supplements.csv", dtype={"lsn_code": str})
raw["potential"] = attach_potential(
    raw, b, "potential_kindergarten", fallback=np.full(len(raw), np.nan), label="kita"
)[0]
raw["unit"] = raw.commune_id.map(lambda c: lsn_unit(c) if lsn_unit(c) in lsn.index else c[2:5])
types = []
for unit, sub in raw.groupby("unit"):
    if unit in sup.lsn_code.values:
        types.append((unit, "supplement", len(sub), 0))
        continue
    weights, primary = _unit_weights(sub, "potential", "weight")
    types.append((unit, "potential" if primary else "area", len(sub), int(sub.potential.gt(0).sum())))
    if unit in ("101", "157006"):
        cap = weights / weights.sum() * float(lsn.loc[unit].plaetze)
        x = kj[kj.geometry.to_wkb().isin(sub.geometry.to_wkb())]
        assert np.allclose(sorted(x.capacity), sorted(cap))
        print(unit, len(x), primary, sub.potential.gt(0).sum())
print(
    pd.DataFrame(types, columns=["unit", "weight", "n", "potential"])
    .groupby("weight")
    .agg({"unit": "size", "n": "sum", "potential": "sum"})
)
out = kj[kj.flag].copy()
cols = [
    "location_id",
    "area_types",
    "bosserhof_class_clean",
    "pinned_before",
    "pinned_after",
    "school_target",
    "university_target",
    "university_m",
    "review_name",
    "nursery_name",
    "capacity",
    "assigned",
    "under3",
    "three_to_five",
    "four_to_five",
]
kj[cols + ["flag"]].round(3).to_csv(root / "childcare_screen.csv", index=False)
out["capacity"] = out.capacity.round(2)
print("review", len(out), out.review_name.sum(), out.nursery_name.sum(), out[out.review_name].assigned.sum())
detail = ["location_id", "capacity", "assigned", "under3", "three_to_five", "osm_name", "address"]
print(
    out[
        out.review_name
        | out.location_id.isin(
            [
                "kita_2",
                "kita_6",
                "kita_31",
                "kita_22",
                "kita_162",
                "kita_682",
                "kita_0",
                "kita_225",
                "kita_226",
            ]
        )
    ][detail].to_string(index=False)
)
print("nursery labels to review")
print(out[out.nursery_name][detail].to_string(index=False)[:2150])
print("uni sample", len(u), u.geometry.nunique(), len(u[u.destination_id.str.contains("03101000")]))
print("education points", len(kj), len(uj), len(sj))
for group in [kj.school_target, kj.bosserhof_class_clean.eq("schools"), kj.review_name, kj.nursery_name]:
    print(group.sum(), kj.loc[group, ["assigned", "three_to_five"]].sum().to_dict())
print(
    "same geometry for both BS institutions",
    set(u[u.destination_id.str.startswith("TU Braunschweig")].geometry.to_wkb())
    == set(u[u.destination_id.str.startswith("Hochsch.")].geometry.to_wkb()),
)

# Check the facility weights in the affected cities using the archived OSM areas.
osm = get("osm.locations")
raw["location_id"] = raw.geometry.to_wkb().map(k.set_index(k.geometry.to_wkb()).location_id)
check = raw[
    raw.location_id.isin(
        ["kita_2", "kita_3", "kita_6", "kita_31", "kita_137", "kita_162", "kita_600", "kita_601", "kita_616"]
    )
]
fac = osm[osm.location_type == "education"].drop_duplicates("geometry")
q = check.merge(fac[["geometry", "building", "amenity", "area", "floors"]], on="geometry", validate="1:1")
assert len(q) == len(check)
q[["location_id", "building", "amenity", "area", "floors", "weight", "potential"]].round(3).to_csv(
    root / "examples_weights.csv", index=False
)
print("Schuntersiedlung site area and overlap with positive buildings")
site = areas.loc[areas.osm_way_id == "27756135"].geometry.item()
mask = b.intersects(site) & b.potential_kindergarten.gt(0)
print(
    site.area, b[mask].intersection(site).area.sum(), mask.sum(), b.loc[mask, "potential_kindergarten"].sum()
)
