"""The exchange of finished cars between comparable households (#929): the odds it reaches, what it leaves alone, its classes."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.fleet_tables import SEGMENT_LABELS
from braunschweig.synthesis.vehicles import car_matching as cm

NUMBER_OF_CARS = 40_000


def _cars(drive):
    return pd.DataFrame({"drive": drive, "age": "5_9", "size": "compact"})


def _traits(day, house="multi_family"):
    return pd.DataFrame({"day": day, "house": house, "persons": "2", "cars": "1"})


def _diesel_factor(trait, trait_class, factor):
    """Log factors that know one thing only: diesel is ``factor`` times as likely for one class of one trait."""
    log = np.zeros((len(cm.DRIVES), len(cm.TRAIT_CLASSES[trait])))
    log[cm.DRIVES.index("diesel"), cm.TRAIT_CLASSES[trait].index(trait_class)] = np.log(factor)
    return {("drive", trait): log}


def _odds_ratio(car, place):
    return (car & place).sum() * (~car & ~place).sum() / ((car & ~place).sum() * (~car & place).sum())


@pytest.fixture(scope="module")
def crossed():
    """One stratum: half of the cars are diesel, half of the places far from home and half of them a house, all independent."""
    row = np.arange(NUMBER_OF_CARS)
    cars = _cars(np.where(row % 2 == 0, "diesel", "petrol"))
    traits = _traits(np.where(row // 2 % 2 == 0, "home_more", "none"),
                     np.where(row // 4 % 2 == 0, "one_two_family", "multi_family"))
    return cars, traits, np.zeros(NUMBER_OF_CARS, dtype=int)


def test_the_exchange_reaches_the_odds_of_the_factors(crossed):
    cars, traits, strata = crossed
    factors = cm.Factors(_diesel_factor("day", "home_more", 3.0), strength=1.0)
    place, _ = cm.exchange(cars, traits, strata, factors, np.random.default_rng(1))
    diesel = cars.drive.to_numpy()[place] == "diesel"
    assert 2.7 < _odds_ratio(diesel, traits.day.to_numpy() == "home_more") < 3.3


def test_the_strength_acts_on_the_day_distance_only(crossed):
    cars, traits, strata = crossed
    log = _diesel_factor("day", "home_more", 3.0) | _diesel_factor("house", "one_two_family", 3.0)
    place, _ = cm.exchange(cars, traits, strata, cm.Factors(log, strength=2.0), np.random.default_rng(1))
    diesel = cars.drive.to_numpy()[place] == "diesel"
    far, house = traits.day.to_numpy() == "home_more", traits.house.to_numpy() == "one_two_family"
    # The odds of one trait hold within the classes of the other one.
    for other in (house, ~house):
        assert 8.1 < _odds_ratio(diesel[other], far[other]) < 9.9
    for other in (far, ~far):
        assert 2.7 < _odds_ratio(diesel[other], house[other]) < 3.3


def test_no_car_leaves_its_stratum_and_none_is_lost():
    rng = np.random.default_rng(5)
    number = 3_000
    strata = rng.integers(-5, 1_500, number) * 1_000_003
    cars = pd.DataFrame({name: rng.choice(classes, number) for name, classes in cm.CAR_CLASSES.items()})
    traits = pd.DataFrame({name: rng.choice(classes, number) for name, classes in cm.TRAIT_CLASSES.items()})
    log = {(car, trait): rng.normal(size=(len(car_classes), len(trait_classes)))
           for car, car_classes in cm.CAR_CLASSES.items() for trait, trait_classes in cm.TRAIT_CLASSES.items()}
    factors = cm.Factors(log, strength=1.6)

    place, report = cm.exchange(cars, traits, strata, factors, np.random.default_rng(2))

    assert np.array_equal(np.sort(place), np.arange(number))
    assert np.array_equal(strata[place], strata)
    alone = ~pd.Series(strata).duplicated(keep=False).to_numpy()
    assert 0 < alone.sum() < number
    assert report["cars"] == number and report["alone_in_stratum"] == alone.sum()
    assert report["moved_share"] == pytest.approx((place != np.arange(number)).mean()) and report["moved_share"] > 0.3
    assert 0 < report["accepted_last_round"] < 1
    json.dumps(report, allow_nan=False)
    again, _ = cm.exchange(cars, traits, strata, factors, np.random.default_rng(2))
    assert np.array_equal(place, again)


def test_small_strata_are_paired_wherever_they_start():
    """Strata of one, two and three cars in turn: the only diesel of each reaches the one place that asks for it.

    A pairing over the borders of the strata would never pair some of the twos, and a fixed car left out of the threes
    would keep its place.
    """
    sizes = np.tile([1, 2, 3], 200)
    strata = np.repeat(np.arange(len(sizes)), sizes)
    first = ~pd.Series(strata).duplicated().to_numpy()
    last = ~pd.Series(strata).duplicated(keep="last").to_numpy()
    factors = cm.Factors(_diesel_factor("day", "home_more", 1e9), strength=1.0)
    place, report = cm.exchange(_cars(np.where(first, "diesel", "petrol")), _traits(np.where(last, "home_more", "none")),
                                strata, factors, np.random.default_rng(3))
    assert np.array_equal(first[place], last)
    assert report["alone_in_stratum"] == 200


@pytest.mark.parametrize("strata", [np.zeros(0, dtype=int), np.arange(3)])
def test_nothing_moves_without_a_pair(strata):
    cars, traits = _cars(["diesel"] * len(strata)), _traits(["none"] * len(strata))
    place, report = cm.exchange(cars, traits, strata, cm.Factors({}, 1.0), np.random.default_rng(1))
    assert np.array_equal(place, np.arange(len(strata)))
    assert report == {"cars": len(strata), "moved_share": 0.0, "accepted_last_round": 0.0, "alone_in_stratum": len(strata)}


def test_the_bounds_of_the_day_classes():
    day_km = np.array([0.0, 0.1, 10.0, 10.1, 25.0, 25.1, 50.0, 50.1, 100.0, 100.1])
    classes = ["10", "10", "25", "25", "50", "50", "100", "100", "more"]
    assert cm.day_codes(day_km, np.zeros(10, dtype=bool)).tolist() == ["none"] + [f"home_{c}" for c in classes]
    assert cm.day_codes(day_km, np.ones(10, dtype=bool)).tolist() == ["none"] + [f"work_{c}" for c in classes]


def test_the_classes_of_the_cars():
    cars = pd.DataFrame([
        ("petrol", 0, "minis", "petrol", "0_4", "small"), ("gas", 4, "kleinwagen", "petrol", "0_4", "small"),
        ("other", 5, "kompaktklasse", "petrol", "5_9", "compact"), ("hydrogen", 9, "sportwagen", "petrol", "5_9", "compact"),
        ("diesel", 10, "mini_vans", "diesel", "10_14", "van"), ("hybrid", 14, "grossraum_vans", "hybrid", "10_14", "van"),
        ("phev", 15, "utilities", "phev", "15_19", "van"), ("bev", 19, "suv", "bev", "15_19", "larger"),
        ("diesel", 20, "sonstige", "diesel", "20_plus", "larger"), ("petrol", 90, "mittelklasse", "petrol", "20_plus", "larger"),
    ], columns=["powertrain", "age", "segment", "to_drive", "to_age", "to_size"], index=range(7, 17))
    expected = cars[["to_drive", "to_age", "to_size"]].set_axis(["drive", "age", "size"], axis=1)
    pd.testing.assert_frame_equal(cm.car_codes(cars), expected, check_dtype=False)
    assert set(cm.SIZE_OF_SEGMENT) == set(SEGMENT_LABELS)


@pytest.mark.parametrize("column, value", [("powertrain", "steam"), ("segment", "lorry"), ("segment", None), ("age", np.nan),
                                           ("age", -1)])
def test_an_unknown_car_is_refused_by_column_and_value(column, value):
    car = {"powertrain": "petrol", "age": 3, "segment": "suv"} | {column: value}
    with pytest.raises(ValueError, match=f"'{column}'.*{value}"):
        cm.car_codes(pd.DataFrame([car]))


@pytest.mark.parametrize("day_km, works, message", [
    ([np.nan], [True], "day_km.*nan"), ([-1.0], [True], "day_km.*-1"), ([1.0], [np.nan], "works"),
    ([1.0, 2.0], [True], "works")])
def test_an_unusable_day_is_refused(day_km, works, message):
    with pytest.raises(ValueError, match=message):
        cm.day_codes(np.array(day_km), np.array(works))


def test_the_exchange_refuses_what_it_cannot_score():
    cars, traits, strata = _cars(["diesel", "petrol"]), _traits(["none", "home_10"]), np.zeros(2, int)
    factors, rng = cm.Factors({}, 1.0), np.random.default_rng(1)
    for bad_cars, bad_traits, bad_strata, message in (
            (cars.assign(size=["van", "tank"]), traits, strata, "'size'.*tank"),
            (cars, traits.assign(house=["unknown", None]), strata, "'house'.*None"),
            (cars, traits.drop(columns="persons"), strata, "'persons'"),
            (cars, traits, np.zeros(3, int), "3 strata"),
            (cars, traits, np.array([1.0, np.nan]), "integer")):
        with pytest.raises(ValueError, match=message):
            cm.exchange(bad_cars, bad_traits, bad_strata, factors, rng)
    with pytest.raises(ValueError, match="rounds"):
        cm.exchange(cars, traits, strata, factors, rng, rounds=0)


@pytest.mark.parametrize("log, strength, message", [
    ({("drive", "income"): np.zeros((5, 3))}, 1.0, "income"),
    ({("drive", "house"): np.zeros((3, 5))}, 1.0, "drive.*house.*shape"),
    ({("size", "cars"): np.full((4, 3), -np.inf)}, 1.0, "size.*cars.*finite"),
    ({}, np.nan, "strength")])
def test_a_malformed_factor_table_is_refused(log, strength, message):
    with pytest.raises(ValueError, match=message):
        cm.Factors(log, strength)
