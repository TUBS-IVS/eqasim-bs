"""The gate by travel time in the two stages that place persons from beyond the ring (#829, ADR-0322)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from braunschweig.data.cordon import gate_times as T
from braunschweig.synthesis import incommuters
from braunschweig.synthesis.portal_trips import stage as portal
from tests import incommuter_home_choice_fixture as home_choice
from tests import test_portal_trips_stage as portal_fixture

REPO = Path(__file__).resolve().parents[1]
STAGE = "braunschweig.data.cordon_gate_times"


def _gate_times(seconds: dict, places, max_snap_distance_m=5_000.0):
    """Times that depend on the gate only: ``seconds`` per gate id, the same to and from every place."""
    values = np.repeat(np.array(list(seconds.values()), dtype=float)[:, None], len(places), axis=1)
    return T.GateTimes(list(seconds), np.ones(len(seconds)), np.array(places, dtype=float), values, values,
                       max_snap_distance_m)


MUNICH = (693_000.0, 5_336_000.0)


def _in_commuters(tmp_path, **options):
    return home_choice.frames(origin_weights=home_choice.weights(tmp_path), home_random_seed=1, **options)


def test_only_in_commuters_from_beyond_the_ring_take_the_fastest_gate(tmp_path):
    times = _gate_times({"g_direct": 9_000.0, "g_detour": 100.0}, [MUNICH, *home_choice.WORK.values()])
    before, after = _in_commuters(tmp_path), _in_commuters(tmp_path, national_gate_times=times, far_home_seed=1)
    far = (before["validation"]["ars5"] == "09162").to_numpy()
    assert far.any() and (~far).any()
    assert set(before["validation"]["gate_id"][far]) == {"g_direct", "g_detour"}
    assert set(after["validation"]["gate_id"][far]) == {"g_detour"}
    assert after["validation"]["gate_id"][~far].tolist() == before["validation"]["gate_id"][~far].tolist()
    assert after["gate_choice"] == {**T.empty_counts(), "travel_time": int(far.sum())}
    assert "gate_choice" not in before
    # the home of a driver from beyond the ring is the gate
    drivers = far & (after["validation"]["mode"] == "car").to_numpy()
    assert (home_choice.points(after, 0)[drivers] == home_choice.GATES["g_detour"]).all()


def test_an_in_commuter_without_a_time_keeps_the_gate_of_the_kreis(tmp_path):
    times = _gate_times({"g_direct": 9_000.0, "g_detour": 100.0}, list(home_choice.WORK.values()))   # no road near Munich
    before = _in_commuters(tmp_path)
    after = _in_commuters(tmp_path, national_gate_times=times, far_home_seed=1, gate_time_choice_max_fallback_share=1.0)
    assert after["validation"]["gate_id"].tolist() == before["validation"]["gate_id"].tolist()
    assert after["gate_choice"]["fallback_snap_too_far"] == int((before["validation"]["ars5"] == "09162").sum())


def test_commuters_whose_kreis_has_no_gemeinde_stop_the_stage(tmp_path):
    # A Kreis key that matches no Gemeinde would switch the choice off for everybody without a word.
    places = home_choice.gemeinden()
    options = dict(gemeinden=places[places["ars5"] != "09162"], far_home_seed=1, flows=(("09162", "03102", 4000),),
                   national_gate_times=_gate_times({"g_direct": 9_000.0, "g_detour": 100.0}, [MUNICH, *home_choice.WORK.values()]))
    with pytest.raises(RuntimeError, match=T.KEY_MAX_FALLBACK_SHARE):
        home_choice.frames(**options)
    counts = home_choice.frames(**options, gate_time_choice_max_fallback_share=1.0)["gate_choice"]
    assert counts["fallback_place_unknown"] > 100 and counts["travel_time"] == 0


def test_a_run_without_affected_persons_still_reports_the_choice(tmp_path):
    times = _gate_times({"g_direct": 9_000.0, "g_detour": 100.0}, [MUNICH])
    nobody = _in_commuters(tmp_path, sampling_rate=1e-6, national_gate_times=times, far_home_seed=1)
    assert len(nobody["persons"]) == 0 and nobody["gate_choice"] == T.empty_counts()
    assert "gate_choice" not in _in_commuters(tmp_path, sampling_rate=1e-6)
    fixture = portal_fixture._fixture()
    fixture["trips"] = fixture["trips"].assign(euclidean_distance=1_000.0)[lambda trips: trips["person_id"] == 2]
    report = portal.build_portal_trips(**fixture, gate_times=times)["report"]
    assert report["n_persons_with_stay"] == 0 and report["road_gate_choice"] == T.empty_counts()


@pytest.mark.parametrize("choice", [T.STRAIGHT_LINE, T.TRAVEL_TIME])
def test_the_commuter_stage_passes_the_gate_times_on(tmp_path, monkeypatch, choice):
    from tests.test_incommuter_stage_wiring import _execute

    times = _gate_times({"g_direct": 9_000.0, "g_detour": 100.0}, [MUNICH, *home_choice.WORK.values()])
    frames = _execute(tmp_path, monkeypatch, enabled=True, flows=(("03241", "03101", 1000), ("09162", "03101", 1000)),
                      gate_times=times, **{T.KEY_GATE_CHOICE: choice})
    far = (frames["validation"]["ars5"] == "09162").to_numpy()
    timed = choice == T.TRAVEL_TIME
    assert far.any() and (set(frames["validation"]["gate_id"][far]) == {"g_detour"}) is timed
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))
    assert report.get("gate_choice", {}).get("travel_time") == (int(far.sum()) if timed else None)


def test_trips_beyond_the_ring_take_the_fastest_gate_instead_of_the_smallest_detour():
    places = [(25_000.0, 25_000.0), (200_000.0, 25_000.0), (-100_000.0, 25_000.0)]
    straight = portal.build_portal_trips(**portal_fixture._fixture())
    assert straight["anchors"]["gate_id"].tolist() == ["gate_e", "hbf"] and "road_gate_choice" not in straight["report"]
    timed = portal.build_portal_trips(**portal_fixture._fixture(),
                                      gate_times=_gate_times({"gate_e": 900.0, "gate_w": 100.0}, places))
    # the road stay changes, the rail stay keeps its stop
    assert timed["anchors"]["gate_id"].tolist() == ["gate_w", "hbf"]
    assert timed["report"]["road_gate_choice"] == {**T.empty_counts(), "travel_time": 1}
    unknown = portal.build_portal_trips(**portal_fixture._fixture(),
                                        gate_times=_gate_times({"gate_e": 900.0, "gate_w": 100.0}, places[:1]))
    assert unknown["anchors"]["gate_id"].tolist() == ["gate_e", "hbf"]
    assert unknown["report"]["road_gate_choice"]["fallback_snap_too_far"] == 1


class _Context:
    def __init__(self, **values):
        self.values, self.stages = {"cordon_enabled": True, "cordon_incommuter_real_origin": True, **values}, []

    def config(self, key, default=None, **_options):
        return self.values.get(key, default)

    def stage(self, name, **_options):
        self.stages.append(name)


@pytest.mark.parametrize("module", [incommuters, portal])
def test_the_nationwide_network_is_requested_only_for_the_choice_by_travel_time(module):
    default, off = _Context(), _Context(**{T.KEY_GATE_CHOICE: T.STRAIGHT_LINE})
    module.configure(default)
    module.configure(off)
    assert STAGE in default.stages and STAGE not in off.stages
    with pytest.raises(ValueError, match=T.KEY_GATE_CHOICE):
        module.configure(_Context(**{T.KEY_GATE_CHOICE: "fastest"}))
    with pytest.raises(ValueError, match=T.KEY_MAX_FALLBACK_SHARE):
        module.configure(_Context(**{T.KEY_MAX_FALLBACK_SHARE: 1.5}))


def test_production_uses_the_travel_time_and_the_fixtures_without_the_freight_network_do_not():
    base = yaml.safe_load((REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"]
    assert base[T.KEY_GATE_CHOICE] == T.DEFAULT_GATE_CHOICE == T.TRAVEL_TIME
    assert base[T.KEY_MAX_FALLBACK_SHARE] == T.DEFAULT_MAX_FALLBACK_SHARE
    assert base[T.KEY_MAX_SNAP_DISTANCE] == T.DEFAULT_MAX_SNAP_DISTANCE_M
    assert base[T.KEY_MAX_GATE_DISTANCE] == T.DEFAULT_MAX_GATE_DISTANCE_M
    for path in (REPO / "configs" / "fixtures").glob("*.yml"):
        config = yaml.safe_load(path.read_text(encoding="utf-8")).get("config", {})
        if config.get("cordon_enabled") and not config.get("freight_enabled", True):
            assert config[T.KEY_GATE_CHOICE] == T.STRAIGHT_LINE, path.name


def test_the_stage_reads_the_road_class_and_writes_its_report(tmp_path):
    import geopandas as gpd
    from shapely.geometry import Point, box

    from braunschweig.data import cordon_gate_times

    nodes = {"far": (-60_000, 5_000), "west": (-5_000, 5_000), "east": (5_000, 5_000)}
    text = "".join(f'<node id="{n}" x="{x}" y="{y}"/>' for n, (x, y) in nodes.items())
    links = "".join(
        f'<link id="{a}{b}" from="{a}" to="{b}" length="{abs(nodes[a][0] - nodes[b][0])}" freespeed="40" capacity="1500" '
        'permlanes="1" modes="car"><attributes><attribute name="type" class="java.lang.String">primary</attribute>'
        '</attributes></link>' for a, b in (("far", "west"), ("west", "far"), ("west", "east"), ("east", "west")))
    (tmp_path / "network.xml").write_text(
        f'<network><nodes>{text}</nodes><links capperiod="01:00:00">{links}</links></network>', encoding="utf-8")
    stages = {"braunschweig.data.freight.german_wide": {"network_path": str(tmp_path / "network.xml")},
              "braunschweig.synthesis.cordon_gates": {"gates": gpd.GeoDataFrame(
                  {"gate_id": ["g"], "capacity": [1500.0], "road_class": ["primary"]}, geometry=[Point(0, 5_000)],
                  crs="EPSG:25832")},
              "braunschweig.data.cordon_gemeinden": gpd.GeoDataFrame({"ars5": ["05111"], "ewz": [1.0]},
                                                                     geometry=[Point(-60_000, 5_000)], crs="EPSG:25832"),
              "data.spatial.municipalities": gpd.GeoDataFrame(geometry=[box(0, 0, 10_000, 10_000)], crs="EPSG:25832")}
    values = {T.KEY_MAX_SNAP_DISTANCE: 7_000}

    class _ExecuteContext:
        def config(self, key, default=None):
            return values.setdefault(key, default)

        def stage(self, name):
            return stages[name]

        def path(self):
            return str(tmp_path)

    context = _ExecuteContext()
    cordon_gate_times.configure(context)
    times = cordon_gate_times.execute(context)
    chosen = times.fastest_gates([(-60_000.0, 5_000.0)], [(5_000.0, 5_000.0)])
    # 65 km at the cap of 130 km/h, there and back
    assert chosen["gate_id"].tolist() == ["g"] and chosen["time_s"].iat[0] == pytest.approx(2 * 65 / 130 * 3600)
    report = pd.read_json(tmp_path / cordon_gate_times.REPORT_FILE, typ="series")
    assert report["links_capped"] == 4 and report["gate_distance_m"] == {"g": 0.0}
    assert report["parameters"]["max_snap_distance_m"] == times.max_snap_distance_m == 7_000.0
    values[T.KEY_MAX_GATE_DISTANCE] = -1
    with pytest.raises(ValueError, match=T.KEY_MAX_GATE_DISTANCE):
        cordon_gate_times.configure(context)
