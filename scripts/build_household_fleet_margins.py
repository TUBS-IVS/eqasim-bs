"""Derive the drive type and Euro class margins of household cars per district (#869).

The registered tables ``kba_kreis_fuel.csv`` and ``kba_kreis_euro.csv`` count the cars of all
holders, company fleets included. This builder turns them into the same two tables for household
cars: the cars registered to private persons plus the company cars that households use.

Inputs, all committed under ``<data>/kba/derived/`` (reporting date 1 January 2025; no raw file is
read):

- ``kba_kreis_fuel.csv``, ``kba_kreis_euro.csv``: registered cars per district. Three cities have a
  second row with an eight-digit code inside their region (Hannover city lies inside ``03241``).
- ``kba_kreis_holder.csv``, ``kba_state_holder_fuel.csv``, ``kba_state_fuel_euro.csv``: private cars
  per district, drive types per state and holder, Euro classes per state and fuel (KBA FZ 27).
- ``srv2023_holder.json``, ``mid2023_holder.csv``: company share of household cars per drive type.

Outputs: ``kba_kreis_fuel_household.csv`` and ``kba_kreis_euro_household.csv``, with the columns and
keys of their registered counterpart plus ``source``, and ``kba_kreis_fuel_private.csv`` and
``kba_kreis_euro_private.csv`` (#910): the private cars among them in the same columns, the Euro table with
the same class mix per fuel group. A district without own private figures has its registered cars in the
private drive type table too (``source = registered``). In the Euro table ``diesel`` is the diesel
group and ``all`` is diesel plus petrol group (petrol, gas, other). Battery-electric cars and
hybrids are in neither, so ``all - diesel`` is the petrol group without them.

Assumptions (none of them validated):

- ASSUMPTION: the pooled company shares of the surveys hold in every district.
- ASSUMPTION: private and company cars of a district have the same Euro mix per fuel group.
- ASSUMPTION: the cars of Braunschweig and Wolfsburg have the pooled Euro mix of the other six
  districts of the region, because their own registrations describe company fleets.
- ASSUMPTION: the private cars of Wolfsburg, without the published battery-electric and plug-in
  cars, have the pooled drive type mix of the same six districts. As an estimate it can exceed the
  registered cars of a rare drive type; such cells stay in the table and are logged as a warning, up
  to ``MAX_POOLED_EXCESS_SHARE``.
- ASSUMPTION: the thresholds ``USABLE_TOTAL_TOLERANCE``, ``MIN_ELECTRIC_COVERAGE``,
  ``MAX_POOLED_EXCESS_SHARE`` and ``MAX_REGISTERED_DISTRICT_SHARE``.
- ASSUMPTION: within a state, the hybrids of every district have the state's Euro mix, and Euro 6e
  has the state's ratio to Euro 6d.

Usage::

    python scripts/build_household_fleet_margins.py
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba.fleet_tables import (EURO6_SUBSTAGE_LABELS, PRIVATE_EURO_TABLE,  # noqa: E402
                                                PRIVATE_FUEL_TABLE, SOURCE_REGISTERED, ZGB_KREISE_AGS5)

DATA_DEFAULT = REPO / "eqasim-data" / "data" / "braunschweig"
DERIVED_SUBDIR = Path("kba") / "derived"
FUEL_OUTPUT = "kba_kreis_fuel_household.csv"
EURO_OUTPUT = "kba_kreis_euro_household.csv"

LOG = logging.getLogger("build_household_fleet_margins")

DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
ELECTRIC = ["bev", "phev"]
HOLDERS = ["private", "commercial"]
#: Fuel rows of ``kba_state_fuel_euro.csv`` per state.
STATE_FUELS = ["petrol", "diesel", "gas", "bev", "hybrid_total", "phev", "other"]

#: Drive types per fuel group of the Euro table; the district table splits off diesel only.
FUEL_GROUPS = {"petrol": ["petrol", "gas", "other"], "diesel": ["diesel"]}
EURO_1_TO_5 = ["euro1", "euro2", "euro3", "euro4", "euro5"]
EURO6_STAGES = list(EURO6_SUBSTAGE_LABELS)
#: The disjoint classes of a car with a Euro class (Euro 6 by stage).
CLASSES = EURO_1_TO_5 + EURO6_STAGES
#: Classes that add up to ``total`` in the output (Euro 6 as one class, ``other`` = no Euro class).
HEADLINE_CLASSES = [*EURO_1_TO_5, "euro6", "other"]

WOLFSBURG = "03103"
#: Braunschweig and Wolfsburg, whose registrations are dominated by company fleets.
COMPANY_FLEET_CITIES = ("03101", WOLFSBURG)
SIX_DISTRICTS = [code for code in ZGB_KREISE_AGS5 if code not in COMPANY_FLEET_CITIES]
#: Districts with an SrV 2023 survey; every other district uses the national MiD 2023 shares.
SRV_DISTRICTS = [code for code in ZGB_KREISE_AGS5 if code != WOLFSBURG]

#: ASSUMPTION: a private total is usable if private plus commercial cars differ from the registered
#: total by at most this share. A larger gap means hidden municipalities or another territory.
USABLE_TOTAL_TOLERANCE = 0.02
#: ASSUMPTION: the published private electric share is used if the municipalities that publish it
#: hold at least this share of the district's private cars.
MIN_ELECTRIC_COVERAGE = 0.9
#: ASSUMPTION: the pooled drive types of Wolfsburg may exceed its registered cars by at most this
#: share of its private cars, summed over the drive types. A larger excess means a broken pool.
MAX_POOLED_EXCESS_SHARE = 0.01
#: ASSUMPTION: at most this share of all districts may keep their registered cars. A few cities and
#: districts have no comparable private total; more of them means that district codes do not match.
MAX_REGISTERED_DISTRICT_SHARE = 0.05

IPF_TOLERANCE = 1e-9
IPF_MAX_ITERATIONS = 10_000

SOURCE_PUBLISHED = "published_electric"
SOURCE_IPF = "ipf"
SOURCE_WOLFSBURG = "postcode_and_pooled_split"
SOURCE_OWN = "own_district"
SOURCE_POOLED = "pooled_six_districts"

#: Why a district keeps its registered cars.
NO_HOLDER_ROW = "no row in kba_kreis_holder.csv"
UNUSABLE_TOTAL = (f"private plus commercial cars more than {USABLE_TOTAL_TOLERANCE:.0%} off the "
                  f"registered total")


# --------------------------------------------------------------------------- #
# Input
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Inputs:
    """The committed input tables, as read by :func:`read_inputs`."""

    kreis_fuel: pd.DataFrame
    kreis_euro: pd.DataFrame
    kreis_holder: pd.DataFrame
    state_holder_fuel: pd.DataFrame
    state_fuel_euro: pd.DataFrame
    srv_holder: dict
    mid_holder: pd.DataFrame


def _read_counts(folder: Path, name: str, key: list[str], counts: list[str]) -> pd.DataFrame:
    """Read a derived table and require unique keys and finite, non-negative counts."""
    frame = pd.read_csv(folder / name, comment="#", dtype={"kreis_ags5": str, "state_ags2": str})
    missing = {*key, *counts} - set(frame.columns)
    if missing:
        raise ValueError(f"{name}: missing columns {sorted(missing)}.")
    if frame.empty or frame[key].isna().any(axis=None) or frame.duplicated(key).any():
        raise ValueError(f"{name}: empty table, or missing or duplicate keys {key}.")
    values = frame[counts].to_numpy(dtype=float)
    invalid = np.argwhere(~(np.isfinite(values) & (values >= 0)))
    if len(invalid):
        row, column = invalid[0]
        raise ValueError(f"{name}: {len(invalid)} missing or negative counts, the first is "
                         f"{counts[column]} of {frame[key].iloc[row].tolist()}.")
    return frame


def _require_keys(frame: pd.DataFrame, name: str, key: list[str], expected: set[tuple[str, str]]) -> None:
    """Raise if a row is missing, naming the file and the missing keys."""
    missing = sorted(expected - set(frame[key].itertuples(index=False, name=None)))
    if missing:
        raise ValueError(f"{name}: {len(missing)} missing rows {key}: {missing}.")


def read_inputs(data_path: Path) -> Inputs:
    """Read and check the seven committed inputs below ``data_path``."""
    folder = Path(data_path) / DERIVED_SUBDIR
    inputs = Inputs(
        kreis_fuel=_read_counts(folder, "kba_kreis_fuel.csv", ["kreis_ags5"], [*DRIVE_TYPES, "total"]),
        kreis_euro=_read_counts(folder, "kba_kreis_euro.csv", ["kreis_ags5", "teil"],
                                [*CLASSES, "euro6", "total"]),
        kreis_holder=_read_counts(
            folder, "kba_kreis_holder.csv", ["kreis_ags5"],
            ["private_total", "commercial_total", "private_bev", "private_bev_base", "private_phev",
             "private_phev_base"]),
        state_holder_fuel=_read_counts(folder, "kba_state_holder_fuel.csv", ["state_ags2", "holder"],
                                       DRIVE_TYPES),
        state_fuel_euro=_read_counts(folder, "kba_state_fuel_euro.csv", ["state_ags2", "fuel"],
                                     [*EURO_1_TO_5, "euro6", "euro6dtemp", "euro6d", "euro6e", "total"]),
        srv_holder=json.loads((folder / "srv2023_holder.json").read_text(encoding="utf-8")),
        mid_holder=pd.read_csv(folder / "mid2023_holder.csv", comment="#"),
    )
    districts = set(inputs.kreis_fuel["kreis_ags5"])
    expected = {(code, teil) for code in districts for teil in ("all", "diesel")}
    if set(zip(inputs.kreis_euro["kreis_ags5"], inputs.kreis_euro["teil"])) != expected:
        raise ValueError("kba_kreis_euro.csv: not exactly one row 'all' and 'diesel' for each "
                         "district of kba_kreis_fuel.csv.")
    states = {code[:2] for code in districts}
    _require_keys(inputs.state_holder_fuel, "kba_state_holder_fuel.csv", ["state_ags2", "holder"],
                  {(state, holder) for state in states for holder in HOLDERS})
    _require_keys(inputs.state_fuel_euro, "kba_state_fuel_euro.csv", ["state_ags2", "fuel"],
                  {(state, fuel) for state in states for fuel in STATE_FUELS})
    if not np.allclose(inputs.kreis_fuel[DRIVE_TYPES].sum(axis=1), inputs.kreis_fuel["total"]):
        raise ValueError("kba_kreis_fuel.csv: the drive types do not add up to 'total'.")
    if not np.allclose(inputs.kreis_euro[EURO6_STAGES].sum(axis=1), inputs.kreis_euro["euro6"]):
        raise ValueError("kba_kreis_euro.csv: the three Euro 6 stages do not add up to 'euro6'.")
    return inputs


# --------------------------------------------------------------------------- #
# Drive type
# --------------------------------------------------------------------------- #
def split_by_holder(registered: np.ndarray, private_total: float, seed: np.ndarray,
                    fixed: Mapping[int, float]) -> np.ndarray:
    """Private cars per drive type of one district, by iterative proportional fitting (IPF).

    ``seed`` (one row per drive type; columns private, commercial) is fitted to the registered cars
    per drive type and to ``private_total`` against all other cars. ``fixed`` maps the position of
    a drive type to its known private cars; such a cell is returned as given, and the others share
    the remaining private cars. A drive type without registered cars stays 0.

    Raises ``ValueError`` if the margins cannot hold together or the fit does not reach
    ``IPF_TOLERANCE`` (relative) in both.
    """
    registered = np.asarray(registered, dtype=float)
    private = np.zeros(len(registered))
    free = registered > 0
    for position, count in fixed.items():
        if not 0 <= count <= registered[position]:
            raise ValueError(f"{count} private cars of drive type {position}, but "
                             f"{registered[position]} registered cars")
        private[position] = count
        free[position] = False
    row_targets = registered[free]
    private_rest = private_total - private.sum()
    column_targets = np.array([private_rest, row_targets.sum() - private_rest])
    if (column_targets < 0).any():
        raise ValueError(f"{private_rest} private cars left for drive types with "
                         f"{row_targets.sum()} registered cars")

    cells = np.asarray(seed, dtype=float)[free]
    for _ in range(IPF_MAX_ITERATIONS):
        row_sums = cells.sum(axis=1)
        if not (row_sums > 0).all():
            raise ValueError("the seed has no cars for a drive type that has registered cars")
        cells = cells * (row_targets / row_sums)[:, None]
        # The rows hold exactly here, so only the holder totals are left to check.
        column_sums = cells.sum(axis=0)
        if (np.abs(column_sums - column_targets) <= IPF_TOLERANCE * column_targets).all():
            private[free] = cells[:, 0]
            return private
        if not (column_sums > 0).all():
            raise ValueError("the seed has no cars for a holder group that has registered cars")
        cells = cells * (column_targets / column_sums)
    raise ValueError(f"the split by holder did not converge in {IPF_MAX_ITERATIONS} iterations")


def company_shares(srv_holder: dict, mid_holder: pd.DataFrame) -> dict[str, pd.Series]:
    """Share of company cars among household cars per drive type, by survey.

    ``srv``: level ``pooled`` of SrV 2023, for the seven surveyed districts. ``mid``: ``1 - private``
    at level ``powertrain`` of MiD 2023, for all others, so MiD's few cars of another holder count
    as company cars. A drive type missing in one survey takes the value of the other.
    """
    pooled = pd.DataFrame([row for row in srv_holder["targets"] if row["level"] == "pooled"])
    national = mid_holder[mid_holder["level"] == "powertrain"]
    published = {"srv": pooled.set_index("powertrain")["company"],
                 "mid": 1 - national.set_index("powertrain")["private"]}
    for survey, shares in published.items():
        if shares.index.has_duplicates or not set(shares.index) <= set(DRIVE_TYPES):
            raise ValueError(f"{survey}: duplicate or unknown drive types {list(shares.index)}.")
    result = {}
    for survey, other_survey in (("srv", "mid"), ("mid", "srv")):
        shares = published[survey].reindex(DRIVE_TYPES)
        borrowed = list(shares.index[shares.isna()])
        shares = shares.fillna(published[other_survey])
        if not shares.between(0, 1, inclusive="left").all():
            raise ValueError(f"{survey}: company shares outside [0, 1): {shares.to_dict()}.")
        LOG.info("[company share] %s: %d of %d drive types from the survey itself, %s from %s",
                 survey, len(DRIVE_TYPES) - len(borrowed), len(DRIVE_TYPES), borrowed or "none", other_survey)
        result[survey] = shares.astype(float)
    return result


def _published_private_electric(holder: pd.Series) -> pd.Series | None:
    """Private battery-electric and plug-in cars, or None below ``MIN_ELECTRIC_COVERAGE``.

    The published counts miss the municipalities where KBA hides them; their share among the
    private cars of the publishing municipalities is applied to all private cars.
    """
    bases = holder[[f"private_{drive}_base" for drive in ELECTRIC]].to_numpy(dtype=float)
    if (bases < MIN_ELECTRIC_COVERAGE * holder["private_total"]).any():
        return None
    counts = holder[[f"private_{drive}" for drive in ELECTRIC]].to_numpy(dtype=float)
    return pd.Series(counts / bases * holder["private_total"], index=ELECTRIC)


def _cells_above_registered(private: pd.DataFrame, registered: pd.DataFrame) -> tuple[list[str], float]:
    """The cells with more private than registered cars as text, and the sum of their excess.

    A drive type that is missing (NaN) in ``private`` is not compared.
    """
    excess = private - registered.loc[private.index]
    # The margin only absorbs the rounding error of the fit; the register counts whole cars.
    excess = excess.where(excess > 1e-3).stack().dropna()
    cells = [f"{district} {drive}: {private.loc[district, drive]:.1f} private, "
             f"{registered.loc[district, drive]:.0f} registered" for district, drive in excess.index]
    return cells, float(excess.sum())


def _pooled_wolfsburg_cars(private: pd.DataFrame, registered: pd.DataFrame, private_total: float) -> pd.Series:
    """Wolfsburg's private cars without the electric ones, in the pooled mix of the six districts.

    ``private`` holds the private cars of the six districts and Wolfsburg's published electric cars.
    The mix is an estimate, so a drive type may exceed its registered cars: that is logged as a
    warning, and raises above ``MAX_POOLED_EXCESS_SHARE`` of the private cars.
    """
    others = [drive for drive in DRIVE_TYPES if drive not in ELECTRIC]
    pooled = private.loc[SIX_DISTRICTS, others].sum()
    cars = (private_total - private.loc[WOLFSBURG, ELECTRIC].sum()) * pooled / pooled.sum()
    cells, excess = _cells_above_registered(cars.to_frame(WOLFSBURG).T, registered)
    if cells:
        text = (f"District {WOLFSBURG}: the pooled split gives more private than registered cars: {cells}; "
                f"excess {excess:.1f} cars, {excess / private_total:.2%} of the private cars")
        if excess > MAX_POOLED_EXCESS_SHARE * private_total:
            raise ValueError(f"{text}, above the limit of {MAX_POOLED_EXCESS_SHARE:.0%}.")
        LOG.warning("[drive type] %s. They stay, because the pooled split is an estimate.", text)
    return cars


def _check_registered_fallback(reasons: Mapping[str, str], districts: pd.Index) -> None:
    """Log the districts that keep their registered cars by reason, and raise if they are too many.

    ``reasons`` maps each of them to its reason. No district of the region may be among them or
    missing in ``districts``, and at most ``MAX_REGISTERED_DISTRICT_SHARE`` of all districts.
    """
    district_count = len(districts)
    for reason in sorted(set(reasons.values())):
        affected = [district for district, given in reasons.items() if given == reason]
        LOG.warning("[drive type] fallback in %d of %d districts (%.1f%%), the mix of all registered "
                    "cars stays: %s: %s", len(affected), district_count,
                    100 * len(affected) / district_count, reason, affected)
    region = {district: reasons.get(district, "no row in kba_kreis_fuel.csv") for district in ZGB_KREISE_AGS5
              if district in reasons or district not in districts}
    if region:
        raise ValueError(f"No usable private cars for district(s) of the region: {region}.")
    if len(reasons) > MAX_REGISTERED_DISTRICT_SHARE * district_count:
        raise ValueError(f"{len(reasons)} of {district_count} districts have no usable private total, above "
                         f"the limit of {MAX_REGISTERED_DISTRICT_SHARE:.0%}. Check the district codes of "
                         f"kba_kreis_fuel.csv and kba_kreis_holder.csv.")


def _private_cars(registered: pd.DataFrame, holder: pd.DataFrame,
                  state_holder_fuel: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    """Private cars per drive type and the source per district.

    A district without a usable private total has no row in the first result; see
    :func:`_check_registered_fallback`.
    """
    seeds = state_holder_fuel.set_index(["state_ags2", "holder"])[DRIVE_TYPES]
    private: dict[str, pd.Series] = {}
    source: dict[str, str] = {}
    reasons: dict[str, str] = {}
    for district, cars in registered.iterrows():
        source[district] = SOURCE_REGISTERED
        if district not in holder.index:
            reasons[district] = NO_HOLDER_ROW
            continue
        row = holder.loc[district]
        registered_total = cars.sum()
        # The commercial cars miss hidden municipalities, so they serve this check only.
        gap = abs(row["private_total"] + row["commercial_total"] - registered_total)
        if gap > USABLE_TOTAL_TOLERANCE * registered_total:
            reasons[district] = UNUSABLE_TOTAL
            continue
        if row["private_total"] > registered_total:
            raise ValueError(f"District {district}: {row['private_total']} private, but only "
                             f"{registered_total} registered cars.")
        electric = _published_private_electric(row)
        if district == WOLFSBURG:
            if electric is None:
                raise ValueError(f"District {WOLFSBURG}: the published private electric cars do not "
                                 f"cover {MIN_ELECTRIC_COVERAGE:.0%} of the private cars.")
            private[district] = electric  # The other drive types follow from the six districts below.
            source[district] = SOURCE_WOLFSBURG
            continue
        fixed = {} if electric is None else {
            DRIVE_TYPES.index(drive): count for drive, count in electric.items()}
        try:
            split = split_by_holder(cars.to_numpy(), row["private_total"],
                                    seeds.loc[district[:2]].loc[HOLDERS].to_numpy().T, fixed)
        except ValueError as error:
            raise ValueError(f"District {district}: {error}.") from error
        private[district] = pd.Series(split, index=DRIVE_TYPES)
        source[district] = SOURCE_IPF if electric is None else SOURCE_PUBLISHED

    _check_registered_fallback(reasons, registered.index)

    # Wolfsburg has only its published electric cars here (the rest is NaN), so this check covers
    # exactly the cells that come from register figures.
    result = pd.DataFrame(private).T.reindex(columns=DRIVE_TYPES)
    cells, _ = _cells_above_registered(result, registered)
    if cells:
        raise ValueError(f"More private than registered cars: {cells}.")
    if WOLFSBURG in result.index:
        pooled = _pooled_wolfsburg_cars(result, registered, holder.loc[WOLFSBURG, "private_total"])
        result.loc[WOLFSBURG, pooled.index] = pooled
    return result, pd.Series(source, name="source")


def private_fuel(kreis_fuel: pd.DataFrame, kreis_holder: pd.DataFrame,
                 state_holder_fuel: pd.DataFrame) -> pd.DataFrame:
    """Private cars per district and drive type, in the schema of the household table.

    A district without a usable private total keeps its registered row (``source = registered``);
    these districts are logged by reason. Raises if one of them belongs to the region or if they are
    more than ``MAX_REGISTERED_DISTRICT_SHARE``.
    """
    registered = kreis_fuel.set_index("kreis_ags5")[DRIVE_TYPES]
    private, source = _private_cars(registered, kreis_holder.set_index("kreis_ags5"), state_holder_fuel)
    cars = registered.copy()
    cars.loc[private.index] = private
    return _drive_type_table(kreis_fuel, cars, source)


def household_fuel(kreis_fuel: pd.DataFrame, kreis_holder: pd.DataFrame,
                   state_holder_fuel: pd.DataFrame, shares: Mapping[str, pd.Series]) -> pd.DataFrame:
    """Household cars per district and drive type, in the schema of ``kba_kreis_fuel.csv``.

    Household cars are the private cars (:func:`private_fuel`) divided by ``1 - company share`` of
    their drive type (``shares`` from :func:`company_shares`). A district without a usable private
    total keeps its registered row (``source = registered``).
    """
    return _household_from_private(kreis_fuel, private_fuel(kreis_fuel, kreis_holder, state_holder_fuel), shares)


def _household_from_private(kreis_fuel: pd.DataFrame, private: pd.DataFrame,
                            shares: Mapping[str, pd.Series]) -> pd.DataFrame:
    """:func:`household_fuel` from the table of :func:`private_fuel`, which logs its fallbacks once."""
    source = private.set_index("kreis_ags5")["source"]
    household = private.set_index("kreis_ags5")[DRIVE_TYPES].copy()
    own = source.index[source != SOURCE_REGISTERED]
    in_srv = own.isin(SRV_DISTRICTS)
    private_share = np.where(in_srv[:, None], 1 - shares["srv"][DRIVE_TYPES], 1 - shares["mid"][DRIVE_TYPES])
    household.loc[own] = household.loc[own] / private_share

    counts = source.value_counts()
    LOG.info("[drive type] own private figures in %d of %d districts (%.1f%%): %s; company share "
             "from SrV in %d, from MiD in %d", len(own), len(source),
             100 * len(own) / len(source), counts.to_dict(), in_srv.sum(), (~in_srv).sum())
    return _drive_type_table(kreis_fuel, household, source)


def _drive_type_table(kreis_fuel: pd.DataFrame, cars: pd.DataFrame, source: pd.Series) -> pd.DataFrame:
    """``cars`` (per district and drive type) with the keys of ``kreis_fuel``, totals, shares and ``source``."""
    table = kreis_fuel[["kreis_ags5", "kreis_name", "stichtag"]].copy()
    table[DRIVE_TYPES] = cars.loc[table["kreis_ags5"]].to_numpy()
    table = _with_total_and_shares(table, DRIVE_TYPES)
    table["source"] = source.loc[table["kreis_ags5"]].to_numpy()
    return table


# --------------------------------------------------------------------------- #
# Euro class
# --------------------------------------------------------------------------- #
def _floored(counts: pd.DataFrame | pd.Series, label: str) -> pd.DataFrame | pd.Series:
    """Set negative counts to 0 and log how many cells and cars that adds."""
    values = counts.to_numpy()
    negative = values < 0
    log = LOG.warning if negative.any() else LOG.info
    log("[Euro class] %s: %d of %d cells floored at 0, %.3f of %.0f cars", label, negative.sum(),
        negative.size, np.abs(values[negative]).sum(), values[~negative].sum())
    return counts.clip(lower=0)


def corrected_euro(kreis_fuel: pd.DataFrame, kreis_euro: pd.DataFrame,
                   state_fuel_euro: pd.DataFrame) -> pd.DataFrame:
    """Registered cars per district, fuel group and Euro class, without two booking errors.

    1. The district table has no Euro class by fuel except for diesel. Hybrids leave the petrol
       group with the Euro mix of the state's hybrids; electric cars have no Euro class in the
       source, so they drop out because ``other`` is counted per fuel group: the registered cars
       of the group minus its cars with a class.
    2. The district table does not name Euro 6e, so its ``euro6ab`` contains it. It moves to
       ``euro6d`` with the state's ratio of 6e to 6d in the fuel group.

    Returns counts with the index ``(kreis_ags5, group)``, ``group`` being ``petrol`` (petrol, gas,
    other) or ``diesel``, and the disjoint classes ``CLASSES`` plus ``other`` as columns.
    """
    registered = kreis_fuel.set_index("kreis_ags5")[DRIVE_TYPES]
    by_part = kreis_euro.set_index(["teil", "kreis_ags5"])[CLASSES]
    all_fuels = by_part.loc["all"].loc[registered.index]
    diesel = by_part.loc["diesel"].loc[registered.index]
    states = registered.index.str[:2]

    state = state_fuel_euro.set_index(["fuel", "state_ags2"])
    state_hybrids = state.loc["hybrid_total"]
    hybrid_mix = state_hybrids[EURO_1_TO_5 + ["euro6dtemp", "euro6d"]].copy()
    # Like the district table: Euro 6 without 6d-temp and 6d, which leaves 6e inside.
    hybrid_mix["euro6ab"] = state_hybrids["euro6"] - state_hybrids["euro6dtemp"] - state_hybrids["euro6d"]
    hybrid_mix = hybrid_mix[CLASSES].div(state_hybrids["total"], axis=0)
    hybrids = (registered["phev"] + registered["hybrid"]).to_numpy()
    petrol = all_fuels - diesel - hybrid_mix.loc[states].to_numpy() * hybrids[:, None]
    petrol = _floored(petrol, "petrol group without hybrids")

    groups = {}
    for group, classes in (("petrol", petrol), ("diesel", diesel)):
        fuels = FUEL_GROUPS[group]
        state_group = state.loc[fuels, ["euro6d", "euro6e"]].groupby(level="state_ags2").sum()
        ratio = (state_group["euro6e"] / state_group["euro6d"]).loc[states].to_numpy()
        wanted = classes["euro6d"] * ratio
        moved = np.minimum(wanted, classes["euro6ab"])
        LOG.info("[Euro class] %s group: %.0f Euro 6e cars moved to Euro 6d, capped in %d of %d "
                 "districts", group, moved.sum(), (moved < wanted).sum(), len(moved))
        classes = classes.assign(euro6ab=classes["euro6ab"] - moved, euro6d=classes["euro6d"] + moved)
        without_class = registered[fuels].sum(axis=1) - classes.sum(axis=1)
        groups[group] = classes.assign(other=_floored(without_class, f"{group} group without a class"))
    corrected = pd.concat(groups, names=["group", "kreis_ags5"]).swaplevel().sort_index()
    if not np.isfinite(corrected.to_numpy()).all():
        raise ValueError("Euro classes: a state of kba_state_fuel_euro.csv has no hybrids or no Euro 6d cars.")
    return corrected


def household_euro(kreis_euro: pd.DataFrame, corrected: pd.DataFrame,
                   household: pd.DataFrame) -> pd.DataFrame:
    """Household cars per district and Euro class, in the schema of ``kba_kreis_euro.csv``.

    Each fuel group of ``corrected`` (:func:`corrected_euro`) is scaled to its household cars in
    ``household`` (:func:`household_fuel`; with :func:`private_fuel` instead the result counts the
    private cars, in the same class mix per fuel group). Braunschweig and Wolfsburg take the pooled classes of
    the other six districts. ``diesel`` is the diesel group, ``all`` diesel plus petrol group.
    ASSUMPTION: the same Euro mix per fuel group for both holders.
    """
    cars = household.set_index("kreis_ags5")
    scaled = {}
    for group, fuels in FUEL_GROUPS.items():
        classes = corrected.xs(group, level="group").loc[cars.index].copy()
        pooled = classes.loc[SIX_DISTRICTS].sum()
        for city in COMPANY_FLEET_CITIES:
            classes.loc[city] = pooled
        mix = classes.div(classes.sum(axis=1), axis=0)
        scaled[group] = mix.mul(cars[fuels].sum(axis=1), axis=0)
    parts = {"diesel": scaled["diesel"], "all": scaled["diesel"] + scaled["petrol"]}
    counts = pd.concat(parts, names=["teil", "kreis_ags5"])
    counts["euro6"] = counts[EURO6_STAGES].sum(axis=1)

    table = kreis_euro[["kreis_ags5", "kreis_name", "stichtag", "teil"]].copy()
    counts = counts.loc[pd.MultiIndex.from_frame(table[["teil", "kreis_ags5"]])]
    columns = [*HEADLINE_CLASSES, "euro6d", "euro6dtemp", "euro6ab"]
    table[columns] = counts[columns].to_numpy()
    table = _with_total_and_shares(table, HEADLINE_CLASSES)
    pooled_rows = table["kreis_ags5"].isin(COMPANY_FLEET_CITIES)
    table["source"] = np.where(pooled_rows, SOURCE_POOLED, SOURCE_OWN)
    LOG.info("[Euro class] own classes in %d of %d districts, pooled classes of %s in %s",
             len(cars) - len(COMPANY_FLEET_CITIES), len(cars), SIX_DISTRICTS, list(COMPANY_FLEET_CITIES))
    return table


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def _with_total_and_shares(table: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Append ``total`` and one ``<column>_share`` per column, like the registered tables."""
    table["total"] = table[columns].sum(axis=1)
    if not (table["total"] > 0).all():
        raise ValueError("A district has no cars in the table.")
    for column in columns:
        table[f"{column}_share"] = table[column] / table["total"]
    return table


def write_table(table: pd.DataFrame, registered: pd.DataFrame, path: Path) -> None:
    """Write ``table`` with the columns of ``registered`` plus ``source``.

    Counts get three decimals and shares ten; both are rounded here only.
    """
    table = table[[*registered.columns, "source"]].copy()
    for column in table.select_dtypes("number").columns:
        decimals = 10 if column.endswith("_share") else 3
        table[column] = table[column].map(f"{{:.{decimals}f}}".format)
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")
    LOG.info("wrote %s (%d rows; source: %s)", path, len(table), table["source"].value_counts().to_dict())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DATA_DEFAULT,
                        help="folder that holds kba/derived/ with the committed inputs")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="folder for the four tables (default: <data>/kba/derived, overwriting them)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    out_dir = args.data / DERIVED_SUBDIR if args.out_dir is None else args.out_dir

    inputs = read_inputs(args.data)
    private = private_fuel(inputs.kreis_fuel, inputs.kreis_holder, inputs.state_holder_fuel)
    fuel = _household_from_private(inputs.kreis_fuel, private, company_shares(inputs.srv_holder, inputs.mid_holder))
    corrected = corrected_euro(inputs.kreis_fuel, inputs.kreis_euro, inputs.state_fuel_euro)
    euro = household_euro(inputs.kreis_euro, corrected, fuel)
    write_table(fuel, inputs.kreis_fuel, out_dir / FUEL_OUTPUT)
    write_table(euro, inputs.kreis_euro, out_dir / EURO_OUTPUT)
    write_table(private, inputs.kreis_fuel, out_dir / PRIVATE_FUEL_TABLE)
    write_table(household_euro(inputs.kreis_euro, corrected, private), inputs.kreis_euro, out_dir / PRIVATE_EURO_TABLE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
