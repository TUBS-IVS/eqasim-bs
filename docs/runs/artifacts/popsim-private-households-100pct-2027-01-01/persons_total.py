"""Why does the number of persons differ from its rounded target? Exploratory, written after the verdict; it judges nothing.

    python -B persons_total.py RUN_ROOT OUT.csv      (from an eqasim-bs checkout, PYTHONPATH=.; reads trusted files of these runs only)

For the runs a, a2 and b of RUN_ROOT: persons in the unrounded targets, in the rounded targets, needed by the rounded household sizes and
in the finished population, and the deviation from the rounded target split into two groups of 100 m cells. In a cell whose rounded target
has more households than persons the target cannot be met: every household has at least one person.
"""
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

root, out = Path(sys.argv[1]), sys.argv[2]
WORK = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
rows = []
for arm in ("a", "a2", "b"):
    parts = [pd.read_csv(p, dtype={"ZENSUS100m": str}) for p in sorted((root / arm / WORK).glob("batch_*/data/control_totals_ZENSUS100m.csv"))]
    assert len(parts) == 60
    target = pd.concat(parts).set_index("ZENSUS100m", verify_integrity=True)
    ages = [c for c in target if re.match(r"^[MF]_AGE_", c)]
    sizes = sorted(c for c in target if re.match(r"^\d_Person", c))
    households = target[[c for c in target if c.startswith("Insgesamt_Haushalte")][0]]
    assert len(ages) == 22 and len(sizes) == 6 and target[ages].notna().all().all()
    exact = pd.read_parquet(root / f"exact_targets_{arm}.parquet").set_index("ZENSUS100m")
    exact = exact[[c for c in exact if re.match(r"^[MF]_AGE_.*_agg$", c)]]
    assert exact.shape[1] == 22
    stage = list((root / arm / "cache").glob("braunschweig.popsim.stage__*.p"))
    assert len(stage) == 1
    with stage[0].open("rb") as handle:
        people = pickle.load(handle)[["household_id", "ZENSUS100m"]]
    persons = people.ZENSUS100m.value_counts().reindex(target.index, fill_value=0)
    wanted = target[ages].sum(axis=1)
    blocked = households > wanted
    gap = persons - wanted
    with_size = target[sizes].to_numpy()
    rows.append(dict(
        run=arm, persons_unrounded_target=exact.to_numpy().sum(), persons_rounded_target=wanted.sum(), lost_by_rounding=wanted.sum() - exact.to_numpy().sum(),
        persons_needed_by_rounded_sizes=(with_size * np.arange(1, 7)).sum(), households=households.sum(), households_in_a_size_class=with_size.sum(),
        persons=len(people), persons_above_rounded_target=gap.sum(), percent_above_rounded_target=100 * gap.sum() / wanted.sum(),
        percent_off_unrounded_target=100 * (len(people) / exact.to_numpy().sum() - 1),
        cells_with_more_households_than_persons=blocked.sum(), persons_missing_there_at_least=(households - wanted)[blocked].sum(),
        deviation_there=gap[blocked].sum(), deviation_in_all_other_cells=gap[~blocked].sum()))
table = pd.DataFrame(rows).set_index("run").T
table.to_csv(out, float_format="%.4f")
print(table.to_string(float_format=lambda v: f"{v:,.3f}"))
