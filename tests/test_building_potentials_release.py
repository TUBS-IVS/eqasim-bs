"""Rules of the 2025 building-potentials release (#709): municipal targets and the controls
applied to the building weights. Pure pandas, synthetic numbers computed by hand."""
import pandas as pd
import pytest

from braunschweig.data import building_potentials_release as R


def _buildings():
    return pd.DataFrame({"building_id": ["a", "b", "c", "d"], "ags": ["m1", "m1", "m1", "m2"],
                         "weight": [10.0, 30.0, 60.0, 5.0]})


def _targets():
    return pd.DataFrame({"ags": ["m1", "m2"], "target": [200.0, 50.0]})


def _pins(building_ids="a", headcount=110.0, status="apply"):
    return pd.DataFrame({"site_id": ["site_x"], "ags": ["m1"], "building_ids": [building_ids],
                         "headcount": [headcount], "status": [status]})


def _no_pins():
    return _pins().iloc[0:0]


def test_district_total_is_split_by_the_municipal_employee_shares():
    svb = pd.DataFrame({"ags": ["m1", "m2", "m3"], "kreis": ["k1", "k1", "k2"], "weight": [300.0, 100.0, 40.0]})
    out = R.municipal_targets(svb, pd.Series({"k1": 150.0, "k2": 80.0})).set_index("ags")["target"].to_dict()
    assert out == {"m1": 112.5, "m2": 37.5, "m3": 80.0}


def test_a_district_without_a_total_or_without_employees_raises():
    svb = pd.DataFrame({"ags": ["m1"], "kreis": ["k1"], "weight": [10.0]})
    with pytest.raises(RuntimeError, match="k1"):
        R.municipal_targets(svb, pd.Series({"k2": 80.0}))
    with pytest.raises(RuntimeError, match="k1"):
        R.municipal_targets(svb.assign(weight=0.0), pd.Series({"k1": 80.0}))


def test_every_municipality_is_scaled_to_its_target_and_keeps_its_internal_shares():
    out, ledger = R.apply_controls(_buildings(), _targets(), _no_pins())
    assert out["weight"].tolist() == [20.0, 60.0, 120.0, 50.0]
    assert ledger.set_index("ags")["weight_after"].to_dict() == {"m1": 200.0, "m2": 50.0}
    assert out["weight_before"].tolist() == [10.0, 30.0, 60.0, 5.0]


def test_a_pinned_site_takes_its_headcount_and_the_rest_fills_the_target():
    out, ledger = R.apply_controls(_buildings(), _targets(), _pins())
    assert out["weight"].tolist() == [110.0, 30.0, 60.0, 50.0]
    row = ledger.set_index("ags").loc["m1"]
    assert (row["pinned_weight"], row["scale_free"], row["weight_after"]) == (110.0, 1.0, 200.0)
    assert out["reason"].tolist() == ["pinned:site_x", "scaled", "scaled", "scaled"]


def test_a_site_never_takes_more_than_the_maximum_share():
    out, _ = R.apply_controls(_buildings(), _targets(), _pins("a|b", 500.0), max_site_share=0.9)
    assert out["weight"].tolist() == [45.0, 135.0, 20.0, 50.0]


def test_review_rows_are_ignored_and_unknown_buildings_raise():
    assert R.apply_controls(_buildings(), _targets(), _pins(status="review"))[0]["weight"].tolist() == [
        20.0, 60.0, 120.0, 50.0]
    with pytest.raises(RuntimeError, match="site_x"):
        R.apply_controls(_buildings(), _targets(), _pins("zzz"))


def test_a_site_whose_building_lies_in_another_municipality_raises():
    with pytest.raises(RuntimeError, match="site_x"):
        R.apply_controls(_buildings(), _targets(), _pins("d"))


def test_municipality_without_target_keeps_its_weights_and_is_reported():
    out, ledger = R.apply_controls(_buildings(), _targets().iloc[[0]], _no_pins())
    assert out["weight"].tolist() == [20.0, 60.0, 120.0, 5.0]
    assert ledger.set_index("ags").loc["m2", "status"] == "no_total"
    assert out["reason"].tolist() == ["scaled", "scaled", "scaled", "no_total_kept"]


def test_municipality_with_a_target_but_no_weighted_building_is_reported_unplaced():
    targets = pd.DataFrame({"ags": ["m1", "m2", "m3"], "target": [200.0, 50.0, 30.0]})
    buildings = pd.concat([_buildings(), pd.DataFrame(
        {"building_id": ["e"], "ags": ["m3"], "weight": [0.0]})], ignore_index=True)
    out, ledger = R.apply_controls(buildings, targets, _no_pins())
    row = ledger.set_index("ags").loc["m3"]
    assert (row["status"], row["target"], row["weight_after"]) == ("no_building", 30.0, 0.0)
    assert out["weight"].tolist() == [20.0, 60.0, 120.0, 50.0, 0.0]


def test_pinned_site_leaves_the_free_buildings_rescaled_by_a_factor_other_than_one():
    # 50 pinned on a; the free buildings b, c (30, 60) share 200 - 50 = 150: factor 150 / 90, no cap involved.
    out, ledger = R.apply_controls(_buildings(), _targets(), _pins("a", 50.0))
    assert out["weight"].tolist() == [50.0, 50.0, 100.0, 50.0]
    assert ledger.set_index("ags").loc["m1", "scale_free"] == pytest.approx(150.0 / 90.0)


def test_a_site_whose_buildings_all_have_zero_weight_is_split_equally():
    buildings = pd.concat([_buildings(), pd.DataFrame(
        {"building_id": ["z1", "z2"], "ags": ["m1", "m1"], "weight": [0.0, 0.0]})], ignore_index=True)
    out, _ = R.apply_controls(buildings, _targets(), _pins("z1|z2", 40.0))
    # 40 split equally over the two empty buildings; a, b, c (100) are rescaled to 200 - 40 = 160.
    assert out["weight"].tolist() == [16.0, 48.0, 96.0, 50.0, 20.0, 20.0]


def test_pinning_every_weighted_building_of_a_municipality_raises():
    with pytest.raises(RuntimeError, match="m1"):
        R.apply_controls(_buildings(), _targets(), _pins("a|b|c", 110.0))


def test_two_sites_that_together_exceed_the_municipal_target_raise():
    pins = pd.concat([_pins("a", 190.0), _pins("b", 190.0).assign(site_id="site_y")], ignore_index=True)
    with pytest.raises(RuntimeError, match="m1"):  # each site is capped at 180, together 360 > 200
        R.apply_controls(_buildings(), _targets(), pins)


def test_a_building_pinned_by_two_sites_raises():
    pins = pd.concat([_pins("a", 50.0), _pins("a|b", 60.0).assign(site_id="site_y")], ignore_index=True)
    with pytest.raises(RuntimeError, match="site_y"):
        R.apply_controls(_buildings(), _targets(), pins)


def test_a_municipality_with_two_targets_raises():
    targets = pd.concat([_targets(), pd.DataFrame({"ags": ["m1"], "target": [10.0]})], ignore_index=True)
    with pytest.raises(RuntimeError, match="m1"):
        R.apply_controls(_buildings(), targets, _no_pins())


@pytest.mark.parametrize("spelling, expected", [("a| b", [50.0, 50.0, 100.0, 50.0]), ("a|a", [50.0, 50.0, 100.0, 50.0])])
def test_building_ids_with_spaces_or_repeats_mean_the_same_as_the_clean_spelling(spelling, expected):
    # "a|a" is the single building a (50 pinned); "a| b" is the two buildings a and b (50 split 10 : 30).
    clean = "a" if spelling == "a|a" else "a|b"
    assert R.parse_building_ids(spelling) == R.parse_building_ids(clean)
    out, _ = R.apply_controls(_buildings(), _targets(), _pins(spelling, 50.0))
    reference, _ = R.apply_controls(_buildings(), _targets(), _pins(clean, 50.0))
    assert out["weight"].tolist() == reference["weight"].tolist()
    if spelling == "a|a":
        assert out["weight"].tolist() == expected
