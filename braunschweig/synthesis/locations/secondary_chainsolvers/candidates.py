"""Candidate-set assembly and the chainsolvers locations frame / scorer.

Builds the REPLACE candidate set the carla solver searches over
(``build_secondary_candidates``: gpkg building potentials +
external centroids), appends the residential visit and escort candidate
rows, constructs the chainsolvers ``locations_df``
(``_build_locations_df``) and the combined potential/distance ``Scorer``
(``build_scorer``). The cordon warning guards the external-candidates
feature combination.

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.
"""

from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import pandas as pd

from .activity_types import (
    ESCORT_LOCATION_ACTIVITIES,
    LEISURE_SUBTYPE_ACTIVITIES,
    OTHER_SUBTYPE_ACTIVITIES,
    SHOP_SUBTYPE_ACTIVITIES,
)
from .candidate_columns import (
    DWELLING_SLOT_BASIS_AREA_FALLBACK,
    ESCORT_EDU_OFFER_BY_TYPE,
    ESCORT_EDU_POTENTIAL_COLUMN,
    ESCORT_RESIDENTIAL_OFFER_COLUMN,
    VISIT_CANDIDATE_WARN_FACTOR,
    VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE,
    VISIT_OFFER_COLUMN,
    VISIT_POTENTIAL_COLUMN,
    _ACTIVITY_POTENTIAL_COLUMN,
)
from .srv_location_types import (
    SRV_LEISURE_CATEGORIES,
    SRV_OTHER_CATEGORIES,
    SRV_PLACEMENT_CATEGORIES,
    srv_category_offer_column,
    srv_category_potential_column,
)


logger = logging.getLogger(__name__)

#: Natural log of destination potential. Explicit "linear" restores raw potential (ADR-0230).
DEFAULT_SCORER_ATTR_TRANSFORM = "log"


def external_candidates_cordon_warning(external_on, cordon_on):
    """Return a warning string when external secondary candidates are enabled but
    the cordon cutter is off (the resulting boundary-crossing trips would not be
    converted into 'outside' activities and would be unroutable in MATSim), else None."""
    if external_on and not cordon_on:
        return ("[braunschweig.secondary_chainsolvers] WARNING: "
                "secondary_external_candidates is ON but cordon_enabled is OFF -- "
                "long-distance secondary activities at external Gemeinde centroids "
                "will not be converted to 'outside' activities and may be unroutable "
                "in MATSim. Enable cordon_enabled or disable secondary_external_candidates.")
    return None


def restrict_external_to_supply_ring(df_external: gpd.GeoDataFrame, ring):
    """Keep only the external Gemeinde centroids inside the supply ring (eqasim-bs#442).

    Beyond the ring there is no network and no timetable, so a candidate there can only be
    reached by a trip the router turns into a walk; such trips are portal trips instead
    (ADR-0141). ``ring`` is a shapely (Multi)Polygon in the CRS of ``df_external`` (the caller
    checks the CRS). Returns ``(kept, n_dropped)``.

    The caller builds the ring from ``cordon_network_source_buffer_m`` (the network SOURCE clip,
    45 km by default), which is WIDER than the MATSim scenario cut (the ``cordon_network_buffer_fraction``
    buffer): a candidate between the cut and the ring is kept and, as before ADR-0141, still becomes
    an outside activity of the eqasim scenario cutter. The ring only guarantees that supply data
    (network, timetable) exists for the part of the trip up to the candidate. With the cordon off
    (``cordon_enabled`` false) the existing ``external_candidates_cordon_warning`` applies unchanged,
    and the portal stage itself refuses to run without the cordon.

    Raises:
        ValueError: when ``df_external`` is non-empty and not one centroid lies inside the ring.
            The Gemeinde centroids reach well beyond the ring but never entirely, so an empty
            result means a CRS mismatch or a broken ring, not a thin supply.
    """
    inside = df_external.geometry.within(ring)
    kept = df_external[inside].copy()
    n_dropped = int((~inside).sum())
    if len(df_external) > 0 and len(kept) == 0:
        raise ValueError(
            f"restrict_external_to_supply_ring: kept 0 of {len(df_external)} external centroids "
            f"({n_dropped} dropped) inside the supply ring; most likely the external centroids and the "
            "ring are in different CRS, or the ring is empty or mis-built "
            "(cordon_network_source_buffer_m, data.spatial.municipalities)."
        )
    return kept, n_dropped


def _dwelling_visit_weights(df_residential_buildings: gpd.GeoDataFrame,
                            dwelling_slots: pd.DataFrame):
    """Join the dwelling-slot table to the residential buildings by ``building_id``.

    Returns ``(kept buildings, their dwelling slots, counts)``: a building with zero slots, or
    absent from the table, is no visit candidate; ``counts`` holds the numbers of the log line
    (see :data:`VISIT_WEIGHT_REPORT_KEYS`). Logs kept / dropped / absent buildings and the share
    of the kept dwellings that comes from the area fallback; an absent building or a fallback
    share above ``VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE`` warns. The ids are joined as they
    are (no type cast), so a table of another id type matches nothing and raises.
    """
    required = ["building_id", "dwelling_slots", "slot_basis"]
    missing = [c for c in required if c not in dwelling_slots.columns]
    if missing:
        raise ValueError(
            "[secondary candidates] the dwelling-slot table "
            "(braunschweig.synthesis.locations.dwelling_slots) is missing column(s) %s; "
            "available: %s." % (missing, list(dwelling_slots.columns)))
    if dwelling_slots["building_id"].duplicated().any():
        raise ValueError("[secondary candidates] the dwelling-slot table has duplicate building_id values.")
    table = dwelling_slots.set_index("building_id")
    slots = df_residential_buildings["building_id"].map(table["dwelling_slots"])
    basis = df_residential_buildings["building_id"].map(table["slot_basis"])
    n_absent = int(slots.isna().sum())
    slots = slots.fillna(0.0).astype(float)
    keep = (slots > 0.0).to_numpy()
    n_total = len(df_residential_buildings)
    n_kept = int(keep.sum())
    if n_total and n_kept == 0:
        raise ValueError(
            "[secondary candidates] no residential building has a dwelling slot (%d buildings, "
            "%d absent from the dwelling-slot table): the building ids of the table and of "
            "braunschweig.data.buildings do not match, or the table is empty. Set "
            "secondary_visit_weight: footprint_area only to fall back deliberately." % (n_total, n_absent))
    kept_slots = slots.to_numpy()[keep]
    fallback = (basis.to_numpy()[keep] == DWELLING_SLOT_BASIS_AREA_FALLBACK)
    total = float(kept_slots.sum())
    share = float(kept_slots[fallback].sum()) / total if total > 0 else 0.0
    high_share = share > VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE
    print(
        "%s[secondary candidates] visit weight from dwellings: %d buildings, %d dropped without "
        "dwellings (%d absent from the dwelling table), area fallback %.1f%% of dwellings%s%s"
        % ("WARNING: " if (n_absent or high_share) else "", n_kept, n_total - n_kept, n_absent,
           100.0 * share,
           (" -- the area fallback exceeds %.0f%% of the dwellings"
            % (100.0 * VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE)) if high_share else "",
           " -- buildings absent from the dwelling table: the table and braunschweig.data.buildings "
           "disagree" if n_absent else "")
    )
    counts = {"basis": "dwellings", "n_buildings_input": n_total, "n_candidates": n_kept,
              "n_dropped_without_dwellings": n_total - n_kept, "n_absent_from_dwelling_table": n_absent,
              "area_fallback_share_of_dwellings": share}
    return df_residential_buildings[keep], kept_slots, counts


#: Keys of the visit-weight block of the candidate stage's report (``secondary_candidates_report.json``).
VISIT_WEIGHT_REPORT_KEYS = ("basis", "n_buildings_input", "n_candidates", "n_dropped_without_dwellings",
                            "n_absent_from_dwelling_table", "area_fallback_share_of_dwellings")


def append_residential_visit_candidates(candidates: gpd.GeoDataFrame,
                                        df_residential_buildings: gpd.GeoDataFrame,
                                        dwelling_slots: pd.DataFrame | None = None,
                                        report: dict | None = None) -> gpd.GeoDataFrame:
    """Append one residential-building candidate row per building for the
    "leisure_visit" placement (Task 5, issue #127).

    "leisure_visit" legs (MiD W_ZWD 701, "visiting someone") are destined for a
    private household, not a leisure-activity building, so their candidate set
    is the residential building stock reused verbatim from the home-assignment
    path -- ``braunschweig.data.buildings`` (the SAME ALKIS/GFK-filtered frame
    ``synthesis/locations/home_cell.py`` consumes for home placement). Each
    residential building becomes one candidate row carrying ``offers_visit=True``
    and ``False`` / ``0.0`` for every other purpose's offer/potential column, so
    it is NEVER a candidate for shop / leisure (non-visit) / other. The residential
    escort candidates are these rows too (``append_escort_candidates``).

    The weight ``pot_visit`` (issue #748, config ``secondary_visit_weight``):
    with ``dwelling_slots`` (the table of ``braunschweig.synthesis.locations.dwelling_slots``)
    it is the building's dwelling count, and a building without a dwelling is
    dropped; without it, it is ``weight``, the footprint area (the behaviour
    before #748, kept for the ``footprint_area`` switch).

    Parameters
    ----------
    candidates:
        The existing secondary-candidate GeoDataFrame (the return value of
        :func:`build_secondary_candidates`), missing the ``offers_visit`` /
        ``pot_visit`` columns (added here, defaulting to ``False`` / ``0.0``
        on the pre-existing rows).
    df_residential_buildings:
        ``braunschweig.data.buildings`` output: ``building_id``, ``weight``,
        ``commune_id`` (and, if present, ``iris_id``), ``geometry`` (point,
        same CRS as ``candidates`` or reprojectable to it).
    dwelling_slots:
        ``building_id``, ``dwelling_slots``, ``slot_basis``; None keeps the
        footprint weight.
    report:
        When given, receives the counts of the visit weight under ``"visit_weight"``
        (:data:`VISIT_WEIGHT_REPORT_KEYS`; with the footprint weight every building is a
        candidate and the dwelling counters are 0).

    Returns
    -------
    geopandas.GeoDataFrame
        ``candidates`` with ``offers_visit`` / ``pot_visit`` columns added,
        concatenated with one residential-candidate row per (kept) building.

    Raises
    ------
    ValueError
        If ``df_residential_buildings`` or ``dwelling_slots`` is missing a
        required column, or no building matches a dwelling slot (fail-fast;
        no silent fallback to an empty/degenerate residential candidate set --
        see the ``leisure_visit_building_potential`` caller in
        ``secondary_candidates.execute``).
    """
    required = ["building_id", "weight", "commune_id", "geometry"]
    missing = [c for c in required if c not in df_residential_buildings.columns]
    if missing:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] leisure_visit_building_potential "
            "residential candidate source (braunschweig.data.buildings) is missing "
            "column(s) %s; available: %s." % (missing, list(df_residential_buildings.columns))
        )

    n_before = len(candidates)

    base = candidates.copy()
    base[VISIT_OFFER_COLUMN] = False
    base[VISIT_POTENTIAL_COLUMN] = 0.0

    res = df_residential_buildings
    if dwelling_slots is None:
        visit_weights = res["weight"].astype(float).values
        counts = {"basis": "footprint_area", "n_buildings_input": len(res), "n_candidates": len(res),
                  "n_dropped_without_dwellings": 0, "n_absent_from_dwelling_table": 0,
                  "area_fallback_share_of_dwellings": 0.0}
    else:
        res, visit_weights, counts = _dwelling_visit_weights(res, dwelling_slots)
    if report is not None:
        report["visit_weight"] = counts
    if res.crs is not None and candidates.crs is not None and res.crs != candidates.crs:
        res = res.to_crs(candidates.crs)
    iris_col = "iris_id" if "iris_id" in res.columns else "commune_id"
    residential_rows = gpd.GeoDataFrame({
        "location_id": ("sec_res_" + res["building_id"].astype(str)).values,
        "commune_id": res["commune_id"].astype(str).values,
        "iris_id": res[iris_col].astype(str).values,
        "offers_shop": False,
        "offers_leisure": False,
        "offers_other": False,
        VISIT_OFFER_COLUMN: True,
        "pot_shop": 0.0,
        "pot_shop_daily": 0.0,
        "pot_shop_non_daily": 0.0,
        "pot_leisure": 0.0,
        "pot_other": 0.0,
        VISIT_POTENTIAL_COLUMN: visit_weights,
        "geometry": res.geometry.values,
    }, crs=candidates.crs)

    out = gpd.GeoDataFrame(
        pd.concat([base, residential_rows], ignore_index=True), crs=candidates.crs)
    n_after = len(out)
    n_residential = len(residential_rows)
    growth_factor = (n_after / n_before) if n_before else float("inf")
    print(
        "[braunschweig.secondary_chainsolvers] leisure_visit_building_potential: "
        "locations frame %d -> %d rows after appending %d residential visit "
        "candidates (growth x%.2f)"
        % (n_before, n_after, n_residential, growth_factor)
    )
    if growth_factor > VISIT_CANDIDATE_WARN_FACTOR:
        print(
            "WARNING: [braunschweig.secondary_chainsolvers] residential visit-candidate "
            "growth factor x%.2f exceeds VISIT_CANDIDATE_WARN_FACTOR=%.1f -- this "
            "materially increases the carla candidate universe and solve cost; "
            "verify braunschweig.data.buildings is scoped to the expected region."
            % (growth_factor, VISIT_CANDIDATE_WARN_FACTOR)
        )
    return out


#: The id column of each education facility stage the escort candidates read (issue #748):
#: kindergarten ``braunschweig.data.schools.kita_facilities``, school
#: ``braunschweig.data.schools.facilities``, university ``braunschweig.data.schools.university_facilities``.
ESCORT_FACILITY_ID_COLUMN = {
    "kindergarten": "location_id",
    "school": "school_id",
    "university": "location_id",
}
#: Absolute tolerance of the sum of the SrV school-group shares around 1.
SCHOOL_SHARE_SUM_TOLERANCE = 1e-6
#: Id prefix of a surrounding university institution on the university stage's path without the
#: student flows, which has no ``scope`` column (the flows path states it in ``scope`` as well).
SURROUNDING_UNIVERSITY_ID_PREFIX = "uni_sur_"


def _municipality_of_points(geometry, df_municipalities: gpd.GeoDataFrame, crs):
    """``(inside, commune_id)`` per point, positional and aligned with ``geometry``.

    ``inside`` is True where the point lies within a municipality of ``data.spatial.municipalities``;
    ``commune_id`` is that municipality's id as given (it may be missing even where ``inside`` is
    True, which the education escort facilities reject) and NaN outside every municipality. A point
    exactly on a shared border can match two polygons; the first match of the join is kept, so every
    point gets at most one municipality. ``df_municipalities`` is reprojected to ``crs`` when it
    differs.
    """
    if "commune_id" not in df_municipalities.columns:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] the municipalities source is missing the "
            "'commune_id' column; available: %s." % list(df_municipalities.columns))
    municipalities = df_municipalities
    if municipalities.crs is not None and crs is not None and municipalities.crs != crs:
        municipalities = municipalities.to_crs(crs)
    polygons = gpd.GeoDataFrame({"_municipality": np.arange(len(municipalities))},
                                geometry=municipalities.geometry.values, crs=municipalities.crs)
    n_total = len(geometry)
    points = gpd.GeoDataFrame({"_row": np.arange(n_total)}, geometry=geometry, crs=crs)
    joined = gpd.sjoin(points, polygons, how="left", predicate="within").drop(columns=["index_right"])
    joined = joined.drop_duplicates(subset="_row", keep="first").set_index("_row")
    position = joined["_municipality"].reindex(range(n_total))
    inside = position.notna().to_numpy()
    ids = municipalities["commune_id"].to_numpy(dtype=object)
    commune = np.full(n_total, np.nan, dtype=object)
    commune[inside] = ids[position[inside].astype(int).to_numpy()]
    return inside, commune


def commune_of_points(geometry, df_municipalities: gpd.GeoDataFrame, crs) -> pd.Series:
    """``commune_id`` of the municipality of ``data.spatial.municipalities`` each point lies within.

    Positional (index 0..n-1, aligned with ``geometry``); NaN for a point outside every municipality,
    which the caller counts and drops (rules of ``_municipality_of_points``). Used by the landuse
    candidates (``srv_candidates.append_landuse_candidates``); the education escort facilities use
    the same join and also tell a municipality without an id from no municipality.
    """
    _, commune = _municipality_of_points(geometry, df_municipalities, crs)
    return pd.Series(commune, index=range(len(commune)), dtype=object)


def read_escort_school_level_shares(path) -> dict:
    """``{school levels of a group: SrV share}`` from ``srv2023_escort_school_level_shares.csv``.

    The table (scripts/derive_escort_location_weights.py) has one row per school group with its
    ";"-joined ``school_levels`` and its ``weight_share`` of the SrV escort legs to a school. The
    shares are checked where they are used (:func:`append_escort_candidates`).
    """
    table = pd.read_csv(path, comment="#", dtype={"school_levels": str})
    missing = [c for c in ("school_group", "school_levels", "weight_share") if c not in table.columns]
    if missing:
        raise ValueError(
            "[secondary candidates] the SrV school split %s is missing column(s) %s; available: %s."
            % (path, missing, list(table.columns)))
    shares = {tuple(str(levels).split(";")): float(share)
              for levels, share in zip(table["school_levels"], table["weight_share"])}
    if len(shares) != len(table):
        raise ValueError("[secondary candidates] the SrV school split %s lists one level set twice." % path)
    return shares


def _school_escort_weights(schools: gpd.GeoDataFrame, capacity: np.ndarray, school_level_shares):
    """Escort weight of each school row: capacity x share of its group x C / C_group.

    ``C_group`` is the capacity of the group's schools, ``C`` that of all schools. Inside a group
    the weight follows the pupils; the groups receive the SrV shares of the school escort legs.
    Pupil-equivalent scale: the factor ``C`` is one constant for every school, so the weight is the
    plan's ``capacity x share / C_group`` times ``C`` and the weights sum to the pupils ``C``. It
    keeps ``pot_escort_edu`` in persons for all three types (places, pupils, students): without it
    every school weight would be a fraction of one, which the production ``linear`` scorer would
    treat as almost no size at all (ADR-0230, D9). Returns the weights and
    ``{group: (SrV share, capacity)}``.
    """
    if school_level_shares is None:
        raise ValueError(
            "[secondary candidates] escort facilities school: school_level_shares is required (the "
            "SrV split between primary and other schools, srv2023_escort_school_level_shares.csv).")
    group_of_level = {}
    for levels, share in school_level_shares.items():
        if not np.isfinite(share) or share < 0.0:
            raise ValueError("[secondary candidates] the SrV school share of %s must be finite and "
                             ">= 0, got %r." % (list(levels), share))
        for level in levels:
            if level in group_of_level:
                raise ValueError("[secondary candidates] school level %r is in two groups of the SrV "
                                 "school split." % level)
            group_of_level[level] = tuple(levels)
    total_share = float(sum(school_level_shares.values()))
    if not abs(total_share - 1.0) <= SCHOOL_SHARE_SUM_TOLERANCE:
        raise ValueError("[secondary candidates] the SrV school shares sum to %r, not 1." % total_share)
    levels = schools["level"].astype(str).to_numpy()
    unknown = sorted(set(levels) - set(group_of_level))
    if unknown:
        raise ValueError(
            "[secondary candidates] school level(s) %s of braunschweig.data.schools.facilities belong "
            "to no group of the SrV school split %s." % (unknown, [list(g) for g in school_level_shares]))
    groups = [group_of_level[level] for level in levels]
    group_capacity = {group: 0.0 for group in school_level_shares}
    for group, value in zip(groups, capacity):
        group_capacity[group] += float(value)
    for group, share in school_level_shares.items():
        if share > 0.0 and group_capacity[group] <= 0.0:
            raise ValueError(
                "[secondary candidates] escort facilities school: the SrV escort draw sends %.1f%% of the "
                "school escorts to %s, but no school of those levels has a capacity." % (100.0 * share, list(group)))
    total_capacity = float(sum(group_capacity.values()))
    weights = np.array([
        value * school_level_shares[group] * total_capacity / group_capacity[group]
        for value, group in zip(capacity, groups)], dtype=float)
    summary = {group: (school_level_shares[group], group_capacity[group]) for group in school_level_shares}
    return weights, summary


#: Keys of one education type's block under ``escort_facilities`` in the candidate stage's report.
ESCORT_FACILITY_REPORT_KEYS = ("n_candidates", "capacity_sum", "n_facilities_with_capacity", "n_merged",
                               "n_outside_municipality", "n_without_capacity", "n_in_zero_share_group")


def _facility_escort_points(education_type: str, frame: gpd.GeoDataFrame, crs, school_level_shares,
                            df_municipalities: gpd.GeoDataFrame, report: dict | None = None):
    """One escort candidate per facility point of one type (issue #748), with its municipality.

    In this order: a facility outside every municipality of ``data.spatial.municipalities`` (the
    region the in-area secondary candidates cover; on the university stage's flows path these are
    the surrounding institutions) is no candidate; a facility without capacity (missing or zero) is
    none either; the weight is the capacity (schools: ``_school_escort_weights``, over the schools
    kept so far); facilities at one point (the levels of one school, two university sites sharing a
    building) are one candidate whose weight and capacity are the SUMS of theirs. A merged
    candidate's id is the lexically smallest facility id there (string order), not the site with the
    largest capacity. Returns ``(ids, weights, commune ids, geometry)``; ``report``, when given,
    receives the counts (:data:`ESCORT_FACILITY_REPORT_KEYS`). The per-type log line counts
    candidates, capacity, facilities left out outside the region or without capacity, and facilities
    merged into another at the same point; a Kita or school outside every municipality is also
    logged as a warning (the primary placement uses it). Raises when no candidate is left, on a
    negative capacity, on a non-point geometry, when a kept facility lies in a municipality whose
    ``commune_id`` is missing (None, NaN or blank), and when a surrounding university institution
    (``scope`` surrounding, or the ``uni_sur_`` id of the path without the flows) lies inside a
    municipality, where it would enter as a site weighted by the region's out-commuting students.
    """
    id_column = ESCORT_FACILITY_ID_COLUMN[education_type]
    required = [id_column, "capacity", "geometry"] + (["level"] if education_type == "school" else [])
    missing = [c for c in required if c not in frame.columns]
    if missing:
        raise ValueError("[secondary candidates] escort facilities %s: the facility frame is missing "
                         "column(s) %s; available: %s." % (education_type, missing, list(frame.columns)))
    if frame.crs is not None and crs is not None and frame.crs != crs:
        frame = frame.to_crs(crs)
    if not (frame.geometry.geom_type == "Point").all():
        raise ValueError("[secondary candidates] escort facilities %s: the facility geometries must be "
                         "points." % education_type)
    inside, commune = _municipality_of_points(frame.geometry.values, df_municipalities, crs)
    if education_type == "university":
        if "scope" in frame.columns:
            surrounding = (frame["scope"].astype(str) == "surrounding").to_numpy()
        else:
            surrounding = frame[id_column].astype(str).str.startswith(SURROUNDING_UNIVERSITY_ID_PREFIX).to_numpy()
        if (surrounding & inside).any():
            raise ValueError(
                "[secondary candidates] escort facilities university: surrounding institution(s) %s lie "
                "inside a municipality of the region; they would become escort sites weighted by the "
                "region's out-commuting students. Check the destination points of the university stage."
                % frame.loc[surrounding & inside, id_column].astype(str).tolist())
    n_outside = int((~inside).sum())
    frame, commune = frame[inside], commune[inside]
    capacity = frame["capacity"].astype(float).to_numpy()
    if (capacity < 0.0).any():
        raise ValueError("[secondary candidates] escort facilities %s: negative capacity at %s."
                         % (education_type, frame.loc[capacity < 0.0, id_column].astype(str).tolist()))
    with_capacity = capacity > 0.0  # NaN compares False: a missing capacity is no capacity
    n_without = int((~with_capacity).sum())
    frame, capacity, commune = frame[with_capacity], capacity[with_capacity], commune[with_capacity]
    if not len(frame):
        raise ValueError(
            "[secondary candidates] escort facilities %s: no facility with a capacity inside the region "
            "(%d outside every municipality, %d without capacity); the SrV escort draw asks for this "
            "type, so it needs a candidate." % (education_type, n_outside, n_without))
    summary = None
    if education_type == "school":
        weights, summary = _school_escort_weights(frame, capacity, school_level_shares)
    else:
        weights = capacity
    points = pd.DataFrame({
        "facility_id": frame[id_column].astype(str).to_numpy(),
        "x": frame.geometry.x.to_numpy(), "y": frame.geometry.y.to_numpy(),
        "weight": weights, "capacity": capacity, "commune_id": commune,
    })
    points = points[points["weight"] > 0.0]  # a school of a group with SrV share 0
    # A kept facility needs its municipality: a missing id (None, NaN, blank) raises before any cast
    # to text could turn NaN into "nan".
    without_id = points["commune_id"].isna().to_numpy() | (
        points["commune_id"].fillna("").astype(str).str.strip() == "").to_numpy()
    if without_id.any():
        raise ValueError(
            "[secondary candidates] escort facilities %s: %d kept facilit(ies) lie in a municipality "
            "without a commune_id (%s); every candidate needs its municipality."
            % (education_type, int(without_id.sum()), points.loc[without_id, "facility_id"].tolist()[:5]))
    points["commune_id"] = points["commune_id"].astype(str)
    n_zero_weight = int(len(frame) - len(points))
    n_facilities = len(points)
    # One point lies in one municipality (first match), so "first" is that point's commune.
    points = (points.groupby(["x", "y"], sort=False)
              .agg(facility_id=("facility_id", "min"), weight=("weight", "sum"),
                   capacity=("capacity", "sum"), commune_id=("commune_id", "first"))
              .reset_index())
    n_merged = n_facilities - len(points)
    print(
        "[secondary candidates] escort facilities %s: %d candidates, capacity %.1f; %d facilities "
        "with a capacity, %d merged into a candidate at the same point, %d outside every municipality "
        "left out, %d without capacity left out%s"
        % (education_type, len(points), float(points["capacity"].sum()),
           n_facilities, n_merged, n_outside, n_without,
           (", %d in a school group of SrV share 0 left out" % n_zero_weight) if n_zero_weight else ""))
    if report is not None:
        report.update(n_candidates=len(points), capacity_sum=float(points["capacity"].sum()),
                      n_facilities_with_capacity=n_facilities, n_merged=n_merged, n_outside_municipality=n_outside,
                      n_without_capacity=n_without, n_in_zero_share_group=n_zero_weight)
    if n_outside and education_type != "university":
        logger.warning(
            "[secondary candidates] escort facilities %s: %d facilities of the primary education "
            "placement lie outside every municipality and are no escort candidate", education_type, n_outside)
    if summary is not None:
        print("[secondary candidates] escort facilities school groups: " + "; ".join(
            "%s SrV share %.4f, capacity %.1f" % ("+".join(group), share, group_capacity)
            for group, (share, group_capacity) in summary.items()))
    geometry = gpd.points_from_xy(points["x"], points["y"], crs=crs)
    return (points["facility_id"].to_numpy(), points["weight"].to_numpy(dtype=float),
            points["commune_id"].to_numpy(dtype=object), geometry)


def _education_escort_rows(base: gpd.GeoDataFrame, location_ids, commune_ids, iris_ids, potentials,
                           education_types: np.ndarray, geometry, crs) -> gpd.GeoDataFrame:
    """The education escort candidate rows: only their per-type escort offer and ``pot_escort_edu``."""
    data = {
        "location_id": location_ids,
        "commune_id": commune_ids,
        "iris_id": iris_ids,
        "offers_shop": False,
        "offers_leisure": False,
        "offers_other": False,
        "offers_escort": True,
        "pot_shop": 0.0,
        "pot_shop_daily": 0.0,
        "pot_shop_non_daily": 0.0,
        "pot_leisure": 0.0,
        "pot_other": 0.0,
        ESCORT_EDU_POTENTIAL_COLUMN: potentials,
        ESCORT_RESIDENTIAL_OFFER_COLUMN: False,
        "geometry": geometry,
    }
    # Visit columns exist on base whenever the residential machinery ran; keep
    # the frames column-aligned.
    if VISIT_OFFER_COLUMN in base.columns:
        data[VISIT_OFFER_COLUMN] = False
        data[VISIT_POTENTIAL_COLUMN] = 0.0
    for education_type, column in ESCORT_EDU_OFFER_BY_TYPE.items():
        data[column] = (education_types == education_type)
    return gpd.GeoDataFrame(data, crs=crs)


def append_escort_candidates(candidates: gpd.GeoDataFrame,
                             df_education: gpd.GeoDataFrame | None = None,
                             facilities=None,
                             school_level_shares=None,
                             df_municipalities: gpd.GeoDataFrame | None = None,
                             report: dict | None = None) -> gpd.GeoDataFrame:
    """Append education escort candidates + escort offer columns (issues #201, #748).

    Adds, on EVERY row: the three education offer columns
    (ESCORT_EDU_OFFER_BY_TYPE, default False), ESCORT_EDU_POTENTIAL_COLUMN
    (default 0.0) and ESCORT_RESIDENTIAL_OFFER_COLUMN (True where the row is a
    residential visit candidate, i.e. its VISIT_OFFER_COLUMN is True; False
    elsewhere / when the visit machinery is off). Then appends the education
    candidates of exactly one source:

    ``facilities`` (``secondary_escort_education_source: facilities``, issue #748): a mapping
    education type -> output of its facility stage (``ESCORT_FACILITY_ID_COLUMN``), the
    facilities the primary education placement uses. One ``sec_edu_<facility id>`` row per
    facility point, carrying only its per-type escort offer; ``pot_escort_edu`` is what the
    facilities there hold: places (kindergarten), students of the local sites (university), and
    for schools the pupils re-weighted to the SrV split between primary and other schools
    (``school_level_shares``, ``{school levels of a group: share}``; rule and pupil-equivalent
    scale in ``_school_escort_weights``). ``commune_id`` (and ``iris_id``, equal to it as for the
    landuse candidates) is the municipality of ``df_municipalities`` (``data.spatial.municipalities``,
    required with ``facilities``) the facility lies in (``commune_of_points``); a facility outside
    every municipality is no candidate (rule and log in ``_facility_escort_points``). Every type in
    the mapping must keep a candidate (the stage passes the types the SrV escort draw can ask for);
    a candidate id already in ``candidates`` raises. ``report``, when given, receives the counts
    per education type under ``"escort_facilities"`` (:data:`ESCORT_FACILITY_REPORT_KEYS`), or, for
    ``df_education``, the appended rows per type and the fake and unknown-type rows left out under
    ``"escort_osm_area"``.

    ``df_education`` (``osm_area``, the behaviour before #748): one ``sec_<location_id>`` row
    per NON-fake education feature of ``synthesis.locations.education`` (fake rows are
    municipality-centroid placeholders, not real facilities), ``pot_escort_edu = weight``
    (the OSM area*floors capacity proxy the education gravity assignment used -- ASSUMPTION
    documented in the spec).
    """
    if (df_education is None) == (facilities is None):
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] append_escort_candidates needs exactly one "
            "education escort source: df_education (osm_area) or facilities.")
    if df_education is not None:
        required = ["fake", "education_type", "weight", "location_id", "commune_id", "geometry"]
        missing = [c for c in required if c not in df_education.columns]
        if missing:
            raise ValueError(
                "[braunschweig.secondary_chainsolvers] escort education candidate source "
                "(synthesis.locations.education) is missing column(s) %s; available: %s."
                % (missing, list(df_education.columns))
            )

    base = candidates.copy()
    for column in ESCORT_EDU_OFFER_BY_TYPE.values():
        base[column] = False
    base[ESCORT_EDU_POTENTIAL_COLUMN] = 0.0
    if VISIT_OFFER_COLUMN in base.columns:
        base[ESCORT_RESIDENTIAL_OFFER_COLUMN] = base[VISIT_OFFER_COLUMN].astype(bool)
    else:
        base[ESCORT_RESIDENTIAL_OFFER_COLUMN] = False

    if facilities is not None:
        if df_municipalities is None:
            raise ValueError("[secondary candidates] escort facilities need df_municipalities "
                             "(data.spatial.municipalities) to give every candidate its municipality.")
        unknown = sorted(set(facilities) - set(ESCORT_FACILITY_ID_COLUMN))
        if unknown:
            raise ValueError("[secondary candidates] unknown escort facility type(s) %s; known: %s."
                             % (unknown, list(ESCORT_FACILITY_ID_COLUMN)))
        ids, potentials, communes, types, geometries = [], [], [], [], []
        for education_type, frame in facilities.items():
            type_counts = {}
            type_ids, type_weights, type_communes, type_geometry = _facility_escort_points(
                education_type, frame, candidates.crs, school_level_shares, df_municipalities, type_counts)
            if report is not None:
                report.setdefault("escort_facilities", {})[education_type] = type_counts
            ids.append(np.array(["sec_edu_" + i for i in type_ids], dtype=object))
            potentials.append(type_weights)
            communes.append(type_communes)
            types.append(np.full(len(type_ids), education_type, dtype=object))
            geometries.extend(type_geometry)
        location_ids = np.concatenate(ids) if ids else np.array([], dtype=object)
        id_series = pd.Series(location_ids, dtype=object)
        duplicated = sorted(set(id_series[id_series.duplicated()])
                            | (set(id_series) & set(base["location_id"].astype(str))))
        if duplicated:
            raise ValueError("[secondary candidates] escort facility candidate id(s) %s are not unique "
                             "in the candidate set." % duplicated[:10])
        education_types = np.concatenate(types) if types else np.array([], dtype=object)
        commune_ids = np.concatenate(communes) if communes else np.array([], dtype=object)
        edu_rows = _education_escort_rows(
            base, location_ids, commune_ids, commune_ids,
            np.concatenate(potentials) if potentials else np.array([], dtype=float),
            education_types, gpd.GeoSeries(geometries, crs=candidates.crs).values, candidates.crs)
    else:
        edu = df_education[~df_education["fake"].astype(bool)].copy()
        n_excluded_fake = int(df_education["fake"].astype(bool).sum())
        n_unknown = int((edu["education_type"].astype(str) == "unknown").sum())
        edu = edu[edu["education_type"].astype(str).isin(ESCORT_EDU_OFFER_BY_TYPE)]
        if edu.crs is not None and candidates.crs is not None and edu.crs != candidates.crs:
            edu = edu.to_crs(candidates.crs)

        iris_col = "iris_id" if "iris_id" in edu.columns else "commune_id"
        education_types = edu["education_type"].astype(str).values
        edu_rows = _education_escort_rows(
            base, ("sec_" + edu["location_id"].astype(str)).values,
            edu["commune_id"].astype(str).values, edu[iris_col].astype(str).values,
            edu["weight"].astype(float).values, education_types, edu.geometry.values, candidates.crs)
    out = gpd.GeoDataFrame(
        pd.concat([base, edu_rows], ignore_index=True), crs=candidates.crs)
    if facilities is None and report is not None:
        report["escort_osm_area"] = {
            "n_rows_appended": len(edu_rows),
            **{"n_%s" % t: int((education_types == t).sum()) for t in ESCORT_EDU_OFFER_BY_TYPE},
            "n_excluded_fake": n_excluded_fake, "n_excluded_unknown_type": n_unknown}
    if facilities is None:
        print(
            "[braunschweig.secondary_chainsolvers] escort candidates: appended "
            f"{len(edu_rows)} education rows "
            f"(kindergarten={int((education_types == 'kindergarten').sum())}, "
            f"school={int((education_types == 'school').sum())}, "
            f"university={int((education_types == 'university').sum())}); "
            f"excluded {n_excluded_fake} fake centroid rows and {n_unknown} "
            "unknown-type rows"
        )
    return out


def potential_column_by_activity(*, leisure_visit_building_potential: bool = False,
                                 srv_location_types: bool = False) -> dict:
    """The candidate potential column each internal activity type is scored on.

    The single statement of the mapping ``_build_locations_df`` places with and
    ``_build_scorer_spec`` expands the per-potential weights with: the default
    ``_ACTIVITY_POTENTIAL_COLUMN``; ``leisure_visit`` moved to ``pot_visit`` when
    ``leisure_visit_building_potential`` is ON; and, when ``srv_location_types`` is ON,
    every drawable SrV placement category on its own column (``pot_<category>``, or
    ``pot_visit`` for ``leisure_visit``). Pure; returns a new dict.
    """
    mapping = dict(_ACTIVITY_POTENTIAL_COLUMN)
    if leisure_visit_building_potential:
        mapping["leisure_visit"] = VISIT_POTENTIAL_COLUMN
    if srv_location_types:
        mapping.update({category: srv_category_potential_column(category)
                        for category in SRV_PLACEMENT_CATEGORIES})
    return mapping


def placement_activity_types(*, shop_daily_split: bool = False, leisure_subtype_split: bool = False,
                             other_subtype_split: bool = False, escort_purpose: bool = False,
                             srv_location_types: bool = False) -> tuple:
    """The internal activity types ``_build_locations_df`` offers candidates for under these flags.

    The activity half of its offer specs, in its order: shop (the aggregate, or the two subtypes
    with ``shop_daily_split``); leisure (the aggregate plus the SrV leisure categories with
    ``srv_location_types``, else the MiD subtypes with ``leisure_subtype_split``, else the
    aggregate); other (the aggregate plus the SrV other categories, else the MiD subtypes plus the
    aggregate, else the aggregate); the escort types with ``escort_purpose``. A leg can only carry
    one of these, and chainsolvers accepts per-activity weights only for them.
    ``tests/test_secondary_scorer_activity_weights.py`` pins it against ``_build_locations_df``.
    """
    shop = SHOP_SUBTYPE_ACTIVITIES if shop_daily_split else ("shop",)
    if srv_location_types:
        leisure = ("leisure",) + tuple(c for c in SRV_PLACEMENT_CATEGORIES if c in SRV_LEISURE_CATEGORIES)
        other = ("other",) + tuple(c for c in SRV_PLACEMENT_CATEGORIES if c in SRV_OTHER_CATEGORIES)
    else:
        leisure = LEISURE_SUBTYPE_ACTIVITIES if leisure_subtype_split else ("leisure",)
        other = (OTHER_SUBTYPE_ACTIVITIES if other_subtype_split else ()) + ("other",)
    escort = ESCORT_LOCATION_ACTIVITIES if escort_purpose else ()
    return tuple(shop) + tuple(leisure) + tuple(other) + tuple(escort)


def build_scorer(enabled: bool, mode: str, pot_weight: float, dist_dev_weight: float,
                 attr_transform: str = DEFAULT_SCORER_ATTR_TRANSFORM, activity_weights=None):
    """Construct the chainsolvers combined Scorer, or None when disabled (the
    legacy distance-only path). Import-lazy so the module loads without the dep.
    Raises if enabled but the Scorer is unavailable (no silent fallback).

    ``attr_transform`` controls how building potentials are scaled before scoring:
    ``"log"`` (natural log, default), ``"linear"`` (raw potential), or
    ``"log1p"`` (natural log of 1 + P). Forwarded directly to
    ``chainsolvers.Scorer(attr_transform=...)``.

    ``activity_weights`` maps an internal activity type to its own
    ``{"pot_weight", "dist_dev_weight"}`` pair (built by ``_build_scorer_spec`` from
    ``secondary_scorer_weights_by_potential``); an empty or ``None`` map is not forwarded,
    so the scorer is exactly the single global-pair scorer of before.
    """
    if not enabled:
        return None
    try:
        import chainsolvers as cs
        Scorer = getattr(cs, "Scorer", None)
        if Scorer is None:
            from chainsolvers.scoring_selection import Scorer
        extra = {"activity_weights": activity_weights} if activity_weights else {}
        return Scorer(mode=mode, pot_weight=pot_weight, dist_dev_weight=dist_dev_weight,
                      attr_transform=attr_transform, **extra)
    except Exception as exc:
        raise RuntimeError(
            "secondary_building_potentials is ON but the chainsolvers combined "
            "Scorer is unavailable (%s); pin the git commit in environment.yml" % exc
        )


def build_secondary_candidates(df_buildings: gpd.GeoDataFrame,
                               df_external: gpd.GeoDataFrame = None) -> gpd.GeoDataFrame:
    """REPLACE secondary candidates when building potentials are ON.

    shop/leisure/other candidates = gpkg activity buildings (native potentials,
    no fallback -- the candidate set IS the buildings that carry a non-zero
    retail, leisure or errand potential; ``pot_other`` = ``potential_errands``,
    owner decision 2026-11-07). One building is one ``sec_b_<building_id>`` row
    carrying all of its offers. The legacy OSM/ALKIS 'other' catalog is not
    used on this path. Raises ``ValueError`` when no building offers 'other'
    or a potential column holds NaN / negative values.

    Parameters
    ----------
    df_buildings:
        Building-footprint GeoDataFrame from
        ``braunschweig.data.building_potentials`` (columns: building_id,
        potential_retail_daily, potential_retail_non_daily, potential_leisure,
        potential_errands, commune_id, geometry(POLYGON), EPSG:25832).
    df_external:
        Optional GeoDataFrame of external Gemeinde centroids (long-distance
        secondary candidates).

    Returns
    -------
    GeoDataFrame with columns:
        location_id, commune_id, iris_id, geometry(Point),
        offers_shop, offers_leisure, offers_other, offers_escort,
        pot_shop, pot_shop_daily, pot_shop_non_daily, pot_leisure, pot_other
    gpkg building rows (plus external centroids), reset index.

    ``pot_shop`` stays the SUM of the daily + non-daily retail potential (used
    on the OFF / non-split path, byte-identical to before); ``pot_shop_daily``
    and ``pot_shop_non_daily`` carry the two gpkg components separately so the
    Tier-2 daily/non-daily split (secondary_shop_daily_split) can route a leg's
    placement to the matching retail subtype.

    ``offers_escort`` (issue #201): True on every candidate row, regardless of
    the ``escort_purpose`` flag -- it is cheap to mark every candidate eligible
    here; whether facilities WRITE the escort option is gated by the
    ``escort_purpose`` flag in the facilities writer (Task 8), not by this
    column.
    """
    # --- gpkg shop/leisure candidates ---
    # One row per building that carries a non-zero retail, leisure or errand potential.
    # Potentials are native (read directly from the building table); no spatial
    # join needed, so there is no fallback path for this half of the candidates.
    b = df_buildings.copy()
    retail_daily = b["potential_retail_daily"].astype(float)
    retail_non_daily = b["potential_retail_non_daily"].astype(float)
    retail = retail_daily + retail_non_daily
    leisure = b["potential_leisure"].astype(float)
    errands = b["potential_errands"].astype(float)
    for name, series in (("potential_retail_daily", retail_daily),
                         ("potential_retail_non_daily", retail_non_daily),
                         ("potential_leisure", leisure), ("potential_errands", errands)):
        if series.isna().any() or (series < 0).any():
            raise ValueError(
                "[braunschweig.secondary_chainsolvers] building column %s has NaN or "
                "negative values; refusing to build candidates." % name)
    # "other" = buildings with potential_errands > 0 (owner decision 2026-11-07),
    # the same REPLACE rule as shop/leisure: one row per building carrying all of
    # its offers. The legacy OSM/ALKIS catalog points are not candidates here.
    keep = (retail > 0) | (leisure > 0) | (errands > 0)
    b = b[keep]
    retail = retail[keep]
    retail_daily = retail_daily[keep]
    retail_non_daily = retail_non_daily[keep]
    leisure = leisure[keep]
    errands = errands[keep]
    gpkg = gpd.GeoDataFrame({
        "location_id": ("sec_b_" + b["building_id"].astype(str)).values,
        "commune_id": b["commune_id"].astype(str).values,
        "iris_id": b["commune_id"].astype(str).values,
        "offers_shop": (retail > 0).values,
        "offers_leisure": (leisure > 0).values,
        "offers_other": (errands > 0).values,
        "offers_escort": True,
        "pot_shop": retail.values,
        "pot_shop_daily": retail_daily.values,
        "pot_shop_non_daily": retail_non_daily.values,
        "pot_leisure": leisure.values,
        "pot_other": errands.values,
        "geometry": b.geometry.centroid.values,
    }, crs=df_buildings.crs)
    n_other = int((errands > 0).sum())
    print("[braunschweig.secondary_chainsolvers] other supply: %d buildings offer "
          "other, sum pot_other (potential_errands) %.1f" % (n_other, float(errands.sum())))
    if n_other == 0:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] no building has potential_errands > 0, "
            "so the REPLACE candidate set has no 'other' destination; check "
            "braunschweig.data.building_potentials (value_errands) -- the legacy catalog "
            "is not used as a fallback.")

    # External Gemeinde centroids (outside ZGB): long-distance secondary candidates
    # so carla can match desired distances beyond the study area instead of
    # truncating to the area edge. offers all three purposes; potential =
    # population (ewz) -- a population proxy; external selection is distance-driven
    # (carla snaps the relaxed point to the nearest external centroid), so the exact
    # potential only ranks among near-equal-distance centroids.
    frames = [gpkg]
    if df_external is not None and len(df_external) > 0:
        ext = (df_external.to_crs(df_buildings.crs)
               if df_external.crs != df_buildings.crs else df_external)
        ewz = ext["ewz"].astype(float).values
        cid = ext["commune_id"].astype(str).values
        ext_rows = gpd.GeoDataFrame({
            "location_id": cid,
            "commune_id": cid,
            "iris_id": cid,
            "offers_shop": True,
            "offers_leisure": True,
            "offers_other": True,
            "offers_escort": True,
            "pot_shop": ewz,
            "pot_shop_daily": ewz,
            "pot_shop_non_daily": ewz,
            "pot_leisure": ewz,
            "pot_other": ewz,
            "geometry": ext.geometry.values,
        }, crs=df_buildings.crs)
        frames.append(ext_rows)
        print("[braunschweig.secondary_chainsolvers] external candidates: "
              "%d Gemeinde centroids appended for long-distance secondary trips"
              % len(ext_rows))

    out = gpd.GeoDataFrame(
        pd.concat(frames, ignore_index=True), crs=df_buildings.crs)
    print("[braunschweig.secondary_chainsolvers] REPLACE candidates: "
          "%d gpkg buildings (shop/leisure/other)" % len(gpkg))
    return out


def _build_locations_df(df_secondary, with_potentials: bool = False,
                        shop_daily_split: bool = False,
                        leisure_subtype_split: bool = False,
                        other_subtype_split: bool = False,
                        leisure_visit_building_potential: bool = False,
                        escort_purpose: bool = False,
                        srv_location_types: bool = False):
    """Convert eqasim secondary candidates -> chainsolvers ``locations_df``.

    When ``with_potentials`` is True a ``potentials`` column is added: a
    semicolon-joined string aligned 1:1 with ``activities`` (the chainsolvers df
    parser reads per-activity potentials parallel to the activities list).

    When ``shop_daily_split`` is True (Tier 2: secondary_shop_daily_split) a
    building that offers shopping is emitted under the two internal subtype
    activities ``shop_daily`` / ``shop_non_daily`` (each carrying its own retail
    potential, ``pot_shop_daily`` / ``pot_shop_non_daily``) instead of a single
    ``shop`` activity, so the carla solver can place a daily shop leg at a
    daily-retail building and a non-daily leg at a non-daily-retail building. A
    subtype is only offered when its potential column is strictly positive, so a
    daily-only building is not a candidate for a non-daily leg and vice versa.
    ``shop_daily_split`` requires ``with_potentials`` (the split is meaningless
    without the per-subtype potentials). OFF (default) is byte-identical to the
    pre-feature behaviour (a single ``shop`` activity at ``pot_shop``).

    When ``leisure_subtype_split`` is True (Task 4, issue #127) a building that
    offers leisure is emitted under EVERY internal subtype activity
    (``LEISURE_SUBTYPE_ACTIVITIES``: leisure_local/visit/activity/excursion,
    plus leisure_unspecified since issue #373) INSTEAD OF the aggregate
    ``leisure`` activity. Unless ``leisure_visit_building_potential`` is also
    ON, there is no per-subtype building potential -- they all share the SAME
    ``pot_leisure`` value, so no offer is ever dropped for a non-positive
    potential here (that zero-skip only applies to the genuinely distinct
    ``SHOP_SUBTYPE_ACTIVITIES`` potentials). ``leisure_subtype_split`` requires
    ``with_potentials``. OFF (default) is byte-identical.

    When ``leisure_visit_building_potential`` is also True (Task 5, issue #127)
    the ``leisure_visit`` subtype is REROUTED onto the dedicated residential
    candidate set: its offer column becomes ``VISIT_OFFER_COLUMN``
    ("offers_visit") instead of "offers_leisure", and its potential column
    becomes ``VISIT_POTENTIAL_COLUMN`` ("pot_visit") instead of "pot_leisure",
    so it only targets residential buildings appended by
    ``append_residential_visit_candidates`` (a "leisure_visit" offer with a
    non-positive ``pot_visit`` is dropped, mirroring the shop-subtype
    zero-skip). The other leisure subtypes are unaffected (still
    "offers_leisure" / "pot_leisure"). Requires ``leisure_subtype_split`` and
    ``with_potentials``; fails fast if ``pot_visit`` is absent from
    ``df_secondary`` (no silent fallback to ``pot_leisure``).

    When ``other_subtype_split`` is True (Task 4, issue #127) a building that
    offers "other" is emitted under the three internal errand/escort subtype
    activities (``OTHER_SUBTYPE_ACTIVITIES``: other_errand_short/long,
    other_escort) IN ADDITION TO the aggregate ``other`` activity -- kept so
    ``other_rest`` legs (which the decider deliberately never subtypes, see
    ``_build_other_subtype_decider``) still find a candidate. All three subtypes
    share the SAME ``pot_other`` value. ``other_subtype_split`` requires
    ``with_potentials``. OFF (default) is byte-identical.

    When ``escort_purpose`` is True (issue #201) the seven internal
    ``ESCORT_LOCATION_ACTIVITIES`` are emitted IN ADDITION TO the aggregate/
    subtype activities above, so the same building can be a candidate for both
    its normal purpose and the matching escort drop-off/pick-up. Three
    (``escort_edu_kindergarten/school/university``) target the dedicated
    education candidates from :func:`append_escort_candidates`
    (``pot_escort_edu``); ``escort_leisure`` / ``escort_other`` / ``escort_shop``
    reuse the plain aggregate offer/potential of their base purpose;
    ``escort_residential`` reuses the residential visit candidates
    (``ESCORT_RESIDENTIAL_OFFER_COLUMN`` / ``pot_visit``) and is dropped for a
    non-positive potential, mirroring the shop-subtype zero-skip.
    ``escort_purpose`` requires ``with_potentials`` (the escort placement needs
    the education/visit/aggregate potential columns).

    When ``srv_location_types`` is True (issue #262, Task 8) the leisure/other
    placement vocabulary becomes the SrV-2023 location CATEGORIES instead of the
    MiD distance subtypes, because with the SrV decider active the MiD subtype is
    only a distance label and never a placement activity (see
    ``_build_plans_df``). Concretely, and REGARDLESS of
    ``leisure_subtype_split`` / ``other_subtype_split`` (which then only drive
    the distance layers):

    * a leisure-offering row emits the aggregate ``"leisure"`` activity (the
      placement target of the ``leisure_misc`` category) PLUS one activity per
      ``SRV_LEISURE_CATEGORIES`` member it actually offers
      (``leisure_culture`` / ``leisure_gastronomy`` / ``leisure_sports`` at
      ``pot_<category>`` from the building categories; ``leisure_outdoor`` and
      the landuse share of culture/sports from the ``sec_lu_*`` grid points;
      ``leisure_visit`` at ``offers_visit`` / ``pot_visit`` on the residential
      candidates), each dropped for a non-positive potential exactly like the
      shop subtypes;
    * an ``other``-offering row emits the aggregate ``"other"`` activity (for
      ``other_misc``) plus ``errand_authority_medical`` / ``errand_service``
      where their potential is positive;
    * the MiD leisure subtypes and the three MiD other subtypes are NOT
      emitted (``leisure_visit`` survives only because it is ALSO an SrV
      category);
    * shop and escort emission is unchanged.

    ``srv_location_types`` requires ``with_potentials`` and fails fast when any
    ``offers_``/``pot_`` column of a placement category is missing from
    ``df_secondary`` -- a missing column means the candidate set was not built by
    the ``secondary_candidates`` stage's SrV branch, and silently skipping that
    category's offers would leave carla with no candidates for it (no silent
    fallback). OFF (default) is byte-identical, even on a candidate frame that
    already carries the category columns.
    """
    if shop_daily_split and not with_potentials:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] shop_daily_split requires "
            "with_potentials (the daily/non-daily split needs the per-subtype "
            "retail potential columns)."
        )
    if leisure_subtype_split and not with_potentials:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] leisure_subtype_split requires "
            "with_potentials (the leisure subtype placement needs the pot_leisure "
            "potential column)."
        )
    if other_subtype_split and not with_potentials:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] other_subtype_split requires "
            "with_potentials (the other subtype placement needs the pot_other "
            "potential column)."
        )
    if leisure_visit_building_potential and not leisure_subtype_split:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] leisure_visit_building_potential "
            "requires leisure_subtype_split (there is no 'leisure_visit' activity "
            "without the leisure subtype split)."
        )
    if leisure_visit_building_potential and VISIT_POTENTIAL_COLUMN not in df_secondary.columns:
        # Fail-fast (CLAUDE.md "Fallback transparency"): the flag promises a
        # dedicated residential potential; silently falling back to pot_leisure
        # here would hide a broken wiring (e.g. append_residential_visit_candidates
        # not called upstream) behind an apparently-working run.
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] leisure_visit_building_potential is ON "
            "but the locations frame has no '%s' column (residential visit candidates "
            "were not appended -- call append_residential_visit_candidates() on "
            "df_secondary before _build_locations_df, or disable "
            "leisure_visit_building_potential)." % VISIT_POTENTIAL_COLUMN
        )
    if escort_purpose and not with_potentials:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] escort_purpose requires "
            "with_potentials (the escort placement needs the education/visit/"
            "aggregate potential columns)."
        )
    if srv_location_types and not with_potentials:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] srv_location_types requires "
            "with_potentials (the SrV location-category placement needs the "
            "per-category pot_<category> columns)."
        )
    if srv_location_types:
        # Fail-fast on an incomplete candidate frame (same rationale as the
        # leisure_visit_building_potential check above): a missing category
        # column would otherwise silently remove that category's candidates.
        srv_required_columns = [
            column
            for category in SRV_PLACEMENT_CATEGORIES
            for column in (srv_category_offer_column(category),
                           srv_category_potential_column(category))
        ]
        srv_missing_columns = [
            column for column in dict.fromkeys(srv_required_columns)
            if column not in df_secondary.columns
        ]
        if srv_missing_columns:
            raise ValueError(
                "[braunschweig.secondary_chainsolvers] srv_location_types is ON but the "
                "locations frame has no %s column(s) (the SrV location-category candidates "
                "were not assembled -- run the braunschweig.synthesis.locations."
                "secondary_candidates stage with secondary_srv_location_types ON, or "
                "disable srv_location_types)." % srv_missing_columns
            )
    activities = []
    potentials = []
    # Activity emission order. With a split ON, the aggregate offer is either
    # REPLACED (shop, leisure -- every leg of that purpose gets a subtype) or
    # EXTENDED (other -- other_rest legs still need the plain "other" offer);
    # a purpose whose split is OFF keeps its single aggregate offer.
    shop_offer_specs = (
        (("shop_daily", "offers_shop"), ("shop_non_daily", "offers_shop"))
        if shop_daily_split else (("shop", "offers_shop"),)
    )
    # Issue #262: with the SrV categories owning placement, the MiD subtypes are
    # no longer placement activities at all -- the leisure/other vocabulary is
    # the aggregate purpose (for the ``*_misc`` categories) plus one activity per
    # drawable category. Checked FIRST so it overrides the MiD-subtype branches
    # below, which the same run also has ON (they still drive the distances).
    srv_category_offer_specs = tuple(
        (name, srv_category_offer_column(name)) for name in SRV_PLACEMENT_CATEGORIES
    ) if srv_location_types else ()
    if srv_location_types:
        leisure_offer_specs = (("leisure", "offers_leisure"),) + tuple(
            spec for spec in srv_category_offer_specs if spec[0] in SRV_LEISURE_CATEGORIES
        )
    elif leisure_subtype_split:
        leisure_offer_specs = tuple(
            (name, VISIT_OFFER_COLUMN if (leisure_visit_building_potential and name == "leisure_visit")
             else "offers_leisure")
            for name in LEISURE_SUBTYPE_ACTIVITIES
        )
    else:
        leisure_offer_specs = (("leisure", "offers_leisure"),)
    if srv_location_types:
        other_offer_specs = (("other", "offers_other"),) + tuple(
            spec for spec in srv_category_offer_specs if spec[0] in SRV_OTHER_CATEGORIES
        )
    elif other_subtype_split:
        other_offer_specs = tuple(
            (name, "offers_other") for name in OTHER_SUBTYPE_ACTIVITIES
        ) + (("other", "offers_other"),)
    else:
        other_offer_specs = (("other", "offers_other"),)
    escort_offer_specs = (
        (
            ("escort_edu_kindergarten", "offers_escort_edu_kindergarten"),
            ("escort_edu_school", "offers_escort_edu_school"),
            ("escort_edu_university", "offers_escort_edu_university"),
            ("escort_leisure", "offers_leisure"),
            ("escort_other", "offers_other"),
            ("escort_residential", ESCORT_RESIDENTIAL_OFFER_COLUMN),
            ("escort_shop", "offers_shop"),
        )
        if escort_purpose else ()
    )
    offer_specs = shop_offer_specs + leisure_offer_specs + other_offer_specs + escort_offer_specs
    # Per-activity potential column (potential_column_by_activity, shared with the
    # scorer spec): "leisure_visit" -> pot_visit ONLY when
    # leisure_visit_building_potential is ON (the OFF-path/default mapping in
    # _ACTIVITY_POTENTIAL_COLUMN stays leisure_visit -> pot_leisure, see
    # test_activity_potential_column_covers_all_subtype_activities); issue #262:
    # every drawable SrV category on its OWN potential (pot_<category>, or pot_visit
    # for "leisure_visit"), never on the shared aggregate the MiD subtypes use.
    column_by_activity = potential_column_by_activity(
        leisure_visit_building_potential=leisure_visit_building_potential,
        srv_location_types=srv_location_types)
    cols = ["offers_shop", "offers_leisure", "offers_other"]
    if escort_purpose:
        cols = cols + list(ESCORT_EDU_OFFER_BY_TYPE.values()) + [ESCORT_RESIDENTIAL_OFFER_COLUMN]
    if srv_location_types:
        cols = cols + [offer for _, offer in srv_category_offer_specs]
    if with_potentials:
        # Only require the potential columns actually consumed by the active
        # offer_specs, so a non-split path does not demand subtype potential
        # columns (byte-identical + no spurious KeyError on candidate frames
        # that carry only the aggregate potentials). Deduplicated (preserving
        # first-seen order) because the leisure/other subtypes intentionally
        # SHARE one potential column across several offer_specs entries --
        # selecting a duplicated column name from df_secondary would otherwise
        # yield a multi-column slice instead of a per-row scalar below.
        potential_cols = [column_by_activity[act] for act, _ in offer_specs]
        # "escort_residential" always maps to pot_visit (VISIT_POTENTIAL_COLUMN,
        # see the fixed _ACTIVITY_POTENTIAL_COLUMN entry above), but pot_visit is
        # only appended once append_residential_visit_candidates has actually run
        # -- escort_purpose alone does not guarantee it (append_escort_candidates
        # sets ESCORT_RESIDENTIAL_OFFER_COLUMN False on every row when the visit
        # machinery is off, so "escort_residential" is never offered and pot_visit
        # is never read in that case). Filtered to columns that actually exist so
        # escort_purpose stays usable without the residential visit machinery; a
        # column genuinely missing while its offer is True would still raise
        # inside the per-row loop below (fail loud, not silently wrong).
        cols = cols + [c for c in dict.fromkeys(potential_cols) if c in df_secondary.columns]
    if leisure_visit_building_potential:
        cols = cols + [VISIT_OFFER_COLUMN]
    cols = list(dict.fromkeys(cols))
    for _, row in df_secondary[cols].iterrows():
        acts, pots = [], []
        for act, offer in offer_specs:
            if not bool(row[offer]):
                continue
            if with_potentials:
                pot = float(row[column_by_activity[act]])
                # A shop subtype with a zero potential is not a candidate for
                # that subtype (the building has no daily / no non-daily retail
                # floor area); the same zero-skip applies to "leisure_visit"
                # once it is rerouted onto pot_visit (a row offering
                # "leisure_visit" with a non-positive residential potential is
                # not a real candidate). The aggregate shop/leisure/other
                # offers, and the remaining leisure/other subtypes (which
                # share one undifferentiated potential column), are kept
                # regardless of sign so the OFF path stays byte-identical.
                if shop_daily_split and act in SHOP_SUBTYPE_ACTIVITIES and pot <= 0.0:
                    continue
                if leisure_visit_building_potential and act == "leisure_visit" and pot <= 0.0:
                    continue
                if escort_purpose and act == "escort_residential" and pot <= 0.0:
                    continue
                # Issue #262: a row that advertises an SrV category without a
                # positive potential for it is not a candidate for that category
                # (e.g. a leisure building whose culture potential is zero).
                if srv_location_types and act in SRV_PLACEMENT_CATEGORIES and pot <= 0.0:
                    continue
                acts.append(act)
                pots.append(pot)
            else:
                acts.append(act)
        activities.append("; ".join(acts))
        if with_potentials:
            potentials.append("; ".join(str(p) for p in pots))

    # Vectorised coordinate access (GeoSeries.x/.y) instead of a per-geometry
    # Python lambda; produces the identical (n, 2) ordering as the candidate
    # set, so the resulting locations table is byte-identical.
    coords = np.column_stack((
        df_secondary.geometry.x.values,
        df_secondary.geometry.y.values,
    ))
    data = {
        "id": df_secondary["location_id"].astype(str).values,
        "x": coords[:, 0],
        "y": coords[:, 1],
        "activities": activities,
    }
    if with_potentials:
        data["potentials"] = potentials
    return pd.DataFrame(data)
