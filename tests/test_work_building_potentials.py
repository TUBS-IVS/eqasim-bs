"""Tests for the REPLACE-based work-candidate builder in braunschweig.locations.work.

Covers:
- ON path: work candidates come ENTIRELY from gpkg buildings with potential_work > 0
  (no area*floors fallback, no ALKIS join).
- OFF path: legacy ALKIS area*floors candidate set (not tested here at unit level
  because it requires the synpp context; the OFF byte-identity is covered by the
  configure/execute integration).
"""
import geopandas as gpd
from shapely.geometry import Polygon
from braunschweig.locations.work import build_work_candidates_from_potentials


def _buildings():
    a = Polygon([(0, 0), (0, 2), (2, 2), (2, 0)])        # centroid (1, 1)
    b = Polygon([(10, 10), (10, 12), (12, 12), (12, 10)])
    return gpd.GeoDataFrame(
        {"building_id": [0, 1, 2],
         "potential_work": [42.0, 0.0, 7.0],             # building 1 has no work -> dropped
         "commune_id": ["03101000", "03101000", "03102000"]},
        geometry=[a, b, a], crs="EPSG:25832",
    )


def test_build_work_candidates_keeps_only_positive_potential():
    out = build_work_candidates_from_potentials(_buildings())
    assert len(out) == 2                                   # building 1 (0 potential) dropped
    assert set(out["employees"]) == {42.0, 7.0}
    assert (out["fake"] == False).all()
    assert out.geometry.geom_type.eq("Point").all()        # centroid points
    assert out["iris_id"].tolist() == out["commune_id"].tolist()


def test_build_work_candidates_employees_equals_potential_work():
    """employees column must be exactly the potential_work value, not area*floors."""
    out = build_work_candidates_from_potentials(_buildings())
    by_commune = out.groupby("commune_id")["employees"].sum()
    assert by_commune["03101000"] == 42.0
    assert by_commune["03102000"] == 7.0


def test_build_work_candidates_geometry_is_centroid():
    """Each row's geometry must be the centroid Point of the input footprint polygon."""
    a = Polygon([(0, 0), (0, 4), (4, 4), (4, 0)])         # centroid (2, 2)
    gdf = gpd.GeoDataFrame(
        {"building_id": [0], "potential_work": [10.0], "commune_id": ["03101000"]},
        geometry=[a], crs="EPSG:25832",
    )
    out = build_work_candidates_from_potentials(gdf)
    assert len(out) == 1
    pt = out.geometry.iloc[0]
    assert abs(pt.x - 2.0) < 1e-9
    assert abs(pt.y - 2.0) < 1e-9


def test_build_work_candidates_zero_potential_dropped():
    """Buildings with potential_work == 0 must be excluded."""
    a = Polygon([(0, 0), (0, 2), (2, 2), (2, 0)])
    gdf = gpd.GeoDataFrame(
        {"building_id": [0, 1], "potential_work": [0.0, 0.0], "commune_id": ["03101000", "03101000"]},
        geometry=[a, a], crs="EPSG:25832",
    )
    out = build_work_candidates_from_potentials(gdf)
    assert len(out) == 0


def test_build_work_candidates_output_schema():
    """Output GeoDataFrame must carry exactly: employees, fake, commune_id, iris_id, geometry."""
    out = build_work_candidates_from_potentials(_buildings())
    required = {"employees", "fake", "commune_id", "iris_id"}
    assert required.issubset(set(out.columns))
    assert out.crs is not None



def _execute(work_building_potentials: bool):
    """Run ``work.execute`` on a small synthetic region; the context stub takes the key alone, like synpp's."""
    import pandas as pd
    from types import SimpleNamespace
    from shapely.geometry import Point
    from braunschweig.locations import work

    zones = gpd.GeoDataFrame({"commune_id": ["03101000", "03102000", "03103000"]},
                             geometry=[Point(0, 0).buffer(3), Point(8, 8).buffer(3), Point(20, 20).buffer(3)],
                             crs="EPSG:25832")
    external = gpd.GeoDataFrame({"employees": [5], "commune_id": ["EXT03241001"], "iris_id": ["EXT032410010000"]},
                                geometry=[Point(100, 100)], crs="EPSG:25832")
    buildings = gpd.GeoDataFrame(
        {"building_id": [10, 11, 12], "potential_work": [42.0, 0.0, 7.0],
         "commune_id": ["03101000", "03101000", "03102000"]},
        geometry=[Point(1, 1).buffer(1), Point(5, 5).buffer(1), Point(9, 9).buffer(1)], crs="EPSG:25832")
    # the legacy ALKIS frame: area * floors is the weight; the home row is no work candidate
    locations = gpd.GeoDataFrame(
        {"location_type": ["work", "home", "work"], "area": [10.0, 99.0, 3.0], "floors": [2.0, 1.0, 2.5],
         "commune_id": ["03101000", "03101000", "03102000"], "iris_id": ["031010000001", "x", "031020000002"]},
        geometry=[Point(1, 1), Point(5, 5), Point(9, 9)], crs="EPSG:25832")
    stages = {"braunschweig.data.building_potentials": buildings, "data.spatial.municipalities": zones,
              "braunschweig.data.external_workplaces": external, "braunschweig.data.locations": locations}
    config = {"work_building_potentials": work_building_potentials, "taz_work_location_choice": False}
    return work.execute(SimpleNamespace(config=lambda key: config[key], stage=lambda name: stages[name]))


def _assert_unchanged_columns(out, employees, iris_id, points):
    """Every column except building_id, and the row order, are what the code produced before the id was added."""
    assert out.drop(columns="building_id").columns.tolist() == [
        "employees", "fake", "commune_id", "iris_id", "geometry", "location_id"]
    assert out["employees"].tolist() == employees and out["employees"].dtype == float
    assert out["fake"].tolist() == [False, False, True, False] and out["fake"].dtype == bool
    assert out["commune_id"].tolist() == ["03101000", "03102000", "03103000", "EXT03241001"]
    assert out["iris_id"].astype(str).tolist() == iris_id
    assert out["location_id"].tolist() == ["work_0", "work_1", "work_2", "work_3"]
    assert out.geometry.geom_equals_exact(gpd.GeoSeries(points, index=out.index, crs=out.crs), tolerance=1e-6).all()
    assert out.crs.to_epsg() == 25832


def test_the_candidates_keep_the_building_id_and_nothing_else_changes():
    """ON path: ``execute`` carries the stage building id through the concatenation (missing for a synthetic
    centroid and an external workplace, as a nullable integer); every other column and the row order are what they
    were. Building 11 has no work weight and is no candidate; commune 03103000 has none and gets a synthetic centroid."""
    import pandas as pd
    from shapely.geometry import Point

    out = _execute(True)
    assert out["building_id"].dtype == "Int64"
    assert out["building_id"].tolist() == [10, 12, pd.NA, pd.NA]
    _assert_unchanged_columns(out, [42.0, 7.0, 1.0, 5.0],
                              ["03101000", "03102000", "031030000000", "EXT032410010000"],
                              [Point(1, 1), Point(9, 9), Point(20, 20), Point(100, 100)])


def test_with_the_building_potentials_switched_off_nothing_changes_and_no_candidate_has_a_building():
    """OFF path (legacy area * floors): the output without building_id is the legacy output, and building_id is
    all missing with the nullable integer dtype (the places stage refuses such candidates)."""
    from shapely.geometry import Point

    out = _execute(False)
    assert out["building_id"].dtype == "Int64"
    assert out["building_id"].isna().all() and len(out) == 4
    _assert_unchanged_columns(out, [20.0, 7.5, 1.0, 5.0],
                              ["031010000001", "031020000002", "031030000000", "EXT032410010000"],
                              [Point(1, 1), Point(9, 9), Point(20, 20), Point(100, 100)])
