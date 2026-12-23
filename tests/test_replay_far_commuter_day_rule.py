"""End-to-end test of scripts/replay_far_commuter_day_rule.py on a small synthetic cache (issue #357)."""
import json
import pickle

import pandas as pd
import pytest

from braunschweig.synthesis.commute_day import state, state_stage
from braunschweig.synthesis.day_absence import absence_stage
from scripts import replay_far_commuter_day_rule as R
from tests.test_commute_day_stages import DATA_PATH, FAR_IDS, _far_world


@pytest.fixture()
def cache(tmp_path):
    """The archived run: the three stages with the rule off, stored like synpp stores them."""
    mid = tmp_path / "mid"
    mid.mkdir()
    world = _far_world(mid)
    stages = {name: world.get(name) for name in R.INPUT_MODULES}
    config = {"random_seed": 1234, "data_path": DATA_PATH, state_stage.MID_DIR: str(mid),
              "commute_day_state_enabled": True, "commute_day_shift_home_targets_enabled": True,
              "day_absence_joint_far_enabled": True, absence_stage.KEY_STUDENT_CELLS: False,
              "commute_day_far_threshold_km": 200.0, "commute_day_absent_share_far": 1.0,
              "commute_day_max_not_replaceable_share": 0.5, "cds_detour_factor": 1.3}
    work = stages["synthesis.population.spatial.primary.locations"][0]
    results, _ = R.run_arm(stages, work, config, {state.KEY_FAR_NO_TRAVEL: False}, tmp_path / "archived_run")
    results[absence_stage.INITIAL_PRIMARY]["locations"] = (work, None)

    folder = tmp_path / "cache"
    folder.mkdir()
    inputs = {name: f"{module}__0" for name, module in R.INPUT_MODULES.items()}
    outputs = {name: f"{name}__0" for name in R.REPLAYED}
    for key, content in [*((inputs[n], stages[n]) for n in inputs), *((outputs[n], results[n]) for n in outputs)]:
        (folder / f"{key}.p").write_bytes(pickle.dumps(content))
    dependencies = {key: 0 for key in [*inputs.values(), *outputs.values()]}
    (folder / "pipeline.json").write_text(json.dumps(
        {key: {"config": config, "dependencies": dependencies} for key in dependencies}), encoding="utf-8")
    return folder


def _arguments(cache, *extra):
    root = cache.parent
    return ["--cache", str(cache), "--data-path", DATA_PATH, "--mid-dir", str(root / "mid"), "--out-dir",
            str(root / "out"), "--work-dir", str(root / "work"), *extra]


def test_replay_reproduces_the_run_and_shows_the_rule(cache):
    R.main(_arguments(cache, "--set", f"{state.KEY_FAR_NO_TRAVEL_ABSENT_SHARE}=0.5"))
    out = cache.parent / "out"
    arms = json.loads((out / "summary.json").read_text(encoding="utf-8"))["arms"]
    assert set(arms) == {"archived", "rule_off", "rule_on"}
    assert arms["archived"] == arms["rule_off"]                 # the share is unused with the rule off
    assert arms["archived"]["far"]["travel"] > 50 and arms["archived"]["share_of_travellers_from_km"]["200"] > 0.2
    far = arms["rule_on"]["far"]
    assert far["travel"] == 0 and far["home"] + far["absent"] == far["persons"] == len(FAR_IDS)
    assert far["absent_for_distance_share"] == pytest.approx(0.5, abs=0.1)
    assert arms["rule_on"]["share_of_travellers_from_km"]["100"] == 0
    table = pd.read_csv(out / "day_by_distance.csv").set_index(["arm", "assigned_distance_class"])
    assert table.loc[("rule_on", "gt200"), ["at_workplace", "persons"]].tolist() == [0, len(FAR_IDS)]
    cells = pd.read_csv(out / "absence_by_cell.csv")
    assert cells.groupby("arm").absent_far.sum()["rule_on"] > 0
    assert pd.read_csv(out / "donors_without_work_leg.csv").donors.sum() == 4


def test_replay_stops_when_it_does_not_reproduce_the_run(cache):
    path = cache / f"{R.STATE_MODULE}__0.p"
    archived = pickle.loads(path.read_bytes())
    archived["states"].loc[0, "commute_day_state"] = "changed"
    path.write_bytes(pickle.dumps(archived))
    with pytest.raises(RuntimeError, match=r"states: .*'commute_day_state': 1"):
        R.main(_arguments(cache))
    assert not (cache.parent / "out").exists()


def test_replay_never_writes_into_the_cache(cache):
    arguments = _arguments(cache)
    arguments[arguments.index("--work-dir") + 1] = str(cache / "work")
    with pytest.raises(ValueError, match="outside the archived cache"):
        R.main(arguments)
