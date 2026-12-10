"""Load a stage's pickle from a synpp cache directory for the cache-reading analysis CLIs.

Some analysis entry points (``run_education_validation``, ``run_verbindungen_validation``) re-read a
finished run's stage outputs from the synpp cache instead of declaring stage dependencies, so an
analysis-only call never recomputes the pipeline. synpp names a cached stage after the IMPLEMENTING
module (``<module>__<hash>.p``). When a config aliases a stage (``aliases:`` in the YAML, e.g.
``synthesis.population.spatial.home.locations: braunschweig.synthesis.locations.home_cell`` in
``configs/base_bs.yml``), the cache holds no pickle under the requested name, and a lookup by that
name finds nothing: the education validation was skipped on every PopulationSim run this way
(postmortem prod100_cold_20261205).

:func:`find_cached_stage` therefore resolves a requested name in this order:

1. a pickle under the requested name itself (a run whose config does not alias it);
2. a pickle under the stage the canonical production config ``configs/base_bs.yml`` aliases the name
   to (the alias is read from that file, so the mapping is maintained in one place only).

A cache holding pickles under BOTH names mixes runs of different configs; which of them a caller
wants cannot be decided from the cache, so the lookup fails with both names instead of guessing.
Within one name, the most recently written pickle is taken, as the CLIs did before (a cache that
holds several hashes of one stage is a shared cache; point the CLI at one run's cache).
"""
from __future__ import annotations

import logging
import pickle
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

LOGGER = logging.getLogger("braunschweig.analysis.synpp_cache")

#: The canonical production config whose ``aliases:`` block resolves a requested stage name.
PRODUCTION_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "base_bs.yml"


@lru_cache(maxsize=4)
def production_aliases(config_path: "str | Path" = PRODUCTION_CONFIG_PATH) -> dict[str, str]:
    """The ``aliases:`` block of ``config_path`` (requested stage name -> implementing stage name)."""
    with open(config_path, encoding="utf-8") as handle:
        document = yaml.safe_load(handle) or {}
    return dict(document.get("aliases") or {})


def _pickles(working_directory: Path, stage_name: str) -> list[Path]:
    hits = sorted(working_directory.glob(f"{stage_name}__*.p"))
    # Some synpp versions store a stage under its bare name without a hash suffix.
    if not hits and (working_directory / f"{stage_name}.p").is_file():
        hits = [working_directory / f"{stage_name}.p"]
    return hits


def find_cached_stage(working_directory: "str | Path", stage_name: str,
                      config_path: "str | Path" = PRODUCTION_CONFIG_PATH) -> tuple[Path | None, str]:
    """Return ``(pickle path, reason)`` for ``stage_name`` in ``working_directory``.

    The path is ``None`` when no pickle is found or the cache is ambiguous; ``reason`` then names what
    was looked for (for a loud skip or error message). On success ``reason`` says which name served the
    request, so a caller can log it.
    """
    working_directory = Path(working_directory)
    implementing = production_aliases(config_path).get(stage_name)
    own_hits = _pickles(working_directory, stage_name)
    alias_hits = _pickles(working_directory, implementing) if implementing else []
    if own_hits and alias_hits:
        return None, (f"cache {working_directory} holds pickles for both '{stage_name}' and its alias "
                      f"'{implementing}' (runs of different configs); point the working directory at the "
                      "cache of one run")
    if own_hits:
        return max(own_hits, key=lambda p: p.stat().st_mtime), f"stage '{stage_name}'"
    if alias_hits:
        return (max(alias_hits, key=lambda p: p.stat().st_mtime),
                f"stage '{stage_name}' via its alias '{implementing}' ({Path(config_path).name})")
    looked_for = f"'{stage_name}'" + (f" or its alias '{implementing}'" if implementing else "")
    return None, f"no cached pickle for {looked_for} in {working_directory}"


def load_cached_stage(working_directory: "str | Path", stage_name: str,
                      config_path: "str | Path" = PRODUCTION_CONFIG_PATH) -> Any:
    """Load the pickle :func:`find_cached_stage` resolves; ``RuntimeError`` with the reason otherwise."""
    path, reason = find_cached_stage(working_directory, stage_name, config_path)
    if path is None:
        raise RuntimeError(f"[synpp_cache] {reason}; run the synpp pipeline first (stage must be complete).")
    LOGGER.info("[synpp_cache] loading %s from %s", reason, path)
    with open(path, "rb") as handle:
        return pickle.load(handle)
