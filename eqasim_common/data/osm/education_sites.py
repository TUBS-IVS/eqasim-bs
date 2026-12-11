"""Education rules of the OSM location stage (issue #748).

The rules are stated once, in ADR-0229 (decision 1 "The rule" and the section "Every education
site is read"); this module implements them:

- ``classify_education_sites`` / ``flag_education_sites_with_buildings``: which site polygon
  contains an own building of its type and is counted once, and which site is kept because the
  building of its type inside it is typed otherwise by its amenity. Runs in the OSM stage on the
  polygons, before their geometry is replaced by the centroid.
- ``drop_sites_counted_once``: drops the flagged sites in the education stage and returns the
  counts that the stage writes to ``education_report.json``.
- ``education_types``: the education type of a feature, with ``amenity=childcare`` read as a
  kindergarten only when ``READ_ALL_SITES_SWITCH`` is on.
- ``duplicate_education_nodes``: the education nodes that duplicate a read way or relation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

#: Education types the rule applies to; equal to the type values of ``eqasim_common.locations.education``.
EDUCATION_TYPES = ("kindergarten", "school", "university")

#: Education type of a feature by its ``amenity`` tag, as before ADR-0229.
AMENITY_EDUCATION_TYPES = {
    "kindergarten": "kindergarten",
    "school": "school",
    "university": "university",
}

#: Amenity types added when ``READ_ALL_SITES_SWITCH`` is on: ``childcare`` (nurseries and day-care,
#: which includes Kindertagespflege) counts as kindergarten (owner decision 2026-12-10, ADR-0229).
READ_ALL_SITES_AMENITY_EDUCATION_TYPES = {"childcare": "kindergarten"}

#: Column of the OSM location frame that marks a site counted once (False for every non-education row).
FLAG_COLUMN = "education_site_with_buildings"

#: Column of the OSM location frame that marks a site kept because every building of its type inside
#: it is typed otherwise by its amenity (False for every non-education row; ADR-0229 decision 1).
KEPT_TYPED_OTHERWISE_COLUMN = "education_site_own_building_typed_otherwise"

#: Config switch read by ``eqasim_common.locations.education`` (default true).
SWITCH = "education_sites_counted_once"

#: Config switch (default true) declared by both the OSM stage and the education stage: retry a chunk
#: whose read fails without relations, read education nodes and read ``amenity=childcare`` as
#: kindergarten (ADR-0229 "Every education site is read"). False reproduces the earlier reading.
READ_ALL_SITES_SWITCH = "education_osm_read_all_sites"

#: Default of the OSM stage's config key ``education_node_duplicate_distance_meters`` (metres,
#: projected CRS); ASSUMPTION, see ADR-0229 decision 6.
NODE_DUPLICATE_DISTANCE_METERS = 50.0


def _tag(df, column: str) -> pd.Series:
    """The tag column as object values; an absent column (pyrosm omits empty tags) is all missing."""
    if column in df:
        return df[column].astype(object)
    return pd.Series([None] * len(df), index=df.index, dtype=object)


def amenity_education_types(read_all_sites: bool = True) -> dict:
    """Education type by ``amenity`` value; ``childcare`` is a kindergarten only with ``read_all_sites``."""
    types = dict(AMENITY_EDUCATION_TYPES)
    if read_all_sites:
        types.update(READ_ALL_SITES_AMENITY_EDUCATION_TYPES)
    return types


def education_types(df, read_all_sites: bool = True) -> pd.Series:
    """Education type per row (object values, None where none applies), index of ``df``.

    The ``building`` tag gives the type first and the ``amenity`` tag overrides it
    (``amenity_education_types``), the order ``eqasim_common.locations.education`` has always used.
    With ``read_all_sites`` false, ``amenity=childcare`` does not override, as before ADR-0229.
    """
    building = _tag(df, "building")
    amenity = _tag(df, "amenity")
    types = pd.Series([None] * len(df), index=df.index, dtype=object)
    for education_type in EDUCATION_TYPES:
        types[building == education_type] = education_type
    for amenity_value, education_type in amenity_education_types(read_all_sites).items():
        types[amenity == amenity_value] = education_type
    return types


def _is_polygonal(geometry) -> np.ndarray:
    return geometry.geom_type.isin(["Polygon", "MultiPolygon"]).to_numpy()


def _sites_containing(geometry, site_positions, building_positions) -> np.ndarray:
    """Positions of ``site_positions`` whose polygon contains the representative point of a building."""
    if len(site_positions) == 0 or len(building_positions) == 0:
        return np.zeros(0, dtype=int)
    building_points = geometry.iloc[building_positions].representative_point().reset_index(drop=True)
    # query(sites, "contains") pairs each site with the building points strictly inside it; the
    # representative point lies inside the building even for an L- or U-shaped footprint
    site_hits, _ = building_points.sindex.query(geometry.iloc[site_positions].values, predicate="contains")
    return site_positions[np.unique(site_hits)]


def classify_education_sites(df_polygons, read_all_sites: bool = True) -> pd.DataFrame:
    """The two boolean site columns of ADR-0229 decision 1 (index of ``df_polygons``).

    ``FLAG_COLUMN``: the site contains an own building of its type and is counted once.
    ``KEPT_TYPED_OTHERWISE_COLUMN``: the site contains a building whose ``building`` tag names its
    type, but every such building is typed otherwise by its amenity, so the site is kept.

    ``df_polygons`` holds the education features of ONE chunk with their original geometries (in a
    projected CRS) and the optional ``building`` and ``amenity`` tag columns; points and lines are
    neither sites nor own buildings. Only features of the same frame are compared, so a building in
    a neighbouring chunk never flags a site. ``read_all_sites`` selects the amenity types
    (``amenity_education_types``). Pure function: the frame is not modified.
    """
    flags = np.zeros(len(df_polygons), dtype=bool)
    kept_typed_otherwise = np.zeros(len(df_polygons), dtype=bool)

    if len(df_polygons) > 0:
        building = _tag(df_polygons, "building")
        amenity_type = _tag(df_polygons, "amenity").map(amenity_education_types(read_all_sites))
        feature_type = education_types(df_polygons, read_all_sites)
        geometry = df_polygons.geometry
        polygonal = _is_polygonal(geometry)

        for education_type in EDUCATION_TYPES:
            site_positions = np.flatnonzero(
                polygonal & ((amenity_type == education_type) & (building != education_type)).to_numpy())
            named_positions = np.flatnonzero(polygonal & (building == education_type).to_numpy())
            own_positions = np.flatnonzero(
                polygonal & ((building == education_type) & (feature_type == education_type)).to_numpy())

            flagged = _sites_containing(geometry, site_positions, own_positions)
            flags[flagged] = True
            named = _sites_containing(geometry, site_positions, named_positions)
            kept_typed_otherwise[np.setdiff1d(named, flagged)] = True

    return pd.DataFrame({FLAG_COLUMN: flags, KEPT_TYPED_OTHERWISE_COLUMN: kept_typed_otherwise},
                        index=df_polygons.index)


def flag_education_sites_with_buildings(df_polygons, read_all_sites: bool = True) -> pd.Series:
    """Boolean Series (index of ``df_polygons``): the site contains an own building of its type.

    The ``FLAG_COLUMN`` of ``classify_education_sites``.
    """
    return classify_education_sites(df_polygons, read_all_sites)[FLAG_COLUMN]


def duplicate_education_nodes(df_nodes, df_features,
                              distance_meters: float = NODE_DUPLICATE_DISTANCE_METERS) -> pd.Series:
    """Boolean Series (index of ``df_nodes``): the node duplicates a read feature of its type.

    ``df_nodes`` are the education nodes of one chunk, ``df_features`` the ways and relations read
    from the same chunk (may be None or empty), both in the same projected CRS. A node is a
    duplicate when a feature of the same education type (``education_types``) lies within
    ``distance_meters`` of it (0 when the node lies inside the feature's polygon).
    """
    duplicates = np.zeros(len(df_nodes), dtype=bool)
    if len(df_nodes) == 0 or df_features is None or len(df_features) == 0:
        return pd.Series(duplicates, index=df_nodes.index)

    node_types = education_types(df_nodes).to_numpy()
    feature_types = education_types(df_features).to_numpy()

    for education_type in EDUCATION_TYPES:
        node_positions = np.flatnonzero(node_types == education_type)
        feature_positions = np.flatnonzero(feature_types == education_type)
        if len(node_positions) == 0 or len(feature_positions) == 0:
            continue

        features = df_features.geometry.iloc[feature_positions].reset_index(drop=True)
        nodes = df_nodes.geometry.iloc[node_positions]
        node_hits, _ = features.sindex.query(nodes.values, predicate="dwithin", distance=distance_meters)
        duplicates[node_positions[np.unique(node_hits)]] = True

    return pd.Series(duplicates, index=df_nodes.index)


def _empty_counts() -> dict:
    return {"rows_before": 0, "dropped_site_polygons": 0, "weight_before": 0.0,
            "dropped_weight": 0.0, "dropped_weight_share": 0.0,
            "kept_sites_own_building_typed_otherwise": 0}


def _counts(rows_before: int, dropped: int, weight_before: float, dropped_weight: float,
            kept_typed_otherwise: int) -> dict:
    return {"rows_before": int(rows_before), "dropped_site_polygons": int(dropped),
            "weight_before": float(weight_before), "dropped_weight": float(dropped_weight),
            "dropped_weight_share": float(dropped_weight / weight_before) if weight_before > 0 else 0.0,
            "kept_sites_own_building_typed_otherwise": int(kept_typed_otherwise)}


def drop_sites_counted_once(df_education: pd.DataFrame, enabled: bool):
    """Drop the flagged site rows; return ``(frame, report)``.

    ``df_education`` holds the typed OSM education rows (columns ``education_type``, ``weight`` and,
    when ``enabled``, ``FLAG_COLUMN`` and ``KEPT_TYPED_OTHERWISE_COLUMN``). The report gives per
    education type and in total the rows and weight before the drop, the dropped site polygons and
    their weight, the dropped share of the weight (dropped weight / weight before the drop) and the
    sites kept because the building of their type inside them is typed otherwise. With ``enabled``
    false the frame is returned unchanged and every count is zero, so the off path moves no counter.
    """
    report = {"switch": SWITCH, "enabled": bool(enabled), "adr": "ADR-0229",
              "by_education_type": {}, "total": _empty_counts()}

    if not enabled:
        report["by_education_type"] = {education_type: _empty_counts() for education_type in EDUCATION_TYPES}
        return df_education, report

    for column in (FLAG_COLUMN, KEPT_TYPED_OTHERWISE_COLUMN):
        if column not in df_education:
            raise RuntimeError(
                "eqasim_common.locations.education: the OSM location frame has no '%s' column, which "
                "eqasim_common.data.osm.locations writes for the rule of ADR-0229; rerun that stage, or "
                "set %s: false to keep every site polygon." % (column, SWITCH))

    flagged = df_education[FLAG_COLUMN].fillna(False).astype(bool)
    kept = df_education[KEPT_TYPED_OTHERWISE_COLUMN].fillna(False).astype(bool)
    education_type = df_education["education_type"].astype(object)
    weight = df_education["weight"].astype(float)

    for type_name in EDUCATION_TYPES:
        of_type = education_type == type_name
        report["by_education_type"][type_name] = _counts(
            of_type.sum(), (of_type & flagged).sum(), weight[of_type].sum(), weight[of_type & flagged].sum(),
            (of_type & kept).sum())
    report["total"] = _counts(len(df_education), flagged.sum(), weight.sum(), weight[flagged].sum(), kept.sum())

    return df_education[~flagged].copy(), report
