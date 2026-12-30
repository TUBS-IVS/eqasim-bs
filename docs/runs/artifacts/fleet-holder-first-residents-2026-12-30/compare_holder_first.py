"""Compare the arms of ``replay_household_stage.py`` with the checks of the design (#910). Writes aggregates only.

``summary.json`` has one row per condition: ``check`` (number in the design, "Checks, fixed before any run"), ``item``,
``value``, ``limit``, ``passed``. A value passes if it is at most its limit. Each check has a table ``check_<n>_*.csv``. The
``report_*.csv`` have no pass mark. ``--checks-only`` leaves them out.

The checks recompute the workplace group, the coverage, the candidates and the shares from the vehicles and the stored persons
and register, not from the report of the stage. From the report come only the expected share of check 2 and the two counts of
check 8, which the vehicles do not show: cars drawn without a series of the listed marques, and cars drawn with one that the
matching to ages gave to all marques, because these series have no registered cars of their age. No car is in both. Company shares are among private and company cars, as in the
survey. Household cars are the vehicles that are no routing ``default_car``.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import math
from pathlib import Path
import pickle
import sys

import numpy as np
import pandas as pd

LOG = logging.getLogger("compare_holder_first")

ARMS = ("main", "off", "on_no_marques", "on")
DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
#: Limits of the design, in percentage points. Check 3 has max(2 standard errors, 1 point).
LEVEL_TOLERANCE = 1e-9
MARGIN_POINTS, PRIVATE_BEV_POINTS, SEGMENT_POINTS = 1.0, 0.5, 1.0
COMPANY_DRIVE_POINTS = {"bev": 1.5, "phev": 1.5, "petrol": 2.5, "diesel": 2.5}
#: Marques with fewer cars or a smaller share of the cars of a district and holder than this are one row.
MIN_MARQUE_CARS, MIN_MARQUE_SHARE = 30, 0.01
#: Bounds of the design for cars driven to the own workplace that are company cars, in percent.
DRIVEN_TO_WORK = {"wob": (13, 17), "bs": (9, 12), "sz": (4, 6)}
KBA = "braunschweig/kba/derived"
EARLIER_REPLAY = (Path(__file__).resolve().parents[1]
                  / "fleet-household-margins-residents-2026-12-23/replay_household_fleet_margins.py")


# ------------------------------------------------------------------------------------------------ inputs


def load_arm(folder: Path) -> dict:
    vehicles = pd.read_pickle(folder / "vehicles.pkl")
    cars = vehicles[vehicles["type_id"].ne("default_car")].copy()
    cars["household_id"] = cars["household_id"].astype("int64")
    cars["owner_id"] = cars["owner_id"].astype("int64")
    # The stage keeps the order of the household car slots.
    cars["slot"] = cars.groupby("household_id", sort=False).cumcount()
    return dict(vehicles=vehicles, types=pd.read_pickle(folder / "types.pkl"), cars=cars.reset_index(drop=True),
                report=json.loads((folder / "household_report.json").read_text(encoding="utf-8")),
                meta=json.loads((folder / "arm_meta.json").read_text(encoding="utf-8")))


def stored(cache: Path, stage: str):
    files = sorted(cache.glob(f"{stage}__*.p"))
    if len(files) != 1:
        raise ValueError(f"Expected one stored result of {stage}, found {len(files)}")
    with files[0].open("rb") as handle:
        return pickle.load(handle)


def references(data_path: Path) -> dict:
    """The committed tables behind the limits."""
    folder = data_path / KBA
    read = {name: pd.read_csv(folder / f"kba_kreis_fuel_{name}.csv", dtype={"kreis_ags5": str}).set_index("kreis_ags5")
            for name in ("private", "household")}
    company = (read["household"][DRIVE_TYPES] - read["private"][DRIVE_TYPES]).loc[DISTRICTS]
    rule = json.loads((folder / "srv2023_company_car_rule.json").read_text(encoding="utf-8"))
    survey = json.loads((folder / "srv2023_holder.json").read_text(encoding="utf-8"))
    sites = pd.read_csv(folder / "fleet_site_marques.csv", comment="#")
    regional = pd.read_csv(folder / "mid2023_regional_district_cars.csv", comment="#", dtype={"kreis_ags5": str})
    return dict(private_bev=read["private"]["bev_share"].loc[DISTRICTS], company=company.div(company.sum(axis=1), axis=0),
                rule=rule, survey=survey, sites={s: m.split("|") for s, m in zip(sites.site_id, sites.marques)},
                mid=regional.set_index("kreis_ags5"))


def workplace_classes(persons: pd.DataFrame, register: pd.DataFrame, rule: dict) -> tuple[pd.Series, pd.Series]:
    """Class per person and group per household by the definition of the survey, written apart from the stage."""
    residents = register[register["residence_group"].eq("resident")].set_index("person_id")
    own = residents["work_day_trip"].eq("own_workplace").reindex(persons["person_id"]).to_numpy(dtype=bool)
    zone = residents["work_regular_zone_id"].reindex(persons["person_id"]).astype(object).fillna("").astype(str)
    zone = zone.str.replace("EXT", "", regex=False)
    town = zone.where(~zone.str.len().isin([7, 11]), "0" + zone).str[:5].map(rule["definition"]["towns"]).fillna("other")
    classes = np.where(own, town, np.where(persons["employed"].to_numpy(dtype=bool), "no_trip", "none"))
    order = {name: place for place, name in enumerate(rule["definition"]["group_order"])}
    first = pd.Series(classes).map(order).groupby(persons["household_id"].to_numpy()).min()
    return (pd.Series(classes, index=persons["person_id"].to_numpy()),
            first.map({place: name for name, place in order.items()}))


def covered_homes(homes: pd.DataFrame, survey: dict) -> pd.Series:
    """Whether the home municipality of a household is in the coverage of SrV 2023; AGS-8 from the 12-digit ARS."""
    ars = homes["commune_id"].astype(str)
    return pd.Series((ars.str[:5] + ars.str[9:12]).isin(survey["coverage"]).to_numpy(), index=homes["household_id"])


# ------------------------------------------------------------------------------------------------ helpers


def same_frames(left: pd.DataFrame, right: pd.DataFrame) -> dict:
    if list(left.columns) != list(right.columns) or len(left) != len(right):
        return dict(rows=[len(left), len(right)], columns_only_in_one=sorted(set(left.columns) ^ set(right.columns)),
                    columns_differing=None, equal=False)
    differing = [name for name in left.columns if not left[name].equals(right[name])]
    return dict(rows=len(left), columns=len(left.columns), columns_differing=differing, equal=bool(left.equals(right)))


def company_share(cars: pd.DataFrame) -> float:
    counted = cars["holder_type"].isin(["private", "company"])
    return float(cars.loc[counted, "holder_type"].eq("company").mean()) if counted.any() else math.nan


def percent(cars: pd.DataFrame, column: str, categories) -> pd.Series:
    return 100 * cars[column].value_counts(normalize=True).reindex(categories, fill_value=0.0)


class Checks:
    def __init__(self, out: Path):
        self.out, self.rows = out, []

    def add(self, check: int, item: str, value, limit, passed=None) -> None:
        passed = bool(value <= limit) if passed is None else bool(passed)
        self.rows.append(dict(check=check, item=item, value=value, limit=limit, passed=passed))
        LOG.log(logging.INFO if passed else logging.ERROR, "[check %d] %s: %s (limit %s) %s", check, item, value, limit,
                "passed" if passed else "FAILED")

    def table(self, name: str, rows) -> None:
        pd.DataFrame(rows).to_csv(self.out / name, index=False, lineterminator="\n", float_format="%.5g")


# ------------------------------------------------------------------------------------------------ the nine checks


def check_off_equals_main(checks: Checks, arms: dict) -> None:
    rows = []
    for what in ("vehicles", "types"):
        result = same_frames(arms["main"][what], arms["off"][what])
        rows.append(dict(what=what, **{key: json.dumps(value) for key, value in result.items()}))
        checks.add(1, f"off equals main: {what}, unequal frames", int(not result["equal"]), 0)
    stages = [arms[name]["meta"]["requested_stages"] for name in ("main", "off")]
    rows.append(dict(what="requested_stages", equal=json.dumps(stages[0] == stages[1])))
    checks.add(1, "off equals main: requested stages that differ", len(set(stages[0]) ^ set(stages[1])), 0)
    before, after = arms["main"]["report"], arms["off"]["report"]
    rows.append(dict(what="household_report.json", equal=json.dumps(before == after)))
    checks.table("check_1_off_equals_main.csv", rows)


def check_level(checks: Checks, cars: pd.DataFrame, report: dict, rule: dict) -> None:
    target, level = rule["level_target"]["share"], report["holder_first"]["draw"]["level"]
    counted = cars[cars["covered"] & cars["holder_type"].ne("other")]
    share, error = company_share(counted), math.sqrt(target * (1 - target) / len(counted))
    checks.add(2, "expected company share minus survey level", abs(level["expected_share_covered"] - target), LEVEL_TOLERANCE)
    checks.add(2, "sampled company share minus survey level, points", 100 * abs(share - target), 300 * error)
    checks.table("check_2_level.csv", [dict(
        survey_pct=100 * target, survey_se_points=100 * rule["level_target"]["se"], expected_pct=100 * level["expected_share_covered"],
        sampled_pct=100 * share, binomial_se_points=100 * error, cars=len(counted), log_odds_shift=level["shift"])])


def check_margins(checks: Checks, cars: pd.DataFrame, rule: dict) -> None:
    rows = []
    for key, column in (("group", "work_group"), ("home_district", "kreis_ags5")):
        for survey in rule["margins"][key]:
            part = cars[cars["covered"] & cars[column].eq(survey[key])]
            model, limit = 100 * company_share(part), max(200 * survey["se"], MARGIN_POINTS)
            difference = model - 100 * survey["share"]
            rows.append(dict(margin=key, category=survey[key], cars=len(part), model_pct=model, survey_pct=100 * survey["share"],
                             survey_se_points=100 * survey["se"], difference_points=difference, limit_points=limit,
                             all_homes_pct=100 * company_share(cars[cars[column].eq(survey[key])])))
            checks.add(3, f"{key} {survey[key]}: model minus survey, points", abs(difference), limit)
    checks.table("check_3_company_share_by_group_and_home.csv", rows)


def check_private_bev(checks: Checks, arms: dict, register: pd.Series) -> None:
    rows = []
    for name, arm in arms.items():
        for code in DISTRICTS:
            private = arm["cars"][arm["cars"]["kreis_ags5"].eq(code) & arm["cars"]["holder_type"].eq("private")]
            model = 100 * private["powertrain"].eq("bev").mean()
            rows.append(dict(arm=name, kreis_ags5=code, private_cars=len(private), model_pct=model,
                             register_pct=100 * register[code], difference_points=model - 100 * register[code]))
            if name == "on":
                checks.add(4, f"{code}: private battery-electric share minus register, points",
                           abs(rows[-1]["difference_points"]), PRIVATE_BEV_POINTS)
    checks.table("check_4_private_bev_by_district.csv", rows)


def check_company_drive_types(checks: Checks, arms: dict, company: pd.DataFrame) -> None:
    rows = []
    for name, arm in arms.items():
        for code in DISTRICTS:
            cars = arm["cars"][arm["cars"]["kreis_ags5"].eq(code) & arm["cars"]["holder_type"].eq("company")]
            for drive, model in percent(cars, "powertrain", DRIVE_TYPES).items():
                difference = model - 100 * company.at[code, drive]
                rows.append(dict(arm=name, kreis_ags5=code, drive_type=drive, company_cars=len(cars), model_pct=model,
                                 company_table_pct=100 * company.at[code, drive], difference_points=difference))
                if name == "on" and drive in COMPANY_DRIVE_POINTS:
                    checks.add(5, f"{code} {drive}: share of company cars minus company table, points", abs(difference),
                               COMPANY_DRIVE_POINTS[drive])
    checks.table("check_5_company_drive_types_by_district.csv", rows)


def check_segments(checks: Checks, arms: dict) -> None:
    names = sorted(set(arms["off"]["cars"]["segment"]) | set(arms["on"]["cars"]["segment"]))
    share = {name: percent(arms[name]["cars"], "segment", names) for name in arms}
    difference = share["on"] - share["off"]
    checks.table("check_6_segments_of_the_region.csv", pd.DataFrame(
        {f"{name}_pct": values for name, values in share.items()} | {"on_minus_off_points": difference}
    ).rename_axis("segment").reset_index())
    for segment, points in difference.abs().items():
        checks.add(6, f"{segment}: share of household cars, on minus off, points", points, SEGMENT_POINTS)


def check_owners(checks: Checks, cars: pd.DataFrame, persons: pd.DataFrame) -> None:
    licensed = persons[persons["has_license"].fillna(False).astype(bool) & persons["age"].ge(18)]
    adults = licensed["person_id"].to_numpy()
    workers = licensed.loc[licensed["employed"].astype(bool), ["person_id", "household_id"]]
    company = cars[cars["holder_type"].eq("company")]
    of_household = company["household_id"].value_counts()
    candidates = company["household_id"].map(workers["household_id"].value_counts()).fillna(0)
    by_worker = company["owner_id"].isin(workers["person_id"])
    enough = candidates.ge(company["household_id"].map(of_household))
    wrong_owner = int((~by_worker & enough).sum())
    unused = company.assign(by_worker=by_worker, candidates=candidates)[~enough & candidates.gt(0)].groupby("household_id")
    # With more company cars than workers every worker has one.
    unused_workers = int((unused["candidates"].first() - unused.apply(
        lambda g: g.loc[g["by_worker"], "owner_id"].nunique())).sum()) if len(unused) else 0
    adults_of = workers["household_id"].value_counts().reindex(of_household.index).fillna(0)
    beyond = (of_household - adults_of)[adults_of.gt(0)].clip(lower=0)
    cars_of = cars["owner_id"].value_counts()
    holders_of_more = company[company["owner_id"].map(cars_of).gt(1)]
    without_car = licensed[~np.isin(adults, cars["owner_id"].to_numpy())]["household_id"].unique()
    while_another_has_none = holders_of_more[holders_of_more["household_id"].isin(without_car)]["owner_id"].nunique()
    driven = cars[cars["owner_main_car"].astype(bool)]
    main_of = driven.set_index("owner_id")["holder_type"]
    company_owners = company["owner_id"].unique()
    checks.add(7, "company cars not with a licensed worker although the household has enough", wrong_owner + unused_workers, 0)
    checks.add(7, "holders of a company car with a further car while a licensed adult has none", int(while_another_has_none), 0)
    checks.add(7, "owners of a company car whose main car is not a company car",
               int((main_of.reindex(company_owners) != "company").sum()), 0)
    checks.add(7, "owners without exactly one main car", int(abs(len(driven) - cars["owner_id"].nunique())
                                                           + driven["owner_id"].duplicated().sum()), 0)
    checks.table("check_7_owners.csv", [
        dict(count="company cars", value=len(company)),
        dict(count="company cars of a licensed employed adult", value=int(by_worker.sum())),
        dict(count="company cars in households without such an adult", value=int(candidates.eq(0).sum())),
        dict(count="company cars beyond the number of such adults", value=int(beyond.sum())),
        dict(count="of these with an owner who is no such adult", value=int((~by_worker & candidates.gt(0)).sum())),
        dict(count="company cars of an owner with a further car", value=len(holders_of_more)),
        dict(count="owners of a company car with a further car", value=holders_of_more["owner_id"].nunique()),
        dict(count="owners of several cars", value=int(cars_of.gt(1).sum())),
        dict(count="company cars that nobody drives", value=int((~company["owner_main_car"].astype(bool)).sum()))])


def check_marques(checks: Checks, arms: dict, site_of: pd.Series, sites: dict) -> None:
    on, without = arms["on"]["cars"], arms["on_no_marques"]["cars"]
    rows, mix, misses, cells_with_series = [], [], 0, 0
    for name, arm in (("off", arms["off"]), ("on_no_marques", arms["on_no_marques"]), ("on", arms["on"])):
        company = arm["cars"][arm["cars"]["holder_type"].eq("company")]
        site = company["owner_id"].map(site_of)
        marque = company["model"].fillna("").str.split(" ").str[0]
        for key, listed in sites.items():
            at_site = site.eq(key)
            within = marque[at_site].isin(listed)
            rows.append(dict(arm=name, site_id=key, company_cars=int(at_site.sum()), of_listed_marques=int(within.sum()),
                             of_listed_marques_pct=100 * within.mean() if at_site.any() else math.nan))
        at_site = site.isin(sites)
        count = marque[at_site].where(marque[at_site].isin({m for names in sites.values() for m in names}), "not listed")
        mix += [dict(arm=name, marque=key, company_cars=int(n), share_pct=100 * n / at_site.sum())
                for key, n in count.value_counts().items()]
        if name == "on":
            within = pd.Series([m in sites[s] for m, s in zip(marque[at_site], site[at_site])], index=marque[at_site].index)
            cells = company.loc[at_site].groupby(["segment", "powertrain"], observed=True).groups
            misses = int((~within).sum())
            # The draw has series of the listed marques for all cars of a segment and drive type or for none.
            cells_with_series = sum(int((~within[index]).sum()) for index in cells.values() if within[index].any())
    counted = arms["on"]["report"]["holder_first"]["draws"]["company"]["model_series"]["cars_without_a_series_of_the_marques"]
    # Reports before this rule of the matching do not have the count.
    for_age = arms["on"]["report"].get("model_age", {}).get("marque_groups", {}).get("to_all_marques_for_their_age", 0)
    checks.add(8, "company cars at a listed site with another marque, beyond the counted cars without a series",
               max(misses - counted - for_age, 0), 0)
    checks.add(8, "such cars in a segment and drive type for which the marques have a series",
               max(cells_with_series - for_age, 0), 0)
    for column in ("segment", "powertrain"):
        checks.add(8, f"cars whose {column} differs between the arms with and without the marque rule",
                   int((on[column].to_numpy() != without[column].to_numpy()).sum()), 0)
    rows.append(dict(arm="on", site_id="counted without a series", company_cars=counted, of_listed_marques=0))
    checks.table("check_8_marques_at_listed_sites.csv", rows)
    checks.table("check_8_marque_mix_at_listed_sites.csv", mix)


def check_repeatable(checks: Checks, on: dict, again: dict, order: pd.DataFrame) -> None:
    rows = []
    for what in ("vehicles", "types"):
        result = same_frames(on[what], again[what])
        rows.append(dict(what=f"same seed: {what}", **{key: json.dumps(value) for key, value in result.items()}))
        checks.add(9, f"same seed: {what}, unequal frames", int(not result["equal"]), 0)
    both = on["cars"][["household_id", "slot", "owner_id", "holder_type"]].merge(
        order.rename(columns={"car_slot": "slot"}), on=["household_id", "slot"], how="outer", suffixes=("", "_order"))
    for column in ("holder_type", "owner_id"):
        differing = int((both[column] != both[f"{column}_order"]).sum())
        rows.append(dict(what=f"rows in another order: {column}", rows=len(both), differing=differing))
        if column == "holder_type":
            checks.add(9, "rows in another order: slots with another holder", differing, 0)
    checks.table("check_9_repeatable.csv", rows)


# ------------------------------------------------------------------------------------------------ tables without a pass mark


def report_company_cars(checks: Checks, arms: dict, reference: dict) -> None:
    households, drives, districts, status = [], [], [], []
    pooled = {row["powertrain"]: row for row in reference["survey"]["targets"]}
    surveyed_status = {row["status"]: row for row in reference["rule"]["margins"]["status"]}
    for name, arm in arms.items():
        cars = arm["cars"]
        for key, found in arm["report"]["holder"]["company_counts"].items():
            source, size = key.split("_")
            for number in ("0", "1", "2"):
                sampled = {str(k): v for k, v in found["sampled"].items()}.get(number, 0)
                if number == "2" and size == "one":
                    continue
                households.append(dict(
                    arm=name, survey=source, cars_of_household=size, company_cars="2 or more" if number == "2" else number,
                    households=found["households"], model_pct=100 * sampled / found["households"],
                    survey_pct=100 * found["observed_share"].get(number, 0.0)))
        for drive in DRIVE_TYPES:
            part, target = cars[cars["covered"] & cars["powertrain"].eq(drive)], pooled.get(drive)
            error = math.sqrt(target["company"] * target["private"] / target["n_eff_hh"]) if target else math.nan
            drives.append(dict(arm=name, drive_type=drive, cars=len(part), model_pct=100 * company_share(part),
                               survey_pct=100 * target["company"] if target else math.nan, survey_se_points=100 * error,
                               all_homes_pct=100 * company_share(cars[cars["powertrain"].eq(drive)])))
        for code in [*DISTRICTS, "region"]:
            part = cars if code == "region" else cars[cars["kreis_ags5"].eq(code)]
            mid = reference["mid"].loc[code] if code in reference["mid"].index else None
            districts.append(dict(
                arm=name, kreis_ags5=code, cars=len(part), company_cars=int(part["holder_type"].eq("company").sum()),
                company_pct=100 * company_share(part), other_holder_pct=100 * part["holder_type"].eq("other").mean(),
                mid_company_pct=mid["company_holder_pct"] if mid is not None else math.nan,
                mid_cars=mid["raw_n"] if mid is not None else math.nan))
        for label, target in surveyed_status.items():
            part = cars[cars["covered"] & cars["economic_status"].eq(label)]
            if len(part):
                status.append(dict(arm=name, economic_status=label, cars=len(part), model_pct=100 * company_share(part),
                                   survey_pct=100 * target["share"], survey_se_points=100 * target["se"]))
    checks.table("report_company_cars_per_household.csv", households)
    checks.table("report_company_share_by_drive_type.csv", drives)
    checks.table("report_company_share_by_district_and_mid.csv", districts)
    checks.table("report_company_share_by_status.csv", status)


def report_driven_to_work(checks: Checks, arms: dict, trips: pd.DataFrame, classes: pd.Series) -> None:
    """Residents who drive a car to the own workplace on the diary day, by town.

    ``main_car``: the car the person drives by the rule of the model (``owner_main_car``; the arms without it have the first
    car). ``survey_bounds``: the two ways the survey was read, which does not name the car: a car of the household at random and
    company cars taken by the commuters first. The survey evaluation is weighted and not limited to one trip per tour.
    """
    drivers = trips.loc[trips["mode"].eq("car") & trips["following_purpose"].eq("work"), "person_id"].drop_duplicates()
    drivers = pd.DataFrame({"person_id": drivers.to_numpy()})
    drivers["town"] = drivers["person_id"].map(classes).to_numpy()
    drivers = drivers[~drivers["town"].isin(["no_trip", "none"])]
    rows = []
    for name, arm in arms.items():
        cars = arm["cars"]
        driven = cars[cars["owner_main_car"].astype(bool)] if "owner_main_car" in cars else cars.drop_duplicates("owner_id")
        holder = drivers["person_id"].map(driven.set_index("owner_id")["holder_type"])
        household = drivers["person_id"].map(arm["household_of"])
        n = household.map(cars["household_id"].value_counts()).fillna(0)
        k = household.map(cars.loc[cars["holder_type"].eq("company"), "household_id"].value_counts()).fillna(0)
        of_household = household.map(household.value_counts())
        with_car = n.gt(0)
        random_car, first = (k / n.clip(lower=1)).clip(upper=1), (k / of_household).clip(upper=1)
        for town in ("wob", "bs", "sz", "other"):
            here = drivers["town"].eq(town)
            low, high = DRIVEN_TO_WORK.get(town, (math.nan, math.nan))
            rows.append(dict(
                arm=name, work_town=town, drivers=int(here.sum()), drivers_with_own_car=int((here & holder.notna()).sum()),
                drivers_in_households_without_a_car=int((here & ~with_car).sum()),
                main_car_company_pct=100 * holder[here & holder.notna()].eq("company").mean(),
                random_car_company_pct=100 * random_car[here & with_car].mean(),
                commuter_first_company_pct=100 * first[here & with_car].mean(), survey_low_pct=low, survey_high_pct=high))
    checks.table("report_company_share_of_cars_driven_to_work.csv", rows)


def report_marques(checks: Checks, arms: dict, sites: dict) -> None:
    """Marques per district and holder; the marques of the listed sites always have a row of their own."""
    rows, listed = [], {marque for marques in sites.values() for marque in marques}
    for name in ("off", "on_no_marques", "on"):
        cars = arms[name]["cars"]
        cars = cars.assign(marque=cars["model"].fillna("").str.split(" ").str[0].replace("", "none"))
        for code in [*DISTRICTS, "region"]:
            part = cars if code == "region" else cars[cars["kreis_ags5"].eq(code)]
            for holder in ("all", "private", "company"):
                counted = part if holder == "all" else part[part["holder_type"].eq(holder)]
                count = counted["marque"].value_counts()
                small = count.lt(max(MIN_MARQUE_CARS, MIN_MARQUE_SHARE * len(counted))) & ~count.index.isin(listed)
                rest = count[small].sum()
                count = count[~small]
                if small.any():
                    count["other marques"] = rest
                rows += [dict(arm=name, kreis_ags5=code, holder=holder, marque=marque, cars=int(n), share_pct=100 * n / len(counted))
                         for marque, n in count.items()]
    checks.table("report_marques_by_district.csv", rows)


def report_ages_and_types(checks: Checks, arms: dict, data_path: Path) -> None:
    """Ages and Euro classes per holder, and the tables of rare types of the run manifest of 2026-12-26 with its functions."""
    ages, euro = [], []
    for name in ("off", "on_no_marques", "on"):
        cars = arms[name]["cars"]
        for holder in ("all", "private", "company"):
            part = cars if holder == "all" else cars[cars["holder_type"].eq(holder)]
            for drive in ("all", *DRIVE_TYPES):
                fleet = part if drive == "all" else part[part["powertrain"].eq(drive)]
                for rows, column in ((ages, "age_band"), (euro, "euro_class")):
                    if column == "euro_class" and drive not in ("petrol", "diesel", "gas"):
                        continue
                    rows += [{"arm": name, "holder": holder, "drive_type": drive, column: key, "cars": int(n),
                              "share_pct": 100 * n / len(fleet)}
                             for key, n in fleet[column].value_counts().sort_index().items()]
    checks.table("report_ages_by_holder.csv", ages)
    checks.table("report_euro_classes_by_holder.csv", euro)

    spec = importlib.util.spec_from_file_location("earlier_replay", EARLIER_REPLAY)
    earlier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(earlier)
    from braunschweig.data.kba import vehicle_emissions
    from braunschweig.synthesis.vehicles import emission_evidence
    from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets

    lookup, targets = earlier.dated_catalogue(data_path)
    (on_sale, registered), of_series = earlier.types_on_sale(targets), earlier.ages_of_series(data_path, lookup, targets)
    evidence = emission_evidence.Evidence(vehicle_emissions.read(data_path / KBA / vehicle_emissions.TABLE), targets,
                                          substages=True, catalogue_fuels=lookup.original_fuels)
    survey = VariantTargets.read(data_path / KBA / MODEL_TABLE, model_age=True, age_margins=True)
    rows = [earlier.rare_type_row(name, dict(cars=arms[name]["cars"], meta=arms[name]["meta"]["fleet_settings"]), survey, evidence,
                                  on_sale, registered, of_series) for name in ("off", "on_no_marques", "on")]
    checks.table("report_rare_vehicle_types.csv", rows)
    checks.table("report_engine_types_by_group.csv", earlier.engine_table(
        arms["off"]["cars"], arms["on"]["cars"], on_sale, registered).replace({"fleet": {"before": "off", "after": "on"}}))
    _, emission = earlier.euro_tables(arms["off"]["cars"], arms["on"]["cars"])
    checks.table("report_emission_classes_of_the_region.csv", emission.rename(
        columns={"cars_before": "cars_off", "cars_after": "cars_on"}))


# ------------------------------------------------------------------------------------------------ main


def compare(arms: dict, again: dict, order: pd.DataFrame, persons: pd.DataFrame, homes: pd.DataFrame, register: pd.DataFrame,
            reference: dict, out: Path) -> Checks:
    """The nine checks on loaded arms; adds the workplace group and the coverage to the cars of every arm."""
    classes, group = workplace_classes(persons, register, reference["rule"])
    covered = covered_homes(homes, reference["survey"])
    household_of = persons.set_index("person_id")["household_id"]
    for arm in arms.values():
        arm["cars"]["work_group"] = arm["cars"]["household_id"].map(group)
        arm["cars"]["covered"] = arm["cars"]["household_id"].map(covered).astype(bool)
        arm["household_of"] = household_of
    on, checks = arms["on"], Checks(out)
    checks.classes = classes
    check_off_equals_main(checks, arms)
    check_level(checks, on["cars"], on["report"], reference["rule"])
    check_margins(checks, on["cars"], reference["rule"])
    check_private_bev(checks, arms, reference["private_bev"])
    check_company_drive_types(checks, arms, reference["company"])
    check_segments(checks, arms)
    check_owners(checks, on["cars"], persons)
    check_marques(checks, arms, register.set_index("person_id")["work_site_id"].astype(object), reference["sites"])
    check_repeatable(checks, on, again, order)
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arms-dir", type=Path, required=True, help="folder with the arms, on_again and order")
    parser.add_argument("--cache", type=Path, required=True, help="folder of the stored stage results, only read")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the arm on, with the local-only input tables")
    parser.add_argument("--output", type=Path, required=True, help="folder of the tables")
    parser.add_argument("--checks-only", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    sys.path.insert(0, str(args.code_dir.resolve()))
    args.output.mkdir(parents=True, exist_ok=True)
    data_path = args.code_dir.resolve() / "eqasim-data/data"

    arms = {name: load_arm(args.arms_dir / name) for name in ARMS}
    persons = stored(args.cache, "braunschweig.popsim.enriched_adapter")[
        ["person_id", "household_id", "age", "has_license", "employed"]]
    register = stored(args.cache, "braunschweig.synthesis.regular_locations.stage")["register"]
    homes = stored(args.cache, "braunschweig.synthesis.spatial.home_zones")
    reference = references(data_path)
    again = load_arm(args.arms_dir / "on_again")
    checks = compare(arms, again, pd.read_pickle(args.arms_dir / "order/holders.pkl"), persons,
                     homes, register, reference, args.output)
    if not args.checks_only:
        report_company_cars(checks, arms, reference)
        report_marques(checks, arms, reference["sites"])
        report_ages_and_types(checks, arms, data_path)
        trips = stored(args.cache, "braunschweig.popsim.trips_stage")[["person_id", "mode", "following_purpose"]]
        report_driven_to_work(checks, arms, trips, checks.classes)
    keys = ("code_commit", "changed_tracked_files", "seed", "household_cars", "execute_seconds", "process_seconds",
            "peak_memory_gb", "python", "pandas", "numpy")
    failed = [f"{row['check']}: {row['item']}" for row in checks.rows if not row["passed"]]
    summary = dict(checks=checks.rows, failed=failed,
                   arms={name: {key: arm["meta"].get(key) for key in keys} for name, arm in {**arms, "on_again": again}.items()},
                   input_sha256=arms["on"]["meta"]["input_sha256"], stored_results=arms["on"]["meta"]["stored_results"])
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    LOG.info("%d conditions, failed: %s", len(checks.rows), failed or "none")


if __name__ == "__main__":
    main()
