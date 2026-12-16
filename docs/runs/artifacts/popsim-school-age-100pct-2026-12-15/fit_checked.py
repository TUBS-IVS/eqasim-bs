"""Evaluate the shared controls of one run, using ADR-0219 definitions.

Invoke from the school-control checkout with a trusted run tree in ../..
and one positional argument, off or on. Both have work_time_class active.
"""

from pathlib import Path
import sys
import pandas as pd
from scripts import evaluate_work_time_class_runs as ev
from braunschweig.analysis.population_validation import control_acceptance as ca
from braunschweig.popsim import kreis_attribute_control as kac

arm = sys.argv[1]
assert arm in ("off", "on")
root = Path("../..") / arm
work = root / "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
data = Path("eqasim-data/data")
out = root / "quality"
out.mkdir(exist_ok=True)
(stage,) = (root / "cache").glob("braunschweig.popsim.stage__*.p")
(student_path,) = (root / "cache").glob("braunschweig.popsim.stage__*.cache/student_kreis_targets.csv")
config = ev._ConfigView(ev.read_popsim_config(Path("configs/base_bs.yml")), {})
entries = ev.active_kreis_entries(config, "mid")
solve = ca.read_solve_kreis_targets(work)
cross = ca.read_solve_crosswalk(work)
hh, people = ev.read_stage_population(stage)
# audit.py verifies the content digests for every seed in all 60 batches first.
hashes = pd.read_csv(out / "inputs.csv")
assert len(hashes) == 60
seed = work / "batch_000/data"
for key in ("data/seed_households.csv", "data/seed_persons.csv"):
    assert hashes[key].nunique() == 1 and hashes[key].iloc[0] == ev.file_sha256(work / "batch_000" / key)
sh = pd.read_csv(seed / "seed_households.csv", low_memory=False)
sp = pd.read_csv(seed / "seed_persons.csv", low_memory=False)
assert not sh.duplicated(["H_ID"]).any() and not sp.duplicated(["H_ID", "P_ID"]).any()
identity = ca.stage_matches_work_dir(hh, work, sh, sp)
print("Household match", identity, flush=True)
assert identity and not identity["problems"] and not identity["signature_problem"]
assert not ca.member_roster_problems(people, sp)
assert not ca.solve_district_problems(people, cross, solve.index)
assert not ca.home_district_problems(people, solve.index)
people = ca.attach_solve_district(people, cross)
hh = people.drop_duplicates(ca.PLACED_HOUSEHOLD_ID).reset_index(drop=True)
hh = ca.attach_seed_columns(hh, sh, ["H_ID"], name="households")
people = ca.attach_seed_columns(people, sp, ["H_ID", "P_ID"], name="persons")
districts = ev.load_kreis_control_table(data / "braunschweig/popsim/kreis_controls")
student = pd.read_csv(student_path, dtype={"ars5": str})
margins = ca.margins_for_entries(entries, data, kreis_table=districts, student_targets=student)
margins = ca.apply_solve_targets(margins, solve)
fit = ca.control_fit(hh, people, margins, solve_district_column=ca.SOLVE_DISTRICT_COLUMN)
fit.to_csv(out / "control_fit.csv", index=False)
print("Met", fit.meets_target.sum(), "/", len(fit), "NA", fit.realised_share.isna().sum())
print(fit.loc[~fit.meets_target.fillna(False), ["control", "category", "reason"]].head(6))
diaries = ca.diaries_behind(
    people, "work_time_class", ca.DIARY_CLASSES, min_age=kac.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS
)
diaries.to_csv(out / "diaries.csv", index=False)
print(diaries.head(3))
