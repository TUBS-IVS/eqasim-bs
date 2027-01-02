"""Overtaking, queue growth and travel times per mode in the prepared MATSim config (#829, ADR-0319)."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
import yaml

from braunschweig.matsim import config_modules
from braunschweig.matsim.simulation import road_dynamics as D
from tests.stage_context import PREPARED_MINIMAL_CONFIG

PRODUCTION = ("PassingQ", "kinematicWaves", True)


def _jar(path, names=(D.TRAVEL_TIMES_MODULE_CLASS,)):
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, b"")
    return path


def _config(tmp_path):
    path = tmp_path / "config.xml"
    path.write_bytes(PREPARED_MINIMAL_CONFIG.encode("utf-8"))
    return path


class _Context:
    def __init__(self, values=()):
        self.values, self.declared = dict(values), {}

    def config(self, key, default=None):
        self.declared[key] = default
        return self.values.get(key, default)


def test_the_production_config_and_the_defaults_agree():
    context = _Context()
    D.configure(context)
    defaults = tuple(context.declared[key] for key in (D.KEY_LINK_DYNAMICS, D.KEY_TRAFFIC_DYNAMICS,
                                                       D.KEY_SEPARATE_TRAVEL_TIMES))
    base = yaml.safe_load((Path(__file__).resolve().parents[1] / "configs" / "base_bs.yml").read_text("utf-8"))["config"]
    assert defaults == PRODUCTION == tuple(base[key] for key in context.declared)


def test_apply_writes_the_three_settings_and_keeps_every_other_byte(tmp_path):
    config = _config(tmp_path)
    D.apply(config, *PRODUCTION)
    assert config.read_bytes() == (PREPARED_MINIMAL_CONFIG.replace('"FIFO"', '"PassingQ"').replace(
        '"queue"', '"kinematicWaves"').replace('"separateModes" value="false"', '"separateModes" value="true"')
    ).encode("utf-8")


def test_the_generated_values_leave_the_config_unchanged(tmp_path):
    config = _config(tmp_path)
    D.apply(config, "FIFO", "queue", False)
    assert config.read_bytes() == PREPARED_MINIMAL_CONFIG.encode("utf-8")


def test_a_jar_without_the_java_module_is_refused(tmp_path):
    D.require_support_in_jar(_jar(tmp_path / "new.jar"))
    with pytest.raises(RuntimeError, match="free flow"):
        D.require_support_in_jar(_jar(tmp_path / "old.jar", names=("other.class",)))


@pytest.mark.parametrize("key,value", [
    (D.KEY_LINK_DYNAMICS, "SeepageQ"), (D.KEY_LINK_DYNAMICS, "passingq"), (D.KEY_TRAFFIC_DYNAMICS, "withHoles"),
    (D.KEY_SEPARATE_TRAVEL_TIMES, "true")])
def test_an_unknown_value_fails_when_the_pipeline_is_configured(key, value):
    with pytest.raises(ValueError, match=key):
        D.configure(_Context({key: value}))


def test_prepare_writes_the_settings_before_the_initial_mode_choice_copies_the_config(tmp_path, monkeypatch):
    from braunschweig.costs import switch
    from braunschweig.matsim import initial_mode_choice as I
    from braunschweig.matsim.simulation import mode_choice_reach as R, plan_check as C, prepare
    from tests.stage_context import prepare_reach_defaults
    config = _config(tmp_path)
    _jar(tmp_path / "eqasim.jar")
    seen = []
    monkeypatch.setattr(prepare.delegate, "execute", lambda context: "config.xml")
    monkeypatch.setattr(prepare, "_attach_vrb_tariff_zones", lambda context: None)
    monkeypatch.setattr(prepare, "_summarise_final_schedule", lambda context: {})
    monkeypatch.setattr(prepare, "_write_vrb_fare_inputs", lambda context, result, summary: None)
    monkeypatch.setattr(R, "require_border_vehicle_constraint", lambda jar_path: None)
    monkeypatch.setattr(I, "run", lambda context, result, excluded, reach: seen.append(tuple(
        config_modules.read_param(config, module, name) for module, name in (
            ("qsim", "linkDynamics"), ("qsim", "trafficDynamics"), ("travelTimeCalculator", "separateModes")))) or {})
    values = {**prepare_reach_defaults(), prepare.VRB_FARES_KEY: True, "cordon_enabled": False, "freight_enabled": False,
              "osm_road_enrichment": False, prepare.PARKING_KEY: False, C.KEY_ENABLED: False, I.KEY_ENABLED: True,
              "braunschweig.frozen_pt_walk_lift.enabled": False, "household_vehicle_sharing_enabled": False,
              prepare.loop_mode_rule.KEY_ENABLED: False, switch.KEY_ENABLED: False,
              **dict(zip((D.KEY_LINK_DYNAMICS, D.KEY_TRAFFIC_DYNAMICS, D.KEY_SEPARATE_TRAVEL_TIMES), PRODUCTION))}

    class _ExecuteContext:
        def config(self, key):
            return values[key]

        def path(self, name=None):
            return str(tmp_path)

        def stage(self, name, **kwargs):
            return "eqasim.jar"

    prepare.execute(_ExecuteContext())
    assert seen == [("PassingQ", "kinematicWaves", "true")]


@pytest.mark.parametrize("separate", [True, False])
def test_an_older_jar_stops_the_stage_before_the_long_preparation(tmp_path, monkeypatch, separate):
    from braunschweig.matsim.simulation import prepare
    from tests.stage_context import prepare_reach_defaults
    _jar(tmp_path / "eqasim.jar", names=("other.class",))

    class _Started(Exception):
        pass

    def start(context, **options):
        raise _Started

    monkeypatch.setattr(prepare.delegate, "execute", start)
    values = {**prepare_reach_defaults(), "osm_road_enrichment": False, D.KEY_SEPARATE_TRAVEL_TIMES: separate}

    class _ExecuteContext:
        def config(self, key):
            return values[key]

        def path(self, name=None):
            return str(tmp_path)

        def stage(self, name, **kwargs):
            return "eqasim.jar"

    with pytest.raises(RuntimeError if separate else _Started):
        prepare.execute(_ExecuteContext())
