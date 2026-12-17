"""Check the two trusted solve directories before comparing resident outcomes.

Run the school-age audit.py once per arm first, then pipe this file to python
from pair/on/eqasim-bs. No synthetic identifiers are written to the comparison.
"""
import json
from pathlib import Path

import pandas as pd
import yaml

from braunschweig.analysis.population_validation import control_acceptance as ca
from braunschweig.popsim.kreis_attribute_control import WORK_BY_EMPLOYMENT_MIN_AGE_YEARS
from scripts import evaluate_work_time_class_runs as ev

ROOT = Path("../..")
ARMS = ("off", "on")
CONTROL = "own_work_by_status"
FLAG = f"braunschweig.population.popsim.{CONTROL}_kreis_control"
DATA = Path("eqasim-data/data")
WORK = Path("eqasim-bs/eqasim-data/popsim_work_allfeat_opt")


def arm_settings(arm):
    root = ROOT / arm
    run = json.loads((root / "run.json").read_text())
    repos = run["setup"]["repositories"]
    overlay = yaml.safe_load((root / "run.yml").read_text())
    cfg = overlay["config"]
    base = yaml.safe_load((root / "eqasim-bs/configs/base_bs.yml").read_text())["config"]
    assert cfg.get("random_seed", base["random_seed"]) == 1234
    assert cfg.pop(FLAG) == arm and cfg["sampling_rate"] == 1
    cfg.pop("synpp_expected_stale_stages")
    # The reference also built the shared network. The treatment stopped
    # after initial diaries and home cells. Both solve the same population stages.
    targets = {"off": ["braunschweig.synthesis.portal_trips.trips_final"],
               "on": ["braunschweig.synthesis.locations.home_cell", "braunschweig.popsim.trips_stage"]}
    assert overlay.pop("run") == targets[arm]
    log = max((root / "logs").glob("run_*.log"))
    assert " exit=0 " in log.read_text(errors="replace").splitlines()[-1]
    return {name: entry["commit"] for name, entry in repos.items()}, overlay


def compare_inputs():
    assert arm_settings("off") == arm_settings("on")

    def read(name):
        return [pd.read_csv(ROOT / a / "quality" / name) for a in ARMS]

    old, new = read("inputs.csv")
    same = old.columns.difference(["data/seed_persons.csv", "configs/controls.csv"])
    pd.testing.assert_frame_equal(old[same], new[same])
    old, new = read("controls.csv")
    common = new.loc[~new.control_field.str.startswith(f"{CONTROL}_")].reset_index(drop=True)
    pd.testing.assert_frame_equal(old, common, check_exact=True)
    old, new = read("parts_targets.csv")
    pd.testing.assert_frame_equal(old, new[old.columns], check_exact=True)
    old, new = [pd.read_csv(ROOT / a / WORK / "batch_000/data/seed_persons.csv",
                            low_memory=False) for a in ARMS]
    pd.testing.assert_frame_equal(old, new.drop(columns=CONTROL), check_exact=True)


def fit(arm, entries, solve):
    root = ROOT / arm
    out = root / "quality"
    work = root / WORK
    stage, = (root / "cache").glob("braunschweig.popsim.stage__*.p")
    student, = (root / "cache").glob("braunschweig.popsim.stage__*.cache/student_kreis_targets.csv")
    households, people = ev.read_stage_population(stage)
    cross = ca.read_solve_crosswalk(work)
    # The school audit checks every seed file, so a single verified copy suffices.
    hashes = pd.read_csv(out / "inputs.csv")
    seeds = []
    for name in ("households", "persons"):
        key = f"data/seed_{name}.csv"
        source = work / "batch_000" / key
        assert hashes[key].nunique() == 1 and hashes[key].iloc[0] == ev.file_sha256(source)
        seeds.append(pd.read_csv(source, low_memory=False))
    sh, sp = seeds
    match = ca.stage_matches_work_dir(households, work, sh, sp)
    assert match and not match["problems"] and not match["signature_problem"], match
    assert not ca.member_roster_problems(people, sp)
    assert not ca.solve_district_problems(people, cross, solve.index)
    assert not ca.home_district_problems(people, solve.index)
    people = ca.attach_solve_district(people, cross)
    households = people.drop_duplicates(ca.PLACED_HOUSEHOLD_ID).reset_index(drop=True)
    households = ca.attach_seed_columns(households, sh, ["H_ID"], name="households")
    people = ca.attach_seed_columns(people, sp, ["H_ID", "P_ID"], name="persons")
    margins = ca.margins_for_entries(
        entries, DATA, kreis_table=ev.load_kreis_control_table(DATA / "braunschweig/popsim/kreis_controls"),
        student_targets=pd.read_csv(student, dtype={"ars5": str}))
    result = ca.control_fit(households, people, ca.apply_solve_targets(margins, solve),
                            solve_district_column=ca.SOLVE_DISTRICT_COLUMN)
    result.to_csv(out / "control_fit.csv", index=False)
    assert result.loc[result.active, "realised_share"].notna().all()
    diaries = ca.diaries_behind(people, "work_time_class", ca.DIARY_CLASSES,
                                min_age=WORK_BY_EMPLOYMENT_MIN_AGE_YEARS)
    diaries.to_csv(out / "diaries.csv", index=False)
    return result.loc[result.active].set_index(["ars5", "control", "category"])


def main():
    compare_inputs()
    controls, solves = {}, {}
    for arm in ARMS:
        config = ev._ConfigView(ev.read_popsim_config(ev.DEFAULT_CONFIG),
                                ev.read_popsim_config(ROOT / arm / "run.yml"))
        controls[arm] = ev.active_kreis_entries(config, "mid")
        solves[arm] = ca.read_solve_kreis_targets(ROOT / arm / WORK)
    pair = ca.check_run_pair(
        solves["off"], solves["on"], configured_off=[e.name for e in controls["off"]],
        configured_on=[e.name for e in controls["on"]], control=CONTROL)
    assert pair.passed.all(), pair.reason.tolist()
    print(pair.reason.tolist(), flush=True)
    old, new = [fit(a, controls[a], solves[a]) for a in ARMS]
    print("New cells", new.xs(CONTROL, level="control").meets_target.value_counts().to_dict())
    shared = new.drop(index=CONTROL, level="control")
    pd.testing.assert_index_equal(old.index.sort_values(), shared.index.sort_values())
    common = shared.loc[old.index]
    pd.testing.assert_series_equal(old.tier, common.tier)
    if old.meets_target.isna().any() or common.meets_target.isna().any():
        raise SystemExit("Missing judgement for a shared control")
    lost = old.meets_target & ~common.meets_target
    gained = ~old.meets_target & common.meets_target
    print("Shared cells", len(old), "lost", int(lost.sum()), "gained", int(gained.sum()))
    failed = common.index[lost & old.tier.eq("hard")].tolist()
    if failed:
        raise SystemExit(f"New hard misses: {failed}")
    print("No new hard misses")


if __name__ == "__main__":
    main()
