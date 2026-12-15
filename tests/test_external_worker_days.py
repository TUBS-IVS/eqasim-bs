"""External employment stock, day quotas and shift protection."""
import pandas as pd

from braunschweig.synthesis import incommuters


def test_free_days_reach_shift_workers_and_mixed_home_visits_reach_the_workplace():
    days = incommuters.worker_days
    stock = pd.DataFrame({"person_id": range(100), "land": "03", "distance_class": "25_50",
                          "protected_shift": [True, False] * 50})
    ref = pd.DataFrame([{"land": "DE", "distance_class": "25_50", "onsite": .40, "home": .16,
                        "home_visit": .04, "free": .30, "elsewhere": .10, "elsewhere_visit": 0.,
                        "regional_weight": 0.}])
    result = days.assign(stock, ref, 1234).set_index("person_id")
    assert result.workplace_visit.sum() == 44
    assert result.day_state.value_counts().to_dict() == {
        "onsite": 40, "free": 30, "home": 16, "elsewhere": 10, "home_visit": 4}
    assert not result.loc[result.protected_shift, "day_state"].isin(["home", "home_visit"]).any()
    assert result.loc[result.protected_shift, "day_state"].eq("free").any()
    assert set(result.reference_land) == {"DE"}
    other = days.assign(stock.sample(frac=1, random_state=8), ref, 1234).set_index("person_id")
    pd.testing.assert_series_equal(result.day_state.sort_index(), other.day_state.sort_index())


def test_distance_quota_moves_to_another_origin_when_one_origin_only_has_shifts():
    stock = pd.DataFrame({"person_id": range(40), "land": ["03"] * 20 + ["15"] * 20,
                          "distance_class": "50_100", "protected_shift": [True] * 20 + [False] * 20})
    ref = pd.DataFrame([{"land": "DE", "distance_class": "50_100", "onsite": .49, "home": .16,
                         "home_visit": .04, "free": .31, "elsewhere": 0., "elsewhere_visit": 0.,
                         "regional_weight": 0.}])
    days = incommuters.worker_days.assign(stock, ref, 1234)
    assert days.day_state.isin(["home", "home_visit"]).sum() == 8
    assert days.day_state.eq("free").sum() == 12
    assert not days.loc[days.protected_shift, "day_state"].isin(["home", "home_visit"]).any()
