"""Private paired check for #419. Run on the trusted server after compare_controls.py.

Keep the primary pre-day comparison internal. Overlapping published cohorts can
otherwise expose a small remainder. Only the two pre-specified decisions leave
this process, even for regional groups with adequate household support.
"""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis import home_office_own_work as work
from scripts.audit_home_office import FACTORS, checked_own_work_reference, checked_reference

GROUPS = ["full_time", "part_time"]


def pre_verdict(off, on, ref):
    gaps = pd.concat([off, on], axis=1).sub(ref, axis=0).abs()
    if set(gaps.index) != set(GROUPS) or not np.isfinite(gaps.to_numpy()).all():
        raise ValueError("Incomplete pre-day comparison")
    return (gaps.loc["part_time", 1] < gaps.loc["part_time", 0],
            gaps[1].mean() < gaps[0].mean())


def pre_rates(own_work, municipalities):
    people = own_work["people"].set_index("person_id", verify_integrity=True)
    before = own_work["before"].set_index("person_id", verify_integrity=True)
    core = (people.home_ags.isin(municipalities) & people.original_kernwo.eq(2)
            & people.age.ge(work.participation.MIN_AGE_WORK))
    rates = {}
    for status in GROUPS:
        group = people.loc[core & people.employment_status.map(work.STATUSES).eq(status)]
        own = before.loc[group.index, "own_arrival"]
        supports = [group[column] for column in work.SUPPORTS]
        if (group.empty or own.isna().any() or not work._published(
                pd.Series(True, index=group.index), {"own": own}, supports)):
            raise ValueError("Insufficient regional support for the private pre-day check")
        rates[status] = own.mean()
    return pd.Series(rates)


def diagnostics(root, result):
    cache = root / "cache"
    meta = json.loads((cache / "pipeline.json").read_text())

    def stage(name):
        return archive._load_stage(cache, result["provenance"]["stages"][name]["key"], meta)

    state = stage(archive.COMMUTE + "state_stage")
    diag = state["diagnostics"]
    targets = [row for row in diag["home_office_by_distance"] if row["cohort"] == "mid_comparable"]
    checks = result["provenance"]["checks"]
    assert {row["distance_class"] for row in targets} == {"lt10", "10_25", "25_50", "50_100", "100_200"}
    assert len(targets) == 5 and all(row["target"] == row["final_home"] for row in targets)
    assert diag["n_home_not_replaceable"] == diag["matching"]["n_not_replaceable"] == 0
    assert checks["protected_present_reassigned"] is not None
    assert checks["protected_present_reassigned"] == checks["protected_own_arrival"]
    print(root.name, "Home targets", [row["target"] for row in targets],
          "Protected arrivals", checks["protected_own_arrival"], "No unmatched replacements")

    # Only regional diagnostics. Distance is assigned home-to-work straight line.
    attrs = stage("braunschweig.popsim.enriched_adapter")
    trips = stage(archive.COMMUTE + "trips_day_stage")
    observed = ~trips.is_synthetic_closure
    if "portal_leg" in trips:
        observed &= ~trips.portal_leg
    mode = trips.loc[observed, "mode"]
    assert mode.notna().all() and trips.loc[observed, "person_id"].isin(attrs.person_id).all()
    print("Residents", len(attrs), "Trips", len(mode), "Mobile", trips.loc[observed, "person_id"].nunique())
    source = result["own_work"]["people"].set_index("person_id").effective_household
    households = trips.loc[observed, "person_id"].map(source)
    parts = archive._breakdown(pd.Series(True, index=mode.index), mode, households)
    print("Mode shares", "withheld" if parts is None else {k: round(v / len(mode), 6) for k, v in parts.items()})
    print("Mean assigned km", state["states"].distance_km.mean(),
          "Unique replacement diaries", result["states"].donor_id.nunique())
    for name in ["sex", "bildung1"]:
        parts = attrs[name].astype("string").fillna("unknown")
        freq = archive._breakdown(pd.Series(True, index=attrs.index), parts, attrs.attribute_source_H_ID)
        print(name, "withheld" if freq is None else {k: round(v / len(parts), 6) for k, v in freq.items()})


def main(pair, reference):
    package = json.loads(reference.read_text())
    checked_reference(package, FACTORS)
    survey = checked_own_work_reference(package, require_available=True)
    rates = {}
    for arm in ("off", "on"):
        root = pair / arm
        assert archive.archived_own_work_control(root) == arm
        data = archive.read_archive(root, resident_stages=True, own_work_by_status=True)
        assert data["provenance"]["seed"] == 1234
        rates[arm] = pre_rates(data["own_work"], package["municipalities"])
        diagnostics(root, data)
        del data
    for weight in work.WEIGHTS:
        row = survey.loc[(survey.population == work.STATUS_14PLUS) & (survey.weight_variant == weight)]
        ref = row.set_index("status").loc[GROUPS, "own_share"]
        pt, mean = pre_verdict(rates["off"], rates["on"], ref)
        print(weight, "Smaller part-time gap", pt, "Smaller mean absolute gap", mean)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
