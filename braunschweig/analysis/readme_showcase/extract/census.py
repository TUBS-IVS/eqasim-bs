"""Tables of the census cells of the region: published values, values prepared with cleancensus, synthetic residents.

usage: python -I - <pipeline output directory> <file prefix> <prepared 100 m cells> <published household sizes>
       (npz on standard output)

``<prepared 100 m cells>`` is the parquet file of cleancensus that the run used, ``<published household sizes>`` the archive
``Zensus2022_Groesse_des_privaten_Haushalts_in_Gitterzellen.zip`` of the statistical offices. Cells are given by their lower
left corner in EPSG:3035, divided by 100 m.
"""

import io
import json
import os
import sqlite3
import sys
import zipfile

import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq
from pyproj import Transformer

DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
CELL_M, GRID_CRS, MODEL_CRS = 100, 3035, 25832
SIZES = ["1_Person", "2_Personen", "3_Personen", "4_Personen", "5_Personen", "6_Personen_und_mehr"]
TABLE = "_Groesse_des_privaten_Haushalts_100m-Gitter"
RESIDENTS, HOUSEHOLDS = "POP_TOTAL_100m_adj", f"Insgesamt_Haushalte{TABLE}_adj"
ROUNDING = 0.001  # households; the prepared file holds 32-bit numbers


def log(*values):
    print(*values, file=sys.stderr, flush=True)


def cell_key(x, y):
    """Number of a cell from the coordinates of any point in it (EPSG:3035)."""
    return (np.asarray(x) // CELL_M).astype(np.int64) * 100000 + (np.asarray(y) // CELL_M).astype(np.int64)


def prepared(path):
    """Residents and households of the prepared cells of the region, and whether the household sizes add up."""
    file = pq.ParquetFile(path)
    region = next(name for name in file.schema_arrow.names if name.endswith("_ARS"))
    sizes = [size + TABLE for size in SIZES]
    parts = []
    for group in range(file.metadata.num_row_groups):
        table = file.read_row_group(group, columns=["x_mp_100m", "y_mp_100m", region, RESIDENTS, HOUSEHOLDS, *sizes])
        parts.append(table.filter(pc.is_in(pc.utf8_slice_codeunits(table[region], 0, 5), pc.pa.array(DISTRICTS))).to_pandas())
    cells = pd.concat(parts)
    return pd.DataFrame(
        {
            "residents": cells[RESIDENTS].to_numpy(),
            "households": cells[HOUSEHOLDS].to_numpy(),
            "difference": (cells[sizes].sum(axis=1) - cells[HOUSEHOLDS]).abs().to_numpy(),
        },
        index=cell_key(cells.x_mp_100m, cells.y_mp_100m),
    )


def published(path):
    """Published number of households per cell and the sum of the published household sizes; a dash stands for zero."""
    with zipfile.ZipFile(path) as archive:
        name = next(name for name in archive.namelist() if name.endswith("100m-Gitter.csv"))
        with archive.open(name) as handle:
            table = pd.read_csv(handle, sep=";", na_values=["\u2013"], usecols=["x_mp_100m", "y_mp_100m", "Insgesamt_Haushalte", *SIZES])
    return pd.DataFrame(
        {"households": table.Insgesamt_Haushalte.to_numpy(), "sizes": table[SIZES].fillna(0).sum(axis=1).to_numpy()},
        index=cell_key(table.x_mp_100m, table.y_mp_100m),
    )


def synthetic(households_path, homes_path):
    """Synthetic residents and households per cell, counted at the home addresses."""
    size = pd.read_csv(households_path, sep=";", usecols=["household_id", "household_size"]).set_index("household_id").household_size
    with sqlite3.connect(f"file:{homes_path}?mode=ro", uri=True) as database:
        layer = database.execute("SELECT table_name FROM gpkg_contents").fetchone()[0]
        homes = pd.read_sql(f'SELECT household_id, geom FROM "{layer}"', database).drop_duplicates("household_id")
    # GeoPackage point without envelope: 8 bytes header, 5 bytes WKB header, two little-endian doubles
    if set(homes.geom.str.len()) != {29}:
        raise ValueError(f"{homes_path} holds other geometries than points without an envelope")
    x, y = np.frombuffer(b"".join(homes.geom.str[13:]), "<f8").reshape(-1, 2).T
    x, y = Transformer.from_crs(MODEL_CRS, GRID_CRS, always_xy=True).transform(x, y)
    people = homes.household_id.map(size)
    if people.isna().any() or len(homes) != len(size):
        raise ValueError(f"{len(size)} households and {len(homes)} homes do not belong together")
    return pd.DataFrame({"residents": people.to_numpy(), "households": 1}).groupby(cell_key(x, y)).sum()


def main(output, prefix, prepared_path, published_path):
    paths = [
        os.path.join(output, f"{prefix}_households.csv"),
        os.path.join(output, f"{prefix}_homes.gpkg"),
        prepared_path,
        published_path,
    ]
    missing = [p for p in paths if not os.path.isfile(p)]
    if missing:
        raise FileNotFoundError(f"Missing inputs: {missing}")
    model, census = synthetic(*paths[:2]), prepared(prepared_path)
    original = published(published_path).reindex(census.index)
    counted = original.households > 0
    adds_up = np.where(counted, (original.sizes == original.households).astype(int), -1)
    cells = census.index.union(model.index)
    outside = model[~model.index.isin(census.index)]
    facts = {
        "cells_with_residents": int((census.residents > 0).sum()),
        "cells_with_published_households": int(counted.sum()),
        "cells_whose_published_sizes_add_up": int((adds_up == 1).sum()),
        "cells_whose_prepared_sizes_add_up": int((census.difference[counted] < ROUNDING).sum()),
        "census_residents": round(float(census.residents.sum())),
        "census_households": round(float(census.households.sum())),
        "synthetic_residents": int(model.residents.sum()),
        "synthetic_households": int(model.households.sum()),
        "synthetic_households_outside_the_census_cells": int(outside.households.sum()),
    }
    log(json.dumps(facts, indent=1))
    out = io.BytesIO()
    np.savez_compressed(
        out,
        cell=cells.to_numpy(),
        census_residents=census.residents.reindex(cells, fill_value=0).to_numpy(np.float32),
        census_households=census.households.reindex(cells, fill_value=0).to_numpy(np.float32),
        published_adds_up=pd.Series(adds_up, census.index).reindex(cells, fill_value=-1).to_numpy(np.int8),
        synthetic_residents=model.residents.reindex(cells, fill_value=0).to_numpy(np.int32),
        synthetic_households=model.households.reindex(cells, fill_value=0).to_numpy(np.int32),
        facts=json.dumps(facts),
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in paths]),
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:5])
