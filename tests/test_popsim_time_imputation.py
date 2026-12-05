"""Tests for cascade stage A time imputation (braunschweig.popsim.time_imputation).

MiD rbW chains (time code 701) and k.A. chains (code 99) have NaN times after
mid_time_seconds, but their purposes, modes and the MiD-imputed per-trip
duration ``wegmin_imp1`` (minutes) are real.  Stage A keeps the person's own
chain and imputes ONLY the times: the first departure and the between-trip
activity durations are drawn from empirical pools built from the valid persons
in the same table.  Tiny synthetic fixtures only.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim.time_imputation import impute_chain_times


def _base_frame(rows: list[dict]) -> pd.DataFrame:
    """Build a minimal trips frame with the columns stage A consumes."""
    df = pd.DataFrame(rows)
    for col in ("departure_time", "arrival_time", "activity_duration",
                "trip_duration", "wegmin_imp1"):
        if col in df.columns:
            df[col] = df[col].astype(float)
    return df


def _valid_person(person_id: str, dep0_s: float, purposes: list[str],
                  trip_s: float = 600.0, activity_s: float = 28200.0) -> list[dict]:
    """Rows for one VALID person: sequential trips, real times, no NaN."""
    rows = []
    dep = dep0_s
    for i, purpose in enumerate(purposes):
        arr = dep + trip_s
        is_last = i == len(purposes) - 1
        rows.append({
            "person_id": person_id, "W_ID": i + 1,
            "departure_time": dep, "arrival_time": arr,
            "trip_duration": trip_s,
            "activity_duration": float("nan") if is_last else activity_s,
            "following_purpose": purpose,
            "wegmin_imp1": trip_s / 60.0,
        })
        dep = arr + activity_s
    return rows


def _nan_time_person(person_id: str, purposes: list[str],
                     wegmin: list[float]) -> list[dict]:
    """Rows for one NaN-time (coded-time) person: real wegmin_imp1, NaN times."""
    return [{
        "person_id": person_id, "W_ID": i + 1,
        "departure_time": float("nan"), "arrival_time": float("nan"),
        "trip_duration": float("nan"), "activity_duration": float("nan"),
        "following_purpose": purpose, "wegmin_imp1": wegmin[i],
    } for i, purpose in enumerate(purposes)]


MAX_PLAN_S = 36 * 3600.0


def test_impute_reconstructs_chain_from_own_durations_and_pools():
    # One valid person provides the pools: first departure 08:00 (work),
    # activity duration 30600s at work.  One nan-time person, 2 trips,
    # wegmin_imp1 = 10 and 15 minutes (work then home).
    rows = _valid_person("v1", 8 * 3600.0, ["work", "home"],
                         trip_s=600.0, activity_s=30600.0)
    rows += _nan_time_person("n1", ["work", "home"], [10.0, 15.0])
    df = _base_frame(rows)

    out, report = impute_chain_times(
        df, {"n1"}, rng=np.random.RandomState(0),
        max_plan_time_seconds=MAX_PLAN_S,
    )

    assert report.n_candidates == 1
    assert report.n_imputed == 1
    assert report.n_skipped == 0
    assert report.imputed_persons == {"n1"}

    chain = out[out["person_id"] == "n1"].sort_values("W_ID")
    dep = chain["departure_time"].to_numpy()
    arr = chain["arrival_time"].to_numpy()
    assert not np.isnan(dep).any() and not np.isnan(arr).any()
    # dep_0 must come from the first-departure pool (only one value: 08:00).
    assert dep[0] == 8 * 3600.0
    # arr_i = dep_i + wegmin_imp1_i * 60 (the person's OWN MiD durations).
    assert arr[0] == dep[0] + 10.0 * 60.0
    assert arr[1] == dep[1] + 15.0 * 60.0
    # Monotone chain: next departure after previous arrival.
    assert dep[1] >= arr[0]
    # trip_duration recomputed from the imputed times.
    assert (chain["trip_duration"].to_numpy() == arr - dep).all()
    # The valid person's rows are untouched.
    v1 = out[out["person_id"] == "v1"].sort_values("W_ID")
    assert v1["departure_time"].iloc[0] == 8 * 3600.0


def test_impute_is_deterministic_per_seed():
    # Several valid persons -> pools with multiple distinct values, so two
    # different seeds (almost surely) produce different chains while the same
    # seed always reproduces identical times.
    rows: list[dict] = []
    for i, dep0_h in enumerate([6, 7, 8, 9, 10]):
        rows += _valid_person(f"v{i}", dep0_h * 3600.0, ["work", "home"],
                              trip_s=600.0 + 60.0 * i,
                              activity_s=20000.0 + 1000.0 * i)
    rows += _nan_time_person("n1", ["work", "home"], [10.0, 15.0])
    df = _base_frame(rows)

    out_a, _ = impute_chain_times(df, {"n1"}, rng=np.random.RandomState(7),
                                  max_plan_time_seconds=MAX_PLAN_S)
    out_b, _ = impute_chain_times(df, {"n1"}, rng=np.random.RandomState(7),
                                  max_plan_time_seconds=MAX_PLAN_S)
    out_c, _ = impute_chain_times(df, {"n1"}, rng=np.random.RandomState(8),
                                  max_plan_time_seconds=MAX_PLAN_S)

    times_a = out_a.loc[out_a["person_id"] == "n1",
                        ["departure_time", "arrival_time"]].to_numpy()
    times_b = out_b.loc[out_b["person_id"] == "n1",
                        ["departure_time", "arrival_time"]].to_numpy()
    times_c = out_c.loc[out_c["person_id"] == "n1",
                        ["departure_time", "arrival_time"]].to_numpy()
    assert (times_a == times_b).all()
    assert (times_a != times_c).any()


def test_impute_skips_person_when_chain_exceeds_plan_bound():
    # The only valid anchor departs at 35h; the candidate's own trip lasts
    # 120 min -> last arrival 37h > 36h bound on EVERY attempt -> skipped,
    # times stay NaN (stage B handles the person).
    rows = _valid_person("v1", 35 * 3600.0, ["work"], trip_s=600.0)
    rows += _nan_time_person("n1", ["work"], [120.0])
    df = _base_frame(rows)

    out, report = impute_chain_times(
        df, {"n1"}, rng=np.random.RandomState(0),
        max_plan_time_seconds=MAX_PLAN_S, max_attempts=5,
    )

    assert report.n_imputed == 0
    assert report.n_skipped == 1
    assert report.skipped_persons == {"n1"}
    chain = out[out["person_id"] == "n1"]
    assert chain["departure_time"].isna().all()
    assert chain["arrival_time"].isna().all()


def test_impute_skips_person_with_missing_wegmin(caplog):
    # A NaN (or coded >= 9994) wegmin_imp1 on ANY trip disqualifies the whole
    # person from stage A (no partial chain reconstruction).
    rows = _valid_person("v1", 8 * 3600.0, ["work", "home"])
    rows += _nan_time_person("n1", ["work", "home"], [10.0, float("nan")])
    rows += _nan_time_person("n2", ["work", "home"], [10.0, 9994.0])
    df = _base_frame(rows)

    import logging
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.time_imputation"):
        out, report = impute_chain_times(
            df, {"n1", "n2"}, rng=np.random.RandomState(0),
            max_plan_time_seconds=MAX_PLAN_S,
        )

    assert report.n_candidates == 2
    assert report.n_imputed == 0
    assert report.skipped_persons == {"n1", "n2"}
    assert out.loc[out["person_id"].isin(["n1", "n2"]), "departure_time"].isna().all()
    # The skip is logged (no silent fallback).
    assert any("skipped" in record.getMessage() for record in caplog.records)


def test_pool_excludes_late_first_departures(caplog):
    # v_late is a VALID person (no NaN, chain within the bound) but its first
    # departure is 25h (a midnight-shifted diary): it must NOT contribute
    # anchors or activity durations.  v_early is then the ONLY pool
    # contributor, so the candidate's imputed chain is fully determined by it:
    # dep_0 = 8h (v_early's anchor) and the work dwell = v_early's 30600s.
    rows = _valid_person("v_early", 8 * 3600.0, ["work", "home"],
                         trip_s=600.0, activity_s=30600.0)
    rows += _valid_person("v_late", 25 * 3600.0, ["work", "home"],
                          trip_s=600.0, activity_s=3600.0)
    rows += _nan_time_person("n1", ["work", "home"], [10.0, 15.0])
    df = _base_frame(rows)

    import logging
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.time_imputation"):
        out, report = impute_chain_times(
            df, {"n1"}, rng=np.random.RandomState(0),
            max_plan_time_seconds=MAX_PLAN_S,
        )

    assert report.n_imputed == 1
    chain = out[out["person_id"] == "n1"].sort_values("W_ID")
    dep = chain["departure_time"].to_numpy()
    arr = chain["arrival_time"].to_numpy()
    # The anchor comes from v_early (the only within-day contributor), and the
    # work dwell from v_early's pool entry, NOT from v_late's 3600s.
    assert dep[0] == 8 * 3600.0
    assert dep[1] - arr[0] == 30600.0
    # The pool exclusion is logged (no silent filtering).
    assert any("excluded" in record.getMessage() for record in caplog.records)


def test_dwell_scaling_saves_overflowing_chain():
    # Pools force overflow: the single anchor is 4h and the single work-dwell
    # is 28h.  The candidate has 3 trips -> 2 drawn dwells of 28h each, so the
    # blind reconstruction ends at ~60.5h > 36h on EVERY attempt.  The
    # deterministic dwell-scaling pass must then shrink the dwells
    # proportionally (floored at MIN_ACTIVITY_SECONDS) so the chain ends
    # exactly within the bound -> the person is IMPUTED, not skipped.
    from braunschweig.popsim.time_imputation import MIN_ACTIVITY_SECONDS

    rows = _valid_person("v1", 4 * 3600.0, ["work", "home"],
                         trip_s=600.0, activity_s=28 * 3600.0)
    rows += _nan_time_person("n1", ["work", "work", "home"], [10.0, 10.0, 10.0])
    df = _base_frame(rows)

    out, report = impute_chain_times(
        df, {"n1"}, rng=np.random.RandomState(0),
        max_plan_time_seconds=MAX_PLAN_S, max_attempts=5,
    )

    assert report.n_imputed == 1
    assert report.n_skipped == 0
    assert report.n_dwell_scaled == 1

    chain = out[out["person_id"] == "n1"].sort_values("W_ID")
    dep = chain["departure_time"].to_numpy()
    arr = chain["arrival_time"].to_numpy()
    assert not np.isnan(dep).any() and not np.isnan(arr).any()
    # The chain ends within the plan bound.
    assert arr[-1] <= MAX_PLAN_S
    # Trip durations stay the person's OWN wegmin_imp1.
    assert np.allclose(arr - dep, 10.0 * 60.0)
    # Every scaled dwell respects the 5-minute activity floor.
    dwells = dep[1:] - arr[:-1]
    assert (dwells >= MIN_ACTIVITY_SECONDS).all()


def test_fixed_trip_durations_alone_exceeding_bound_still_skipped():
    # The candidate's own trip durations sum to 40h > the 36h bound: no anchor
    # and no dwell scaling can fit the chain -> skipped to stage B (unchanged
    # semantics for true impossibility).
    rows = _valid_person("v1", 8 * 3600.0, ["work", "home"])
    rows += _nan_time_person("n1", ["work", "home"], [2000.0, 400.0])
    df = _base_frame(rows)

    out, report = impute_chain_times(
        df, {"n1"}, rng=np.random.RandomState(0),
        max_plan_time_seconds=MAX_PLAN_S, max_attempts=5,
    )

    assert report.n_imputed == 0
    assert report.n_skipped == 1
    assert report.n_dwell_scaled == 0
    assert report.skipped_persons == {"n1"}
    chain = out[out["person_id"] == "n1"]
    assert chain["departure_time"].isna().all()
    assert chain["arrival_time"].isna().all()


def _mixed_person(person_id: str, legs: list[tuple]) -> list[dict]:
    """Rows for one person with readable and unreadable legs: ``legs`` holds
    ``(purpose, departure_s, arrival_s, wegmin_minutes[, W_FOLGETAG])`` per leg in diary order
    (NaN = the MiD time was coded; the next-day flag defaults to 0)."""
    return [{
        "person_id": person_id, "W_ID": i + 1,
        "departure_time": leg[1], "arrival_time": leg[2],
        "trip_duration": leg[2] - leg[1], "activity_duration": float("nan"),
        "following_purpose": leg[0], "wegmin_imp1": leg[3], "W_FOLGETAG": leg[4] if len(leg) > 4 else 0,
    } for i, leg in enumerate(legs)]


NAN = float("nan")
H = 3600.0


def _pool_persons() -> list[dict]:
    """Two valid persons, so the anchor and dwell pools hold more than one value."""
    return (_valid_person("v1", 7 * H, ["work", "shop", "home"], trip_s=600.0, activity_s=4 * H)
            + _valid_person("v2", 9 * H, ["work", "leisure", "home"], trip_s=900.0, activity_s=2 * H))


def _chain(out: pd.DataFrame, person_id: str):
    chain = out[out["person_id"] == person_id].sort_values("W_ID")
    return chain["departure_time"].to_numpy(), chain["arrival_time"].to_numpy()


@pytest.mark.parametrize("case", ["partial_arrival", "partial_departure", "middle", "leading", "trailing"])
def test_readable_times_are_kept_and_only_the_missing_ones_imputed(case):
    """The primary path: a person with readable and unreadable legs keeps every readable time byte-identical, and
    the imputed legs use the person's own wegmin_imp1 and fit between the readable neighbours (activity floor)."""
    from braunschweig.popsim.time_imputation import MIN_ACTIVITY_SECONDS
    legs = {
        # Work 07:00-07:30, home leaving 16:00 with a coded arrival (20 min).
        "partial_arrival": [("work", 7 * H, 7.5 * H, 30.0), ("home", 16 * H, NAN, 20.0)],
        # A coded departure arriving at work 08:00 (25 min), home 16:00-16:30.
        "partial_departure": [("work", NAN, 8 * H, 25.0), ("home", 16 * H, 16.5 * H, 30.0)],
        # Work 07:00-07:30, a fully coded shopping leg (10 min), home 17:00-17:20.
        "middle": [("work", 7 * H, 7.5 * H, 30.0), ("shop", NAN, NAN, 10.0), ("home", 17 * H, 17 * H + 1200.0, 20.0)],
        # A fully coded leg to work (20 min), home 16:00-16:30.
        "leading": [("work", NAN, NAN, 20.0), ("home", 16 * H, 16.5 * H, 30.0)],
        # Work 07:00-07:30, a fully coded leg home (30 min).
        "trailing": [("work", 7 * H, 7.5 * H, 30.0), ("home", NAN, NAN, 30.0)],
    }[case]
    df = _base_frame(_pool_persons() + _mixed_person("m1", legs))
    out, report = impute_chain_times(df, {"m1"}, rng=np.random.RandomState(0), max_plan_time_seconds=MAX_PLAN_S)

    assert report.imputed_persons == {"m1"} and report.n_whole_chain_fallback == 0
    expected_outcome = "n_partial_only" if case.startswith("partial") else "n_gap_filled"
    assert getattr(report, expected_outcome) == 1
    dep, arr = _chain(out, "m1")
    raw_dep = np.array([leg[1] for leg in legs])
    raw_arr = np.array([leg[2] for leg in legs])
    # Every readable time byte-identical; every leg timed.
    assert np.array_equal(dep[~np.isnan(raw_dep)], raw_dep[~np.isnan(raw_dep)])
    assert np.array_equal(arr[~np.isnan(raw_arr)], raw_arr[~np.isnan(raw_arr)])
    assert not np.isnan(dep).any() and not np.isnan(arr).any()
    # Imputed legs take the person's OWN duration.
    unreadable = np.isnan(raw_dep) | np.isnan(raw_arr)
    wegmin_s = np.array([leg[3] for leg in legs]) * 60.0
    assert np.allclose((arr - dep)[unreadable], wegmin_s[unreadable])
    # The chain stays ordered, inside the day, and a drawn dwell keeps the floor.
    assert dep[0] >= 0.0 and arr[-1] <= MAX_PLAN_S
    dwells = dep[1:] - arr[:-1]
    assert (dwells >= 0.0).all()
    if case in ("middle", "leading", "trailing"):
        drawn = unreadable[1:] | unreadable[:-1]
        assert (dwells[drawn] >= MIN_ACTIVITY_SECONDS - 1e-6).all()
    # The marker covers exactly the legs with an imputed time.
    assert report.imputed_legs[out["person_id"] == "m1"].tolist() == unreadable.tolist()
    assert not report.imputed_legs[out["person_id"] != "m1"].any()


@pytest.mark.parametrize("legs, next_day_legs", [
    # Leisure 20:00-20:30, a coded leg, home 00:30-00:50: the midnight repair cannot move the 00:30 leg (the leg
    # before it has no time), so the plan reads it on the next day.
    ([("leisure", 20 * H, 20.5 * H, 30.0, 0), ("shop", NAN, NAN, 10.0, 0),
      ("home", 0.5 * H, 0.5 * H + 1200.0, 20.0, 1)], [2]),
    # Work 22:00-23:00, leisure 23:30-00:10 (the repair already read its arrival as 24:10), a coded leg, home
    # 01:00-01:20.
    ([("work", 22 * H, 23 * H, 60.0, 0), ("leisure", 23.5 * H, 24 * H + 600.0, 40.0, 1), ("shop", NAN, NAN, 10.0, 1),
      ("home", 1 * H, 1 * H + 1200.0, 20.0, 1)], [3]),
])
def test_a_readable_leg_after_midnight_behind_a_coded_leg_is_read_on_the_next_day(legs, next_day_legs):
    """A readable leg after a run of coded legs that MiD flags as arriving on the next day (W_FOLGETAG) lies there:
    its clock times are kept (+24 h), the coded leg is filled into the gap, and the readable times are not rewritten
    from a daytime anchor (which would erase a late or night day)."""
    df = _base_frame(_pool_persons() + _mixed_person("m1", legs))
    out, report = impute_chain_times(df, {"m1"}, rng=np.random.RandomState(0), max_plan_time_seconds=MAX_PLAN_S)
    assert report.n_gap_filled == 1 and report.n_whole_chain_fallback == 0
    dep, arr = _chain(out, "m1")
    raw_dep = np.array([leg[1] for leg in legs])
    raw_arr = np.array([leg[2] for leg in legs])
    shift = np.array([24 * H if i in next_day_legs else 0.0 for i in range(len(legs))])
    readable = ~np.isnan(raw_dep)
    assert np.array_equal(dep[readable], (raw_dep + shift)[readable])
    assert np.array_equal(arr[readable], (raw_arr + shift)[readable])
    assert (np.diff(np.column_stack([dep, arr]).ravel()) >= 0.0).all()
    assert report.imputed_legs[out["person_id"] == "m1"].tolist() == (~readable).tolist()


def test_a_drawn_dwell_of_a_trailing_run_keeps_the_activity_floor():
    """The only shopping dwell in the pool lasts one minute: the dwell before the coded leg home is raised to the
    floor, as the module docstring states for every dwell of a run."""
    from braunschweig.popsim.time_imputation import MIN_ACTIVITY_SECONDS
    rows = _valid_person("v1", 8 * H, ["shop", "home"], trip_s=600.0, activity_s=60.0)
    rows += _mixed_person("m1", [("shop", 7 * H, 7.5 * H, 30.0), ("home", NAN, NAN, 30.0)])
    out, report = impute_chain_times(_base_frame(rows), {"m1"}, rng=np.random.RandomState(0),
                                     max_plan_time_seconds=MAX_PLAN_S)
    dep, arr = _chain(out, "m1")
    assert report.n_gap_filled == 1
    assert dep[1] - arr[0] == MIN_ACTIVITY_SECONDS


def test_a_dwell_scaled_whole_chain_ends_exactly_at_the_bound():
    """These draws scale to a last arrival that float rounding puts 1e-11 s past the 30 h bound (found by search):
    the end is clamped, so the person is not sent to stage B by a rounding error."""
    bound_s = 30 * H
    rows = (_valid_person("va", 16920.0, ["work", "home"], trip_s=600.0, activity_s=38820.0)
            + _valid_person("vb", 8 * H, ["leisure", "home"], trip_s=600.0, activity_s=46800.0)
            + _valid_person("vc", 8 * H, ["shop", "home"], trip_s=600.0, activity_s=6240.0)
            + _nan_time_person("n1", ["work", "leisure", "shop", "home"], [61.0, 65.0, 82.0, 35.0]))
    out, report = impute_chain_times(_base_frame(rows), {"n1"}, rng=np.random.RandomState(0),
                                     max_plan_time_seconds=bound_s)
    assert report.n_dwell_scaled == 1
    _dep, arr = _chain(out, "n1")
    assert arr[-1] == bound_s


def test_the_config_default_of_the_fallback_warn_bound_is_the_module_default():
    from braunschweig.popsim import time_imputation
    from braunschweig.popsim.stage import config_keys
    assert (config_keys.DEFAULT_TIME_IMPUTATION_WHOLE_CHAIN_FALLBACK_WARN_SHARE
            == time_imputation.DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE)
    assert config_keys.DEFAULT_TIME_IMPUTATION_MODE == time_imputation.MODE_KEEP_READABLE


def test_a_gap_too_short_for_the_missing_leg_falls_back_to_the_whole_chain(caplog):
    """The coded 60-minute leg cannot fit between 07:30 and 07:50, so the person's whole chain is rewritten from the
    anchor pool as before, counted as a fallback and warned about (one of one mixed candidate)."""
    import logging
    legs = [("work", 7 * H, 7.5 * H, 30.0), ("shop", NAN, NAN, 60.0), ("home", 7 * H + 3000.0, 8 * H, 10.0)]
    df = _base_frame(_pool_persons() + _mixed_person("m1", legs))
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.time_imputation"):
        out, report = impute_chain_times(df, {"m1"}, rng=np.random.RandomState(0),
                                         max_plan_time_seconds=MAX_PLAN_S)
    assert report.n_whole_chain_fallback == 1 and report.imputed_persons == {"m1"}
    assert report.imputed_legs[out["person_id"] == "m1"].all()
    dep, arr = _chain(out, "m1")
    # The whole chain is rebuilt from an anchor and the own durations: the readable 07:50 departure is not kept.
    assert dep[0] in (7 * H, 9 * H)
    assert np.allclose(arr - dep, [1800.0, 3600.0, 600.0])
    assert dep[2] != 7 * H + 3000.0
    assert any(r.levelno == logging.WARNING and "whole-chain" in r.getMessage() for r in caplog.records)


def test_a_fully_coded_chain_draws_as_before_whatever_the_mixed_chains():
    """A fully coded (rbW 701) chain is imputed from the anchor pool on the stage's own stream: a mixed person whose
    readable times are kept (sorted BEFORE it) does not shift its draws."""
    alone = _base_frame(_pool_persons() + _nan_time_person("n1", ["work", "home"], [10.0, 15.0]))
    mixed = _base_frame(_pool_persons() + _mixed_person(
        "a1", [("work", 7 * H, 7.5 * H, 30.0), ("shop", NAN, NAN, 10.0), ("home", 17 * H, 17.5 * H, 30.0)])
        + _nan_time_person("n1", ["work", "home"], [10.0, 15.0]))
    out_alone, _ = impute_chain_times(alone, {"n1"}, rng=np.random.RandomState(3), max_plan_time_seconds=MAX_PLAN_S)
    out_mixed, report = impute_chain_times(mixed, {"a1", "n1"}, rng=np.random.RandomState(3),
                                           max_plan_time_seconds=MAX_PLAN_S)
    assert report.n_fully_coded == 1 and report.n_gap_filled == 1
    for times_alone, times_mixed in zip(_chain(out_alone, "n1"), _chain(out_mixed, "n1")):
        assert np.array_equal(times_alone, times_mixed)


def test_e2e_build_validated_trip_table_keeps_own_chain(caplog):
    # rbW-style person pA: all four time fields carry the design code 701,
    # but wegmin_imp1 is real -> stage A must KEEP pA's own chain (own
    # purposes / wegkm_imp), impute only the times; pB is the valid same-cell
    # donor that feeds the pools (and would be the stage B resample donor —
    # which must NOT be used here).
    import logging

    from braunschweig.popsim import trips as popsim_trips

    persons = pd.DataFrame({
        "person_id": ["pA", "pB"], "H_ID": [1, 2], "P_ID": [1, 1],
        "ZENSUS100m": ["c1", "c1"],
    })
    wege = pd.DataFrame({
        "H_ID":      [1, 1, 2, 2],
        "P_ID":      [1, 1, 1, 1],
        "W_ID":      [1, 2, 1, 2],
        # pA: work then home; pB (donor): shop then home.
        "W_ZWECK":   [1, 8, 4, 8],
        "hvm_imp":   [4, 4, 5, 5],
        "W_FOLGETAG": 0, "W_SZS":     [701, 701, 9, 17],
        "W_SZM":     [701, 701, 0, 0],
        "W_AZS":     [701, 701, 9, 17],
        "W_AZM":     [701, 701, 10, 15],
        "wegkm_imp": [5.0, 6.0, 1.0, 2.0],
        "wegmin_imp1": [10.0, 15.0, 10.0, 15.0],
    })

    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.time_imputation"):
        table, report = popsim_trips.build_validated_trip_table(
            persons, wege, resample=True, resample_cell_col="ZENSUS100m",
            random_seed=0,
        )

    chain = table[table["person_id"] == "pA"].sort_values("trip_index")
    # pA keeps the OWN chain: own purposes and own wegkm_imp, not pB's.
    assert chain["following_purpose"].tolist() == ["work", "home"]
    assert chain["wegkm_imp"].tolist() == [5.0, 6.0]
    # Times are imputed and consistent.
    dep = chain["departure_time"].to_numpy()
    arr = chain["arrival_time"].to_numpy()
    assert not np.isnan(dep).any() and not np.isnan(arr).any()
    assert (arr >= dep).all() and dep[1] >= arr[0]
    assert arr[0] == dep[0] + 10.0 * 60.0
    assert arr[1] == dep[1] + 15.0 * 60.0
    # Whole table is valid and NaN-free (report reflects the final state).
    assert report.is_valid
    assert table["departure_time"].notna().all()
    # The imputation rate is logged with imputed=1 (observable, no silent path).
    assert any("imputed 1/1" in record.getMessage() for record in caplog.records)


def test_planned_outcomes_are_reported_apart_from_what_was_written(caplog):
    """PR #722 review: the only valid donor makes one trip, so there is an anchor but no dwell pool. The mixed
    diary's gap fits geometrically but its dwells cannot be drawn: it is planned gap-filled, written nowhere and
    skipped, and the summary must not claim its readable times were kept."""
    import logging
    rows = _valid_person("v1", 8 * H, ["work"], trip_s=600.0)
    rows += _mixed_person("m1", [("work", 7 * H, 7.5 * H, 30.0), ("shop", NAN, NAN, 10.0),
                                 ("home", 17 * H, 17 * H + 1200.0, 20.0)])
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.time_imputation"):
        _out, report = impute_chain_times(_base_frame(rows), {"m1"}, rng=np.random.RandomState(0),
                                          max_plan_time_seconds=MAX_PLAN_S)
    assert report.planned_outcomes["gap_filled"] == 1
    assert report.n_gap_filled == 0 and report.n_imputed == 0 and report.n_skipped == 1
    assert report.skipped_by_outcome["gap_filled"] == 1
    assert any(r.levelno == logging.WARNING and "kept readable 0" in r.getMessage() for r in caplog.records)


def _validated_build_without_timed_donors(diaries):
    """The validated trip build (resample on) of MiD diaries none of which is fully timed: stage A has no pools."""
    from braunschweig.popsim import trips as popsim_trips
    rows = [(h_id, w_id, purpose, times, wegmin)
            for h_id, legs in diaries.items() for w_id, (purpose, times, wegmin) in enumerate(legs, start=1)]
    wege = pd.DataFrame({
        "H_ID": [r[0] for r in rows], "P_ID": 1, "W_ID": [r[1] for r in rows], "W_ZWECK": [r[2] for r in rows],
        "W_SZS": [r[3][0] for r in rows], "W_SZM": [r[3][1] for r in rows],
        "W_AZS": [r[3][2] for r in rows], "W_AZM": [r[3][3] for r in rows],
        "hvm_imp": 4, "wegkm_imp": 5.0, "wegmin_imp1": [r[4] for r in rows], "W_FOLGETAG": 0})
    persons = pd.DataFrame({"person_id": [f"p{h}" for h in diaries], "H_ID": list(diaries), "P_ID": 1})
    table, _report = popsim_trips.build_validated_trip_table(persons, wege, resample=True, random_seed=0)
    return table


def test_a_partial_leg_is_filled_without_pools_and_a_coded_run_without_pools_goes_to_stage_b():
    """PR #722 review: with no fully timed donor there are no pools. A diary whose only gap is a partial leg needs no
    draw, so it keeps its chain (only the partial leg marked); a coded leg between readable legs needs a dwell draw,
    so that person goes to stage B (here: no donor at all, so no trips)."""
    early_duty = [(1, (5, 30, 6, 0), 30.0), (8, (14, 0, 14, 30), 30.0)]
    table = _validated_build_without_timed_donors({
        1: early_duty + [(4, (18, 0, 99, 99), 30.0), (8, (19, 0, 19, 30), 30.0)],
        2: early_duty + [(4, (99, 99, 99, 99), 30.0), (8, (19, 0, 19, 30), 30.0)],
    })
    p1 = table[(table["person_id"] == "p1") & ~table["is_synthetic_closure"]].sort_values("W_ID")
    assert p1["time_imputed"].tolist() == [False, False, True, False]
    assert p1["departure_time"].tolist() == [5.5 * H, 14 * H, 18 * H, 19 * H]
    assert p1["arrival_time"].tolist()[2] == 18.5 * H
    assert "p2" not in set(table["person_id"])


def test_the_whole_chain_mode_reproduces_the_base_trip_build():
    """The OFF path of the keep-readable rule: time_imputation_mode='whole_chain' rewrites every candidate's whole
    chain in the base draw order, byte-identical to base commit 8a13c796 on mixed and fully coded diaries
    together (frozen output: tests/time_imputation_mode_fixture.py), with the base day placement
    (mid_day_placement='clock_order', which whole_chain requires; ADR-0220)."""
    import sys
    from pathlib import Path

    from braunschweig.popsim.trips import build_validated_trip_table
    # Appended, never inserted first: tests/ holds a 'braunschweig' folder that would shadow the package.
    if str(Path(__file__).parent) not in sys.path:
        sys.path.append(str(Path(__file__).parent))
    from time_imputation_mode_fixture import trip_times
    expected = pd.read_csv(Path(__file__).parent / "fixtures" / "time_imputation_whole_chain_base_8a13c796.csv")
    got = trip_times(build_validated_trip_table, time_imputation_mode="whole_chain", mid_day_placement="clock_order")
    got["W_ID"] = got["W_ID"].astype(float)
    pd.testing.assert_frame_equal(got, expected, check_exact=True)
    # The default mode keeps the readable times, so it differs from the base on these diaries.
    default = trip_times(build_validated_trip_table)
    assert set(default["person_id"]) != set(expected["person_id"])


@pytest.mark.parametrize("mode, planned", [
    ("whole_chain", {"whole_chain_mode": 1, "fully_coded": 1}),
    ("keep_readable", {"gap_filled": 1, "fully_coded": 1}),
])
def test_without_pools_the_breakdowns_cover_every_candidate(mode, planned):
    """PR #722 second review: with no valid person (no pools) both persons go to stage B. The planned and the
    skipped breakdowns account for every candidate in both modes, and the times stay missing (the whole_chain
    branch keeps the base behaviour)."""
    rows = _mixed_person("m1", [("work", 7 * H, 7.5 * H, 30.0), ("shop", NAN, NAN, 10.0),
                                ("home", 17 * H, 17 * H + 1200.0, 20.0)])
    rows += _nan_time_person("n1", ["work", "home"], [10.0, 15.0])
    out, report = impute_chain_times(_base_frame(rows), {"m1", "n1"}, rng=np.random.RandomState(0),
                                     max_plan_time_seconds=MAX_PLAN_S, mode=mode)
    assert report.n_candidates == report.n_skipped == 2
    assert {k: v for k, v in report.planned_outcomes.items() if v} == planned
    assert {k: v for k, v in report.skipped_by_outcome.items() if v} == planned
    assert out.loc[out["person_id"] == "n1", "departure_time"].isna().all()
    assert out.loc[out["person_id"] == "m1", "departure_time"].isna().sum() == 1
