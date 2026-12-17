"""Private paired check for #419. Run on the trusted server after compare_controls.py.

Keep the primary pre-day comparison internal. Overlapping published cohorts can
otherwise expose a small remainder. Use only directional checks for the
pre-day gates, spillovers into smaller groups and within-cohort changes.
"""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import yaml

from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis import home_office_own_work as work
from scripts.audit_home_office import FACTORS, checked_own_work_reference, checked_reference

GROUPS = ["full_time", "part_time"]
SMALLER = ["marginal", "apprentice"]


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
    for status in GROUPS + SMALLER:
        group = people.loc[core & people.employment_status.map(work.STATUSES).eq(status)]
        own = before.loc[group.index, "own_arrival"]
        supports = [group[column] for column in work.SUPPORTS]
        if (group.empty or own.isna().any() or not work._published(
                pd.Series(True, index=group.index), {"own": own}, supports)):
            raise ValueError("Insufficient regional support for the private pre-day check")
        rates[status] = own.mean()
    return pd.Series(rates)


def legacy_contrasts(own_work, municipalities):
    """Keep #809 membership fixed. Compare effects across stages without releasing cells."""
    people = own_work["people"].set_index("person_id", verify_integrity=True)
    eligible = (people.home_ags.isin(municipalities) & people.original_kernwo.eq(2)
                & people.employed & people.kreis.isin(set(work.ZGB_KREISE) - {work.WOLFSBURG_KREIS}))
    flags = work._stages(people, own_work["before"], own_work["day"], own_work["final"])
    rates = {}
    for status in GROUPS:
        group = people.loc[eligible & people.employment_status.map(work.STATUSES).eq(status)]
        supports = [group[column] for column in work.SUPPORTS]
        cells = {key: flags[key]["own"].loc[group.index]
                 for key in (work.PRE, "after_long_distance_absence", work.DAY)}
        if group.empty or not work._published(pd.Series(True, index=group.index), cells, supports):
            raise ValueError("Insufficient support in the fixed comparison cohort")
        rates[status] = {key: values.mean() for key, values in cells.items()}
    return pd.DataFrame(rates)


def verify_diary_changes(result):
    """Compare the same employed residents before and after executed replacements."""
    raw, states = result["own_work"], result["states"]
    people = raw["people"].set_index("person_id", verify_integrity=True)
    people = people.loc[people.employed]
    absent = people.day_absence_state.ne("present") | people.commute_day_state.eq("absent").fillna(False)
    replaced = people.index.isin(states.loc[states.donor_id.notna(), "person_id"])
    if (replaced & absent).any():
        raise ValueError("An absent resident received a replacement diary")
    flags = ["own_arrival", "business_trip"]
    before, day = [raw[key].set_index("person_id", verify_integrity=True).loc[people.index, flags]
                   for key in ("before", "day")]
    if day.loc[absent].any().any() or before.loc[~absent & ~replaced].ne(day.loc[~absent & ~replaced]).any().any():
        raise ValueError("Physical work arrivals changed outside absence or diary substitution")


def diagnostics(root, result):
    verify_diary_changes(result)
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


def checked_day_run(root):
    """Tie both daily replays to the verified initial draws and shared supply."""
    arm = root.name
    solve = root.parents[1] / "pair" / arm
    log, = (root / "logs").glob("run_*.log")
    assert " exit=0 " in log.read_text(errors="replace").splitlines()[-1]
    repos = json.loads((root / "run.json").read_text())["setup"]["repositories"]
    overlay = yaml.safe_load((root / "run.yml").read_text())
    assert overlay["run"] == ["braunschweig.synthesis.portal_trips.trips_final"]
    cfg = overlay["config"]
    cfg.pop("synpp_expected_stale_stages")
    assert cfg["sampling_rate"] == 1 and cfg[archive.OWN_WORK_CONTROL] == arm
    old = yaml.safe_load((solve / "run.yml").read_text())["config"]
    old.pop("synpp_expected_stale_stages")
    assert cfg == old
    cfg.pop(archive.OWN_WORK_CONTROL)
    key = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt/pseudonym_map.csv"
    assert archive.sha256(root / key) == archive.sha256(solve / key)
    original, replay = [json.loads((folder / "cache/pipeline.json").read_text()) for folder in (solve, root)]
    for name in (archive.POPSIM_STAGE, "braunschweig.popsim.trips_stage",
                 "braunschweig.synthesis.locations.home_cell"):
        stage = archive.resolve_stage_hash(original, name, None)
        assert replay[stage]["output_hash"] == original[stage]["output_hash"]
    network = archive.resolve_stage_hash(replay, "matsim.scenario.supply.processed", None)
    return {name: v["commit"] for name, v in repos.items()}, overlay, replay[network]["output_hash"]


def main(pair, reference):
    assert checked_day_run(pair / 'off') == checked_day_run(pair / 'on')
    package = json.loads(reference.read_text())
    checked_reference(package, FACTORS)
    survey = checked_own_work_reference(package, require_available=True)
    rates, legacy = {}, {}
    for arm in ("off", "on"):
        root = pair / arm
        assert archive.archived_own_work_control(root) == arm
        data = archive.read_archive(root, resident_stages=True, own_work_by_status=True)
        assert data["provenance"]["seed"] == 1234
        rates[arm] = pre_rates(data["own_work"], package["municipalities"])
        legacy[arm] = legacy_contrasts(data["own_work"], package["municipalities"])
        diagnostics(root, data)
        del data
    for weight in work.WEIGHTS:
        row = survey.loc[(survey.population == work.STATUS_14PLUS) & (survey.weight_variant == weight)]
        ref = row.set_index("status").loc[GROUPS, "own_share"]
        pt, mean = pre_verdict(rates["off"][GROUPS], rates["on"][GROUPS], ref)
        print(weight, "Smaller part-time gap", pt, "Smaller mean absolute gap", mean)
        small = row.set_index("status").loc[SMALLER, "own_share"]
        if not np.isfinite(small).all():
            raise ValueError("No reference for the smaller groups")
        gaps = {arm: (values[SMALLER] - small).abs() for arm, values in rates.items()}
        print(weight, "Larger pre-day gaps", (gaps["on"] > gaps["off"]).to_dict())
    lift = legacy["on"] - legacy["off"]
    after = lift.loc["after_long_distance_absence"]
    print("Positive lift at each stage", lift.gt(0).all().to_dict())
    print("Lift reduced by absence", (after < lift.loc[work.PRE]).to_dict())
    print("Lift reduced by replacements", (lift.loc[work.DAY] < after).to_dict())


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
