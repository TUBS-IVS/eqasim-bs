"""Guard the trips source-adapter parameter contract (night-run regression, #241).

``braunschweig.popsim.trips_stage.execute`` reads the trip-building config keys and
passes them as keywords to ``source.build_trips(...)``. That call crosses FOUR
signatures: the implementation (:func:`trips_stage.run`), the protocol
(``sources.base.PopsimSource.build_trips``) and the two adapters
(``MidSource`` / ``EntdSource``). Issue #241 added
``explicit_round_trip_purposes`` to the implementation and to the call site but not
to the three adapter-layer signatures, so the first real 100 % run died with
``MidSource.build_trips() got an unexpected keyword argument
'explicit_round_trip_purposes'`` -- after the whole population had been balanced.
Nothing caught it earlier because the control smokes stop before the trips stage.

These tests pin the parity so the next parameter cannot stop one layer short.
"""
import inspect

import pytest

from braunschweig.popsim import trips_stage
from braunschweig.popsim.sources.base import PopsimSource
from braunschweig.popsim.sources.entd import EntdSource
from braunschweig.popsim.sources.mid import MidSource


def _keyword_only_names(func) -> set:
    return {
        name for name, p in inspect.signature(func).parameters.items()
        if p.kind is inspect.Parameter.KEYWORD_ONLY
    }


def _implementation_keywords() -> set:
    """The keyword-only trip-building parameters the adapters must all accept."""
    return _keyword_only_names(trips_stage.run)


def test_implementation_exposes_the_expected_trip_building_keywords():
    """Anchor the parity tests: if a keyword is renamed here, they must be updated."""
    assert _implementation_keywords() == {
        "random_seed", "escort_purpose", "escort_passive_education",
        "explicit_round_trip_purposes",
        # Added 2026-09-06 (plan-structure fix, issues #366 / #367): trips_stage.execute
        # reads and passes these four, so all four layers must carry them.
        # closure_dwell_min_obs joined in the same wave (final-review minor M1: the
        # empirical model's cell threshold became a config key).
        "exclude_rbw_legs", "drop_leading_arrive_home_leg", "closure_dwell_model",
        "closure_dwell_min_obs",
        # Added 2026-09-09 (purpose correctness, issue #373 task 2): W_ZWECK 10 ("anderer
        # Zweck") -> leisure, following MiD's own hwzweck1 fold (ADR-0111).
        "w_zweck_10_as_leisure",
        # Added 2026-09-09 (purpose correctness, issue #372 task 4, controller ruling C-R3):
        # a PAIRED passive escort leg (MiD W_ZWECK 13) takes the accompanying adult's purpose
        # (ADR-0112), with the pairing's time window in minutes. trips_stage.execute reads and
        # passes both, so all four layers must carry them. The issue #409 follow-up added
        # the pairing's candidate-adult age floor (YEARS) as a third, threaded the same way.
        "escort_passive_from_adult", "passive_pair_max_gap_minutes",
        "passive_pair_adult_min_age_years",
        # Added 2026-09-10 (departure-time model, issue #123 task 4, controller ruling A-R6):
        # which start-time model the trip build applies (ADR-0114), the loaded SrV reference
        # frame the srv_mapped model maps onto, and the three thresholds of its coarsening
        # ladder / median-shift guard. trips_stage.execute reads all five and passes them to
        # source.build_trips, so all four layers must carry them.
        "departure_time_model", "departure_time_reference",
        "departure_time_min_reference_n", "departure_time_min_model_n",
        "departure_time_max_median_shift_hours",
        # The class guard of the derounded and srv_mapped models (issue #709, ADR-0224): execute
        # reads the key and hands it to source.build_trips; the ENTD adapter (eqasim_uniform
        # only) accepts and ignores it.
        "departure_time_keep_work_time_class",
        # ADR-0122 makes vectorized plan validation the default performance path while
        # retaining an explicit OFF switch; the implementation and every adapter must
        # carry the keyword so trips_stage.execute can forward that choice unchanged.
        "vectorized_validation",
        # Added 2026-11-27 (overnight open day end, issue #694, ADR-0214): whether overnight
        # travellers keep their day open, and the MiD answers that decide it.
        "keep_overnight_open_ends", "overnight_answers",
        # Added 2026-12-04 (issue #709, ADR-0219 decision 2): the warn bound of the coded-time imputation's
        # whole-chain fallback, read by trips_stage.execute from its config key.
        "time_imputation_whole_chain_fallback_warn_share",
        # Added 2026-12-05 (PR #722 review): the stage-A mode (keep_readable / whole_chain).
        "time_imputation_mode",
        # Added 2026-12-05 (issue #709 cleanup, ADR-0220): the day placement of the reported MiD times and its
        # warn bound.
        "mid_day_placement",
        "mid_day_placement_inconsistent_warn_share",
        "donor_match_education_role",
    }


def test_protocol_accepts_every_implementation_keyword():
    missing = _implementation_keywords() - _keyword_only_names(PopsimSource.build_trips)
    assert missing == set(), (
        "sources.base.PopsimSource.build_trips does not declare "
        f"{sorted(missing)}; the protocol must carry every keyword "
        "trips_stage.execute passes to source.build_trips.")


def test_mid_adapter_accepts_every_implementation_keyword():
    missing = _implementation_keywords() - _keyword_only_names(MidSource.build_trips)
    assert missing == set(), (
        f"MidSource.build_trips does not accept {sorted(missing)}; a popsim_mid run "
        "would raise TypeError in the trips stage after the full balancing.")


def test_entd_adapter_accepts_every_implementation_keyword():
    missing = _implementation_keywords() - _keyword_only_names(EntdSource.build_trips)
    assert missing == set(), (
        f"EntdSource.build_trips does not accept {sorted(missing)}; trips_stage.execute "
        "passes the same keywords for both sources, so popsim_open would raise TypeError.")


def test_mid_adapter_forwards_the_round_trip_flag_to_the_implementation(monkeypatch):
    """Accepting the keyword is not enough -- it must reach the implementation."""
    seen = {}

    def _fake_run(persons, mid_wege, **kwargs):
        seen.update(kwargs)
        return "sentinel"

    monkeypatch.setattr(trips_stage, "run", _fake_run)
    result = MidSource().build_trips(
        persons=None, donor_trips=None, random_seed=42,
        explicit_round_trip_purposes=False, donor_match_education_role=True,
    )
    assert result == "sentinel"
    assert seen["explicit_round_trip_purposes"] is False
    assert seen["donor_match_education_role"] is True
    assert seen["random_seed"] == 42


@pytest.mark.parametrize("keyword,value,key_in_message", [
    ("escort_passive_from_adult", True, "escort_passive_from_adult"),
    ("passive_pair_max_gap_minutes", 20.0, "escort_passive_pair_max_gap_minutes"),
    ("passive_pair_adult_min_age_years", 14, "escort_passive_pair_adult_min_age_years"),
    ("donor_match_education_role", True, "donor_match_education_role"),
])
def test_entd_adapter_rejects_unsupported_mid_keyword_by_name(keyword, value, key_in_message):
    """Fix round 1 (m9): accepting the keyword is not enough -- the ENTD donor has no MiD
    W_ZWECK 13 and no household diary to pair against, so a non-default value must RAISE with
    a message naming the CONFIG key to change (CLAUDE.md: no silent no-ops)."""
    with pytest.raises(ValueError) as excinfo:
        EntdSource().build_trips(persons=None, donor_trips=None, random_seed=1,
                                 **{keyword: value})
    assert key_in_message in str(excinfo.value)
    assert "popsim_open" in str(excinfo.value)


@pytest.mark.parametrize("source,override,expected", [
    ("mid", None, True), ("mid", False, False), ("entd", None, False),
])
def test_composed_config_resolves_the_same_diary_switch_in_both_stages(source, override, expected):
    from synpp.pipeline import ConfigurationContext
    from braunschweig.config_compose import compose
    from braunschweig.popsim import completed_donor
    from braunschweig.popsim.stage.config_keys import (
        KEY_DONOR_MATCH_EDUCATION_ROLE, KEY_DROP_INSERTED_HOME_COPIES, KEY_RETURN_LEGS_TO_PREVIOUS_ORIGIN, KEY_SOURCE)

    config = compose("configs/base_bs.yml", "configs/overlays/test_100pct.yml")["config"]
    config[KEY_SOURCE] = source
    if source == "entd":  # base_bs switches the MiD table repairs on; both stages refuse them for ENTD
        config.update({KEY_RETURN_LEGS_TO_PREVIOUS_ORIGIN: False, KEY_DROP_INSERTED_HOME_COPIES: False})
    if override is not None:
        config[KEY_DONOR_MATCH_EDUCATION_ROLE] = override
    for stage in (completed_donor, trips_stage):
        context = ConfigurationContext(config)
        stage.configure(context)
        assert context.required_config[KEY_DONOR_MATCH_EDUCATION_ROLE] is expected
        assert KEY_DONOR_MATCH_EDUCATION_ROLE not in context.volatile_config
