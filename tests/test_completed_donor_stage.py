"""Byte-identity + determinism gate for the extracted completed-donor build.

Tier B2 moves the MiD member-completion + weekend-plan-match donor build out of
``braunschweig.popsim.stage.execute`` into ``build_completed_donor``. Member
completion and weekend-plan match share ONE seeded RNG instance
(``np.random.RandomState(random_seed + 74513)``); the extracted function MUST
reproduce the EXACT frames the current inline sequence produces. If this test
cannot be made green, Tier B2 is dropped (Tier A + B1 still stand).

See docs/superpowers/specs/2026-06-22-tier-a-b-caching-design.md.
"""
import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import completed_donor as cd
from braunschweig.popsim import diary_facts, diary_plan_match
from braunschweig.popsim import mid, seed as seedmod, weekend_plan_match


def _write_mid_attribute_fixture(tmp_path):
    """Two complete weekday households (kept by the default day filter) plus a
    weekend-reporting household (kernwo=4) so the weekend-plan-match branch runs.
    Mirrors tests/test_popsim_member_completion_integration.py.

    Also writes a MiD2023_Wege.csv fixture (two direct legs H->work->home for
    every fixture person) and carries the diary-plan-match mobility columns
    (mobil, mobil_diff, feiertag) on the persons fixture, needed by
    diary_plan_match.reassign_diaryless_plan_sources (Task 3, issue #365)."""
    # Households are numbered (1, 2, 3), not lettered: the diary-plan-match test
    # helper (_make_one_person_diaryless, tests/test_completed_donor_diary_match.py)
    # casts H_ID/P_ID to int, matching the real MiD delivery's numeric ids.
    (tmp_path / "MiD2023_Haushalte.csv").write_text(
        "H_ID,oek_status,hheink_gr1,H_ANZAUTO,H_ANZRAD,anzpedrad,H_ANZPED,RegioStaR7,hhgr_gr,H_GR,H_GEW,H_MIETE,haustyp\n"
        "1,3,4,1,2,2,0,73,4,4,1.0,1,1\n"
        "2,3,4,1,2,2,0,73,4,4,1.0,2,2\n"
        "3,3,4,1,2,2,0,73,4,4,1.0,2,2\n",
        encoding="utf-8",
    )
    # anzwege1 (diary trip count) is part of MID_PERSON_ATTR_COLS (person-level
    # trip_class control), so the fixture includes it after alter_gr1. mobil /
    # mobil_diff / feiertag are optional MID_PERSON_OPTIONAL_COLS (Task 1); all
    # fixture persons are valid mobile weekday reporters (mobil=1, mobil_diff=1,
    # feiertag=0) so the diary plan match runs without a fixture-induced remap.
    (tmp_path / "MiD2023_Personen.csv").write_text(
        "H_ID,P_ID,HP_ALTER,HP_SEX,P_TAET,P_FSCHEIN,P_FKARTE,P_BKAT,alter_gr1,anzwege1,P_GEW,kernwo,mobil,mobil_diff,feiertag\n"
        "1,1,40,1,1,1,3,1,5,3,1.0,1,1,1,0\n"
        "1,2,38,2,1,1,3,1,5,2,1.0,1,1,1,0\n"
        "2,1,41,1,1,1,3,1,5,4,1.0,1,1,1,0\n"
        "2,2,39,2,1,1,3,1,5,0,1.0,1,1,1,0\n"
        "2,3,10,1,5,2,3,4,2,1,1.0,1,1,1,0\n"
        "2,4,8,2,5,2,3,4,1,1,1.0,1,1,1,0\n"
        "3,1,41,1,1,1,3,1,5,3,1.0,4,1,1,0\n"
        "3,2,39,2,1,1,3,1,5,2,1.0,4,1,1,0\n"
        "3,3,10,1,5,2,3,4,2,1,1.0,4,1,1,0\n"
        "3,4,8,2,5,2,3,4,1,1,1.0,4,1,1,0\n",
        encoding="utf-8",
    )
    # MiD Wege (trip) fixture: two direct legs H->work->home for every fixture
    # person (W_ZWECK 1 = way to work, then 8 = way home; W_RBW 0 = not a
    # rbW summary leg; W_SO1 1 on the first leg = diary starts at home, 809 =
    # not-applicable placeholder on the second leg, since only the FIRST leg's
    # W_SO1 feeds diary_facts.compute_diary_facts). Columns copied verbatim
    # from braunschweig.popsim.mid.donor.MID_WEGE_REQUIRED_COLS (W_FOLGETAG 0: every leg on the reporting day).
    _wege_persons = [
        (1, 1), (1, 2), (2, 1), (2, 2), (2, 3), (2, 4),
        (3, 1), (3, 2), (3, 3), (3, 4),
    ]
    _wege_rows = [
        "H_ID,P_ID,W_ID,W_ZWECK,hvm_imp,W_SZS,W_SZM,W_AZS,W_AZM,wegkm_imp,wegmin_imp1,W_RBW,W_SO1,HP_ALTER,W_FOLGETAG"
    ]
    for h_id, p_id in _wege_persons:
        # The trailing 40 is HP_ALTER, required by MID_WEGE_REQUIRED_COLS since issue #372
        # (the passive-escort pairing reads it to identify the accompanying adult); this
        # fixture does not exercise the pairing, so one adult age is used on every leg.
        _wege_rows.append(f"{h_id},{p_id},1,1,4,7,0,7,30,10.0,30,0,1,40,0")
        _wege_rows.append(f"{h_id},{p_id},2,8,4,17,0,17,30,10.0,30,0,809,40,0")
    (tmp_path / "MiD2023_Wege.csv").write_text("\n".join(_wege_rows) + "\n", encoding="utf-8")


def _inline_reference(mid_dir, *, random_seed, weekend_plan_match_on, diary_plan_match_on):
    """The reference sequence to match, at two possible stopping points.

    With ``diary_plan_match_on=False`` this STOPS after member completion + weekend
    match -- the exact pre-Task-3 pipeline (``mid.load_completed_donor`` +
    ``weekend_plan_match.reassign_weekend_plan_sources``, sharing ONE completion_rng,
    and nothing else): this is the real OFF byte-identity contract (fix round 1,
    Important-1). With ``diary_plan_match_on=True`` it CONTINUES with the diary plan
    match + plan-source fact attachment (Task 3, issue #365), with their default
    flags (ON), continuing the SAME completion_rng -- mirrors
    build_completed_donor's default ON path exactly."""
    completion_rng = np.random.RandomState(random_seed + 74513)
    day_filter = seedmod.ALL_REPORTING_KERNWO if weekend_plan_match_on else None
    households, persons, completeness_report, completion_report = mid.load_completed_donor(
        mid_dir, completion_rng=completion_rng, day_filter_values=day_filter,
    )
    if weekend_plan_match_on:
        persons, _trace, _report = weekend_plan_match.reassign_weekend_plan_sources(
            households, persons, rng=completion_rng,
        )
    if not diary_plan_match_on:
        return households, persons
    wege = mid.load_mid_wege(mid_dir)
    facts = diary_facts.compute_diary_facts(wege)
    persons, _diary_trace, _diary_report = diary_plan_match.reassign_diaryless_plan_sources(
        persons, persons, facts, rng=completion_rng, exclude_rbw_legs=True,
        exclude_holidays=True, drop_leading_arrive_home_leg=True,
        # Mirrors build_completed_donor's default (Task 6, issue #368): the employment
        # key is never relaxed. match_person draws exactly ONE rng value per call
        # regardless of the flag, so the shared completion stream stays in lockstep.
        hard_employment=True,
        # Same for the fine child age bands (issue #386): build_completed_donor defaults
        # them ON, and they likewise cost exactly one rng value per call.
        fine_child_age_bands=True,
    )
    persons = diary_facts.attach_plan_source_facts(persons, facts)
    return households, persons


@pytest.mark.parametrize("weekend_plan_match_on", [
    pytest.param(True, id="weekend_match_on"),
    pytest.param(False, id="weekend_match_off"),
])
def test_build_completed_donor_matches_the_inline_reference(tmp_path, weekend_plan_match_on):
    _write_mid_attribute_fixture(tmp_path)
    ref_hh, ref_persons = _inline_reference(
        tmp_path, random_seed=1234, weekend_plan_match_on=weekend_plan_match_on, diary_plan_match_on=True,
    )
    result = cd.build_completed_donor(
        tmp_path, random_seed=1234, seed_day_filter=None, weekend_plan_match_on=weekend_plan_match_on,
    )
    pd.testing.assert_frame_equal(result.households, ref_hh)
    pd.testing.assert_frame_equal(result.persons, ref_persons)


def test_build_completed_donor_off_matches_pre_task_inline_pipeline(tmp_path):
    """REAL OFF byte-identity contract (fix round 1, Important-1): with
    diary_plan_match_on=False, build_completed_donor's persons frame must match an
    inline reference that runs ONLY member completion + weekend match (the
    pre-Task-3 pipeline) and STOPS there -- no Wege load, no diary match, no fact
    attachment. Only source_H_ID/source_P_ID (plus the natural H_ID/P_ID keys) are
    compared: the result ALSO carries the src_* fact columns (attached
    unconditionally, R8/Task 3), which the stopped-early reference never computes."""
    _write_mid_attribute_fixture(tmp_path)
    ref_hh, ref_persons = _inline_reference(
        tmp_path, random_seed=1234, weekend_plan_match_on=True, diary_plan_match_on=False,
    )
    result = cd.build_completed_donor(
        tmp_path, random_seed=1234, seed_day_filter=None, weekend_plan_match_on=True,
        diary_plan_match_on=False,
    )
    pd.testing.assert_frame_equal(result.households, ref_hh)
    pd.testing.assert_frame_equal(
        result.persons[["H_ID", "P_ID", "source_H_ID", "source_P_ID"]],
        ref_persons[["H_ID", "P_ID", "source_H_ID", "source_P_ID"]],
    )


def test_build_completed_donor_is_deterministic(tmp_path):
    _write_mid_attribute_fixture(tmp_path)
    a = cd.build_completed_donor(
        tmp_path, random_seed=7, seed_day_filter=None, weekend_plan_match_on=True,
    )
    b = cd.build_completed_donor(
        tmp_path, random_seed=7, seed_day_filter=None, weekend_plan_match_on=True,
    )
    pd.testing.assert_frame_equal(a.persons, b.persons)
    pd.testing.assert_frame_equal(a.households, b.households)


class _FakeContext:
    """Minimal synpp ExecuteContext stand-in for the completed_donor stage.

    Records config() lookups against a dict, exposes a cache path, and captures
    set_info() calls. Mirrors the surface the stage uses.
    """
    def __init__(self, config, cache_path):
        self._config = config
        self._cache_path = str(cache_path)
        self.info = {}

    def config(self, key, default=None):
        return self._config.get(key, default)

    def path(self):
        return self._cache_path

    def set_info(self, key, value):
        self.info[key] = value


@pytest.mark.parametrize("override", [None, False])
def test_completed_donor_stage_execute_returns_frames_and_writes_trace(tmp_path, override):
    from braunschweig.popsim.stage.config_keys import KEY_DONOR_MATCH_EDUCATION_ROLE
    (tmp_path / "mid").mkdir()
    _write_mid_attribute_fixture(tmp_path / "mid")
    cache = tmp_path / "cache"
    cache.mkdir()
    wege_path = tmp_path / "mid" / "MiD2023_Wege.csv"
    pd.read_csv(wege_path).assign(pkw_fmf=2).to_csv(wege_path, index=False)
    values = {
        "braunschweig.population.popsim.mid_raw_path": str(tmp_path / "mid"),
        "random_seed": 1234,
        "mid_passenger_availability": False,
        "braunschweig.population.popsim.seed_day_filter": "default",
        "braunschweig.population.popsim.weekend_plan_match": True,
        "braunschweig.population.popsim.diary_plan_match": True,
        "braunschweig.population.popsim.exclude_holiday_plan_sources": True,
        "braunschweig.population.popsim.exclude_rbw_legs": True,
        "braunschweig.population.popsim.drop_leading_arrive_home_leg": True,
    }
    if override is not None:
        values[KEY_DONOR_MATCH_EDUCATION_ROLE] = override
    configured = _RecordingConfigureContext(values)
    cd.configure(configured)
    ctx = _FakeContext(configured.calls | values, cache)
    result = cd.execute(ctx)
    assert len(result.households) > 0
    assert len(result.persons) > 0
    # Weekend trace persisted into the stage cache dir.
    assert (cache / cd.WEEKEND_TRACE_FILE).is_file()
    # Diary plan match trace persisted into the stage cache dir.
    assert (cache / cd.DIARY_TRACE_FILE).is_file()
    # Build reports surfaced as run info.
    assert "member_completion_filled" in ctx.info
    assert ctx.info["donor_match_education_role"] is (override is None)
    if override is None:
        assert "hh_jointly_observed" in pd.read_parquet(cache / cd.WEEKEND_TRACE_FILE)
    assert "seed_completeness_rate" in ctx.info


class _RecordingConfigureContext:
    """Minimal synpp ConfigurationContext stand-in that records config() lookups.

    Unlike _FakeContext (an ExecuteContext stand-in backed by a value dict), this
    mirrors the CONFIGURE phase: every context.config(key, default) call is recorded
    with the default the stage declared, so a test can assert what a stage registers
    without depending on config values (there are none yet during configure). No
    ``stage()`` method: completed_donor.configure() never calls context.stage()."""
    def __init__(self, values=None):
        self.calls = {}
        self.volatile = set()
        self._values = values or {}

    def config(self, key, default=None, volatile=False):
        # synpp's ConfigurationContext.config(option, default, volatile): returns the configured value
        # (else the default) and marks a volatile option, which then stays out of the stage hash.
        self.calls[key] = default
        if volatile:
            self.volatile.add(key)
        return self._values.get(key, default)


def test_completed_donor_configure_registers_diary_plan_match_keys():
    from braunschweig.popsim.stage import (
        KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS, KEY_DIARY_MATCH_HARD_EMPLOYMENT,
        KEY_DIARY_PLAN_MATCH, KEY_DROP_LEADING_ARRIVE_HOME_LEG,
        KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES, KEY_EXCLUDE_RBW_LEGS,
        KEY_MID_PASSENGER_AVAILABILITY,
    )
    ctx = _RecordingConfigureContext()
    cd.configure(ctx)
    assert ctx.calls[KEY_DIARY_PLAN_MATCH] is True
    assert ctx.calls[KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES] is True
    assert ctx.calls[KEY_EXCLUDE_RBW_LEGS] is True
    assert ctx.calls[KEY_DROP_LEADING_ARRIVE_HOME_LEG] is True
    # Task 6 (issue #368): the un-relaxable employment boundary must be part of THIS
    # stage's config hash, or flipping it would silently reuse the cached donor build.
    assert ctx.calls[KEY_DIARY_MATCH_HARD_EMPLOYMENT] is True
    # Issue #386: the fine child age bands change which donor a diary-less child draws,
    # so they belong in THIS stage's config hash for the same reason.
    assert ctx.calls[KEY_DONOR_MATCH_FINE_CHILD_AGE_BANDS] is True
    assert ctx.calls[KEY_MID_PASSENGER_AVAILABILITY] is True


import inspect

from braunschweig.popsim import stage as popsim_stage
from tests.conftest import popsim_stage_package_source_text


def test_popsim_stage_consumes_completed_donor_stage():
    # Pinned against the WHOLE stage package rather than inspect.getsource(
    # popsim_stage.execute): execute() is decomposed into named orchestration
    # steps, so the completed_donor delegation lives in the seed-build step
    # (_build_populationsim_seed), not in execute()'s own source text. The
    # package-wide helper keeps the positive assertion working wherever the
    # delegation sits and makes both negative assertions STRICTER (the patterns
    # must now be absent from every module of the package, not just one file).
    src = popsim_stage_package_source_text()
    # The inline member-completion build is gone (delegated to the stage)...
    assert "mid.load_completed_donor(" not in src
    assert "reassign_weekend_plan_sources(" not in src
    # ...and the stage is consumed instead.
    assert 'context.stage("completed_donor")' in src


def test_popsim_stage_configure_registers_completed_donor_for_mid():
    src = inspect.getsource(popsim_stage.configure)
    assert "completed_donor" in src


# --- A1: the student status key in the completed-donor build (ADR-0211) ------------------------------------

def _write_student_fixture(tmp_path):
    """Five households of two persons each (so member completion adds nobody and no donor is unfillable):
    weekday HH1 (two workers), HH2 (student + worker), HH3 (two workers), HH5 (student without a diary + worker),
    and the weekend HH4 (student + worker). Every person but the HH5 student has a realisable work diary."""
    (tmp_path / "MiD2023_Haushalte.csv").write_text(
        "H_ID,oek_status,hheink_gr1,H_ANZAUTO,H_ANZRAD,anzpedrad,H_ANZPED,RegioStaR7,hhgr_gr,H_GR,H_GEW,H_MIETE,haustyp\n"
        + "".join(f"{h},3,4,1,2,2,0,73,2,2,1.0,{1 if h == 1 else 2},{1 if h == 1 else 2}\n" for h in (1, 2, 3, 4, 5)),
        encoding="utf-8")
    persons = [  # H_ID, P_ID, age, sex, P_TAET, anzwege1, kernwo
        (1, 1, 40, 1, 1, 3, 1), (1, 2, 38, 2, 1, 2, 1),
        (2, 1, 22, 2, 10, 3, 1), (2, 2, 41, 1, 1, 2, 1),
        (3, 1, 40, 1, 1, 3, 1), (3, 2, 39, 2, 1, 2, 1),
        (4, 1, 21, 2, 10, 3, 4), (4, 2, 40, 1, 1, 2, 4),
        (5, 1, 23, 2, 10, 803, 1), (5, 2, 40, 1, 1, 2, 1),
    ]
    (tmp_path / "MiD2023_Personen.csv").write_text(
        "H_ID,P_ID,HP_ALTER,HP_SEX,P_TAET,P_FSCHEIN,P_FKARTE,P_BKAT,alter_gr1,anzwege1,P_GEW,kernwo,mobil,mobil_diff,feiertag\n"
        + "".join(f"{h},{p},{age},{sex},{taet},1,3,1,5,{anz},1.0,{kw},1,1,0\n"
                  for h, p, age, sex, taet, anz, kw in persons),
        encoding="utf-8")
    rows = ["H_ID,P_ID,W_ID,W_ZWECK,hvm_imp,W_SZS,W_SZM,W_AZS,W_AZM,wegkm_imp,wegmin_imp1,W_RBW,W_SO1,HP_ALTER,W_FOLGETAG"]
    for h, p, *_rest in persons:
        if (h, p) == (5, 1):
            continue
        rows.append(f"{h},{p},1,1,4,7,0,7,30,10.0,30,0,1,40,0")
        rows.append(f"{h},{p},2,8,4,17,0,17,30,10.0,30,0,809,40,0")
    (tmp_path / "MiD2023_Wege.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")


def _sources(result):
    persons = result.persons
    return {(int(h), int(p)): (int(sh), int(sp)) for h, p, sh, sp in
            zip(persons["H_ID"], persons["P_ID"], persons["source_H_ID"], persons["source_P_ID"])}


def test_student_key_changes_only_student_targets_on_a_clean_fixture(tmp_path):
    """A clean fixture (no unfillable donor, no weekend member in a weekday household, every re-drawn source
    realisable): the draw count is the same with the key on, so the persons of households without a student
    target and every person with a realisable own plan keep today's source, and the students re-drawn get
    the only realisable student donor. The members of the weekend student's own household are the one
    exception (they pair with the donor household's members) and are not asserted."""
    _write_student_fixture(tmp_path)
    student_donor = (2, 1)
    off_student_source = set()
    for seed in (1, 2, 3, 4, 5, 6, 7, 8):
        off = cd.build_completed_donor(tmp_path, random_seed=seed, seed_day_filter=None, weekend_plan_match_on=True)
        on = cd.build_completed_donor(tmp_path, random_seed=seed, seed_day_filter=None, weekend_plan_match_on=True,
                                      donor_match_student_status=True)
        s_off, s_on = _sources(off), _sources(on)
        unchanged = [(1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2), (5, 2)]
        assert {k: s_on[k] for k in unchanged} == {k: s_off[k] for k in unchanged}
        assert s_on[(4, 1)] == student_donor and s_on[(5, 1)] == student_donor
        off_student_source.add(s_off[(4, 1)])
        assert on.weekend_report.student_counts["household_pairs"] == weekend_plan_match.StudentMatchCounts(1, 1, 0)
        diary = on.diary_report.student_counts
        assert diary.n_student_targets >= 1 and diary.n_non_student_donor == 0   # primary path only
        assert off.weekend_report.student_counts is None and off.diary_report.student_counts is None
    assert off_student_source != {student_donor}    # the key changes the weekend student's donor for some seed


def test_student_switch_default_is_off_and_a_warn_bound_changes_nothing_when_off(tmp_path):
    # Compares the function default with an explicit False (plus a warn bound) in the SAME code, so it
    # proves the default and the bound's irrelevance when off, not identity with the build before A1. That
    # identity is pinned by test_build_completed_donor_off_matches_pre_task_inline_pipeline (an inline
    # reference pipeline that passes no student argument).
    _write_student_fixture(tmp_path)
    default = cd.build_completed_donor(
        tmp_path, random_seed=3, seed_day_filter=None, weekend_plan_match_on=True,
        trace_path=tmp_path / "w_default.parquet", diary_trace_path=tmp_path / "d_default.parquet")
    explicit = cd.build_completed_donor(
        tmp_path, random_seed=3, seed_day_filter=None, weekend_plan_match_on=True,
        donor_match_student_status=False, student_fallback_warn_share=0.1,
        trace_path=tmp_path / "w_off.parquet", diary_trace_path=tmp_path / "d_off.parquet")
    pd.testing.assert_frame_equal(default.persons, explicit.persons)
    pd.testing.assert_frame_equal(default.households, explicit.households)
    assert default.weekend_report == explicit.weekend_report and default.diary_report == explicit.diary_report
    for name in ("w", "d"):
        assert (tmp_path / f"{name}_default.parquet").read_bytes() == (tmp_path / f"{name}_off.parquet").read_bytes()


def _student_execute_config(tmp_path, **extra):
    config = {
        "braunschweig.population.popsim.mid_raw_path": str(tmp_path / "mid"),
        "random_seed": 3, "braunschweig.population.popsim.seed_day_filter": "default",
        "braunschweig.population.popsim.weekend_plan_match": True,
        "braunschweig.population.popsim.diary_plan_match": True,
        "braunschweig.population.popsim.exclude_holiday_plan_sources": True,
        "braunschweig.population.popsim.exclude_rbw_legs": True,
        "braunschweig.population.popsim.drop_leading_arrive_home_leg": True,
    }
    config.update(extra)
    return config


def test_student_counts_reach_the_run_info_only_when_the_switch_is_on(tmp_path):
    from braunschweig.popsim.stage.config_keys import KEY_DONOR_MATCH_STUDENT_STATUS
    (tmp_path / "mid").mkdir()
    _write_student_fixture(tmp_path / "mid")
    infos = {}
    for state in (False, True):
        cache = tmp_path / f"cache_{state}"
        cache.mkdir()
        ctx = _FakeContext(_student_execute_config(tmp_path, **{KEY_DONOR_MATCH_STUDENT_STATUS: state}), cache)
        cd.execute(ctx)
        infos[state] = {k: v for k, v in ctx.info.items() if k.startswith("donor_match_student_")}
    assert infos[False] == {}
    on = infos[True]
    assert on["donor_match_student_household_pairs_targets"] == 1
    assert on["donor_match_student_household_pairs_student_donor_share"] == 1.0
    assert on["donor_match_student_household_pairs_fallback_share"] == 0.0
    assert on["donor_match_student_person_fallback_targets"] == 0
    assert on["donor_match_student_person_fallback_fallback_share"] is None      # no target: no share
    assert on["donor_match_student_diary_plan_match_targets"] >= 1
    assert set(on) == {f"donor_match_student_{p}_{suffix}" for p in cd.STUDENT_RUN_INFO_PATHS
                       for suffix in ("targets", "student_donor_share", "fallback_share")}


def test_completed_donor_configure_declares_the_student_keys():
    from braunschweig.popsim.stage import config_keys
    ctx = _RecordingConfigureContext()
    cd.configure(ctx)
    assert ctx.calls[config_keys.KEY_DONOR_MATCH_STUDENT_STATUS] is True
    # the warn bound is declared (synpp needs it for execute); None = report only, no bound invented
    assert config_keys.KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE in ctx.calls
    assert ctx.calls[config_keys.KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE] is None
    # the bound only sets a log level: volatile, so changing it rebuilds neither the donor nor PopulationSim;
    # the student status key changes donors and must stay in the hash
    assert config_keys.KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE in ctx.volatile
    assert config_keys.KEY_DONOR_MATCH_STUDENT_STATUS not in ctx.volatile


@pytest.mark.parametrize("value, ok", [(None, True), (0, True), (0.4, True), (1, True),
                                       (-0.01, False), (1.01, False), ("high", False), (float("nan"), False),
                                       (True, False), (False, False)])   # a YAML boolean is not a share
def test_completed_donor_configure_requires_a_student_warn_share_in_zero_one(value, ok):
    from braunschweig.popsim.stage import config_keys
    key = config_keys.KEY_DONOR_MATCH_STUDENT_FALLBACK_WARN_SHARE
    ctx = _RecordingConfigureContext({key: value})
    if ok:
        cd.configure(ctx)
    else:
        with pytest.raises(ValueError, match="donor_match_student_fallback_warn_share"):
            cd.configure(ctx)


def test_completed_donor_uses_retained_wege_to_pair_whole_household(tmp_path):
    _write_mid_attribute_fixture(tmp_path)
    for table in ("Haushalte", "Personen", "Wege"):
        path = tmp_path / f"MiD2023_{table}.csv"
        frame = pd.read_csv(path)
        frame = frame[frame["H_ID"] != 1].copy()
        if table == "Personen":
            frame.loc[(frame["H_ID"] == 3) & (frame["P_ID"] == 2), "P_FSCHEIN"] = 2
        if table == "Wege":
            frame["pkw_fmf"] = np.where(
                (frame["H_ID"] == 2) & (frame["P_ID"] == 2), 3, 2,
            )
        frame.to_csv(path, index=False)

    trace_path = tmp_path / "weekend.parquet"
    result = cd.build_completed_donor(
        tmp_path, random_seed=1234, seed_day_filter=None, weekend_plan_match_on=True,
        donor_match_education_role=True, trace_path=trace_path,
    )

    trace = pd.read_parquet(trace_path).set_index(["H_ID", "P_ID"])
    assert result.weekend_report.n_hh_matched == 1
    assert result.diary_report.n_remapped == 0
    assert trace.loc[(3, 2), "plan_source_P_ID"] == 1
    assert trace.loc[(3, 1), "plan_source_P_ID"] == 2
    assert trace.loc[(3, 2), "hh_jointly_observed"]
