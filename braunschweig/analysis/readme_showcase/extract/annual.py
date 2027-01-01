"""Synthetic residents per cell of 100 m at the census date and in 2025, counted at the home.

usage: python -I - <run folder of the census date> <run folder of 2025>       (npz on standard output)

Both runs ended at ``braunschweig.synthesis.locations.home_cell``. A run folder is the one of ``scripts/isolated_run.py`` and holds the stage
cache. Only sums per cell leave the machine. Cells are given by their lower left corner in EPSG:3035, divided by 100 m.
"""

import glob
import io
import json
import os
import pickle
import sys

import numpy as np
import pandas as pd

CELL_M, GRID_CRS = 100, 3035


def stage(run, name):
    """The one cached result of a stage."""
    found = glob.glob(os.path.join(run, "cache", name + "__*.p"))
    if len(found) != 1:
        raise FileNotFoundError(f"Expected one result of {name} in {run}, found {len(found)}")
    with open(found[0], "rb") as handle:
        return pickle.load(handle), found[0]


def residents(run):
    """Residents per cell of their home."""
    homes, homes_path = stage(run, "braunschweig.synthesis.locations.home_cell")
    people, people_path = stage(run, "synthesis.population.sampled")
    size = people.groupby("household_id").size()
    if homes.household_id.duplicated().any() or set(homes.household_id) != set(size.index):
        raise ValueError(f"Homes and households of {run} do not belong together")
    points = homes.geometry.to_crs(GRID_CRS)
    cell = (points.x // CELL_M).astype(np.int64) * 100000 + (points.y // CELL_M).astype(np.int64)
    return homes.household_id.map(size).groupby(cell.to_numpy()).sum(), [homes_path, people_path]


def main(before, after):
    first, first_paths = residents(before)
    later, later_paths = residents(after)
    cells = first.index.union(later.index)
    facts = {"residents_2022": int(first.sum()), "residents_2025": int(later.sum())}
    print(json.dumps(facts), file=sys.stderr, flush=True)
    out = io.BytesIO()
    np.savez_compressed(
        out,
        cell=cells.to_numpy(),
        before=first.reindex(cells, fill_value=0).to_numpy(np.int32),
        after=later.reindex(cells, fill_value=0).to_numpy(np.int32),
        facts=json.dumps(facts),
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in first_paths + later_paths]),
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:3])
