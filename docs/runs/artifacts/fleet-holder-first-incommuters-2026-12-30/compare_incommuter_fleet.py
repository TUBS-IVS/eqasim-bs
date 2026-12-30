"""Compare the arms of ``replay_incommuter_fleet.py`` with the checks of the design (#917). Writes aggregates only.

``summary.json`` has one row per condition: ``check`` (number in the design, "Checks, fixed before any run"), ``item``,
``value``, ``limit``, ``passed``. A value passes if it is at most its limit. Each check has a table ``check_<n>_*.csv``. The
``report_*.csv`` have no pass mark.

The checks recompute the probability of a company car and the drive types from the committed tables, not from the report of
the draw. From the report comes only the count of company cars drawn without a series of the listed marques (check 4). Company
shares are among private and company cars, as in the surveys. Cars of the holder ``other`` come from the private tables and
count as private in check 3.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from scipy.special import expit

LOG = logging.getLogger("compare_incommuter_fleet")

ARMS = ("main", "off", "on_no_marques", "on_no_age_step", "on")
DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
KBA = "braunschweig/kba/derived"
#: Limits of the design.
SHARE_ERRORS, DRIVE_ERRORS, DRIVE_POINTS, LARGE_ORIGIN = 3, 4, 0.5, 1000
#: Groups with fewer cars are left out of the reports.
MIN_CARS = 100
RESIDENTS_COMPARISON = (Path(__file__).resolve().parents[1]
                        / "fleet-holder-first-residents-2026-12-30/compare_holder_first.py")


def residents_comparison():
    """The comparison of the residents' cars, for its table of conditions and its comparison of frames."""
    spec = importlib.util.spec_from_file_location("compare_holder_first", RESIDENTS_COMPARISON)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shared = residents_comparison()


# ------------------------------------------------------------------------------------------------ inputs


def load_arm(folder: Path, agents: pd.DataFrame) -> dict:
    vehicles = pd.read_pickle(folder / "vehicles.pkl")
    return arm_of(vehicles, pd.read_pickle(folder / "types.pkl"), agents,
                  json.loads((folder / "fleet_report.json").read_text(encoding="utf-8")),
                  json.loads((folder / "arm_meta.json").read_text(encoding="utf-8")))


def arm_of(vehicles: pd.DataFrame, types: pd.DataFrame, agents: pd.DataFrame, report: dict, meta: dict) -> dict:
    """The frames of an arm and its cars with what the stage knew about their drivers."""
    drivers = agents.set_index("person_id")[["orig_ars", "economic_status", "work_district", "commute_km", "work_site_id"]]
    cars = vehicles.merge(drivers, left_on="owner_id", right_index=True, how="left", validate="one_to_one")
    if cars["commute_km"].isna().any() or len(cars) != agents["mode"].eq("car").sum():
        raise ValueError("The cars of the arm are not the ones of the agents who drive")
    return dict(vehicles=vehicles, types=types, cars=cars, report=report, meta=meta)


def references(data_path: Path) -> dict:
    """The committed tables behind the checks."""
    folder = data_path / KBA
    fuel = {name: pd.read_csv(folder / f"kba_kreis_fuel_{name}.csv", dtype={"kreis_ags5": str}).set_index("kreis_ags5")
            for name in ("private", "household")}
    company = (fuel["household"][DRIVE_TYPES] - fuel["private"][DRIVE_TYPES]).clip(lower=0)
    # A district without own private figures keeps its household row for both holders.
    company = company.where(fuel["private"]["source"].ne("registered"), fuel["household"][DRIVE_TYPES])
    sites = pd.read_csv(folder / "fleet_site_marques.csv", comment="#")
    sizes = pd.read_csv(folder / "mid2023_segment_by_holder.csv", comment="#")
    read = {name: json.loads((folder / file).read_text(encoding="utf-8")) for name, file in
            (("rule", "srv2023_company_car_rule.json"), ("terms", "mid2023_company_car_commute_terms.json"))}
    return dict(read, fuel={holder: table.div(table.sum(axis=1), axis=0) for holder, table in
                            (("private", fuel["private"][DRIVE_TYPES]), ("company", company))},
                sites={site: marques.split("|") for site, marques in zip(sites["site_id"], sites["marques"])},
                sizes=sizes[sizes["supported"]].set_index(["holder", "segment"])["share"])


def length_classes(cars: pd.DataFrame, from_km: dict) -> pd.Series:
    """The name of the class with the largest lower limit that the commute reaches."""
    names, limits = list(from_km), list(from_km.values())
    return pd.Series(np.array(names)[np.searchsorted(limits, cars["commute_km"], side="right") - 1], index=cars.index)


def rule_share(cars: pd.DataFrame, rule: dict, from_km: dict, log_odds: dict) -> np.ndarray:
    """The probability of a company car among private and company cars, written apart from the stage."""
    terms = rule["terms"]
    town = cars["work_district"].map(rule["definition"]["towns"]).fillna("other")
    return expit(terms["intercept"] + cars["economic_status"].map(terms["status"]) + town.map(terms["group"])
                 + length_classes(cars, from_km).map(log_odds)).to_numpy(float)


# ------------------------------------------------------------------------------------------------ the five checks


def check_off_equals_main(checks, arms: dict) -> None:
    rows = []
    for what in ("vehicles", "types"):
        result = shared.same_frames(arms["main"][what], arms["off"][what])
        rows.append(dict(what=what, **{key: json.dumps(value) for key, value in result.items()}))
        checks.add(1, f"off equals main: {what}, unequal frames", int(not result["equal"]), 0)
    for name in ("off", "on"):
        checks.add(1, f"{name}: another state of the generator after the draw than main",
                   int(arms[name]["meta"]["generator_after"] != arms["main"]["meta"]["generator_after"]), 0)
    checks.table("check_1_off_equals_main.csv", rows)


def check_company_share(checks, cars: pd.DataFrame, reference: dict) -> None:
    counted = cars[cars["holder_type"].ne("other")]
    terms = reference["terms"]
    counted = counted.assign(
        q=rule_share(counted, reference["rule"], terms["length_from_km"], terms["terms"]["length"]),
        town=counted["work_district"].map(reference["rule"]["definition"]["towns"]).fillna("other"),
        length=length_classes(counted, terms["length_from_km"]), all="all")
    rows = []
    for key in ("all", "town", "length", "economic_status"):
        for category, part in counted.groupby(key):
            expected, sampled = part["q"].mean(), part["holder_type"].eq("company").mean()
            error = math.sqrt((part["q"] * (1 - part["q"])).sum()) / len(part)
            rows.append(dict(by=key, category=category, cars=len(part), rule_pct=100 * expected, drawn_pct=100 * sampled,
                             binomial_se_points=100 * error))
            if key in ("town", "length"):
                checks.add(2, f"{key} {category}: drawn company share minus rule, points", 100 * abs(sampled - expected),
                           100 * SHARE_ERRORS * error)
    checks.table("check_2_company_share.csv", rows)


def check_drive_types(checks, arms: dict, fuel: dict) -> None:
    rows = []
    for name in ("off", "on"):
        cars = arms[name]["cars"]
        drawn_as = (cars["holder_type"].where(cars["holder_type"].eq("company"), "private") if "holder_type" in cars
                    else pd.Series("private", index=cars.index))
        large = cars["orig_ars"].map(cars["orig_ars"].value_counts()).ge(LARGE_ORIGIN)
        for holder, table in fuel.items():
            of_holder = cars[drawn_as.eq(holder)]
            groups = [("all", of_holder), *of_holder[large.reindex(of_holder.index)].groupby("orig_ars")]
            for origin, part in groups:
                expected = table.reindex(part["orig_ars"]).to_numpy(float).mean(axis=0) if len(part) else None
                for place, drive in enumerate(DRIVE_TYPES if len(part) else ()):
                    drawn, share = part["powertrain"].eq(drive).mean(), expected[place]
                    limit = max(DRIVE_POINTS, 100 * DRIVE_ERRORS * math.sqrt(share * (1 - share) / len(part)))
                    rows.append(dict(arm=name, holder=holder, origin=origin, cars=len(part), drive_type=drive,
                                     drawn_pct=100 * drawn, table_pct=100 * share, limit_points=limit))
                    if name == "on":
                        checks.add(3, f"{holder} cars from {origin}, {drive}: drawn share minus table, points",
                                   100 * abs(drawn - share), limit)
    checks.table("check_3_drive_types_by_holder.csv", rows)


def check_marques(checks, arms: dict, sites: dict) -> None:
    rows = []
    for name in ("on_no_marques", "on"):
        cars = arms[name]["cars"]
        marque = cars["model"].fillna("").str.split(" ").str[0]
        for site, listed in sites.items():
            for holder in ("private", "company"):
                part = marque[cars["work_site_id"].eq(site) & cars["holder_type"].eq(holder)]
                rows.append(dict(arm=name, site_id=site, holder=holder, cars=len(part),
                                 of_listed_marques=int(part.isin(listed).sum()),
                                 of_listed_marques_pct=100 * part.isin(listed).mean() if len(part) else math.nan))
    table = pd.DataFrame(rows)
    company = table[table["arm"].eq("on") & table["holder"].eq("company")]
    series = arms["on"]["report"]["holder_first"]["draws"]["company"]["model_series"]
    without = series["cars_without_a_series_of_the_marques"]
    checks.add(4, "company cars at a listed site with another marque, beyond the counted cars without a series",
               max(int((company["cars"] - company["of_listed_marques"]).sum()) - without, 0), 0)
    for column in ("segment", "powertrain", "holder_type"):
        checks.add(4, f"cars whose {column} differs between the arms with and without the marque rule", int(
            (arms["on"]["cars"][column].to_numpy() != arms["on_no_marques"]["cars"][column].to_numpy()).sum()), 0)
    checks.table("check_4_marques_at_listed_sites.csv",
                 [*rows, dict(arm="on", site_id="counted without a series", holder="company", cars=without)])


def check_age_step(checks, arms: dict) -> None:
    before, after = arms["on_no_age_step"]["cars"], arms["on"]["cars"]
    rows = []
    for column in ("holder_type", "segment", "powertrain", "model"):
        changed = int((before[column].to_numpy() != after[column].to_numpy()).sum())
        rows.append(dict(what=f"cars with another {column}", value=changed))
        checks.add(5, f"cars whose {column} the age step changed", changed, 0)
    keys = ["orig_ars", "segment", "powertrain", "economic_status", "age", "euro_class", "type_id"]
    counts = [cars.groupby(keys).size() for cars in (before, after)]
    moved = int(counts[0].sub(counts[1], fill_value=0).abs().sum() / 2)
    rows += [dict(what="cars too many or too few in a cell of " + ", ".join(keys), value=moved),
             dict(what="cars with another age", value=int((before["age"].to_numpy() != after["age"].to_numpy()).sum()))]
    checks.add(5, "cars too many or too few per origin district, size, drive type, status, age and Euro class", moved, 0)
    checks.table("check_5_age_step.csv", rows)


def check_repeatable(checks, on: dict, again: dict) -> None:
    for what in ("vehicles", "types"):
        checks.add(6, f"on, repeated with the same seed: {what}, unequal frames",
                   int(not shared.same_frames(on[what], again[what])["equal"]), 0)


# ------------------------------------------------------------------------------------------------ reports without a pass mark


def holders(cars: pd.DataFrame):
    yield "all", cars
    if "holder_type" in cars:
        yield from ((holder, cars[cars["holder_type"].eq(holder)]) for holder in ("private", "company"))


def report_length_terms(checks, cars: pd.DataFrame, reference: dict) -> None:
    """The company share that the rule expects with the other length terms of the committed file, and without any."""
    terms = reference["terms"]
    town = cars["work_district"].map(reference["rule"]["definition"]["towns"]).fillna("other")
    variants = {"as built": (terms["length_from_km"], terms["terms"]["length"]), "no length": ({"any": 0}, {"any": 0.0})}
    variants.update({name: (row["length_from_km"], row["length"]) for name, row in terms["sensitivity"].items()})
    rows = []
    for name, (from_km, log_odds) in variants.items():
        q = pd.Series(rule_share(cars, reference["rule"], from_km, log_odds), index=cars.index)
        rows.append(dict(length_term=name, all_pct=100 * q.mean(),
                         **{f"{key}_pct": 100 * value for key, value in q.groupby(town).mean().items()}))
    checks.table("report_company_share_by_length_term.csv", rows)


def report_cars(checks, arms: dict, reference: dict) -> None:
    ages, drives, sizes, euro, origins, marques = [], [], [], [], [], []
    for name in ("off", "on_no_age_step", "on"):
        cars = arms[name]["cars"]
        for holder, part in holders(cars):
            if len(part) < MIN_CARS:
                continue
            ages.append(dict(arm=name, holder=holder, cars=len(part), under_5_years_pct=100 * part["age"].lt(5).mean(),
                             mean_age_years=part["age"].mean()))
            for rows, column, fleet in ((drives, "powertrain", part), (sizes, "segment", part), (
                    euro, "euro_class", part[part["powertrain"].isin(["petrol", "diesel", "gas"])])):
                rows += [dict(arm=name, holder=holder, **{column: key}, cars=int(n), share_pct=100 * n / len(fleet))
                         for key, n in fleet[column].value_counts().sort_index().items()]
        for origin, n in cars["orig_ars"].value_counts().head(10).items():
            part = cars[cars["orig_ars"].eq(origin)]
            origins.append(dict(
                arm=name, origin=origin, cars=int(n), battery_electric_pct=100 * part["powertrain"].eq("bev").mean(),
                company_pct=100 * shared.company_share(part) if "holder_type" in part else math.nan))
        group = cars["model"].fillna("").str.split(" ").str[0].isin(
            sorted({marque for listed in reference["sites"].values() for marque in listed}))
        for town, part in group.groupby(cars["work_district"].map(reference["rule"]["definition"]["towns"]).fillna("other")):
            marques.append(dict(arm=name, workplace=town, cars=len(part), of_listed_marques_pct=100 * part.mean()))
    for row in sizes:
        # The survey has the sizes of private and company cars of all households, not of commuters.
        row["mid_pct"] = 100 * reference["sizes"].get((row["holder"], row["segment"]), math.nan)
    checks.table("report_ages_by_holder.csv", ages)
    checks.table("report_drive_types_by_holder.csv", drives)
    checks.table("report_sizes_by_holder.csv", sizes)
    checks.table("report_euro_classes_by_holder.csv", euro)
    checks.table("report_largest_origins.csv", origins)
    checks.table("report_listed_marques_by_workplace.csv", marques)


def compare(arms: dict, again: dict, reference: dict, out: Path):
    checks = shared.Checks(out)
    check_off_equals_main(checks, arms)
    check_company_share(checks, arms["on"]["cars"], reference)
    check_drive_types(checks, arms, reference["fuel"])
    check_marques(checks, arms, reference["sites"])
    check_age_step(checks, arms)
    check_repeatable(checks, arms["on"], again)
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arms-dir", type=Path, required=True, help="folder with the arms and on_again")
    parser.add_argument("--agents", type=Path, required=True, help="agents.pkl of the replay")
    parser.add_argument("--data-path", type=Path, required=True, help="eqasim-data/data of the code of the arm on")
    parser.add_argument("--output", type=Path, required=True, help="folder of the tables")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    args.output.mkdir(parents=True, exist_ok=True)
    agents, reference = pd.read_pickle(args.agents), references(args.data_path)
    arms = {name: load_arm(args.arms_dir / name, agents) for name in ARMS}
    again = load_arm(args.arms_dir / "on_again", agents)
    checks = compare(arms, again, reference, args.output)
    report_length_terms(checks, arms["on"]["cars"], reference)
    report_cars(checks, arms, reference)
    keys = ("code_commit", "changed_tracked_files", "seed", "settings", "cars", "draw_seconds", "process_seconds", "python",
            "pandas", "numpy")
    failed = [f"{row['check']}: {row['item']}" for row in checks.rows if not row["passed"]]
    summary = dict(checks=checks.rows, failed=failed, arms={name: {key: arm["meta"].get(key) for key in keys}
                                                            for name, arm in {**arms, "on_again": again}.items()},
                   input_sha256=arms["on"]["meta"]["input_sha256"])
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    LOG.info("%d conditions, failed: %s", len(checks.rows), failed or "none")


if __name__ == "__main__":
    main()
