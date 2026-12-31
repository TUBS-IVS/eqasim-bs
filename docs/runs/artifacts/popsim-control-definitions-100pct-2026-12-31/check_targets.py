"""Do the exact 100 m targets of the arms differ only where they must? Runs before the first batch is solved.

    python check_targets.py exact_targets_today.parquet exact_targets_new.parquet OUT.csv     (from the eqasim-bs checkout)
Same cells, and the same value (1e-6) for every column both arms have: owners and renters, household sizes, ages, employed. Only the
three own building types may be missing in `new`, only the six columns by surroundings may be missing in `today`. Any other difference stops
the queue. The Kreis and 1 km targets are not in these files; they may differ (vocational degree, households with minors).
"""
import sys

import numpy as np
import pandas as pd

from surroundings_columns import FOUR_TENURE, OWN_BUILDING, SURROUNDINGS_BUILDING, fold_exact

today, new = (pd.read_parquet(p).set_index("ZENSUS100m", verify_integrity=True) for p in sys.argv[1:3])
problems, rows = [], []
if not today.index.equals(new.index):
    problems.append("the arms have different cells")
    new = new.reindex(today.index)
fold_exact(today), fold_exact(new)
for frame, name, wanted, others in ((today, "today", OWN_BUILDING, (*FOUR_TENURE, *SURROUNDINGS_BUILDING)), (new, "new", (*FOUR_TENURE, *SURROUNDINGS_BUILDING), ())):
    problems += [f"{name} lacks {c}" for c in wanted if c not in frame] + [f"{name} has {c}" for c in others if c in frame]
expected = {*OWN_BUILDING, *FOUR_TENURE, *SURROUNDINGS_BUILDING}
for column in dict.fromkeys([*today.columns, *new.columns]):
    if column == "ZENSUS1km":
        if not today[column].equals(new[column]):
            problems.append("ZENSUS1km differs")
        continue
    row = dict(column=column, today=today[column].sum() if column in today else np.nan, new=new[column].sum() if column in new else np.nan)
    if column in today and column in new:
        a, b = today[column], new[column]
        row["largest_difference"] = np.abs(a.fillna(0) - b.fillna(0)).max()
        row["cells_missing_in_one_arm"] = int((a.isna() != b.isna()).sum())
        if row["largest_difference"] > 1e-6 or row["cells_missing_in_one_arm"]:
            problems.append(f"{column} differs by up to {row['largest_difference']}, missing in one arm only: {row['cells_missing_in_one_arm']} cells")
    elif column not in expected:
        problems.append(f"only one arm has {column}")
    rows.append(row)
table = pd.DataFrame(rows)
table.to_csv(sys.argv[3], index=False)
print(table.to_string(index=False))
for p in problems:
    print("PROBLEM:", p)
print(f"{len(today)} cells, {int(table.largest_difference.notna().sum())} columns in both arms, {len(problems)} problems")
sys.exit(1 if problems else 0)
