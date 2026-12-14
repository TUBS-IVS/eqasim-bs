"""Education escort goes to the facilities the primary placement uses (issue #748, Task 6d).

Defects these tests catch: an escort weight that stays the OSM area x floors proxy instead of the
places / pupils / students a facility holds; the SrV split between primary and other schools
being lost (a large secondary school outweighing the primary schools the SrV legs mostly go
to); a facility without capacity still drawing escorts; a drawn type without any candidate
passing silently; a school with several levels, or two university sites sharing one building,
becoming several candidates at one point (or the merge dropping a capacity); a facility outside
every municipality (a surrounding university) becoming an escort destination, or a kept candidate
without its municipality, which the comparison of legs leaving the home municipality needs; and the
osm_area switch changing today's frame, its counters or its warnings, or still requesting the
facility stages.

Synthetic frames only; the real-data check is in the task report of #748 (Task 6d).
"""
from __future__ import annotations

import json
import logging
import re

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig import synpp_tokens
from braunschweig.synthesis.locations import secondary_candidates
from braunschweig.synthesis.locations.secondary_chainsolvers import candidates as sc

CRS = "EPSG:25832"
COMMUNE = "031010000000"
KITA_STAGE = "braunschweig.data.schools.kita_facilities"
SCHOOL_STAGE = "braunschweig.data.schools.facilities"
UNIVERSITY_STAGE = "braunschweig.data.schools.university_facilities"
EDUCATION_STAGE = "synthesis.locations.education"
MUNICIPALITY_STAGE = "data.spatial.municipalities"
COMMUNE_B = "031580037037"
#: The primary / other school split of a hypothetical SrV table (the committed one is read only
#: by tests/test_derive_escort_location_weights.py).
SHARES = {("grundschule",): 0.6, ("sekundar_1", "oberstufe", "bbs"): 0.4}


def _base_candidates():
    return gpd.GeoDataFrame(
        {"location_id": ["sec_b_1"], "commune_id": [COMMUNE], "iris_id": [COMMUNE],
         "offers_shop": [True], "offers_leisure": [False], "offers_other": [False],
         "offers_escort": [True], "pot_shop": [5.0], "pot_shop_daily": [5.0],
         "pot_shop_non_daily": [0.0], "pot_leisure": [0.0], "pot_other": [0.0]},
        geometry=[Point(0, 0)], crs=CRS)


def _kitas(capacities=(12.5, 40.0)):
    """braunschweig.data.schools.kita_facilities output: location_id, capacity (places)."""
    return gpd.GeoDataFrame(
        {"location_id": [f"kita_{n}" for n in range(len(capacities))],
         "capacity": [float(c) for c in capacities]},
        geometry=[Point(100 + 10 * n, 100) for n in range(len(capacities))], crs=CRS)


def _schools(rows=None):
    """braunschweig.data.schools.facilities output: one row per (school, level); abs_3 holds
    two levels at one point."""
    rows = rows or [("abs_1", "grundschule", 100.0, (200, 200)), ("abs_2", "grundschule", 300.0, (210, 200)),
                    ("abs_3", "sekundar_1", 600.0, (220, 200)), ("abs_3", "oberstufe", 200.0, (220, 200)),
                    ("bbs_4", "bbs", 200.0, (230, 200))]
    return gpd.GeoDataFrame(
        {"school_id": [r[0] for r in rows], "level": [r[1] for r in rows],
         "capacity": [r[2] for r in rows], "commune_id": ["03101000"] * len(rows),
         "geocode_quality": ["address"] * len(rows)},
        geometry=[Point(*r[3]) for r in rows], crs=CRS)


def _universities():
    """braunschweig.data.schools.university_facilities output of the flows path: two local sites
    share the building at (300, 300); one surrounding institution far outside."""
    return gpd.GeoDataFrame(
        {"location_id": ["uni_loc_tu_0", "uni_loc_hbk_0", "uni_loc_tu_1", "uni_sur_hannover"],
         "capacity": [900.0, 100.0, 250.0, 5000.0],
         "destination_id": ["TU", "HBK", "TU", "Hannover"],
         "scope": ["local", "local", "local", "surrounding"],
         "site_ags8": ["03101000", "03101000", "03101000", "03241001"]},
        geometry=[Point(300, 300), Point(300, 300), Point(320, 300), Point(-60000, 0)], crs=CRS)


def _municipalities(commune_ids=(COMMUNE, COMMUNE_B)):
    """data.spatial.municipalities: commune A west of x = 205, commune B east of it; the point
    (-60000, 0) lies outside both."""
    return gpd.GeoDataFrame({"commune_id": list(commune_ids)},
                            geometry=[box(-1000, -1000, 205, 1000), box(205, -1000, 5000, 1000)], crs=CRS)


def _append(facilities, shares=None, municipalities=None, report=None):
    return sc.append_escort_candidates(
        _base_candidates(), facilities=facilities, school_level_shares=shares,
        df_municipalities=_municipalities() if municipalities is None else municipalities, report=report)


def _escort_weights(out, offer):
    rows = out[out[offer].astype(bool)]
    return dict(zip(rows["location_id"], rows["pot_escort_edu"].astype(float)))


def _facility_counts(report, education_type):
    """(candidates, capacity) of one type's block of the stage report."""
    block = report["escort_facilities"][education_type]
    return block["n_candidates"], block["capacity_sum"]


def test_kindergarten_escort_weight_is_the_place_count():
    kitas = _kitas()
    report = {}
    out = _append({"kindergarten": kitas}, report=report)
    assert _escort_weights(out, "offers_escort_edu_kindergarten") == {
        "sec_edu_kita_0": 12.5, "sec_edu_kita_1": 40.0}
    edu = out[out["location_id"].str.startswith("sec_edu_")].set_index("location_id")
    # The escort candidate is the facility's own point, carrying only the kindergarten offer.
    assert edu.geometry.equals(gpd.GeoSeries(kitas.geometry.values, index=edu.index, crs=CRS))
    assert not edu[["offers_escort_edu_school", "offers_escort_edu_university",
                    "offers_shop", "offers_leisure", "offers_other",
                    "offers_escort_residential"]].to_numpy().any()
    assert out.loc[out["location_id"] == "sec_b_1", "pot_escort_edu"].tolist() == [0.0]
    assert _facility_counts(report, "kindergarten") == (2, 52.5)


def test_school_escort_follows_the_srv_split_between_primary_and_other_schools():
    """Primary 400 pupils, other 1,000, SrV split 0.6 / 0.4. Hand-computed weight
    capacity x share x 1,400 / group pupils: abs_1 100 x 0.6 x 3.5 = 210, abs_2 630,
    abs_3 (600 + 200) x 0.4 x 1.4 = 448 (one candidate for its two levels), bbs_4 112.
    The primary schools hold 840 / 1,400 = 0.6 of the weight although they hold 29 % of the
    pupils; the total stays the 1,400 pupils. abs_3's two level rows merge: one merge, both
    capacities summed."""
    report = {}
    out = _append({"school": _schools()}, SHARES, report=report)
    weights = _escort_weights(out, "offers_escort_edu_school")
    assert weights == pytest.approx({"sec_edu_abs_1": 210.0, "sec_edu_abs_2": 630.0,
                                     "sec_edu_abs_3": 448.0, "sec_edu_bbs_4": 112.0})
    primary = weights["sec_edu_abs_1"] + weights["sec_edu_abs_2"]
    assert primary / sum(weights.values()) == pytest.approx(0.6)
    assert not out.loc[out["offers_escort_edu_school"].astype(bool),
                       ["offers_escort_edu_kindergarten", "offers_escort_edu_university"]].to_numpy().any()
    assert _facility_counts(report, "school") == (4, 1400.0)
    assert report["escort_facilities"]["school"]["n_merged"] == 1


def test_university_escort_is_the_local_sites_one_candidate_per_building():
    """Two local sites sharing a building are one candidate with both enrollments (one merge);
    the surrounding institution lies outside every municipality and is no escort candidate."""
    report = {}
    out = _append({"university": _universities()}, report=report)
    assert _escort_weights(out, "offers_escort_edu_university") == {
        "sec_edu_uni_loc_hbk_0": 1000.0, "sec_edu_uni_loc_tu_1": 250.0}
    assert _facility_counts(report, "university") == (2, 1250.0)
    assert report["escort_facilities"]["university"]["n_merged"] == 1
    assert report["escort_facilities"]["university"]["n_outside_municipality"] == 1


def test_facility_without_capacity_is_no_candidate():
    universities = _universities()
    universities.loc[universities["location_id"] == "uni_loc_tu_1", "capacity"] = 0.0
    report = {}
    out = _append({"kindergarten": _kitas((12.5, 0.0, np.nan)), "university": universities}, report=report)
    assert _escort_weights(out, "offers_escort_edu_kindergarten") == {"sec_edu_kita_0": 12.5}
    assert _escort_weights(out, "offers_escort_edu_university") == {"sec_edu_uni_loc_hbk_0": 1000.0}
    assert not out["location_id"].isin(["sec_edu_kita_1", "sec_edu_kita_2", "sec_edu_uni_loc_tu_1"]).any()
    assert _facility_counts(report, "kindergarten") == (1, 12.5)
    assert report["escort_facilities"]["kindergarten"]["n_without_capacity"] == 2

    with pytest.raises(ValueError, match="negative capacity"):
        _append({"kindergarten": _kitas((5.0, -1.0))})


@pytest.mark.parametrize("facilities, shares, message", [
    ({"kindergarten": _kitas((0.0, 0.0))}, None, "kindergarten"),
    ({"university": _universities().iloc[[3]]}, None, "university"),
    ({"school": _schools([("abs_3", "sekundar_1", 600.0, (220, 200))])}, SHARES, "grundschule"),
    ({"school": _schools([("abs_9", "hochschule", 50.0, (220, 200))])}, SHARES, "hochschule"),
    ({"school": _schools()}, {("grundschule",): 0.6, ("sekundar_1", "oberstufe", "bbs"): 0.3}, "sum"),
    ({"school": _schools()}, {("grundschule",): np.nan, ("sekundar_1", "oberstufe", "bbs"): np.nan},
     "finite"),
    ({"school": _schools()}, None, "school_level_shares"),
], ids=["kindergarten_all_without_capacity", "university_only_surrounding",
        "primary_group_without_school", "level_in_no_group", "shares_not_summing_to_one",
        "shares_not_finite", "school_without_shares"])
def test_type_without_candidates_raises(facilities, shares, message):
    with pytest.raises(ValueError, match=message):
        _append(facilities, shares)


def test_escort_facility_gets_its_municipality(caplog):
    """Every kept candidate carries the municipality its point lies in (commune and IRIS id, as the
    landuse candidates get theirs); a Kita outside every municipality is no candidate, counted, with
    a warning through the module logger; no municipality frame at all raises."""
    kitas = _kitas((12.5, 40.0, 8.0))
    kitas.loc[2, "geometry"] = Point(-60000, 0)
    report = {}
    with caplog.at_level(logging.INFO, logger=sc.__name__):
        out = _append({"kindergarten": kitas, "school": _schools()}, SHARES, report=report)
    edu = out[out["location_id"].str.startswith("sec_edu_")].set_index("location_id")
    assert edu["commune_id"].to_dict() == {
        "sec_edu_kita_0": COMMUNE, "sec_edu_kita_1": COMMUNE, "sec_edu_abs_1": COMMUNE,
        "sec_edu_abs_2": COMMUNE_B, "sec_edu_abs_3": COMMUNE_B, "sec_edu_bbs_4": COMMUNE_B}
    assert edu["iris_id"].equals(edu["commune_id"])
    assert report["escort_facilities"]["kindergarten"]["n_outside_municipality"] == 1
    warnings = [r for r in caplog.records if r.name == sc.__name__ and r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "kindergarten" in warnings[0].getMessage()

    with pytest.raises(ValueError, match="df_municipalities"):
        sc.append_escort_candidates(_base_candidates(), facilities={"kindergarten": _kitas()})


@pytest.mark.parametrize("missing_id", ["", "  ", None, np.nan], ids=["empty", "blank", "none", "nan"])
def test_facility_in_a_municipality_without_id_raises(missing_id):
    """A Kita inside a municipality whose commune_id is missing is kept, so it must raise, not pass as
    outside the region (a NaN id cast to text would read 'nan')."""
    with pytest.raises(ValueError, match="municipality without a commune_id"):
        _append({"kindergarten": _kitas()}, municipalities=_municipalities((missing_id, COMMUNE_B)))


@pytest.mark.parametrize("drop_scope", [False, True], ids=["flows_scope", "id_prefix"])
def test_surrounding_university_inside_the_region_raises(drop_scope):
    """A surrounding institution (scope, or the uni_sur_ id of the path without the flows) lying inside
    a municipality would enter as a site with the region's out-commuting students as weight."""
    universities = _universities()
    universities.loc[universities["location_id"] == "uni_sur_hannover", "geometry"] = Point(400, 300)
    if drop_scope:
        universities = universities.drop(columns=["destination_id", "scope", "site_ags8"])
    with pytest.raises(ValueError, match="uni_sur_hannover"):
        _append({"university": universities})


# --------------------------------------------------------------------------- #
# The stage: which source, which stages, which draw types, which token.
# --------------------------------------------------------------------------- #
class _RecordingContext:
    def __init__(self, config=None, stages=None, path=None):
        self._config = dict(config or {})
        self._stages = dict(stages or {})
        self._path = path
        self.requested_stages, self.requested_config = [], []

    def path(self):
        return str(self._path)

    def stage_report(self):
        with open(self._path / secondary_candidates.STAGE_REPORT_FILENAME, encoding="utf-8") as fh:
            return json.load(fh)

    def config(self, key, *args, **kwargs):
        # configure() declares a key with its default (synpp stores it); validate() and execute()
        # read a declared key by name alone and fail on an undeclared one, as synpp does.
        self.requested_config.append(key)
        if args or "default" in kwargs:
            self._config.setdefault(key, args[0] if args else kwargs["default"])
        if key not in self._config:
            raise KeyError(f"config key {key!r} was not declared")
        return self._config[key]

    def stage(self, name, **kwargs):
        self.requested_stages.append(name)
        if name not in self._stages:
            raise KeyError(f"stage {name!r} not stubbed")
        return self._stages[name]


def _osm_education():
    return gpd.GeoDataFrame({
        "fake": [False, False, True, False],
        "education_type": pd.Categorical(["kindergarten", "school", "kindergarten", "unknown"]),
        "weight": [100.0, 400.0, 1.0, 7.0],
        "location_id": ["edu_0", "edu_1", "edu_2", "edu_3"],
        "commune_id": [COMMUNE] * 4, "iris_id": [COMMUNE] * 4,
    }, geometry=[Point(2, 2), Point(3, 3), Point(4, 4), Point(5, 5)], crs=CRS)


def _stage_context(source, path, **extra_config):
    config = {
        "secondary_building_potentials": True, "secondary_external_candidates": False,
        "cordon_enabled": True, "secondary_leisure_subtype_split": True,
        "leisure_visit_building_potential": True, "escort_purpose": True,
        "secondary_srv_location_types": False, "secondary_other_subtype_split": False,
        "secondary_visit_weight": "footprint_area",
    }
    if source is not None:
        config["secondary_escort_education_source"] = source
    config.update(extra_config)
    potentials = gpd.GeoDataFrame(
        {"building_id": [11], "potential_retail_daily": [4.0], "potential_retail_non_daily": [1.0],
         "potential_leisure": [0.0], "potential_errands": [2.0], "commune_id": [COMMUNE]},
        geometry=[box(0, 0, 5, 5)], crs=CRS)
    legacy = gpd.GeoDataFrame({"location_id": ["sec_0"], "commune_id": [COMMUNE], "iris_id": [COMMUNE],
                               "offers_shop": [True], "offers_leisure": [False], "offers_other": [True]},
                              geometry=[Point(0, 0)], crs=CRS)
    residential = gpd.GeoDataFrame({"building_id": [77], "weight": [2.5], "commune_id": [COMMUNE]},
                                   geometry=[Point(50, 50)], crs=CRS)
    return _RecordingContext(config=config, stages={
        "synthesis.locations.secondary": legacy,
        "braunschweig.data.building_potentials": potentials,
        "braunschweig.data.buildings": residential,
        EDUCATION_STAGE: _osm_education(),
        KITA_STAGE: _kitas(), SCHOOL_STAGE: _schools(), UNIVERSITY_STAGE: _universities(),
        MUNICIPALITY_STAGE: _municipalities(),
    }, path=path)


def test_osm_area_switch_is_todays_frame_without_counter_moves_or_warnings(caplog, capsys, tmp_path):
    """osm_area: the facility stages, the draw and the SrV school table are not read; the
    education escort rows are today's (the OSM features minus fake and unknown rows, weight =
    area x floors), with today's counters, no warning, and the token of the code alone."""
    context = _stage_context("osm_area", tmp_path)
    secondary_candidates.configure(context)
    assert EDUCATION_STAGE in context.requested_stages
    assert not {KITA_STAGE, SCHOOL_STAGE, UNIVERSITY_STAGE, MUNICIPALITY_STAGE} & set(context.requested_stages)
    assert not {"escort_locations_activities", "escort_locations_weights",
                "secondary_escort_school_level_shares_path"} & set(context.requested_config)
    with caplog.at_level(logging.INFO):
        out = secondary_candidates.execute(context)
    assert not {KITA_STAGE, SCHOOL_STAGE, UNIVERSITY_STAGE, MUNICIPALITY_STAGE} & set(context.requested_stages)

    edu = out[out["location_id"].str.startswith("sec_edu_")].set_index("location_id")
    assert edu["pot_escort_edu"].to_dict() == {"sec_edu_0": 100.0, "sec_edu_1": 400.0}
    assert edu["offers_escort_edu_kindergarten"].to_dict() == {"sec_edu_0": True, "sec_edu_1": False}
    assert edu["offers_escort_edu_school"].to_dict() == {"sec_edu_0": False, "sec_edu_1": True}
    assert edu["commune_id"].tolist() == [COMMUNE, COMMUNE]

    printed = capsys.readouterr().out
    line = next(t for t in printed.splitlines() if "escort candidates: appended" in t)
    counters = tuple(int(n) for n in re.findall(r"\d+", line))
    assert counters == (2, 1, 1, 0, 1, 1)  # rows, kindergarten, school, university, fake, unknown
    assert "escort facilities" not in printed and "WARNING" not in printed
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    report = context.stage_report()
    assert report["escort_facilities"] == {}  # the facility counters do not move
    assert report["escort_osm_area"] == {"n_rows_appended": 2, "n_kindergarten": 1, "n_school": 1, "n_university": 0,
                                         "n_excluded_fake": 1, "n_excluded_unknown_type": 1}

    token = secondary_candidates.validate(context)
    assert token == synpp_tokens.source_token(
        (), secondary_candidates._DEFERRED_HELPER_MODULE_NAMES,
        stage_label=secondary_candidates.__name__ + ".validate()")


def test_facilities_source_is_the_default_and_follows_the_draw(tmp_path, capsys):
    """Default facilities: the stages of the drawn education types are requested and read, the
    SrV school table is read and hashed; a type with weight 0 in the draw is neither requested
    nor required to have candidates; an unknown source is rejected."""
    table = tmp_path / "shares.csv"
    table.write_text("# hypothetical\nschool_group,srv_bhol_codes,school_levels,weight_share,"
                     "n_legs_unweighted\nprimary,4,grundschule,0.6,6\nother,5;7,sekundar_1;oberstufe;bbs,"
                     "0.4,4\n", encoding="utf-8")
    draw = {"escort_locations_activities": ["edu_kindergarten", "edu_school", "edu_university", "other"],
            "escort_locations_weights": [0.5, 0.3, 0.0, 0.2],
            "secondary_escort_school_level_shares_path": str(table)}
    context = _stage_context(None, tmp_path, **draw)
    del context._stages[UNIVERSITY_STAGE]  # not drawn, so never requested
    secondary_candidates.configure(context)
    assert {KITA_STAGE, SCHOOL_STAGE, MUNICIPALITY_STAGE} <= set(context.requested_stages)
    assert EDUCATION_STAGE not in context.requested_stages
    assert UNIVERSITY_STAGE not in context.requested_stages
    out = secondary_candidates.execute(context)
    assert UNIVERSITY_STAGE not in context.requested_stages
    assert _escort_weights(out, "offers_escort_edu_school")["sec_edu_abs_1"] == pytest.approx(210.0)
    assert _escort_weights(out, "offers_escort_edu_kindergarten") == {
        "sec_edu_kita_0": 12.5, "sec_edu_kita_1": 40.0}
    assert not out["offers_escort_edu_university"].any()
    escort_communes = out.loc[out["location_id"].str.startswith("sec_edu_"), "commune_id"]
    assert set(escort_communes) == {COMMUNE, COMMUNE_B}
    capsys.readouterr()
    # The stage writes the counts per drawn type (and the visit weight) to its report.
    report = context.stage_report()
    assert set(report["escort_facilities"]) == {"kindergarten", "school"}
    assert _facility_counts(report, "kindergarten") == (2, 52.5)
    assert report["escort_facilities"]["kindergarten"]["n_without_capacity"] == 0
    assert report["visit_weight"]["basis"] == "footprint_area"

    token = secondary_candidates.validate(context)
    assert token["escort_school_level_shares"] == synpp_tokens.text_file_sha256(table)

    with pytest.raises(ValueError, match="secondary_escort_education_source"):
        secondary_candidates.configure(_stage_context("osm", None))
