"""Tests for braunschweig.synthesis.shift_days.places and ...workplace_places_stage
(issue #709, ADR-0219 decision 9).

The fixtures use the vocabulary of the stage: the cleaned use class ``bosserhof_class_clean`` of
``braunschweig.data.building_potentials`` and the cleaned classes of ``shift_place_types.csv``.
"""
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import pandas as pd
import pytest
import yaml
from shapely.geometry import Point

from braunschweig.synthesis.shift_days import place_fit
from braunschweig.synthesis.shift_days import places as P
from braunschweig.synthesis.shift_days import workplace_places_stage as S

REPO = Path(__file__).resolve().parents[1]
TYPES_CSV = REPO / "eqasim-data" / "data" / "braunschweig" / "svb" / "shift_place_types.csv"
SITES_CSV = REPO / "eqasim-data" / "data" / "braunschweig" / "svb" / "workplace_pinned_sites.csv"


def _inputs():
    workplaces = pd.DataFrame({"location_id": ["w1", "w2", "w3", "w4", "w5"],
                               "building_id": pd.array([1, 2, 3, None, None], dtype="Int64"),
                               "fake": [False, False, False, True, False],
                               "commune_id": ["03101000", "03101000", "03102000", "03101000", "EXT03241001"]})
    buildings = pd.DataFrame({"building_id": [1, 2, 3], "source_building_id": ["b1", "b2", "b3"],
                              "bosserhof_class_clean": ["hospitals", "normal office",
                                                        "industrial operations production"]})
    types = pd.DataFrame({"bosserhof_class": ["hospitals", "normal office", "industrial operations production"],
                          "place_type": ["care", "other", "production"]})
    sites = pd.DataFrame({"site_id": ["plant"], "building_ids": ["b3"]})
    return workplaces, buildings, types, sites


def test_the_type_comes_from_the_building_and_the_site_only_names_it():
    out = P.places_of_workplaces(*_inputs()).set_index("location_id")
    assert out.loc["w1", ["place_type", "is_shift_place", "town"]].tolist() == ["care", True, "03101000"]
    assert out.loc["w2", ["place_type", "is_shift_place"]].tolist() == ["other", False]
    assert out.loc["w3", ["place_type", "is_shift_place", "site_id"]].tolist() == ["production", True, "plant"]
    assert out.loc[["w4", "w5"], "has_place"].tolist() == [False, False]
    # no place: type other, no shift place, no site
    assert out.loc[["w4", "w5"], "place_type"].tolist() == ["other", "other"]
    assert out.loc[["w4", "w5"], "is_shift_place"].tolist() == [False, False]
    assert out.loc[["w4", "w5"], "site_id"].tolist() == ["", ""]
    assert out.loc[["w1", "w2"], "site_id"].tolist() == ["", ""]


def test_the_columns_and_the_row_order_are_the_contract():
    workplaces = _inputs()[0]
    out = P.places_of_workplaces(*_inputs())
    assert out.columns.tolist() == ["location_id", "has_place", "place_type", "is_shift_place", "town", "site_id"]
    assert out["location_id"].tolist() == workplaces["location_id"].tolist()


def test_the_weights_follow_the_place_type_only():
    places = P.places_of_workplaces(*_inputs())
    weights = P.place_weights(places, {"early": 6.0, "late": 50.0, "evening": 50.0}).set_index("location_id")
    assert weights.loc["w1", ["weight_early", "weight_late"]].tolist() == [6.0, 50.0]
    assert weights.loc["w3", "weight_evening"] == 50.0
    assert weights.loc["w2", "weight_late"] == 1.0 and weights.loc["w4", "weight_late"] == 1.0


def test_the_weights_need_all_three_classes():
    places = P.places_of_workplaces(*_inputs())
    with pytest.raises(ValueError, match="evening"):
        P.place_weights(places, {"early": 6.0, "late": 50.0})


def test_a_use_class_missing_from_the_type_table_raises_and_names_it():
    workplaces, buildings, types, sites = _inputs()
    buildings.loc[1, "bosserhof_class_clean"] = "space port"
    with pytest.raises(ValueError, match="space port"):
        P.places_of_workplaces(workplaces, buildings, types, sites)


def test_a_building_in_two_sites_raises():
    workplaces, buildings, types, _ = _inputs()
    sites = pd.DataFrame({"site_id": ["plant", "yard"], "building_ids": ["b3", "b2| b3"]})
    with pytest.raises(ValueError, match="b3") as error:
        P.places_of_workplaces(workplaces, buildings, types, sites)
    assert "plant" in str(error.value) and "yard" in str(error.value)


def test_a_workplace_with_a_building_the_file_does_not_hold_raises():
    workplaces, buildings, types, sites = _inputs()
    workplaces.loc[0, "building_id"] = 99
    with pytest.raises(ValueError, match="99"):
        P.places_of_workplaces(workplaces, buildings, types, sites)


def test_a_real_workplace_without_a_building_raises_and_names_the_building_potentials():
    workplaces, buildings, types, sites = _inputs()
    workplaces.loc[1, "building_id"] = pd.NA
    with pytest.raises(ValueError, match="building potentials"):
        P.places_of_workplaces(workplaces, buildings, types, sites)


def test_a_site_without_building_ids_is_reported_as_not_locatable():
    workplaces, buildings, types, _ = _inputs()
    sites = pd.DataFrame({"site_id": ["plant", "shop", "empty_site", "far_away"],
                          "building_ids": ["b3", "b1|b2", "", "zz9"],
                          "status": ["apply", "apply", "apply", "review"]})
    places = P.places_of_workplaces(workplaces, buildings, types, sites)
    assert places.set_index("location_id").loc["w3", "site_id"] == "plant"
    coverage = P.site_coverage(places, buildings, sites)
    assert coverage["sites_not_locatable"] == ["empty_site"]
    # a site whose ids the building file does not hold is not located, and not "not locatable" either
    assert coverage["sites_with_unknown_building_ids"] == {"far_away": ["zz9"]}
    assert coverage["sites_located"] == 2 and coverage["sites_total"] == 4
    assert coverage["sites_without_workers"] == []


def test_a_located_site_without_workers_is_listed_apart():
    workplaces, buildings, types, _ = _inputs()
    sites = pd.DataFrame({"site_id": ["plant", "lonely"], "building_ids": ["b3", "b1"]})
    workplaces = workplaces[workplaces["building_id"] != 1]
    places = P.places_of_workplaces(workplaces, buildings, types, sites)
    coverage = P.site_coverage(places, buildings, sites)
    assert coverage["sites_without_workers"] == ["lonely"]
    assert coverage["sites_not_locatable"] == []


def test_a_workplace_frame_with_a_repeated_index_label_is_placed_by_position():
    workplaces, buildings, types, sites = _inputs()
    expected = P.places_of_workplaces(workplaces, buildings, types, sites)
    repeated = workplaces.copy()
    repeated.index = [0, 0, 1, 1, 1]
    out = P.places_of_workplaces(repeated, buildings, types, sites)
    pd.testing.assert_frame_equal(out, expected)


def test_a_duplicate_site_id_raises():
    workplaces, buildings, types, _ = _inputs()
    sites = pd.DataFrame({"site_id": ["plant", "plant"], "building_ids": ["b3", "b1"]})
    with pytest.raises(ValueError, match="plant"):
        P.places_of_workplaces(workplaces, buildings, types, sites)


def test_the_committed_tables_cover_each_other():
    """The committed type table reads, and the pinned-sites table is accepted with its real columns."""
    types = place_fit.read_place_types(TYPES_CSV)
    sites = pd.read_csv(SITES_CSV, dtype=str, keep_default_na=False)
    assert set(types["place_type"]) <= set(place_fit.PLACE_TYPES)
    assert {"site_id", "building_ids", "status"} <= set(sites.columns)
    buildings = pd.DataFrame({"building_id": [0], "source_building_id": ["not a site building"],
                              "bosserhof_class_clean": [types["bosserhof_class"].iloc[0]]})
    workplaces = pd.DataFrame({"location_id": ["w"], "building_id": pd.array([0], dtype="Int64"),
                               "fake": [False], "commune_id": ["03101000"]})
    out = P.places_of_workplaces(workplaces, buildings, types, sites)
    assert out["site_id"].tolist() == [""]


# ---------------------------------------------------------------------------------------------- stage
def _stage_context(tmp_path, workplaces, buildings, *, sites_path=None, types_path=None, extra_config=None):
    building_file = tmp_path / "buildings.gpkg"
    building_file.write_bytes(b"not really a geopackage")
    out_dir = tmp_path / "cache"
    out_dir.mkdir()
    config = {"data_path": str(tmp_path), "building_potentials_path": "buildings.gpkg",
              "work_building_potentials": True, "braunschweig.shift_days.excluded_site_buildings": [],
              S.KEY_PLACE_TYPES_PATH: str(types_path or TYPES_CSV), S.KEY_SITES_PATH: str(sites_path),
              **(extra_config or {})}
    stages = {"braunschweig.locations.work": workplaces, "braunschweig.data.building_potentials": buildings}
    # ExecuteContext.config and ValidateContext.config of synpp take the key alone: a second argument must fail here
    # as it does in a real run (tests/test_execute_context_config_contract.py guards the source as well).
    return SimpleNamespace(config=lambda key: config[key], stage=lambda name: stages[name],
                           path=lambda: str(out_dir)), out_dir


def _stage_frames():
    workplaces, buildings, types, sites = _inputs()
    workplaces = gpd.GeoDataFrame(workplaces, geometry=[Point(i, i) for i in range(len(workplaces))],
                                  crs="EPSG:25832")
    buildings = gpd.GeoDataFrame(buildings, geometry=[Point(i, i) for i in range(len(buildings))],
                                 crs="EPSG:25832")
    return workplaces, buildings, types, sites


def _write_tables(tmp_path):
    types_path = tmp_path / "types.csv"
    types_path.write_text("# comment\nbosserhof_class,place_type\nhospitals,care\nnormal office,other\n"
                          "industrial operations production,production\n")
    sites_path = tmp_path / "sites.csv"
    sites_path.write_text("site_id,ags,building_ids,headcount,status\nplant,03102000,b3,10,apply\n"
                          "ghost,03102000,,10,review\n")
    return types_path, sites_path


@pytest.mark.parametrize("site, hospital, nursery", [
    ("klinikum_peine", "DENIAL6100001cDm", "DENIAL6100001eLb"),
    ("klinikum_braunschweig", "DENIAL0100002D8Z", "DENIAL01000051ld"),
    ("klinikum_wolfsburg", "DENIAL9100005JQe", "DENIAL9100005Na5"),
    ("klinikum_wolfsburg", "DENIAL9100005JQe", "DENIAL9100005LI9"),
])
def test_nursery_keeps_its_workplace_but_not_the_hospital_reservation(tmp_path, site, hospital, nursery):
    production = yaml.safe_load((REPO / "configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
    key = "braunschweig.shift_days.excluded_site_buildings"
    workplaces, buildings, _, _ = _stage_frames()
    buildings["source_building_id"] = [hospital, nursery, "unrelated"]
    buildings["bosserhof_class_clean"] = ["hospitals", "kindergartens", "kindergartens"]
    config = {key: production.get(key, [])}
    context, _ = _stage_context(tmp_path, workplaces, buildings, sites_path=SITES_CSV, extra_config=config)
    result = S.execute(context).set_index("location_id")
    assert result.loc["w1", ["site_id", "place_type"]].tolist() == [site, "care"]
    assert result.loc["w2", ["site_id", "place_type", "has_place"]].tolist() == ["", "other", True]
    assert result.at["w3", "site_id"] == ""
    config[key].clear()
    old = S.execute(context).set_index("location_id")
    assert old.at["w2", "site_id"] == site
    old.at["w2", "site_id"] = ""
    pd.testing.assert_frame_equal(result, old)
    config[key].append("stale-id")
    with pytest.raises(ValueError, match="stale-id"):
        S.execute(context)


def test_the_stage_runs_without_a_weights_table(tmp_path):
    types_path, sites_path = _write_tables(tmp_path)
    workplaces, buildings, _, _ = _stage_frames()
    context, out_dir = _stage_context(tmp_path, workplaces, buildings, types_path=types_path, sites_path=sites_path)
    out = S.execute(context)  # no weights key in the config: a KeyError would be raised by the stub
    assert out.columns.tolist() == ["location_id", "has_place", "place_type", "is_shift_place", "town", "site_id"]
    assert not [c for c in out.columns if c.startswith("weight")]
    assert out.set_index("location_id").loc["w3", "site_id"] == "plant"

    report = json.loads((out_dir / "workplace_places_stage_report.json").read_text())
    assert report["workplaces"] == 5
    assert report["without_place"] == {"total": 2, "synthetic_centroid": 1, "external": 1}
    assert report["by_place_type"] == {"production": 1, "logistics": 0, "care": 1, "other": 3}
    assert report["in_a_site"] == 1
    assert report["sites"]["sites_not_locatable"] == ["ghost"]
    assert set(report["digests"]) == {"building_file", "place_type_table", "pinned_sites_table"}
    assert all(len(value) == 64 for value in report["digests"].values())


def test_the_stage_digests_follow_the_content_of_the_tables(tmp_path):
    types_path, sites_path = _write_tables(tmp_path)
    workplaces, buildings, _, _ = _stage_frames()
    context, out_dir = _stage_context(tmp_path, workplaces, buildings, types_path=types_path, sites_path=sites_path)
    before = S.validate(context)
    sites_path.write_text(sites_path.read_text() + "other_plant,03102000,b2,10,apply\n")
    after = S.validate(context)
    assert before["files"]["pinned_sites_table"] != after["files"]["pinned_sites_table"]
    assert before["files"]["place_type_table"] == after["files"]["place_type_table"]
    assert before["modules"] == after["modules"]


def test_the_stage_logs_the_counts(tmp_path, caplog):
    types_path, sites_path = _write_tables(tmp_path)
    workplaces, buildings, _, _ = _stage_frames()
    context, _ = _stage_context(tmp_path, workplaces, buildings, types_path=types_path, sites_path=sites_path)
    with caplog.at_level(logging.INFO):
        S.execute(context)
    assert any("without a place" in record.getMessage() for record in caplog.records)


def test_a_missing_sites_file_raises(tmp_path):
    types_path, _ = _write_tables(tmp_path)
    workplaces, buildings, _, _ = _stage_frames()
    context, _ = _stage_context(tmp_path, workplaces, buildings, types_path=types_path,
                                sites_path=tmp_path / "missing.csv")
    with pytest.raises(FileNotFoundError, match="missing.csv"):
        S.execute(context)
    with pytest.raises(FileNotFoundError, match="missing.csv"):
        S.validate(context)


def test_the_stage_declares_its_keys_and_refuses_a_switched_off_building_potentials_at_dag_time():
    declared = {}  # key -> the default configure() declares it with
    run_config = {}  # the values the run's config file sets; an absent key takes its declared default

    def config(key, default=None):  # the configure() form: a key with its default
        declared[key] = default
        return run_config.get(key, default)

    stages = []
    context = SimpleNamespace(config=config, stage=stages.append)
    S.configure(context)
    assert declared[S.KEY_SITES_PATH] == S.DEFAULT_SITES_PATH
    assert declared[S.KEY_PLACE_TYPES_PATH] == S.DEFAULT_PLACE_TYPES_PATH
    assert {"data_path", "building_potentials_path", "work_building_potentials"} <= set(declared)
    assert stages == ["braunschweig.locations.work", "braunschweig.data.building_potentials"]
    run_config["work_building_potentials"] = False
    with pytest.raises(ValueError, match="building potentials"):
        S.configure(context)


def test_the_stage_with_the_building_potentials_switched_off_says_so(tmp_path):
    types_path, sites_path = _write_tables(tmp_path)
    workplaces, buildings, _, _ = _stage_frames()
    context, _ = _stage_context(tmp_path, workplaces, buildings, types_path=types_path, sites_path=sites_path,
                                extra_config={"work_building_potentials": False})
    with pytest.raises(ValueError, match="building potentials"):
        S.execute(context)


def test_the_production_config_sets_the_place_table_keys_to_the_code_defaults():
    # A key configure() declares but the production config omits is invisible to anyone reading the config, and a
    # default that drifts from the config value changes a hand run silently.
    production = yaml.safe_load((REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"]
    for key, default in ((S.KEY_PLACE_TYPES_PATH, S.DEFAULT_PLACE_TYPES_PATH), (S.KEY_SITES_PATH, S.DEFAULT_SITES_PATH)):
        assert key in production, key
        assert Path(production[key]) == Path(default), key


@pytest.mark.parametrize("module_name", ["braunschweig.data.building_potentials",
                                         "braunschweig.synthesis.shift_days.workplace_places_stage",
                                         "braunschweig.synthesis.shift_days.workplace_exchange_stage"])
def test_the_building_potentials_default_is_the_production_release(module_name):
    # A hand run without the key must read the file production reads, not the superseded delivery.
    import importlib

    production = yaml.safe_load((REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"]
    declared = {}

    def config(key, default=None):
        declared[key] = default
        return {"work_building_potentials": True}.get(key, default)

    importlib.import_module(module_name).configure(SimpleNamespace(config=config, stage=lambda *a, **k: None))
    assert declared["building_potentials_path"] == production["building_potentials_path"]
