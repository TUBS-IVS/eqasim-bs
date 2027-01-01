"""Indicator catalogue and post-run indicator stages (UCFL MOB-03..07).

Expected values are hand-computed from the synthetic archive described in
``tests/indicators_archive.py`` (sample size 0.5, so totals are scaled by 2).
"""
from __future__ import annotations

import copy
import gzip
import io
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from braunschweig.emissions import totals as emission_totals
from braunschweig.indicators import aggregate as aggregate_module
from braunschweig.indicators import behaviour as behaviour_module
from braunschweig.indicators import catalogue as catalogue_module
from braunschweig.indicators import climate as climate_stage
from braunschweig.indicators import compute as compute_stage
from braunschweig.indicators import groups as groups_module
from braunschweig.indicators import relations as relations_module
from braunschweig.indicators import traffic
from tests import indicators_archive
from tests.emissions_archive import write_archive, write_car_events


class _Context:
    def __init__(self, tmp_path, values, stages):
        self.tmp_path, self.values, self.stages = tmp_path, values, stages

    def config(self, key, *default):
        return self.values[key]

    def stage(self, name):
        return self.stages[name]

    def path(self, name=None):
        # One folder per stage, as in synpp: the own stage directory is "stage".
        folder = self.tmp_path / ("stage" if name is None else name)
        folder.mkdir(exist_ok=True)
        return str(folder)


def _run_compute(tmp_path, **settings):
    values = dict(compute_stage.DEFAULTS, output_path=str(tmp_path / "output"), **settings)
    stages = {compute_stage.MUNICIPALITIES_STAGE: indicators_archive.municipalities(),
              compute_stage.REGIOSTAR_STAGE: indicators_archive.regiostar()}
    context = _Context(tmp_path, values, stages)
    result = compute_stage.execute(context)
    stage_dir = tmp_path / "stage"
    long = pd.read_csv(stage_dir / compute_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    report = json.loads((stage_dir / compute_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    link_zones = pd.read_csv(stage_dir / result["link_zones_path"], dtype=str, keep_default_na=False)
    zone_areas = pd.read_csv(stage_dir / result["zone_areas_path"], dtype={"zone_id": str})
    return result, long, report, link_zones, zone_areas


@pytest.fixture(scope="module")
def computed(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("indicators")
    indicators_archive.write_archive(tmp_path / "output")
    return _run_compute(tmp_path)


def _value(long, indicator, qualifier="", system="study_area", zone="study_area", dimension="all", group="all"):
    rows = long[(long["indicator_id"] == indicator) & (long["qualifier"] == qualifier)
                & (long["zone_system"] == system) & (long["zone_id"] == zone)
                & (long["group_dimension"] == dimension) & (long["group_value"] == group)]
    assert len(rows) == 1, (indicator, qualifier, system, zone, len(rows))
    return float(rows["value"].iloc[0])


def test_the_compute_stage_reproduces_the_hand_computed_indicators(computed):
    result, long, report, link_zones, zone_areas = computed
    expected = {
        ("MB01", ""): 4 / 3, ("MB02", ""): 200 / 3, ("MB03", "car"): 50.0, ("MB03", "walk"): 50.0,
        ("MB04", "car"): 2000 / 22, ("MB05", ""): 22 / 3, ("MB06", ""): 70 / 3, ("MB07", ""): 10.0,
        ("MB08", ""): 20.0, ("MB10", ""): 100 / 3, ("MB11", ""): 100 / 3, ("MB17", ""): 20 / 3,
        ("MB13", "car"): 10.0, ("MB14", "car"): 30.0,
        ("US01", ""): 3.0, ("US07", ""): 200 / 3, ("US07", "detour"): 200 / 3, ("US12", ""): 2.0,
        ("TS01", "car"): 8.0, ("TS01", "truck"): 2.0, ("TS02", "bus"): 4.5,
        ("TS05", "HO.3_access_nodes"): 2.0, ("TS05", "AC.1_any_peak_window"): 2.0,
        ("TS05", "AC.1_all_peak_windows"): 0.0,
        ("MB16", "individual_motorised"): 4.0, ("MB16", "walking"): 4.0, ("MB16", "public_transport"): 0.0,
        ("CI11", ""): 100.0, ("CI11", "bev"): 100.0, ("CI12", ""): 0.0,
        ("CI13", "zev/none"): 2.0, ("CI13", "petrol_incl_hev/euro_5_6c"): 2.0,
        # MB18: p1 drives at 08 and 17, p2 walks at 10 and 11 (scaled by 2); every other hour of the day is 0.
        ("MB18", "car/08"): 2.0, ("MB18", "car/17"): 2.0, ("MB18", "walk/10"): 2.0, ("MB18", "walk/11"): 2.0,
        ("MB18", "car/09"): 0.0, ("MB18", "other/00"): 0.0, ("MB18", "pt/23"): 0.0,
    }
    for (indicator, qualifier), value in expected.items():
        assert _value(long, indicator, qualifier) == pytest.approx(value), (indicator, qualifier)
    # Zones: two residents (scaled 4) in municipality A of 1 km2, one (scaled 2) in B.
    assert _value(long, "US01", system="gemeinde", zone="03101000") == pytest.approx(4.0)
    assert _value(long, "US01", system="kreis", zone="03151") == pytest.approx(2.0)
    assert _value(long, "TS01", "car", system="gemeinde", zone="03101000") == pytest.approx(8.0)
    # Person groups: p1 and p2 share one household and so one income quintile.
    p1_p2_quintile = long[(long["indicator_id"] == "MB01") & (long["zone_system"] == "study_area")
                          & (long["group_dimension"] == "income_quintile") & (long["value"] > 0)]
    assert len(p1_p2_quintile) == 1 and p1_p2_quintile["value"].iloc[0] == pytest.approx(2.0)
    # Report: residents, the non-residents left out, nothing unassigned, coverage complete.
    assert report["counts"]["persons_in_archive"] == 5 and report["counts"]["residents"] == 3
    # Regression: an immobile resident has no activity row; it must still count (home from the plan).
    assert report["counts"]["homes_from_plan_first_activity"] == 1 and report["counts"]["residents_without_home"] == 0
    assert report["counts"]["resident homes_outside_municipalities"] == 0
    assert report["counts"]["access_nodes"] == 2
    # Territorial: the motorway link outside both municipalities reaches no total and no row.
    assert report["counts"]["links_outside_municipalities"] == 1
    assert not ((long["indicator_id"] == "TS01") & (long["zone_id"] == "unassigned")).any()
    class_rows = long[(long["indicator_id"] == "TS01") & long["qualifier"].str.startswith("car/")]
    assert set(class_rows["zone_id"]) == {"study_area"} and class_rows["value"].sum() == pytest.approx(8.0)
    # ... in every zone system, the 1 km grid included: each system sums to the study-area total.
    ts01_car = long[(long["indicator_id"] == "TS01") & (long["qualifier"] == "car")]
    for system, total in ts01_car.groupby("zone_system")["value"].sum().items():
        assert total == pytest.approx(8.0), system
    assert report["counts"]["workplaces_outside_municipalities"] == 0
    assert result["residents_scaled"] == pytest.approx(6.0)
    # MB18: the in-commuter p4's 09:00 trip is not a resident's trip; residents at their home zone (p1, p2 in
    # A); a complete hour x mode grid (24 hours, 7 modes + other) per zone, and the day's sum equals MB16.
    mb18 = long[long["indicator_id"] == "MB18"]
    assert _value(long, "MB18", "car/17", system="gemeinde", zone="03101000") == pytest.approx(2.0)
    assert (mb18[mb18["zone_id"] == "03151001"]["value"] == 0).all()
    assert len(mb18[mb18["zone_id"] == "study_area"]) == 24 * 8
    assert "grid_1km" not in set(mb18["zone_system"])
    mb16_total = long[(long["indicator_id"] == "MB16") & (long["zone_id"] == "study_area")]["value"].sum()
    assert mb18[mb18["zone_id"] == "study_area"]["value"].sum() == pytest.approx(mb16_total)
    assert report["counts"]["mb18_resident_trips"] == 4 and report["counts"]["mb18_departures_after_24h"] == 0
    assert report["coverage"]["produced"] == sorted(set(long["indicator_id"]))
    # The spatial key of CI14: links 1-3 start in A, the motorway link 4 lies outside the territory.
    by_link = link_zones.set_index("link")
    assert list(by_link.index) == ["1", "2", "3", "4"]
    assert list(by_link["gemeinde"]) == ["03101000"] * 3 + ["unassigned"]
    assert list(by_link["kreis"]) == ["03101"] * 3 + ["unassigned"]
    assert by_link.loc["4", "study_area"] == "unassigned" and by_link.loc["4", "grid_1km"] == "unassigned"
    areas = zone_areas.set_index(["zone_system", "zone_id"])["area_km2"]
    assert areas[("study_area", "study_area")] == pytest.approx(2.0)
    assert areas[("gemeinde", "03151001")] == pytest.approx(1.0)
    assert areas[("regiostar7", "72")] == pytest.approx(1.0)
    # OFF path of the optional settlement_type zone system: no row, column, area or report block.
    assert "settlement_type" not in set(long["zone_system"]) and "settlement_type" not in link_zones.columns
    assert "settlement_type" not in set(zone_areas["zone_system"]) and "settlement_units" not in report


def test_the_settlement_type_zone_system_classifies_homes_and_measures_type_areas(tmp_path, computed):
    # Hand-made layer (EPSG:25832): unit of type 1 = 200 m x 200 m around the p1/p2 home (0.04 km2);
    # unit of type 2 = 200 m x 800 m around p1's workplace, 200 m of it north of the municipality
    # union, so its clipped area is 200 m x 600 m = 0.12 km2. p3's home lies in no unit.
    layer = tmp_path / "settlement_units.gpkg"
    gpd.GeoDataFrame({"topoi_type": [1, 2]},
                     geometry=[box(600100, 5790400, 600300, 5790600), box(601400, 5790400, 601600, 5791200)],
                     crs="EPSG:25832").to_file(layer, driver="GPKG")
    indicators_archive.write_archive(tmp_path / "output")
    values = dict(compute_stage.DEFAULTS, output_path=str(tmp_path / "output"),
                  indicators_settlement_units_path=str(layer), indicators_settlement_units_type_column="topoi_type",
                  indicators_settlement_units_version="hand-made test layer",
                  indicators_settlement_units_max_home_outside_share=0.5)
    stages = {compute_stage.MUNICIPALITIES_STAGE: indicators_archive.municipalities(),
              compute_stage.REGIOSTAR_STAGE: indicators_archive.regiostar()}
    result = compute_stage.execute(_Context(tmp_path, values, stages))
    stage_dir = tmp_path / "stage"
    long = pd.read_csv(stage_dir / compute_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    system = "settlement_type"
    # MB01 trips per resident: p1 and p2 (type 1) 2 trips each; p3 (outside every unit) none.
    assert _value(long, "MB01", system=system, zone="1") == pytest.approx(2.0)
    assert _value(long, "MB01", system=system, zone="outside_settlement_units") == pytest.approx(0.0)
    # Densities from the polygon areas: 4 scaled residents / 0.04 km2; 2 scaled workers / 0.12 km2 (clipped).
    assert _value(long, "US01", system=system, zone="1") == pytest.approx(100.0)
    assert _value(long, "US02", system=system, zone="2") == pytest.approx(2 / 0.12)
    # The outside class has no area: no density row, never a NaN one.
    densities = long[(long["zone_system"] == system) & long["indicator_id"].isin(["US01", "US02", "US03", "US06"])]
    assert "outside_settlement_units" not in set(densities["zone_id"])
    zone_areas = pd.read_csv(stage_dir / result["zone_areas_path"], dtype={"zone_id": str})
    areas = zone_areas[zone_areas["zone_system"] == system].set_index("zone_id")["area_km2"]
    assert areas.to_dict() == pytest.approx({"1": 0.04, "2": 0.12})
    # Links 1-3 start in the territory but in no unit; the motorway link 4 stays unassigned.
    link_zones = pd.read_csv(stage_dir / result["link_zones_path"], dtype=str, keep_default_na=False)
    assert list(link_zones[system]) == ["outside_settlement_units"] * 3 + ["unassigned"]
    report = json.loads((stage_dir / compute_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    block = report["settlement_units"]
    assert (block["units"], block["types"], block["version"]) == (2, 2, "hand-made test layer")
    homes, links = block["resident_homes"], block["links"]
    assert (homes["inside_settlement_unit"], homes["outside_settlement_units"], homes["unassigned"]) == (2, 1, 0)
    assert homes["outside_settlement_units_share"] == pytest.approx(1 / 3)
    assert (links["inside_settlement_unit"], links["outside_settlement_units"], links["unassigned"]) == (0, 3, 1)
    # No territory link starts inside a unit: both inside shares are 0 (the stage warns, M2 of the review).
    assert links["inside_share_of_territory_links"] == 0.0 and links["inside_share_of_territory_car_vehicle_km"] == 0.0
    # Everything outside the new zone system is unchanged by the option.
    off = computed[1]
    assert long[long["zone_system"] != system].reset_index(drop=True).equals(off)
    # One home in three outside every unit is above a bound of 0.3: a wrong layer or CRS must stop the stage.
    with pytest.raises(ValueError, match="lie in no settlement unit"):
        compute_stage.check_home_outside_share(homes, 0.3, layer)


def test_c1_driver_share_uses_actual_drivers_and_all_their_cars(tmp_path):
    archive = indicators_archive.write_archive(tmp_path / "output")
    persons = pd.read_csv(archive / "output_persons.csv.gz", sep=";")
    persons["hasLicense"] = "yes"
    persons.to_csv(archive / "output_persons.csv.gz", sep=";", index=False)
    with gzip.open(archive / "output_households.xml.gz", "wt") as file:
        file.write("""<households>
            <household id="h1"><members><personId refId="p1"/><personId refId="p2"/></members>
              <vehicles><vehicleDefinitionId refId="p1:car:0"/><vehicleDefinitionId refId="p2:car:0"/></vehicles>
              <attributes><attribute name="householdVehicleCountV1" class="java.lang.Integer">2</attribute></attributes>
            </household>
            <household id="h2"><members><personId refId="p3"/></members>
              <attributes><attribute name="householdVehicleCountV1" class="java.lang.Integer">0</attribute></attributes>
            </household>
        </households>""")
    with gzip.open(archive / "output_network.xml.gz", "wt") as file:
        file.write('<network><links><link id="1" length="1000"/><link id="2" length="500"/></links></network>')
    # The technical BEV owner drives petrol only. The other driver uses both cars.
    legs = pd.read_csv(archive / "output_legs.csv.gz", sep=";")
    legs.loc[legs.person == "p2", "mode"] = "car"
    legs.to_csv(archive / "output_legs.csv.gz", sep=";", index=False)
    write_car_events(archive, [
        ("p1", "p2:car:0", 10, "2", ["1"], 20), ("p1", "p2:car:0", 30, "1", ["2"], 40),
        ("p2", "p2:car:0", 40, "2", [], 41), ("p2", "p1:car:0", 45, "2", ["1"], 50),
    ])
    # These events audit C1 only: no day that reproduces the link volumes (TS06) or moves a bus (TS04).
    values = dict(compute_stage.DEFAULTS, output_path=str(tmp_path / "output"), indicators_ts06_enabled=False,
                  indicators_ts04_enabled=False)
    stages = {compute_stage.MUNICIPALITIES_STAGE: indicators_archive.municipalities(),
              compute_stage.REGIOSTAR_STAGE: indicators_archive.regiostar()}
    compute_stage.execute(_Context(tmp_path, values, stages))
    stage = tmp_path / "stage"
    long = pd.read_csv(stage / compute_stage.LONG_FILE_NAME, keep_default_na=False)
    assert _value(long, "CI11", "bev") == 50
    assert _value(long, "CI11", "bev", dimension="sex", group="m") == 0
    assert _value(long, "CI12") == 0
    report = json.loads((stage / compute_stage.REPORT_FILE_NAME).read_text())
    assert report["counts"]["c1"]["resident_meters_by_type"] == {"car_petrol": 1500, "car_bev": 1000}
    assert report["counts"]["c1"]["drivers_using_multiple_cars"] == 1
    # The limit is reported with the check it belongs to, so the report of a run without shared cars does not change.
    assert report["counts"]["c1"]["max_lost_driver_share"] == 0.001
    assert "max_lost_driver_share" not in report["settings"]
    # p1 is still in traffic with p2's car at the end. The legs table has no such drive, and the stage goes on.
    legs = pd.read_csv(archive / "output_legs.csv.gz", sep=";")
    last = legs.index[legs["person"].eq("p1") & legs["mode"].eq("car")][-1]
    legs.drop(index=last).to_csv(archive / "output_legs.csv.gz", sep=";", index=False)
    write_car_events(archive, [
        ("p1", "p2:car:0", 10, "2", ["1"], 20), ("p2", "p1:car:0", 45, "1", ["2"], 50), ("p2", "p1:car:0", 55, "2", [], 56),
        ("p1", "p2:car:0", 90, "1", ["2"], None),
    ], others=[(108000, "stuckAndAbort", "2", 'person="p1" legMode="car"')])
    with pytest.raises(ValueError, match="1 of 2 resident drivers"):
        compute_stage.execute(_Context(tmp_path, values, stages))
    compute_stage.execute(_Context(tmp_path, dict(values, indicators_max_lost_driver_share=1.0), stages))


@pytest.mark.parametrize("second,reason", [
    (("B", "v_default", 21, "2", ["1"], 25), "default_car"),
    (("B", "absent", 21, "2", ["1"], 25), "absent"),
    (("X", "v_petrol", 21, "2", ["1"], 25), "household"),
    (("B", "v_petrol", 15, "2", ["1"], 25), "overlap"),
    (("B", "v_petrol", 21, "1", ["2"], 25), "link"),
])
def test_c1_refuses_invalid_handover(tmp_path, second, reason):
    archive = write_archive(tmp_path, handover=True)
    write_car_events(archive, [("A", "v_petrol", 10, "1", ["2"], 20), second])
    with pytest.raises(ValueError, match=reason):
        traffic.reconcile_c1_events(archive)


@pytest.mark.parametrize("file,old,new,reason", [
    ("households", ">1</attribute>", ">2</attribute>", "householdVehicleCountV1"),
    ("persons", "B;17;35;yes", "B;17;35;no", "ineligible"),
    ("persons", "B;17;35;yes;all", "B;17;35;yes;none", "ineligible"),
    ("events", 'time="86701" type="entered link"', 'time="nan" type="entered link"', "time"),
    ("events", 'type="arrival" link="1" person="B"', 'type="other" link="1" person="B"', "unfinished.*B"),
    ("vehicles", ">petrol (4S)</attribute>", "></attribute>", "HBEFA"),
    ("events", "</events>", '<event type="householdVehicleUnresolved" time="90000" '
     'vehicle="v_petrol" person="B" reason="waitingForOrder"/></events>', "waitingForOrder"),
])
def test_c1_refuses_incomplete_stock_or_execution(tmp_path, file, old, new, reason):
    archive = write_archive(tmp_path, handover=True)
    path = archive / f"output_{file}.{'csv' if file == 'persons' else 'xml'}.gz"
    with gzip.open(path, "rt") as source:
        original = source.read()
    assert old in original
    with gzip.open(path, "wt") as target:
        target.write(original.replace(old, new))
    with pytest.raises(ValueError, match=reason):
        traffic.reconcile_c1_events(archive)


def test_c1_reports_resource_wait_separately_from_traffic_and_standstill(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    path = archive / "output_events.xml.gz"
    with gzip.open(path, "rt") as source:
        original = source.read()
    marker = '<event time="86700" type="vehicle enters traffic"'
    assert marker in original
    with gzip.open(path, "wt") as target:
        target.write(original.replace(marker,
            '<event type="householdVehicleReady" vehicle="v_petrol" person="B" time="86699" '
            'requestTime="86279" resourceWait="420"/>\n' + marker))
    execution = traffic.reconcile_c1_events(archive)
    assert execution.summary["resource_wait_s"] == 420
    assert execution.summary["delayed_requests"] == 1
    assert execution.legs.loc[execution.legs.person.eq("B"), "standstill_s"].item() == 900


def test_a_resident_with_a_trip_across_the_border_counts_with_the_two_trips_made(tmp_path):
    """Regression (86,117 residents of prod100_cold_20261205 were left out): isOutside marks a plan that crosses the
    border, not a home outside; and the cut turns two trips into four rows."""
    indicators_archive.add_cross_border_resident(indicators_archive.write_archive(tmp_path / "output"))
    result, long, report, _, _ = _run_compute(tmp_path)
    # p1, p2, p3 as in the base archive plus p5: 4 residents (scaled 8); 4 + 2 trips, 22 + 13 km, 70 + 25 min.
    expected = {
        ("US01", ""): 4.0, ("MB01", ""): 6 / 4, ("MB02", ""): 75.0, ("MB03", "car"): 400 / 6, ("MB03", "outside"): 0.0,
        ("MB04", "outside"): 0.0, ("MB05", ""): 35 / 4, ("MB06", ""): 95 / 4, ("MB13", "car"): 33 / 4,
        ("MB17", ""): 33 / 4, ("MB16", "individual_motorised"): 8.0, ("MB16", "unknown_leaves_model"): 0.0,
        ("MB18", "car/07"): 2.0, ("MB18", "car/17"): 4.0, ("MB18", "outside/07"): 0.0,
    }
    for (indicator, qualifier), value in expected.items():
        assert _value(long, indicator, qualifier) == pytest.approx(value), (indicator, qualifier)
    assert result["residents_scaled"] == pytest.approx(8.0)
    counts = report["counts"]
    assert (counts["residents"], counts["residents_with_trip_across_border"]) == (4, 1)
    assert (counts["resident_trip_rows"], counts["resident_trips_counted"]) == (8, 6)
    assert (counts["resident_trip_pieces_between_crossings"], counts["resident_outside_connectors_not_counted"]) == (1, 1)
    assert counts["resident_outside_legs_km_left_out"] == pytest.approx(8.0)
    assert counts["resident_outside_legs_hours_left_out"] == pytest.approx(7 / 3600)


def test_an_archive_with_unlabelled_in_commuters_is_refused(tmp_path):
    """Before ADR-0182 in-commuters carried no subpopulation; the cut leaves them no home activity. Counted as
    residents they would lower every per-resident value."""
    archive = indicators_archive.write_archive(tmp_path / "output")
    with gzip.open(archive / "output_persons.csv.gz", "at", encoding="utf-8") as handle:
        handle.write("p6;30;m;True;all;false;never_pt;h5;2000;true;;outside;602000;5790500\n")
    # a bound of its own: a loose bound on homes outside the polygons does not let such an archive pass
    with pytest.raises(ValueError, match="without a subpopulation have no home activity.*max_residents_without_home_share=0.01"):
        _run_compute(tmp_path, indicators_max_unassigned_share=1.0)
    _, _, report, _, _ = _run_compute(tmp_path, indicators_max_residents_without_home_share=0.25)
    assert (report["counts"]["residents"], report["counts"]["residents_without_home"]) == (4, 1)


def test_c1_counts_members_who_travel_outside_and_requires_their_inventory(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    path = archive / "output_persons.csv.gz"
    persons = pd.read_csv(path, sep=";")
    persons.loc[persons.person == "B", "isOutside"] = True
    persons.to_csv(path, sep=";", index=False)
    assert traffic.reconcile_c1_events(archive).summary["one_car_households_multiple_drivers"] == 1
    (archive / "output_config.xml").write_text(
        '<config><module name="braunschweigHouseholdVehicles"/></config>')
    (archive / "output_households.xml.gz").rename(archive / "omitted.gz")
    with pytest.raises(ValueError, match="inventory"):
        traffic.reconcile_c1_events(archive, allow_legacy=True)


def test_c1_counts_idle_stock_without_inventing_a_driver(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    write_car_events(archive, [])
    execution = traffic.reconcile_c1_events(archive)
    assert execution.legs.empty
    assert execution.summary["unused_cars"] == 1
    assert execution.summary["eligible_non_drivers"] == 2
    assert execution.summary["default_car_distance_share"] is None
    assert execution.summary["unresolved_households"] == 0


def test_c1_lets_a_car_come_back_from_outside_where_its_driver_does(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    # A leaves the area on link 2, comes back in on link 1 and drives on, then B takes the car.
    out, back, later = (("A", "v_petrol", 10, "1", ["2"], 20), ("A", "v_petrol", 60, "1", ["2"], 70),
                        ("B", "v_petrol", 80, "2", ["1"], 90))
    write_car_events(archive, [out, back, later], beyond=[("A", 25, "2", "1", 55)])
    execution = traffic.reconcile_c1_events(archive)
    assert execution.summary["entries_from_outside"] == execution.summary["entries_from_outside_elsewhere"] == 1
    # The engine ran outside, so the time until the car is back is no standstill.
    assert execution.legs["standstill_s"].isna().tolist() == [True, True, False]
    # Back in on the link of the exit: nothing that a car parked there could not do.
    write_car_events(archive, [out, ("A", "v_petrol", 60, "2", ["1"], 70)], beyond=[("A", 25, "2", "2", 55)])
    summary = traffic.reconcile_c1_events(archive).summary
    assert (summary["entries_from_outside"], summary["entries_from_outside_elsewhere"]) == (1, 0)
    # A way outside that did not start at the car, one of another person and none at all leave the car where it was.
    for beyond in ([("A", 25, "1", "1", 55)], [("B", 25, "2", "1", 55)], []):
        write_car_events(archive, [out, back], beyond=beyond)
        with pytest.raises(ValueError, match="last exit by A on link 2"):
            traffic.reconcile_c1_events(archive)
    # A parks at work and leaves the area on foot from a border point on the same link. The car stays at work.
    write_car_events(archive, [out, back], beyond=[("A", 25, "2", "1", 55, "border_point")])
    with pytest.raises(ValueError, match="last exit by A on link 2"):
        traffic.reconcile_c1_events(archive)
    write_car_events(archive, [out, ("A", "v_petrol", 60, "2", ["1"], 70)], beyond=[("A", 25, "2", "1", 55, "border_point")])
    assert traffic.reconcile_c1_events(archive).summary["entries_from_outside"] == 0
    # While the car is outside with A, B finds it neither where it left nor where A came in.
    for link, entered in (("2", ["1"]), ("1", ["2"])):
        write_car_events(archive, [out, ("B", "v_petrol", 60, link, entered, 70)], beyond=[("A", 25, "2", "1", 55)])
        with pytest.raises(ValueError, match="last exit by A"):
            traffic.reconcile_c1_events(archive)


def test_c1_follows_the_car_and_not_another_member_who_travels_outside(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    # B drives out and home. A takes the car over the border from link 2 and comes back in on link 1 at 60.
    before = [("B", "v_petrol", 1, "1", ["2"], 3), ("B", "v_petrol", 4, "2", ["1"], 6), ("A", "v_petrol", 10, "1", ["2"], 20)]
    back = ("A", "v_petrol", 80, "1", ["2"], 90)
    # Meanwhile B, who had the car last before A, leaves the area by another mode, or comes back.
    for b in (("B", 65, "1", "2", 70), ("B", 30, "1", "2", 65)):
        write_car_events(archive, [*before, back], beyond=[("A", 25, "2", "1", 60), b])
        assert traffic.reconcile_c1_events(archive).summary["entries_from_outside_elsewhere"] == 1
    # A car that is home stays there for the others, also when its last driver leaves the area right from home.
    write_car_events(archive, [*before[:2], ("A", "v_petrol", 80, "1", ["2"], 90)], beyond=[("B", 30, "1", "2", 65)])
    assert traffic.reconcile_c1_events(archive).summary["entries_from_outside"] == 0


def _lost(person, mode, time=108000):
    return time, "stuckAndAbort", "2", f'person="{person}" legMode="{mode}"'


def _unresolved(person, reason):
    return 108000, "householdVehicleUnresolved", "2", f'vehicle="v_petrol" person="{person}" reason="{reason}"'


def _asks_for_the_car(person, time=50):
    return time, "departure", "1", f'person="{person}" legMode="car"'


GOES_OUT = ("A", "v_petrol", 10, "1", ["2"], 20)


def test_c1_counts_the_car_of_a_driver_who_got_lost_on_the_way(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    # A parks, takes the bus and never gets off it. B waits for the car in vain, and MATSim reports B as stuck, too.
    write_car_events(archive, [GOES_OUT], others=[
        _lost("A", "pt", 30), _asks_for_the_car("B"), _unresolved("A", "notRequested"), _lost("B", "car"),
        _unresolved("B", "waitingForOrder")])
    summary = traffic.reconcile_c1_events(archive, max_lost_driver_share=1.0).summary
    assert (summary["cars_of_lost_drivers"], summary["drivers_waiting_for_a_lost_one"],
            summary["drivers_lost_in_traffic"]) == (1, 1, 0)
    # A had two more drives to do. Nobody waits for the car.
    write_car_events(archive, [GOES_OUT], others=[_lost("A", "pt", 30), *[_unresolved("A", "notRequested")] * 2])
    summary = traffic.reconcile_c1_events(archive, max_lost_driver_share=1.0).summary
    assert (summary["cars_of_lost_drivers"], summary["drivers_waiting_for_a_lost_one"]) == (1, 0)


def test_c1_counts_a_driver_who_is_still_in_traffic_at_the_end(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    back = ("A", "v_petrol", 60, "2", ["1"], None)
    write_car_events(archive, [GOES_OUT, back], others=[
        _asks_for_the_car("B", 70), _unresolved("A", "notParked"), _unresolved("B", "waitingForVehicle"),
        _lost("B", "car"), _lost("A", "car")])
    execution = traffic.reconcile_c1_events(archive, max_lost_driver_share=1.0)
    summary = execution.summary
    assert (summary["cars_of_lost_drivers"], summary["drivers_waiting_for_a_lost_one"],
            summary["drivers_lost_in_traffic"]) == (1, 1, 1)
    assert execution.legs["exit_s"].isna().tolist() == [False, True]
    # The last drive of a car that nobody else needs is reported as open, not as unresolved.
    write_car_events(archive, [GOES_OUT, back], others=[
        (108000, "householdVehicleOpen", "2", 'vehicle="v_petrol" person="A" reason="finalMovementInProgress"'),
        _lost("A", "car")])
    summary = traffic.reconcile_c1_events(archive, max_lost_driver_share=1.0).summary
    assert (summary["cars_of_lost_drivers"], summary["drivers_lost_in_traffic"], summary["open_reservations"]) == (0, 1, 1)


@pytest.mark.parametrize("limit,passes", [(0.5, True), (0.49, False), (0.001, False)])
def test_c1_refuses_a_run_in_which_too_many_drivers_got_lost(tmp_path, limit, passes):
    archive = write_archive(tmp_path, handover=True)
    # B drives and comes back, A drives and gets lost on the bus: one of two drivers.
    write_car_events(archive, [("B", "v_petrol", 1, "1", ["2"], 3), ("B", "v_petrol", 4, "2", ["1"], 6), GOES_OUT],
                     others=[_lost("A", "pt", 30), _unresolved("A", "notRequested")])
    if passes:
        assert traffic.reconcile_c1_events(archive, max_lost_driver_share=limit).summary["lost_driver_share"] == 0.5
    else:
        with pytest.raises(ValueError, match=r"1 of 2 resident drivers \(50.000 %\)"):
            traffic.reconcile_c1_events(archive, max_lost_driver_share=limit)


def test_c1_counts_a_driver_who_has_the_car_but_did_not_enter_the_traffic_before_the_end(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    ready = (107999, "householdVehicleReady", "2",
             'vehicle="v_petrol" person="A" requestTime="107999" resourceWait="0.0"')
    asks = (107999, "departure", "2", 'person="A" legMode="car"')
    end = [_unresolved("A", "notParked"), _lost("A", "car")]
    write_car_events(archive, [GOES_OUT], others=[asks, ready, *end])
    execution = traffic.reconcile_c1_events(archive, max_lost_driver_share=1.0)
    assert (execution.summary["drivers_lost_in_traffic"], len(execution.legs)) == (1, 1)
    # Without the hand-over nobody knows why the driver never left.
    write_car_events(archive, [GOES_OUT], others=[asks, *end])
    with pytest.raises(ValueError, match="unfinished departure"):
        traffic.reconcile_c1_events(archive, max_lost_driver_share=1.0)


def test_c1_counts_a_drive_after_the_end_of_the_simulation_as_open(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    write_car_events(archive, [GOES_OUT], others=[_unresolved("A", "afterHorizon")])
    summary = traffic.reconcile_c1_events(archive).summary
    assert (summary["open_reservations"], summary["cars_of_lost_drivers"]) == (1, 0)


@pytest.mark.parametrize("others,reason", [
    # Nobody got lost: the hand-over itself failed.
    ([_unresolved("A", "notRequested")], "unresolved household vehicle v_petrol for A: notRequested"),
    # B is stuck only because the hand-over failed; the driver before B is fine.
    ([_asks_for_the_car("B"), _unresolved("B", "waitingForVehicle"), _lost("B", "car")],
     "unresolved household vehicle v_petrol for B: waitingForVehicle"),
    # A lost driver of another car explains nothing.
    ([_lost("A", "pt", 30), _asks_for_the_car("B"), _unresolved("B", "waitingForVehicle"), _lost("B", "car")],
     "for B: waitingForVehicle"),
    # Stuck at a departure without any word about the car.
    ([_asks_for_the_car("B"), _lost("B", "car")], "unfinished departure"),
])
def test_c1_still_refuses_a_failed_handover(tmp_path, others, reason):
    archive = write_archive(tmp_path, handover=True)
    write_car_events(archive, [GOES_OUT], others=others)
    with pytest.raises(ValueError, match=reason):
        traffic.reconcile_c1_events(archive)


def _rewrite(path, old, new):
    with gzip.open(path, "rt") as source:
        original = source.read()
    assert old in original
    with gzip.open(path, "wt") as target:
        target.write(original.replace(old, new, 1))


def test_c1_accepts_routing_cars_and_unlicensed_drivers_only_in_a_marked_household(tmp_path):
    archive = write_archive(tmp_path, handover=True)
    households, events = archive / "output_households.xml.gz", archive / "output_events.xml.gz"
    _rewrite(archive / "output_persons.csv.gz", "B;17;35;yes", "B;17;35;no")
    _rewrite(archive / "output_vehicles.xml.gz", "\n</vehicleDefinitions>",
             '<vehicle id="A:car" type="default_car"/><vehicle id="B:routing" type="default_car"/>\n'
             "</vehicleDefinitions>")
    drives = [("A", "A:car", 10, "1", ["2"], 20), ("B", "B:routing", 15, "1", ["2"], 25)]
    write_car_events(archive, drives)
    with pytest.raises(ValueError, match="default_car"):
        traffic.reconcile_c1_events(archive)
    count = '<attribute name="householdVehicleCountV1" class="java.lang.Integer">1</attribute>'
    mark = '<attribute name="householdCarsUnresolved" class="java.lang.Boolean">true</attribute>'
    _rewrite(households, count, count + mark)
    summary = traffic.reconcile_c1_events(archive).summary
    assert summary["unresolved_households"] == 1
    # The routing cars are no household stock, and B, who may not drive, is not taken off the eligible persons.
    assert (summary["cars_used"], summary["unused_cars"], summary["eligible_non_drivers"]) == (0, 1, 0)
    assert summary["resident_meters_by_type"] == {"default_car": 1000}
    # Its day does not work out, so a routing car may start where it was not left. It is still in one place at a time.
    write_car_events(archive, [drives[0], ("A", "A:car", 30, "1", ["2"], 40)])
    assert traffic.reconcile_c1_events(archive).summary["unresolved_households"] == 1
    write_car_events(archive, [drives[0], ("A", "A:car", 19, "1", ["2"], 40)])
    with pytest.raises(ValueError, match="overlap"):
        traffic.reconcile_c1_events(archive)
    # A marked household drives no household car, and nobody drives the routing car of another person.
    for second, reason in ((("B", "v_petrol", 15, "1", ["2"], 25), "unresolved household"),
                           (("B", "A:car", 30, "2", ["1"], 40), "unresolved household")):
        write_car_events(archive, [drives[0], second])
        with pytest.raises(ValueError, match=reason):
            traffic.reconcile_c1_events(archive)
    write_car_events(archive, [])
    _rewrite(households, '<members><personId refId="X"/></members>',
             f'<members><personId refId="X"/></members><attributes>{mark}</attributes>')
    with pytest.raises(ValueError, match="without household cars inventory"):
        traffic.reconcile_c1_events(archive)


def test_income_quintiles_keep_households_together_and_never_rank_an_unknown_income():
    incomes = pd.Series([1000.0, 1000.0, 2000.0, 3000.0, 4000.0, 5000.0, np.nan])
    quintiles = groups_module.income_quintiles(incomes)
    assert quintiles.iloc[0] == quintiles.iloc[1]
    assert quintiles.iloc[6] == "unknown" and quintiles.iloc[5] == "q5"


def test_departures_after_midnight_keep_their_own_hour_and_unknown_modes_count_as_other():
    # The simulated day runs to 30:00: a 25:30 departure is hour 25 (never folded onto 01), the grid grows to
    # hour 25 for every mode, and a main mode outside the list is "other", never dropped.
    trips = pd.DataFrame({"person": ["a", "a", "b", "x"], "dep_time": ["07:10:00", "25:30:00", "07:59:59", "08:00:00"],
                          "main_mode": ["car", "car", "ride_share", "car"]})
    zones = pd.DataFrame({"person": ["a", "b"], "study_area": ["study_area", "study_area"]})
    rows, counts = behaviour_module.departure_hour_rows(trips, zones, ["car", "walk"], 2.0, ["study_area"])
    values = {row["qualifier"]: row["value"] for row in rows}
    assert values["car/07"] == 2.0 and values["car/25"] == 2.0 and values["other/07"] == 2.0
    assert values["car/01"] == 0.0 and values["walk/25"] == 0.0 and len(values) == 26 * 3
    assert counts == {"mb18_resident_trips": 3, "mb18_departures_after_24h": 1, "mb18_last_hour": 25,
                      "mb18_trips_of_residents_outside_municipalities": 0}
    # x is a resident whose home lies in no municipality: in no row, so in no count of the rows and no hour of the grid
    # (the day page showed more departures after midnight than its curve held)
    trips.loc[3, "dep_time"] = "26:00:00"
    zones.loc[2] = ["x", "unassigned"]
    again, counts = behaviour_module.departure_hour_rows(trips, zones, ["car", "walk"], 2.0, ["study_area"])
    assert again == rows
    assert counts == {"mb18_resident_trips": 3, "mb18_departures_after_24h": 1, "mb18_last_hour": 25,
                      "mb18_trips_of_residents_outside_municipalities": 1}
    trips.loc[0, "dep_time"] = "not a time"
    with pytest.raises(ValueError, match="dep_time"):
        behaviour_module.departure_hour_rows(trips, zones, ["car", "walk"], 2.0, ["study_area"])


def test_a_mode_list_without_outside_does_not_dilute_the_mean_distance_of_other_modes():
    # One counted trip of mode outside (no distance) and one scooter trip of 2 km, both "other" in the modal split:
    # the mean length of "other" is 2 km over the one trip that has a length, not 1 km over both.
    residents = pd.DataFrame({"person": ["p"], "carAvailability": ["none"], "hasPtSubscription": ["false"]})
    trips = pd.DataFrame({"person": ["p", "p"], "main_mode": ["outside", "scooter"], "traveled_distance": [1000.0, 2000.0],
                          "trav_time_s": [2.0, 600.0], "start_activity_type": ["home", "home"],
                          "end_activity_type": ["outside", "shop"]})
    legs = pd.DataFrame({"person": ["p", "p"], "mode": ["outside", "scooter"], "distance": [1000.0, 2000.0],
                         "trav_time_s": [2.0, 600.0]})
    modes = ["car", "walk"]
    metrics = behaviour_module.person_metrics(residents, trips, legs, modes).iloc[0]
    ratios = {(r.indicator_id, r.qualifier): metrics[r.numerator] / metrics[r.denominator]
              for r in behaviour_module.ratios(modes) if r.qualifier == "other"}
    assert ratios["MB13", "other"] == 2.0 and ratios["MB03", "other"] == 1.0


def test_the_setting_defaults_of_the_catalogue_are_those_of_the_stage():
    # Every config key of both stages has a catalogue entry under its exact name, with the code's default
    # (None = no default); a renamed key or a changed default cannot leave the partners' Excel view stale.
    settings = catalogue_module.load()["settings"]
    code = {}
    for stage in (compute_stage, climate_stage):
        context = _ConfigureContext()
        stage.configure(context)
        code.update({key: default[0] if default else None for key, default in context.options.items()
                     if key.startswith("indicators_")})
    keys = {key for key in settings if key.startswith("indicators_")}
    assert keys == set(code)
    for key in keys:
        assert settings[key]["default"] == code[key], key


def test_every_entry_has_the_tier_of_the_ms21_selection_and_it_reaches_the_excel_view(tmp_path):
    # Decisions of 2026-12-18 (ADR-0221, amending owner decision E1): four tiers replace the core set.
    catalogue = catalogue_module.load()
    assert len(catalogue["indicators"]) == 53
    by_tier = catalogue_module.tier_ids(catalogue)
    assert list(by_tier) == ["A", "B", "C", "D"]
    assert by_tier["A"] == {"CI01", "CI02", "CI04", "CI07", "CI11", "CI14", "CI15", "CI16", "TS01", "TS06",
                            "MB17", "MB04"}
    assert by_tier["B"] == {f"US{index:02d}" for index in range(1, 14)} | {
        "MB01", "MB02", "MB03", "MB05", "MB06", "MB08", "MB09", "MB10", "MB11", "MB13", "MB18", "TS02"}
    assert by_tier["C"] == {"CI05", "CI08", "CI09", "CI10", "MB07", "MB15", "TS04"}
    assert by_tier["D"] == {"CI03", "CI06", "CI12", "CI13", "MB12", "MB14", "MB16", "TS03", "TS05"}
    rows = {row["ID"]: row for row in catalogue_module.indicator_rows(catalogue)}
    assert rows["CI02"]["Ebene"] == "A" and rows["US01"]["Ebene"] == "B" and "Kernset" not in rows["CI02"]
    # The partners read the Excel view; the tier column and the tier sheet must reach the file. Skipped only
    # where openpyxl is missing (it is in environment.yml, so the gate environment runs it).
    pytest.importorskip("openpyxl")
    path = tmp_path / "catalogue.xlsx"
    catalogue_module.write_xlsx(catalogue, path)
    sheets = pd.read_excel(path, sheet_name=["Katalog", "Ebenen"])
    assert sheets["Katalog"].set_index("ID").loc["TS06", "Ebene"] == "A"
    assert list(sheets["Ebenen"]["Ebene"]) == ["A", "B", "C", "D"]


class _ConfigureContext:
    """Records the options a stage declares in configure() with their defaults."""

    def __init__(self):
        self.options = {}

    def stage(self, name):
        return None

    def config(self, key, *default):
        self.options[key] = default


def test_the_climate_stage_defaults_to_the_owner_chosen_co2_quantity():
    # Owner decision E2 of 2026-12-11 (ADR-0221): CO2_rep for the CO2 rows; FC_MJ is the energy column.
    context = _ConfigureContext()
    climate_stage.configure(context)
    assert context.options[climate_stage.KEY_CO2] == ("CO2_rep",)
    assert context.options[climate_stage.KEY_ENERGY] == ("FC_MJ",)
    # Which air pollutants are reported is not decided: no default, so a run must name them.
    assert context.options[climate_stage.KEY_AIR] == ()


def test_the_bisko_factor_table_holds_the_owner_chosen_2024_factors():
    # Owner decision E3 of 2026-12-11 (ADR-0221); values of the BISKO method paper, 7th ed. (Tabellen 6 and 10).
    path = Path(__file__).resolve().parents[1] / "eqasim-data/data/braunschweig/climate/bisko_wtw_factors_2024.csv"
    factors = pd.read_csv(path).set_index("energy_carrier")["factor_t_co2e_per_mwh"]
    assert factors.to_dict() == {"petrol": 0.336, "diesel": 0.339, "electricity_federal_grid_mix": 0.420}


def test_the_gradient_check_uses_only_reliable_municipality_rows():
    rows = []
    for index in range(25):
        zone = f"0310{index:04d}"
        low = index == 0  # a low-sample municipality with an extreme value must be left out
        rows.append(("US01", "", zone, float(index), low))
        rows.append(("MB17", "", zone, 100.0 if low else 50.0 - index, low))
        rows.append(("MB03", "walk", zone, float(index), False))
        rows.append(("MB03", "car", zone, -float(index), False))  # other qualifier, must not be picked
    long = pd.DataFrame(rows, columns=["indicator_id", "qualifier", "zone_id", "value", "low_sample"])
    long["zone_system"], long["group_dimension"] = "gemeinde", "all"
    catalogue = {"hypotheses": [
        {"id": "A", "explanatory": "US01", "outcome": "MB17", "expected_sign": "-"},
        {"id": "B", "explanatory": "US01", "outcome": "MB03:walk", "expected_sign": "-"},
        {"id": "C", "explanatory": "US01", "outcome": "CI03", "expected_sign": "-"},
    ]}
    result = relations_module.gemeinde_correlations(long, catalogue).set_index("hypothesis_id")
    assert result.loc["A", "status"] == "computed" and result.loc["A", "n_municipalities"] == 24
    assert result.loc["A", "spearman_rho"] == pytest.approx(-1.0) and result.loc["A", "observed_sign_matches"]
    assert result.loc["B", "spearman_rho"] == pytest.approx(1.0) and not result.loc["B", "observed_sign_matches"]
    assert result.loc["C", "status"] == "indicator_missing"


# Each defect with the message that must name it: a refusal for an unrelated reason would hide a check that
# no longer fires.
_CATALOGUE_DEFECTS = {
    "status": "status 'done' not in",
    "source": "unknown source 'NO_SUCH_SOURCE'",
    "hypothesis": "outcome 'XX99' is no catalogue id",
    "unsourced_hypothesis": ": no source",
    "mechanism": "mechanism 'causal' not in",
    "confounder": "unknown hypothesis 'H99'",
    "crosswalk": "neither maps_to nor reason",
    "crosswalk_source": "crosswalk .*: unknown source 'NO_SUCH_SOURCE'",
    "frame_target": "applies_to 'land_use' is neither",
    "frame_role": "role 'reduce' not in",
    "frame_source": "frame .*: unknown source 'NO_SUCH_SOURCE'",
    "contract_status": "export column .*: status 'done' not in",
    "contract_column": "export column .*: missing standard",
    "tier_missing": "tier None not in",
    "tier_unknown": "tier 'E' not in",
    "core_leftover": "key core is retired",
    "tier_block_incomplete": "tier A: missing proposal_anchor",
    "tier_duplicate": "tier A: duplicate id",
    "tier_unused": "tier E: no indicator uses it",
    "tier_without_id": "tier <no id>: missing id",
    "tier_id_not_string": "tier 1: id must be a string",
    "tier_block_not_mappings": "tiers: must be a list of mappings",
}


@pytest.mark.parametrize("defect", list(_CATALOGUE_DEFECTS))
def test_a_defective_catalogue_is_refused(defect):
    catalogue = copy.deepcopy(catalogue_module.load())
    if defect == "status":
        catalogue["indicators"][0]["model"]["status"] = "done"
    elif defect == "source":
        catalogue["indicators"][0]["sources"] = ["NO_SUCH_SOURCE"]
    elif defect == "hypothesis":
        catalogue["hypotheses"][0]["outcome"] = "XX99"
    elif defect == "unsourced_hypothesis":
        catalogue["hypotheses"][0]["sources"] = []
    elif defect == "mechanism":
        # A tag outside catalogue_module.MECHANISMS (ADR-0221 D13).
        catalogue["hypotheses"][0]["mechanism"] = "causal"
    elif defect == "confounder":
        # A confounder pointing at a hypothesis that was renumbered or removed.
        catalogue["confounders"][0]["hypotheses"] = ["H99"]
    elif defect == "crosswalk_source":
        catalogue["framework_crosswalk"][-1]["source_key"] = "NO_SUCH_SOURCE"
    elif defect == "frame_target":
        # A frame row naming a group or indicator that was renamed or removed.
        catalogue["overarching_frame"][0]["applies_to"] = "land_use"
    elif defect == "frame_role":
        catalogue["overarching_frame"][0]["asi_roles"] = ["reduce"]
    elif defect == "frame_source":
        catalogue["overarching_frame"][0]["sources"] = ["NO_SUCH_SOURCE"]
    elif defect == "contract_status":
        catalogue["export_contract"]["columns"][0]["status"] = "done"
    elif defect == "contract_column":
        del catalogue["export_contract"]["columns"][0]["standard"]
    elif defect == "tier_missing":
        del catalogue["indicators"][0]["tier"]
    elif defect == "tier_unknown":
        catalogue["indicators"][0]["tier"] = "E"
    elif defect == "core_leftover":
        # The core set was replaced by the tiers (ADR-0221, 2026-12-18); a leftover key would mislead a reader.
        catalogue["indicators"][0]["core"] = True
    elif defect == "tier_block_incomplete":
        del catalogue["tiers"][0]["proposal_anchor"]
    elif defect == "tier_duplicate":
        catalogue["tiers"].append(dict(catalogue["tiers"][0]))
    elif defect == "tier_unused":
        catalogue["tiers"].append({**catalogue["tiers"][0], "id": "E"})
    elif defect == "tier_without_id":
        catalogue["tiers"][0]["id"] = None
    elif defect == "tier_id_not_string":
        # A numeric id beside the letter ids made sorted() raise a TypeError instead of naming the defect.
        catalogue["tiers"].append({**catalogue["tiers"][0], "id": 1})
    elif defect == "tier_block_not_mappings":
        catalogue["tiers"] = ["A", "B"]
    else:
        catalogue["literature_crosswalk"].append({"source": "x", "name": "y"})
    with pytest.raises(ValueError, match="catalogue.yml is invalid(.|\\n)*" + _CATALOGUE_DEFECTS[defect]):
        catalogue_module.validate_catalogue(catalogue)


def test_code_and_catalogue_cannot_drift():
    catalogue = catalogue_module.load()
    computed_ids = catalogue_module.ids_with_status(catalogue, "computed")
    with pytest.raises(ValueError, match="not produced"):
        catalogue_module.check_coverage(catalogue, computed_ids - {"US01"})
    with pytest.raises(ValueError, match="produced but not catalogued"):
        catalogue_module.check_coverage(catalogue, computed_ids | {"CI01"})


_PER_LINK = """linkId,CO2_rep,FC_MJ,NOx,PM2_5
a1,200000,3600,1000,1
a2,600000,3600,2000,1
b1,400000,7200,3000,1
x,800000,14400,4000,1
"""

# a1, a2 and n start in municipality A (2 km2), b1 in B (0.5 km2); x lies outside the territory.
_LINK_ZONES = """link,study_area,kreis,gemeinde,grid_1km,regiostar7
a1,study_area,03101,03101000,gA,72
a2,study_area,03101,03101000,gA,72
n,study_area,03101,03101000,gA2,72
b1,study_area,03151,03151001,gB,77
x,unassigned,unassigned,unassigned,unassigned,unassigned
"""

_ZONE_AREAS = """zone_system,zone_id,area_km2
study_area,study_area,2.5
gemeinde,03101000,2.0
gemeinde,03151001,0.5
kreis,03101,2.0
kreis,03151,0.5
regiostar7,72,2.0
regiostar7,77,0.5
"""


_SUMMARY = {"pollutants": {
    "CO2_rep": {"total_kg": 2000.0, "before_24h_kg": 2000.0, "gram_per_vehicle_km": 150.0, "unit_total": "kg"},
    "FC_MJ": {"total_kg": 30.0, "before_24h_kg": 28.8, "gram_per_vehicle_km": 2.5, "unit_total": "GJ"},
    "NOx": {"total_kg": 10.0, "before_24h_kg": 10.0, "gram_per_vehicle_km": 0.3, "unit_total": "kg"},
},
    # As braunschweig.emissions.totals writes it (#837): cars 1500 kg CO2 / 20 GJ over 10000 km, trucks
    # 500 kg / 10 GJ over 1000 km; nothing unclassified. The class rows are taken from here unchanged.
    "vehicle_classes": {
        "car": {"vehicle_types": ["car_petrol"], "vehicle_km_scaled": 10000.0, "share_of_emitting_vehicle_km": 10 / 11,
                "kilograms": {"CO2_rep": 1500.0, "FC_MJ": 20.0, "NOx": 6.0},
                "per_vehicle_km": {"CO2_rep": 150.0, "FC_MJ": 2.0, "NOx": 0.6}},
        "heavy_truck": {"vehicle_types": ["heavy_truck"], "vehicle_km_scaled": 1000.0,
                        "share_of_emitting_vehicle_km": 1 / 11, "kilograms": {"CO2_rep": 500.0, "FC_MJ": 10.0, "NOx": 4.0},
                        "per_vehicle_km": {"CO2_rep": 500.0, "FC_MJ": 10.0, "NOx": 4.0}},
        "unclassified": {"vehicle_types": [], "vehicle_km_scaled": 0.0, "share_of_emitting_vehicle_km": 0.0,
                         "kilograms": {"CO2_rep": 0.0, "FC_MJ": 0.0, "NOx": 0.0},
                         "per_vehicle_km": {"CO2_rep": None, "FC_MJ": None, "NOx": None}}},
    "unclassified_vehicle_types": [],
}


# FC_MJ in MJ per vehicle type; 18000 + 7200 + 3600 + 1200 = 30000 MJ, the summary's 30 "kg".
_PER_VEHICLE_TYPE = """vehicleType,pollutant,value
car_petrol,FC_MJ,18000
car_diesel,FC_MJ,7200
car_petrol_small,FC_MJ,3600
car_bev,FC_MJ,1200
mystery_type,FC_MJ,0
car_petrol,CO2_rep,900000
"""

_LOOKUPS = {"types": [{"type_id": "car_petrol", "technology": "petrol (4S)"},
                      {"type_id": "car_petrol_small", "technology": "petrol (4S)"},
                      {"type_id": "car_diesel", "technology": "diesel"},
                      {"type_id": "car_bev", "technology": "electricity"}]}


def _gemeinde_long(rows):
    """A compute-stage long table of reliable municipality rows ``(indicator_id, zone_id, value)``."""
    frame = pd.DataFrame(rows, columns=["indicator_id", "zone_id", "value"])
    frame["qualifier"], frame["zone_system"], frame["group_dimension"], frame["group_value"] = "", "gemeinde", "all", "all"
    frame["unit"], frame["low_sample"] = "", False
    for column in ("numerator", "denominator", "n_persons_sample"):
        frame[column] = np.nan
    return frame[aggregate_module.LONG_COLUMNS]


def _climate_context(tmp_path, per_link, link_zones, zone_areas, compute_long):
    """A climate-stage context over hand-made emission and compute-stage outputs."""
    values = {climate_stage.KEY_CO2: "CO2_rep", climate_stage.KEY_ENERGY: "FC_MJ", climate_stage.KEY_AIR: ["NOx"],
              climate_stage.KEY_MAX_RELATIVE_DIFFERENCE: climate_stage.DEFAULT_MAX_RELATIVE_DIFFERENCE,
              climate_stage.KEY_MAX_UNCLASSIFIED_SHARE: climate_stage.DEFAULT_MAX_UNCLASSIFIED_SHARE,
              climate_stage.KEY_MAX_NEGATIVE_LINK_SHARE: climate_stage.DEFAULT_MAX_NEGATIVE_LINK_SHARE}
    stages = {climate_stage.COMPUTE_STAGE: {"residents": 500, "residents_scaled": 1000.0,
                                            "long_path": "indicators_long.csv.gz",
                                            "link_zones_path": "link_zones.csv.gz", "zone_areas_path": "zone_areas.csv"},
              climate_stage.EMISSIONS_STAGE: {"summary": copy.deepcopy(_SUMMARY)},
              # A per-link file name the code cannot guess: it must take the name from the events result.
              climate_stage.EVENTS_STAGE: {"files": {"per_vehicle_type": "emissions_per_vehicle_type.csv",
                                                     "per_link": "per_link_named_by_events.csv"}},
              climate_stage.INPUTS_STAGE: {"lookups": copy.deepcopy(_LOOKUPS)}}
    context = _Context(tmp_path, values, stages)
    compute_dir = Path(context.path(climate_stage.COMPUTE_STAGE))
    pd.read_csv(io.StringIO(link_zones), dtype=str).to_csv(compute_dir / "link_zones.csv.gz", index=False)
    (compute_dir / "zone_areas.csv").write_text(zone_areas, encoding="utf-8")
    compute_long.to_csv(compute_dir / "indicators_long.csv.gz", index=False)
    per_link_file = Path(context.path(climate_stage.EVENTS_STAGE)) / "per_link_named_by_events.csv"
    per_link_file.write_text(per_link, encoding="utf-8")
    (per_link_file.parent / "emissions_per_vehicle_type.csv").write_text(_PER_VEHICLE_TYPE, encoding="utf-8")
    return context, values, per_link_file


# unit_case: "units_named" = the summary as braunschweig.emissions.summary writes it (unit_total per
# pollutant); the others must be refused instead of labelling a value with a wrong unit.
@pytest.mark.parametrize("unit_case", ["units_named", "unit_missing", "energy_as_air", "non_mass_unit",
                                       "energy_unit"])
def test_the_climate_stage_scales_per_resident_values_and_names_its_pollutants(tmp_path, unit_case):
    context, values, per_link_file = _climate_context(tmp_path, _PER_LINK, _LINK_ZONES, _ZONE_AREAS,
                                                      _gemeinde_long([]))
    summary = context.stages[climate_stage.EMISSIONS_STAGE]["summary"]["pollutants"]
    if unit_case == "energy_as_air":
        values[climate_stage.KEY_AIR] = ["NOx", "FC_MJ"]
        with pytest.raises(ValueError, match="FC_MJ"):
            climate_stage.execute(context)
        return
    refused = {"unit_missing": ("CO2_rep", None), "non_mass_unit": ("NOx", "thousand particles"),
               "energy_unit": ("FC_MJ", "kg")}
    if unit_case in refused:
        name, unit = refused[unit_case]
        if unit is None:
            del summary[name]["unit_total"]
        else:
            summary[name]["unit_total"] = unit
        with pytest.raises(ValueError, match=name):
            climate_stage.execute(context)
        return
    climate_stage.execute(context)
    long = pd.read_csv(tmp_path / "stage" / climate_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    report = json.loads((tmp_path / "stage" / climate_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert _value(long, "CI01", "CO2_rep") == pytest.approx(2.0)
    # CI03 is territorial: the CI14 study-area CO2 (a1 + a2 + b1 = 1200 kg; x lies outside) over the
    # scaled 1000 residents, never the whole-network 2000 kg nor the sample count (500).
    assert _value(long, "CI03", "territorial_per_resident") == pytest.approx(1.2)
    assert _value(long, "CI05", "NOx/per_resident") == pytest.approx(10.0)
    assert _value(long, "CI06", "FC_MJ") == pytest.approx(2.5)
    # CI15: 30 "kg" of FC_MJ = 30000 MJ = 8.33 MWh, whole network.
    assert _value(long, "CI15", "FC_MJ") == pytest.approx(30000 / 3600)
    # CI15 by technology: petrol 18000 + 3600 MJ = 6 MWh, diesel 7200 MJ = 2 MWh, electricity 1200 MJ;
    # a type unknown to the pre-check carries no energy here (the summary refuses one with energy) and is
    # only counted.
    assert _value(long, "CI15", "FC_MJ/petrol (4S)") == pytest.approx(6.0)
    assert _value(long, "CI15", "FC_MJ/diesel") == pytest.approx(2.0)
    assert _value(long, "CI15", "FC_MJ/electricity") == pytest.approx(1200 / 3600)
    assert not long["qualifier"].str.endswith("/unknown").any()
    # By vehicle class (#837), next to the unchanged totals above: CI01 in t, CI15 in MWh, CI04 per the
    # class's own vehicle-km (500 g for trucks, not the 150 g of the whole fleet).
    assert _value(long, "CI01", "CO2_rep/car") == pytest.approx(1.5)
    assert _value(long, "CI01", "CO2_rep/heavy_truck") == pytest.approx(0.5)
    assert _value(long, "CI04", "CO2_rep/heavy_truck") == pytest.approx(500.0)
    assert _value(long, "CI15", "FC_MJ/car") == pytest.approx(20000 / 3600)
    assert not long["qualifier"].str.endswith("/unclassified").any()
    assert report["vehicle_classes"]["sum_over_classes"]["CO2_rep"] == pytest.approx(2000.0)
    by_technology = report["energy_by_technology"]
    assert by_technology["unknown_vehicle_types_without_energy"] == ["mystery_type"]
    assert by_technology["sum_over_technologies_mwh"] == pytest.approx(by_technology["summary_total_mwh"])
    assert report["units"]["checked"] == {"CO2_rep": "kg", "NOx": "kg", "FC_MJ": "GJ"}
    assert report["per_link"]["file"].endswith("per_link_named_by_events.csv")
    # CI14 (hand-computed from _PER_LINK): grams -> t (CO2), MJ -> MWh, grams -> kg (NOx); x is outside.
    expected = {
        ("CO2_rep", "gemeinde", "03101000"): 0.8, ("CO2_rep", "gemeinde", "03151001"): 0.4,
        ("CO2_rep", "study_area", "study_area"): 1.2, ("CO2_rep", "kreis", "03151"): 0.4,
        ("FC_MJ", "gemeinde", "03101000"): 2.0, ("FC_MJ", "study_area", "study_area"): 4.0,
        ("NOx", "gemeinde", "03151001"): 3.0, ("NOx", "study_area", "study_area"): 6.0,
        # Density in t per km2: 0.8 / 2.0, 0.4 / 0.5, 1.2 / 2.5, and 0.8 on the 1 km2 grid cell gA.
        ("CO2_rep/per_km2", "gemeinde", "03101000"): 0.4, ("CO2_rep/per_km2", "gemeinde", "03151001"): 0.8,
        ("CO2_rep/per_km2", "study_area", "study_area"): 0.48, ("CO2_rep/per_km2", "grid_1km", "gA"): 0.8,
    }
    for (qualifier, system, zone), value in expected.items():
        assert _value(long, "CI14", qualifier, system=system, zone=zone) == pytest.approx(value), (qualifier, zone)
    ci14 = long[long["indicator_id"] == "CI14"]
    assert "unassigned" not in set(ci14["zone_id"]) and not ci14["qualifier"].str.startswith("PM2_5").any()
    per_link = report["per_link"]
    assert per_link["counts"] == {"links_in_emission_file": 4, "links_matched": 4, "links_outside_territory": 1}
    co2 = per_link["pollutants"]["CO2_rep"]
    assert co2["study_area_kg"] == pytest.approx(1200.0) and co2["all_links_kg"] == pytest.approx(2000.0)
    assert co2["summary_before_24h_kg"] == pytest.approx(2000.0)
    assert report["ci03"]["territorial_up_to_24h_kg"] == pytest.approx(1200.0)
    assert report["ci03"]["whole_network_total_kg"] == pytest.approx(2000.0)
    # A link of the emission file that the network does not know is a broken join key, never dropped.
    # Guards the emission chain makes unreachable: a type with energy unknown to the pre-check, or no
    # pre-check at all, stops the stage instead of writing an unknown row or a total only.
    vehicle_type_file = Path(context.path(climate_stage.EVENTS_STAGE)) / "emissions_per_vehicle_type.csv"
    vehicle_type_file.write_text(_PER_VEHICLE_TYPE.replace("mystery_type,FC_MJ,0", "mystery_type,FC_MJ,1200"),
                                 encoding="utf-8")
    with pytest.raises(ValueError, match="mystery_type"):
        climate_stage.execute(context)
    vehicle_type_file.write_text(_PER_VEHICLE_TYPE, encoding="utf-8")
    lookups = context.stages[climate_stage.INPUTS_STAGE]["lookups"]
    context.stages[climate_stage.INPUTS_STAGE]["lookups"] = None
    with pytest.raises(ValueError, match="no lookup pre-check"):
        climate_stage.execute(context)
    context.stages[climate_stage.INPUTS_STAGE]["lookups"] = lookups
    classes = context.stages[climate_stage.EMISSIONS_STAGE]["summary"].pop("vehicle_classes")
    with pytest.raises(ValueError, match="vehicle_classes"):
        climate_stage.execute(context)
    context.stages[climate_stage.EMISSIONS_STAGE]["summary"]["vehicle_classes"] = classes
    per_link_file.write_text(_PER_LINK + "zz,1,1,1,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="zz"):
        climate_stage.execute(context)
    values[climate_stage.KEY_AIR] = ["PM2_5"]
    with pytest.raises(ValueError, match="PM2_5"):
        climate_stage.execute(context)


# Hand-made output of the emission tool (CO2_rep in g, FC_MJ in MJ, already scaled) and driving per type
# (sample metres, sample size 0.1). "van" is an emitting type whose HBEFA category has no vehicle class.
_CLASS_EMISSIONS = """vehicleType,pollutant,value
car_petrol,CO2_rep,600000
car_petrol,FC_MJ,9000
default_car,CO2_rep,300000
default_car,FC_MJ,4500
heavy_truck,CO2_rep,900000
heavy_truck,FC_MJ,10800
Bus,CO2_rep,0
Bus,FC_MJ,0
"""
_CLASS_METERS = {"car_petrol": 40000.0, "default_car": 20000.0, "heavy_truck": 15000.0, "Bus": 5000.0}
_CLASS_TYPES = [
    {"type_id": "car_petrol", "category": "PASSENGER_CAR", "excluded": False, "expects_detailed": True, "fallback": False},
    {"type_id": "default_car", "category": "PASSENGER_CAR", "excluded": False, "expects_detailed": False},
    {"type_id": "heavy_truck", "category": "HEAVY_GOODS_VEHICLE", "excluded": False, "expects_detailed": False},
    {"type_id": "Bus", "category": "NON_HBEFA_VEHICLE", "excluded": True},
    {"type_id": "van", "category": "LIGHT_COMMERCIAL_VEHICLE", "excluded": False, "expects_detailed": False},
]


@pytest.mark.parametrize("with_van", [False, True])
def test_climate_rows_by_vehicle_class_add_up_and_use_their_own_vehicle_km(tmp_path, with_van):
    path = tmp_path / "emissions_per_vehicle_type.csv"
    path.write_text(_CLASS_EMISSIONS + ("van,CO2_rep,200000\nvan,FC_MJ,3600\n" if with_van else ""), encoding="utf-8")
    meters = {**_CLASS_METERS, **({"van": 10000.0} if with_van else {})}
    driven = {"by_type": {type_id: {"meters": value, "meters_after_day_end": 0.0} for type_id, value in meters.items()},
              "event_lines": 0, "unknown_vehicle_link_entries": 0, "unknown_vehicle_meters": 0.0}
    summary = emission_totals.summarize(emission_totals.read_per_vehicle_type(path), {"CO2_rep": 1.0, "FC_MJ": 1.0},
                                        driven, _CLASS_TYPES, 0.1)
    classes = summary["vehicle_classes"]
    # The classes plus "unclassified" add up to the totals (CO2 and energy); nothing is dropped.
    for pollutant in ("CO2_rep", "FC_MJ"):
        assert sum(entry["kilograms"][pollutant] for entry in classes.values()) == pytest.approx(
            summary["pollutants"][pollutant]["total_kg"])
    assert classes["unclassified"]["kilograms"]["CO2_rep"] == pytest.approx(200.0 if with_van else 0.0)
    assert summary["unclassified_vehicle_types"] == (["van"] if with_van else [])
    settings = {"co2": "CO2_rep", "energy": "FC_MJ", "max_unclassified_share": 0.0}
    if with_van:
        # 10 of 85 emitting sample km, 200 of 2000 kg CO2, 3600 of 27900 MJ: above the default bound of 0.
        with pytest.raises(ValueError, match="van"):
            climate_stage.vehicle_class_rows(summary, settings)
        settings["max_unclassified_share"] = 0.2
    rows, report = climate_stage.vehicle_class_rows(summary, settings)
    values = {(row["indicator_id"], row["qualifier"]): row["value"] for row in rows}
    # Cars: 900 kg over (40 + 20) / 0.1 = 600 km -> 1500 g/km; trucks 900 kg over 150 km -> 6000 g/km. Over all
    # emitting vehicle-km (750 or 850 km) the car value would be 1200 or about 1059 g/km.
    assert values == {
        ("CI01", "CO2_rep/car"): pytest.approx(0.9), ("CI01", "CO2_rep/heavy_truck"): pytest.approx(0.9),
        ("CI04", "CO2_rep/car"): pytest.approx(1500.0), ("CI04", "CO2_rep/heavy_truck"): pytest.approx(6000.0),
        ("CI15", "FC_MJ/car"): pytest.approx(13500 / 3600), ("CI15", "FC_MJ/heavy_truck"): pytest.approx(3.0),
    }
    assert report["sum_over_classes"]["CO2_rep"] == pytest.approx(1800.0)
    assert report["summary_total_kg"]["CO2_rep"] == pytest.approx(2000.0 if with_van else 1800.0)
    assert report["unclassified_shares"]["CO2_rep"] == pytest.approx(0.1 if with_van else 0.0)


def test_the_climate_stage_reads_the_cordon_corrected_files_and_bounds_negative_link_values(tmp_path):
    """Defects: CI14/CI15 read from the tool's uncorrected files while the summary totals are corrected
    (ADR-0209 B9), and the tiny negative NOx links of HBEFA's negative cold-start excess either crash the
    stage (the first real run lost CI14 NOx this way) or are clipped silently."""
    context, _, per_link_file = _climate_context(tmp_path, _PER_LINK, _LINK_ZONES, _ZONE_AREAS, _gemeinde_long([]))
    summary_dir = Path(context.path(climate_stage.EMISSIONS_STAGE))
    context.stages[climate_stage.EMISSIONS_STAGE]["files"] = {
        "per_link": "per_link_corrected.csv", "per_vehicle_type": "per_vehicle_type_corrected.csv"}
    # NOx on the links sums to 10000 g; -0.005 g is 5e-7 of it, inside the default bound of 1e-6.
    corrected = _PER_LINK.replace("a1,200000,3600,1000,1", "a1,100000,3600,1000.005,1") + "n,0,0,-0.005,0\n"
    (summary_dir / "per_link_corrected.csv").write_text(corrected, encoding="utf-8")
    (summary_dir / "per_vehicle_type_corrected.csv").write_text(
        _PER_VEHICLE_TYPE.replace("car_bev,FC_MJ,1200", "car_bev,FC_MJ,0"), encoding="utf-8")

    climate_stage.execute(context)

    long = pd.read_csv(tmp_path / "stage" / climate_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    report = json.loads((tmp_path / "stage" / climate_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert report["per_link"]["file"].endswith("per_link_corrected.csv")
    # a1 lost 100 kg CO2 in the corrected file: the study area holds 1100 kg, not the tool's 1200 kg.
    assert _value(long, "CI14", "CO2_rep", system="study_area", zone="study_area") == pytest.approx(1.1)
    assert report["energy_by_technology"]["file"].endswith("per_vehicle_type_corrected.csv")
    assert report["energy_by_technology"]["sum_over_technologies_mwh"] == pytest.approx(28800 / 3600)
    negative = report["per_link"]["negative_values"]["NOx"]
    assert negative["negative_links"] == 1 and negative["negative_sum"] == pytest.approx(-0.005)
    assert _value(long, "CI14", "NOx", system="study_area", zone="study_area") == pytest.approx(6.0)
    (summary_dir / "per_link_corrected.csv").write_text(corrected.replace("-0.005", "-1"), encoding="utf-8")
    with pytest.raises(ValueError, match="NOx has 1 negative link values"):
        climate_stage.execute(context)


def test_the_climate_stage_follows_the_settlement_type_column_of_the_link_zones(tmp_path):
    # a1 starts in a unit of type 1 (0.5 km2), b1 in type 2 (0.25 km2), a2 and n in no unit, x outside the territory.
    link_zones = """link,study_area,kreis,gemeinde,grid_1km,regiostar7,settlement_type
a1,study_area,03101,03101000,gA,72,1
a2,study_area,03101,03101000,gA,72,outside_settlement_units
n,study_area,03101,03101000,gA2,72,outside_settlement_units
b1,study_area,03151,03151001,gB,77,2
x,unassigned,unassigned,unassigned,unassigned,unassigned,unassigned
"""
    zone_areas = _ZONE_AREAS + "settlement_type,1,0.5\nsettlement_type,2,0.25\n"
    context, _, _ = _climate_context(tmp_path, _PER_LINK, link_zones, zone_areas, _gemeinde_long([]))
    climate_stage.execute(context)
    long = pd.read_csv(tmp_path / "stage" / climate_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    system = "settlement_type"
    # CO2: a1 0.2 t, b1 0.4 t, the outside class a2 0.6 t; per km2 0.2 / 0.5 and 0.4 / 0.25.
    assert _value(long, "CI14", "CO2_rep", system=system, zone="1") == pytest.approx(0.2)
    assert _value(long, "CI14", "CO2_rep", system=system, zone="outside_settlement_units") == pytest.approx(0.6)
    assert _value(long, "CI14", "CO2_rep/per_km2", system=system, zone="2") == pytest.approx(1.6)
    # The outside class has no area: its totals are written, a density row is not (and nothing raises).
    density = long[(long["zone_system"] == system) & (long["qualifier"] == "CO2_rep/per_km2")]
    assert set(density["zone_id"]) == {"1", "2"}


def test_the_climate_stage_checks_the_hypotheses_the_compute_stage_cannot(tmp_path, monkeypatch):
    # 22 municipalities with one link each; CO2 falls with density US01 except for one swapped
    # adjacent pair, so the hand-computed Spearman rho is -(1 - 6 * 2 / (n (n^2 - 1))).
    n = 22
    zones = [f"0310{index:04d}" for index in range(n)]
    co2_tonnes = [100.0 - index for index in range(n)]
    co2_tonnes[0], co2_tonnes[1] = co2_tonnes[1], co2_tonnes[0]
    per_link = "linkId,CO2_rep,FC_MJ,NOx\n" + "".join(
        f"l{index},{tonnes * 1e6},3600,1000\n" for index, tonnes in enumerate(co2_tonnes))
    link_zones = "link,study_area,kreis,gemeinde,grid_1km,regiostar7\n" + "".join(
        f"l{index},study_area,03101,{zone},g{index},72\n" for index, zone in enumerate(zones))
    zone_areas = ("zone_system,zone_id,area_km2\nstudy_area,study_area,22\nkreis,03101,22\nregiostar7,72,22\n"
                  + "".join(f"gemeinde,{zone},1.0\n" for zone in zones))
    # The compute stage produced US01 and MB17: H01 (US01 -> MB17) is its own and must not be repeated.
    compute_long = _gemeinde_long([("US01", zone, float(index)) for index, zone in enumerate(zones)]
                                  + [("MB17", zone, float(index)) for index, zone in enumerate(zones)])
    catalogue = copy.deepcopy(catalogue_module.load())
    catalogue["hypotheses"].append({"id": "HX", "explanatory": "US01", "outcome": "CI14:CO2_rep",
                                    "expected_sign": "-", "mechanism": "mechanistic"})
    monkeypatch.setattr(catalogue_module, "load", lambda: catalogue)
    context, _, _ = _climate_context(tmp_path, per_link, link_zones, zone_areas, compute_long)
    result = climate_stage.execute(context)
    relations = pd.read_csv(tmp_path / "stage" / result["relations_path"]).set_index("hypothesis_id")
    report = json.loads((tmp_path / "stage" / climate_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert list(relations.columns) == relations_module.COLUMNS[1:]
    assert relations.loc["HX", "status"] == "computed" and relations.loc["HX", "n_municipalities"] == n
    assert relations.loc["HX", "spearman_rho"] == pytest.approx(-(1 - 6 * 2 / (n * (n ** 2 - 1))))
    assert str(relations.loc["HX", "observed_sign_matches"]) == "True"
    assert "H01" not in relations.index
    for hypothesis in ("H09", "H10"):  # CI07 does not exist yet: honest, not invented
        assert relations.loc[hypothesis, "status"] == "indicator_missing"
        assert report["relations"]["status"][hypothesis] == "indicator_missing"
    assert report["relations"]["status"]["HX"] == "computed"
