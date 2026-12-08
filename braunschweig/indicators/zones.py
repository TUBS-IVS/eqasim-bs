"""Spatial units of the indicators: study area, district, municipality, 1 km INSPIRE grid.

Coordinates of the run archive are in the model CRS (EPSG:25832, ETRS89 / UTM 32N; the archive's
config says ``Atlantis``, see ADR-0209). The 1 km grid is the INSPIRE / Zensus 2022 grid in
EPSG:3035 (LAEA Europe); its cell id names the south-west corner in metres,
``CRS3035RES1000mN<north>E<east>``, the convention ``braunschweig.popsim.cells`` parses. Using the
official grid lets every grid indicator join Zensus 2022 tables and partner data directly.

A point inside no municipality polygon is NOT moved to the nearest one: it gets
``UNASSIGNED`` and is counted (the rate goes to the stage report and is warned about above
``indicators_max_unassigned_share``).
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer

from braunschweig.data.bbsr import regiostar as _regiostar

MODEL_CRS = "EPSG:25832"
GRID_CRS = "EPSG:3035"
GRID_CELL_METERS = 1000
UNASSIGNED = "unassigned"
STUDY_AREA_ID = "study_area"

ZONE_SYSTEMS = ("study_area", "kreis", "gemeinde", "grid_1km", "regiostar7")

_TO_GRID = Transformer.from_crs(MODEL_CRS, GRID_CRS, always_xy=True)


def grid_cell_ids(x_model, y_model) -> np.ndarray:
    """INSPIRE 1 km cell ids for points in the model CRS."""
    east, north = _TO_GRID.transform(np.asarray(x_model, dtype=float), np.asarray(y_model, dtype=float))
    east_corner = (np.floor(east / GRID_CELL_METERS) * GRID_CELL_METERS).astype(np.int64)
    north_corner = (np.floor(north / GRID_CELL_METERS) * GRID_CELL_METERS).astype(np.int64)
    return np.array([f"CRS3035RES1000mN{n}E{e}" for n, e in zip(north_corner, east_corner)], dtype=object)


def grid_cell_area_km2() -> float:
    return (GRID_CELL_METERS / 1000.0) ** 2


def build_municipalities(polygons: gpd.GeoDataFrame, regiostar: pd.DataFrame) -> gpd.GeoDataFrame:
    """Municipality polygons with district key, RegioStaR-7 type and land area.

    ``polygons`` needs ``commune_id`` (12-digit ARS or 8-digit AGS; keyed on the AGS) and a geometry; ``regiostar`` the frame of
    ``braunschweig.data.bbsr.regiostar``. A municipality without a RegioStaR type raises: the
    type is an indicator of its own and a missing one would silently drop the municipality from
    every RegioStaR breakdown.
    """
    if polygons.crs is None:
        raise ValueError("municipality polygons carry no CRS")
    frame = polygons[["commune_id", "geometry"]].to_crs(MODEL_CRS).copy()
    # data.spatial.municipalities carries the 12-digit ARS, the RegioStaR table the 8-digit AGS.
    frame["commune_id"] = frame["commune_id"].astype(str).map(_regiostar.ars_to_ags8).str.zfill(8)
    frame = frame.dissolve(by="commune_id").reset_index()
    types = regiostar[["commune_id", "regiostar7"]].copy()
    types["commune_id"] = types["commune_id"].astype(str).str.zfill(8)
    frame = frame.merge(types, on="commune_id", how="left")
    missing = frame.loc[frame["regiostar7"].isna(), "commune_id"].tolist()
    if missing:
        raise ValueError(f"{len(missing)} municipalities have no RegioStaR-7 type: {missing[:10]}")
    frame["kreis"] = frame["commune_id"].str[:5]
    frame["regiostar7"] = frame["regiostar7"].astype(int).astype(str)
    frame["area_km2"] = frame.geometry.area / 1e6
    return frame


def assign_points(x, y, municipalities: gpd.GeoDataFrame) -> pd.DataFrame:
    """Zone of every point in every zone system; index follows the input order."""
    points = gpd.GeoDataFrame(
        {"_order": np.arange(len(x))},
        geometry=gpd.points_from_xy(np.asarray(x, dtype=float), np.asarray(y, dtype=float)), crs=MODEL_CRS)
    joined = gpd.sjoin(points, municipalities[["commune_id", "kreis", "regiostar7", "geometry"]],
                       how="left", predicate="within")
    # A point on a shared border falls "within" no polygon or (rarely) in two: keep the first.
    joined = joined.sort_values("_order").drop_duplicates("_order")
    zones = pd.DataFrame({
        # The study area is the union of the municipalities (territorial principle): a point in no
        # polygon is outside it in every zone system, the study area included.
        "study_area": np.where(joined["commune_id"].isna(), UNASSIGNED, STUDY_AREA_ID),
        "gemeinde": joined["commune_id"].fillna(UNASSIGNED).to_numpy(),
        "kreis": joined["kreis"].fillna(UNASSIGNED).to_numpy(),
        "regiostar7": joined["regiostar7"].fillna(UNASSIGNED).to_numpy(),
        # The grid is territorial as well: a cell id only for a point inside the municipality union.
        "grid_1km": np.where(joined["commune_id"].isna(), UNASSIGNED, grid_cell_ids(x, y)),
    })
    return zones


def zone_areas_km2(municipalities: gpd.GeoDataFrame) -> dict:
    """Land area in km2 per (zone system, zone id) for the polygon-based systems."""
    areas = {("study_area", STUDY_AREA_ID): float(municipalities["area_km2"].sum())}
    for system, column in (("gemeinde", "commune_id"), ("kreis", "kreis"), ("regiostar7", "regiostar7")):
        for zone_id, area in municipalities.groupby(column)["area_km2"].sum().items():
            areas[(system, str(zone_id))] = float(area)
    return areas


def area_km2(system: str, zone_id: str, areas: dict) -> float:
    if system == "grid_1km":
        return grid_cell_area_km2()
    return areas.get((system, zone_id), np.nan)
