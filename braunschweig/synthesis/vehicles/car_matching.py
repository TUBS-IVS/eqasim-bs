"""Exchange finished cars between comparable households, so that the kind of car goes with its use and its household (#929).

The draw of the fleet gives every household cars that fit its district and its economic status, but not the distance its
members travel, its kind of house or its size. Here whole cars change places inside a stratum, a group of places whose cars
may stand for each other. A car keeps all its attributes, so no count of any kind of car changes in any stratum.

Which car goes to which place follows log factors per pair of a car attribute and a trait of the place. One round puts the
cars of every stratum in a random order and offers neighbours to change places; they do so with probability
``min(1, exp(gain))``, the gain being the change of the summed log factors. This is a Metropolis step: the proposal is
symmetric, so in the long run an arrangement is as likely as the product of its factors, and the odds ratios between car
attributes and traits are those of the factors.

All classes are handled as labels, those of the constants below; a factor table has one row per class of the car attribute
and one column per class of the trait, in the order of the constants.

Which person of a household a private car belongs to, and so whose day describes it, is :func:`private_owners_by_day`.
"""
from __future__ import annotations

import itertools
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, SEGMENT_LABELS
from braunschweig.popsim.fallback_rates import log_fallback_rate

logger = logging.getLogger(__name__)

#: Minimum age of a car owner in completed years, the legal age for a car licence in Germany.
ADULT_AGE = 18
#: The segment of motorhomes. ASSUMPTION: a motorhome is not the car for the day, so it goes to an adult after the others.
MOTORHOME_SEGMENT = "wohnmobile"

#: The committed tables from MiD 2023 and the script that writes them.
FACTORS_FILE = "mid2023_car_household_factors.csv"
WORK_LIFTS_FILE = "mid2023_cars_driven_to_work.csv"
_BUILDER = "scripts/build_mid_car_household_factors.py"

DRIVES = ("petrol", "diesel", "hybrid", "phev", "bev")
#: Completed years.
AGES = ("0_4", "5_9", "10_14", "15_19", "20_plus")
SIZES = ("small", "compact", "larger", "van")
#: Distance of the car's person on the day in km, the number being the upper bound (included), by whether the person goes to
#: the own workplace.
DAYS = ("none", "home_10", "home_25", "home_50", "home_100", "home_more",
        "work_10", "work_25", "work_50", "work_100", "work_more")
HOUSES = ("one_two_family", "multi_family", "unknown")
#: Kind of house per ``building_type_3class`` of the population, the class of the block around the home, as ``haustyp`` of
#: MiD 2023. Every other class and a missing one is ``unknown``.
HOUSE_OF_BUILDING_TYPE: dict[str, str] = {"ein_zweifamilienhaus": "one_two_family", "mehrfamilienhaus": "multi_family"}
#: Members and cars of the household.
PERSONS = ("1", "2", "3", "4_plus")
CARS = ("1", "2", "3_plus")

#: The columns of ``cars`` and of ``traits`` in :func:`exchange` with their classes.
CAR_CLASSES: dict[str, tuple[str, ...]] = {"drive": DRIVES, "age": AGES, "size": SIZES}
TRAIT_CLASSES: dict[str, tuple[str, ...]] = {"day": DAYS, "house": HOUSES, "persons": PERSONS, "cars": CARS}
#: Distance of a car that is driven to work, over the whole day in km: name and lower limit (included) of each class.
WORK_DAYS_FROM_KM: dict[str, int] = {"under_50": 0, "50_to_100": 50, "100_to_150": 100, "150_plus": 150}

#: Drive class per powertrain. ASSUMPTION: gas, hydrogen and other cars go with the same places as petrol cars. MiD 2023 has
#: no answer of its own for hydrogen, so such a car counts like "other".
DRIVE_OF_POWERTRAIN: dict[str, str] = {label: label for label in DRIVES} | dict.fromkeys(("gas", "hydrogen", "other"), "petrol")
#: Size class per segment.
SIZE_OF_SEGMENT: dict[str, str] = dict.fromkeys(SEGMENT_LABELS, "larger") | {
    "minis": "small", "kleinwagen": "small", "kompaktklasse": "compact", "sportwagen": "compact",
    "mini_vans": "van", "grossraum_vans": "van", "utilities": "van"}

_AGE_LOWER_BOUNDS_YEARS = (5, 10, 15, 20)
_DAY_UPPER_BOUNDS_KM = (0.0, 10.0, 25.0, 50.0, 100.0)


def _refuse(name: str, values: pd.Series, bad: np.ndarray, allowed: str) -> None:
    if bad.any():
        shown = ", ".join(str(value) for value in pd.unique(values[bad])[:5])
        raise ValueError(f"'{name}' has {int(bad.sum())} unusable of {len(values)} values: {shown}; allowed: {allowed}")


def _mapped(cars: pd.DataFrame, column: str, classes: dict[str, str]) -> np.ndarray:
    mapped = cars[column].map(classes)
    _refuse(column, cars[column], mapped.isna().to_numpy(), ", ".join(classes))
    return mapped.to_numpy(dtype=object)


def car_codes(cars: pd.DataFrame) -> pd.DataFrame:
    """Classes ``drive``, ``age`` and ``size`` of each car from its ``powertrain``, ``age`` (years) and ``segment``.

    The result has the index of ``cars``. An unknown or missing value raises a ``ValueError``.
    """
    years = pd.to_numeric(cars["age"])
    _refuse("age", years, ~(np.isfinite(years) & (years >= 0)).to_numpy(dtype=bool), "years from 0")
    return pd.DataFrame({
        "drive": _mapped(cars, "powertrain", DRIVE_OF_POWERTRAIN),
        "age": np.array(AGES, dtype=object)[np.searchsorted(_AGE_LOWER_BOUNDS_YEARS, years.to_numpy(), side="right")],
        "size": _mapped(cars, "segment", SIZE_OF_SEGMENT)}, index=cars.index)


def day_codes(day_km: np.ndarray, works: np.ndarray) -> np.ndarray:
    """Class of ``DAYS`` for each distance of a day in km and whether the person goes to the own workplace on it
    (boolean).

    No distance is ``none``, also on a working day.
    """
    day_km, works = np.asarray(day_km, dtype=float), np.asarray(works)
    if works.dtype != bool or works.shape != day_km.shape:
        raise ValueError(f"works has to be boolean with one value per day_km, got {works.dtype} {works.shape} for {day_km.shape}")
    _refuse("day_km", pd.Series(day_km), ~(np.isfinite(day_km) & (day_km >= 0)), "km from 0")
    band = np.searchsorted(_DAY_UPPER_BOUNDS_KM, day_km, side="left")
    working_bands = len(_DAY_UPPER_BOUNDS_KM)
    return np.array(DAYS, dtype=object)[np.where(works & (band > 0), band + working_bands, band)]


def work_day_codes(day_km: np.ndarray) -> np.ndarray:
    """Class of ``WORK_DAYS_FROM_KM`` for each distance in km that a car driven to work covers on the day."""
    day_km = np.asarray(day_km, dtype=float)
    _refuse("day_km", pd.Series(day_km), ~(np.isfinite(day_km) & (day_km >= 0)), "km from 0")
    band = np.searchsorted(list(WORK_DAYS_FROM_KM.values()), day_km, side="right") - 1
    return np.array(list(WORK_DAYS_FROM_KM), dtype=object)[band]


@dataclass(frozen=True)
class Factors:
    """How much more likely a class of cars is at a class of places.

    ``log`` holds natural logs per pair (car attribute, trait), shaped (classes of the attribute, classes of the trait); a
    pair that is left out has no influence. ``strength`` multiplies the logs of the trait ``day`` only.
    """
    log: dict[tuple[str, str], np.ndarray]
    strength: float

    def __post_init__(self) -> None:
        if not np.isfinite(self.strength):
            raise ValueError(f"The strength of the factors has to be finite, got {self.strength}")
        for pair, table in self.log.items():
            car, trait = pair
            if car not in CAR_CLASSES or trait not in TRAIT_CLASSES:
                raise ValueError(f"Unknown factor pair {pair}; car attributes: {', '.join(CAR_CLASSES)}; "
                                 f"traits: {', '.join(TRAIT_CLASSES)}")
            shape = (len(CAR_CLASSES[car]), len(TRAIT_CLASSES[trait]))
            if np.shape(table) != shape:
                raise ValueError(f"The factors of {pair} have the shape {np.shape(table)} instead of {shape}")
            if not np.isfinite(table).all():
                raise ValueError(f"The log factors of {pair} have to be finite; a factor of 0 has no log")


def _read_table(data_path, file: str, keys: list[str], expected: list[tuple], value: str) -> tuple[dict, pd.DataFrame]:
    """The JSON object of the first line and the table of ``file``, whose rows are the ``expected`` keys, each once.

    ``value`` is a column of positive numbers. Anything else raises a ``ValueError`` that names the file.
    """
    path = Path(data_path) / KBA_SUBDIR / file
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing; {_BUILDER} writes it")
    with path.open(encoding="utf-8") as stream:
        header = json.loads(stream.readline().removeprefix("#"))
        table = pd.read_csv(stream, dtype=dict.fromkeys(keys, str), keep_default_na=False)
    if list(table.columns[:len(keys)]) != keys or value not in table:
        raise ValueError(f"{file}: found the columns {', '.join(table.columns)}; needed: {', '.join(keys)} and {value}")
    found = pd.MultiIndex.from_frame(table[keys])
    wrong = [*found[found.duplicated()], *set(found).symmetric_difference(expected)]
    if wrong:
        raise ValueError(f"{file}: {len(wrong)} row(s) are missing, unknown or double, e.g. {','.join(wrong[0])}")
    table[value] = pd.to_numeric(table[value], errors="coerce")
    _refuse(f"{value} of {file}", table[value], ~(np.isfinite(table[value]) & (table[value] > 0)).to_numpy(), "numbers above 0")
    return header, table


def factors_from_table(table: pd.DataFrame, strength: float) -> Factors:
    """The factors of a table with ``car_attribute``, ``car_class``, ``trait``, ``trait_class`` and ``factor``."""
    log = {}
    for (car, trait), part in table.groupby(["car_attribute", "trait"]):
        cells = part.pivot(index="car_class", columns="trait_class", values="factor")
        log[car, trait] = np.log(cells.reindex(index=CAR_CLASSES[car], columns=TRAIT_CLASSES[trait]).to_numpy(dtype=float))
    return Factors(log=log, strength=strength)


def read_factors(data_path) -> Factors:
    """The factors between kinds of cars and of households below ``data_path``, and the strength of those of the day."""
    expected = [(car, car_class, trait, trait_class) for car, trait in itertools.product(CAR_CLASSES, TRAIT_CLASSES)
                for car_class, trait_class in itertools.product(CAR_CLASSES[car], TRAIT_CLASSES[trait])]
    header, table = _read_table(data_path, FACTORS_FILE, ["car_attribute", "car_class", "trait", "trait_class"], expected,
                                "factor")
    strength = header.get("strength")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not strength > 0:
        raise ValueError(f"{FACTORS_FILE}: the strength of the first line is {strength!r}, expected a number above 0")
    return factors_from_table(table, float(strength))


def read_work_lifts(data_path) -> pd.DataFrame:
    """How much more often a kind of car is among those driven to work over a distance than among all cars.

    One row per ``drive``, ``age``, ``size`` and ``day_km_class`` (``WORK_DAYS_FROM_KM``) with the ``lift``.
    """
    keys = [*CAR_CLASSES, "day_km_class"]
    expected = list(itertools.product(*CAR_CLASSES.values(), WORK_DAYS_FROM_KM))
    return _read_table(data_path, WORK_LIFTS_FILE, keys, expected, "lift")[1][[*keys, "lift"]]


def _combined_classes(frame: pd.DataFrame, classes: dict[str, tuple[str, ...]]) -> np.ndarray:
    """One number per row for the combination of its classes, the first column varying slowest."""
    codes = []
    for column, labels in classes.items():
        if column not in frame:
            raise ValueError(f"The column '{column}' is missing; needed: {', '.join(classes)}")
        code = pd.Categorical(frame[column], categories=labels).codes
        _refuse(column, frame[column], code < 0, ", ".join(labels))
        codes.append(code.astype(np.int64))
    return np.ravel_multi_index(codes, [len(labels) for labels in classes.values()])


def _score_table(factors: Factors) -> np.ndarray:
    """Summed log factors per combination of car classes (rows) and of trait classes (columns)."""
    car_shape = [len(labels) for labels in CAR_CLASSES.values()]
    trait_shape = [len(labels) for labels in TRAIT_CLASSES.values()]
    car_class = dict(zip(CAR_CLASSES, np.unravel_index(np.arange(np.prod(car_shape)), car_shape)))
    trait_class = dict(zip(TRAIT_CLASSES, np.unravel_index(np.arange(np.prod(trait_shape)), trait_shape)))
    score = np.zeros((np.prod(car_shape), np.prod(trait_shape)))
    for (car, trait), table in factors.log.items():
        weight = factors.strength if trait == "day" else 1.0
        score += weight * np.asarray(table, dtype=float)[np.ix_(car_class[car], trait_class[trait])]
    return score


def exchange(cars: pd.DataFrame, traits: pd.DataFrame, strata: np.ndarray, factors: Factors, rng: np.random.Generator, *,
             rounds: int = 40) -> tuple[np.ndarray, dict]:
    """Let the cars of each stratum change places by the factors.

    ``cars`` has the columns of :func:`car_codes`, ``traits`` those of ``TRAIT_CLASSES`` for the place at the same row, and
    ``strata`` an integer per row; the index of the frames is not used. All given cars may move. The result depends on the
    order of the rows and the state of ``rng`` only.

    Returns ``place``, the row of the car that stands at each row afterwards, and a report for JSON: ``cars``;
    ``moved_share``, the share of cars that stand at another row than before; ``accepted_last_round``, the share of the
    offered pairs that changed places in the last round (0 without any pair); ``alone_in_stratum``, the number of cars
    without a partner, which cannot move.
    """
    strata, number = np.asarray(strata), len(cars)
    if len(traits) != number or strata.shape != (number,):
        raise ValueError(f"One place and one stratum per car needed: {number} cars, {len(traits)} places, {strata.size} strata")
    if not np.issubdtype(strata.dtype, np.integer):
        raise ValueError(f"The strata have to be integer numbers, got {strata.dtype}")
    if rounds < 1:
        raise ValueError(f"The number of rounds has to be at least 1, got {rounds}")
    car_class, trait_class = _combined_classes(cars, CAR_CLASSES), _combined_classes(traits, TRAIT_CLASSES)
    score = _score_table(factors)

    _, stratum, size = np.unique(strata, return_inverse=True, return_counts=True)
    # Sorted by stratum, the first, third, ... position of each stratum meets the next one. Counting inside the stratum keeps
    # small strata from being split by the border to the one before; the random order decides who is left over in an odd one.
    rank = np.arange(number) - np.repeat(np.cumsum(size) - size, size)
    first = np.flatnonzero((rank % 2 == 0) & (rank + 1 < np.repeat(size, size)))

    place = np.arange(number)
    accepted = np.zeros(0, dtype=bool)
    for _ in range(rounds):
        order = np.lexsort((rng.random(number), stratum))
        x, y = order[first], order[first + 1]
        car_x, car_y = car_class[place[x]], car_class[place[y]]
        place_x, place_y = trait_class[x], trait_class[y]
        gain = score[car_y, place_x] + score[car_x, place_y] - score[car_x, place_x] - score[car_y, place_y]
        accepted = rng.random(len(x)) < np.exp(np.minimum(gain, 0.0))
        x, y = x[accepted], y[accepted]
        place[x], place[y] = place[y], place[x]

    return place, {"cars": number,
                   "moved_share": float((place != np.arange(number)).mean()) if number else 0.0,
                   "accepted_last_round": float(accepted.mean()) if len(accepted) else 0.0,
                   "alone_in_stratum": int((size == 1).sum())}


def private_owners_by_day(cars: pd.DataFrame, persons: pd.DataFrame, day_km: pd.Series) -> tuple[pd.DataFrame, dict]:
    """Give the private cars of a household to its licensed adults with the longest day, and name each owner's main car.

    ``cars``: ``household_id``, ``car_slot``, ``holder_type``, ``segment`` and today's ``owner_id``; ``persons``:
    ``household_id``, ``person_id``, ``age``, ``has_license``; ``day_km``: distance of the day in km by ``person_id``.
    Returns ``owner_id`` and ``is_main`` per car, with the index and the order of ``cars``, and the report. The result does
    not depend on the order of the rows, and no input is changed.

    A car with the holder ``company`` keeps its owner. Every other holder (``private`` and ``other``) is handled like a
    private car. These go round the licensed adults without a company car, or round all licensed adults if each has one:
    the longest day first, then the oldest, then ``person_id``; cars that are no motorhome first, then by ``car_slot``.
    ASSUMPTION: the member who travels farthest on the day has the first car of the household. A household without a
    licensed adult keeps its owners. ``is_main`` is true for one car per owner: a company car if there is one, then the
    same order of cars.

    The report counts ``changed_owners`` (cars), ``households_without_licensed_adult`` (households with a car) and
    ``adults_without_day`` (licensed adults of those households without a value in ``day_km``, who count as 0 km).
    """
    for name, frame, columns in (("cars", cars, ("household_id", "car_slot", "holder_type", "segment", "owner_id")),
                                 ("persons", persons, ("household_id", "person_id"))):
        missing = [column for column in columns if column not in frame or frame[column].isna().any()]
        if missing:
            raise ValueError(f"The {name} need the columns {', '.join(columns)} without gaps; unusable: {', '.join(missing)}")
    for name, repeated in (("household car slot", cars.duplicated(["household_id", "car_slot"])),
                           ("person_id of the persons", persons["person_id"].duplicated()),
                           ("person_id of day_km", day_km.index.duplicated())):
        if repeated.any():
            raise ValueError(f"Every {name} may occur once, {int(repeated.sum())} are repeated")
    unknown = ~cars["household_id"].isin(persons["household_id"])
    if unknown.any():
        raise ValueError(f"{int(unknown.sum())} car(s) belong to households without persons, e.g. "
                         f"{cars['household_id'][unknown].head(3).tolist()}")

    # Licensed adults as in ``cars.household._assign_owners``.
    able = (persons["has_license"].fillna(False) & (persons["age"] >= ADULT_AGE)).fillna(False).to_numpy(dtype=bool)
    adults = persons.loc[able & persons["household_id"].isin(cars["household_id"]).to_numpy(),
                         ["household_id", "person_id", "age"]]
    days = day_km.reindex(adults["person_id"]).to_numpy(dtype=float, na_value=np.nan)
    without_day = np.isnan(days)
    adults = adults.assign(day_km=np.where(without_day, 0.0, days)).sort_values(
        ["household_id", "day_km", "age", "person_id"], ascending=[True, False, False, True])

    slots = pd.DataFrame({
        "household_id": cars["household_id"].to_numpy(), "car_slot": cars["car_slot"].to_numpy(),
        "owner_id": cars["owner_id"].to_numpy(), "row": np.arange(len(cars)),
        "company": cars["holder_type"].eq("company").to_numpy(dtype=bool),
        "motorhome": cars["segment"].eq(MOTORHOME_SEGMENT).to_numpy(dtype=bool)})
    has_company_car = adults["person_id"].isin(slots.loc[slots["company"], "owner_id"])
    all_have_one = ~adults["household_id"].isin(adults.loc[~has_company_car, "household_id"])
    takers = adults.loc[~has_company_car | all_have_one, ["household_id", "person_id"]]
    takers = takers.assign(turn=takers.groupby("household_id").cumcount())
    number_of_takers = takers.groupby("household_id").size()

    private = slots.loc[~slots["company"] & slots["household_id"].isin(number_of_takers.index)].sort_values(
        ["household_id", "motorhome", "car_slot"])
    turn = private.groupby("household_id").cumcount() % private["household_id"].map(number_of_takers)
    new = private[["household_id", "row"]].assign(turn=turn).merge(takers, on=["household_id", "turn"], how="left",
                                                                   validate="many_to_one")
    owners = cars["owner_id"].to_numpy(copy=True)
    owners[new["row"].to_numpy()] = new["person_id"].to_numpy()

    by_owner = slots.assign(owner_id=owners, private=~slots["company"]).sort_values(
        ["owner_id", "private", "motorhome", "household_id", "car_slot"])
    is_main = np.empty(len(cars), dtype=bool)
    is_main[by_owner["row"].to_numpy()] = ~by_owner["owner_id"].duplicated().to_numpy()

    households = cars["household_id"].nunique()
    report = {"changed_owners": int((owners != cars["owner_id"].to_numpy()).sum()),
              "households_without_licensed_adult": int(households - adults["household_id"].nunique()),
              "adults_without_day": int(without_day.sum())}
    log_fallback_rate(logger, "vehicles.car_matching.owner_households", report["households_without_licensed_adult"],
                      households, what="households with a car and no licensed adult keep their owners")
    log_fallback_rate(logger, "vehicles.car_matching.owner_days", report["adults_without_day"], len(adults),
                      what="licensed adults without a distance of the day count as 0 km")
    return pd.DataFrame({"owner_id": owners, "is_main": is_main}, index=cars.index), report
