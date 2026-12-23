"""Buildings inside a box with their heights, and the people inside each of them over the simulated day.

usage: python -I - <matsim_output directory> <directory of the preprocessed building data> <centre x> <centre y>
       <half width in metres>

Writes an npz file to standard output. Coordinates are EPSG:25832. The footprints come from the cadastre (ALKIS), the heights
from the LoD2 building model, matched by the building id. People are all agents with an activity inside the box, in-commuters
included. An activity belongs to the building whose footprint contains it, or to the nearest one within 25 m.
"""

import io
import json
import os
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

SECONDS_PER_BIN, BINS = 600, 180  # ten-minute bins, 00:00 to 30:00
MAXIMUM_DISTANCE_M = 25
OUTLINE_TOLERANCE_M = 0.25
GROUPS = {"home": 0, "work": 1, "education": 2}  # every other purpose: 3, out and about


def log(*values):
    print(*values, file=sys.stderr, flush=True)


def read_buildings(footprints, heights, box):
    buildings = gpd.read_parquet(footprints)
    buildings = buildings[buildings.intersects(shapely.box(*box))].copy()
    measured = pd.read_parquet(heights).drop_duplicates("OI").set_index("OI")
    buildings["height_m"], buildings["roof"] = buildings["OI"].map(measured["height_m"]), buildings["OI"].map(measured["roofType"])
    log("buildings", len(buildings), "with a LoD2 height", int(buildings["height_m"].notna().sum()))
    buildings["geometry"] = buildings.geometry.simplify(OUTLINE_TOLERANCE_M)
    buildings = buildings.explode(index_parts=False)
    return buildings[buildings.geometry.geom_type == "Polygon"].reset_index(drop=True)


def people_inside(activities, buildings):
    """Persons per group, building and time bin. A person counts in every bin that the activity touches."""
    places = activities[["x", "y"]].drop_duplicates().reset_index(drop=True)
    points = gpd.GeoDataFrame(places, geometry=gpd.points_from_xy(places.x, places.y), crs=buildings.crs)
    nearest = gpd.sjoin_nearest(points, buildings[["geometry"]], how="left", distance_col="distance_m")
    nearest = nearest[~nearest.index.duplicated()]
    matched = nearest.distance_m.to_numpy() <= MAXIMUM_DISTANCE_M
    log(
        f"places {len(places)}: inside a footprint {(nearest.distance_m == 0).mean():.1%}, near one {matched.mean():.1%}, dropped"
        f" {(~matched).sum()}"
    )
    if matched.mean() < 0.9:
        raise ValueError("More than a tenth of the activity places are not near any building")
    places["building"] = np.where(matched, nearest.index_right.to_numpy(), -1)
    activities = activities.merge(places, on=["x", "y"], how="left")
    activities = activities[activities.building >= 0]
    group, building = activities.purpose.map(GROUPS).fillna(3).astype(int).to_numpy(), activities.building.to_numpy().astype(int)
    times = [
        activities[k].replace([-np.inf, np.inf], [0, BINS * SECONDS_PER_BIN]).to_numpy() / SECONDS_PER_BIN
        for k in ("start_time", "end_time")
    ]
    start, end = np.clip(np.floor(times[0]), 0, BINS).astype(int), np.clip(np.ceil(times[1]), 0, BINS).astype(int)
    change = np.zeros((4, len(buildings), BINS + 1), np.int32)
    np.add.at(change, (group, building, start), 1)
    np.add.at(change, (group, building, np.maximum(end, start)), -1)
    return np.cumsum(change, axis=2)[:, :, :BINS]


def main(run, preprocessed, centre_x, centre_y, half_width_m):
    paths = {
        "activities": os.path.join(run, "eqasim_activities.csv.gz"),
        "footprints": os.path.join(preprocessed, "alkis_buildings.parquet"),
        "heights": os.path.join(preprocessed, "lod2_heights.parquet"),
    }
    missing = [p for p in paths.values() if not os.path.isfile(p)]
    if missing:
        raise FileNotFoundError(f"Missing inputs: {missing}")
    box = (centre_x - half_width_m, centre_y - half_width_m, centre_x + half_width_m, centre_y + half_width_m)
    buildings = read_buildings(paths["footprints"], paths["heights"], box)
    activities = pd.read_csv(paths["activities"], sep=";", usecols=["person_id", "purpose", "start_time", "end_time", "x", "y"])
    activities = activities[
        (activities.x - centre_x).abs().lt(half_width_m)
        & (activities.y - centre_y).abs().lt(half_width_m)
        & (activities.purpose != "outside")
    ]
    people = people_inside(activities, buildings)
    log("activities", len(activities), "present at noon per group", people[:, :, 72].sum(1).tolist())
    rings = [np.asarray(p.exterior.coords, np.float32)[:-1] for p in buildings.geometry]
    used = np.nonzero(people)
    out = io.BytesIO()
    np.savez_compressed(
        out,
        xy=np.concatenate(rings),
        start=np.cumsum([0] + [len(r) for r in rings]).astype(np.int32),
        height=buildings.height_m.to_numpy(np.float32),
        roof=buildings.roof.fillna(0).to_numpy(np.int32),
        use=buildings.activity.astype(str).to_numpy(dtype="U24"),
        area=buildings.area_m2.to_numpy(np.float32),
        o_g=used[0].astype(np.uint8),
        o_b=used[1].astype(np.int32),
        o_t=used[2].astype(np.uint8),
        o_n=people[used].astype(np.uint16),
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in paths.values()]),
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], *map(float, sys.argv[3:6]))
