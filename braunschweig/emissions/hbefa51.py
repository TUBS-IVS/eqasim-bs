"""Convert HBEFA 5.1 exports into the warm and cold tables of the emissions contrib (#688).

Why: the emissions contrib of the pinned run jar (``emissions-2026.0-2026w12``) reads only the
HBEFA 3.x/4.1 table layout (``;``-separated, ``VehCat``/``Component``/``TrafficSit`` ...,
4.1 pollutant names); HBEFA 5.1 exports a comma-separated table with
"speaking" titles, new pollutant names and new emission concepts (ADR-0209, amendment
2026-12-08). This module rewrites a licensed 5.1 hot export into the warm average and warm detailed
tables and a cold-start export into the cold average and cold detailed tables. The tables stay
licensed: the converter writes them where the user says, never into the repository.

Warm input: an HBEFA 5.1 "emission factor result" export, hot emissions, weighted ("Weight" is the
share of the sub-segment in the vehicle-km of its vehicle category in that traffic situation),
fleet aggregation level sub-segment, every traffic situation, one reference year, one country,
one traffic scenario, one ambient pattern, gradient 0 %.

Warm output (contrib layout, ``;``):

* ``warm_average``: per vehicle category, component and traffic situation, ``EFA_weighted`` =
  sum(Weight * EFA) / sum(Weight) and ``V_weighted`` likewise over the sub-segments. Checked against
  HBEFA's own vehicle-category export (run manifest emissions-hbefa51-all-pollutants-2026-12-10): equal up
  to rounding.
* ``warm_detailed``: one row per fleet key (technology, size class, concept) the vehicle stage can
  write and per component and traffic situation. The committed ``hbefa51_crosswalk.csv`` names
  the 5.1 sub-segments behind each fleet concept; the row is their Weight-weighted mean. So the
  two energies of a plug-in hybrid or bifuel car are combined by their share of the vehicle-km
  (owner decision 2026-12-08), which keeps the vehicle-km totals exact. 5.1 has no size class for
  passenger cars, so small, medium and large get the same factors.
* ``warm_detailed`` also holds one technology-average row (size class and concept ``average``) per
  contrib technology of the crosswalk, component and traffic situation: the Weight-weighted mean over
  the union of the sub-segments of all its fleet concepts, each sub-segment counted once. The tool
  looks it up for a type whose concept has no row before it falls to the vehicle-category average
  table, and the consistency checker of the pinned jar stops the run under
  ``tryDetailedThenTechnologyAverage*`` when a detailed table has no ``average`` in these columns
  (ADR-0251). A technology-average row whose sub-segments all have weight 0 takes the plain mean and is
  counted in the report; it has no own bound, because its sub-segments include those of every concept
  group of the technology, which ``max_unweighted_share`` already bounds.
* ``warm_detailed`` (and ``cold_detailed``) finally repeat the average-table rows of every vehicle
  category other than the passenger car, with technology, size class and concept ``average``
  (category-average rows, counted in the report). Under ``AverageSpeed`` the tool takes its traffic
  speeds from the detailed warm table alone when it loads one, and stops at a vehicle whose category
  has no free-flow speed there (first real run, 2026-12-18); the values equal the average table's.

Departures from that primary method are refused or counted, never silent: an unknown pollutant
or level of service, a non-constant column the contrib ignores, weights that do not sum to one,
a crosswalk sub-segment missing from the export, a gradient other than 0 %, an ``EF unit`` other than
the one in ``hbefa51_pollutants.csv`` and a duplicate row raise. A pollutant the table marks
``not_in_contrib`` (the contrib has no component for it) or ``incomplete_in_export`` (rows missing for
some sub-segments, so the average would be wrong) is left out, its rows counted in the report; a group whose
sub-segments all have weight 0 in a traffic situation takes the plain mean and is counted (raise
above ``max_unweighted_share``); a fleet key with status ``no_hbefa51_data`` gets no row and is
reported. Such a type falls to the average table, which the pre-check of ``braunschweig.emissions.inputs``
counts as a fallback and refuses under the default ``emissions_max_detailed_fallback_type_share`` of 0: an
archive with such a type runs only after that share is raised deliberately.

Cold start: the same conversion with the ambient condition pattern in the place of the traffic
situation. Input is an export of the emission category "start em. (excess emissions)" in the
default unit per start, sub-segment level, weighted, with the 26 patterns
``<temperature>,<parking class>,<distance class>``: parking 0-1h .. 11-12h and >12h, distance 0-1km and
1-2km, ONE temperature (the contrib ignores the temperature part, so a second one would silently
overwrite the first). The contrib emits the 0-1km factor at the start and, after 1 km, the 1-2km factor
minus the 0-1km factor; it stops at a lookup without a row, so a vehicle category, sub-segment or
pollutant without all 26 patterns is refused. 5.1 writes no cold-start row for motorcycles and for the
non-exhaust pollutants.

Usage::

    python -m braunschweig.emissions.hbefa51 --hot-export <5.1 hot export.csv> --out-dir <folder>
    python -m braunschweig.emissions.hbefa51 --cold-export <5.1 cold export.csv> --out-dir <folder>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable

from braunschweig.emissions import table_keys
from braunschweig.synthesis.vehicles.hbefa import HBEFA_SIZE_CLASSES

logger = logging.getLogger("braunschweig.emissions.hbefa51")

_LOG_TAG = "[emissions.hbefa51]"

_POLLUTANT_FILE = Path(__file__).with_name("hbefa51_pollutants.csv")
_CROSSWALK_FILE = Path(__file__).with_name("hbefa51_crosswalk.csv")
#: The committed tables a stage using this module must add to its validate() token.
COMMITTED_TABLE_FILES = (_POLLUTANT_FILE, _CROSSWALK_FILE)

#: 5.1 column "Level of service" -> the suffix of "Traffic situation", which already is the
#: spelling the contrib's suffix match accepts (HbefaTables; measured on the export of 2026-12-08:
#: ``URB/Local/50/St+Go2`` carries level of service ``Stop+go_II``). The pair is checked per row.
LEVEL_OF_SERVICE = {
    "Freeflow": "Freeflow",
    "Heavy": "Heavy",
    "Saturated": "Satur.",
    "Stop+go": "St+Go",
    "Stop+go_II": "St+Go2",
}

#: Columns the contrib ignores; more than one value in a file would let one row silently
#: overwrite another (last row wins in HbefaTables.load).
_COMMON_CONSTANT_COLUMNS = ("Reference year", "Country", "Emission category", "Traffic scenario")
CONSTANT_COLUMNS = _COMMON_CONSTANT_COLUMNS + ("Ambient cond. pattern", "Gradient")
_COMMON_REQUIRED_COLUMNS = ("Pollutant", "Vehicle category", "Subsegment", "Weight", "v", "EFA", "EF unit")

#: The only gradient accepted: the contrib keys warm factors without a gradient, so a table of another
#: gradient would price every link with uphill or downhill factors (ADR-0209 amendment 2026-12-08, B5).
REQUIRED_GRADIENT = "0%"

#: Tolerance on the sum of the weights per vehicle category, pollutant and traffic situation.
WEIGHT_SUM_TOLERANCE = 1e-4
#: Default upper bound of the share of groups that fall back to the plain mean.
DEFAULT_MAX_UNWEIGHTED_SHARE = 0.05

_PASSENGER_CAR = "pass. car"
#: Size class and concept of a technology-average row, as the contrib spells them.
_AVERAGE = "average"
_STATUSES = frozenset({"identity", "renamed", "merged", "ASSUMPTION_unverified", "no_hbefa51_data"})

WARM_AVERAGE_HEADER = ("Case", "VehCat", "Component", "TrafficSit", "Gradient", "V_weighted", "EFA_weighted")
WARM_DETAILED_HEADER = (
    "Case", "VehCat", "Component", "TrafficSit", "Gradient", "Technology", "SizeClasse", "EmConcept", "V", "EFA",
)


COLD_AVERAGE_HEADER = ("Case", "VehCat", "Component", "AmbientCondPattern", "EFA_weighted")
COLD_DETAILED_HEADER = (
    "Case", "VehCat", "Component", "AmbientCondPattern", "Technology", "SizeClasse", "EmConcept", "EFA",
)

#: ``hbefa51_pollutants.csv`` names the hot unit; a cold export has the same unit per start.
_HOT_UNIT_SUFFIX = "/vehkm"
_COLD_UNIT_SUFFIX = "/start"


@dataclass(frozen=True)
class CrosswalkEntry:
    """One fleet concept and the 5.1 sub-segments whose weighted mean it gets."""

    contrib_technology: str
    fleet_concept: str
    hbefa51_subsegments: tuple[str, ...]
    status: str

    @property
    def key(self) -> str:
        return f"{self.contrib_technology}|{self.fleet_concept}"


@dataclass
class Conversion:
    """Rows of the average and the detailed table of one family and the report of the conversion."""

    average: list[dict] = field(default_factory=list)
    detailed: list[dict] = field(default_factory=list)
    report: dict = field(default_factory=dict)


#: Pollutant statuses that are converted, and those that are left out on purpose (counted).
_CONVERTED_POLLUTANT_STATUSES = frozenset({"identity", "renamed", "ASSUMPTION_unverified"})
_DROPPED_POLLUTANT_STATUSES = frozenset({"not_in_contrib", "incomplete_in_export"})


@lru_cache(maxsize=1)
def _pollutant_rows() -> tuple[dict, ...]:
    with _POLLUTANT_FILE.open(newline="", encoding="utf-8") as handle:
        rows = tuple(csv.DictReader(handle))
    for row in rows:
        status = row["status"]
        if status not in _CONVERTED_POLLUTANT_STATUSES | _DROPPED_POLLUTANT_STATUSES:
            raise ValueError(f"{_POLLUTANT_FILE.name}: unknown status {status!r} for {row['hbefa51_pollutant']!r}")
        if (status in _CONVERTED_POLLUTANT_STATUSES) != bool(row["contrib_component"]):
            raise ValueError(f"{_POLLUTANT_FILE.name}: {row['hbefa51_pollutant']!r} needs a contrib component "
                             "exactly when it is converted")
    return rows


def load_pollutants() -> dict[str, str]:
    """Converted 5.1 pollutant name -> contrib component name, from ``hbefa51_pollutants.csv``."""
    return {row["hbefa51_pollutant"]: row["contrib_component"] for row in _pollutant_rows()
            if row["status"] in _CONVERTED_POLLUTANT_STATUSES}


def load_dropped_pollutants() -> dict[str, str]:
    """5.1 pollutants left out on purpose -> their status (``not_in_contrib``, ``incomplete_in_export``)."""
    return {row["hbefa51_pollutant"]: row["status"] for row in _pollutant_rows()
            if row["status"] in _DROPPED_POLLUTANT_STATUSES}


def load_expected_units() -> dict[str, str]:
    """5.1 pollutant name -> the unit of ``EF unit`` the export must carry."""
    return {row["hbefa51_pollutant"]: row["expected_unit"] for row in _pollutant_rows()}


@lru_cache(maxsize=1)
def load_crosswalk() -> tuple[CrosswalkEntry, ...]:
    """The committed fleet-concept crosswalk; raises for an unknown status or a repeated key."""
    entries = []
    with _CROSSWALK_FILE.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["status"] not in _STATUSES:
                raise ValueError(f"{_CROSSWALK_FILE.name}: unknown status {row['status']!r}")
            subsegments = tuple(name for name in row["hbefa51_subsegments"].split("|") if name)
            entries.append(CrosswalkEntry(row["contrib_technology"], row["fleet_concept"], subsegments, row["status"]))
    keys = [entry.key for entry in entries]
    if len(keys) != len(set(keys)):
        raise ValueError(f"{_CROSSWALK_FILE.name}: a (technology, concept) pair is listed twice")
    return tuple(entries)


def _traffic_situation(value: str, level_of_service: str) -> str:
    road_type, _, suffix = value.rpartition("/")
    expected = LEVEL_OF_SERVICE.get(level_of_service)
    if expected is None or suffix != expected or not road_type:
        raise ValueError(f"traffic situation {value!r} with level of service {level_of_service!r}: expected the "
                         f"suffix {expected!r} (known levels: {sorted(LEVEL_OF_SERVICE)})")
    return value


def _hot_situation(row: dict) -> str:
    return _traffic_situation(row["Traffic situation"], row["Level of service"])


def _cold_pattern(row: dict) -> str:
    value = row["Ambient cond. pattern"]
    if table_keys._parking_and_distance(value) not in table_keys.COLD_PATTERNS:
        raise ValueError(f"ambient pattern {value!r} is no parking/distance class the contrib looks up")
    return value


@dataclass(frozen=True)
class _Family:
    """What differs between the conversion of a hot and of a cold-start export."""

    name: str
    emission_category: str
    constant_columns: tuple[str, ...]
    situation_columns: tuple[str, ...]
    situation: Callable[[dict], str]
    unit_suffix: str
    average_header: tuple[str, ...]
    detailed_header: tuple[str, ...]
    file_prefix: str

    @property
    def required_columns(self) -> tuple[str, ...]:
        return self.constant_columns + self.situation_columns + _COMMON_REQUIRED_COLUMNS


_WARM = _Family("warm", "hot", CONSTANT_COLUMNS, ("Traffic situation", "Level of service"), _hot_situation,
                _HOT_UNIT_SUFFIX, WARM_AVERAGE_HEADER, WARM_DETAILED_HEADER, "EFA_HOT")
_COLD = _Family("cold", "start", _COMMON_CONSTANT_COLUMNS, ("Ambient cond. pattern",), _cold_pattern,
                _COLD_UNIT_SUFFIX, COLD_AVERAGE_HEADER, COLD_DETAILED_HEADER, "EFA_ColdStart")


def _number(row: dict, column: str, line: int) -> float:
    try:
        value = float(row[column])
    except ValueError:
        raise ValueError(f"line {line}: column {column!r} is not a number: {row[column]!r}") from None
    if not math.isfinite(value):
        raise ValueError(f"line {line}: column {column!r} is not finite: {row[column]!r}")
    return value


class _Sums:
    """Weighted and plain sums of EFA and v for one group."""

    __slots__ = ("weight", "weighted_efa", "weighted_v", "count", "efa", "v")

    def __init__(self):
        self.weight = self.weighted_efa = self.weighted_v = 0.0
        self.count = 0
        self.efa = self.v = 0.0

    def add(self, weight: float, efa: float, v: float) -> None:
        self.weight += weight
        self.weighted_efa += weight * efa
        self.weighted_v += weight * v
        self.count += 1
        self.efa += efa
        self.v += v

    def mean(self) -> tuple[float, float, bool]:
        """(v, EFA, weighted); the plain mean when no sub-segment has weight."""
        if self.weight > 0:
            return self.weighted_v / self.weight, self.weighted_efa / self.weight, True
        return self.v / self.count, self.efa / self.count, False


def convert_warm(export_path: str | Path, *,
                 max_unweighted_share: float = DEFAULT_MAX_UNWEIGHTED_SHARE) -> Conversion:
    """Read one 5.1 hot export and build the rows of the two warm tables (see module docstring)."""
    return _convert(_WARM, export_path, max_unweighted_share)


def convert_cold(export_path: str | Path, *,
                 max_unweighted_share: float = DEFAULT_MAX_UNWEIGHTED_SHARE) -> Conversion:
    """Read one 5.1 cold-start export and build the rows of the two cold tables (see module docstring)."""
    return _convert(_COLD, export_path, max_unweighted_share)


def _check_cold_patterns(name: str, seen_rows: set[tuple]) -> None:
    """One temperature, and every sub-segment with every pollutant of the export in all 26 patterns."""
    temperatures = sorted({situation.split(",")[0] for _, situation, _, _ in seen_rows})
    if len(temperatures) != 1:
        raise ValueError(f"{name}: patterns of more than one temperature {temperatures}; the contrib ignores the "
                         "temperature, so the last row would silently win")
    found = defaultdict(set)
    for component, situation, category, subsegment in seen_rows:
        found[(category, subsegment, component)].add(table_keys._parking_and_distance(situation))
    # A pollutant a sub-segment has no row for at all is a gap too: it leaves no incomplete cell behind, and a small
    # sub-segment stays below the tolerance of the weight check, so its average would silently be one of the others.
    components = {component for _, _, component in found}
    absent = sorted((category, subsegment, component) for category, subsegment in {key[:2] for key in found}
                    for component in components if (category, subsegment, component) not in found)
    if absent:
        raise ValueError(f"{name}: {len(absent)} (category, sub-segment, component) cells have no row although the export "
                         f"holds the component for other sub-segments, e.g. {absent[0]}; export every sub-segment with "
                         "every pollutant")
    complete = set(table_keys.COLD_PATTERNS)
    gaps = {key: sorted(complete - patterns) for key, patterns in found.items() if patterns != complete}
    if gaps:
        raise ValueError(f"{name}: {len(gaps)} of {len(found)} (category, sub-segment, component) cells lack parking "
                         f"and distance classes, e.g. {next(iter(gaps.items()))}; the contrib stops at such a lookup")


def _convert(family: _Family, export_path: str | Path, max_unweighted_share: float) -> Conversion:
    if not 0.0 <= max_unweighted_share <= 1.0:
        raise ValueError(f"max_unweighted_share must be in [0, 1], got {max_unweighted_share}")
    path = Path(export_path)
    if not path.is_file():
        raise FileNotFoundError(f"HBEFA 5.1 export not found: {path}")
    pollutants = load_pollutants()
    dropped = load_dropped_pollutants()
    dropped_rows: dict[str, int] = defaultdict(int)
    expected_units = {name: unit.replace(_HOT_UNIT_SUFFIX, family.unit_suffix)
                      for name, unit in load_expected_units().items()}
    crosswalk = load_crosswalk()
    groups_of = defaultdict(list)
    technologies_of: dict[str, set] = defaultdict(set)
    for entry in crosswalk:
        for subsegment in entry.hbefa51_subsegments:
            groups_of[subsegment].append(entry.key)
            technologies_of[subsegment].add(entry.contrib_technology)

    constants: dict[str, str] = {}
    units: dict[str, set] = defaultdict(set)
    average = defaultdict(_Sums)
    grouped = defaultdict(_Sums)
    technology_grouped = defaultdict(_Sums)
    group_category: dict[str, set] = defaultdict(set)
    seen_subsegments: set[str] = set()
    seen_rows: set[tuple] = set()
    rows_read = 0
    with path.open(newline="", encoding="utf-8", errors="replace") as handle:
        reader = csv.DictReader(handle)
        missing = [column for column in family.required_columns if column not in (reader.fieldnames or ())]
        if missing:
            raise ValueError(f"{path.name}: not an HBEFA 5.1 emission-factor export, columns {missing} missing")
        for line, row in enumerate(reader, start=2):
            rows_read += 1
            for column in family.constant_columns:
                known = constants.setdefault(column, row[column])
                if row[column] != known:
                    raise ValueError(f"{path.name} line {line}: {column} {row[column]!r} differs from {known!r}; "
                                     "export one value per file (the contrib would overwrite rows silently)")
            if row["Pollutant"] not in pollutants and row["Pollutant"] not in dropped:
                raise ValueError(f"{path.name} line {line}: pollutant {row['Pollutant']!r} is not in "
                                 f"{_POLLUTANT_FILE.name}; add it with its contrib name once verified")
            if row["EF unit"] != expected_units[row["Pollutant"]]:
                raise ValueError(f"{path.name} line {line}: {row['Pollutant']} in {row['EF unit']!r}, expected "
                                 f"{expected_units[row['Pollutant']]!r} ({_POLLUTANT_FILE.name})")
            if row["Pollutant"] in dropped:
                dropped_rows[row["Pollutant"]] += 1
                continue
            component = pollutants[row["Pollutant"]]
            situation = family.situation(row)
            category = row["Vehicle category"]
            subsegment = row["Subsegment"]
            identity = (component, situation, category, subsegment)
            if identity in seen_rows:
                raise ValueError(f"{path.name} line {line}: second row for {identity}")
            seen_rows.add(identity)
            units[component].add(row["EF unit"])
            weight = _number(row, "Weight", line)
            if weight < 0:
                raise ValueError(f"{path.name} line {line}: negative weight {weight}")
            efa, v = _number(row, "EFA", line), _number(row, "v", line)
            average[(category, component, situation)].add(weight, efa, v)
            seen_subsegments.add(subsegment)
            for key in groups_of.get(subsegment, ()):
                grouped[(key, component, situation)].add(weight, efa, v)
                group_category[key].add(category)
            for technology in technologies_of.get(subsegment, ()):
                technology_grouped[(technology, component, situation)].add(weight, efa, v)
    if rows_read == 0:
        raise ValueError(f"{path.name}: the export has no data rows")
    if not seen_rows:
        raise ValueError(f"{path.name}: no row of a converted pollutant ({sorted(pollutants)})")
    converted_rows = rows_read - sum(dropped_rows.values())
    logger.info("%s rows converted %d/%d (%.1f%%), left out on purpose %d: %s", _LOG_TAG, converted_rows, rows_read,
                100 * converted_rows / rows_read, rows_read - converted_rows,
                {name: dropped[name] for name in sorted(dropped_rows)})
    if constants["Emission category"] != family.emission_category:
        raise ValueError(f"{path.name}: emission category {constants['Emission category']!r}, expected "
                         f"{family.emission_category!r}")
    if family is _COLD:
        _check_cold_patterns(path.name, seen_rows)
    elif constants["Gradient"] != REQUIRED_GRADIENT:
        raise ValueError(f"{path.name}: gradient {constants['Gradient']!r}, expected {REQUIRED_GRADIENT!r}; the contrib "
                         "ignores the gradient, so every link would get the factors of this slope")

    missing_subsegments = sorted(set(groups_of) - seen_subsegments)
    if missing_subsegments:
        raise ValueError(f"{path.name}: sub-segments of {_CROSSWALK_FILE.name} missing from the export: "
                         f"{missing_subsegments}; export every sub-segment, or correct the crosswalk")
    off = {key: sums.weight for key, sums in average.items() if abs(sums.weight - 1.0) > WEIGHT_SUM_TOLERANCE}
    if off:
        example = next(iter(off.items()))
        raise ValueError(f"{path.name}: weights do not sum to 1 for {len(off)} of {len(average)} "
                         f"(category, pollutant, situation) cells, e.g. {example}; a weighted export at "
                         "sub-segment level with every sub-segment is required")
    for key, categories in group_category.items():
        if categories != {_PASSENGER_CAR}:
            raise ValueError(f"crosswalk entry {key}: sub-segments of categories {sorted(categories)}, "
                             f"expected only {_PASSENGER_CAR!r}")

    case = (f"HBEFA 5.1 {constants['Traffic scenario']} {constants['Reference year']} {constants['Country']} "
            f"via braunschweig.emissions.hbefa51")
    gradient = constants.get("Gradient")
    result = Conversion()
    for (category, component, situation), sums in sorted(average.items()):
        v, efa, _ = sums.mean()
        result.average.append(_pick(family.average_header, {
            "Case": case, "VehCat": category, "Component": component, "TrafficSit": situation,
            "AmbientCondPattern": situation, "Gradient": gradient, "V_weighted": v, "EFA_weighted": efa}))

    entries = {entry.key: entry for entry in crosswalk}
    unweighted = 0
    fleet_keys = {}
    for (key, component, situation), sums in sorted(grouped.items()):
        entry = entries[key]
        v, efa, weighted = sums.mean()
        unweighted += not weighted
        for size_class in HBEFA_SIZE_CLASSES:
            result.detailed.append(_pick(family.detailed_header, {
                "Case": case, "VehCat": _PASSENGER_CAR, "Component": component, "TrafficSit": situation,
                "AmbientCondPattern": situation, "Gradient": gradient, "Technology": entry.contrib_technology,
                "SizeClasse": size_class, "EmConcept": entry.fleet_concept, "V": v, "EFA": efa,
            }))
    for entry in crosswalk:
        if entry.hbefa51_subsegments:
            fleet_keys[entry.key] = {"status": entry.status, "subsegments_found": len(entry.hbefa51_subsegments)}
    technology_unweighted = 0
    for (technology, component, situation), sums in sorted(technology_grouped.items()):
        v, efa, weighted = sums.mean()
        technology_unweighted += not weighted
        result.detailed.append(_pick(family.detailed_header, {
            "Case": case, "VehCat": _PASSENGER_CAR, "Component": component, "TrafficSit": situation,
            "AmbientCondPattern": situation, "Gradient": gradient, "Technology": technology,
            "SizeClasse": _AVERAGE, "EmConcept": _AVERAGE, "V": v, "EFA": efa,
        }))
    logger.info("%s technology-average rows %d for %s, unweighted (plain mean) %d", _LOG_TAG, len(technology_grouped),
                sorted({key[0] for key in technology_grouped}), technology_unweighted)
    # Category-average rows: the average-table row of every category other than the passenger car, repeated
    # in the detailed table with technology, size class and concept "average". Why: when a detailed warm
    # table is loaded, the contrib of emissions-2026.0-2026w12 builds its traffic-speed table from that table
    # alone (EmissionModule.createLookupTables) and, under AverageSpeed, stops at the first vehicle whose
    # category has no free-flow speed there (WarmEmissionAnalysisModule.getTrafficSituation); the first real
    # run stopped at the first truck (run manifest emissions-hbefa51-first-run-prod100-cold-2026-12-18). The
    # values are the average table's, so a lookup answered here gives what the average table would.
    category_average_rows = 0
    for (category, component, situation), sums in sorted(average.items()):
        if category == _PASSENGER_CAR:
            continue
        v, efa, _ = sums.mean()
        result.detailed.append(_pick(family.detailed_header, {
            "Case": case, "VehCat": category, "Component": component, "TrafficSit": situation,
            "AmbientCondPattern": situation, "Gradient": gradient, "Technology": _AVERAGE,
            "SizeClasse": _AVERAGE, "EmConcept": _AVERAGE, "V": v, "EFA": efa,
        }))
        category_average_rows += 1
    logger.info("%s category-average rows %d for %s", _LOG_TAG, category_average_rows,
                sorted({key[0] for key in average} - {_PASSENGER_CAR}))
    without_data = [entry.key for entry in crosswalk if not entry.hbefa51_subsegments]
    share = unweighted / len(grouped) if grouped else 0.0
    logger.info("%s weighted groups %d/%d, unweighted (all weights 0: plain mean) %d (%.2f%%)", _LOG_TAG,
                len(grouped) - unweighted, len(grouped), unweighted, 100 * share)
    if without_data:
        logger.warning("%s fleet keys without HBEFA 5.1 data, no detailed row (the emissions pre-check refuses an archive "
                       "with such a type unless emissions_max_detailed_fallback_type_share is raised): %s",
                       _LOG_TAG, without_data)
    if share > max_unweighted_share:
        raise ValueError(f"{unweighted} of {len(grouped)} groups are without weight in their traffic situation "
                         f"(share {share:.3f} > max_unweighted_share {max_unweighted_share}); the export is "
                         "probably not weighted for the reference year")

    used = set(groups_of)
    unused_car = sorted({key[3] for key in seen_rows if key[2] == _PASSENGER_CAR} - used)
    result.report = {
        "export": {"path": str(path.resolve()), "sha256": _sha256(path), "data_rows": rows_read},
        "constants": constants,
        "units": {component: sorted(values) for component, values in sorted(units.items())},
        "converted_rows": converted_rows,
        "pollutants_left_out": {name: {"status": dropped[name], "rows": count}
                                for name, count in sorted(dropped_rows.items())},
        "vehicle_categories": sorted({key[0] for key in average}),
        ("traffic_situations" if family is _WARM else "ambient_patterns"): len({key[2] for key in average}),
        "average_rows": len(result.average),
        "detailed_rows": len(result.detailed),
        "technology_average_rows": len(technology_grouped),
        "technology_average_unweighted_rows": technology_unweighted,
        "category_average_rows": category_average_rows,
        "fleet_keys": fleet_keys,
        "keys_without_hbefa51_data": without_data,
        "unweighted_groups": {"count": unweighted, "of": len(grouped), "share": share},
        "passenger_car_subsegments_in_no_fleet_key": unused_car,
        "crosswalk": {"path": _CROSSWALK_FILE.name, "sha256": _sha256(_CROSSWALK_FILE)},
        "pollutants": {"path": _POLLUTANT_FILE.name, "sha256": _sha256(_POLLUTANT_FILE)},
    }
    return result


def _pick(header: tuple[str, ...], values: dict) -> dict:
    return {column: values[column] for column in header}


def write_warm_tables(result: Conversion, out_dir: str | Path) -> dict[str, Path]:
    """Write the two warm tables ``EFA_HOT_...`` and their report; see :func:`_write_tables`."""
    return _write_tables(_WARM, result, out_dir)


def write_cold_tables(result: Conversion, out_dir: str | Path) -> dict[str, Path]:
    """Write the two cold tables ``EFA_ColdStart_...`` and their report; see :func:`_write_tables`."""
    return _write_tables(_COLD, result, out_dir)


def _write_tables(family: _Family, result: Conversion, out_dir: str | Path) -> dict[str, Path]:
    """Write ``<prefix>_vehcat_hbefa51_<year>_average.csv``, ``<prefix>_subsegm_hbefa51_<year>_detailed.csv``
    and ``hbefa51_<family>_conversion_<year>_report.json`` into ``out_dir``; returns their paths by kind.

    Refuses to overwrite an existing table: a converted table is an input of a run and must not
    change under its name.
    """
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    year = result.report.get("constants", {}).get("Reference year", "unknown")
    paths = {
        f"{family.name}_average": folder / f"{family.file_prefix}_vehcat_hbefa51_{year}_average.csv",
        f"{family.name}_detailed": folder / f"{family.file_prefix}_subsegm_hbefa51_{year}_detailed.csv",
    }
    for path in paths.values():
        if path.exists():
            raise FileExistsError(f"{path} exists; remove it explicitly to convert again")
    for kind, header, rows in ((f"{family.name}_average", family.average_header, result.average),
                               (f"{family.name}_detailed", family.detailed_header, result.detailed)):
        with paths[kind].open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=header, delimiter=";", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    report_path = folder / f"hbefa51_{family.name}_conversion_{year}_report.json"
    report = dict(result.report, tables={kind: str(path.resolve()) for kind, path in paths.items()})
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    logger.info("%s wrote %d average and %d detailed rows to %s", _LOG_TAG, len(result.average),
                len(result.detailed), folder)
    return dict(paths, report=report_path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    export = parser.add_mutually_exclusive_group(required=True)
    export.add_argument("--hot-export", help="HBEFA 5.1 emission-factor export, hot, sub-segment level")
    export.add_argument("--cold-export", help="HBEFA 5.1 emission-factor export, cold start, sub-segment level")
    parser.add_argument("--out-dir", required=True, help="folder for the converted tables (outside the repository)")
    parser.add_argument("--max-unweighted-share", type=float, default=DEFAULT_MAX_UNWEIGHTED_SHARE,
                        help="largest accepted share of groups without weight (default %(default)s)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.hot_export:
        write_warm_tables(convert_warm(args.hot_export, max_unweighted_share=args.max_unweighted_share), args.out_dir)
    else:
        write_cold_tables(convert_cold(args.cold_export, max_unweighted_share=args.max_unweighted_share), args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
