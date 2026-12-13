"""Spatial units of the indicators: study area, district, municipality, 1 km INSPIRE grid.

Coordinates of the run archive are in the model CRS (EPSG:25832, ETRS89 / UTM 32N; the archive's
config says ``Atlantis``, see ADR-0209). The 1 km grid is the INSPIRE / Zensus 2022 grid in
EPSG:3035 (LAEA Europe); its cell id names the south-west corner in metres,
``CRS3035RES1000mN<north>E<east>``, the convention ``braunschweig.popsim.cells`` parses. Using the
official grid lets every grid indicator join Zensus 2022 tables and partner data directly.

A point inside no municipality polygon is NOT moved to the nearest one: it gets
``UNASSIGNED`` and is counted (the rate goes to the stage report and is warned about above
``indicators_max_unassigned_share``).

Optional zone system ``settlement_type`` (off unless a layer is configured): the settlement types
of the TOPOI method (Carlow et al. 2022). A settlement unit is a polygon of merged building
footprints, not an administrative area; each unit carries one type label from a clustering, which
cannot be recomputed here, so the layer is an INPUT of the stage and none is shipped or guessed.
A point inside a unit gets the unit's type id; a point inside no unit gets the explicit class
``OUTSIDE_SETTLEMENT_UNITS`` (never dropped, never moved to the nearest unit); a point outside the
municipality union is ``UNASSIGNED`` here too (territorial principle). The area of a type is the
summed area of its units clipped to the municipality union; the outside class has no area, so it
gets no row of an area-based indicator (:func:`has_area`).
"""
from __future__ import annotations

import os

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

#: Optional zone system of the TOPOI settlement types; present only when a layer is configured.
SETTLEMENT_TYPE_SYSTEM = "settlement_type"
#: Class of a point inside the municipality union but inside no settlement unit.
OUTSIDE_SETTLEMENT_UNITS = "outside_settlement_units"
#: Type ids a layer may not use: the class names of the zone system, and texts pandas reads back as a
#: missing value from the long table unless the reader sets keep_default_na=False.
_RESERVED_TYPE_IDS = (UNASSIGNED, OUTSIDE_SETTLEMENT_UNITS, "", "NA", "N/A", "NaN", "nan", "NULL", "null", "None",
                      "<NA>", "#N/A", "n/a", "-nan", "-NaN", "1.#QNAN", "-1.#QNAN", "#NA", "1.#IND",
                      "-1.#IND", "#N/A N/A")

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


def has_area(zone_id: str) -> bool:
    """Whether a zone has a land area; only the class outside every settlement unit has none.

    The one rule for area-based values (densities): a zone without an area gets no row, never a
    NaN value or a substitute area.
    """
    return str(zone_id) != OUTSIDE_SETTLEMENT_UNITS


def active_zone_systems(settlement_units_on: bool) -> list:
    """The zone systems of a run: the fixed ones, plus ``settlement_type`` when a layer is given."""
    return [*ZONE_SYSTEMS, *([SETTLEMENT_TYPE_SYSTEM] if settlement_units_on else [])]


def _type_ids_as_text(values: pd.Series) -> pd.Series:
    """Type ids as text; integral numbers lose a ".0" a float column would give them."""
    if pd.api.types.is_numeric_dtype(values) and np.all(np.mod(values.to_numpy(dtype=float), 1.0) == 0.0):
        return values.astype(np.int64).astype(str)
    return values.astype(str).str.strip()


def read_settlement_units(path, type_column: str, layer_name=None) -> tuple:
    """Settlement unit polygons in the model CRS with their type id, and the reading counts.

    Validates the layer and fails early: the path exists; one layer, or ``layer_name``, is read;
    it has a CRS (reprojected to ``MODEL_CRS``), the column ``type_column``, only polygonal and
    non-empty geometries and no missing type id; a type id must not collide with the class names
    ``UNASSIGNED`` and ``OUTSIDE_SETTLEMENT_UNITS``. Invalid polygons (self-touching rings are
    common in merged footprints) are repaired with ``make_valid`` and counted.

    Returns ``(units, counts)``: ``units`` has the columns ``settlement_type`` (text) and
    ``geometry``; ``counts`` holds ``units``, ``types`` and ``invalid_geometries_repaired``.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"indicators_settlement_units_path: {path} does not exist")
    if not type_column:
        raise ValueError("indicators_settlement_units_type_column must name the column of the settlement type id "
                         "when indicators_settlement_units_path is set")
    layers = gpd.list_layers(path)
    if layer_name is None and len(layers) != 1:
        raise ValueError(f"{path} holds {len(layers)} layers {list(layers['name'])}; name the settlement unit "
                         "layer in indicators_settlement_units_layer_name")
    if layer_name is not None and layer_name not in set(layers["name"]):
        raise ValueError(f"{path} has no layer {layer_name!r} (indicators_settlement_units_layer_name); layers: "
                         f"{list(layers['name'])}")
    frame = gpd.read_file(path, layer=layer_name)
    label = f"settlement unit layer {path}" + (f" (layer {layer_name})" if layer_name else "")
    if frame.empty:
        raise ValueError(f"{label} holds no feature")
    if frame.crs is None:
        raise ValueError(f"{label} carries no CRS; a point-in-polygon join against the model CRS {MODEL_CRS} "
                         "would be meaningless")
    if type_column not in frame.columns:
        raise ValueError(f"{label} has no column {type_column!r} (indicators_settlement_units_type_column); "
                         f"columns: {[c for c in frame.columns if c != 'geometry']}")
    empty = frame.geometry.isna() | frame.geometry.is_empty
    if empty.any():
        raise ValueError(f"{label}: {int(empty.sum())} features have no geometry")
    not_polygonal = ~frame.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
    if not_polygonal.any():
        raise ValueError(f"{label}: {int(not_polygonal.sum())} features are not polygons "
                         f"({sorted(set(frame.geometry.geom_type[not_polygonal]))})")
    missing = frame[type_column].isna()
    if missing.any():
        raise ValueError(f"{label}: {int(missing.sum())} settlement units have no type id in {type_column!r}")
    units = gpd.GeoDataFrame({SETTLEMENT_TYPE_SYSTEM: _type_ids_as_text(frame[type_column]).to_numpy()},
                             geometry=frame.geometry.to_crs(MODEL_CRS).to_numpy(), crs=MODEL_CRS)
    reserved = set(_RESERVED_TYPE_IDS) & set(units[SETTLEMENT_TYPE_SYSTEM])
    if reserved:
        raise ValueError(f"{label}: type ids {sorted(reserved)} collide with the class names of the zone system or "
                         "read as missing values in a CSV reader")
    invalid = ~units.geometry.is_valid
    if invalid.any():
        # make_valid can return a GeometryCollection with line or point parts; buffer(0) keeps the
        # polygonal part only, so a point on a former line part does not count as inside the unit.
        units.loc[invalid, "geometry"] = units.geometry[invalid].make_valid().buffer(0)
    counts = {"units": int(len(units)), "types": int(units[SETTLEMENT_TYPE_SYSTEM].nunique()),
              "invalid_geometries_repaired": int(invalid.sum())}
    return units, counts


def settlement_types_of_points(x, y, units: gpd.GeoDataFrame, inside_territory) -> tuple:
    """Settlement type of every point, and the number of points that lie in more than one unit.

    A point on a unit's boundary counts as inside it (predicate ``intersects``). A point in
    several (overlapping) units takes the first unit of the layer; such points are counted, since
    overlapping units of different types mean a defective layer. Points outside the territory
    (``inside_territory`` false) are ``UNASSIGNED``.
    """
    points = gpd.GeoDataFrame(
        {"_order": np.arange(len(x))},
        geometry=gpd.points_from_xy(np.asarray(x, dtype=float), np.asarray(y, dtype=float)), crs=MODEL_CRS)
    joined = gpd.sjoin(points, units[[SETTLEMENT_TYPE_SYSTEM, "geometry"]], how="left", predicate="intersects")
    in_several = int(joined.loc[joined["_order"].duplicated(), "_order"].nunique())
    joined = joined.sort_values(["_order", "index_right"]).drop_duplicates("_order")
    types = joined[SETTLEMENT_TYPE_SYSTEM].fillna(OUTSIDE_SETTLEMENT_UNITS).to_numpy(dtype=object)
    types = np.where(np.asarray(inside_territory, dtype=bool), types, UNASSIGNED)
    return types, in_several


def settlement_type_areas_km2(units: gpd.GeoDataFrame, municipalities: gpd.GeoDataFrame) -> tuple:
    """Area in km2 per settlement type, units clipped to the municipality union, and the number of
    units with no area inside it (wholly outside or only touching its border). The units of a type
    are dissolved first, so an overlap of two units of one type counts once. A type whose units
    all lie outside gets no area entry."""
    clipped = gpd.clip(units, municipalities[["geometry"]])
    units_inside = int((clipped.geometry.area > 0).sum())
    dissolved = clipped[clipped.geometry.area > 0].dissolve(by=SETTLEMENT_TYPE_SYSTEM)
    areas = {(SETTLEMENT_TYPE_SYSTEM, str(zone_id)): float(area) / 1e6
             for zone_id, area in dissolved.geometry.area.items() if area > 0}
    return areas, int(len(units) - units_inside)
