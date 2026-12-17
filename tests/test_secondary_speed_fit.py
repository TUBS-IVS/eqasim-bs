"""Count of the secondary legs whose desired length does not fit the donor's travel time (issue #818).

The reference is the weighted 99 % quantile of the implied speed of the MiD legs of the same mode
and travel-time band (``speed_fit.speed_reference``); the count compares every leg of a plan build
with it (``speed_fit.speed_fit_counts``). A wrong band edge, a leg without a travel time counted as
rated, or a lost reference would move the reported excess without any error.
"""
import copy
import json
import math
import pathlib
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from braunschweig.constants import ROUTED_DETOUR_FACTOR
from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from braunschweig.popsim import speed_fit
from braunschweig.popsim.speed_fit import (
    SPEED_FIT_REFERENCE_KEY, implied_speed_kmh, merge_speed_fit_counts, speed_fit_counts, speed_reference,
)

TAG = "[braunschweig.secondary_chainsolvers] "


# --- where the module lives ---------------------------------------------------------------------

def test_the_distance_layer_stage_does_not_import_the_chain_solver_package():
    """The layer builder computes the reference; neither importing it nor computing the reference may load the
    secondary location stage (a lazy import inside the reference step would pass an import-only check)."""
    code = ("import sys; import pandas as pd; from braunschweig.popsim import distance_distributions as dd; "
            "dd._implied_speed_reference(pd.DataFrame({'mode': ['car'], 'travel_time': [600.0], "
            "'distance': [1000.0], 'weight': [1.0]})); "
            "print('braunschweig.synthesis.locations.secondary_chainsolvers' in sys.modules)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            cwd=str(pathlib.Path(__file__).resolve().parents[1]))
    assert result.stdout.strip().splitlines()[-1] == "False"


# --- the implied speed ---------------------------------------------------------------------------

def test_implied_speed_is_routed_metres_over_seconds_and_needs_a_positive_finite_travel_time():
    assert implied_speed_kmh(1000.0, 360.0) == 1000.0 * ROUTED_DETOUR_FACTOR / 360.0 * 3.6
    for travel_time_s in (0.0, -5.0, math.nan, math.inf):
        assert implied_speed_kmh(1000.0, travel_time_s) is None


# --- the reference from the survey legs ----------------------------------------------------------

def _speed_at(km, seconds=600.0):
    return km * 1000.0 * ROUTED_DETOUR_FACTOR / seconds * 3.6


def _reference_legs(top_weight=1.0):
    """600 car legs of 600 s (1 to 600 km), 499 of 1200 s, and three of 0 s that cannot be rated."""
    km = np.arange(1.0, 601.0)
    legs = pd.DataFrame({"mode": "car", "travel_time": 600.0, "distance": km * 1000.0, "weight": 1.0})
    legs.loc[legs.index[-1], "weight"] = top_weight
    short = pd.DataFrame({"mode": "car", "travel_time": 1200.0, "distance": np.arange(1.0, 500.0) * 1000.0,
                          "weight": 1.0})
    instant = pd.DataFrame({"mode": "car", "travel_time": 0.0, "distance": [1000.0] * 3, "weight": 1.0})
    return pd.concat([instant, legs, short], ignore_index=True)


def test_reference_is_the_weighted_quantile_per_band_and_needs_500_rated_legs():
    reference = speed_reference(_reference_legs())["car"]
    assert reference["band_bounds_s"] == [300.0, 900.0, 1800.0, 3600.0]
    assert reference["n_legs"] == [0, 600, 499, 0, 0]  # the three legs of 0 s are not rated
    assert reference["p99_kmh"] == [None, _speed_at(594.0), None, None, None]
    assert reference["p95_kmh"] == [None, _speed_at(570.0), None, None, None]


def test_a_heavy_leg_at_the_top_moves_the_quantile_to_it():
    reference = speed_reference(_reference_legs(top_weight=100.0))["car"]
    assert reference["p99_kmh"][1] == reference["p95_kmh"][1] == _speed_at(600.0)


# --- the count of one plan build -----------------------------------------------------------------

#: Every band has a 99 % speed of 50 km/h except the one from 15 to 30 minutes.
REFERENCE_50 = {"band_bounds_s": [300.0, 900.0, 1800.0, 3600.0], "p95_kmh": [40.0, 40.0, None, 40.0, 40.0],
                "p99_kmh": [50.0, 50.0, None, 50.0, 50.0], "n_legs": [900, 900, 120, 900, 900]}


def _hand_built(bad_travel_time_s=math.nan):
    """Six car legs in two problems: two above 50 km/h, two below, one without a travel time, one in the
    band without a reference."""
    problems = [{"modes": ["car"] * 3, "travel_times": [600.0, 600.0, 4000.0]},
                {"modes": ["car"] * 3, "travel_times": [4000.0, bad_travel_time_s, 1200.0]}]
    plans = pd.DataFrame({"_problem_idx": [0, 0, 0, 1, 1, 1], "_leg_index": [0, 1, 2, 0, 1, 2],
                          # 78 km/h, 7.8 km/h, 117 km/h, 1.17 km/h, no travel time, no reference
                          "distance_meters": [10000.0, 1000.0, 100000.0, 1000.0, 5000.0, 5000.0]})
    return plans, problems


def _layers(structure, reference=REFERENCE_50):
    entry = {"bounds": np.array([np.inf]),
             "distributions": [{"cdf": np.array([1.0]), "values": np.array([1.0]), "weights": np.array([1.0])}]}
    if reference is not None:
        entry[SPEED_FIT_REFERENCE_KEY] = reference
    if structure == "legacy":
        return {"car": entry}
    return {"shop": {"car": copy.deepcopy(entry)}, "leisure": {"car": copy.deepcopy(entry)}}


@pytest.mark.parametrize("structure", ["purpose_layered", "legacy"])
@pytest.mark.parametrize("bad_travel_time_s", [0.0, math.nan, math.inf])
def test_count_rates_only_legs_with_a_travel_time_and_a_reference(structure, bad_travel_time_s):
    plans, problems = _hand_built(bad_travel_time_s)
    counts = speed_fit_counts(plans, problems, _layers(structure))
    car = counts["by_mode"]["car"]
    assert {key: car[key] for key in ("n_legs", "n_rated", "n_without_travel_time", "n_without_reference",
                                      "n_above_p99")} == dict(n_legs=6, n_rated=4, n_without_travel_time=1,
                                                              n_without_reference=1, n_above_p99=2)
    assert car["expected_above_p99"] == pytest.approx(0.04)
    assert car["excess"] == pytest.approx(2 - 0.04)
    bands = counts["by_mode_and_band"]["car"]
    assert bands[speed_fit.band_label(1)]["n_above_p99"] == 1 and bands[speed_fit.band_label(1)]["n_rated"] == 2
    assert bands[speed_fit.band_label(4)]["n_above_p99"] == 1 and bands[speed_fit.band_label(4)]["n_rated"] == 2
    assert bands[speed_fit.band_label(2)]["n_without_reference"] == 1
    assert bands[speed_fit.NO_TRAVEL_TIME_BAND]["n_without_travel_time"] == 1
    assert counts["by_layer_label"] == {}


def test_the_label_breakdown_sums_to_the_mode_totals():
    plans, problems = _hand_built()
    plans[sc.DISTANCE_LABEL_COLUMN] = ["leisure", "leisure", None, "other", "leisure", "other"]
    counts = speed_fit_counts(plans, problems, _layers("purpose_layered"))
    labels = counts["by_layer_label"]
    assert set(labels) == {"leisure", "other", speed_fit.UNLABELLED}
    for key in ("n_legs", "n_rated", "n_without_travel_time", "n_without_reference", "n_above_p99"):
        assert sum(by_mode["car"][key] for by_mode in labels.values()) == counts["by_mode"]["car"][key]
    assert labels["leisure"]["car"]["n_above_p99"] == 1 and labels[speed_fit.UNLABELLED]["car"]["n_above_p99"] == 1


def test_without_any_reference_no_leg_is_rated():
    plans, problems = _hand_built()
    car = speed_fit_counts(plans, problems, _layers("purpose_layered", reference=None))["by_mode"]["car"]
    assert (car["n_legs"], car["n_without_reference"], car["n_rated"], car["n_above_p99"]) == (6, 6, 0, 0)


def test_merging_two_builds_equals_counting_their_legs_together():
    plans, problems = _hand_built()
    plans[sc.DISTANCE_LABEL_COLUMN] = ["leisure", "leisure", None, "other", "leisure", "other"]
    layers = _layers("purpose_layered")
    merged = merge_speed_fit_counts(speed_fit_counts(plans.iloc[:2], problems, layers),
                                    speed_fit_counts(plans.iloc[2:], problems, layers))
    assert merged == speed_fit_counts(plans, problems, layers)


def test_the_report_block_states_the_unbounded_chains_the_count_leaves_out_summed_over_passes(capsys):
    plans, problems = _hand_built()
    problems = problems + [{"modes": ["walk"] * 4, "travel_times": [600.0] * 4}]  # an unbounded chain: not in plans
    shared = {"speed_fit_counts": {}, "speed_fit_unbounded": {"n_chains": 0, "n_legs": 0},
              "distance_distributions": _layers("purpose_layered")}
    sc._add_speed_fit_counts(shared, plans, problems, [2])  # first pass: one unbounded chain of four legs
    sc._add_speed_fit_counts(shared, plans, problems, [2, 2])  # second pass: two
    block = sc._report_speed_fit(shared["speed_fit_counts"], shared["speed_fit_unbounded"])

    assert block["unbounded_chains_left_out"] == {"n_chains": 3, "n_legs": 12}
    assert block["by_mode"]["car"]["n_legs"] == 12 and "walk" not in block["by_mode"]
    assert "left out: 3 unbounded chains (12 legs)" in capsys.readouterr().out


# --- the stage -----------------------------------------------------------------------------------

#: The desired distances of the chain-repair stage fixture, pinned on the code before the count existed
#: (issue #818, Task 1): the count must not touch the random stream or the plan frame.
PINNED_DESIRED_DISTANCES_M = {
    False: [[400.0, 400.0, 900.0, 700.0, 1600.0, 900.0, 300.0, 5200.0, 700.0, 2200.0, 2900.0, 500.0, 500.0,
             2200.0, 500.0, 900.0, 5200.0]],
    True: [[400.0, 400.0, 900.0, 300.0, 5200.0, 700.0, 400.0, 1100.0, 700.0, 700.0, 900.0, 500.0, 2200.0, 7500.0],
           [300.0, 700.0]],
}

#: 99 % speeds of the stage fixture (every trip there takes ten minutes, band 5 to 15 minutes).
STAGE_P99_KMH = {"car": 30.0, "walk": 5.0, "bicycle": 10.0}


@pytest.mark.parametrize("two_pass", [False, True], ids=["one pass", "two passes"])
def test_stage_counts_every_plan_build_and_keeps_the_desired_distances(tmp_path, monkeypatch, capsys, two_pass):
    pytest.importorskip("chainsolvers")
    from tests.test_secondary_chain_repair_stage import REPORT_FILENAME, _RepairExecuteCtx

    built = []
    build = sc._build_plans_for_pass

    def recording(problems, shared):
        result = build(problems, shared)
        built.append((result[0].copy(), copy.deepcopy(problems), list(result[2])))
        return result

    monkeypatch.setattr(sc, "_build_plans_for_pass", recording)
    ctx = _RepairExecuteCtx(tmp_path, two_pass=two_pass)
    layers = ctx._stages["synthesis.population.spatial.secondary.distance_distributions"]
    for modes in layers.values():
        for mode, entry in modes.items():
            entry[SPEED_FIT_REFERENCE_KEY] = dict(REFERENCE_50, p99_kmh=[STAGE_P99_KMH[mode]] * 5)
    sc.execute(ctx)

    assert [plans["distance_meters"].tolist() for plans, _, _ in built] == PINNED_DESIRED_DISTANCES_M[two_pass]
    block = json.loads((tmp_path / REPORT_FILENAME).read_text(encoding="utf-8"))["speed_fit"]
    legs = pd.concat([pd.DataFrame({
        "mode": [problems[p]["modes"][leg] for p, leg in zip(plans["_problem_idx"], plans["_leg_index"])],
        "speed": plans["distance_meters"] / 1000.0 * 1.3 * 6.0}) for plans, problems, _ in built])
    assert set(block["by_mode"]) == set(legs["mode"])
    for mode, mode_legs in legs.groupby("mode"):
        counts = block["by_mode"][mode]
        assert counts["n_legs"] == counts["n_rated"] == len(mode_legs)
        assert counts["n_above_p99"] == int((mode_legs["speed"] > STAGE_P99_KMH[mode]).sum())
        assert block["by_mode_and_band"][mode][speed_fit.band_label(1)]["n_rated"] == len(mode_legs)
    assert sum(counts["n_above_p99"] for counts in block["by_mode"].values()) > 0
    # The block states what the count leaves out: the unbounded chains of every pass, with their legs.
    assert block["unbounded_chains_left_out"] == {
        "n_chains": sum(len(unbounded) for _, _, unbounded in built),
        "n_legs": sum(len(problems[i]["modes"]) for _, problems, unbounded in built for i in unbounded)}

    out = capsys.readouterr().out
    assert TAG + "the count covers bounded chains only; left out: " in out
    lines = [line for line in out.splitlines() if line.startswith(TAG + "speed fit ")]
    assert sorted(line[len(TAG + "speed fit "):].split(":")[0] for line in lines) == sorted(block["by_mode"])
