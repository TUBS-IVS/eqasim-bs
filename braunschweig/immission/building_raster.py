"""Building footprints and the flow-grid height raster for the GRAL pilot (#760, ADR-0288 P1).

Pure functions. Source geometry is the LGLN LoD2 "3D-Shape" delivery: every surface of a building (ground,
walls, roof) is one record with 3D geometry, encoded as WKB collections that mix ISO codes (TIN Z 1016,
Triangle Z 1017) and the older high-bit Z flag (GeometryCollection, MultiPolygon, Polygon). shapely cannot
read the TIN types, so the rings are decoded here. Their projection to the ground plane is the footprint;
vertical walls project to a line and add nothing.

Raster convention: ``[row, column]``, row 0 south (``braunschweig.immission.domain``). A cell is a building
cell when its CENTRE lies in a footprint (boundary included); its height is the highest of those buildings.
"""
from __future__ import annotations

import struct

import numpy as np
import shapely
from shapely.geometry import Polygon

#: Surfaces smaller than this in the ground plane are vertical walls (or degenerate) and add no footprint.
MINIMUM_SURFACE_AREA_SQUARE_METERS = 1e-6

_POLYGONAL = (3, 17)          # Polygon, Triangle
_COLLECTIONS = (6, 7, 15, 16)  # MultiPolygon, GeometryCollection, PolyhedralSurface, TIN


def _decode(buffer: bytes, offset: int, rings: list) -> int:
    """Append the polygons below ``offset`` as ``[exterior, *holes]`` of (n, 2) arrays; return the end offset."""
    order = "<" if buffer[offset] == 1 else ">"
    code = struct.unpack_from(order + "I", buffer, offset + 1)[0]
    offset += 5
    has_z = bool(code & 0x80000000)
    if code & 0x60000000:
        raise ValueError(f"WKB geometry code {code:#x} with M or SRID is not supported")
    code &= 0x0FFFFFFF
    dimension_family, base = divmod(code, 1000)
    if dimension_family == 1:
        has_z = True
    elif dimension_family != 0:
        raise ValueError(f"WKB geometry code {code} with M coordinates is not supported")
    count = struct.unpack_from(order + "I", buffer, offset)[0]
    offset += 4
    if base in _COLLECTIONS:
        for _ in range(count):
            offset = _decode(buffer, offset, rings)
        return offset
    if base not in _POLYGONAL:
        raise ValueError(f"WKB geometry type {base} is not a surface")
    stride = 3 if has_z else 2
    polygon = []
    for _ in range(count):
        points = struct.unpack_from(order + "I", buffer, offset)[0]
        offset += 4
        values = np.frombuffer(buffer, dtype=order + "f8", count=points * stride, offset=offset)
        polygon.append(values.reshape(points, stride)[:, :2])
        offset += points * stride * 8
    if polygon:
        rings.append(polygon)
    return offset


def decode_surfaces_xy(wkb: bytes) -> list:
    """The polygons of one WKB surface record, projected to xy, as ``[exterior, *holes]`` ring lists."""
    surfaces: list = []
    end = _decode(bytes(wkb), 0, surfaces)
    if end != len(wkb):
        raise ValueError(f"WKB record has {len(wkb) - end} unread bytes")
    return surfaces


def _ring_area(ring: np.ndarray) -> float:
    x, y = ring[:, 0] - ring[0, 0], ring[:, 1] - ring[0, 1]
    return 0.5 * abs(float(np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1])))


def footprint(wkb_records):
    """2D union of all surfaces of one building; ``None`` when nothing has a ground area."""
    polygons = []
    for record in wkb_records:
        for rings in decode_surfaces_xy(record):
            if len(rings[0]) >= 4 and _ring_area(rings[0]) > MINIMUM_SURFACE_AREA_SQUARE_METERS:
                polygons.append(Polygon(rings[0], rings[1:]))
    if not polygons:
        return None
    merged = shapely.union_all(shapely.make_valid(np.array(polygons, dtype=object)))
    # make_valid and union can leave lines (collapsed slivers): keep the areal parts only.
    parts = [part for part in shapely.get_parts(shapely.get_parts(merged)) if part.geom_type == "Polygon"]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else shapely.union_all(parts)


def rasterise(footprints, heights_meters, domain) -> np.ndarray:
    """``[row, column]`` float32 height of the highest footprint over each flow-cell centre; 0 = no building."""
    cell = domain.flow_cell
    rows, columns = domain.shape(cell)
    centres_x, centres_y = domain.cell_centres(cell)
    raster = np.zeros((rows, columns), dtype=np.float32)
    for geometry, height in zip(footprints, heights_meters):
        west, south, east, north = geometry.bounds
        first_column, last_column = np.searchsorted(centres_x, west, "left"), np.searchsorted(centres_x, east, "right")
        first_row, last_row = np.searchsorted(centres_y, south, "left"), np.searchsorted(centres_y, north, "right")
        if first_column >= last_column or first_row >= last_row:
            continue
        x, y = np.meshgrid(centres_x[first_column:last_column], centres_y[first_row:last_row])
        covered = shapely.intersects_xy(geometry, x, y)
        window = raster[first_row:last_row, first_column:last_column]
        window[covered] = np.maximum(window[covered], np.float32(height))
    return raster


def clear_border(raster: np.ndarray, cells: int) -> tuple:
    """``(cleared copy, number of building cells removed)`` for a band of ``cells`` along every border.

    GRAL Recommendation guide 21.09, section 3.3.1: no obstacles within about 10 cells of the domain border.
    """
    cleared = raster.copy()
    if cells > 0:
        band = np.ones(raster.shape, dtype=bool)
        band[cells:-cells, cells:-cells] = False
        cleared[band] = 0.0
    return cleared, int(np.count_nonzero(raster) - np.count_nonzero(cleared))
