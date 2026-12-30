"""The eight checks of ``compare_district_shares.py`` on tiny synthetic arms: they pass on fleets that keep the rules, and each
broken rule fails its own check. All cars and shares are made up."""

import copy
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SPEC = importlib.util.spec_from_file_location("compare_district_shares", Path(__file__).with_name("compare_district_shares.py"))
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

HOUSEHOLDS = 200  # per district, one car each
DRIVES = {"company": ["bev"] * 4 + ["phev"] * 4 + ["petrol"] * 4 + ["diesel"] * 8,
          "private": ["bev"] * 1 + ["phev"] * 1 + ["petrol"] * 12 + ["diesel"] * 6}


def fleet():
    """Every fifth car is a company car; in each holder group the drive types repeat every 20 cars."""
    rows = []
    for number, district in enumerate(compare.DISTRICTS):
        seen = {"company": 0, "private": 0}
        for car in range(HOUSEHOLDS):
            holder = "company" if car % 5 == 0 else "private"
            household = number * HOUSEHOLDS + car
            rows.append(dict(household_id=household, owner_id=household, kreis_ags5=district, holder_type=holder, segment="suv",
                             powertrain=DRIVES[holder][seen[holder] % 20], model="VW TIGUAN", type_id="car"))
            seen[holder] += 1
    return pd.DataFrame(rows)


def parts():
    def arm(fallback=3):
        vehicles = fleet()
        return dict(vehicles=vehicles, types=pd.DataFrame({"type_id": ["car"]}), cars=vehicles.copy(), report={},
                    grid=dict(primary=100, fallback=fallback))

    arms = {name: arm() for name in compare.ARMS}
    arms["ab"]["report"] = {"grid_factor_not_applied": {city: HOUSEHOLDS for city in compare.CITIES}}
    shares = {"private_and_other": {"bev": 0.05, "phev": 0.05, "petrol": 0.6, "diesel": 0.3},
              "company": {"bev": 0.2, "phev": 0.2, "petrol": 0.2, "diesel": 0.4}}
    shares["all"] = {drive: 0.8 * shares["private_and_other"][drive] + 0.2 * shares["company"][drive] for drive in compare.DRIVES}
    own = {group: {(district, "suv"): tuple(share[drive] for drive in compare.DRIVES) for district in compare.DISTRICTS}
           for group, share in shares.items()}
    reference = {table: pd.DataFrame([shares[group]] * len(compare.DISTRICTS), index=compare.DISTRICTS)
                 for table, group in (("private", "private_and_other"), ("company", "company"), ("household", "all"))}
    home_district = pd.Series(np.repeat(compare.DISTRICTS, HOUSEHOLDS), index=np.arange(HOUSEHOLDS * len(compare.DISTRICTS)))
    return dict(arms=arms, reference_arm=arm(), again=copy.deepcopy(arms["ab"]), own=own, reference=reference,
                home_district=home_district)


def failed(found, out):
    return {row["check"] for row in compare.compare(**found, out=out).rows if not row["passed"]}


def test_fleets_that_keep_the_rules_pass_every_check(tmp_path):
    checks = compare.compare(**parts(), out=tmp_path)
    assert {row["check"] for row in checks.rows} == set(range(1, 9))
    assert [row for row in checks.rows if not row["passed"]] == []
    # 8 districts x 2 groups x 2 drive types in two arms, and 8 x 5 limits of the tables in two arms.
    assert sum(row["check"] == 2 for row in checks.rows) == 64 and sum(row["check"] == 3 for row in checks.rows) == 80
    counts = (tmp_path / "check_4_grid_factor.csv").read_text(encoding="utf-8").splitlines()
    assert counts[1] == "03101,200,200,,," and counts[3] == ",,,base,100,3"


def _change(arm, column, rows, value, frame="cars"):
    def change(found):
        found["arms"][arm][frame].loc[rows, column] = value
    return change


def _cars(district, holder):
    cars = fleet()
    return cars.index[cars.kreis_ags5.eq(district) & cars.holder_type.eq(holder) & cars.powertrain.eq("petrol")]


def _count(found):
    found["arms"]["ab"]["report"]["grid_factor_not_applied"]["03103"] -= 1


def _fallback(found):
    found["arms"]["ab"]["grid"]["fallback"] += 1


def _again(found):
    found["again"]["vehicles"].loc[0, "model"] = "FIAT PANDA"


@pytest.mark.parametrize("change, checks", [
    (_change("base", "model", [3], "FIAT PANDA", "vehicles"), {1}),
    (_change("a", "powertrain", _cars("03103", "private"), "bev"), {2, 3}),
    (_change("a", "powertrain", _cars("03101", "company")[:1], "bev"), {3}),
    (_count, {4}),
    (_fallback, {4}),
    (_change("ab", "powertrain", _cars("03102", "private")[:1], "other"), {5}),
    (_change("ab", "owner_id", [0], 99999), {6}),
    (_again, {7}),
    (_change("old_order_ab", "powertrain", _cars("03101", "private"), "phev"), {8}),
], ids=["base", "own shares", "table only", "count per city", "fallbacks", "outside the cities", "owner", "repeat", "old order"])
def test_a_broken_rule_fails_its_check(change, checks, tmp_path):
    found = parts()
    change(found)
    assert failed(found, tmp_path) == checks


def test_own_shares_against_the_tables_weight_every_district_with_its_cars_of_the_holder(tmp_path):
    found = parts()
    cars, first = found["arms"]["ab"]["cars"], compare.DISTRICTS[0]
    # The first district keeps 10 of its 40 company cars, and only there the own battery-electric share is 8 points higher.
    company = cars.index[cars.kreis_ags5.eq(first) & cars.holder_type.eq("company")]
    cars = cars.drop(company[10:])
    found["own"]["company"][first, "suv"] = (0.28, 0.2, 0.2, 0.32)
    compare.report_own_shares(compare.Checks(tmp_path), cars, found["own"], found["reference"])
    table = pd.read_csv(tmp_path / "report_own_shares_against_tables.csv").set_index(["table", "drive_type", "kreis_ags5"])
    difference = table["difference_points"]
    assert len(table) == 2 * 4 * 9
    assert difference["company", "bev", first] == pytest.approx(8)
    assert table.at[("company", "bev", "all"), "cars"] == 10 + 7 * 40
    assert difference["company", "bev", "all"] == pytest.approx(8 * 10 / 290, abs=1e-4)
    assert difference["private", "bev", "all"] == pytest.approx(0, abs=1e-9)


def test_the_counts_of_the_grid_factor_are_summed_over_the_draws():
    line = "[fleet_de][residents, {}] powertrain grid tilt: primary {}/{} (99.9%), fallback {} (0.1%)\n"
    assert compare.grid_counts(line.format("private", 90, 92, 2) + line.format("company", 9, 10, 1)) == dict(
        primary=99, fallback=3)
