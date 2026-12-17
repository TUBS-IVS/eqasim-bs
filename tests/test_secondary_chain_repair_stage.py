"""Chain repair in the plan builder and the stage of the secondary destinations (issue #818).

The repair rules themselves are tested in ``tests/test_secondary_chain_repair.py``. Here: which
random stream, counter and report each step of the plan builder touches, and what the stage writes.
A shifted stream or a counter moved twice would change every desired distance without an error.
"""
import copy
import dataclasses
import json
import math

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point
from synpp.pipeline import ConfigurationContext

from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from braunschweig.synthesis.locations.secondary_chainsolvers import chain_repair, plans as plans_module
from braunschweig.synthesis.locations.secondary_chainsolvers.chain_repair import (
    OUTCOMES, ChainRepairReport, ChainRepairSettings, chain_generator, infeasibility_m, is_feasible, repair_chain,
)
from braunschweig.synthesis.locations.secondary_chainsolvers.distance_sampling import (
    _resample_cdf, _sample_leg_distance, _sample_leg_distance_within,
)
from tests.test_passive_joint_two_pass import (  # noqa: F401  (fake_chainsolvers_module: fixture)
    _configure_context, _ExecuteCtx, fake_chainsolvers_module,
)
from tests.test_secondary_chain_repair import DEGENERATE_M
from tests.test_secondary_fixed_anchor_distances import _state, _trips
from tests.test_secondary_loops_stage import (  # noqa: F401  (stage_doubles: fixture)
    PERSONS, TRIPS_WITH_LOOPS, _loop_config, _LoopExecuteCtx, _trips as _loop_trips, stage_doubles,
)
from tests.test_secondary_stage_options_survive_flatten import _production_config

REPAIR = "redraw_then_longest_leg"
REPORT_FILENAME = "secondary_locations_report.json"
TAG = "[braunschweig.secondary_chainsolvers] "
CITY = 71


class _Uniform:
    """A generator stub returning one preset uniform number; counts its calls."""

    def __init__(self, value):
        self.value, self.calls = value, 0

    def random_sample(self):
        self.calls += 1
        return self.value


def _cell(*values, cdf=None, dtype=float):
    cdf = np.arange(1, len(values) + 1) / len(values) if cdf is None else cdf
    return {"values": np.array(values, dtype=dtype), "cdf": np.array(cdf, dtype=dtype)}


def _layer(*values, cdf=None, modes=("car", "walk", "bicycle"), dtype=float, **fields):
    return {mode: {"bounds": np.array([]), "distributions": [_cell(*values, cdf=cdf, dtype=dtype)], **fields}
            for mode in modes}


def _problems(trips, work_m=5000.0):
    """Assignment problems with every home at the origin and every work place ``work_m`` east of it."""
    persons = trips["person_id"].unique()
    primary = pd.DataFrame({"person_id": persons, "home": [Point(0, 0)] * len(persons),
                            "work": [Point(work_m, 0)] * len(persons), "education": [Point(0, 0)] * len(persons)})
    return list(sc.find_assignment_problems(trips, primary))


def _repair_state(layers, mode=REPAIR, *, stream_seed=1234, run_seed=1234, max_draws=50,
                  mixed_chains="all_legs", **overrides):
    """Shared state with the repair in ``mode`` and the rule ``mixed_chains`` (the settings have no default)."""
    return {**_state(), "distance_distributions": layers, "random": np.random.RandomState(stream_seed),
            "chain_repair": ChainRepairSettings(mode=mode, max_draws=max_draws, random_seed=run_seed,
                                         mixed_chains=mixed_chains),
            "chain_repair_report": None if mode == "off" else ChainRepairReport(),
            "chain_repair_limits_m": {"walk": 5000.0, "bicycle": 30000.0}, **overrides}


def _distances_by_person(plans):
    persons = plans["unique_person_id"].str.split("#").str[0].astype(int)
    return plans["distance_meters"].groupby(persons).apply(list).to_dict()


# --- the draw inside an interval ---------------------------------------------------------------

def test_within_draw_takes_only_admissible_values_with_their_weights():
    layers = {"shop": _layer(500, 1000, 2000, 4000, cdf=[.1, .4, .8, 1.], region_factors={CITY: 0.8})}

    def within(random, lower_m, upper_m, region_type=None):
        return _sample_leg_distance_within(layers, "car", 600.0, "shop", 1.0, random, lower_m, upper_m, region_type)

    # The admissible values 1000 and 2000 weigh 0.3 and 0.4: the first one up to 3/7 = 0.4286.
    for uniform, expected_m in ((0.40, 1000.0), (0.45, 2000.0)):
        stub = _Uniform(uniform)
        assert within(stub, 900, 2500) == expected_m and stub.calls == 1
    assert within(_Uniform(0.5), 2000, 2000) == 2000.0  # both bounds belong to the interval
    random = np.random.RandomState(7)
    assert within(random, 5000, 6000) is None
    assert random.random_sample() == np.random.RandomState(7).random_sample()
    assert within(_Uniform(0.5), 700, 900, region_type=CITY) == 800.0


def test_within_draw_weights_a_falling_cdf_like_the_plain_draw():
    """The inherited mode factors (``LEGACY_MODE_CDF_FACTORS``) can make a cdf fall slightly; its raw steps then
    hold a negative weight. The plain draw counts the steps below its number, whatever their order."""
    layers = {"shop": _layer(500, 1000, 2000, cdf=[.5, 1.04, 1.])}
    uniforms = (np.arange(1000) + 0.5) / 1000
    plain = [_sample_leg_distance(layers, "car", 600.0, "shop", 1.0, _Uniform(u)) for u in uniforms]
    within = [_sample_leg_distance_within(layers, "car", 600.0, "shop", 1.0, _Uniform(u), 0.0, 9000.0)
              for u in uniforms]
    assert within == plain and set(plain) == {500.0, 1000.0}


@pytest.mark.parametrize("region_fields,purpose,mode_keyed", [
    ({}, "shop", False),
    ({"region_factors": {CITY: 0.8}}, "shop", False),
    ({"region_factors": {CITY: 1.5}, "max_distance_m": 2500.0}, "shop", False),
    ({"region_factors": {CITY: 1.5}, "max_distance_m": 5000.0}, "shop", False),
    ({}, "leisure", True),  # the legacy leisure factor of 2 applies to mode-keyed layers only
    ({"region_factors": {CITY: 0.8}, "dtype": np.float32}, "shop", False),
], ids=["no factor", "factor 0.8", "limit below the largest value", "limit above it", "legacy leisure factor",
        "float32 layer"])
def test_within_draw_and_the_plain_draw_transform_a_value_alike(region_fields, purpose, mode_keyed):
    cdf = np.array([.1, .4, .8, 1.])
    layer = _layer(333.3, 1000.1, 2000.7, 4000.9, cdf=cdf, **region_fields)
    layers = layer if mode_keyed else {purpose: layer}
    drawn = []
    for uniform in cdf - 0.05:
        plain_m = _sample_leg_distance(layers, "car", 600.0, purpose, 2.0, _Uniform(uniform), CITY)
        assert _sample_leg_distance_within(layers, "car", 600.0, purpose, 2.0, _Uniform(0.5), plain_m, plain_m,
                                           CITY) == plain_m
        drawn.append(plain_m)
    assert len(set(drawn)) == 4


# --- the plan builder: streams, counters and the report ------------------------------------------

#: Three legs of these layers never reach a work place 5 km away (at most 4200 m) and always close
#: a chain back to the same point (1400 m is at most twice 1000 m).
SHORT_LAYERS = {purpose: _layer(*(base + step for step in (0, 70, 150, 260, 350)))
                for purpose, base in (("shop", 1000), ("shop_daily", 1010), ("leisure", 1020), ("home", 1030),
                                      ("work", 1050))}


def _infeasible_then_feasible_chain():
    # The infeasible chain comes first: a repair drawing from the shared stream would shift person 2.
    return _problems(pd.concat([_trips("home", "shop", "leisure", "work"),
                                _trips("home", "shop", "leisure", "home", person=2)]))


def test_off_and_none_give_the_same_frame_bytes_and_random_state():
    problems = _infeasible_then_feasible_chain()
    off, none = _repair_state(SHORT_LAYERS, "off"), _repair_state(SHORT_LAYERS, chain_repair=None)
    with_off, with_none = (sc._build_plans_for_pass(problems, state) for state in (off, none))
    pd.testing.assert_frame_equal(with_off[0], with_none[0], check_exact=True)
    assert with_off[0]["distance_meters"].to_numpy().tobytes() == with_none[0]["distance_meters"].to_numpy().tobytes()
    assert with_off[1:] == with_none[1:]
    assert off["random"].random_sample() == none["random"].random_sample()
    assert with_off[0]["distance_meters"].iloc[:3].sum() < 5000.0  # nothing was repaired
    assert none["chain_repair_report"].as_dict()["chains"] == 0


def test_feasible_chain_and_shared_stream_are_identical_with_the_repair_on():
    problems = _infeasible_then_feasible_chain()
    off, on = _repair_state(SHORT_LAYERS, "off"), _repair_state(SHORT_LAYERS)
    plans_off, plans_on = (sc._build_plans_for_pass(problems, state)[0] for state in (off, on))
    feasible = plans_off["_problem_idx"] == 1
    pd.testing.assert_frame_equal(plans_on[feasible], plans_off[feasible], check_exact=True)
    assert plans_off.loc[feasible, "distance_meters"].nunique() == 3
    assert plans_on.loc[~feasible, "distance_meters"].sum() == pytest.approx(5000.0)
    assert on["random"].random_sample() == off["random"].random_sample()
    outcomes = on["chain_repair_report"].as_dict()["outcomes"]
    assert {name: n for name, n in outcomes.items() if n} == {"feasible": 1, "clamped": 1}


def test_redraws_repeat_the_legs_own_layers_on_the_chains_own_stream():
    """A repaired chain depends on the run seed, the person and the chain's position, never on the
    shared stream; every leg keeps the layer, band and region factor of its first draw."""
    daily, work = np.arange(500.0, 6000.0, 137.0), np.arange(550.0, 6000.0, 151.0)
    layers = {"shop": _layer(1.0), "shop_daily": _layer(*daily, region_factors={CITY: 0.8}), "work": _layer(*work),
              "home": _layer(1.0)}
    short_trip = {"values": np.array([1.0]), "cdf": np.array([1.0])}
    for layer in (layers["shop_daily"]["car"], layers["work"]["car"]):  # 600 s lies in the second band
        layer.update(bounds=np.array([300.0]), distributions=[short_trip, *layer["distributions"]])
    problems = _problems(_trips("home", "shop", "work", "home", "shop", "work"))

    def repaired(run_seed):
        """The distances of the chains repaired by a redraw, per chain, over 20 shared streams."""
        found = {0: set(), 1: set()}
        n_chains = 0
        for stream_seed in range(20):
            def build(mode):
                state = _repair_state(layers, mode, stream_seed=stream_seed, run_seed=run_seed,
                                      region_type_by_person=pd.Series({1: CITY}))
                return sc._build_plans_for_pass(problems, state)[0], state["chain_repair_report"]
            (plans, report), (first, _) = build(REPAIR), build("off")
            assert report.as_dict()["outcomes"]["redraw"] + report.as_dict()["outcomes"]["feasible"] == 2
            for chain in found:
                drawn, final = (frame.loc[frame["_problem_idx"] == chain, "distance_meters"].tolist()
                                for frame in (first, plans))
                if drawn != final:
                    found[chain].add(tuple(final))
                    n_chains += 1
        assert n_chains > 10
        return found

    found = repaired(run_seed=1234)
    assert len(found[0]) == len(found[1]) == 1  # one result each, whatever the shared stream held
    assert found[0] != found[1]
    assert repaired(run_seed=1235) != found
    for to_shop_m, to_work_m in (*found[0], *found[1]):
        assert to_shop_m in set(daily * 0.8) and to_work_m in set(work)


def test_longest_leg_is_drawn_from_its_own_mode_band_and_region():
    """A walk of 300 m to a shop, then by car to work, 5000 m from home: the car leg must be 4700 to 5300 m.
    Its own cell (car, second band, factor 0.8) holds one such value, 5200 m, too rare to be drawn by a
    redraw. The neighbouring cells hold others: 5000 m unscaled or in the first band, 5100 m on foot."""
    work = {**_layer(5100, modes=("walk",)), "car": {
        "bounds": np.array([300.0, np.inf]), "region_factors": {CITY: 0.8},
        "distributions": [_cell(6250), _cell(5000, 6500, 20000, cdf=[0.5, 0.5 + 1e-9, 1.0])]}}
    trips = _trips("home", "shop", "work").assign(mode=["walk", "car"])
    state = _repair_state({"shop_daily": _layer(300), "work": work}, max_draws=5,
                          region_type_by_person=pd.Series({1: CITY}))
    plans = sc._build_plans_for_pass(_problems(trips), state)[0]
    assert plans["distance_meters"].tolist() == [300.0, 5200.0]
    assert state["chain_repair_report"].as_dict()["by_mode_class"]["mixed"]["longest_leg"] == 1


@pytest.mark.parametrize("travel_times,expected_m", [
    ([600, 1200, 600], [1000.0, 3900.0, 100.0]),
    # A donor travel time that is not finite ranks like 0 s for the clamp (``plans._repaired_distances``): the second
    # car leg then ranks last and the first car leg is clamped instead (to 4100 m), whatever the value is.
    ([600, math.nan, 600], [4100.0, 800.0, 100.0]),
    ([600, math.inf, 600], [4100.0, 800.0, 100.0]),
], ids=["finite times", "second car leg without a travel time", "second car leg with an infinite travel time"])
def test_clamp_falls_on_the_motorised_leg_with_the_longest_travel_time_and_the_walk_stays(travel_times, expected_m):
    """By car to a shop (1000 m, 600 s), by car to leisure (800 m, 1200 s), on foot to work 5000 m from
    home (100 m). No car cell holds an admissible length, so phase two clamps: the second car leg, whose
    travel time is longer, to its lower bound 3900 m; not the longer first car leg (to 4100 m). The walk
    cell would hold an admissible 4000 m (inside the walk's interval [3200, 6800], too rare for the first
    draw), but a held leg is never asked: the walk keeps its first draw."""
    layers = {"shop_daily": _layer(1000, modes=("car",)), "leisure": _layer(800, modes=("car",)),
              "work": _layer(100, 4000, cdf=[1.0 - 1e-9, 1.0], modes=("walk",))}
    trips = _trips("home", "shop", "leisure", "work").assign(mode=["car", "car", "walk"], travel_time=travel_times)
    state = _repair_state(layers, max_draws=3, mixed_chains="motorised_legs")
    plans = sc._build_plans_for_pass(_problems(trips), state)[0]
    assert plans["distance_meters"].tolist() == expected_m
    assert state["chain_repair_report"].as_dict()["outcomes"]["clamped"] == 1


def _random_layers(rng, *, mode_keyed):
    """Layers of every mode with two bands. Distances in whole 250 m make equally infeasible redraws
    frequent; a fifth of the cdfs falls in places, as the legacy mode factors can make it. The pt layer
    draws the three legs of ``DEGENERATE_M``, or a first leg that is far too long."""
    def layer():
        modes = {}
        for mode, scale_m in (("car", 5000.0), ("walk", 900.0), ("bicycle", 2500.0)):
            cells = []
            for band_scale in (0.5, 1.0):
                values = np.sort(np.ceil(rng.lognormal(np.log(scale_m * band_scale), 0.8, 30) / 250.0) * 250.0)
                weights = rng.random_sample(30) ** 4
                values[-1], weights[-1] = 250.0 * rng.randint(20, 100), 1e-9  # too rare for any redraw
                cdf = np.cumsum(weights)
                cells.append({"values": values, "cdf": _resample_cdf(cdf / cdf[-1], rng.choice([0.0, 0.0, 0.0, 0.5, -0.9]))})
            modes[mode] = {"bounds": np.array([700.0, np.inf]), "distributions": cells}
        if not mode_keyed:
            modes["car"].update(region_factors={CITY: 0.8, 77: 1.5}, max_distance_m=9000.0)
        longest, second, third = DEGENERATE_M
        modes["pt"] = {"bounds": np.array([700.0, 1000.0, np.inf]),
                       "distributions": [_cell(longest, 5.0 * longest), _cell(second), _cell(third)]}
        return modes
    return layer() if mode_keyed else {purpose: layer() for purpose in ("shop", "leisure", "other", "home", "work")}


def _random_problems(rng, n):
    problems = []
    for person in range(n):
        size = int(rng.choice([1, 2, 3, 4, 9], p=[0.3, 0.3, 0.2, 0.15, 0.05]))  # numpy sums 8 and more in blocks
        same_point = size > 1 and rng.random_sample() < 0.4
        destination = np.zeros((1, 2)) if same_point else rng.normal(0.0, 9000.0, (1, 2))
        problems.append({
            "person_id": person, "activity_index": int(rng.randint(1, 5)), "size": size,
            "purposes": list(rng.choice(["shop", "leisure", "other"], size)),
            "modes": list(rng.choice(["car", "walk", "bicycle"], size + 1)),
            "travel_times": rng.choice([600.0, 1200.0], size + 1), "origin": np.zeros((1, 2)), "destination": destination,
            "destination_purpose": "home" if same_point else "work", "region_type": int(rng.choice([CITY, 72, 77]))})
    problems += [{  # back to the same point by pt, see the pt layer
        "person_id": n + extra, "activity_index": 1, "size": 2, "purposes": ["shop", "other"], "modes": ["pt"] * 3,
        "travel_times": np.array([600.0, 900.0, 1200.0]), "origin": np.zeros((1, 2)), "destination": np.zeros((1, 2)),
        "destination_purpose": "home", "region_type": CITY} for extra in range(6)]
    return problems


def _motorised_legs_of_mixed(modes):
    """The legs the rule ``motorised_legs`` may change, hand-listed for the reference: car, car
    passenger and pt legs of a chain that also walks or cycles; ``None`` for any other chain."""
    motorised = [index for index, mode in enumerate(modes) if mode in ("car", "car_passenger", "pt")]
    return motorised if motorised and len(motorised) < len(modes) else None


@pytest.mark.parametrize("mixed_chains", ["all_legs", "motorised_legs"])
@pytest.mark.parametrize("mode_keyed", [False, True], ids=["region factors", "legacy layers"])
@pytest.mark.parametrize("blocks,max_draws,n_chains", [
    ((4, 8), (1, 3, 4, 5, 12, 13, 30), 60),  # within, at and between the ends of the first three blocks
    (None, (1000, 1200), 80),                # the production block sizes
], ids=["small blocks", "production blocks"])
def test_block_redraws_equal_single_redraws_bit_for_bit(monkeypatch, mode_keyed, blocks, max_draws, n_chains,
                                                         mixed_chains):
    """The plan builder redraws in blocks; ``repair_chain`` with one draw at a time is the reference:
    the same bytes, the same outcome and the same next number of the chain's generator. Under
    ``motorised_legs`` the reference gets the motorised legs of every mixed chain as adjustable."""
    if blocks is not None:
        monkeypatch.setattr(chain_repair, "FIRST_BLOCK_DRAWS", blocks[0])
        monkeypatch.setattr(chain_repair, "NEXT_BLOCK_DRAWS", blocks[1])
    generators = {}

    def recorded_generator(run_seed, person_id, activity_index):
        generators[person_id] = chain_generator(run_seed, person_id, activity_index)
        return generators[person_id]

    monkeypatch.setattr(plans_module, "chain_generator", recorded_generator)
    rng, outcomes, rounded, n_asked = np.random.RandomState(818), [], [], [0]
    for draws in max_draws:
        layers, problems = _random_layers(rng, mode_keyed=mode_keyed), _random_problems(rng, n_chains)
        for mode in ("redraw", REPAIR):
            generators.clear()
            switches = dict(shop_subtype_decider=None, fixed_anchor_distances=not mode_keyed, leisure_corr=1.7)
            state = _repair_state(layers, mode, max_draws=draws, mixed_chains=mixed_chains, **switches)
            plans = sc._build_plans_for_pass(problems, state)[0]
            first = sc._build_plans_for_pass(problems, _repair_state(layers, "off", **switches))[0]
            report = ChainRepairReport()
            n_motorised_rule = 0
            for index, problem in enumerate(problems):
                adjustable = (_motorised_legs_of_mixed(problem["modes"]) if mixed_chains == "motorised_legs"
                              else None)
                # The plan builder clamps by the legs' travel times; the reference gets them by hand.
                priority = None if adjustable is None else list(problem["travel_times"])
                gap_m = math.dist((0.0, 0.0), problem["destination"][0])
                end = "other" if mode_keyed else problem["destination_purpose"]
                legs = list(zip(problem["modes"], problem["travel_times"], [*problem["purposes"], end]))
                single = chain_generator(1234, problem["person_id"], problem["activity_index"])

                def draw_all():
                    return np.array([_sample_leg_distance(layers, *leg, 1.7, single, problem["region_type"])
                                     for leg in legs])

                def within(leg_index, lower_m, upper_m):
                    # A held (walk or bicycle) leg is never asked in phase two.
                    assert adjustable is None or leg_index in adjustable, (index, leg_index)
                    n_asked[0] += int(adjustable is not None)
                    return _sample_leg_distance_within(layers, *legs[leg_index], 1.7, single, lower_m, upper_m,
                                                       problem["region_type"])

                drawn_m, final_m = (frame.loc[frame["_problem_idx"] == index, "distance_meters"].to_numpy()
                                    for frame in (first, plans))
                expected_m, outcome = repair_chain(drawn_m, gap_m, draw_all, within, mode=mode, max_draws=draws,
                                                   adjustable_legs=adjustable, clamp_priority=priority)
                assert final_m.tobytes() == np.asarray(expected_m).tobytes(), (draws, mode, index, outcome)
                n_motorised_rule += int(adjustable is not None and outcome != "feasible")
                assert (problem["person_id"] in generators) == (outcome != "feasible")
                if outcome != "feasible":
                    assert generators[problem["person_id"]].random_sample() == single.random_sample()
                if mode == REPAIR:
                    assert is_feasible(infeasibility_m(final_m, gap_m))
                if infeasibility_m(final_m, gap_m) > 0.0:
                    rounded.append(outcome)
                report.add_chain("same_point", "mixed", outcome)
            built = state["chain_repair_report"].as_dict()
            assert built["outcomes"] == report.as_dict()["outcomes"]
            assert built["chains_repaired_on_motorised_legs"] == n_motorised_rule
            assert (n_motorised_rule > 0) == (mixed_chains == "motorised_legs")
            outcomes.append(report.as_dict()["outcomes"])
    assert all(sum(counts[outcome] for counts in outcomes) for outcome in OUTCOMES)
    assert (n_asked[0] > 0) == (mixed_chains == "motorised_legs")  # phase two of the rule is exercised
    assert {"feasible", "redraw"} <= set(rounded)  # both kinds of draw met a rounding remainder


def test_motorised_legs_rule_changes_only_the_motorised_legs_of_infeasible_mixed_chains():
    """Under ``motorised_legs`` an infeasible mixed chain keeps every walk and bicycle leg at its first
    draw and ends feasible; every other chain gets exactly what ``all_legs`` gives it. The rule draws
    nothing from the shared stream and leaves the draw counters as they are. That ``all_legs`` is the
    rule before the option is covered by ``test_block_redraws_equal_single_redraws_bit_for_bit`` and
    ``test_adjustable_legs_are_the_motorised_legs_of_a_mixed_chain_only``."""
    rng = np.random.RandomState(819)
    layers, problems = _random_layers(rng, mode_keyed=False), _random_problems(rng, 120)
    builds = {}
    for rule in ("all_legs", "motorised_legs", "off"):
        state = _repair_state(layers, "off" if rule == "off" else REPAIR, mixed_chains="all_legs" if rule == "off" else rule)
        plans, _, _, stats, _ = sc._build_plans_for_pass(problems, state)
        report = state["chain_repair_report"]
        builds[rule] = (plans, stats, None if report is None else report.as_dict(), state["random"].get_state())
    today, strict, first = builds["all_legs"], builds["motorised_legs"], builds["off"]

    for build in (today, strict):  # neither rule draws from the shared stream
        assert build[3][0] == first[3][0] and np.array_equal(build[3][1], first[3][1])
        assert build[3][2:] == first[3][2:]
    assert strict[1] == today[1]  # the draw counters keep their keys and values

    n_strict = n_walk_moved_today = 0
    for index, problem in enumerate(problems):
        drawn_m, today_m, strict_m = (build[0].loc[build[0]["_problem_idx"] == index, "distance_meters"].to_numpy()
                                      for build in (first, today, strict))
        gap_m = math.dist((0.0, 0.0), problem["destination"][0])
        motorised = np.isin(problem["modes"], ["car", "car_passenger", "pt"])
        if motorised.any() and not motorised.all() and not is_feasible(infeasibility_m(drawn_m, gap_m)):
            n_strict += 1
            assert strict_m[~motorised].tobytes() == drawn_m[~motorised].tobytes(), index
            assert is_feasible(infeasibility_m(strict_m, gap_m)), index
            n_walk_moved_today += int(not np.array_equal(today_m[~motorised], drawn_m[~motorised]))
        else:
            assert strict_m.tobytes() == today_m.tobytes(), index
    assert n_strict > 10 and n_walk_moved_today > 0  # the rule is exercised and changes results
    assert strict[2]["chains_repaired_on_motorised_legs"] == n_strict
    assert today[2]["chains_repaired_on_motorised_legs"] == 0
    assert strict[2]["chains"] == today[2]["chains"]


def test_chain_between_two_places_is_closed_by_its_longest_leg():
    state = _repair_state(_state()["distance_distributions"])
    plans = sc._build_plans_for_pass(_problems(_trips("home", "shop", "work")), state)[0]
    assert plans["distance_meters"].tolist() == [1000.0, 4000.0]
    report = state["chain_repair_report"].as_dict()
    assert report["chains"] == report["outcomes"]["clamped"] == 1
    assert report["by_chain_type"]["different_ends"]["clamped"] == 1
    assert report["by_mode_class"]["motorised"]["clamped"] == 1


def test_location_category_is_drawn_for_the_final_distance():
    asked = []

    def decide(purpose, mode, distance_m):
        asked.append((purpose, distance_m))
        return "leisure_sports", False

    state = _repair_state({"shop": _layer(400), "leisure": _layer(3000), "work": _layer(600)},
                          shop_subtype_decider=None, srv_location_decider=decide)
    plans, _, _, stats, desired_by_category = sc._build_plans_for_pass(
        _problems(_trips("home", "leisure", "shop", "work")), state)
    assert plans["distance_meters"].tolist() == [4000.0, 400.0, 600.0]
    assert asked == [("leisure", 4000.0)]
    assert desired_by_category == {"leisure_sports": [4.0]} and stats["srv_location_leisure_sports"] == 1


def test_direct_round_trip_is_never_repaired_and_is_counted_apart():
    problems = _problems(_trips("home", "shop", "home"))
    state = _repair_state(_state()["distance_distributions"])
    assert sc._build_plans_for_pass(problems, state)[0]["distance_meters"].tolist() == [1000.0, 1000.0]
    report = state["chain_repair_report"].as_dict()
    assert report["direct_round_trips"] == 1 and report["chains"] == 0 and not any(report["outcomes"].values())
    # Without the shared distance both legs are drawn (1000 m out, 9000 m back) and stay as drawn:
    # the repair neither changes them nor draws from the shared stream, exactly as with the repair off.
    off = _repair_state(_state()["distance_distributions"], "off", fixed_anchor_distances=False)
    state = _repair_state(_state()["distance_distributions"], fixed_anchor_distances=False)
    plans_off, plans_on = (sc._build_plans_for_pass(problems, s)[0] for s in (off, state))
    assert plans_on["distance_meters"].tolist() == [1000.0, 9000.0]
    assert plans_on["distance_meters"].to_numpy().tobytes() == plans_off["distance_meters"].to_numpy().tobytes()
    state_on, state_off = state["random"].get_state(), off["random"].get_state()
    assert state_on[0] == state_off[0] and state_on[2:] == state_off[2:]
    assert np.array_equal(state_on[1], state_off[1])
    report = state["chain_repair_report"].as_dict()
    assert report["direct_round_trips"] == 1 and report["chains"] == 0 and not any(report["outcomes"].values())


@pytest.mark.parametrize("work_m,travel_time_s,final_m,speed_kmh,n_beyond", [
    (7000.0, 600.0, 6500.0, 50.7, 1),
    (5400.0, 600.0, 4900.0, 38.22, 0),  # the limit of 5000 m is a straight line; routed it is 6370 m
    (7000.0, 0.0, 6500.0, None, 1),     # no travel time: counted, not rated
])
def test_changed_walk_leg_reports_its_speed_and_the_plan_check_limit(work_m, travel_time_s, final_m, speed_kmh,
                                                                     n_beyond):
    trips = _trips("home", "shop", "work").assign(mode="walk", travel_time=travel_time_s)
    state = _repair_state({"shop_daily": _layer(500), "work": _layer(800)})
    plans = sc._build_plans_for_pass(_problems(trips, work_m), state)[0]
    assert plans["distance_meters"].tolist() == [500.0, final_m]
    changed = state["chain_repair_report"].as_dict()["changed_legs"]
    assert set(changed) == {"walk"}
    assert changed["walk"]["n"] == 1 and changed["walk"]["n_beyond_plan_check_limit"] == n_beyond
    assert changed["walk"]["n_without_travel_time"] == int(speed_kmh is None)
    for quantile in ("p50", "p90", "p99"):
        assert changed["walk"][f"speed_kmh_{quantile}"] == (
            None if speed_kmh is None else pytest.approx(speed_kmh))


def test_draw_counters_keep_their_keys_and_integer_values_with_the_repair_on():
    layers = {purpose: _layer(1000, 1100, 1200, region_factors={CITY: 0.9})
              for purpose in ("shop", "leisure", "home", "work")}  # no shop_daily layer: the counted fallback
    reports = {}
    for mode in ("off", "redraw", REPAIR):
        state = _repair_state(layers, mode, region_type_by_person=pd.Series({1: CITY, 2: 72}),
                              srv_location_decider=lambda *_: ("leisure_sports", True))
        stats = sc._build_plans_for_pass(_infeasible_then_feasible_chain(), state)[3]
        reports[mode] = {"subtype_stats": stats}
    off, on = reports["off"]["subtype_stats"], reports[REPAIR]["subtype_stats"]
    assert on == off == reports["redraw"]["subtype_stats"]
    assert on["distance_layer_fallback"] == 2 and on["region_factor_applied"] == on["region_factor_pooled"] == 3
    assert all(isinstance(value, int) for value in on.values())
    assert sc._sum_subtype_stats([reports[REPAIR], reports[REPAIR]]) == {key: 2 * n for key, n in off.items()}


def test_empty_problem_list_gives_the_empty_frame_and_an_empty_report():
    state = _repair_state(SHORT_LAYERS)
    plans, meta, unbounded, _, _ = sc._build_plans_for_pass([], state)
    assert plans.empty and meta == unbounded == []
    assert state["chain_repair_report"].as_dict() == ChainRepairReport().as_dict()


@pytest.mark.parametrize("missing", ["chain_repair_report", "chain_repair_limits_m"])
def test_repair_without_a_report_or_its_limits_raises(missing):
    with pytest.raises(ValueError, match=missing):
        sc._build_plans_for_pass([], _repair_state(SHORT_LAYERS, **{missing: None}))


# --- the stage -----------------------------------------------------------------------------------

#: Person 2 is a child taken along by adult 1 to the shop (the passive joint link of #385): with the
#: two-pass switch on it is solved in the second pass, from the adult's shop to home.
STAGE_DIARIES = {1: ("car", "home", "shop", "home"), 2: ("walk", "home", "shop", "leisure", "home"),
                 3: ("walk", "home", "shop", "leisure", "work", "home"),
                 4: ("bicycle", "home", "leisure", "other", "home"),
                 5: ("walk", "home", "leisure", "home"), 6: ("car", "home", "shop", "leisure", "shop", "work")}


def _stage_trips():
    rows = [(person, index, *legs, mode) for person, (mode, *purposes) in STAGE_DIARIES.items()
            for index, legs in enumerate(zip(purposes[:-1], purposes[1:]))]
    trips = pd.DataFrame(rows, columns=["person_id", "trip_index", "preceding_purpose", "following_purpose", "mode"])
    trips["departure_time"] = 28800.0 + 3600.0 * trips["trip_index"]
    trips["arrival_time"] = trips["departure_time"] + 600.0
    trips["W_ID"] = trips["trip_index"] + 1
    joint = (trips["person_id"] == 2) & (trips["trip_index"] == 0)
    trips["passive_pair_status"] = np.where(joint, "paired", None)
    for column in ("passive_pair_adult_p_id", "passive_pair_adult_w_id"):
        trips[column] = np.where(joint, 1.0, np.nan)
    return trips


class _RepairExecuteCtx(_ExecuteCtx):
    """``_ExecuteCtx`` with diaries that need a repair, a stage directory and the repair on."""

    def __init__(self, tmp_path, *, two_pass, **config):
        persons = pd.DataFrame({"person_id": list(STAGE_DIARIES), "household_id": [10, 10, 30, 40, 50, 60],
                                "source_H_ID": [100, 100, 300, 400, 500, 600], "source_P_ID": [1, 2, 1, 1, 1, 1]})
        super().__init__(df_persons=persons, **{
            "escort_passive_joint_location": two_pass, "secondary_distance_by_purpose": True,
            sc.KEY_CHAIN_REPAIR: REPAIR, sc.KEY_CHAIN_REPAIR_MAX_DRAWS: 3, **config})
        crs = "EPSG:25832"
        # A leg home (4 km and more) never closes a chain over leisure (at most 700 m) from a shop
        # (at most 2.2 km from home) or from person 4's home: each pass has chains to repair.
        layers = {"shop": _layer(400, 900, 2200), "leisure": _layer(300, 500, 700), "other": _layer(400, 900, 2200),
                  "home": _layer(4000, 6000, 9000), "work": _layer(3000, 5200, 7500)}
        persons_at = {"person_id": persons["person_id"], "geometry": [Point(5000, 0)] * len(persons)}
        self._stages.update({
            "synthesis.population.trips.final": _stage_trips(),
            "synthesis.population.spatial.home.locations": gpd.GeoDataFrame(
                {"household_id": persons["household_id"].unique(), "geometry": [Point(0, 0)] * 5}, crs=crs),
            "synthesis.population.spatial.primary.locations": (
                gpd.GeoDataFrame(persons_at, crs=crs), gpd.GeoDataFrame(persons_at, crs=crs)),
            "synthesis.population.spatial.secondary.distance_distributions": layers,
            "synthesis.locations.secondary": gpd.GeoDataFrame({
                "location_id": [f"sec_{i}" for i in range(400)], "offers_shop": True, "offers_leisure": True,
                "offers_other": True,
                "geometry": [Point(-4000.0 + 600.0 * (i % 20), -6000.0 + 600.0 * (i // 20)) for i in range(400)]},
                crs=crs)})
        self._path = tmp_path

    def path(self):
        return str(self._path)


def _recorded_passes(monkeypatch):
    """Record the problems, shared state and random state each placement pass builds its plans from."""
    build, passes = sc._build_plans_for_pass, []

    def recording(problems, shared):
        passes.append((copy.deepcopy(problems), shared, shared["random"].get_state()))
        return build(problems, shared)

    monkeypatch.setattr(sc, "_build_plans_for_pass", recording)

    def rebuild(index, mode):
        problems, shared, random_state = passes[index]
        random = np.random.RandomState()
        random.set_state(random_state)
        report = ChainRepairReport()
        settings = dataclasses.replace(shared["chain_repair"], mode=mode)
        plans, meta, *_ = build(problems, dict(shared, random=random, chain_repair=settings, chain_repair_report=report))
        return plans, len(meta), report.as_dict()

    return passes, rebuild


@pytest.mark.parametrize("two_pass", [False, True], ids=["one pass", "two passes"])
def test_stage_report_covers_one_pass_and_both_passes_with_one_denominator(tmp_path, monkeypatch, capsys, two_pass):
    pytest.importorskip("chainsolvers")
    passes, rebuild = _recorded_passes(monkeypatch)
    sc.execute(_RepairExecuteCtx(tmp_path, two_pass=two_pass))
    written = json.loads((tmp_path / REPORT_FILENAME).read_text(encoding="utf-8"))
    assert set(written) == {"chain_repair", "speed_fit"}
    block = written["chain_repair"]
    assert (block["mode"], block["max_draws"], block["mixed_chains"]) == (REPAIR, 3, "motorised_legs")

    assert len(passes) == (2 if two_pass else 1)
    assert {(shared["chain_repair"].max_draws, shared["chain_repair"].mixed_chains)
            for _, shared, _ in passes} == {(3, "motorised_legs")}
    builds = [rebuild(index, REPAIR) for index in range(len(passes))]
    assert block["chains"] + block["direct_round_trips"] == sum(n_bounded for _, n_bounded, _ in builds)
    assert block["chains"] >= 4 and block["direct_round_trips"] == 2
    assert sum(block["outcomes"].values()) == block["chains"]
    for breakdown in ("by_chain_type", "by_mode_class"):
        assert sum(sum(counts.values()) for counts in block[breakdown].values()) == block["chains"]
    for outcome, count in block["outcomes"].items():
        assert count == sum(report["outcomes"][outcome] for _, _, report in builds)
    assert block["direct_round_trips"] == sum(report["direct_round_trips"] for _, _, report in builds)

    # The quantiles pool the changed legs of all passes; taken here from the frames, not from the report.
    changed = []
    for index, (plans, _, _) in enumerate(builds):
        first_draws = rebuild(index, "off")[0]
        modes = [passes[index][0][problem]["modes"][leg]
                 for problem, leg in zip(plans["_problem_idx"], plans["_leg_index"])]
        speeds = plans["distance_meters"] / 1000.0 * 1.3 * 6.0  # every trip takes ten minutes
        changed.append(pd.DataFrame({"mode": modes, "speed": speeds})[
            (plans["distance_meters"] != first_draws["distance_meters"]).to_numpy()])
    assert all(len(legs) for legs in changed)
    pooled = pd.concat(changed)
    assert set(block["changed_legs"]) == set(pooled["mode"])
    for mode, legs in pooled.groupby("mode"):
        assert block["changed_legs"][mode]["n"] == len(legs)
        assert block["changed_legs"][mode]["speed_kmh_p90"] == pytest.approx(np.percentile(legs["speed"], 90))

    rate_lines = [line for line in capsys.readouterr().out.splitlines() if "chain repair" in line]
    assert len(rate_lines) == len(set(rate_lines)) >= 3


def test_each_mode_is_judged_by_its_own_plan_check_limit(tmp_path):
    pytest.importorskip("chainsolvers")
    sc.execute(_RepairExecuteCtx(tmp_path, two_pass=False, **{
        "braunschweig.plan_check.walk_max_distance_m": 1.0, "braunschweig.plan_check.bicycle_max_distance_m": 1e6}))
    changed = json.loads((tmp_path / REPORT_FILENAME).read_text(encoding="utf-8"))["chain_repair"]["changed_legs"]
    assert changed["walk"]["n_beyond_plan_check_limit"] == changed["walk"]["n"] > 0
    assert changed["bicycle"]["n"] > 0 and changed["bicycle"]["n_beyond_plan_check_limit"] == 0


def test_only_the_speed_fit_block_with_the_repair_and_the_loops_off(tmp_path):
    """The count of legs that do not fit their travel time runs always (issue #818); nothing else is written."""
    pytest.importorskip("chainsolvers")
    sc.execute(_RepairExecuteCtx(tmp_path, two_pass=False, **{sc.KEY_CHAIN_REPAIR: "off"}))
    assert [path.name for path in tmp_path.iterdir()] == [REPORT_FILENAME]
    assert set(json.loads((tmp_path / REPORT_FILENAME).read_text(encoding="utf-8"))) == {"speed_fit"}


def test_the_loops_block_is_unchanged_next_to_the_repair_block(tmp_path, stage_doubles):  # noqa: F811
    written = {}
    for mode in ("off", REPAIR):
        folder = tmp_path / mode
        folder.mkdir()
        sc.execute(_LoopExecuteCtx(folder, PERSONS, _loop_trips(TRIPS_WITH_LOOPS), **_loop_config(True),
                                   **{sc.KEY_CHAIN_REPAIR: mode}))
        written[mode] = json.loads((folder / REPORT_FILENAME).read_text(encoding="utf-8"))
    assert set(written["off"]) == {"loops"} and set(written[REPAIR]) == {"loops", "chain_repair"}
    assert written[REPAIR]["loops"] == written["off"]["loops"]


def test_warning_above_the_share(tmp_path, capsys):
    pytest.importorskip("chainsolvers")

    def warnings():
        lines = [line.removeprefix(TAG) for line in capsys.readouterr().out.splitlines()]
        return [line for line in lines if line.startswith("WARNING") and "chain repair" in line]

    sc.execute(_RepairExecuteCtx(tmp_path, two_pass=True, **{sc.KEY_CHAIN_REPAIR_WARN_SHARE: 0.0}))
    assert len(warnings()) == 1  # one for both passes; no mode class has enough chains for its own
    sc.execute(_RepairExecuteCtx(tmp_path, two_pass=True, **{sc.KEY_CHAIN_REPAIR_WARN_SHARE: 1.0}))
    assert warnings() == []

    # Overall 109 of 2,199 chains (4.96 %) stay below the 5 %; walk (10 of 100) does not; the 99
    # chains on foot and by bicycle are too few for a warning of their own.
    report = ChainRepairReport()
    for mode_class, outcome, n in (("motorised", "feasible", 2000), ("walk", "feasible", 90), ("walk", "clamped", 10),
                                   ("non_motorised", "left", 99)):
        for _ in range(n):
            report.add_chain("same_point", mode_class, outcome)
    sc._report_chain_repair(ChainRepairSettings(REPAIR, 1000, 1, "motorised_legs"), report, warn_share=0.05)
    (warning,) = warnings()
    assert "walk" in warning and "10 of 100" in warning


def test_mixed_chains_without_a_motorised_leg_are_counted_and_warned_about(capsys):
    trips = _trips("home", "shop", "work").assign(mode=["walk", "taxi"])  # taxi: outside the known mode sets
    layers = {purpose: _layer(500, modes=("walk", "taxi")) for purpose in ("shop", "shop_daily", "work")}
    reports = {}
    for rule in ("all_legs", "motorised_legs"):
        state = _repair_state(layers, mixed_chains=rule)
        sc._build_plans_for_pass(_problems(trips), state)
        reports[rule] = state["chain_repair_report"]
    counts = {rule: report.as_dict() for rule, report in reports.items()}
    assert counts["motorised_legs"]["mixed_chains_without_motorised_leg"] == 1
    assert counts["motorised_legs"]["chains"] == 1  # the counter is apart: it adds nothing to the chains
    assert counts["motorised_legs"]["chains_repaired_on_motorised_legs"] == 0  # fell back to all legs
    assert counts["all_legs"]["mixed_chains_without_motorised_leg"] == 0  # the rule asks nothing of them

    lines = []

    def warnings():
        lines[:] = capsys.readouterr().out.splitlines()
        return [line for line in lines if "WARNING" in line and "no car, car passenger or pt leg" in line]

    settings = ChainRepairSettings(REPAIR, 1000, 1, "motorised_legs")
    sc._report_chain_repair(settings, reports["motorised_legs"], warn_share=1.0)
    (warning,) = warnings()
    assert "1 mixed chains" in warning
    # The counter includes feasible chains: the text says that only the infeasible ones are repaired on all legs.
    assert "the infeasible ones among them are repaired on all their legs" in warning
    assert "were repaired on all their legs" not in warning
    # The rate line: the one infeasible mixed chain has no motorised leg, so none was repaired on motorised legs only.
    (rate,) = [line for line in lines if "0 of 1 infeasible mixed chains (0.0%)" in line]
    assert "were repaired on their motorised legs only" in rate
    sc._report_chain_repair(settings, reports["all_legs"], warn_share=1.0)
    assert warnings() == []


@pytest.mark.parametrize("modes,motorised_legs_chains", [(("walk", "taxi"), 0), (("car", "taxi"), 1)],
                         ids=["walk and taxi", "car and taxi"])
def test_chains_with_an_unknown_mode_are_counted_under_both_rules_and_warned_about(modes, motorised_legs_chains,
                                                                                    capsys):
    trips = _trips("home", "shop", "work").assign(mode=list(modes))  # taxi: outside the known mode sets
    layers = {purpose: _layer(500, modes=modes) for purpose in ("shop", "shop_daily", "work")}
    reports, stats = {}, {}
    for rule in ("all_legs", "motorised_legs"):
        state = _repair_state(layers, mixed_chains=rule)
        stats[rule] = sc._build_plans_for_pass(_problems(trips), state)[3]
        reports[rule] = state["chain_repair_report"]
    assert stats["all_legs"] == stats["motorised_legs"]  # the counter moves no draw counter
    for report in reports.values():
        assert report.as_dict()["chains_with_unknown_mode"] == 1
        assert report.as_dict()["chains"] == 1  # the counter is apart: it adds nothing to the chains
    # car + taxi: the taxi leg is held fixed, the car leg alone is adjustable and counted as repaired when infeasible
    assert reports["all_legs"].as_dict()["chains_repaired_on_motorised_legs"] == 0
    assert reports["motorised_legs"].as_dict()["chains_repaired_on_motorised_legs"] == motorised_legs_chains
    capsys.readouterr()

    lines = []

    def warnings():
        lines[:] = capsys.readouterr().out.splitlines()
        return [line for line in lines if "WARNING" in line and "outside the known modes" in line]

    for rule in ("all_legs", "motorised_legs"):
        sc._report_chain_repair(ChainRepairSettings(REPAIR, 1000, 1, rule), reports[rule], warn_share=1.0)
        (warning,) = warnings()
        assert "1 chains" in warning
        # a leg of an unknown mode is held fixed only next to a motorised leg; a chain without one is repaired on all legs
        assert "held fixed next to a motorised leg" in warning and "without a motorised leg is repaired on all" in warning
    # The last report above is motorised_legs; its rate line counts the one infeasible mixed chain.
    expected_rate = f"{motorised_legs_chains} of 1 infeasible mixed chains ({motorised_legs_chains:.1%})"
    assert any(expected_rate in line for line in lines)
    clean = ChainRepairReport()
    clean.add_chain("same_point", "motorised", "feasible")
    sc._report_chain_repair(ChainRepairSettings(REPAIR, 1000, 1, "motorised_legs"), clean, warn_share=1.0)
    assert warnings() == []


@pytest.mark.parametrize("modes", [("walk", "car"), ("bike", "pt"), ("bicycle", "car_passenger")],
                         ids=["walk and car", "bike and pt", "bicycle and car passenger"])
def test_the_known_modes_are_never_counted_as_unknown_modes(modes):
    """Every mode of the known vocabulary (walk, bike, bicycle, car, car passenger, pt) passes through the plan builder
    without a ``chains_with_unknown_mode`` count, under both rules."""
    trips = _trips("home", "shop", "work").assign(mode=list(modes))
    layers = {purpose: _layer(500, modes=modes) for purpose in ("shop", "shop_daily", "work")}
    for rule in ("all_legs", "motorised_legs"):
        state = _repair_state(layers, mixed_chains=rule)
        sc._build_plans_for_pass(_problems(trips), state)
        out = state["chain_repair_report"].as_dict()
        assert out["chains"] == 1 and out["chains_with_unknown_mode"] == 0


def test_changed_legs_are_logged_per_mode(capsys):
    report = ChainRepairReport()
    report.add_chain("same_point", "walk", "clamped")
    for speed, beyond in ((4.0, False), (6.0, True), (None, False)):
        report.add_changed_leg("walk", speed, beyond)
    sc._report_chain_repair(ChainRepairSettings(REPAIR, 1000, 1, "motorised_legs"), report, warn_share=1.0)
    lines = [line for line in capsys.readouterr().out.splitlines() if "changed walk legs" in line]
    assert len(lines) == 1
    assert "3 (implied speed km/h p50 5.0" in lines[0] and "1 without travel time" in lines[0]
    assert "1 beyond the plan-check limit" in lines[0]


@pytest.mark.parametrize("key,value", [
    ("secondary_chain_repair", "always"),
    ("secondary_chain_repair", False),  # what YAML makes of an unquoted off
    ("secondary_chain_repair_max_draws", 0),
    ("secondary_chain_repair_warn_share", 1.5),
    ("secondary_chain_repair_mixed_chains", "walk_legs"),
])
def test_unknown_mode_raises_at_configure(key, value):
    with pytest.raises(ValueError, match=key):
        sc.configure(_configure_context(**{key: value}))


@pytest.mark.parametrize("omit", [False, True], ids=["production config", "key omitted"])
def test_mixed_chains_are_repaired_on_their_motorised_legs_in_production_and_by_default(omit):
    config = _production_config()
    if omit:
        del config["secondary_chain_repair_mixed_chains"]
    context = ConfigurationContext(config)
    sc.configure(context)
    assert context.required_config["secondary_chain_repair_mixed_chains"] == "motorised_legs"
