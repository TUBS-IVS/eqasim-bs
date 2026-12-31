"""The eleven rules of preregistration.yml, read from the result files of the evaluation. Nothing else is judged here.

    python -I judge.py EVAL_DIR OLD NEW OUT.csv
EVAL_DIR holds yardstick.csv, group_errors_100m.csv, control_errors.csv (evaluate_arms.py with the arms OLD_off, OLD_on, NEW_off,
NEW_on), compare/metrics.csv (compare_cell_files.py with the arms OLD, NEW), donors_OLD.csv and donors_NEW.csv (donor_fit; its shares
are fractions between 0 and 1 and are shown here in percent). All values are for the whole region. A missing, doubled or
empty row stops the script; nothing is filled in and nothing is rounded before the comparison.
"""
import sys
from pathlib import Path

import pandas as pd

folder, old, new, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
OLD_ON, NEW_ON, OLD_OFF, NEW_OFF = f"{old}_on", f"{new}_on", f"{old}_off", f"{new}_off"
rows = []


def add(rule, measure, before, after, limit, passed):
    values = [float(v) for v in (before, after, limit)]
    assert all(v == v and abs(v) != float("inf") for v in values), (rule, measure, values)
    rows.append(dict(rule=rule, measure=measure, today=values[0], new=values[1], limit=values[2], passed=bool(passed)))


def one(frame, **where):
    for column, value in where.items():
        frame = frame[frame[column] == value]
    assert len(frame) == 1, (where, len(frame))
    return frame.iloc[0]


def at_most(rule, measure, before, after, factor):
    add(rule, measure, before, after, before * factor, after <= before * factor)


yard = pd.read_csv(folder / "yardstick.csv")
groups = pd.read_csv(folder / "group_errors_100m.csv")
controls = pd.read_csv(folder / "control_errors.csv")
compare = pd.read_csv(folder / "compare" / "metrics.csv")
donors = {arm: pd.read_csv(folder / f"donors_{arm}.csv") for arm in (old, new)}

# Rules 1 and 2: finished population, published values, cells with modelled persons in both arms.
for rule, column, text in ((1, "m1_years", "mean age per cell, error in years"), (2, "m2_percent", "persons per household, error in percent")):
    a, b = (one(yard, arm=arm, area="all", cells_used="common")[column] for arm in (OLD_ON, NEW_ON))
    at_most(rule, text, a, b, 1.03)

# Rules 3 and 4: finished population against the published counts.
for rule, measure, text in ((3, "sizes_published", "published household sizes, summed deviation in households"),
                            (4, "residents_published", "published residents per cell, summed deviation in persons")):
    row = one(compare, phase="population", area="all", measure=measure)
    at_most(rule, text, row[old], row[new], 1.03)

# Rules 5 and 6: finished population, both arms against the same unrounded targets (those of the old arm).
exact = groups[(groups.targets == "exact") & (groups.area == "all") & (groups.targets_of == OLD_OFF)]


def pair(group):
    a, b = (one(exact, arm=arm, group=group) for arm in (OLD_ON, NEW_ON))
    assert abs(a.target - b.target) < 1e-3, (group, a.target, b.target)
    return a.wape_percent, b.wape_percent


at_most(5, "owners and renters per cell, deviation in percent", *pair("tenure"), 1.03)
a, b = pair("tenure per km2")
add(5, "owners and renters per km2, deviation in percent", a, b, 1.0, b <= 1.0)
at_most(6, "employed per cell, all age groups, deviation in percent", *pair("employed"), 1.03)
bands = sorted(g for g in exact.group.unique() if g.startswith("employed: "))
assert len(bands) == 5, bands
for band in bands:
    at_most(6, f"{band.replace('EMPLOYED_', '').replace('_agg', '')}, deviation in percent", *pair(band), 1.10)

# Rule 7: solved batches before the swap, every arm against its own targets, summed over the batch and Kreis parts.
kreis = controls[(controls.geography == "KREIS") & controls.arm.isin([OLD_OFF, NEW_OFF])]
assert kreis.family.notna().all() and (kreis.family != "none").all(), sorted(kreis[kreis.family.isna() | (kreis.family == "none")].control.unique())
names = {arm: set(kreis[kreis.arm == arm].control) for arm in (OLD_OFF, NEW_OFF)}
assert names[OLD_OFF] and names[OLD_OFF] == names[NEW_OFF], f"different Kreis controls: {names[OLD_OFF] ^ names[NEW_OFF]}"
sums = kreis.groupby(["family", "arm"])[["abs_error", "target"]].sum()
percent = (100 * sums.abs_error / sums.target).unstack("arm")
for family in percent.index:
    a, b = percent.loc[family, OLD_OFF], percent.loc[family, NEW_OFF]
    add(7, f"Kreis controls {family}, deviation in percent", a, b, a + 0.2, b <= a + 0.2)

# Rule 8: rules 1 to 3 again after the home placement.
for measure, text in (("mean_age_years", "mean age per cell, error in years"), ("mean_size_percent", "persons per household, error in percent"),
                      ("sizes_published", "published household sizes, summed deviation in households")):
    row = one(compare, phase="homes", area="all", measure=measure)
    at_most(8, f"after placement: {text}", row[old], row[new], 1.03)

# Rules 9 to 11: donors of the finished population.
region = {arm: one(donors[arm], scope="region") for arm in (old, new)}
for arm in (old, new):
    for column in ("share_other_surroundings", "share_with_proxy_member"):
        assert 0 <= region[arm][column] <= 1, (arm, column, region[arm][column])
a, b = (100 * region[arm].share_other_surroundings for arm in (old, new))
add(9, "donor from other surroundings than the cell, percent of households", a, b, 10.0, b <= 10.0)
a, b = (region[arm].effective_donors for arm in (old, new))
add(10, "effective number of donors", a, b, a * 1.10, b >= a * 1.10)
a, b = (100 * region[arm].share_with_proxy_member for arm in (old, new))
add(11, "households with a member answered for by proxy, percent", a, b, 7.0, b >= 7.0)

table = pd.DataFrame(rows)
assert sorted(table.rule.unique()) == list(range(1, 12))
table.to_csv(out, index=False)
print(table.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
missed = sorted(int(r) for r in table[~table.passed].rule.unique())
print("VERDICT:", "all eleven rules hold, the new state becomes the default" if not missed
      else f"rules missed: {missed}; everything stays switched off and the owner decides")
