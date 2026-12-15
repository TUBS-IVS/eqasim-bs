"""An OSM education site polygon is counted once when its own buildings are present (ADR-0229, #748).

The synthetic tests run both stages end to end on one municipality: a fake ``pyrosm`` feeds
``eqasim_common.data.osm.locations.execute`` (which flags sites on the polygons, before the
centroid replaces them) and its output feeds ``eqasim_common.locations.education.execute``
(which drops the flagged sites and writes ``education_report.json``). Expected weights are
hand-computed: area (m2, EPSG:25832) x the default 2 floors.

The Kilindum test reads one real OSM chunk and is data-gated: set ``EQASIM_OSM_CHUNK_DIR`` to the
cache folder of ``eqasim_common.data.osm.chunked`` (the folder holding ``<commune_id>.osm.pbf``).
"""
import importlib
import json
import os
import sys
import types
import warnings
from pathlib import Path

import geopandas as gpd
import pytest
import shapely.geometry as geo

CRS = "EPSG:25832"
FLAG = "education_site_with_buildings"
SWITCH = "education_sites_counted_once"

SITE = geo.box(0.0, 0.0, 100.0, 100.0)            # 10,000 m2 grounds -> weight 20,000
OWN_BUILDING = geo.box(10.0, 10.0, 30.0, 30.0)    # 400 m2 inside the site -> weight 800
OTHER_SITE = geo.box(500.0, 500.0, 550.0, 550.0)  # 2,500 m2, no building inside -> weight 5,000


class _Context:
    """synpp context double: ``config`` takes the key alone in ``execute`` (see the synpp contract)."""

    def __init__(self, stages, config=None, path="unused"):
        self._stages = stages
        self._config = config or {}
        self._path = path

    def stage(self, name, *args, **kwargs):
        return self._stages[name]

    def config(self, name, *args, **kwargs):
        return self._config[name]

    def path(self, name=None):
        return self._path

    def progress(self, iterable, total=None):
        return iterable


def _features(rows):
    """rows: (geometry, building, amenity) triples -> a pyrosm-like GeoDataFrame."""
    return gpd.GeoDataFrame(
        {"id": range(1, len(rows) + 1),
         "building": [row[1] for row in rows],
         "amenity": [row[2] for row in rows]},
        geometry=[row[0] for row in rows], crs=CRS)


def _is_education_filter(osm_filter):
    return "kindergarten" in osm_filter.get("building", []) and "hotel" not in osm_filter.get("building", [])


def _is_work_filter(osm_filter):
    return "hotel" in osm_filter.get("building", [])


def _load_osm_stage(monkeypatch, education_rows, work_rows=None):
    class _FakeOSM:
        def __init__(self, path):
            pass

        def get_buildings(self, osm_filter):
            if _is_education_filter(osm_filter):
                return _features(education_rows)
            if work_rows is not None and _is_work_filter(osm_filter):
                return _features(work_rows)
            return None

        def get_data_by_custom_criteria(self, custom_filter, **kwargs):
            return None  # no ways-only retry result and no nodes: this file tests the site rule only

    monkeypatch.setitem(sys.modules, "pyrosm", types.SimpleNamespace(OSM=_FakeOSM))
    # setitem first so the undo also removes the module imported below when it was absent before
    monkeypatch.setitem(sys.modules, "eqasim_common.data.osm.locations", None)
    monkeypatch.delitem(sys.modules, "eqasim_common.data.osm.locations")
    return importlib.import_module("eqasim_common.data.osm.locations")


def _zones():
    return gpd.GeoDataFrame({"commune_id": ["A"], "iris_id": ["A0"]},
                            geometry=[geo.box(-1000.0, -1000.0, 1000.0, 1000.0)], crs=CRS)


def _run_osm_stage(monkeypatch, tmp_path, education_rows, work_rows=None):
    module = _load_osm_stage(monkeypatch, education_rows, work_rows)
    osm_path = tmp_path / "osm_stage"
    osm_path.mkdir(parents=True, exist_ok=True)
    context = _Context({"data.spatial.iris": _zones(), "eqasim_common.data.osm.chunked": ["A"],
                        "data.spatial.municipalities": _zones()},
                       config={"education_osm_read_all_sites": True, "kita_service_areas": False,
                               "education_node_duplicate_distance_meters": 50.0}, path=str(osm_path))
    return module.execute(context)


def _run_education_stage(df_osm, tmp_path, enabled=True, read_all_sites=True):
    from eqasim_common.locations import education

    tmp_path.mkdir(parents=True, exist_ok=True)  # synpp creates the stage cache folder
    context = _Context({"eqasim_common.data.osm.locations": df_osm, "data.spatial.municipalities": _zones()},
                       config={SWITCH: enabled, "education_osm_read_all_sites": read_all_sites},
                       path=str(tmp_path))
    result = education.execute(context)
    with open(os.path.join(str(tmp_path), "education_report.json"), encoding="utf-8") as handle:
        report = json.load(handle)
    return result, report


def _real_rows(result):
    real = result[~result["fake"]]
    return sorted(zip(real["education_type"].astype(str), real["weight"].astype(float)))


@pytest.mark.parametrize("education_type", ["kindergarten", "school", "university"])
def test_site_with_same_type_buildings_is_dropped(monkeypatch, tmp_path, education_type):
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [(SITE, None, education_type), (OWN_BUILDING, education_type, None)])

    result, _ = _run_education_stage(df_osm, tmp_path)

    # the grounds (weight 20,000) go; the own building (400 m2 x 2 floors) stays
    assert _real_rows(result) == [(education_type, 800.0)]


def test_other_type_building_keeps_the_site(monkeypatch, tmp_path):
    # a kindergarten site containing a school building: the school is not the kindergarten's own building
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [(SITE, None, "kindergarten"), (OWN_BUILDING, "school", None)])

    result, _ = _run_education_stage(df_osm, tmp_path)

    assert _real_rows(result) == [("kindergarten", 20000.0), ("school", 800.0)]


def test_site_without_buildings_stays(monkeypatch, tmp_path):
    # an own building OUTSIDE the site (in OTHER_SITE's place) does not count for it
    outside_building = geo.box(200.0, 200.0, 220.0, 220.0)
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [(SITE, None, "school"), (outside_building, "school", None)])

    result, _ = _run_education_stage(df_osm, tmp_path)

    assert _real_rows(result) == [("school", 800.0), ("school", 20000.0)]


def test_generic_building_with_amenity_is_not_an_own_building(monkeypatch, tmp_path):
    # building=yes + amenity=kindergarten is itself a site, never the own building of another site
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [(SITE, None, "kindergarten"), (OWN_BUILDING, "yes", "kindergarten")])

    result, _ = _run_education_stage(df_osm, tmp_path)

    assert _real_rows(result) == [("kindergarten", 800.0), ("kindergarten", 20000.0)]


def test_own_building_typed_otherwise_keeps_the_site(monkeypatch, tmp_path, capsys):
    # school grounds whose only building=school also carries amenity=kindergarten: the amenity types
    # that building a kindergarten, so it is not the school's own building and the grounds stay
    # (owner decision of 2026-12-10, ADR-0229)
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [(SITE, None, "school"), (OWN_BUILDING, "school", "kindergarten")])
    capsys.readouterr()

    result, report = _run_education_stage(df_osm, tmp_path)
    output = capsys.readouterr().out

    assert _real_rows(result) == [("kindergarten", 800.0), ("school", 20000.0)]
    school = report["by_education_type"]["school"]
    assert (school["dropped_site_polygons"], school["kept_sites_own_building_typed_otherwise"]) == (0, 1)
    assert report["total"]["kept_sites_own_building_typed_otherwise"] == 1
    assert "typed otherwise" in output


def test_flag_is_false_for_other_location_types(monkeypatch, tmp_path):
    rows = [(SITE, None, "school"), (OWN_BUILDING, "school", None)]
    df_osm = _run_osm_stage(monkeypatch, tmp_path, rows, work_rows=rows)

    assert df_osm[FLAG].dtype == bool
    work = df_osm[df_osm["location_type"] == "work"]
    education = df_osm[df_osm["location_type"] == "education"]
    assert len(work) == 2 and not work[FLAG].any()
    # the flag is set on the education site only (computed on the polygon, not the centroid)
    assert sorted(zip(education["building"].fillna("-"), education[FLAG])) == [("-", True), ("school", False)]


def test_dropped_count_and_weight_share_are_reported(monkeypatch, tmp_path, capsys):
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [
        (SITE, None, "kindergarten"), (OWN_BUILDING, "kindergarten", None), (OTHER_SITE, None, "school")])
    capsys.readouterr()  # the OSM stage's own floors warning is not part of this contract

    result, report = _run_education_stage(df_osm, tmp_path)
    output = capsys.readouterr().out

    assert _real_rows(result) == [("kindergarten", 800.0), ("school", 5000.0)]
    assert report["enabled"] is True
    kindergarten = report["by_education_type"]["kindergarten"]
    assert kindergarten["dropped_site_polygons"] == 1
    assert kindergarten["weight_before"] == pytest.approx(20800.0)
    assert kindergarten["dropped_weight"] == pytest.approx(20000.0)
    assert kindergarten["dropped_weight_share"] == pytest.approx(20000.0 / 20800.0)
    assert report["by_education_type"]["school"]["dropped_site_polygons"] == 0
    assert report["by_education_type"]["school"]["dropped_weight_share"] == 0.0
    assert report["by_education_type"]["university"]["weight_before"] == 0.0
    assert report["total"]["dropped_site_polygons"] == 1
    assert report["total"]["dropped_weight_share"] == pytest.approx(20000.0 / 25800.0)
    assert "dropped 1 site polygons" in output
    assert "WARNING" not in output


def test_switch_off_keeps_every_row_without_counter_moves_or_warnings(monkeypatch, tmp_path, capsys):
    df_osm = _run_osm_stage(monkeypatch, tmp_path, [(SITE, None, "kindergarten"), (OWN_BUILDING, "kindergarten", None)])
    capsys.readouterr()

    off_result, off_report = _run_education_stage(df_osm, tmp_path / "off", enabled=False)
    off_output = capsys.readouterr().out
    # reference: the pre-change stage, i.e. the same input with nothing flagged
    unflagged = df_osm.assign(**{FLAG: False})
    reference, _ = _run_education_stage(unflagged, tmp_path / "reference", enabled=True)
    capsys.readouterr()

    assert _real_rows(off_result) == [("kindergarten", 800.0), ("kindergarten", 20000.0)]
    assert off_result.reset_index(drop=True).equals(reference.reset_index(drop=True))
    assert off_report["enabled"] is False
    assert off_report["total"]["dropped_site_polygons"] == 0
    assert off_report["total"]["dropped_weight"] == 0.0
    assert off_report["total"]["kept_sites_own_building_typed_otherwise"] == 0
    assert all(entry["dropped_site_polygons"] == 0 for entry in off_report["by_education_type"].values())
    assert "WARNING" not in off_output
    assert "dropped" not in off_output


# --------------------------------------------------------------------------- #
# Data-gated: the motivating example on the real OSM chunk
# --------------------------------------------------------------------------- #

KILINDUM_CHUNK = "031580037037"  # WB Linden, Braunschweig
KILINDUM_WAY_ID = 98478464       # amenity=kindergarten, no building tag
_CHUNK_DIR = os.environ.get("EQASIM_OSM_CHUNK_DIR", "")
_CHUNK_FILE = Path(_CHUNK_DIR) / ("%s.osm.pbf" % KILINDUM_CHUNK) if _CHUNK_DIR else None


@pytest.mark.skipif(_CHUNK_FILE is None or not _CHUNK_FILE.exists(),
                    reason="local-only OSM chunk absent: set EQASIM_OSM_CHUNK_DIR to the "
                           "eqasim_common.data.osm.chunked cache folder holding %s.osm.pbf" % KILINDUM_CHUNK)
def test_kilindum_grounds_are_dropped_and_its_two_buildings_stay():
    import pyrosm
    from eqasim_common.data.osm import education_sites
    from eqasim_common.data.osm.locations import OSM_FILTERS

    education_filter = next(item["filter"] for item in OSM_FILTERS if item["location_type"] == "education")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        features = pyrosm.OSM(str(_CHUNK_FILE)).get_buildings(education_filter)
    features = features.to_crs(CRS)
    flags = education_sites.flag_education_sites_with_buildings(features)

    grounds = features["id"] == KILINDUM_WAY_ID
    assert grounds.sum() == 1 and bool(flags[grounds].iloc[0])
    own = (features["building"] == "kindergarten") & features.geometry.representative_point().within(
        features.loc[grounds, "geometry"].iloc[0])
    assert own.sum() == 2
    assert not flags[own].any()  # the two buildings stay
