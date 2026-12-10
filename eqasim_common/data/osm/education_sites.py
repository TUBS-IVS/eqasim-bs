"""Education rules of the OSM location stage (ADR-0229, issue #748).

**Sites counted once.** OSM maps an education facility either as its buildings
(``building=kindergarten``), as its grounds (``amenity=kindergarten`` on the site polygon), or as
both. The education filter of ``eqasim_common.data.osm.locations`` reads all of them, and
``eqasim_common.locations.education`` weights each feature by area x floors, so a facility mapped
both ways was counted twice and its grounds, the larger polygon, dominated its weight. The rule,
for each education type T (``EDUCATION_TYPES``):

- a feature is a **site** of type T when it is a polygon, its ``amenity`` maps to T
  (``AMENITY_EDUCATION_TYPES``: ``childcare`` counts as kindergarten) and its ``building`` tag is
  not T;
- a feature is an **own building** of type T when it is a polygon and ``building == T`` (the
  building tag itself names the type; ``building=yes`` with an education amenity is a site, not an
  own building);
- a site is **flagged** when it contains the representative point of at least one own building
  of the same type from the same OSM chunk (one chunk is one municipality).

A node (point) is never a site and never an own building. ``flag_education_sites_with_buildings``
runs in the OSM stage on the polygons, before their geometry is replaced by the centroid;
``drop_sites_counted_once`` runs in the education stage and returns the counts that the stage
writes to ``education_report.json``. A site without own buildings keeps its area-based weight
(known limitation, ADR-0229).

**Nodes.** Education features mapped as nodes are read too; ``duplicate_education_nodes`` marks a
node that lies within ``NODE_DUPLICATE_DISTANCE_METERS`` of a read way or relation of the same
education type, which is taken to be the same establishment mapped twice.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

#: Education types the rule applies to; equal to the type values of ``eqasim_common.locations.education``.
EDUCATION_TYPES = ("kindergarten", "school", "university")

#: Education type of a feature by its ``amenity`` tag. ``childcare`` (nurseries and day-care, which
#: includes Kindertagespflege) counts as kindergarten (owner decision 2026-12-10, ADR-0229).
AMENITY_EDUCATION_TYPES = {
    "kindergarten": "kindergarten",
    "school": "school",
    "university": "university",
    "childcare": "kindergarten",
}

#: Column of the OSM location frame that marks a site counted once (False for every non-education row).
FLAG_COLUMN = "education_site_with_buildings"

#: Config switch read by ``eqasim_common.locations.education`` (default true).
SWITCH = "education_sites_counted_once"

#: ASSUMPTION (ADR-0229): a node within this distance (metres, projected CRS) of a read way or
#: relation of the same education type is the same establishment mapped twice and is not read.
NODE_DUPLICATE_DISTANCE_METERS = 50.0


def _tag(df, column: str) -> pd.Series:
    """The tag column as object values; an absent column (pyrosm omits empty tags) is all missing."""
    if column in df:
        return df[column].astype(object)
    return pd.Series([None] * len(df), index=df.index, dtype=object)


def education_types(df) -> pd.Series:
    """Education type per row (object values, None where none applies), index of ``df``.

    The ``building`` tag gives the type first and the ``amenity`` tag overrides it
    (``AMENITY_EDUCATION_TYPES``), the order ``eqasim_common.locations.education`` has always used.
    """
    building = _tag(df, "building")
    amenity = _tag(df, "amenity")
    types = pd.Series([None] * len(df), index=df.index, dtype=object)
    for education_type in EDUCATION_TYPES:
        types[building == education_type] = education_type
    for amenity_value, education_type in AMENITY_EDUCATION_TYPES.items():
        types[amenity == amenity_value] = education_type
    return types


def _is_polygonal(geometry) -> np.ndarray:
    return geometry.geom_type.isin(["Polygon", "MultiPolygon"]).to_numpy()


def flag_education_sites_with_buildings(df_polygons) -> pd.Series:
    """Boolean Series (index of ``df_polygons``): the site contains an own building of its type.

    ``df_polygons`` holds the education features of ONE chunk with their original geometries (in a
    projected CRS) and the optional ``building`` and ``amenity`` tag columns; points and lines are
    neither sites nor own buildings. Only features of the same frame are compared, so a building in
    a neighbouring chunk never flags a site. Pure function: the frame is not modified.
    """
    flags = np.zeros(len(df_polygons), dtype=bool)
    if len(df_polygons) == 0:
        return pd.Series(flags, index=df_polygons.index, name=FLAG_COLUMN)

    building = _tag(df_polygons, "building")
    amenity_type = _tag(df_polygons, "amenity").map(AMENITY_EDUCATION_TYPES)
    geometry = df_polygons.geometry
    polygonal = _is_polygonal(geometry)

    for education_type in EDUCATION_TYPES:
        site_positions = np.flatnonzero(
            polygonal & ((amenity_type == education_type) & (building != education_type)).to_numpy())
        own_positions = np.flatnonzero(polygonal & (building == education_type).to_numpy())
        if len(site_positions) == 0 or len(own_positions) == 0:
            continue

        own_points = geometry.iloc[own_positions].representative_point().reset_index(drop=True)
        sites = geometry.iloc[site_positions]
        # query(sites, "contains") pairs each site with the own-building points strictly inside it
        site_hits, _ = own_points.sindex.query(sites.values, predicate="contains")
        flags[site_positions[np.unique(site_hits)]] = True

    return pd.Series(flags, index=df_polygons.index, name=FLAG_COLUMN)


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
            "dropped_weight": 0.0, "dropped_weight_share": 0.0}


def _counts(rows_before: int, dropped: int, weight_before: float, dropped_weight: float) -> dict:
    return {"rows_before": int(rows_before), "dropped_site_polygons": int(dropped),
            "weight_before": float(weight_before), "dropped_weight": float(dropped_weight),
            "dropped_weight_share": float(dropped_weight / weight_before) if weight_before > 0 else 0.0}


def drop_sites_counted_once(df_education: pd.DataFrame, enabled: bool):
    """Drop the flagged site rows; return ``(frame, report)``.

    ``df_education`` holds the typed OSM education rows (columns ``education_type``, ``weight`` and,
    when ``enabled``, ``FLAG_COLUMN``). The report gives per education type and in total the rows
    and weight before the drop, the dropped site polygons and their weight, and the dropped share
    of the weight (dropped weight / weight before the drop). With ``enabled`` false the frame is
    returned unchanged and every count is zero, so the off path moves no counter.
    """
    report = {"switch": SWITCH, "enabled": bool(enabled), "adr": "ADR-0229",
              "by_education_type": {}, "total": _empty_counts()}

    if not enabled:
        report["by_education_type"] = {education_type: _empty_counts() for education_type in EDUCATION_TYPES}
        return df_education, report

    if FLAG_COLUMN not in df_education:
        raise RuntimeError(
            "eqasim_common.locations.education: the OSM location frame has no '%s' column, which "
            "eqasim_common.data.osm.locations writes for the rule of ADR-0229; rerun that stage, or set "
            "%s: false to keep every site polygon." % (FLAG_COLUMN, SWITCH))

    flagged = df_education[FLAG_COLUMN].fillna(False).astype(bool)
    education_type = df_education["education_type"].astype(object)
    weight = df_education["weight"].astype(float)

    for type_name in EDUCATION_TYPES:
        of_type = education_type == type_name
        report["by_education_type"][type_name] = _counts(
            of_type.sum(), (of_type & flagged).sum(), weight[of_type].sum(), weight[of_type & flagged].sum())
    report["total"] = _counts(len(df_education), flagged.sum(), weight.sum(), weight[flagged].sum())

    return df_education[~flagged].copy(), report
