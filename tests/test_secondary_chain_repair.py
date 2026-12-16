"""Feasibility repair of secondary chains (issue #818): the pure functions and the report object.

Spec: docs/superpowers/specs/2026-12-16-secondary-destinations-design.md. The functions take their
draws as callables, so every test below runs on hand-computed numbers without the stage.
"""
import numpy as np
import pytest

from braunschweig.synthesis.locations.secondary_chainsolvers.chain_repair import (
    ChainRepairReport,
    ChainRepairSettings,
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
    for kwargs in (dict(mode="always", max_draws=10), dict(mode="redraw", max_draws=0)):
        with pytest.raises(ValueError):
            ChainRepairSettings(random_seed=1, **kwargs)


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


def test_report_rejects_unknown_labels():
    report = ChainRepairReport()
    for args in (("other", "walk", "feasible"), ("same_point", "bus", "feasible"), ("same_point", "walk", "fixed")):
        with pytest.raises(ValueError):
            report.add_chain(*args)
