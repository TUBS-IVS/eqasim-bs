"""Tests for braunschweig.calibration.work_time_classes (issue #709, shift-days part 1)."""
import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import work_time_classes as W
from braunschweig.popsim.trips import mark_dropped_followers

NAN = float("nan")


def _frame(stays):
    frame = pd.DataFrame(stays)
    if "terminal" not in frame:  # in these fixtures a stay without departure is the end of the reported day
        frame["terminal"] = frame["departure_min"].isna()
    return frame


def _classes(stays):
    out = W.classify_persons(_frame(stays), ["person_id"])
    return out.set_index("person_id")["work_time_class"].to_dict()


def _hm(minutes):
    return divmod(int(minutes), 60)


# ----------------------------------------------------------------------------- the person rule
def test_each_class_and_the_priority_order():
    stays = {"person_id": [1, 2, 3, 4, 5, 5, 6],
             "arrival_min": [350, 850, 350, 1290, 350, 1300, 480],
             "departure_min": [845, 1325, 700, NAN, 845, NAN, 990]}
    assert _classes(stays) == {1: "early", 2: "late", 3: "other", 4: "evening", 5: "evening", 6: "other"}


def test_nursing_duty_times_fall_into_the_classes():
    # handovers at 13:15 and 20:45: early 05:45-13:30, late 12:55-21:05, night from 20:40
    stays = {"person_id": [1, 2, 3], "arrival_min": [345, 775, 1240], "departure_min": [810, 1265, NAN]}
    assert _classes(stays) == {1: "early", 2: "late", 3: "evening"}


def test_a_short_friday_day_is_not_an_early_shift():
    stays = {"person_id": [1, 2], "arrival_min": [405, 405], "departure_min": [780, 830]}  # 06:45-13:00, 06:45-13:50
    assert _classes(stays) == {1: "other", 2: "early"}


def test_two_stays_never_combine_into_one_class():
    stays = {"person_id": [8, 8], "arrival_min": [360, 660], "departure_min": [600, 840]}
    assert _classes(stays) == {8: "other"}


@pytest.mark.parametrize("arrival, departure, terminal, expected", [
    (1230, 1480, False, "evening"),   # 20:30 to 00:40 the next day: a night shift closed by a real return home
    (1410, 1500, False, "evening"),   # 23:30 arrival: inside the evening window, which runs to 23:59
    (1190, 1500, False, "other"),     # 19:50 arrival: before the evening window, although it ends after midnight
    (1295, 1400, False, "other"),     # an evening arrival with a departure before midnight is not an evening day
    (1435, NAN, True, "evening"),     # 23:55 arrival that ends the day
    (1439, NAN, True, "evening"),     # 23:59, the last minute of the window
    (1439.5, NAN, True, "evening"),   # 23:59:30 on the trip table (seconds / 60): still the minute 23:59
    (1440, NAN, True, "other"),       # 00:00 the next day is no evening arrival
    (1230, 1440, False, "evening"),   # a departure at exactly midnight closes the stay after midnight
    (1230, 1439.5, False, "other"),   # 23:59:30 is before midnight
])
def test_the_evening_day_covers_open_and_after_midnight_stays(arrival, departure, terminal, expected):
    stays = {"person_id": [9], "arrival_min": [arrival], "departure_min": [departure], "terminal": [terminal]}
    assert _classes(stays) == {9: expected}
    if not np.isnan(departure):  # the single-stay rule agrees on a stay with both times
        assert W.classify_stay(arrival, departure) == expected


@pytest.mark.parametrize("arrival, departure, expected", [
    # The trip table gives minutes as seconds / 60: a time counts in the whole minute it falls in, so a few
    # seconds past the last minute of a window are still inside it (every bound is a whole minute, inclusive).
    (900.5, 1300, "late"),            # arrival 15:00:30, the last minute of the late arrival window
    (750, 1350.5, "late"),            # stay 600 whole minutes (12:30 to 22:30:30), the late maximum
    (870.5, 1230, "late"),            # 14:30:30 to 20:30: 360 whole minutes (359.5 exact), the late minimum
    (420.5, 900.5, "early"),          # arrival 07:00:30 and departure 15:00:30, the last minutes of both windows
    (901, 1300, "other"),             # 15:01 is past the late arrival window
    (750, 1351, "other"),             # 601 minutes is past the late maximum
])
def test_a_time_counts_in_the_whole_minute_it_falls_in(arrival, departure, expected):
    stays = {"person_id": [9], "arrival_min": [arrival], "departure_min": [departure], "terminal": [False]}
    assert _classes(stays) == {9: expected} and W.classify_stay(arrival, departure) == expected


def test_the_morning_flag_counts_a_departure_in_the_last_minute_of_its_window():
    stays = {"person_id": [1, 2], "arrival_min": [NAN, NAN], "departure_min": [450.5, 451.0]}
    out = W.classify_persons(_frame(stays), ["person_id"]).set_index("person_id")
    assert out["morning"].to_dict() == {1: True, 2: False}


def test_a_stay_without_arrival_or_departure_has_no_early_or_late_class():
    stays = {"person_id": [1, 2], "arrival_min": [NAN, 350], "departure_min": [370, NAN]}
    out = W.classify_persons(_frame(stays), ["person_id"]).set_index("person_id")
    assert out["work_time_class"].to_dict() == {1: "other", 2: "other"}
    assert out["morning"].to_dict() == {1: True, 2: False}


def test_a_departure_at_exactly_seven_thirty_is_a_morning_stay():
    stays = {"person_id": [1, 2], "arrival_min": [NAN, NAN], "departure_min": [450, 451]}
    out = W.classify_persons(_frame(stays), ["person_id"]).set_index("person_id")
    assert out["morning"].to_dict() == {1: True, 2: False}


def test_an_open_stay_that_is_not_terminal_is_no_evening_day():
    stays = {"person_id": [1], "arrival_min": [1290], "departure_min": [NAN], "terminal": [False]}
    assert _classes(stays) == {1: "other"}


def test_classify_stay_agrees_with_the_person_rule():
    assert W.classify_stay(350, 840) == "early"
    assert W.classify_stay(790, 1300) == "late"
    assert W.classify_stay(480, 990) == "other"
    assert W.classify_stay(NAN, 990) == "other"
    for arrival, departure in [(350, 840), (790, 1300), (480, 990), (405, 780)]:
        stay = {"person_id": [1], "arrival_min": [arrival], "departure_min": [departure]}
        assert _classes(stay)[1] == W.classify_stay(arrival, departure)


# ----------------------------------------------------------------------------- SrV
def _srv(rows):
    columns = ["HHNR", "PNR", "WNR", "V_ZWECK", "E_START_ZWECK", "E_BEGINN", "E_ANKUNFT", "E_WEG_GUELTIG"]
    frame = pd.DataFrame(rows, columns=columns)
    frame["V_ZIEL_AGS"] = 3101000
    frame["V_START_AGS"] = 3101000
    return frame


def test_srv_first_trip_from_work_is_a_morning_stay():
    # first trip leaves the workplace at 06:10 (370), the person never returns to work
    trips = _srv([(1, 1, 1, 7, 1, 370, 400, -1)])
    stays = W.stays_from_srv(trips)
    assert len(stays) == 1
    assert pd.isna(stays["arrival_min"].iloc[0]) and stays["departure_min"].iloc[0] == 370
    assert not stays["terminal"].iloc[0]
    out = W.classify_persons(stays, ["HHNR", "PNR"])
    assert bool(out["morning"].iloc[0]) and out["work_time_class"].iloc[0] == "other"


def test_a_morning_start_without_a_later_trip_to_work_is_a_morning_stay():
    trips = _srv([(1, 1, 1, 7, 1, 400, 430, -1), (1, 1, 2, 2, 7, 600, 640, -1)])
    out = W.classify_persons(W.stays_from_srv(trips), ["HHNR", "PNR"])
    assert bool(out["morning"].iloc[0])


def test_srv_stay_is_closed_by_the_next_trip_and_keeps_the_municipality():
    trips = _srv([(1, 1, 1, 1, 7, 340, 350, -1), (1, 1, 2, 7, 1, 840, 880, -1)])
    trips.loc[0, "V_ZIEL_AGS"] = 3103000
    stays = W.stays_from_srv(trips)
    assert stays[["arrival_min", "departure_min", "terminal"]].values.tolist() == [[350, 840, False]]
    assert stays["workplace_ags"].iloc[0] == 3103000
    assert W.classify_persons(stays, ["HHNR", "PNR"])["work_time_class"].iloc[0] == "early"


def test_a_missing_municipality_stays_in_the_frame():
    trips = _srv([(1, 1, 1, 1, 7, 340, 350, -1)])
    trips["V_ZIEL_AGS"] = float("nan")
    stays = W.stays_from_srv(trips)
    assert len(stays) == 1 and pd.isna(stays["workplace_ags"].iloc[0])


def test_a_broken_sequence_after_an_evening_arrival_is_not_an_evening_day():
    # the trip that leaves the workplace has no departure time (SrV negative code): the sequence breaks
    broken = _srv([(1, 1, 1, 1, 7, 1280, 1300, -1), (1, 1, 2, 7, 1, -1, 1340, -1),
                   (1, 1, 3, 2, 7, 1350, 1380, -1)])
    stays = W.stays_from_srv(broken)
    assert stays.attrs["n_censored"] == 1 and stays.empty
    assert W.classify_persons(stays, ["HHNR", "PNR"]).empty  # absent counts as other
    last = _srv([(1, 1, 1, 1, 7, 1280, 1300, -1)])
    out = W.classify_persons(W.stays_from_srv(last), ["HHNR", "PNR"])
    assert out["work_time_class"].iloc[0] == "evening"


@pytest.mark.parametrize("leaves_work_min, expected", [
    (1480, "evening"),   # SrV runs E_BEGINN past 1440: 00:40 the next day closes the 20:30 stay after midnight
    (1440, "evening"),   # exactly midnight
    (1400, "other"),     # 23:20, before midnight
])
def test_a_srv_evening_stay_closed_after_midnight_is_an_evening_day(leaves_work_min, expected):
    trips = _srv([(1, 1, 1, 1, 7, 1200, 1230, -1), (1, 1, 2, 7, 1, leaves_work_min, leaves_work_min + 30, -1)])
    stays = W.stays_from_srv(trips)
    assert stays[["arrival_min", "departure_min", "terminal"]].values.tolist() == [[1230, leaves_work_min, False]]
    assert W.classify_persons(stays, ["HHNR", "PNR"])["work_time_class"].tolist() == [expected]


def test_srv_next_trip_from_elsewhere_censors_the_stay():
    trips = _srv([(1, 1, 1, 1, 7, 340, 350, -1), (1, 1, 2, 7, 2, 840, 880, -1)])
    stays = W.stays_from_srv(trips)
    assert stays.empty and stays.attrs["n_censored"] == 1


# ----------------------------------------------------------------------------- MiD
def _legs(rows):
    columns = ["H_ID", "P_ID", "W_ID", "W_ZWECK", "W_SZS", "W_SZM", "W_AZS", "W_AZM", "W_FOLGETAG"]
    frame = pd.DataFrame(rows, columns=columns)
    frame["followed_by_dropped_leg"] = False
    frame["time_imputed"] = False
    return frame


def test_only_the_own_workplace_counts():
    other_purpose = _legs([(1, 1, 1, 2, 5, 0, 5, 50, 0), (1, 1, 2, 3, 14, 0, 14, 30, 0)])
    assert W.stays_from_mid_legs(other_purpose).empty
    own = _legs([(1, 1, 1, 1, 5, 0, 5, 50, 0), (1, 1, 2, 3, 14, 0, 14, 30, 0)])
    out = W.classify_persons(W.stays_from_mid_legs(own), ["H_ID", "P_ID"])
    assert out["work_time_class"].iloc[0] == "early"


def test_mid_legs_give_closed_open_and_next_day_stays():
    closed = _legs([(1, 1, 1, 1, 5, 30, 6, 0, 0), (1, 1, 2, 3, 14, 5, 14, 30, 0)])
    stays = W.stays_from_mid_legs(closed)
    assert stays[["arrival_min", "departure_min", "terminal"]].values.tolist() == [[360, 845, False]]
    open_stay = _legs([(2, 1, 1, 1, 21, 0, 21, 40, 0)])
    stays = W.stays_from_mid_legs(open_stay)
    assert stays[["arrival_min", "terminal"]].values.tolist() == [[1300, True]]
    next_day = _legs([(3, 1, 1, 1, 23, 0, 0, 40, 1)])
    assert W.stays_from_mid_legs(next_day)["arrival_min"].iloc[0] == 40 + 1440


def test_next_day_arrivals_and_departures_use_the_next_day_flag():
    legs = _legs([(1, 1, 1, 1, 23, 0, 0, 30, 1),    # arrives 00:30 the next day at work
                  (1, 1, 2, 3, 6, 0, 6, 20, 0)])    # leaves for home at 06:00 on that day
    stays = W.stays_from_mid_legs(legs)
    assert stays["arrival_min"].iloc[0] == 1440 + 30
    assert stays["departure_min"].iloc[0] == 1440 + 360


def test_a_flagged_trip_that_departs_after_midnight_departs_on_the_next_day():
    """PR #722 second review: a flagged trip whose departure clock is not after its arrival clock (00:40-01:00)
    did not cross midnight, so it departs on the next day too. Read as 00:40 of the reporting day (the earlier
    rule), the stay at work from 20:30 would close before it opened; on the trip table the midnight repair reads
    24:40, so seed and reporting day disagreed."""
    legs = _legs([(1, 1, 1, 1, 20, 0, 20, 30, 0),   # arrives at work 20:30
                  (1, 1, 2, 3, 0, 40, 1, 0, 1)])    # leaves at 00:40 the next day, flagged
    stays = W.stays_from_mid_legs(legs)
    assert stays[["arrival_min", "departure_min"]].values.tolist() == [[1230, 1440 + 40]]
    # A stay in the evening window closed after midnight is a night shift: an evening day.
    assert W.classify_persons(stays, ["H_ID", "P_ID"])["work_time_class"].tolist() == ["evening"]


def test_the_next_day_code_701_is_not_a_next_day():
    legs = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 701)])
    assert W.stays_from_mid_legs(legs)["arrival_min"].iloc[0] == 360


def test_invalid_times_give_no_stay_and_are_counted():
    legs = _legs([(1, 1, 1, 1, 5, 0, 99, 99, 0)])
    stays = W.stays_from_mid_legs(legs)
    assert stays.empty and stays.attrs["n_invalid_times"] == 1


def test_a_partly_readable_leg_pair_gives_no_stay():
    # Opening leg: departure 99:99 (MiD "keine Angabe"), arrival 06:00. Closing leg: departure
    # 14:00, arrival 99:99. Each leg lacks one clock, so the SrV two-clock rule applies: no stay.
    legs = _legs([(1, 1, 1, 1, 99, 99, 6, 0, 0), (1, 1, 2, 3, 14, 0, 99, 99, 0)])
    stays = W.stays_from_mid_legs(legs)
    assert stays.empty
    assert stays.attrs["n_invalid_times"] == 1


def test_a_closing_leg_without_a_valid_clock_censors_the_stay():
    # The opening leg is fully readable; the closing leg leaves at 701 (not collected).
    legs = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 0), (1, 1, 2, 3, 701, 701, 14, 30, 0)])
    stays = W.stays_from_mid_legs(legs)
    assert stays.empty
    assert stays.attrs["n_censored"] == 1 and stays.attrs["n_invalid_times"] == 0


@pytest.mark.parametrize("marker", [None, np.nan, "False", "True", 2])
def test_the_dropped_leg_flag_must_be_complete_booleans(marker):
    legs = _legs([(1, 1, 1, 1, 20, 0, 21, 0, 0), (2, 1, 1, 1, 20, 0, 21, 0, 0)])
    legs["followed_by_dropped_leg"] = pd.Series([False, marker], dtype=object)
    with pytest.raises(ValueError, match="followed_by_dropped_leg"):
        W.stays_from_mid_legs(legs)


def test_the_dropped_leg_flag_accepts_zero_one_and_bool():
    legs = _legs([(1, 1, 1, 1, 20, 0, 21, 0, 0), (2, 1, 1, 1, 20, 0, 21, 0, 0)])
    legs["followed_by_dropped_leg"] = [0, 1]
    stays = W.stays_from_mid_legs(legs)
    assert stays["terminal"].tolist() == [True] and stays.attrs["n_censored"] == 1


def test_a_stay_whose_later_leg_the_trip_build_dropped_is_censored():
    raw = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 0), (1, 1, 2, 3, 14, 0, 14, 30, 0)])
    kept = raw.iloc[:1].drop(columns="followed_by_dropped_leg")
    marked = mark_dropped_followers(raw.drop(columns="followed_by_dropped_leg"), kept)
    assert marked["followed_by_dropped_leg"].tolist() == [True]
    stays = W.stays_from_mid_legs(marked)
    assert stays.empty and stays.attrs["n_censored"] == 1


def test_a_dropped_leg_after_a_closed_stay_censors_nothing():
    raw = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 0), (1, 1, 2, 3, 14, 0, 14, 30, 0),
                 (1, 1, 3, 2, 18, 0, 18, 30, 0)]).drop(columns="followed_by_dropped_leg")
    kept = raw.iloc[:2]
    marked = mark_dropped_followers(raw, kept)
    # Only the leg whose IMMEDIATE raw successor was dropped is marked.
    assert marked["followed_by_dropped_leg"].tolist() == [False, True]
    stays = W.stays_from_mid_legs(marked)
    assert stays[["arrival_min", "departure_min", "terminal"]].values.tolist() == [[360, 840, False]]
    assert stays.attrs["n_censored"] == 0


def test_mark_dropped_followers_leaves_complete_diaries_unmarked():
    raw = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 0)]).drop(columns="followed_by_dropped_leg")
    marked = mark_dropped_followers(raw, raw)
    assert marked["followed_by_dropped_leg"].tolist() == [False]


def test_mid_legs_without_the_next_day_column_raise():
    legs = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 0)]).drop(columns="W_FOLGETAG")
    with pytest.raises(KeyError, match="W_FOLGETAG"):
        W.stays_from_mid_legs(legs)


# ----------------------------------------------------------------------------- trip table
def _trips(rows, followed_by_dropped_leg=None):
    columns = ["person_id", "trip_index", "departure_time", "arrival_time", "to_own_workplace",
               "is_synthetic_closure"]
    frame = pd.DataFrame(rows, columns=columns)
    frame["followed_by_dropped_leg"] = ([False] * len(frame) if followed_by_dropped_leg is None
                                        else followed_by_dropped_leg)
    frame["time_imputed"] = False
    return frame


@pytest.mark.parametrize("hours, followed, expected_class, expected_censored", [
    # 21:00 arrival whose untimed rbW successor the trip build dropped; the plan repair closes the day.
    ([(20.5, 21.0, True, False), (22.0, 22.5, False, True)], [True, False], None, 1),
    # 14:00 arrival, its successor dropped, the next kept trip at 22:00: censored, not a late duty.
    ([(13.5, 14.0, True, False), (22.0, 22.5, False, False)], [True, False], None, 1),
    # Positive controls: the same days with the immediate successor kept.
    ([(20.5, 21.0, True, False), (22.0, 22.5, False, True)], [False, False], "evening", 0),
    ([(13.5, 14.0, True, False), (22.0, 22.5, False, False)], [False, True], "late", 0),
    # A kept closing trip leaving at 22:00 whose arrival is unreadable: censored as in the MiD reader (both
    # clock times make a leg readable), not a late duty closed at the readable departure.
    ([(13.5, 14.0, True, False), (22.0, NAN, False, False)], [False, False], None, 1),
])
def test_a_trip_table_stay_whose_closing_leg_was_dropped_is_censored(hours, followed, expected_class,
                                                                     expected_censored):
    trips = _trips([(1, i, dep * 3600, arr * 3600, own, closure)
                    for i, (dep, arr, own, closure) in enumerate(hours)], followed)
    stays = W.stays_from_trip_table(trips)
    classes = W.classify_persons(stays, ["person_id"])
    assert classes["work_time_class"].tolist() == ([] if expected_class is None else [expected_class])
    assert (stays.attrs["n_censored"], stays.attrs["n_stays_considered"]) == (expected_censored, 1)


def test_the_trip_table_and_the_mid_legs_censor_by_one_rule():
    # The same reported day as MiD legs (seed) and as a trip table (reporting day), the 15:00 leg dropped.
    raw = _legs([(1, 1, 1, 1, 13, 30, 14, 0, 0), (1, 1, 2, 2, 15, 0, 15, 30, 0),
                 (1, 1, 3, 8, 22, 0, 22, 30, 0)]).drop(columns="followed_by_dropped_leg")
    legs = mark_dropped_followers(raw, raw.iloc[[0, 2]])
    trips = _trips([(1, 0, 13.5 * 3600, 14 * 3600, True, False), (1, 1, 22 * 3600, 22.5 * 3600, False, False)],
                   legs["followed_by_dropped_leg"].tolist())
    from_legs, from_trips = W.stays_from_mid_legs(legs), W.stays_from_trip_table(trips)
    assert from_legs.empty and from_trips.empty
    assert from_legs.attrs["n_censored"] == from_trips.attrs["n_censored"] == 1


def test_a_synthetic_return_leaves_the_stay_open():
    arrival = 21 * 3600 + 40 * 60
    synthetic = _trips([(1, 0, 20 * 3600, arrival, True, False), (1, 1, arrival + 600, arrival + 1800, False, True)])
    out = W.classify_persons(W.stays_from_trip_table(synthetic), ["person_id"])
    assert out["work_time_class"].iloc[0] == "evening"
    observed = synthetic.assign(is_synthetic_closure=False)
    out = W.classify_persons(W.stays_from_trip_table(observed), ["person_id"])
    assert out["work_time_class"].iloc[0] == "other"


def test_a_morning_return_in_the_trip_table_is_a_morning_stay():
    trips = _trips([(1, 0, 6 * 3600 + 600, 6 * 3600 + 1800, False, False),     # 06:10 back home
                    (1, 1, 13 * 3600 + 600, 14 * 3600, False, False),
                    (1, 2, 20 * 3600, 21 * 3600 + 40 * 60, True, False)])
    trips["is_morning_return"] = [True, False, False]
    out = W.classify_persons(W.stays_from_trip_table(trips), ["person_id"])
    assert bool(out["morning"].iloc[0]) and out["work_time_class"].iloc[0] == "evening"
    no_column = trips.drop(columns="is_morning_return")
    out = W.classify_persons(W.stays_from_trip_table(no_column), ["person_id"])
    assert not bool(out["morning"].iloc[0])


def test_a_missing_own_workplace_marker_raises():
    trips = _trips([(1, 0, 100, 200, True, False)]).astype({"to_own_workplace": object})
    trips.loc[0, "to_own_workplace"] = None
    with pytest.raises(ValueError, match="to_own_workplace"):
        W.stays_from_trip_table(trips)


def test_a_missing_closure_flag_raises():
    trips = _trips([(1, 0, 100, 200, True, False)]).astype({"is_synthetic_closure": object})
    trips.loc[0, "is_synthetic_closure"] = None
    with pytest.raises(ValueError, match="is_synthetic_closure"):
        W.stays_from_trip_table(trips)


def test_an_unclassified_trip_lands_in_the_same_bucket_as_in_the_stay_builder():
    # Person 1: the dropped-successor flag on a trip whose arrival is also unreadable: the builder counts it as an
    # invalid time (the arrival is checked first), so the cause is an unreadable time. Person 2: readable and
    # flagged: censored in both.
    trips = _trips([(1, 0, 20 * 3600, NAN, True, False), (1, 1, 22 * 3600, 22.5 * 3600, False, True),
                    (2, 0, 20 * 3600, 21 * 3600, True, False), (2, 1, 22 * 3600, 22.5 * 3600, False, True),
                    # Person 3: a readable 14:00 arrival whose kept closing trip has no readable arrival: censored
                    # in both (the MiD reader's bucket for an unreadable closing leg). Person 4: a work trip
                    # with an unreadable departure opens no stay: an unreadable time.
                    (3, 0, 13.5 * 3600, 14 * 3600, True, False), (3, 1, 22 * 3600, NAN, False, False),
                    (4, 0, NAN, 21 * 3600, True, False)],
                   [True, False, True, False, False, False, False])
    stays = W.stays_from_trip_table(trips)
    assert (stays.attrs["n_invalid_times"], stays.attrs["n_censored"]) == (2, 2)
    causes = W.unclassified_stay_causes(trips, W.classify_persons(stays, ["person_id"]))
    assert causes.to_dict() == {1: W.CAUSE_UNREADABLE_TIME, 2: W.CAUSE_CENSORED_STAY, 3: W.CAUSE_CENSORED_STAY,
                                4: W.CAUSE_UNREADABLE_TIME}
    # One preparation shared by both readers (a stage sorts its trip table once) gives the same stays and causes;
    # a preparation of another trip table is refused.
    prepared = W.prepare_trip_table(trips)
    shared = W.stays_from_trip_table(trips, prepared=prepared)
    pd.testing.assert_frame_equal(shared, stays)
    assert shared.attrs == stays.attrs
    pd.testing.assert_series_equal(
        W.unclassified_stay_causes(trips, W.classify_persons(shared, ["person_id"]), prepared=prepared), causes)
    with pytest.raises(ValueError, match="another trip table"):
        W.stays_from_trip_table(trips.iloc[:2], prepared=prepared)


def test_a_lost_dropped_successor_flag_raises():
    trips = _trips([(1, 0, 100, 200, True, False)])
    with pytest.raises(KeyError, match="followed_by_dropped_leg"):
        W.stays_from_trip_table(trips.drop(columns="followed_by_dropped_leg"))
    trips = trips.astype({"followed_by_dropped_leg": object})
    trips.loc[0, "followed_by_dropped_leg"] = None
    with pytest.raises(ValueError, match="followed_by_dropped_leg"):
        W.stays_from_trip_table(trips)


# ----------------------------------------------------------------------------- SrV validity flag
def test_srv_wahr_falsch_strings_give_the_same_classes_as_minus_one_and_zero():
    rows = [(1, 1, 1, 1, 7, 1280, 1300, -1), (2, 1, 1, 1, 7, 340, 350, -1), (2, 1, 2, 7, 1, 840, 880, -1),
            (3, 1, 1, 1, 7, 1280, 1300, 0), (3, 1, 2, 7, 1, 1320, 1340, -1)]
    numeric = _srv(rows)
    text = numeric.assign(E_WEG_GUELTIG=numeric["E_WEG_GUELTIG"].map({-1: "WAHR", 0: "FALSCH"}))
    results = []
    for frame in (numeric, text):
        stays = W.stays_from_srv(frame)
        results.append((W.classify_persons(stays, ["HHNR", "PNR"]).values.tolist(),
                        stays.attrs["n_censored"], stays.attrs["n_trips_flag_false"]))
    assert results[0] == results[1]
    # person 3's first trip says FALSCH but has both clock times: it opens a stay like any other trip
    assert results[0][0] == [[1, 1, "evening", False], [2, 1, "early", False], [3, 1, "other", False]]


def test_an_unknown_srv_validity_value_raises():
    trips = _srv([(1, 1, 1, 1, 7, 340, 350, -1)])
    trips["E_WEG_GUELTIG"] = trips["E_WEG_GUELTIG"].astype(object)
    trips.loc[0, "E_WEG_GUELTIG"] = "VIELLEICHT"
    with pytest.raises(ValueError, match="VIELLEICHT"):
        W.stays_from_srv(trips)
    trips.loc[0, "E_WEG_GUELTIG"] = float("nan")
    with pytest.raises(ValueError, match="missing"):
        W.stays_from_srv(trips)


def test_a_srv_trip_with_a_missing_or_negative_time_is_invalid_and_counted():
    trips = _srv([(1, 1, 1, 1, 7, 340, -1, -1), (2, 1, 1, 1, 7, float("nan"), 350, -1)])
    stays = W.stays_from_srv(trips)
    assert stays.empty and stays.attrs["n_trips_invalid_time"] == 2


# ----------------------------------------------------------------------------- fix round 1
def test_an_unknown_or_missing_next_day_code_raises():
    legs = _legs([(1, 1, 1, 1, 5, 0, 6, 0, 7)])
    with pytest.raises(ValueError, match="W_FOLGETAG"):
        W.stays_from_mid_legs(legs)
    legs.loc[0, "W_FOLGETAG"] = float("nan")
    with pytest.raises(ValueError, match="W_FOLGETAG"):
        W.stays_from_mid_legs(legs)


def test_two_next_day_legs_shift_by_one_day_not_two():
    legs = _legs([(1, 1, 1, 3, 23, 0, 0, 30, 1),    # arrives 00:30 on day 2
                  (1, 1, 2, 3, 1, 0, 1, 30, 1),     # a second flagged leg
                  (1, 1, 3, 1, 2, 0, 3, 0, 1),      # arrives at work 03:00
                  (1, 1, 4, 3, 11, 0, 11, 30, 0)])  # leaves 11:00
    stays = W.stays_from_mid_legs(legs)
    assert stays[["arrival_min", "departure_min"]].values.tolist() == [[1440 + 180, 1440 + 660]]


def test_a_flag_that_is_a_string_raises():
    arrival = 21 * 3600
    trips = _trips([(1, 0, 20 * 3600, arrival, True, False)]).astype({"to_own_workplace": object})
    trips.loc[0, "to_own_workplace"] = "False"
    with pytest.raises(ValueError, match="to_own_workplace"):
        W.stays_from_trip_table(trips)
    ints = _trips([(1, 0, 20 * 3600, arrival, 1, 0)])
    assert len(W.stays_from_trip_table(ints)) == 1


def test_transparency_counts_are_in_attrs():
    trips = _srv([(1, 1, 1, 1, 7, 340, 350, -1), (2, 1, 1, 1, 7, 340, 350, 0), (3, 1, 1, 7, 1, -1, 350, 0),
                  (4, 1, 1, 7, 1, 360, 380, -1)])
    stays = W.stays_from_srv(trips)
    attrs = stays.attrs
    assert (attrs["n_trips"], attrs["n_trips_invalid_time"], attrs["n_trips_flag_false"],
            attrs["n_trips_flag_false_with_times"], attrs["n_first_trips_from_work"],
            attrs["n_first_trips_from_work_invalid"], attrs["n_stays_considered"]) == (4, 1, 2, 1, 2, 1, 3)
    morning = _trips([(1, 0, 6 * 3600, 7 * 3600, False, False), (1, 1, 8 * 3600, 9 * 3600, False, False)])
    morning["is_morning_return"] = [False, True]
    assert W.stays_from_trip_table(morning).attrs["n_morning_returns_not_first"] == 1


def test_a_srv_trip_flagged_falsch_with_both_clock_times_builds_stays_and_is_counted():
    # E_WEG_GUELTIG judges duration and length (< 100 km); the stay rules need the clock times only
    trips = _srv([(1, 1, 1, 1, 7, 340, 350, "FALSCH"), (1, 1, 2, 7, 1, 840, 880, "FALSCH"),
                  (2, 1, 1, 7, 1, 370, 400, "FALSCH")])
    stays = W.stays_from_srv(trips)
    stays = stays.sort_values("HHNR").reset_index(drop=True)
    assert stays["HHNR"].tolist() == [1, 2] and stays["departure_min"].tolist() == [840, 370]
    assert stays["arrival_min"].iloc[0] == 350 and pd.isna(stays["arrival_min"].iloc[1])
    assert stays["terminal"].tolist() == [False, False] and stays.attrs["n_censored"] == 0
    assert (stays.attrs["n_trips_flag_false"], stays.attrs["n_trips_flag_false_with_times"]) == (3, 3)
    classes = W.classify_persons(stays, ["HHNR", "PNR"]).set_index("HHNR")
    assert classes.loc[1, "work_time_class"] == "early" and bool(classes.loc[2, "morning"])
