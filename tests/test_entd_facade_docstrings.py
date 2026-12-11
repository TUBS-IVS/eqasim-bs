"""Pin EntdSource's public surface after the facade docstring dedup (issue #295).

Context: ``braunschweig/popsim/sources/entd.py`` is a delegating class facade
(issue #267 split, PR #287). Until #295, every ``EntdSource`` method carried a
full docstring that was a byte-identical duplicate of the docstring on the
sibling module function it delegates to -- kept deliberately by #287 (a
byte-identical relocation) but a documentation-drift risk going forward (the
#267 programme found stale docstring claims repeatedly). #295 removed the
duplicate copy from the facade and instead forwards each method's ``__doc__``
from its delegate at import time (see the assignment block at the bottom of
``entd.py``), so ``help()`` / ``inspect.getdoc`` on the public adapter still
returns the full text without a second hand-maintained copy.

This test pins the property that change created and must never regress:

- every public ``EntdSource`` method still resolves to a NON-EMPTY docstring
  via :func:`inspect.getdoc` (an adapter whose ``help()`` output goes empty is
  a regression, not a cleanup -- this is the exact failure mode #295 warns
  against);
- the resolved docstring is byte-identical to the delegate function's own
  docstring (proving the forwarding wiring is intact, not just "some text");
- the eight method names and their ``inspect.signature`` stay exactly what
  PR #287 pinned (the facade's public surface must not regress).
"""

from __future__ import annotations

import inspect

import pandas as pd

from braunschweig.popsim.sources.entd import EntdSource
from braunschweig.popsim.sources.entd_attributes import (
    map_person_attributes as _map_person_attributes,
)
from braunschweig.popsim.sources.entd_donor import (
    cell_stratum as _cell_stratum,
    donor_stratum as _donor_stratum,
    load_donor as _load_donor,
)
from braunschweig.popsim.sources.entd_seed import (
    build_seed as _build_seed,
    built_seed_columns as _built_seed_columns,
    seed_columns as _seed_columns,
)
from braunschweig.popsim.sources.entd_trips import build_trips as _build_trips

# Method name -> the module-level delegate function it forwards to. This is
# the same mapping entd.py itself wires as the one-line delegation targets
# and the __doc__ forwarding assignments (issue #295).
_DELEGATE_BY_METHOD = {
    "seed_columns": _seed_columns,
    "built_seed_columns": _built_seed_columns,
    "build_seed": _build_seed,
    "load_donor": _load_donor,
    "map_person_attributes": _map_person_attributes,
    "donor_stratum": _donor_stratum,
    "cell_stratum": _cell_stratum,
    "build_trips": _build_trips,
}

# inspect.signature() strings pin EntdSource's deliberate public protocol.
# Documentation-only changes must not alter these; approved protocol changes
# update this contract with their rationale.
_EXPECTED_SIGNATURES = {
    "seed_columns": "(self) -> 'SeedColumns'",
    "built_seed_columns": "(self) -> 'SeedColumns'",
    "build_seed": "(self, households: 'pd.DataFrame', persons: 'pd.DataFrame') -> 'tuple'",
    "load_donor": (
        "(self, data_dir: 'Union[str, Path]', *, "
        "injected: 'Optional[Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]]' = None) "
        "-> 'Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]'"
    ),
    "map_person_attributes": (
        "(self, persons: 'pd.DataFrame', households: 'pd.DataFrame', *, rng=None) "
        "-> 'Tuple[pd.DataFrame, pd.DataFrame]'"
    ),
    "donor_stratum": "(self, seed_households: 'pd.DataFrame') -> 'pd.Series'",
    "cell_stratum": "(self, cells: 'pd.DataFrame') -> 'pd.Series'",
    # explicit_round_trip_purposes was added 2026-08-20: trips_stage.execute passes
    # it to every source adapter (issue #241 threaded it only into the
    # implementation, so a 100 % run raised TypeError here). The pin moves WITH the
    # deliberate protocol change -- see tests/test_trips_adapter_signature_parity.py,
    # which requires the keyword on all four layers.
    # exclude_rbw_legs / drop_leading_arrive_home_leg / closure_dwell_model were added
    # 2026-09-06 (plan-structure fix, issues #366 / #367) for the same reason: they are
    # passed by trips_stage.execute to every adapter. EntdSource ACCEPTS and REJECTS
    # them (MiD-specific coding / MiD-built dwell pools), which is why they appear here.
    # closure_dwell_min_obs (final-review minor M1) is accepted and IGNORED without a
    # rejection: it only sizes the empirical model's cells, which the closure_dwell_model
    # rejection already prevents from ever being built on this path.
    # w_zweck_10_as_leisure was added 2026-09-09 (purpose correctness, issue #373 task 2)
    # for the same reason as the plan-structure options above: trips_stage.execute passes
    # it to every source adapter. EntdSource ACCEPTS and REJECTS it (no MiD W_ZWECK column
    # to remap code 10 on) with a ValueError, unlike the NotImplementedError the three
    # plan-structure options above raise.
    # escort_passive_from_adult / passive_pair_max_gap_minutes were added 2026-09-09
    # (purpose correctness, issue #372 task 4) for the same reason: trips_stage.execute
    # passes both to every source adapter. EntdSource ACCEPTS and REJECTS both with a
    # ValueError -- the ENTD frames carry neither the MiD W_ZWECK 13 passive leg nor the
    # household diary (member age + departure time) the pairing needs, and the gap is
    # rejected alongside the flag so a tuned window cannot sit silently inert (ruling C-R7).
    # passive_pair_adult_min_age_years (the issue #409 follow-up) joined them for exactly the
    # same reason: it is the pairing's SECOND parameter (who counts as the escorting adult),
    # equally MiD-only and equally rejected rather than accepted-and-ignored.
    # The five departure_time_* keywords were added 2026-09-10 (departure-time model, issue #123
    # task 4, ADR-0114) for the same reason: trips_stage.execute passes all five to every source
    # adapter. EntdSource ACCEPTS and REJECTS the MODEL with a ValueError -- its trips come from
    # entd_trips.build_trips, which applies the eqasim jitter itself and never reaches the model
    # -- while the loaded reference and the three thresholds are accepted and ignored, the
    # closure_dwell_min_obs treatment (they only size a mapping the model rejection forbids).
    # departure_time_keep_work_time_class (class guard, issue #709, ADR-0224) is accepted and
    # ignored for the same reason: the guard is inert for the eqasim jitter ENTD runs.
    # vectorized_validation was added in ADR-0122 as the default-on performance path; every
    # source adapter accepts it so trips_stage.execute can retain the tested rollback switch.
    "build_trips": (
        "(self, persons: 'pd.DataFrame', donor_trips: 'pd.DataFrame', *, "
        "random_seed: 'int', escort_purpose: 'bool' = False, "
        "escort_passive_education: 'bool' = False, "
        "explicit_round_trip_purposes: 'bool' = True, "
        "exclude_rbw_legs: 'bool' = False, "
        "drop_leading_arrive_home_leg: 'bool' = False, "
        "closure_dwell_model: 'str' = 'fixed_1h', "
        "closure_dwell_min_obs: 'int' = 30, "
        "w_zweck_10_as_leisure: 'bool' = False, "
        "escort_passive_from_adult: 'bool' = False, "
        "passive_pair_max_gap_minutes: 'float' = 15.0, "
        "passive_pair_adult_min_age_years: 'int' = 18, "
        "departure_time_model: 'str' = 'eqasim_uniform', "
        "departure_time_reference: 'pd.DataFrame' = None, "
        "departure_time_min_reference_n: 'int' = 200, "
        "departure_time_min_model_n: 'int' = 50, "
        "departure_time_max_median_shift_hours: 'float' = 2.0, "
        "departure_time_keep_work_time_class: 'bool' = False, "
        "vectorized_validation: 'bool' = True, "
        "keep_overnight_open_ends: 'bool' = False, "
        "overnight_answers: 'pd.DataFrame | None' = None, "
        "time_imputation_whole_chain_fallback_warn_share: 'float | None' = None, "
        "time_imputation_mode: 'str | None' = None, mid_day_placement: 'str | None' = None, "
        "mid_day_placement_inconsistent_warn_share: 'float | None' = None, donor_match_education_role: 'bool' = False) -> 'pd.DataFrame'"
    ),
}


def test_entd_source_public_method_names_unchanged():
    """EntdSource's public surface (method names) must stay exactly the #287 set."""
    public_names = {name for name in vars(EntdSource) if not name.startswith("_")}
    # "name" is the class attribute ("entd"), not a method; keep it in the
    # expected set so this assertion also pins that no OTHER public name
    # appeared or disappeared.
    expected = set(_DELEGATE_BY_METHOD) | {"name"}
    assert public_names == expected


def test_entd_source_method_signatures_pinned():
    """Every EntdSource method keeps the approved public signature contract."""
    for method_name, expected_signature in _EXPECTED_SIGNATURES.items():
        method = getattr(EntdSource, method_name)
        actual_signature = str(inspect.signature(method))
        assert actual_signature == expected_signature, (
            f"EntdSource.{method_name} signature changed: "
            f"expected {expected_signature!r}, got {actual_signature!r}"
        )


def test_entd_source_methods_have_non_empty_resolved_docstrings():
    """inspect.getdoc() must return non-empty text for every public EntdSource method.

    This is the regression #295 explicitly guards against: inspect.getdoc()
    follows class INHERITANCE but does not follow a delegation call inside a
    method body, so stripping the facade's own docstring without the __doc__
    forwarding assignment in entd.py would silently empty out help() on the
    public adapter.
    """
    for method_name in _DELEGATE_BY_METHOD:
        method = getattr(EntdSource, method_name)
        resolved_doc = inspect.getdoc(method)
        assert resolved_doc, (
            f"EntdSource.{method_name} resolves to an empty docstring; "
            "help() on the public adapter must never go empty (issue #295)."
        )


def test_entd_source_docstrings_are_forwarded_from_the_delegate_not_duplicated():
    """Each method's resolved docstring must be the DELEGATE's docstring, forwarded.

    This pins the single-source-of-truth property #295 introduced: the
    documentation text lives once, on the sibling module function; the
    facade's __doc__ is that same object (or an identical copy), not a
    second hand-maintained transcription that could drift from it.
    """
    for method_name, delegate in _DELEGATE_BY_METHOD.items():
        method = getattr(EntdSource, method_name)
        assert method.__doc__ == delegate.__doc__, (
            f"EntdSource.{method_name}.__doc__ is not forwarded from its "
            f"delegate ({delegate.__module__}.{delegate.__name__}); the "
            "facade and the sibling have drifted apart."
        )
        # inspect.getdoc also applies dedent/cleanup; confirm it agrees with
        # the delegate's own resolved docstring too (belt and suspenders).
        assert inspect.getdoc(method) == inspect.getdoc(delegate)
