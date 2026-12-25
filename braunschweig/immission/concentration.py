"""synpp stage: annual-mean NOx increment field of the traffic in the domain (#760, ADR-0297 P6).

Post-run and read-only. Writes into its stage directory:

* ``nox_increment_annual_mean.npz``: array ``annual_mean`` (float32 ``[row, column]``, row 0 south, ug/m3,
  NaN inside building cells);
* ``nox_increment_annual_mean.asc`` and ``.prj``: the same field as ESRI ASCII grid in EPSG:25832;
* ``nox_station_comparison.csv``: modelled value at the receptors beside the observed annual means, when the
  observed file exists (``immission_observed_annual_means_path``, relative to ``data_path``);
* ``concentration_report.json``.
"""
from __future__ import annotations

import json
import logging
import os

import numpy as np

from braunschweig import synpp_tokens
from braunschweig.immission import annual_mean as _annual_mean
from braunschweig.immission import domain as _domain

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.concentration]"

DISPERSION_STAGE = "braunschweig.immission.dispersion"
BUILDINGS_STAGE = "braunschweig.immission.buildings"

FIELD_FILE_NAME = "nox_increment_annual_mean.npz"
ASCII_FILE_NAME = "nox_increment_annual_mean.asc"
STATION_FILE_NAME = "nox_station_comparison.csv"
REPORT_FILE_NAME = "concentration_report.json"

KEY_OBSERVED_PATH = "immission_observed_annual_means_path"
DEFAULT_OBSERVED_PATH = "braunschweig/air_quality/observed_nox_annual_means.csv"

STATEMENT = ("Annual-mean NOx increment of the road traffic inside the domain at slice height, under working-day "
             "traffic on every day of the year. No background, no traffic outside the domain, no buses, no NO2. "
             "The station comparison is an order-of-magnitude check, not a validation.")

_HELPER_MODULES = (_annual_mean, _domain)


def _observed_path(context) -> str | None:
    """The observed file, or None when there is none. A configured non-default path must exist."""
    value = context.config(KEY_OBSERVED_PATH)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{KEY_OBSERVED_PATH}={value!r} must be a file path or null")
    path = os.path.join(context.config("data_path"), value)
    if os.path.isfile(path):
        return path
    if value != DEFAULT_OBSERVED_PATH:
        raise ValueError(f"{KEY_OBSERVED_PATH}: {path} does not exist")
    return None


def validate(context):
    """synpp validation token: helper sources and the observed file."""
    token = synpp_tokens.source_token(_HELPER_MODULES, (), stage_label=__name__ + ".validate()")
    path = _observed_path(context)
    token["files"] = {"observed": None if path is None else synpp_tokens.text_file_sha256(path)}
    return token


def configure(context):
    context.stage(DISPERSION_STAGE)
    context.stage(BUILDINGS_STAGE)
    _domain.configure(context)
    context.config("data_path")
    context.config(KEY_OBSERVED_PATH, DEFAULT_OBSERVED_PATH)


def execute(context):
    domain = _domain.read(context)
    dispersion = context.stage(DISPERSION_STAGE)
    buildings = context.stage(BUILDINGS_STAGE)
    with np.load(os.path.join(context.path(DISPERSION_STAGE), dispersion["accumulated_path"])) as data:
        field = _annual_mean.annual_mean_field(data["concentration"], domain, len(dispersion["groups"]))
    with np.load(os.path.join(context.path(BUILDINGS_STAGE), buildings["height_path"])) as data:
        built = _annual_mean.building_cells(data["height_meters"], domain)
    field[built] = np.nan
    statistics = _annual_mean.area_statistics(field, domain)

    observed_path = _observed_path(context)
    observed = None if observed_path is None else _annual_mean.read_observed(observed_path)
    if observed is None:
        logger.warning("%s no observed annual means (%s): the station table holds modelled values only",
                       _LOG_TAG, context.config(KEY_OBSERVED_PATH))
    table, station_counts = _annual_mean.station_table(dispersion["receptors"], observed, domain)

    stage_dir = context.path()
    np.savez_compressed(os.path.join(stage_dir, FIELD_FILE_NAME), annual_mean=field)
    _annual_mean.write_esri_ascii(os.path.join(stage_dir, ASCII_FILE_NAME), field, domain)
    table.to_csv(os.path.join(stage_dir, STATION_FILE_NAME), index=False)
    report = {
        "statement": STATEMENT,
        "domain": domain.as_dict(),
        "source_groups": len(dispersion["groups"]),
        "buildings_enabled": bool(buildings["enabled"]),
        "cells": int(field.size),
        "building_cells": int(built.sum()),
        "building_cell_share": float(built.mean()),
        "evaluation_area": statistics,
        "stations": {
            "observed_file": observed_path,
            "observed_file_status": "read" if observed is not None else _annual_mean.NO_OBSERVED_FILE_NOTE,
            "counts": station_counts,
            "traffic_minus_background": _annual_mean.traffic_background_differences(table),
            "note": _annual_mean.STATION_NOTE,
        },
    }
    with open(os.path.join(stage_dir, REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("%s %d of %d cells are buildings (%.1f%%); evaluation area mean %.3g ug/m3, p90 %.3g ug/m3",
                _LOG_TAG, built.sum(), built.size, 100.0 * built.mean(), statistics["mean_ug_m3"],
                statistics["p90_ug_m3"])
    return {"field_path": FIELD_FILE_NAME, "asc_path": ASCII_FILE_NAME, "station_table_path": STATION_FILE_NAME}
