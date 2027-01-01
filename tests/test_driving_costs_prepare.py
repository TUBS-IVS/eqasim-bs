"""The module ``braunschweigDrivingCosts`` in the simulation configuration of the prepare stage (issue #930)."""
from __future__ import annotations

import zipfile

import pytest

from braunschweig.costs import switch
from braunschweig.matsim import config_modules, initial_mode_choice as I
from braunschweig.matsim.simulation import driving_costs, plan_check as C, prepare
from braunschweig.matsim.simulation import mode_choice_reach as R
from tests.stage_context import PREPARED_MINIMAL_CONFIG, prepare_reach_defaults

MODULE = "braunschweigDrivingCosts"


def _jar(path, classes=driving_costs.CLASSES):
    with zipfile.ZipFile(path, "w") as archive:
        for name in classes:
            archive.writestr(name, b"")
    return path


def _config(path):
    path.write_text(PREPARED_MINIMAL_CONFIG, encoding="utf-8")
    return path


@pytest.mark.parametrize("shift,text", [(0.0, "0.0"), (-1e-05, "-0.00001"), (2, "2.0")])
def test_apply_writes_the_shift_as_plain_decimal_text(tmp_path, shift, text):
    config = _config(tmp_path / "config.xml")
    driving_costs.apply(config, _jar(tmp_path / "eqasim.jar"), shift)
    assert config_modules.read_module(config, MODULE) == {"enabled": "true", "carConstantShift_u": text}


def test_apply_refuses_a_jar_without_the_cost_class_before_any_edit(tmp_path):
    config = _config(tmp_path / "config.xml")
    before = config.read_bytes()
    old = [name for name in driving_costs.CLASSES if not name.endswith("/DrivingCost.class")]
    assert len(old) == len(driving_costs.CLASSES) - 1
    with pytest.raises(RuntimeError, match="DrivingCost.class"):
        driving_costs.apply(config, _jar(tmp_path / "eqasim.jar", old), 0.0)
    assert config.read_bytes() == before


class _ConfigureContext:
    def __init__(self, values):
        self.calls, self._values = {}, {"cordon_enabled": False, "freight_enabled": False, **values}

    def config(self, key, default=None, **kwargs):
        self.calls[key] = default
        return self._values.get(key, default)

    def stage(self, name, **kwargs):
        pass


def test_configure_declares_the_shift_only_with_the_switch_on_and_refuses_a_non_number():
    off = _ConfigureContext({})
    prepare.configure(off)
    assert driving_costs.KEY_CAR_CONSTANT_SHIFT not in off.calls
    on = _ConfigureContext({switch.KEY_ENABLED: True})
    prepare.configure(on)
    assert on.calls[driving_costs.KEY_CAR_CONSTANT_SHIFT] == 0.0
    for bad in (float("nan"), float("inf"), True, "0.1"):
        with pytest.raises(ValueError, match=driving_costs.KEY_CAR_CONSTANT_SHIFT):
            prepare.configure(_ConfigureContext({switch.KEY_ENABLED: True, driving_costs.KEY_CAR_CONSTANT_SHIFT: bad}))
    with pytest.raises(ValueError, match=switch.KEY_ENABLED):
        prepare.configure(_ConfigureContext({switch.KEY_ENABLED: "true"}))


@pytest.mark.parametrize("enabled", [True, False])
def test_execute_writes_the_module_before_the_initial_mode_choice_reads_the_config(tmp_path, monkeypatch, enabled):
    config = _config(tmp_path / "config.xml")
    before = config.read_bytes()
    _jar(tmp_path / "eqasim.jar")
    seen = []
    monkeypatch.setattr(prepare.delegate, "execute", lambda context: "config.xml")
    monkeypatch.setattr(prepare, "_attach_vrb_tariff_zones", lambda context: None)
    monkeypatch.setattr(prepare, "_summarise_final_schedule", lambda context: {})
    monkeypatch.setattr(prepare, "_write_vrb_fare_inputs", lambda context, result, summary: None)
    monkeypatch.setattr(I, "run", lambda context, result, excluded, reach:
                        seen.append(config_modules.read_module(config, MODULE)) or {})
    monkeypatch.setattr(R, "require_border_vehicle_constraint", lambda jar_path: None)
    values = {prepare.VRB_FARES_KEY: True, "cordon_enabled": False, "freight_enabled": False,
              "osm_road_enrichment": False, prepare.PARKING_KEY: False, C.KEY_ENABLED: False, I.KEY_ENABLED: True,
              "braunschweig.frozen_pt_walk_lift.enabled": False, "household_vehicle_sharing_enabled": False,
              prepare.loop_mode_rule.KEY_ENABLED: False, switch.KEY_ENABLED: enabled,
              **prepare_reach_defaults()}
    if enabled:
        values[driving_costs.KEY_CAR_CONSTANT_SHIFT] = -0.25

    class _Context:
        def config(self, key):
            return values[key]  # off: a read of the shift would raise, the key is not declared

        def path(self, name=None):
            return str(tmp_path)

        def stage(self, name, **kwargs):
            return "eqasim.jar"

    assert prepare.execute(_Context()) == "config.xml"
    if enabled:
        assert seen == [{"enabled": "true", "carConstantShift_u": "-0.25"}]
    else:
        assert seen == [None]
        assert config.read_bytes() == before
