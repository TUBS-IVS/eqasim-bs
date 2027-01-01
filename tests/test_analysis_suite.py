# tests/test_analysis_suite.py
from __future__ import annotations
import json
import sys
from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.analysis import analysis_suite as AS  # noqa: E402


class FakeConfigurationContext:
    """Stand-in for synpp's ConfigurationContext: ``config(key, default)``
    collects declared options, preferring base-config values over declared
    defaults (mirrors synpp.pipeline.ConfigurationContext.config)."""
    def __init__(self, base_config):
        self._base_config = dict(base_config)
        self.required_config = {}
        self.declared_stages = []

    def config(self, key, *default):
        if key in self._base_config:
            self.required_config[key] = self._base_config[key]
        elif default:
            self.required_config.setdefault(key, default[0])
        elif key not in self.required_config:
            raise KeyError(f"config option '{key}' has no value and no default")
        return self.required_config[key]

    def stage(self, name):
        self.declared_stages.append(name)
        return None


class FakeContext:
    """Stand-in for synpp's ExecuteContext: ``config()`` takes the key ALONE,
    exactly like the real execute context. A stub accepting a default here
    would silently tolerate the two-argument form that crashes at runtime
    (see tests/test_execute_context_config_contract.py and issue #183)."""
    def __init__(self, config, paths=None):
        self._config = dict(config)
        self._paths = dict(paths or {})

    def config(self, key):
        if key not in self._config:
            raise KeyError(f"config option '{key}' is not requested")
        return self._config[key]

    def path(self, name):
        return self._paths[name]


def _base_config(output_path, **overrides):
    cfg = {
        "analysis_suite_enabled": True,
        "output_path": str(output_path),
        "sampling_rate": 0.01,
        "simwrapper_include_matsim": False,
        "braunschweig.population.popsim.work_dir": None,
        "braunschweig.population.method": None,
        "data_path": str(output_path),
        "analysis_working_directory": None,
    }
    cfg.update(overrides)
    return cfg


def _execute_context(output_path, paths=None, **overrides):
    """Build an execute-phase context the way synpp does: run the stage's own
    configure() to resolve declared defaults, then expose the resolved config
    through the strict key-only ExecuteContext stand-in."""
    configuration = FakeConfigurationContext(_base_config(output_path, **overrides))
    AS.configure(configuration)
    return FakeContext(configuration.required_config, paths=paths)


def _write_min_output(tmp_path):
    (tmp_path / "run_persons.csv").write_text("person_id\n1\n")
    return tmp_path


def test_disabled_is_noop(tmp_path):
    ctx = _execute_context(tmp_path, analysis_suite_enabled=False)
    assert AS.execute(ctx) is None
    assert not (tmp_path / "analysis").exists()


def test_malformed_output_raises(tmp_path):
    # enabled but no *_persons.csv in output_path -> hard error
    ctx = _execute_context(tmp_path)
    with pytest.raises(FileNotFoundError):
        AS.execute(ctx)


def _install_pop_spy(monkeypatch, calls, raise_exc=None):
    import braunschweig.analysis.population_validation.run_population_validation as R
    monkeypatch.setattr(R, "_parse_args", lambda argv: {"argv": argv})
    def fake_run(ns):
        calls.append(ns)
        if raise_exc:
            raise raise_exc
    monkeypatch.setattr(R, "run", fake_run)


def test_population_validation_runs_by_default(tmp_path, monkeypatch):
    _write_min_output(tmp_path)
    calls = []
    _install_pop_spy(monkeypatch, calls)
    ctx = _execute_context(tmp_path)
    AS.execute(ctx)
    assert len(calls) == 1
    assert "--run-output-dir" in calls[0]["argv"]
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert "population_validation" in summary["ran"]


def test_population_validation_flag_off(tmp_path, monkeypatch):
    _write_min_output(tmp_path)
    calls = []
    _install_pop_spy(monkeypatch, calls)
    ctx = _execute_context(tmp_path, analysis_population_validation=False)
    AS.execute(ctx)
    assert calls == []
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert any(s["analysis"] == "population_validation" for s in summary["skipped"])


def test_sub_analysis_failure_is_caught(tmp_path, monkeypatch):
    _write_min_output(tmp_path)
    calls = []
    _install_pop_spy(monkeypatch, calls, raise_exc=RuntimeError("boom"))
    ctx = _execute_context(tmp_path)
    result = AS.execute(ctx)  # must NOT raise
    assert result is not None
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert any(f["analysis"] == "population_validation" for f in summary["failed"])


def test_mid_and_household_run_by_default(tmp_path, monkeypatch):
    _write_min_output(tmp_path)
    pop_calls = []
    _install_pop_spy(monkeypatch, pop_calls)
    mid_calls, hh_calls = [], []
    try:
        import braunschweig.analysis.run_mid_validation as MID
        import braunschweig.analysis.run_household_composition as HH
    except Exception as exc:
        pytest.skip(f"optional dep missing for mid/hh imports: {exc}")
    monkeypatch.setattr(MID, "main", lambda argv: mid_calls.append(argv))
    monkeypatch.setattr(HH, "main", lambda argv: hh_calls.append(argv))
    ctx = _execute_context(tmp_path)
    AS.execute(ctx)
    assert len(mid_calls) == 1 and "--output-dir" in mid_calls[0]
    assert "--sim-cache" not in mid_calls[0]        # no MATSim -> no sim cache passed
    assert len(hh_calls) == 1
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert {"mid_validation", "household_composition"} <= set(summary["ran"])


def test_popsim_skipped_when_not_popsim(tmp_path, monkeypatch):
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    IQ = pytest.importorskip("braunschweig.analysis.run_integerizer_quality")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    pv_calls, iq_calls = [], []
    monkeypatch.setattr(PV, "_parse_args", lambda argv: {"argv": argv})
    monkeypatch.setattr(PV, "run", lambda ns: pv_calls.append(ns))
    monkeypatch.setattr(IQ, "main", lambda argv: iq_calls.append(argv))
    ctx = _execute_context(tmp_path)  # method=None -> not popsim
    AS.execute(ctx)
    assert pv_calls == [] and iq_calls == []
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    reasons = {s["analysis"]: s["reason"] for s in summary["skipped"]}
    assert reasons["popsim_validation"] == "not a popsim run"


def test_popsim_and_integerizer_run_when_ready(tmp_path, monkeypatch):
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    IQ = pytest.importorskip("braunschweig.analysis.run_integerizer_quality")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    work = tmp_path / "work"; work.mkdir()
    pv_calls, iq_calls = [], []
    monkeypatch.setattr(PV, "_parse_args", lambda argv: {"argv": argv})
    monkeypatch.setattr(PV, "run", lambda ns: pv_calls.append(ns))
    monkeypatch.setattr(IQ, "main", lambda argv: iq_calls.append(argv))
    ctx = _execute_context(
        tmp_path,
        **{"braunschweig.population.method": "popsim_mid",
           "braunschweig.population.popsim.work_dir": str(work),
           "data_path": str(tmp_path)})
    AS.execute(ctx)
    assert len(pv_calls) == 1
    assert len(iq_calls) == 1 and "--work-dir" in iq_calls[0]


def test_control_validation_uses_the_grids_and_county_targets_selected_for_synthesis(tmp_path, monkeypatch):
    validation = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    seen = []
    monkeypatch.setattr(validation, "run", lambda ns: seen.append(
        (ns.cells_100m, ns.cells_1km, ns.kreis_controls_dir)))
    small, large = tmp_path / "private.parquet", tmp_path / "families.parquet"
    ctx = _execute_context(tmp_path, **{AS.KEY_METHOD: "popsim_mid",
                                       AS.KEY_KREIS_CONTROLS: str(tmp_path / "county"),
                                       AS.KEY_CELLS_100M: str(small), AS.KEY_CELLS_1KM: str(large)})
    AS.execute(ctx)
    assert seen == [(small, large, tmp_path / "county")]


@pytest.mark.parametrize("to_households, expected", [(True, "households"), (False, "dwellings")])
def test_popsim_validation_receives_the_runs_building_type_basis(
        tmp_path, monkeypatch, to_households, expected):
    """The run's building_type_targets_to_households key reaches the validation as its basis.

    Defect caught: an in-pipeline run with the key off validated building_type against the
    household basis, because the suite never passed the basis on.
    """
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    work = tmp_path / "work"; work.mkdir()
    seen = []
    monkeypatch.setattr(PV, "run", lambda ns: seen.append(ns.building_type_target_basis))
    ctx = _execute_context(
        tmp_path,
        **{"braunschweig.population.method": "popsim_mid",
           "braunschweig.population.popsim.work_dir": str(work),
           "braunschweig.population.popsim.building_type_targets_to_households": to_households})
    AS.execute(ctx)
    assert seen == [expected]


@pytest.mark.parametrize("limited, threshold, family", [
    (False, 10.0, "zensus_family5"), (True, 25.0, "minor_child_1km")])
def test_popsim_validation_receives_the_runs_tenure_limit(
        tmp_path, monkeypatch, limited, threshold, family):
    """The run's tenure-limit keys (#657), family_controls (#659) and sampling_rate (#864) reach the validation.

    Defect caught: a run with the owner limit on would be validated against the unlimited
    owner targets, which PopulationSim was never fitted to; likewise a run with the minor-child
    family controls against the census family-type controls, and a sampled run against the
    household numbers of whole cells.
    """
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    work = tmp_path / "work"; work.mkdir()
    seen = []
    monkeypatch.setattr(
        PV, "run",
        lambda ns: seen.append((ns.tenure_owner_limited_to_dwellings,
                                ns.tenure_min_households_outside, ns.family_controls, ns.sampling_rate)))
    ctx = _execute_context(
        tmp_path,
        **{"braunschweig.population.method": "popsim_mid",
           "braunschweig.population.popsim.work_dir": str(work),
           "braunschweig.population.popsim.tenure_owner_limited_to_dwellings": limited,
           "braunschweig.population.popsim.tenure_min_households_outside_dwellings": threshold,
           "braunschweig.population.popsim.family_controls": family, "sampling_rate": 0.25})
    AS.execute(ctx)
    assert seen == [(limited, threshold, family, 0.25)]
    # Called by hand without the option, the CLI follows the production value (limit off, ADR-0293).
    assert PV._parse_args(["--sim-cache", "x"]).tenure_owner_limited_to_dwellings is False
    assert PV._parse_args(["--sim-cache", "x", "--tenure-owner-limited-to-dwellings"]
                          ).tenure_owner_limited_to_dwellings is True
    assert PV._parse_args(["--sim-cache", "x"]).family_controls == "minor_child_1km"
    # the hand-run defaults are the production control definitions (ADR-0309)
    ns = PV._parse_args(["--sim-cache", "x"])
    assert (ns.building_type_target_basis, ns.vocational_from_15, ns.lone_parent_further_adult_share) == (
        "surroundings", True, 0.27)
    IQ = pytest.importorskip("braunschweig.analysis.run_integerizer_quality")
    assert IQ._parse(["--work-dir", "w", "--output-dir", "o"]).building_type_control == "surroundings"


def test_dashboard_and_education_skip_without_inputs(tmp_path, monkeypatch):
    DASH = pytest.importorskip("braunschweig.analysis.dashboard.build_dashboard")
    EDU = pytest.importorskip("braunschweig.analysis.run_education_validation")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    dash_calls, edu_calls = [], []
    monkeypatch.setattr(DASH, "main", lambda: dash_calls.append(list(sys.argv)))
    monkeypatch.setattr(EDU, "main", lambda argv: edu_calls.append(argv))
    ctx = _execute_context(tmp_path)  # no matsim, no working dir
    AS.execute(ctx)
    assert dash_calls == [] and edu_calls == []
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    reasons = {s["analysis"]: s["reason"] for s in summary["skipped"]}
    assert "simwrapper_include_matsim" in reasons["dashboard"]
    assert "working_directory" in reasons["education_validation"]


def _write_matsim_archive(output_path):
    """Stage a minimal <output_path>/matsim_output archive the way matsim.output
    leaves it (the stage asserts output_events.xml.gz exists after archiving)."""
    archive = output_path / "matsim_output"
    archive.mkdir()
    (archive / "output_events.xml.gz").write_bytes(b"")
    return archive


def test_configure_never_declares_matsim_run_stage(tmp_path):
    """Issue #354: the suite consumed matsim.simulation.run ONLY to resolve a
    directory; the stage edge forced analysis-only invocations to recompute the
    whole simulation chain. The dependency must stay gone even when
    simwrapper_include_matsim is True."""
    configuration = FakeConfigurationContext(
        _base_config(tmp_path, simwrapper_include_matsim=True))
    AS.configure(configuration)
    assert "matsim.simulation.run" not in configuration.declared_stages
    assert "synthesis.output" in configuration.declared_stages


def test_dashboard_and_mid_validation_read_the_matsim_archive(tmp_path, monkeypatch):
    """With simwrapper_include_matsim=True the sim outputs are resolved from the
    <output_path>/matsim_output archive (config-derived), NOT from
    context.path("matsim.simulation.run") -- paths stays empty on purpose. Both
    consumers receive the archive as --sim-cache (the stubs also keep the test from
    writing real run records into the repository's dashboard/runs/)."""
    MID = pytest.importorskip("braunschweig.analysis.run_mid_validation")
    DASH = pytest.importorskip("braunschweig.analysis.dashboard.build_dashboard")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    archive = _write_matsim_archive(tmp_path)
    mid_calls, dash_calls = [], []
    monkeypatch.setattr(MID, "main", lambda argv: mid_calls.append(argv))
    monkeypatch.setattr(DASH, "main", lambda: dash_calls.append(list(sys.argv)))
    ctx = _execute_context(tmp_path, simwrapper_include_matsim=True)
    AS.execute(ctx)
    assert len(mid_calls) == 1 and len(dash_calls) == 1
    for argv in (mid_calls[0], dash_calls[0]):
        assert argv[argv.index("--sim-cache") + 1] == str(archive)
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert "mid_validation.modal_split" not in {s["analysis"] for s in summary["skipped"]}


def test_matsim_panels_skip_loudly_when_archive_missing(tmp_path, monkeypatch):
    """simwrapper_include_matsim=True but no archive on disk: the MATSim panels
    must SKIP with a named reason (no silent fallback, no re-run, no failure)."""
    DASH = pytest.importorskip("braunschweig.analysis.dashboard.build_dashboard")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    dash_calls = []
    monkeypatch.setattr(DASH, "main", lambda: dash_calls.append(list(sys.argv)))
    ctx = _execute_context(tmp_path, simwrapper_include_matsim=True)
    result = AS.execute(ctx)  # must not raise, must not touch context.path
    assert result is not None
    assert dash_calls == []
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    reasons = {s["analysis"]: s["reason"] for s in summary["skipped"]}
    assert "no MATSim output archive" in reasons["dashboard"]
    # mid_validation itself runs without --sim-cache, but its modal-split block (MiD P12_1 commute
    # comparison) cannot: that part is a named skip too, never only an INFO line (finding C4).
    assert "no MATSim output archive" in reasons["mid_validation.modal_split"]


def _home_stage_alias():
    """The stage the production config aliases the home stage to (the PopulationSim home_cell stage)."""
    from braunschweig.analysis.synpp_cache import production_aliases
    return production_aliases()["synthesis.population.spatial.home.locations"]


@pytest.mark.parametrize("home_pickle_stage", ["synthesis.population.spatial.home.locations", "alias"])
def test_education_runs_when_working_dir_set(tmp_path, monkeypatch, home_pickle_stage):
    # Regression (postmortem prod100_cold_20261205): a PopulationSim run caches the home stage under its
    # alias braunschweig.synthesis.locations.home_cell, and the gate looked for the eqasim name only, so the
    # education validation was skipped on every such run.
    EDU = pytest.importorskip("braunschweig.analysis.run_education_validation")
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    wd = tmp_path / "cache"; wd.mkdir()
    home_stage = _home_stage_alias() if home_pickle_stage == "alias" else home_pickle_stage
    # education loads these cached synpp stage pickles; stage them so it is "ready".
    for _s in ("braunschweig.synthesis.locations.education_gravity",
               "braunschweig.data.schools.facilities",
               home_stage):
        (wd / f"{_s}__deadbeef.p").write_bytes(b"")
    edu_calls = []
    monkeypatch.setattr(EDU, "main", lambda argv: edu_calls.append(argv))
    ctx = _execute_context(tmp_path, analysis_working_directory=str(wd))
    AS.execute(ctx)
    assert len(edu_calls) == 1
    assert "--working-directory" in edu_calls[0]
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert "education_validation" in summary["ran"]


@pytest.mark.parametrize("home_pickles, expected_reason", [
    (None, "no cached pickle"),  # exists but carries no stage pickles
    # The postmortem situation before the fix, seen from the loader: assignment and schools cached, the
    # home stage under neither its eqasim name nor its alias.
    ((), "no cached pickle for 'synthesis.population.spatial.home.locations' or its alias"),
    # Pickles under both the eqasim name and its alias: runs of different configs share the cache, and
    # which home table belongs to the education assignment cannot be decided, so it skips, never guesses.
    (("synthesis.population.spatial.home.locations", "alias"), "holds pickles for both"),
])
def test_education_skips_when_cache_incomplete(tmp_path, monkeypatch, home_pickles, expected_reason):
    pytest.importorskip("braunschweig.analysis.run_education_validation")
    import braunschweig.analysis.run_education_validation as EDU
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    wd = tmp_path / "cache"; wd.mkdir()
    if home_pickles is not None:
        for _s in ("braunschweig.synthesis.locations.education_gravity",
                   "braunschweig.data.schools.facilities"):
            (wd / f"{_s}__deadbeef.p").write_bytes(b"")
        for _s in home_pickles:
            (wd / f"{_home_stage_alias() if _s == 'alias' else _s}__deadbeef.p").write_bytes(b"")
    edu_calls = []
    monkeypatch.setattr(EDU, "main", lambda argv: edu_calls.append(argv))
    ctx = _execute_context(tmp_path, analysis_working_directory=str(wd))
    AS.execute(ctx)
    assert edu_calls == []  # skipped, not run (and not a red failure)
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert not any(f["analysis"] == "education_validation" for f in summary["failed"])
    reasons = {s["analysis"]: s["reason"] for s in summary["skipped"]}
    assert "cache not usable" in reasons["education_validation"]
    assert expected_reason in reasons["education_validation"]


def test_an_education_gate_error_is_a_failed_entry_and_the_suite_runs_on(tmp_path, monkeypatch):
    # The gate reads configs/base_bs.yml for the aliases; an unreadable config is a code or config error,
    # not a missing input: it must be recorded as FAILED (not a skip) and must not abort the suite.
    import braunschweig.analysis.synpp_cache as SC
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    wd = tmp_path / "cache"; wd.mkdir()
    monkeypatch.setattr(SC, "PRODUCTION_CONFIG_PATH", tmp_path / "missing_config.yml")
    ctx = _execute_context(tmp_path, analysis_working_directory=str(wd))
    assert AS.execute(ctx) is not None
    summary = json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())
    assert not any(s["analysis"] == "education_validation" for s in summary["skipped"])
    errors = {f["analysis"]: f["error"] for f in summary["failed"]}
    assert "education_validation" in errors
    assert "missing_config.yml" in errors["education_validation"]


_PARTIAL_COVERAGE = {
    "measured": 10, "expected": 11, "share": 10 / 11,
    "not_measured": [{"control": "tenure", "reason": "missing column(s): housing_tenure"}],
}
_FULL_COVERAGE = {"measured": 11, "expected": 11, "share": 1.0, "not_measured": []}


def _run_both_validations(tmp_path, monkeypatch, pop_report, popsim_report):
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    _write_min_output(tmp_path)
    import braunschweig.analysis.population_validation.run_population_validation as R
    monkeypatch.setattr(R, "_parse_args", lambda argv: {"argv": argv})
    monkeypatch.setattr(R, "run", lambda ns: pop_report)
    monkeypatch.setattr(PV, "_parse_args", lambda argv: {"argv": argv})
    monkeypatch.setattr(PV, "run", lambda ns: popsim_report)
    ctx = _execute_context(tmp_path, **{"braunschweig.population.method": "popsim_mid"})
    AS.execute(ctx)
    return json.loads((tmp_path / "analysis" / "analysis_suite_summary.json").read_text())


def test_suite_names_controls_that_were_not_measured(tmp_path, monkeypatch):
    report = {"control_coverage": _PARTIAL_COVERAGE}
    summary = _run_both_validations(tmp_path, monkeypatch, report, report)
    failed = {f["analysis"]: f["error"] for f in summary["failed"]}
    skipped = {s["analysis"]: s["reason"] for s in summary["skipped"]}
    for text in (failed["popsim_validation.controls"], skipped["population_validation.controls"]):
        assert "1 of 11" in text and "tenure" in text and "missing column(s): housing_tenure" in text
    assert {"population_validation", "popsim_validation"} <= set(summary["ran"])


@pytest.mark.parametrize("report", [{"control_coverage": _FULL_COVERAGE}, None, {}])
def test_suite_adds_no_control_entry_without_a_gap(tmp_path, monkeypatch, report):
    summary = _run_both_validations(tmp_path, monkeypatch, report, report)
    names = [e["analysis"] for e in summary["failed"] + summary["skipped"]]
    assert not [n for n in names if n.endswith(".controls")]


@pytest.mark.parametrize("coverage", [
    {"measured": 11, "expected": 11, "share": 1.0, "not_measured": [],
     "empty_values": [{"control": "employed", "persons": 1, "share": 0.2}]},
    {**_PARTIAL_COVERAGE, "empty_values": [{"control": "employed", "persons": 1, "share": 0.2}]},
])
def test_suite_names_controls_measured_with_empty_values(tmp_path, monkeypatch, coverage):
    report = {"control_coverage": coverage}
    summary = _run_both_validations(tmp_path, monkeypatch, report, report)
    failed = {f["analysis"]: f["error"] for f in summary["failed"]}
    skipped = {s["analysis"]: s["reason"] for s in summary["skipped"]}
    for text in (failed["popsim_validation.controls"], skipped["population_validation.controls"]):
        assert "employed" in text and "1 persons, 20.0 %" in text


def test_suite_adds_no_control_entry_for_an_empty_list_of_empty_values(tmp_path, monkeypatch):
    report = {"control_coverage": {**_FULL_COVERAGE, "empty_values": []}}
    summary = _run_both_validations(tmp_path, monkeypatch, report, report)
    names = [e["analysis"] for e in summary["failed"] + summary["skipped"]]
    assert not [n for n in names if n.endswith(".controls")]


def test_suite_lists_a_control_with_empty_values_only_where_it_was_measured(tmp_path, monkeypatch):
    # household_type has no rows (all hh_type5 empty): it is named as not measured, not as measured with empty values.
    coverage = {
        "measured": 10, "expected": 11, "share": 10 / 11,
        "not_measured": [{"control": "household_type", "reason": "no usable realised values"}],
        "empty_values": [{"control": "household_type", "persons": 5, "share": 1.0},
                         {"control": "employed", "persons": 1, "share": 0.2}],
        "empty_values_not_checked": []}
    report = {"control_coverage": coverage}
    summary = _run_both_validations(tmp_path, monkeypatch, report, report)
    text = {f["analysis"]: f["error"] for f in summary["failed"]}["popsim_validation.controls"]
    assert "controls measured with empty values: employed (1 persons, 20.0 %)" in text
    assert text.count("household_type") == 1


def test_suite_adds_no_control_entry_when_empty_values_were_only_not_checked(tmp_path, monkeypatch):
    report = {"control_coverage": {**_FULL_COVERAGE, "empty_values": [], "empty_values_not_checked": ["tenure"]}}
    summary = _run_both_validations(tmp_path, monkeypatch, report, report)
    names = [e["analysis"] for e in summary["failed"] + summary["skipped"]]
    assert not [n for n in names if n.endswith(".controls")]


@pytest.mark.parametrize("control, vocational, share", [
    ("own_dwelling", False, 0.0), ("surroundings", False, 0.0), ("own_dwelling", True, 0.0),
    ("own_dwelling", False, 0.27)])
def test_popsim_analyses_receive_the_runs_control_definitions(tmp_path, monkeypatch, control, vocational, share):
    """The three definition switches of #927 reach the validation and the cell errors exactly as the run set them."""
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    IQ = pytest.importorskip("braunschweig.analysis.run_integerizer_quality")
    from braunschweig.popsim.stage import config_keys

    assert (AS.KEY_BUILDING_TYPE_CONTROL, AS.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE,
            AS.KEY_LONE_PARENT_FURTHER_ADULT_SHARE) == (
        config_keys.KEY_BUILDING_TYPE_CONTROL, config_keys.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE,
        config_keys.KEY_LONE_PARENT_FURTHER_ADULT_SHARE)
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    work = tmp_path / "work"; work.mkdir()
    seen, iq_calls = [], []
    monkeypatch.setattr(PV, "run", lambda ns: seen.append(
        (ns.building_type_target_basis, ns.vocational_from_15, ns.lone_parent_further_adult_share)))
    monkeypatch.setattr(IQ, "main", lambda argv: iq_calls.append(IQ._parse(argv)))
    ctx = _execute_context(tmp_path, **{
        AS.KEY_METHOD: "popsim_mid", AS.KEY_WORK_DIR: str(work),
        AS.KEY_BUILDING_TYPE_CONTROL: control, AS.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE: vocational,
        AS.KEY_LONE_PARENT_FURTHER_ADULT_SHARE: share})
    AS.execute(ctx)
    basis = "surroundings" if control == "surroundings" else "households"
    assert seen == [(basis, vocational, share)]
    assert [ns.building_type_control for ns in iq_calls] == [control]


@pytest.mark.parametrize("private", [False, True])
def test_popsim_validation_receives_the_runs_private_households_switch(tmp_path, monkeypatch, private):
    """A run fitted to private residents only must not be validated against all residents (#938)."""
    PV = pytest.importorskip("braunschweig.analysis.popsim_validation.run_popsim_control_validation")
    from braunschweig.popsim.stage import config_keys

    assert AS.KEY_PRIVATE_HOUSEHOLDS_ONLY == config_keys.KEY_PRIVATE_HOUSEHOLDS_ONLY
    _write_min_output(tmp_path)
    _install_pop_spy(monkeypatch, [])
    seen = []
    monkeypatch.setattr(PV, "run", lambda ns: seen.append(ns.private_households_only))
    overrides = {AS.KEY_METHOD: "popsim_mid"}
    if private:
        overrides[AS.KEY_PRIVATE_HOUSEHOLDS_ONLY] = True
    AS.execute(_execute_context(tmp_path, **overrides))
    assert seen == [private]
    # By hand the validation scores a production run, so its default is the production value (ADR-0312).
    assert PV._parse_args(["--sim-cache", "x"]).private_households_only is True
    assert PV._parse_args(["--sim-cache", "x", "--no-private-households-only"]).private_households_only is False
