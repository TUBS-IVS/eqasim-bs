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


# --------------------------------------------------------------------------- marker

def _donor_day():
    """One donor: to the own workplace 13:30-14:00, a business trip 21:30-22:00 that does not end
    at home (the plan repair appends a synthetic return)."""
    donors = pd.DataFrame({"HP_ID": ["9_1"], "H_ID": [9], "P_ID": [1]})
    attributes = pd.DataFrame({"donor_id": ["9_1"], "sex": ["male"], "age": [40], "employed": [True]})
    wege = pd.DataFrame({
        "H_ID": [9, 9], "P_ID": [1, 1], "W_ID": [1, 2], "W_ZWECK": [1, 2], "hvm_imp": [4, 4],
        "W_SZS": [13, 21], "W_SZM": [30, 30], "W_AZS": [14, 22], "W_AZM": [0, 0],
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
        "is_synthetic_closure": [False, False], "to_own_workplace": [True, False]})


def _splice(donor_trips):
    from braunschweig.synthesis.commute_day import plan_replacement
    states = pd.DataFrame({"person_id": ["r"], "commute_day_state": ["home"]})
    matches = pd.DataFrame({"person_id": ["r"], "donor_id": ["9_1"]})
    return plan_replacement.build_day_trips(_receiving_trips(), states, matches, donor_trips,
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


@pytest.mark.parametrize("damage", ["missing_column", "missing_value"])
def test_a_lost_marker_raises(damage):
    from braunschweig.synthesis.commute_day import donor_pool
    donors, attributes, wege = _donor_day()
    donor_trips = donor_pool.donor_trips(
        donors, attributes, wege, random_seed=0, escort_purpose=False,
        escort_passive_education=False, explicit_round_trip_purposes=True)
    if damage == "missing_column":
        donor_trips = donor_trips.drop(columns=["to_own_workplace"])
    else:
        donor_trips["to_own_workplace"] = donor_trips["to_own_workplace"].astype(object)
        donor_trips.loc[0, "to_own_workplace"] = np.nan
    with pytest.raises(ValueError, match="to_own_workplace"):
        _splice(donor_trips)


def test_the_empty_donor_frame_has_the_marker_column():
    from braunschweig.synthesis.commute_day import home_office_donors_stage, plan_replacement
    from braunschweig.synthesis.commute_day.trips_day_stage import _empty_donor_trips
    empty = _empty_donor_trips()
    assert "to_own_workplace" in empty.columns
    # The cached donor pool and the commute-OFF frame have one schema.
    assert set(empty.columns) == set(home_office_donors_stage.TRIP_COLUMNS)
    states = pd.DataFrame({"person_id": ["r"], "commute_day_state": ["at_workplace"]})
    matches = pd.DataFrame({"person_id": pd.Series(dtype=object), "donor_id": pd.Series(dtype=object)})
    day, _ = plan_replacement.build_day_trips(_receiving_trips(), states, matches, empty, random_seed=1)
    assert day["to_own_workplace"].tolist() == [True, False]
