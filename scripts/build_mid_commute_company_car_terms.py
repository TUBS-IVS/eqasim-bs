"""Estimate how a far way to work changes the odds of a company car, from MiD 2023 (#917).

The rule for the cars of residents comes from SrV 2023 (``scripts/build_srv_company_car_rule.py``), a survey of the region,
where few people drive 75 km or more to work. About half of the commuters from outside the region do. This script estimates
the term for them from the national survey: ``logit q = intercept + status + length``. One row is the first trip of a person
from home to the workplace on a weekday, as the driver of a car of the household whose holder is private or company. The
weight is the car weight ``A_GEW``, as in ``mid2023_holder.csv``. Households are the clusters of every standard error, fold
and bootstrap draw.

The model reads ``length_from_km`` and ``terms.length`` and adds the term to the rule of the region. ASSUMPTIONS, each with
its evidence in the file:

* The term holds in the region. ``region.length`` is what SrV gives on its own. SrV names the cars of a household, but not
  the one driven to work, so its counterpart in MiD is ``sensitivity.all_household_cars``.
* The term of the car driven to work fits to a rule for all cars of a household. On nearer ways both kinds have about the same
  odds in MiD (``terms.intercept`` and the intercept of ``sensitivity.all_household_cars``).
* The far ways that SrV has are part of the rule of the region already and count twice. ``region.group_change`` is what the
  workplace groups of that rule would change if the term were a fixed part of its fit.
* One limit. The share of MiD rises from 40 km on (``shape``), that of the region does not before 75 km (``region.shape``), so
  up to there the rule of the region stays as it is. 75 km is the highest limit, in steps of 5 km, above which MiD has
  ``MIN_EFFECTIVE_HH`` effective households. It was chosen with the data in view, which the standard errors do not contain.

The term is likely, its size uncertain: the few households above the limit have very different weights (``sensitivity``),
and the holdout supports the term without the weights but not with them.

Lengths are one way by road. ``wegkm_imp`` of MiD is the stated length times 0.95 (seen in the data: most values are whole
kilometres after a division by 0.95). For SrV it is the length the survey routed, else the stated one.

Both surveys are restricted: the file holds aggregates only. A share without the support that ``company_share`` asks for
raises, and so does a count of 1 to 29 in the audit. The number of cars of a class is left out: less the households it would
give those with several commuters.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
from braunschweig.popsim.trips import HOME_W_ZWECK, WEEKDAY_DIARY_KERNWO, rbw_leg_mask
from braunschweig.synthesis.vehicles.holder import MIN_EFFECTIVE_HH
from scripts import build_srv_company_car_rule as residents
from scripts.build_mid_antrieb_by_status import OEK_STATUS_MAP
from scripts.build_mid_holder import DEFAULT_MID, SEED, _json, _source, _validate
from scripts.build_srv_company_car_rule import _design, _fit, company_share

RELEASE = "MiD 2023 B1 v1.1"
DATA = REPO / "eqasim-data/data"
TERMS_FILE = "mid2023_company_car_commute_terms.json"

#: ``W_ZWECK``: reaching the own workplace. 2 is a business trip and does not count.
WORKPLACE_PURPOSE = 1
#: ``W_SO1``: the first trip of the day starts at home.
STARTS_AT_HOME = 1
#: ``pkw_fmf``: driver of the car.
CAR_DRIVER = 1
#: ``W_WAUTO``: the household car (``A_ID``) of the trip, and the code of any other vehicle.
HOUSEHOLD_CARS, OTHER_VEHICLE = (1, 2, 3), 4
#: ``A_HALTER`` of the cars of the rule.
HOLDERS = {1: "private", 2: "company"}

#: The workplace groups of a household with a trip to the own workplace.
WORK_GROUPS = (*residents.TOWNS.values(), "other")
#: Lower limit of every length class in km. The first class has the log odds 0.
LENGTH_FROM_KM = {"under_75_km": 0, "from_75_km": 75}
#: Other limits: one more at 40 km, and MiD's own length classes (its class from 100 km lacks the support).
OTHER_LIMITS = {"limits_40_and_75_km": {"under_40_km": 0, "from_40_km": 40, "from_75_km": 75},
                "limits_20_and_50_km": {"under_20_km": 0, "from_20_km": 20, "from_50_km": 50}}
#: Lower limits of the finer classes of ``shape``, and of the region, which has fewer far ways.
SHAPE_FROM_KM, REGION_SHAPE_FROM_KM = (0, 5, 10, 20, 30, 40, 50, 75), (0, 40, 75)
#: Nested rules: the length is compared with the status alone.
RULES = {"status": ("status",), "length": ("status", "length")}

TRIP_COLUMNS = ["HP_ID", "H_ID", "W_ID", "W_GEW", "W_RBW", "kernwo", "W_SO1", "W_ZWECK", "wegkm_imp", "pkw_fmf", "W_WAUTO",
                "oek_status"]
CAR_COLUMNS = ["H_ID", "A_ID", "A_GEW", "A_HALTER"]
SRV_LENGTH_COLUMNS = ("GIS_LAENGE", "GIS_LAENGE_GUELTIG", "V_LAENGE")
LOG = logging.getLogger("build_mid_commute_company_car_terms")


# ------------------------------------------------------------------------------------------------ MiD


def drives_to_work(trips: pd.DataFrame) -> pd.DataFrame:
    """The trips to the workplace as the driver of a car, in trip order, with ``from_home`` and ``weekday``.

    ``weekday`` marks the diary days that the in-commuters' donors come from (``WEEKDAY_DIARY_KERNWO``). A trip starts at
    home if it is the first one of the day and does so, or if the trip before it went home.
    """
    if trips[["HP_ID", "W_ID"]].isna().any().any() or trips.duplicated(["HP_ID", "W_ID"]).any():
        raise ValueError("MiD: missing or duplicate trip keys")
    trips = trips.sort_values(["HP_ID", "W_ID"])
    first = ~trips["HP_ID"].duplicated()
    came_home = trips.groupby("HP_ID")["W_ZWECK"].shift().isin(HOME_W_ZWECK)
    trips = trips.assign(from_home=trips["W_SO1"].eq(STARTS_AT_HOME).where(first, came_home),
                         weekday=trips["kernwo"].isin(WEEKDAY_DIARY_KERNWO))
    return trips[trips["W_ZWECK"].eq(WORKPLACE_PURPOSE) & trips["pkw_fmf"].eq(CAR_DRIVER) & ~rbw_leg_mask(trips)]


def commute_cars(drives: pd.DataFrame, cars: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """The car of the first trip per person: ``hh``, ``weight``, ``trip_weight``, ``company``, ``status``, ``km``.

    ``drives``: rows of :func:`drives_to_work`. A person is left out if the trip names no car of the household, if the
    holder of that car is not known to be private or company, or if the economic status is unknown. The audit counts them.
    """
    _validate(cars, ["H_ID", "A_ID"], "A_GEW")
    persons = drives.drop_duplicates("HP_ID")
    if not (np.isfinite(persons["wegkm_imp"]) & (persons["wegkm_imp"] > 0)).all():
        raise ValueError("MiD: a trip to work without a positive length wegkm_imp")
    named = persons[persons["W_WAUTO"].isin(HOUSEHOLD_CARS)].merge(
        cars, how="left", left_on=["H_ID", "W_WAUTO"], right_on=["H_ID", "A_ID"], validate="many_to_one")
    if named["A_HALTER"].isna().any():
        raise ValueError(f"MiD: {named['A_HALTER'].isna().sum()} trip(s) in a household car that the car file does not have")
    status = named["oek_status"].map(OEK_STATUS_MAP)
    usable = named["A_HALTER"].isin(HOLDERS) & status.notna()
    result = pd.DataFrame({
        "hh": named["H_ID"], "weight": named["A_GEW"], "trip_weight": named["W_GEW"],
        "company": named["A_HALTER"].map(HOLDERS).eq("company").astype(int), "status": status,
        "km": named["wegkm_imp"]})[usable].reset_index(drop=True)
    other_vehicle = int(persons["W_WAUTO"].eq(OTHER_VEHICLE).sum())
    audit = {"persons": len(persons), "other_vehicle": other_vehicle,
             "car_not_asked_or_not_answered": len(persons) - other_vehicle - len(named),
             "household_car": len(named), "without_private_or_company_holder_or_status": len(named) - len(result),
             "retained": len(result)}
    LOG.info("persons who drive to work %d: in a named household car %d (%.1f%%), with holder and status %d (%.1f%%)",
             len(persons), len(named), 100 * len(named) / len(persons), len(result), 100 * len(result) / len(persons))
    return result, audit


def all_household_cars(commutes: pd.DataFrame, cars: pd.DataFrame) -> pd.DataFrame:
    """Every private and company car of the households of ``commutes``, with the status and the longest way to work there.

    This is what SrV knows of a household: its cars, but not which one was driven to work.
    """
    households = commutes.groupby("hh").agg(status=("status", "first"), km=("km", "max"))
    known = cars[cars["H_ID"].isin(households.index) & cars["A_HALTER"].isin(HOLDERS)]
    return pd.DataFrame({"hh": known["H_ID"], "weight": known["A_GEW"], "company": known["A_HALTER"].map(HOLDERS).eq(
        "company").astype(int)}).join(households, on="hh").reset_index(drop=True)


# ------------------------------------------------------------------------------------------------ length classes and terms


def with_length(cars: pd.DataFrame, limits: dict) -> pd.DataFrame:
    """The cars with ``length``, the class of ``limits`` (name and lower limit in km) their way to work belongs to."""
    position = np.searchsorted(list(limits.values()), cars["km"], side="right") - 1
    return cars.assign(length=np.array(list(limits), dtype=object)[position])


def _reference(limits: dict) -> dict:
    """The category with the log odds 0, by term."""
    return {**residents.REFERENCE, "length": next(iter(limits))}


def terms_and_errors(cars: pd.DataFrame, limits: dict, keys=RULES["length"]) -> tuple[dict, dict]:
    """The log odds of a company car and their standard errors, with households as clusters (sandwich estimator).

    Both hold ``intercept``, ``status`` and ``length``; the reference categories have 0. ``keys`` are the terms of the fit.
    """
    cars = with_length(cars, limits)
    design, names = _design(cars, keys, _reference(limits))
    company = cars["company"].to_numpy(dtype=float)
    weight = cars["weight"].to_numpy(dtype=float) / cars["weight"].mean()
    beta = _fit(design, names, company, weight)
    q = expit(design @ beta)
    bread = np.linalg.inv((design * (weight * q * (1 - q))[:, None]).T @ design)
    score = pd.DataFrame(design * (weight * (company - q))[:, None]).groupby(cars["hh"].to_numpy()).sum().to_numpy()
    covariance = bread @ (score.T @ score) @ bread * len(score) / (len(score) - 1)

    def block(values):
        found = {name: round(float(value), 6) for name, value in zip(names, values)}
        return {"intercept": found["intercept", None],
                "status": {name: found.get(("status", name), 0.0) for name in OEK_STATUS_MAP.values()},
                "length": {name: found.get(("length", name), 0.0) for name in limits}}

    return block(beta), block(np.sqrt(np.diag(covariance)))


def support(cars: pd.DataFrame, cell: str) -> dict:
    """``company_share`` without the number of cars (see the module docstring)."""
    return {name: value for name, value in company_share(cars, cell).items() if name != "n_cars"}


def shape(cars: pd.DataFrame, limits) -> list:
    """The share of company cars from each of the ``limits`` in km to the next."""
    cars = with_length(cars, {low: low for low in limits})
    return [{"from_km": low, **support(cars[cars["length"] == low], f"from {low} km")} for low in limits]


def sensitivity(variants: dict) -> dict:
    """The intercept, the terms of the length, their standard errors and the effective households for other cars or limits.

    Without weights the effective households would give the households with several commuters, so they are left out.
    """
    result = {}
    for name, (cars, limits) in variants.items():
        terms, errors = terms_and_errors(cars, limits)
        result[name] = {"length_from_km": limits, "intercept": terms["intercept"], "length": terms["length"],
                        "standard_errors": errors["length"]}
        if cars["weight"].nunique() > 1:
            by_household = with_length(cars, limits).groupby(["length", "hh"])["weight"].sum().groupby(level="length")
            effective = by_household.sum() ** 2 / by_household.agg(lambda weight: weight.pow(2).sum())
            result[name]["n_eff_hh"] = {category: round(float(effective[category]), 1) for category in limits}
    return result


# ------------------------------------------------------------------------------------------------ SrV


def regional_cars(srv_path: Path) -> tuple[pd.DataFrame, dict]:
    """The cars of the rule for residents with ``km``, and the audit.

    ``km`` is the longest way of the household to a workplace in the town of its group, 0 without a trip to work on the
    survey day. The cars of a household whose way has no length are left out and counted.
    """
    households, persons, trips = residents.read_survey(srv_path, SRV_LENGTH_COLUMNS)
    cars, _ = residents.rule_cars(households, persons, trips)
    routed = trips["GIS_LAENGE"].where(trips["GIS_LAENGE_GUELTIG"] > 0)
    work = residents._own_workplace_trips(trips).assign(km=routed.fillna(trips["V_LAENGE"].where(trips["V_LAENGE"] > 0)))
    cars = cars.join(work.groupby(["HHNR", "group"])["km"].max(), on=["hh", "group"])
    commutes = cars["group"].isin(WORK_GROUPS)
    unknown = commutes & cars["km"].isna()
    audit = {"trips_to_the_own_workplace": len(work), "with_a_routed_length": int(routed[work.index].notna().sum()),
             "with_a_stated_length_only": int((routed[work.index].isna() & work["km"].notna()).sum()),
             "cars_of_the_residents_rule": len(cars), "cars_without_a_length_of_the_way": int(unknown.sum())}
    LOG.info("SrV: %s", audit)
    return cars.assign(km=cars["km"].where(commutes, 0.0))[~unknown].reset_index(drop=True), audit


def regional_check(cars: pd.DataFrame, length: dict) -> dict:
    """The term of the length that the region gives on its own, and what ``length`` changes in the groups of its rule.

    ``cars``: from :func:`regional_cars`. ``length``: log odds per class of ``LENGTH_FROM_KM``, a fixed offset of a fit of the
    regional rule. The group terms include the intercept, as the level a commuter gets.
    """
    keys = residents.RULES["home_district"]
    terms, errors = terms_and_errors(cars, LENGTH_FROM_KM, (*keys, "length"))
    offset = with_length(cars, LENGTH_FROM_KM)["length"].map(length).to_numpy(dtype=float)
    without, given = (residents.centre_home_district(residents.fit_terms(cars, keys, known), cars) for known in (0.0, offset))
    change = {name: given["intercept"] + given["group"][name] - without["intercept"] - without["group"][name]
              for name in WORK_GROUPS}
    return {"length": terms["length"], "standard_errors": errors["length"],
            "group_change": {name: round(float(value), 6) for name, value in change.items()},
            "shape": shape(cars[cars["group"].isin(WORK_GROUPS)], REGION_SHAPE_FROM_KM)}


# ------------------------------------------------------------------------------------------------ the file


def build(mid_path: Path, srv_path: Path, out_dir: Path) -> Path:
    """Read the MiD files of ``mid_path`` and the SrV files of ``srv_path`` and write the terms into ``out_dir``."""
    sha256 = {name: _source(folder / name, release) for folder, release, names in (
        (mid_path, RELEASE, ("MiD2023_Wege.csv", "MiD2023_Autos.csv")),
        (srv_path, residents.RELEASE, ("SrV2023_Haushalte.csv", "SrV2023_Personen.csv", "SrV2023_Wege.csv"))) for name in names}
    drives = drives_to_work(pd.read_csv(mid_path / "MiD2023_Wege.csv", usecols=TRIP_COLUMNS))
    survey_cars = pd.read_csv(mid_path / "MiD2023_Autos.csv", usecols=CAR_COLUMNS)
    cars, home_to_work = commute_cars(drives[drives["from_home"] & drives["weekday"]], survey_cars)
    region, regional_audit = regional_cars(srv_path)
    small = sorted(name for audit in (home_to_work, regional_audit) for name, count in audit.items()
                   if 0 < count < MIN_EFFECTIVE_HH)
    if small:
        raise ValueError(f"the audit has counts below {MIN_EFFECTIVE_HH}: {small}")

    classed, reference = with_length(cars, LENGTH_FROM_KM), _reference(LENGTH_FROM_KM)
    margins = {key: [{key: category, **support(classed[classed[key] == category], f"{key} {category}")}
                     for category in categories]
               for key, categories in (("length", LENGTH_FROM_KM), ("status", OEK_STATUS_MAP.values()))}
    terms, errors = terms_and_errors(cars, LENGTH_FROM_KM)
    result = {
        "length_from_km": LENGTH_FROM_KM,
        "terms": terms,
        "standard_errors": errors,
        "margins": margins,
        "holdout": {"weight": residents.holdout(classed, RULES, reference),
                    "no_weight": residents.holdout(classed.assign(weight=1.0), RULES, reference)},
        "shape": shape(cars, SHAPE_FROM_KM),
        "sensitivity": sensitivity({
            "trip_weight": (cars.assign(weight=cars["trip_weight"]), LENGTH_FROM_KM),
            "no_weight": (cars.assign(weight=1.0), LENGTH_FROM_KM),
            "any_start": (commute_cars(drives[drives["weekday"]], survey_cars)[0], LENGTH_FROM_KM),
            "every_day": (commute_cars(drives[drives["from_home"]], survey_cars)[0], LENGTH_FROM_KM),
            "all_household_cars": (all_household_cars(cars, survey_cars), LENGTH_FROM_KM),
            **{name: (cars, limits) for name, limits in OTHER_LIMITS.items()}}),
        "region": regional_check(region, terms["length"]),
        "audit": {"release": RELEASE, "region_release": residents.RELEASE,
                  "script": "scripts/build_mid_commute_company_car_terms.py", "sha256": sha256, "weight": "A_GEW",
                  "region_weight": "GEWICHT_HH_ZENSUS", "seed": SEED, "weekday_codes": WEEKDAY_DIARY_KERNWO,
                  "home_to_work": home_to_work, "region": regional_audit},
    }
    LOG.info("terms %s", _json({key: result[key] for key in ("terms", "standard_errors", "margins", "holdout", "region")}))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / TERMS_FILE
    path.write_text(_json(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID, help="folder of MiD2023_Wege.csv and MiD2023_Autos.csv")
    parser.add_argument("--srv-path", type=Path, default=DATA / "braunschweig/srv/srv2023_raw",
                        help="folder of the SrV 2023 household, person and trip files")
    parser.add_argument("--out-dir", type=Path, default=DATA / KBA_SUBDIR)
    args = parser.parse_args()
    LOG.info("wrote %s", build(args.mid_path, args.srv_path, args.out_dir))
