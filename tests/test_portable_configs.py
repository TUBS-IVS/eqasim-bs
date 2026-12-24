"""The run configurations name tools and repository files, never a place on one machine (task 2.1).

A clone of the repository plus the installed tools must run the configs without editing a path.
Tools (``uv``, Java, Maven, osmosis, osmconvert) are found on the PATH; the PopulationSim settings,
logging and controls files are committed in ``environments/populationsim/configs/``.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from braunschweig import synpp_tokens
from braunschweig.popsim import tool_version

ROOT = Path(__file__).resolve().parents[1]
POPSIM_CONFIGS = ROOT / "environments" / "populationsim" / "configs"
PRODUCTION_SETTINGS = POPSIM_CONFIGS / "settings_tier3_mef100_intseed_numba.yaml"
FOUR_LEVEL_SETTINGS = POPSIM_CONFIGS / "settings_four_levels_mef100_intseed_numba.yaml"

KEY_PREFIX = "braunschweig.population.popsim."
KEY_METHOD = "braunschweig.population.method"
KEY_CONTROLS = KEY_PREFIX + "controls_path"
KEY_CONTROLS_SOURCE = KEY_PREFIX + "controls_source"
KEY_SETTINGS = KEY_PREFIX + "settings_path"
KEY_LOGGING = KEY_PREFIX + "logging_path"

MACHINE_PATH = re.compile(r"/home/|/usr/bin/|(?<![A-Za-z])[A-Za-z]:[\\/]")
# A value that starts like this is a place outside the repository, also a folder MACHINE_PATH does not list.
ABSOLUTE_VALUE = re.compile(r"[/~\\]|[A-Za-z]:")

# SHA-256 of the files of the reference run (settings, logging) and of popsim/configs/_prep3_controls.csv
# of the public repository TUBS-IVS/popsimprep (controls).
REFERENCE_SHA256 = {
    "settings_tier3_mef100_intseed_numba.yaml":
        "f585ea362b9ccf82aa3cb17ed4bdc779727bcb66eca4e93a6d191e9c96f6b06e",
    "logging.yaml": "863e60c0683d8232c8418428867df29687f04204daa90adb19a3378da6b208c4",
    "controls_open.csv": "0dc2d2c418fd4ad76b5a203fa4c327652bbdd79473ecb22a1e60a38736b89faf",
}


def _strings(node):
    """Every string value of a parsed YAML document, those in lists and nested mappings included."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, (dict, list)):
        for child in (node.values() if isinstance(node, dict) else node):
            yield from _strings(child)


def test_no_config_names_a_place_on_one_machine():
    # The line search also covers comments; the values are searched for every absolute path.
    found = [f"{path.name}: {line.strip()}" for path in sorted((ROOT / "configs").rglob("*.yml"))
             for line in path.read_text(encoding="utf-8").splitlines() if MACHINE_PATH.search(line)]
    found += [f"{path.name}: value {value}" for path in sorted((ROOT / "configs").rglob("*.yml"))
              for value in _strings(yaml.safe_load(path.read_text(encoding="utf-8"))) if ABSOLUTE_VALUE.match(value)]
    assert found == []


@pytest.mark.parametrize("name", sorted(REFERENCE_SHA256))
def test_the_production_balancing_files_are_the_ones_the_reference_run_used(name):
    # text_file_sha256 normalises line endings, so a CRLF checkout gives the same digest.
    assert synpp_tokens.text_file_sha256(POPSIM_CONFIGS / name) == REFERENCE_SHA256[name]


def test_the_four_level_settings_are_production_without_the_district_level():
    production = yaml.safe_load(PRODUCTION_SETTINGS.read_text(encoding="utf-8"))
    four_levels = yaml.safe_load(FOUR_LEVEL_SETTINGS.read_text(encoding="utf-8"))
    production["geographies"].remove("KREIS")
    production["input_table_list"] = [
        entry for entry in production["input_table_list"] if entry["tablename"] != "KREIS_control_data"]
    production["models"].remove("sub_balancing.geography=KREIS")
    production["output_tables"]["tables"].remove("summary_KREIS")
    assert four_levels == production


def _popsim_configs():
    """(name, config dict) of the base config and every fixture with a PopulationSim method."""
    paths = [ROOT / "configs" / "base_bs.yml", *sorted((ROOT / "configs" / "fixtures").glob("*.yml"))]
    for path in paths:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
        if config.get(KEY_METHOD) in ("popsim_mid", "popsim_open"):
            yield path.name, config


@pytest.mark.parametrize("name, config", list(_popsim_configs()), ids=[n for n, _ in _popsim_configs()])
def test_popsim_configs_name_files_of_the_repository(name, config):
    keys = [KEY_SETTINGS, KEY_LOGGING]
    if config.get(KEY_CONTROLS_SOURCE, "csv") != "catalog":  # the code default is csv
        keys.append(KEY_CONTROLS)
    for key in keys:
        value = config.get(key)
        assert value and not Path(value).is_absolute() and (ROOT / value).is_file(), (
            f"{name}: {key} = {value!r} is no file of the repository (a relative path is expected)")


def test_the_popsim_configs_are_found():
    names = [name for name, _ in _popsim_configs()]
    assert "base_bs.yml" in names and len(names) >= 5, names


def test_resolve_config_file_finds_a_repository_file_from_any_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    resolved = tool_version.resolve_config_file(
        "environments/populationsim/configs/logging.yaml", key="logging_path")
    assert resolved == POPSIM_CONFIGS / "logging.yaml" and resolved.is_absolute()
    assert tool_version.resolve_config_file(str(resolved), key="logging_path") == resolved


@pytest.mark.parametrize("configured", ["", None])
def test_resolve_config_file_refuses_an_empty_value_and_names_the_key(configured):
    with pytest.raises(RuntimeError, match="logging_path"):
        tool_version.resolve_config_file(configured, key="logging_path")


def test_resolve_config_file_refuses_a_missing_file_and_names_key_and_path():
    with pytest.raises(RuntimeError) as excinfo:
        tool_version.resolve_config_file("no/such/file.yaml", key="logging_path")
    message = str(excinfo.value)
    # the message quotes the resolved path (repr), so a Windows backslash shows doubled
    assert "logging_path" in message and repr(str(ROOT / "no" / "such" / "file.yaml")) in message
