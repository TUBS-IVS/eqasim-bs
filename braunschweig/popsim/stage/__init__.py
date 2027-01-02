"""synpp stage for the popsim_mid population producer.

Runs the validated popsim_mid chain (prepared cells -> control totals ->
complete-household MiD seed -> PopulationSim per 1 km batch -> merge) and returns
the merged expanded-household table (one row per synthetic household, located by
100 m cell). PopulationSim runs in its own uv environment as a subprocess
(``uv run populationsim``), so the heavy synthesizer stays out of the eqasim
process.

This stage is the popsim_mid *producer*; the selector
(``braunschweig.population.selector``) routes ``population.method == popsim_mid``
here. After the merge it expands the donor households into the full eqasim persons
frame (``braunschweig.popsim.assembly.build_persons``: join the MiD donor persons,
map demographics + attributes, validate against ``braunschweig.population.schema``)
and returns that. The home-location placement (``braunschweig.popsim.handoff``) and
the activity-chain construction (``braunschweig.popsim.trips``) are layered on top
when feeding the spatial / trip stages.

Config keys (all under ``braunschweig.population.popsim.*``); defaults point at the
canonical local-only layout (docs/population/DATA_LAYOUT.md) and the committed
popsimprep PopulationSim config.

The active donor source is controlled by ``braunschweig.population.popsim.source``
(default ``"mid"``). The default ``"mid"`` path is byte-identical to the pre-source
implementation. Setting it to ``"entd"`` routes the seed build, donor
loading, and attribute mapping through the ENTD adapter without changing the
structural PopulationSim orchestration.

Package layout (issue #267 split; formerly one ~1900-line module, itself the
rename of the legacy ``stage.py``): this ``__init__`` is the synpp stage
(``configure``/``execute``/``validate``) and re-exports every extracted submodule
name, so external imports of the stage module path keep working unchanged.
Submodules extracted so far:

    config_keys   All ``KEY_*`` config-key constants (all under
                  ``braunschweig.population.popsim.*``) plus the
                  ``_KREIS_CONTROL_TOGGLE_KEY`` / ``_KREIS_CONTROL_DEFAULT``
                  per-attribute KREIS control lookup dicts. A LEAF submodule
                  (imports nothing from this package), so every other
                  submodule can import these names as a plain sibling import.
    source_resolution
                  Donor-source resolution (``_resolve_source``, a thin factory
                  wrapper around ``braunschweig.popsim.sources.get_source``) and
                  KREIS attribute-control activation (``active_kreis_entries``,
                  MiD-only), reading ``_KREIS_CONTROL_TOGGLE_KEY`` from
                  ``config_keys``.
    tilt_columns  Income-tilt cell-column selection (issue #136): extends the
                  parquet load column list with the tilt cell columns
                  (rent, Eigentuemerquote, HH weight) in the SAME
                  ``load_control_cells`` read, and builds the tilt working
                  frame from the already-loaded cells (``tilt_extra_load_columns``,
                  ``extract_tilt_cells``).
    controls_builder
                  Control-frame assembly: the PopulationSim ``controls.csv``
                  frame (``build_controls_df``), the per-Kreis census-column
                  map (``_kreis_controls_map``), the per-Kreis PERSON totals
                  (``person_band_census_columns``, ``person_total_by_kreis``,
                  ``person_total_by_kreis_min_age``,
                  ``person_total_by_kreis_age_range``) with the single-year
                  census columns they are summed over
                  (``universe_age_census_columns``), the grid-geography
                  control filter (``_grid_geography_controls``) and the
                  aggregation-map / source-column builders
                  (``build_aggregation_map``, ``build_source_columns``).
    cell_attributes
                  Per-cell attribute joining (``join_cell_attributes``: the
                  12-digit ARS + RegioStaR7 join from the loaded cells frame
                  onto the merged PopulationSim output) and Kreis-code
                  derivation (``derive_geo_kreis_from_ars``).
    batch_cache   Work-dir batch cache invalidation: the config-signature
                  filename (``WORK_DIR_SIGNATURE_FILE``), the stale
                  ``batch_*`` folder purge
                  (``purge_stale_batches_on_config_change``) and the
                  work-dir batch-input signature
                  (``compute_batch_config_signature``, backed by
                  ``_frame_content_signature``).

``execute()`` itself is decomposed into the named private orchestration steps
defined directly above it (see the banner comment there): each step is a
verbatim move of one commented block, called in the original order and threading
its data through parameters and return values only, so the call order and the
seeded RNG draw order are unchanged. Two blocks stay inline in ``execute``,
each with its reason documented at the block.

``validate()`` folds the sources of the helper modules this stage's result
depends on into the synpp validation token, because synpp's ``get_stage_hash``
covers only THIS file's source: without the hook a change confined to a helper
devalidates nothing and the stale cached stage output is silently reused.
``validate()``'s own docstring is the SINGLE canonical statement of exactly what
that token covers and what it deliberately does not; read it there rather than
in any summary elsewhere in this package.

DELIBERATE BEHAVIOUR CHANGE (issue #267): this stage previously had NO
``validate()`` at all, so it carried no validation token. Adding one -- and
likewise every later change to the covered SET -- is a one-off cache event:
synpp sees a new token value, so the FIRST run after the change recomputes this
stage and everything downstream exactly once. Every run after that is
cache-stable again, and from then on a helper-only edit correctly recomputes the
stage instead of silently reusing stale output. There is no other behaviour
change.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.census.household_size import kreis_household_stats
from braunschweig.data.mid.income_by_size import (
    load_income_by_size_bundesland,
    load_income_by_size_raumtyp,
)
from braunschweig.data.mid.income_by_status import (
    load_income_by_status_bundesland,
    load_income_by_status_raumtyp,
)

# The two ``braunschweig.data.mid`` income-table modules are ALSO bound as
# modules (not only via their loader functions above) so their sources
# participate in the validation token built by validate() below. The
# ``_data_mid_`` prefix distinguishes them from the ``_mid_`` aliases of the
# ``braunschweig.popsim.mid`` submodules further down; neither prefix collides
# with any name this facade re-exports.
from braunschweig.data.mid import income_by_size as _data_mid_income_by_size
from braunschweig.data.mid import income_by_status as _data_mid_income_by_status

# ``braunschweig.data.census.household_size`` is itself a synpp stage, but this
# stage uses it as a plain function library (``kreis_household_stats``, called in
# _apply_housing_tenure_parity) without declaring the dependency, so the
# validation token below is the only mechanism that can see a change in it. It is
# therefore bound as a MODULE here, in addition to the function import above, so
# its source text is reachable for hashing; the module is imported at module level
# either way (see the ``kreis_household_stats`` import above), so this alias only
# names what is already loaded. See ``validate()`` for the criterion that admits a
# synpp stage into this token. The one helper this stage takes from the enriched
# stage, ``_apply_housing_tenure``, is imported from its ``housing_tenure`` submodule
# inside _apply_housing_tenure_parity, never through the enriched stage package, and
# is covered by dotted NAME in ``_DEFERRED_HELPER_MODULE_NAMES``.
from braunschweig.data.census import household_size as _census_household_size

from braunschweig.popsim import assembly
from braunschweig.popsim import attributes
from braunschweig.popsim import folders
from braunschweig.popsim import batch
from braunschweig.popsim import household_counts
from braunschweig.popsim import household_swap
from braunschweig.popsim import input_consistency_guard as _icg
from braunschweig.popsim import income as _income
from braunschweig.popsim import income_kreis_control as _kic
from braunschweig.popsim import income_spatial_tilt as _ist
from braunschweig.popsim import plausibility as _plausibility
from braunschweig.popsim import passenger_availability as _passenger_availability
from braunschweig.popsim import mid
from braunschweig.popsim import overnight_open_end
from braunschweig.popsim import prepared_cells
from braunschweig.popsim import school_age
from braunschweig.popsim import seed_contract as _seed_contract
from braunschweig.popsim import tool_version
from braunschweig.popsim.income import HIGH_INCOME_THRESHOLD_EUR

# The eight submodules of the braunschweig.popsim.mid helper package, imported
# EXPLICITLY (never via dir() or a glob) so their sources participate in the
# synpp validation token built by validate() below. The package itself is
# already imported above as ``mid``; only these submodule bindings are new.
# The ``_mid_`` prefix is deliberate: it keeps every alias clear of the stage
# facade's re-exported names (e.g. the sibling top-level ``batch`` /
# ``prepared_cells`` modules and ``_kreis_controls_map``), which some of these
# submodule names come close to.
from braunschweig.popsim.mid import batch_folders as _mid_batch_folders
from braunschweig.popsim.mid import control_cells as _mid_control_cells
from braunschweig.popsim.mid import csv_format as _mid_csv_format
from braunschweig.popsim.mid import donor as _mid_donor
from braunschweig.popsim.mid import donor_stratification as _mid_donor_stratification
from braunschweig.popsim.mid import kreis_controls as _mid_kreis_controls
from braunschweig.popsim.mid import leg_repairs as _mid_leg_repairs
from braunschweig.popsim.mid import participation as _mid_participation
from braunschweig.popsim.mid import seed_loading as _mid_seed_loading

# The braunschweig.popsim.sources donor-adapter package enumerated ONE level
# deep, again EXPLICITLY (never via dir() or a glob). The package ``__init__``
# (re-exported below as ``sources`` via source_resolution) is only the small
# name -> adapter registry; the behaviour that shapes this stage's RESULT lives
# in the adapter submodules: ``mid`` is the default donor path, ``entd`` the
# popsim_open path, ``base`` the shared adapter protocol they implement. Listing
# the registry alone would leave a seed-build or attribute-mapping edit invisible
# to the token. Deliberately NOT recursed deeper: the covered set stays bounded
# to one level, exactly as for the mid package above. The package itself is bound
# by its own import rather than through the ``source_resolution`` re-export, so the
# name ``sources`` in ``_HELPER_MODULES`` reads as the package it is, also for the
# static audit (scripts/audit_synpp_helper_hash.py).
from braunschweig.popsim import sources
from braunschweig.popsim.sources import base as _sources_base
from braunschweig.popsim.sources import entd as _sources_entd
from braunschweig.popsim.sources import mid as _sources_mid

# The seven siblings the ENTD adapter was split into (#267/#287). ``entd`` above
# is now only the delegating facade, so without these the attribute mapping, trip
# building, seed construction, diary matching, vocabulary, donor loading and
# schema of the popsim_open donor path would all be invisible to the token -- the
# exact hole the ``sources`` comment above warns about, just one level lower.
# These are import-cost-neutral: ``sources/__init__`` already imports ``entd``,
# which imports all seven.
from braunschweig.popsim.sources import entd_attributes as _sources_entd_attributes
from braunschweig.popsim.sources import entd_diary_matching as _sources_entd_diary_matching
from braunschweig.popsim.sources import entd_donor as _sources_entd_donor
from braunschweig.popsim.sources import entd_schema as _sources_entd_schema
from braunschweig.popsim.sources import entd_seed as _sources_entd_seed
from braunschweig.popsim.sources import entd_trips as _sources_entd_trips
from braunschweig.popsim.sources import entd_vocabulary as _sources_entd_vocabulary

# ---------------------------------------------------------------------------
# Package submodules (extracted stage sections). Every name is re-exported
# here so external consumers (calibration scripts, tests) keep importing from
# the stage module path unchanged.
# Each submodule MUST also be listed in _HELPER_MODULES below so its source
# participates in the synpp cache-validation token.
# ---------------------------------------------------------------------------

from . import batch_cache
# ``hashlib``, ``json`` and ``shutil`` are NOT re-exported from batch_cache any
# more: each is imported from the standard library directly at the top of this
# file instead (as the pre-split module did). Re-exporting them from a
# submodule purely to satisfy namespace parity would make the facade's
# published names depend on batch_cache's own import list -- a later edit that
# dropped one of them from batch_cache would silently break this stage's
# public namespace. The module-level names -- and hence the namespace seen by
# consumers -- are the same objects either way.
from .batch_cache import (  # noqa: F401  (re-exports)
    WORK_DIR_SIGNATURE_FILE,
    _frame_content_signature,
    compute_batch_config_signature,
    purge_stale_batches_on_config_change,
)
from . import cell_attributes
from .cell_attributes import (  # noqa: F401  (re-exports)
    derive_geo_kreis_from_ars,
    join_cell_attributes,
)
from . import config_keys
from .config_keys import (  # noqa: F401  (re-exports)
    DEFAULT_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS,
    DEFAULT_DEPARTURE_TIME_MIN_MODEL_N,
    DEFAULT_DEPARTURE_TIME_MIN_REFERENCE_N,
    DEFAULT_DEPARTURE_TIME_MODEL,
    DEFAULT_ESCORT_PASSIVE_EDUCATION,
    DEFAULT_ESCORT_PASSIVE_FROM_ADULT,
    DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
    DEFAULT_SEED_DAY_FILTER,
    DEFAULT_W_ZWECK_10_AS_LEISURE,
    DEFAULT_WEEKEND_PLAN_MATCH,
    KEY_BATCH_TIMEOUT,
    KEY_BIKES_KREIS_CONTROL,
    KEY_CARS_KREIS_CONTROL,
    KEY_CELLS,
    KEY_CLEANUP_H5,
    KEY_COMPLETE_MEMBERS,
    KEY_SEED_RESOLVE_BINARY_SEX,
    KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE,
    KEY_SEED_RESOLVE_VOCATIONAL_DEGREE,
    SEED_RESOLVE_VOCATIONAL_DEGREE_DEFAULT,
    KEY_BUILDING_TYPE_TARGETS_TO_HOUSEHOLDS,
    KEY_BUILDING_TYPE_CONTROL,
    BUILDING_TYPE_CONTROL_DEFAULT,
    validate_building_type_control,
    validate_tenure_for_own_building,
    validate_seed_resolve_vocational_degree,
    KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE,
    DEFAULT_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE,
    KEY_TIME_IMPUTATION_MODE,
    DEFAULT_TIME_IMPUTATION_MODE,
    KEY_MID_DAY_PLACEMENT,
    DEFAULT_MID_DAY_PLACEMENT,
    KEY_KREIS_BATCH_APPORTIONMENT,
    KEY_KREIS_CONTROLS_FOLLOW_GRIDS,
    KEY_EMPLOYMENT_LEVEL_SOURCE,
    KEY_KREIS_FINE_TOLERANCE,
    KEY_KREIS_FINE_MIN_PERSONS,
    validate_kreis_consistency_keys,
    KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS,
    KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS,
    KEY_FAMILY_CONTROLS,
    MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS_DEFAULT,
    HOUSEHOLD_LESS_CELL_MAX_PERSONS_DEFAULT,
    FAMILY_CONTROLS_DEFAULT,
    KEY_LONE_PARENT_FURTHER_ADULT_SHARE,
    LONE_PARENT_FURTHER_ADULT_SHARE_DEFAULT,
    KEY_PRIVATE_HOUSEHOLDS_ONLY,
    PRIVATE_HOUSEHOLDS_ONLY_DEFAULT,
    validate_household_universe_keys,
    KEY_HOUSEHOLD_SWAP,
    HOUSEHOLD_SWAP_DEFAULT,
    KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS,
    KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS,
    KEY_SEED_CONTRACT_MODE,
    KEY_MID_PASSENGER_AVAILABILITY,
    KEY_HOUSEHOLD_DRIVER_PREFERENCE,
    KEY_CONTROL_TIERS,
    KEY_SCHOOL_AGE,
    DEFAULT_CONTROL_TIERS,
    DEFAULT_CONTROLS_SOURCE,
    KEY_CONTROLS,
    KEY_CONTROLS_SOURCE,
    KEY_CLOSURE_DWELL_MIN_OBS,
    KEY_CLOSURE_DWELL_MODEL,
    KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS,
    KEY_DEPARTURE_TIME_MIN_MODEL_N,
    KEY_DEPARTURE_TIME_MIN_REFERENCE_N,
    KEY_DEPARTURE_TIME_MODEL,
    KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS,
    KEY_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER,
    KEY_DONOR_MATCH_PASSENGER_ACCESS,
    KEY_DIARY_MATCH_HARD_EMPLOYMENT,
    KEY_DIARY_PLAN_MATCH,
    KEY_DROP_LEADING_ARRIVE_HOME_LEG,
    KEY_KEEP_OVERNIGHT_OPEN_ENDS,
    DEFAULT_KEEP_OVERNIGHT_OPEN_ENDS,
    KEY_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE,
    DEFAULT_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE,
    KEY_EBIKE_KREIS_CONTROL,
    KEY_EBIKE_SEED_COLUMN,
    KEY_EDUCATION_BY_AGE_CONTROL,
    KEY_EDUCATION_PARTICIPATION_CONTROL,
    KEY_EMPLOYMENT_GRID,
    KEY_STUDENT_EMPLOYMENT_CONCEPT,
    DEFAULT_STUDENT_EMPLOYMENT_CONCEPT,
    KEY_STUDENT_EDUCATION_CONTROL,
    DEFAULT_STUDENT_EDUCATION_CONTROL,
    KEY_STUDENT_WORK_LEG_CONTROL,
    KEY_STUDENT_SEASON_TICKET_CONTROL,
    KEY_STUDENT_HOME_AREA_KREISE,
    DEFAULT_STUDENT_HOME_AREA_KREISE,
    KEY_STUDENT_EDUCATION_ROLE_SPLIT,
    DEFAULT_STUDENT_EDUCATION_ROLE_SPLIT,
    KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT,
    DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT,
    OWN_WORK_WEEKDAY_FACTORS_RELPATH,
    KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES,
    DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES,
    OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH,
    KEY_STUDENT_EDUCATION_ROLE_MIX_PATH,
    DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH,
    KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE,
    EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX,
    EMPLOYMENT_GRID_AGE_SHAPE_SOURCES,
    EMPLOYMENT_GRID_AGE_SHAPE_ZENSUS_2000S_2001,
    KEY_ESCORT_PARTICIPATION_CONTROL,
    KEY_ESCORT_PASSIVE_EDUCATION,
    KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES,
    KEY_EXCLUDE_RBW_LEGS,
    KEY_FINE_TEEN_AGE_BANDS,
    KEY_EMPLOYMENT_STATUS_KREIS_CONTROL,
    KEY_ESCORT_PASSIVE_FROM_ADULT,
    KEY_PT_TICKET_KREIS_CONTROL,
    KEY_PT_TICKET_NEVER_GROUP,
    KEY_IMPORTANCE_PROFILE,
    KEY_INCOME_KC,
    KEY_INCOME_KC_HHSIZE,
    KEY_INCOME_KC_METHOD,
    KEY_INCOME_KC_PARETO,
    KEY_INCOME_KC_PARETO_ALPHA,
    KEY_INCOME_TILT,
    KEY_INCOME_TILT_BETA,
    KEY_INCOME_TILT_CLIP,
    KEY_INTEGERIZER_CONSERVE_PENALTY,
    KEY_INTEGERIZER_CONTROLLED_METHOD,
    KEY_INTEGERIZER_DRAW,
    KEY_INTEGERIZER_PARENT_TOTAL_FACTOR,
    KEY_INTEGERIZER_PENALTY_CAP,
    KEY_INTEGERIZER_PENALTY_FLOOR,
    KEY_INTEGERIZER_ROUNDING,
    KEY_ENFORCE_HOUSEHOLD_MARGINS,
    KEY_INTEGERIZER_SEARCH_MAX_SWEEPS,
    KEY_INTEGERIZER_SEARCH_SHORTLIST,
    KEY_INTEGERIZER_TIMEOUT_S,
    KEY_FAST_PATHS,
    KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY,
    KEY_KEEP_FRACTIONAL_SAMPLE_WEIGHTS,
    KEY_KREIS_CONTROLS,
    KEY_KREISE,
    KEY_LEISURE_PARTICIPATION_CONTROL,
    KEY_LOGGING,
    KEY_MAX_CELLS,
    KEY_MID,
    KEY_OWNERSHIP_GRID,
    KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    KEY_PASSIVE_PAIR_MAX_GAP_MINUTES,
    KEY_PLACEMENT_INCOME,
    KEY_INCOME_BALANCE,
    KEY_INCOME_SRV_BAND_STRENGTH,
    KEY_INCOME_FINE_BAND_STRENGTH,
    KEY_INCOME_NODE_LIMIT,
    KEY_INCOME_LP_ITERATIONS,
    KEY_POPSIM_VERSION,
    KEY_POPSIMPREP,
    KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
    KEY_SEED_DAY_FILTER,
    KEY_SETTINGS,
    KEY_ASSEMBLE_BATCHES_ONLY,
    DEFAULT_ASSEMBLE_BATCHES_ONLY,
    KEY_SOLVER_FALLBACK_ERROR_RATE,
    KEY_SOURCE,
    configure_mid_leg_repairs,
    mid_leg_repair_options,
    KEY_STATUS_KREIS_CONTROL,
    KEY_STATUS_KREIS_SHRINKAGE_N,
    KEY_STRATIFY,
    KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE,
    KEY_TRIPS_KREIS_CONTROL,
    KEY_UV,
    KEY_WEEKEND_PLAN_MATCH,
    KEY_WORK_BY_EMPLOYMENT_CONTROL,
    KEY_CONSISTENT_IMMOBILE_PARTICIPATION,
    KEY_OWN_WORK_BY_STATUS_CONTROL,
    KEY_WORK_TIME_CLASS_CONTROL,
    KEY_WORK_DIR,
    KEY_WORK_PARTICIPATION_CONTROL,
    KEY_WORKER_MEMORY_GB,
    KEY_WORKERS,
    KEY_WRITE_DATA_DICTIONARY,
    KEY_W_ZWECK_10_AS_LEISURE,
    _KREIS_CONTROL_DEFAULT,
    _KREIS_CONTROL_TOGGLE_KEY,
)
from . import balancing_convergence
from . import fast_path_rate
from . import solver_path_gate
from . import controls_builder
from .controls_builder import (  # noqa: F401  (re-exports)
    _grid_geography_controls,
    _kreis_controls_map,
    age_band_by_entry_name,
    age_universe_entries,
    build_aggregation_map,
    build_controls_df,
    build_source_columns,
    surroundings_source_columns,
    person_band_census_columns,
    person_total_by_kreis,
    person_total_by_kreis_age_range,
    person_total_by_kreis_min_age,
    universe_age_census_columns,
)
from . import source_resolution
from .source_resolution import (  # noqa: F401  (re-exports)
    _resolve_source,
    active_kreis_entries,
    own_work_weekday_split_on,
    own_work_apprentice_weekday_split_on,
)
from . import tilt_columns
from .tilt_columns import (  # noqa: F401  (re-exports)
    _TILT_ARS_COL,
    _TILT_HH_COL,
    _TILT_QUOTE_COL,
    _TILT_RENT_COL,
    extract_tilt_cells,
    tilt_extra_load_columns,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# synpp cache validation
# ---------------------------------------------------------------------------

# The MODULE OBJECTS hashed into the validation token: the first-party modules
# imported at MODULE level by this package whose source can change this stage's
# RESULT without changing this file. WHAT the token covers -- and what it
# deliberately leaves out -- is stated once, canonically, in ``validate()``'s
# docstring; consult that, not this comment. The DEFERRED (function-level)
# dependencies are covered by dotted NAME instead, in
# ``_DEFERRED_HELPER_MODULE_NAMES`` below.
#
# Local rules for THIS tuple:
#   * Listed EXPLICITLY -- never ``dir()``, never a glob, never a transitive
#     import walk -- so both dropping and adding a module is a visible diff.
#   * Iterated in the order written, so the digest is deterministic across
#     processes and platforms.
#   * Helper PACKAGES appear one level deep (``__init__`` plus each submodule on
#     disk) because ``inspect.getsource`` of a package yields only its
#     ``__init__``; deliberately not recursed deeper.
#   * Every module extracted from this package MUST be listed here.
_HELPER_MODULES = (
    school_age,
    # this package's submodules
    balancing_convergence,
    batch_cache,
    cell_attributes,
    config_keys,
    controls_builder,
    fast_path_rate,
    solver_path_gate,
    source_resolution,
    tilt_columns,
    # the overnight open day-end decision the trip_class seed reads (imported by this
    # stage and by mid.seed_loading)
    overnight_open_end,
    # the braunschweig.popsim.mid helper package: __init__ + its submodules
    mid,
    _mid_batch_folders,
    _mid_control_cells,
    _mid_csv_format,
    _mid_donor,
    _mid_donor_stratification,
    _mid_kreis_controls,
    _mid_leg_repairs,
    _mid_participation,
    _mid_seed_loading,
    # the braunschweig.popsim.sources donor-adapter package: __init__ + its
    # submodules (enumerated ONE level deep, not recursed further)
    sources,
    _sources_base,
    _sources_entd,
    _sources_entd_attributes,
    _sources_entd_diary_matching,
    _sources_entd_donor,
    _sources_entd_schema,
    _sources_entd_seed,
    _sources_entd_trips,
    _sources_entd_vocabulary,
    _sources_mid,
    # other first-party, non-stage helper modules imported at module level,
    # ordered by dotted module path
    _data_mid_income_by_size,
    _data_mid_income_by_status,
    assembly,
    batch,
    _income,
    _kic,
    _ist,
    _plausibility,
    _passenger_availability,
    household_counts,
    household_swap,
    prepared_cells,
    _seed_contract,
    _icg,
    tool_version,
    # the one synpp stage imported at MODULE level and used here as a plain
    # function library whose dependency this stage does NOT declare, so its own
    # stage hash never reaches this stage (see the import comment above).
    _census_household_size,
)


# The DOTTED NAMES hashed into the validation token, imported LAZILY by
# ``validate()``: the first-party modules this package imports INSIDE a function
# body (``configure`` and ``execute``'s steps). Again, WHAT the token covers is
# stated canonically in ``validate()``'s docstring; this comment records only what
# belongs to THIS tuple.
#
# Covered by NAME rather than by a module object on purpose: each entry's only
# import site in this package is a function body -- deferred to keep its cost off
# the module-import path and, for the ``braunschweig.popsim`` siblings, to stay
# clear of import-time cycles -- so adding a module-level import here purely to
# obtain a module object would undo that deferral for no gain in coverage.
# ``validate()`` runs at RUN time, long after every module is importable, so the
# lazy ``importlib.import_module`` inside it carries no import-time cost at all
# either way. A dotted-name entry is fully equivalent to a module
# object for hashing purposes, including one-level-deep PACKAGE enumeration: each
# submodule simply gets its own literal entry.
# The import SITE is therefore the only thing that decides which of the two tuples
# a module belongs in.
#
# Written out EXPLICITLY (hand-maintained literal strings -- never a glob, never
# ``dir()``, never an import-graph walk) and ordered by dotted module path, so the
# digest is deterministic and every coverage change is a visible diff. Each DIRECT
# entry was verified against an actual function-level import site in this package:
#
#   braunschweig.data.mid.tenure_by_income      _apply_housing_tenure_parity
#   braunschweig.parallelism                    NOT a direct import of this package --
#                                               reached only transitively via
#                                               braunschweig.popsim.batch (which IS a
#                                               direct import, covered in
#                                               _HELPER_MODULES). Strictly, the
#                                               one-level rule below would therefore
#                                               leave THIS file's own source uncovered
#                                               (an edit to parallelism.py's
#                                               SINGLE_THREAD_BLAS_ENV, unlike an edit to
#                                               batch.py itself, would hash nothing new).
#                                               Listed here anyway as a deliberate,
#                                               conservative exception -- NOT a
#                                               contradiction of "transitive imports are
#                                               not covered" below, which describes the
#                                               default for an UNLISTED transitive
#                                               dependency; this one is listed precisely
#                                               because batch's subprocess behaviour
#                                               depends on it.
#   braunschweig.popsim.control_spec            _load_tier3_kreis_controls,
#                                               _derive_kreis_attribute_control_targets,
#                                               the placement_income block,
#                                               controls_builder (4 sites)
#   braunschweig.popsim.employment_grid         _resolve_cell_load_columns,
#                                               _inject_employment_grid_columns
#   braunschweig.popsim.folders                 _inject_employment_grid_columns
#   braunschweig.popsim.kreis_attribute_control _derive_kreis_attribute_control_targets,
#                                               _inject_ownership_grid_columns,
#                                               source_resolution.active_kreis_entries
#   braunschweig.popsim.ownership_grid          _resolve_cell_load_columns,
#                                               _inject_ownership_grid_columns
#   braunschweig.popsim.placement_income        _resolve_placement_income_flag,
#                                               the placement_income block
#   braunschweig.popsim.student_level           _read_student_employment_config,
#                                               StudentEmploymentSettings
#   braunschweig.popsim.zensus_employment_age   _inject_employment_grid_columns
#   braunschweig.synthesis.population.enriched.housing_tenure
#                                               _apply_housing_tenure_parity
#
# ``_apply_housing_tenure`` is imported from ``enriched.housing_tenure`` itself rather than
# through the enriched stage package: that package's ``__init__`` imports every enrichment
# submodule, so importing the facade would put the whole enriched stage into this token
# although this stage runs one function of it (ADR-0136).
#
# After the direct entries the tuple lists the rest of this stage's import closure: the
# modules its helpers import, whose code this stage runs without importing it itself.
# tests/test_audit_synpp_helper_hash.py keeps that group complete; ``validate()`` states the
# boundary.
#
# The third-party function-level imports (``pyarrow.parquet``) are out of scope:
# this token covers first-party source only; third-party versions are pinned by
# the environment.
_DEFERRED_HELPER_MODULE_NAMES = (
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.data.mid.tenure_by_income",
    # The work-time class rules the work_time_class seed reads (imported by mid.participation;
    # issue #709, ADR-0219).
    "braunschweig.calibration.business_trips",
    "braunschweig.popsim.diary_facts",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.parallelism",
    # Resolves this stage's worker count against the detected machine (memory-bound
    # ceiling). Imported inside _read_batching_and_scope_config; listed here because the
    # boundary is decided by import site, not by whether the module can change results.
    "braunschweig.resources",
    # attributes / trips / escort_pairing: the second-level transitive entries -- see the
    # validate() docstring's boundary statement for why they are explicit exceptions to the
    # one-level rule (the first two were added after the 2026-08-19 hazard).
    "braunschweig.popsim.attributes",
    # Imported inside _add_aggregated_control_columns (building-type targets per household, #647)
    # and _add_surroundings_targets (#927); it reads the building columns of the home placement.
    "braunschweig.popsim.building_type_targets",
    "braunschweig.synthesis.locations.cell_building_signals",
    # Imported inside _add_own_building_type (own building for the home placement, #927).
    "braunschweig.popsim.own_building_type",
    # Imported inside configure and _limit_owner_targets_to_dwellings (owner limit, #657).
    "braunschweig.popsim.tenure_targets",
    # Reached through seed_contract (the contract check before PopulationSim, #647).
    "braunschweig.popsim.control_groups",
    "braunschweig.popsim.control_spec",
    "braunschweig.popsim.employment_grid",
    # The KREIS input-consistency steps of Part A (#658) that mid.batch_folders runs for this stage:
    # the employment-level rescaling and the measurement the guard judges.
    "braunschweig.popsim.employment_level",
    "braunschweig.popsim.input_consistency",
    # escort_pairing: the THIRD second-level exception (reached via mid.participation, whose
    # education_flag seed drops the code-13 legs the pairing does NOT resolve to education).
    # Same evidence standard as the two above: it carries BEHAVIOUR this stage's seed depends
    # on -- a changed pairing rule changes which persons are seeded "edu" while neither this
    # file nor mid.participation's own source need change at all, so a warm cache would serve
    # a seed built under the old rule (issue #372, ADR-0112).
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.folders",
    # Reached through mid.control_cells (the household-less move of build_control_totals, #659).
    "braunschweig.popsim.household_less_cells",
    "braunschweig.popsim.kreis_attribute_control",
    # Imported inside _add_minor_child_targets (minor-child household targets, #659).
    "braunschweig.popsim.minor_child_targets",
    "braunschweig.popsim.ownership_grid",
    "braunschweig.popsim.placement_income",
    # Imported inside _resolve_cell_load_columns and _keep_private_households (#938).
    "braunschweig.popsim.private_households",
    "braunschweig.popsim.income_balance",
    "braunschweig.popsim.income_selection",
    # The student level table of A2 (ADR-0211): reader, schema and grid-group mapping.
    "braunschweig.popsim.student_level",
    # The student KREIS targets of A3 (ADR-0211), imported inside
    # _derive_kreis_attribute_control_targets and configure.
    "braunschweig.popsim.student_targets",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.zensus_employment_age",
    "braunschweig.synthesis.population.enriched.housing_tenure",
    # The rest of this stage's import closure: modules its helpers import, whose code
    # this stage runs without importing it itself (ADR-0136).
    "braunschweig.constants",
    # Reached through student_level (the omega header of the student level table, A2).
    "braunschweig.data.csv_header",
    # A declared stage that this stage's helpers run as a library: the DAG edge covers its
    # output, not this code (ADR-0194).
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.data.census.household_income",
    "braunschweig.data.mid.raumtyp_tilt",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.data.mid.status_by_kreis",
    "braunschweig.popsim.cells",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.controls",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.diary_plan_match",
    "braunschweig.popsim.expand",
    "braunschweig.popsim.member_completion",
    "braunschweig.popsim.merge",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.stratum",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.weekend_plan_match",
    # Imported inside _configure_household_universe_keys and execute() for the key of the 1 km
    # cell file (minor-child targets, #659).
    "braunschweig.population.config",
    "braunschweig.population.methods",
    "braunschweig.population.schema",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.synthesis.population.enriched.economic_status",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)


#: Stage modules this package's imports reach although it never runs their code, each with the
#: reason. The import-closure gate stops at them (tests/test_audit_synpp_helper_hash.py,
#: ADR-0136). The donor-source adapters of braunschweig.popsim.sources import the trips stage
#: for PopsimSource.build_trips, and only the trips stage calls build_trips (pinned by
#: test_only_the_trips_stage_builds_trips_through_a_donor_source): this stage uses the adapters
#: to build seeds and load donors, never to build trips.
_TOKEN_CLOSURE_BOUNDARIES = {
    "braunschweig.popsim.trips_stage": (
        "reached only through the donor-source adapters' build_trips, which only the trips "
        "stage calls; this stage builds seeds and loads donors with them, never trips"
    ),
}


#: Committed tables (relative to ``data_path``) that ``execute()`` reads besides the Kreis target
#: CSVs, which ``_committed_data_file_digests`` takes from ``kreis_attribute_control.REGISTRY``.
#: Hashed whatever the feature flags say: a committed file always exists, and a flag that is off
#: today can be on in the next run. Each entry names the reader, so a reader that stops using
#: its file leaves a visible, removable line here:
#:
#: * ``ownership_grid.load_ownership_conditionals`` (ownership_grid_1km),
#: * ``income_by_size`` / ``income_by_status`` loaders (income Kreis control redraw),
#: * ``tenure_by_income`` loaders (``_apply_housing_tenure`` fallback, a donor without a tenure
#:   column),
#: * ``zensus_employment_age.load_age_shares`` (employment grid, age-shape source
#:   ``zensus2022_2000S_2001``; the production source reads a local-only file, see ``validate``),
#: * ``own_building_type.load_profile`` (own building for the home placement, #927),
#: * ``student_level.read_student_level_table`` (students counted as employed, A2, ADR-0211),
#: * ``student_targets.read_student_shares`` (the SrV shares of the student KREIS entries, A3,
#:   ADR-0211, and the SrV shares by role of ADR-0228; the level table is the student entries'
#:   ``target_csv_relpath``; the role mix table is a config value, hashed in ``validate``).
_COMMITTED_DATA_FILES = (
    "braunschweig/mid/mid2023_cars_by_rs7_haustyp.csv",
    "braunschweig/mid/mid2023_bikes_by_rs7_haustyp.csv",
    "braunschweig/mid/mid2023_income_by_size_bundesland.csv",
    "braunschweig/mid/mid2023_income_by_size_raumtyp.csv",
    "braunschweig/mid/mid2023_income_by_status_bundesland.csv",
    "braunschweig/mid/mid2023_income_by_status_raumtyp.csv",
    "braunschweig/mid/mid2023_income_by_tenure_bundesland.csv",
    "braunschweig/mid/mid2023_income_by_tenure_raumtyp.csv",
    "braunschweig/calibration/zensus2022_household_profile_by_building_type.csv",
    "braunschweig/popsim/zensus2022_employment_by_age_ref.csv",
    "braunschweig/popsim/student_level_table.csv",
    "braunschweig/srv/srv2023_student_parameters.csv",
    "braunschweig/srv/srv2023_student_parameters_by_area.csv",
    "braunschweig/srv/srv2023_education_leg_by_student_status.csv",
    "braunschweig/srv/srv2023_education_leg_by_role.csv",
)


def _committed_data_file_digests(data_path, configured_relpaths=None, *, own_work_by_status: bool) -> dict:
    """``{path relative to data_path: LF-normalised sha256}`` of every committed data file.

    The files are the Kreis target CSVs from ``kreis_attribute_control.REGISTRY``
    (except the own-workplace target when inactive) plus ``_COMMITTED_DATA_FILES`` plus
    ``configured_relpaths``, ``{config key: path relative to data_path}`` of the inputs whose path is
    a config value (the role mix table, ADR-0228). A missing file raises ``RuntimeError``: ``execute()``
    cannot run without it, and a token that skipped it would hide the missing input. The message of a
    configured input names its config key, the setting to correct.
    """
    from braunschweig.popsim import kreis_attribute_control  # deferred like the other helpers
    relpaths = {control.target_csv_relpath: None for control in kreis_attribute_control.REGISTRY
                if own_work_by_status or control.name != "own_work_by_status"}
    relpaths.update({relpath: None for relpath in _COMMITTED_DATA_FILES})
    relpaths.update({str(relpath): key for key, relpath in (configured_relpaths or {}).items()})
    digests = {}
    for relpath, key in relpaths.items():
        path = Path(data_path) / relpath
        if not path.is_file():
            if key is not None:
                raise RuntimeError(
                    f"[braunschweig.popsim.stage] input {relpath!r} of config key {key!r} not found at "
                    f"{path} (relative to config key 'data_path'); point {key} at an existing table.")
            raise RuntimeError(
                f"[braunschweig.popsim.stage] committed data file {relpath!r} not found at {path} "
                "(config key 'data_path'); restore it from the repository.")
        digests[relpath] = synpp_tokens.text_file_sha256(path)
    return digests


def validate(context):
    """synpp validation token: structured token over every helper module's source.

    THIS DOCSTRING IS THE SINGLE CANONICAL STATEMENT of what the token covers and
    what it does not. The comments at ``_HELPER_MODULES`` and
    ``_DEFERRED_HELPER_MODULE_NAMES`` describe only what their own tuple holds and
    point here for the boundary; keep it that way (CLAUDE.md: one fact, one place).

    synpp stores the value returned here alongside the cached stage output and
    devalidates that cache when the value changes, so a helper-only source
    change recomputes the stage exactly like an edit to this file. The hook is
    needed because synpp's ``get_stage_hash`` hashes ONLY the stage module's own
    source (``inspect.getsource`` of this file): without it, an edit to one of
    this package's submodules or to a ``braunschweig.popsim.mid`` module -- i.e.
    to the code that actually builds the seed, controls and batches -- would
    leave the token unchanged and the stale cached output would be reused
    silently.

    THE COVERED BOUNDARY is this stage's whole first-party import closure
    (ADR-0136): every first-party module this package imports, at module level or
    inside a function body, and every module those import in turn. The walk ends at a
    declared synpp dependency, at a module whose ``_SYNPP_TOKEN_EXEMPTION`` states that
    it never shapes a stage result, and at the stage named in
    ``_TOKEN_CLOSURE_BOUNDARIES``, which this stage reaches but never runs. A package
    entry hashes its ``__init__`` only (``inspect.getsource`` of a package yields
    nothing else), so every submodule the walk reaches is an entry of its own. The
    2026-08-19 verification smoke showed why the one-level boundary this token had
    before was not enough: the under-16 licence floor (``attributes``) and the W_ZWECK
    purpose fix (``trips``), each one import further out, changed the population while
    leaving the token untouched, so a warm cache would have silently reused the pre-fix
    output (docs/runs/smoke-control-fit-03101-v2-2026-08-19.yml).
    tests/test_audit_synpp_helper_hash.py fails when the closure reaches a module
    neither tuple lists. Which of the two tuples a module lands in is decided ONLY by
    its import site: module-level imports of this package are hashed as module
    objects, function-level imports and everything reached only through the helpers by
    dotted name.

    COVERED via ``_HELPER_MODULES`` (module objects, hashed first): this package's
    own six submodules; all nine ``braunschweig.popsim.mid`` modules (the seed /
    donor / control / batch-folder logic ``execute()`` orchestrates); the
    ``braunschweig.popsim.sources`` package one level deep (registry ``__init__``
    plus the ``base`` / ``entd`` / ``mid`` donor adapters, which carry the seed
    build, donor loading and attribute mapping of the active source); the remaining
    non-stage first-party modules imported at module level (the two
    ``braunschweig.data.mid`` income tables, ``braunschweig.popsim.assembly`` /
    ``batch`` / ``income`` / ``income_kreis_control`` / ``income_spatial_tilt`` /
    ``plausibility`` / ``prepared_cells``); and
    ``braunschweig.data.census.household_size``, which is itself a synpp stage but
    is used here as a plain function library (``kreis_household_stats``).

    COVERED via ``_DEFERRED_HELPER_MODULE_NAMES`` (dotted names, imported LAZILY
    here and hashed second): first the first-party modules this package imports inside
    a function body -- ``braunschweig.popsim.control_spec`` (the control catalog
    itself), ``kreis_attribute_control``, ``ownership_grid``, ``placement_income``,
    ``employment_grid``, ``zensus_employment_age``, ``folders``,
    ``braunschweig.parallelism``, ``braunschweig.resources`` (the machine-derived
    worker-count ceiling), ``braunschweig.data.mid.tenure_by_income`` and
    ``braunschweig.synthesis.population.enriched.housing_tenure`` (whose
    ``_apply_housing_tenure`` this stage calls), together with ``attributes``,
    ``trips`` and ``escort_pairing``, the three second-level modules listed here since
    the 2026-08-19 smoke and issue #372 -- and then the rest of the import closure.
    They are reached by name because none of them has a module-level import site in
    this package (deferred on purpose: import cost, and cycle avoidance among the
    ``braunschweig.popsim`` siblings), and this function runs at RUN time, long after
    every module is importable. A module that fails to import here raises
    ``RuntimeError`` naming it: a broken dependency must be loud, never silently
    dropped from the token (which would leave the cache stale precisely when the code
    is broken).

    WHEN A SYNPP STAGE LEGITIMATELY BELONGS IN THIS TOKEN: when -- and only when --
    BOTH of these hold:

      (a) this stage runs its code as a LIBRARY, itself (``kreis_household_stats``) or
          through one of its helpers, not via ``context.stage(...)``, and
      (b) it is NOT among the stage dependencies ``configure()`` declares, so synpp
          never propagates its own stage hash into this stage's cache key.

    Neither mechanism therefore reaches those modules, and without their entries an
    edit confined to one of them leaves this stage's cached output silently stale.
    Four modules qualify today: ``braunschweig.data.census.household_size``, imported
    here, and three reached through helpers -- ``braunschweig.data.census.household_income``
    (the income-class map of the enriched economic-status helper the ENTD adapters use),
    ``synthesis.population.matched`` (``match_donors``) and the HTS cleaner it
    imports, ``data.hts.entd.cleaned``.

    DELIBERATELY NOT COVERED:

    * Declared stage dependencies (``context.stage(...)`` in ``configure``) whose
      module this stage's import closure does not reach: their OUTPUT reaches it
      through the declared edge, their code does not run here. A declared stage
      that IS reached is code this stage runs and is hashed like any helper
      (``braunschweig.data.bbsr.regiostar``): under content-addressed validity an
      unchanged parent output spares this stage, so the declared edge alone would
      keep a cache built with old library code (ADR-0194).
    * THIRD-PARTY imports, whether module-level or deferred (e.g. the
      function-level ``pyarrow.parquet``). This token covers first-party source
      text; third-party versions are pinned by the environment, not hashed here.
    * Modules whose ``_SYNPP_TOKEN_EXEMPTION`` states that they never shape a stage
      result (progress output, terminal colours, process monitoring), and the trips
      stage named in ``_TOKEN_CLOSURE_BOUNDARIES``: the donor adapters import it for
      ``build_trips``, which only the trips stage calls, so this stage never runs it.

    Both tuples are iterated in the order written -- not a set, not ``dir()``
    output -- and ``_HELPER_MODULES`` always before
    ``_DEFERRED_HELPER_MODULE_NAMES``, so the digest is reproducible across
    processes and platforms.

    TWO NON-SOURCE INPUTS are part of the token: the PopulationSim fork commit that
    ``<popsimprep_dir>/uv.lock`` pins (``tool_version.expected_populationsim_commit``) and a
    content hash of that whole lock file (``tool_version.lock_content_hash``: the rest of the
    solver stack, e.g. ortools, is locked there too).
    ``execute()`` refuses an environment that does not match it, but synpp serves the
    cached output without running ``execute()`` while the token is unchanged, so a
    re-lock to another fork commit under the same version string would otherwise reuse
    the output of the old solver. ``KEY_POPSIMPREP`` is declared in ``configure()``.

    COMMITTED DATA FILES are part of the token under ``"files"``: ``{path relative to
    data_path: sha256}`` for the Kreis target CSV of every ``kreis_attribute_control.REGISTRY``
    entry plus the committed tables of ``_COMMITTED_DATA_FILES`` (MiD ownership, income and
    tenure tables, the Zensus 2000S-2001 employment-age reference). They are read in
    ``execute()`` and invisible to the stage hash and to the source digests, so without them a
    corrected table would leave a warm cache serving the old PopulationSim output
    (docs/codebase/notes/synpp-helper-hash-audit.md, "Data files are invisible"). The own-workplace
    table is required only for MiD with its control on. The other registry tables are hashed
    whatever the feature flags say, line endings normalised (a Windows and a Linux
    checkout of one commit give one token). ``data_path`` is declared in ``configure()``.

    THE ROLE MIX TABLE of the student education role split (``KEY_STUDENT_EDUCATION_ROLE_MIX_PATH``,
    ADR-0228) is part of ``"files"`` under its configured path relative to ``data_path``, hashed
    like the committed tables whatever the switches say: its path is a config value (the stage hash
    sees a new path), its content only this digest.

    THE POPULATIONSIM SETTINGS FILE (``KEY_SETTINGS``: tolerances, iterations, weight bounds) is
    part of the token under ``"settings_file"`` (its line-ending-normalised content digest). The
    tracked files are in ``environments/populationsim/configs`` and a relative path is resolved
    against the repository root (``tool_version.resolve_config_file``); the path is a config value
    and changes the stage hash by itself, so the digest covers an edit under the same path.

    THE CONTROLS FILE (``KEY_CONTROLS``) is part of the token under ``"controls_file"`` (same
    digest) when ``controls_source`` is ``"csv"``, the only case in which the stage reads it. With
    ``"catalog"`` there is no entry and no path is needed.

    THE LOGGING FILE (``KEY_LOGGING``) enters no token: it only shapes the log output of the
    PopulationSim batches, never a result. ``validate`` still refuses a missing one, and a missing
    ``uv`` (``KEY_UV``, looked up on the PATH like a command), before the first stage runs.

    DELIBERATE GAP, local-only inputs (not tracked by git, so no digest can be reproduced from a
    commit): the raw MiD tables under ``KEY_MID``, the Tier-3 ``kreis_controls`` parquet files
    (including ``kreis_erwerbsstatus.parquet``), ``braunschweig/5000H-2001_de_flat.csv`` (the
    Zensus household file of the income Kreis control) and
    ``braunschweig/popsim/zensus2022_employed_by_age_kreis.csv`` (the production employment age
    shape). A change to one of them reaches a warm cache only through a changed path or a
    manual cache clear.

    Raises:
        RuntimeError: if a module named in ``_DEFERRED_HELPER_MODULE_NAMES``
            cannot be imported or has no retrievable source (the original error
            is chained), if the project directory or its lock file does not yield
            a locked commit, if a committed data file, the settings file, the logging file or (under
            ``csv``) the controls file is missing or unnamed, or if ``uv`` is not found
            (no silent fallback: a token without it would let a stale cache through).

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it), plus
    ``"populationsim_commit"``, ``"populationsim_lock_hash"``, ``"files"``, ``"settings_file"``
    and, under ``controls_source: csv``, ``"controls_file"``.
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    project_dir = tool_version.resolve_project_dir(
        context.config(KEY_POPSIMPREP), key=KEY_POPSIMPREP)
    token["populationsim_commit"] = tool_version.expected_populationsim_commit(project_dir)
    token["populationsim_lock_hash"] = tool_version.lock_content_hash(project_dir)
    configured_files = {
        KEY_STUDENT_EDUCATION_ROLE_MIX_PATH: context.config(KEY_STUDENT_EDUCATION_ROLE_MIX_PATH)}
    if context.config(KEY_SCHOOL_AGE):
        configured_files[KEY_SCHOOL_AGE] = school_age.RELATIVE_PATH
    if (context.config(KEY_SOURCE) == "mid" and context.config(KEY_PLACEMENT_INCOME)
            and context.config(KEY_INCOME_BALANCE)):
        from braunschweig.popsim import income_balance
        configured_files[KEY_INCOME_BALANCE] = income_balance.SRV_TABLE
    own_work = (context.config(KEY_SOURCE) == "mid"
                and str(context.config(KEY_OWN_WORK_BY_STATUS_CONTROL)).strip().lower() == "on")
    if own_work and own_work_weekday_split_on(context):
        configured_files[KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT] = OWN_WORK_WEEKDAY_FACTORS_RELPATH
        if own_work_apprentice_weekday_split_on(context):
            configured_files[KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES] = OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH
    token["files"] = _committed_data_file_digests(
        context.config("data_path"), configured_files, own_work_by_status=own_work)
    # The settings and controls files are read by execute(); their paths are config values, so only
    # their CONTENT needs a digest. The logging file and uv are checked here only so that a missing
    # one fails before the first stage, not when this stage starts.
    settings_path, controls_path, _logging_path = _resolve_input_files(context)
    _require_uv(context.config(KEY_UV))
    token["settings_file"] = synpp_tokens.text_file_sha256(settings_path)
    if controls_path is not None:
        token["controls_file"] = synpp_tokens.text_file_sha256(controls_path)
    return token


def _resolve_input_files(context):
    """Return ``(settings_path, controls_path, logging_path)`` as absolute paths of existing files.

    ``controls_path`` is ``None`` unless ``controls_source`` is ``"csv"``: the catalog renders the
    controls and never reads the file. A relative path is resolved against the repository root.

    Raises: ``RuntimeError`` naming the config key (``tool_version.resolve_config_file``).
    """
    settings_path = tool_version.resolve_config_file(context.config(KEY_SETTINGS), key=KEY_SETTINGS)
    logging_path = tool_version.resolve_config_file(context.config(KEY_LOGGING), key=KEY_LOGGING)
    controls_path = None
    if context.config(KEY_CONTROLS_SOURCE) == "csv":
        controls_path = tool_version.resolve_config_file(context.config(KEY_CONTROLS), key=KEY_CONTROLS)
    return settings_path, controls_path, logging_path


def _require_uv(configured) -> str:
    """Return the executable ``shutil.which`` finds for ``KEY_UV`` (a command name or a path).

    Raises: ``RuntimeError`` naming ``KEY_UV``, the value and README "Requirements".
    """
    found = shutil.which(str(configured)) if configured else None
    if found is None:
        raise RuntimeError(
            f"config key {KEY_UV!r} = {configured!r} is not an executable file and not a command "
            "on the PATH: install uv and put it on the PATH, or name its path (README, \"Requirements\")")
    return found


def configure(context):
    """Declare the popsim config keys.

    When the donor source is "entd" (popsim_open workflow), an additional
    dependency on ``data.hts.entd.filtered`` is registered so synpp wires the
    filtered ENTD frames into the DAG.  For source="mid" (default) the stage
    depends only on the local config paths and no HTS stage is needed.

    The INKAR per-Kreis income scale (``braunschweig.data.inkar.household_income``)
    is registered as a dependency for BOTH sources so that ``household_income_eur``
    is scaled by the per-Kreis factor and ``high_income`` is set to the unified
    numeric threshold (>= 5000 EUR) for all popsim producers.
    """
    context.config(KEY_CELLS)
    context.config(KEY_MID)
    # None: the controls file is read only under controls_source "csv" (declared below).
    context.config(KEY_CONTROLS, None)
    context.config(KEY_SETTINGS)
    context.config(KEY_LOGGING)
    context.config(KEY_POPSIMPREP)
    # validate() hashes the committed data files under data_path (no-op when already declared below).
    context.config("data_path")
    context.config(KEY_UV)
    context.config(KEY_POPSIM_VERSION)  # required PopulationSim version (G7, issue #645)
    context.config(KEY_MAX_CELLS, 3000)
    context.config(KEY_WORKERS, 3)
    # Assumed peak memory of ONE PopulationSim batch worker (25-30 GB per worker,
    # attributed to the 2026-07-10 OOM post-mortem, of which no committed record
    # exists; see braunschweig.resources.DEFAULT_POPSIM_WORKER_MEMORY_GB). Bounds
    # num_workers against the machine's RAM at the point of use
    # (_read_batching_and_scope_config), never against the core count. Declared volatile: an operational bound with no influence on
    # any result, so changing it never invalidates the (expensive) popsim stage
    # cache. KEY_WORKERS above keeps its own declaration and default unchanged.
    from braunschweig import resources
    context.config(KEY_WORKER_MEMORY_GB, resources.DEFAULT_POPSIM_WORKER_MEMORY_GB,
                   volatile = True)
    context.config(KEY_WORK_DIR)
    context.config(KEY_BATCH_TIMEOUT, batch.DEFAULT_POPSIM_TIMEOUT_S)
    # Cleanup of the dead per-batch pipeline.h5 checkpoint store (issue #153).
    context.config(KEY_CLEANUP_H5, True)
    context.config(KEY_KREISE)
    context.config(KEY_SOURCE, "mid")
    # Seeded attribute imputation in build_persons; declaring the key also makes
    # synpp invalidate the stage cache when the pipeline random_seed changes.
    context.config("random_seed")
    # RegioStaR donor stratification: default OFF.
    # The FULL donor pool is the core of the popsim_mid design: PopulationSim selects
    # suitable donor households by their mobility-relevant characteristics from the
    # ENTIRE national pool; restricting donors to the cell's RegioStaR class breaks
    # that (e.g. Salzgitter's mobility character is rural-like despite its statistical
    # urban class). Set True to opt back into the Phase 4B stratified path.
    context.config(KEY_STRATIFY, False)
    # Diagnostic PopulationSim step on/off (meaning and identity proof: KEY_WRITE_DATA_DICTIONARY
    # in config_keys). Volatile: it changes no synthetic household or person.
    context.config(KEY_WRITE_DATA_DICTIONARY, True, volatile = True)
    # Tracked PopulationSim integerizer options (meaning: KEY_KEEP_FRACTIONAL_SAMPLE_WEIGHTS,
    # KEY_INTEGERIZER_DRAW, KEY_INTEGERIZER_TIMEOUT_S in config_keys). The code defaults are
    # upstream PopulationSim's behaviour; none is volatile (each can change the population).
    context.config(KEY_KEEP_FRACTIONAL_SAMPLE_WEIGHTS, False)
    context.config(KEY_INTEGERIZER_DRAW, "off")
    context.config(KEY_INTEGERIZER_TIMEOUT_S, 60)
    # Controlled-rounding options (meaning: KEY_INTEGERIZER_ROUNDING and its neighbours in
    # config_keys); the code default "round" is upstream behaviour, none is volatile.
    context.config(KEY_INTEGERIZER_ROUNDING, "round")
    context.config(KEY_ENFORCE_HOUSEHOLD_MARGINS, False)
    context.config(KEY_INTEGERIZER_PENALTY_FLOOR, 100.0)
    context.config(KEY_INTEGERIZER_PENALTY_CAP, 100000.0)
    context.config(KEY_INTEGERIZER_PARENT_TOTAL_FACTOR, 10.0)
    context.config(KEY_INTEGERIZER_CONSERVE_PENALTY, 100000.0)
    # The method of the controlled rounding and its search options (the fork's defaults, whose
    # source is named at the controlled-rounding options in config_keys).
    context.config(KEY_INTEGERIZER_CONTROLLED_METHOD, "search")
    context.config(KEY_INTEGERIZER_SEARCH_MAX_SWEEPS, 200)
    context.config(KEY_INTEGERIZER_SEARCH_SHORTLIST, 24)
    # Run-time and memory options of fork 0.10.0+bs.2 (meaning: KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY
    # and KEY_FAST_PATHS in config_keys); off in code, none is volatile.
    context.config(KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY, False)
    context.config(KEY_FAST_PATHS, False)
    # Solver-path gate threshold (meaning: KEY_SOLVER_FALLBACK_ERROR_RATE in config_keys).
    context.config(KEY_SOLVER_FALLBACK_ERROR_RATE, None, volatile = True)
    # Smoke mode (ADR-0211; meaning: KEY_ASSEMBLE_BATCHES_ONLY in config_keys). Volatile: a declared
    # default-false key must not devalidate the cached stage of every run.
    context.config(KEY_ASSEMBLE_BATCHES_ONLY, DEFAULT_ASSEMBLE_BATCHES_ONLY, volatile = True)
    # Member completion (D3). Default True; False -> legacy path (see execute()).
    context.config(KEY_COMPLETE_MEMBERS, True)
    # Sex codes 3 / 9 resolved once per donor person (issue #647). Default True.
    context.config(KEY_SEED_RESOLVE_BINARY_SEX, True)
    # Tenure 3 / 9 / 309 and building type 95 resolved once per donor household (#647).
    context.config(KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE, True)
    # Building-type targets rescaled from dwellings to households per cell (#647). Default True.
    context.config(KEY_BUILDING_TYPE_TARGETS_TO_HOUSEHOLDS, True)
    # What the building-type and tenure controls count (#927; meaning: config_keys). Checked against
    # the controls source and the seed source at the end of this function.
    building_type_control = context.config(KEY_BUILDING_TYPE_CONTROL, BUILDING_TYPE_CONTROL_DEFAULT)
    # Warn bound of the work_time_class seed's imputed-time censoring (meaning: config_keys). Volatile: it
    # only decides the level of a log line, so a changed bound does not devalidate the cached stage.
    context.config(KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE,
                   DEFAULT_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE, volatile = True)
    # Mode of the trip build's coded-time imputation (meaning: config_keys): the work_time_class seed marks the legs
    # the trip build imputes, so it reads the SAME key as trips_stage. It changes the seed: not volatile.
    time_imputation_mode = context.config(KEY_TIME_IMPUTATION_MODE, DEFAULT_TIME_IMPUTATION_MODE)
    # Day placement of the reported MiD times (meaning: config_keys, ADR-0220): the work_time_class seed's stays read
    # the clocks the trip build places and repairs, so it reads the SAME key as trips_stage. It changes the seed: not
    # volatile.
    mid_day_placement = context.config(KEY_MID_DAY_PLACEMENT, DEFAULT_MID_DAY_PLACEMENT)
    # The seed reads both keys, so it refuses their one inconsistent pair itself (the trip build's check), at DAG
    # build: whole_chain needs clock_order.
    from braunschweig.popsim.trips import require_consistent_modes
    require_consistent_modes(str(mid_day_placement), str(time_imputation_mode))
    # KREIS input consistency (#658, Part A; meaning: config_keys). Code defaults = legacy values.
    _configure_kreis_consistency_keys(context)
    # Household universes (#659, Part B; meaning: config_keys). Code defaults = legacy values.
    family_controls = _configure_household_universe_keys(context)
    # Owner-household targets limited to the dwellings of the cell (#657; meaning:
    # KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS in config_keys). Default False in code; the production
    # value depends on the cell file (ADR-0293). The threshold's default is single-sourced from the rule
    # module and must be > 0; a bad YAML value fails here, not after the seed build.
    from braunschweig.popsim import tenure_targets as _tenure_targets
    context.config(KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS, False)
    config_keys.require_positive(
        KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS,
        context.config(KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS,
                       _tenure_targets.DEFAULT_MIN_HOUSEHOLDS_OUTSIDE))
    # Contract check before PopulationSim: "error" | "warn" (#647). Default "error".
    _seed_contract.validate_mode(context.config(KEY_SEED_CONTRACT_MODE, "error"))
    context.config(KEY_MID_PASSENGER_AVAILABILITY, True)
    context.config(KEY_HOUSEHOLD_DRIVER_PREFERENCE, False)
    # Controls source (Task 5). Default "csv" = byte-identical to today's behaviour.
    controls_source = context.config(KEY_CONTROLS_SOURCE, DEFAULT_CONTROLS_SOURCE)
    # Control tiers (Task 7). Default "tier0" = byte-identical to pre-Task-7 baseline.
    context.config(KEY_CONTROL_TIERS, DEFAULT_CONTROL_TIERS)
    context.config(KEY_SCHOOL_AGE, False)
    # Tier-3 KREIS controls directory. Default "" = not configured (no Tier-3).
    context.config(KEY_KREIS_CONTROLS, "")
    # Employment grid control (Task 5). Default "off" = byte-identical to today.
    context.config(KEY_EMPLOYMENT_GRID, "off")
    # Its age shape (ADR-0137). Default: the Zensus 2022 Regionaltabelle's exact shape per Kreis
    # and sex; the previous 2000S-2001 source stays selectable and byte-identical.
    context.config(KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE, EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX)
    # Students counted as employed lower the young employed-grid targets (A2, ADR-0211). Default on;
    # its input data_path (the level table) is declared only when it is on. The student education
    # switch it reads for its warning is declared with the KREIS attribute controls below.
    _student_employment_on = context.config(
        KEY_STUDENT_EMPLOYMENT_CONCEPT, DEFAULT_STUDENT_EMPLOYMENT_CONCEPT)
    if not isinstance(_student_employment_on, bool):
        raise ValueError(f"{KEY_STUDENT_EMPLOYMENT_CONCEPT} must be true or false, "
                         f"got {_student_employment_on!r}")
    if _student_employment_on:
        context.config("data_path")
    # Ownership grid control (issue #240). Default "on" (project rule: new features
    # default on); "off" is byte-identical to the pre-#240 control set. Effective only
    # for source="mid" -- an ENTD run logs and skips it (see _read_control_config).
    context.config(KEY_OWNERSHIP_GRID, "on")
    # Fine teen age bands in the tier0 backbone (issue #320). Default "on": the ten-year
    # 10-19 band leaves the composition inside it unconstrained, which produced an 18-19
    # shortfall of -75% against DESTATIS on the 100% population. "off" restores the
    # pre-#320 nine-band control set byte-identically.
    context.config(KEY_FINE_TEEN_AGE_BANDS, "on")
    # PopulationSim per-control importance profile (control_spec.IMPORTANCE_PROFILES).
    # Default "uniform" = every control importance untouched (byte-identical). Set to
    # "optimized_2026_06_30" to apply the searched per-group weights (see control_spec).
    context.config(KEY_IMPORTANCE_PROFILE, "uniform")
    # When the employment grid control is ON, the per-cell employment targets are
    # built from a Zensus employment-by-age SHAPE (a reference CSV under data_path,
    # chosen by KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE: the default Regionaltabelle extract
    # is local-only, the previous 2000S-2001 extract is committed; see
    # braunschweig.popsim.zensus_employment_age) rescaled per
    # Kreis×sex×group to the census Erwerbstaetige Kreis level. No synpp stage
    # dependency is needed (the former GENESIS SvB stage dependency is gone). We only
    # ensure data_path is declared so the reference CSV can be located; this is a
    # no-op when data_path is already declared (KEY_INCOME_KC / housing_tenure).
    if str(context.config(KEY_EMPLOYMENT_GRID, "off")).strip().lower() == "on":
        context.config("data_path")
    # The ownership grid control reads the committed RS7 x haustyp conditionals AND the
    # blended target2026 ownership tables, both under data_path, in execute(); synpp's
    # execute-config contract only serves DECLARED keys, so declare it here (no-op when
    # data_path is already declared above / by KEY_INCOME_KC / housing_tenure).
    if str(context.config(KEY_OWNERSHIP_GRID, "on")).strip().lower() == "on":
        context.config("data_path")
    # KREIS attribute controls (issue #109 + S1c). Each defaults per _KREIS_CONTROL_DEFAULT
    # (project rule: new features default on) -- all four entries default "on"; has_ebike's
    # source column (H_ANZPED) was server-verified 2026-07-08, so it is wired on both seed
    # paths (see mid.load_mid_seed / mid.project_completed_seed). When any is on, the
    # committed per-Kreis target CSV under data_path is needed, so ensure data_path is
    # declared (no-op if already). economic_status also carries a configurable Dirichlet
    # shrinkage prior; the S1c targets are FINAL (prior_n = 0, no key).
    context.config(KEY_STATUS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["economic_status"])
    context.config(KEY_STATUS_KREIS_SHRINKAGE_N, 0.0)
    context.config(KEY_CARS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["number_of_cars"])
    context.config(KEY_BIKES_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["number_of_bicycles"])
    context.config(KEY_EBIKE_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["has_ebike"])
    # trip_class (first PERSON-level KREIS control, 2026-07-08). Default "on"; its
    # committed SrV target lives under data_path (declared below via the any()-gate).
    context.config(KEY_TRIPS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["trip_class"])
    # pt_ticket_group (issue #321): the three-group PT-subscription control. Default "on"
    # (project rule); its target is MiD P24.1 with SrV as a corridor check (ADR-0060).
    context.config(KEY_PT_TICKET_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["pt_ticket_group"])
    # never_pt group split (issue #329): four-group refinement of pt_ticket_group.
    context.config(KEY_PT_TICKET_NEVER_GROUP, _KREIS_CONTROL_DEFAULT["pt_ticket_group4"])
    # employment_status (second PERSON-level KREIS control, feature #172 task 4).
    # Default "on"; its committed MiD-P9 x SrV-V_ERW blended target lives under
    # data_path (declared below via the any()-gate). 14+ universe restriction (min_age)
    # is carried on the REGISTRY entry itself, not a separate config key.
    context.config(KEY_EMPLOYMENT_STATUS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["employment_status"])
    # work_participation (third PERSON-level KREIS control, feature #224 task 4). Default
    # per _KREIS_CONTROL_DEFAULT (work_by_employment replaces it); its committed SrV-2023 participation blended target lives under data_path
    # (declared below via the any()-gate). Seed derivation reads the MiD Wege table
    # (mid.load_mid_wege) at the two seed call sites, gated on this control being active.
    context.config(KEY_WORK_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["work_participation"])
    # leisure_participation / education_participation (fourth/fifth PERSON-level KREIS
    # controls, feature #224 task 5). Defaults per _KREIS_CONTROL_DEFAULT; their committed SrV-2023
    # participation blended targets live under data_path (declared below via the
    # any()-gate). Seed derivation reads the MiD Wege table (mid.load_mid_wege) at the
    # two seed call sites, gated on either control being active -- mirrors
    # work_participation exactly (parametrized by purpose, not duplicated).
    context.config(KEY_LEISURE_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["leisure_participation"])
    context.config(KEY_EDUCATION_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["education_participation"])
    # escort_participation (sixth PERSON-level KREIS control, issue #227). Default "on";
    # identical wiring to the other three participation controls (parametrized by
    # purpose "escort" = ACTIVE W_ZWECK 6 only, see mid.PARTICIPATION_W_ZWECK).
    context.config(KEY_ESCORT_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["escort_participation"])
    # work_by_employment / education_by_age (Plan B, issue #368, ADR-0109): REPLACE
    # work_participation / education_participation by default (see the flipped defaults
    # above). Their committed targets (SrV conditional rate x the employment_status /
    # census-age-band margin) live under data_path (declared below via the any()-gate).
    # source_resolution.active_kreis_entries raises at config-resolution time on a
    # contradictory combination (both a replacement and its legacy counterpart "on", or
    # work_by_employment "on" with employment_status "off").
    context.config(KEY_WORK_BY_EMPLOYMENT_CONTROL, _KREIS_CONTROL_DEFAULT["work_by_employment"])
    # work_time_class (issue #709, ADR-0219): the class of the day at the own workplace; its
    # committed target lives under data_path (declared below via the any()-gate).
    context.config(KEY_WORK_TIME_CLASS_CONTROL, _KREIS_CONTROL_DEFAULT["work_time_class"])
    context.config(KEY_OWN_WORK_BY_STATUS_CONTROL, _KREIS_CONTROL_DEFAULT["own_work_by_status"])
    # Kept immobile diaries: leisure/escort flags follow the zero trips (issue #848).
    context.config(KEY_CONSISTENT_IMMOBILE_PARTICIPATION, True)
    # ONE toggle for the three education-by-age entries (education_0_5 / education_6_17 /
    # education_18plus); they share a single seed column and universe mechanism, so they
    # are switched together (see _KREIS_CONTROL_TOGGLE_KEY in config_keys.py).
    context.config(KEY_EDUCATION_BY_AGE_CONTROL, _KREIS_CONTROL_DEFAULT["education_6_17"])
    # The student entries (A3 of the student design, ADR-0211; meaning, defaults and refusals at the
    # keys in config_keys). The two hard entries share one switch. Their inputs -- data_path (the
    # level table and the SrV shares) and the home areas (checked against the run's Kreise at the
    # start of execute()) -- are declared only while a student entry is on.
    _student_switches_on = [
        str(context.config(key, _KREIS_CONTROL_DEFAULT[name])).strip().lower() == "on"
        for key, name in ((KEY_STUDENT_EDUCATION_CONTROL, "student_education_18_29"),
                          (KEY_STUDENT_WORK_LEG_CONTROL, "student_work_leg"),
                          (KEY_STUDENT_SEASON_TICKET_CONTROL, "student_season_ticket"))]
    if any(_student_switches_on):
        context.config("data_path")
        context.config(KEY_STUDENT_HOME_AREA_KREISE, DEFAULT_STUDENT_HOME_AREA_KREISE)
    # The role split of the student education entries and its role mix table (ADR-0228; meaning at the
    # keys in config_keys). Declared whatever the switches say: active_kreis_entries reads the split
    # while the education entry is on, and validate() hashes the content of the configured role mix
    # table like every committed input (its path is a config value of this declaration).
    context.config(KEY_STUDENT_EDUCATION_ROLE_SPLIT, DEFAULT_STUDENT_EDUCATION_ROLE_SPLIT)
    context.config(KEY_STUDENT_EDUCATION_ROLE_MIX_PATH, DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH)
    # The weekday split of the own-workplace targets (#419 rule b); read only while the
    # own-workplace entry is on, its factor table hashed by validate() only then.
    context.config(KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT, DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT)
    context.config(KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES, DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES)
    # Default "H_ANZPED": the server-verified MiD household e-bike column (see
    # KEY_EBIKE_SEED_COLUMN above); configurable in case a future MiD delivery renames it.
    context.config(KEY_EBIKE_SEED_COLUMN, "H_ANZPED")
    _kreis_control_keys_and_defaults = (
        (KEY_STATUS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["economic_status"]),
        (KEY_CARS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["number_of_cars"]),
        (KEY_BIKES_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["number_of_bicycles"]),
        (KEY_EBIKE_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["has_ebike"]),
        (KEY_TRIPS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["trip_class"]),
        # pt_ticket_group / pt_ticket_group4 (issues #321 / #329): both consume a
        # committed target2026_* table under data_path, so both belong in this gate.
        # (The three-group key was missing here; with every toggle default "on" the
        # any() below was satisfied regardless, so adding it changes nothing except an
        # all-other-controls-off configuration, where data_path really is needed.)
        (KEY_PT_TICKET_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["pt_ticket_group"]),
        (KEY_PT_TICKET_NEVER_GROUP, _KREIS_CONTROL_DEFAULT["pt_ticket_group4"]),
        (KEY_EMPLOYMENT_STATUS_KREIS_CONTROL, _KREIS_CONTROL_DEFAULT["employment_status"]),
        (KEY_WORK_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["work_participation"]),
        (KEY_LEISURE_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["leisure_participation"]),
        (KEY_EDUCATION_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["education_participation"]),
        (KEY_ESCORT_PARTICIPATION_CONTROL, _KREIS_CONTROL_DEFAULT["escort_participation"]),
        # work_by_employment / education_by_age (issue #368): both consume a committed
        # target2026_* table under data_path, so both belong in this gate too.
        (KEY_WORK_BY_EMPLOYMENT_CONTROL, _KREIS_CONTROL_DEFAULT["work_by_employment"]),
        (KEY_EDUCATION_BY_AGE_CONTROL, _KREIS_CONTROL_DEFAULT["education_6_17"]),
        (KEY_WORK_TIME_CLASS_CONTROL, _KREIS_CONTROL_DEFAULT["work_time_class"]),
        (KEY_OWN_WORK_BY_STATUS_CONTROL, _KREIS_CONTROL_DEFAULT["own_work_by_status"]),
    )
    if any(
        str(context.config(k, default)).strip().lower() == "on"
        for k, default in _kreis_control_keys_and_defaults
    ):
        context.config("data_path")
    # Seed reporting-day filter. Default "default" = legacy (1,2,3) Mo-Fr. The value is
    # named from config_keys because braunschweig.popsim.completed_donor declares the SAME
    # key: the donor is built under this filter and the seed assembled from that donor, so
    # the two declarations must not drift (tests/test_trip_flag_declaration_parity.py).
    context.config(KEY_SEED_DAY_FILTER, DEFAULT_SEED_DAY_FILTER)
    # Spatial income tilt (Task 3). Default ON (project rule: features default on).
    # When OFF, the income frame is unchanged (byte-identical); no cells parquet
    # re-read occurs.
    context.config(KEY_INCOME_TILT, True)
    context.config(KEY_INCOME_TILT_BETA, 0.3)
    context.config(KEY_INCOME_TILT_CLIP, 0.30)
    # Kreis-Income-Control (default ON; OFF = byte-identical midpoint x INKAR_scale).
    context.config(KEY_INCOME_KC, True)
    context.config(KEY_INCOME_KC_METHOD, "combined")
    context.config(KEY_INCOME_KC_HHSIZE, True)
    context.config(KEY_INCOME_KC_PARETO, True)
    context.config(KEY_INCOME_KC_PARETO_ALPHA, 3.0)
    # placement_income (L2, issue #108). Default ON (project rule). ON overrides both
    # income_kreis_control and income_spatial_tilt (logged); OFF is byte-identical.
    # MiD-only (needs the hheink_gr1 donor income); inactive for source="entd".
    context.config(KEY_PLACEMENT_INCOME, True)
    context.config(KEY_INCOME_BALANCE, True)
    context.config(KEY_INCOME_SRV_BAND_STRENGTH, 16.0)
    context.config(KEY_INCOME_FINE_BAND_STRENGTH, 4.0)
    context.config(KEY_INCOME_NODE_LIMIT, 20000)
    context.config(KEY_INCOME_LP_ITERATIONS, 100000)
    # Weekend-plan match (default ON; OFF = byte-identical to pre-feature donor build).
    # Named from config_keys for the same cross-stage reason as KEY_SEED_DAY_FILTER above.
    context.config(KEY_WEEKEND_PLAN_MATCH, DEFAULT_WEEKEND_PLAN_MATCH)
    # Diary plan match + trip_class-seed closure + leading arrive-home drop (issues
    # #365 / #367 / #366, plan-structure-fix Task 7 and controller ruling R20). All
    # three are already declared by braunschweig.popsim.completed_donor
    # (KEY_DIARY_PLAN_MATCH, KEY_DROP_LEADING_ARRIVE_HOME_LEG) / read downstream by
    # mid.project_completed_seed (KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE); they are declared
    # HERE too so THIS stage's OWN cache-validation hash tracks them (execute() reads
    # all three below and threads them into project_completed_seed ->
    # mid.derive_trip_class_seed). KEY_DROP_LEADING_ARRIVE_HOME_LEG must carry the SAME
    # value here as in braunschweig.popsim.trips_stage: the seed subtracts exactly the
    # leg the trip build drops, so a divergent setting would re-open the seed-vs-plan
    # mismatch this feature closes. Default ON (project rule: new features default on);
    # OFF reproduces the pre-Task-7 trip_class seed byte-identically.
    context.config(KEY_DIARY_PLAN_MATCH, True)
    context.config(KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE, True)
    context.config(KEY_DROP_LEADING_ARRIVE_HOME_LEG, True)
    # Repairs of the MiD Wege table (issue #375): the seed reads the diary the trip build reads.
    configure_mid_leg_repairs(context, source=context.config(KEY_SOURCE, "mid"))
    # Overnight open day end (decision: braunschweig.popsim.overnight_open_end): the
    # trip_class seed counts +0 for a kept-open donor. Must equal the value
    # trips_stage and home_office_donors_stage read (see the key's comment).
    context.config(KEY_KEEP_OVERNIGHT_OPEN_ENDS, DEFAULT_KEEP_OVERNIGHT_OPEN_ENDS)
    # Warn threshold of the same decision (no-usable-answer share of open-end diaries).
    context.config(KEY_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE,
                   DEFAULT_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE)
    # Passive-escort-as-education (issue #256), a TRIP-BUILD flag also declared by
    # braunschweig.popsim.trips_stage with the same default: the education_flag
    # KREIS-control seed must count the same W_ZWECK codes as education that the trip
    # build does (Plan B, issue #368), so this stage declares the key too -- both so its
    # OWN cache-validation hash tracks it and so execute() may read it with the
    # single-arg form below. configs/base_bs.yml sets it to true.
    context.config(KEY_ESCORT_PASSIVE_EDUCATION, DEFAULT_ESCORT_PASSIVE_EDUCATION)
    # rbW-leg exclusion (controller ruling R8), the same key + default
    # braunschweig.popsim.completed_donor and braunschweig.popsim.trips_stage declare:
    # the trip build drops rbW legs from the plan only under this flag, so the
    # participation-universe seeds must count them exactly when the plan does. Declaring
    # it here adds the key to THIS stage's config-validation hash set (intended: a change
    # to it changes the seed, so the stage must re-run).
    context.config(KEY_EXCLUDE_RBW_LEGS, True)
    # W_ZWECK 10 "anderer Zweck" -> leisure (issue #373, ADR-0111), the same key + default
    # braunschweig.popsim.trips_stage declares: the leisure_participation KREIS-control
    # seed must count the same W_ZWECK codes as leisure that the trip build does, or seed
    # and plan describe different days again (the same mismatch class
    # escort_passive_education / exclude_rbw_legs above exist to close).
    context.config(KEY_W_ZWECK_10_AS_LEISURE, DEFAULT_W_ZWECK_10_AS_LEISURE)
    # Passive escort leg -> the accompanying adult's purpose (issue #372, ADR-0112), the same
    # keys + defaults braunschweig.popsim.trips_stage declares: the education_flag KREIS-control
    # seed must count exactly the code-13 legs the trip build realises as education, or a child
    # the plan sends shopping with the adult is still seeded "edu" -- the same seed-vs-plan
    # mismatch class the three flags above exist to close. Declared default False; the production
    # true is added to configs/base_bs.yml by task 7 (see config_keys for the one statement).
    context.config(KEY_ESCORT_PASSIVE_FROM_ADULT, DEFAULT_ESCORT_PASSIVE_FROM_ADULT)
    # config_keys.require_positive (issue #409 range-guard follow-up): both pairing
    # parameters are documented "valid range > 0"; validating the resolved value at
    # DAG-build time turns a bad YAML into a synpp failure within seconds rather than a
    # value silently reaching braunschweig.popsim.escort_pairing.pair_passive_legs, whose
    # own guard would otherwise be the first (much later) place this is caught.
    config_keys.require_positive(
        KEY_PASSIVE_PAIR_MAX_GAP_MINUTES,
        context.config(KEY_PASSIVE_PAIR_MAX_GAP_MINUTES, DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES),
    )
    # The pairing's adult-age floor (issue #409 follow-up), declared with the SAME shared
    # key/default constants braunschweig.popsim.trips_stage declares: the education_flag seed
    # must pair the code-13 legs against the same candidate adults the trip build does, or the
    # seed and the plan disagree again. Unit: years; declared default 18 = the production value.
    config_keys.require_positive(
        KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
        context.config(KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
                       DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS),
    )
    if context.config(KEY_INCOME_KC, True):
        context.config("data_path")  # MiD income tables + Zensus household file
        context.config("braunschweig.zensus_households_path",
                       "braunschweig/5000H-2001_de_flat.csv")

    # INKAR per-Kreis household income scale: used by both popsim_mid and popsim_open
    # to apply the same income scaling as the IPF/enriched path.
    context.stage("braunschweig.data.inkar.household_income", alias="inkar_income")

    # housing_tenure parity (legacy enriched feature, parity gap P2): sample the
    # completeness attribute per household from P(tenure | income_bracket,
    # raumtyp) using the SAME _apply_housing_tenure implementation as the
    # IPF/enriched path (no duplicated logic; dedicated RNG offset +83947).
    # Default ON; False -> column absent, byte-identical to the pre-parity output.
    context.config("synthesise_housing_tenure", True)
    if context.config("synthesise_housing_tenure", True):
        context.config("data_path")
        context.stage("braunschweig.data.bbsr.regiostar", alias="regiostar_tenure")

    source_name = context.config(KEY_SOURCE, "mid")
    _require_family_controls_source(family_controls, source_name)
    from braunschweig.popsim import control_spec as _cs
    validate_building_type_control(building_type_control, _cs.BUILDING_TYPE_CONTROL_MODES,
                                   controls_source=controls_source, source_name=source_name)
    validate_tenure_for_own_building(
        building_type_control, complete_members=context.config(KEY_COMPLETE_MEMBERS, True),
        resolve_tenure_building_type=context.config(KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE, True))
    # Vocational degree of every person from 15 (#927; meaning: config_keys), with the keys it needs.
    validate_seed_resolve_vocational_degree(
        context.config(KEY_SEED_RESOLVE_VOCATIONAL_DEGREE, SEED_RESOLVE_VOCATIONAL_DEGREE_DEFAULT),
        complete_members=context.config(KEY_COMPLETE_MEMBERS, True), source_name=source_name,
        controls_source=controls_source,
        control_tiers=tuple(t.strip() for t in str(context.config(KEY_CONTROL_TIERS, DEFAULT_CONTROL_TIERS)).split(",")),
        apportionment=context.config(KEY_KREIS_BATCH_APPORTIONMENT, "population"))
    # Household swap after PopulationSim (meaning: config_keys). Default False in code.
    _household_swap_enabled(context.config(KEY_HOUSEHOLD_SWAP, HOUSEHOLD_SWAP_DEFAULT), source_name)
    # Member completion (D3) runs for the MiD source only. When active, the donor
    # build (member completion + weekend-plan match) is delegated to the cached
    # braunschweig.popsim.completed_donor stage so it runs ONCE across all runs
    # (it depends only on mid/seed/day_filter/weekend, not controls/sampling/work_dir).
    if source_name == "mid" and bool(context.config(KEY_COMPLETE_MEMBERS, True)):
        context.stage("braunschweig.popsim.completed_donor", alias="completed_donor")
    if source_name == "entd":
        # popsim_open: the ENTD donor for the PopulationSim SEED + attribute/trip
        # mapping must carry the FULL household composition (multi-person households).
        # We deliberately use data.hts.entd.FILTERED, NOT data.hts.selected:
        # data.hts.selected resolves (via hts="entd") to data.hts.entd.reweighted,
        # which collapses the survey to ONE person per household for the eqasim IPF
        # person-matching path (49283 -> 17997 persons, mean 1.0/household). Seeding
        # PopulationSim with that would yield all-1-person synthetic households.
        # data.hts.entd.filtered keeps the full composition (20178 hh / 49283 persons,
        # mean 2.44) with the natural ENTD weights -- the unbiased seed PopulationSim
        # then reweights to the German Zensus controls. (ENTD-specific because
        # popsim_open is ENTD-only; extend this branch for another survey.)
        context.stage("data.hts.entd.filtered", alias="hts_donor")


# --------------------------------------------------------------------------- #
# Orchestration steps of execute()
#
# Named private steps of the synpp ``execute`` below. Every step is a VERBATIM
# move of one commented block out of ``execute``; the block's leading comment is
# kept in the step docstring, comments inside a block stay where they were. The
# steps are called in exactly the original order and thread their data
# explicitly through parameters and return values (no module-level state), so
# the call order -- and with it the seeded RNG draw order (``rng`` /
# ``kreis_seed_rng``) -- is unchanged: inlining the calls back reproduces the
# pre-split statement stream one-for-one.
#
# A step parameter always carries the SAME name as the caller's local, so a
# rebinding step returns the value and ``execute`` reassigns it; steps that only
# mutate an object in place say so in their ``Mutates:`` line.
#
# Two blocks stay INLINE in ``execute`` on purpose; each carries its reason
# there. In short: the placement_income reallocation and its own-income consumer,
# because ``_pi_diag`` is bound only when placement runs and is read again behind
# a different guard further down, so neither block can move without adding an
# initialiser statement the original does not have.
# --------------------------------------------------------------------------- #

def _read_stage_paths(context):
    """Read the popsim input/output path config keys.

    Returns: ``(cells_path, mid_dir, controls_path, settings_path, logging_path,
    popsimprep_dir, uv_path)``; ``popsimprep_dir``, ``settings_path`` and ``logging_path`` are
    absolute and exist, ``controls_path`` too unless ``controls_source`` is not ``"csv"`` (then
    ``None``), and ``uv_path`` is the executable found for ``KEY_UV``. A relative configured
    path is resolved against the repository root, not the process working directory.
    Raises: ``RuntimeError`` naming the config key when one of them is missing.
    Mutates: nothing.
    """
    cells_path = context.config(KEY_CELLS)
    mid_dir = context.config(KEY_MID)
    settings_path, controls_path, logging_path = _resolve_input_files(context)
    popsimprep_dir = str(tool_version.resolve_project_dir(
        context.config(KEY_POPSIMPREP), key=KEY_POPSIMPREP))
    uv_path = _require_uv(context.config(KEY_UV))
    return (cells_path, mid_dir, None if controls_path is None else str(controls_path),
            str(settings_path), str(logging_path), popsimprep_dir, uv_path)


def _read_batching_and_scope_config(context):
    """Read the batching, worker, work-dir and regional-scope config keys.

    synpp's ExecuteContext.config() takes only the key; the defaults are
    registered in configure() (3000 / 3 / "mid" / False) and resolved here.

    Returns: ``(max_cells, num_workers, work_dir, kreise, source_name,
    stratify_regiostar, complete_members)``.
    Mutates: CREATES ``work_dir`` on disk (``mkdir(parents=True,
    exist_ok=True)``) and logs the resolved worker count.
    """
    max_cells = int(context.config(KEY_MAX_CELLS))
    # The worker count is MEMORY-bound, not core-bound: each worker drives its own
    # PopulationSim subprocess with an assumed 25-30 GB peak (see configure()), so a configured value
    # is treated as a ceiling and clamped down when the machine cannot carry it.
    # The configured value itself is never rewritten -- that would change this
    # stage's hash and discard the shared popsim cache.
    from braunschweig import resources
    _requested_workers = context.config(KEY_WORKERS)
    # A configured figure below the default holds only with both run-time options on.
    _worker_memory_gb = resources.popsim_worker_memory_gb(
        float(context.config(KEY_WORKER_MEMORY_GB)),
        context.config(KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY), context.config(KEY_FAST_PATHS))
    num_workers = resources.effective_popsim_workers(_requested_workers, _worker_memory_gb)
    # The worker count is memory-bound, not core-bound (see the comment above),
    # so the log names the quantity that actually decided it -- the memory
    # budget and the per-worker memory footprint -- instead of cpu_count, which
    # no longer determines this number at all.
    _memory_budget_gb = resources.resolve_budget().memory_gb
    logger.info(
        "[popsim.stage] PopulationSim batch workers: %d (requested=%r, "
        "worker_memory_gb=%.1f, memory_budget_gb=%.1f)",
        num_workers, _requested_workers, _worker_memory_gb, _memory_budget_gb,
    )
    work_dir = context.config(KEY_WORK_DIR)
    # Create the PopulationSim working directory up front so the stage can write
    # its intermediate artefacts (pseudonym map, per-batch PopulationSim folders)
    # into it. On a FRESH cache this directory does not exist yet; the first writer
    # below (the pseudonym map / per-batch folders) would otherwise fail with
    # "Cannot save file into a non-existent directory". (The weekend_plan_match trace
    # is now written into the completed_donor stage's own cache dir, not here.)
    # Creating it here keeps the stage self-contained (CLAUDE.md: create output
    # directories explicitly).
    Path(work_dir).mkdir(parents=True, exist_ok=True)
    kreise = list(context.config(KEY_KREISE))
    source_name = context.config(KEY_SOURCE)
    stratify_regiostar = bool(context.config(KEY_STRATIFY))
    # Member completion (D3) applies to the MiD donor source only: the ENTD
    # frames have no declared-size column and need no completion.
    complete_members = bool(context.config(KEY_COMPLETE_MEMBERS)) and source_name == "mid"
    return (
        max_cells, num_workers, work_dir, kreise, source_name, stratify_regiostar,
        complete_members,
    )


def _create_seeded_rngs(context):
    """Create the seeded RNG streams this stage draws from.

    Seeded RNG for the stochastic attribute imputation in build_persons
    (offset +74511 keeps the stream disjoint from the enriched-stage offsets).

    Returns: ``(random_seed, rng, kreis_seed_rng, seed_fill_rng)``. The
    ``RandomState`` objects are created here and consumed IN THE ORIGINAL ORDER by
    the steps below (``kreis_seed_rng`` in the seed build, ``rng`` in the persons
    expansion), so no draw moves across a step boundary. ``seed_fill_rng`` is a
    dedicated stream for the donor-person fills of issue #647 (sex first); no
    other consumer draws from it, so ``kreis_seed_rng`` is untouched by the fills.
    ``rng`` is not: with the sex resolution on, ``expand.map_demographics`` finds no
    sex left to impute and no longer draws from ``rng``, so every later ``rng`` draw
    shifts relative to a run with the resolution off.
    Mutates: nothing.
    """
    random_seed = int(context.config("random_seed"))
    rng = np.random.RandomState(random_seed + 74511)
    # Seeded RNG for the count-style KREIS-control seed-column derivations
    # (number_of_cars / number_of_bicycles / has_ebike group-wise 99-code imputation in
    # load_mid_seed). Offset +24680 keeps the stream disjoint from the +74511 imputation
    # stream above; derived from the pipeline random_seed so the seed is reproducible.
    kreis_seed_rng = np.random.RandomState(random_seed + 24680)
    # Offset +97531 is disjoint from the other offsets in use (74511, 24680, 74513).
    seed_fill_rng = np.random.RandomState(random_seed + 97531)
    return random_seed, rng, kreis_seed_rng, seed_fill_rng


def _read_control_config(context, source_name: str):
    """Read the control-set, seed-day-filter and KREIS-control config keys.

    Parse the comma-separated tier string (e.g. "tier0,tier1") into a tuple.

    Returns: ``(control_tiers, seed_day_filter, controls_source,
    employment_grid_on, ownership_grid_on, active_entries, active_entry_names,
    status_prior_n, ebike_seed_column_cfg, importance_profile,
    fine_teen_bands_on)``.
    Mutates: nothing.
    """
    control_tiers_str = context.config(KEY_CONTROL_TIERS)
    control_tiers = tuple(t.strip() for t in control_tiers_str.split(",") if t.strip())
    # Seed reporting-day filter: "off"/"all" -> keep all kernwo (no day filter, ()),
    # else None -> the loader's default (1,2,3) Mo-Fr.
    _day_filter_cfg = str(context.config(KEY_SEED_DAY_FILTER)).strip().lower()
    seed_day_filter = () if _day_filter_cfg in ("off", "all", "none", "") else None
    controls_source = context.config(KEY_CONTROLS_SOURCE)
    # Employment grid control (Task 5): default "off" -> byte-identical path.
    employment_grid_on = str(context.config(KEY_EMPLOYMENT_GRID)).strip().lower() == "on"
    # Ownership grid (issue #240): MiD-only -- its catalog entries are entd: None and
    # its guard depends on the MiD-only KREIS ownership entries, so the flag is
    # effective only for source="mid" (an ENTD run with the default-"on" key must be
    # a logged no-op, not a crash).
    ownership_grid_on = str(context.config(KEY_OWNERSHIP_GRID)).strip().lower() == "on"
    if ownership_grid_on and source_name != "mid":
        logger.info("[popsim.stage] ownership_grid_1km is 'on' but source=%r has no MiD "
                    "seed columns; the ownership grid is skipped for this source.", source_name)
        ownership_grid_on = False
    # Fine teen age bands (issue #320): default "on". The SAME value must reach the
    # controls frame, the parquet column selection and the aggregation map, or the
    # rendered controls.csv and the cell columns disagree and a control silently
    # resolves to zero.
    fine_teen_bands_on = str(context.config(KEY_FINE_TEEN_AGE_BANDS)).strip().lower() == "on"
    # KREIS attribute controls (issue #109 + S1c): the active REGISTRY entries whose toggle
    # is "on" (each default "on"), MiD-only (their seed columns have no ENTD pendant), so an
    # ENTD run is unaffected (empty list). economic_status is one of them; it alone carries
    # the configurable Dirichlet shrinkage prior. The three S1c targets are FINAL (prior_n=0).
    active_entries = active_kreis_entries(context, source_name)
    active_entry_names = tuple(c.name for c in active_entries)
    status_prior_n = float(context.config(KEY_STATUS_KREIS_SHRINKAGE_N))
    # E-bike seed column (server-verified default "H_ANZPED", declared in configure;
    # ExecuteContext.config takes no default argument). An empty string (explicitly
    # cleared config) -> None; the loader fail-fasts if has_ebike is active without it
    # (no silent fallback).
    ebike_seed_column_cfg = str(context.config(KEY_EBIKE_SEED_COLUMN)).strip() or None
    # Importance profile: default "uniform" -> importance untouched (byte-identical).
    importance_profile = str(context.config(KEY_IMPORTANCE_PROFILE)).strip()
    return (
        control_tiers, seed_day_filter, controls_source, employment_grid_on,
        ownership_grid_on, active_entries, active_entry_names, status_prior_n,
        ebike_seed_column_cfg, importance_profile, fine_teen_bands_on,
    )


def _placement_income_catalog(control_tiers, employment_grid_on: bool, active_entries,
                              fine_teen_age_bands: bool, family_controls: str,
                              ownership_grid_on: bool,
                              building_type_control: str = BUILDING_TYPE_CONTROL_DEFAULT,
                              vocational_from_15: bool = False):
    """Catalog the donor signatures of the income placement are built from.

    ``active_entries``: the run's active KREIS entries (or their REGISTRY names), as for
    ``_build_control_frame``. The signatures must cover every control PopulationSim enforced
    (``_build_control_frame``), so the teen bands, the family-control mode (#659), the building-type mode
    and the vocational age limit (#927) and the 1 km ownership grid (ADR-0092) follow the run with the same flags. The grid controls select the same
    households as the KREIS car/bicycle ownership controls, which the grid requires to be
    active (``_inject_ownership_grid_columns``), so including them leaves the signatures'
    donor partition unchanged; they are included so the signature catalog is the enforced
    catalog by construction rather than by that coincidence.
    """
    from braunschweig.popsim import control_spec as _cs
    return _cs.full_catalog(
        include_tiers=control_tiers,
        include_employment_grid=employment_grid_on,
        include_ownership_grid=ownership_grid_on,
        kreis_control_names=active_entries,
        fine_teen_age_bands=fine_teen_age_bands,
        family_controls=family_controls,
        building_type_control=building_type_control,
        vocational_from_15=vocational_from_15,
    )


def _build_control_frame(controls_source, controls_path, source_name: str, control_tiers,
        employment_grid_on: bool, active_entries, importance_profile: str,
        fine_teen_age_bands: bool = True, ownership_grid_on: bool = False,
        family_controls: str = FAMILY_CONTROLS_DEFAULT,
        building_type_control: str = BUILDING_TYPE_CONTROL_DEFAULT,
        vocational_from_15: bool = False):
    """Build the PopulationSim ``controls.csv`` frame and its base cell columns.

    ``active_entries``: the run's active KREIS entries (``active_kreis_entries``) or their REGISTRY
    names; the entries carry a substituted variant's own categories (the role split, ADR-0228).
    ``family_controls`` (config key ``family_controls``, #659): the family controls of the
    catalog (``control_spec.apply_family_controls``); the default is the legacy set.
    ``building_type_control`` (config key of the same name, #927): likewise the building-type and
    tenure controls (``control_spec.apply_building_type_control``).
    ``vocational_from_15`` (config key ``seed_resolve_vocational_degree``, #927): likewise the vocational
    degree controls (``control_spec.tier3_controls``).

    Returns: ``(controls_df, base_cols)``.
    Mutates: nothing.
    """
    controls_df = build_controls_df(
        controls_source=controls_source,
        controls_path=controls_path,
        seed=source_name,
        tiers=control_tiers,
        employment_grid=employment_grid_on,
        ownership_grid=ownership_grid_on,
        kreis_control_names=active_entries,
        importance_profile=importance_profile,
        fine_teen_age_bands=fine_teen_age_bands,
        family_controls=family_controls,
        building_type_control=building_type_control,
        vocational_from_15=vocational_from_15,
    )
    if importance_profile and importance_profile != "uniform":
        logger.info("[popsim.stage] importance profile applied: %s", importance_profile)
    # Control bases must cover EVERY grid geography: a base that exists only at
    # ZENSUS1km (the OWN_* ownership controls, issue #240) would otherwise never be
    # written by build_control_totals -> PopulationSim '<field> not in index'. The
    # OFF path is byte-identical: the OFF catalog's only 1km base is
    # HH_TOTAL_CENSUS_COLUMN, which the ZENSUS100m list already contains.
    base_cols = list(dict.fromkeys([
        *mid.control_base_columns(controls_df, "ZENSUS100m"),
        *mid.control_base_columns(controls_df, "ZENSUS1km"),
    ]))
    return controls_df, base_cols


def _load_tier3_kreis_controls(context, control_tiers, controls_source, source_name: str, kreise):
    """Load the Tier-3 per-Kreis control table and its census-column map.

    Tier-3 KREIS controls (employment / education): when active, load the imported
    per-Kreis census table and derive the {control_name: census_source} map from the
    catalog's KREIS-geography controls expressible by the active seed. Passed to
    run_popsim_mid, which builds control_totals_KREIS.csv per batch. When tier3 is
    absent both stay None -> the tier0-2 folder is byte-identical.

    Returns: ``(kreis_table, kreis_controls_map, household_control_names)`` --
    the first two are ``None`` when Tier-3 is inactive, the third is the
    (possibly empty) set of household-level KREIS control names that
    :func:`_derive_kreis_attribute_control_targets` fills in place below.
    Mutates: nothing.
    """
    kreis_table = None
    kreis_controls_map = None
    # Household-level KREIS control names (keys of kreis_controls_map) that must be
    # apportioned across batches by the batch's HOUSEHOLD share, not the population
    # share (issue #148). Populated from the active household-level attribute controls
    # below; empty otherwise (person-level / tier0-2 -> pop-share everywhere, unchanged).
    household_control_names: set[str] = set()
    if "tier3" in control_tiers and controls_source == "catalog":
        from braunschweig.popsim import control_spec as _cs
        tier3 = [c for c in _cs.tier3_controls() if c.expression_for(source_name) is not None]
        kreis_controls_map = _kreis_controls_map(tier3)
        kreis_dir = context.config(KEY_KREIS_CONTROLS)
        if not kreis_dir:
            raise ValueError(
                "control_tiers includes 'tier3' but "
                f"{KEY_KREIS_CONTROLS} is not set; cannot source the KREIS controls."
            )
        # Restrict the national Tier-3 table (~400 Kreise) to the run's Kreise at load
        # time so the accumulator carries only rows looked up downstream (issue #147);
        # the resolved dominant Kreis of any in-scope cell is itself in `kreise`
        # (cells are filtered to `kreise` before the crosswalk is built), so no needed
        # Kreis row is dropped.
        kreis_table = mid.load_kreis_control_table(kreis_dir, restrict_to_kreise=kreise)
        logger.info(
            "[popsim.stage] Tier-3 KREIS controls active: %d controls, kreis table %d rows "
            "(restricted to the run's %d Kreise) from %s",
            len(kreis_controls_map), len(kreis_table), len(kreise), kreis_dir,
        )
    return kreis_table, kreis_controls_map, household_control_names


class KreisConsistencySettings:
    """The five #658 input-consistency keys of a run, with the objects built from them (Task A6).

    ``apportion_map`` ({KREIS control: universe weight column}, ``None`` for the legacy population
    share) and ``recorder`` are filled by :meth:`prepare_cells` / :meth:`open_recorder`.
    Meaning of the keys: ``config_keys.KEY_KREIS_BATCH_APPORTIONMENT`` and its neighbours.
    """

    def __init__(self, apportionment, follow_grids, employment_level_source, fine_tolerance,
                 fine_min_persons):
        self.apportionment = apportionment
        self.follow_grids = follow_grids
        self.employment_level_source = employment_level_source
        self.fine_tolerance = fine_tolerance
        self.fine_min_persons = fine_min_persons
        self.apportion_map = None
        self.recorder = None

    def key_values(self) -> dict:
        """``{config key: value used}`` of the five keys (the report file and the signature)."""
        return {
            KEY_KREIS_BATCH_APPORTIONMENT: self.apportionment,
            KEY_KREIS_CONTROLS_FOLLOW_GRIDS: self.follow_grids,
            KEY_EMPLOYMENT_LEVEL_SOURCE: self.employment_level_source,
            KEY_KREIS_FINE_TOLERANCE: self.fine_tolerance,
            KEY_KREIS_FINE_MIN_PERSONS: self.fine_min_persons,
        }

    def is_legacy(self) -> bool:
        """True when the three keys that shape the control tables are at their legacy values."""
        return (self.apportionment == "population" and not self.follow_grids
                and self.employment_level_source == "survey")

    def require_run_support(self, *, has_kreis_table: bool, employment_grid_on: bool,
                            student_entry_names=()) -> None:
        """Raise when a table-shaping key is off its legacy value but the run cannot honour it.

        Called at the start of ``execute()`` so the mismatch costs seconds, not the cell load and
        the seed build before ``mid.run_popsim_mid`` raises the same contradiction per batch.

        Raises:
            ValueError: naming the key to reset, when ``kreis_batch_apportionment`` "universe",
                ``kreis_controls_follow_grids`` true or ``employment_level_source`` "zensus" is set
                in a run without a KREIS table (no Tier-3 KREIS controls and no active KREIS
                attribute control), or ``employment_level_source`` "zensus" with the employment
                grid off (the Zensus level is the sum of the employed-grid targets), or when a
                student entry (``student_entry_names``, the active ones) is split over the batches
                by the population share: every batch part would get the Kreis-average share of the
                students instead of its share of the persons of the entry's age universe (A3,
                ADR-0211, ADR-0203).
        """
        if student_entry_names and self.apportionment != "universe":
            switches = sorted({_KREIS_CONTROL_TOGGLE_KEY[name] for name in student_entry_names})
            raise ValueError(
                f"{', '.join(switches)} 'on' needs {KEY_KREIS_BATCH_APPORTIONMENT} 'universe', got "
                f"{self.apportionment!r}: the student targets must be split over the batches by the "
                "persons of their own age universe (ADR-0211, ADR-0203). Set "
                f"{KEY_KREIS_BATCH_APPORTIONMENT} to 'universe' or switch the student entries off.")
        if not has_kreis_table:
            wrong = [f"{key} ({value!r}, legacy {legacy!r})" for key, value, legacy in (
                (KEY_KREIS_BATCH_APPORTIONMENT, self.apportionment, "population"),
                (KEY_KREIS_CONTROLS_FOLLOW_GRIDS, self.follow_grids, False),
                (KEY_EMPLOYMENT_LEVEL_SOURCE, self.employment_level_source, "survey"),
            ) if value != legacy]
            if wrong:
                raise ValueError(
                    "This run has no KREIS control table (no Tier-3 KREIS controls and no active "
                    "KREIS attribute control), so these keys have nothing to act on; reset them to "
                    f"their legacy value or activate the KREIS controls: {'; '.join(wrong)}")
        if self.employment_level_source == "zensus" and not employment_grid_on:
            raise ValueError(
                f"{KEY_EMPLOYMENT_LEVEL_SOURCE} is 'zensus' but {KEY_EMPLOYMENT_GRID} is off: the "
                "Zensus employment level is the batch sum of the employed-grid targets. Reset "
                f"{KEY_EMPLOYMENT_LEVEL_SOURCE} to 'survey' or switch {KEY_EMPLOYMENT_GRID} on.")

    def signature_payload(self):
        """Batch-signature entry: ``None`` at the legacy values (their signatures stay as they were).

        The tolerance and the minimum persons only steer the guard, not a batch input, so at the
        legacy values they never move the signature. Off legacy they are part of the payload, so
        changing only one of them then purges the completed batches although their inputs are
        unchanged: deliberate over-invalidation, the safe direction (a reused batch can never be
        stale), and cheap against the guard changing what a run accepts.
        """
        return None if self.is_legacy() else self.key_values()

    def prepare_cells(self, cells, active_entries, tier3_control_names):
        """The cells frame for ``run_popsim_mid``: with the universe weight columns when needed.

        Fills ``apportion_map`` (``None`` for ``"population"``: legacy split). The returned frame
        is a copy with the extra columns; the caller's ``cells`` is untouched, so the columns never
        reach the cell attributes joined onto the output.
        """
        if self.apportionment != "universe":
            return cells
        universes = controls_builder.apportion_universes(active_entries, tier3_control_names)
        batch_cells, column_of = controls_builder.add_universe_weight_columns(cells, universes)
        self.apportion_map = controls_builder.apportion_weight_columns(
            active_entries, tier3_control_names, column_of)
        logger.info("[popsim.stage] kreis_batch_apportionment=universe: %d KREIS control(s) split "
                    "by the batch share of their own age universe (%d universe column(s))",
                    len(self.apportion_map), len(set(self.apportion_map.values())))
        return batch_cells

    def open_recorder(self, work_dir, active_entries=(), vocational_from_15: bool = False):
        """Create the per-run recorder writing ``<work_dir>/popsim_input_consistency.csv``.

        ``active_entries``: the run's active KREIS entries (or their REGISTRY names); they choose the
        measured pairs (``input_consistency.kreis_pairs``: today's pairs unless a student entry is
        active; a student education pair sums the columns of the active entry, ADR-0228).
        ``vocational_from_15`` adds the pair of the vocational degree controls (#927).
        """
        self.recorder = _icg.ConsistencyRecorder(
            Path(work_dir) / _icg.TABLE_FILE_NAME,
            check_grid_pairs=self.follow_grids, check_age_pairs=self.apportionment == "universe",
            age_tolerance=self.fine_tolerance, min_persons=self.fine_min_persons,
            pairs=_icg.ic.kreis_pairs(active_entries, vocational_from_15))
        return self.recorder

    def run_popsim_mid_kwargs(self) -> dict:
        """The keyword arguments of ``mid.run_popsim_mid`` that carry the five keys."""
        return {
            "apportion_weight_col_by_control": self.apportion_map or None,
            "kreis_follow_grids": self.follow_grids,
            "employment_level_source": self.employment_level_source,
            "consistency_recorder": self.recorder,
        }

    def report(self) -> dict:
        """The counts of the run for ``<stage name>_report.json`` (keys used + the recorder counts)."""
        out = {"keys": self.key_values(), "table": None, "guard": None}
        if self.recorder is not None:
            out.update(self.recorder.report())
            out["table"] = str(self.recorder.csv_path)
        return out


#: Top-level key of the #658 (Part A) entry in the stage report file ``CENSUS_FILTERED_REPORT_FILE``.
KREIS_INPUT_CONSISTENCY_REPORT_KEY = "kreis_input_consistency"


def _configure_kreis_consistency_keys(context) -> None:
    """Declare the five #658 keys with their legacy defaults in ``configure()`` and validate them.

    A bad value fails at DAG-build time, naming the key and its allowed values (ValueError).
    """
    validate_kreis_consistency_keys(
        context.config(KEY_KREIS_BATCH_APPORTIONMENT, "population"),
        context.config(KEY_KREIS_CONTROLS_FOLLOW_GRIDS, False),
        context.config(KEY_EMPLOYMENT_LEVEL_SOURCE, "survey"),
        context.config(KEY_KREIS_FINE_TOLERANCE, 0.05),
        context.config(KEY_KREIS_FINE_MIN_PERSONS, 1000),
        _mid_batch_folders.EMPLOYMENT_LEVEL_SOURCES)


def _read_kreis_consistency_config(context) -> KreisConsistencySettings:
    """Read the five #658 keys in ``execute()`` (one-argument ``context.config``; declared in configure)."""
    values = (
        context.config(KEY_KREIS_BATCH_APPORTIONMENT),
        context.config(KEY_KREIS_CONTROLS_FOLLOW_GRIDS),
        context.config(KEY_EMPLOYMENT_LEVEL_SOURCE),
        context.config(KEY_KREIS_FINE_TOLERANCE),
        context.config(KEY_KREIS_FINE_MIN_PERSONS),
    )
    validate_kreis_consistency_keys(*values, _mid_batch_folders.EMPLOYMENT_LEVEL_SOURCES)
    return KreisConsistencySettings(*values)


#: Top-level key of the A2 entry (students counted as employed, ADR-0211) in the stage report file
#: ``CENSUS_FILTERED_REPORT_FILE``.
STUDENT_EMPLOYMENT_REPORT_KEY = "student_employment"


class StudentEmploymentSettings:
    """The A2 switch of a run (design A2 of the student layer, ADR-0211) and what it produced.

    ``level`` is the checked level table (``student_level.StudentLevel``) and
    ``students_employed_by_group`` the persons subtracted per ``(Kreis, "M"|"F", grid group)``;
    both ``None`` when the concept is not active (switched off, or no entry point because the
    employment grid is off: ``reason``). :meth:`record_lowered_levels` stores the lowered Kreis
    levels of the grid (``employment_grid.students_lowered_kreis_levels``) for :meth:`report`.
    """

    def __init__(self, *, enabled: bool, level=None, students_employed_by_group=None,
                 reason: str | None = None):
        self.enabled = enabled
        self.level = level
        self.students_employed_by_group = students_employed_by_group
        self.reason = reason
        self.lowered = None

    @property
    def active(self) -> bool:
        return self.students_employed_by_group is not None

    def record_lowered_levels(self, lowered: pd.DataFrame) -> None:
        self.lowered = lowered

    def report(self) -> dict:
        """The ``student_employment`` entry of the stage report.

        Inactive: ``enabled``, ``active`` False and the ``reason``. Active: ``omega``, the level
        table, one row per Kreis, sex and grid group (Zensus employed, students counted as employed,
        the remaining employed target), the total subtracted and the smallest remaining target.
        """
        if not self.active:
            return {"enabled": self.enabled, "active": False, "reason": self.reason}
        from braunschweig.popsim import student_level as _sl
        out = {"enabled": True, "active": True, "omega": self.level.omega,
               "level_table": _sl.STUDENT_LEVEL_TABLE_RELPATH, "rows": None,
               "subtracted_persons_total": None, "smallest_employed_target": None}
        if self.lowered is not None and len(self.lowered):
            out["rows"] = self.lowered.to_dict(orient="records")
            out["subtracted_persons_total"] = float(
                self.lowered["students_counted_employed_persons"].sum())
            smallest = self.lowered.loc[self.lowered["employed_target_persons"].idxmin()]
            out["smallest_employed_target"] = {
                key: smallest[key] for key in ("KREIS", "sex", "grid_age_group",
                                               "employed_target_persons")}
        return out


def _read_student_employment_config(context, *, employment_grid_on: bool, follow_grids: bool,
                                    employment_level_source: str, kreise) -> StudentEmploymentSettings:
    """Read the A2 switch in ``execute()`` (one-argument ``context.config``; declared in configure).

    Off: nothing else is read. On with the employment grid off: the concept has no entry point (the
    subtraction happens where the grid columns are built), so the run continues on today's path with
    a WARNING and the reason in the stage report. On with the grid on: refuses with
    ``kreis_controls_follow_grids`` false (the KREIS control ``employed`` would keep the Zensus level
    against the lowered grid), with ``employment_level_source`` other than "zensus" (the employed
    classes of the KREIS families would keep their survey level instead of following the lowered
    grid through the bridge) and when the level table is missing or malformed
    (``student_level.read_student_level_table``); warns when the student education KREIS entries are
    off (the places A2 frees then go to whoever fits).

    Raises:
        ValueError: naming ``KEY_STUDENT_EMPLOYMENT_CONCEPT`` and the key or file in conflict.
    """
    if not bool(context.config(KEY_STUDENT_EMPLOYMENT_CONCEPT)):
        logger.info("[popsim.stage] %s off: the employed grid targets keep the Zensus level",
                    KEY_STUDENT_EMPLOYMENT_CONCEPT)
        return StudentEmploymentSettings(enabled=False, reason="switched off")
    if not employment_grid_on:
        reason = (f"{KEY_STUDENT_EMPLOYMENT_CONCEPT} is on but inactive because {KEY_EMPLOYMENT_GRID} "
                  "is off: the students counted as employed are subtracted where the employed grid "
                  "targets are built, and this run builds none")
        logger.warning("[popsim.stage] %s", reason)
        return StudentEmploymentSettings(enabled=True, reason=reason)
    if not follow_grids:
        raise ValueError(
            f"{KEY_STUDENT_EMPLOYMENT_CONCEPT} is on but {KEY_KREIS_CONTROLS_FOLLOW_GRIDS} is false: the "
            "KREIS control 'employed' would keep the Zensus level against the lowered employed grid "
            f"(ADR-0211). Set {KEY_KREIS_CONTROLS_FOLLOW_GRIDS} true or {KEY_STUDENT_EMPLOYMENT_CONCEPT} "
            "false.")
    if employment_level_source != "zensus":
        raise ValueError(
            f"{KEY_STUDENT_EMPLOYMENT_CONCEPT} is on but {KEY_EMPLOYMENT_LEVEL_SOURCE} is "
            f"{employment_level_source!r}: the employed classes of the KREIS employment families would "
            "keep their survey level instead of following the lowered employed grid (ADR-0211). Set "
            f"{KEY_EMPLOYMENT_LEVEL_SOURCE} to 'zensus' or {KEY_STUDENT_EMPLOYMENT_CONCEPT} false.")
    from braunschweig.popsim import student_level as _sl
    level = _sl.read_student_level_table(context.config("data_path"), kreise)
    education = str(context.config(KEY_STUDENT_EDUCATION_CONTROL)).strip().lower()
    if education != "on":
        logger.warning(
            "[popsim.stage] %s is on but %s is %r: the employed places freed for the students are "
            "not steered to students and go to whoever fits (allowed for diagnostics, ADR-0211)",
            KEY_STUDENT_EMPLOYMENT_CONCEPT, KEY_STUDENT_EDUCATION_CONTROL, education)
    students = _sl.employed_students_by_grid_group(level)
    logger.info("[popsim.stage] %s on: %.1f students counted as employed (omega %.6g) are "
                "subtracted from the employed grid groups %s",
                KEY_STUDENT_EMPLOYMENT_CONCEPT, sum(students.values()), level.omega,
                sorted({group for _, _, group in students}))
    return StudentEmploymentSettings(enabled=True, level=level, students_employed_by_group=students)


#: Top-level keys of the #659 (Part B) entries in the stage report file ``CENSUS_FILTERED_REPORT_FILE``.
HOUSEHOLD_LESS_CELLS_REPORT_KEY = "household_less_cells"
FAMILY_CONTROLS_REPORT_KEY = "family_controls"


def _household_less_person_columns(base_cols, *, fine_teen_age_bands: bool):
    """``(age_band_cols, employed_cols)`` the household-less move works on (#659).

    The age x sex band controls of the tier0 backbone (the threshold columns) and the
    ``EMPLOYED_*_agg`` grid controls that are active base columns.

    Raises:
        ValueError: an age band or the household total is not a base column (the move needs the
            tier0 backbone; naming the key that asked for it).
    """
    from braunschweig.popsim import control_spec as _cs

    age_cols = [c.name for c in _cs.tier0_backbone_catalog(fine_teen_age_bands=fine_teen_age_bands)
                if c.geography == _cs.GEO_100M and c.seed_table == _cs.SEED_TABLE_PERSONS]
    missing = [c for c in (*age_cols, _cs.HH_TOTAL_CENSUS_COLUMN) if c not in set(base_cols)]
    if missing:
        raise ValueError(
            f"{KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS} is on but the control base columns lack "
            f"{missing}; the move needs the tier0 age x sex bands and the household total.")
    employed_cols = [c.name for c in _cs.employment_grid_controls() if c.name in set(base_cols)]
    return age_cols, employed_cols


class HouseholdUniverseSettings:
    """The household-universe keys of a run (#659, #927, #938), with the reports of their steps (Task B4).

    ``batch_reports`` (one move report per batch) is filled by ``mid.run_popsim_mid`` through the
    list passed by :meth:`run_popsim_mid_kwargs`; ``targets_report`` is the report of
    ``minor_child_targets.per_cell_targets``. Meaning of the keys:
    ``config_keys.KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS`` and its neighbours.
    """

    def __init__(self, move_persons: bool, max_persons: float, family_controls: str,
                 further_adult_share: float = LONE_PARENT_FURTHER_ADULT_SHARE_DEFAULT,
                 private_households_only: bool = PRIVATE_HOUSEHOLDS_ONLY_DEFAULT):
        self.further_adult_share = further_adult_share
        self.private_households_only = private_households_only
        self.move_persons = move_persons
        self.max_persons = max_persons
        self.family_controls = family_controls
        self.batch_reports: list = []
        self.targets_report = None

    def key_values(self) -> dict:
        """``{config key: value used}`` of the keys (the signature).

        ``private_households_only`` (#938) is an entry only while it is on, so every other run keeps
        the signature, and the completed batches, it had before that key existed.
        """
        values = {
            KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS: self.move_persons,
            KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS: self.max_persons,
            KEY_FAMILY_CONTROLS: self.family_controls,
            KEY_LONE_PARENT_FURTHER_ADULT_SHARE: self.further_adult_share,
        }
        if self.private_households_only:
            values[KEY_PRIVATE_HOUSEHOLDS_ONLY] = True
        return values

    def is_legacy(self) -> bool:
        """True when the keys leave the control tables as before #659 (move off, legacy family set, no
        further-adult share, all residents)."""
        return (not self.move_persons and self.family_controls == FAMILY_CONTROLS_DEFAULT
                and self.further_adult_share == 0 and not self.private_households_only)

    def signature_payload(self):
        """Batch-signature entry: ``None`` at the legacy values (their signatures stay as they were).

        Off legacy all entries of :meth:`key_values` are part of it, also the bound while the move is
        off: a deliberate over-invalidation in the safe direction, as for ``KreisConsistencySettings``.
        """
        return None if self.is_legacy() else self.key_values()

    def seed_households_for_run(self, seed_households: pd.DataFrame) -> pd.DataFrame:
        """The PopulationSim seed households of this run: ``hh_minor_class`` only where a control reads it.

        The seed build always derives ``hh_minor_class`` (``mid.seed_loading._join_hh_type5_column``).
        Only the "minor_child_1km" controls read it; every other mode drops it here, so the seed
        written per batch and the content hash of the batch signature
        (``batch_cache.compute_batch_config_signature``) stay those of the runs before #659.

        Returns: ``seed_households`` itself in "minor_child_1km" mode, else a frame without the column.
        Mutates: nothing in place.
        """
        from braunschweig.popsim import control_spec as _cs

        if (self.family_controls == _cs.FAMILY_CONTROLS_MINOR_CHILD_1KM
                or "hh_minor_class" not in seed_households.columns):
            return seed_households
        return seed_households.drop(columns="hh_minor_class")

    def run_popsim_mid_kwargs(self, base_cols, *, fine_teen_age_bands: bool) -> dict:
        """The keyword arguments of ``mid.run_popsim_mid`` that carry the move; ``{}`` while it is off."""
        if not self.move_persons:
            return {}
        from braunschweig.popsim import control_spec as _cs

        age_cols, employed_cols = _household_less_person_columns(
            base_cols, fine_teen_age_bands=fine_teen_age_bands)
        self.batch_reports = []
        return {
            "household_total_col": _cs.HH_TOTAL_CENSUS_COLUMN,
            "person_cols": [*age_cols, *employed_cols],
            "threshold_cols": age_cols,
            "move_persons_max": float(self.max_persons),
            "household_less_reports": self.batch_reports,
        }

    def report(self) -> tuple[dict, dict]:
        """The two report sections: ``(household_less_cells, family_controls)``.

        ``household_less_cells``: ``enabled``, ``max_persons``, ``totals`` (the move counts summed
        over the batches; ``None`` while the move is off) and ``batches`` (one entry per batch).
        ``family_controls``: ``mode`` and ``report`` (the minor-child targets report or ``None``).
        """
        totals = None
        if self.move_persons:
            totals = {}
            for batch_report in self.batch_reports:
                for key, value in batch_report.items():
                    if key == "max_parent_sum_change":
                        totals[key] = max(totals.get(key, 0), value)
                    elif key != "batch":
                        totals[key] = totals.get(key, 0) + value
        household_less = {
            "enabled": bool(self.move_persons),
            "max_persons": float(self.max_persons),
            "totals": totals,
            "batches": [dict(b) for b in self.batch_reports],
        }
        family = {"mode": self.family_controls, "report": self.targets_report}
        return household_less, family


def _configure_household_universe_keys(context) -> str:
    """Declare the household-universe keys (#659, #927, #938) with their legacy defaults in ``configure()`` and validate them.

    With ``family_controls`` "minor_child_1km" the 1 km cell file key is declared too (read in
    ``execute()``). A bad value fails at DAG-build time, naming the key (ValueError).
    Returns the ``family_controls`` value (checked against the seed source by
    :func:`_require_family_controls_source`).
    """
    from braunschweig.popsim import control_spec as _cs

    family_controls = context.config(KEY_FAMILY_CONTROLS, FAMILY_CONTROLS_DEFAULT)
    validate_household_universe_keys(
        context.config(KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS,
                       MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS_DEFAULT),
        context.config(KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS, HOUSEHOLD_LESS_CELL_MAX_PERSONS_DEFAULT),
        family_controls, _cs.FAMILY_CONTROLS_MODES,
        context.config(KEY_LONE_PARENT_FURTHER_ADULT_SHARE, LONE_PARENT_FURTHER_ADULT_SHARE_DEFAULT),
        context.config(KEY_PRIVATE_HOUSEHOLDS_ONLY, PRIVATE_HOUSEHOLDS_ONLY_DEFAULT))
    if family_controls == _cs.FAMILY_CONTROLS_MINOR_CHILD_1KM:
        from braunschweig.population.config import KEY_CELLS_1KM

        context.config(KEY_CELLS_1KM)
    return family_controls


def _require_family_controls_source(family_controls: str, source_name: str) -> None:
    """Refuse "minor_child_1km" for a seed source other than MiD, at DAG-build time (#659).

    The two minor-child controls read the seed column ``hh_minor_class``, which only the MiD seed
    build derives (``mid.seed_loading``); an ENTD run would otherwise fail in the seed contract
    after the seed build.

    Raises:
        ValueError: ``family_controls`` is "minor_child_1km" and ``source_name`` is not "mid".
    """
    from braunschweig.popsim import control_spec as _cs

    if family_controls == _cs.FAMILY_CONTROLS_MINOR_CHILD_1KM and source_name != "mid":
        raise ValueError(
            f"{KEY_FAMILY_CONTROLS} is 'minor_child_1km' but {KEY_SOURCE} is {source_name!r}: the "
            "minor-child controls read the seed column hh_minor_class, which only the 'mid' seed "
            "carries. Use family_controls 'zensus_family5' or 'none' with this source.")


def _household_swap_enabled(value, source_name: str) -> bool:
    """Return the value of ``household_swap``, or refuse it where the swap cannot run.

    Called in ``configure()``, so a wrong value stops at DAG-build time, and in ``execute()``.

    Raises:
        ValueError: the value is not a bool, or it is true with a seed source other than "mid" (the
            objective of the swap reads the MiD seed columns).
    """
    if not isinstance(value, bool):
        raise ValueError(f"{KEY_HOUSEHOLD_SWAP} must be true or false, got {value!r}")
    if value and source_name != "mid":
        raise ValueError(f"{KEY_HOUSEHOLD_SWAP} is on but {KEY_SOURCE} is {source_name!r}: the swap "
                         "evaluates the controls on the MiD seed and runs with the source 'mid' only.")
    return value


def _read_household_universe_config(context) -> HouseholdUniverseSettings:
    """Read the household-universe keys (#659, #927, #938) in ``execute()`` (one-argument ``context.config``; declared in configure)."""
    from braunschweig.popsim import control_spec as _cs

    values = (
        context.config(KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS),
        context.config(KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS),
        context.config(KEY_FAMILY_CONTROLS),
    )
    further_adult_share = context.config(KEY_LONE_PARENT_FURTHER_ADULT_SHARE)
    private_households_only = context.config(KEY_PRIVATE_HOUSEHOLDS_ONLY)
    validate_household_universe_keys(
        *values, _cs.FAMILY_CONTROLS_MODES, further_adult_share, private_households_only)
    return HouseholdUniverseSettings(*values, further_adult_share, private_households_only)


def _add_minor_child_targets(cells: pd.DataFrame, cells_1km_path,
                             further_adult_share: float = LONE_PARENT_FURTHER_ADULT_SHARE_DEFAULT):
    """Add the two minor-child household targets (#659) to the cells; ``(cells, report)``.

    Reads the columns ``minor_child_targets.SQUARE_COLUMNS`` of the prepared 1 km parquet
    (raw names cleaned by ``prepared_cells.clean_col_name``), keeps the squares of the model's
    cells and calls ``minor_child_targets.per_cell_targets`` with the cells' household total
    (``control_spec.HH_TOTAL_CENSUS_COLUMN``, the one the household-size controls partition) and
    their Kreis (from the ARS). Runs after the building-type rescale and the owner limit. A cell
    whose household total is NaN counts 0 households, as in ``mid.build_control_totals``; their
    number is logged and reported (``cells_with_missing_households``). ``further_adult_share``
    (config key ``lone_parent_further_adult_share``, #927) is passed to ``per_cell_targets``.

    Raises:
        FileNotFoundError: the 1 km parquet is missing.
        ValueError: a column of ``SQUARE_COLUMNS`` or a cell column is missing, two raw columns
            of the 1 km file clean to one name (``prepared_cells.read_columns_by_clean_name``),
            and the errors of ``per_cell_targets``.
    Mutates: nothing in place; the cells frame MUST be reassigned.
    """
    from braunschweig.popsim import control_spec as _cs
    from braunschweig.popsim import minor_child_targets as _mct

    path = Path(cells_1km_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"[popsim.stage] {KEY_FAMILY_CONTROLS} is 'minor_child_1km' but the 1 km cell file "
            f"{path} does not exist (config key braunschweig.population.popsim.cells_1km_path).")
    for column in ("ZENSUS1km", mid._ARS_COLUMN, _cs.HH_TOTAL_CENSUS_COLUMN):
        if column not in cells.columns:
            raise ValueError(f"[popsim.stage] the cells frame lacks {column!r}; the minor-child "
                             "targets need the 1 km parent, the ARS and the household total.")
    squares = prepared_cells.read_columns_by_clean_name(path, _mct.SQUARE_COLUMNS)
    squares = squares[squares[_mct.SQUARE_ID_COLUMN].isin(set(cells["ZENSUS1km"]))]

    households = pd.to_numeric(cells[_cs.HH_TOTAL_CENSUS_COLUMN], errors="coerce")
    n_missing = int(households.isna().sum())
    if n_missing:
        logger.info("[popsim.stage] minor-child targets: %d/%d cells without a household total "
                    "count 0 households", n_missing, len(cells))
    work = pd.DataFrame({
        "ZENSUS1km": cells["ZENSUS1km"].to_numpy(),
        folders.GEO_KREIS: derive_geo_kreis_from_ars(cells[mid._ARS_COLUMN]).to_numpy(),
        "_households": households.fillna(0.0).to_numpy(),
    }, index=cells.index)
    targets, report = _mct.per_cell_targets(
        work, squares, parent_col="ZENSUS1km", kreis_col=folders.GEO_KREIS,
        household_total_col="_households", further_adult_share=further_adult_share)
    report = {**report, "squares_in_table": int(len(squares)),
              "cells_with_missing_households": n_missing}
    out = cells.copy()
    for column in (_mct.ONE_ADULT_TARGET, _mct.MULTI_ADULT_TARGET):
        out[column] = targets[column].to_numpy()
    return out, report


def _write_household_universe_report(context, settings: HouseholdUniverseSettings) -> Path:
    """Write the #659 entries ``household_less_cells`` and ``family_controls`` and set the run info."""
    household_less, family = settings.report()
    _update_stage_report(context, HOUSEHOLD_LESS_CELLS_REPORT_KEY, household_less)
    path = _update_stage_report(context, FAMILY_CONTROLS_REPORT_KEY, family)
    context.set_info("popsim_household_less_cells", household_less)
    context.set_info("popsim_family_controls", family)
    totals = household_less["totals"]
    logger.info("[popsim.stage] household universes: move %s, family controls %s; report %s",
                "on" if settings.move_persons else "off", settings.family_controls, path)
    if totals is not None:
        moved = float(totals.get("persons_moved", 0.0))
        left = (float(totals.get("large_cell_persons", 0.0))
                + float(totals.get("persons_in_parents_without_households", 0.0)))
        household_less_persons = moved + left
        rate = moved / household_less_persons if household_less_persons else 0.0
        logger.info(
            "[popsim.stage] household-less cells over %d batches: moved %.0f/%.0f persons "
            "(%.1f%%) from %d cells, left %.0f (%.1f%%: %d large cells, %d stuck cells)",
            len(household_less["batches"]), moved, household_less_persons, 100.0 * rate,
            int(totals.get("donor_cells", 0)), left,
            100.0 * (1.0 - rate) if household_less_persons else 0.0,
            int(totals.get("large_cells", 0)), int(totals.get("stuck_cells", 0)))
    return path


def _json_safe(value):
    """``value`` with every NaN / infinity replaced by ``None`` (strict JSON has no such number)."""
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (float, np.floating)) and not np.isfinite(value):
        return None
    return value


#: Top-level keys of the two vocational degree entries (#927) in ``CENSUS_FILTERED_REPORT_FILE``.
VOCATIONAL_DEGREE_REPORT_KEY = "vocational_degree_resolution"
VOCATIONAL_DEGREE_TARGETS_REPORT_KEY = "vocational_degree_targets"

#: Top-level key of the own-building draw (#927) in ``CENSUS_FILTERED_REPORT_FILE``: the ``report`` of
#: ``own_building_type.assign_own_building_type``.
OWN_BUILDING_TYPE_REPORT_KEY = "own_building_type"


def _update_stage_report(context, key: str, entry) -> Path:
    """Set ``key`` to ``entry`` in ``<context.path()>/CENSUS_FILTERED_REPORT_FILE``, keeping the other keys.

    The stage report is ONE file with one top-level entry per step (``zgb_cell_filter``,
    ``private_households``, ``building_type_rescale``, ``building_type_surroundings`` and
    ``tenure_owner_limited_to_dwellings`` written by
    ``_write_census_filtered_report``, ``kreis_input_consistency`` of #658); each writer replaces only
    its own entries, so the
    order in which they run does not matter. The four writers (``_write_census_filtered_report``,
    ``_write_consistency_report`` and ``_write_work_time_class_seed_report``, key
    ``work_time_class_seed``; ``_write_immobile_participation_report``, key
    ``immobile_participation_correction``) run in every execution, so no entry of an earlier run survives.
    ``household_swap`` is written only while the swap is on, ``ownership_grid_surroundings`` (#927)
    only while the car / bicycle shape is mixed by surroundings, ``own_building_type`` (#927) only while the
    building type controls count the surroundings, and the two ``vocational_degree_*`` entries
    (#927) only while ``seed_resolve_vocational_degree`` is on.
    Written as strict JSON (NaN / infinity become null).
    """
    path = Path(context.path()) / CENSUS_FILTERED_REPORT_FILE
    content = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    content[key] = _json_safe(entry)
    path.write_text(json.dumps(content, indent=2, sort_keys=True, default=str, allow_nan=False),
                    encoding="utf-8")
    return path


def _write_consistency_report(context, consistency: KreisConsistencySettings) -> Path:
    """Write the #658 entry ``kreis_input_consistency`` of the stage report file and set the run info.

    Counts of the Part A steps (#658): per key the value used, the universe apportionment's empty
    parts / regions and dropped target mass, the grid-following changes, the employment level
    bridge and its capped / unchanged parts, and the guard's largest relative difference and rows.
    """
    path = _update_stage_report(context, KREIS_INPUT_CONSISTENCY_REPORT_KEY, consistency.report())
    if consistency.recorder is not None:
        consistency.recorder.log_run_summary()
        # the measured one: the largest difference over all pairs, enforced or not
        context.set_info("popsim_input_consistency_max_rel", consistency.recorder.max_rel_measured)
    logger.info("[popsim.stage] input-consistency report written to %s", path)
    return path


#: Top-level key of the work_time_class seed counts (issue #709, ADR-0219) in the stage report file
#: ``CENSUS_FILTERED_REPORT_FILE``; null when the work_time_class entry is inactive.
WORK_TIME_CLASS_SEED_REPORT_KEY = "work_time_class_seed"


def _write_work_time_class_seed_report(context, seed_persons, active_entries, *,
                                       imputed_time_censored_warn_share: float) -> Path:
    """Write the entry ``work_time_class_seed`` of the stage report file.

    The counts of :func:`mid.participation.derive_work_time_class_seed` from whichever seed loader
    ran (``mid.load_mid_seed`` or ``mid.project_completed_seed``), which carry them on the seed
    persons frame (``attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR]``): real donors without a classified
    stay at the own workplace (they are ``other``) over the real donors, and the stays at the own
    workplace that give no class (censored, unreadable time) over all such stays. Null when the
    entry is inactive (``active_entries`` lacks it: key off or non-MiD source), so no entry of an
    earlier run survives. When the entry IS active the counts must be on the frame: a missing
    count (e.g. a later frame operation dropped ``attrs``) raises, because null would read exactly
    like "off".

    Fallback transparency for the imputed-time censoring (ADR-0219 decision 2, "Known limit (imputed
    times)"): above ``imputed_time_censored_warn_share``
    (``KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE``) of the real donors losing an early, late or
    evening class to it, the counts are logged at warning level; it never raises.
    """
    if not 0.0 <= imputed_time_censored_warn_share <= 1.0:
        raise ValueError(f"{KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE} must lie in [0, 1], got "
                         f"{imputed_time_censored_warn_share!r}")
    counts = seed_persons.attrs.get(mid.participation.WORK_TIME_CLASS_SEED_COUNTS_ATTR)
    if counts is None and any(entry.name == "work_time_class" for entry in active_entries):
        raise ValueError(
            "work_time_class seed counts missing: the work_time_class entry is active but the seed "
            f"persons carry no attrs[{mid.participation.WORK_TIME_CLASS_SEED_COUNTS_ATTR!r}] "
            "(a frame operation between the seed loader and the report dropped them); the report "
            "entry would read null, i.e. like an inactive entry")
    if counts is not None and (counts["share_real_donors_class_censored_by_imputed_time"]
                               > imputed_time_censored_warn_share):
        logger.warning(
            "[popsim.stage] work_time_class seed: %d/%d real donors (%.1f%%) lose an early, late or evening "
            "class because the trip build imputes a time of their legs (%d donors with an imputed leg, by class %s), "
            "above the warn bound %.1f%% (%s); stage A gives them imputed times the control does not steer, so "
            "the realised shift share of the plans can exceed the target (ADR-0219 decision 2, Known limit)",
            counts["n_real_donors_class_censored_by_imputed_time"], counts["n_real_donors"],
            100.0 * counts["share_real_donors_class_censored_by_imputed_time"],
            counts["n_real_donors_with_imputed_time"], counts["class_censored_by_imputed_time"],
            100.0 * imputed_time_censored_warn_share, KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE)
    return _update_stage_report(context, WORK_TIME_CLASS_SEED_REPORT_KEY, counts)


#: Top-level key of the kept immobile participation counts (issue #848) in the stage report file
#: ``CENSUS_FILTERED_REPORT_FILE``.
IMMOBILE_PARTICIPATION_REPORT_KEY = "immobile_participation_correction"


def _write_immobile_participation_report(context, seed_persons, active_entries, *, enabled: bool) -> Path:
    """Write the entry ``immobile_participation_correction`` of the stage report file (issue #848).

    The counts of :func:`mid.participation.correct_immobile_participation` from whichever seed
    loader ran, carried on the seed persons frame (``attrs[IMMOBILE_PARTICIPATION_COUNTS_ATTR]``):
    persons, kept immobile persons, and the positive leisure / escort flags among them before and
    after. With the switch off, or without an active leisure / escort participation control, the
    entry is ``{"enabled": <switch>, "applied": false}``, so no entry of an earlier run survives and
    "off" stays distinguishable from "on with nothing to correct" (``n_kept`` 0). When the correction
    IS expected to have run (switch on and a leisure or escort control active) the counts must be on
    the frame: a missing count (a frame operation dropped ``attrs``) raises, because the fallback
    entry would read exactly like "off".
    """
    counts = seed_persons.attrs.get(mid.participation.IMMOBILE_PARTICIPATION_COUNTS_ATTR)
    expected = enabled and any(
        entry.name in mid.participation.IMMOBILE_CORRECTED_PARTICIPATION_COLUMNS for entry in active_entries)
    if counts is None and expected:
        raise ValueError(
            "immobile participation counts missing: the correction is on and a leisure or escort "
            "participation control is active, but the seed persons carry no "
            f"attrs[{mid.participation.IMMOBILE_PARTICIPATION_COUNTS_ATTR!r}] (a frame operation "
            "between the seed loader and the report dropped them)")
    entry = ({"enabled": True, "applied": True, **counts} if counts is not None
             else {"enabled": bool(enabled), "applied": False})
    return _update_stage_report(context, IMMOBILE_PARTICIPATION_REPORT_KEY, entry)


def _write_consistency_report_without_masking(context, consistency: KreisConsistencySettings) -> None:
    """:func:`_write_consistency_report` while an exception is in flight: a failure is logged as an ERROR.

    Only for the failure path of :func:`_run_with_consistency_report`. The report is a diagnosis
    aid there; its failure must never replace the exception already in flight (e.g. the guard's
    ValueError), so it is logged with its traceback instead of raised.
    """
    try:
        _write_consistency_report(context, consistency)
    except Exception:
        logger.exception("[popsim.stage] the input-consistency report could not be written "
                         "(not raised: another exception is in flight)")


def _run_with_consistency_report(context, consistency: KreisConsistencySettings, run):
    """Call ``run()`` and write the input-consistency report afterwards, on success and on failure.

    Success path: the report is written normally, so a write failure raises (a completed run
    without its report would be an untraceable run). Failure path (e.g. the guard stopped a batch):
    the counts up to the failing batch are the diagnosis, so the report is still written, but a
    write failure is only logged (:func:`_write_consistency_report_without_masking`) and the
    original exception propagates.

    Returns:
        What ``run()`` returns.
    """
    try:
        result = run()
    except BaseException:
        _write_consistency_report_without_masking(context, consistency)
        raise
    _write_consistency_report(context, consistency)
    return result


def _resolve_cell_load_columns(context, controls_source, source_name: str, control_tiers, base_cols,
        employment_grid_on: bool, cells_path, active_entries, fine_teen_age_bands: bool = True,
        ownership_grid_on: bool = False, kreis_batch_apportionment: str = "population",
        tier3_control_names=(), tenure_owner_limited_to_dwellings: bool = False,
        family_controls: str = FAMILY_CONTROLS_DEFAULT,
        building_type_control: str = BUILDING_TYPE_CONTROL_DEFAULT,
        private_households_only: bool = PRIVATE_HOUSEHOLDS_ONLY_DEFAULT):
    """Resolve the column set loaded from the prepared-cells parquet.

    ``family_controls`` (#659): passed to ``build_source_columns`` (the census family-type columns
    are loaded only in the legacy mode).

    ``building_type_control`` (#927): "surroundings" adds the tenure, building and dwelling counts of
    ``controls_builder.surroundings_source_columns``. A cell file without one of them raises
    ``ValueError`` here (the loader would leave the column out without a word); the default adds nothing.

    ``private_households_only`` (#938) adds the persons outside private households
    (``private_households.OUTSIDE_COLUMN``), with the same refusal; off, it adds nothing.

    ``tenure_owner_limited_to_dwellings`` (issue #657): with the key on and a tenure control
    active (``_tenure_control_active``) the rooms-table dwelling column the owner limit reads
    joins the load set; off, the load set is exactly the one of today.

    For catalog-based controls with multi-column census sources (e.g. building_type),
    load the raw source columns from the parquet (union of all census_source tuples)
    rather than the derived control names.  For tier0-only or CSV-based controls,
    source_cols == base_cols == current behaviour -> byte-identical.

    ``active_entries`` is the ACTIVE KREIS attribute-control REGISTRY list (the same one
    ``_derive_kreis_attribute_control_targets`` iterates); it is a REQUIRED argument, not a
    defaulted one, because an omitted list would silently reproduce the very defect this
    parameter exists to close (see the universe block below).

    ``kreis_batch_apportionment="universe"`` (#658, Task A6) adds the single-year age columns of every
    universe of ``controls_builder.apportion_universes(active_entries, tier3_control_names)``
    (``tier3_control_names``: the keys of the Tier-3 controls map before the attribute controls are
    merged in), because the batch share of each universe is summed over exactly those years.

    Returns: ``load_cols`` (rebound by the employment-grid, ownership-grid,
    universe-denominator and income-tilt blocks, so the caller MUST reassign it).
    Mutates: nothing; reads only the parquet SCHEMA when the employment grid or
    ownership grid control is on, the building-type controls count the surroundings or
    ``private_households_only`` is on.
    """
    source_cols_override = build_source_columns(
        controls_source=controls_source,
        seed=source_name,
        tiers=control_tiers,
        fine_teen_age_bands=fine_teen_age_bands,
        family_controls=family_controls,
        building_type_control=building_type_control,
    )
    load_cols = source_cols_override if source_cols_override is not None else base_cols

    # Employment grid control (Task 5): the ten EMPLOYED_{M,F}_{16_29,30_39,40_49,50_59,60plus}_agg
    # targets are COMPUTED per cell (not stored in the parquet), so strip them from the
    # parquet load set and add the single-year {M,F}_AGE_<year> input columns (the age
    # SHAPE denominator, y>=16) that ARE present in the parquet. When OFF, load_cols is
    # untouched (byte-identical).
    # The cleaned parquet column names, read ONCE and shared by both grid branches: the
    # schema is a property of the file, not of the grid asking for it, and each branch
    # opening the file itself parsed the footer of a several-hundred-column file twice in
    # the production state where both grids are on (issue #327). Resolved lazily so an OFF
    # /OFF configuration still touches no parquet.
    _available_cells_columns = None

    def _cells_columns_available():
        nonlocal _available_cells_columns
        if _available_cells_columns is None:
            import pyarrow.parquet as _pq

            _available_cells_columns = [
                prepared_cells.clean_col_name(_n)
                for _n in _pq.ParquetFile(cells_path).schema.names]
        return _available_cells_columns

    if employment_grid_on:
        from braunschweig.popsim import employment_grid as _eg

        load_cols = _eg.select_load_columns(
            load_cols, _cells_columns_available(),
            computed_cols={
                "EMPLOYED_M_16_29_agg", "EMPLOYED_M_30_39_agg", "EMPLOYED_M_40_49_agg",
                "EMPLOYED_M_50_59_agg", "EMPLOYED_M_60plus_agg",
                "EMPLOYED_F_16_29_agg", "EMPLOYED_F_30_39_agg", "EMPLOYED_F_40_49_agg",
                "EMPLOYED_F_50_59_agg", "EMPLOYED_F_60plus_agg",
            },
        )

    # Ownership grid (issue #240): the nine OWN_*_agg targets are COMPUTED per cell (not
    # stored in the parquet), and select_load_columns adds ONLY the Zensus
    # dwelling-composition input columns that exist. It does NOT add the geography or
    # weight inputs -- ZENSUS1km is derived from the 100m id by the loader,
    # RegionalSchlussel_ARS / RegioStaR7 / POP_TOTAL arrive via
    # mid.control_cells._EXTRA_CELL_COLUMNS, and the HH_TOTAL census column is already a
    # tier0 base column (see that function's own docstring). When OFF, load_cols is
    # untouched (byte-identical).
    if ownership_grid_on:
        from braunschweig.popsim import ownership_grid as _og

        load_cols = _og.select_load_columns(load_cols, _cells_columns_available())

    if building_type_control != BUILDING_TYPE_CONTROL_DEFAULT:
        _surroundings_cols = surroundings_source_columns()
        _absent = sorted(set(_surroundings_cols) - set(_cells_columns_available()))
        if _absent:
            raise ValueError(
                f"[popsim.stage] {KEY_BUILDING_TYPE_CONTROL} is {building_type_control!r} but the 100 m cell "
                f"file {cells_path} ({KEY_CELLS}) lacks the column(s) {_absent}; use a cell file with the "
                "building, dwelling and tenure counts.")
        load_cols = list(dict.fromkeys([*load_cols, *_surroundings_cols]))

    if private_households_only:
        from braunschweig.popsim import private_households as _ph

        if _ph.OUTSIDE_COLUMN not in _cells_columns_available():
            raise ValueError(_private_households_file_error(
                cells_path, f"the file has no column {_ph.OUTSIDE_COLUMN}"))
        load_cols = [*load_cols, _ph.OUTSIDE_COLUMN]

    # Participation-universe denominators (Plan B, issue #368): every ACTIVE person-level
    # REGISTRY entry with an age universe partitions the single-year census total of its
    # OWN [min_age, max_age] band (controls_builder.person_total_by_kreis_age_range /
    # _min_age). Those columns are NOT implied by the rendered control frame -- the frame
    # only asks for what PopulationSim balances -- so without this block the load set
    # carries single-year ages only incidentally: 10-19 from the fine teen bands and 16+
    # from the employment grid. education_0_5 then had NO column of its band (the
    # denominator raised, aborting the stage) and education_6_17 silently lost ages 6-9.
    # The bands are derived from the entries themselves, never re-listed, and requested
    # unconditionally: a column truly absent from the parquet must surface as the
    # denominator helper's complete-coverage error (which names the missing years), not be
    # dropped here by an availability filter that would restore the silent shortening.
    _universe_cols = universe_age_census_columns(active_entries)
    if _universe_cols:
        _universe_new = [c for c in _universe_cols if c not in set(load_cols)]
        load_cols = [*load_cols, *_universe_new]
        logger.info(
            "[popsim.stage] participation-universe denominators: %d single-year age "
            "column(s) required by %s, %d added to the parquet load set (%d already "
            "requested by the control frame / employment grid).",
            len(_universe_cols),
            [f"{entry.name} ({lower}-{upper})"
             for entry, lower, upper in age_universe_entries(active_entries)],
            len(_universe_new), len(_universe_cols) - len(_universe_new))

    if kreis_batch_apportionment == "universe":
        _apportion_years = sorted({
            year for lower, upper in controls_builder.apportion_universes(active_entries, tier3_control_names)
            for year in range(int(lower), (controls_builder.SINGLE_YEAR_MAX_AGE if upper is None else int(upper)) + 1)})
        _apportion_cols = [f"{sex}_AGE_{year}" for sex in ("M", "F") for year in _apportion_years]
        _apportion_new = [c for c in _apportion_cols if c not in set(load_cols)]
        load_cols = [*load_cols, *_apportion_new]
        logger.info(
            "[popsim.stage] kreis_batch_apportionment=universe: %d single-year age column(s) of the "
            "apportionment universes, %d added to the parquet load set",
            len(_apportion_cols), len(_apportion_new))
    # Owner limit (issue #657): the rooms-table dwelling count of the cell is a census column
    # no control reads, so it must be requested here, and only when the rule will run. It
    # cannot leak into the merged output: join_cell_attributes takes just the cell id, the ARS
    # and RegioStaR7 from the cells frame.
    if tenure_owner_limited_to_dwellings and _tenure_control_active(
            controls_source, source_name, control_tiers):
        from braunschweig.popsim import control_spec as _cs

        if _cs.OWNER_QUOTE_DWELLING_COLUMN not in set(load_cols):
            load_cols = [*load_cols, _cs.OWNER_QUOTE_DWELLING_COLUMN]

    # Income spatial tilt (issue #136): fetch the tilt cell columns (rent /
    # Eigentuemerquote / HH weight) in this SINGLE read instead of re-scanning
    # the national parquet later. When the tilt is OFF, load_cols is returned
    # unchanged (byte-identical).
    load_cols = tilt_extra_load_columns(
        bool(context.config(KEY_INCOME_TILT)), list(load_cols)
    )
    return load_cols


#: Per municipality what ``private_households_only`` (#938) changed; written into the stage folder while the key
#: is on. Columns: ``private_households.by_municipality``.
RESIDENTS_OUTSIDE_HOUSEHOLDS_FILE = "residents_outside_households_by_municipality.csv"


def _private_households_file_error(cells_path, reason) -> str:
    """The error text of a 100 m cell file that ``private_households_only`` cannot use."""
    return (f"[popsim.stage] {KEY_PRIVATE_HOUSEHOLDS_ONLY} is on but the 100 m cell file {cells_path} ({KEY_CELLS}) "
            f"cannot be used with it: {reason}. Switch it off for a file that holds private residents only.")


def _keep_private_households(context, cells: pd.DataFrame, cells_path, *, enabled: bool):
    """Take the persons outside private households out of the cells (``private_households_only``, #938).

    Runs directly on the cells of the model region, so every later step reads the changed residents and
    household sizes. Rule: ``private_households.to_private_households``.

    Returns: ``(cells, report)``; off, the given cells and ``None``. The cells frame MUST be reassigned.
    Raises: ``ValueError`` naming the cell file when its columns cannot be used.
    Mutates: nothing in place; on, writes ``RESIDENTS_OUTSIDE_HOUSEHOLDS_FILE`` into ``context.path()``.
    """
    if not enabled:
        return cells, None
    from braunschweig.popsim import control_spec as _cs
    from braunschweig.popsim import private_households as _ph

    size_cols = [name for name, _, _ in _cs._TIER1_HH_SIZE_ENTRIES]
    try:
        private, report = _ph.to_private_households(cells, size_cols=size_cols)
    except ValueError as error:
        raise ValueError(_private_households_file_error(cells_path, error)) from error
    path = Path(context.path()) / RESIDENTS_OUTSIDE_HOUSEHOLDS_FILE
    _ph.by_municipality(cells, private, size_cols=size_cols).to_csv(path, index=False)
    logger.info("[popsim.stage] residents outside private households per municipality written to %s", path)
    return private, report


def _add_aggregated_control_columns(cells: pd.DataFrame, controls_source, source_name: str, control_tiers,
        fine_teen_age_bands: bool = True,
        building_type_targets_to_households: bool = False, return_report: bool = False,
        family_controls: str = FAMILY_CONTROLS_DEFAULT,
        building_type_control: str = BUILDING_TYPE_CONTROL_DEFAULT):
    """Derive the multi-column aggregated control columns on the cells frame.

    ``family_controls`` (#659) and ``building_type_control`` (#927): passed to
    ``build_aggregation_map``; the defaults are the legacy set. In "surroundings" mode there is no
    building-type column to derive or rescale here (``_add_surroundings_targets`` follows).

    Derive the multi-column aggregated control columns (e.g. building_type_*).
    For tier0-only: agg_map is empty -> add_aggregated_controls returns cells
    unchanged -> byte-identical.

    ``building_type_targets_to_households`` (config key ``building_type_targets_to_households``,
    issue #647): the derived ``building_type_*`` columns are census DWELLING counts; when True
    they are rescaled per cell to the household total (rule, fallback tiers and log in
    ``braunschweig.popsim.building_type_targets``). The raw dwelling source columns stay
    unchanged. False keeps the dwelling sums byte-identically and logs nothing.

    ``return_report``: also return the count dict of the rescale (the one of
    ``braunschweig.popsim.building_type_targets.rescale_building_type_to_households_with_report``),
    or ``None`` when nothing was rescaled (key off, or no building_type control active).

    Returns: the cells frame with the aggregated control columns (MUST be
    reassigned); with ``return_report`` the tuple ``(cells, rescale_report)``.
    Mutates: nothing in place.
    """
    agg_map = build_aggregation_map(
        controls_source=controls_source,
        seed=source_name,
        tiers=control_tiers,
        fine_teen_age_bands=fine_teen_age_bands,
        family_controls=family_controls,
        building_type_control=building_type_control,
    )
    cells = prepared_cells.add_aggregated_controls(cells, agg_map)
    rescale_report = None
    if building_type_targets_to_households:
        from braunschweig.popsim import building_type_targets as _btt
        from braunschweig.popsim import control_spec as _cs
        from braunschweig.popsim import folders as _folders

        building_type_cols = [
            name for name, _, _ in _cs._TIER2_BUILDING_TYPE_ENTRIES if name in agg_map]
        if not building_type_cols:
            logger.info(
                "[popsim.stage] building_type_targets_to_households is on but no building_type "
                "control is active (tiers %s, building_type_control %s); nothing to rescale.",
                tuple(control_tiers), building_type_control)
            return (cells, None) if return_report else cells
        # The Kreis level of the share fallback comes from the cell ARS, derived on a copy
        # so the cells frame the stage carries on is not widened by an extra column.
        if mid._ARS_COLUMN not in cells.columns:
            raise ValueError(
                "[popsim.stage] building_type_targets_to_households is on but the cells frame "
                f"carries no {mid._ARS_COLUMN!r} column; cannot derive the Kreis shares.")
        work = cells.copy()
        work[_folders.GEO_KREIS] = derive_geo_kreis_from_ars(work[mid._ARS_COLUMN])
        work, rescale_report = _btt.rescale_building_type_to_households_with_report(
            work, building_type_cols)
        cells = cells.copy()
        for column in building_type_cols:
            cells[column] = work[column]
    return (cells, rescale_report) if return_report else cells


def _add_surroundings_targets(cells: pd.DataFrame):
    """Add the six building-type and tenure targets by surroundings (issue #927) to the cells.

    Runs after the owner limit, whose changed tenure counts it takes over, and before the ownership
    grid. Rule, fallback tiers and log: ``braunschweig.popsim.building_type_targets``. The Kreis level
    of the fallback comes from the cell ARS on a copy, so the cells do not gain a Kreis column.

    Returns: ``(cells, report)``; the cells frame MUST be reassigned.
    Mutates: nothing in place.
    """
    from braunschweig.popsim import building_type_targets as _btt

    if mid._ARS_COLUMN not in cells.columns:
        raise ValueError(
            f"[popsim.stage] {KEY_BUILDING_TYPE_CONTROL} counts the surroundings but the cells frame "
            f"carries no {mid._ARS_COLUMN!r} column; cannot derive the Kreis level of the building counts.")
    work = cells.assign(**{folders.GEO_KREIS: derive_geo_kreis_from_ars(cells[mid._ARS_COLUMN])})
    work, report = _btt.add_surroundings_targets(work)
    return cells.assign(**{column: work[column] for column in _btt.SURROUNDINGS_COLUMNS}), report


#: Report file of this stage (written into ``context.path()`` on every run): the counts of the ZGB
#: cell filter, the building-type rescale (#647) and the owner limit (#657), each with its status.
CENSUS_FILTERED_REPORT_FILE = "census_filtered_report.json"


#: ``status`` values of the owner-limit entry of the report file (stable, read by people and scripts).
TENURE_LIMIT_STATUS_DISABLED = "disabled"
TENURE_LIMIT_STATUS_NO_TENURE_CONTROL = "no_tenure_control"
TENURE_LIMIT_STATUS_APPLIED = "applied"

#: ``status`` values of the ``building_type_rescale`` section (``applied`` is shared).
BUILDING_TYPE_STATUS_DISABLED = "disabled"
BUILDING_TYPE_STATUS_NO_CONTROL = "no_building_type_control"


def _tenure_control_inactive_reason(controls_source, source_name: str, control_tiers):
    """Why the tenure (owner / renter) 100 m controls are not active, or ``None`` when they are.

    Only the catalog source knows its controls; with the CSV source the tenure control is
    not detectable here and the owner limit does not run.
    """
    from braunschweig.popsim import control_spec as _cs

    if controls_source != "catalog":
        return (f"controls_source is {controls_source!r}, not 'catalog': the tenure control "
                "is not detectable")
    if "tier2" not in tuple(control_tiers):
        return f"tier2 is not among the control tiers {tuple(control_tiers)}"
    source_columns = set(build_source_columns(
        controls_source=controls_source, seed=source_name, tiers=control_tiers))
    if not all(base in source_columns for base, _ in _cs._TIER2_TENURE_ENTRIES):
        return f"the seed source {source_name!r} has no tenure control"
    return None


def _tenure_control_active(controls_source, source_name: str, control_tiers) -> bool:
    """Whether the active controls include the tenure controls (see ``_tenure_control_inactive_reason``)."""
    return _tenure_control_inactive_reason(controls_source, source_name, control_tiers) is None


def _limit_owner_targets_to_dwellings(cells: pd.DataFrame, controls_source, source_name: str,
        control_tiers, *, enabled: bool, min_households_outside: float):
    """Limit the owner-household targets of each cell to its dwellings (issue #657).

    Runs after ``_add_aggregated_control_columns``. ``enabled`` is the config key
    ``tenure_owner_limited_to_dwellings``; the rule, its fallback counts and its log lines are in
    ``braunschweig.popsim.tenure_targets``. Off, the cells come back unchanged and nothing is
    logged. On without an active tenure control (CSV controls source, or tier2 not among the
    tiers, or a seed source without the control) one INFO line says so and nothing changes.

    Returns: ``(cells, report)``; ``report`` is the rule's count dict, or ``None`` when nothing
    was limited (off, or on without a tenure control). The cells frame MUST be reassigned.
    Mutates: nothing in place.
    """
    if not enabled:
        return cells, None
    reason = _tenure_control_inactive_reason(controls_source, source_name, control_tiers)
    if reason is not None:
        logger.info(
            "[popsim.stage] tenure_owner_limited_to_dwellings is on but no tenure control is "
            "active (%s); nothing limited.", reason)
        return cells, None
    from braunschweig.popsim import control_spec as _cs
    from braunschweig.popsim import tenure_targets as _tenure_targets

    owner_col = next(n for n, _ in _cs._TIER2_TENURE_ENTRIES if n.startswith("Eigentuemer"))
    renter_col = next(n for n, _ in _cs._TIER2_TENURE_ENTRIES if n.startswith("Mieter"))
    return _tenure_targets.limit_owner_households_to_dwellings(
        cells, owner_col=owner_col, renter_col=renter_col,
        household_total_col=_cs.HH_TOTAL_CENSUS_COLUMN,
        dwelling_col=_cs.OWNER_QUOTE_DWELLING_COLUMN,
        min_households_outside=min_households_outside)


def _write_census_filtered_report(context, *, zgb_cell_filter: dict,
        building_type_enabled: bool, building_type_report, enabled: bool,
        min_households_outside: float, report, no_tenure_control_reason: str | None = None,
        surroundings_report=None, private_households_report=None) -> dict:
    """Write ``census_filtered_report.json`` (every step that drops, filters or replaces records).

    The file always has these sections, written on every run:

    * ``zgb_cell_filter``: the cell counts of ``mid.filter_zgb_cells_with_report`` (given).
    * ``private_households`` (#938): ``enabled`` and ``report`` (``private_households_report``, the one of
      ``private_households.to_private_households``, or ``None`` when the cells keep all residents).
    * ``building_type_rescale`` (ADR-0198): ``enabled``, ``status`` (``disabled``, ``applied`` or
      ``no_building_type_control`` for key on without a building_type control) and ``report``
      (``building_type_report``, the count dict of the rescale, or ``None``).
    * ``tenure_owner_limited_to_dwellings`` (ADR-0202): ``report`` is the count dict of
      ``_limit_owner_targets_to_dwellings`` or ``None``, with a ``status`` that tells the three
      cases apart: ``disabled`` (key off), ``no_tenure_control`` (key on, report ``None``;
      ``reason`` says which condition failed, ``no_tenure_control_reason`` is then required) and
      ``applied`` (the rule ran, ``report`` holds its counts).
    * ``building_type_surroundings`` (#927): ``enabled`` and ``report`` (``surroundings_report``, the
      count dict of ``_add_surroundings_targets``, or ``None`` when the controls count own dwellings).

    Returns: the tenure entry, also published with ``set_info``.
    Mutates: writes ``CENSUS_FILTERED_REPORT_FILE`` into ``context.path()``.
    """
    if not building_type_enabled:
        building_type_status = BUILDING_TYPE_STATUS_DISABLED
    elif building_type_report is None:
        building_type_status = BUILDING_TYPE_STATUS_NO_CONTROL
    else:
        building_type_status = TENURE_LIMIT_STATUS_APPLIED
    if not enabled:
        status = TENURE_LIMIT_STATUS_DISABLED
    elif report is None:
        if no_tenure_control_reason is None:
            raise ValueError(
                "[popsim.stage] the owner limit is on and produced no report, but no reason "
                "was given; the report file would not say why nothing was limited")
        status = TENURE_LIMIT_STATUS_NO_TENURE_CONTROL
    else:
        status = TENURE_LIMIT_STATUS_APPLIED
    entry = {
        "enabled": bool(enabled),
        "status": status,
        "reason": no_tenure_control_reason if status == TENURE_LIMIT_STATUS_NO_TENURE_CONTROL
        else None,
        "min_households_outside": float(min_households_outside),
        "report": report,
    }
    sections = {
        "zgb_cell_filter": zgb_cell_filter,
        "private_households": {
            "enabled": private_households_report is not None,
            "report": private_households_report,
        },
        "building_type_rescale": {
            "enabled": bool(building_type_enabled),
            "status": building_type_status,
            "report": building_type_report,
        },
        "building_type_surroundings": {
            "enabled": surroundings_report is not None,
            "report": surroundings_report,
        },
        "tenure_owner_limited_to_dwellings": entry,
    }
    for key, section in sections.items():
        path = _update_stage_report(context, key, section)
    context.set_info("popsim_tenure_owner_limit", entry)
    logger.info("[popsim.stage] tenure owner limit: status %s, %s; report written to %s",
                status,
                "no cells limited" if report is None
                else f"{report['cells_changed']} of {report['cells_seen']} cells limited",
                path)
    return entry


# Columns besides the ARS that ``mid.resolved_kreis_per_cell`` reads (grid keys and the
# population weight of the dominant-Kreis resolution).
_KREIS_RESOLUTION_COLUMNS = ("ZENSUS100m", "ZENSUS1km", "POP_TOTAL_100m_adj")


def _scale_vocational_targets_to_persons_from_15(context, cells: pd.DataFrame, kreis_table, *, enabled: bool):
    """Scale the vocational census columns of the KREIS table to the persons from 15 per Kreis (#927).

    The census table counts another universe and date than the age controls, while the seed with
    ``seed_resolve_vocational_degree`` puts every person from 15 into one of the three controls. Persons:
    the single-year age columns of the cells from ``control_spec.TIER3_PERSON_MIN_AGE`` (loaded for the
    universe apportionment), summed by ``mid.resolved_kreis_per_cell``, the one Kreis per km2 every other
    person target uses. Rule and errors: ``mid.scale_columns_to_persons``; the factors go into the stage
    report.

    Returns: the table (the given object when off); it MUST be reassigned. Mutates: nothing in place.
    """
    if not enabled:
        return kreis_table
    if kreis_table is None:
        raise ValueError(f"[popsim.stage] {KEY_SEED_RESOLVE_VOCATIONAL_DEGREE} is on but the run has no "
                         "Tier-3 KREIS table to scale.")
    from braunschweig.popsim import control_spec as _cs

    persons = controls_builder.person_total_by_kreis_age_range(
        cells, mid.resolved_kreis_per_cell(cells), _cs.TIER3_PERSON_MIN_AGE, controls_builder.SINGLE_YEAR_MAX_AGE)
    table, report = mid.scale_columns_to_persons(kreis_table, _cs.vocational_census_columns(), persons)
    _update_stage_report(context, VOCATIONAL_DEGREE_TARGETS_REPORT_KEY, report)
    return table


def _check_seed_contract(seed_households: pd.DataFrame, seed_persons: pd.DataFrame,
                         controls_df: pd.DataFrame, total_hh_control: str,
                         cells: pd.DataFrame, *, kreis_col: str, mode: str,
                         complete_members: bool, source_name: str,
                         ars_col: str | None = None) -> None:
    """Contract check before PopulationSim (issue #647, G6; rule in ``seed_contract``).

    The configured ``mode`` ("error" | "warn") applies on the complete_members path with the
    MiD source. The legacy path and the ENTD source build their seed differently and always run
    in "warn" mode; one INFO line says so.

    The per-Kreis household totals are grouped by the RESOLVED Kreis
    (``mid.resolved_kreis_per_cell`` on ``ars_col``, the grouping the OWN_* targets are raked
    by) whenever ``ars_col`` is on the cells; only without it is ``kreis_col`` used as given.

    Returns: nothing. Raises ``ValueError`` in "error" mode when the contract is violated.
    Mutates: nothing.
    """
    _seed_contract.validate_mode(mode)
    effective = mode
    if not complete_members or source_name != "mid":
        if mode != "warn":
            logger.info(
                "[popsim.seed_contract] seed_contract_mode %r is not applied on the %s path: "
                "its seed is not resolved by the #647 fills, so the check only warns.",
                mode, "legacy (complete_members off)" if not complete_members
                else f"{source_name} source")
        effective = "warn"
    _seed_contract.check_seed_coverage(
        seed_households, seed_persons, controls_df, total_hh_control, mode=effective)
    # Narrow input: only the columns the totals check reads, plus the Kreis key.
    needed = _seed_contract.household_group_columns(controls_df, total_hh_control)
    missing_key = kreis_col not in cells.columns and (
        ars_col is None or ars_col not in cells.columns)
    if missing_key:
        message = (f"[popsim.seed_contract] cells frame has neither the Kreis column "
                   f"{kreis_col!r} nor the ARS column {ars_col!r}; the per-Kreis household-total "
                   "check cannot run")
        if effective == "error":
            raise ValueError(message)
        logger.warning("%s: skipped (1 of 2 contract checks not run)", message)
        return
    resolve_from_ars = ars_col is not None and ars_col in cells.columns
    if resolve_from_ars:
        # The resolution reads these columns besides the ARS; without them the per-Kreis part
        # cannot run, which must stay advisory in warn mode (same pattern as the skip above).
        absent = [c for c in _KREIS_RESOLUTION_COLUMNS if c not in cells.columns]
        if absent:
            message = (f"[popsim.seed_contract] cells frame lacks the column(s) {absent} that "
                       f"the resolved-Kreis grouping reads besides {ars_col!r}; the per-Kreis "
                       "household-total check cannot run")
            if effective == "error":
                raise ValueError(message)
            logger.warning("%s: skipped (1 of 2 contract checks not run)", message)
            return
    # Absent group columns are skipped and counted inside the check (INFO); an absent
    # household-total column raises there.
    narrow = cells[[c for c in needed if c in cells.columns]].copy()
    if resolve_from_ars:
        # The RESOLVED Kreis (dominant Kreis per 1 km parent), exactly as the ownership-grid
        # injection rakes its targets, so a border cell is checked in the Kreis its targets
        # were raked to. A KREIS column already on the cells (raw ARS[:5], left by the
        # employment grid) is deliberately not used.
        resolved = mid.resolved_kreis_per_cell(cells, ars_col=ars_col)
        narrow[kreis_col] = resolved.to_numpy()
        basis = f"resolved Kreis from {ars_col!r} (dominant Kreis per 1 km parent)"
        # Cells without a resolved Kreis (NaN) are counted and logged inside the check.
    else:
        narrow[kreis_col] = cells[kreis_col].to_numpy()
        basis = f"the cells column {kreis_col!r} as given (no ARS column to resolve)"
    logger.info("[popsim.seed_contract] household totals grouped by %s", basis)
    _seed_contract.check_household_group_totals(
        narrow, controls_df, total_hh_control, kreis_col=kreis_col, mode=effective)


def _read_total_hh_control(settings_path) -> str:
    """The ``total_hh_control`` target name of the PopulationSim settings file."""
    import yaml

    settings = yaml.safe_load(Path(settings_path).read_text(encoding="utf-8"))
    if not isinstance(settings, dict) or "total_hh_control" not in settings:
        raise ValueError(f"[popsim.seed_contract] {settings_path} declares no total_hh_control")
    return str(settings["total_hh_control"])


def _inject_employment_grid_columns(context, cells: pd.DataFrame, employment_grid_on: bool,
                                    student_employment: StudentEmploymentSettings | None = None,
                                    ) -> pd.DataFrame:
    """Inject the ten per-cell employment-grid target columns (Task 5).

    Employment grid control (Task 5): inject the ten per-cell
    EMPLOYED_{M,F}_{16_29,30_39,40_49,50_59,60plus}_agg target columns. The age SHAPE comes from
    the source ``KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE`` names (ADR-0137): by default the local-only
    Zensus 2022 Regionaltabelle reference under data_path, exact per Kreis and sex for every ZGB Kreis
    (zensus_employment_age.load_kreis_sex_age_shares); alternatively the previous Zensus
    2000S-2001 reference (load_age_shares; exact for the kreisfreie Staedte, national fallback for
    the Landkreise, one shape for both sexes). It is rescaled per Kreis x sex x group to the census
    Erwerbstaetige Kreis level (kreis_erwerbsstatus.parquet). The former GENESIS SvB synpp stage
    dependency is no longer used. When OFF, none of this runs -> byte-identical.

    ``student_employment`` (design A2, ADR-0211): when active, the students counted as employed are
    subtracted from the Kreis level of the grid groups 16_29 and 30_39 before the spread over the
    cells, and the lowered levels are recorded on it for the stage report. ``None`` or inactive ->
    today's targets.

    Returns: the cells frame with the ten ``EMPLOYED_*_agg`` columns (MUST be
    reassigned); returned unchanged when the control is off.
    Mutates: nothing in place (the block copies the frame before adding the
    Kreis column); reads the Kreis employment parquet and the committed
    age-share reference CSV.
    """
    if employment_grid_on:
        from braunschweig.popsim import employment_grid as _eg
        from braunschweig.popsim import zensus_employment_age as _za
        from braunschweig.popsim import folders as _folders

        # Census LEVEL: the sex-split Erwerbstaetige Kreis totals. Sourced from the
        # imported cleancensus kreis_erwerbsstatus table (same dir as the Tier-3
        # KREIS controls). Fail fast (Tier-3 style) if the dir is not configured.
        _eg_kreis_dir = context.config(KEY_KREIS_CONTROLS)
        if not _eg_kreis_dir:
            raise ValueError(
                f"{KEY_EMPLOYMENT_GRID} is 'on' but {KEY_KREIS_CONTROLS} is not set; "
                "cannot source the census Erwerbstaetige Kreis levels "
                "(kreis_erwerbsstatus.parquet)."
            )
        _eg_levels_path = os.path.join(_eg_kreis_dir, "kreis_erwerbsstatus.parquet")
        if not os.path.exists(_eg_levels_path):
            raise FileNotFoundError(
                f"employment grid control requires {_eg_levels_path}; import the "
                "cleancensus kreis_erwerbsstatus parquet into the kreis_controls dir."
            )
        _eg_levels = pd.read_parquet(_eg_levels_path)
        _eg_levels["ARS_kreis"] = _eg_levels["ARS_kreis"].astype(str).str.zfill(5)
        _eg_census_levels = _eg_levels[
            ["ARS_kreis", "ERWERBSTAT_KURZ_STP__11_M", "ERWERBSTAT_KURZ_STP__11_W"]
        ].copy()

        # Derive the 5-digit Kreis on the cells frame from the 12-digit ARS column,
        # matching folders.GEO_KREIS = ARS[:5].
        if mid._ARS_COLUMN not in cells.columns:
            raise ValueError(
                f"{KEY_EMPLOYMENT_GRID} is 'on' but the cells frame carries no "
                f"{mid._ARS_COLUMN!r} column; cannot derive the Kreis code."
            )
        cells = cells.copy()
        cells[_folders.GEO_KREIS] = derive_geo_kreis_from_ars(cells[mid._ARS_COLUMN])

        # SHAPE: the age shape per Kreis, from the configured source (ADR-0137). Built once
        # per distinct Kreis on the cells frame.
        _eg_data_path = context.config("data_path")
        _eg_source = str(context.config(KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE)).strip()
        if _eg_source not in EMPLOYMENT_GRID_AGE_SHAPE_SOURCES:
            raise ValueError(
                f"{KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE} must be one of "
                f"{list(EMPLOYMENT_GRID_AGE_SHAPE_SOURCES)}, got {_eg_source!r}."
            )
        _eg_kreise = sorted(cells[_folders.GEO_KREIS].astype(str).unique())
        if "annual_target_year" in _eg_levels:
            _eg_ref = _eg_levels_path
            _eg_age_shares = _eg.annual_shares(_eg_levels)
        elif _eg_source == EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX:
            # Zensus 2022 Regionaltabelle, exact per Kreis AND sex for every ZGB Kreis. A Kreis
            # without its own rows takes Germany's shape; that is a data gap, not a design
            # choice, so it is a WARNING with the Kreise named (no silent fallback).
            _eg_ref = os.path.join(_eg_data_path, "braunschweig/popsim", _za.KREIS_EMPLOYED_BY_AGE_FILE)
            if not os.path.exists(_eg_ref):
                raise FileNotFoundError(
                    f"employment grid control requires the Zensus employed-by-age reference "
                    f"{_eg_ref}; write it with scripts/extract_zensus2022_employed_by_age.py or "
                    f"set {KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE}: "
                    f"{EMPLOYMENT_GRID_AGE_SHAPE_ZENSUS_2000S_2001}."
                )
            _eg_reference = _za.read_kreis_employed_by_age(_eg_ref)
            _eg_age_shares, _eg_methods = {}, {}
            for _eg_kreis in _eg_kreise:
                _eg_age_shares[_eg_kreis], _eg_methods[_eg_kreis] = _za.load_kreis_sex_age_shares(
                    _eg_ref, _eg_kreis, reference=_eg_reference)
            _eg_exact = [k for k in _eg_kreise if _eg_methods[k] == _za.SHAPE_EXACT]
            _eg_fallback = [k for k in _eg_kreise if _eg_methods[k] == _za.SHAPE_NATIONAL]
            (logger.warning if _eg_fallback else logger.info)(
                "[popsim.stage] employment grid age-shape (%s, per sex): %d/%d Kreise exact, "
                "%d fell back to the national shape %s",
                _eg_source, len(_eg_exact), len(_eg_kreise), len(_eg_fallback), _eg_fallback,
            )
        else:
            # The previous source (Zensus 2000S-2001), unchanged: exact for the kreisfreie
            # Staedte, national DE_large_gemeinden shape for the Landkreise.
            _eg_ref = os.path.join(
                _eg_data_path, "braunschweig/popsim/zensus2022_employment_by_age_ref.csv"
            )
            if not os.path.exists(_eg_ref):
                raise FileNotFoundError(
                    f"employment grid control requires the Zensus age-share reference "
                    f"{_eg_ref}; import zensus2022_employment_by_age_ref.csv into "
                    "data/braunschweig/popsim/."
                )
            _eg_age_shares = {k: _za.load_age_shares(_eg_ref, k) for k in _eg_kreise}

            # Fallback observability (CLAUDE.md, no silent fallback): load_age_shares
            # silently substitutes the national "DE_large_gemeinden" shape for a Kreis absent
            # from the reference. The Landkreise fall back BY DESIGN of this source (only the
            # kreisfreie Staedte 03101/02/03 have an exact shape in it), so log the
            # exact-vs-fallback split at info; escalate to warning ONLY if a known-exact
            # kreisfreie Stadt fell back (that signals a broken/renamed reference).
            _eg_ref_regions = set(
                pd.read_csv(_eg_ref, dtype={"region": str})["region"].astype(str).unique()
            )
            _eg_exact = [k for k in _eg_kreise if k in _eg_ref_regions]
            _eg_fallback = [k for k in _eg_kreise if k not in _eg_ref_regions]
            _eg_kreisfrei_exact = {"03101", "03102", "03103"}
            _eg_unexpected = sorted(_eg_kreisfrei_exact.intersection(_eg_fallback))
            _eg_msg = (
                "[popsim.stage] employment grid age-shape: %d/%d Kreise exact, %d used the "
                "national DE_large_gemeinden fallback %s"
            )
            if _eg_unexpected:
                logger.warning(
                    _eg_msg + " -- INCLUDING kreisfreie Stadt/Staedte %s that should be exact; "
                    "check the reference CSV region coding.",
                    len(_eg_exact), len(_eg_kreise), len(_eg_fallback), _eg_fallback, _eg_unexpected,
                )
            else:
                logger.info(
                    _eg_msg + " (Landkreis fallback is by design of this source).",
                    len(_eg_exact), len(_eg_kreise), len(_eg_fallback), _eg_fallback,
                )

        # A2: the lowered Kreis levels are computed ONCE; the same frame is applied to the cells and
        # recorded for the stage report, so the report shows the applied targets by construction.
        _eg_lowered = None
        if student_employment is not None and student_employment.active:
            _eg_lowered = _eg.students_lowered_kreis_levels(
                _eg_census_levels, _eg_age_shares, student_employment.students_employed_by_group,
                _eg_kreise)
            student_employment.record_lowered_levels(_eg_lowered)
        cells = _eg.add_employment_grid_columns(
            cells, _eg_census_levels, _eg_age_shares, kreis_col=_folders.GEO_KREIS,
            lowered_kreis_levels=_eg_lowered,
        )
        logger.info(
            "[popsim.stage] employment grid control ON: injected 10 "
            "EMPLOYED_{M,F}_{16_29,30_39,40_49,50_59,60plus}_agg per-cell targets "
            "(census levels from %s, age shape from %s, %d Kreise).",
            _eg_levels_path, _eg_ref, _eg_census_levels["ARS_kreis"].nunique(),
        )
    return cells


#: Top-level key of the stage report file for the car / bicycle shape by surroundings (#927):
#: 1 km cells with households and how many of them took the area-type marginal. Written only while
#: the ownership grid is on and ``building_type_control`` is "surroundings".
OWNERSHIP_GRID_SURROUNDINGS_REPORT_KEY = "ownership_grid_surroundings"


def _inject_ownership_grid_columns(context, cells: pd.DataFrame, ownership_grid_on: bool,
        active_entry_names, kreise, *, surroundings_on: bool = False) -> pd.DataFrame:
    """Inject the nine OWN_* per-cell ownership target columns (issue #240).

    SHAPE from the committed MiD B1 RS7 x haustyp conditionals, LEVEL raked per Kreis
    to the blended target2026 ownership tables -- loaded via
    kreis_attribute_control.load_kreis_target with
    ``share_tolerance=kreis_attribute_control.TARGET_SHARE_TOLERANCE`` and
    expected_ars5=kreise, EXACTLY like _derive_kreis_attribute_control_targets (the
    committed target2026 rows are 4-decimal rounded; the loader's 1e-6 default
    REJECTS them -- verified on the real files, review finding C2). The per-cell
    Kreis is the pipeline's own resolution (mid.resolved_kreis_per_cell), so the 1km
    columns aggregate exactly to the KREIS anchor counts. When OFF (incl. the
    source!="mid" gate in _read_control_config), nothing runs -> byte-identical.

    ``surroundings_on`` (``building_type_control`` "surroundings", #927): the SHAPE is mixed by
    the household columns by surroundings of ``_add_surroundings_targets`` (which must have run)
    instead of the dwelling composition, and the 1 km cells that take the area-type marginal are
    written to the stage report under ``OWNERSHIP_GRID_SURROUNDINGS_REPORT_KEY``.

    Returns: the cells frame with the nine OWN_*_agg columns (MUST be reassigned);
    returned unchanged when the control is off.
    Mutates: nothing in place (add_ownership_grid_columns copies the frame); reads
    the two committed conditional CSVs and the two committed target2026 CSVs; with
    ``surroundings_on`` writes one entry into the stage report file.
    """
    if not ownership_grid_on:
        return cells
    required = {"number_of_cars", "number_of_bicycles"}
    missing = required - set(active_entry_names)
    if missing:
        # Name the CONFIG KEYS the operator has to flip, not just the internal entry
        # names: the toggle map is the single source for that mapping, so the message
        # cannot drift from the keys the stage actually reads.
        keys = [_KREIS_CONTROL_TOGGLE_KEY[name] for name in sorted(missing)]
        raise ValueError(
            "[popsim.stage] ownership_grid_1km is on but the KREIS entries "
            f"{sorted(missing)} are toggled off; the grid controls reuse their seed "
            "columns and their target2026 anchors. Set "
            f"{keys} to 'on', or set {KEY_OWNERSHIP_GRID} to 'off'.")
    from braunschweig.popsim import kreis_attribute_control as _kac
    from braunschweig.popsim import ownership_grid as _og

    data_path = context.config("data_path")
    _og_by_name = {c.name: c for c in _kac.REGISTRY}
    # kreis_rows_indexed_by_ars5 drops the loader's mandatory region-aggregate row: the
    # rake looks targets up BY KREIS, so a non-Kreis key must not sit in that index.
    _og_targets = {
        entry_name: _kac.kreis_rows_indexed_by_ars5(_kac.load_kreis_target(
            data_path, _og_by_name[entry_name], expected_ars5=kreise,
            share_tolerance=_kac.TARGET_SHARE_TOLERANCE))
        for entry_name in ("number_of_cars", "number_of_bicycles")
    }
    _og_cars_cond, _og_bikes_cond = _og.load_ownership_conditionals(data_path)
    _og_kreis_per_cell = mid.resolved_kreis_per_cell(cells)
    surroundings_cols, surroundings_report = None, {}
    if surroundings_on:
        from braunschweig.popsim import building_type_targets as _btt
        surroundings_cols = (_btt.SURROUNDINGS_ONE_TWO_FAMILY, _btt.SURROUNDINGS_OTHER)
    cells = _og.add_ownership_grid_columns(
        cells, _og_targets["number_of_cars"], _og_targets["number_of_bicycles"],
        _og_cars_cond, _og_bikes_cond, kreis_per_cell=_og_kreis_per_cell,
        surroundings_cols=surroundings_cols, report=surroundings_report)
    if surroundings_on:
        _update_stage_report(context, OWNERSHIP_GRID_SURROUNDINGS_REPORT_KEY, surroundings_report)
    logger.info(
        "[popsim.stage] ownership grid control ON: injected %d OWN_* per-cell targets "
        "(%s) over %d Kreise; SHAPE from the committed MiD RS7 x haustyp conditionals, "
        "LEVEL raked to the target2026 KREIS anchors.",
        len(_og.OWNERSHIP_COLUMNS), ", ".join(_og.OWNERSHIP_COLUMNS),
        _og_kreis_per_cell.nunique())
    return cells


def _build_populationsim_seed(context, source, source_name: str, mid_dir, complete_members: bool,
        seed_day_filter, active_entries, kreis_seed_rng, ebike_seed_column_cfg,
        trip_class_counts_closure: bool = False, forbid_no_diary_sources: bool = False,
        drop_leading_arrive_home_leg: bool = False, keep_overnight_open_ends: bool = False,
        overnight_max_no_answer_share: float = DEFAULT_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE,
        escort_passive_education: bool = False, exclude_rbw_legs: bool = True,
        consistent_immobile_participation: bool = False,
        w_zweck_10_as_leisure: bool = False, escort_passive_from_adult: bool = False,
        passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
        passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
        seed_fill_rng=None, resolve_binary_sex: bool = False,
        resolve_tenure_building_type: bool = False, time_imputation_mode: str | None = None,
        mid_day_placement: str | None = None, leg_repairs: dict | None = None,
        resolve_vocational_degree: bool = False):
    """Build the PopulationSim seed through the active donor source.

    ``time_imputation_mode`` (config key ``braunschweig.population.popsim.time_imputation_mode``) reaches both seed
    loaders, whose work_time_class seed marks the legs the trip build's stage A imputes in that mode.

    ``resolve_binary_sex`` (config key ``seed_resolve_binary_sex``, issue #647) applies to the
    ``complete_members`` branch ONLY: the completed donor persons get their MiD sex codes 3 / 9
    resolved to male/female once (``attributes.resolve_binary_sex``, drawing from
    ``seed_fill_rng``, which is required then), after ``resolve_person_attributes``. The legacy
    branch stays byte-identical. The function default is False so direct callers keep the old
    behaviour; ``execute`` passes the config value (default True).
    ``resolve_tenure_building_type`` (config key ``seed_resolve_tenure_building_type``, issue
    #647) works the same way for the completed donor households
    (``attributes.resolve_tenure_and_building_type``), drawing from ``seed_fill_rng`` AFTER the
    sex resolution.
    ``resolve_vocational_degree`` (config key ``seed_resolve_vocational_degree``, #927): the completed
    donor persons get a degree class from 15 (``attributes.resolve_vocational_degree``), drawing from
    ``seed_fill_rng`` AFTER both resolutions above; its counts go into the stage report. It raises on a
    path without member completion.

    ``trip_class_counts_closure`` / ``forbid_no_diary_sources`` /
    ``drop_leading_arrive_home_leg`` (issues #367 / #365 / #366, plan-structure-fix
    Task 7 and controller ruling R20) are threaded ONLY into the ``complete_members``
    branch below (``mid.project_completed_seed``): the completed-donor persons frame is
    the only one carrying the Task 3 ``src_ends_at_home`` / ``src_n_direct_legs`` /
    ``src_starts_arriving_home`` diary facts the closure derivation requires. The legacy ``mid.load_mid_seed`` branch
    (``complete_members=False``) never receives them, so its ``trip_class`` seed stays
    byte-identical to before Task 7 (all three flags default False inside
    ``mid._derive_trip_class_seed_column``).

    ``escort_passive_education``, ``exclude_rbw_legs``, ``w_zweck_10_as_leisure``,
    ``escort_passive_from_adult``, ``passive_pair_max_gap_minutes`` and
    ``passive_pair_adult_min_age_years`` (the pairing's window in MINUTES and its
    candidate-adult age floor in YEARS)
    (Plan B issue #368 controller ruling R8; issue #373 ADR-0111; issue #372 ADR-0112; the age
    floor by the issue #409 follow-up) are
    threaded into BOTH MiD branches, unlike the three flags above: the participation-universe
    seeds they govern are derived from the MiD Wege table on either path, not from the
    completed-donor diary facts. All six are inert unless a participation(-universe)
    KREIS control is active.

    ``drop_leading_arrive_home_leg`` therefore reaches BOTH branches too, but by two DIFFERENT
    routes and for two different consumers: as itself into ``project_completed_seed`` (where the
    trip_class seed subtracts the dropped leg from a count, ruling R20), and as
    ``education_flag_drop_leading_arrive_home_leg`` into both seed loaders, where -- together
    with ``exclude_rbw_legs`` -- it defines the leg universe the education_flag seed's
    passive-escort pairing runs on (controller ruling C-R12). The legacy branch's trip_class
    seed still never sees it, so that path stays byte-identical.

    Build the PopulationSim seed.
    For source="mid": delegates to mid.load_mid_seed which reads the MiD CSV
    files with MiD column names (H_ID/H_GEW/HP_ALTER/HP_SEX/P_GEW).
    For source="entd": the ENTD donor frames are transformed to MiD column
    schema by EntdSource.build_seed so the downstream (expand, map_demographics)
    runs unchanged; only map_person_attributes is ENTD-specific.
    The completed donor frames (member completion ON) are loaded here, ahead
    of PopulationSim, because the SEED is derived from them; they are reused
    verbatim as the expansion donor tables further below (ONE completion pass
    -> seed and expansion contain the same fillers).

    Returns: ``(completed_donor_households, completed_donor_persons,
    seed_households, seed_persons)``. The first two stay ``None`` on every path
    except member completion, where ``_load_donor_tables`` further down reuses
    them verbatim as the expansion donor tables.
    Mutates: draws from ``kreis_seed_rng`` on the two MiD paths. On the
    member-completion path (default) the draws are, in this order: (1)
    ``_resolve_donor_household_counts`` over EVERY donor household, (2)
    ``attributes.resolve_person_attributes`` over EVERY donor person -- both
    independent of which controls are active (ADR-0192) -- then (3) the seed
    derivations inside ``mid.project_completed_seed`` (trip_class, participation
    and the remaining control columns). So the stream every later consumer sees
    differs from the pre-ADR-0192 one even when no count or person control is
    active. The sex resolution and then the tenure / building-type resolution (when
    on) draw from ``seed_fill_rng`` only. On the
    legacy path the draws stay inside ``mid.load_mid_seed`` (active controls only).
    Also reports the seed completeness rate plus the member-completion counts via
    ``context.set_info``.
    """
    if keep_overnight_open_ends and not (
            complete_members and source_name != "entd" and trip_class_counts_closure):
        # No silent no-op: the flag only acts on the closure-counting completed-donor seed.
        logger.warning(
            "[popsim.stage] keep_overnight_open_ends is ON but the trip_class seed ignores it "
            "(source=%s, complete_members=%s, trip_class_seed_counts_closure=%s): only the "
            "mid completed-donor seed that counts the closed day carries the src_* diary "
            "facts, so on this path the seed adds no closing trip (+1) to any day and the "
            "flag changes nothing in the seed; the plan still keeps the flagged days open.",
            source_name, complete_members, trip_class_counts_closure)
    if resolve_vocational_degree and (source_name == "entd" or not complete_members):
        raise ValueError(f"[popsim.stage] {KEY_SEED_RESOLVE_VOCATIONAL_DEGREE} needs "
                         f"{KEY_COMPLETE_MEMBERS} true and the 'mid' source.")
    completed_donor_households = None
    completed_donor_persons = None
    if source_name == "entd":
        # popsim_open: retrieve the cleaned ENTD frames from the synpp DAG
        # (registered in configure() as alias "hts_donor") and build the seed.
        # context.stage() is idempotent in synpp; retrieving the same alias twice
        # returns the same cached result, so this does not re-run the stage.
        hts_hh_seed, hts_persons_seed, _hts_trips_seed = context.stage("hts_donor")
        seed_households, seed_persons, report = source.build_seed(
            hts_hh_seed, hts_persons_seed
        )
    elif complete_members:
        # popsim_mid with member completion (D3, default ON): the donor build
        # (member completion + weekend-plan match) is produced by the cached
        # braunschweig.popsim.completed_donor stage (ONE pass, shared across runs).
        # The same completed frames feed BOTH the PopulationSim seed (projected
        # here) AND the expansion donor tables below.
        donor = context.stage("completed_donor")
        # Household count attributes (cars / bicycles / e-bike) are resolved ONCE here with
        # the seeded kreis rng; the seed derivation and the assembly of the clones both
        # reuse these columns (audit P3-F1). A copy: the completed_donor cache is untouched.
        completed_donor_households = _resolve_donor_household_counts(
            donor.households, kreis_seed_rng=kreis_seed_rng,
            ebike_seed_column=ebike_seed_column_cfg,
        )
        # Person attributes with imputed codes (employment_status, pt_subscription_type) are
        # resolved ONCE here too, after the household counts (ADR-0192). The donor
        # household's RegioStaR7 conditions the imputation pools (persons carry none).
        completed_donor_persons = attributes.resolve_person_attributes(
            donor.persons, rng=kreis_seed_rng, households=donor.households,
            household_id_col=source.seed_columns().household_id)
        if resolve_binary_sex:
            if seed_fill_rng is None:
                raise ValueError(
                    "[popsim.stage] seed_resolve_binary_sex is on but no seed_fill_rng was "
                    "given (seeded randomness rule: no random process without an explicit seed).")
            # Sex codes 3 / 9 are in no PopulationSim sex control; resolved ONCE per donor
            # person here, so the seed and every clone carry the same value (issue #647).
            completed_donor_persons = attributes.resolve_binary_sex(
                completed_donor_persons, rng=seed_fill_rng,
                sex_col=source.seed_columns().sex)
        if resolve_tenure_building_type:
            if seed_fill_rng is None:
                raise ValueError(
                    "[popsim.stage] seed_resolve_tenure_building_type is on but no "
                    "seed_fill_rng was given (seeded randomness rule: no random process "
                    "without an explicit seed).")
            # Tenure 3 / 9 / 309 and building type 95 are in no PopulationSim control;
            # resolved ONCE per donor household here, from the same fill stream AFTER the
            # sex draws, so the seed and every clone carry the same value (issue #647).
            _cols = source.seed_columns()
            completed_donor_households = attributes.resolve_tenure_and_building_type(
                completed_donor_households, completed_donor_persons, rng=seed_fill_rng,
                household_id_col=_cols.household_id,
                person_household_id_col=_cols.person_household_id,
                age_col=_cols.age, weight_col=_cols.household_weight)
        if resolve_vocational_degree:
            if seed_fill_rng is None:
                raise ValueError(
                    f"[popsim.stage] {KEY_SEED_RESOLVE_VOCATIONAL_DEGREE} is on but no seed_fill_rng was "
                    "given (seeded randomness rule: no random process without an explicit seed).")
            # Same stream, AFTER the draws above: they stay as they are with the key on (#927).
            _cols = source.seed_columns()
            completed_donor_persons, vocational_report = attributes.resolve_vocational_degree(
                completed_donor_persons, completed_donor_households, rng=seed_fill_rng,
                household_id_col=_cols.household_id, age_col=_cols.age, weight_col=_cols.household_weight)
            _update_stage_report(context, VOCATIONAL_DEGREE_REPORT_KEY, vocational_report)
        report = donor.completeness_report
        completion_report = donor.completion_report
        seed_columns = source.seed_columns()
        # project_completed_seed derives hh_type5 (Tier-1 household_type) like
        # load_mid_seed does, so the seed carries it for the household_type control.
        # number_of_cars / number_of_bicycles / has_ebike are derived here too, from
        # the raw H_ANZAUTO / anzpedrad / H_ANZPED columns the completed_donor stage
        # already carries (mid.MID_HOUSEHOLD_ATTR_COLS). has_ebike is fully wired
        # (server-verified 2026-07-08, issue #116 resolved); project_completed_seed
        # only raises if has_ebike is active AND ebike_seed_column_cfg is unset.
        # Kept-open overnight days count +0 in the trip_class seed. The answers are read only
        # when the feature is ON and the seed counts the closed day at all (OFF stays
        # byte-identical); only this path carries the src_* diary facts.
        overnight_flags = (
            overnight_open_end.overnight_trip_flags(overnight_open_end.load_overnight_answers(
                mid_dir, max_no_answer_share=overnight_max_no_answer_share))
            if keep_overnight_open_ends and trip_class_counts_closure else None)
        seed_households, seed_persons = mid.project_completed_seed(
            completed_donor_households, completed_donor_persons, seed_columns,
            kreis_control_entries=active_entries,
            kreis_seed_rng=kreis_seed_rng,
            ebike_seed_column=ebike_seed_column_cfg,
            mid_dir=mid_dir,
            trip_class_counts_closure=trip_class_counts_closure,
            forbid_no_diary_sources=forbid_no_diary_sources,
            drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
            escort_passive_education=escort_passive_education,
            exclude_rbw_legs=exclude_rbw_legs,
            consistent_immobile_participation=consistent_immobile_participation,
            w_zweck_10_as_leisure=w_zweck_10_as_leisure,
            escort_passive_from_adult=escort_passive_from_adult,
            passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
            passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
            education_flag_drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
            time_imputation_mode=time_imputation_mode,
            mid_day_placement=mid_day_placement,
            overnight_flags=overnight_flags,
            leg_repairs=leg_repairs,
        )
        # Surface the build reports on THIS run too (so they are present even when
        # the completed_donor stage was served from cache and its execute did not run).
        context.set_info(
            "member_completion_filled", completion_report.n_households_filled
        )
        context.set_info(
            "member_completion_persons_added", completion_report.n_persons_added
        )
    else:
        # popsim_mid, complete_members=False: reads MiD CSV files directly from
        # mid_dir. This path is byte-identical to all prior versions.
        seed_columns = source.seed_columns()
        seed_households, seed_persons, report = mid.load_mid_seed(
            mid_dir, columns=seed_columns, day_filter_values=seed_day_filter,
            kreis_control_entries=active_entries,
            kreis_seed_rng=kreis_seed_rng,
            ebike_seed_column=ebike_seed_column_cfg,
            escort_passive_education=escort_passive_education,
            exclude_rbw_legs=exclude_rbw_legs,
            consistent_immobile_participation=consistent_immobile_participation,
            w_zweck_10_as_leisure=w_zweck_10_as_leisure,
            escort_passive_from_adult=escort_passive_from_adult,
            passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
            passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
            education_flag_drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
            time_imputation_mode=time_imputation_mode,
            mid_day_placement=mid_day_placement,
            leg_repairs=leg_repairs,
        )
    context.set_info("seed_completeness_rate", report.completeness_rate)
    return (
        completed_donor_households, completed_donor_persons, seed_households,
        seed_persons,
    )


def _resolve_donor_household_counts(
    donor_households: pd.DataFrame, *, kreis_seed_rng, ebike_seed_column: str | None,
) -> pd.DataFrame:
    """Resolve number_of_cars / number_of_bicycles / has_ebike once per donor household.

    Returns: a copy of ``donor_households`` with the three resolved columns; the seed
    projection and the clone assembly both use them verbatim (audit P3-F1, P3-F4).
    Mutates: nothing in place; draws from ``kreis_seed_rng``.
    """
    return attributes.resolve_household_counts(
        donor_households, rng=kreis_seed_rng,
        ebike_col=ebike_seed_column or "H_ANZPED",
    )


def _prepare_batch_runner(context, uv_path, popsimprep_dir, stratify_regiostar: bool):
    """Build the per-batch PopulationSim runner and log the stratification flag.

    Returns: ``run_one`` -- the per-batch subprocess callable.
    Mutates: nothing.
    """
    run_one = batch.make_populationsim_run_one(
        command_prefix=(str(uv_path), "run", "--no-sync", "populationsim"),
        cwd=popsimprep_dir,
        timeout_s=int(context.config(KEY_BATCH_TIMEOUT)),
        cleanup_pipeline_h5=bool(context.config(KEY_CLEANUP_H5)),
    )

    logger.info(
        "[popsim.stage] stratify_regiostar=%s (Phase 4B donor stratification).",
        stratify_regiostar,
    )
    return run_one


#: File the stage writes into ``context.path()`` while a student entry is active (A3, ADR-0211): the
#: targets of the student entries in long form (``student_targets.student_targets_long``), which the
#: population validation reads for its fit report.
STUDENT_TARGETS_FILE = "student_kreis_targets.csv"
#: Top-level key of the A3 entry in the stage report file ``CENSUS_FILTERED_REPORT_FILE``.
STUDENT_TARGETS_REPORT_KEY = "student_kreis_targets"


def _student_level_and_home_areas(context, names, run_kreise):
    """``(level table, {run Kreis: home area})`` of the student entries ``names`` (A3, ADR-0211).

    Reads the level table (``student_level.read_student_level_table``, every cell of ``run_kreise``
    required) and checks the home areas (``KEY_STUDENT_HOME_AREA_KREISE``) against the STUDY region,
    the Kreise of the level table, so a run over fewer Kreise keeps the default areas; every Kreis of
    the run must lie in that region (``student_targets.area_of_kreis_from_home_areas``).

    Raises:
        ValueError: the level table is missing (naming the student switches) or a check fails.
    """
    from braunschweig.popsim import student_level as _sl
    from braunschweig.popsim import student_targets as _st
    data_path = context.config("data_path")
    level_path = Path(data_path) / _sl.STUDENT_LEVEL_TABLE_RELPATH
    if not level_path.is_file():
        # Checked here: the reader's own message names the A2 switch, which may be off.
        switches = sorted({_KREIS_CONTROL_TOGGLE_KEY[name] for name in names})
        raise ValueError(
            f"{', '.join(switches)} 'on' but the student level table {level_path} does not exist. It "
            "is the input of the student entries' counts (ADR-0211); restore the committed file "
            "(scripts/build_student_balance.py writes it) or switch the student entries off.")
    level = _sl.read_student_level_table(data_path, run_kreise)
    region = sorted(set(level.table["code"].astype(str)))
    area_of_kreis = _st.area_of_kreis_from_home_areas(
        context.config(KEY_STUDENT_HOME_AREA_KREISE), region, run_kreise)
    return level, area_of_kreis


def _build_student_kreis_targets(context, student_entries, kreise, *, young_persons, old_persons) -> dict:
    """Build the count tables of the active student entries once per run (A3 of the student design).

    ``kreise`` are the Kreise of the cells; ``young_persons`` / ``old_persons`` the census persons
    aged 18 to 29 / 30 or older per Kreis, the totals the entries' rows partition. Reads the level
    table (``student_level.read_student_level_table``) and the committed SrV shares
    (``student_targets.read_student_shares``), maps each Kreis to its home area
    (``KEY_STUDENT_HOME_AREA_KREISE``, checked against the run's Kreise ``KEY_KREISE``) and calls
    ``student_targets.student_kreis_targets_with_diagnostics``. Writes :data:`STUDENT_TARGETS_FILE`
    and the report entry :data:`STUDENT_TARGETS_REPORT_KEY` (the entries, the student count and the
    rate of (Kreis, quantity) cells that took the SrV value of the region under the Wolfsburg rule
    A21). The categories are those of the ACTIVE entries; when the role variant of the 18-to-29 entry
    is active (ADR-0228) the SrV shares by role and the role mix table
    (``KEY_STUDENT_EDUCATION_ROLE_MIX_PATH``) are read too and the report names both tables and holds
    the persons per role. Returns ``{entry name: table with ARS_kreis + control_columns(entry)}``.

    Raises:
        ValueError: the level table is missing (naming the student switches), a Kreis of the cells
            is not a Kreis of the run, or any check of the readers and the builder fails.
    """
    from braunschweig.popsim import kreis_attribute_control as _kac
    from braunschweig.popsim import student_level as _sl
    from braunschweig.popsim import student_targets as _st
    names = [entry.name for entry in student_entries]
    # The categories of the ACTIVE entries: the role variant of the 18-to-29 entry carries eight
    # (ADR-0228), and the role split is on exactly when that variant is active.
    categories = {entry.name: tuple(label for label, _ in entry.categories) for entry in student_entries}
    role_split = _kac.student_education_role_split(student_entries)
    data_path = context.config("data_path")
    level, area_of_kreis = _student_level_and_home_areas(
        context, names, [str(kreis) for kreis in context.config(KEY_KREISE)])
    outside = [kreis for kreis in kreise if kreis not in area_of_kreis]
    if outside:
        raise ValueError(f"[popsim.stage] cells of Kreis(e) {outside} lie outside the run's Kreise "
                         f"({KEY_KREISE}); the student entries have no home area for them")
    # The level table covers the study region; only the Kreise of the cells get targets.
    counts = _st.student_counts(level)
    counts = counts[counts["ars5"].isin(kreise)].reset_index(drop=True)
    shares = _st.read_student_shares(
        data_path, kreise, home_areas=context.config(KEY_STUDENT_HOME_AREA_KREISE), role_split=role_split,
        role_mix_path=context.config(KEY_STUDENT_EDUCATION_ROLE_MIX_PATH) if role_split else None,
        role_mix_key=KEY_STUDENT_EDUCATION_ROLE_MIX_PATH)
    persons_by_range = {}
    for kreis in kreise:
        persons_by_range[(kreis, _st.AGE_RANGE_YOUNG)] = float(young_persons[kreis])
        persons_by_range[(kreis, _st.AGE_RANGE_OLD)] = float(old_persons[kreis])
    tables, diagnostics = _st.student_kreis_targets_with_diagnostics(
        counts, persons_by_range, shares, {kreis: area_of_kreis[kreis] for kreis in kreise}, names,
        categories)
    path = Path(context.path()) / STUDENT_TARGETS_FILE
    _st.student_targets_long(tables, persons_by_range, categories).to_csv(
        path, index=False, lineterminator="\n")
    students = int(counts["students_count"].sum())
    # The role inputs enter the report only with the role split, so the report of the split off is the
    # report of ADR-0211.
    role_inputs = ({"role_shares_table": _st.ROLE_SHARES_RELPATH,
                    "role_mix_table": str(context.config(KEY_STUDENT_EDUCATION_ROLE_MIX_PATH))}
                   if role_split else {})
    _update_stage_report(context, STUDENT_TARGETS_REPORT_KEY, {
        "entries": names, "level_table": _sl.STUDENT_LEVEL_TABLE_RELPATH, "table": str(path),
        "students_count": students, **role_inputs, **diagnostics})
    logger.info("[popsim.stage] student KREIS entries %s: %d students in %d Kreise (rounded once); "
                "role split %s; targets written to %s", names, students, len(kreise),
                "on (ADR-0228)" if role_split else "off", path)
    return tables


def _derive_kreis_attribute_control_targets(context, cells: pd.DataFrame, active_entries, status_prior_n: float,
        kreis_table, kreis_controls_map, household_control_names: set,
        fine_teen_bands_on: bool = True):
    """Derive the per-Kreis targets of the active KREIS attribute controls.

    KREIS attribute controls (issue #109 + S1c): derive each ACTIVE registered attribute's
    per-Kreis household targets from its committed blended MiD shares x the per-Kreis
    household total (summed cell HH_TOTAL, so the category targets partition EXACTLY the
    household total PopulationSim controls per Kreis -> IPF-consistent). Merge into the KREIS
    control totals + map so run_popsim_mid emits them in control_totals_KREIS.csv. Runs BEFORE
    the config signature below so a control toggle invalidates stale batches. MiD-only
    (active_kreis_entries returns [] for non-MiD sources). With only economic_status active,
    this is byte-identical to the L1 wiring except the target now comes from the blended CSV.

    Returns: ``(kreis_table, kreis_controls_map)`` -- both are REBOUND here
    (the accumulator starts from the Tier-3 pair and merges one table per
    active entry), so the caller MUST reassign both.
    Mutates: ``household_control_names`` IN PLACE -- every household-level
    entry's control names are added to the set the caller passed in (the
    batch apportionment then uses the household share for them, issue #148).
    """
    if active_entries:
        from braunschweig.popsim import kreis_attribute_control as _kac
        from braunschweig.popsim import control_spec as _cs_kac
        _kac_data_path = context.config("data_path")
        _kac_hh_col = _cs_kac.HH_TOTAL_CENSUS_COLUMN
        if _kac_hh_col not in cells.columns:
            raise RuntimeError(
                f"KREIS attribute control is ON but the household-total column {_kac_hh_col!r} is "
                f"absent from the cells frame; cannot derive the per-Kreis targets (no silent fallback).")
        # Align the per-Kreis attribute-control universe with the batch KREIS backbone
        # (issue #147, sub-item 1): partition the household/person targets over the SAME
        # RESOLVED dominant Kreis per 1 km parent that folders.build_kreis_control_totals
        # keys on, not the raw ARS[:5]. NOTE (scientific output change): this reassigns the
        # target attribution of the ~0.1% of cells that sit on a Kreis border and whose
        # 1 km parent is dominated by a neighbouring Kreis; region-wide per-Kreis sums are
        # unchanged (a 1 km parent is atomic to one resolved Kreis).
        _kac_kreis = mid.resolved_kreis_per_cell(cells)
        _kac_hh_by_kreis = cells.groupby(_kac_kreis)[_kac_hh_col].sum().to_dict()
        # Per-Kreis PERSON totals (sum over the 18 age-x-sex 100m band columns) are needed
        # only for PERSON-level entries (e.g. trip_class), so compute them LAZILY the first
        # time such an entry is seen (fail-fast on a missing band column; no silent fallback).
        _kac_persons_by_kreis = None
        # Age-restricted PERSON totals (min_age and/or max_age not None, e.g.
        # employment_status: 14+, or an age-RANGE universe such as an education control,
        # Plan B #368) use the single-year age columns instead
        # (person_total_by_kreis_min_age / person_total_by_kreis_age_range) and are cached
        # PER NORMALISED [lower, upper] band, so two entries sharing a universe reuse one
        # computation while different bands recompute correctly (no cross-entry reuse of
        # the wrong universe -- the #97 universe trap this whole field exists to avoid).
        # The bands come from controls_builder.age_band_by_entry_name, i.e. from the SAME
        # predicate universe_age_census_columns builds the parquet load set from, so this
        # denominator is summed over exactly the years that were loaded; re-deriving the
        # bounds here is how the two drifted apart before (education_6_17 over ages 10-17).
        _kac_age_bands = age_band_by_entry_name(active_entries)
        _kac_persons_by_kreis_age_band: dict = {}

        def _band_total(_band, _open_ended):
            # Both entry points sum the SAME single-year columns over the band; an open-ended
            # band keeps the min_age one so a coverage failure names the function its caller
            # would recognise. Cached per band, so entries sharing a universe (and the student
            # counts below) use one and the same total.
            if _band not in _kac_persons_by_kreis_age_band:
                if _open_ended:
                    _kac_persons_by_kreis_age_band[_band] = person_total_by_kreis_min_age(
                        cells, _kac_kreis, _band[0])
                else:
                    _kac_persons_by_kreis_age_band[_band] = person_total_by_kreis_age_range(
                        cells, _kac_kreis, _band[0], _band[1])
            return _kac_persons_by_kreis_age_band[_band]

        # The crosswalk Kreise the per-Kreis control totals are built over; each active
        # target CSV must cover them (load_kreis_target fail-fasts on a missing Kreis row).
        _kac_expected_ars5 = sorted(_kac_hh_by_kreis)
        # Share tolerance for the committed blended targets: the single canonical value
        # (kreis_attribute_control.TARGET_SHARE_TOLERANCE, which documents WHY the loader's
        # tighter 1e-6 default cannot be used), shared with the 1 km ownership grid.
        _kac_share_tol = _kac.TARGET_SHARE_TOLERANCE
        # The student entries (A3, ADR-0211) take COUNT tables built ONCE here for all of them,
        # so their student labels add up to one rounded student count per Kreis and age range;
        # the persons of their two age ranges are the band totals the loop below partitions.
        _student_entries = [c for c in active_entries if c.name in _kac.STUDENT_ENTRY_NAMES]
        _student_tables = {}
        if _student_entries:
            _student_bands = age_band_by_entry_name(
                [c for c in _kac.REGISTRY
                 if c.name in (_kac.STUDENT_EDUCATION_18_29, _kac.STUDENT_EDUCATION_30PLUS)])
            _student_tables = _build_student_kreis_targets(
                context, _student_entries, _kac_expected_ars5,
                young_persons=_band_total(_student_bands[_kac.STUDENT_EDUCATION_18_29], False),
                old_persons=_band_total(_student_bands[_kac.STUDENT_EDUCATION_30PLUS], True))
        for _ctl in active_entries:
            # economic_status keeps the configurable Dirichlet shrinkage prior (status_prior_n);
            # the S1c blended targets are FINAL (CONSUMER NOTE in the CSV headers) -> prior_n = 0.
            _entry_prior_n = status_prior_n if _ctl.name == "economic_status" else 0.0
            # Per-entry total by level: household entries partition the per-Kreis household
            # total; person entries (e.g. trip_class) partition the per-Kreis PERSON total
            # (sum of the 18 age-x-sex 100m band columns), so the category targets partition
            # EXACTLY the population PopulationSim controls per Kreis -> IPU-consistent.
            # Entries with min_age set (e.g. employment_status: 14+, feature #172 task 4)
            # instead partition the min_age-restricted PERSON total (single-year age
            # columns) -- using the ALL-ages total here would let <min_age persons distort
            # the category counts (the #97 universe trap). Entries that additionally set
            # max_age (an age-RANGE universe, e.g. an education control, Plan B #368)
            # partition the [min_age, max_age] band total instead.
            if _ctl.level == "person":
                _entry_band = _kac_age_bands.get(_ctl.name)
                if _entry_band is not None:
                    _lo, _hi = _entry_band
                    _total_by_kreis = _band_total(
                        _entry_band, getattr(_ctl, "max_age", None) is None)
                    # An open-ended universe is reported as "age>=lower": its upper bound is
                    # the single-year census cap, not a bound the control itself declares.
                    _total_label = (f"persons (age>={_lo})"
                                    if getattr(_ctl, "max_age", None) is None
                                    else f"persons (age {_lo}-{_hi})")
                else:
                    if _kac_persons_by_kreis is None:
                        _kac_persons_by_kreis = person_total_by_kreis(
                            cells, _kac_kreis, fine_teen_age_bands=fine_teen_bands_on)
                    _total_by_kreis = _kac_persons_by_kreis
                    _total_label = "persons"
            else:
                _total_by_kreis = _kac_hh_by_kreis
                _total_label = "households"
            if _ctl.name in _student_tables:
                # Counts built above from the level table; each row sums to the rounded
                # persons of the entry's age range (_total_by_kreis).
                _tbl = _student_tables[_ctl.name]
            else:
                _tgt = _kac.load_kreis_target(
                    _kac_data_path, _ctl, expected_ars5=_kac_expected_ars5,
                    share_tolerance=_kac_share_tol)
                _tbl = _kac.attribute_kreis_count_table(
                    _ctl, _tgt, _total_by_kreis, prior_n=_entry_prior_n)
            _map = _kreis_controls_map(_cs_kac.attribute_kreis_controls([_ctl]))
            # Household-level entries (economic_status, number_of_cars, number_of_bicycles,
            # has_ebike) are apportioned across batches by the household share (issue #148);
            # person-level entries (e.g. trip_class) keep the population share.
            if _ctl.level == "household":
                household_control_names.update(_map.keys())
            logger.info(
                "[popsim.stage] KREIS attribute control ON: %s (%s, %s-level), %d Kreise, "
                "prior_n=%.1f, total %s=%d", _ctl.name, _ctl.tier, _ctl.level, len(_tbl),
                _entry_prior_n, _total_label, int(sum(_total_by_kreis.values())))
            if kreis_table is None:
                kreis_table = _tbl
                kreis_controls_map = dict(_map)
            else:
                kreis_table = kreis_table.merge(
                    _tbl, on="ARS_kreis", how="left", validate="one_to_one")
                kreis_controls_map = {**kreis_controls_map, **_map}
                # Fail-fast: every Kreis the run actually uses (_kac_expected_ars5 = the
                # cells' Kreise, which is exactly what build_kreis_control_totals looks up
                # via the crosswalk) must carry a non-NaN target for this control after the
                # LEFT merge (no silently under-constrained control). We mask to those
                # Kreise defensively: the tier3 kreis-control table is now restricted to the
                # run's Kreise at load time (issue #147), so national reference rows no longer
                # enter the accumulator, but masking keeps the guard correct even if a future
                # caller reintroduces out-of-scope rows (whose NaN would be harmless -- they
                # are never looked up downstream).
                _new_cols = list(_kac.control_columns(_ctl))
                _relevant = kreis_table["ARS_kreis"].astype(str).isin(_kac_expected_ars5)
                _relevant_na = _relevant & kreis_table[_new_cols].isna().any(axis=1)
                if _relevant_na.any():
                    _bad = kreis_table.loc[_relevant_na, "ARS_kreis"].tolist()
                    raise RuntimeError(
                        f"KREIS attribute control merge left NaN targets for {_ctl.name} at "
                        f"ARS_kreis {_bad} (missing from this control's target; refusing to "
                        f"under-constrain a Kreis the run synthesises).")
    return kreis_table, kreis_controls_map


def _purge_stale_batches_for_changed_config(controls_df: pd.DataFrame, settings_path, max_cells: int,
        stratify_regiostar: bool, source_name: str, employment_grid_on: bool,
        kreis_controls_map, seed_day_filter, seed_households: pd.DataFrame,
        seed_persons: pd.DataFrame, kreis_table, active_entries,
        status_prior_n: float, work_dir, populationsim_version: str,
        populationsim_commit: str, populationsim_lock_hash: str, settings_overrides,
        integerizer_seed_base, kreis_consistency=None, household_universes=None) -> None:
    """Purge work-dir batch folders whose batch inputs changed since the last run.

    Purge stale batch folders if the popsim config/control set changed since the last
    run that used this work_dir (the work_dir persists outside synpp's stage cache, so
    a config change would otherwise leave old completion markers that the batch runner
    skips -> stale-config population for those cells). The signature covers the control
    set, the PopulationSim settings, the batching/stratification, the donor source, the
    KREIS controls, the seed-day filter and the content of the seed and Kreis-target
    frames. It does not cover the per-cell control targets: whether one batch's output
    still belongs to its inputs is decided afterwards, per batch, by
    ``braunschweig.popsim.batch.reconcile_batch_outputs`` (ADR-0193).

    Returns: nothing.
    Mutates: DELETES stale ``batch_*`` folders under ``work_dir`` and rewrites
    the config-signature file there.
    """
    _config_signature = compute_batch_config_signature(
        controls_df=controls_df,
        settings_text=Path(settings_path).read_text(encoding="utf-8"),
        max_cells=max_cells,
        stratify_regiostar=stratify_regiostar,
        source_name=source_name,
        employment_grid_on=employment_grid_on,
        kreis_controls_map=kreis_controls_map,
        seed_day_filter=seed_day_filter,
        seed_households=seed_households,
        seed_persons=seed_persons,
        kreis_table=kreis_table,
        active_entries=active_entries,
        status_prior_n=status_prior_n,
        populationsim_version=populationsim_version,
        populationsim_commit=populationsim_commit,
        populationsim_lock_hash=populationsim_lock_hash,
        settings_overrides=settings_overrides,
        integerizer_seed_base=integerizer_seed_base,
        kreis_consistency=kreis_consistency,
        household_universes=household_universes,
    )
    purge_stale_batches_on_config_change(work_dir, _config_signature)


def _read_integerizer_settings(context):
    """Read and validate the tracked PopulationSim integerizer options.

    Returns: ``(settings_overrides, integerizer_seed_base)``. ``settings_overrides`` is
    the dict of PopulationSim settings appended to every batch ``settings.yaml``
    (``folders.populationsim_overrides_from_config``); ``integerizer_seed_base`` is the
    pipeline ``random_seed`` when the draw is on (each batch then gets its own
    ``INTEGERIZER_RANDOM_SEED``) and ``None`` when it is off. Meaning of the keys:
    ``config_keys.KEY_INTEGERIZER_DRAW`` and its neighbours.
    Raises: ``ValueError`` for an invalid value.
    """
    overrides = folders.populationsim_overrides_from_config(
        keep_fractional_sample_weights=context.config(KEY_KEEP_FRACTIONAL_SAMPLE_WEIGHTS),
        integerizer_draw=context.config(KEY_INTEGERIZER_DRAW),
        integerizer_timeout_s=context.config(KEY_INTEGERIZER_TIMEOUT_S),
        integerizer_rounding=context.config(KEY_INTEGERIZER_ROUNDING),
        enforce_household_margins=context.config(KEY_ENFORCE_HOUSEHOLD_MARGINS),
        integerizer_penalty_floor=context.config(KEY_INTEGERIZER_PENALTY_FLOOR),
        integerizer_penalty_cap=context.config(KEY_INTEGERIZER_PENALTY_CAP),
        integerizer_parent_total_factor=context.config(KEY_INTEGERIZER_PARENT_TOTAL_FACTOR),
        integerizer_conserve_penalty=context.config(KEY_INTEGERIZER_CONSERVE_PENALTY),
        integerizer_controlled_method=context.config(KEY_INTEGERIZER_CONTROLLED_METHOD),
        integerizer_search_max_sweeps=context.config(KEY_INTEGERIZER_SEARCH_MAX_SWEEPS),
        integerizer_search_shortlist=context.config(KEY_INTEGERIZER_SEARCH_SHORTLIST),
        store_positive_weight_rows_only=context.config(KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY),
        fast_paths=context.config(KEY_FAST_PATHS))
    draw_on = overrides[folders.INTEGERIZER_DRAW_SETTING] != "off"
    seed_base = int(context.config("random_seed")) if draw_on else None
    return overrides, seed_base


def _batch_settings_yaml(context, settings_path, settings_overrides) -> str:
    """Return the PopulationSim settings text written into every batch folder.

    Reads the settings file (``KEY_SETTINGS``), applies the
    ``braunschweig.population.popsim.write_data_dictionary`` switch
    (meaning: ``config_keys.KEY_WRITE_DATA_DICTIONARY``) and appends the tracked
    ``settings_overrides`` (``_read_integerizer_settings``). The stage-level config
    signature (``_purge_stale_batches_for_changed_config``) hashes the raw file plus the
    overrides and the seed base; the per-batch input fingerprint hashes this resolved
    text plus the per-batch seed line.
    """
    return folders.resolve_batch_settings_yaml(
        Path(settings_path).read_text(encoding="utf-8"),
        bool(context.config(KEY_WRITE_DATA_DICTIONARY)),
        settings_overrides)


class AssembleBatchesOnlyStop(RuntimeError):
    """Raised by the smoke mode ``assemble_batches_only`` (ADR-0211) instead of running PopulationSim.

    It is the intended end of such a run, not a failure of the stage: the batch folders, the
    input-consistency table, the stage report and ``student_kreis_targets.csv`` are written, and no
    stage output is cached.
    """


def _assemble_batches_only_run_one(work_dir):
    """Build the ``run_one`` that replaces PopulationSim in the smoke mode: it only raises the stop."""
    def run_one(folder):
        raise AssembleBatchesOnlyStop(
            f"assemble_batches_only is on (smoke mode, ADR-0211): the batch folders are written "
            f"under {work_dir} (first folder: {folder}) and PopulationSim was not run; the stage "
            f"stops here, so synpp caches no output. Run one batch from these folders by hand.")
    return run_one


def _run_populationsim_batches(context, cells: pd.DataFrame, base_cols, controls_df: pd.DataFrame,
        seed_households: pd.DataFrame, seed_persons: pd.DataFrame, work_dir,
        settings_path, logging_path, max_cells: int, run_one, num_workers: int,
        source, stratify_regiostar: bool, kreis_table, kreis_controls_map,
        household_control_names: set, settings_overrides, integerizer_seed_base,
        consistency=None, household_less_kwargs=None, own_work_weekday_factors=None, follow_cols=None):
    """Run PopulationSim per 1 km batch and merge the expanded households.

    ``consistency`` (#658, Task A6): a ``KreisConsistencySettings`` with its recorder; ``None``
    keeps the legacy call (nothing measured, the population share, no following, survey level).
    ``household_less_kwargs`` (#659): ``HouseholdUniverseSettings.run_popsim_mid_kwargs``; ``None``
    or ``{}`` keeps the plain control build.
    ``follow_cols`` (#927): the controls whose integer target follows a source column
    (``building_type_targets.surroundings_follow_columns``); ``None`` or ``{}`` keeps the plain build.

    Returns: ``merge_report`` (its ``combined`` frame is the merged expanded
    household table).
    Mutates: writes the per-batch PopulationSim folders under ``work_dir`` and
    reports the merge counts via ``context.set_info``.
    """
    merge_report = mid.run_popsim_mid(
        cells, base_cols, controls_df, seed_households, seed_persons,
        work_dir=Path(work_dir),
        settings_yaml=_batch_settings_yaml(context, settings_path, settings_overrides),
        integerizer_seed_base=integerizer_seed_base,
        logging_yaml=Path(logging_path).read_text(encoding="utf-8"),
        max_cells=max_cells,
        run_one=run_one,
        num_workers=num_workers,
        source=source,
        stratify_regiostar=stratify_regiostar,
        kreis_table=kreis_table,
        kreis_controls_map=kreis_controls_map,
        household_control_names=household_control_names,
        **({} if consistency is None else consistency.run_popsim_mid_kwargs()),
        **(household_less_kwargs or {}),
        **({} if own_work_weekday_factors is None else {"own_work_weekday_factors": own_work_weekday_factors}),
        **({"follow_cols": follow_cols} if follow_cols else {}),
    )
    context.set_info("popsim_n_households", merge_report.n_rows)
    context.set_info("popsim_n_cells", merge_report.n_cells)
    context.set_info("popsim_n_missing_batches", merge_report.n_missing)
    return merge_report


def _log_integerizer_feasibility(context, work_dir) -> None:
    """Aggregate and log the PopulationSim integerizer feasibility.

    Surface the PopulationSim integerizer feasibility (no-silent-fallback): some
    zones return INFEASIBLE and fall back to smart-rounded weights inside
    PopulationSim. That is otherwise buried in the per-batch logs; aggregate and
    log it here (WARNING above INTEGERIZER_INFEASIBLE_WARN_RATE). A high rate is a
    quality signal (control set over-constrained for small cells -- common at low
    sampling rates), not a hard failure: a smart-rounded population is still produced.

    Returns: nothing.
    Mutates: nothing (reads the per-batch PopulationSim logs); reports the
    infeasible rate/count via ``context.set_info``.
    """
    feas = mid.summarize_integerizer_feasibility(work_dir)
    context.set_info("popsim_integerizer_infeasible_rate", feas["infeasible_rate"])
    context.set_info("popsim_integerizer_n_infeasible", feas["n_infeasible"])
    _feas_log = (
        logger.warning
        if feas["infeasible_rate"] > mid.INTEGERIZER_INFEASIBLE_WARN_RATE
        else logger.info
    )
    _feas_log(
        "[popsim.stage] PopulationSim integerizer: %d/%d zones OPTIMAL (%.1f%%), "
        "%d INFEASIBLE -> smart-rounded (%.1f%%), %d simul-retry-failed, across %d "
        "batch log(s). A high INFEASIBLE rate means the control set is "
        "over-constrained for small cells (expected to shrink at higher sampling "
        "rates where cells hold more households).",
        feas["n_optimal"], feas["n_total"],
        100.0 * (1.0 - feas["infeasible_rate"]),
        feas["n_infeasible"], 100.0 * feas["infeasible_rate"],
        feas["n_simul_retry_failed"], feas["n_logs"],
    )


def _load_inkar_income_scale(context):
    """Load the per-Kreis INKAR income scale from the synpp DAG.

    Load the per-Kreis INKAR income scale (registered in configure).
    Used by assembly.build_persons to scale household_income_eur and set
    high_income with the unified numeric rule (>= 5000 EUR) for both sources.
    Hoisted above the cell-attribute join so the placement_income reallocation
    below can also consume it (build_persons still receives it further down).

    Returns: ``inkar_income``.
    Mutates: nothing.
    """
    inkar_income = context.stage("inkar_income")
    return inkar_income


def _join_cell_attributes_onto_merged_output(merge_report, cells: pd.DataFrame) -> pd.DataFrame:
    """Join the per-cell attributes onto the merged PopulationSim output.

    Join the per-cell attributes (12-digit ARS + RegioStaR7 when available)
    from the cells frame back onto the merged PopulationSim output: the ARS
    feeds assembly.derive_zone_ids (commune/departement/iris ids, bug D1) and
    the cell RS7 becomes the spatial stage-B chain-matching key on every
    expanded synthetic person (see join_cell_attributes).

    Returns: ``combined`` -- the merged household table with the per-cell
    attributes joined on.
    Mutates: nothing.
    """
    combined = join_cell_attributes(merge_report.combined, cells)
    return combined


def _swap_households_between_cells(context, merge_report, cells: pd.DataFrame, controls_df: pd.DataFrame,
        seed_households: pd.DataFrame, seed_persons: pd.DataFrame, random_seed: int, num_workers: int,
        *, targets=None):
    """Swap whole households between 100 m cells of the merged output (``household_swap``).

    Returns: ``merge_report`` with the swapped household table; its counts stay valid, because no
    household and no occupied cell is added or lost.
    Mutates: nothing in place; writes the stage report entry ``household_swap`` and the run info.
    Draws from no generator of this stage (the swap seeds its own from ``random_seed``).
    """
    checks = {}
    if targets is not None:
        checks["check_candidate"] = lambda placed: household_counts.check_household_counts(
            context, targets, placed, "after_swap")
    combined, report = household_swap.swap_households(
        merge_report.combined, cells, controls_df, seed_households, seed_persons,
        random_seed=random_seed, num_workers=num_workers, **checks)
    _update_stage_report(context, "household_swap", report)
    context.set_info("popsim_household_swap", report)
    return dataclasses.replace(merge_report, combined=combined)


def _load_donor_tables(context, source, source_name: str, mid_dir, complete_members: bool,
        completed_donor_households, completed_donor_persons,
        passenger_availability_enabled: bool = False, seed_households=None, seed_id_col=None,
        fallback_rng=None, driver_preference_enabled: bool = False):
    """Load the donor attribute tables through the active source adapter.

    For source="mid": MidSource.load_donor reads from mid_dir (byte-identical).
    For source="entd": EntdSource.load_donor receives the frames injected from
    the data.hts.entd.filtered stage (no filesystem read).
    Loaded here, directly above the placement_income reallocation, because that
    block needs the donor income + household size; it has no dependency on the
    cell-attribute join above (donor loading and the join are independent).

    Returns: ``(donor_households, donor_persons)``.
    Mutates: nothing.
    """
    if source_name == "entd":
        # popsim_open: retrieve the cleaned ENTD frames from the synpp DAG
        # (registered in configure as alias "hts_donor") and inject them.
        hts_hh, hts_persons, hts_trips = context.stage("hts_donor")
        donor_households, donor_persons, _donor_trips = source.load_donor(
            mid_dir, injected=(hts_hh, hts_persons, hts_trips)
        )
    elif complete_members:
        # Member completion ON: the completed frames ARE the donor tables.
        # Reloading via source.load_donor would lose the fillers and their
        # source_H_ID / source_P_ID traceability (seed/expansion inconsistency).
        donor_households = completed_donor_households
        donor_persons = completed_donor_persons
        logger.info(
            "[popsim.stage] member completion ON: expansion uses the completed "
            "donor frames (%d households, %d persons incl. fillers).",
            len(donor_households), len(donor_persons),
        )
    else:
        # popsim_mid, complete_members=False (legacy): reads MiD CSV files
        # directly from mid_dir.
        if driver_preference_enabled:
            donor_households, donor_persons, _donor_trips = source.load_donor(
                mid_dir, include_passenger_availability=passenger_availability_enabled,
                include_driver_preference=True,
            )
        elif passenger_availability_enabled:
            donor_households, donor_persons, _donor_trips = source.load_donor(
                mid_dir, include_passenger_availability=True
            )
        else:
            donor_households, donor_persons, _donor_trips = source.load_donor(mid_dir)
        # The seed (load_mid_seed) resolved the count columns on its own household frame:
        # carry them onto this separately loaded table so clones keep the value their donor
        # was balanced on (audit P3-F1); counted and logged inside the helper.
        if seed_households is not None:
            donor_households = attributes.carry_seed_household_counts(
                donor_households, seed_households, id_col=seed_id_col or H_ID,
                rng=fallback_rng)
    return donor_households, donor_persons


def _resolve_placement_income_flag(context, source_name: str) -> bool:
    """Resolve whether the placement_income donor reallocation is active.

    --- placement_income (L2, issue #108): signature-preserving donor reallocation --
    Runs BEFORE expansion so every downstream attribute/trip join follows the donor.
    Permutes WHICH donor sits in which Kreis inside exact control-signature groups, so
    every PopulationSim control aggregate and every donor's clone count are preserved
    while the per-Kreis income mean is pushed toward the construct-corrected INKAR
    relativity. MiD-only (needs the hheink_gr1 donor income). OFF -> combined unchanged.

    Returns: ``placement_income_on``.
    Mutates: nothing.
    """
    _placement_flag = bool(context.config(KEY_PLACEMENT_INCOME))
    placement_income_on = _placement_flag and source_name == "mid"
    if _placement_flag and source_name != "mid":
        logger.info("[popsim.stage] placement_income requested but source=%s carries no "
                    "hheink_gr1 donor income; feature inactive for this source.", source_name)
    return placement_income_on


def _expand_donor_households_to_persons(context, combined: pd.DataFrame, donor_households: pd.DataFrame,
        donor_persons: pd.DataFrame, rng, source, source_name: str, inkar_income,
        placement_income_on: bool, *, passenger_availability_enabled: bool = False,
        random_seed: int | None = None):
    """Expand the merged donor households into the full eqasim persons frame.

    pseudonymise=True (MiD): replace raw H_ID/P_ID with sequential surrogates
    (data-protection requirement for the restricted MiD scientific-use licence).
    pseudonymise=False (ENTD): source_* are set directly to the open ENTD ids
    by EntdSource.map_person_attributes; no surrogate mapping is needed.

    Returns: ``(persons, pseudonym_map, pseudonymise, income_path, _pi_path)``.
    The last element is the ``placement_income`` module alias bound by this
    block's function-local import; it is returned (rather than re-imported)
    because the caller's own placement block below still calls
    ``_pi_path.apply_own_income`` on it, and re-importing would add a statement
    the original does not have.
    Mutates: nothing in place; draws from ``rng`` inside
    ``assembly.build_persons`` (the only RNG use in this step) and reports the
    person count via ``context.set_info``.
    """
    pseudonymise = (source_name == "mid")
    # When income_kreis_control is ON it OVERWRITES household_income_eur with a fresh
    # per-Kreis continuous draw further below, so the INKAR midpoint scaling inside
    # build_persons would be redundant -- tell build_persons to skip it (no-op on the
    # final output; see assembly.build_persons skip_inkar_income_scale).
    income_kreis_control_on = bool(context.config(KEY_INCOME_KC))
    _income_tilt_flag = bool(context.config(KEY_INCOME_TILT))
    # placement_income (issue #108) resolves the mutually exclusive income mechanisms
    # into one explicit decision: ON keeps each donor's OWN income and SKIPS both the
    # per-Kreis redraw and the spatial tilt (each override logged inside
    # resolve_income_path); OFF reproduces the legacy booleans (redraw / tilt /
    # skip_inkar_scale) bit-for-bit, so the OFF path is byte-identical to before.
    from braunschweig.popsim import placement_income as _pi_path
    income_path = _pi_path.resolve_income_path(
        placement_income_on, income_kreis_control_on, _income_tilt_flag)
    passenger_kwargs = {}
    if passenger_availability_enabled:
        if random_seed is None:
            raise ValueError(
                "[popsim.stage] passenger availability requires random_seed"
            )
        passenger_kwargs = {
            "passenger_availability_enabled": True,
            "passenger_rng": np.random.RandomState(
                int(random_seed) + _passenger_availability.PASSENGER_AVAILABILITY_RNG_OFFSET
            ),
        }
    persons, pseudonym_map = assembly.build_persons(
        combined, donor_households, donor_persons,
        rng=rng,
        attribute_mapper=source.map_person_attributes,
        pseudonymise=pseudonymise,
        inkar_scale=inkar_income,
        skip_inkar_income_scale=income_path["skip_inkar_scale"],
        **passenger_kwargs,
    )
    context.set_info("popsim_n_persons", len(persons))
    return persons, pseudonym_map, pseudonymise, income_path, _pi_path


def _apply_housing_tenure_parity(context, persons: pd.DataFrame, random_seed: int) -> pd.DataFrame:
    """Apply the enriched-path housing_tenure sampler as a FALLBACK (parity P2).

    housing_tenure parity (P2): main wired the enriched-path tenure sampler
    (braunschweig.synthesis.population.enriched._apply_housing_tenure, categories
    rent/own/other, RNG offset +83947) into the popsim stage. On THIS branch the
    popsim build_persons ALREADY derives ``housing_tenure`` directly from the MiD
    donor flag H_MIETE via attributes.map_housing_tenure (categories
    owner/renter/unknown) -- that donor-derived column is the AUTHORITATIVE tenure
    source consumed by (a) the Tier-2 tenure CONTROL catalog (control_spec, which
    matches owner/renter) and (b) the spatial income tilt below (which routes on
    tenure == "owner" / "renter"). Letting _apply_housing_tenure run
    unconditionally would OVERWRITE owner/renter/unknown with rent/own/other,
    silently turning the income tilt into a no-op (no row would equal "owner"/
    "renter") and changing the control-aligned attribute vocabulary. We therefore
    keep main's mechanism only as a FALLBACK: run it solely when build_persons did
    NOT already provide housing_tenure (e.g. the ENTD path, where H_MIETE is
    absent). When the donor column is present (MiD path) it is preserved verbatim.

    Returns: the persons frame (rebound when the fallback runs, so the caller
    MUST reassign); unchanged on the MiD path, where the donor-derived
    ``housing_tenure`` column is already present.
    Mutates: nothing in place.
    """
    if context.config("synthesise_housing_tenure") and "housing_tenure" not in persons.columns:
        from braunschweig.data.mid.tenure_by_income import (
            load_tenure_by_income_bundesland,
            load_tenure_by_income_raumtyp,
        )
        from braunschweig.synthesis.population.enriched.housing_tenure import _apply_housing_tenure

        data_path = context.config("data_path")
        persons = _apply_housing_tenure(
            persons,
            load_tenure_by_income_bundesland(data_path),
            load_tenure_by_income_raumtyp(data_path),
            context.stage("regiostar_tenure"),
            random_seed,
        )
    return persons


def _add_own_building_type(context, persons: pd.DataFrame, cells: pd.DataFrame, random_seed: int) -> pd.DataFrame:
    """Add the own building of each household (#927), which the home placement uses.

    Only for ``building_type_control`` "surroundings", where ``building_type_3class`` describes the settlement
    block. Rule, fallback tiers and log: ``braunschweig.popsim.own_building_type``. The draw has its own
    generators, so no other draw of this stage moves.

    Returns: the persons frame with ``own_building_type`` (one value per household); MUST be reassigned.
    Mutates: nothing in place; writes ``OWN_BUILDING_TYPE_REPORT_KEY`` into the stage report file.
    """
    from braunschweig.popsim import own_building_type as _own

    missing = [column for column in _own.HOUSEHOLD_COLUMNS if column not in persons.columns]
    if missing:
        raise ValueError(f"[popsim.stage] {KEY_BUILDING_TYPE_CONTROL} counts the surroundings, so the own building "
                         f"of each household is drawn, but the persons frame lacks the column(s) {missing}.")
    households = persons[list(_own.HOUSEHOLD_COLUMNS)].drop_duplicates("household_id")
    types, report = _own.assign_own_building_type(
        households, cells, _own.load_profile(context.config("data_path")), random_seed=random_seed)
    _update_stage_report(context, OWN_BUILDING_TYPE_REPORT_KEY, report)
    by_household = pd.Series(types.to_numpy(), index=households["household_id"])
    return persons.assign(**{_own.OWN_BUILDING_TYPE_COLUMN: persons["household_id"].map(by_household)})


def _apply_kreis_income_control(context, persons: pd.DataFrame, inkar_income, income_path: dict,
        random_seed: int) -> pd.DataFrame:
    """Apply the Kreis-Income-Control redraw (real MiD draw + per-Kreis fit).

    --- Kreis-Income-Control (real MiD draw + max-entropy per-Kreis calibration) ---
    Replaces the build_persons midpoint x INKAR_scale income with a real continuous
    draw reshaped per Kreis to the construct-corrected INKAR target. Runs BEFORE the
    within-Kreis spatial tilt (which is Kreis-mean-preserving and layers on top).

    Returns: the persons frame (rebound when the redraw runs, so the caller
    MUST reassign); unchanged when ``income_path['redraw']`` is False.
    Mutates: sets ``persons.attrs['kreis_income_control_diag']`` in place on
    the rebound frame; draws from the seeded ``random_seed`` stream inside
    ``apply_kreis_income_control``.
    """
    if income_path["redraw"]:
        _kc_data_path = context.config("data_path")
        _kc_scope = [str(p) for p in context.config(KEY_KREISE)]
        _income_tables = {
            "size_bl": load_income_by_size_bundesland(_kc_data_path),
            "size_rt": load_income_by_size_raumtyp(_kc_data_path),
            "status_bl": load_income_by_status_bundesland(_kc_data_path),
            "status_rt": load_income_by_status_raumtyp(_kc_data_path),
        }
        _kreis_stats = kreis_household_stats(
            os.path.join(_kc_data_path,
                         context.config("braunschweig.zensus_households_path")),
            _kc_scope,
        )
        persons, _kc_diag = _kic.apply_kreis_income_control(
            persons,
            inkar_df=inkar_income,
            kreis_stats_df=_kreis_stats,
            income_tables=_income_tables,
            enabled=True,
            method=str(context.config(KEY_INCOME_KC_METHOD)),
            hhsize_correct=bool(context.config(KEY_INCOME_KC_HHSIZE)),
            open_top_pareto=bool(context.config(KEY_INCOME_KC_PARETO)),
            pareto_alpha=float(context.config(KEY_INCOME_KC_PARETO_ALPHA)),
            random_seed=random_seed,
        )
        persons.attrs["kreis_income_control_diag"] = {
            "region_mean": float(_kc_diag["region_mean"]),
            "pmf_fallback_rate": float(_kc_diag["pmf_fallback_rate"]),
            "kreis_realized_mean": {k: float(v) for k, v in _kc_diag["kreis_realized_mean"].items()},
            "kreis_target_factor": {k: float(v) for k, v in _kc_diag["kreis_target_factor"].items()},
            "any_clamped": bool(any(_kc_diag["kreis_clamped"].values())),
        }
        logger.info(
            "[popsim.stage] Kreis-Income-Control applied (method=%s, hhsize_correct=%s); "
            "household_income_eur + label + high_income re-derived from the real draw. "
            "Realized per-Kreis means: %s",
            context.config(KEY_INCOME_KC_METHOD), context.config(KEY_INCOME_KC_HHSIZE),
            persons.attrs["kreis_income_control_diag"]["kreis_realized_mean"],
        )
    return persons


def _apply_spatial_income_tilt(context, persons: pd.DataFrame, cells: pd.DataFrame, income_path: dict) -> pd.DataFrame:
    """Apply the within-Kreis spatial income tilt (Nettokaltmiete GAMMA layer).

    --- Spatial income tilt (Nettokaltmiete GAMMA layer, Task 3) ---------------
    Applies a within-Kreis income redistribution guided by per-cell net cold rent
    (renters) and Eigentümerquote (owners), preserving each Kreis's income mean
    exactly.  Controlled by KEY_INCOME_TILT (default ON per project rule), unless
    placement_income is active -- resolve_income_path then forces income_path["tilt"]
    False (the tilt would rescale the donor's own income). When OFF, the income frame
    is byte-identical.

    Returns: the persons frame (rebound when the tilt is applied, so the caller
    MUST reassign); unchanged when the tilt is off or shielded.
    Mutates: sets ``persons['high_income']`` and
    ``persons.attrs['income_tilt_diag']`` in place on the rebound frame.
    BOTH original ``if income_tilt_enabled`` blocks live in this one step
    deliberately: the first block can DISABLE the tilt mid-section (missing ARS
    column) and binds ``_tilt_cells`` only when enabled, so splitting them
    would need an initialiser statement the original does not have.
    """
    income_tilt_enabled = income_path["tilt"]
    income_tilt_beta = float(context.config(KEY_INCOME_TILT_BETA))
    income_tilt_clip = float(context.config(KEY_INCOME_TILT_CLIP))

    if income_tilt_enabled:
        # NaN income guard: unclassifiable households (MiD map_household_income_eur
        # default=None; ENTD class -1 midpoint=None) may carry NaN household_income_eur.
        # apply_inkar_income_eur preserves these NaNs intentionally (high_income uses
        # .fillna(0.0) but the eur column itself stays NaN for missing income class).
        # We log the count for fallback-transparency (CLAUDE.md no-silent-fallback rule)
        # and rely on maybe_apply_income_tilt to shield NaN-income rows from the tilt.
        n_nan = int(persons["household_income_eur"].isna().sum())
        if n_nan > 0:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: %d/%d persons (%.1f%%) have "
                "NaN household_income_eur (unclassifiable income class); these rows "
                "will be shielded from the spatial tilt (income stays NaN, excluded "
                "from per-Kreis re-normalization).",
                n_nan, len(persons), 100.0 * n_nan / max(len(persons), 1),
            )

        # Build the tilt working frame (rent + eigentuemerquote + HH weight +
        # ARS) from the already-loaded, already-ZGB-filtered cells frame. The
        # tilt columns were fetched by the single load_control_cells read via
        # tilt_extra_load_columns (issue #136) -- no second parquet scan.
        # Columns absent from the parquet are simply absent here; the checks
        # below then warn and fall back to a neutral index / uniform weight.
        _tilt_cells = extract_tilt_cells(cells)

        # Derive 5-digit Kreis ARS from the 12-digit ARS column.
        if _TILT_ARS_COL in _tilt_cells.columns:
            _tilt_cells["_ars5"] = derive_geo_kreis_from_ars(_tilt_cells[_TILT_ARS_COL])
        else:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: ARS column %r absent from "
                "tilt cells; cannot derive Kreis code. Skipping tilt.",
                _TILT_ARS_COL,
            )
            income_tilt_enabled = False

    if income_tilt_enabled:
        _hh_weight_col = _TILT_HH_COL if _TILT_HH_COL in _tilt_cells.columns else None
        if _hh_weight_col is None:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: HH weight column %r absent "
                "from tilt cells; using uniform weight (n_households=1).",
                _TILT_HH_COL,
            )
            _tilt_cells = _tilt_cells.copy()
            _tilt_cells["_hh_weight"] = 1.0
            _hh_weight_col = "_hh_weight"

        # Build a working frame with all needed columns renamed for the index builders.
        _work = _tilt_cells.rename(columns={"_ars5": "ars5"}).copy()

        # Build the renter rent index from the per-cell net cold rent column.
        if _TILT_RENT_COL in _work.columns:
            _work = _ist.build_renter_rent_index(
                _work,
                rent_col=_TILT_RENT_COL,
                kreis_col="ars5",
                weight_col=_hh_weight_col,
                beta=income_tilt_beta,
            )
        else:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: rent column %r absent "
                "from tilt cells; renter_income_index set to 1.0 (neutral).",
                _TILT_RENT_COL,
            )
            _work["renter_income_index"] = 1.0

        # Build the owner income index from the per-cell Eigentümerquote column.
        if _TILT_QUOTE_COL in _work.columns:
            _work = _ist.build_owner_income_index(
                _work,
                quote_col=_TILT_QUOTE_COL,
                kreis_col="ars5",
                weight_col=_hh_weight_col,
                beta=income_tilt_beta,
            )
        else:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: eigentuemerquote column %r absent "
                "from tilt cells; owner_income_index set to 1.0 (neutral).",
                _TILT_QUOTE_COL,
            )
            _work["owner_income_index"] = 1.0

        # The cell_index needs only: ZENSUS100m, ars5, renter_income_index, owner_income_index.
        _cell_index = _work[["ZENSUS100m", "ars5", "renter_income_index", "owner_income_index"]]

        # Determine tenure and cell columns on the persons frame.
        # ZENSUS100m: always present (joined by join_cell_attributes via expand).
        # housing_tenure: present for MiD (map_housing_tenure runs on H_MIETE);
        #   absent on ENTD path (map_housing_tenure skips when H_MIETE absent).
        _PERSONS_CELL_COL = "ZENSUS100m"
        _PERSONS_KREIS_COL = "departement_id"
        _PERSONS_TENURE_COL = "housing_tenure"

        if _PERSONS_CELL_COL not in persons.columns:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: '%s' absent from persons "
                "frame; cannot apply spatial tilt. Skipping.",
                _PERSONS_CELL_COL,
            )
        elif _PERSONS_KREIS_COL not in persons.columns:
            logger.warning(
                "[popsim.stage] income_spatial_tilt: '%s' absent from persons "
                "frame; cannot apply spatial tilt. Skipping.",
                _PERSONS_KREIS_COL,
            )
        elif _PERSONS_TENURE_COL not in persons.columns:
            logger.info(
                "[popsim.stage] income_spatial_tilt: '%s' absent from persons "
                "frame (ENTD path?); skipping spatial tilt (no tenure signal).",
                _PERSONS_TENURE_COL,
            )
        else:
            persons, _tilt_diag = _ist.maybe_apply_income_tilt(
                persons, _cell_index,
                enabled=True,
                cell_col=_PERSONS_CELL_COL,
                kreis_col=_PERSONS_KREIS_COL,
                tenure_col=_PERSONS_TENURE_COL,
                income_col="household_income_eur",
                clip=income_tilt_clip,
                unknown_neutral=True,
            )
            # Update high_income from the tilted income values using the unified rule.
            persons["high_income"] = (
                persons["household_income_eur"].fillna(0.0) >= HIGH_INCOME_THRESHOLD_EUR
            ).astype(bool)
            logger.info(
                "[popsim.stage] income_spatial_tilt applied (beta=%.2f, clip=%.2f); "
                "high_income re-derived from tilted income. "
                "max_effective_dev=%.4f, kreis_mean_preserved=%s.",
                income_tilt_beta, income_tilt_clip,
                _tilt_diag.get("max_effective_dev", float("nan")),
                _tilt_diag.get("kreis_mean_preserved", "n/a"),
            )
            # Attach the tilt diagnostics to the persons frame so they survive pickling
            # in the synpp cache and can be read back by the gate harness without
            # re-running the tilt.  pandas DataFrame.attrs is preserved through pickle.
            # Only scalars and bools are stored (no numpy types) for JSON-safety.
            persons.attrs["income_tilt_diag"] = {
                k: (bool(v) if isinstance(v, (bool, np.bool_)) else float(v))
                for k, v in _tilt_diag.items()
                if v is not None
            }
    return persons


def _add_derived_income_views(persons: pd.DataFrame) -> pd.DataFrame:
    """Add the per-capita and equivalised income views.

    Per-capita income view alongside the per-household household_income_eur.
    Computed on the FINAL income (after Kreis-Income-Control + spatial tilt) so both
    the per-household construct (household_income_eur) and the per-capita construct
    (≈ INKAR income-je-Einwohner ordering) are available downstream.

    Returns: the persons frame with the additive income-view columns (MUST be
    reassigned).
    Mutates: nothing in place.
    """
    if {"household_income_eur", "household_size"}.issubset(persons.columns):
        persons = _kic.add_per_capita_income(persons)

    # Equivalised income view (issue #130): FINAL household_income_eur divided by
    # the OECD-modified consumption_units set in assembly.build_persons. Additive
    # column only -- high_income deliberately keeps the household-level 5000 EUR
    # rule (no traceable per-consumption-unit threshold reference exists; no
    # invented references).
    if {"household_income_eur", "consumption_units"}.issubset(persons.columns):
        persons = _income.add_income_per_consumption_unit(persons)
    return persons


def _write_pseudonym_map(work_dir, pseudonym_map: pd.DataFrame, pseudonymise: bool) -> None:
    """Write the local-only pseudonym map into the work dir.

    Write the local-only pseudonym map for MiD so internal re-linking is possible.
    This file maps each surrogate source_person_id / source_household_id back
    to the raw MiD H_ID / P_ID.  It MUST NOT be committed or published; it
    lives in the pipeline work_dir which is a local-only, gitignored path.
    For ENTD (pseudonymise=False) the map is empty (no surrogates were assigned)
    but is still written for consistency.

    Returns: nothing.
    Mutates: WRITES ``pseudonym_map.csv`` into ``work_dir``.
    """
    pseudonym_map_path = Path(work_dir) / "pseudonym_map.csv"
    pseudonym_map.to_csv(pseudonym_map_path, index=False)
    logger.info(
        "[popsim.stage] Pseudonym map written to %s (%d unique donor persons; "
        "pseudonymise=%s).",
        pseudonym_map_path, len(pseudonym_map), pseudonymise,
    )


def _attach_joint_plausibility_report(persons: pd.DataFrame) -> None:
    """Run the joint (cross-attribute) plausibility invariants on the final frame.

    Joint (cross-attribute) plausibility invariants (issue #133): run LAST so
    every attribute overwrite above (income control, tilt, tenure parity) is
    covered. WARN-only (measure-before-harden, like the minor-employment
    guard); the report is attached to persons.attrs so it survives the synpp
    cache and can feed a validation summary without re-running the stage.

    Returns: nothing.
    Mutates: sets ``persons.attrs['joint_plausibility']`` IN PLACE (the frame
    itself is not rebound, so the caller keeps using its own reference).
    """
    persons.attrs["joint_plausibility"] = _plausibility.check_joint_plausibility(persons)


def _check_income_balance_settings(context, stratified, controls):
    """Check the settings of the income balance by key; return whether the step runs.

    The flag must be a boolean. The two solver limits and the two weights are checked
    only when the step runs (flag on, common MiD seed with district status controls),
    with the rules of ``income_balance.SETTING_RULES``. execute() calls this before any
    batch is written, so an invalid value no longer costs the PopulationSim solve;
    _balance_placement calls it again for direct callers.
    """
    from braunschweig.popsim import income_balance
    enabled = context.config(KEY_INCOME_BALANCE)
    income_balance.check_setting(KEY_INCOME_BALANCE, enabled, "flag")
    if not enabled or stratified or not controls.control_field.str.startswith("economic_status_").any():
        return False
    for key, kind in ((KEY_INCOME_NODE_LIMIT, "limit"), (KEY_INCOME_LP_ITERATIONS, "limit"),
                      (KEY_INCOME_SRV_BAND_STRENGTH, "weight"), (KEY_INCOME_FINE_BAND_STRENGTH, "weight")):
        income_balance.check_setting(key, context.config(key), kind)
    return True


def _balance_placement(context, combined, ars5, diagnostics, seed_households, seed_persons,
                       controls, expected, random_seed, stratified):
    """Refine the L2 assignment without changing any fitted control margin.

    The district placement target mean stays a reported quantity: the refit does not
    enforce it, and ``kreis_target_gap`` records the realised mean minus the target.
    """
    if not _check_income_balance_settings(context, stratified, controls):
        if context.config(KEY_INCOME_BALANCE):
            logger.info("[income_balance] inactive outside the common MiD seed with district status controls")
        return combined, diagnostics
    from braunschweig.popsim import income_balance
    assignment, report = income_balance.balance(
        slots=combined.assign(ars5=ars5), households=seed_households, people=seed_persons,
        controls=controls, expected=expected, targets=diagnostics["kreis_target_mean"],
        data_path=context.config("data_path"), seed=random_seed,
        srv_band_strength=context.config(KEY_INCOME_SRV_BAND_STRENGTH),
        fine_band_strength=context.config(KEY_INCOME_FINE_BAND_STRENGTH),
        node_limit=context.config(KEY_INCOME_NODE_LIMIT),
        maxiter=context.config(KEY_INCOME_LP_ITERATIONS))
    after = {code: values["realized_after_eur"] for code, values in report.items()}
    gap = {code: values["target_gap_eur"] for code, values in report.items()}
    context.set_info("income_balance", report)
    # Share of households whose donor changed (copy gains), not of moved slots.
    context.set_info("income_balance_replaced_share",
                     sum(values["replaced_households"] for values in report.values()) / len(combined))
    return combined.assign(H_ID=assignment), {
        **diagnostics, "kreis_realized_l2": diagnostics["kreis_realized_after"],
        "kreis_realized_after": after, "kreis_target_gap": gap, "income_balance": report}


def execute(context) -> pd.DataFrame:
    """Run popsim_mid and return the merged expanded-household table."""
    (
        cells_path, mid_dir, controls_path, settings_path, logging_path,
        popsimprep_dir, uv_path,
    ) = _read_stage_paths(context)
    # First action: refuse an environment without the configured PopulationSim (G7).
    populationsim_version = context.config(KEY_POPSIM_VERSION)
    tool_report = tool_version.check_populationsim_environment(
        context, uv_path, popsimprep_dir, populationsim_version)
    # Second action: validate the integerizer options and the solver-path gate threshold before
    # any seed is built, so an invalid value costs seconds, not the seed build or, for the gate
    # (which only runs after all batches), the whole batch run (ValueError names the key).
    settings_overrides, integerizer_seed_base = _read_integerizer_settings(context)
    # An older fork ignores controlled rounding: refuse it now, not after all batches.
    folders.require_fork_version_for_controlled_rounding(
        settings_overrides, populationsim_version)
    # An older fork ignores the run-time options silently: refuse them against the configured
    # version now. Both guards index the overrides, so a missing setting is a KeyError.
    folders.require_fork_version_for_run_time_options(settings_overrides, populationsim_version)
    solver_path_gate.validate_error_rate(context.config(KEY_SOLVER_FALLBACK_ERROR_RATE))
    # The settings file must not contradict the tracked options (it is checked
    # again when the batch folders are written); resolving it here makes a conflict cost seconds.
    early_settings_text = _batch_settings_yaml(context, settings_path, settings_overrides)
    enforce_margins = settings_overrides.get(folders.HOUSEHOLD_MARGINS_SETTING, False)
    if enforce_margins:
        tool_version.require_household_margins(
            uv_path, popsimprep_dir, tool_report["commit"], early_settings_text)
    if integerizer_seed_base is not None:
        # Same refusal as per batch (a settings file that sets the seed itself), without the wait.
        folders.with_integerizer_seed(early_settings_text, 0)
    (
        max_cells, num_workers, work_dir, kreise, source_name, stratify_regiostar,
        complete_members,
    ) = _read_batching_and_scope_config(context)
    random_seed, rng, kreis_seed_rng, seed_fill_rng = _create_seeded_rngs(context)

    source = _resolve_source(source_name)
    logger.info("[popsim.stage] active donor source: %s", source.name)
    passenger_availability_requested = bool(
        context.config(KEY_MID_PASSENGER_AVAILABILITY)
    )
    passenger_availability_enabled = (
        passenger_availability_requested and source_name == "mid"
    )
    if passenger_availability_requested and source_name != "mid":
        logger.info(
            "[popsim.stage] mid_passenger_availability requested but source=%s; "
            "feature inactive for this source.", source_name,
        )

    (
        control_tiers, seed_day_filter, controls_source, employment_grid_on,
        ownership_grid_on, active_entries, active_entry_names, status_prior_n,
        ebike_seed_column_cfg, importance_profile, fine_teen_bands_on,
    ) = _read_control_config(context, source_name)
    # The band labels are DERIVED from the constant, never hardcoded: a hardcoded literal
    # here kept announcing the superseded 15/16 edges after the ADR-0088 amendment moved
    # them, which is exactly the misleading instrumentation the fallback-transparency rule
    # exists to prevent (caught live during the 2026-08-19 verification smoke).
    if fine_teen_bands_on:
        from braunschweig.popsim.control_spec import FINE_TEEN_AGE_BANDS as _ftb
        _band_text = "on (" + " / ".join(lbl.replace("_", "-") for lbl, _, _ in _ftb) + ")"
    else:
        _band_text = "off (ten-year 10-19)"
    logger.info("[popsim.stage] fine teen age bands (issue #320): %s", _band_text)
    # Household universes (#659, Part B): read before the control frame, which the
    # family_controls mode shapes.
    household_universes = _read_household_universe_config(context)
    from braunschweig.popsim import control_spec as _cs_building
    building_type_control = context.config(KEY_BUILDING_TYPE_CONTROL)
    validate_building_type_control(building_type_control, _cs_building.BUILDING_TYPE_CONTROL_MODES,
                                   controls_source=controls_source, source_name=source_name)
    surroundings_on = building_type_control == _cs_building.BUILDING_TYPE_CONTROL_SURROUNDINGS
    # Persons from 15 (#927): the vocational controls, their targets, the seed and the consistency pair.
    vocational_from_15 = bool(context.config(KEY_SEED_RESOLVE_VOCATIONAL_DEGREE))
    # The ACTIVE entries, not their names: a substituted variant (the role split of the 18-to-29
    # student education entry, ADR-0228) is rendered with its own categories.
    controls_df, base_cols = _build_control_frame(
        controls_source, controls_path, source_name, control_tiers,
        employment_grid_on, active_entries, importance_profile,
        fine_teen_age_bands=fine_teen_bands_on, ownership_grid_on=ownership_grid_on,
        family_controls=household_universes.family_controls,
        building_type_control=building_type_control,
        vocational_from_15=vocational_from_15,
    )
    kreis_table, kreis_controls_map, household_control_names = _load_tier3_kreis_controls(
        context, control_tiers, controls_source, source_name, kreise,
    )
    consistency = _read_kreis_consistency_config(context)
    # #419 rule b: read and check the weekday factors now, before the cell load and the seed build.
    own_work_weekday_factors = None
    if "own_work_by_status" in active_entry_names and own_work_weekday_split_on(context):
        from braunschweig.popsim import employment_level as _own_work_level  # deferred like the other helpers
        own_work_weekday_factors = _own_work_level.read_own_work_weekday_factors(
            Path(context.config("data_path")) / OWN_WORK_WEEKDAY_FACTORS_RELPATH)
        if own_work_apprentice_weekday_split_on(context):
            own_work_weekday_factors.update(_own_work_level.read_own_work_weekday_factors(
                Path(context.config("data_path")) / OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH,
                statuses=("in_ausbildung",)))
        logger.info("[popsim.stage] Own-workplace weekday split on (#419 rule b): factors %s",
                    own_work_weekday_factors)
    household_swap_on = _household_swap_enabled(context.config(KEY_HOUSEHOLD_SWAP), source_name)
    school_age_on = context.config(KEY_SCHOOL_AGE)
    if not isinstance(school_age_on, bool):
        raise ValueError(f"{KEY_SCHOOL_AGE} must be a boolean")
    if school_age_on:
        if source_name != "mid" or kreis_table is None or consistency.apportionment != "universe":
            raise ValueError(f"{KEY_SCHOOL_AGE} requires MiD, catalog tier3 and universe apportionment")
        extra_controls = school_age.controls()
        kreis_table = school_age.add_targets(kreis_table, context.config("data_path"))
        kreis_controls_map.update(_kreis_controls_map(extra_controls))
        from braunschweig.popsim import control_spec as _cs_school
        extra_frame = _cs_school.render_catalog_csv(extra_controls, source_name)
        controls_df = pd.concat([
            controls_df, _cs_school.apply_importance_profile(extra_frame, importance_profile)
        ], ignore_index=True)
        logger.info("[popsim.stage] School by age: %d controls in %d districts",
                    len(extra_controls), len(kreis_table))
    if household_swap_on:
        # A 100 m control the swap has no rule for stops here, not after all batches.
        household_swap.check_controls(controls_df)
    # Refuse keys this run cannot honour now, before the cell load and the seed build: a KREIS table
    # exists when the Tier-3 KREIS controls are loaded or a KREIS attribute control is active
    # (_derive_kreis_attribute_control_targets merges one table per active entry).
    from braunschweig.popsim.kreis_attribute_control import STUDENT_ENTRY_NAMES as _student_names
    _active_student_names = [name for name in active_entry_names if name in _student_names]
    consistency.require_run_support(
        has_kreis_table=(kreis_table is not None and bool(kreis_controls_map)) or bool(active_entries),
        employment_grid_on=employment_grid_on, student_entry_names=_active_student_names)
    if _active_student_names:
        # The level table and the home areas of the student entries (A3, ADR-0211): a bad value
        # costs seconds here, not the cell load and the seed build before the targets are built.
        _student_level_and_home_areas(
            context, _active_student_names, [str(kreis) for kreis in kreise])
    # Students counted as employed (A2, ADR-0211): refuse an inconsistent switch state and read the
    # level table now, before the cell load and the seed build.
    student_employment = _read_student_employment_config(
        context, employment_grid_on=employment_grid_on, follow_grids=consistency.follow_grids,
        employment_level_source=consistency.employment_level_source, kreise=kreise)
    # The Tier-3 control names BEFORE the attribute controls are merged in: the universe of the
    # Tier-3 person controls (age 15+) is part of the apportionment universes.
    tier3_control_names = list(kreis_controls_map or ())
    tenure_owner_limited = bool(context.config(KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS))
    tenure_min_households_outside = float(
        context.config(KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS))
    load_cols = _resolve_cell_load_columns(
        context, controls_source, source_name, control_tiers, base_cols,
        employment_grid_on, cells_path, active_entries,
        fine_teen_age_bands=fine_teen_bands_on,
        ownership_grid_on=ownership_grid_on,
        kreis_batch_apportionment=consistency.apportionment,
        tier3_control_names=tier3_control_names,
        tenure_owner_limited_to_dwellings=tenure_owner_limited,
        family_controls=household_universes.family_controls,
        building_type_control=building_type_control,
        private_households_only=household_universes.private_households_only,
    )

    cells = mid.load_control_cells(cells_path, load_cols)
    cells, zgb_cell_filter_report = mid.filter_zgb_cells_with_report(cells, kreise)
    # Before every step that reads a resident or household-size column (#938).
    cells, private_households_report = _keep_private_households(
        context, cells, cells_path, enabled=household_universes.private_households_only)
    kreis_table = _scale_vocational_targets_to_persons_from_15(
        context, cells, kreis_table, enabled=vocational_from_15)
    building_type_rescaled = bool(context.config(KEY_BUILDING_TYPE_TARGETS_TO_HOUSEHOLDS))
    cells, building_type_report = _add_aggregated_control_columns(
        cells, controls_source, source_name, control_tiers,
        fine_teen_age_bands=fine_teen_bands_on,
        building_type_targets_to_households=building_type_rescaled,
        return_report=True,
        family_controls=household_universes.family_controls,
        building_type_control=building_type_control,
    )
    cells, tenure_limit_report = _limit_owner_targets_to_dwellings(
        cells, controls_source, source_name, control_tiers,
        enabled=tenure_owner_limited, min_households_outside=tenure_min_households_outside)
    surroundings_report, follow_cols = None, None
    if surroundings_on:
        from braunschweig.popsim import building_type_targets as _btt_surroundings
        cells, surroundings_report = _add_surroundings_targets(cells)
        follow_cols = _btt_surroundings.surroundings_follow_columns(base_cols)
    # Minor-child household targets (#659): on the final household totals, i.e. after the
    # building-type rescale and the owner limit.
    from braunschweig.popsim import control_spec as _cs_family
    if household_universes.family_controls == _cs_family.FAMILY_CONTROLS_MINOR_CHILD_1KM:
        from braunschweig.population.config import KEY_CELLS_1KM
        cells, household_universes.targets_report = _add_minor_child_targets(
            cells, context.config(KEY_CELLS_1KM), household_universes.further_adult_share)
    _write_census_filtered_report(
        context, zgb_cell_filter=zgb_cell_filter_report,
        building_type_enabled=building_type_rescaled, building_type_report=building_type_report,
        enabled=tenure_owner_limited,
        min_households_outside=tenure_min_households_outside, report=tenure_limit_report,
        no_tenure_control_reason=(
            _tenure_control_inactive_reason(controls_source, source_name, control_tiers)
            if tenure_owner_limited else None),
        surroundings_report=surroundings_report, private_households_report=private_households_report)
    cells = _inject_employment_grid_columns(
        context, cells, employment_grid_on, student_employment=student_employment)
    _update_stage_report(context, STUDENT_EMPLOYMENT_REPORT_KEY, student_employment.report())
    cells = _inject_ownership_grid_columns(
        context, cells, ownership_grid_on, active_entry_names, kreise,
        surroundings_on=surroundings_on)

    # trip_class seed closure + no-diary-source guard (issues #367 / #365,
    # plan-structure-fix Task 7): both keys are declared (with defaults) in
    # configure() above; read here with the single-arg execute-context form.
    # forbid_no_diary_sources mirrors diary_plan_match: with diary matching on, the
    # completed_donor build is expected to have remapped every no-diary plan source,
    # so a surviving 803/804 code on a resolved source signals that remap did not run.
    trip_class_counts_closure_on = bool(context.config(KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE))
    diary_plan_match_on = bool(context.config(KEY_DIARY_PLAN_MATCH))
    # The seed must subtract exactly the leading arrive-home leg the trip build drops
    # (controller ruling R20); read from the SAME key trips_stage reads.
    drop_leading_arrive_home_leg_on = bool(context.config(KEY_DROP_LEADING_ARRIVE_HOME_LEG))
    # The education_flag seed must count the SAME W_ZWECK codes as education that the trip
    # build maps to education (Plan B, issue #368); read from the SAME key trips_stage
    # reads, so seed and plan can never disagree.
    escort_passive_education_on = bool(context.config(KEY_ESCORT_PASSIVE_EDUCATION))
    # The seed counts +0 for kept-open overnight days; the SAME key trips_stage reads.
    keep_overnight_open_ends_on = bool(context.config(KEY_KEEP_OVERNIGHT_OPEN_ENDS))
    overnight_max_no_answer_share_cfg = float(
        context.config(KEY_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE))
    # The participation-universe seeds must count exactly the legs the trip build keeps
    # (controller ruling R8); read from the SAME key trips_stage / completed_donor read.
    exclude_rbw_legs_on = bool(context.config(KEY_EXCLUDE_RBW_LEGS))
    # The leisure_participation seed must count the SAME W_ZWECK codes as leisure that the
    # trip build does (issue #373, ADR-0111); read from the SAME key trips_stage reads.
    w_zweck_10_as_leisure_on = bool(context.config(KEY_W_ZWECK_10_AS_LEISURE))
    # The education_flag seed must count exactly the code-13 legs the trip build realises as
    # education (issue #372, ADR-0112); read from the SAME keys trips_stage reads -- including
    # the pairing's adult-age floor (issue #409 follow-up), since a different floor pairs a
    # different set of legs -- so a paired
    # child cannot be seeded "edu" while the plan sends them shopping with the adult.
    escort_passive_from_adult_on = bool(context.config(KEY_ESCORT_PASSIVE_FROM_ADULT))
    passive_pair_max_gap_minutes_cfg = float(context.config(KEY_PASSIVE_PAIR_MAX_GAP_MINUTES))
    passive_pair_adult_min_age_years_cfg = int(
        context.config(KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS))
    (
        completed_donor_households, completed_donor_persons, seed_households,
        seed_persons,
    ) = _build_populationsim_seed(
        context, source, source_name, mid_dir, complete_members, seed_day_filter,
        active_entries, kreis_seed_rng, ebike_seed_column_cfg,
        trip_class_counts_closure=trip_class_counts_closure_on,
        forbid_no_diary_sources=diary_plan_match_on,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg_on,
        keep_overnight_open_ends=keep_overnight_open_ends_on,
        overnight_max_no_answer_share=overnight_max_no_answer_share_cfg,
        escort_passive_education=escort_passive_education_on,
        exclude_rbw_legs=exclude_rbw_legs_on,
        consistent_immobile_participation=bool(context.config(KEY_CONSISTENT_IMMOBILE_PARTICIPATION)),
        w_zweck_10_as_leisure=w_zweck_10_as_leisure_on,
        escort_passive_from_adult=escort_passive_from_adult_on,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes_cfg,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years_cfg,
        seed_fill_rng=seed_fill_rng,
        resolve_binary_sex=bool(context.config(KEY_SEED_RESOLVE_BINARY_SEX)),
        resolve_tenure_building_type=bool(
            context.config(KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE)),
        time_imputation_mode=str(context.config(KEY_TIME_IMPUTATION_MODE)),
        mid_day_placement=str(context.config(KEY_MID_DAY_PLACEMENT)),
        leg_repairs=mid_leg_repair_options(context),
        resolve_vocational_degree=vocational_from_15,
    )
    _write_work_time_class_seed_report(
        context, seed_persons, active_entries,
        imputed_time_censored_warn_share=float(
            context.config(KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE)))
    _write_immobile_participation_report(
        context, seed_persons, active_entries,
        enabled=bool(context.config(KEY_CONSISTENT_IMMOBILE_PARTICIPATION)))
    seed_households = household_universes.seed_households_for_run(seed_households)

    # Contract check (#647, G6) on the final controls and cells, before any batch is written.
    total_hh_control = _read_total_hh_control(settings_path)
    _check_seed_contract(
        seed_households, seed_persons, controls_df, total_hh_control,
        cells, kreis_col=folders.GEO_KREIS, ars_col=mid._ARS_COLUMN,
        mode=str(context.config(KEY_SEED_CONTRACT_MODE)),
        complete_members=complete_members, source_name=source_name)

    placement_income_on = _resolve_placement_income_flag(context, source_name)
    # The income balance runs only after every batch: check its settings and inputs now.
    if placement_income_on and _check_income_balance_settings(context, stratify_regiostar, controls_df):
        from braunschweig.popsim import income_balance
        income_balance.validate_inputs(cells, derive_geo_kreis_from_ars(cells[mid._ARS_COLUMN]),
                                       context.config("data_path"))

    run_one = _prepare_batch_runner(
        context, uv_path, popsimprep_dir, stratify_regiostar,
    )
    if bool(context.config(KEY_ASSEMBLE_BATCHES_ONLY)):
        # Smoke mode (ADR-0211): every folder is written before the first run_one call, so the
        # first call stops the stage, and PopulationSim is never invoked.
        logger.warning(
            "[popsim.stage] assemble_batches_only is ON: the batch folders will be written under %s "
            "and the stage then stops before PopulationSim (smoke mode); it caches no output.",
            work_dir)
        run_one = _assemble_batches_only_run_one(work_dir)
    kreis_table, kreis_controls_map = _derive_kreis_attribute_control_targets(
        context, cells, active_entries, status_prior_n, kreis_table,
        kreis_controls_map, household_control_names, fine_teen_bands_on,
    )
    # Fail fast BEFORE any batch folder is written or any PopulationSim subprocess starts.
    # PopulationSim rejects an undeclared control geography itself (setup_data_structures
    # raises "unknown geography column"), so this is not a correctness guard but a
    # diagnostics one: without it the run dies late, in a worker, after all the batch
    # folders were written, with a message naming neither the settings file nor the fix.
    # The per-Kreis attribute controls default ON and render at KREIS, which the 4-level
    # settings file lacks.
    folders.validate_settings_geographies(
        Path(settings_path).read_text(encoding="utf-8"), controls_df)
    _purge_stale_batches_for_changed_config(
        controls_df, settings_path, max_cells, stratify_regiostar, source_name,
        employment_grid_on, kreis_controls_map, seed_day_filter, seed_households,
        seed_persons, kreis_table, active_entries, status_prior_n, work_dir,
        populationsim_version, tool_report["commit"],
        tool_version.lock_content_hash(popsimprep_dir), settings_overrides,
        integerizer_seed_base, consistency.signature_payload(),
        household_universes=household_universes.signature_payload(),
    )
    # The universe weight columns live on a copy: the plain ``cells`` below feeds the cell
    # attributes joined onto the output and must not gain them.
    batch_cells = consistency.prepare_cells(cells, active_entries, tier3_control_names)
    if kreis_table is not None:
        consistency.open_recorder(work_dir, active_entries, vocational_from_15=vocational_from_15)
    else:
        logger.info("[popsim.stage] no KREIS table in this run: the KREIS input consistency is "
                    "not measured")
    household_less_kwargs = household_universes.run_popsim_mid_kwargs(
        base_cols, fine_teen_age_bands=fine_teen_bands_on)
    try:
        merge_report = _run_with_consistency_report(
            context, consistency, lambda: _run_populationsim_batches(
                context, batch_cells, base_cols, controls_df, seed_households, seed_persons,
                work_dir, settings_path, logging_path, max_cells, run_one, num_workers,
                source, stratify_regiostar, kreis_table, kreis_controls_map,
                household_control_names, settings_overrides, integerizer_seed_base,
                consistency=consistency, household_less_kwargs=household_less_kwargs,
                own_work_weekday_factors=own_work_weekday_factors, follow_cols=follow_cols,
            ))
    finally:
        # Written also when a batch fails: the batch folders, and with them the move counts,
        # are complete before the first batch runs.
        _write_household_universe_report(context, household_universes)
    _log_integerizer_feasibility(context, work_dir)
    # Reported before the gate, which may stop the stage: with fast_paths on, how many balancer
    # calls the fork's fast kernels answered (no silent fallback to the original kernels).
    context.set_info("popsim_fast_path_totals", fast_path_rate.check_fast_path(
        work_dir, settings_overrides[folders.FAST_PATHS_SETTING]))
    # Also before the gate: PopulationSim itself reports a balancing that did not converge only at
    # DEBUG in the batch log.
    context.set_info(
        "popsim_sub_balancing_convergence", balancing_convergence.check_convergence(work_dir))
    solver_paths, solver_path_totals = solver_path_gate.check_solver_paths(
        work_dir, context.config(KEY_SOLVER_FALLBACK_ERROR_RATE),
        expected_rounding=settings_overrides[folders.INTEGERIZER_ROUNDING_SETTING],
        expected_method=settings_overrides[folders.INTEGERIZER_CONTROLLED_METHOD_SETTING])
    context.set_info("popsim_solver_paths", solver_paths.to_dict("records"))
    context.set_info("popsim_solver_path_totals", solver_path_totals)
    # Only a controlled run measures these shares; with "round" the totals are placeholders.
    if settings_overrides[folders.INTEGERIZER_ROUNDING_SETTING] == solver_path_gate.CONTROLLED:
        context.set_info(
            "popsim_integerizer_conservation_loss_share",
            solver_path_totals["conservation_loss_share"])
        context.set_info(
            "popsim_integerizer_not_converged_share", solver_path_totals["not_converged_share"])
    inkar_income = _load_inkar_income_scale(context)
    if enforce_margins:
        field = controls_df.loc[controls_df["target"] == total_hh_control, "control_field"].item()
        targets = household_counts.read_batch_targets(work_dir, field, cells[folders.GEO_100M])
        context.set_info("popsim_household_repairs", household_counts.summarize_repairs(work_dir, field))
        household_counts.check_household_counts(context, targets, merge_report.combined, "before_swap")
    if household_swap_on:
        # Before the join: the ARS and RegioStaR7 joined next belong to the cell, so they must be those of
        # the final cell. The household ids (cell + occurrence) and the income reallocation are also
        # derived from the cells after this point. The plain ``cells``: the swap needs no universe weights.
        merge_report = _swap_households_between_cells(
            context, merge_report, cells, controls_df, seed_households, seed_persons, random_seed, num_workers,
            targets=targets if enforce_margins else None)
    combined = _join_cell_attributes_onto_merged_output(merge_report, cells)
    donor_households, donor_persons = _load_donor_tables(
        context, source, source_name, mid_dir, complete_members,
        completed_donor_households, completed_donor_persons,
        passenger_availability_enabled=passenger_availability_enabled,
        driver_preference_enabled=context.config(KEY_HOUSEHOLD_DRIVER_PREFERENCE) is True,
        seed_households=seed_households, seed_id_col=source.seed_columns().household_id,
        fallback_rng=rng,
    )
    # The donor reallocation stays INLINE: it binds ``_pi_diag`` only when
    # placement is active, and that diagnostic is consumed by the own-income
    # block further down (behind ``income_path["placement"]``, the same
    # condition). Extracting it would need either an initialiser statement the
    # original does not have or a call nested inside this guard, so the block is
    # left where it was rather than risking the call/RNG order.
    if placement_income_on:
        from braunschweig.popsim import placement_income as _pi
        from braunschweig.popsim import control_spec as _cs_pi
        _pi.check_controls_source_compatible(placement_income_on, controls_source)
        # Same flags as _build_control_frame, so the slot swaps keep every aggregate
        # PopulationSim fitted, including the 1 km car/bicycle ownership grid.
        _pi_catalog = _placement_income_catalog(
            control_tiers, employment_grid_on, active_entries, fine_teen_bands_on,
            household_universes.family_controls, ownership_grid_on,
            building_type_control=building_type_control, vocational_from_15=vocational_from_15)
        if school_age_on:
            _pi_catalog.extend(extra_controls)
        _pi_controls = _cs_pi.controls_for_seed(_pi_catalog, source_name)
        _signatures = _pi.donor_control_signatures(
            _pi_controls, seed_households, seed_persons, seed=source_name)
        _expected = _pi.donor_expected_income_eur(donor_households)
        _ars5 = derive_geo_kreis_from_ars(combined[mid._ARS_COLUMN])
        _slots = pd.DataFrame({"H_ID": combined["H_ID"].to_numpy(), "ars5": _ars5.to_numpy()},
                              index=combined.index)
        _stats = _pi.slots_kreis_stats(_slots, donor_households)
        _rf = _kic.build_kreis_income_targets(
            inkar_income, _stats, sorted(_slots["ars5"].unique()), hhsize_correct=True)
        _assignment, _pi_diag = _pi.reallocate_slots(
            _slots, signatures=_signatures, expected_income_eur=_expected, target_factor=_rf)
        combined = combined.assign(H_ID=_assignment.to_numpy())
        combined, _pi_diag = _balance_placement(
            context, combined, _ars5, _pi_diag, seed_households, seed_persons,
            controls_df, _expected, random_seed, stratify_regiostar)
        # Traceable per-run diagnostic (research-reporting rule): one row per Kreis.
        # "converged" (in _pi_diag) refers ONLY to the continuous lambda solve. With
        # income_balance on, realized_after is the refit's expected mean, which does not
        # enforce target_mean: target_gap_eur reports the difference (never call this
        # "calibrated to INKAR" -- convergence is not validation).
        _sorted_kreise = sorted(_pi_diag["kreis_target_mean"])
        _diag_rows = pd.DataFrame({
            "ars5": _sorted_kreise,
            "target_mean_eur": [_pi_diag["kreis_target_mean"][k] for k in _sorted_kreise],
            "realized_before_eur": [_pi_diag["kreis_realized_before"].get(k) for k in _sorted_kreise],
            "realized_after_eur": [_pi_diag["kreis_realized_after"].get(k) for k in _sorted_kreise],
            "lambda": [_pi_diag["kreis_lambda"][k] for k in _sorted_kreise],
            "clamped": [_pi_diag["kreis_clamped"][k] for k in _sorted_kreise],
        })
        if "income_balance" in _pi_diag:
            l2 = _pi_diag["kreis_realized_l2"]
            _diag_rows["realized_l2_eur"] = _diag_rows.ars5.map(l2)
            _diag_rows["target_gap_eur"] = _diag_rows.ars5.map(_pi_diag["kreis_target_gap"])
            worst_l2 = (_diag_rows.realized_l2_eur - _diag_rows.target_mean_eur).abs().max()
            context.set_info("placement_income_worst_l2_residual_pct",
                             100.0 * worst_l2 / max(_pi_diag["region_mean"], 1.0))
            (Path(work_dir) / "income_balance.json").write_text(
                json.dumps(_pi_diag["income_balance"], indent=2, allow_nan=False), encoding="utf-8")
        _diag_rows.to_csv(Path(work_dir) / "placement_income_diag.csv", index=False)
        _residuals = [
            abs(_pi_diag["kreis_realized_after"].get(k, float("nan")) - v) / max(_pi_diag["region_mean"], 1.0)
            for k, v in _pi_diag["kreis_target_mean"].items()
        ]
        _finite = [r for r in _residuals if not np.isnan(r)]
        _worst = max(_finite) if _finite else float("nan")
        context.set_info("placement_income_moved_share", _pi_diag["moved_share"])
        context.set_info("placement_income_no_freedom_share", _pi_diag["no_freedom_slot_share"])
        context.set_info("placement_income_worst_residual_pct", 100.0 * _worst)

    (
        persons, pseudonym_map, pseudonymise, income_path, _pi_path,
    ) = _expand_donor_households_to_persons(
        context, combined, donor_households, donor_persons, rng, source,
        source_name, inkar_income, placement_income_on,
        passenger_availability_enabled=passenger_availability_enabled,
        random_seed=random_seed,
    )
    persons = _apply_housing_tenure_parity(context, persons, random_seed)
    if surroundings_on:
        persons = _add_own_building_type(context, persons, cells, random_seed)

    # --- placement_income (L2, issue #108): keep each donor's OWN income ------------
    # When placement is active, household_income_eur becomes a seeded continuous draw
    # WITHIN each household's own MiD hheink_gr1 bracket (one draw per household); the
    # per-Kreis relativity was already imposed by the donor reallocation above, so the
    # redraw and the spatial tilt below are both skipped (see resolve_income_path).
    # _pi_diag is defined iff placement is active (same condition as income_path
    # ["placement"], which resolve_income_path returns True only when placement_income_on).
    if income_path["placement"]:
        persons, _own_diag = _pi_path.apply_own_income(persons, random_seed=random_seed)
        persons.attrs["placement_income_diag"] = {**_pi_diag, **_own_diag}

    persons = _apply_kreis_income_control(
        context, persons, inkar_income, income_path, random_seed,
    )
    persons = _apply_spatial_income_tilt(context, persons, cells, income_path)
    persons = _add_derived_income_views(persons)
    _write_pseudonym_map(work_dir, pseudonym_map, pseudonymise)
    _attach_joint_plausibility_report(persons)

    return persons
