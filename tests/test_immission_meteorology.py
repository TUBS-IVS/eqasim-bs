"""The weather stage of the dispersion pilot (#760, ADR-0297 P4) on synthetic DWD zips.

Defects these tests catch: a shifted row or column of the stability table, radiation taken from the wrong
hour or unit, traffic hours paired with UTC weather (also across daylight saving), hours that vanish without
a count, a sparse class moved across stability classes, and a wrong wind height handed to GRAL.
All numbers are synthetic; expected values are computed by hand in the comments.
"""
from __future__ import annotations

import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from braunschweig.immission import dwd_weather as weather
from braunschweig.immission import meteorology

# Guide 21.09, table 2, written from the plan: speeds are one inside each row and each lower row limit.
DAY_EXPECTED = {  # speed: classes at radiation >=925, 675-925, 175-675, <175
    (0.5, 1.9): "AABD", (2.0, 2.9): "ABCD", (3.0, 4.9): "BBCD", (5.0, 5.9): "CCDD", (6.0, 12.0): "CDDD"}
NIGHT_EXPECTED = {(0.5, 1.9): "FG", (2.0, 2.9): "EF", (3.0, 12.0): "DD"}


def test_stability_table_day_and_night():
    for speeds, letters in DAY_EXPECTED.items():
        for speed in speeds:
            for radiation_values, letter in zip(((925, 1100), (675, 924), (175, 674), (20, 174)), letters):
                for radiation in radiation_values:
                    got = weather.stability_class(speed, radiation, False)
                    assert "ABCDEFG"[int(got) - 1] == letter, (speed, radiation)
    for speeds, letters in NIGHT_EXPECTED.items():
        for speed in speeds:
            for negative, letter in zip((True, False), letters):
                got = weather.stability_class(speed, 19.9, negative)
                assert "ABCDEFG"[int(got) - 1] == letter, (speed, negative)


def _write_zip(directory, product, header, rows):
    text = header + "\n" + "\n".join(rows) + "\n"
    with zipfile.ZipFile(directory / f"stundenwerte_{product}_00662_test.zip", "w") as archive:
        archive.writestr(f"produkt_{product}.txt", text)


def _write_station(directory, wind, cloud, radiation):
    _write_zip(directory, "FF", "STATIONS_ID;MESS_DATUM;QN_3;   F;   D;eor",
               [f"662;{stamp};10; {speed}; {direction};eor" for stamp, speed, direction in wind])
    _write_zip(directory, "N", "STATIONS_ID;MESS_DATUM;QN_8;V_N_I; V_N;eor",
               [f"662;{stamp};1;I; {eighths};eor" for stamp, eighths in cloud])
    _write_zip(directory, "ST", "STATIONS_ID;MESS_DATUM;QN_592;FG_LBERG;ZENIT;eor",
               [f"662;{stamp};1;{value};{zenith};eor" for stamp, value, zenith in radiation])


def test_reading_codes_radiation_overlap_and_units(tmp_path):
    _write_station(
        tmp_path,
        wind=[("2024060110", 3.0, 360), ("2024060111", -999, 0), ("2024060112", 2.0, 990)],
        cloud=[("2024060110", -1), ("2024060111", -999)],
        # Intervals END at the stamp. 36 J/cm2 = 100 W/m2, 108 J/cm2 = 300 W/m2.
        radiation=[("2024060109:20", 36, 50), ("2024060110:20", 108, 40), ("2024060111:20", -999, 30)])
    wind, cloud, radiation, _ = weather.read_station(str(tmp_path), 662)
    assert list(wind["direction"].fillna(-1)) == [360, -1, -1]  # 0 and 990 are no direction
    assert np.isnan(wind["speed"].iloc[1])
    assert cloud["eighths"].iloc[0] == 8 and np.isnan(cloud["eighths"].iloc[1])
    assert radiation["radiation"].iloc[0] == pytest.approx(100.0)

    table = weather.hourly_weather(wind, cloud, radiation, 2024)
    hour = table.loc[pd.Timestamp("2024-06-01 10:00", tz="UTC")]
    # Wind hour 08:50..09:50 (stamp 10 UTC is 09:50 end): 30 min of the interval ending 09:20, 30 of 10:20.
    assert hour["radiation"] == pytest.approx((30 * 100 + 30 * 300) / 60)
    assert hour["zenith"] == pytest.approx(45.0)
    # Stamp 11 UTC overlaps the missing interval: no radiation, but the sun is up.
    assert np.isnan(table.loc[pd.Timestamp("2024-06-01 11:00", tz="UTC"), "radiation"])
    # Stamp 9 UTC: only half of the wind hour is covered, so its zenith cannot tell day from night.
    assert np.isnan(table.loc[pd.Timestamp("2024-06-01 09:00", tz="UTC"), "zenith"])


def test_local_hour_in_winter_and_summer_and_across_the_change():
    stamps = pd.DatetimeIndex(["2024-01-15 12:00", "2024-07-15 12:00", "2024-03-31 01:00", "2024-03-31 02:00",
                               "2024-01-01 00:00"], tz="UTC")
    # Middle of the hour is stamp - 40 min: 11:20 UTC = 12:20 CET; 11:20 UTC = 13:20 CEST;
    # 00:20 UTC = 01:20 CET; 01:20 UTC = 03:20 CEST (hour 2 does not exist); 23:20 UTC = 00:20 CET.
    assert list(weather.local_clock_hour(stamps)) == [12, 13, 1, 3, 0]


def _table(rows, start="2024-05-01 00:00"):
    index = pd.date_range(start, periods=len(rows), freq="H", tz="UTC")
    table = pd.DataFrame(rows, columns=["speed", "direction", "cloud_eighths", "radiation", "zenith"], index=index)
    table["sky_obscured"] = False
    return table.astype({"speed": float, "direction": float, "cloud_eighths": float, "radiation": float,
                         "zenith": float})


def test_every_excluded_hour_has_one_reason_and_persistence_is_bounded():
    nan = np.nan
    table = _table([
        (1.0, 90, 8, 0, 120),     # matched, night, cloudy: F
        (0.2, nan, 0, 0, 120),    # calm: raised to 0.5; direction of 1 h before; clear: G
        (1.0, nan, 8, 0, 120),    # 2 h back
        (1.0, nan, 8, 0, 120),    # 3 h back
        (1.0, nan, 8, 0, 120),    # 4 h back: excluded
        (nan, 90, 8, 0, 120),     # no speed
        (1.0, 90, 8, nan, 40),    # no radiation with the sun up
        (1.0, 90, 8, nan, 95),    # no radiation, sun down: night
        (1.0, 90, nan, 0, 120),   # night, slow, no cloud: excluded
        (4.0, 90, nan, 0, 120),   # night, 3 m/s or more: cloud not needed
    ])
    hours = weather.classify_hours(table, 2024, minimum_wind_speed=0.5, persistence_hours=3,
                                   night_gradient="cloud_cover")
    m = weather.STATUS_MATCHED
    assert list(hours["status"]) == [m, m, m, m, weather.MISSING_DIRECTION, weather.MISSING_SPEED,
                                     weather.MISSING_RADIATION, m, weather.MISSING_CLOUD, m]
    assert hours["direction_persisted"].sum() == 3 and hours["speed_raised"].sum() == 1
    assert list(np.flatnonzero(hours["radiation_set_to_zero"])) == [7]
    assert hours["speed"].iloc[1] == 0.5
    assert list(hours["stability_class"].iloc[[0, 1, 7, 9]]) == [6, 7, 6, 4]
    positive = weather.classify_hours(table, 2024, minimum_wind_speed=0.5, persistence_hours=3,
                                      night_gradient="positive")
    assert positive["status"].iloc[8] == m and positive["stability_class"].iloc[0] == 7


def test_persistence_reaches_into_the_previous_year():
    table = _table([(1.0, 90, 8, 0, 120), (1.0, np.nan, 8, 0, 120)], start="2023-12-31 23:00")
    hours = weather.classify_hours(table, 2024, minimum_wind_speed=0.5, persistence_hours=3,
                                   night_gradient="cloud_cover")
    assert len(hours) == 1 and hours["direction"].iloc[0] == 90


def test_sparse_class_goes_to_the_nearest_situation_of_its_stability_class():
    day = (8, 100.0, 40)  # radiation below 175 W/m2 in daytime: D
    rows = [(4.0, 90, *day)] * 3 + [(4.0, 270, *day)] * 3 + [(4.0, 100, *day)]  # the 100-degree hour is alone
    rows += [(1.0, 100, 8, 0.0, 120)] * 3                                       # F: must not receive it
    hours = weather.classify_hours(_table(rows), 2024, minimum_wind_speed=0.5, persistence_hours=3,
                                   night_gradient="cloud_cover")
    situations, situation, status, dissolved = weather.build_situations(
        hours, sector_width_degrees=10, speed_class_limits=[1, 2, 3, 4, 5, 6, 8], minimum_class_hours=2)
    assert list(situations["stability_class"]) == [4, 4, 6]
    assert list(situations["wind_direction_degrees"]) == [90, 270, 100]
    assert list(situations["hours"]) == [4, 3, 3]
    assert dissolved == 1 and situation.iloc[6] == 1 and status.iloc[6] == weather.STATUS_MOVED
    counts = weather.hour_counts(situation, np.arange(len(situation)) % 24, len(situations))
    assert counts.sum() == 10 and counts[0, 6] == 1
    with pytest.raises(ValueError, match="stability class F"):
        weather.build_situations(hours.iloc[[0, 1, 2, 3, 7]], sector_width_degrees=10,
                                 speed_class_limits=[1, 2, 3, 4, 5, 6, 8], minimum_class_hours=2)
    with pytest.raises(ValueError, match="stability limits"):
        weather.check_situation_settings(10, [1, 2, 4, 5, 6])


def test_equivalent_height_of_the_city_profile():
    # ln(h/0.5) = ln(120) ln(200) / ln(1200) = 4.787 * 5.298 / 7.090 = 3.578; h = 0.5 e^3.578 = 17.9 m.
    assert weather.equivalent_anemometer_height(10.0, 0.05, 0.5, 60.0) == pytest.approx(17.9, abs=0.05)
    # Equal roughness: the sensor height itself.
    assert weather.equivalent_anemometer_height(10.0, 0.05, 0.05, 60.0) == pytest.approx(10.0)


class _Context:
    def __init__(self, tmp_path, **overrides):
        self.values = {"data_path": str(tmp_path), **meteorology.DEFAULTS, **overrides}
        self.directory = tmp_path / "stage"
        self.directory.mkdir(exist_ok=True)

    def config(self, key, *default):
        return self.values[key]

    def path(self):
        return str(self.directory)


def test_stage_reports_counts_and_raises_above_the_excluded_bound(tmp_path):
    data = tmp_path / "braunschweig" / "dwd_00662"
    data.mkdir(parents=True)
    hours = pd.date_range("2023-12-31 22:00", "2025-01-01 02:00", freq="H", tz="UTC")
    stamps = [hour.strftime("%Y%m%d%H") for hour in hours]
    in_year = [stamp for stamp in stamps if stamp.startswith("2024")]
    absent = set(in_year[100:110])  # ten wind rows that do not exist
    _write_station(
        data,
        wind=[(stamp, 4.5 if stamp == in_year[200] else 3.5, 90) for stamp in stamps if stamp not in absent],
        cloud=[(stamp, 8) for stamp in stamps],
        # One interval without a value touches two wind hours, at night: both get radiation 0 and are counted.
        radiation=[(f"{stamp}:20", -999 if stamp == in_year[300] else 0, 120) for stamp in stamps])
    context = _Context(tmp_path)
    result = meteorology.execute(context)
    report = json.loads((context.directory / meteorology.REPORT_FILE_NAME).read_text())
    assert result["valid_hours"] == 8784 - 10 == int(result["hour_counts"].sum())
    assert report["excluded_hours"][weather.MISSING_SPEED] == 10
    assert report["missing_radiation_set_to_zero_hours"] == 2
    assert result["situations"]["stability_class"].tolist() == [4, 4]  # night, 3 m/s or more: D; two speed classes
    assert len(result["hours"]) == 8784 and result["hours"]["situation"].isna().sum() == 10
    assert result["anemometer_height_meters"] == pytest.approx(17.9, abs=0.05)
    with pytest.raises(RuntimeError, match="excluded"):
        meteorology.execute(_Context(tmp_path, immission_maximum_excluded_hour_share=0.001))
    with pytest.raises(RuntimeError, match="moved"):  # the one hour at 4.5 m/s
        meteorology.execute(_Context(tmp_path, immission_minimum_class_hours=2, immission_maximum_moved_hour_share=0.0))
    with pytest.raises(ValueError, match="must be"):
        meteorology.execute(_Context(tmp_path, immission_minimum_class_hours=True))
