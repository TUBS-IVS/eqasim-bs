"""Reproduce the #419 resident comparisons on the trusted archive host, one arm per process.

Run from the audit checkout with python -B - RUN_ROOT SRV_JSON < compare.py.
Only release counts with sufficient resident and source household support.
"""
import json
import sys
from pathlib import Path

import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis.home_office_audit import classify_days, resolve_sources
from braunschweig.analysis.synthesis.home_office_report import _counts, _day_items


def read_habits(path):
    raw = archive._read_mid(path, archive.KEY + ["M_HOFF", "hoff1_diff"])
    answers = raw.set_index(archive.KEY, verify_integrity=True)
    return pd.to_numeric(answers.hoff1_diff, errors="coerce").where(answers.M_HOFF.eq(1))


def compare(run, regional):
    data = archive.read_archive(run, resident_stages=True)
    evidence = data.pop("provenance")
    visits = data.pop("visits")
    final = data.pop("final_visits")
    days = classify_days(resolve_sources(**data), visits)
    cache = run / "cache"
    metadata = json.loads((cache / "pipeline.json").read_text())

    def stage(name):
        return archive.resolve_stage_hash(metadata, name, None)

    persons = archive._load_stage(cache, stage("braunschweig.popsim.enriched_adapter"), metadata)
    recipients = persons.set_index("person_id", verify_integrity=True).loc[days.person_id]
    recipients.index = days.index
    assert recipients.employed.all() and recipients.hts_id.equals(days.hts_id)
    state = metadata[stage(archive.COMMUTE + "state_stage")]
    path = run / "eqasim-bs" / state["config"][archive.POPSIM + "mid_dir"] / "MiD2023_Personen.csv"
    codes = read_habits(path)
    sources = data["original"].set_index("source_person_id", verify_integrity=True)
    habit = codes.reindex(pd.MultiIndex.from_frame(sources[archive.KEY]))
    habit.index = sources.index
    initial = days.hts_id.map(habit)
    chain = days.chain_source_id.map(habit)
    keys = pd.MultiIndex.from_frame(recipients[["attribute_source_H_ID", "attribute_source_P_ID"]])
    attribute = codes.reindex(keys).set_axis(days.index)
    no = initial.eq(5) & attribute.eq(5) & chain.eq(5)
    whole = initial.isin([1, 3]) & attribute.isin([1, 3]) & chain.isin([1, 3])
    swapped = days.origin.eq("replacement")
    own = days.own_arrival
    full = days.srv_class.eq("full_home")
    travel = days.person_id.map(visits.set_index("person_id").any_travel)
    local = days.person_id.map(final.set_index("person_id").own_arrival)
    footprint = set(regional["municipalities"])
    assert len(footprint) == len(footprint.intersection(days.home_ags)) == 44
    core = days.srv_in_scope & days.home_ags.isin(footprint)
    work = recipients.employment_status
    supports = [days.original_H_ID, days.effective_H_ID.fillna(days.original_H_ID),
                recipients.attribute_source_H_ID, days.chain_source_id.map(sources.H_ID)]

    def emit(label, selected, **fields):
        cells = {"n": selected, **{k: selected & v.fillna(False) for k, v in fields.items()}}
        for households in supports:
            public = _counts(selected, cells, households)
            if public["n"] is None:
                print(label, "withheld")
                return
        print(label, json.dumps(public))

    all_days = days.person_id.notna()
    for label, scope in [("region", all_days), ("seven", days.srv_in_scope), ("municipal", core)]:
        emit(label, scope, own=own, full=full, possible=days.full_home_possible,
             unknown=days.srv_class.eq("unknown"), neither=days.srv_class.eq("neither"),
             mixed=days.mid_mixed, conflict=days.conflict, area_arrival=local)
        emit(label + "_home", scope & full, travelled=travel)
        emit(label + "_allocation", scope & swapped, no=no, whole=whole, own=own,
             comparable=days.mechanism_eligible, outside=~days.mechanism_eligible)
    for label, group in [
        ("part", work.eq("teilzeit")), ("full", work.eq("vollzeit")),
        ("marginal", work.eq("geringfuegig")),
        ("matched", work.isin(["vollzeit", "teilzeit", "geringfuegig"])),
        ("degree", days.school_class.eq("with")), ("other_degree", days.school_class.eq("without")),
    ]:
        emit(label, core & group, own=own, full=full, possible=days.full_home_possible,
             absent=days.origin.eq("general_absence"), replaced=swapped)
        if label in ("part", "full"):
            for sex in ("male", "female"):
                emit(label + "_" + sex, core & group & recipients.sex.eq(sex), own=own, replaced=swapped)
            for day in (2, 3, 4):
                emit(label + "_" + str(day), core & group & days.original_ST_WOTAG.eq(day), own=own)
    for age in ("20_29", "30_39", "40_49", "50_59", "60_69"):
        emit(age, core & days.age_band.eq(age), own=own, full=full, possible=days.full_home_possible)
    original, effective = (_day_items(days, k) for k in ("original", "effective"))
    for label, codes in [("tue_thu", [2]), ("mon_fri", [1, 2, 3])]:
        both = days.original_kernwo.isin(codes) & days.effective_kernwo.isin(codes)
        emit(label, both & original["valid_location"] & effective["valid_location"],
             any_home=effective["any_home"], mixed=effective["mixed"])
    print("checks", json.dumps(evidence["checks"]))
    info = metadata[stage(archive.COMMUTE + "trips_day_stage")]["info"]["commute_day_trips_diagnostics"]
    print("morning", json.dumps(info["morning_return"]))
    print("trips", info["n_trips_reporting_day"], "unmatched", info["diagnostics"]["n_home_unmatched"])
    assert evidence["seed"] == 1234 and evidence["school_age_control"] and evidence["shift_home_targets"]
    assert len(days) == 528659 and core.sum() == 225961
    assert evidence["checks"]["protected_own_arrival"] == evidence["checks"]["protected_present_reassigned"] == 538
    assert not info["diagnostics"]["n_home_unmatched"]


if __name__ == "__main__":
    compare(Path(sys.argv[1]).resolve(), json.loads(Path(sys.argv[2]).read_text()))
