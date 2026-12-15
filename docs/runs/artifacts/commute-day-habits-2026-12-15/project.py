"""Select only the four executed stage variants for the #419 treatment archive.

Run on the trusted server with BASELINE TREATMENT EMPTY_PARENT. The projected
directory contains symlinks to restricted inputs and must stay on the server.
"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as arc


def project(before, after, parent):
    old = json.loads((before / "cache/pipeline.json").read_text())
    meta = json.loads((after / "cache/pipeline.json").read_text())
    log, = (after / "logs").glob("run_*.log")
    executed = re.findall(r"Executing stage ([\w.]+) \.\.\.", log.read_text())
    state = arc.COMMUTE + "state_stage"
    days = arc.COMMUTE + "trips_day_stage"
    portal = "braunschweig.synthesis.portal_trips."
    active = {key.split("__")[0]: key for key in executed}
    assert len(executed) == 4 and set(active) == {state, days, portal + "stage", portal + "trips_final"}
    keep = {k: v for k, v in meta.items() if active.get(k.split("__")[0], k) == k}
    for name, key in active.items():
        assert arc.resolve_stage_hash(keep, name, None) == key
        for dep in keep[key]["dependencies"]:
            if dep in active.values():
                continue
            assert keep[dep]["output_hash"] == old[dep]["output_hash"], dep
    a = arc.resolve_stage_hash(old, state, None)
    b = active[state]
    assert keep[b]["config"]["commute_day_home_habits_enabled"] is True
    assert set(old[a]["dependencies"]) == set(keep[b]["dependencies"])
    assert b in keep[active[days]]["dependencies"]
    pop = arc.resolve_stage_hash(old, "braunschweig.popsim.stage", None)
    assert old[pop]["output_hash"] == keep[pop]["output_hash"]
    path = Path("eqasim-bs") / old[pop]["config"][arc.POPSIM + "work_dir"] / "pseudonym_map.csv"
    assert arc.sha256(before / path) == arc.sha256(after / path)
    for name in ("MiD2023_Personen.csv", "MiD2023_Wege.csv"):
        key = arc.POPSIM + "mid_dir"
        x = before / "eqasim-bs" / old[a]["config"][key] / name
        y = after / "eqasim-bs" / keep[b]["config"][key] / name
        assert x.samefile(y) or arc.sha256(x) == arc.sha256(y)
    x = arc._load_stage(before / "cache", a, old)["states"]
    y = arc._load_stage(after / "cache", b, keep)["states"]
    fixed = ["person_id", "distance_km", "assigned_distance_class", "donor_distance_class",
             "p_keep", "redraw_eligible"]
    pd.testing.assert_frame_equal(x[fixed], y[fixed], check_exact=True)
    assert x.person_id.is_unique and x.commute_day_state.eq("absent").equals(y.commute_day_state.eq("absent"))
    assert x.reason.eq("onsite_shift").equals(y.reason.eq("onsite_shift"))

    def read(root, key):
        return pd.read_csv(root / "cache" / (key + ".cache") / "home_office_by_distance.csv")

    prior, updated = read(before, a), read(after, b)
    fixed = ["cohort", "distance_class", "persons", "eligible_workers", "inherited_home", "baseline_home"]
    pd.testing.assert_frame_equal(prior[fixed], updated[fixed], check_exact=True)
    assert updated.uncapped_target.equals(prior.target)
    measured = updated.cohort.eq("mid_comparable")
    assert measured.sum() == 5 and (~measured).sum() == 6
    assert updated.final_home.equals(updated.target)
    assert updated.target[measured].equals(prior.target[measured])
    assert updated.target[~measured].equals(updated.loc[~measured, ["baseline_home", "uncapped_target"]].min(axis=1))
    assert updated.matched_home.equals(updated.selected)
    print("Paired state, dependencies, shifts and distance targets verified", len(y))
    print("Replacements", prior.selected.sum(), updated.selected.sum())
    print("Caps, binding zeroes and last-priority selections",
          updated.cap_binding.sum(), updated.zero_cap_binding.sum(), updated.selected_no.sum())

    def checkable(root, key):
        outcomes = pd.read_csv(root / "cache" / (key + ".cache") / "night_day_outcomes.csv",
                               dtype={"person_id": str}).set_index("person_id", verify_integrity=True).outcome
        return outcomes[outcomes.isin(["moved", "without_place", "no_departure_fits"])]

    first = checkable(before, arc.resolve_stage_hash(old, days, None))
    second = checkable(after, active[days])
    common = first.index.intersection(second.index)
    assert first.loc[common].eq("without_place").equals(second.loc[common].eq("without_place"))
    print("Identical workplace availability for common morning checks", len(common))

    view = parent / after.name
    cache = view / "cache"
    cache.mkdir(parents=True)
    for name in ("run.json", "eqasim-bs"):
        (view / name).symlink_to(after / name)
    for key in keep:
        path = after / "cache" / (key + ".p")
        if path.is_file():
            (cache / path.name).symlink_to(path)
    (cache / "pipeline.json").write_text(json.dumps(keep))


if __name__ == "__main__":
    project(*(Path(p).resolve() for p in sys.argv[1:]))
