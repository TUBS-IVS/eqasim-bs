"""Tests for the ``braunschweig.popsim.stage`` synpp cache-validation token.

The popsim stage had NO ``validate()`` hook before issue #267. synpp's
``get_stage_hash`` hashes only the stage module's OWN source, so a change
confined to a helper -- one of the ``stage`` package's submodules, or one of the
``braunschweig.popsim.mid`` modules that actually build the seed, controls and
batch folders -- left the stage hash untouched and the stale cached stage output
was silently reused. That is the documented synpp helper trap and a
scientific-correctness hazard, so these tests pin the properties the hook must
have:

- the token is a STABLE structured token, one semantic sha256 digest per module (a
  stable token is what keeps the cache usable at all),
- the token CHANGES when the source of ANY listed helper changes (otherwise the
  hook does not close the trap),
- ``_HELPER_MODULES`` really covers the ``braunschweig.popsim.mid`` package, the
  ``braunschweig.popsim.sources`` donor adapters, the stage package's own
  submodules AND the other first-party helper modules the stage imports at module
  level, so a future edit that DROPS coverage fails loudly here instead of
  silently re-opening the gap,
- the DEFERRED dependencies named in ``_DEFERRED_HELPER_MODULE_NAMES`` are all
  importable and really contribute to the digest; which names that tuple must hold
  is decided by the stage's import closure and gated in
  tests/test_audit_synpp_helper_hash.py (ADR-0136), not by a literal copy here,
- every submodule DISCOVERED on disk under the three enumerated packages is covered
  by ONE of the two mechanisms, so a helper ADDED later cannot stay silently
  uncovered even when it is only imported dynamically,
- the enriched stage is not hashed as a package: this stage calls one helper of it,
  imported from its submodule,
- and the only synpp stages listed are the documented stages this one runs as
  libraries, declared or not: a declared edge carries a stage's OUTPUT, and under
  content-addressed validity an unchanged output spares this stage, so the edge
  never covers library code this stage runs itself (ADR-0194).

The "source changed" case is simulated by monkeypatching ``inspect.getsource``
for ONE listed module; no file on disk is written or modified, and nothing
depends on external data, so the tests are deterministic and side-effect free.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from braunschweig.popsim import stage, tool_version

# The eight submodules of the mid package plus its ``__init__``. Written out
# literally (not derived from _HELPER_MODULES) so this list is an independent
# statement of what MUST be covered: a coverage gap in the stage cannot hide by
# also disappearing from the expectation.
EXPECTED_MID_MODULE_NAMES = (
    "braunschweig.popsim.mid",
    "braunschweig.popsim.mid.batch_folders",
    "braunschweig.popsim.mid.control_cells",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.popsim.mid.donor",
    "braunschweig.popsim.mid.donor_stratification",
    "braunschweig.popsim.mid.kreis_controls",
    "braunschweig.popsim.mid.participation",
    "braunschweig.popsim.mid.seed_loading",
)

EXPECTED_STAGE_SUBMODULE_NAMES = (
    "braunschweig.popsim.stage.batch_cache",
    "braunschweig.popsim.stage.cell_attributes",
    "braunschweig.popsim.stage.config_keys",
    "braunschweig.popsim.stage.controls_builder",
    "braunschweig.popsim.stage.source_resolution",
    "braunschweig.popsim.stage.tilt_columns",
)

# The donor-adapter package enumerated ONE level deep: its registry ``__init__``
# plus every adapter submodule. The ``__init__`` alone is only the name -> adapter
# registry; the seed build, donor loading and attribute mapping that shape the
# stage's result live in the adapters, so all of them must be covered. Since #287
# the ENTD adapter is a facade over seven siblings, and those siblings -- not
# ``entd`` itself -- now hold that behaviour, so they belong here too.
EXPECTED_SOURCES_MODULE_NAMES = (
    "braunschweig.popsim.sources",
    "braunschweig.popsim.sources.base",
    "braunschweig.popsim.sources.entd",
    "braunschweig.popsim.sources.entd_attributes",
    "braunschweig.popsim.sources.entd_diary_matching",
    "braunschweig.popsim.sources.entd_donor",
    "braunschweig.popsim.sources.entd_schema",
    "braunschweig.popsim.sources.entd_seed",
    "braunschweig.popsim.sources.entd_trips",
    "braunschweig.popsim.sources.entd_vocabulary",
    "braunschweig.popsim.sources.mid",
)

# The remaining first-party, NON-STAGE modules the stage package imports at
# module level (directly or, for ``sources``, via a submodule). Also written out
# literally, for the same reason as the lists above.
EXPECTED_OTHER_HELPER_MODULE_NAMES = (
    "braunschweig.data.mid.income_by_size",
    "braunschweig.data.mid.income_by_status",
    "braunschweig.popsim.assembly",
    "braunschweig.popsim.batch",
    "braunschweig.popsim.income",
    "braunschweig.popsim.income_kreis_control",
    "braunschweig.popsim.income_spatial_tilt",
    "braunschweig.popsim.plausibility",
    "braunschweig.popsim.passenger_availability",
    "braunschweig.popsim.prepared_cells",
)

# The modules that ARE synpp stages (``configure`` + ``execute``) yet MUST be
# covered, because this stage runs their code as plain function libraries. For the
# undeclared ones no DAG edge exists at all; for a declared one (regiostar, whose
# ars_to_ags8 the enriched economic-status helper calls) the edge carries its output
# only, and an unchanged output spares this stage (ADR-0194). Either way this token
# is the ONLY mechanism that can see a change in their code.
# ``household_size`` is imported at MODULE level for ``kreis_household_stats``, so
# it is covered as a module OBJECT in ``_HELPER_MODULES``; the other four are reached
# through helpers (the census income-class map of the enriched economic-status
# helper, and the eqasim donor matching with the two HTS cleaners it imports), so
# they are covered by dotted NAME. Named explicitly so a further synpp stage cannot
# silently join the token: adding one has to be a visible edit to this tuple.
STAGE_LIBRARY_MODULE_NAMES = (
    "braunschweig.data.census.household_size",
    "braunschweig.data.census.household_income",
    "data.hts.entd.cleaned",
    "synthesis.population.matched",
    "braunschweig.data.bbsr.regiostar",
)

# The one helper this stage takes from the enriched stage, and the stage package it
# lives in. ``_apply_housing_tenure`` is imported from ``enriched.housing_tenure``
# directly: importing it through the package would put the whole enriched stage into
# this token although this stage runs one function of it (ADR-0136).
ENRICHED_HELPER_MODULE_NAME = "braunschweig.synthesis.population.enriched.housing_tenure"
ENRICHED_STAGE_PACKAGE_NAME = "braunschweig.synthesis.population.enriched"

# A few DEFERRED names whose source change must be seen by the token, one per kind of
# entry: a direct function-level import (``control_spec`` owns the control catalog),
# the enriched helper, a module reached only through a helper, and an undeclared
# upstream stage reached that way. That EVERY name is hashed, in order, is pinned by
# test_validate_hashes_exactly_the_listed_modules_in_order.
REPRESENTATIVE_DEFERRED_MODULE_NAMES = (
    "braunschweig.popsim.control_spec",
    ENRICHED_HELPER_MODULE_NAME,
    "braunschweig.popsim.expand",
    "synthesis.population.matched",
)

# Packages whose submodules must ALL appear in _HELPER_MODULES. Discovered
# dynamically (see test_every_discovered_submodule_is_covered_by_one_of_the_two_mechanisms) so a
# helper module ADDED later cannot stay unlisted. Enumerated one level deep only,
# matching the token's own documented bound.
DYNAMICALLY_ENUMERATED_PACKAGE_NAMES = (
    "braunschweig.popsim.stage",
    "braunschweig.popsim.mid",
    "braunschweig.popsim.sources",
)

HEX_DIGITS = set("0123456789abcdef")

# validate() reads the project directory (the tracked default, repository-relative) to pin the
# locked PopulationSim commit; the helper-source tests below do not vary it.
_DATA_ROOT = tool_version.REPO_ROOT / "eqasim-data" / "data"


_SETTINGS = Path(__file__).resolve().parent / "data" / "popsim_validate_token" / "settings.yaml"
_POPSIM_CONFIGS = tool_version.REPO_ROOT / "environments" / "populationsim" / "configs"
_LOGGING = _POPSIM_CONFIGS / "logging.yaml"
_CONTROLS = _POPSIM_CONFIGS / "controls_open.csv"
# Any executable file passes ``shutil.which``: the tests need no installed ``uv``.
_FAKE_UV = sys.executable


def _context(data_path=_DATA_ROOT, popsimprep_dir="environments/populationsim",
             settings_path=_SETTINGS, school_age=True, own_work="on", source="mid", own_work_split=False,
             own_work_split_apprentices=False, income_balance=True, logging_path=_LOGGING,
             controls_path=_CONTROLS, controls_source="csv", uv_path=_FAKE_UV):
    """The keys ``validate()`` reads: the project dir, ``data_path``, the settings, logging and controls
    files, the ``uv`` executable and the role mix table of the student education role split (ADR-0228)."""
    values = {stage.KEY_POPSIMPREP: str(popsimprep_dir), "data_path": str(data_path),
              stage.KEY_SCHOOL_AGE: school_age,
              stage.KEY_PLACEMENT_INCOME: True,
              stage.KEY_INCOME_BALANCE: income_balance,
              stage.KEY_SOURCE: source,
              stage.KEY_OWN_WORK_BY_STATUS_CONTROL: own_work,
              stage.KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT: own_work_split,
              stage.KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES: own_work_split_apprentices,
              stage.KEY_SETTINGS: str(settings_path),
              stage.KEY_LOGGING: None if logging_path is None else str(logging_path),
              stage.KEY_CONTROLS: None if controls_path is None else str(controls_path),
              stage.KEY_CONTROLS_SOURCE: controls_source,
              stage.KEY_UV: uv_path,
              stage.KEY_STUDENT_EDUCATION_ROLE_MIX_PATH: stage.DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH}
    return SimpleNamespace(config=lambda key: values[key])


_CONTEXT = _context()


@pytest.fixture(scope="module")
def baseline_token():
    """Token of the unmodified stage. Each change and its reversal still call validate()."""
    return stage.validate(_CONTEXT)


def _discovered_submodule_names(package_name: str) -> list[str]:
    """Dotted names of every direct submodule of ``package_name``.

    Uses ``pkgutil.iter_modules`` on the package's ``__path__``, i.e. one level
    deep only (no recursion), mirroring how ``_HELPER_MODULES`` bounds itself.
    Dynamic enumeration is deliberate HERE and forbidden in the token itself:
    the token must stay an explicit literal list so every coverage change is a
    visible diff, while this test needs discovery precisely to catch a module
    that was added to a package but never added to that list.
    """
    package = importlib.import_module(package_name)
    return [
        f"{package_name}.{info.name}"
        for info in pkgutil.iter_modules(package.__path__)
    ]


def _covered_module_names() -> set[str]:
    """Dotted names of every module the token hashes, via EITHER mechanism.

    ``_HELPER_MODULES`` holds module objects (module-level imports),
    ``_DEFERRED_HELPER_MODULE_NAMES`` dotted strings (function-level imports). Both
    end up in the same digest, so a test that asks "is this module covered at all?"
    must look at the union; tests that pin WHICH mechanism covers a given module
    inspect the individual tuples instead.
    """
    return {module.__name__ for module in stage._HELPER_MODULES}.union(
        stage._DEFERRED_HELPER_MODULE_NAMES
    )


# ---------------------------------------------------------------------------
# token shape and stability
# ---------------------------------------------------------------------------

def test_validate_returns_a_stable_structured_token(baseline_token):
    """Two calls must return the SAME structured token (``format`` 2, one digest per module).

    An unstable token would devalidate the cached stage output on every run,
    which is as wrong as never devalidating it.
    """
    first = baseline_token
    second = stage.validate(_CONTEXT)

    assert first == second
    assert first["format"] == 2
    assert first["modules"]
    assert all(len(digest) == 64 and set(digest) <= HEX_DIGITS for digest in first["modules"].values())


def test_validate_covers_exactly_the_listed_modules(baseline_token):
    """The token must hold one digest per module of BOTH listed sets, and nothing else.

    ``_HELPER_MODULES`` (module objects) and ``_DEFERRED_HELPER_MODULE_NAMES`` (dotted
    names, imported lazily). The expectation is recomputed FROM those two tuples, so this
    pins the hashing rule (the key set), not which modules are covered. The covered set
    is gated on the stage's import closure in tests/test_audit_synpp_helper_hash.py.
    """
    expected = {module.__name__ for module in stage._HELPER_MODULES} | {
        importlib.import_module(name).__name__ for name in stage._DEFERRED_HELPER_MODULE_NAMES}

    assert set(baseline_token["modules"]) == expected


# ---------------------------------------------------------------------------
# the token must react to a helper source change
# ---------------------------------------------------------------------------

def _assert_isolated_source_changes(monkeypatch, baseline_token, targets):
    """Edit each helper alone. The next probe also checks that the previous digest recovered."""
    original_source = inspect.getsource
    baseline = baseline_token["modules"]
    for target in targets:
        def edited_source(module):
            source = original_source(module)
            return source + "\nZ_PROBE = 1\n" if module is target else source

        with monkeypatch.context() as patch:
            patch.setattr(inspect, "getsource", edited_source)
            changed = stage.validate(_CONTEXT)
        digests = changed["modules"]
        assert changed == {**baseline_token, "modules": digests}
        assert digests.keys() == baseline.keys()
        assert {name for name in baseline if digests[name] != baseline[name]} == {target.__name__}

    assert stage.validate(_CONTEXT) == baseline_token


def test_validate_token_changes_when_a_listed_helper_source_changes(monkeypatch, baseline_token):
    by_name = {module.__name__: module for module in stage._HELPER_MODULES}
    names = ("braunschweig.popsim.stage.controls_builder", "braunschweig.popsim.mid.donor",
             "braunschweig.popsim.mid.seed_loading", "braunschweig.popsim.mid")
    _assert_isolated_source_changes(monkeypatch, baseline_token, [by_name[name] for name in names])


def _project_with_locked_commit(tmp_path, commit):
    lock_text = (tool_version.REPO_ROOT / "environments" / "populationsim" / "uv.lock").read_text(
        encoding="utf-8")
    old_commit = tool_version.expected_populationsim_commit(
        tool_version.REPO_ROOT / "environments" / "populationsim")
    (tmp_path / "uv.lock").write_text(lock_text.replace(old_commit, commit), encoding="utf-8")
    return _context(popsimprep_dir=tmp_path)


def test_validate_token_changes_when_the_locked_populationsim_commit_changes(tmp_path):
    """A re-lock to another fork commit under the same version string must devalidate the cache.

    synpp serves a cached stage output without running ``execute`` (and its environment
    check) while the token is unchanged, so the locked commit has to be part of the token.
    """
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()

    token_a = stage.validate(_project_with_locked_commit(first, "a" * 40))
    token_b = stage.validate(_project_with_locked_commit(second, "b" * 40))

    assert token_a != token_b
    assert stage.validate(_project_with_locked_commit(first, "a" * 40)) == token_a


def test_validate_raises_when_the_project_has_no_usable_lock(tmp_path):
    # No silent fallback: a token without the commit would let a stale cache through.
    with pytest.raises(RuntimeError, match="uv.lock"):
        stage.validate(_context(popsimprep_dir=tmp_path))


def test_a_comment_edit_to_a_helper_keeps_the_token(monkeypatch, baseline_token):
    """A comment-only edit of a listed helper must NOT devalidate the stage (the point of #344)."""
    target_module = stage._HELPER_MODULES[0]
    real_getsource = inspect.getsource

    def fake_getsource(object_):
        if object_ is target_module:
            return real_getsource(object_) + "\n# probe comment\n"
        return real_getsource(object_)

    monkeypatch.setattr(inspect, "getsource", fake_getsource)

    assert stage.validate(_CONTEXT) == baseline_token


# ---------------------------------------------------------------------------
# the deferred (function-level) first-party dependencies
# ---------------------------------------------------------------------------

def test_deferred_helper_modules_are_all_importable():
    """Every deferred name must import and expose retrievable source.

    ``validate()`` resolves these lazily at RUN time; if one cannot be imported it
    raises rather than skipping the module, so an unimportable name here would
    break every run instead of quietly shrinking the token. Catch that at test
    time.
    """
    for module_name in stage._DEFERRED_HELPER_MODULE_NAMES:
        module = importlib.import_module(module_name)
        assert module.__name__ == module_name
        assert inspect.getsource(module).strip(), f"no source for {module_name}"


def test_validate_token_changes_when_a_deferred_helper_source_changes(monkeypatch, baseline_token):
    names = REPRESENTATIVE_DEFERRED_MODULE_NAMES
    assert set(names) <= set(stage._DEFERRED_HELPER_MODULE_NAMES)
    _assert_isolated_source_changes(monkeypatch, baseline_token, [importlib.import_module(name) for name in names])


def test_deferred_names_do_not_duplicate_the_module_level_helpers():
    """No module may be covered twice, once per mechanism.

    A name in both tuples would be hashed twice and, worse, would hide a mistake
    about WHICH mechanism covers it (module object vs lazy dotted name).
    """
    listed = {module.__name__ for module in stage._HELPER_MODULES}
    overlap = sorted(listed.intersection(stage._DEFERRED_HELPER_MODULE_NAMES))

    assert not overlap, (
        "modules covered by BOTH _HELPER_MODULES and _DEFERRED_HELPER_MODULE_NAMES: "
        f"{overlap}"
    )
    assert len(stage._DEFERRED_HELPER_MODULE_NAMES) == len(
        set(stage._DEFERRED_HELPER_MODULE_NAMES)
    ), "duplicate entries in _DEFERRED_HELPER_MODULE_NAMES"


def test_validate_raises_naming_the_module_when_a_deferred_import_fails(monkeypatch):
    """A broken deferred dependency must be LOUD, never silently unhashed.

    Swallowing the failure would drop that module from the token exactly when its
    code is broken, i.e. keep the stale cached output alive at the worst possible
    moment (CLAUDE.md: no silent fallbacks). The raised message must name the
    module so the failure is diagnosable without a debugger.
    """
    target_module_name = stage._DEFERRED_HELPER_MODULE_NAMES[0]
    real_import_module = importlib.import_module

    def fake_import_module(name, *args, **kwargs):
        if name == target_module_name:
            raise ImportError("simulated broken deferred dependency")
        return real_import_module(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", fake_import_module)

    with pytest.raises(RuntimeError) as error_info:
        stage.validate(_CONTEXT)

    assert target_module_name in str(error_info.value)
    assert isinstance(error_info.value.__cause__, ImportError)


# ---------------------------------------------------------------------------
# coverage of the listed helper modules
# ---------------------------------------------------------------------------

def test_helper_modules_cover_the_mid_package():
    """Every ``braunschweig.popsim.mid`` module must be hashed.

    The mid package holds the seed / donor / control / batch-folder logic
    ``execute()`` orchestrates, so dropping it from ``_HELPER_MODULES`` would
    re-open the cache-correctness gap this hook exists to close.
    """
    listed = [module.__name__ for module in stage._HELPER_MODULES]

    missing = [name for name in EXPECTED_MID_MODULE_NAMES if name not in listed]
    assert not missing, f"mid modules missing from _HELPER_MODULES: {missing}"


def test_helper_modules_cover_this_packages_submodules():
    """Every submodule of the stage package must be hashed as well."""
    listed = [module.__name__ for module in stage._HELPER_MODULES]

    missing = [
        name for name in EXPECTED_STAGE_SUBMODULE_NAMES if name not in listed
    ]
    assert not missing, f"stage submodules missing from _HELPER_MODULES: {missing}"


def test_helper_modules_cover_the_sources_package_one_level_deep():
    """The donor-adapter package must be covered ``__init__`` + submodules.

    Listing only ``braunschweig.popsim.sources`` covers the small name -> adapter
    registry but NOT the adapters themselves, where the seed build, donor loading
    and attribute mapping live (``sources.mid`` is the default MiD path). An edit
    confined to an adapter would then leave the token unchanged and the stale
    cached stage output would be reused -- exactly the trap the hook closes.
    """
    listed = [module.__name__ for module in stage._HELPER_MODULES]

    missing = [
        name for name in EXPECTED_SOURCES_MODULE_NAMES if name not in listed
    ]
    assert not missing, f"sources modules missing from _HELPER_MODULES: {missing}"


def test_the_stage_libraries_are_covered_by_one_of_the_two_mechanisms():
    """The synpp-stage libraries must be covered.

    All of them are synpp stages whose code this stage runs as a plain function
    library; neither synpp's own stage hashing nor a declared DAG edge (which
    carries output, not code; ADR-0194) brings their source into this stage's
    cache key. If one is dropped from BOTH tuples, an edit to it (for example
    to ``kreis_household_stats`` or ``match_donors``) silently reuses stale output --
    fail loudly here.
    """
    covered = _covered_module_names()

    missing = [
        name for name in STAGE_LIBRARY_MODULE_NAMES if name not in covered
    ]
    assert not missing, (
        "synpp-stage libraries missing from both _HELPER_MODULES and "
        f"_DEFERRED_HELPER_MODULE_NAMES: {missing}"
    )


def test_household_size_is_a_module_object_and_the_enriched_helper_a_dotted_name():
    """Each library sits in the tuple its import site dictates, and the enriched stage
    package itself stays out of the token.

    ``braunschweig.data.census.household_size`` is imported at MODULE level (for
    ``kreis_household_stats``), so it belongs in ``_HELPER_MODULES``.
    ``_apply_housing_tenure`` is imported at FUNCTION level from
    ``enriched.housing_tenure`` (``_apply_housing_tenure_parity``), so that submodule
    is a dotted NAME. Importing the helper through the enriched package instead would
    make every edit to the enriched stage devalidate this, the most expensive, stage.
    """
    module_objects = {module.__name__ for module in stage._HELPER_MODULES}
    covered = _covered_module_names()

    assert "braunschweig.data.census.household_size" in module_objects
    assert ENRICHED_HELPER_MODULE_NAME in stage._DEFERRED_HELPER_MODULE_NAMES
    assert ENRICHED_STAGE_PACKAGE_NAME not in covered


def test_every_discovered_submodule_is_covered_by_one_of_the_two_mechanisms():
    """A helper module ADDED to a covered package must also be covered.

    The literal expectation lists above catch a module being REMOVED from the
    token; they cannot catch a NEW submodule that is never added to it (the token
    would then silently miss it and the trap re-opens for that module only).
    ``pkgutil.iter_modules`` discovers what is actually on disk, so adding a
    submodule to any of these packages without covering it -- as a module object or
    as a dotted name, whichever its import site dictates -- fails here.
    """
    covered = _covered_module_names()

    uncovered = []
    for package_name in DYNAMICALLY_ENUMERATED_PACKAGE_NAMES:
        discovered = _discovered_submodule_names(package_name)
        assert discovered, f"no submodules discovered under {package_name}"
        uncovered.extend(name for name in discovered if name not in covered)

    assert not uncovered, (
        "submodules discovered on disk but absent from both _HELPER_MODULES and "
        "_DEFERRED_HELPER_MODULE_NAMES (add them explicitly to the right tuple): "
        f"{sorted(uncovered)}"
    )


def test_helper_modules_cover_the_other_first_party_helpers():
    """The non-stage first-party helpers imported at module level must be hashed.

    ``execute()`` / ``configure()`` also depend on module-level imports outside
    this package and outside ``braunschweig.popsim.mid`` (the income tables, the
    persons assembly, the PopulationSim batch runner, the income helpers, the
    plausibility checks, the prepared-cells loader, the donor-source registry).
    A change confined to any of them must devalidate the cached stage output, so
    dropping one from ``_HELPER_MODULES`` has to fail here.
    """
    listed = [module.__name__ for module in stage._HELPER_MODULES]

    missing = [
        name for name in EXPECTED_OTHER_HELPER_MODULE_NAMES if name not in listed
    ]
    assert not missing, f"first-party helpers missing from _HELPER_MODULES: {missing}"


def test_helper_modules_contains_no_synpp_stage():
    """Only the documented stage libraries may be synpp stages.

    A synpp stage this stage only DECLARES (``context.stage(...)`` in ``configure``)
    and never imports reaches it as output through the declared edge; hashing its
    source here would add cache churn without closing any gap, so this assertion
    keeps such a module out. BOTH tuples are checked, because the mechanism a module
    is covered by follows its import site.

    The exceptions in ``STAGE_LIBRARY_MODULE_NAMES`` are allowed because this stage
    runs their code as plain function libraries, declared or not, so the token is
    the only mechanism that can see a change in it (ADR-0194; see
    ``test_the_stage_libraries_are_covered_by_one_of_the_two_mechanisms``).
    They are named explicitly rather than waved through by a predicate, so a further
    synpp stage joining the token has to be justified in a visible edit here
    instead of slipping in silently.
    """
    covered_modules = [module for module in stage._HELPER_MODULES] + [
        importlib.import_module(name)
        for name in stage._DEFERRED_HELPER_MODULE_NAMES
    ]
    stages = [
        module.__name__ for module in covered_modules
        if hasattr(module, "configure") and hasattr(module, "execute")
    ]

    unexpected = [
        name for name in stages
        if name not in STAGE_LIBRARY_MODULE_NAMES
    ]

    assert not unexpected, (
        "synpp stages must not be covered by the token unless they are an "
        f"documented library dependency: {unexpected}"
    )


def test_helper_modules_has_no_duplicates():
    """A module listed twice would double-hash it and hide a coverage mistake."""
    listed = [module.__name__ for module in stage._HELPER_MODULES]

    assert len(listed) == len(set(listed)), f"duplicate entries in _HELPER_MODULES: {listed}"


def test_validate_token_follows_the_lock_text_not_its_line_endings(tmp_path):
    """The whole lock (ortools, numpy, ...) is part of the token, a CRLF checkout is not a change."""
    lock_text = (tool_version.REPO_ROOT / "environments" / "populationsim" / "uv.lock").read_text(
        encoding="utf-8")
    assert 'name = "ortools"' in lock_text
    variants = {
        "lf": lock_text,
        "crlf": lock_text.replace("\n", "\r\n"),
        "other_ortools": lock_text.replace(
            'name = "ortools"\nversion = "', 'name = "ortools"\nversion = "0.0.'),
    }
    tokens = {}
    for name, text in variants.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "uv.lock").write_bytes(text.encode("utf-8"))
        tokens[name] = stage.validate(_context(popsimprep_dir=directory))

    assert tokens["lf"] == tokens["crlf"]
    assert tokens["lf"] != tokens["other_ortools"]


# ---------------------------------------------------------------------------
# committed data files read at execute() time
# ---------------------------------------------------------------------------

def _registry_target_relpaths():
    from braunschweig.popsim import kreis_attribute_control
    return [control.target_csv_relpath for control in kreis_attribute_control.REGISTRY]


@pytest.fixture
def data_copy(tmp_path):
    """A throw-away ``data_path`` holding copies of exactly the files validate() hashes.

    Only those files: on a full-data machine the same folders also hold GB of local-only cell
    parquets and MiD microdata.
    """
    for relpath in [*_registry_target_relpaths(), *stage._COMMITTED_DATA_FILES,
                    "braunschweig/srv/srv2023_income5_by_kreis.csv",
                    stage.school_age.RELATIVE_PATH,
                    stage.DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH,
                    stage.OWN_WORK_WEEKDAY_FACTORS_RELPATH,
                    stage.OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH]:
        destination = tmp_path / relpath
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_DATA_ROOT / relpath, destination)
    return tmp_path


def test_own_work_target_digest_only_for_active_mid_control(data_copy):
    table = "braunschweig/targets/target2026_own_work_by_status_by_kreis.csv"
    target = data_copy / table
    before = stage.validate(_context(data_copy))["files"]
    assert table in before
    target.write_bytes(target.read_bytes() + b"# changed\n")
    assert stage.validate(_context(data_copy))["files"][table] != before[table]
    target.unlink()
    assert table not in stage.validate(_context(data_copy, own_work="off"))["files"]
    assert table not in stage.validate(_context(data_copy, source="entd"))["files"]
    with pytest.raises(RuntimeError, match="own_work_by_status"):
        stage.validate(_context(data_copy))


def test_own_work_weekday_factor_digest_only_while_the_split_is_used(data_copy):
    """#419 rule b: the factor table enters the token only with the own-work control on AND the
    split on; with the split off the token is the one of the unsplit entry."""
    table = stage.OWN_WORK_WEEKDAY_FACTORS_RELPATH
    target = data_copy / table
    plain = stage.validate(_context(data_copy))["files"]
    split = stage.validate(_context(data_copy, own_work_split=True))["files"]
    assert table not in plain and split == {**plain, table: split[table]}
    assert table not in stage.validate(_context(data_copy, own_work="off", own_work_split=True))["files"]
    target.write_bytes(target.read_bytes() + b"# changed\n")
    assert stage.validate(_context(data_copy, own_work_split=True))["files"][table] != split[table]
    target.unlink()
    assert stage.validate(_context(data_copy))["files"] == plain
    with pytest.raises(RuntimeError, match="own_work_weekday_loss_split"):
        stage.validate(_context(data_copy, own_work_split=True))


def test_apprentice_factor_digest_only_with_both_splits(data_copy):
    table = stage.OWN_WORK_APPRENTICE_WEEKDAY_FACTORS_RELPATH
    main = stage.validate(_context(data_copy, own_work_split=True))["files"]
    both = stage.validate(_context(data_copy, own_work_split=True, own_work_split_apprentices=True))["files"]
    assert table not in main and both == {**main, table: both[table]}
    assert table not in stage.validate(_context(data_copy, own_work_split_apprentices=True))["files"]


def test_income_shares_invalidate_only_the_enabled_mid_balance(data_copy):
    table = "braunschweig/srv/srv2023_income5_by_kreis.csv"
    initial = stage.validate(_context(data_copy))["files"][table]
    with (data_copy / table).open("ab") as stream:
        stream.write(b"# changed\n")
    assert stage.validate(_context(data_copy))["files"][table] != initial
    assert table not in stage.validate(_context(data_copy, income_balance=False))["files"]
    assert table not in stage.validate(_context(data_copy, source="entd"))["files"]


def test_school_age_table_is_required_only_by_the_enabled_control(data_copy):
    table = stage.school_age.RELATIVE_PATH
    assert table in stage.validate(_context(data_copy))["files"]
    (data_copy / table).unlink()
    assert table not in stage.validate(_context(data_copy, school_age=False))["files"]
    with pytest.raises(RuntimeError, match="school_age_kreis_control"):
        stage.validate(_context(data_copy))


def test_validate_token_follows_committed_data_file_content_not_line_endings(data_copy, baseline_token):
    """A changed committed table must devalidate a warm cache; a CRLF checkout must not.

    Without the ``files`` part, editing a Kreis target CSV left the token unchanged and a warm
    cache silently reused the old PopulationSim output. Line endings differ between a Windows
    and a Linux checkout of one commit, so they must not change the token.
    """
    target_relpaths = _registry_target_relpaths()
    assert target_relpaths
    baseline = stage.validate(_context(data_copy))

    assert set(target_relpaths) <= set(baseline["files"])
    assert baseline == baseline_token

    target = data_copy / target_relpaths[0]
    lf_text = target.read_bytes().replace(b"\r\n", b"\n")
    target.write_bytes(lf_text.replace(b"\n", b"\r\n"))
    assert stage.validate(_context(data_copy)) == baseline

    target.write_bytes(lf_text + b"# content change\n")
    changed = stage.validate(_context(data_copy))
    assert changed != baseline
    assert {rel for rel in baseline["files"] if changed["files"][rel] != baseline["files"][rel]} == {
        target_relpaths[0]}


def test_the_student_entry_inputs_are_hashed(data_copy):
    """The student entries (A3, ADR-0211) read the level table and four SrV tables at execute()
    time under the paths their readers own, and the role mix table under its CONFIGURED path
    (ADR-0228); the token must name those very paths, or a changed table would not devalidate a
    warm cache. The role mix is hashed by content: an edit under the same path changes the token."""
    from braunschweig.popsim import student_level, student_targets
    baseline = stage.validate(_context(data_copy))
    assert {student_level.STUDENT_LEVEL_TABLE_RELPATH, student_targets.REGIONAL_RELPATH,
            student_targets.AREA_RELPATH, student_targets.OTHER_ADULTS_RELPATH,
            student_targets.ROLE_SHARES_RELPATH,
            stage.DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH} <= set(baseline["files"])
    mix = data_copy / stage.DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH
    mix.write_bytes(mix.read_bytes() + b"# content change\n")
    changed = stage.validate(_context(data_copy))
    assert {rel for rel in baseline["files"] if changed["files"][rel] != baseline["files"][rel]} == {
        stage.DEFAULT_STUDENT_EDUCATION_ROLE_MIX_PATH}
    # Missing, the role mix is a wrong setting, not a lost committed file: the message names its key.
    mix.unlink()
    with pytest.raises(RuntimeError, match=re.escape(stage.KEY_STUDENT_EDUCATION_ROLE_MIX_PATH)):
        stage.validate(_context(data_copy))


@pytest.mark.parametrize("relpath", (
    _registry_target_relpaths()[0],                      # derived from the control registry
    "braunschweig/mid/mid2023_cars_by_rs7_haustyp.csv",  # a listed table outside the registry
))
def test_validate_raises_naming_a_missing_committed_data_file(data_copy, relpath):
    # No silent skip: a token without the file would let a stale cache through.
    (data_copy / relpath).unlink()

    with pytest.raises(RuntimeError, match=relpath.rsplit("/", 1)[1]):
        stage.validate(_context(data_copy))


def test_validate_token_follows_the_popsim_settings_file(tmp_path, baseline_token):
    """The settings file (tolerances, iterations, weight bounds) lives outside the repository.

    Its path is a config value, but an edit of its CONTENT under the same path left the token
    unchanged and a warm cache reused the old output. A missing file must raise.
    """
    settings = tmp_path / "settings.yaml"
    settings.write_bytes(_SETTINGS.read_bytes())
    baseline = stage.validate(_context(settings_path=settings))
    assert baseline == baseline_token

    settings.write_bytes(_SETTINGS.read_bytes().replace(b"100", b"50"))
    assert stage.validate(_context(settings_path=settings)) != baseline

    settings.unlink()
    with pytest.raises(RuntimeError, match="settings.yaml"):
        stage.validate(_context(settings_path=settings))


def test_validate_token_follows_the_controls_file_only_under_csv(tmp_path, baseline_token):
    """The controls file is a committed input the stage reads under ``csv``: an edit under the same path
    must devalidate a warm cache. Under ``catalog`` the file is never read, so it needs no path and no entry."""
    controls = tmp_path / "controls.csv"
    controls.write_bytes(_CONTROLS.read_bytes())
    baseline = stage.validate(_context(controls_path=controls))
    assert baseline == baseline_token and "controls_file" in baseline

    controls.write_bytes(_CONTROLS.read_bytes() + b"extra,1\n")
    assert stage.validate(_context(controls_path=controls)) != baseline

    catalog = stage.validate(_context(controls_source="catalog", controls_path=None))
    assert "controls_file" not in catalog


def test_validate_refuses_csv_without_a_controls_path():
    with pytest.raises(RuntimeError, match="controls_path"):
        stage.validate(_context(controls_path=None))


def test_validate_refuses_a_missing_logging_file(tmp_path):
    with pytest.raises(RuntimeError, match="logging_path"):
        stage.validate(_context(logging_path=tmp_path / "logging.yaml"))


def test_validate_refuses_a_uv_that_is_not_on_the_path():
    with pytest.raises(RuntimeError) as excinfo:
        stage.validate(_context(uv_path="no-such-uv-executable"))
    assert "uv_path" in str(excinfo.value) and "no-such-uv-executable" in str(excinfo.value)
