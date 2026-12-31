"""Population of the solved batches BEFORE the household swap and the income balance, in the layout evaluate_arms.py reads.

    python -B make_off_arm.py ROOT ON_ARM OFF_ARM
Reads ROOT/ON_ARM's batches and writes ROOT/OFF_ARM/cache with one pickled frame; the batches are linked. A run with the
swap keeps the solver output in the batch folders, so the arm "without swap" needs no second run.
"""
import json
import os
import pickle
import sys
from pathlib import Path

import pandas as pd

ROOT, ON, OFF = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
WORK = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
batches = sorted((ROOT / ON / WORK).glob("batch_*"))
assert len(batches) == 60, len(batches)
seed = pd.read_csv(batches[0] / "data/seed_persons.csv", usecols=["H_ID", "HP_ALTER"]).rename(columns={"HP_ALTER": "age"})
parts = []
for number, batch in enumerate(batches):
    households = pd.read_csv(batch / "output/synthetic_households.csv", usecols=["household_id", "KREIS", "ZENSUS1km", "ZENSUS100m", "H_ID"])
    persons = pd.read_csv(batch / "output/synthetic_persons.csv", usecols=["household_id"]).household_id.value_counts()
    frame = households.merge(seed, on="H_ID", how="left", validate="many_to_many")
    assert frame.age.notna().all() and frame.household_id.value_counts().sort_index().equals(persons.sort_index().rename_axis("household_id")), batch.name
    parts.append(frame.assign(source_batch=number, household_id=f"{number}_" + frame.household_id.astype(str)))
data = pd.concat(parts, ignore_index=True)
cache = ROOT / OFF / "cache"
report = cache / "braunschweig.popsim.stage__before_swap.cache"
report.mkdir(parents=True, exist_ok=True)
with (cache / "braunschweig.popsim.stage__before_swap.p").open("wb") as handle:
    pickle.dump(data, handle)
(report / "census_filtered_report.json").write_text(json.dumps({"household_swap": "solver output before the swap, rebuilt from the batch folders"}))
target = ROOT / OFF / WORK
target.parent.mkdir(parents=True, exist_ok=True)
if not target.exists():
    os.symlink((ROOT / ON / WORK).resolve(), target)
print(OFF, "persons", len(data), "households", data.household_id.nunique(), "cells", data.ZENSUS100m.nunique())
