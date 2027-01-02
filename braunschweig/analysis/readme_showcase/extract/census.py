"""Census cells of the region: residents harmonized with cleancensus, and whether the household sizes add up before and after.

usage: python -I - <harmonized 100 m cells> <published household sizes>       (npz on standard output)

``<harmonized 100 m cells>`` is the parquet file of cleancensus that the model reads, ``<published household sizes>`` the archive
``Zensus2022_Groesse_des_privaten_Haushalts_in_Gitterzellen.zip`` of the statistical offices. Cells are given by their lower
left corner in EPSG:3035, divided by 100 m.
"""

import io
import json
import os
import sys
import zipfile

import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq

DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
CELL_M = 100
SIZES = ["1_Person", "2_Personen", "3_Personen", "4_Personen", "5_Personen", "6_Personen_und_mehr"]
TABLE = "_Groesse_des_privaten_Haushalts_100m-Gitter"
RESIDENTS, HOUSEHOLDS = "POP_TOTAL_100m_adj", f"Insgesamt_Haushalte{TABLE}_adj"
ROUNDING = 0.001  # households; the harmonized file holds 32-bit numbers


def cell_key(x, y):
    """Number of a cell from the coordinates of any point in it (EPSG:3035)."""
    return (np.asarray(x) // CELL_M).astype(np.int64) * 100000 + (np.asarray(y) // CELL_M).astype(np.int64)


def harmonized(path):
    """Residents of the harmonized cells of the region, and how far their household sizes are from their households."""
    file = pq.ParquetFile(path)
    region = next(name for name in file.schema_arrow.names if name.endswith("_ARS"))
    sizes = [size + TABLE for size in SIZES]
    parts = []
    for group in range(file.metadata.num_row_groups):
        table = file.read_row_group(group, columns=["x_mp_100m", "y_mp_100m", region, RESIDENTS, HOUSEHOLDS, *sizes])
        parts.append(table.filter(pc.is_in(pc.utf8_slice_codeunits(table[region], 0, 5), pc.pa.array(DISTRICTS))).to_pandas())
    cells = pd.concat(parts)
    return pd.DataFrame(
        {"residents": cells[RESIDENTS].to_numpy(), "difference": (cells[sizes].sum(axis=1) - cells[HOUSEHOLDS]).abs().to_numpy()},
        index=cell_key(cells.x_mp_100m, cells.y_mp_100m),
    )


def published(path):
    """Published number of households per cell and the sum of the published household sizes; a dash stands for zero."""
    with zipfile.ZipFile(path) as archive:
        name = next(name for name in archive.namelist() if name.endswith("100m-Gitter.csv"))
        with archive.open(name) as handle:
            table = pd.read_csv(
                handle, sep=";", na_values=["\u2013"], usecols=["x_mp_100m", "y_mp_100m", "Insgesamt_Haushalte", *SIZES]
            )
    return pd.DataFrame(
        {"households": table.Insgesamt_Haushalte.to_numpy(), "sizes": table[SIZES].fillna(0).sum(axis=1).to_numpy()},
        index=cell_key(table.x_mp_100m, table.y_mp_100m),
    )


def main(harmonized_path, published_path):
    paths = [harmonized_path, published_path]
    missing = [p for p in paths if not os.path.isfile(p)]
    if missing:
        raise FileNotFoundError(f"Missing inputs: {missing}")
    census = harmonized(harmonized_path)
    original = published(published_path).reindex(census.index)
    counted = original.households > 0
    adds_up = np.where(counted, (original.sizes == original.households).astype(int), -1)
    facts = {
        "residents": round(float(census.residents.sum())),
        "cells_with_published_households": int(counted.sum()),
        "cells_whose_published_sizes_add_up": int((adds_up == 1).sum()),
        "cells_whose_harmonized_sizes_add_up": int((census.difference[counted] < ROUNDING).sum()),
    }
    print(json.dumps(facts, indent=1), file=sys.stderr, flush=True)
    out = io.BytesIO()
    np.savez_compressed(
        out,
        cell=census.index.to_numpy(),
        residents=census.residents.to_numpy(np.float32),
        published_adds_up=adds_up.astype(np.int8),
        facts=json.dumps(facts),
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in paths]),
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:3])
