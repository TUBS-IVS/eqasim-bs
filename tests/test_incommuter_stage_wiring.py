"""Stage-wiring checks for the per-Bundesland in-commuter mode reference (#129)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.mikrozensus.reference import source_bundeslaender  # noqa: E402


def test_source_bundeslaender_from_pendler_flows():
    # execute() derives the set of source Bundeslaender from the pendler flows'
    # orig_ars column; only Niedersachsen (03) and Sachsen-Anhalt (15) appear here.
    flows = pd.DataFrame({
        "orig_ars": ["03241", "03101", "15001", "03151"],
        "dest_ars": ["03101", "03101", "03101", "03101"],
        "flow": [10, 20, 5, 7],
    })
    assert source_bundeslaender(flows["orig_ars"]) == ["Niedersachsen", "Sachsen-Anhalt"]


def test_configure_declares_default_on_flag():
    # configure() must declare the new flag with default True when the cordon is enabled.
    import braunschweig.synthesis.incommuters as inc

    seen = {}

    class _Ctx:
        def config(self, key, default=None, **kwargs):   # **kwargs: synpp's volatile= (configure_pt_check, #528)
            seen[key] = default
            # cordon must be enabled so configure() proceeds past the early return.
            if key == "cordon_enabled":
                return True
            # keep the real_origin branch (extra stages/configs) out of this unit test.
            if key == "cordon_incommuter_real_origin":
                return False
            return default

        def stage(self, *a, **k):
            pass

    inc.configure(_Ctx())
    assert "cordon_incommuter_mode_reference_by_bundesland" in seen
    assert seen["cordon_incommuter_mode_reference_by_bundesland"] is True


# -- home and entry gate of external employees drawn from the workplace (ADR-0260) -------------------------------------

_SWITCH = "braunschweig.incommuters.home_by_workplace_distance_enabled"
_TABLE = "braunschweig.incommuters.origin_weights_path"


def _context(tmp_path, **config):
    """A configured stage context: one-argument reads of declared keys only, as synpp enforces in ``execute``."""
    from braunschweig.synthesis import incommuters
    from tests.test_incommuter_donor_consistency import ConfigContext

    ctx = ConfigContext({
        "cordon_enabled": True, "random_seed": 1234, "data_path": str(tmp_path), "sampling_rate": 0.1,
        "braunschweig.political_prefix": ["03101", "03102", "03103"], "cordon_incommuter_mode_balance": False,
        "cordon_incommuter_mode_reference_by_bundesland": False, incommuters._pt_connections.KEY_ENABLED: False,
        incommuters._incommuter_classes.KEY_ENABLED: False,
        incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_STRAIGHT_LINE, **config})
    incommuters.configure(ctx)
    return ctx


def _write_table(ctx, text=None):
    from tests import incommuter_home_choice_fixture as home_choice

    path = Path(ctx.cfg["data_path"]) / ctx.cfg[_TABLE]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(home_choice.TABLE_TEXT if text is None else text, encoding="utf-8")


def test_the_home_choice_is_declared_and_its_own_keys_only_with_the_switch(tmp_path):
    off = _context(tmp_path)
    assert off.cfg[_SWITCH] is False
    assert not {_TABLE, "cordon_gravity_beta", "cordon_gravity_capacity_exponent"} & set(off.cfg)
    on = _context(tmp_path, **{_SWITCH: True})
    assert on.cfg[_TABLE] == "braunschweig/pendler/incommuter_origin_weights_2024.csv"
    # the defaults of the stage that owns the two keys
    from braunschweig.synthesis import cordon_gates
    from tests.test_incommuter_donor_consistency import ConfigContext
    gates = ConfigContext({"cordon_enabled": True, "braunschweig.political_prefix": ["03101"]})
    cordon_gates.configure(gates)
    for key in ("cordon_gravity_beta", "cordon_gravity_capacity_exponent"):
        assert on.cfg[key] == gates.cfg[key]


def test_switch_requires_real_homes(tmp_path):
    with pytest.raises(ValueError) as error:
        _context(tmp_path, **{_SWITCH: True, "cordon_incommuter_real_origin": False})
    assert _SWITCH in str(error.value) and "cordon_incommuter_real_origin" in str(error.value)


def test_the_production_configuration_switches_the_home_choice_on():
    import yaml

    config = yaml.safe_load((REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"]
    assert config[_SWITCH] is True and config.get("cordon_incommuter_real_origin", True) is True


def test_weight_table_enters_the_cache_token(tmp_path, monkeypatch):
    from braunschweig import synpp_tokens
    from braunschweig.synthesis import incommuters
    from tests import incommuter_home_choice_fixture as home_choice

    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "archive")
    # off: the table may be absent and leaves no trace in the token
    assert "incommuter_origin_weights" not in incommuters.validate(_context(tmp_path))["files"]
    on = _context(tmp_path, **{_SWITCH: True})
    with pytest.raises(RuntimeError, match="origin_weights_path"):
        incommuters.validate(on)
    _write_table(on)
    first = incommuters.validate(on)
    assert "braunschweig.data.cordon.incommuter_home_choice" in first["modules"]
    _write_table(on, home_choice.TABLE_TEXT.replace("0.9,official", "0.8,official"))
    assert incommuters.validate(on)["files"] != first["files"]
    _write_table(on)
    assert incommuters.validate(on) == first
    # a ring the table was not built for stops the build of the stage graph, not the run hours later
    with pytest.raises(ValueError, match="cordon_network_source_buffer_m"):
        incommuters.validate(_context(tmp_path, **{_SWITCH: True, "cordon_network_source_buffer_m": 30000.0}))


@pytest.mark.parametrize("enabled", [True, False])
def test_the_stage_draws_the_homes_and_reports_them_only_with_the_switch(tmp_path, monkeypatch, enabled):
    import geopandas as gpd
    from braunschweig.synthesis import incommuters
    from tests import incommuter_home_choice_fixture as home_choice

    ctx = _context(tmp_path, **{_SWITCH: enabled})
    if enabled:
        _write_table(ctx)
    gates, assignment = home_choice.gates_and_assignment()
    persons, trips = home_choice.donors()
    stages = {
        "hts": (None, persons, trips),
        "synthesis.population.enriched": pd.DataFrame({"person_id": [0], "household_id": [0]}),
        "braunschweig.synthesis.cordon_gates": {"gates": gates, "assignment": assignment},
        "braunschweig.data.census.pendler": pd.DataFrame([("03241", "03101", 2000)],
                                                         columns=["orig_ars", "dest_ars", "flow"]),
        "braunschweig.locations.work": home_choice.workplaces(), "braunschweig.data.cordon_pt_gates": None,
        "braunschweig.data.cordon_gemeinden": home_choice.gemeinden(),
        "braunschweig.data.inkar.household_income": None,
        "data.spatial.municipalities": gpd.GeoDataFrame(geometry=[home_choice.REGION], crs="EPSG:25832")}
    ctx.stage = lambda name: stages[name]
    ctx.config = lambda key: ctx.cfg[key]
    ctx.path = lambda: str(tmp_path)
    monkeypatch.setattr("braunschweig.data.cordon.network.verify_clip_signature", lambda *args: None)
    monkeypatch.setattr("braunschweig.data.external_workplaces._load_gemeinden",
                        lambda context: home_choice.gemeinden())
    monkeypatch.setattr("braunschweig.data.mikrozensus.reference.load_commute_mode_by_distance",
                        lambda path: {band: {"car": 1.0} for band in ("5-10", "10-20", "20-50", "50-100")})
    frames = incommuters.execute(ctx)
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))
    assert ("home_choice" in report) is ("home_choice" in frames) is enabled
    near = (home_choice.points(frames, 0) == home_choice.NEAR).all(axis=1).mean()
    if enabled:
        assert report["home_choice"] == frames["home_choice"] and near > 0.8
        assert report["home_choice"]["official"] + report["home_choice"]["fitted"] == 200
    else:
        assert near < 0.2
