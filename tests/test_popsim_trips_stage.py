"""Tests for the popsim_mid trips_stage (Phase 5g.6 / Task 6).

Verifies that trips_stage.run() returns the canonical synthesis.population.trips
11-column contract plus euclidean_distance, and that the per-person departure-time
jitter preserves within-person trip ordering.
"""

from __future__ import annotations

import json
import logging
import os

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import trips_stage


def test_trips_stage_run_returns_contract_columns_and_euclidean():
    persons = pd.DataFrame({"person_id": ["A_1_0_1"], "H_ID": [1], "P_ID": [1]})
    wege = pd.DataFrame({"H_ID": [1, 1], "P_ID": [1, 1], "W_ID": [1, 2],
                         "W_ZWECK": [1, 8], "hvm_imp": [4, 4], "W_FOLGETAG": 0, "W_SZS": [8, 17], "W_SZM": [0, 0],
                         "W_AZS": [8, 17], "W_AZM": [30, 20], "wegkm_imp": [12.0, 12.0]})
    out = trips_stage.run(persons, wege, random_seed=0)
    for col in ["person_id", "trip_index", "departure_time", "arrival_time",
                "preceding_purpose", "following_purpose", "is_first_trip",
                "is_last_trip", "trip_duration", "activity_duration", "mode",
                "euclidean_distance"]:
        assert col in out.columns
    assert np.allclose(out["euclidean_distance"], 12.0 * 1000 / 1.3)


def test_trips_stage_jitter_is_per_person_keeps_chain_ordered():
    # Two trips for one person; after jitter the within-person ordering must hold.
    persons = pd.DataFrame({"person_id": ["A_1_0_1"], "H_ID": [1], "P_ID": [1]})
    wege = pd.DataFrame({"H_ID": [1, 1], "P_ID": [1, 1], "W_ID": [1, 2],
                         "W_ZWECK": [1, 8], "hvm_imp": [4, 4], "W_FOLGETAG": 0, "W_SZS": [8, 17], "W_SZM": [0, 0],
                         "W_AZS": [8, 17], "W_AZM": [30, 20], "wegkm_imp": [12.0, 12.0]})
    out = trips_stage.run(persons, wege, random_seed=0).sort_values("trip_index")
    deps = out["departure_time"].tolist()
    assert deps[0] <= deps[1]   # chain ordering preserved (per-person jitter, same offset)


def test_jitter_records_the_applied_offset_per_person():
    """Issue #123 (Phase 0 Task 1): apply_per_person_jitter must record the offset it applied.

    ``departure_time - departure_time_offset_seconds`` must reproduce the pre-jitter (rounded)
    departure -- i.e. later analysis can decompose the model time as raw + offset without
    re-deriving the offset from the RNG stream -- and the recorded offset must be the SAME for
    every trip of one person's chain (one draw per person, per the jitter formula).
    """
    table = pd.DataFrame({
        "person_id":      ["p1", "p1", "p2"],
        "departure_time": [8 * 3600.0, 17 * 3600.0, 9 * 3600.0],
        "arrival_time":   [8 * 3600.0 + 900.0, 17 * 3600.0 + 900.0, 9 * 3600.0 + 900.0],
    })
    pre_jitter_departure = table["departure_time"].copy()
    pre_jitter_arrival = table["arrival_time"].copy()

    out = trips_stage.apply_per_person_jitter(table.copy(), random_seed=7)

    assert trips_stage.OFFSET_COLUMN in out.columns
    recovered_departure = out["departure_time"] - out[trips_stage.OFFSET_COLUMN]
    recovered_arrival = out["arrival_time"] - out[trips_stage.OFFSET_COLUMN]
    assert np.allclose(recovered_departure, np.round(pre_jitter_departure))
    assert np.allclose(recovered_arrival, np.round(pre_jitter_arrival))

    n_distinct_offsets_per_person = out.groupby("person_id")[trips_stage.OFFSET_COLUMN].nunique()
    assert (n_distinct_offsets_per_person == 1).all()   # one draw per person, shared by every trip


def test_jitter_output_matches_the_pre_task_1_golden_values():
    """Golden-master regression (issue #123 review fix round 1, item 3).

    Pins ``departure_time``/``arrival_time`` against values produced by the PRE-#123
    ``apply_per_person_jitter`` -- i.e. the code as it existed at commit ``3acd382d``, BEFORE this
    feature added the ``OFFSET_COLUMN`` write -- so that a future reordering of the offset write
    relative to the existing round/shift lines (or any other accidental change to the RNG
    consumption or rounding of the pre-existing columns) fails LOUDLY here, rather than passing
    silently because ``test_jitter_records_the_applied_offset_per_person`` above only checks
    internal self-consistency (offset vs. departure_time), not an independent reference.

    Provenance of the pinned values: ``braunschweig/popsim/trips_stage.py`` at commit
    ``3acd382d`` (the branch's base commit, immediately before Task 1) was extracted with
    ``git show 3acd382d:braunschweig/popsim/trips_stage.py`` into a scratch file under
    ``.../scratchpad/trips_stage_golden_3acd382d.py``, imported under the module name
    ``trips_stage_golden_3acd382d`` (distinct from ``braunschweig.popsim.trips_stage``) via
    ``importlib.util.spec_from_file_location``, and its ``apply_per_person_jitter`` was run ONCE
    on the fixture and seed below; the printed ``departure_time``/``arrival_time`` lists were
    copied verbatim into this test. The scratch file is not part of the repository -- only the
    resulting pinned literals are committed.
    """
    fixture = pd.DataFrame({
        "person_id":      ["p1", "p1", "p2", "p2", "p2", "p3"],
        "departure_time": [8 * 3600.0, 17 * 3600.0, 7 * 3600.0, 12 * 3600.0, 18 * 3600.0, 600.0],
        "arrival_time":   [8 * 3600.0 + 900.0, 17 * 3600.0 + 900.0,
                           7 * 3600.0 + 600.0, 12 * 3600.0 + 600.0, 18 * 3600.0 + 600.0,
                           900.0],
    })
    seed = 20260910

    out = trips_stage.apply_per_person_jitter(fixture.copy(), random_seed=seed)

    # Pinned from the 3acd382d (pre-#123) apply_per_person_jitter -- see the docstring above.
    expected_departure_time = [27337.0, 59737.0, 26689.0, 44689.0, 66289.0, 622.0]
    expected_arrival_time = [28237.0, 60637.0, 27289.0, 45289.0, 66889.0, 922.0]
    assert out["departure_time"].tolist() == expected_departure_time
    assert out["arrival_time"].tolist() == expected_arrival_time


# ---------------------------------------------------------------------------
# Task 2.3 C: absolute plan-time bound + NaN-free guarantee in trips_stage.run.
# ---------------------------------------------------------------------------

def test_run_asserts_times_within_bound():
    import pandas as pd, pytest
    from braunschweig.popsim import trips_stage
    df = pd.DataFrame({"person_id": [1, 1], "departure_time": [3600.0, 130000.0],
                       "arrival_time": [4000.0, 131000.0]})
    with pytest.raises(AssertionError, match="exceed"):
        trips_stage._assert_time_bound(df, max_seconds=36 * 3600)


def test_run_resamples_coded_time_persons_no_nan_in_output():
    """End-to-end: a coded-time (701) person must come out of trips_stage.run
    with a valid resampled chain (same ZENSUS100m cell donor), never NaN times."""
    persons = pd.DataFrame({
        "person_id": ["pA", "pB"], "H_ID": [1, 2], "P_ID": [1, 1],
        "ZENSUS100m": ["c1", "c1"],
    })
    wege = pd.DataFrame({
        "H_ID": [1, 2], "P_ID": [1, 1], "W_ID": [1, 1],
        "W_ZWECK": [1, 1], "hvm_imp": [4, 4],
        "W_FOLGETAG": 0, "W_SZS": [701, 8], "W_SZM": [701, 0],
        "W_AZS": [701, 9], "W_AZM": [701, 0],
        "wegkm_imp": [5.0, 5.0],
    })
    out = trips_stage.run(persons, wege, random_seed=0)
    assert set(out["person_id"].unique()) == {"pA", "pB"}
    assert out["departure_time"].notna().all()
    assert out["arrival_time"].notna().all()
    assert (out["departure_time"] <= trips_stage.MAX_PLAN_TIME_SECONDS).all()


# ---------------------------------------------------------------------------
# Task 3: thread escort_purpose through trips_stage.run and the donor sources.
# ---------------------------------------------------------------------------

def test_run_escort_purpose_flag_produces_escort_trips():
    persons = pd.DataFrame({"person_id": [1], "H_ID": [10], "P_ID": [1]})
    wege = pd.DataFrame({
        "H_ID": [10, 10], "P_ID": [1, 1], "W_ID": [1, 2],
        "W_ZWECK": [6, 8], "hvm_imp": [4, 4],
        "W_FOLGETAG": 0, "W_SZS": [8, 12], "W_SZM": [0, 0], "W_AZS": [8, 12], "W_AZM": [30, 30],
        "wegkm_imp": [5.0, 5.0], "wegmin_imp1": [30.0, 30.0], "W_GEW": [1.0, 1.0],
    })
    table_on = trips_stage.run(persons, wege, random_seed=1, escort_purpose=True)
    assert "escort" in set(table_on["following_purpose"])
    table_off = trips_stage.run(persons, wege, random_seed=1, escort_purpose=False)
    assert "escort" not in set(table_off["following_purpose"])


def test_entd_source_rejects_escort_purpose():
    from braunschweig.popsim.sources.entd import EntdSource
    with pytest.raises(NotImplementedError, match="escort_purpose"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            escort_purpose=True,
        )


# ---------------------------------------------------------------------------
# Issue #256: thread escort_passive_education through trips_stage.run and the
# ENTD source guard (mirrors the #201 escort_purpose tests directly above).
# ---------------------------------------------------------------------------

def test_trips_stage_threads_escort_passive_education():
    """A W_ZWECK-13 (passive escort) leg must become 'education', not 'escort',
    when escort_passive_education is threaded through trips_stage.run alongside
    escort_purpose."""
    persons = pd.DataFrame({"person_id": [1], "H_ID": [10], "P_ID": [1]})
    wege = pd.DataFrame({
        "H_ID": [10, 10], "P_ID": [1, 1], "W_ID": [1, 2],
        "W_ZWECK": [13, 8], "hvm_imp": [4, 4],
        "W_FOLGETAG": 0, "W_SZS": [8, 12], "W_SZM": [0, 0], "W_AZS": [8, 12], "W_AZM": [30, 30],
        "wegkm_imp": [5.0, 5.0], "wegmin_imp1": [30.0, 30.0], "W_GEW": [1.0, 1.0],
    })
    table = trips_stage.run(
        persons, wege, random_seed=1,
        escort_purpose=True, escort_passive_education=True,
    )
    mask_13 = table["W_ZWECK"] == 13
    assert mask_13.any(), "the W_ZWECK-13 donor leg must survive into the output table"
    # following_purpose is the canonical contract column (trips_stage.CONTRACT),
    # not the leftover "purpose" extra column; mirrors
    # test_run_escort_purpose_flag_produces_escort_trips above.
    assert "education" in set(table.loc[mask_13, "following_purpose"])
    assert not (table.loc[mask_13, "following_purpose"] == "escort").any()


def test_entd_source_rejects_escort_passive_education():
    from braunschweig.popsim.sources.entd import EntdSource
    # escort_purpose is left at its default False so this isolates the
    # escort_passive_education guard specifically (both guards are unconditional
    # and independent; escort_purpose=True would raise on that check first, as
    # test_entd_source_rejects_escort_purpose above already covers).
    with pytest.raises(NotImplementedError, match="escort_passive_education"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            escort_passive_education=True,
        )


# ---------------------------------------------------------------------------
# plan-structure-fix Task 6 (issues #366 / #367): thread the rbW exclusion, the
# leading arrive-home drop and the closure dwell model through trips_stage.
# ---------------------------------------------------------------------------

def _persons_and_wege():
    """Minimal one-person / two-leg fixture whose chain already ends at home.

    Same shape as the fixtures used by the escort tests above; no W_RBW / W_SO1
    columns, so it exercises the flags-OFF path only.
    """
    persons = pd.DataFrame({"person_id": [1], "H_ID": [10], "P_ID": [1]})
    wege = pd.DataFrame({
        "H_ID": [10, 10], "P_ID": [1, 1], "W_ID": [1, 2],
        "W_ZWECK": [1, 8], "hvm_imp": [4, 4],
        "W_FOLGETAG": 0, "W_SZS": [8, 17], "W_SZM": [0, 0], "W_AZS": [8, 17], "W_AZM": [30, 20],
        "wegkm_imp": [12.0, 12.0], "wegmin_imp1": [30.0, 20.0], "W_GEW": [1.0, 1.0],
    })
    return persons, wege


def _persons_and_wege_not_ending_home():
    """One-person / two-leg fixture whose chain ends AWAY from home (leisure).

    Unlike :func:`_persons_and_wege`, this fixture forces
    ``PlanValidator.repair_trips`` to append a synthesised home-return leg, so
    a byte-identity test comparing two ``run()`` calls actually exercises the
    ``closure_dwell_model="fixed_1h"`` draw instead of vacuously agreeing on a
    plan that never needed a closure.
    """
    persons = pd.DataFrame({"person_id": [1], "H_ID": [10], "P_ID": [1]})
    wege = pd.DataFrame({
        "H_ID": [10, 10], "P_ID": [1, 1], "W_ID": [1, 2],
        "W_ZWECK": [1, 7], "hvm_imp": [4, 4],
        "W_FOLGETAG": 0, "W_SZS": [8, 17], "W_SZM": [0, 0], "W_AZS": [8, 17], "W_AZM": [30, 20],
        "wegkm_imp": [12.0, 12.0], "wegmin_imp1": [30.0, 20.0], "W_GEW": [1.0, 1.0],
    })
    return persons, wege


def _persons_and_wege_with_rbw():
    """Two donors, each with one rbW leg (W_RBW=1, coded times 701) and a chain
    that does NOT end at home (so a synthetic closure is required).

    The observable activity duration of BOTH donors (work arrival -> next
    departure) is exactly 30600 s (8.5 h), so an EMPIRICAL closure dwell is
    distinguishable from the fixed one-hour constant by value alone.
    """
    persons = pd.DataFrame({
        "person_id": [1, 2], "H_ID": [10, 20], "P_ID": [1, 1],
        "ZENSUS100m": ["c1", "c1"],
    })
    wege = pd.DataFrame({
        "H_ID": [10, 10, 10, 20, 20, 20],
        "P_ID": [1, 1, 1, 1, 1, 1],
        "W_ID": [1, 2, 3, 1, 2, 3],
        # work, rbW summary leg, leisure / work, rbW summary leg, shop
        "W_ZWECK": [1, 1, 7, 1, 1, 4],
        "W_RBW": [0, 1, 0, 0, 1, 0],
        "W_SO1": [1, 1, 1, 1, 1, 1],
        "hvm_imp": [4, 4, 4, 4, 4, 4],
        "W_SZS": [8, 701, 17, 7, 701, 16],
        "W_SZM": [0, 701, 0, 0, 701, 0],
        "W_AZS": [8, 701, 17, 7, 701, 16],
        "W_AZM": [30, 701, 20, 30, 701, 15],
        "wegkm_imp": [12.0, 30.0, 5.0, 12.0, 30.0, 5.0],
        "wegmin_imp1": [30.0, 60.0, 20.0, 30.0, 60.0, 15.0],
        "W_GEW": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        # MiD's next-day flag (701 on the rbW summary legs, as in the delivery); stage A reads it.
        "W_FOLGETAG": [0, 701, 0, 0, 701, 0],
    })
    return persons, wege


def test_run_excludes_rbw_and_marks_closure_with_empirical_dwell():
    persons, wege = _persons_and_wege_with_rbw()
    out = trips_stage.run(
        persons, wege, random_seed=1,
        exclude_rbw_legs=True, drop_leading_arrive_home_leg=True,
        closure_dwell_model="empirical",
    )
    # No rbW leg survives the exclusion. The brief sketched a "_rbw" trip_key
    # suffix, which does not exist (trip_key is "<person_id>_<W_ID>"), so the
    # W_RBW extra column -- which rides along into the output -- is the direct
    # evidence instead.
    assert "W_RBW" in out.columns
    assert not (out["W_RBW"] == 1).any()
    assert "is_synthetic_closure" in out.columns
    closure = out["is_synthetic_closure"].astype(bool)
    assert closure.any(), "both donor chains end away from home; a closure must be appended"
    assert (out.loc[closure, "following_purpose"] == "home").all()


def test_run_empirical_dwell_uses_observed_duration_not_the_fixed_hour(caplog):
    """Primary-path test (CLAUDE.md fallback transparency): the empirical model
    must actually supply the dwell, not silently degrade to HOME_CLOSURE_DWELL_S.

    Review finding (fix round 1, minor #2): with only one observed "work"
    activity duration per donor and ``min_obs=30``, this fixture's model never
    has enough observations to use its own (purpose, arrival-band) CELL for
    either donor -- and since the donors' terminal purposes ("leisure" /
    "shop") never appear as an OBSERVED activity at all (they are each
    donor's open-ended last activity, excluded from the duration pool by
    construction; see ``ClosureDwellModel.from_trips``), there is no
    per-purpose marginal for those purposes either. Both closure draws must
    therefore fall straight through to the GLOBAL marginal
    (``n_fallback_global``), never the purpose marginal
    (``n_fallback_purpose_marginal``). This is asserted directly on the
    model's ``report`` (captured from the ``[trips_stage] closure dwell
    model (...) report: ...`` log line trips_stage.run emits) so the test
    states explicitly which pooling level it exercises, rather than passing
    for any reason the two donors' durations happen to agree.
    """
    persons, wege = _persons_and_wege_with_rbw()
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.trips_stage"):
        out = trips_stage.run(
            persons, wege, random_seed=1,
            exclude_rbw_legs=True, drop_leading_arrive_home_leg=True,
            closure_dwell_model="empirical",
        ).sort_values(["person_id", "trip_index"])
    closure = out["is_synthetic_closure"].astype(bool)
    assert closure.any()
    for person_id in out.loc[closure, "person_id"].unique():
        chain = out[out["person_id"] == person_id]
        is_closure = chain["is_synthetic_closure"].astype(bool)
        last_real = chain[~is_closure].iloc[-1]
        closure_row = chain[is_closure].iloc[0]
        dwell = float(closure_row["departure_time"]) - float(last_real["arrival_time"])
        # 30600 s is the ONLY observed activity duration in this fixture; the
        # per-person jitter shifts both rows by the SAME offset, so the
        # difference only moves by the rounding of the two shifted times (<= 1 s).
        assert abs(dwell - 30600.0) <= 1.0, (
            f"person {person_id}: closure dwell {dwell}s is not the observed 30600s "
            "(3600s would mean the fixed constant was used, i.e. the empirical "
            "model never took effect)"
        )

    report_messages = [
        record.getMessage() for record in caplog.records
        if "closure dwell model" in record.getMessage()
    ]
    assert report_messages, (
        "expected the '[trips_stage] closure dwell model (...) report: ...' log "
        "line so the pooling level exercised can be checked"
    )
    report_line = report_messages[-1]
    assert "'n_fallback_global': 2" in report_line, (
        f"expected both closure draws to fall through to the global marginal "
        f"(no observed 'leisure'/'shop' duration exists in this fixture): {report_line!r}"
    )
    assert "'n_fallback_purpose_marginal': 0" in report_line, (
        f"this fixture's donors never contribute a purpose-marginal hit for their "
        f"own terminal purpose, so the purpose-marginal fallback must stay at 0: "
        f"{report_line!r}"
    )


def test_the_dwell_report_log_is_a_frozen_snapshot(caplog):
    """The report log must carry a COPY of the counters, not the live mapping (#374, R31).

    ``ClosureDwellModel.report`` is one dict that ``draw()`` mutates in place, and
    ``logging`` keeps the argument in ``LogRecord.args`` and renders it lazily, so passing
    the live mapping makes the record report whatever the counters happen to be when
    something formats it -- a queue handler, a deferred formatter, or a later assertion --
    rather than what the run logged. The identical defect was ACTIVE in the Phase B
    home-office donor pool (``tests/test_commute_day_donor_pool.py::
    test_the_dwell_report_log_is_a_frozen_snapshot``); here it is latent, because
    ``dwell_model`` is not touched again after the log statement. This test pins that the
    line stays a snapshot regardless.
    """
    persons, wege = _persons_and_wege_with_rbw()
    captured = {}
    real_builder = trips_stage.build_closure_dwell_model

    def capturing_builder(*args, **kwargs):
        captured["model"] = real_builder(*args, **kwargs)
        return captured["model"]

    trips_stage.build_closure_dwell_model = capturing_builder
    try:
        with caplog.at_level(logging.INFO, logger="braunschweig.popsim.trips_stage"):
            trips_stage.run(
                persons, wege, random_seed=1,
                exclude_rbw_legs=True, drop_leading_arrive_home_leg=True,
                closure_dwell_model="empirical",
            )
    finally:
        trips_stage.build_closure_dwell_model = real_builder

    # Select on the LOGGER and on "report:", not merely on "closure dwell model": caplog
    # collects every logger, and plan_validation's global-fallback WARNING for this fixture
    # also contains the words "closure dwell model" -- with float args, so a test that
    # matched it would pass no matter what this line passes.
    record = next(record for record in caplog.records
                  if record.name == "braunschweig.popsim.trips_stage"
                  and "closure dwell model" in record.getMessage()
                  and "report:" in record.getMessage())
    before = record.getMessage()
    captured["model"].report["n_draws"] = 987654
    assert record.getMessage() == before
    assert "987654" not in record.getMessage()


def test_run_rejects_unknown_dwell_model():
    persons, wege = _persons_and_wege_with_rbw()
    with pytest.raises(ValueError, match="closure_dwell_model"):
        trips_stage.run(persons, wege, random_seed=1, closure_dwell_model="median")


def test_run_default_flags_off_is_byte_identical_to_previous_signature():
    """Pin the OFF path (no new keywords) against the PRE-#366/#367 behaviour.

    Review finding (fix round 1): the previous version of this test used
    :func:`_persons_and_wege`, whose chain already ends at home, so no
    closure was ever appended and ``closure_dwell_model="fixed_1h"`` was
    never actually drawn -- the two calls agreed vacuously. This fixture's
    chain ends away from home (leisure), forcing a synthesised return-home
    leg in both calls, and the closure row's departure is additionally
    checked against the OLD hard-coded constant (``arrival + HOME_CLOSURE_DWELL_S``,
    imported from ``plan_validation``, unchanged since before this feature),
    so the OFF path is pinned against the pre-change behaviour, not just
    against itself.
    """
    from braunschweig.popsim.plan_validation import HOME_CLOSURE_DWELL_S

    persons, wege = _persons_and_wege_not_ending_home()
    a = trips_stage.run(persons, wege, random_seed=1)
    b = trips_stage.run(
        persons, wege, random_seed=1,
        exclude_rbw_legs=False, drop_leading_arrive_home_leg=False,
        closure_dwell_model="fixed_1h",
    )
    assert "is_synthetic_closure" in a.columns and "is_synthetic_closure" in b.columns
    pd.testing.assert_frame_equal(a, b)

    closure = a["is_synthetic_closure"].astype(bool)
    assert closure.any(), "fixture must require a synthesised home-return closure"
    last_real = a.loc[~closure].iloc[-1]
    closure_row = a.loc[closure].iloc[0]
    dwell = float(closure_row["departure_time"]) - float(last_real["arrival_time"])
    assert abs(dwell - HOME_CLOSURE_DWELL_S) <= 1.0, (
        f"closure dwell {dwell}s must equal the pre-change constant "
        f"HOME_CLOSURE_DWELL_S={HOME_CLOSURE_DWELL_S}s (within 1s rounding); "
        "closure_dwell_model='fixed_1h' must reproduce the old hard-coded dwell."
    )


class _RecordingConfigureContext:
    """Minimal synpp ConfigurationContext stand-in that records config() lookups.

    Mirrors the CONFIGURE phase: every ``context.config(key, default)`` call is
    recorded with the default the stage declared, so the test can assert what the
    stage registers without depending on config VALUES (there are none during
    configure). ``stage()`` records the declared dependencies because
    trips_stage.configure() declares them. Same shape as the stand-in in
    tests/test_completed_donor_stage.py.
    """

    def __init__(self, values=None):
        self.calls = {}
        self.stages = []
        self._values = values or {}

    def config(self, key, default=None, volatile=False):
        # ``volatile`` mirrors synpp's ConfigurationContext.config signature (a volatile key is excluded from the
        # cache token); the stand-in records the declared default either way.
        self.calls[key] = default
        return self._values.get(key, default)

    def stage(self, name, alias=None, **kwargs):
        self.stages.append((name, alias))


def test_trips_stage_configure_registers_the_passive_pairing_parameters():
    """Both pairing parameters must be DECLARED with the shared defaults (the issue #409
    follow-up added the age floor next to the gap): an undeclared key cannot be read in
    execute(), and a second literal default here is exactly the drift the shared constants
    exist to remove. Unit of the floor: years."""
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS, DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
        KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS, KEY_PASSIVE_PAIR_MAX_GAP_MINUTES,
    )
    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)
    assert ctx.calls[KEY_PASSIVE_PAIR_MAX_GAP_MINUTES] == DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES
    assert (ctx.calls[KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS]
            == DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS == 18)


def test_trips_stage_configure_registers_the_plan_structure_keys():
    from braunschweig.popsim.stage import (
        KEY_CLOSURE_DWELL_MODEL, KEY_DROP_LEADING_ARRIVE_HOME_LEG, KEY_EXCLUDE_RBW_LEGS,
    )
    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)
    assert ctx.calls[KEY_EXCLUDE_RBW_LEGS] is True
    assert ctx.calls[KEY_DROP_LEADING_ARRIVE_HOME_LEG] is True
    assert ctx.calls[KEY_CLOSURE_DWELL_MODEL] == "empirical"


# ---------------------------------------------------------------------------
# Ruling C-R22 (issue #373 cleanup wave, item 6): map_purpose already raises
# "escort_passive_from_adult requires escort_purpose" -- but only at TRIP-BUILD
# time, i.e. after synpp has already run every upstream stage including the full
# PopulationSim balancing. configure() must raise the SAME contradiction before
# any stage executes, so a misconfigured run fails the DAG immediately.
# ---------------------------------------------------------------------------

def test_trips_stage_configure_raises_when_escort_passive_from_adult_without_escort_purpose():
    from braunschweig.popsim.stage import KEY_ESCORT_PASSIVE_FROM_ADULT
    ctx = _RecordingConfigureContext(
        values={"escort_purpose": False, KEY_ESCORT_PASSIVE_FROM_ADULT: True})
    with pytest.raises(ValueError, match="escort_purpose"):
        trips_stage.configure(ctx)


def test_trips_stage_configure_names_both_keys_in_the_error():
    from braunschweig.popsim.stage import KEY_ESCORT_PASSIVE_FROM_ADULT
    ctx = _RecordingConfigureContext(
        values={"escort_purpose": False, KEY_ESCORT_PASSIVE_FROM_ADULT: True})
    with pytest.raises(ValueError) as error:
        trips_stage.configure(ctx)
    assert "escort_purpose" in str(error.value)
    assert KEY_ESCORT_PASSIVE_FROM_ADULT in str(error.value)


def test_trips_stage_configure_allows_escort_passive_from_adult_with_escort_purpose():
    from braunschweig.popsim.stage import KEY_ESCORT_PASSIVE_FROM_ADULT
    ctx = _RecordingConfigureContext(
        values={"escort_purpose": True, KEY_ESCORT_PASSIVE_FROM_ADULT: True})
    trips_stage.configure(ctx)  # must not raise


def test_trips_stage_configure_default_flags_do_not_raise():
    """Both flags default False, so a config that sets neither must configure cleanly."""
    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)  # must not raise


def test_entd_source_rejects_exclude_rbw_legs():
    from braunschweig.popsim.sources.entd import EntdSource
    with pytest.raises(NotImplementedError, match="exclude_rbw_legs"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            exclude_rbw_legs=True,
        )


def test_entd_source_rejects_drop_leading_arrive_home_leg():
    from braunschweig.popsim.sources.entd import EntdSource
    with pytest.raises(NotImplementedError, match="drop_leading_arrive_home_leg"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            drop_leading_arrive_home_leg=True,
        )


def test_entd_source_rejects_empirical_closure_dwell_model():
    from braunschweig.popsim.sources.entd import EntdSource
    with pytest.raises(NotImplementedError, match="closure_dwell_model"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            closure_dwell_model="empirical",
        )


# ---------------------------------------------------------------------------
# closure_dwell_min_obs is a config key, not a hard-coded 30 (final-review
# minor M1): the value must reach ClosureDwellModel.from_trips, since it decides
# whether a (purpose x arrival band) cell is used directly or falls back to the
# purpose marginal -- the rate the fallback instrumentation reports.
# ---------------------------------------------------------------------------

def test_closure_dwell_min_obs_reaches_the_empirical_model():
    persons, wege = _persons_and_wege_with_rbw()
    lenient = trips_stage.build_closure_dwell_model(
        persons, wege, closure_dwell_model="empirical", random_seed=1,
        closure_dwell_min_obs=1, exclude_rbw_legs=True,
    )
    strict = trips_stage.build_closure_dwell_model(
        persons, wege, closure_dwell_model="empirical", random_seed=1,
        closure_dwell_min_obs=1000, exclude_rbw_legs=True,
    )
    # Same donor diaries, same draw: with min_obs=1 the (purpose, band) CELL is used;
    # with min_obs=1000 no cell qualifies and every draw falls back to the marginal.
    # 8:30 is the arrival of the work activity whose duration the donors observe
    # (their next departure is at 17:00), so the (work, <14h) cell is populated.
    lenient.draw("work", 8 * 3600.0 + 1800.0)
    strict.draw("work", 8 * 3600.0 + 1800.0)
    assert lenient.report["n_fallback_purpose_marginal"] == 0
    assert strict.report["n_fallback_purpose_marginal"] == 1


def test_closure_dwell_min_obs_must_be_positive():
    persons, wege = _persons_and_wege_with_rbw()
    with pytest.raises(ValueError, match="closure_dwell_min_obs"):
        trips_stage.build_closure_dwell_model(
            persons, wege, closure_dwell_model="empirical", random_seed=1,
            closure_dwell_min_obs=0,
        )


def test_run_threads_closure_dwell_min_obs(monkeypatch):
    seen = {}
    original = trips_stage.build_closure_dwell_model

    def spy(*args, **kwargs):
        seen["min_obs"] = kwargs.get("closure_dwell_min_obs")
        return original(*args, **kwargs)

    monkeypatch.setattr(trips_stage, "build_closure_dwell_model", spy)
    persons, wege = _persons_and_wege_with_rbw()
    trips_stage.run(persons, wege, random_seed=1, closure_dwell_model="empirical",
                    closure_dwell_min_obs=7, exclude_rbw_legs=True)
    assert seen["min_obs"] == 7


def test_run_forwards_w_zweck_10_as_leisure_to_both_builders(monkeypatch):
    """w_zweck_10_as_leisure must reach BOTH internal builders run() calls: the
    empirical closure-dwell donor table (build_closure_dwell_model) and the main
    validated trip table (popsim_trips.build_validated_trip_table) -- issue #373
    fix round 1, Important finding 3b. Forwarding it to only one would let the
    dwell pools disagree with the purpose vocabulary of the table they feed (see
    build_closure_dwell_model's own docstring)."""
    from braunschweig.popsim import trips as popsim_trips

    seen = {}
    original_dwell = trips_stage.build_closure_dwell_model

    def dwell_spy(*args, **kwargs):
        seen["dwell_model"] = kwargs.get("w_zweck_10_as_leisure")
        return original_dwell(*args, **kwargs)

    original_build = popsim_trips.build_validated_trip_table

    def build_spy(*args, **kwargs):
        seen["build_validated_trip_table"] = kwargs.get("w_zweck_10_as_leisure")
        return original_build(*args, **kwargs)

    monkeypatch.setattr(trips_stage, "build_closure_dwell_model", dwell_spy)
    monkeypatch.setattr(popsim_trips, "build_validated_trip_table", build_spy)
    persons, wege = _persons_and_wege_with_rbw()
    trips_stage.run(persons, wege, random_seed=1, w_zweck_10_as_leisure=True)
    assert seen["dwell_model"] is True
    assert seen["build_validated_trip_table"] is True


def test_run_forwards_the_passive_escort_pairing_keywords_to_both_builders(monkeypatch):
    """Same requirement as w_zweck_10_as_leisure above for the two passive-escort keywords
    (issue #372 task 4): the empirical dwell pools are stratified by following_purpose, so a
    donor table built WITHOUT the pairing would send every relabelled passive leg's draw into
    the education pool while the main table puts it in shop/home/leisure."""
    from braunschweig.popsim import trips as popsim_trips

    seen = {}
    original_dwell = trips_stage.build_closure_dwell_model

    def dwell_spy(*args, **kwargs):
        seen["dwell_flag"] = kwargs.get("escort_passive_from_adult")
        seen["dwell_gap"] = kwargs.get("passive_pair_max_gap_minutes")
        seen["dwell_floor"] = kwargs.get("passive_pair_adult_min_age_years")
        return original_dwell(*args, **kwargs)

    original_build = popsim_trips.build_validated_trip_table

    def build_spy(*args, **kwargs):
        seen["build_flag"] = kwargs.get("escort_passive_from_adult")
        seen["build_gap"] = kwargs.get("passive_pair_max_gap_minutes")
        seen["build_floor"] = kwargs.get("passive_pair_adult_min_age_years")
        return original_build(*args, **kwargs)

    monkeypatch.setattr(trips_stage, "build_closure_dwell_model", dwell_spy)
    monkeypatch.setattr(popsim_trips, "build_validated_trip_table", build_spy)
    persons, wege = _persons_and_wege_with_rbw()
    wege = wege.assign(HP_ALTER=40)
    trips_stage.run(persons, wege, random_seed=1, escort_purpose=True,
                    escort_passive_education=True, escort_passive_from_adult=True,
                    passive_pair_max_gap_minutes=20.0,
                    passive_pair_adult_min_age_years=16)
    assert seen["dwell_flag"] is True and seen["build_flag"] is True
    assert seen["dwell_gap"] == 20.0 and seen["build_gap"] == 20.0
    assert seen["dwell_floor"] == 16 and seen["build_floor"] == 16


# ---------------------------------------------------------------------------
# Departure-time model (issue #123 Task 4, ADR-0114): the trip build applies one of the three
# start-time models of braunschweig.popsim.departure_time_model instead of calling the eqasim
# per-person jitter directly. The CODE default stays "eqasim_uniform", i.e. byte-identical.
# ---------------------------------------------------------------------------

SRV_REFERENCE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "eqasim-data", "data", "braunschweig", "srv")


def _persons_and_wege_with_person_attributes():
    """Six employed persons, each with a home -> work -> home chain on a quarter-hour clock time.

    Unlike the fixtures above, the PERSONS frame carries the harmonised ``age`` / ``employed``
    columns that
    :func:`braunschweig.popsim.departure_time_model.persons_from_synthetic_schema` needs to pick a
    mapping cell (ruling A-R7 / A-R17, final fix wave item 1: ``trips_stage.run`` adapts the SAME
    synthetic-population schema the plan replacement and the analysis stage use -- not the MiD
    schema -- so all three consumers group a person identically): all six are employed adults, so
    their harmonised group is ``employed`` and -- their first leg being a work leg -- their
    reference cell is ``(employed, work)``, which the committed SrV table fills with 4,649
    unweighted observations. ``HP_ALTER`` / ``P_TAET`` are kept alongside ``age`` / ``employed``
    (the same values) so the fixture also stays usable if some other code path still reads the raw
    MiD columns.
    """
    persons = pd.DataFrame({
        "person_id": [1, 2, 3, 4, 5, 6],
        "H_ID": [10, 20, 30, 40, 50, 60],
        "P_ID": [1, 1, 1, 1, 1, 1],
        "HP_ALTER": [40, 41, 42, 43, 44, 45],
        "P_TAET": [1, 1, 1, 1, 1, 1],
        "age": [40, 41, 42, 43, 44, 45],
        "employed": [True, True, True, True, True, True],
        "ZENSUS100m": ["c1"] * 6,
    })
    rows = []
    for index, household_id in enumerate([10, 20, 30, 40, 50, 60]):
        hour, minute = 6 + index % 3, (index % 4) * 15
        rows += [
            {"H_ID": household_id, "P_ID": 1, "W_ID": 1, "W_ZWECK": 1, "hvm_imp": 4,
             "W_FOLGETAG": 0, "W_SZS": hour, "W_SZM": minute, "W_AZS": hour, "W_AZM": minute + 10,
             "wegkm_imp": 12.0, "wegmin_imp1": 10.0, "W_GEW": 1.0},
            {"H_ID": household_id, "P_ID": 1, "W_ID": 2, "W_ZWECK": 8, "hvm_imp": 4,
             "W_FOLGETAG": 0, "W_SZS": 17, "W_SZM": 0, "W_AZS": 17, "W_AZM": 20,
             "wegkm_imp": 12.0, "wegmin_imp1": 20.0, "W_GEW": 1.0},
        ]
    return persons, pd.DataFrame(rows)


def test_run_default_is_byte_identical_on_contract_columns():
    """Golden-master regression for the OFF path (issue #123 Task 4).

    ``trips_stage.run`` no longer calls ``apply_per_person_jitter`` directly -- it dispatches
    through ``departure_time_model.apply_departure_time_model``, whose ``eqasim_uniform`` branch
    delegates back to that very function. This test pins the CONTRACT columns of a default
    ``run()`` call against values produced by the code as it existed BEFORE that dispatch was
    introduced, so a change in the RNG consumption, in the rounding, or in the order of the
    shift relative to the rest of ``run()`` fails loudly here instead of silently moving every
    departure time in the pipeline.

    Provenance of the pinned values: ``braunschweig/popsim/trips_stage.py`` at commit
    ``eff5720c`` (this branch's Task 3 tip, immediately before Task 4 rewired the call) was run
    ONCE on the fixture and seed below with a scratch script; the printed ``departure_time`` /
    ``arrival_time`` / ``departure_time_offset_seconds`` lists were copied verbatim, and
    re-measured identical on the Task 4 commit ``ac7fc89c``. The scratch script is not part of
    the repository -- only the pinned literals are committed. ``eff5720c`` is BRANCH-INTERNAL (a
    commit that exists only on ``feature/i123-departure-time-model``'s own history, created by
    rebasing this branch's Tasks 1-3 onto the stacked sibling branch's tip -- see the SDD ledger
    ``.superpowers/sdd/2026-09-09-departure-time-srv-mapping/progress.md``), not a commit anyone
    outside this branch can check out; the PRE-BRANCH identity of ``run()`` for the eqasim_uniform
    path -- i.e. that this whole feature changed nothing about the jitter itself -- is proven
    SEPARATELY, one level below the full ``run()`` pipeline pinned here, by the jitter-level golden
    ``test_jitter_output_matches_the_pre_task_1_golden_values`` above, pinned against
    ``apply_per_person_jitter`` at commit ``3acd382d`` (this branch's OWN pre-Task-1 base, which
    predates the stacked-branch rebase).

    Final fix wave item 5 re-derivation: ``4774d988`` is the tip of the sibling branch this
    branch was rebased onto (the TRUE pre-``feature/i123-departure-time-model`` state of
    ``trips_stage.py``, reachable independently of this branch) and is byte-identical to
    ``3acd382d`` for this file (``git diff 3acd382d 4774d988 -- braunschweig/popsim/trips_stage.py``
    is empty). ``git diff 4774d988 eff5720c -- braunschweig/popsim/trips_stage.py`` shows the
    Task 1-3 changes are PURELY ADDITIVE for the path this test exercises: new imports/docstrings,
    and the ``OFFSET_COLUMN`` write appended AFTER the pre-existing shift/round lines of
    ``apply_per_person_jitter`` -- ``run()``'s own body is untouched between the two commits. Every
    module ``run()`` calls into for this fixture (``braunschweig/popsim/trips.py``,
    ``plan_validation.py``, ``closure_dwell.py``, ``escort_pairing.py``, ``diary_facts.py``) is
    ALSO unchanged between ``4774d988`` and the current ``HEAD`` (empty diffs, checked directly).
    The literals pinned below are therefore exactly what ``4774d988``'s ``trips_stage.py`` would
    also have produced on this fixture -- re-running the scratch script was unnecessary because the
    diff proves equivalence more rigorously than a single re-execution would -- so ``4774d988`` is
    cited alongside ``eff5720c`` as the pre-branch source.

    Beyond the CONTRACT columns this also pins ``OFFSET_COLUMN`` (fix round 1): it is the
    recorded decomposition ``departure_time = raw_departure_time + offset`` that every later
    analysis of this feature reads, so a model that shifted the times correctly but recorded a
    different offset would still be a defect -- and one the contract-only comparison could not
    see. The remaining extras (raw MiD columns, ``trip_key``) are deliberately NOT pinned: they
    are pass-through donor data, not something this dispatch can change.
    """
    persons, wege = _persons_and_wege_with_person_attributes()
    out = trips_stage.run(persons, wege, random_seed=20260910)

    assert list(out.columns)[:len(trips_stage.CONTRACT)] == trips_stage.CONTRACT
    assert out["person_id"].tolist() == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6]
    assert out["trip_index"].tolist() == [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1]
    # Pinned from trips_stage.run at eff5720c (pre-Task-4) -- see the docstring above.
    assert out["departure_time"].tolist() == [
        20137.0, 59737.0, 27589.0, 62689.0, 30667.0, 61267.0,
        23800.0, 60700.0, 24770.0, 60770.0, 30732.0, 62232.0]
    assert out["arrival_time"].tolist() == [
        20737.0, 60937.0, 28189.0, 63889.0, 31267.0, 62467.0,
        24400.0, 61900.0, 25370.0, 61970.0, 31332.0, 63432.0]
    assert out[trips_stage.OFFSET_COLUMN].tolist() == [
        -1463.0, -1463.0, 1489.0, 1489.0, 67.0, 67.0,
        -500.0, -500.0, -430.0, -430.0, 1032.0, 1032.0]
    # The explicit default must reproduce the implicit one, contract columns and the recorded
    # offset included.
    explicit = trips_stage.run(persons, wege, random_seed=20260910,
                               departure_time_model="eqasim_uniform")
    pinned = trips_stage.CONTRACT + [trips_stage.OFFSET_COLUMN]
    pd.testing.assert_frame_equal(out[pinned], explicit[pinned])


def test_run_with_srv_mapped_uses_the_model():
    """``departure_time_model="srv_mapped"`` maps the fixture's first departures onto the
    COMMITTED SrV reference cell of their (purpose, group), and shifts the whole chain with it.

    ``departure_time_min_model_n=1`` is passed because the six-person fixture is far below the
    production ``min_model_n`` default of 50; without it every person would legitimately stay
    unmapped and the test would assert nothing about the mapping. The reference side keeps its
    production threshold (the ``(employed, work)`` cell carries 4,649 observations).
    """
    from braunschweig.popsim.departure_time_model import (BIN_MINUTES, OFFSET_COLUMN,
                                                          load_departure_time_reference)

    reference = load_departure_time_reference(SRV_REFERENCE_DIR)
    persons, wege = _persons_and_wege_with_person_attributes()
    out = trips_stage.run(persons, wege, random_seed=20260910,
                          departure_time_model="srv_mapped",
                          departure_time_reference=reference,
                          departure_time_min_model_n=1)

    assert OFFSET_COLUMN in out.columns
    first = out[out["trip_index"] == 0]
    assert (first["following_purpose"] == "work").all()
    # Every first departure must land in a 15-minute bin the (employed, work) reference cell
    # actually carries mass in -- i.e. inside the SrV support, not merely somewhere plausible.
    cell = reference[(reference["segment"] == "employed") & (reference["purpose"] == "work")]
    support = set(cell.loc[cell["share_derounded"] > 0.0, "bin_15min"].astype(int))
    bins = (first["departure_time"] // (BIN_MINUTES * 60)).astype(int)
    assert set(bins) <= support, f"mapped bins {sorted(set(bins))} outside the SrV support"
    # The chain moves rigidly: both trips of a person carry the SAME recorded offset, and the
    # trip duration is untouched (the model's hold-out dimension).
    assert (out.groupby("person_id")[OFFSET_COLUMN].nunique() == 1).all()
    assert np.allclose(out["arrival_time"] - out["departure_time"], out["trip_duration"])
    # The mapping actually happened: the offsets are not merely the de-rounding draw, whose
    # half-width on a quarter-hour report is 450 s.
    assert (out[OFFSET_COLUMN].abs() > 450.0).any()


def _persons_and_wege_with_early_and_late_workers():
    """The six workers of ``_persons_and_wege_with_person_attributes`` plus an early and a late one.

    Person 7 works an early shift (arrives 06:00, leaves 14:00) and person 8 a late shift (arrives
    14:00, leaves 22:00); both fit the ``early`` / ``late`` stay windows of
    ``braunschweig.calibration.work_time_classes`` (arrival, departure and stay length), and every
    other worker is ``other``.
    """
    persons, wege = _persons_and_wege_with_person_attributes()
    extra_persons = pd.DataFrame({
        "person_id": [7, 8], "H_ID": [70, 80], "P_ID": [1, 1], "HP_ALTER": [46, 47],
        "P_TAET": [1, 1], "age": [46, 47], "employed": [True, True], "ZENSUS100m": ["c1"] * 2})
    rows = []
    # (household, leaves home at, arrives at work at, leaves work at), clock times as (hour, minute)
    for household_id, (out_hour, out_minute), (in_hour, in_minute), back_hour in (
            (70, (5, 50), (6, 0), 14), (80, (13, 50), (14, 0), 22)):
        rows += [
            {"H_ID": household_id, "P_ID": 1, "W_ID": 1, "W_ZWECK": 1, "hvm_imp": 4,
             "W_FOLGETAG": 0, "W_SZS": out_hour, "W_SZM": out_minute, "W_AZS": in_hour,
             "W_AZM": in_minute, "wegkm_imp": 12.0, "wegmin_imp1": 10.0, "W_GEW": 1.0},
            {"H_ID": household_id, "P_ID": 1, "W_ID": 2, "W_ZWECK": 8, "hvm_imp": 4,
             "W_FOLGETAG": 0, "W_SZS": back_hour, "W_SZM": 0, "W_AZS": back_hour, "W_AZM": 20,
             "wegkm_imp": 12.0, "wegmin_imp1": 20.0, "W_GEW": 1.0},
        ]
    return (pd.concat([persons, extra_persons], ignore_index=True),
            pd.concat([wege, pd.DataFrame(rows)], ignore_index=True))


def _run_srv_mapped_with_early_and_late_workers(**keyword):
    from braunschweig.popsim.departure_time_model import load_departure_time_reference

    persons, wege = _persons_and_wege_with_early_and_late_workers()
    # min_model_n=1: the eight-person fixture is far below the production ranking-base size (see
    # test_run_with_srv_mapped_uses_the_model).
    return trips_stage.run(
        persons, wege, random_seed=20260910, departure_time_model="srv_mapped",
        departure_time_reference=load_departure_time_reference(SRV_REFERENCE_DIR),
        departure_time_min_model_n=1, **keyword)


def test_run_keeps_every_work_time_class():
    """With the class guard on, the model moves no worker into another work-time class, early and
    late shift workers included (issue #709). The class is read at the recorded offset (the
    written table) and at offset 0 (the table as built, before the model)."""
    from braunschweig.popsim.departure_time_model import OFFSET_COLUMN, classes_at_offset

    table = _run_srv_mapped_with_early_and_late_workers(departure_time_keep_work_time_class=True)
    offset = table.groupby("person_id")[OFFSET_COLUMN].first()
    before = classes_at_offset(table, -offset)
    after = classes_at_offset(table, 0.0 * offset)
    assert before.loc[[7, 8]].tolist() == ["early", "late"]      # the fixture does carry shifts
    assert (before == after).all()
    # The shift workers were moved (de-rounded), not all left on the last step "unshifted".
    assert (offset.loc[[7, 8]] != 0).any()

    # What run() hands execute() for the stage info: strict JSON, with the guard's counts.
    info = table.attrs[trips_stage.DEPARTURE_TIME_INFO_KEY]
    json.dumps(info, allow_nan=False)
    assert info["model"] == "srv_mapped" and info["n_persons"] == len(offset)
    by_class = info["class_guard"]["by_class"]
    assert by_class["early"]["persons"] == by_class["late"]["persons"] == 1
    assert sum(entry["persons"] for entry in by_class.values()) == len(offset)


def test_run_without_the_guard_is_todays_table():
    """The OFF path: keyword False is byte-identical to the call without the keyword."""
    default = _run_srv_mapped_with_early_and_late_workers()
    explicit = _run_srv_mapped_with_early_and_late_workers(
        departure_time_keep_work_time_class=False)
    pd.testing.assert_frame_equal(default, explicit)


def test_run_without_the_guard_moves_a_shift_worker_out_of_the_class():
    """Positive control of the test above: on this fixture the unguarded model DOES move a shift
    worker out of the class, so the guarded run keeps the class by the guard and not by luck."""
    from braunschweig.popsim.departure_time_model import OFFSET_COLUMN, classes_at_offset

    table = _run_srv_mapped_with_early_and_late_workers()
    offset = table.groupby("person_id")[OFFSET_COLUMN].first()
    assert not (classes_at_offset(table, -offset) == classes_at_offset(table, 0.0 * offset)).all()


def test_run_rejects_an_unknown_departure_time_model():
    persons, wege = _persons_and_wege_with_person_attributes()
    with pytest.raises(ValueError, match="unknown model"):
        trips_stage.run(persons, wege, random_seed=1, departure_time_model="quantile")


def test_trips_stage_configure_registers_the_departure_time_keys():
    from braunschweig.popsim.stage import (
        DEFAULT_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS, DEFAULT_DEPARTURE_TIME_MIN_MODEL_N,
        DEFAULT_DEPARTURE_TIME_MIN_REFERENCE_N, DEFAULT_DEPARTURE_TIME_MODEL,
        KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS, KEY_DEPARTURE_TIME_MIN_MODEL_N,
        KEY_DEPARTURE_TIME_MIN_REFERENCE_N, KEY_DEPARTURE_TIME_MODEL,
    )
    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)
    assert ctx.calls[KEY_DEPARTURE_TIME_MODEL] == DEFAULT_DEPARTURE_TIME_MODEL == "eqasim_uniform"
    assert ctx.calls[KEY_DEPARTURE_TIME_MIN_REFERENCE_N] == DEFAULT_DEPARTURE_TIME_MIN_REFERENCE_N
    assert ctx.calls[KEY_DEPARTURE_TIME_MIN_MODEL_N] == DEFAULT_DEPARTURE_TIME_MIN_MODEL_N
    assert (ctx.calls[KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS]
            == DEFAULT_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS)
    # The class guard (issue #709) is declared on; execute hands it to build_trips.
    from braunschweig.popsim.stage.config_keys import KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS
    assert ctx.calls[KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS] is True
    # The reference lives under data_path; the stage must declare that key to read it.
    assert "data_path" in ctx.calls


@pytest.mark.parametrize("configured", [True, False])
def test_execute_and_the_mid_adapter_hand_the_class_guard_to_run(monkeypatch, configured):
    """The class guard travels config -> ``execute`` -> ``build_trips`` of the active source -> ``run``
    (issue #709); a link that dropped it would leave the production switch without effect."""
    from braunschweig.popsim import sources
    from braunschweig.popsim.stage.config_keys import (KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS,
                                                       KEY_DONOR_MATCH_EDUCATION_ROLE,
                                                       KEY_KEEP_OVERNIGHT_OPEN_ENDS)

    persons, wege = _persons_and_wege()
    seen = {}

    def fake_run(*_args, **kwargs):
        seen["run"] = kwargs["departure_time_keep_work_time_class"]
        return pd.DataFrame()

    monkeypatch.setattr(trips_stage, "run", fake_run)
    sources.get_source("mid").build_trips(
        persons, wege, random_seed=1, departure_time_keep_work_time_class=configured)
    assert seen.pop("run") is configured

    class _Source:
        name = "recording"

        def load_donor(self, _mid_dir):
            return None, None, wege

        def build_trips(self, *_args, **kwargs):
            seen["build_trips"] = kwargs["departure_time_keep_work_time_class"]
            return pd.DataFrame()

    monkeypatch.setattr(sources, "get_source", lambda _name: _Source())
    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)
    values = dict(ctx.calls)
    values.update({"random_seed": 1, "data_path": "unused", "braunschweig.population.popsim.mid_dir": "unused",
                   KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS: configured,
                   # the overnight answers file and the diary-compatibility evidence (it needs
                   # the raw Wege column pkw_fmf) are not part of this plumbing test
                   KEY_KEEP_OVERNIGHT_OPEN_ENDS: False, KEY_DONOR_MATCH_EDUCATION_ROLE: False})

    class _ExecuteContext:
        def config(self, key):
            return values[key]

        def stage(self, name):
            assert name == "persons"
            return persons

        def set_info(self, name, value):
            pass

    trips_stage.execute(_ExecuteContext())
    assert seen["build_trips"] is configured


@pytest.mark.parametrize("model, carried", [("derounded", True), ("eqasim_uniform", False),
                                             ("derounded", False)])
def test_execute_reports_the_departure_time_diagnostics_as_stage_info(monkeypatch, model, carried):
    """``execute`` moves what ``run`` attached to the trip table into the stage info (persisted by
    synpp in pipeline.json, so a run manifest can cite the class guard), and takes it off the
    returned frame. ``None`` is legitimate only for the eqasim jitter (an adapter such as ENTD
    applies it itself); for a model of this module a missing record raises."""
    from braunschweig.popsim import sources
    from braunschweig.popsim.stage.config_keys import (KEY_DEPARTURE_TIME_MODEL,
                                                       KEY_DONOR_MATCH_EDUCATION_ROLE,
                                                       KEY_KEEP_OVERNIGHT_OPEN_ENDS)

    persons, wege = _persons_and_wege()
    record = {"model": model, "n_persons": 2, "n_persons_by_level": {},
              "class_guard": {"by_class": {}, "n_class_changed": 0,
                              "n_persons_mapping_applied": None}}
    built = pd.DataFrame({"person_id": [1, 2]})
    if carried:
        built.attrs[trips_stage.DEPARTURE_TIME_INFO_KEY] = record

    class _Source:
        name = "recording"

        def load_donor(self, _mid_dir):
            return None, None, wege

        def build_trips(self, *_args, **_kwargs):
            return built

    monkeypatch.setattr(sources, "get_source", lambda _name: _Source())
    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)
    values = dict(ctx.calls)
    values.update({"random_seed": 1, "data_path": "unused",
                   "braunschweig.population.popsim.mid_dir": "unused",
                   KEY_DEPARTURE_TIME_MODEL: model, KEY_KEEP_OVERNIGHT_OPEN_ENDS: False,
                   # the diary-compatibility evidence needs the raw Wege column pkw_fmf
                   KEY_DONOR_MATCH_EDUCATION_ROLE: False})
    info = {}

    class _ExecuteContext:
        def config(self, key):
            return values[key]

        def stage(self, name):
            return persons

        def set_info(self, name, value):
            info[name] = value

    if model != "eqasim_uniform" and not carried:
        with pytest.raises(RuntimeError, match=trips_stage.DEPARTURE_TIME_INFO_KEY):
            trips_stage.execute(_ExecuteContext())
        return
    assert trips_stage.execute(_ExecuteContext()) is built
    assert info == {trips_stage.DEPARTURE_TIME_INFO_KEY: record if carried else None}
    assert trips_stage.DEPARTURE_TIME_INFO_KEY not in built.attrs


def test_departure_time_model_default_agrees_with_the_model_module():
    """``config_keys`` is a leaf by contract, so it repeats the OFF model name as a literal --
    pin it equal to the model module's own constant (same treatment as the passive-escort gap
    default), or the two homes can silently disagree on what "off" means."""
    from braunschweig.popsim.departure_time_model import MODEL_EQASIM_UNIFORM
    from braunschweig.popsim.stage.config_keys import DEFAULT_DEPARTURE_TIME_MODEL

    assert DEFAULT_DEPARTURE_TIME_MODEL == MODEL_EQASIM_UNIFORM


def test_execute_raises_naming_the_key_when_the_srv_reference_is_missing(tmp_path):
    """No silent fallback to ``eqasim_uniform``: a configured ``srv_mapped`` run whose committed
    reference is not under ``data_path`` must ABORT with a message naming both the expected path
    and the config key that requires it (CLAUDE.md fallback transparency)."""
    from braunschweig.popsim.stage.config_keys import KEY_DEPARTURE_TIME_MODEL

    ctx = _RecordingConfigureContext()
    trips_stage.configure(ctx)
    values = dict(ctx.calls)
    values.update({"random_seed": 1, "data_path": str(tmp_path),
                   KEY_DEPARTURE_TIME_MODEL: "srv_mapped",
                   "braunschweig.population.popsim.mid_dir": str(tmp_path)})

    class _ExecuteContext:
        def config(self, key):
            return values[key]

        def stage(self, name):
            raise AssertionError(f"stage {name!r} must not be read before the reference check")

    with pytest.raises(FileNotFoundError) as excinfo:
        trips_stage.execute(_ExecuteContext())
    message = str(excinfo.value)
    assert KEY_DEPARTURE_TIME_MODEL in message
    assert str(tmp_path) in message


def test_entd_source_rejects_the_departure_time_model():
    """The ENTD trip build has its own jitter path and never reaches ``trips_stage.run``, so a
    non-default model must RAISE naming the key rather than sit silently unapplied."""
    from braunschweig.popsim.sources.entd import EntdSource
    with pytest.raises(ValueError, match="departure_time_model"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            departure_time_model="srv_mapped",
        )


def _with_unused_mid_wege_columns(wege):
    """``wege`` plus the first five UNUSED_MID_WEGE_COLUMNS, filled with row-varying values."""
    from braunschweig.popsim.unused_mid_wege_columns import UNUSED_MID_WEGE_COLUMNS
    extended = wege.copy()
    for offset, column in enumerate(UNUSED_MID_WEGE_COLUMNS[:5]):
        extended[column] = np.arange(len(extended)) + 100 * offset
    return extended


def test_execute_hands_the_mid_trip_build_the_wege_without_the_unused_columns(tmp_path,
                                                                            monkeypatch):
    """ADR-0138: execute() drops the never-read MiD Wege columns BEFORE the trip build (and
    its persons x Wege join) sees the donor Wege, and passes every other column through as
    delivered -- values, dtypes and column order."""
    from braunschweig.popsim.sources.mid import MidSource
    from braunschweig.popsim.unused_mid_wege_columns import UNUSED_MID_WEGE_COLUMNS
    persons, wege = _persons_and_wege_with_person_attributes()
    delivered = _with_unused_mid_wege_columns(wege)
    delivered["pkw_fmf"] = np.resize([3, 2], len(delivered))
    handed = {}
    built = pd.DataFrame({"built": ["trip table"]})

    def load_donor(self, data_dir, **kwargs):
        return pd.DataFrame({"H_ID": [10]}), pd.DataFrame({"P_ID": [1]}), delivered

    def build_trips(self, persons_frame, donor_trips, **kwargs):
        handed["donor_trips"] = donor_trips
        return built

    monkeypatch.setattr(MidSource, "load_donor", load_donor)
    monkeypatch.setattr(MidSource, "build_trips", build_trips)
    configure_context = _RecordingConfigureContext()
    trips_stage.configure(configure_context)
    values = dict(configure_context.calls)
    values["braunschweig.population.popsim.donor_match_education_role"] = False
    values.update({"random_seed": 1, "data_path": str(tmp_path),
                   "braunschweig.population.popsim.mid_dir": str(tmp_path),
                   # The column drop is independent of the overnight open-day-end flag.
                   "braunschweig.population.popsim.keep_overnight_open_ends": False})

    class _ExecuteContext:
        def config(self, key):
            return values[key]

        def stage(self, name):
            assert name == "persons", name
            return persons

        def set_info(self, name, value):
            pass

    assert trips_stage.execute(_ExecuteContext()) is built
    assert not set(UNUSED_MID_WEGE_COLUMNS) & set(handed["donor_trips"].columns)
    pd.testing.assert_frame_equal(handed["donor_trips"], wege)


def _production_like_persons_and_wege(seed=20260928):
    """Synthetic donors and persons that reach every trip-build path extras pass through.

    Built for ADR-0138's equivalence test: coded (701) times on some legs, so stage A (own
    ``wegmin_imp1``) and stage B (``chain_donor_id``) both run; rbW legs and leading arrive-home
    legs for the two drops; chains that do not end at home, so closures are synthesised with the
    empirical dwell; children with passive escort legs (W_ZWECK 13) next to adults of their
    household, so the pairing runs. The Wege frame carries EVERY listed column, interleaved with
    the read ones the way the delivery orders them, in mixed dtypes (int, float with NaN, text
    with blanks), as ``read_csv(low_memory=False)`` can produce them.
    """
    from braunschweig.popsim.unused_mid_wege_columns import UNUSED_MID_WEGE_COLUMNS
    rng = np.random.RandomState(seed)
    wege_rows, donors = [], []
    for household_id in range(1, 61):
        ages = [int(rng.randint(25, 70))] + [
            int(rng.choice([int(rng.randint(3, 17)), int(rng.randint(18, 80))]))
            for _ in range(rng.randint(0, 4))]
        household_start_hour = int(rng.randint(6, 10))
        for person_index, age in enumerate(ages, start=1):
            donors.append((household_id, person_index, age))
            n_legs = int(rng.choice([0, 2, 2, 3, 3, 4, 5]))
            coded, leading_home, ends_home = rng.rand() < 0.15, rng.rand() < 0.05, rng.rand() < 0.8
            minute = household_start_hour * 60 + int(rng.randint(0, 30))
            for leg in range(1, n_legs + 1):
                if (leg == 1 and leading_home) or (leg == n_legs and ends_home):
                    zweck = 8
                elif age < 18 and leg == 1:
                    zweck = int(rng.choice([13, 11, 12, 13]))
                else:
                    zweck = int(rng.choice([1, 2, 3, 4, 5, 6, 7, 10, 14, 15, 16, 99]))
                duration = int(rng.randint(5, 50))
                start_hour, start_minute = divmod(minute, 60)
                end_hour, end_minute = divmod(minute + duration, 60)
                rbw, leg_minutes = 0, float(duration)
                if coded and leg == 2:
                    start_hour = start_minute = end_hour = end_minute = 701
                    rbw = 1 if rng.rand() < 0.4 else 0
                    if rbw == 0 and rng.rand() < 0.5:
                        leg_minutes = np.nan
                wege_rows.append({
                    "H_ID": household_id, "P_ID": person_index, "W_ID": leg, "W_ZWECK": zweck,
                    "hvm_imp": int(rng.randint(1, 6)), "W_SZS": start_hour, "W_SZM": start_minute,
                    "W_AZS": end_hour, "W_AZM": end_minute,
                    "wegkm_imp": float(rng.randint(1, 300)) / 10.0, "wegmin_imp1": leg_minutes,
                    "W_RBW": rbw, "W_SO1": 2 if (leg == 1 and leading_home) else 1,
                    "HP_ALTER": age, "W_GEW": float(rng.rand() + 0.5),
                    # MiD's next-day flag: 701 on a coded summary leg, 0 elsewhere (stage A reads it).
                    "W_FOLGETAG": 701 if (coded and leg == 2) else 0,
                })
                minute += duration + int(rng.randint(20, 240))
    wege = pd.DataFrame(wege_rows)
    listed_values = {}
    for index, column in enumerate(UNUSED_MID_WEGE_COLUMNS):
        if index % 3 == 0:
            listed_values[column] = rng.randint(0, 1000, len(wege))
        elif index % 3 == 1:
            values = rng.rand(len(wege))
            values[rng.rand(len(wege)) < 0.2] = np.nan
            listed_values[column] = values
        else:
            listed_values[column] = pd.Series(rng.choice(["1", "2", " ", "x"], len(wege)),
                                              dtype=object).to_numpy()
    # One concat instead of one insert per column: a delivery read by read_csv is not fragmented
    # either, and a fragmented frame would only add PerformanceWarnings downstream.
    read = list(wege.columns)
    wege = pd.concat([wege, pd.DataFrame(listed_values, index=wege.index)], axis=1)
    listed = list(UNUSED_MID_WEGE_COLUMNS)
    step = len(listed) // len(read) + 1
    interleaved = []
    for position, column in enumerate(read):
        interleaved += [column] + listed[position * step:(position + 1) * step]
    # .copy() consolidates the blocks, as a frame read by read_csv is consolidated.
    wege = wege[interleaved].copy()

    picks = (pd.DataFrame(donors, columns=["H_ID", "P_ID", "age"])
             .sample(n=300, replace=True, random_state=7).reset_index(drop=True))
    persons = pd.DataFrame({
        "person_id": np.arange(len(picks)),
        "H_ID": picks["H_ID"].to_numpy(), "P_ID": picks["P_ID"].to_numpy(),
        "source_H_ID": picks["H_ID"].to_numpy(), "source_P_ID": picks["P_ID"].to_numpy(),
        "age": picks["age"].to_numpy(), "HP_ALTER": picks["age"].to_numpy(),
        "sex": rng.randint(1, 3, len(picks)),
        "employed": (picks["age"].between(20, 65) & (rng.rand(len(picks)) < 0.7)).to_numpy(),
        "P_TAET": rng.randint(1, 11, len(picks)),
        "socioprofessional_class": rng.randint(1, 5, len(picks)),
        "ZENSUS100m": rng.choice(["c1", "c2", "c3"], len(picks)),
        "RegioStaR7": rng.choice([71, 72, 73], len(picks)),
        "household_id": picks["H_ID"].to_numpy() * 10 + rng.randint(0, 3, len(picks)),
    })
    return persons, wege


@pytest.mark.parametrize("vectorized_validation", [True, False])
def test_run_output_does_not_depend_on_the_unused_mid_wege_columns(vectorized_validation):
    """ADR-0138: under the production flag set, dropping every listed column before the trip
    build changes nothing else in the trip table -- values, dtypes, row order and the relative
    order of the remaining columns are what the build produces while the columns are still there
    (it then only carries them as extras). Both plan-validation paths are checked."""
    from braunschweig.popsim.departure_time_model import load_departure_time_reference
    from braunschweig.popsim.unused_mid_wege_columns import (
        UNUSED_MID_WEGE_COLUMNS, drop_unused_mid_wege_columns)
    persons, wege = _production_like_persons_and_wege()
    production_flags = dict(
        random_seed=20260928, escort_purpose=True, escort_passive_education=True,
        explicit_round_trip_purposes=True, exclude_rbw_legs=True,
        drop_leading_arrive_home_leg=True, closure_dwell_model="empirical",
        closure_dwell_min_obs=30, w_zweck_10_as_leisure=True, escort_passive_from_adult=True,
        passive_pair_max_gap_minutes=15.0, passive_pair_adult_min_age_years=18,
        departure_time_model="srv_mapped",
        departure_time_reference=load_departure_time_reference(SRV_REFERENCE_DIR),
        departure_time_min_reference_n=200, departure_time_min_model_n=50,
        departure_time_max_median_shift_hours=2.0,
        vectorized_validation=vectorized_validation,
    )

    full = trips_stage.run(persons, wege, **production_flags)
    narrowed = trips_stage.run(
        persons, drop_unused_mid_wege_columns(wege, log_tag="[test]"), **production_flags)

    # The fixture reaches the paths extras travel through (else the equality proves little).
    assert full["is_synthetic_closure"].sum() > 0
    assert full["chain_donor_id"].notna().sum() > 0
    assert (full["passive_pair_status"] == "paired").sum() > 0
    assert set(full.columns) - set(narrowed.columns) == set(UNUSED_MID_WEGE_COLUMNS)
    assert list(narrowed.columns) == [column for column in full.columns
                                      if column in set(narrowed.columns)]
    pd.testing.assert_frame_equal(narrowed, full[list(narrowed.columns)])


def test_trips_stage_configure_refuses_the_incomplete_round_trip_off_arm():
    """Review of #598: with the flag wired, the False arm became reachable, but the passive
    pairing, the other-subtype decider and the participation seed still map 14/15/16 to leisure,
    so the arm must fail before PopulationSim runs instead of building a mixed population."""
    ctx = _RecordingConfigureContext(values={"explicit_round_trip_purposes": False})
    with pytest.raises(ValueError, match="explicit_round_trip_purposes"):
        trips_stage.configure(ctx)


# ---------------------------------------------------------------------------
# Overnight open day end (issue #694): keep_overnight_open_ends / overnight_answers.
# ---------------------------------------------------------------------------

def _overnight_fixture(p_streise):
    """One donor whose diary ends at leisure (a closure is needed when the day is closed),
    with the diary columns the open-end decision reads, plus its MiD overnight answer."""
    persons, wege = _persons_and_wege_not_ending_home()
    wege = wege.assign(W_RBW=[0, 0], W_SO1=[1, 1])
    answers = pd.DataFrame({"H_ID": [10], "P_ID": [1], "P_STREISE": [p_streise]})
    # What load_overnight_answers does in production: the frame carries the warn threshold.
    answers.attrs["overnight_max_no_answer_share"] = 0.20
    return persons, wege, answers


def test_keep_overnight_open_ends_off_is_byte_identical():
    """OFF ignores the answers entirely: the donor reports an overnight trip (code 2) and its
    diary ends away, so a closure is appended exactly as under the previous signature."""
    persons, wege, answers = _overnight_fixture(2)
    before = trips_stage.run(persons, wege, random_seed=1)
    off = trips_stage.run(persons, wege, random_seed=1,
                          keep_overnight_open_ends=False, overnight_answers=answers)
    assert before["is_synthetic_closure"].any(), "fixture must need a closure, else OFF is vacuous"
    pd.testing.assert_frame_equal(before, off)


def test_on_leaves_the_overnight_day_open(caplog):
    persons, wege, answers = _overnight_fixture(2)
    with caplog.at_level(logging.INFO):
        on = trips_stage.run(persons, wege, random_seed=1,
                             keep_overnight_open_ends=True, overnight_answers=answers)
    assert not on["is_synthetic_closure"].any()
    assert len(on) == 2 and on["following_purpose"].iloc[-1] != "home"
    assert "keeps_open_end" not in on.columns  # a build-time helper, not part of the stage output
    assert any("kept open" in r.getMessage() and "1/1" in r.getMessage() for r in caplog.records)
    # The same donor without an overnight trip is closed as before.
    persons, wege, answers = _overnight_fixture(1)
    closed = trips_stage.run(persons, wege, random_seed=1,
                             keep_overnight_open_ends=True, overnight_answers=answers)
    assert closed["is_synthetic_closure"].any()


def test_on_with_only_unusable_answers_closes_every_day_and_warns(caplog):
    """Fallback transparency: every donor has P_STREISE 610 ("no usable answer"), so nothing can
    be kept open. The day is closed as before AND the stage says so loudly, instead of the
    feature silently doing nothing."""
    persons, wege, answers = _overnight_fixture(610)
    with caplog.at_level(logging.INFO):
        out = trips_stage.run(persons, wege, random_seed=1,
                              keep_overnight_open_ends=True, overnight_answers=answers)
    assert out["is_synthetic_closure"].any()
    assert any(r.levelno >= logging.WARNING and "overnight_open_end" in r.getMessage()
               for r in caplog.records)


def test_on_without_answers_raises():
    persons, wege, _ = _overnight_fixture(2)
    with pytest.raises(ValueError, match="overnight_answers"):
        trips_stage.run(persons, wege, random_seed=1, keep_overnight_open_ends=True)


def test_seed_trip_class_equals_the_realised_trip_count_for_every_kind_of_overnight_donor():
    """Spec section 7 gate: the trip_class seed and the trip build take ONE decision per donor.

    Four MiD donors, each the plan source of one synthetic person, go through the seed path
    (compute_diary_facts -> attach_plan_source_facts -> attach_src_keeps_open_end ->
    derive_trip_class_seed) and through trips_stage.run. The seed class must be the class of the
    realised trip count. Hand-computed: A leaves on a trip and ends away (kept open, 2 trips, class
    1-2); B ends away without an overnight trip (closed, 2 + 1 = 3 trips, class 3-4); C is a middle
    day of a trip (stays closed, 3 trips); D starts by arriving home, then ends away (kept open, the
    leading leg is dropped, 2 trips). A one-sided +1 or a missed leading-leg drop changes a class.
    Also stands in for the registration check of the overnight keys: the execute() test below reads
    every key from the keys configure() declared.
    """
    from braunschweig.popsim import diary_facts, overnight_open_end
    from braunschweig.popsim.mid import participation

    def legs(h, zwecke, so1):
        n = len(zwecke)
        return pd.DataFrame({
            "H_ID": h, "P_ID": 1, "W_ID": range(1, n + 1), "W_ZWECK": zwecke, "W_RBW": 0,
            "W_SO1": so1, "hvm_imp": 4, "W_FOLGETAG": 0, "W_SZS": [8 + 2 * i for i in range(n)], "W_SZM": 0,
            "W_AZS": [8 + 2 * i for i in range(n)], "W_AZM": 30, "wegkm_imp": 5.0,
            "wegmin_imp1": 20.0, "W_GEW": 1.0})
    wege = pd.concat([
        legs(1, [1, 7], 1),        # A: work, leisure; day starts at home
        legs(2, [1, 7], 1),        # B: same diary, no overnight trip
        legs(3, [1, 7], 2),        # C: day starts away from home, first leg goes to work
        legs(4, [8, 1, 7], 2),     # D: day starts by arriving home, then work, leisure
    ], ignore_index=True)
    streise = {1: 2, 2: 1, 3: 2, 4: 2}  # P_STREISE per donor household
    answers = pd.DataFrame({"H_ID": list(streise), "P_ID": 1, "P_STREISE": list(streise.values())})
    answers.attrs[overnight_open_end.MAX_NO_ANSWER_SHARE_ATTR] = 0.20
    donors = pd.DataFrame({
        "H_ID": [1, 2, 3, 4], "P_ID": 1, "member_imputed": False,
        "source_H_ID": [1, 2, 3, 4], "source_P_ID": 1, "anzwege1": [2, 2, 2, 3],
        "alter_gr1": 3, "mobil": 1})

    flags = overnight_open_end.overnight_trip_flags(answers)
    facts = diary_facts.compute_diary_facts(wege)
    seed_input = overnight_open_end.attach_src_keeps_open_end(
        diary_facts.attach_plan_source_facts(donors, facts), flags)
    seeded = participation.derive_trip_class_seed(
        seed_input, rng=np.random.RandomState(0), counts_closure=True,
        drop_leading_arrive_home_leg=True, keep_overnight_open_ends=True)

    persons = pd.DataFrame({"person_id": [1, 2, 3, 4], "H_ID": [1, 2, 3, 4], "P_ID": 1})
    table = trips_stage.run(persons, wege, random_seed=1, drop_leading_arrive_home_leg=True,
                            keep_overnight_open_ends=True, overnight_answers=answers)
    realised = table.groupby("person_id").size().reindex([1, 2, 3, 4])

    def trip_class(n_trips):  # the documented classes: 0 / 1-2 / 3-4 / 5+
        return 0 if n_trips == 0 else 1 if n_trips <= 2 else 2 if n_trips <= 4 else 3
    assert realised.tolist() == [2, 3, 3, 2]
    assert seeded["trip_class"].tolist() == [trip_class(n) for n in realised]


def test_entd_source_rejects_keep_overnight_open_ends():
    from braunschweig.popsim.sources.entd import EntdSource
    with pytest.raises(NotImplementedError, match="keep_overnight_open_ends"):
        EntdSource().build_trips(
            pd.DataFrame({"person_id": []}), pd.DataFrame(), random_seed=1,
            keep_overnight_open_ends=True,
        )


def test_execute_reads_the_answers_only_when_the_flag_is_on(tmp_path, monkeypatch):
    """ON: execute() loads the MiD overnight answers and hands them to the build; OFF reads nothing."""
    from braunschweig.popsim import overnight_open_end
    from braunschweig.popsim.sources.mid import MidSource
    from braunschweig.popsim.stage.config_keys import KEY_KEEP_OVERNIGHT_OPEN_ENDS
    persons, wege, answers = _overnight_fixture(2)
    loaded = []
    handed = {}
    built = pd.DataFrame({"built": [True]})

    def load_answers(mid_dir, *, max_no_answer_share):
        loaded.append((mid_dir, max_no_answer_share))
        return answers

    def build_trips(self, persons_frame, donor_trips, **kwargs):
        handed.update(kwargs)
        return built

    monkeypatch.setattr(overnight_open_end, "load_overnight_answers", load_answers)
    monkeypatch.setattr(MidSource, "load_donor",
                        lambda self, d, **k: (pd.DataFrame(), pd.DataFrame(), wege))
    monkeypatch.setattr(MidSource, "build_trips", build_trips)
    configure_context = _RecordingConfigureContext()
    trips_stage.configure(configure_context)

    def execute_with(flag):
        values = dict(configure_context.calls)
        values.update({"random_seed": 1, "data_path": str(tmp_path),
                       "braunschweig.population.popsim.mid_dir": str(tmp_path),
                       KEY_KEEP_OVERNIGHT_OPEN_ENDS: flag,
                       "braunschweig.population.popsim.donor_match_education_role": False})

        class _Ctx:
            def config(self, key):
                return values[key]

            def stage(self, name):
                return persons

            def set_info(self, name, value):
                pass
        return trips_stage.execute(_Ctx())

    loaded.clear()
    assert execute_with(False) is built
    assert loaded == [] and handed["keep_overnight_open_ends"] is False
    assert handed["overnight_answers"] is None
    assert execute_with(True) is built
    # the warn threshold reaches the loader from the declared (default) config value
    assert loaded == [(str(tmp_path), 0.20)] and handed["keep_overnight_open_ends"] is True
    assert handed["overnight_answers"] is answers


def test_open_end_decision_does_not_depend_on_the_dropped_wege_columns():
    """Pins the column contract: execute() drops the unused MiD Wege columns before the trip build,
    the commute-day stage keeps the full frame; both must reach the SAME per-donor decision.
    load_mid_wege itself adds no filter or normalisation (it reads every column as delivered)."""
    from braunschweig.popsim.unused_mid_wege_columns import (
        UNUSED_MID_WEGE_COLUMNS, drop_unused_mid_wege_columns)
    wege = pd.DataFrame({
        "H_ID": [10, 10, 20, 20, 30], "P_ID": [1, 1, 1, 1, 1], "W_ID": [1, 2, 1, 2, 1],
        "W_ZWECK": [1, 7, 1, 8, 7], "W_RBW": [0, 0, 0, 0, 0], "W_SO1": [1, 1, 1, 1, 1],
        "wegkm_imp": [5.0] * 5,
    })
    wege = pd.concat([wege, pd.DataFrame(
        {column: range(5) for column in UNUSED_MID_WEGE_COLUMNS[:5]})], axis=1)
    answers = pd.DataFrame({"H_ID": [10, 20, 30], "P_ID": [1, 1, 1], "P_STREISE": [2, 2, 1]})
    answers.attrs["overnight_max_no_answer_share"] = 0.20
    narrowed = drop_unused_mid_wege_columns(wege, log_tag="[test]")
    assert set(UNUSED_MID_WEGE_COLUMNS[:5]).isdisjoint(narrowed.columns)
    from_raw = trips_stage.build_open_end_donors(wege, answers)
    from_narrowed = trips_stage.build_open_end_donors(narrowed, answers)
    assert from_raw.tolist() == [True, False, False]  # only the overnight donor ending away
    pd.testing.assert_series_equal(from_raw, from_narrowed)
