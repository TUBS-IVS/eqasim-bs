"""The population check table: PopulationSim attributes that ``persons.csv`` does not carry (issue #771).

The PopulationSim validation compares a finished population with the targets of its controls, but the person
attributes of several controls (household type, building type, activity status, school and vocational degree, the
regional key of the PopulationSim cell) exist only in the synthesis cache. ``persons.csv`` stays as it is (no MiD
answer code enters the table that is handed on); the producer writes these columns into a separate table beside it:

``<output_prefix>population_check_attributes.parquet`` in ``output_path`` -- ``person_id``, ``household_id`` and the
columns of :data:`CHECK_ATTRIBUTE_COLUMNS` that the producer holds. Always Parquet, independent of ``output_formats``,
because ``RegionalSchlussel_ARS`` is a text key whose leading zero a CSV round trip would lose. It never carries the
survey ids ``H_ID`` / ``P_ID`` or any ``source_*`` / ``attribute_source_*`` provenance column.

:func:`write_check_table` writes it (called by ``braunschweig.synthesis.commute_day.output_day``);
``braunschweig.analysis.population_validation.population_source.with_check_attributes`` reads it back and joins it
onto the persons. The household size and the housing tenure are household attributes: ``households.csv`` already
holds them (:data:`HOUSEHOLD_CHECK_COLUMNS`), so the reader takes them from there and the table does not repeat them.

Pandas only, so the analysis side imports it without the synthesis stack.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

_LOG_TAG = "[population check table]"

#: Switch of the writer in ``output_day``: false writes nothing and leaves every other output byte-identical.
KEY_ENABLED = "braunschweig.population_check_table.enabled"
DEFAULT_ENABLED = True

#: Person-level columns of the enriched persons that ``persons.csv`` lacks and the check table holds. The order is
#: the column order of the table.
CHECK_ATTRIBUTE_COLUMNS = (
    "hh_type5", "building_type_3class", "P_TAET", "bildung1", "bildung2", "RegionalSchlussel_ARS")

#: Household-level columns the reader takes from ``households.csv``; they are not in the table.
HOUSEHOLD_CHECK_COLUMNS = ("household_size", "housing_tenure")

#: Keys of the table: the person, and the household the person lives in (the reader refuses a table whose household
#: of a person differs from ``persons.csv``).
TABLE_KEY_COLUMNS = ("person_id", "household_id")

TABLE_FILE_STEM = "population_check_attributes"


def check_table_path(output_path, output_prefix) -> Path:
    """Path of the check table of the run written with ``output_prefix`` into ``output_path``."""
    return Path(output_path) / f"{output_prefix}{TABLE_FILE_STEM}.parquet"


def remove_leftover_check_table(output_path, output_prefix):
    """Delete the check table of an earlier run in this output folder and return its path, or ``None`` if none exists.

    ``output_day`` calls this before any writer runs, whatever the switch says. The person and household ids of the
    synthesis are row positions (``synthesis.population.sampled``), so a table left by an earlier run matches the next
    run's ``persons.csv`` by id and the reader could not tell it from the new one: it would attach the old
    attributes without an error. Deleting first leaves this run's table, or none, never an old one -- also when the
    switch is false, when the producer holds no check column, and when a later writer fails.

    Only the one file :func:`check_table_path` names is removed (no pattern): the tables of other prefixes in the
    same folder are other runs' output. Logs the deletion at INFO.
    """
    path = check_table_path(output_path, output_prefix)
    if not path.is_file():
        return None
    path.unlink()
    logger.info("%s deleted %s left by an earlier run in this output folder: ids are row numbers, so an old table "
                "would match this run's persons.csv by id.", _LOG_TAG, path)
    return path


def write_check_table(persons, output_path, output_prefix):
    """Write the check table from the enriched ``persons`` frame and return its path, or ``None`` if nothing is written.

    Holds ``person_id``, ``household_id`` and the columns of :data:`CHECK_ATTRIBUTE_COLUMNS` that ``persons`` has,
    in the order of that tuple and in the row order of ``persons``. A producer that holds none of them (a population
    that is not built by PopulationSim) gets no file and one INFO line. A producer that holds only some gets a file
    with those and a WARNING naming the others, so a validator that later reports a control as not measured can be
    traced to the column that was never written. ``persons`` is not modified.

    Raises ``ValueError`` when ``persons`` lacks ``person_id`` or ``household_id`` or holds a person id twice or
    leaves one of the two empty: such a table could never be matched to ``persons.csv``, so it is not written.
    The output directory must exist (the vendored writer creates it).
    """
    present = [column for column in CHECK_ATTRIBUTE_COLUMNS if column in persons.columns]
    if not present:
        logger.info("%s the persons frame holds none of the check columns %s (a population not built by "
                    "PopulationSim): no check table is written.", _LOG_TAG, list(CHECK_ATTRIBUTE_COLUMNS))
        return None
    missing_keys = [column for column in TABLE_KEY_COLUMNS if column not in persons.columns]
    if missing_keys:
        raise ValueError(
            f"{_LOG_TAG} the persons frame lacks the key column(s) {missing_keys} (present: "
            f"{sorted(persons.columns)[:20]}); the check table could not be matched to persons.csv.")
    for column in TABLE_KEY_COLUMNS:
        if persons[column].isna().any():
            raise ValueError(f"{_LOG_TAG} {int(persons[column].isna().sum())} persons have an empty {column}; "
                             "the check table could not be matched to persons.csv.")
    duplicated = persons["person_id"].duplicated()
    if duplicated.any():
        raise ValueError(
            f"{_LOG_TAG} {int(duplicated.sum())} person ids occur more than once in the persons frame (first: "
            f"{persons.loc[duplicated, 'person_id'].iloc[0]!r}); the check table needs one row per person.")
    absent = [column for column in CHECK_ATTRIBUTE_COLUMNS if column not in present]
    if absent:
        logger.warning("%s the persons frame lacks the check column(s) %s: the table is written without them, so "
                       "the controls that need them cannot be measured from this run output.", _LOG_TAG, absent)
    table = persons[[*TABLE_KEY_COLUMNS, *present]]
    path = check_table_path(output_path, output_prefix)
    table.to_parquet(path, index=False)
    logger.info("%s wrote %s (%d persons, columns %s): the PopulationSim attributes persons.csv does not carry.",
                _LOG_TAG, path, len(table), present)
    return path
