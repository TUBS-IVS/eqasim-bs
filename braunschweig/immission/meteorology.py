"""synpp stage: the weather situations of the reference year and their hours (#760, ADR-0297 P4).

Reads the three DWD zips of one station, classifies every hour (``braunschweig.immission.dwd_weather``) and
returns the situations GRAL computes, the match of each hour of the year and the number of hours per situation
and local clock hour. Writes ``meteorology_report.json`` into its stage directory.

Wind transfer to the city: the station stands on open land north-west of Braunschweig, the domain is a city. With
``immission_anemometer_height_method: equivalent`` (default) the measured speed is handed to GRAL at the
height of the city profile that has the same speed (matched at the blending height); ``measured`` hands it over
at the sensor height. Both roughness lengths are ASSUMPTIONS inside the ranges of table 1 of GRAL's
Recommendation guide 21.09 (pastures 0.005-0.1 m, cities 0.5-2.0 m).

No silent gap: excluded hours are counted by reason and bounded, hours moved to another situation are counted
and bounded, raised low wind speeds and persisted directions are counted.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.immission import dwd_weather as _weather

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.meteorology]"
REPORT_FILE_NAME = "meteorology_report.json"

KEY_DWD_PATH = "immission_dwd_path"
KEY_STATION_ID = "immission_dwd_station_id"
KEY_REFERENCE_YEAR = "immission_reference_year"
KEY_SECTOR_WIDTH = "immission_sector_width_degrees"
KEY_SPEED_CLASS_LIMITS = "immission_speed_class_limits_meters_per_second"
KEY_MINIMUM_WIND_SPEED = "immission_minimum_wind_speed"
KEY_PERSISTENCE_HOURS = "immission_direction_persistence_hours"
KEY_NIGHT_GRADIENT = "immission_night_gradient"
KEY_MAXIMUM_EXCLUDED_SHARE = "immission_maximum_excluded_hour_share"
KEY_MINIMUM_CLASS_HOURS = "immission_minimum_class_hours"
KEY_MAXIMUM_MOVED_SHARE = "immission_maximum_moved_hour_share"
KEY_HEIGHT_METHOD = "immission_anemometer_height_method"
KEY_SENSOR_HEIGHT = "immission_station_anemometer_height_meters"
KEY_STATION_ROUGHNESS = "immission_station_roughness_meters"
KEY_SURFACE_ROUGHNESS = "immission_surface_roughness_meters"
KEY_BLENDING_HEIGHT = "immission_blending_height_meters"

HEIGHT_METHODS = ("equivalent", "measured")

DEFAULTS = {
    KEY_DWD_PATH: "braunschweig/dwd_00662",  # below data_path
    KEY_STATION_ID: 662,  # DWD station Braunschweig
    KEY_REFERENCE_YEAR: 2024,  # HBEFA reference year of the emission run
    KEY_SECTOR_WIDTH: 10,
    KEY_SPEED_CLASS_LIMITS: [1, 2, 3, 4, 5, 6, 8],
    KEY_MINIMUM_WIND_SPEED: 0.5,  # ASSUMPTION
    KEY_PERSISTENCE_HOURS: 3,
    KEY_NIGHT_GRADIENT: "cloud_cover",
    KEY_MAXIMUM_EXCLUDED_SHARE: 0.05,  # ASSUMPTION
    KEY_MINIMUM_CLASS_HOURS: 1,
    KEY_MAXIMUM_MOVED_SHARE: 0.05,  # ASSUMPTION
    KEY_HEIGHT_METHOD: "equivalent",
    KEY_SENSOR_HEIGHT: 10.0,  # DWD device metadata of the station's wind sensor
    KEY_STATION_ROUGHNESS: 0.05,  # ASSUMPTION
    KEY_SURFACE_ROUGHNESS: 0.5,  # ASSUMPTION
    KEY_BLENDING_HEIGHT: 60.0,  # Wieringa 1986
}

_HELPER_MODULES = (_weather,)


def _directory(context) -> str:
    return os.path.join(context.config("data_path"), context.config(KEY_DWD_PATH))


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def validate(context):
    """synpp validation token over the helper source and the DWD files (a new download recomputes)."""
    station = context.config(KEY_STATION_ID)
    return {
        "source": synpp_tokens.source_token(_HELPER_MODULES, (), stage_label=__name__ + ".validate()"),
        "inputs": {product: _sha256(_weather.find_zip(_directory(context), product, station))
                   for product in ("FF", "N", "ST")},
    }


def configure(context):
    context.config("data_path")
    for key, default in DEFAULTS.items():
        context.config(key, default)


def _number(settings: dict, key: str, *, low: float, high: float = np.inf, integer: bool = False):
    value = settings[key]
    kinds = (int,) if integer else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
        kind = "an integer" if integer else "a number"
        raise ValueError(f"{key}={value!r} must be {kind} in [{low}, {high}]")
    return value


def read_settings(context) -> dict:
    """All keys of the stage, validated."""
    settings = {key: context.config(key) for key in DEFAULTS}
    _number(settings, KEY_STATION_ID, low=1, high=99999, integer=True)
    _number(settings, KEY_REFERENCE_YEAR, low=1900, high=2100, integer=True)
    _number(settings, KEY_SECTOR_WIDTH, low=1, high=90)
    _number(settings, KEY_MINIMUM_WIND_SPEED, low=0.1, high=1.99)  # GRAL needs a positive speed
    _number(settings, KEY_PERSISTENCE_HOURS, low=0, high=24, integer=True)
    _number(settings, KEY_MAXIMUM_EXCLUDED_SHARE, low=0.0, high=1.0)
    _number(settings, KEY_MINIMUM_CLASS_HOURS, low=1, integer=True)
    _number(settings, KEY_MAXIMUM_MOVED_SHARE, low=0.0, high=1.0)
    for key in (KEY_SENSOR_HEIGHT, KEY_STATION_ROUGHNESS, KEY_SURFACE_ROUGHNESS, KEY_BLENDING_HEIGHT):
        _number(settings, key, low=1e-4, high=1000.0)
    limits = settings[KEY_SPEED_CLASS_LIMITS]
    if not isinstance(limits, (list, tuple)) or any(isinstance(v, bool) or not isinstance(v, (int, float))
                                                    for v in limits):
        raise ValueError(f"{KEY_SPEED_CLASS_LIMITS}={limits!r} must be a list of speeds in m/s")
    _weather.check_situation_settings(settings[KEY_SECTOR_WIDTH], limits)
    for key, allowed in ((KEY_NIGHT_GRADIENT, _weather.NIGHT_GRADIENT_MODES), (KEY_HEIGHT_METHOD, HEIGHT_METHODS)):
        if settings[key] not in allowed:
            raise ValueError(f"{key}={settings[key]!r} must be one of {allowed}")
    return settings


def compute(weather: pd.DataFrame, settings: dict) -> tuple:
    """``(stage result, report)`` from the hourly weather table of ``dwd_weather.hourly_weather``."""
    year = settings[KEY_REFERENCE_YEAR]
    hours = _weather.classify_hours(
        weather, year, minimum_wind_speed=settings[KEY_MINIMUM_WIND_SPEED],
        persistence_hours=settings[KEY_PERSISTENCE_HOURS], night_gradient=settings[KEY_NIGHT_GRADIENT])
    local_hour = _weather.local_clock_hour(hours.index)

    total = len(hours)
    excluded = {status: int((hours["status"] == status).sum()) for status in _weather.EXCLUSION_STATUSES}
    excluded_count = sum(excluded.values())
    valid_count = total - excluded_count
    excluded_share = excluded_count / total
    reasons = ", ".join(f"{status[len('excluded_'):]} {count}" for status, count in excluded.items())
    logger.info("%s %d: matched %d/%d hours (%.1f%%), excluded %d (%.1f%%): %s", _LOG_TAG, year, valid_count,
                total, 100 * valid_count / total, excluded_count, 100 * excluded_share, reasons)
    if excluded_share > settings[KEY_MAXIMUM_EXCLUDED_SHARE]:
        raise RuntimeError(
            f"{_LOG_TAG} {excluded_count}/{total} hours ({excluded_share:.1%}) excluded ({reasons}), above "
            f"{KEY_MAXIMUM_EXCLUDED_SHARE}={settings[KEY_MAXIMUM_EXCLUDED_SHARE]}")

    situations, situation, status, dissolved = _weather.build_situations(
        hours, sector_width_degrees=settings[KEY_SECTOR_WIDTH],
        speed_class_limits=settings[KEY_SPEED_CLASS_LIMITS],
        minimum_class_hours=settings[KEY_MINIMUM_CLASS_HOURS])
    moved = int((status == _weather.STATUS_MOVED).sum())
    moved_share = moved / valid_count
    logger.info("%s %d situations; own class %d/%d hours (%.1f%%), moved %d (%.1f%%)", _LOG_TAG,
                len(situations), valid_count - moved, valid_count, 100 * (1 - moved_share), moved, 100 * moved_share)
    if moved_share > settings[KEY_MAXIMUM_MOVED_SHARE]:
        raise RuntimeError(
            f"{_LOG_TAG} {moved}/{valid_count} hours ({moved_share:.1%}) moved to another situation, above "
            f"{KEY_MAXIMUM_MOVED_SHARE}={settings[KEY_MAXIMUM_MOVED_SHARE]}")

    valid = hours.loc[hours["status"] == _weather.STATUS_MATCHED]
    calm = int(valid["speed_raised"].sum())
    persisted = int(valid["direction_persisted"].sum())
    night = int(valid["night"].sum())
    dark = int(valid["radiation_set_to_zero"].sum())
    logger.info("%s of %d valid hours: night %d (%.1f%%), speed raised to the minimum %d (%.1f%%), direction "
                "persisted %d (%.1f%%), missing radiation set to 0 with the sun down %d (%.1f%%)", _LOG_TAG, valid_count,
                night, 100 * night / valid_count, calm, 100 * calm / valid_count, persisted,
                100 * persisted / valid_count, dark, 100 * dark / valid_count)

    if settings[KEY_HEIGHT_METHOD] == "equivalent":
        height = _weather.equivalent_anemometer_height(
            settings[KEY_SENSOR_HEIGHT], settings[KEY_STATION_ROUGHNESS], settings[KEY_SURFACE_ROUGHNESS],
            settings[KEY_BLENDING_HEIGHT])
    else:
        height = float(settings[KEY_SENSOR_HEIGHT])

    result = {
        "situations": situations,
        "hours": pd.DataFrame({"hour_utc": hours.index, "local_hour": local_hour,
                               "situation": situation.array, "status": status.to_numpy()}),
        "hour_counts": _weather.hour_counts(situation, local_hour, len(situations)),
        "valid_hours": valid_count,
        "anemometer_height_meters": height,
        "surface_roughness_meters": float(settings[KEY_SURFACE_ROUGHNESS]),
        "sector_width_degrees": float(settings[KEY_SECTOR_WIDTH]),
    }
    per_class = situations.groupby("stability_class")["hours"].sum()
    report = {
        "settings": settings,
        "hours_of_year": total,
        "valid_hours": valid_count,
        "excluded_hours": excluded,
        "excluded_share": excluded_share,
        # Not uniform over the day: the source factors of the dispersion stage are weighted by these hours.
        "excluded_hours_by_local_hour": np.bincount(
            local_hour[situation.isna().to_numpy()], minlength=24).tolist(),
        "number_of_situations": len(situations),
        "dissolved_classes": dissolved,
        "moved_hours": moved,
        "moved_share": moved_share,
        "hours_per_stability_class": {
            letter: int(per_class.get(number, 0)) for number, letter in enumerate(_weather.CLASS_LETTERS, start=1)},
        "night_hours": night,
        "night_share": night / valid_count,
        "speed_raised_to_minimum_hours": calm,
        "direction_persisted_hours": persisted,
        "missing_radiation_set_to_zero_hours": dark,
        "sky_obscured_hours": int(valid["sky_obscured"].sum()),
        "mean_wind_speed_meters_per_second": float(valid["speed"].mean()),
        "anemometer_height_meters": height,
    }
    return result, report


def execute(context):
    settings = read_settings(context)
    wind, cloud, radiation, paths = _weather.read_station(_directory(context), settings[KEY_STATION_ID])
    weather = _weather.hourly_weather(wind, cloud, radiation, settings[KEY_REFERENCE_YEAR],
                                      lead_hours=settings[KEY_PERSISTENCE_HOURS])
    result, report = compute(weather, settings)
    report["input_files"] = {os.path.basename(path): _sha256(path) for path in paths.values()}
    with open(os.path.join(context.path(), REPORT_FILE_NAME), "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    return result
