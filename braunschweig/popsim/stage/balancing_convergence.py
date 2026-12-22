"""Convergence rate of PopulationSim's sub-balancing in the popsim_mid stage.

PopulationSim splits the households of every parent zone (STAAT, KREIS, 1 km square) onto its sub
zones with an iterative balancer. The balancer stops when it meets its tolerance, when the weights
no longer change, or at its iteration limit. In the last two cases it has NOT converged, and
PopulationSim goes on with the weights it has. It says so only in a DEBUG line per parent zone in
the log of the batch. This module counts those lines over the completed batches and logs the rate
(``braunschweig.popsim.fallback_rates``).

A zone that did not converge is not a failed zone: the integerizer still meets the household
totals, and controls that contradict each other cannot be met by any weights. The rate says how
often the balanced weights miss their controls, not by how much. The size of the misfit is in
``control_fit.csv`` of ``braunschweig.analysis.popsim_batch_diagnostics``.

Reads files only and never changes a result.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from braunschweig.popsim import batch
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.popsim.stage.fast_path_rate import BATCH_LOG_RELATIVE_PATH

logger = logging.getLogger(__name__)

STAGE_TAG = "popsim.sub_balancing"
# The DEBUG line of populationsim.steps.sub_balancing.balance_and_integerize.
_OUTCOME = re.compile(
    r"populationsim\.steps\.sub_balancing - (\S+) (\S+) converged (True|False) iter (\d+)")


def _batch_outcomes(log_path: Path) -> dict:
    """``{(geography, zone): (converged, iteration)}`` of one batch log; the last line of a zone counts,
    because a resumed PopulationSim run appends to its log."""
    if not log_path.is_file():
        return {}
    text = log_path.read_text(encoding="utf-8", errors="replace")
    return {(geography, zone): (converged == "True", int(iteration))
            for geography, zone, converged, iteration in _OUTCOME.findall(text)}


def check_convergence(work_dir) -> dict:
    """Count the parent zones of the completed batches whose sub-balancing did not converge.

    Returns ``batches`` (completed batches), ``batches_without_record`` (names of those whose log
    holds no outcome), ``parent_zones``, ``not_converged``, ``not_converged_share`` (0.0 without
    zones) and ``levels``: per parent geography ``parent_zones``, ``not_converged`` and
    ``stopped_at_iteration_zero`` (not converged, and the first iteration changed no weight).

    One rate line is logged (WARNING above the threshold of
    :func:`braunschweig.popsim.fallback_rates.log_fallback_rate`), and one WARNING naming the
    completed batches without a record: their outcome is unknown, not good.
    """
    batches, without_record, levels = 0, [], {}
    for folder in sorted(Path(work_dir).glob("batch_*")):
        if not folder.is_dir() or not batch.is_completed(folder):
            continue
        batches += 1
        outcomes = _batch_outcomes(folder / BATCH_LOG_RELATIVE_PATH)
        if not outcomes:
            without_record.append(folder.name)
        for (geography, _), (converged, iteration) in outcomes.items():
            counts = levels.setdefault(
                geography, {"parent_zones": 0, "not_converged": 0, "stopped_at_iteration_zero": 0})
            counts["parent_zones"] += 1
            counts["not_converged"] += not converged
            counts["stopped_at_iteration_zero"] += not converged and iteration == 0
    parent_zones = sum(counts["parent_zones"] for counts in levels.values())
    not_converged = sum(counts["not_converged"] for counts in levels.values())
    per_level = "; ".join(
        f"{geography} {counts['not_converged']}/{counts['parent_zones']}, of these "
        f"{counts['stopped_at_iteration_zero']} at iteration 0"
        for geography, counts in sorted(levels.items()))
    share = log_fallback_rate(
        logger, STAGE_TAG, not_converged, parent_zones,
        what=("parent zones whose sub-balancing stopped without converging, PopulationSim went on "
              f"with the last weights ({per_level or 'no zone'}); the misfit per control is in "
              "control_fit.csv of popsim_batch_diagnostics"))
    if without_record:
        logger.warning(
            "[%s] %d of %d completed batches log no balancing outcome (%s): their convergence is "
            "unknown; the PopulationSim log level must be DEBUG", STAGE_TAG, len(without_record),
            batches, without_record)
    return {"batches": batches, "batches_without_record": without_record,
            "parent_zones": parent_zones, "not_converged": not_converged,
            "not_converged_share": share, "levels": levels}
