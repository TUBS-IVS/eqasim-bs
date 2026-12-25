"""LoD2 surfaces to footprints and the flow-grid building raster (#760)."""
from __future__ import annotations

import json
import struct

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import box

from braunschweig.immission import building_raster, buildings, domain
from scripts import fetch_lod2_buildings

# 200 m x 200 m with 4 m cells: 50 x 50 cells, the outer 10 of which are cleared.
BOUNDS = [1000.0, 2000.0, 1200.0, 2200.0]


def _tin_record(triangles) -> bytes:
    """A surface as the tiles hold it: GeometryCollection (high-bit Z) > TIN Z (ISO 1016) > Triangle Z."""
    tin = struct.pack("<BII", 1, 1016, len(triangles))
    for triangle in triangles:
        ring = [*triangle, triangle[0]]
        tin += struct.pack("<BIII", 1, 1017, 1, len(ring)) + np.asarray(ring, dtype="<f8").tobytes()
    return struct.pack("<BII", 1, 0x80000007, 1) + tin


def test_footprint_of_a_tin_building_ignores_the_vertical_wall():
    # Catches: wrong WKB offsets or a wall counted as ground area.
    roof = _tin_record([[(0, 0, 8), (10, 0, 8), (10, 6, 8)], [(0, 0, 8), (10, 6, 8), (0, 6, 8)]])
    wall = _tin_record([[(10, 0, 0), (10, 6, 0), (10, 6, 8)], [(10, 0, 0), (10, 6, 8), (10, 0, 8)]])

    shape = building_raster.footprint([roof, wall])

    assert shape.area == pytest.approx(60.0)
    assert shape.bounds == pytest.approx((0, 0, 10, 6))
    assert building_raster.footprint([wall]) is None
    with pytest.raises(ValueError, match="unread"):
        building_raster.decode_surfaces_xy(roof + b"\x00")


def _write_input(tmp_path, shapes, heights, stored_bounds=BOUNDS):
    path = tmp_path / "data" / "lod2.parquet"
    path.parent.mkdir(exist_ok=True)
    gpd.GeoDataFrame({"gml_id": [f"b{i}" for i in range(len(shapes))], "height_meters": heights},
                     geometry=shapes, crs=domain.CRS).to_parquet(path)
    (tmp_path / "data" / "lod2_report.json").write_text(
        json.dumps({"bounds_meters": stored_bounds, "crs": domain.CRS}), encoding="utf-8")


class _Context:
    def __init__(self, tmp_path, **overrides):
        self.directory = tmp_path
        self.values = {"data_path": str(tmp_path / "data"), buildings.KEY_PATH: "lod2.parquet",
                       buildings.KEY_ENABLED: True, buildings.KEY_MINIMUM_HEIGHT: 2.0,
                       buildings.KEY_BORDER_CELLS: 10, buildings.KEY_MAXIMUM_MISSING_HEIGHT: 0.5,
                       **domain.DEFAULTS, domain.KEY_DOMAIN: BOUNDS, domain.KEY_EVALUATION_BUFFER: 0.0, **overrides}

    def config(self, key):
        return self.values[key]

    def path(self):
        return str(self.directory)


def _run(context):
    result = buildings.execute(context)
    raster = np.load(context.directory / result["height_path"])["height_meters"]
    report = json.loads((context.directory / "buildings_report.json").read_text(encoding="utf-8"))
    return result, raster, report


def test_raster_takes_cell_centres_the_highest_building_and_clears_the_border(tmp_path):
    # Cell (row, column) has its centre at x = 1002 + 4 column, y = 2002 + 4 row.
    shapes = [
        box(1081, 2040.5, 1087, 2043),   # centres x 1082/1086, y 2042: row 10, columns 20 and 21; 6 m
        box(1085, 2041, 1087, 2043),     # column 21 again, 9 m: the higher one wins
        box(1100.1, 2100.1, 1101.9, 2101.9),  # covers no centre
        box(1000, 2100, 1048, 2104),     # row 25, columns 0..11: ten are in the border band
        box(1120, 2120, 1140, 2140),     # 1 m high: dropped
        box(1150, 2150, 1160, 2160),     # no height: dropped
    ]
    _write_input(tmp_path, shapes, [6.0, 9.0, 5.0, 4.0, 1.0, np.nan])

    result, raster, report = _run(_Context(tmp_path))

    assert result["enabled"] is True
    assert raster.shape == (50, 50) and raster.dtype == np.float32
    expected = np.zeros((50, 50), dtype=np.float32)
    expected[10, 20], expected[10, 21] = 6.0, 9.0
    expected[25, 10:12] = 4.0
    np.testing.assert_array_equal(raster, expected)
    assert report["buildings_without_height"] == 1
    assert report["buildings_below_minimum_height"] == 1
    assert report["built_cells"] == 4
    assert report["border_cells_cleared"] == 10
    assert report["border_cells_cleared_share_of_built"] == pytest.approx(10 / 14)
    assert report["highest_building"]["gml_id"] == "b1"


@pytest.mark.parametrize("heights, stored, overrides, message", [
    ([6.0], [1000.0, 2000.0, 1199.0, 2200.0], {}, "covers"),
    ([np.nan], BOUNDS, {}, "no height"),
    ([1.0], BOUNDS, {}, "no cell"),
    ([6.0], BOUNDS, {buildings.KEY_BORDER_CELLS: True}, "whole number"),
])
def test_unusable_input_raises(tmp_path, heights, stored, overrides, message):
    # Catches: a silently empty or holed city handed to GRAL.
    _write_input(tmp_path, [box(1080, 2080, 1090, 2090)], heights, stored)
    with pytest.raises((RuntimeError, ValueError), match=message):
        buildings.execute(_Context(tmp_path, **overrides))


def test_disabled_buildings_need_no_input(tmp_path):
    result, raster, report = _run(_Context(tmp_path, **{buildings.KEY_ENABLED: False}))

    assert result["enabled"] is False and report["enabled"] is False
    assert raster.shape == (50, 50) and not raster.any()


def test_a_missing_tile_is_refused():
    # Catches: a km square without a tile leaving an empty quarter in the city.
    tiles = [{"shp": "https://x/SHP/LoD2_32_602_5790_1_ni.zip"}]
    fetch_lod2_buildings.check_tile_coverage(tiles, [602000, 5790000, 603000, 5791000])
    with pytest.raises(RuntimeError, match="no tile"):
        fetch_lod2_buildings.check_tile_coverage(tiles, [602000, 5790000, 603001, 5791000])
