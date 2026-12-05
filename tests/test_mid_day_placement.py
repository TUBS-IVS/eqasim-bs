"""Day placement of the reported MiD trip times by MiD's next-day flag (issue #709 cleanup, ADR-0220).

Through the real entry point ``trips.build_validated_trip_table(resample=True)``: a fully reported diary keeps its
clocks on the day ``W_FOLGETAG`` gives; what the flag cannot explain is repaired without a day shift or routed to the
replacement, and every outcome is counted. The ``clock_order`` OFF path reproduces the trip build before the rule.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

H = 3600.0
PLACEMENT_LOGGER = "braunschweig.popsim.mid_day_placement"

#: (legs, expected own trip times or None when the chain is replaced, outcome text of the placement log, warns)
#: A leg is (W_ZWECK, (W_SZS, W_SZM, W_AZS, W_AZM), W_FOLGETAG).
_CASES = {
    # The return home after midnight is flagged: arrival and departure on the next day, nothing repaired.
    "overnight_return_flagged": (
        [(4, (22, 0, 22, 30), 0), (8, (0, 40, 1, 0), 1)],
        [(22 * H, 22.5 * H), (24 * H + 40 * 60.0, 25 * H)], "placed as reported 1/1", False),
    # Codex's case: both trips flagged on the same day, the second ends five minutes before the first starts.
    # The clock-order rule moved it (and the rest of the day) by 24 h; the flag forbids that, so the chain is
    # inconsistent and replaced.
    "trip_ends_five_minutes_before_the_previous_starts": (
        [(1, (5, 0, 5, 30), 0), (8, (4, 50, 4, 55), 0)],
        None, "inconsistent (not moved; unfixable, stage B) 1/1", True),
    # Codex round 3: 23:50 -> 00:10 flagged on the same day, own duration 20 minutes, then a return flagged after
    # midnight. The own duration fits a midnight crossing the flag does not report and contradicts the swap (23 h
    # 40 min): not swapped, inconsistent, replaced.
    "own_duration_contradicts_the_swap": (
        [(4, (23, 50, 0, 10), 0), (8, (0, 40, 1, 0), 1)],
        None, "inconsistent (not moved; unfixable, stage B) 1/1", True),
    # A same-day data-entry swap without conflict with the neighbours, its own duration (20 min) within the tolerance
    # of the swapped reading (30 min): swapped back.
    "departure_and_arrival_swapped_same_day": (
        [(1, (7, 0, 7, 30), 0), (4, (12, 30, 12, 0), 0), (8, (17, 0, 17, 30), 0)],
        [(7 * H, 7.5 * H), (12 * H, 12.5 * H), (17 * H, 17.5 * H)], "clear swap repaired 1/1", False),
    # A five-minute overlap with the next trip (no reversal): eqasim's overlap repair cuts the arrival, no day shift.
    "arrival_five_minutes_after_the_next_departure": (
        [(1, (7, 0, 7, 35), 0), (4, (7, 30, 7, 45), 0), (8, (17, 0, 17, 30), 0)],
        [(7 * H, 7.5 * H), (7.5 * H, 7.75 * H), (17 * H, 17.5 * H)], "overlap repaired 1/1", False),
    # A flagged leg whose clocks follow the previous leg's: the flag puts it on the next day (47:55), past the plan
    # bound, so the chain is replaced; the clock-order rule had kept it at 23:55 on the same day.
    "flag_puts_a_late_leg_past_the_plan_bound": (
        [(4, (22, 0, 22, 30), 0), (8, (23, 55, 23, 55), 1)],
        None, "placed as reported 1/1", False),
}


def _wege(legs) -> pd.DataFrame:
    return pd.DataFrame({
        "H_ID": 1, "P_ID": 1, "W_ID": list(range(1, len(legs) + 1)), "W_ZWECK": [leg[0] for leg in legs],
        "W_SZS": [leg[1][0] for leg in legs], "W_SZM": [leg[1][1] for leg in legs],
        "W_AZS": [leg[1][2] for leg in legs], "W_AZM": [leg[1][3] for leg in legs],
        "W_FOLGETAG": [np.nan if leg[2] is None else float(leg[2]) for leg in legs],
        "wegmin_imp1": 20.0, "hvm_imp": 4, "wegkm_imp": 5.0})


@pytest.mark.parametrize("case", list(_CASES))
def test_a_fully_reported_diary_is_placed_by_the_next_day_flag(case, caplog):
    """No reported clock is moved to another day without the flag: kept chains carry their clocks on the flag's day
    (repaired only by a same-day swap or an overlap cut), contradicted chains are replaced, and the placement log
    counts the outcome and warns when an inconsistent chain occurs."""
    from braunschweig.popsim.trips import build_validated_trip_table
    legs, expected, outcome, warns = _CASES[case]
    with caplog.at_level(logging.INFO, logger=PLACEMENT_LOGGER):
        table, _report = build_validated_trip_table(
            pd.DataFrame({"person_id": ["p"], "H_ID": [1], "P_ID": [1]}), _wege(legs), resample=True,
            random_seed=0)
    own = table[(table["person_id"] == "p") & table["W_ID"].notna()].sort_values("W_ID")
    if expected is None:
        assert own.empty
    else:
        assert list(zip(own["departure_time"], own["arrival_time"])) == expected
        assert not own["time_imputed"].any()
    records = [r for r in caplog.records if r.name == PLACEMENT_LOGGER and "next-day flag" in r.getMessage()]
    assert len(records) == 1
    assert outcome in records[0].getMessage()
    assert records[0].levelno == (logging.WARNING if warns else logging.INFO)


@pytest.mark.parametrize("damage, error", [("missing_column", KeyError), ("missing_value", ValueError)])
def test_a_missing_next_day_flag_raises(damage, error):
    """The next day is never guessed: without the W_FOLGETAG column, or with a row without a value, the trip build
    raises under next_day_flag (as the seed and stage A do) and names the column; clock_order needs no flag."""
    from braunschweig.popsim.trips import build_validated_trip_table
    wege = _wege([(1, (6, 0, 6, 40), 0), (8, (14, 30, 15, 0), 0)])
    if damage == "missing_column":
        wege = wege.drop(columns=["W_FOLGETAG"])
    else:
        wege.loc[0, "W_FOLGETAG"] = np.nan
    persons = pd.DataFrame({"person_id": ["p"], "H_ID": [1], "P_ID": [1]})
    with pytest.raises(error, match="W_FOLGETAG"):
        build_validated_trip_table(persons, wege, resample=True, random_seed=0)
    table, _report = build_validated_trip_table(persons, wege, resample=True, random_seed=0,
                                                mid_day_placement="clock_order")
    assert table.loc[table["W_ID"].notna(), "departure_time"].tolist() == [6 * H, 14.5 * H]


def test_the_clock_order_placement_reproduces_the_trip_build_before_the_flag():
    """The OFF path: mid_day_placement='clock_order' reproduces the trip build of commit d5a71328 byte-identically on
    diaries the two placements read differently (frozen output: tests/mid_day_placement_fixture.py); the default
    differs on them."""
    from braunschweig.popsim.trips import build_validated_trip_table
    # Appended, never inserted first: tests/ holds a 'braunschweig' folder that would shadow the package.
    if str(Path(__file__).parent) not in sys.path:
        sys.path.append(str(Path(__file__).parent))
    from mid_day_placement_fixture import trip_times
    expected = pd.read_csv(Path(__file__).parent / "fixtures" / "mid_day_placement_clock_order_base_d5a71328.csv",
                           float_precision="round_trip")
    got = trip_times(build_validated_trip_table, mid_day_placement="clock_order")
    pd.testing.assert_frame_equal(got, expected, check_exact=True)
    default = trip_times(build_validated_trip_table)
    assert set(default["person_id"]) != set(expected["person_id"])


def test_the_modes_combine_as_documented_and_the_config_defaults_match():
    """whole_chain (the base build) needs clock_order; keep_readable takes both; an unknown placement raises. The
    config-key defaults equal the module defaults."""
    from braunschweig.popsim import mid_day_placement as mdp
    from braunschweig.popsim.stage import config_keys as ck
    from braunschweig.popsim.trips import build_validated_trip_table, require_consistent_modes
    assert require_consistent_modes(None, None) == mdp.MODE_NEXT_DAY_FLAG
    assert require_consistent_modes("clock_order", "keep_readable") == mdp.MODE_CLOCK_ORDER
    assert require_consistent_modes("clock_order", "whole_chain") == mdp.MODE_CLOCK_ORDER
    legs = [(1, (7, 0, 7, 30), 0), (8, (16, 0, 16, 30), 0)]
    persons = pd.DataFrame({"person_id": ["p"], "H_ID": [1], "P_ID": [1]})
    with pytest.raises(ValueError, match="whole_chain"):
        build_validated_trip_table(persons, _wege(legs), resample=True, random_seed=0,
                                   time_imputation_mode="whole_chain")
    with pytest.raises(ValueError, match="mid_day_placement"):
        build_validated_trip_table(persons, _wege(legs), mid_day_placement="by_guess")
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        mdp.resolve_inconsistent_warn_share(1.5)
    assert ck.DEFAULT_MID_DAY_PLACEMENT == mdp.DEFAULT_MID_DAY_PLACEMENT
    assert ck.DEFAULT_MID_DAY_PLACEMENT_INCONSISTENT_WARN_SHARE == mdp.DEFAULT_INCONSISTENT_WARN_SHARE


@pytest.mark.parametrize("time_imputation_mode, mid_day_placement, raises", [
    ("whole_chain", "next_day_flag", True),
    ("whole_chain", "clock_order", False),
    ("keep_readable", "next_day_flag", False),
])
def test_the_populationsim_stage_refuses_the_inconsistent_modes_at_configure(time_imputation_mode, mid_day_placement,
                                                                           raises):
    """The PopulationSim stage reads both keys for the work_time_class seed: it refuses whole_chain with
    next_day_flag itself (as the trip build does), at DAG build, not only when the trips stage runs."""
    from braunschweig.popsim import stage as popsim_stage
    overrides = {popsim_stage.KEY_TIME_IMPUTATION_MODE: time_imputation_mode,
                 popsim_stage.KEY_MID_DAY_PLACEMENT: mid_day_placement}

    class _Context:
        def config(self, key, default=None, **kwargs):
            return overrides.get(key, default)

        def stage(self, *args, **kwargs):
            return None

    if raises:
        with pytest.raises(ValueError, match="whole_chain"):
            popsim_stage.configure(_Context())
    else:
        popsim_stage.configure(_Context())


#: A donor whose second trip ends five minutes before its first starts, both on the same flagged day (inconsistent),
#: and a consistent donor. H_ID 1 and 2, one person each.
_MARKED_AND_VALID_DONORS = pd.concat([
    _wege([(1, (5, 0, 5, 30), 0), (8, (4, 50, 4, 55), 0)]),
    _wege([(1, (7, 0, 7, 30), 0), (8, (16, 0, 16, 30), 0)]).assign(H_ID=2),
], ignore_index=True)


def test_a_donor_with_inconsistent_placed_times_leaves_the_donor_and_dwell_pools(caplog):
    """No stage-B replacement follows the in-commuter donor build or the closure-dwell donor build, so a donor whose
    placed times stay inconsistent must not seed their pools: it is dropped (trips and person), counted and warned
    about. Defect caught: the reversed chain, sorted by time, would pool a 5-minute 'home' dwell and a 04:50 commute."""
    from braunschweig.data.hts import mid_donor
    from braunschweig.popsim.trips_stage import build_closure_dwell_model
    households = pd.DataFrame({"H_ID": [1, 2]})
    persons = pd.DataFrame({"H_ID": [1, 2], "P_ID": [1, 1], "P_TAET": [1, 1], "alter_gr1": [5, 5],
                            "RegioStaR7": [71, 71], "HP_ALTER": [45, 40], "HP_SEX": [1, 2]})
    with caplog.at_level(logging.INFO, logger=PLACEMENT_LOGGER):
        _households, donors, trips = mid_donor.build_mid_donor_frames(
            households, persons, _MARKED_AND_VALID_DONORS, np.random.RandomState(0))
        model = build_closure_dwell_model(
            pd.DataFrame({"person_id": ["a", "b"], "H_ID": [1, 2], "P_ID": [1, 1]}), _MARKED_AND_VALID_DONORS,
            closure_dwell_model="empirical", random_seed=0, closure_dwell_min_obs=1)
    assert set(donors["person_id"]) == set(trips["person_id"]) == {"2_1"}
    # Only the valid donor's 07:30-16:00 work stay is pooled: a 'home' draw falls back to it, never to 5 minutes.
    assert model.draw("home", 4.9 * H) == 8.5 * H
    drops = [r for r in caplog.records if "dropped 1/2 persons" in r.getMessage()]
    assert len(drops) == 2 and all(r.levelno == logging.WARNING for r in drops)


def test_the_repair_raises_when_fix_trip_times_shifts_a_placed_trip_by_a_day(monkeypatch):
    """The guard of repair_placed_trip_times: should fix_trip_times ever move a flag-placed trip by a day on a chain
    whose day-guess conditions were excluded (a changed eqasim helper), the repair raises instead of passing a day
    shift through."""
    from braunschweig.popsim import mid_day_placement as mdp

    def shifting_fix_trip_times(frame):
        frame["arrival_time"] = frame["arrival_time"] + 86400.0
        return frame

    monkeypatch.setattr(mdp.hts, "fix_trip_times", shifting_fix_trip_times)
    times = pd.DataFrame({"departure_time": [7 * H, 16 * H], "arrival_time": [7.5 * H, 16.5 * H],
                          "is_first_trip": [True, False], "is_last_trip": [False, True]})
    with pytest.raises(RuntimeError, match="by a day"):
        mdp.repair_placed_trip_times(times)


def test_a_stage_a_chain_across_midnight_survives_the_flag_placed_re_repair():
    """Stage A fills the departure of a coded leg between two flagged legs after midnight; the re-repair repairs
    without a day shift and must neither move the filled leg nor call the chain inconsistent (which would replace
    it in stage B)."""
    from braunschweig.popsim.trips import build_validated_trip_table
    wege = _wege([(4, (23, 50, 0, 15), 1), (7, (99, 99, 0, 30), 1), (8, (1, 0, 1, 15), 1)]).assign(
        wegmin_imp1=[25.0, 10.0, 15.0])
    table, _report = build_validated_trip_table(
        pd.DataFrame({"person_id": ["p"], "H_ID": [1], "P_ID": [1]}), wege, resample=True, random_seed=0)
    own = table[(table["person_id"] == "p") & table["W_ID"].notna()].sort_values("W_ID")
    assert list(zip(own["departure_time"], own["arrival_time"])) == [
        (23 * H + 50 * 60.0, 24 * H + 15 * 60.0), (24 * H + 20 * 60.0, 24.5 * H), (25 * H, 25 * H + 15 * 60.0)]
    assert own["time_imputed"].tolist() == [False, True, False]
    assert not (own["day_placement_inconsistent"] == True).any()  # noqa: E712


def _stage_a_pool_case(with_valid_donor: bool):
    """Codex round 3: an inconsistent fully timed person (05:00-05:30, 04:50-04:55 to work, 16:00-16:30 home, all on
    the same flagged day), a fully coded two-trip diary (own durations 30 min) and, optionally, a valid donor
    (09:00-09:30 to work, 17:00-17:30 home)."""
    coded = (701, 701, 701, 701)
    frames = [_wege([(1, (5, 0, 5, 30), 0), (1, (4, 50, 4, 55), 0), (8, (16, 0, 16, 30), 0)]),
              _wege([(1, coded, 701), (8, coded, 701)]).assign(H_ID=2, wegmin_imp1=30.0)]
    if with_valid_donor:
        frames.append(_wege([(1, (9, 0, 9, 30), 0), (8, (17, 0, 17, 30), 0)]).assign(H_ID=3))
    wege = pd.concat(frames, ignore_index=True)
    h_ids = sorted(wege["H_ID"].unique())
    persons = pd.DataFrame({"person_id": [f"p{h}" for h in h_ids], "H_ID": h_ids, "P_ID": 1})
    return persons, wege


@pytest.mark.parametrize("with_valid_donor", [True, False])
def test_an_inconsistent_person_seeds_no_stage_a_pool_and_gives_no_chain(with_valid_donor, caplog):
    """A fully timed person marked inconsistent never feeds the stage-A anchor and dwell pools nor the stage-B donor
    pool. With a valid donor the coded person's whole chain comes from that donor's 09:00 anchor and 7.5 h work
    dwell (the inconsistent person's 04:50 anchor and 5-minute dwell would otherwise be drawable); without one no
    pool can be built, so the coded person goes the documented no-pool route to stage B, counted."""
    from braunschweig.popsim.trips import build_validated_trip_table
    persons, wege = _stage_a_pool_case(with_valid_donor)
    with caplog.at_level(logging.INFO):
        table, _report = build_validated_trip_table(persons, wege, resample=True, random_seed=0)
    coded = table[(table["person_id"] == "p2") & table["W_ID"].notna()].sort_values("W_ID")
    assert table.loc[(table["person_id"] == "p1") & table["W_ID"].notna()].empty
    if with_valid_donor:
        assert list(zip(coded["departure_time"], coded["arrival_time"])) == [(9 * H, 9.5 * H), (17 * H, 17.5 * H)]
        assert coded["time_imputed"].all()
    else:
        assert coded.empty
    summary = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[popsim.time_imputation] imputed")]
    assert len(summary) == 1 and "1 persons with complete times kept out of the pools" in summary[0]
    if not with_valid_donor:
        assert "skipped 1 (" in summary[0] and "1 without an activity pool" in summary[0]
