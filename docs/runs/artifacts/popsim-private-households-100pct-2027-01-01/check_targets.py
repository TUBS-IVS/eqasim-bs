"""Do the unrounded 100 m targets of the runs fit together? Runs before the first batch is solved.

    python -B check_targets.py TARGETS_A TARGETS_A2 TARGETS_B     (from an eqasim-bs checkout, PYTHONPATH=.)

Runs a and a2 differ in the random seed only and the targets are not drawn, so the two tables must be identical in every column. Run b
must have the same cells and columns, the same owners, renters and households, and other age targets: with the same ones the switch did nothing.
limits.py uses `differences` again before it writes a limit.
"""
import sys

import numpy as np
import pandas as pd


def read(path):
    return pd.read_parquet(path).set_index("ZENSUS100m", verify_integrity=True)


def differences(first, second):
    """Names of the columns that are not identical (a blank equals a blank); other cells or columns come first."""
    problems = [] if first.index.equals(second.index) else ["other cells or another order of the cells"]
    problems += [f"{c} is in one table only" for c in first.columns.symmetric_difference(second.columns)]
    return problems or [c for c in first.columns if not first[c].equals(second[c])]


def main(argv):
    a, a2, b = (read(p) for p in argv)
    problems = [f"a and a2: {p}" for p in differences(a, a2)]
    if not a.index.equals(b.index) or set(a.columns) != set(b.columns):
        problems.append("a and b have other cells or columns")
    else:
        fixed = [c for c in a.columns if "Tenure" in c or c.startswith("Insgesamt_Haushalte")]
        gap = (a[fixed].fillna(0) - b[fixed].fillna(0)).abs().max()
        problems += [f"a and b: {c} differs by up to {v} households" for c, v in gap[gap > 1e-6].items()]
        ages = [c for c in a.columns if c[:6] in ("M_AGE_", "F_AGE_") and c.endswith("_agg")]
        persons = a[ages].sum(axis=1) - b[ages].sum(axis=1)
        print(f"age targets of b: {int((persons.abs() > 1e-6).sum())} cells with another number of persons, {persons.sum():.1f} persons less than a")
        if not (np.abs(persons) > 1e-6).any():
            problems.append("a and b have the same age targets, the switch did nothing")
    if problems:
        raise SystemExit("check_targets: STOP: " + "; ".join(problems[:8]))
    print(f"{len(a)} cells, {len(a.columns)} columns, a and a2 identical")


if __name__ == "__main__":
    main(sys.argv[1:])
