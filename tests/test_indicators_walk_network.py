"""US07 qualifier ``network``: walking distance to stops on a walk network (issue 834).

The distance computation runs on hand-made graphs (no pyrosm); the compute stage is run on the
synthetic archive of ``tests/indicators_archive.py`` with the OSM reader replaced by a hand-made
graph, so the stage's primary path (graph -> snap -> Dijkstra -> long table) is exercised end to end.
"""
from __future__ import annotations

import gzip
import json
import struct

import numpy as np
import pandas as pd
import pytest

from braunschweig.indicators import compute as compute_stage
from braunschweig.indicators import structure
from braunschweig.indicators import walk_network
from tests import indicators_archive
from tests.test_indicators import _Context, _value


def _stops(rows):
    """Stops in the shape of ``structure.stop_service``: (x, y, departures_per_day, rail)."""
    return pd.DataFrame(rows, columns=["x", "y", "departures_per_day", "rail"]).assign(
        stop_id=lambda frame: [f"S{index}" for index in range(len(frame))])


def _access(graph, homes, stops, max_snap_meters=50.0, straight=None):
    homes = np.asarray(homes, dtype=float)
    return walk_network.network_access(
        graph, homes[:, 0], homes[:, 1], stops, bus_distance_meters=500.0, rail_distance_meters=1000.0,
        min_departures_per_day=0, max_snap_meters=max_snap_meters, straight_line_access=straight)


def _river_graph():
    """Two parallel streets 100 m apart (y = 0 and y = 100) joined only by a bridge at x = 400.

    Nodes 0-4 on the south street at x = 0, 100, 200, 300, 400; nodes 5-9 on the north street at the
    same x; the bridge joins node 4 and node 9 (100 m).
    """
    xs = [0.0, 100.0, 200.0, 300.0, 400.0]
    node_xy = [(x, 0.0) for x in xs] + [(x, 100.0) for x in xs]
    edges = [(i, i + 1, 100.0) for i in range(4)] + [(i, i + 1, 100.0) for i in range(5, 9)] + [(4, 9, 100.0)]
    frm, to, length = zip(*edges)
    return walk_network.build_walk_graph(node_xy, frm, to, length)


def test_a_home_near_a_stop_in_a_straight_line_can_be_far_on_the_network():
    graph = _river_graph()
    # Home at node 0 (south street). Bus stop at node 5, 100 m north across the river: straight line
    # 100 m, network 0 -> 4 -> 9 -> 5 = 400 + 100 + 400 = 900 m > 500 m.
    stops = _stops([(0.0, 100.0, 10, False)])
    straight = structure.transit_access([0.0], [0.0], stops, bus_distance_meters=500.0, rail_distance_meters=1000.0,
                                        min_departures_per_day=0)
    access, stats = _access(graph, [(0.0, 0.0)], stops, straight=straight)
    assert list(straight) == [1] and list(access) == [0]
    assert stats["residents_with_straight_line_but_not_network_access"] == 1
    assert stats["stop_classes"]["bus_tram_other"]["residents_within"] == 0
    # The primary path: the home and the stop sit on nodes, nothing is snapped farther than the bound.
    assert stats["residents_snapped_farther_than_max"] == 0 and stats["resident_snap_meters"]["max"] == 0.0


def test_rail_counts_within_1_km_and_bus_within_500_m_on_the_network():
    graph = _river_graph()
    # Home at node 0. Stop at node 9 (network 400 + 100 = 500 m): a bus stop counts at exactly 500 m.
    assert list(_access(graph, [(0.0, 0.0)], _stops([(400.0, 100.0, 10, False)]))[0]) == [1]
    # Stop at node 8 (network 600 m): a bus stop does not count, a rail stop does (<= 1000 m).
    bus, bus_stats = _access(graph, [(0.0, 0.0)], _stops([(300.0, 100.0, 10, False)]))
    rail, rail_stats = _access(graph, [(0.0, 0.0)], _stops([(300.0, 100.0, 10, True)]))
    assert list(bus) == [0] and list(rail) == [1]
    assert bus_stats["stop_classes"]["rail"]["stops"] == 0
    assert rail_stats["stop_classes"]["rail"] == {
        "access_distance_meters": 1000.0, "stops": 1, "stops_out_of_reach_of_every_home": 0, "residents_within": 1,
        "stops_snapped_farther_than_max": 0,
        "stop_snap_meters": {"count": 1, "mean": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}}
    # A rail stop 5 km off (outside any walk of 1 km) is out of reach: counted, not searched, no snap statistic.
    _, far_stats = _access(graph, [(0.0, 0.0)], _stops([(300.0, 100.0, 10, True), (5000.0, 0.0, 10, True)]))
    assert far_stats["stop_classes"]["rail"]["stops_out_of_reach_of_every_home"] == 1
    assert far_stats["stop_classes"]["rail"]["stop_snap_meters"]["count"] == 1
    # Rail stop at node 5 (network 900 m) counts; at 1.1 km (home 200 m west of node 0, snap leg walked) not.
    assert list(_access(graph, [(0.0, 0.0)], _stops([(0.0, 100.0, 10, True)]))[0]) == [1]
    assert list(_access(graph, [(-200.0, 0.0)], _stops([(0.0, 100.0, 10, True)]), max_snap_meters=500.0)[0]) == [0]


def test_the_snap_legs_are_walked_and_far_snaps_are_counted():
    graph = _river_graph()
    # Home 60 m south of node 1, stop 30 m north of node 3 on the south street side: 60 + 200 + 30 = 290 m.
    stops = _stops([(300.0, 30.0, 10, False)])
    access, stats = _access(graph, [(100.0, -60.0)], stops, max_snap_meters=50.0)
    assert list(access) == [1]
    assert stats["resident_snap_meters"]["max"] == pytest.approx(60.0)
    assert stats["residents_snapped_farther_than_max"] == 1 and stats["residents_snapped_farther_than_max_share"] == 1.0
    assert stats["stop_classes"]["bus_tram_other"]["stop_snap_meters"]["max"] == pytest.approx(30.0)
    # The same home 260 m south of node 1: 260 + 200 + 30 = 490 m, still counted, never dropped.
    access, stats = _access(graph, [(100.0, -260.0), (100.0, 0.0)], stops, max_snap_meters=50.0)
    assert list(access) == [1, 1] and stats["residents"] == 2
    assert stats["residents_snapped_farther_than_max"] == 1 and stats["residents_snapped_farther_than_max_share"] == 0.5
    # Above the bound on the share of far snaps the input is wrong: the stage stops.
    with pytest.raises(ValueError, match="farther than 50 m"):
        walk_network.check_far_snap_share(stats, 0.4, "extract.osm.pbf")
    walk_network.check_far_snap_share(stats, 0.5, "extract.osm.pbf")


def test_a_home_on_another_component_is_counted_and_has_no_access():
    xy = [(0.0, 0.0), (100.0, 0.0), (5000.0, 0.0), (5100.0, 0.0), (5200.0, 0.0)]
    graph = walk_network.build_walk_graph(xy, [0, 2, 3], [1, 3, 4], [100.0, 100.0, 100.0])
    access, stats = _access(graph, [(0.0, 0.0), (5000.0, 0.0)], _stops([(5100.0, 0.0, 1, False)]))
    assert list(access) == [0, 1]
    assert stats["walk_components"] == 2 and stats["residents_off_largest_component"] == 1
    assert stats["residents_without_access"] == 1


def test_stops_below_the_minimum_departures_do_not_count():
    graph = _river_graph()
    stops = _stops([(100.0, 0.0, 3, False)])
    access, stats = walk_network.network_access(
        graph, [0.0], [0.0], stops, bus_distance_meters=500.0, rail_distance_meters=1000.0,
        min_departures_per_day=4, max_snap_meters=50.0)
    assert list(access) == [0] and stats["stop_classes"]["bus_tram_other"]["stops"] == 0


def test_network_access_without_straight_line_access_is_refused():
    graph = _river_graph()
    with pytest.raises(ValueError, match="cannot be shorter than the straight line"):
        _access(graph, [(0.0, 0.0)], _stops([(100.0, 0.0, 10, False)]), straight=[0])


def test_the_graph_keeps_the_shortest_parallel_edge_and_zero_length_edges():
    # Parallel edges 0-1 of 300 m and 100 m (one reversed), a self-loop, a zero-length edge 1-2.
    graph = walk_network.build_walk_graph([(0.0, 0.0), (100.0, 0.0), (100.0, 0.0)],
                                          [0, 1, 0, 1], [1, 0, 0, 2], [300.0, 100.0, 5.0, 0.0])
    assert list(zip(graph.edge_from, graph.edge_to, graph.edge_length_meters)) == [(0, 1, 100.0), (1, 2, 0.0)]
    distances = walk_network.distances_from_stops(graph, [0], [0.0], 1000.0)
    assert list(distances) == [0.0, 100.0, 100.0]
    # Beyond the limit: unreached.
    assert np.isinf(walk_network.distances_from_stops(graph, [0], [0.0], 50.0)[1])
    with pytest.raises(ValueError, match="outside node_xy"):
        walk_network.build_walk_graph([(0.0, 0.0)], [0], [1], [1.0])
    with pytest.raises(ValueError, match="non-negative"):
        walk_network.build_walk_graph([(0.0, 0.0), (1.0, 0.0)], [0], [1], [-1.0])


def _varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _field(number, value):
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def write_pbf_header(path, replication_timestamp=None):
    """A file holding only an OSM PBF header blob (raw, uncompressed), as the PBF format defines it."""
    block = _field(4, b"OsmSchema-V0.6") + _field(16, b"hand-made test")
    if replication_timestamp is not None:
        block += _field(32, replication_timestamp)
    blob = _field(1, block) + _field(2, len(block))
    header = _field(1, b"OSMHeader") + _field(3, len(blob))
    path.write_bytes(struct.pack(">I", len(header)) + header + blob)
    return path


def test_the_data_date_comes_from_the_pbf_header(tmp_path):
    assert walk_network.pbf_replication_timestamp(
        write_pbf_header(tmp_path / "a.osm.pbf", 1780863680)) == "2026-06-07T20:21:20Z"
    assert walk_network.pbf_replication_timestamp(write_pbf_header(tmp_path / "b.osm.pbf")) is None
    (tmp_path / "c.osm.pbf").write_bytes(struct.pack(">I", 2) + _field(1, b""))
    with pytest.raises(ValueError, match="OSMHeader"):
        walk_network.pbf_replication_timestamp(tmp_path / "c.osm.pbf")


def _run_stage(tmp_path, **overrides):
    tmp_path.mkdir()
    indicators_archive.write_archive(tmp_path / "output")
    values = dict(compute_stage.DEFAULTS, output_path=str(tmp_path / "output"), **overrides)
    stages = {compute_stage.MUNICIPALITIES_STAGE: indicators_archive.municipalities(),
              compute_stage.REGIOSTAR_STAGE: indicators_archive.regiostar()}
    compute_stage.execute(_Context(tmp_path, values, stages))
    stage_dir = tmp_path / "stage"
    raw = gzip.decompress((stage_dir / compute_stage.LONG_FILE_NAME).read_bytes())
    long = pd.read_csv(stage_dir / compute_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    report = json.loads((stage_dir / compute_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    return raw, long, report


def test_the_compute_stage_adds_the_network_qualifier_and_leaves_everything_else_unchanged(tmp_path, monkeypatch):
    # One stage run per switch position (about two seconds each): the OFF/ON contract needs both.
    # Archive (tests/indicators_archive.py): p1 and p2 live at (600200, 5790500), 100 m from bus stop S1
    # (600300, 5790500); p3 lives at (601800, 5790800), 949 m from S2. Straight line: 2 of 3 residents.
    # Hand-made walk network: the p1/p2 home reaches S1 only over a 700 m detour (north 300, east 100,
    # south 300); p3's home is a node of its own street. Network: 0 of 3 residents within 500 m.
    node_xy = [(600200.0, 5790500.0), (600200.0, 5790800.0), (600300.0, 5790800.0), (600300.0, 5790500.0),
               (600900.0, 5790500.0), (601800.0, 5790800.0), (601700.0, 5790800.0)]
    graph = walk_network.build_walk_graph(node_xy, [0, 1, 2, 5], [1, 2, 3, 6], [300.0, 100.0, 300.0, 100.0])
    boxes = []

    def fake_reader(path, box, crs):
        boxes.append((path, box, crs))
        return graph, {"osm_nodes": len(node_xy), "osm_edges": 4, "osm_edges_without_node_or_length": 0}

    monkeypatch.setattr(walk_network, "read_osm_walk_graph", fake_reader)
    osm = write_pbf_header(tmp_path / "extract.osm.pbf", 1780863680)
    # OFF with a path that does not exist: nothing is read, so nothing fails.
    off_raw, off_long, off_report = _run_stage(tmp_path / "off",
                                               indicators_pt_walk_network_osm_path=str(tmp_path / "missing.osm.pbf"))
    on_raw, on_long, on_report = _run_stage(tmp_path / "on", indicators_pt_walk_network_enabled=True,
                                            indicators_pt_walk_network_osm_path=str(osm))
    # OFF: the reader is never called, no row, no report block, no setting of the qualifier.
    assert len(boxes) == 1
    assert "network" not in set(off_long["qualifier"]) and "walk_network" not in off_report
    assert not any(key.startswith("pt_walk_network") for key in off_report["settings"])
    # ON: the box is the homes' box widened by the largest access distance (1000 m), in the model CRS.
    assert boxes[0] == (str(osm), (599200.0, 5789500.0, 602800.0, 5791800.0), "EPSG:25832")
    assert _value(on_long, "US07") == pytest.approx(200 / 3)
    assert _value(on_long, "US07", "network") == pytest.approx(0.0)
    assert _value(on_long, "US07", "network", system="gemeinde", zone="03101000") == pytest.approx(0.0)
    block = on_report["walk_network"]
    assert block["osm_path_source"] == "indicators_pt_walk_network_osm_path"
    assert block["source"]["osmosis_replication_timestamp"] == "2026-06-07T20:21:20Z"
    access = block["access"]
    assert access["residents"] == 3 and access["residents_with_access"] == 0
    assert access["residents_with_straight_line_but_not_network_access"] == 2
    assert access["residents_snapped_farther_than_max"] == 0 and access["resident_snap_meters"]["max"] == 0.0
    assert access["stop_classes"]["bus_tram_other"]["stops"] == 2
    # S2 lies 700 m from p1/p2 and 949 m from p3: beyond 500 m of every home, so out of reach.
    assert access["stop_classes"]["bus_tram_other"]["stops_out_of_reach_of_every_home"] == 1
    study = block["us07_comparison"]["study_area"]["zones"]["study_area"]
    assert study["straight_line"] == pytest.approx(200 / 3) and study["network"] == pytest.approx(0.0)
    assert study["detour"] == pytest.approx(200 / 3)
    assert "grid_1km" not in block["us07_comparison"] and "gemeinde" in block["us07_comparison"]
    # Everything else is unchanged: the ON table without the network rows is the OFF table, byte for
    # byte once decompressed (the gzip header carries the write time).
    kept = b"".join(line for line in on_raw.splitlines(keepends=True) if not line.startswith(b"US07,network,"))
    assert kept == off_raw
    assert on_long[on_long["qualifier"] != "network"].reset_index(drop=True).equals(off_long)


@pytest.mark.parametrize("overrides,message", [
    ({"indicators_pt_walk_network_enabled": "yes"}, "true or false"),
    ({"indicators_pt_walk_network_osm_path": None}, "does not exist"),
    ({"indicators_pt_walk_network_max_snap_meters": 0}, "positive"),
    ({"indicators_pt_walk_network_max_far_snap_share": 2}, r"\[0, 1\]"),
])
def test_walk_network_settings_are_validated(tmp_path, overrides, message):
    osm = write_pbf_header(tmp_path / "extract.osm.pbf")
    # Without an own path the stage falls back to <data_path>/<osm_network_path>, missing here.
    values = dict(compute_stage.DEFAULTS, data_path=str(tmp_path), osm_network_path="missing.osm.pbf",
                  indicators_pt_walk_network_enabled=True, indicators_pt_walk_network_osm_path=str(osm))
    values.update(overrides)
    with pytest.raises((ValueError, FileNotFoundError), match=message):
        compute_stage.read_walk_network_settings(_Context(tmp_path, values, {}))


def test_without_an_own_path_the_pipeline_osm_extract_is_used(tmp_path):
    osm = write_pbf_header(tmp_path / "network.osm.pbf")
    values = dict(compute_stage.DEFAULTS, data_path=str(tmp_path), osm_network_path="network.osm.pbf",
                  indicators_pt_walk_network_enabled=True)
    settings = compute_stage.read_walk_network_settings(_Context(tmp_path, values, {}))
    assert settings["osm_path"] == str(osm) and settings["osm_path_source"] == "data_path/osm_network_path"
