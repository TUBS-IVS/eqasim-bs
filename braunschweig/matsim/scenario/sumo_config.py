"""Configuration and cache inputs for the optional SUMO road network."""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from braunschweig import synpp_tokens

BUILDER_KEY = "road_network_builder"
PT2MATSIM = "pt2matsim"
SUMO = "sumo"
ENRICHMENT_KEY = "osm_road_enrichment"
PARAMS_KEY = "sumo_network_params"
HBS_KEY = "sumo_hbs_capacity"
DROP_BIKE_ONLY_KEY = "sumo_drop_bike_only_links"
FAST_CLEANER_KEY = "sumo_fast_network_cleaner"
OPTIMIZE_IO_KEY = "sumo_optimize_io"
REPAIR_CURVATURE_KEY = "sumo_repair_curvature"
BINARY_KEY = "sumo_binary"
TYPE_FILES_KEY = "sumo_type_files"
CLASSPATH_KEY = "sumo_matsim_classpath"
MINIMUM_VERSION_KEY = "sumo_minimum_version"
# netconvert 1.24.0 crashes on the full cordon OSM, 1.25.0 converts the same file
# (docs/codebase/notes/sumo-road-network.md "Prepare the tools").
DEFAULT_MINIMUM_VERSION = "1.25.0"
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_VERSION_TIMEOUT_SECONDS = 60

_NETWORK_PACKAGE = "org/matsim/application/prepare/network"
_BERLIN_MODEL = "org/matsim/prepare/network/BerlinNetworkParams"
_HBS_MODEL = f"{_NETWORK_PACKAGE}/params/hbs/HBSNetworkParams"


@dataclass(frozen=True)
class SumoSettings:
    params: str
    hbs: bool
    binary: str
    type_files: tuple[str, str]
    classpath: str
    drop_bike_only_links: bool
    fast_cleaner: bool
    optimize_io: bool
    repair_curvature: bool


def configure(context):
    builder = context.config(BUILDER_KEY, PT2MATSIM)
    if builder == SUMO:
        context.config(PARAMS_KEY, "berlin")
        context.config(HBS_KEY, True)
        context.config(DROP_BIKE_ONLY_KEY, True)
        context.config(FAST_CLEANER_KEY, True)
        context.config(OPTIMIZE_IO_KEY, True)
        context.config(REPAIR_CURVATURE_KEY, True)
        context.config(BINARY_KEY, "netconvert")
        context.config(MINIMUM_VERSION_KEY, DEFAULT_MINIMUM_VERSION)
        context.config(TYPE_FILES_KEY, None)
        context.config(CLASSPATH_KEY, None)


def configure_one_junction_delay(context, crossing_penalty_s):
    """Raise ValueError unless the delay at junctions is counted once: in the speeds of the network, which the Berlin model
    lowers for it, or in the crossing penalty (seconds) of the simulation and the plans (ADR-0320, ADR-0321).

    Every stage that plans or drives car trips calls it while it is configured, so that a run stops before its first stage.
    """
    in_speeds = (context.config(BUILDER_KEY, PT2MATSIM) == SUMO and context.config(PARAMS_KEY, "berlin") == "berlin")
    if not in_speeds and crossing_penalty_s == 0.0:
        raise ValueError("the speeds of this road network do not contain the delay at junctions and crossing_penalty_s is 0: "
                         "set crossing_penalty_s above 0 in a copy of the file that model_parameters_path names, or use "
                         f"{BUILDER_KEY}: sumo with {PARAMS_KEY}: berlin")
    if in_speeds and crossing_penalty_s > 0.0:
        raise ValueError(f"{PARAMS_KEY}: berlin already lowers the speeds for the delay at junctions, but every crossing also "
                         f"costs {crossing_penalty_s:g} s: set crossing_penalty_s to 0 in a copy of the file that "
                         f"model_parameters_path names, or use {PARAMS_KEY}: native")


def settings(context) -> SumoSettings | None:
    """Resolve SUMO inputs relative to the pipeline invocation directory."""
    builder = context.config(BUILDER_KEY)
    if builder == PT2MATSIM:
        return None
    if builder != SUMO:
        raise ValueError(f"{BUILDER_KEY} must be 'pt2matsim' or 'sumo', got {builder!r}")
    if context.config(ENRICHMENT_KEY) is not True:
        raise ValueError(f"{BUILDER_KEY}: sumo requires {ENRICHMENT_KEY}: true")

    params = context.config(PARAMS_KEY)
    if params not in ("berlin", "native"):
        raise ValueError(f"{PARAMS_KEY} must be 'berlin' or 'native', got {params!r}")
    hbs = context.config(HBS_KEY)
    if not isinstance(hbs, bool):
        raise ValueError(f"{HBS_KEY} must be a boolean, got {hbs!r}")
    drop_bike_only = context.config(DROP_BIKE_ONLY_KEY)
    if not isinstance(drop_bike_only, bool):
        raise ValueError(f"{DROP_BIKE_ONLY_KEY} must be a boolean, got {drop_bike_only!r}")
    fast_cleaner = context.config(FAST_CLEANER_KEY)
    if not isinstance(fast_cleaner, bool):
        raise ValueError(f"{FAST_CLEANER_KEY} must be a boolean, got {fast_cleaner!r}")
    optimize_io = context.config(OPTIMIZE_IO_KEY)
    if not isinstance(optimize_io, bool):
        raise ValueError(f"{OPTIMIZE_IO_KEY} must be a boolean, got {optimize_io!r}")
    repair_curvature = context.config(REPAIR_CURVATURE_KEY)
    if not isinstance(repair_curvature, bool):
        raise ValueError(f"{REPAIR_CURVATURE_KEY} must be a boolean, got {repair_curvature!r}")

    binary = context.config(BINARY_KEY)
    if not isinstance(binary, str) or not binary.strip():
        raise ValueError(f"{BINARY_KEY} must name the netconvert executable or its path")
    executable = shutil.which(os.path.expanduser(binary))
    if executable is None:
        raise ValueError(f"{BINARY_KEY}: netconvert executable not found: {binary!r}")
    _check_version(executable, context.config(MINIMUM_VERSION_KEY))

    type_files = context.config(TYPE_FILES_KEY)
    if not isinstance(type_files, (list, tuple)) or len(type_files) != 2:
        raise ValueError(f"{TYPE_FILES_KEY} must list two files in order: base, then urban override")
    base, override = (_resolved_file(value, TYPE_FILES_KEY, ",") for value in type_files)
    jars = _classpath_jars(context.config(CLASSPATH_KEY), params, hbs)
    return SumoSettings(params, hbs, str(Path(executable).resolve()), (base, override),
                        os.pathsep.join(jars), drop_bike_only, fast_cleaner, optimize_io, repair_curvature)


def _check_version(executable, minimum):
    """Refuse a netconvert older than ``minimum`` ("major.minor.patch") or one whose version cannot be read."""
    if not isinstance(minimum, str) or not _VERSION.fullmatch(minimum):
        raise ValueError(f"{MINIMUM_VERSION_KEY} must be a quoted version such as '1.25.0', got {minimum!r}")
    try:
        result = subprocess.run([executable, "--version"], capture_output=True, text=True,
                                timeout=_VERSION_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"{BINARY_KEY}: cannot read the version of {executable}: {error}") from error
    # The version is on the first line; later lines name compiler and library versions.
    first_line = (result.stdout or "").strip().partition("\n")[0]
    match = _VERSION.search(first_line)
    if result.returncode or match is None:
        raise ValueError(f"{BINARY_KEY}: cannot read the version of {executable} "
                         f"(exit {result.returncode}, first line {first_line!r})")
    found = match.group()
    if tuple(map(int, found.split("."))) < tuple(map(int, minimum.split("."))):
        raise ValueError(f"{BINARY_KEY}: {executable} is SUMO {found}, but {MINIMUM_VERSION_KEY} is {minimum}. "
                         "Older versions can crash on the full OSM network hours into a run.")


def _resolved_file(value, key, separator):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must contain non-empty file paths")
    path = Path(value).expanduser().resolve()
    if separator in str(path):
        raise ValueError(f"{key}: path contains the reserved separator {separator!r}: {path}")
    if not path.is_file():
        raise ValueError(f"{key}: file not found: {path}")
    return str(path)


def _classpath_jars(value, params, hbs):
    if isinstance(value, str):
        value = value.split(os.pathsep)
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{CLASSPATH_KEY} must specify a non-empty classpath of JAR files")

    required = ["org/matsim/contrib/sumo/SumoNetworkConverter", "org/matsim/core/network/NetworkUtils"]
    if params == "berlin":
        required.append(_BERLIN_MODEL)
        required.extend(
            f"{_BERLIN_MODEL}_{metric}_{junction}"
            for metric in ("capacity", "speedRelative")
            for junction in ("priority", "right_before_left", "traffic_light")
        )
    if hbs:
        required.append(_HBS_MODEL)
    if hbs or params == "berlin":
        required.append(f"{_NETWORK_PACKAGE}/params/ApplyNetworkParams")

    jars = tuple(_resolved_file(item, CLASSPATH_KEY, os.pathsep) for item in value)
    missing = {class_name + ".class" for class_name in required}
    for jar in jars:
        try:
            with ZipFile(jar) as archive:
                missing.difference_update(archive.namelist())
        except (BadZipFile, OSError) as exc:
            raise ValueError(f"{CLASSPATH_KEY}: cannot read JAR {jar}: {exc}") from exc
    if missing:
        raise ValueError(f"{CLASSPATH_KEY}: required classes missing for {params} (HBS={hbs}): "
                         + ", ".join(sorted(missing)))
    return jars


def artifact_token(config: SumoSettings) -> dict:
    """Fingerprint actual bytes and the order in which the inputs are consumed."""
    return {
        "binary": _fingerprint(config.binary, BINARY_KEY),
        "type_files": [_fingerprint(path, TYPE_FILES_KEY) for path in config.type_files],
        "classpath": [_fingerprint(path, CLASSPATH_KEY) for path in config.classpath.split(os.pathsep)],
    }


def _fingerprint(path, key):
    return {"path": path, "sha256": synpp_tokens.input_file_sha256(path, key)}
