"""TS06 (road vehicle-km by relation to the zone) and TS04 (transit occupancy) from hand-made events.

Toy network of three municipalities A, B, C in one study area, plus a link x outside the territory:
a1, a2 (A, 1 km each), b1 (B, 2 km), c1 (C, 0.5 km), x1 (outside, 3 km). A link's metres count
when a vehicle ENTERS it (the departure link does not count). Sample size 0.5, so scale 2.
"""
from __future__ import annotations

import gzip
import io
import json
import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.freight import extraction as freight_extraction
from braunschweig.indicators import archive_tables, traffic_events
from braunschweig.indicators import compute as compute_stage
from braunschweig.matsim.scenario import transit_next_day
from tests import indicators_archive
from tests.indicators_archive import events_xml
from tests.test_indicators import _Context

LINKS = ["a1", "a2", "b1", "c1", "x1"]
LENGTHS = np.array([1000.0, 1000.0, 2000.0, 500.0, 3000.0])
LINK_ZONES = pd.DataFrame({
    "study_area": ["study_area"] * 4 + ["unassigned"],
    "gemeinde": ["A", "A", "B", "C", "unassigned"],
})
SCALE = 2.0


def _trip(time, person, vehicle, mode, links, before, after, interaction=False):
    """One road trip; with ``interaction`` a walk stage and a 'car interaction' activity precede the car."""
    rows = [(time, "actend", links[0], f'person="{person}" actType="{before}"')]
    if interaction:
        rows += [(time, "actstart", links[0], f'person="{person}" actType="car interaction"'),
                 (time, "actend", links[0], f'person="{person}" actType="car interaction"')]
    traffic = f'person="{person}" vehicle="{vehicle}" networkMode="{mode}" relativePosition="1.0"'
    rows.append((time, "vehicle enters traffic", links[0], traffic))
    for offset, link in enumerate(links[1:], 1):
        rows.append((time + offset, "left link", links[offset - 1], f'vehicle="{vehicle}"'))
        rows.append((time + offset, "entered link", link, f'vehicle="{vehicle}"'))
    end = time + len(links)
    rows.append((end, "vehicle leaves traffic", links[-1], traffic))
    if after is not None:
        rows += [(end, "actstart", links[-1], f'person="{person}" actType="car interaction"'),
                 (end, "actend", links[-1], f'person="{person}" actType="car interaction"'),
                 (end + 1, "actstart", links[-1], f'person="{person}" actType="{after}"')]
    return rows


# r1: A -> A (internal of A). r2: x1 -> x1 through A, B and C. o1: from the cordon activity on a1 to B.
# freight_incoming_0: trimmed start on c1, through B, ends in A. r3: from A to the cordon activity on b1.
# bus1 (scheduled, network mode car like the real transit types) must not count as a road vehicle.
_ROAD_ROWS = [
    *_trip(100, "r1", "car_r1", "car", ["a1", "a2"], "home", "work"),
    *_trip(200, "r2", "car_r2", "car", ["x1", "a1", "b1", "c1", "x1"], "home", "work"),
    *_trip(300, "o1", "car_o1", "car", ["a1", "b1"], "outside", "work", interaction=True),
    *_trip(400, "freight_incoming_0", "truck_0", "truck", ["c1", "b1", "a1"], "freight_start", "freight_end"),
    *_trip(500, "r3", "car_r3", "car", ["a1", "b1"], "work", "outside"),
]
# A bus moving in the QSim, as transit vehicles would if the QSim simulated transit (not the case in
# this model's archives: eqasim's schedule-based engine writes one pt_transit event per ride instead).
_BUS_ROWS = [
    (1000, "PersonEntersVehicle", None, 'person="pt_bus1_0" vehicle="bus1"'),
    (1000, "vehicle enters traffic", "a1", 'person="pt_bus1_0" vehicle="bus1" networkMode="car" relativePosition="1.0"'),
    (1001, "PersonEntersVehicle", None, 'person="r4" vehicle="bus1"'),
    (1002, "entered link", "a2", 'vehicle="bus1"'),
    (1003, "PersonEntersVehicle", None, 'person="r5" vehicle="bus1"'),
    (1004, "entered link", "b1", 'vehicle="bus1"'),
    (1005, "PersonLeavesVehicle", None, 'person="r4" vehicle="bus1"'),
    (1006, "entered link", "c1", 'vehicle="bus1"'),
    (1007, "PersonLeavesVehicle", None, 'person="r5" vehicle="bus1"'),
    (1008, "vehicle leaves traffic", "c1", 'person="pt_bus1_0" vehicle="bus1" networkMode="car" relativePosition="1.0"'),
]
_PERSONS = {"r1", "r2", "r3", "r4", "r5", "o1", "freight_incoming_0"}
# Bus route r1 of line l1 over a2, b1 (3 km), two departures of 10 places; rail route r9 of line l9 over
# x1 (3 km), one departure of 100 places.
_SCHEDULE = {"routes": pd.DataFrame({
    "line_id": ["l1", "l9"], "route_id": ["r1", "r9"], "transport_mode": ["bus", "rail"],
    "link_ids": [("a2", "b1"), ("x1",)], "vehicle_ids": [("bus1", "bus2"), ("train1",)]})}
_VEHICLES = pd.DataFrame({"vehicle_id": ["bus1", "bus2", "train1"], "capacity": [10, 10, 100]})
_ROUTE_MODES = {("l1", "r1"): "bus", ("l9", "r9"): "rail"}
_PT_ROWS = [
    (1100, "pt_transit", None, 'person="r4" line="l1" route="r1" travelDistance="1500.0"'),
    (1200, "pt_transit", None, 'person="r5" line="l1" route="r1" travelDistance="2000.0"'),
    (1300, "pt_transit", None, 'person="r1" line="l9" route="r9" travelDistance="10000.0"'),
]


def _scan(tmp_path, rows, *, ts06=True, ts04=True):
    path = tmp_path / "output_events.xml.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(events_xml(rows))
    codes = traffic_events.zone_codes(LINK_ZONES, ["study_area", "gemeinde"]) if ts06 else None
    scan = traffic_events.scan_events(path, LINKS, LENGTHS, persons=_PERSONS, codes=codes,
                                      scheduled_vehicles={"bus1", "bus2", "train1"},
                                      route_modes=_ROUTE_MODES if ts04 else None)
    return scan, codes


def _by_key(rows):
    return {(row["zone_system"], row["zone_id"], row["qualifier"]): row["value"] for row in rows}


def test_ts06_classes_every_trip_by_its_relation_to_each_zone(tmp_path):
    scan, codes = _scan(tmp_path, _ROAD_ROWS + _BUS_ROWS, ts04=False)
    values = _by_key(traffic_events.relation_rows(scan, codes, SCALE))
    expected = {
        # A: r1 enters a2 (internal); r2 passes a1 (through); the freight trip ends in A on a1 (trimmed start).
        ("gemeinde", "A", "car/internal"): 2.0, ("gemeinde", "A", "car/start_end"): 0.0,
        ("gemeinde", "A", "car/through"): 2.0, ("gemeinde", "A", "truck/start_end"): 2.0,
        ("gemeinde", "A", "truck/internal"): 0.0, ("gemeinde", "A", "truck/through"): 0.0,
        # B: o1 ends in B (start at the cordon activity, outside); r2 and r3 (from A to the cordon) pass.
        ("gemeinde", "B", "car/start_end"): 4.0, ("gemeinde", "B", "car/through"): 8.0,
        ("gemeinde", "B", "car/internal"): 0.0, ("gemeinde", "B", "truck/through"): 4.0,
        ("gemeinde", "C", "car/through"): 1.0,
        # Study area: r1 internal; o1 and r3 start or end at the cordon; r2 crosses; the truck enters.
        ("study_area", "study_area", "car/internal"): 2.0, ("study_area", "study_area", "car/start_end"): 8.0,
        ("study_area", "study_area", "car/through"): 7.0, ("study_area", "study_area", "truck/start_end"): 6.0,
    }
    for key, value in expected.items():
        assert values[key] == pytest.approx(value), key
    # No row outside the territory and none for a zone a mode never drove in (the truck left from c1).
    assert not any(zone == "unassigned" for _, zone, _ in values)
    assert not any(zone == "C" and qualifier.startswith("truck/") for _, zone, qualifier in values)
    counts = scan.ts06_counts
    # The bus is a scheduled vehicle: not a road vehicle of TS06 although its type says network mode car.
    assert counts["intervals"] == {"car": 4, "truck": 1} and counts["vehicles"] == {"car": 4, "truck": 1}
    # The PRIMARY geometric rule places 7 of the 10 trip ends.
    assert counts["endpoints_by_rule"] == {"geometric": 7, "outside_activity": 2, "freight_trimmed": 1,
                                           "end_activity_missing": 0}
    assert counts["vehicles_by_rule"] == {"geometric": 5, "outside_activity": 2, "freight_trimmed": 1,
                                          "end_activity_missing": 0}
    assert counts["vehicle_km_unscaled"] == pytest.approx({"car": 1.0 + 6.5 + 2.0 + 2.0, "truck": 3.0})


def test_freight_categories_name_the_trimmed_ends_of_the_extraction_tool():
    assert set(traffic_events.FREIGHT_TRIMMED_ENDS) == set(freight_extraction.TRIP_CATEGORIES)
    assert traffic_events.freight_trimmed_ends("freight_outgoing_12") == (False, True)
    assert traffic_events.freight_trimmed_ends("freight_transit_0") == (True, True)
    assert traffic_events.freight_trimmed_ends("freight_internal_3") == (False, False)
    assert traffic_events.freight_trimmed_ends("p1") == (False, False)
    with pytest.raises(ValueError, match="does not name a category"):
        traffic_events.freight_trimmed_ends("freight_unknown_1")


def test_ts06_places_a_stuck_trip_by_its_last_link_and_counts_it(tmp_path, caplog):
    rows = _trip(100, "r1", "car_r1", "car", ["a1", "a2"], "home", None)
    rows += [(900, "vehicle enters traffic", "x1", 'person="r2" vehicle="car_r2" networkMode="car" relativePosition="1.0"'),
             (901, "entered link", "b1", 'vehicle="car_r2"'),
             (950, "vehicle aborts", "b1", 'vehicle="car_r2"')]
    with caplog.at_level(logging.WARNING):
        scan, codes = _scan(tmp_path, rows, ts04=False)
        traffic_events.log_endpoint_rules(scan.ts06_counts)
    counts = scan.ts06_counts
    assert counts["intervals_unfinished"] == 1
    assert counts["endpoints_by_rule"]["end_activity_missing"] == 2
    assert "without a following activity" in caplog.text
    values = _by_key(traffic_events.relation_rows(scan, codes, SCALE))
    # r1 has no next activity and ends on a2 (internal of A); r2 was removed as stuck on b1 (start_end of B).
    assert values[("gemeinde", "A", "car/internal")] == pytest.approx(2.0)
    assert values[("gemeinde", "B", "car/start_end")] == pytest.approx(4.0)


def test_ts06_refuses_a_link_entry_outside_a_traffic_interval(tmp_path):
    with pytest.raises(ValueError, match="outside a traffic interval"):
        _scan(tmp_path, [(5, "entered link", "a1", 'vehicle="ghost"')], ts04=False)


def test_ts04_divides_scaled_passenger_km_by_unscaled_capacity_km_offered(tmp_path):
    scan, _ = _scan(tmp_path, _ROAD_ROWS + _PT_ROWS, ts06=False)
    offered = traffic_events.offered_capacity_km(_SCHEDULE, _VEHICLES, pd.Series(LENGTHS, index=LINKS))
    rows = {row["qualifier"]: row for row in traffic_events.occupancy_rows(scan, offered, SCALE)}
    # Bus: rides of 1.5 and 2 km -> 3.5 passenger-km, x2 = 7; offered 2 departures x 3 km x 10 places = 60, not scaled.
    assert rows["bus"]["numerator"] == pytest.approx(7.0) and rows["bus"]["denominator"] == pytest.approx(60.0)
    assert rows["bus"]["value"] == pytest.approx(100.0 * 7.0 / 60.0)
    # Rail: 10 km x2 = 20 passenger-km over 1 x 3 km x 100 places.
    assert rows["rail"]["value"] == pytest.approx(100.0 * 20.0 / 300.0)
    report = traffic_events.ts04_report(scan, offered, SCALE)
    assert report["pt_transit_rides"] == 3 and report["per_mode"]["bus"]["vehicle_km_offered"] == pytest.approx(6.0)
    assert report["capacity_km_scale"] == 1.0 and report["passenger_km_scale"] == SCALE
    assert scan.ts06_counts is None
    # A mode with passengers but no capacity offered must stop the stage, not vanish from TS04.
    without_rail = offered[offered["transit_mode"] != "rail"]
    with pytest.raises(ValueError, match="'rail' carries .* but offers no capacity-km"):
        traffic_events.occupancy_rows(scan, without_rail, SCALE)


def test_only_a_true_next_day_copy_is_left_out_of_the_schedule(tmp_path):
    # The archive fixture holds one copy (d1_d2, 24 h after d1): TS02, TS04 and the stop service must not see it.
    archive = indicators_archive.write_archive(tmp_path / "output")
    schedule = archive_tables.read_transit_schedule(archive)
    assert archive_tables.NEXT_DAY_SUFFIX == transit_next_day.NEXT_DAY_VEHICLE_SUFFIX
    assert schedule["next_day_copies"] == 1 and schedule["next_day_vehicle_ids"] == {"v1_d2"}
    routes = schedule["routes"].set_index("route_id")
    assert routes.loc["r1", "n_departures"] == 4 and max(routes.loc["r1", "departure_times_s"]) < 86400
    # An id that only looks like a copy (no original 24 h earlier) is a real departure and stays.
    path = archive / archive_tables.SCHEDULE_FILE
    text = gzip.decompress(path.read_bytes()).decode("utf-8").replace('departureTime="31:00:00"', 'departureTime="30:59:00"')
    path.write_bytes(gzip.compress(text.encode("utf-8")))
    schedule = archive_tables.read_transit_schedule(archive)
    assert schedule["next_day_copies"] == 0 and schedule["next_day_suffix_without_original"] == 1


def test_the_reader_finds_every_copy_the_schedule_extension_writes(tmp_path):
    # Reader and writer agree on ids and times: the real extension of a schedule with real late departures.
    archive = indicators_archive.write_archive(tmp_path / "output")
    path = archive / archive_tables.SCHEDULE_FILE
    text = gzip.decompress(path.read_bytes()).decode("utf-8")
    copy = '<departure id="d1_d2" departureTime="31:00:00" vehicleRefId="v1_d2"/>'
    assert text.count(copy) == 1
    late = "".join(f'<departure id="n{i}" departureTime="{time}" vehicleRefId="v1"/>'
                   for i, time in enumerate(("00:00:00", "05:59:59", "06:00:00", "24:10:00", "29:59:59")))
    source = tmp_path / "schedule.xml.gz"
    source.write_bytes(gzip.compress(text.replace(copy, late).encode("utf-8")))
    vehicles = tmp_path / "vehicles_in.xml.gz"  # without the vehicle of the hand-written copy
    vehicles.write_bytes(gzip.compress(gzip.decompress(
        (archive / archive_tables.TRANSIT_VEHICLES_FILE).read_bytes()).replace(b'<vehicle id="v1_d2" type="Bus"/>', b"")))
    counts = transit_next_day.extend_schedule(str(source), str(vehicles), str(path), str(tmp_path / "vehicles.xml.gz"),
                                              next_day_hours=6.0)
    schedule = archive_tables.read_transit_schedule(archive)
    assert schedule["next_day_copies"] == counts["n_duplicated"] == 2
    assert schedule["next_day_suffix_without_original"] == 0
    # 4 departures of the fixture and the 5 added here, among them the two real ones after 24:00.
    assert schedule["routes"].set_index("route_id").loc["r1", "n_departures"] == 9


@pytest.mark.parametrize("rows,match", [
    (_BUS_ROWS + _PT_ROWS, "move in the QSim"),
    ([(5, "pt_transit", None, 'person="r4" line="l1" route="r7" travelDistance="10.0"')], "does not hold"),
    (_ROAD_ROWS, "no pt_transit event"),
])
def test_ts04_refuses_a_passenger_source_it_would_miss_or_misplace(tmp_path, rows, match):
    with pytest.raises(ValueError, match=match):
        _scan(tmp_path, rows, ts06=False)


def test_the_conservation_check_reports_every_zone_and_raises_on_the_study_area_sum():
    ts01 = [{"zone_system": "study_area", "zone_id": "study_area", "qualifier": "car", "value": 100.0},
            {"zone_system": "study_area", "zone_id": "study_area", "qualifier": "car/primary", "value": 60.0},
            {"zone_system": "gemeinde", "zone_id": "A", "qualifier": "car", "value": 40.0},
            {"zone_system": "gemeinde", "zone_id": "B", "qualifier": "car", "value": 60.0}]
    ts06 = [{"zone_system": "study_area", "zone_id": "study_area", "qualifier": "car/internal", "value": 50.0},
            {"zone_system": "study_area", "zone_id": "study_area", "qualifier": "car/through", "value": 50.5},
            {"zone_system": "gemeinde", "zone_id": "A", "qualifier": "car/through", "value": 38.0},
            {"zone_system": "gemeinde", "zone_id": "B", "qualifier": "car/start_end", "value": 62.5}]
    report = traffic_events.conservation_check(ts06, ts01, 0.01)
    assert report["study_area/car"]["relative_difference_of_sum"] == pytest.approx(0.005)
    assert report["gemeinde/car"]["min_relative_difference"] == pytest.approx(-0.05)
    assert report["gemeinde/car"]["max_relative_difference"] == pytest.approx(2.5 / 60.0)
    with pytest.raises(ValueError, match="conservation check"):
        traffic_events.conservation_check(ts06, ts01, 0.001)
    # Event kilometres against none in TS01 have no relative difference; they must fail, not pass as +0 %.
    with pytest.raises(ValueError, match="against 0 in TS01"):
        traffic_events.conservation_check(ts06, ts01[2:], 0.01)


def _run(tmp_path, **settings):
    output = tmp_path / "output"
    indicators_archive.write_archive(output)
    values = dict(compute_stage.DEFAULTS, output_path=str(output), **settings)
    stages = {compute_stage.MUNICIPALITIES_STAGE: indicators_archive.municipalities(),
              compute_stage.REGIOSTAR_STAGE: indicators_archive.regiostar()}
    compute_stage.execute(_Context(tmp_path, values, stages))
    stage_dir = tmp_path / "stage"
    with gzip.open(stage_dir / compute_stage.LONG_FILE_NAME, "rt", encoding="utf-8") as handle:
        long_text = handle.read()
    report = json.loads((stage_dir / compute_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    return long_text, report, output


def test_the_compute_stage_writes_ts06_and_ts04_and_both_switches_off_leave_the_long_table_as_before(tmp_path):
    long_text, report, _ = _run(tmp_path / "on")
    long = pd.read_csv(io.StringIO(long_text), keep_default_na=False, dtype={"zone_id": str})
    rows = long[(long["indicator_id"] == "TS06") & (long["zone_system"] == "gemeinde")
                & (long["zone_id"] == "03101000")].set_index("qualifier")
    # p1's two trips stay in municipality A (3 km); p4 comes from its cordon activity (1 km); f1's truck from L4.
    assert float(rows.loc["car/internal", "value"]) == pytest.approx(6.0)
    assert float(rows.loc["car/start_end", "value"]) == pytest.approx(2.0)
    assert float(rows.loc["truck/start_end", "value"]) == pytest.approx(2.0)
    ts04 = long[long["indicator_id"] == "TS04"].set_index("qualifier")
    # p2 rides 1 km (x2); offered: r1 4 departures x 1 km + r2 1 x 0.5 km, each 80 places = 360 place-km.
    assert float(ts04.loc["bus", "value"]) == pytest.approx(100.0 * 2.0 / 360.0)
    assert report["ts06"]["endpoints_by_rule"] == {"geometric": 7, "outside_activity": 1, "freight_trimmed": 0,
                                                   "end_activity_missing": 0}
    check = report["ts06"]["conservation_check_against_ts01"]
    assert check["study_area/car"]["relative_difference_of_sum"] == pytest.approx(0.0, abs=1e-12)
    assert check["study_area/truck"]["relative_difference_of_sum"] == pytest.approx(0.0, abs=1e-12)
    assert report["ts04"]["per_mode"]["bus"]["capacity_km_offered"] == pytest.approx(360.0)
    assert report["counts"]["transit_departures"] == 5 and report["counts"]["transit_next_day_copies_left_out"] == 1
    assert {"TS04", "TS06"} <= set(report["coverage"]["produced"])
    # OFF: byte for byte (decompressed) the ON table minus its TS06 and TS04 lines; the ids become optional.
    off_text, report, _ = _run(tmp_path / "off", indicators_ts06_enabled=False, indicators_ts04_enabled=False)
    kept = "".join(line for line in long_text.splitlines(keepends=True) if not line.startswith(("TS06,", "TS04,")))
    assert off_text == kept and long_text != kept
    assert "ts06" not in report and "ts04" not in report
    assert "TS06" not in report["coverage"]["produced"]


def test_a_moving_next_day_copy_is_still_recognised_as_transit(tmp_path, monkeypatch):
    # Left out of the supply, but its vehicle must not pass as a road vehicle of TS06: transit in the QSim stops TS04.
    monkeypatch.setattr(indicators_archive, "_EVENT_ROWS",
                        [*indicators_archive._EVENT_ROWS, (111700, "entered link", "2", 'vehicle="v1_d2"')])
    with pytest.raises(ValueError, match="move in the QSim"):
        _run(tmp_path)


def test_ts04_is_skipped_with_a_warning_when_the_archive_lacks_its_transit_vehicles(tmp_path, caplog, monkeypatch):
    real_write = indicators_archive.write_archive

    def without_transit_vehicles(output):
        archive = real_write(output)
        (archive / "output_transitVehicles.xml.gz").unlink()
        return archive

    monkeypatch.setattr(indicators_archive, "write_archive", without_transit_vehicles)
    with caplog.at_level(logging.WARNING):
        _, report, _ = _run(tmp_path)
    assert "TS04 is not computed" in caplog.text
    assert "ts04" not in report and "TS06" in report["coverage"]["produced"]


def test_the_event_switches_must_be_booleans(tmp_path):
    with pytest.raises(ValueError, match="indicators_ts06_enabled"):
        _run(tmp_path, indicators_ts06_enabled="yes")
