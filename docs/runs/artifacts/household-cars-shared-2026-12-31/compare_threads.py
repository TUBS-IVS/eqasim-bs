"""Are the plans of the standalone choice with shared cars the same for different numbers of threads?"""
import csv, gzip, hashlib, sys
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with gzip.open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


base = Path(sys.argv[1])
runs = sys.argv[2:]
for name in ("output_plans.xml.gz", "output_trips.csv.gz", "input_trips.csv.gz"):
    values = {run: digest(base / run / name) for run in runs if (base / run / name).exists()}
    print(name, "identical" if len(set(values.values())) == 1 else "DIFFERENT", len(values), {r: v[:12] for r, v in values.items()})
