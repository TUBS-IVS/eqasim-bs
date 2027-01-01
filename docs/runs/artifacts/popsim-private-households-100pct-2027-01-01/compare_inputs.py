"""Inputs with the switch on against the inputs with the switch off (assembled batch folders, before PopulationSim).

    python -I compare_inputs.py OFF_WORK ON_WORK CELLS_REGION.parquet
CELLS_REGION: one row per 100 m cell of the region with cell, square, residents, outside (made once from the cell file).
Prints every check with ok / FAIL and ends with exit code 1 if one fails.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

OFF, ON, REGION = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
batches = sorted(p.name for p in OFF.glob("batch_*"))
assert len(batches) == 60 and batches == sorted(p.name for p in ON.glob("batch_*")), len(batches)
read = lambda work, level: pd.concat([pd.read_csv(work / b / f"data/control_totals_{level}.csv", dtype={level: str}).assign(batch=b) for b in batches])
bad = []


def check(text, good, detail=""):
    print("ok  " if good else "FAIL", text, detail)
    if not good:
        bad.append(text)


cells = pd.read_parquet(REGION).set_index("cell")
off, on = (read(w, "ZENSUS100m").set_index("ZENSUS100m") for w in (OFF, ON))
check("same cells in the same areas", off.index.equals(on.index) and off.batch.equals(on.batch), f"{len(off)} cells")
check("same controls", list(off.columns) == list(on.columns), f"{off.shape[1] - 1} columns")
ages = [c for c in off.columns if re.match(r"^[MF]_AGE_", c)]
sizes = [c for c in off.columns if re.match(r"^\d_Person", c)]
employed = [c for c in off.columns if c.startswith("EMPLOYED_")]
rest = [c for c in off.columns if c not in {*ages, *sizes, *employed, "batch"}]
print("ages", len(ages), "sizes", len(sizes), "employed", len(employed), "rest", rest)
check("household totals, tenure and surroundings unchanged", np.array_equal(off[rest].fillna(-1), on[rest].fillna(-1)))
hh = [c for c in rest if "Insgesamt_Haushalte" in c]
print("households", {c: (off[c].sum(), on[c].sum()) for c in hh})
print("sizes off", off[sizes].sum().tolist(), "on", on[sizes].sum().tolist(), "| households by size", off[sizes].to_numpy().sum(), on[sizes].to_numpy().sum())
check("sizes add up to the same households in every cell", np.array_equal(off[sizes].sum(axis=1), on[sizes].sum(axis=1)))
square = cells.square.reindex(off.index)
check("every cell has a square", square.notna().all())
homes = cells.outside.gt(0).groupby(cells.square).any()
quiet = ~square.map(homes).to_numpy(bool)
check("ages unchanged in the squares without residents of homes", np.array_equal(off.loc[quiet, ages], on.loc[quiet, ages]), f"{quiet.sum()} cells")
persons = off[ages].to_numpy().sum(), on[ages].to_numpy().sum()
check("persons in all age targets, switch on, between 1,109,500 and 1,110,500", 1_109_500 <= persons[1] <= 1_110_500, str(persons))
for level in ("ZENSUS1km", "KREIS"):
    a, b = read(OFF, level), read(ON, level)
    key = ["batch", level]
    a, b = a.set_index(key), b.set_index(key)
    check(f"{level}: same zones and controls", a.index.equals(b.index) and list(a.columns) == list(b.columns), f"{a.shape}")
    table = pd.DataFrame({"off": a.sum(), "on": b.sum()})
    table["change_percent"] = 100 * (table.on / table.off - 1)
    minor = [c for c in a.columns if "MINOR" in c]
    if minor:
        check(f"{level}: households with minors unchanged", np.array_equal(a[minor], b[minor]))
    print(table.round(3).to_string())
print("\nFAILED:" if bad else "\nALL OK", bad or "")
sys.exit(bool(bad))
