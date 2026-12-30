"""Municipalities of the region with their households per cell of the 5 km grid of the registered cars.

usage: python -I - <VG250 zip> <published household sizes>   (npz on standard output)

``<published household sizes>`` is the archive ``Zensus2022_Groesse_des_privaten_Haushalts_in_Gitterzellen.zip`` of the
statistical offices. Coordinates are EPSG:3035 in meters, the system of both grids. Common borders are simplified once for both
neighbors. Thus, the areas neither overlap nor leave gaps.
"""

import io
import json
import os
import sys
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as pc
from shapely.ops import linemerge, polygonize, unary_union

DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
SOURCE_CRS, GRID_CRS, CELL_M = 25832, 3035, 5000
WITHOUT_MUNICIPALITY = "Gemeindefreies Gebiet"  # forests and lakes
TOLERANCE_M, SMALLEST_PART_M2 = 400, 3e5
HOUSEHOLDS, NOT_PUBLISHED = "Insgesamt_Haushalte", "–"


def log(*values):
    print(*values, file=sys.stderr, flush=True)


def read_places(vg250):
    with zipfile.ZipFile(vg250) as archive:
        package = next(name for name in archive.namelist() if name.endswith(".gpkg"))
    table = gpd.read_file(f"zip://{vg250}!{package}", layer="vg250_gem", columns=["AGS", "GEN", "BEZ", "GF"])
    if "UTM zone 32N" not in table.crs.to_wkt():
        raise ValueError(f"VG250 is expected in EPSG:{SOURCE_CRS}, got {table.crs}")
    table = table[table.AGS.str[:5].isin(DISTRICTS) & (table.GF == 4)]  # GF 4: land area
    missing = sorted(set(DISTRICTS) - set(table.AGS.str[:5]))
    if missing:
        raise ValueError(f"Districts without a municipality in {vg250}: {missing}")
    return table.set_crs(SOURCE_CRS, allow_override=True).to_crs(GRID_CRS).dissolve("AGS", aggfunc="first").reset_index()


def simplified(places):
    """Outer rings of the parts of all areas after a common simplification, and the row of the area each of them belongs to."""
    lines = linemerge(unary_union(places.boundary.tolist()))
    faces = polygonize(unary_union([line.simplify(TOLERANCE_M) for line in lines.geoms]))
    rings, rows = [], []
    for face in (face for face in faces if face.area >= SMALLEST_PART_M2):
        shared = places.intersection(face).area
        if shared.max() < face.area / 2:  # an enclosed area of another state
            continue
        rings.append(np.asarray(face.exterior.coords))
        rows.append(int(shared.idxmax()))
    without = sorted(set(places.index) - set(rows))
    if without:
        raise ValueError(f"Areas without a part of at least {SMALLEST_PART_M2:.0f} m2: {places.GEN[without].tolist()}")
    return np.concatenate(rings), np.cumsum([0] + [len(ring) for ring in rings]), np.array(rows)


def households(census, places):
    """Published households per area and cell of 5 km: row of the area, lower left corner of the cell [m], households."""
    with zipfile.ZipFile(census) as archive:
        name = next(n for n in archive.namelist() if "100m" in n and n.endswith(".csv"))
        content = archive.read(name)
    options = pc.ConvertOptions(
        include_columns=["x_mp_100m", "y_mp_100m", HOUSEHOLDS],
        column_types={HOUSEHOLDS: pa.float64()},
        null_values=[NOT_PUBLISHED, ""],
    )
    cells = pc.read_csv(io.BytesIO(content), parse_options=pc.ParseOptions(delimiter=";"), convert_options=options).to_pandas()
    west, south, east, north = places.total_bounds
    cells = cells[cells.x_mp_100m.between(west, east) & cells.y_mp_100m.between(south, north) & (cells[HOUSEHOLDS] > 0)]
    points = gpd.GeoDataFrame(cells, geometry=gpd.points_from_xy(cells.x_mp_100m, cells.y_mp_100m), crs=GRID_CRS)
    joined = gpd.sjoin(points, places[["geometry"]], predicate="within")
    table = pd.DataFrame(
        {
            "row": joined.index_right,
            "east": joined.x_mp_100m // CELL_M * CELL_M,
            "north": joined.y_mp_100m // CELL_M * CELL_M,
            "households": joined[HOUSEHOLDS],
        }
    )
    return table.groupby(["row", "east", "north"], as_index=False).households.sum().astype(np.int64).to_numpy()


def main(vg250, census):
    for path in (vg250, census):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Missing input: {path}")
    places = read_places(vg250)
    points, start, row = simplified(places)
    homes = households(census, places)
    facts = {
        "places": [
            {"ags": ags, "name": name, "municipality": kind != WITHOUT_MUNICIPALITY}
            for ags, name, kind in zip(places.AGS, places.GEN, places.BEZ)
        ]
    }
    log("areas", len(places), "parts", len(row), "points", len(points))
    log("households", homes[:, 3].sum(), "in", len(homes), "parts of cells")
    out = io.BytesIO()
    sources = [[os.path.basename(path), os.path.getsize(path)] for path in (vg250, census)]
    np.savez_compressed(
        out, facts=json.dumps(facts), sources=json.dumps(sources), xy=points.round(1), start=start, row=row, households=homes
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:3])
