"""Count an OSM education site once when its own buildings are present (ADR-0228, issue #748).

OSM maps an education facility either as its buildings (``building=kindergarten``), as its
grounds (``amenity=kindergarten`` on the site polygon), or as both. The education filter of
``eqasim_common.data.osm.locations`` reads all of them, and ``eqasim_common.locations.education``
weights each feature by area x floors, so a facility mapped both ways was counted twice and its
grounds, the larger polygon, dominated its weight.

The rule, for each education type T (``EDUCATION_TYPES``):

- a feature is a **site** of type T when ``amenity == T`` and its ``building`` tag is not T;
- a feature is an **own building** of type T when ``building == T`` (the building tag itself
  names the type; ``building=yes`` with an education amenity is a site, not an own building);
- a site is **flagged** when its polygon contains the representative point of at least one own
  building of the same type from the same OSM chunk (one chunk is one municipality).

``flag_education_sites_with_buildings`` runs in the OSM stage on the polygons, before their
geometry is replaced by the centroid; ``drop_sites_counted_once`` runs in the education stage and
returns the counts that the stage writes to ``education_report.json``. A site without own
buildings keeps its area-based weight (known limitation, ADR-0228).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

#: Education types the rule applies to; equal to the type values of ``eqasim_common.locations.education``.
EDUCATION_TYPES = ("kindergarten", "school", "university")

#: Column of the OSM location frame that marks a site counted once (False for every non-education row).
FLAG_COLUMN = "education_site_with_buildings"

#: Config switch read by ``eqasim_common.locations.education`` (default true).
SWITCH = "education_sites_counted_once"


def _tag(df, column: str) -> pd.Series:
    """The tag column as object values; an absent column (pyrosm omits empty tags) is all missing."""
    if column in df:
        return df[column].astype(object)
    return pd.Series([None] * len(df), index=df.index, dtype=object)


def flag_education_sites_with_buildings(df_polygons) -> pd.Series:
    """Boolean Series (index of ``df_polygons``): the site contains an own building of its type.

    ``df_polygons`` holds the education features of ONE chunk with their original geometries
    (polygons, in a projected CRS) and the optional ``building`` and ``amenity`` tag columns. Only
    features of the same frame are compared, so a building in a neighbouring chunk never flags a
    site. Pure function: the frame is not modified.
    """
    flags = np.zeros(len(df_polygons), dtype=bool)
    if len(df_polygons) == 0:
        return pd.Series(flags, index=df_polygons.index, name=FLAG_COLUMN)

    building = _tag(df_polygons, "building")
    amenity = _tag(df_polygons, "amenity")
    geometry = df_polygons.geometry

    for education_type in EDUCATION_TYPES:
        site_positions = np.flatnonzero(((amenity == education_type) & (building != education_type)).to_numpy())
        own_positions = np.flatnonzero((building == education_type).to_numpy())
        if len(site_positions) == 0 or len(own_positions) == 0:
            continue

        own_points = geometry.iloc[own_positions].representative_point().reset_index(drop=True)
        sites = geometry.iloc[site_positions]
        # query(sites, "contains") pairs each site with the own-building points strictly inside it
        site_hits, _ = own_points.sindex.query(sites.values, predicate="contains")
        flags[site_positions[np.unique(site_hits)]] = True

    return pd.Series(flags, index=df_polygons.index, name=FLAG_COLUMN)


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
    report = {"switch": SWITCH, "enabled": bool(enabled), "adr": "ADR-0228",
              "by_education_type": {}, "total": _empty_counts()}

    if not enabled:
        report["by_education_type"] = {education_type: _empty_counts() for education_type in EDUCATION_TYPES}
        return df_education, report

    if FLAG_COLUMN not in df_education:
        raise RuntimeError(
            "eqasim_common.locations.education: the OSM location frame has no '%s' column, which "
            "eqasim_common.data.osm.locations writes for the rule of ADR-0228; rerun that stage, or set "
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
