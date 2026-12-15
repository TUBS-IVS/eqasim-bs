"""Build Kita (kindergarten) destination points for the education gravity model.

Each LSN Einheits-/Samtgemeinde's Plaetze (LSN K2300112) are distributed across the
unit's OSM kindergarten POIs (plus the researched establishments of
``kita_site_supplements.csv``, see ``build_kita_facilities``) by the chosen weight
column (default: footprint area; with education_building_distribution=True: building
potential from the building-potentials stage). A POI's LSN unit is derived from its 12-digit ARS commune_id;
the kreisfreie Staedte fall back to the 3-digit Kreis code. Output:
GeoDataFrame[location_id, capacity, geometry] in EPSG:25832. With kita_service_areas,
register_capacity preserves LSN totals and capacity is the under-six attraction.
Only the latter enters day, membership and escort draws (ADR-0259).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.schools import places as _places
from braunschweig.data import building_potential_attach as _building_potential_attach
from braunschweig.data.building_potential_attach import (
    log_unit_basis, pick_unit_weights,
)

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136). ``execute`` imports
# ``attach_potential`` from the same module inside the function.
_HELPER_MODULES = (_building_potential_attach, _places)
_DEFERRED_HELPER_MODULE_NAMES = ()

CRS_METRIC = "EPSG:25832"

SUPPLEMENTS_DEFAULT_PATH = "braunschweig/schools/kita_site_supplements.csv"

# Share above which a rate line is prefixed WARNING: the zero-weight units skipped, and the
# OSM sites of supplemented units that are dropped because no establishment lies near them.
FALLBACK_WARN_FRACTION = 0.05


def lsn_unit(commune_id):
    """LSN Einheits-/Samtgemeinde code from a 12-digit ARS: Kreis(3)+Verband(last 3)."""
    s = str(commune_id)
    return s[2:5] + s[6:9]


SUPPLEMENT_COLUMNS = ("lsn_code", "establishment", "x_25832", "y_25832", "places")

# Distance (metres, EPSG:25832) below which an OSM kindergarten site of a supplemented unit
# is counted as "absorbed" into a supplement establishment rather than "dropped" in the log.
# Both kinds get no capacity, so the output does not depend on it (ADR-0229 decision 10).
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


def _check_supplements_inside_units(sup, municipalities, unit_of_commune):
    """Raise when a supplement point lies outside the municipality polygons of its LSN unit.

    ``municipalities``: ``data.spatial.municipalities`` (12-digit ARS ``commune_id``, polygons);
    ``unit_of_commune`` maps a commune id to its LSN unit as the OSM POIs are mapped. This is the
    strongest location check available to the stage: the polygons are its own upstream input.
    """
    communes = municipalities.to_crs(CRS_METRIC).copy()
    communes["unit"] = communes["commune_id"].astype(str).map(unit_of_commune)
    points = gpd.GeoSeries(gpd.points_from_xy(sup["x_25832"], sup["y_25832"]), crs=CRS_METRIC)
    outside = []
    for position, (unit, point) in enumerate(zip(sup["lsn_code"], points)):
        unit_polygons = communes.loc[communes["unit"] == unit, "geometry"]
        if not unit_polygons.covers(point).any():
            outside.append("%s (unit %s)" % (sup["establishment"].iloc[position], unit))
    if outside:
        raise ValueError(
            "kita site supplements: the coordinate lies outside the municipalities of its LSN unit "
            "for %s; fix x_25832/y_25832 in kita_site_supplements.csv" % ", ".join(outside))


# Verified services in the archived extract (see provider_checks.md, #709).
# Keys refer to OSM features, never to sequential facility IDs.
_REVIEWED = {
    "way/27130233": "nursery",     # Zwerge
    "way/32236340": "nursery",     # Spatzennest
    "way/98900905": "school_age",  # Hort Sonnenblume
    "way/885109134": "other",      # Wolfshagen residential youth services
    "way/1490150445": "mixed",     # Sonnenschein also has kindergarten groups
    "way/24455581": "mixed",       # Zwergenbutze
    "way/49165225": "mixed",       # Kinder-Werk
}


_REVIEWED_SUPPLEMENTS = {
    "Kita Inselweg Schladen": ("preschool", 25 / 45),  # 20 school-age places
    "Hort Oker-Kids Schladen": ("school_age", 0.0),
}


def check_reviewed_sources(sources):
    """Fail if a refreshed full catalogue no longer includes a reviewed service."""
    expected = set(_REVIEWED) | {f"supplement/158039/{name}" for name in _REVIEWED_SUPPLEMENTS}
    missing = expected.difference(sources)
    if missing:
        raise ValueError(f"Unmatched reviewed childcare services: {sorted(missing)}")


def _age_tag(value, *, minimum=False):
    """Completed years. Sub-year minimums cannot be resolved within age zero."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if minimum and re.fullmatch(r"[0-9]+\s*\+", text):
        return int(text[:-1])
    match = re.fullmatch(r"([0-9]+)(?:\s+(years?|jahre?))?", text)
    if match:
        return int(match[1])
    if re.fullmatch(r"[0-9]+\s+(weeks?|months?)", text):
        number, unit = text.split()
        return int(number) // (52 if unit.startswith("week") else 12)
    # Free text supplies no bound. Keep stronger evidence or count the unknown service.
    return None


def service_profiles(sites):
    """Inclusive ages for the under-six model. Keep unverified age ranges visible."""
    rows = []
    for row in sites.itertuples():
        source = row.kita_source
        name = row.kita_name if isinstance(row.kita_name, str) else ""
        # pyrosm returns a dict for some nodes and JSON text for ways.
        tags = row.kita_tags
        if not isinstance(tags, dict):
            tags = json.loads(tags) if pd.notna(tags) else {}
        minimum, maximum = tags.get("min_age"), tags.get("max_age")
        lo, hi = _age_tag(minimum, minimum=True), _age_tag(maximum)
        unreadable = (minimum is not None and lo is None) or (maximum is not None and hi is None)
        basis = "provider"
        service = _REVIEWED.get(source)
        fraction = 1.0
        if source == "supplement":
            basis = "supplement"
            if name in _REVIEWED_SUPPLEMENTS:
                service, fraction = _REVIEWED_SUPPLEMENTS[name]
            elif "Krippe" in str(getattr(row, "places_basis", "")) and any(
                    term in row.places_basis for term in ("Kindergarten", "Regelgruppe", "age-mixed")):
                service = "mixed"
        if service is None and (lo is not None or hi is not None):
            basis = "osm_age"
            if lo is not None and hi is not None and lo > hi:
                raise ValueError(f"Contradictory childcare ages at {source}")
            if lo is not None and lo >= 6:
                service = "school_age"
            elif lo is not None and lo >= 3:
                service = "preschool"
            elif hi is not None and hi <= 3:
                # ASSUMPTION: max_age=3 for a nursery denotes transition at age three.
                service = "nursery"
            elif lo is not None and hi is not None:
                service = "mixed"
            else:
                service = "partial"
        if service is None:
            # Restrict only explicit standalone service names. "Krippe" or
            # "Kindergarten" in a name is insufficient to exclude mixed ages.
            basis = "service_name"
            if re.match(r"^(Hort\b|Schulkindbetreuung\b|Schulkindergarten$)", name, re.I):
                service = "school_age"
            elif re.search(r"\b(Wohngruppe|Kinder- und Jugendzentrum)\b", name, re.I):
                service = "other"
            else:
                service, basis = "unknown", "unverified"
        low = lo if basis == "osm_age" and lo is not None else 0
        high = min(hi, 5) if basis == "osm_age" and hi is not None else 5
        if service in ("other", "school_age"):
            low, high, fraction = 6, 5, 0.0
        elif service == "nursery":
            high = min(high, 2)
        elif service == "preschool":
            low = max(low, 3)
        rows.append((service, basis, low, high, fraction, unreadable))
    return pd.DataFrame(rows, columns=["service", "service_basis", "min_age", "max_age", "care_share",
                                       "unreadable_age_tag"])


def premises_weights(sites, buildings):
    """Split each positive childcare potential once among the premises that cover it.

    A point must intersect its building. For areas require at least half the
    footprint, so touching the neighbour's wall is insufficient. A missing
    building gets an observed median in the same units, never the parcel area.
    """
    if sites.crs.to_epsg() != 25832 or buildings.crs != sites.crs:
        raise ValueError("Childcare building matching requires EPSG:25832")
    potential = buildings.potential_kindergarten
    if not np.isfinite(potential).all() or (potential < 0).any():
        raise ValueError("Invalid childcare building potential")
    b = buildings.loc[potential > 0, ["potential_kindergarten", "geometry"]].reset_index(drop=True)
    shapes = gpd.GeoSeries.from_wkb(sites.kita_shape.to_numpy(), crs=sites.crs)
    if shapes.isna().any() or shapes.is_empty.any() or not shapes.is_valid.all():
        raise ValueError("Invalid childcare premises geometry")
    matches = gpd.sjoin(gpd.GeoDataFrame(geometry=shapes), b, predicate="intersects")
    pairs = []
    for i, j in zip(matches.index, matches.index_right):
        shape, building = shapes.iloc[i], b.geometry.iloc[j]
        if shape.geom_type == "Point" or shape.intersection(building).area >= 0.5 * building.area:
            pairs.append((i, j))
    weights = np.zeros(len(sites))
    basis = np.full(len(sites), "building", dtype=object)
    if pairs:
        i, j = np.asarray(pairs).T
        count = np.bincount(j)[j]
        np.add.at(weights, i, b.potential_kindergarten.to_numpy()[j] / count)
        basis[i[count > 1]] = "shared"
    if not (weights > 0).any():
        raise ValueError("No childcare premises matched a positive building potential")
    observed = pd.Series(weights).where(weights > 0)
    local = observed.groupby(sites.unit.to_numpy()).transform("median")
    basis[observed.isna()] = "unit_median"
    basis[observed.isna() & local.isna()] = "region_median"
    return observed.fillna(local).fillna(observed.median()).to_numpy(), basis



def build_kita_facilities(df_kitas, df_osm_kg, weight_column="weight",
                         area_weight_column=None, supplements=None,
                         absorb_distance_meters=SUPPLEMENT_ABSORB_DISTANCE_METERS,
                         municipalities=None, *, service_areas=False, buildings=None, evidence=None,
                         group_sizes=None, require_reviewed=False):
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
        OSM POIs only. A unit with supplement rows places its register total on those
        rows only, by the rules of ADR-0229 decision 10; its OSM POIs get no capacity
        (``absorb_distance_meters`` only sorts them into the absorbed and dropped log
        counts).
    municipalities:
        ``data.spatial.municipalities`` (commune_id, polygons). When given, every
        supplement point must lie inside a municipality of its unit, else
        ``ValueError``. None: no location check (the unit tests).

    service_areas:
        Add age and service profiles to every site, including supplements.
        When buildings are supplied, use their childcare potentials instead of
        parcel area for the non-supplemented units.

    A unit with register places and no site at all (no OSM POI, no supplement row)
    raises ``ValueError`` (ADR-0229 decision 11), with or without supplements.
    """
    osm = df_osm_kg.to_crs(CRS_METRIC).copy()
    osm["lsn6"] = osm["commune_id"].map(lsn_unit)
    osm["kreis3"] = osm["commune_id"].astype(str).str[2:5]

    plaetze = dict(zip(df_kitas["lsn_code"].astype(str), df_kitas["plaetze"]))

    def unit_of_commune(commune_id):
        lsn6 = lsn_unit(commune_id)
        return lsn6 if lsn6 in plaetze else str(commune_id)[2:5]

    def unit_key(row):
        return row["lsn6"] if row["lsn6"] in plaetze else row["kreis3"]
    osm["unit"] = osm.apply(unit_key, axis=1) if len(osm) else pd.Series([], dtype=str)

    if supplements is None or len(supplements) == 0:
        sup_by_unit = {}
    else:
        sup_all = _check_supplements(supplements, df_kitas, plaetze)
        if municipalities is not None:
            _check_supplements_inside_units(sup_all, municipalities, unit_of_commune)
        sup_by_unit = {u: g.reset_index(drop=True) for u, g in sup_all.groupby("lsn_code")}

    profiles = []
    sources = []
    if service_areas:
        osm["weight_basis"] = "legacy_area"
        use = osm.unit.isin(plaetze) & ~osm.unit.isin(sup_by_unit)
        if buildings is not None and use.any():
            weights, basis = premises_weights(osm.loc[use], buildings)
            osm.loc[use, "weight"] = weights
            osm.loc[use, "weight_basis"] = basis
            weight_column, area_weight_column = "weight", None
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
        if sup is None:
            # a unit placed by its OSM POI weights (the supplemented units are counted apart)
            n_units += 1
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
            if service_areas:
                profiles.append(service_profiles(sub).assign(weight_basis=sub.weight_basis.to_numpy()))
                sources.extend((unit, key) for key in sub.kita_source)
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
        if service_areas:
            data = sup.assign(kita_name=sup.establishment, kita_source="supplement", kita_tags=None)
            profiles.append(service_profiles(data).assign(weight_basis="supplement"))
            sources.extend((unit, f"supplement/{unit}/{name}") for name in sup.establishment)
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
    print("[kita_facilities] %sunits placed by their OSM POI weights (supplemented units not "
          "counted): placed %d/%d (%.1f%%), zero-weight units skipped (Plaetze not placed) %d (%.1f%%)" % (
              "WARNING " if skipped_fraction > FALLBACK_WARN_FRACTION else "",
              n_units - n_zero_weight, n_units,
              100.0 * (1.0 - skipped_fraction) if n_units else 0.0,
              n_zero_weight, 100.0 * skipped_fraction))
    print("[kita] units with OSM sites %d/%d, supplemented %d (%.0f places)"
          % (n_osm_units, len(plaetze), len(sup_by_unit), sup_places_placed))
    if sup_by_unit:
        n_sup_osm = n_absorbed + n_dropped_osm
        dropped_fraction = n_dropped_osm / n_sup_osm if n_sup_osm else 0.0
        print("[kita] %ssupplements: OSM sites absorbed into an establishment (within %.0f m) %d; "
              "dropped %d unmatched OSM sites in supplemented units (%.1f%% of their OSM sites); "
              "rest of the unit total (register minus published places) placed: %s"
              % ("WARNING " if dropped_fraction > FALLBACK_WARN_FRACTION else "",
                 absorb_distance_meters, n_absorbed, n_dropped_osm, 100.0 * dropped_fraction,
                 ", ".join("%s %d" % (k, v) for k, v in route_counts.items())))

    gdf = gpd.GeoDataFrame({"location_id": rows_id, "capacity": rows_cap},
                           geometry=rows_geom, crs=CRS_METRIC)
    if service_areas:
        profile = pd.concat(profiles, ignore_index=True)
        if len(profile) != len(gdf):
            raise ValueError("Childcare profiles do not align with facilities")
        unreadable = profile.pop("unreadable_age_tag")
        gdf = pd.concat([gdf, profile], axis=1)
        gdf["register_capacity"] = gdf.capacity
        gdf["capacity"] = gdf.register_capacity * gdf.care_share
        if require_reviewed:
            check_reviewed_sources(key for _, key in sources)
        if evidence is not None:
            gdf["lsn_code"], gdf["kita_source"] = zip(*sources)
            gdf = apply_kita_evidence(gdf, evidence, group_sizes=group_sizes)
        for column, mask in (("service", gdf.service.eq("unknown")),
                             ("unreadable_age_tag", unreadable),
                             ("weight_basis", gdf.weight_basis.isin(["unit_median", "region_median"]))):
            count = mask.sum()
            print("[kita] %s%s fallback %d/%d (%.1f%%)" % (
                "WARNING " if count > FALLBACK_WARN_FRACTION * len(gdf) else "",
                column, count, len(gdf), 100 * count / len(gdf)))
        print("[kita] services", gdf.service.value_counts().to_dict(),
              "evidence", gdf.service_basis.value_counts().to_dict(),
              "weights", gdf.weight_basis.value_counts().to_dict(),
              "under-six attraction", gdf.capacity.sum())
        return gdf
    return gdf[["location_id", "capacity", "geometry"]]


_LIMITS = ["limit_total", "limit_u3", "limit_age3_5"]


def apply_kita_evidence(sites: pd.DataFrame, evidence: pd.DataFrame, *, estimate=True, group_sizes=None) -> pd.DataFrame:
    """Attach shared ceilings once per establishment. Estimated sizes remain soft."""
    if sites.kita_source.duplicated().any() or evidence.kita_source.duplicated().any():
        raise ValueError("duplicate childcare source key")
    missing = set(evidence.kita_source) - set(sites.kita_source)
    if missing or evidence.establishment_id.isna().any() or sites.kita_source.isna().any():
        raise ValueError(f"Unmatched childcare evidence, review source IDs: {sorted(missing)}")
    if (evidence.groupby("establishment_id")[_LIMITS + ["nursery", "preschool"]]
            .nunique(dropna=False).gt(1).any().any()):
        raise ValueError("inconsistent childcare evidence for one establishment")
    limits = evidence[_LIMITS].astype(float)
    if ((limits < 0) | (limits % 1 != 0) & limits.notna()).any().any():
        raise ValueError("Expected nonnegative integer childcare limits")
    split = limits.limit_u3.notna() | limits.limit_age3_5.notna()
    if (split & (limits.limit_u3 + limits.limit_age3_5 != limits.limit_total)).any():
        raise ValueError("Childcare age limits do not reconcile with the total")

    result = sites.copy()
    matched = evidence.set_index("kita_source").reindex(sites.kita_source)
    matched.index = sites.index
    result["establishment_id"] = matched.establishment_id.fillna(sites.kita_source)
    result[_LIMITS] = matched[_LIMITS].astype(float)
    result["capacity_basis"] = matched.basis.where(matched.limit_total.notna(), result.weight_basis)
    units = result.groupby("establishment_id").lsn_code
    if units.nunique().gt(1).any():
        raise ValueError("An establishment spans multiple LSN units")

    groups = matched[["nursery", "preschool"]]
    known = groups.notna().any(axis=1)
    if (groups.loc[known].isna().any().any() or (groups < 0).any().any()
            or groups.loc[known].sum(axis=1).le(0).any()):
        raise ValueError("Invalid childcare group counts")
    for service, mask, column, value in (
        ("nursery", matched.preschool.eq(0) | result.limit_age3_5.eq(0), "max_age", 2),
        ("preschool", matched.nursery.eq(0) | result.limit_u3.eq(0), "min_age", 3),
    ):
        result.loc[mask, column] = value
        result.loc[mask, "service"] = service
    result.loc[matched.nursery.gt(0) & matched.preschool.gt(0), "service"] = "mixed"
    result.loc[known | matched.limit_u3.notna(), "service_basis"] = "evidence"

    # Supplemented units already distribute the entire catalogue including Hort places.
    # Preserve their accounting. Only the under-six weight consumes a reviewed ceiling.
    total = result.groupby("lsn_code").register_capacity.transform("sum")
    weights = result.register_capacity.copy()
    points = units.transform("size")
    fixed = result.limit_total.notna() & result.weight_basis.ne("supplement")
    weights.loc[fixed] = (result.limit_total / points)[fixed]
    remaining = total - weights.where(fixed, 0).groupby(result.lsn_code).transform("sum")
    support = weights.where(~fixed, 0).groupby(result.lsn_code).transform("sum")
    bad = remaining.lt(-1e-6) | (support.eq(0) & remaining.gt(1e-6))
    if bad.any():
        raise ValueError(f"Infeasible childcare supply by unit: {remaining[bad].to_dict()}")
    weights.loc[~fixed] *= (remaining / support.where(support > 0))[~fixed]
    result["register_capacity"] = weights
    result["capacity"] = (result.limit_total / points).fillna(weights * result.care_share)
    if estimate:
        take = known & result.limit_total.isna()
        if take.any():
            if group_sizes is None:
                # Direct replays use the committed plan. The stage supplies its configured data root.
                group_sizes = read_group_sizes(Path(__file__).resolve().parents[3] / "eqasim-data/data")
            estimate_size = (matched.nursery * group_sizes["nursery"]
                             + matched.preschool * group_sizes["preschool"])
            result.loc[take, "capacity"] = (estimate_size / points)[take]
        result.loc[take, "capacity_basis"] = "group_estimate"
    return result


def _unit_weights(sub, weight_column, area_weight_column):
    """Weights of one unit's OSM POIs and whether they are potentials (see pick_unit_weights)."""
    if sub is None or len(sub) == 0:
        return np.zeros(0), False
    if area_weight_column is None:
        return sub[weight_column].to_numpy(float), False
    return pick_unit_weights(sub, weight_column, area_weight_column)


_EVIDENCE_PATH = "braunschweig/schools/kita_capacity_evidence.csv"
_GROUP_PATH = "braunschweig/schools/kita_group_sizes.csv"


def read_group_sizes(data_path):
    """Read both planning ratios from the same vintage. Only estimates use them."""
    table = pd.read_csv(Path(data_path) / _GROUP_PATH).set_index("service", verify_integrity=True)
    counts = table[["places", "group_equivalents"]].to_numpy(dtype=float)
    if (set(table.index) != {"nursery", "preschool"} or not np.isfinite(counts).all()
            or (counts <= 0).any() or table.vintage.isna().any() or table.vintage.nunique() != 1):
        raise ValueError("Invalid childcare group size reference")
    return dict(zip(table.index, counts[:, 0] / counts[:, 1]))


def configure(context):
    context.config("data_path")
    context.config("nds_kitas_path", "braunschweig/schools/nds_kitas_zgb.csv")
    # Researched establishments of the units whose OSM sites are missing or too few
    # (ADR-0229, "Kindergarten units without any site"); the file is committed.
    context.config("kita_site_supplements_path", SUPPLEMENTS_DEFAULT_PATH)
    areas = context.config("kita_service_areas", True)
    if context.config("kita_capacity_limits", False) and areas:
        context.config("kita_estimated_limits", False)
        context.config("sampling_rate", 1.0)
        context.config("random_seed")
    context.stage("eqasim_common.locations.education")
    # Commune polygons: each supplement point must lie inside its LSN unit
    context.stage("data.spatial.municipalities")
    enabled = context.config("education_building_distribution", True)
    if enabled:
        context.stage("braunschweig.data.building_potentials")


def execute(context):
    path = os.path.join(context.config("data_path"), context.config("nds_kitas_path"))
    df_k = pd.read_csv(path, dtype={"lsn_code": str})
    df_osm = context.stage("eqasim_common.locations.education")
    df_osm = df_osm[df_osm["education_type"] == "kindergarten"].copy()

    enabled = context.config("education_building_distribution")
    service_areas = context.config("kita_service_areas")
    weight_column = "weight"
    area_weight_column = None
    df_b = context.stage("braunschweig.data.building_potentials") if enabled else None
    if enabled and not service_areas:
        from braunschweig.data.building_potential_attach import attach_potential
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
    evidence = group_sizes = None
    if service_areas and context.config("kita_capacity_limits"):
        evidence = pd.read_csv(os.path.join(context.config("data_path"), _EVIDENCE_PATH))
        group_sizes = read_group_sizes(context.config("data_path"))
        # Historical scenarios add the missing target separately, never to the live catalogue.
        evidence = evidence.loc[evidence.basis != "historical"]
    gdf = build_kita_facilities(df_k, df_osm, weight_column=weight_column,
                                area_weight_column=area_weight_column,
                                supplements=supplements,
                                service_areas=service_areas, buildings=df_b, evidence=evidence,
                                group_sizes=group_sizes, require_reviewed=service_areas,
                                municipalities=context.stage("data.spatial.municipalities"))
    if evidence is not None:
        rate = float(context.config("sampling_rate"))
        gdf = _places.scale_kita_limits(gdf, rate, int(context.config("random_seed")))
        gdf["capacity"] *= rate
        estimated = context.config("kita_estimated_limits")
        if estimated and rate == 1:
            # At reduced rates a fractional weight can represent less than one child.
            # Keep sampled provider limits and the existing attraction weights there.
            gdf["limit_estimated"] = gdf.limit_total.isna() & gdf.capacity.gt(0)
            gdf = _places.round_estimated_limits(gdf)
        elif estimated:
            print(f"[kita] kita_estimated_limits inactive at sampling_rate={rate:g}. "
                  "Keep fractional estimates and sampled provider limits.")
    placed = float(gdf["register_capacity" if service_areas else "capacity"].sum())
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
    evidence_hash = group_hash = None
    if context.config("kita_service_areas") and context.config("kita_capacity_limits"):
        with open(os.path.join(context.config("data_path"), _EVIDENCE_PATH), "rb") as handle:
            evidence_hash = hashlib.sha256(handle.read()).hexdigest()
        with open(os.path.join(context.config("data_path"), _GROUP_PATH), "rb") as handle:
            group_hash = hashlib.sha256(handle.read()).hexdigest()
    return {
        "group_sizes_sha256": group_hash,
        "capacity_evidence_sha256": evidence_hash,
        "nds_kitas_csv_size": os.path.getsize(path),
        # a hand-edited table: a same-size edit (one digit) must still change the token
        "kita_site_supplements_csv_sha256": supplements_sha256,
        "helpers": synpp_tokens.source_token(
            _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
            stage_label=__name__ + ".validate()"),
    }
