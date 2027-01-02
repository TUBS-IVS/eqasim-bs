"""Free-flow gate-to-workplace times on the car network (braunschweig.data.cordon.network_times, ADR-0217)."""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.data.cordon import network_times as T

NETWORK = """<?xml version="1.0" encoding="UTF-8"?>
<network>
 <nodes>
  <node id="a" x="0" y="0"/><node id="b" x="1000" y="0"/><node id="c" x="2000" y="0"/>
  <node id="d" x="1000" y="1000"/><node id="e" x="9000" y="9000"/>
 </nodes>
 <links>
  <link id="ab" from="a" to="b" length="1000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
  <link id="bc" from="b" to="c" length="1000" freespeed="20" capacity="1000" permlanes="1" modes="car"/>
  <link id="ad" from="a" to="d" length="1000" freespeed="25" capacity="1000" permlanes="1" modes="car"/>
  <link id="dc" from="d" to="c" length="1500" freespeed="25" capacity="1000" permlanes="1" modes="car"/>
  <link id="cb" from="c" to="b" length="1000" freespeed="20" capacity="1000" permlanes="1" modes="pt"/>
 </links>
</network>"""


def _graph(tmp_path, text=NETWORK):
    path = tmp_path / "network.xml"
    path.write_text(text, encoding="utf-8")
    node_xy, links = T.read_car_link_times(str(path))
    return node_xy, links, T.build_time_graph(len(node_xy), links)


def test_the_time_is_the_fastest_path_at_free_speed(tmp_path):
    # a -> c: over b 100 s + 50 s, over d 40 s + 60 s
    _, _, graph = _graph(tmp_path)
    assert T.times_from(graph, [0])[2] == 100.0


def test_a_link_into_a_crossing_takes_the_crossing_penalty_longer(tmp_path):
    # b (car from a, pt from c) and c (from b and d) have two incoming links, d has one; the pt link counts as in Java
    path = tmp_path / "network.xml"
    path.write_text(NETWORK, encoding="utf-8")
    _, links = T.read_car_link_times(str(path), crossing_penalty_s=4.2)
    times = links.set_index("link_id")["time_s"]
    assert times.to_dict() == pytest.approx({"ab": 104.2, "bc": 54.2, "ad": 40.0, "dc": 64.2})


@pytest.mark.parametrize("penalty", [-1.0, float("nan"), float("inf")])
def test_an_impossible_crossing_penalty_raises(tmp_path, penalty):
    with pytest.raises(ValueError, match="crossing_penalty_s"):
        T.read_car_link_times(str(tmp_path / "network.xml"), crossing_penalty_s=penalty)


def test_links_without_car_are_ignored_and_one_way_links_respected(tmp_path):
    _, links, graph = _graph(tmp_path)
    assert "cb" not in set(links["link_id"])
    assert np.isinf(T.times_from(graph, [2])[0])                 # no car link leaves c


def test_of_two_parallel_links_the_faster_one_counts(tmp_path):
    text = NETWORK.replace(
        '<link id="cb"',
        '<link id="ab_fast" from="a" to="b" length="1000" freespeed="50" capacity="1000" permlanes="1" '
        'modes="car,car_passenger"/>\n  <link id="cb"')
    _, _, graph = _graph(tmp_path, text)
    assert T.times_from(graph, [0])[1] == 20.0


def test_the_lookup_starts_at_the_gate_link_and_names_its_reasons(tmp_path):
    node_xy, links, _ = _graph(tmp_path)
    lookup = T.GateTimeLookup(node_xy, links, {"in": "ab", "dead": "dc"}, max_snap_distance_m=500.0)
    times, reasons = lookup.times_s(np.array(["in", "in", "dead"]),
                                    np.array([2000.0, 9000.0, 0.0]), np.array([0.0, 9000.0, 0.0]))
    # workplace at c: from b 50 s, from a 100 s; workplace at e: no car link near; workplace at a: nothing leads back
    assert times[0] == 50.0 and np.isnan(times[1]) and np.isnan(times[2])
    assert reasons.tolist() == [T.OK, T.SNAP_TOO_FAR, T.UNREACHABLE]


def test_with_a_known_inbound_direction_the_search_starts_at_the_end_of_the_gate_link(tmp_path):
    node_xy, links, _ = _graph(tmp_path)
    both = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0)
    inbound = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0,
                               start_rule={"in": T.ENTRY_END})
    at_d = (np.array(["in"]), np.array([1000.0]), np.array([1000.0]))
    assert both.times_s(*at_d)[0][0] == 40.0                     # from a over the link ad
    assert inbound.times_s(*at_d)[1][0] == T.UNREACHABLE         # from b, the end of the gate link, nothing leads to d


def test_a_workplace_beside_a_long_link_is_on_the_network(tmp_path):
    # Both nodes of the 3 km link are 1.5 km from the workplace, the link itself 300 m: it snaps to the link and
    # takes the time to the nearer end node (here both ends are equally near: the smaller time counts).
    text = """<network><nodes>
      <node id="g" x="-1000" y="0"/><node id="p" x="0" y="0"/><node id="q" x="3000" y="0"/>
     </nodes><links>
      <link id="gp" from="g" to="p" length="1000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
      <link id="pq" from="p" to="q" length="3000" freespeed="30" capacity="1000" permlanes="1" modes="car"/>
     </links></network>"""
    node_xy, links, _ = _graph(tmp_path, text)
    lookup = T.GateTimeLookup(node_xy, links, {"in": "gp"}, max_snap_distance_m=500.0,
                              start_rule={"in": T.ENTRY_END})
    details = lookup.evaluate(np.array(["in"]), np.array([1500.0]), np.array([300.0]))
    assert details["reason"].tolist() == [T.OK]
    assert details["snap_link_id"].tolist() == ["pq"]
    assert details["time_s"].tolist() == [0.0]                    # p is the end of the gate link


def test_a_car_link_with_zero_free_speed_raises_and_names_it(tmp_path):
    path = tmp_path / "network.xml"
    path.write_text(NETWORK.replace('id="bc" from="b" to="c" length="1000" freespeed="20"',
                                    'id="bc" from="b" to="c" length="1000" freespeed="0"'), encoding="utf-8")
    with pytest.raises(ValueError, match="bc"):
        T.read_car_link_times(str(path))


def test_the_outside_time_runs_from_the_home_to_the_gate_start(tmp_path):
    # Reverse search to b, the end of the entry link ab: a home at a takes ab (100 s); a home at d can only leave
    # over the one-way dc, and nothing leads from c back to b; a home at e is far from every car link.
    node_xy, links, _ = _graph(tmp_path)
    lookup = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0, start_rule={"in": T.ENTRY_END})
    outside = lookup.evaluate_outside(np.array(["in"] * 3), np.array([0.0, 1000.0, 9000.0]),
                                      np.array([0.0, 1000.0, 9000.0]))
    assert outside["reason"].tolist() == [T.OK, T.UNREACHABLE, T.SNAP_TOO_FAR]
    assert outside["time_s"].iloc[0] == 100.0 and outside["time_s"].iloc[1:].isna().all()
    assert outside["snap_link_id"].tolist() == ["ab", "ad", None]


def test_a_home_snaps_within_its_own_distance_and_reports_the_gap(tmp_path):
    # A home 800 m south of a: beyond the workplace snap distance, within the home snap distance. It snaps to ab
    # (nearer end a, 100 s to b) and reports the 800 m gap the network time does not cover.
    node_xy, links, _ = _graph(tmp_path)
    home = (np.array(["in"]), np.array([0.0]), np.array([-800.0]))
    near = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0, start_rule={"in": T.ENTRY_END})
    assert near.evaluate_outside(*home)["reason"].tolist() == [T.SNAP_TOO_FAR]
    far = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0, start_rule={"in": T.ENTRY_END},
                           max_home_snap_distance_m=5000.0)
    outside = far.evaluate_outside(*home)
    assert outside[["time_s", "reason", "snap_link_id", "gap_m"]].values.tolist() == [[100.0, T.OK, "ab", 800.0]]
    # the workplace keeps its own snap distance
    assert far.evaluate(*home)["reason"].tolist() == [T.SNAP_TOO_FAR]


def test_the_direct_time_runs_from_the_home_to_the_workplace_without_a_gate(tmp_path, monkeypatch):
    # a -> c takes 100 s over d, a -> d 40 s; no car link leaves c; e is far from every car link. The home 800 m south
    # of a and the workplace 300 m south of c report both gaps the network time does not cover; a workplace 800 m south
    # of c is beyond its own limit of 500 m, although within the 5000 m of the homes.
    node_xy, links, _ = _graph(tmp_path)
    lookup = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0, max_home_snap_distance_m=5000.0)
    sources = []
    search = T.times_from
    monkeypatch.setattr(T, "times_from", lambda graph, nodes: sources.append(list(nodes)) or search(graph, nodes))
    home = np.array([[0, 0], [0, 0], [2000, 0], [0, 0], [0, -800], [20000, 0], [0, 0]], dtype=float)
    work = np.array([[2000, 0], [1000, 1000], [0, 0], [9000, 9000], [2000, -300], [2000, 0], [2000, -800]], dtype=float)
    direct = lookup.evaluate_direct(home[:, 0], home[:, 1], work[:, 0], work[:, 1])
    assert list(direct.columns) == ["time_s", "reason", "home_gap_m", "work_gap_m"]
    assert direct["reason"].tolist() == [T.OK, T.OK, T.UNREACHABLE, T.SNAP_TOO_FAR, T.OK, T.SNAP_TOO_FAR,
                                         T.SNAP_TOO_FAR]
    np.testing.assert_array_equal(direct["time_s"], [100.0, 40.0, np.nan, np.nan, 100.0, np.nan, np.nan])
    assert direct.loc[4, ["home_gap_m", "work_gap_m"]].tolist() == [800.0, 300.0]
    # one search per start node (a, c), not per person: a full run has tens of thousands of persons
    assert sorted(sources) == [[0], [2]]


def test_a_tie_between_the_end_nodes_takes_the_smaller_direct_time(tmp_path):
    # Home in the middle of ab: 100 s from a, 50 s from b. Workplace in the middle of ad: 0 s to a, 40 s to d.
    node_xy, links, _ = _graph(tmp_path)
    lookup = T.GateTimeLookup(node_xy, links, {"in": "ab"}, max_snap_distance_m=500.0)
    direct = lookup.evaluate_direct(np.array([500.0, 0.0]), np.array([0.0, 0.0]),
                                    np.array([2000.0, 500.0]), np.array([0.0, 500.0]))
    assert direct["time_s"].tolist() == [50.0, 0.0]


def test_the_direct_time_is_that_over_a_gate_on_the_shortest_way_and_below_it_over_any_other(tmp_path):
    node_xy, links, _ = _graph(tmp_path)
    lookup = T.GateTimeLookup(node_xy, links, {"on_the_way": "ad", "off_it": "ab"}, max_snap_distance_m=500.0,
                              start_rule={"on_the_way": T.ENTRY_END, "off_it": T.ENTRY_END})
    gates, home, work = np.array(["on_the_way", "off_it"], dtype=object), np.zeros((2, 2)), np.array([[2000.0, 0.0]] * 2)
    over_gate = (lookup.evaluate_outside(gates, *home.T)["time_s"] + lookup.evaluate(gates, *work.T)["time_s"])
    assert over_gate.tolist() == [100.0, 150.0]
    assert lookup.evaluate_direct(*home.T, *work.T)["time_s"].tolist() == [100.0, 100.0]


def test_the_gap_speed_is_the_length_weighted_free_speed_of_snap_candidates_in_the_ring_or_the_region(tmp_path):
    # Region around ab and bc (midpoints 500/0 and 1500/0 inside), ad and dc outside; dc is a ramp (primary_link),
    # so no snap candidate on either side.
    # Ring: ad alone, 1000 m at 25 m/s = 90 km/h. Region: (1000 x 10 + 1000 x 20) / 2000 = 15 m/s = 54 km/h.
    from shapely.geometry import box  # noqa: PLC0415
    node_xy, links, _ = _graph(tmp_path, _with_highway(NETWORK, {"dc": "primary_link"}))
    region = box(-100.0, -100.0, 2100.0, 100.0)
    ring = T.free_speed_kmh(node_xy, links, region, inside=False)
    assert ring["speed_kmh"] == pytest.approx(90.0) and (ring["n_links"], ring["length_km"]) == (1, 1.0)
    inside = T.free_speed_kmh(node_xy, links, region, inside=True)
    assert inside["speed_kmh"] == pytest.approx(54.0) and (inside["n_links"], inside["length_km"]) == (2, 2.0)
    with pytest.raises(ValueError, match="outside the region"):
        T.free_speed_kmh(node_xy, links, box(-1e5, -1e5, 1e5, 1e5), inside=False)
    with pytest.raises(ValueError, match="inside the region"):
        T.free_speed_kmh(node_xy, links, box(1e5, 1e5, 1e5 + 1.0, 1e5 + 1.0), inside=True)


def _with_highway(text, classes):
    """Give each named link an ``osm:way:highway`` attribute, as pt2matsim writes it."""
    for link_id, highway in classes.items():
        head, rest = text.split(f'<link id="{link_id}"', 1)
        tag, tail = rest.split("/>", 1)
        text = (f'{head}<link id="{link_id}"{tag}><attributes><attribute name="osm:way:highway" '
                f'class="java.lang.String">{highway}</attribute></attributes></link>{tail}')
    return text


def test_motorway_trunk_and_ramp_links_are_no_snap_candidates_but_stay_in_the_graph(tmp_path):
    # The workplace lies 100 m from bc (motorway) and 283 m from dc (primary_link), 510 m from ab (no attribute):
    # eqasim's facility placement would attach it to ab, so the snap does too; dc still carries a -> d -> c.
    node_xy, links, _ = _graph(tmp_path, _with_highway(NETWORK, {"bc": "motorway", "dc": "primary_link",
                                                                  "ad": "residential"}))
    assert links.set_index("link_id")["highway"].to_dict() == {
        "ab": None, "bc": "motorway", "ad": "residential", "dc": "primary_link"}
    lookup = T.GateTimeLookup(node_xy, links, {"in": "ad"}, max_snap_distance_m=600.0)
    details = lookup.evaluate(np.array(["in"]), np.array([1500.0]), np.array([100.0]))
    assert details["snap_link_id"].tolist() == ["ab"] and details["time_s"].tolist() == [100.0]
    assert T.times_from(lookup.graph, [0])[2] == 100.0                # a -> d -> c over the ramp dc
    unfiltered = T.GateTimeLookup(node_xy, links, {"in": "ad"}, max_snap_distance_m=600.0,
                                  snap_excluded_highway_parts=())
    assert unfiltered.evaluate(np.array(["in"]), np.array([1500.0]), np.array([100.0]))["snap_link_id"].tolist() == [
        "bc"]


def test_a_gate_start_on_the_nearest_link_runs_under_both_ends(tmp_path):
    # The gate link "gone" is not on the network: the start moves to the nearest car link (ab, 10 m away) and the
    # rule becomes both ends even though the gate was resolved, because the nearest link may run the wrong way.
    node_xy, links, _ = _graph(tmp_path)
    lookup = T.GateTimeLookup(node_xy, links, {"in": "gone"}, max_snap_distance_m=500.0,
                              start_rule={"in": T.ENTRY_END}, gate_points={"in": (500.0, 10.0)})
    starts = lookup.resolve_start_links()
    assert starts.to_dict("records") == [{"gate_id": "in", "gate_link_id": "gone", "start_link_id": "ab",
                                          "start_rule": T.BOTH_ENDS, "remapped": True}]
    assert lookup.times_s(np.array(["in"]), np.array([1000.0]), np.array([1000.0]))[0].tolist() == [40.0]


def test_the_gate_selection_on_the_single_parse_equals_the_facility_stage_reader(tmp_path):
    # The extent holds only c: bc and dc cross into it; the gate on bc is fed by ab (linked). The selection must not
    # depend on which reader parsed the network.
    from shapely.geometry import box  # noqa: PLC0415
    from braunschweig.data.cordon import gate_facility_links as F  # noqa: PLC0415
    node_xy, links, _ = _graph(tmp_path)
    gates = gpd.GeoDataFrame({"gate_id": ["g"]}, geometry=[Point(1600.0, 0.0)], crs="EPSG:25832")
    extent = box(1500.0, -500.0, 2500.0, 500.0)
    expected = F.select_gate_facility_links(gates, F.read_car_links(str(tmp_path / "network.xml")), extent, 500.0, 300.0)
    actual = F.select_gate_facility_links(gates, T.selection_links(node_xy, links), extent, 500.0, 300.0)
    assert expected.loc[0, "status"] == "linked" and expected.loc[0, "facility_link_id"] == "ab"
    pd.testing.assert_frame_equal(actual, expected)


def test_a_gate_the_selection_cannot_resolve_runs_under_both_ends_and_is_flagged():
    gates = gpd.GeoDataFrame({"gate_id": ["g1", "g2", "g3"], "link_id": [11, 12, 13]},
                             geometry=[Point(0, 0)] * 3, crs="EPSG:25832")
    selection = pd.DataFrame({"gate_id": ["g1", "g2", "g3"],
                              "status": ["linked", "fallback", "fallback"],
                              "reason": [None, "no_feeding_link", "no_entry_link"],
                              "entry_link_id": ["e1", "e2", None]})
    gate_links, start_rule = T.gate_start_rules(gates, selection)
    # resolved: the entry link of the selection, searched from its end; unresolved: the gate's own link, both ends
    assert gate_links == {"g1": "e1", "g2": "12", "g3": "13"}
    assert start_rule == {"g1": T.ENTRY_END, "g2": T.BOTH_ENDS, "g3": T.BOTH_ENDS}
