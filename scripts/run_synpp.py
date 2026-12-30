"""Run the synpp pipeline with timestamped logging.

Equivalent to ``python -m synpp <config.yml>`` but installs a logging format that
prefixes every synpp log line with an ISO timestamp (asctime), and installs the
synpp fork (``braunschweig/synpp_fork/__init__.py``: deterministic stage-hash propagation
per ADR-0105, the semantic module hash and the vendored content-addressed ``run()``)
before synpp builds the stage graph. This lets ``braunschweig.analysis.runtime``
compute per-stage wall-clock durations from the run log, so the slowest stages
(secondary locations / location choice, gravity, ...) are visible and settings
can be tuned with evidence.

Used by ``scripts/run_pipeline.sh`` in place of ``python -m synpp``. MATSim's Java
stdout keeps its own timestamps; braunschweig ``print()`` diagnostics are
unchanged. ``force=True`` ensures this format wins even if synpp configures
logging itself.

Before synpp starts, the launcher primes the shared cache and then logs a read-only
stale-stage assessment (``explain_before_run``) that can abort the launch on an unexpected
stale stage.
"""
from __future__ import annotations

import logging
import os
import sys
from contextlib import nullcontext

# Running this file as a script puts scripts/ on sys.path[0] (NOT the repo root),
# so synpp could not import the stage packages (synthesis, matsim, braunschweig)
# and failed with "<stage> is not a supported object". Prepend the repo root (the
# parent of scripts/) so stage modules resolve exactly as with `python -m synpp`.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import synpp
import yaml

from braunschweig import cache_share
from braunschweig.monitoring import recorder

# Conservative default set of stages eligible for shared-cache priming: the freight
# chain is sampling-independent, expensive (~3 h Java routing), and has a
# machine-independent hash. Widen via the config key `cache_share_stages` once other
# stages' hash stability is confirmed (see docs/superpowers/specs/2026-06-22-...).
DEFAULT_CACHE_SHARE_STAGES = [
    "braunschweig.data.freight.german_wide",
    "braunschweig.freight.extraction",
]


def prime_from_config(config_path):
    """Prime the run's working_directory from the shared cache store before synpp runs.

    Reads ``cache_share_*`` keys from the YAML config and copies matching stage
    artifacts from the store into the working_directory, so synpp finds them as cache
    hits. Returns the prime report dict, or ``None`` when ``cache_share_enabled`` is
    false (then this is a pure no-op -> byte-identical to a plain synpp run). A
    primed entry whose hash does not match the target config is simply ignored by
    synpp (recomputed) -- never a corruption.
    """
    with open(config_path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    cfg = doc.get("config", {}) or {}
    if not cfg.get("cache_share_enabled", True):
        logging.getLogger("braunschweig").info("[cache_share] disabled (no-op).")
        return None
    working_directory = doc.get("working_directory")
    store = cfg.get("cache_share_store", "eqasim-data/cache_shared")
    stages = cfg.get("cache_share_stages", DEFAULT_CACHE_SHARE_STAGES)
    recompute = cfg.get("cache_share_recompute", []) or []
    if not working_directory or not os.path.isdir(store):
        logging.getLogger("braunschweig").info(
            "[cache_share] store '%s' absent or no working_directory -> nothing to prime.",
            store)
        return {"primed": [], "skipped_present": [], "forced": [], "missing_in_store": list(stages)}
    os.makedirs(working_directory, exist_ok=True)
    return cache_share.prime(working_directory, stages, store, recompute,
                             share_metadata=cfg.get("cache_share_metadata", True))


def explain_before_run(config_path):
    """Log which stages this launch will recompute and why; abort on an unexpected one.

    Read-only assessment (braunschweig.synpp_fork.staleness) of the working_directory
    after priming. ``synpp_explain_before_run: false`` disables it (logged).
    ``synpp_expected_stale_stages`` lists the stage NAMES allowed to be stale for their own
    reasons; when the list is non-empty and another stage is stale, the launch stops with
    the report, before any stage executes. Run targets never count as unexpected.
    An EMPTY list means "no gate" (the report is only logged); this differs from
    ``scripts/explain_stale_stages.py --expect ""``, which means "nothing is allowed".
    With a non-empty list the number of further stages that will recompute because an ancestor
    is stale is logged as a note (they are not gated). It counts the stages that recompute for
    certain; a stage that early cutoff may still spare (STALE-IF) is left out. ``dryrun: true`` in
    the config skips the assessment (synpp returns before devalidating anything).
    Raises RuntimeError when the config has no ``working_directory``.
    Returns 0 to continue, 2 to abort.
    """
    log = logging.getLogger("braunschweig")
    with open(config_path, encoding="utf-8") as handle:
        doc = yaml.safe_load(handle) or {}
    cfg = doc.get("config", {}) or {}
    if not cfg.get("synpp_explain_before_run", True):
        log.info("[explain] pre-run assessment disabled (synpp_explain_before_run false).")
        return 0
    if doc.get("dryrun"):
        # synpp returns from a dry run before it devalidates anything, so nothing is recomputed.
        log.info("[explain] dryrun: pre-run assessment skipped")
        return 0
    from braunschweig.synpp_fork import metadata, registry, staleness
    working_directory = doc.get("working_directory")
    if not working_directory:
        raise RuntimeError(
            f"{config_path}: the pre-run assessment needs a working_directory to read the "
            "synpp metadata from; set it in the config (or the overlay) or disable the "
            "assessment with synpp_explain_before_run: false.")
    stages = registry.build_registry_from_settings(doc)
    assessments = staleness.assess(stages, working_directory, metadata.read_meta(working_directory))
    for line in staleness.format_report(assessments).splitlines():
        # An unmigrated cache recomputes every stage (the costly case): the report marks that one line
        # as an ERROR line so it cannot be missed. An entry the migration kept legacy is already listed
        # STALE; its report line is information that names when a second migration helps (see
        # staleness.format_report), like every other line. Neither aborts; the abort gate stays
        # synpp_expected_stale_stages.
        if line.startswith(staleness.ERROR_LINE_PREFIX):
            log.error("[explain] %s", line)
        else:
            log.info("[explain] %s", line)
    expected = set(cfg.get("synpp_expected_stale_stages", []) or [])
    unexpected = staleness.unexpected(assessments, expected)
    if expected and unexpected:
        log.error("[explain] aborting: stale stages not in synpp_expected_stale_stages: %s",
                  ", ".join(unexpected))
        return 2
    if expected:
        # The gate checks own reasons only; descendants of an expected stale stage recompute
        # without being gated, so say how many (informational, never an abort). A STALE-IF stage
        # (its ancestor's output decides, early cutoff) is counted only when early cutoff does not
        # apply: the fork's run() is inactive, or the registry holds an uncached ephemeral stage
        # (eager rule; assess then marks such stages certain_recompute as well).
        downstream = sum(1 for a in assessments.values()
                         if not a.stale and not a.ephemeral_uncached
                         and (a.certain_recompute
                              or (a.stale_if and (a.eager_rule or not staleness.EARLY_CUTOFF_ACTIVE))))
        if downstream:
            log.info("[explain] note: %d further stage(s) will recompute because an ancestor is stale",
                     downstream)
    return 0


def export_to_store_from_config(config_path):
    """Export the run's shareable stage caches into the shared store AFTER the run.

    Symmetric to :func:`prime_from_config`. Reads the same ``cache_share_*`` keys and
    copies the configured ``cache_share_stages`` from the working_directory into the
    store, so a completed run seeds the store for the next one. Gated by BOTH
    ``cache_share_enabled`` (master switch) and ``cache_share_export`` (default True):
    either being false makes this a logged no-op, so a throwaway config can prime from
    the store without writing its own stages back into it.

    Uses ``skip_existing=True`` so an entry already in the store is never overwritten;
    a different config/content has a different hash and is stored alongside. Returns the
    export report, or ``None`` when disabled. Called only after a successful run (a
    failed/partial run raises before reaching this, so it never seeds the store).
    """
    log = logging.getLogger("braunschweig")
    with open(config_path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    cfg = doc.get("config", {}) or {}
    if not cfg.get("cache_share_enabled", True):
        log.info("[cache_share] auto-export disabled (cache_share_enabled false).")
        return None
    if not cfg.get("cache_share_export", True):
        log.info("[cache_share] auto-export disabled (cache_share_export false).")
        return None
    working_directory = doc.get("working_directory")
    store = cfg.get("cache_share_store", "eqasim-data/cache_shared")
    stages = cfg.get("cache_share_stages", DEFAULT_CACHE_SHARE_STAGES)
    if not working_directory:
        log.info("[cache_share] auto-export: no working_directory -> nothing to export.")
        return None
    os.makedirs(store, exist_ok=True)
    report = cache_share.export(working_directory, stages, store, skip_existing=True,
                                share_metadata=cfg.get("cache_share_metadata", True))
    log.info(
        "[cache_share] auto-export: exported %d, already-in-store %d, not-in-cache %s",
        len(report["exported"]), len(report["skipped_present"]), report["skipped"] or "[]",
    )
    return report


def track_cache_provenance_from_config(config_path):
    """Keep creation-runtime evidence for entries actually executed by this run."""
    with open(config_path, encoding="utf-8") as stream:
        doc = yaml.safe_load(stream) or {}
    cfg = doc.get("config", {}) or {}
    working_directory = doc.get("working_directory")
    if (not working_directory or not cfg.get("cache_share_enabled", True)
            or not cfg.get("cache_share_metadata", True)):
        return nullcontext()
    return cache_share.track_run(working_directory)


def ensure_run_directories(config_path):
    """Create the run's ``working_directory`` and ``output_path`` before synpp starts.

    Upstream ``documentation/meta_output.py`` opens ``<output_path>/<prefix>meta.json``
    for writing without creating ``output_path``, and a fresh output_path never exists,
    so that stage aborts a run within minutes of launch. It is upstream eqasim and is
    deliberately not modified here (fork-divergence minimisation, see
    :mod:`braunschweig.provenance`), so the directory is created here instead -- the
    same thing ``prime_from_config`` already does for ``working_directory``, but
    unconditionally rather than only when the shared cache is enabled.

    Reads the resolved config, so a composed run sees the merged ``output_path``.
    Returns the list of directories it actually created (empty when both already
    existed), and logs created-versus-present explicitly rather than silently.
    """
    with open(config_path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    cfg = doc.get("config", {}) or {}
    wanted = [("working_directory", doc.get("working_directory")),
              ("output_path", cfg.get("output_path"))]
    created, present, absent = [], [], []
    for name, path in wanted:
        if not path:
            absent.append(name)
            continue
        if os.path.isdir(path):
            present.append(name)
            continue
        os.makedirs(path, exist_ok=True)
        created.append(path)
    logging.getLogger("braunschweig").info(
        "[run_dirs] created %d (%s), already present %d (%s), not configured %d (%s)",
        len(created), ", ".join(created) or "-",
        len(present), ", ".join(present) or "-",
        len(absent), ", ".join(absent) or "-")
    return created


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2):
        print("usage: python scripts/run_synpp.py <config.yml> [<overlay.yml>]",
              file=sys.stderr)
        return 1
    from braunschweig.logging_setup import setup_logging
    from braunschweig.provenance import log_and_write_run_provenance

    log_path = setup_logging(level="INFO")
    logging.getLogger("braunschweig").info("Run log: %s", log_path)

    config_path = argv[0]
    if len(argv) == 2:
        # Composed form: deep-merge the per-scale overlay into the fixed base and run
        # the persisted merged file, so provenance, cache_share priming, synpp, and
        # export all see ONE identical resolved config (and the exact config used is
        # stored with the run -- reproducibility).
        from braunschweig import config_compose
        merged = config_compose.compose(argv[0], argv[1])
        config_path = config_compose.write_merged(merged, merged["working_directory"])

    # Resource gate: resolve every resource key against the machine this run
    # landed on, log the outcome and refuse a configuration that cannot fit.
    # Reads the RESOLVED config (after the composed-form reassignment above),
    # never the unmerged base, and runs BEFORE any file is written (provenance,
    # working_directory, output_path) so a mismatch costs seconds, not hours.
    from braunschweig import resources
    with open(config_path, encoding="utf-8") as handle:
        _resolved_config = (yaml.safe_load(handle) or {}).get("config", {}) or {}
    regional = {}
    if "braunschweig.population.popsim.regional_release" in _resolved_config:
        from braunschweig.data.census import estimation

        release = estimation.read_release()
        estimation.check_production(_resolved_config, release)
        regional = {"regional_input": {"release": _resolved_config[estimation.RELEASE],
                                       "manifest_sha256": release["source_manifest_sha256"]}}
        logging.getLogger("braunschweig").info("Verified %s, source manifest %s",
                                              _resolved_config[estimation.RELEASE], release["source_manifest_sha256"])
    resource_report = resources.build_report(_resolved_config)
    resources.enforce_report(resource_report)

    # Crash-proof provenance BEFORE synpp starts (issue #125): git commits of
    # this repo + eqasim_source_path, config path, sampling_rate / hts / seed /
    # population.method -- logged and persisted into the working_directory so
    # even a killed run is traceable (meta_output.py only writes on success).
    # The resource report built above is embedded under "resources" so the
    # machine and effective resource values that produced this run are
    # reconstructible afterwards.
    log_and_write_run_provenance(config_path, resource_report=resource_report, **regional)
    # Create working_directory and output_path before any stage runs: upstream
    # meta_output.py writes into output_path without creating it, which aborted three
    # consecutive 100 % proof runs minutes after launch.
    ensure_run_directories(config_path)
    prime_from_config(config_path)
    # Read-only stale-stage assessment after priming; can gate the launch (see
    # explain_before_run and the synpp_* keys in configs/base_bs.yml).
    if explain_before_run(config_path) != 0:
        return 2
    # Record this run's own resource time series next to its outputs (issue #350).
    # The recorder samples the tree of THIS process, so every forked PopulationSim
    # worker and chainsolver shard is included, and it writes its summary from a
    # finally -- a run that dies keeps its measurement, which is the run whose
    # resource record is wanted. Default ON; `monitoring_enabled: false` makes it a
    # no-op. Kept around the cache export as well, so the disk footprint the export
    # causes is part of the record.
    with recorder.record_from_config(config_path, log_path=log_path,
                                     root_pid=os.getpid()):
        # synpp 1.6.2 (pinned) requires run_from_yaml(path, working_directory, run,
        # overrides) -- four positional arguments, not one (issue #220). Passing
        # None/[]/{} makes Synpp.build_from_yml read working_directory and run from the
        # YAML, reproducing the old single-argument behaviour without overriding any
        # config.
        # Deterministic stage hashes and content-addressed validity: synpp 1.6.2 propagates
        # implicit config keys in a set-iteration order that depends on PYTHONHASHSEED, so
        # identical code + config produced different cache hashes per process (ADR-0105). Must be
        # installed BEFORE synpp starts building the stage graph; see
        # braunschweig/synpp_deterministic.py and braunschweig/synpp_fork/__init__.py (semantic
        # module hash, content-addressed validity).
        from braunschweig import synpp_fork
        synpp_fork.install()
        with track_cache_provenance_from_config(config_path):
            synpp.run_from_yaml(config_path, None, [], {})
        # Export the shareable stage caches into the shared store ONLY after a
        # successful run (run_from_yaml raises on failure, so a failed/partial run
        # never seeds the store). Gated by cache_share_enabled + cache_share_export
        # inside the helper.
        export_to_store_from_config(config_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
