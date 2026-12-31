"""Working-day-to-year factors of the residents' own travel from MiD-shaped synthetic data (issue #838)."""
from pathlib import Path

import pandas as pd
import pytest

from scripts import extract_mid_annual_person_factors as extract

ROOT = Path(__file__).resolve().parents[1]
COPIES = 30  # every hand-made person is repeated, so that each day type passes the minimum cell size


def _person(day, mobil=1, legs=(), feiertag=0, anzwege1=None, weight=1.0):
    return dict(day=day, mobil=mobil, legs=legs, feiertag=feiertag, weight=weight,
                anzwege1=len(legs) if anzwege1 is None else anzwege1)


def _leg(km, minutes=10, hvm=4, rbw=0, so1=1, purpose=4, detail=2202):
    # A paper diary (MODE 3) without clock times (99).
    return dict(wegkm_imp=km, wegmin_imp1=minutes, hvm_imp=hvm, W_RBW=rbw, W_SO1=so1, W_SO2=809, W_ZWECK=purpose, W_ZWD=detail,
                HP_ALTER=40, MODE=3, W_FOLGETAG=0, W_SZS=99, W_SZM=99, W_AZS=99, W_AZM=99)


def _run(tmp_path, people):
    persons, legs = [], []
    for number, person in enumerate(people * COPIES, start=1):
        day = person["day"]
        persons.append(dict(H_ID=number, P_ID=1, P_GEW=person["weight"], ST_WOTAG=day,
                            kernwo={1: 1, 5: 3, 6: 4, 7: 4}.get(day, 2), feiertag=person["feiertag"],
                            mobil=person["mobil"], anzwege1=person["anzwege1"], BLAND=3))
        legs += [dict(H_ID=number, P_ID=1, W_ID=i, W_GEW=1.0438 * person["weight"], **leg)
                 for i, leg in enumerate(person["legs"], start=1)]
    persons.append({**persons[0], "H_ID": 0})  # a person row without a household
    # The stroll probabilities are estimated on labelled weekday leisure walks. These two persons are in the leg file only:
    # from home, 60 minutes, no way home: 710 is a stroll, 701 (a visit) is not, so the probability is 1/2.
    legs += [dict(H_ID=10**6 + i, P_ID=1, W_ID=1, W_GEW=1.0, **_leg(4, minutes=60, hvm=1, purpose=7, detail=detail))
             for i, detail in enumerate((710, 701) * COPIES)]
    # A second cell without strolls: the share of the mode over both cells is 1/4, so 1/2 proves the lookup of the own cell.
    legs += [dict(H_ID=2 * 10**6 + i, P_ID=1, W_ID=1, W_GEW=1.0, **_leg(1, minutes=10, hvm=1, purpose=7, detail=701))
             for i in range(2 * COPIES)]
    kernwo = {person["H_ID"]: person["kernwo"] for person in persons}
    legs = [{**leg, "kernwo": kernwo.get(leg["H_ID"], 2)} for leg in legs]
    pd.DataFrame(persons).to_csv(tmp_path / "MiD2023_Personen.csv", index=False)
    pd.DataFrame(legs).to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    extract.main(["--raw", str(tmp_path), "--out-dir", str(tmp_path), "--source-commit", "test", "--repetitions", "20"])
    text = (tmp_path / extract.TABLE_NAME).read_text(encoding="utf-8")
    return pd.read_csv(tmp_path / extract.TABLE_NAME, comment="#").set_index(["area", "legs", "quantity"]), text


def test_factors_of_a_hand_computed_week(tmp_path):
    table, text = _run(tmp_path, [
        # Working days: one mobile diary (30 km by car, 10 km on foot), one immobile, one mobile without a diary, one
        # with professional trips only, one of unknown mobility. Mobile share 3/4, so 0.75 x 40 = 30 km per person.
        _person(2, legs=(_leg(30), _leg(10, minutes=60, hvm=1))),
        _person(1, mobil=0),
        _person(3, anzwege1=803),
        _person(4, legs=(_leg(500, rbw=1, purpose=2),)),
        _person(5, mobil=9, anzwege1=804),
        # Saturday: 200 km by train in one leg plus 20 km home by car; the leg that only arrives home first is dropped,
        # and so is the doubled way home (a production leg repair).
        _person(6, legs=(_leg(999, so1=2, purpose=8), _leg(200, hvm=5), _leg(20, purpose=8), _leg(20, purpose=8)),
                weight=2.0),
        # Sunday, and a public holiday on a Wednesday, which is no working day.
        _person(7, mobil=0),
        _person(3, legs=(_leg(12),), feiertag=1),
    ])
    km = table.loc["germany", "all", "person_km_all_modes"]
    assert km["mean_working_day"] == pytest.approx(30.0)
    assert km["mean_saturday"] == pytest.approx(220.0)
    assert km["mean_sunday_or_public_holiday"] == pytest.approx(6.0)
    # Person weight per day type 5, 2, 2: (5 x 30 + 2 x 220 + 2 x 6) / 9 = 66.8889 km.
    assert km["factor"] == pytest.approx(66.8889 / 30, abs=1e-3)
    # Tuesday to Thursday has no immobile person of known mobility: 1 x 40 km.
    assert km["factor_tuesday_to_thursday"] == pytest.approx(66.8889 / 40, abs=1e-3)
    assert km["factor_with_trip_weight"] == pytest.approx(km["factor"], abs=1e-3)
    assert km["factor_ci95_low"] <= km["factor"] <= km["factor_ci95_high"]
    saturday = table["mean_saturday"].loc["germany"]
    assert saturday["up_to_100_km", "person_km_all_modes"] == pytest.approx(20.0)
    assert saturday["first_100_km", "person_km_all_modes"] == pytest.approx(120.0)
    assert saturday["first_50_km", "public_transport_km"] == pytest.approx(50.0)
    assert saturday["first_50_km", "travel_minutes"] == pytest.approx(12.5)  # 10 x 50 / 200 + 10
    assert (saturday["up_to_100_km", "trips"], saturday["first_100_km", "trips"]) == (1, 2)
    # No train on a working day: the factor is an empty cell, never infinite.
    assert pd.isna(table.loc[("germany", "all", "public_transport_km"), "factor"]) and "inf" not in text.split("area,")[1]
    assert table.loc[("germany", "all", "active_minutes"), "mean_working_day"] == pytest.approx(45.0)
    assert table.loc[("germany", "all", "walk_trips"), "mean_working_day"] == pytest.approx(0.75)
    assert table.loc[("germany", "all", "individual_motorised_trips"), "mean_working_day"] == pytest.approx(0.75)
    assert table.loc[("germany", "all", "share_mobile"), "mean_working_day"] == pytest.approx(0.75)
    assert km["persons_all_days"] == 7 * COPIES and km["persons_working_day"] == 4 * COPIES
    assert table.loc[("lower_saxony", "all", "trips"), "factor"] == table.loc[("germany", "all", "trips"), "factor"]
    assert "'dropped_without_household': 1" in text and f"'persons_unknown': {COPIES}" in text


def test_a_stroll_the_model_keeps_at_its_start_has_no_length_in_its_own_reading(tmp_path):
    stroll = dict(minutes=60, hvm=1, purpose=7, detail=710)
    table, text = _run(tmp_path, [
        # From home and straight back: the model places a turning point, so both legs keep their length.
        _person(2, legs=(_leg(2, **stroll), _leg(2, minutes=30, hvm=1, purpose=8))),
        # A drive with the same code is no loop.
        _person(6, legs=(_leg(20, purpose=7, detail=710),)),
        # One round recorded as one leg: the model leaves it at its start.
        _person(7, legs=(_leg(4, **stroll),)),
    ])
    sunday = table["mean_sunday_or_public_holiday"].loc["germany"]
    assert sunday["first_100_km", "walk_km"] == pytest.approx(4.0)
    assert sunday["first_100_km", "trips"] == pytest.approx(1.0)
    for quantity in ("walk_km", "person_km_all_modes", "active_minutes", "travel_minutes"):
        assert sunday["first_100_km_strolls_at_start", quantity] == 0
    at_start = table.loc["germany", "first_100_km_strolls_at_start", "walk_km"]
    assert at_start["mean_working_day"] == pytest.approx(4.0)
    assert table["mean_saturday"].loc["germany", "all_strolls_at_start", "person_km_all_modes"] == pytest.approx(20.0)
    # Person weight 1 per day type: (4 + 0 + 0) / 3 over 4 km.
    assert at_start["factor"] == pytest.approx(1 / 3, abs=1e-3)
    assert f"'strolls_at_start_by_detail_code': {COPIES}" in text


def test_a_leisure_walk_without_a_detail_code_counts_with_its_stroll_probability(tmp_path):
    walk = dict(minutes=60, hvm=1, purpose=7, detail=2202)
    table, text = _run(tmp_path, [
        _person(2, legs=(_leg(4, **walk), _leg(4, minutes=60, hvm=1, purpose=8))),  # out and back: keeps its length
        _person(6, mobil=0),
        _person(7, legs=(_leg(4, **walk),)),
    ])
    working, sunday = (table[f"mean_{day}"].loc["germany", "first_100_km_strolls_at_start"]
                       for day in ("working_day", "sunday_or_public_holiday"))
    assert working["walk_km"] == pytest.approx(8.0)
    assert sunday["walk_km"] == pytest.approx(2.0)  # 4 km x (1 - 1/2)
    assert sunday["active_minutes"] == pytest.approx(30.0)
    assert f"'legs_with_a_stroll_probability': {COPIES}" in text


def test_a_missing_code_never_becomes_a_distance(tmp_path):
    with pytest.raises(ValueError, match="impossible"):
        _run(tmp_path, [_person(1, legs=(_leg(9994),)), _person(6), _person(7)])


def test_plans_with_public_holidays_are_refused(tmp_path):
    # The working day of the table is defined without them; with the flag off it would describe another day than the plans.
    text = (ROOT / "configs/base_bs.yml").read_text(encoding="utf-8")
    flag = "braunschweig.population.popsim.exclude_holiday_plan_sources: "
    assert flag + "true" in text
    config = tmp_path / "config.yml"
    config.write_text(text.replace(flag + "true", flag + "false"), encoding="utf-8")
    with pytest.raises(ValueError, match="public holidays"):
        extract.main(["--raw", str(tmp_path), "--source-commit", "test", "--config", str(config)])
