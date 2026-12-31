"""Vocational degree class of every person from 15 (issue #927, key ``seed_resolve_vocational_degree``).

MiD ``bildung2`` codes 4 (another degree), 9 and 206 (no answer, proxy) are in no vocational control, so the
seed counts fewer persons than the census target. With the key on every donor person from 15 gets a class once,
and the Kreis targets are scaled to all persons from 15. Tiny synthetic data only.
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from braunschweig.analysis.popsim_batch_diagnostics import coverage
from braunschweig.popsim import attributes, control_spec, input_consistency, input_consistency_guard, mid
from braunschweig.popsim import sources, stage
from braunschweig.popsim.stage import config_keys, controls_builder

VOCATIONAL = ("beruflabschluss_none", "beruflabschluss_vocational", "beruflabschluss_tertiary")


def _donors(rows):
    """Persons and households from ``(age, bildung2, bildung1, P_TAET, household weight)`` rows."""
    ids = [f"h{i}" for i in range(len(rows))]
    persons = pd.DataFrame(rows, columns=["HP_ALTER", "bildung2", "bildung1", "P_TAET", "weight"])
    persons.insert(0, "H_ID", ids)
    households = pd.DataFrame({"H_ID": ids, "H_GEW": persons.pop("weight")})
    return persons, households


def _resolve(persons, households, seed=3):
    return attributes.resolve_vocational_degree(persons, households, rng=np.random.RandomState(seed))


# --- the codes --------------------------------------------------------------------------------------

def test_every_person_from_15_gets_a_class_and_the_raw_code_stays():
    persons, households = _donors([
        (40, 4, 2, 1, 1.0),    # another degree -> counts as vocational
        (42, 206, 3, 1, 1.0),  # proxy, one donor of the same band, school degree and activity
        (45, 5, 3, 2, 1.0),    # that donor
        (44, 2, 4, 1, 1.0),    # same band, other school degree
        (22, 9, 3, 10, 1.0),   # student without a donor of the same school degree and activity
        (23, 2, 4, 1, 1.0),    # the only donor of the band 20-24
        (14, 206, 1, 9, 1.0),  # under 15: unchanged
        (30, 402, 3, 1, 1.0),  # "not asked, child" on a person from 15: drawn and counted
        (35, 3, 3, 1, 1.0),    # its donor
    ])
    out, report = _resolve(persons, households)
    assert out["bildung2"].tolist() == [1, 5, 5, 2, 2, 2, 206, 3, 3]
    assert out["bildung2_raw"].tolist() == [4, 206, 5, 2, 9, 2, 206, 402, 3]
    assert persons["bildung2"].tolist()[0] == 4    # the input frame is not mutated
    assert report["persons_total"] == 9 and report["persons_from_15"] == 8
    assert report["reported"] == 4 and report["recoded_other_degree"] == 1
    assert report["drawn_by_raw_code"] == {"9": 1, "206": 1, "402": 1}
    assert report["drawn_per_tier"] == {"age_band+bildung1+activity": 2, "age_band": 1, "all": 0}
    again, _ = _resolve(persons, households)
    assert_frame_equal(out, again)


@pytest.mark.parametrize("code", [7, np.nan])
def test_an_unknown_code_raises(code):
    persons, households = _donors([(40, 1, 3, 1, 1.0), (40, code, 3, 1, 1.0)])
    with pytest.raises(ValueError, match="bildung2"):
        _resolve(persons, households)


def test_the_draw_follows_the_household_weight():
    persons, households = _donors([(40, 1, 3, 1, 3.0), (40, 5, 3, 1, 1.0)] + [(40, 9, 3, 1, 1.0)] * 4000)
    out, _ = _resolve(persons, households)
    assert (out["bildung2"].iloc[2:] == 1).mean() == pytest.approx(0.75, abs=0.03)


# --- the targets ------------------------------------------------------------------------------------

def _degree_table(rows):
    return pd.DataFrame(rows, columns=["ARS_kreis", "a", "b", "c", "other"])


def test_the_columns_are_scaled_to_the_persons_of_each_kreis():
    table = _degree_table([("03101", 100000, 100000, 16510, 7)])
    scaled, report = mid.scale_columns_to_persons(table, ["a", "b", "c"], {"03101": 221400.0})
    assert report["factor_by_kreis"]["03101"] == pytest.approx(1.0226, abs=1e-4)
    assert scaled[["a", "b", "c"]].sum(axis=1).iloc[0] == pytest.approx(221400.0)
    assert scaled["other"].iloc[0] == 7 and table["a"].iloc[0] == 100000


@pytest.mark.parametrize("rows, persons, named", [
    ([("03101", 100, 0, 0, 0)], {"03101": 100.0, "03102": 50.0}, "03102"),
    ([("03101", 100, 0, 0, 0), ("03103", 100, 0, 0, 0)], {"03101": 100.0}, "03103"),
    ([("03101", 100, 0, 0, 0)], {"03101": 120.0}, "03101"),
    ([("03101", 100, np.nan, 0, 0)], {"03101": 100.0}, "03101"),
], ids=["no degree row", "no persons", "factor 1.2", "missing value"])
def test_a_kreis_that_cannot_be_scaled_raises_and_is_named(rows, persons, named):
    with pytest.raises(ValueError, match=named):
        mid.scale_columns_to_persons(_degree_table(rows), ["a", "b", "c"], persons)


def _age_cells(persons_per_year):
    """Two cells of one 1 km square with ``persons_per_year`` men of every single year of age."""
    ages = {f"{sex}_AGE_{year}": persons_per_year if sex == "M" else 0.0
            for sex in ("M", "F") for year in range(0, controls_builder.SINGLE_YEAR_MAX_AGE + 1)}
    return pd.DataFrame({
        "ZENSUS100m": ["a", "b"], "ZENSUS1km": ["k", "k"], mid._ARS_COLUMN: ["031010000000"] * 2,
        "POP_TOTAL_100m_adj": [10.0, 10.0], **ages})


def test_the_stage_scales_the_vocational_columns_only_with_the_key_on(tmp_path):
    columns = control_spec.vocational_census_columns()
    table = pd.DataFrame({"ARS_kreis": ["03101"], **{c: [22.0] for c in columns}, "ERWERBSTAT_KURZ_STP__11": [99.0]})
    context = SimpleNamespace(path=lambda: str(tmp_path))
    cells = _age_cells(1.0)    # 2 cells x 86 years from 15 = 172 persons; the eight columns sum to 176
    off = stage._scale_vocational_targets_to_persons_from_15(context, cells, table, enabled=False)
    assert off is table and not list(tmp_path.iterdir())
    on = stage._scale_vocational_targets_to_persons_from_15(context, cells, table, enabled=True)
    assert on[list(columns)].sum(axis=1).iloc[0] == pytest.approx(172.0)
    assert on["ERWERBSTAT_KURZ_STP__11"].iloc[0] == 99.0
    report = json.loads((tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text("utf-8"))
    assert report["vocational_degree_targets"]["factor_by_kreis"]["03101"] == pytest.approx(172.0 / 176.0)


# --- the controls -----------------------------------------------------------------------------------

def _expressions(controls):
    return {c.name: c.expression_for("mid") for c in controls if c.name in VOCATIONAL}


def test_the_expressions_count_persons_from_15_only_with_the_key_on():
    before = {"beruflabschluss_none": "(persons.bildung2 == 5)",
              "beruflabschluss_vocational": "(persons.bildung2 == 1)",
              "beruflabschluss_tertiary": "(persons.bildung2.isin([2, 3]))"}
    assert _expressions(control_spec.tier3_controls()) == before
    assert _expressions(control_spec.full_catalog(("tier3",))) == before
    on = _expressions(control_spec.full_catalog(("tier3",), vocational_from_15=True))
    # the seed resolution and the controls share one age (attributes keeps a copy, see there)
    assert attributes.VOCATIONAL_DEGREE_MIN_AGE == control_spec.TIER3_PERSON_MIN_AGE
    assert on == {name: f"{text} & (persons.HP_ALTER >= 15)" for name, text in before.items()}


def test_the_control_frame_and_the_income_placement_carry_the_same_expressions():
    args = ("catalog", None, "mid", ("tier3",), False, [], "uniform")
    off, _ = stage._build_control_frame(*args)
    on, _ = stage._build_control_frame(*args, vocational_from_15=True)
    changed = on.loc[(on["expression"] != off["expression"]), "control_field"]
    assert sorted(changed) == sorted(f"{name}_KREIS" for name in VOCATIONAL)
    placement = stage._placement_income_catalog(
        ("tier3",), False, (), True, "zensus_family5", False, vocational_from_15=True)
    assert _expressions(placement) == {
        name: on.set_index("control_field").at[f"{name}_KREIS", "expression"] for name in VOCATIONAL}


# --- the seed build ---------------------------------------------------------------------------------

def _seed_donor(n=60):
    cols = sources.get_source("mid").seed_columns()
    ids = [f"h{i}" for i in range(n)]
    households = pd.DataFrame({
        cols.household_id: ids, cols.household_weight: 1.0, "H_GR": 1,
        "H_MIETE": [9 if i % 5 == 0 else 1 + i % 2 for i in range(n)],
        "haustyp": [95 if i % 7 == 0 else 1 + i % 4 for i in range(n)],
        "RegioStaR7": 73, "hhgr_gr": 1, "oek_status": 3, "hheink_gr1": 4,
        "H_ANZAUTO": 1, "H_ANZRAD": 1, "anzpedrad": 1, "H_ANZPED": 0,
    })
    persons = pd.DataFrame({
        cols.person_household_id: ids, cols.person_id: 1, cols.person_weight: 1.0, cols.age: 40,
        cols.sex: 1, "anzwege1": 2, "alter_gr1": 5, "P_TAET": 1, "P_FSCHEIN": 1, "P_FKARTE": 3, "P_BKAT": 1,
        "bildung1": 3, "bildung2": [(1, 2, 4, 9, 206)[i % 5] for i in range(n)],
    })
    return SimpleNamespace(
        households=households, persons=persons,
        completeness_report=SimpleNamespace(completeness_rate=1.0),
        completion_report=SimpleNamespace(n_households_filled=0, n_persons_added=0))


def _build_seed(tmp_path, **kwargs):
    donor = _seed_donor()
    context = SimpleNamespace(stage=lambda name: donor, set_info=lambda key, value: None,
                              path=lambda: str(tmp_path))
    fill_rng = np.random.RandomState(1)
    result = stage._build_populationsim_seed(
        context, sources.get_source("mid"), "mid", None, True, None, [], np.random.RandomState(7), "H_ANZPED",
        seed_fill_rng=fill_rng, **kwargs)
    return result, fill_rng


def test_key_off_leaves_the_seed_and_the_fill_stream_as_they_were(tmp_path, caplog):
    with caplog.at_level(logging.DEBUG):
        (_, don_p, _, seed_p), fill_rng = _build_seed(tmp_path, resolve_vocational_degree=False)
    assert (fill_rng.get_state()[1] == np.random.RandomState(1).get_state()[1]).all()
    assert seed_p["bildung2"].tolist() == _seed_donor().persons["bildung2"].tolist()
    assert "bildung2_raw" not in seed_p.columns and "bildung2_raw" not in don_p.columns
    assert not list(tmp_path.iterdir())
    assert not [r for r in caplog.records if "vocational" in r.getMessage()]


def test_key_on_draws_after_tenure_and_building_type_and_reaches_seed_and_donor(tmp_path):
    (_, _, hh_off, p_off), rng_off = _build_seed(tmp_path, resolve_tenure_building_type=True)
    (_, don_p, hh_on, p_on), rng_on = _build_seed(
        tmp_path, resolve_tenure_building_type=True, resolve_vocational_degree=True)
    assert_frame_equal(hh_on, hh_off)    # the earlier draws of the shared stream did not move
    assert_frame_equal(p_on.drop(columns=["bildung2", "bildung2_raw"]), p_off.drop(columns="bildung2"))
    assert (rng_on.get_state()[1] != rng_off.get_state()[1]).any() or (
        rng_on.get_state()[2] != rng_off.get_state()[2])
    assert set(p_on["bildung2"]) <= {1, 2} and p_on["bildung2_raw"].tolist() == p_off["bildung2"].tolist()
    assert don_p["bildung2"].tolist() == p_on["bildung2"].tolist()
    report = json.loads((tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text("utf-8"))
    assert report["vocational_degree_resolution"]["persons_from_15"] == 60
    assert report["vocational_degree_resolution"]["drawn"] == 24


# --- the run checks ---------------------------------------------------------------------------------

_VALID = {config_keys.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE: True, config_keys.KEY_CONTROLS_SOURCE: "catalog",
          config_keys.KEY_CONTROL_TIERS: "tier0,tier3", config_keys.KEY_KREIS_BATCH_APPORTIONMENT: "universe",
          config_keys.KEY_COMPLETE_MEMBERS: True}


def _configure(overrides):
    stage.configure(SimpleNamespace(
        config=lambda key, default=None, **_: overrides.get(key, default), stage=lambda *a, **k: None))


@pytest.mark.parametrize("key, value", [
    (config_keys.KEY_COMPLETE_MEMBERS, False),
    (config_keys.KEY_SOURCE, "entd"),
    (config_keys.KEY_KREIS_BATCH_APPORTIONMENT, "population"),
    (config_keys.KEY_CONTROL_TIERS, "tier0"),
])
def test_configure_refuses_the_key_in_a_run_that_cannot_carry_it(key, value):
    with pytest.raises(ValueError) as caught:
        _configure({**_VALID, key: value})
    assert config_keys.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE in str(caught.value) and key in str(caught.value)


def test_configure_accepts_the_key_and_refuses_a_non_boolean():
    _configure(_VALID)
    with pytest.raises(ValueError, match=config_keys.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE):
        _configure({**_VALID, config_keys.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE: "yes"})


# --- the later readers ------------------------------------------------------------------------------

def test_the_consistency_pair_exists_and_is_judged_only_with_the_key_on():
    label = "persons_15plus_vocational"
    assert input_consistency.kreis_pairs(set()) == input_consistency.KREIS_FINE_PAIRS
    assert label not in {p.label for p in input_consistency.KREIS_FINE_PAIRS}
    pair = input_consistency.kreis_pairs(set(), vocational_from_15=True)[-1]
    assert (pair.label, pair.relation) == (label, "equal")
    assert pair.kreis_controls == tuple(f"{name}_KREIS" for name in VOCATIONAL)
    assert pair.fine_controls == input_consistency.FROM_15_COLUMNS
    assert label in input_consistency_guard.AGE_UNIVERSE_PAIRS


def test_the_batch_diagnostics_report_the_resolved_degrees():
    households = pd.DataFrame({"H_ID": ["a", "b"], "H_GEW": [1.0, 1.0]})
    # 402 from 15 is re-drawn; the 14-year-old with a proxy interview (206) stays as reported
    persons = pd.DataFrame({"H_ID": ["a", "a", "b", "b"], "HP_ALTER": [40, 15, 14, 40],
                            "bildung2_raw": [4, 402, 206, 1]})
    batch = SimpleNamespace(name="batch_000", seed_households=households, seed_persons=persons,
                            household_id_col="H_ID", weight_col="H_GEW")
    table = coverage.resolved_record_shares(batch, pd.Series([1, 3], index=["a", "b"]))
    row = table.set_index("attribute").loc["bildung2_raw"]
    assert (row["n_records"], row["raw_codes"]) == (2, "4,9,206,402")
    assert (row["seed_weight_share"], row["synthetic_share"]) == (0.5, 0.25)
