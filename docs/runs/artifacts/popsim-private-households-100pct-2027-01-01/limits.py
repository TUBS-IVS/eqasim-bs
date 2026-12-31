"""Limits for run b, from two runs that differ in the random seed only. Runs before any result of run b is read.

    python -B limits.py OUT_DIR A A2 TARGETS_A TARGETS_A2     (from an eqasim-bs checkout, PYTHONPATH=.)

Reads the results of measure_run.py for both runs. TARGETS_* are their unrounded 100 m targets, which must be identical in every column.
Writes to OUT_DIR
limits.csv  one row per judged measure: rule, measure, unit, value_a, value_a2, difference, spread, limit, holds_if. Values are summed error
            over summed reference (years for the mean age, a share for the others, persons for rule 15); rule 15 has no spread.
spread.csv  sums and spread of every judged and reported measure in its own unit; for the measures by municipality also the median and
            the 95th percentile of the absolute difference between the two runs over the municipalities.
Stops if limits.csv exists: limits are written once.
"""
import sys
from pathlib import Path

import pandas as pd

import judge  # beside this script: the measures of each rule
from braunschweig.analysis.popsim_validation import run_spread
from check_targets import differences, read

SPREAD_FACTOR = 3.0            # ASSUMPTION
RELATIVE_FLOOR = 0.01          # ASSUMPTION: a difference below 1 % of run a does not matter for the model
KREIS_ABSOLUTE_FLOOR = 0.001   # ASSUMPTION: 0.1 percentage points, rule 13
OLDER_FACTOR = 0.5             # rule 15: at most half of run a


def limit_of(rule, value, difference, spread):
    if rule == 13:
        return run_spread.upper_limit(value, difference, spread, factor=SPREAD_FACTOR, relative_floor=0.0, absolute_floor=KREIS_ABSOLUTE_FLOOR)
    if rule == 16:
        return value - SPREAD_FACTOR * spread
    return run_spread.upper_limit(value, difference, spread, factor=SPREAD_FACTOR, relative_floor=RELATIVE_FLOOR)


def main(argv):
    judge.need(len(argv) == 5, "limits.py needs OUT_DIR A A2 TARGETS_A TARGETS_A2")
    folder, first, second = Path(argv[0]), argv[1], argv[2]
    judge.need(not (folder / "limits.csv").exists(), "limits.csv exists already, limits are written once")
    changed = differences(read(argv[3]), read(argv[4]))
    judge.need(not changed, f"the targets of {first} and {second} differ: {changed[:8]}")
    for arm in (first, second):
        for rule, text, value, limit in judge.checks_of(folder, arm):
            if value > limit and rule != 5:  # rule 5 describes what the switch is for; it does not hold without it
                # A run with a replacement solution or a changed sum is still a full population; one with missing parts is not.
                judge.need(rule not in (1, 2, 3) or text.startswith("replacement"), f"run {arm} is not usable, {text}: {value}")
                print(f"WARNING: run {arm} misses rule {rule}, {text}: {value}")
    older = {arm: judge.values_of(folder, arm)[judge.OLDER] for arm in (first, second)}  # also checks that both tables are complete

    by_area = {arm: pd.read_csv(folder / f"by_area_{arm}.csv") for arm in (first, second)}
    values = run_spread.relative_to_reference(run_spread.area_spread(by_area[first], by_area[second])).set_index("measure")
    rows = []
    for rule, measures in sorted({**judge.AREA_MEASURES, 15: (judge.OLDER,)}.items()):
        for measure in measures:
            if rule == 15:
                a, a2, spread = older[first], older[second], None
                limit = OLDER_FACTOR * a
            else:
                a, a2, spread = values.loc[measure, ["value_first", "value_second", "spread"]]
                limit = limit_of(rule, a, a2 - a, spread)
            rows.append(dict(rule=rule, measure=measure, unit=judge.unit_of(measure), value_a=a, value_a2=a2, difference=a2 - a, spread=spread, limit=limit,
                             holds_if="below" if rule == 16 else "at most"))
    limits = pd.DataFrame(rows)

    reported = {arm: pd.read_csv(folder / f"reported_{arm}.csv") for arm in (first, second)}
    tables = []
    for kind, runs in (("judged", by_area), ("reported", reported)):
        tables.append(run_spread.area_spread(runs[first], runs[second]).assign(kind=kind))
    table = pd.concat(tables, ignore_index=True)
    table.loc[table.areas == 1, "spread"] = None  # one value for the region: there is a difference, but no spread
    table["three_spreads_percent_of_first"] = 100 * SPREAD_FACTOR * table.spread / table["first"].where(table["first"] > 0)
    both = reported[first].merge(reported[second], on=["measure", "area"], suffixes=("", "_second"), validate="one_to_one")
    towns = both[both.measure.str.startswith("municipality_")]
    gap = (towns.error_second - towns.error).abs().groupby(towns.measure)
    table["median_abs_difference_per_municipality"] = table.measure.map(gap.median())
    table["p95_abs_difference_per_municipality"] = table.measure.map(gap.quantile(0.95))
    table.to_csv(folder / "spread.csv", index=False)
    limits.to_csv(folder / "limits.csv", index=False)
    print(table.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(limits.to_string(index=False, float_format=lambda v: f"{v:.6f}"))
    print(f"limits.csv written: {len(limits)} rows")


if __name__ == "__main__":
    main(sys.argv[1:])
