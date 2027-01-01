"""The limits of the eight rules as numbers, written before the run starts. Run in the checkout: PYTHONPATH=. python -B limits.py ROOT

Rule 5 compares the error of finished cells with the accepted run of 2022. Part of this error is rounding to whole households and persons,
and that part is larger in 2025 (more cells with few people). A limit of 1.05 times the value of 2022 would count it as a loss of quality:
    limit = 1.05 * error 2022 + (rounding error 2025 - rounding error 2022)
"""
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd
import yaml

root = Path(sys.argv[1])
ref = Path.home() / "runs/popsim_private_households_20270101"
sys.path.insert(0, str(ref))
import measure_run as m

tag = (root / "tag.txt").read_text().strip()
rules = yaml.safe_load((root / "rules.yml").read_text())["pair"]["rules"]
GROUPS = {"household_size": list(m.SIZES), "age": list(m.AGE_BANDS), "persons": None, "tenure": list(m.PLAIN_TENURE), "employed": list(m.EMPLOYED)}
before = json.loads((root / "metrics-2022.json").read_text())
rounding = {}
for year, work, exact in ((2022, ref / "b/eqasim-bs/eqasim-data/popsim_work_allfeat_opt", ref / "exact_targets_b.parquet"),
                          (2025, root / f"targets/popsim_work_bs_2025_{tag}", root / "exact_targets_2025.parquet")):
    m.WORK = work  # an absolute path replaces the run folder
    solver = m.Solver(ref / "b")
    cells = pd.DataFrame(index=solver.walk.index)
    own = m.read_targets(exact, cells, {}, "own")
    whole = m.both_sexes(m.fold_tenure(m.without_suffix(solver.targets("ZENSUS100m"), "ZENSUS100m").droplevel(0).reindex(cells.index)))
    rounding[year] = {}
    for name, columns in GROUPS.items():
        a, b = (whole[m.AGE_BANDS].sum(axis=1), own[m.AGE_BANDS].sum(axis=1)) if columns is None else (whole[columns], own[columns])
        rounding[year][name] = float(100 * abs(a.to_numpy() - b.to_numpy()).sum() / b.to_numpy().sum())
ratio = rules[5]["maximum_ratio_to_2022"]
error = before["cell_wape"]
limits = dict(tag=tag, reference_run=str(ref / "b"), rounding=rounding,
              rule_1=dict(solved_fraction=1.0, integerization_fallbacks=0),
              rule_2=dict(maximum_relative_population_error=rules[2]["maximum_absolute_relative_population_error"]),
              rule_3=0, rule_4=0,
              rule_5={k: ratio * error[k] + rounding[2025][k] - rounding[2022][k] for k in GROUPS},
              rule_6=rules[6]["maximum_increase_percentage_points"],
              rule_7=dict(without_building=rules[7]["maximum_share_without_building"], neighbouring_cell=rules[7]["maximum_share_neighbouring_cell"]),
              rule_8=rules[8]["maximum_percentage_points"],
              rules_sha256=hashlib.sha256((root / "rules.yml").read_bytes()).hexdigest())
out = root / "limits.json"
with out.open("x") as f:
    json.dump(limits, f, indent=2)
print(pd.DataFrame({"2022 finished": error, "2022 rounding": rounding[2022], "2025 rounding": rounding[2025], "limit 2025": limits["rule_5"]}).round(3).to_string())
