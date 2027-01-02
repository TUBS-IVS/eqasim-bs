"""Residents per census cell at the end of 2025 as cleancensus estimates them, and the neural network it uses for new homes.

usage: python -I - <cells_100m.parquet of the export folder ``clean``> <cleancensus/estimation/models/buildings_2022.npz>
       (npz on standard output)

Cells are given by their lower left corner in EPSG:3035, divided by 100 m. cleancensus averages several networks that were
trained from different starting values. The table holds the first one: its size, and for every neuron the strongest connections that
lead to it.
"""

import io
import json
import os
import sys

import numpy as np
import pyarrow.parquet as pq

CELL_M = 100
EAST, NORTH, RESIDENTS, PRIVATE = "x_mp_100m", "y_mp_100m", "POP_TOTAL_100m_adj", "private_estimate"
FIRST, SECOND = 1, 3  # connections per neuron of the first and of the second hidden layer


def grid(path):
    """Cell, residents and residents of private households; ``x_mp`` and ``y_mp`` are the middle of a cell."""
    table = pq.read_table(path, columns=[EAST, NORTH, RESIDENTS, PRIVATE]).to_pandas()
    cell = (table[EAST] // CELL_M).astype(np.int64) * 100000 + (table[NORTH] // CELL_M).astype(np.int64)
    if cell.duplicated().any() or table[RESIDENTS].isna().any():
        raise ValueError(f"{path} lists a cell twice or without residents")
    return cell.to_numpy(), table[RESIDENTS].to_numpy(np.float32), float(table[PRIVATE].to_numpy().sum(dtype=float))


def strongest(weights, count):
    """Pairs (from, to) of the ``count`` largest absolute weights that lead to every neuron. Columns are the neurons."""
    order = np.argsort(-np.abs(weights), axis=0, kind="stable")[:count]
    return np.column_stack([order.T.ravel(), np.repeat(np.arange(weights.shape[1]), count)])


def network(path):
    """Size of the network, its strongest connections and what it was trained on."""
    with np.load(path) as stored:
        building, surroundings = stored["0_Wb"], stored["0_Wc"]
        first, second, last = np.vstack([building, surroundings]), stored["0_W2"], stored["0_w3"]
        about, averaged = json.loads(str(stored["about"])), int(stored["nets"])
    if first.shape[1] != second.shape[0] or second.shape[1] != len(last):
        raise ValueError(f"The layers of {path} do not fit together")
    facts = {
        "layers": [len(first), *second.shape, 1],
        "inputs_of_the_building": len(building),
        "networks_averaged": averaged,
        "trained_on_buildings": about["buildings"],
        "trained_on_cells": about["cells"],
    }
    return facts, strongest(first, FIRST), strongest(second, SECOND)


def main(cells_path, network_path):
    cell, residents, private = grid(cells_path)
    facts, first, second = network(network_path)
    facts = {"residents": round(float(residents.sum(dtype=float))), "private_residents": round(private), "network": facts}
    print(json.dumps(facts, indent=1), file=sys.stderr, flush=True)
    out = io.BytesIO()
    np.savez_compressed(
        out,
        cell=cell,
        residents=residents,
        first=first.astype(np.int16),
        second=second.astype(np.int16),
        facts=json.dumps(facts),
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in (cells_path, network_path)]),
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:3])
