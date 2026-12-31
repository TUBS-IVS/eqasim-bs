"""Compare the arms of ``replay_district_shares.py`` with the checks fixed before the run (#913). Writes aggregates only.

Arms: ``base`` (both switches off), ``a`` (the rake aims at the district's own shares), ``ab`` (also no grid factor in
Braunschweig and Wolfsburg), ``ab_again`` (repeat) and ``old_order_ab`` (``ab`` without the holder drawn first).

1. ``base`` equals arm ``on`` of the run ``fleet-holder-first-residents-2026-12-30``: vehicles and vehicle types.
2. ``a``, ``ab``: per district and holder group (private with other, company) the drawn shares of battery-electric and plug-in
   cars are within three binomial standard errors of the mean of the district's own shares over these cars.
3. ``a``, ``ab``: private battery-electric cars per district within 0.5 points of the private table, company cars within 1.5
   (battery-electric, plug-in) and 2.5 points (petrol, diesel) of the company table.
4. ``ab``: ``grid_factor_not_applied`` is the number of household cars at homes in each of the two cities, and the grid factor
   has as many fallbacks as in ``a``.
5. ``a`` to ``ab``: outside the two cities every car keeps its segment and drive type.
6. ``base`` to ``a`` to ``ab``: every car keeps household, owner, holder and segment.
7. ``ab_again`` equals ``ab``.
8. ``old_order_ab``: checks 2 and 3 for all cars as one group, against the household table, within 0.5 points for
   battery-electric and plug-in cars.

``summary.json`` has one row per condition: ``check``, ``item``, ``value``, ``limit``, ``passed``. A value passes if it is at
most its limit. The tables ``report_*.csv`` have no pass mark. The district's own shares are those of the model for the segment
and district of a car, without the factors of the municipality and of the grid cell. Helpers and the definitions of the rare
vehicle types come from the comparison scripts of the earlier run manifests.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import math
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd

LOG = logging.getLogger("compare_district_shares")

ARTIFACTS = Path(__file__).resolve().parents[1]


def _script(relative: str):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, ARTIFACTS / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


earlier = _script("fleet-holder-first-residents-2026-12-30/compare_holder_first.py")
Checks, DISTRICTS, KBA = earlier.Checks, earlier.DISTRICTS, earlier.KBA

ARMS = ("base", "a", "ab", "old_order_ab")
CITIES = ("03101", "03103")
#: Districts whose cells differ most; the table of the cells shows them.
CELL_DISTRICTS = ("03101", "03102", "03103")
STANDARD_ERRORS = 3
PRIVATE_POINTS = {"bev": 0.5}
COMPANY_POINTS = {"bev": 1.5, "phev": 1.5, "petrol": 2.5, "diesel": 2.5}
HOUSEHOLD_POINTS = {"bev": 0.5, "phev": 0.5}
DRIVES = ("bev", "phev", "petrol", "diesel")
GRID_LINE = re.compile(r"powertrain grid tilt: primary (\d+)/(\d+) \([\d.]+%\), fallback (\d+)")


# ------------------------------------------------------------------------------------------------ inputs


def own_shares(data_path: str, holder: str | None) -> dict:
    """``(district, segment) -> shares of DRIVES``: the model's shares without the factors of the places."""
    from braunschweig.synthesis.vehicles import fleet_sampling_de as sampling, segment as segments

    names = segments.SegmentModel.from_data_path(data_path, holder=holder).segments
    model = sampling.PowertrainModel.from_data_path(data_path, names, household_margins=True, holder=holder)
    place = [list(sampling.POWERTRAINS).index(drive) for drive in DRIVES]
    return {(district, name): tuple(model.powertrain_probabilities(name, district, None)[place])
            for district in DISTRICTS for name in names}


def tables(data_path: Path) -> dict:
    """Drive type shares per district of the private, the company and all household cars."""
    private, household = (pd.read_csv(data_path / KBA / f"kba_kreis_fuel_{name}.csv", dtype={"kreis_ags5": str})
                          .set_index("kreis_ags5").loc[DISTRICTS, earlier.DRIVE_TYPES] for name in ("private", "household"))
    return {name: cars.div(cars.sum(axis=1), axis=0)
            for name, cars in (("private", private), ("company", household - private), ("household", household))}


def grid_counts(log: str) -> dict:
    """Cars with the grid factor and fallbacks of it, summed over the draws of an arm."""
    found = [tuple(map(int, match)) for match in GRID_LINE.findall(log)]
    if not found:
        raise ValueError("The log of the arm has no line about the grid factor")
    return dict(primary=sum(line[0] for line in found), fallback=sum(line[2] for line in found))


# ------------------------------------------------------------------------------------------------ checks


def groups_of(cars: pd.DataFrame, old_order: bool) -> dict:
    """The cars that one draw brings to the shares of a district."""
    company = cars["holder_type"].eq("company")
    return {"all": cars} if old_order else {"private_and_other": cars[~company], "company": cars[company]}


def mean_own_shares(own: dict, district: str, cars: pd.DataFrame) -> np.ndarray:
    """Mean of the district's own shares over ``cars``, in the order of DRIVES."""
    return np.array([own[district, segment] for segment in cars["segment"]]).mean(axis=0)


def check_own_shares(checks: Checks, arms: dict, own: dict) -> None:
    rows = []
    for name, arm in arms.items():
        old = name == "old_order_ab"
        for group, cars in groups_of(arm["cars"], old).items():
            for district in DISTRICTS:
                part = cars[cars["kreis_ags5"].eq(district)]
                asked = dict(zip(DRIVES, mean_own_shares(own[group], district, part)))
                for drive in ("bev", "phev"):
                    share = asked[drive]
                    drawn = float(part["powertrain"].eq(drive).mean())
                    error = math.sqrt(share * (1 - share) / len(part))
                    rows.append(dict(arm=name, kreis_ags5=district, group=group, drive_type=drive, cars=len(part),
                                     drawn_pct=100 * drawn, own_share_pct=100 * share, difference_points=100 * (drawn - share),
                                     binomial_se_points=100 * error, difference_in_se=(drawn - share) / error))
                    if name != "base":
                        checks.add(8 if old else 2, f"{name} {district} {group} {drive}: drawn minus own share, points",
                                   100 * abs(drawn - share), 100 * STANDARD_ERRORS * error)
    checks.table("check_2_own_shares_by_district.csv", rows)


def check_tables(checks: Checks, arms: dict, reference: dict) -> None:
    rows = []
    for name, arm in arms.items():
        cars, old = arm["cars"], name == "old_order_ab"
        groups = ([("household", cars, HOUSEHOLD_POINTS)] if old else
                  [("private", cars[cars["holder_type"].eq("private")], PRIVATE_POINTS),
                   ("company", cars[cars["holder_type"].eq("company")], COMPANY_POINTS)])
        for table, fleet, limits in groups:
            for district in DISTRICTS:
                part = fleet[fleet["kreis_ags5"].eq(district)]
                for drive in DRIVES:
                    drawn, asked = 100 * part["powertrain"].eq(drive).mean(), 100 * reference[table].at[district, drive]
                    rows.append(dict(arm=name, kreis_ags5=district, table=table, drive_type=drive, cars=len(part), drawn_pct=drawn,
                                     table_pct=asked, difference_points=drawn - asked, limit_points=limits.get(drive, math.nan)))
                    if name != "base" and drive in limits:
                        checks.add(8 if old else 3, f"{name} {district} {table} {drive}: drawn minus table, points",
                                   abs(drawn - asked), limits[drive])
    checks.table("check_3_tables_by_district.csv", rows)


def check_cities_without_factor(checks: Checks, arms: dict, home_district: pd.Series) -> None:
    counted = arms["ab"]["report"].get("grid_factor_not_applied", {})
    homes = arms["ab"]["cars"]["household_id"].map(home_district).value_counts()
    rows = [dict(kreis_ags5=district, cars_at_homes=int(homes.get(district, 0)), counted_without_factor=counted.get(district, 0))
            for district in CITIES]
    for row in rows:
        checks.add(4, f"{row['kreis_ags5']}: cars counted without the factor minus cars at homes",
                   abs(row["counted_without_factor"] - row["cars_at_homes"]), 0)
    checks.add(4, "further districts counted without the factor", len(set(counted) - set(CITIES)), 0)
    a, ab = arms["a"]["grid"], arms["ab"]["grid"]
    checks.add(4, "fallbacks of the grid factor, ab minus a", abs(ab["fallback"] - a["fallback"]), 0)
    table = pd.DataFrame([*rows, *(
        dict(arm=name, cars_with_factor=arms[name]["grid"]["primary"], fallbacks=arms[name]["grid"]["fallback"]) for name in arms)])
    counts = ["cars_at_homes", "counted_without_factor", "cars_with_factor", "fallbacks"]
    checks.table("check_4_grid_factor.csv", table.astype({column: "Int64" for column in counts}))


def check_unchanged(checks: Checks, arms: dict) -> None:
    rows = []
    outside = ~arms["a"]["cars"]["kreis_ags5"].isin(CITIES).to_numpy()
    for left, right in (("base", "a"), ("a", "ab")):
        before, after = arms[left]["cars"], arms[right]["cars"]
        if len(before) != len(after):
            raise ValueError(f"{left} and {right} have {len(before)} and {len(after)} cars")
        for column in ("household_id", "owner_id", "holder_type", "segment", "powertrain", "model", "age_band", "euro_class"):
            if column not in before:
                continue
            differs = before[column].to_numpy() != after[column].to_numpy()
            rows.append(dict(before=left, after=right, column=column, cars=len(before), changed=int(differs.sum()),
                             changed_outside_the_two_cities=int((differs & outside).sum())))
            if column in ("household_id", "owner_id", "holder_type", "segment"):
                checks.add(6, f"{left} to {right}: cars with another {column}", int(differs.sum()), 0)
            if left == "a" and column in ("segment", "powertrain"):
                checks.add(5, f"a to ab: cars outside the two cities with another {column}", int((differs & outside).sum()), 0)
    checks.table("check_5_6_changed_cars.csv", rows)


def check_equal(checks: Checks, number: int, what: str, left: dict, right: dict) -> dict:
    rows = {}
    for frame in ("vehicles", "types"):
        rows[frame] = earlier.same_frames(left[frame], right[frame])
        checks.add(number, f"{what}: {frame}, unequal frames", int(not rows[frame]["equal"]), 0)
    return {f"{what}: {frame}": result for frame, result in rows.items()}


# ------------------------------------------------------------------------------------------------ tables without a pass mark


def report_own_shares(checks: Checks, cars: pd.DataFrame, own: dict, reference: dict) -> None:
    """The district's own shares against the tables of check 3, without any draw. The last row per table and drive type is the
    mean over the districts, weighted with their cars. The result depends on the segments only, which are equal in ``base``,
    ``a`` and ``ab`` (check 6)."""
    rows = []
    for table, holder, group in (("private", "private", "private_and_other"), ("company", "company", "company")):
        fleet = cars[cars["holder_type"].eq(holder)]
        parts = {district: fleet[fleet["kreis_ags5"].eq(district)] for district in DISTRICTS}
        weights = [len(part) for part in parts.values()]
        shares = 100 * np.array([mean_own_shares(own[group], district, part) for district, part in parts.items()])
        asked = 100 * reference[table].loc[DISTRICTS, list(DRIVES)].to_numpy()
        for number, drive in enumerate(DRIVES):
            for district, count, own_pct, table_pct in [
                    *zip(DISTRICTS, weights, shares[:, number], asked[:, number]),
                    ("all", sum(weights), *(np.average(values[:, number], weights=weights) for values in (shares, asked)))]:
                rows.append(dict(table=table, drive_type=drive, kreis_ags5=district, cars=count, own_share_pct=own_pct,
                                 table_pct=table_pct, difference_points=own_pct - table_pct))
    checks.table("report_own_shares_against_tables.csv", rows)


def report_cells(checks: Checks, arms: dict, cell_share: pd.Series) -> None:
    """Electric cars by the electric share of the 5 km cell of the home. Cells of a district with the same share are one row."""
    rows = []
    for name in ("base", "a", "ab"):
        cars = arms[name]["cars"]
        share = cars["household_id"].map(cell_share).round(4)
        electric = cars["powertrain"].isin(["bev", "phev"])
        for district in CELL_DISTRICTS:
            here = cars["kreis_ags5"].eq(district)
            for value, part in electric[here].groupby(share[here], dropna=False):
                rows.append(dict(arm=name, kreis_ags5=district, cell_electric_share_pct=100 * value, cars=len(part),
                                 electric_pct=100 * part.mean()))
    checks.table("report_electric_share_by_cell.csv", rows)


def report_marques(checks: Checks, arms: dict, site_of: pd.Series, sites: dict) -> None:
    rows = []
    for name in ("base", "ab"):
        company = arms[name]["cars"][arms[name]["cars"]["holder_type"].eq("company")]
        site, marque = company["owner_id"].map(site_of), company["model"].fillna("").str.split(" ").str[0]
        counts = arms[name]["report"]["model_age"]["marque_groups"]
        for key, listed in sites.items():
            within = marque[site.eq(key)].isin(listed)
            rows.append(dict(arm=name, site_id=key, company_cars=len(within), of_listed_marques=int(within.sum()),
                             of_listed_marques_pct=100 * within.mean()))
        total = pd.DataFrame(rows[-len(sites):])
        rows.append(dict(arm=name, site_id="all listed sites", company_cars=int(total.company_cars.sum()),
                         of_listed_marques=int(total.of_listed_marques.sum()),
                         of_listed_marques_pct=100 * total.of_listed_marques.sum() / total.company_cars.sum(),
                         to_all_marques=counts["to_all_marques"],
                         to_all_marques_for_their_age=counts["to_all_marques_for_their_age"]))
    checks.table("report_marques_at_listed_sites.csv", rows)


def report_rare_types(checks: Checks, arms: dict, data_path: Path) -> None:
    from braunschweig.data.kba import vehicle_emissions
    from braunschweig.synthesis.vehicles import emission_evidence
    from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets

    first = _script("fleet-household-margins-residents-2026-12-23/replay_household_fleet_margins.py")
    lookup, targets = first.dated_catalogue(data_path)
    (on_sale, registered), of_series = first.types_on_sale(targets), first.ages_of_series(data_path, lookup, targets)
    evidence = emission_evidence.Evidence(vehicle_emissions.read(data_path / KBA / vehicle_emissions.TABLE), targets,
                                          substages=True, catalogue_fuels=lookup.original_fuels)
    survey = VariantTargets.read(data_path / KBA / MODEL_TABLE, model_age=True, age_margins=True)
    checks.table("report_rare_vehicle_types.csv", [
        first.rare_type_row(name, dict(cars=arms[name]["cars"], meta=arms[name]["meta"]["fleet_settings"]), survey, evidence,
                            on_sale, registered, of_series) for name in ("base", "ab")])


# ------------------------------------------------------------------------------------------------ main


def compare(arms: dict, reference_arm: dict, again: dict, own: dict, reference: dict, home_district: pd.Series,
            out: Path) -> Checks:
    """The eight checks. ``own``: :func:`own_shares` per group. ``home_district``: district per household from the homes."""
    checks = Checks(out)
    frames = check_equal(checks, 1, "base against arm on of the earlier run", reference_arm, arms["base"])
    check_own_shares(checks, arms, own)
    check_tables(checks, arms, reference)
    check_cities_without_factor(checks, arms, home_district)
    check_unchanged(checks, {name: arms[name] for name in ("base", "a", "ab")})
    frames.update(check_equal(checks, 7, "ab_again against ab", arms["ab"], again))
    checks.table("check_1_7_equal_frames.csv",
                 [dict(what=what, **{key: json.dumps(value) for key, value in result.items()}) for what, result in frames.items()])
    checks.rows.sort(key=lambda row: row["check"])
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arms-dir", type=Path, required=True, help="folder with the arms and their logs")
    parser.add_argument("--reference-arm", type=Path, required=True, help="folder of arm on of the earlier run")
    parser.add_argument("--cache", type=Path, required=True, help="folder of the stored stage results, only read")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the arms, with the local-only input tables")
    parser.add_argument("--output", type=Path, required=True, help="folder of the tables")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    sys.path.insert(0, str(args.code_dir.resolve()))
    from braunschweig.data.kba import fleet_tables
    from braunschweig.synthesis.vehicles.cars import household

    args.output.mkdir(parents=True, exist_ok=True)
    data_path = args.code_dir.resolve() / "eqasim-data/data"
    arms = {name: earlier.load_arm(args.arms_dir / name) for name in ARMS}
    for name, arm in arms.items():
        arm["grid"] = grid_counts((args.arms_dir / f"{name}.log").read_text(encoding="utf-8", errors="replace"))
    again, reference_arm = earlier.load_arm(args.arms_dir / "ab_again"), earlier.load_arm(args.reference_arm)
    zones = earlier.stored(args.cache, "braunschweig.synthesis.spatial.home_zones")
    home_district = zones.set_index("household_id")["commune_id"].astype(str).str[:5]
    own = {"private_and_other": own_shares(str(data_path), "private"), "company": own_shares(str(data_path), "company"),
           "all": own_shares(str(data_path), None)}
    checks = compare(arms, reference_arm, again, own, tables(data_path), home_district, args.output)

    report_own_shares(checks, arms["ab"]["cars"], own, tables(data_path))
    homes = earlier.stored(args.cache, "braunschweig.synthesis.locations.home_cell")
    report_cells(checks, arms, household.grid_ev_share_for_homes(homes, fleet_tables.load_ev_grid(str(data_path))))
    register = earlier.stored(args.cache, "braunschweig.synthesis.regular_locations.stage")["register"]
    report_marques(checks, arms, register.set_index("person_id")["work_site_id"].astype(object),
                   earlier.references(data_path)["sites"])
    report_rare_types(checks, arms, data_path)

    keys = ("code_commit", "changed_tracked_files", "seed", "household_cars", "execute_seconds", "peak_memory_gb", "python",
            "pandas", "numpy")
    failed = [f"{row['check']}: {row['item']}" for row in checks.rows if not row["passed"]]
    summary = dict(checks=checks.rows, failed=failed,
                   arms={name: {key: arm["meta"].get(key) for key in keys}
                         for name, arm in {**arms, "ab_again": again, "on (earlier run)": reference_arm}.items()},
                   input_sha256=arms["ab"]["meta"]["input_sha256"], stored_results=arms["ab"]["meta"]["stored_results"])
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    LOG.info("%d conditions, failed: %s", len(checks.rows), failed or "none")


if __name__ == "__main__":
    main()
