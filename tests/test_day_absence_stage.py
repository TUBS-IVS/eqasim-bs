"""Tests for the day-absence synpp stage (issue #370, Task 3).

Driven through the same stub-context pattern as ``tests/test_commute_day_stages.py``
(``_ConfigureRecorder`` with synpp's two-argument ``config(name, default)``, ``_StubContext`` with
the real SINGLE-argument ``config(name)`` that refuses anything ``configure`` did not declare), so a
stage reading an undeclared key or stage fails here rather than first on the run server.

The ON path reads the COMMITTED SrV reference tables under ``eqasim-data/data/braunschweig/srv/``
(the same tables ``braunschweig.synthesis.day_absence.absence`` is already tested against in
``tests/test_day_absence.py``); the OFF path must read no file at all, which is asserted by pointing
``data_path`` at an empty ``tmp_path``.
"""
from __future__ import annotations

import hashlib
import json
import os

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import srv_absence_employment as E
from braunschweig.data.education import student_flows_inputs as SFI
from braunschweig.popsim import attributes as popsim_attributes
from braunschweig.synthesis.day_absence import absence as D
from braunschweig.synthesis.day_absence import absence_stage as S
from braunschweig.synthesis.day_absence import cells as C

REPO = __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__)))
DATA_PATH = __import__("os").path.join(REPO, "eqasim-data", "data")


class _ConfigureRecorder:
    """Records what ``configure`` declares, with synpp's two-argument config() signature.

    ``config()`` also RETURNS the effective value, because ``configure`` may branch on an option
    it just declared (``context.config(key, default)`` followed by ``if context.config(key):``,
    the conditional-declaration pattern of ``braunschweig.matsim.scenario.population`` that the
    escort-protection input of this stage reuses, issue #425). The declared default is remembered
    on the first call and an override from ``config`` wins, exactly as synpp's
    ``ConfigurationContext`` behaves; a recorder returning ``None`` would make every such branch
    look disabled.
    """

    def __init__(self, config=None):
        self.stages, self.config_keys, self._config = [], {}, config or {}
    def stage(self, name, **_kwargs): self.stages.append(name)
    def config(self, name, default=None):
        if name not in self.config_keys:
            self.config_keys[name] = default
        return self._config.get(name, self.config_keys[name])


class _StubContext:
    """synpp's ExecuteContext contract: ``stage(name)``, SINGLE-arg ``config(name)``.

    Both accessors fail loudly on anything ``configure`` did not declare, so a stage that reads an
    undeclared key or stage cannot pass the way a permissive stub would.
    """

    def __init__(self, declared, stages=None, config=None):
        self._declared, self._stages, self._config = declared, stages or {}, config or {}
    def stage(self, name):
        assert name in self._declared.stages, f"stage {name!r} not declared"
        return self._stages[name]
    def config(self, name):
        assert name in self._declared.config_keys, f"config {name!r} not declared"
        return self._config[name]


def _context(stages, config):
    # configure sees the SAME values execute will read, so a conditionally declared input is
    # declared exactly when execute is going to ask for it.
    recorder = _ConfigureRecorder(config=config); S.configure(recorder)
    return _StubContext(recorder, stages=stages, config=config)


def _enriched():
    return pd.DataFrame({"person_id": range(6), "household_id": [1, 2, 2, 3, 3, 3], "age": [70, 30, 32, 40, 38, 8]})


def _config(**overrides):
    base = {"random_seed": 1234, "data_path": DATA_PATH, S.KEY_ENABLED: True,
            S.KEY_HOUSEHOLD_STAGE: True, S.KEY_MAX_BAND_DEVIATION_PP: 1.0,
            S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE: S.DEFAULT_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE,
            S.KEY_ESCORT_PROTECTION: S.DEFAULT_ESCORT_PROTECTION,
            # The tests above the "student cells" section pin the band draw and its two gates; the
            # cells path shares the gates and is tested in that section and in test_day_absence_cells.py.
            S.KEY_STUDENT_CELLS: False,
            # Issue #419: the employment cells are passed OFF explicitly; their own tests switch them on.
            S.KEY_EMPLOYMENT_CELLS: False,
            # The joint far-commuter accounting of test state F is declared on every path; off here.
            S.KEY_JOINT: False,
            # Declared with the joint accounting only (#357).
            S.KEY_FAR_NO_TRAVEL: False}
    base.update(overrides); return base


def _cells_config(**overrides):
    """The production path: student cells on, with the default home areas."""
    return _config(**{S.KEY_STUDENT_CELLS: True, SFI.KEY_HOME_AREA_KREISE: SFI.default_home_area_kreise(),
                      S.KEY_MAX_UNREADABLE_P_TAET_SHARE: S.DEFAULT_MAX_UNREADABLE_P_TAET_SHARE, **overrides})


def _trips(rows):
    """Minimal pre-assignment trips frame: the three columns escort duty is read from."""
    return pd.DataFrame(rows, columns=["person_id", "following_purpose", "preceding_purpose"])


def _certain_reference():
    """Band rate 1.0 everywhere, household stage 0.0: every ELIGIBLE person is drawn
    absent_individual with certainty (a random_sample draw is always < 1.0), so who ends up
    present is decided by the eligibility gates alone -- deterministic, no sampling."""
    return D.AbsenceReference(
        p_absent_by_band={band: 1.0 for band in D.AGE_BAND_LABELS},
        p_all_absent_by_size={k: 0.0 for k in range(1, 6)},
        p_absent_person_by_size={k: float("nan") for k in range(1, 6)})


_BAND_PATH_KEYS = {"random_seed", "data_path", S.KEY_ENABLED, S.KEY_HOUSEHOLD_STAGE, S.KEY_MAX_BAND_DEVIATION_PP,
                   S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE, S.KEY_ESCORT_PROTECTION, S.KEY_JOINT}


@pytest.mark.parametrize("config, stages, extra_keys", [
    ({}, ["synthesis.population.enriched", "synthesis.population.spatial.home.zones"],
     {S.KEY_STUDENT_CELLS, SFI.KEY_HOME_AREA_KREISE, S.KEY_MAX_UNREADABLE_P_TAET_SHARE, S.KEY_EMPLOYMENT_CELLS,
      S.KEY_MAX_UNKNOWN_EMPLOYMENT_SHARE}),
    ({S.KEY_EMPLOYMENT_CELLS: False}, ["synthesis.population.enriched", "synthesis.population.spatial.home.zones"],
     {S.KEY_STUDENT_CELLS, SFI.KEY_HOME_AREA_KREISE, S.KEY_MAX_UNREADABLE_P_TAET_SHARE, S.KEY_EMPLOYMENT_CELLS}),
    ({S.KEY_STUDENT_CELLS: False}, ["synthesis.population.enriched"], {S.KEY_STUDENT_CELLS, S.KEY_EMPLOYMENT_CELLS}),
    ({S.KEY_ENABLED: False}, ["synthesis.population.enriched"], {S.KEY_STUDENT_CELLS, S.KEY_EMPLOYMENT_CELLS}),
], ids=["cells_default_on", "employment_cells_off", "cells_off", "day_absence_off"])
def test_configure_declares_exactly_the_documented_inputs(config, stages, extra_keys):
    """The home zones and the home-area key are inputs of the cells path only (one new DAG edge);
    the OFF path keeps the inputs it had before plus the switch itself."""
    recorder = _ConfigureRecorder(config=config); S.configure(recorder)
    assert recorder.stages == stages
    assert set(recorder.config_keys) == _BAND_PATH_KEYS | extra_keys
    assert recorder.config_keys[S.KEY_STUDENT_CELLS] is True
    assert recorder.config_keys[S.KEY_EMPLOYMENT_CELLS] is True   # house rule: new features default ON


def test_configure_declares_the_individual_stage_min_household_size_default():
    recorder = _ConfigureRecorder(); S.configure(recorder)
    assert recorder.config_keys[S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE] == 2
    assert S.DEFAULT_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE == 2


def _cells_population():
    """Six households in three home areas (Braunschweig, surrounding, Wolfsburg): students, other
    adults and a child, with the activity code of the popsim_mid pipeline."""
    persons = pd.DataFrame({"person_id": range(10), "household_id": [1, 1, 2, 3, 3, 3, 4, 5, 6, 7],
                            "age": [21, 23, 45, 40, 24, 8, 26, 70, 19, 52],
                            "P_TAET": [10, 1, 1, 1, 10, 7, 10, 1, 10, 99]})
    home_zones = pd.DataFrame({"household_id": [1, 2, 3, 4, 5, 6, 7],
                               "departement_id": ["03101", "03101", "03151", "03103", "03103", "03103", "03102"]})
    # Person 9 answered no activity (99): an adult of unknown status, in its band at the all-person rate.
    expected_cells = ["student:braunschweig", "adult:18-29", "adult:45-64", "adult:30-44", "student:surrounding",
                      "6-17", "student:wolfsburg", "adult:65-74", "student:wolfsburg", "45-64"]
    return persons, home_zones, expected_cells


def _cells_stages(persons, home_zones):
    return {"synthesis.population.enriched": persons, "synthesis.population.spatial.home.zones": home_zones}


def test_cells_path_draws_each_person_in_its_cell_and_reports_every_cell(caplog):
    persons, home_zones, expected_cells = _cells_population()
    with caplog.at_level("INFO", logger=S.logger.name):
        out = S.execute(_context(_cells_stages(persons, home_zones), _cells_config()))
    absence, diagnostics = out["absence"], out["diagnostics"]
    assert list(absence.columns) == list(D.CELL_ABSENCE_COLUMNS) and len(absence) == 10
    assert absence.set_index("person_id")[D.CELL_COLUMN].sort_index().tolist() == expected_cells
    off = S.execute(_context({"synthesis.population.enriched": persons}, _config(**{S.KEY_ENABLED: False})))
    assert absence[list(D.ABSENCE_COLUMNS)].dtypes.equals(off["absence"].dtypes)
    rates = C.load_cell_reference(os.path.join(DATA_PATH, *S.SRV_SUBDIR),
                                  SFI.area_by_kreis(SFI.default_home_area_kreise(), SFI.ZGB_KREISE))
    assert {cell: entry["reference_rate"] for cell, entry in diagnostics["by_cell"].items()} == rates
    assert diagnostics["student_cells"] is True and diagnostics["enabled"] is True
    assert (diagnostics["n_adults"], diagnostics["n_adults_unreadable_p_taet"]) == (9, 1)
    assert diagnostics["share_adults_unreadable_p_taet"] == pytest.approx(1 / 9)
    assert set(diagnostics["by_band"]) == set(D.AGE_BAND_LABELS)
    for cell in rates:   # one line per cell: the rate reached against the SrV rate, with the residual drawn
        residual = diagnostics["by_cell"][cell]["residual_p"]
        assert 0.0 <= residual <= 1.0, cell
        assert any(f"cell {cell}:" in message and "reference" in message and f"residual_p={residual:.6f}" in message
                   for message in caplog.messages), cell


def test_off_path_marks_everyone_present_without_reading_any_file(tmp_path):
    out = S.execute(_context({"synthesis.population.enriched": _enriched()},
                             _config(**{S.KEY_ENABLED: False, "data_path": str(tmp_path)})))
    assert (out["absence"]["day_absence_state"] == D.STATE_PRESENT).all()
    assert (out["absence"]["reason"] == D.REASON_DISABLED).all()
    assert out["diagnostics"] == {"enabled": False}


class _ValidateContext:
    """synpp's validate() context: single-argument ``config(name)`` only."""

    def __init__(self, config):
        self._config = config
    def config(self, name):
        return self._config[name]


_BAND_TOKEN_MODULES = {"braunschweig.synthesis.day_absence.absence", "braunschweig.calibration.srv_absence",
                       "braunschweig.synthesis.escort_duty", "braunschweig.calibration.srv_distance_targets",
                       "braunschweig.calibration.srv_plan_structure", "braunschweig.gravity.friction"}


def test_validate_token_covers_every_srv_table_read_and_the_cells_helpers_only_with_the_cells_on(tmp_path):
    """Day absence off: the module token of the code before the switch and nothing else (no file is
    read). Cells off: the same modules plus the digests of the two band-draw tables. Cells on: the
    cells helpers and the digests of the band tables and the two student tables; a missing table stops
    the run at DAG time on either path."""
    off = S.validate(_ValidateContext(_config(**{S.KEY_ENABLED: False, S.KEY_STUDENT_CELLS: True})))
    assert off["format"] == 2 and set(off["modules"]) == _BAND_TOKEN_MODULES
    band = S.validate(_ValidateContext(_config()))
    assert set(band["helpers"]["modules"]) == _BAND_TOKEN_MODULES
    assert set(band["srv_files"]) == {D.ABSENCE_BY_AGE_TABLE, D.ABSENCE_HOUSEHOLD_TABLE}
    token = S.validate(_ValidateContext(_cells_config()))
    assert set(token["helpers"]["modules"]) == _BAND_TOKEN_MODULES | {
        "braunschweig.synthesis.day_absence.cells", "braunschweig.data.education.student_flows_inputs",
        "braunschweig.data.csv_header"}
    assert set(token["srv_files"]) == {D.ABSENCE_BY_AGE_TABLE, D.ABSENCE_HOUSEHOLD_TABLE, SFI.PARAMETERS_TABLE,
                                       SFI.PARAMETERS_BY_AREA_TABLE}
    srv = tmp_path.joinpath(*S.SRV_SUBDIR)
    srv.mkdir(parents=True)
    (srv / D.ABSENCE_BY_AGE_TABLE).write_bytes(
        open(os.path.join(DATA_PATH, *S.SRV_SUBDIR, D.ABSENCE_BY_AGE_TABLE), "rb").read())
    with pytest.raises(RuntimeError, match=D.ABSENCE_HOUSEHOLD_TABLE):   # the household table is missing
        S.validate(_ValidateContext(_config(data_path=str(tmp_path))))
    for name in (D.ABSENCE_HOUSEHOLD_TABLE, SFI.PARAMETERS_TABLE):   # the table by area is missing
        (srv / name).write_bytes(open(os.path.join(DATA_PATH, *S.SRV_SUBDIR, name), "rb").read())
    with pytest.raises(RuntimeError, match=SFI.PARAMETERS_BY_AREA_TABLE):
        S.validate(_ValidateContext(_cells_config(data_path=str(tmp_path))))
    # Issue #419: the employment cells add their two modules and their table only when switched on.
    employment = S.validate(_ValidateContext(_cells_config(**{S.KEY_EMPLOYMENT_CELLS: True})))
    assert set(employment["helpers"]["modules"]) == set(token["helpers"]["modules"]) | {
        "braunschweig.synthesis.day_absence.employment_cells", "braunschweig.calibration.srv_absence_employment"}
    assert set(employment["srv_files"]) == set(token["srv_files"]) | {E.ABSENCE_BY_EMPLOYMENT_TABLE}


def test_validate_token_changes_when_srv_absence_module_changes(monkeypatch):
    """Important finding 3 (final-review fix wave): the token must ALSO cover
    braunschweig.calibration.srv_absence, not absence.py alone -- the age-band edges/labels and
    the household-size-class top (what a person is drawn AGAINST) live there, so an edit there
    must devalidate the stage's cache exactly like an edit to the draw rule in absence.py."""
    import inspect
    token = S.validate(_ValidateContext(_config()))
    real_getsource = inspect.getsource

    def patched_getsource(module):
        if module is S.srv_absence:
            return real_getsource(module) + "\nZ_PROBE = 1  # a changed age band edge\n"
        return real_getsource(module)

    monkeypatch.setattr(inspect, "getsource", patched_getsource)
    assert S.validate(_ValidateContext(_config())) != token


@pytest.mark.parametrize("cells_on", [False, True], ids=["band_path", "cells_path"])
def test_band_deviation_guard_fires_when_realised_and_reference_diverge(monkeypatch, caplog, cells_on):
    """Deferred minor (final-review fix wave): the >= 1,000-person band-deviation WARNING path.

    On the cells path the guard runs per cell with the same threshold and minimum size: the 1,200
    persons are non-students of the cell ``adult:30-44``.

    1,200 single-person households in one age band, with a monkeypatched reference whose
    household-size-1 probability is 1.0: the household stage marks EVERY one of them absent with
    CERTAINTY (a numpy ``random_sample`` draw is always < 1.0), so the band's realised rate is
    exactly 100% against a reference of 5% -- a 95 pp deviation, far above
    ``day_absence_max_band_deviation_pp``'s default 1.0 pp and well past
    ``MIN_PERSONS_FOR_BAND_GUARD`` (1,000), so this is not dismissed as sampling noise.
    """
    persons = pd.DataFrame({
        "person_id": range(1200), "household_id": range(1200), "age": [35] * 1200, "P_TAET": 1,
    })
    home_zones = pd.DataFrame({"household_id": range(1200), "departement_id": "03101"})
    reference = D.AbsenceReference(
        p_absent_by_band={band: (0.05 if band == "30-44" else 0.0) for band in D.AGE_BAND_LABELS},
        p_all_absent_by_size={1: 1.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0},
        p_absent_person_by_size={k: float("nan") for k in range(1, 6)})
    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: reference)

    context = (_context(_cells_stages(persons, home_zones), _cells_config()) if cells_on
               else _context({"synthesis.population.enriched": persons}, _config()))
    with caplog.at_level("WARNING", logger=S.logger.name):
        out = S.execute(context)

    diagnostics = out["diagnostics"]
    unit, by_unit, hits = (("adult:30-44", "by_cell", "n_cell_guard_hits") if cells_on
                           else ("30-44", "by_band", "n_band_guard_hits"))
    band_cell = diagnostics[by_unit][unit]
    assert band_cell["n"] == 1200
    assert band_cell["realised_rate"] == pytest.approx(1.0)
    assert diagnostics[hits] >= 1
    assert any(unit in message and "exceeds" in message for message in caplog.messages)


def test_off_frame_has_the_same_dtypes_and_derived_attributes_as_the_on_frame():
    persons = _enriched()
    on = S.execute(_context({"synthesis.population.enriched": persons}, _config()))["absence"]
    off = S.execute(_context({"synthesis.population.enriched": persons},
                             _config(**{S.KEY_ENABLED: False})))["absence"]
    assert on.dtypes.equals(off.dtypes)
    on_sorted = on.sort_values("person_id").reset_index(drop=True)
    off_sorted = off.sort_values("person_id").reset_index(drop=True)
    assert (on_sorted["age_band"] == off_sorted["age_band"]).all()
    assert (on_sorted["household_size_class"] == off_sorted["household_size_class"]).all()


# --- Issue #388: day_absence_individual_stage_min_household_size -------------------------------

def test_individual_stage_min_household_size_default_is_passed_through_to_the_draw():
    out = S.execute(_context({"synthesis.population.enriched": _enriched()}, _config()))
    assert out["diagnostics"]["individual_stage_min_household_size"] == 2
    assert "n_persons_ineligible_individual_stage" in out["diagnostics"]


def test_individual_stage_min_household_size_of_zero_raises_naming_the_key():
    context = _context({"synthesis.population.enriched": _enriched()},
                       _config(**{S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE: 0}))
    with pytest.raises(ValueError, match=S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE):
        S.execute(context)


def test_individual_stage_min_household_size_of_2_5_raises_naming_the_key():
    """int(2.5) == 2 would silently truncate a non-integral config value into a plausible-looking
    household size; this must raise rather than accept a rounded/truncated result."""
    context = _context({"synthesis.population.enriched": _enriched()},
                       _config(**{S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE: 2.5}))
    with pytest.raises(ValueError, match=S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE):
        S.execute(context)


def test_individual_stage_min_household_size_accepts_a_numpy_integer():
    """Final-review fix wave, MINOR finding 4: a config value can round-trip through a
    numpy/pandas-backed loader as numpy.int64 rather than plain int; only isinstance(..., int) was
    accepted before, which would have rejected a perfectly valid numpy integer."""
    out = S.execute(_context({"synthesis.population.enriched": _enriched()},
                             _config(**{S.KEY_INDIVIDUAL_STAGE_MIN_HOUSEHOLD_SIZE: np.int64(2)})))
    assert out["diagnostics"]["individual_stage_min_household_size"] == 2


# --- Issue #425: day_absence_escort_protection_enabled -----------------------------------------

def test_configure_declares_escort_protection_with_code_default_off():
    """CODE default False = byte-identical to PR #389 (arm 3); configs/base_bs.yml turns it on --
    the same code-default/config-default split as day_absence_individual_stage_min_household_size."""
    recorder = _ConfigureRecorder(); S.configure(recorder)
    assert recorder.config_keys[S.KEY_ESCORT_PROTECTION] is False
    assert S.DEFAULT_ESCORT_PROTECTION is False


def test_configure_declares_the_trips_stage_only_when_escort_protection_is_on():
    """The pre-assignment trips are needed ONLY to find escort legs, so the input -- and with it
    the DAG edge -- exists only on the ON path (the conditional-declaration pattern of
    braunschweig.matsim.scenario.population). OFF keeps the stage's inputs exactly as before."""
    on = _ConfigureRecorder(config={S.KEY_ESCORT_PROTECTION: True, S.KEY_STUDENT_CELLS: False}); S.configure(on)
    off = _ConfigureRecorder(config={S.KEY_ESCORT_PROTECTION: False, S.KEY_STUDENT_CELLS: False}); S.configure(off)
    assert "synthesis.population.trips" in on.stages
    assert on.stages[0] == "synthesis.population.enriched"
    assert off.stages == ["synthesis.population.enriched"]


def test_the_trips_stage_is_not_declared_when_day_absence_itself_is_off():
    """execute() returns on the disabled path before it ever touches the trips, so declaring the
    input there would carry a DAG edge nothing reads. The declaration is gated on BOTH flags."""
    recorder = _ConfigureRecorder(config={S.KEY_ENABLED: False, S.KEY_ESCORT_PROTECTION: True})
    S.configure(recorder)
    assert recorder.stages == ["synthesis.population.enriched"]


def test_escort_protection_keeps_an_escorter_present_that_the_individual_stage_would_otherwise_take(monkeypatch):
    """_enriched(): person 0 is a single (out by the size gate), persons 1-2 a couple, persons 3-5
    a family. With every eligible person drawn absent with certainty, ONLY the size gate and the
    escort gate decide who stays present: person 0 (single) and person 1 (escort leg)."""
    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: _certain_reference())
    trips = _trips([(1, "escort", "home"), (1, "home", "escort"), (3, "work", "home"), (4, "shop", "home")])
    out = S.execute(_context({"synthesis.population.enriched": _enriched(),
                              "synthesis.population.trips": trips},
                             _config(**{S.KEY_ESCORT_PROTECTION: True})))
    absence = out["absence"].set_index("person_id")["day_absence_state"]
    assert absence[1] == D.STATE_PRESENT
    assert absence[0] == D.STATE_PRESENT
    assert (absence.drop([0, 1]) == D.STATE_ABSENT_INDIVIDUAL).all()
    assert out["diagnostics"]["n_persons_escort_protected"] == 1
    assert out["diagnostics"]["escort_protection"] is True


def test_escort_protection_off_never_reads_the_trips_stage_and_reports_zero_protected(monkeypatch, caplog):
    """The stub context asserts on any access to an undeclared stage, and no trips frame is even
    supplied here -- so this test passing PROVES the OFF path does not touch the trips table."""
    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: _certain_reference())
    with caplog.at_level("INFO", logger=S.logger.name):
        out = S.execute(_context({"synthesis.population.enriched": _enriched()},
                                 _config(**{S.KEY_ESCORT_PROTECTION: False})))
    absence = out["absence"].set_index("person_id")["day_absence_state"]
    assert absence[1] == D.STATE_ABSENT_INDIVIDUAL   # nothing protects the escorter now
    assert out["diagnostics"]["n_persons_escort_protected"] == 0
    assert out["diagnostics"]["escort_protection"] is False
    assert not any("escort protection" in message for message in caplog.messages)


def test_escort_protection_logs_the_protected_rate(monkeypatch, caplog):
    """CLAUDE.md fallback transparency: the gate's effect is logged as an explicit rate."""
    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: _certain_reference())
    trips = _trips([(1, "escort", "home"), (3, "work", "home")])
    with caplog.at_level("INFO", logger=S.logger.name):
        S.execute(_context({"synthesis.population.enriched": _enriched(),
                            "synthesis.population.trips": trips},
                           _config(**{S.KEY_ESCORT_PROTECTION: True})))
    # The dedicated rate line starts "escort protection:"; the combined ineligibility line only
    # says "... by escort protection" and must not be mistaken for it.
    rate_lines = [m for m in caplog.messages if "escort protection:" in m]
    assert rate_lines, caplog.messages
    assert "1/" in rate_lines[0] and "%" in rate_lines[0]


def test_escort_protection_warns_when_trips_have_rows_but_no_escort_leg(monkeypatch, caplog):
    """An EMPTY escort set with a non-empty trips table is the 'escort purpose is off in the
    synthetic trips' defect class braunschweig.synthesis.commute_day.state_stage already warns
    about -- a population that escorts NOBODY is not what it looks like. The draw still runs."""
    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: _certain_reference())
    trips = _trips([(1, "work", "home"), (3, "shop", "home")])
    with caplog.at_level("WARNING", logger=S.logger.name):
        out = S.execute(_context({"synthesis.population.enriched": _enriched(),
                                  "synthesis.population.trips": trips},
                                 _config(**{S.KEY_ESCORT_PROTECTION: True})))
    assert any("escort" in message and "NO person" in message for message in caplog.messages)
    assert out["diagnostics"]["n_persons_escort_protected"] == 0
    assert len(out["absence"]) == 6


# --- Issue #140 (Phase 4, Task 6): student cells --------------------------------------------------

def _household_population(n_households=3000, seed=4242):
    """Households of sizes 1 to 5 with adults of all ages and children, a P_TAET column (students
    among the adults) and an escort leg for the first member of every household with three or more
    members: the shape of the production input under the production settings."""
    rng = np.random.RandomState(seed)
    sizes = rng.randint(1, 6, size=n_households)
    household_id = np.repeat(np.arange(n_households), sizes)
    position = np.concatenate([np.arange(size) for size in sizes])
    adult_age = rng.randint(18, 90, size=len(household_id))
    child_age = rng.randint(0, 18, size=len(household_id))
    p_taet = np.where(rng.random_sample(len(household_id)) < 0.15, 10, 1)
    persons = pd.DataFrame({"person_id": np.arange(len(household_id)), "household_id": household_id,
                            "age": np.where(position < 2, adult_age, child_age), "P_TAET": p_taet})
    escorters = persons.loc[(position == 0) & (sizes[household_id] >= 3), "person_id"]
    trips = _trips([(person_id, "escort", "home") for person_id in escorters])
    return persons, trips


def _digest(out):
    """sha256 over the frame's values and row order, its dtype KINDS (int32 on Windows and int64 on
    Linux are both 'i') and the diagnostics."""
    absence = out["absence"]
    payload = (absence.to_csv(index=False, lineterminator="\n")
               + repr([dtype.kind for dtype in absence.dtypes])
               + json.dumps(out["diagnostics"], sort_keys=True, default=str))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


#: Digests of the output of the code BEFORE the switch (commit c12cb6d9), computed offline by running
#: that commit's stage on the same two fixtures and hashing with _digest(): the default config on
#: _enriched(), and the production settings (minimum household size 2, escort protection) on
#: _household_population().
_GOLDEN_OFF_DIGESTS = {"small": "8949346c26d14dd1e8db845682570bee9b151296c0ada7cfb5a56d8cdfbd123a",
                       "production": "ef32e91d59ccf07a72064517a05cde0c795f8f8ef3bf084b727d5135c79d497d"}


@pytest.mark.parametrize("fixture", ["small", "production"])
def test_cells_off_is_byte_identical_to_the_code_before_the_switch(fixture):
    if fixture == "small":
        out = S.execute(_context({"synthesis.population.enriched": _enriched()}, _config()))
    else:
        persons, trips = _household_population()
        out = S.execute(_context({"synthesis.population.enriched": persons, "synthesis.population.trips": trips},
                                 _config(**{S.KEY_ESCORT_PROTECTION: True})))
    assert _digest(out) == _GOLDEN_OFF_DIGESTS[fixture]


@pytest.mark.parametrize("case, match", [
    ("no_p_taet", S.KEY_STUDENT_CELLS),
    ("household_without_home_zone", "home zone"),
])
def test_cells_path_refuses_a_population_it_cannot_put_in_cells(case, match):
    persons, home_zones, _ = _cells_population()
    if case == "no_p_taet":
        persons = persons.drop(columns="P_TAET")
    else:
        home_zones = home_zones[home_zones["household_id"] != 3]
    with pytest.raises(ValueError, match=match):
        S.execute(_context(_cells_stages(persons, home_zones), _cells_config()))


def test_the_readers_of_the_absence_frame_accept_the_cells_output(monkeypatch):
    """The persons export, the MATSim population and the reporting-day trips read the state by
    person_id; the extra column of the cells path must not disturb them. Every one-person household
    is absent with certainty (household stage at 1.0 for size 1), so the readers see both states."""
    from braunschweig.analysis.synthesis import absence_composition
    from braunschweig.matsim.scenario import population as matsim_population
    from braunschweig.synthesis.commute_day import output_day

    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: D.AbsenceReference(
        p_absent_by_band={band: 0.05 for band in D.AGE_BAND_LABELS},
        p_all_absent_by_size={1: 1.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0},
        p_absent_person_by_size={k: float("nan") for k in range(1, 6)}))
    persons, home_zones, _ = _cells_population()
    absence = S.execute(_context(_cells_stages(persons, home_zones), _cells_config()))["absence"]
    assert set(absence["day_absence_state"]) >= {D.STATE_PRESENT, D.STATE_ABSENT_HOUSEHOLD}
    expected = absence.set_index("person_id")["day_absence_state"].sort_index()
    for attach in (output_day.attach_day_absence_state, matsim_population.attach_day_absence_state):
        merged = attach(persons, absence)
        assert merged.set_index("person_id")["day_absence_state"].sort_index().equals(expected)
        assert len(absence_composition.persons_to_absence_frame(merged)) == len(persons)
    assert D.absent_person_ids(absence) == set(expected.index[expected != D.STATE_PRESENT])


# --- Issue #419: employment cells ------------------------------------------------------------------

_EMPLOYMENT_LABELS = ("vollzeit", "teilzeit", "geringfuegig", "in_ausbildung", "nicht_erwerbstaetig", "sonstiges",
                      "nan")


def _employment_population():
    """The production fixture with student cells: 3,000 households in every ZGB Kreis, 15 % adult students,
    and every employment label of the synthetic persons, including the unknown ones (sonstiges, 'nan')."""
    persons, trips = _household_population()
    rng = np.random.RandomState(919)
    persons = persons.assign(employment_status=rng.choice(_EMPLOYMENT_LABELS, size=len(persons)))
    kreise = sorted(SFI.ZGB_KREISE)
    households = persons["household_id"].unique()
    home_zones = pd.DataFrame({"household_id": households,
                               "departement_id": [kreise[i % len(kreise)] for i in range(len(households))]})
    # Far commuters of the joint accounting (on in test state F): every 15th adult without an escort leg.
    adults = persons[(persons["age"] >= 18) & ~persons["person_id"].isin(trips["person_id"])]
    stages = {"synthesis.population.enriched": persons, "synthesis.population.trips": trips,
              "synthesis.population.spatial.home.zones": home_zones,
              S.INITIAL_PRIMARY: {"far_ids": adults["person_id"].iloc[::15].tolist()}}
    return persons, stages


def _employment_config(on, joint=True):
    return _cells_config(**{S.KEY_ESCORT_PROTECTION: True, S.KEY_EMPLOYMENT_CELLS: on,
                            S.KEY_MAX_UNKNOWN_EMPLOYMENT_SHARE: 0.5, S.KEY_JOINT: joint})


#: Digests of the cells-path output of test state F (commit 00ec83c75, the code before this switch) on
#: _employment_population() with _employment_config(False, joint), computed offline by running that
#: commit's stage with _digest().
_GOLDEN_F_CELLS_DIGESTS = {False: "0ed5ee0b071d4559b3babc11b5dc94a8462f17894fbe584c33d1433684b0d516",
                           True: "4765f482148c4f7da9fba84a8ef441dfccf93fa1233d30cfe1b67778c88002dc"}


@pytest.mark.parametrize("joint", [False, True], ids=["joint_off", "joint_on_as_in_f"])
def test_employment_cells_off_is_byte_identical_to_f_with_unchanged_counters_and_no_warning(caplog, joint):
    """Switch passed as False: output, diagnostics (every fallback counter) identical to F, no warning
    names the feature."""
    _, stages = _employment_population()
    with caplog.at_level("INFO"):
        out = S.execute(_context(stages, _employment_config(False, joint)))
    # The far accounting per band and household size came after F: set it aside, everything else must be equal.
    for report in ("by_band", "by_size_class"):
        for entry in out["diagnostics"][report].values():
            assert ("combined_rate" in entry) == joint and (entry.pop("additional_far", None) is not None) == joint
            entry.pop("combined_rate", None)
    assert _digest(out) == _GOLDEN_F_CELLS_DIGESTS[joint]
    assert "employment_cells" not in out["diagnostics"]
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "employment" in r.getMessage()]
    assert any("employment cells: DISABLED" in m for m in caplog.messages)


def test_the_reports_per_band_and_household_size_count_the_far_commuters_on_the_cells_path(caplog):
    """The production configuration: joint accounting with cells. Both lines stand beside SrV rates that cover far
    absence."""
    _, stages = _employment_population()
    with caplog.at_level("INFO"):
        out = S.execute(_context(stages, _employment_config(True)))
    absence, far = out["absence"], stages[S.INITIAL_PRIMARY]["far_ids"]
    away = absence["day_absence_state"].ne(D.STATE_PRESENT) | absence["person_id"].isin(far)
    for report, column, label in (("by_band", "age_band", "30-44"), ("by_size_class", "household_size_class", 2)):
        entry = out["diagnostics"][report][label]
        assert entry["additional_far"] > 0
        assert entry["combined_rate"] == pytest.approx(away[absence[column] == label].mean())
        assert entry["combined_rate"] > entry["realised_rate"]
        assert D.rate_text(entry) in caplog.text
    size = out["diagnostics"]["by_size_class"][2]
    assert f"size 2: realised {D.rate_text(size)} vs SrV" in caplog.text
    assert f"'30-44': '{D.rate_text(out['diagnostics']['by_band']['30-44'])} vs" in caplog.text


def test_employment_cells_move_only_non_student_adults_and_draw_them_at_the_srv_rate_of_their_status():
    persons, stages = _employment_population()
    off = S.execute(_context(stages, _employment_config(False)))
    on = S.execute(_context(stages, _employment_config(True)))
    cell_off = off["absence"].set_index("person_id")[D.CELL_COLUMN]
    cell_on = on["absence"].set_index("person_id")[D.CELL_COLUMN]
    status = persons.set_index("person_id")["employment_status"]
    moved = cell_off.str.startswith(C.ADULT_CELL_PREFIX) & status.isin(
        ["vollzeit", "teilzeit", "geringfuegig", "in_ausbildung", "nicht_erwerbstaetig"])
    # Students, minors and adults of unknown status keep their cell; students and minors also keep their
    # residual and their draw (an unknown-status adult's residual follows the smaller adult:<band> cell).
    assert cell_on[~moved].equals(cell_off[~moved])
    kept = ~cell_off.str.startswith(C.ADULT_CELL_PREFIX)
    assert kept.sum() > 1000
    state_on = on["absence"].set_index("person_id")
    state_off = off["absence"].set_index("person_id")
    assert state_on.loc[kept, "p_individual"].equals(state_off.loc[kept, "p_individual"])
    assert state_on.loc[kept, "day_absence_state"].equals(state_off.loc[kept, "day_absence_state"])
    expected = {"vollzeit": E.FULL_TIME_CELL, "teilzeit": E.PART_TIME_CELL}
    for label, cell in expected.items():
        assert (cell_on[moved & status.eq(label)] == cell).all()
    old = persons.set_index("person_id")["age"]
    retired = moved & status.eq("nicht_erwerbstaetig") & old.between(65, 74)
    assert (cell_on[retired] == "not_employed:65-74").all()
    table = pd.read_csv(os.path.join(DATA_PATH, *S.SRV_SUBDIR, E.ABSENCE_BY_EMPLOYMENT_TABLE), comment="#")
    by_cell = on["diagnostics"]["by_cell"]
    for row in table.itertuples():
        assert by_cell[row.cell]["reference_rate"] == pytest.approx(row.p_absent)
    # The P_TAET fallback counters are those of the cells before the employment refinement (#840 review).
    for key in ("n_adults", "n_adults_unreadable_p_taet", "share_adults_unreadable_p_taet"):
        assert on["diagnostics"][key] == off["diagnostics"][key], key
    counts = on["diagnostics"]["employment_cells"]
    unknown = cell_off.str.startswith(C.ADULT_CELL_PREFIX) & ~moved
    assert counts["n_adults_unknown_employment"] == int(unknown.sum()) > 0
    assert counts["n_adults_in_scope"] == int(cell_off.str.startswith(C.ADULT_CELL_PREFIX).sum())


def test_employment_cells_refuse_a_population_without_a_known_status():
    persons, stages = _employment_population()
    stages["synthesis.population.enriched"] = persons.assign(employment_status="nan")
    with pytest.raises(ValueError, match="known employment status"):
        S.execute(_context(stages, _employment_config(True)))
    stages["synthesis.population.enriched"] = persons.drop(columns="employment_status")
    with pytest.raises(ValueError, match="employment_status"):
        S.execute(_context(stages, _employment_config(True)))


def test_employment_labels_are_those_of_the_synthetic_persons():
    from braunschweig.synthesis.day_absence import employment_cells
    assert set(employment_cells.SRV_CODE_BY_STATUS) == set(popsim_attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES)
    assert employment_cells.NOT_EMPLOYED_STATUS in popsim_attributes.EMPLOYMENT_STATUS_CATEGORIES


def test_joint_far_accounting_reads_the_far_set_of_initial_primary_and_forwards_it():
    """#419 test state F, day_absence_joint_far_enabled: the stage declares the far commuters' stage, reserves
    their slots in the draw, never draws them individually and forwards the set to the commute-day state."""
    persons, home_zones, _ = _cells_population()
    far = [2, 3]                                   # two adults of the surrounding home area
    stages = {**_cells_stages(persons, home_zones), S.INITIAL_PRIMARY: {"far_ids": far}}
    context = _context(stages, _cells_config(**{S.KEY_JOINT: True}))
    out = S.execute(context)
    assert out["far_ids"] == far
    assert out["diagnostics"]["joint"]["far"] == len(far)
    states = out["absence"].set_index("person_id").day_absence_state
    assert not states.loc[far].eq(D.STATE_ABSENT_INDIVIDUAL).any()
    recorder = _ConfigureRecorder(config=_cells_config(**{S.KEY_JOINT: True})); S.configure(recorder)
    assert S.INITIAL_PRIMARY in recorder.stages
    with pytest.raises(ValueError, match="requires general day absence"):
        S.configure(_ConfigureRecorder(config=_config(**{S.KEY_JOINT: True, S.KEY_ENABLED: False})))


# --- Issue #357: no far commuter is absent if that leaves a child under 14 alone ------------------

def test_far_adult_stays_home_when_a_child_would_be_alone(monkeypatch, tmp_path, caplog):
    """The general absences are certain here: every person of the band 75+ is away individually and every household
    of five is away as a whole. person_id = 10 * household + position."""
    monkeypatch.setattr(S, "load_absence_reference", lambda _srv_dir: D.AbsenceReference(
        p_absent_by_band={band: float(band == "75+") for band in D.AGE_BAND_LABELS},
        p_all_absent_by_size={size: float(size == 5) for size in range(1, 6)},
        p_absent_person_by_size={size: float("nan") for size in range(1, 6)}))
    ages = {11: 35, 12: 8,                                 # single parent far: released
            22: 40, 21: 38, 23: 10,                        # both adults far: only the lower person_id is released
            31: 36, 32: 80, 33: 5,                         # the other adult is away individually: released
            41: 36, 42: 40, 43: 5,                         # the other adult is present: not released
            51: 36, 52: 40, 53: 9, 54: 7, 55: 3,           # the whole household is away: not released
            61: 36, 62: 14,                                # the youngest child is 14: not released
            71: 80, 72: 6,                                 # child alone without a far person: untouched
            81: 36, 82: 17, 83: 5}                         # a 17-year-old is no adult: released
    persons = pd.DataFrame({"person_id": list(ages), "age": list(ages.values())})
    persons["household_id"] = persons.person_id // 10
    far = [61, 51, 41, 31, 22, 21, 11, 81]
    stages = {"synthesis.population.enriched": persons, S.INITIAL_PRIMARY: {"far_ids": far}}
    caplog.set_level("INFO")
    off = S.execute(_context(stages, _config(**{S.KEY_JOINT: True})))
    # 2 of 10 are away in general, 9 of 10 with the far persons: the rate the guard compares stands beside the reference.
    assert "band 30-44: realised 90.00% (general absence alone 20.00%) vs reference 0.00%" in caplog.text
    context = _context(stages, _config(**{S.KEY_JOINT: True, S.KEY_FAR_NO_TRAVEL: True}))
    context.path = lambda: str(tmp_path)
    on = S.execute(context)

    assert set(on["far_released_ids"]) == {11, 21, 31, 81}
    assert set(on["far_ids"]) == {22, 41, 51, 61} and len(on["far_ids"]) == 4   # hence disjoint from the released
    # The general absence is not redrawn: the released slots are not refilled.
    pd.testing.assert_frame_equal(on["absence"], off["absence"])
    away = off["absence"].loc[off["absence"].day_absence_state.ne(D.STATE_PRESENT), "person_id"]
    assert set(away) == {32, 71, 51, 52, 53, 54, 55}
    # Ten persons are 30 to 44; 51 and 52 are away in general, the far persons 22, 41 and 61 come on top.
    band = on["diagnostics"]["by_band"]["30-44"]
    assert (band["n"], band["additional_far"], band["combined_rate"]) == (10, 3, 0.5)
    assert on["diagnostics"]["joint"] == {"far": 4, "additional": 3, "combined": 10, "released_for_child": 4,
                                          "units_without_slots": 3}    # 0-5, 6-17 and 30-44, at a rate of 0

    assert json.loads((tmp_path / S.REPORT_NAME).read_text(encoding="utf-8")) == {
        "far_drawn": 8, "joint": on["diagnostics"]["joint"]}

    # Off: the far set and its accounting as before (the golden digests above pin the values of a larger case).
    assert set(off) == {"absence", "diagnostics", "far_ids"} and off["far_ids"] == far
    assert off["diagnostics"]["joint"] == {"far": 8, "additional": 7, "combined": 14}
