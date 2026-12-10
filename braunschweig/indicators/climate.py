"""synpp stage: climate indicators from the post-run emissions and the computed indicators.

Reads the summary of ``braunschweig.emissions.summary`` (#688, ADR-0209) and the resident count of
``braunschweig.indicators.compute``; writes ``climate_indicators_long.csv`` (same columns as the
long table) and ``climate_indicators_report.json`` into its own stage directory. Produces every
catalogue id with status ``pending_emission_factors`` and refuses to finish otherwise.

Until licensed HBEFA tables exist the emission chain cannot run, so this stage cannot either; it is
tested on a hand-made emission summary.

The pollutant names are those of MATSim's emission output for the configured HBEFA tables. They
have NO default: which CO2 quantity (e.g. total CO2 or the 'reported' CO2 of HBEFA), which energy
column and which air pollutants are reported is an owner decision taken on the licensed tables.
A configured pollutant missing from the emission output raises.

No annual value is written: the model simulates one average working day, the factor to a year
differs by vehicle class (cars against trucks) and the emission summary does not split by class.
Annualisation is a documented post-processing step (catalogue, setting notes), not a silent default.

``CI03`` is the TERRITORIAL emission divided by the residents (scaled to the full population): a
comparison ratio in the sense of BISKO, not a per-capita footprint (through traffic counts,
residents' driving beyond the network does not). The residents' footprint is ``CI07``.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.indicators import aggregate as _aggregate
from braunschweig.indicators import catalogue as _catalogue

logger = logging.getLogger(__name__)
_LOG_TAG = "[indicators.climate]"

COMPUTE_STAGE = "braunschweig.indicators.compute"
EMISSIONS_STAGE = "braunschweig.emissions.summary"
LONG_FILE_NAME = "climate_indicators_long.csv"
REPORT_FILE_NAME = "climate_indicators_report.json"

KEY_CO2 = "indicators_co2_pollutant"
KEY_ENERGY = "indicators_energy_pollutant"
KEY_AIR = "indicators_air_pollutants"

_HELPER_MODULES = (_aggregate, _catalogue)
_DEFERRED_HELPER_MODULE_NAMES = ()


def validate(context):
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    context.stage(COMPUTE_STAGE)
    context.stage(EMISSIONS_STAGE)
    context.config(KEY_CO2)
    context.config(KEY_ENERGY)
    context.config(KEY_AIR)


def read_settings(context) -> dict:
    settings = {"co2": context.config(KEY_CO2), "energy": context.config(KEY_ENERGY), "air": context.config(KEY_AIR)}
    for key, name in ((KEY_CO2, "co2"), (KEY_ENERGY, "energy")):
        if not isinstance(settings[name], str) or not settings[name]:
            raise ValueError(f"{key} has no default; name the pollutant of the emission output, got {settings[name]!r}")
    if not isinstance(settings["air"], (list, tuple)) or not settings["air"]:
        raise ValueError(f"{KEY_AIR} has no default; list the air pollutants to report, got {settings['air']!r}")
    return settings


def climate_rows(pollutants: dict, residents: float, settings: dict) -> list:
    """``residents`` is the full-population count (sample count / sample size), like the totals."""
    """Long-table rows from the emission summary's per-pollutant entries (kg, g/vehicle-km)."""
    needed = [settings["co2"], settings["energy"], *settings["air"]]
    missing = [name for name in needed if name not in pollutants]
    if missing:
        raise ValueError(f"pollutants {missing} are not in the emission output (present: {sorted(pollutants)})")
    if residents <= 0:
        raise ValueError("no residents: per-resident climate indicators cannot be computed")
    base = {"zone_system": "study_area", "zone_id": "study_area"}
    co2 = pollutants[settings["co2"]]
    rows = [
        {**base, "indicator_id": "CI01", "qualifier": settings["co2"], "value": co2["total_kg"] / 1000.0,
         "unit": "t per average working day"},
        {**base, "indicator_id": "CI03", "qualifier": "territorial_per_resident", "value": co2["total_kg"] / residents,
         "unit": "kg per resident and average working day", "numerator": co2["total_kg"],
         "denominator": float(residents)},
        {**base, "indicator_id": "CI04", "qualifier": settings["co2"], "value": co2["gram_per_vehicle_km"],
         "unit": "g per vehicle-km"},
        {**base, "indicator_id": "CI06", "qualifier": settings["energy"],
         "value": pollutants[settings["energy"]]["gram_per_vehicle_km"],
         "unit": "MJ per vehicle-km (emission output's per-vehicle-km value of the energy column)"},
    ]
    for name in settings["air"]:
        total = pollutants[name]["total_kg"]
        rows.append({**base, "indicator_id": "CI05", "qualifier": name, "value": total,
                     "unit": "kg per average working day"})
        rows.append({**base, "indicator_id": "CI05", "qualifier": f"{name}/per_resident",
                     "value": total * 1000.0 / residents, "unit": "g per resident and average working day"})
    return rows


def execute(context):
    settings = read_settings(context)
    computed = context.stage(COMPUTE_STAGE)
    emissions = context.stage(EMISSIONS_STAGE)
    rows = climate_rows(emissions["summary"]["pollutants"], float(computed["residents_scaled"]), settings)
    long = _aggregate.totals_to_long(rows)
    catalogue = _catalogue.load()
    coverage = _catalogue.check_coverage(catalogue, set(long["indicator_id"]), status="pending_emission_factors")
    stage_dir = Path(context.path())
    long.to_csv(stage_dir / LONG_FILE_NAME, index=False)
    report = {"stage": __name__, "classification": "model output; compared to no reference value",
              "settings": settings, "residents_scaled": float(computed["residents_scaled"]), "coverage": coverage,
              "annual_values": "not computed (class-specific factors; see catalogue settings)"}
    with open(stage_dir / REPORT_FILE_NAME, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("%s %d climate rows for %.0f residents (scaled)", _LOG_TAG, len(long), computed["residents_scaled"])
    return {"long_path": LONG_FILE_NAME, "report_path": REPORT_FILE_NAME}
