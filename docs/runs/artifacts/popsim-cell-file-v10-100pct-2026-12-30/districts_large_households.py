"""Households of five and more persons over the 74 districts of Braunschweig: finished populations against the city statistics.

    python -I districts_large_households.py VALIDATION_DIR CELLS_A CELLS_B
CELLS_*: households by size per 100 m cell of one population (compare_cell_files.py). VALIDATION_DIR holds the extracts of
the household statistics of the city (HHGEN, 31.12.2022: residents in private households per district and the share of them in
households of 5+ persons, printed in whole percent) and the links between 100 m cells and districts. Error = half the summed
absolute deviation after both sides are scaled to the city total. Interval: 95 %, districts resampled and the printed shares
drawn inside their rounding.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pdfplumber

VAL, FILES = Path(sys.argv[1]), sys.argv[2:4]
DRAWS, SEED = 20000, 20261230
rows = {}
with pdfplumber.open(VAL / "HHGEN-2022.pdf") as doc:
    for line in doc.pages[14].extract_text().splitlines():
        m = re.match(r"^(\d\d) (.+?) ((?:\d+ ?){4,5})$", line)
        if m:
            v = m.group(3).split()
            if len(v) == 4:  # district 50 is printed as "36 36 27 00"
                assert v[-1] == "00", line
                v = v[:3] + ["0", "0"]
            rows[m.group(1)] = [int(x) for x in v]
share = pd.DataFrame.from_dict(rows, orient="index", columns=["p1", "p2", "p3", "p4", "p5"]).sort_index()
assert share.index.tolist() == [f"{i:02}" for i in range(1, 75)] and share.sum(axis=1).between(97, 103).all()
ref = pd.read_csv(VAL / "households/hhgen_districts.csv", dtype={"district_id": str}).query("year == 2022").set_index("district_id").sort_index()
persons = ref["private"].to_numpy(float)
total = float(pd.read_csv(VAL / "households/hhgen_city.csv").query("year == 2022").iloc[0]["size5plus"])
links = pd.read_parquet(VAL / "geography/crosswalk.parquet")
assert np.allclose(links.groupby("cell_id").weight.sum(), 1)
model = []
for path in FILES:
    c = pd.read_parquet(path)
    large = (c.members5 + c.members6).reindex(links.cell_id).fillna(0).to_numpy() * links.weight.to_numpy()
    model.append(pd.Series(large).groupby(links.district_id.to_numpy()).sum().reindex(share.index, fill_value=0.0).to_numpy())


def error(m, p5):
    t = p5 / 100 * persons
    t = t / t.sum(-1, keepdims=True) * total
    return np.abs(m / m.sum() * total - t) / 2


rng = np.random.default_rng(SEED)
base = [error(m, share.p5.to_numpy(float)) for m in model]
drawn = np.clip(share.p5.to_numpy(float) + rng.uniform(-0.5, 0.5, (DRAWS, 74)), 0, None)
gap = error(model[1], drawn) - error(model[0], drawn)
pick = rng.integers(0, 74, (DRAWS, 74))
boot = np.take_along_axis(gap, pick, axis=1).sum(1)
d = base[1] - base[0]
print(f"city statistics: {total:.0f} households of 5+ persons; populations: {model[0].sum():.0f} and {model[1].sum():.0f}")
print(f"error A {base[0].sum():.1f} households ({100 * base[0].sum() / total:.2f} %), B {base[1].sum():.1f} ({100 * base[1].sum() / total:.2f} %)")
print(f"change B - A {d.sum():+.1f}, 95 % [{np.percentile(boot, 2.5):+.1f}, {np.percentile(boot, 97.5):+.1f}]; districts better {(d < -1e-6).sum()}, worse {(d > 1e-6).sum()}")
