"""Checks 3 and 4 of the measurement of shared household cars, from the logs of the 1 % runs (aggregates only).

    python evaluate.py RUN_LOG ONE_THREAD_LOG CAR_USE_ON.json OUT.json

Check 4 extrapolates to the full population on 56 threads. The one-thread log gives the seconds of one day choice for the
sharing and of one ordinary day choice without competition between threads; their ratio, times the 0.15 thread seconds of
an ordinary choice at full size (56,458 plans in 148 s on 56 threads, iteration 1 of prod100_cold_20261205), gives the
seconds of a day choice for the sharing at full size. The number of choices grows with the sampling rate.
"""
import json
import re
import sys
from datetime import datetime

FULL_THREADS, FULL_ORDINARY_S, SCALE = 56, 0.15, 100
LINE = re.compile(r"Resident households=(\d+), repairs=(\d+), extra DMC evaluations=(\d+), choiceHouseholds=(\d+), "
                  r"evaluationSeconds=([\d.]+), wallSeconds=([\d.]+), threads=(\d+), unresolved=(\d+), driverHouseholds=(\d+)")
KEYS = ("households", "repairs", "evaluations", "choice_households", "evaluation_s", "wall_s", "threads", "unresolved",
        "driver_households")


def passes(path):
    """One dict per pass of the coordinator: the standalone one first, then one per iteration."""
    with open(path, errors="replace") as handle:
        return [dict(zip(KEYS, (float(x) if "." in x else int(x) for x in found.groups())))
                for found in map(LINE.search, handle) if found]


def ordinary_choice(path):
    """Plans and wall seconds of the ordinary standalone mode choice of a one-thread log."""
    begin, end, plans = None, None, None
    with open(path, errors="replace") as handle:
        for line in handle:
            found = re.search(r"Splitting (\d+) plans", line)
            if found:
                plans, begin = int(found.group(1)), line[:23]
            elif "Standalone mode choice:" in line and "trips" in line:
                end = line[:23]
    stamp = [datetime.strptime(text, "%Y-%m-%dT%H:%M:%S,%f") for text in (begin, end)]
    return plans, (stamp[1] - stamp[0]).total_seconds()


run, single = passes(sys.argv[1]), passes(sys.argv[2])[0]
plans, seconds = ordinary_choice(sys.argv[2])
assert single["threads"] == 1
car_use = json.load(open(sys.argv[3]))
ordinary_s, sharing_s = seconds / plans, single["evaluation_s"] / single["evaluations"]
other_s = single["wall_s"] - single["evaluation_s"]  # checks and reading of the days, one thread, 1 % sample


def full_minutes(evaluations):
    return SCALE * evaluations * sharing_s / ordinary_s * FULL_ORDINARY_S / FULL_THREADS / 60


before, loop = run[:2], run[2:]
result = {
    "passes": run,
    "one_thread": {"ordinary_plans": plans, "ordinary_s_per_plan": ordinary_s, "sharing_s_per_choice": sharing_s,
                   "ratio": sharing_s / ordinary_s, "seconds_beside_the_choices": other_s, "pass": single},
    "check_3_households_over_stock_unmarked": car_use["households_over_stock_unmarked"],
    "check_4": {
        "choices_before_iteration_0": sum(p["evaluations"] for p in before),
        "full_minutes_before_iteration_0": full_minutes(sum(p["evaluations"] for p in before)),
        "most_choices_in_an_iteration": max(p["evaluations"] for p in loop) if loop else None,
        "full_minutes_per_iteration": full_minutes(max(p["evaluations"] for p in loop)) if loop else None,
        "full_minutes_beside_the_choices_per_pass_on_one_thread": SCALE * other_s / 60,
        "largest_unresolved_share": max(p["unresolved"] / p["driver_households"] for p in run),
        "most_unresolved_households": max(p["unresolved"] for p in run)},
}
with open(sys.argv[4], "w") as handle:
    json.dump(result, handle, indent=2)
print(json.dumps({key: value for key, value in result.items() if key != "passes"}, indent=1))
for number, one in enumerate(run):
    print("standalone" if number == 0 else f"iteration {number - 1}", one)
