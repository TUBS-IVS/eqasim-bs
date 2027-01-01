"""synpp stage: LoD2 building heights on the flow grid of the GRAL pilot (#760, ADR-0297 P1).

Reads the parquet written by ``scripts/fetch_lod2_buildings.py`` and the report beside it (stored bounds),
and writes ``building_heights.npz`` (``height_meters``, float32, ``[row, column]`` with row 0 south, 0 = no
building) and ``buildings_report.json``. Returns ``{"height_path": ..., "enabled": ...}``. With
``immission_buildings_enabled: false`` the raster is all zero and no input is read.

Raises when the data does not cover the domain, when more than a bounded share of the buildings has no
height, or when no cell is built. Model input only; the raster is not compared with any reference.
"""
from __future__ import annotations

import json
import logging
import os

import geopandas as gpd
import numpy as np
from shapely.geometry import box

from braunschweig import synpp_tokens
from braunschweig.immission import building_raster as _raster
from braunschweig.immission import domain as _domain

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.buildings]"
_HELPER_MODULES = (_raster, _domain)
RASTER_FILE_NAME = "building_heights.npz"
REPORT_FILE_NAME = "buildings_report.json"

KEY_ENABLED = "immission_buildings_enabled"
KEY_PATH = "immission_buildings_path"
KEY_MINIMUM_HEIGHT = "immission_minimum_building_height_meters"
KEY_BORDER_CELLS = "immission_building_free_border_cells"
KEY_MAXIMUM_MISSING_HEIGHT = "immission_maximum_missing_building_height_share"
DEFAULT_ENABLED = True
DEFAULT_PATH = "braunschweig/lod2/lod2_buildings_core.parquet"
#: ASSUMPTION: lower structures (terraces, carport slabs) are no obstacle worth resolving on a 2 m grid.
DEFAULT_MINIMUM_HEIGHT = 2.0
#: GRAL Recommendation guide 21.09, section 3.3.1: no obstacles within about 10 cells of the domain border.
DEFAULT_BORDER_CELLS = 10
#: ASSUMPTION: a higher share of buildings without a height means the attribute is broken.
DEFAULT_MAXIMUM_MISSING_HEIGHT = 0.01


def _report_path(parquet_path: str) -> str:
    return os.path.splitext(parquet_path)[0] + "_report.json"


def _enabled(context) -> bool:
    enabled = context.config(KEY_ENABLED)
    if not isinstance(enabled, bool):
        raise ValueError(f"{KEY_ENABLED}={enabled!r} must be true or false (a boolean)")
    return enabled


def _input_path(context) -> str:
    return os.path.join(context.config("data_path"), context.config(KEY_PATH))


def _number(context, key, lowest, highest) -> float:
    value = context.config(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lowest <= value <= highest:
        raise ValueError(f"{key}={value!r} must be a number in [{lowest}, {highest}]")
    return float(value)


def validate(context):
    """synpp validation token: helper sources and, when enabled, the input files."""
    token = synpp_tokens.source_token(_HELPER_MODULES, (), stage_label=__name__ + ".validate()")
    if _enabled(context):
        path = _input_path(context)
        token["files"] = {
            "buildings": synpp_tokens.input_file_sha256(path, "LoD2 building parquet"),
            "report": synpp_tokens.input_file_sha256(_report_path(path), "LoD2 building fetch report"),
        }
    return token


def configure(context):
    context.config("data_path")
    context.config(KEY_ENABLED, DEFAULT_ENABLED)
    context.config(KEY_PATH, DEFAULT_PATH)
    context.config(KEY_MINIMUM_HEIGHT, DEFAULT_MINIMUM_HEIGHT)
    context.config(KEY_BORDER_CELLS, DEFAULT_BORDER_CELLS)
    context.config(KEY_MAXIMUM_MISSING_HEIGHT, DEFAULT_MAXIMUM_MISSING_HEIGHT)
    _domain.configure(context)


def _load(path: str, domain) -> tuple:
    """``(buildings, fetch report)``; raise when the fetched rectangle does not contain the domain."""
    for required in (path, _report_path(path)):
        if not os.path.isfile(required):
            raise RuntimeError(f"{_LOG_TAG} {required} not found: run scripts/fetch_lod2_buildings.py --bounds "
                               f"{' '.join(str(v) for v in domain.bounds)} --out {path}")
    with open(_report_path(path), encoding="utf-8") as handle:
        fetched = json.load(handle)
    stored = fetched.get("bounds_meters")
    if (fetched.get("crs") != _domain.CRS or not stored
            or not box(*stored).covers(box(*domain.bounds))):
        raise RuntimeError(f"{_LOG_TAG} {path} covers {stored} ({fetched.get('crs')}), not the domain "
                           f"{list(domain.bounds)} ({_domain.CRS}): fetch the buildings for the domain")
    buildings = gpd.read_parquet(path)
    if buildings.crs is None or buildings.crs.to_epsg() != 25832:
        raise RuntimeError(f"{_LOG_TAG} {path}: CRS {buildings.crs} instead of {_domain.CRS}")
    return buildings, fetched


def _raster_and_report(context, domain) -> tuple:
    minimum_height = _number(context, KEY_MINIMUM_HEIGHT, 0.0, 1000.0)
    maximum_missing = _number(context, KEY_MAXIMUM_MISSING_HEIGHT, 0.0, 1.0)
    border = context.config(KEY_BORDER_CELLS)
    rows, columns = domain.shape(domain.flow_cell)
    if isinstance(border, bool) or not isinstance(border, int) or not 0 <= border < min(rows, columns) / 2:
        raise ValueError(f"{KEY_BORDER_CELLS}={border!r} must be a whole number of cells that leaves an interior")

    path = _input_path(context)
    buildings, fetched = _load(path, domain)
    area = box(*domain.bounds)
    buildings = buildings[buildings.geometry.intersects(area)]
    total = len(buildings)
    height = buildings["height_meters"].to_numpy(dtype=float)
    missing = ~(np.isfinite(height) & (height > 0))
    missing_share = float(missing.mean()) if total else 0.0
    if missing_share > maximum_missing:
        raise RuntimeError(f"{_LOG_TAG} {int(missing.sum())} of {total} buildings ({missing_share:.1%}) have no "
                           f"height, above {KEY_MAXIMUM_MISSING_HEIGHT}={maximum_missing}")
    low = ~missing & (height < minimum_height)
    kept = buildings[~missing & ~low]
    kept_height = kept["height_meters"].to_numpy(dtype=float)
    logger.info("%s %d buildings in the domain: kept %d, without height %d (%.2f%%), below %.1f m %d", _LOG_TAG,
                total, len(kept), int(missing.sum()), 100 * missing_share, minimum_height, int(low.sum()))

    uncleared = _raster.rasterise(kept.geometry, kept_height, domain)
    raster, cleared = _raster.clear_border(uncleared, border)
    built = int(np.count_nonzero(raster))
    built_before = int(np.count_nonzero(uncleared))
    if not built:
        raise RuntimeError(f"{_LOG_TAG} no cell of the domain is built ({len(kept)} buildings, {cleared} cells "
                           f"cleared at the border): check the domain and {path}")
    cell_area = domain.flow_cell ** 2
    footprint_area = float(kept.geometry.union_all().intersection(area).area)
    highest = kept.iloc[int(np.argmax(kept_height))]
    point = highest.geometry.representative_point()
    quantiles = (0.0, 0.1, 0.5, 0.9, 0.99, 1.0)
    report = {
        "stage": __name__,
        "classification": "model input from LGLN LoD2 data; compared with no reference",
        "enabled": True,
        "input": path,
        "input_fetched": fetched.get("fetched"),
        "input_tiles": fetched.get("tiles"),
        "licence_texts": fetched.get("licence_texts"),
        "domain": domain.as_dict(),
        "settings": {KEY_MINIMUM_HEIGHT: minimum_height, KEY_BORDER_CELLS: border,
                     KEY_MAXIMUM_MISSING_HEIGHT: maximum_missing},
        "buildings_in_domain": total,
        "buildings_kept": len(kept),
        "buildings_without_height": int(missing.sum()),
        "buildings_without_height_share": missing_share,
        "buildings_below_minimum_height": int(low.sum()),
        "built_cells": built,
        "built_share": built / raster.size,
        "border_cells_cleared": cleared,
        "border_cells_cleared_share_of_built": cleared / built_before,
        "footprint_area_square_meters": footprint_area,
        "raster_area_before_border_clearing_square_meters": built_before * cell_area,
        "raster_area_square_meters": built * cell_area,
        "building_height_quantiles_meters": {
            f"q{int(q * 100)}": float(v) for q, v in zip(quantiles, np.quantile(kept_height, quantiles))},
        "highest_building": {"gml_id": str(highest["gml_id"]), "height_meters": float(highest["height_meters"]),
                             "x": round(point.x, 1), "y": round(point.y, 1)},
    }
    logger.info("%s built %d of %d cells (%.1f%%); cleared %d built cells at the border (%.1f%% of built); "
                "footprint %.0f m2 vs raster %.0f m2 before clearing", _LOG_TAG, built, raster.size,
                100 * built / raster.size, cleared, 100 * cleared / built_before, footprint_area,
                built_before * cell_area)
    return raster, report


def execute(context):
    domain = _domain.read(context)
    enabled = _enabled(context)
    if enabled:
        raster, report = _raster_and_report(context, domain)
    else:
        raster = np.zeros(domain.shape(domain.flow_cell), dtype=np.float32)
        report = {"stage": __name__, "enabled": False, "domain": domain.as_dict(), "built_cells": 0}
        logger.warning("%s buildings are switched off (%s: false): all-zero raster", _LOG_TAG, KEY_ENABLED)
    directory = context.path()
    np.savez_compressed(os.path.join(directory, RASTER_FILE_NAME), height_meters=raster)
    with open(os.path.join(directory, REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    return {"height_path": RASTER_FILE_NAME, "enabled": enabled}
