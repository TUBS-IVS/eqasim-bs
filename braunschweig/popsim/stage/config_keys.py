"""Config-key constants for the popsim_mid stage (``braunschweig.popsim.stage``).

Every ``KEY_*`` constant names a ``braunschweig.population.popsim.*`` config key
the stage declares in ``configure()`` and reads in ``execute()``; the two
``_KREIS_CONTROL_*`` dicts drive the per-attribute KREIS control toggles
(``source_resolution.active_kreis_entries``). Extracted verbatim from the stage
module (``__init__``); this is a LEAF submodule (no imports from this package),
so any other submodule may import these names directly without risking a
partial-initialisation ordering problem.
"""

import math
from pathlib import Path


def require_positive(key: str, value):
    """Validate that a config value is strictly positive, at DAG-build (``configure()``) time.

    Several config keys in this module are documented "valid range > 0" (e.g.
    KEY_PASSIVE_PAIR_MAX_GAP_MINUTES, KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS); calling this
    from the ``configure()`` that declares such a key turns a bad YAML value into a synpp
    DAG-build failure within seconds, instead of a silently wrong result discovered only
    after the run (or not at all -- see CLAUDE.md "Fallback transparency").

    Args:
        key: The config key name, used only to name the offending value in the error.
        value: The resolved config value to check.

    Returns:
        ``value`` unchanged, so this can wrap a ``context.config(...)`` call in place.

    Raises:
        ValueError: If ``value`` is not > 0, or is not a number at all (``None`` reaches this
            when a context resolves the key to nothing -- reported as the same configuration
            error rather than as a bare TypeError from the comparison).
    """
    try:
        positive = value > 0
    except TypeError:
        raise ValueError(
            f"{key} must be a number > 0, got {value!r}"
        ) from None
    if not positive:
        raise ValueError(f"{key} must be > 0, got {value!r}")
    return value


def require_loop_free_estimate_prerequisites(*, leisure_subtype_split: bool,
                                             loop_zero_displacement: bool, stage_tag: str) -> None:
    """The configure-time guard of KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS (issue #679).

    Called by both stages that declare that key, only when it is on: the loop-free estimates
    change the leisure subtype layers and decider (which exist only with
    ``secondary_leisure_subtype_split``) and leave out the loops that
    KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT takes out of the chain (with that switch off the loops
    are placed as destination trips and must stay in the estimates). Raises ``ValueError`` naming
    the missing key(s), so synpp fails the DAG before any stage runs.
    """
    missing = [key for key, on in (("secondary_leisure_subtype_split", leisure_subtype_split),
                                   (KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT, loop_zero_displacement))
               if not on]
    if missing:
        raise ValueError(
            f"{stage_tag} {KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS}: true requires "
            f"{' and '.join(f'{key}: true' for key in missing)}; set them or disable "
            f"{KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS}.")


# Config keys.
KEY_CELLS = "braunschweig.population.popsim.cells_100m_path"
KEY_MID = "braunschweig.population.popsim.mid_raw_path"
KEY_CONTROLS = "braunschweig.population.popsim.controls_path"
KEY_SETTINGS = "braunschweig.population.popsim.settings_path"
KEY_LOGGING = "braunschweig.population.popsim.logging_path"
KEY_POPSIMPREP = "braunschweig.population.popsim.popsimprep_dir"
KEY_UV = "braunschweig.population.popsim.uv_path"
# PopulationSim version the run requires, a PEP 440 version string (e.g. "0.10.0+bs.1", the
# group's fork of PopulationSim 0.10.0). The stage asks the popsimprep environment for its
# installed version before any seed is built and refuses a different one
# (braunschweig.popsim.tool_version, always on): a run on upstream or an older fork would
# otherwise silently produce a different population (design goal G7, issue #645). It also
# refuses an installed git commit other than the one the project's uv.lock pins (the
# version string alone cannot tell two builds of the fork apart). The version and that
# commit also enter the work-dir batch signature (batch_cache.compute_batch_config_signature);
# the run provenance record (braunschweig.provenance) records the CONFIGURED version.
KEY_POPSIM_VERSION = "braunschweig.population.popsim.populationsim_version"
KEY_MAX_CELLS = "braunschweig.population.popsim.max_cells"
KEY_WORKERS = "braunschweig.population.popsim.num_workers"
# Assumed peak memory of ONE PopulationSim batch worker, in gigabytes. Bounds
# num_workers against the machine's RAM rather than its core count -- the worker
# count is memory-bound (25-30 GB per worker, attributed to the 2026-07-10 OOM
# post-mortem; see braunschweig.resources.DEFAULT_POPSIM_WORKER_MEMORY_GB), so a
# core-count-derived value would OOM the box. Owned by braunschweig.resources
# (single definition); re-exported here so the popsim stage keeps its
# established "all my config keys live in config_keys" import style. Declared
# volatile in configure(): an operational bound with no influence on any result,
# so changing it never invalidates the (expensive) popsim stage cache.
from braunschweig.resources import KEY_WORKER_MEMORY_GB  # noqa: F401
KEY_WORK_DIR = "braunschweig.population.popsim.work_dir"
# Hard per-batch PopulationSim wall-clock limit (seconds). A batch exceeding this is
# killed and flagged "failed (timeout)". Heavy control sets (tier1/2 + stratify) make
# big batches slow; raise this so they finish + converge cleanly instead of being killed.
KEY_BATCH_TIMEOUT = "braunschweig.population.popsim.batch_timeout_s"
# Delete each batch's dead PopulationSim checkpoint store (output/pipeline.h5) once the
# batch is VERIFIED complete (issue #153: ~15 GB/batch at full donor pool would overflow
# the run server's disk mid-campaign). Default ON (project rule: new features default on).
# Set False to keep the stores, e.g. for balancer forensics on a small run.
KEY_CLEANUP_H5 = "braunschweig.population.popsim.cleanup_batch_pipeline"
KEY_KREISE = "braunschweig.political_prefix"
# Donor source identifier: "mid" (default) or a future registered source name.
KEY_SOURCE = "braunschweig.population.popsim.source"
# RegioStaR donor stratification. Default False (configure() in braunschweig.popsim.stage):
# the full seed is used per batch. Set True to opt into the stratified path.
KEY_STRATIFY = "braunschweig.population.popsim.stratify_regiostar"
# Keep (True, default) or drop (False) PopulationSim's diagnostic step
# ``write_data_dictionary`` in the batch settings.yaml (bool). The step only writes
# output/data_dict.csv and data_dict.txt, which nothing in this repository reads.
# ASSUMPTION, checked on one batch: no later PopulationSim step reads the dictionary,
# so the synthetic households/persons are byte-identical either way
# (docs/runs/popsim-data-dictionary-identity-2026-11-16.yml; feature record
# docs/registry/features/popsim_data_dictionary.yml). False saves its step time
# (braunschweig.popsim.folders.resolve_batch_settings_yaml; audit package H, item I).
# Declared volatile in configure(): flipping it never invalidates the popsim stage cache.
# It does change the batch settings.yaml, which the per-batch input fingerprint
# (braunschweig.popsim.batch.input_fingerprint, ADR-0193) covers: when the stage next
# runs against an existing work_dir, the completed batches written with the other
# setting are re-run once. With False the settings file must list the step exactly once as a block-list item,
# else the stage raises.
KEY_WRITE_DATA_DICTIONARY = "braunschweig.population.popsim.write_data_dictionary"
# Tracked PopulationSim integerizer options (the group's fork, version 0.10.0+bs.1, issue
# #645). Each is written into every batch settings.yaml as a PopulationSim setting
# (braunschweig.popsim.folders.apply_populationsim_overrides, always, also with the
# neutral value) and fails the run when the settings file already sets the
# same key to another value. The code defaults are the upstream behaviour; configs/base_bs.yml
# states the production values. None is volatile: each can change the synthetic
# population, and each enters the work-dir batch signature (batch_cache).
# KEEP_FRACTIONAL_SAMPLE_WEIGHTS (bool, -> KEEP_FRACTIONAL_SAMPLE_WEIGHTS): keep the
# fractional weights of the final seed instead of rounding them first. NOT the float-seed
# sub-balancing regime SUB_BALANCE_WITH_FLOAT_SEED_WEIGHTS of ADR-0056, which stays false.
KEY_KEEP_FRACTIONAL_SAMPLE_WEIGHTS = "braunschweig.population.popsim.keep_fractional_sample_weights"
# Randomised draw of the integerizer: "off" (deterministic, upstream), "pareto" or "gumbel"
# (-> INTEGERIZER_DRAW). With a draw on, each batch gets its own INTEGERIZER_RANDOM_SEED,
# derived from the pipeline random_seed and the batch folder name
# (braunschweig.popsim.folders.batch_integerizer_seed).
KEY_INTEGERIZER_DRAW = "braunschweig.population.popsim.integerizer_draw"
# Time limit of one integerizer solve, positive integer seconds (-> INTEGERIZER_TIMEOUT;
# upstream 0.10.0 calls it INTEGIZER_TIMEOUT and defaults to 60).
KEY_INTEGERIZER_TIMEOUT_S = "braunschweig.population.popsim.integerizer_timeout_s"
# Controlled-rounding options of the simultaneous integerizer (fork release 0.10.0+bs.2, issue
# #646; the fork's WP4 design owns the formulation). Same handling as the three keys above:
# written into every batch settings.yaml, never volatile, each enters the batch signature.
# "The fork's defaults" below are the defaults of the table in the section "Controlled rounding"
# of the fork README on its branch bs/main.
# integerizer_rounding (-> INTEGERIZER_ROUNDING): "round" (upstream, default) or "controlled".
# With "controlled" the stage fails when a simultaneous integerizer call was not recorded as
# controlled (braunschweig.popsim.stage.solver_path_gate.check_solver_paths).
KEY_INTEGERIZER_ROUNDING = "braunschweig.population.popsim.integerizer_rounding"
# Verify integer household totals around the swap with controlled rounding (ADR-0301).
KEY_ENFORCE_HOUSEHOLD_MARGINS = "braunschweig.population.popsim.enforce_household_margins"
# The control importances are clipped into [floor, cap] to give the per-control penalty of the
# controlled LP. Floor: number > 0 (-> INTEGERIZER_PENALTY_FLOOR; only read with "controlled").
KEY_INTEGERIZER_PENALTY_FLOOR = "braunschweig.population.popsim.integerizer_penalty_floor"
# Cap: number >= the floor (-> INTEGERIZER_PENALTY_CAP; the cross-check is in
# braunschweig.popsim.folders.populationsim_overrides_from_config).
KEY_INTEGERIZER_PENALTY_CAP = "braunschweig.population.popsim.integerizer_penalty_cap"
# Multiplier of that penalty for the parent-zone totals (itself capped at the cap), number >= 1
# (-> INTEGERIZER_PARENT_TOTAL_FACTOR).
KEY_INTEGERIZER_PARENT_TOTAL_FACTOR = (
    "braunschweig.population.popsim.integerizer_parent_total_factor")
# Penalty per unit of household-conservation slack, number >= 0
# (-> INTEGERIZER_CONSERVE_PENALTY).
KEY_INTEGERIZER_CONSERVE_PENALTY = "braunschweig.population.popsim.integerizer_conserve_penalty"
# Method of the controlled rounding (-> INTEGERIZER_CONTROLLED_METHOD; fork release 0.10.0+bs.2):
# "search" (code default = the fork's default: a network start plus a deterministic swap search,
# no LP) or "lp" (an LP with a repair step, kept for comparison). Only read with
# integerizer_rounding "controlled". The penalty floor and cap price the cell distances of BOTH
# methods; integerizer_parent_total_factor and integerizer_conserve_penalty are read by the "lp"
# method only. The LP solver choice of the "lp" method is left at the fork's defaults.
KEY_INTEGERIZER_CONTROLLED_METHOD = "braunschweig.population.popsim.integerizer_controlled_method"
# Upper bound of the swap sweeps of one "search" call, positive integer
# (-> INTEGERIZER_SEARCH_MAX_SWEEPS; code default = the fork's default). A call that stops at
# the bound without a local optimum is recorded as not converged
# (braunschweig.popsim.stage.solver_path_gate).
KEY_INTEGERIZER_SEARCH_MAX_SWEEPS = "braunschweig.population.popsim.integerizer_search_max_sweeps"
# Number of candidate swaps the "search" method keeps per step, integer >= 1
# (-> INTEGERIZER_SEARCH_SHORTLIST; code default = the fork's default).
KEY_INTEGERIZER_SEARCH_SHORTLIST = "braunschweig.population.popsim.integerizer_search_shortlist"
# Run-time and memory options of the group's fork (release 0.10.0+bs.2, issue #656). Each is a
# boolean (code default False), written into every batch settings.yaml (-> the PopulationSim
# setting of the same name in capitals) and part of the work-dir batch signature, never volatile.
# Both need fork 0.10.0+bs.2 or later: an older fork ignores a setting it does not know, so the
# stage refuses either option with an older configured version
# (braunschweig.popsim.folders.require_fork_version_for_run_time_options). Why they may be on
# (the population is identical with them on) and the limit of that evidence (three batches on one
# machine; the identity of the fast kernels is a tested property of an environment): run manifest
# popsim-run-performance-2026-11-18 and ADR-0200, decisions 2 and 5.
# store_positive_weight_rows_only (-> STORE_POSITIVE_WEIGHT_ROWS_ONLY): the weight tables of the
# sub-geographies keep only the rows with a positive weight; this cuts the peak memory of a batch
# run.
# fast_paths (-> FAST_PATHS): the fork's faster implementations of hot steps, with bit-identical
# results (evidence and its limit: see above).
# Both keys are defined once in braunschweig.resources (the run-start gate reads them to decide
# the worker memory) and re-exported here like KEY_WORKER_MEMORY_GB.
from braunschweig.resources import KEY_FAST_PATHS, KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY  # noqa: E402,F401
# Solver-path gate (braunschweig.popsim.stage.solver_path_gate, design goal G5, issue #645):
# float in (0, 1] or null. Above this share of parent zones NOT integerized simultaneously
# (per geography) the stage raises; null = warn only. Volatile: it only gates, no result, so a
# changed threshold takes effect only when the stage executes.
# ASSUMPTION-grade threshold, to be set from the first full run (design, issue #645).
KEY_SOLVER_FALLBACK_ERROR_RATE = "braunschweig.population.popsim.solver_fallback_error_rate"
# Smoke mode of the student design (ADR-0211, and the one-batch smoke manifest it names): with true the
# stage runs as usual up to and including the writing of every batch folder, the input-consistency table,
# the stage report and student_kreis_targets.csv, then raises AssembleBatchesOnlyStop BEFORE PopulationSim,
# so synpp caches no stage output and one batch can be run by hand from the written folders. Default
# false: the stage is unchanged. Volatile: it changes no result of a completed run (a run with it on never
# completes), so declaring it does not change the stage hash.
KEY_ASSEMBLE_BATCHES_ONLY = "braunschweig.population.popsim.assemble_batches_only"
DEFAULT_ASSEMBLE_BATCHES_ONLY = False
# Member completion (decision D3, mid source only): fill member-incomplete MiD
# donor households by mirror-household sampling, in ONE pass on the attribute
# donor tables that feeds BOTH the PopulationSim seed and the expansion.
# Default ON (project rule: new features default on); with False the seed fills
# of issue #647 do not run (legacy load_mid_seed + load_donor seed), but the
# building-type rescale and the warn-mode contract check do (ADR-0198).
KEY_COMPLETE_MEMBERS = "braunschweig.population.popsim.complete_members"
# Resolve MiD sex codes 3 (diverse) / 9 (no entry) to male/female ONCE per donor person
# before PopulationSim, so the seed and every clone carry the same value (issue #647; rule in
# ``attributes.resolve_binary_sex``). Member-completion path only; default ON in code, False
# reproduces the previous seed byte-identically.
KEY_SEED_RESOLVE_BINARY_SEX = "braunschweig.population.popsim.seed_resolve_binary_sex"
# Resolve MiD tenure (H_MIETE 3 / 9 / 309) and building type (haustyp 95) ONCE per donor
# household before PopulationSim, so the seed and every clone carry the same value (issue
# #647; rule in ``attributes.resolve_tenure_and_building_type``). Member-completion path
# only; default ON in code, False reproduces the previous seed byte-identically.
KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE = (
    "braunschweig.population.popsim.seed_resolve_tenure_building_type")
# Give every donor person from 15 a vocational degree class before PopulationSim and scale the vocational Kreis
# targets to all persons from 15 (issue #927; rule and ASSUMPTIONS: ``attributes.resolve_vocational_degree``,
# ``mid.kreis_controls.scale_columns_to_persons``). Off (code default): ``bildung2`` codes 4, 9 and 206 are in
# no vocational control while the census target counts those persons. Needs member completion, the "mid"
# source, the catalog tier3 controls and kreis_batch_apportionment "universe".
KEY_SEED_RESOLVE_VOCATIONAL_DEGREE = "braunschweig.population.popsim.seed_resolve_vocational_degree"
SEED_RESOLVE_VOCATIONAL_DEGREE_DEFAULT = False
# Rescale the per-100m building-type targets from census DWELLING counts to the cell's
# household total before the 1 km integerisation (issue #647; rule in
# ``braunschweig.popsim.building_type_targets``). Default ON in code, False keeps the
# dwelling sums byte-identically.
KEY_BUILDING_TYPE_TARGETS_TO_HOUSEHOLDS = (
    "braunschweig.population.popsim.building_type_targets_to_households")
# What the 100 m building-type and tenure controls count (issue #927; the modes are owned by
# braunschweig.popsim.control_spec.BUILDING_TYPE_CONTROL_MODES).
#   "own_dwelling" (code default): the building type of the census dwellings of the cell in three classes, and
#       owners and renters without a building type. Leaves every control table as before the key existed.
#   "surroundings": every cell has ONE kind of surroundings, the one most of its buildings have, because MiD
#       haustyp codes the settlement block and not the own building (rule, fallback tiers and ASSUMPTION:
#       braunschweig.popsim.building_type_targets); owners and renters are controlled within it. The key switches
#       every step that reads the building type of a cell together, and draws the own building of each household
#       for the home placement after PopulationSim (braunschweig.popsim.own_building_type). Needs controls_source
#       "catalog", the "mid" source with KEY_COMPLETE_MEMBERS and KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE (a known
#       tenure of every household) and the ten building counts (*_Geb_*) in the 100 m cell file;
#       KEY_BUILDING_TYPE_TARGETS_TO_HOUSEHOLDS has nothing to rescale then.
KEY_BUILDING_TYPE_CONTROL = "braunschweig.population.popsim.building_type_control"
BUILDING_TYPE_CONTROL_DEFAULT = "own_dwelling"
# Warn bound of the work_time_class seed (issue #709, ADR-0219 decision 2, "Known limit (imputed times)"):
# share in [0, 1] of the real MiD donors whose early, late or evening class the seed censors because the
# trip build imputes a time of their legs (``mid.participation._classes_censored_by_imputed_times``; in practice
# the donors whose whole chain stage A rewrites). They are ``other`` in the seed, while stage A of the trip build
# gives them imputed times, so the realised shift share of the plans can exceed the target unsteered. Above the
# bound the stage logs the counts at warning level; it never raises. ASSUMPTION: 0.05 is a parameter set here,
# not a measured value (the size is measured on the first server run). Volatile: it only gates a log line, no
# result.
KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE = (
    "braunschweig.population.popsim.work_time_class_imputed_time_censored_warn_share")
DEFAULT_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE = 0.05
# Input consistency of the KREIS control table against the grid tables (issue #658, Part A). The
# code defaults are the LEGACY values: every key at its default reproduces the control tables
# value for value (tests/test_popsim_input_consistency_guard.py compares the parsed values).
#   kreis_batch_apportionment: "population" (legacy: every KREIS person control is split over the
#       batches by the batch's population share of the Kreis) | "universe" (each control with an
#       age universe by the batch's share of ITS universe, controls_builder.apportion_weight_columns).
#   kreis_controls_follow_grids: false (legacy) | true: the KREIS car / bicycle / employed controls
#       of a batch are set to the batch sum of their grid control (folders.set_kreis_controls_from_fine_sums).
#   employment_level_source: "survey" (legacy: the employed classes of work_by_employment /
#       employment_status keep their survey level) | "zensus" (rescaled to the Zensus employment level,
#       braunschweig.popsim.employment_level).
#   kreis_fine_tolerance / kreis_fine_min_persons: the guard (input_consistency_guard.guard_violations)
#       raises when an age-universe pair differs by more than this relative share in a Kreis part
#       whose grid sum is at least this many persons. Used only with kreis_batch_apportionment
#       "universe"; with "population" the table is written and nothing raises. The 0.05 is an
#       ASSUMPTION-grade design bound: above the rounding residual under the new split (measured on all
#       60 production batches in docs/runs/popsim-input-consistency-new-keys-2026-11-19.yml) and below
#       the defect size of the legacy tables (docs/runs/popsim-input-consistency-2026-11-18.yml). The
#       pair persons_all depends on POP_TOTAL agreeing with the age x sex band sums per cell
#       (population-share split in both modes); its measured size on the production tables is in
#       docs/runs/popsim-input-consistency-new-keys-2026-11-19.yml.
KEY_KREIS_BATCH_APPORTIONMENT = "braunschweig.population.popsim.kreis_batch_apportionment"
KEY_KREIS_CONTROLS_FOLLOW_GRIDS = "braunschweig.population.popsim.kreis_controls_follow_grids"
KEY_EMPLOYMENT_LEVEL_SOURCE = "braunschweig.population.popsim.employment_level_source"
KEY_KREIS_FINE_TOLERANCE = "braunschweig.population.popsim.kreis_fine_tolerance"
KEY_KREIS_FINE_MIN_PERSONS = "braunschweig.population.popsim.kreis_fine_min_persons"
KREIS_BATCH_APPORTIONMENTS = ("population", "universe")
# Household universes of the control tables (issue #659, Part B). The code defaults are the LEGACY
# values: all three at their default reproduce the control tables value for value
# (tests/test_popsim_household_universe_keys.py). Production values: configs/base_bs.yml; why each
# is on (the move by owner decision with one pre-registered no-harm check not met): ADR-0204.
#   move_persons_of_household_less_cells: false (legacy) | true: before the integerisation, the
#       persons (age x sex bands and active EMPLOYED_* columns) of a 100 m cell with 0 households move
#       to the household cells of the same 1 km square, in proportion to their households (rule and
#       ASSUMPTION: braunschweig.popsim.household_less_cells).
#   household_less_cell_max_persons: a household-less cell with this many persons or more (over the
#       age x sex bands) keeps them (likely an institution). Unit: persons. Valid range: > 0. Inert
#       while the move is off.
#   family_controls: "zensus_family5" (legacy: the four 100 m census family-type controls) | "none"
#       (no family control) | "minor_child_1km" (two 1 km controls of households with a minor, from
#       the census 1 km family table; braunschweig.popsim.minor_child_targets, reads cells_1km_path).
#       The modes are owned by braunschweig.popsim.control_spec.FAMILY_CONTROLS_MODES.
KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS = (
    "braunschweig.population.popsim.move_persons_of_household_less_cells")
KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS = "braunschweig.population.popsim.household_less_cell_max_persons"
KEY_FAMILY_CONTROLS = "braunschweig.population.popsim.family_controls"
MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS_DEFAULT = False
HOUSEHOLD_LESS_CELL_MAX_PERSONS_DEFAULT = 20.0
FAMILY_CONTROLS_DEFAULT = "zensus_family5"
# Share of the one-adult target of households with a minor that moves to the multi-adult target
# (issue #927; applied in braunschweig.popsim.minor_child_targets.per_cell_targets). Valid range:
# 0 <= x < 1. A value above 0 needs family_controls "minor_child_1km". Default 0.0 in code. The
# production value is set in configs/base_bs.yml; it is an ASSUMPTION, reasoned with its range in
# docs/decisions/ADR-0309.
KEY_LONE_PARENT_FURTHER_ADULT_SHARE = "braunschweig.population.popsim.lone_parent_further_adult_share"
LONE_PARENT_FURTHER_ADULT_SHARE_DEFAULT = 0.0
# Build every target from the residents of private households only (issue #938, decision
# docs/decisions/ADR-0312; rule and ASSUMPTIONS: braunschweig.popsim.private_households). true | false.
#   false (code default): the resident columns of the 100 m cell file are used as they are.
#   true: right after the cells are loaded and cut to the model region, before any target is derived,
#       - residents: the persons outside private households (care homes, dormitories; column
#         private_households.OUTSIDE_COLUMN) leave the residents and every age column of their cell;
#       - household sizes: the households of a cell stay, but shift between the sizes so that those of a
#         municipality need exactly its private residents (one without a solution keeps its sizes and is
#         named in the stage report).
# Use true only with a cell file that holds ALL residents and the column of the persons outside. A file
# that already holds private residents only (the 2025 grid) needs false: they would leave twice. true stops
# the stage at a file without that column or without any person in it. The home placement and the control
# validation read the same key, so that they compare with the same residents.
KEY_PRIVATE_HOUSEHOLDS_ONLY = "braunschweig.population.popsim.private_households_only"
PRIVATE_HOUSEHOLDS_ONLY_DEFAULT = False
# Swap whole households between the 100 m cells of one batch, 1 km square and Kreis after
# PopulationSim, so that the cells fit their 100 m targets better (rule, weights and self-check:
# braunschweig.popsim.household_swap). true | false. Default false in code: the output is
# unchanged (production: true, ADR-0293). Needs
# the "mid" source and no 100 m family-type controls (family_controls other than "zensus_family5");
# both are refused before PopulationSim runs. Not part of the batch signature: the swap works on the
# merged output, so switching it does not run PopulationSim again.
KEY_HOUSEHOLD_SWAP = "braunschweig.population.popsim.household_swap"
HOUSEHOLD_SWAP_DEFAULT = False
# Limit the per-100m owner-household targets to the dwellings of the cell (issue #657; rule in
# ``braunschweig.popsim.tenure_targets``): the Zensus owner quote covers only dwellings, so the
# households of a dormitory or a home in a cell must not become owner targets. Needs the tier2
# tenure control and the catalog controls source; with neither it logs one line and changes
# nothing. Default False in code and in production: the production cell file already carries
# the correction (ADR-0293), so the rule (ADR-0202) is for a cell file without it; False keeps
# the tenure targets of the cell file byte-identically.
KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS = (
    "braunschweig.population.popsim.tenure_owner_limited_to_dwellings")
# Households outside any dwelling (cell households minus rooms-table dwellings) a cell needs
# before the owner limit changes it. Unit: households. Valid range: > 0 (a non-positive value
# raises at configure time). Inert while KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS is off. The
# default is single-sourced from ``tenure_targets.DEFAULT_MIN_HOUSEHOLDS_OUTSIDE`` (where the
# reason for a threshold is documented), imported where the key is declared.
KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS = (
    "braunschweig.population.popsim.tenure_min_households_outside_dwellings")
# Contract check before PopulationSim (issue #647, rule in ``braunschweig.popsim.seed_contract``):
# "error" raises when a seed record of an exhaustive control group matches no / several
# categories or a household group target misses the household total; "warn" only logs. The
# legacy path (complete_members False) and the ENTD source always run in "warn". Any other
# value raises at configure time.
KEY_SEED_CONTRACT_MODE = "braunschweig.population.popsim.seed_contract_mode"
# MiD P_VAUTO-based passenger availability. The intentionally short public key
# is shared with the MATSim preparation gate; it is effective only for popsim_mid.
KEY_MID_PASSENGER_AVAILABILITY = "mid_passenger_availability"
# Restricted MiD usual-use comparison. No empirical effect has been approved.
KEY_HOUSEHOLD_DRIVER_PREFERENCE = "household_driver_preference_enabled"
# Controls source: "csv" (default, byte-identical, reads the hand-edited file at KEY_CONTROLS, the
# committed environments/populationsim/configs/controls_open.csv) or "catalog" (renders from the
# typed control catalog via control_spec; Task 5 of the control-catalog plan).
KEY_CONTROLS_SOURCE = "braunschweig.population.popsim.controls_source"
# Control tiers: comma-separated tier names included when controls_source="catalog".
# Default "tier0" = byte-identical to the pre-Task-7 baseline.
KEY_CONTROL_TIERS = "braunschweig.population.popsim.control_tiers"
KEY_SCHOOL_AGE = "braunschweig.population.popsim.school_age_kreis_control"
# Stage defaults of the two keys above, shared by the stage's configure and the OFF/ON evaluation script.
DEFAULT_CONTROLS_SOURCE = "csv"
DEFAULT_CONTROL_TIERS = "tier0"
# Tier-3 KREIS controls: directory holding the imported cleancensus kreis_* tables
# (kreis_erwerbsstatus/schulabschluss/berufl_abschluss.parquet). Loaded only when
# "tier3" is among control_tiers (catalog source); ignored otherwise.
KEY_KREIS_CONTROLS = "braunschweig.population.popsim.kreis_controls_dir"
# Employment grid control (Task 5): when "on", activates the ten age-group x sex-resolved
# 100m employment controls (EMPLOYED_{M,F}_{16_29,30_39,40_49,50_59,60plus}_agg). The targets are
# computed per cell from an employment-by-age SHAPE (source chosen by
# KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE) rescaled per
# Kreis x sex x group to the census Erwerbstaetige Kreis level
# (braunschweig.popsim.employment_grid). Default "off" = byte-identical to today.
KEY_EMPLOYMENT_GRID = "braunschweig.population.popsim.employment_grid"
# The age shape the employment grid splits each Kreis x sex Erwerbstaetige level with (ADR-0137):
# "zensus2022_kreis_by_sex" (default) = the Zensus 2022 Regionaltabelle's employed persons by age
# class per Kreis AND sex (zensus2022_employed_by_age_kreis.csv), exact for every ZGB Kreis;
# "zensus2022_2000S_2001" = the previous reference (zensus2022_employment_by_age_ref.csv), exact for
# the kreisfreie Staedte only and one shape for both sexes -- byte-identical to before ADR-0137.
# Read only while the employment grid is on.
KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE = "braunschweig.population.popsim.employment_grid_age_shape_source"
EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX = "zensus2022_kreis_by_sex"
EMPLOYMENT_GRID_AGE_SHAPE_ZENSUS_2000S_2001 = "zensus2022_2000S_2001"
EMPLOYMENT_GRID_AGE_SHAPE_SOURCES = (EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX,
                                     EMPLOYMENT_GRID_AGE_SHAPE_ZENSUS_2000S_2001)
# Ownership grid (issue #240): when "on", injects 9 per-100m-cell ownership target
# columns (OWN_CARS_{0,1,2,3plus}_agg + OWN_BIKES_{0,1,2,3,4plus}_agg) and adds the
# corresponding ZENSUS1km catalog controls. SHAPE from the committed MiD B1
# RS7 x haustyp conditionals; LEVEL raked per Kreis to the SAME blended target2026
# tables the KREIS ownership controls consume (asserted consistent). Requires the
# number_of_cars AND number_of_bicycles KREIS entries active (their seed columns).
# Default "on" (project rule); "off" is byte-identical to today's control set.
KEY_OWNERSHIP_GRID = "braunschweig.population.popsim.ownership_grid_1km"

# Fine teen age bands in the tier0 backbone (issue #320): "on" replaces the ten-year
# 10-19 age x sex controls with 10-15 / 16-17 / 18-19, adding 4 controls at 100m. The
# ten-year bands leave the composition inside a band unconstrained, which produced a
# 15-17 excess of +64% and an 18-19 shortfall of -75% against DESTATIS 12411-0018 on the
# 100% population (issue #307). Default "on"; "off" is byte-identical to the pre-#320
# control set (pinned by tests/fixtures/prep3_controls_baseline.csv).
KEY_FINE_TEEN_AGE_BANDS = "braunschweig.population.popsim.fine_teen_age_bands"
# PopulationSim per-control importance profile name (see control_spec.IMPORTANCE_PROFILES).
KEY_IMPORTANCE_PROFILE = "braunschweig.population.popsim.importance_profile"
# Seed reporting-day filter: which MiD kernwo values to KEEP in the PopulationSim
# seed. "default" -> (1,2,3) Mo-Fr (legacy: weekend / kernwo=4 households dropped).
# "off"/"all" -> keep ALL reporting days (no day filter). The reporting day is a
# trip-modelling concern, irrelevant to the population's employment/education/HH
# composition; "off" enlarges the donor pool (reduces IPU weight concentration).
KEY_SEED_DAY_FILTER = "braunschweig.population.popsim.seed_day_filter"
# The value braunschweig.popsim.completed_donor declares this key with. Named here rather
# than typed as a literal at the declaration site for the reason the whole DEFAULT_* half of
# this module exists: completed_donor hashes THIS module in its
# _DEFERRED_HELPER_MODULE_NAMES, so a changed declared default devalidates the cached donor
# instead of serving one built under the old option surface.
DEFAULT_SEED_DAY_FILTER = "default"
# Spatial income tilt (Nettokaltmiete GAMMA layer): default ON per project rule.
# When ON, applies a within-Kreis income redistribution scaled by the per-cell
# net cold rent index (renters) or Eigentümerquote index (owners), preserving the
# per-Kreis income mean exactly. When OFF, the income frame is unchanged (byte-identical).
KEY_INCOME_TILT = "braunschweig.population.popsim.income_spatial_tilt"
KEY_INCOME_TILT_BETA = "braunschweig.population.popsim.income_tilt_beta"
KEY_INCOME_TILT_CLIP = "braunschweig.population.popsim.income_tilt_clip"

# Kreis-Income-Control: real MiD income draw + max-entropy per-Kreis calibration.
# Default ON (project rule). When ON it OVERWRITES the apply_inkar_income_eur output
# (build_persons) with a real continuous draw reshaped to the per-Kreis INKAR target.
# When OFF, build_persons' midpoint x INKAR_scale output is left byte-identical.
KEY_INCOME_KC = "braunschweig.population.popsim.income_kreis_control"
KEY_INCOME_KC_METHOD = "braunschweig.population.popsim.income_draw_method"
KEY_INCOME_KC_HHSIZE = "braunschweig.population.popsim.income_kreis_control_hhsize_correct"
KEY_INCOME_KC_PARETO = "braunschweig.population.popsim.income_open_top_pareto"
KEY_INCOME_KC_PARETO_ALPHA = "braunschweig.population.popsim.income_open_top_pareto_alpha"
# placement_income (L2, issue #108): donor keeps its OWN MiD income; the per-Kreis
# INKAR relativity is approached by signature-preserving donor reallocation after the
# popsim merge. Default ON (project rule). ON overrides income_kreis_control AND
# income_spatial_tilt (logged); OFF is byte-identical to the legacy path.
KEY_PLACEMENT_INCOME = "braunschweig.population.popsim.placement_income"
KEY_INCOME_BALANCE = "braunschweig.population.popsim.income_balance"
# Penalty weights of the income balance (ADR-0277), each a positive finite number
# without unit: weight * (count - goal)**2 / (2 * goal) against the entropy of the
# donor weights. SRV: the soft SrV household bands (four in a surveyed district,
# all five in Wolfsburg). FINE: the MiD mix inside EUR 5600 to 7000, every district.
KEY_INCOME_SRV_BAND_STRENGTH = "braunschweig.population.popsim.income_srv_band_strength"
KEY_INCOME_FINE_BAND_STRENGTH = "braunschweig.population.popsim.income_fine_band_strength"
# Solver limits of the income balance, each a positive integer that applies to every single
# solve. NODE_LIMIT: branch-and-bound nodes of one integer repair (scipy milp, HiGHS
# node_limit); a repair that reaches it keeps its best solution, which must still meet every
# count, or reports none. LP_ITERATIONS: iterations of one linear relaxation (scipy linprog
# maxiter) that picks the candidates of an integer repair.
KEY_INCOME_NODE_LIMIT = "braunschweig.population.popsim.income_node_limit"
KEY_INCOME_LP_ITERATIONS = "braunschweig.population.popsim.income_lp_iterations"
# economic_status x Kreis control (Level 1, issue #109). Default "on" (project rule:
# new features default on). "off" -> no status control + seed schema unchanged (byte-
# identical). MiD-only (oek_status has no ENTD pendant); ignored for source="entd".
KEY_STATUS_KREIS_CONTROL = "braunschweig.population.popsim.status_kreis_control"
# Dirichlet shrinkage of the per-Kreis H4 status target toward the ZGB aggregate, in
# pseudo-households. Default 0.0 = raw per-Kreis H4 (no shrinkage). Range: >= 0.
KEY_STATUS_KREIS_SHRINKAGE_N = "braunschweig.population.popsim.status_kreis_shrinkage_n"
# Additional per-Kreis attribute controls (S1c, issue #109 follow-up), each driven by a
# committed blended target (target2026_*) and individually toggleable; MiD-only (their
# seed columns have no ENTD pendant). "off" for a given attribute drops its control + its
# seed column (byte-identical to today for that attribute). The blended targets are FINAL
# (consumed with prior_n = 0). number_of_cars / number_of_bicycles / has_ebike all default
# "on" (project rule: new features default on) -- has_ebike was blocked pending server
# verification of the MiD household e-bike column; that verification landed 2026-07-08
# (H_ANZPED, see KEY_EBIKE_SEED_COLUMN), so it is now wired and defaults on like the rest.
KEY_CARS_KREIS_CONTROL = "braunschweig.population.popsim.number_of_cars_kreis_control"
KEY_BIKES_KREIS_CONTROL = "braunschweig.population.popsim.number_of_bicycles_kreis_control"
KEY_EBIKE_KREIS_CONTROL = "braunschweig.population.popsim.has_ebike_kreis_control"
# trip_class x Kreis control (first PERSON-level KREIS attribute control, issue #116
# follow-on, 2026-07-08): steers the per-Kreis distribution of trips-on-the-reporting-day
# (0 / 1-2 / 3-4 / 5+), targeted at the committed SrV 2023 aggregate. Default "on"
# (project rule: new features default on). "off" drops its control + seed column
# (byte-identical for that attribute). MiD-only (its seed column, anzwege1, has no ENTD
# pendant); ignored for source="entd".
KEY_TRIPS_KREIS_CONTROL = "braunschweig.population.popsim.trip_class_kreis_control"
# employment_status x Kreis control (feature #172 task 4, second PERSON-level entry):
# steers the per-Kreis distribution of the seven MiD P_BKAT employment-extent classes
# (vollzeit/teilzeit/geringfuegig/sonstiges/erwerbstaetig_unspec/in_ausbildung/
# nicht_erwerbstaetig) to the committed MiD-P9 x SrV-V_ERW blended target. Default "on"
# (project rule: new features default on). "off" drops its control + seed column
# (byte-identical for that attribute). MiD-only (employment_status has no ENTD pendant);
# ignored for source="entd". Its committed target + seed universe are BOTH restricted to
# age >= 14 (kreis_attribute_control.REGISTRY entry min_age=14) -- see
# person_total_by_kreis_min_age below.
KEY_EMPLOYMENT_STATUS_KREIS_CONTROL = "braunschweig.population.popsim.employment_status_kreis_control"
# work_participation x Kreis control (feature #224 task 4, third PERSON-level entry):
# steers the per-Kreis distribution of the 0/1 has-a-work-trip flag (derived from each
# person's MiD Wege via mid.compute_has_work_trip) to the committed SrV-2023
# participation blended target. Default per _KREIS_CONTROL_DEFAULT (work_by_employment
# replaces it). "on" adds its control + seed column. MiD-only
# (its seed derivation reads the MiD Wege table); ignored for source="entd".
KEY_WORK_PARTICIPATION_CONTROL = "braunschweig.population.popsim.work_participation_kreis_control"
# leisure_participation / education_participation x Kreis controls (feature #224 task 5,
# fourth and fifth PERSON-level entries): identical wiring to work_participation, steering
# the per-Kreis distribution of the 0/1 has-a-leisure-trip / has-an-education-trip flag
# (mid.compute_has_purpose_trip, parametrized by purpose) to their respective committed
# SrV-2023 participation targets. Defaults per _KREIS_CONTROL_DEFAULT (education_by_age
# replaces the education one). "off" drops the control + seed column. MiD-only
# (seed derivation reads the MiD Wege table); ignored for source="entd".
KEY_LEISURE_PARTICIPATION_CONTROL = "braunschweig.population.popsim.leisure_participation_kreis_control"
KEY_EDUCATION_PARTICIPATION_CONTROL = "braunschweig.population.popsim.education_participation_kreis_control"
# escort_participation x Kreis control (issue #227, sixth PERSON-level entry): identical
# wiring to work/leisure/education_participation, steering the per-Kreis distribution of
# the 0/1 has-an-escort-trip flag (mid.compute_has_purpose_trip, ACTIVE W_ZWECK 6 only --
# see mid.PARTICIPATION_W_ZWECK) to the committed SrV-2023 participation target. Default
# "on" (project rule: new features default on). "off" drops its control + seed column
# (byte-identical for that attribute). MiD-only (seed derivation reads the MiD Wege
# table); ignored for source="entd".
KEY_ESCORT_PARTICIPATION_CONTROL = "braunschweig.population.popsim.escort_participation_kreis_control"
# work_by_employment x Kreis control (Plan B, issue #368, ADR-0109): REPLACES
# work_participation by default. Four MECE labels (employment status x direct work leg)
# over the persons 14+ universe (WORK_BY_EMPLOYMENT_MIN_AGE_YEARS), read by
# braunschweig.popsim.stage. Default "on" -- work_participation flips to "off" alongside it
# (see _KREIS_CONTROL_DEFAULT below) so the two controls never both steer the same
# work-trip mass at once (source_resolution.active_kreis_entries raises otherwise).
KEY_WORK_BY_EMPLOYMENT_CONTROL = "braunschweig.population.popsim.work_by_employment_kreis_control"
# work_time_class x Kreis control (issue #709, shift days, ADR-0219): the class of the day at the
# own workplace (early / late / evening / other) over the work_by_employment universe (persons
# 14+), target built on that control's own work share. Default "on" (project rule: new features
# default on); "off" drops the control and the seed column (byte-identical seed and control
# spec otherwise). Its target is a part of the work share of the work_by_employment target, so it
# is meant to run with that control on (not refused otherwise: the shares stay shares of the 14+
# persons). MiD-only.
KEY_WORK_TIME_CLASS_CONTROL = "braunschweig.population.popsim.work_time_class_kreis_control"
KEY_OWN_WORK_BY_STATUS_CONTROL = "braunschweig.population.popsim.own_work_by_status_kreis_control"
# Kept immobile diaries (issue #848): clear the leisure and escort participation flags of persons
# whose plan source is an 803 diary with mobil != 1 (zero trips by design), after the participation
# draws (mid.participation.correct_immobile_participation). Default True in code (project rule:
# bug fixes and new features default on); configs/base_bs.yml states the production value
# explicitly (also true). Declared in configure(), so the value is part of the stage cache token.
KEY_CONSISTENT_IMMOBILE_PARTICIPATION = "braunschweig.population.popsim.consistent_immobile_participation"
# education_by_age x Kreis controls (Plan B, issue #368, ADR-0109): ONE toggle for the
# three age-range entries (education_0_5 / education_6_17 / education_18plus,
# kreis_attribute_control.EDUCATION_BY_AGE_ENTRY_NAMES) -- they share a single seed column
# and a single universe mechanism, so they are switched together. REPLACES
# education_participation by default, which flips to "off" alongside it (see
# _KREIS_CONTROL_DEFAULT below).
KEY_EDUCATION_BY_AGE_CONTROL = "braunschweig.population.popsim.education_by_age_kreis_control"
# Name of the MiD household e-bike column feeding the has_ebike control. Default
# "H_ANZPED" (Anzahl Pedelecs, 0..10, missing code 99) -- verified 2026-07-08 against the
# server MiD B1 microdata (see braunschweig.popsim.attributes.map_has_ebike). Kept
# configurable in case a future MiD delivery renames the column (no silent fallback if
# has_ebike is active and this resolves empty).
KEY_EBIKE_SEED_COLUMN = "braunschweig.population.popsim.ebike_seed_column"
# Weekend-plan match: include weekend-surveyed MiD households in the seed by
# relaxing the day filter to ALL_REPORTING_KERNWO and remapping their
# source_H_ID/source_P_ID to a matched weekday household.  Default ON
# (project rule: new features default on).  When OFF, the donor build is
# byte-identical to today (weekday (1,2,3) filter only, no remap).
KEY_WEEKEND_PLAN_MATCH = "braunschweig.population.popsim.weekend_plan_match"
# ON per the project rule for new features; see DEFAULT_SEED_DAY_FILTER for why the value
# is named here instead of typed at completed_donor's declaration site.
DEFAULT_WEEKEND_PLAN_MATCH = True

# Diary plan match (issue #365, plan-structure-fix Task 3): when a synthetic
# person's plan source has no realisable MiD diary (no-diary code 803
# "Person ohne Wegeerfassung" with mobil == 1, or 804 "Mobilitaet unbekannt";
# only rbW legs; emptied by the leading arrive-home-leg drop; or a public
# holiday), remap its source_H_ID/source_P_ID to a matched weekday donor with
# a realisable diary (braunschweig.popsim.diary_plan_match.
# reassign_diaryless_plan_sources). Default ON (project rule: new features
# default on). NOTE: the completed_donor stage ALWAYS reads MiD2023_Wege.csv
# and attaches the src_* plan-source diary fact columns, regardless of this
# flag (or the three below) -- they are facts about the plan source's diary,
# not behaviour. "OFF is byte-identical" below refers to source_H_ID/
# source_P_ID (and the downstream plans built from them), NOT to the input
# file set read.
KEY_DIARY_PLAN_MATCH = "braunschweig.population.popsim.diary_plan_match"
# Each DEFAULT_* below is the declared default of the KEY_* immediately above it. Every one of
# these five plan-structure keys is declared by MORE THAN ONE stage
# (braunschweig.popsim.trips_stage, braunschweig.popsim.completed_donor and
# braunschweig.synthesis.commute_day.home_office_donors_stage), because synpp requires every
# stage that READS a key to declare it. synpp resolves ONE value per key per run, so the stages
# must declare the IDENTICAL default or the value a stage sees would depend on which stage
# happened to declare it first. Naming the defaults here -- next to the keys, in the leaf module
# every one of those stages already imports -- makes that identity structural instead of a
# convention three files have to keep by hand. (closure_dwell_min_obs' default stays in
# trips_stage as DEFAULT_CLOSURE_DWELL_MIN_OBS: it sizes the empirical model that module owns,
# and the other stages import it from there for the same one-home reason.)
DEFAULT_DIARY_PLAN_MATCH = True
# Exclude public-holiday-reported diaries (feiertag == 1) from the realisable
# plan-source pool and remap persons sourced from one: SrV reference days
# exclude public holidays, so a holiday-reported diary is not a realisable
# weekday plan. Default ON. Read only when diary_plan_match is ON (see the
# note on that key re: the Wege table + src_* facts being read/attached
# regardless of this flag).
KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES = "braunschweig.population.popsim.exclude_holiday_plan_sources"
DEFAULT_EXCLUDE_HOLIDAY_PLAN_SOURCES = True
# Never relax the `employed` key when the diary plan match re-draws a plan
# source (issue #368, Plan B Task 6). weekend_plan_match.match_person drops
# `employed` second-from-last on its relaxation ladder, so a non-employed person
# could inherit an employed donor's work diary while their own employment
# attribute comes from a DIFFERENT MiD respondent -- a plan the
# employment-conditional work control would then be fighting. A GUARD, not a
# correction (see configs/base_bs.yml for the measured magnitude). Default ON;
# read ONLY by braunschweig.popsim.completed_donor, which is where the diary
# match runs, so it is declared there (like exclude_holiday_plan_sources) and
# reaches the popsim stage through that stage dependency.
KEY_DIARY_MATCH_HARD_EMPLOYMENT = "braunschweig.population.popsim.diary_match_hard_employment"
# Declared next to the key like every neighbouring flag (final fix wave, item 3): the
# stage that declares it used to spell the default as a literal `True`, so the default and
# the key had two independent homes and could drift apart silently.
DEFAULT_DIARY_MATCH_HARD_EMPLOYMENT = True
# Use the fine child age bands (6-9 / 10-13 instead of one 6-13 band) for the
# `age_band` match key when the diary plan match re-draws a plan source
# (issue #386). Under the coarse band a first-grader and a 13-year-old are
# interchangeable donors although their school days differ systematically: on the
# raw MiD 2023 B1 (measured 2026-09-09) a first education leg before 07:00 occurs
# for 5.4 % of 6-9-year-olds but 18.2 % of 10-13-year-olds, and secondary-school
# ways are longer than primary-school ways. The WEEKEND plan match keeps the coarse
# edges (its draw sequence is a pinned byte-identity contract). Default ON; read
# ONLY by braunschweig.popsim.completed_donor, which is where the diary match runs,
# so it is declared there (like diary_match_hard_employment) and reaches the popsim
# stage through that stage dependency.
KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS = "braunschweig.population.popsim.donor_match_fine_child_age_bands"
DEFAULT_DONOR_MATCH_FINE_CHILD_AGE_BANDS = True
# Keep the passenger access class (MiD P_VAUTO == 3 "never a car passenger" or not) as a soft match key
# of the weekend and diary plan matches (ADR-0162, eqasim-bs#465). Without it a person whose own answer
# is "never" (car_passenger_availability "none", ADR-0121) can inherit another respondent's diary with
# lifts the mode choice can then never offer (measured in ADR-0162 and run manifest
# docs/runs/donor-match-passenger-access-2026-10-23.yml). Effective only with
# mid_passenger_availability on (P_VAUTO is loaded only then). Default ON; read ONLY by
# braunschweig.popsim.completed_donor, like the fine child age bands.
KEY_DONOR_MATCH_PASSENGER_ACCESS = "braunschweig.population.popsim.donor_match_passenger_access"
DEFAULT_DONOR_MATCH_PASSENGER_ACCESS = True
# Refines the passenger access key (ADR-0166, eqasim-bs#465): a "never" passenger prefers a donor whose
# handed-over diary has no car-passenger trip, in the weekend member alignment and in every person-level
# match. The class key alone left "never" persons with a foreign lift diary (household alignment across the
# class, and "never" donors who report a lift themselves); counts in run manifest
# docs/runs/donor-match-passenger-residual-2026-10-23.yml. Effective only together with
# donor_match_passenger_access (and therefore
# mid_passenger_availability). Default ON; read ONLY by braunschweig.popsim.completed_donor.
KEY_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER = "braunschweig.population.popsim.donor_match_lift_free_never_passenger"
DEFAULT_DONOR_MATCH_LIFT_FREE_NEVER_PASSENGER = True
# A1 of the student design (ADR-0211): a household with a student, a student member and a student person
# target re-drawing a plan source prefer a student donor, a key relaxed last; every other target keeps its
# candidate set and every call still draws once. Counted per match path as primary (student donor) versus
# fallback (non-student donor). Default ON; read ONLY by braunschweig.popsim.completed_donor. OFF is
# byte-identical to the build before A1.
KEY_DONOR_MATCH_STUDENT_STATUS = "braunschweig.population.popsim.donor_match_student_status"
DEFAULT_DONOR_MATCH_STUDENT_STATUS = True

# Hard compatibility of the actual MiD diary in both early draws and late chain repair.
KEY_DONOR_MATCH_EDUCATION_ROLE = "braunschweig.population.popsim.donor_match_education_role"
DEFAULT_DONOR_MATCH_EDUCATION_ROLE = True
# Share of student targets relaxed to a non-student donor, per match path, above which the build logs a
# WARNING. None = report only (no bound is set and the log says so): the bound comes from the one-batch smoke
# of ADR-0211, never from a guess. Valid range: null or a share in [0, 1] (checked at DAG build by
# completed_donor.validate_student_fallback_warn_share). Read ONLY by braunschweig.popsim.completed_donor, which
# declares it volatile: it only sets a log level, so a changed bound rebuilds neither the donor nor
# PopulationSim and takes effect the next time the stage executes. Whatever the bound, a path where no student
# target got a student donor always logs a WARNING.
KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE = "braunschweig.population.popsim.donor_match_student_fallback_warn_share"
DEFAULT_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE = None
# A2 of the student design (ADR-0211): the employed target of the employment-grid groups 16_29 and
# 30_39 is lowered, per Kreis and sex, by the students the Zensus counts as employed, read from the
# committed student level table (braunschweig.popsim.student_level; its rules: ADR-0210, Decision 5).
# The KREIS control "employed" and the KREIS employment families follow the lowered grid through
# kreis_controls_follow_grids and the employment-level bridge. true/false, default true (on); false is
# byte-identical to the stage before A2. With it on, the refusals and warnings are listed in the
# docstring of braunschweig.popsim.stage._read_student_employment_config.
KEY_STUDENT_EMPLOYMENT_CONCEPT = "braunschweig.population.popsim.student_employment_concept"
DEFAULT_STUDENT_EMPLOYMENT_CONCEPT = True
# The student KREIS entries of A3 (ADR-0211; kreis_attribute_control.STUDENT_ENTRY_NAMES), "on" / "off",
# each default "on"; all "off" is byte-identical in the entry set and the stage tables to the stage
# before A3. Their targets are counts built once per run from the student level table
# (braunschweig.popsim.student_targets). The refusals are listed in the docstring of
# braunschweig.popsim.stage.source_resolution._apply_student_entry_rules.
#   student_education_kreis_control: the two hard entries (education leg by student status, ages 18 to
#       29 and 30 or older). With it on they REPLACE education_18plus (dropped by name). A2 also reads it
#       (see KEY_STUDENT_EMPLOYMENT_CONCEPT).
#   student_work_leg_kreis_control: the soft work-leg entry.
#   student_season_ticket_kreis_control: the soft season-ticket entry.
KEY_STUDENT_EDUCATION_CONTROL = "braunschweig.population.popsim.student_education_kreis_control"
DEFAULT_STUDENT_EDUCATION_CONTROL = "on"
KEY_STUDENT_WORK_LEG_CONTROL = "braunschweig.population.popsim.student_work_leg_kreis_control"
KEY_STUDENT_SEASON_TICKET_CONTROL = "braunschweig.population.popsim.student_season_ticket_kreis_control"
# The role split of the student education entries (ADR-0228, issue #746), true / false, default true (on).
# On: the 18-to-29 entry gives apprentices (own P_TAET 8), pupils (9) and the other non-students their own
# cell pair with / without an education day, each the role count times the regional SrV share of the role
# (source_resolution.active_kreis_entries substitutes kreis_attribute_control.STUDENT_EDUCATION_18_29_ROLE_ENTRY),
# and the 30+ entry uses each Kreis's own SrV share of the non-students aged 30 or older (Wolfsburg: the
# region's). The rules: braunschweig.popsim.student_targets. Read only while student_education_kreis_control
# is on; false is byte-identical to the entries of ADR-0211.
KEY_STUDENT_EDUCATION_ROLE_SPLIT = "braunschweig.population.popsim.student_education_role_split"
DEFAULT_STUDENT_EDUCATION_ROLE_SPLIT = True
# Own-workplace targets split by diary weekday (#419, rule b; Feature Registry
# participation_universe_controls). The own-visit targets are SrV rates of the finished Tue-Thu
# day; PopulationSim applies them to Mon-Fri diaries before the home-office replacement days. With
# the split on, full-time and part-time visitors and non-visitors get Tue-Thu and Mon/Fri cells
# (as marginal workers do): Tue-Thu visits are raised by the measured replacement loss, Mon/Fri
# visits keep the measured level of the comparison run, and employed_work moves with the change.
# The two factors per status come from OWN_WORK_WEEKDAY_FACTORS_RELPATH (header: measurement
# script, archive, universe). Read only while own_work_by_status_kreis_control is "on"; false is
# byte-identical to the unsplit entry. Default true (project rule: new features default on);
# production (configs/base_bs.yml) has it on since the owner's decision of 2026-12-18.
KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT = "braunschweig.population.popsim.own_work_weekday_loss_split"
DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT = True
#: The factor table of KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT, relative to data_path.
OWN_WORK_WEEKDAY_FACTORS_RELPATH = "braunschweig/targets/own_work_weekday_loss_factors.csv"
# Apprentice extension of KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT (#419): apprentices get the same Tue-Thu /
# Mon/Fri cells. Their Tue-Thu own-visit target is the pooled SrV rate of marginal workers and
# apprentices among the present (the rate the unsplit target already uses; SrV releases no rate for
# apprentices alone, ASSUMPTION) grossed up by their measured replacement loss; Mon/Fri keep the
# measured level. Factors: OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH. Read only while
# KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT is in force; false is byte-identical to the main-status split.
# Default true (new-feature rule); on in production since 2026-12-18.
KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES = "braunschweig.population.popsim.own_work_weekday_loss_split_apprentices"
DEFAULT_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES = True
OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH = "braunschweig/targets/own_work_weekday_loss_factors_apprentices.csv"
# The role mix of the non-students aged 18 to 29 per Kreis (columns ars5, apprentice_share, pupil_share),
# relative to data_path. ASSUMPTION: the counts of apprentices and pupils are held at the level of the run
# recorded in the table's header (data record docs/registry/data/education_role_mix.yml). Read while the role
# split is on; its content is part of the stage's validate token whatever the switches say.
KEY_STUDENT_EDUCATION_ROLE_MIX_PATH = "braunschweig.population.popsim.student_education_role_mix_path"
DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH = (
    "braunschweig/calibration/education_role_mix_2026-12-07/role_mix_18_29_by_kreis.csv")
# The home areas of the student entries (ADR-0211; the season-ticket share differs by area, A20), as
# {area: [Kreis codes]}. Every Kreis of the study region (the Kreise of the student level table) except
# Wolfsburg (03103, not surveyed by SrV) lies in exactly one area; Wolfsburg lies in none and takes the
# SrV value of the region (A21). A run over fewer Kreise keeps these areas; its Kreise must lie in the
# region. Checked by student_targets.area_of_kreis_from_home_areas, and the areas with their Kreise must equal
# the ``# Home areas:`` header of the committed SrV table by area (student_targets.read_student_shares raises
# otherwise: a Kreis moved between areas would silently take the other area's ticket share). Read only while a
# student entry is on; Phase 4 reads the same key. The default equals
# braunschweig.calibration.srv_student_reference.HOME_AREAS, which writes the SrV tables by area and that header
# (a test compares them; the stage does not import the calibration module).
KEY_STUDENT_HOME_AREA_KREISE = "braunschweig.population.popsim.student_home_area_kreise"
DEFAULT_STUDENT_HOME_AREA_KREISE = {
    "braunschweig": ["03101"],
    "surrounding": ["03102", "03151", "03153", "03154", "03157", "03158"],
}
# Exclude rbW-only diaries (n_direct_legs == 0, n_rbw_legs > 0 -- the diary
# consists ONLY of regelmaessige berufliche Wege summary legs, no individually
# reported trip) from the realisable plan-source pool and remap persons
# sourced from one. Default ON. Read only when diary_plan_match is ON (see the
# note on that key re: the Wege table + src_* facts being read/attached
# regardless of this flag).
KEY_EXCLUDE_RBW_LEGS = "braunschweig.population.popsim.exclude_rbw_legs"
DEFAULT_EXCLUDE_RBW_LEGS = True
# Treat a diary that starts by arriving home (first_so1 == 2, i.e. the
# reporting day begins mid-trip and the first RECORDED leg only arrives home)
# as having that leading leg dropped when counting direct legs, and remap a
# plan source whose diary becomes empty after the drop. Default ON. Read by
# braunschweig.popsim.completed_donor (plan-source realisability, only when
# diary_plan_match is ON), by braunschweig.popsim.trips_stage (the leg is
# actually dropped there) and by braunschweig.popsim.stage, whose trip_class
# seed SUBTRACTS exactly that dropped leg when trip_class_seed_counts_closure
# is on (controller ruling R20) -- all three must see the SAME value, or seed
# and plan count different days again.
KEY_DROP_LEADING_ARRIVE_HOME_LEG = "braunschweig.population.popsim.drop_leading_arrive_home_leg"
DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG = True
# The repairs of the MiD Wege table that stop invented home-to-home trips (issue #375; rules:
# braunschweig.popsim.mid.leg_repairs, reasons: ADR-0279). They act inside mid.donor.load_mid_wege, so EVERY stage
# that loads the table must declare them through configure_mid_leg_repairs and pass mid_leg_repair_options --
# otherwise seed, plan and distance pools read different diaries. Default OFF (the delivery as is);
# configs/base_bs.yml sets every switch to true. A bound applies only while its switch is on.
KEY_INFER_DAY_START_AWAY = "braunschweig.population.popsim.infer_day_start_away"
KEY_DAY_START_AWAY_BEFORE_HOUR = "braunschweig.population.popsim.day_start_away_before_hour"
KEY_INFER_DAY_START_FROM_NIGHT_SHIFT = "braunschweig.population.popsim.infer_day_start_from_night_shift"
KEY_RETURN_LEGS_TO_PREVIOUS_ORIGIN = "braunschweig.population.popsim.return_legs_to_previous_origin"
KEY_DROP_INSERTED_HOME_COPIES = "braunschweig.population.popsim.drop_inserted_home_copies"
KEY_MERGE_HOME_STAGES = "braunschweig.population.popsim.merge_home_stages"
KEY_HOME_STAGE_MAX_GAP_MINUTES = "braunschweig.population.popsim.home_stage_max_gap_minutes"
# Trips between two stays at the one place of work or school (issue #901, ADR-0316).
KEY_MERGE_WORK_AND_SCHOOL_STAGES = "braunschweig.population.popsim.merge_work_and_school_stages"
KEY_WORK_SCHOOL_STAGE_MAX_GAP_MINUTES = "braunschweig.population.popsim.work_school_stage_max_gap_minutes"
KEY_RECODE_WAY_HOME = "braunschweig.population.popsim.recode_way_home_reported_as_work_or_school"
KEY_WAY_HOME_MIN_STAY_MINUTES = "braunschweig.population.popsim.way_home_min_stay_minutes"
KEY_DROP_BUSINESS_LEGS = "braunschweig.population.popsim.drop_business_legs_between_work_stays"
KEY_INSERT_MISSING_OUTBOUND_LEGS = "braunschweig.population.popsim.insert_missing_outbound_legs"
MID_LEG_REPAIR_SWITCHES = (KEY_INFER_DAY_START_AWAY, KEY_INFER_DAY_START_FROM_NIGHT_SHIFT,
                           KEY_RETURN_LEGS_TO_PREVIOUS_ORIGIN, KEY_DROP_INSERTED_HOME_COPIES, KEY_MERGE_HOME_STAGES,
                           KEY_MERGE_WORK_AND_SCHOOL_STAGES, KEY_RECODE_WAY_HOME, KEY_DROP_BUSINESS_LEGS,
                           KEY_INSERT_MISSING_OUTBOUND_LEGS)
# ASSUMPTION: a cut in a gradual decline. More than half of the first legs before 02:00 lead home, about one in
# a hundred later in the day; from this hour on the share is close to that level (measured: ADR-0279).
DEFAULT_DAY_START_AWAY_BEFORE_HOUR = 4
# ASSUMPTION: a cut in a smooth decline, not a break in the data. The share of mode changes between two legs
# home falls steadily with the gap up to one hour (measured: ADR-0279); longer waits for public transport exist.
DEFAULT_HOME_STAGE_MAX_GAP_MINUTES = 10
# ASSUMPTION: the bound of the ways home. Between two legs to work the share of mode changes falls in the same way;
# between two legs to school it stays high up to half an hour, so some stages remain two trips (measured: ADR-0316).
DEFAULT_WORK_SCHOOL_STAGE_MAX_GAP_MINUTES = 10
# ASSUMPTION: a cut in a gradual rise. From this stay on about half or more of the second legs to work and most of
# those to school are as long as the way there. For school the share is high from about two hours on, so some ways
# home after a short school day keep their code (measured: ADR-0316).
DEFAULT_WAY_HOME_MIN_STAY_MINUTES = 240
# switch -> (its bound, default, exclusive upper limit); hours of the day / minutes
_MID_LEG_REPAIR_BOUNDS = {
    KEY_INFER_DAY_START_AWAY: (KEY_DAY_START_AWAY_BEFORE_HOUR, DEFAULT_DAY_START_AWAY_BEFORE_HOUR, 24),
    KEY_MERGE_HOME_STAGES: (KEY_HOME_STAGE_MAX_GAP_MINUTES, DEFAULT_HOME_STAGE_MAX_GAP_MINUTES, 720),
    KEY_MERGE_WORK_AND_SCHOOL_STAGES: (KEY_WORK_SCHOOL_STAGE_MAX_GAP_MINUTES,
                                       DEFAULT_WORK_SCHOOL_STAGE_MAX_GAP_MINUTES, 720),
    KEY_RECODE_WAY_HOME: (KEY_WAY_HOME_MIN_STAY_MINUTES, DEFAULT_WAY_HOME_MIN_STAY_MINUTES, 1440),
}


def _boolean_switch(key: str, value) -> bool:
    """``value`` as a boolean (unset is off); text raises, because ``"off"`` and ``"false"`` would count as on."""
    if isinstance(value, str):
        raise ValueError(f"{key} must be true or false, got the text {value!r}")
    return bool(value)


def require_kept_times_for_inserted_legs(insert_missing_outbound_legs: bool, time_imputation_mode: str) -> None:
    """Refuse inserted ways out with ``whole_chain``: an inserted leg has no clock times, and that mode redraws
    every reported time of a diary with an unanswered one."""
    if insert_missing_outbound_legs and time_imputation_mode == "whole_chain":
        raise ValueError(f"{KEY_INSERT_MISSING_OUTBOUND_LEGS} needs {KEY_TIME_IMPUTATION_MODE}: keep_readable, got "
                         f"{time_imputation_mode!r}, which redraws the reported times of every diary with an "
                         "unanswered one; set the switch to false for this run.")


def configure_mid_leg_repairs(context, *, source: str = "mid") -> None:
    """Declare the MiD leg repairs in a stage's ``configure``; refuse them for another donor source."""
    active = sorted(key for key in MID_LEG_REPAIR_SWITCHES if _boolean_switch(key, context.config(key, False)))
    for bound, default, _limit in _MID_LEG_REPAIR_BOUNDS.values():
        context.config(bound, default)
    if source != "mid" and active:
        raise ValueError(f"{active} repair the MiD Wege table and cannot apply to the donor source {source!r}; "
                         "set them to false for this run.")
    if KEY_INSERT_MISSING_OUTBOUND_LEGS in active:
        require_kept_times_for_inserted_legs(
            True, context.config(KEY_TIME_IMPUTATION_MODE, DEFAULT_TIME_IMPUTATION_MODE))


#: Written into ``context.path()`` of every stage that loads the repaired table: the counts of each rule.
MID_LEG_REPAIRS_REPORT_FILE = "mid_leg_repairs_report.json"


def mid_leg_repair_options(context, *, write_report: bool = True) -> dict:
    """The switched-on repairs as keyword arguments of ``mid.donor.load_mid_wege`` (empty when all are off).

    ``write_report=False`` is for scripts whose context has no stage directory.
    """
    options = {}
    for key in MID_LEG_REPAIR_SWITCHES:
        if not _boolean_switch(key, context.config(key)):
            continue
        options[key.rsplit(".", 1)[-1]] = True
        if key in _MID_LEG_REPAIR_BOUNDS:
            bound, _default, limit = _MID_LEG_REPAIR_BOUNDS[key]
            value = float(context.config(bound))
            if not 0 <= value < limit:
                raise ValueError(f"{bound}={value} is outside [0, {limit})")
            options[bound.rsplit(".", 1)[-1]] = value
    if options and write_report:
        options["report_file"] = str(Path(context.path()) / MID_LEG_REPAIRS_REPORT_FILE)
    return options


# Keep the day OPEN (no invented return-home trip) for MiD donors who report an
# overnight trip on the reporting day (P_STREISE; decision in
# braunschweig.popsim.overnight_open_end). Default ON (project rule: new features
# default on). Read by braunschweig.popsim.stage (the trip_class seed counts +0
# instead of +1 for a kept-open donor), by braunschweig.popsim.trips_stage (no
# closure is appended) and by braunschweig.synthesis.commute_day.home_office_donors_stage
# -- all readers must see the SAME value, or seed and plan count different days.
KEY_KEEP_OVERNIGHT_OPEN_ENDS = "braunschweig.population.popsim.keep_overnight_open_ends"
DEFAULT_KEEP_OVERNIGHT_OPEN_ENDS = True
# Warn threshold (a share in [0, 1], unit: fraction of open-end diaries) for the open-end MiD
# diaries whose owner gave no usable overnight answer (P_STREISE 9 / 610): above it
# braunschweig.popsim.overnight_open_end logs a WARNING, because such days are closed by default
# and a high share means the answer is mis-read or mis-joined. ASSUMPTION: 0.20 is a plausibility
# bound, not a reference value (the no-answer share over all MiD persons is in
# docs/runs/i694-overnight-open-end-smoke-1pct-2026-11-27.yml). Read, like the key above, by
# braunschweig.popsim.stage, braunschweig.popsim.trips_stage and
# braunschweig.synthesis.commute_day.home_office_donors_stage; it only warns, it never changes
# a decision, so it is not part of ENTD_REJECTED_KEYS.
KEY_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE = (
    "braunschweig.population.popsim.overnight_open_end_max_no_answer_share")
DEFAULT_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE = 0.20
# Dwell-time model applied when a synthesised trip-chain closure is needed
# (spec 2026-09-05-plan-structure-fix-design.md): "empirical" (default) draws
# the closing dwell duration from the observed distribution of the same purpose
# x arrival band; "fixed_1h" reproduces the previous hard-coded 3600 s constant
# BYTE-IDENTICALLY -- including the absence of the plan-time cap, which is an
# EMPIRICAL-path behaviour only (only a drawn dwell can exceed the bound where
# the constant would not; ruling R19). Read by braunschweig.popsim.trips_stage.
KEY_CLOSURE_DWELL_MODEL = "braunschweig.population.popsim.closure_dwell_model"
DEFAULT_CLOSURE_DWELL_MODEL = "empirical"
# Minimum number of observations a (purpose x arrival band) cell of the EMPIRICAL
# closure-dwell model must hold before it is drawn from directly; a thinner cell
# falls back to the purpose marginal (rate logged). Positive integer, default 30.
# Inert when closure_dwell_model is "fixed_1h". Read by
# braunschweig.popsim.trips_stage.
KEY_CLOSURE_DWELL_MIN_OBS = "braunschweig.population.popsim.closure_dwell_min_obs"
# Warn bound of the coded-time imputation of the trip build (cascade stage A, issue #709, ADR-0219 decision 2):
# share in [0, 1] of the stage-A candidates WITH a readable MiD time whose readable times cannot be kept, so their
# whole chain is rewritten (braunschweig.popsim.time_imputation, module docstring). Above it the stage-A outcome
# summary is logged at warning level; it never raises and changes no time. ASSUMPTION: 0.20 is a parameter set
# here, not a measured value; a share above it means the readable times and wegmin_imp1 disagree systematically
# (a unit, code or column mismatch). Read by braunschweig.popsim.trips_stage (other callers of the trip build use
# the default). The default MUST equal braunschweig.popsim.time_imputation.DEFAULT_WHOLE_CHAIN_FALLBACK_WARN_SHARE
# (the module that owns the rule); repeated as a literal because this module is a leaf, pinned equal by
# tests/test_popsim_time_imputation.py. It only warns, so it is not part of ENTD_REJECTED_KEYS (ENTD has no
# wegmin_imp1, stage A never runs there).
KEY_TIME_IMPUTATION_WHOLE_CHAIN_FALLBACK_WARN_SHARE = (
    "braunschweig.population.popsim.time_imputation_whole_chain_fallback_warn_share")
DEFAULT_TIME_IMPUTATION_WHOLE_CHAIN_FALLBACK_WARN_SHARE = 0.20
# Mode of the coded-time imputation of the trip build (cascade stage A, issue #709, ADR-0219 decision 2):
# "keep_readable" (default, project rule: new features default on) keeps every readable reported MiD time and
# imputes only the missing ones; "whole_chain" restores the behaviour before (every chain with an unreadable time is
# rewritten whole), byte-identical to base commit 8a13c796 (rule: braunschweig.popsim.time_imputation module
# docstring). It changes trip times and, through the PopulationSim seed's imputed-time marker, the work_time_class
# seed, so EVERY reader must see the SAME value: braunschweig.popsim.trips_stage (the trip build),
# braunschweig.popsim.stage (the seed) and braunschweig.synthesis.commute_day.home_office_donors_stage (the donor
# days). The default MUST equal braunschweig.popsim.time_imputation.MODE_KEEP_READABLE (pinned by
# tests/test_popsim_time_imputation.py). MiD only in effect (ENTD has no wegmin_imp1, stage A never runs), so it is
# not part of ENTD_REJECTED_KEYS.
KEY_TIME_IMPUTATION_MODE = "braunschweig.population.popsim.time_imputation_mode"
DEFAULT_TIME_IMPUTATION_MODE = "keep_readable"
# Day placement of the reported MiD trip times in the trip build (issue #709 cleanup, ADR-0220): "next_day_flag"
# (default, project rule: new features default on) places every readable clock on its day by MiD's next-day flag
# W_FOLGETAG and repairs the times without any 24 h shift (a person whose placed times stay inconsistent is unfixable
# and replaced in stage B); "clock_order" restores the clock-order midnight repair of data.hts.hts.fix_trip_times for
# every diary, byte-identical to the trip build of commit d5a71328 (rule: braunschweig.popsim.mid_day_placement module
# docstring). Combination with KEY_TIME_IMPUTATION_MODE: "whole_chain" (the base build of 8a13c796) requires
# "clock_order" and raises otherwise; "keep_readable" works with both ("clock_order" is then the d5a71328 build).
# Read by every stage that builds MiD trips: braunschweig.popsim.trips_stage (and its closure-dwell donor build),
# braunschweig.synthesis.commute_day.home_office_donors_stage and braunschweig.data.hts.mid_donor; and by
# braunschweig.popsim.stage, whose work_time_class seed reads the stays on the clocks the trip build places and
# repairs (braunschweig.calibration.work_time_classes.stays_from_mid_legs), so EVERY reader must see the SAME value.
# The default
# MUST equal braunschweig.popsim.mid_day_placement.DEFAULT_MID_DAY_PLACEMENT (pinned by tests/test_mid_day_placement.py).
# With next_day_flag a missing W_FOLGETAG column or value raises (the next day is never guessed; the column is in
# mid.MID_WEGE_REQUIRED_COLS). ENTD trips never pass through this build (the ENTD source logs that the flag does not
# apply), so the key is not part of ENTD_REJECTED_KEYS.
KEY_MID_DAY_PLACEMENT = "braunschweig.population.popsim.mid_day_placement"
DEFAULT_MID_DAY_PLACEMENT = "next_day_flag"
# Warn bound in [0, 1] of that placement: share of the persons with every time readable that are inconsistent after
# the placement. Above it the placement's outcome summary is logged at warning level;
# it never raises and changes no time. ASSUMPTION: 0.01 is a parameter set here, not a measured value; a share above
# it means the flag and the clocks disagree systematically (a join, code or column mismatch). Read by the stages of
# KEY_MID_DAY_PLACEMENT. The default MUST equal braunschweig.popsim.mid_day_placement.DEFAULT_INCONSISTENT_WARN_SHARE
# (pinned by tests/test_mid_day_placement.py).
KEY_MID_DAY_PLACEMENT_INCONSISTENT_WARN_SHARE = "braunschweig.population.popsim.mid_day_placement_inconsistent_warn_share"
DEFAULT_MID_DAY_PLACEMENT_INCONSISTENT_WARN_SHARE = 0.01
# Seed the trip_class KREIS-control seed counts from the CLOSURE-augmented
# diary (i.e. after a synthesised closing leg is added) rather than the raw
# MiD anzwege1. Default ON (project rule: new features default on). Read by
# braunschweig.popsim.stage.
KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE = "braunschweig.population.popsim.trip_class_seed_counts_closure"
# Map the PASSIVE escort leg (MiD W_ZWECK 13, the escorted child's own trip) to the
# education purpose (issue #256). This is a TRIP-BUILD flag, declared with this exact
# unprefixed key name and this exact default by braunschweig.popsim.trips_stage and
# braunschweig.synthesis.commute_day.home_office_donors_stage (synpp requires every stage
# that READS a key to declare it, so the declaration -- not the fact -- is repeated).
# THIS stage reads it because the education_flag KREIS-control seed must count the same
# codes as education that the trip build does (Plan B, issue #368): a seed built from
# {3, 11, 12} while the plan realises {3, 11, 12, 13} as education would make the control
# and the plan describe different days -- the same seed-vs-plan mismatch
# KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE exists to close. All stages must therefore see the
# SAME value. Read by braunschweig.popsim.stage -> mid.derive_education_flag_seed.
KEY_ESCORT_PASSIVE_EDUCATION = "escort_passive_education"
DEFAULT_ESCORT_PASSIVE_EDUCATION = False

# Map MiD W_ZWECK 10 ("anderer Zweck") to the leisure purpose (issue #373, ADR-0111):
# MiD's own hwzweck1 derivation folds code 10 to 6 Freizeit for 100% of legs (committed
# evidence table mid2023_w_zweck_by_hwzweck1.csv), so the trip build, the seed and the
# distance layers must all treat it as leisure or they describe different days again --
# the same seed-vs-plan mismatch class KEY_ESCORT_PASSIVE_EDUCATION exists to close. A
# TRIP-BUILD flag, declared with this exact unprefixed key name (like
# escort_passive_education) by every stage that reads it: braunschweig.popsim.trips_stage,
# braunschweig.popsim.distance_distributions, braunschweig.popsim.stage (the
# leisure_participation KREIS-control seed must count the same W_ZWECK codes as leisure
# that the trip build does) and
# braunschweig.synthesis.commute_day.home_office_donors_stage. Default True is the
# PRODUCTION default (issue #373 task 2); the CODE default of the map_purpose /
# build_trip_table / participation_w_zweck keyword arguments stays False so a direct
# caller/test that omits it keeps today's behaviour.
KEY_W_ZWECK_10_AS_LEISURE = "w_zweck_10_as_leisure"
DEFAULT_W_ZWECK_10_AS_LEISURE = True

# Give a PAIRED passive escort leg (MiD W_ZWECK 13, "Begleitung, passiv") the purpose derived
# from the accompanying adult's W_ZWECK instead of the flat escort_passive_education relabel
# (issue #372, ADR-0112): the escorted child is wherever the adult went, and raw MiD B1 analysis
# (2026-09-09) puts the adult's own escort leg -- the only case that really is the child's own
# Kita/school trip -- at only ~21 % of the paired code-13 legs, so the flat "education" relabel is
# wrong for the other ~79 %. A TRIP-BUILD flag, declared with this exact unprefixed key name (like
# escort_passive_education / w_zweck_10_as_leisure) by every stage that reads it:
# braunschweig.popsim.trips_stage, braunschweig.popsim.distance_distributions,
# braunschweig.popsim.stage (its education_flag KREIS-control seed must count exactly the code-13
# legs the trip build realises as education -- the seed-vs-plan mismatch class
# KEY_ESCORT_PASSIVE_EDUCATION exists to close) and
# braunschweig.synthesis.commute_day.home_office_donors_stage. Default True is the PRODUCTION
# default (project rule: new features default on); the CODE default of the map_purpose /
# build_trip_table / trips_stage.run keyword arguments stays False so a direct caller/test that
# omits it keeps today's behaviour.
#
# THE ONE STATEMENT of this flag's two defaults (referenced, never repeated, elsewhere): the
# CODE / DECLARED default is False; the PRODUCTION value true is set in configs/base_bs.yml (added
# by task 7 of issue #372 together with ADR-0112), so a config that does NOT compose that base
# leaves the feature off. The declared default is False, like KEY_ESCORT_PASSIVE_EDUCATION's above and
# unlike KEY_W_ZWECK_10_AS_LEISURE's, because this flag REQUIRES escort_purpose, whose own
# declared default is False: a True declared default would make the declared default SET
# internally inconsistent -- a config that sets nothing would abort inside
# braunschweig.popsim.trips_stage after the full PopulationSim balancing, which is exactly the
# failure issue #373 fix round 1 found and the ENTD_REJECTED_KEYS guard below exists to prevent.
# The same split applies to KEY_PASSIVE_PAIR_MAX_GAP_MINUTES below.
KEY_ESCORT_PASSIVE_FROM_ADULT = "escort_passive_from_adult"
DEFAULT_ESCORT_PASSIVE_FROM_ADULT = False
# Maximum |departure-time gap| in MINUTES between a passive escort leg and the adult leg it is
# paired with; a nearest candidate farther than this leaves the leg UNPAIRED (it then keeps the
# escort_passive_education rule). Unit: minutes. Valid range: > 0. Inert while
# KEY_ESCORT_PASSIVE_FROM_ADULT is off.
#
# The default MUST equal braunschweig.popsim.escort_pairing.DEFAULT_MAX_GAP_MINUTES (the module
# that OWNS the pairing, and where the 94.8 %-within-15-minutes raw-MiD measurement behind the
# value is documented). It is repeated as a literal here because THIS module is a leaf by
# contract (see the module docstring: no imports from this package), and pinned equal by
# tests/test_popsim_trips.py::test_passive_pair_gap_default_agrees_across_its_three_homes.
KEY_PASSIVE_PAIR_MAX_GAP_MINUTES = "escort_passive_pair_max_gap_minutes"
DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES = 15.0
# Minimum age in YEARS a household member must have for their leg to count as a candidate
# ESCORTING ADULT in that same DONOR-side pairing; a passive leg whose household has no member
# at or above this age is UNPAIRED_NO_ADULT (it then keeps the escort_passive_education rule).
# Unit: years. Valid range: > 0 (integer). Inert while KEY_ESCORT_PASSIVE_FROM_ADULT is off.
#
# Distinct from the SYNTHETIC-side surrogate floor
# (braunschweig.synthesis.locations.passive_joint_links.KEY_SURROGATE_MIN_AGE_YEARS, default 14,
# ADR-0127): that one picks a stand-in household member for an already-paired child whose donor
# adult is absent from the synthetic household, this one decides who the DONOR pairing may treat
# as the escorting adult in the MiD diary in the first place. Two parameters, two defaults,
# deliberately visible side by side (ADR-0112 amendment).
#
# The default MUST equal braunschweig.popsim.escort_pairing.DEFAULT_ADULT_MIN_AGE (the module
# that OWNS the pairing). It is repeated as a literal here for the same reason the gap's default
# is -- THIS module is a leaf by contract (see the module docstring: no imports from this
# package) -- and pinned equal by tests/test_popsim_trips.py::
# test_passive_pair_adult_min_age_default_agrees_across_its_three_homes.
KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS = "escort_passive_pair_adult_min_age_years"
DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS = 18

# W_ZWD codeplan no-detail sentinel treatment (issue #242 Task 5, ADR-0113): moves the
# two NO-DETAIL ("keine Angabe") W_ZWD codes -- 799 "Freizeit k.A." (in
# purpose_subtype.LEISURE_GROUPS["leisure_activity"]) and 699 "Erledigung k.A." (in
# purpose_subtype.OTHER_ERRAND_GROUPS["other_errand_long"]) -- out of their group and
# into their spec's sentinel set (purpose_subtype.leisure_spec() /
# other_errand_spec()). NOT a trip-build flag (trips_stage never reads it, so it is
# absent from ENTD_REJECTED_KEYS below); it only governs which purpose_subtype.
# SubtypeSpec two DOWNSTREAM MiD-only consumers estimate from. Declared with this
# exact unprefixed key name and this exact default by BOTH
# braunschweig.popsim.distance_distributions.configure (the leisure_activity /
# other_errand_long DISTANCE-layer donor pool, run() Steps 8/9) and
# braunschweig.synthesis.locations.secondary_chainsolvers.configure (the leisure/
# other subtype deciders' ESTIMATION, re-read via the single-argument execute-context
# form inside deciders.py's _build_leisure_subtype_decider /
# _build_other_subtype_decider) -- all three sites import this constant rather than
# retyping the key string, so they cannot silently resolve different keys or
# defaults. Default True (project rule: new features default on); the production
# value is also set in configs/base_bs.yml (issue #242 Task 7).
KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS = "purpose_subtype_codeplan_sentinels"
DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS = True

# leisure_unspecified_subtype (issue #373, ADR-0115): MiD W_ZWECK 10 legs -- leisure via
# w_zweck_10_as_leisure, never carrying a W_ZWD detail -- form the fifth leisure subtype
# "leisure_unspecified" with its own distance layer instead of being imputed one of the four W_ZWD
# groups. Read by braunschweig.popsim.distance_distributions (the layer) AND
# braunschweig.synthesis.locations.secondary_chainsolvers (the decider); both must resolve the same
# value. Effective only with secondary_leisure_subtype_split on; REQUIRES w_zweck_10_as_leisure
# (both stages raise at configure time otherwise: with the fold off no code-10 leg is leisure, so
# the class would be estimated but never realised). Not a trip-build key -> not in
# ENTD_REJECTED_KEYS (same reasoning as KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS).
KEY_LEISURE_UNSPECIFIED_SUBTYPE = "leisure_unspecified_subtype"
DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE = True

# secondary_mid_weekday_legs_only (issue #373, ADR-0116): the secondary distance layers
# (braunschweig.popsim.distance_distributions, ALL layers -- aggregate, per-purpose and every
# subtype layer) and the three MiD-based subtype deciders
# (braunschweig.synthesis.locations.secondary_chainsolvers.deciders) estimate on the WEEKDAY
# diary universe -- the seed's own day filter and no rbW summary records
# (braunschweig.popsim.trips.weekday_diary_leg_mask) -- instead of every delivered MiD Wege row.
# The synthetic population IS a weekday, and the committed MiD reference tables measure that
# same universe, so without this a Tuesday plan drew its leisure types and distances partly from
# weekend diaries (ADR-0115 "Two universes"). Both stages must resolve the SAME value: the
# decider labels a leg and the layer supplies that label's donor pool, so a config in which they
# disagreed would pair a label from one universe with a pool from the other -- hence the single
# home here and the imported constants in both configure() calls. Default True (project rule:
# new features default on); the CODE default of distance_distributions.run's keyword stays False
# so a direct caller/test that omits it keeps today's behaviour. NOT a trip-build key -> not in
# ENTD_REJECTED_KEYS (same reasoning as KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS: popsim_open keeps
# the ENTD distance CDFs and never estimates on MiD, so the key is inert there).
KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY = "secondary_mid_weekday_legs_only"
DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY = True

# secondary_loop_zero_displacement (issue #679, ADR-0207): the secondary location stage places a
# stroll or dog walk on foot or by bicycle at the place of the activity it starts from
# (braunschweig.synthesis.locations.secondary_chainsolvers.loops, whose KEY_ENABLED is this
# constant). Its home is here because braunschweig.popsim.distance_distributions reads it too (the
# guard of KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS below) and cannot import the loop module,
# which imports it. Code default False (the byte-identical OFF path); production true in
# configs/base_bs.yml. Not a trip-build key -> not in ENTD_REJECTED_KEYS.
KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT = "secondary_loop_zero_displacement"
DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT = False

# secondary_leisure_estimates_without_loops (issue #679, ADR-0207): with the loop placement on,
# the loop legs (purpose_subtype.drop_loop_legs: the strolls that are no out-and-back stroll) leave
# the chain, so ON leaves them out of the two leisure estimates the remaining legs use: the leisure
# subtype distance layers (braunschweig.popsim.distance_distributions.run, Step 8) and the leisure
# subtype decider's P(group | mode, tt_band)
# (secondary_chainsolvers.deciders._build_leisure_subtype_decider). Both stages declare it with
# these constants and must resolve the same value, or a leg labelled from a loop-free mix would
# draw its distance from a pool with loops (or the reverse). Requires
# secondary_leisure_subtype_split and KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT (both configure()
# calls raise otherwise). Code default False = today's estimates (byte-identical); production true
# in configs/base_bs.yml. Not a trip-build key -> not in ENTD_REJECTED_KEYS.
KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS = "secondary_leisure_estimates_without_loops"
DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS = False

# secondary_distance_region_factors (ADR-0260): scale the pooled MiD distance layers to the
# RegioStaR-7 type of the person's home municipality. Read by the stage that estimates the factors
# (braunschweig.popsim.distance_distributions) and by the stage that applies them
# (secondary_chainsolvers), hence one home here. Effective only with secondary_distance_by_purpose.
# _MODES lists the scaled modes, _MIN_LEGS (legs, > 0) the MiD legs a (purpose, mode, region type)
# cell needs; a smaller cell keeps the pooled layer and is reported. Not trip-build keys -> not in
# ENTD_REJECTED_KEYS.
KEY_SECONDARY_DISTANCE_REGION_FACTORS = "secondary_distance_region_factors"
DEFAULT_SECONDARY_DISTANCE_REGION_FACTORS = True
KEY_SECONDARY_DISTANCE_REGION_FACTOR_MODES = "secondary_distance_region_factor_modes"
DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MODES = ("car", "car_passenger", "pt")
KEY_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS = "secondary_distance_region_factor_min_legs"
DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS = 100
# Share of a run's draws (0-1) that may keep the pooled layer before secondary_chainsolvers warns;
# it raises when no draw is scaled at all.
KEY_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE = "secondary_distance_region_factor_warn_share"
DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_WARN_SHARE = 0.10
# secondary_distance_class_refinement (issue #818): a subtype distance layer (shop_daily,
# leisure_visit, other_escort, ...) takes the finer travel-time classes of its purpose layer; each
# own class keeps its MiD distance level through one factor
# (braunschweig.popsim.distance_distributions._refine_mode_classes). Read only by that stage;
# it needs secondary_distance_by_purpose (the layer builder raises without it). Code default False =
# today's layers (byte-identical); production sets it true in configs/base_bs.yml (owner exception,
# ADR-0268; only base_bs.yml sets the purpose layers, so a code default of True would break every
# other configuration). Not a trip-build key -> not in ENTD_REJECTED_KEYS.
KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT = "secondary_distance_class_refinement"
DEFAULT_SECONDARY_DISTANCE_CLASS_REFINEMENT = False
# Departure-time (start-time) model of the trip build and of the commute-day plan replacement
# (issue #123, ADR-0114): which of the three models in
# braunschweig.popsim.departure_time_model.MODELS shapes a person's FIRST departure --
# "eqasim_uniform" (the unchanged eqasim +/- min(1800 s, first departure) jitter), "derounded"
# (de-round inside the survey's own reporting grid) or "srv_mapped" (de-round, then quantile-map
# rank-preservingly onto the committed SrV first-departure distribution of that person's
# (purpose x harmonised group) cell). A FLAT key (like escort_passive_education /
# w_zweck_10_as_leisure), declared with this exact unprefixed name by every stage that reads it:
# braunschweig.popsim.trips_stage and braunschweig.synthesis.commute_day.trips_day_stage. Both
# must resolve the SAME value, or the pre-assignment day and the reporting day would be built
# with different start-time models.
#
# THE ONE STATEMENT of this flag's two defaults: the CODE / DECLARED default is
# "eqasim_uniform", i.e. the byte-identical OFF path -- a change of realised departure times must
# be an explicit, flagged decision, and the OFF path is also what EntdSource.build_trips accepts
# (see ENTD_REJECTED_KEYS below). The PRODUCTION value "srv_mapped" is set in configs/base_bs.yml
# by task 6 of issue #123, so a config that does NOT compose that base leaves the model off.
#
# The value is repeated here as a literal rather than imported from
# braunschweig.popsim.departure_time_model.MODEL_EQASIM_UNIFORM because THIS module is a leaf by
# contract (see the module docstring: no imports from this package); the two homes are pinned
# equal by tests/test_popsim_trips_stage.py::
# test_departure_time_model_default_agrees_with_the_model_module -- the same treatment
# DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES gets above.
KEY_DEPARTURE_TIME_MODEL = "departure_time_model"
DEFAULT_DEPARTURE_TIME_MODEL = "eqasim_uniform"

# The three PARAMETERS of the srv_mapped model's coarsening ladder and its median-shift guard
# (braunschweig.popsim.departure_time_model.quantile_map_first_departures /
# apply_departure_time_model own the semantics; these constants only state the values the stages
# declare them with). All three are inert unless KEY_DEPARTURE_TIME_MODEL is "srv_mapped".
# Unlike the model key itself they are NOT MiD-only, so they are deliberately absent from
# ENTD_REJECTED_KEYS: they size a mapping the model-key rejection already forbids on that path.
#
# Minimum unweighted SrV observations a reference cell must carry for the ladder to map onto it.
# Unit: persons (unweighted survey observations). Valid range: >= 1.
KEY_DEPARTURE_TIME_MIN_REFERENCE_N = "departure_time_mapping_min_reference_n"
DEFAULT_DEPARTURE_TIME_MIN_REFERENCE_N = 200
# Minimum size of a ladder rung's RANKING BASE -- the distribution a person's quantile is computed
# in -- for that rung to be used; a thinner one climbs to the next rung instead of being ranked
# against the reference on its own. ONE rule at both call sites (rulings A-R18 / A-R20): the base is
# the model population of that rung's own key, arriving as the mapped set itself in the
# whole-population trip build and as the POPULATION ranking context in the reporting-day splice.
# Clamped to >= 1 in the model, as min_reference_n is: a rung with an EMPTY base is never usable.
# Unit: persons (synthetic). Valid range: >= 1.
KEY_DEPARTURE_TIME_MIN_MODEL_N = "departure_time_mapping_min_model_n"
DEFAULT_DEPARTURE_TIME_MIN_MODEL_N = 50
# Cell-level observability guard: a mapping cell whose median |shift| exceeds this is WARNED
# about, naming the cell and both its medians. Unit: hours. Valid range: > 0. The offsets are
# never clipped to it -- a large shift is a finding about the donor, not something to hide.
KEY_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS = "departure_time_mapping_max_median_shift_hours"
DEFAULT_DEPARTURE_TIME_MAX_MEDIAN_SHIFT_HOURS = 2.0
# Class guard of the first-departure model (issue #709, ADR-0224): with true the derounded and the
# srv_mapped model keep the work_time_class (early / late / evening / other) of a person's day at
# the own workplace, so neither the de-rounding draw nor the mapping onto the SrV distribution can
# move a worker from one class to another
# (braunschweig.popsim.departure_time_model.apply_departure_time_model, keep_work_time_class). It
# is inert for eqasim_uniform only (that model logs that it ignores it). Both stages that apply the
# model must resolve the SAME value (the whole-population trip build and the reporting-day
# splice). The code / declared default is true; false is the model without the guard, byte-identical
# to the build before the guard. Why it is on, and what it costs: ADR-0224.
KEY_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS = "departure_time_keep_work_time_class"
DEFAULT_DEPARTURE_TIME_KEEP_WORK_TIME_CLASS = True

# exclude_no_answer_purpose_legs (issue #373 follow-up, ADR-0117): MiD legs whose MAIN purpose is
# the no-answer code W_ZWECK 99 ("keine Angabe", trips.W_ZWECK_NO_ANSWER_CODE) are excluded from
# every secondary ESTIMATION -- the per-purpose and per-subtype distance pools
# (braunschweig.popsim.distance_distributions) and the coarse other-split probabilities
# (braunschweig.synthesis.locations.secondary_chainsolvers.deciders) -- so the remaining purposes'
# shares and pools renormalise over legs whose purpose is actually known. The trip build is
# deliberately NOT changed: the leg is a real trip and keeps the "other" purpose the map assigns,
# because deleting it would remove a trip the person made and inventing a purpose would fabricate
# behaviour. Both stages must resolve the SAME value (one labels, the other supplies that label's
# pool). Not a trip-build key -> not in ENTD_REJECTED_KEYS (popsim_open keeps the ENTD CDFs and
# never estimates on MiD, so the key is inert there).
KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS = "exclude_no_answer_purpose_legs"
DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS = True

# MiD-only trip-build config keys that braunschweig.popsim.sources.entd.EntdSource.
# build_trips REJECTS on a non-default value, mapped to the SAFE (non-rejected) value
# each must be set to for a popsim_open (ENTD source) run -- ENTD carries none of the
# MiD-specific codings (W_RBW rbW-leg flag, W_SO1 diary start situation, W_ZWECK purpose
# vocabulary) or the MiD Wege table the empirical closure dwell is estimated from.
#
# Defined ONCE so a newly REJECTED keyword cannot silently reopen the bug issue #373 fix
# round 1 found: two popsim_open fixtures (config_popsim_open_braunschweig.yml,
# config_smoke_popsim_open_mini.yml) silently missed the w_zweck_10_as_leisure override
# this key's own addition required (it defaults to True, EntdSource.build_trips rejects
# True), so both configurations aborted inside braunschweig.popsim.trips_stage AFTER the
# full PopulationSim balancing. EntdSource.build_trips' rejection checks read this SAME
# dict for their comparison values (deferred import -- see that module's docstring for
# why config_keys cannot be imported at ITS module level), and
# tests/test_popsim_open_config.py's popsim_open config-parity guard reads it too, so a
# future MiD-only rejection (e.g. issue #373 task 4's two passive-escort keywords) is
# enforced on every popsim_open fixture automatically.
#
# All THREE passive-escort keys (issue #372 task 4; the age floor added by the issue #409
# follow-up) are listed, not only the boolean one (controller ruling C-R7): neither the gap
# threshold nor the adult age floor can do anything on an ENTD run either -- there is no
# W_ZWECK 13 to pair and no HP_ALTER/W_SZS household diary to pair it against -- so a run that
# deliberately TUNED one of them would otherwise be silently inert. That is the opposite
# treatment from
# closure_dwell_min_obs, which is accepted-and-ignored because it only sizes cells of a model the
# closure_dwell_model rejection already forbids building; a tuned gap has no such second guard
# naming it, and the parity guard over this dict is what keeps every popsim_open fixture honest.
#
# KEY_DEPARTURE_TIME_MODEL (issue #123 task 4) is listed for the same reason: the ENTD trip build
# (braunschweig.popsim.sources.entd_trips.build_trips) has its own eqasim jitter call and never
# reaches braunschweig.popsim.trips_stage.run, where the departure-time model is applied, so a
# non-default model configured for a popsim_open run would be silently unapplied. Its three
# NUMERIC parameters are deliberately NOT listed: they only size a mapping this rejection already
# forbids, which is the closure_dwell_min_obs treatment rather than the passive-pair-gap one --
# the model key itself names them in its message, so no tuned threshold can pass unnoticed.
ENTD_REJECTED_KEYS: dict[str, object] = {
    KEY_DONOR_MATCH_EDUCATION_ROLE: False,
    KEY_EXCLUDE_RBW_LEGS: False,
    KEY_DROP_LEADING_ARRIVE_HOME_LEG: False,
    **{key: False for key in MID_LEG_REPAIR_SWITCHES},
    KEY_CLOSURE_DWELL_MODEL: "fixed_1h",
    KEY_W_ZWECK_10_AS_LEISURE: False,
    KEY_ESCORT_PASSIVE_FROM_ADULT: False,
    KEY_PASSIVE_PAIR_MAX_GAP_MINUTES: DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS: DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    KEY_DEPARTURE_TIME_MODEL: DEFAULT_DEPARTURE_TIME_MODEL,
    # Issue #694: the overnight answer P_STREISE and the diary facts are MiD-only.
    KEY_KEEP_OVERNIGHT_OPEN_ENDS: False,
}


# Config toggle per KREIS attribute control (kreis_attribute_control.REGISTRY entry).
# economic_status keeps its historical key; the S1c additions get their own keys.
KEY_PT_TICKET_KREIS_CONTROL = "braunschweig.population.popsim.pt_ticket_kreis_control"
# never_pt group split (issue #329): when "on" (default; project rule), the
# four-group entry pt_ticket_group4 REPLACES pt_ticket_group in the rendered
# KREIS controls (same marginal, finer resolution -- never both). Requires
# pt_ticket_kreis_control "on"; "on" with the base control "off" is a config
# error (fail-fast). "off" restores the exact three-group behaviour.
KEY_PT_TICKET_NEVER_GROUP = "braunschweig.population.popsim.pt_ticket_never_group"

_KREIS_CONTROL_TOGGLE_KEY = {
    "economic_status": KEY_STATUS_KREIS_CONTROL,
    "number_of_cars": KEY_CARS_KREIS_CONTROL,
    "number_of_bicycles": KEY_BIKES_KREIS_CONTROL,
    "has_ebike": KEY_EBIKE_KREIS_CONTROL,
    "trip_class": KEY_TRIPS_KREIS_CONTROL,
    "employment_status": KEY_EMPLOYMENT_STATUS_KREIS_CONTROL,
    "pt_ticket_group": KEY_PT_TICKET_KREIS_CONTROL,
    "pt_ticket_group4": KEY_PT_TICKET_NEVER_GROUP,
    "work_participation": KEY_WORK_PARTICIPATION_CONTROL,
    "leisure_participation": KEY_LEISURE_PARTICIPATION_CONTROL,
    "education_participation": KEY_EDUCATION_PARTICIPATION_CONTROL,
    "escort_participation": KEY_ESCORT_PARTICIPATION_CONTROL,
    "work_by_employment": KEY_WORK_BY_EMPLOYMENT_CONTROL,
    # The three education-by-age entries share ONE toggle key (they are switched together).
    "education_0_5": KEY_EDUCATION_BY_AGE_CONTROL,
    "education_6_17": KEY_EDUCATION_BY_AGE_CONTROL,
    "education_18plus": KEY_EDUCATION_BY_AGE_CONTROL,
    # The two hard student entries share ONE toggle key (A3, ADR-0211).
    "student_education_18_29": KEY_STUDENT_EDUCATION_CONTROL,
    "student_education_30plus": KEY_STUDENT_EDUCATION_CONTROL,
    "student_work_leg": KEY_STUDENT_WORK_LEG_CONTROL,
    "student_season_ticket": KEY_STUDENT_SEASON_TICKET_CONTROL,
    "work_time_class": KEY_WORK_TIME_CLASS_CONTROL,
    "own_work_by_status": KEY_OWN_WORK_BY_STATUS_CONTROL,
}

# Shared default for the three education_by_age entries (Plan B, issue #368, ADR-0109):
# declared ONCE because they share a SINGLE config toggle (KEY_EDUCATION_BY_AGE_CONTROL,
# see _KREIS_CONTROL_TOGGLE_KEY above) -- a real run only ever resolves ONE value for all
# three, so their _KREIS_CONTROL_DEFAULT entries must be textually identical by
# construction, not merely equal by coincidence. Without this, `configure()` reads
# _KREIS_CONTROL_DEFAULT["education_6_17"] while a test double resolving the shared
# toggle key by iterating this dict (or _KREIS_CONTROL_TOGGLE_KEY) could silently pick up
# a DIFFERENT one of the three names first and diverge from configure() the moment a
# future edit changes just one of the three literals.
_EDUCATION_BY_AGE_DEFAULT = "on"

# Per-entry default for its toggle (project rule: new features default "on"). has_ebike
# was blocked pending server verification of the MiD household e-bike column (issue
# #116); that verification landed 2026-07-08 (H_ANZPED, see KEY_EBIKE_SEED_COLUMN), and
# both seed paths (load_mid_seed and project_completed_seed) now derive it, so it
# defaults "on" like the other three entries.
_KREIS_CONTROL_DEFAULT = {
    "economic_status": "on",
    "number_of_cars": "on",
    "number_of_bicycles": "on",
    "has_ebike": "on",
    "trip_class": "on",
    "employment_status": "on",
    "pt_ticket_group": "on",
    "pt_ticket_group4": "on",
    # work_participation / education_participation flip to "off" (Plan B, issue #368,
    # ADR-0109): work_by_employment / education_by_age REPLACE them by default. The
    # OFF-path tests (tests/test_participation_universe_controls.py) pin that turning the
    # new controls off and these two back on reproduces exactly today's legacy active set.
    "work_participation": "off",
    "leisure_participation": "on",
    "education_participation": "off",
    "escort_participation": "on",
    "work_by_employment": "on",
    "education_0_5": _EDUCATION_BY_AGE_DEFAULT,
    "education_6_17": _EDUCATION_BY_AGE_DEFAULT,
    "education_18plus": _EDUCATION_BY_AGE_DEFAULT,
    # A3 of the student design (ADR-0211): the two hard entries read the shared default of their
    # one toggle, like the education-by-age family above.
    "student_education_18_29": DEFAULT_STUDENT_EDUCATION_CONTROL,
    "student_education_30plus": DEFAULT_STUDENT_EDUCATION_CONTROL,
    "student_work_leg": "on",
    "student_season_ticket": "on",
    # Issue #709 (shift days, ADR-0219).
    "work_time_class": "on",
    "own_work_by_status": "off",  # #419: adverse shifts in the smaller employment groups.
}


def validate_kreis_consistency_keys(
        apportionment, follow_grids, employment_level_source, fine_tolerance, fine_min_persons,
        employment_level_sources) -> None:
    """Reject an invalid value of the five #658 input-consistency keys, naming the key.

    ``employment_level_sources`` is the accepted set of ``employment_level_source`` (owned by
    ``braunschweig.popsim.mid.batch_folders.EMPLOYMENT_LEVEL_SOURCES``; passed in because this
    module is a leaf).

    Raises:
        ValueError: ``kreis_batch_apportionment`` or ``employment_level_source`` is not one of its
            allowed strings, ``kreis_controls_follow_grids`` is not a bool, ``kreis_fine_tolerance``
            is not a number >= 0, or ``kreis_fine_min_persons`` is not an integer >= 0.
    """
    if apportionment not in KREIS_BATCH_APPORTIONMENTS:
        raise ValueError(f"{KEY_KREIS_BATCH_APPORTIONMENT} must be one of "
                         f"{KREIS_BATCH_APPORTIONMENTS}, got {apportionment!r}")
    if not isinstance(follow_grids, bool):
        raise ValueError(f"{KEY_KREIS_CONTROLS_FOLLOW_GRIDS} must be true or false, "
                         f"got {follow_grids!r}")
    if employment_level_source not in tuple(employment_level_sources):
        raise ValueError(f"{KEY_EMPLOYMENT_LEVEL_SOURCE} must be one of "
                         f"{tuple(employment_level_sources)}, got {employment_level_source!r}")
    if (isinstance(fine_tolerance, bool) or not isinstance(fine_tolerance, (int, float))
            or not fine_tolerance >= 0):
        raise ValueError(f"{KEY_KREIS_FINE_TOLERANCE} must be a number >= 0, got {fine_tolerance!r}")
    if (isinstance(fine_min_persons, bool) or not isinstance(fine_min_persons, int)
            or fine_min_persons < 0):
        raise ValueError(f"{KEY_KREIS_FINE_MIN_PERSONS} must be an integer >= 0, "
                         f"got {fine_min_persons!r}")


def validate_household_universe_keys(move_persons, max_persons, family_controls,
                                     family_controls_modes,
                                     further_adult_share=LONE_PARENT_FURTHER_ADULT_SHARE_DEFAULT,
                                     private_households_only=PRIVATE_HOUSEHOLDS_ONLY_DEFAULT) -> None:
    """Reject an invalid value of the household-universe keys (#659, #927, #938), naming the key.

    ``family_controls_modes`` is the accepted set of ``family_controls`` (owned by
    ``braunschweig.popsim.control_spec.FAMILY_CONTROLS_MODES``; passed in because this module is a
    leaf).

    Raises:
        ValueError: ``move_persons_of_household_less_cells`` is not a bool,
            ``household_less_cell_max_persons`` is not a finite number > 0, or ``family_controls`` is not
            one of its allowed strings, ``lone_parent_further_adult_share`` is not a number
            0 <= x < 1, or it is above 0 without ``family_controls`` "minor_child_1km", or
            ``private_households_only`` is not a bool.
    """
    if not isinstance(move_persons, bool):
        raise ValueError(f"{KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS} must be true or false, "
                         f"got {move_persons!r}")
    if (isinstance(max_persons, bool) or not isinstance(max_persons, (int, float))
            or not math.isfinite(max_persons) or not max_persons > 0):
        raise ValueError(f"{KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS} must be a finite number > 0, "
                         f"got {max_persons!r}")
    if family_controls not in tuple(family_controls_modes):
        raise ValueError(f"{KEY_FAMILY_CONTROLS} must be one of {tuple(family_controls_modes)}, "
                         f"got {family_controls!r}")
    if (isinstance(further_adult_share, bool) or not isinstance(further_adult_share, (int, float))
            or not 0 <= further_adult_share < 1):
        raise ValueError(f"{KEY_LONE_PARENT_FURTHER_ADULT_SHARE} must be a number 0 <= x < 1, "
                         f"got {further_adult_share!r}")
    if further_adult_share > 0 and family_controls != "minor_child_1km":
        raise ValueError(f"{KEY_LONE_PARENT_FURTHER_ADULT_SHARE} is {further_adult_share!r} but "
                         f"{KEY_FAMILY_CONTROLS} is {family_controls!r}: only the 'minor_child_1km' "
                         "targets have the one-adult and multi-adult classes it moves between.")
    if not isinstance(private_households_only, bool):
        raise ValueError(f"{KEY_PRIVATE_HOUSEHOLDS_ONLY} must be true or false, "
                         f"got {private_households_only!r}")


def validate_seed_resolve_vocational_degree(enabled, *, complete_members, source_name, controls_source,
                                            control_tiers, apportionment) -> None:
    """Reject a non-boolean ``seed_resolve_vocational_degree``, or True in a run that cannot carry it.

    Raises:
        ValueError: the value is not a boolean, or it is True without member completion of the "mid" source
            (the degrees are resolved on the completed donor persons), without the catalog tier3 controls or
            without the universe apportionment (only then are the single-year age columns of the persons
            from 15 loaded). The message names both keys.
    """
    key = KEY_SEED_RESOLVE_VOCATIONAL_DEGREE
    if not isinstance(enabled, bool):
        raise ValueError(f"{key} must be true or false, got {enabled!r}")
    if not enabled:
        return
    for other, value, needed, fulfilled in (
            (KEY_COMPLETE_MEMBERS, complete_members, "true", bool(complete_members)),
            (KEY_SOURCE, source_name, "'mid'", source_name == "mid"),
            (KEY_CONTROLS_SOURCE, controls_source, "'catalog'", controls_source == "catalog"),
            (KEY_CONTROL_TIERS, control_tiers, "with 'tier3'", "tier3" in control_tiers),
            (KEY_KREIS_BATCH_APPORTIONMENT, apportionment, "'universe'", apportionment == "universe")):
        if not fulfilled:
            raise ValueError(f"{key} is true and needs {other} {needed}, got {value!r}")


def validate_building_type_control(mode, modes, *, controls_source, source_name) -> None:
    """Reject an unknown ``building_type_control``, or "surroundings" in a run that cannot carry it.

    ``modes`` is the accepted set (owned by ``braunschweig.popsim.control_spec.BUILDING_TYPE_CONTROL_MODES``;
    passed in because this module is a leaf).

    Raises:
        ValueError: the value is not one of ``modes``, or it is "surroundings" while the controls come from
            the hand-edited CSV or the seed source is not "mid" (only the MiD seed has ``haustyp``). The
            message names both keys.
    """
    if mode not in tuple(modes):
        raise ValueError(f"{KEY_BUILDING_TYPE_CONTROL} must be one of {tuple(modes)}, got {mode!r}")
    if mode == BUILDING_TYPE_CONTROL_DEFAULT:
        return
    if controls_source != "catalog":
        raise ValueError(f"{KEY_BUILDING_TYPE_CONTROL} is {mode!r} but {KEY_CONTROLS_SOURCE} is "
                         f"{controls_source!r}: only the controls of the 'catalog' can count the surroundings.")
    if source_name != "mid":
        raise ValueError(f"{KEY_BUILDING_TYPE_CONTROL} is {mode!r} but {KEY_SOURCE} is {source_name!r}: the "
                         "controls read the seed column haustyp, which only the 'mid' seed carries.")


def validate_tenure_for_own_building(mode, *, complete_members, resolve_tenure_building_type) -> None:
    """Reject ``building_type_control`` "surroundings" in a run whose donors keep an unknown tenure.

    The own building of a household is drawn from its tenure after PopulationSim (``own_building_type``), which
    refuses an unknown one. ``configure()`` calls this, so the run stops before the batches and not after them.

    Raises:
        ValueError: ``complete_members`` or ``resolve_tenure_building_type`` is off (the tenure is resolved on
            the completed donor households). The message names both keys.
    """
    if mode == BUILDING_TYPE_CONTROL_DEFAULT:
        return
    for key, value in ((KEY_COMPLETE_MEMBERS, complete_members),
                       (KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE, resolve_tenure_building_type)):
        if not value:
            raise ValueError(f"{KEY_BUILDING_TYPE_CONTROL} is {mode!r} but {key} is {value!r}: the own building of a "
                             "household is drawn from its tenure, so every donor needs a resolved tenure. Set it true.")
