"""Contract of the committed adult learning venue table (#746).

The table lists the places where adults take part in institutional education (adult-education centres,
professional academies, training sites, ...). A later stage sends adult education trips to these venues instead
of to schools. This module owns only the column contract, the facility id of a venue and the validation; the
reduction of the local review table to the committed columns is ``scripts/extract_adult_education_venues.py``,
and the table itself is ``eqasim-data/data/braunschweig/adult_education/adult_education_venues.csv`` (record
``docs/registry/data/adult_education_venues.yml``).

The weights are a proxy for teaching places (rooms or area of the venue), not daily arrivals. ASSUMPTION: the
weights are uncalibrated; the ``weight_low`` / ``weight_high`` pair brackets the central ``choice_weight``.

The synpp stage of this module (``execute``) loads the table for the adult draw of
``braunschweig.synthesis.locations.education_gravity`` (ADR-0227): the venues of the configured audiences as a
GeoDataFrame ``[location_id, commune_id, capacity, audience, venue_type, venue_evidence, geometry]`` in EPSG:25832,
``capacity`` being the configured weight column.
"""

from __future__ import annotations

import logging
import os
import re

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig import synpp_tokens

logger = logging.getLogger(__name__)

# Helpers whose code this stage runs: synpp hashes only this module's source (ADR-0136). The stage imports no
# project module besides ``braunschweig.synpp_tokens`` (the token helper itself), so the tuples are empty.
_HELPER_MODULES = ()
_DEFERRED_HELPER_MODULE_NAMES = ()

CRS_METRIC = "EPSG:25832"
KEY_VENUES_PATH = "education_adult_venues_path"
DEFAULT_VENUES_PATH = "braunschweig/adult_education/adult_education_venues.csv"
KEY_VENUE_AUDIENCES = "education_adult_venue_audiences"
#: ASSUMPTION (ADR-0227): taught interest courses follow the MiD leisure coding, and second-chance schools belong
#: to the pupil route, so only the general and professional audiences are education destinations here.
DEFAULT_VENUE_AUDIENCES = ["general", "professional"]
KEY_VENUE_WEIGHT = "education_adult_venue_weight"
DEFAULT_VENUE_WEIGHT = "choice_weight"
MUNICIPALITIES_STAGE = "data.spatial.municipalities"

VENUE_COLUMNS = (
    "site_id", "location_id", "venue_name", "venue_type", "audience", "venue_evidence", "use_evidence_period",
    "has_documented_use", "has_dated_2025_use", "teaching_address", "district_code", "location_basis",
    "x_25832", "y_25832", "weight_low", "choice_weight", "weight_high", "capacity_method", "method_parameter",
    "source_keys",
)
SOURCE_COLUMNS = ("source_key", "url", "scope")
AUDIENCES = ("general", "professional", "restricted")
WEIGHT_COLUMNS = ("weight_low", "choice_weight", "weight_high")

LOCATION_ID_PREFIX = "adult_"


def venue_location_id(site_id: str) -> str:
    """The facility id of a venue: ``adult_`` plus the site id, each run of non-alphanumerics as one ``_``."""
    return LOCATION_ID_PREFIX + re.sub(r"[^0-9A-Za-z]+", "_", str(site_id))


def split_source_keys(value) -> list[str]:
    """The source keys of one row (whitespace separated); an empty or missing cell gives an empty list."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return []
    return str(value).split()


def read_venue_table(path) -> pd.DataFrame:
    """Read a committed table (``#`` header lines skipped) with every cell as text, exactly as written."""
    with open(path, encoding="utf-8") as handle:
        skip = 0
        for line in handle:
            if not line.startswith("#"):
                break
            skip += 1
    return pd.read_csv(path, skiprows=skip, dtype=str, keep_default_na=False)


def _ids(frame: pd.DataFrame, mask) -> str:
    return ", ".join(sorted(set(frame.loc[mask, "site_id"].astype(str))))


def validate_venue_table(frame: pd.DataFrame) -> None:
    """Raise ``ValueError`` naming the offending ``site_id`` values when the table breaks the contract."""
    missing = [c for c in VENUE_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError("venue table lacks columns %s" % missing)
    problems = []

    def add(reason, mask):
        mask = pd.Series(np.asarray(mask, dtype=bool), index=frame.index)
        if mask.any():
            problems.append("%s: %s" % (reason, _ids(frame, mask)))

    add("duplicate site_id", frame["site_id"].duplicated(keep=False))
    add("duplicate location_id", frame["location_id"].duplicated(keep=False))
    for column in ("x_25832", "y_25832") + WEIGHT_COLUMNS:
        add("non-finite %s" % column, ~np.isfinite(pd.to_numeric(frame[column], errors="coerce")))
    low, mid, high = (pd.to_numeric(frame[c], errors="coerce") for c in WEIGHT_COLUMNS)
    add("weight <= 0", (low <= 0) | (mid <= 0) | (high <= 0))
    add("weight_low > choice_weight", low > mid)
    add("choice_weight > weight_high", mid > high)
    add("audience outside %s" % (AUDIENCES,), ~frame["audience"].isin(AUDIENCES))
    no_key = frame["source_keys"].map(lambda v: not split_source_keys(v))
    add("documented row without a source key", (frame["venue_evidence"] == "documented") & no_key)
    if problems:
        raise ValueError("; ".join(problems))
    plausible_no_key = (frame["venue_evidence"] == "plausible") & no_key
    logger.info("[adult venues] %d rows; %d plausible rows without an external source key "
                "(building-use classification of the 2025 building release)", len(frame), int(plausible_no_key.sum()))


def check_venue_settings(audiences, weight_column) -> None:
    """Raise ``ValueError`` naming the key for an unknown audience, an empty audience list or an unknown weight."""
    if isinstance(audiences, str) or not audiences:
        raise ValueError(f"{KEY_VENUE_AUDIENCES} must be a non-empty list of audiences from {AUDIENCES}, "
                         f"got {audiences!r}")
    unknown = [a for a in audiences if a not in AUDIENCES]
    if unknown:
        raise ValueError(f"{KEY_VENUE_AUDIENCES}: unknown audience {unknown}; the table knows {AUDIENCES}")
    if weight_column not in WEIGHT_COLUMNS:
        raise ValueError(f"{KEY_VENUE_WEIGHT}: unknown weight column {weight_column!r}; the table has "
                         f"{WEIGHT_COLUMNS}")


def build_venue_facilities(table: pd.DataFrame, municipalities, audiences, weight_column) -> gpd.GeoDataFrame:
    """The venues of ``audiences`` as a facility frame, ``capacity`` = ``weight_column`` (teaching-place proxy).

    ``commune_id`` is the ``commune_id`` of the municipality polygon that contains the point (a point on a shared
    boundary takes the smallest ``commune_id`` of the polygons that contain it, so the result does not depend on the
    row order of the layer); a venue in no polygon raises with its site ids. The kept and dropped venues are logged.
    """
    check_venue_settings(audiences, weight_column)
    validate_venue_table(table)
    kept = table[table["audience"].isin(audiences)].reset_index(drop=True)
    if kept.empty:
        raise ValueError(f"[adult venues] no venue of the audiences {list(audiences)} in the table; the adult draw "
                         f"would have no destination")
    points = gpd.GeoDataFrame(
        {"location_id": kept["location_id"].astype(str), "audience": kept["audience"],
         "venue_type": kept["venue_type"], "venue_evidence": kept["venue_evidence"],
         "capacity": pd.to_numeric(kept[weight_column]).astype(float), "site_id": kept["site_id"]},
        geometry=gpd.points_from_xy(pd.to_numeric(kept["x_25832"]), pd.to_numeric(kept["y_25832"])), crs=CRS_METRIC)
    layer = municipalities[["commune_id", "geometry"]]
    if layer.crs is not None:
        layer = layer.to_crs(CRS_METRIC)
    joined = gpd.sjoin(points.reset_index(names="row"), layer, how="left", predicate="within").drop(
        columns="index_right")
    joined = joined.sort_values(["row", "commune_id"], kind="mergesort").drop_duplicates("row")
    outside = joined["commune_id"].isna()
    if outside.any():
        raise ValueError("[adult venues] venue(s) outside every municipality of data.spatial.municipalities: "
                         + ", ".join(sorted(joined.loc[outside, "site_id"].astype(str))))
    out = gpd.GeoDataFrame(joined.sort_values("row"), geometry="geometry", crs=CRS_METRIC)
    out = out[["location_id", "commune_id", "capacity", "audience", "venue_type", "venue_evidence",
               "geometry"]].reset_index(drop=True)
    out.attrs["weight_column"] = weight_column   # named in the print line of the adult draw
    dropped = len(table) - len(out)
    logger.info("[adult venues] kept %d/%d venues (%s), %.0f places (%s); dropped by audience %d", len(out),
                len(table), ", ".join(audiences), out["capacity"].sum(), weight_column, dropped)
    return out


def configure(context):
    context.config("data_path")
    context.config(KEY_VENUES_PATH, DEFAULT_VENUES_PATH)
    audiences = context.config(KEY_VENUE_AUDIENCES, DEFAULT_VENUE_AUDIENCES)
    weight_column = context.config(KEY_VENUE_WEIGHT, DEFAULT_VENUE_WEIGHT)
    check_venue_settings(audiences, weight_column)
    context.stage(MUNICIPALITIES_STAGE)


def _table_path(context) -> str:
    return os.path.join(str(context.config("data_path")), context.config(KEY_VENUES_PATH))


def execute(context):
    path = _table_path(context)
    if not os.path.isfile(path):
        raise RuntimeError(f"[adult venues] {KEY_VENUES_PATH} not found: {path}")
    return build_venue_facilities(read_venue_table(path), context.stage(MUNICIPALITIES_STAGE),
                                  context.config(KEY_VENUE_AUDIENCES), context.config(KEY_VENUE_WEIGHT))


def validate(context):
    """The helper token plus the content digest of the table (CRLF-neutral), so an edited table devalidates the stage."""
    path = _table_path(context)
    if not os.path.isfile(path):
        raise RuntimeError(f"[adult venues] {KEY_VENUES_PATH} not found: {path}")
    return {"helpers": synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                                 stage_label=__name__ + ".validate()"),
            "venue_files": {KEY_VENUES_PATH: synpp_tokens.text_file_sha256(path)}}
