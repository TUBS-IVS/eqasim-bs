"""Hourly DWD station data to the weather situations of GRAL (#760, ADR-0297 P4). Pure functions.

Input are the three open-data zips of the DWD Climate Data Center for one station (hourly wind ``FF``, cloud
cover ``N``, solar radiation ``ST``). Each hour of the reference year gets a stability class (GRAL's
Recommendation guide 21.09, section 3.1.2, table 2) and is assigned to a weather SITUATION: wind direction
sector x wind speed class x stability class.

Time stamps of the three products (read in the DWD metadata and data):

* wind: ``MESS_DATUM`` = H (UTC) is the mean of (H-2):50 to (H-1):50. The metadata only name the day
  (23:51 to 23:50 UTC). Checked against the DWD's 10-minute data of the station (2020 to 2025, 51,410 hours): H is the
  mean of the six stamps H-60 to H-10 minutes (mean difference 0.025 m/s, the rounding; 0.12 m/s or more for any other
  six), and a 10-minute stamp is the END of its interval (the radiation of the 120 smoothest days is centred 4 min
  after true solar noon; +5 is expected for the end, -5 for the start);
* cloud: the observation at H (UTC);
* radiation: ``MESS_DATUM`` = HH:mm (UTC) is the END of a one-hour interval of true solar time, so the minute
  differs between days; values in J/cm2 per hour, ``ZENIT`` in degrees.

The radiation and the solar zenith of a wind hour are therefore the overlap-weighted mean of the radiation
intervals that overlap it.
"""
from __future__ import annotations

import glob
import io
import os
import zipfile

import numpy as np
import pandas as pd

LOCAL_TIME_ZONE = "Europe/Berlin"

#: Stability classes 1..7 = A..G.
CLASS_LETTERS = "ABCDEFG"
#: Daytime starts at this global radiation (guide 21.09, table 2).
DAYTIME_RADIATION_WATT_PER_SQUARE_METER = 20.0
#: Table 2, daytime: rows by wind speed [0,2), [2,3), [3,5), [5,6), [6,inf) m/s; columns by global radiation
#: >=925, [675,925), [175,675), <175 W/m2.
DAY_SPEED_LIMITS = (2.0, 3.0, 5.0, 6.0)
DAY_RADIATION_LIMITS = (175.0, 675.0, 925.0)
DAY_TABLE = ("AABD", "ABCD", "BBCD", "CCDD", "CDDD")
#: Table 2, night: rows by wind speed [0,2), [2,3), [3,inf); columns: vertical temperature gradient <0, >0.
NIGHT_SPEED_LIMITS = (2.0, 3.0)
NIGHT_TABLE = ("FG", "EF", "DD")
#: A speed class limit is needed at each of these, else one class would mix two rows of the table.
STABILITY_SPEED_LIMITS = (2.0, 3.0, 5.0, 6.0)
#: ASSUMPTION (ADR-0297 P4): at night, at least this cloud cover stands for "gradient < 0", less for "> 0"
#: (the split of the Pasquill night-time categories). The station measures no low-level temperature gradient.
NIGHT_CLOUD_EIGHTHS = 4
NIGHT_GRADIENT_MODES = ("cloud_cover", "negative", "positive")

#: DWD code -1 = sky not observable; ASSUMPTION: counted as fully covered.
SKY_OBSCURED_CODE = -1
SKY_OBSCURED_EIGHTHS = 8
SUN_BELOW_HORIZON_ZENITH_DEGREES = 90.0
JOULE_PER_SQUARE_CENTIMETER_HOUR_TO_WATT_PER_SQUARE_METER = 10_000.0 / 3600.0

#: A wind hour stamped H covers (H-2):50 to (H-1):50, see the module docstring.
_WIND_HOUR_START_MINUTES, _WIND_HOUR_END_MINUTES = -70, -10
#: Radiation counts as measured for a wind hour when its intervals cover at least this many of its 60 minutes
#: (the minute of the stamp drifts by one between days; one absent interval leaves about 30 minutes).
_MINIMUM_RADIATION_COVERAGE_MINUTES = 55.0

STATUS_MATCHED = "matched"
STATUS_MOVED = "moved"
MISSING_SPEED = "excluded_missing_speed"
MISSING_DIRECTION = "excluded_missing_direction"
MISSING_RADIATION = "excluded_missing_radiation"
MISSING_CLOUD = "excluded_missing_cloud"
EXCLUSION_STATUSES = (MISSING_SPEED, MISSING_DIRECTION, MISSING_RADIATION, MISSING_CLOUD)


# --- reading -------------------------------------------------------------------------------------------------

def find_zip(directory: str, product: str, station_id: int) -> str:
    """The one ``stundenwerte_<product>_<station>_*.zip`` of the directory."""
    pattern = f"stundenwerte_{product}_{station_id:05d}_*.zip"
    matches = sorted(glob.glob(os.path.join(glob.escape(directory), pattern)))
    if len(matches) != 1:
        raise FileNotFoundError(
            f"immission weather: expected exactly one {pattern} in {directory}, found {len(matches)}")
    return matches[0]


def read_product(path: str, columns: tuple) -> pd.DataFrame:
    """``MESS_DATUM`` (text) and ``columns`` (numbers) of the data file inside one DWD zip."""
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.startswith("produkt")]
        if len(names) != 1:
            raise ValueError(f"immission weather: {path} holds {len(names)} data files (produkt*), expected one")
        table = pd.read_csv(io.BytesIO(archive.read(names[0])), sep=";", skipinitialspace=True,
                            dtype={"MESS_DATUM": str})
    table.columns = [column.strip() for column in table.columns]
    missing = [column for column in ("MESS_DATUM", *columns) if column not in table.columns]
    if missing:
        raise ValueError(f"immission weather: {path} lacks the columns {missing}")
    table = table[["MESS_DATUM", *columns]].copy()
    table["MESS_DATUM"] = table["MESS_DATUM"].str.strip()
    return table


def _indexed(table: pd.DataFrame, time_format: str, path: str) -> pd.DataFrame:
    table.index = pd.DatetimeIndex(pd.to_datetime(table.pop("MESS_DATUM"), format=time_format)).tz_localize("UTC")
    if table.index.duplicated().any():
        raise ValueError(f"immission weather: {path} holds duplicate time stamps")
    return table.sort_index()


def read_station(directory: str, station_id: int) -> tuple:
    """``(wind, cloud, radiation, paths)`` of a station; missing values are NaN, tables indexed by UTC stamp.

    ``wind``: ``speed`` (m/s), ``direction`` (degrees the wind comes from, 10..360; the DWD code 0 for calm or
    variable wind, 990 and -999 are NaN). ``cloud``: ``eighths`` (0..8) and ``obscured`` (code -1).
    ``radiation``: ``radiation`` (W/m2) and ``zenith`` (degrees), indexed by the interval END.
    """
    paths = {product: find_zip(directory, product, station_id) for product in ("FF", "N", "ST")}

    wind = _indexed(read_product(paths["FF"], ("F", "D")), "%Y%m%d%H", paths["FF"])
    wind = pd.DataFrame({"speed": wind["F"].where(wind["F"] >= 0).astype(float),
                         "direction": wind["D"].where((wind["D"] > 0) & (wind["D"] <= 360)).astype(float)})

    cloud = _indexed(read_product(paths["N"], ("V_N",)), "%Y%m%d%H", paths["N"])
    obscured = cloud["V_N"] == SKY_OBSCURED_CODE
    eighths = cloud["V_N"].where((cloud["V_N"] >= 0) & (cloud["V_N"] <= 8)).astype(float)
    cloud = pd.DataFrame({"eighths": eighths.mask(obscured, SKY_OBSCURED_EIGHTHS), "obscured": obscured})

    radiation = _indexed(read_product(paths["ST"], ("FG_LBERG", "ZENIT")), "%Y%m%d%H:%M", paths["ST"])
    radiation = pd.DataFrame({
        "radiation": radiation["FG_LBERG"].where(radiation["FG_LBERG"] >= 0).astype(float)
        * JOULE_PER_SQUARE_CENTIMETER_HOUR_TO_WATT_PER_SQUARE_METER,
        "zenith": radiation["ZENIT"].where((radiation["ZENIT"] >= 0) & (radiation["ZENIT"] <= 180)).astype(float)})
    return wind, cloud, radiation, paths


def radiation_of_wind_hours(radiation: pd.DataFrame, hours: pd.DatetimeIndex) -> pd.DataFrame:
    """``radiation`` (W/m2) and ``zenith`` of each wind hour from the overlapping one-hour radiation intervals.

    The radiation is NaN when an overlapping interval has no value or the intervals cover too little of the
    hour. The zenith is NaN when the intervals with a zenith cover too little of it: an hour of which only the dark
    part is known must not count as night.
    """
    minute = pd.Timedelta(minutes=1)
    origin = pd.Timestamp("1970-01-01", tz="UTC")
    ends = np.asarray((radiation.index - origin) / minute, dtype=float)
    stamps = np.asarray((hours - origin) / minute, dtype=float)
    start, end = stamps + _WIND_HOUR_START_MINUTES, stamps + _WIND_HOUR_END_MINUTES
    values, zenith = radiation["radiation"].to_numpy(float), radiation["zenith"].to_numpy(float)

    first = np.searchsorted(ends, start, side="right")
    covered, zenith_weight = np.zeros(len(hours)), np.zeros(len(hours))
    value_sum, zenith_sum = np.zeros(len(hours)), np.zeros(len(hours))
    incomplete = np.zeros(len(hours), dtype=bool)
    for step in range(3):  # at most two intervals overlap; the third guards the one-minute drift of the stamps
        position = first + step
        exists = position < len(ends)
        index = np.where(exists, position, 0)
        overlap = np.clip(np.minimum(ends[index], end) - np.maximum(ends[index] - 60.0, start), 0.0, None)
        overlap = np.where(exists, overlap, 0.0)
        used = overlap > 0
        incomplete |= used & np.isnan(values[index])
        value_sum += np.where(used, overlap * np.nan_to_num(values[index]), 0.0)
        covered += overlap
        has_zenith = used & ~np.isnan(zenith[index])
        zenith_sum += np.where(has_zenith, overlap * np.nan_to_num(zenith[index]), 0.0)
        zenith_weight += np.where(has_zenith, overlap, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean_value = np.where((covered >= _MINIMUM_RADIATION_COVERAGE_MINUTES) & ~incomplete,
                              value_sum / covered, np.nan)
        mean_zenith = np.where(zenith_weight >= _MINIMUM_RADIATION_COVERAGE_MINUTES, zenith_sum / zenith_weight, np.nan)
    return pd.DataFrame({"radiation": mean_value, "zenith": mean_zenith}, index=hours)


def hourly_weather(wind: pd.DataFrame, cloud: pd.DataFrame, radiation: pd.DataFrame, year: int,
                   lead_hours: int = 0) -> pd.DataFrame:
    """One row per UTC hour stamp of ``year`` (plus ``lead_hours`` before it, for the direction persistence).

    Columns ``speed, direction, cloud_eighths, sky_obscured, radiation, zenith``; a stamp without a row in a
    product is NaN there.
    """
    start = pd.Timestamp(year=year, month=1, day=1, tz="UTC") - pd.Timedelta(hours=lead_hours)
    end = pd.Timestamp(year=year, month=12, day=31, hour=23, tz="UTC")
    hours = pd.date_range(start, end, freq="H")
    of_radiation = radiation_of_wind_hours(radiation, hours)
    table = pd.DataFrame({
        "speed": wind["speed"].reindex(hours),
        "direction": wind["direction"].reindex(hours),
        "cloud_eighths": cloud["eighths"].reindex(hours),
        "sky_obscured": cloud["obscured"].reindex(hours, fill_value=False).astype(bool),
        "radiation": of_radiation["radiation"],
        "zenith": of_radiation["zenith"],
    }, index=hours)
    if table.loc[table.index.year == year, "speed"].notna().sum() == 0:
        raise ValueError(f"immission weather: the wind data hold no speed in {year}")
    return table


def local_clock_hour(hours: pd.DatetimeIndex) -> np.ndarray:
    """Clock hour (0..23, ``Europe/Berlin``) of the middle of each wind hour; MATSim times are local."""
    middle = hours + pd.Timedelta(minutes=(_WIND_HOUR_START_MINUTES + _WIND_HOUR_END_MINUTES) / 2)
    return np.asarray(middle.tz_convert(LOCAL_TIME_ZONE).hour, dtype=int)


# --- classification ------------------------------------------------------------------------------------------

def _class_numbers(table: tuple) -> np.ndarray:
    return np.array([[CLASS_LETTERS.index(letter) + 1 for letter in row] for row in table])


def stability_class(speed, radiation, gradient_negative) -> np.ndarray:
    """Class 1..7 (A..G) of wind speed (m/s), global radiation (W/m2) and the night-time gradient column.

    Limits are half-open [low, high). ``gradient_negative`` is read only below the daytime radiation.
    """
    speed, radiation, gradient_negative = np.broadcast_arrays(
        np.asarray(speed, dtype=float), np.asarray(radiation, dtype=float), np.asarray(gradient_negative, dtype=bool))
    if np.isnan(speed).any() or np.isnan(radiation).any():
        raise ValueError("immission weather: stability class of a missing speed or radiation")
    day = _class_numbers(DAY_TABLE)[
        np.searchsorted(DAY_SPEED_LIMITS, speed, side="right"),
        3 - np.searchsorted(DAY_RADIATION_LIMITS, radiation, side="right")]
    night = _class_numbers(NIGHT_TABLE)[
        np.searchsorted(NIGHT_SPEED_LIMITS, speed, side="right"), np.where(gradient_negative, 0, 1)]
    return np.where(radiation >= DAYTIME_RADIATION_WATT_PER_SQUARE_METER, day, night)


def classify_hours(weather: pd.DataFrame, year: int, *, minimum_wind_speed: float, persistence_hours: int,
                   night_gradient: str) -> pd.DataFrame:
    """Status, speed, direction and stability class of every hour of ``year``.

    An hour is excluded for the FIRST of: no speed; no direction within the persistence; no radiation while the
    sun is above the horizon; no cloud cover when the night-time class needs it (speed below 3 m/s). Missing
    radiation with the sun below the horizon is 0 (``radiation_set_to_zero``).
    """
    if night_gradient not in NIGHT_GRADIENT_MODES:
        raise ValueError(f"immission weather: night_gradient={night_gradient!r} must be one of {NIGHT_GRADIENT_MODES}")
    direction = weather["direction"]
    if persistence_hours > 0:
        direction = direction.ffill(limit=persistence_hours)
    selected = weather.index.year == year
    table = weather.loc[selected].copy()
    table["direction_persisted"] = table["direction"].isna() & direction[selected].notna()
    table["direction"] = direction[selected]
    table["speed_raised"] = table["speed"] < minimum_wind_speed
    table["speed"] = table["speed"].mask(table["speed_raised"], minimum_wind_speed)
    table["radiation_set_to_zero"] = (table["radiation"].isna()
                                      & (table["zenith"] >= SUN_BELOW_HORIZON_ZENITH_DEGREES))
    table["radiation"] = table["radiation"].mask(table["radiation_set_to_zero"], 0.0)
    table["night"] = table["radiation"] < DAYTIME_RADIATION_WATT_PER_SQUARE_METER

    needs_cloud = (night_gradient == "cloud_cover") & table["night"] & (table["speed"] < NIGHT_SPEED_LIMITS[-1])
    status = np.select(
        [table["speed"].isna(), table["direction"].isna(), table["radiation"].isna(),
         needs_cloud & table["cloud_eighths"].isna()],
        list(EXCLUSION_STATUSES), default=STATUS_MATCHED)
    table["status"] = status

    valid = table["status"] == STATUS_MATCHED
    if night_gradient == "cloud_cover":
        gradient_negative = table["cloud_eighths"] >= NIGHT_CLOUD_EIGHTHS
    else:
        gradient_negative = pd.Series(night_gradient == "negative", index=table.index)
    classes = np.zeros(len(table), dtype=int)  # 0 = excluded hour
    chosen = valid.to_numpy()
    classes[chosen] = stability_class(table["speed"].to_numpy()[chosen], table["radiation"].to_numpy()[chosen],
                                      gradient_negative.to_numpy()[chosen])
    table["stability_class"] = classes
    return table


# --- situations ----------------------------------------------------------------------------------------------

def check_situation_settings(sector_width_degrees: float, speed_class_limits) -> None:
    if sector_width_degrees <= 0 or abs(360.0 / sector_width_degrees - round(360.0 / sector_width_degrees)) > 1e-9:
        raise ValueError(f"immission weather: sector width {sector_width_degrees} degrees must divide 360")
    limits = list(speed_class_limits)
    if any(upper <= lower for lower, upper in zip([0.0] + limits, limits)):
        raise ValueError(f"immission weather: speed class limits {limits} must be positive and increasing")
    missing = [limit for limit in STABILITY_SPEED_LIMITS if limit not in limits]
    if missing:
        raise ValueError(f"immission weather: speed class limits {limits} lack the stability limits {missing}")


def build_situations(hours: pd.DataFrame, *, sector_width_degrees: float, speed_class_limits,
                     minimum_class_hours: int) -> tuple:
    """``(situations, situation of each hour, status of each hour, dissolved class count)``.

    ``hours`` is the result of :func:`classify_hours`. A situation is a sector (centred on multiples of the
    width), a speed class and a stability class; it is represented by the sector centre and the mean speed of
    its own hours. A class with fewer than ``minimum_class_hours`` hours is dissolved: its hours go to the
    remaining situation of the SAME stability class with the smallest distance between the wind vectors.
    """
    check_situation_settings(sector_width_degrees, speed_class_limits)
    valid = hours.loc[hours["status"] == STATUS_MATCHED]
    if valid.empty:
        raise ValueError("immission weather: no valid hour")
    sectors = int(round(360.0 / sector_width_degrees))
    keys = pd.DataFrame({
        "stability_class": valid["stability_class"].astype(int),
        "sector": np.floor((valid["direction"] + sector_width_degrees / 2) / sector_width_degrees).astype(int)
        % sectors,
        "speed_class": np.searchsorted(speed_class_limits, valid["speed"], side="right"),
        "speed": valid["speed"],
    }, index=valid.index)
    names = ["stability_class", "sector", "speed_class"]
    classes = keys.groupby(names, sort=True).agg(speed=("speed", "mean"), hours=("speed", "size")).reset_index()

    classes["kept"] = classes["hours"] >= minimum_class_hours
    angle = np.radians(classes["sector"] * sector_width_degrees)
    u, v = classes["speed"] * np.sin(angle), classes["speed"] * np.cos(angle)
    classes["target"] = classes.index
    for index, row in classes.loc[~classes["kept"]].iterrows():
        candidates = classes.index[classes["kept"] & (classes["stability_class"] == row["stability_class"])]
        if len(candidates) == 0:
            raise ValueError(
                f"immission weather: no situation of stability class {CLASS_LETTERS[int(row['stability_class']) - 1]} "
                f"has {minimum_class_hours} hours; lower the minimum class hours")
        distance = np.hypot(u[candidates] - u[index], v[candidates] - v[index])
        classes.loc[index, "target"] = distance.idxmin()

    kept = classes.loc[classes["kept"]]
    number = pd.Series(np.arange(1, len(kept) + 1), index=kept.index)
    total = classes.groupby("target")["hours"].sum()
    situations = pd.DataFrame({
        "situation": number.to_numpy(),
        "wind_direction_degrees": (kept["sector"] * sector_width_degrees).to_numpy(float),
        "wind_speed_meters_per_second": kept["speed"].to_numpy(float),
        "stability_class": kept["stability_class"].to_numpy(int),
        "hours": total.reindex(kept.index).to_numpy(int),
    })

    of_class = keys[names].reset_index().merge(classes[names + ["target", "kept"]], on=names, how="left")
    of_class.index = valid.index
    situation = pd.Series(pd.NA, index=hours.index, dtype="Int64")
    situation.loc[valid.index] = number.loc[of_class["target"]].to_numpy()
    status = hours["status"].copy()
    status.loc[of_class.index[~of_class["kept"].to_numpy(bool)]] = STATUS_MOVED
    return situations, situation, status, int((~classes["kept"]).sum())


def hour_counts(situation: pd.Series, local_hour: np.ndarray, number_of_situations: int) -> np.ndarray:
    """``[S, 24]``: hours of situation s (row s-1) in local clock hour h."""
    counts = np.zeros((number_of_situations, 24), dtype=int)
    matched = situation.notna().to_numpy()
    np.add.at(counts, (situation[matched].to_numpy(int) - 1, np.asarray(local_hour)[matched]), 1)
    return counts


def equivalent_anemometer_height(station_height: float, station_roughness: float, surface_roughness: float,
                                 blending_height: float) -> float:
    """Height in the city's neutral log profile that has the speed measured at the station.

    Both profiles are matched at the blending height (Wieringa 1986, Q. J. R. Meteorol. Soc.):
    ``ln(h / z0c) = ln(zb / z0c) ln(zs / z0s) / ln(zb / z0s)``.
    """
    if not 0 < station_roughness < station_height < blending_height:
        raise ValueError("immission weather: station roughness < station height < blending height is required")
    if not 0 < surface_roughness < blending_height:
        raise ValueError("immission weather: surface roughness must lie between 0 and the blending height")
    return float(surface_roughness * np.exp(
        np.log(blending_height / surface_roughness) * np.log(station_height / station_roughness)
        / np.log(blending_height / station_roughness)))
