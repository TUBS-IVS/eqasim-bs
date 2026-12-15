"""Childcare areas and age eligibility across both allocations (#203, #709)."""
import geopandas as gp
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig.data.schools import kita_facilities as kita
from braunschweig.synthesis.locations.education_gravity import assign_education_locations
from braunschweig.synthesis.regular_locations.school_allocation import _draw_quotas


def test_premises_not_gardens_and_no_double_count_for_shared_buildings():
    sites = gp.GeoDataFrame({
        "unit": ["101"] * 4,
        "kita_shape": [box(0, 0, 100, 100).wkb, Point(205, 5).wkb,
                       Point(206, 5).wkb, Point(345, 5).wkb],
    }, geometry=[Point(50, 50), Point(205, 5), Point(206, 5), Point(345, 5)], crs=25832)
    buildings = gp.GeoDataFrame({
        "potential_kindergarten": [10, 20, 0, 40, 100],
    }, geometry=[box(x, 0, x + 10, 10) for x in (0, 80, 40, 200, 400)], crs=25832)
    # Both buildings off the centroid contribute, the unrelated one does not.
    # Split the shared building once. The unmatched point uses the unit median.
    weights, basis = kita.premises_weights(sites, buildings)
    assert list(weights) == [30, 20, 20, 20]
    assert list(basis) == ["building", "shared", "shared", "unit_median"]


def test_service_evidence_precedes_name_and_unknown_is_explicit():
    sites = pd.DataFrame({
        "kita_source": ["way/27130233", "way/32236340", "way/496", "way/497", "way/498",
                        "way/499", "way/500", "way/501"],
        "kita_name": [None, None, "Kinderkrippe Sonnenschein", "Hort Test", "AWO Kita - Hort",
                      "Kinderkrippe am Park", "Kindergarten", "Wohngruppe"],
        "kita_tags": [None, None, None, None, '{"min_age":"3","max_age":"6"}',
                      {"min_age": "1", "max_age": "2"}, None, None],
    })
    profile = kita.service_profiles(sites)
    assert list(profile.service) == ["nursery", "nursery", "unknown", "school_age",
                                     "preschool", "nursery", "unknown", "other"]
    assert list(profile.min_age) == [0, 0, 0, 6, 3, 1, 0, 6]
    assert list(profile.max_age) == [2, 2, 5, 5, 5, 2, 5, 5]


def test_supplement_register_conservation_and_legacy_off_bytes():
    register = pd.DataFrame({"lsn_code": ["158039"], "einrichtungen": [2], "plaetze": [85.]})
    sites = gp.GeoDataFrame({"commune_id": [], "weight": []}, geometry=[], crs=25832)
    sup = pd.DataFrame({
        "lsn_code": ["158039"] * 2, "places": [45., 40.], "x_25832": [10, 20], "y_25832": [0, 0],
        "establishment": ["Kita Inselweg Schladen", "Hort Oker-Kids Schladen"],
    })
    legacy = kita.build_kita_facilities(register, sites, supplements=sup, service_areas=False)
    assert list(legacy) == ["location_id", "capacity", "geometry"]
    assert legacy.capacity.to_numpy().tobytes() == np.array([45., 40.]).tobytes()
    current = kita.build_kita_facilities(register, sites, supplements=sup, service_areas=True)
    pd.testing.assert_frame_equal(legacy[["location_id", "geometry"]], current[["location_id", "geometry"]])
    assert current.capacity.tolist() == [25., 0.]
    assert current.register_capacity.sum() == 85.
    assert current.min_age.tolist() == [3, 6]


def test_both_draws_respect_age_even_for_nearest_fallback_and_repair():
    sites = gp.GeoDataFrame({
        "location_id": ["after", "nursery", "preschool"], "capacity": [0., 1., 1.],
        "min_age": [6, 0, 3], "max_age": [5, 2, 5],
    }, geometry=[Point(0, 0), Point(10, 0), Point(10000, 0)], crs=25832)
    pupils = gp.GeoDataFrame({
        "person_id": [1, 2], "age": [3, 2], "home_rs7": [1, 1],
    }, geometry=[Point(0, 0), Point(10000, 0)], crs=25832)
    cfg = {"max_radius_km_by_level": {"kindergarten": 8.0},
           "slope_by_level": {"kindergarten": -0.5}, "max_iterations": 20, "tolerance": 1e-4}
    day = assign_education_locations(pupils, None, None, sites, cfg, np.random.RandomState(1))
    assert list(day.location_id) == ["preschool", "nursery"]
    args = pupils, pupils.iloc[:0], sites.set_index("location_id")
    regular, _ = _draw_quotas(*args, np.array([0, 1, 1]), cfg, "kindergarten", np.random.default_rng(1))
    assert list(regular.sort_index()) == ["preschool", "nursery"]
    with pytest.raises(ValueError, match="shortfall 1"):
        _draw_quotas(*args, np.array([0, 2, 0]), cfg, "kindergarten", np.random.default_rng(1))


def test_establishment_identity_and_age_evidence():
    import pandas as pd
    import pytest
    from braunschweig.data.schools.kita_facilities import apply_kita_evidence

    sites = pd.DataFrame({
        "kita_source": ["a", "b", "c", "d"], "lsn_code": ["101"] * 4,
        "location_id": ["1", "2", "3", "4"], "service": ["unknown"] * 4,
        "register_capacity": [30., 30., 10., 30.], "care_share": [1.] * 4,
        "weight_basis": ["shared"] * 4, "min_age": [0] * 4, "max_age": [5] * 4,
    })
    evidence = pd.DataFrame({
        "kita_source": ["a", "b", "c"], "establishment_id": ["ab", "ab", "c"],
        "limit_total": [30, 30, None], "limit_u3": [None] * 3, "limit_age3_5": [None] * 3,
        "nursery": [2, 2, 0], "preschool": [0, 0, 1], "basis": ["provider", "provider", "groups"],
    })
    result = apply_kita_evidence(sites, evidence)
    assert result.establishment_id.nunique() == 3
    assert result.register_capacity.sum() == pytest.approx(100)
    assert result.capacity[:2].sum() == 30
    assert result.max_age.tolist() == [2, 2, 5, 5]
    assert result.min_age.tolist() == [0, 0, 3, 0]
    assert pd.isna(result.limit_total.iloc[2]) and pd.isna(result.limit_total.iloc[3])
    assert result.capacity_basis.iloc[3] == "shared"
    assert result.capacity.iloc[2] == pytest.approx(6795 / 314.5)
    custom = apply_kita_evidence(sites, evidence, group_sizes={"nursery": 10., "preschool": 18.})
    assert custom.capacity.iloc[2] == 18.
    assert custom.capacity.iloc[:2].sum() == 30.
    with pytest.raises(ValueError, match="duplicate"):
        apply_kita_evidence(sites, pd.concat([evidence, evidence]))
    evidence.loc[1, "limit_total"] = 20
    with pytest.raises(ValueError, match="inconsistent"):
        apply_kita_evidence(sites, evidence)


def test_shared_limits_survive_day_draw_and_register_repair():
    import numpy as np
    import pandas as pd
    import pytest
    from braunschweig.synthesis.locations.education_gravity_model import repair_kita_choices

    sites = pd.DataFrame({"establishment_id": ["a", "a", "b", "c"],
                          "limit_total": [3., 3., 1., 5.], "limit_u3": [1., 1., 1., np.nan],
                          "limit_age3_5": [2., 2., 0., np.nan]})
    allowed = np.array([[1, 0, 1, 0], [0, 1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 1]], bool)
    # The second child cannot move. Free the nursery seat by moving two flexible children.
    report = {}
    result = repair_kita_choices([0, 1, 0, 2], [1, 2, 4, 1], allowed, sites, report=report)
    assert report == {"blocked": 1, "reassigned": 2}
    assert result.tolist() == [2, 1, 0, 3]
    allowed[:, 3] = False
    with pytest.raises(ValueError, match="shortfall 1"):
        repair_kita_choices([0, 1, 0, 2], [1, 2, 4, 1], allowed, sites)
    # One retained under-three at the other point already uses the only nursery seat.
    result = repair_kita_choices([0], [2], allowed[:1], sites, retained=([1], [1]))
    assert result.tolist() == [2]


def test_kita_vacancies_are_not_demand():
    import numpy as np
    import pandas as pd
    from braunschweig.synthesis.locations.education_gravity_model import repair_kita_choices

    sites = pd.DataFrame({"establishment_id": ["a", "b"], "limit_total": [80., 30.],
                          "limit_u3": [np.nan] * 2, "limit_age3_5": [np.nan] * 2})
    for n in (58, 65):
        calls = repair_kita_choices([0] * n, [4] * n, np.ones((n, 2), bool), sites)
        assert np.bincount(calls, minlength=2).tolist() == [n, 0]


def test_childcare_demand_can_leave_an_eligible_distant_site_empty():
    import numpy as np
    import pandas as pd
    from braunschweig.synthesis.locations.education_gravity_model import assign_by_capacity_gravity

    sites = pd.DataFrame({"establishment_id": ["a", "b"], "limit_total": [80., 80.],
                          "limit_u3": [np.nan] * 2, "limit_age3_5": [np.nan] * 2})
    choices, _ = assign_by_capacity_gravity(
        np.zeros((65, 2)), np.array([[0, 0], [7000, 0]]), np.array([80., 80.]),
        -2., 8., 50, 1e-3, np.random.RandomState(1234), eligible=np.ones((65, 2), bool),
        childcare=(sites, [4] * 65))
    assert np.bincount(choices, minlength=2).tolist() == [65, 0]


def test_pressure_only_reduces_overloaded_attractions():
    from braunschweig.synthesis.locations.education_gravity_model import childcare_mass

    demand = np.tile([1., .01], (100, 1))
    mass = childcare_mass(demand, [20., 200.], 50, 1e-8)
    expected = (mass / mass.sum(axis=1, keepdims=True)).sum(axis=0)
    np.testing.assert_allclose(expected, [20., 80.], atol=1e-5)
    np.testing.assert_allclose(mass[:, 1], 2.)
    np.testing.assert_allclose(childcare_mass(demand[:1], [20., 200.], 50, 1e-8), [[20., 2.]])


def test_capacity_feature_preserves_off_schema_and_shares_sources():
    register = pd.DataFrame({"lsn_code": ["101"], "einrichtungen": [1], "plaetze": [15.]})
    osm = gp.GeoDataFrame({"commune_id": [], "weight": []}, geometry=[], crs=25832)
    sup = pd.DataFrame({"lsn_code": ["101"], "places": [15.], "x_25832": [10],
                        "y_25832": [0], "establishment": ["Example"]})
    evidence = pd.DataFrame({"kita_source": ["supplement/101/Example"], "establishment_id": ["example"],
                             "limit_total": [15], "limit_u3": [15], "limit_age3_5": [0],
                             "nursery": [1], "preschool": [0], "basis": ["provider"]})
    off = kita.build_kita_facilities(register, osm, supplements=sup, service_areas=True)
    on = kita.build_kita_facilities(register, osm, supplements=sup, service_areas=True, evidence=evidence)
    assert "limit_total" not in off and "establishment_id" not in off
    assert on.limit_total.tolist() == [15] and on.max_age.tolist() == [2]
    assert on.geometry.equals(off.geometry) and off.capacity.equals(on.capacity)


def test_kita_day_slope_and_capacity_repair_are_reported(capsys):
    sites = gp.GeoDataFrame({
        "location_id": ["near", "far"], "establishment_id": ["a", "b"], "capacity": [2., 2.],
        "limit_total": [1., 2.], "limit_u3": [np.nan] * 2, "limit_age3_5": [np.nan] * 2,
        "min_age": [0, 0], "max_age": [5, 5],
    }, geometry=[Point(0, 0), Point(4000, 0)], crs=25832)
    pupils = gp.GeoDataFrame({"person_id": [1, 2], "age": [4, 4], "home_rs7": [1, 1]},
                             geometry=[Point(0, 0)] * 2, crs=25832)
    cfg = {"max_radius_km_by_level": {"kindergarten": 8.0},
           "slope_by_level": {"kindergarten": -1.}, "max_iterations": 20, "tolerance": 1e-4}

    def draw(**overrides):
        report = {}
        day = assign_education_locations(pupils, None, None, sites, {**cfg, **overrides},
                                         np.random.RandomState(1), kita_report=report)
        assert list(day.location_id) == ["near", "far"]
        return report

    # Both draw the close site under the calibrated default. Only one can stay.
    report = draw()
    assert report["day_slope_factor"] == .5
    assert (report["blocked"], report["reassigned"], report["repair_share"]) == (1, 0, .5)
    assert "WARNING" in capsys.readouterr().out
    # A flat slope splits the same two draws without a capacity intervention.
    assert draw(kita_day_slope_factor=0.)["repair_share"] == 0.
    with pytest.raises(ValueError, match="kita_day_slope_factor"):
        draw(kita_day_slope_factor=-1.)


def test_age_tags_are_optional_but_documented_contradictions_still_fail():
    sites = pd.DataFrame({
        "kita_source": ["way/test", "way/another", "way/98900905"],
        "kita_name": [None] * 3,
        "kita_tags": [{"min_age": "3;6"}, {"min_age": "3 Jahre"}, {"max_age": "6+"}],
    })
    profile = kita.service_profiles(sites)
    assert profile.service_basis.tolist() == ["unverified", "osm_age", "provider"]
    assert profile.min_age.tolist() == [0, 3, 6]
    assert profile.max_age.tolist() == [5, 5, 5]
    sites.at[0, "kita_tags"] = {"min_age": "4", "max_age": "2"}
    with pytest.raises(ValueError, match="Contradictory"):
        kita.service_profiles(sites)


def test_full_catalogue_rejects_lost_provider_and_supplement_identifiers():
    keys = set(kita._REVIEWED) | {"supplement/158039/Kita Inselweg Schladen",
                                  "supplement/158039/Hort Oker-Kids Schladen"}
    for lost in ("way/98900905", "supplement/158039/Hort Oker-Kids Schladen"):
        with pytest.raises(ValueError, match=lost):
            kita.check_reviewed_sources(keys - {lost})


def test_age_tag_fallback_counts_a_bad_bound_even_when_the_other_is_valid(capsys):
    register = pd.DataFrame({"lsn_code": ["101"], "einrichtungen": [2], "plaetze": [40.]})
    osm = gp.GeoDataFrame({
        "commune_id": ["031010000000"] * 2, "weight": [1., 1.],
        "kita_source": ["way/test", "way/another"], "kita_name": [None, None],
        "kita_tags": [{"min_age": "6+", "max_age": "10"}, {"min_age": "3", "max_age": "?"}],
    }, geometry=[Point(10, 0), Point(20, 0)], crs=25832)
    result = kita.build_kita_facilities(register, osm, service_areas=True)
    assert result.capacity.tolist() == [0., 20.]
    assert result.min_age.tolist() == [6, 3]
    assert "unreadable_age_tag fallback 1/2" in capsys.readouterr().out
