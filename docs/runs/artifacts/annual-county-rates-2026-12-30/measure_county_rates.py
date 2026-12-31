"""Compare the annual county targets before and after ADR-0307 on one regional export.

The previous method is read from git (``--previous-commit``) and runs on the same inputs as the module
of the working copy. Four CSV files are written:
    target_changes.csv        relative change of every target
    table_population.csv      totals of the county tables against the census grid residents
    outside_share_by_age.csv  share of residents outside private households by sex and age class
    import_checks.csv         limited counts, single ages below zero, counties on the fallback
They hold no counts of the county tables, because the employment table by age is not cleared for the
repository (.gitignore, data protection).

Run from the repository root, with the paths of the local inputs:
    python docs/runs/artifacts/annual-county-rates-2026-12-30/measure_county_rates.py
        --annual <export>/clean --census <regional 2022 grid>.parquet
        --kreis-controls <folder> --data-path <data folder> --out <folder>
"""
import argparse
import subprocess
import sys
import types
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path.cwd()))
from braunschweig.data.census import estimation as current  # noqa: E402

MODULE = "braunschweig/data/census/estimation.py"
CODES = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
KEYS = ["control", "sex", "age_min", "age_max"]
AGE_RANGES = ((0, 14), (15, 19), (20, 29), (30, 39), (40, 49), (50, 59), (60, 67), (68, 100))


def previous_module(commit):
    source = subprocess.run(["git", "show", f"{commit}:{MODULE}"], check=True, capture_output=True).stdout
    module = types.ModuleType("previous_estimation")
    exec(compile(source.decode("utf-8"), f"{commit}:{MODULE}", "exec"), module.__dict__)
    return module


def percent(new, old):
    return 100 * (new / old - 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("annual", "census", "kreis-controls", "data-path", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--previous-commit", default="5c6e6b350")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    current.verify(args.annual, 2025)
    cells = pd.read_parquet(args.annual / "cells_100m.parquet")
    private = current.private_grid(cells)
    options = {current.KEY_KREISE: CODES, current.KEY_CELLS_100M: str(args.census),
               current.KEY_KREIS_CONTROLS: str(args.kreis_controls), "data_path": str(args.data_path),
               current.KEY_EMPLOYMENT_GRID: "on", current.KEY_STUDENT_EMPLOYMENT_CONCEPT: True,
               current.KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE: current.EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX}
    baseline = cells["reference_2022_" + current.TWO_PERSON]
    _, _, before = previous_module(args.previous_commit).county_targets(options, private, 2025, baseline)
    _, basis, after = current.county_targets(options, private, cells, 2025, baseline)

    old, new = (pd.DataFrame(rows).set_index(["kreis", *KEYS], verify_integrity=True) for rows in (before, after))
    table = pd.DataFrame({
        "previous": old.target, "new": new.target,
        # The group rate with the new denominator, still pooled over the published classes.
        "pooled": new.rate_2022 * new.private_residents}).reset_index()
    region = table.groupby(KEYS, sort=False)[["previous", "pooled", "new"]].sum().reset_index()
    totals = table.groupby(["kreis", "control"], sort=False)[["previous", "pooled", "new"]].sum().reset_index()
    region_totals = table.groupby("control", sort=False)[["previous", "pooled", "new"]].sum().reset_index()
    table = pd.concat([region_totals.assign(kreis="region"), region.assign(kreis="region"), totals, table])
    result = table[["kreis", "control"]].assign(
        sex=table.sex.fillna("all"), age_min=table.age_min.astype("Int64"), age_max=table.age_max.astype("Int64"),
        change_percent=percent(table.new, table.previous),
        change_by_denominator_percent=percent(table.pooled, table.previous),
        # What is left: the published classes for employment, the limit to the residents for education.
        change_by_published_classes_percent=percent(table.new, table.pooled).where(table.control.eq("employed")),
        change_by_limit_percent=percent(table.new, table.pooled).where(table.control.ne("employed")))
    numbers = result.select_dtypes("float64").round(4) + 0.  # No negative zeros in the file.
    result.assign(**numbers).to_csv(args.out / "target_changes.csv", index=False, lineterminator="\n")

    ages = [f"{sex}_AGE_{age}" for sex in "MF" for age in range(101)]
    census = current.read_census(args.census, CODES, ages)
    residents, school_residents, _ = current.county_populations(census, CODES, [*ages, current.OUTSIDE])
    profile, school_profile, _ = current.county_populations(
        current.annual_outside(private, cells, ages), CODES, ages)
    estimate, _ = current.private_census_ages(residents[ages], residents[current.OUTSIDE], profile, "employment")
    school_estimate, _ = current.private_census_ages(
        school_residents[ages], school_residents[current.OUTSIDE], school_profile, "education")

    # Do the county tables count all residents or those of private households? By county of the cell.
    # The degree tables start at age 15.
    adults = [name for name in ages if int(name.rsplit("_", 1)[1]) >= current.control_spec.TIER3_PERSON_MIN_AGE]
    tables = {}
    for name, total, columns in (("employment", "ERWERBSTAT_KURZ_STP", ages),
                                 ("vocational", "BERUFABS_AUSF_STP", adults), ("school", "SCHULABS_STP", adults)):
        table = pd.read_parquet(args.kreis_controls / {
            "employment": "kreis_erwerbsstatus.parquet", "vocational": "kreis_berufl_abschluss.parquet",
            "school": "kreis_schulabschluss.parquet"}[name])
        count = table.assign(kreis=table.ARS_kreis.astype(str).str.zfill(5)).set_index("kreis").loc[CODES, total]
        rows = pd.DataFrame({"count": count, "all": residents[columns].sum(axis=1),
                             "private": estimate[columns].sum(axis=1)})
        rows.loc["region"] = rows.sum()
        tables[f"{name}_table_of_all_residents_percent"] = 100 * rows["count"] / rows["all"]
        tables[f"{name}_table_of_private_residents_percent"] = 100 * rows["count"] / rows["private"]
    pd.DataFrame(tables).round(4).rename_axis("kreis").to_csv(
        args.out / "table_population.csv", lineterminator="\n")

    # What the import limits, estimates below zero or fills with the fallback.
    checks = [("county_rates", "all", "", "", len(after)),
              ("county_rates_limited", "all", "", "", len(basis["counts_limited_to_residents"]))]
    for item in basis["counts_limited_to_residents"]:
        row = new.loc[(item["kreis"], item["control"], "MF", item["age_min"], item["age_max"])]
        checks += [("limited_count_persons", item["control"], item["kreis"], "", item["persons"]),
                   ("limited_count_percent_of_table", item["control"], item["kreis"], "",
                    100 * item["persons"] / (item["persons"] + row.private_residents_2022))]
    for scope, below in (("employment", estimate), ("education", school_estimate)):
        report = basis["outside_private_households_2022"][scope]
        checks += [("counties", scope, "", "", report["counties"]),
                   ("counties_on_fallback", scope, "", "", len(report["fallback_counties"])),
                   ("single_ages_below_zero", scope, "", "", report["ages_below_zero"]),
                   ("persons_below_zero", scope, "", "", report["persons_below_zero"])]
        values = below.stack()
        checks += [("persons_below_zero_of_age", scope, kreis, name, -value)
                   for (kreis, name), value in values[values < -current.PERSONS_TOLERANCE].items()]
    checks = [(*check[:-1], f"{round(float(check[-1]), 4):g}") for check in checks]
    pd.DataFrame(checks, columns=["measure", "scope", "kreis", "age", "value"]).to_csv(
        args.out / "import_checks.csv", index=False, lineterminator="\n")

    # Where the residents outside private households are, by age.
    annual, _, _ = current.county_populations(cells, CODES, ages)
    rows = []
    for sex in "MF":
        for low, high in AGE_RANGES:
            names = [f"{sex}_AGE_{age}" for age in range(low, high + 1)]
            rows.append(dict(sex=sex, age_min=low, age_max=high,
                             census_estimate_percent=100 * (1 - estimate[names].sum().sum()
                                                            / residents[names].sum().sum()),
                             annual_percent=100 * profile[names].sum().sum() / annual[names].sum().sum()))
    pd.DataFrame(rows).round(4).to_csv(args.out / "outside_share_by_age.csv", index=False, lineterminator="\n")

    print("inputs:", {Path(name).name: value for name, value in basis["inputs_sha256"].items()})
    print("census grid", basis["census_grid_sha256"], "manifest", current.digest(args.annual / "manifest.json"))


if __name__ == "__main__":
    main()
