"""Feasibility repair of secondary chains (issue #818): the pure functions and the report object.

Spec: docs/superpowers/specs/2026-12-16-secondary-destinations-design.md. The functions take their
draws as callables, so every test below runs on hand-computed numbers without the stage.
"""
import numpy as np
import pytest

from braunschweig.synthesis.locations.secondary_chainsolvers.chain_repair import (
    ChainRepairReport,
    ChainRepairSettings,
    adjustable_legs_of,
    chain_generator,
    chain_type_of,
    feasible_interval_m,
    infeasibility_m,
    is_feasible,
    mode_class_of,
    repair_chain,
    repair_chain_in_blocks,
)


PINNED_FIRST_NUMBER = 0.3181064860442019  # first random_sample() of chain_generator(1234, 17, 2)


def test_feasible_first_draw_is_returned_untouched_and_draws_nothing():
    calls = []
    out, outcome = repair_chain(np.array([3000., 4000.]), 5000., lambda: calls.append(1),
                                lambda i, lo, hi: calls.append(2), mode="redraw_then_longest_leg", max_draws=10)
    assert outcome == "feasible" and out.tolist() == [3000., 4000.] and not calls


def test_redraw_stops_at_the_first_feasible_draw():
    draws = iter([np.array([100., 200.]), np.array([2500., 2600.]), np.array([9., 9.])])
    out, outcome = repair_chain(np.array([100., 100.]), 5000., lambda: next(draws), None, mode="redraw", max_draws=10)
    assert outcome == "redraw" and out.tolist() == [2500., 2600.]


def test_redraw_alone_returns_the_least_infeasible_draw():
    draws = iter([np.array([1000., 1000.]), np.array([2000., 2000.]), np.array([500., 500.])])
    out, outcome = repair_chain(np.array([100., 100.]), 5000., lambda: next(draws), None, mode="redraw", max_draws=3)
    assert outcome == "left" and out.tolist() == [2000., 2000.]


def test_longest_leg_is_asked_for_exactly_its_interval_and_the_short_leg_stays():
    # 300 m on foot to a shop near work, then by car; the ends are 12 km apart
    asked = []

    def within(leg_index, lower_m, upper_m):
        asked.append((leg_index, lower_m, upper_m))
        return 12100.

    out, outcome = repair_chain(np.array([300., 20000.]), 12000., lambda: np.array([300., 20000.]), within,
                                mode="redraw_then_longest_leg", max_draws=2)
    assert outcome == "longest_leg" and out.tolist() == [300., 12100.] and asked == [(1, 11700., 12300.)]


def test_cell_without_a_fitting_value_sets_the_longest_leg_to_the_nearest_feasible_length():
    out, outcome = repair_chain(np.array([500., 800.]), 7000., lambda: np.array([500., 800.]), lambda i, lo, hi: None,
                                mode="redraw_then_longest_leg", max_draws=3)
    assert outcome == "clamped" and out.tolist() == [500., 6500.] and infeasibility_m(out, 7000.) == 0.0


#: A chain back to the same point whose longest leg is exactly as long as the two others together
#: (three MiD distances over the detour factor); the sums miss that by a rounding remainder.
DEGENERATE_M = np.array([1.7307692307692306, 1.5076923076923077, 0.22307692307692306]) * 1000.0


def _repair_singly(first_m, draws, within, taken):
    def draw_all():
        taken.append(1)
        return draws[len(taken) - 1]
    return repair_chain(first_m, 0.0, draw_all, within, mode="redraw_then_longest_leg", max_draws=len(draws))


def _repair_in_blocks(first_m, draws, within, taken):
    def start_redraws():
        taken.append(1)
        return np.random.RandomState(0), lambda uniforms: np.array(draws[:len(uniforms)])
    return repair_chain_in_blocks(first_m, 0.0, start_redraws, lambda _generator, *interval: within(*interval),
                                  mode="redraw_then_longest_leg", max_draws=len(draws))


@pytest.mark.parametrize("repair", [_repair_singly, _repair_in_blocks], ids=["single", "blocks"])
def test_a_rounding_remainder_does_not_make_a_chain_infeasible(repair):
    assert 0.0 < infeasibility_m(DEGENERATE_M, 0.0) < 1e-9
    taken = []
    out, outcome = repair(DEGENERATE_M, [np.array([300., 400., 500.])], None, taken)
    assert outcome == "feasible" and out.tobytes() == DEGENERATE_M.tobytes() and not taken
    # the first feasible redraw wins, the degenerate one before the one that fits with room to spare
    draws = [np.array([100., 100., 2000.]), DEGENERATE_M, np.array([300., 400., 500.])]
    out, outcome = repair(np.array([100., 100., 1000.]), draws, None, taken)
    assert outcome == "redraw" and out.tobytes() == DEGENERATE_M.tobytes()


@pytest.mark.parametrize("repair", [_repair_singly, _repair_in_blocks], ids=["single", "blocks"])
def test_a_chain_one_millimetre_short_is_still_repaired(repair):
    short_m = DEGENERATE_M + np.array([0.001, 0.0, 0.0])
    out, outcome = repair(short_m, [short_m, short_m], lambda leg_index, lower_m, upper_m: None, [])
    assert outcome == "clamped" and out[1:].tolist() == short_m[1:].tolist()
    assert out[0] == pytest.approx(DEGENERATE_M[0], abs=1e-9)
    assert is_feasible(infeasibility_m(out, 0.0)) and not is_feasible(infeasibility_m(short_m, 0.0))


def _repair_given_draws_singly(first_m, gap_m, draws, within, adjustable_legs, clamp_priority=None):
    remaining = iter(draws)
    return repair_chain(first_m, gap_m, lambda: np.array(next(remaining)), within, mode="redraw_then_longest_leg",
                        max_draws=len(draws), adjustable_legs=adjustable_legs, clamp_priority=clamp_priority)


def _repair_given_draws_in_blocks(first_m, gap_m, draws, within, adjustable_legs, clamp_priority=None):
    def start_redraws():
        return np.random.RandomState(0), lambda uniforms: np.array(draws[:len(uniforms)], dtype=float)
    return repair_chain_in_blocks(first_m, gap_m, start_redraws, lambda _generator, *interval: within(*interval),
                                  mode="redraw_then_longest_leg", max_draws=len(draws), adjustable_legs=adjustable_legs,
                                  clamp_priority=clamp_priority)


@pytest.mark.parametrize("repair", [_repair_given_draws_singly, _repair_given_draws_in_blocks],
                         ids=["single", "blocks"])
def test_redraw_of_the_adjustable_legs_keeps_the_other_legs_at_their_first_draw(repair):
    # 300 m on foot, then by car; the ends are 12 km apart. All legs: the first redraw closes the
    # chain with an 11 km walk. Car leg only: the walk stays 300 m, the second redraw closes it.
    first_m, draws = np.array([300., 20000.]), [[11000., 1500.], [9000., 12100.]]
    out, outcome = repair(first_m, 12000., draws, None, None)
    assert outcome == "redraw" and out.tolist() == [11000., 1500.]
    out, outcome = repair(first_m, 12000., draws, None, [1])
    assert outcome == "redraw" and out.tolist() == [300., 12100.]


#: Walk, car, pt back to the same point (legs 0, 1, 2), car and pt adjustable. The redraw keeps the
#: walk at 9000 m and is less infeasible than the first draw, so phase two starts from
#: [9000, 600, 650]. Admissible intervals from the other kept legs: pt [8400, 9600], car [8350, 9650],
#: walk [50, 1250].
_KEPT_FIRST_M, _KEPT_DRAWS = [9000., 500., 700.], [[100., 600., 650.]]
_ASK_PT, _ASK_CAR, _ASK_WALK = (2, 8400., 9600.), (1, 8350., 9650.), (0, 50., 1250.)


@pytest.mark.parametrize("repair", [_repair_given_draws_singly, _repair_given_draws_in_blocks],
                         ids=["single", "blocks"])
@pytest.mark.parametrize("first_m,draws,cells,priority,expected_m,outcome,asked", [
    # The longest motorised leg (pt) has an admissible value: it is fitted, nothing else is asked.
    (_KEPT_FIRST_M, _KEPT_DRAWS, {2: 8500.}, None, [9000., 600., 8500.], "longest_leg", [_ASK_PT]),
    # pt has none: the next motorised leg (car) is asked for ITS interval and fitted.
    (_KEPT_FIRST_M, _KEPT_DRAWS, {1: 9000.}, None, [9000., 9000., 650.], "longest_leg", [_ASK_PT, _ASK_CAR]),
    # No motorised leg has one: the motorised leg with the longest travel time (car, 1200 s) is
    # clamped, not the longest motorised leg (pt). The walk leg is never asked, although its own cell
    # would hold an admissible value, and keeps its first draw whatever its travel time.
    (_KEPT_FIRST_M, _KEPT_DRAWS, {0: 1200.}, [5000., 1200., 600.], [9000., 8350., 650.], "clamped",
     [_ASK_PT, _ASK_CAR]),
    # Equal travel times: the longer kept leg (pt) is clamped.
    (_KEPT_FIRST_M, _KEPT_DRAWS, {}, [5000., 900., 900.], [9000., 600., 8400.], "clamped", [_ASK_PT, _ASK_CAR]),
    # Equally long car and pt legs, no priority: asked and clamped in leg order.
    ([9000., 700., 700.], [[1., 700., 700.]], {}, None, [9000., 8300., 700.], "clamped",
     [(1, 8300., 9700.), (2, 8300., 9700.)]),
], ids=["longest motorised leg", "second motorised leg", "longest travel time clamped, walk kept",
        "equal travel times: longer leg clamped", "first of equal legs"])
def test_phase_two_tries_only_the_motorised_legs_and_clamps_by_travel_time(
        repair, first_m, draws, cells, priority, expected_m, outcome, asked):
    calls = []

    def within(leg_index, lower_m, upper_m):
        calls.append((leg_index, lower_m, upper_m))
        return cells.get(leg_index)

    out, got = repair(np.array(first_m), 0.0, draws, within, [1, 2], priority)
    assert got == outcome and out.tolist() == expected_m and calls == asked
    assert is_feasible(infeasibility_m(out, 0.0))


@pytest.mark.parametrize("repair", [_repair_given_draws_singly, _repair_given_draws_in_blocks],
                         ids=["single", "blocks"])
def test_known_limit_the_clamp_priority_ignores_the_direction_of_the_change(repair):
    """Documents a KNOWN LIMIT of ADR-0267 D4, not a wish: when a motorised leg is itself longer than the
    other legs plus the gap, the clamp still falls on the leg with the longest travel time, so that leg is
    LENGTHENED to close the chain instead of the over-long leg being shortened. Walk 300 m (held), car A
    50 km in 300 s, car B 2 km in 1800 s, gap 0, no cell holds an admissible value. Under the rule the
    short car leg B (the longer travel time) grows to 49,700 m; under all legs the over-long car leg A
    shrinks to 2,300 m. A later guard would change this deliberately and must change this test with it.
    """
    first_m, draws = np.array([300., 50000., 2000.]), [[300., 50000., 2000.]]
    out, outcome = repair(first_m, 0.0, draws, lambda leg_index, lower_m, upper_m: None, [1, 2], [0., 300., 1800.])
    assert outcome == "clamped" and out.tolist() == [300., 50000., 49700.]
    out, outcome = repair(first_m, 0.0, draws, lambda leg_index, lower_m, upper_m: None, None)
    assert outcome == "clamped" and out.tolist() == [300., 2300., 2000.]


def test_without_adjustable_legs_phase_two_asks_the_longest_leg_once():
    # The rule before ADR-0267's phase-two change: one leg, one question, then the clamp.
    calls = []
    out, outcome = repair_chain(np.array(_KEPT_FIRST_M), 0.0, lambda: np.array([9000., 600., 650.]),
                                lambda *ask: calls.append(ask), mode="redraw_then_longest_leg", max_draws=1)
    assert outcome == "clamped" and calls == [_ASK_WALK] and out.tolist() == [1250., 600., 650.]


@pytest.mark.parametrize("adjustable_legs,clamp_priority", [(None, [1., 2.]), ([1], [1.]), ([1], [1., np.nan])],
                         ids=["without adjustable legs", "one number short", "not finite"])
def test_a_clamp_priority_that_does_not_fit_the_chain_raises(adjustable_legs, clamp_priority):
    with pytest.raises(ValueError, match="clamp_priority"):
        repair_chain(np.array([100., 100.]), 5000., lambda: np.array([1., 1.]), None, mode="redraw_then_longest_leg",
                     max_draws=1, adjustable_legs=adjustable_legs, clamp_priority=clamp_priority)


@pytest.mark.parametrize("adjustable_legs", [[], [2], [-1]], ids=["none", "beyond the last leg", "negative"])
def test_adjustable_legs_outside_the_chain_raise(adjustable_legs):
    with pytest.raises(ValueError, match="adjustable_legs"):
        repair_chain(np.array([100., 100.]), 5000., lambda: np.array([1., 1.]), None, mode="redraw", max_draws=1,
                     adjustable_legs=adjustable_legs)


@pytest.mark.parametrize("modes,rule,expected", [
    (["walk", "car"], "motorised_legs", (1,)),
    (["walk", "car", "bicycle", "pt", "car_passenger", "bike"], "motorised_legs", (1, 3, 4)),
    (["walk", "car"], "all_legs", None),
    (["car", "pt"], "motorised_legs", None),       # not mixed: every leg moves, as today
    (["walk", "bicycle"], "motorised_legs", None),
    (["walk", "taxi"], "motorised_legs", None),    # mixed without a motorised leg: today's rule
    (["car", "taxi"], "motorised_legs", (0,)),     # an unknown mode is held fixed like a walk leg
], ids=["walk and car", "every mode", "all legs", "motorised", "non-motorised", "mixed without motorised",
        "unknown mode held fixed"])
def test_adjustable_legs_are_the_motorised_legs_of_a_mixed_chain_only(modes, rule, expected):
    assert adjustable_legs_of(modes, rule) == expected


def test_interval_keeps_the_second_longest_leg_feasible():
    assert feasible_interval_m(np.array([4000., 1000.]), 0.0) == (3000., 5000.)


def test_interval_of_a_single_leg_chain_is_the_gap():
    assert feasible_interval_m(np.array([]), 800.) == (800., 800.)


def test_chain_generator_is_stable_across_id_types_and_distinct_per_chain():
    first = chain_generator(1234, 17, 2).random_sample()
    assert first == chain_generator(1234, "17", 2).random_sample()
    assert first != chain_generator(1234, 17, 3).random_sample()
    assert first != chain_generator(1235, 17, 2).random_sample()
    # pinned literal: both CI platforms must produce the same stream
    assert first == PINNED_FIRST_NUMBER


def test_settings_reject_an_unknown_mode_and_zero_draws():
    for kwargs in (dict(mode="always", max_draws=10, mixed_chains="all_legs"),
                   dict(mode="redraw", max_draws=0, mixed_chains="all_legs"),
                   dict(mode="redraw", max_draws=10, mixed_chains="walk_legs")):
        with pytest.raises(ValueError):
            ChainRepairSettings(random_seed=1, **kwargs)
    with pytest.raises(ValueError):
        adjustable_legs_of(["walk", "car"], "walk_legs")


def test_settings_have_no_default_rule_for_mixed_chains():
    # No caller gets a rule silently (issue #818): leaving it out is a TypeError.
    with pytest.raises(TypeError):
        ChainRepairSettings("redraw", 10, 1)
    assert ChainRepairSettings("redraw", 10, 1, "motorised_legs").mixed_chains == "motorised_legs"


def test_mode_class_and_chain_type():
    chains = (["walk", "walk"], ["walk", "bicycle"], ["car", "pt"], ["walk", "car"])
    assert [mode_class_of(modes) for modes in chains] == ["walk", "non_motorised", "motorised", "mixed"]
    assert chain_type_of(0.5) == "same_point" and chain_type_of(1.0) == "different_ends"


def test_direct_round_trips_are_counted_apart_and_enter_no_share():
    report = ChainRepairReport()
    report.add_direct_round_trip()
    report.add_direct_round_trip()
    report.add_chain("different_ends", "walk", "clamped")
    report.add_chain("same_point", "motorised", "feasible")
    out = report.as_dict()
    assert out["direct_round_trips"] == 2 and out["chains"] == 2
    assert sum(out["outcomes"].values()) == 2 and out["share_clamped_or_left"] == 0.5
    assert out["by_mode_class"]["walk"]["clamped"] == 1 and out["by_chain_type"]["same_point"]["feasible"] == 1


def test_report_adds_passes_and_takes_speed_quantiles_from_all_legs_together():
    report = ChainRepairReport()
    for speed in (4.0, 6.0):             # first placement pass
        report.add_changed_leg("walk", speed, False)
    for speed in (8.0, 40.0, None):      # second placement pass
        report.add_changed_leg("walk", speed, speed is not None and speed > 30)
    walk = report.as_dict()["changed_legs"]["walk"]
    assert walk["n"] == 5 and walk["n_without_travel_time"] == 1 and walk["n_beyond_plan_check_limit"] == 1
    assert walk["speed_kmh_p50"] == 7.0  # the median of 4, 6, 8 and 40, not a mean of the passes' medians


def test_empty_report_has_zero_counts_and_no_quantiles():
    out = ChainRepairReport().as_dict()
    assert out["chains"] == 0 and out["share_clamped_or_left"] == 0.0 and out["changed_legs"] == {}
    assert out["mixed_chains_without_motorised_leg"] == 0 and out["chains_with_unknown_mode"] == 0


def test_report_rejects_unknown_labels():
    report = ChainRepairReport()
    for args in (("other", "walk", "feasible"), ("same_point", "bus", "feasible"), ("same_point", "walk", "fixed")):
        with pytest.raises(ValueError):
            report.add_chain(*args)
