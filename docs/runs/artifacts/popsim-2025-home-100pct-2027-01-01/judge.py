"""The verdict: eight rules, each with the limit that was written before the run started.   python judge.py ROOT

ROOT is the folder of the run or its archive, where the log is called progress.txt. Extended after the run: the check of the
rules, of the reviewed cells, of the counts of rule 3 and of the county series. tests/test_popsim_2025_verdict.py replays the verdict from the archive.
"""
import hashlib
import json
import math
import sys
from pathlib import Path

root = Path(sys.argv[1])
sha = lambda name: hashlib.sha256((root / name).read_bytes()).hexdigest()
log = next(path for path in (root / "progress.log", root / "progress.txt") if path.is_file()).read_text(encoding="utf-8")
if f"sha256 limits.json {sha('limits.json')}" not in log:
    sys.exit("the limits changed after the start")
limits, old, new = (json.loads((root / f"{name}.json").read_text(encoding="utf-8")) for name in ("limits", "metrics-2022", "metrics-2025"))
if sha("rules.yml") != limits["rules_sha256"]:
    sys.exit("these are not the rules of the limits")
if f"reviewed_cells_sha256: {sha('reviewed_cells.csv')}" not in (root / "rules.yml").read_text(encoding="utf-8"):
    sys.exit("these are not the reviewed cells of the rules")
for group, number in (("households_lost_or_doubled", 5), ("persons_lost_or_doubled", 4), ("households_in_another_municipality", 3)):
    if not old[group].keys() == new[group].keys() or len(new[group]) != number:
        sys.exit("the counts of rule 3 are not complete")
series = [{(county, family): value for county, group in m["county_wape"].items() for family, value in group.items()} for m in (old, new)]
if not series[0].keys() == series[1].keys() or len(series[0]) != 8 * 19 or not all(math.isfinite(v) for s in series for v in s.values()):
    sys.exit("the county errors of rule 6 are not complete")
rows = []
rule = lambda n, text, value, limit, good: rows.append((n, text, value, limit, bool(good)))
flat = lambda d: sum(v if not isinstance(v, dict) else flat(v) for v in d.values())
rule(1, "areas solved", f"{new['areas_solved']} of {new['areas']}", "all", new["areas_solved"] == new["areas"] and not new["areas_unknown"])
rule(1, "areas with a substitute solution", new["replacement_solutions"], 0, new["replacement_solutions"] == 0)
rule(2, "cells with another number of households", new["household_cells_changed"], 0, new["household_cells_changed"] == 0 and new["households"] == new["rounded_households"])
gap = new["persons"] / new["unrounded_private"] - 1
rule(2, "residents against the target", f"{100 * gap:+.3f} %", f"{100 * limits['rule_2']['maximum_relative_population_error']:.1f} %", abs(gap) <= limits["rule_2"]["maximum_relative_population_error"])
lost = flat(new["households_lost_or_doubled"]) + flat(new["persons_lost_or_doubled"]) + flat(new["households_in_another_municipality"])
rule(3, "households or persons lost, doubled or in another municipality", lost, limits["rule_3"], lost <= limits["rule_3"])
swap = new["swap_square_zones_changed"] + new["swap_county_zones_changed"]
rule(4, "squares and counties whose sums the household swap changed", swap, limits["rule_4"], swap <= limits["rule_4"])
for name, limit in limits["rule_5"].items():
    rule(5, f"error per cell, {name} (2022: {old['cell_wape'][name]:.3f} %)", f"{new['cell_wape'][name]:.3f} %", f"{limit:.3f} %", new["cell_wape"][name] <= limit)
worst = max(((value - series[0][key], *key) for key, value in series[1].items()), key=lambda t: t[0])
rule(6, f"largest increase of a county error ({worst[1]}, {worst[2]})", f"{worst[0]:+.3f} points", f"{limits['rule_6']} points", worst[0] <= limits["rule_6"])
for name, key, text in (("without_building", "without_building", "households without a building"), ("neighbouring_cell", "neighbour", "households in a neighbouring cell")):
    share = new[key] / new["households"]
    rule(7, text, f"{new[key]} = {100 * share:.3f} %", f"{100 * limits['rule_7'][name]:.2f} %", share <= limits["rule_7"][name])
rule(8, "share of one-person households in 115 districts", f"{new['single_pp_synthesis']:.3f} points", f"{limits['rule_8']} points", new["single_pp_synthesis"] <= limits["rule_8"])
for n, text, value, limit, good in rows:
    print(f"{'ok  ' if good else 'FAIL'} rule {n}  {text:75s} {value!s:>22s}   limit {limit}")
passed = all(r[-1] for r in rows)
(root / "verdict.json").write_text(json.dumps(dict(passed=passed, tag=limits["tag"], rows=rows), indent=2))
print("VERDICT:", "all eight rules hold" if passed else "at least one rule fails")
sys.exit(not passed)
