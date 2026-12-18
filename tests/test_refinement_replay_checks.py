"""Checks of the replay wrapper of the distance class refinement (issue #818).

The wrapper is a committed run artifact, not part of the package: it is loaded from its path. Everything
tested here runs on hand-built arm reports and tiny frames; the replay itself needs the server and the
archived run and is not exercised.

The criteria are fixed in docs/superpowers/specs/2026-12-17-distance-class-refinement-design.md
("Criteria, fixed before any run"); a test failing here means the wrapper decides differently from the spec.
"""
import copy
import importlib.util
import json
import os
from pathlib import Path

import pandas as pd
import pytest

SCRIPT = (Path(__file__).resolve().parents[1] / "docs" / "runs" / "artifacts"
          / "secondary-distance-class-refinement-2026-12-18" / "refinement_replay.py")
COMMIT = "9ec35194a0000000000000000000000000000000"


@pytest.fixture(scope="module")
def wrapper():
    spec = importlib.util.spec_from_file_location("refinement_replay_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _arm(name):
    """A complete hand-built arm report in which both arms are equal, so every criterion starts at its null."""
    modes = {"walk": 5000, "bicycle": 4000, "car": 1500, "car_passenger": 300, "pt": 200}
    return {
        "arm": "redraw_then_longest_leg", "refinement_arm": name, "tree_commit": COMMIT, "tree_dirty": False,
        "wrapper_sha256": "abc", "n_plan_builds": 1, "solver_seed": 123456,
        "settings": {"secondary_distance_class_refinement": name == "on",
                     "secondary_chain_repair": "redraw_then_longest_leg",
                     "secondary_chain_repair_mixed_chains": "motorised_legs",
                     "effective_config": {"secondary_chain_repair": "redraw_then_longest_leg",
                                          "secondary_distance_class_refinement": name == "on",
                                          "braunschweig.plan_check.walk_max_distance_m": 5000}},
        "checks": {"seed_equal_base": True, "n_infeasible_beyond_tolerance": 0},
        "w12_emd": {"shop": 0.05, "leisure": 0.06, "other": 0.07, "escort": 0.08},
        "chain_repair": {"chains": 10000, "outcomes": {"feasible": 9000, "redraw": 800, "longest_leg": 100,
                                                       "clamped": 100, "left": 0}},
        "speed_fit": {"by_mode": {mode: {"n_above_p99": excess, "n_rated": 10 * excess, "excess": float(excess)}
                                  for mode, excess in modes.items()}},
        "walk_legs_beyond_limit": {"limit_m": 5000.0, "n_walk_legs": 100000, "n_desired_beyond_limit": 1000},
        "mean_desired_km_by_mode": {"walk": 1.0, "bicycle": 3.0, "car": 8.0, "car_passenger": 8.0, "pt": 6.0},
        "class_refinement": {"refined": 40 if name == "on" else 0},
    }


def _holds(wrapper, off, on):
    table = wrapper.criteria_table(off, on)
    return table.set_index("criterion")


def _set_excess(arm, mode, excess, n_above=None):
    cell = arm["speed_fit"]["by_mode"][mode]
    cell["excess"] = float(excess)
    cell["n_above_p99"] = excess if n_above is None else n_above


@pytest.mark.parametrize("bicycle, motorised, expect_bicycle, expect_motorised", [
    ((4000, 1900), (2000, 900), True, True),        # 52.5 % and 55 % down
    ((4000, 2100), (2000, 900), False, True),       # 47.5 % down misses the 50 % line
    ((4000, 1900), (2000, 1100), True, False),
    ((4000, 2000), (2000, 1000), True, True),       # exactly 50 % holds: "at least 50 %"
])
def test_gain_needs_half_the_excess_removed_for_bicycle_and_for_the_motorised_modes_together(
        wrapper, bicycle, motorised, expect_bicycle, expect_motorised):
    off, on = _arm("off"), _arm("on")
    _set_excess(off, "bicycle", bicycle[0]), _set_excess(on, "bicycle", bicycle[1])
    # Motorised is the sum of three modes: split the totals unevenly so a per-mode test would give a wrong answer.
    for arm, total in ((off, motorised[0]), (on, motorised[1])):
        _set_excess(arm, "car", total * 0.6), _set_excess(arm, "car_passenger", total * 0.3)
        _set_excess(arm, "pt", total * 0.1)
    rows = _holds(wrapper, off, on)
    assert bool(rows.loc["gain_bicycle", "holds"]) is expect_bicycle
    assert bool(rows.loc["gain_motorised", "holds"]) is expect_motorised
    assert rows.loc["gain_motorised", "off"] == pytest.approx(motorised[0])
    assert rows.loc["gain_motorised", "on"] == pytest.approx(motorised[1])


@pytest.mark.parametrize("off_excess", [0, -3.5])
def test_gain_without_an_excess_in_the_off_arm_does_not_hold_and_says_why(wrapper, off_excess):
    off, on = _arm("off"), _arm("on")
    _set_excess(off, "bicycle", off_excess, n_above=0)
    rows = _holds(wrapper, off, on)
    assert bool(rows.loc["gain_bicycle", "holds"]) is False
    assert rows.loc["gain_bicycle", "reason"] == "no excess to reduce"


def _mutate_walk_excess(value):
    def mutate(off, on):
        # Off count above the reference 10000: twice its square root is 200.
        _set_excess(off, "walk", 10000)
        _set_excess(on, "walk", value, n_above=int(value))
    return mutate


def _mutate_w12(delta):
    def mutate(off, on):
        on["w12_emd"]["leisure"] = off["w12_emd"]["leisure"] + delta
    return mutate


def _mutate_clamped(extra_pp):
    def mutate(off, on):
        on["chain_repair"]["outcomes"]["clamped"] = 100 + round(extra_pp * 100)  # 10000 chains: 1 chain = 0.01 pp
        on["chain_repair"]["outcomes"]["feasible"] = 9000 - round(extra_pp * 100)
    return mutate


def _mutate_infeasible(n):
    def mutate(off, on):
        on["checks"]["n_infeasible_beyond_tolerance"] = n
    return mutate


def _mutate_long_walk(on_count):
    def mutate(off, on):
        on["walk_legs_beyond_limit"]["n_desired_beyond_limit"] = on_count
    return mutate


def _mutate_mean(factor):
    def mutate(off, on):
        on["mean_desired_km_by_mode"]["pt"] = off["mean_desired_km_by_mode"]["pt"] * factor
    return mutate


@pytest.mark.parametrize("name, mutate, holds", [
    ("guard_walk_excess", _mutate_walk_excess(10200), True),
    ("guard_walk_excess", _mutate_walk_excess(10201), False),
    ("guard_w12_leisure", _mutate_w12(0.0001), True),
    ("guard_w12_leisure", _mutate_w12(0.00011), False),
    ("guard_clamped_share", _mutate_clamped(0.10), True),
    ("guard_clamped_share", _mutate_clamped(0.11), False),
    ("guard_infeasible_chains", _mutate_infeasible(0), True),
    ("guard_infeasible_chains", _mutate_infeasible(1), False),
    ("guard_long_walk_legs", _mutate_long_walk(1020), True),
    ("guard_long_walk_legs", _mutate_long_walk(1021), False),
    ("guard_mean_length_pt", _mutate_mean(1.010), True),
    ("guard_mean_length_pt", _mutate_mean(1.011), False),
])
def test_every_guard_holds_at_its_bound_and_fails_just_beyond(wrapper, name, mutate, holds):
    off, on = _arm("off"), _arm("on")
    mutate(off, on)
    rows = _holds(wrapper, off, on)
    assert bool(rows.loc[name, "holds"]) is holds, rows.loc[name].to_dict()


def test_the_walk_guard_uses_twice_the_square_root_of_the_off_count(wrapper):
    off, on = _arm("off"), _arm("on")
    _mutate_walk_excess(10200)(off, on)
    assert _holds(wrapper, off, on).loc["guard_walk_excess", "bound"] == pytest.approx(10000 + 200)


def test_a_mode_missing_from_one_arm_fails_its_mean_length_guard_instead_of_passing_unseen(wrapper):
    off, on = _arm("off"), _arm("on")
    del on["mean_desired_km_by_mode"]["pt"]
    assert bool(_holds(wrapper, off, on).loc["guard_mean_length_pt", "holds"]) is False


def test_the_summary_says_whether_the_gain_and_the_guards_hold(wrapper):
    off, on = _arm("off"), _arm("on")
    table = wrapper.criteria_table(off, on)
    assert wrapper.summary_line(table) == "CRITERIA: GAIN fails; GUARDS holds"  # nothing changed: no gain
    _set_excess(on, "bicycle", 100)
    for mode in ("car", "car_passenger", "pt"):
        _set_excess(on, mode, 1)
    assert wrapper.summary_line(wrapper.criteria_table(off, on)) == "CRITERIA: GAIN holds; GUARDS holds"
    on["checks"]["n_infeasible_beyond_tolerance"] = 2
    assert wrapper.summary_line(wrapper.criteria_table(off, on)) == "CRITERIA: GAIN holds; GUARDS fails"


def _change(key, value):
    def mutate(off, on):
        on[key] = value
    return mutate


def _change_off(key, value):
    def mutate(off, on):
        off[key] = value
    return mutate


@pytest.mark.parametrize("mutate, fragment", [
    (_change("tree_commit", "deadbeef"), "tree_commit"),
    (_change("tree_dirty", True), "tree_dirty"),
    (_change_off("tree_dirty", True), "tree_dirty"),
    (_change("class_refinement", {"refined": 0}), "no class was refined"),
    (_change("class_refinement", {}), "no class was refined"),
    (_change_off("class_refinement", {"refined": 3}), "refined classes"),
    (_change("wrapper_sha256", "other"), "wrapper"),
    (_change("n_plan_builds", 2), "plan build"),
    (_change_off("refinement_arm", "on"), "arm name"),
])
def test_stale_or_mislabelled_arms_are_refused(wrapper, mutate, fragment):
    off, on = _arm("off"), _arm("on")
    mutate(off, on)
    problems = wrapper.arm_problems(off, on)
    assert any(fragment in problem for problem in problems), problems


def test_a_different_solver_seed_or_a_seed_not_equal_to_the_base_fails_the_arm_check(wrapper, tmp_path, capsys):
    off, on = _arm("off"), _arm("on")
    on["solver_seed"] = 123457
    problems = wrapper.arm_problems(off, on)
    assert any("123456" in p and "123457" in p for p in problems), problems  # the message names both seeds
    code = _run_check(wrapper, tmp_path, off, on, copy.deepcopy(off), _placed(), _placed(), _placed())
    assert code != 0 and "ARM CHECK FAILED" in capsys.readouterr().out
    unequal = _arm("on")
    unequal["checks"]["seed_equal_base"] = False
    assert any("on: checks.seed_equal_base" in p for p in wrapper.arm_problems(off, unequal))
    assert wrapper.arm_problems(off, _arm("on")) == []


def test_the_key_values_and_the_other_settings_of_the_arms_are_asserted(wrapper):
    off, on = _arm("off"), _arm("on")
    assert wrapper.arm_problems(off, on) == []
    wrong_key = copy.deepcopy(on)
    wrong_key["settings"]["secondary_distance_class_refinement"] = False
    assert any("secondary_distance_class_refinement" in p for p in wrapper.arm_problems(off, wrong_key))
    other_setting = copy.deepcopy(on)
    other_setting["settings"]["effective_config"]["braunschweig.plan_check.walk_max_distance_m"] = 4000
    assert any("effective_config" in p for p in wrapper.arm_problems(off, other_setting))
    no_repair = copy.deepcopy(on)
    no_repair["settings"]["secondary_chain_repair_mixed_chains"] = None
    assert any("mixed_chains" in p for p in wrapper.arm_problems(off, no_repair))
    other_limit = copy.deepcopy(on)
    other_limit["walk_legs_beyond_limit"]["limit_m"] = 4000.0
    assert any("5000" in p for p in wrapper.arm_problems(off, other_limit))


def _write_arm_dir(directory, arm, placed):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "arm_%s.json" % arm["refinement_arm"]), "w", encoding="utf-8") as stream:
        json.dump(arm, stream)
    placed.to_pickle(os.path.join(directory, "placed_redraw_then_longest_leg.pkl"))


def _write_reference_dir(directory, arm, placed):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "arm_redraw_then_longest_leg.json"), "w", encoding="utf-8") as stream:
        json.dump(arm, stream)
    placed.to_pickle(os.path.join(directory, "placed_redraw_then_longest_leg.pkl"))


def _placed():
    return pd.DataFrame({"row": [0, 1, 2], "mode": ["walk", "car", "pt"], "desired_km": [0.5, 8.0, 6.0],
                         "realised_km": [0.5, 7.9, 6.1]})


def _run_check(wrapper, tmp_path, off, on, reference, placed_off, placed_on, placed_reference):
    _write_arm_dir(tmp_path / "off", off, placed_off)
    _write_arm_dir(tmp_path / "on", on, placed_on)
    _write_reference_dir(tmp_path / "reference", reference, placed_reference)
    args = wrapper.build_parser().parse_args([
        "check", "--off", str(tmp_path / "off"), "--on", str(tmp_path / "on"),
        "--reference-arm", str(tmp_path / "reference"), "--out", str(tmp_path / "out")])
    return wrapper.check(args)


def test_check_passes_the_null_case_writes_the_criteria_and_exits_zero_even_when_a_criterion_fails(
        wrapper, tmp_path, capsys):
    off, on = _arm("off"), _arm("on")
    reference = copy.deepcopy(off)
    code = _run_check(wrapper, tmp_path, off, on, reference, _placed(), _placed(), _placed())
    output = capsys.readouterr().out
    assert code == 0  # the gain does not hold (nothing changed), which is a result, not an error
    assert "NULL CASE PASSED" in output and "CRITERIA: GAIN fails; GUARDS holds" in output
    table = pd.read_csv(tmp_path / "out" / "criteria.csv")
    assert {"criterion", "off", "on", "bound", "holds"} <= set(table.columns)
    assert "gain_bicycle" in set(table["criterion"])


def test_check_fails_when_the_off_arm_does_not_reproduce_the_reference_arm(wrapper, tmp_path, capsys):
    off, on = _arm("off"), _arm("on")
    changed = _placed()
    changed.loc[1, "desired_km"] = 9.0
    code = _run_check(wrapper, tmp_path, off, on, copy.deepcopy(off), changed, _placed(), _placed())
    assert code != 0 and "NULL CASE FAILED" in capsys.readouterr().out

    other_repair = copy.deepcopy(off)
    other_repair["chain_repair"]["outcomes"]["clamped"] = 101
    code = _run_check(wrapper, tmp_path / "second", off, on, other_repair, _placed(), _placed(), _placed())
    assert code != 0


def test_check_fails_on_a_stale_arm_and_writes_no_criteria(wrapper, tmp_path, capsys):
    off, on = _arm("off"), _arm("on")
    on["tree_commit"] = "deadbeef"
    code = _run_check(wrapper, tmp_path, off, on, copy.deepcopy(off), _placed(), _placed(), _placed())
    assert code != 0 and "ARM CHECK FAILED" in capsys.readouterr().out
    assert not (tmp_path / "out" / "criteria.csv").exists()
