"""Run ``braunschweig.freight.trips`` read-only on the cached extraction of a finished run and compare the result
with the trips that run used.

Usage: python run_trips_stage.py <synpp cache dir> <freight network xml.gz> <output dir>
Run from a checkout of the commit under test. Writes the stage outputs and ``comparison.json`` to <output dir>.
"""
import glob
import json
import logging
import os
import resource
import sys
import time

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

sys.path.append(os.getcwd())
from braunschweig.freight import extraction, trips  # noqa: E402

cache_dir, network_path, output_dir = sys.argv[1:4]
extraction_dir, = glob.glob("%s/braunschweig.freight.extraction__*.cache" % cache_dir)
previous_path, = glob.glob("%s/braunschweig.freight.trips__*.p" % cache_dir)
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(levelname)s %(message)s")


class Context:
    def stage(self, name):
        return {"braunschweig.freight.extraction":
                    {category: extraction.OUTPUT_TEMPLATE % category for category in extraction.TRIP_CATEGORIES},
                "braunschweig.data.freight.german_wide": {"network_path": network_path}}[name]

    def path(self, name=None):
        return extraction_dir if name else output_dir

    def config(self, key):
        return {"freight_crs": trips.FREIGHT_CRS,
                "freight_uncut_trip_maximum_share": trips.DEFAULT_UNCUT_TRIP_MAXIMUM_SHARE}[key]


os.makedirs(output_dir, exist_ok=True)
start = time.time()
result = trips.execute(Context())
runtime_s = time.time() - start

previous = pd.read_pickle(previous_path)
removed = previous[~previous["person_id"].isin(result["person_id"])].copy()
kept = previous[previous["person_id"].isin(result["person_id"])]
pd.testing.assert_frame_equal(kept.reset_index(drop=True), result.reset_index(drop=True))
study_area = gpd.read_file("%s/%s" % (extraction_dir, trips.STUDY_AREA_NAME)).geometry.iloc[0]
end = removed["trip_type"].map({"incoming": "origin", "outgoing": "destination"})
x = removed["origin_x"].where(end == "origin", removed["destination_x"])
y = removed["origin_y"].where(end == "origin", removed["destination_y"])
removed["uncut_end_outside_study_area_m"] = shapely.distance(study_area, shapely.points(x, y)).round(1)

# How far the cut ends lie from the boundary-link midpoints, and how far correct ones lie outside the study area.
midpoints, _ = trips.boundary_link_midpoints(network_path, study_area, trips.FREIGHT_CRS)
midpoint_m = {"kept": [], "removed": []}
kept_outside_m = []
for category, ends in trips.CUT_ENDS.items():
    for column in ends:
        for name, frame in (("kept", kept), ("removed", removed)):
            rows = frame[frame["trip_type"] == category]
            if len(rows):
                midpoint_m[name].append(trips.midpoint_distance_m(rows, column, midpoints))
                if name == "kept":
                    kept_outside_m.append(shapely.distance(
                        study_area, shapely.points(rows[column + "_x"], rows[column + "_y"])))
removed.sort_values("uncut_end_outside_study_area_m").to_csv("%s/removed_trips.csv" % output_dir, sep=";", index=False)
comparison = {
    "extraction_cache": os.path.basename(extraction_dir),
    "trips_before": len(previous), "trips_after": len(result), "removed": len(removed),
    "kept_rows_identical_to_previous": True,
    "removed_by_type": removed["trip_type"].value_counts().to_dict(),
    "uncut_end_outside_study_area_m": {
        "min": float(removed["uncut_end_outside_study_area_m"].min()),
        "max": float(removed["uncut_end_outside_study_area_m"].max())},
    "kept_cut_ends_max_distance_to_midpoint_m": float(np.concatenate(midpoint_m["kept"]).max()),
    "removed_cut_ends_min_distance_to_midpoint_m": round(float(np.concatenate(midpoint_m["removed"]).min()), 1),
    "kept_cut_ends_max_distance_outside_study_area_m": round(float(np.concatenate(kept_outside_m).max()), 1),
    "stage_runtime_s": round(runtime_s, 1),
    "peak_memory_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
}
with open("%s/comparison.json" % output_dir, "w", encoding="utf-8") as f:
    json.dump(comparison, f, indent=2)
print(json.dumps(comparison, indent=2))
