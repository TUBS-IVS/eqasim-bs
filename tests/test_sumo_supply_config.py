"""Exercise opt-in, preflight validation and the SUMO-to-cap handoff."""

import gzip
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
import yaml
from synpp.pipeline import ConfigurationContext, ValidateContext

from braunschweig import config_compose
from matsim.scenario.supply import osm


_SUMO_MODULE = "braunschweig.matsim.scenario.sumo_network"
_OSM_DIRECTED_CONVERTER = "tools/pt2matsim/DirectedOsmNetworkConverter.java"
_JAVA_PACKAGE = "org/matsim/application/prepare/network"


def test_network_overlay_stops_after_mapping_and_keeps_production_builder():
    configs = Path(__file__).resolve().parents[1] / "configs"
    merged = config_compose.compose(configs / "base_bs.yml", configs / "overlays/network_only.yml")
    assert merged["run"] == ["matsim.scenario.supply.processed"]
    options = merged["config"]
    assert (options["road_network_builder"], options["sumo_network_params"]) == ("sumo", "berlin")
    assert options["pt2matsim_bus_precheck"] is True
    assert options["cache_share_export"] is False
    assert options["analysis_working_directory"] == merged["working_directory"]
    overlay = yaml.safe_load((configs / "overlays/network_only.yml").read_text(encoding="utf-8"))
    assert set(overlay["config"]) == {
        "sampling_rate", "output_path", "analysis_working_directory", "output_prefix",
        "cache_share_enabled", "cache_share_export",
    }


class _StageContext(ValidateContext):
    """Use synpp's declared-config contract and stand in for the two upstream inputs."""

    def path(self, name=None):
        return str(self.cache_path if name is None else self.cache_path / "cleaned")

    def stage(self, name):
        assert name == "data.spatial.iris"
        return SimpleNamespace(crs="EPSG:25832")


def _context(path, options):
    declaration = ConfigurationContext(options)
    osm.configure(declaration)
    return _StageContext(declaration.required_config, path)


def _reports_version(monkeypatch, text):
    """Let the fixture executable answer ``--version`` like netconvert does."""
    monkeypatch.setattr(osm.sumo_config.subprocess, "run",
                        lambda cmd, **_: SimpleNamespace(returncode=0, stdout=text, stderr=""))


def _jar(path, *classes):
    with ZipFile(path, "w") as archive:
        for class_name in classes:
            archive.writestr(class_name + ".class", b"fixture")
    return path


@pytest.fixture
def sumo_options(tmp_path, monkeypatch):
    _reports_version(monkeypatch, "Eclipse SUMO netconvert 1.25.0\n")
    source = tmp_path / _OSM_DIRECTED_CONVERTER
    source.parent.mkdir(parents=True)
    source.write_text("// directed converter fixture", encoding="utf-8")
    # A real executable for portable path validation. The SUMO build is stubbed.
    binary = tmp_path / ("netconvert" + Path(sys.executable).suffix)
    shutil.copy2(sys.executable, binary)
    types = [tmp_path / "default types.xml", tmp_path / "urban types.xml"]
    for path in types:
        path.write_text("<types/>", encoding="utf-8")
    importer = _jar(tmp_path / "importer.jar", f"{_JAVA_PACKAGE}/CreateNetworkFromSumo",
                    "org/matsim/contrib/sumo/SumoNetworkConverter", "org/matsim/core/network/NetworkUtils")
    return {
        "road_network_builder": "sumo", "osm_road_enrichment": True,
        "eqasim_source_path": str(tmp_path),
        "sumo_network_params": "native", "sumo_hbs_capacity": False,
        "sumo_binary": str(binary), "sumo_type_files": list(map(str, types)),
        "sumo_matsim_classpath": [str(importer)],
    }


def test_default_ignores_sumo_tools_and_source_token(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, _SUMO_MODULE, None)
    legacy = _context(tmp_path, {"osm_road_enrichment": False})
    unused = _context(tmp_path, {"osm_road_enrichment": False, "sumo_binary": "missing",
                                 "sumo_fast_network_cleaner": "unused",
                                 "sumo_optimize_io": "unused",
                                 "sumo_drop_bike_only_links": False,
                                 "sumo_matsim_classpath": ["missing.jar"]})
    assert legacy.config("road_network_builder") == "pt2matsim"
    assert legacy.required_config == unused.required_config
    assert osm.validate(legacy) == osm.validate(unused)


@pytest.mark.parametrize(("overrides", "error"), [
    ({"road_network_builder": "other"}, "road_network_builder"),
    ({"osm_road_enrichment": False}, "osm_road_enrichment"),
    ({"sumo_network_params": "other"}, "sumo_network_params"),
    ({"sumo_hbs_capacity": "false"}, "sumo_hbs_capacity"),
    ({"sumo_drop_bike_only_links": "false"}, "sumo_drop_bike_only_links"),
    ({"sumo_fast_network_cleaner": "false"}, "sumo_fast_network_cleaner"),
    ({"sumo_optimize_io": "false"}, "sumo_optimize_io"),
    ({"sumo_repair_curvature": "false"}, "sumo_repair_curvature"),
    ({"sumo_binary": "missing-netconvert"}, "sumo_binary"),
    ({"sumo_type_files": ["only-one.xml"]}, "sumo_type_files"),
    ({"sumo_type_files": ["missing.xml", "missing-too.xml"]}, "sumo_type_files"),
    ({"sumo_matsim_classpath": ["missing.jar"]}, "sumo_matsim_classpath"),
    ({"sumo_network_params": "berlin"}, "BerlinNetworkParams"),
    ({"sumo_hbs_capacity": True}, "HBSNetworkParams"),
])
def test_invalid_sumo_config_fails_before_network_build(tmp_path, sumo_options, monkeypatch,
                                                        overrides, error):
    monkeypatch.setitem(sys.modules, _SUMO_MODULE, None)
    with pytest.raises(ValueError, match=error):
        context = _context(tmp_path, {**sumo_options, **overrides})
        osm.validate(context)


@pytest.mark.parametrize("reported, minimum, error", [
    # First lines as printed by the two installations of the 100 % runs.
    ("Eclipse SUMO netconvert Version 1.24.0\n Build features: Linux-6.8.0", None, r"1\.24\.0.*1\.25\.0"),
    ("Eclipse SUMO netconvert 1.25.0\n Build features: Linux-6.8.0", None, None),
    ("Eclipse SUMO netconvert 1.100.0\n", None, None),   # compared as numbers, not as text
    ("Eclipse SUMO netconvert Version 1.24.0\n", "1.24.0", None),
    ("not a version line\n", None, "version"),
    ("Eclipse SUMO netconvert 1.25.0\n", 1.25, "sumo_minimum_version"),
])
def test_old_netconvert_is_refused_before_the_run_starts(tmp_path, sumo_options, monkeypatch, reported, minimum, error):
    """netconvert 1.24.0 crashed on the cordon OSM on 2026-12-15 and again four hours into the full run of 2026-12-19.
    synpp calls ``validate`` before the first stage runs, so the refusal costs seconds."""
    monkeypatch.setitem(sys.modules, _SUMO_MODULE, SimpleNamespace(source_token=lambda: {}))
    _reports_version(monkeypatch, reported)
    if minimum is not None:
        sumo_options["sumo_minimum_version"] = minimum
    context = _context(tmp_path, sumo_options)
    if error is None:
        assert osm.validate(context)
    else:
        with pytest.raises(ValueError, match=error):
            osm.validate(context)


def test_cli_without_converter_library_is_not_a_usable_classpath(tmp_path, sumo_options, monkeypatch):
    monkeypatch.setitem(sys.modules, _SUMO_MODULE, SimpleNamespace(source_token=lambda: {}))
    cli = _jar(tmp_path / "cli.jar", f"{_JAVA_PACKAGE}/CreateNetworkFromSumo")
    sumo_options["sumo_matsim_classpath"] = [str(cli)]
    with pytest.raises(ValueError, match="SumoNetworkConverter"):
        osm.validate(_context(tmp_path, sumo_options))


def test_sumo_token_tracks_replaced_inputs(tmp_path, sumo_options, monkeypatch):
    monkeypatch.setitem(sys.modules, _SUMO_MODULE, SimpleNamespace(source_token=lambda: {"test": 1}))
    context = _context(tmp_path, sumo_options)
    initial = osm.validate(context)
    assert initial["sumo_sources"] == {"test": 1}
    for filename in [sumo_options["sumo_binary"], *sumo_options["sumo_type_files"],
                     *sumo_options["sumo_matsim_classpath"]]:
        # A ZIP may have trailing bytes. Its members stay intact while its digest changes.
        with open(filename, "ab") as handle:
            handle.write(b"new local artifact")
        current = osm.validate(context)
        assert current != initial, filename
        initial = current


def test_sumo_bike_filter_is_in_the_sumo_cache_key(tmp_path, sumo_options):
    default = _context(tmp_path, sumo_options)
    full = _context(tmp_path, {**sumo_options, "sumo_drop_bike_only_links": False})
    assert default.config("sumo_drop_bike_only_links") is True
    assert osm.sumo_config.settings(full).drop_bike_only_links is False
    assert default.required_config != full.required_config


def test_sumo_cleaner_switch_changes_cache_and_defaults_to_fast(tmp_path, sumo_options):
    default = _context(tmp_path, sumo_options)
    original = _context(tmp_path, {**sumo_options, "sumo_fast_network_cleaner": False})
    assert osm.sumo_config.settings(default).fast_cleaner is True
    assert osm.sumo_config.settings(original).fast_cleaner is False
    assert default.required_config != original.required_config


@pytest.mark.parametrize("optimized", [True, False])
@pytest.mark.parametrize("fallback", [0, 1])
def test_sumo_path_uses_directed_source_and_caps_sumo_output(
        tmp_path, sumo_options, monkeypatch, optimized, fallback, caplog):
    caplog.set_level("INFO")
    derived = 1 - fallback
    counts = dict(derived_road_links=derived, road_links_seen=1, legacy_road_links=fallback,
                  road_links_with_unresolved_values=0)
    source = dict(links_seen=1, resolved_links=derived, unresolved_links=fallback)
    if not optimized:
        sumo_options["sumo_optimize_io"] = False
    context = _context(tmp_path, sumo_options)

    def run_pt2matsim(context, command, arguments):
        if command.endswith("CreateDefaultOsmConfig"):
            (tmp_path / arguments[0]).write_text(
                '<config><module name="OsmConverter">'
                '<param name="outputNetworkFile" value="null" />'
                '<parameterset type="wayDefaultParams"><param name="osmKey" value="highway" />'
                '<param name="osmValue" value="unclassified" />'
                '<param name="allowedTransportModes" value="car" />'
                '</parameterset></module></config>',
                encoding="utf-8",
            )
        else:
            assert Path(command) == tmp_path / _OSM_DIRECTED_CONVERTER
            (tmp_path / "network_pt2matsim.xml.gz").write_bytes(b"directed source")

    def build(context, settings, osm_path, config_path, reference, output, audit_path, cap_kmh, crs, *, run_pt):
        assert settings.optimize_io is optimized
        assert (run_pt is not None) is optimized
        if optimized:
            assert not reference.exists()
            run_pt()
        assert osm_path == tmp_path / "cleaned/output.osm.gz"
        assert config_path == tmp_path / "config.xml"
        assert reference.read_bytes() == b"directed source"
        assert output == tmp_path / "network_static.xml.gz"
        assert audit_path == tmp_path / "supply_osm_links.jsonl.gz"
        assert cap_kmh == 130 and crs == "EPSG:25832"
        assert settings.params == "native" and settings.hbs is False
        assert settings.drop_bike_only_links is True
        assert Path(settings.binary) == Path(sumo_options["sumo_binary"])
        assert tuple(settings.type_files) == tuple(sumo_options["sumo_type_files"])
        assert settings.classpath.split(os.pathsep) == sumo_options["sumo_matsim_classpath"]
        output.write_bytes(gzip.compress(
            b'<network><links>\n<link id="sumo" from="a" to="b" length="20" freespeed="50"'
            b' capacity="300" permlanes="1" modes="car"/>\n</links></network>'
        ))
        return {"osm_road_enrichment": {"counts": counts}, "sumo": {"source": {"counts": source}}}

    monkeypatch.setattr(osm.pt2matsim, "run", run_pt2matsim)
    monkeypatch.setattr(osm.osm_road_attributes, "enrich_network",
                        lambda *args: pytest.fail("Legacy enrichment must not run for SUMO"))
    monkeypatch.setitem(sys.modules, _SUMO_MODULE, SimpleNamespace(build=build))
    assert osm.execute(context) == "network.xml.gz"
    with gzip.open(tmp_path / "network.xml.gz", "rb") as network:
        link = ET.parse(network).find("./links/link")
    assert link.get("id") == "sumo"
    assert float(link.get("freespeed")) * 3.6 == pytest.approx(130)
    assert not (tmp_path / "network_pt2matsim.xml.gz").exists()
    report = json.loads((tmp_path / "supply_osm_report.json").read_text(encoding="utf-8"))
    assert report["road_network_builder"] == "sumo"
    assert report["sumo_drop_bike_only_links"] is True
    assert report["sumo_fast_network_cleaner"] is True
    assert report["sumo_optimize_io"] is optimized
    assert report["sumo_repair_curvature"] is True
    assert report["sumo_network_params"] == "native" and report["sumo_hbs_capacity"] is False
    assert report["car_links_capped"] == 1
    assert report["sumo"]["source"]["counts"] == source
    assert report["osm_road_enrichment"]["counts"] == counts
    level = "WARNING" if fallback else "INFO"
    assert any(r.levelname == level and f"static OSM road attributes: derived {derived} of 1 road links, "
               f"{fallback} use the converter fallback" in r.message for r in caplog.records)
    assert any(r.levelname == level and f"SUMO source positions: resolved {derived} of 1 links, "
               f"{fallback} unresolved" in r.message for r in caplog.records)
