"""Audit campus attribution and childcare building coverage. No assignment edits."""

import os
from pathlib import Path

import geopandas as gp
import numpy as np
import pandas as pd
from child_archive import get, root
from scipy.spatial import cKDTree

u = get("university_facilities").query("scope=='local' and site_ags8=='03101000'").copy()
u["enrolled"] = u.destination_id.str.split(" ").str[0].map({"TU": "TU", "Hochsch.": "HBK"})
assert u.enrolled.notna().all()
points = u.drop_duplicates("geometry").reset_index(drop=True)
assert len(u) == 358 and len(points) == 179
a = pd.read_pickle(root / "campus_multipolygons.p").to_crs(u.crs)
a = a[a.amenity == "university"].copy()
a["campus"] = np.select(
    [
        a.name.str.startswith(("TU Braunschweig", "Technische Universität Braunschweig"), na=False),
        a.name.eq("Hochschule für Bildende Künste Braunschweig"),
    ],
    ["TU", "HBK"],
    default="",
)
hits = gp.sjoin(points[["geometry"]], a.loc[a.campus.ne(""), ["geometry", "campus"]], predicate="within")
hit = hits.groupby(level=0).campus.agg(lambda x: x.iloc[0] if x.nunique() == 1 else "ambiguous")
points["campus"] = hit.reindex(points.index, fill_value="unknown")
print(points.campus.value_counts())
by_site = u.merge(points[["geometry", "campus"]], on="geometry", validate="m:1")
e = get("education_gravity")
d = e.merge(
    by_site[["location_id", "enrolled", "campus", "destination_id"]],
    on=["location_id", "destination_id"],
    validate="m:1",
)
assert len(d) == e.location_id.isin(u.location_id).sum()
matrix = pd.crosstab(d.enrolled, d.campus)
matrix.loc["unique_sites"] = points.campus.value_counts()
print(matrix)
matrix.to_csv(root / "child_campus.csv")

sites = pd.read_pickle(root / "education_sites.p").query('education_type=="kindergarten"')
k = pd.read_pickle(root / "child_both.p")[1]
sites = k.merge(sites.drop(columns="location_id"), on="geometry", validate="1:1")
polys = gp.GeoSeries.from_wkb(sites.kita_shape.to_numpy(), crs=k.crs)
b = get("building_potentials")
b = b.loc[b.potential_kindergarten.gt(0)].reset_index(drop=True)
matches = gp.sjoin(gp.GeoDataFrame(geometry=polys), b, predicate="intersects")
pairs = []
for i, j in zip(matches.index, matches.index_right):
    x, y = polys.iloc[i], b.geometry.iloc[j]
    if x.geom_type == "Point" or x.intersection(y).area >= 0.5 * y.area:
        pairs.append((i, j))
links = pd.DataFrame(pairs, columns=["site", "building"])
links["count"] = links.groupby("building").site.transform("size")
multi = links[links["count"] > 1]
assert multi.site.nunique() == k.weight_basis.eq("shared").sum()
print("sites sharing buildings", multi.site.nunique(), "buildings", multi.building.nunique())
print(
    "Schuntersiedlung",
    links[links.site.isin(sites[sites.location_id.isin(["kita_3", "kita_23"])].index)],
)
shared = multi.merge(sites[["location_id", "kita_source"]], left_on="site", right_index=True)
shared["group"] = pd.factorize(shared.building)[0] + 1
shared[["group", "location_id", "kita_source"]].to_csv(root / "child_shared.csv", index=False)
tree = cKDTree(np.c_[k.geometry.x, k.geometry.y])
near = tree.query_pairs(10)
groups = links.groupby("site").building.agg(set).to_dict()
site_index = dict(zip(sites.location_id, sites.index))
print(
    "Within 10m, same building:",
    len(near),
    sum(
        bool(
            groups.get(site_index.get(k.location_id[i]), set())
            & groups.get(site_index.get(k.location_id[j]), set())
        )
        for i, j in near
    ),
)

# A small review queue rather than automatic reassignment of unknown sites.
uni_sites = pd.read_pickle(root / "education_sites.p").query('education_type=="university"')
review = points[points.campus == "unknown"].merge(
    uni_sites[["geometry", "kita_source", "kita_name", "kita_tags"]], on="geometry", how="left"
)
print("Open points", review[["kita_source", "kita_name"]].to_string(index=False))
review[["kita_source", "kita_name"]].rename(
    columns={"kita_source": "osm_id", "kita_name": "name"}
).to_csv(root / "child_unresolved.csv", index=False)

from braunschweig.data.schools.kita_facilities import lsn_unit

data = Path(os.environ["OLD"]) / "eqasim-data/data/braunschweig/schools"
lsn = pd.read_csv(data / "nds_kitas_zgb.csv", dtype={"lsn_code": str}).set_index("lsn_code")
sup = pd.read_csv(data / "kita_site_supplements.csv", dtype={"lsn_code": str})


def unit(commune):
    code = lsn_unit(commune)
    return code if code in lsn.index else str(commune)[2:5]


b["unit"] = b.commune_id.map(unit)
sites["unit"] = sites.commune_id.map(unit)
totals = (
    sites.unit.value_counts()
    .add(sup.lsn_code.value_counts(), fill_value=0)
    .reindex(lsn.index)
    .astype(int)
)
assert totals.sum() == len(k)
dist, nearest = tree.query(np.c_[b.centroid.x, b.centroid.y])
far = b[(dist > 100) & b.bosserhof_class_clean.eq("kindergartens")].copy()
far["matched"] = far.index.isin(links.building)
far["fixed_list"] = far.unit.isin(sup.lsn_code)
far["below_register"] = far.unit.map(totals < lsn.einrichtungen)
far["distance_m"] = dist[far.index].round(1)
far["nearest"] = k.location_id.to_numpy()[nearest[far.index]]
print("distant", len(far), far.groupby(["matched", "fixed_list", "below_register"], dropna=False).size())
print(
    "Trollwald",
    far[far.source_building_id == "DENIAL6100001eLb"][
        ["unit", "distance_m", "nearest", "below_register"]
    ],
)
report = pd.DataFrame(
    {
        "targets": totals,
        "registered": lsn.einrichtungen.astype(int),
        "over100m": far.unit.value_counts(),
        "without_link": far[~far.matched].unit.value_counts(),
        "shared_sites": sites.loc[multi.site.unique()].unit.value_counts(),
        "median_sites": sites.loc[sites.weight_basis.str.contains("median")].unit.value_counts(),
    }
)
report = report.fillna(0).astype(int).sort_index()
report.to_csv(root / "child_coverage.csv", index_label="lsn")
print(report[report.over100m > 1].sort_values("over100m", ascending=False).head(8))
far[
    ["source_building_id", "unit", "distance_m", "nearest", "matched", "fixed_list", "below_register"]
].to_csv(root / "child_review_local.csv", index=False)

# Cross-check named campus boundaries with building-level operator and use.
# These are review signals. They do not change capacities or attendance.
raw = pd.read_pickle(root / "campus_multipolygons.p")
raw["osm_id_full"] = ("way/" + raw.osm_way_id).fillna("relation/" + raw.osm_id)
raw["operator"] = raw.other_tags.str.extract('"operator"=>"([^"]+)"', expand=False)
labels = points[["geometry", "campus"]].merge(
    uni_sites[["geometry", "kita_source", "kita_name"]], on="geometry", validate="1:1", how="left"
)
labels = labels.rename(columns={"kita_source": "osm_id_full", "kita_name": "name"})
labels = labels.merge(raw[["osm_id_full", "operator"]], on="osm_id_full", how="left", validate="1:1")
assert len(labels) == 179 and labels.osm_id_full.notna().all()
labels["operator_hint"] = np.select(
    [
        labels.operator.str.startswith(
            ("TU Braunschweig", "Technische Universität Braunschweig"), na=False
        ),
        labels.operator.str.startswith(("HBK", "Hochschule für Bildende Künste"), na=False),
        labels.operator.notna(),
    ],
    ["TU", "HBK", "other"],
    default="unknown",
)
labels["name_hint"] = np.select(
    [
        labels.name.str.contains(r"\bTU Braunschweig\b", na=False),
        labels.name.str.contains(r"\bHBK\b|Hochschule für Bildende Künste", na=False),
    ],
    ["TU", "HBK"],
    default="unknown",
)
labels["check_use"] = labels.name.str.contains(
    r"Mensa|Sporthalle|Lagergebäude|THÜNEN|Studierendenhaus", case=False, na=False
)


def classify(row):
    hints = {row.campus, row.operator_hint, row.name_hint} - {"unknown"}
    if row.operator_hint == "other" or row.check_use:
        return "check_use"
    return next(iter(hints)) if len(hints) == 1 else "review"


labels["candidate"] = labels.apply(classify, axis=1)
print(pd.crosstab(labels.campus, labels.operator_hint))
print(pd.crosstab(labels.campus, labels.candidate))
labels.drop(columns="geometry").to_csv(root / "child_campus_hints.csv", index=False)
print(
    labels[~labels.candidate.isin(["TU", "HBK"])][
        ["osm_id_full", "name", "campus", "operator_hint", "candidate"]
    ].to_string(index=False)
)
