"""Hand the numbers of the mode choice and of the simulation from one file to eqasim-java-bs (ADR-0318).

The file (``configs/model_parameters.yml``) states every value with its unit, status and source. It is checked before
the pipeline runs. ``require_support_in_jar`` refuses a jar that would ignore the values. ``adapt_arguments`` are the
options for the Java step that adapts the MATSim config, before the plans are routed. ``apply`` writes the flat parameter
file that Java reads beside the final config, names it there, and compares the values of the simulation with those that
arrived.
"""
from __future__ import annotations

import logging
import math
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import yaml

from braunschweig.matsim import config_modules

log = logging.getLogger(__name__)

#: Path of the file, relative to the repository or absolute. None leaves every value to Java;
#: the connection checks then walk as the jar does (JAR_WALK_SPEED_KM_H, JAR_WALK_DETOUR_FACTOR).
KEY_PATH = "model_parameters_path"
DEFAULT_PATH = None
REPOSITORY = Path(__file__).resolve().parents[3]

STATUSES = ("transferred", "provisional", "derived", "technical", "calibrated")
ENTRY_KEYS = {"value", "unit", "status", "source"}

UTILS, PER_MINUTE, MINUTES, EXPONENT = "utils", "utils per minute", "minutes", "exponent"

#: Every mode parameter a production run reads and its unit; the names of BraunschweigModeParameters (eqasim-java-bs).
MODE_CHOICE_UNITS = {
    "betaCost_u_MU": "utils per EUR",
    "lambdaCostEuclideanDistance": EXPONENT,
    "referenceEuclideanDistance_km": "km",
    "lambdaCostIncome": EXPONENT,
    "referenceHouseholdIncome_MU": "EUR per month",
    "betaAccessTime_u_min": PER_MINUTE,
    "car.alpha_u": UTILS,
    "car.betaTravelTime_u_min": PER_MINUTE,
    "car.constantParkingSearchPenalty_min": MINUTES,
    "car.additionalAccessEgressWalkTime_min": MINUTES,
    "carPassenger.alpha_u": UTILS,
    "carPassenger.betaInVehicleTravelTime_u_min": PER_MINUTE,
    "carPassenger.betaDrivingPermit_u": UTILS,
    "pt.alpha_u": UTILS,
    "pt.betaInVehicleTime_u_min": PER_MINUTE,
    "pt.betaWaitingTime_u_min": PER_MINUTE,
    "pt.betaLineSwitch_u": UTILS,
    "braunschweigPt.betaDrivingPermit_u": UTILS,
    "braunschweigPt.onlyBus_u": UTILS,
    "bike.alpha_u": UTILS,
    "bike.betaTravelTime_u_min": PER_MINUTE,
    "bike.betaAgeOver18_u_a": "utils per year",
    "walk.alpha_u": UTILS,
    "walk.betaTravelTime_u_min": PER_MINUTE,
}
#: They are the base of a power, so they have to be above 0.
POSITIVE_MODE_CHOICE = ("referenceEuclideanDistance_km", "referenceHouseholdIncome_MU")

SPEED, RATIO, SHARE, ITERATIONS = "km per hour", "ratio", "share", "iterations"


@dataclass(frozen=True)
class _Setting:
    """One value of the simulation: its unit, its allowed range and where it stands in the MATSim config."""

    unit: str
    minimum: float
    maximum: float
    module: str
    parameter: str
    parameter_set: tuple[str, str, str] | None = None
    whole_number: bool = False


#: The values of the simulation. The bounds only catch typing and unit errors (ASSUMPTION).
SIMULATION = {
    "walk_speed_km_h": _Setting(SPEED, 1.0, 10.0, "routing", "teleportedModeSpeed",
                                ("teleportedModeParameters", "mode", "walk")),
    "walk_detour_factor": _Setting(RATIO, 1.0, 3.0, "routing", "beelineDistanceFactor",
                                   ("teleportedModeParameters", "mode", "walk")),
    "bicycle_speed_km_h": _Setting(SPEED, 5.0, 40.0, "routing", "teleportedModeSpeed",
                                   ("teleportedModeParameters", "mode", "bicycle")),
    "bicycle_detour_factor": _Setting(RATIO, 1.0, 3.0, "routing", "beelineDistanceFactor",
                                      ("teleportedModeParameters", "mode", "bicycle")),
    "crossing_penalty_s": _Setting("seconds", 0.0, 60.0, "eqasim", "crossingPenalty"),
    "replanning_share": _Setting(SHARE, 0.001, 1.0, "replanning", "weight",
                                 ("strategysettings", "strategyName", "DiscreteModeChoice")),
    "termination_horizon_iterations": _Setting(ITERATIONS, 2, 1000, "eqasim:termination", "horizon", whole_number=True),
    "termination_smoothing_iterations": _Setting(ITERATIONS, 2, 1000, "eqasim:termination", "smoothing",
                                                 whole_number=True),
    "termination_threshold": _Setting(SHARE, 0.0, 1.0, "eqasim:termination", "threshold"),
    "termination_minimum_iterations": _Setting(ITERATIONS, 0, 10000, "eqasim:termination", "minimumIterations",
                                               whole_number=True),
}
#: The strategy of everybody who does not choose anew; its weight is the rest to 1.
_KEEP = _Setting(SHARE, 0.0, 1.0, "replanning", "weight", ("strategysettings", "strategyName", "KeepLastSelected"))
#: Walking as the jar sets it without the file (RunAdaptConfig in eqasim-java-bs).
JAR_WALK_SPEED_KM_H = 4.5
JAR_WALK_DETOUR_FACTOR = 1.3
#: Time a car loses at a crossing as the jar sets it without the file (RunAdaptConfig in eqasim-java-bs).
JAR_CROSSING_PENALTY_S = 4.2
#: The Java criterion halves these lengths.
_EVEN = ("termination_horizon_iterations", "termination_smoothing_iterations")

#: The classes that take over the values and a name each of them uses for it: the first two since ADR-0318, the third, by
#: which the router plans with the crossing penalty, since ADR-0320. A comparison of the
#: config is not enough: while the file holds the values built into the jar, an older jar writes the same config.
JAR_SUPPORT = {
    "org/eqasim/core/components/config/ConfigAdapter.class": b"applyConfiguration",
    "org/eqasim/braunschweig/mode_choice/BraunschweigModeChoiceModule.class": b"getInputFileURL",
    "org/eqasim/core/components/traffic/EqasimTrafficModule.class": b"PlannedTravelTimeProvider",
}


@dataclass(frozen=True)
class ModelParameters:
    """The checked values of one file."""

    path: Path
    mode_choice: Mapping[str, float]
    simulation: Mapping[str, float]
    statuses: Mapping[str, str]


def resolve(path) -> Path:
    """The file, with a relative path taken from the repository and not from the working directory."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError(f"{KEY_PATH} must name a file or be null, got {path!r}")
    return REPOSITORY / path


def load(path) -> ModelParameters:
    """Read and check the file; raise ValueError that names the file and every fault, FileNotFoundError if absent."""
    source = resolve(path)
    if not source.is_file():
        raise FileNotFoundError(f"{KEY_PATH}: {source} does not exist")
    document = yaml.load(source.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    if not isinstance(document, dict) or set(document) != {"mode_choice", "simulation", "sources"} or not all(
            isinstance(block, dict) for block in document.values()):
        raise ValueError(f"{source}: expected exactly the blocks mode_choice, simulation and sources")
    faults: list[str] = []
    sources = document["sources"]
    faults += [f"source {name} has no text" for name, text in sources.items()
               if not isinstance(text, str) or not text.strip()]
    values = {}
    for block, units in (("mode_choice", MODE_CHOICE_UNITS), ("simulation", {k: v.unit for k, v in SIMULATION.items()})):
        entries = document[block]
        faults += [f"{block}.{name} is missing" for name in units if name not in entries]
        faults += [f"{block}.{name} is unknown" for name in entries if name not in units]
        values[block] = {name: _value(f"{block}.{name}", entries[name], unit, sources, faults)
                         for name, unit in units.items() if name in entries}
    _check_ranges(values, faults)
    if faults:
        raise ValueError(f"{source}: " + "; ".join(faults))
    statuses = {name: document[block][name]["status"] for block in values for name in values[block]}
    return ModelParameters(source, values["mode_choice"], values["simulation"], statuses)


class _UniqueKeyLoader(yaml.SafeLoader):
    """YAML keeps the last of two equal names without a word; here a repeated name is an error."""

    def construct_mapping(self, node, deep=False):
        names = [self.construct_object(key, deep=True) for key, _ in node.value]
        repeated = sorted({str(name) for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"{KEY_PATH}: repeated names {repeated} near line {node.start_mark.line + 1}")
        return super().construct_mapping(node, deep)


def _value(name, entry, unit, sources, faults):
    """The number of one entry; faults are collected, so that one start shows all of them."""
    if not isinstance(entry, dict) or set(entry) != ENTRY_KEYS:
        faults.append(f"{name} needs exactly {sorted(ENTRY_KEYS)}")
        return None
    if entry["unit"] != unit:
        faults.append(f"{name} has the unit {entry['unit']!r}, expected {unit!r}")
    if entry["status"] not in STATUSES:
        faults.append(f"{name} has the unknown status {entry['status']!r}, allowed are {list(STATUSES)}")
    if entry["source"] not in sources:
        faults.append(f"{name} names the source {entry['source']!r}, which is not defined")
    value = entry["value"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        faults.append(f"{name} must be a finite number, got {value!r}")
        return None
    return value


def _check_ranges(values, faults) -> None:
    for name in POSITIVE_MODE_CHOICE:
        value = values["mode_choice"].get(name)
        if value is not None and value <= 0:
            faults.append(f"mode_choice.{name} must be above 0, got {value}")
    for name, value in values["simulation"].items():
        setting = SIMULATION[name]
        if value is None:
            continue
        if not setting.minimum <= value <= setting.maximum:
            faults.append(f"simulation.{name} must lie in [{setting.minimum}, {setting.maximum}], got {value}")
        if setting.whole_number and value != int(value):
            faults.append(f"simulation.{name} must be a whole number, got {value}")
        elif name in _EVEN and value % 2:
            faults.append(f"simulation.{name} must be even, got {value}")


def walking(path) -> tuple[float, float]:
    """Walking speed in m/s and detour factor of the file, or those built into the jar for None (ADR-0318)."""
    if path is None:
        return JAR_WALK_SPEED_KM_H / 3.6, JAR_WALK_DETOUR_FACTOR
    values = load(path).simulation
    return values["walk_speed_km_h"] / 3.6, float(values["walk_detour_factor"])


def crossing_penalty_s(path) -> float:
    """Seconds a car loses at a crossing, from the file, or as built into the jar for None (ADR-0320)."""
    return JAR_CROSSING_PENALTY_S if path is None else float(load(path).simulation["crossing_penalty_s"])


def configure(context) -> ModelParameters | None:
    """Declare the key and check the file, so that a fault stops the pipeline before it computes anything."""
    path = context.config(KEY_PATH, DEFAULT_PATH)
    if path is None:
        return None
    parameters = load(path)
    if context.config("mode_choice", False):
        raise ValueError(f"{KEY_PATH} does not reach the mode choice of the key mode_choice, which runs before the "
                         "config is complete; use braunschweig.initial_mode_choice.enabled")
    return parameters


def require_parking_coefficient(parameters: ModelParameters, option_price_beta_u_per_eur) -> None:
    """Parking options and modes are weighed with one money coefficient; Java refuses a difference when MATSim starts."""
    expected = abs(parameters.mode_choice["betaCost_u_MU"])
    if abs(float(option_price_beta_u_per_eur) - expected) > 1e-9:
        raise ValueError(f"parking_option_price_beta_u_per_eur is {option_price_beta_u_per_eur}, but betaCost_u_MU of "
                         f"{parameters.path} is {parameters.mode_choice['betaCost_u_MU']}: set it to {expected}")


def _config_values(parameters: ModelParameters) -> list[tuple[_Setting, str]]:
    """The values of the simulation as MATSim reads them: speeds in m/s, whole numbers without a decimal point."""
    result = []
    for name, setting in SIMULATION.items():
        value = parameters.simulation[name]
        if setting.unit == SPEED:
            value = value / 3.6
        result.append((setting, str(int(value)) if setting.whole_number else repr(float(value))))
    result.append((_KEEP, repr(1.0 - float(parameters.simulation["replanning_share"]))))
    return result


def require_support_in_jar(jar_path) -> None:
    """Raise RuntimeError, before the long preparation, when the jar would ignore the values or not find the file."""
    missing = []
    with zipfile.ZipFile(jar_path) as jar:
        names = set(jar.namelist())
        for name, method in JAR_SUPPORT.items():
            if name not in names or method not in jar.read(name):
                missing.append(f"{name} ({method.decode()})")
    if missing:
        raise RuntimeError(f"{KEY_PATH} is set, but the eqasim-java-bs jar {jar_path} is older than ADR-0318 or ADR-0320 and lacks "
                           f"{', '.join(missing)}: update eqasim-java-bs and build it again")


def adapt_arguments(parameters: ModelParameters) -> list[str]:
    """The ``--config:`` options for the Java step that adapts the generated config."""
    arguments = []
    for setting, text in _config_values(parameters):
        selector = "" if setting.parameter_set is None else "{}[{}={}].".format(*setting.parameter_set)
        arguments += [f"--config:{setting.module}.{selector}{setting.parameter}", text]
    return arguments


def file_name(output_prefix: str) -> str:
    return f"{output_prefix}mode_parameters.yml"


def apply(config_path, output_prefix: str, parameters: ModelParameters) -> Path:
    """Write the file with the mode parameters beside the config, name it there and compare the other values.

    The config names the file without a directory: Java resolves it relative to the config, so it can travel with the
    scenario. Raises RuntimeError, before any edit, when a value of the simulation did not arrive in the config.
    """
    config_path = Path(config_path)
    _require_arrived(config_path, parameters)
    target = config_path.with_name(file_name(output_prefix))
    target.write_text("".join(f"{name}: {float(value)!r}\n" for name, value in parameters.mode_choice.items()),
                      encoding="utf-8", newline="\n")
    config_modules.set_param(config_path, "eqasim", "modeParametersPath", target.name)
    counts = {status: list(parameters.statuses.values()).count(status) for status in STATUSES}
    log.info("[model parameters] %d values of the mode choice in %s and %d values of the simulation from %s; by status: %s",
             len(parameters.mode_choice), target.name, len(parameters.simulation), parameters.path,
             ", ".join(f"{status} {count}" for status, count in counts.items()))
    return target


def _require_arrived(config_path: Path, parameters: ModelParameters) -> None:
    root = ET.parse(config_path).getroot()
    wrong = []
    for setting, text in _config_values(parameters):
        found = [element.get("value") for element in _holders(root, setting)
                 if element.get("name") == setting.parameter]
        if len(found) != 1 or float(found[0]) != float(text):
            wrong.append(f"{setting.module} {setting.parameter_set or ''} {setting.parameter} is {found}, expected {text}")
    if wrong:
        raise RuntimeError(f"{config_path} does not hold the values of {parameters.path}: " + "; ".join(wrong))


def _holders(root, setting):
    """The parameters of the module or of its parameter set; a strategy only counts without a subpopulation."""
    for module in root.findall("module"):
        if module.get("name") != setting.module:
            continue
        if setting.parameter_set is None:
            yield from module.findall("param")
            continue
        kind, selector, wanted = setting.parameter_set
        for group in module.findall("parameterset"):
            values = {param.get("name"): param.get("value") for param in group.findall("param")}
            if (group.get("type") == kind and values.get(selector) == wanted
                    and values.get("subpopulation") in (None, "null")):
                yield from group.findall("param")
