"""Destination concentration checks for the joint run of issue #748 .

Reads a run's synthesis output activities (GeoPackage, points) and a building release
(workplace_potentials.gpkg, polygons), joins each non-home activity to the building polygon
that contains it, and writes:
  - purpose_counts.csv           activities per purpose
  - sites.csv                    arrivals per named check building, per purpose
  - zone_top_share.csv           per zone and purpose: arrivals, top building, its share
  - top_share_summary.csv        per purpose: zones with >=500 arrivals, median/p90/max top share,
                                 zones where one building takes >=80 %
  - escort_coords_wb_linden20.csv escort arrivals in zone 315803720 by coordinate (top 10)
Usage: python dest_checks.py ACTIVITIES_GPKG BUILDINGS_GPKG OUT_DIR
"""
import os
import sys

import geopandas as gpd
import numpy as np
import pandas as pd

SITES = {
    "DENIAL0100005yh8": "Magni-Kiosk Am Magnitor 7a (BS Altewiek 7)",
    "DENIAL0100006C9l": "Berliner Strasse 53",
    "DENIAL0100003RLu": "Dieselstrasse 13",
    "DENIAL0100004xHe": "Goerlitzstrasse 8",
    "DENIAL0100005xPU": "Wilhelmstrasse 97",
}
ZONES = {310103903: "BS Altewiek 7", 315803720: "WB Linden 20"}


def main(act_path, bld_path, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    act = gpd.read_file(act_path, columns=["person_id", "activity_index", "purpose"])
    print("activities", len(act), flush=True)
    act["purpose"].value_counts().rename_axis("purpose").reset_index(name="n").to_csv(
        os.path.join(out_dir, "purpose_counts.csv"), index=False)
    act = act[act["purpose"] != "home"].copy()
    bld = gpd.read_file(bld_path)[["building_id", "zone_no", "name", "geometry"]]
    act = act.set_crs(bld.crs, allow_override=True) if act.crs is None else act.to_crs(bld.crs)
    j = gpd.sjoin(act, bld, how="left", predicate="within")
    j = j[~j.index.duplicated(keep="first")]
    matched = j["building_id"].notna()
    print("non-home activities", len(j), "inside a business building", int(matched.sum()), flush=True)
    pd.crosstab(j["purpose"], matched).to_csv(os.path.join(out_dir, "purpose_building_match.csv"))
    # named sites
    s = j[j["building_id"].isin(SITES)].groupby(["building_id", "purpose"]).size().reset_index(name="arrivals")
    s["site"] = s["building_id"].map(SITES)
    s.to_csv(os.path.join(out_dir, "sites.csv"), index=False)
    # zone x purpose concentration (building-matched arrivals only)
    m = j[matched]
    zc = m.groupby(["zone_no", "purpose", "building_id"]).size().reset_index(name="n")
    tot = zc.groupby(["zone_no", "purpose"])["n"].sum().rename("zone_arrivals")
    top = zc.sort_values("n", ascending=False).drop_duplicates(["zone_no", "purpose"]).set_index(["zone_no", "purpose"])
    zt = top.join(tot).reset_index()
    zt["top_share"] = zt["n"] / zt["zone_arrivals"]
    zt = zt.rename(columns={"building_id": "top_building", "n": "top_arrivals"})
    zt.to_csv(os.path.join(out_dir, "zone_top_share.csv"), index=False)
    rows = []
    for p, g in zt.groupby("purpose"):
        g5 = g[g["zone_arrivals"] >= 500]
        rows.append(dict(purpose=p, zones=len(g), zones_ge500=len(g5),
                         median_top_share=g5["top_share"].median(), p90_top_share=g5["top_share"].quantile(0.9),
                         max_top_share=g5["top_share"].max(), zones_ge500_top_ge80=int((g5["top_share"] >= 0.8).sum()),
                         arrivals_weighted_top_share=(g5["top_arrivals"].sum() / g5["zone_arrivals"].sum()) if len(g5) else np.nan))
    pd.DataFrame(rows).to_csv(os.path.join(out_dir, "top_share_summary.csv"), index=False)
    zt[zt["zone_no"].isin(ZONES)].assign(zone=lambda d: d["zone_no"].map(ZONES)).to_csv(
        os.path.join(out_dir, "check_zones.csv"), index=False)
    # escort in WB Linden 20 by coordinate (all activities, building match or not), via zone of building
    e = j[(j["purpose"] == "escort") & (j["zone_no"] == 315803720)]
    xy = e.geometry.apply(lambda g: f"{g.x:.1f},{g.y:.1f}")
    xy.value_counts().head(10).rename_axis("xy").reset_index(name="arrivals").to_csv(
        os.path.join(out_dir, "escort_coords_wb_linden20.csv"), index=False)
    # escort arrivals within 150 m of the Kilindum point of the 5 Dec findings (606986.8, 5778849.0)
    ea = j[j["purpose"] == "escort"]
    d = np.hypot(ea.geometry.x - 606986.8, ea.geometry.y - 5778849.0)
    exy = ea[d <= 150].geometry.apply(lambda g: f"{g.x:.1f},{g.y:.1f}").value_counts()
    exy.rename_axis("xy").reset_index(name="arrivals").to_csv(os.path.join(out_dir, "escort_near_kilindum.csv"), index=False)
    print("done", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
