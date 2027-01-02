"""Gates by car travel time on the nationwide network (#829, ADR-0322).

The region is the square 0..10 km. A motorway enters it from the west at y = 9 km, a slow primary road at y = 1 km. The
outside place lies at (-40 km, 5 km): both gates are equally far by the straight line from the place (5 km, 5 km)
inside, but the motorway is much faster.
"""
from __future__ import annotations

import gzip

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig.data.cordon import gate_times as T
from braunschweig.data.cordon import network_times

REGION = box(0, 0, 10_000, 10_000)
OUTSIDE, INSIDE = np.array([[-40_000.0, 5_000.0]]), np.array([[5_000.0, 5_000.0]])
NODES = {"out": (-40_000, 5_000), "mw_w1": (-39_000, 9_000), "mw_e1": (1_000, 9_000),
         "mw_w2": (-39_000, 9_030), "mw_e2": (1_000, 9_030), "pr_w": (-39_000, 1_000), "pr_e": (1_000, 1_000),
         "in": (5_000, 5_000), "in_far": (9_000, 5_000)}


def _network(motorway_kmh=130.0, primary_kmh=50.0):
    names = list(NODES)
    rows = []

    def road(a, b, kmh, kind, both=True):
        for s, t in ((a, b), (b, a)) if both else ((a, b),):
            length = float(np.hypot(*(np.subtract(NODES[t], NODES[s]))))
            rows.append((f"{s}>{t}", names.index(s), names.index(t), length, kmh / 3.6, 2000.0, kind))

    road("mw_w1", "mw_e1", motorway_kmh, "motorway", both=False)   # eastbound carriageway
    road("mw_e2", "mw_w2", motorway_kmh, "motorway", both=False)   # westbound carriageway, 30 m north of it
    road("pr_w", "pr_e", primary_kmh, "primary")
    for a, b in (("out", "mw_w1"), ("out", "mw_w2"), ("out", "pr_w"), ("in", "mw_e1"), ("in", "mw_e2"), ("in", "pr_e"),
                 ("in", "in_far")):
        road(a, b, 50.0, "primary")
    links = pd.DataFrame(rows, columns=["link_id", "from_pos", "to_pos", "length_m", "freespeed_m_s",
                                        "capacity_veh_per_h", "highway"])
    links["time_s"] = links.length_m / links.freespeed_m_s
    return np.array([NODES[n] for n in names], dtype=float), links


def _gates(**changes):
    frame = {"gate_id": ["g_east", "g_west", "g_primary"], "road_class": ["motorway", "motorway", "primary"],
             "capacity": [4000.0, 6000.0, 1500.0]}
    frame.update(changes)
    return gpd.GeoDataFrame(frame, geometry=[Point(0, 9_000), Point(0, 9_030), Point(0, 1_000)], crs="EPSG:25832")


def _times(network=None, gates=None, **options):
    node_xy, links = network or _network()
    return T.build_gate_times(node_xy, links, _gates() if gates is None else gates, OUTSIDE, REGION, **options)


def test_the_fastest_gate_wins_although_the_straight_lines_are_equal():
    chosen = _times().fastest_gates(OUTSIDE, INSIDE)
    assert chosen["gate_id"].tolist() == ["g_west"] and chosen["reason"].tolist() == ["ok"]
    slow_motorway = _times(_network(motorway_kmh=40.0)).fastest_gates(OUTSIDE, INSIDE)
    assert slow_motorway["gate_id"].tolist() == ["g_primary"]


def test_the_time_is_the_way_there_and_back_through_the_gate():
    node_xy, links = _network()
    ramp_out = np.hypot(1_000, 4_000) / (50 / 3.6), np.hypot(1_000, 4_030) / (50 / 3.6)
    ramp_in = np.hypot(4_000, 4_000) / (50 / 3.6), np.hypot(4_000, 4_030) / (50 / 3.6)
    expected = sum(ramp_out) + sum(ramp_in) + 2 * 40_000 / (130 / 3.6)
    assert _times((node_xy, links)).fastest_gates(OUTSIDE, INSIDE)["time_s"].iat[0] == pytest.approx(expected, abs=0.5)


def test_both_gates_of_a_motorway_get_the_same_time_and_the_larger_capacity_decides():
    times = _times()
    both = times.way_times(OUTSIDE, INSIDE)[0]
    assert both[times.gate_ids.index("g_east")] == pytest.approx(both[times.gate_ids.index("g_west")], abs=0.5)
    swapped = _times(gates=_gates(capacity=[6000.0, 4000.0, 1500.0])).fastest_gates(OUTSIDE, INSIDE)
    assert swapped["gate_id"].tolist() == ["g_east"]


def test_a_way_that_crosses_the_border_more_than_once_takes_the_last_gate_before_the_place_inside():
    # One road: it touches the region at a_outer, leaves it again and enters for good at z_inner. Every gate on it has the
    # same total time. From the last crossing on the way lies inside the region; capacity and name must not decide.
    nodes = np.array([[-40_000.0, 0.0], [5_000.0, 0.0]])
    to_outside, to_inside = [1_000.0, 2_800.0, 2_801.0], [2_000.0, 200.0, 199.0]
    way = np.array([to_outside, to_inside]).T
    times = T.GateTimes(["a_outer", "z_inner", "z_inner_west"], np.array([8_000.0, 4_000.0, 6_000.0]), nodes, way, way, 1_000.0)
    chosen = times.fastest_gates(nodes[:1], nodes[1:])
    assert chosen["gate_id"].tolist() == ["z_inner_west"]      # of the two carriageways the larger capacity decides
    assert chosen["time_s"].iat[0] == pytest.approx(6_000.0)


def test_the_speed_cap_lowers_fast_links_only():
    node_xy, links = _network(motorway_kmh=200.0)
    capped = T.build_gate_times(node_xy, links, _gates(), OUTSIDE, REGION, max_speed_kmh=130.0)
    assert capped.fastest_gates(OUTSIDE, INSIDE)["time_s"].iat[0] == pytest.approx(
        _times().fastest_gates(OUTSIDE, INSIDE)["time_s"].iat[0])
    assert capped.report["links_capped"] == 2


def test_a_gate_without_a_road_of_its_class_stops_the_build():
    with pytest.raises(ValueError, match="g_primary"):
        _times(gates=_gates(road_class=["motorway", "motorway", "trunk"]), max_gate_distance_m=100.0)


def test_a_point_far_from_every_road_is_reported_and_gets_no_gate():
    chosen = _times(max_snap_distance_m=2_000.0).fastest_gates(np.array([[-40_000.0, 5_000.0], [-90_000.0, 5_000.0]]),
                                                               np.repeat(INSIDE, 2, axis=0))
    assert chosen["reason"].tolist() == ["ok", "snap_too_far"]
    assert chosen["gate_id"].iat[1] is None and np.isnan(chosen["time_s"].iat[1])


def test_an_unconnected_place_is_unreachable():
    node_xy, links = _network()
    names = list(NODES)
    links = links[~links["from_pos"].isin([names.index("in")]) & ~links["to_pos"].isin([names.index("in")])]
    links = pd.concat([links, pd.DataFrame([dict(link_id=f"{a}>{b}", from_pos=names.index(a), to_pos=names.index(b),
                                                 length_m=4_000.0, freespeed_m_s=10.0, capacity_veh_per_h=1.0,
                                                 highway="primary", time_s=400.0)
                                            for a, b in (("in", "in_far"), ("in_far", "in"))])], ignore_index=True)
    chosen = T.build_gate_times(node_xy, links, _gates(), OUTSIDE, REGION).fastest_gates(OUTSIDE, INSIDE)
    assert chosen["reason"].tolist() == ["unreachable"] and chosen["gate_id"].iat[0] is None


def test_choose_counts_the_fallback_and_stops_above_the_limit():
    times = _times(max_snap_distance_m=2_000.0)
    outside = np.repeat(OUTSIDE, 200, axis=0)
    outside[:4] = (-90_000.0, 5_000.0)
    gate_ids, counts = T.choose(times, outside, np.repeat(INSIDE, 200, axis=0), lambda rows: ["g_primary"] * len(rows),
                                max_fallback_share=0.05, label="test")
    assert list(gate_ids[:5]) == ["g_primary"] * 4 + ["g_west"]
    assert counts == {**T.empty_counts(), "travel_time": 196, "fallback_snap_too_far": 4}
    outside[:20] = (-90_000.0, 5_000.0)
    with pytest.raises(RuntimeError, match="10.0%"):
        T.choose(times, outside, np.repeat(INSIDE, 200, axis=0), lambda rows: ["g_primary"] * len(rows),
                 max_fallback_share=0.05, label="test")


def test_a_person_without_a_known_place_counts_as_fallback_and_towards_the_limit():
    outside = np.repeat(OUTSIDE, 200, axis=0)
    outside[:6] = np.nan
    choose = dict(fallback=lambda rows: ["g_primary"] * len(rows), max_fallback_share=0.05, label="test")
    gate_ids, counts = T.choose(_times(), outside, np.repeat(INSIDE, 200, axis=0), **choose)
    assert list(gate_ids[5:7]) == ["g_primary", "g_west"]
    assert counts == {**T.empty_counts(), "travel_time": 194, "fallback_place_unknown": 6}
    with pytest.raises(RuntimeError, match="100.0%"):
        T.choose(_times(), np.full((200, 2), np.nan), np.repeat(INSIDE, 200, axis=0), **choose)
    with pytest.raises(ValueError, match="inside"):
        _times().fastest_gates(OUTSIDE, np.full((1, 2), np.nan))


def test_the_report_names_the_limits_it_was_built_with():
    parameters = _times(max_speed_kmh=130.0, max_snap_distance_m=7_000.0, max_gate_distance_m=300.0).report["parameters"]
    assert parameters == {"max_speed_kmh": 130.0, "max_snap_distance_m": 7_000.0, "max_gate_distance_m": 300.0,
                          "gate_link_spread_m": T.GATE_LINK_SPREAD_M, "tie_s": T.TIE_S}


def test_far_homes_follow_the_population_of_their_kreis():
    gemeinden = gpd.GeoDataFrame({"ars5": ["05111", "05111", "09162"], "ewz": [900.0, 100.0, 50.0]},
                                 geometry=[Point(0, 0).buffer(10), Point(100, 0).buffer(10), Point(900, 0).buffer(10)],
                                 crs="EPSG:25832")
    x, y, known = T.draw_homes_by_population(["05111"] * 1000 + ["09162", "99999"], gemeinden, np.random.default_rng(1))
    assert np.mean(x[:1000] < 50) == pytest.approx(0.9, abs=0.03)
    assert x[1000] == pytest.approx(900) and known.tolist() == [True] * 1001 + [False] and np.isnan(x[1001])


def test_the_reader_takes_the_road_class_from_the_named_attribute(tmp_path):
    path = tmp_path / "network.xml.gz"
    with gzip.open(path, "wt") as handle:
        handle.write('<network><nodes><node id="a" x="0" y="0"/><node id="b" x="100" y="0"/></nodes><links capperiod="01:00:00">'
                     '<link id="1" from="a" to="b" length="100" freespeed="10" capacity="1500" permlanes="1" modes="car">'
                     '<attributes><attribute name="type" class="java.lang.String">trunk</attribute></attributes></link>'
                     '</links></network>')
    _, links = network_times.read_car_link_times(str(path), highway_attribute="type")
    assert links["highway"].tolist() == ["trunk"]
    assert network_times.read_car_link_times(str(path))[1]["highway"].tolist() == [None]
