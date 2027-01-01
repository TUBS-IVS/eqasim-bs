"""Reported, not judged: the measures of reported_ARM.csv summed over the region, for the runs a, a2 and b side by side.

    python -I reported_region.py EVAL_DIR OUT.csv

reported_ARM.csv itself stays on the run server: three municipalities have fewer than four households, so their rows would describe single
synthetic households. Here every measure is summed over its areas; a measure with a reference is also given as error over reference.
"""
import sys
from pathlib import Path

import pandas as pd

folder, out = Path(sys.argv[1]), sys.argv[2]
parts = {}
for arm in ("a", "a2", "b"):
    table = pd.read_csv(folder / f"reported_{arm}.csv")
    assert table[["measure", "area", "error", "reference"]].notna().all().all() and not table.duplicated(["measure", "area"]).any(), arm
    parts[arm] = table.groupby("measure", sort=False)[["error", "reference"]].sum()
assert parts["a"].index.equals(parts["a2"].index) and parts["a"].index.equals(parts["b"].index)
result = pd.DataFrame({f"{column}_{arm}": part[column] for column in ("error", "reference") for arm, part in parts.items()})
for arm in parts:
    result[f"percent_{arm}"] = 100 * result[f"error_{arm}"] / result[f"reference_{arm}"].where(result[f"reference_{arm}"] > 0)
result.rename(columns=lambda c: c.replace("error_", "value_")).to_csv(out, float_format="%.6f")
print(result.to_string(float_format=lambda v: f"{v:,.3f}"))
