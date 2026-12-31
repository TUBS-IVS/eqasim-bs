"""The nine checks of ``compare_holder_first.py`` on tiny synthetic arms: they pass on a fleet that keeps the rules, and each
broken rule fails its own check. All persons, cars and shares are made up."""

import copy
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SPEC = importlib.util.spec_from_file_location("compare_holder_first", Path(__file__).with_name("compare_holder_first.py"))
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

SITE = "vw_wolfsburg_stammwerk"
TOWNS = {"03103": "wob", "03101": "bs", "03102": "sz"}


def population():
    """Per district 40 households with a worker at the site (person 2h) and a pensioner with a licence (2h + 1), two cars each."""
    households = np.arange(40 * len(compare.DISTRICTS))
    persons = pd.DataFrame({"person_id": np.arange(2 * len(households)), "household_id": np.repeat(households, 2)})
    worker = persons["person_id"].mod(2).eq(0)
    persons = persons.assign(age=np.where(worker, 40, 70), has_license=True, employed=worker)
    district = np.repeat(compare.DISTRICTS, 40)
    homes = pd.DataFrame({"household_id": households, "commune_id": [f"{code}0000001" for code in district]})
    register = pd.DataFrame({
        "person_id": persons["person_id"], "residence_group": "resident",
        "work_day_trip": np.where(worker, "own_workplace", "none"),
        "work_regular_zone_id": np.where(worker, "31030000000", None), "work_site_id": np.where(worker, SITE, None)})
    return persons, homes, register, district


def fleet(district, holder_first: bool):
    """Slot 0 of every tenth household is a company car, of the worker if ``holder_first``."""
    rows = []
    for household, code in enumerate(district):
        for slot in (0, 1):
            company = household % 10 == 0 and slot == 0
            rows.append(dict(
                household_id=household, owner_id=2 * household + slot, kreis_ags5=code, economic_status="high",
                holder_type="company" if company else "private", segment="suv" if company else "kleinwagen",
                powertrain="diesel" if company else "petrol", model="VW TIGUAN" if company else "OPEL CORSA", type_id="car",
                **({"owner_main_car": True} if holder_first else {})))
    return pd.DataFrame(rows)


def arms_and_references():
    persons, homes, register, district = population()
    report = {"holder_first": {"draw": {"level": {"expected_share_covered": 0.05, "shift": 0.0}},
                               "draws": {"company": {"model_series": {"cars_without_a_series_of_the_marques": 0}}}}}
    arms = {}
    for name in ("main", "off", "on_no_marques", "on", "on_again"):
        vehicles = fleet(district, name.startswith("on"))
        arms[name] = dict(vehicles=vehicles, types=pd.DataFrame({"type_id": ["car"]}), report=copy.deepcopy(report),
                          cars=vehicles.assign(slot=vehicles.groupby("household_id").cumcount()),
                          meta={"requested_stages": ["persons"] + (["register"] if name.startswith("on") else [])})
    again = arms.pop("on_again")
    order = arms["on"]["cars"].rename(columns={"slot": "car_slot"})[["household_id", "car_slot", "owner_id", "holder_type"]]
    survey = dict(share=0.05, se=0.001)
    rule = {"definition": {"towns": TOWNS, "group_order": ["wob", "bs", "sz", "other", "no_trip", "none"]}, "level_target": survey,
            "margins": {"group": [dict(group="wob", **survey)],
                        "home_district": [dict(home_district=code, **survey) for code in compare.DISTRICTS]}}
    company = pd.DataFrame(0.0, index=compare.DISTRICTS, columns=compare.DRIVE_TYPES).assign(diesel=1.0)
    reference = dict(rule=rule, survey={"coverage": {f"{code}001": {} for code in compare.DISTRICTS}},
                     private_bev=pd.Series(0.0, index=compare.DISTRICTS), company=company, sites={SITE: ["VW", "AUDI"]})
    return arms, again, order.sample(frac=1, random_state=1), persons, homes, register, reference


def failed_checks(parts, out):
    return {row["check"] for row in compare.compare(*parts, out).rows if not row["passed"]}


def test_a_fleet_that_keeps_the_rules_passes_every_check(tmp_path):
    checks = compare.compare(*arms_and_references(), tmp_path)
    assert {row["check"] for row in checks.rows} == set(range(1, 10))
    assert [row for row in checks.rows if not row["passed"]] == []
    margins = pd.read_csv(tmp_path / "check_3_company_share_by_group_and_home.csv")
    assert margins["cars"].gt(0).all() and margins["model_pct"].round(6).eq(5).all()


def _change(name, column, rows, value):
    def change(parts):
        for frame in ("vehicles", "cars"):
            parts[0][name][frame].loc[rows, column] = value
    return change


def _expected_level(parts):
    parts[0]["on"]["report"]["holder_first"]["draw"]["level"]["expected_share_covered"] = 0.0501


def _swap_owners(parts):
    cars = parts[0]["on"]["cars"]
    cars.loc[[0, 1], "owner_id"] = [1, 0]


def _another_order(parts):
    first = parts[2].index[0]
    parts[2].loc[first, "holder_type"] = "private" if parts[2].loc[first, "holder_type"] == "company" else "company"


@pytest.mark.parametrize("for_their_age", [1, 0])
def test_only_a_car_counted_for_its_age_may_have_another_marque(for_their_age, tmp_path):
    parts = arms_and_references()
    _change("on", "model", [0], "BMW 3ER")(parts)
    parts[0]["on"]["report"]["model_age"] = {
        "marque_groups": {"to_all_marques": 1, "to_all_marques_for_their_age": for_their_age}}
    assert (8 in failed_checks(parts, tmp_path)) == (for_their_age == 0)


@pytest.mark.parametrize("change, check", [
    (_change("off", "model", [3], "FIAT PANDA"), 1),
    (_expected_level, 2),
    (_change("on", "holder_type", slice(1, 9, 2), "company"), 3),
    (_change("on", "powertrain", [3], "bev"), 4),
    (_change("on", "powertrain", [0], "bev"), 5),
    (_change("on", "segment", slice(0, 60), "suv"), 6),
    (_swap_owners, 7),
    (_change("on", "owner_main_car", [0], False), 7),
    (_change("on", "model", [0], "BMW 3ER"), 8),
    (_another_order, 9),
], ids=["fleet of the old code", "level", "margins", "private electric", "company drive types", "sizes", "owner", "main car",
        "marque", "order"])
def test_a_broken_rule_fails_its_check(change, check, tmp_path):
    parts = arms_and_references()
    change(parts)
    assert check in failed_checks(parts, tmp_path)
