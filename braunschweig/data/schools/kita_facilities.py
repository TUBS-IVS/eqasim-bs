"""Build Kita (kindergarten) destination points for the education gravity model.

Each LSN Einheits-/Samtgemeinde's Plaetze (LSN K2300112) are distributed across the
unit's OSM kindergarten POIs (plus the researched establishments of
``kita_site_supplements.csv``, see ``build_kita_facilities``) by the chosen weight
column (default: footprint area; with education_building_distribution=True: building
potential from the building-potentials stage). A POI's LSN unit is derived from its 12-digit ARS commune_id;
the kreisfreie Staedte fall back to the 3-digit Kreis code. Output:
GeoDataFrame[location_id, capacity, geometry] in EPSG:25832.
"""
from __future__ import annotations

import hashlib
import os

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data import building_potential_attach as _building_potential_attach
from braunschweig.data.building_potential_attach import (
    log_unit_basis, pick_unit_weights,
)

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136). ``execute`` imports
# ``attach_potential`` from the same module inside the function.
_HELPER_MODULES = (_building_potential_attach,)
_DEFERRED_HELPER_MODULE_NAMES = ()

CRS_METRIC = "EPSG:25832"

SUPPLEMENTS_DEFAULT_PATH = "braunschweig/schools/kita_site_supplements.csv"

# Share of skipped units above which the rate line is prefixed WARNING.
FALLBACK_WARN_FRACTION = 0.05


def lsn_unit(commune_id):
    """LSN Einheits-/Samtgemeinde code from a 12-digit ARS: Kreis(3)+Verband(last 3)."""
    s = str(commune_id)
    return s[2:5] + s[6:9]


SUPPLEMENT_COLUMNS = ("lsn_code", "establishment", "x_25832", "y_25832", "places")

# ASSUMPTION (owner ruling of #748, Task 6b): an OSM kindergarten site of the same LSN
# unit within this distance of a supplement establishment is that establishment mapped
# in OSM; no name match is required because OSM names are outdated or missing. Not a
# sourced value.
SUPPLEMENT_ABSORB_DISTANCE_METERS = 100.0


def _check_supplements(supplements, df_kitas, plaetze):
    """Fail early on a malformed supplement table; return it with float coordinates.

    The rows of a unit are its COMPLETE establishment list, so their number must equal
    the register's ``einrichtungen`` of the unit.
    """
    missing = [c for c in SUPPLEMENT_COLUMNS if c not in supplements.columns]
    if missing:
        raise ValueError("kita site supplements lack the columns %s" % ", ".join(missing))
    sup = supplements.copy()
    sup["lsn_code"] = sup["lsn_code"].astype(str)
    unknown = sorted(set(sup["lsn_code"]) - set(plaetze))
    if unknown:
        raise ValueError("kita site supplements name LSN units absent from the register: %s"
                         % ", ".join(unknown))
    for col in ("x_25832", "y_25832"):
        sup[col] = sup[col].astype(float)
        if not np.isfinite(sup[col].to_numpy()).all():
            raise ValueError("kita site supplements: column %s holds a missing or "
                             "non-finite coordinate" % col)
    sup["places"] = sup["places"].astype(float)
    if (sup["places"] < 0).any():
        raise ValueError("kita site supplements: negative places")
    if "einrichtungen" not in df_kitas.columns:
        raise ValueError("the LSN Kita table lacks the column einrichtungen, needed to check "
                         "the supplement rows against the register")
    register_count = dict(zip(df_kitas["lsn_code"].astype(str), df_kitas["einrichtungen"]))
    for unit, rows in sup.groupby("lsn_code"):
        if len(rows) != register_count[unit]:
            raise ValueError(
                "kita site supplements of unit %s list %d establishments but the register "
                "counts %s: the supplement list of a unit must be complete (fix "
                "kita_site_supplements.csv)" % (unit, len(rows), register_count[unit]))
    return sup


def build_kita_facilities(df_kitas, df_osm_kg, weight_column="weight",
                         area_weight_column=None, supplements=None,
                         absorb_distance_meters=SUPPLEMENT_ABSORB_DISTANCE_METERS):
    """Distribute each LSN unit's Plaetze across its OSM kindergarten POIs.

    Parameters
    ----------
    df_kitas:
        LSN Kita table with columns lsn_code (str) and plaetze (float).
    df_osm_kg:
        OSM kindergarten POIs GeoDataFrame; must contain commune_id, geometry,
        and the column named by weight_column.
    weight_column:
        Column in df_osm_kg to use as the distribution weight. Default "weight"
        (footprint area) reproduces the legacy behaviour byte-identically.
        Pass "potential" to distribute by building potential instead.
    area_weight_column:
        Only with a potential ``weight_column`` (NaN where a POI matched no
        building): same-unit rule, see ``pick_unit_weights``. A unit uses the
        potentials only if every POI has one > 0, else the area x floors
        weights of ALL its POIs. The per-builder unit counts are logged.
        None (default): ``weight_column`` is used for every unit as is.
    supplements:
        Establishments researched per LSN unit (columns ``SUPPLEMENT_COLUMNS``;
        coordinates EPSG:25832; ``places`` empty where only the unit total is known).
        None (default) or an empty frame: the unit totals are distributed over the
        OSM POIs only, as before. Per unit with supplement rows:

        0. The rows are the unit's COMPLETE establishment list: their number must
           equal the register's ``einrichtungen`` of the unit, else ``ValueError``.
        1. A row with ``places`` gets exactly that capacity.
        2. An OSM POI of the unit within ``absorb_distance_meters`` of a row is the
           same establishment and is absorbed (ASSUMPTION, no name match). Every
           other OSM POI of the unit gets no capacity (a duplicate farther away, an
           outdated feature or childminding); they are counted and logged.
        3. rest = register places of the unit minus the published places;
           rest < 0 raises.
        4. rest goes equally over the rows without places (ASSUMPTION: only the unit
           total is known for them); if every row has places, proportionally over
           them (ASSUMPTION: the gap between the register and the published places
           is spread by size). The OSM weights play no part in a supplemented unit.

    A unit with register places and no site at all (no OSM POI, no supplement row)
    raises ``ValueError``: its children would be silently sent to other units.
    """
    osm = df_osm_kg.to_crs(CRS_METRIC).copy()
    osm["lsn6"] = osm["commune_id"].map(lsn_unit)
    osm["kreis3"] = osm["commune_id"].astype(str).str[2:5]

    plaetze = dict(zip(df_kitas["lsn_code"].astype(str), df_kitas["plaetze"]))

    def unit_key(row):
        return row["lsn6"] if row["lsn6"] in plaetze else row["kreis3"]
    osm["unit"] = osm.apply(unit_key, axis=1) if len(osm) else pd.Series([], dtype=str)

    if supplements is None or len(supplements) == 0:
        sup_by_unit = {}
    else:
        sup_all = _check_supplements(supplements, df_kitas, plaetze)
        sup_by_unit = {u: g.reset_index(drop=True) for u, g in sup_all.groupby("lsn_code")}

    osm_by_unit = {u: g for u, g in osm.groupby("unit")} if len(osm) else {}

    rows_id, rows_cap, rows_geom = [], [], []
    n_potential_units = n_area_units = 0
    n_units = n_zero_weight = 0
    n_osm_units = 0
    n_absorbed = 0
    sup_places_placed = 0.0
    n_dropped_osm = 0
    route_counts = {"equal over rows without places": 0,
                    "proportional over rows with places": 0, "nothing left": 0}
    no_site_units = []
    for unit in sorted(set(osm_by_unit) | set(sup_by_unit)):
        if unit not in plaetze:
            continue
        sub = osm_by_unit.get(unit)
        sup = sup_by_unit.get(unit)
        if sub is not None:
            n_osm_units += 1
            n_units += 1
        if sup is None:
            weights, used_potential = _unit_weights(
                sub, weight_column, area_weight_column)
            total = weights.sum()
            if total <= 0:
                # Zero-weight unit: its Plaetze are not placed (counted, see print below).
                n_zero_weight += 1
                continue
            if area_weight_column is not None:
                n_potential_units += int(used_potential)
                n_area_units += int(not used_potential)
            for w, geom in zip(weights, sub["geometry"]):
                rows_id.append("kita_%d" % len(rows_id))
                rows_cap.append(float(plaetze[unit]) * float(w) / total)
                rows_geom.append(geom)
            continue

        # --- unit with researched establishments -------------------------------
        sup_points = gpd.GeoSeries(gpd.points_from_xy(sup["x_25832"], sup["y_25832"]),
                                   crs=CRS_METRIC)
        if sub is not None and len(sub):
            near = np.array([
                bool((sup_points.distance(geom) <= absorb_distance_meters).any())
                for geom in sub["geometry"]])
            n_absorbed += int(near.sum())
            n_dropped_osm += int((~near).sum())
        published = float(sup["places"].fillna(0.0).sum())
        rest = float(plaetze[unit]) - published
        if rest < -1e-6:
            raise ValueError(
                "kita site supplements of unit %s publish %.0f places but the register "
                "has %.0f: check kita_site_supplements.csv" % (unit, published, plaetze[unit]))
        rest = max(rest, 0.0)
        sup_cap = sup["places"].to_numpy(float).copy()
        no_places = np.isnan(sup_cap)
        sup_cap[no_places] = 0.0
        if no_places.any() and rest <= 1e-9:
            raise ValueError(
                "kita site supplements of unit %s: %d establishment(s) without published places "
                "but the register leaves no places beyond the published ones" % (
                    unit, int(no_places.sum())))
        if rest > 1e-9 and not no_places.any() and sup_cap.sum() <= 0:
            raise ValueError("kita site supplements of unit %s: every establishment publishes "
                             "0 places, the rest cannot be split proportionally" % unit)
        if rest <= 1e-9:
            route_counts["nothing left"] += 1
        elif no_places.any():
            sup_cap[no_places] = rest / no_places.sum()
            route_counts["equal over rows without places"] += 1
        else:
            sup_cap = sup_cap + rest * sup_cap / sup_cap.sum()
            route_counts["proportional over rows with places"] += 1
        sup_places_placed += float(sup_cap.sum())
        for cap, geom in zip(sup_cap, sup_points):
            rows_id.append("kita_%d" % len(rows_id))
            rows_cap.append(float(cap))
            rows_geom.append(geom)

    # A unit with places but no site would lose its children silently: raise.
    covered = set(osm_by_unit) | set(sup_by_unit)
    no_site_units = [(u, p) for u, p in plaetze.items() if u not in covered and p > 0]
    if no_site_units:
        raise ValueError(
            "LSN kita unit(s) with places but no site (no OSM kindergarten POI, no row in "
            "kita_site_supplements.csv): %s" % ", ".join(
                "%s (%.0f places)" % (u, p) for u, p in no_site_units))

    if area_weight_column is not None:
        log_unit_basis("kita", n_potential_units, n_area_units)
    skipped_fraction = n_zero_weight / n_units if n_units else 0.0
    print("[kita_facilities] %sunits with OSM POIs: placed %d/%d (%.1f%%), zero-weight "
          "units skipped (Plaetze not placed) %d (%.1f%%)" % (
              "WARNING " if skipped_fraction > FALLBACK_WARN_FRACTION else "",
              n_units - n_zero_weight, n_units,
              100.0 * (1.0 - skipped_fraction) if n_units else 0.0,
              n_zero_weight, 100.0 * skipped_fraction))
    print("[kita] units with OSM sites %d/%d, supplemented %d (%.0f places)"
          % (n_osm_units, len(plaetze), len(sup_by_unit), sup_places_placed))
    if sup_by_unit:
        print("[kita] supplements: OSM sites absorbed into an establishment (within %.0f m) %d; "
              "dropped %d unmatched OSM sites in supplemented units; rest of the unit total "
              "(register minus published places) placed: %s"
              % (absorb_distance_meters, n_absorbed, n_dropped_osm,
                 ", ".join("%s %d" % (k, v) for k, v in route_counts.items())))

    gdf = gpd.GeoDataFrame({"location_id": rows_id, "capacity": rows_cap},
                           geometry=rows_geom, crs=CRS_METRIC)
    return gdf[["location_id", "capacity", "geometry"]]


def _unit_weights(sub, weight_column, area_weight_column):
    """Weights of one unit's OSM POIs and whether they are potentials (see pick_unit_weights)."""
    if sub is None or len(sub) == 0:
        return np.zeros(0), False
    if area_weight_column is None:
        return sub[weight_column].to_numpy(float), False
    return pick_unit_weights(sub, weight_column, area_weight_column)


def configure(context):
    context.config("data_path")
    context.config("nds_kitas_path", "braunschweig/schools/nds_kitas_zgb.csv")
    # Researched establishments of the units whose OSM sites are missing or too few
    # (ADR-0229, "Kindergarten units without any site"); the file is committed.
    context.config("kita_site_supplements_path", SUPPLEMENTS_DEFAULT_PATH)
    context.stage("eqasim_common.locations.education")
    enabled = context.config("education_building_distribution", True)
    if enabled:
        context.stage("braunschweig.data.building_potentials")


def execute(context):
    path = os.path.join(context.config("data_path"), context.config("nds_kitas_path"))
    df_k = pd.read_csv(path, dtype={"lsn_code": str})
    df_osm = context.stage("eqasim_common.locations.education")
    df_osm = df_osm[df_osm["education_type"] == "kindergarten"].copy()

    enabled = context.config("education_building_distribution")
    weight_column = "weight"
    area_weight_column = None
    if enabled:
        from braunschweig.data.building_potential_attach import attach_potential
        df_b = context.stage("braunschweig.data.building_potentials")
        # Unmatched POIs stay NaN (not the m2 x floors weight): the builder then
        # applies the same-unit rule so a unit never mixes places and m2 x floors.
        vals, _p, _f = attach_potential(
            df_osm, df_b, "potential_kindergarten",
            fallback=np.full(len(df_osm), np.nan), label="kita")
        df_osm = df_osm.copy()
        df_osm["potential"] = vals
        weight_column = "potential"
        area_weight_column = "weight"

    supplements = pd.read_csv(
        os.path.join(context.config("data_path"), context.config("kita_site_supplements_path")),
        dtype={"lsn_code": str})
    gdf = build_kita_facilities(df_k, df_osm, weight_column=weight_column,
                                area_weight_column=area_weight_column,
                                supplements=supplements)
    placed = float(gdf["capacity"].sum())
    expected = float(df_k["plaetze"].sum())

    print("[braunschweig.data.schools.kita_facilities] %d kita points; "
          "capacity sum %.0f of %.0f (%.1f%%)"
          % (len(gdf), placed, expected, 100.0 * placed / expected))
    return gdf


def validate(context):
    path = os.path.join(context.config("data_path"), context.config("nds_kitas_path"))
    if not os.path.exists(path):
        raise RuntimeError("nds_kitas_zgb.csv missing: run scripts/extract_nds_kitas.py")
    supplements_path = os.path.join(context.config("data_path"),
                                    context.config("kita_site_supplements_path"))
    if not os.path.exists(supplements_path):
        raise RuntimeError(
            "kita_site_supplements.csv missing at %s: it is committed with the checkout "
            "(eqasim-data/data/braunschweig/schools/); restore it with git checkout or set "
            "kita_site_supplements_path" % supplements_path)
    with open(supplements_path, "rb") as handle:
        supplements_sha256 = hashlib.sha256(handle.read()).hexdigest()
    return {
        "nds_kitas_csv_size": os.path.getsize(path),
        # a hand-edited table: a same-size edit (one digit) must still change the token
        "kita_site_supplements_csv_sha256": supplements_sha256,
        "helpers": synpp_tokens.source_token(
            _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
            stage_label=__name__ + ".validate()"),
    }
