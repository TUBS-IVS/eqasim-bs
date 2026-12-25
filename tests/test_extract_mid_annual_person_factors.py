"""Working-day-to-year factors of the residents' own travel from MiD-shaped synthetic data (issue #838)."""
from pathlib import Path

import pandas as pd
import pytest
import yaml

from scripts import extract_mid_annual_person_factors as extract

ROOT = Path(__file__).resolve().parents[1]
COPIES = 30  # every hand-made person is repeated, so that each day type passes the minimum cell size


def _person(day, mobil=1, legs=(), feiertag=0, anzwege1=None, weight=1.0):
    return dict(day=day, mobil=mobil, legs=legs, feiertag=feiertag, weight=weight,
                anzwege1=len(legs) if anzwege1 is None else anzwege1)


def _leg(km, minutes=10, hvm=4, rbw=0, so1=1, purpose=4):
    return dict(wegkm_imp=km, wegmin_imp1=minutes, hvm_imp=hvm, W_RBW=rbw, W_SO1=so1, W_ZWECK=purpose)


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
    pd.DataFrame(persons).to_csv(tmp_path / "MiD2023_Personen.csv", index=False)
    pd.DataFrame(legs).to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    extract.main(["--raw", str(tmp_path), "--out-dir", str(tmp_path), "--source-commit", "test", "--repetitions", "20"])
    text = (tmp_path / extract.TABLE_NAME).read_text(encoding="utf-8")
    return pd.read_csv(tmp_path / extract.TABLE_NAME, comment="#").set_index(["area", "legs", "quantity"]), text


def test_factors_of_a_hand_computed_week(tmp_path):
    table, text = _run(tmp_path, [
        # Working days: one mobile diary (30 km by car, 10 km on foot), one immobile, one mobile without a diary, one
        # with professional trips only, one of unknown mobility. Mobile share 3/4, so 0.75 x 40 = 30 km per person.
        _person(1, legs=(_leg(30), _leg(10, minutes=60, hvm=1))),
        _person(2, mobil=0),
        _person(3, anzwege1=803),
        _person(4, legs=(_leg(500, rbw=1, purpose=2),)),
        _person(5, mobil=9, anzwege1=804),
        # Saturday: 200 km by train in one leg plus 20 km by car; the leg that only arrives home first is dropped.
        _person(6, legs=(_leg(999, so1=2, purpose=8), _leg(200, hvm=5), _leg(20)), weight=2.0),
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
    assert km["factor_with_trip_weight"] == pytest.approx(km["factor"], abs=1e-3)
    assert km["factor_ci95_low"] <= km["factor"] <= km["factor_ci95_high"]
    capped = table.loc["germany", "up_to_maximum_km", "person_km_all_modes"]
    assert capped["mean_saturday"] == pytest.approx(20.0)
    assert table.loc[("germany", "up_to_maximum_km", "public_transport_km"), "mean_saturday"] == 0
    assert table.loc[("germany", "all", "active_minutes"), "mean_working_day"] == pytest.approx(45.0)
    assert table.loc[("germany", "all", "walk_trips"), "mean_working_day"] == pytest.approx(0.75)
    assert table.loc[("germany", "all", "share_mobile"), "mean_working_day"] == pytest.approx(0.75)
    assert km["persons_all_days"] == 7 * COPIES and km["persons_working_day"] == 4 * COPIES
    assert table.loc[("lower_saxony", "all", "trips"), "factor"] == table.loc[("germany", "all", "trips"), "factor"]
    assert "'dropped_without_household': 1" in text and f"'persons_unknown': {COPIES}" in text


def test_a_missing_code_never_becomes_a_distance(tmp_path):
    with pytest.raises(ValueError, match="impossible"):
        _run(tmp_path, [_person(1, legs=(_leg(9994),)), _person(6), _person(7)])


def test_the_leg_rules_are_those_of_the_production_plans():
    config = yaml.safe_load((ROOT / "configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
    prefix = "braunschweig.population.popsim."
    assert config[prefix + "exclude_holiday_plan_sources"] is extract.EXCLUDE_HOLIDAY_PLAN_SOURCES
    assert config[prefix + "exclude_rbw_legs"] is extract.EXCLUDE_RBW_LEGS
    assert config[prefix + "drop_leading_arrive_home_leg"] is extract.DROP_LEADING_ARRIVE_HOME_LEG
