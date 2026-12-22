"""Private visits and residential escort go to homes: their weight is the dwelling count (#748).

Defects these tests catch: the visit weight staying the footprint area (a 14,519 m^2 retail box
with 3 flats outweighing a block of 50 flats), a building without a dwelling still drawing
visits, a shop with flats above being dropped by class, the dwelling table following the sample
(thinned slots) instead of the full census, a silent area fallback, a broken building-id join,
and the footprint switch changing today's output.

Synthetic frames only; the real-data check is in the task report of #748 (Task 6c).
"""
from __future__ import annotations

import json
import logging

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig.synthesis.locations import dwelling_slots as ds
from braunschweig.synthesis.locations import home_cell
from braunschweig.synthesis.locations import secondary_candidates
from braunschweig.synthesis.locations.secondary_chainsolvers import candidates as sc

CRS = "EPSG:25832"
COMMUNE = "031010000000"
DWELLING_STAGE = "braunschweig.synthesis.locations.dwelling_slots"
# Two neighbouring 100 m cells (south-west corners in EPSG:3035) and one the census has no row for.
CELL_A = (2689100, 4337000)
CELL_B = (2689100, 4337100)
CELL_C = (2689300, 4337400)


def _cell_id(cell):
    return f"CRS3035RES100mN{cell[0]}E{cell[1]}"


def _buildings(specs, footprints=None):
    """specs: (building_id, area_m2, EPSG:3035 centroid); geometry in EPSG:25832 like the stage."""
    frame = gpd.GeoDataFrame(
        {"building_id": [s[0] for s in specs], "weight": [float(s[1]) for s in specs],
         "area_m2": [float(s[1]) for s in specs], "commune_id": [COMMUNE] * len(specs),
         "iris_id": [COMMUNE] * len(specs)},
        geometry=[Point(*s[2]) for s in specs], crs="EPSG:3035").to_crs(CRS)
    if footprints is not None:
        frame["footprint"] = gpd.GeoSeries(footprints, crs="EPSG:3035").to_crs(CRS).values
    return frame


def _census(cell, *, efh_buildings=0.0, mfh_buildings=0.0, efh_dwellings=0.0,
            mfh_dwellings=0.0, occupied=0.0):
    return {
        "ZENSUS100m": _cell_id(cell),
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": float(efh_buildings),
        "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": float(mfh_buildings),
        "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": float(efh_dwellings),
        "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": float(mfh_dwellings),
        "BewohntWhg_Leerstand_100m_Gitter": float(occupied),
        "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": float(occupied),
    }


def _base_candidates():
    return gpd.GeoDataFrame(
        {"location_id": ["sec_b_1"], "commune_id": [COMMUNE], "iris_id": [COMMUNE],
         "offers_shop": [True], "offers_leisure": [False], "offers_other": [False],
         "pot_shop": [5.0], "pot_shop_daily": [5.0], "pot_shop_non_daily": [0.0],
         "pot_leisure": [0.0], "pot_other": [0.0]},
        geometry=[Point(0, 0)], crs=CRS)


def _visit_weights(out):
    rows = out[out["location_id"].str.startswith("sec_res_")]
    return dict(zip(rows["location_id"], rows["pot_visit"].astype(float)))


def _weights_from_census(buildings, cells):
    table, _ = ds.dwelling_slots_by_building(buildings, pd.DataFrame(cells))
    return _visit_weights(sc.append_residential_visit_candidates(_base_candidates(), buildings, table))


def _visit_counts(report):
    """(kept, dropped, absent, area-fallback share) of the visit-weight block of a stage report."""
    block = report["visit_weight"]
    return (block["n_candidates"], block["n_dropped_without_dwellings"], block["n_absent_from_dwelling_table"],
            block["area_fallback_share_of_dwellings"])


def _visit_line_warns(printed):
    line = next(text for text in printed.splitlines() if "visit weight from dwellings" in text)
    return line.startswith("WARNING")


def test_visit_weight_is_the_dwelling_count(capsys):
    residential = _buildings([(1, 120.0, (4337010, 2689110)), (2, 900.0, (4337050, 2689150))])
    table = pd.DataFrame({"building_id": [1, 2], "dwelling_slots": [4.0, 1.0],
                          "slot_basis": ["census_signal", "census_signal"]})
    report = {}
    out = sc.append_residential_visit_candidates(_base_candidates(), residential, table, report=report)
    assert _visit_weights(out) == {"sec_res_1": 4.0, "sec_res_2": 1.0}
    assert out.loc[out["location_id"] == "sec_b_1", "pot_visit"].tolist() == [0.0]
    assert _visit_counts(report) == (2, 0, 0, 0.0)
    assert not _visit_line_warns(capsys.readouterr().out)


def _table_without_dwellings_for_building_2_and_3():
    """Buildings 1-3; the table gives 2 no slot and does not know 3."""
    residential = _buildings([(1, 120.0, (4337010, 2689110)), (2, 900.0, (4337050, 2689150)),
                              (3, 300.0, (4337070, 2689170))])
    table = pd.DataFrame({"building_id": [1, 2], "dwelling_slots": [3.0, 0.0],
                          "slot_basis": ["census_signal", "census_signal"]})
    return residential, table


def test_building_without_dwellings_is_no_visit_candidate(capsys):
    """Zero slots and a building missing from the table: neither is a visit candidate."""
    residential, table = _table_without_dwellings_for_building_2_and_3()
    report = {}
    out = sc.append_residential_visit_candidates(_base_candidates(), residential, table, report=report)
    assert _visit_weights(out) == {"sec_res_1": 3.0}
    # An absent building means the table and the buildings disagree: it warns.
    assert _visit_counts(report) == (1, 2, 1, 0.0)
    assert _visit_line_warns(capsys.readouterr().out)


def test_building_without_dwellings_is_no_residential_escort_candidate():
    """The residential escort offer is set on the visit rows, so a building dropped for lack of
    dwellings is no escort candidate either; the kept building and the school still are."""
    residential, table = _table_without_dwellings_for_building_2_and_3()
    visits = sc.append_residential_visit_candidates(_base_candidates(), residential, table)
    education = gpd.GeoDataFrame(
        {"fake": [False], "education_type": ["school"], "weight": [500.0], "location_id": ["edu_1"],
         "commune_id": [COMMUNE]},
        geometry=[Point(4337050, 2689150)], crs="EPSG:3035").to_crs(CRS)
    out = sc.append_escort_candidates(visits, education)
    residential_escort = set(out.loc[out["offers_escort_residential"].astype(bool), "location_id"])
    assert residential_escort == {"sec_res_1"}
    assert not out["location_id"].isin(["sec_res_2", "sec_res_3"]).any()
    assert out.loc[out["location_id"] == "sec_edu_1", "offers_escort_edu_school"].tolist() == [True]


def test_dwelling_table_that_matches_no_building_raises():
    residential = _buildings([(1, 120.0, (4337010, 2689110))])
    table = pd.DataFrame({"building_id": ["1"], "dwelling_slots": [3.0],
                          "slot_basis": ["census_signal"]})  # id as text: a broken join
    with pytest.raises(ValueError, match="no residential building has a dwelling slot"):
        sc.append_residential_visit_candidates(_base_candidates(), residential, table)


def test_shop_with_flats_above_keeps_its_visits():
    """A supermarket footprint with 20 census dwellings keeps weight 20: no class is excluded."""
    supermarket = _buildings([(7, 2500.0, (4337050, 2689150))])
    cells = [_census(CELL_A, mfh_buildings=1, mfh_dwellings=20, occupied=20)]
    assert _weights_from_census(supermarket, cells) == {"sec_res_7": 20.0}


def test_retail_box_with_few_slots_gets_a_small_weight():
    """The 14,519 m^2 retail box with 3 flats weighs 3, less than the 120 m^2 house block with
    5 flats next door (by footprint area it outweighed the block 121 to 1)."""
    buildings = _buildings([(8, 14519.0, (4337050, 2689150)), (9, 120.0, (4337150, 2689150))])
    cells = [_census(CELL_A, mfh_buildings=1, mfh_dwellings=3, occupied=3),
             _census(CELL_B, mfh_buildings=1, mfh_dwellings=5, occupied=5)]
    assert _weights_from_census(buildings, cells) == {"sec_res_8": 3.0, "sec_res_9": 5.0}


class _RecordingContext:
    """synpp double: configure() declares a key with its default, execute() reads a declared key by
    name alone and fails on an undeclared one, as synpp does; ``path()`` is the stage directory."""

    def __init__(self, config=None, stages=None, path=None):
        self._config = dict(config or {})
        self._stages = dict(stages or {})
        self._path = path
        self.requested_stages, self.requested_config = [], []

    def config(self, key, *args, **kwargs):
        self.requested_config.append(key)
        if args or "default" in kwargs:
            self._config.setdefault(key, args[0] if args else kwargs["default"])
        if key not in self._config:
            raise KeyError(f"config key {key!r} was not declared")
        return self._config[key]

    def stage(self, name, **kwargs):
        self.requested_stages.append(name)
        return self._stages.get(name)

    def path(self):
        return str(self._path)

    def stage_report(self, filename):
        with open(self._path / filename, encoding="utf-8") as fh:
            return json.load(fh)


@pytest.fixture
def mixed_cell():
    buildings = _buildings([(1, 200., (4337080, 2689150)), (2, 200., (4337020, 2689120)),
                            (3, 200., (4337020, 2689180))])
    buildings["height_m"] = [12., 6., 6.]
    buildings["OI"] = ["block", "small", "other"]
    buildings["footprint"] = buildings.geometry.buffer(5)
    households = pd.DataFrame({
        "household_id": range(6), "commune_id": COMMUNE, "ZENSUS100m": _cell_id(CELL_A),
        "building_type_3class": ["ein_zweifamilienhaus"] * 2 + ["mehrfamilienhaus"] * 4,
        "household_size": 1,
    })
    alkis = gpd.GeoDataFrame({"OI": buildings.OI, "activity": "residential"}, geometry=buildings.footprint)
    # Internal numeric IDs of the two inventories do not correspond.
    classified = gpd.GeoDataFrame({
        "building_id": [1], "source_building_id": ["other"], "commune_id": [COMMUNE],
        "bosserhof_class_clean": ["nursing homes"], "label_en": ["residential buildings"],
        "floor_area_m2": [400.]}, geometry=buildings.footprint.iloc[[2]].reset_index(drop=True))
    zones = gpd.GeoDataFrame({"commune_id": [COMMUNE]}, geometry=buildings.geometry.iloc[:1].buffer(500))
    return {"synthesis.population.sampled": households, "braunschweig.data.buildings": buildings,
            "braunschweig.data.alkis": alkis, "braunschweig.data.building_potentials": classified,
            "eqasim_common.data.spatial.iris": zones}


def test_missing_apartment_block_needs_dwelling_and_residential_evidence(mixed_cell, tmp_path):
    """EFH-only building counts must not force four flats into single-family homes."""
    cells = pd.DataFrame([_census(CELL_A, efh_buildings=3, efh_dwellings=2, mfh_dwellings=4, occupied=6)])
    path = tmp_path / "cells.parquet"
    cells.to_parquet(path, index=False)
    config = {home_cell.KEY_CELLS_100M: path, "sampling_rate": 1., "random_seed": 1234,
              home_cell.KEY_HOME_RESIDUALS: False}
    ctx = _RecordingContext(config, mixed_cell, tmp_path)
    home_cell.configure(ctx)
    ds.configure(ctx)
    placed = home_cell.execute(ctx)
    assert placed.home_location_id.eq(1).tolist() == [False, False, True, True, True, True]
    report = ctx.stage_report("home_cell_report.json")
    assert report["n_recovered_mfh"] == 1 and report["recovered_mfh_weight"] == 4.
    assert report["type_match_rate"] == 1. and report["n_overcapacity"] == 0
    assert report["dwelling_weight"] == 6. and report["reapportioned_weight"] == 0.
    assert ds.execute(ctx).set_index("building_id").dwelling_slots.to_dict() == {1: 4, 2: 1, 3: 1}

    off = _RecordingContext({**config, "braunschweig.home_recover_mfh": False}, mixed_cell, tmp_path)
    home_cell.configure(off)
    ds.configure(off)
    original, report = home_cell.assign_homes_typed(
        mixed_cell["synthesis.population.sampled"], mixed_cell["braunschweig.data.buildings"], cells, random_seed=1234)
    assert report.n_slot_reapportioned_hh == 6
    assert report.reapportioned_weight == 4. and report.type_match_rate == pytest.approx(2 / 6)
    before = home_cell.execute(off)
    pd.testing.assert_frame_equal(before, original, check_exact=True)
    assert before.geometry.to_wkb().equals(original.geometry.to_wkb())
    assert ds.execute(off).dwelling_slots.tolist() == [3, 1, 2]
    assert "braunschweig.data.building_potentials" not in off.requested_stages

    classified = mixed_cell["braunschweig.data.building_potentials"]
    classified.loc[0, "source_building_id"] = "block"
    pd.testing.assert_frame_equal(home_cell.execute(ctx), before)
    classified.loc[0, "bosserhof_class_clean"] = "normal office"
    mixed_cell["braunschweig.data.alkis"].loc[0, "activity"] = "unknown"
    pd.testing.assert_frame_equal(home_cell.execute(ctx), before)


def test_recovery_keeps_residual_donor_and_building_slots(mixed_cell, tmp_path):
    """The nearest donor by the original points must remain the same household."""
    path = tmp_path / "cells.parquet"
    cells = pd.DataFrame([_census(CELL_A, efh_buildings=3, efh_dwellings=2, mfh_dwellings=4, occupied=6),
                          _census(CELL_B)]).rename(columns={"ZENSUS100m": "GITTER_ID_100m"})
    cells["RegionalSchlüssel_ARS"] = COMMUNE
    cells["POP_TOTAL_100m_adj"] = [5., 1.]
    cells["Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj"] = [6., 0.]
    cells["Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter"] = [6., 0.]
    cells.to_parquet(path, index=False)

    def run(enabled):
        ctx = _RecordingContext({home_cell.KEY_RECOVER_MFH: enabled, home_cell.KEY_CELLS_100M: path,
                                 home_cell.KEY_MOVE_PERSONS: True, home_cell.KEY_RESIDUAL_THRESHOLD: 1.,
                                 "sampling_rate": 1., "random_seed": 1234}, mixed_cell, tmp_path)
        home_cell.configure(ctx)
        return home_cell.execute(ctx)

    off, on = run(False), run(True)
    assert off.home_location_id.isna().tolist() == [True, False, False, False, False, False]
    assert on.home_location_id.isna().equals(off.home_location_id.isna())
    assert on.home_location_id.eq(1).sum() == 4
    # A fifth flat in the block would leave one of the two small buildings empty.
    cells.loc[0, "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter"] = 5.
    cells.loc[0, "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter"] = 1.
    cells.to_parquet(path, index=False)
    pd.testing.assert_frame_equal(run(True), off)


def test_slots_are_counted_before_the_sample_thinning(tmp_path):
    """The table is the 100 % home placement's slots per building, whatever the sample.

    Hand-computed: cell A types b1 (300 m^2, largest) MFH and b2, b3 EFH from 1 MFH + 2 EFH
    census buildings; its 10 occupied dwellings split 8 MFH / 2 EFH -> b1 8, b2 1, b3 1. Cell B
    has 2 dwellings and no building centroid; b1's footprint reaches into it, so the home
    placement seats B's households in b1 (its rule for a cell without a building) -> b1 10.
    """
    buildings = _buildings(
        [(1, 300.0, (4337080, 2689150)), (2, 100.0, (4337020, 2689120)), (3, 100.0, (4337020, 2689180))],
        footprints=[box(4337040, 2689140, 4337120, 2689160), box(4337010, 2689110, 4337030, 2689130),
                    box(4337010, 2689170, 4337030, 2689190)])
    cells = pd.DataFrame([
        _census(CELL_A, efh_buildings=2, mfh_buildings=1, efh_dwellings=2, mfh_dwellings=8, occupied=10),
        _census(CELL_B, mfh_buildings=1, mfh_dwellings=2, occupied=2)])
    cells_path = tmp_path / "cells.parquet"
    cells.to_parquet(cells_path)

    # Inventory and census evidence only, independent of the population and sampling rate.
    context = _RecordingContext(config={home_cell.KEY_CELLS_100M: str(cells_path)},
                                stages={"braunschweig.data.buildings": buildings}, path=tmp_path)
    ds.configure(context)
    assert set(context.requested_stages) == {
        "braunschweig.data.buildings", "braunschweig.data.alkis", "braunschweig.data.building_potentials"}
    assert set(context.requested_config) == {home_cell.KEY_CELLS_100M, home_cell.KEY_RECOVER_MFH}
    table = ds.execute(context)
    slots = dict(zip(table["building_id"], table["dwelling_slots"]))
    assert slots == {1: 10.0, 2: 1.0, 3: 1.0}
    assert set(table["slot_basis"]) == {"census_signal"}

    def households(cell, kind, n, start):
        return pd.DataFrame({"household_id": [f"h{start + i}" for i in range(n)],
                             "commune_id": [COMMUNE] * n, "ZENSUS100m": [_cell_id(cell)] * n,
                             "building_type_3class": [kind] * n, "household_size": [2] * n})

    full = pd.concat([households(CELL_A, "mehrfamilienhaus", 8, 0),
                      households(CELL_A, "ein_zweifamilienhaus", 2, 8),
                      households(CELL_B, "mehrfamilienhaus", 2, 10)], ignore_index=True)
    homes_100, _ = home_cell.assign_homes_typed(full, buildings, cells, random_seed=3)
    assert homes_100["home_location_id"].value_counts().to_dict() == slots

    # A half sample: the home placement seats the 6 sampled households in a thinned subset of
    # those slots (never more per building than the table), while the table keeps the
    # full-scale count; a rerun of the stage gives the same table (no draw, no sample).
    sample = full.iloc[[0, 1, 2, 3, 8, 10]]
    homes_50, _ = home_cell.assign_homes_typed(
        sample, buildings, cells, random_seed=3, sampling_rate=0.5,
        full_households_by_cell_type=home_cell.full_households_per_cell_type(full))
    used = homes_50["home_location_id"].value_counts().to_dict()
    assert sum(used.values()) == len(sample)
    assert all(used[building] <= slots[building] for building in used)
    assert sum(used.values()) < sum(slots.values())
    pd.testing.assert_frame_equal(ds.execute(context), table)


@pytest.mark.parametrize("cell_b", [
    {},  # every count zero
    {"mfh_buildings": 1, "mfh_dwellings": 4e-11},  # float noise of the grid preparation, no occupancy
    {"mfh_buildings": 1, "mfh_dwellings": 3, "occupied": 0.4},  # occupancy rounds to no dwelling
], ids=["all_zero", "float_noise_dwellings", "occupancy_below_one_half"])
def test_area_fallback_is_marked_and_logged(cell_b, caplog, capsys, tmp_path):
    """Cell A: census dwellings (4 on 200 m^2 -> 0.02 per m^2). Cell B: a census row that gives
    no whole dwelling (the slot apportionment rounds its total to 0) -> area fallback
    50 m^2 x 0.02 = 1.0. Cell C: no census row, the census reports no resident -> zero
    dwellings on the census basis, not an area estimate. The stage writes the counts to its
    report: buildings per basis, dwellings per basis and the fallback share, the cell without a row."""
    buildings = _buildings([(1, 200.0, (4337050, 2689150)), (2, 50.0, (4337150, 2689150)),
                            (3, 1000.0, (4337450, 2689350))])
    cells_path = tmp_path / "cells.parquet"
    pd.DataFrame([_census(CELL_A, efh_buildings=1, efh_dwellings=4, occupied=4),
                  _census(CELL_B, **cell_b)]).to_parquet(cells_path)
    context = _RecordingContext(config={home_cell.KEY_CELLS_100M: str(cells_path)},
                                stages={"braunschweig.data.buildings": buildings}, path=tmp_path)
    ds.configure(context)
    with caplog.at_level(logging.INFO, logger=ds.__name__):
        table = ds.execute(context)
    by_id = table.set_index("building_id")
    assert by_id["dwelling_slots"].to_dict() == pytest.approx({1: 4.0, 2: 1.0, 3: 0.0})
    assert by_id["slot_basis"].to_dict() == {1: "census_signal", 2: "area_fallback", 3: "census_signal"}
    report = context.stage_report(ds.STAGE_REPORT_FILENAME)
    assert {k: report[k] for k in ("n_buildings", "n_census_signal", "n_area_fallback", "n_without_dwellings",
                                   "n_cells_without_row")} == {"n_buildings": 3, "n_census_signal": 2,
                                                               "n_area_fallback": 1, "n_without_dwellings": 1,
                                                               "n_cells_without_row": 1}
    assert report["census_dwellings"] == pytest.approx(4.0)
    assert report["area_fallback_dwellings"] == pytest.approx(1.0)
    assert report["area_fallback_share"] == pytest.approx(0.2)
    stage_log = [r for r in caplog.records if r.name == ds.__name__]
    assert len(stage_log) == 1 and stage_log[0].levelno == logging.WARNING  # 20 % > 10 %
    assert "area fallback" in stage_log[0].getMessage()

    visit_report = {}
    out = sc.append_residential_visit_candidates(_base_candidates(), buildings, table, report=visit_report)
    assert _visit_weights(out) == pytest.approx({"sec_res_1": 4.0, "sec_res_2": 1.0})
    kept, dropped, absent, share = _visit_counts(visit_report)
    assert (kept, dropped, absent) == (2, 1, 0)
    assert share == pytest.approx(0.2)
    assert _visit_line_warns(capsys.readouterr().out)


def _stage_context(visit_weight, residential, path):
    config = {
        "secondary_building_potentials": True, "secondary_external_candidates": False,
        "cordon_enabled": True, "secondary_leisure_subtype_split": True,
        "leisure_visit_building_potential": True, "escort_purpose": False,
        "secondary_srv_location_types": False, "secondary_other_subtype_split": False,
    }
    if visit_weight is not None:
        config["secondary_visit_weight"] = visit_weight
    potentials = gpd.GeoDataFrame(
        {"building_id": [11], "potential_retail_daily": [4.0], "potential_retail_non_daily": [1.0],
         "potential_leisure": [0.0], "potential_errands": [2.0], "commune_id": [COMMUNE]},
        geometry=[box(0, 0, 5, 5)], crs=CRS)
    legacy = gpd.GeoDataFrame({"location_id": ["sec_0"], "commune_id": [COMMUNE], "iris_id": [COMMUNE],
                               "offers_shop": [True], "offers_leisure": [False], "offers_other": [True]},
                              geometry=[Point(0, 0)], crs=CRS)
    return _RecordingContext(config=config, stages={
        "synthesis.locations.secondary": legacy,
        "braunschweig.data.building_potentials": potentials,
        "braunschweig.data.buildings": residential,
    }, path=path)


def test_footprint_switch_is_todays_behaviour(caplog, capsys, tmp_path):
    """footprint_area: the dwelling stage is not requested, every residential building keeps its
    footprint weight (zero included, as before), the dwelling counters stay 0, and nothing warns
    about dwellings."""
    residential = _buildings([(77, 2.5, (4337050, 2689150)), (78, 0.0, (4337150, 2689150))])
    context = _stage_context("footprint_area", residential, tmp_path)
    secondary_candidates.configure(context)
    assert DWELLING_STAGE not in context.requested_stages
    with caplog.at_level(logging.INFO):
        out = secondary_candidates.execute(context)
    assert DWELLING_STAGE not in context.requested_stages
    assert _visit_weights(out) == {"sec_res_77": 2.5, "sec_res_78": 0.0}
    printed = capsys.readouterr().out
    assert "visit weight from dwellings" not in printed and "WARNING" not in printed
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("footprint area" in r.getMessage() for r in caplog.records)
    # The counters of the dwelling weight do not move: every building is a candidate, none dropped.
    assert context.stage_report(secondary_candidates.STAGE_REPORT_FILENAME)["visit_weight"] == {
        "basis": "footprint_area", "n_buildings_input": 2, "n_candidates": 2, "n_dropped_without_dwellings": 0,
        "n_absent_from_dwelling_table": 0, "area_fallback_share_of_dwellings": 0.0}

    # The default is dwellings, and only then is the dwelling stage requested.
    default_context = _stage_context(None, residential, tmp_path)
    secondary_candidates.configure(default_context)
    assert DWELLING_STAGE in default_context.requested_stages


def test_unknown_visit_weight_is_rejected():
    context = _stage_context("households", _buildings([(77, 2.5, (4337050, 2689150))]), None)
    with pytest.raises(ValueError, match="secondary_visit_weight"):
        secondary_candidates.configure(context)


@pytest.mark.parametrize("n,occ,efh,mfh,areas,recover", [
    (6, 5, 3, 3, [130., 50., 50.], 0), (9, 6, 2, 4, [105., 50., 50.], 1),
    # Recovered at five census dwellings, but a plain split over seven households skips building 3.
    (7, 5, 1, 4, [200., 200., 60.], 1)])
def test_mfh_uses_census_occupancy_even_with_extra_households(mixed_cell, n, occ, efh, mfh, areas, recover, caplog):
    buildings = mixed_cell["braunschweig.data.buildings"]
    buildings["area_m2"] = areas
    households = mixed_cell["synthesis.population.sampled"].iloc[list(range(6)) + [2] * (n - 6)].copy()
    households["household_id"] = range(n)
    cells = pd.DataFrame([_census(CELL_A, efh_buildings=3, efh_dwellings=efh, mfh_dwellings=mfh, occupied=occ)])
    placed, report = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1234, mfh_candidates={1})
    assert set(placed.home_location_id) == {1, 2, 3}
    with caplog.at_level(logging.INFO):
        slots, visit = ds.dwelling_slots_by_building(buildings, cells, mfh_candidates={1})
    assert report.n_recovered_mfh == visit.n_recovered_mfh == recover
    assert visit.recovered_mfh_weight == report.recovered_mfh_weight == recover * mfh
    assert "recovered MFH" in caplog.text
    assert slots.dwelling_slots.sum() == occ and report.n_overcapacity == 0


def test_block_beside_households_of_another_municipality_is_counted(mixed_cell):
    """Homes alone know the households' municipality; their report names the difference."""
    buildings = mixed_cell["braunschweig.data.buildings"]
    households = mixed_cell["synthesis.population.sampled"].assign(commune_id="031020000000")
    cells = pd.DataFrame([_census(CELL_A, efh_buildings=3, efh_dwellings=2, mfh_dwellings=4, occupied=6)])
    _, report = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1234, mfh_candidates={1})
    _, visit = ds.dwelling_slots_by_building(buildings, cells, mfh_candidates={1})
    assert (report.n_recovered_mfh, report.n_mfh_other_municipality, visit.n_recovered_mfh) == (0, 1, 1)


def test_validation_agrees_with_recovered_home_types(mixed_cell, caplog):
    from braunschweig.analysis import home_match_validation as validation
    buildings = mixed_cell["braunschweig.data.buildings"]
    households = mixed_cell["synthesis.population.sampled"]
    cells = pd.DataFrame([_census(CELL_A, efh_buildings=3, efh_dwellings=2, mfh_dwellings=4, occupied=6)])
    placed, report = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1234, mfh_candidates={1})
    merged = placed.merge(households, on="household_id")

    def share(**options):
        types = validation.derive_buildings_btype(buildings, cells, 1234, **options)
        return validation.home_match_metrics(merged, types)["type_match_share"]

    assert share(mfh_candidates={1}) == report.type_match_rate == 1.
    # An empty set states that the run had no recovery; without any the caller may just have forgotten it.
    assert share(mfh_candidates=set()) == pytest.approx(1 / 3)
    assert "not reflected" not in caplog.text
    assert share() == pytest.approx(1 / 3)
    assert "not reflected" in caplog.text
    for column in ("height_m", "commune_id"):
        with pytest.raises(ValueError, match=column):
            validation.derive_buildings_btype(buildings.drop(columns=column), cells, 1234, mfh_candidates={1})
