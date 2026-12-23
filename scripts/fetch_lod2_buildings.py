"""Fetch LGLN LoD2 3D-Shape tiles for a rectangle and write one footprint and height per building (#760).

Usage: ``python scripts/fetch_lod2_buildings.py --bounds W S E N --out <file>.parquet`` (EPSG:25832 metres).
Tiles are cached in ``tiles/`` beside the output. Writes ``<out>`` (``gml_id``, ``height_meters`` = the
attribute ``measHeight``, ``geometry`` = 2D union of the building's surfaces) and ``<out stem>_report.json``
(bounds, tiles, counts, licence text of the data), which the stage ``braunschweig.immission.buildings`` reads.
A tile that is missing, fails to download or fails to parse ends the script with a non-zero exit code and
writes no parquet: a city with a hole would pass unnoticed into the dispersion model.

The download is data: it is only read with pyogrio and zipfile.
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import re
import sys
import urllib.request

import geopandas as gpd
import numpy as np
from shapely.geometry import box

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from braunschweig import synpp_tokens
from braunschweig.data import lod2_heights
from braunschweig.immission import building_raster
from braunschweig.immission.domain import CRS
from scripts.preprocess_lod2_heights import INDEX_URL

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.fetch_buildings]"
TILE_SIZE_METERS = 1000.0
_TILE_NAME = re.compile(r"LoD2_32_(\d{3})_(\d{4})_1_")


def report_path(parquet_path: str) -> str:
    return os.path.splitext(parquet_path)[0] + "_report.json"


def check_tile_coverage(tiles, bounds) -> None:
    """Raise when a 1 km square that cuts ``bounds`` has no tile in the selection (square read from its URL)."""
    present = set()
    for tile in tiles:
        match = _TILE_NAME.search(tile["shp"])
        if not match:
            raise RuntimeError(f"{_LOG_TAG} unexpected tile URL {tile['shp']!r}")
        present.add((int(match.group(1)), int(match.group(2))))
    west, south, east, north = (value / TILE_SIZE_METERS for value in bounds)
    wanted = {(column, row) for column in range(int(np.floor(west)), int(np.ceil(east)))
              for row in range(int(np.floor(south)), int(np.ceil(north)))}
    if wanted - present:
        raise RuntimeError(f"{_LOG_TAG} the tile index holds no tile for the km squares {sorted(wanted - present)}")


def read_tile(zip_path: str) -> tuple:
    """``(gml_id, height_meters, licence texts, wkb records)`` arrays of one tile, one entry per surface."""
    import pyogrio
    import zipfile

    with zipfile.ZipFile(zip_path) as archive:
        shapefiles = [name for name in archive.namelist() if name.endswith(".shp")]
    if len(shapefiles) != 1:
        raise ValueError(f"expected one .shp in {zip_path}, found {shapefiles}")
    meta, _, geometry, fields = pyogrio.raw.read(f"/vsizip/{zip_path}/{shapefiles[0]}",
                                                 columns=["gml_id", "measHeight", "Lizenz"])
    if str(meta["crs"]).upper() != CRS:
        raise ValueError(f"{zip_path}: CRS {meta['crs']} instead of {CRS}")
    columns = dict(zip(meta["fields"], fields))
    heights = np.asarray(columns["measHeight"], dtype=float)
    return columns["gml_id"], heights, columns["Lizenz"], geometry


def read_buildings(zip_paths, bounds) -> tuple:
    """One row per building that cuts ``bounds``, and the counts. A building in two tiles is merged."""
    records, heights, licences = {}, {}, set()
    surfaces = 0
    for zip_path in zip_paths:
        ids, tile_heights, tile_licences, geometry = read_tile(zip_path)
        surfaces += len(ids)
        licences.update(str(text) for text in set(tile_licences))
        for gml_id, height, record in zip(ids, tile_heights, geometry):
            if gml_id is None or record is None:
                raise ValueError(f"{_LOG_TAG} {zip_path}: surface without gml_id or geometry")
            records.setdefault(gml_id, []).append(record)
            if np.isfinite(height) and height > 0:
                heights[gml_id] = max(float(height), heights.get(gml_id, 0.0))
    area = box(*bounds)
    ids, shapes, without_footprint, outside = [], [], 0, 0
    for gml_id, building_records in records.items():
        shape = building_raster.footprint(building_records)
        if shape is None:
            without_footprint += 1
        elif not shape.intersects(area):
            outside += 1
        else:
            ids.append(gml_id)
            shapes.append(shape)
    buildings = gpd.GeoDataFrame(
        {"gml_id": ids, "height_meters": [heights.get(gml_id, np.nan) for gml_id in ids]},
        geometry=shapes, crs=CRS)
    counts = {"surfaces": surfaces, "buildings_read": len(records), "buildings": len(buildings),
              "buildings_without_footprint": without_footprint, "buildings_outside_bounds": outside,
              "buildings_without_height": int(buildings["height_meters"].isna().sum()),
              "licence_texts": sorted(licences)}
    return buildings, counts


def fetch(bounds, out_path: str, *, index_url: str = INDEX_URL) -> dict:
    """Download, read and write; return the report."""
    tile_directory = os.path.join(os.path.dirname(os.path.abspath(out_path)), "tiles")
    os.makedirs(tile_directory, exist_ok=True)
    index_path = os.path.join(tile_directory, "_index.geojson")
    if not os.path.isfile(index_path):
        urllib.request.urlretrieve(index_url, index_path + ".part")
        os.replace(index_path + ".part", index_path)
    with open(index_path, encoding="utf-8") as handle:
        index = json.load(handle)
    region = gpd.GeoSeries([box(*bounds)], crs=CRS).to_crs("EPSG:4326").iloc[0]
    tiles = lod2_heights.tiles_for_region(index, region)
    check_tile_coverage(tiles, bounds)

    def download(url, destination):
        # Write beside the target so that an interrupted download is not mistaken for a cached tile.
        urllib.request.urlretrieve(url, destination + ".part")
        os.replace(destination + ".part", destination)

    paths, failed = lod2_heights.download_tiles(tiles, tile_directory, downloader=download, max_workers=4)
    if failed:
        raise RuntimeError(f"{_LOG_TAG} {len(failed)} of {len(tiles)} tiles failed to download: {sorted(failed)}")
    buildings, counts = read_buildings(sorted(paths), bounds)
    # The report names the bounds the data covers: remove the old one first, so an interrupted run leaves a parquet
    # without a report (refused by the stage) and never one with the report of another rectangle.
    if os.path.exists(report_path(out_path)):
        os.remove(report_path(out_path))
    buildings.to_parquet(out_path, index=False)
    report = {"bounds_meters": list(bounds), "crs": CRS, "index_url": index_url,
              "fetched": datetime.date.today().isoformat(), "tiles": len(tiles), "tiles_failed": 0,
              "tile_sha256": {os.path.basename(path): synpp_tokens.file_sha256(path) for path in sorted(paths)},
              "tile_dates": {tile["tile_id"]: tile.get("Aktualitaet") for tile in tiles}, **counts}
    with open(report_path(out_path), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    logger.info("%s %d tiles, %d buildings (%d without height, %d without footprint, %d outside the bounds) -> %s",
                _LOG_TAG, len(tiles), counts["buildings"], counts["buildings_without_height"],
                counts["buildings_without_footprint"], counts["buildings_outside_bounds"], out_path)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bounds", nargs=4, type=float, required=True, metavar=("W", "S", "E", "N"),
                        help=f"rectangle in {CRS} metres")
    parser.add_argument("--out", required=True, help="output parquet")
    parser.add_argument("--index-url", default=INDEX_URL)
    arguments = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    west, south, east, north = arguments.bounds
    if east <= west or north <= south:
        parser.error("--bounds must be west, south, east, north")
    fetch(arguments.bounds, arguments.out, index_url=arguments.index_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
