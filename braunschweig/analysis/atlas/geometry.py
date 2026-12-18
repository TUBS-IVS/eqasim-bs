"""Geometry of the results page: projection to the map viewBox, SVG path strings, basemap and links.

Everything is projected in Python (EPSG:25832 metres to drawing units, y flipped, simplified with a
stated tolerance, rounded), so the page needs no projection library and draws path strings only.
The basemap is orientation, not data: forest and water from the land-use layer, motorways from the
network of the run archive.
"""
from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import wkt
from shapely.geometry import MultiPolygon, Polygon

LOGGER = logging.getLogger(__name__)


class Projector:
    """EPSG:25832 metres -> drawing units of a viewBox ``0 0 width height`` (north up)."""

    def __init__(self, bounds: tuple, view_width: float, padding_meters: float, decimals: int):
        minx, miny, maxx, maxy = bounds
        self.minx, self.maxy = minx - padding_meters, maxy + padding_meters
        span_x = (maxx + padding_meters) - self.minx
        self.scale = view_width / span_x
        self.width = view_width
        self.height = round((self.maxy - (miny - padding_meters)) * self.scale, decimals)
        self.decimals = decimals

    @property
    def metres_per_unit(self) -> float:
        return 1.0 / self.scale

    def xy(self, x: float, y: float) -> tuple:
        return (round((x - self.minx) * self.scale, self.decimals), round((self.maxy - y) * self.scale, self.decimals))

    def _ring(self, coords) -> str:
        points = []
        for x, y in coords:
            px, py = self.xy(x, y)
            point = f"{px:g} {py:g}"
            if not points or points[-1] != point:
                points.append(point)
        return "M" + "L".join(points) + "Z" if len(points) > 2 else ""

    def polygon_path(self, geometry, tolerance_meters: float) -> str:
        simplified = geometry.simplify(tolerance_meters, preserve_topology=True)
        polygons = [simplified] if isinstance(simplified, Polygon) else list(getattr(simplified, "geoms", []))
        parts = []
        for polygon in polygons:
            if not isinstance(polygon, Polygon) or polygon.is_empty:
                continue
            parts.append(self._ring(polygon.exterior.coords))
            parts.extend(self._ring(interior.coords) for interior in polygon.interiors)
        return "".join(parts)

    def segment_path(self, x1, y1, x2, y2) -> str:
        a, b = self.xy(x1, y1), self.xy(x2, y2)
        return f"M{a[0]:g} {a[1]:g}L{b[0]:g} {b[1]:g}"


def municipality_layer(gemeinden: gpd.GeoDataFrame, projector: Projector, tolerance_meters: float) -> list:
    """Per municipality: id, name, district, SVG path and the label point (representative point)."""
    rows = []
    for _, row in gemeinden.sort_values("commune_id").iterrows():
        point = row.geometry.representative_point()
        cx, cy = projector.xy(point.x, point.y)
        rows.append({"id": row["commune_id"], "name": row["name"], "kreis": row["commune_id"][:5],
                     "d": projector.polygon_path(row.geometry, tolerance_meters), "cx": cx, "cy": cy})
    return rows


def district_layer(gemeinden: gpd.GeoDataFrame, projector: Projector, tolerance_meters: float,
                   names: dict) -> list:
    districts = gemeinden.assign(kreis=gemeinden["commune_id"].str[:5]).dissolve("kreis")
    return [{"id": kreis, "name": names.get(kreis, kreis), "d": projector.polygon_path(geometry, tolerance_meters)}
            for kreis, geometry in districts.geometry.items()]


def landuse_layer(landuse: gpd.GeoDataFrame, area, keywords: list, min_area_m2: float, projector: Projector,
                  tolerance_meters: float) -> tuple:
    """Dissolved land-use parts whose ``layer`` matches a keyword, clipped to ``area``; parts below
    ``min_area_m2`` are left out and counted."""
    layer = landuse["layer"].astype(str).str.lower()
    selected = landuse[layer.apply(lambda value: any(keyword in value for keyword in keywords))]
    if selected.empty:
        raise ValueError(f"the land-use layer has no polygon whose layer matches {keywords}")
    merged = selected.geometry.buffer(25).unary_union.buffer(-25).intersection(area)
    parts = [part for part in getattr(merged, "geoms", [merged]) if isinstance(part, Polygon)]
    kept = [part for part in parts if part.area >= min_area_m2]
    path = projector.polygon_path(MultiPolygon(kept), tolerance_meters) if kept else ""
    return path, {"parts": len(parts), "kept": len(kept), "min_area_m2": min_area_m2}


def link_segments(links: pd.DataFrame) -> pd.DataFrame:
    """First and last vertex of every link geometry (WKT, EPSG:25832) as columns x1, y1, x2, y2."""
    coords = links["geometry"].map(lambda text: list(wkt.loads(text).coords))
    frame = pd.DataFrame({"x1": coords.map(lambda c: c[0][0]), "y1": coords.map(lambda c: c[0][1]),
                          "x2": coords.map(lambda c: c[-1][0]), "y2": coords.map(lambda c: c[-1][1])},
                         index=links.index)
    return frame


def segments_path(frame: pd.DataFrame, projector: Projector) -> str:
    return "".join(projector.segment_path(r.x1, r.y1, r.x2, r.y2) for r in frame.itertuples())


def points_inside(x: np.ndarray, y: np.ndarray, area) -> np.ndarray:
    points = gpd.GeoSeries(gpd.points_from_xy(x, y))
    return points.within(area).to_numpy()
