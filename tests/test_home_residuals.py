"""Whole-household corrections of residual census cells at full sampling."""
import json
import logging
from types import SimpleNamespace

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


def repair(homes, persons, buildings, grid, extra=None, threshold=20, **options):
    extra = extra or layers(buildings)
    return home_residuals.relocate(
        homes, persons, buildings, grid, threshold=threshold, random_seed=1234,
        alkis=extra["braunschweig.data.alkis"],
        classified=extra["braunschweig.data.building_potentials"],
        zones=extra["eqasim_common.data.spatial.iris"], **options)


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
    caplog.clear()
    with caplog.at_level(logging.INFO):
        out = repair(homes, persons, buildings, grid, extra)
    assert all(classified.geometry.iloc[0].covers(pt) for pt in out.geometry.iloc[[0, 2]])
    assert out.home_location_id.isna().sum() == 2
    assert "care 4" in caplog.text
    # A supplementary polygon has no home ID by design (ADR-0278): reported, not warned about.
    [site] = [r for r in caplog.records if "persons by site" in r.message]
    assert site.levelno == logging.INFO and "4 on classified footprints without home ID" in site.message


def test_site_without_local_density_warns(monkeypatch, caplog):
    """A site whose municipality has no density estimate takes nobody: that fallback stays a warning."""
    homes, persons, buildings, grid = fixture_frames()
    housing = home_residuals._housing

    def without_density(*args, **kwargs):
        return housing(*args, **kwargs).assign(capacity=float("nan"))

    monkeypatch.setattr(home_residuals, "_housing", without_density)
    with caplog.at_level(logging.INFO):
        out = repair(homes, persons, buildings, grid)
    [site] = [r for r in caplog.records if "persons by site" in r.message]
    assert site.levelno == logging.WARNING and "housing 0, care 0, cell only 4" in site.message
    assert " 0 without local density" not in site.message
    assert out.home_location_id.isna().sum() == 2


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


def stage_context(tmp_path, monkeypatch, homes, persons, buildings, **config):
    """The home stage on given first assignments; ``config`` overrides the full-sampling defaults."""
    persons["household_size"] = persons.groupby("household_id").household_id.transform("size")
    persons["commune_id"] = persons.household_id.map(homes.set_index("household_id").commune_id)
    cfg = {home_cell.KEY_HOME_MATCHING: "typed", home_cell.KEY_HOME_BATCH_COORDINATES: True,
           home_cell.KEY_HOME_RESIDUALS: True, home_cell.KEY_MOVE_PERSONS: True,
           home_cell.KEY_RECOVER_MFH: False, home_cell.KEY_ALLOW_1KM_OVERSHOOT: True,
           home_cell.KEY_BUILDING_TYPE_CONTROL: "own_dwelling",
           home_cell.KEY_PRIVATE_HOUSEHOLDS_ONLY: False,
           home_cell.KEY_LONG_MOVE_M: 100., home_cell.KEY_CELL_ONLY_WARN_SHARE: 0.1,
           home_cell.KEY_RESIDUAL_THRESHOLD: 20., home_cell.KEY_CELLS_100M: tmp_path / "cells.parquet",
           "sampling_rate": 1.0, "random_seed": 1234, **config}
    stages = {"synthesis.population.sampled": persons, "data.census.filtered": persons,
              "braunschweig.data.buildings": buildings}
    first = home_cell.TypedHomeReport(4, 1., 1., 0, 0, 0, 0, 0.)
    monkeypatch.setattr(home_cell, "load_home_signal_cells", lambda *_: None)
    monkeypatch.setattr(home_cell, "assign_homes_typed", lambda *a, **k: (homes, first))
    monkeypatch.setattr(home_cell, "assign_homes_to_cell_buildings", lambda *a, **k: (homes, None))
    return SimpleNamespace(config=cfg.__getitem__, stage=stages.__getitem__, path=lambda: tmp_path), cfg, stages


@pytest.mark.parametrize("config, keys", [
    ({home_cell.KEY_HOME_RESIDUALS: False}, [home_cell.KEY_HOME_RESIDUALS]),
    ({home_cell.KEY_MOVE_PERSONS: False}, [home_cell.KEY_MOVE_PERSONS]),
    ({"sampling_rate": .5}, ["sampling_rate"]),
    ({"sampling_rate": .5, home_cell.KEY_MOVE_PERSONS: False}, ["sampling_rate", home_cell.KEY_MOVE_PERSONS]),
    ({home_cell.KEY_HOME_MATCHING: "legacy"}, [home_cell.KEY_HOME_MATCHING])])
def test_every_reason_to_skip_the_correction_is_logged_and_stored(tmp_path, monkeypatch, caplog, config, keys):
    """MFH recovery is off here: the report file must not depend on it."""
    homes, persons, buildings, _ = fixture_frames()
    context, _, _ = stage_context(tmp_path, monkeypatch, homes, persons, buildings, **config)
    with caplog.at_level(logging.INFO):
        pd.testing.assert_frame_equal(home_cell.execute(context), homes)
    logged = [r.message for r in caplog.records if "[home_residuals]" in r.message]
    assert len(logged) == len(keys) and all(key in line for key, line in zip(keys, logged))
    if home_cell.KEY_HOME_MATCHING not in config:  # The legacy draw has no typed report.
        report = json.loads((tmp_path / "home_cell_report.json").read_text(encoding="utf-8"))
        skipped = report["residuals"]["skipped"]
        assert len(skipped) == len(keys) and all(key in reason for key, reason in zip(keys, skipped))
        assert report["n_households"] == 4


def test_stage_switch_preserves_original_addresses_when_off(tmp_path, monkeypatch):
    homes, persons, buildings, grid = fixture_frames()
    context, cfg, stages = stage_context(
        tmp_path, monkeypatch, homes, persons, buildings, **{home_cell.KEY_HOME_RESIDUALS: False})
    path = cfg[home_cell.KEY_CELLS_100M]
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

    metrics = json.loads((tmp_path / "home_cell_report.json").read_text(encoding="utf-8"))["residuals"]
    assert metrics["long_moves"] == 2 and metrics["long_move_m"] == 100.
    assert metrics["private_households_only"] is False


def write_grid(path, grid, **extra):
    """A grid of fixture_frames under the raw column names of the prepared cell file."""
    frame = grid.rename_axis("GITTER_ID_100m").reset_index().rename(columns={
        "dwellings": "Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter",
        "pop": "POP_TOTAL_100m_adj", "ars": "RegionalSchlüssel_ARS",
        "hh": "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj"})
    frame.assign(**extra).to_parquet(path, index=False)


def test_residual_grid_counts_private_residents_only_with_the_switch(tmp_path):
    """A cell of a care home (120 residents, 118 outside private households) must not draw households."""
    homes, persons, buildings, grid = fixture_frames()
    grid.loc[cell(4366100), "pop"] = 120.
    path = tmp_path / "cells.parquet"
    write_grid(path, grid, **{"Pers_ausserhalb_HH_100m-Gitter": [0., 0., 118.]})

    off = home_residuals.read_grid(path, ["A", "B"])
    pd.testing.assert_frame_equal(off, grid[["dwellings", "ars", "pop", "hh"]], check_names=False,
                                  check_like=True)
    on = home_residuals.read_grid(path, ["A", "B"], private_households_only=True)
    assert on.columns.tolist() == off.columns.tolist()
    assert on["pop"].tolist() == [2., 1., 2.]
    # The square of the care home already has a household (cell 4366000), so 2 residents are no target.
    assert not repair(homes, persons, buildings, off).equals(homes)
    pd.testing.assert_frame_equal(repair(homes, persons, buildings, on), homes)


@pytest.mark.parametrize("extra, message", [
    ({}, "has no column"),
    ({"Pers_ausserhalb_HH_100m-Gitter": [0., 0., 0.]}, "nobody"),
    ({"Pers_ausserhalb_HH_100m-Gitter": [0., float("nan"), 3.]}, "missing, infinite or negative"),
])
def test_residual_grid_refuses_a_file_that_cannot_give_private_residents(tmp_path, extra, message):
    *_, grid = fixture_frames()
    path = tmp_path / "cells.parquet"
    write_grid(path, grid, **extra)
    with pytest.raises(ValueError, match=message) as error:
        home_residuals.read_grid(path, ["A", "B"], private_households_only=True)
    text = str(error.value)
    assert str(path) in text and home_cell.KEY_PRIVATE_HOUSEHOLDS_ONLY in text and "Switch it off" in text


@pytest.mark.parametrize("expected, level", [(False, logging.WARNING), (True, logging.INFO)])
@pytest.mark.parametrize("case, message", [
    ("no_targets", "No residual targets found"), ("no_moves", "No eligible moves")])
def test_missing_targets_warn_only_when_targets_are_expected(caplog, case, message, expected, level):
    homes, persons, buildings, grid = fixture_frames()
    if case == "no_targets":
        grid.loc[cell(4366100), "hh"] = 1.
    else:
        grid.loc[cell(4366100), "ars"] = "B"  # A target, but the donors live in another municipality.
    options = {"few_targets_expected": True} if expected else {}
    with caplog.at_level(logging.INFO):
        pd.testing.assert_frame_equal(repair(homes, persons, buildings, grid, **options), homes)
    [record] = [r for r in caplog.records if message in r.message]
    assert record.levelno == level
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING] or not expected


def test_stage_hands_the_private_households_switch_to_the_residual_grid(tmp_path, monkeypatch, caplog):
    from braunschweig.popsim.stage import config_keys

    assert (home_cell.KEY_PRIVATE_HOUSEHOLDS_ONLY, home_cell._DEFAULT_PRIVATE_HOUSEHOLDS_ONLY) == (
        config_keys.KEY_PRIVATE_HOUSEHOLDS_ONLY, config_keys.PRIVATE_HOUSEHOLDS_ONLY_DEFAULT)
    homes, persons, buildings, grid = fixture_frames()
    grid.loc[cell(4366100), "pop"] = 120.
    context, cfg, stages = stage_context(
        tmp_path, monkeypatch, homes, persons, buildings, **{home_cell.KEY_PRIVATE_HOUSEHOLDS_ONLY: True})
    write_grid(cfg[home_cell.KEY_CELLS_100M], grid, **{"Pers_ausserhalb_HH_100m-Gitter": [0., 0., 118.]})
    stages.update(layers(buildings))
    with caplog.at_level(logging.INFO):
        pd.testing.assert_frame_equal(home_cell.execute(context), homes)
    [record] = [r for r in caplog.records if "No residual targets found" in r.message]
    assert record.levelno == logging.INFO
    report = json.loads((tmp_path / "home_cell_report.json").read_text(encoding="utf-8"))["residuals"]
    assert report["private_households_only"] is True and report["targets"] == 0
    assert report["residents_outside_private_households"] == {"residents": grid["pop"].sum(), "taken_out": 118.0, "cells": 1}


@pytest.mark.parametrize("dx,dy", [(0, 50), (100, 50), (50, 0), (50, 100)])
def test_border_points_belong_to_their_census_cell(dx, dy):
    homes, persons, buildings, grid = fixture_frames()
    grid.loc[cell(4365800), "pop"] = 6.
    grid.rename(index={cell(4366100): cell(4365600)}, inplace=True)
    point = gpd.GeoSeries([Point(4365800 + dx, 3233900 + dy)], crs=3035).to_crs(25832).iat[0]
    homes.loc[[0, 2, 3], "geometry"] = point
    preferred = homes.household_id.map(persons.drop_duplicates("household_id").set_index("household_id").ZENSUS100m)
    assert home_residuals._point_cells(homes, preferred).equals(preferred)
    pd.testing.assert_frame_equal(repair(homes, persons, buildings, grid), homes)
    homes.at[0, "geometry"] = points([4365500]).iat[0]
    assert home_residuals._point_cells(homes, preferred).iat[0] == cell(4365500)


@pytest.mark.parametrize("batch", [True, False])
@pytest.mark.parametrize("side, moved", [("west", 0), ("north", 0), ("east", 0), ("south", 0), ("snapped", 2)])
def test_homes_on_a_cell_border_count_in_their_own_cell(side, moved, batch):
    """A footprint that only reaches into the census cell puts the home exactly on the grid line.

    Every occupied cell is on target, so nothing may move. Only homes the typed matcher snapped
    into a neighbour cell ("snapped": no footprint reaches the cell) are a surplus there.
    """
    north, east = 3233500, 4365500
    step = {"west": (0, -1), "north": (1, 0), "east": (0, 1), "south": (-1, 0), "snapped": (0, 1)}[side]
    key = "CRS3035RES100mN{}E{}".format
    own, neighbour = key(north, east), key(north + 100 * step[0], east + 100 * step[1])
    residual = key(north, east + 300)
    centroid = Point(east + 50 + 60 * step[1], north + 50 + 60 * step[0])  # 10 m beyond the border
    buildings = gpd.GeoDataFrame({"building_id": [31], "commune_id": ["A"], "height_m": [6.],
                                  "area_m2": [1200.], "OI": ["source"]},
                                 geometry=gpd.GeoSeries([centroid], crs=3035).to_crs(25832))
    buildings["footprint"] = buildings.geometry.buffer(5 if side == "snapped" else 20)
    households = pd.DataFrame({
        "household_id": [1, 2, 3, 4], "commune_id": "A", "ZENSUS100m": [own, own, neighbour, neighbour],
        "building_type_3class": "ein_zweifamilienhaus", "household_size": 1})
    homes, _ = home_cell.assign_homes_typed(
        households, buildings, pd.DataFrame({"ZENSUS100m": [own]}), random_seed=1234, batch_coordinates=batch)
    grid = pd.DataFrame({"pop": [2., 2., 2.], "ars": "A", "hh": [2., 2., 0.], "dwellings": [2., 2., 0.]},
                        index=[own, neighbour, residual])
    extra = layers(pd.concat([buildings, buildings], ignore_index=True))
    out = repair(homes, households, buildings, grid, extra, threshold=1.)
    cells = home_residuals._point_cells(out)
    assert cells.eq(residual).sum() == moved
    if not moved:
        pd.testing.assert_frame_equal(out, homes)
        # With a surplus next door the final recount must still see the border homes in their cell.
        grid.loc[neighbour, "pop"] = 1.
        out = repair(homes, households, buildings, grid, extra, threshold=1.)
        assert home_residuals._point_cells(out).eq(residual).sum() == 1
        pd.testing.assert_frame_equal(out.iloc[:2], homes.iloc[:2].astype({"home_location_id": object}))


def test_long_move_warning_and_person_share(caplog):
    homes, persons, buildings, grid = fixture_frames()
    grid.rename(index={cell(4366100): cell(4386100)}, inplace=True)
    extra = layers(buildings)
    extra["eqasim_common.data.spatial.iris"].loc[0, "geometry"] = homes.geometry.iat[0].buffer(30000)
    report = {}
    out = repair(homes, persons, buildings, grid, extra, report=report, long_move_m=12000.,
                 cell_only_warn_share=0.25)
    distances = homes.geometry.distance(out.geometry).loc[[0, 2]]
    assert report["long_moves"] == 2 and report["cell_only_share"] == 1.
    assert report["median_move_m"] == pytest.approx(distances.median())
    assert report["max_move_m"] == pytest.approx(distances.max())
    [line] = [r for r in caplog.records if "household distance" in r.message]
    assert line.levelno == logging.WARNING and "12000" in line.message and "100.0%" in line.message
    # Long moves are accepted (ADR-0278): below the share threshold they are reported without a warning.
    caplog.clear()
    with caplog.at_level(logging.INFO):
        repair(homes, persons, buildings, grid, extra, report=report, long_move_m=12000., cell_only_warn_share=1.)
    [line] = [r for r in caplog.records if "household distance" in r.message]
    assert report["long_moves"] == 2 and line.levelno == logging.INFO


def test_no_targets_warns(caplog):
    homes, persons, buildings, grid = fixture_frames()
    grid["hh"] = 1.
    repair(homes, persons, buildings, grid)
    assert "No residual" in caplog.text


def test_recounts_coordinates_after_assignment(monkeypatch):
    monkeypatch.setattr(home_residuals, "_addresses", lambda *args: {})
    with pytest.raises(RuntimeError, match="outside planned"):
        repair(*fixture_frames())


@pytest.mark.parametrize("violation", ["emptied_cell", "worse_cell", "worse_square", "no_gain"])
def test_final_recount_rejects_a_faulty_plan(violation, monkeypatch):
    """Each case breaks exactly one condition of the final check, whatever the planner believed."""
    homes, persons, buildings, grid = fixture_frames()
    moved, dest = [0], cell(4366100)
    if violation == "emptied_cell":
        moved = [0, 2, 3]  # +4 becomes -2: every error shrinks, but nobody is left.
    elif violation == "worse_square":
        grid.loc[cell(4365700)] = [4., "A", 1., 1.]  # The source square starts on target.
    else:
        dest = cell(4365600)  # Same square, so only the 100 m errors change.
        grid = grid.rename(index={cell(4366100): dest})
        grid.loc[dest, "pop"] = 1.
        if violation == "worse_cell":
            moved = [0, 2]  # -1 becomes +3 while the source gains more.
        else:
            grid.loc[cell(4365800), "pop"] = 5.  # +1 and -1 only swap signs.
    monkeypatch.setattr(home_residuals, "_plan_moves", lambda *_: pd.Series(dest, index=moved, dtype=object))
    with pytest.raises(RuntimeError, match="spatial improvement check"):
        repair(homes, persons, buildings, grid, threshold=1.)
