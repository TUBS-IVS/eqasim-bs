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
        {"household_id": [7, 9, 8], "commune_id": ["A", "B", "A"],
         "home_location_id": [31, 32, 33]}, geometry=points([a, b - 100, a - 100]))
    persons = pd.DataFrame({
        "household_id": [7, 7, 9, 8, 8, 8],
        "ZENSUS100m": [cell(a)] * 2 + [cell(b - 100)] + [cell(a - 100)] * 3,
        "building_type_3class": ["ein_zweifamilienhaus"] * 6,
    })
    buildings = gpd.GeoDataFrame(
        {"building_id": [40, 41], "commune_id": ["A", "A"], "height_m": [6., 6.]},
        geometry=points([b, b]))
    buildings["footprint"] = buildings.geometry.buffer(5)
    grid = pd.DataFrame({
        "pop": [0., 1., 0., 30.], "ars": ["A", "A", "B", "A"], "hh": [1., 1., 1., 0.],
    }, index=[cell(a), cell(a - 100), cell(b - 100), cell(b)])
    return homes, persons, buildings, grid


def repair(homes, persons, buildings, grid):
    return home_residuals.relocate(homes, persons, buildings, grid, threshold=20,
                                   type_map=home_cell._BTYPE_MAP)


def test_moves_one_whole_household_from_surplus_without_crossing_municipalities(caplog):
    homes, persons, buildings, grid = fixture_frames()
    with caplog.at_level(logging.INFO):
        out = repair(homes, persons, buildings, grid)
    # The nearer single lives in B. Moving all three members of 8 would
    # undershoot its cell target. The two residents of 7 fit both budgets.
    assert out.home_location_id.tolist() == [40, 32, 33]
    assert out.geometry.iloc[0].equals(buildings.geometry.iloc[0])
    pd.testing.assert_frame_equal(out.drop(columns=["geometry", "home_location_id"]),
                                  homes.drop(columns=["geometry", "home_location_id"]))
    assert homes.home_location_id.tolist() == [31, 32, 33]
    assert "2 persons" in caplog.text


@pytest.mark.parametrize("reason", ["parent", "small_moved", "other_commune", "placeholder",
                                    "occupied", "type", "positive_hh"])
def test_protected_cells_and_buildings_are_untouched(reason):
    homes, persons, buildings, grid = fixture_frames()
    if reason == "parent":
        grid.loc[cell(4365700), "pop"] = 4.  # The source square has only one surplus resident.
    elif reason == "small_moved":
        grid.loc[cell(4366100), "pop"] = 10.  # This square already has households.
    elif reason == "other_commune":
        buildings["commune_id"] = "B"
    elif reason == "placeholder":
        buildings["footprint"] = buildings.geometry
    elif reason == "occupied":
        homes["home_location_id"] = [40, 41, 33]
    elif reason == "type":
        buildings["height_m"] = 15.
    else:
        grid.loc[cell(4366100), "hh"] = 1.
    pd.testing.assert_frame_equal(repair(homes, persons, buildings, grid), homes)


def test_small_isolated_square_accepts_only_one_household_per_empty_building():
    homes, persons, buildings, grid = fixture_frames()
    grid.loc[cell(4366100), "pop"] = 9.
    grid.loc[cell(4365700), "pop"] = 0.
    out = repair(homes.drop(index=1), persons[persons.household_id != 9],
                 buildings.iloc[:1], grid)
    assert out.home_location_id.tolist() == [40, 33]


def test_within_square_uses_the_remaining_deficit_only_once():
    homes, persons, buildings, grid = fixture_frames()
    # Keep both ends inside one square, where no net surplus is needed.
    points_in_square = points([4365600, 4365600])
    buildings.geometry = points_in_square
    buildings["footprint"] = points_in_square.buffer(5)
    grid.rename(index={cell(4366100): cell(4365600)}, inplace=True)
    grid.loc[cell(4365600), "pop"] = 3.
    grid.loc[cell(4365700), "pop"] = 0.
    out = home_residuals.relocate(homes, persons, buildings, grid, threshold=3.,
                                  type_map=home_cell._BTYPE_MAP)
    assert out.home_location_id.tolist() == [31, 32, 40]


def test_stage_switch_preserves_original_addresses_when_off(tmp_path, monkeypatch):
    from types import SimpleNamespace

    homes, persons, buildings, grid = fixture_frames()
    persons["household_size"] = persons.groupby("household_id").household_id.transform("size")
    persons["commune_id"] = persons.household_id.map(homes.set_index("household_id").commune_id)
    path = tmp_path / "cells.parquet"
    cfg = {home_cell.KEY_HOME_MATCHING: "typed", home_cell.KEY_HOME_BATCH_COORDINATES: True,
           home_cell.KEY_HOME_RESIDUALS: False, home_cell.KEY_MOVE_PERSONS: True,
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
    grid.rename_axis("GITTER_ID_100m").reset_index().rename(columns={
        "pop": "POP_TOTAL_100m_adj", "ars": "RegionalSchlüssel_ARS",
        "hh": "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj",
    }).to_parquet(path, index=False)
    cfg[home_cell.KEY_HOME_RESIDUALS] = True
    # Include the second municipality in the building inventory.
    buildings.loc[1, "commune_id"] = "B"
    assert home_cell.execute(context).home_location_id.tolist() == [40, 32, 33]
