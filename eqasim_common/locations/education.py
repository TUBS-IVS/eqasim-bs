"""Education-location candidates from OSM/ALKIS POI data.

Origin: eqasim-bavaria @ b20fbe6, file ``bavaria/locations/education.py``.
Moved to ``eqasim_common.locations`` in Phase 2.5 of the eqasim-bs refactor;
inherited unchanged apart from the site rule below.  It reads the OSM POIs staged by
``eqasim_common.data.osm.locations`` (the BS configs define no alias for that
stage).

An education site polygon that contains its own buildings is dropped, so the facility is counted
once (ADR-0228, switch ``education_sites_counted_once``, default true); the counts go to
``education_report.json`` in this stage's cache folder.
"""

import json
import os

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from eqasim_common.data.osm import education_sites as _education_sites

# Helpers whose code this stage runs (ADR-0194): the education site rule of ADR-0228.
_HELPER_MODULES = (_education_sites,)
_DEFERRED_HELPER_MODULE_NAMES = ()


def configure(context):
    context.stage("eqasim_common.data.osm.locations")
    context.stage("data.spatial.municipalities")

    # Drop an education site polygon that contains its own buildings (ADR-0228); false keeps every row.
    context.config(_education_sites.SWITCH, True)

MINIMUM_AREA = 20

# Share of fallback items above which a warning is printed
FALLBACK_WARN_RATE = 0.05

def execute(context):
    # Load data
    df = context.stage("eqasim_common.data.osm.locations")    
    df = df[df["location_type"] == "education"].copy()
    df["fake"] = False

    # Weight
    df["weight"] = np.maximum(df["area"], MINIMUM_AREA) * df["floors"]

    # Handle types
    for education_type in ["kindergarten", "school", "university"]:
        f = df["building"] == education_type
        df.loc[f, "education_type"] = education_type

    for education_type in ["kindergarten", "school", "university"]:
        f = df["amenity"] == education_type
        df.loc[f, "education_type"] = education_type

    df = df[~df["education_type"].isna()].copy()

    # Count a site with its own buildings once (ADR-0228)
    df, site_report = _education_sites.drop_sites_counted_once(df, context.config(_education_sites.SWITCH))
    report_sites_counted_once(site_report)
    with open(os.path.join(context.path(), "education_report.json"), "w", encoding="utf-8") as handle:
        json.dump(site_report, handle, indent=2, sort_keys=True)

    # Need this for the IDF logic, not for the Germany logic
    df_fake = context.stage("data.spatial.municipalities")
    df_fake = df_fake[~df_fake["commune_id"].isin(df["commune_id"])].copy()

    df_fake["geometry"] = df_fake["geometry"].centroid

    # Fallback transparency: real OSM education POIs vs. municipality-centroid placeholders
    n_real_municipalities = df["commune_id"].nunique()
    n_fake_municipalities = len(df_fake)
    n_municipalities = n_real_municipalities + n_fake_municipalities
    fake_rate = n_fake_municipalities / max(n_municipalities, 1)
    print("[education] municipalities with OSM POI (primary) {}/{} ({:.1f}%), centroid fallback {} ({:.1f}%)".format(
        n_real_municipalities, n_municipalities, 100 * (1 - fake_rate),
        n_fake_municipalities, 100 * fake_rate))
    if fake_rate > FALLBACK_WARN_RATE:
        print("[education] WARNING: {:.1f}% of municipalities use a centroid fallback (> {:.0f}%)".format(
            100 * fake_rate, 100 * FALLBACK_WARN_RATE))

    df_fake["iris_id"] = df_fake["commune_id"].astype(str) + "0000"
    df_fake["iris_id"] = df_fake["iris_id"].astype("category")

    df_fake["fake"] = True

    df_fake["education_type"] = "unknown"
    df_fake["weight"] = 1.0

    # Merge
    df = pd.concat([
        df[["fake", "commune_id", "iris_id", "education_type", "weight", "geometry"]], 
        df_fake[["fake", "commune_id", "iris_id", "education_type", "weight", "geometry"]]
    ])

    # Convert to category
    df["education_type"] = df["education_type"].astype("category")

    # Identifiers
    df["location_id"] = np.arange(len(df))
    df["location_id"] = "edu_" + df["location_id"].astype(str)

    return df

def report_sites_counted_once(site_report):
    """Print the dropped site polygons and their share of the education weight (ADR-0228)."""
    if not site_report["enabled"]:
        print("[education] sites counted once: DISABLED ({}=false); every site polygon keeps its weight".format(
            site_report["switch"]))
        return

    total = site_report["total"]
    print("[education] sites counted once: dropped {} site polygons ({:.1f}% of the education weight)".format(
        total["dropped_site_polygons"], 100 * total["dropped_weight_share"]))
    for education_type, counts in site_report["by_education_type"].items():
        print("[education]   {}: dropped {}/{} rows ({:.1f}% of its weight)".format(
            education_type, counts["dropped_site_polygons"], counts["rows_before"],
            100 * counts["dropped_weight_share"]))

def validate(context):
    return {
        "helpers": synpp_tokens.source_token(
            _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
            stage_label=__name__ + ".validate()"),
    }
