"""Dual-source loader for the synthetic population: either a finished eqasim run
output directory or the synpp simulation cache. MATSim does not change person /
household attributes, so both sources carry the synthesized attributes; the run
output additionally carries realised trips (not needed here)."""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import pandas as pd

from braunschweig.analysis.pipeline_trips_file import resolve_pipeline_trips_path
from braunschweig.population import check_attributes as _check

LOGGER = logging.getLogger("braunschweig.analysis.population_source")


@dataclass(frozen=True)
class PopulationFrames:
    persons: pd.DataFrame
    households: pd.DataFrame
    homes: gpd.GeoDataFrame
    vehicles: pd.DataFrame | None
    source_kind: str
    source_path: str
    prefix: str
    # Donor-derived activity chains (purpose + times). Present when a
    # ``<prefix>trips.csv`` exists next to the population CSVs; consumed by the
    # trip-coherence check (optimization step 2). None when absent. While the portal
    # layer is on, ``<prefix>trips_pre_portal.csv`` (the donor day before the outside
    # stays, eqasim-bs#442) is read instead when it exists.
    trips: pd.DataFrame | None = None


def _detect_prefix(directory: Path) -> str:
    candidates = sorted(directory.glob("*_persons.csv"))
    if not candidates:
        raise FileNotFoundError(
            f"No *_persons.csv in {directory}; pass prefix explicitly."
        )
    if len(candidates) > 1:
        # An alphabetical pick among MULTIPLE populations is arbitrary -- make
        # it loud so a wrong-population validation cannot happen silently.
        LOGGER.warning(
            "%d *_persons.csv candidates in %s; picking %r alphabetically. "
            "Pass an explicit prefix to disambiguate (candidates: %s)",
            len(candidates), directory, candidates[0].name,
            [c.name for c in candidates])
    return candidates[0].name[: -len("persons.csv")]


def _read_dir(directory: Path, prefix: str, kind: str) -> PopulationFrames:
    persons = pd.read_csv(directory / f"{prefix}persons.csv", sep=";")
    households = pd.read_csv(directory / f"{prefix}households.csv", sep=";")
    homes_path = directory / f"{prefix}homes.gpkg"
    if not homes_path.exists():
        # A cache/output that stopped before the LOCATIONS stage carries the population
        # CSVs but no home geometry. Every geography-keyed check downstream needs it
        # (spatial.assign_geographies derives the Kreis from these points), so this cannot
        # be skipped without turning the report into a silently partial one -- the report
        # would still claim to validate the controls while omitting every per-Kreis fit.
        # Fail here instead, naming what is missing and the route that does work, because
        # the bare geopandas read error names only a path (issue #327).
        raise FileNotFoundError(
            f"{prefix}homes.gpkg is missing from {directory}, so this is a POPULATION-ONLY "
            f"{kind} (the locations stage has not run, e.g. an interrupted run or a "
            "population-only smoke). run_population_validation needs the home geometry for "
            "every geography-keyed check and deliberately does not produce a partial report "
            "without it. Either point --run-output-dir / --sim-cache at a run that reached "
            "the locations stage, or read the aggregates from the stage pickle directly, "
            "which is the supported route for a population-only cache "
            "(docs/registry/features/population_validation.yml records it).")
    homes = gpd.read_file(homes_path)
    vehicles_path = directory / f"{prefix}vehicles.csv"
    vehicles = pd.read_csv(vehicles_path, sep=";") if vehicles_path.exists() else None
    # The diary validators compare these trips with a survey, so the pre-portal file wins when it exists
    # (resolve_pipeline_trips_path logs the choice); otherwise this is the plain <prefix>trips.csv read.
    trips_path = resolve_pipeline_trips_path(directory, prefix)
    trips = pd.read_csv(trips_path, sep=";") if trips_path is not None else None
    LOGGER.info(
        "Loaded population from %s (%s): persons=%d households=%d homes=%d vehicles=%s trips=%s",
        directory, kind, len(persons), len(households), len(homes),
        "absent" if vehicles is None else len(vehicles),
        "absent" if trips is None else len(trips),
    )
    return PopulationFrames(
        persons, households, homes, vehicles, kind, str(directory), prefix, trips)


def _refuse_table(path: Path, reason: str) -> ValueError:
    return ValueError(
        f"The check table {path} does not belong to these persons: {reason}. It was probably written beside a "
        f"different persons.csv (or the persons file was replaced afterwards); joining it would attach another "
        f"person's attributes. Write it again with the run that wrote the persons file, or remove it to validate "
        f"without the check columns.")


def _require_table_of_these_persons(table: pd.DataFrame, persons: pd.DataFrame, path: Path) -> None:
    """Raise unless ``table`` holds exactly the persons of ``persons``, each in the same household.

    The join is by person id; a table of another population would silently attach the wrong attributes to every
    person, so the person ids must be equal as sets, unique on both sides, and the household of every person equal.

    Limit: the ids of the synthesis are row numbers (``synthesis.population.sampled``), so equal ids do not prove
    the same population. A table copied into the folder by hand, or a ``persons.csv`` rewritten by older code beside
    an existing table, is not detected. ``output_day`` closes the usual route (a table left by an earlier run) by
    deleting its own file before it writes; there is no fingerprint of the population here.
    """
    for frame, name in ((table, "the table"), (persons, "persons.csv")):
        missing = [column for column in _check.TABLE_KEY_COLUMNS if column not in frame.columns]
        if missing:
            raise _refuse_table(path, f"{name} has no column {missing}")
    for frame, name in ((table, "the table"), (persons, "persons.csv")):
        duplicated = int(frame["person_id"].duplicated().sum())
        if duplicated:
            raise _refuse_table(path, f"{name} holds {duplicated} person ids more than once")
    not_in_table = int((~persons["person_id"].isin(table["person_id"])).sum())
    not_in_persons = int((~table["person_id"].isin(persons["person_id"])).sum())
    if not_in_table or not_in_persons:
        raise _refuse_table(
            path, f"{not_in_table} of the {len(persons)} persons of persons.csv are not in the table and "
                  f"{not_in_persons} of its {len(table)} persons are not in persons.csv (person_id dtype: "
                  f"persons.csv {persons['person_id'].dtype}, table {table['person_id'].dtype})")
    household_in_table = table.set_index("person_id")["household_id"].reindex(persons["person_id"]).to_numpy()
    changed = int((household_in_table != persons["household_id"].to_numpy()).sum())
    if changed:
        raise _refuse_table(path, f"{changed} persons live in another household than in persons.csv")


def _join_check_table(frames: PopulationFrames) -> pd.DataFrame:
    """The persons with the columns of the check table, or the persons unchanged when there is no table."""
    persons = frames.persons
    path = _check.check_table_path(frames.source_path, frames.prefix)
    if not path.exists():
        origin = ("a synthesis cache (the output stage writes the table into the run output folder, never into "
                  "the cache)" if frames.source_kind == "sim_cache"
                  else "an archive written before the check table existed, or %s=false" % _check.KEY_ENABLED)
        LOGGER.warning(
            "%s is missing from %s (%s): the check columns %s are not available and the controls that need them "
            "cannot be measured.", path.name, frames.source_path, origin, list(_check.CHECK_ATTRIBUTE_COLUMNS))
        return persons
    table = pd.read_parquet(path)
    _require_table_of_these_persons(table, persons, path)
    in_table = [column for column in _check.CHECK_ATTRIBUTE_COLUMNS if column in table.columns]
    own = [column for column in in_table if column in persons.columns]
    to_join = [column for column in in_table if column not in persons.columns]
    not_in_table = [column for column in _check.CHECK_ATTRIBUTE_COLUMNS if column not in table.columns]
    if not_in_table:
        LOGGER.warning("%s holds no column %s (the producer did not have it): the controls that need them cannot "
                       "be measured.", path.name, not_in_table)
    if own:
        LOGGER.info("%s: the persons table already has the column(s) %s; they are kept, not replaced.",
                    path.name, own)
    if not to_join:
        return persons
    # Row order, length and index of the persons stay: a left merge keeps the order of its left frame, and the
    # one_to_one validation plus the exact person match above make the length equal.
    joined = persons.merge(table[["person_id", *to_join]], on="person_id", how="left", validate="one_to_one")
    joined.index = persons.index
    LOGGER.info("%s: joined %s to %d of %d persons by person_id (primary path; the table matched every person).",
                path.name, to_join, len(joined), len(persons))
    return joined


def _join_household_columns(persons: pd.DataFrame, households: pd.DataFrame) -> pd.DataFrame:
    """The persons with the household columns of ``households.csv`` that the persons table lacks.

    A column whose source is absent is skipped with a WARNING naming it; a household id that occurs twice in
    ``households`` or a person of a household that ``households`` does not list raises, because either would attach
    another household's value (or none) to a person.
    """
    wanted = [column for column in _check.HOUSEHOLD_CHECK_COLUMNS if column not in persons.columns]
    if not wanted:
        return persons
    if "household_id" not in persons.columns or "household_id" not in households.columns:
        LOGGER.warning("The household columns %s are not joined: household_id is missing from %s.", wanted,
                       "persons" if "household_id" not in persons.columns else "households")
        return persons
    available = [column for column in wanted if column in households.columns]
    if len(available) < len(wanted):
        LOGGER.warning("The household column(s) %s are not joined: households has no such column.",
                       [column for column in wanted if column not in available])
    if not available:
        return persons
    duplicated = int(households["household_id"].duplicated().sum())
    if duplicated:
        raise ValueError(f"households holds {duplicated} household_id values more than once; the household "
                         f"columns {available} cannot be joined to the persons without guessing which row is meant.")
    unknown = int((~persons["household_id"].isin(households["household_id"])).sum())
    if unknown:
        raise ValueError(f"{unknown} of {len(persons)} persons live in a household that households does not list; "
                         f"the household columns {available} would be empty for them. Check that persons and "
                         "households come from the same run.")
    joined = persons.merge(households[["household_id", *available]], on="household_id", how="left",
                           validate="many_to_one")
    joined.index = persons.index
    LOGGER.info("Joined the household columns %s from households to %d persons by household_id.", available,
                len(joined))
    return joined


def with_check_attributes(frames: PopulationFrames) -> PopulationFrames:
    """The frames with the PopulationSim check columns on the persons, for the PopulationSim validation.

    Joins the columns of ``braunschweig.population.check_attributes.CHECK_ATTRIBUTE_COLUMNS`` from
    ``<prefix>population_check_attributes.parquet`` next to the population files, and the household columns
    ``HOUSEHOLD_CHECK_COLUMNS`` from ``frames.households``. A column the persons already have is kept. The
    persons keep their row order, length and index; ``frames`` is not modified.

    A check table that does not belong to the persons (other person ids, a duplicated id, another household of a
    person) raises ``ValueError``; a missing table (an older archive) is a WARNING and leaves the check columns
    out, while the household columns are still joined. The persons need ``person_id`` and ``household_id`` only when
    the table file exists.
    """
    persons = _join_household_columns(_join_check_table(frames), frames.households)
    return dataclasses.replace(frames, persons=persons)


def _resolve_cache_dir(sim_cache: Path) -> Path:
    """Return the directory inside the synpp cache that holds the eqasim output
    files, picking the newest *_persons.csv match anywhere under the cache."""
    matches = sorted(sim_cache.rglob("*_persons.csv"), key=lambda p: p.stat().st_mtime)
    if not matches:
        raise FileNotFoundError(
            f"No *_persons.csv found anywhere under sim cache {sim_cache}."
        )
    if len(matches) > 1:
        # Newest-mtime pick across cache dirs is fragile (a touch/copy can
        # reorder it) -- log which one won so a stale pick is visible.
        LOGGER.warning(
            "%d *_persons.csv matches under %s; picking newest by mtime: %s",
            len(matches), sim_cache, matches[-1])
    return matches[-1].parent


def load_population(
    run_output_dir: str | None = None,
    sim_cache: str | None = None,
    prefix: str | None = None,
) -> PopulationFrames:
    """Load the synthetic population from exactly one source.

    Pass either ``run_output_dir`` (finished eqasim run) or ``sim_cache`` (synpp
    cache). Raises ``ValueError`` if neither or both are given.
    """
    if (run_output_dir is None) == (sim_cache is None):
        raise ValueError(
            "Pass exactly ONE of run_output_dir / sim_cache "
            f"(got run_output_dir={run_output_dir!r}, sim_cache={sim_cache!r})."
        )
    if run_output_dir is not None:
        directory = Path(run_output_dir).resolve()
        if not directory.is_dir():
            raise FileNotFoundError(f"run_output_dir does not exist: {directory}")
        return _read_dir(directory, prefix or _detect_prefix(directory), "run_output")

    cache_root = Path(sim_cache).resolve()
    if not cache_root.is_dir():
        raise FileNotFoundError(f"sim_cache does not exist: {cache_root}")
    directory = _resolve_cache_dir(cache_root)
    return _read_dir(directory, prefix or _detect_prefix(directory), "sim_cache")
