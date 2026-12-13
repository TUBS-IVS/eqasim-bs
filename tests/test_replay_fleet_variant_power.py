"""Keep the archived population fixed across paired engine choices."""

import pandas as pd
import pytest

from scripts.replay_fleet_variant_power import home_codes, resident_cars, compare_cells, replay, validate_model_pair


def test_model_replay_refuses_to_replace_its_own_baseline(tmp_path):
    from types import SimpleNamespace

    baseline = tmp_path / "on.parquet"
    baseline.write_bytes(b"previous run")
    with pytest.raises(ValueError, match="baseline"):
        replay(SimpleNamespace(baseline=baseline, output=tmp_path))
    assert baseline.read_bytes() == b"previous run"


def test_model_replay_accepts_local_permutation_but_rejects_district_drift():
    cars = pd.DataFrame(dict(vehicle_id=list("abc"), household_id=[1, 1, 2],
                             kreis_ags5=["03101", "03101", "03102"], segment="small",
                             powertrain="petrol", age_band=["under_5", "30_plus", "30_plus"],
                             brand="VW", model=["Golf", "Polo", "Golf"]))
    validate_model_pair(cars, cars.assign(model=["Polo", "Golf", "Golf"]))
    with pytest.raises(AssertionError):
        validate_model_pair(cars, cars.assign(model=["Golf", "Golf", "Polo"]))


def test_model_replay_preserves_headlines_by_age_and_substages_across_ages():
    cars = pd.DataFrame(dict(vehicle_id=list("abc"), household_id=[1, 1, 2],
                             kreis_ags5="03101", segment="minis", powertrain="petrol",
                             age_band=["under_5", "5_to_9", "5_to_9"], brand="VW", model="Up",
                             economic_status="high", euro_class=["euro6", "euro6", "euro5"],
                             euro6_substage=["euro6d", "euro6ab", "not_applicable"]))
    validate_model_pair(cars, cars.assign(euro6_substage=["euro6ab", "euro6d", "not_applicable"]))
    with pytest.raises(AssertionError):
        validate_model_pair(cars, cars.assign(euro_class=["euro5", "euro6", "euro6"]))
    with pytest.raises(AssertionError):
        validate_model_pair(cars, cars.assign(euro6_substage=["euro6d", "euro6d", "not_applicable"]))


def test_restore_original_municipality_across_boundary_geocoding_differences():
    homes = pd.DataFrame({"household_id": range(6), "number_of_cars": [1, 1, 1, 1, 1, 0],
                          "commune_id": ["03101000", "03101000", None, "03102000", "03102000", None]})
    cars = pd.DataFrame({"household_id": range(5), "kreis_ags5": [3101, 3101, 3101, 3102, 3102],
                         "gemeinde": ["A", "A", "A", "B", "B"]})
    codes = home_codes(homes, cars)
    assert codes.iloc[2] == "03101000"
    assert pd.isna(codes.iloc[5])
    cars.loc[2, "household_id"] = 1
    with pytest.raises(ValueError, match="counts"):
        home_codes(homes, cars)


def test_paired_population_excludes_routing_cars_and_preserves_every_household_count():
    homes = pd.DataFrame({"household_id": [1, 2], "number_of_cars": [2, 0]})
    frame = pd.DataFrame({"type_id": ["one", "two", "default_car"], "household_id": [1, 1, 1],
                          "vehicle_id": ["a", "b", "c"]})
    assert resident_cars(frame, homes).vehicle_id.tolist() == ["a", "b"]
    with pytest.raises(ValueError, match="counts"):
        resident_cars(frame.iloc[1:], homes)


def test_survey_comparison_weights_observations_and_suppresses_sparse_state_means():
    survey = pd.DataFrame({"H_ID": range(60), "BLAND": [3] * 10 + [5] * 50,
                           "A_KW": [80] * 30 + [110] * 30, "A_GEW": [2] * 30 + [1] * 30,
                           "powertrain": "petrol", "age_band": "under_5"})
    paired = pd.DataFrame({"powertrain": ["petrol", "petrol"], "age_band": "under_5",
                           "before_kw": [100, 110], "after_kw": [70, 110]})
    row = compare_cells(paired, survey).query("age_band == 'under_5'").iloc[0]
    assert row.de_kw == pytest.approx(90)
    assert row.de_high_pct == pytest.approx(100 / 3)
    assert pd.isna(row.ni_kw)
    assert row.before_high_pct == 100
    assert row.after_kw == pytest.approx(90)
    assert row.after_tv_pct == pytest.approx(100 / 6)
