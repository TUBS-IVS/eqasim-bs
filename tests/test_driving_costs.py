"""Cost of a car kilometre from the committed table of 2025 (braunschweig.costs.driving_costs, issue #930).

The expected values are hand calculations in EUR per km: energy (price times consumption) plus the upkeep of a
car that is no company car (6.5 ct times the federal rate of the kind of car over the rate of all cars).
"""
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.costs.driving_costs import cost_per_km, read_table

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")


@pytest.fixture(scope="module")
def table():
    return read_table(DATA_PATH)


def _car(powertrain, displacement_ccm=np.nan, holder_type="private", main_charging_location="not_applicable",
         fuel_detail="", vehicle_id="1:car"):
    return {"vehicle_id": vehicle_id, "powertrain": powertrain, "displacement_ccm": displacement_ccm,
            "fuel_detail": fuel_detail, "holder_type": holder_type,
            "main_charging_location": main_charging_location}


HOME = {"main_charging_location": "home_station"}
RETAIL = {"main_charging_location": "retail"}
#: Company car whose driver pays the energy: no user of the survey has it paid.
PAID_BY_DRIVER = {"company_free_energy_users": 0.0}

CASES = [
    ("petrol 999", _car("petrol", 999), {}, {}, 0.1736),
    ("petrol 1399, consumption and upkeep classes differ", _car("petrol", 1399), {}, {}, 0.1822),
    ("petrol 1498", _car("petrol", 1498), {}, {}, 0.1996),
    ("petrol 1984", _car("petrol", 1984), {}, {}, 0.2263),
    ("petrol 2995", _car("petrol", 2995), {}, {}, 0.2673),
    ("petrol unknown size", _car("petrol"), {}, {}, 0.1972),
    ("petrol size 0 is unknown", _car("petrol", 0.0), {}, {}, 0.1972),
    ("diesel 1300 as 1400 to 1599", _car("diesel", 1300), {}, {}, 0.1527),
    ("diesel 1598", _car("diesel", 1598), {}, {}, 0.1527),
    ("diesel 1968", _car("diesel", 1968), {}, {}, 0.1799),
    ("diesel 2967", _car("diesel", 2967), {}, {}, 0.2159),
    ("diesel unknown size", _car("diesel"), {}, {}, 0.1842),
    ("gas unknown size", _car("gas"), {}, {}, 0.1569),
    ("gas 1498", _car("gas", 1498), {}, {}, 0.1613),
    ("hydrogen as petrol of unknown size", _car("hydrogen", 2995), {}, {}, 0.1972),
    ("other as petrol of unknown size", _car("other"), {}, {}, 0.1972),
    ("hybrid diesel", _car("hybrid", fuel_detail="Diesel/Elektro"), {}, {}, 0.1842),
    ("hybrid petrol", _car("hybrid", fuel_detail="Benzin/Elektro"), {}, {}, 0.1972),
    ("bev home", _car("bev", 0.0, **HOME), {}, {}, 0.1428),
    ("bev retail", _car("bev", 0.0, **RETAIL), {}, {}, 0.1771),
    ("bev unknown place", _car("bev", 0.0, main_charging_location="unknown"), {}, {}, 0.1428),
    ("bev place missing", _car("bev", 0.0, main_charging_location=np.nan), {}, {}, 0.1428),
    ("plug-in private home", _car("phev", 1498, **HOME), {}, {}, 0.1773),
    ("plug-in private retail", _car("phev", 1498, **RETAIL), {}, {}, 0.1934),
    ("plug-in company home", _car("phev", holder_type="company", **HOME), {}, PAID_BY_DRIVER, 0.1474),
    ("plug-in company retail", _car("phev", holder_type="company", **RETAIL), {}, PAID_BY_DRIVER, 0.1518),
    ("holder other pays the upkeep", _car("petrol", holder_type="other"), {}, {}, 0.1972),
    ("energy only", _car("petrol"), {"parts": "energy"}, {}, 0.1338),
    ("with loss of value", _car("petrol"), {"parts": "energy_upkeep_depreciation"}, {}, 0.2472),
    ("energy 20 % dearer", _car("petrol"), {"energy_factor": 1.2}, {}, 0.2239),
]


@pytest.mark.parametrize("car, options, changes, expected", [case[1:] for case in CASES],
                         ids=[case[0] for case in CASES])
def test_cost_of_a_kind_of_car_matches_the_hand_calculation(table, car, options, changes, expected):
    cost = cost_per_km(pd.DataFrame([car]), {**table, **changes}, 1234, **options)

    assert cost.iloc[0] == pytest.approx(expected, abs=0.0005)


def test_routing_cars_have_no_cost_and_a_frame_without_columns_counts_as_unknown(table):
    cars = pd.DataFrame([_car(""), _car(np.nan), _car("petrol")], index=[7, 3, 5])

    cost = cost_per_km(cars, table, 1234)

    assert cost.index.tolist() == [7, 3, 5]
    assert cost.isna().tolist() == [True, True, False]
    assert cost_per_km(pd.DataFrame({"vehicle_id": ["1:car"]}), table, 1234).isna().all()
    # Drive type only: no size, no holder (private), no charging place.
    bare = cost_per_km(pd.DataFrame({"vehicle_id": ["1:car", "2:car"], "powertrain": ["diesel", "bev"]}), table, 1234)
    assert bare.tolist() == pytest.approx([0.1842, 0.1428], abs=0.0005)


def test_company_cars_have_free_energy_by_a_draw_per_car_that_ignores_the_row_order(table):
    company = pd.DataFrame([_car("petrol", holder_type="company", vehicle_id=f"{i}:car") for i in range(20000)])
    private = pd.DataFrame([_car(drive, vehicle_id=f"{i}:{drive}", **(HOME if drive in ("bev", "phev") else {}))
                            for i in range(200) for drive in ("petrol", "diesel", "bev", "phev", "gas")])
    cars = pd.concat([company, private], ignore_index=True)

    cost = cost_per_km(cars, table, 1234)

    assert 0.76 <= (cost.iloc[:len(company)] == 0.0).mean() <= 0.78
    assert (cost.iloc[len(company):] > 0.0).all()
    assert cost.between(0.0, 0.5).all()
    shuffled = cars.sample(frac=1.0, random_state=1)
    pd.testing.assert_series_equal(cost_per_km(shuffled, table, 1234).sort_index(), cost)
    assert not cost_per_km(cars, table, 99).equals(cost)


def test_the_report_counts_every_fallback_against_its_primary_cars(table, caplog):
    cars = pd.DataFrame([
        _car("petrol", 1498), _car("diesel"), _car("hydrogen"), _car("hybrid", 1498), _car("petrol", holder_type=""),
        _car("bev", **HOME), _car("phev", main_charging_location=""), _car("bev", main_charging_location="unknown"),
        _car("")])
    report = {}

    with caplog.at_level(logging.WARNING, logger="braunschweig.costs.driving_costs"):
        cost_per_km(cars, table, 1234, report=report)

    assert report == {
        "cars": 9, "priced": 8, "routing_cars_without_cost": 1,
        # Of the petrol, diesel, gas and hybrid cars: the petrol 1498 and the hybrid have a size.
        "engine_size_known": 2, "engine_size_mean_of_drive_type": 2,
        "charging_place_known": 1, "charging_place_assumed_home": 2,
        "hybrid_fuel_known": 0, "hybrid_fuel_assumed_petrol": 1,
        "drive_type_priced_as_petrol": 1,
        "holder_known": 7, "holder_assumed_private": 1,
        "company_cars": 0, "company_cars_with_free_energy": 0,
    }
    # A fallback that takes most cars is a warning.
    assert "charging place" in caplog.text


@pytest.mark.parametrize("car, options, message", [
    (_car("steam"), {}, "steam"),
    (_car("bev", main_charging_location="away"), {}, "away"),
    (_car("petrol", -5), {}, "displacement_ccm"),
    (_car("petrol"), {"parts": "everything"}, "everything"),
    (_car("petrol"), {"energy_factor": 0.0}, "energy_factor"),
    (_car("petrol"), {"energy_factor": float("nan")}, "energy_factor"),
    (_car("petrol", holder_type="company", vehicle_id=None), {}, "vehicle_id"),
])
def test_an_invalid_input_raises_and_names_it(table, car, options, message):
    with pytest.raises(ValueError, match=message):
        cost_per_km(pd.DataFrame([car]), table, 1234, **options)


def test_a_table_without_a_key_raises_and_names_it(table):
    incomplete = {key: value for key, value in table.items() if key != "price_lpg_eur_per_l"}

    with pytest.raises(ValueError, match="price_lpg_eur_per_l"):
        cost_per_km(pd.DataFrame([_car("petrol")]), incomplete, 1234)
