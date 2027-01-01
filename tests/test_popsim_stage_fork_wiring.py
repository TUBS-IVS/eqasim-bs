"""Wiring of the fork-core checks inside ``braunschweig.popsim.stage.execute`` (issue #645).

Each check has its own unit tests (tool_version, solver_path_gate, folders). These tests pin
WHERE ``execute`` calls them: the order of the early actions, what is passed on to the
batches and the signature, and that the solver-path gate runs after the batches. The steps
in between are stubbed; ``execute`` stops with ``_Stop`` once the spied call was made.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

# append, never insert(0): 'tests' at the front of sys.path would shadow the braunschweig package.
sys.path.append(str(Path(__file__).resolve().parent))

import popsim_control_build_fixture as fixture  # noqa: E402

from braunschweig.popsim import control_spec, merge, private_households, stage, tool_version  # noqa: E402
from braunschweig.popsim.seed import HH_MINOR_CLASSES  # noqa: E402
from braunschweig.synthesis.locations import cell_building_signals  # noqa: E402

HH_MINOR_NONE = HH_MINOR_CLASSES[0]


class _Stop(Exception):
    pass


_COMMIT = "3d70f73c00fb47696b56552540c2d858d93ed356"
_LOCK_HASH = "lockhash"


def _values(**overrides):
    values = {
        stage.KEY_POPSIM_VERSION: "0.10.0+bs.2",
        stage.KEY_KEEP_FRACTIONAL_SAMPLE_WEIGHTS: True,
        stage.KEY_INTEGERIZER_DRAW: "pareto",
        stage.KEY_INTEGERIZER_TIMEOUT_S: 600,
        stage.KEY_INTEGERIZER_ROUNDING: "controlled",
        stage.KEY_INTEGERIZER_PENALTY_FLOOR: 100.0,
        stage.KEY_INTEGERIZER_PENALTY_CAP: 100000.0,
        stage.KEY_INTEGERIZER_PARENT_TOTAL_FACTOR: 10.0,
        stage.KEY_INTEGERIZER_CONSERVE_PENALTY: 100000.0,
        stage.KEY_INTEGERIZER_CONTROLLED_METHOD: "search",
        stage.KEY_INTEGERIZER_SEARCH_MAX_SWEEPS: 200,
        stage.KEY_INTEGERIZER_SEARCH_SHORTLIST: 24,
        stage.KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY: False,
        stage.KEY_FAST_PATHS: False,
        stage.KEY_SOLVER_FALLBACK_ERROR_RATE: 0.2,
        # The #658 input-consistency keys at their legacy values (string keys: a False default fails validation).
        stage.KEY_KREIS_BATCH_APPORTIONMENT: "population",
        stage.KEY_KREIS_CONTROLS_FOLLOW_GRIDS: False,
        stage.KEY_EMPLOYMENT_LEVEL_SOURCE: "survey",
        stage.KEY_KREIS_FINE_TOLERANCE: 0.05,
        stage.KEY_KREIS_FINE_MIN_PERSONS: 1000,
        # The #659 household-universe keys at their legacy values.
        stage.KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS: False,
        stage.KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS: 20.0,
        stage.KEY_FAMILY_CONTROLS: "zensus_family5",
        stage.KEY_LONE_PARENT_FURTHER_ADULT_SHARE: 0.0,  # the code default (#927)
        stage.KEY_BUILDING_TYPE_CONTROL: "own_dwelling",  # the code default (#927)
        "random_seed": 4711,
    }
    values.update(overrides)
    return values


def _context(values, stage_path=None):
    # Unlisted keys are the boolean/numeric feature flags the stubbed steps never use.
    # ``stage_path`` is the directory ``context.path()`` returns (the stage report file goes there).
    return SimpleNamespace(
        config=lambda key: values.get(key, False), set_info=lambda key, value: None,
        path=lambda: str(stage_path))


# --- read_stage_paths: relative project dir ----------------------------------------------

def _path_values():
    """Config values of the tool and file keys that ``_read_stage_paths`` checks: the committed
    PopulationSim files and a fake ``uv`` (any executable file; the tests need no installed uv)."""
    configs = "environments/populationsim/configs/"
    return {
        stage.KEY_CELLS: "cells", stage.KEY_MID: "mid",
        stage.KEY_CONTROLS_SOURCE: "csv", stage.KEY_CONTROLS: configs + "controls_open.csv",
        stage.KEY_SETTINGS: configs + "settings_tier3_mef100_intseed_numba.yaml",
        stage.KEY_LOGGING: configs + "logging.yaml", stage.KEY_UV: sys.executable}


def test_relative_popsimprep_dir_is_resolved_against_the_repo_root(monkeypatch):
    # The process working directory must not matter.
    monkeypatch.chdir(Path(__file__).parent)
    values = _path_values()
    values[stage.KEY_POPSIMPREP] = "environments/populationsim"
    paths = stage._read_stage_paths(_context(values))
    expected = tool_version.REPO_ROOT / "environments" / "populationsim"
    assert Path(paths[5]) == expected and expected.is_dir()


@pytest.mark.parametrize("controls_source, controls_given", [("csv", True), ("catalog", False)])
def test_read_stage_paths_returns_absolute_files_and_no_controls_for_the_catalog(
        monkeypatch, controls_source, controls_given):
    monkeypatch.chdir(Path(__file__).parent)
    values = _path_values()
    values.update({stage.KEY_POPSIMPREP: "environments/populationsim",
                   stage.KEY_CONTROLS_SOURCE: controls_source})
    del values[stage.KEY_CONTROLS]  # a catalog run needs no controls path at all
    if controls_given:
        values[stage.KEY_CONTROLS] = "environments/populationsim/configs/controls_open.csv"
    _, _, controls, settings, logging_file, _, uv = stage._read_stage_paths(_context(values))
    assert (controls is not None) == controls_given
    for path in (controls, settings, logging_file, uv):
        assert path is None or (Path(path).is_absolute() and Path(path).is_file())


def test_popsimprep_dir_that_is_no_directory_names_the_key(tmp_path):
    values = _path_values()
    values[stage.KEY_POPSIMPREP] = str(tmp_path / "missing")
    with pytest.raises(RuntimeError, match="popsimprep_dir") as excinfo:
        stage._read_stage_paths(_context(values))
    assert "not a directory" in str(excinfo.value)


def test_resolve_project_dir_rejects_an_empty_value():
    with pytest.raises(RuntimeError, match="popsimprep_dir"):
        tool_version.resolve_project_dir("", key=stage.KEY_POPSIMPREP)


# --- execute: order of the early actions -------------------------------------------------

_SETTINGS_TEXT = "models:\n- setup_data_structures\n- write_data_dictionary\n"


def _stub_early_steps(monkeypatch, calls, settings_path):
    if not Path(settings_path).exists():
        Path(settings_path).write_text(_SETTINGS_TEXT, encoding="utf-8")
    monkeypatch.setattr(
        stage, "_read_stage_paths",
        lambda ctx: ("cells", "mid", "controls", str(settings_path), "logging", "popsimprep", "uv"))

    def check(context, uv_path, project_dir, expected):
        calls.append("environment check")
        return {"commit": _COMMIT}

    monkeypatch.setattr(stage.tool_version, "check_populationsim_environment", check)
    monkeypatch.setattr(stage.tool_version, "lock_content_hash", lambda project_dir: _LOCK_HASH)


# An OLD fork (bs.1) with the plain rounding: the controlled-rounding guard would raise first
# otherwise, and the run-time options are refused against the old fork only.
_OLD_FORK_PLAIN_ROUNDING = {
    stage.KEY_POPSIM_VERSION: "0.10.0+bs.1", stage.KEY_INTEGERIZER_ROUNDING: "round"}


@pytest.mark.parametrize("config_overrides, settings_text, error_match", [
    ({stage.KEY_INTEGERIZER_DRAW: "banana"}, None, "INTEGERIZER_DRAW"),
    ({stage.KEY_INTEGERIZER_ROUNDING: "banana"}, None, "INTEGERIZER_ROUNDING"),
    # The run-time options need fork 0.10.0+bs.2: refused up front, before any seed is built,
    # instead of being ignored silently by the older fork.
    ({**_OLD_FORK_PLAIN_ROUNDING, stage.KEY_STORE_POSITIVE_WEIGHT_ROWS_ONLY: True}, None,
     "store_positive_weight_rows_only"),
    ({**_OLD_FORK_PLAIN_ROUNDING, stage.KEY_FAST_PATHS: True}, None, "fast_paths"),
    # The gate only runs after all batches (hours); a typo must fail before the seed build.
    ({stage.KEY_SOLVER_FALLBACK_ERROR_RATE: 2.0}, None, "solver_fallback_error_rate"),
    # A server-local settings file contradicting the tracked timeout (0.10.0's key name).
    ({}, _SETTINGS_TEXT + "INTEGIZER_TIMEOUT: 60\n", "INTEGIZER_TIMEOUT"),
    # The per-batch seed is derived by the pipeline: a settings file that sets it is refused
    # up front too, not only per batch after the seed build and the work-dir purge.
    ({}, _SETTINGS_TEXT + "INTEGERIZER_RANDOM_SEED: 2541077060\n", "INTEGERIZER_RANDOM_SEED"),
])
def test_execute_validates_the_integerizer_and_gate_settings_before_the_seed_build(
        monkeypatch, tmp_path, config_overrides, settings_text, error_match):
    calls = []
    settings_path = tmp_path / "settings.yaml"
    if settings_text is not None:
        settings_path.write_text(settings_text, encoding="utf-8")
    _stub_early_steps(monkeypatch, calls, settings_path)

    def must_not_run(context):
        raise AssertionError("execute() went on after an invalid setting")

    monkeypatch.setattr(stage, "_read_batching_and_scope_config", must_not_run)
    context = _context(_values(**config_overrides))
    with pytest.raises(ValueError, match=error_match):
        stage.execute(context)
    assert calls == ["environment check"]


# --- execute: batches, then the solver-path gate -----------------------------------------

def test_trial_refuses_a_fork_without_margin_support_before_batches(monkeypatch, tmp_path):
    calls = []
    _stub_early_steps(monkeypatch, calls, tmp_path / "settings.yaml")

    def incompatible(uv_path, project_dir, commit, settings):
        assert (uv_path, project_dir, commit) == ("uv", "popsimprep", _COMMIT)
        assert "INTEGERIZER_ENFORCE_HOUSEHOLD_MARGINS: true" in settings
        raise RuntimeError("INTEGERIZER_ENFORCE_HOUSEHOLD_MARGINS")

    monkeypatch.setattr(tool_version, "require_household_margins", incompatible)
    with pytest.raises(RuntimeError, match="INTEGERIZER_ENFORCE_HOUSEHOLD_MARGINS"):
        stage.execute(_context(_values(**{stage.KEY_ENFORCE_HOUSEHOLD_MARGINS: True})))
    assert calls == ["environment check"]


def _stub_execute_up_to_the_batches(monkeypatch, tmp_path, calls, tenure_limit=False, *,
                                    employment_grid_on=False, cells=None,
                                    tier3_kreis=(None, None, set()), real_load_columns=True):
    """Stub every step of ``execute`` before the purge and the batches (see the module doc).

    With ``tenure_limit`` (#657) the run uses the catalog controls of tiers 0-2 and the fixture
    cells. ``_resolve_cell_load_columns`` runs for real; the returned dict records the columns
    ``execute`` asked the parquet loader for. The keyword arguments serve the #658 tests: the
    employment grid on, the cells the loader returns (default: the fixture cells with
    ``tenure_limit``, else an empty frame), the Tier-3 KREIS table, and ``real_load_columns=False``
    to stub the load-set resolution (it reads the parquet schema with the employment grid on).
    """
    _stub_early_steps(monkeypatch, calls, tmp_path / "settings.yaml")
    settings = tmp_path / "settings.yaml"
    settings.write_text(_SETTINGS_TEXT + "geographies: [ZENSUS100m]\n", encoding="utf-8")
    monkeypatch.setattr(
        stage, "_read_stage_paths",
        lambda ctx: ("cells", "mid", "controls", str(settings), "logging", "popsimprep", "uv"))

    class _Source:
        name = "mid"

        @staticmethod
        def seed_columns():
            return SimpleNamespace(household_id="H_ID")

    monkeypatch.setattr(
        stage, "_read_batching_and_scope_config",
        lambda ctx: (10, 1, str(tmp_path / "work"), [], "mid", False, False))
    monkeypatch.setattr(
        stage, "_create_seeded_rngs",
        lambda ctx: (1, np.random.RandomState(1), np.random.RandomState(2),
                     np.random.RandomState(3)))
    monkeypatch.setattr(stage, "_resolve_source", lambda name: _Source())
    tiers, controls_source = (fixture.CONTROL_TIERS, "catalog") if tenure_limit else ((), "csv")
    monkeypatch.setattr(
        stage, "_read_control_config",
        lambda ctx, name: (tiers, (), controls_source, employment_grid_on, False, (), set(), 30,
                           None, "default", False))
    monkeypatch.setattr(
        stage, "_build_control_frame", lambda *a, **k: (pd.DataFrame(), []))
    monkeypatch.setattr(stage, "_load_tier3_kreis_controls", lambda *a, **k: tier3_kreis)
    if not real_load_columns:
        monkeypatch.setattr(stage, "_resolve_cell_load_columns", lambda *a, **k: [])
    loaded_columns = {}
    loaded_cells = (cells if cells is not None
                    else fixture.make_cells() if tenure_limit else pd.DataFrame())

    def load_control_cells(cells_path, load_cols):
        loaded_columns["columns"] = list(load_cols)
        return loaded_cells

    monkeypatch.setattr(stage.mid, "load_control_cells", load_control_cells)
    monkeypatch.setattr(
        stage.mid, "filter_zgb_cells_with_report",
        lambda cells, kreise: (cells, {"cells_seen": 0, "cells_kept": 0, "cells_dropped": 0}))
    monkeypatch.setattr(stage, "_add_aggregated_control_columns", lambda cells, *a, **k: (cells, None))
    monkeypatch.setattr(stage, "_inject_employment_grid_columns", lambda c, cells, *a, **k: cells)
    monkeypatch.setattr(stage, "_inject_ownership_grid_columns", lambda c, cells, *a, **k: cells)
    monkeypatch.setattr(
        stage, "_build_populationsim_seed",
        lambda *a, **k: (pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()))
    monkeypatch.setattr(stage, "_prepare_batch_runner", lambda *a, **k: "run_one")
    monkeypatch.setattr(
        stage, "_derive_kreis_attribute_control_targets",
        lambda context, cells, active, prior, table, cmap, names, *a, **k: (table, cmap))
    monkeypatch.setattr(stage.folders, "validate_settings_geographies", lambda *a, **k: None)
    # The WP3 seed contract check (tested in tests/test_popsim_seed_contract.py) runs before the
    # purge; this test only pins its place in the order.
    monkeypatch.setattr(stage, "_read_total_hh_control", lambda path: "HH_TOTAL")
    monkeypatch.setattr(stage, "_check_seed_contract", lambda *a, **k: calls.append("contract"))
    return loaded_columns


@pytest.mark.parametrize("fast_paths_on, tenure_limit", [
    (False, False), (True, False), (False, True)],
    ids=["plain", "fast_paths_on", "owner_limit_on"])
def test_execute_runs_the_gate_after_the_batches_and_passes_the_settings_on(
        monkeypatch, tmp_path, fast_paths_on, tenure_limit):
    # With the option on (fork 0.10.0+bs.2, the version of _values) the rate check must be told so.
    calls = []
    loaded_columns = _stub_execute_up_to_the_batches(monkeypatch, tmp_path, calls, tenure_limit)

    seen = {}

    def purge(*args, **kwargs):
        calls.append("purge")
        seen["purge_args"] = args
        seen["purge_kwargs"] = kwargs

    def batches(*args, **kwargs):
        calls.append("batches")
        seen["batches_args"] = args
        return "merge_report"

    def gate(work_dir, error_rate, expected_rounding="round", expected_method=None):
        calls.append("gate")
        seen["gate"] = (work_dir, error_rate, expected_rounding, expected_method)
        raise _Stop

    monkeypatch.setattr(stage, "_purge_stale_batches_for_changed_config", purge)
    monkeypatch.setattr(stage, "_run_populationsim_batches", batches)
    def fast_paths(work_dir, enabled):
        calls.append("fast paths")
        seen["fast_paths"] = (work_dir, enabled)
        return {}

    monkeypatch.setattr(stage, "_log_integerizer_feasibility", lambda *a, **k: calls.append("log"))
    monkeypatch.setattr(stage.fast_path_rate, "check_fast_path", fast_paths)
    monkeypatch.setattr(stage.solver_path_gate, "check_solver_paths", gate)

    with pytest.raises(_Stop):
        stage.execute(_context(
            _values(**{stage.KEY_FAST_PATHS: fast_paths_on,
                       **({stage.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS: True,
                           stage.KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS: 10.0}
                          if tenure_limit else {})}),
            stage_path=tmp_path))

    # The stage always leaves its report file. Off: status disabled, the OFF path loads no
    # dwelling column. On: the dwelling column is requested from the parquet and the rule ran;
    # on the fixture cells it changes two cells (30 households / 2 dwellings and 118 / 0) and
    # moves (30 - 2) + (118 - 0) = 146 owner households to renters.
    entry = json.loads(
        (tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text(encoding="utf-8")
    )["tenure_owner_limited_to_dwellings"]
    dwelling_column = control_spec.OWNER_QUOTE_DWELLING_COLUMN
    if tenure_limit:
        assert dwelling_column in loaded_columns["columns"]
        assert entry["enabled"] is True and entry["status"] == "applied"
        assert entry["report"]["cells_changed"] == 2
        assert entry["report"]["households_moved_owner_to_renter"] == pytest.approx(146.0)
    else:
        assert dwelling_column not in loaded_columns["columns"]
        assert entry["enabled"] is False and entry["status"] == "disabled"
        assert entry["report"] is None

    # The fast-path rate is reported before the gate, which may stop the stage.
    assert calls == [
        "environment check", "contract", "purge", "batches", "log", "fast paths", "gate"]
    assert seen["fast_paths"] == (str(tmp_path / "work"), fast_paths_on)
    expected_overrides = {
        "KEEP_FRACTIONAL_SAMPLE_WEIGHTS": True, "INTEGERIZER_DRAW": "pareto",
        "INTEGERIZER_TIMEOUT": 600, "INTEGERIZER_PATH_RECORD": True,
        "INTEGERIZER_ROUNDING": "controlled", "INTEGERIZER_PENALTY_FLOOR": 100.0,
        "INTEGERIZER_PENALTY_CAP": 100000.0, "INTEGERIZER_PARENT_TOTAL_FACTOR": 10.0,
        "INTEGERIZER_CONSERVE_PENALTY": 100000.0, "INTEGERIZER_CONTROLLED_METHOD": "search",
        "INTEGERIZER_SEARCH_MAX_SWEEPS": 200, "INTEGERIZER_SEARCH_SHORTLIST": 24,
        "STORE_POSITIVE_WEIGHT_ROWS_ONLY": False, "FAST_PATHS": fast_paths_on,
    }
    # The last two positional arguments of the batch runner are the overrides and the seed base.
    assert seen["batches_args"][-2:] == (expected_overrides, 4711)
    # The purge (batch signature) gets the version, the verified commit, the lock hash, overrides,
    # seed base and the #658 consistency payload (None while every key is at its legacy value, so
    # legacy work dirs keep their signature).
    assert seen["purge_args"][-6:] == (
        "0.10.0+bs.2", _COMMIT, _LOCK_HASH, expected_overrides, 4711, None)
    # The configured rounding mode and controlled method are what the gate must find in the record.
    assert seen["gate"] == (str(tmp_path / "work"), 0.2, "controlled", "search")


# --- execute: assemble_batches_only (smoke mode, ADR-0211) -------------------------------

def test_assemble_batches_only_stops_before_populationsim_with_a_named_error(
        monkeypatch, tmp_path):
    # The batch loop is replaced by one that, like batch.run_batches, hands every folder to the
    # run_one it was given. With the key on that callable must be the stop, never PopulationSim.
    calls = []
    _stub_execute_up_to_the_batches(monkeypatch, tmp_path, calls)
    real_runner_calls = []
    monkeypatch.setattr(
        stage, "_prepare_batch_runner",
        lambda *a, **k: (lambda folder: real_runner_calls.append(folder)))
    monkeypatch.setattr(stage, "_purge_stale_batches_for_changed_config", lambda *a, **k: None)

    def batches(context, cells, base_cols, controls_df, hh, persons, work_dir, settings_path,
                logging_path, max_cells, run_one, *args, **kwargs):
        run_one(str(Path(work_dir) / "batch_000"))
        raise AssertionError("run_one returned: PopulationSim would have run")

    monkeypatch.setattr(stage, "_run_populationsim_batches", batches)
    monkeypatch.setattr(
        stage.solver_path_gate, "check_solver_paths",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("the gate ran after the stop")))

    with pytest.raises(stage.AssembleBatchesOnlyStop, match="smoke mode") as caught:
        stage.execute(_context(
            _values(**{stage.KEY_ASSEMBLE_BATCHES_ONLY: True}), stage_path=tmp_path))

    assert str(tmp_path / "work") in str(caught.value)
    assert real_runner_calls == []
    # The reports of the stage are written on the way out (the stage report file is the
    # consistency report's home).
    assert (tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).exists()


# --- execute: controlled rounding needs a fork release that has it (issue #646) -----------

def test_execute_refuses_controlled_rounding_for_an_old_fork_before_any_batch(
        monkeypatch, tmp_path):
    calls = []
    _stub_early_steps(monkeypatch, calls, tmp_path / "settings.yaml")

    def must_not_run(*args, **kwargs):
        raise AssertionError("execute() went on although the fork ignores controlled rounding")

    monkeypatch.setattr(stage, "_read_batching_and_scope_config", must_not_run)
    monkeypatch.setattr(stage, "_run_populationsim_batches", must_not_run)
    context = _context(_values(**{
        stage.KEY_POPSIM_VERSION: "0.10.0+bs.1",
        stage.KEY_INTEGERIZER_ROUNDING: "controlled"}))
    with pytest.raises(ValueError, match="integerizer_rounding.*0.10.0\\+bs.1.*0.10.0\\+bs.2"):
        stage.execute(context)
    assert calls == ["environment check"]


# --- execute: the rounding shares are reported only when they were measured ----------------

@pytest.mark.parametrize("rounding, reported", [("controlled", True), ("round", False)])
def test_execute_reports_the_controlled_rounding_shares_only_for_a_controlled_run(
        monkeypatch, tmp_path, rounding, reported):
    calls = []
    _stub_execute_up_to_the_batches(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(stage, "_purge_stale_batches_for_changed_config", lambda *a, **k: None)
    monkeypatch.setattr(stage, "_run_populationsim_batches", lambda *a, **k: "merge_report")
    monkeypatch.setattr(stage, "_log_integerizer_feasibility", lambda *a, **k: None)
    totals = {"conservation_loss_share": 0.05, "not_converged_share": 0.1}
    monkeypatch.setattr(
        stage.solver_path_gate, "check_solver_paths",
        lambda *a, **k: (pd.DataFrame(), totals))

    def stop(context):
        raise _Stop

    monkeypatch.setattr(stage, "_load_inkar_income_scale", stop)
    infos = {}
    context = SimpleNamespace(
        config=_context(_values(**{stage.KEY_INTEGERIZER_ROUNDING: rounding})).config,
        set_info=lambda key, value: infos.__setitem__(key, value), path=lambda: str(tmp_path))
    with pytest.raises(_Stop):
        stage.execute(context)
    # The totals of the gate and the solver-path table are always reported.
    assert infos["popsim_solver_path_totals"] == totals
    # So is the convergence of the sub-balancing (no completed batch in this work directory).
    assert infos["popsim_sub_balancing_convergence"]["batches"] == 0
    shares = {key: infos.get(key) for key in (
        "popsim_integerizer_conservation_loss_share", "popsim_integerizer_not_converged_share")}
    if reported:
        assert shares == {"popsim_integerizer_conservation_loss_share": 0.05,
                          "popsim_integerizer_not_converged_share": 0.1}
    else:
        assert not [key for key in shares if key in infos]


# --- execute: the #658 input-consistency keys at their production values -----------------

_PRODUCTION_KREIS_KEYS = {
    stage.KEY_KREIS_BATCH_APPORTIONMENT: "universe",
    stage.KEY_KREIS_CONTROLS_FOLLOW_GRIDS: True,
    stage.KEY_EMPLOYMENT_LEVEL_SOURCE: "zensus",
}


def _stub_batches_and_gate(monkeypatch, calls):
    """Stub the purge, the batch runner and the gate; returns what they were called with."""
    seen = {}

    def purge(*args, **kwargs):
        calls.append("purge")
        seen["purge_args"] = args

    def batches(*args, **kwargs):
        calls.append("batches")
        seen["batches_args"] = args
        seen["batches_kwargs"] = kwargs
        return "merge_report"

    def gate(*args, **kwargs):
        raise _Stop

    monkeypatch.setattr(stage, "_purge_stale_batches_for_changed_config", purge)
    monkeypatch.setattr(stage, "_run_populationsim_batches", batches)
    monkeypatch.setattr(stage, "_log_integerizer_feasibility", lambda *a, **k: None)
    monkeypatch.setattr(stage.fast_path_rate, "check_fast_path", lambda *a, **k: {})
    monkeypatch.setattr(stage.solver_path_gate, "check_solver_paths", gate)
    return seen


def test_execute_hands_the_production_kreis_keys_to_the_batch_runner(monkeypatch, tmp_path):
    import popsim_kreis_batch_fixture as kreis_fixture

    calls = []
    # One Tier-3 KREIS control (universe: persons 15+) and the employment grid on; the cells carry
    # the single-year age columns the universe weight column is summed from.
    tier3_kreis = (pd.DataFrame({"ARS_kreis": ["03101", "03158"]}),
                   {"employed_KREIS": ["employed_source"]}, set())
    _stub_execute_up_to_the_batches(
        monkeypatch, tmp_path, calls, employment_grid_on=True, cells=kreis_fixture.make_cells(),
        tier3_kreis=tier3_kreis, real_load_columns=False)
    seen = _stub_batches_and_gate(monkeypatch, calls)

    with pytest.raises(_Stop):
        stage.execute(_context(_values(**_PRODUCTION_KREIS_KEYS), stage_path=tmp_path))

    consistency = seen["batches_kwargs"]["consistency"]
    kwargs = consistency.run_popsim_mid_kwargs()
    assert kwargs["apportion_weight_col_by_control"] == {"employed_KREIS": "_universe_persons_15_plus"}
    assert "_universe_persons_15_plus" in seen["batches_args"][1].columns  # the batch cells
    assert kwargs["kreis_follow_grids"] is True
    assert kwargs["employment_level_source"] == "zensus"
    assert kwargs["consistency_recorder"] is not None
    # The signature payload is the last purge argument: off legacy it carries the keys.
    assert seen["purge_args"][-1] == consistency.signature_payload() is not None
    assert seen["purge_args"][-1][stage.KEY_KREIS_BATCH_APPORTIONMENT] == "universe"


def test_execute_refuses_production_kreis_keys_without_a_kreis_table_before_the_cell_load(
        monkeypatch, tmp_path):
    calls = []
    loaded = _stub_execute_up_to_the_batches(
        monkeypatch, tmp_path, calls, employment_grid_on=True)

    def must_not_load(*args, **kwargs):
        raise AssertionError("execute() loaded the cells although the keys cannot be honoured")

    monkeypatch.setattr(stage.mid, "load_control_cells", must_not_load)
    with pytest.raises(ValueError, match=stage.KEY_KREIS_BATCH_APPORTIONMENT.replace(".", r"\.")):
        stage.execute(_context(_values(**_PRODUCTION_KREIS_KEYS), stage_path=tmp_path))
    assert "columns" not in loaded and calls == ["environment check"]


# --- execute: the #659 household-universe keys (own stub helper) ---

def _stub_execute_steps(monkeypatch, tmp_path, calls, *, tiers=(), controls_source="csv",
                        employment_grid_on=False, cells=None, tier3_kreis=(None, None, set())):
    """Stub every step of ``execute`` between the early actions and the gate; returns ``seen``.

    ``seen`` collects the arguments of the purge (``purge_args``), the batch runner
    (``batches_args`` / ``batches_kwargs``), the fast-path check and the gate, and the parquet
    load set (``load_columns``). ``cells`` is what the cell load returns (an empty frame by default).
    """
    cells = pd.DataFrame() if cells is None else cells
    _stub_early_steps(monkeypatch, calls, tmp_path / "settings.yaml")
    settings = tmp_path / "settings.yaml"
    settings.write_text(_SETTINGS_TEXT + "geographies: [ZENSUS100m]\n", encoding="utf-8")
    monkeypatch.setattr(
        stage, "_read_stage_paths",
        lambda ctx: ("cells", "mid", "controls", str(settings), "logging", "popsimprep", "uv"))

    class _Source:
        name = "mid"

        @staticmethod
        def seed_columns():
            return SimpleNamespace(household_id="H_ID")

    monkeypatch.setattr(
        stage, "_read_batching_and_scope_config",
        lambda ctx: (10, 1, str(tmp_path / "work"), [], "mid", False, False))
    monkeypatch.setattr(
        stage, "_create_seeded_rngs",
        lambda ctx: (1, np.random.RandomState(1), np.random.RandomState(2),
                     np.random.RandomState(3)))
    monkeypatch.setattr(stage, "_resolve_source", lambda name: _Source())
    monkeypatch.setattr(
        stage, "_read_control_config",
        lambda ctx, name: (tiers, (), controls_source, employment_grid_on, False, (), set(), 30,
                           None, "default", False))
    monkeypatch.setattr(
        stage, "_build_control_frame", lambda *a, **k: (pd.DataFrame(), []))
    monkeypatch.setattr(stage, "_load_tier3_kreis_controls", lambda *a, **k: tier3_kreis)
    # _resolve_cell_load_columns runs for real: the test checks which columns execute asks for.
    seen = {}

    def load_control_cells(cells_path, load_cols):
        seen["load_columns"] = list(load_cols)
        return cells

    monkeypatch.setattr(stage.mid, "load_control_cells", load_control_cells)
    monkeypatch.setattr(
        stage.mid, "filter_zgb_cells_with_report",
        lambda cells, kreise: (cells, {"cells_seen": 0, "cells_kept": 0, "cells_dropped": 0}))
    monkeypatch.setattr(stage, "_add_aggregated_control_columns", lambda cells, *a, **k: (cells, None))
    monkeypatch.setattr(stage, "_inject_employment_grid_columns", lambda c, cells, *a, **k: cells)
    monkeypatch.setattr(stage, "_inject_ownership_grid_columns", lambda c, cells, *a, **k: cells)
    monkeypatch.setattr(
        stage, "_build_populationsim_seed",
        lambda *a, **k: (pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()))
    monkeypatch.setattr(stage, "_prepare_batch_runner", lambda *a, **k: "run_one")
    monkeypatch.setattr(
        stage, "_derive_kreis_attribute_control_targets",
        lambda context, cells, active, prior, table, cmap, names, *a, **k: (table, cmap))
    monkeypatch.setattr(stage.folders, "validate_settings_geographies", lambda *a, **k: None)
    # The WP3 seed contract check (tested in tests/test_popsim_seed_contract.py) runs before the
    # purge; this test only pins its place in the order.
    monkeypatch.setattr(stage, "_read_total_hh_control", lambda path: "HH_TOTAL")
    monkeypatch.setattr(stage, "_check_seed_contract", lambda *a, **k: calls.append("contract"))

    def purge(*args, **kwargs):
        calls.append("purge")
        seen["purge_args"] = args
        seen["purge_kwargs"] = kwargs

    def batches(*args, **kwargs):
        calls.append("batches")
        seen["batches_args"] = args
        seen["batches_kwargs"] = kwargs
        return "merge_report"

    def gate(work_dir, error_rate, expected_rounding="round", **kwargs):
        calls.append("gate")
        seen["gate"] = (work_dir, error_rate, expected_rounding)
        raise _Stop

    monkeypatch.setattr(stage, "_purge_stale_batches_for_changed_config", purge)
    monkeypatch.setattr(stage, "_run_populationsim_batches", batches)
    def fast_paths(work_dir, enabled):
        calls.append("fast paths")
        seen["fast_paths"] = (work_dir, enabled)
        return {}

    monkeypatch.setattr(stage, "_log_integerizer_feasibility", lambda *a, **k: calls.append("log"))
    monkeypatch.setattr(stage.fast_path_rate, "check_fast_path", fast_paths)
    monkeypatch.setattr(stage.solver_path_gate, "check_solver_paths", gate)

    return seen


# --- execute: the #659 household-universe keys ---------------------------------------------

_CELLS_1KM = "grid_1km.parquet"


@pytest.mark.parametrize("keys", [
    (False, 20.0, "zensus_family5"), (True, 25.0, "zensus_family5"), (False, 20.0, "none"),
    (False, 20.0, "minor_child_1km")], ids=["legacy", "move", "none", "minor_child_1km"])
def test_execute_hands_the_household_universe_keys_on(monkeypatch, tmp_path, keys):
    move, max_persons, family = keys
    calls = []
    # The move needs the tier0 age x sex bands and the household total among the base columns
    # (fine teen bands, as in fixture.base_columns(); read before the stubs replace the build).
    base_cols = fixture.base_columns()
    seen = _stub_execute_steps(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(stage, "_build_control_frame", lambda *a, **k: (pd.DataFrame(), base_cols))
    monkeypatch.setattr(
        stage, "_read_control_config",
        lambda ctx, name: ((), (), "csv", False, False, (), set(), 30, None, "default", True))
    # The seed build always derives hh_minor_class (the analysis tools read it too).
    seed = pd.DataFrame({"H_ID": [1, 2], "hh_type5": ["einpersonen", "paar_mit_kind"],
                         "hh_minor_class": [HH_MINOR_NONE, "multi_adult"]})
    monkeypatch.setattr(stage, "_build_populationsim_seed",
                        lambda *a, **k: (None, None, seed, pd.DataFrame({"H_ID": [1, 2]})))

    def minor_targets(cells, path, further_adult_share):
        seen["minor_targets_path"] = path
        return cells, {"squares_on_kreis_fallback": 0}

    monkeypatch.setattr(stage, "_add_minor_child_targets", minor_targets)
    with pytest.raises(_Stop):
        stage.execute(_context(_values(**{
            stage.KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS: move,
            stage.KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS: max_persons,
            stage.KEY_FAMILY_CONTROLS: family,
            "braunschweig.population.popsim.cells_1km_path": _CELLS_1KM}), stage_path=tmp_path))

    payload = seen["purge_kwargs"]["household_universes"]
    if keys == (False, 20.0, "zensus_family5"):
        assert payload is None
    else:
        assert payload == {stage.KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS: move,
                           stage.KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS: max_persons,
                           stage.KEY_FAMILY_CONTROLS: family,
                           stage.KEY_LONE_PARENT_FURTHER_ADULT_SHARE: 0.0}
    # The seed of the signature and of the batches: hh_minor_class only where a control reads it.
    for seed_households in (seen["purge_args"][8], seen["batches_args"][4]):
        assert ("hh_minor_class" in seed_households.columns) == (family == "minor_child_1km")
    move_kwargs = seen["batches_kwargs"]["household_less_kwargs"]
    assert (move_kwargs.get("move_persons_max") if move_kwargs else None) == (
        max_persons if move else None)
    assert seen.get("minor_targets_path") == (_CELLS_1KM if family == "minor_child_1km" else None)


def test_execute_hands_the_vocational_key_to_controls_targets_and_seed(monkeypatch, tmp_path):
    # #927: a switch that stops at one of these three steps leaves seed and targets on different persons.
    cells = pd.DataFrame({
        "ZENSUS100m": ["a"], "ZENSUS1km": ["k"], stage.mid._ARS_COLUMN: ["031010000000"], "POP_TOTAL_100m_adj": [86.0],
        **{f"{sex}_AGE_{year}": [0.5] for sex in ("M", "F") for year in range(15, 101)}})
    columns = control_spec.vocational_census_columns()
    table = pd.DataFrame({"ARS_kreis": ["03101"], **{column: [11.0] for column in columns}})
    seen = _stub_execute_steps(
        monkeypatch, tmp_path, [], cells=cells,
        tier3_kreis=(table, {"beruflabschluss_none_KREIS": columns[:1]}, set()))

    def control_frame(*args, **kwargs):
        seen["control_kwargs"] = kwargs
        return pd.DataFrame(), []

    def seed_build(*args, **kwargs):
        seen["seed_kwargs"] = kwargs
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(stage, "_build_control_frame", control_frame)
    monkeypatch.setattr(stage, "_build_populationsim_seed", seed_build)
    with pytest.raises(_Stop):
        stage.execute(_context(_values(**{
            stage.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE: True,
            stage.KEY_KREIS_BATCH_APPORTIONMENT: "universe"}), stage_path=tmp_path))

    assert seen["control_kwargs"]["vocational_from_15"] is True
    assert seen["seed_kwargs"]["resolve_vocational_degree"] is True
    # The KREIS table of the batches: 86 persons from 15 instead of the 88 of the census columns.
    assert seen["batches_args"][14][list(columns)].sum(axis=1).iloc[0] == pytest.approx(86.0)


@pytest.mark.parametrize("mode", ["own_dwelling", "surroundings"])
def test_execute_adds_the_surroundings_before_the_ownership_grid_and_hands_the_sources_on(
        monkeypatch, tmp_path, mode):
    # The building-type mode (#927) must reach every builder; the car and bicycle shape reads the household
    # columns by surroundings, so they are on the cells before the ownership grid is injected.
    controls_df, base_cols = stage._build_control_frame(
        "catalog", None, "mid", fixture.CONTROL_TIERS, False, [], fixture.IMPORTANCE_PROFILE,
        building_type_control=mode)
    cells = fixture.make_cells()
    for columns in cell_building_signals.BUILDING_COUNT_COLS.values():
        for column in columns:
            cells[column] = 1.0
    seen = _stub_execute_steps(
        monkeypatch, tmp_path, [], tiers=fixture.CONTROL_TIERS, controls_source="catalog", cells=cells)
    modes = {}

    def keep_mode(name, result):
        def step(*args, **kwargs):
            modes[name] = kwargs["building_type_control"]
            return result(*args)
        monkeypatch.setattr(stage, name, step)

    keep_mode("_build_control_frame", lambda *a: (controls_df, base_cols))
    keep_mode("_resolve_cell_load_columns", lambda *a: [])
    keep_mode("_add_aggregated_control_columns", lambda frame, *a: (frame, None))

    def ownership_grid(context, frame, *args, **kwargs):
        seen["ownership_grid_columns"] = set(frame.columns)
        seen["ownership_grid_surroundings_on"] = kwargs["surroundings_on"]
        return frame

    monkeypatch.setattr(stage, "_inject_ownership_grid_columns", ownership_grid)
    with pytest.raises(_Stop):
        stage.execute(_context(_values(**{stage.KEY_BUILDING_TYPE_CONTROL: mode}), stage_path=tmp_path))

    on = mode == "surroundings"
    assert set(modes.values()) == {mode} and len(modes) == 3
    assert seen["ownership_grid_surroundings_on"] is on
    follow = seen["batches_kwargs"]["follow_cols"]
    section = json.loads((tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text("utf-8"))[
        "building_type_surroundings"]
    if on:
        assert len(follow) == 6 and set(follow) <= seen["ownership_grid_columns"] & set(base_cols)
        assert section["enabled"] is True and section["report"]["share_tiers"]["own"]["cells"] == len(cells)
    else:
        assert not follow and section == {"enabled": False, "report": None}
        assert not [c for c in seen["ownership_grid_columns"] if "surroundings" in c]


@pytest.mark.parametrize("mode", ["own_dwelling", "surroundings"])
def test_execute_draws_the_own_building_only_when_the_controls_count_the_surroundings(monkeypatch, tmp_path, mode):
    # Without the drawn column the home placement would take the surroundings for the own building without a
    # word (#927), so the call in execute() is pinned on the persons it hands on.
    cells = fixture.make_cells()
    for columns in cell_building_signals.BUILDING_COUNT_COLS.values():
        cells = cells.assign(**{column: 1.0 for column in columns})
    controls_df, _ = stage._build_control_frame(
        "catalog", None, "mid", fixture.CONTROL_TIERS, False, [], fixture.IMPORTANCE_PROFILE,
        building_type_control=mode)
    _stub_execute_steps(
        monkeypatch, tmp_path, [], tiers=fixture.CONTROL_TIERS, controls_source="catalog", cells=cells)
    monkeypatch.setattr(stage, "_build_control_frame", lambda *a, **k: (controls_df, []))
    monkeypatch.setattr(stage, "_resolve_cell_load_columns", lambda *a, **k: [])
    monkeypatch.setattr(stage.solver_path_gate, "check_solver_paths", lambda *a, **k: (
        pd.DataFrame(), {"conservation_loss_share": 0.0, "not_converged_share": 0.0}))
    monkeypatch.setattr(stage, "_load_inkar_income_scale", lambda context: None)
    monkeypatch.setattr(stage, "_join_cell_attributes_onto_merged_output", lambda *a: None)
    monkeypatch.setattr(stage, "_load_donor_tables", lambda *a, **k: (None, None))
    persons = pd.DataFrame({
        "household_id": ["h1", "h1", "h2"], "ZENSUS100m": cells["ZENSUS100m"].iloc[0], "household_size": [2, 2, 1],
        "housing_tenure": ["owner", "owner", "renter"]})
    monkeypatch.setattr(stage, "_expand_donor_households_to_persons", lambda *a, **k: (
        persons, None, False, {"placement": False}, None))
    handed_on = {}

    def income(context, frame, *args):
        handed_on["persons"] = frame
        raise _Stop

    monkeypatch.setattr(stage, "_apply_kreis_income_control", income)
    data_path = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
    context = SimpleNamespace(
        config=_context(_values(**{stage.KEY_BUILDING_TYPE_CONTROL: mode, "data_path": str(data_path),
                                   stage.KEY_PLACEMENT_INCOME: False})).config,
        set_info=lambda *a: None, path=lambda: str(tmp_path))
    with pytest.raises(_Stop):
        stage.execute(context)

    report = json.loads((tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text("utf-8"))
    if mode == "surroundings":
        assert handed_on["persons"].groupby("household_id")["own_building_type"].nunique().tolist() == [1, 1]
        assert sum(report[stage.OWN_BUILDING_TYPE_REPORT_KEY]["households_by_type"].values()) == 2
    else:
        pd.testing.assert_frame_equal(handed_on["persons"], persons)
        assert stage.OWN_BUILDING_TYPE_REPORT_KEY not in report


# --- execute: private households only (#938) --------------------------------------------------

# The fixture cell with 105 persons in 30 households gets a home: 45 of its residents live outside households.
_HOME_CELL, _OUTSIDE_PERSONS = "CRS3035RES100mN2900300E4400900", 45.0
_HOME_KEEP = 60.0 / 105.0


def _private_households_cells(tmp_path, *, with_outside_column=True, outside=_OUTSIDE_PERSONS):
    """Write the fixture cells with single-year ages (employment grid) as a cell file; returns ``(cells, path)``."""
    cells = fixture.make_cells()
    years = {f"{sex}_AGE_{decade + year}": cells[f"{sex}_AGE_{band}_agg"] / 10
             for sex in ("M", "F")
             for decade, band in ((20, "20_29"), (30, "30_39"), (40, "40_49"), (50, "50_59"), (60, "60_69"),
                                  (70, "70_79"), (80, "80_plus"))
             for year in range(10)}
    cells = pd.concat([cells, pd.DataFrame(years)], axis=1)
    if with_outside_column:
        cells[private_households.OUTSIDE_COLUMN] = np.where(cells["ZENSUS100m"] == _HOME_CELL, outside, 0.0)
    path = tmp_path / "grid_100m.parquet"
    cells.drop(columns="ZENSUS1km").rename(columns={"ZENSUS100m": "GITTER_ID_100m"}).to_parquet(path, index=False)
    return cells, path


def _run_execute_to_the_swap(monkeypatch, tmp_path, cells_path, private_only, seed_build=None):
    """Run ``execute`` from the cell file to the household swap with the real cell load, control columns and
    employment grid; returns what the purge, the batches and the swap were given and the 100 m control table."""
    real = {name: getattr(stage, name) for name in ("_add_aggregated_control_columns", "_inject_employment_grid_columns")}
    real_load = stage.mid.load_control_cells
    controls_df, base_cols = stage._build_control_frame(
        "catalog", None, "mid", fixture.CONTROL_TIERS, True, [], fixture.IMPORTANCE_PROFILE,
        fine_teen_age_bands=True, family_controls="none")
    seen = _stub_execute_steps(monkeypatch, tmp_path, [])
    for name, step in real.items():
        monkeypatch.setattr(stage, name, step)
    if seed_build is not None:
        monkeypatch.setattr(stage, "_build_populationsim_seed", seed_build)
    monkeypatch.setattr(stage.mid, "load_control_cells", real_load)
    monkeypatch.setattr(stage, "_build_control_frame", lambda *a, **k: (controls_df, base_cols))
    monkeypatch.setattr(
        stage, "_read_control_config",
        lambda ctx, name: (fixture.CONTROL_TIERS, (), "catalog", True, False, (), set(), 30, None, "default", True))
    monkeypatch.setattr(stage, "_read_stage_paths", lambda ctx: (
        str(cells_path), "mid", None, str(tmp_path / "settings.yaml"), "logging", "popsimprep", "uv"))
    pd.DataFrame({"ARS_kreis": ["03101", "03158"], "ERWERBSTAT_KURZ_STP__11_M": [130.0, 25.0],
                  "ERWERBSTAT_KURZ_STP__11_W": [120.0, 24.0]}).to_parquet(tmp_path / "kreis_erwerbsstatus.parquet")

    def batches(context, cells, *args, **kwargs):
        seen["batch_cells"] = cells
        return merge.MergeReport(combined=pd.DataFrame(), n_folders=1, n_loaded=1, n_missing=0,
                                 missing_folders=[], n_rows=0, n_cells=0)

    monkeypatch.setattr(stage, "_run_populationsim_batches", batches)
    monkeypatch.setattr(stage.solver_path_gate, "check_solver_paths", lambda *a, **k: (
        pd.DataFrame(), {"conservation_loss_share": 0.0, "not_converged_share": 0.0}))
    monkeypatch.setattr(stage, "_load_inkar_income_scale", lambda context: None)

    def vocational_targets(context, cells, kreis_table, *, enabled):
        seen["vocational_step_residents"] = cells["POP_TOTAL_100m_adj"].sum()
        return kreis_table

    monkeypatch.setattr(stage, "_scale_vocational_targets_to_persons_from_15", vocational_targets)

    def swap_households(combined, cells, *args, **kwargs):
        seen["swap_cells"] = cells
        raise _Stop

    monkeypatch.setattr(stage.household_swap, "swap_households", swap_households)
    with pytest.raises(_Stop):
        stage.execute(_context(_values(**{
            stage.KEY_PRIVATE_HOUSEHOLDS_ONLY: private_only, stage.KEY_FAMILY_CONTROLS: "none",
            stage.KEY_HOUSEHOLD_SWAP: True, stage.KEY_KREIS_CONTROLS: str(tmp_path),
            stage.KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE: stage.EMPLOYMENT_GRID_AGE_SHAPE_ZENSUS_2000S_2001,
            "data_path": str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")}), stage_path=tmp_path))
    seen["section"] = json.loads(
        (tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text("utf-8"))["private_households"]
    batch_cells = seen["batch_cells"]
    seen["table"] = stage.mid.build_control_totals(
        batch_cells, batch_cells[["ZENSUS100m", "ZENSUS1km"]], base_cols)["ZENSUS100m"].set_index("ZENSUS100m")
    return seen


def test_execute_builds_every_target_from_the_private_households_only(monkeypatch, tmp_path):
    folders = {name: tmp_path / name for name in ("off", "on")}
    for folder in folders.values():
        folder.mkdir()
    cells, path = _private_households_cells(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(private_households, "to_private_households",
                      lambda *a, **k: pytest.fail("the switch is off"))
        off = _run_execute_to_the_swap(patch, folders["off"], path, False)
    with monkeypatch.context() as patch:
        on = _run_execute_to_the_swap(patch, folders["on"], path, True)

    # Off: the cells of the file, value for value, and only the report section is new.
    shared = [c for c in off["batch_cells"].columns if c in cells.columns]
    assert private_households.OUTSIDE_COLUMN not in shared and len(shared) > 100
    pd.testing.assert_frame_equal(off["batch_cells"][shared], cells[shared], check_exact=True, check_dtype=False)
    assert off["section"] == {"enabled": False, "report": None}
    csv_name = stage.RESIDENTS_OUTSIDE_HOUSEHOLDS_FILE
    assert not (folders["off"] / csv_name).exists()

    # On: the ages of the home cell are scaled in the 100 m control table, those of the other cells stay.
    home = off["table"].index == _HOME_CELL
    ages = [c for c in off["table"].columns if "_AGE_" in c]
    assert len(ages) == 22
    for column in ages:
        base = column.removesuffix("_ZENSUS100m")
        scaled = _HOME_KEEP * off["batch_cells"].loc[home, base].item()
        assert on["batch_cells"].loc[home, base].item() == pytest.approx(scaled), column
        assert abs(on["table"].loc[home, column].item() - scaled) < 1, column  # integerised within the 1 km square
    # The first step after the region cut, the vocational Kreis targets, counts the private residents too.
    assert on["vocational_step_residents"] == pytest.approx(off["vocational_step_residents"] - _OUTSIDE_PERSONS)
    pd.testing.assert_frame_equal(
        on["batch_cells"].loc[~home, ["M_AGE_40_49_agg", "POP_TOTAL_100m_adj"]],
        off["batch_cells"].loc[~home, ["M_AGE_40_49_agg", "POP_TOTAL_100m_adj"]], check_exact=True)
    # The employed persons keep the sum of the Kreis and move away from the home.
    employed = [c for c in on["batch_cells"].columns if c.startswith("EMPLOYED_")]
    kreis = off["batch_cells"][stage.mid._ARS_COLUMN].str[:5]
    before, after = (run["batch_cells"][employed].sum(axis=1) for run in (off, on))
    np.testing.assert_allclose(after.groupby(kreis).sum(), before.groupby(kreis).sum())
    assert after[home].item() < 0.75 * before[home].item()
    assert (after[~home & (kreis == "03101")] > before[~home & (kreis == "03101")]).all()
    # The household sizes need exactly the private residents: the household controls follow the same cells.
    sizes = [name for name, _, _ in control_spec._TIER1_HH_SIZE_ENTRIES]
    needed = (on["batch_cells"][sizes].to_numpy() @ np.arange(1, 7)).sum()
    assert needed == pytest.approx(on["batch_cells"]["POP_TOTAL_100m_adj"].sum())
    pd.testing.assert_frame_equal(on["swap_cells"], on["batch_cells"], check_exact=True)

    report = on["section"]["report"]
    assert on["section"]["enabled"] is True
    assert report["residents_outside_households"] == pytest.approx(_OUTSIDE_PERSONS)
    assert report["household_sizes"]["aligned"] == 2 and report["household_sizes"]["not_aligned"] == []
    table = pd.read_csv(folders["on"] / csv_name, dtype={"municipality_ars": str})
    assert table["municipality_ars"].tolist() == ["031010000000", "031580000000"]
    for column in ("residents", "residents_outside_households", "private_residents"):
        assert table[column].sum() == pytest.approx(report[column]), column
    assert table["households_moved_to_another_size"].sum() == pytest.approx(
        report["household_sizes"]["households_moved"])

    # The batches of the two runs are never mixed; the payload of a run without the key is the one before it existed.
    assert stage.KEY_PRIVATE_HOUSEHOLDS_ONLY not in off["purge_kwargs"]["household_universes"]
    assert on["purge_kwargs"]["household_universes"] == {
        **off["purge_kwargs"]["household_universes"], stage.KEY_PRIVATE_HOUSEHOLDS_ONLY: True}


@pytest.mark.parametrize("cell_file", [{"with_outside_column": False}, {"outside": 0.0}],
                         ids=["column missing", "column empty"])
def test_execute_refuses_a_cell_file_without_persons_outside_households_before_the_seed_build(
        monkeypatch, tmp_path, cell_file):
    # A file that already holds private residents only must not pass as a run with the switch on.
    _, path = _private_households_cells(tmp_path, **cell_file)

    def must_not_run(*args, **kwargs):
        raise AssertionError("execute() built the seed although the cell file cannot be used")

    with pytest.raises(ValueError) as caught:
        _run_execute_to_the_swap(monkeypatch, tmp_path, path, True, seed_build=must_not_run)
    for named in (str(path), stage.KEY_CELLS, stage.KEY_PRIVATE_HOUSEHOLDS_ONLY, private_households.OUTSIDE_COLUMN,
                  "private residents only"):
        assert named in str(caught.value), named


def test_run_populationsim_batches_passes_the_move_to_run_popsim_mid(monkeypatch, tmp_path):
    captured = {}

    def run_popsim_mid(*args, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(n_rows=0, n_cells=0, n_missing=0)

    monkeypatch.setattr(stage.mid, "run_popsim_mid", run_popsim_mid)
    monkeypatch.setattr(stage, "_batch_settings_yaml", lambda *a, **k: "x: 1\n")
    logging_path = tmp_path / "logging.yaml"
    logging_path.write_text("version: 1\n", encoding="utf-8")
    move = {"household_total_col": "HH_TOTAL", "person_cols": ["M_AGE_0"],
            "threshold_cols": ["M_AGE_0"], "move_persons_max": 20.0,
            "household_less_reports": []}
    stage._run_populationsim_batches(
        _context(_values()), pd.DataFrame(), [], pd.DataFrame(), pd.DataFrame(), pd.DataFrame(),
        tmp_path, "settings.yaml", logging_path, 10, "run_one", 1, None, False, None, None,
        set(), {}, None, household_less_kwargs=move, follow_cols={"control": "source"})
    assert {key: captured[key] for key in move} == move
    assert captured["follow_cols"] == {"control": "source"}


# --- execute: the household swap -------------------------------------------------------------

def _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, *, swap, family="minor_child_1km",
                                         calls=None, margins=False, corrupt=None):
    """Run ``execute`` until the cell attributes are joined; returns what the steps were given.

    ``swap`` is the value of the key, ``None`` leaves the key out. ``swap_households`` is a dummy.
    """
    # The real control table, built before the stubs replace the builder.
    controls_df, _ = stage._build_control_frame(
        "catalog", None, "mid", fixture.CONTROL_TIERS, False, [], fixture.IMPORTANCE_PROFILE,
        fine_teen_age_bands=True, ownership_grid_on=False, family_controls=family)
    calls = [] if calls is None else calls
    cells = pd.DataFrame({"ZENSUS100m": ["a", "b", "c"]}) if margins else None
    seen = _stub_execute_steps(monkeypatch, tmp_path, calls, cells=cells)
    seen["calls"] = calls
    seen["infos"] = {}
    seen["merge_report"] = merge.MergeReport(
        combined=pd.DataFrame({"ZENSUS100m": ["a", "b"], "H_ID": [1, 2]}), n_folders=1, n_loaded=1,
        n_missing=0, missing_folders=[], n_rows=2, n_cells=2)
    seen["swapped"] = seen["merge_report"].combined.assign(ZENSUS100m=["b", "a"])
    monkeypatch.setattr(stage, "_build_control_frame", lambda *a, **k: (controls_df, []))
    if margins:
        monkeypatch.setattr(tool_version, "require_household_margins", lambda *a: None)
        field = control_spec.HH_TOTAL_CENSUS_COLUMN + "_ZENSUS100m"
        target = controls_df.loc[controls_df.control_field == field, "target"].item()
        monkeypatch.setattr(stage, "_read_total_hh_control", lambda path: target)
        data = tmp_path / "work" / "batch_000" / "data"
        data.mkdir(parents=True)
        pd.DataFrame({"ZENSUS100m": ["b", "c", "a"], field: [1, 0, 1]}).to_csv(
            data / "control_totals_ZENSUS100m.csv", index=False)
        pd.DataFrame({"ZENSUS100m": ["a", "b", "c"], "ZENSUS1km": ["s1", "s2", "s1"]}).to_csv(
            data / "geo_cross_walk.csv", index=False)
        output = data.parent / "output"
        output.mkdir(exist_ok=True)
        (output / "integerizer_paths.csv").write_text(
            "row_type,kind,geography,trace_label,outcome,zones,status,rounded_zones\n"
            "outcome,,ZENSUS100m,ZENSUS1km_s1,simultaneous,1,,0\n"
            "call,simul,,ZENSUS1km_s2,,1,FEASIBLE,\n"
            "outcome,,ZENSUS100m,ZENSUS1km_s2,simultaneous,1,,0\n", encoding="utf-8")
        (output / "household_margins.csv").write_text(
            "geography,trace_label,zones,trigger,path,cell_floor_excess,donor_floor_excess,"
            "cell_diff,donor_diff,withdrawn_units,reopened_units,elapsed_s\n"
            "ZENSUS100m,ZENSUS1km_s1,1,floor_excess,ceil,1,1,0,0,1,0,0.007277\n"
            "ZENSUS100m,ZENSUS1km_s2,1,valid,unchanged,0,0,0,0,0,0,0.003\n", encoding="utf-8")
        if corrupt == "before_swap":
            seen["merge_report"].combined["ZENSUS100m"] = "a"
        if corrupt == "after_swap":
            seen["swapped"]["ZENSUS100m"] = "b"

    def batches(*args, **kwargs):
        calls.append("batches")
        seen["batch_settings"] = args[-2]
        return seen["merge_report"]

    def swap_households(*args, **kwargs):
        calls.append("swap")
        seen["swap_args"], seen["swap_kwargs"] = args, kwargs
        if "check_candidate" in kwargs:
            kwargs["check_candidate"](seen["swapped"])
        return seen["swapped"], {"moved": 2}

    def join(merge_report, cells):
        seen["joined"] = merge_report
        raise _Stop

    monkeypatch.setattr(stage, "_run_populationsim_batches", batches)
    monkeypatch.setattr(stage.household_swap, "swap_households", swap_households)
    monkeypatch.setattr(stage.solver_path_gate, "check_solver_paths", lambda *a, **k: (
        pd.DataFrame(), {"conservation_loss_share": 0.0, "not_converged_share": 0.0}))
    monkeypatch.setattr(stage, "_load_inkar_income_scale", lambda context: None)
    monkeypatch.setattr(stage, "_join_cell_attributes_onto_merged_output", join)
    values = _values(**({} if swap is None else {stage.KEY_HOUSEHOLD_SWAP: swap}))
    if margins:
        values[stage.KEY_ENFORCE_HOUSEHOLD_MARGINS] = True
    context = SimpleNamespace(config=_context(values).config, set_info=seen["infos"].__setitem__,
                              path=lambda: str(tmp_path))
    with pytest.raises(_Stop):
        stage.execute(context)
    seen["report_file"] = json.loads(
        (tmp_path / stage.CENSUS_FILTERED_REPORT_FILE).read_text(encoding="utf-8"))
    return seen


def test_execute_skips_the_swap_when_the_key_is_off(monkeypatch, tmp_path):
    seen = _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=False)
    assert "swap" not in seen["calls"]
    assert seen["joined"] is seen["merge_report"]
    assert "household_swap" not in seen["report_file"] and "popsim_household_swap" not in seen["infos"]


def test_execute_swaps_before_the_cell_attributes_are_joined(monkeypatch, tmp_path):
    seen = _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True)
    assert seen["joined"].combined is seen["swapped"]
    assert seen["swap_args"][0] is seen["merge_report"].combined
    assert seen["swap_kwargs"] == {"random_seed": 1, "num_workers": 1}
    assert seen["report_file"]["household_swap"] == seen["infos"]["popsim_household_swap"] == {"moved": 2}
    assert not list(tmp_path.glob("household_counts_*.csv"))


def test_trial_reports_every_integer_control_before_and_after_swap(monkeypatch, tmp_path):
    seen = _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True, margins=True)
    assert seen["infos"]["popsim_household_repairs"] == {
        "parents": 2, "repaired": 1, "floor_excess": 1, "mismatch": 0,
        "withdrawn_units": 1, "reopened_units": 0}
    for settings in (seen["batch_settings"], seen["purge_args"][-3]):
        assert settings["INTEGERIZER_ENFORCE_HOUSEHOLD_MARGINS"] is True
    for phase in ("before_swap", "after_swap"):
        counts = pd.read_csv(tmp_path / f"household_counts_{phase}.csv", index_col="ZENSUS100m")
        assert counts.sort_index().to_dict("list") == {
            "target_h": [1, 1, 0], "actual_h": [1, 1, 0], "difference": [0, 0, 0]}


@pytest.mark.parametrize("replacement", [
    "floor_excess,reopened,1,1,0,0,1,1",
    "valid,unchanged,0,0,0,0,1,0",
    "floor_excess,reopened,1,0,0,0,1,1",
    "valid,unchanged,0,0,0,0,3,0",
    "floor_excess,ceil,2,0,0,0,2,0",
    "floor_excess,ceil,0,2,0,0,2,0",
    "valid,unchanged,0,0,0,0,0,1",
    "mismatch,reopened,0,0,0,0,0,2",
    "valid,reopened,2,0,0,0,2,1",
    "mismatch,unchanged,0,0,0,0,0,0",
    "mismatch,reopened,2,0,0,0,2,1",
    "floor_excess,ceil,2,0,0,0,2,1",
    "floor_excess,reopened,2,0,0,0,1,1",
])
def test_inconsistent_repair_record_cannot_pass(monkeypatch, tmp_path, replacement):
    _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True, margins=True)
    work = tmp_path / "work"
    path = work / "batch_000" / "output" / "household_margins.csv"
    original = path.read_text(encoding="utf-8")
    path.write_text(original.replace("floor_excess,ceil,1,1,0,0,1,0", replacement), encoding="utf-8")
    controls = path.parent.parent / "data" / "control_totals_ZENSUS100m.csv"
    field = pd.read_csv(controls, nrows=0).columns[1]
    with pytest.raises(ValueError, match="Inconsistent household"):
        stage.household_counts.summarize_repairs(work, field)


def test_unchanged_two_cell_result_keeps_all_floors(tmp_path):
    rows = pd.DataFrame([{
        "trace_label": "s1", "zones": 2, "trigger": "valid", "path": "unchanged",
        "cell_floor_excess": 0, "donor_floor_excess": 0, "withdrawn_units": 0, "reopened_units": 0,
    }])
    totals = pd.DataFrame({"sum": [2], "min": [1], "max": [1]}, index=["s1"])
    args = (totals, pd.Series({"s1": "simultaneous"}), tmp_path)
    stage.household_counts._check_repair_paths(rows, *args)
    with pytest.raises(ValueError, match="Inconsistent household"):
        stage.household_counts._check_repair_paths(rows.assign(withdrawn_units=1), *args)


@pytest.mark.parametrize("changed", [
    "sequential", "extra_call", "missing_call", "extra_retry", "missing_retry",
])
def test_inconsistent_solver_evidence(monkeypatch, tmp_path, changed):
    _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True, margins=True)
    work = tmp_path / "work"
    path = work / "batch_000" / "output" / "integerizer_paths.csv"
    original = path.read_text(encoding="utf-8")
    if changed == "sequential":
        original = original.replace("simultaneous", "sequential_no_infeasible_subzones", 1)
    elif changed == "extra_call":
        original += "call,simul,,ZENSUS1km_s1,,1,FEASIBLE,\n"
    elif changed == "missing_retry":
        original = original.replace("ZENSUS1km_s2,simultaneous", "ZENSUS1km_s2,retry_simultaneous")
    elif changed == "extra_retry":
        original += "call,simul,,retry_ZENSUS1km_s1,,1,FEASIBLE,\n"
    else:
        original = original.replace("call,simul,,ZENSUS1km_s2,,1,FEASIBLE,\n", "")
    path.write_text(original, encoding="utf-8")
    controls = path.parent.parent / "data" / "control_totals_ZENSUS100m.csv"
    field = pd.read_csv(controls, nrows=0).columns[1]
    with pytest.raises(ValueError, match="Inconsistent household"):
        stage.household_counts.summarize_repairs(work, field)


@pytest.mark.parametrize("outcome", ["retry_simultaneous", "sequential_retry_failed"])
@pytest.mark.parametrize("backstop", [False, True])
def test_retry_for_two_of_three_zones_keeps_its_parent(tmp_path, outcome, backstop):
    label = "ZENSUS1km_s1"
    success = outcome == "retry_simultaneous"
    paths = pd.DataFrame({"row_type": "call", "kind": "simul",
                          "status": ["INFEASIBLE", "FEASIBLE" if success else "NOT_SOLVED"],
                          "trace_label": [label, "retry_" + label], "zones": [3, 2]})
    rows = pd.DataFrame({"trace_label": [label], "zones": [3], "trigger": ["mismatch"]})
    parents = rows.assign(outcome=outcome, rounded_zones=1)
    occupied = pd.Series("s1", index=["a", "b", "c"])
    singles = pd.DataFrame({"row_type": "call", "kind": "single",
                            "trace_label": label + "_ZENSUS100m_" + occupied.index,
                            "status": ["OPTIMAL", "FEASIBLE", "NOT_SOLVED"]})
    if backstop:
        # A failed backstopped attempt falls through to the ordinary call.
        singles.loc[0, "trace_label"] = "backstopped_" + singles.loc[0, "trace_label"]
        singles.loc[3] = ["call", "single", "backstopped_" + singles.loc[1, "trace_label"], "INFEASIBLE"]
    paths = pd.concat([paths, singles], ignore_index=True)

    def check(calls, outcomes=parents):
        stage.household_counts._check_solver_calls(calls, rows, outcomes, tmp_path, occupied)

    check(paths)
    all_feasible = paths.copy()
    all_feasible.loc[4, "status"] = "OPTIMAL"
    for incomplete in (paths.iloc[:2], paths.drop(index=4), paths.drop(index=3), all_feasible,
                       pd.concat([paths, paths.iloc[[2]]])):
        with pytest.raises(ValueError, match="single"):
            check(incomplete)
    for bad in (None, 0, 2):
        with pytest.raises(ValueError, match="solver retries"):
            check(paths, parents.assign(rounded_zones=bad))
    wrong = paths.copy()
    wrong.loc[1, "status"] = "NOT_SOLVED" if success else "OPTIMAL"
    with pytest.raises(ValueError, match="solver retries"):
        check(wrong)
    paths.loc[1, "zones"] = 3
    with pytest.raises(ValueError, match="solver retries"):
        check(paths)


@pytest.mark.parametrize("route,units,capacity", [("expanded", 0, 1), ("expanded", 0, 2), ("reopened", 1, 1)])
def test_repaired_mismatch_without_excess(monkeypatch, tmp_path, route, units, capacity):
    _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True, margins=True)
    work = tmp_path / "work"
    path = work / "batch_000" / "output" / "household_margins.csv"
    original = path.read_text(encoding="utf-8")
    path.write_text(original.replace("floor_excess,ceil,1,1,0,0,1,0",
                                     f"mismatch,{route},0,0,0,0,0,{units}"), encoding="utf-8")
    with path.with_name("integerizer_paths.csv").open("a", encoding="utf-8") as handle:
        handle.write("call,simul,,ZENSUS1km_s1,,1,FEASIBLE,\n")
    controls = path.parent.parent / "data" / "control_totals_ZENSUS100m.csv"
    field = pd.read_csv(controls, nrows=0).columns[1]
    if route == "expanded" and capacity == 1:
        with pytest.raises(ValueError, match="Inconsistent household"):
            stage.household_counts.summarize_repairs(work, field)
        return
    targets = pd.read_csv(controls)
    targets.loc[targets.ZENSUS100m.eq("a"), field] = capacity
    targets.to_csv(controls, index=False)
    result = stage.household_counts.summarize_repairs(work, field)
    assert result["mismatch"] == 1 and result["reopened_units"] == units


def test_truncated_repair_count_cannot_pass(monkeypatch, tmp_path):
    _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True, margins=True)
    work = tmp_path / "work"
    path = work / "batch_000" / "output" / "household_margins.csv"
    header, repair, valid = path.read_text(encoding="utf-8").splitlines()
    # Keep both parents, but cut the last row in the middle of reopened_units.
    path.write_text("\n".join([header, valid, repair.rsplit(",", 2)[0] + ",1"]), encoding="utf-8")
    controls = path.parent.parent / "data" / "control_totals_ZENSUS100m.csv"
    field = pd.read_csv(controls, nrows=0).columns[1]
    with pytest.raises(ValueError, match="Incomplete household"):
        stage.household_counts.summarize_repairs(work, field)


@pytest.mark.parametrize("both", [False, True])
def test_missing_parent_repair_record_cannot_pass(monkeypatch, tmp_path, both):
    _run_execute_to_the_cell_attributes(monkeypatch, tmp_path, swap=True, margins=True)
    work = tmp_path / "work"
    path = work / "batch_000" / "output" / "household_margins.csv"
    pd.read_csv(path).iloc[1:].to_csv(path, index=False)
    if both:
        paths = path.with_name("integerizer_paths.csv")
        pd.read_csv(paths).iloc[1:].to_csv(paths, index=False)
    controls = path.parent.parent / "data" / "control_totals_ZENSUS100m.csv"
    field = pd.read_csv(controls, nrows=0).columns[1]
    with pytest.raises(ValueError, match="parent outcomes"):
        stage.household_counts.summarize_repairs(work, field)


@pytest.mark.parametrize("phase", ["before_swap", "after_swap"])
def test_trial_stops_on_offsetting_errors_and_keeps_evidence(monkeypatch, tmp_path, phase):
    calls = []
    with pytest.raises(RuntimeError, match=phase):
        _run_execute_to_the_cell_attributes(
            monkeypatch, tmp_path, swap=True, margins=True, corrupt=phase, calls=calls)
    assert ("swap" in calls) == (phase == "after_swap")
    counts = pd.read_csv(tmp_path / f"household_counts_{phase}.csv", index_col="ZENSUS100m")
    assert counts.sort_index().difference.tolist() == (
        [1, -1, 0] if phase == "before_swap" else [-1, 1, 0])


def test_the_swap_key_does_not_change_the_batch_signature(monkeypatch, tmp_path):
    # Otherwise switching the swap on would run PopulationSim again for hours.
    signatures = []
    for swap in (False, True):
        with monkeypatch.context() as patch:
            seen = _run_execute_to_the_cell_attributes(patch, tmp_path, swap=swap)
        signatures.append(repr((seen["purge_args"], seen["purge_kwargs"])))
    assert signatures[0] == signatures[1]


def test_execute_refuses_controls_the_swap_cannot_handle_before_the_seed_build(monkeypatch, tmp_path):
    # The four census family types are 100 m controls that no group of the objective covers.
    calls = []
    with pytest.raises(ValueError, match="Paare_ohneKind"):
        _run_execute_to_the_cell_attributes(
            monkeypatch, tmp_path, swap=True, family="zensus_family5", calls=calls)
    assert calls == ["environment check"]


@pytest.mark.parametrize("swap, source, error_match", [
    (True, "entd", "household_swap.*'entd'"), ("on", "mid", "household_swap must be true or false")])
def test_configure_refuses_a_swap_that_cannot_run(swap, source, error_match):
    # At DAG-build time: in execute the swap is reached only after hours of PopulationSim.
    values = {stage.KEY_HOUSEHOLD_SWAP: swap, stage.KEY_SOURCE: source}
    context = SimpleNamespace(config=lambda key, default=None, **_: values.get(key, default),
                              stage=lambda *a, **k: None)
    with pytest.raises(ValueError, match=error_match):
        stage.configure(context)
