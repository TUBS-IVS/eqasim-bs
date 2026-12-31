"""Spread between two equal PopulationSim runs, the limits made from it and the 16 rules judged with them (issue #938)."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.analysis.popsim_validation.run_spread import area_spread, relative_to_reference, upper_limit

FOLDER = Path(__file__).resolve().parents[1] / "docs/runs/artifacts/popsim-private-households-100pct-2027-01-01"


def _load(name, monkeypatch):
    # The scripts of a run folder import each other from their own folder.
    monkeypatch.syspath_prepend(str(FOLDER))
    spec = importlib.util.spec_from_file_location(name, FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(__import__("sys").modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def judge(monkeypatch):
    return _load("judge", monkeypatch)


def _areas(errors, reference=100.0, measure="m"):
    return pd.DataFrame({"measure": measure, "area": [f"batch_{i:03d}" for i in range(len(errors))], "error": errors, "reference": reference})


def test_differences_of_opposite_sign_do_not_cancel_in_the_spread():
    second = pd.concat([_areas([13.0, 16.0]), _areas([5.0, 5.0], measure="n")])
    table = area_spread(pd.concat([_areas([10.0, 20.0]), _areas([5.0, 5.0], measure="n")]), second.sample(frac=1, random_state=1))
    row = table.set_index("measure").loc["m"]
    assert (row["first"], row["second"], row.difference, row.spread, row.areas) == (30.0, 29.0, -1.0, 5.0, 2)
    assert table.set_index("measure").loc["n", "spread"] == 0


def test_values_are_error_over_the_reference_of_each_run():
    value = relative_to_reference(area_spread(_areas([10.0, 20.0]), _areas([13.0, 16.0], reference=200.0))).iloc[0]
    assert (value.value_first, value.value_second, value.spread) == pytest.approx((0.15, 0.0725, 0.025))
    assert value.difference == pytest.approx(-0.0775)


@pytest.mark.parametrize("second", [
    _areas([13.0]), _areas([13.0, 16.0], measure="other"), _areas([13.0, float("nan")]),
    pd.concat([_areas([13.0, 16.0]), _areas([13.0])])], ids=["area missing", "other measure", "empty value", "doubled row"])
def test_runs_that_do_not_pair_raise(second):
    with pytest.raises(ValueError, match="run_spread"):
        area_spread(_areas([10.0, 20.0]), second)


@pytest.mark.parametrize("arguments, floors, expected", [
    ((1000, -1, 5), {}, 1015), ((1000, 40, 5), {}, 1040), ((1000, -40, 5), {}, 1040), ((1000, 0, 1), {}, 1010),
    ((0.3, 0, 0.01), dict(relative_floor=0, absolute_floor=0.1), 0.4)])
def test_the_largest_allowance_makes_the_limit(arguments, floors, expected):
    assert upper_limit(*arguments, **floors) == pytest.approx(expected)


def test_a_limit_is_never_made_from_a_missing_value():
    with pytest.raises(ValueError, match="no limit"):
        upper_limit(float("nan"), 0, 1)


# --- judge.py and limits.py on toy results of three runs -------------------------------------------------------------------

def _write_run(folder, arm, judge, *, factor=1.0, older_difference=100, persons_in_homes=7000, changes=None):
    """A complete result of measure_run.py: every measure has the value 0.2 * factor, unless `changes` names another one."""
    measures = [m for rule in judge.AREA_MEASURES.values() for m in rule]
    changes = changes or {}
    pd.concat([_areas([100.0 * changes.get(m, 0.2 * factor)] * judge.AREAS, measure=m) for m in measures]).to_csv(folder / f"by_area_{arm}.csv", index=False)
    pd.DataFrame({"county": [f"0310{i}" for i in range(8)], "persons_65plus": 1000 + older_difference, "official_65plus": 1000}).to_csv(
        folder / f"older_by_county_{arm}.csv", index=False)
    pd.DataFrame({"measure": ["municipality_persons"] * 2 + ["effective_donors"], "area": ["031010000000", "031020000000", "region"],
                  "error": [10.0 * factor, 20.0, 5.0], "reference": 0.0}).to_csv(folder / f"reported_{arm}.csv", index=False)
    (folder / f"checks_{arm}.json").write_text(json.dumps({
        "areas_solved": 60, "areas_unknown": 0, "replacement_solutions": 0, "cells_with_another_number_of_households": 0, "persons": 1000,
        "persons_rounded_target": 1000, "households_lost_or_doubled": {"x": 0}, "persons_lost_or_doubled": {"x": 0},
        "households_in_another_municipality": {"x": 0}, "swap_square_sums_changed": 0, "swap_county_sums_changed": 0,
        "cells_with_homes_and_no_household": 92, "persons_at_home_in_these_cells": persons_in_homes}))


@pytest.fixture
def runs(tmp_path, judge, monkeypatch):
    """Runs a and a2 with limits made by limits.py; returns the judge, the result folder and a writer of queue.log."""
    limits = _load("limits", monkeypatch)
    folder = tmp_path / "eval"
    folder.mkdir()
    _write_run(folder, "a", judge)
    _write_run(folder, "a2", judge, factor=1.02)
    targets = tmp_path / "targets.parquet"
    pd.DataFrame({"ZENSUS100m": ["c1", "c2"], "M_AGE_0_9_agg": [1.0, None]}).to_parquet(targets)
    limits.main([str(folder), "a", "a2", str(targets), str(targets)])

    def log(checksum=None):
        checksum = checksum or hashlib.sha256((folder / "limits.csv").read_bytes()).hexdigest()
        (tmp_path / "queue.log").write_text(f"01.01. 00:00:00 sha256 limits.csv {checksum}\n", encoding="utf-8")

    log()
    return judge, folder, log


def _limit(folder, measure):
    return pd.read_csv(folder / "limits.csv").set_index("measure").limit[measure]


def test_limits_follow_the_formula_of_each_rule(runs):
    _, folder, _ = runs
    # a = 0.2, a2 = 0.204: 60 areas differ by 0.4 of a reference of 100 each, so s = 0.4 * sqrt(60) / 6000.
    three_s = 3 * 0.4 * 60 ** 0.5 / 6000
    assert _limit(folder, "tenure") == pytest.approx(0.204)                      # the observed difference is the largest
    assert _limit(folder, "kreis_school_age") == pytest.approx(0.204)
    assert _limit(folder, "home_persons_private") == pytest.approx(0.2 - three_s)
    assert _limit(folder, "persons_65plus_by_county") == 400                     # half of 8 * 100


def _verdict(judge, folder, capsys):
    judge.main([str(folder), "a", "b"])
    return pd.read_csv(folder / "rules.csv"), capsys.readouterr().out.strip().splitlines()[-1]


def test_a_measure_exactly_on_its_limit_holds_and_all_rules_make_the_recommendation(runs, capsys):
    judge, folder, _ = runs
    _write_run(folder, "b", judge, older_difference=50, persons_in_homes=100,
               changes={"tenure": _limit(folder, "tenure"), "home_persons_private": 0.1})
    rules, verdict = _verdict(judge, folder, capsys)
    assert rules.holds.all() and sorted(rules.rule.unique()) == list(range(1, 17))
    assert "becomes the recommended default" in verdict


@pytest.mark.parametrize("rule, run", [
    (5, dict(persons_in_homes=101)), (11, dict(changes={"tenure": 0.2041, "home_persons_private": 0.1})),
    (15, dict(older_difference=-51)), (16, dict(changes={"home_persons_private": 0.199}))])  # better than run a (0.2), but by less than three spreads
def test_one_missed_rule_keeps_the_switch_off(runs, capsys, rule, run):
    judge, folder, _ = runs
    _write_run(folder, "b", judge, **{**dict(older_difference=50, persons_in_homes=0, changes={"home_persons_private": 0.1}), **run})
    rules, verdict = _verdict(judge, folder, capsys)
    assert rules[~rules.holds].rule.tolist() == [rule]
    assert f"rules missed: [{rule}]" in verdict and "recommended" not in verdict


def test_the_judge_reads_nothing_of_the_new_run_before_the_limits_are_fixed(runs):
    """No file of run b exists here: the refusal comes from the limits, not from a missing result."""
    judge, folder, log = runs
    log("0" * 64)
    with pytest.raises(SystemExit, match="checksum"):
        judge.main([str(folder), "a", "b"])
    (folder / "limits.csv").unlink()
    with pytest.raises(SystemExit, match="limits.csv is missing"):
        judge.main([str(folder), "a", "b"])


@pytest.mark.parametrize("damage", ["missing", "doubled", "empty"])
def test_a_damaged_result_of_the_new_run_stops_the_judge(runs, damage):
    judge, folder, _ = runs
    _write_run(folder, "b", judge)
    table = pd.read_csv(folder / "by_area_b.csv")
    if damage == "missing":
        table = table.iloc[1:]
    elif damage == "doubled":
        table = pd.concat([table, table.iloc[:1]])
    else:
        table.loc[0, "error"] = None
    table.to_csv(folder / "by_area_b.csv", index=False)
    with pytest.raises(SystemExit, match="judge: STOP"):
        judge.main([str(folder), "a", "b"])


def test_limits_are_refused_when_the_targets_differ_and_are_never_written_twice(runs, tmp_path, monkeypatch):
    _, folder, _ = runs
    limits = _load("limits", monkeypatch)
    other = tmp_path / "other.parquet"
    pd.DataFrame({"ZENSUS100m": ["c1", "c2"], "M_AGE_0_9_agg": [1.0, 0.0]}).to_parquet(other)
    arguments = [str(folder), "a", "a2", str(tmp_path / "targets.parquet")]
    with pytest.raises(SystemExit, match="written once"):
        limits.main([*arguments, str(tmp_path / "targets.parquet")])
    (folder / "limits.csv").unlink()
    with pytest.raises(SystemExit, match="M_AGE_0_9_agg"):
        limits.main([*arguments, str(other)])
    assert not (folder / "limits.csv").exists()
