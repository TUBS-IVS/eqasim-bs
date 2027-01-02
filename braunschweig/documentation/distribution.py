"""Facts behind the ``distribution`` block of a dataset record (how a person gets an input).

The block itself is validated in :mod:`braunschweig.documentation.schema`; its fields and readers
are described in ``docs/codebase/notes/download-guide.md``. This module answers three questions:
which pipeline needs a dataset, where a recorded path lies on this machine, and whether the file
there is the version the reference run read. Standard library only (the documentation package
imports nothing else besides PyYAML).
"""
from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Mapping, Optional

from braunschweig.documentation import dag, registries, schema

_PREFIX = schema.DISTRIBUTION_PATH_PREFIX
_CHUNK_BYTES = 1 << 20


def consumers_of(dataset_id: str, context) -> set:
    """The ``used_by`` of the record and every stage record that lists the dataset in ``inputs``."""
    record = next(entry for entry in context.datasets if entry["dataset"] == dataset_id)
    consumers = set(record.get("used_by") or [])
    consumers.update(stage["stage"] for stage in context.stages
                     if dataset_id in (stage.get("inputs") or []))
    return consumers


def _counts_for(dataset_id: str, consumer: str, pipeline: str, stages: Mapping[str, dict], nodes: set) -> bool:
    stage = stages.get(consumer) or {}
    # The same implementation can read an input in one pipeline only (``input_pipelines`` of the stage record).
    if pipeline not in (stage.get("input_pipelines") or {}).get(dataset_id, schema.PIPELINES):
        return False
    implementations = stage.get("resolves_to") or {}
    # The record of such a stage names the inputs of the production implementation only, so it
    # counts for another pipeline just when that pipeline resolves to the same implementation.
    if implementations and implementations.get(pipeline) != implementations.get("popsim_mid"):
        return False
    # A run config can target the implementation itself, so its graph holds the module and not the alias.
    return consumer in nodes or implementations.get(pipeline) in nodes or any(
        alias in nodes and (record.get("resolves_to") or {}).get(pipeline) == consumer
        for alias, record in stages.items())


def load_facts(repo_root) -> SimpleNamespace:
    """``datasets``, ``stages`` and ``pipeline_nodes`` for the functions of this module, from ``docs/registry/`` only.

    ``checks.CheckContext`` has them too, but it also parses the decision records and the run manifests; a mistake
    there must not change what the input check of a run asks for.
    """
    return SimpleNamespace(datasets=registries.load_data(repo_root), stages=registries.load_stages(repo_root),
                           pipeline_nodes=dag.nodes_by_pipeline(dag.load_all_snapshots(repo_root)))


def needed_in_graph(dataset_id: str, pipeline: str, nodes: set, context, *, build_sources: bool = True) -> bool:
    """Whether a stage in ``nodes`` (the graph of a run config of ``pipeline``) reads the dataset.

    With ``build_sources`` a dataset from which such an input has to be generated first
    (``distribution.built_from``) counts too: a person who starts without data needs it, a run does not.
    """
    stages = {stage["stage"]: stage for stage in context.stages}
    wanted, pending = {dataset_id}, [dataset_id]
    while pending:
        current = pending.pop()
        if any(_counts_for(current, consumer, pipeline, stages, nodes)
               for consumer in consumers_of(current, context)):
            return True
        for record in context.datasets if build_sources else ():
            sources = (record.get("distribution") or {}).get("built_from") or []
            if current in sources and record["dataset"] not in wanted:
                wanted.add(record["dataset"])
                pending.append(record["dataset"])
    return False


def pipelines_needing(dataset_id: str, context, *, build_sources: bool = True) -> tuple:
    """The pipelines that read the dataset, in the order of ``schema.PIPELINES`` (see ``needed_in_graph``)."""
    return tuple(pipeline for pipeline in schema.PIPELINES
                 if needed_in_graph(dataset_id, pipeline, context.pipeline_nodes[pipeline], context,
                                    build_sources=build_sources))


def inputs_by_route(pipeline: str, context) -> dict:
    """Number of data sets that a pipeline reads, by the way to obtain them (``distribution.route``)."""
    counts = {}
    for record in context.datasets:
        route = (record.get("distribution") or {}).get("route")
        if route and pipeline in pipelines_needing(record["dataset"], context):
            counts[route] = counts.get(route, 0) + 1
    return counts


def local_path(recorded: str, data_path: Path) -> Path:
    """``recorded`` with ``eqasim-data/data/`` replaced by ``data_path``; a path that leaves it is refused."""
    if not recorded.startswith(_PREFIX):
        raise ValueError(f"'{recorded}' does not start with '{_PREFIX}'")
    rest = PurePosixPath(recorded[len(_PREFIX):])
    if ".." in rest.parts or rest.is_absolute():
        raise ValueError(f"'{recorded}' leaves the data folder")
    return Path(data_path).joinpath(*rest.parts)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version_status(path: Path, expected: Mapping) -> str:
    """``missing``, ``same`` or ``other_version`` for one entry of ``version_used.files``.

    The size is compared first; the SHA-256 is read in chunks only when the size matches.
    """
    path = Path(path)
    if not path.is_file():
        return "missing"
    if path.stat().st_size != expected["bytes"]:
        return "other_version"
    return "same" if _sha256(path).lower() == str(expected["sha256"]).lower() else "other_version"


def print_usage(context, pipeline: Optional[str] = None) -> int:
    """One line per dataset that some pipeline reads: id, route and the pipelines (``usage`` command)."""
    if pipeline is not None and pipeline not in schema.PIPELINES:
        print(f"unknown pipeline '{pipeline}'; choose one of {list(schema.PIPELINES)}")
        return 2
    shown = 0
    for record in sorted(context.datasets, key=lambda entry: entry["dataset"]):
        needing = pipelines_needing(record["dataset"], context)
        if not needing or (pipeline is not None and pipeline not in needing):
            continue  # a record no pipeline reads is no input a person has to get
        route = (record.get("distribution") or {}).get("route", "-")
        print(f"{record['dataset']}\t{route}\t{','.join(needing) or '-'}")
        shown += 1
    print(f"{shown} datasets")
    return 0
