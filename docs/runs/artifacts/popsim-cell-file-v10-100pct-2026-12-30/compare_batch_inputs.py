"""Which inputs of the 60 PopulationSim batches differ between two runs? Reads only, prints aggregates.

    python -I compare_batch_inputs.py BATCHES_A BATCHES_B
"""
import hashlib
import sys
from pathlib import Path

import pandas as pd

a, b = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()


def inputs(root):
    return {p.relative_to(root).as_posix(): p for part in ("data", "configs") for p in root.glob(f"batch_*/{part}/**/*") if p.is_file()}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


x, y = inputs(a), inputs(b)
assert set(x) == set(y), sorted(set(x) ^ set(y))[:5]
same, count, changed = {}, {}, {}
for name in sorted(x):
    kind = name.split("/", 1)[1]
    equal = digest(x[name]) == digest(y[name])
    count[kind] = count.get(kind, 0) + 1
    same[kind] = same.get(kind, 0) + equal
    if equal:
        continue
    left, right = pd.read_csv(x[name]), pd.read_csv(y[name])
    assert list(left.columns) == list(right.columns) and len(left) == len(right), name
    for column in left:
        differs = left[column].ne(right[column]) & ~(left[column].isna() & right[column].isna())
        if differs.any():
            entry = changed.setdefault((kind, column), [0, 0.0])
            entry[0] += int(differs.sum())
            entry[1] += float((right[column] - left[column]).sum())
print(f"{len(x)} input files in {len({n.split('/')[0] for n in x})} batches of each run")
for kind in sorted(count):
    print(f"  {kind}: identical in {same[kind]} of {count[kind]} batches")
print("changed columns (rows changed, change of the sum):")
for (kind, column), (rows, total) in changed.items():
    print(f"  {kind} {column}: {rows}, {total:+.1f}")
