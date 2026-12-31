"""The checks of ``compare_car_matching.py`` on tiny synthetic arms: they pass on arms that keep the rules, and each break
that could pass silently fails its check. All persons, cars and numbers are made up."""

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SPEC = importlib.util.spec_from_file_location("compare_car_matching", Path(__file__).with_name("compare_car_matching.py"))
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

HOUSEHOLDS = 200
PLACE_COLUMNS = ["household_id", "car_slot", "owner_id", "vehicle_id", "mode", "holder_type"]


def residents() -> dict:
    """One car per household, in two strata. Households 0 to 99 live in one-family houses and have four persons; battery-electric
    cars and vans are twice as frequent there as among the others. ``tsn`` is a car column with a missing value."""
    first = np.arange(HOUSEHOLDS) < HOUSEHOLDS // 2
    number = np.arange(HOUSEHOLDS)
    bev = np.where(first, number % 5 == 0, number % 10 == 0)
    van = np.where(first, number % 4 == 1, number % 8 == 1)
    vehicles = pd.DataFrame({
        "household_id": number, "owner_id": number, "vehicle_id": [f"{i}:car:0" for i in number], "mode": "car",
        "holder_type": "private", "type_id": "car", "powertrain": np.where(bev, "bev", "petrol"),
        "segment": np.where(van, "utilities", "kompaktklasse"), "age": number % 20,
        "tsn": np.where(number % 7 == 0, None, "AAA")})
    places = pd.DataFrame({
        "household_id": number, "car_slot": 0, "stratum": number % 2, "house": np.where(first, "one_two_family", "multi_family"),
        "persons": np.where(first, "4_plus", "1"), "cars": "1", "day": "none", "day_km": 0.0, "without_day": False})
    report = {"car_matching": {
        "owners": {"changed_owners": 0}, "exchange": {"moved_share": 0.0, "accepted_last_round": 0.0, "alone_in_stratum": 0},
        "strata": 2, "motorhomes_left_out": 0, "day_of_the_main_car": {"without_a_distance": 0},
        "person_days": {"persons_without_distance": 0}, "cars_by_house": {"unknown": 0}}}
    check = {"strata": 2, "cars_before": HOUSEHOLDS, "cars_after": HOUSEHOLDS, "strata_that_differ": 0,
             "place_columns": PLACE_COLUMNS, "parking_columns": []}
    arms = {}
    for name in compare.ARMS:
        arms[name] = dict(vehicles=vehicles.copy(), types=pd.DataFrame({"type_id": ["car"]}),
                          report=report if name in compare.SWITCHED_ARMS else {}, meta={"requested_stages": ["persons"]})
        if name in compare.SWITCHED_ARMS:
            arms[name].update(places=places.copy(), exchange_check=dict(check))
    return arms


def commuters() -> dict:
    """40 private and 40 company cars, all diesels but for half of the private ones without the exchange; 10 of no holder in MiD."""
    vehicles = pd.DataFrame({"owner_id": np.arange(90), "holder_type": ["private", "company"] * 40 + ["other"] * 10,
                             "powertrain": "diesel", "type_id": "car"})
    without = vehicles.assign(powertrain=np.where(vehicles.owner_id.lt(80) & vehicles.owner_id.mod(4).eq(0), "petrol", "diesel"))
    return {name: dict(vehicles=(vehicles if name == "on" else without).copy(), types=pd.DataFrame({"type_id": ["car"]}), report={},
                       meta={"requested_stages": [], "generator_after": "1"}) for name in compare.COMMUTER_ARMS}


ARCHIVE = {"diesel_to_petrol": 1.5, "bev_to_petrol": 1.4, "new_to_old": 2.2, "household_car_km_share": 0.92}
SRV = {"exchange": 1.8}
MID = {"drive_shares_by_day_km_class": {"50_to_100": {"diesel": 0.4}, "150_plus": {"diesel": 0.5}},
       "diesel_by_holder_and_day_km_class": {
           "private": {"50_to_100": {"diesel_share": 0.38, "households": 2070}, "150_plus": {"diesel_share": 0.52, "households": 220}},
           "company": {"50_to_100": {"diesel_share": 0.43, "households": 330}, "150_plus": {"diesel_share": 0.55, "households": 90}}}}


def failed_checks(arms: dict, others: dict, out: Path, archive=ARCHIVE, srv=SRV) -> set:
    # Eight company cars come from far away: too few for a row.
    agents = pd.DataFrame({"person_id": np.arange(90), "commute_km": np.where(np.isin(np.arange(90), range(1, 17, 2)), 90.0, 30.0)})
    checks = compare.compare(arms, others, agents, archive, srv, MID, out)
    return {row["check"] for row in checks.rows if not row["passed"]}


def test_arms_that_keep_the_rules_pass_all_checks(tmp_path):
    assert failed_checks(residents(), commuters(), tmp_path) == set()
    assert {path.name for path in tmp_path.glob("check_*.csv")} == {f"check_{number}.csv" for number in range(1, 9)}
    drives = pd.read_csv(tmp_path / "report_commuter_drive_types_by_way.csv")
    assert drives.loc[drives.arm.eq("on"), ["day_km_class", "drive", "share_pct", "mid_share_pct"]].values.tolist() == [
        ["50_to_100", "diesel", 100, 40]]
    by_holder = pd.read_csv(tmp_path / "report_commuter_diesel_by_holder.csv")
    assert by_holder.to_dict("records") == [
        dict(holder_type="private", day_km_class="50_to_100", model_cars=40, diesel_pct_off=50, diesel_pct_on=100,
             mid_diesel_pct=38, mid_households=2070),
        dict(holder_type="company", day_km_class="50_to_100", model_cars=32, diesel_pct_off=100, diesel_pct_on=100,
             mid_diesel_pct=43, mid_households=330)]


def mixed_car_column(arms, others):
    """Two cars of different strata swap their type code, so both strata hold another multiset of cars."""
    cars = arms["on"]["vehicles"]
    cars.loc[[1, 2], "tsn"] = ["BBB", "CCC"]


def changed_holder(arms, others):
    arms["on"]["vehicles"].loc[3, "holder_type"] = "company"


def lost_car(arms, others):
    for name in compare.SWITCHED_ARMS:
        arms[name]["vehicles"] = arms[name]["vehicles"].drop(index=150)


def changed_commuter_holder(arms, others):
    others["on"]["vehicles"].loc[1, "holder_type"] = "private"


def off_differs(arms, others):
    arms["off"]["vehicles"].loc[0, "age"] = 99


@pytest.mark.parametrize("broken, check", [(mixed_car_column, 2), (changed_holder, 2), (lost_car, 2),
                                           (changed_commuter_holder, 8), (off_differs, 1)])
def test_a_broken_rule_fails_its_check(tmp_path, broken, check):
    arms, others = residents(), commuters()
    broken(arms, others)
    assert check in failed_checks(arms, others, tmp_path)


def test_the_comparison_per_stratum_sees_a_car_that_changed_its_stratum_and_takes_missing_as_equal():
    cars = pd.DataFrame({"powertrain": ["bev", "petrol", "bev", "petrol"], "tsn": [None, np.nan, "A", "B"]})
    strata = np.array([0, 0, 1, 1])
    same = compare.same_cars_per_stratum(cars, strata, cars.iloc[[1, 0, 2, 3]], strata, ["powertrain", "tsn"])
    assert same["strata_that_differ"] == 0
    across = compare.same_cars_per_stratum(cars, strata, cars.iloc[[2, 1, 0, 3]], strata, ["powertrain", "tsn"])
    assert across["strata_that_differ"] == 2
