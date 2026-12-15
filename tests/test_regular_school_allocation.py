"""Residual school quotas and vocational routes in the resident register."""
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.regular_locations.education_roles import classify_education_roles
from braunschweig.synthesis.regular_locations.school_allocation import allocate_regular_schools


def points(data, x):
    return gpd.GeoDataFrame(data, geometry=gpd.points_from_xy(x, np.zeros(len(x))), crs=25832)


def allocate(status, ages, homes, day, sites, radius=5, diagnostics=None):
    persons = points(dict(person_id=range(len(status)), P_TAET=status, age=ages, home_rs7=1), homes)
    day = pd.DataFrame(day, columns=["person_id", "location_id", "routed_level"])
    roles = classify_education_roles(persons, day)
    schools = points(dict(school_id=[r[0] for r in sites], level=[r[1] for r in sites],
                          capacity=[r[2] for r in sites]), [r[3] for r in sites])
    kita = schools[schools.level == "kindergarten"].rename(columns={"school_id": "location_id"})
    levels = set(schools.level)
    cfg = dict(slope_by_level=dict.fromkeys(levels, -0.5), max_radius_km_by_level=dict.fromkeys(levels, radius),
               bbs_share=0, bbs_share_by_age={17: 1})
    return allocate_regular_schools(roles, persons, schools[schools.level != "kindergarten"], kita, cfg, 1234,
                                    diagnostics=diagnostics)


@pytest.mark.parametrize("level,status,age", [("grundschule", 9, 8), ("kindergarten", 16, 4)])
@pytest.mark.parametrize("fixed", [2, 3])
def test_full_and_overfull_site(level, status, age, fixed):
    supplements, balance = allocate([status]*4, [age]*4, [0]*4, [(i, "A", level) for i in range(fixed)],
                                    [("A", level, 1, 0), ("B", level, 1, 1000)])
    assert list(supplements.person_id) == list(range(fixed, 4))
    assert supplements.education_regular_location_id.tolist() == ["B"] * (4-fixed)
    assert balance.target.tolist() == [2, 2]
    assert balance.retained.tolist() == [fixed, 0]
    assert balance.fixed_overage.tolist() == [fixed-2, 0]
    assert balance.target_minus_achieved.tolist() == [2-fixed, fixed-2]


def test_bbs_actual_level_and_distance_draw_at_shared_site():
    supp, balance = allocate([8, 8, 9, 9, 9], [24, 17, 17, 21, 16], [0, 10000, 0, 10000, 0],
                             [(0, "A", "bbs_adult")],
                             [("A", "bbs", 1, 0), ("B", "bbs", 1, 10000), ("A", "oberstufe", 1, 0)], radius=1)
    assert list(supp.set_index("person_id").loc[[1, 2, 3, 4], "education_regular_level"]) == [
        "bbs_adult", "bbs", "bbs_adult", "oberstufe"]
    assert supp.education_regular_location_id.tolist() == ["B", "A", "B", "A"]
    bbs = balance[balance.level == "bbs"]
    assert bbs.retained.tolist() == [1, 0]
    assert bbs.distance_assigned.tolist() == [0, 2]
    assert balance[balance.level == "oberstufe"].retained.tolist() == [0]


def test_radius_shortfall_counts_only_unplaceable_people():
    with pytest.raises(ValueError, match=r"grundschule.*shortfall 1"):
        allocate([9]*4, [8]*4, [0, 0, 0, 10000], [], [("A", "grundschule", 1, 0), ("B", "grundschule", 1, 10000)], 1)



def test_reassign_flexible_pupils_when_only_one_school_serves_their_neighbours():
    # The flexible pupils prefer A, but the other pupils can only attend A.
    homes = [200] * 30 + [-500] * 30
    sites = [("A", "grundschule", 1, 0), ("B", "grundschule", 1, 1000)]
    kwargs = dict(status=[9] * 60, ages=[8] * 60, homes=homes, day=[], sites=sites, radius=1)
    first, balance = allocate(**kwargs)
    assert first.education_regular_location_id.tolist() == ["B"] * 30 + ["A"] * 30
    assert balance.target_minus_achieved.tolist() == [0, 0]
    repeated, _ = allocate(**{**kwargs, "sites": sites[::-1]})
    pd.testing.assert_frame_equal(first, repeated)


def test_retained_membership_at_actual_level_when_no_supplement_is_needed():
    supp, balance = allocate([8, 10], [17, 25], [0, 0],
                             [(0, "A", "oberstufe"), (1, "campus", "university")],
                             [("A", "oberstufe", 1, 0), ("A", "sekundar_1", 1, 0)])
    assert supp.empty
    counts = balance.set_index("level")
    assert counts.at["oberstufe", "retained"] == counts.at["oberstufe", "target"] == 1
    assert counts.at["sekundar_1", "retained"] == counts.at["sekundar_1", "target"] == 0

def test_bbs_moves_flexible_apprentice_to_leave_only_reachable_site_for_pupil(caplog):
    diagnostics = {}
    supp, balance = allocate([8, 9], [18, 17], [0, -6000], [],
                             [("A", "bbs", 1, 0), ("B", "bbs", 1, 5000)], diagnostics=diagnostics)
    assert supp.education_regular_location_id.tolist() == ["B", "A"]
    assert balance.distance_assigned.tolist() == [0, 1]
    assert balance.quota_assigned.tolist() == [1, 0]
    assert balance.target_minus_achieved.tolist() == [0, 0]
    assert diagnostics["bbs"]["blocked"] == diagnostics["bbs_adult"]["reassigned"] == 1
    assert diagnostics["bbs"]["nearest_school"] == 1
    assert diagnostics["bbs"]["reassigned"] == diagnostics["bbs_adult"]["blocked"] == 0
    assert diagnostics["bbs"]["repair_share"] == diagnostics["bbs_adult"]["repair_share"] == 1
    assert any(r.levelname == "WARNING" and "repair" in r.message for r in caplog.records)


def test_scarce_nearby_vocational_places_are_drawn_in_seeded_order():
    # Within the large radius the distant site has negligible weight until the near site fills.
    args = ([8] * 16, [18] * 16, [0] * 16, [], [("A", "bbs", 1, 0), ("B", "bbs", 1, 100000)])
    first, _ = allocate(*args, radius=110)
    near = first.loc[first.education_regular_location_id.eq("A"), "person_id"]
    assert len(near) == 8 and near.max() >= 8
    repeat, _ = allocate(*args, radius=110)
    pd.testing.assert_frame_equal(first, repeat)


@pytest.mark.parametrize("fixed", [2, 3])
def test_bbs_apprentices_respect_full_and_overfull_retained_site(fixed):
    day = [(i, "A", "bbs") for i in range(fixed)]
    supp, balance = allocate([9] * fixed + [8] * (4 - fixed), [17] * 4, [0] * 4, day,
                             [("A", "bbs", 1, 0), ("B", "bbs", 1, 5000)])
    assert supp.person_id.tolist() == list(range(fixed, 4))
    assert supp.education_regular_location_id.tolist() == ["B"] * (4 - fixed)
    assert balance.target.tolist() == [2, 2]
    assert balance.retained.tolist() == [fixed, 0]
    assert balance.fixed_overage.tolist() == [fixed - 2, 0]
    assert balance.distance_assigned.tolist() == [0, 4 - fixed]
    assert balance.residual_quota.tolist() == [0, 2]
    assert balance.target_minus_achieved.tolist() == [2 - fixed, fixed - 2]


def test_kita_rounding_preserves_residual_and_fixed_limits():
    from braunschweig.data.schools.places import kita_residual_targets
    import numpy as np
    import pandas as pd
    import pytest

    def allocate(total, weights, fixed):
        return kita_residual_targets(total, weights, fixed, np.random.default_rng(1234))

    weights = pd.Series([13.6, 13.6, 13.8, 0.], index=list("abcd"))
    fixed = pd.Series([np.nan, np.nan, np.nan, 13.], index=weights.index)
    assert allocate(54, weights, fixed).tolist() == [14, 13, 14, 13]
    assert allocate(54, weights[::-1], fixed).sort_index().tolist() == [14, 13, 14, 13]
    assert allocate(13, weights, fixed).tolist() == [0, 0, 0, 13]
    with pytest.raises(ValueError, match="exceed"):
        allocate(12, weights, fixed)
    with pytest.raises(ValueError, match="support"):
        allocate(14, weights * 0, fixed)


def test_kita_sample_rounds_the_parent_once():
    import pandas as pd
    from braunschweig.data.schools.places import scale_kita_limits

    sites = pd.DataFrame({"establishment_id": ["x", "x", "y"], "lsn_code": ["101"] * 3,
                          "limit_total": [15, 15, 15], "limit_u3": [5, 5, 0],
                          "limit_age3_5": [10, 10, 15]})
    sample = scale_kita_limits(sites, 0.5, 1234)
    assert sample.drop_duplicates("establishment_id").limit_total.sum() == 15
    assert (sample.limit_u3 + sample.limit_age3_5 == sample.limit_total).all()
    assert sample.limit_total[0] == sample.limit_total[1]
    assert sites.limit_total.tolist() == [15, 15, 15]


def test_kita_register_counts_the_retained_child_once_and_allows_vacancies():
    persons = points(dict(person_id=[1, 2, 3], P_TAET=[16, 1, 16], age=[2, 2, 2], home_rs7=1), [0, 0, 0])
    day = pd.DataFrame(dict(person_id=[1, 2], location_id=["a", "a"], routed_level="kindergarten"))
    roles = classify_education_roles(persons, day)
    sites = points(dict(location_id=["a", "b"], capacity=[2., 2.], min_age=0, max_age=5,
                        establishment_id=["a", "b"], limit_total=[2., 2.], limit_u3=np.nan,
                        limit_age3_5=np.nan), [0, 7000])
    schools = points(dict(school_id=[], level=[], capacity=[]), [])
    cfg = dict(slope_by_level={"kindergarten": -2.}, max_radius_km_by_level={"kindergarten": 8})
    new, balance = allocate_regular_schools(roles, persons, schools, sites, cfg, 1234,
                                            retained_ages=persons.set_index("person_id").age)
    assert new.person_id.tolist() == [3]
    assert balance.retained.tolist() == [1, 0]
    assert balance.achieved.tolist() == [2, 0]


def test_regular_kita_prefers_free_places_but_keeps_estimates_soft():
    from braunschweig.synthesis.regular_locations.school_allocation import _draw_quotas

    children = points(dict(age=[4], home_rs7=[1]), [0])
    sites = points(dict(capacity=[1., 1.], min_age=0, max_age=5, establishment_id=["a", "b"],
                        limit_total=np.nan, limit_u3=np.nan, limit_age3_5=np.nan), [0, 1000])
    sites.index = ["a", "b"]

    def choose(radius):
        cfg = dict(slope_by_level={"kindergarten": -10.}, max_radius_km_by_level={"kindergarten": radius})
        result, _ = _draw_quotas(children, children.iloc[:0], sites, np.array([0, 1]), cfg,
                                 "kindergarten", np.random.default_rng(1234), retained=([0], [4]))
        return result.iloc[0]

    assert choose(2) == "b"
    assert choose(.5) == "a"
