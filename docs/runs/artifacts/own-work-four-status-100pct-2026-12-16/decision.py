"""Private adjudication on the trusted server, after the three-arm archive checks.

Run from the analysis checkout with OLD_ROOT NEW_RUN REFERENCE and stdin.
Do not export unpublished counts, shares or gaps for overlapping populations.
"""
import json
from pathlib import Path
import runpy
import sys

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis import home_office_own_work as work
from scripts.audit_home_office import FACTORS, checked_own_work_reference, checked_reference

GROUPS = ["employed", "full_time", "part_time", "marginal", "apprentice"]


def judge(gaps):
    """Compare absolute gaps at full precision. Missing evidence cannot pass."""
    if set(gaps.index) != set(GROUPS) or set(gaps.columns) != set("ABC"):
        raise ValueError("Incomplete status comparison")
    if not np.isfinite(gaps.to_numpy()).all() or (gaps < 0).any().any():
        raise ValueError("Expected finite absolute gaps")
    ok = gaps.C <= gaps.A
    ok["part_time"] = gaps.C.part_time < gaps.A.part_time and gaps.C.part_time <= gaps.B.part_time
    for name in ["marginal", "apprentice"]:
        ok[name] &= gaps.C[name] < gaps.B[name]
    return ok


def verify_resident_changes(result, root):
    """Use all executed substitutions. The legacy states table covers employed residents only."""
    data = result["own_work"]
    cache = root / "cache"
    meta = json.loads((cache / "pipeline.json").read_text())
    keys = result["provenance"]["stages"]
    state = archive._load_stage(cache, keys[archive.COMMUTE + "state_stage"]["key"], meta)
    trips = meta[keys[archive.COMMUTE + "trips_day_stage"]["key"]]
    stats = trips["info"]["commute_day_trips_diagnostics"]["diagnostics"]
    states = archive.executed_states(data["people"], state["states"], stats)
    if stats["n_home_unmatched"]:
        raise ValueError("Unmatched home-office replacements")
    people = data["people"].set_index("person_id", verify_integrity=True)
    absent = people.day_absence_state.ne("present") | people.commute_day_state.eq("absent").fillna(False)
    replaced = people.index.isin(states.loc[states.donor_id.notna(), "person_id"])
    if (replaced & absent).any():
        raise ValueError("An absent resident received a replacement diary")
    fields = ["own_arrival", "business_trip"]
    before, day = (data[key].set_index("person_id", verify_integrity=True).loc[people.index, fields]
                   for key in ("before", "day"))
    if day.loc[absent].any().any() or (before.ne(day).any(axis=1) & ~absent & ~replaced).any():
        raise ValueError("Physical work participation changed outside absence or diary substitution")


def rates(data, municipalities):
    people = data["people"].set_index("person_id", verify_integrity=True)
    core = (people.home_ags.isin(municipalities) & people.original_kernwo.eq(2)
            & people.age.ge(work.participation.MIN_AGE_WORK) & people.employment_status.isin(work.STATUSES))
    cohort = people.loc[core]
    by_status = cohort.employment_status.map(work.STATUSES)
    flags = work._stages(people, data["before"], data["day"], data["final"])
    result = {}
    for status in GROUPS:
        group = cohort if status == "employed" else cohort.loc[by_status.eq(status)]
        selected = {name: stage["own"].loc[group.index] for name, stage in flags.items()}
        supports = [group[field] for field in work.SUPPORTS]
        if group.empty or not work._published(pd.Series(True, index=group.index), selected, supports):
            raise ValueError("Insufficient independent source household support")
        result[status] = {name: mask.mean() for name, mask in selected.items()}
    return pd.DataFrame(result)


def main(old, new, reference):
    package = json.loads(reference.read_text())
    checked_reference(package, FACTORS)
    survey = checked_own_work_reference(package, require_available=True)
    roots = {"A": old / "combined/off", "B": old / "combined/on", "C": new}
    study = runpy.run_path("docs/runs/artifacts/own-work-by-status-100pct-2026-12-15/check_outcomes.py")
    models = {}
    for arm, root in roots.items():
        data = archive.read_archive(root, resident_stages=True, own_work_by_status=True)
        verify_resident_changes(data, root)
        models[arm] = rates(data["own_work"], package["municipalities"])
        print(arm, "matched group support checked")
        study["diagnostics"](root, data)
        del data
    final = pd.DataFrame({arm: frame.loc[work.DAY] for arm, frame in models.items()})
    for variant in work.WEIGHTS:
        ref = survey.loc[(survey.population == work.STATUS_14PLUS_DAY)
                         & (survey.weight_variant == variant)].set_index("status").loc[GROUPS, "own_share"]
        gaps = final.sub(ref, axis="index").abs()
        print(variant, "passes status criteria", judge(gaps).to_dict())
        for baseline in "AB":
            print(variant, "strictly closer than", baseline, (gaps.C < gaps[baseline]).to_dict())
    for baseline in "AB":
        change = models["C"] - models[baseline]
        for stage in change.index:
            print("Higher than", baseline, stage, (change.loc[stage] > 0).to_dict())


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
