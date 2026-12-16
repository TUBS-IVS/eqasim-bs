"""Desired distances of secondary legs: no inherited mode factors, level by home region type (ADR-0260)."""
import types

import numpy as np
import pandas as pd
import pytest
from synpp.pipeline import ConfigurationContext

from braunschweig.popsim import distance_distributions as dd
from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from braunschweig.synthesis.locations.secondary_chainsolvers.distance_sampling import _rda_sample_distances
from tests.test_secondary_fixed_anchor_distances import _problems, _state, _trips
from tests.test_secondary_stage_options_survive_flatten import _production_config

CITY, VILLAGE, RARE = 72, 77, 75
HVM_CAR, HVM_WALK = 4, 1
DURATION_MINUTES = 10


def _mid_wege(*, n_per_region=150, n_rare=20, city_km=4.0, village_km=8.0):
    """Home-shop-home diaries with one duration, so every (purpose, mode) has one travel-time band."""
    rows = []
    household = 0
    for hvm in (HVM_CAR, HVM_WALK):
        for region, n, km in ((CITY, n_per_region, city_km), (VILLAGE, n_per_region, village_km),
                              (RARE, n_rare, 6.0)):
            for _ in range(n):
                household += 1
                for leg, purpose in ((1, 4), (2, 8)):
                    rows.append(dict(H_ID=household, P_ID=1, W_ID=leg, W_ZWECK=purpose, hvm_imp=hvm,
                                     wegkm_imp=km, W_SZS=8 + leg, W_SZM=0, W_AZS=8 + leg, W_AZM=DURATION_MINUTES,
                                     W_GEW=1.0, W_ZWD=501 if purpose == 4 else 0, RegioStaR7=region))
    return pd.DataFrame(rows)


def _region_layers(wege=None, **kwargs):
    return dd.run(_mid_wege() if wege is None else wege, by_purpose=True, shop_daily_split=True,
                  region_factors=True, **{"region_factor_modes": ("car",), **kwargs})


# --- estimation --------------------------------------------------------------------------------

def test_factor_is_the_regional_mean_relative_to_the_pool_in_the_same_bands():
    factors = _region_layers()["shop"]["car"]["region_factors"]
    pooled_km = (150 * 4.0 + 150 * 8.0 + 20 * 6.0) / 320
    assert factors[CITY] == pytest.approx(4.0 / pooled_km)
    assert factors[VILLAGE] == pytest.approx(8.0 / pooled_km)


def test_band_composition_alone_gives_no_regional_factor():
    """A region with more long-duration legs, but the same distance at each duration, is not scaled."""
    wege = _mid_wege(n_per_region=600, n_rare=0, city_km=5.0, village_km=5.0)
    household = wege.H_ID.to_numpy()
    long_leg = np.where(wege.RegioStaR7.eq(CITY), household % 4 == 0, household % 4 != 0)
    wege.loc[long_leg, "W_AZM"] = 40
    wege.loc[long_leg, "wegkm_imp"] = 20.0
    layer = _region_layers(wege)["shop"]["car"]
    assert len(layer["distributions"]) == 2
    assert layer["region_factors"][CITY] == pytest.approx(1.0)
    assert layer["region_factors"][VILLAGE] == pytest.approx(1.0)


def test_small_cells_and_unlisted_modes_keep_the_pooled_layer_and_are_reported():
    report = {}
    layers = _region_layers(region_factor_min_legs=100, report=report)
    assert RARE not in layers["shop"]["car"]["region_factors"]
    assert "region_factors" not in layers["shop"]["walk"]
    cell = report["region_factors"]["shop"]["car"]
    assert cell[str(RARE)] == {"legs": 20, "factor": None}
    assert cell[str(CITY)]["legs"] == 150


def test_subtype_layers_inherit_the_factor_of_their_purpose():
    layers = _region_layers()
    assert layers["shop_daily"]["car"]["region_factors"] == layers["shop"]["car"]["region_factors"]


def test_switch_off_leaves_the_layers_untouched():
    layers = dd.run(_mid_wege(), by_purpose=True, shop_daily_split=True)
    assert all(set(layer) == {"bounds", "distributions"} for modes in layers.values() for layer in modes.values())


def test_missing_region_column_and_invalid_parameters_raise():
    with pytest.raises(ValueError, match="RegioStaR7"):
        _region_layers(_mid_wege().drop(columns="RegioStaR7"))
    with pytest.raises(ValueError, match="region_factor_min_legs"):
        _region_layers(region_factor_min_legs=0)
    with pytest.raises(ValueError, match="car_pasenger"):
        _region_layers(region_factor_modes=("car", "car_pasenger"))
    with pytest.raises(ValueError, match="by_purpose"):
        dd.run(_mid_wege(), region_factors=True)


# --- sampling ----------------------------------------------------------------------------------

def _regional_state(factors, *, limit_m=None, regions=None):
    state = _state()
    for purpose in ("shop", "shop_daily", "home"):
        state["distance_distributions"][purpose]["car"]["region_factors"] = factors
        if limit_m is not None:
            state["distance_distributions"][purpose]["car"]["max_distance_m"] = limit_m
    state["region_type_by_person"] = pd.Series({1: CITY} if regions is None else regions)
    return state


def test_desired_distance_follows_the_home_region_and_the_shared_return_keeps_it():
    plans = sc._build_plans_for_pass(_problems(_trips("home", "shop", "home")), _regional_state({CITY: 0.8}))[0]
    assert plans.distance_meters.tolist() == [800.0, 800.0]
    plans = sc._build_plans_for_pass(_problems(_trips("home", "shop", "work", "shop", "leisure", "home")),
                                     _regional_state({CITY: 0.8}))[0]
    assert plans.distance_meters.tolist() == [800.0, 3000.0, 800.0, 1400.0, 1600.0]


def test_region_without_a_factor_uses_the_pool_and_is_counted(capsys):
    stats = sc._build_plans_for_pass(_problems(_trips("home", "shop", "home")), _regional_state({VILLAGE: 1.3}))[3]
    assert stats["region_factor_applied"] == 0 and stats["region_factor_pooled"] == 1


def test_scaled_distance_stays_within_the_routable_limit():
    plans = sc._build_plans_for_pass(_problems(_trips("home", "shop", "home")),
                                     _regional_state({CITY: 1.5}, limit_m=1200.0))[0]
    assert plans.distance_meters.tolist() == [1200.0, 1200.0]


def test_person_without_a_home_region_raises():
    with pytest.raises(ValueError, match="region type"):
        sc._build_plans_for_pass(_problems(_trips("home", "shop", "home")), _regional_state({CITY: 0.8}, regions={9: 72}))


def test_high_pooled_share_warns_and_no_scaled_draw_raises(capsys):
    sc._report_region_factor_rate({"region_factor_applied": 95, "region_factor_pooled": 5}, 0.10)
    assert "WARNING" not in capsys.readouterr().out
    sc._report_region_factor_rate({"region_factor_applied": 80, "region_factor_pooled": 20}, 0.10)
    assert "WARNING" in capsys.readouterr().out
    with pytest.raises(RuntimeError, match="do not match"):
        sc._report_region_factor_rate({"region_factor_applied": 0, "region_factor_pooled": 20}, 0.10)


def test_home_region_is_joined_from_the_twelve_digit_home_to_every_person():
    stages = {
        "braunschweig.data.bbsr.regiostar": pd.DataFrame({"commune_id": ["03101000", "03151009"], "regiostar7": [72, 77]}),
        "synthesis.population.spatial.home.locations": pd.DataFrame(
            {"household_id": [7, 8], "commune_id": ["031010000000", "031515401009"]}),
        "synthesis.population.sampled": pd.DataFrame({"person_id": [3, 1, 2], "household_id": [8, 7, 7]}),
    }
    regions = sc._region_type_by_person(types.SimpleNamespace(stage=stages.__getitem__))
    assert regions.to_dict() == {3: 77, 1: 72, 2: 72}


@pytest.mark.parametrize("overrides,expected", [
    ({}, True), ({"secondary_distance_region_factors": False}, False), ({"secondary_distance_by_purpose": False}, False)])
def test_region_stage_is_a_dependency_only_while_the_factors_are_used(overrides, expected):
    config = _production_config()
    config.update(overrides)
    declared = ConfigurationContext(config)
    sc.configure(declared)
    stages = [entry["descriptor"] if isinstance(entry, dict) else entry for entry in declared.required_stages]
    assert (sc.REGION_TYPE_STAGE in stages) is expected


def test_fallback_sampler_uses_the_same_regional_level():
    state = _regional_state({CITY: 0.8})
    problem = dict(_problems(_trips("home", "shop", "home"))[0], region_type=CITY)
    distances = _rda_sample_distances(state["distance_distributions"], problem, 1.0, np.random.RandomState(0))
    assert distances[0] == pytest.approx(0.8 * 900)


# --- inherited mode factors --------------------------------------------------------------------

def _wide_layer():
    values = np.arange(1.0, 101.0)
    return {"bounds": np.array([np.inf]),
            "distributions": [{"cdf": np.arange(1, 101) / 100.0, "values": values, "weights": np.ones(100)}]}


@pytest.mark.parametrize("enabled,changed", [(False, False), (True, True)])
def test_inherited_factors_touch_survey_layers_only_on_request(enabled, changed):
    layers = {"shop": {"walk": _wide_layer(), "pt": _wide_layer()}}
    out = sc._adjusted_distance_distributions(layers, legacy_mode_factors=enabled)
    for mode in ("walk", "pt"):
        same = np.array_equal(out["shop"][mode]["distributions"][0]["cdf"],
                              layers["shop"][mode]["distributions"][0]["cdf"])
        assert same is not changed
    assert out["shop"]["walk"] is not layers["shop"]["walk"]


def test_mode_only_layers_keep_the_factors_they_were_calibrated_with():
    layers = {"walk": _wide_layer()}
    expected = sc._resample_distributions(layers, sc.LEGACY_MODE_CDF_FACTORS)
    out = sc._adjusted_distance_distributions(layers, legacy_mode_factors=False)
    np.testing.assert_array_equal(out["walk"]["distributions"][0]["cdf"], expected["walk"]["distributions"][0]["cdf"])
