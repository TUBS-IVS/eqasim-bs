"""Tests for scripts/extract_srv_work_time_classes.py (issue #709, shift-days part 1, task 3).

A synthetic SrV fixture of 13 persons in two home districts (Braunschweig 03101, Gifhorn 03151):

====  =====  ======  ===================================================================
pers  home   school  day
====  =====  ======  ===================================================================
H1    03101  with    early day at a workplace in Braunschweig
H2    03101  without late day, Braunschweig
H3    03101  without ordinary day, Braunschweig (class other)
H4    03101  with    morning start at work AND terminal evening arrival, Braunschweig
H5    03101  without business trip only (other workplace), no own workplace
H6    03101  without first trip leaves the workplace at 06:00, no later work trip
H7    03151  with    early day, municipality 03151009 (Gifhorn district)
H8    03151  without ordinary day, workplace in Wolfsburg (03103000)
H9    03151  without ordinary day, workplace outside the region (03241001)
H10   03151  with    ordinary day, workplace municipality not asked (-8)
H11   03151  other   aged 10, a work-purpose trip: outside the person universe
H12   03151  with    late day, workplace in Wolfsburg
H13   03151  other   ordinary day, workplace in Wolfsburg (school class other, inside the universe)
====  =====  ======  ===================================================================

Plain weight 1 for everyone; the corrected weight is 2 for school class ``with``.
"""
import importlib.util
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import srv_participation_universe as U
from braunschweig.calibration import work_time_classes as W

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "extract_srv_work_time_classes.py"
_spec = importlib.util.spec_from_file_location("extract_srv_work_time_classes", SCRIPT)
X = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = X      # a dataclass of the script resolves its module through sys.modules
_spec.loader.exec_module(X)

_ZWECK_9 = {1: 1, 2: 2, 19: 8}


def _trip(person, wnr, to, start, dep, arr, dest="03101000", start_ags="03101000", valid="WAHR"):
    return {"HHNR": person, "PNR": 1, "WNR": wnr, "V_ZWECK": to, "E_ZWECK_9": _ZWECK_9.get(to, 7),
            "E_START_ZWECK": start, "E_BEGINN": dep, "E_ANKUNFT": arr, "V_ZIEL_AGS": dest,
            "V_START_AGS": start_ags, "E_WEG_GUELTIG": valid}


def _workday(person, arrival, departure, dest="03101000", length_after=60):
    """Home -> own workplace -> home; ``departure`` None leaves the day open at the workplace."""
    rows = [_trip(person, 1, 1, 19, arrival - 30, arrival, dest=dest)]
    if departure is not None:
        rows.append(_trip(person, 2, 19, 1, departure, departure + length_after, dest="03101000",
                          start_ags=dest))
    return rows


def _fixture():
    classes = {1: "with", 2: "without", 3: "without", 4: "with", 5: "without", 6: "without",
               7: "with", 8: "without", 9: "without", 10: "with", 11: "other", 12: "with", 13: "other"}
    kreis = {i: "03101" if i <= 6 else "03151" for i in classes}
    age = {i: 10 if i == 11 else 30 + i for i in classes}
    persons = pd.DataFrame({
        "HHNR": list(classes), "PNR": 1, "kreis": [kreis[i] for i in classes],
        "age": [float(age[i]) for i in classes], "sex": "f",
        "school_class": [classes[i] for i in classes],
        "weight_plain": 1.0,
        "weight": [2.0 if classes[i] == "with" else 1.0 for i in classes],
        "V_ALTER": [age[i] for i in classes], "V_ERW": [-8 if i == 11 else 10 for i in classes],
        "GEWICHT_P_ZENSUS": 1.0, "MITTL_WERKTAG": 1})
    trips = (
        _workday(1, 360, 840)                                            # early
        + _workday(2, 840, 1260)                                         # late
        + _workday(3, 540, 1000)                                         # ordinary
        + [_trip(4, 1, 19, 1, 400, 450),                                 # morning start at work
           _trip(4, 2, 1, 19, 1200, 1260)]                               # terminal evening arrival
        + [_trip(5, 1, 2, 19, 540, 600)]                                 # business trip only
        + [_trip(6, 1, 19, 1, 360, 420)]                                 # morning start, nothing else
        + _workday(7, 360, 840, dest="03151009")
        + _workday(8, 540, 1000, dest="03103000")
        + _workday(9, 540, 1000, dest="03241001")
        + _workday(10, 540, 1000, dest="-8")
        + _workday(11, 360, 840, dest="03151009")
        + _workday(12, 840, 1260, dest="03103000")
        + _workday(13, 540, 1000, dest="03103000"))
    persons["E_ANZ_WEGE"] = [sum(1 for t in trips if t["HHNR"] == i) for i in classes]
    households = pd.DataFrame({"HHNR": list(classes),
                               "AGS": [3101000 if kreis[i] == "03101" else 3151009 for i in classes]})
    return persons, pd.DataFrame(trips), households


def _frames(min_workers=2, **kwargs):
    persons, trips, households = _fixture()
    return X.work_time_frames(persons, trips, households, max_censored_rate=0.5, **kwargs)


def _tables(min_workers=2):
    frames = _frames()
    return frames, X.destination_table(frames, min_municipality_workers=min_workers)


def _row(table, **match):
    mask = pd.Series(True, index=table.index)
    for key, value in match.items():
        mask &= table[key] == value
    assert mask.sum() == 1, (match, int(mask.sum()))
    return table[mask].iloc[0]


# ------------------------------------------------------------------------------ the three bases
def test_shares_are_conditional_on_the_work_controls_persons():
    frames = _frames()
    base = frames.base_work_trip
    # H11 (aged 10) and H6 (no work-purpose trip) are not in the base
    assert len(base) == 11
    assert not base["HHNR"].isin([6, 11]).any()
    # a business-only day is in the base and is class other
    business = base[base["HHNR"] == 5].iloc[0]
    assert business["work_time_class"] == "other"
    persons, trips, households = _fixture()
    reduced = X.work_time_frames(persons[persons.HHNR != 11], trips[trips.HHNR != 11],
                                 households[households.HHNR != 11], max_censored_rate=0.5)
    first = X.home_kreis_table(frames)
    second = X.home_kreis_table(reduced)
    shared = [c for c in first.columns if c not in ("n_morning",)]
    pd.testing.assert_frame_equal(first[shared], second[shared])


def test_the_region_row_is_the_weighted_total():
    table = X.home_kreis_table(_frames())
    region = _row(table, level="total")
    base = _frames().base_work_trip
    assert region["code"] == U.REGION_CODE
    assert region["n_persons"] == len(base)
    for cls in W.CLASSES:
        expected = base.loc[base.work_time_class == cls, "weight"].sum() / base["weight"].sum()
        assert region["share_" + cls] == pytest.approx(expected)
    assert sum(region["share_" + c] for c in W.CLASSES) == pytest.approx(1.0)
    # an unsurveyed district is a zero row, never a missing one
    wolfsburg = _row(table, code="03103")
    assert wolfsburg["n_persons"] == 0 and np.isnan(wolfsburg["share_early"])
    assert len(table) == len(U.ZGB_KREISE) + 1


def test_plain_and_corrected_shares_differ_only_by_the_weight():
    base = _frames().base_work_trip
    region = _row(X.home_kreis_table(_frames()), level="total")
    early = base["work_time_class"] == "early"
    assert region["share_plain_early"] == pytest.approx(early.sum() / len(base))
    assert region["share_early"] == pytest.approx(
        base.loc[early, "weight"].sum() / base["weight"].sum())
    assert region["share_early"] != pytest.approx(region["share_plain_early"])
    # with identical weights both shares coincide
    same = base.assign(weight=base["weight_plain"])
    row = X.conditional_shares(same.assign(all="x"), "all", "weight").iloc[0]
    assert row["share_early"] == pytest.approx(row["share_plain_early"])


def test_destination_units_below_forty_workers_go_to_the_district_rest():
    # default threshold 40: every municipality of the 13-person fixture is below it
    frames = _frames()
    table = X.destination_table(frames)
    assert "municipality" not in set(table["unit_kind"])
    assert _row(table, unit_kind="district_rest", unit_id="03101_rest")["n_persons"] == 4
    # threshold 2 keeps the municipalities with two or more raw workers, the rest goes to the rest row
    table2 = X.destination_table(frames, min_municipality_workers=2)
    assert _row(table2, unit_kind="municipality", unit_id="03101000")["n_persons"] == 4
    assert _row(table2, unit_kind="municipality", unit_id="03103000")["n_persons"] == 3
    assert "03151009" not in set(table2["unit_id"])
    assert _row(table2, unit_kind="district_rest", unit_id="03151_rest")["n_persons"] == 1


def test_municipality_and_rest_rows_cover_the_region_without_overlap():
    frames, table = _tables()
    parts = table[table["unit_kind"].isin(["municipality", "district_rest"])]
    assert parts["unit_id"].is_unique
    region_persons = frames.base_work_trip["destination_kind"].eq("region").sum()
    assert parts["n_persons"].sum() == region_persons
    assert parts["n_effective"].gt(0).sum() >= 3
    # one rest row per district, also for a district without a respondent
    rest = table[table["unit_kind"] == "district_rest"]
    assert sorted(rest["unit_id"]) == sorted(k + "_rest" for k in U.ZGB_KREISE)
    assert _row(rest, unit_id="03154_rest")["n_effective"] == 0
    # group rows overlap the parts and are for reading only: they cover the same persons again
    groups = table[table["unit_kind"] == "group"]
    assert sorted(groups["unit_id"]) == ["braunschweig", "other_zgb", "salzgitter", "wolfsburg"]
    assert groups["n_persons"].sum() == region_persons
    assert _row(groups, unit_id="wolfsburg")["n_persons"] == 3
    # all non-group rows together are the whole base
    assert table[table["unit_kind"] != "group"]["n_persons"].sum() == len(frames.base_work_trip)


def test_an_unknown_municipality_is_a_row_not_a_loss():
    _, table = _tables()
    assert _row(table, unit_kind="unknown")["n_persons"] == 1
    assert _row(table, unit_kind="outside")["n_persons"] == 1
    business = _row(table, unit_kind="business_only")
    assert business["n_persons"] == 1 and business["n_other"] == 1


def test_a_malformed_municipality_code_raises():
    persons, trips, households = _fixture()
    trips.loc[(trips.HHNR == 3) & (trips.WNR == 1), "V_ZIEL_AGS"] = "31010"
    with pytest.raises(ValueError, match="V_ZIEL_AGS"):
        X.work_time_frames(persons, trips, households, max_censored_rate=0.5)


def test_wilson_interval_brackets_the_share_and_narrows_with_n():
    low, high = X.wilson_interval(0.05, 100)
    assert (low, high) == pytest.approx((0.0216, 0.1118), abs=5e-4)
    low2, high2 = X.wilson_interval(0.05, 1000)
    assert low < low2 < 0.05 < high2 < high
    assert all(np.isnan(v) for v in X.wilson_interval(0.5, 0))
    assert X.wilson_interval(0.0, 50)[0] == 0.0


def test_wolfsburg_inputs_hold_both_school_classes():
    frames = _frames()
    table = X.wolfsburg_inputs_table(frames)
    assert list(table["school_class"]) == ["with", "without"]
    with_row, without_row = table.iloc[0], table.iloc[1]
    # workers in Wolfsburg: H12 (with, late) and H8 (without, ordinary)
    assert (with_row["n_persons"], without_row["n_persons"]) == (1, 1)
    assert with_row["share_late"] == 1.0 and without_row["share_late"] == 0.0
    assert with_row["share_early"] == 0.0
    # the regional work-trip rate rests on the universe persons of the class, not on the workers
    universe = frames.work_universe
    rate = universe.loc[universe.school_class == "without"]
    expected = rate.loc[rate.has_work_trip, "weight"].sum() / rate["weight"].sum()
    assert without_row["work_trip_rate"] == pytest.approx(expected)
    assert without_row["n_universe_persons"] == len(rate)
    # the school-class-other worker (H13) is in no row, but counted: rows + other = all Wolfsburg workers
    assert table.attrs["n_workers_other"] == 1 and table.attrs["n_universe_other"] == 1
    assert table["n_persons"].sum() + table.attrs["n_workers_other"] == table.attrs["n_workers"] == 3


def test_the_wolfsburg_work_trip_rate_of_ages_20_to_69_leaves_out_older_persons():
    persons, trips, households = _fixture()
    # a 72-year-old employed person of class without, at home all day (no trip)
    extra = persons[persons.HHNR == 3].assign(HHNR=14, age=72.0, V_ALTER=72, E_ANZ_WEGE=0)
    persons = pd.concat([persons, extra], ignore_index=True)
    households = pd.concat([households, pd.DataFrame({"HHNR": [14], "AGS": [3101000]})], ignore_index=True)
    frames = X.work_time_frames(persons, trips, households, max_censored_rate=0.5)
    without = X.wolfsburg_inputs_table(frames).set_index("school_class").loc["without"]
    # class without: H2, H3, H5, H8, H9 with a work-purpose trip, H6 without; all aged 20-69; weight 1 each
    assert without["work_trip_rate"] == pytest.approx(5 / 7)
    assert without["work_trip_rate_20_69"] == pytest.approx(5 / 6)


# ------------------------------------------------------------------------------ morning departures
def _departures(minutes, weights=None):
    return pd.DataFrame({"morning_departure_min": minutes,
                         "weight": weights if weights is not None else [1.0] * len(minutes)})


def test_the_morning_distribution_has_ten_bins_that_sum_to_one():
    table = X.morning_departure_distribution(_departures([300, 310, 316, 400, 449], [1, 2, 3, 4, 5]),
                                             "weight")
    assert len(table) == 10
    assert table["bin_start_min"].iloc[0] == 300 and table["bin_end_min"].iloc[-1] == 450
    assert table["share"].sum() == pytest.approx(1.0)
    assert table["n_persons"].sum() == 5
    assert table["share"].iloc[0] == pytest.approx(3 / 15)


def test_a_morning_distribution_with_zero_total_weight_raises_and_names_the_departures():
    with pytest.raises(ValueError, match=r"1 eligible departure.*total weight"):
        X.morning_departure_distribution(_departures([360], [0.0]), "weight")


def test_a_departure_at_seven_thirty_falls_into_the_last_bin():
    table = X.morning_departure_distribution(_departures([450, 300]), "weight")
    assert table["n_persons"].iloc[-1] == 1 and table["n_persons"].iloc[0] == 1


def test_a_departure_at_seven_forty_is_in_no_bin(caplog):
    with caplog.at_level(logging.INFO):
        table = X.morning_departure_distribution(_departures([460, 330, 299]), "weight")
    assert table["n_persons"].sum() == 1
    assert "2/3" in caplog.text


def test_a_morning_start_without_a_later_trip_to_work_is_in_the_distribution():
    frames = _frames()
    table = X.morning_departure_distribution(frames.morning_starts, "weight")
    assert table["n_persons"].sum() == 2          # H4 (06:40, later work trip) and H6 (06:00, none)
    assert not frames.base_work_trip["HHNR"].isin([6]).any()
    assert _row(table, bin_start_min=360)["n_persons"] == 1
    assert _row(table, bin_start_min=390)["n_persons"] == 1
    # n_morning of the home-district table: only the persons of base 1 (H4)
    region = _row(X.home_kreis_table(frames), level="total")
    assert region["n_morning"] == 1


# ------------------------------------------------------------------------------ night balance
def test_the_night_balance_counts_a_person_in_both_directions():
    _, table = _tables(min_workers=2)
    unit = _row(table, unit_kind="municipality", unit_id="03101000")
    # H4 starts the day at the workplace and ends it there; H6 only starts
    assert unit["n_morning_start"] == 2
    assert unit["n_evening_terminal"] == 1
    # corrected weights: H4 (school class with) 2.0, H6 1.0
    assert unit["w_morning_start"] == pytest.approx(3.0)
    assert unit["w_evening_terminal"] == pytest.approx(2.0)
    group = _row(table, unit_kind="group", unit_id="braunschweig")
    assert group["n_morning_start"] == 2 and group["n_evening_terminal"] == 1
    summary = X.night_balance_summary(_frames())
    assert summary["morning_start"]["n_persons"] == 2
    assert summary["evening_terminal"]["n_persons"] == 1


def test_the_censored_rate_above_the_limit_raises():
    persons, trips, households = _fixture()
    # the trip that leaves the workplace of H1 has no departure time: the stay of H1 is censored
    trips.loc[(trips.HHNR == 1) & (trips.WNR == 2), "E_BEGINN"] = -1
    with pytest.raises(ValueError, match="censored stays"):
        X.work_time_frames(persons, trips, households, max_censored_rate=0.0, max_no_stay_rate=0.5)
    frames = X.work_time_frames(persons, trips, households, max_censored_rate=0.5, max_no_stay_rate=0.5)
    assert frames.diagnostics["n_censored"] == 1
    assert frames.base_work_trip.set_index("HHNR").loc[1, "work_time_class"] == "other"


def test_base_persons_with_a_work_trip_but_no_stay_are_counted_by_reason_and_bounded():
    persons, trips, households = _fixture()
    trips.loc[(trips.HHNR == 1) & (trips.WNR == 2), "E_BEGINN"] = -1    # H1: stay censored
    trips.loc[(trips.HHNR == 3) & (trips.WNR == 1), "E_ANKUNFT"] = -1   # H3: no valid opening trip
    trips.loc[(trips.HHNR == 2) & (trips.WNR == 1), "E_WEG_GUELTIG"] = "FALSCH"  # H2: flag only, still late
    # ten persons of base 1 have a trip to the own workplace (H1-H4, H7-H10, H12, H13): two without a stay
    with pytest.raises(ValueError, match="no stay"):
        X.work_time_frames(persons, trips, households, max_censored_rate=0.5, max_no_stay_rate=0.1)
    frames = X.work_time_frames(persons, trips, households, max_censored_rate=0.5, max_no_stay_rate=0.25)
    diag = frames.diagnostics
    assert (diag["n_base_with_own_workplace_trip"], diag["n_base_no_stay_censored"],
            diag["n_base_no_stay_no_valid_opening_trip"]) == (10, 1, 1)
    classes = frames.base_work_trip.set_index("HHNR")["work_time_class"]
    assert (classes[1], classes[2], classes[3]) == ("other", "late", "other")
