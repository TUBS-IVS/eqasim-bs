"""Feasibility repair of secondary trip chains: pure functions and a report object.

A chain of legs between two fixed ends (``gap_m`` apart) is feasible when the leg lengths can close
the polygon: no leg longer than the sum of the others plus the gap, and the legs together at least
as long as the gap (``synthesis.population.spatial.secondary.rda.calculate_feasibility``). Desired
lengths drawn independently per leg often violate this. This module repairs a drawn chain without
the stage: the draws come in as callables, so every function here is deterministic given its
arguments. The method, the modes and the pass criteria are in
``docs/superpowers/specs/2026-12-16-secondary-destinations-design.md`` (issue #818). The caller is
the plan builder of the stage (``plans._build_plans_df``), for every mode other than ``off``.

All lengths are metres, all speeds km/h.
"""

from __future__ import annotations

import operator
import zlib
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Sequence, Tuple

import numpy as np

#: ``off`` is the byte-identical path: the stage never calls :func:`repair_chain` for it.
MODES = ("off", "redraw", "redraw_then_longest_leg")

#: How a chain ended up: ``feasible`` (first draw), ``redraw`` (a later full draw), ``longest_leg``
#: (one leg fitted from the admissible values of its own cell: the longest leg, or under
#: ``adjustable_legs`` the longest adjustable leg whose cell holds one, see :func:`repair_chain`),
#: ``clamped`` (one leg moved to the nearest bound because no asked cell holds a value inside the
#: interval), ``left`` (mode ``redraw`` only: the least infeasible draw is kept, still infeasible).
OUTCOMES = ("feasible", "redraw", "longest_leg", "clamped", "left")

#: Seed component of :func:`chain_generator`, distinct from every other ``*_SEED_OFFSET`` in the
#: repository (checked by grep at the time of writing; 818 is the issue number).
CHAIN_REPAIR_SEED_OFFSET = 90818

#: Chain types: both ends at one point (below :data:`SAME_POINT_LIMIT_M`) or at different points.
CHAIN_TYPES = ("same_point", "different_ends")

#: Mode classes of a chain, see :func:`mode_class_of`.
MODE_CLASSES = ("walk", "non_motorised", "motorised", "mixed")

#: Infeasibility (m) up to which a chain counts as feasible (:func:`is_feasible`). When one leg is
#: exactly as long as the others together, as after a clamp or by chance in a draw, the sums leave a
#: rounding remainder of about 1e-12 m.
FEASIBILITY_TOLERANCE_M = 1e-6

#: Redraws in the first block and in each further block of :func:`repair_chain_in_blocks`. Most
#: chains need few redraws; the second size bounds the memory. Neither changes a result.
FIRST_BLOCK_DRAWS = 64
NEXT_BLOCK_DRAWS = 1024

#: Gap below which both ends count as one point: the solver's own limit for a direct distance.
SAME_POINT_LIMIT_M = 1.0

#: Which legs of a MIXED chain (:func:`mode_class_of`) the repair may change, see
#: :func:`adjustable_legs_of`: ``all_legs`` (every leg, the rule before this option) or
#: ``motorised_legs`` (only the car, car passenger and pt legs; walk and bicycle legs keep their
#: first draw in both phases; issue #818, ADR-0267). Every other chain is repaired on all its legs under both rules.
MIXED_CHAIN_RULES = ("all_legs", "motorised_legs")

_WALK_MODES = frozenset({"walk"})
# Both spellings occur in the repository's mode vocabularies (MiD "bike", SrV and eqasim "bicycle").
_CYCLE_MODES = frozenset({"bike", "bicycle"})
_MOTORISED_MODES = frozenset({"car", "car_passenger", "pt"})
_KNOWN_MODES = _WALK_MODES | _CYCLE_MODES | _MOTORISED_MODES
_REPAIR_MODES = ("redraw", "redraw_then_longest_leg")


@dataclass(frozen=True)
class ChainRepairSettings:
    """Run settings of the repair.

    ``mode`` is one of :data:`MODES`. ``max_draws`` counts the calls of ``draw_all`` AFTER the
    first draw (at least 1); the first draw is the one the stage made anyway. ``random_seed`` is the
    run's seed; the repair draws from :func:`chain_generator`, never from the shared stream.
    ``mixed_chains`` is one of :data:`MIXED_CHAIN_RULES` and has no default: every caller names the
    rule, so none gets one silently (the stage passes its config value).
    """

    mode: str
    max_draws: int
    random_seed: int
    mixed_chains: str

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError(f"chain repair mode must be one of {MODES}, got {self.mode!r}")
        if self.max_draws < 1:
            raise ValueError(f"chain repair max_draws must be at least 1, got {self.max_draws!r}")
        if self.mixed_chains not in MIXED_CHAIN_RULES:
            raise ValueError(f"chain repair mixed_chains must be one of {MIXED_CHAIN_RULES}, "
                             f"got {self.mixed_chains!r}")


def infeasibility_m(distances_m: np.ndarray, gap_m: float) -> float:
    """Metres by which the leg lengths miss feasibility, rounding included; :func:`is_feasible` judges it.

    Delegates to eqasim's ``calculate_feasibility`` so the repair and the solver agree on the
    definition. The import is lazy, like the one in ``fallback.py`` of this package.
    """
    from synthesis.population.spatial.secondary.rda import calculate_feasibility

    return float(calculate_feasibility(np.asarray(distances_m, dtype=float), float(gap_m)))


def is_feasible(infeasibility):
    """Whether an infeasibility in metres (a number, or an array elementwise) counts as feasible.

    The one rule for the first draw, every redraw and every reader of repaired chains.
    """
    return infeasibility <= FEASIBILITY_TOLERANCE_M


def feasible_interval_m(other_distances_m: np.ndarray, gap_m: float) -> Tuple[float, float]:
    """Interval of lengths one leg may take so the chain is feasible, the other legs held fixed.

    With ``s`` and ``m`` the sum and maximum of the other legs the lower bound is
    ``max(gap - s, 2 m - s - gap, 0)`` (the second term keeps the longest other leg feasible) and
    the upper bound ``s + gap``. A chain of one leg has no other leg: the interval is ``[gap, gap]``.
    """
    others = np.asarray(other_distances_m, dtype=float)
    if others.size == 0:
        return float(gap_m), float(gap_m)
    total = float(np.sum(others))
    longest = float(np.max(others))
    lower = max(gap_m - total, 2.0 * longest - total - gap_m, 0.0)
    return float(lower), float(total + gap_m)


def chain_generator(random_seed: int, person_id, activity_index: int) -> np.random.RandomState:
    """Own random stream of one chain, independent of the order chains are processed in.

    Seeded with ``[random_seed, CHAIN_REPAIR_SEED_OFFSET, crc32(str(person_id)), activity_index]``,
    each reduced modulo 2**32. ``str`` makes the stream the same for ``17`` and ``"17"``; ``crc32``
    (not ``hash``) keeps it the same across processes and platforms.
    The person id is reduced with ``crc32`` to 32 bits, so among about a million persons some pairs collide and,
    with the same activity index, share their redraw numbers; this is negligible for the results.
    """
    modulus = 2 ** 32
    seed = [
        int(random_seed) % modulus,
        CHAIN_REPAIR_SEED_OFFSET % modulus,
        zlib.crc32(str(person_id).encode()) % modulus,
        int(activity_index) % modulus,
    ]
    return np.random.RandomState(seed)


def _require_repair_settings(mode: str, max_draws: int) -> None:
    if mode not in _REPAIR_MODES:
        raise ValueError(f"a chain repair needs mode in {_REPAIR_MODES}, got {mode!r}")
    if max_draws < 1:
        raise ValueError(f"max_draws must be at least 1, got {max_draws!r}")


def _fixed_legs(n_legs: int, adjustable_legs: Optional[Sequence[int]]) -> Optional[np.ndarray]:
    """Mask of the legs a redraw keeps at their first draw; ``None`` when every leg is adjustable.

    ``adjustable_legs`` must name at least one leg of the chain (indices from 0, no negative index):
    a chain without an adjustable leg cannot be repaired, and a wrong index would silently fix the
    wrong leg.
    """
    if adjustable_legs is None:
        return None
    legs = [operator.index(leg) for leg in adjustable_legs]
    if not legs or any(leg < 0 or leg >= n_legs for leg in legs):
        raise ValueError(f"adjustable_legs must name at least one of the chain's {n_legs} legs (0 to "
                         f"{n_legs - 1}), got {list(adjustable_legs)!r}")
    fixed = np.ones(n_legs, dtype=bool)
    fixed[legs] = False
    return fixed


def _clamp_priority(n_legs: int, fixed: Optional[np.ndarray],
                    clamp_priority: Optional[Sequence[float]]) -> Optional[np.ndarray]:
    """``clamp_priority`` as an array of one finite number per leg; it needs ``adjustable_legs``."""
    if clamp_priority is None:
        return None
    if fixed is None:
        raise ValueError("clamp_priority is used only together with adjustable_legs; got it without them")
    priority = np.asarray(clamp_priority, dtype=float)
    if priority.shape != (n_legs,) or not np.all(np.isfinite(priority)):
        raise ValueError(f"clamp_priority must hold one finite number for each of the chain's {n_legs} legs, "
                         f"got {list(clamp_priority)!r}")
    return priority


def _fit_from_cell(kept_m: np.ndarray, gap_m: float, leg_index: int,
                   draw_leg_within: Callable[[int, float, float], Optional[float]]
                   ) -> Tuple[Optional[np.ndarray], float, float]:
    """Ask the cell of one leg once for a value inside its interval from the other kept legs.

    Returns the repaired lengths (``None`` when the cell holds no admissible value) and the interval.
    """
    lower_m, upper_m = feasible_interval_m(np.delete(kept_m, leg_index), gap_m)
    value_m = draw_leg_within(leg_index, lower_m, upper_m)
    if value_m is None:
        return None, lower_m, upper_m
    if not lower_m <= value_m <= upper_m:
        raise ValueError(f"draw_leg_within returned {value_m!r} for leg {leg_index}, "
                         f"outside its interval [{lower_m}, {upper_m}]")
    repaired = kept_m.copy()
    repaired[leg_index] = value_m
    return repaired, lower_m, upper_m


def _clamped(kept_m: np.ndarray, leg_index: int, lower_m: float, upper_m: float) -> np.ndarray:
    repaired = kept_m.copy()
    repaired[leg_index] = min(max(kept_m[leg_index], lower_m), upper_m)
    return repaired


def _fit_longest_leg(kept_m: np.ndarray, gap_m: float,
                     draw_leg_within: Callable[[int, float, float], Optional[float]],
                     fixed: Optional[np.ndarray] = None,
                     priority: Optional[np.ndarray] = None) -> Tuple[np.ndarray, str]:
    """Phase two of :func:`repair_chain` on the kept draw.

    Without ``fixed`` (every leg adjustable): the longest leg is asked once and clamped on a miss.
    With ``fixed``: only the adjustable legs are asked, each once, until one cell holds an admissible
    value; on no hit the adjustable leg of the highest ``priority`` is clamped. A held leg is never
    asked and never changed.

    KNOWN LIMIT: the priority ignores the direction of the change. When an adjustable leg is itself
    longer than the other legs plus the gap, the leg with the longest travel time is still the one
    clamped, so it is lengthened instead of the over-long leg being shortened (walk 300 m held, car A
    50 km in 300 s, car B 2 km in 1800 s, gap 0 gives ``[300, 50000, 49700]``; all legs adjustable give
    ``[300, 2300, 2000]``). "The same added length gives the lowest implied speed" holds only where
    length is added. A guard needs a new replay and an owner decision (ADR-0267, D4).
    """
    if fixed is None:
        leg_index = int(np.argmax(kept_m))  # the first of equal maxima
        repaired, lower_m, upper_m = _fit_from_cell(kept_m, gap_m, leg_index, draw_leg_within)
        if repaired is None:
            return _clamped(kept_m, leg_index, lower_m, upper_m), "clamped"
        return repaired, "longest_leg"

    # The adjustable legs by decreasing kept length, leg order on ties.
    candidates = sorted((int(leg) for leg in np.flatnonzero(~fixed)), key=lambda leg: (-kept_m[leg], leg))
    intervals = {}
    for leg_index in candidates:
        repaired, lower_m, upper_m = _fit_from_cell(kept_m, gap_m, leg_index, draw_leg_within)
        if repaired is not None:
            return repaired, "longest_leg"
        intervals[leg_index] = (lower_m, upper_m)
    # No cell holds an admissible value: clamp one adjustable leg. The highest priority (the longest
    # travel time) first, as the same added length then gives the lowest implied speed; ties go to
    # the longer kept leg, then to leg order.
    weights = np.zeros(kept_m.shape[0]) if priority is None else priority
    leg_index = min(candidates, key=lambda leg: (-weights[leg], -kept_m[leg], leg))
    return _clamped(kept_m, leg_index, *intervals[leg_index]), "clamped"


def repair_chain(first_draw_m: np.ndarray, gap_m: float,
                 draw_all: Callable[[], np.ndarray],
                 draw_leg_within: Optional[Callable[[int, float, float], Optional[float]]],
                 *, mode: str, max_draws: int,
                 adjustable_legs: Optional[Sequence[int]] = None,
                 clamp_priority: Optional[Sequence[float]] = None) -> Tuple[np.ndarray, str]:
    """Repair one drawn chain; returns ``(leg lengths in m, outcome)`` with an outcome of :data:`OUTCOMES`.

    Feasible means :func:`is_feasible` throughout.

    ``adjustable_legs`` (leg indices, see :func:`adjustable_legs_of`) restricts the repair to these
    legs: every redraw still draws all legs (``draw_all`` is unchanged, so a chain's generator
    advances as without the restriction), then the other legs are set back to their first draw;
    phase two then follows the candidate search below. ``None`` (the default) adjusts every leg.
    ``clamp_priority`` (one finite number per leg, only together with ``adjustable_legs``; the
    stage passes the legs' donor travel times in s) decides which adjustable leg phase two clamps:
    the highest number. ``None`` treats all legs alike.

    Phase one: a feasible ``first_draw_m`` is returned untouched (``feasible``, no draw). Else
    ``draw_all`` is called up to ``max_draws`` times (calls after the first draw); the first
    feasible draw wins (``redraw``), otherwise the draw with the smallest infeasibility is kept
    (the first on a tie, the first draw included). Mode ``redraw`` ends here (``left`` when no draw
    was feasible).

    Phase two (mode ``redraw_then_longest_leg``) asks ``draw_leg_within(leg_index, lower_m,
    upper_m)`` for a value of the leg's own layer cell inside :func:`feasible_interval_m` of the
    other kept legs; ``None`` means the cell holds none (and must take no random number).

    - Without ``adjustable_legs``: the longest leg of the kept draw (first on a tie) is asked ONCE.
      A value gives ``longest_leg``; ``None`` moves the leg to the nearest interval bound (``clamped``).
    - With ``adjustable_legs`` (ADR-0267): only the adjustable legs are asked, one after another,
      each once, by decreasing kept length (leg order on ties). The first value sets that leg
      (``longest_leg``: fitted from the admissible values) and ends phase two. With no value in any
      adjustable leg's cell the adjustable leg of the highest ``clamp_priority`` (ties: the longer
      kept leg, then leg order) is moved to the nearest bound of its interval (``clamped``): the
      same added length gives the lowest implied speed on the leg with the most travel time. A held
      leg is never asked and never changed. Limit: the priority ignores the direction of the change;
      when a motorised leg is itself longer than the other legs plus the gap, the leg with the
      longest travel time is lengthened instead of the over-long leg being shortened, and "the same
      added length" holds only where length is added (see :func:`_fit_longest_leg`).

    The result is then feasible. ``draw_leg_within`` may be ``None`` in mode ``redraw``.

    Mode ``off`` is not a repair mode: the stage does not call this function for it. The stage uses
    :func:`repair_chain_in_blocks`, which gives the same result faster.
    """
    _require_repair_settings(mode, max_draws)
    first = np.asarray(first_draw_m, dtype=float)
    fixed = _fixed_legs(first.shape[0], adjustable_legs)
    priority = _clamp_priority(first.shape[0], fixed, clamp_priority)
    best = first
    best_infeasibility = infeasibility_m(first, gap_m)
    if is_feasible(best_infeasibility):
        return first_draw_m, "feasible"

    for _ in range(max_draws):
        draw = np.asarray(draw_all(), dtype=float)
        if draw.shape != first.shape:
            raise ValueError(f"draw_all returned {draw.shape[0]} legs for a chain of {first.shape[0]}")
        if fixed is not None:
            draw = np.where(fixed, first, draw)
        draw_infeasibility = infeasibility_m(draw, gap_m)
        if is_feasible(draw_infeasibility):
            return draw, "redraw"
        if draw_infeasibility < best_infeasibility:
            best, best_infeasibility = draw, draw_infeasibility

    if mode == "redraw":
        return best, "left"
    return _fit_longest_leg(best, gap_m, draw_leg_within, fixed, priority)


def _row_infeasibilities_m(distances_m: np.ndarray, gap_m: float) -> np.ndarray:
    """:func:`infeasibility_m` of every row: the operations of ``calculate_feasibility`` in its order.

    The rows must be C-ordered: numpy then sums each row as ``np.sum`` sums a single draw, bit for bit.
    """
    total = distances_m.sum(axis=1)
    remaining = total[:, np.newaxis] - distances_m
    longest_leg_m = (distances_m - gap_m - remaining).max(axis=1)
    return np.maximum(np.maximum(longest_leg_m, gap_m - total), 0.0)


def repair_chain_in_blocks(
        first_draw_m: np.ndarray, gap_m: float,
        start_redraws: Callable[[], Tuple[np.random.RandomState, Callable[[np.ndarray], np.ndarray]]],
        draw_leg_within: Optional[Callable[[np.random.RandomState, int, float, float], Optional[float]]],
        *, mode: str, max_draws: int,
        adjustable_legs: Optional[Sequence[int]] = None,
        clamp_priority: Optional[Sequence[float]] = None) -> Tuple[np.ndarray, str]:
    """:func:`repair_chain` with the redraws taken in blocks: same bytes, outcome and generator state.

    ``start_redraws`` is called once, and only when the first draw is infeasible. It returns the
    chain's generator and a function that maps uniform numbers (one C-ordered row per redraw, one
    column per leg) to a NEW array of leg lengths in m (with ``adjustable_legs`` its other columns
    are overwritten in place). ``RandomState.random_sample`` fills a block row by row, so a row
    holds the numbers a single redraw would take. ``draw_leg_within`` gets the generator first.
    ``adjustable_legs`` and ``clamp_priority`` as in :func:`repair_chain`: numbers are drawn for
    every leg, and phase two is the same function on the same kept draw.
    """
    _require_repair_settings(mode, max_draws)
    first = best = np.asarray(first_draw_m, dtype=float)
    fixed = _fixed_legs(first.shape[0], adjustable_legs)
    priority = _clamp_priority(first.shape[0], fixed, clamp_priority)
    best_infeasibility = infeasibility_m(best, gap_m)
    if is_feasible(best_infeasibility):
        return first_draw_m, "feasible"

    generator, distances_of = start_redraws()
    n_legs = best.shape[0]
    n_done = 0
    while n_done < max_draws:
        n_draws = min(NEXT_BLOCK_DRAWS if n_done else FIRST_BLOCK_DRAWS, max_draws - n_done)
        state_before_block = generator.get_state()
        draws = distances_of(generator.random_sample((n_draws, n_legs)))
        if fixed is not None:
            draws[:, fixed] = first[fixed]  # keeps the rows C-ordered for _row_infeasibilities_m
        infeasibilities = _row_infeasibilities_m(draws, gap_m)
        feasible_rows = np.flatnonzero(is_feasible(infeasibilities))
        if feasible_rows.size:
            row = int(feasible_rows[0])
            # Back to where single redraws would have stopped: behind the numbers of this row.
            generator.set_state(state_before_block)
            generator.random_sample((row + 1) * n_legs)
            return draws[row].copy(), "redraw"
        row = int(np.argmin(infeasibilities))  # the first of equal minima
        if infeasibilities[row] < best_infeasibility:
            best, best_infeasibility = draws[row].copy(), infeasibilities[row]
        n_done += n_draws

    if mode == "redraw":
        return best, "left"
    return _fit_longest_leg(best, gap_m, lambda *interval: draw_leg_within(generator, *interval), fixed, priority)


def chain_type_of(gap_m: float) -> str:
    """``same_point`` when the ends are closer than :data:`SAME_POINT_LIMIT_M`, else ``different_ends``."""
    return "same_point" if gap_m < SAME_POINT_LIMIT_M else "different_ends"


def mode_class_of(modes: Sequence[str]) -> str:
    """Mode class of a chain: ``walk`` (every leg walks), ``non_motorised`` (every leg walks or cycles),
    ``motorised`` (every leg is car, car passenger or pt), else ``mixed``.

    ``bike`` and ``bicycle`` both count as cycling. A chain without legs is an error.
    """
    legs = list(modes)
    if not legs:
        raise ValueError("a chain needs at least one leg to have a mode class")
    if all(mode in _WALK_MODES for mode in legs):
        return "walk"
    if all(mode in _WALK_MODES or mode in _CYCLE_MODES for mode in legs):
        return "non_motorised"
    if all(mode in _MOTORISED_MODES for mode in legs):
        return "motorised"
    return "mixed"


def has_unknown_mode(modes: Sequence[str]) -> bool:
    """Whether a leg has a mode outside the known vocabulary (walk, bike or bicycle, car, car passenger, pt)."""
    return any(mode not in _KNOWN_MODES for mode in modes)


def adjustable_legs_of(modes: Sequence[str], mixed_chains: str) -> Optional[Tuple[int, ...]]:
    """Legs the repair may change under the rule ``mixed_chains`` (:data:`MIXED_CHAIN_RULES`), or ``None`` for all.

    Under ``motorised_legs`` a ``mixed`` chain (:func:`mode_class_of`) with at least one car, car
    passenger or pt leg gets its motorised leg indices, in leg order: walking and cycling keep their
    first draw, because a redraw of every leg favours long walk and bicycle legs and phase two could
    stretch one to the admissible length (issue #818, ADR-0267). A mixed chain without a motorised
    leg (a mode outside the known sets) and every other chain get ``None``, the rule ``all_legs``;
    the caller counts the mixed chains without a motorised leg
    (``ChainRepairReport.add_mixed_chain_without_motorised_leg``).

    Policy for a mode outside the known sets (:func:`has_unknown_mode`): under ``motorised_legs`` a
    leg of an unknown mode is held fixed like a walk or bicycle leg, so ``["car", "taxi"]`` gives
    ``(0,)`` and the taxi leg keeps its first draw. Nothing is repaired silently on such a chain:
    the caller counts every chain with an unknown mode under both rules
    (``ChainRepairReport.add_chain_with_unknown_mode``) and the stage logs a WARNING.
    """
    if mixed_chains not in MIXED_CHAIN_RULES:
        raise ValueError(f"mixed_chains must be one of {MIXED_CHAIN_RULES}, got {mixed_chains!r}")
    if mixed_chains == "all_legs" or mode_class_of(modes) != "mixed":
        return None
    motorised = tuple(index for index, mode in enumerate(modes) if mode in _MOTORISED_MODES)
    return motorised or None


class ChainRepairReport:
    """Counts of what the repair did; one object collects every placement pass of a run.

    Direct round trips are never repaired; they are counted apart and are not among ``chains``.
    With the shared distance they are feasible by construction; without it they keep their two
    independent draws as before the repair. Speeds of changed legs are kept per mode, so the quantiles in
    :meth:`as_dict` are taken over all rated legs of all passes together.
    ``chains_repaired_on_motorised_legs`` counts the chains infeasible at their first draw that were
    repaired on their motorised legs only (:func:`adjustable_legs_of`); they are among ``chains``.
    ``mixed_chains_without_motorised_leg`` counts the mixed chains the repair looked at under the rule
    ``motorised_legs`` that have no car, car passenger or pt leg (a mode outside the known sets), feasible
    ones included, so the infeasible ones among them fall back to the rule ``all_legs``; a value above 0 is
    worth a look at the mode vocabulary.
    ``chains_with_unknown_mode`` counts the chains the repair looked at, under either rule, that hold a mode
    outside the known sets (:func:`has_unknown_mode`); under ``motorised_legs`` such a leg is held fixed
    next to a motorised leg, and a chain without one is repaired on all its legs
    (:func:`adjustable_legs_of`). A value above 0 is worth a look at the mode vocabulary.
    """

    def __init__(self):
        self._direct_round_trips = 0
        self._motorised_legs_chains = 0
        self._mixed_without_motorised_leg = 0
        self._unknown_mode_chains = 0
        self._outcomes: Counter = Counter()
        self._by_chain_type: Dict[str, Counter] = {key: Counter() for key in CHAIN_TYPES}
        self._by_mode_class: Dict[str, Counter] = {key: Counter() for key in MODE_CLASSES}
        self._legs: Dict[str, dict] = {}

    def add_direct_round_trip(self) -> None:
        self._direct_round_trips += 1

    def add_mixed_chain_without_motorised_leg(self) -> None:
        """Count one mixed chain that fell back to all legs under the rule ``motorised_legs``."""
        self._mixed_without_motorised_leg += 1

    def add_chain_with_unknown_mode(self) -> None:
        """Count one chain with a mode outside the known sets, under either rule."""
        self._unknown_mode_chains += 1

    def add_chain(self, chain_type: str, mode_class: str, outcome: str, *, motorised_legs_only: bool = False) -> None:
        """Count one chain the repair looked at; an unknown label raises.

        ``motorised_legs_only``: the repair was restricted to the chain's motorised legs; such a chain
        is counted apart as well unless its first draw was feasible (then nothing was repaired).
        """
        for value, allowed, name in ((chain_type, CHAIN_TYPES, "chain type"),
                                     (mode_class, MODE_CLASSES, "mode class"),
                                     (outcome, OUTCOMES, "outcome")):
            if value not in allowed:
                raise ValueError(f"unknown {name} {value!r}; expected one of {allowed}")
        if motorised_legs_only and outcome != "feasible":
            self._motorised_legs_chains += 1
        self._outcomes[outcome] += 1
        self._by_chain_type[chain_type][outcome] += 1
        self._by_mode_class[mode_class][outcome] += 1

    def add_changed_leg(self, mode: str, speed_kmh: Optional[float], beyond_plan_check_limit: bool) -> None:
        """Count one leg the repair changed; ``speed_kmh`` is ``None`` without a travel time."""
        entry = self._legs.setdefault(mode, {"n": 0, "n_without_travel_time": 0,
                                             "n_beyond_plan_check_limit": 0, "speeds": []})
        entry["n"] += 1
        entry["n_beyond_plan_check_limit"] += int(bool(beyond_plan_check_limit))
        if speed_kmh is None:
            entry["n_without_travel_time"] += 1
            return
        speed = float(speed_kmh)
        if not np.isfinite(speed) or speed < 0.0:
            raise ValueError(f"speed_kmh must be a finite number of at least 0, got {speed_kmh!r}")
        entry["speeds"].append(speed)

    @staticmethod
    def _counts(counter: Counter) -> Dict[str, int]:
        return {outcome: int(counter[outcome]) for outcome in OUTCOMES}

    @staticmethod
    def _share_clamped_or_left(counter: Counter) -> float:
        total = sum(counter.values())
        return float((counter["clamped"] + counter["left"]) / total) if total else 0.0

    def as_dict(self) -> dict:
        """JSON-ready summary (keys in the module spec, issue #818)."""
        speeds_by_mode = {}
        for mode in sorted(self._legs):
            entry = self._legs[mode]
            speeds = entry["speeds"]
            quantiles = ({f"speed_kmh_p{q}": float(np.percentile(speeds, q)) for q in (50, 90, 99)}
                         if speeds else {f"speed_kmh_p{q}": None for q in (50, 90, 99)})
            speeds_by_mode[mode] = {"n": entry["n"],
                                    "n_without_travel_time": entry["n_without_travel_time"],
                                    "n_beyond_plan_check_limit": entry["n_beyond_plan_check_limit"],
                                    **quantiles}
        return {
            "direct_round_trips": self._direct_round_trips,
            "chains": int(sum(self._outcomes.values())),
            "outcomes": self._counts(self._outcomes),
            "chains_repaired_on_motorised_legs": self._motorised_legs_chains,
            "mixed_chains_without_motorised_leg": self._mixed_without_motorised_leg,
            "chains_with_unknown_mode": self._unknown_mode_chains,
            "by_chain_type": {key: self._counts(value) for key, value in self._by_chain_type.items()},
            "by_mode_class": {key: self._counts(value) for key, value in self._by_mode_class.items()},
            "share_clamped_or_left": self._share_clamped_or_left(self._outcomes),
            "share_clamped_or_left_by_mode_class": {
                key: self._share_clamped_or_left(value) for key, value in self._by_mode_class.items()},
            "changed_legs": speeds_by_mode,
        }
