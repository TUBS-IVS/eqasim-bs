"""Indicator catalogue and post-run indicator stages (UCFL MOB-03..07).

Expected values are hand-computed from the synthetic archive described in
``tests/indicators_archive.py`` (sample size 0.5, so totals are scaled by 2).
"""
from __future__ import annotations

import copy
import json

import pandas as pd
import pytest

from braunschweig.indicators import catalogue as catalogue_module
from braunschweig.indicators import climate as climate_stage
from braunschweig.indicators import compute as compute_stage
from tests import indicators_archive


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
    assert result["residents_scaled"] == pytest.approx(6.0)
    assert report["coverage"]["produced"] == sorted(set(long["indicator_id"]))


@pytest.mark.parametrize("defect", ["status", "source", "hypothesis", "crosswalk"])
def test_a_defective_catalogue_is_refused(defect):
    catalogue = copy.deepcopy(catalogue_module.load())
    if defect == "status":
        catalogue["indicators"][0]["model"]["status"] = "done"
    elif defect == "source":
        catalogue["indicators"][0]["sources"] = ["NO_SUCH_SOURCE"]
    elif defect == "hypothesis":
        catalogue["hypotheses"][0]["outcome"] = "XX99"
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
