"""Cost of a car kilometre per car, at prices of 2025 (issue #930).

Every price, consumption, upkeep rate and assumption is a row of the committed table ``TABLE_PATH`` under the data
path (data record ``driving_costs_2025``); this module only holds the rules that combine them:

- energy: price times consumption. Petrol and diesel cars: the mean consumption of the stock times the factor of the
  engine size (consumption of the size class over the mean of the fuel). Gas cars: the litres of petrol times the
  litres of autogas per litre of petrol. Plug-in hybrids: petrol and electricity by holder. A hybrid without a plug
  counts as a car of its fuel; hydrogen and other cars count as petrol cars of unknown engine size;
- upkeep (maintenance, repair, tyres, lubricants): the mean of all cars times the federal rate of the kind of car
  over the federal rate of all cars. The engine classes differ from those of the consumption;
- loss of value by distance: only with ``parts="energy_upkeep_depreciation"``;
- upkeep and loss of value are not paid by the driver of a company car, and for a share of the company cars the
  employer pays the energy, too.

An unknown engine size gives the mean of the drive type, an unknown charging place counts as home. Every such case is
counted and logged. A car without a drive type (routing car) has no cost.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.data.kba.fleet_tables import POWERTRAIN_LABELS
from braunschweig.synthesis.vehicles.residential_parking import NON_HOME, uniform

LOG = logging.getLogger(__name__)
TABLE_PATH = "braunschweig/costs/driving_costs_2025.csv"
TABLE_COLUMNS = ("key", "value", "unit", "reference_period", "source", "url", "note")
COST_PARTS = ("energy", "energy_upkeep", "energy_upkeep_depreciation")
HOLDERS = ("private", "company", "other")
#: A fallback that takes a larger share of the cars than this is a warning.
WARN_SHARE = 0.5
#: Upper bounds (cm3, included) of the engine classes; the last class is open.
CONSUMPTION_BOUNDS = (1399, 1599, 1999)
PETROL_UPKEEP_BOUNDS = (1199, 1699, 1999)
DIESEL_UPKEEP_BOUNDS = (1699, 1999)

_CONSUMPTION_CLASSES = ("upto_1399", "1400_1599", "1600_1999", "2000_plus")
_PETROL_UPKEEP_CLASSES = ("upto_1199", "1200_1699", "1700_1999", "2000_plus")
_DIESEL_UPKEEP_CLASSES = ("upto_1699", "1700_1999", "2000_plus")
_PHEV_KEYS = tuple(f"phev_{holder}_{quantity}" for holder in ("private", "company")
                   for quantity in ("fuel_low_l_per_100km", "fuel_high_l_per_100km",
                                    "electric_share_low_percent", "electric_share_high_percent"))
_SHARES = ("petrol_e10_share", "unknown_charging_place_home_share", "phev_range_position")
_DIVISORS = ("consumption_petrol_panel_mean_l_per_100km", "consumption_diesel_panel_mean_l_per_100km",
             "upkeep_rate_all_eur_per_100km", "company_private_use_users")
REQUIRED_KEYS = (
    "price_petrol_e5_eur_per_l", "price_petrol_e10_eur_per_l", "price_diesel_eur_per_l", "price_lpg_eur_per_l",
    "price_electricity_home_eur_per_kwh", "price_electricity_public_eur_per_kwh",
    "consumption_petrol_stock_mean_l_per_100km", "consumption_diesel_stock_mean_l_per_100km",
    *(f"consumption_{fuel}_panel_{size}_l_per_100km" for fuel in ("petrol", "diesel")
      for size in _CONSUMPTION_CLASSES),
    "lpg_litres_per_petrol_litre", "consumption_bev_kwh_per_100km", "phev_electric_km_consumption_ratio_to_bev",
    *_PHEV_KEYS, "upkeep_mean_eur_per_km",
    *(f"upkeep_rate_petrol_{size}_eur_per_100km" for size in _PETROL_UPKEEP_CLASSES),
    *(f"upkeep_rate_diesel_{size}_eur_per_100km" for size in _DIESEL_UPKEEP_CLASSES),
    *(f"upkeep_rate_{kind}_eur_per_100km" for kind in ("petrol_mean", "diesel_mean", "gas", "bev", "phev")),
    "other_drive_cost_ratio_to_petrol", "depreciation_eur_per_km", "company_free_energy_users",
    *_SHARES, *_DIVISORS,
)


def _checked(table: dict[str, float]) -> dict[str, float]:
    """``table`` if it holds every key with a possible value, else ``ValueError`` naming the keys."""
    missing = [key for key in REQUIRED_KEYS if key not in table]
    if missing:
        raise ValueError(f"Driving cost table lacks the keys {missing}")
    invalid = [key for key in REQUIRED_KEYS
               if not np.isfinite(table[key]) or table[key] < 0
               or (key in _DIVISORS and table[key] == 0) or (key in _SHARES and table[key] > 1)
               or (key.endswith("_percent") and table[key] > 100)]
    if table["company_free_energy_users"] > table["company_private_use_users"]:
        invalid.append("company_free_energy_users")
    if invalid:
        raise ValueError(f"Driving cost table has impossible values for {invalid}")
    return table


def read_table(data_path: str) -> dict[str, float]:
    """The committed table of prices, consumption and upkeep of 2025 as ``{key: value}``.

    ``data_path`` is the data path of the pipeline. Raises if the file, a column or a key is missing, a key occurs
    twice or a value is not a possible number.
    """
    path = Path(data_path) / TABLE_PATH
    if not path.is_file():
        raise FileNotFoundError(f"Driving cost table not found: {path}")
    frame = pd.read_csv(path, dtype={"key": str})
    if tuple(frame.columns) != TABLE_COLUMNS or frame.key.isna().any() or frame.key.duplicated().any():
        raise ValueError(f"Driving cost table {path} needs the columns {TABLE_COLUMNS} and one row per key")
    values = pd.to_numeric(frame.value, errors="raise").astype(float)
    LOG.info("[driving_costs] table %s with %d rows", path, len(frame))
    return _checked(dict(zip(frame.key, values)))


def _text(cars: pd.DataFrame, column: str) -> np.ndarray:
    """The column as stripped text; a missing column or value is the empty text (unknown)."""
    if column not in cars:
        return np.full(len(cars), "", dtype=object)
    values = cars[column]
    return values.astype(object).where(values.notna(), "").astype(str).str.strip().to_numpy(dtype=object)


def _engine_size_ccm(cars: pd.DataFrame) -> np.ndarray:
    """``displacement_ccm`` as a number; NaN where it is unknown (missing, empty or 0)."""
    text = _text(cars, "displacement_ccm")
    size = pd.to_numeric(pd.Series(text, dtype=object).where(text != "", np.nan), errors="coerce").to_numpy(float)
    invalid = (np.isnan(size) & (text != "")) | (size < 0) | np.isinf(size)
    if invalid.any():
        raise ValueError(f"Invalid displacement_ccm values {sorted(set(text[invalid]))[:5]}")
    return np.where(size > 0, size, np.nan)


def _by_size(size: np.ndarray, bounds: tuple, values: list, unknown: float) -> np.ndarray:
    """The value of the engine class of every car (``bounds`` included), ``unknown`` where the size is NaN."""
    classes = [size <= bound for bound in bounds] + [size > bounds[-1]]
    return np.select(classes, values, default=unknown)


def _log_rate(name: str, fallback: int, total: int) -> None:
    share = fallback / total if total else 0.0
    log = LOG.warning if share > WARN_SHARE else LOG.info
    log("[driving_costs] %s primary=%d/%d (%.1f%%) fallback=%d/%d (%.1f%%)", name, total - fallback, total,
        100.0 * (1.0 - share) if total else 0.0, fallback, total, 100.0 * share)


def cost_per_km(cars: pd.DataFrame, table: dict[str, float], random_seed: int, *, parts: str = "energy_upkeep",
                energy_factor: float = 1.0, report: dict | None = None) -> pd.Series:
    """The cost of a kilometre of every car in EUR, NaN for a car without a drive type (routing car).

    ``cars`` is a vehicles table; read are ``vehicle_id``, ``powertrain``, ``displacement_ccm``, ``fuel_detail``,
    ``holder_type`` and ``main_charging_location``, and a missing column counts as unknown. ``table`` comes from
    :func:`read_table`. ``parts`` is one of ``COST_PARTS``. ``energy_factor`` multiplies all energy prices and
    nothing else. Whether the employer pays the energy of a company car is drawn per car from ``random_seed`` and
    ``vehicle_id``, so it does not depend on the order of the rows; a priced company car needs a ``vehicle_id``.
    A ``report`` dictionary receives the counts of the priced cars and of every fallback.
    """
    if parts not in COST_PARTS:
        raise ValueError(f"Unknown cost parts {parts!r}, expected one of {COST_PARTS}")
    if not (np.isfinite(energy_factor) and energy_factor > 0):
        raise ValueError(f"energy_factor must be a finite number above 0, got {energy_factor!r}")
    table = _checked(table)
    drive = _text(cars, "powertrain")
    unknown_drives = sorted(set(drive) - set(POWERTRAIN_LABELS) - {""})
    if unknown_drives:
        raise ValueError(f"Unknown powertrain values {unknown_drives}, expected one of {POWERTRAIN_LABELS}")
    priced = drive != ""
    holder = _text(cars, "holder_type")
    company = priced & (holder == "company")

    other_drive = np.isin(drive, ("hydrogen", "other"))
    hybrid = drive == "hybrid"
    fuel = np.array([value.lower() for value in _text(cars, "fuel_detail")], dtype=object)
    hybrid_diesel = hybrid & np.array([value.startswith("diesel") for value in fuel], dtype=bool)
    hybrid_petrol = hybrid & np.array([value.startswith("benzin") for value in fuel], dtype=bool)
    diesel = (drive == "diesel") | hybrid_diesel
    gas, bev, phev = drive == "gas", drive == "bev", drive == "phev"
    size = np.where(other_drive, np.nan, _engine_size_ccm(cars))

    location = _text(cars, "main_charging_location")
    plug = bev | phev
    at_home = plug & (location == "home_station")
    public = plug & np.isin(location, NON_HOME)
    assumed = plug & np.isin(location, ("unknown", ""))
    # The parking stage writes "not_applicable" only for cars without a plug, and "away" is not a value of the column.
    invalid = plug & ~(at_home | public | assumed)
    if invalid.any():
        raise ValueError(f"Invalid main_charging_location of a plug-in or battery-electric car: "
                         f"{sorted(set(location[invalid]))}")
    home_share = np.select([at_home, public], [1.0, 0.0], default=table["unknown_charging_place_home_share"])
    electricity = (home_share * table["price_electricity_home_eur_per_kwh"]
                   + (1.0 - home_share) * table["price_electricity_public_eur_per_kwh"])

    def litres(name: str) -> np.ndarray:
        mean = table[f"consumption_{name}_panel_mean_l_per_100km"]
        by_class = [table[f"consumption_{name}_panel_{s}_l_per_100km"] for s in _CONSUMPTION_CLASSES]
        return table[f"consumption_{name}_stock_mean_l_per_100km"] * _by_size(
            size, CONSUMPTION_BOUNDS, by_class, mean) / mean

    def of_range(key: str, unit: str) -> np.ndarray:
        low, high = (np.where(company, table[f"phev_company_{key}_{end}_{unit}"],
                              table[f"phev_private_{key}_{end}_{unit}"]) for end in ("low", "high"))
        return low + table["phev_range_position"] * (high - low)

    petrol_price = (table["petrol_e10_share"] * table["price_petrol_e10_eur_per_l"]
                    + (1.0 - table["petrol_e10_share"]) * table["price_petrol_e5_eur_per_l"])
    litres_petrol = litres("petrol")
    bev_kwh = table["consumption_bev_kwh_per_100km"]
    energy_per_100km = np.select(
        [diesel, gas, bev, phev],
        [litres("diesel") * table["price_diesel_eur_per_l"],
         litres_petrol * table["lpg_litres_per_petrol_litre"] * table["price_lpg_eur_per_l"],
         bev_kwh * electricity,
         of_range("fuel", "l_per_100km") * petrol_price + of_range("electric_share", "percent") / 100.0
         * table["phev_electric_km_consumption_ratio_to_bev"] * bev_kwh * electricity],
        default=litres_petrol * petrol_price)

    def upkeep_rate(name: str, bounds: tuple, classes: tuple) -> np.ndarray:
        return _by_size(size, bounds, [table[f"upkeep_rate_{name}_{s}_eur_per_100km"] for s in classes],
                        table[f"upkeep_rate_{name}_mean_eur_per_100km"])

    rate = np.select(
        [diesel, gas, bev, phev],
        [upkeep_rate("diesel", DIESEL_UPKEEP_BOUNDS, _DIESEL_UPKEEP_CLASSES),
         table["upkeep_rate_gas_eur_per_100km"], table["upkeep_rate_bev_eur_per_100km"],
         table["upkeep_rate_phev_eur_per_100km"]],
        default=upkeep_rate("petrol", PETROL_UPKEEP_BOUNDS, _PETROL_UPKEEP_CLASSES))
    ratio = np.where(other_drive, table["other_drive_cost_ratio_to_petrol"], 1.0)
    energy = energy_per_100km / 100.0 * energy_factor * ratio
    upkeep = table["upkeep_mean_eur_per_km"] * rate / table["upkeep_rate_all_eur_per_100km"] * ratio

    free = np.zeros(len(cars), dtype=bool)
    if company.any():
        vehicle_ids = _text(cars, "vehicle_id")
        if (vehicle_ids[company] == "").any():
            raise ValueError("A company car needs a vehicle_id for the draw of free energy")
        share = table["company_free_energy_users"] / table["company_private_use_users"]
        free[company] = [uniform(random_seed, "company_free_energy", vehicle_id) < share
                         for vehicle_id in vehicle_ids[company]]

    cost = np.where(free, 0.0, energy)
    own_expense = np.zeros(len(cars))
    if parts != "energy":
        own_expense += upkeep
    if parts == "energy_upkeep_depreciation":
        own_expense += table["depreciation_eur_per_km"]
    cost = cost + np.where(company, 0.0, own_expense)
    cost[~priced] = np.nan

    sized = np.isin(drive, ("petrol", "diesel", "gas", "hybrid"))
    counts = {
        "cars": len(cars),
        "priced": int(priced.sum()),
        "routing_cars_without_cost": int((~priced).sum()),
        "engine_size_known": int((sized & ~np.isnan(size)).sum()),
        "engine_size_mean_of_drive_type": int((sized & np.isnan(size)).sum()),
        "charging_place_known": int((at_home | public).sum()),
        "charging_place_assumed_home": int(assumed.sum()),
        "hybrid_fuel_known": int((hybrid_diesel | hybrid_petrol).sum()),
        "hybrid_fuel_assumed_petrol": int((hybrid & ~hybrid_diesel & ~hybrid_petrol).sum()),
        "drive_type_priced_as_petrol": int(other_drive.sum()),
        "holder_known": int((priced & np.isin(holder, HOLDERS)).sum()),
        "holder_assumed_private": int((priced & ~np.isin(holder, HOLDERS)).sum()),
        "company_cars": int(company.sum()),
        "company_cars_with_free_energy": int(free.sum()),
    }
    if report is not None:
        report.update(counts)
    LOG.info("[driving_costs] %d of %d cars priced; %d routing cars have no drive type and no cost", counts["priced"],
             counts["cars"], counts["routing_cars_without_cost"])
    _log_rate("engine size (fallback: mean of the drive type)", counts["engine_size_mean_of_drive_type"],
              int(sized.sum()))
    _log_rate("charging place (fallback: home)", counts["charging_place_assumed_home"], int(plug.sum()))
    _log_rate("fuel of a hybrid (fallback: petrol)", counts["hybrid_fuel_assumed_petrol"], int(hybrid.sum()))
    _log_rate("own drive type (fallback: priced as petrol)", counts["drive_type_priced_as_petrol"], counts["priced"])
    _log_rate("holder (fallback: private)", counts["holder_assumed_private"], counts["priced"])
    LOG.info("[driving_costs] company cars with free energy %d/%d; parts=%s energy_factor=%g seed=%s",
             counts["company_cars_with_free_energy"], counts["company_cars"], parts, energy_factor, random_seed)
    return pd.Series(cost, index=cars.index, name="driving_cost_eur_per_km", dtype=float)
