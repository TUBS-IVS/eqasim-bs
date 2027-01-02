"""The post-run emissions stage chain (#688) on a synthetic archive; the Java call is faked.

Defects these tests catch: a fleet answered silently by the average table, a run that starts the
(hours-long) Java tool although a lookup must fail, totals that lose the driving after 24:00 or
are scaled twice, a stale result after the archive changed, and a method choice taken by default.
All numbers are synthetic; the expected values are computed by hand in the comments.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import zipfile
from pathlib import Path

import pytest

from braunschweig.data import hbefa as hbefa_stage
from braunschweig.emissions import cordon_cold_starts as cordon
from braunschweig.emissions import events as events_stage
from braunschweig.emissions import inputs as inputs_stage
from braunschweig.emissions import road_type_proof, road_types
from braunschweig.emissions import view as emissions_view
from braunschweig.emissions import summary as summary_stage
from braunschweig.emissions import vehicle_km
from braunschweig.emissions import vehicle_link_events as vehicle_link_events_stage
from braunschweig.indicators import archive_tables, traffic
from matsim.runtime import eqasim
from tests.emissions_archive import write_archive, write_handover, write_road_changes
from tests.emissions_tables import write_tables

STAGE_NAMES = {
    hbefa_stage: "braunschweig.data.hbefa",
    inputs_stage: "braunschweig.emissions.inputs",
    events_stage: "braunschweig.emissions.events",
    summary_stage: "braunschweig.emissions.summary",
    vehicle_link_events_stage: "braunschweig.emissions.vehicle_link_events",
}
SAMPLE_SIZE = 0.1
EQASIM_STAGE = "matsim.runtime.eqasim"
JAR_NAME = "pipeline.jar"


def _class_bytes(name, variant=b""):
    return b"class file of " + name.encode() + variant


def write_jar(path, *, changed=(), left_out=()):
    """A jar that holds the class files the proof names; ``changed`` get other bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as jar:
        for name in road_type_proof.PROVEN_CLASS_FILES:
            if name not in left_out:
                jar.writestr(name, _class_bytes(name, b" (other version)" if name in changed else b""))


class _Recording:
    """Configure-time context: records every declared key with its default (``()`` = none)."""

    def __init__(self):
        self.declared, self.stages = {}, []

    def config(self, key, *default, **kwargs):
        self.declared.setdefault(key, default)
        return default[0] if default else None

    def stage(self, name, *args, **kwargs):
        self.stages.append(name)


class _Pipeline:
    """Runs the stages in order with their declared defaults; ``config(key)`` takes the key alone."""

    def __init__(self, tmp_path, *, with_diesel=False, archive_sample_size=SAMPLE_SIZE, **overrides):
        self.root = tmp_path / "cache"
        self.output_path = tmp_path / "output"
        self.archive = write_archive(self.output_path, with_diesel=with_diesel, sample_size=archive_sample_size)
        tables = write_tables(tmp_path / "tables", hgv_cold=True, distinct_cold=True)
        self.values = {}
        for stage in STAGE_NAMES:
            recording = _Recording()
            stage.configure(recording)
            self.values.update({key: default[0] for key, default in recording.declared.items() if default})
        self.values.update({hbefa_stage.KEY_TABLE_PATHS[kind]: str(path) for kind, path in tables.items()})
        self.values.update({
            "output_path": str(self.output_path),
            "sampling_rate": SAMPLE_SIZE,
            inputs_stage.KEY_COMPUTATION_METHOD: "StopAndGoFraction",
        })
        self.values.update(overrides)
        self.results = {EQASIM_STAGE: JAR_NAME}
        self.jar = self.root / EQASIM_STAGE / JAR_NAME
        write_jar(self.jar)
        self.current = None

    def config(self, key):
        return self.values[key]

    def stage(self, name):
        return self.results[name]

    def path(self, name=None):
        folder = self.root / (name or self.current)
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    def run(self, stage):
        self.current = STAGE_NAMES[stage]
        self.results[self.current] = stage.execute(self)
        return self.results[self.current]

    def report(self, stage, file_name):
        return json.loads((self.root / STAGE_NAMES[stage] / file_name).read_text(encoding="utf-8"))


@pytest.fixture
def fake_tool(monkeypatch, tmp_path):
    """Fake the Java tool: it writes the files the summary reads, with hand-made grams.

    Grams (whole time) per type: CO car_petrol 3000, default_car 6000, heavy_truck 12000; NOx 1000,
    5000, 9000. Before 24:00: CO 16 kg, NOx 13 kg, on link 1 (CO 9000, NOx 7400 g) and link 2 (7000, 5600).

    The proof record is replaced by one for the class files of the test jar (``write_jar``); the
    committed record is read by ``tests/test_emissions_road_types.py``.
    """
    seen = {"calls": [], "write": True}
    proof_file = tmp_path / "proof.json"
    proof_file.write_text(json.dumps({"format": 1, "proofs": [{
        "run_manifest": "test-proof",
        "contrib_version": "test",
        "class_sha256": {name: hashlib.sha256(_class_bytes(name)).hexdigest()
                         for name in road_type_proof.PROVEN_CLASS_FILES},
    }]}), encoding="utf-8")
    monkeypatch.setattr(road_type_proof, "PROOF_FILE", proof_file)

    def fake_run(context, command, arguments):
        seen["calls"].append((command, list(arguments)))
        if not seen["write"]:
            return
        out = Path(context.path())
        (out / "emissions_per_vehicle_type.csv").write_text(
            "vehicleType,pollutant,value\ncar_petrol,CO,3000.0\ndefault_car,CO,6000.0\nheavy_truck,CO,12000.0\n"
            "car_petrol,NOx,1000.0\ndefault_car,NOx,5000.0\nheavy_truck,NOx,9000.0\n", encoding="utf-8")
        (out / "emissions_per_network_mode.csv").write_text(
            "vehicleType,pollutant,value\ncar,CO,9000.0\ntruck,CO,12000.0\n", encoding="utf-8")
        (out / "emissions_total.csv").write_text("Pollutant,kg\nCO,16.0\nNOx,13.0\n", encoding="utf-8")
        (out / "emissions_per_link.csv").write_text("linkId,CO,NOx\n1,9000.0,7400.0\n2,7000.0,5600.0\n",
                                                    encoding="utf-8")

    monkeypatch.setattr(eqasim, "run", fake_run)
    return seen


def test_handover_preserves_vehicle_exposure_and_standstill_in_emissions_view(tmp_path):
    pipeline = _Pipeline(tmp_path)
    write_handover(pipeline.archive)
    before = {p.name: p.read_bytes() for p in pipeline.archive.iterdir()}
    execution = traffic.reconcile_c1_events(pipeline.archive)
    residents = execution.legs.loc[execution.legs["resident"]]
    assert residents[["person", "vehicle_id", "type_id", "meters"]].values.tolist() == [
        ["A", "v_petrol", "car_petrol", 1500], ["B", "v_petrol", "car_petrol", 1000]]
    assert residents["standstill_s"].isna().tolist() == [True, False]
    assert residents.iloc[1]["standstill_s"] == 900
    assert execution.summary["one_car_households_multiple_drivers"] == 1
    assert execution.summary["default_car_distance_share"] == pytest.approx(1 / 3.5)
    assert execution.summary["resident_meters_by_type"] == {"car_petrol": 2500}
    assert execution.summary["external_meters_by_type"] == {"default_car": 1000}

    pipeline.run(hbefa_stage)
    inputs = pipeline.run(inputs_stage)
    view = pipeline.root / STAGE_NAMES[inputs_stage] / inputs["view_path"]
    concepts = archive_tables.read_vehicle_fleet(view).set_index("vehicle_id")["hbefa_concept"]
    assert residents["vehicle_id"].map(concepts).tolist() == ["PC P Euro-6"] * 2
    driven = vehicle_km.vehicle_km_by_type(view)["by_type"]
    for type_id, group in execution.legs.groupby("type_id"):
        assert group["meters"].sum() == driven[type_id]["meters"]
        assert group["meters_after_day_end"].sum() == driven[type_id]["meters_after_day_end"]
    assert driven["car_petrol"]["meters_after_day_end"] == 1000
    assert driven["heavy_truck"]["meters"] == 1000
    assert {p.name: p.read_bytes() for p in pipeline.archive.iterdir()} == before


def test_the_chain_builds_the_view_runs_the_tool_and_summarises(tmp_path, fake_tool):
    pipeline = _Pipeline(tmp_path)
    pipeline.run(hbefa_stage)

    inputs = pipeline.run(inputs_stage)
    view = pipeline.root / STAGE_NAMES[inputs_stage] / inputs["view_path"]
    with gzip.open(view / "output_network.xml.gz", "rt", encoding="utf-8") as handle:
        network = handle.read()
    assert network.count('name="hbefa_road_type"') == 3 and "URB/Access/30" in network
    assert 'name="emissionsComputationMethod" value="StopAndGoFraction"' in (view / "output_config.xml").read_text()
    report = pipeline.report(inputs_stage, inputs["report_path"])
    # Primary paths: both drivable links have an HBEFA road class, the fleet type hits the detailed table.
    assert report["road_types"]["drivable_links"] == 2 and report["road_types"]["fallback_links"] == 0
    assert report["road_types"]["length_meters_by_road_type"] == {"URB/Access/30": 500.0, "URB/Local/50": 1000.0}
    assert report["lookups"]["primary_types"] == 1 and report["lookups"]["fallback_types"] == []
    assert report["view"]["excluded_types"] == ["Bus", "default_car_passenger"]
    assert report["tables"]["warm_average"]["sha256"] == pipeline.results[STAGE_NAMES[hbefa_stage]]["tables"][
        "warm_average"]["sha256"]

    events = pipeline.run(events_stage)
    (command, arguments), = fake_tool["calls"]
    assert command == "org.matsim.application.analysis.emissions.AirPollutionAnalysis"
    assert arguments == ["--input", str(view), "--config", str(view / "output_config.xml"),
                         "--sample-size", "0.1", "--grid-size", "1000.0", "--output", "emissions_total.csv"]
    assert events["sample_size"] == SAMPLE_SIZE
    # Downstream lanes (indicators) read the per-link file by the name the result gives.
    assert events["files"]["per_link"] == "emissions_per_link.csv"
    assert (pipeline.root / STAGE_NAMES[events_stage] / events["files"]["per_link"]).is_file()

    # The cordon correction is on by default (test_the_cordon_cold_starts_... checks its numbers):
    # it takes 4330 g CO from default_car and 7360 g from heavy_truck.
    summary = pipeline.run(summary_stage)["summary"]
    carbon_monoxide = summary["pollutants"]["CO"]
    # 3000 + 1670 + 4640 g = 9.31 kg over the whole time; before 24:00 16 - 11.69 = 4.31 kg.
    assert carbon_monoxide["total_kg"] == pytest.approx(9.31)
    assert carbon_monoxide["after_24h_share"] == pytest.approx(1.0 - 4.31 / 9.31)
    # Emitting sample vehicle-km 2.5 + 1.0 + 1.0 = 4.5; scaled once by 1 / 0.1 = 45 km; 9310 g / 45 km.
    assert summary["emitting_vehicle_km_scaled"] == pytest.approx(45.0)
    assert carbon_monoxide["gram_per_vehicle_km"] == pytest.approx(9310.0 / 45.0)
    assert summary["groups"]["primary"]["kilograms"] == {"CO": pytest.approx(3.0), "NOx": pytest.approx(1.0)}
    assert summary["groups"]["average_table_by_choice"]["kilograms"] == {
        "CO": pytest.approx(6.31), "NOx": pytest.approx(2.3)}
    assert summary["average_table_by_choice_vehicle_km_share"] == pytest.approx(2.0 / 4.5)
    assert summary["fallback_vehicle_km_share"] == 0.0
    assert summary["vehicle_km_after_24h_share"] == pytest.approx(1.0 / 4.5)
    assert summary["types_driving_without_emissions"] == [] and summary["unknown_vehicle_link_entries"] == 0
    final = pipeline.report(summary_stage, "emissions_summary_report.json")
    assert final["hbefa_tables"].keys() == report["tables"].keys() and final["archive"] == str(pipeline.archive)
    by_pollutant = (pipeline.root / STAGE_NAMES[summary_stage] / "emissions_by_pollutant.csv").read_text()
    assert by_pollutant.splitlines()[0] == ("pollutant,total_kg,before_24h_kg,after_24h_share,gram_per_vehicle_km,"
                                            "unit_total,unit_per_vehicle_km,total_kg_uncorrected,"
                                            "before_24h_kg_uncorrected")
    # Vehicle classes (#837) by the HBEFA category the chain gave each type, on the CORRECTED per-type values
    # (the summary prices the classes after the cordon correction): car = car_petrol (archive PASSENGER_CAR)
    # + default_car (kept, PASSENGER_CAR) over (2.5 + 1.0) / 0.1 = 35 km, heavy_truck (rules table:
    # HEAVY_GOODS_VEHICLE) over 10 km. CO 3000 + 1670 g and 4640 g; NOx 1000 + 665 g and 1635 g.
    stage_dir = pipeline.root / STAGE_NAMES[summary_stage]
    by_class = [row.split(",") for row in (stage_dir / "emissions_by_vehicle_class.csv").read_text().splitlines()]
    assert by_class.pop(0) == ["vehicle_class", "pollutant", "total_kg", "unit_total", "vehicle_km_scaled",
                               "gram_per_vehicle_km", "unit_per_vehicle_km"]
    values = {(row[0], row[1]): [float(row[2]), float(row[4]), float(row[5] or "nan")] for row in by_class
              if row[0] != "unclassified"}
    assert values == {
        ("car", "CO"): [pytest.approx(4.67), pytest.approx(35.0), pytest.approx(4670.0 / 35.0)],
        ("car", "NOx"): [pytest.approx(1.665), pytest.approx(35.0), pytest.approx(1665.0 / 35.0)],
        ("heavy_truck", "CO"): [pytest.approx(4.64), pytest.approx(10.0), pytest.approx(464.0)],
        ("heavy_truck", "NOx"): [pytest.approx(1.635), pytest.approx(10.0), pytest.approx(163.5)]}
    assert all(float(row[2]) == 0.0 and row[5] == "" for row in by_class if row[0] == "unclassified")
    assert summary["unclassified_vehicle_types"] == []
    by_type = (stage_dir / "emissions_vehicle_km_by_type.csv").read_text().splitlines()
    assert by_type[0] == "vehicle_type,vehicle_group,hbefa_category,vehicle_class,vehicle_km_sample,vehicle_km_scaled"
    assert "heavy_truck,average_table_by_choice,HEAVY_GOODS_VEHICLE,heavy_truck,1.0,10.0" in by_type
    assert "Bus,excluded,NON_HBEFA_VEHICLE,,0.0,0.0" in by_type


def _matched_by_the_tool(name, folder):
    """The files ``ApplicationUtils.matchInput(name, folder)`` may return (its last pattern, pinned jar).

    Java takes the FIRST hit in directory order, so more than one hit is a defect.
    """
    pattern = re.compile(r".+[a-zA-Z0-9_.\-]*(_|\.)" + name + ".+")
    return [path.name for path in folder.iterdir() if pattern.fullmatch(path.name)]


def test_a_run_with_speed_changes_and_turn_lanes_is_priced_with_the_speeds_of_the_run(tmp_path, fake_tool, monkeypatch):
    """Regression for the three aborts on today's network (run manifest emissions-network-changes-1pct-2027-01-01).

    Defects caught: the config of the view names files the view lacks; a file name the tool takes for the
    network or the events; a car driving 30 km/h in a 30 km/h period measured against the free speed of the
    day (MATSim's tool reads ``Link.getFreespeed()`` without a time); the abort on a car that parks on a link
    with turn lanes; results on link ids the run does not know.
    """
    pipeline = _Pipeline(tmp_path)
    write_road_changes(pipeline.archive)
    before = {p.name: p.read_bytes() for p in pipeline.archive.iterdir()}
    driven_in_the_run = vehicle_km.vehicle_km_by_type(pipeline.archive)
    pipeline.run(hbefa_stage)
    inputs = pipeline.run(inputs_stage)
    view = pipeline.root / STAGE_NAMES[inputs_stage] / inputs["view_path"]

    # Every file the config names is in the view, and no name can be mistaken for another input.
    config = (view / "output_config.xml").read_text(encoding="utf-8")
    for parameter, archived in (("inputChangeEventsFile", "output_change_events.xml.gz"),
                                ("laneDefinitionsFile", "output_lanes.xml.gz")):
        named = re.search(f'name="{parameter}" value="([^"]+)"', config).group(1)
        assert (view / named).read_bytes() == before[archived]
    assert 'name="timeVariantNetwork" value="true"' in config and 'name="useLanes" value="true"' in config
    for name in ("network", "events", "vehicles", "transitVehicles", "transitSchedule"):
        assert _matched_by_the_tool(name, view) == [f"output_{name}.xml.gz"]

    # The link gets a twin with the lowered speed; only the drive that ENTERED in the period moves to it.
    (twin, run_link), = inputs["speed_period_links"].items()
    assert run_link == "1"
    with gzip.open(view / "output_network.xml.gz", "rt", encoding="utf-8") as handle:
        network = handle.read()
    speeds = dict(re.findall(r'<link id="([^"]+)".* freespeed="([^"]+)"', network))
    assert {link: float(speed) for link, speed in speeds.items()} == {
        "1": 13.9, twin: pytest.approx(30.0 / 3.6), "2": 8.33, "3": 20.0}
    assert network.count('name="hbefa_road_type"') == 4
    with gzip.open(view / "output_events.xml.gz", "rt", encoding="utf-8") as handle:
        moved = handle.read().splitlines()
    with gzip.open(pipeline.archive / "output_events.xml.gz", "rt", encoding="utf-8") as handle:
        original = handle.read().splitlines()
    changed = [(old, new) for old, new in zip(original, moved) if old != new]
    assert len(original) == len(moved) and [float(re.search('time="([^"]+)"', old)[1]) for old, _ in changed] == [
        79200.0, 79320.0]
    assert all(new == old.replace('link="1" vehicle="v_default"', f'link="{twin}" vehicle="v_default"')
               for old, new in changed)
    assert vehicle_km.vehicle_km_by_type(view) == driven_in_the_run
    assert {p.name: p.read_bytes() for p in pipeline.archive.iterdir()} == before

    # The one average speed above the free speed is the parking car; the tool may cap it.
    assert 'name="handleHighAverageSpeeds" value="true"' in config
    speeds_report = pipeline.report(inputs_stage, inputs["report_path"])["run_speeds"]
    assert speeds_report["link_entries"] == 4
    assert speeds_report["link_entries_in_speed_periods"] == 1
    assert speeds_report["meters_in_speed_periods"] == 1000.0
    assert speeds_report["capped_arrivals_on_lane_links"] == 1
    assert speeds_report["other_speeds_above_free_speed"] == 0
    # The setting is false, the tool caps nevertheless: the report says so.
    assert speeds_report["tool_caps_high_average_speeds"] is True
    # A tertiary road keeps URB/Local/50 at 30 km/h (class minimum): this twin differs in the free speed only.
    assert speeds_report["twin_links_with_the_road_type_of_their_link"] == 1
    assert speeds_report["link_entries_on_twins_with_the_road_type_of_their_link"] == 1

    # The tool answers on the links of the view; the result is on the links of the run.
    tool = eqasim.run

    def tool_with_twin(context, command, arguments):
        tool(context, command, arguments)
        (Path(context.path()) / "emissions_per_link.csv").write_text(
            f"linkId,CO,NOx\n{twin},8000.0,7000.5\n1,1000.0,400.0001\n2,7000.0,5600.0\n", encoding="utf-8")

    monkeypatch.setattr(eqasim, "run", tool_with_twin)
    events = pipeline.run(events_stage)
    per_link = (pipeline.root / STAGE_NAMES[events_stage] / events["files"]["per_link"]).read_text(encoding="utf-8")
    rows = {row.split(",")[0]: [float(value) for value in row.split(",")[1:]] for row in per_link.splitlines()[1:]}
    assert rows == {"1": [9000.0, 7400.5001], "2": [7000.0, 5600.0]}
    pipeline.run(summary_stage)
    assert pipeline.report(summary_stage, "emissions_summary_report.json")["run_speeds"] == speeds_report


def test_a_speed_rise_on_a_link_with_turn_lanes_is_capped_not_refused(tmp_path):
    """The simulation reads the free speed again at every lane: who crosses 30:00 (108000 s) ends faster."""
    # 1000 m in 113 s = 31.9 km/h: above the 30 km/h of the entry, below the 50 km/h from 30:00 on.
    pipeline = _Pipeline(tmp_path)
    write_road_changes(pipeline.archive, drives=[(107950.0, "1", "v_petrol", 108063.0, False)], lane_link="1")
    pipeline.run(hbefa_stage)
    inputs = pipeline.run(inputs_stage)
    report = pipeline.report(inputs_stage, inputs["report_path"])["run_speeds"]
    assert report["capped_drives_over_a_speed_rise_on_lane_links"] == 1
    assert report["capped_arrivals_on_lane_links"] == 0 and report["tool_caps_high_average_speeds"] is True


def test_average_speed_warns_when_a_twin_changes_nothing(tmp_path, caplog):
    """``AverageSpeed`` looks at the road type only, so a twin with the road type of its link has no effect."""
    archive = write_archive(tmp_path / "output")
    write_road_changes(archive)
    for method, warns in (("StopAndGoFraction", False), ("AverageSpeed", True)):
        caplog.clear()
        with caplog.at_level("WARNING", logger="braunschweig.emissions.view"):
            emissions_view.build_emissions_view(archive, tmp_path / method, emissions_view.EmissionsViewSettings(
                tables=dict.fromkeys(emissions_view.TABLE_KEYS, "table.csv"), lookup_behavior="directlyTryAverageTable",
                consistency_check_level="none", computation_method=method, handle_high_average_speeds=False),
                road_types.RoadTypeTagger(frozenset({"car"}), "URB/Local/50", 0.0))
        assert any("AverageSpeed" in record.getMessage() for record in caplog.records) is warns


@pytest.mark.parametrize("drive, message", [
    # 1000 m in 60 s are 60 km/h: possible in the day, not in the 30 km/h period.
    ((80000.0, "1", "v_petrol", 80060.0, False), "above the free speed"),
    # Driving THROUGH a link with turn lanes too fast, without a speed change on the way, is no artefact.
    ((100.0, "2", "v_petrol", 110.0, False), "above the free speed"),
])
def test_an_unexplained_speed_above_the_free_speed_stops_before_the_tool(tmp_path, drive, message):
    pipeline = _Pipeline(tmp_path)
    write_road_changes(pipeline.archive, drives=[drive])
    pipeline.run(hbefa_stage)
    with pytest.raises(ValueError, match=message):
        pipeline.run(inputs_stage)


def test_a_relative_speed_change_is_refused(tmp_path):
    pipeline = _Pipeline(tmp_path)
    write_road_changes(pipeline.archive, change_type="scaleFactor")
    pipeline.run(hbefa_stage)
    with pytest.raises(ValueError, match="scaleFactor"):
        pipeline.run(inputs_stage)


def test_the_cordon_cold_starts_are_taken_out_of_every_tool_file(tmp_path, fake_tool):
    """ADR-0209 B9 on the synthetic archive (expected values by hand, factors of
    tests/emissions_tables.distinct_cold_factor, sample 0.1 so every value x 10).

    Defects caught: a wrong parking class (class 12 gives 123, not 133), the second part on the
    departure link instead of the link where 1 km is passed, the strict '> 1000 m' read as '>=', a later
    departure after 'outside' or an inside first departure taken out, a missed 1 / sample size, a per-link
    file that no longer adds up to the corrected day total, and the OFF path changing any output.

    Cordon departures: X (default_car, pass. car average: 0-1km >12h = 433 CO, 433.5 NOx; left length
    500 m, no second part) on link 2; F (heavy_truck, HGV average: 733 / 733.5 on link 1; left 1000 m after
    link 1 is not more than 1 km, 1500 m after link 2: second part 736 - 733 = 3 on link 2).
    """
    pipeline = _Pipeline(tmp_path)
    for stage in (hbefa_stage, inputs_stage, events_stage):
        pipeline.run(stage)

    result = pipeline.run(summary_stage)

    stage_dir = pipeline.root / STAGE_NAMES[summary_stage]
    assert result["files"]["per_link"] == "emissions_per_link_cordon_corrected.csv"
    # Link 1: 9000 - 7330 CO, 7400 - 7335 NOx; link 2: 7000 - 30 - 4330 CO, 5600 - 30 - 4335 NOx.
    per_link = (stage_dir / result["files"]["per_link"]).read_text(encoding="utf-8").splitlines()
    assert per_link[0] == "linkId,CO,NOx"
    assert [[float(value) for value in line.split(",")] for line in per_link[1:]] == [
        [1, pytest.approx(1670.0), pytest.approx(65.0)], [2, pytest.approx(2640.0), pytest.approx(1235.0)]]
    per_type = (stage_dir / result["files"]["per_vehicle_type"]).read_text(encoding="utf-8").splitlines()
    assert {tuple(line.split(",")[:2]): float(line.split(",")[2]) for line in per_type[1:]} == {
        ("car_petrol", "CO"): 3000.0, ("default_car", "CO"): pytest.approx(1670.0),
        ("heavy_truck", "CO"): pytest.approx(4640.0), ("car_petrol", "NOx"): 1000.0,
        ("default_car", "NOx"): pytest.approx(665.0), ("heavy_truck", "NOx"): pytest.approx(1635.0)}
    nitrogen = result["summary"]["pollutants"]["NOx"]
    assert nitrogen["total_kg"] == pytest.approx(3.3) and nitrogen["before_24h_kg"] == pytest.approx(1.3)
    report = pipeline.report(summary_stage, "cordon_cold_starts_report.json")
    assert report["departures"]["first_departures_by_class"] == {
        "first_from_cordon_activity": 1, "first_freight_cordon": 1, "first_freight_inside": 0,
        "first_freight_without_trip_type": 0, "first_other_activity": 1, "first_without_preceding_activity": 0}
    assert report["departures"]["later_departures_after_cordon_activity_unchanged"] == 1
    counts = report["pricing"]["counts"]
    assert counts["with_second_part"] == 1 and counts["missing_routes"] == 0
    assert counts["route_length_mismatches"] == 0 and counts["second_part_after_day_end"] == 0
    assert report["pricing"]["lookup_levels_by_type"]["heavy_truck"] == {"average_table": ["CO", "NOx"]}
    assert report["subtracted_by_group_kg"]["first_freight_cordon"] == {
        "CO": pytest.approx(7.36), "NOx": pytest.approx(7.365)}
    summary_report = pipeline.report(summary_stage, "emissions_summary_report.json")
    assert summary_report["cordon_cold_start_correction"]["uncorrected_pollutants"]["CO"]["total_kg"] == \
        pytest.approx(21.0)
    # The tool's own files are not touched.
    events_dir = pipeline.root / STAGE_NAMES[events_stage]
    assert (events_dir / "emissions_per_link.csv").read_text().startswith("linkId,CO,NOx\n1,9000.0,7400.0")

    # OFF: no correction file, no extra column or report key, the tool's totals.
    off = _Pipeline(tmp_path / "off", **{summary_stage.KEY_CORDON_CORRECTION: False})
    for stage in (hbefa_stage, inputs_stage, events_stage):
        off.run(stage)
    off_result = off.run(summary_stage)
    off_dir = off.root / STAGE_NAMES[summary_stage]
    assert sorted(path.name for path in off_dir.iterdir()) == [
        "emissions_by_pollutant.csv", "emissions_by_vehicle_class.csv", "emissions_by_vehicle_group.csv",
        "emissions_summary_report.json", "emissions_vehicle_km_by_type.csv"]
    assert off_result["files"] == {"by_pollutant": "emissions_by_pollutant.csv",
                                   "by_vehicle_group": "emissions_by_vehicle_group.csv",
                                   "by_vehicle_class": "emissions_by_vehicle_class.csv",
                                   "vehicle_km_by_type": "emissions_vehicle_km_by_type.csv"}
    assert "cordon_cold_start_correction" not in off.report(summary_stage, "emissions_summary_report.json")
    assert off_result["summary"]["pollutants"]["CO"]["total_kg"] == pytest.approx(21.0)
    assert (off_dir / "emissions_by_pollutant.csv").read_text().splitlines()[0].endswith("unit_per_vehicle_km")


def test_the_cordon_subtraction_follows_the_contrib_on_long_and_late_routes():
    """Unit check of the placement rules the synthetic chain cannot reach: a start link longer than
    1 km (second part on the start link, at the departure), a crossing after 24:00 (per type only), a
    first part after 24:00, a missing route above the allowed share, an excluded type."""
    lengths = {"s": 1200.0, "a": 600.0, "b": 600.0, "e": 100.0}
    entries = {"t": {"excluded": False}, "passenger": {"excluded": True}}
    factors = {"t": {"part_1": {"CO": 10.0}, "part_2": {"CO": -2.0}}}
    vehicle_types = {"v1": "t", "v2": "t", "v3": "t", "vp": "passenger"}

    def departure(vehicle, seconds, start="s", end="e", distance=1300.0):
        return cordon.CordonDeparture(cordon.GROUP_CAR, vehicle, vehicle, str(seconds), seconds, start, end, distance)

    departures = [departure("v1", 1000.0, distance=700.0), departure("v2", 86000.0, start="a", distance=700.0),
                  departure("v3", 90000.0, distance=100.0), departure("vp", 10.0)]
    routes = {("v1", "1000.0", "s"): cordon.Route(("s", "a", "e"), 700.0, 70.0),
              # a 600 -> b 1200 m: crossing at 86000 + 1000 x (1200 - 600) / 700 s, after 24:00.
              ("v2", "86000.0", "a"): cordon.Route(("a", "b", "e"), 700.0, 1000.0),
              ("v3", "90000.0", "s"): cordon.Route(("s", "e"), 100.0, 10.0)}

    result = cordon.compute_subtraction(departures, routes, lengths, vehicle_types, entries, factors, 0.5)

    # Scaled x 2: v1 20 on s and -4 on s (start link 1200 m > 1 km); v2 20 on a, -4 after 24:00; v3 all after.
    assert result["per_link"] == {("s", "CO"): pytest.approx(16.0), ("a", "CO"): pytest.approx(20.0)}
    assert result["before_day_end"] == {"CO": pytest.approx(36.0)}
    assert result["per_vehicle_type"] == {("t", "CO"): pytest.approx(3 * 20.0 - 3 * 4.0)}
    counts = result["counts"]
    assert counts["second_part_on_start_link"] == 2 and counts["second_part_after_day_end"] == 2
    assert counts["first_part_after_day_end"] == 1 and counts["excluded_type_departures"] == 1
    with pytest.raises(ValueError, match="no link route"):
        cordon.compute_subtraction(departures, {}, lengths, vehicle_types, entries, factors, 0.5)
    # A route that does not belong to its leg (leg 1 km longer than the route) is counted, never trusted silently.
    stray = [departure("v1", 1000.0, distance=1700.0)]
    with pytest.raises(ValueError, match="do not belong to these legs"):
        cordon.compute_subtraction(stray, routes, lengths, vehicle_types, entries, factors, 0.5)


def test_a_fleet_type_below_the_detailed_table_stops_the_chain_before_the_tool(tmp_path, fake_tool):
    pipeline = _Pipeline(tmp_path, with_diesel=True)
    pipeline.run(hbefa_stage)

    with pytest.raises(ValueError, match=r"car_diesel.*do not match the table's keys"):
        pipeline.run(inputs_stage)

    # The refused run leaves its counts on disk: 1 of 2 fleet types on the fallback.
    lookups = pipeline.report(inputs_stage, inputs_stage.REPORT_FILE_NAME)["lookups"]
    assert lookups["fallback_types"] == ["car_diesel"] and lookups["fallback_type_share"] == 0.5
    assert fake_tool["calls"] == []
    # Accepted on purpose, the chain runs and the summary carries the fallback share by vehicle-km:
    # the diesel car does not drive, so 0 of 2.5 fleet vehicle-km.
    accepted = _Pipeline(tmp_path / "accepted", with_diesel=True,
                         **{inputs_stage.KEY_MAX_TYPE_FALLBACK: 0.5})
    for stage in (hbefa_stage, inputs_stage, events_stage, summary_stage):
        result = accepted.run(stage)
    assert result["summary"]["fallback_vehicle_km_share"] == 0.0
    assert result["summary"]["fleet_vehicle_km_sample"] == pytest.approx(2.5)


def test_the_inputs_stage_refuses_a_missing_archive_and_an_unnamed_method(tmp_path):
    recording = _Recording()
    inputs_stage.configure(recording)
    # No default while the method choice is open: a run has to name the method it used.
    assert recording.declared[inputs_stage.KEY_COMPUTATION_METHOD] == ()
    assert recording.declared["output_path"] == () and "braunschweig.data.hbefa" in recording.stages

    pipeline = _Pipeline(tmp_path, **{inputs_stage.KEY_COMPUTATION_METHOD: None})
    pipeline.run(hbefa_stage)
    with pytest.raises(ValueError, match="emissions_computation_method=None"):
        pipeline.run(inputs_stage)

    pipeline.values[inputs_stage.KEY_COMPUTATION_METHOD] = "AverageSpeed"
    pipeline.values["output_path"] = str(tmp_path / "nowhere")
    with pytest.raises(RuntimeError, match="no MATSim output archive"):
        pipeline.run(inputs_stage)


def test_the_inputs_token_follows_the_archive_and_the_committed_tables(tmp_path):
    pipeline = _Pipeline(tmp_path)

    token = inputs_stage.validate(pipeline)

    assert token == inputs_stage.validate(pipeline)
    assert set(token["files"]) == {
        "vehicle_type_rules.csv", "technology_names.csv", "osm_hbefa_road_classes.csv"}
    assert token["archive"]["events_size_bytes"] == (pipeline.archive / "output_events.xml.gz").stat().st_size
    # A new simulation under the same output path: the archive info changes, so does the token.
    (pipeline.archive / "ARCHIVE_INFO.json").write_text('{"created": "later"}', encoding="utf-8")
    assert inputs_stage.validate(pipeline)["archive"] != token["archive"]
    pipeline.values["output_path"] = str(tmp_path / "nowhere")
    assert inputs_stage.validate(pipeline)["archive"] is None


def test_the_events_stage_refuses_a_silent_tool_and_a_wrong_sample_size(tmp_path, fake_tool):
    pipeline = _Pipeline(tmp_path)
    pipeline.run(hbefa_stage)
    pipeline.run(inputs_stage)

    fake_tool["write"] = False
    with pytest.raises(RuntimeError, match="without writing emissions_total.csv"):
        pipeline.run(events_stage)
    pipeline.values["sampling_rate"] = 10
    with pytest.raises(ValueError, match="sampling_rate=10"):
        pipeline.run(events_stage)
    # The archive was simulated at 0.1 (its eqasim module; the simwrapper module says 1.0): a config
    # that names another rate would scale every output by the wrong factor.
    assert len(fake_tool["calls"]) == 1
    pipeline.values["sampling_rate"] = 0.25
    with pytest.raises(ValueError, match=r"sampling_rate=0\.25.*simulated with 0\.1"):
        pipeline.run(events_stage)
    assert len(fake_tool["calls"]) == 1


def test_a_jar_with_another_road_type_mapping_stops_before_the_tool(tmp_path, fake_tool):
    """The view's road types come from the port, which is proven equal to ONE version of the
    contrib's OsmHbefaMapping: a jar with a changed or missing class file must not be run."""
    pipeline = _Pipeline(tmp_path)
    pipeline.run(hbefa_stage)
    pipeline.run(inputs_stage)
    mapping, _, network_utils = road_type_proof.PROVEN_CLASS_FILES

    write_jar(pipeline.jar, changed=(mapping,))
    with pytest.raises(road_type_proof.UnprovenRoadTypeMapping, match=r"differs in .*OsmHbefaMapping\.class"):
        pipeline.run(events_stage)
    write_jar(pipeline.jar, left_out=(network_utils,))
    with pytest.raises(road_type_proof.UnprovenRoadTypeMapping, match=r"not in the jar: .*NetworkUtils\.class"):
        pipeline.run(events_stage)
    assert fake_tool["calls"] == []

    write_jar(pipeline.jar)
    pipeline.run(events_stage)
    assert len(fake_tool["calls"]) == 1
    proof = pipeline.report(events_stage, events_stage.REPORT_FILE_NAME)["road_type_proof"]
    assert proof["run_manifest"] == "test-proof"
    assert set(proof["class_sha256"]) == set(road_type_proof.PROVEN_CLASS_FILES)


def test_an_archive_that_does_not_name_its_sample_size_stops_before_the_tool(tmp_path, fake_tool):
    pipeline = _Pipeline(tmp_path, archive_sample_size=None)
    pipeline.run(hbefa_stage)
    assert pipeline.run(inputs_stage)["archive_sample_size"] is None

    with pytest.raises(ValueError, match="does not name the sample size"):
        pipeline.run(events_stage)
    assert fake_tool["calls"] == []


def test_the_tool_gets_absolute_paths_for_a_relative_working_directory(tmp_path, fake_tool, monkeypatch):
    # The Java call runs with the stage directory as working directory: a relative view path
    # would be looked up below it.
    monkeypatch.chdir(tmp_path)
    pipeline = _Pipeline(tmp_path)
    pipeline.root = Path("cache")
    pipeline.run(hbefa_stage)
    pipeline.run(inputs_stage)

    pipeline.run(events_stage)

    (_, arguments), = fake_tool["calls"]
    view = tmp_path / "cache" / STAGE_NAMES[inputs_stage] / "view"
    assert arguments[:4] == ["--input", str(view), "--config", str(view / "output_config.xml")]


@pytest.mark.parametrize("key, value", [
    (inputs_stage.KEY_HANDLE_HIGH_SPEEDS, "false"),
    (inputs_stage.KEY_COORDINATE_SYSTEM, ""),
    (inputs_stage.KEY_FALLBACK_ROAD_TYPE, None),
])
def test_a_setting_of_the_wrong_type_is_refused_by_its_key(tmp_path, key, value):
    pipeline = _Pipeline(tmp_path, **{key: value})

    with pytest.raises(ValueError, match=key):
        inputs_stage.read_settings(pipeline)


# --- braunschweig.emissions.vehicle_link_events (#692): optional, off by default ---------------------


@pytest.fixture
def fake_events_tool(monkeypatch, fake_tool):
    """Fake RunComputeEmissionsEvents: it reads the run's events from its output directory and
    writes the emission events file there, as the measured tool does."""
    seen = {"calls": [], "write": True}

    def fake_run(context, command, arguments):
        out = Path(context.path())
        seen["calls"].append((command, list(arguments), (out / "output_events.xml.gz").read_bytes()))
        if seen["write"]:
            (out / "output_emissions_events.xml.gz").write_bytes(gzip.compress(b"<events/>"))

    monkeypatch.setattr(eqasim, "run", fake_run)
    return seen


def test_the_vehicle_link_events_stage_runs_the_tool_on_the_view_into_its_own_folder(tmp_path, fake_events_tool):
    """Defects: the tool reading the archived run's inputs (plans, original network) instead of the
    view, writing into the read-only archive, a relative path resolved below the Java working
    directory, or a silent run that wrote nothing."""
    pipeline = _Pipeline(tmp_path)
    pipeline.run(hbefa_stage)
    inputs = pipeline.run(inputs_stage)
    view = pipeline.root / STAGE_NAMES[inputs_stage] / inputs["view_path"]
    stage_dir = pipeline.root / STAGE_NAMES[vehicle_link_events_stage]
    # A jar without the tool stops before Java runs (it would fail only inside the JVM).
    with pytest.raises(RuntimeError, match=r"does not hold org\.eqasim\.core\.components\.emissions\.RunComputeEmissionsEvents"):
        pipeline.run(vehicle_link_events_stage)
    assert fake_events_tool["calls"] == []
    with zipfile.ZipFile(pipeline.jar, "a") as jar:
        jar.writestr(vehicle_link_events_stage.TOOL_CLASS_FILE, b"tool")

    result = pipeline.run(vehicle_link_events_stage)

    (command, arguments, events_seen), = fake_events_tool["calls"]
    assert command == "org.eqasim.core.components.emissions.RunComputeEmissionsEvents"
    assert events_seen == (pipeline.archive / "output_events.xml.gz").read_bytes()
    expected = ["--config-path", str(view / "output_config.xml")]
    for kind, option in vehicle_link_events_stage.TABLE_ARGUMENTS.items():
        if kind in inputs["tables"]:
            expected += [option, os.path.abspath(inputs["tables"][kind]["path"])]
    expected += [
        f"--config:controller.outputDirectory={stage_dir}",
        f"--config:network.inputNetworkFile={view / 'output_network.xml.gz'}",
        f"--config:vehicles.vehiclesFile={view / 'output_vehicles.xml.gz'}",
        f"--config:transit.transitScheduleFile={view / 'output_transitSchedule.xml.gz'}",
        f"--config:transit.vehiclesFile={view / 'output_transitVehicles.xml.gz'}",
        "--config:plans.inputPlansFile=null",
        "--config:facilities.inputFacilitiesFile=null",
    ]
    assert arguments == expected
    assert {"cold_average", "warm_average"} <= set(inputs["tables"])
    assert result == {"events_path": "output_emissions_events.xml.gz",
                      "report_path": "vehicle_link_events_report.json", "archive_sample_size": SAMPLE_SIZE}
    report = pipeline.report(vehicle_link_events_stage, result["report_path"])
    assert report["archive_sample_size"] == SAMPLE_SIZE and report["port_road_type_fallback_links"] == 0
    # Traceability: the settings that decide every value, and the identity of the tool that wrote the file.
    assert report["settings"]["computation_method"] == "StopAndGoFraction"
    assert report["tool_fixed_settings"] == {
        "lookup_behavior": "tryDetailedThenTechnologyAverageThenAverageTable", "consistency_check": "consistent"}
    assert report["tool_identity"]["tool_class_sha256"] == {
        vehicle_link_events_stage.TOOL_CLASS_FILE: hashlib.sha256(b"tool").hexdigest()}
    assert report["tool_identity"]["jar_sha256"] == hashlib.sha256(pipeline.jar.read_bytes()).hexdigest()
    assert report["output_size_bytes"] > 0 and report["road_type_proof"]["run_manifest"] == "test-proof"
    assert "output_emissions_events.xml.gz" not in {path.name for path in pipeline.archive.iterdir()}

    # A rerun replaces the files of the earlier execution; a tool that writes nothing is refused.
    fake_events_tool["write"] = False
    with pytest.raises(RuntimeError, match="without writing output_emissions_events.xml.gz"):
        pipeline.run(vehicle_link_events_stage)
    assert len(fake_events_tool["calls"]) == 2
    # The tool fixes the lookup in code: a configured average-only lookup would be overridden silently.
    pipeline.results[STAGE_NAMES[inputs_stage]]["settings"]["lookup_behavior"] = "directlyTryAverageTable"
    with pytest.raises(ValueError, match="lookup_behavior='directlyTryAverageTable' is configured"):
        pipeline.run(vehicle_link_events_stage)
    assert len(fake_events_tool["calls"]) == 2


def test_the_vehicle_link_events_stage_is_off_unless_named():
    """OFF path: no production config runs the stage or its only consumer chain, the immission stages (ADR-0297),
    so leaving it out changes no stage hash and no output (ADR-0209). A structural lint, because the OFF path
    of an optional stage is exactly 'nothing references it'."""
    root = Path(__file__).resolve().parents[1]
    name = "braunschweig.emissions.vehicle_link_events"
    for config in [root / "configs" / "base_bs.yml", *sorted((root / "configs" / "overlays").glob("*.yml"))]:
        text = config.read_text(encoding="utf-8")
        assert name not in text and "braunschweig.immission" not in text, config
    dependants = [path for path in (root / "braunschweig").rglob("*.py")
                  if path.name != "vehicle_link_events.py" and name in path.read_text(encoding="utf-8")]
    assert {path.parent.name for path in dependants} == {"immission"}


def test_cordon_cold_start_factors_follow_the_lookup_order_per_component(tmp_path):
    """The chain's cordon vehicles are both average-table types; this prices fleet types. Defects: the
    detailed table's factor column or attribute order read wrong, the HBEFA 3 rewrite step skipped, or one
    level used for all components of a type. Petrol tables hold CO only, so NOx falls to the average table.
    Hand values (tests/emissions_tables.distinct_cold_factor, class 13): detailed petrol CO 133 / 136,
    pass. car average NOx 433.5 / 436.5."""
    tables = write_tables(tmp_path, distinct_cold=True, petrol_components=("CO",), petrol_cold_components=("CO",))
    petrol = {"type_id": "car_petrol", "category": "PASSENGER_CAR", "technology": "petrol (4S)",
              "size_class": "not specified", "emissions_concept": "PC P Euro-6", "excluded": False}
    # HBEFA 3 spelling: only the rewrite (size 'not specified', concept 'PC P Euro-6') reaches the detailed row.
    hbefa3 = dict(petrol, type_id="car_hbefa3", size_class="medium", emissions_concept="PC-P-Euro-6")

    factors = cordon.cold_start_factors(tables, [petrol, hbefa3], "tryDetailedThenTechnologyAverageThenAverageTable")

    for type_id, level in (("car_petrol", "detailed"), ("car_hbefa3", "detailed_hbefa3_rewrite")):
        assert factors[type_id]["part_1"] == {"CO": 133.0, "NOx": 433.5}, type_id
        assert factors[type_id]["part_2"] == {"CO": 3.0, "NOx": 3.0}, type_id
        assert factors[type_id]["levels"] == {level: ["CO"], "average_table": ["NOx"]}, type_id
    # No diesel row in the cold detailed table: without the later levels the tool would stop.
    diesel = dict(petrol, type_id="car_diesel", technology="diesel", emissions_concept="PC D Euro-6")
    with pytest.raises(ValueError, match="car_diesel.*no cold-start factor"):
        cordon.cold_start_factors(tables, [diesel], "onlyTryDetailedElseAbort")


def test_the_corrected_per_link_file_keeps_the_tool_precision(tmp_path):
    """Regression (results page #842, 2026-12-19): the tool writes per-link values with four decimals, so
    subtracting a cordon start at full precision from a link that held nothing else left residues such as
    -4.1e-05 g CO2 on a few links. Rounded to the tool's precision they are zero, and counted; a real negative
    (HBEFA's negative NOx cold excess) is kept."""
    source = tmp_path / "per_link.csv"
    source.write_text("linkId,CO2_rep,NOx\n7,0.1234,0.0100\n8,5.0,1.0\n", encoding="utf-8")
    target = tmp_path / "corrected.csv"
    subtraction = {("7", "CO2_rep"): 0.123441, ("7", "NOx"): 0.0412, ("8", "CO2_rep"): 1.0}

    report = cordon.write_corrected_per_link(source, target, subtraction, 0.05)

    assert target.read_text(encoding="utf-8").splitlines() == ["linkId,CO2_rep,NOx", "7,0.0,-0.0312", "8,4.0,1.0"]
    assert report["CO2_rep"]["residues_rounded_to_zero"] == 1 and report["CO2_rep"]["negative_links"] == 0
    assert report["NOx"]["negative_links"] == 1 and report["NOx"]["negative_sum"] == pytest.approx(-0.0312)
