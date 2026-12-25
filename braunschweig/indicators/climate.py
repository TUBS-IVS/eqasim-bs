"""synpp stage: climate indicators from the post-run emissions and the computed indicators.

Reads the summary of ``braunschweig.emissions.summary`` (#688, ADR-0209), the per-link and the
per-vehicle-type emission files of ``braunschweig.emissions.events``, the vehicle-type lookups of
``braunschweig.emissions.inputs`` and, from ``braunschweig.indicators.compute``, the
resident count, the zone of every link, the zone areas and the long table; writes
``climate_indicators_long.csv`` (same columns as the long table),
``climate_indicator_relations_gemeinde.csv`` and ``climate_indicators_report.json`` into its own
stage directory. Produces every catalogue id with status ``pending_emission_factors`` and refuses to
finish otherwise.

Until the HBEFA 5.1 tables are prepared for the emission chain (issue 688) it cannot run, so this
stage cannot either; its tests use a hand-made emission summary and per-link file.

The pollutant names are those of MATSim's emission output for the configured HBEFA tables. The CO2
quantity defaults to ``CO2_rep`` (HBEFA's reported, fossil CO2; owner decision E2 of 2026-12-11,
ADR-0221) and the energy column to ``FC_MJ`` (final energy in MJ, the only energy column of the
contrib). The air pollutants have NO default: which of them are reported is not decided. A
configured pollutant missing from the emission output raises.

No annual value is written: the model simulates one average working day and the factor to a year
differs by vehicle class (cars against trucks); the class rows below are the input such a factor
needs. The regional factors are committed as a reference table (data record
``bast_annual_factors_2024``, issue 838) and applied in reporting only: annualisation is a documented
post-processing step (catalogue, setting note ``annualisation``), not a silent default.

``CI03`` is the TERRITORIAL emission divided by the residents (scaled to the full population): the
study-area sum of ``CI14`` for the CO2 quantity (links inside the municipality union, up to 24:00)
over the residents of the same municipalities, so numerator and denominator share one territory. A
comparison ratio in the sense of BISKO, not a per-capita footprint (through traffic counts,
residents' driving beyond the network does not). The residents' footprint is ``CI07``. The
report writes the whole-network total (``CI01``) beside it; the earlier definition is recorded in
ADR-0221 D14 (2b).

Two coverages meet in this stage and are kept apart by name:

* ``CI01``, ``CI05`` and ``CI15`` come from the summary: the WHOLE network and the whole simulated
  time (the per-vehicle-type output of the tool, which does not stop at 24:00); their zone id
  ``study_area`` names the model network here, not the municipality union;
* ``CI01``, ``CI04`` and ``CI15`` are also split by vehicle class (issue 837; qualifier
  ``<pollutant>/<class>``, classes ``car`` and ``heavy_truck`` of
  ``braunschweig.emissions.totals``): the summary's ``vehicle_classes``, summed from the same
  per-vehicle-type file as the totals, and per vehicle-km over the class's OWN whole-network
  vehicle-km (never over the territorial TS01). An emitting type whose HBEFA category has no class
  is ``unclassified``: it gets no row, its share (of the emitting vehicle-km, of the CO2 quantity
  and of the energy) is warned about and written to the report, and above
  ``indicators_max_unclassified_vehicle_share`` the stage stops, since the class rows would then
  not add up to the total. The report sets the sum over the classes against the total;
* ``CI15`` is also split by HBEFA technology of the vehicle type (not by delivered energy carrier):
  ``emissions_per_vehicle_type.csv`` of the tool (the energy column in MJ, already scaled, no cut
  at 24:00, the file the summary totals come from) summed per ``technology`` of the vehicle type
  in the pre-check of the inputs stage. A missing pre-check or a type with energy that the pre-check
  does not know raises (the emission summary refuses both already, so neither is reachable from a
  run). The report sets the sum over technologies against the summary total;
* ``CI14`` comes from ``emissions_per_link.csv`` of the tool: grams per link (the energy column in
  MJ), already scaled by 1 / sample size, ending at 24:00. Only links inside the municipality union
  (the territory) reach a zone; a link belongs to the zone of its first vertex. The report sets the
  study-area sum against the sum over all links of the file and the summary's ``before_24h_kg``,
  so the reader sees what the zone values cover, and warns when the two differ by more than
  ``indicators_ci14_max_relative_difference``. ``CI03`` is derived from the CI14 study-area sum.

The gradient check of MOB-06 (``relations``) runs in the compute stage on its own table, which
holds no climate indicator. This stage evaluates again, with the same function and rules, every
hypothesis that names an indicator the compute stage did not produce, on the municipality rows of
both tables. A hypothesis whose indicator exists in neither (CI07 until a reader of the optional
per-vehicle emission events is built) stays ``indicator_missing``.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.emissions import totals as _emission_totals
from braunschweig.indicators import aggregate as _aggregate
from braunschweig.indicators import catalogue as _catalogue
from braunschweig.indicators import relations as _relations
from braunschweig.indicators import zones as _zones

logger = logging.getLogger(__name__)
_LOG_TAG = "[indicators.climate]"

COMPUTE_STAGE = "braunschweig.indicators.compute"
EMISSIONS_STAGE = "braunschweig.emissions.summary"
EVENTS_STAGE = "braunschweig.emissions.events"
INPUTS_STAGE = "braunschweig.emissions.inputs"
#: ``unit_total`` the emission summary writes for a mass component and for the energy column FC_MJ
#: (``braunschweig.emissions.totals.component_units``: total_kg = tool value / 1000).
MASS_UNIT_TOTAL = "kg"
ENERGY_UNIT_TOTAL = "GJ"
PER_LINK_ID_COLUMN = "linkId"
LONG_FILE_NAME = "climate_indicators_long.csv"
RELATIONS_FILE_NAME = "climate_indicator_relations_gemeinde.csv"
REPORT_FILE_NAME = "climate_indicators_report.json"

KEY_CO2 = "indicators_co2_pollutant"
KEY_ENERGY = "indicators_energy_pollutant"
KEY_AIR = "indicators_air_pollutants"
#: Owner decision E2 of 2026-12-11 (ADR-0221): the CO2 rows report HBEFA's CO2_rep (fossil CO2, tank-to-wheel);
#: the greenhouse-gas row CI02 is CO2e from final energy and the BISKO factors, not an HBEFA pollutant.
DEFAULT_CO2_POLLUTANT = "CO2_rep"
#: The contrib's final-energy column (MJ); CI06, CI15 and the CI02 input read it.
DEFAULT_ENERGY_POLLUTANT = "FC_MJ"
#: Relative difference between the per-link file's sum and the summary's before-24:00 value above
#: which the stage warns (both come from one tool run and should agree; see catalogue settings).
KEY_MAX_RELATIVE_DIFFERENCE = "indicators_ci14_max_relative_difference"
DEFAULT_MAX_RELATIVE_DIFFERENCE = 0.01
#: Largest share of the emitting vehicle-km, the CO2 quantity or the energy that may come from vehicle
#: types without a vehicle class before the stage stops (see catalogue settings; issue 837).
KEY_MAX_UNCLASSIFIED_SHARE = "indicators_max_unclassified_vehicle_share"
DEFAULT_MAX_UNCLASSIFIED_SHARE = 0.0
#: Negative per-link values allowed per pollutant, as a share of its per-link total. HBEFA's negative
#: cold-start excess (NOx, NO2; ADR-0209 B7) makes a few links slightly negative in the tool's file;
#: they are kept (no clipping), counted and reported. Above the bound the stage raises.
KEY_MAX_NEGATIVE_LINK_SHARE = "indicators_max_negative_link_share"
DEFAULT_MAX_NEGATIVE_LINK_SHARE = _emission_totals.DEFAULT_MAX_NEGATIVE_LINK_SHARE

_GRAMS_PER_TONNE = 1.0e6
_GRAMS_PER_KILOGRAM = 1.0e3
_MEGAJOULES_PER_MEGAWATT_HOUR = 3600.0
_KILOGRAMS_PER_TONNE = 1000.0

_HELPER_MODULES = (_aggregate, _catalogue, _relations, _zones, _emission_totals)
#: Import closure of zones (ADR-0136): the ARS->AGS key of the RegioStaR stage module.
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.data.bbsr.regiostar",)


def validate(context):
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    context.stage(COMPUTE_STAGE)
    context.stage(EMISSIONS_STAGE)
    context.stage(EVENTS_STAGE)
    context.stage(INPUTS_STAGE)
    context.config(KEY_CO2, DEFAULT_CO2_POLLUTANT)
    context.config(KEY_ENERGY, DEFAULT_ENERGY_POLLUTANT)
    context.config(KEY_AIR)
    context.config(KEY_MAX_RELATIVE_DIFFERENCE, DEFAULT_MAX_RELATIVE_DIFFERENCE)
    context.config(KEY_MAX_UNCLASSIFIED_SHARE, DEFAULT_MAX_UNCLASSIFIED_SHARE)
    context.config(KEY_MAX_NEGATIVE_LINK_SHARE, DEFAULT_MAX_NEGATIVE_LINK_SHARE)


def read_settings(context) -> dict:
    settings = {"co2": context.config(KEY_CO2), "energy": context.config(KEY_ENERGY), "air": context.config(KEY_AIR),
                "max_relative_difference": context.config(KEY_MAX_RELATIVE_DIFFERENCE),
                "max_unclassified_share": context.config(KEY_MAX_UNCLASSIFIED_SHARE),
                "max_negative_link_share": context.config(KEY_MAX_NEGATIVE_LINK_SHARE)}
    for key, name in ((KEY_CO2, "co2"), (KEY_ENERGY, "energy")):
        if not isinstance(settings[name], str) or not settings[name]:
            raise ValueError(f"{key} must name a pollutant of the emission output, got {settings[name]!r}")
    if not isinstance(settings["air"], (list, tuple)) or not settings["air"]:
        raise ValueError(f"{KEY_AIR} has no default; list the air pollutants to report, got {settings['air']!r}")
    if settings["energy"] in settings["air"]:
        # CI05 and CI14 label an air pollutant in kg; the energy column is MJ (its summary total MJ / 1000).
        raise ValueError(f"{KEY_AIR} lists the energy pollutant {settings['energy']!r} ({KEY_ENERGY}); an energy "
                         "column is no air pollutant and would be labelled as kg")
    names = [settings["co2"], settings["energy"], *settings["air"]]
    if len(set(names)) != len(names):
        # A name used twice would overwrite its unit (t against kg) and duplicate a per-link column.
        raise ValueError(f"{KEY_CO2}, {KEY_ENERGY} and {KEY_AIR} must name distinct pollutants, got {names}")
    tolerance = settings["max_relative_difference"]
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or tolerance < 0:
        raise ValueError(f"{KEY_MAX_RELATIVE_DIFFERENCE} must be a non-negative number, got {tolerance!r}")
    share = settings["max_unclassified_share"]
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
        raise ValueError(f"{KEY_MAX_UNCLASSIFIED_SHARE} must be a share in [0, 1], got {share!r}")
    return settings


def check_mass_units(pollutants: dict, settings: dict) -> dict:
    """Refuse a configured pollutant whose summary total is not in the unit the stage labels; return the report entry.

    CI01, CI03, CI05 and CI14 label the CO2 quantity and the air pollutants as masses, so their
    summary ``unit_total`` must be ``kg``; CI06, CI14 and CI15 convert the energy column's
    ``total_kg`` (tool MJ / 1000) to MWh, so its ``unit_total`` must be ``GJ``. A missing
    ``unit_total`` raises too: ``braunschweig.emissions.summary`` writes it for every pollutant
    (``braunschweig.emissions.totals.component_units``), so a summary without it is not one this
    stage can read.
    """
    expected = {settings["co2"]: MASS_UNIT_TOTAL, **{name: MASS_UNIT_TOTAL for name in settings["air"]},
                settings["energy"]: ENERGY_UNIT_TOTAL}
    missing = sorted(name for name in expected if "unit_total" not in pollutants.get(name, {}))
    if missing:
        raise ValueError(f"the emission summary names no unit_total for {missing}; braunschweig.emissions.summary "
                         "writes one per pollutant, so the summary comes from an older emission chain: re-run it")
    wrong = {name: pollutants[name]["unit_total"] for name, unit in expected.items()
             if pollutants[name]["unit_total"] != unit}
    if wrong:
        raise ValueError(f"the emission summary gives {wrong} as the unit of the total of these configured pollutants; "
                         f"{KEY_CO2} and {KEY_AIR} must name mass components ({MASS_UNIT_TOTAL}) and "
                         f"{KEY_ENERGY} the energy column ({ENERGY_UNIT_TOTAL})")
    return {"checked": {name: unit for name, unit in expected.items()},
            "note": "unit_total of every configured pollutant checked against the unit the stage labels: kg for the "
                    "CO2 quantity and the air pollutants, GJ for the energy column (tool MJ / 1000)"}


def climate_rows(pollutants: dict, residents: float, settings: dict) -> list:
    """Long-table rows from the emission summary's per-pollutant entries (kg, g/vehicle-km).

    ``residents`` is the full-population count (sample count / sample size), like the totals.
    """
    needed = [settings["co2"], settings["energy"], *settings["air"]]
    missing = [name for name in needed if name not in pollutants]
    if missing:
        raise ValueError(f"pollutants {missing} are not in the emission output (present: {sorted(pollutants)})")
    if residents <= 0:
        raise ValueError("no residents: per-resident climate indicators cannot be computed")
    base = {"zone_system": "study_area", "zone_id": "study_area"}
    co2 = pollutants[settings["co2"]]
    energy = pollutants[settings["energy"]]
    rows = [
        {**base, "indicator_id": "CI01", "qualifier": settings["co2"], "value": co2["total_kg"] / 1000.0,
         "unit": "t per average working day (whole network, whole simulated time)"},
        {**base, "indicator_id": "CI04", "qualifier": settings["co2"], "value": co2["gram_per_vehicle_km"],
         "unit": "g per vehicle-km"},
        {**base, "indicator_id": "CI06", "qualifier": settings["energy"],
         "value": energy["gram_per_vehicle_km"],
         "unit": "MJ per vehicle-km (emission output's per-vehicle-km value of the energy column)"},
        # The summary's "kg" of the energy column is MJ / 1000 (the tool writes FC_MJ in MJ where the
        # other columns are grams): total_kg * 1000 is MJ, / 3600 gives MWh.
        {**base, "indicator_id": "CI15", "qualifier": settings["energy"],
         "value": energy["total_kg"] * 1000.0 / _MEGAJOULES_PER_MEGAWATT_HOUR,
         "unit": "MWh per average working day (whole network, whole simulated time, as CI01)"},
    ]
    for name in settings["air"]:
        total = pollutants[name]["total_kg"]
        rows.append({**base, "indicator_id": "CI05", "qualifier": name, "value": total,
                     "unit": "kg per average working day (whole network, whole simulated time)"})
        rows.append({**base, "indicator_id": "CI05", "qualifier": f"{name}/per_resident",
                     "value": total * 1000.0 / residents,
                     "unit": "g per resident and average working day (whole network, whole simulated time)"})
    return rows


def vehicle_class_rows(summary: dict, settings: dict) -> tuple:
    """CI01, CI04 and CI15 rows per vehicle class from the emission summary, and the report entry.

    ``summary["vehicle_classes"]`` (``braunschweig.emissions.totals``): per class the kilograms per
    pollutant (the energy column MJ / 1000), the class's own scaled vehicle-km and the value per
    vehicle-km over them. A class that does not drive gets its totals but no CI04 row (the value is
    undefined, not zero). Raises when the summary has no classes (an older emission chain), or when
    the ``unclassified`` share of the emitting vehicle-km, the CO2 quantity or the energy exceeds
    ``max_unclassified_share``; any share above zero is warned about.
    """
    classes = summary.get("vehicle_classes")
    if classes is None:
        raise ValueError("the emission summary has no vehicle_classes; braunschweig.emissions.summary writes them "
                         "since issue 837, so the summary comes from an older emission chain: re-run it")
    co2, energy = settings["co2"], settings["energy"]
    pollutants = summary["pollutants"]
    unclassified = classes[_emission_totals.UNCLASSIFIED]
    shares = {
        "emitting_vehicle_km": unclassified["share_of_emitting_vehicle_km"] or 0.0,
        co2: (unclassified["kilograms"][co2] / pollutants[co2]["total_kg"] if pollutants[co2]["total_kg"] > 0 else 0.0),
        energy: (unclassified["kilograms"][energy] / pollutants[energy]["total_kg"]
                 if pollutants[energy]["total_kg"] > 0 else 0.0),
    }
    largest = max(shares.values())
    types = summary.get("unclassified_vehicle_types", [])
    if largest > settings["max_unclassified_share"]:
        raise ValueError(f"vehicle types without a vehicle class ({types[:10]}) carry the shares {shares}, above "
                         f"{KEY_MAX_UNCLASSIFIED_SHARE}={settings['max_unclassified_share']}; give their HBEFA "
                         "category a class in braunschweig.emissions.totals.VEHICLE_CLASS_BY_HBEFA_CATEGORY or "
                         "raise the bound")
    if largest > 0:
        logger.warning("%s vehicle types without a vehicle class (%s) carry the shares %s; the class rows of CI01, "
                       "CI04 and CI15 do not add up to their totals by that much", _LOG_TAG, types[:10], shares)
    base = {"zone_system": "study_area", "zone_id": "study_area"}
    rows = []
    not_driving = []
    for name in _emission_totals.VEHICLE_CLASSES:
        entry = classes[name]
        rows.append({**base, "indicator_id": "CI01", "qualifier": f"{co2}/{name}",
                     "value": entry["kilograms"][co2] / _KILOGRAMS_PER_TONNE,
                     "unit": "t per average working day (whole network, whole simulated time, by vehicle class)"})
        rows.append({**base, "indicator_id": "CI15", "qualifier": f"{energy}/{name}",
                     "value": entry["kilograms"][energy] * 1000.0 / _MEGAJOULES_PER_MEGAWATT_HOUR,
                     "unit": "MWh per average working day (whole network, whole simulated time, by vehicle class)"})
        per_km = entry["per_vehicle_km"][co2]
        if per_km is None:
            not_driving.append(name)
            continue
        rows.append({**base, "indicator_id": "CI04", "qualifier": f"{co2}/{name}", "value": per_km,
                     "unit": "g per vehicle-km (the vehicle class's own whole-network vehicle-km)",
                     "numerator": entry["kilograms"][co2] * _GRAMS_PER_KILOGRAM,
                     "denominator": entry["vehicle_km_scaled"]})
    if not_driving:
        logger.warning("%s vehicle classes %s drive no vehicle-km: no CI04 row for them", _LOG_TAG, not_driving)
    report = {
        "classes": {name: {"vehicle_types": len(classes[name]["vehicle_types"]),
                           "vehicle_km_scaled": classes[name]["vehicle_km_scaled"],
                           f"{co2}_kg": classes[name]["kilograms"][co2],
                           f"{energy}_mwh": classes[name]["kilograms"][energy] * 1000.0 / _MEGAJOULES_PER_MEGAWATT_HOUR}
                    for name in (*_emission_totals.VEHICLE_CLASSES, _emission_totals.UNCLASSIFIED)},
        "sum_over_classes": {pollutant: sum(classes[name]["kilograms"][pollutant]
                                            for name in _emission_totals.VEHICLE_CLASSES)
                             for pollutant in (co2, energy)},
        "summary_total_kg": {pollutant: pollutants[pollutant]["total_kg"] for pollutant in (co2, energy)},
        "unclassified_vehicle_types": types,
        "unclassified_shares": shares,
        "classes_without_vehicle_km": not_driving,
        "note": "Classes by the HBEFA vehicle category of the vehicle type (braunschweig.emissions.totals); CI04 per "
                "class over the class's own whole-network vehicle-km. sum_over_classes and summary_total_kg are in "
                "the summary's units (kg; for the energy column MJ / 1000) and differ only by the unclassified part.",
    }
    logger.info("%s CI01/CI04/CI15 by vehicle class: %s", _LOG_TAG,
                {name: {"vehicle_km_scaled": round(entry["vehicle_km_scaled"], 1)}
                 for name, entry in classes.items()})
    return rows, report


def territorial_per_resident_row(study_area_co2_kg: float, residents: float) -> dict:
    """CI03: the CO2 quantity on the links inside the municipality union (the CI14 study-area sum, up
    to 24:00) divided by the residents of the same municipalities (full-population count)."""
    if residents <= 0:
        raise ValueError("no residents: per-resident climate indicators cannot be computed")
    return {"zone_system": "study_area", "zone_id": "study_area", "indicator_id": "CI03",
            "qualifier": "territorial_per_resident", "value": study_area_co2_kg / residents,
            "unit": "kg per resident and average working day (territory: links inside the municipality union, "
                    "up to 24:00)",
            "numerator": study_area_co2_kg, "denominator": float(residents)}


def energy_by_technology(grams: dict, lookups, energy: str, summary_total_kg: float) -> tuple:
    """CI15 rows per technology (MWh per average working day) and the report entry.

    ``grams``: ``{(vehicle type, pollutant): value}`` of the per-vehicle-type file (the energy
    column in MJ); ``lookups``: the pre-check of ``braunschweig.emissions.inputs`` (``types``: each
    ``type_id`` with its ``technology``). ``summary_total_kg`` is the summary's total of the energy
    column (MJ / 1000), set against the sum over technologies.

    Guards, not behaviour: the emission chain cannot hand over a missing pre-check (the summary
    stage reads its ``types``) nor a type with positive energy the pre-check does not know (the
    summary raises on it, ``braunschweig.emissions.totals``), so both raise here as well instead of
    writing a total-only or an ``unknown`` row. A type the pre-check does not know with zero energy
    is counted in the report and adds nothing.
    """
    megajoules_by_type = {vehicle_type: value for (vehicle_type, pollutant), value in grams.items()
                          if pollutant == energy}
    if not megajoules_by_type:
        raise ValueError(f"the per-vehicle-type emission file holds no row of the energy pollutant {energy!r}")
    if lookups is None:
        raise ValueError("the inputs stage handed over no lookup pre-check; the emission summary cannot have run "
                         "without one, so the emission outputs and the inputs stage disagree")
    summary_total_mwh = summary_total_kg * 1000.0 / _MEGAJOULES_PER_MEGAWATT_HOUR
    technology_of = {entry["type_id"]: entry["technology"] for entry in lookups["types"]}
    unknown = {vehicle_type: megajoules for vehicle_type, megajoules in megajoules_by_type.items()
               if vehicle_type not in technology_of}
    with_energy = sorted(vehicle_type for vehicle_type, megajoules in unknown.items() if megajoules > 0)
    if with_energy:
        raise ValueError(f"{len(with_energy)} vehicle types with energy are unknown to the lookup pre-check, e.g. "
                         f"{with_energy[:5]}; the emission summary refuses them too, so the inputs differ")
    megajoules_by_technology = {}
    for vehicle_type, megajoules in sorted(megajoules_by_type.items()):
        if vehicle_type in unknown:
            continue
        technology = technology_of[vehicle_type]
        megajoules_by_technology[technology] = megajoules_by_technology.get(technology, 0.0) + megajoules
    total_megajoules = sum(megajoules_by_technology.values())
    rows = [{"zone_system": "study_area", "zone_id": "study_area", "indicator_id": "CI15",
             "qualifier": f"{energy}/{technology}", "value": megajoules / _MEGAJOULES_PER_MEGAWATT_HOUR,
             "unit": "MWh per average working day (whole network, whole simulated time, by technology)"}
            for technology, megajoules in sorted(megajoules_by_technology.items())]
    report = {"mwh_by_technology": {technology: megajoules / _MEGAJOULES_PER_MEGAWATT_HOUR
                                    for technology, megajoules in sorted(megajoules_by_technology.items())},
              "sum_over_technologies_mwh": total_megajoules / _MEGAJOULES_PER_MEGAWATT_HOUR,
              "summary_total_mwh": summary_total_mwh,
              "unknown_vehicle_types_without_energy": sorted(unknown)}
    logger.info("%s CI15 by technology: %.3f MWh over %d technologies against the summary total %.3f MWh; %d "
                "types unknown to the pre-check, all without energy", _LOG_TAG, report["sum_over_technologies_mwh"],
                len(rows), summary_total_mwh, len(unknown))
    return rows, report


def read_per_link(path: Path, pollutants: list,
                  max_negative_share: float = DEFAULT_MAX_NEGATIVE_LINK_SHARE) -> tuple[pd.DataFrame, dict]:
    """The per-link emissions (grams; the energy column in MJ) for the configured pollutants, and the
    negative-value counts per pollutant.

    Negative values are allowed up to ``max_negative_share`` of the pollutant's per-link total
    (``braunschweig.emissions.totals.check_negative_link_values``); above it this raises.
    """
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: braunschweig.emissions.events writes it (MATSim "
                                "AirPollutionAnalysis); re-run the emission chain")
    frame = pd.read_csv(path, dtype={PER_LINK_ID_COLUMN: str})
    missing = [name for name in [PER_LINK_ID_COLUMN, *pollutants] if name not in frame.columns]
    if missing:
        raise ValueError(f"{path} lacks the columns {missing} (present: {list(frame.columns)})")
    if frame[PER_LINK_ID_COLUMN].duplicated().any():
        raise ValueError(f"{path} names a link more than once, e.g. "
                         f"{frame.loc[frame[PER_LINK_ID_COLUMN].duplicated(), PER_LINK_ID_COLUMN].iloc[0]!r}")
    for name in pollutants:
        try:
            frame[name] = pd.to_numeric(frame[name], errors="raise")
        except (ValueError, TypeError) as error:
            raise ValueError(f"{path}: column {name!r} holds a non-numeric value ({error})") from error
    negatives = {}
    for name in pollutants:
        below = frame.loc[frame[name] < 0, name]
        negatives[name] = _emission_totals.check_negative_link_values(
            str(path), name, int(len(below)), float(below.sum()), float(frame[name].sum()), max_negative_share)
    return frame[[PER_LINK_ID_COLUMN, *pollutants]].rename(columns={PER_LINK_ID_COLUMN: "link"}), negatives


def read_zone_areas(path: Path) -> dict:
    areas = pd.read_csv(path, dtype={"zone_system": str, "zone_id": str}, keep_default_na=False)
    return {(row.zone_system, row.zone_id): float(row.area_km2) for row in areas.itertuples(index=False)}


def zone_emission_rows(per_link: pd.DataFrame, link_zones: pd.DataFrame, areas: dict, settings: dict) -> tuple:
    """CI14 rows per zone system, zone and configured pollutant, plus the coverage counts.

    ``per_link``: column ``link`` and one column per pollutant (grams; the energy column in MJ);
    ``link_zones``: column ``link`` and one column per ``zones.ZONE_SYSTEMS``, plus ``settlement_type``
    when the compute stage ran with a settlement unit layer. A link of the emission file that the
    network does not know is a broken join key and raises; a link outside the municipality union is
    outside the territory and reaches no row (it is counted). A zone without a land area
    (``zones.has_area``: the class outside every settlement unit) gets its totals but no per-km2 row.
    """
    co2, energy, air = settings["co2"], settings["energy"], list(settings["air"])
    units = {co2: (_GRAMS_PER_TONNE, "t per average working day (territory, up to 24:00)"),
             energy: (_MEGAJOULES_PER_MEGAWATT_HOUR, "MWh per average working day (territory, up to 24:00)")}
    for name in air:
        units[name] = (_GRAMS_PER_KILOGRAM, "kg per average working day (territory, up to 24:00)")
    pollutants = list(units)
    # many_to_one: a link id twice in link_zones would count its emissions twice.
    joined = per_link.merge(link_zones, on="link", how="left", indicator=True, validate="many_to_one")
    unknown = joined.loc[joined["_merge"] == "left_only", "link"]
    if len(unknown):
        raise ValueError(f"{len(unknown)} links of the per-link emission file are not in the network of the compute stage, "
                         f"e.g. {sorted(unknown)[:5]}: the emission output and the indicator archive disagree")
    inside_study_area = joined["study_area"] != _zones.UNASSIGNED
    counts = {"links_in_emission_file": int(len(per_link)), "links_matched": int(len(joined)),
              "links_outside_territory": int((~inside_study_area).sum())}
    rows = []
    for system in _zones.active_zone_systems(_zones.SETTLEMENT_TYPE_SYSTEM in link_zones.columns):
        inside = joined[joined[system] != _zones.UNASSIGNED]
        sums = inside.groupby(system)[pollutants].sum()
        for zone_id, values in sums.iterrows():
            zone_id = str(zone_id)
            for name in pollutants:
                divisor, unit = units[name]
                rows.append({"indicator_id": "CI14", "qualifier": name, "zone_system": system, "zone_id": zone_id,
                             "value": float(values[name]) / divisor, "unit": unit})
            if not _zones.has_area(zone_id):
                continue
            area = _zones.area_km2(system, zone_id, areas)
            if not area > 0:
                raise ValueError(f"zone {system}/{zone_id} has links but no positive area ({area!r}) in the compute "
                                 "stage's zone areas")
            rows.append({"indicator_id": "CI14", "qualifier": f"{co2}/per_km2", "zone_system": system,
                         "zone_id": zone_id, "value": float(values[co2]) / _GRAMS_PER_TONNE / area,
                         "unit": "t per km2 and average working day (territory, up to 24:00)",
                         "numerator": float(values[co2]) / _GRAMS_PER_TONNE, "denominator": area})
    # Coverage in the summary's units (kg; for the energy column MJ / 1000, as the summary has it).
    coverage = {}
    for name in pollutants:
        coverage[name] = {"study_area_kg": float(joined.loc[inside_study_area, name].sum()) / _GRAMS_PER_KILOGRAM,
                          "all_links_kg": float(joined[name].sum()) / _GRAMS_PER_KILOGRAM}
    return rows, counts, coverage


#: Columns of the compute stage's long table the gradient check reads.
_RELATION_INPUT_COLUMNS = ["indicator_id", "qualifier", "zone_system", "zone_id", "group_dimension", "value",
                           "low_sample"]


def climate_relations(compute_long: pd.DataFrame, climate_long: pd.DataFrame, catalogue: dict) -> pd.DataFrame:
    """The gradient check for the hypotheses the compute stage cannot evaluate.

    Only hypotheses with a side outside the ids of ``compute_long`` are evaluated, on the union of
    both tables, by :func:`relations.gemeinde_correlations` (same rules, same columns).
    """
    pending = _relations.hypotheses_beyond(catalogue, set(compute_long["indicator_id"]))
    union = pd.concat([compute_long[_RELATION_INPUT_COLUMNS], climate_long[_RELATION_INPUT_COLUMNS]],
                      ignore_index=True)
    return _relations.gemeinde_correlations(union, pending)


def read_compute_long(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: braunschweig.indicators.compute writes it; re-run that stage")
    long = pd.read_csv(path, usecols=_RELATION_INPUT_COLUMNS,
                       dtype={"indicator_id": str, "qualifier": str, "zone_system": str, "zone_id": str,
                              "group_dimension": str})
    long["low_sample"] = long["low_sample"].astype(bool)
    return long


def execute(context):
    settings = read_settings(context)
    computed = context.stage(COMPUTE_STAGE)
    emissions = context.stage(EMISSIONS_STAGE)
    pollutants = emissions["summary"]["pollutants"]
    rows = climate_rows(pollutants, float(computed["residents_scaled"]), settings)
    unit_check = check_mass_units(pollutants, settings)

    compute_dir = Path(context.path(COMPUTE_STAGE))
    link_zones = pd.read_csv(compute_dir / computed["link_zones_path"], dtype=str, keep_default_na=False)
    areas = read_zone_areas(compute_dir / computed["zone_areas_path"])
    names = [settings["co2"], settings["energy"], *settings["air"]]
    events_dir = Path(context.path(EVENTS_STAGE))
    # The events stage names its outputs in its result (issue 688, PR 759); never assume the file name here.
    # With the cordon cold-start correction on, the summary names corrected copies of the per-link and the
    # per-vehicle-type file (ADR-0209 B9); those match its totals, the tool's own files do not.
    emission_files = emissions.get("files", {})
    summary_dir = Path(context.path(EMISSIONS_STAGE))
    per_link_path = (summary_dir / emission_files["per_link"] if "per_link" in emission_files
                     else events_dir / context.stage(EVENTS_STAGE)["files"]["per_link"])
    per_link, negative_links = read_per_link(per_link_path, names, settings["max_negative_link_share"])
    zone_rows, link_counts, coverage = zone_emission_rows(per_link, link_zones, areas, settings)
    rows.extend(zone_rows)
    residents_scaled = float(computed["residents_scaled"])
    territorial_co2_kg = coverage[settings["co2"]]["study_area_kg"]
    rows.append(territorial_per_resident_row(territorial_co2_kg, residents_scaled))
    ci03_report = {"territorial_up_to_24h_kg": territorial_co2_kg,
                   "whole_network_total_kg": float(pollutants[settings["co2"]]["total_kg"]),
                   "residents_scaled": residents_scaled,
                   "note": "CI03 = territorial_up_to_24h_kg / residents_scaled (links inside the municipality "
                           "union, up to 24:00, the CI14 study-area sum); the whole-network total of CI01 is "
                           "written beside it for comparison and is not used."}
    per_vehicle_type_path = (summary_dir / emission_files["per_vehicle_type"] if "per_vehicle_type" in emission_files
                             else events_dir / context.stage(EVENTS_STAGE)["files"]["per_vehicle_type"])
    technology_rows, technology_report = energy_by_technology(
        _emission_totals.read_per_vehicle_type(per_vehicle_type_path), context.stage(INPUTS_STAGE)["lookups"],
        settings["energy"], pollutants[settings["energy"]]["total_kg"])
    technology_report["file"] = str(per_vehicle_type_path)
    rows.extend(technology_rows)
    class_rows, class_report = vehicle_class_rows(emissions["summary"], settings)
    # CI15 carries <energy>/<technology> and <energy>/<class>: a technology named like a class would merge two rows.
    clash = sorted(set(technology_report["mwh_by_technology"]) & set(_emission_totals.VEHICLE_CLASSES))
    if clash:
        raise ValueError(f"the HBEFA technologies {clash} are named like vehicle classes; the CI15 qualifiers "
                         f"<energy>/<technology> and <energy>/<class> would collide")
    rows.extend(class_rows)
    for name, entry in coverage.items():
        before = pollutants[name].get("before_24h_kg")
        entry["summary_before_24h_kg"] = before
        entry["summary_total_kg"] = pollutants[name]["total_kg"]
        entry["all_links_vs_before_24h_relative_difference"] = (
            entry["all_links_kg"] / before - 1.0 if before else None)
        difference = entry["all_links_vs_before_24h_relative_difference"]
        if difference is None:
            logger.warning("%s the summary has no before-24:00 value for %s: the per-link file cannot be checked "
                           "against it", _LOG_TAG, name)
        elif abs(difference) > settings["max_relative_difference"]:
            logger.warning("%s %s: the per-link file sums to %.1f kg, the summary's before-24:00 value is %.1f kg "
                           "(relative difference %.2f%%, bound %s=%s); the per-link file may come from another "
                           "tool run", _LOG_TAG, name, entry["all_links_kg"], before, 100.0 * difference,
                           KEY_MAX_RELATIVE_DIFFERENCE, settings["max_relative_difference"])

    long = _aggregate.totals_to_long(rows)
    catalogue = _catalogue.load()
    coverage_check = _catalogue.check_coverage(catalogue, set(long["indicator_id"]), status="pending_emission_factors")
    stage_dir = Path(context.path())
    long.to_csv(stage_dir / LONG_FILE_NAME, index=False)
    compute_long_path = compute_dir / computed["long_path"]
    relations = climate_relations(read_compute_long(compute_long_path), long, catalogue)
    relations.to_csv(stage_dir / RELATIONS_FILE_NAME, index=False)
    relation_status = dict(zip(relations["hypothesis_id"], relations["status"]))
    report = {"stage": __name__, "classification": "model output; compared to no reference value",
              "settings": settings, "residents_scaled": residents_scaled, "ci03": ci03_report,
              "coverage": coverage_check,
              "per_link": {"file": str(per_link_path), "counts": link_counts,
                           "pollutants": coverage, "negative_values": negative_links,
                           "note": "CI14 and CI03 cover the links inside the municipality union up to 24:00 (the "
                                   "tool's per-link file); CI01/CI05/CI15 cover the whole network and the whole "
                                   "simulated time. Values in kg; for the energy column MJ / 1000, as in the "
                                   "summary."},
              "energy_by_technology": technology_report,
              "vehicle_classes": class_report,
              "units": unit_check,
              "relations": {"file": RELATIONS_FILE_NAME, "compute_long": str(compute_long_path),
                            "status": relation_status,
                            "note": "Hypotheses naming an indicator the compute stage does not produce, evaluated "
                                    "on the municipality rows of both long tables (same rules as "
                                    "indicator_relations_gemeinde.csv of the compute stage)."},
              "annual_values": "not computed (class-specific factors; see catalogue settings)"}
    with open(stage_dir / REPORT_FILE_NAME, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    co2_cover = coverage[settings["co2"]]
    logger.info("%s per-link emissions: %d links in the file, %d matched, %d outside the territory; %s study area "
                "%.1f kg of %.1f kg on all links (summary before 24:00: %s kg)", _LOG_TAG,
                link_counts["links_in_emission_file"], link_counts["links_matched"],
                link_counts["links_outside_territory"], settings["co2"], co2_cover["study_area_kg"],
                co2_cover["all_links_kg"], co2_cover["summary_before_24h_kg"])
    logger.info("%s %d climate rows for %.0f residents (scaled)", _LOG_TAG, len(long), computed["residents_scaled"])
    logger.info("%s gradient check of %d hypotheses beyond the compute stage: %s", _LOG_TAG, len(relations),
                relation_status)
    return {"long_path": LONG_FILE_NAME, "relations_path": RELATIONS_FILE_NAME, "report_path": REPORT_FILE_NAME}
