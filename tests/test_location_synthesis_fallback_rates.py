"""Fallback-rate reporting of the OSM location stages (CLAUDE.md "Fallback transparency").

Both tests run the stage's ``execute`` on a tiny synthetic input: the primary path must keep
producing the same rows, and the fallback must be counted and reported (warning above the
module's ``FALLBACK_WARN_RATE``).
"""
import importlib
import sys
import types
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely.geometry as geo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CRS = "EPSG:25832"


class _Context:
    def __init__(self, stages, config=None, path="unused"):
        self._stages = stages
        self._config = config or {}
        self._path = path

    def stage(self, name):
        return self._stages[name]

    def config(self, name, *args, **kwargs):
        return self._config[name]

    def path(self, name=None):
        return self._path

    def progress(self, iterable, total=None):
        return iterable


def _square(x0):
    return geo.box(x0, 0.0, x0 + 100.0, 100.0)


def test_osm_locations_count_dropped_municipality_chunks_and_default_floors(monkeypatch, capsys, tmp_path):
    class _FakeOSM:
        def __init__(self, path):
            self.chunk = Path(path).name.split(".")[0]

        def get_buildings(self, osm_filter):
            if self.chunk == "B":
                raise KeyError("building")  # pyrosm finds no matching feature in this chunk
            if self.chunk == "C":
                return None  # no exception, but nothing found
            if self.chunk == "D":
                return gpd.GeoDataFrame({"building": []}, geometry=[], crs=CRS)  # empty result
            return gpd.GeoDataFrame({"building": ["school"]}, geometry=[_square(10.0)], crs=CRS)

        def get_data_by_custom_criteria(self, custom_filter, **kwargs):
            return None  # the retry without relations and the node read find nothing (ADR-0229)

    monkeypatch.setitem(sys.modules, "pyrosm", types.SimpleNamespace(OSM=_FakeOSM))
    # monkeypatch restores sys.modules, so the fake-pyrosm module import does not leak
    # setitem first so undo also removes the module imported below when it was absent before
    monkeypatch.setitem(sys.modules, "eqasim_common.data.osm.locations", None)
    monkeypatch.delitem(sys.modules, "eqasim_common.data.osm.locations")
    module = importlib.import_module("eqasim_common.data.osm.locations")

    zones = gpd.GeoDataFrame(
        {"commune_id": ["A", "B", "C", "D"], "iris_id": ["A0", "B0", "C0", "D0"]},
        geometry=[_square(0.0), _square(1000.0), _square(2000.0), _square(3000.0)], crs=CRS)
    context = _Context({"data.spatial.iris": zones, "eqasim_common.data.osm.chunked": ["A", "B", "C", "D"],
                        "data.spatial.municipalities": zones},
                       config={"education_osm_read_all_sites": True, "kita_service_areas": True,
                               "education_node_duplicate_distance_meters": 50.0}, path=str(tmp_path))

    result = module.execute(context)
    output = capsys.readouterr().out

    n_filters = len(module.OSM_FILTERS)
    assert len(result) == n_filters  # primary path: one POI of municipality A per location type
    assert set(result["commune_id"]) == {"A"}
    assert set(result["floors"]) == {module.DEFAULT_FLOORS}
    assert "chunks with POIs %d/%d" % (n_filters, 4 * n_filters) in output
    # every POI lacks building:levels -> the floors default is the reported fallback
    assert "WARNING: 100.0% of POIs use the default floors" in output
    assert "chunks dropped" not in output  # no-POI chunks are not-applicable, never warned


def test_education_reports_centroid_fallback_rate(capsys, tmp_path):
    from eqasim_common.locations import education

    municipalities = gpd.GeoDataFrame(
        {"commune_id": ["A", "B"]}, geometry=[_square(0.0), _square(1000.0)], crs=CRS)
    osm = gpd.GeoDataFrame({
        "commune_id": ["A"], "iris_id": ["A0"], "location_type": ["education"], "area": [500.0], "floors": [2],
        "building": ["school"], "amenity": [None], "education_site_with_buildings": [False],
        "education_site_own_building_typed_otherwise": [False]},
        geometry=[geo.Point(50.0, 50.0)], crs=CRS)
    context = _Context({"eqasim_common.data.osm.locations": osm, "data.spatial.municipalities": municipalities},
                       config={"education_sites_counted_once": True, "education_osm_read_all_sites": True},
                       path=str(tmp_path))

    result = education.execute(context)
    output = capsys.readouterr().out

    assert result["fake"].tolist() == [False, True]  # municipality A real POI, B centroid fallback
    assert "(primary) 1/2" in output
    assert "WARNING" in output  # 50% centroid fallback > FALLBACK_WARN_RATE
