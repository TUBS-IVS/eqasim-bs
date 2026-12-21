"""Aggregate the outputs of ``AirPollutionAnalysis`` (post-run emissions, #688).

Inputs are model output of the emissions tool, already multiplied by ``1 / sample size``:
``emissions_per_vehicle_type.csv`` (columns ``vehicleType,pollutant,value``, grams, whole
simulated time) and ``emissions_total.csv`` (columns ``Pollutant,kg``, emissions before 24:00
only). Nothing is scaled here. Totals are taken from the per-vehicle-type file because it has no
cut at 24:00; the difference to ``emissions_total.csv`` is reported as the after-24:00 share.

Vehicle-km come from the events (``braunschweig.emissions.vehicle_km``, sample values) and are
scaled by ``1 / sample size`` only for the derived indicator grams per vehicle-km.

Every vehicle type belongs to one group, from the pre-check of
``braunschweig.emissions.table_keys``:

* ``primary``: a fleet type answered by the detailed table;
* ``fallback``: a fleet type answered below it (technology average or average table);
* ``average_table_by_choice``: a type written as average on purpose (``default_car``,
  ``heavy_truck``), or every type under ``directlyTryAverageTable``;
* ``excluded``: a type that emits nothing by assumption (public transport, car passengers);
* ``unknown``: a type in the tool's output that the pre-check did not see.

Units. The tool writes every component in the unit of its HBEFA factor times km: grams for the
mass components, but MJ for ``FC_MJ`` and a particle count for ``PN``. The columns keep their
historical names (``total_kg`` = tool value / 1000, ``gram_per_vehicle_km`` = tool value per
vehicle-km); ``unit_total`` and ``unit_per_vehicle_km`` state per component what they hold
(``COMPONENT_BASE_UNITS``). A reader must take the unit from those, never from the column name.

A positive emission of an ``excluded`` or ``unknown`` type raises: it contradicts the view the
tool ran on, and the fallback share would be computed without it. Pollutants that only one of
the two files names are listed in the summary and warned about.

Vehicle classes (issue 837). Beside the quality groups, every type of an emitting group belongs to
one reporting class (``VEHICLE_CLASSES``: ``car``, ``heavy_truck``), taken from the HBEFA vehicle
category the emission chain itself gives the type (``vehicle_type_rules.csv`` for named types such
as ``heavy_truck``, the archive's engine attributes for the fleet types ``car_*``; the pre-check
entry's ``category``), so no type id is listed here. An emitting type whose category has no class
is counted as ``unclassified``, never dropped: its vehicle-km and emissions are kept in their own
entry and warned about, so the classes plus ``unclassified`` add up to the total. Excluded and
unknown types belong to no class (they emit nothing; their driving stays in their groups). Each
class carries its OWN whole-network vehicle-km, so its value per vehicle-km is never a mixed one.
"""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Iterable, Mapping

logger = logging.getLogger("braunschweig.emissions.totals")

GROUPS = ("primary", "fallback", "average_table_by_choice", "excluded", "unknown")
_EMITTING_GROUPS = ("primary", "fallback", "average_table_by_choice")
#: Reporting class of an HBEFA vehicle category (enum names of the contrib, as the pre-check writes them).
VEHICLE_CLASS_BY_HBEFA_CATEGORY = {"PASSENGER_CAR": "car", "HEAVY_GOODS_VEHICLE": "heavy_truck"}
VEHICLE_CLASSES = ("car", "heavy_truck")
#: Entry for emitting types whose HBEFA category has no reporting class (counted, never dropped).
UNCLASSIFIED = "unclassified"
_GRAMS_PER_KILOGRAM = 1000.0
#: Base unit of the tool's value per component when it is not grams (HBEFA 5.1 EF units MJ/vehkm and
#: #/vehkm, braunschweig/emissions/hbefa51_pollutants.csv). Every other component is in grams.
COMPONENT_BASE_UNITS = {"FC_MJ": "MJ", "PN": "particles"}
#: Unit of ``total_kg`` (= tool value / 1000) per base unit.
_THOUSAND_OF = {"g": "kg", "MJ": "GJ", "particles": "thousand particles"}


def component_units(pollutant: str) -> dict[str, str]:
    """``unit_total`` and ``unit_per_vehicle_km`` of one pollutant's summary columns."""
    base = COMPONENT_BASE_UNITS.get(pollutant, "g")
    return {"unit_total": _THOUSAND_OF[base], "unit_per_vehicle_km": f"{base} per vehicle-km"}
_METERS_PER_KILOMETER = 1000.0
#: An after-24:00 share below minus this counts as "more before 24:00 than in total" (the tool
#: writes its total file in kg with fewer digits than the per-type file in g).
_SHARE_TOLERANCE = 1e-6


#: Default bound on the negative per-link values of one pollutant: their summed magnitude over the
#: pollutant's per-link total. HBEFA 5.1 has negative cold-start excess factors (NOx, NO2), which the
#: tool keeps (ADR-0209 B7), so a link value below zero is legitimate; on the first real run they
#: summed to about 2e-8 of the total. Far more than this means the file is not what the tool wrote.
DEFAULT_MAX_NEGATIVE_LINK_SHARE = 1e-6


def check_negative_link_values(source: str, pollutant: str, negative_count: int, negative_sum: float,
                               total: float, max_negative_share: float) -> dict:
    """Allow negative per-link values of one pollutant up to a relative bound; raise above it.

    ``negative_sum`` is the sum of the negative values (<= 0), ``total`` the sum of all values of the
    pollutant. Returns the counts for a report. No value is changed: clipping would alter the total
    and hide the HBEFA behaviour. Raises ``ValueError`` when the negatives exceed
    ``max_negative_share`` of the total, or when there are negatives and the total is not positive.
    """
    if isinstance(max_negative_share, bool) or not isinstance(max_negative_share, (int, float)) \
            or not 0.0 <= max_negative_share <= 1.0:
        raise ValueError(f"the bound on negative per-link values must be a share in [0, 1], got {max_negative_share!r}")
    share = (-negative_sum / total) if total > 0 else (None if negative_count == 0 else float("inf"))
    entry = {"negative_links": int(negative_count), "negative_sum": float(negative_sum), "total": float(total),
             "negative_share": share, "max_negative_share": float(max_negative_share)}
    if negative_count and (share is None or share > max_negative_share):
        raise ValueError(
            f"{source}: {pollutant} has {negative_count} negative link values summing to {negative_sum:.6g} against a "
            f"per-link total of {total:.6g} (share {share:.3g}, allowed {max_negative_share:.3g}). Negative HBEFA "
            "cold-start excess explains only tiny amounts; this many point to a wrong file or a wrong correction")
    if negative_count:
        logger.info("[emissions.totals] %s: %s has %d negative link values (sum %.4g, %.2e of the total %.6g), "
                    "within the bound %.1e", source, pollutant, negative_count, negative_sum, share, total,
                    max_negative_share)
    return entry


def _rows(path: Path, columns: tuple[str, ...]) -> Iterable[dict]:
    with Path(path).open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        absent = [name for name in columns if name not in (reader.fieldnames or [])]
        if absent:
            raise ValueError(f"{path} lacks the columns {absent}; found {reader.fieldnames}")
        yield from reader


def read_per_vehicle_type(path: str | Path) -> dict[tuple[str, str], float]:
    """``{(vehicle type, pollutant): grams}`` from ``emissions_per_vehicle_type.csv``."""
    grams: dict[tuple[str, str], float] = {}
    for row in _rows(Path(path), ("vehicleType", "pollutant", "value")):
        key = (row["vehicleType"], row["pollutant"])
        if key in grams:
            raise ValueError(f"{path}: vehicle type and pollutant {key} occur twice")
        grams[key] = float(row["value"])
    if not grams:
        raise ValueError(f"{path} holds no emission rows")
    return grams


def read_total(path: str | Path) -> dict[str, float]:
    """``{pollutant: kg before 24:00}`` from ``emissions_total.csv``."""
    kilograms = {row["Pollutant"]: float(row["kg"]) for row in _rows(Path(path), ("Pollutant", "kg"))}
    if not kilograms:
        raise ValueError(f"{path} holds no emission rows")
    return kilograms


def group_of(type_entry: Mapping | None) -> str:
    """The group of one pre-check type entry (``None``: the pre-check did not see the type)."""
    if type_entry is None:
        return "unknown"
    if type_entry["excluded"]:
        return "excluded"
    if not type_entry["expects_detailed"]:
        return "average_table_by_choice"
    return "fallback" if type_entry["fallback"] else "primary"


def vehicle_class_of(type_entry: Mapping | None) -> str | None:
    """The reporting class of one pre-check type entry; ``None`` for an excluded or unknown type.

    An emitting type whose HBEFA category has no class is ``UNCLASSIFIED``.
    """
    if group_of(type_entry) not in _EMITTING_GROUPS:
        return None
    category = type_entry.get("category")
    if not category:
        raise ValueError(f"the pre-check entry of vehicle type {type_entry['type_id']!r} names no HBEFA category; "
                         "braunschweig.emissions.table_keys writes one per type, so the inputs stage is older: re-run it")
    return VEHICLE_CLASS_BY_HBEFA_CATEGORY.get(category, UNCLASSIFIED)


def _vehicle_classes(grams_by_type_and_pollutant: Mapping[tuple[str, str], float], vehicle_km: Mapping,
                     entries: Mapping[str, Mapping], pollutants: Iterable[str], sample_size: float,
                     emitting_km_sample: float) -> tuple[dict, dict, list]:
    """Whole-network vehicle-km per type, and per class the vehicle-km, totals and values per vehicle-km.

    Returns ``(vehicle_km_by_type, classes, unclassified_types)``. ``classes`` holds every name of
    ``VEHICLE_CLASSES`` and ``UNCLASSIFIED``, each with every pollutant (0 when no type emits it).
    """
    by_type = {}
    for type_id, driven in sorted(vehicle_km["by_type"].items()):
        entry = entries.get(type_id)
        km_sample = driven["meters"] / _METERS_PER_KILOMETER
        by_type[type_id] = {
            "vehicle_group": group_of(entry),
            "hbefa_category": entry.get("category") if entry is not None else None,
            "vehicle_class": vehicle_class_of(entry),
            "vehicle_km_sample": km_sample,
            "vehicle_km_scaled": km_sample / sample_size,
        }
    pollutants = sorted(pollutants)
    classes = {
        name: {"vehicle_types": [], "vehicle_km_sample": 0.0, "kilograms": dict.fromkeys(pollutants, 0.0)}
        for name in (*VEHICLE_CLASSES, UNCLASSIFIED)
    }
    for type_id, entry in sorted(entries.items()):
        name = vehicle_class_of(entry)
        if name is not None:
            classes[name]["vehicle_types"].append(type_id)
    for type_id, driven in by_type.items():
        if driven["vehicle_class"] is not None:
            classes[driven["vehicle_class"]]["vehicle_km_sample"] += driven["vehicle_km_sample"]
    unclassified_types = set()
    for (type_id, pollutant), grams in grams_by_type_and_pollutant.items():
        name = vehicle_class_of(entries.get(type_id))
        if name is None:
            continue  # excluded or unknown: zero by the check in summarize(), positive values raised there
        classes[name]["kilograms"][pollutant] += grams / _GRAMS_PER_KILOGRAM
        if name == UNCLASSIFIED and grams > 0:
            unclassified_types.add(type_id)
    unclassified_types |= {type_id for type_id, driven in by_type.items()
                           if driven["vehicle_class"] == UNCLASSIFIED and driven["vehicle_km_sample"] > 0}
    for entry in classes.values():
        entry["vehicle_km_scaled"] = entry["vehicle_km_sample"] / sample_size
        entry["share_of_emitting_vehicle_km"] = (
            entry["vehicle_km_sample"] / emitting_km_sample if emitting_km_sample > 0 else None)
        # The class's own vehicle-km: a value per vehicle-km over cars and trucks together is not a class value.
        entry["per_vehicle_km"] = {
            pollutant: (kilograms * _GRAMS_PER_KILOGRAM / entry["vehicle_km_scaled"]
                        if entry["vehicle_km_scaled"] > 0 else None)
            for pollutant, kilograms in entry["kilograms"].items()
        }
    return by_type, classes, sorted(unclassified_types)


def summarize(
    grams_by_type_and_pollutant: Mapping[tuple[str, str], float],
    kilograms_before_day_end: Mapping[str, float],
    vehicle_km: Mapping,
    type_entries: Iterable[Mapping],
    sample_size: float,
) -> dict:
    """Totals per pollutant and per group, the after-24:00 share and the fallback share by vehicle-km."""
    if not 0.0 < sample_size <= 1.0:
        raise ValueError(f"sample size {sample_size!r} must lie in (0, 1]")
    entries = {entry["type_id"]: entry for entry in type_entries}
    groups = {
        group: {"vehicle_types_driving": 0, "vehicle_km_sample": 0.0, "kilograms": {}} for group in GROUPS
    }
    meters_after_day_end = 0.0
    driving_types = set()
    for type_id, driven in vehicle_km["by_type"].items():
        group = groups[group_of(entries.get(type_id))]
        group["vehicle_km_sample"] += driven["meters"] / _METERS_PER_KILOMETER
        meters_after_day_end += driven["meters_after_day_end"]
        if driven["meters"] > 0:
            group["vehicle_types_driving"] += 1
            driving_types.add(type_id)

    # A positive emission outside the three emitting groups cannot be attributed: the fallback
    # share and the grams per vehicle-km would silently be computed without (or with) it.
    misplaced = {"unknown": set(), "excluded": set()}
    for (type_id, _), grams in grams_by_type_and_pollutant.items():
        group_name = group_of(entries.get(type_id))
        if grams > 0 and group_name in misplaced:
            misplaced[group_name].add(type_id)
    if misplaced["unknown"]:
        raise ValueError(
            f"the tool reports emissions for {len(misplaced['unknown'])} vehicle types the pre-check did not see "
            f"({sorted(misplaced['unknown'])[:10]}); the view and the tool's output do not belong together"
        )
    if misplaced["excluded"]:
        raise ValueError(
            f"the tool reports emissions for {len(misplaced['excluded'])} excluded vehicle types "
            f"({sorted(misplaced['excluded'])[:10]}), which emit nothing by assumption; the view did not "
            "mark them as non-HBEFA vehicles"
        )

    kilograms_total: dict[str, float] = {}
    emitting_types = set()
    for (type_id, pollutant), grams in sorted(grams_by_type_and_pollutant.items()):
        kilograms = grams / _GRAMS_PER_KILOGRAM
        kilograms_total[pollutant] = kilograms_total.get(pollutant, 0.0) + kilograms
        by_pollutant = groups[group_of(entries.get(type_id))]["kilograms"]
        by_pollutant[pollutant] = by_pollutant.get(pollutant, 0.0) + kilograms
        if grams > 0:
            emitting_types.add(type_id)

    emitting_km_sample = sum(groups[group]["vehicle_km_sample"] for group in _EMITTING_GROUPS)
    total_km_sample = sum(group["vehicle_km_sample"] for group in groups.values())
    emitting_km_scaled = emitting_km_sample / sample_size
    pollutants = {}
    for pollutant, kilograms in sorted(kilograms_total.items()):
        before = kilograms_before_day_end.get(pollutant)
        pollutants[pollutant] = {
            "total_kg": kilograms,
            "before_24h_kg": before,
            "after_24h_share": (1.0 - before / kilograms) if before is not None and kilograms > 0 else None,
            "gram_per_vehicle_km": (
                kilograms * _GRAMS_PER_KILOGRAM / emitting_km_scaled if emitting_km_scaled > 0 else None
            ),
            **component_units(pollutant),
        }
    for group in groups.values():
        group["vehicle_km_scaled"] = group["vehicle_km_sample"] / sample_size
        group["share_of_emitting_vehicle_km"] = (
            group["vehicle_km_sample"] / emitting_km_sample if emitting_km_sample > 0 else None
        )
    # The after-24:00 share needs both tool files to name a pollutant alike; say so when they do not.
    without_day_total = sorted(set(kilograms_total) - set(kilograms_before_day_end))
    without_type_rows = sorted(set(kilograms_before_day_end) - set(kilograms_total))
    above_total = sorted(
        pollutant for pollutant, entry in pollutants.items()
        if entry["after_24h_share"] is not None and entry["after_24h_share"] < -_SHARE_TOLERANCE
    )
    if without_day_total:
        logger.warning(
            "[emissions.summary] %d of %d pollutants have no value before 24:00 in the tool's total file, "
            "their after-24:00 share is unknown: %s", len(without_day_total), len(kilograms_total), without_day_total)
    if without_type_rows:
        logger.warning(
            "[emissions.summary] %d pollutants of the tool's total file are in no vehicle-type row and are "
            "missing from the totals: %s", len(without_type_rows), without_type_rows)
    if above_total:
        logger.warning(
            "[emissions.summary] %d pollutants have more emissions before 24:00 than over the whole time; "
            "the tool's two files disagree: %s", len(above_total), above_total)

    vehicle_km_by_type, classes, unclassified_types = _vehicle_classes(
        grams_by_type_and_pollutant, vehicle_km, entries, kilograms_total, sample_size, emitting_km_sample)
    class_km = ", ".join(
        f"{name} {entry['vehicle_km_sample']:.1f} ({100.0 * (entry['share_of_emitting_vehicle_km'] or 0.0):.1f}%)"
        for name, entry in classes.items())
    logger.info("[emissions.summary] emitting sample vehicle-km by vehicle class: %s", class_km)
    unclassified = classes[UNCLASSIFIED]
    if unclassified_types:
        logger.warning(
            "[emissions.summary] %d emitting vehicle types have an HBEFA category without a vehicle class (%s) and "
            "are reported as %r: %.1f sample vehicle-km, %s kg by pollutant; the car and heavy_truck rows alone do "
            "not add up to the total", len(unclassified_types), unclassified_types[:10], UNCLASSIFIED, unclassified["vehicle_km_sample"],
            {pollutant: kg for pollutant, kg in unclassified["kilograms"].items() if kg})

    fleet_km = groups["primary"]["vehicle_km_sample"] + groups["fallback"]["vehicle_km_sample"]
    summary = {
        "sample_size": sample_size,
        "pollutants": pollutants,
        "pollutants_without_day_total": without_day_total,
        "day_total_pollutants_without_type_rows": without_type_rows,
        "pollutants_with_day_total_above_total": above_total,
        "groups": groups,
        "emitting_vehicle_km_sample": emitting_km_sample,
        "emitting_vehicle_km_scaled": emitting_km_scaled,
        "fleet_vehicle_km_sample": fleet_km,
        "fallback_vehicle_km_share": groups["fallback"]["vehicle_km_sample"] / fleet_km if fleet_km > 0 else 0.0,
        "average_table_by_choice_vehicle_km_share": groups["average_table_by_choice"]["share_of_emitting_vehicle_km"],
        "vehicle_km_after_24h_share": (
            meters_after_day_end / _METERS_PER_KILOMETER / total_km_sample if total_km_sample > 0 else None
        ),
        "unknown_vehicle_link_entries": vehicle_km["unknown_vehicle_link_entries"],
        "unknown_vehicle_km_sample": vehicle_km["unknown_vehicle_meters"] / _METERS_PER_KILOMETER,
        # Emitting types that drive but have no positive emission: the tool and the events disagree.
        "types_driving_without_emissions": sorted(
            type_id for type_id in driving_types - emitting_types
            if group_of(entries.get(type_id)) in _EMITTING_GROUPS
        ),
        "event_lines": vehicle_km["event_lines"],
        "vehicle_km_by_type": vehicle_km_by_type,
        "vehicle_classes": classes,
        "unclassified_vehicle_types": unclassified_types,
    }
    primary_km = groups["primary"]["vehicle_km_sample"]
    logger.info(
        "[emissions.summary] primary %.1f/%.1f fleet vehicle-km (%.1f%%), fallback %.1f (%.1f%%); "
        "average table by choice %.1f%% of the emitting vehicle-km; %.1f%% of all vehicle-km after 24:00",
        primary_km, fleet_km, 100.0 * primary_km / fleet_km if fleet_km > 0 else 0.0,
        groups["fallback"]["vehicle_km_sample"], 100.0 * summary["fallback_vehicle_km_share"],
        100.0 * (summary["average_table_by_choice_vehicle_km_share"] or 0.0),
        100.0 * (summary["vehicle_km_after_24h_share"] or 0.0),
    )
    return summary
