"""Exercise the trip splitter and the production plan builder with distinct distance layers."""
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point
from synpp.pipeline import ConfigurationContext

from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from tests.test_passive_joint_two_pass import _ExecuteCtx, _persons_without_plan_source
from tests.test_secondary_stage_options_survive_flatten import _production_config


def _layer(metres):
    return {"car": {"bounds": np.array([]), "distributions": [
        {"cdf": np.array([1.0]), "values": np.array([float(metres)])}]}}


def _state(enabled=True):
    distances = {"shop": 900, "shop_daily": 1000, "leisure": 1400, "home": 2000,
                 "work": 3000, "education": 4000, "escort": 5000, "other": 9000}
    return dict(fixed_anchor_distances=enabled, random=np.random.RandomState(1234),
                distance_distributions={p: _layer(m) for p, m in distances.items()},
                leisure_corr=1.0, shop_subtype_decider=lambda *_: "shop_daily",
                leisure_subtype_decider=None, other_subtype_decider=None,
                escort_location_decider=None, escort_distance_factor_map=None,
                srv_location_decider=None, crs="EPSG:25832")


def _trips(*purposes, person=1):
    return pd.DataFrame({"person_id": person, "trip_index": range(len(purposes) - 1),
                         "preceding_purpose": purposes[:-1], "following_purpose": purposes[1:],
                         "mode": "car", "travel_time": 600})


def _problems(trips, anchors=None):
    primary = pd.DataFrame({"person_id": [1, 2], "home": [Point(0, 0)] * 2,
                            "work": [Point(100, 0)] * 2, "education": [Point(200, 0)] * 2})
    return list(sc.find_assignment_problems(trips, primary, activity_anchors=anchors))


def test_fixed_end_uses_its_own_layer_without_changing_the_solver_marker():
    trips = _trips("home", "shop", "work", "shop", "education", "shop", "home")
    problems = _problems(trips)
    assert [p["destination_purpose"] for p in problems] == ["work", "education", "home"]
    plans, _, _, stats, _ = sc._build_plans_for_pass(problems, _state())
    assert plans.distance_meters.tolist() == [1000, 3000, 1000, 4000, 1000, 2000]
    assert plans.to_act_type.tolist() == ["shop_daily", "home"] * 3
    assert plans.to_x.iloc[1::2].tolist() == [100, 200, 0]
    assert stats["shop_daily"] == 3


def test_only_two_legs_at_the_same_point_share_distance_and_keep_the_rng_stream():
    trips = _trips("home", "shop", "home", "shop", "leisure", "home")
    trips.loc[1, ["mode", "travel_time"]] = ["walk", 1800]
    problems = _problems(trips)
    state = _state()
    plans, _, _, stats, _ = sc._build_plans_for_pass(problems, state)
    assert plans.distance_meters.tolist() == [1000, 1000, 1000, 1400, 2000]
    assert stats["anchor_distance_shared"] == 1
    control = np.random.RandomState(1234)
    control.random_sample(len(plans))
    assert state["random"].randint(0, 2**31 - 1) == control.randint(0, 2**31 - 1)


def test_disabled_matches_the_previous_plan_frame_and_seed_exactly():
    problems = _problems(_trips("home", "shop", "home", "shop", "work"))
    state = _state(enabled=False)
    old = _state()
    expected = sc._build_plans_df(
        problems, old["distance_distributions"], 1.0, old["random"],
        shop_subtype_decider=old["shop_subtype_decider"])
    actual = sc._build_plans_for_pass(problems, state)
    assert actual[0].distance_meters.tolist() == [1000, 9000, 1000, 9000]
    pd.testing.assert_frame_equal(actual[0], expected[0], check_exact=True)
    assert actual[0].distance_meters.to_numpy().tobytes() == expected[0].distance_meters.to_numpy().tobytes()
    assert actual[1:] == expected[1:]
    assert state["random"].random_sample() == old["random"].random_sample()


def test_linked_escort_uses_escort_and_only_portals_use_the_legacy_proxy():
    trips = _trips("home", "shop", "escort_linked", "shop", "outside")
    problems = _problems(trips, {(1, 2): Point(100, 0), (1, 4): Point(5000, 0)})
    plans, _, _, stats, _ = sc._build_plans_for_pass(problems, _state())
    assert plans.distance_meters.tolist() == [1000, 5000, 1000, 9000]
    assert stats["anchor_distance_portal_proxy"] == 1


def test_missing_fixed_layer_is_not_silently_replaced_by_other():
    state = _state()
    del state["distance_distributions"]["work"]
    with pytest.raises(ValueError, match="work.*car"):
        sc._build_plans_for_pass(_problems(_trips("home", "shop", "work")), state)


def test_linked_child_uses_own_purpose_before_the_pass_two_rewrite():
    # The adult shops, but the child's diary says leisure at the same place.
    trips = pd.concat([_trips("home", "shop", "home"),
                       _trips("home", "shop", "leisure", "home", person=2)])
    links = pd.DataFrame({"child_person_id": [2], "child_activity_index": [2],
                          "adult_person_id": [1], "adult_activity_index": [1],
                          "adult_purpose": ["shop"]})
    plans = []

    def solve(frame, primary, anchors, shared, *, pass_label):
        plans.append(sc._build_plans_for_pass(_problems(frame, anchors), shared)[0])
        placed = gpd.GeoDataFrame({"person_id": [frame.person_id.iloc[0]], "activity_index": [1],
                                   "location_id": ["store"], "geometry": [Point(100, 0)]},
                                  crs=shared["crs"])
        return placed, pd.DataFrame({"valid": [True]}), {}

    sc._compose_two_pass(trips, None, None, links, _state(), solve=solve)
    assert plans[1].distance_meters.tolist() == [1000, 1400]


def test_production_and_omitted_switch_reach_the_real_solver(capsys):
    """A missing configuration key or a disconnected pass can silently restore the proxy."""
    pytest.importorskip("chainsolvers")
    config = _production_config()
    key = "secondary_fixed_anchor_distances"
    assert config.pop(key) is True
    declared = ConfigurationContext(config)
    sc.configure(declared)
    assert declared.required_config[key] is True
    ctx = _ExecuteCtx(df_persons=_persons_without_plan_source(), escort_passive_joint_location=False,
                      secondary_distance_by_purpose=declared.required_config["secondary_distance_by_purpose"],
                      secondary_fixed_anchor_distances=declared.required_config[key])
    ctx._stages["synthesis.population.spatial.secondary.distance_distributions"] = {
        "shop": _layer(1000), "home": _layer(2000), "other": _layer(9000)}
    ctx._stages["synthesis.locations.secondary"] = gpd.GeoDataFrame({
        "location_id": [f"sec_{i}" for i in range(110)],
        "offers_shop": True, "offers_leisure": True, "offers_other": True,
        "geometry": [Point(1000 + i * 25, 0) for i in range(110)]}, crs="EPSG:25832")
    placed, convergence = sc.execute(ctx)
    assert convergence.valid.all() and placed.location_id.tolist() == ["sec_0", "sec_0"]
    output = capsys.readouterr().out
    assert "2 shared with outbound" in output and "fallback placed 0/2" in output

    ctx._config[key] = False
    sc.execute(ctx)
    assert "fixed anchor distances" not in capsys.readouterr().out
