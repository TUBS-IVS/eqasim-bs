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
2. a pickle under the stage the config aliases the name to. The alias is read from the config file
   (default: the canonical production config ``configs/base_bs.yml``; a CLI can pass the config its
   run used), so the mapping is maintained in one place only. Aliases change over time (e.g. the
   primary-location alias moved to the workplace-exchange stage on 2026-12-04): a cache built with an
   older config needs that config.

A cache holding pickles under BOTH names mixes runs of different configs; which of them a caller
wants cannot be decided from the cache, so the lookup fails with both names instead of guessing.
Several hashes of one name are the same situation within one config (a shared working directory):
the most recently written pickle is taken, as the CLIs always did, and the choice is logged at
WARNING with every candidate, never silently.
"""
from __future__ import annotations

import logging
import pickle
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

LOGGER = logging.getLogger("braunschweig.analysis.synpp_cache")

#: The canonical production config whose ``aliases:`` block resolves a requested stage name by default.
PRODUCTION_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "base_bs.yml"


@lru_cache(maxsize=8)
def _aliases_of(resolved_config_path: str) -> tuple[tuple[str, str], ...]:
    with open(resolved_config_path, encoding="utf-8") as handle:
        document = yaml.safe_load(handle) or {}
    return tuple((document.get("aliases") or {}).items())


def production_aliases(config_path: "str | Path | None" = None) -> dict[str, str]:
    """The ``aliases:`` block of ``config_path`` (default :data:`PRODUCTION_CONFIG_PATH`) as a fresh dict."""
    path = Path(config_path if config_path is not None else PRODUCTION_CONFIG_PATH).resolve()
    return dict(_aliases_of(str(path)))


def _pickles(working_directory: Path, stage_name: str) -> list[Path]:
    hits = sorted(working_directory.glob(f"{stage_name}__*.p"))
    # Some synpp versions store a stage under its bare name without a hash suffix.
    if not hits and (working_directory / f"{stage_name}.p").is_file():
        hits = [working_directory / f"{stage_name}.p"]
    return hits


def _newest(hits: list[Path], stage_name: str) -> Path:
    chosen = max(hits, key=lambda p: p.stat().st_mtime)
    if len(hits) > 1:
        LOGGER.warning("[synpp_cache] %d cached pickles of '%s' (%s); taking the newest %s. A shared "
                       "working directory can mix runs: point the CLI at the cache of one run",
                       len(hits), stage_name, [p.name for p in hits], chosen.name)
    return chosen


def find_cached_stage(working_directory: "str | Path", stage_name: str,
                      config_path: "str | Path | None" = None) -> tuple[Path | None, str]:
    """Return ``(pickle path, reason)`` for ``stage_name`` in ``working_directory``.

    The path is ``None`` when no pickle is found or the cache is ambiguous; ``reason`` then names what
    was looked for (for a loud skip or error message). On success ``reason`` says which name served the
    request, so a caller can log it.
    """
    working_directory = Path(working_directory)
    config_name = Path(config_path if config_path is not None else PRODUCTION_CONFIG_PATH).name
    implementing = production_aliases(config_path).get(stage_name)
    own_hits = _pickles(working_directory, stage_name)
    alias_hits = _pickles(working_directory, implementing) if implementing else []
    if own_hits and alias_hits:
        return None, (f"ambiguous cache {working_directory}: it holds pickles for both '{stage_name}' and "
                      f"its alias '{implementing}' (runs of different configs); point the working directory "
                      "at the cache of one run")
    if own_hits:
        return _newest(own_hits, stage_name), f"stage '{stage_name}'"
    if alias_hits:
        return (_newest(alias_hits, implementing),
                f"stage '{stage_name}' via its alias '{implementing}' ({config_name})")
    looked_for = f"'{stage_name}'" + (f" or its alias '{implementing}' ({config_name})" if implementing else "")
    return None, f"no cached pickle for {looked_for} in {working_directory}; run the synpp pipeline first"


def load_cached_stage(working_directory: "str | Path", stage_name: str,
                      config_path: "str | Path | None" = None) -> Any:
    """Load the pickle :func:`find_cached_stage` resolves; ``RuntimeError`` with the reason otherwise."""
    path, reason = find_cached_stage(working_directory, stage_name, config_path)
    if path is None:
        raise RuntimeError(f"[synpp_cache] {reason}")
    LOGGER.info("[synpp_cache] loading %s from %s", reason, path)
    with open(path, "rb") as handle:
        return pickle.load(handle)
