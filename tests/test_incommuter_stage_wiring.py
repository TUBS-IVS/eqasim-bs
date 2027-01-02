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
            # The homes drawn from the workplace need that branch.
            if key in ("cordon_incommuter_real_origin", _SWITCH):
                return False
            return default

        def stage(self, *a, **k):
            pass

    inc.configure(_Ctx())
    assert "cordon_incommuter_mode_reference_by_bundesland" in seen
    assert seen["cordon_incommuter_mode_reference_by_bundesland"] is True


# -- home and entry gate of external employees drawn from the workplace (ADR-0261) -------------------------------------

_SWITCH = "braunschweig.incommuters.home_by_workplace_distance_enabled"
_TABLE = "braunschweig.incommuters.origin_weights_path"
_SLOPE = "braunschweig.incommuters.home_gate_work_slope_per_km"
_LIMIT = "braunschweig.incommuters.home_rule_only_max_share"


def _context(tmp_path, **config):
    """A configured stage context: one-argument reads of declared keys only, as synpp enforces in ``execute``."""
    from braunschweig.synthesis import incommuters
    from tests.test_incommuter_donor_consistency import ConfigContext

    ctx = ConfigContext({
        "cordon_enabled": True, "random_seed": 1234, "data_path": str(tmp_path), "sampling_rate": 0.1,
        "braunschweig.political_prefix": ["03101", "03102", "03103"], "cordon_incommuter_mode_balance": False,
        "cordon_incommuter_mode_reference_by_bundesland": False, incommuters._pt_connections.KEY_ENABLED: False,
        incommuters._incommuter_classes.KEY_ENABLED: False,
        incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_STRAIGHT_LINE,
        "cordon_gate_choice": "straight_line",  # the gate by travel time has its own tests (test_gate_choice_wiring.py)
        **config})
    incommuters.configure(ctx)
    return ctx


def _write_table(ctx, text=None):
    from tests import incommuter_home_choice_fixture as home_choice

    path = Path(ctx.cfg["data_path"]) / ctx.cfg[_TABLE]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(home_choice.TABLE_TEXT if text is None else text, encoding="utf-8")


def test_the_home_choice_is_declared_and_its_own_keys_only_with_the_switch(tmp_path):
    from braunschweig.synthesis import cordon_gates, incommuters
    from tests.test_incommuter_donor_consistency import ConfigContext

    off = _context(tmp_path, **{_SWITCH: False})
    assert not {_TABLE, _SLOPE, _LIMIT, "cordon_gravity_beta", "cordon_gravity_capacity_exponent"} & set(off.cfg)
    on = _context(tmp_path)
    assert on.cfg[_SWITCH] is True      # a new feature is on by default
    assert on.cfg[_LIMIT] == 0.25
    assert on.cfg[_TABLE] == "braunschweig/pendler/incommuter_origin_weights_2024.csv"
    assert on.cfg[_SLOPE] == incommuters.DEFAULT_HOME_GATE_WORK_SLOPE_PER_KM == -0.34
    # the slope of the Kreis gates belongs to the gate stage alone; the capacity exponent is shared, with its default
    assert "cordon_gravity_beta" not in on.cfg
    gates = ConfigContext({"cordon_enabled": True, "braunschweig.political_prefix": ["03101"]})
    cordon_gates.configure(gates)
    assert on.cfg["cordon_gravity_capacity_exponent"] == gates.cfg["cordon_gravity_capacity_exponent"]


@pytest.mark.parametrize("bad", [0.0, 0.34, float("nan"), float("-inf"), "steep", None, True])
def test_the_slope_of_the_way_over_the_gate_must_be_finite_and_negative(tmp_path, bad):
    from braunschweig.synthesis.incommuters import validate_home_gate_work_slope_per_km

    assert validate_home_gate_work_slope_per_km("-0.2") == -0.2
    with pytest.raises(ValueError, match=_SLOPE):
        validate_home_gate_work_slope_per_km(bad)
    with pytest.raises(ValueError, match=_SLOPE):
        _context(tmp_path, **{_SWITCH: True, _SLOPE: bad})


@pytest.mark.parametrize("bad", [0.0, -0.1, 1.01, float("nan"), "many", None, True])
def test_the_rule_only_limit_must_be_a_share_above_zero(tmp_path, bad):
    from braunschweig.synthesis.incommuters import validate_home_rule_only_max_share

    assert validate_home_rule_only_max_share(1) == 1.0
    with pytest.raises(ValueError, match=_LIMIT):
        validate_home_rule_only_max_share(bad)
    with pytest.raises(ValueError, match=_LIMIT):
        _context(tmp_path, **{_SWITCH: True, _LIMIT: bad})


@pytest.mark.parametrize("switch", [{_SWITCH: True}, {}])
def test_switch_requires_real_homes(tmp_path, switch):
    # Also with the switch left at its default: a configuration cannot tell a default from a choice, so one without real
    # homes has to say false.
    with pytest.raises(ValueError) as error:
        _context(tmp_path, **{"cordon_incommuter_real_origin": False, **switch})
    assert _SWITCH in str(error.value) and "cordon_incommuter_real_origin" in str(error.value)


def test_the_production_configuration_switches_the_home_choice_on():
    import yaml

    config = yaml.safe_load((REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"]
    assert config[_SWITCH] is True and config.get("cordon_incommuter_real_origin", True) is True
    from braunschweig.synthesis.incommuters import DEFAULT_HOME_GATE_WORK_SLOPE_PER_KM
    assert config[_SLOPE] == DEFAULT_HOME_GATE_WORK_SLOPE_PER_KM
    assert config[_LIMIT] == 0.25


@pytest.mark.parametrize("name", ["config_popsim_mid_braunschweig.yml", "config_popsim_open_braunschweig.yml"])
def test_the_fixture_configurations_with_another_ring_switch_the_home_choice_off(name):
    import yaml

    config = yaml.safe_load((REPO / "configs" / "fixtures" / name).read_text(encoding="utf-8"))["config"]
    assert config["cordon_enabled"] is True and config["cordon_network_source_buffer_m"] != 45000
    assert config[_SWITCH] is False


def test_the_walking_values_of_the_connection_check_enter_the_cache_token(tmp_path, monkeypatch):
    from braunschweig import synpp_tokens
    from braunschweig.synthesis import incommuters

    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "archive")
    check = "braunschweig.incommuters.pt_connection_check.enabled"
    token = incommuters.validate(_context(tmp_path, **{_SWITCH: False, check: True, "processes": 1}))
    assert token["walking"] == {"speed_m_s": 1.25, "detour_factor": 1.3}
    assert "walking" not in incommuters.validate(_context(tmp_path, **{_SWITCH: False, check: False}))


def test_the_crossing_penalty_of_the_gate_times_enters_the_cache_token(tmp_path, monkeypatch):
    from braunschweig import synpp_tokens
    from braunschweig.synthesis import incommuters

    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "archive")
    network = {incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_NETWORK}
    assert incommuters.validate(_context(tmp_path, **{_SWITCH: False, **network}))["crossing_penalty_s"] == 4.2
    assert "crossing_penalty_s" not in incommuters.validate(_context(tmp_path, **{_SWITCH: False}))


@pytest.mark.parametrize("roads", [{"road_network_builder": "pt2matsim"},
                                   {"road_network_builder": "sumo", "sumo_network_params": "native"}])
def test_a_run_of_the_synthesis_alone_does_not_lose_the_delay_at_junctions(tmp_path, roads):
    from braunschweig.synthesis import incommuters

    network = {_SWITCH: False, incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_NETWORK, **roads}
    _context(tmp_path, **network)  # no file: the 4.2 s of the jar
    with pytest.raises(ValueError, match="crossing_penalty_s above 0"):
        _context(tmp_path, model_parameters_path="configs/model_parameters.yml", **network)


def test_weight_table_enters_the_cache_token(tmp_path, monkeypatch):
    from braunschweig import synpp_tokens
    from braunschweig.synthesis import incommuters
    from tests import incommuter_home_choice_fixture as home_choice

    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "archive")
    # off: the table may be absent and leaves no trace in the token
    assert "incommuter_origin_weights" not in incommuters.validate(
        _context(tmp_path, **{_SWITCH: False}))["files"]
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


def _execute(tmp_path, monkeypatch, *, enabled, network=None, places=None, flows=(("03241", "03101", 2000),), gate_times=None,
             **config):
    """``execute`` of the stage on the home choice fixture, its other inputs stubbed; ``network``: the text of the car
    network (gate time model ``network_free_flow``), else the rule of thumb; ``places``: the frame of the places stage;
    ``gate_times``: the result of the gate time stage."""
    import geopandas as gpd
    from braunschweig.data import external_workplaces
    from braunschweig.synthesis import incommuters
    from tests import incommuter_home_choice_fixture as home_choice

    if network is not None:
        # No entry link selection: every gate starts on both ends of its own link.
        config = {incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_NETWORK,
                  incommuters.KEY_GATE_FACILITY_LINKS_ENABLED: False, **config}
        (tmp_path / "network.xml").write_text(network, encoding="utf-8")
    ctx = _context(tmp_path, **{_SWITCH: enabled, **config})
    if enabled:
        _write_table(ctx)
    gates, assignment = home_choice.gates_and_assignment()
    gates["link_id"] = gates["gate_id"]
    persons, trips = home_choice.donors()
    stages = {
        "hts": (None, persons, trips),
        "synthesis.population.enriched": pd.DataFrame({"person_id": [0], "household_id": [0]}),
        "braunschweig.synthesis.cordon_gates": {"gates": gates, "assignment": assignment},
        "braunschweig.data.census.pendler": pd.DataFrame(flows, columns=["orig_ars", "dest_ars", "flow"]),
        "braunschweig.locations.work": home_choice.workplaces(), "braunschweig.data.cordon_pt_gates": None,
        "braunschweig.data.cordon_gemeinden": home_choice.gemeinden(),
        "braunschweig.data.inkar.household_income": None,
        "matsim.scenario.supply.processed": {"network_path": "network.xml"},
        "data.spatial.municipalities": gpd.GeoDataFrame(geometry=[home_choice.REGION], crs="EPSG:25832"),
        "braunschweig.data.cordon_gate_times": gate_times}
    if places is not None:
        stages[incommuters.WORKPLACE_PLACES_STAGE] = places
    ctx.stage = lambda name: stages[name]
    ctx.config = lambda key: ctx.cfg[key]
    ctx.path = lambda *_stage: str(tmp_path)
    monkeypatch.setattr("braunschweig.data.cordon.network.verify_clip_signature", lambda *args: None)
    # On the module itself: synpp loads a stage module without binding it to its package, so the dotted name does not
    # resolve once another test of this process has built the stage graph.
    monkeypatch.setattr(external_workplaces, "_load_gemeinden", lambda context: home_choice.gemeinden())
    monkeypatch.setattr("braunschweig.data.mikrozensus.reference.load_commute_mode_by_distance",
                        lambda path: {band: {"car": 1.0} for band in ("5-10", "10-20", "20-50", "50-100")})
    return incommuters.execute(ctx)


@pytest.mark.parametrize("config,expected", [
    ({}, -0.34), ({_SLOPE: -0.2}, -0.2), ({"cordon_gravity_beta": -0.9}, -0.34)])
def test_only_the_own_slope_key_reaches_the_gate_draw_and_the_limit_the_home_draw(tmp_path, monkeypatch, config, expected):
    from braunschweig.synthesis import incommuters

    slopes, limits = [], []
    draw_gates, draw_homes = incommuters._home_choice.draw_gates, incommuters._home_choice.draw_homes

    def spy(home_x, home_y, work_x, work_y, gates, beta, capacity_exponent, rng):
        slopes.append(beta)
        return draw_gates(home_x, home_y, work_x, work_y, gates, beta, capacity_exponent, rng)

    def spy_homes(*args, **kwargs):
        limits.append(kwargs["max_rule_only_share"])
        return draw_homes(*args, **kwargs)

    monkeypatch.setattr(incommuters._home_choice, "draw_gates", spy)
    monkeypatch.setattr(incommuters._home_choice, "draw_homes", spy_homes)
    _execute(tmp_path, monkeypatch, enabled=True, **{_LIMIT: 0.4}, **config)
    assert slopes == [expected] and limits == [0.4]


@pytest.mark.parametrize("enabled", [True, False])
def test_the_stage_draws_the_homes_and_reports_them_only_with_the_switch(tmp_path, monkeypatch, enabled):
    from braunschweig.synthesis import incommuters
    from tests import incommuter_home_choice_fixture as home_choice

    frames = _execute(tmp_path, monkeypatch, enabled=enabled)
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))
    assert ("home_choice" in report) is ("home_choice" in frames) is enabled
    near = (home_choice.points(frames, 0) == home_choice.NEAR).all(axis=1).mean()
    if enabled:
        assert report["home_choice"] == frames["home_choice"] and near > 0.8
        assert report["home_choice"]["official"] + report["home_choice"]["fitted"] == 200
    else:
        assert near < 0.2


# -- departure by the direct way home -> workplace (ADR-0262) ---------------------------------------------------------

_DIRECT = "braunschweig.incommuters.direct_home_work_time_enabled"

# The homes OUTER and NEAR, the workplace w_03101 and both gates of the fixture, each on a 10 m link of its own name.
# OUTER -> NEAR 1000 s, NEAR -> workplace 800 s; over g_direct 100 s + 1000 s, over g_detour 4000 s + 4000 s.
_DIRECT_NETWORK = """<network><nodes>
 <node id="outer" x="606000" y="5851000"/><node id="near" x="606000" y="5821000"/><node id="work" x="606000" y="5805000"/>
 <node id="gate_in" x="606000" y="5817010"/><node id="gate" x="606000" y="5817000"/>
 <node id="detour_in" x="650000" y="5830010"/><node id="detour" x="650000" y="5830000"/>
</nodes><links>
 <link id="on" from="outer" to="near" length="30000" freespeed="30" capacity="1000" permlanes="1" modes="car"/>
 <link id="nw" from="near" to="work" length="16000" freespeed="20" capacity="1000" permlanes="1" modes="car"/>
 <link id="ng" from="near" to="gate_in" length="4000" freespeed="40" capacity="1000" permlanes="1" modes="car"/>
 <link id="nd" from="near" to="detour_in" length="80000" freespeed="20" capacity="1000" permlanes="1" modes="car"/>
 <link id="g_direct" from="gate_in" to="gate" length="10" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
 <link id="g_detour" from="detour_in" to="detour" length="10" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
 <link id="gw" from="gate" to="work" length="12000" freespeed="12" capacity="1000" permlanes="1" modes="car"/>
 <link id="dw" from="detour" to="work" length="80000" freespeed="20" capacity="1000" permlanes="1" modes="car"/>
</links></network>"""


def test_the_direct_way_is_declared_on_and_only_where_it_acts(tmp_path):
    import yaml
    from braunschweig.synthesis import incommuters

    network = {incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_NETWORK}
    assert _context(tmp_path, **network).cfg[_DIRECT] is True      # a new feature is on by default
    # independent of the draw of the homes from the workplace
    assert _context(tmp_path, **network, **{_SWITCH: False}).cfg[_DIRECT] is True
    # Without network times or without real homes it changes nothing, so it must not change the cache identity either.
    assert _DIRECT not in _context(tmp_path).cfg
    assert _DIRECT not in _context(tmp_path, **network, **{_SWITCH: False, "cordon_incommuter_real_origin": False}).cfg
    config = yaml.safe_load((REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"]
    assert config[_DIRECT] is True


@pytest.mark.parametrize("home_choice_on", [True, False])
def test_the_stage_times_the_drivers_on_the_direct_way_and_reports_the_share(tmp_path, monkeypatch, home_choice_on):
    from braunschweig.synthesis import incommuters
    from tests import incommuter_home_choice_fixture as home_choice

    def run(**config):
        frames = _execute(tmp_path, monkeypatch, enabled=home_choice_on, network=_DIRECT_NETWORK, **config)
        first = frames["trips"][frames["trips"]["trip_index"] == 0]
        report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))["gate_time"]
        pairs = pd.read_csv(tmp_path / incommuters.GATE_TIMES_FILE)
        travel_s = (first["arrival_time"] - first["departure_time"]).to_numpy()
        return travel_s, (home_choice.points(frames, 0) == home_choice.OUTER).all(axis=1), report, pairs

    travel_s, outer, report, pairs = run()
    # the default surcharge of the 08:00 arrival; 1000 s more from OUTER; two links lead into the node of the workplace
    assert travel_s == pytest.approx(1.197 * (800.0 + 4.2 + 1000.0 * outer))
    assert report["crossing_penalty_s"] == 4.2
    assert (report["direct"]["n_direct_way"], report["direct"]["n_driving"]) == (200, 200)
    assert list(pairs.columns) == incommuters.GATE_TIMES_COLUMNS + [
        "direct_time_s", "direct_reason", "direct_home_gap_m", "direct_work_gap_m"]
    travel_s, outer, report, pairs = run(**{_DIRECT: False})
    assert (travel_s > 1.197 * (1050.0 + 1000.0 * outer)).all()
    assert "direct" not in report and list(pairs.columns) == incommuters.GATE_TIMES_COLUMNS


def test_a_sample_without_in_commuters_writes_the_direct_columns_and_a_zero_count(tmp_path, monkeypatch):
    from braunschweig.synthesis import incommuters

    _execute(tmp_path, monkeypatch, enabled=True, network=_DIRECT_NETWORK, sampling_rate=1e-7)
    pairs = pd.read_csv(tmp_path / incommuters.GATE_TIMES_FILE)
    assert len(pairs) == 0 and list(pairs.columns) == incommuters.GATE_TIMES_COLUMNS + incommuters.DIRECT_TIME_COLUMNS
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))["gate_time"]
    assert report["direct"]["n_driving"] == 0 and report["direct"]["fallback_share"] is None
    assert report["direct"]["n_timed_both_ways"] == 0 and report["direct"]["mean_direct_minutes"] is None


def test_the_direct_way_changes_nothing_with_the_rule_of_thumb(tmp_path, monkeypatch):
    runs = [_execute(tmp_path, monkeypatch, enabled=True, **{_DIRECT: enabled}) for enabled in (True, False)]
    pd.testing.assert_frame_equal(runs[0]["trips"], runs[1]["trips"], check_exact=True)
    assert "gate_times" not in runs[0]
