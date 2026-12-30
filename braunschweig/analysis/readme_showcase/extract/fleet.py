"""Tables of the household cars: electric cars per municipality, and the counts behind every step of the fleet synthesis.

usage: python -I - <car table> <VG250 zip>   (npz on standard output)

``<car table>`` is ``<prefix>_vehicles.csv`` of a pipeline run or a file with the same columns. Only counts leave this script.
Coordinates are EPSG:25832 in metres.
"""

import io
import json
import os
import sys
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd

COLUMNS = ["type_id", "mode", "segment", "powertrain", "model", "age_band", "engine_power_kw", "kreis_ags5", "gemeinde"]
PLACE, CAR = ["kreis_ags5", "segment", "powertrain"], ["segment", "powertrain", "model", "age_band", "power_class"]
ROUTING_CAR = "default_car"  # vehicle type that every person without a car of their own gets for the routing
POWER_LIMITS_KW = (50, 75, 100, 125, 150, 200)  # classes of the rated power for the figure
UNINCORPORATED = ", GEMFR. GEBIET", "Gemeindefreies Gebiet"  # forests and lakes without a municipality, in either file
GRID_M = 2000  # distance of the points that fill the map


def log(*values):
    print(*values, file=sys.stderr, flush=True)


def household_cars(path):
    """Cars of households. The stage fills the ``household_id`` of a routing car, too, so that only the type tells it apart."""
    table = pd.read_csv(path, sep=";", usecols=COLUMNS, dtype={"kreis_ags5": str}, low_memory=False)
    cars = table[(table["mode"] == "car") & (table.type_id != ROUTING_CAR)]
    empty = cars.isna().sum()
    if empty.any():
        raise ValueError(f"Household cars without a value: {empty[empty > 0].to_dict()}")
    return cars.assign(power_class=np.digitize(cars.engine_power_kw, POWER_LIMITS_KW))


def municipalities(vg250, districts):
    with zipfile.ZipFile(vg250) as archive:
        package = next(name for name in archive.namelist() if name.endswith(".gpkg"))
    table = gpd.read_file(f"zip://{vg250}!{package}", layer="vg250_gem", columns=["AGS", "GEN", "BEZ", "GF"])
    if "UTM zone 32N" not in table.crs.to_wkt():
        raise ValueError(f"VG250 is expected in EPSG:25832, got {table.crs}")
    table = table[table.AGS.str[:5].isin(districts) & (table.GF == 4)]  # GF 4: land area
    return table.set_crs(None, allow_override=True).dissolve("AGS", aggfunc="first").reset_index()


def borders(places):
    """Simplified outlines of the districts."""
    rings = []
    for outline in places.dissolve(places.AGS.str[:5]).geometry.simplify(120):
        rings += [np.asarray(part.exterior.coords) for part in getattr(outline, "geoms", [outline]) if part.area > 2e6]
    return {"kreis_xy": np.concatenate(rings).astype(np.float32), "kreis_start": np.cumsum([0] + [len(r) for r in rings])}


def per_municipality(cars, places):
    """The municipalities with their cars and battery-electric cars; both files write the names alike."""
    counts = cars.groupby(["kreis_ags5", "gemeinde"]).powertrain.agg(cars="size", bev=lambda drive: (drive == "bev").sum())
    counts = counts.reset_index()
    free = counts.gemeinde.str.endswith(UNINCORPORATED[0])
    log("cars in unincorporated areas, which the map leaves out:", int(counts.cars[free].sum()), "of", len(cars))
    counts = counts[~free].assign(name=counts.gemeinde.str.split(",").str[0])
    places = places[places.BEZ != UNINCORPORATED[1]]
    places = places.assign(kreis_ags5=places.AGS.str[:5], name=places.GEN.str.upper())
    joined = places.merge(counts, on=["kreis_ags5", "name"], how="outer", validate="one_to_one", indicator=True)
    alone = joined[joined._merge != "both"]
    if len(alone):
        raise ValueError(f"Municipalities in only one of both files: {alone[['kreis_ags5', 'name', '_merge']].to_dict('records')}")
    return joined


def points_inside(places):
    """Points of a regular grid, each with the row of the municipality around it."""
    west, south, east, north = places.total_bounds
    x, y = np.meshgrid(np.arange(west, east, GRID_M), np.arange(south, north, GRID_M))
    grid = gpd.GeoDataFrame(geometry=gpd.points_from_xy(x.ravel(), y.ravel()))
    inside = gpd.sjoin(grid, places[["geometry"]], how="inner", predicate="within")
    inside = inside[~inside.index.duplicated()]
    without = sorted(set(range(len(places))) - set(inside.index_right))
    if without:
        raise ValueError(f"No point of the grid lies in {places.GEN.iloc[without].tolist()}; a smaller GRID_M shows them")
    return {
        "point_xy": np.c_[inside.geometry.x, inside.geometry.y].astype(np.float32),
        "point_place": inside.index_right.to_numpy(np.int32),
    }


def main(table, vg250):
    missing = [path for path in (table, vg250) if not os.path.isfile(path)]
    if missing:
        raise FileNotFoundError(f"Missing inputs: {missing}")
    cars = household_cars(table)
    places = municipalities(vg250, sorted(cars.kreis_ags5.unique()))
    known = per_municipality(cars, places)
    arrays = {**borders(places), **points_inside(known)}
    centres = known.geometry.representative_point()
    facts = {
        "cars": len(cars),
        "gem": [
            {"ags": ags, "name": name, "x": round(p.x), "y": round(p.y), "cars": int(n), "bev": int(bev)}
            for ags, name, p, n, bev in zip(known.AGS, known.GEN, centres, known.cars, known.bev)
        ],
        "cars_kreis": {k: {"n": len(g), "bev": int((g.powertrain == "bev").sum())} for k, g in cars.groupby("kreis_ags5")},
        "power_limits_kw": POWER_LIMITS_KW,
    }
    for name, columns in (("place", PLACE), ("car", CAR)):
        counts = cars.groupby(columns).size()
        arrays[f"{name}_key"] = np.array([[str(value) for value in key] for key in counts.index])
        arrays[f"{name}_n"] = counts.to_numpy(np.int32)
    log("household cars", facts["cars"], "municipalities", len(known), "points", len(arrays["point_xy"]))
    out = io.BytesIO()
    np.savez_compressed(
        out,
        facts=json.dumps(facts),
        sources=json.dumps([[os.path.basename(path), os.path.getsize(path)] for path in (table, vg250)]),
        **arrays,
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:3])
