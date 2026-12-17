"""KREIS person controls are apportioned to the batches by their OWN age universe (#658, Task A3).

All values are SYNTHETIC test data. Two Kreise: 03101 is split over both batches, 03158 lies in
batch B only. The batches differ in age structure and in household share, so a population share,
a household share and a universe share all give different numbers.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import control_spec, employment_level, folders
from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.popsim.mid import batch_folders
from braunschweig.popsim.mid import kreis_controls
from braunschweig.popsim.stage import controls_builder

ARS = "RegionalSchlussel_ARS"
HH = control_spec.HH_TOTAL_CENSUS_COLUMN
KREIS_TARGET = 100.0
EDU_TARGET = 40.0
ENTRY = {e.name: e for e in kac.REGISTRY}
# Persons aged 6-17 / 18 and over per 1 km parent (one 100 m cell each), and households.
#            parent  Kreis    batch  6-17  18+  households
_PARENTS = (("P1", "03101", "A", 30.0, 70.0, 10.0),
            ("P2", "03101", "B", 10.0, 90.0, 30.0),
            ("P3", "03158", "B", 20.0, 80.0, 40.0))
_INFANTS = {"P1": 2.0, "P2": 4.0, "P3": 6.0}
_YOUNG_ADULTS = 10.0


def _cells(young=None) -> pd.DataFrame:
    """One 100 m cell per parent; ``young`` overrides the 6-17 persons per parent."""
    rows = []
    for parent, kreis, _batch, edu, adult, households in _PARENTS:
        row = {"ZENSUS100m": f"c_{parent}", "ZENSUS1km": parent, ARS: kreis + "0000000",
               "POP_TOTAL_100m_adj": edu + adult, HH: households, "B_agg": 1.0}
        row.update({f"{sex}_AGE_{y}": 0.0 for sex in "MF" for y in range(0, 101)})
        row["M_AGE_10"] = (young or {}).get(parent, edu)
        infants = _INFANTS[parent]  # aged 3, so the 0-5 universe is not empty
        row["F_AGE_3"] = infants
        # Ten adults aged 25, so the 18-29 universe of the student entries is not empty either;
        # every universe from 14 or 18 upwards keeps the same persons.
        row["F_AGE_25"] = _YOUNG_ADULTS
        row["M_AGE_30"] = adult - infants - _YOUNG_ADULTS
        rows.append(row)
    return pd.DataFrame(rows)


def _universe_cells(cells=None):
    """Cells with the universe weight columns plus the mapping control -> weight column."""
    cells = _cells() if cells is None else cells
    entries = list(kac.REGISTRY)
    tier3 = [f"{c.name}_{c.geography}" for c in control_spec.tier3_controls()]
    universes = controls_builder.apportion_universes(entries, tier3)
    cells, column_of = controls_builder.add_universe_weight_columns(cells, universes)
    return cells, controls_builder.apportion_weight_columns(entries, tier3, column_of)


def _kreis_inputs():
    """Kreis census table, controls map and household names."""
    controls_map = controls_builder._kreis_controls_map(control_spec.tier3_controls())
    household_names: set[str] = set()
    for ctl in kac.REGISTRY:
        sub = controls_builder._kreis_controls_map(control_spec.attribute_kreis_controls([ctl]))
        controls_map.update(sub)
        if ctl.level == "household":
            household_names.update(sub)
    sources = sorted({c for cols in controls_map.values() for c in cols})
    table = pd.DataFrame({"ARS_kreis": ["03101", "03158"],
                          **{c: [KREIS_TARGET] * 2 for c in sources}})
    table["education_6_17_edu"] = EDU_TARGET
    # Four own-workplace cells within 100 employed workers with a work leg, 400 persons 14+.
    table["own_work_by_status_full_time_own"] = 60.
    table["own_work_by_status_part_time_own"] = 20.
    table["own_work_by_status_marginal_core_own"] = 10.
    for label in ("marginal_edge_own", "marginal_core_other", "marginal_edge_other"):
        table[f"own_work_by_status_{label}"] = 0.
    table["own_work_by_status_apprentice_own"] = 5.
    table["own_work_by_status_other"] = 305.
    return table, controls_map, household_names


def _full_target(control: str) -> float:
    """The Kreis target of a control: the row-sum of its census source columns of ``_kreis_inputs``."""
    table, controls_map, _household = _kreis_inputs()
    if control.startswith("own_work_by_status_"):
        expected = [60., 20., 5., 5., 215., 5., 45., 45.]
        return dict(zip(employment_level.OWN_WORK_COLUMNS, expected))[control]
    return sum(table.loc[0, c] for c in controls_map[control])


def _assemble(tmp_path, cells, mapping, inputs=None, **kwargs) -> dict[str, pd.DataFrame]:
    """Assemble batch A and B; return each batch's KREIS control table indexed by Kreis.

    ``inputs`` is ``(kreis table, controls map, household control names)``; default
    :func:`_kreis_inputs`.
    """
    table, controls_map, household_names = _kreis_inputs() if inputs is None else inputs
    full_xwalk = folders.build_geo_crosswalk(
        cells, id_col_100m="ZENSUS100m", parent_col="ZENSUS1km", ars_col=ARS,
        resolve_parent_kreis=True, kreis_weight_col="POP_TOTAL_100m_adj")
    pop = kreis_controls._kreis_pop_from_crosswalk(cells, full_xwalk)
    hh = kreis_controls._kreis_pop_from_crosswalk(cells, full_xwalk, weight_col=HH)
    by_col = {c: kreis_controls._kreis_pop_from_crosswalk(cells, full_xwalk, weight_col=c)
              for c in sorted(set(mapping.values()))}
    out = {}
    persons = pd.DataFrame({"H_ID": 1, "P_ID": range(1, 9), "HP_ALTER": 20,
                            "own_work_by_status": kac.OWN_WORK_BY_STATUS_CATEGORIES})
    for batch in ("A", "B"):
        parents = [p[0] for p in _PARENTS if p[2] == batch]
        subset = cells[cells["ZENSUS1km"].isin(parents)].copy()
        folder = tmp_path / batch
        batch_folders.assemble_batch_folder(
            folder, subset, ["B_agg"], pd.DataFrame({"a": [1]}),
            pd.DataFrame({"H_ID": [1]}), persons,
            settings_yaml="x: 1\n", logging_yaml="version: 1\n",
            kreis_table=table, kreis_controls_map=controls_map,
            kreis_total_pop=pop, kreis_total_hh=hh, household_control_names=household_names,
            apportion_weight_col_by_control=mapping, kreis_totals_by_weight_col=by_col,
            **kwargs)
        frame = pd.read_csv(folder / "data" / "control_totals_KREIS.csv", dtype={"KREIS": str})
        out[batch] = frame.set_index("KREIS")
    return out


def test_universe_weight_columns_sum_the_right_years():
    cells = pd.DataFrame({f"{s}_AGE_{y}": [0.0] for s in "MF" for y in range(0, 101)})
    cells["M_AGE_3"], cells["F_AGE_10"], cells["M_AGE_30"] = 2.0, 1.5, 4.0
    universes = [(0, 5), (6, 17), (18, None), (14, None)]
    out, column_of = controls_builder.add_universe_weight_columns(cells, universes)
    assert [float(out[column_of[u]].iloc[0]) for u in universes] == [2.0, 1.5, 4.0, 4.0]
    assert len(set(column_of.values())) == len(universes)
    with pytest.raises(RuntimeError, match="M_AGE_30"):
        controls_builder.add_universe_weight_columns(cells.drop(columns=["M_AGE_30"]), [(18, None)])


def test_person_control_follows_its_own_universe(tmp_path):
    cells, mapping = _universe_cells()
    tables = _assemble(tmp_path, cells, mapping)
    # education 6-17: batch A holds 30 of the 40 persons aged 6-17 of Kreis 03101, B holds 10.
    assert tables["A"].loc["03101", "education_6_17_edu_KREIS"] == pytest.approx(30.0)
    assert tables["B"].loc["03101", "education_6_17_edu_KREIS"] == pytest.approx(10.0)
    # trip_class has no age universe: it keeps the population share (100 of 200 persons each).
    assert tables["A"].loc["03101", "trip_class_0_KREIS"] == pytest.approx(50.0)
    assert tables["B"].loc["03101", "trip_class_0_KREIS"] == pytest.approx(50.0)
    # a Tier-3 control follows the 15+ universe (aged 25 or 30: 68 persons in A, 86 in B of Kreis 03101)
    assert tables["A"].loc["03101", "employed_KREIS"] == pytest.approx(100.0 * 68 / 154)
    own = [60., 20., 5., 5., 215., 5., 45., 45.]
    for batch, adult_population in (("A", 68), ("B", 86)):
        row = tables[batch].loc["03101", list(employment_level.OWN_WORK_COLUMNS)]
        assert row.tolist() == pytest.approx([n * adult_population / 154 for n in own])


def test_parts_sum_to_the_kreis_target(tmp_path):
    cells, mapping = _universe_cells()
    tables = _assemble(tmp_path, cells, mapping)
    summed = tables["A"].add(tables["B"], fill_value=0.0)
    for control in summed.columns:
        assert np.allclose(summed.loc["03101", control], _full_target(control),
                           atol=1e-9, rtol=0.0), control


def test_single_batch_kreis_keeps_the_full_target(tmp_path):
    cells, mapping = _universe_cells()
    tables = _assemble(tmp_path, cells, mapping)
    for control in tables["B"].columns:
        assert tables["B"].loc["03158", control] == pytest.approx(_full_target(control)), control


def test_empty_region_universe_gives_zero_and_names_the_kreis_per_batch_at_debug(tmp_path, caplog):
    # Kreis 03101 has nobody aged 6-17 at all (region total 0): its target vanishes in both batches.
    # Per batch the line is DEBUG (the once-per-run WARNING is log_empty_region_universes, tested
    # through run_popsim_mid below), so a many-batch run does not repeat it.
    caplog.set_level(logging.DEBUG, logger=batch_folders.logger.name)
    cells, mapping = _universe_cells(_cells(young={"P1": 0.0, "P2": 0.0}))
    tables = _assemble(tmp_path, cells, mapping)
    for batch in ("A", "B"):
        value = tables[batch].loc["03101", "education_6_17_edu_KREIS"]
        assert np.isfinite(value) and value == 0.0
        assert not tables[batch].isna().any().any()
    messages = [r for r in caplog.records if "region total of 0" in r.getMessage()]
    assert messages and all(r.levelno == logging.DEBUG for r in messages)
    assert any("03101" in r.getMessage() for r in messages)
    # the other Kreis of batch B is unaffected
    assert tables["B"].loc["03158", "education_6_17_edu_KREIS"] == pytest.approx(EDU_TARGET)


def test_empty_part_gives_zero_and_is_counted(tmp_path, caplog):
    # Batch A holds nobody aged 6-17 of Kreis 03101, batch B all of them (10 persons).
    caplog.set_level(logging.INFO, logger=batch_folders.logger.name)
    cells, mapping = _universe_cells(_cells(young={"P1": 0.0}))
    tables = _assemble(tmp_path, cells, mapping)
    assert tables["A"].loc["03101", "education_6_17_edu_KREIS"] == 0.0
    assert tables["B"].loc["03101", "education_6_17_edu_KREIS"] == pytest.approx(EDU_TARGET)
    # batch A: one empty part (the 6-17 universe) among its parts, counted in the rate line
    rate_lines = [r.getMessage() for r in caplog.records if "empty_part" in r.getMessage()]
    assert any("fallback 1 (" in m for m in rate_lines)
    assert not any(r.levelno == logging.WARNING and "region total of 0" in r.getMessage()
                   for r in caplog.records)


def test_empty_region_universes_are_reported_with_the_dropped_target():
    table, controls_map, _household = _kreis_inputs()
    mapping = {"education_6_17_edu_KREIS": "W", "education_6_17_noedu_KREIS": "W"}
    dropped = batch_folders.log_empty_region_universes(
        {"W": {"03101": 0.0, "03158": 12.0}}, mapping, table, controls_map)
    assert dropped == {"W": {"03101": EDU_TARGET + KREIS_TARGET}}


def test_assemble_rejects_a_universe_map_without_tier3(tmp_path):
    cells, _mapping = _universe_cells()
    with pytest.raises(ValueError, match="Tier-3"):
        batch_folders.assemble_batch_folder(
            tmp_path / "x", cells, ["B_agg"], pd.DataFrame({"a": [1]}),
            pd.DataFrame({"H_ID": [1]}), pd.DataFrame({"H_ID": [1], "P_ID": [1]}),
            settings_yaml="x: 1\n", logging_yaml="version: 1\n",
            apportion_weight_col_by_control={"employed_KREIS": "W"},
            kreis_totals_by_weight_col={"W": {"03101": 1.0}})


def test_household_controls_keep_the_household_share(tmp_path):
    cells, mapping = _universe_cells()
    tables = _assemble(tmp_path, cells, mapping)
    # households of Kreis 03101: 10 in A, 30 in B (population share would be 0.5 / 0.5)
    assert tables["A"].loc["03101", "number_of_cars_0_KREIS"] == pytest.approx(25.0)
    assert tables["B"].loc["03101", "number_of_cars_0_KREIS"] == pytest.approx(75.0)
    assert "number_of_cars_0_KREIS" not in mapping


# ---------------------------------------------------------------------------
# run_popsim_mid: universe weight columns reach every batch folder (plain and stratified path)
# ---------------------------------------------------------------------------

def _run_inputs(universe_weights=(30.0, 10.0)):
    """Two 1 km parents of one Kreis (population 60 / 40), forced into two batches."""
    cells = pd.DataFrame({
        "ZENSUS100m": ["pA_c1", "pB_c1"], "ZENSUS1km": ["pA", "pB"], "STAAT": 1, "WELT": 1,
        ARS: ["031010000000", "031010000000"], "POP_TOTAL_100m_adj": [60.0, 40.0],
        "POP": [60.0, 40.0], "W": list(universe_weights)})
    controls_df = pd.DataFrame(
        {"target": ["POP_ZENSUS100m_target"], "geography": ["ZENSUS100m"],
         "seed_table": ["persons"], "importance": [1000],
         "control_field": ["POP_ZENSUS100m"], "expression": ["(persons.P_GEW > 0)"]})
    seeds = (pd.DataFrame({"H_ID": [1], "H_GEW": [2.0], "STAAT": [1]}),
             pd.DataFrame({"H_ID": [1], "P_ID": [1], "STAAT": [1]}))
    kreis = dict(kreis_table=pd.DataFrame({"ARS_kreis": ["03101"], "E11": [1000.0]}),
                 kreis_controls_map={"employed": ("E11",)})
    return cells, controls_df, seeds, kreis


def _run(tmp_path, *, mapping, stratify=False, universe_weights=(30.0, 10.0), with_kreis=True,
         recorder=None):
    """Run run_popsim_mid with a fake PopulationSim; return (employed target per batch, calls)."""
    cells, controls_df, (seed_hh, seed_p), kreis = _run_inputs(universe_weights)
    targets: list[float] = []

    def fake_run_one(folder):
        from braunschweig.popsim import batch as b
        df = pd.read_csv(Path(folder) / "data" / "control_totals_KREIS.csv", dtype={"KREIS": str})
        targets.append(float(df.set_index("KREIS")["employed"]["03101"]))
        xwalk = pd.read_csv(Path(folder) / "data" / "geo_cross_walk.csv", dtype=str)
        out_dir = Path(folder) / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        xwalk.assign(H_ID=1).to_csv(out_dir / "final_expanded_household_ids.csv", index=False)
        return b.BatchResult(str(folder), "succeeded", "ok", 0.0)

    extra = dict(source=object(), stratify_regiostar=True) if stratify else {}
    batch_folders.run_popsim_mid(
        cells, ["POP"], controls_df, seed_hh, seed_p, work_dir=tmp_path,
        settings_yaml="x: 1\n", logging_yaml="version: 1\n", max_cells=1,
        run_one=fake_run_one, num_workers=1, apportion_weight_col_by_control=mapping,
        consistency_recorder=recorder, **(kreis if with_kreis else {}), **extra)
    return targets


@pytest.mark.parametrize("stratify", [False, True])
def test_run_popsim_mid_hands_the_universe_weights_to_every_batch(tmp_path, monkeypatch, stratify):
    calls: list[dict] = []
    original = batch_folders.assemble_batch_folder

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(batch_folders, "assemble_batch_folder", spy)
    # stratified path: one stratum per 1 km parent; the donor seed is passed through unchanged
    monkeypatch.setattr(batch_folders, "dominant_stratum_for_1km",
                        lambda cells, source: ({"pA": "s1", "pB": "s2"}, 0.0))
    monkeypatch.setattr(batch_folders, "filter_seed_to_stratum",
                        lambda hh, p, stratum, source: (hh, p))
    targets = _run(tmp_path, mapping={"employed": "W"}, stratify=stratify)
    assert len(calls) == 2
    for kwargs in calls:
        assert kwargs["apportion_weight_col_by_control"] == {"employed": "W"}
        assert kwargs["kreis_totals_by_weight_col"] == {"W": {"03101": 40.0}}
    # own-universe shares 30/40 and 10/40 (the population shares 0.6 / 0.4 would give 600 / 400)
    assert sorted(targets) == pytest.approx([250.0, 750.0])


def test_run_popsim_mid_without_a_universe_map_keeps_the_population_share(tmp_path):
    assert sorted(_run(tmp_path, mapping=None)) == pytest.approx([400.0, 600.0])


def test_run_popsim_mid_rejects_an_absent_universe_column(tmp_path):
    with pytest.raises(ValueError, match="absent"):
        _run(tmp_path, mapping={"employed": "NOT_A_COLUMN"})


def test_run_popsim_mid_rejects_a_universe_map_without_tier3(tmp_path):
    with pytest.raises(ValueError, match="Tier-3"):
        _run(tmp_path, mapping={"employed": "W"}, with_kreis=False)


def test_run_popsim_mid_warns_once_for_a_universe_empty_in_the_whole_region(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=batch_folders.logger.name)
    targets = _run(tmp_path, mapping={"employed": "W"}, universe_weights=(0.0, 0.0))
    assert targets == [0.0, 0.0]
    warnings = [r.getMessage() for r in caplog.records
                if r.levelno == logging.WARNING and "1000.0" in r.getMessage()]
    assert len(warnings) == 1 and "03101" in warnings[0]


def test_run_popsim_mid_reports_the_empty_region_counts_and_the_dropped_target(tmp_path):
    from braunschweig.popsim.input_consistency_guard import ConsistencyRecorder
    recorder = ConsistencyRecorder(
        tmp_path / "ic.csv", check_grid_pairs=False, check_age_pairs=False,
        age_tolerance=0.05, min_persons=1000)
    _run(tmp_path, mapping={"employed": "W"}, universe_weights=(0.0, 0.0), recorder=recorder)
    section = recorder.report()["universe_apportionment"]
    # one Kreis with an empty universe, seen in both batches; its whole target is dropped once
    assert section["empty_regions"] == 2
    assert section["dropped_target_mass_by_universe_column"]["W"]["by_kreis"] == {"03101": 1000.0}


# ---------------------------------------------------------------------------
# The student entries of design A3 (ADR-0211), end to end through the stage's KREIS derivation
# ---------------------------------------------------------------------------

_DATA_ROOT = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
_REGION = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
# Persons per 1 km parent (one 100 m cell each) at the ages 3, 10, 20 and 40, and households.
# Sized so the committed student level (about 12,400 students in 03101, 2,600 in 03103) fits:
# batch A holds 3/4 of the persons aged 18 to 29 of Kreis 03101 but only 1/3 of those aged 30
# or older, and a population share of 74/171, so the three splits give three different numbers.
# P3 lies in Wolfsburg (03103), which SrV does not survey: its other-adult share and its season
# ticket take the SrV value of the region (A21), which the stage report counts.
_STUDENT_PARENTS = {"P1": ("03101", 1000.0, 3000.0, 30000.0, 40000.0, 30000.0),
                    "P2": ("03101", 2000.0, 5000.0, 10000.0, 80000.0, 40000.0),
                    "P3": ("03103", 1500.0, 6000.0, 8000.0, 60000.0, 30000.0)}
_PRE_STUDENT_ENTRIES = [
    "economic_status", "number_of_cars", "number_of_bicycles", "has_ebike", "trip_class",
    "employment_status", "pt_ticket_group4", "leisure_participation", "escort_participation",
    "work_by_employment", "education_0_5", "education_6_17", "education_18plus"]
_STUDENT_SWITCHES_OFF = {
    "braunschweig.population.popsim.student_education_kreis_control": "off",
    "braunschweig.population.popsim.student_work_leg_kreis_control": "off",
    "braunschweig.population.popsim.student_season_ticket_kreis_control": "off"}


def _student_cells(parents=tuple(_STUDENT_PARENTS)) -> pd.DataFrame:
    bands = controls_builder.person_band_census_columns(fine_teen_age_bands=False)
    rows = []
    for parent in parents:
        kreis, age3, age10, age20, age40, households = _STUDENT_PARENTS[parent]
        row = {"ZENSUS100m": f"c_{parent}", "ZENSUS1km": parent, ARS: kreis + "0000000",
               "POP_TOTAL_100m_adj": age3 + age10 + age20 + age40, HH: households, "B_agg": 1.0}
        row.update({f"{sex}_AGE_{y}": 0.0 for sex in "MF" for y in range(0, 101)})
        row.update({"F_AGE_3": age3, "M_AGE_10": age10, "M_AGE_20": age20, "F_AGE_40": age40})
        row.update({band: 0.0 for band in bands})
        row[bands[0]] = row["POP_TOTAL_100m_adj"]
        rows.append(row)
    return pd.DataFrame(rows)


def _derive(tmp_path, overrides=None, *, run_kreise=_REGION, parents=tuple(_STUDENT_PARENTS),
            entries=None):
    """Run the stage's KREIS target derivation on the default switches (plus ``overrides``), or on
    the given ``entries``, for a run over ``run_kreise`` whose cells are those of ``parents``."""
    from types import SimpleNamespace

    from braunschweig.popsim import stage
    from tests.stage_context import KreisToggleContext

    active = (stage.active_kreis_entries(KreisToggleContext(overrides), "mid")
              if entries is None else entries)
    values = {"data_path": str(_DATA_ROOT), stage.KEY_KREISE: list(run_kreise),
              stage.KEY_STUDENT_HOME_AREA_KREISE: stage.DEFAULT_STUDENT_HOME_AREA_KREISE,
              stage.KEY_STUDENT_EDUCATION_ROLE_MIX_PATH: stage.DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH}
    tmp_path.mkdir(parents=True, exist_ok=True)
    context = SimpleNamespace(config=lambda key: values[key], path=lambda: str(tmp_path))
    household_names: set[str] = set()
    table, controls_map = stage._derive_kreis_attribute_control_targets(
        context, _student_cells(parents), active, 0.0, None, None, household_names, False)
    return active, table, controls_map, household_names


def _student_report(tmp_path):
    from braunschweig.popsim import stage
    report = json.loads((tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text(encoding="utf-8"))
    return report[stage.STUDENT_TARGETS_REPORT_KEY]


def test_student_entries_are_split_by_their_own_age_universe(tmp_path):
    """Production-like entry set: the student counts are built once from the level table, the
    stage writes them in long form, and each entry's Kreis target is split over the batch parts
    by the persons of ITS age universe (ADR-0203), never by the population or the 18+ share."""
    from braunschweig.popsim import stage

    active, table, controls_map, household_names = _derive(tmp_path)
    names = [entry.name for entry in active]
    assert "education_18plus" not in names
    assert set(kac.STUDENT_ENTRY_NAMES) <= set(names)
    table = table.set_index("ARS_kreis")
    # The default role split (ADR-0228): the 18-to-29 entry carries its eight role categories.
    active_entry = {entry.name: entry for entry in active}
    assert active_entry[kac.STUDENT_EDUCATION_18_29] == kac.STUDENT_EDUCATION_18_29_ROLE_ENTRY

    # The stage's own output: one row per Kreis, entry and category, equal to the Kreis table,
    # each entry's row summing to its universe; the Wolfsburg substitutions are reported.
    written = pd.read_csv(tmp_path / stage.STUDENT_TARGETS_FILE, dtype={"ars5": str})
    student_columns = [f"{e}_{c}" for e in sorted(kac.STUDENT_ENTRY_NAMES)
                       for c in (label for label, _ in active_entry[e].categories)]
    assert len(written) == 2 * len(student_columns)
    for row in written.itertuples(index=False):
        assert table.loc[row.ars5, f"{row.control}_{row.category}"] == row.target_persons
    universe = written.groupby(["ars5", "control"]).agg(
        target=("target_persons", "sum"), universe=("universe_persons", "first"))
    assert (universe["target"] == universe["universe"]).all()
    assert universe.loc[("03101", kac.STUDENT_EDUCATION_18_29), "universe"] == 40000
    assert universe.loc[("03101", kac.STUDENT_EDUCATION_30PLUS), "universe"] == 120000
    # Wolfsburg: its other-adult share and its season ticket are the region value (2 of the 4
    # (Kreis, quantity) cells of the two Kreise).
    section = _student_report(tmp_path)
    assert (section["region_value_substitutions"], section["region_value_cells"],
            section["kreise"]) == (2, 4, 2)

    # The batch split, through the stage's own universe map.
    settings = stage.KreisConsistencySettings("universe", True, "zensus", 0.05, 1000)
    cells = settings.prepare_cells(_student_cells(), active, [])
    mapping = settings.apportion_map
    young = mapping["student_education_18_29_student_edu_KREIS"]
    old = mapping["student_education_30plus_student_KREIS"]
    assert young != old
    for entry in kac.STUDENT_ENTRY_NAMES:
        for label, _ in active_entry[entry].categories:
            assert mapping[f"{entry}_{label}_KREIS"] == (old if entry == kac.STUDENT_EDUCATION_30PLUS
                                                         else young)
    parts = _assemble(tmp_path / "batches", cells, mapping,
                      inputs=(table.reset_index(), controls_map, household_names))
    for column, share_a in (("student_education_18_29_student_edu", 30000 / 40000),
                            ("student_work_leg_student_work", 30000 / 40000),
                            ("student_season_ticket_student_flatrate", 30000 / 40000),
                            ("student_education_30plus_student", 40000 / 120000)):
        target = float(table.loc["03101", column])
        assert target > 0, column
        assert parts["A"].loc["03101", f"{column}_KREIS"] == pytest.approx(target * share_a), column
        assert parts["B"].loc["03101", f"{column}_KREIS"] == pytest.approx(
            target * (1 - share_a)), column
        assert parts["B"].loc["03103", f"{column}_KREIS"] == pytest.approx(
            float(table.loc["03103", column])), column


@pytest.mark.parametrize("run_kreise, parents, substitutions", [
    (("03101",), ("P1", "P2"), 0),   # the one-Kreis overlays (configs/overlays/test.yml and others)
    (("03103",), ("P3",), 2),        # a Wolfsburg-only run: no home area at all
])
def test_a_run_over_fewer_kreise_keeps_the_default_home_areas(tmp_path, run_kreise, parents,
                                                               substitutions):
    """The home areas are checked against the study region (the Kreise of the level table), so a
    run over one Kreis builds the student targets of that Kreis only, with the default areas."""
    from braunschweig.popsim import stage

    _active, table, _map, _names = _derive(tmp_path, run_kreise=run_kreise, parents=parents)
    assert list(table["ARS_kreis"]) == list(run_kreise)
    written = pd.read_csv(tmp_path / stage.STUDENT_TARGETS_FILE, dtype={"ars5": str})
    assert set(written["ars5"]) == set(run_kreise)
    section = _student_report(tmp_path)
    assert (section["kreise"], section["region_value_substitutions"]) == (1, substitutions)


def test_student_switches_off_reproduce_todays_stage_tables(tmp_path):
    """All three student switches off: today's entry set (education_18plus included), the same
    Kreis table VALUES and the same controls as the derivation on the pre-A3 entry list, and no
    student output or report entry. (The seed columns of the OFF path: Task 5's
    test_student_seed_columns_are_absent_when_no_student_entry_is_active.)"""
    from braunschweig.popsim import stage

    # Disable the controls added after A3 to recover the pre-A3 set.
    active, table, controls_map, household = _derive(
        tmp_path / "off",
        {**_STUDENT_SWITCHES_OFF, stage.KEY_WORK_TIME_CLASS_CONTROL: "off",
         stage.KEY_OWN_WORK_BY_STATUS_CONTROL: "off"})
    assert [entry.name for entry in active] == _PRE_STUDENT_ENTRIES
    assert not (tmp_path / "off" / stage.STUDENT_TARGETS_FILE).exists()
    assert not (tmp_path / "off" / stage.CENSUS_FILTERED_REPORT_FILE).exists()

    pre_a3 = [ENTRY[name] for name in _PRE_STUDENT_ENTRIES]
    _entries, today, today_map, today_household = _derive(tmp_path / "today", entries=pre_a3)
    pd.testing.assert_frame_equal(table, today)
    assert (controls_map, household) == (today_map, today_household)
    assert not [column for column in table.columns if column.startswith("student_")]

    def controls(names):
        return stage._build_control_frame(
            "catalog", None, "mid", ("tier0", "tier1", "tier2", "tier3"), True, names, "uniform",
            fine_teen_age_bands=True, ownership_grid_on=True)
    off_controls, off_base = controls(tuple(entry.name for entry in active))
    today_controls, today_base = controls(tuple(_PRE_STUDENT_ENTRIES))
    pd.testing.assert_frame_equal(off_controls, today_controls)
    assert off_base == today_base


#: The student outputs of the default switches of the code BEFORE the role split (commit 60a7a14b), for
#: the fixture of :func:`_derive`: SHA-256 of the LF CSV text (values, not dtypes, so a Windows int32
#: and a Linux int64 column give one digest) of the student columns of the Kreis table, of the written
#: student targets file and of the student rows of the rendered controls, plus the report section.
#: Regenerate only for a deliberate change of the committed level or SrV tables: run the same three
#: renderings on a detached checkout of the code before the split (ADR-0228).
#: Re-rendered at 60a7a14b with the corrected SrV inputs of ADR-0253 on 2026-12-15.
_PRE_SPLIT_STUDENT_DIGESTS = {
    "kreis_student_columns": "70d91b31adf4217f82603bf491344107bd8a4a70cc88373246abf71bdfe98f24",
    "targets_file": "04d20418a39279fda1ef0223b84287daeb261664d670f3d56f752da61b1e4f7d",
    "controls_student_rows": "47f39f6aa53a083545661268ace898697dfac805e93b458f46eb2cb9779226c1",
}
_PRE_SPLIT_STUDENT_REPORT = {
    "entries": ["student_education_18_29", "student_education_30plus", "student_work_leg",
                "student_season_ticket"],
    "kreise": 2, "level_table": "braunschweig/popsim/student_level_table.csv", "region_value_cells": 4,
    "region_value_rate": 0.5, "region_value_substitutions": 2, "students_count": 14891}


def test_role_split_off_is_byte_identical(tmp_path):
    """The role split off (ADR-0228): every active entry is the registered one, and the student
    columns of the Kreis table, the written student targets, the student rows of the rendered
    controls and the report section equal those of the code before the split (pinned digests); the
    controls rendered from the active entries equal those rendered from their names. (The seed
    columns of the off path: test_seed_labels_by_role_and_education_day.)"""
    import hashlib

    from braunschweig.popsim import stage

    def sha(text):
        return hashlib.sha256(text if isinstance(text, bytes) else text.encode("utf-8")).hexdigest()

    active, table, _map, _household = _derive(
        tmp_path / "off", {stage.KEY_STUDENT_EDUCATION_ROLE_SPLIT: False})
    assert all(any(entry is registered for registered in kac.REGISTRY) for entry in active)

    def controls(entries):
        return stage._build_control_frame(
            "catalog", None, "mid", ("tier0", "tier1", "tier2", "tier3"), True, entries, "uniform",
            fine_teen_age_bands=True, ownership_grid_on=True)
    off_controls, off_base = controls(active)
    student_columns = ["ARS_kreis"] + [c for c in table.columns if c.startswith("student_")]
    rendered = {
        "kreis_student_columns": table[student_columns].to_csv(index=False, lineterminator="\n"),
        "targets_file": (tmp_path / "off" / stage.STUDENT_TARGETS_FILE).read_bytes(),
        "controls_student_rows": off_controls[off_controls["control_field"].str.startswith("student_")]
        .to_csv(index=False, lineterminator="\n"),
    }
    for name, digest in _PRE_SPLIT_STUDENT_DIGESTS.items():
        assert sha(rendered[name]) == digest, (name, rendered[name])
    report = {k: v for k, v in _student_report(tmp_path / "off").items() if k != "table"}
    assert report == _PRE_SPLIT_STUDENT_REPORT

    names_controls, names_base = controls(tuple(entry.name for entry in active))
    pd.testing.assert_frame_equal(off_controls, names_controls)
    assert off_base == names_base
    # The switch on (the default) renders the eight cells of the role variant instead of the four.
    from tests.stage_context import KreisToggleContext
    on_controls, _ = controls(stage.active_kreis_entries(KreisToggleContext(), "mid"))
    young = [field for field in on_controls["control_field"]
             if field.startswith(kac.STUDENT_EDUCATION_18_29 + "_")]
    assert young == [f"{kac.STUDENT_EDUCATION_18_29}_{label}_KREIS"
                     for label in kac.STUDENT_EDUCATION_18_29_ROLE_CATEGORIES]
