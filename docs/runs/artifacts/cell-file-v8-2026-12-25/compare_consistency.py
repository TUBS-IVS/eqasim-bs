"""Compare the checks of the solver inputs in two PopulationSim work folders, and find the cells behind them.

Usage from the root of the repository: python compare_consistency.py PREVIOUS_WORK_DIR NEW_WORK_DIR OUT_DIR

consistency_checks.csv: one row per check of popsim_input_consistency.csv, summed over all batches.
contradictions_by_cell.csv: households, their sum over the size classes, persons, and the two checks of persons against
household sizes (definition: ``cell_contradictions`` of braunschweig/popsim/input_consistency.py), by the number of
households the cell has in the new file. "filled" are the cells that have households only there.
household_less_batches.csv: per batch and arm, the persons moved out of cells without a household and those left there
(from the stage report in the folder "cache" beside the work folder), and whether the rule before
HOUSEHOLD_LESS_PERSONS_WARN_SHARE warned.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.cwd()))
from braunschweig.popsim import input_consistency as ic  # noqa: E402


def checks(work_dir: Path) -> pd.DataFrame:
    table = pd.read_csv(work_dir / "popsim_input_consistency.csv")
    table = table.assign(amount=table.amount.abs()).groupby(["scope", "check"])[["cells", "amount", "base"]].sum()
    return table.assign(share=table.amount / table.base).round(4)


def cells(work_dir: Path) -> pd.DataFrame:
    files = sorted(work_dir.glob("batch_*/data/control_totals_ZENSUS100m.csv"))
    wanted = ["ZENSUS100m", ic.HH_TOTAL_COLUMN, *ic.SIZE_COLUMNS, *ic.ALL_BAND_COLUMNS]
    table = pd.concat([pd.read_csv(f, usecols=wanted) for f in files]).set_index("ZENSUS100m")
    sizes = table[list(ic.SIZE_COLUMNS)].to_numpy()
    out = pd.DataFrame({"households": table[ic.HH_TOTAL_COLUMN], "in_size_classes": sizes.sum(axis=1),
                        "persons": table[list(ic.ALL_BAND_COLUMNS)].sum(axis=1)})
    judged = (out.households > 0) & (out.persons > 0)
    gap = out.persons - sizes @ np.arange(1, sizes.shape[1] + 1)
    out["below_minimum"] = (-gap).clip(lower=0).where(judged, 0)
    out["above_maximum"] = gap.clip(lower=0).where(judged & (sizes[:, -1] == 0), 0)
    return out


def household_less(work_dir: Path) -> pd.DataFrame:
    (report,) = (work_dir.parent / "cache").glob("braunschweig.popsim.stage__*.cache/census_filtered_report.json")
    table = pd.DataFrame(json.loads(report.read_text(encoding="utf-8"))["household_less_cells"]["batches"])
    persons = [pd.read_csv(work_dir / b / "data/control_totals_ZENSUS100m.csv", usecols=list(ic.ALL_BAND_COLUMNS))
               .to_numpy().sum() for b in table.batch]
    left = table.large_cell_persons + table.persons_in_parents_without_households
    return pd.DataFrame({"batch": table.batch, "persons": persons, "moved": table.persons_moved.round(1),
                         "left": left.round(1), "share_left": (left / persons).round(4),
                         "former_rule_warned": left > 0.5 * (left + table.persons_moved)})


if __name__ == "__main__":
    folders, out_dir = [Path(p) for p in sys.argv[1:3]], Path(sys.argv[3])
    pd.concat(dict(zip(("previous", "new"), map(checks, folders))), axis=1).to_csv(out_dir / "consistency_checks.csv")
    pd.concat(dict(zip(("previous", "new"), map(household_less, folders))), names=["arm", None]).reset_index(
        level="arm").to_csv(out_dir / "household_less_batches.csv", index=False)
    previous, new = map(cells, folders)
    previous = previous.reindex(new.index)
    classes = ["none", "1 to 3", "4 to 6", "7 to 9", "10 to 14", "15 to 29", "30 and more"]
    group = pd.cut(new.households, [-1, 0, 3, 6, 9, 14, 29, np.inf], labels=classes).astype(str)
    group[(previous.households == 0) & (new.households > 0)] = "filled"
    sums = pd.concat({name: t.groupby(group).sum() for name, t in (("previous", previous), ("new", new))}, axis=1)
    sums = sums.loc[["none", "filled", *classes[1:]]]
    sums.insert(0, "cells", group.value_counts())
    sums.loc["all"] = sums.sum()
    sums.astype(int).to_csv(out_dir / "contradictions_by_cell.csv", index_label="households in the new file")
    print(sums.astype(int).to_string())
