"""Whole-household corrections of residual census cells at full sampling."""
import logging

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.synthesis.locations import home_cell, home_residuals


def cell(x):
    return f"CRS3035RES100mN3233900E{x}"


def points(xs):
    return gpd.GeoSeries([Point(x + 50, 3233950) for x in xs], crs=3035).to_crs(25832)


def fixture_frames():
    a, b = 4365800, 4366100
    homes = gpd.GeoDataFrame(
        {"household_id": [7, 9, 8, 10], "commune_id": ["A", "B", "A", "A"],
         "home_location_id": [31, 32, 31, 31]}, geometry=points([a, b - 100, a, a]))
    persons = pd.DataFrame({
        "household_id": [7, 7, 9, 8, 8, 10, 10],
        "ZENSUS100m": [cell(a)] * 2 + [cell(b - 100)] + [cell(a)] * 4,
        "building_type_3class": ["ein_zweifamilienhaus"] * 7,
    })
    buildings = gpd.GeoDataFrame(
        {"building_id": [31, 40], "commune_id": ["A", "A"], "height_m": [3., 12.],
         "area_m2": [100., 100.], "OI": ["source", "dest"]}, geometry=points([a, b]))
    buildings["footprint"] = buildings.geometry.buffer(5)
    grid = pd.DataFrame({
        "pop": [2., 1., 30.], "ars": ["A", "B", "A"], "hh": [1., 1., 0.],
        "dwellings": [1., 1., 0.],
    }, index=[cell(a), cell(b - 100), cell(b)])
    return homes, persons, buildings, grid


def layers(buildings):
    alkis = gpd.GeoDataFrame({"OI": ["source", "dest"], "activity": ["residential"] * 2},
                             geometry=buildings.footprint)
    classified = gpd.GeoDataFrame(
        {"source_building_id": ["dest"], "commune_id": ["A"], "floor_area_m2": [400.],
         "bosserhof_class_clean": ["services"], "label_en": ["Buildings for public purposes"]},
        geometry=buildings.footprint.iloc[1:].reset_index(drop=True))
    zones = gpd.GeoDataFrame({"commune_id": ["A", "B"]},
                             geometry=points([4365800, 4366000]).buffer(1000))
    return {"braunschweig.data.alkis": alkis,
            "braunschweig.data.building_potentials": classified,
            "eqasim_common.data.spatial.iris": zones}


def repair(homes, persons, buildings, grid, extra=None, threshold=20):
    extra = extra or layers(buildings)
    return home_residuals.relocate(
        homes, persons, buildings, grid, threshold=threshold, random_seed=1234,
        alkis=extra["braunschweig.data.alkis"],
        classified=extra["braunschweig.data.building_potentials"],
        zones=extra["eqasim_common.data.spatial.iris"])


def test_multiple_whole_households_share_a_building_without_emptying_source(caplog):
    homes, persons, buildings, grid = fixture_frames()
    with caplog.at_level(logging.INFO):
        out = repair(homes, persons, buildings, grid)
    assert out.home_location_id.tolist() == [40, 32, 40, 31]
    assert all(buildings.footprint.iloc[1].covers(pt) for pt in out.geometry.iloc[[0, 2]])
    assert homes.home_location_id.tolist() == [31, 32, 31, 31]
    assert "4 persons" in caplog.text
    pd.testing.assert_frame_equal(out, repair(homes.iloc[::-1], persons, buildings, grid).loc[homes.index])


@pytest.mark.parametrize("reason", ["parent", "small_moved", "other_commune", "positive_hh"])
def test_protected_cells_are_untouched(reason):
    homes, persons, buildings, grid = fixture_frames()
    if reason == "parent":
        grid.loc[cell(4365700)] = [3.01, "A", 1., 1.]  # +0.99 to -1.01 would be worse.
    elif reason == "small_moved":
        grid.loc[cell(4366100), "pop"] = 10.  # This square already has households.
    elif reason == "other_commune":
        grid.loc[cell(4366100), "ars"] = "B"
    else:
        grid.loc[cell(4366100), "hh"] = 1.
    pd.testing.assert_frame_equal(repair(homes, persons, buildings, grid), homes)


@pytest.mark.parametrize("neighbour_pop, moved", [(1.0, 1), (0.99, 0)])
def test_receiving_square_cannot_exceed_its_initial_error(neighbour_pop, moved):
    homes, persons, buildings, grid = fixture_frames()
    persons = pd.concat([persons] + [persons.loc[persons.household_id.eq(9)]] * 3,
                        ignore_index=True)
    # The target cell needs four people, but a neighbouring cell already
    # contains four. Moving two changes a square deficit of 1 to a surplus of 1.
    grid.loc[cell(4366100), "pop"] = 4.
    grid.loc[cell(4366000), "pop"] = neighbour_pop
    out = repair(homes, persons, buildings, grid, threshold=4.)
    assert home_residuals._point_cells(out).eq(cell(4366100)).sum() == moved


def test_local_move_rounds_budgets_and_never_empties_a_source():
    homes, persons, buildings, grid = fixture_frames()
    grid.rename(index={cell(4366100): cell(4365600)}, inplace=True)
    grid.loc[cell(4365600), "pop"] = 3.8
    grid.loc[cell(4365800), "pop"] = 2.2
    out = repair(homes, persons, buildings, grid, threshold=3.)
    assert home_residuals._point_cells(out).tolist() == [
        cell(4365600), cell(4366000), cell(4365600), cell(4365800)]
    grid.loc[cell(4365800), "pop"] = 0.
    grid.loc[cell(4365600), "pop"] = 8.
    assert repair(homes, persons, buildings, grid, threshold=3.).home_location_id.isna().sum() == 2


@pytest.mark.parametrize("constraint", ["height", "occupied", "dwellings"])
def test_capacity_limits_address_precision_only(constraint):
    homes, persons, buildings, grid = fixture_frames()
    if constraint == "height":
        buildings.loc[1, "height_m"] = float("nan")
    elif constraint == "occupied":
        # The footprint already has residents whose point fell in a neighbouring cell.
        buildings.loc[1, "height_m"] = 6.
        homes.loc[3, "home_location_id"] = 40
    else:
        grid.loc[cell(4366100), "dwellings"] = 1.
    out = repair(homes, persons, buildings, grid)
    assert out.loc[0, "home_location_id"] == 40
    assert pd.isna(out.loc[2, "home_location_id"])
    assert home_residuals._point_cells(out).eq(cell(4366100)).sum() == 2


def test_classified_nursing_home_uses_polygon_without_reusing_an_unrelated_id(caplog):
    homes, persons, buildings, grid = fixture_frames()
    extra = layers(buildings)
    extra["braunschweig.data.alkis"].loc[1, "activity"] = "work"
    classified = extra["braunschweig.data.building_potentials"]
    classified["source_building_id"] = "way/123"
    classified.geometry = classified.geometry.translate(xoff=23)
    plain = repair(homes, persons, buildings, grid, extra)
    assert not classified.geometry.iloc[0].covers(plain.geometry.iloc[0])
    classified["bosserhof_class_clean"] = "nursing homes"
    with caplog.at_level(logging.INFO):
        out = repair(homes, persons, buildings, grid, extra)
    assert all(classified.geometry.iloc[0].covers(pt) for pt in out.geometry.iloc[[0, 2]])
    assert out.home_location_id.isna().sum() == 2
    assert "care 4" in caplog.text


def test_overlapping_sources_do_not_double_capacity():
    homes, persons, buildings, grid = fixture_frames()
    buildings.loc[1, "height_m"] = 3.
    extra = layers(buildings)
    classified = extra["braunschweig.data.building_potentials"]
    classified["source_building_id"] = "way/123"
    classified["bosserhof_class_clean"] = "nursing homes"
    buildings["footprint"] = buildings.footprint.translate(xoff=20)
    classified.geometry = buildings.footprint.iloc[1:].reset_index(drop=True)
    out = repair(homes, persons, buildings, grid, extra)
    assert sum(buildings.footprint.iloc[1].covers(pt) for pt in out.geometry) == 1


def test_cell_only_points_are_reproducible_distinct_and_inside_municipality():
    homes, persons, buildings, grid = fixture_frames()
    extra = layers(buildings)
    extra["braunschweig.data.alkis"].loc[1, "activity"] = "ancillary"
    garage = buildings.geometry.iloc[1].buffer(40)
    extra["braunschweig.data.alkis"].loc[1, "geometry"] = garage
    zones = extra["eqasim_common.data.spatial.iris"]
    zones.loc[0, "geometry"] = homes.geometry.iloc[0].buffer(275)
    out = repair(homes, persons, buildings, grid, extra)
    moved = out.loc[[0, 2]]
    assert moved.home_location_id.isna().all()
    assert moved.geometry.nunique() == 2
    assert moved.geometry.disjoint(garage).all()
    assert moved.geometry.within(zones.geometry.iloc[0]).all()
    assert home_residuals._point_cells(moved).eq(cell(4366100)).all()
    assert out.geometry.to_wkb().equals(repair(homes, persons, buildings, grid, extra).geometry.to_wkb())


def test_same_municipality_code_does_not_override_physical_boundary():
    homes, persons, buildings, grid = fixture_frames()
    extra = layers(buildings)
    extra["eqasim_common.data.spatial.iris"].loc[0, "geometry"] = buildings.geometry.iloc[1].buffer(80)
    pd.testing.assert_frame_equal(repair(homes, persons, buildings, grid, extra), homes)


def test_stage_switch_preserves_original_addresses_when_off(tmp_path, monkeypatch):
    from types import SimpleNamespace

    homes, persons, buildings, grid = fixture_frames()
    persons["household_size"] = persons.groupby("household_id").household_id.transform("size")
    persons["commune_id"] = persons.household_id.map(homes.set_index("household_id").commune_id)
    path = tmp_path / "cells.parquet"
    cfg = {home_cell.KEY_HOME_MATCHING: "typed", home_cell.KEY_HOME_BATCH_COORDINATES: True,
           home_cell.KEY_HOME_RESIDUALS: False, home_cell.KEY_MOVE_PERSONS: True,
           home_cell.KEY_RECOVER_MFH: False,
           home_cell.KEY_RESIDUAL_THRESHOLD: 20., home_cell.KEY_CELLS_100M: path,
           "sampling_rate": 1.0, "random_seed": 1234}
    stages = {"synthesis.population.sampled": persons, "braunschweig.data.buildings": buildings}
    context = SimpleNamespace(config=cfg.__getitem__, stage=stages.__getitem__)
    monkeypatch.setattr(home_cell, "load_home_signal_cells", lambda *_: None)
    monkeypatch.setattr(home_cell, "assign_homes_typed", lambda *a, **k: (homes, None))
    # OFF must not even open the residual grid.
    off = home_cell.execute(context)
    pd.testing.assert_frame_equal(off, homes)
    assert off.geometry.to_wkb().tolist() == homes.geometry.to_wkb().tolist()
    # The source cell can give four residents. The square starts two above
    # target. The first household reaches the target, the second leaves it
    # two below. The absolute error of the original square is preserved.
    grid.loc[cell(4365700)] = [2., "A", 1., 1.]
    grid.rename_axis("GITTER_ID_100m").reset_index().rename(columns={
        "dwellings": "Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter",
        "pop": "POP_TOTAL_100m_adj", "ars": "RegionalSchlüssel_ARS",
        "hh": "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj",
    }).to_parquet(path, index=False)
    cfg[home_cell.KEY_HOME_RESIDUALS] = True
    stages.update(layers(buildings))
    cfg["braunschweig.home_residuals_allow_1km_overshoot"] = False
    strict = home_cell.execute(context)
    expected = homes.copy()
    expected["home_location_id"] = expected.home_location_id.astype(object)
    expected.loc[0, "home_location_id"] = 40
    expected.at[0, "geometry"] = buildings.footprint.iloc[1].representative_point()
    pd.testing.assert_frame_equal(strict, expected)
    assert strict.geometry.to_wkb().equals(expected.geometry.to_wkb())
    cfg["braunschweig.home_residuals_allow_1km_overshoot"] = True
    assert home_cell.execute(context).home_location_id.tolist() == [40, 32, 40, 31]
