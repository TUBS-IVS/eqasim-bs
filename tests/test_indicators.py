"""Indicator catalogue and post-run indicator stages (UCFL MOB-03..07).

Expected values are hand-computed from the synthetic archive described in
``tests/indicators_archive.py`` (sample size 0.5, so totals are scaled by 2).
"""
from __future__ import annotations

import copy
import gzip
import json

import numpy as np
import pandas as pd
import pytest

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
        folder = self.tmp_path / "stage"
        folder.mkdir(exist_ok=True)
        return str(folder)


@pytest.fixture(scope="module")
def computed(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("indicators")
    indicators_archive.write_archive(tmp_path / "output")
    values = dict(compute_stage.DEFAULTS, output_path=str(tmp_path / "output"))
    stages = {compute_stage.MUNICIPALITIES_STAGE: indicators_archive.municipalities(),
              compute_stage.REGIOSTAR_STAGE: indicators_archive.regiostar()}
    context = _Context(tmp_path, values, stages)
    result = compute_stage.execute(context)
    stage_dir = tmp_path / "stage"
    long = pd.read_csv(stage_dir / compute_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    report = json.loads((stage_dir / compute_stage.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    return result, long, report


def _value(long, indicator, qualifier="", system="study_area", zone="study_area", dimension="all", group="all"):
    rows = long[(long["indicator_id"] == indicator) & (long["qualifier"] == qualifier)
                & (long["zone_system"] == system) & (long["zone_id"] == zone)
                & (long["group_dimension"] == dimension) & (long["group_value"] == group)]
    assert len(rows) == 1, (indicator, qualifier, system, zone, len(rows))
    return float(rows["value"].iloc[0])


def test_the_compute_stage_reproduces_the_hand_computed_indicators(computed):
    result, long, report = computed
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
    assert report["coverage"]["produced"] == sorted(set(long["indicator_id"]))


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
    values = dict(compute_stage.DEFAULTS, output_path=str(tmp_path / "output"))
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


def test_income_quintiles_keep_households_together_and_never_rank_an_unknown_income():
    incomes = pd.Series([1000.0, 1000.0, 2000.0, 3000.0, 4000.0, 5000.0, np.nan])
    quintiles = groups_module.income_quintiles(incomes)
    assert quintiles.iloc[0] == quintiles.iloc[1]
    assert quintiles.iloc[6] == "unknown" and quintiles.iloc[5] == "q5"


def test_the_setting_defaults_of_the_catalogue_are_those_of_the_stage():
    settings = catalogue_module.load()["settings"]
    shared = [key for key in settings if key in compute_stage.DEFAULTS]
    assert len(shared) >= 8
    for key in shared:
        assert settings[key]["default"] == compute_stage.DEFAULTS[key], key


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


@pytest.mark.parametrize("defect", ["status", "source", "hypothesis", "unsourced_hypothesis",
                                    "mechanism", "confounder", "crosswalk"])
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
    else:
        catalogue["literature_crosswalk"].append({"source": "x", "name": "y"})
    with pytest.raises(ValueError, match="catalogue.yml is invalid"):
        catalogue_module.validate_catalogue(catalogue)


def test_code_and_catalogue_cannot_drift():
    catalogue = catalogue_module.load()
    computed_ids = catalogue_module.ids_with_status(catalogue, "computed")
    with pytest.raises(ValueError, match="not produced"):
        catalogue_module.check_coverage(catalogue, computed_ids - {"US01"})
    with pytest.raises(ValueError, match="produced but not catalogued"):
        catalogue_module.check_coverage(catalogue, computed_ids | {"CI01"})


def test_the_climate_stage_scales_per_resident_values_and_names_its_pollutants(tmp_path):
    summary = {"pollutants": {
        "CO2_rep": {"total_kg": 2000.0, "gram_per_vehicle_km": 150.0},
        "FC_MJ": {"total_kg": 30.0, "gram_per_vehicle_km": 2.5},
        "NOx": {"total_kg": 10.0, "gram_per_vehicle_km": 0.3},
    }}
    values = {climate_stage.KEY_CO2: "CO2_rep", climate_stage.KEY_ENERGY: "FC_MJ", climate_stage.KEY_AIR: ["NOx"]}
    stages = {climate_stage.COMPUTE_STAGE: {"residents": 500, "residents_scaled": 1000.0},
              climate_stage.EMISSIONS_STAGE: {"summary": summary}}
    climate_stage.execute(_Context(tmp_path, values, stages))
    long = pd.read_csv(tmp_path / "stage" / climate_stage.LONG_FILE_NAME, keep_default_na=False,
                       dtype={"zone_id": str, "qualifier": str})
    assert _value(long, "CI01", "CO2_rep") == pytest.approx(2.0)
    # The sample count (500) must not be used: per resident divides by the scaled 1000.
    assert _value(long, "CI03", "territorial_per_resident") == pytest.approx(2.0)
    assert _value(long, "CI05", "NOx/per_resident") == pytest.approx(10.0)
    assert _value(long, "CI06", "FC_MJ") == pytest.approx(2.5)
    values[climate_stage.KEY_AIR] = ["PM2_5"]
    with pytest.raises(ValueError, match="PM2_5"):
        climate_stage.execute(_Context(tmp_path, values, stages))
