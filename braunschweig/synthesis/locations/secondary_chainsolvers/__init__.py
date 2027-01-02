"""
Chainsolvers-based secondary location assignment (TASK-CS01).

Drop-in replacement for ``synthesis.population.spatial.secondary.locations``
that delegates the spatial point-placement step to the
`chainsolvers <https://github.com/TUBS-IVS/chainsolvers>`_ package
(carla solver, default distance-based scoring) instead of the eqasim
RDA-style ``GravityChainSolver``.

The stage produces the same output schema as the legacy stage:
``(df_locations, df_convergence)`` with

    df_locations  : GeoDataFrame [person_id, activity_index, location_id, geometry]
    df_convergence: DataFrame    [valid, size]

so it can be wired in via a synpp ``aliases`` entry without touching
any downstream consumer:

    aliases:
      synthesis.population.spatial.secondary.locations: braunschweig.synthesis.locations.secondary_chainsolvers

Per-leg desired distances are sampled once from the existing
``synthesis.population.spatial.secondary.distance_distributions``
mode-conditional CDFs (the same source the legacy ``CustomDistanceSampler``
uses); chainsolvers' carla solver then performs its own search over
the candidate facility set to minimise the (default) distance-error
score. The leisure-correction factor and CDF-resampling tweaks of the
legacy stage are preserved 1:1 so the comparison stays apples-to-apples
on the input distribution side.

Package layout (issue #266 split; formerly one 5300-line module): this
``__init__`` is the synpp stage (``configure``/``execute``/``validate``)
and re-exports every submodule name, so external imports of the stage
module path keep working unchanged. The submodules:

    activity_types     internal chainsolver activity-name vocabularies
    candidate_columns  candidate offer/potential column vocabularies
    candidates         candidate-set assembly, locations_df, scorer
    srv_candidates     SrV per-category columns, landuse + external escapes
    distance_sampling  desired-distance sampling from the MiD CDFs
    chain_repair       repair of chains whose distances cannot connect their ends, its report
    deciders           per-leg subtype / escort location deciders
    srv_location_types SrV-2023 category vocabulary, loader, decider
    escort             escort household-link rewrite + distance factors
    loops              stroll / dog-walk loops: flag, collapse before, restore after the solve
    plans              plans-DF construction (the per-leg loop)
    fallback           rda / random fallback placement
    parallel_solving   person-sharded parallel solve
    results            solver output back to the eqasim schema
    reporting          fallback/clip/draw-rate transparency reporting

``validate()`` hashes all submodule sources into the synpp validation
token because ``get_stage_hash`` only covers this file -- a helper-only
change devalidates the cached stage output exactly like an edit here.
"""

from __future__ import annotations

import importlib.metadata as _installed_metadata
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.calibration import secondary_measurement as _secondary_measurement
from braunschweig.calibration.secondary_measurement import boundary_clip_share
# Imported at MODULE level (used directly by _solve_problem_set below, and for that
# reason also a module OBJECT this file can list in _HELPER_MODULES, same import-site
# rule the popsim stage follows and the same reason purpose_subtype/trips/seed below
# are imported here): since ADR-0126, braunschweig.resources.effective_chainsolver_workers
# decides THIS stage's worker count (braunschweig.chainsolvers.processes), so a change
# confined to resources.py (even an operational-only change, e.g. the memory bound's
# arithmetic) must feed this stage's validate() source-hash token too -- exactly like
# every other helper module in _HELPER_MODULES.
from braunschweig import resources
# Imported at module level (not deferred, unlike deciders.py's own per-function
# imports of this module) SOLELY so it is a module OBJECT this file can list in
# _HELPER_MODULES below (controller ruling C-R15, issue #242): the stage
# estimates its leisure/other subtype deciders from purpose_subtype's groups/
# specs, so a change confined to that module (e.g. a future group boundary
# edit) must devalidate this stage's synpp cache too, not just deciders.py's
# own source.
from braunschweig.popsim import purpose_subtype  # noqa: F401  (cache-hash only)
# Same reason, one edge further out (issue #373, ADR-0115): purpose_subtype
# derives LEISURE_UNSPECIFIED_ZWECK from trips.W_ZWECK_OTHER_CODE, so an edit
# confined to trips changes which legs this stage's leisure_unspecified group
# covers. inspect.getsource hashes only a module's OWN text, so that cross-package
# edge is invisible to both the purpose_subtype entry above and the
# own-package-sibling coverage gate (tests/test_synpp_helper_hash_invariant.py).
from braunschweig.popsim import trips  # noqa: F401  (cache-hash only)
# seed owns the model's WEEKDAY DEFINITION (ADR-0116): trips.WEEKDAY_DIARY_KERNWO READS
# seed.MID_SEED_COLUMNS.day_filter_values, and under secondary_mid_weekday_legs_only the
# three MiD subtype deciders of this stage are estimated on exactly that universe. Hashed
# for the same one-edge-further-out reason as trips above -- hashing trips' own source
# cannot see a change to the seed's day filter.
from braunschweig.popsim import seed  # noqa: F401  (cache-hash only)
# The two sibling-package helpers execute() reaches through FUNCTION-LEVEL imports
# (escort_links for the #201 household link, passive_joint_links for the #385 passive
# joint anchors). Imported here as module OBJECTS for the same reason as the popsim
# modules above: a deferred import is invisible to inspect.getsource of this file, so an
# edit confined to one of them would otherwise reuse a stale cached stage output.
from braunschweig.synthesis.locations import escort_links  # noqa: F401  (cache-hash only)
from braunschweig.synthesis.locations import passive_joint_links  # noqa: F401  (cache-hash only)
# The count of the legs that do not fit their travel time and its reference (issue #818). It lives in
# braunschweig.popsim because the distance-layer stage computes the reference and must not import
# this package; a module object here so _HELPER_MODULES can hash it.
from braunschweig.popsim import speed_fit
from synthesis.population.spatial.secondary import problems as _secondary_problems
from synthesis.population.spatial.secondary.problems import (
    find_assignment_problems,
)

# ---------------------------------------------------------------------------
# Package submodules (extracted stage sections). Every name is re-exported
# here so external consumers (secondary_candidates stage, calibration
# scripts, tests) keep importing from the stage module path unchanged.
# Each submodule MUST also be listed in _HELPER_MODULES below so its source
# participates in the synpp cache-validation token.
# ---------------------------------------------------------------------------

from . import (
    activity_types,
    candidate_columns,
    candidates,
    chain_repair,
    deciders,
    distance_sampling,
    escort,
    fallback,
    inverse_cdf,
    loops,
    parallel_solving,
    plans,
    pool_protection,
    portal_anchors,
    reporting,
    results,
    solver_defaults,
    srv_candidates,
    srv_location_types,
)
from .solver_defaults import (  # noqa: F401  (re-exports)
    DEFAULT_CHAIN_SHARDS, DEFAULT_CHAIN_SOLVER,
)
from .reporting import (  # noqa: F401  (re-exports)
    DEFAULT_EXCURSION_CLIP_WARNING_SHARE,
    DEFAULT_FALLBACK_WARNING_SHARE,
    DEFAULT_SRV_LOCATION_SHARE_WARN_PP,
    DEFAULT_SRV_LOCATION_TYPE_SHARES_PATH,
    SRV_LOCATION_DRAW_SUMMARY_COLUMNS,
    SRV_LOCATION_DRAW_SUMMARY_FILENAME,
    SRV_LOCATION_DRAW_SUMMARY_HONESTY_NOTE,
    _candidate_reach_ceiling_m,
    _excursion_boundary_clip_summary,
    _excursion_desired_distances_and_anchors_m,
    _fallback_accounting_summary,
    _rate_pct,
    _srv_excursion_boundary_clip_lines,
    _srv_location_draw_summary_lines,
    _srv_placement_potential_column,
    _write_srv_location_draw_summary,
    load_srv_location_type_shares,
    srv_location_draw_summary,
)
from .parallel_solving import (  # noqa: F401  (re-exports)
    _CHAIN_CHUNK_SIZE,
    _CHAIN_RESULT_COLUMNS,
    DEFAULT_SHARD_ATTEMPTS,
    _derive_shard_seed,
    _empty_chain_result_df,
    _init_chain_worker,
    _make_person_shards,
    _person_row_ranges,
    _solve_chains_parallel,
    _solve_person_shard,
)
from .results import (  # noqa: F401  (re-exports)
    _extract_locations,
)
from .chain_repair import ChainRepairReport, ChainRepairSettings
from .fallback import (  # noqa: F401  (re-exports)
    FALLBACK_WARN_RATE,
    _build_rda_candidate_index,
    _fallback_place,
    _rda_fallback_place,
)
from .plans import (  # noqa: F401  (re-exports)
    DISTANCE_LABEL_COLUMN,
    PLANS_HELPER_COLUMNS,
    SECONDARY_PURPOSES,
    _build_plans_df,
    _plans_frame_for_solver,
    _problem_legs,
)
from .candidates import (  # noqa: F401  (re-exports)
    DEFAULT_SCORER_ATTR_TRANSFORM,
    _build_locations_df,
    append_escort_candidates,
    append_residential_visit_candidates,
    build_scorer,
    build_secondary_candidates,
    external_candidates_cordon_warning,
    placement_activity_types,
    potential_column_by_activity,
)
from .srv_candidates import (  # noqa: F401  (re-exports)
    SRV_BUILDING_CATEGORY_BASE_POTENTIAL,
    append_external_category_escapes,
    append_landuse_candidates,
    append_location_category_columns,
    check_category_supply,
    check_visit_pool_supply,
    external_centroid_mask,
)
from .escort import (  # noqa: F401  (re-exports)
    _build_escort_distance_factor_map,
    rewrite_anchored_activities,
    rewrite_linked_escort_trips,
)
from .srv_location_types import (  # noqa: F401  (re-exports)
    DEFAULT_SRV_LOCATION_TYPE_PROBS_PATH,
    EXTERNAL_CATEGORY_ESCAPE_CATEGORIES,
    SRV_AGGREGATE_PLACEMENT,
    SRV_LEISURE_CATEGORIES,
    SRV_LOCATION_MARGINAL_FALLBACK_STAT_PREFIX,
    SRV_LOCATION_MARGINAL_FALLBACK_WARN_SHARE,
    SRV_LOCATION_PURPOSES,
    SRV_LOCATION_SEED_OFFSET,
    SRV_LOCATION_STAT_PREFIX,
    SRV_OTHER_CATEGORIES,
    SRV_PLACEMENT_CATEGORIES,
    _SRV_LOCATION_TYPE_CATEGORIES_BY_PURPOSE,
    _SRV_LOCATION_TYPE_PROB_TOLERANCE,
    _SRV_LOCATION_TYPE_REQUIRED_COLUMNS,
    _build_srv_location_decider,
    _validate_srv_location_type_prerequisites,
    load_srv_location_type_probs,
    srv_category_offer_column,
    srv_category_potential_column,
    srv_location_marginal_fallback_stat,
)
from .candidate_columns import (  # noqa: F401  (re-exports)
    ESCORT_EDU_OFFER_BY_TYPE,
    ESCORT_EDU_POTENTIAL_COLUMN,
    ESCORT_RESIDENTIAL_OFFER_COLUMN,
    VISIT_CANDIDATE_WARN_FACTOR,
    VISIT_OFFER_COLUMN,
    VISIT_POTENTIAL_COLUMN,
    _ACTIVITY_POTENTIAL_COLUMN,
)
from .deciders import (  # noqa: F401  (re-exports)
    ESCORT_LOCATION_SEED_OFFSET,
    LEISURE_SUBTYPE_SEED_OFFSET,
    OTHER_SUBTYPE_SEED_OFFSET,
    SHOP_SUBTYPE_SEED_OFFSET,
    _build_escort_location_decider,
    _build_leisure_subtype_decider,
    _build_other_subtype_decider,
    _build_shop_subtype_decider,
    _shared_mid_wege_loader,
)
from .inverse_cdf import (  # noqa: F401  (re-exports)
    _inverse_cdf_choice,
)
from .distance_sampling import (  # noqa: F401  (re-exports)
    _purpose_in_distributions,
    _rda_sample_distances,
    _resample_cdf,
    _resample_distributions,
    _carries_region_factors,
    _sample_leg_distance,
    _synthesize_escort_type_layers,
)
from .activity_types import (  # noqa: F401  (re-exports)
    DEFAULT_ESCORT_DISTANCE_FACTORS,
    DEFAULT_ESCORT_LOCATIONS_ACTIVITIES,
    DEFAULT_ESCORT_LOCATIONS_WEIGHTS,
    ESCORT_CATEGORY_TO_ACTIVITY,
    ESCORT_LOCATION_ACTIVITIES,
    LEISURE_SUBTYPE_ACTIVITIES,
    OTHER_SUBTYPE_ACTIVITIES,
    SHOP_SUBTYPE_ACTIVITIES,
)

# Worker-process state (set by _init_chain_worker, read by _solve_person_shard)
# lives in parallel_solving as MUTABLE module globals. A static re-export would
# freeze the import-time value (None), so these are delegated dynamically via
# the module-level __getattr__ below (PEP 562) to always reflect the current
# worker state.
_WORKER_STATE_ATTRIBUTES = (
    "_WORKER_LOCATIONS_DF", "_WORKER_SOLVER", "_WORKER_SCORER_SPEC",
)


def __getattr__(name):
    if name in _WORKER_STATE_ATTRIBUTES:
        return getattr(parallel_solving, name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}"
    )


# ---------------------------------------------------------------------------
# synpp cache validation
# ---------------------------------------------------------------------------

# Extracted helper submodules of this stage package. synpp's get_stage_hash
# only hashes THIS file's source (inspect.getsource of the stage module), so
# without the validate() hook below a change confined to a helper submodule
# would silently reuse the stale cached stage output on a partial rerun.
# Every submodule extracted from this package MUST be listed here, PLUS
# purpose_subtype (controller ruling C-R15, issue #242): it is not one of
# THIS package's own submodules -- it lives in braunschweig.popsim and is
# imported only inside deciders.py's decider builders (deferred) -- but the
# leisure/other subtype deciders are ESTIMATED from its LEISURE_SPEC /
# OTHER_ERRAND_SPEC / leisure_spec() / other_errand_spec(), so a
# purpose_subtype-only edit (e.g. a future group boundary change) must
# devalidate this stage's cache too, exactly like a change confined to one of
# the submodules below would. PLUS trips (issue #373, ADR-0115) for the same
# reason one edge further out: purpose_subtype derives LEISURE_UNSPECIFIED_ZWECK
# from trips.W_ZWECK_OTHER_CODE, and hashing purpose_subtype's own source cannot
# see a change on the other side of that import. PLUS escort_links (#201) and
# passive_joint_links (#385): both are reached only through function-level imports in
# execute(), so an edit confined to them would otherwise reuse a stale cached stage output.
# PLUS braunschweig.resources (ADR-0126): it now decides this stage's worker count
# (effective_chainsolver_workers, called from _solve_problem_set), so its source must
# feed this stage's validate() token too, same as every helper module below.
# PLUS _secondary_measurement (boundary_clip_share, the placement quality measure) and
# _secondary_problems (the upstream problem construction this solver consumes): both were
# module-level imports outside the token until the #327 helper-hash re-audit.
_HELPER_MODULES: Tuple[Any, ...] = (
    _secondary_measurement,
    _secondary_problems,
    activity_types,
    candidate_columns,
    candidates,
    chain_repair,
    deciders,
    distance_sampling,
    escort,
    escort_links,
    fallback,
    inverse_cdf,
    loops,
    parallel_solving,
    passive_joint_links,
    plans,
    pool_protection,
    portal_anchors,
    purpose_subtype,
    reporting,
    resources,
    results,
    seed,
    solver_defaults,
    speed_fit,
    srv_candidates,
    srv_location_types,
    trips,
)


#: Hashed by dotted NAME because it is imported inside a function body rather than at
#: module level: parallelism, which resolves the worker count the chainsolver runs with. It
#: was outside the token until the #327 helper-hash re-audit. escort_links, the other
#: function-level import of that audit, is hashed as a module object in _HELPER_MODULES,
#: through the module-level import added for exactly that.
_DEFERRED_HELPER_MODULE_NAMES = (
    # Weekend diary matching reuses the RegioStaR-2 mapping.
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.popsim.stratum",
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.parallelism",
    # configure() and execute() reach the KEY_/DEFAULT_ constants of this stage through
    # FUNCTION-LEVEL imports of config_keys, so its source is invisible to
    # inspect.getsource of this file. A changed DEFAULT_ there changes what the stage
    # computed under without touching any file this token otherwise covers.
    "braunschweig.popsim.stage.config_keys",
    # The portal-trip feature flag (eqasim-bs#442) is read in configure() and execute() through
    # the same function-level import: KEY_ENABLED / DEFAULT_ENABLED decide whether the portal
    # anchors enter this stage at all.
    "braunschweig.synthesis.portal_trips.config_keys",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.calibration.targets",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.member_completion",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.popsim.mid.donor",
    "braunschweig.popsim.mid.leg_repairs",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.passenger_availability",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.shop_subtype",
    "braunschweig.popsim.time_imputation",
    # time_imputation reads the MiD next-day rule (mid_next_day_offsets) from work_time_classes (issue #709).
    "braunschweig.calibration.business_trips",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.population.methods",
    "braunschweig.population.socioprofessional_class",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
    "synthesis.population.spatial.secondary.components",
    "synthesis.population.spatial.secondary.rda",
    # The loop estimate (loops.estimate_loop_probabilities, #679) derives the MiD preceding
    # purpose with braunschweig.popsim.distance_distributions._build_preceding_purpose, so that
    # module and the modules it imports are now part of this stage's import closure.
    "braunschweig.constants",
    "braunschweig.popsim.diary_facts",
    "braunschweig.popsim.distance_distributions",
    "synthesis.population.spatial.secondary.distance_distributions",
    # The limits the chain repair's report compares with (function-level imports).
    "braunschweig.matsim.simulation.plan_check_limits",
)


#: The two config keys naming the pinned SrV-2023 tables the stage reads while
#: ``secondary_srv_location_types`` is ON (probabilities: ``_build_srv_location_decider``;
#: shares reference: ``_write_srv_location_draw_summary``). Both are read as the raw config
#: value, relative to the working directory, exactly like the loaders open them.
_SRV_LOCATION_TYPE_FILE_KEYS = ("srv_location_type_probs_path", "srv_location_type_shares_path")


def _srv_location_type_file_digests(context) -> Dict[str, str]:
    """``{config key: LF-normalised sha256}`` of the two pinned SrV location-type tables.

    Keyed by config key, not by file name, so two tables with the same name in different
    folders cannot overwrite each other's digest.

    The tables are committed text files that decide every leisure / other destination
    category (probabilities) and the draw-coherence check (shares), so a corrected table
    must devalidate the cached stage output. A missing file raises: execute() cannot run
    without it, and a token that skipped it would hide the missing input.
    """
    digests: Dict[str, str] = {}
    for key in _SRV_LOCATION_TYPE_FILE_KEYS:
        path = Path(context.config(key))
        if not path.is_file():
            raise RuntimeError(
                f"[braunschweig.secondary_chainsolvers] SrV location-type table missing at "
                f"{path} (config key {key!r}); secondary_srv_location_types is ON, so the "
                "stage reads it. Restore the pinned table or point the key at it.")
        digests[key] = synpp_tokens.text_file_sha256(path)
    return digests


def validate(context):
    """synpp validation token: structured token over the helper submodules' sources.

    synpp compares this token against the one stored with the cached stage
    output and devalidates the cache on mismatch, so helper-only source
    changes recompute the stage just like changes to this file itself.

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it). While
    ``secondary_srv_location_types`` is ON the token also carries ``srv_location_type_files``,
    the content digest of the two pinned SrV tables the stage reads (LF-normalised, so a
    Windows and a Linux checkout of one commit give one token); with the flag OFF the token is
    the source token plus the solver identity below, so an edit to the tables never
    re-executes an OFF run.

    ``chainsolvers`` (issue #748): the installed chainsolvers version and VCS commit
    (:func:`_chainsolvers_identity`), so moving its pin in ``environment.yml`` recomputes the
    stage; the solver is an installed package, not part of this stage's source.
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    token["chainsolvers"] = _chainsolvers_identity()
    if context.config("secondary_srv_location_types"):
        token["srv_location_type_files"] = _srv_location_type_file_digests(context)
    return token


def _chainsolvers_identity():
    """``{"version", "commit"}`` of the installed chainsolvers distribution, for the cache token.

    The commit is the ``vcs_info.commit_id`` of its ``direct_url.json`` (PEP 610), which pip writes
    for an install from a VCS URL such as the pin in ``environment.yml``. Without it (a release
    install, an editable or local checkout) the token carries the version alone, and that is
    logged: a new commit under the same version would then not recompute the stage. Not installed:
    both are None (the stage's execute() fails on the missing import anyway).
    """
    try:
        distribution = _installed_metadata.distribution("chainsolvers")
    except _installed_metadata.PackageNotFoundError:
        logger.warning("[braunschweig.secondary_chainsolvers] chainsolvers is not installed; the cache token "
                       "carries no solver version")
        return {"version": None, "commit": None}
    commit = None
    direct_url = distribution.read_text("direct_url.json")
    if direct_url:
        commit = (json.loads(direct_url).get("vcs_info") or {}).get("commit_id")
    if commit is None:
        logger.info("[braunschweig.secondary_chainsolvers] chainsolvers %s has no VCS commit in its install record "
                    "(direct_url.json); the cache token carries the version only", distribution.version)
    return {"version": distribution.version, "commit": commit}


#: Stage delivering the gate anchors of the portal stays (eqasim-bs#442); a dependency of this stage
#: only while the portal feature is enabled.
PORTAL_ANCHORS_STAGE = "braunschweig.synthesis.portal_trips.anchors"

logger = logging.getLogger(__name__)

#: Repair of chains whose drawn distances cannot connect their ends (issue #818): the mode, one of
#: ``chain_repair.MODES``; that module owns the method and the outcomes.
KEY_CHAIN_REPAIR = "secondary_chain_repair"
DEFAULT_CHAIN_REPAIR = "redraw_then_longest_leg"
#: Full redraws of a chain after its first draw (whole number, at least 1); the default is upstream
#: eqasim's (``synthesis.population.spatial.secondary.rda.FeasibleDistanceSampler.maximum_iterations``).
KEY_CHAIN_REPAIR_MAX_DRAWS = "secondary_chain_repair_max_draws"
DEFAULT_CHAIN_REPAIR_MAX_DRAWS = 1000
#: Share in [0, 1] of the chains clamped or left infeasible above which the stage warns, overall
#: and for every mode class of at least CHAIN_REPAIR_MIN_CLASS_CHAINS chains. ASSUMPTION: both
#: numbers are choices, not derived from data.
KEY_CHAIN_REPAIR_WARN_SHARE = "secondary_chain_repair_warn_share"
DEFAULT_CHAIN_REPAIR_WARN_SHARE = 0.05
CHAIN_REPAIR_MIN_CLASS_CHAINS = 100
#: Which legs of a mixed chain (motorised and non-motorised legs) the repair may change, one of
#: ``chain_repair.MIXED_CHAIN_RULES``: ``all_legs`` (every leg, the rule before this key) or
#: ``motorised_legs`` (car, car passenger and pt legs only; walk and bicycle legs keep their first
#: draw). Owner decision of 17 December 2026 on issue #818, ADR-0267.
KEY_CHAIN_REPAIR_MIXED_CHAINS = "secondary_chain_repair_mixed_chains"
DEFAULT_CHAIN_REPAIR_MIXED_CHAINS = "motorised_legs"


def _chain_repair_settings(mode, max_draws, random_seed, mixed_chains) -> ChainRepairSettings:
    """The validated settings of the chain repair; an invalid value raises and names its config key."""
    if mode not in chain_repair.MODES:
        hint = ' (YAML reads an unquoted off as false: write "off")' if mode is False else ""
        raise ValueError(f"[braunschweig.secondary_chainsolvers] {KEY_CHAIN_REPAIR} must be one of "
                         f"{chain_repair.MODES}, got {mode!r}{hint}")
    if int(max_draws) != max_draws or max_draws < 1:
        raise ValueError(f"[braunschweig.secondary_chainsolvers] {KEY_CHAIN_REPAIR_MAX_DRAWS} must be a whole "
                         f"number of at least 1, got {max_draws!r}")
    if mixed_chains not in chain_repair.MIXED_CHAIN_RULES:
        raise ValueError(f"[braunschweig.secondary_chainsolvers] {KEY_CHAIN_REPAIR_MIXED_CHAINS} must be one of "
                         f"{chain_repair.MIXED_CHAIN_RULES}, got {mixed_chains!r}")
    return ChainRepairSettings(mode=mode, max_draws=int(max_draws), random_seed=random_seed,
                               mixed_chains=mixed_chains)


# ---------------------------------------------------------------------------
# synpp configure
# ---------------------------------------------------------------------------

def configure(context):
    # The REPORTING-DAY trips (ADR-0104, issue #244): secondary locations are placed on the
    # day the simulation actually runs, in which a 'home' worker carries a donor's day and an
    # 'absent' worker carries no trips at all. With commute_day_state_enabled false the alias
    # is a pass-through of the pre-assignment trips, so the OFF path is unchanged.
    context.stage("synthesis.population.trips.final")
    context.stage("synthesis.population.sampled")
    context.stage("synthesis.population.spatial.home.locations")
    context.stage("synthesis.population.spatial.primary.locations")
    context.stage("synthesis.population.spatial.secondary.distance_distributions")
    context.stage("synthesis.locations.secondary")

    # Portal trips (eqasim-bs#442): the gates of the outside stays are fixed anchors of the chain
    # solver. The flag is declared with the shared key/default and the anchors stage is a
    # dependency ONLY when the feature is on, so an off run keeps its pre-feature DAG and cache.
    from braunschweig.synthesis.portal_trips.config_keys import DEFAULT_ENABLED, KEY_ENABLED
    if context.config(KEY_ENABLED, DEFAULT_ENABLED):
        context.stage(PORTAL_ANCHORS_STAGE)

    context.config("random_seed")
    context.config("processes")

    DEFAULT_LEISURE_CORRECTION_FACTOR = 2.0
    context.config("leisure_correction_factor", DEFAULT_LEISURE_CORRECTION_FACTOR)

    # chainsolvers tuning.
    context.config("braunschweig.chainsolvers.solver", DEFAULT_CHAIN_SOLVER)
    # Fallback strategy for problems carla cannot solve (unbounded
    # chains, sparse candidate regions, etc.):
    #   "rda"    — eqasim's GravityChainSolver / AngularTailSolver /
    #              CustomFreeChainSolver pipeline (default; preserves
    #              the legacy distance-error objective on failures).
    #   "random" — random candidate of the matching purpose (legacy
    #              stop-gap; lower quality, used pre-2026-04-26).
    context.config("braunschweig.chainsolvers.fallback", "rda")

    # Parallel chain solving (flag-gated; default OFF -> byte-identical serial
    # path). Person chains are independent, so they are sharded across worker
    # processes, each with its own chainsolvers context seeded deterministically
    # from random_seed and the shard index. The parallel result is fully
    # reproducible but is a DIFFERENT (equally valid) Monte-Carlo realisation
    # than the single-RNG serial path, and depends on the SHARD count -- so
    # reproducing a parallel run requires the same chainsolvers.shards, not the
    # worker count (issue #6 of the resource-adaptive config plan: the shard
    # count and the worker count used to be the same number, which made every
    # run's result depend on the machine's core count).
    context.config("braunschweig.chainsolvers.parallel", False)
    # Person shards for parallel solving. SCIENTIFIC: the shard count defines the
    # partition and each shard's rng seed, so it determines the secondary-location
    # realisation. Hashed (not volatile) on purpose, so a changed partition
    # invalidates the cache as it must. The default 62 reproduces the realisation
    # of every production run on the 64-core server (available_cores(reserve=2)),
    # which is what the pre-split code also used as BOTH shard and worker count.
    context.config("braunschweig.chainsolvers.shards", DEFAULT_CHAIN_SHARDS)
    # Worker processes for parallel solving. OPERATIONAL since the shard split:
    # it no longer influences the result, so it is volatile and may scale with the
    # machine. None -> fall back to the global "processes" config.
    context.config("braunschweig.chainsolvers.processes", None, volatile = True)
    # Measured per-worker memory footprint (ADR-0126 amendment): bounds the pool
    # so it also fits the machine's MEMORY budget, not just its core count (see
    # _build_shared_solve_state / _solve_problem_set). Purely OPERATIONAL -- it
    # sizes the pool, never the partition -- so it has no influence on any
    # result; declared volatile so changing it never invalidates the cache.
    context.config(resources.KEY_CHAINSOLVER_WORKER_MEMORY_GB,
                   resources.DEFAULT_CHAINSOLVER_WORKER_MEMORY_GB, volatile = True)
    # How many executor generations the shard set may be run through before the
    # stage gives up (issue #344). A worker killed outright -- the 2026-08-20 night
    # run lost one of 62 to the kernel OOM killer while a second heavy run competed
    # for memory -- used to make the stage wait forever; it now fails loudly and the
    # LOST shards alone are retried in a fresh executor, so the cost is ~7 min
    # instead of the 7.6 h of completed work that was thrown away. 1 disables the
    # retry (fail on the first lost worker). Retried shards keep their slice and
    # their per-shard seed, so the result stays bit-identical.
    context.config("braunschweig.chainsolvers.shard_attempts",
                   DEFAULT_SHARD_ATTEMPTS)

    # Building-potential scorer (flag-gated; default ON). When enabled, each
    # candidate's per-activity potential (retail / leisure / generic) is attached
    # from the building footprints and forwarded to the chainsolvers combined
    # Scorer. When disabled the stage is byte-identical to the pre-C3 behaviour
    # (distance-only scoring, no potentials column in locations_df).
    sec_enabled = context.config("secondary_building_potentials", True)
    context.config("secondary_scorer_mode", "combined")
    context.config("secondary_scorer_pot_weight", 1.0)
    context.config("secondary_scorer_dist_dev_weight", 1.0)
    # Natural log of potential by default. "linear" restores raw size, "log1p" uses ln(1 + P).
    context.config("secondary_scorer_attr_transform", DEFAULT_SCORER_ATTR_TRANSFORM)
    # Own {pot_weight, dist_dev_weight} per potential column (ADR-0230, issue #748).
    # Default None (no map) = the single global pair above; read as `or {}`. Never an empty
    # dict: synpp's flatten() drops an empty dict from the required config, and execute() then
    # fails with "Config option ... is not requested" (tests/test_secondary_stage_options_
    # survive_flatten.py). A declared option, so it is part of the stage hash and a change
    # devalidates the cached stage output.
    context.config("secondary_scorer_weights_by_potential", None)
    # Carla candidate-selection strategy: "top_n" (default, byte-identical),
    # "top_n_spatial_downsample" (carla's complex-case native default — pass
    # None/omit to leave carla at its built-in defaults), or "mnl" (MNL
    # sampling, see Task 8 eval). When "mnl", BOTH strategies are set to "mnl"
    # in cs.setup(parameters=...). For any other value no parameters are passed
    # so carla uses its native defaults (byte-identical for the default "top_n").
    context.config("secondary_scorer_selection", "top_n")
    # MNL temperature: reserved for Task 8 evaluation; CarlaConfig has no
    # temperature field, so this key is registered but NOT wired into cs.setup.
    context.config("secondary_scorer_mnl_temperature", 1.0)
    if sec_enabled:
        # The assembled candidate set (gpkg sec_b_* buildings with retail,
        # leisure or errand potential + external centroids + residential visit
        # rows; no legacy sec_<n> rows) is built by a dedicated stage that
        # the facilities writer ALSO consumes, so a location the chainsolvers can
        # realise always exists as a MATSim facility (2026-07-11 LinkAssignment
        # fix: sec_b_* ids were realised but never written to facilities.xml).
        context.stage("braunschweig.synthesis.locations.secondary_candidates")

    # Smart `other` potential, external candidates and the cordon warning are
    # properties of the CANDIDATE SET and are declared/consumed by the
    # braunschweig.synthesis.locations.secondary_candidates stage above.

    # Keep the per-mode (including ENTD) path unchanged. The first key has
    # the same default as the MiD distance-distribution stage.
    context.config("secondary_distance_by_purpose", False)
    context.config("secondary_fixed_anchor_distances", True)
    # Chain repair (issue #818). The two plan-check limits only classify the repaired legs in the
    # stage report.
    from braunschweig.matsim.simulation import plan_check_limits
    _chain_repair_settings(context.config(KEY_CHAIN_REPAIR, DEFAULT_CHAIN_REPAIR),
                           context.config(KEY_CHAIN_REPAIR_MAX_DRAWS, DEFAULT_CHAIN_REPAIR_MAX_DRAWS), random_seed=None,
                           mixed_chains=context.config(KEY_CHAIN_REPAIR_MIXED_CHAINS,
                                                       DEFAULT_CHAIN_REPAIR_MIXED_CHAINS))
    chain_repair_warn_share = context.config(KEY_CHAIN_REPAIR_WARN_SHARE, DEFAULT_CHAIN_REPAIR_WARN_SHARE)
    if not 0.0 <= float(chain_repair_warn_share) <= 1.0:
        raise ValueError(f"[braunschweig.secondary_chainsolvers] {KEY_CHAIN_REPAIR_WARN_SHARE} must be a share in "
                         f"[0, 1], got {chain_repair_warn_share!r}")
    context.config(plan_check_limits.KEY_WALK_MAX_DISTANCE_M, plan_check_limits.DEFAULT_WALK_MAX_DISTANCE_M)
    context.config(plan_check_limits.KEY_BICYCLE_MAX_DISTANCE_M, plan_check_limits.DEFAULT_BICYCLE_MAX_DISTANCE_M)
    # Distance level by home region type and the inherited mode factors (ADR-0260).
    context.config(KEY_LEGACY_MODE_FACTORS, False)
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE, DEFAULT_SECONDARY_DISTANCE_REGION_FACTORS,
        KEY_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE, KEY_SECONDARY_DISTANCE_REGION_FACTORS)
    context.config(KEY_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE,
                   DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE)
    if (context.config(KEY_SECONDARY_DISTANCE_REGION_FACTORS, DEFAULT_SECONDARY_DISTANCE_REGION_FACTORS)
            and context.config("secondary_distance_by_purpose", False)):
        context.stage(REGION_TYPE_STAGE)

    # Daily / non-daily shopping subtype (Tier 2). When ON, each shop leg is
    # tagged with a daily/non-daily subtype that drives BOTH its desired
    # distance (the shop_daily / shop_non_daily distribution layer built by
    # braunschweig.popsim.distance_distributions when secondary_shop_daily_split
    # is set there) AND the building it is placed at (potential_retail_daily vs
    # potential_retail_non_daily instead of the summed pot_shop). The eqasim
    # output activity purpose stays "shop"; the subtype is internal to the
    # chainsolver. OFF (default false / flag absent) is byte-identical to the
    # pre-feature behaviour (single "shop" activity, summed pot_shop).
    context.config("secondary_shop_daily_split", False)
    # Optional pinned daily share (None -> derive the conditional
    # P(daily | mode, travel-time band) from the MiD Wege survey). A float in
    # [0, 1] forces a flat marginal daily probability instead of the
    # MiD-estimated conditional table (used only if one wants to pin the share).
    context.config("secondary_shop_daily_share", None)
    # Minimum observation count for a (mode, travel-time band) cell to receive
    # its own MiD-estimated daily probability; thinner cells fall back to the
    # MiD marginal share (logged, no silent fallback).
    context.config("secondary_distance_min_obs", 30)

    # Leisure / other errand+escort subtype splits (Task 4, issue #127). Mirror
    # secondary_shop_daily_split's structure: each ON flag tags legs of that
    # purpose with an internal MiD-estimated subtype that drives BOTH the
    # distance-distribution layer (braunschweig.popsim.distance_distributions'
    # secondary_leisure_subtype_split / secondary_other_subtype_split there) AND
    # the building placement (pot_leisure / pot_other candidates -- shared across
    # all subtypes of the same purpose for now, see _ACTIVITY_POTENTIAL_COLUMN).
    # The eqasim output purpose stays "leisure" / "other"; the subtype is
    # internal to the chainsolver. OFF (default) is byte-identical.
    # Captured because the leisure_unspecified_subtype guard below is scoped to it
    # (the fifth subtype only exists inside the leisure subtype split); re-used by
    # the mid_dir block further down rather than read twice.
    leisure_subtype_split = context.config("secondary_leisure_subtype_split", False)
    context.config("secondary_other_subtype_split", False)
    # No-detail ("keine Angabe") W_ZWD codeplan sentinel treatment (issue #242
    # Task 5, ADR-0113): W_ZWD 799 ("Freizeit k.A.") and 699 ("Erledigung
    # k.A.") carry no usable subtype signal, so ON excludes them from
    # ESTIMATION via purpose_subtype.leisure_spec / other_errand_spec (read by
    # _build_leisure_subtype_decider / _build_other_subtype_decider below, via
    # the SAME imported key). Key/default declared ONCE in config_keys (see
    # that module's comment on KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS) and
    # imported here rather than retyped, because
    # braunschweig.popsim.distance_distributions ALSO declares this exact key
    # -- both stages must resolve the SAME value (the leisure_activity /
    # other_errand_long distance-layer donor pool must exclude exactly the
    # legs the decider's estimation excludes). Declared UNCONDITIONALLY (like
    # the two split flags above) so an all-flags-off config never needs it;
    # inert while both subtype splits are OFF. The production value is also
    # set in configs/base_bs.yml (issue #242 Task 7).
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE, DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS,
        DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY, DEFAULT_W_ZWECK_10_AS_LEISURE,
        KEY_LEISURE_UNSPECIFIED_SUBTYPE, KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS,
        KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY, KEY_W_ZWECK_10_AS_LEISURE, configure_mid_leg_repairs,
    )
    context.config(KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS, DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS)
    # The WEEKDAY DIARY estimation universe of the three MiD-based subtype deciders (issue
    # #373, ADR-0116): ON reduces the MiD Wege frame each of _build_shop_subtype_decider /
    # _build_leisure_subtype_decider / _build_other_subtype_decider estimates on to the
    # seed's own weekday diaries without rbW summary records
    # (braunschweig.popsim.trips.weekday_diary_leg_mask), because the legs they label belong
    # to a synthetic WEEKDAY. Declared with the SAME imported key/default constants
    # braunschweig.popsim.distance_distributions declares (which applies the identical
    # universe to the DISTANCE layers) -- both stages must resolve the same value, or a leg
    # labelled from one universe would draw its distance from a pool built on another.
    # Declared UNCONDITIONALLY (like the two split flags above) so an all-flags-off config
    # never needs it; inert while all three subtype splits are OFF (no decider is built).
    context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY, DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY)
    configure_mid_leg_repairs(context)
    # exclude_no_answer_purpose_legs (ADR-0117): shared with
    # braunschweig.popsim.distance_distributions, which must resolve the SAME value --
    # the coarse other-split estimated here labels a leg and that stage supplies the
    # label's donor pool, so the two have to agree on which legs answered the question.
    context.config(KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS,
                   DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS)
    # The fifth leisure subtype (issue #373, ADR-0115): W_ZWECK-10 legs
    # ("anderer Zweck") are leisure under w_zweck_10_as_leisure but carry no
    # leisure W_ZWD detail code, so ON gives them their own estimated group
    # ("leisure_unspecified") in _build_leisure_subtype_decider instead of
    # imputing one of the four W_ZWD groups onto them. Declared with the SAME
    # imported key/default constants braunschweig.popsim.distance_distributions
    # declares (which builds the matching DISTANCE layer) -- both stages must
    # resolve the same value, or a leg labelled here finds no layer built for it.
    # w_zweck_10_as_leisure is a TRIP-BUILD key (owned by
    # braunschweig.popsim.trips_stage) and is declared here only to make the
    # requirement checkable at configure time; this stage never applies it.
    leisure_unspecified_subtype = context.config(
        KEY_LEISURE_UNSPECIFIED_SUBTYPE, DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE)
    w_zweck_10_as_leisure = context.config(
        KEY_W_ZWECK_10_AS_LEISURE, DEFAULT_W_ZWECK_10_AS_LEISURE)
    # Configure-time contradiction guard, same shape as the C-R22 guard in
    # braunschweig.popsim.trips_stage.configure and the identical guard in
    # braunschweig.popsim.distance_distributions.configure: synpp fails the whole
    # DAG before any stage executes instead of after hours of upstream compute.
    #
    # SCOPED to secondary_leisure_subtype_split (ruling R8): with the split off no
    # leisure subtype is ever estimated, so leisure_unspecified_subtype is inert
    # and cannot contradict the fold -- config_keys says the same ("effective only
    # with secondary_leisure_subtype_split on"). An unscoped raise would abort
    # every split-off configuration that legitimately sets w_zweck_10_as_leisure
    # false (the two popsim_open fixtures do) over a flag that does nothing there.
    if (bool(leisure_subtype_split) and bool(leisure_unspecified_subtype)
            and not bool(w_zweck_10_as_leisure)):
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {KEY_LEISURE_UNSPECIFIED_SUBTYPE}: true "
            f"requires {KEY_W_ZWECK_10_AS_LEISURE}: true when "
            "secondary_leisure_subtype_split is on -- with the fold off no W_ZWECK-10 leg "
            "is leisure, so the leisure_unspecified class would be estimated but never realised. "
            f"Set both or disable {KEY_LEISURE_UNSPECIFIED_SUBTYPE}."
        )

    # Escort as dedicated activity purpose (issue #201). The decider draws one
    # location TYPE per escort leg from the SrV-derived weights; defaults are
    # the committed derivation output (srv2023_escort_destination_types.csv).
    context.config("escort_purpose", False)
    context.config("escort_locations_activities", DEFAULT_ESCORT_LOCATIONS_ACTIVITIES)
    context.config("escort_locations_weights", DEFAULT_ESCORT_LOCATIONS_WEIGHTS)
    # Household escort link (issue #201 Phase 2): anchor a linked escorter's
    # escort activities at the youngest linkable child's education location
    # instead of drawing a location type. Requires escort_purpose ON.
    context.config("escort_household_link", False)
    context.config("escort_household_link_max_child_age_years", 17)

    # Passive escort joint location (issue #385, ADR-0119): solve the adults first and anchor
    # a linked child's joint activity (shop / leisure / other taken along with the paired
    # adult, phase 1 of #372) at the adult's PLACED secondary location. Code default False
    # because it needs the phase-1 pairing columns (escort_passive_from_adult); the
    # production ON state is realised only by configs/base_bs.yml.
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_ESCORT_PASSIVE_FROM_ADULT, KEY_ESCORT_PASSIVE_FROM_ADULT,
    )
    joint_location = bool(context.config("escort_passive_joint_location", False))
    passive_from_adult = bool(context.config(KEY_ESCORT_PASSIVE_FROM_ADULT,
                                             DEFAULT_ESCORT_PASSIVE_FROM_ADULT))
    if joint_location and not passive_from_adult:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] escort_passive_joint_location requires "
            "escort_passive_from_adult (the pairing columns it links on are written by that "
            "flag); set both or disable escort_passive_joint_location."
        )
    if joint_location and not bool(context.config("escort_purpose")):
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] escort_passive_joint_location requires "
            "escort_purpose (escort_passive_from_adult itself requires it)."
        )

    # Surrogate anchor (issue #409 option 1, ADR-0127): re-point a paired passive child whose
    # donor adult is absent from the synthetic household to a household member's nearest
    # secondary activity. Extends the ADR-0119 link table, so it requires that flag. Keys and
    # defaults are owned by passive_joint_links (imported, never retyped).
    from braunschweig.synthesis.locations.passive_joint_links import (
        DEFAULT_SURROGATE_MAX_GAP_MINUTES, DEFAULT_SURROGATE_MIN_AGE_YEARS,
        DEFAULT_SURROGATE_REQUIRE_SAME_PURPOSE, KEY_SURROGATE_ENABLED,
        KEY_SURROGATE_MAX_GAP_MINUTES, KEY_SURROGATE_MIN_AGE_YEARS,
        KEY_SURROGATE_REQUIRE_SAME_PURPOSE,
    )
    surrogate = bool(context.config(KEY_SURROGATE_ENABLED, False))
    surrogate_gap = context.config(KEY_SURROGATE_MAX_GAP_MINUTES, DEFAULT_SURROGATE_MAX_GAP_MINUTES)
    surrogate_age = context.config(KEY_SURROGATE_MIN_AGE_YEARS, DEFAULT_SURROGATE_MIN_AGE_YEARS)
    context.config(KEY_SURROGATE_REQUIRE_SAME_PURPOSE, DEFAULT_SURROGATE_REQUIRE_SAME_PURPOSE)
    if surrogate and not joint_location:
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {KEY_SURROGATE_ENABLED} requires "
            "escort_passive_joint_location (the surrogate rescue extends that flag's link "
            f"table); set both or disable {KEY_SURROGATE_ENABLED}."
        )
    if not float(surrogate_gap) > 0:
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {KEY_SURROGATE_MAX_GAP_MINUTES} must be > 0 "
            f"(minutes), got {surrogate_gap!r}."
        )
    if not int(surrogate_age) > 0:
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {KEY_SURROGATE_MIN_AGE_YEARS} must be > 0 "
            f"(years), got {surrogate_age!r}."
        )

    # Escort distance-by-type (A3): scale the MiD escort distance layer per
    # drawn destination type with SrV-derived structure factors.
    context.config("escort_distance_by_type", False)
    context.config("escort_distance_factor_activities", DEFAULT_ESCORT_LOCATIONS_ACTIVITIES)
    context.config("escort_distance_factors", DEFAULT_ESCORT_DISTANCE_FACTORS)

    # MiD Wege directory: only consumed (and only declared) when at least one
    # subtype split or the loop placement below is ON, so non-real configs that
    # leave all four flags off never require the local-only MiD delivery.
    shop_daily_split = context.config("secondary_shop_daily_split")
    # leisure_subtype_split is already bound above (captured where it is declared,
    # for the leisure_unspecified_subtype guard).
    other_subtype_split = context.config("secondary_other_subtype_split")
    # Strolls and dog walks (issue #679): ON places a loop activity at the place of the
    # activity it starts from (loops.collapse_loops / loops.restore_loops); its loop
    # probability for legs without a detail code is estimated on the MiD Wege table with
    # secondary_distance_min_obs, KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY and
    # KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS (all declared above). Code default False: no
    # loop is flagged, no MiD table is read, no column or report is added (byte-identical
    # OFF path); the production value is set in configs/base_bs.yml. Declared
    # unconditionally, like the split flags.
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS, DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT,
        KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS, require_loop_free_estimate_prerequisites,
    )
    loop_zero_displacement = context.config(loops.KEY_ENABLED,
                                            DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT)
    if shop_daily_split or leisure_subtype_split or other_subtype_split or loop_zero_displacement:
        context.config("braunschweig.population.popsim.mid_dir")
    # Loop-free leisure subtype decider (issue #679, ADR-0207): ON leaves the loop legs
    # (purpose_subtype.drop_loop_legs) out of _build_leisure_subtype_decider's estimate. Shared
    # key/default constants: braunschweig.popsim.distance_distributions leaves the same legs out of
    # the leisure subtype distance layers, and the two must agree. Declared unconditionally; the
    # guard (the same function in both stages) needs the leisure subtype split and the loop
    # placement on.
    if context.config(KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS,
                      DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS):
        require_loop_free_estimate_prerequisites(
            leisure_subtype_split=bool(leisure_subtype_split),
            loop_zero_displacement=bool(loop_zero_displacement),
            stage_tag="[braunschweig.secondary_chainsolvers]")

    # Residential ``pot_visit`` placement for leisure_visit legs (Task 5,
    # issue #127). When ON, ``leisure_visit`` candidates are the ALKIS
    # residential building stock (``braunschweig.data.buildings`` -- the SAME
    # GFK-filtered, area-weighted frame ``synthesis/locations/home_cell.py``
    # consumes for home placement) instead of the generic pot_leisure
    # buildings; the other leisure subtypes are unaffected. Requires
    # secondary_leisure_subtype_split AND secondary_building_potentials
    # (checked, fail-fast, in execute()). OFF (default) is byte-identical to
    # the Task-4 behaviour: leisure_visit maps to pot_leisure like the other
    # leisure subtypes.
    # Flag still read in execute() (fail-fast guards + locations_df schema); the
    # residential candidate rows themselves are appended by the
    # secondary_candidates stage, which owns the braunschweig.data.buildings dep.
    context.config("leisure_visit_building_potential", False)

    # SrV-grounded location types (issue #262). When ON, every leisure / other
    # leg draws an OBSERVED SrV-2023-BS+RGB destination category conditioned on
    # (mode, euclidean distance band) AFTER its desired distance was sampled
    # (design A2), and that category -- not the MiD distance subtype -- decides
    # where the leg is placed. The eqasim output purpose stays "leisure" /
    # "other"; the category is internal to the chainsolver. Requires the
    # building-potential candidate set, both subtype splits and the residential
    # visit machinery (checked, fail-fast, in execute() via
    # _validate_srv_location_type_prerequisites). OFF (default) is
    # byte-identical.
    #
    # Both keys are declared UNCONDITIONALLY -- never inside an `if` block and
    # never as the right operand of a short-circuiting `or` (the issue #201 trap
    # documented at secondary_candidates.py: an undeclared key makes execute()'s
    # one-argument config() read raise synpp's PipelineError instead of reaching
    # the intended fail-fast guard).
    context.config("secondary_srv_location_types", False)
    context.config("srv_location_type_probs_path", DEFAULT_SRV_LOCATION_TYPE_PROBS_PATH)

    # Per-run draw-summary artifact (issue #262, Task 9): a draw-coherence
    # check comparing the drawn category shares / desired-distance medians
    # against the pinned SrV reference (srv2023_secondary_type_shares.csv).
    # Declared UNCONDITIONALLY (see the comment above on the two keys just
    # above) so a misconfigured OFF-flag run never hits synpp's
    # declared-keys-only PipelineError; the writer itself only runs when
    # secondary_srv_location_types is ON (execute() checks the flag before
    # loading either path).
    context.config("srv_location_type_shares_path", DEFAULT_SRV_LOCATION_TYPE_SHARES_PATH)
    context.config("srv_location_share_warn_pp", DEFAULT_SRV_LOCATION_SHARE_WARN_PP)


# ---------------------------------------------------------------------------
# Helpers (mirrors of the legacy stage)
# ---------------------------------------------------------------------------

def _prepare_primary(context):
    df_home = context.stage("synthesis.population.spatial.home.locations")
    df_work, df_education = context.stage(
        "synthesis.population.spatial.primary.locations"
    )
    crs = df_home.crs

    df_home = df_home.rename(columns={"geometry": "home"})
    df_work = df_work.rename(columns={"geometry": "work"})
    df_education = df_education.rename(columns={"geometry": "education"})

    df_locations = context.stage("synthesis.population.sampled")[
        ["person_id", "household_id"]
    ]
    df_locations = pd.merge(
        df_locations, df_home[["household_id", "home"]],
        how="left", on="household_id",
    )
    df_locations = pd.merge(
        df_locations, df_work[["person_id", "work"]],
        how="left", on="person_id",
    )
    df_locations = pd.merge(
        df_locations, df_education[["person_id", "education"]],
        how="left", on="person_id",
    )

    return (
        df_locations[["person_id", "home", "work", "education"]]
        .sort_values(by="person_id"),
        crs,
    )












# ---------------------------------------------------------------------------
# synpp execute
# ---------------------------------------------------------------------------

def _apply_escort_household_link(context, df_trips):
    """Household escort link (issue #201 Phase 2), or a no-op when OFF.

    Before the assignment problems are enumerated, rewrite linked escorters'
    plan-level "escort" purposes to the fixed "escort_linked" purpose so they
    anchor at the child's education location instead of drawing a location
    type; unlinked escorters keep the plain "escort" purpose and go through
    the SrV-weighted draw. Returns ``(df_trips, linked_location_rows,
    escort_activity_anchors)`` -- the latter two are ``None`` when the flag
    is OFF (the byte-identical path).
    """
    if not bool(context.config("escort_household_link")):
        return df_trips, None, None
    if not bool(context.config("escort_purpose")):
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] escort_household_link requires "
            "escort_purpose to be ON (there is no plan-level escort purpose to link)."
        )
    from braunschweig.synthesis.locations.escort_links import (
        assign_escort_anchors, build_escort_links,
    )
    df_persons_link = context.stage("synthesis.population.sampled")
    if "HP_ALTER" not in df_persons_link.columns:
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] escort_household_link needs the "
            "HP_ALTER age column on synthesis.population.sampled (popsim_mid "
            "persons carry it); disable escort_household_link for producers "
            "without it."
        )
    df_persons_link = df_persons_link[["person_id", "household_id", "HP_ALTER"]]
    _df_work_link, df_education_link = context.stage(
        "synthesis.population.spatial.primary.locations")
    df_escort_links, link_stats = build_escort_links(
        df_persons_link, df_education_link, df_trips,
        max_child_age_years=int(
            context.config("escort_household_link_max_child_age_years")),
    )
    # Per-activity anchors under the consecutive-run rule (multi-child
    # fix): the trip rewrite, the anchors dict for the problem splitter,
    # and the appended location rows ALL derive from this ONE assignment,
    # so every escort_linked boundary resolves by construction.
    linked_location_rows, anchor_stats = assign_escort_anchors(
        df_trips, df_escort_links)
    df_trips = rewrite_linked_escort_trips(df_trips, linked_location_rows)
    escort_activity_anchors = {
        (row.person_id, row.activity_index): row.geometry
        for row in linked_location_rows.itertuples(index=False)
    }
    print(
        "[braunschweig.secondary_chainsolvers] escort household link: "
        f"{link_stats['n_linked']:,}/{link_stats['n_escorters']:,} escorters "
        f"linked ({100.0 * link_stats['link_rate'] if link_stats['n_escorters'] else 0.0:.1f}%) "
        f"to {link_stats['n_child_links']:,} escorter-child links; "
        f"{anchor_stats['n_anchored']:,}/{anchor_stats['n_escort_activities']:,} "
        f"escort activities anchored across {anchor_stats['n_runs']:,} runs, "
        f"{anchor_stats['n_overflow_to_draw']:,} beyond the linkable children "
        "-> SrV-weighted draw."
    )
    return df_trips, linked_location_rows, escort_activity_anchors


def _require_anchors_for_outside_trips(portal_anchor_rows, df_trips):
    """Fail early when trips carry ``outside`` activities but the portal anchors frame is empty.

    The anchors stage and ``synthesis.population.trips.final`` are built from the same portal
    stage, so this means they are out of sync; without the check the vendored problem splitter
    would stop later with a bare KeyError (or ValueError) on the first ``outside`` boundary.
    """
    if len(portal_anchor_rows):
        return
    n_outside_trips = int(((df_trips["preceding_purpose"] == "outside")
                           | (df_trips["following_purpose"] == "outside")).sum())
    if n_outside_trips:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] portal trips without anchors: "
            f"{n_outside_trips:,} trips touch an 'outside' activity but "
            f"{PORTAL_ANCHORS_STAGE} returned no anchors; the anchors stage and "
            "synthesis.population.trips.final are out of sync. Rebuild both from the same "
            "portal stage, or disable braunschweig.portal.enabled.")


def _apply_portal_anchors(portal_anchor_rows, escort_activity_anchors):
    """Add the portal gates (eqasim-bs#442) to the chain solver's pre-anchored activities.

    ``portal_anchor_rows`` is the anchors frame of the portal stage, or ``None`` when the feature
    is off (behaviour unchanged). Returns ``(activity_anchors, portal_location_rows)``: the escort
    anchors extended by the gates, and the locations-output rows of the gates (``None`` when there
    is nothing to append). The vendored problem splitter resolves ``outside`` boundaries through
    the same ``activity_anchors`` mapping as the escort and passive-joint anchors.
    """
    if portal_anchor_rows is None:
        return escort_activity_anchors, None
    portal_dict = portal_anchors.anchors_dict(portal_anchor_rows)
    activity_anchors = portal_anchors.merge_anchors(escort_activity_anchors, portal_dict)
    logger.info(
        "[braunschweig.secondary_chainsolvers] portal anchors: %d outside stays fixed at their gates",
        len(portal_dict))
    portal_location_rows = portal_anchors.location_rows(portal_anchor_rows) if len(portal_anchor_rows) else None
    return activity_anchors, portal_location_rows


#: Allowed values of ``secondary_scorer_attr_transform`` (chainsolvers ``Scorer``).
ALLOWED_SCORER_ATTR_TRANSFORMS = ("linear", "log1p", "log")

#: Potential columns ``secondary_scorer_weights_by_potential`` may name, and the keys of each entry:
#: the columns of ``_ACTIVITY_POTENTIAL_COLUMN`` plus the own column of every SrV placement category
#: (``pot_<category>``; ``leisure_visit`` uses ``pot_visit``), which score the leisure and errand
#: legs while ``secondary_srv_location_types`` is on.
SCORER_WEIGHT_POTENTIAL_COLUMNS = tuple(dict.fromkeys((
    "pot_shop", "pot_shop_daily", "pot_shop_non_daily", "pot_leisure", "pot_visit",
    "pot_other", "pot_escort_edu",
    *(srv_category_potential_column(category) for category in SRV_PLACEMENT_CATEGORIES),
)))
SCORER_WEIGHT_KEYS = ("pot_weight", "dist_dev_weight")


def _expand_weights_by_potential(weights_by_potential, *, shop_daily_split, leisure_subtype_split,
                                 other_subtype_split, escort_purpose,
                                 leisure_visit_building_potential, srv_location_types=False):
    """Expand ``{potential column: weight pair}`` to ``{activity type: weight pair}``.

    An activity type is scored on the column ``potential_column_by_activity`` names for it (the
    mapping ``_build_locations_df`` places with): ``leisure_visit`` moves to ``pot_visit`` with
    ``leisure_visit_building_potential`` on, and with ``srv_location_types`` on every SrV placement
    category has its own column. Only the activity types ``_build_locations_df`` offers under the
    current flags get an entry (``placement_activity_types``): chainsolvers' ``setup`` rejects a
    weight for a type no candidate offers, e.g. the aggregate ``leisure`` under the leisure split
    or the MiD subtypes while the SrV categories place. A known column none of whose types is
    offered is logged and contributes nothing. An unknown column or a malformed pair raises: a
    typo would otherwise run the global pair without any trace.
    """
    if not isinstance(weights_by_potential, dict):
        raise ValueError(
            "secondary_scorer_weights_by_potential must be a mapping "
            f"{{potential column: {{pot_weight, dist_dev_weight}}}}, got {weights_by_potential!r}.")
    unknown = sorted(set(weights_by_potential) - set(SCORER_WEIGHT_POTENTIAL_COLUMNS))
    if unknown:
        raise ValueError(
            f"secondary_scorer_weights_by_potential names unknown potential column(s) {unknown}; "
            f"expected a subset of {list(SCORER_WEIGHT_POTENTIAL_COLUMNS)}.")
    for column, entry in weights_by_potential.items():
        if not isinstance(entry, dict) or set(entry) != set(SCORER_WEIGHT_KEYS):
            raise ValueError(
                f"secondary_scorer_weights_by_potential[{column!r}] must hold exactly the keys "
                f"{list(SCORER_WEIGHT_KEYS)}, got {entry!r}.")
        for key, value in entry.items():
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not np.isfinite(value) or value < 0):
                raise ValueError(
                    f"secondary_scorer_weights_by_potential[{column!r}][{key!r}] must be a finite "
                    f"number >= 0, got {value!r}.")

    column_by_activity = potential_column_by_activity(
        leisure_visit_building_potential=leisure_visit_building_potential,
        srv_location_types=srv_location_types)
    offered = set(placement_activity_types(
        shop_daily_split=shop_daily_split, leisure_subtype_split=leisure_subtype_split,
        other_subtype_split=other_subtype_split, escort_purpose=escort_purpose,
        srv_location_types=srv_location_types))

    expanded = {}
    for column in SCORER_WEIGHT_POTENTIAL_COLUMNS:
        if column not in weights_by_potential:
            continue
        activities = sorted(a for a, c in column_by_activity.items()
                            if c == column and a in offered)
        if not activities:
            logger.info(
                "[secondary scorer] weights for %s configured, but no activity type scored on it "
                "is active in this configuration: no entry added", column)
            continue
        entry = weights_by_potential[column]
        logger.info("[secondary scorer] weights by potential: %s -> %s (pot %s, dist %s)",
                    column, ", ".join(activities), entry["pot_weight"], entry["dist_dev_weight"])
        for activity in activities:
            expanded[activity] = dict(entry)
    return expanded


def offered_activity_types(locations_df) -> set:
    """The activity types at least one candidate of a chainsolvers ``locations_df`` offers.

    ``activities`` holds each candidate's types joined by ``"; "`` (``_build_locations_df``).
    """
    offered = set()
    for activities in locations_df["activities"]:
        offered.update(a for a in str(activities).split("; ") if a)
    return offered


def restrict_activity_weights_to_candidates(scorer_spec, offered):
    """Drop the per-activity weights of types no candidate offers, with a warning naming them.

    ``placement_activity_types`` follows the flags; a small region (a test or Kreis run) may still
    have no candidate of a type, e.g. no university for ``escort_edu_university``, and chainsolvers'
    ``setup`` rejects a weight for a type that is not a location type. Such a type has no leg the
    solver could place there either. ``None`` or a spec without per-activity weights (no map
    configured, the default) is returned as it is, so the default scorer is unchanged.
    """
    if not scorer_spec or not scorer_spec.get("activity_weights"):
        return scorer_spec
    weights = scorer_spec["activity_weights"]
    missing = sorted(a for a in weights if a not in offered)
    if not missing:
        return scorer_spec
    logger.warning(
        "[secondary scorer] WARNING: no candidate offers %s; their per-activity weights are dropped (%d of %d "
        "entries), the solver has no location of these types to score", ", ".join(missing), len(missing),
        len(weights))
    return {**scorer_spec, "activity_weights": {a: w for a, w in weights.items() if a in offered}}


#: Allowed values of ``secondary_scorer_selection`` (see the config registration in
#: ``configure``); anything else is rejected in :func:`_build_scorer_spec`.
ALLOWED_SCORER_SELECTIONS = ("top_n", "top_n_spatial_downsample", "mnl")


def _build_scorer_spec(context, sec_enabled):
    """Scorer spec forwarded to the workers, or ``None`` when potentials are OFF.

    "_cs_parameters" carries the optional carla selection parameters dict and
    is popped in _solve_person_shard before forwarding the remaining keys to
    build_scorer(**...). Pass parameters= to cs.setup ONLY for "mnl"; for all
    other values (including the default "top_n") pass nothing so carla uses
    its native defaults -- the only way to stay byte-identical. CarlaConfig
    has no temperature field; secondary_scorer_mnl_temperature is reserved
    for Task 8 eval and is NOT wired into cs.setup here.
    """
    if not sec_enabled:
        return None
    selection = str(context.config("secondary_scorer_selection") or "top_n")
    if selection not in ALLOWED_SCORER_SELECTIONS:
        raise ValueError(
            f"secondary_scorer_selection={selection!r} is not allowed; expected one of "
            f"{list(ALLOWED_SCORER_SELECTIONS)} (an unknown value would silently run "
            "the native carla defaults)."
        )
    cs_parameters = (
        {
            "selection_strategy_complex_case": "mnl",
            "selection_strategy_two_leg_case": "mnl",
        }
        if selection == "mnl" else None
    )
    attr_transform = str(context.config("secondary_scorer_attr_transform") or DEFAULT_SCORER_ATTR_TRANSFORM)
    if attr_transform not in ALLOWED_SCORER_ATTR_TRANSFORMS:
        raise ValueError(
            f"secondary_scorer_attr_transform={attr_transform!r} is not allowed; expected one of "
            f"{list(ALLOWED_SCORER_ATTR_TRANSFORMS)}.")
    weights_by_potential = context.config("secondary_scorer_weights_by_potential") or {}
    if weights_by_potential:
        # The flags decide which activity types exist; read them only when a map is configured,
        # so the default path needs none of them.
        activity_weights = _expand_weights_by_potential(
            weights_by_potential,
            shop_daily_split=bool(context.config("secondary_shop_daily_split")),
            leisure_subtype_split=bool(context.config("secondary_leisure_subtype_split")),
            other_subtype_split=bool(context.config("secondary_other_subtype_split")),
            escort_purpose=bool(context.config("escort_purpose")),
            leisure_visit_building_potential=bool(
                context.config("leisure_visit_building_potential")),
            srv_location_types=bool(context.config("secondary_srv_location_types")),
        )
    else:
        activity_weights = {}
        logger.info(
            "[secondary scorer] weights by potential: none configured, global pair (pot %s, "
            "dist %s) for every activity type",
            context.config("secondary_scorer_pot_weight"),
            context.config("secondary_scorer_dist_dev_weight"))
    return {
        "enabled": True,
        "mode": context.config("secondary_scorer_mode"),
        "pot_weight": context.config("secondary_scorer_pot_weight"),
        "dist_dev_weight": context.config("secondary_scorer_dist_dev_weight"),
        "attr_transform": attr_transform,
        "activity_weights": activity_weights,
        "_cs_parameters": cs_parameters,
    }


def _validate_candidate_flag_prerequisites(*, sec_enabled, shop_daily_split,
                                           leisure_subtype_split, other_subtype_split,
                                           leisure_visit_building_potential,
                                           escort_purpose_on):
    """Fail fast on flag combinations the candidate set cannot serve.

    Tier 2 / Task 4 require the building-potential candidate set: the subtype
    legs (shop_daily/non_daily; leisure_local/visit/activity/excursion;
    other_errand_short/long, other_escort) can only be placed at buildings
    carrying those subtype activities, which exist only on the
    with_potentials path. A subtype split without building potentials would
    leave carla with no candidates for the subtype activities -> fail fast
    (no silent fallback). Task 5 (issue #127): the residential pot_visit
    placement checks every precondition too -- a broken wiring here must
    never quietly degrade to the Task-4 shared-potential behaviour.
    """
    if shop_daily_split and not sec_enabled:
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] secondary_shop_daily_split "
            "requires secondary_building_potentials to be ON (the daily / "
            "non-daily shop placement needs the retail_daily / retail_non_daily "
            "building candidates). Enable secondary_building_potentials or "
            "disable secondary_shop_daily_split."
        )
    if leisure_subtype_split and not sec_enabled:
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] secondary_leisure_subtype_split "
            "requires secondary_building_potentials to be ON (the leisure subtype "
            "placement needs the pot_leisure building candidates). Enable "
            "secondary_building_potentials or disable secondary_leisure_subtype_split."
        )
    if other_subtype_split and not sec_enabled:
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] secondary_other_subtype_split "
            "requires secondary_building_potentials to be ON (the other "
            "errand/escort subtype placement needs the pot_other building "
            "candidates). Enable secondary_building_potentials or disable "
            "secondary_other_subtype_split."
        )
    if leisure_visit_building_potential and not leisure_subtype_split:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] leisure_visit_building_potential "
            "requires secondary_leisure_subtype_split to be ON (there is no "
            "'leisure_visit' activity without the leisure subtype split). Enable "
            "secondary_leisure_subtype_split or disable "
            "leisure_visit_building_potential."
        )
    if leisure_visit_building_potential and not sec_enabled:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] leisure_visit_building_potential "
            "requires secondary_building_potentials to be ON (the residential visit "
            "placement needs the pot_visit candidate column on the building-potential "
            "candidate frame). Enable secondary_building_potentials or disable "
            "leisure_visit_building_potential."
        )
    if escort_purpose_on and not sec_enabled:
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] escort_purpose requires "
            "secondary_building_potentials to be ON (the escort placement needs "
            "the education/residential/aggregate candidate potentials). Enable "
            "secondary_building_potentials or disable escort_purpose."
        )


def _with_pass_label(line, pass_label):
    """Insert ``pass_label`` right after the stage prefix of an already-built report line.

    The reporting helpers build their lines with the plain stage prefix, so under the
    two-pass composition (issue #385) the two passes' boundary-clip blocks would be
    indistinguishable in the log. Inserting the label here gives them the same prefix as
    the progress prints of the same pass; with ``pass_label == ""`` (the one-pass path)
    the line is returned byte-identical.
    """
    prefix = "[braunschweig.secondary_chainsolvers]"
    if not pass_label or not line.startswith(prefix):
        return line
    return prefix + pass_label + line[len(prefix):]


def _report_excursion_boundary_clip(plans_df, problems, df_secondary, *,
                                    leisure_subtype_decider, srv_location_decider,
                                    pass_label=""):
    """Excursion boundary-clip transparency (Task 6, issue #127).

    Reads the already-sampled desired distances (plans_df["distance_meters"])
    and the already-finalised candidate set (df_secondary) -- this reporting
    places nothing and draws no random number; see the module-level comment
    above _excursion_boundary_clip_summary. A no-op when the leisure subtype
    split is OFF (no "leisure_excursion" legs exist then). ``pass_label``
    prefixes the printed lines exactly like the solve progress prints.
    """
    if leisure_subtype_decider is not None and srv_location_decider is not None:
        # Issue #262: with SrV placement ON, "leisure_excursion" is a DISTANCE
        # label only -- no plan row carries it as a placement activity. The
        # measurement is therefore driven by DISTANCE_LABEL_COLUMN and resolved
        # per DRAWN placement category, each against its own candidate pool (and
        # hence its own reach ceiling).
        for line in _srv_excursion_boundary_clip_lines(plans_df, problems, df_secondary):
            print(_with_pass_label(line, pass_label))
    elif leisure_subtype_decider is not None:
        desired_m, anchors_xy = _excursion_desired_distances_and_anchors_m(plans_df, problems)
        if desired_m.size > 0:
            excursion_candidates = df_secondary.loc[df_secondary["pot_leisure"] > 0.0]
            if len(excursion_candidates) == 0:
                raise RuntimeError(
                    "[braunschweig.secondary_chainsolvers] leisure_excursion "
                    "boundary-clip check found zero candidates with "
                    "pot_leisure > 0, but leisure_subtype_split sampled "
                    "bounded 'leisure_excursion' legs -- the building-"
                    "potentials wiring is broken (this is not an expected "
                    "empty-candidate run)."
                )
            candidate_xy = np.column_stack((
                excursion_candidates.geometry.x.to_numpy(),
                excursion_candidates.geometry.y.to_numpy(),
            ))
            ceiling_m = _candidate_reach_ceiling_m(anchors_xy, candidate_xy)
            _, n_clipped, n_total = boundary_clip_share(desired_m, ceiling_m)
        else:
            n_clipped, n_total = 0, 0
        print(_with_pass_label(_excursion_boundary_clip_summary(n_clipped, n_total), pass_label))


def _warn_distance_layer_fallback(label, n_fallback, n_legs):
    """Print a WARNING when the distance-layer fallback of ``label`` exceeds 5 %.

    Logging only (CLAUDE.md fallback transparency); the rate line itself is printed
    by the caller.
    """
    if n_legs and n_fallback / n_legs > FALLBACK_WARN_RATE:
        print(
            f"[braunschweig.secondary_chainsolvers] WARNING: {label} distance-layer "
            f"fallback {n_fallback:,}/{n_legs:,} ({_rate_pct(n_fallback, n_legs):.1f}%) "
            f"exceeds {100.0 * FALLBACK_WARN_RATE:.0f}% -- the distance layer is "
            "probably not working (check its distribution keys)."
        )


def _report_region_factor_rate(stats, warn_share: float) -> None:
    """Log how many draws of the scaled modes found a factor for the home region type (ADR-0260).

    A cell with too few MiD legs keeps the pooled layer. A pooled share above ``warn_share`` is a
    WARNING. No scaled draw at all raises: the region types of homes and factors do not match
    (``_require_shared_region_types`` stops codes that never meet before the solve; this is the
    check on the draws themselves).
    """
    applied, pooled = stats["region_factor_applied"], stats["region_factor_pooled"]
    total = applied + pooled
    if total and not applied:
        raise RuntimeError(
            f"[braunschweig.secondary_chainsolvers] none of {total:,} draws of the scaled modes found a region factor. "
            "The RegioStaR-7 types of the homes and of the distance layers do not match.")
    share = pooled / total if total else 0.0
    print(
        f"[braunschweig.secondary_chainsolvers] {'WARNING: ' if share > warn_share else ''}home region factors: "
        f"{applied:,} of {total:,} draws of the scaled modes, {pooled:,} ({share:.2%}) kept the pooled layer "
        "(too few MiD legs).", flush=True)


def _report_chain_repair(settings: ChainRepairSettings, report: ChainRepairReport, *, warn_share: float) -> dict:
    """Log what the chain repair did and return it as the block of the stage report (issue #818).

    ``report`` holds every placement pass of the run, so this runs once per stage run (or tool run).
    One line gives the outcomes overall, one per breakdown (chain type, mode class) theirs. Chains
    clamped or left above ``warn_share`` are a WARNING, overall and per mode class of at least
    ``CHAIN_REPAIR_MIN_CLASS_CHAINS`` chains. One line gives the chains repaired on their motorised
    legs only (``secondary_chain_repair_mixed_chains``) as a rate of the mixed chains that were not
    feasible at their first draw (the mixed class's outcomes other than ``feasible``). A WARNING line
    names the mixed chains without a motorised leg (the count includes feasible ones; the infeasible
    ones among them are repaired on all their legs) and a WARNING line the chains with a mode outside
    the known modes (``chains_with_unknown_mode``, both rules). Mode ``off`` has no report: the block
    names the settings only and nothing is logged.
    """
    block = {"mode": settings.mode, "max_draws": settings.max_draws, "mixed_chains": settings.mixed_chains}
    if report is None:
        return block
    block.update(report.as_dict())
    tag = "[braunschweig.secondary_chainsolvers]"

    def counts_text(counts):
        total = sum(counts.values())
        return f"{total:,} chains" + (" (" + ", ".join(
            f"{outcome} {count:,} ({count / total:.1%})" for outcome, count in counts.items()) + ")" if total else "")

    prefix = "WARNING: " if block["share_clamped_or_left"] > warn_share else ""
    print(f"{tag} {prefix}chain repair ({settings.mode}, up to {settings.max_draws:,} redraws): "
          f"{counts_text(block['outcomes'])}; clamped or left {block['share_clamped_or_left']:.2%}; "
          f"{block['direct_round_trips']:,} direct round trips are not repaired.", flush=True)
    mixed_outcomes = block["by_mode_class"]["mixed"]
    n_infeasible_mixed = sum(mixed_outcomes.values()) - mixed_outcomes["feasible"]
    motorised_rate = (f"{block['chains_repaired_on_motorised_legs'] / n_infeasible_mixed:.1%}" if n_infeasible_mixed
                      else "no such chain")
    print(f"{tag} chain repair of mixed chains ({settings.mixed_chains}): "
          f"{block['chains_repaired_on_motorised_legs']:,} of {n_infeasible_mixed:,} infeasible mixed chains "
          f"({motorised_rate}) were repaired on their motorised legs only, their walk and bicycle legs kept as first "
          "drawn.", flush=True)
    if block["mixed_chains_without_motorised_leg"] > 0:
        print(f"{tag} WARNING: chain repair of mixed chains ({settings.mixed_chains}): "
              f"{block['mixed_chains_without_motorised_leg']:,} mixed chains have no car, car passenger or pt leg "
              "(a mode outside the known sets; feasible ones included); the infeasible ones among them are repaired on "
              "all their legs; check the mode vocabulary.", flush=True)
    if block["chains_with_unknown_mode"] > 0:
        print(f"{tag} WARNING: chain repair of mixed chains ({settings.mixed_chains}): "
              f"{block['chains_with_unknown_mode']:,} chains have a mode outside the known modes (walk, bike, bicycle, "
              "car, car_passenger, pt); under motorised_legs such a leg is held fixed next to a motorised leg, and a "
              "chain without a motorised leg is repaired on all its legs; check the mode vocabulary.", flush=True)
    for label, breakdown in (("chain type", "by_chain_type"), ("mode class", "by_mode_class")):
        print(f"{tag} chain repair by {label}: "
              + "; ".join(f"{name}: {counts_text(counts)}" for name, counts in block[breakdown].items()), flush=True)
    for mode, legs in block["changed_legs"].items():
        speeds = ", ".join(f"p{q} {legs[f'speed_kmh_p{q}']:.1f}" if legs[f"speed_kmh_p{q}"] is not None else f"p{q} n/a"
                             for q in (50, 90, 99))
        print(f"{tag} chain repair, changed {mode} legs: {legs['n']:,} (implied speed km/h {speeds}; "
              f"{legs['n_without_travel_time']:,} without travel time), "
              f"{legs['n_beyond_plan_check_limit']:,} beyond the plan-check limit.", flush=True)
    for mode_class, share in block["share_clamped_or_left_by_mode_class"].items():
        counts = block["by_mode_class"][mode_class]
        n_chains = sum(counts.values())
        if n_chains >= CHAIN_REPAIR_MIN_CLASS_CHAINS and share > warn_share:
            print(f"{tag} WARNING: chain repair, mode class {mode_class}: {counts['clamped'] + counts['left']:,} of "
                  f"{n_chains:,} chains ({share:.2%}) were clamped or left, above {warn_share:.0%}.", flush=True)
    return block


def _log_subtype_draw_rates(context, subtype_stats, desired_by_category, *,
                            shop_subtype_decider, leisure_subtype_decider,
                            other_subtype_decider, escort_location_decider,
                            srv_location_decider):
    """Log per-decider draw shares and distance-layer fallback rates.

    One block per ACTIVE decider (an OFF decider is ``None`` and prints
    nothing, keeping the OFF path byte-identical). Counts cover BOUNDED legs
    only -- unbounded chains go to the fallback placer untagged. Logging and
    the per-run SrV draw-summary artifact only; no placed result, selection,
    or RNG draw is affected (CLAUDE.md fallback transparency).
    """
    if "anchor_distance_shared" in subtype_stats:
        shared = subtype_stats["anchor_distance_shared"]
        by_purpose = subtype_stats["anchor_distance_by_purpose"]
        portals = subtype_stats["anchor_distance_portal_proxy"]
        total = shared + by_purpose + portals
        prefix = "WARNING: " if portals else ""
        print(
            f"[braunschweig.secondary_chainsolvers] {prefix}fixed anchor distances: "
            f"{total:,} bounded ends, {shared:,} shared with outbound, "
            f"{by_purpose:,} by destination purpose, "
            f"{portals:,} portal gates using 'other' ({portals / total if total else 0:.2%}).",
            flush=True,
        )
    if "region_factor_applied" in subtype_stats:
        from braunschweig.popsim.stage.config_keys import KEY_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE
        _report_region_factor_rate(
            subtype_stats, float(context.config(KEY_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE)))
    if shop_subtype_decider is not None:
        n_daily = subtype_stats["shop_daily"]
        n_nondaily = subtype_stats["shop_non_daily"]
        n_shop_legs = n_daily + n_nondaily
        realised_daily = (n_daily / n_shop_legs) if n_shop_legs else 0.0
        n_dist_fb = subtype_stats["distance_layer_fallback"]
        print(
            "[braunschweig.secondary_chainsolvers] shop subtype labelling "
            "(bounded shop legs only; unbounded go to fallback untagged): "
            f"{n_shop_legs:,} bounded shop legs -> daily {n_daily:,} "
            f"({100.0 * realised_daily:.1f}%), non_daily {n_nondaily:,} "
            f"({100.0 * (1.0 - realised_daily):.1f}%); "
            f"distance-layer fallback to aggregate 'shop' "
            f"{n_dist_fb:,}/{n_shop_legs:,} "
            f"({_rate_pct(n_dist_fb, n_shop_legs):.1f}%)"
        )
        _warn_distance_layer_fallback("shop", n_dist_fb, n_shop_legs)
    if leisure_subtype_decider is not None:
        n_by_group = {name: subtype_stats[name] for name in LEISURE_SUBTYPE_ACTIVITIES}
        n_leisure_legs = sum(n_by_group.values())
        n_dist_fb = subtype_stats["leisure_distance_layer_fallback"]
        shares = ", ".join(
            f"{name} {count:,} ({_rate_pct(count, n_leisure_legs):.1f}%)"
            for name, count in n_by_group.items()
        )
        print(
            "[braunschweig.secondary_chainsolvers] leisure subtype labelling "
            "(bounded leisure legs only; unbounded go to fallback untagged): "
            f"{n_leisure_legs:,} bounded leisure legs -> {shares}; "
            f"distance-layer fallback to aggregate 'leisure' "
            f"{n_dist_fb:,}/{n_leisure_legs:,} "
            f"({_rate_pct(n_dist_fb, n_leisure_legs):.1f}%)"
        )
        _warn_distance_layer_fallback("leisure", n_dist_fb, n_leisure_legs)
    if other_subtype_decider is not None:
        n_by_outcome = {name: subtype_stats[name] for name in (*OTHER_SUBTYPE_ACTIVITIES, "other_rest")}
        n_other_legs = sum(n_by_outcome.values())
        n_dist_fb = subtype_stats["other_distance_layer_fallback"]
        shares = ", ".join(
            f"{name} {count:,} ({_rate_pct(count, n_other_legs):.1f}%)"
            for name, count in n_by_outcome.items()
        )
        print(
            "[braunschweig.secondary_chainsolvers] other subtype labelling "
            "(bounded other legs only; unbounded go to fallback untagged): "
            f"{n_other_legs:,} bounded other legs -> {shares}; "
            f"distance-layer fallback to aggregate 'other' "
            f"{n_dist_fb:,}/{n_other_legs:,} "
            f"({_rate_pct(n_dist_fb, n_other_legs):.1f}%)"
        )
        _warn_distance_layer_fallback("other", n_dist_fb, n_other_legs)
    # Marginal-fallback rate of the MiD subtype deciders (audit B1): a leg whose (mode,
    # tt_band) cell has no estimate of its own draws from the marginal. Read with getattr,
    # because test doubles are plain callables without the counters of _CountedDecider.
    for purpose, decider in (("shop", shop_subtype_decider),
                             ("leisure", leisure_subtype_decider),
                             ("other", other_subtype_decider)):
        n_legs = getattr(decider, "n_legs", None)
        if n_legs is None:
            continue
        n_marginal = decider.n_marginal_fallback
        share = (n_marginal / n_legs) if n_legs else 0.0
        prefix = "WARNING: " if share >= SRV_LOCATION_MARGINAL_FALLBACK_WARN_SHARE else ""
        print(
            f"[braunschweig.secondary_chainsolvers] {prefix}{purpose} subtype marginal "
            f"fallback (no (mode, tt_band) cell estimated) {n_marginal:,}/{n_legs:,} "
            f"({share * 100.0:.1f}%)"
        )
    if escort_location_decider is not None:
        n_by_type = {name: subtype_stats[name] for name in ESCORT_LOCATION_ACTIVITIES}
        n_escort_legs = sum(n_by_type.values())
        n_dist_fb = subtype_stats["escort_distance_layer_fallback"]
        shares = ", ".join(
            f"{name} {count:,} ({_rate_pct(count, n_escort_legs):.1f}%)"
            for name, count in n_by_type.items()
        )
        print(
            "[braunschweig.secondary_chainsolvers] escort location draw "
            "(bounded escort legs only; unbounded go to fallback untyped): "
            f"{n_escort_legs:,} bounded escort legs -> {shares}; "
            f"distance-layer fallback to aggregate 'other' "
            f"{n_dist_fb:,}/{n_escort_legs:,} "
            f"({_rate_pct(n_dist_fb, n_escort_legs):.1f}%)"
        )
        _warn_distance_layer_fallback("escort", n_dist_fb, n_escort_legs)
        if "escort_type_distance_layer_fallback" in subtype_stats:
            n_type_fb = subtype_stats["escort_type_distance_layer_fallback"]
            print(
                "[braunschweig.secondary_chainsolvers] escort distance-by-type: "
                f"per-type layer used {n_escort_legs - n_type_fb - n_dist_fb:,}"
                f"/{n_escort_legs:,} escort legs "
                f"({_rate_pct(n_escort_legs - n_type_fb - n_dist_fb, n_escort_legs):.1f}%), "
                f"fallback to aggregate 'escort' {n_type_fb:,} "
                f"({_rate_pct(n_type_fb, n_escort_legs):.1f}%)"
            )
            # 0.2 (20%) is a HEURISTIC escalation threshold (final-review finding,
            # not a scientifically derived bound): above it the per-type layers are
            # effectively not doing their job (CLAUDE.md fallback-transparency rule
            # 2 -- a high fallback rate is a failure signal, not a tolerated cost).
            if n_escort_legs and n_type_fb > 0.2 * n_escort_legs:
                print(
                    "[braunschweig.secondary_chainsolvers] WARNING: per-type "
                    "distance-layer fallback above 20% -- the per-type layers are "
                    "effectively not working (check escort_distance_factor_activities "
                    "vs the draw vocabulary)."
                )
    if srv_location_decider is not None:
        # Drawn-category rates per purpose + the marginal-fallback rate
        # (CLAUDE.md fallback transparency). Counts cover BOUNDED leisure/other
        # legs only; unbounded chains go to the fallback placer untyped.
        for line in _srv_location_draw_summary_lines(subtype_stats):
            print(line)
        # Task 9: per-run draw-summary CSV artifact + share/median coherence
        # WARNs against the pinned SrV reference. A draw-coherence check only
        # -- see SRV_LOCATION_DRAW_SUMMARY_HONESTY_NOTE.
        _write_srv_location_draw_summary(context, subtype_stats, desired_by_category)


def _resolve_shard_attempts(value):
    """Validate the configured ``braunschweig.chainsolvers.shard_attempts``.

    The shared solve state is built once per stage execution (issue #385), so this key is
    read even by a run that never shards; a config setting it to ``null`` used to surface
    as a bare ``TypeError`` from ``int(None)`` with no hint at the key. Fail fast and name
    the key instead of falling back to the default silently (CLAUDE.md: explicit failure
    over a silent default).

    A NON-INTEGRAL value is rejected too: ``int(3.7)`` truncates to 3, so the run would
    have used a different number of attempts than the config states -- a divergence
    between the recorded configuration and the executed run, which is not traceable.
    An integral float (a YAML ``3.0``) is a legitimate spelling of 3 and is accepted.
    """
    try:
        attempts = int(value)
        is_integral = resources.is_integral_count(value)
    except (TypeError, ValueError):
        attempts = None
        is_integral = False
    if attempts is None or not is_integral or attempts < 1:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] braunschweig.chainsolvers."
            f"shard_attempts must be a positive integer, got {value!r}; set a positive "
            f"number of attempts (the stage default is {DEFAULT_SHARD_ATTEMPTS}) or "
            "remove the key from the config to take that default."
        )
    return attempts


def _resolve_chain_shards(value):
    """Validate the configured ``braunschweig.chainsolvers.shards``.

    Unlike the adjacent ``braunschweig.chainsolvers.processes`` (where 0/null/"auto"
    is a machine-derived auto-scale sentinel), 0 is NOT a sentinel here: the shard
    count is the SCIENTIFIC partition, not an operational worker count, so there is
    no machine-derived value to fall back to. The parallel/serial gate tests
    ``n_shards > 1``, so silently accepting 0 (or a negative value) would route
    every run to the serial single-shard realisation without saying so anywhere in
    the log (CLAUDE.md: no silent fallbacks) -- fail fast and name the key instead.

    A NON-INTEGRAL value is rejected too, for the same reason
    ``_resolve_shard_attempts`` above rejects one: ``int(3.7)`` truncates to 3, so
    the run would silently use a different shard count -- and therefore a
    different partition and per-shard seed -- than the config states. An
    integral float (a YAML ``62.0``) is a legitimate spelling of 62 and is
    accepted.

    A BOOLEAN is rejected as well, through ``resources.is_integral_count``: ``bool``
    subclasses ``int``, so a YAML ``shards: true`` (or ``yes``) would otherwise read
    as one shard and route the run to the serial single-shard realisation via the
    ``n_shards > 1`` gate -- a silently different partition, which is exactly what
    this key must never be.
    """
    try:
        n_shards = int(value)
        is_integral = resources.is_integral_count(value)
    except (TypeError, ValueError):
        n_shards, is_integral = None, False
    if n_shards is None or not is_integral or n_shards <= 0:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] braunschweig.chainsolvers.shards "
            f"must be a positive integer, got {value!r}. Unlike "
            "braunschweig.chainsolvers.processes, 0 is NOT an auto-scale sentinel for "
            "this key -- set an explicit positive shard count (the stage default is "
            f"{DEFAULT_CHAIN_SHARDS})."
        )
    return n_shards


def _passive_joint_link_summary(link_stats) -> str:
    """The stage's one-line passive-joint LINK rate (issue #385), next to the #201 escort
    link line.

    Unlinked children keep the INDEPENDENT draw, so this is the primary-vs-fallback rate
    of the feature and must stay observable per run. Paired legs present but nothing
    linked means the pairing columns or the plan-source ids are broken, so that case is
    flagged ``WARNING`` (CLAUDE.md fallback transparency rule 2). Pure: builds a string.

    ``build_passive_joint_links`` already logs the full five-way exclusion split through
    ``logging``, and that reaches the run log on its own: ``scripts/run_synpp.py::main``
    calls ``braunschweig.logging_setup.setup_logging``, which configures the ROOT logger
    (console handler plus the ``logs/run_<timestamp>.log`` file handler), and this module's
    ``__name__`` logger sits under ``braunschweig.`` and propagates into it. The line here
    carries the THREE main exclusion reasons (adult not in the synthetic household / adult
    leg missing / purpose not secondary) in the same wording ADDITIONALLY, so the split sits
    with the stage's other per-run rate lines (``_fallback_accounting_summary`` and the
    success rate) in the operator's stdout block, where the rates are read together
    (CLAUDE.md fallback transparency rule 1: the split must be observable per run). The
    printed line names only the three main reasons and says so, pointing to the log line for
    the full split -- without that, a defensive case would leave the printed counts silently
    failing to reconcile with ``n_passive_paired - n_linked``. The two remaining counters
    (``n_adult_is_linked_child``, ``n_duplicate_dropped``) stay log-only: both are expected
    to be 0 by construction, so they are diagnostics of a defensive case rather than the
    feature's rate.
    """
    n_paired = link_stats["n_passive_paired"]
    prefix = "WARNING: " if n_paired > 0 and link_stats["n_linked"] == 0 else ""
    return (
        f"[braunschweig.secondary_chainsolvers] {prefix}passive joint link: "
        f"{link_stats['n_linked']:,}/{n_paired:,} paired passive "
        f"legs linked to the adult's activity "
        f"({100.0 * link_stats['link_rate'] if n_paired else 0.0:.1f}%); "
        "excluded (three main reasons; the run log's [passive_joint_links] line carries "
        "all five): adult not in the synthetic household (plan source) "
        f"{link_stats['n_adult_not_in_household']:,} "
        f"({_rate_pct(link_stats['n_adult_not_in_household'], n_paired):.1f}%), "
        f"adult leg missing {link_stats['n_adult_leg_missing']:,} "
        f"({_rate_pct(link_stats['n_adult_leg_missing'], n_paired):.1f}%), "
        f"purpose not secondary {link_stats['n_purpose_not_secondary']:,} "
        f"({_rate_pct(link_stats['n_purpose_not_secondary'], n_paired):.1f}%); "
        "unlinked children keep the independent draw."
    )


def _passive_joint_link_table(df_persons_link, df_trips_original, *, surrogate_enabled,
                              max_gap_minutes, min_age_years, require_same_purpose):
    """The link table the two-pass composition consumes (issues #385 and #409).

    Plan-source identity links (ADR-0119, ``build_passive_joint_links``) plus, when
    ``surrogate_enabled``, the surrogate rescue (ADR-0127, ``rescue_with_surrogates``) for
    the children whose donor adult is absent from the synthetic household. Returns
    ``(links, link_stats, rescue_stats)``. With the rescue OFF the frame is the identity
    table itself, carrying exactly ``LINK_COLUMNS`` -- the pre-#409 table, byte for byte --
    and ``rescue_stats`` is None. With the rescue ON every row carries ``link_source``
    (``plan_source`` / ``surrogate``); the rescue's ``gap_minutes`` column is dropped here
    because ``_compose_two_pass`` and ``resolve_joint_anchors`` select columns by name and
    the two-pass wiring has no use for it (the run log line carries the gaps' summary).
    """
    from braunschweig.synthesis.locations.passive_joint_links import (
        LINK_SOURCE_PLAN_SOURCE, build_passive_joint_links, rescue_with_surrogates,
    )
    links, link_stats = build_passive_joint_links(df_persons_link, df_trips_original)
    if not surrogate_enabled:
        return links, link_stats, None
    surrogate_links, rescue_stats = rescue_with_surrogates(
        links, df_persons_link, df_trips_original, max_gap_minutes=max_gap_minutes,
        min_age_years=min_age_years, require_same_purpose=require_same_purpose)
    links = links.assign(link_source=LINK_SOURCE_PLAN_SOURCE)
    links = pd.concat([links, surrogate_links.drop(columns=["gap_minutes"])],
                      ignore_index=True)
    return links, link_stats, rescue_stats


def _passive_joint_surrogate_summary(link_stats, rescue_stats) -> str:
    """The stage's one-line surrogate RESCUE rate (issue #409), printed after the #385 line.

    A rescued child is anchored at a household surrogate's location instead of keeping the
    independent draw, so this is a primary-vs-fallback rate that must stay observable per run.
    WARNING when candidate activities existed for at least one eligible leg and still nothing
    was linked (CLAUDE.md fallback transparency rule 2); a rescue set whose legs all lack
    material (education/home children, no household activity) is a legitimate zero and stays
    plain. Pure: builds a string.
    """
    n = rescue_stats["n_rescue_candidates"]
    material = (n - rescue_stats["n_rescue_ineligible_child_purpose"]
                - rescue_stats["n_rescue_no_candidate_activity"])
    prefix = ("WARNING: " if n > 0 and rescue_stats["n_surrogate_linked"] == 0 and material > 0
              else "")
    total = link_stats["n_linked"] + rescue_stats["n_surrogate_linked"]
    return (
        f"[braunschweig.secondary_chainsolvers] {prefix}passive joint surrogate: "
        f"{rescue_stats['n_surrogate_linked']:,}/{n:,} adult-not-in-household legs re-pointed "
        f"to a household surrogate ({_rate_pct(rescue_stats['n_surrogate_linked'], n):.1f}%); "
        f"child purpose not secondary {rescue_stats['n_rescue_ineligible_child_purpose']:,}, "
        f"no admissible candidate activity {rescue_stats['n_rescue_no_candidate_activity']:,}, "
        f"gap exceeded {rescue_stats['n_rescue_gap_exceeded']:,}; total linked "
        f"{total:,}/{link_stats['n_passive_paired']:,} (plan-source {link_stats['n_linked']:,} "
        f"+ surrogate {rescue_stats['n_surrogate_linked']:,}). Unrescued children keep the "
        "independent draw."
    )


def _passive_joint_anchor_summary(n_linked_children, anchor_stats) -> str:
    """The stage's one-line pass-2 ANCHOR summary (issue #385).

    An unresolved link leaves the child on the independent draw, so an unresolved share at
    or above ``passive_joint_links.DEFAULT_UNRESOLVED_ANCHOR_WARNING_SHARE`` (the same
    threshold, and the same ``>=`` comparison, ``resolve_joint_anchors`` escalates on --
    imported, never copied) means the pass-1 output is probably incomplete and is flagged
    ``WARNING``. Pure: builds a string.
    """
    from braunschweig.synthesis.locations.passive_joint_links import (
        DEFAULT_UNRESOLVED_ANCHOR_WARNING_SHARE,
    )
    n_links = anchor_stats["n_links"]
    incomplete = n_links > 0 and (anchor_stats["n_unresolved"] / n_links
                                  >= DEFAULT_UNRESOLVED_ANCHOR_WARNING_SHARE)
    prefix = "WARNING: " if incomplete else ""
    return (
        f"[braunschweig.secondary_chainsolvers] {prefix}passive joint location: "
        f"{n_linked_children:,} linked children solved in pass 2; "
        f"{anchor_stats['n_resolved']:,}/{n_links:,} joint activities anchored at "
        f"the adult's placed location, {anchor_stats['n_unresolved']:,} unresolved "
        "-> independent draw."
    )


#: Config key: apply LEGACY_MODE_CDF_FACTORS to the purpose-resolved survey layers as well.
KEY_LEGACY_MODE_FACTORS = "secondary_distance_legacy_mode_factors"

#: Tilt of each mode's cumulative distribution, unitless (``_resample_cdf``; negative favours short
#: distances). Calibrated by upstream eqasim for Ile-de-France on mode-only layers.
LEGACY_MODE_CDF_FACTORS = dict(car=0.0, car_passenger=0.1, pt=0.5, bicycle=0.0, walk=-0.5)

#: RegioStaR type per municipality (columns ``commune_id`` = 8-digit AGS, ``regiostar7``).
REGION_TYPE_STAGE = "braunschweig.data.bbsr.regiostar"


def _adjusted_distance_distributions(distributions, *, legacy_mode_factors: bool):
    """Private copy of the cached layers, tilted by LEGACY_MODE_CDF_FACTORS where they belong.

    The factors were fitted to mode-only layers, which keep them. A purpose-resolved layer holds
    the survey's own distances and is left as observed unless ``legacy_mode_factors`` asks for the
    former behaviour (ADR-0260; the leisure factor was removed for the same reason, ADR-0034).
    """
    purpose_layered = bool(distributions) and "distributions" not in next(iter(distributions.values()))
    factors = LEGACY_MODE_CDF_FACTORS
    if purpose_layered and not legacy_mode_factors:
        factors = dict.fromkeys(LEGACY_MODE_CDF_FACTORS, 0.0)
    active = {mode: factor for mode, factor in factors.items() if factor}
    print(f"[braunschweig.secondary_chainsolvers] mode factors on the distance layers: {active or 'none'}")
    return _resample_distributions(distributions, factors)


def _require_shared_region_types(distributions, region_type_by_person) -> None:
    """Stop before any plan is built when no home region type has a factor in any layer.

    Region codes that never meet (a survey delivery coding the type differently from
    ``REGION_TYPE_STAGE``) would put every draw on the pooled layer. ``_report_region_factor_rate``
    sees that only after the whole solve; both sets are known here.
    """
    factor_types = {int(region) for modes in distributions.values() if "distributions" not in modes
                    for layer in modes.values() for region in layer.get("region_factors", {})}
    home_types = {int(region) for region in pd.unique(region_type_by_person.dropna())}
    if home_types.isdisjoint(factor_types):
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] the RegioStaR-7 types of the homes and of the distance layers "
            f"do not match: homes {sorted(home_types)}, region factors {sorted(factor_types)}. "
            "Every draw of the scaled modes would keep the pooled layer.")


def _region_type_by_person(context) -> pd.Series:
    """RegioStaR-7 type of each person's home municipality, indexed by ``person_id``."""
    from braunschweig.data.bbsr.regiostar import ars_to_ags8

    df_regions = context.stage(REGION_TYPE_STAGE)
    region_by_ags = pd.Series(df_regions["regiostar7"].to_numpy(),
                              index=df_regions["commune_id"].astype(str).map(ars_to_ags8))
    df_home = context.stage("synthesis.population.spatial.home.locations")
    region_by_household = pd.Series(
        df_home["commune_id"].astype(str).map(ars_to_ags8).map(region_by_ags).to_numpy(),
        index=df_home["household_id"])
    df_persons = context.stage("synthesis.population.sampled")
    return pd.Series(df_persons["household_id"].map(region_by_household).to_numpy(), index=df_persons["person_id"])


def _build_shared_solve_state(context, crs, mid_wege_loader=None):
    """Everything one solver pass needs that does not depend on WHICH persons it solves.

    Built exactly once per stage execution so that two passes (issue #385) share the same
    candidate set, deciders, distributions, worker settings and RNG. Returns a dict; the
    key names are the local variable names execute() used before the extraction.

    ``mid_wege_loader`` is the stage's one ``_shared_mid_wege_loader`` when execute() has
    already used it (the loop estimate of #679), so the MiD table is read once per run;
    None builds a fresh one.

    Nothing built here consumes the shared ``RandomState``, so building the candidate
    frame / locations_df / scorer spec here -- ahead of the first pass instead of after
    its plans, where execute() used to build them -- cannot change any drawn result. It
    only moves the candidate-flag fail-fast checks earlier.
    """
    distance_distributions = context.stage(
        "synthesis.population.spatial.secondary.distance_distributions"
    )
    # The LEGACY candidate frame stays a separate, named variable: it is the
    # solve and fallback frame on the OFF path only; with building potentials ON
    # both use the assembled REPLACE candidate set below.
    df_secondary_legacy = context.stage("synthesis.locations.secondary")
    df_secondary = df_secondary_legacy

    # A deep copy either way: the cached stage object (shared with the legacy locations
    # stage) is never mutated, so it can never be adjusted twice across consumers.
    distance_distributions = _adjusted_distance_distributions(
        distance_distributions, legacy_mode_factors=bool(context.config(KEY_LEGACY_MODE_FACTORS)))
    region_type_by_person = (
        _region_type_by_person(context) if _carries_region_factors(distance_distributions) else None)
    if region_type_by_person is not None:
        _require_shared_region_types(distance_distributions, region_type_by_person)

    # Escort distance-by-type (A3): synthesize per-type layers on the PRIVATE
    # resampled copy (never the shared cached stage object).
    escort_distance_factor_map = _build_escort_distance_factor_map(context)
    if escort_distance_factor_map is not None:
        distance_distributions = _synthesize_escort_type_layers(
            distance_distributions, escort_distance_factor_map)
        print(
            "[braunschweig.secondary_chainsolvers] escort distance-by-type: "
            + ", ".join(f"{a} x{f:.3f}" for a, f in escort_distance_factor_map.items())
            + " (SrV between-type structure on the MiD escort level; "
              "srv2023_escort_distance_factors.csv)"
        )

    random_seed = context.config("random_seed")
    random = np.random.RandomState(random_seed)
    leisure_corr = float(context.config("leisure_correction_factor"))

    chain_repair_settings = _chain_repair_settings(
        context.config(KEY_CHAIN_REPAIR), context.config(KEY_CHAIN_REPAIR_MAX_DRAWS), random_seed,
        context.config(KEY_CHAIN_REPAIR_MIXED_CHAINS))
    chain_repair_report = chain_repair_limits_m = None
    if chain_repair_settings.mode != "off":
        from braunschweig.matsim.simulation import plan_check_limits
        chain_repair_report = ChainRepairReport()
        # Straight-line metres, as the plan check measures a leg (plan_check.unfit_mode).
        chain_repair_limits_m = {
            plan_check_limits.WALK_MODE: float(context.config(plan_check_limits.KEY_WALK_MAX_DISTANCE_M)),
            plan_check_limits.BICYCLE_MODE: float(context.config(plan_check_limits.KEY_BICYCLE_MAX_DISTANCE_M))}

    # Tier 2 / Task 4: shop / leisure / other subtype deciders (each None when
    # its flag is OFF, so the leg loop and the candidate build stay
    # byte-identical). Built before solving so their MiD load /
    # probability-estimation logging happens exactly once, up front. The three share one
    # lazy MiD Wege loader, so the CSV is read once, not once per builder (audit 2026-11
    # package H, finding P5a-F7).
    if mid_wege_loader is None:
        from braunschweig.popsim.stage.config_keys import mid_leg_repair_options
        mid_wege_loader = _shared_mid_wege_loader(mid_leg_repair_options(context))
    shop_daily_split = bool(context.config("secondary_shop_daily_split"))
    shop_subtype_decider = _build_shop_subtype_decider(
        context, random_seed, mid_wege_loader=mid_wege_loader)
    leisure_subtype_split = bool(context.config("secondary_leisure_subtype_split"))
    leisure_subtype_decider = _build_leisure_subtype_decider(
        context, random_seed, mid_wege_loader=mid_wege_loader)
    other_subtype_split = bool(context.config("secondary_other_subtype_split"))
    other_subtype_decider = _build_other_subtype_decider(
        context, random_seed, mid_wege_loader=mid_wege_loader)
    # Release the MiD frame before the solve (execute() drops its own reference as well).
    del mid_wege_loader
    escort_purpose_on = bool(context.config("escort_purpose"))
    escort_location_decider = _build_escort_location_decider(context, random_seed)
    leisure_visit_building_potential = bool(context.config("leisure_visit_building_potential"))

    # SrV location types (issue #262, A2). The prerequisite guard runs HERE --
    # earlier than its sibling flag guards further below -- so a misconfigured
    # run fails before the pinned probability CSV is loaded and before any leg is
    # placed; the guard itself is pure and mirrors the identical one in the
    # secondary_candidates stage.
    srv_location_types_on = bool(context.config("secondary_srv_location_types"))
    _validate_srv_location_type_prerequisites(
        srv_location_types=srv_location_types_on,
        secondary_building_potentials=bool(context.config("secondary_building_potentials")),
        leisure_subtype_split=leisure_subtype_split,
        other_subtype_split=other_subtype_split,
        leisure_visit_building_potential=leisure_visit_building_potential,
    )
    srv_location_decider = _build_srv_location_decider(context, random_seed)

    fallback_strategy = (
        context.config("braunschweig.chainsolvers.fallback") or "rda"
    )
    fallback_strategy = fallback_strategy.lower()
    if fallback_strategy not in {"rda", "random"}:
        raise RuntimeError(
            f"[braunschweig.secondary_chainsolvers] unknown fallback "
            f"strategy {fallback_strategy!r} (expected 'rda' or 'random')."
        )

    # The RDA candidate index (3 KDTrees over the full secondary candidate set)
    # is expensive to build and is independent of the problems being placed, so
    # it is constructed at most ONCE and reused across both fallback calls
    # (unbounded chains and failed-bounded problems) -- and, since it lives in
    # the shared state, across both passes. It consumes no randomness, so
    # building it once instead of twice cannot change any drawn result. Built
    # lazily so the "random" strategy and the no-fallback case never pay for it.
    rda_index_cache: Dict[str, Any] = {}

    sec_enabled = context.config("secondary_building_potentials")
    scorer_spec = _build_scorer_spec(context, sec_enabled)
    # NOTE: the primary solve AND (when the flag is ON) the RDA/unbounded
    # fallback use the REPLACE candidates; only the OFF path falls back to the
    # legacy frame. The assembled set (gpkg sec_b_* buildings with retail,
    # leisure or errand potential + external centroids + residential visit rows) comes from the dedicated
    # secondary_candidates stage -- the SAME stage the facilities writer
    # consumes, so every realisable location id is guaranteed to exist as a
    # MATSim facility (2026-07-11 LinkAssignment fix).
    if sec_enabled:
        df_secondary = context.stage(
            "braunschweig.synthesis.locations.secondary_candidates")
    # The fallback frame: ON -> the REPLACE candidate set itself, because the
    # facilities writer only holds that id universe (legacy sec_<n> ids are no
    # longer candidates there, so a fallback placed on them would dangle and
    # fail validate_secondary_coverage); OFF -> the legacy frame, unchanged.
    df_fallback = df_secondary if sec_enabled else df_secondary_legacy
    print(
        "[braunschweig.secondary_chainsolvers] fallback candidate frame: "
        + ("REPLACE candidate set (secondary_building_potentials ON)"
           if sec_enabled else "legacy secondary frame")
        + f", {len(df_fallback):,} candidates"
    )
    # The residential visit candidates themselves are appended by the
    # secondary_candidates stage (df_secondary above already carries them when
    # the flag is ON); _build_locations_df below still needs the flag for the
    # offers_visit/pot_visit schema wiring and its own fail-fast check.
    _validate_candidate_flag_prerequisites(
        sec_enabled=sec_enabled,
        shop_daily_split=shop_daily_split,
        leisure_subtype_split=leisure_subtype_split,
        other_subtype_split=other_subtype_split,
        leisure_visit_building_potential=leisure_visit_building_potential,
        escort_purpose_on=escort_purpose_on,
    )

    locations_df = _build_locations_df(
        df_secondary, with_potentials=sec_enabled,
        shop_daily_split=shop_daily_split,
        leisure_subtype_split=leisure_subtype_split,
        other_subtype_split=other_subtype_split,
        leisure_visit_building_potential=leisure_visit_building_potential,
        escort_purpose=escort_purpose_on,
        srv_location_types=srv_location_types_on,
    )
    # Per-activity weights only for types a candidate offers (no map, the default, skips this).
    if scorer_spec is not None and scorer_spec["activity_weights"]:
        scorer_spec = restrict_activity_weights_to_candidates(
            scorer_spec, offered_activity_types(locations_df))

    solver_name = context.config("braunschweig.chainsolvers.solver") or DEFAULT_CHAIN_SOLVER

    parallel_enabled = bool(context.config("braunschweig.chainsolvers.parallel"))
    # chainsolvers.processes (when set) overrides the synpp `processes` count; either
    # honours the auto sentinel (0/null/"auto") so the chain solver scales with the
    # box under BOTH ceilings ADR-0126 applies at stage start (effective_chainsolver_
    # workers, called from _solve_problem_set): the CORE budget, as before, and now
    # also the MEMORY budget net of this process's live RSS, divided by the measured
    # per-worker footprint (worker_memory_gb, read just below). A key left unset
    # (None) defers to `processes`. Resolved to ONE requested worker count here (the
    # pass only caps it at the person count it actually solves and applies the live
    # memory bound).
    configured_procs = context.config("braunschweig.chainsolvers.processes")
    if configured_procs is None:
        configured_procs = context.config("processes")
    # Measured per-worker memory footprint for the ceiling above (ADR-0126). Read
    # once here, like configured_procs, so both passes of the two-pass mode (#385)
    # apply the identical bound. Validated eagerly (not left for effective_chainsolver_
    # workers to discover) so a misconfigured value is reported against the key
    # that caused it rather than surfacing deep inside the resource resolver.
    worker_memory_gb = float(context.config(resources.KEY_CHAINSOLVER_WORKER_MEMORY_GB))
    if worker_memory_gb <= 0:
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] "
            f"{resources.KEY_CHAINSOLVER_WORKER_MEMORY_GB} must be a positive number "
            f"of gigabytes, got {worker_memory_gb!r}."
        )
    shard_attempts = _resolve_shard_attempts(
        context.config("braunschweig.chainsolvers.shard_attempts"))
    # SCIENTIFIC, unlike configured_procs above: the shard count fixes the
    # partition and every shard's rng seed, so it -- not the worker count --
    # determines the parallel result. Read once here (like shard_attempts) so
    # both passes of the two-pass mode use the identical partition.
    n_shards = _resolve_chain_shards(context.config("braunschweig.chainsolvers.shards"))
    if parallel_enabled and n_shards == 1:
        # The parallel/serial gate (_solve_problem_set) tests n_shards > 1, so this
        # configuration takes the SERIAL path (a single shard seeded directly with
        # base_seed) rather than a sharded parallel path (which would seed shard 0
        # via _derive_shard_seed(base_seed, 0) -- a DIFFERENT value). Nothing else in
        # the log names the shard count as the reason, so state it here explicitly
        # (CLAUDE.md: no silent fallbacks).
        print(
            "[braunschweig.secondary_chainsolvers] WARNING: braunschweig.chainsolvers.shards "
            "is 1 while braunschweig.chainsolvers.parallel is enabled -- this run takes the "
            "SERIAL single-shard path, whose secondary-location realisation differs from any "
            "run with braunschweig.chainsolvers.shards > 1."
        )

    # Only what a pass (or execute()'s consolidated reporting) actually reads. The seven
    # flag booleans used above -- shop_daily_split, leisure_subtype_split,
    # other_subtype_split, escort_purpose_on, leisure_visit_building_potential,
    # srv_location_types_on, sec_enabled -- are deliberately NOT exported: they steer the
    # decider/candidate construction that happens HERE, and every consumer downstream
    # branches on the built object (a decider is None exactly when its flag is OFF), so
    # exporting them would create a second, drift-prone copy of the same fact.
    return {
        "distance_distributions": distance_distributions,
        "fixed_anchor_distances": (context.config("secondary_distance_by_purpose")
                                   and context.config("secondary_fixed_anchor_distances")),
        "chain_repair": chain_repair_settings,
        # ONE report object per stage run: both placement passes add to it. None with mode off.
        "chain_repair_report": chain_repair_report,
        "chain_repair_limits_m": chain_repair_limits_m,
        # ONE accumulator per stage run (issue #818): every plan build adds its count of the legs
        # that do not fit their travel time; empty until the first plan build. Mutated in place, so
        # the per-pass copies of this dict (two-pass mode) add to the same counts.
        "speed_fit_counts": {},
        # Scope of that count: the chains without an origin or a destination (unbounded) take their
        # lengths in the fallback placer and are outside it; their number is summed over the passes.
        "speed_fit_unbounded": {"n_chains": 0, "n_legs": 0},
        "region_type_by_person": region_type_by_person,
        "leisure_corr": leisure_corr,
        "random": random,
        "shop_subtype_decider": shop_subtype_decider,
        "leisure_subtype_decider": leisure_subtype_decider,
        "other_subtype_decider": other_subtype_decider,
        "escort_location_decider": escort_location_decider,
        "escort_distance_factor_map": escort_distance_factor_map,
        "srv_location_decider": srv_location_decider,
        "fallback_strategy": fallback_strategy,
        "rda_index_cache": rda_index_cache,
        "df_secondary": df_secondary,
        "df_secondary_legacy": df_secondary_legacy,
        "df_fallback": df_fallback,
        "scorer_spec": scorer_spec,
        "locations_df": locations_df,
        "solver_name": solver_name,
        "parallel_enabled": parallel_enabled,
        "configured_procs": configured_procs,
        "worker_memory_gb": worker_memory_gb,
        "shard_attempts": shard_attempts,
        "n_shards": n_shards,
        "crs": crs,
    }


def _attach_region_types(problems, region_type_by_person) -> None:
    """Give every problem the region type of its person's home; a person without one raises.

    The problem carries it, because the fallback samples its distances from the same problems.
    """
    regions = region_type_by_person.reindex([problem["person_id"] for problem in problems]).to_numpy()
    unknown = pd.isna(regions)
    if unknown.any():
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {int(unknown.sum())} of {len(problems)} assignment problems "
            f"belong to persons whose home municipality has no RegioStaR region type ({REGION_TYPE_STAGE}); "
            "secondary_distance_region_factors needs one for every home.")
    for problem, region in zip(problems, regions):
        problem["region_type"] = int(region)


def _build_plans_for_pass(problems, shared):
    """Keep the production passes and the scorer calibration on the same sampling rules."""
    if shared.get("region_type_by_person") is not None:
        _attach_region_types(problems, shared["region_type_by_person"])
    return _build_plans_df(
        problems, shared["distance_distributions"], shared["leisure_corr"], shared["random"],
        shop_subtype_decider=shared["shop_subtype_decider"],
        leisure_subtype_decider=shared["leisure_subtype_decider"],
        other_subtype_decider=shared["other_subtype_decider"],
        escort_location_decider=shared["escort_location_decider"],
        escort_distance_by_type=shared["escort_distance_factor_map"] is not None,
        srv_location_decider=shared["srv_location_decider"],
        fixed_anchor_distances=shared["fixed_anchor_distances"],
        passive_anchor_purposes=shared.get("passive_anchor_purposes"),
        chain_repair=shared.get("chain_repair"),
        chain_repair_report=shared.get("chain_repair_report"),
        chain_repair_limits_m=shared.get("chain_repair_limits_m"),
    )


def _add_speed_fit_counts(shared, plans_df, problems, unbounded_idx=()) -> None:
    """Add the count of one plan build to ``shared["speed_fit_counts"]`` (issue #818); reporting only.

    Reads the desired distances and the problems, never the random stream. A state without the
    accumulator (hand-built test states; ``_build_shared_solve_state`` always creates it) is skipped.

    Scope: ``plans_df`` holds the bounded chains only. The chains in ``unbounded_idx`` (no origin or no
    destination) get their lengths in the fallback placer (``fallback._fallback_place``), outside the
    count; their number of chains and legs is added to ``shared["speed_fit_unbounded"]`` so the report
    states what the count leaves out.
    """
    accumulated = shared.get("speed_fit_counts")
    if accumulated is None:
        return
    left_out = shared.get("speed_fit_unbounded")
    if left_out is not None:
        left_out["n_chains"] += len(unbounded_idx)
        left_out["n_legs"] += sum(len(problems[index]["modes"]) for index in unbounded_idx)
    part = speed_fit.speed_fit_counts(plans_df, problems, shared["distance_distributions"])
    merged = speed_fit.merge_speed_fit_counts(accumulated, part)
    accumulated.clear()
    accumulated.update(merged)


def _report_speed_fit(counts, unbounded=None) -> dict:
    """Log, per mode, the legs above the survey's 99 % speed of their band; return the report block.

    ``counts`` holds every plan build of the run (``speed_fit.speed_fit_counts``, merged) and covers
    the legs of the bounded chains only; ``unbounded`` (``{"n_chains", "n_legs"}``, summed over the
    passes) states the chains left out, which take their lengths in the fallback placer. It is logged
    and stored in the block under ``unbounded_chains_left_out``. One line
    per mode gives the legs above the reference next to the 1 % expected among the rated legs, and
    the legs that could not be rated with their reason. A mode with legs and none of them rated is a
    WARNING: its count says nothing (no reference in the distance layers, or no travel times).
    """
    tag = "[braunschweig.secondary_chainsolvers]"
    for mode, cell in counts["by_mode"].items():
        n_rated = cell["n_rated"]
        share = f"{100.0 * cell['n_above_p99'] / n_rated:.2f}" if n_rated else "n/a"
        prefix = "WARNING: " if cell["n_legs"] and not n_rated else ""
        print(f"{tag} {prefix}speed fit {mode}: {cell['n_above_p99']:,} of {n_rated:,} rated legs above the "
              f"survey's 99 % speed of their travel-time band ({share} %, expected 1 %); not rated: "
              f"{cell['n_without_travel_time']:,} without a travel time, {cell['n_without_reference']:,} "
              "without a reference", flush=True)
    block = dict(counts)
    if unbounded is not None:
        print(f"{tag} the count covers bounded chains only; left out: {unbounded['n_chains']:,} unbounded chains "
              f"({unbounded['n_legs']:,} legs), placed by the fallback placer", flush=True)
        block["unbounded_chains_left_out"] = dict(unbounded)
    return block


def _solve_problem_set(df_trips_pass, df_primary, activity_anchors, shared, *, pass_label=""):
    """Enumerate, plan, solve and place the assignment problems of ONE set of persons.

    The body is execute()'s former solve section moved verbatim; the RNG call order is
    unchanged (distance draws in _build_plans_df, then the unbounded fallback, then the
    base_seed draw, then the failed-bounded fallback), so a single call over all persons
    is byte-identical to the pre-extraction stage. ``pass_label`` prefixes the progress
    prints when non-empty (two-pass mode, issue #385). Returns
    ``(df_locations, df_convergence, report)`` with report keys ``n_problems``,
    ``n_unbounded``, ``n_failed_bounded``, ``subtype_stats``, ``desired_by_category``,
    ``n_plan_rows``.

    The draw-rate log and the consolidated fallback accounting are deliberately NOT
    printed here: they are reported ONCE by execute() over the summed reports of all
    passes.
    """
    # Read once from the shared state so the moved solve section below stays verbatim.
    distance_distributions = shared["distance_distributions"]
    leisure_corr = shared["leisure_corr"]
    random = shared["random"]
    leisure_subtype_decider = shared["leisure_subtype_decider"]
    escort_location_decider = shared["escort_location_decider"]
    srv_location_decider = shared["srv_location_decider"]
    fallback_strategy = shared["fallback_strategy"]
    rda_index_cache = shared["rda_index_cache"]
    df_secondary = shared["df_secondary"]
    df_fallback = shared["df_fallback"]
    scorer_spec = shared["scorer_spec"]
    locations_df = shared["locations_df"]
    solver_name = shared["solver_name"]
    parallel_enabled = shared["parallel_enabled"]
    configured_procs = shared["configured_procs"]
    worker_memory_gb = shared["worker_memory_gb"]
    shard_attempts = shared["shard_attempts"]
    n_shards = shared["n_shards"]
    crs = shared["crs"]

    def _run_fallback(problem_indices):
        if not problem_indices:
            return [], []
        if fallback_strategy == "rda":
            if "index" not in rda_index_cache:
                # Pinned to df_fallback (REPLACE set when building potentials
                # are ON, legacy frame otherwise), so the candidate set is
                # deterministic regardless of call order and every placed id
                # exists in the facilities writer's id universe.
                rda_index_cache["index"] = _build_rda_candidate_index(df_fallback)
            return _rda_fallback_place(
                problems, problem_indices, rda_index_cache["index"],
                distance_distributions, leisure_corr, random, crs,
                pass_label=pass_label,
            )
        return _fallback_place(
            problems, problem_indices, df_fallback, random, crs,
            pass_label=pass_label,
        )

    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} enumerating "
        "assignment problems..."
    )
    t0 = time.time()
    problems = list(find_assignment_problems(
        df_trips_pass, df_primary, activity_anchors=activity_anchors,
    ))
    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} {len(problems):,} problems "
        f"in {time.time() - t0:.1f}s — building chainsolvers plans..."
    )

    plans_df, problem_meta, unbounded_idx, subtype_stats, desired_by_category = _build_plans_for_pass(
        problems, shared)
    _add_speed_fit_counts(shared, plans_df, problems, unbounded_idx)
    if escort_location_decider is None and len(plans_df) and \
            (plans_df["to_act_type"] == "escort").any():
        raise RuntimeError(
            "[braunschweig.secondary_chainsolvers] plans contain 'escort' legs but "
            "escort_purpose is OFF in this stage -- the donor mapping and the "
            "chainsolver must be driven by the SAME escort_purpose config key."
        )
    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} bounded problems: "
        f"{len(problem_meta):,}; unbounded (fallback): {len(unbounded_idx):,}"
    )
    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} fallback strategy: "
        f"{fallback_strategy}"
    )

    fallback_rows, fallback_conv = _run_fallback(unbounded_idx)

    if len(plans_df) == 0:
        print(
            f"[braunschweig.secondary_chainsolvers]{pass_label} no bounded legs to place; "
            "returning fallback-only result."
        )
        # Task 6, issue #127: no bounded legs at all -> no "leisure_excursion"
        # legs either; still print the (0/0) line so the rate stays
        # observable on this early-return path too (no silent gap).
        if leisure_subtype_decider is not None:
            print(_with_pass_label(_excursion_boundary_clip_summary(0, 0), pass_label),
                  flush=True)
        df_loc = gpd.GeoDataFrame(
            pd.DataFrame.from_records(
                fallback_rows,
                columns=["person_id", "activity_index", "location_id", "geometry"],
            ),
            geometry="geometry", crs=crs,
        )
        df_conv = pd.DataFrame.from_records(
            fallback_conv, columns=["valid", "size"]
        )
        # No bounded problems -> carla placed nothing; every problem went to the
        # fallback, which execute()'s consolidated accounting reports as such.
        # Unlike the pre-extraction inline code, which RETURNED the stage output here,
        # execute() continues after this return: the #201 linked_location_rows are still
        # appended and the success rate is still printed even on this path. That is
        # intended -- the escort-linked rows used to be dropped silently -- and is
        # unreachable on a real run, where bounded legs always exist.
        return df_loc, df_conv, {
            "n_problems": len(problems),
            "n_unbounded": len(unbounded_idx),
            "n_failed_bounded": 0,
            "subtype_stats": subtype_stats,
            "desired_by_category": desired_by_category,
            "n_plan_rows": 0,
        }

    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} {len(plans_df):,} plan rows; "
        f"building chainsolvers context..."
    )

    _report_excursion_boundary_clip(
        plans_df, problems, df_secondary,
        leisure_subtype_decider=leisure_subtype_decider,
        srv_location_decider=srv_location_decider,
        pass_label=pass_label,
    )

    # One base seed drawn from the deterministic RandomState. Drawing exactly
    # once per pass (as the legacy single cs.setup did) preserves the RNG stream
    # for the downstream fallback, so the serial path stays byte-identical.
    base_seed = int(random.randint(0, 2**31 - 1))

    # Drop helper columns chainsolvers does not expect (issue #262 adds the
    # ON-path-only DISTANCE_LABEL_COLUMN to that set).
    plans_for_cs = _plans_frame_for_solver(plans_df)
    unique_persons = plans_for_cs["unique_person_id"].drop_duplicates().to_list()
    n_total = len(unique_persons)

    # The requested worker count is resolved once in the shared state; only the cap at
    # the number of persons this pass actually solves is per pass. ADR-0126: bounded
    # by BOTH the core budget and the measured per-worker memory footprint against
    # this process's LIVE RSS (the worker pool is forked from it), not by cores alone.
    n_workers = resources.effective_chainsolver_workers(configured_procs, worker_memory_gb)
    n_workers = max(1, min(n_workers, n_total)) if n_total else 1
    # Gate on the SHARD count, not the worker count: a run with a single worker
    # must still produce the sharded realisation, otherwise the result would
    # depend on the machine again through the back door.
    run_parallel = parallel_enabled and n_shards > 1 and n_total > 0

    # The configured shard count is a CEILING at the number of persons this pass
    # actually solves: _make_person_shards caps it at len(unique_persons), so a
    # small pass runs FEWER shards than configured. That cap is deterministic (it
    # depends on the population, not on the machine), so reproducibility holds --
    # but braunschweig.chainsolvers.shards is a RESULT-DETERMINING key, and the
    # headline print used to assert the configured value while a different
    # partition ran ("parallel, 62 shards / 8 workers" for a 10-person pass that
    # produced 10 shards). Compute the effective count here, print THAT, and say
    # so explicitly when it differs (CLAUDE.md: no silent adjustments).
    effective_n_shards = max(1, min(n_shards, n_total)) if n_total else 1
    if run_parallel and effective_n_shards != n_shards:
        print(
            f"[braunschweig.secondary_chainsolvers]{pass_label} WARNING: "
            f"braunschweig.chainsolvers.shards is {n_shards:,} but this pass solves only "
            f"{n_total:,} persons, so the partition has {effective_n_shards:,} shard(s), "
            f"not {n_shards:,} -- each shard needs at least one person. The realisation "
            f"of this pass is the one for {effective_n_shards:,} shards, NOT the one the "
            f"configured shard count would produce on a larger population. Production "
            f"scale is unaffected (n_total far exceeds the shard count); this happens on "
            f"fixture, smoke and single-Kreis runs.",
            flush=True,
        )

    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} running cs.solve() "
        f"({'parallel, %d shards / %d workers' % (effective_n_shards, n_workers) if run_parallel else 'serial'}; "
        f"{n_total:,} persons)...",
        flush=True,
    )
    t0 = time.time()

    if run_parallel:
        result_df, failed_problem_idx = _solve_chains_parallel(
            plans_for_cs, unique_persons, locations_df, solver_name,
            base_seed, n_workers, t0, scorer_spec,
            shard_attempts=shard_attempts,
            n_shards=n_shards,
        )
    else:
        # Serial path: a single shard over all persons seeded with base_seed, so
        # the chunked solve loop is byte-identical to the pre-parallel behaviour.
        _init_chain_worker(locations_df, solver_name, scorer_spec)
        _shard_idx, result_df, failed_problem_idx = _solve_person_shard(
            (0, unique_persons, plans_for_cs, base_seed)
        )
        if result_df is None:
            result_df = _empty_chain_result_df()

    n_failed = len(failed_problem_idx)

    # Route failed bounded problems through the configured fallback.
    extra_rows, extra_conv = _run_fallback(failed_problem_idx)
    fallback_rows = list(fallback_rows) + extra_rows
    fallback_conv = list(fallback_conv) + extra_conv
    print(
        f"[braunschweig.secondary_chainsolvers]{pass_label} cs.solve() finished in "
        f"{time.time() - t0:.1f}s; "
        f"persons solved={n_total - n_failed:,}, failed={n_failed:,}",
        flush=True,
    )

    df_locations, df_convergence = _extract_locations(
        result_df, problem_meta, df_secondary, crs,
    )

    # Append fallback rows for unbounded chains.
    if fallback_rows:
        df_fb = gpd.GeoDataFrame(
            pd.DataFrame.from_records(
                fallback_rows,
                columns=["person_id", "activity_index", "location_id", "geometry"],
            ),
            geometry="geometry", crs=crs,
        )
        df_locations = pd.concat([df_locations, df_fb], ignore_index=True)
    if fallback_conv:
        df_convergence = pd.concat(
            [df_convergence, pd.DataFrame.from_records(fallback_conv, columns=["valid", "size"])],
            ignore_index=True,
        )

    return df_locations, df_convergence, {
        "n_problems": len(problems),
        "n_unbounded": len(unbounded_idx),
        "n_failed_bounded": n_failed,
        "subtype_stats": subtype_stats,
        "desired_by_category": desired_by_category,
        "n_plan_rows": len(plans_df),
    }


def _sum_subtype_stats(reports):
    """Per-key sum of the passes' subtype counters (one pass -> the same counts)."""
    total: Dict[str, int] = {}
    for report in reports:
        for key, value in report["subtype_stats"].items():
            total[key] = total.get(key, 0) + int(value)
    return total


def _concat_desired_by_category(reports):
    """Per-category concatenation of the passes' desired distances (km)."""
    merged: Dict[str, List[float]] = {}
    for report in reports:
        for key, values in report["desired_by_category"].items():
            merged.setdefault(key, []).extend(values)
    return merged


def _concat_non_empty(frames):
    """``pd.concat(frames, ignore_index=True)`` over the frames that have rows.

    Empty frames are dropped first: pandas derives the result dtype from ALL entries, so an empty
    solver result (whose columns carry no dtype information) would coerce the columns of the stage
    output to object -- the bool ``valid`` of the convergence frame, and ``person_id`` /
    ``activity_index`` of the location rows, which the loop restore (#679) then reads as objects.
    pandas deprecates exactly that coercion. Every frame empty -> concat them anyway, which yields
    the empty result frame with its columns.
    """
    non_empty = [frame for frame in frames if len(frame)]
    return pd.concat(non_empty or frames, ignore_index=True)


def _compose_two_pass(df_trips, df_primary, escort_activity_anchors, links, shared, *,
                      solve=None):
    """Two solver passes (issue #385, ADR-0119): adults and unlinked persons first, then the
    linked children with their joint activities anchored at the adults' placed locations.

    ``links`` is the table from ``passive_joint_links.build_passive_joint_links``. Pass-1
    persons are everybody NOT appearing as a linked child; their #201 escort anchors travel
    with them. After pass 1 the adults' placed rows resolve the children's anchors
    (``resolve_joint_anchors``); the children's trips get the fixed purpose
    ``passive_linked`` on both sides of each anchored activity and are solved in pass 2
    with the escort anchors of pass-2 persons plus the joint anchors. The anchored child
    rows (adult location_id + geometry) are appended; unresolved links leave the child on
    the ordinary draw path (counted). With no links, pass 1 covers everybody and pass 2 is
    skipped. ``solve`` defaults to :func:`_solve_problem_set` (injectable for tests).
    Returns ``(df_locations, df_convergence, reports, anchor_stats)``.
    """
    from braunschweig.synthesis.locations.passive_joint_links import (
        PASSIVE_LINKED_PURPOSE, resolve_joint_anchors,
    )
    if solve is None:
        solve = _solve_problem_set
    crs = shared["crs"]
    pass2_persons = set(links["child_person_id"].tolist())
    in_pass2 = df_trips["person_id"].isin(pass2_persons).to_numpy()

    def _anchors_for(person_filter):
        if escort_activity_anchors is None:
            return None
        return {key: point for key, point in escort_activity_anchors.items()
                if person_filter(key[0])}

    df_loc_1, df_conv_1, report_1 = solve(
        df_trips[~in_pass2], df_primary, _anchors_for(lambda p: p not in pass2_persons),
        shared, pass_label=" [pass 1/2: adults + unlinked]" if pass2_persons else "")
    if not pass2_persons:
        return df_loc_1, df_conv_1, [report_1], {"n_links": 0, "n_resolved": 0, "n_unresolved": 0}

    anchor_rows, anchor_stats = resolve_joint_anchors(links, df_loc_1)
    anchors_2 = _anchors_for(lambda p: p in pass2_persons) or {}
    anchors_2.update({(row.person_id, row.activity_index): row.geometry
                      for row in anchor_rows.itertuples(index=False)})
    child_trips = df_trips[in_pass2]
    trips_2 = rewrite_anchored_activities(child_trips, anchor_rows, PASSIVE_LINKED_PURPOSE)
    if shared.get("fixed_anchor_distances"):
        # Preserve the child's own destination, which can differ from the adult's.
        # Positional selection also works with repeated trip frame indices.
        linked = trips_2["following_purpose"].eq(PASSIVE_LINKED_PURPOSE).to_numpy()
        original = child_trips.loc[linked, ["person_id", "trip_index", "following_purpose"]]
        shared = dict(shared, passive_anchor_purposes={
            (person, trip + 1): purpose
            for person, trip, purpose in original.itertuples(index=False, name=None)
        })
    df_loc_2, df_conv_2, report_2 = solve(
        trips_2, df_primary, anchors_2, shared, pass_label=" [pass 2/2: linked children]")

    frames = [df_loc_1, df_loc_2]
    if len(anchor_rows):
        frames.append(gpd.GeoDataFrame(anchor_rows, geometry="geometry", crs=crs))
    df_locations = gpd.GeoDataFrame(_concat_non_empty(frames), geometry="geometry", crs=crs)
    df_convergence = _concat_non_empty([df_conv_1, df_conv_2])
    print(_passive_joint_anchor_summary(len(pass2_persons), anchor_stats), flush=True)
    return df_locations, df_convergence, [report_1, report_2], anchor_stats


#: Stage report in the stage directory (``context.path()``): the block ``loops`` while
#: ``secondary_loop_zero_displacement`` is ON (issue #679), the block ``chain_repair`` while
#: ``secondary_chain_repair`` is not ``off`` (issue #818), and the block ``speed_fit`` (the count of
#: legs that do not fit their travel time, ``speed_fit.speed_fit_counts``) whenever a plan was built.
STAGE_REPORT_FILENAME = "secondary_locations_report.json"


def _write_stage_report(context, blocks: Dict[str, Any]) -> None:
    """Write the report ``blocks`` of this run to ``STAGE_REPORT_FILENAME``; no block, no file."""
    if not blocks:
        return
    path = Path(context.path()) / STAGE_REPORT_FILENAME
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(blocks, handle, indent=2, sort_keys=True)


def _flag_loop_trips(context, df_trips, mid_wege_loader):
    """Flag the trips that lead into a stroll or dog walk (issue #679, ``loops.flag_loops``).

    Runs on the ORIGINAL trips, before any rewrite of this stage. The probability for legs without
    a detail code is estimated on the MiD Wege table of ``mid_wege_loader`` (the stage's shared
    loader, so the table is read once) in the universe of the leisure subtype decider: the same
    ``secondary_distance_min_obs``, weekday restriction and codeplan sentinels. The draw has its
    own stream, ``random_seed + loops.LOOP_SEED_OFFSET``, so it consumes nothing of the solver's
    stream.

    The strolls are then split (``loops.out_and_back_strolls``): a stroll from home whose
    person's next diary trip goes home is out-and-back and stays on the solver like any leisure
    leg; every other stroll is a loop. The trips must carry ``loops.SYNTHETIC_CLOSURE_COLUMN``
    (``ValueError`` naming it otherwise).

    Returns ``(is_stroll, is_loop, flag_stats)``: the stroll flags of ``flag_loops``, the loop
    flags (``is_stroll & ~out_and_back``), both on ``df_trips.index``, and the statistics of
    ``flag_loops`` with two more per-mode counts: ``out_and_back`` (the out-and-back strolls) and
    ``loops_followed_by_synthetic_closure`` (the loops whose next trip is the plan repair's
    invented home trip: a stroll from home followed only by that trip is a loop, because the
    diary recorded no way home after it).
    """
    from braunschweig.popsim.stage.config_keys import (
        KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS, KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
    )
    if loops.SYNTHETIC_CLOSURE_COLUMN not in df_trips.columns:
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {loops.KEY_ENABLED} needs the column "
            f"{loops.SYNTHETIC_CLOSURE_COLUMN} on synthesis.population.trips.final (written by "
            "braunschweig.popsim.plan_validation.PlanValidator) to tell a diary way home from the "
            "plan repair's invented one.")
    probabilities = loops.estimate_loop_probabilities(
        mid_wege_loader(context.config("braunschweig.population.popsim.mid_dir")),
        min_obs=int(context.config("secondary_distance_min_obs")),
        weekday_only=bool(context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY)),
        codeplan_sentinels=bool(context.config(KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS)))
    random = np.random.RandomState(int(context.config("random_seed")) + loops.LOOP_SEED_OFFSET)
    is_stroll, flag_stats = loops.flag_loops(df_trips, probabilities, random)
    out_and_back = loops.out_and_back_strolls(df_trips, is_stroll)
    is_loop = (is_stroll & ~out_and_back).astype(bool)
    after_closure = is_loop & loops.next_trip_is_synthetic_closure(df_trips)

    def per_mode(mask):
        return {mode: int((mask & (df_trips["mode"] == mode)).sum())
                for mode in sorted(loops.LOOP_MODES)}

    flag_stats = {**flag_stats, "out_and_back": per_mode(out_and_back),
                  "loops_followed_by_synthetic_closure": per_mode(after_closure)}
    n_strolls = int(is_stroll.sum())
    logger.info(
        "[braunschweig.secondary_chainsolvers] strolls and dog walks: %d flagged; %d (%.1f%%) "
        "out-and-back from home (placed by the solver), %d (%.1f%%) loops (placed at the "
        "activity they start from unless kept), of which %d followed only by the plan repair's "
        "invented home trip", n_strolls, int(out_and_back.sum()),
        100.0 * _rate(int(out_and_back.sum()), n_strolls), int(is_loop.sum()),
        100.0 * _rate(int(is_loop.sum()), n_strolls), int(after_closure.sum()))
    return is_stroll, is_loop, flag_stats


def _linked_activity_keys(activity_anchors, linked_location_rows, portal_location_rows,
                          links) -> set:
    """``(person_id, activity_index)`` of every activity this stage fixes or links by its index.

    The keys of ``activity_anchors`` (escort links and portal gates), the rows of the #201 linked
    escort rows and of the #442 portal rows, and BOTH sides (child and adult) of every #385
    passive joint link, all in the numbering of the original trips.
    ``loops.select_collapsible_loops`` keeps a loop whose own activity is one of them.
    """
    keys = set()
    if activity_anchors:
        keys.update(activity_anchors)
    for rows in (linked_location_rows, portal_location_rows):
        if rows is not None and len(rows):
            keys.update(zip(rows["person_id"].tolist(), rows["activity_index"].tolist()))
    if links is not None and len(links):
        for side in ("child", "adult"):
            keys.update(zip(links[f"{side}_person_id"].tolist(),
                            links[f"{side}_activity_index"].tolist()))
    return keys


class _LoopCollapse(NamedTuple):
    """The collapsed trips with everything the solve and the restore need (issue #679).

    ``activity_anchors``, ``linked_location_rows``, ``portal_location_rows`` and ``links`` are the
    stage's anchors and links with the indices of the collapsed persons in the collapsed
    numbering; ``counts`` is what the stage report needs."""
    trips: pd.DataFrame
    index_map: pd.DataFrame
    loop_table: pd.DataFrame
    counts: dict
    activity_anchors: Any
    linked_location_rows: Any
    portal_location_rows: Any
    links: Any


def _require_no_loop_origin_outside(df_trips, loop_table) -> None:
    """Raise when a collapsed loop starts at an outside stay (#442).

    ``loops.select_collapsible_loops`` keeps such a loop on the solver; collapsed, it would copy
    the gate's ``portal_*`` id, a road crossing, onto a leisure activity. The loop table names an
    outside origin ``secondary`` (it is no primary purpose), so the origin's own purpose is read
    from ``df_trips`` (the uncollapsed trips): activity ``k`` is the ``preceding_purpose`` of trip
    ``k``, and the trip leaving a loop's origin is the first loop trip of its run.
    """
    if not len(loop_table):
        return
    from braunschweig.synthesis.portal_trips.config_keys import OUTSIDE_PURPOSE
    trips = df_trips[df_trips["person_id"].isin(loop_table["person_id"].unique())]
    purpose_of_activity = trips.set_index(["person_id", "trip_index"])["preceding_purpose"]
    origin_purpose = purpose_of_activity.reindex(pd.MultiIndex.from_arrays(
        [loop_table["person_id"], loop_table["origin_activity_index"]]))
    from_outside = (origin_purpose == OUTSIDE_PURPOSE).to_numpy()
    if from_outside.any():
        examples = list(zip(loop_table.loc[from_outside, "person_id"].tolist(),
                            loop_table.loc[from_outside, "activity_index"].tolist(),
                            loop_table.loc[from_outside, "origin_activity_index"].tolist()))[:5]
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {int(from_outside.sum())} collapsed loops start "
            f"at an {OUTSIDE_PURPOSE} stay and would copy its portal gate; such a loop must stay on "
            "the solver (loops.select_collapsible_loops). First (person_id, activity_index, "
            f"origin_activity_index): {examples}.")


def _collapse_loops_and_move_anchors(df_trips, is_loop, *, activity_anchors,
                                     linked_location_rows, portal_location_rows,
                                     links) -> _LoopCollapse:
    """Take the collapsible loops out of ``df_trips`` and move the anchors to the collapsed chains.

    ``df_trips`` is the trips table after the #201 escort rewrite (same index as the original
    trips, on which ``is_loop`` was computed); the anchors, the linked escort and portal rows and
    the passive joint links were all built on the original activity indices.

    1. ``loops.select_collapsible_loops`` keeps on the solver a loop whose activity is anchored
       or linked itself and the first loop after an outside stay; every other flagged loop is
       collapsible, whatever else the person's chain holds.
    2. ``loops.collapse_loops`` takes the collapsible loops out of every person's chain.
    3. The anchor keys, the rows and BOTH sides of the links move to the collapsed numbering
       (``loops.to_collapsed_*``); an anchored or linked activity that was collapsed raises there.

    Fails fast (``ValueError``) when the number of collapsed loops differs from the number of
    collapsible flags, and when a collapsed loop starts at an outside stay
    (:func:`_require_no_loop_origin_outside`). Returns a :class:`_LoopCollapse`.
    """
    linked_keys = _linked_activity_keys(activity_anchors, linked_location_rows,
                                        portal_location_rows, links)
    to_collapse, kept_counts = loops.select_collapsible_loops(df_trips, is_loop, linked_keys)
    collapsed, index_map, loop_table = loops.collapse_loops(df_trips, to_collapse)
    n_collapsible = int(to_collapse.sum())
    if len(loop_table) != n_collapsible:
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {n_collapsible} loops were selected for the "
            f"collapse but {len(loop_table)} were collapsed.")
    _require_no_loop_origin_outside(df_trips, loop_table)

    # Persons left without a secondary activity: every activity of their collapsed chain is a
    # fixed one (home, work, education, ...), or they have no trip left at all.
    fixed = _secondary_problems.FIXED_PURPOSES
    collapsed_persons = set(index_map["person_id"].unique().tolist())
    of_collapsed = collapsed[collapsed["person_id"].isin(collapsed_persons)]
    has_secondary = (~of_collapsed["preceding_purpose"].isin(fixed)
                     | ~of_collapsed["following_purpose"].isin(fixed))
    with_secondary = set(of_collapsed.loc[has_secondary, "person_id"].unique().tolist())

    def persons_of(frame, columns):
        if frame is None or not len(frame):
            return set()
        return set().union(*(frame[column].tolist() for column in columns))

    def collapsed_of(persons):
        return int(loop_table["person_id"].isin(persons).sum())

    counts = {
        "loops": int(is_loop.sum()),
        **kept_counts,
        "kept_total": int(sum(kept_counts.values())),
        "collapsed": int(len(loop_table)),
        "persons_collapsed": len(collapsed_persons),
        "persons_without_secondary_activity": len(collapsed_persons - with_secondary),
        # The loops whose collapse moved an anchor or link: the run shows the remap is exercised.
        "collapsed_loops_of_persons_with_escort_link": collapsed_of(
            persons_of(linked_location_rows, ["person_id"])),
        "collapsed_loops_of_persons_with_portal_stay": collapsed_of(
            persons_of(portal_location_rows, ["person_id"])),
        "collapsed_loops_of_persons_with_passive_joint_link": collapsed_of(
            persons_of(links, ["child_person_id", "adult_person_id"])),
    }
    return _LoopCollapse(
        trips=collapsed, index_map=index_map, loop_table=loop_table, counts=counts,
        activity_anchors=loops.to_collapsed_anchor_keys(
            activity_anchors, index_map, what="activity anchors (escort links, portal gates)"),
        linked_location_rows=loops.to_collapsed_activity_rows(
            linked_location_rows, index_map, what="linked escort rows (#201)"),
        portal_location_rows=loops.to_collapsed_activity_rows(
            portal_location_rows, index_map, what="portal rows (#442)"),
        links=loops.to_collapsed_links(links, index_map))


#: Bool column of the stage result, written only while ``secondary_loop_zero_displacement`` is on
#: (issue #679): True on the solver row of an out-and-back stroll activity, False on every other
#: row (loop rows included, also a loop kept on the solver).
OUT_AND_BACK_STROLL_COLUMN = "is_out_and_back_stroll"


def _mark_out_and_back_strolls(df_locations, df_trips, out_and_back):
    """``df_locations`` with :data:`OUT_AND_BACK_STROLL_COLUMN` (issue #679).

    ``out_and_back`` flags, on ``df_trips.index`` (the original trips), the trips INTO an
    out-and-back stroll; the stroll activity is ``(person_id, trip_index + 1)`` in the original
    numbering, the numbering of ``df_locations`` after ``loops.restore_loops``. Every such
    activity must have exactly one row, placed by the solver (``loop_origin`` empty): an
    out-and-back stroll without a row, one that was copied from its origin, or one with more than
    one row raises ``ValueError`` naming the counts and up to five keys of each kind; there is no
    default. The check is vectorised, so it stays fast on a full population.
    """
    trips = df_trips[out_and_back.reindex(df_trips.index).astype(bool)]
    keys = pd.MultiIndex.from_arrays([trips["person_id"], trips["trip_index"] + 1])
    rows = pd.MultiIndex.from_arrays([df_locations["person_id"], df_locations["activity_index"]])
    marked = rows.isin(keys) & df_locations["loop_origin"].isna().to_numpy()
    marked_rows = rows[marked]
    without_row = ~keys.isin(marked_rows)
    repeated = marked_rows[marked_rows.duplicated()].unique()
    if bool(without_row.any()) or len(repeated):
        def first_five(index):
            return [tuple(value.item() if isinstance(value, np.generic) else value
                          for value in key) for key in index[:5]]
        n_marked = int(marked.sum())
        direction = ("fewer" if n_marked < len(keys)
                     else "more" if n_marked > len(keys) else "as many")
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {len(keys)} out-and-back strolls but "
            f"{n_marked} solver rows for them ({direction} rows than strolls); "
            f"{int(without_row.sum())} strolls have no solver row, first (person_id, "
            f"activity_index): {first_five(keys[without_row])}; {len(repeated)} have more than "
            f"one, first: {first_five(repeated)}.")
    result = df_locations.copy()
    result[OUT_AND_BACK_STROLL_COLUMN] = np.asarray(marked, dtype=bool)
    return result


def _attach_loop_diary_distances(df_locations, df_trips, loop_table):
    """``df_locations`` with the two diary-length columns of ``loops.loop_diary_distances`` (#679).

    The values sit on the loop rows (``loop_origin`` set, one per row of ``loop_table``); every
    other row gets NaN. A loop of ``loop_table`` without its row, or a loop row the table does not
    list, raises ``ValueError``: the lengths would land on the wrong activity. Returns
    ``(locations, stats)`` with the stats of ``loops.loop_diary_distances``.
    """
    lengths, stats = loops.loop_diary_distances(df_trips, loop_table)
    columns = [loops.LOOP_DIARY_DISTANCE_COLUMN, loops.LOOP_NEXT_TRIP_DIARY_DISTANCE_COLUMN]
    is_loop_row = df_locations["loop_origin"].notna().to_numpy()
    rows = pd.MultiIndex.from_arrays([df_locations["person_id"], df_locations["activity_index"]])
    keys = pd.MultiIndex.from_arrays([lengths["person_id"], lengths["activity_index"]])
    if int(is_loop_row.sum()) != len(keys) or not bool(keys.isin(rows[is_loop_row]).all()):
        raise ValueError(
            f"[braunschweig.secondary_chainsolvers] {len(keys)} loops in the loop table, "
            f"{int(is_loop_row.sum())} loop rows in the result, "
            f"{int((~keys.isin(rows[is_loop_row])).sum())} loops without a loop row; the diary "
            "lengths cannot be put on the loop activities.")
    result = df_locations.copy()
    looked_up = lengths.set_index(["person_id", "activity_index"])[columns].reindex(rows)
    for column in columns:
        result[column] = np.where(is_loop_row, looked_up[column].to_numpy(dtype=float), np.nan)
    return result, stats


def _rate(count, total):
    return float(count) / total if total else 0.0


def _report_loops(flag_stats, counts, loop_table, subtype_estimate_legs_left_out=None,
                  diary_lengths=None) -> dict:
    """Log the loop counts with rates and return them as the ``loops`` block of the stage report.

    ``diary_lengths``: the stats of ``loops.loop_diary_distances`` (the diary lengths of the
    trips into the loops and out of them), written as the block's key of that name (logged by that
    function); None adds no key.

    ``subtype_estimate_legs_left_out`` (issue #679): the leisure decider's
    ``loop_legs_left_out``, per loop mode the MiD leisure legs before the filter, left out and
    kept, when ``secondary_leisure_estimates_without_loops`` is ON; written as the block's key of
    that name. None (the switch off) adds no key, so the report is unchanged then.

    Each reason a loop is kept on the solver (``loops.KEPT_LOOP_REASONS``) and their sum
    ``kept_total`` are reported as counts and as rates of all flagged loops; the ``kept_total``
    rate is a WARNING above ``FALLBACK_WARN_RATE``.
    ``collapsed_loops_of_persons_with_escort_link`` / ``_portal_stay`` / ``_passive_joint_link``
    count the collapsed loops of persons with such an anchor or link, whose indices the collapse
    moved. The marginal-draw share per mode
    (``draws_from_marginal / draws``, 0 for a mode without draws) is warned by
    ``loops.flag_loops`` already and only reported and logged here.
    ``strolls_out_and_back`` and ``loops_followed_by_synthetic_closure`` are the totals over the
    loop modes of the per-mode counts :func:`_flag_loop_trips` adds to ``flag_stats``; ``loops``
    counts the loops only (the out-and-back strolls are no loops).
    """
    by_origin = loop_table["origin_purpose"].value_counts()
    marginal_share = {mode: _rate(flag_stats["draws_from_marginal"][mode], draws)
                      for mode, draws in flag_stats["draws"].items()}
    block = {
        "enabled": True,
        "flags": flag_stats,
        "draws_from_marginal_share": marginal_share,
        "strolls_out_and_back": int(sum(flag_stats["out_and_back"].values())),
        "loops_followed_by_synthetic_closure": int(
            sum(flag_stats["loops_followed_by_synthetic_closure"].values())),
        **counts,
        **{f"{reason}_rate": _rate(counts[reason], counts["loops"])
           for reason in (*loops.KEPT_LOOP_REASONS, "kept_total")},
        "by_origin": {origin: int(by_origin.get(origin, 0)) for origin in loops.LOOP_ORIGINS},
    }
    if subtype_estimate_legs_left_out is not None:
        block["subtype_estimate_legs_left_out"] = subtype_estimate_legs_left_out
    if diary_lengths is not None:
        block["diary_lengths"] = diary_lengths
    kept_rate = block["kept_total_rate"]
    message = (
        "[braunschweig.secondary_chainsolvers] loops: %d out-and-back strolls placed by the "
        "solver; %d loops flagged (%d of them followed only by the invented home trip); %d "
        "(%.1f%%) placed at the "
        "activity they start from (by origin: %s); %d (%.1f%%) kept on the solver: %d (%.1f%%) "
        "because the loop activity itself is anchored or linked, %d (%.1f%%) because the loop "
        "starts at an outside stay; collapsed loops of persons with an escort link %d, a portal "
        "stay %d, a passive joint link %d; %d of %d collapsed persons (%.1f%%) have no secondary "
        "activity left to solve; share of loop draws from the mode marginal: %s")
    arguments = (
        block["strolls_out_and_back"], counts["loops"],
        block["loops_followed_by_synthetic_closure"],
        counts["collapsed"], 100.0 * _rate(counts["collapsed"], counts["loops"]),
        ", ".join(f"{origin} {count}" for origin, count in block["by_origin"].items()),
        counts["kept_total"], 100.0 * kept_rate,
        counts["kept_loop_is_linked_activity"], 100.0 * block["kept_loop_is_linked_activity_rate"],
        counts["kept_after_outside"], 100.0 * block["kept_after_outside_rate"],
        counts["collapsed_loops_of_persons_with_escort_link"],
        counts["collapsed_loops_of_persons_with_portal_stay"],
        counts["collapsed_loops_of_persons_with_passive_joint_link"],
        counts["persons_without_secondary_activity"], counts["persons_collapsed"],
        100.0 * _rate(counts["persons_without_secondary_activity"], counts["persons_collapsed"]),
        ", ".join(f"{mode} {100.0 * share:.1f}%" for mode, share in sorted(marginal_share.items())))
    if kept_rate > FALLBACK_WARN_RATE:
        logger.warning(message + " -- kept share above %.0f%%", *arguments,
                       100.0 * FALLBACK_WARN_RATE)
    else:
        logger.info(message, *arguments)
    return block


def execute(context):
    # Import eagerly (not used here directly) to fail fast with a clear error if
    # the optional dependency is missing, rather than deep inside a worker; the
    # actual solving imports it again in _solve_person_shard. Kept lazy at
    # function scope so tests without the dependency can import this module.
    import chainsolvers  # noqa: F401

    df_trips = context.stage("synthesis.population.trips.final").sort_values(
        by=["person_id", "trip_index"]
    )
    df_trips["travel_time"] = (
        df_trips["arrival_time"] - df_trips["departure_time"]
    )

    # The trips frame with the PLAN-LEVEL purposes, before the #201 escort rewrite below
    # (which returns a rewritten COPY when the link is on, leaving this binding intact).
    # The passive joint links are built on it: the adult's escort activities are excluded
    # by the link rule either way (an escort purpose is not secondary), reading the
    # original frame just keeps that rule readable.
    df_trips_original = df_trips

    # Strolls and dog walks (issue #679): flagged on these ORIGINAL trips, before any rewrite.
    # OFF: nothing is flagged, no MiD table is read and no random number is drawn. The one
    # MiD loader is shared with the subtype deciders of _build_shared_solve_state, so the
    # table is read at most once.
    loop_enabled = bool(context.config(loops.KEY_ENABLED))
    from braunschweig.popsim.stage.config_keys import mid_leg_repair_options
    mid_wege_loader = _shared_mid_wege_loader(mid_leg_repair_options(context))
    if loop_enabled:
        is_stroll, is_loop, loop_flag_stats = _flag_loop_trips(
            context, df_trips_original, mid_wege_loader)

    df_trips, linked_location_rows, escort_activity_anchors = (
        _apply_escort_household_link(context, df_trips)
    )
    # Portal stays (eqasim-bs#442): the gate of each outside stay is a fixed, pre-anchored activity
    # of the chain, like an escort_linked one; off -> no anchors and no extra rows.
    from braunschweig.synthesis.portal_trips.config_keys import KEY_ENABLED
    portal_anchor_rows = (
        context.stage(PORTAL_ANCHORS_STAGE) if bool(context.config(KEY_ENABLED)) else None)
    if portal_anchor_rows is not None:
        _require_anchors_for_outside_trips(portal_anchor_rows, df_trips)
    escort_activity_anchors, portal_location_rows = _apply_portal_anchors(
        portal_anchor_rows, escort_activity_anchors)
    df_primary, crs = _prepare_primary(context)
    shared = _build_shared_solve_state(context, crs, mid_wege_loader=mid_wege_loader)
    del mid_wege_loader  # release the MiD frame before the solve

    # ON: the two-pass composition (adults first, then the children whose joint
    # activities anchor at the adults' placed locations), issue #385 / ADR-0119.
    # OFF: ONE pass over the whole population, frame-equal to the pre-extraction
    # inline solve. The link table is built first, because the loop collapse below must
    # know both sides of every link.
    joint_location = bool(context.config("escort_passive_joint_location"))
    links = None
    if joint_location:
        from braunschweig.synthesis.locations.passive_joint_links import (
            KEY_SURROGATE_ENABLED, KEY_SURROGATE_MAX_GAP_MINUTES, KEY_SURROGATE_MIN_AGE_YEARS,
            KEY_SURROGATE_REQUIRE_SAME_PURPOSE,
        )
        # synthesis.population.sampled is already a declared dependency of this stage
        # (configure), so reading it here adds no edge to the DAG.
        df_persons_link = context.stage("synthesis.population.sampled")
        surrogate_enabled = bool(context.config(KEY_SURROGATE_ENABLED))
        persons_columns = ["person_id", "household_id", "source_H_ID", "source_P_ID"]
        if surrogate_enabled:
            persons_columns.append("HP_ALTER")      # the surrogate age floor reads it
        missing = [c for c in persons_columns if c not in df_persons_link.columns]
        if missing:
            raise RuntimeError(
                "[braunschweig.secondary_chainsolvers] escort_passive_joint_location"
                + (f" / {KEY_SURROGATE_ENABLED}" if surrogate_enabled else "")
                + f" needs {missing} on synthesis.population.sampled (popsim_mid persons carry "
                "them); disable the flag(s) for producers without these columns."
            )
        links, link_stats, rescue_stats = _passive_joint_link_table(
            df_persons_link[persons_columns], df_trips_original,
            surrogate_enabled=surrogate_enabled,
            max_gap_minutes=float(context.config(KEY_SURROGATE_MAX_GAP_MINUTES)),
            min_age_years=int(context.config(KEY_SURROGATE_MIN_AGE_YEARS)),
            require_same_purpose=bool(context.config(KEY_SURROGATE_REQUIRE_SAME_PURPOSE)))
        # The link rates in the stage's own print stream, next to the #201 escort-link line
        # (the link module also logs them, with the full exclusion splits, at INFO).
        print(_passive_joint_link_summary(link_stats))
        if rescue_stats is not None:
            print(_passive_joint_surrogate_summary(link_stats, rescue_stats))

    # Loop collapse (issue #679): the escort link, the portal anchors and the passive joint links
    # above were all computed on the original activity indices. The collapse renumbers the chains
    # of the persons it touches, so their anchors and links move to the collapsed numbering with
    # them, before the solve; the restore below maps every row back.
    if loop_enabled:
        loop_collapse = _collapse_loops_and_move_anchors(
            df_trips, is_loop, activity_anchors=escort_activity_anchors,
            linked_location_rows=linked_location_rows, portal_location_rows=portal_location_rows,
            links=links)
        df_trips = loop_collapse.trips
        escort_activity_anchors = loop_collapse.activity_anchors
        linked_location_rows = loop_collapse.linked_location_rows
        portal_location_rows = loop_collapse.portal_location_rows
        links = loop_collapse.links

    if joint_location:
        df_locations, df_convergence, reports, _anchor_stats = _compose_two_pass(
            df_trips, df_primary, escort_activity_anchors, links, shared)
    else:
        df_locations, df_convergence, report = _solve_problem_set(
            df_trips, df_primary, escort_activity_anchors, shared)
        reports = [report]

    # Draw-rate logging and the consolidated PRIMARY (carla) vs FALLBACK accounting
    # run ONCE, over ALL passes, so the rates stay observable as ONE explicit split
    # over the whole population (CLAUDE.md fallback transparency) instead of a
    # per-pass fragment. Both are reporting only -- no placed result, selection or
    # RNG draw is affected -- so the only difference to the pre-extraction stage is
    # that these lines now print AFTER the solve instead of before it.
    _log_subtype_draw_rates(
        context, _sum_subtype_stats(reports), _concat_desired_by_category(reports),
        shop_subtype_decider=shared["shop_subtype_decider"],
        leisure_subtype_decider=shared["leisure_subtype_decider"],
        other_subtype_decider=shared["other_subtype_decider"],
        escort_location_decider=shared["escort_location_decider"],
        srv_location_decider=shared["srv_location_decider"],
    )
    report_blocks: Dict[str, Any] = {}
    if shared["chain_repair_report"] is not None:
        report_blocks["chain_repair"] = _report_chain_repair(
            shared["chain_repair"], shared["chain_repair_report"],
            warn_share=float(context.config(KEY_CHAIN_REPAIR_WARN_SHARE)))
    # Always on (issue #818); empty only when no plan was built (a solve stand-in in a test).
    if shared["speed_fit_counts"]:
        report_blocks["speed_fit"] = _report_speed_fit(shared["speed_fit_counts"], shared.get("speed_fit_unbounded"))
    # n_failed_bounded counts the bounded problems carla raised on; n_unbounded the
    # chains carla could never accept -- both go to the fallback. A high fallback
    # share is flagged with a WARNING prefix because it means carla is effectively
    # not working.
    print(
        _fallback_accounting_summary(
            n_total_problems=sum(r["n_problems"] for r in reports),
            n_unbounded=sum(r["n_unbounded"] for r in reports),
            n_failed_bounded=sum(r["n_failed_bounded"] for r in reports),
        ),
        flush=True,
    )

    # Anchored escort activities are fixed boundaries (escort_linked), so the
    # problem splitter never places them; append their pre-anchored rows
    # (issue #201 Phase 2). They reference PRIMARY education facility ids, which
    # the facilities coverage check accepts via extra_valid_ids.
    # _concat_non_empty: a solver that placed nothing returns columns without dtype, which would
    # turn the appended rows' integer columns into objects.
    if linked_location_rows is not None and len(linked_location_rows):
        df_linked = gpd.GeoDataFrame(linked_location_rows, geometry="geometry", crs=crs)
        df_locations = _concat_non_empty([df_locations, df_linked])

    # The gates of the portal stays (eqasim-bs#442) are fixed boundaries as well: one row per stay
    # (location_id "portal_<gate_id>", a facility registered by the facilities stage) so the eqasim
    # location join finds a geometry and a facility for every outside activity.
    if portal_location_rows is not None:
        df_portal = gpd.GeoDataFrame(portal_location_rows, geometry="geometry", crs=crs)
        df_locations = _concat_non_empty([df_locations, df_portal])

    # Loop restore (issue #679), ONCE on the combined result: every row of a collapsed person --
    # solver rows, the pass-2 joint anchor rows and the linked escort and portal rows appended
    # above, all in the collapsed numbering -- gets its original activity index back, and every
    # loop activity one row at the place it starts from, with the column loop_origin. After the
    # linked and portal rows on purpose: a loop that starts at an anchored activity copies that
    # row's place (a stroll after a linked drop-off copies the child's education place), and
    # restore_loops's duplicate check covers the whole stage output. The place frames are the RAW
    # stage outputs (restore_loops needs location_id and geometry, not _prepare_primary's renamed
    # columns).
    if loop_enabled:
        df_work_raw, df_education_raw = context.stage(
            "synthesis.population.spatial.primary.locations")
        df_locations = loops.restore_loops(
            gpd.GeoDataFrame(df_locations, geometry="geometry", crs=crs),
            loop_collapse.index_map, loop_collapse.loop_table,
            df_persons=context.stage("synthesis.population.sampled")[
                ["person_id", "household_id"]],
            df_home=context.stage("synthesis.population.spatial.home.locations"),
            df_work=df_work_raw, df_education=df_education_raw)
        df_locations = _mark_out_and_back_strolls(
            df_locations, df_trips_original, is_stroll & ~is_loop)
        # The diary lengths of the trips the loop placement makes zero-length, for the analyses
        # (docs/codebase/notes/leisure-loops.md, section "Loop lengths for analyses").
        df_locations, diary_length_stats = _attach_loop_diary_distances(
            df_locations, df_trips_original, loop_collapse.loop_table)
        report_blocks["loops"] = _report_loops(
            loop_flag_stats, loop_collapse.counts, loop_collapse.loop_table,
            subtype_estimate_legs_left_out=getattr(shared["leisure_subtype_decider"], "loop_legs_left_out", None),
            diary_lengths=diary_length_stats)
    _write_stage_report(context, report_blocks)

    if len(df_convergence):
        print(
            "[braunschweig.secondary_chainsolvers] success rate: "
            f"{df_convergence['valid'].mean():.4f} "
            f"({df_convergence['valid'].sum()}/{len(df_convergence)} "
            f"problems fully placed)"
        )
    return df_locations, df_convergence
