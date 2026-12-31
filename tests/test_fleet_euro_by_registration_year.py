"""The switch ``fleet_euro_by_registration_year_enabled``: the Euro class and the part of Euro 6 follow the years in which a
car was registered (ADR-0299).

The expected values are the counts of the committed KBA tables and the years of
:data:`braunschweig.synthesis.vehicles.euro_phase_in.PHASE_IN`. The register is that of the end of 2024.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles import emission_evidence
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from tests.fleet_frames import make_fleet_cars

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
ON = {"household_margins": True, "euro_by_registration_year": True}
AGES, CLASSES, PARTS = list(ft.AGE_BAND_LABELS), list(ft.EURO_CLASS_LABELS), list(ft.EURO6_SUBSTAGE_LABELS)


@pytest.fixture(scope="module")
def sampler():
    return fs.FleetSampler.from_data_path(DATA_PATH, **ON)


@pytest.mark.parametrize("fuel", ["petrol", "diesel"])
def test_the_ages_and_the_euro_classes_of_the_kba_are_both_met(sampler, fuel):
    ages = ft.load_age_fuel(DATA_PATH).set_index(["fuel", "age_band"]).pkw_count.loc[fuel].reindex(AGES)
    euro = ft.load_kreis_euro(DATA_PATH, household=True).set_index(["teil", "kreis_ags5"])[CLASSES + PARTS]
    counts = euro.loc["diesel"] if fuel == "diesel" else euro.loc["all"] - euro.loc["diesel"]
    for kreis in ft.ZGB_KREISE_AGS5:
        joint = sampler.age_euro_joint_kreis[kreis, fuel]
        of_euro6 = joint[:, CLASSES.index("euro6")] @ sampler.euro_by_registration_year.parts_of_euro6(kreis, fuel)
        for fitted, counted in ((joint.sum(axis=1), ages), (joint.sum(axis=0), counts.loc[kreis, CLASSES]),
                                (of_euro6 / of_euro6.sum(), counts.loc[kreis, PARTS])):
            assert fitted == pytest.approx((counted / counted.sum()).to_numpy(), abs=1e-8), kreis


def test_a_car_has_a_class_of_its_registration_years(sampler):
    cars, _, summary = fs.sample_fleet(make_fleet_cars(500), DATA_PATH, random_seed=3, sampler=sampler, **ON)
    assert not summary["any_flagged"]
    cars = cars[cars.powertrain.isin(["petrol", "diesel"])]
    share = pd.crosstab(cars.age_band, emission_evidence.labels(cars), normalize="index")
    # 2020 to 2024: Euro 5 ended in 2015, and since 2021 every new car is Euro 6d.
    assert share.loc["under_5", "euro6d"] > 0.5 and share.loc["under_5", CLASSES[:5]].sum() < 0.01
    # 2010 to 2014: Euro 6 began in 2012, its later parts in 2017 and 2018.
    assert share.loc["10_to_14", "euro6ab"] > 0.02 and share.loc["10_to_14", ["euro6dtemp", "euro6d"]].sum() < 0.001
    # 2005 to 2009: before the first Euro 6.
    assert share.loc["15_to_19", PARTS].sum() < 0.01


def test_the_expected_parts_of_euro_6_follow_the_age(sampler):
    # One petrol car that the household's income makes 10 to 14 years old: its Euro 6 can only be the first part.
    only_petrol = np.eye(len(fs.POWERTRAINS))[0]
    expected = fs._effective_expected(
        [only_petrol], [np.ones(len(fs.POWERTRAINS))], [sampler.age_euro_joint_kreis["03101", "petrol"]],
        [np.eye(len(AGES))[AGES.index("10_to_14")]], fs.POWERTRAINS, AGES, CLASSES, ["petrol"], sampler.euro6_substage,
        ["03101"], sampler.euro_by_registration_year)
    parts = expected["euro6_substage"]
    assert parts["euro6ab"] == pytest.approx(expected["euro_class"]["euro6"], abs=1e-3)
    assert parts["euro6ab"] > 0.02
