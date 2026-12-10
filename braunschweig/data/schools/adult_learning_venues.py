"""Contract of the committed adult learning venue table (#746).

The table lists the places where adults take part in institutional education (adult-education centres,
professional academies, training sites, ...). A later stage sends adult education trips to these venues instead
of to schools. This module owns only the column contract, the facility id of a venue and the validation; the
reduction of the local review table to the committed columns is ``scripts/extract_adult_education_venues.py``,
and the table itself is ``eqasim-data/data/braunschweig/adult_education/adult_education_venues.csv`` (record
``docs/registry/data/adult_education_venues.yml``).

The weights are a proxy for teaching places (rooms or area of the venue), not daily arrivals. ASSUMPTION: the
weights are uncalibrated; the ``weight_low`` / ``weight_high`` pair brackets the central ``choice_weight``.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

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
