"""Building type and tenure steered by the surroundings of a cell (issue #927).

MiD ``haustyp`` codes the settlement block, the census counts the dwellings of the own building. With
``building_type_control: "surroundings"`` the census side gives every cell ONE kind of surroundings (the
building type most of its buildings have) and controls tenure inside it. The tests pin the rule with its
fallback tiers, that the integer targets of a cell are exactly its integer households, owners and renters,
the control list, the fail-fast checks of the stage and the later steps that read the control names.
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal, assert_series_equal

from braunschweig.popsim import batch as popsim_batch
from braunschweig.popsim import building_type_targets as btt
from braunschweig.popsim import control_spec, household_swap, input_consistency, mid, seed_contract, stage
from braunschweig.popsim.sources.mid import MidSource
from braunschweig.popsim.stage import config_keys, controls_builder
from braunschweig.synthesis.locations.cell_building_signals import BUILDING_COUNT_COLS, DWELLING_COUNT_COLS
from tests import popsim_control_build_fixture as fixture

HOUSEHOLDS = control_spec.HH_TOTAL_CENSUS_COLUMN
OWNERS, RENTERS = fixture.OWNER_COLUMN, fixture.RENTER_COLUMN
ONE_TWO, OTHER = btt.SURROUNDINGS_ONE_TWO_FAMILY, btt.SURROUNDINGS_OTHER
TENURE = tuple(btt.TENURE_BY_SURROUNDINGS)
SIX = (*TENURE, ONE_TWO, OTHER)
REPLACED = {name for name, *_ in (*control_spec._TIER2_TENURE_ENTRIES, *control_spec._TIER2_BUILDING_TYPE_ENTRIES)}
FILE_COLUMNS = [c for table in (BUILDING_COUNT_COLS, DWELLING_COUNT_COLS) for cols in table.values() for c in cols]


def _set_buildings(cells: pd.DataFrame, buildings) -> pd.DataFrame:
    """Set the ten building columns: the (one/two-family, apartment, other) count goes to the first column."""
    cells = cells.copy()
    for position, columns in enumerate(BUILDING_COUNT_COLS.values()):
        for column in columns:
            cells[column] = 0.0
        cells[columns[0]] = [float(row[position]) for row in buildings]
    return cells


def _cells(buildings, households=None, squares=None, kreise=None, owners=None) -> pd.DataFrame:
    """Cells C0, C1, ... with the given buildings; one square and one Kreis unless given."""
    n = len(buildings)
    households = [10.0] * n if households is None else households
    owners = [0.6 * h for h in households] if owners is None else owners
    frame = pd.DataFrame({
        "ZENSUS100m": [f"C{i}" for i in range(n)], "ZENSUS1km": squares or ["K1"] * n,
        "KREIS": kreise or ["03101"] * n, HOUSEHOLDS: households, OWNERS: owners,
        RENTERS: [h - o for h, o in zip(households, owners)]})
    return _set_buildings(frame, buildings)


def _integer_tables(cells: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The integer tables of the household total and the six controls, indexed by the zone id."""
    base_cols = [HOUSEHOLDS, *SIX]
    targets, _ = btt.add_surroundings_targets(cells)
    tables = mid.build_control_totals(
        targets, targets[["ZENSUS100m", "ZENSUS1km"]], base_cols, follow_cols=btt.surroundings_follow_columns(base_cols))
    return {geo: tables[geo].set_index(geo).rename(columns=lambda c, g=geo: c.removesuffix(f"_{g}"))
            for geo in ("ZENSUS100m", "ZENSUS1km")}


# --- the rule --------------------------------------------------------------------------------------

def test_a_cell_is_one_two_family_when_no_other_kind_has_more_buildings():
    # (3, 2, 0) holds 3 against 12 dwellings: the buildings decide, not the dwellings. Two ties, then
    # a cell with more other and one with more apartment buildings.
    cells = _cells([(3, 2, 0), (2, 2, 0), (2, 0, 2), (1, 0, 2), (1, 2, 0)])
    flags, report = btt.one_two_family_surroundings(cells)
    assert flags.tolist() == [True, True, True, False, False]
    assert flags.index.equals(cells.index) and flags.dtype == bool
    assert report["share_tiers"] == {"own": {"cells": 5, "households": 50.0}}
    assert (report["cells_with_households"], report["fallback_cells"]) == (5, 0)


def test_a_cell_without_buildings_takes_its_square_then_its_kreis(caplog):
    cells = _cells(
        [(1, 3, 0), (0, 0, 0), (0, 0, 0), (9, 0, 0), (0, 0, 0)], households=[10.0, 4.0, 7.0, 5.0, 0.0],
        squares=["K1", "K1", "K2", "K3", "K2"], kreise=["03101"] * 5)
    with caplog.at_level(logging.INFO):
        flags, report = btt.one_two_family_surroundings(cells)
    # C1: square (1, 3, 0). C2: its square has no building, its Kreis has (10, 3, 0).
    assert flags.tolist()[:4] == [False, False, True, True]
    assert report["share_tiers"] == {
        "own": {"cells": 2, "households": 15.0}, "ZENSUS1km": {"cells": 1, "households": 4.0},
        "KREIS": {"cells": 1, "households": 7.0}}
    assert (report["fallback_cells"], report["fallback_households"]) == (2, 11)
    assert any("primary 2/4" in r.getMessage() and "fallback 2" in r.getMessage() for r in caplog.records)


def test_only_a_cell_with_households_needs_a_building_somewhere():
    without_households = _cells([(0, 0, 0), (0, 0, 0)], households=[0.0, np.nan])
    assert btt.one_two_family_surroundings(without_households)[1]["cells_with_households"] == 0
    with pytest.raises(ValueError, match="no building count"):
        btt.one_two_family_surroundings(_cells([(0, 0, 0)], households=[2.0]))


def test_an_absent_or_partly_empty_building_column_is_no_silent_zero():
    cells = _cells([(3, 2, 0), (1, 2, 0)])
    column = BUILDING_COUNT_COLS["sonst"][0]
    with pytest.raises(ValueError, match=column):
        btt.add_surroundings_targets(cells.drop(columns=column))
    with pytest.raises(ValueError, match=OWNERS):
        btt.add_surroundings_targets(cells.drop(columns=OWNERS))
    cells.loc[0, column] = np.nan
    assert btt.one_two_family_surroundings(cells)[1]["partial_nan_cells"] == 1


# --- the integer targets ---------------------------------------------------------------------------

def test_the_building_targets_are_the_integer_households_of_the_cell():
    # Rounding each column alone would give 11 one/two-family households in the first cell (15.7 -> 16).
    tables = _integer_tables(_cells([(2, 0, 0), (2, 0, 0), (0, 2, 0)], households=[10.4, 5.3, 7.6]))
    cell, square = tables["ZENSUS100m"], tables["ZENSUS1km"]
    assert cell[HOUSEHOLDS].tolist() == [10, 5, 8]
    assert cell[ONE_TWO].tolist() == [10, 5, 0]
    assert cell[OTHER].tolist() == [0, 0, 8]
    assert (square.loc["K1", ONE_TWO], square.loc["K1", OTHER]) == (15, 8)


def test_the_tenure_targets_are_the_integer_owners_and_renters_of_the_surroundings():
    tables = _integer_tables(_cells([(2, 1, 0)], households=[10.0], owners=[6.0]))
    assert tables["ZENSUS100m"].loc["C0", list(TENURE)].tolist() == [6, 0, 4, 0]


def test_exactly_one_side_carries_the_integer_cell_in_every_edge_case():
    """Ties, cells without a building count, and fractional households that round to 0 or up to 1."""
    rng = np.random.default_rng(3)
    n = 120
    households = rng.choice([0.0, 0.2, 0.5, 0.8, 1.4, 7.3, 24.6], n)
    cells = _cells([tuple(row) for row in rng.integers(0, 3, (n, 3))], households=households.tolist(),
                   squares=[f"K{i // 6}" for i in range(n)], owners=(households * rng.random(n)).tolist())
    flags, report = btt.one_two_family_surroundings(cells)
    out = _integer_tables(cells)["ZENSUS100m"]
    # The input holds the cases the test names.
    assert report["fallback_cells"] > 0
    assert ((out[HOUSEHOLDS] == 0) & (households > 0)).any() and ((out[HOUSEHOLDS] == 1) & (households < 1)).any()

    one_two = flags.to_numpy()
    np.testing.assert_array_equal(out[ONE_TWO], np.where(one_two, out[HOUSEHOLDS], 0))
    np.testing.assert_array_equal(out[OTHER], np.where(one_two, 0, out[HOUSEHOLDS]))
    # Owners and renters are the integers of the two plain controls, on the side of the building control.
    plain = mid.build_control_totals(
        cells, cells[["ZENSUS100m", "ZENSUS1km"]], [OWNERS, RENTERS])["ZENSUS100m"]
    for source, (on_one_two, on_other) in ((OWNERS, TENURE[:2]), (RENTERS, TENURE[2:])):
        integers = plain[f"{source}_ZENSUS100m"].to_numpy()
        np.testing.assert_array_equal(out[on_one_two], np.where(one_two, integers, 0))
        np.testing.assert_array_equal(out[on_other], np.where(one_two, 0, integers))


@pytest.mark.parametrize("one_two, other", [(3.0, 3.0), (0.0, 0.0)], ids=["both sides", "no side"])
def test_a_cell_without_exactly_one_side_is_refused_and_named(one_two, other):
    cells = pd.DataFrame({"ZENSUS100m": ["C0", "C1"], "ZENSUS1km": "K1", HOUSEHOLDS: [5.0, 3.0],
                          ONE_TWO: [5.0, one_two], OTHER: [0.0, other]})
    with pytest.raises(ValueError, match="C1"):
        mid.build_control_totals(cells, cells[["ZENSUS100m", "ZENSUS1km"]], [HOUSEHOLDS, ONE_TWO, OTHER],
                                 follow_cols={ONE_TWO: HOUSEHOLDS, OTHER: HOUSEHOLDS})


def test_an_absent_source_column_is_refused():
    cells = pd.DataFrame({"ZENSUS100m": ["C0"], "ZENSUS1km": "K1", ONE_TWO: [5.0], OTHER: [0.0]})
    with pytest.raises(ValueError, match="Insgesamt_Haushalte"):
        mid.build_control_totals(cells, cells[["ZENSUS100m", "ZENSUS1km"]], [ONE_TWO, OTHER],
                                 follow_cols={ONE_TWO: HOUSEHOLDS, OTHER: HOUSEHOLDS})


# --- the control list ------------------------------------------------------------------------------

def _controls(mode, **kwargs) -> pd.DataFrame:
    return controls_builder.build_controls_df(**{
        "controls_source": "catalog", "seed": "mid", "tiers": fixture.CONTROL_TIERS,
        "importance_profile": fixture.IMPORTANCE_PROFILE, "family_controls": "minor_child_1km",
        "building_type_control": mode, **kwargs})


def test_surroundings_mode_replaces_the_five_controls_by_six():
    controls = _controls("surroundings").set_index("control_field")
    plain = _controls("own_dwelling").set_index("control_field")
    added = controls.loc[~controls.index.isin(plain.index)]
    one_two, other = "(households.haustyp == 1)", "(households.haustyp.isin([2, 3, 4]))"
    owner, renter = "(households.H_MIETE == 2)", "(households.H_MIETE == 1)"
    assert added["expression"].to_dict() == {
        "building_type_surroundings_one_two_family_ZENSUS100m": one_two,
        "building_type_surroundings_other_ZENSUS100m": other,
        "EigentuemerHH_Tenure_surroundings_one_two_family_ZENSUS100m": f"{owner} & {one_two}",
        "EigentuemerHH_Tenure_surroundings_other_ZENSUS100m": f"{owner} & {other}",
        "MieterHH_Tenure_surroundings_one_two_family_ZENSUS100m": f"{renter} & {one_two}",
        "MieterHH_Tenure_surroundings_other_ZENSUS100m": f"{renter} & {other}"}
    assert set(added["importance"]) == {1000} and set(added["geography"]) == {"ZENSUS100m"}
    dropped = set(plain.index) - set(controls.index)
    assert dropped == {f"{name}_ZENSUS100m" for name in REPLACED}
    # Everything else is the same row in both modes.
    kept = plain.index.difference(sorted(dropped))
    assert_frame_equal(controls.loc[kept], plain.loc[kept])

    kwargs = {"controls_source": "catalog", "tiers": fixture.CONTROL_TIERS, "building_type_control": "surroundings"}
    assert not set(SIX) & {*controls_builder.build_source_columns(**kwargs), *controls_builder.build_aggregation_map(**kwargs)}


def test_own_dwelling_mode_is_the_control_list_without_the_keyword():
    without = controls_builder.build_controls_df(
        controls_source="catalog", seed="mid", tiers=fixture.CONTROL_TIERS,
        importance_profile=fixture.IMPORTANCE_PROFILE, family_controls="minor_child_1km")
    assert_frame_equal(_controls("own_dwelling"), without)
    assert REPLACED <= {field.removesuffix("_ZENSUS100m") for field in without["control_field"]}


def test_the_hand_edited_csv_cannot_carry_the_surroundings():
    with pytest.raises(ValueError, match="building_type_control"):
        _controls("surroundings", controls_source="csv", controls_path="unused.csv", family_controls="zensus_family5")
    with pytest.raises(ValueError, match="building_type_control"):
        control_spec.full_catalog(("tier2",), building_type_control="settlement")


def test_the_income_placement_reads_the_controls_populationsim_enforced():
    placement = stage._placement_income_catalog(
        fixture.CONTROL_TIERS, False, (), True, "minor_child_1km", False, building_type_control="surroundings")
    rendered = {f"{c.name}_{c.geography}" for c in placement}
    assert rendered == set(_controls("surroundings")["control_field"])


# --- the stage -------------------------------------------------------------------------------------

BUILDINGS = [(2, 6, 0), (9, 1, 0), (0, 1, 0), (0, 0, 0), (8, 3, 0), (1, 9, 0), (0, 0, 0), (8, 1, 0)]


class _Context:
    """``configure()`` / ``execute()`` double: answers the overridden keys, else the declared default."""

    def __init__(self, **overrides):
        self.overrides = overrides

    def config(self, key, default=None, **_):
        return self.overrides.get(key, default)

    def stage(self, *_, **__):
        return None


@pytest.mark.parametrize("overrides, named", [
    ({config_keys.KEY_BUILDING_TYPE_CONTROL: "settlement"}, [config_keys.KEY_BUILDING_TYPE_CONTROL]),
    ({config_keys.KEY_BUILDING_TYPE_CONTROL: "surroundings", config_keys.KEY_CONTROLS_SOURCE: "csv"},
     [config_keys.KEY_BUILDING_TYPE_CONTROL, config_keys.KEY_CONTROLS_SOURCE]),
    ({config_keys.KEY_BUILDING_TYPE_CONTROL: "surroundings", config_keys.KEY_CONTROLS_SOURCE: "catalog",
      config_keys.KEY_SOURCE: "entd"}, [config_keys.KEY_BUILDING_TYPE_CONTROL, config_keys.KEY_SOURCE]),
    ({config_keys.KEY_BUILDING_TYPE_CONTROL: "surroundings", config_keys.KEY_CONTROLS_SOURCE: "catalog",
      config_keys.KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE: False},
     [config_keys.KEY_BUILDING_TYPE_CONTROL, config_keys.KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE]),
], ids=["unknown value", "csv controls", "entd seed", "unresolved tenure"])
def test_configure_refuses_a_run_that_cannot_use_the_surroundings(overrides, named):
    with pytest.raises(ValueError) as caught:
        stage.configure(_Context(**overrides))
    assert all(key in str(caught.value) for key in named)


def test_configure_accepts_the_surroundings_with_the_catalog_and_the_mid_seed():
    stage.configure(_Context(**{config_keys.KEY_BUILDING_TYPE_CONTROL: "surroundings",
                                config_keys.KEY_CONTROLS_SOURCE: "catalog"}))


def _cell_file(tmp_path, drop=()) -> Path:
    cells = _set_buildings(fixture.make_cells(), BUILDINGS)
    path = tmp_path / "grid_100m.parquet"
    cells.drop(columns=["ZENSUS1km", *drop]).rename(columns={"ZENSUS100m": "GITTER_ID_100m"}).to_parquet(
        path, index=False)
    return path


def _load_columns(path, mode="surroundings"):
    return stage._resolve_cell_load_columns(
        _Context(), "catalog", "mid", fixture.CONTROL_TIERS, [], False, path, [], building_type_control=mode)


@pytest.mark.parametrize("missing", [BUILDING_COUNT_COLS["mfh"][1], DWELLING_COUNT_COLS["sonst"][0], RENTERS])
def test_a_cell_file_without_a_needed_column_is_refused_with_file_and_column(tmp_path, missing):
    path = _cell_file(tmp_path, drop=[missing])
    with pytest.raises(ValueError) as caught:
        _load_columns(path)
    assert missing in str(caught.value) and str(path) in str(caught.value)
    assert config_keys.KEY_BUILDING_TYPE_CONTROL in str(caught.value)


def test_own_dwelling_mode_neither_needs_nor_loads_the_building_counts(tmp_path):
    path = _cell_file(tmp_path, drop=[BUILDING_COUNT_COLS["mfh"][1]])
    load = _load_columns(path, "own_dwelling")
    assert not {c for cols in BUILDING_COUNT_COLS.values() for c in cols} & set(load)


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    """The cells of a surroundings run in the order of ``execute()``: load, aggregate, limit, targets."""
    path = _cell_file(tmp_path_factory.mktemp("cells"))
    load = _load_columns(path)
    assert set(FILE_COLUMNS) <= set(load) and not set(SIX) & set(load)
    cells = mid.load_control_cells(path, load)
    cells, rescale = stage._add_aggregated_control_columns(
        cells, "catalog", "mid", fixture.CONTROL_TIERS, building_type_targets_to_households=True,
        return_report=True, building_type_control="surroundings")
    assert rescale is None    # the own-dwelling rescale has nothing to do
    out, report = stage._add_surroundings_targets(cells)
    assert "KREIS" not in out.columns
    return out, report


def test_the_stage_targets_keep_the_owners_and_renters_of_every_cell(prepared):
    cells, report = prepared
    # Cell 3 takes its square (8, 3, 0), cell 6 its square (9, 10, 0).
    assert cells[ONE_TWO].gt(0).tolist() == [False, True, False, True, True, False, False, True]
    assert report["share_tiers"]["ZENSUS1km"]["cells"] == 2
    _, base_cols = stage._build_control_frame(
        "catalog", None, "mid", fixture.CONTROL_TIERS, False, [], fixture.IMPORTANCE_PROFILE,
        building_type_control="surroundings")
    table = mid.build_control_totals(cells, cells[["ZENSUS100m", "ZENSUS1km"]], base_cols,
                                     follow_cols=btt.surroundings_follow_columns(base_cols))["ZENSUS100m"]
    own_dwelling = fixture.build_control_tables()["ZENSUS100m"]
    for source, parts in ((OWNERS, TENURE[:2]), (RENTERS, TENURE[2:]), (HOUSEHOLDS, (ONE_TWO, OTHER))):
        assert_series_equal(table[[f"{p}_ZENSUS100m" for p in parts]].sum(axis=1),
                            own_dwelling[f"{source}_ZENSUS100m"], check_names=False)


def _run_one(folder):
    xwalk = pd.read_csv(Path(folder) / "data" / "geo_cross_walk.csv", dtype=str)
    (Path(folder) / "output").mkdir(parents=True, exist_ok=True)
    xwalk.assign(H_ID=1).to_csv(Path(folder) / "output" / "final_expanded_household_ids.csv", index=False)
    return popsim_batch.BatchResult(str(folder), "succeeded", "ok", 0.0)


# Both assemble_batch_folder call sites of run_popsim_mid must pass the source columns on.
@pytest.mark.parametrize("stratify", [False, True], ids=["plain", "stratified"])
def test_the_batch_tables_follow_the_integer_households(prepared, tmp_path, stratify):
    cells, _ = prepared
    controls_df, base_cols = stage._build_control_frame(
        "catalog", None, "mid", fixture.CONTROL_TIERS, False, [], fixture.IMPORTANCE_PROFILE,
        building_type_control="surroundings")
    households = pd.DataFrame({"H_ID": [1], "H_GR": 2, "RegioStaR7": 73})
    persons = pd.DataFrame({"H_ID": [1], "P_ID": [1], "HP_ALTER": [40], "HP_SEX": [1]})
    mid.run_popsim_mid(
        cells, base_cols, controls_df, households, persons, work_dir=tmp_path, settings_yaml="x: 1\n",
        logging_yaml="version: 1\n", max_cells=100, run_one=_run_one, num_workers=1,
        follow_cols=btt.surroundings_follow_columns(base_cols),
        **({"stratify_regiostar": True, "source": MidSource()} if stratify else {}))
    table = pd.read_csv(tmp_path / "batch_000" / "data" / "control_totals_ZENSUS100m.csv")
    # The owners and renters are sources, no controls: they do not reach the control table.
    assert not {f"{OWNERS}_ZENSUS100m", f"{RENTERS}_ZENSUS100m"} & set(table.columns)
    assert_series_equal(table[f"{ONE_TWO}_ZENSUS100m"] + table[f"{OTHER}_ZENSUS100m"],
                        table[f"{HOUSEHOLDS}_ZENSUS100m"], check_names=False)


# --- the later steps that read the control names ----------------------------------------------------

@pytest.fixture(scope="module")
def donors():
    """Synthetic seed: every tenure and building code, 40 households."""
    rng = np.random.default_rng(1)
    size = rng.integers(1, 5, 40)
    households = pd.DataFrame({"H_ID": range(40), "H_GR": size, "H_MIETE": rng.integers(1, 3, 40),
                               "haustyp": rng.integers(1, 5, 40), "H_GEW": 1.0, "hh_minor_class": "none"})
    persons = pd.DataFrame({"H_ID": np.repeat(np.arange(40), size), "HP_ALTER": rng.integers(0, 95, size.sum()),
                            "HP_SEX": rng.integers(1, 3, size.sum())})
    return households, persons


def test_the_swap_counts_the_surroundings_once(prepared, donors):
    cells, _ = prepared
    households, persons = donors
    surroundings = _controls("surroundings")
    household_swap.check_controls(surroundings)
    own_cells = stage._add_aggregated_control_columns(
        fixture.make_cells(), "catalog", "mid", fixture.CONTROL_TIERS, **fixture.AGGREGATE_KWARGS)
    # Eight households per cell, each living in the surroundings of its cell.
    one_two = households["haustyp"].eq(1)
    rng = np.random.default_rng(2)
    placed = np.concatenate([rng.choice(households.loc[one_two == flag, "H_ID"], 8) for flag in cells[ONE_TWO].gt(0)])
    cell = np.repeat(np.arange(len(cells)), 8)
    objectives = [household_swap.build_objective(controls, frame, households, persons, placed)
                  for controls, frame in ((surroundings, cells), (_controls("own_dwelling"), own_cells))]
    assert Counter(objectives[0].groups)["tenure"] == 2 and Counter(objectives[0].groups)["building"] == 2

    def tenure_part(objective):
        columns = [group == "tenure" for group in objective.groups]
        return household_swap.group_objective(
            objective.contributions[:, columns], cell, objective.targets[:, columns], objective.weights[columns])

    assert tenure_part(objectives[0]) == pytest.approx(tenure_part(objectives[1])) and tenure_part(objectives[0]) > 0


def test_the_seed_contract_holds_for_the_six_controls(prepared, donors):
    cells, _ = prepared
    households, persons = donors
    controls = _controls("surroundings")
    total = f"{HOUSEHOLDS}_ZENSUS100m_target"
    coverage = seed_contract.check_seed_coverage(households, persons, controls, total, mode="error").set_index("group")
    assert {"tenure", "building_type"} <= set(coverage.index)
    totals = seed_contract.check_household_group_totals(
        cells.assign(KREIS="k", hh_minor=0), controls, total, kreis_col="KREIS", mode="error")
    assert {"tenure", "building_type"} <= set(totals["group"])
    # A building code outside 1 to 4 lies in no surroundings: both groups refuse it.
    with pytest.raises(ValueError, match="tenure.*building_type"):
        seed_contract.check_seed_coverage(
            households.assign(haustyp=95), persons, controls, total, mode="error")


def test_the_cell_partitions_are_judged_on_the_columns_of_the_run():
    suffix = input_consistency.SUFFIX_100M
    cells = pd.DataFrame(0.0, index=["A", "B"], columns=[HOUSEHOLDS + suffix, *(name + suffix for name in SIX)])
    cells.loc["A", [HOUSEHOLDS + suffix, ONE_TWO + suffix, TENURE[0] + suffix, TENURE[2] + suffix]] = [5, 5, 3, 2]
    cells.loc["B", [HOUSEHOLDS + suffix, OTHER + suffix, TENURE[1] + suffix]] = [4, 3, 4]
    table = input_consistency.cell_contradictions(cells).set_index("check")
    assert (table.loc["tenure_partition", "cells"], table.loc["building_type_partition", "cells"]) == (0, 1)
    # One column of the set is gone: the check is named as skipped, never judged on the rest.
    partial = input_consistency.cell_contradictions(cells.drop(columns=OTHER + suffix))
    assert "building_type_partition" in partial.attrs["skipped"]
    assert "building_type_partition" not in set(partial["check"])
