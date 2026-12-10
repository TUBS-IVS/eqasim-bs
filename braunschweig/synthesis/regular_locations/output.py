"""Schema and writer of the register of regular locations (issue #203).

The register holds one row per modelled person (residents and in-commuters) with that person's ONE regular work
location, kept apart from what the person does on the model day. It is assembled by the sink stage
``braunschweig.synthesis.regular_locations.stage`` and written by the synthesis output
(``braunschweig.synthesis.commute_day.output_day``) when ``braunschweig.regular_locations.enabled`` is true.

The columns come in per-purpose blocks (:data:`REGISTER_PURPOSES`; every purpose column is prefixed with the
purpose), so an education block is an addition of columns, not a redesign; :data:`REGISTER_SCHEMA_VERSION` changes
with any change of a column's meaning or type.

Columns (:data:`REGISTER_COLUMNS`):

* ``person_id`` (int64), ``residence_group`` (``resident`` / ``incommuter``), ``home_district`` (5-digit Kreis code
  with its leading zero, nullable string).
* The role block of ``braunschweig.synthesis.regular_locations.roles`` (``work_role`` ... ``work_supplement_eligible``).
* ``work_regular_location_id``, ``work_site_id`` (pinned site of the regular location), ``work_day_site_id`` (pinned
  site of the model-day work location), ``work_regular_zone_id`` (zone of the regular location),
  ``work_resolution`` (:data:`WORK_RESOLUTIONS`), ``work_assignment_source`` (:data:`WORK_ASSIGNMENT_SOURCES`),
  ``work_unresolved_reason``.
* ``commute_day_state``, ``day_absence_state``: the model-day states of the commute-day and day-absence stages.

All ids are nullable strings; a missing value is a null, never an empty string or ``"nan"``.

Files (:func:`write_register`): ``<prefix>regular_locations.parquet`` and the JSON sidecar
``<prefix>regular_locations.json`` (schema version, purposes, seed, configuration and the counts of
:func:`register_counts`), each written through a temporary file in the target directory and ``os.replace``, so a
crash never leaves a half-written file under the final name.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile

import pandas as pd

logger = logging.getLogger(__name__)

_LOG_TAG = "[regular locations output]"

REGISTER_SCHEMA_VERSION = 1
REGISTER_PURPOSES = ("work",)
REGISTER_FILE_STEM = "regular_locations"

RESIDENCE_GROUPS = ("resident", "incommuter")
#: ``work_resolution``: how precise the regular location is (the three levels of ``work_allocation.RESOLUTIONS``),
#: or why there is none.
WORK_RESOLUTIONS = ("building", "municipality", "district", "no_fixed_workplace", "unresolved")
WORK_ASSIGNMENT_SOURCES = ("fixed_day_location", "supplementary_gravity", "incommuter", "none")

#: Role block (``roles._OUTPUT_COLUMNS`` without ``person_id``).
ROLE_COLUMNS = (
    "work_role", "work_role_source", "employment_status_conflict", "work_day_trip", "work_day_location_id",
    "work_fixed", "fixed_workplace_state", "fixed_workplace_evidence", "work_supplement_eligible",
)
ID_COLUMNS = (
    "home_district", "work_day_location_id", "work_regular_location_id", "work_site_id", "work_day_site_id",
    "work_regular_zone_id",
)
REGISTER_COLUMNS = (
    ("person_id", "residence_group", "home_district")
    + ROLE_COLUMNS
    + ("work_regular_location_id", "work_site_id", "work_day_site_id", "work_regular_zone_id", "work_resolution",
       "work_assignment_source", "work_unresolved_reason", "commute_day_state", "day_absence_state")
)
_BOOL_COLUMNS = ("employment_status_conflict", "work_fixed", "work_supplement_eligible")
_STRING_COLUMNS = tuple(c for c in REGISTER_COLUMNS if c != "person_id" and c not in _BOOL_COLUMNS)


def register_counts(register: pd.DataFrame) -> dict:
    """Counts per residence group: rows, role, role source, assignment source, resolution, unresolved reason.

    Every count is taken within ONE residence group; nothing is summed over residents and in-commuters together,
    because the two groups come from different sources (synthesised residents, modelled in-commuters).
    """
    counts = {}
    for group in RESIDENCE_GROUPS:
        rows = register[register["residence_group"] == group]
        counts[group] = {"rows": int(len(rows))}
        for column in ("work_role", "work_role_source", "work_assignment_source", "work_resolution",
                       "work_unresolved_reason", "fixed_workplace_state"):
            values = rows[column].astype(object).where(rows[column].notna(), "null")
            counts[group][column] = {str(k): int(v) for k, v in sorted(values.value_counts().items())}
    return counts


def _check_register(register: pd.DataFrame) -> None:
    missing = [c for c in REGISTER_COLUMNS if c not in register.columns]
    if missing:
        raise ValueError(f"{_LOG_TAG} the register lacks the column(s) {missing}")
    if register["person_id"].duplicated().any():
        raise ValueError(f"{_LOG_TAG} the register has {int(register['person_id'].duplicated().sum())} duplicate "
                         "person_id value(s)")
    for column, allowed in (("residence_group", RESIDENCE_GROUPS), ("work_resolution", WORK_RESOLUTIONS),
                            ("work_assignment_source", WORK_ASSIGNMENT_SOURCES)):
        bad = sorted(set(register[column].dropna().astype(str)) - set(allowed))
        if bad:
            raise ValueError(f"{_LOG_TAG} {column} value(s) {bad} are outside {allowed}")
    for column in ID_COLUMNS:
        if (register[column].astype(object) == "nan").any() or (register[column].astype(object) == "").any():
            raise ValueError(f"{_LOG_TAG} {column} holds 'nan' or '' strings; a missing id must be a null")


def _replace_atomically(path: str, write) -> None:
    """Write through a temporary file in the target directory, then ``os.replace`` it onto ``path``."""
    directory = os.path.dirname(os.path.abspath(path))
    handle, temporary = tempfile.mkstemp(prefix=".tmp_", suffix=os.path.splitext(path)[1], dir=directory)
    os.close(handle)
    try:
        write(temporary)
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise


def write_register(register: pd.DataFrame, diagnostics: dict, output_path: str, prefix: str) -> list[str]:
    """Write ``<prefix>regular_locations.parquet`` and ``<prefix>regular_locations.json``; return both paths.

    ``register`` has :data:`REGISTER_COLUMNS` (extra columns are dropped); ``diagnostics`` is the dict of the
    register stage (``random_seed``, ``config`` and the stage's own counts). Raises ``ValueError`` on a missing
    column, a duplicate ``person_id``, a value outside the documented sets or an id written as ``"nan"`` / ``""``.
    """
    _check_register(register)
    frame = register[list(REGISTER_COLUMNS)].copy()
    frame["person_id"] = frame["person_id"].astype("int64")
    frame = frame.astype({c: "string" for c in _STRING_COLUMNS})
    frame = frame.astype({c: "bool" for c in _BOOL_COLUMNS})
    frame = frame.sort_values("person_id", kind="mergesort").reset_index(drop=True)

    stem = os.path.join(output_path, f"{prefix}{REGISTER_FILE_STEM}")
    parquet_path, sidecar_path = f"{stem}.parquet", f"{stem}.json"
    _replace_atomically(parquet_path, lambda path: frame.to_parquet(path, index=False, engine="pyarrow"))

    sidecar = {
        "schema_version": REGISTER_SCHEMA_VERSION,
        "purposes": list(REGISTER_PURPOSES),
        "random_seed": diagnostics.get("random_seed"),
        "config": diagnostics.get("config", {}),
        "counts": register_counts(frame),
        "diagnostics": {k: v for k, v in diagnostics.items() if k not in ("random_seed", "config")},
    }
    text = json.dumps(sidecar, indent=1, sort_keys=True, allow_nan=False) + "\n"

    def _write_text(path):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)

    _replace_atomically(sidecar_path, _write_text)
    logger.info("%s wrote %s (%d rows: %s) and %s", _LOG_TAG, parquet_path, len(frame),
                ", ".join(f"{g} {sidecar['counts'][g]['rows']}" for g in RESIDENCE_GROUPS), sidecar_path)
    return [parquet_path, sidecar_path]
