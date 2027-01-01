"""Ages of the synthetic population by district of Braunschweig against the register of the end of 2025. Sums only.

python -B ages_by_district.py REGISTER.csv DISTRICTS.csv OUT.json NAME RUN [NAME RUN ...]
REGISTER: district and residents with their main home by first age of ten groups. DISTRICTS: cell_id, district, weight (share of the cell).
"""
import glob
import json
import pickle
import sys

import numpy as np
import pandas as pd

register, links, out = pd.read_csv(sys.argv[1]).set_index("district"), pd.read_csv(sys.argv[2]), sys.argv[3]
groups = [int(c) for c in register if c != "all"]
seen = register[[str(g) for g in groups]].set_axis(groups, axis=1)
share = lambda t: 100 * t.div(t.sum(axis=1), axis=0)
seen, found = share(seen), {}
for name, run in zip(sys.argv[4::2], sys.argv[5::2]):
    files = glob.glob(f"{run}/cache/synthesis.population.sampled__*.p")
    assert len(files) == 1, files
    with open(files[0], "rb") as handle:
        people = pickle.load(handle)[["age", "ZENSUS100m"]]
    group = np.searchsorted(groups, people.age.to_numpy(), side="right") - 1
    cells = pd.crosstab(people.ZENSUS100m, group).reindex(columns=range(len(groups)), fill_value=0)
    joined = links.join(cells, on="cell_id").fillna(0)
    found[name] = share(joined[list(range(len(groups)))].mul(joined.weight, axis=0).groupby(joined.district).sum().reindex(seen.index).set_axis(groups, axis=1))
top = seen[18].sort_values(ascending=False).index[:6]
result = dict(unit="percentage points, mean absolute difference of the age shares", districts=len(seen), age_groups=groups,
              all_groups={n: round(float((t - seen).abs().to_numpy().mean()), 3) for n, t in found.items()},
              from_18_to_24={n: round(float((t[18] - seen[18]).abs().mean()), 3) for n, t in found.items()},
              share_18_to_24={d: {**{n: round(float(t.at[d, 18]), 1) for n, t in found.items()}, "register_2025": round(float(seen.at[d, 18]), 1)} for d in top})
with open(out, "w", encoding="utf-8", newline="\n") as handle:
    json.dump(result, handle, indent=1, ensure_ascii=False)
    handle.write("\n")
