"""The work-time class as a district control (issue #709, shift days, Task 5).

Covers the seed column ``work_time_class`` (mid.participation.derive_work_time_class_seed), its
toggle, and the own-workplace marker ``to_own_workplace`` of the trip table from the trip build
through the donor pool and the reporting-day splice to the classifier.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import work_time_classes as wtc


# --------------------------------------------------------------------------- seed fixture

def _persons_wege():
    """Five persons.

    1/1 works a late duty (arrives 14:00, leaves 22:00). 1/2 is a completed member whose plan
    source is 1/1. 2/1's only purpose-1 leg is an rbW summary leg with early-duty times: it is in
    the plan only while the trip build keeps rbW legs. 3/1 makes a business trip (purpose 2)
    with early-duty times and never goes to the own workplace. 4/1 has no Wege rows.
    """
    persons = pd.DataFrame({
        "H_ID": [1, 1, 2, 3, 4], "P_ID": [1, 2, 1, 1, 1],
        "HP_ALTER": [40, 38, 50, 30, 70],
        "employment_status": ["vollzeit", "vollzeit", "vollzeit", "vollzeit", "nicht_erwerbstaetig"],
        "member_imputed": [False, True, False, False, False],
        "source_H_ID": [1, 1, 2, 3, 4], "source_P_ID": [1, 1, 1, 1, 1]})
    wege = pd.DataFrame({
        "H_ID": [1, 1, 2, 2, 3, 3], "P_ID": [1, 1, 1, 1, 1, 1], "W_ID": [1, 2, 1, 2, 1, 2],
        "W_ZWECK": [1, 8, 1, 8, 2, 8], "W_RBW": [0, 0, 1, 0, 0, 0], "W_SO1": [1, 1, 1, 1, 1, 1],
        "W_SZS": [13, 22, 5, 14, 5, 14], "W_SZM": [30, 0, 30, 0, 30, 0],
        "W_AZS": [14, 22, 6, 14, 6, 14], "W_AZM": [0, 30, 0, 30, 0, 30],
        "W_FOLGETAG": [0, 0, 0, 0, 0, 0]})
    return persons, wege


def _classes(exclude_rbw_legs=True):
    from braunschweig.popsim.mid.participation import derive_work_time_class_seed
    persons, wege = _persons_wege()
    out = derive_work_time_class_seed(persons, wege, exclude_rbw_legs=exclude_rbw_legs,
                                      drop_leading_arrive_home_leg=True)
    return out["work_time_class"].tolist()


def test_the_class_follows_the_plan_source():
    classes = _classes()
    assert classes[0] == "late"
    # The completed member 1/2 has no diary of its own; it executes 1/1's day.
    assert classes[1] == "late"


def test_a_person_without_a_trip_to_the_own_workplace_is_other():
    classes = _classes()
    # 3/1: a business trip is no stay at the own workplace; 4/1: no Wege rows at all.
    assert classes[3] == "other"
    assert classes[4] == "other"


@pytest.mark.parametrize("exclude_rbw_legs, expected", [(True, "other"), (False, "early")])
def test_the_class_uses_the_legs_the_trip_build_keeps(exclude_rbw_legs, expected):
    assert _classes(exclude_rbw_legs)[2] == expected


@pytest.mark.parametrize("exclude_rbw_legs", [True, False])
def test_nobody_has_a_shift_class_without_a_work_leg(exclude_rbw_legs):
    from braunschweig.popsim.mid.participation import (
        derive_work_by_employment_seed, derive_work_time_class_seed)
    persons, wege = _persons_wege()
    out = derive_work_time_class_seed(
        derive_work_by_employment_seed(persons, wege, exclude_rbw_legs=exclude_rbw_legs),
        wege, exclude_rbw_legs=exclude_rbw_legs, drop_leading_arrive_home_leg=True)
    shift = out["work_time_class"].isin(wtc.SHIFT_CLASSES)
    assert shift.any()
    assert out.loc[shift, "work_by_employment"].str.endswith("_work").all()


@pytest.mark.parametrize("dropped_w_id, expected_class, expected_censored", [
    # The rbW leg at 15:00 is the IMMEDIATE successor of the 14:00 arrival at work: the stay's
    # closing leg is gone, so the stay is censored and the 22:00 leg must not close it (ADR-0219
    # decision 2). Without the fix it read as a late duty from 14:00 to 22:00.
    (2, "other", 1),
    # The immediate successor (22:00 home) survives; only a later rbW leg is dropped, so the stay
    # still closes at 22:00 and stays late.
    (3, "late", 0),
])
def test_a_stay_whose_immediate_successor_was_dropped_is_censored(dropped_w_id, expected_class,
                                                                  expected_censored):
    from braunschweig.popsim.mid.participation import (
        WORK_TIME_CLASS_SEED_COUNTS_ATTR, derive_work_time_class_seed)
    persons, _ = _persons_wege()
    persons = pd.concat([persons, pd.DataFrame({
        "H_ID": [5], "P_ID": [1], "HP_ALTER": [45], "employment_status": ["vollzeit"],
        "member_imputed": [False], "source_H_ID": [5], "source_P_ID": [1]})], ignore_index=True)
    if dropped_w_id == 2:   # work 14:00, rbW 15:00-15:30, home 22:00
        times = [(13, 30, 14, 0), (15, 0, 15, 30), (22, 0, 22, 30)]
        purposes = [1, 2, 8]
    else:                   # work 14:00, home 22:00, rbW 23:00-23:30
        times = [(13, 30, 14, 0), (22, 0, 22, 30), (23, 0, 23, 30)]
        purposes = [1, 8, 2]
    rbw = [1 if w_id == dropped_w_id else 0 for w_id in (1, 2, 3)]
    # 1/1 (the diary 1/2 borrows) and an early donor 5/1 that keeps a shift class in the seed.
    wege = pd.DataFrame({
        "H_ID": [1, 1, 1, 5, 5], "P_ID": [1, 1, 1, 1, 1], "W_ID": [1, 2, 3, 1, 2],
        "W_ZWECK": purposes + [1, 8], "W_RBW": rbw + [0, 0], "W_SO1": 1,
        "W_SZS": [t[0] for t in times] + [5, 14], "W_SZM": [t[1] for t in times] + [30, 0],
        "W_AZS": [t[2] for t in times] + [6, 14], "W_AZM": [t[3] for t in times] + [0, 30],
        "W_FOLGETAG": 0})
    out = derive_work_time_class_seed(persons, wege, exclude_rbw_legs=True,
                                      drop_leading_arrive_home_leg=True,
                                      max_unclassified_stay_share=1.0)
    classes = out.set_index(["H_ID", "P_ID"])["work_time_class"]
    assert classes[(1, 1)] == expected_class    # the donor
    assert classes[(1, 2)] == expected_class    # the completed member borrowing its diary
    assert classes[(5, 1)] == "early"
    counts = out.attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR]
    assert counts["n_censored_stays"] == expected_censored
    assert counts["n_unclassified_stays"] == expected_censored
    assert counts["n_stays_at_own_workplace"] == 2


def test_a_class_name_survives_the_plan_source_mapping():
    from braunschweig.popsim.mid.participation import (
        map_category_from_plan_source, map_flag_from_plan_source)
    persons, _ = _persons_wege()
    real = persons[~persons["member_imputed"]]
    real_category = pd.Series(["late", "other", "early", "other"],
                              index=pd.MultiIndex.from_arrays([real["H_ID"], real["P_ID"]]))
    mapped = map_category_from_plan_source(persons, real_category, household_id="H_ID",
                                           person_id="P_ID", name="work_time_class")
    assert mapped.tolist() == ["late", "late", "other", "early", "other"]
    # The flag mapping casts to integers and cannot carry a class name.
    with pytest.raises(ValueError):
        map_flag_from_plan_source(persons, real_category, household_id="H_ID", person_id="P_ID",
                                  name="work_time_class")
    # An unresolved plan source raises, as for the flag.
    with pytest.raises(ValueError, match="plan source"):
        map_category_from_plan_source(persons, real_category.iloc[1:], household_id="H_ID",
                                      person_id="P_ID", name="work_time_class")



def test_a_seed_without_the_age_column_raises():
    from braunschweig.popsim.mid.participation import derive_work_time_class_seed
    persons, wege = _persons_wege()
    with pytest.raises(ValueError, match="HP_ALTER"):
        derive_work_time_class_seed(persons.drop(columns="HP_ALTER"), wege, exclude_rbw_legs=False,
                                    drop_leading_arrive_home_leg=True)


@pytest.mark.parametrize("damage, message", [
    # an id dtype mismatch: no leg of a real donor is found, so no stay is considered at all
    (lambda wege: wege.assign(H_ID=wege["H_ID"].astype(str)), "no stay at the own workplace"),
    # every stay is an ordinary day (08:00 to 17:00): nobody 14+ would be early, late or evening
    (lambda wege: wege.assign(W_SZS=[7, 17, 7, 17, 7, 17], W_SZM=30, W_AZS=[8, 17, 8, 17, 8, 17], W_AZM=0),
     "nobody"),
])
def test_a_seed_that_puts_everybody_into_other_raises(damage, message):
    from braunschweig.popsim.mid.participation import derive_work_time_class_seed
    persons, wege = _persons_wege()
    with pytest.raises(ValueError, match=message):
        derive_work_time_class_seed(persons, damage(wege), exclude_rbw_legs=False,
                                    drop_leading_arrive_home_leg=True)


# --------------------------------------------------------------------------- toggle

_HOUSEHOLDS = "H_ID;H_GEW;RegioStaR7;H_GR;H_MIETE;haustyp\n1;1.0;71;1;1;1\n2;1.0;71;1;1;1\n3;1.0;71;1;1;1\n"
_PERSONS = ("P_ID;H_ID;P_GEW;HP_ALTER;HP_SEX;kernwo;anzwege1;alter_gr1;P_BKAT\n"
            "11;1;1.0;40;1;1;2;5;1\n12;2;1.0;35;2;1;2;5;1\n13;3;1.0;50;1;1;2;5;7\n")
_WEGE = ("H_ID;P_ID;W_ID;W_ZWECK;hvm_imp;W_SZS;W_SZM;W_AZS;W_AZM;wegkm_imp;wegmin_imp1;W_RBW;W_SO1;"
         "W_FOLGETAG;HP_ALTER\n"
         "1;11;101;1;4;13;30;14;0;5.0;30;0;1;0;40\n1;11;102;8;4;22;0;22;30;5.0;30;0;1;0;40\n"
         "2;12;201;1;4;8;0;8;30;5.0;30;0;1;0;35\n2;12;202;8;4;17;0;17;30;5.0;30;0;1;0;35\n"
         "3;13;301;3;4;9;0;9;20;2.0;20;0;1;0;50\n3;13;302;8;4;10;0;10;20;2.0;20;0;1;0;50\n")


def _registry_entries(names):
    from braunschweig.popsim.kreis_attribute_control import REGISTRY
    by_name = {entry.name: entry for entry in REGISTRY}
    return [by_name[name] for name in names]


def test_toggle_off_leaves_the_seed_and_the_control_spec_byte_identical(tmp_path):
    from braunschweig.popsim.mid import load_mid_seed
    from braunschweig.popsim.stage import build_controls_df
    (tmp_path / "MiD2023_Haushalte.csv").write_text(_HOUSEHOLDS, encoding="utf-8")
    (tmp_path / "MiD2023_Personen.csv").write_text(_PERSONS, encoding="utf-8")
    (tmp_path / "MiD2023_Wege.csv").write_text(_WEGE, encoding="utf-8")
    off_names = ["employment_status", "work_by_employment"]
    seeds = {}
    for label, names in (("off", off_names), ("on", off_names + ["work_time_class"])):
        _hh, persons, _report = load_mid_seed(
            tmp_path, day_filter_values=(), kreis_control_entries=_registry_entries(names),
            kreis_seed_rng=np.random.RandomState(0), escort_passive_education=False,
            exclude_rbw_legs=True)
        seeds[label] = persons
    assert dict(zip(seeds["on"]["P_ID"], seeds["on"]["work_time_class"])) == {
        11: "late", 12: "other", 13: "other"}
    assert "work_time_class" not in seeds["off"].columns
    pd.testing.assert_frame_equal(seeds["off"], seeds["on"].drop(columns=["work_time_class"]))

    def spec(names):
        return build_controls_df(
            controls_source="catalog", seed="mid", tiers=("tier0", "tier1", "tier2", "tier3"),
            employment_grid=True, ownership_grid=True, kreis_control_names=tuple(names))
    from braunschweig.popsim.kreis_attribute_control import REGISTRY
    all_names = [entry.name for entry in REGISTRY]
    spec_on = spec(all_names)
    spec_off = spec([name for name in all_names if name != "work_time_class"])
    new_rows = spec_on["target"].str.startswith("work_time_class_")
    assert new_rows.sum() == 4
    pd.testing.assert_frame_equal(spec_off.reset_index(drop=True),
                                  spec_on[~new_rows].reset_index(drop=True))


# --------------------------------------------------------------------------- stage report

def _seed_from(path, mid_dir, names):
    """The seed persons of the legacy loader or of the completed-donor projection."""
    from braunschweig.popsim import mid, sources
    entries = _registry_entries(names)
    rng = np.random.RandomState(0)
    if path == "load_mid_seed":
        return mid.load_mid_seed(mid_dir, day_filter_values=(), kreis_control_entries=entries,
                                 kreis_seed_rng=rng, escort_passive_education=False,
                                 exclude_rbw_legs=True)[1]
    cols = sources.get_source("mid").seed_columns()
    households = pd.DataFrame({cols.household_id: [1, 2, 3], cols.household_weight: 1.0,
                               "H_GR": 1, "H_MIETE": 1, "haustyp": 1, "RegioStaR7": 71})
    persons = pd.DataFrame({cols.person_household_id: [1, 2, 3], cols.person_id: [11, 12, 13],
                            cols.person_weight: 1.0, cols.age: [40, 35, 50], cols.sex: 1,
                            "anzwege1": 2, "alter_gr1": 5, "P_BKAT": [1, 1, 7]})
    return mid.project_completed_seed(households, persons, cols, kreis_control_entries=entries,
                                      kreis_seed_rng=rng, mid_dir=mid_dir,
                                      exclude_rbw_legs=True)[1]


@pytest.mark.parametrize("path", ["load_mid_seed", "project_completed_seed"])
def test_both_seed_paths_write_the_seed_counts_into_the_stage_report(tmp_path, path):
    """The donors without a classified stay at the own workplace (they become 'other') and the
    unclassified stays reach census_filtered_report.json from whichever seed path ran, with
    numerator and denominator; with the entry off the report holds null and keeps its other
    entries. 13 makes no trip to the own workplace; 11 and 12 each have one classified stay."""
    import json
    from braunschweig.popsim import stage as popsim_stage
    for name, text in (("Haushalte", _HOUSEHOLDS), ("Personen", _PERSONS), ("Wege", _WEGE)):
        (tmp_path / f"MiD2023_{name}.csv").write_text(text, encoding="utf-8")
    out_dir = tmp_path / "stage"
    out_dir.mkdir()
    context = type("_Context", (), {"path": lambda self: str(out_dir)})()
    report_file = out_dir / popsim_stage.CENSUS_FILTERED_REPORT_FILE
    report_file.write_text(json.dumps({"zgb_cell_filter": {"n": 1}}), encoding="utf-8")
    off_names = ["employment_status", "work_by_employment"]

    on_names = off_names + ["work_time_class"]
    popsim_stage._write_work_time_class_seed_report(
        context, _seed_from(path, tmp_path, on_names), _registry_entries(on_names),
        imputed_time_censored_warn_share=0.05)
    entry = json.loads(report_file.read_text(encoding="utf-8"))["work_time_class_seed"]
    assert entry["n_real_donors"] == 3
    assert entry["n_real_donors_without_classified_stay"] == 1
    assert entry["share_real_donors_without_classified_stay"] == pytest.approx(1 / 3)
    assert entry["n_stays_at_own_workplace"] == 2
    assert entry["n_unclassified_stays"] == 0
    assert entry["n_censored_stays"] == 0
    assert entry["n_unreadable_time_stays"] == 0
    assert entry["share_unclassified_stays"] == 0.0

    popsim_stage._write_work_time_class_seed_report(
        context, _seed_from(path, tmp_path, off_names), _registry_entries(off_names),
        imputed_time_censored_warn_share=0.05)
    assert json.loads(report_file.read_text(encoding="utf-8")) == {
        "zgb_cell_filter": {"n": 1}, "work_time_class_seed": None}

    # ACTIVE entry whose counts are gone (a later frame operation dropped attrs): raise, never write the
    # null that reads like "off"; the report keeps the entry of the previous write
    stripped = _seed_from(path, tmp_path, on_names)
    stripped.attrs.clear()
    with pytest.raises(ValueError, match="counts missing"):
        popsim_stage._write_work_time_class_seed_report(context, stripped, _registry_entries(on_names),
                                                        imputed_time_censored_warn_share=0.05)
    assert json.loads(report_file.read_text(encoding="utf-8"))["work_time_class_seed"] is None


@pytest.mark.parametrize("n_censored, warns", [(6, True), (5, False), (4, False)])
def test_the_imputed_time_censoring_warns_above_its_bound_and_never_raises(tmp_path, caplog, n_censored, warns):
    """Of 100 real donors, ``n_censored`` lose an early/late/evening class to imputed times (ADR-0219 decision
    2, Known limit): above the warn bound 5 % the stage logs the counts at warning level, at or below it does not;
    neither raises (the defect: a bound that never fires, or one that stops the run)."""
    import logging
    from braunschweig.popsim import mid
    from braunschweig.popsim import stage as popsim_stage
    seed = pd.DataFrame({"H_ID": [1]})
    seed.attrs[mid.participation.WORK_TIME_CLASS_SEED_COUNTS_ATTR] = {
        "n_real_donors": 100, "n_real_donors_with_imputed_time": 10,
        "n_real_donors_with_imputed_time_and_reported_class": 8,
        "n_real_donors_class_censored_by_imputed_time": n_censored,
        "share_real_donors_class_censored_by_imputed_time": n_censored / 100,
        "class_censored_by_imputed_time": {"early": n_censored, "late": 0, "evening": 0}}
    context = type("_Context", (), {"path": lambda self: str(tmp_path)})()
    with caplog.at_level(logging.INFO):
        popsim_stage._write_work_time_class_seed_report(
            context, seed, _registry_entries(["work_time_class"]), imputed_time_censored_warn_share=0.05)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "imputes a time" in r.getMessage()]
    assert bool(warnings) == warns
    if warns:
        assert f"{n_censored}/100" in warnings[0].getMessage()
    with pytest.raises(ValueError, match="must lie in"):
        popsim_stage._write_work_time_class_seed_report(
            context, seed, _registry_entries(["work_time_class"]), imputed_time_censored_warn_share=1.5)



def test_toggle_off_leaves_the_completed_donor_seed_identical(tmp_path):
    """The production seed path (completed donors): off equals on without the new column."""
    for name, text in (("Haushalte", _HOUSEHOLDS), ("Personen", _PERSONS), ("Wege", _WEGE)):
        (tmp_path / f"MiD2023_{name}.csv").write_text(text, encoding="utf-8")
    off_names = ["employment_status", "work_by_employment"]
    off = _seed_from("project_completed_seed", tmp_path, off_names)
    on = _seed_from("project_completed_seed", tmp_path, off_names + ["work_time_class"])
    assert "work_time_class" not in off.columns and on["work_time_class"].isin(wtc.SHIFT_CLASSES).any()
    pd.testing.assert_frame_equal(off, on.drop(columns=["work_time_class"]))


# --------------------------------------------------------------------------- marker

def _donor_day():
    """One donor: to the own workplace 13:30-14:00, a business trip 21:30-22:00 that does not end
    at home (the plan repair appends a synthetic return)."""
    donors = pd.DataFrame({"HP_ID": ["9_1"], "H_ID": [9], "P_ID": [1]})
    attributes = pd.DataFrame({"donor_id": ["9_1"], "sex": ["male"], "age": [40], "employed": [True]})
    wege = pd.DataFrame({
        "H_ID": [9, 9], "P_ID": [1, 1], "W_ID": [1, 2], "W_ZWECK": [1, 2], "hvm_imp": [4, 4],
        "W_FOLGETAG": 0, "W_SZS": [13, 21], "W_SZM": [30, 30], "W_AZS": [14, 22], "W_AZM": [0, 0],
        "wegkm": [5.0, 3.0], "wegkm_imp": [5.0, 3.0]})
    return donors, attributes, wege


def test_the_trip_table_marks_trips_to_the_own_workplace():
    from braunschweig.popsim.trips import build_validated_trip_table
    _, _, wege = _donor_day()
    persons = pd.DataFrame({"person_id": ["p"], "H_ID": [9], "P_ID": [1]})
    table, _report = build_validated_trip_table(persons, wege)
    table = table.sort_values("trip_index")
    assert table["to_own_workplace"].dtype == bool
    assert table["to_own_workplace"].tolist() == [True, False, False]
    assert table["is_synthetic_closure"].tolist() == [False, False, True]
    # The trip build's copy of the MiD work code is the classifier's.
    from braunschweig.popsim.trips import OWN_WORKPLACE_W_ZWECK
    assert OWN_WORKPLACE_W_ZWECK == wtc.MID_WORK_CODE


def _receiving_trips():
    return pd.DataFrame({
        "person_id": ["r", "r"], "trip_index": [0, 1],
        "departure_time": [8 * 3600.0, 17 * 3600.0], "arrival_time": [8 * 3600.0 + 900, 17 * 3600.0 + 900],
        "preceding_purpose": ["home", "work"], "following_purpose": ["work", "home"],
        "is_first_trip": [True, False], "is_last_trip": [False, True],
        "trip_duration": [900.0, 900.0], "activity_duration": [np.nan, np.nan], "mode": ["car", "car"],
        "euclidean_distance": [5000.0, 5000.0], "trip_key": ["r_0", "r_1"],
        "is_synthetic_closure": [False, False], "to_own_workplace": [True, False],
        "followed_by_dropped_leg": [False, False],
        "time_imputed": [False, False]})


def _splice(donor_trips, receiving_trips=None):
    from braunschweig.synthesis.commute_day import plan_replacement
    states = pd.DataFrame({"person_id": ["r"], "commute_day_state": ["home"]})
    matches = pd.DataFrame({"person_id": ["r"], "donor_id": ["9_1"]})
    receiving = _receiving_trips() if receiving_trips is None else receiving_trips
    return plan_replacement.build_day_trips(receiving, states, matches, donor_trips,
                                            random_seed=1)


def test_a_real_donor_day_keeps_the_marker_from_the_trip_build_to_the_classifier():
    from braunschweig.synthesis.commute_day import donor_pool
    donors, attributes, wege = _donor_day()
    donor_trips = donor_pool.donor_trips(
        donors, attributes, wege, random_seed=0, escort_purpose=False,
        escort_passive_education=False, explicit_round_trip_purposes=True)
    day, diagnostics = _splice(donor_trips)
    assert diagnostics["n_persons_replaced"] == 1
    day = day.sort_values("trip_index")
    assert day["to_own_workplace"].tolist() == [True, False, False]
    assert day["is_synthetic_closure"].tolist() == [False, False, True]
    classes = wtc.classify_persons(wtc.stays_from_trip_table(day), ["person_id"])
    # The stay from 14:00 to 21:30 is a late duty; without the marker there would be no stay.
    assert classes["work_time_class"].tolist() == ["late"]


@pytest.mark.parametrize("damage", ["missing_column", "missing_value", "receiving_missing_column"])
def test_a_lost_marker_raises(damage):
    from braunschweig.synthesis.commute_day import donor_pool
    donors, attributes, wege = _donor_day()
    donor_trips = donor_pool.donor_trips(
        donors, attributes, wege, random_seed=0, escort_purpose=False,
        escort_passive_education=False, explicit_round_trip_purposes=True)
    receiving = _receiving_trips()
    if damage == "missing_column":
        donor_trips = donor_trips.drop(columns=["to_own_workplace"])
    elif damage == "missing_value":
        donor_trips["to_own_workplace"] = donor_trips["to_own_workplace"].astype(object)
        donor_trips.loc[0, "to_own_workplace"] = np.nan
    else:
        # A valid donor, but the receiving trip table lost the marker: the day's columns follow
        # the receiving frame, so the splice would silently drop even the donor's valid markers.
        receiving = receiving.drop(columns=["to_own_workplace"])
    with pytest.raises(ValueError, match="to_own_workplace"):
        _splice(donor_trips, receiving)


@pytest.mark.parametrize("values, dtype, expected", [
    ([True, False], bool, [True, False]),
    ([True, False], "boolean", [True, False]),
    ([True, pd.NA], "boolean", "missing"),
    ([1, 0], object, [True, False]),
    ([True, np.nan], object, "missing"),
    ([True, "yes"], object, "non-boolean"),
])
def test_the_marker_check_reads_bool_columns_vectorised_and_refuses_missing_or_other_values(
        values, dtype, expected, monkeypatch):
    """A bool or nullable boolean marker column takes the vectorised path (a per-row check over the millions of trip
    rows is the defect); a missing or non-boolean value still raises on every dtype."""
    from braunschweig.popsim import trips
    table = pd.DataFrame({trips.OWN_WORKPLACE_COLUMN: pd.Series(values, dtype=dtype)})
    if dtype != object:  # the vectorised path: no per-row Python call
        monkeypatch.setattr(pd.Series, "map", lambda *args, **kwargs: pytest.fail("per-row check on a bool column"))
    if isinstance(expected, str):
        with pytest.raises(ValueError, match=expected):
            trips.require_own_workplace_marker(table, where="test")
        return
    marker = trips.require_own_workplace_marker(table, where="test")
    assert marker.dtype == bool and marker.tolist() == expected


def test_the_empty_donor_frame_has_the_marker_column():
    from braunschweig.synthesis.commute_day import home_office_donors_stage, plan_replacement
    from braunschweig.synthesis.commute_day.trips_day_stage import _empty_donor_trips
    empty = _empty_donor_trips()
    assert {"to_own_workplace", "followed_by_dropped_leg"} <= set(empty.columns)
    # The cached donor pool and the commute-OFF frame have one schema.
    assert set(empty.columns) == set(home_office_donors_stage.TRIP_COLUMNS)
    states = pd.DataFrame({"person_id": ["r"], "commute_day_state": ["at_workplace"]})
    matches = pd.DataFrame({"person_id": pd.Series(dtype=object), "donor_id": pd.Series(dtype=object)})
    day, _ = plan_replacement.build_day_trips(_receiving_trips(), states, matches, empty, random_seed=1)
    assert day["to_own_workplace"].tolist() == [True, False]


# --------------------------------------------------------------------------- dropped successor

_UNTIMED = (701, 701, 701, 701)


def _dropped_successor_wege(case):
    """Donor 1/1's MiD day for ``case`` plus an early donor 5/1 (keeps the seed's shift-class check satisfied).

    ``untimed_rbw_after_evening``: work 20:30-21:00, then an untimed rbW summary leg (W_RBW 1, times 701).
    ``rbw_between_arrival_and_departure``: work 13:30-14:00, rbW leg 15:00-15:30, home 22:00-22:30.
    ``genuine_last_arrival``: work 20:30-21:00 and nothing after it.
    ``rbw_after_the_closing_leg``: work 13:30-14:00, home 22:00-22:30, rbW leg 23:00-23:30.
    ``closing_leg_with_unreadable_arrival``: work 13:30-14:00, home leaving 22:00 with arrival code 99 (kept leg).
    ``evening_arrival_with_unreadable_departure``: a last work leg with departure code 99 arriving 21:00.
    """
    days = {
        "untimed_rbw_after_evening": [(1, 0, (20, 30, 21, 0)), (2, 1, _UNTIMED)],
        "rbw_between_arrival_and_departure": [(1, 0, (13, 30, 14, 0)), (2, 1, (15, 0, 15, 30)),
                                              (8, 0, (22, 0, 22, 30))],
        "genuine_last_arrival": [(1, 0, (20, 30, 21, 0))],
        "rbw_after_the_closing_leg": [(1, 0, (13, 30, 14, 0)), (8, 0, (22, 0, 22, 30)), (2, 1, (23, 0, 23, 30))],
        "closing_leg_with_unreadable_arrival": [(1, 0, (13, 30, 14, 0)), (8, 0, (22, 0, 99, 99))],
        "evening_arrival_with_unreadable_departure": [(1, 0, (99, 99, 21, 0))],
    }
    legs = [(1, 1, w_id + 1, purpose, rbw, times) for w_id, (purpose, rbw, times) in enumerate(days[case])]
    legs += [(5, 1, 1, 1, 0, (5, 30, 6, 0)), (5, 1, 2, 8, 0, (14, 0, 14, 30))]
    return pd.DataFrame({
        "H_ID": [leg[0] for leg in legs], "P_ID": [leg[1] for leg in legs], "W_ID": [leg[2] for leg in legs],
        "W_ZWECK": [leg[3] for leg in legs], "W_RBW": [leg[4] for leg in legs], "W_SO1": 1,
        "W_SZS": [leg[5][0] for leg in legs], "W_SZM": [leg[5][1] for leg in legs],
        "W_AZS": [leg[5][2] for leg in legs], "W_AZM": [leg[5][3] for leg in legs],
        "W_FOLGETAG": [701 if leg[4] else 0 for leg in legs], "hvm_imp": 4, "wegkm": 5.0, "wegkm_imp": 5.0})


def _reporting_day_class(trips):
    classes = wtc.classify_persons(wtc.stays_from_trip_table(trips), ["person_id"])
    return dict(zip(classes["person_id"], classes["work_time_class"]))


@pytest.mark.parametrize("case, expected", [
    # The thread's two reproductions: PopulationSim censors the stay (its closing leg is dropped), so the
    # reporting day must not read the 21:00 arrival as the end of the day (evening) ...
    ("untimed_rbw_after_evening", "other"),
    # ... nor close the 14:00 stay at the next kept leg hours later (late).
    ("rbw_between_arrival_and_departure", "other"),
    # Positive controls: a genuine last arrival stays an evening day, and a dropped leg after the immediate
    # successor censors nothing (the 22:00 leg still closes the stay).
    ("genuine_last_arrival", "evening"),
    ("rbw_after_the_closing_leg", "late"),
    # The boundary of the rule: a KEPT leg with one unreadable clock time (MiD code 99, no imputation). The seed
    # reads a leg only with both clock times, so the reporting day must not close the 14:00 stay at the readable
    # 22:00 departure of a leg whose arrival is unreadable (late) ...
    ("closing_leg_with_unreadable_arrival", "other"),
    # ... nor open a stay at the readable 21:00 arrival of a work leg whose departure is unreadable (evening).
    ("evening_arrival_with_unreadable_departure", "other"),
])
def test_the_seed_and_the_reporting_day_censor_the_same_stays(case, expected):
    from braunschweig.popsim.mid.participation import derive_work_time_class_seed
    from braunschweig.popsim.trips import build_validated_trip_table
    from braunschweig.synthesis.commute_day import donor_pool, plan_replacement
    wege = _dropped_successor_wege(case)
    seed_persons = pd.DataFrame({
        "H_ID": [1, 5], "P_ID": [1, 1], "HP_ALTER": [40, 45], "employment_status": ["vollzeit", "vollzeit"],
        "member_imputed": [False, False], "source_H_ID": [1, 5], "source_P_ID": [1, 1]})
    seed = derive_work_time_class_seed(seed_persons, wege, exclude_rbw_legs=True,
                                       drop_leading_arrive_home_leg=True, max_unclassified_stay_share=1.0)
    assert seed.set_index(["H_ID", "P_ID"])["work_time_class"].to_dict() == {(1, 1): expected, (5, 1): "early"}

    # The validated trip build of the same diary: the reporting day of a synthetic person sourcing it.
    persons = pd.DataFrame({"person_id": ["p", "q"], "H_ID": [1, 5], "P_ID": [1, 1]})
    table, _report = build_validated_trip_table(persons, wege, exclude_rbw_legs=True,
                                                drop_leading_arrive_home_leg=True)
    assert table["followed_by_dropped_leg"].dtype == bool
    assert _reporting_day_class(table).get("p", "other") == expected
    assert _reporting_day_class(table)["q"] == "early"

    # The same diary as a donor day spliced into another person's plan (the commute-day replacement).
    donor_wege = wege[wege["H_ID"] == 1]
    donor_trips = donor_pool.donor_trips(
        pd.DataFrame({"HP_ID": ["1_1"], "H_ID": [1], "P_ID": [1]}),
        pd.DataFrame({"donor_id": ["1_1"], "sex": ["male"], "age": [40], "employed": [True]}), donor_wege,
        random_seed=0, escort_purpose=False, escort_passive_education=False, explicit_round_trip_purposes=True,
        exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    day, diagnostics = plan_replacement.build_day_trips(
        _receiving_trips(), pd.DataFrame({"person_id": ["r"], "commute_day_state": ["home"]}),
        pd.DataFrame({"person_id": ["r"], "donor_id": ["1_1"]}), donor_trips, random_seed=1)
    assert diagnostics["n_persons_replaced"] == 1
    day = day.sort_values("trip_index")
    assert day["followed_by_dropped_leg"].tolist() == donor_trips.sort_values("trip_index")[
        "followed_by_dropped_leg"].tolist()
    assert _reporting_day_class(day).get("r", "other") == expected


def test_the_dropped_successor_column_has_one_name():
    from braunschweig.popsim.trips import FOLLOWED_BY_DROPPED_LEG_COLUMN, TIME_IMPUTED_COLUMN
    assert FOLLOWED_BY_DROPPED_LEG_COLUMN == wtc.FOLLOWED_BY_DROPPED_LEG
    assert TIME_IMPUTED_COLUMN == wtc.TIME_IMPUTED


#: Donor chains for the seed-versus-trip-build mask check: (W_ZWECK, (W_SZS, W_SZM, W_AZS, W_AZM)) per leg, and the
#: legs that carry an imputed time (hand-derived from the rule in braunschweig.popsim.time_imputation).
_MASK_CASES = {
    "partial_arrival": ([(1, (5, 30, 99, 99)), (8, (14, 0, 14, 30))], [True, False]),
    "coded_middle_leg": ([(1, (5, 30, 6, 0)), (4, (99, 99, 99, 99)), (8, (18, 0, 18, 30))], [False, True, False]),
    "coded_leading_leg": ([(1, (99, 99, 99, 99)), (8, (14, 0, 14, 30))], [True, False]),
    "coded_trailing_leg": ([(1, (5, 30, 6, 0)), (8, (99, 99, 99, 99))], [False, True]),
    # 30 minutes do not fit between 14:30 and 14:40: the whole chain is rewritten.
    "gap_too_short": ([(1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (99, 99, 99, 99)), (8, (14, 40, 15, 0))],
                      [True, True, True, True]),
    "fully_coded": ([(1, (701, 701, 701, 701)), (8, (701, 701, 701, 701))], [True, True]),
    # The readable shopping leg crosses midnight (flagged): its arrival lies on the next day on both sides.
    "midnight_then_coded_leg": ([(1, (21, 0, 21, 30)), (4, (23, 50, 0, 20)), (8, (99, 99, 99, 99))],
                                [False, False, True]),
    # A readable leg after midnight behind a coded leg: its next-day flag places it on the next day, so the
    # readable legs are kept on both sides.
    "coded_leg_then_after_midnight": ([(4, (20, 0, 20, 30)), (4, (99, 99, 99, 99)), (8, (0, 30, 0, 50))],
                                      [False, True, False]),
    "midnight_coded_then_after_midnight": ([(1, (22, 0, 23, 0)), (4, (23, 30, 0, 10)), (4, (99, 99, 99, 99)),
                                            (8, (1, 0, 1, 20))], [False, False, True, False]),
    # PR #722 review: a partial leg across midnight. Its filled arrival (00:20) or its reported arrival (00:10) lies
    # on the next day, and so does the readable return at 00:40; only the partial leg is marked.
    "partial_arrival_across_midnight": ([(1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (23, 50, 99, 99)),
                                         (8, (0, 40, 1, 0))], [False, False, True, False]),
    "partial_departure_across_midnight": ([(1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (99, 99, 0, 10)),
                                           (8, (0, 40, 1, 0))], [False, False, True, False]),
}


#: The legs (W_ID) MiD flags as arriving on the next day (W_FOLGETAG 1) per case; every other leg carries 0.
_MASK_CASE_NEXT_DAY = {
    "midnight_then_coded_leg": {2, 3}, "coded_leg_then_after_midnight": {3},
    "midnight_coded_then_after_midnight": {2, 3, 4}, "partial_arrival_across_midnight": {3, 4},
    "partial_departure_across_midnight": {3, 4},
}


def _mask_case_wege():
    """The MiD legs of every _MASK_CASES chain (H_ID 1, 2, ... in case order) plus the valid donor 99/1."""
    rows = []
    for h_id, (case, (legs, _expected)) in enumerate(_MASK_CASES.items(), start=1):
        rows += [(h_id, w_id, purpose, times, 1 if w_id in _MASK_CASE_NEXT_DAY.get(case, ()) else 0)
                 for w_id, (purpose, times) in enumerate(legs, start=1)]
    rows += [(99, 1, 1, (5, 30, 6, 0), 0), (99, 2, 8, (14, 0, 14, 30), 0)]
    return pd.DataFrame({
        "H_ID": [r[0] for r in rows], "P_ID": 1, "W_ID": [r[1] for r in rows], "W_ZWECK": [r[2] for r in rows],
        "W_SZS": [r[3][0] for r in rows], "W_SZM": [r[3][1] for r in rows],
        "W_AZS": [r[3][2] for r in rows], "W_AZM": [r[3][3] for r in rows], "W_FOLGETAG": [r[4] for r in rows],
        "W_RBW": 0, "W_SO1": 1, "hvm_imp": 4, "wegkm": 5.0, "wegkm_imp": 5.0, "wegmin_imp1": 30.0})


def test_the_seed_marks_exactly_the_legs_the_trip_build_imputes():
    """Property over the fixture chains: the seed's per-leg marker (trips.mark_time_imputed_legs on the MiD legs)
    equals the trip build's time_imputed on the same chains after stage A, leg by leg, and both equal the legs the
    rule imputes. Donor 99/1 is the only valid chain (the stage-A pools)."""
    from braunschweig.popsim.trips import TIME_IMPUTED_COLUMN, build_validated_trip_table, mark_time_imputed_legs
    wege = _mask_case_wege()

    seed = mark_time_imputed_legs(wege).sort_values(["H_ID", "W_ID"])
    h_ids = list(range(1, len(_MASK_CASES) + 1)) + [99]
    persons = pd.DataFrame({"person_id": [f"p{h}" for h in h_ids], "H_ID": h_ids, "P_ID": 1})
    table, _report = build_validated_trip_table(persons, wege, resample=True, random_seed=0)
    table = table[~table["is_synthetic_closure"]].sort_values(["H_ID", "W_ID"])
    assert table[["departure_time", "arrival_time"]].notna().all().all()
    for h_id, (case, (legs, expected)) in enumerate(_MASK_CASES.items(), start=1):
        seed_mask = seed.loc[seed["H_ID"] == h_id, TIME_IMPUTED_COLUMN].tolist()
        chain = table[table["H_ID"] == h_id]
        assert seed_mask == chain[TIME_IMPUTED_COLUMN].tolist() == expected, case
        # A leg without an imputed time keeps its reported clock times (read on the next day where it lies there).
        kept = ~np.array(expected)
        reported_dep = np.array([(t[0] * 60 + t[1]) * 60.0 for _purpose, t in legs])[kept]
        reported_arr = np.array([(t[2] * 60 + t[3]) * 60.0 for _purpose, t in legs])[kept]
        assert np.array_equal(chain["departure_time"].to_numpy()[kept] % 86400.0, reported_dep), case
        assert np.array_equal(chain["arrival_time"].to_numpy()[kept] % 86400.0, reported_arr), case
    assert not seed.loc[seed["H_ID"] == 99, TIME_IMPUTED_COLUMN].any()


def _imputed_time_wege(case):
    """Donor 1/1 for ``case``. ``unreadable_work_arrival``: a work leg leaving 05:30 whose arrival is MiD code 99,
    home 14:00-14:30. ``unreadable_later_leg``: work 05:30-06:00, home 14:00-14:30 (an early duty from readable
    legs), then a shopping leg leaving 18:00 whose arrival is code 99. ``unreadable_middle_leg``: the same early
    duty, then a shopping leg with both times code 99 between the readable home legs, then home 18:00-18:30.
    ``middle_leg_too_long_for_its_gap``: the same with the last leg home at 14:40-15:00.
    ``early_duty_then_coded_leg_before_midnight_leg``: the early duty, then shopping 20:00-20:30, a coded leg, home
    00:30-00:50. ``late_duty_then_night_legs``: work 13:00-13:30, home 22:00-23:00, shopping 23:30-00:10, a coded
    leg, home 01:00-01:20 (the review's two night chains behind a readable duty). ``partial_arrival_across_midnight``
    / ``partial_departure_across_midnight``: the early duty, then a shopping leg leaving 23:50 with a coded arrival
    (or with a coded departure arriving 00:10), home 00:40-01:00. Donor 5/1: work 05:30-06:00, home
    14:00-14:30 (the only valid chain, so the stage-A pools are its 05:30 departure and its 8-hour stay at work).
    Every leg carries wegmin_imp1 = 30 minutes."""
    days = {"unreadable_work_arrival": [(1, (5, 30, 99, 99)), (8, (14, 0, 14, 30))],
            "unreadable_later_leg": [(1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (18, 0, 99, 99))],
            "unreadable_later_leg_of_a_regular_day": [(1, (7, 30, 8, 0)), (8, (16, 0, 16, 30)),
                                                      (4, (18, 0, 99, 99))],
            "unreadable_middle_leg": [(1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (99, 99, 99, 99)),
                                      (8, (18, 0, 18, 30))],
            "middle_leg_too_long_for_its_gap": [(1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (99, 99, 99, 99)),
                                                (8, (14, 40, 15, 0))],
            "early_duty_then_coded_leg_before_midnight_leg": [
                (1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (20, 0, 20, 30)), (4, (99, 99, 99, 99)),
                (8, (0, 30, 0, 50))],
            "partial_arrival_across_midnight": [
                (1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (23, 50, 99, 99)), (8, (0, 40, 1, 0))],
            "partial_departure_across_midnight": [
                (1, (5, 30, 6, 0)), (8, (14, 0, 14, 30)), (4, (99, 99, 0, 10)), (8, (0, 40, 1, 0))],
            "late_duty_then_night_legs": [
                (1, (13, 0, 13, 30)), (8, (22, 0, 23, 0)), (4, (23, 30, 0, 10)), (4, (99, 99, 99, 99)),
                (8, (1, 0, 1, 20))]}
    # The legs (W_ID) MiD flags as arriving on the next day; every other leg carries W_FOLGETAG 0.
    next_day = {"early_duty_then_coded_leg_before_midnight_leg": {5}, "partial_arrival_across_midnight": {3, 4},
                "partial_departure_across_midnight": {3, 4}, "late_duty_then_night_legs": {3, 4, 5}}.get(case, set())
    legs = [(1, 1, w_id + 1, purpose, times) for w_id, (purpose, times) in enumerate(days[case])]
    legs += [(5, 1, 1, 1, (5, 30, 6, 0)), (5, 1, 2, 8, (14, 0, 14, 30))]
    return pd.DataFrame({
        "H_ID": [leg[0] for leg in legs], "P_ID": [leg[1] for leg in legs], "W_ID": [leg[2] for leg in legs],
        "W_ZWECK": [leg[3] for leg in legs], "W_RBW": 0, "W_SO1": 1,
        "W_SZS": [leg[4][0] for leg in legs], "W_SZM": [leg[4][1] for leg in legs],
        "W_AZS": [leg[4][2] for leg in legs], "W_AZM": [leg[4][3] for leg in legs],
        "W_FOLGETAG": [1 if leg[0] == 1 and leg[2] in next_day else 0 for leg in legs],
        "hvm_imp": 4, "wegkm": 5.0, "wegkm_imp": 5.0, "wegmin_imp1": 30.0})


@pytest.mark.parametrize("case, expected_class, n_with_readable_class", [
    # The imputed arrival opens the stay at work: it is no observation, so the class is lost on both sides.
    ("unreadable_work_arrival", "other", 0),
    # Only the later leg's arrival (or the coded middle leg) is imputed; the early duty between the readable legs
    # 05:30-06:00 and 14:00-14:30 keeps its class in the seed and on the reporting day.
    ("unreadable_later_leg", "early", 1),
    ("unreadable_middle_leg", "early", 1),
    # A readable leg after midnight behind a coded leg is read on the next day, so the chain keeps its readable
    # times (no whole-chain rewrite from a daytime anchor) and the duty keeps its class on both sides.
    ("early_duty_then_coded_leg_before_midnight_leg", "early", 1),
    ("late_duty_then_night_legs", "late", 1),
    # PR #722 review: a partial leg across midnight after the early duty keeps the duty's class on both sides.
    ("partial_arrival_across_midnight", "early", 1),
    ("partial_departure_across_midnight", "early", 1),
    # The readable legs give 'other' (08:00-16:00): no class is lost, the donor counts only in the total.
    ("unreadable_later_leg_of_a_regular_day", "other", 1),
    # The coded 30-minute leg cannot fit between 14:30 and 14:40: the whole chain is rewritten (fallback), so the
    # readable early duty is lost on both sides and counted.
    ("middle_leg_too_long_for_its_gap", "other", 1)])
def test_an_imputed_time_is_no_observation_in_the_seed_nor_on_the_reporting_day(case, expected_class,
                                                                               n_with_readable_class, caplog):
    """Donor 1/1 has a leg with an unreadable time, so the trip build imputes that leg's missing time and keeps
    every readable time: the reporting day reads the imputed leg as unreadable, in the person's own day and in a
    donor day spliced into another plan, and the seed reads the same leg as unreadable (one predicate), so a stay
    between readable legs keeps its class on both sides. Donor 5/1, without an unreadable time, keeps its class on
    both sides."""
    from braunschweig.popsim.mid.participation import WORK_TIME_CLASS_SEED_COUNTS_ATTR, derive_work_time_class_seed
    from braunschweig.popsim.trips import build_validated_trip_table
    from braunschweig.synthesis.commute_day import donor_pool, plan_replacement
    wege = _imputed_time_wege(case)
    seed_persons = pd.DataFrame({
        "H_ID": [1, 5], "P_ID": [1, 1], "HP_ALTER": [40, 45], "employment_status": ["vollzeit", "vollzeit"],
        "member_imputed": [False, False], "source_H_ID": [1, 5], "source_P_ID": [1, 1]})
    import logging
    with caplog.at_level(logging.INFO, logger=wtc.logger.name):
        seed = derive_work_time_class_seed(seed_persons, wege, exclude_rbw_legs=True,
                                           drop_leading_arrive_home_leg=True, max_unclassified_stay_share=1.0)
    # The count of the imputed-time subset logs no stay or class line of its own (other denominators).
    messages = [r.getMessage() for r in caplog.records if r.name == wtc.logger.name]
    assert sum(m.startswith("[work_time_classes] MiD stays") for m in messages) == 1
    assert sum("persons classified" in m for m in messages) == 1
    assert seed.set_index(["H_ID", "P_ID"])["work_time_class"].to_dict() == {(1, 1): expected_class,
                                                                              (5, 1): "early"}
    counts = seed.attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR]
    assert counts["n_real_donors_with_imputed_time"] == 1
    assert counts["n_real_donors_with_imputed_time_and_reported_class"] == n_with_readable_class
    # A marked leg of a kept-readable chain is unreadable in the diary already; a class is lost only where the
    # whole chain is rewritten (the coded leg does not fit its gap), here the early duty of the readable legs.
    censored_by_rewrite = {"early": 1} if case == "middle_leg_too_long_for_its_gap" else {}
    assert counts["n_real_donors_class_censored_by_imputed_time"] == sum(censored_by_rewrite.values())
    assert counts["share_real_donors_class_censored_by_imputed_time"] == pytest.approx(
        sum(censored_by_rewrite.values()) / 2)
    assert {k: v for k, v in counts["class_censored_by_imputed_time"].items() if v} == censored_by_rewrite

    persons = pd.DataFrame({"person_id": ["p", "q"], "H_ID": [1, 5], "P_ID": [1, 1]})
    table, _report = build_validated_trip_table(persons, wege, exclude_rbw_legs=True,
                                                drop_leading_arrive_home_leg=True, resample=True, random_seed=0)
    assert table["time_imputed"].dtype == bool
    assert table.groupby("person_id")["time_imputed"].any().to_dict() == {"p": True, "q": False}
    assert table[["departure_time", "arrival_time"]].notna().all().all()
    assert _reporting_day_class(table).get("p", "other") == expected_class
    assert _reporting_day_class(table)["q"] == "early"
    if case == "unreadable_work_arrival":
        # Positive control: read as observations, the imputed times make p an early duty (the defect).
        assert _reporting_day_class(table.assign(time_imputed=False))["p"] == "early"
        effect = wtc.imputed_time_class_effect(table)
        assert (effect["persons_with_imputed_time"], effect["became_unreadable"], effect["lost_shift_class"],
                effect["class_changed"]) == (1, 1, 1, 0)

    donor_trips = donor_pool.donor_trips(
        pd.DataFrame({"HP_ID": ["1_1", "5_1"], "H_ID": [1, 5], "P_ID": [1, 1]}),
        pd.DataFrame({"donor_id": ["1_1", "5_1"], "sex": ["male", "male"], "age": [40, 45],
                      "employed": [True, True]}), wege,
        random_seed=0, escort_purpose=False, escort_passive_education=False, explicit_round_trip_purposes=True,
        exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    receiving = _receiving_trips()
    day, diagnostics = plan_replacement.build_day_trips(
        receiving, pd.DataFrame({"person_id": ["r"], "commute_day_state": ["home"]}),
        pd.DataFrame({"person_id": ["r"], "donor_id": ["1_1"]}), donor_trips, random_seed=1)
    assert diagnostics["n_persons_replaced"] == 1
    assert day["time_imputed"].dtype == bool and day["time_imputed"].any()
    assert _reporting_day_class(day).get("r", "other") == expected_class


@pytest.mark.parametrize("work_departure_h, lost_shift_class", [(5, 1), (7, 0)])
def test_only_a_shift_class_read_from_imputed_times_counts_as_lost(work_departure_h, lost_shift_class):
    """p's two trips carry imputed times: no class by the rule. Read as observations, a 05:30 work trip makes an
    early duty (a lost shift class), a 07:30 one a regular day ('other', which p stays: became unreadable, but no
    class lost). The defect: counting the 'other' day as a lost class inflates the logged rate."""
    trips = pd.DataFrame({
        "person_id": ["p", "p"], "trip_index": [0, 1],
        "departure_time": [(work_departure_h * 60 + 30) * 60.0, (work_departure_h + 9) * 3600.0],
        "arrival_time": [(work_departure_h + 1) * 3600.0, ((work_departure_h + 9) * 60 + 30) * 60.0],
        "to_own_workplace": [True, False], "is_synthetic_closure": False,
        "followed_by_dropped_leg": False, "time_imputed": True})
    effect = wtc.imputed_time_class_effect(trips)
    assert effect == {"persons_with_imputed_time": 1, "became_unreadable": 1, "lost_shift_class": lost_shift_class,
                      "class_changed": 0, "became_classified": 0}


@pytest.mark.parametrize("marker", ["followed_by_dropped_leg", "time_imputed"])
@pytest.mark.parametrize("damage", ["missing_column", "missing_value", "receiving_missing_column"])
def test_a_lost_dropped_successor_or_imputed_time_marker_raises(damage, marker):
    from braunschweig.synthesis.commute_day import donor_pool
    donors, attributes, wege = _donor_day()
    donor_trips = donor_pool.donor_trips(
        donors, attributes, wege, random_seed=0, escort_purpose=False,
        escort_passive_education=False, explicit_round_trip_purposes=True)
    receiving = _receiving_trips()
    if damage == "missing_column":
        donor_trips = donor_trips.drop(columns=[marker])
    elif damage == "missing_value":
        donor_trips[marker] = donor_trips[marker].astype(object)
        donor_trips.loc[0, marker] = np.nan
    else:
        receiving = receiving.drop(columns=[marker])
    with pytest.raises(ValueError, match=marker):
        _splice(donor_trips, receiving)


def test_the_whole_chain_mode_marks_every_leg_of_a_rewritten_chain_on_both_sides():
    """With time_imputation_mode='whole_chain' (the base behaviour) stage A rewrites every candidate's whole chain, so
    the seed marks every kept leg of a donor with an unreadable leg, and the trip build marks every trip of the
    persons stage A imputed: the same legs."""
    from braunschweig.popsim.trips import TIME_IMPUTED_COLUMN, build_validated_trip_table, mark_time_imputed_legs
    wege = _mask_case_wege()
    seed = mark_time_imputed_legs(wege, time_imputation_mode="whole_chain")
    assert seed.groupby("H_ID")[TIME_IMPUTED_COLUMN].all().drop(99).all()
    assert not seed.loc[seed["H_ID"] == 99, TIME_IMPUTED_COLUMN].any()
    h_ids = sorted(wege["H_ID"].unique())
    persons = pd.DataFrame({"person_id": [f"p{h}" for h in h_ids], "H_ID": h_ids, "P_ID": 1})
    table, _report = build_validated_trip_table(persons, wege, resample=True, random_seed=0,
                                                time_imputation_mode="whole_chain", mid_day_placement="clock_order")
    own = table[~table["is_synthetic_closure"] & table[TIME_IMPUTED_COLUMN]]
    assert len(own) and own.groupby("H_ID").size().to_dict() == wege[wege["H_ID"].isin(own["H_ID"])].groupby(
        "H_ID").size().to_dict()


#: Day evidence for stage A (PR #722 second review): a leg is (W_ZWECK, (W_SZS, W_SZM, W_AZS, W_AZM), W_FOLGETAG,
#: wegmin_imp1). An early duty (05:30-06:00 to work, 14:00-14:30 home) precedes each night part, so a needless
#: whole-chain rewrite shows as a lost class. Expected: the legs with an imputed time, and the class on both sides.
_EARLY = [(1, (5, 30, 6, 0), 0, 30.0), (8, (14, 0, 14, 30), 0, 30.0)]
_DAY_EVIDENCE_CASES = {
    # Review case 1: the 01:00 arrival of the first post-midnight trip is coded; both night trips are flagged.
    "missing_arrival_first_trip_after_midnight": (_EARLY + [
        (4, (22, 0, 22, 30), 0, 30.0), (7, (0, 40, 99, 99), 1, 20.0), (8, (1, 30, 1, 50), 1, 20.0)],
        [False, False, False, True, False], "early"),
    "missing_departure_first_trip_after_midnight": (_EARLY + [
        (4, (22, 0, 22, 30), 0, 30.0), (7, (99, 99, 1, 0), 1, 20.0), (8, (1, 30, 1, 50), 1, 20.0)],
        [False, False, False, True, False], "early"),
    "missing_arrival_last_trip": (_EARLY + [
        (4, (22, 0, 22, 30), 0, 30.0), (7, (0, 40, 1, 0), 1, 20.0), (8, (1, 30, 99, 99), 1, 20.0)],
        [False, False, False, False, True], "early"),
    "missing_departure_later_trip_after_midnight": (_EARLY + [
        (4, (22, 0, 22, 30), 0, 30.0), (7, (0, 40, 1, 0), 1, 20.0), (8, (99, 99, 1, 50), 1, 20.0)],
        [False, False, False, False, True], "early"),
    "missing_arrival_before_midnight": (_EARLY + [
        (4, (22, 0, 99, 99), 0, 30.0), (7, (0, 40, 1, 0), 1, 20.0), (8, (1, 30, 1, 50), 1, 20.0)],
        [False, False, True, False, False], "early"),
    "missing_arrival_crossing_midnight_flagged": (_EARLY + [
        (4, (23, 50, 99, 99), 1, 30.0), (8, (0, 40, 1, 0), 1, 20.0)],
        [False, False, True, False], "early"),
    # Review case 2: no leg is flagged; the implied 03:10 departure overlaps the 03:15 arrival. No day change
    # without evidence: the chain is inconsistent and rewritten whole (every leg marked).
    "same_day_overlap_without_evidence": ([
        (4, (2, 50, 3, 15), 0, 25.0), (7, (99, 99, 3, 30), 0, 20.0), (8, (4, 0, 4, 15), 0, 15.0)],
        [True, True, True], "other"),
    # The genuine overnight counterpart: flagged, consistent, only the partial leg imputed.
    "overnight_with_evidence": ([
        (4, (23, 50, 0, 15), 1, 25.0), (7, (99, 99, 0, 30), 1, 10.0), (8, (1, 0, 1, 15), 1, 15.0)],
        [False, True, False], "other"),
    # The filled arrival of an unflagged leg would fall on the next day: reported day, clock and own duration
    # disagree, so the chain is rewritten whole.
    "filled_arrival_contradicts_the_flag": (_EARLY + [
        (4, (23, 50, 99, 99), 0, 30.0), (8, (0, 40, 1, 0), 1, 20.0)],
        [True, True, True, True], "other"),
    # Fully reported diaries across midnight (ADR-0220: the trip build places them by the same flag rule). A night
    # shift: evening arrival at work, the morning return flagged on the next day (05:30, placed at 29:30 on both
    # sides). An evening arrival closed by a readable departure after midnight is an evening day (work_time_classes
    # module docstring; owner's decision of 2026-12-05), so both sides give 'evening'.
    "fully_reported_night_shift": ([
        (1, (21, 30, 22, 0), 0, 30.0), (8, (5, 30, 5, 50), 1, 20.0)],
        [False, False], "evening"),
    # An early duty, then an evening out with the return flagged after midnight: nothing imputed, the early class kept.
    "fully_reported_overnight_after_an_early_duty": (_EARLY + [
        (4, (22, 0, 22, 30), 0, 30.0), (8, (0, 40, 1, 0), 1, 20.0)],
        [False, False, False, False], "early"),
    # The return home (15:05-15:10) lies inside the next trip (15:00-15:20): the trip build's overlap repair moves it
    # to 15:00, which makes the stay an early duty (departure bound 15:00 inclusive); read unrepaired, the 15:05
    # departure would give 'other'. The seed repairs with the same function, so both sides say 'early'.
    "overlap_cut_moves_the_closing_departure": ([
        (1, (5, 0, 5, 30), 0, 30.0), (8, (15, 5, 15, 10), 0, 5.0), (4, (15, 0, 15, 20), 0, 20.0)],
        [False, False, False], "early", {1: (15 * 3600.0, 15 * 3600.0)}),
}


@pytest.mark.parametrize("case", list(_DAY_EVIDENCE_CASES))
def test_the_day_of_every_readable_clock_comes_from_the_next_day_flag(case):
    """The seed and the validated trip build resolve the day of every readable clock from W_FOLGETAG (never from
    the order of the clocks), mark the same legs, keep every unmarked leg's reported clock on its reported day, and
    give the same class."""
    from braunschweig.popsim.mid.participation import derive_work_time_class_seed
    from braunschweig.popsim.trips import TIME_IMPUTED_COLUMN, build_validated_trip_table, mark_time_imputed_legs
    legs, expected_mask, expected_class, *repaired = _DAY_EVIDENCE_CASES[case]
    repaired = repaired[0] if repaired else {}
    rows = [(1, w_id, *leg) for w_id, leg in enumerate(legs, start=1)]
    rows += [(5, 1, 1, (5, 30, 6, 0), 0, 30.0), (5, 2, 8, (14, 0, 14, 30), 0, 30.0)]
    wege = pd.DataFrame({
        "H_ID": [r[0] for r in rows], "P_ID": 1, "W_ID": [r[1] for r in rows], "W_ZWECK": [r[2] for r in rows],
        "W_SZS": [r[3][0] for r in rows], "W_SZM": [r[3][1] for r in rows],
        "W_AZS": [r[3][2] for r in rows], "W_AZM": [r[3][3] for r in rows], "W_FOLGETAG": [r[4] for r in rows],
        "wegmin_imp1": [r[5] for r in rows], "W_RBW": 0, "W_SO1": 1, "hvm_imp": 4, "wegkm": 5.0, "wegkm_imp": 5.0})
    seed_marks = mark_time_imputed_legs(wege)
    assert seed_marks.loc[seed_marks["H_ID"] == 1, TIME_IMPUTED_COLUMN].tolist() == expected_mask
    seed = derive_work_time_class_seed(
        pd.DataFrame({"H_ID": [1, 5], "P_ID": [1, 1], "HP_ALTER": [40, 45],
                      "employment_status": ["vollzeit", "vollzeit"], "member_imputed": [False, False],
                      "source_H_ID": [1, 5], "source_P_ID": [1, 1]}),
        wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True, max_unclassified_stay_share=1.0)
    assert seed.set_index(["H_ID", "P_ID"])["work_time_class"][(1, 1)] == expected_class

    table, _report = build_validated_trip_table(pd.DataFrame({"person_id": ["p", "q"], "H_ID": [1, 5], "P_ID": 1}),
                                                wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True,
                                                resample=True, random_seed=0)
    chain = table[(table["person_id"] == "p") & ~table["is_synthetic_closure"]].sort_values("W_ID")
    assert chain[TIME_IMPUTED_COLUMN].tolist() == expected_mask
    # Every unmarked leg keeps its reported clock on the day its flag gives (departure: the next day once an
    # earlier leg arrived there, or when its own flagged trip starts after midnight).
    crossed = False
    for position, ((_purpose, t, flag, _d), marked, dep, arr) in enumerate(zip(
            legs, expected_mask, chain["departure_time"], chain["arrival_time"])):
        dep_clock, arr_clock = (t[0] * 60 + t[1]) * 60.0, (t[2] * 60 + t[3]) * 60.0
        if position in repaired:
            # A leg the trip build's overlap repair moved (no day shift): the repaired times.
            assert (dep, arr) == repaired[position]
        elif not marked:
            dep_day = 1 if crossed or (flag == 1 and dep_clock <= arr_clock) else 0
            assert (dep, arr) == (dep_clock + 86400.0 * dep_day, arr_clock + 86400.0 * (1 if crossed or flag else 0))
        crossed = crossed or flag == 1
    assert _reporting_day_class(table).get("p", "other") == expected_class
