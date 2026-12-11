"""Tests for the attribute-matched chain replacement of unfixable persons
(cascade stage B, replaces the same-cell resample; braunschweig.popsim.trips).

Persons whose chains are still unfixable after stage A (time imputation) are
matched to a VALID-chain donor by attributes (sex, age_class, employed,
socioprofessional_class[, RegioStaR7]) via the reusable hierarchical-relaxation
matching (synthesis.population.matched.match_donors) -- behavioural similarity
beats 100 m proximity (the same-cell pool was 1-3 donors at 1 % sampling).
Home-only remains ONLY as the loudly-logged catch for match failures.

Tiny synthetic data only.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import trips as popsim_trips


def _coded_wege(h_id, p_id, zwecke, hvm):
    """Wege rows for one donor person with ALL time fields carrying code 701."""
    n = len(zwecke)
    return pd.DataFrame({
        "H_ID": [h_id] * n, "P_ID": [p_id] * n, "W_ID": list(range(1, n + 1)),
        "W_ZWECK": zwecke, "hvm_imp": hvm,
        "W_FOLGETAG": 0, "W_SZS": [701] * n, "W_SZM": [701] * n,
        "W_AZS": [701] * n, "W_AZM": [701] * n,
    })


def _valid_wege(h_id, p_id, zwecke, hvm, times):
    """Wege rows for one donor person with valid (dep_h, dep_m, arr_h, arr_m)."""
    n = len(zwecke)
    return pd.DataFrame({
        "H_ID": [h_id] * n, "P_ID": [p_id] * n, "W_ID": list(range(1, n + 1)),
        "W_ZWECK": zwecke, "hvm_imp": hvm,
        "W_FOLGETAG": 0, "W_SZS": [t[0] for t in times], "W_SZM": [t[1] for t in times],
        "W_AZS": [t[2] for t in times], "W_AZM": [t[3] for t in times],
    })


def test_unfixable_person_gets_attribute_matched_chain_not_same_cell():
    """The unfixable person pA must inherit the chain of the ATTRIBUTE-matching
    donor pC (other cell), NOT the same-cell donor pB with different attributes,
    and the trip rows must carry chain_donor_id == pC for traceability."""
    persons = pd.DataFrame({
        "person_id": ["pA", "pB", "pC"],
        "H_ID": [1, 2, 3], "P_ID": [1, 1, 1],
        # pB shares pA's ZENSUS100m cell; pC lives in ANOTHER cell.
        "ZENSUS100m": ["c1", "c1", "c2"],
        # pC matches pA on every key; pB differs on every key.
        "sex": ["male", "female", "male"],
        "age": [35, 70, 36],
        "employed": [True, False, True],
        "socioprofessional_class": [3, 6, 3],
    })
    wege = pd.concat([
        # pA: structurally broken chain (all four time fields coded 701; no
        # wegmin_imp1 column -> stage A unavailable -> straight to stage B).
        _coded_wege(1, 1, [1, 8], [4, 4]).assign(wegkm_imp=[5.0, 6.0]),
        # pB (same-cell donor, different attributes): shop -> home.
        _valid_wege(2, 1, [4, 8], [5, 5],
                    [(9, 0, 9, 10), (17, 0, 17, 15)]).assign(wegkm_imp=[1.0, 2.0]),
        # pC (attribute-matching donor, other cell): leisure -> home.
        _valid_wege(3, 1, [7, 8], [1, 1],
                    [(10, 0, 10, 20), (18, 0, 18, 30)]).assign(wegkm_imp=[3.0, 4.0]),
    ], ignore_index=True)

    table, report = popsim_trips.build_validated_trip_table(
        persons, wege, resample=True, resample_cell_col="ZENSUS100m",
        random_seed=0,
    )

    assert "pA" in set(table["person_id"]), "pA must not fall back to home-only"
    chain = table[table["person_id"] == "pA"].sort_values("trip_index")
    # pA carries pC's chain (purposes + distances), not pB's.
    assert chain["following_purpose"].tolist() == ["leisure", "home"]
    assert chain["wegkm_imp"].tolist() == [3.0, 4.0]
    # Traceability: the matched donor is recorded per trip row.
    assert (chain["chain_donor_id"] == "pC").all()
    # Donor rows of pB / pC themselves are unchanged (no chain_donor_id).
    assert table.loc[table["person_id"] == "pC", "chain_donor_id"].isna().all()
    # No NaN time survives; the final report is valid.
    assert table["departure_time"].notna().all()
    assert report.is_valid


def test_unfixable_person_without_first_key_donor_becomes_home_only(caplog):
    """When NO donor shares the FIRST matching-key value (sex), the person is
    left trip-less (home-only drop convention) and the fallback is logged."""
    persons = pd.DataFrame({
        "person_id": ["pA", "pB", "pC"],
        "H_ID": [1, 2, 3], "P_ID": [1, 1, 1],
        # pB even shares pA's cell: the OLD same-cell draw would have replaced
        # pA's chain -- the matched path must NOT, because no male donor exists.
        "ZENSUS100m": ["c1", "c1", "c2"],
        "sex": ["male", "female", "female"],
        "age": [35, 36, 40],
        "employed": [True, True, True],
        "socioprofessional_class": [3, 3, 3],
    })
    wege = pd.concat([
        _coded_wege(1, 1, [1, 8], [4, 4]),
        _valid_wege(2, 1, [4, 8], [5, 5], [(9, 0, 9, 10), (17, 0, 17, 15)]),
        _valid_wege(3, 1, [7, 8], [1, 1], [(10, 0, 10, 20), (18, 0, 18, 30)]),
    ], ignore_index=True)

    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.trips"):
        table, report = popsim_trips.build_validated_trip_table(
            persons, wege, resample=True, resample_cell_col="ZENSUS100m",
            random_seed=0,
        )

    # pA is trip-less (no rows): the eqasim stay-home convention.
    assert "pA" not in set(table["person_id"])
    assert set(table["person_id"]) == {"pB", "pC"}
    assert table["departure_time"].notna().all()
    # The home-only fallback is loudly logged with the coverage line.
    messages = [rec.getMessage() for rec in caplog.records]
    assert any("home-only" in m for m in messages)
    assert any("stage B" in m for m in messages)


def test_minimal_persons_frame_falls_back_to_same_cell_resample(caplog):
    """Persons frames without the 'sex' attribute (minimal unit-test fixtures)
    must fall back to the OLD same-cell resample path with a loud warning."""
    persons = pd.DataFrame({
        "person_id": ["pA", "pB"], "H_ID": [1, 2], "P_ID": [1, 1],
        "ZENSUS100m": ["c1", "c1"],
    })
    wege = pd.concat([
        _coded_wege(1, 1, [1], [4]),
        _valid_wege(2, 1, [1, 8], [4, 4], [(8, 0, 8, 30), (17, 0, 17, 20)]),
    ], ignore_index=True)

    with caplog.at_level(logging.WARNING, logger="braunschweig.popsim.trips"):
        table, report = popsim_trips.build_validated_trip_table(
            persons, wege, resample=True, resample_cell_col="ZENSUS100m",
            random_seed=0,
        )

    # Same-cell semantics: pA inherits the only same-cell donor chain (pB's).
    assert set(table["person_id"]) == {"pA", "pB"}
    assert table["departure_time"].notna().all()
    assert any("same-cell" in rec.getMessage() for rec in caplog.records)


def test_matched_replacement_is_deterministic():
    """Identical inputs + seed must yield byte-identical replacement chains."""
    persons = pd.DataFrame({
        "person_id": ["pA", "pB", "pC"],
        "H_ID": [1, 2, 3], "P_ID": [1, 1, 1],
        "ZENSUS100m": ["c1", "c2", "c2"],
        "sex": ["male", "male", "male"],
        "age": [35, 36, 37],
        "employed": [True, True, True],
        "socioprofessional_class": [3, 3, 3],
    })
    wege = pd.concat([
        _coded_wege(1, 1, [1, 8], [4, 4]),
        _valid_wege(2, 1, [4, 8], [5, 5], [(9, 0, 9, 10), (17, 0, 17, 15)]),
        _valid_wege(3, 1, [7, 8], [1, 1], [(10, 0, 10, 20), (18, 0, 18, 30)]),
    ], ignore_index=True)

    t1, _ = popsim_trips.build_validated_trip_table(
        persons, wege, resample=True, resample_cell_col="ZENSUS100m", random_seed=7)
    t2, _ = popsim_trips.build_validated_trip_table(
        persons, wege, resample=True, resample_cell_col="ZENSUS100m", random_seed=7)
    pd.testing.assert_frame_equal(
        t1.reset_index(drop=True), t2.reset_index(drop=True)
    )


def test_shared_chain_matching_constants_are_single_sourced():
    """entd.py and the stage B matched replacement must share ONE definition of
    the age-class bins and the minimum-observations rule (no copied constants)."""
    from braunschweig.popsim import chain_matching
    from braunschweig.popsim.sources import entd

    assert entd.CHAIN_MATCHING_AGE_BOUNDARIES is chain_matching.CHAIN_MATCHING_AGE_BOUNDARIES
    assert entd.CHAIN_MATCHING_MINIMUM_OBSERVATIONS == chain_matching.CHAIN_MATCHING_MINIMUM_OBSERVATIONS
    # The legacy bins: digitize(35) == digitize(36) (same 30-44 band).
    assert (chain_matching.derive_age_class(pd.Series([35]))
            == chain_matching.derive_age_class(pd.Series([36]))).all()
    # The pool-capped minimum-observations rule from entd.py.
    assert chain_matching.effective_minimum_observations(2) == 1
    assert chain_matching.effective_minimum_observations(1000) == 20
    assert chain_matching.effective_minimum_observations(0) == 1


@pytest.fixture
def diary_repair_inputs():
    # The resident's host, attribute respondent and observed trip respondent
    # have distinct keys. Only the last one supplies the diary evidence.
    persons = pd.DataFrame({
        "person_id": range(1, 8), "H_ID": range(11, 18), "P_ID": 1,
        "attribute_source_H_ID": range(21, 28), "attribute_source_P_ID": 2,
        "source_H_ID": range(31, 38), "source_P_ID": 3,
        "sex": 1, "age": 30, "HP_ALTER": 30, "P_TAET": 5,
        "P_FSCHEIN": [2, 1, 1, 1, 1, 1, 1],
        "employed": False, "socioprofessional_class": [1, 1, 2, 2, 1, 2, 2],
        "ZENSUS100m": "c1",
    })
    wege = pd.concat([
        _coded_wege(31, 3, [1], [4]).assign(P_TAET=5, HP_ALTER=30),
        _valid_wege(32, 3, [2, 8], [5, 5], [(8, 0, 8, 10), (15, 0, 15, 10)])
        .assign(P_TAET=5, HP_ALTER=[30, np.nan]),
        _valid_wege(33, 3, [2, 8], [4, 4], [(8, 0, 8, 20), (17, 0, 17, 20)])
        .assign(P_TAET=5, HP_ALTER=31, pkw_fmf=[2, 3]),
        _valid_wege(34, 3, [11], [4], [(10, 0, 10, 20)])
        .assign(P_TAET=5, HP_ALTER=31, pkw_fmf=2),
        _valid_wege(35, 3, [2, 8], [5, 5], [(9, 0, 9, 10), (14, 0, 14, 10)])
        .assign(P_TAET=10, HP_ALTER=30),
        _coded_wege(36, 3, [4, 8], [5, 5])
        .assign(P_TAET=5, HP_ALTER=31, wegmin_imp1=12.0, W_FOLGETAG=701),
        _valid_wege(37, 3, [4, 8], [5, 5], [(9, 0, 9, 10), (14, 0, 14, 10)])
        .assign(P_TAET=5, HP_ALTER=19),
    ], ignore_index=True)
    # Different sex keeps the stage-A resident's valid diary out of target 1's
    # pool, even though its actual respondent fits the hard diary constraints.
    persons.loc[persons["person_id"].eq(6), "sex"] = 2
    return persons, wege.assign(W_RBW=0, W_SO1=1)


@pytest.mark.parametrize("eligible", [True, False])
def test_stage_b_checks_observed_diary_before_copying_full_chain(diary_repair_inputs, eligible, caplog):
    from braunschweig.popsim.unused_mid_wege_columns import drop_unused_mid_wege_columns

    persons, wege = diary_repair_inputs
    if not eligible:
        wege.loc[wege["H_ID"].eq(34), "P_TAET"] = 10

    flags = dict(resample=True, random_seed=1234)
    legacy, legacy_report = popsim_trips.build_validated_trip_table(
        persons, drop_unused_mid_wege_columns(wege, log_tag="[test]"), **flags)
    assert legacy_report.is_valid
    assert legacy.loc[legacy["person_id"].eq(1), "chain_donor_id"].tolist() == [5, 5]

    def build():
        return popsim_trips.build_validated_trip_table(
            persons, wege, donor_match_education_role=True, **flags)

    with caplog.at_level("INFO"):
        checked, report = build()
    # The per-class first-key minimum is reported as a rate next to the eligible pool's minimum (ADR-0226).
    assert any("lower per-class minimum" in r.getMessage() for r in caplog.records)
    pd.testing.assert_frame_equal(checked, build()[0])
    assert report.is_valid
    assert "diary_private_car_driver_leg" not in checked
    keep = ["person_id", "H_ID", "P_ID", "W_ID", "following_purpose",
            "departure_time", "arrival_time", "is_synthetic_closure", "trip_index"]
    pd.testing.assert_frame_equal(
        checked.loc[checked["person_id"].ne(1), keep].reset_index(drop=True),
        legacy.loc[legacy["person_id"].ne(1), keep].reset_index(drop=True),
    )
    assert checked.loc[checked["person_id"].eq(6), "time_imputed"].all()
    replacement = checked.loc[checked["person_id"].eq(1)]
    if not eligible:
        assert replacement.empty
        return
    assert list(checked.columns) == list(legacy.columns)
    assert checked.dtypes.equals(legacy.dtypes)
    assert replacement["chain_donor_id"].tolist() == [4, 4]
    assert replacement["is_synthetic_closure"].tolist() == [False, True]
    assert replacement["following_purpose"].tolist() == ["education", "home"]
    assert replacement["H_ID"].iloc[0] == 34
    assert replacement["P_ID"].iloc[0] == 3
    assert replacement["trip_index"].tolist() == [0, 1]
    copied = [c for c in keep if c != "person_id"]
    pd.testing.assert_frame_equal(
        replacement[copied].reset_index(drop=True),
        checked.loc[checked["person_id"].eq(4), copied].reset_index(drop=True),
    )


@pytest.mark.parametrize("frame,missing", [
    ("persons", "sex"), ("persons", "P_FSCHEIN"),
    ("wege", "P_TAET"), ("wege", "pkw_fmf"),
])
def test_enabled_stage_b_rejects_missing_schema(diary_repair_inputs, frame, missing):
    persons, wege = diary_repair_inputs
    if frame == "persons":
        persons = persons.drop(columns=missing)
    else:
        wege = wege.drop(columns=missing)
    with pytest.raises(ValueError, match=missing):
        popsim_trips.build_validated_trip_table(
            persons, wege, resample=True, random_seed=1234, donor_match_education_role=True)


@pytest.mark.parametrize("enabled", [None, False])
def test_mixed_diary_repair_reaches_normal_mid_adapter(diary_repair_inputs, monkeypatch, enabled):
    from synpp.pipeline import ConfigurationContext
    from braunschweig.popsim import trips_stage
    from braunschweig.popsim.sources.mid import MidSource
    from braunschweig.popsim.stage.config_keys import KEY_DONOR_MATCH_EDUCATION_ROLE

    persons, wege = diary_repair_inputs
    monkeypatch.setattr(MidSource, "load_donor", lambda self, path: (None, None, wege))
    config = {
        "random_seed": 1234, "data_path": ".", "braunschweig.population.popsim.mid_dir": ".",
        "braunschweig.population.popsim.keep_overnight_open_ends": False,
        "braunschweig.population.popsim.closure_dwell_model": "fixed_1h",
    }
    if enabled is not None:
        config[KEY_DONOR_MATCH_EDUCATION_ROLE] = enabled
    configured = ConfigurationContext(config)
    trips_stage.configure(configured)

    class ExecuteContext:
        def stage(self, alias):
            assert alias == "persons"
            return persons

        def config(self, key):
            return configured.required_config[key]

        def set_info(self, name, value):
            pass

    # Observe the actual merge boundary while running both production repair stages.
    original_build = popsim_trips.build_trip_table

    def track_build(recipient_frame, raw, **kwargs):
        assert "pkw_fmf" not in raw
        table = original_build(recipient_frame, raw, **kwargs)
        marker = "diary_private_car_driver_leg"
        if enabled is None:
            driver_legs = table.loc[table["person_id"].eq(3), marker]
            assert driver_legs.tolist() == [False, True]
        else:
            assert marker not in table
        return table

    monkeypatch.setattr(popsim_trips, "build_trip_table", track_build)
    table = trips_stage.execute(ExecuteContext())
    assert "diary_private_car_driver_leg" not in table
    assert "pkw_fmf" not in table
    replacement = table.loc[table["person_id"].eq(1)]
    assert replacement["chain_donor_id"].tolist() == ([4, 4] if enabled is None else [5, 5])
    assert replacement["is_synthetic_closure"].tolist() == ([False, True] if enabled is None else [False, False])
    assert replacement["following_purpose"].iloc[-1] == "home"


@pytest.mark.parametrize("missing", [False, True])
def test_custom_diary_join_keys_and_conflicting_observed_evidence(diary_repair_inputs, monkeypatch, missing):
    persons, wege = diary_repair_inputs
    names = {"H_ID": "household_key", "P_ID": "respondent_key"}
    original = popsim_trips.build_trip_table

    def with_invalid_observed_source(*args, **kwargs):
        table = original(*args, **kwargs)
        row = table["person_id"].eq(3) & table["W_ID"].eq(2)
        table.loc[row, "household_key"] = np.nan if missing else 99
        # The older resident can drive. Missing/conflicting evidence alone
        # must exclude candidate 3 even if its reported class fits.
        return table

    monkeypatch.setattr(popsim_trips, "build_trip_table", with_invalid_observed_source)
    persons["P_FSCHEIN"] = 1
    wege.loc[wege["H_ID"].eq(32), "HP_ALTER"] = 30
    wege.loc[wege["H_ID"].eq(32), "P_TAET"] = 1  # Same role, different employment.
    table, report = popsim_trips.build_validated_trip_table(
        persons.rename(columns=names), wege.rename(columns=names),
        household_col="household_key", person_col="respondent_key",
        resample=True, random_seed=1234, donor_match_education_role=True,
    )
    assert report.is_valid
    assert table.loc[table["person_id"].eq(1), "chain_donor_id"].tolist() == [4, 4]
    assert len(table.loc[table["person_id"].eq(3)]) == 2


@pytest.mark.parametrize("reason", ["no_eligible_pool", "below_first_key_minimum", "matcher_failure"])
def test_stage_b_reconciles_unmatched_outcomes(diary_repair_inputs, monkeypatch, caplog, reason):
    from synthesis.population import matched

    persons, wege = diary_repair_inputs
    if reason == "no_eligible_pool":
        persons.loc[persons["person_id"].eq(1), "P_TAET"] = 9
    elif reason == "below_first_key_minimum":
        wege.loc[wege["H_ID"].eq(34), "P_TAET"] = 10
    else:
        def fail_match(*args, **kwargs):
            raise RuntimeError("forced matcher failure")

        monkeypatch.setattr(matched, "match_donors", fail_match)

    table, _ = popsim_trips.build_validated_trip_table(
        persons, wege, resample=True, random_seed=1234, donor_match_education_role=True,
    )
    assert not table["person_id"].eq(1).any()
    assert table["person_id"].eq(4).any()
    counts = [record.stage_b_unmatched for record in caplog.records
              if hasattr(record, "stage_b_unmatched")]
    assert counts == [{key: int(key == reason) for key in
                       ("no_eligible_pool", "below_first_key_minimum", "matcher_failure")}]
