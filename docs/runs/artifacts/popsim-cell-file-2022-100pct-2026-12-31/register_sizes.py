"""One- and two-person households over the 74 districts of Braunschweig: finished populations against the city statistics.

    python -I register_sizes.py VALIDATION_DIR COMPARE_DIR
Same sources as districts_large_households.py (condition 8). Mean absolute error of a share over the districts, each district
once or weighted by its households or residents. Interval of the change: 95 %, districts resampled. The city prints the share
of residents by household size in whole percent; the interval does not cover this rounding.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pdfplumber

val, folder = Path(sys.argv[1]), Path(sys.argv[2])
in_two = {}  # percent of the residents who live in two-person households
with pdfplumber.open(val / "HHGEN-2022.pdf") as doc:
    for line in doc.pages[14].extract_text().splitlines():
        m = re.match(r"^(\d\d) (.+?) ((?:\d+ ?){4,5})$", line)
        if m:
            in_two[m.group(1)] = float(m.group(3).split()[1])
ref = pd.read_csv(val / "households/hhgen_districts.csv", dtype={"district_id": str}).query("year == 2022").set_index("district_id").sort_index()
assert len(ref) == 74 and sorted(in_two) == ref.index.tolist()
links = pd.read_parquet(val / "geography/crosswalk.parquet")
sizes = [f"members{i}" for i in range(1, 7)]
pick = np.random.default_rng(20261230).integers(0, 74, (20000, 74))


def districts(path):
    cells = pd.read_parquet(path)[[*sizes, "persons"]].reindex(links.cell_id).fillna(0).mul(links.weight.to_numpy(), axis=0)
    return cells.groupby(links.district_id.to_numpy()).sum().reindex(ref.index, fill_value=0.0)


measures = (
    ("one-person households, share of households", lambda d: 100 * d.members1 / d[sizes].sum(axis=1), 100 * ref.single / ref.hh, ref.hh),
    ("residents in two-person households, share", lambda d: 200 * d.members2 / d.persons, pd.Series(in_two), ref.private),
)
print("mean absolute error in percentage points, v8 -> CleanCensus 2022, change with 95 % interval")
for phase in ("population", "homes"):
    arms = [districts(folder / f"cells_{arm}_{phase}.parquet") for arm in ("v8", "neu")]
    for name, share, truth, size in measures:
        old, new = (np.abs(share(d) - truth).to_numpy(float) for d in arms)
        for label, w in (("each district once", np.ones(74)), ("weighted by size", size.to_numpy(float))):
            draws = ((new - old)[pick] * w[pick]).sum(1) / w[pick].sum(1)
            print(f"{phase:10s} {name:42s} {label:18s} {np.average(old, weights=w):.3f} -> {np.average(new, weights=w):.3f} "
                  f"{np.average(new - old, weights=w):+.3f} [{np.percentile(draws, 2.5):+.3f}, {np.percentile(draws, 97.5):+.3f}]")
