"""The night shift day: the synthetic return home moves to the morning (issue #709, ADR-0219 decision 13).

Unit tests of ``braunschweig.synthesis.shift_days.night_return`` and of its wiring into the reporting-day stage
``braunschweig.synthesis.commute_day.trips_day_stage``.
"""
from __future__ import annotations

import logging
import os

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import work_time_classes as W
from braunschweig.synthesis.commute_day import trips_day_stage as TRIPS
from braunschweig.synthesis.shift_days import night_return as N
from tests.test_commute_day_stages import (_ConfigureRecorder, _StubContext, _trips, _trips_day_config,
                                           _trips_day_stages, _states_frame)

REFERENCE = pd.DataFrame({"bin_start_min": [360, 375], "bin_end_min": [375, 390], "share": [0.5, 0.5]})   # 06:00-06:30
PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
LOCATIONS_STAGE = "synthesis.population.spatial.primary.locations"


def _day(person="p", first_own_departure=36000):
    # home -> shop at 10:00, shop -> home, home -> own workplace (arrives 21:40), synthetic return 22:40-23:10
    rows = [(person, 0, first_own_departure, first_own_departure + 600, "home", "shop", False, False, "car"),
            (person, 1, 39600, 40200, "shop", "home", False, False, "car"),
            (person, 2, 76200, 78000, "home", "work", True, False, "car"),
            (person, 3, 81600, 83400, "work", "home", False, True, "car")]
    frame = pd.DataFrame(rows, columns=["person_id", "trip_index", "departure_time", "arrival_time",
                                        "preceding_purpose", "following_purpose", "to_own_workplace",
                                        "is_synthetic_closure", "mode"])
    frame["is_first_trip"] = frame.trip_index.eq(0)
    frame["is_last_trip"] = frame.trip_index.eq(3)
    frame["followed_by_dropped_leg"] = False
    frame["time_imputed"] = False
    return frame


def _move(trips, with_place=("p",), reference=REFERENCE):
    return N.place_closures_in_the_morning(trips, pd.Index(with_place), reference, min_home_stay_s=300.0,
                                           random_seed=1)


def _outcomes(outcome):
    return outcome.set_index("person_id")["outcome"].to_dict()


def _many(n, first_own_departure=36000):
    base = _day(first_own_departure=first_own_departure)
    frame = pd.concat([base] * n, ignore_index=True)
    frame["person_id"] = np.repeat(np.arange(n), len(base))
    return frame


# --------------------------------------------------------------------------- the rule


def test_the_closure_becomes_the_first_trip_of_the_day():
    out, outcome = _move(_day())
    first, last = out.iloc[0], out.iloc[-1]
    assert (first.preceding_purpose, first.following_purpose, first.is_morning_return) == ("work", "home", True)
    assert 21600 <= first.departure_time <= 23400 and first.arrival_time - first.departure_time == 1800
    assert (last.following_purpose, last.is_last_trip, last.arrival_time) == ("work", True, 78000)
    assert out.trip_index.tolist() == [0, 1, 2, 3] and _outcomes(outcome) == {"p": "moved"}
    # the moved row keeps its flags and mode; the chain holds: following[i] == preceding[i + 1]
    assert bool(first.is_synthetic_closure) and not bool(first.to_own_workplace) and first["mode"] == "car"
    assert out.is_first_trip.tolist() == [True, False, False, False]
    assert out.is_last_trip.tolist() == [False, False, False, True]
    assert (out.following_purpose.iloc[:-1].to_numpy() == out.preceding_purpose.iloc[1:].to_numpy()).all()


def test_an_early_own_trip_cuts_the_draw_and_a_day_without_room_stays_as_it_is():
    out, outcome = _move(_day(first_own_departure=25200))       # 07:00: the return must leave by 06:25
    assert out.iloc[0].departure_time + 1800 + 300 <= 25200 and _outcomes(outcome) == {"p": "moved"}
    out, outcome = _move(_day(first_own_departure=22800))       # 06:20: no room for a return from 06:00
    assert out.iloc[-1].is_synthetic_closure and not out.is_morning_return.any()
    assert _outcomes(outcome) == {"p": "no_departure_fits"}


def test_a_person_without_a_place_keeps_the_closure_at_the_end():
    out, outcome = _move(_day(), with_place=())
    assert out.drop(columns="is_morning_return").equals(_day()) and _outcomes(outcome) == {"p": "without_place"}


def test_a_day_kept_open_by_the_overnight_rule_is_counted_and_untouched():
    day = _day().iloc[:3].copy()
    day["is_last_trip"] = day.trip_index.eq(2)
    out, outcome = _move(day)
    assert out.drop(columns="is_morning_return").equals(day) and not out.is_morning_return.any()
    assert _outcomes(outcome) == {"p": "open_by_overnight_rule"}
    assert list(N.night_day_persons(day)) == []


def test_a_censored_evening_arrival_is_no_night_day():
    # The 21:40 arrival's immediate MiD successor was dropped by the trip build (an untimed rbW summary leg), so
    # the stay is censored as in the seed: no evening class, no move, the synthetic return stays at the end.
    day = _day()
    day.loc[day.trip_index == 2, "followed_by_dropped_leg"] = True
    assert list(N.night_day_persons(day)) == []
    out, outcome = _move(day)
    assert out.drop(columns="is_morning_return").equals(day) and not out.is_morning_return.any()
    assert outcome.empty
    assert list(N.night_day_persons(_day())) == ["p"]    # positive control: the same day with the leg kept


@pytest.mark.parametrize("after_work", [
    # the worker leaves at 00:40 the next day and arrives home 01:10: a real return, no closure
    [(3, 88800, 90600, "work", "home", False)],
    # the worker leaves at 00:40 for a leisure stop; the plan repair closes the day with a synthetic return from
    # there, which must not move to the morning on top of the real end of the night shift
    [(3, 88800, 90000, "work", "leisure", False), (4, 93600, 95400, "leisure", "home", True)],
])
def test_an_evening_day_closed_after_midnight_is_counted_and_untouched(after_work):
    day = _day().iloc[:3].copy()
    extra = pd.DataFrame([("p", i, dep, arr, pre, fol, False, closure, "car")
                          for i, dep, arr, pre, fol, closure in after_work], columns=list(day.columns[:9]))
    day = pd.concat([day[list(day.columns[:9])], extra], ignore_index=True)
    day["is_first_trip"] = day.trip_index.eq(0)
    day["is_last_trip"] = day.trip_index.eq(day.trip_index.max())
    day["followed_by_dropped_leg"] = False
    day["time_imputed"] = False
    assert W.classify_persons(W.stays_from_trip_table(day), ["person_id"])["work_time_class"].tolist() == ["evening"]
    assert list(N.night_day_persons(day)) == []
    out, outcome = _move(day)
    assert out.drop(columns="is_morning_return").equals(day) and not out.is_morning_return.any()
    assert _outcomes(outcome) == {"p": "returned_after_midnight"}
    counts = N.outcome_counts(outcome)
    assert counts["returned_after_midnight"] == 1 and counts["n_evening"] == 1
    # no night day to place: neither share check counts the person
    assert N.unplaced_share(counts) is None and N.without_place_share(counts) is None


def test_an_ordinary_day_is_untouched():
    rows = [("o", 0, 28800, 30600, "home", "work", True, False, "car"),       # work stay 08:30-16:30
            ("o", 1, 59400, 61200, "work", "home", False, False, "car")]
    day = pd.DataFrame(rows, columns=["person_id", "trip_index", "departure_time", "arrival_time",
                                      "preceding_purpose", "following_purpose", "to_own_workplace",
                                      "is_synthetic_closure", "mode"])
    day["is_first_trip"] = day.trip_index.eq(0)
    day["is_last_trip"] = day.trip_index.eq(1)
    day["followed_by_dropped_leg"] = False
    day["time_imputed"] = False
    out, outcome = _move(day, with_place=("o",))
    assert out.drop(columns="is_morning_return").equals(day) and not out.is_morning_return.any()
    assert outcome.empty and list(outcome.columns) == ["person_id", "outcome"]


def test_the_draw_does_not_depend_on_the_row_order():
    trips = pd.concat([_day("a"), _day("b", first_own_departure=25200)], ignore_index=True)
    shuffled = trips.sample(frac=1.0, random_state=7)
    out, outcome = _move(trips, with_place=("a", "b"))
    out_shuffled, outcome_shuffled = _move(shuffled, with_place=("a", "b"))
    pd.testing.assert_frame_equal(out.reset_index(drop=True), out_shuffled.reset_index(drop=True))
    assert _outcomes(outcome) == _outcomes(outcome_shuffled) == {"a": "moved", "b": "moved"}


def test_the_trip_count_of_every_person_is_unchanged():
    trips = pd.concat([_day("a"), _day("b", first_own_departure=22800), _day("c")], ignore_index=True)
    out, _outcome = _move(trips, with_place=("a", "b"))
    assert out.groupby("person_id").size().to_dict() == trips.groupby("person_id").size().to_dict()
    assert out[["person_id", "trip_index"]].equals(trips[["person_id", "trip_index"]])


def test_the_moved_day_keeps_the_evening_class_and_gains_the_morning_flag():
    out, _outcome = _move(_day())
    classes = W.classify_persons(W.stays_from_trip_table(out), ["person_id"]).set_index("person_id")
    assert classes.loc["p", "work_time_class"] == "evening" and bool(classes.loc["p", "morning"])


def test_a_cut_bin_is_drawn_by_its_remaining_share():
    # the return must leave by 06:15:59: the first bin keeps all 900 seconds, the second 60
    limit = 375 * 60 + 59
    out, outcome = _move(_many(8000, first_own_departure=limit + 1800 + 300), with_place=range(8000))
    assert set(outcome["outcome"]) == {"moved"}
    departures = out.loc[out.is_morning_return, "departure_time"]
    assert departures.max() <= limit
    share_second = float((departures >= 375 * 60).mean())
    assert 0.04 <= share_second <= 0.09


def test_a_departure_can_fall_on_seven_thirty():
    reference = pd.DataFrame({"bin_start_min": [435, 449], "bin_end_min": [449, 450], "share": [0.0, 1.0]})
    out, _outcome = _move(_many(2000), with_place=range(2000), reference=reference)
    departures = out.loc[out.is_morning_return, "departure_time"]
    assert departures.max() == 450 * 60 and departures.min() >= 449 * 60


def test_a_missing_own_workplace_marker_raises():
    day = _day()
    day["to_own_workplace"] = day["to_own_workplace"].astype(object)
    day.loc[0, "to_own_workplace"] = None
    with pytest.raises(ValueError, match="to_own_workplace"):
        _move(day)
    with pytest.raises(KeyError, match="is_synthetic_closure"):
        _move(_day().drop(columns="is_synthetic_closure"))


def test_a_day_that_does_not_start_at_home_raises():
    day = _day()
    day.loc[0, "preceding_purpose"] = "other"
    with pytest.raises(ValueError, match="does not start at home"):
        _move(day)


def test_the_reference_table_is_checked():
    with pytest.raises(ValueError, match="sum"):
        _move(_day(), reference=REFERENCE.assign(share=[0.5, 0.2]))
    with pytest.raises(KeyError, match="share"):
        _move(_day(), reference=REFERENCE.drop(columns="share"))


def test_the_committed_reference_table_loads():
    table = N.load_reference(os.path.join(TRIPS_DATA_PATH, N.DEFAULT_REFERENCE_PATH))
    assert table["bin_start_min"].min() == 300 and table["bin_end_min"].max() == 450


# --------------------------------------------------------------------------- the stage

TRIPS_DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eqasim-data", "data")


class _PathContext(_StubContext):
    def __init__(self, declared, stages, config, path):
        super().__init__(declared, stages=stages, config=config)
        self._path = path

    def path(self):
        return str(self._path)


def _stage_context(tmp_path, stages, **config):
    recorder = _ConfigureRecorder()
    TRIPS.configure(recorder)
    full = _trips_day_config(**{N.KEY_ENABLED: True, N.KEY_MIN_HOME_STAY_S: N.DEFAULT_MIN_HOME_STAY_S,
                                N.KEY_MAX_UNPLACED_SHARE: N.DEFAULT_MAX_UNPLACED_SHARE,
                                N.KEY_REFERENCE_PATH: N.DEFAULT_REFERENCE_PATH,
                                N.KEY_MAX_WITHOUT_PLACE_SHARE: N.DEFAULT_MAX_WITHOUT_PLACE_SHARE})
    full.update(config)
    return _PathContext(recorder, stages, full, tmp_path)


def _contract_day(person, first_own_departure=36000):
    day = _day(person=person, first_own_departure=first_own_departure)
    day["trip_duration"] = day["arrival_time"] - day["departure_time"]
    day["activity_duration"] = day.groupby("person_id")["departure_time"].shift(-1) - day["arrival_time"]
    return day


def _stage_trips():
    """Night person 8 (place), night person 9 (external workplace), ordinary person 10."""
    ordinary = _contract_day(10).iloc[:2].copy()
    ordinary.loc[1, "following_purpose"] = "home"
    ordinary["is_last_trip"] = ordinary.trip_index.eq(1)
    ordinary["activity_duration"] = [ordinary.loc[1, "departure_time"] - ordinary.loc[0, "arrival_time"], np.nan]
    return pd.concat([_contract_day(8), _contract_day(9), ordinary], ignore_index=True)


def _place_stages(trips):
    work = pd.DataFrame({"person_id": [8, 9], "location_id": ["w8", "ext9"]})
    places = pd.DataFrame({"location_id": ["w8", "ext9"], "has_place": [True, False], "place_type": ["x", None],
                           "is_shift_place": [True, False], "town": ["BS", None], "site_id": ["", ""]})
    return {"synthesis.population.trips": trips, LOCATIONS_STAGE: (work, pd.DataFrame()), PLACES_STAGE: places}


_OFF = {TRIPS.KEY_ENABLED: False, TRIPS.KEY_DAY_ABSENCE_ENABLED: False}


def test_configure_requests_the_places_whenever_the_morning_return_is_on():
    for enabled in (True, False):
        recorder = _ConfigureRecorder()
        recorder.config_keys[N.KEY_ENABLED] = None
        stub = _Overrides(recorder, {N.KEY_ENABLED: enabled})
        TRIPS.configure(stub)
        assert (PLACES_STAGE in recorder.stages) is enabled
        assert (LOCATIONS_STAGE in recorder.stages) is enabled
    recorder = _ConfigureRecorder()
    TRIPS.configure(recorder)
    assert recorder.config_keys[N.KEY_ENABLED] is True
    assert recorder.config_keys[N.KEY_MIN_HOME_STAY_S] == 300.0
    assert recorder.config_keys[N.KEY_MAX_UNPLACED_SHARE] == 0.10
    assert recorder.config_keys[N.KEY_MAX_WITHOUT_PLACE_SHARE] == 0.5
    assert recorder.config_keys[N.KEY_REFERENCE_PATH] == N.DEFAULT_REFERENCE_PATH


class _Overrides:
    """A configure recorder whose config() returns an override for some keys (synpp's resolved value)."""

    def __init__(self, recorder, overrides):
        self._recorder, self._overrides = recorder, overrides

    def stage(self, name, **kwargs):
        self._recorder.stage(name, **kwargs)

    def config(self, name, default=None, volatile=False):
        self._recorder.config(name, default)
        return self._overrides.get(name, default)


def test_switch_off_is_byte_identical(tmp_path):
    trips = _stage_trips()
    context = _stage_context(tmp_path, {"synthesis.population.trips": trips}, **_OFF, **{N.KEY_ENABLED: False})
    assert TRIPS.execute(context) is trips
    # the commute-day path: no stage of the morning return is read, no column is added
    plain = _trips_day_stages(_states_frame([]), trips=_trips())
    off = TRIPS.execute(_stage_context(tmp_path, plain, **{N.KEY_ENABLED: False}))
    assert N.MORNING_RETURN_COLUMN not in off.columns
    assert not (tmp_path / N.OUTCOME_FILE_NAME).exists()


def test_only_the_morning_return_switched_on_still_moves_the_closure(tmp_path):
    trips = _stage_trips()
    before = trips.copy()
    out = TRIPS.execute(_stage_context(tmp_path, _place_stages(trips), **_OFF))
    assert out is not trips and trips.equals(before)                 # the input frame is not modified
    first = out[out.person_id == 8].iloc[0]
    assert bool(first.is_morning_return) and first.preceding_purpose == "work"
    assert not out.loc[out.person_id != 8, N.MORNING_RETURN_COLUMN].any()
    assert out.groupby("person_id").size().to_dict() == trips.groupby("person_id").size().to_dict()


def test_the_outcome_frame_has_one_row_per_evening_person(tmp_path):
    TRIPS.execute(_stage_context(tmp_path, _place_stages(_stage_trips()), **_OFF))
    outcome = pd.read_csv(tmp_path / N.OUTCOME_FILE_NAME)
    assert outcome.set_index("person_id")["outcome"].to_dict() == {8: "moved", 9: "without_place"}


def test_the_stage_reports_the_counts_as_stage_info(tmp_path):
    context = _stage_context(tmp_path, _place_stages(_stage_trips()), **_OFF)
    TRIPS.execute(context)
    counts = context.info[TRIPS.INFO_KEY]["morning_return"]
    assert counts["moved"] == 1 and counts["without_place"] == 1 and counts["no_departure_fits"] == 0


def test_the_stage_raises_when_too_many_night_days_have_no_fitting_departure(tmp_path):
    # 05:00: no return of the committed table (05:00 to 07:30) arrives 300 s before it
    trips = pd.concat([_contract_day(8, first_own_departure=18000), _contract_day(9)], ignore_index=True)
    stages = _place_stages(trips)
    stages[PLACES_STAGE]["has_place"] = True
    with pytest.raises(ValueError, match="no fitting departure"):
        TRIPS.execute(_stage_context(tmp_path, stages, **_OFF))
    # at a limit of one half, one of two is allowed
    out = TRIPS.execute(_stage_context(tmp_path, stages, **_OFF, **{N.KEY_MAX_UNPLACED_SHARE: 0.5}))
    assert int(out[N.MORNING_RETURN_COLUMN].sum()) == 1


_INVALID_LIMITS = [(N.KEY_MAX_UNPLACED_SHARE, float("nan")), (N.KEY_MAX_UNPLACED_SHARE, 30),
                   (N.KEY_MAX_WITHOUT_PLACE_SHARE, float("nan")), (N.KEY_MAX_WITHOUT_PLACE_SHARE, -0.1),
                   (N.KEY_MIN_HOME_STAY_S, float("nan")), (N.KEY_MIN_HOME_STAY_S, -1.0),
                   (N.KEY_MIN_HOME_STAY_S, float("inf"))]


@pytest.mark.parametrize("key, value", _INVALID_LIMITS)
def test_an_invalid_morning_return_limit_raises_before_processing(tmp_path, key, value):
    # NaN compares false with every share and 30 (a percentage) exceeds every share: both would switch the failure
    # check off silently. The DAG build refuses them (configure), and so does execute before any day is processed.
    with pytest.raises(ValueError, match=key):
        TRIPS.configure(_Overrides(_ConfigureRecorder(), {key: value}))
    stages = _place_stages(pd.concat([_contract_day(8, first_own_departure=1), _contract_day(9)], ignore_index=True))
    with pytest.raises(ValueError, match=key):
        TRIPS.execute(_stage_context(tmp_path, stages, **_OFF, **{key: value}))
    assert not (tmp_path / N.OUTCOME_FILE_NAME).exists()  # nothing was processed
    # with the morning return off the keys are not read, so they are not checked either
    TRIPS.configure(_Overrides(_ConfigureRecorder(), {key: value, N.KEY_ENABLED: False}))


def test_a_valid_limit_is_exceeded_when_every_night_day_is_unplaced(tmp_path):
    # Both night days have a place and leave at second 1: no return of the table fits, the unplaced share is 1.0.
    trips = pd.concat([_contract_day(8, first_own_departure=1), _contract_day(9, first_own_departure=1)],
                      ignore_index=True)
    stages = _place_stages(trips)
    stages[PLACES_STAGE]["has_place"] = True
    with pytest.raises(ValueError, match="2 of 2 night days .* no fitting departure"):
        TRIPS.execute(_stage_context(tmp_path, stages, **_OFF, **{N.KEY_MAX_UNPLACED_SHARE: 0.5}))


def test_a_high_share_without_a_place_warns_and_above_the_limit_raises(tmp_path, caplog):
    # persons 8 (place) and 9 (external workplace): half of the night days have no place
    with caplog.at_level(logging.WARNING):
        TRIPS.execute(_stage_context(tmp_path, _place_stages(_stage_trips()), **_OFF,
                                     **{N.KEY_MAX_WITHOUT_PLACE_SHARE: 0.6}))
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "without a place" in r.getMessage()]
    with pytest.raises(ValueError, match="without a place"):
        TRIPS.execute(_stage_context(tmp_path, _place_stages(_stage_trips()), **_OFF,
                                     **{N.KEY_MAX_WITHOUT_PLACE_SHARE: 0.4}))


def test_no_night_day_with_a_place_raises_whatever_the_limit(tmp_path):
    # a broken places join leaves every night day without a place: a share of 1.0 always stops the stage
    stages = _place_stages(_stage_trips())
    stages[PLACES_STAGE]["has_place"] = False
    with pytest.raises(ValueError, match="without a place"):
        TRIPS.execute(_stage_context(tmp_path, stages, **_OFF, **{N.KEY_MAX_WITHOUT_PLACE_SHARE: 1.0}))


def test_a_workplace_without_a_row_in_the_places_raises(tmp_path):
    stages = _place_stages(_stage_trips())
    stages[PLACES_STAGE] = stages[PLACES_STAGE].iloc[:1]
    with pytest.raises(ValueError, match="no row"):
        TRIPS.execute(_stage_context(tmp_path, stages, **_OFF))


def test_the_stage_runs_without_a_weights_table(tmp_path):
    # only the places and the workplaces are read: no weights key is declared, no weights stage requested
    recorder = _ConfigureRecorder()
    TRIPS.configure(recorder)
    assert not any("weight" in key for key in recorder.config_keys)
    assert "braunschweig.synthesis.shift_days.workplace_exchange_stage" not in recorder.stages
    out = TRIPS.execute(_stage_context(tmp_path, _place_stages(_stage_trips()), **_OFF))
    assert int(out[N.MORNING_RETURN_COLUMN].sum()) == 1


def test_the_commute_day_path_applies_the_rule_after_the_chain_check(tmp_path):
    trips = _trips()
    trips["is_synthetic_closure"] = False
    night = _contract_day(8)
    night["wegkm_imp"] = 5.0
    trips = pd.concat([trips, night[trips.columns]], ignore_index=True)
    stages = dict(_trips_day_stages(_states_frame([]), trips=trips))
    stages.update({key: value for key, value in _place_stages(trips).items() if key != "synthesis.population.trips"})
    stages[LOCATIONS_STAGE] = (pd.DataFrame({"person_id": [8], "location_id": ["w8"]}), pd.DataFrame())
    out = TRIPS.execute(_stage_context(tmp_path, stages))
    person = out[out.person_id == 8]
    assert person.iloc[0].is_morning_return and person.iloc[-1].following_purpose == "work"
    assert (person.following_purpose.iloc[:-1].to_numpy() == person.preceding_purpose.iloc[1:].to_numpy()).all()


def test_validate_hashes_the_reference_table_by_content(tmp_path):
    from braunschweig.popsim.stage.config_keys import KEY_DEPARTURE_TIME_MODEL

    table = tmp_path / "morning.csv"
    table.write_bytes(b"bin_start_min,bin_end_min,share\n300,315,1.0\n")

    class _Validate:
        def __init__(self, enabled):
            self._config = {"data_path": str(tmp_path), KEY_DEPARTURE_TIME_MODEL: "eqasim_uniform",
                            N.KEY_ENABLED: enabled, N.KEY_REFERENCE_PATH: str(table)}

        def config(self, option):
            return self._config[option]

    before = TRIPS.validate(_Validate(True))
    table.write_bytes(b"bin_start_min,bin_end_min,share\r\n300,315,1.0\r\n")
    assert TRIPS.validate(_Validate(True)) == before
    table.write_bytes(b"bin_start_min,bin_end_min,share\n300,316,1.0\n")
    assert TRIPS.validate(_Validate(True)) != before
    assert TRIPS.validate(_Validate(False))["morning_departure_reference"] is None
    table.unlink()
    with pytest.raises(RuntimeError, match="morning"):
        TRIPS.validate(_Validate(True))


def test_the_consumers_name_the_morning_return_column_of_the_rule():
    # The portal-trips and outside-tour-modes stages name the column instead of importing this module, so that
    # their cache tokens do not cover it; a renamed column would leave their morning-return counts silently at 0.
    from braunschweig.synthesis.outside_tour_modes import stage as outside_tour_modes_stage
    from braunschweig.synthesis.portal_trips import stage as portal_trips_stage

    assert portal_trips_stage._MORNING_RETURN_COLUMN == N.MORNING_RETURN_COLUMN
    assert outside_tour_modes_stage._MORNING_RETURN_COLUMN == N.MORNING_RETURN_COLUMN
