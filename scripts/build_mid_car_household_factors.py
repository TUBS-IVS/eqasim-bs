"""Estimate from MiD 2023 how kinds of cars go with the day, the house and the size of a household (#929).

The model draws the cars of a household by its place and economic status and then lets finished cars change places
(``braunschweig.synthesis.vehicles.car_matching``). This script writes the two tables this needs.

**Factors** (``FACTORS_FILE``). How much more often a class of cars (drive type, age, size) occurs with a class of places
(day of the car's person, kind of house, persons and cars of the household). The twelve tables are fitted together, so that no
trait counts twice: a log-linear model without higher interactions, in which every combination of car classes and every
combination of household classes has a level of its own in each stratum of economic status and area type. The factors are
relative to the first class of each attribute and each trait (``car_matching.CAR_CLASSES`` and ``TRAIT_CLASSES``): 2 for diesel
and ``work_more`` means twice the odds of diesel against petrol that a car has whose person makes no trip.

**Strength** of the day. The day of a person is an uncertain sign of the kilometres of the car, so its factors are too weak.
They get the exponent with which the exchange, tried on MiD itself, gives the kilometres by kind of car that MiD reports. The
trial starts from cars in a random order within each stratum; the real pairs would give the answer away. Outside of
``STRENGTH_LIMITS`` the script stops and writes nothing.

**Lifts** (``WORK_LIFTS_FILE``), for commuters from outside, whose household is not known: the share of a combination of car
classes among the cars driven to work over a distance, divided by its share among all cars. They come from the same model with one
trait, the distance of a car that is driven to work, because the counts of the 100 combinations are too small to be used. A
combination with fewer than ``MIN_HOUSEHOLDS`` households in the survey, or none, gets the lift that the factors of its drive type,
age and size give when it is spread over the strata like all cars. The first line of the file has the number of both. It also has
the share of each drive type among the cars driven to work per distance, counted and not modelled, to compare the commuters with,
and for the cars whose holder is known the share of diesel by holder and distance.

Which cars count: those of a normal weekday whose kilometres of the day are known. ``A_GEW`` is the weight. The person of a car
is the one who drove it most of its kilometres. A car without a recorded driver goes to a licensed adult without a car, the longest
day first. Without such a person it has the day ``none``.

The day of a person is the sum of the trips, without the summary records of regular business trips (``popsim.trips.rbw_leg_mask``):
the trips of the model leave them out, too (``exclude_rbw_legs``), and the kilometres of the car do not hold them, because MiD does
not ask for the car of such trips. With them the same class would mean a longer day here than in the model.

A cell needs ``MIN_HOUSEHOLDS`` households. A thin class of a distance shares one factor with the next shorter class of the same
kind; any other thin cell stops the script. The survey is restricted: the files hold aggregates only, with the counts of a cell
rounded to tens.
"""
from __future__ import annotations

import argparse
import itertools
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
from braunschweig.popsim.trips import rbw_leg_mask
from braunschweig.synthesis.vehicles import car_matching as cm
from scripts.build_mid_age_by_segment_status import SEG_KBA_MAP
from scripts.build_mid_antrieb_by_status import ANTRIEB_MAP, OEK_STATUS_MAP
from scripts.build_mid_holder import DEFAULT_MID, SEED, _json, _source, _validate

RELEASE = "MiD 2023 B1 v1.1"
CAR_FILE, TRIP_FILE, PERSON_FILE = "MiD2023_Autos.csv", "MiD2023_Wege.csv", "MiD2023_Personen.csv"
CAR_COLUMNS = ["H_ID", "A_ID", "A_GEW", "ST_WOTAG", "feiertag", "geskm", "A_BAUJ", "A_ANTRIEB", "seg_kba", "RegioStaR7",
               "oek_status", "haustyp", "H_GR", "H_ANZAUTO", "A_HALTER"]
TRIP_COLUMNS = ["HP_ID", "H_ID", "W_RBW", "W_ZWECK", "wegkm_imp", "W_WAUTO", "pkw_fmf"]
PERSON_COLUMNS = ["HP_ID", "H_ID", "P_FS_PKW", "HP_ALTER"]

#: ``geskm`` has codes from 9995 on for kilometres that are not known; the longest known day has 1691 km.
CAR_KM_BELOW = 2000
BUILD_YEARS = (1900, 2023)
#: ``W_WAUTO``: the car of the household (``A_ID``). ``pkw_fmf``: driver, or driver and passenger.
HOUSEHOLD_CARS, DRIVER = (1, 2, 3), (1, 3)
#: ``W_ZWECK``: reaching the own workplace.
WORKPLACE_PURPOSE = 1
#: A longer trip counts with this length in the day of a person.
TRIP_KM_AT_MOST = 200
#: ``P_FS_PKW``: has a licence. It is not known for persons somebody else answered for.
LICENSED, ADULT_FROM_AGE = 1, 18
#: Who the person of a car is, in the order in which they are looked for.
PERSON_KINDS = ["driver", "licensed_adult_without_a_car", "nobody"]
#: ``haustyp``, the kind of house of the block; 4 (other) and 95 (not known) are ``unknown``.
HOUSE_OF_CODE = {1: "one_two_family", 2: "multi_family", 3: "multi_family", 4: "unknown", 95: "unknown"}
#: ``RegioStaR7``: cities; towns and the surroundings of cities; villages and small towns of rural regions.
AREA_OF_CODE = {71: "city", 72: "city", 75: "city", 73: "town", 74: "town", 76: "town", 77: "rural"}
#: ``A_HALTER``. All other codes, most of them "not asked", count as not known.
HOLDER_OF_CODE = {1: "private", 2: "company"}

MIN_HOUSEHOLDS = 30
#: A trait of its own: the distance of a car that is driven to work, against all other cars.
WORK_TRAIT = {"work_day": ("other", *cm.WORK_DAYS_FROM_KM)}
#: Classes of a distance, ascending. Only these may share a factor.
LADDERS = {"day": [tuple(day for day in cm.DAYS if day.startswith(kind)) for kind in ("home_", "work_")],
           "work_day": [tuple(cm.WORK_DAYS_FROM_KM)]}

#: Largest relative gap between the tables of the survey and of the model. The factors of rare cells are about ten times as far
#: from their final values as the tables are.
MAX_GAP, MAX_STEPS = 0.0001, 2000

STRENGTHS = tuple(round(1.0 + 0.2 * step, 1) for step in range(11))
#: Fixed before the estimate. A strength outside says that the method or the selection is wrong.
STRENGTH_LIMITS = (1.6, 2.2)
POPULATIONS, POPULATION_SIZE = 5, 200_000
#: Ratios of the mean kilometres per car and day: car attribute, class, class it is compared with.
RATIOS = {"diesel_to_petrol": ("drive", "diesel", "petrol"), "bev_to_petrol": ("drive", "bev", "petrol"),
          "0_4_to_15_19_years": ("age", "0_4", "15_19"), "20_plus_to_15_19_years": ("age", "20_plus", "15_19")}

FACTOR_MEANING = "odds of the car class against the first class of its attribute, relative to the same odds in the first class " \
                 "of the trait; first classes: petrol, 0_4, small; none, one_two_family, 1, 1"
DAY_MEANING = "sum of the trips of the person, without the summary records of regular business trips (W_RBW = 1): neither the " \
              "trips of the model nor the kilometres of the car hold them"
COUNT_MEANING = "cars and households of the survey, rounded to tens; cells that share a factor have the counts of all together"
SHARING = f"a distance class under {MIN_HOUSEHOLDS} households has one factor together with the next shorter class, fitted to " \
          "the sum of both; what the single cells differ from it falls on the first class of the car attribute"
LIFT_MEANING = "share of the car class (drive x age x size) among the cars driven to work with this distance of the day, over " \
               "its share among all cars; from the fitted model, not from counts of the car classes"
THIN_CAR_CLASSES = f"a car class with no or under {MIN_HOUSEHOLDS} households has the lift of its drive, age and size factors, " \
                   "spread over the strata like all cars"
SHARE_MEANING = "share of the drive type among the cars driven to work with this distance of the day, weighted counts of the " \
                "survey and not of the model; for comparison only, no input of the model. A drive type that shares a factor " \
                "between distance classes (pooled.pools) has its share over these classes together in each of them, and petrol " \
                "takes what is left to 1, so in such a class the share of petrol is not exactly the counted one"
HOLDER_MEANING = "share of diesel among the cars driven to work with this distance of the day whose holder is known (A_HALTER 1 " \
                 "private, 2 company), weighted counts of the survey; households: those of the cell, rounded to tens; for " \
                 "comparison only, no input of the model. share_with_a_known_holder: weighted, of all cars driven to work. MiD " \
                 "asks the holder only of a part of the cars, and from 50 km on those have more diesels than all"
LOG = logging.getLogger("build_mid_car_household_factors")


# ------------------------------------------------------------------------------------------------ selection


def _with_person(cars: pd.DataFrame, trips: pd.DataFrame, persons: pd.DataFrame) -> pd.DataFrame:
    """The cars with ``person`` and its kind (``person_is``), ``day_km``, ``works`` and ``driven_to_work``.

    ``cars``: all cars of their households, because a person who drove any of them has a car.
    """
    trips = trips.assign(km=trips["wegkm_imp"].clip(upper=TRIP_KM_AT_MOST), work=trips["W_ZWECK"].eq(WORKPLACE_PURPOSE))
    day = trips.groupby("HP_ID").agg(km=("km", "sum"), work=("work", "any"))
    drives = trips[trips["W_WAUTO"].isin(HOUSEHOLD_CARS) & trips["pkw_fmf"].isin(DRIVER)].rename(columns={"W_WAUTO": "A_ID"})
    key = ["H_ID", "A_ID"]
    driver = drives.groupby([*key, "HP_ID"], as_index=False)["km"].sum().sort_values(["km", "HP_ID"], ascending=[False, True])
    cars = cars.sort_values(key).merge(driver.drop_duplicates(key)[[*key, "HP_ID"]], how="left", on=key, validate="one_to_one")

    # The n-th car without a driver goes to the n-th licensed adult without a car.
    left = persons[persons["P_FS_PKW"].eq(LICENSED) & persons["HP_ALTER"].ge(ADULT_FROM_AGE)
                   & ~persons["HP_ID"].isin(cars["HP_ID"])]
    left = left.assign(km=left["HP_ID"].map(day["km"]).fillna(0.0)).sort_values(
        ["H_ID", "km", "HP_ALTER", "HP_ID"], ascending=[True, False, False, True])
    left["turn"] = left.groupby("H_ID").cumcount()
    without = cars["HP_ID"].isna()
    cars["turn"] = np.where(without, without.groupby(cars["H_ID"]).cumsum() - 1, -1)
    cars = cars.merge(left[["H_ID", "turn", "HP_ID"]].rename(columns={"HP_ID": "other"}), how="left", on=["H_ID", "turn"],
                      validate="many_to_one")
    cars["person_is"] = np.select([cars["HP_ID"].notna(), cars["other"].notna()], PERSON_KINDS[:2], PERSON_KINDS[2])
    person = cars["HP_ID"].fillna(cars["other"])
    to_work = pd.MultiIndex.from_frame(drives.loc[drives["work"], key])
    return cars.assign(day_km=person.map(day["km"]).fillna(0.0), works=person.isin(day.index[day["work"]]),
                       driven_to_work=pd.MultiIndex.from_frame(cars[key]).isin(to_work))


def _mapped(values: pd.Series, classes: dict) -> pd.Series:
    mapped = values.map(classes)
    if mapped.isna().any():
        raise ValueError(f"MiD: {values.name} has unexpected codes: {sorted(values[mapped.isna()].unique())[:5]}")
    return mapped


def select_cars(cars: pd.DataFrame, trips: pd.DataFrame, persons: pd.DataFrame) -> tuple[pd.DataFrame, dict, dict]:
    """The cars of the estimate with their classes, the counts of the selection, and the number of households behind these.

    Columns: ``hh`` and ``car`` (the ids), ``weight``, ``km`` (of the car on the day), ``stratum`` (a number), the columns of
    ``car_matching.CAR_CLASSES`` and ``TRAIT_CLASSES``, ``work_day`` (``WORK_TRAIT``) and ``holder`` (missing if not known).
    """
    _validate(cars, ["H_ID", "A_ID"], "A_GEW")
    if not (np.isfinite(trips["wegkm_imp"]) & (trips["wegkm_imp"] > 0)).all():
        raise ValueError("MiD: a trip without a positive length wegkm_imp")
    segments = {code: label for code, label in SEG_KBA_MAP.items() if code <= 12}    # 95 is not a segment, but "not known"
    conditions = {
        "monday_to_friday": cars["ST_WOTAG"].between(1, 5), "no_holiday": cars["feiertag"].eq(0),
        "kilometres_of_the_day_known": cars["geskm"].between(0, CAR_KM_BELOW, inclusive="left"),
        "build_year_known": cars["A_BAUJ"].between(*BUILD_YEARS), "drive_type_known": cars["A_ANTRIEB"].isin(ANTRIEB_MAP),
        "segment_known": cars["seg_kba"].isin(segments), "area_type_known": cars["RegioStaR7"].isin(AREA_OF_CODE),
        "economic_status_known": cars["oek_status"].isin(OEK_STATUS_MAP)}
    keep = pd.Series(True, index=cars.index)
    left, behind = {"all": len(cars)}, {}
    for name, condition in conditions.items():
        behind[f"without {name}"] = int(cars.loc[keep & ~condition, "H_ID"].nunique())
        keep &= condition
        left[name] = int(keep.sum())
    households = cars.loc[keep, "H_ID"].unique()

    pool = cars.assign(keep=keep)[cars["H_ID"].isin(households)]
    trips = trips[trips["H_ID"].isin(households)]
    regular_business = rbw_leg_mask(trips)
    behind["regular_business_trips"] = int(trips.loc[regular_business, "H_ID"].nunique())
    chosen = _with_person(pool, trips[~regular_business], persons[persons["H_ID"].isin(households)])
    chosen = chosen[chosen["keep"]].reset_index(drop=True)
    survey = cm.car_codes(pd.DataFrame({"powertrain": chosen["A_ANTRIEB"].map(ANTRIEB_MAP),
                                        "age": BUILD_YEARS[1] - chosen["A_BAUJ"], "segment": chosen["seg_kba"].map(segments)}))
    survey["day"] = cm.day_codes(chosen["day_km"].to_numpy(), chosen["works"].to_numpy(dtype=bool))
    survey["house"] = _mapped(chosen["haustyp"], HOUSE_OF_CODE)
    survey["persons"] = _mapped(chosen["H_GR"], {number: cm.PERSONS[min(number, 4) - 1] for number in range(1, 7)})
    survey["cars"] = _mapped(chosen["H_ANZAUTO"], dict(enumerate(cm.CARS, start=1)))
    survey["work_day"] = np.where(chosen["driven_to_work"], cm.work_day_codes(chosen["geskm"].to_numpy()), "other")
    areas = list(dict.fromkeys(AREA_OF_CODE.values()))
    area = chosen["RegioStaR7"].map(AREA_OF_CODE).map(areas.index)
    survey["stratum"] = (chosen["oek_status"].astype(int) - 1) * len(areas) + area
    survey = survey.assign(hh=chosen["H_ID"], car=chosen["A_ID"], weight=chosen["A_GEW"].astype(float),
                           km=chosen["geskm"].astype(float), holder=chosen["A_HALTER"].map(HOLDER_OF_CODE))

    drove = chosen["geskm"].gt(0)
    counts = {}
    for name, group, kinds in (("person_of_the_car", chosen, PERSON_KINDS),
                               ("cars_that_drove_without_a_recorded_driver", chosen[drove], PERSON_KINDS[1:])):
        households_of = group.groupby("person_is")["H_ID"]
        counts[name] = households_of.size().reindex(kinds, fill_value=0).to_dict()
        behind |= {f"{name} {kind}": number for kind, number in households_of.nunique().reindex(kinds, fill_value=0).items()}
    audit = {"cars": left, "households": len(households),
             "regular_business_trips_left_out": {"records": int(regular_business.sum()), "of": len(trips)}, **counts}
    LOG.info("cars left after each step %s; households %d", left, len(households))
    LOG.info("regular business trips left out: %d of %d trips", regular_business.sum(), len(trips))
    LOG.info("person of the car: %s", ", ".join(f"{kind} {count} ({count / len(chosen):.1%})"
                                                 for kind, count in counts["person_of_the_car"].items()))
    unrecorded = counts["cars_that_drove_without_a_recorded_driver"]
    LOG.info("cars that drove: driver recorded %d of %d (%.1f%%), else %s", drove.sum() - sum(unrecorded.values()), drove.sum(),
             100 * (1 - sum(unrecorded.values()) / drove.sum()), unrecorded)
    return survey, audit, behind


# ------------------------------------------------------------------------------------------------ model


@dataclass(frozen=True)
class _Cells:
    """Support of a pair of a car attribute and a trait: what each cell has, together with the cells it shares a factor with."""
    pool: np.ndarray          # number of the pool, one per cell that stands alone
    cars: np.ndarray
    households: np.ndarray


def _cells(survey: pd.DataFrame, attribute: str, trait: str, trait_classes: tuple[str, ...]) -> _Cells:
    """Count the cells and let thin classes of a distance share with the next shorter one. Raises for any other thin cell."""
    classes = cm.CAR_CLASSES[attribute]
    pool = np.arange(len(classes) * len(trait_classes)).reshape(len(classes), len(trait_classes))
    cars, households = np.zeros_like(pool), np.zeros_like(pool)
    for row, car_class in enumerate(classes):
        part = survey.loc[survey[attribute] == car_class, [trait, "hh"]]
        ladders = LADDERS.get(trait, [])
        alone = [(name,) for name in trait_classes if not any(name in ladder for ladder in ladders)]
        for ladder in [*alone, *ladders]:
            members: list[str] = []
            for name in reversed(ladder):
                members.insert(0, name)
                found = part[part[trait].isin(members)]
                number = found["hh"].nunique()
                if number >= MIN_HOUSEHOLDS:
                    if len(members) > 1 and row == 0:
                        raise ValueError(f"{attribute} {car_class} x {trait} {name}: every factor is relative to {car_class}, "
                                         "so it cannot share one")
                    columns = [trait_classes.index(member) for member in members]
                    pool[row, columns] = pool[row, columns[0]]
                    cars[row, columns], households[row, columns] = len(found), number
                    members = []
            if members:
                raise ValueError(f"{attribute} {car_class} x {trait} {members[0]}: {number} households, {MIN_HOUSEHOLDS} are "
                                 "needed, and there is no class to share with")
    return _Cells(pool, cars, households)


@dataclass(frozen=True)
class _Fit:
    """Factors per pair, relative to the first classes, and what the lifts need of the fitted model."""
    factors: dict[tuple[str, str], np.ndarray]
    association: np.ndarray     # product of the factors: combinations of car classes x of trait classes
    cars: np.ndarray            # weight: combinations of car classes x strata
    places: np.ndarray          # weight: combinations of trait classes x strata
    level: np.ndarray           # level of the trait classes per stratum
    report: dict


def _fit(survey: pd.DataFrame, traits: dict[str, tuple[str, ...]], cells: dict[tuple[str, str], _Cells]) -> _Fit:
    """Proportional fitting of the factors to the weighted tables of all pairs, with free levels per stratum.

    The first class of each car attribute keeps the factor 1. The free levels give its cells, and only so does a shared factor
    bind: with a factor for every other cell of its column, the totals of the column would bring the thin cell back.
    """
    def combined(classes):
        codes = [pd.Categorical(survey[column], categories=labels).codes.astype(int) for column, labels in classes.items()]
        shape = [len(labels) for labels in classes.values()]
        return np.ravel_multi_index(codes, shape), dict(zip(classes, np.unravel_index(np.arange(np.prod(shape)), shape)))

    def ratio(over, under):
        return np.divide(over, under, out=np.zeros_like(over), where=under > 0)

    car, car_class = combined(cm.CAR_CLASSES)
    place, trait_class = combined(traits)
    weight = survey["weight"].to_numpy()
    stratum = np.unique(survey["stratum"], return_inverse=True)[1]    # only strata with cars, the others have no levels
    joint = np.zeros((len(car_class["drive"]), len(next(iter(trait_class.values())))))
    np.add.at(joint, (car, place), weight)
    cars, places = (np.zeros((size, stratum.max() + 1)) for size in joint.shape)
    np.add.at(cars, (car, stratum), weight)
    np.add.at(places, (place, stratum), weight)

    def table(values, pair):
        """The cells of a pair, each with the sum of its pool."""
        attribute, trait = pair
        pool = cells[pair].pool
        found = np.zeros(pool.shape)
        np.add.at(found, (car_class[attribute][:, None], trait_class[trait][None, :]), values)
        return np.bincount(pool.ravel(), found.ravel(), minlength=pool.size)[pool]

    observed = {pair: table(joint, pair) for pair in cells}
    factors = {pair: np.ones(values.shape) for pair, values in observed.items()}
    association, level = np.ones(joint.shape), ratio(places, np.broadcast_to(places.sum(axis=0), places.shape))
    for step in range(1, MAX_STEPS + 1):
        car_level = ratio(cars, association @ level)
        level = ratio(places, association.T @ car_level)
        expected = association * (car_level @ level.T)
        gaps = [np.abs(ratio((car_level * (association @ level)), cars)[cars > 0] - 1).max()]
        gaps += [np.abs(table(expected, pair)[1:] / observed[pair][1:] - 1).max() for pair in cells]
        if max(gaps) < MAX_GAP:
            break
        for (attribute, trait), values in observed.items():
            change = values / table(expected, (attribute, trait))
            change[0] = 1.0
            factors[attribute, trait] *= change
            change = change[np.ix_(car_class[attribute], trait_class[trait])]
            association, expected = association * change, expected * change
    else:
        raise ValueError(f"The fit has a gap of {max(gaps):.5f} after {MAX_STEPS} steps, {MAX_GAP} is needed")
    return _Fit({pair: values / values[:, :1] for pair, values in factors.items()}, association, cars, places, level,
                {"largest_gap": round(float(max(gaps)), 6), "steps": step})


def _model(survey: pd.DataFrame, traits: dict[str, tuple[str, ...]]) -> tuple[_Fit, dict[tuple[str, str], _Cells], dict]:
    """The fitted model, the support of its cells and the block ``pooled`` of the first line of a file."""
    cells = {(attribute, trait): _cells(survey, attribute, trait, traits[trait])
             for attribute, trait in itertools.product(cm.CAR_CLASSES, traits)}
    pools = []
    for (attribute, trait), support in cells.items():
        for car_class, row in zip(cm.CAR_CLASSES[attribute], support.pool):
            for number in np.unique(row):
                members = [name for name, own in zip(traits[trait], row) if own == number]
                if len(members) > 1:
                    pools.append({"car_attribute": attribute, "car_class": car_class, "trait": trait, "trait_classes": members})
    pooled = {"rule": SHARING, "cells": sum(support.pool.size for support in cells.values()),
              "cells_that_share_a_factor": sum(len(pool["trait_classes"]) for pool in pools), "pools": pools}
    fit = _fit(survey, traits, cells)
    LOG.info("%s: %d of %d cells share a factor %s; fit %s", ", ".join(traits), pooled["cells_that_share_a_factor"],
             pooled["cells"], pools, fit.report)
    return fit, cells, pooled


def _tens(count) -> np.ndarray:
    """Counts as they are published. Cars less households would give the few households with two cars of a class."""
    return (np.ravel(count) / 10).round().astype(int) * 10


def _digits(values) -> np.ndarray:
    """Six significant digits, so that a small number never becomes 0."""
    return np.array([float(f"{value:.6g}") for value in np.ravel(values)])


def _lifts(survey: pd.DataFrame, fit: _Fit) -> tuple[pd.DataFrame, dict]:
    """The lift of each combination of car classes per distance of a car driven to work (module docstring), and the counts."""
    index = pd.MultiIndex.from_product(cm.CAR_CLASSES.values(), names=list(cm.CAR_CLASSES))
    households = survey.groupby(list(cm.CAR_CLASSES))["hh"].nunique().reindex(index, fill_value=0).to_numpy()
    thin = households < MIN_HOUSEHOLDS
    strata = np.where(thin[:, None], fit.cars.sum(axis=0), fit.cars)
    strata = strata / strata.sum(axis=1, keepdims=True)
    # Chance of a trait class for a car of a combination in a stratum.
    chance = fit.association[:, :, None] * fit.level[None, :, :]
    chance = chance / chance.sum(axis=1, keepdims=True)
    lift = np.einsum("cts,cs->ct", chance, strata) / (fit.places.sum(axis=1) / fit.places.sum())
    classes = WORK_TRAIT["work_day"]
    table = pd.DataFrame(lift, index=index, columns=pd.Index(classes, name="day_km_class"))[list(cm.WORK_DAYS_FROM_KM)]
    LOG.info("lifts by distance, smallest and largest: %s",
             {name: (round(column.min(), 3), round(column.max(), 3)) for name, column in table.items()})
    share = fit.cars.sum(axis=1)[thin].sum() / fit.cars.sum()
    counts = {"car_classes": len(index), "car_classes_not_in_the_survey": int((households == 0).sum()),
              "car_classes_under_30_households": int((thin & (households > 0)).sum()),
              "share_of_the_cars_in_them": round(float(share), 6)}
    LOG.info("lift from the car class's own strata %d of %d, from those of all cars %d (%.2f%% of the cars)", (~thin).sum(),
             len(index), thin.sum(), 100 * share)
    table = table.stack().rename("lift").reset_index()
    return table.assign(lift=_digits(table["lift"])), counts


def _drive_shares(survey: pd.DataFrame, pool: np.ndarray) -> dict[str, dict[str, float]]:
    """Weighted share of each drive type among the cars driven to work, per class of the distance (``SHARE_MEANING``).

    ``pool``: the pools of the drive types (rows) and ``WORK_TRAIT`` (columns). The first drive type takes the rest, because next
    to the exact shares of all others the pooled one would give the thin cell away.
    """
    classes = list(cm.WORK_DAYS_FROM_KM)
    weight = survey.pivot_table(index="drive", columns="work_day", values="weight", aggfunc="sum", fill_value=0.0)
    weight = weight.reindex(index=cm.DRIVES, columns=classes, fill_value=0.0)
    pool = pd.DataFrame(pool, index=cm.DRIVES, columns=WORK_TRAIT["work_day"])[classes]
    shares = pd.DataFrame(0.0, index=cm.DRIVES, columns=classes)
    for drive, name in itertools.product(cm.DRIVES[1:], classes):
        together = pool.columns[pool.loc[drive] == pool.loc[drive, name]]
        shares.loc[drive, name] = round(weight.loc[drive, together].sum() / weight[together].to_numpy().sum(), 6)
    shares.loc[cm.DRIVES[0]] = (1 - shares.sum()).round(6)
    if not (shares > 0).all().all():
        raise ValueError(f"The pooled shares of the drive types leave no rest for {cm.DRIVES[0]}")
    LOG.info("drive types of the cars driven to work\n%s", shares.to_string())
    return {name: column.to_dict() for name, column in shares.items()}


def _diesel_by_holder(survey: pd.DataFrame) -> tuple[float, dict[str, dict[str, dict[str, float]]]]:
    """Weighted share of the cars driven to work whose holder is known, and their share of diesel (``HOLDER_MEANING``).

    Raises ``ValueError`` for a cell with fewer than ``MIN_HOUSEHOLDS`` households with a diesel or with another car.
    """
    driven = survey[survey["work_day"].isin(cm.WORK_DAYS_FROM_KM)]
    known = float(driven.loc[driven["holder"].notna(), "weight"].sum() / driven["weight"].sum())
    table: dict[str, dict[str, dict[str, float]]] = {}
    for holder, name in itertools.product(HOLDER_OF_CODE.values(), cm.WORK_DAYS_FROM_KM):
        cell = driven[driven["holder"].eq(holder) & driven["work_day"].eq(name)]
        diesel = cell["drive"].eq("diesel")
        fewest = min(cell.loc[diesel, "hh"].nunique(), cell.loc[~diesel, "hh"].nunique())
        if fewest < MIN_HOUSEHOLDS:
            raise ValueError(f"diesel x holder {holder} x work_day {name}: {fewest} households, {MIN_HOUSEHOLDS} are needed")
        table.setdefault(holder, {})[name] = {
            "diesel_share": round(float(cell.loc[diesel, "weight"].sum() / cell["weight"].sum()), 6),
            "households": int(_tens(cell["hh"].nunique())[0])}
    LOG.info("cars driven to work: holder known for %.1f%%; share of diesel by holder %s", 100 * known, table)
    return round(known, 6), table


def build(cars: pd.DataFrame, trips: pd.DataFrame, persons: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict, pd.DataFrame]:
    """Both tables without the strength, what the first lines of the files say about them, and the cars of the estimate."""
    survey, audit, behind = select_cars(cars, trips, persons)
    few = [name for name, households in behind.items() if 0 < households < MIN_HOUSEHOLDS]
    if few:
        raise ValueError(f"counts of the selection with under {MIN_HOUSEHOLDS} households must not be published: {', '.join(few)}")
    fit, cells, pooled = _model(survey, cm.TRAIT_CLASSES)
    rows = []
    for (attribute, trait), values in fit.factors.items():
        support = cells[attribute, trait]
        frame = pd.DataFrame(itertools.product(cm.CAR_CLASSES[attribute], cm.TRAIT_CLASSES[trait]),
                             columns=["car_class", "trait_class"])
        frame.insert(0, "car_attribute", attribute)
        frame.insert(2, "trait", trait)
        rows.append(frame.assign(factor=_digits(values), cars=_tens(support.cars), households=_tens(support.households)))

    work_fit, work_cells, work_pooled = _model(survey, WORK_TRAIT)
    lifts, counts = _lifts(survey, work_fit)
    by_distance = survey.groupby("work_day")["hh"].nunique()[list(cm.WORK_DAYS_FROM_KM)]
    smallest = min(int(_tens(support.households).min()) for support in work_cells.values())
    counts = {"households_by_day_km_class": dict(zip(by_distance.index, _tens(by_distance))),
              "households_of_the_smallest_cell": smallest, **counts,
              "drive_shares_by_day_km_class": _drive_shares(survey, work_cells["drive", "work_day"].pool)}
    counts["share_with_a_known_holder"], counts["diesel_by_holder_and_day_km_class"] = _diesel_by_holder(survey)
    header = {"selection": audit, "pooled": pooled, "fit": fit.report,
              "work_lifts": {**counts, "pooled": work_pooled, "fit": work_fit.report}}
    return pd.concat(rows, ignore_index=True), lifts, header, survey


# ------------------------------------------------------------------------------------------------ strength


def _ratios(cars: pd.DataFrame, km: np.ndarray, weight: np.ndarray) -> dict[str, float]:
    def mean(attribute, label):
        chosen = cars[attribute].to_numpy() == label
        return np.average(km[chosen], weights=weight[chosen])
    return {name: float(mean(attribute, label) / mean(attribute, other)) for name, (attribute, label, other) in RATIOS.items()}


def strength_trial(survey: pd.DataFrame, factors: pd.DataFrame, seed: int, populations: int = POPULATIONS,
                   population_size: int = POPULATION_SIZE) -> pd.DataFrame:
    """``RATIOS`` of the survey, of cars in a random order and of the exchange with each strength, with the ``loss``.

    The ratios are means over the populations, drawn from the survey by weight. The kilometres stay with the place, and the
    exchange brings the cars. All strengths of a population use the same random numbers. The loss is the sum of the squared
    logs of the ratios over those of the survey.
    """
    found: dict[str, list] = {}
    for population in range(populations):
        draw, swap = np.random.SeedSequence(seed, spawn_key=(population,)).spawn(2)
        rng = np.random.default_rng(draw)
        chance = (survey["weight"] / survey["weight"].sum()).to_numpy()
        places = survey.iloc[rng.choice(len(survey), population_size, p=chance)].sort_values("stratum", kind="stable")
        stratum, km, even = places["stratum"].to_numpy(), places["km"].to_numpy(), np.ones(population_size)
        cars = places[list(cm.CAR_CLASSES)].iloc[np.lexsort((rng.random(population_size), stratum))]
        found.setdefault("random_order", []).append(_ratios(cars, km, even))
        for strength in STRENGTHS:
            place, _ = cm.exchange(cars, places[list(cm.TRAIT_CLASSES)], stratum, cm.factors_from_table(factors, strength),
                                   np.random.default_rng(swap))
            found.setdefault(str(strength), []).append(_ratios(cars.iloc[place], km, even))
        LOG.info("strength: population %d of %d done", population + 1, populations)
    table = pd.DataFrame({name: pd.DataFrame(rows).mean() for name, rows in found.items()}).T
    target = pd.Series(_ratios(survey, survey["km"].to_numpy(), survey["weight"].to_numpy()))
    loss = (np.log(table / target) ** 2).sum(axis=1)
    return pd.concat([target.to_frame("survey").T, table]).assign(loss=loss).round(5).rename_axis("cars")


def choose_strength(trial: pd.DataFrame) -> float:
    """The strength with the smallest loss. Raises outside of ``STRENGTH_LIMITS``; the message has the table."""
    strength = float(trial.loc[[str(strength) for strength in STRENGTHS], "loss"].idxmin())
    low, high = STRENGTH_LIMITS
    if not low <= strength <= high:
        raise ValueError(f"The strength {strength} is outside {low} to {high}; nothing is written\n{trial.to_string()}")
    return strength


# ------------------------------------------------------------------------------------------------ files


def write(mid_path: Path, data_path: Path, seed: int = SEED, populations: int = POPULATIONS,
          population_size: int = POPULATION_SIZE) -> list[Path]:
    """Read the three MiD files of ``mid_path`` and write both tables below ``data_path``."""
    columns = {CAR_FILE: CAR_COLUMNS, TRIP_FILE: TRIP_COLUMNS, PERSON_FILE: PERSON_COLUMNS}
    missing = [name for name in columns if not (mid_path / name).is_file()]
    if missing:
        raise FileNotFoundError(f"{', '.join(missing)} not found in {mid_path}; --mid-path is the folder of the MiD 2023 files")
    sha256 = {name: _source(mid_path / name, RELEASE) for name in columns}
    factors, lifts, header, survey = build(*(pd.read_csv(mid_path / name, usecols=chosen, encoding="latin-1")
                                             for name, chosen in columns.items()))
    trial = strength_trial(survey, factors, seed, populations, population_size)
    strength = choose_strength(trial)
    LOG.info("ratios of the kilometres per car and day by strength\n%s\nstrength %s", trial.to_string(), strength)

    source = {"release": RELEASE, "script": "scripts/build_mid_car_household_factors.py", "sha256": sha256, "weight": "A_GEW",
              "strata": "economic status x area type (city, town, rural); the holder is not among them"}
    work = header.pop("work_lifts")
    ratios = trial.reset_index().astype(object).where(trial.reset_index().notna(), None).to_dict("records")
    first_lines = {
        cm.FACTORS_FILE: {**source, "factor": FACTOR_MEANING, "day": DAY_MEANING, "counts": COUNT_MEANING, **header,
                          "strength": strength,
                          "strength_trial": {"seed": seed, "populations": populations, "cars_per_population": population_size,
                                             "limits": STRENGTH_LIMITS, "ratios": ratios}},
        cm.WORK_LIFTS_FILE: {**source, "lift": LIFT_MEANING, "day_km_class": "km of the car on the day, lower limit included",
                             "thin_car_classes": THIN_CAR_CLASSES, "drive_shares": SHARE_MEANING,
                             "diesel_by_holder": HOLDER_MEANING, **work}}
    folder = data_path / KBA_SUBDIR
    folder.mkdir(parents=True, exist_ok=True)
    for (name, first_line), table in zip(first_lines.items(), (factors, lifts)):
        with (folder / name).open("w", encoding="utf-8", newline="") as stream:
            stream.write("# " + _json(first_line) + "\n")
            table.to_csv(stream, index=False, lineterminator="\n")
        LOG.info("wrote %s", folder / name)
    return [folder / name for name in first_lines]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID, help="folder of the MiD 2023 B1 CSV files")
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data/data",
                        help="data folder; the tables go to its sub-folder braunschweig/kba/derived")
    parser.add_argument("--seed", type=int, default=SEED, help="seed of the trial that finds the strength")
    args = parser.parse_args()
    write(args.mid_path, args.data_path, args.seed)
