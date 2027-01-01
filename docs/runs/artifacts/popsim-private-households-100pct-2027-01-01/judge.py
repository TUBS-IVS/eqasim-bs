"""The 16 rules of preregistration.yml, applied to the result files of measure_run.py. Nothing else is judged here.

    python -I judge.py OUT_DIR A B

Reads limits.csv (limits.py) and stops when it is missing or when queue.log, beside OUT_DIR, does not hold its checksum exactly once: the limits
have to be fixed before anything of run B is read. Reads by_area_A.csv, by_area_B.csv, older_by_county_A.csv, older_by_county_B.csv,
checks_A.json and checks_B.json. The value of a measure is its summed error over its summed reference. A missing, doubled or empty row
stops the script; nothing is filled in and nothing is rounded before a comparison. Writes rules.csv; the last line printed is the verdict.
"""
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import pandas as pd

AREAS, CELLS_WITH_HOMES_ONLY = 60, 92
MAX_PERSONS_OFF_TARGET, MAX_PERSONS_IN_HOMES = 0.001, 100
KREIS_FAMILIES = (
    "beruflabschluss", "economic_status", "education_band", "employed", "employment_status", "escort_participation", "has_ebike",
    "leisure_participation", "number_of_bicycles", "number_of_cars", "own_work_by_status", "pt_ticket_group4", "school_age", "schulabschluss",
    "student_season_ticket", "student_work_leg", "trip_class", "work_by_employment", "work_time_class")
# Measures of by_area_ARM.csv that each rule reads. Rule 15 reads older_by_county_ARM.csv.
AREA_MEASURES = {
    6: ("age_no_homes",), 7: ("persons_no_homes",), 8: ("mean_age",), 9: ("persons_per_household",), 10: ("sizes_published",), 11: ("tenure",),
    12: ("employed_no_homes", *(f"employed_{b}_no_homes" for b in ("16_29", "30_39", "40_49", "50_59", "60plus"))),
    13: tuple(f"kreis_{f}" for f in KREIS_FAMILIES),
    14: ("home_mean_age", "home_persons_per_household", "home_sizes_published"), 16: ("home_persons_private",)}
OLDER = "persons_65plus_by_county"
LIMITED = {(rule, m) for rule, measures in {**AREA_MEASURES, 15: (OLDER,)}.items() for m in measures}


def need(condition, message):
    if not condition:
        raise SystemExit(f"judge: STOP: {message}")


def unit_of(measure):
    return "years" if measure.endswith("mean_age") else "persons" if measure == OLDER else "share"


def values_of(folder, arm):
    """Value of every judged measure of one run; stops on a missing, doubled, empty or unknown row."""
    table = pd.read_csv(folder / f"by_area_{arm}.csv")
    need(table[["measure", "area", "error", "reference"]].notna().all().all(), f"empty values in by_area_{arm}.csv")
    need(not table.duplicated(["measure", "area"]).any(), f"doubled rows in by_area_{arm}.csv")
    wanted = {m for rule in AREA_MEASURES.values() for m in rule}
    need(set(table.measure) == wanted, f"by_area_{arm}.csv: missing or unknown measures {sorted(wanted ^ set(table.measure))}")
    group = table.groupby("measure")
    need((group.size() == AREAS).all() and table.area.nunique() == AREAS, f"by_area_{arm}.csv does not cover {AREAS} areas in every measure")
    total = group[["error", "reference"]].sum()
    need((total.reference > 0).all(), f"by_area_{arm}.csv: a measure without a reference")
    older = pd.read_csv(folder / f"older_by_county_{arm}.csv", dtype={"county": str})
    need(len(older) == 8 and older.county.is_unique and older.notna().all().all(), f"older_by_county_{arm}.csv does not hold eight counties")
    return {**(total.error / total.reference).to_dict(), OLDER: float((older.persons_65plus - older.official_65plus).abs().sum())}


def checks_of(folder, arm):
    """Rows (rule, text, value, limit) of rules 1 to 5. All hold if value <= limit, only the number of areas is a "missing" count."""
    c = json.loads((folder / f"checks_{arm}.json").read_text())
    need(c["cells_with_homes_and_no_household"] == CELLS_WITH_HOMES_ONLY, f"{c['cells_with_homes_and_no_household']} cells with homes only, rule 5 speaks of 92")
    rows = [
        (1, "solver areas not solved", AREAS - c["areas_solved"] + c["areas_unknown"], 0),
        (1, "replacement solutions when the weights were made whole numbers", c["replacement_solutions"], 0),
        (2, "cells with another number of households than the rounded target", c["cells_with_another_number_of_households"], 0),
        (2, "persons of the region off their rounded target, share",
         abs(c["persons"] - c["persons_rounded_target"]) / c["persons_rounded_target"], MAX_PERSONS_OFF_TARGET),
        (3, "households lost or doubled", sum(c["households_lost_or_doubled"].values()), 0),
        (3, "persons lost or doubled", sum(c["persons_lost_or_doubled"].values()), 0),
        (3, "households in another municipality", sum(c["households_in_another_municipality"].values()), 0),
        (4, "sums per 1 km square changed by the swap", c["swap_square_sums_changed"], 0),
        (4, "sums per county changed by the swap", c["swap_county_sums_changed"], 0),
        (5, "persons at home in cells with homes and no household", c["persons_at_home_in_these_cells"], MAX_PERSONS_IN_HOMES)]
    need(all(math.isfinite(value) for _, _, value, _ in rows), f"empty values in checks_{arm}.json")
    return rows


def read_limits(folder):
    path, log = folder / "limits.csv", folder.resolve().parent / "queue.log"
    need(path.is_file(), "limits.csv is missing: the limits have to be fixed from the first two runs before this run is read")
    need(log.is_file(), f"{log.name} is missing")
    logged = re.findall(r"sha256 limits\.csv ([0-9a-f]{64})\s*$", log.read_text(encoding="utf-8"), flags=re.MULTILINE)
    need(logged == [hashlib.sha256(path.read_bytes()).hexdigest()], f"queue.log does not hold the checksum of limits.csv exactly once ({len(logged)} entries)")
    limits = pd.read_csv(path)
    need(limits[["rule", "measure", "value_a", "limit", "holds_if"]].notna().all().all(), "empty values in limits.csv")
    found = list(zip(limits.rule, limits.measure))
    need(len(found) == len(set(found)) and set(found) == LIMITED, f"limits.csv: missing, doubled or unknown rows {sorted(set(found) ^ LIMITED)}")
    need(limits.holds_if.eq(limits.rule.map(lambda r: "below" if r == 16 else "at most")).all(), "limits.csv compares a rule the wrong way")
    return limits


def main(argv):
    need(len(argv) == 3, "three arguments: OUT_DIR A B")
    folder, first, judged = Path(argv[0]), argv[1], argv[2]
    limits = read_limits(folder)  # before anything of the judged run is opened
    before, after = values_of(folder, first), values_of(folder, judged)
    rows = [dict(rule=rule, measure=text, unit="count" if "share" not in text else "share", value_a=a, limit=limit, value_b=b, holds=b <= limit)
            for (rule, text, b, limit), (_, _, a, _) in zip(checks_of(folder, judged), checks_of(folder, first))]
    for row in limits.itertuples():
        need(math.isclose(row.value_a, before[row.measure], rel_tol=1e-9), f"limits.csv was made from other results of run {first}: {row.measure}")
        value = after[row.measure]
        holds = value < row.limit if row.holds_if == "below" else value <= row.limit
        rows.append(dict(rule=row.rule, measure=row.measure, unit=unit_of(row.measure), value_a=row.value_a, limit=row.limit, value_b=value, holds=holds))
    table = pd.DataFrame(rows).sort_values("rule", kind="stable")
    need(sorted(table.rule.unique()) == list(range(1, 17)) and table.value_b.notna().all(), "not every rule was judged")
    table.to_csv(folder / "rules.csv", index=False)
    shown = table.copy()
    percent = (shown.unit == "share").to_numpy()
    shown.loc[percent, ["value_a", "limit", "value_b"]] *= 100
    print(shown.assign(unit=shown.unit.replace("share", "percent")).to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    missed = sorted(int(r) for r in table[~table.holds].rule.unique())
    print("VERDICT:", "all 16 rules hold, the switch becomes the recommended default for 2022" if not missed
          else f"rules missed: {missed}; the switch stays off and the person responsible for the project decides")


if __name__ == "__main__":
    main(sys.argv[1:])
