import pytest
import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point
from braunschweig.synthesis.locations.education_gravity import (
    age_to_level, assign_education_locations, slope_vector_for_level,
    bbs_share_vector,
)


def test_age_to_level_bands():
    assert age_to_level(4) == "kindergarten"
    assert age_to_level(6) == "grundschule"
    assert age_to_level(9) == "grundschule"
    assert age_to_level(10) == "sekundar_1"
    assert age_to_level(15) == "sekundar_1"
    assert age_to_level(16) == "upper_secondary"
    assert age_to_level(19) == "upper_secondary"
    assert age_to_level(25) == "university"


def _persons():
    ages = [4, 7, 12, 17, 30]
    return gpd.GeoDataFrame({
        "person_id": [1, 2, 3, 4, 5],
        "age": ages,
        "home_rs7": [72] * 5,
        "geometry": [Point(0.0, 0.0)] * 5,
    }, crs="EPSG:25832")


def _nds_schools():
    return gpd.GeoDataFrame({
        "school_id": ["g1", "s1", "o1", "b1"],
        "level": ["grundschule", "sekundar_1", "oberstufe", "bbs"],
        "capacity": [100.0, 100.0, 100.0, 100.0],
        "commune_id": ["03101000"] * 4,
        "geometry": [Point(500.0, 0.0), Point(800.0, 0.0),
                     Point(1000.0, 0.0), Point(1500.0, 0.0)],
    }, crs="EPSG:25832")


def _kita():
    """Two Kita facilities near the origin (0,0): person_id 1 (age 4) should
    be assigned to one of these via the capacity-gravity model."""
    return gpd.GeoDataFrame({
        "location_id": ["kita_a", "kita_b"],
        "capacity": [50.0, 50.0],
        "geometry": [Point(100.0, 0.0), Point(400.0, 0.0)],
    }, crs="EPSG:25832")


def _universities():
    """Two real university facilities: one near (2000 m), one far (60 000 m)."""
    return gpd.GeoDataFrame({
        "location_id": ["uni_a", "uni_b"],
        "capacity": [5000.0, 20000.0],
        "geometry": [Point(2000.0, 0.0), Point(60000.0, 0.0)],
    }, crs="EPSG:25832")


def test_assign_education_locations_covers_all_persons():
    cfg = {
        "slope_by_level": {
            "kindergarten": -0.5,
            "grundschule": -0.3, "sekundar_1": -0.15,
            "oberstufe": -0.08, "bbs": -0.05,
        },
        "slope_by_level_rs7": None,
        "max_radius_km_by_level": {
            "kindergarten": 8.0,
            "grundschule": 15.0, "sekundar_1": 30.0,
            "oberstufe": 60.0, "bbs": 100.0,
        },
        "university_slope": -0.08, "university_max_radius_km": 150.0,
        "max_iterations": 50, "tolerance": 1e-6,
        "bbs_share": 0.0,   # deterministically send all upper_secondary to oberstufe
    }
    out = assign_education_locations(
        _persons(), _nds_schools(), _universities(), _kita(), cfg,
        rng=np.random.RandomState(0),
    )
    assert list(out.columns) == ["person_id", "commune_id", "location_id", "geometry"]
    assert set(out["person_id"]) == {1, 2, 3, 4, 5}
    assert len(out) == 5
    by_pid = out.set_index("person_id")["location_id"].to_dict()
    assert by_pid[2] == "g1"
    assert by_pid[3] == "s1"
    assert by_pid[4] == "o1"
    # Person 1 (age 4) must be routed to a real Kita facility.
    assert by_pid[1] in {"kita_a", "kita_b"}
    # Person 5 (age 30) must be routed to a real university facility, not an OSM point.
    assert by_pid[5] in {"uni_a", "uni_b"}


def test_slope_vector_for_level_uses_rs7_override_then_falls_back():
    rs7 = pd.Series([72, 74, 99])   # 99 is an RS7 with no override
    by_level_rs7 = {"grundschule": {72: -0.5, 74: -0.2}}
    scalar_by_level = {"grundschule": -0.3}
    out = slope_vector_for_level("grundschule", rs7, by_level_rs7, scalar_by_level)
    assert list(out) == [-0.5, -0.2, -0.3]   # 99 falls back to the scalar


def test_slope_vector_for_level_scalar_when_no_rs7_dict():
    rs7 = pd.Series([72, 74])
    out = slope_vector_for_level("grundschule", rs7, None, {"grundschule": -0.3})
    assert list(out) == [-0.3, -0.3]


# ---------------------------------------------------------------------------
# Slope-override fallback observability (CLAUDE.md "Fallback transparency"):
# a pupil whose home RS7 is unmatched (-1) or absent from the override dict
# silently takes the scalar slope; that must be observable as a PRIMARY-vs-
# FALLBACK rate, with the PRIMARY (per-RS7 override) path provably taken when
# every pupil's RS7 is covered.
# ---------------------------------------------------------------------------

def test_slope_vector_primary_override_taken_no_fallback(capsys):
    # Every pupil's home RS7 has a per-RS7 override -> PRIMARY path fully taken,
    # scalar fallback 0, no WARNING.
    rs7 = pd.Series([72, 74, 72, 74])
    by_level_rs7 = {"grundschule": {72: -0.5, 74: -0.2}}
    out = slope_vector_for_level("grundschule", rs7, by_level_rs7,
                                 {"grundschule": -0.3})
    assert list(out) == [-0.5, -0.2, -0.5, -0.2]
    log = capsys.readouterr().out
    assert "[education:grundschule]" in log
    assert "primary 4/4 (100.0%) per-RS7 override" in log
    assert "scalar fallback 0 (0.0%)" in log
    assert "WARNING" not in log


def test_slope_vector_unmatched_rs7_counted_as_fallback(capsys):
    # home_rs7 == -1 (unmatched to a Gemeinde) and an RS7 absent from the dict
    # both fall back to the scalar slope; the fallback must be COUNTED and
    # WARNING-prefixed when its share exceeds the threshold.
    rs7 = pd.Series([72, -1, 99, -1])    # only 72 is covered -> 3/4 fallback
    by_level_rs7 = {"grundschule": {72: -0.5}}
    out = slope_vector_for_level("grundschule", rs7, by_level_rs7,
                                 {"grundschule": -0.3})
    assert list(out) == [-0.5, -0.3, -0.3, -0.3]   # drawn slopes unchanged
    log = capsys.readouterr().out
    assert "primary 1/4 (25.0%) per-RS7 override" in log
    assert "scalar fallback 3 (75.0%)" in log
    assert "WARNING: " in log


# ---------------------------------------------------------------------------
# Age-resolved BBS share (model improvement #14)
# ---------------------------------------------------------------------------

def test_bbs_share_vector_none_is_scalar_for_all():
    ages = pd.Series([16, 17, 18, 19])
    out = bbs_share_vector(ages, None, 0.681)
    assert list(out) == [0.681, 0.681, 0.681, 0.681]


def test_bbs_share_vector_uses_age_override_then_falls_back():
    ages = pd.Series([16, 17, 19, 18])
    by_age = {16: 0.2, 17: 0.5, 19: 0.9}   # 18 missing -> scalar fallback
    out = bbs_share_vector(ages, by_age, 0.681)
    assert list(out) == [0.2, 0.5, 0.9, 0.681]


def test_bbs_share_vector_accepts_string_age_keys():
    """synpp/YAML config may deliver age keys as strings; they must coerce."""
    ages = pd.Series([16, 19])
    by_age = {"16": 0.2, "19": 0.9}
    out = bbs_share_vector(ages, by_age, 0.681)
    assert list(out) == [0.2, 0.9]


def _upper_secondary_persons():
    """Eight age-16-19 pupils plus one university student, at one origin."""
    ages = [16, 16, 17, 17, 18, 18, 19, 19, 30]
    return gpd.GeoDataFrame({
        "person_id": list(range(1, len(ages) + 1)),
        "age": ages,
        "home_rs7": [72] * len(ages),
        "geometry": [Point(0.0, 0.0)] * len(ages),
    }, crs="EPSG:25832")


def _base_cfg():
    return {
        "slope_by_level": {
            "kindergarten": -0.5,
            "grundschule": -0.3, "sekundar_1": -0.15,
            "oberstufe": -0.08, "bbs": -0.05,
        },
        "slope_by_level_rs7": None,
        "max_radius_km_by_level": {
            "kindergarten": 8.0,
            "grundschule": 15.0, "sekundar_1": 30.0,
            "oberstufe": 60.0, "bbs": 100.0,
        },
        "university_slope": -0.08, "university_max_radius_km": 150.0,
        "max_iterations": 50, "tolerance": 1e-6,
        "bbs_share": 0.681,
    }


def _expected_levels_scalar(ages, share, seed):
    """Reproduce the legacy scalar draw for the given upper-secondary ages."""
    rng = np.random.RandomState(seed)
    draw = rng.random_sample(size=len(ages)) < share
    return np.where(draw, "bbs", "oberstufe")


def test_bbs_split_none_path_byte_identical_to_legacy_scalar():
    """With education_bbs_share_by_age absent, the per-pupil split must use the
    exact same RNG sequence and assignment as the legacy scalar code path."""
    persons = _upper_secondary_persons()
    cfg = _base_cfg()
    # No "bbs_share_by_age" key at all -> must behave like the scalar path.
    out = assign_education_locations(
        persons, _nds_schools(), _universities(), _kita(), cfg,
        rng=np.random.RandomState(7),
    )
    # Recompute the expected per-pupil level with the legacy scalar logic.
    us_ages = [a for a in persons["age"] if 16 <= a <= 19]
    expected = _expected_levels_scalar(us_ages, cfg["bbs_share"], seed=7)
    # oberstufe -> "o1", bbs -> "b1" in _nds_schools().
    expected_loc = ["b1" if lv == "bbs" else "o1" for lv in expected]
    by_pid = out.set_index("person_id")["location_id"].to_dict()
    got_loc = [by_pid[pid] for pid in range(1, len(us_ages) + 1)]
    assert got_loc == expected_loc


def test_bbs_split_none_explicit_key_byte_identical():
    """An explicit education_bbs_share_by_age=None is identical to omitting it."""
    persons = _upper_secondary_persons()
    cfg = _base_cfg()
    cfg["bbs_share_by_age"] = None
    out = assign_education_locations(
        persons, _nds_schools(), _universities(), _kita(), cfg,
        rng=np.random.RandomState(7),
    )
    us_ages = [a for a in persons["age"] if 16 <= a <= 19]
    expected = _expected_levels_scalar(us_ages, cfg["bbs_share"], seed=7)
    expected_loc = ["b1" if lv == "bbs" else "o1" for lv in expected]
    by_pid = out.set_index("person_id")["location_id"].to_dict()
    got_loc = [by_pid[pid] for pid in range(1, len(us_ages) + 1)]
    assert got_loc == expected_loc


def test_bbs_split_by_age_matches_per_age_probability():
    """With a provided age->share dict, the BBS probability per age must match
    the dict. Verified on a large synthetic single-age cohort with a fixed seed:
    age 16 -> ~0.2 BBS, age 19 -> ~0.9 BBS."""
    n = 4000
    ages = [16] * n + [19] * n
    persons = gpd.GeoDataFrame({
        "person_id": list(range(1, 2 * n + 1)),
        "age": ages,
        "home_rs7": [72] * (2 * n),
        "geometry": [Point(0.0, 0.0)] * (2 * n),
    }, crs="EPSG:25832")
    cfg = _base_cfg()
    cfg["bbs_share_by_age"] = {16: 0.2, 19: 0.9}
    out = assign_education_locations(
        persons, _nds_schools(), _universities(), _kita(), cfg,
        rng=np.random.RandomState(1),
    )
    by_pid = out.set_index("person_id")["location_id"].to_dict()
    age16_pids = range(1, n + 1)
    age19_pids = range(n + 1, 2 * n + 1)
    bbs16 = np.mean([by_pid[p] == "b1" for p in age16_pids])
    bbs19 = np.mean([by_pid[p] == "b1" for p in age19_pids])
    assert abs(bbs16 - 0.2) < 0.02
    assert abs(bbs19 - 0.9) < 0.02


def test_bbs_split_by_age_missing_age_falls_back_to_scalar():
    """Ages absent from the dict use the scalar education_bbs_share. With a
    scalar of 1.0 and only age 16 overridden to 0.0, all age-18 pupils go to
    BBS while all age-16 pupils go to oberstufe."""
    n = 1500
    ages = [16] * n + [18] * n
    persons = gpd.GeoDataFrame({
        "person_id": list(range(1, 2 * n + 1)),
        "age": ages,
        "home_rs7": [72] * (2 * n),
        "geometry": [Point(0.0, 0.0)] * (2 * n),
    }, crs="EPSG:25832")
    cfg = _base_cfg()
    cfg["bbs_share"] = 1.0                 # scalar fallback -> always BBS
    cfg["bbs_share_by_age"] = {16: 0.0}    # age 16 overridden -> never BBS
    out = assign_education_locations(
        persons, _nds_schools(), _universities(), _kita(), cfg,
        rng=np.random.RandomState(2),
    )
    by_pid = out.set_index("person_id")["location_id"].to_dict()
    assert all(by_pid[p] == "o1" for p in range(1, n + 1))           # age 16
    assert all(by_pid[p] == "b1" for p in range(n + 1, 2 * n + 1))   # age 18


# #465: adults from education_adult_min_age on choose among ALL education facilities (schools and universities, uniform
# weights) by distance; before, every person aged 20+ went to a university (in run i465-wpe-smoke-1pct-2026-10-23 a
# 43-year-old with a 5-minute survey walk to education walked 4 x 28 km to a university 22 km away; 45 % of the adult
# education trips ended over 15 km from home).

def _adults(n, age):
    return gpd.GeoDataFrame({"person_id": range(100, 100 + n), "age": [age] * n, "home_rs7": [72] * n,
                             "geometry": [Point(0.0, 0.0)] * n}, crs="EPSG:25832")


def _adult_cfg():
    return dict(_base_cfg(), adult_education_min_age=30, adult_education_slope=-0.15,
                adult_education_max_radius_km=30.0)


def test_adults_from_the_minimum_age_choose_among_all_education_facilities_by_distance(capsys):
    students = assign_education_locations(_adults(200, 25), _nds_schools(), _universities(), _kita(), _adult_cfg(),
                                          rng=np.random.RandomState(1))
    adults = assign_education_locations(_adults(400, 43), _nds_schools(), _universities(), _kita(), _adult_cfg(),
                                        rng=np.random.RandomState(1))
    assert set(students["location_id"]) <= {"uni_a", "uni_b"}               # below the minimum age: universities
    chosen = adults["location_id"].value_counts()
    assert "uni_b" not in chosen                                             # 60 km, beyond the 30 km radius
    # uniform weights and exp(-0.15 d): the four schools at 0.5-1.5 km hold 82 % of the attraction, uni_a (2 km) 18 %
    assert chosen.reindex(["g1", "s1", "o1", "b1"]).fillna(0).sum() / len(adults) > 0.7
    assert "adult_education" in capsys.readouterr().out                     # the split is logged


def test_without_the_minimum_age_every_adult_still_goes_to_a_university():
    out = assign_education_locations(_adults(50, 43), _nds_schools(), _universities(), _kita(), _base_cfg(),
                                     rng=np.random.RandomState(1))
    assert set(out["location_id"]) <= {"uni_a", "uni_b"}


@pytest.mark.parametrize("min_age, slope, radius, key", [
    (True, -0.15, 30.0, "education_adult_min_age"), (19, -0.15, 30.0, "education_adult_min_age"),
    (30.5, -0.15, 30.0, "education_adult_min_age"), (30, 0.0, 30.0, "education_adult_slope"),
    (30, float("nan"), 30.0, "education_adult_slope"), (30, -0.15, 0.0, "education_adult_max_radius_km")])
def test_invalid_adult_education_settings_are_refused(min_age, slope, radius, key):
    from braunschweig.synthesis.locations.education_gravity import check_adult_education_settings
    with pytest.raises(ValueError, match=key):
        check_adult_education_settings(min_age, slope, radius)


# #746 (ADR-0227): with the venue switch ON the adults choose among the committed adult learning venues, weighted by
# teaching places, with the same distance decay; with the switch OFF (no venue frame) the code is today's.

def _venues(rows):
    """Adult learning venues as the stage ``adult_learning_venues`` returns them: ``[(id, x, y, capacity), ...]``."""
    return gpd.GeoDataFrame({
        "location_id": [r[0] for r in rows], "commune_id": ["031010000000"] * len(rows),
        "capacity": [float(r[3]) for r in rows], "audience": "general", "venue_type": "language",
        "venue_evidence": "documented", "geometry": [Point(r[1], r[2]) for r in rows]}, crs="EPSG:25832")


def _mixed_persons():
    ages = [4, 7, 12, 17, 30, 43, 55] * 6
    points = np.random.RandomState(5).uniform(-3000, 3000, (len(ages), 2))
    return gpd.GeoDataFrame({"person_id": range(1, len(ages) + 1), "age": ages, "home_rs7": [72] * len(ages),
                             "geometry": [Point(x, y) for x, y in points]}, crs="EPSG:25832")


# The location ids of the code BEFORE the venue switch existed (commit 0560c337), seed 1234 on _mixed_persons:
# schools and universities with uniform weights for the adults. Captured by running that code, not re-implemented.
_LOCATIONS_BEFORE_THE_VENUE_SWITCH = [
    "g1", "g1", "g1", "g1", "g1", "g1", "s1", "s1", "s1", "s1", "s1", "s1", "o1", "o1", "b1", "b1", "b1", "b1",
    "kita_b", "kita_b", "kita_a", "kita_b", "kita_a", "kita_b", "uni_a", "o1", "b1", "g1", "b1", "b1", "g1",
    "uni_a", "o1", "uni_a", "g1", "g1", "g1", "b1", "o1", "o1", "g1", "o1"]


def test_adults_choose_among_venues_by_places_and_distance():
    # Two venues 3 km from the adults, 1 and 3 teaching places: the same distance decay for both, so the share at
    # the larger one is 3/4 (binomial standard error 0.007 at 4000 adults; a correct draw misses [0.72, 0.78] with
    # probability below 1e-4). The venue frame carries the places as ``capacity``.
    out = assign_education_locations(
        _adults(4000, 43), _nds_schools(), _universities(), _kita(), _adult_cfg(), rng=np.random.RandomState(7),
        df_adult_venues=_venues([("adult_small", 3000.0, 0.0, 1), ("adult_large", 0.0, 3000.0, 3)]))
    share_large = (out["location_id"] == "adult_large").mean()
    assert 0.72 <= share_large <= 0.78
    assert set(out["location_id"]) == {"adult_small", "adult_large"}


def test_with_venues_every_adult_sits_at_a_venue():
    out = assign_education_locations(
        _mixed_persons(), _nds_schools(), _universities(), _kita(), _adult_cfg(), rng=np.random.RandomState(1234),
        df_adult_venues=_venues([("adult_v1", 1500.0, 0.0, 4), ("adult_v2", -2500.0, 1000.0, 2)]))
    ages = _mixed_persons().set_index("person_id")["age"]
    out_ages = out["person_id"].map(ages)
    at_venue = out["location_id"].str.startswith("adult_")
    assert at_venue[out_ages >= 30].all()                       # no school or university id among the adults
    assert not at_venue[out_ages < 30].any()                    # the venues belong to the adult draw only
    assert out.loc[at_venue, "commune_id"].eq("031010000000").all()
    assert out.loc[at_venue, "geometry"].map(lambda p: (p.x, p.y)).isin([(1500.0, 0.0), (-2500.0, 1000.0)]).all()


def test_venue_switch_off_keeps_todays_assignments():
    for kwargs in ({}, {"df_adult_venues": None}):
        out = assign_education_locations(_mixed_persons(), _nds_schools(), _universities(), _kita(), _adult_cfg(),
                                         rng=np.random.RandomState(1234), **kwargs)
        assert out["location_id"].tolist() == _LOCATIONS_BEFORE_THE_VENUE_SWITCH


def _routed_persons():
    """Under the student-status routing: pupils and a Kita child, non-student adults (adult education) and adult
    apprentices and pupils (``bbs_adult``, drawn after the adults); nobody studies, so the university step is empty."""
    ages = [4, 7, 12, 17, 43, 52, 24, 33, 22, 61, 38] * 5
    taet = [3, 9, 9, 9, 3, 7, 8, 9, 9, 3, 3] * 5
    points = np.random.RandomState(11).uniform(-3000, 3000, (len(ages), 2))
    return gpd.GeoDataFrame({"person_id": range(1, len(ages) + 1), "age": ages, "P_TAET": taet,
                             "home_rs7": [72] * len(ages), "geometry": [Point(x, y) for x, y in points]},
                            crs="EPSG:25832")


def _flow_inputs():
    from braunschweig.synthesis.locations.education_gravity import UniversityFlowInputs
    return UniversityFlowInputs(seed=None, shares=None, dropped_destinations=[], home_kreis=None, leg_km=None,
                                day_state=None, rule="home_distance", fit_tolerance=1e-6, fit_max_iterations=10,
                                fallback_warn_share=0.25, rng=np.random.default_rng(3))


def test_venue_switch_leaves_every_other_level_unchanged():
    cfg = dict(_adult_cfg(), student_flows_enabled=True)

    def run(venues):
        return assign_education_locations(_routed_persons(), _nds_schools(), _universities(), _kita(), cfg,
                                          rng=np.random.RandomState(1234), university_flows=_flow_inputs(),
                                          university_report={}, df_adult_venues=venues)
    off = run(None).set_index("person_id")
    on = run(_venues([("adult_v1", 1500.0, 0.0, 4), ("adult_v2", -2500.0, 1000.0, 2)])).set_index("person_id")
    assert set(off.index) == set(on.index)
    on = on.loc[off.index]
    levels = off["routed_level"]
    assert set(levels) >= {"kindergarten", "grundschule", "sekundar_1", "oberstufe", "bbs", "bbs_adult",
                           "adult_education"}
    other = levels != "adult_education"
    assert (off.loc[other, "location_id"] == on.loc[other, "location_id"]).all()    # bbs_adult included
    assert (levels == "bbs_adult").sum() > 0
    assert not off.loc[~other, "location_id"].str.startswith("adult_").any()
    assert on.loc[~other, "location_id"].str.startswith("adult_").all()


def test_adult_beyond_the_radius_gets_the_nearest_venue_and_is_counted(capsys):
    # Both venues lie beyond the 30 km radius (upper-Harz case): every adult takes the NEAREST venue, whatever the
    # places, and the line of ``_log_fallback`` counts all of them as fallback.
    out = assign_education_locations(
        _adults(50, 43), _nds_schools(), _universities(), _kita(), _adult_cfg(), rng=np.random.RandomState(1),
        df_adult_venues=_venues([("adult_far", 40000.0, 0.0, 1), ("adult_farther", 0.0, 55000.0, 100)]))
    assert set(out["location_id"]) == {"adult_far"}
    line = next(l for l in capsys.readouterr().out.splitlines() if "[education:adult_education] primary" in l)
    assert "primary 0/50" in line and "fallback 50 (100.0%)" in line
