"""PopulationSim batch engine: split a region into runnable batches.

PopulationSim does not scale to a whole region in one run, so the 100 m target
cells are split into batches of whole 1 km parent cells. A 1 km cell is the
ATOMIC unit -- it (with its <=100 nested 100 m cells) is never split across
batches -- so household ids stay globally unique as ``(ZENSUS100m, H_ID)`` without
any cross-batch renumbering (see ``braunschweig.popsim.merge``).

This module provides:
- ``partition_by_1km`` -- deterministic greedy bin-packing of 1 km cells into
  partitions of at most ``max_cells`` 100 m cells (atomic 1 km cells);
- a content-hash ``SplitManifest`` so a split folder can be recognised as
  up-to-date (or stale) without re-running -- deterministic, no time/randomness;
- ``input_fingerprint`` + ``reconcile_batch_outputs`` -- the per-batch decision
  whether a folder's existing output still belongs to the inputs just written
  into it (else the output is discarded before the runner looks at the folder);
- a runner abstraction (``run_batches`` + injectable ``run_one``) so the real
  PopulationSim subprocess stays out of the tested path.

Clean port of the popsimprep ``batch_run_popsim.py`` script.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from braunschweig import parallelism
from braunschweig.progress import progress_parallel
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence, Union

logger = logging.getLogger(__name__)

# The directory of a batch folder that PopulationSim writes into: it holds
# COMPLETION_MARKER, PIPELINE_STORE and the run log, and reconcile_batch_outputs
# discards it as a whole. braunschweig.popsim.folders.write_popsim_folder creates the
# same directory under its own literal (that module does not import this one); if the
# two ever disagree, every run_popsim_mid test in tests/test_popsim_work_dir_guard.py
# fails, because its PopulationSim stand-in writes COMPLETION_MARKER into the
# directory write_popsim_folder prepared without creating one.
_OUTPUT_DIR = "output"

# The output file PopulationSim writes; its presence marks a finished batch.
COMPLETION_MARKER = f"{_OUTPUT_DIR}/final_expanded_household_ids.csv"

# The PopulationSim fork appends to both records. A retry must start with neither
# file to avoid duplicate keys from an earlier attempt.
INTEGERIZER_PATH_RECORD = f"{_OUTPUT_DIR}/integerizer_paths.csv"
HOUSEHOLD_MARGINS_RECORD = f"{_OUTPUT_DIR}/household_margins.csv"

# PopulationSim's per-batch checkpoint store. Once the completion marker exists it is
# dead weight: the merge stage reads only the marker CSV, no repo code reads the h5,
# and PopulationSim itself reopens it only to RESUME an *aborted* batch. At full donor
# pool it grows to ~15 GB per batch (a dense per-signature x per-100m-cell weight
# table, ~99.9% zeros), enough to fill the run server's disk mid-campaign (issue #153),
# so the runner deletes it after verified completion when cleanup is enabled.
PIPELINE_STORE = f"{_OUTPUT_DIR}/pipeline.h5"

# Valid batch run statuses.
_VALID_STATUSES = frozenset({"succeeded", "failed", "skipped"})


def count_100m_cells(cell_groups: Mapping[str, Sequence[str]]) -> int:
    """Total number of 100 m cells across all 1 km parents."""
    return sum(len(children) for children in cell_groups.values())


def partition_by_1km(
    cell_groups: Mapping[str, Sequence[str]],
    max_cells: int,
) -> list[list[str]]:
    """Greedy-pack whole 1 km cells into partitions of <= ``max_cells`` 100 m cells.

    Parents are processed in SORTED id order. A new partition is started whenever
    adding the next parent's 100 m children would push the current partition's
    100 m-cell count above ``max_cells``. A single 1 km parent is always kept
    whole (atomic): if one parent alone exceeds ``max_cells`` it occupies its own
    partition and is never split.

    Parameters
    ----------
    cell_groups:
        Mapping ``{1km_id: [100m_ids]}``.
    max_cells:
        Soft upper bound on the number of 100 m cells per partition (a single
        oversize parent may exceed it).

    Returns
    -------
    list[list[str]]
        Partitions, each the sorted list of 1 km ids it contains.

    Raises
    ------
    ValueError
        If ``max_cells`` is not positive.
    """
    if max_cells <= 0:
        raise ValueError(f"max_cells must be positive, got {max_cells}.")

    partitions: list[list[str]] = []
    current: list[str] = []
    current_count = 0

    for parent in sorted(cell_groups):
        size = len(cell_groups[parent])
        if current and current_count + size > max_cells:
            partitions.append(current)
            current = []
            current_count = 0
        current.append(parent)
        current_count += size

    if current:
        partitions.append(current)
    return partitions


def sha1_of_cells(cell_ids: Sequence[str]) -> str:
    """Order-independent, deterministic SHA-1 hex digest of a set of cell ids.

    The ids are sorted, then each is fed to the hash followed by a newline byte
    (including a trailing newline after the last id). This is byte-for-byte the
    same digest as popsimprep ``batch_run_popsim.py``'s ``sha1_of_list`` on the
    same sorted ids, so manifests are comparable across both implementations. The
    digest depends only on the SET of ids, not their input order; no time or
    randomness is used, so it is stable across runs.
    """
    hasher = hashlib.sha1()
    for cell_id in sorted(cell_ids):
        hasher.update(cell_id.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()


@dataclass(frozen=True)
class SplitManifest:
    """Identity record of one batch split, used to detect staleness.

    Two manifests describe the same batch content iff their ``schema_version``,
    ``max_cells``, ``km_cells``, ``num_1km``, ``num_100m`` and ``cells_100m_sha1``
    match (``source_folder`` and ``split_index`` are bookkeeping, not identity).
    """

    source_folder: str
    max_cells: int
    split_index: int
    km_cells: tuple[str, ...]
    num_1km: int
    num_100m: int
    cells_100m_sha1: str
    schema_version: int = 1


def build_manifest(
    source_folder: str,
    max_cells: int,
    split_index: int,
    km_cells: Sequence[str],
    cell_groups: Mapping[str, Sequence[str]],
) -> SplitManifest:
    """Build a :class:`SplitManifest` for the given 1 km cells.

    ``km_cells`` are stored sorted; the 100 m counts and content hash are computed
    from ``cell_groups``.

    Raises
    ------
    ValueError
        If any id in ``km_cells`` is absent from ``cell_groups`` (fail-fast: a
        manifest must describe real cells).
    """
    sorted_km = tuple(sorted(km_cells))
    missing = [k for k in sorted_km if k not in cell_groups]
    if missing:
        raise ValueError(f"km_cells not present in cell_groups: {missing}")

    all_100m = [child for k in sorted_km for child in cell_groups[k]]
    return SplitManifest(
        source_folder=source_folder,
        max_cells=max_cells,
        split_index=split_index,
        km_cells=sorted_km,
        num_1km=len(sorted_km),
        num_100m=len(all_100m),
        cells_100m_sha1=sha1_of_cells(all_100m),
        schema_version=1,
    )


def manifests_equivalent(a: SplitManifest, b: SplitManifest) -> bool:
    """Return ``True`` iff two manifests describe the same split.

    Matches popsimprep ``batch_run_popsim.py``'s ``manifests_equivalent``: it
    compares ``schema_version``, ``source_folder``, ``max_cells``,
    ``split_index``, ``km_cells`` and the 100 m counts + content hash. Including
    ``source_folder`` and ``split_index`` is deliberate -- the reuse-or-rebuild
    decision is made for one specific split folder, so a differing source or
    index means a different split and must trigger a rebuild rather than a reuse.
    The ``created_at`` timestamp present in the original manifest is intentionally
    NOT compared (and not stored here) so it never affects equivalence.
    """
    keys = ("schema_version", "source_folder", "max_cells", "split_index",
            "km_cells", "num_1km", "num_100m", "cells_100m_sha1")
    return all(getattr(a, k) == getattr(b, k) for k in keys)


def write_manifest(manifest: SplitManifest, path: Union[str, Path]) -> None:
    """Write a manifest as JSON. Callers should write this LAST in a split so a
    partial split never carries a valid manifest."""
    Path(path).write_text(json.dumps(asdict(manifest), indent=2), encoding="utf-8")


def read_manifest(path: Union[str, Path]) -> SplitManifest:
    """Read a manifest written by :func:`write_manifest` (km_cells -> tuple)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data["km_cells"] = tuple(data["km_cells"])
    return SplitManifest(**data)


def is_completed(folder: Union[str, Path]) -> bool:
    """Return ``True`` iff ``folder`` already holds the PopulationSim output."""
    return (Path(folder) / COMPLETION_MARKER).is_file()


# File in a batch folder (beside output/, never inside it, so discarding the output
# keeps it) holding the fingerprint of the inputs the folder's output belongs to.
# Written by reconcile_batch_outputs before the runner starts the batch.
INPUT_FINGERPRINT_FILE = ".input_fingerprint"

# Input files left out of input_fingerprint. logging.yaml configures only
# PopulationSim's own logging and cannot change a result, so editing it must not
# discard a completed batch.
_FINGERPRINT_EXCLUDED_FILES = frozenset({"logging.yaml"})

# Chunk size for hashing input files: the seed tables can be large, so they are
# streamed instead of read whole.
_FINGERPRINT_CHUNK_BYTES = 1 << 20

# Return values of reconcile_batch_outputs (one per row of its decision table).
INPUTS_UNCHANGED = "unchanged"
INPUTS_CHANGED = "changed"
INPUTS_UNRECORDED = "unrecorded"
INPUTS_NEW = "new"


def input_fingerprint(input_paths: Mapping[str, Union[str, Path]]) -> str:
    """Fingerprint (sha256 hex) of the input files a batch folder holds.

    ``input_paths`` is the mapping file name -> path that
    ``braunschweig.popsim.folders.write_popsim_folder`` returns. The fingerprint is
    taken over the name and the sha256 content digest of every file, in sorted name
    order, except the files in ``_FINGERPRINT_EXCLUDED_FILES``. It depends only on
    file names and bytes (no timestamps), so inputs rewritten byte for byte give
    the same fingerprint on every run.
    """
    hasher = hashlib.sha256()
    for name in sorted(input_paths):
        if name in _FINGERPRINT_EXCLUDED_FILES:
            continue
        content = hashlib.sha256()
        with open(input_paths[name], "rb") as handle:
            for chunk in iter(lambda: handle.read(_FINGERPRINT_CHUNK_BYTES), b""):
                content.update(chunk)
        # NUL after the name and newline after the fixed-length digest keep the
        # (name, digest) sequence unambiguous.
        hasher.update(name.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(content.hexdigest().encode("ascii"))
        hasher.update(b"\n")
    return hasher.hexdigest()


def reconcile_batch_outputs(
    folder: Union[str, Path], input_paths: Mapping[str, Union[str, Path]]
) -> str:
    """Keep a batch folder's output only if it was built from the inputs it now holds.

    Call this after the folder's inputs were (re)written and before the batch
    runner looks at the folder: the runner skips a folder whose completion marker
    exists and lets PopulationSim resume from ``PIPELINE_STORE``, so output built
    from other inputs must be gone by then. The fingerprint of ``input_paths``
    (:func:`input_fingerprint`) is compared with the record in
    ``INPUT_FINGERPRINT_FILE``:

    ==================  ======================  =====================  ============================
    Record              ``output/`` has a file  Returned               Action
    ==================  ======================  =====================  ============================
    equals fingerprint  any                     ``INPUTS_UNCHANGED``   none
    differs             any                     ``INPUTS_CHANGED``     discard output, write record
    absent              yes                     ``INPUTS_UNRECORDED``  discard output, write record
    absent              no                      ``INPUTS_NEW``         write record
    ==================  ======================  =====================  ============================

    An absent record with existing output is never trusted: a folder written before
    the record existed, or one whose record was lost, cannot prove which inputs its
    output was built from.

    Mutates: "discard output" removes the whole output directory (completion
    marker, checkpoint store, log) and recreates it empty. When that directory
    holds at least one file, a WARNING names the batch folder and the reason
    (inputs changed since the output was built / output without a recorded input
    fingerprint) before it is removed, so a removal that fails midway is still on
    record. Nothing is logged here when no file is deleted (``INPUTS_UNCHANGED``,
    ``INPUTS_NEW``, or ``INPUTS_CHANGED`` with an empty or absent output
    directory, e.g. after a run that stopped before the batch wrote anything).
    The record is written atomically (temporary file in the folder, then
    ``os.replace``) and only after the discard, so a process killed in between
    leaves a record that still differs from the inputs, or no record and no output.
    """
    folder_path = Path(folder)
    record_path = folder_path / INPUT_FINGERPRINT_FILE
    output_dir = folder_path / _OUTPUT_DIR
    fingerprint = input_fingerprint(input_paths)
    recorded = (
        record_path.read_text(encoding="utf-8").strip() if record_path.is_file() else None
    )
    if recorded == fingerprint:
        return INPUTS_UNCHANGED
    has_output = output_dir.is_dir() and any(path.is_file() for path in output_dir.rglob("*"))
    if recorded is not None:
        state = INPUTS_CHANGED
    elif has_output:
        state = INPUTS_UNRECORDED
    else:
        state = INPUTS_NEW
    if state != INPUTS_NEW:
        if has_output:
            reason = (
                "its inputs changed since the output was built"
                if state == INPUTS_CHANGED
                else "the output exists without a recorded input fingerprint"
            )
            logger.warning(
                "[popsim.batch] discarding the PopulationSim output of %s: %s; "
                "the batch runs again.", folder_path, reason,
            )
        if output_dir.exists():
            shutil.rmtree(output_dir)
        output_dir.mkdir(parents=True)
    temporary_path = record_path.with_name(record_path.name + ".tmp")
    temporary_path.write_text(fingerprint, encoding="utf-8")
    os.replace(temporary_path, record_path)
    return state


@dataclass(frozen=True)
class BatchResult:
    """Outcome of running one batch folder.

    ``status`` must be one of ``succeeded`` / ``failed`` / ``skipped``; an invalid
    status is a programming error and raises at construction (fail-fast).
    """

    folder: str
    status: str
    message: str
    duration_s: float | None

    def __post_init__(self) -> None:
        if self.status not in _VALID_STATUSES:
            raise ValueError(
                f"Invalid BatchResult status {self.status!r}; expected one of "
                f"{sorted(_VALID_STATUSES)}."
            )


@dataclass(frozen=True)
class RunSummary:
    """Aggregate outcome of running a set of batches."""

    n_total: int
    n_succeeded: int
    n_failed: int
    n_skipped: int
    results: list[BatchResult] = field(default_factory=list)


def _error_detail(result, *, max_chars: int = 800) -> str:
    """Summarise a failed subprocess result's stderr/stdout for the BatchResult.

    PopulationSim writes its real error to stderr (and progress to stdout); the
    subprocess result captures both. Surfacing the tail makes a batch failure
    diagnosable instead of an opaque "exit code N" (no-silent-fallback policy).
    """
    stderr = (getattr(result, "stderr", "") or "").strip()
    stdout = (getattr(result, "stdout", "") or "").strip()
    detail = stderr if stderr else stdout
    if not detail:
        return "(no stderr/stdout captured)"
    lines = detail.splitlines()[-12:]
    joined = " | ".join(line.strip() for line in lines if line.strip())
    return joined[-max_chars:]


def order_largest_first(folders: Sequence[str]) -> list:
    """Return ``folders`` with the largest batch first, for the start order of the runner.

    Size = total bytes of the batch's ``data/control_totals_*.csv`` (it grows with the cells
    and zones of the batch, which drive the run time). Starting the long batches first lets the
    short ones fill the workers at the end instead of one long batch running alone (longest
    processing time first). The order cannot change a result: every batch is its own
    PopulationSim process with a seed derived from the batch, not from its position. Ties and
    folders without control files keep their given order (a stable sort; size 0 sorts last).
    """
    def size(folder: str) -> int:
        return sum(p.stat().st_size for p in Path(folder).glob("data/control_totals_*.csv"))

    sizes = {str(f): size(str(f)) for f in folders}
    ordered = sorted(folders, key=lambda f: -sizes[str(f)])
    logger.info("[popsim.batch] start order largest first: %s",
                ", ".join(f"{Path(f).name} ({sizes[str(f)]} B)" for f in ordered[:5])
                + (" ..." if len(ordered) > 5 else ""))
    return ordered


def run_batches(
    folders: Sequence[str],
    run_one: Callable[[str], BatchResult],
    *,
    num_workers: int = 3,
) -> RunSummary:
    """Run each batch folder through ``run_one`` concurrently; summarise outcomes.

    ``run_one`` is injected so the real PopulationSim subprocess is decoupled from
    callers and tests. Each PopulationSim run is its own process, so a thread pool
    (bounded by ``num_workers``) is the right concurrency primitive. Exceptions
    raised by ``run_one`` (e.g. an invalid status -- a programming error) propagate
    rather than being silently classified as failures.

    Returns
    -------
    RunSummary
        Counts plus the individual :class:`BatchResult` objects.
    """
    results: list[BatchResult] = []
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futures = [executor.submit(run_one, f) for f in folders]
        for result in progress_parallel(futures, "popsim batches", total=len(folders)):
            results.append(result)

    n_succeeded = sum(1 for r in results if r.status == "succeeded")
    n_failed = sum(1 for r in results if r.status == "failed")
    n_skipped = sum(1 for r in results if r.status == "skipped")
    summary = RunSummary(
        n_total=len(folders),
        n_succeeded=n_succeeded,
        n_failed=n_failed,
        n_skipped=n_skipped,
        results=results,
    )
    logger.info(
        "[popsim.batch] ran %d batches: %d succeeded, %d failed, %d skipped",
        summary.n_total, n_succeeded, n_failed, n_skipped,
    )
    # Surface each failure's captured error (no-silent-fallback): a swallowed
    # PopulationSim error would otherwise only show as a downstream "missing
    # batch outputs" / empty-merge crash.
    for result in results:
        if result.status == "failed":
            logger.warning(
                "[popsim.batch] batch failed: %s -- %s",
                result.folder, result.message,
            )
    return summary


# Default PopulationSim invocation, matching popsimprep batch_run_popsim.py:
# ``uv run populationsim -w <folder>`` with cwd = the folder's parent.
DEFAULT_POPSIM_COMMAND = ("uv", "run", "populationsim")
DEFAULT_POPSIM_TIMEOUT_S = 3600

# Thread caps applied to every PopulationSim subprocess. numpy/OpenBLAS (and OpenMP /
# MKL / numexpr) otherwise spawn one thread per CPU core PER PROCESS, so running many
# batches in parallel oversubscribes the machine by orders of magnitude (e.g. 16
# batches x 64 OpenBLAS threads = 1024 threads on 64 cores). On the run server that
# oversubscription crashed numpy with segfaults in libc (12 batches lost in one 25%
# run). Pinning each subprocess to a single BLAS/OpenMP thread removes the
# oversubscription; batch-level parallelism is then governed solely by num_workers.
# Single source of truth in braunschweig.parallelism (shared with the chainsolvers
# worker pool, issue #122); the old private name is kept as an alias.
_SINGLE_THREAD_BLAS_ENV = parallelism.SINGLE_THREAD_BLAS_ENV


def _cleanup_pipeline_store(folder: Path) -> None:
    """Delete a COMPLETED batch's ``pipeline.h5``, logging the freed size.

    Callers must only invoke this after :func:`is_completed` verified the
    completion marker, so a resumable (aborted) batch never loses its checkpoint
    store. A missing store is not an error (e.g. an external watcher or a
    previous run already removed it).
    """
    store = folder / PIPELINE_STORE
    if not store.is_file():
        return
    # Cleanup must never fail a batch that already completed successfully: an
    # OSError here (e.g. a race with an external cleanup watcher deleting the
    # same file, or a transient filesystem error) is logged and swallowed --
    # the worst case is a leftover file, not a lost batch/run.
    try:
        size_bytes = store.stat().st_size
        store.unlink(missing_ok=True)
    except OSError as error:
        logger.warning(
            "[popsim.batch] could not delete completed batch checkpoint store %s "
            "(%s); leaving it in place.", store, error,
        )
        return
    logger.info(
        "[popsim.batch] deleted completed batch checkpoint store %s "
        "(freed %d bytes = %.2f GB); the merge reads only %s.",
        store, size_bytes, size_bytes / 1e9, COMPLETION_MARKER,
    )


def make_populationsim_run_one(
    *,
    command_prefix: Sequence[str] = DEFAULT_POPSIM_COMMAND,
    timeout_s: Optional[int] = DEFAULT_POPSIM_TIMEOUT_S,
    cwd: Optional[Union[str, Path]] = None,
    dry_run: bool = False,
    subprocess_run: Callable = subprocess.run,
    cleanup_pipeline_h5: bool = True,
) -> Callable[[str], BatchResult]:
    """Build a concrete ``run_one`` that runs PopulationSim on a batch folder.

    Faithful to popsimprep ``batch_run_popsim.py``'s ``run_popsim``: a completed
    folder (output already present) is skipped without spawning a process; the
    command is ``[*command_prefix, "-w", <folder>]`` run with ``cwd`` defaulting to
    the folder's parent and a hard ``timeout_s``; a non-zero exit, a missing output
    file, a timeout, or any other exception classify the batch as ``failed``
    (never raised, so one bad batch does not abort the run -- the run summary keeps
    the failure visible).

    ``subprocess_run`` is injectable so the runner is unit-testable without
    PopulationSim installed. The returned callable is suitable as ``run_one`` for
    :func:`run_batches`.

    ``timeout_s <= 0`` (or ``None``) disables the per-batch timeout entirely: the
    PopulationSim subprocess runs to completion no matter how long it takes (use this
    for heavy control sets where convergence matters more than wall-clock).

    ``cleanup_pipeline_h5`` (default ``True``, issue #153): after a batch is VERIFIED
    complete (marker present) delete its ``output/pipeline.h5`` checkpoint store --
    ~15 GB of dead weight per batch at full donor pool. Applied to fresh successes AND
    to skipped already-completed batches (leftovers from runs without cleanup). A
    failed or incomplete batch always keeps the store so PopulationSim can resume it.

    Before launching an incomplete batch, remove stale solver paths and household
    margins and log a warning for each removed file.
    """
    effective_timeout = timeout_s if (timeout_s is None or timeout_s > 0) else None

    def run_one(folder: str) -> BatchResult:
        folder_path = Path(folder)
        start = time.monotonic()

        if is_completed(folder_path):
            if cleanup_pipeline_h5:
                _cleanup_pipeline_store(folder_path)
            return BatchResult(str(folder), "skipped", "already completed",
                               time.monotonic() - start)
        if dry_run:
            return BatchResult(str(folder), "succeeded", "dry run",
                               time.monotonic() - start)

        for record in (HOUSEHOLD_MARGINS_RECORD, INTEGERIZER_PATH_RECORD):
            stale_record = folder_path / record
            try:
                if not stale_record.is_file():
                    continue
                stale_record.unlink()
            except OSError as error:
                return BatchResult(str(folder), "failed", f"Cannot remove {record}: {error}",
                                   time.monotonic() - start)
            logger.warning(
                "[popsim.batch] %s was not completed but holds %s from an earlier attempt "
                "(partial record); deleted it before the re-run.",
                folder_path.name, record)

        command = [*command_prefix, "-w", str(folder)]
        run_cwd = str(cwd) if cwd is not None else str(folder_path.parent)
        # Pin BLAS/OpenMP to a single thread per subprocess (see _SINGLE_THREAD_BLAS_ENV)
        # on top of the inherited environment, so parallel batches do not oversubscribe
        # the CPU and crash numpy.
        run_env = {**os.environ, **_SINGLE_THREAD_BLAS_ENV}
        try:
            result = subprocess_run(
                command, cwd=run_cwd, capture_output=True, text=True,
                timeout=effective_timeout, env=run_env,
            )
        except subprocess.TimeoutExpired:
            return BatchResult(str(folder), "failed", f"timeout after {timeout_s}s",
                               time.monotonic() - start)
        except Exception as error:  # surface, never abort the whole run
            return BatchResult(str(folder), "failed", str(error),
                               time.monotonic() - start)

        if result.returncode != 0:
            return BatchResult(str(folder), "failed",
                               f"exit code {result.returncode}: "
                               f"{_error_detail(result)}",
                               time.monotonic() - start)
        if not is_completed(folder_path):
            return BatchResult(str(folder), "failed",
                               f"no output file created; {_error_detail(result)}",
                               time.monotonic() - start)
        if cleanup_pipeline_h5:
            _cleanup_pipeline_store(folder_path)
        return BatchResult(str(folder), "succeeded", "completed",
                           time.monotonic() - start)

    return run_one
