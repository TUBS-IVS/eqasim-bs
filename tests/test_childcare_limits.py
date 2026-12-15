"""Childcare induction from day draws to feasible, separate regular memberships."""

import geopandas as gp
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.data.schools.places import round_estimated_limits
from braunschweig.synthesis.locations.childcare import reconcile_memberships


def test_round_only_estimates_once_across_points():
    sites = pd.DataFrame({
        "establishment_id": ["verified", "shared", "shared", "empty", "single"],
        "limit_total": [13., np.nan, np.nan, np.nan, np.nan],
        "capacity": [12.4, 4.25, 4.25, 0., 20.48],
    })
    original = sites.copy()
    result = round_estimated_limits(sites)
    assert result.limit_total.iloc[[0, 1, 2, 4]].tolist() == [13, 9, 9, 20]
    assert pd.isna(result.limit_total.iat[3])
    pd.testing.assert_frame_equal(sites, original)
    pd.testing.assert_frame_equal(result.drop(columns=["limit_total"]), original.drop(columns=["limit_total"]))


def _example():
    sites = gp.GeoDataFrame({
        "location_id": ["a", "b", "c"], "establishment_id": ["A", "B", "C"],
        "min_age": [0, 0, 0], "max_age": [5, 5, 5], "capacity": [1., 1., 1.],
        "limit_total": [1., 1., 1.], "limit_u3": [np.nan] * 3, "limit_age3_5": [np.nan] * 3,
    }, geometry=[Point(x, 0) for x in (0, 9000, 18000)], crs=25832)
    # Two regular visitors and a third regular child who cannot reach B.
    people = pd.DataFrame({"person_id": [1, 2, 3], "household_id": [11, 12, 13],
                           "P_TAET": [9, 16, 16], "age": [5, 2, 2]})
    homes = gp.GeoDataFrame({"household_id": [11, 12, 13]},
                            geometry=[Point(x, 0) for x in (5000, 13000, 0)], crs=25832)
    day = gp.GeoDataFrame({"person_id": [1, 2], "routed_level": ["kindergarten"] * 2,
                           "location_id": ["a", "b"]}, geometry=list(sites.geometry[:2]), crs=25832)
    return day, people, homes, sites


def test_repair_moves_a_chain_before_the_day_is_consumed_and_preserves_a_feasible_day():
    day, people, homes, sites = _example()
    report = {}
    result = reconcile_memberships(day, people, homes, sites, 8, report=report)
    assert report["feasibility_moves"] == 2
    assert result.location_id.tolist() == ["b", "c"]
    assert result.geometry.tolist() == list(sites.geometry.iloc[1:])
    assert day.location_id.tolist() == ["a", "b"]
    pd.testing.assert_frame_equal(reconcile_memberships(result, people, homes, sites, 8, report=report), result)
    assert report["feasibility_moves"] == 0


def test_day_visitor_is_separate_and_an_age_split_can_block_a_move():
    day, people, homes, sites = _example()
    # C has one place for a preschooler. The two-year-old cannot use it.
    sites.loc[2, ["limit_u3", "limit_age3_5"]] = [0, 1]
    with pytest.raises(ValueError, match="shortfall 1"):
        reconcile_memberships(day, people, homes, sites, 8)
    # With a visitor in A the regular slot remains free, even on a full day.
    people.loc[0, "P_TAET"] = 15
    pd.testing.assert_frame_equal(reconcile_memberships(day, people, homes, sites, 8), day)


def test_day_only_guest_occupies_the_last_possible_receiver():
    day, people, homes, sites = _example()
    people.loc[3] = [4, 14, 15, 2]
    homes.loc[3] = [14, Point(18000, 0)]
    day.loc[2] = [4, "kindergarten", "c", Point(18000, 0)]
    with pytest.raises(ValueError, match="shortfall 1"):
        reconcile_memberships(day, people, homes, sites, 8)


def test_missing_activity_status_makes_skipped_membership_check_visible(caplog):
    day, people, homes, sites = _example()
    report = {}
    result = reconcile_memberships(day, people.drop(columns="P_TAET"), homes, sites, 8, report=report)
    assert report["feasibility_moves"] is None
    pd.testing.assert_frame_equal(day, result)
    assert any(r.levelname == "WARNING" and "P_TAET" in r.message for r in caplog.records)
