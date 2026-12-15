"""Configuration and cache inputs for the optional SUMO road network."""

import os
import shutil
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
BINARY_KEY = "sumo_binary"
TYPE_FILES_KEY = "sumo_type_files"
CLASSPATH_KEY = "sumo_matsim_classpath"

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


def configure(context):
    builder = context.config(BUILDER_KEY, PT2MATSIM)
    if builder == SUMO:
        context.config(PARAMS_KEY, "berlin")
        context.config(HBS_KEY, True)
        context.config(BINARY_KEY, "netconvert")
        context.config(TYPE_FILES_KEY, None)
        context.config(CLASSPATH_KEY, None)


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

    binary = context.config(BINARY_KEY)
    if not isinstance(binary, str) or not binary.strip():
        raise ValueError(f"{BINARY_KEY} must name the netconvert executable or its path")
    executable = shutil.which(os.path.expanduser(binary))
    if executable is None:
        raise ValueError(f"{BINARY_KEY}: netconvert executable not found: {binary!r}")

    type_files = context.config(TYPE_FILES_KEY)
    if not isinstance(type_files, (list, tuple)) or len(type_files) != 2:
        raise ValueError(f"{TYPE_FILES_KEY} must list two files in order: base, then urban override")
    base, override = (_resolved_file(value, TYPE_FILES_KEY, ",") for value in type_files)
    jars = _classpath_jars(context.config(CLASSPATH_KEY), params, hbs)
    return SumoSettings(params, hbs, str(Path(executable).resolve()), (base, override), os.pathsep.join(jars))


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
