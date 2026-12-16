"""Read-only checks of a 100 % run for issue #748: home-municipality shares, nurseries, shops, congestion.

Usage: python run_checks.py RUN_DIR BUILDINGS_GPKG   (RUN_DIR as made by scripts/isolated_run.py)
The check point of the congestion part is the Magni kiosk (BS Altewiek 7), link 545582 its arrival link.
"""
import glob
import pickle
import sys

import geopandas as gpd
import numpy as np
import pandas as pd

run, bld_path = sys.argv[1:3]
sys.path.insert(0, run + "/eqasim-bs")
O = run + "/eqasim-bs/eqasim-data/output_bs_100pct_allfeat_popsim/braunschweig_100pct_allfeat_popsim_"
C = run + "/cache/"


def stage(name):
    files = sorted(glob.glob(C + name + "__*.p"))
    print("stage file", [f.split("/")[-1] for f in files])
    with open(files[-1], "rb") as f:
        return pickle.load(f)


def step(name, fn):
    print("\n#### " + name, flush=True)
    try:
        fn()
    except Exception as e:  # a failed check is printed, the others still run
        print("FAILED", type(e).__name__, str(e)[:400])


act = gpd.read_file(O + "activities.gpkg")
act["purpose"] = act["purpose"].astype("category")


def leave_home():
    mun = stage("data.spatial.municipalities")
    print(list(mun.columns), len(mun))
    mun = mun[["commune_id", "geometry"]].to_crs(act.crs)
    homes = gpd.read_file(O + "homes.gpkg")
    h = gpd.sjoin(homes[["household_id", "geometry"]], mun, predicate="within")
    home = h.drop_duplicates("household_id").set_index("household_id")["commune_id"].astype(str)
    cov = pd.read_csv(run + "/eqasim-bs/eqasim-data/data/braunschweig/srv/srv2023_covered_municipalities.csv",
                      comment="#", dtype=str)
    print(list(cov.columns), len(cov), home.iloc[0])
    covered = set(cov[[c for c in cov.columns if "ags" in c.lower()][0]].str.zfill(8))
    # model ids are 12-digit ARS; AGS = Land+RB+Kreis (5) + Gemeinde (last 3)
    ags = home.where(home.str.len() != 12, home.str[:5] + home.str[-3:])
    a = act[act["purpose"].isin(["shop", "leisure", "other", "escort"])].copy()
    a = a[a["is_first"] == False]
    a["home"] = a["household_id"].map(ags)
    a = a[a["home"].isin(covered)]
    j = gpd.sjoin(a, mun, how="left", predicate="within")
    j = j[~j.index.duplicated()]
    d = j["commune_id"].astype(object).where(j["commune_id"].notna(), "outside").astype(str)
    j["dest"] = d.where(d.str.len() != 12, d.str[:5] + d.str[-3:])
    j["leave"] = j["dest"] != j["home"]
    print("municipalities matched", len(set(ags) & covered), "of", len(covered))
    print(j.groupby("purpose", observed=True)["leave"].agg(["size", "mean"]))


def kitas():
    fac = stage("braunschweig.data.schools.kita_facilities")
    fac = fac[0] if isinstance(fac, tuple) else fac
    print(list(fac.columns), len(fac))
    cap = [c for c in ("capacity", "places", "weight") if c in fac.columns][0]
    print("places total", fac[cap].sum())
    f = fac.to_crs(act.crs)
    near = act[act["purpose"].isin(["education", "escort"])]
    ages = pd.read_csv(O + "persons.csv", sep=";", usecols=["person_id", "age"]).set_index("person_id")["age"]
    key = lambda g: g.x.round(0).astype(int).astype(str) + "_" + g.y.round(0).astype(int).astype(str)
    f["k"] = key(f.geometry)
    near = near.assign(k=key(near.geometry), age=near["person_id"].map(ages))
    e = near[(near["purpose"] == "education") & (near["age"] <= 6)].groupby("k").size()
    s = near[near["purpose"] == "escort"].groupby("k").size()
    g = f.groupby("k").agg(cap=(cap, "sum"), n=(cap, "size"))
    g["kids"] = e.reindex(g.index).fillna(0)
    g["escorts"] = s.reindex(g.index).fillna(0)
    print("kids placed at kita points", int(g.kids.sum()), "of kids<=6 with education", int(e.sum()))
    print("sites with more kids than places", int((g.kids > g.cap).sum()), "kids above places",
          int((g.kids - g.cap).clip(lower=0).sum()))
    print("escorts at kita points", int(g.escorts.sum()), "of", int(s.sum()), "max", g.escorts.max())
    print(g.sort_values("escorts", ascending=False).head(8))
    d = np.hypot(f.geometry.x - 606986.8, f.geometry.y - 5778849.0)
    print("Kitas within 400 m of Kilindum point:")
    print(g.loc[f.loc[d < 400, "k"].unique()])
    mun = stage("data.spatial.municipalities").to_crs(act.crs)
    fm = gpd.sjoin(f, mun[["commune_id", "geometry"]].rename(columns={"commune_id": "mun_id"}), predicate="within")
    for ars, nm in (("157005", "Hohenhameln"), ("158039", "Schladen-Werla")):
        q = fm[fm["mun_id"].astype(str).str.contains(ars[:3]) & fm["mun_id"].astype(str).str.endswith(ars[-3:])]
        kk = g.loc[q["k"].unique()]
        print(nm, "sites", len(q), "places", q[cap].sum(), "kids", int(kk.kids.sum()), "escorts", int(kk.escorts.sum()))


def top_shops():
    b = gpd.read_file(bld_path)[["building_id", "zone_no", "name", "label_en", "assigned_Retail_Daily",
                                 "assigned_Retail_Non_Daily", "geometry"]]
    z = b[b["zone_no"] == 310103903]
    print("Altewiek 7 retail weights", z[["assigned_Retail_Daily", "assigned_Retail_Non_Daily"]].sum().to_dict())
    s = act[act["purpose"] == "shop"].to_crs(b.crs)
    j = gpd.sjoin(s, b, predicate="within")
    j = j[~j.index.duplicated()]
    n = j.groupby("building_id").size().rename("arrivals").reset_index().merge(b.drop(columns="geometry"))
    n = n.sort_values("arrivals", ascending=False)
    print(n.head(15).to_string())
    print("share of shop arrivals in the top 10 / 50 / 100 buildings", [round(n.arrivals.head(k).sum() / n.arrivals.sum(), 4) for k in (10, 50, 100)])


def congestion():
    import os
    root = glob.glob(C + "matsim.simulation.run__*.cache")[-1] + "/simulation_output/ITERS/"
    c = gpd.GeoSeries(gpd.points_from_xy([10.531592], [52.261941]), crs=4326).to_crs(25832).iloc[0]
    for it in ("0", "1"):
        h = pd.read_csv(root + "it.%s/%s.legHistogram.txt" % (it, it), sep="\t")
        cols = [x for x in h.columns if x.endswith("_car")]
        dep, arr = h["departures_car"].sum(), h["arrivals_car"].sum()
        print("it", it, "car departures", dep, "arrivals", arr, "unfinished", dep - arr, "stuck all", h["stuck_all"].sum(),
              "en-route min per departure", round(h["en-route_car"].sum() * 5 / dep, 2))
        p = root + "it.%s/%s.legs.csv.gz" % (it, it)
        if not os.path.exists(p):
            print("no legs file for iteration", it)
            continue
        out = []
        for ch in pd.read_csv(p, sep=";", chunksize=1_000_000, dtype={"end_link": str, "start_link": str},
                              usecols=["mode", "trav_time", "distance", "end_link", "end_x", "end_y"]):
            ch = ch[ch["mode"] == "car"]
            t = pd.to_timedelta(ch["trav_time"]).dt.total_seconds()
            out.append(pd.DataFrame(dict(t=t, d=ch["distance"], link=ch["end_link"],
                                         r=np.hypot(ch["end_x"] - c.x, ch["end_y"] - c.y))))
        L = pd.concat(out)
        for nm, q in (("all", L), ("ending within 400 m of Magnitor", L[L.r < 400]), ("ending on link 545582", L[L.link == "545582"])):
            print(" ", nm, "n", len(q), "mean min", round(q.t.mean() / 60, 1), "median", round(q.t.median() / 60, 1),
                  "p90", round(q.t.quantile(.9) / 60, 1) if len(q) else None, "mean km", round(q.d.mean() / 1000, 2),
                  "km/h", round(q.d.sum() / q.t.sum() * 3.6, 1) if len(q) else None)


for nm, fn in (("share leaving home municipality", leave_home), ("kitas", kitas), ("top shops", top_shops), ("congestion", congestion)):
    step(nm, fn)
