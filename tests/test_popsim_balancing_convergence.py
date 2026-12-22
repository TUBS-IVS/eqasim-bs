"""Tests for the convergence rate of PopulationSim's sub-balancing
(``braunschweig.popsim.stage.balancing_convergence``).

PopulationSim logs the outcome of every parent zone at DEBUG in the batch log only. The log lines
below have the form of batch_001 of the full run of 2026-12-19.
"""
from __future__ import annotations

import logging

import pytest

from braunschweig.popsim import batch
from braunschweig.popsim.stage import balancing_convergence


def _line(geography, zone, converged, iteration):
    return (f"DEBUG - populationsim.steps.sub_balancing - {geography} {zone} converged {converged} "
            f"iter {iteration}")


def _batch(work_dir, name, log_lines, *, completed=True):
    out = work_dir / name / "output"
    out.mkdir(parents=True)
    if completed:
        (work_dir / name / batch.COMPLETION_MARKER).write_text("x", encoding="utf-8")
    (out / "populationsim.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")


def _warnings(caplog):
    return [r for r in caplog.records
            if r.name == balancing_convergence.logger.name and r.levelno >= logging.WARNING]


def test_not_converged_zones_are_counted_per_level_and_warned_about(tmp_path, caplog):
    _batch(tmp_path, "batch_000", [
        "INFO - populationsim.steps.sub_balancing - balancing 1/1 seed 1 in 0/1, STAAT 1",
        # The seed balancer reports in another form and is not a parent zone.
        "INFO - populationsim.steps.initial_seed_balancing - seed_balancer status: {'converged': True, 'iter': 1041}",
        _line("STAAT", 1, False, 0),
        _line("KREIS", 3153, False, 1000),
        _line("ZENSUS1km", "CRS3035RES1000mN3188000E4344000", False, 1000)])
    _batch(tmp_path, "batch_001", [
        _line("KREIS", 3101, True, 412),
        _line("ZENSUS1km", "CRS3035RES1000mN3194000E4341000", True, 0)])
    _batch(tmp_path, "batch_002", [_line("KREIS", 3102, False, 1000)], completed=False)  # not completed: ignored
    with caplog.at_level(logging.INFO):
        totals = balancing_convergence.check_convergence(tmp_path)
    assert totals == {
        "batches": 2, "batches_without_record": [], "parent_zones": 5, "not_converged": 3,
        "not_converged_share": 0.6,
        "levels": {
            "KREIS": {"parent_zones": 2, "not_converged": 1, "stopped_at_iteration_zero": 0},
            "STAAT": {"parent_zones": 1, "not_converged": 1, "stopped_at_iteration_zero": 1},
            "ZENSUS1km": {"parent_zones": 2, "not_converged": 1, "stopped_at_iteration_zero": 0}}}
    assert len(_warnings(caplog)) == 1


def test_converged_zones_do_not_warn(tmp_path, caplog):
    _batch(tmp_path, "batch_000", [_line("KREIS", 3101, True, 40), _line("STAAT", 1, True, 3)])
    with caplog.at_level(logging.INFO):
        totals = balancing_convergence.check_convergence(tmp_path)
    assert totals["parent_zones"] == 2 and totals["not_converged"] == 0
    assert caplog.records and not _warnings(caplog)


def test_a_zone_repeated_by_a_resumed_run_counts_once_with_its_last_outcome(tmp_path):
    # A resumed PopulationSim run appends to its log.
    _batch(tmp_path, "batch_000", [_line("KREIS", 3101, False, 1000), _line("KREIS", 3101, True, 40)])
    totals = balancing_convergence.check_convergence(tmp_path)
    assert totals["parent_zones"] == 1 and totals["not_converged"] == 0


@pytest.mark.parametrize("remove_log", [False, True])
def test_a_completed_batch_without_a_record_is_named(tmp_path, caplog, remove_log):
    """Without DEBUG lines the outcome is unknown, which must not read as converged."""
    _batch(tmp_path, "batch_000", [_line("KREIS", 3101, True, 40)])
    _batch(tmp_path, "batch_001", ["INFO - x - no balancing lines"])
    if remove_log:
        (tmp_path / "batch_001" / "output" / "populationsim.log").unlink()
    with caplog.at_level(logging.INFO):
        totals = balancing_convergence.check_convergence(tmp_path)
    assert totals["batches"] == 2 and totals["batches_without_record"] == ["batch_001"]
    warning, = _warnings(caplog)
    assert "batch_001" in warning.getMessage()
