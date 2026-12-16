"""Fallback placement for problems the carla solver cannot solve.

``_rda_fallback_place`` re-runs eqasim's GravityChainSolver /
AngularTailSolver / CustomFreeChainSolver pipeline over the fallback
candidate frame ``df_fallback`` (the default ``rda`` strategy, preserving the legacy
distance-error objective). The stage module (``__init__`` ``execute``) chooses that
frame: the REPLACE candidate set when ``secondary_building_potentials`` is ON, the
legacy frame when OFF;``_fallback_place`` is the pre-2026-04-26
random-candidate stop-gap kept for the ``random`` strategy.
``_build_rda_candidate_index`` builds the KDTree candidate index shared by
both rda fallback calls (unbounded chains and failed-bounded problems).

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
import shapely.geometry as geo

from .distance_sampling import _rda_sample_distances
from .plans import SECONDARY_PURPOSES


def _offer_mask(df_secondary: pd.DataFrame, offer_column: str) -> np.ndarray:
    """Boolean offer mask of ``offer_column``; a missing value means "not offered".

    The REPLACE candidate frame is a concat of row families, and a family that
    does not define a flag (e.g. residential visit rows without ``offers_escort``
    while ``escort_purpose`` is OFF) leaves NaN there, which cannot index. The
    NaN count is logged, never silent.
    """
    column = df_secondary[offer_column]
    n_missing = int(column.isna().sum())
    if n_missing:
        print(
            f"[braunschweig.secondary_chainsolvers] fallback catalog: "
            f"{n_missing:,}/{len(column):,} candidates have no value in "
            f"{offer_column!r} -> treated as not offered."
        )
    return column.fillna(False).astype(bool).values


def _build_rda_candidate_index(df_secondary: pd.DataFrame):
    """Build the eqasim ``CandidateIndex`` (3 KDTrees over the secondary
    candidate set) ONCE so it can be shared across both RDA fallback calls.

    The candidate coordinate array and the per-purpose ``destinations`` dict
    are derived purely from ``df_secondary`` and consume NO randomness, so
    building this once instead of once-per-fallback-call cannot change any
    drawn result. The candidate ordering (and therefore every KDTree query /
    sample index) is identical to the previous per-call construction.

    Returns the constructed ``CandidateIndex`` instance (its KDTrees are
    deterministic given the fixed candidate order).

    ``df_secondary`` is the fallback frame chosen in ``execute()``: the REPLACE
    candidate set when ``secondary_building_potentials`` is ON (the id universe
    the facilities writer holds), the LEGACY frame when OFF. The LEGACY frame
    predates issue #201 and never carries an ``offers_escort`` column. Since "escort"
    is an unconditional member of ``SECONDARY_PURPOSES``, a purpose whose offer
    column is missing here gets an ANY-TYPE pool -- the FULL candidate set,
    via an all-True mask -- instead of being omitted from ``destinations``:
    per the #201 design spec scope amendment (docs/superpowers/specs/
    2026-07-24-escort-purpose-design.md, section 3), fallback-placed escort
    legs are meant to match any candidate type, not go unplaced. Building an
    extra KDTree over the full candidate set is harmless on the OFF path (no
    escort legs exist there, so it is never queried/sampled -- OFF-path
    output stays byte-identical; the only OFF-path cost is that one extra
    KDTree construction). The any-type substitution is itself a fallback, so
    it is logged (CLAUDE.md "Fallback transparency"), never silent.
    """
    from synthesis.population.spatial.secondary.components import CandidateIndex

    identifiers = df_secondary["location_id"].values
    # Vectorised coordinate access (GeoSeries.x/.y) instead of a per-geometry
    # Python lambda. np.column_stack preserves the exact (n, 2) row order of
    # df_secondary, so the candidate ordering is unchanged.
    coords = np.column_stack((
        df_secondary.geometry.x.values,
        df_secondary.geometry.y.values,
    ))
    n_candidates = len(df_secondary)
    destinations = {}
    any_type_purposes = []
    for purpose in SECONDARY_PURPOSES:
        offer_column = f"offers_{purpose}"
        if offer_column in df_secondary.columns:
            mask = _offer_mask(df_secondary, offer_column)
        else:
            # #201 spec amendment: no dedicated fallback pool for this
            # purpose (currently only "escort") -> any-type pool, an
            # all-True mask over the full candidate set.
            any_type_purposes.append(purpose)
            mask = np.ones(n_candidates, dtype=bool)
        destinations[purpose] = dict(
            identifiers=identifiers[mask],
            locations=coords[mask],
        )
    if any_type_purposes:
        print(
            "[braunschweig.secondary_chainsolvers] fallback catalog: "
            f"purpose(s) {sorted(any_type_purposes)} have no offers_* column "
            f"on the fallback candidate frame -> any-type pool (all "
            f"{n_candidates:,} candidates; #201 spec amendment)."
        )

    return CandidateIndex(destinations)


#: Share of failed fallback problems above which a WARNING is printed (CLAUDE.md
#: "Fallback transparency"); logging only, no effect on results.
FALLBACK_WARN_RATE = 0.05

#: Number of distinct (exception type, message) pairs printed per RDA fallback call.
MAX_LOGGED_EXCEPTIONS = 5


def _rda_fallback_place(problems: List[Dict[str, Any]],
                        problem_indices: List[int],
                        candidate_index,
                        distributions: Dict[str, Any],
                        leisure_correction_factor: float,
                        random: np.random.RandomState,
                        crs,
                        *, pass_label: str = "") -> Tuple[List[tuple], List[tuple]]:
    """Eqasim RDA-style fallback (GravityChainSolver + Angular tail + free chain).

    Drives the legacy ``AssignmentSolver`` pipeline (relaxation
    + discretization) on the subset of problems that chainsolvers' carla
    rejected — including unbounded chains (no anchored origin and/or
    destination) where the GravityChainSolver delegates to
    ``AngularTailSolver`` / ``CustomFreeChainSolver``. Output schema
    matches ``_fallback_place`` so the caller can splice rows in.

    ``candidate_index`` is the prebuilt :class:`CandidateIndex` shared across
    both fallback calls (see :func:`_build_rda_candidate_index`). It carries no
    state mutated by solving, so reusing the same instance across the unbounded
    and the failed-bounded calls is byte-identical to constructing a fresh one
    each time: the index is queried/sampled but never modified, and all
    randomness flows through ``random`` inside ``assignment_solver.solve``.

    ``pass_label`` prefixes the printed line exactly like the solve progress prints of
    the same pass (issue #385, two-pass composition); empty for the one-pass path, where
    the line stays byte-identical.
    """
    if not problem_indices:
        return [], []

    from synthesis.population.spatial.secondary.rda import (
        AssignmentSolver, DiscretizationErrorObjective,
        GravityChainSolver, AngularTailSolver, GeneralRelaxationSolver,
    )
    from synthesis.population.spatial.secondary.components import (
        CustomDistanceSampler, CustomDiscretizationSolver,
        CustomFreeChainSolver,
    )

    discretization_solver = CustomDiscretizationSolver(candidate_index)
    region_stats = {"region_factor_applied": 0, "region_factor_pooled": 0}

    class _PurposeAwareDistanceSampler(CustomDistanceSampler):
        """``CustomDistanceSampler`` that understands the Tier-1 purpose-resolved
        distribution layout ``{purpose: {mode: ...}}``. The stock sampler indexes
        by mode and raises ``KeyError`` on that layout; this reuses the
        purpose-aware ``_sample_leg_distance`` (legacy ``{mode: ...}`` still works,
        auto-detected) so the fallback can actually place long-distance / unbounded
        chains instead of raising and dropping them (which crashed downstream)."""

        def sample_distances(self, problem):
            return _rda_sample_distances(
                self.distributions, problem,
                self.leisure_correction_factor, self.random, region_stats,
            )

    distance_sampler = _PurposeAwareDistanceSampler(
        maximum_iterations=1000, random=random,
        distributions=distributions,
        leisure_correction_factor=leisure_correction_factor,
    )
    chain_solver = GravityChainSolver(
        random=random, eps=10.0, lateral_deviation=10.0, alpha=0.1,
        maximum_iterations=1000,
    )
    tail_solver = AngularTailSolver(random=random)
    free_solver = CustomFreeChainSolver(random, candidate_index)
    relaxation_solver = GeneralRelaxationSolver(
        chain_solver, tail_solver, free_solver,
    )
    objective = DiscretizationErrorObjective(thresholds=dict(
        car=200.0, car_passenger=200.0, pt=200.0,
        bicycle=100.0, walk=100.0,
    ))
    assignment_solver = AssignmentSolver(
        distance_sampler=distance_sampler,
        relaxation_solver=relaxation_solver,
        discretization_solver=discretization_solver,
        objective=objective,
        maximum_iterations=20,
    )

    out_rows: List[tuple] = []
    convergence_rows: List[tuple] = []
    n_failed = 0
    seen_errors: set = set()
    for prob_idx in problem_indices:
        problem = problems[prob_idx]
        try:
            result = assignment_solver.solve(problem)
        except Exception as exc:
            n_failed += 1
            error_key = (type(exc).__name__, str(exc))
            if (error_key not in seen_errors
                    and len(seen_errors) < MAX_LOGGED_EXCEPTIONS):
                seen_errors.add(error_key)
                print(
                    f"[braunschweig.secondary_chainsolvers]{pass_label} RDA fallback "
                    f"problem {prob_idx} raised {error_key[0]}: {error_key[1]}"
                )
            convergence_rows.append((False, problem["size"]))
            continue
        a0 = problem["activity_index"]
        for k, (identifier, location) in enumerate(zip(
            result["discretization"]["identifiers"],
            result["discretization"]["locations"],
        )):
            out_rows.append((
                problem["person_id"], a0 + k,
                identifier, geo.Point(location),
            ))
        convergence_rows.append((bool(result["valid"]), problem["size"]))

    if problem_indices:
        failed_rate = n_failed / len(problem_indices)
        print(
            f"[braunschweig.secondary_chainsolvers]{pass_label} RDA fallback "
            f"primary {len(problem_indices) - n_failed}/{len(problem_indices)} "
            f"({100.0 * (1.0 - failed_rate):.1f}%), failed {n_failed} "
            f"({100.0 * failed_rate:.1f}%)"
        )
        if any(region_stats.values()):
            print(
                f"[braunschweig.secondary_chainsolvers]{pass_label} RDA fallback home region factors: "
                f"{region_stats['region_factor_applied']:,} draws scaled, "
                f"{region_stats['region_factor_pooled']:,} on the pooled layer (retries included)")
        if failed_rate > FALLBACK_WARN_RATE:
            print(
                f"[braunschweig.secondary_chainsolvers]{pass_label} WARNING: RDA "
                f"fallback failure rate {100.0 * failed_rate:.1f}% exceeds "
                f"{100.0 * FALLBACK_WARN_RATE:.0f}%"
            )
    return out_rows, convergence_rows


def _fallback_place(problems: List[Dict[str, Any]],
                    unbounded_idx: List[int],
                    df_secondary: pd.DataFrame,
                    random: np.random.RandomState,
                    crs,
                    *, pass_label: str = "") -> Tuple[List[tuple], List[tuple]]:
    """Random distance-aware placement for tail / head / floating chains.

    Picks any candidate of the right purpose; ignores distance optimisation.
    Quality is poor but coverage is preserved so downstream stages do not
    crash on missing rows. The minority of unbounded problems makes this
    acceptable as a stop-gap.

    ``df_secondary`` is the fallback frame chosen in ``execute()`` (REPLACE set
    ON, legacy frame OFF); the legacy frame predates issue #201 and never
    carries an ``offers_escort`` column (mirrors
    :func:`_build_rda_candidate_index`; see its docstring). A missing
    ``offers_<purpose>`` column gets an ANY-TYPE pool -- the full candidate
    set -- rather than an empty one, per the #201 design spec scope amendment
    (fallback-placed escort legs must match any candidate type instead of
    going unplaced); logged, not silent. That line fires on every call, so it carries
    ``pass_label`` like the solve progress prints of the same pass (issue #385); empty
    for the one-pass path, where the line stays byte-identical.
    """
    if not unbounded_idx:
        return [], []

    pool: Dict[str, pd.DataFrame] = {}
    any_type_purposes = []
    for purpose in SECONDARY_PURPOSES:
        offer_column = f"offers_{purpose}"
        if offer_column in df_secondary.columns:
            pool[purpose] = df_secondary[
                _offer_mask(df_secondary, offer_column)].reset_index(drop=True)
        else:
            # #201 spec amendment: any-type pool (the full candidate set)
            # instead of an empty one for a purpose with no offer column
            # (currently only "escort").
            any_type_purposes.append(purpose)
            pool[purpose] = df_secondary.reset_index(drop=True)
    if any_type_purposes:
        print(
            f"[braunschweig.secondary_chainsolvers]{pass_label} fallback catalog: "
            f"purpose(s) {sorted(any_type_purposes)} have no offers_* column "
            f"on the fallback candidate frame -> any-type pool (all "
            f"{len(df_secondary):,} candidates; #201 spec amendment)."
        )

    out_rows: List[tuple] = []
    convergence_rows: List[tuple] = []

    for prob_idx in unbounded_idx:
        problem = problems[prob_idx]
        person_id = problem["person_id"]
        a0 = problem["activity_index"]
        n_placed = 0
        for k, purpose in enumerate(problem["purposes"]):
            cands = pool.get(purpose if purpose in SECONDARY_PURPOSES else "other")
            if cands is None or len(cands) == 0:
                continue
            i = random.randint(len(cands))
            row = cands.iloc[i]
            out_rows.append((
                person_id, a0 + k, str(row["location_id"]),
                geo.Point(float(row["geometry"].x), float(row["geometry"].y)),
            ))
            n_placed += 1
        convergence_rows.append((n_placed == problem["size"], problem["size"]))

    return out_rows, convergence_rows
