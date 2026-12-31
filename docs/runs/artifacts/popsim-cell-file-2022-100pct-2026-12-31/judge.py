"""The ten conditions of preregistration.yml, read from the result files of the evaluation.

    python -I judge.py EVAL_DIR COMPARE_CSV SMALL_CELLS_TXT DISTRICTS_TXT OLD NEW OUT.csv [ARM_NEW]
EVAL_DIR: output of evaluate_arms.py (arms OLD_off, OLD_on, NEW_off, NEW_on). COMPARE_CSV: metrics.csv of
compare_cell_files.py. SMALL_CELLS_TXT: output of small_cells_population.py. DISTRICTS_TXT: output of
districts_large_households.py. A missing row stops the script; nothing is filled in.
"""
import ast
import re
import sys
from pathlib import Path

import pandas as pd

folder, old, new = Path(sys.argv[1]), sys.argv[5], sys.argv[6]
arm_old, arm_new = f"{old}_on", sys.argv[8] if len(sys.argv) > 8 else f"{new}_on"
TOLERANCE = 1.03
rows = []


def add(number, what, before, after, limit, passed):
    rows.append(dict(condition=number, measure=what, v_old=before, v_new=after, limit=limit, passed=bool(passed)))


def one(frame, **where):
    for column, value in where.items():
        frame = frame[frame[column] == value]
    assert len(frame) == 1, (where, len(frame))
    return frame.iloc[0]


yard = pd.read_csv(folder / "yardstick.csv")
for number, column, unit in ((1, "m1_years", "mean age per cell, years"), (2, "m2_percent", "persons per household, percent")):
    for area in ("all", "ladder"):
        a, b = (float(one(yard, arm=arm, area=area, cells_used="common")[column]) for arm in (arm_old, arm_new))
        add(number, f"{unit}, {area}", a, b, a * TOLERANCE, b <= a * TOLERANCE)

sums = pd.read_csv(folder / "swap_sums.csv")
for zones in ("1km", "kreis"):
    row = one(sums, with_swap=arm_new, zones=zones, controls="100 m controls")
    assert bool(row.same_targets)
    add(3, f"zones with a changed sum of a 100 m control, {zones}", None, int(row.zones_that_differ), 0, row.zones_that_differ == 0)

groups = pd.read_csv(folder / "group_errors_100m.csv")
own = {arm: groups[(groups.arm == arm) & (groups.targets_of == arm) & (groups.targets == "exact") & (groups.area == "ladder")]
       for arm in (arm_old, arm_new)}
for group, limit in (("tenure", 7.840), ("building_type", 7.974)):
    a, b = (float(one(own[arm], group=group).wape_percent) for arm in (arm_old, arm_new))
    add(4, f"{group}, ladder, percent", a, b, limit, b <= limit)
bands = sorted(g for g in own[arm_new].group.unique() if g.startswith("employed"))
assert len(bands) == 6, bands
for group in bands:
    a, b = (float(one(own[arm], group=group).wape_percent) for arm in (arm_old, arm_new))
    limit = a * TOLERANCE if a > 17.079 else 17.079
    add(5, f"{group}, ladder, percent", a, b, limit, b <= limit)

wrong = ast.literal_eval(re.search(r"\(condition 6\): (\{.*\})", Path(sys.argv[3]).read_text(encoding="utf-8")).group(1))
add(6, "households in cells of the wrong size class", wrong[arm_old], wrong[arm_new], wrong[arm_old] * TOLERANCE,
    wrong[arm_new] <= wrong[arm_old] * TOLERANCE)

compare = pd.read_csv(sys.argv[2])
for number, phase, measure in ((7, "population", "sizes_published"), (9, "homes", "mean_age_years"),
                               (9, "homes", "mean_size_percent"), (9, "homes", "sizes_published")):
    row = one(compare, phase=phase, area="all", measure=measure)
    add(number, f"{measure}, all, {phase}", row[old], row[new], row[old] * TOLERANCE, row[new] <= row[old] * TOLERANCE)

text = Path(sys.argv[4]).read_text(encoding="utf-8")
low, high = (float(v) for v in re.search(r"95 % \[([-+.\d]+), ([-+.\d]+)\]", text).groups())
before, after = (float(v) for v in re.search(r"error A ([\d.]+) households .*?, B ([\d.]+)", text).groups())
add(8, f"households of 5+ persons, Braunschweig districts, change [{low:+.1f}, {high:+.1f}]", before, after, "lower end <= 0", low <= 0)

row = one(compare, phase="population", area="all", measure="residents_published")
add(10, f"residents per cell, all, change [{row.low:+.0f}, {row.high:+.0f}]", row[old], row[new], "upper end < 0", row.high < 0)

table = pd.DataFrame(rows).sort_values("condition", kind="stable")
table.to_csv(sys.argv[7], index=False)
print(table.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
harm = table[(table.condition < 10) & ~table.passed]
print("no harm, conditions 1 to 9:", "all hold" if harm.empty else f"missed: {sorted(set(harm.condition))}")
print("benefit, condition 10:", "shown" if table[table.condition == 10].passed.all() else "not shown")
print("DECISION:", "the new file becomes the production file" if table.passed.all() else "production stays on v8")
