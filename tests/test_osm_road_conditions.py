from datetime import date
import gzip
import json
import xml.etree.ElementTree as ET

import pytest

from braunschweig.matsim.scenario import osm_road_conditions as conditions
from braunschweig.matsim.scenario import osm_road_attributes as attributes
from braunschweig.matsim.scenario.osm_road_source import DirectedSegment, OsmSource, OsmWay


HOUR = 3600
# Authoritative GTFS date from the December cold run, not the simulation run date.
FRIDAY = date(2026, 6, 12)


@pytest.mark.parametrize(
    ("expression", "intervals_h"),
    [
        ("Mo-Fr 22:00-02:00", [(0, 2), (22, 26)]),
        ("Sa 01:00-03:00", [(25, 27)]),
        ("Th,Sa 23:00-04:00", [(0, 4)]),
        ("22:00-02:00", [(0, 2), (22, 26)]),
        ("Fr", [(0, 24)]),
        ("Fr 20:00-24:00", [(20, 24)]),
        ("Su", []),
    ],
)
def test_local_service_clock_spans_previous_and_next_calendar_day(expression, intervals_h):
    assert conditions.service_intervals(expression, FRIDAY, 30 * HOUR) == [
        (start * HOUR, end * HOUR) for start, end in intervals_h
    ]


@pytest.mark.parametrize("expression", ["PH", "Mo-Fr wet", "Fr 6:92-18:00", "Fr 24:10-06:00"])
def test_unsupported_conditions_are_identified(expression):
    with pytest.raises(ValueError, match="unsupported"):
        conditions.service_intervals(expression, FRIDAY, 30 * HOUR)


@pytest.mark.parametrize("saturday", [date(2026, 3, 28), date(2026, 10, 24)])
def test_timetable_has_no_clock_fold_or_gap_mapping(saturday):
    with pytest.raises(ValueError, match="UTC offset change"):
        conditions.service_intervals("Su 01:00-03:00", saturday, 30 * HOUR)


def test_ordered_clauses_accept_bare_and_parenthesized_times_and_keep_raw_errors():
    raw = "40 @ (Fr 16:00-20:00); 30 @ Fr 17:00-18:00; 20 @ wet"
    clauses, problems = conditions._clauses("maxspeed:conditional", raw, FRIDAY, 30 * HOUR)
    assert [(c.value, c.intervals) for c in clauses] == [
        ("40", [(16 * HOUR, 20 * HOUR)]),
        ("30", [(17 * HOUR, 18 * HOUR)]),
    ]
    assert [(p["key"], p["clause"]) for p in problems] == [("maxspeed:conditional", "20 @ wet")]


def test_archived_frankfurter_strasse_never_releases_the_permanent_bus_lane(tmp_path):
    # prod100_cold_20261205_network/lane_checks.csv, way 315588877.
    # The archived numeric MATSim id and counts are not inputs to the builder.
    tags = {"highway": "tertiary", "maxspeed": "60", "oneway": "yes", "lanes": "2", "lanes:bus": "1",
            "lanes:bus:conditional": "1 @ (Mo-Fr 11:00-17:00)"}
    way = OsmWay(315588877, (10, 11), tags)  # Synthetic endpoints; only the way tags are replayed.
    result = _derive(tmp_path, [DirectedSegment(way, 0, 1)])
    assert not result["changes"]
    record, = result["audit"]
    assert (record["start_s"], record["end_s"]) == (11 * HOUR, 17 * HOUR)
    assert (record["status"], record["static_general_lanes"]) == ("same_as_unconditional", 1)


def test_overlapping_bus_and_psv_evidence_is_reported_for_both_conditions(tmp_path):
    tags = {"lanes:bus:conditional": "1 @ Fr 09:00-11:00",
            "lanes:psv:conditional": "2 @ Fr 10:00-12:00"}
    records = _derive(tmp_path, [_one_way({**tags, "lanes": "2"})])["audit"]
    overlap = [r for r in records if r["start_s"] == 10 * HOUR]
    assert {r["key"] for r in overlap} == set(tags)
    assert {r["end_s"] for r in overlap} == {11 * HOUR}
    assert {r["status"] for r in overlap} == {"conflicting_reservation_evidence"}
    assert {r["status"] for r in records if r not in overlap} == {"unsupported_timed_lane_access"}
    assert next(r for r in records if r["start_s"] == 11 * HOUR)["requested_modes"] == "bus"


@pytest.fixture
def dated_segments():
    """Same way in both directions. The bus-only continuation has its own identity."""
    way = OsmWay(501, (21, 22, 23), {
        "highway": "secondary", "maxspeed": "60",
        "maxspeed:forward:conditional": "36 @ (Fr 22:00-03:00); 18 @ (Sa 00:00-01:00)",
        "lanes": "4", "lanes:forward": "2", "lanes:backward": "2",
        "lanes:bus:forward": "1", "lanes:bus:forward:conditional": "0 @ (Fr 22:00-03:00)",
    })
    bus_only = OsmWay(502, (23, 24), {
        "highway": "service", "access": "no", "bus": "yes", "oneway": "yes",
        "motor_vehicle:conditional": "yes @ (Sa 00:00-01:00)",
    })
    return DirectedSegment(way, 0, 2), DirectedSegment(way, 2, 0), DirectedSegment(bus_only, 0, 1)


def _derive(tmp_path, segments, cap_kmh=130, bin_s=900):
    # Drive the actual static writer. Its post-cap value is the restoration target.
    network, output, audit = [tmp_path / (name + ".gz") for name in ("converter", "static", "audit")]
    root = ET.fromstring("<network><links/></network>")
    bindings = {}
    for index, segment in enumerate(segments):
        link_id = str(index)
        bindings[link_id] = (
            dict(segment.identity._asdict(), start_index=segment.start_index, end_index=segment.end_index,
                 status="resolved"), segment.way.tags)
        ET.SubElement(root.find("links"), "link", id=link_id, freespeed="15", capacity="600",
                      permlanes="2", modes="car,bus", length="300")
    with gzip.open(network, "wb") as stream:
        stream.write(ET.tostring(root))
    defaults = {s.way.tags["highway"]: attributes.RoadClassDefaults(15, 2, 600, False) for s in segments}
    attributes.rewrite_network(network, output, audit, lambda link: bindings[link.get("id")], defaults, cap_kmh)
    source = OsmSource({}, {s.way.way_id: s.way for s in segments}, {})
    with gzip.open(audit, "rt", encoding="utf-8") as stream:
        return conditions.derive_road_conditions(source, map(json.loads, stream), defaults,
            service_date=FRIDAY, end_time_s=30 * HOUR, router_bin_s=bin_s, cap_kmh=cap_kmh)


def test_dated_changes_preserve_bus_access_and_restore_each_preceding_speed(tmp_path, dated_segments):
    result = _derive(tmp_path, dated_segments)
    assert [(c["time_s"], c["quantity"], c["value"]) for c in result["changes"]] == [
        (22 * HOUR, "freespeed_ms", 10), (24 * HOUR, "freespeed_ms", 5),
        (25 * HOUR, "freespeed_ms", 10), (27 * HOUR, "freespeed_ms", 60 / 3.6),
    ]
    assert all(c["source"]["direction"] == "forward" and c["source"]["osm_way_id"] == 501
               for c in result["changes"])
    reservation, = [r for r in result["audit"] if r["status"] == "unsupported_timed_lane_access"]
    assert reservation["static_general_lanes"] == 1
    assert reservation["requested_general_lanes"] == 2
    continuation, = [r for r in result["audit"] if r["key"] == "motor_vehicle:conditional"]
    assert continuation["source"]["osm_way_id"] == 502
    assert continuation["static_modes"] == "bus"


def _one_way(tags):
    return DirectedSegment(OsmWay(707, (10, 11), {"highway": "secondary", "oneway": "yes", **tags}), 0, 1)


def test_unrepresentable_speeds_do_not_hide_an_independent_window(tmp_path):
    # SpeedyALT uses the unconditional speed for its minimum link cost.
    segment = _one_way({"maxspeed": "60", "maxspeed:conditional":
        "90 @ Fr 06:00-07:00; 20 @ Fr 08:01-09:00; 36 @ Fr 10:00-11:00"})
    result = _derive(tmp_path, [segment])
    assert [(s["time_s"], s["value"]) for s in result["changes"]] == [
        (10 * HOUR, 10), (11 * HOUR, 60 / 3.6)]
    assert {"unrepresentable_router_bin_boundary", "unsupported_above_router_speed_bound"} <= set(
        result["status_counts"])


def test_competing_unknown_window_cannot_be_ignored(tmp_path):
    segment = _one_way({"maxspeed": "60", "maxspeed:conditional": "30 @ Fr 08:00-09:00; 20 @ wet"})
    result = _derive(tmp_path, [segment])
    assert not result["changes"]
    assert set(result["status_counts"]) == {"unresolved_condition", "unresolved_competing_speed"}


def test_restore_capped_base_and_do_not_reset_at_artificial_horizon(tmp_path):
    segment = _one_way({"maxspeed": "160", "maxspeed:conditional":
                        "90 @ Fr 13:00-15:00; 72 @ Sa 03:00-09:00"})
    result = _derive(tmp_path, [segment], cap_kmh=120)
    assert [(s["time_s"], s["value"]) for s in result["changes"]] == [
        (13 * HOUR, 25), (15 * HOUR, 120 / 3.6), (27 * HOUR, 20)]


def test_static_directional_value_outranks_general_condition(tmp_path):
    segment = _one_way({"maxspeed:forward": "40", "maxspeed:conditional": "30 @ Fr 10:00-11:00"})
    result = _derive(tmp_path, [segment])
    assert not result["changes"]
    assert result["status_counts"] == {"superseded_by_directional_tag": 1}
