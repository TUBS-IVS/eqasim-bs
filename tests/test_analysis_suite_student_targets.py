"""The analysis suite hands the popsim stage's student targets to the population validation.

The suite validates the run output (``--run-output-dir``), which never holds the stage's
``student_kreis_targets.csv``: the file lies in the synpp working directory. Without it the student
participation fit is skipped and ``education_18plus`` stays in the universe fit although the student
entries replaced it (postmortem prod100_cold_20261205).
"""
import json
import logging

import pytest

from braunschweig.analysis import analysis_suite as AS
from braunschweig.analysis.population_validation import run_population_validation as R
from tests.test_analysis_suite import _execute_context, _install_pop_spy, _write_min_output

_POPSIM = {"braunschweig.population.method": "popsim_mid"}
_STUDENT_FIT = "population_validation.student_fit"
_HEADER = "ars5,control,category,target_share\n"


def _stage_dir(cache, name="braunschweig.popsim.stage__abc.cache", *, with_targets=False):
    stage_dir = cache / name
    stage_dir.mkdir(parents=True)
    if with_targets:
        (stage_dir / R.STUDENT_TARGETS_FILE).write_text(_HEADER, encoding="utf-8")
    return stage_dir


def _run_suite(tmp_path, monkeypatch, report=None, **overrides):
    """Run the suite with the population validation replaced by a spy that returns ``report``."""
    output = tmp_path / "output"
    output.mkdir()
    _write_min_output(output)
    calls = []
    _install_pop_spy(monkeypatch, calls)
    spy = R.run
    monkeypatch.setattr(R, "run", lambda ns: (spy(ns), report)[1])
    AS.execute(_execute_context(output, **overrides))
    summary = json.loads((output / "analysis" / "analysis_suite_summary.json").read_text())
    return calls[0]["argv"], summary, {entry["analysis"]: entry["reason"] for entry in summary["skipped"]}


@pytest.mark.parametrize("student_fit, fit_failed", [([{"ars5": "03101"}], False), (None, True), ([], True)],
                         ids=["fit-computed", "fit-not-computed", "fit-without-rows"])
def test_suite_passes_the_student_targets_of_the_one_popsim_stage_directory(
        tmp_path, monkeypatch, student_fit, fit_failed):
    """The file is passed (the primary path). When the validation then reports no student fit (it
    catches the error itself, e.g. a persons table without P_TAET as in prod100_cold_20261205), the
    suite records the failure instead of listing the whole validation as run without a remark."""
    cache = tmp_path / "cache"
    targets = _stage_dir(cache, with_targets=True) / R.STUDENT_TARGETS_FILE

    argv, summary, skipped = _run_suite(
        tmp_path, monkeypatch,
        report={"student_participation_fit": student_fit, "education_18plus_kept_without_steering": 16},
        analysis_working_directory=str(cache), **_POPSIM)

    assert argv[argv.index("--student-targets") + 1] == str(targets)
    assert "population_validation" in summary["ran"]
    assert _STUDENT_FIT not in skipped
    failed = {entry["analysis"]: entry["error"] for entry in summary["failed"]}
    assert (_STUDENT_FIT in failed) is fit_failed
    if fit_failed:
        assert "16 education_18plus row(s)" in failed[_STUDENT_FIT]


def _stage_without_file(cache):
    _stage_dir(cache)    # a run without a student entry: the stage directory holds no targets file
    # The stage directories are direct children of the working directory; a copied older cache below
    # it belongs to another run and is never searched.
    _stage_dir(cache / "copy_of_an_older_cache", with_targets=True)


def _two_stage_directories(cache):
    _stage_dir(cache, "braunschweig.popsim.stage__old.cache", with_targets=True)    # stale configuration
    _stage_dir(cache, "braunschweig.popsim.stage__new.cache")


@pytest.mark.parametrize("build_cache, method, reason_part", [
    (_stage_without_file, _POPSIM, R.STUDENT_TARGETS_FILE),
    (_two_stage_directories, _POPSIM, "2 popsim stage directories"),
    (None, _POPSIM, "analysis_working_directory"),
    # Student entries exist only in PopulationSim runs: another method has no student fit to skip.
    (None, {}, None),
], ids=["stage-without-file", "two-stage-directories", "no-working-directory", "not-popsim"])
def test_suite_names_the_skipped_student_fit_instead_of_guessing_a_file(
        tmp_path, monkeypatch, caplog, build_cache, method, reason_part):
    overrides = dict(method)
    if build_cache is not None:
        build_cache(tmp_path / "cache")
        overrides["analysis_working_directory"] = str(tmp_path / "cache")

    with caplog.at_level(logging.WARNING):
        argv, summary, skipped = _run_suite(tmp_path, monkeypatch, **overrides)

    assert "--student-targets" not in argv
    assert "population_validation" in summary["ran"]
    if reason_part is None:
        assert _STUDENT_FIT not in skipped
    else:
        assert reason_part in skipped[_STUDENT_FIT]
        assert any(_STUDENT_FIT in record.getMessage() and record.levelno == logging.WARNING
                   for record in caplog.records)
