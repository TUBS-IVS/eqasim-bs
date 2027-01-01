"""The verdict: eight rules, each with the limit that was written before the run started.   python judge.py ROOT"""
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
raw = (root / "limits.json").read_bytes()
if f"sha256 limits.json {hashlib.sha256(raw).hexdigest()}" not in (root / "progress.log").read_text():
    sys.exit("the limits changed after the start")
limits, old, new = json.loads(raw), *(json.loads((root / f"metrics-{y}.json").read_text()) for y in (2022, 2025))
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
worst = max(((new["county_wape"][k][f] - old["county_wape"][k][f], k, f) for k in new["county_wape"] for f in new["county_wape"][k]), key=lambda t: t[0])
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
