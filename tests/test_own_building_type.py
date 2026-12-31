"""The own building of a household for the home placement (issue #927).

In the "surroundings" mode ``building_type_3class`` describes the settlement block, so the stage draws the
own building after PopulationSim. The tests pin the counts of a cell and who gets the one/two-family
dwellings, that a cell depends on nothing but itself, the fallback tiers, the refusals, the committed
profile, and the way of the column from the stage to the placement of a 25 % sample.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from pandas.testing import assert_series_equal
from shapely.geometry import Point

from braunschweig.popsim import own_building_type as own
from braunschweig.popsim import mid, stage
from braunschweig.popsim.stage import config_keys
from braunschweig.synthesis.locations import home_cell
from braunschweig.synthesis.locations.cell_building_signals import DWELLING_COUNT_COLS
from synthesis.population import sampled

DATA_PATH = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
ONE_TWO, APARTMENT, OTHER = "ein_zweifamilienhaus", "mehrfamilienhaus", "sonstiges"
A, B, C, D = (f"CRS3035RES100mN{north}E{east}" for north, east in (
    (2689100, 4337000), (2689200, 4337000), (2700100, 4337000), (2689100, 4500000)))
BRAUNSCHWEIG, WOLFSBURG = "031010000000", "031030000000"


@pytest.fixture(scope="module")
def profile():
    return own.load_profile(DATA_PATH)


def _cells(dwellings: dict, ars: dict | None = None) -> pd.DataFrame:
    """Cells with (one/two-family, apartment, other) dwellings, each count in the first column of its class."""
    frame = pd.DataFrame({"ZENSUS100m": list(dwellings)})
    frame["ZENSUS1km"] = frame["ZENSUS100m"].map(mid.control_cells.cellmod.derive_1km_parent_id)
    frame[mid._ARS_COLUMN] = [(ars or {}).get(cell, BRAUNSCHWEIG) for cell in dwellings]
    for position, columns in enumerate(DWELLING_COUNT_COLS.values()):
        for column in columns:
            frame[column] = 0.0
        frame[columns[0]] = [float(counts[position]) for counts in dwellings.values()]
    return frame


def _households(cell: str, n_owners: int = 4, n_renters: int = 6) -> pd.DataFrame:
    """Owners with three persons and renters living alone."""
    n = n_owners + n_renters
    return pd.DataFrame({
        "household_id": [f"{cell}_{i}" for i in range(n)], "ZENSUS100m": cell,
        "housing_tenure": ["owner"] * n_owners + ["renter"] * n_renters,
        "household_size": [3] * n_owners + [1] * n_renters})


def _draw(households, cells, profile, seed=1):
    types, report = own.assign_own_building_type(households, cells, profile, random_seed=seed)
    assert types.index.equals(households.index)
    return types, report


def test_the_dwelling_mix_sets_the_counts_and_owners_get_the_houses(profile):
    households, cells = _households(A), _cells({A: (4, 6, 0)})
    to_owners = 0
    for seed in range(200):
        types, report = _draw(households, cells, profile, seed)
        assert Counter(types) == {ONE_TWO: 4, APARTMENT: 6}
        to_owners += int((types[households.housing_tenure == "owner"] == ONE_TWO).sum())
    assert to_owners >= 0.9 * 4 * 200
    assert report["fallback_households"] == 0 and report["households"] == 10
    # Twice as many dwellings as households keep the mix; other buildings are filled as well.
    types, _ = _draw(households, _cells({A: (8, 8, 4)}), profile)
    assert Counter(types) == {ONE_TWO: 4, APARTMENT: 4, OTHER: 2}


def test_a_cell_depends_neither_on_the_row_order_nor_on_other_cells(profile):
    cells = _cells({A: (5, 5, 1), B: (3, 7, 0)})
    alone = _households(A)
    expected = _draw(alone, cells, profile)[0].groupby(alone.household_id).first()
    both = pd.concat([_households(B, 5, 9), alone], ignore_index=True).sample(frac=1.0, random_state=3)
    types = _draw(both, cells.iloc[::-1], profile)[0].groupby(both.household_id).first()
    assert_series_equal(types[expected.index], expected)
    other_seed = [tuple(_draw(alone, cells, profile, seed)[0]) for seed in range(5)]
    assert len(set(other_seed)) > 1


def test_a_cell_without_dwellings_takes_its_square_then_its_kreis(profile):
    # A has its own dwellings; B is empty in the square of A; C is alone in its square, in the Kreis of A.
    cells = _cells({A: (3, 7, 0), B: (0, 0, 0), C: (0, 0, 0)})
    households = pd.concat([_households(cell) for cell in (A, B, C)], ignore_index=True)
    types, report = _draw(households, cells, profile)
    for cell in (A, B, C):
        assert Counter(types[households.ZENSUS100m == cell]) == {ONE_TWO: 3, APARTMENT: 7}
    assert {name: tier["cells"] for name, tier in report["share_tiers"].items()} == {
        "own": 1, "ZENSUS1km": 1, "KREIS": 1}
    assert report["fallback_households"] == 20
    with pytest.raises(ValueError, match="no dwelling count"):
        _draw(_households(D), _cells({A: (3, 7, 0), D: (0, 0, 0)}, {D: WOLFSBURG}), profile)


@pytest.mark.parametrize("column, value, named", [
    ("housing_tenure", "unknown", "housing_tenure"), ("housing_tenure", None, "housing_tenure"),
    ("household_size", None, "household_size"), ("household_size", 0, "household_size"),
    ("ZENSUS100m", D, "ZENSUS100m"), ("household_id", f"{A}_1", "household_id"),
], ids=["unknown tenure", "no tenure", "no size", "size 0", "unknown cell", "household twice"])
def test_a_household_the_draw_cannot_place_is_refused(profile, column, value, named):
    households = _households(A).astype(object)
    households.loc[0, column] = value
    with pytest.raises(ValueError, match=named):
        _draw(households, _cells({A: (4, 6, 0)}), profile)


def test_an_absent_dwelling_column_is_refused(profile):
    missing = DWELLING_COUNT_COLS["mfh"][1]
    with pytest.raises(ValueError, match=missing):
        _draw(_households(A), _cells({A: (4, 6, 0)}).drop(columns=missing), profile)


def test_the_committed_profile_holds_the_measured_shares(profile):
    shares = profile.set_index(["building_type", "attribute", "category"])["share"]
    assert shares[("one_two_family", "tenure", "owner")] == pytest.approx(0.811, abs=1e-3)
    assert shares[("one_two_family", "household_size", "1")] == pytest.approx(0.251, abs=1e-3)
    assert shares[("apartment", "tenure", "owner")] == pytest.approx(0.112, abs=1e-3)
    assert shares[("apartment", "household_size", "1")] == pytest.approx(0.570, abs=1e-3)
    assert shares.groupby(level=[0, 1]).sum().to_numpy() == pytest.approx(1.0, abs=1e-5)
    households = profile.groupby("building_type")["households"].first()
    assert households.to_dict() == pytest.approx({"one_two_family": 6471687, "apartment": 7310125}, abs=1)
    # An edit of the table must reach a warm cache of the stage.
    assert own.PROFILE_RELPATH in stage._COMMITTED_DATA_FILES


# --- from the stage to the placement ---------------------------------------------------------------

class _Context:
    """synpp double of ``execute()``: ``config`` takes no default and fails on an unknown key."""

    def __init__(self, path, config, stages=None):
        self._path, self._config, self._stages = path, config, stages or {}

    def config(self, key):
        return self._config[key]

    def stage(self, name):
        return self._stages[name]

    def path(self):
        return str(self._path)


def _persons(households: pd.DataFrame) -> pd.DataFrame:
    """One row per member; every household lives in one/two-family SURROUNDINGS."""
    persons = households.loc[households.index.repeat(households.household_size)].reset_index(drop=True)
    return persons.assign(person_id=[f"p{i}" for i in range(len(persons))], commune_id=BRAUNSCHWEIG,
                          building_type_3class=ONE_TWO, weight=1.0)


def _home_inputs(tmp_path, cells: pd.DataFrame) -> gpd.GeoDataFrame:
    """One house (id 0) and one large apartment building (id 1); writes the cell signals of the home stage."""
    buildings = gpd.GeoDataFrame(
        {"building_id": [0, 1], "weight": [80.0, 1000.0], "area_m2": [80.0, 1000.0], "commune_id": BRAUNSCHWEIG},
        geometry=[Point(4337050, 2689150)] * 2, crs="EPSG:3035").to_crs("EPSG:25832")
    signals = cells.assign(**{
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "BewohntWhg_Leerstand_100m_Gitter": 40.0,
        "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 40.0})
    signals.drop(columns="ZENSUS1km").to_parquet(tmp_path / "cells.parquet", index=False)
    return buildings


def _home_config(tmp_path, building_type_control: str) -> dict:
    return {
        home_cell.KEY_HOME_MATCHING: "typed", home_cell.KEY_HOME_BATCH_COORDINATES: True,
        home_cell.KEY_HOME_RESIDUALS: True, home_cell.KEY_MOVE_PERSONS: True, home_cell.KEY_RECOVER_MFH: False,
        home_cell.KEY_CELLS_100M: str(tmp_path / "cells.parquet"),
        home_cell.KEY_BUILDING_TYPE_CONTROL: building_type_control}


def test_a_sample_is_placed_by_the_own_buildings_of_the_full_population(tmp_path, monkeypatch):
    households = _households(A, 16, 24)
    cells = _cells({A: (10, 30, 0)})
    persons = _persons(households)
    full = stage._add_own_building_type(_Context(tmp_path, {"data_path": str(DATA_PATH)}), persons, cells, 1)
    pd.testing.assert_frame_equal(full.drop(columns=own.OWN_BUILDING_TYPE_COLUMN), persons)
    assert (full.groupby("household_id")[own.OWN_BUILDING_TYPE_COLUMN].nunique() == 1).all()
    entry = json.loads((tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text(encoding="utf-8"))[
        stage.OWN_BUILDING_TYPE_REPORT_KEY]
    assert entry["households_by_type"] == {ONE_TWO: 10, APARTMENT: 30, OTHER: 0}
    assert entry["share_tiers"]["own"] == {"cells": 1, "households": 40.0}

    config = {"random_seed": 1, "sampling_rate": 0.25}
    sample = sampled.execute(_Context(tmp_path, config, {"source": full}))
    drawn = full.groupby("household_id")[own.OWN_BUILDING_TYPE_COLUMN].first()
    in_sample = sample.drop_duplicates("household_id")
    assert 0 < len(in_sample) < 40
    assert (in_sample[own.OWN_BUILDING_TYPE_COLUMN].to_numpy() == drawn[in_sample.census_household_id].to_numpy()).all()

    buildings = _home_inputs(tmp_path, cells)
    seen = {}
    place = home_cell.assign_homes_typed

    def _spy(*args, **kwargs):
        seen["full"] = kwargs["full_households_by_cell_type"]
        return place(*args, **kwargs)

    monkeypatch.setattr(home_cell, "assign_homes_typed", _spy)
    config.update(_home_config(tmp_path, "surroundings"))
    stages = {"braunschweig.data.buildings": buildings, "synthesis.population.sampled": sample,
              "data.census.filtered": full}
    homes = home_cell.execute(_Context(tmp_path, config, stages)).set_index("household_id")
    assert seen["full"] == {A: {"efh_zfh": 10.0, "mfh": 30.0}}
    wanted = in_sample.set_index("household_id")[own.OWN_BUILDING_TYPE_COLUMN].map({ONE_TWO: 0, APARTMENT: 1})
    assert homes.home_location_id.loc[wanted.index].astype(int).tolist() == wanted.tolist()

    # A full population without the drawn column must not silently fall back to the surroundings.
    stages["data.census.filtered"] = persons
    with pytest.raises(ValueError, match=own.OWN_BUILDING_TYPE_COLUMN):
        home_cell.execute(_Context(tmp_path, config, stages))


def test_the_home_stage_reads_the_building_type_control_with_the_code_default():
    declared = {}

    class Context:
        def stage(self, _name):
            pass

        def config(self, key, default=None):
            declared[key] = default
            return 1.0 if key == "sampling_rate" else default

    home_cell.configure(Context())
    assert home_cell.KEY_BUILDING_TYPE_CONTROL == config_keys.KEY_BUILDING_TYPE_CONTROL
    assert declared[config_keys.KEY_BUILDING_TYPE_CONTROL] == config_keys.BUILDING_TYPE_CONTROL_DEFAULT


@pytest.mark.parametrize("control", ["surroundings", "own_dwelling"])
def test_homes_without_the_own_building_are_placed_only_where_the_block_is_the_dwelling(tmp_path, control):
    """In a "surroundings" run building_type_3class is the settlement block: without the drawn column the
    stage must stop. In the default mode the same frame is placed as before."""
    persons = _persons(_households(A, 16, 24))
    buildings = _home_inputs(tmp_path, _cells({A: (10, 30, 0)}))
    config = {"random_seed": 1, "sampling_rate": 1.0, home_cell.KEY_MOVE_PERSONS: False,
              **_home_config(tmp_path, control), home_cell.KEY_HOME_RESIDUALS: False}
    context = _Context(tmp_path, config, {"braunschweig.data.buildings": buildings,
                                          "synthesis.population.sampled": persons})
    if control == "surroundings":
        with pytest.raises(ValueError) as caught:
            home_cell.execute(context)
        assert config_keys.KEY_BUILDING_TYPE_CONTROL in str(caught.value)
        assert own.OWN_BUILDING_TYPE_COLUMN in str(caught.value)
    else:
        assert len(home_cell.execute(context)) == persons.household_id.nunique()
