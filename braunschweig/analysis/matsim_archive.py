# braunschweig/analysis/matsim_archive.py
"""Resolve the archived MATSim simulation output for analysis stages.

``matsim.output`` mirrors the run stage's ``simulation_output/`` into the
stable ``<output_path>/matsim_output/`` (config flag ``archive_matsim_output``,
default ON; ADR-0064 / issue #156) precisely so the outputs survive a synpp
cache wipe and are findable without knowing the stage hash.

Analysis stages resolve THAT directory from configuration instead of declaring
a stage dependency on ``matsim.simulation.run``: the stage edge was consumed
only to compute a directory path, but it forced an analysis-only invocation to
recompute the entire simulation chain (issue #354). ``simwrapper_include_matsim``
therefore stays a pure signal ("this run has MATSim outputs"), and absence of
the archive is handled by the callers' loud-skip contracts.

It also names the files inside a simulation output that readers must not
hard-code because their name depends on the run configuration (the eqasim trip
table: :func:`find_eqasim_trips_file`).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

LOGGER = logging.getLogger("braunschweig.analysis.matsim_archive")

ARCHIVE_DIR_NAME = "matsim_output"
# The synpp stage that writes the archive. Every stage that reads the archive declares
# ``_ORDER_AFTER_STAGES = (ARCHIVE_PRODUCER_STAGE,)``: when the simulation is part of the same
# invocation it then executes after the archive is written, and an analysis-only invocation still
# does not pull the simulation in (ADR-0177; tests/test_synpp_fork_order_after.py enforces it).
ARCHIVE_PRODUCER_STAGE = "matsim.output"
# matsim.output asserts this file exists after every archive write; a directory
# without it is a half-written archive and must never be consumed.
ARCHIVE_SENTINEL = "output_events.xml.gz"
ARCHIVE_INFO_NAME = "ARCHIVE_INFO.json"
# The eqasim trip table of a simulation output. eqasim names it after the controler's compression
# type, and matsim.simulation.run pins ``controler.compressionType`` to gzip, so every run since that
# pin writes ``eqasim_trips.csv.gz``; outputs written before it carry the plain ``eqasim_trips.csv``.
# Every reader resolves the file through :func:`find_eqasim_trips_file`, never by a literal name: four
# readers that asked for the plain name read nothing on every gzip run (postmortem prod100_cold_20261205).
EQASIM_TRIPS_FILE_NAMES = ("eqasim_trips.csv.gz", "eqasim_trips.csv")


def find_eqasim_trips_file(sim_output_dir: "str | Path | None") -> Path | None:
    """Return the eqasim trip table in ``sim_output_dir`` (gzip or plain), or ``None``.

    ``None`` when ``sim_output_dir`` is ``None`` or holds neither name; the caller then skips its
    trip-based part LOUDLY (a missing table is not a measured zero). When both names exist, one of
    them was left by an earlier run in the same directory: the newer file (modification time) is
    returned and the choice is logged at WARNING with both paths, never silently.
    """
    if sim_output_dir is None:
        return None
    present = [Path(sim_output_dir) / name for name in EQASIM_TRIPS_FILE_NAMES
               if (Path(sim_output_dir) / name).is_file()]
    if not present:
        return None
    chosen = max(present, key=lambda path: path.stat().st_mtime)
    if len(present) > 1:
        LOGGER.warning("[matsim_archive] %s holds both %s; reading the newer %s, the other is left "
                       "from an earlier run", sim_output_dir, [p.name for p in present], chosen.name)
    return chosen


def eqasim_trips_missing_reason(sim_output_dir: "str | Path | None") -> str:
    """Named reason for a skipped trip-based block: which directory held none of the trip-table names."""
    if sim_output_dir is None:
        return "no MATSim simulation output in this run (synthesis-only export), so no eqasim trip table"
    return "no eqasim trip table (%s) in %s" % (" or ".join(EQASIM_TRIPS_FILE_NAMES), sim_output_dir)


def resolve_matsim_archive(output_path: "str | Path") -> Path | None:
    """Return ``<output_path>/matsim_output`` when a complete archive exists.

    Returns ``None`` when the directory is absent or lacks the sentinel
    ``output_events.xml.gz``; callers must then SKIP their MATSim-dependent
    parts loudly (named reason, no silent fallback) -- see
    :func:`archive_missing_reason`.

    When found, the archive provenance from ``ARCHIVE_INFO.json`` (source stage
    hash dir + creation time) is logged so every analysis artifact stays
    traceable to the simulation run that produced its inputs.
    """
    archive = Path(output_path) / ARCHIVE_DIR_NAME
    if not (archive / ARCHIVE_SENTINEL).exists():
        return None

    provenance = "no ARCHIVE_INFO.json (archive predates provenance file)"
    info_path = archive / ARCHIVE_INFO_NAME
    if info_path.exists():
        try:
            info = json.loads(info_path.read_text())
            provenance = "source_hash_dir=%s, created=%s" % (
                info.get("source_hash_dir", "unknown"), info.get("created", "unknown"))
        except (json.JSONDecodeError, OSError) as exc:
            provenance = "ARCHIVE_INFO.json unreadable (%s)" % exc
    LOGGER.info("[matsim_archive] using MATSim output archive %s (%s)", archive, provenance)
    return archive


def archive_missing_reason(output_path: "str | Path") -> str:
    """Named skip reason for the loud-skip contracts of the analysis stages."""
    return ("no MATSim output archive at %s (matsim.output writes it when "
            "archive_matsim_output=true; run the simulation phase first)"
            % (Path(output_path) / ARCHIVE_DIR_NAME))
