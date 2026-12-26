"""The switch ``fleet_registered_proportions_enabled``: the ages of the household cars stay near those of the cars registered in
Germany (ADR-0299).

Its other two effects are tested with the steps they change: the limit for power classes and vehicle types in
test_fleet_variant_power.py and test_emission_assignment.py, the ages of a model series in test_fleet_model_age.py. How the
switch reaches the stages: test_fleet_household_margins.py and test_run_fleet_stage.py.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft, hsn_tsn, vehicle_emissions, vehicle_type_codes
from braunschweig.synthesis.vehicles import adac
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from braunschweig.synthesis.vehicles.age_income import AgeIncomeModel
from braunschweig.synthesis.vehicles.registered_proportions import RegisteredAges, limit_or_none, limit_shares
from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE
from tests.fleet_frames import make_fleet_cars

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
AGES, LIMIT = list(ft.AGE_BAND_LABELS), 5.0
_needs_local_types = pytest.mark.skipif(
    not all(path.exists() for path in (Path(DATA_PATH) / hsn_tsn.HSN_TSN_RELATIVE_PATH, *(DERIVED / name for name in (
        MODEL_TABLE, vehicle_emissions.TABLE, vehicle_type_codes.TABLE, adac.TABLE)))),
    reason="local-only type catalogue or KBA type tables absent")


def test_what_exceeds_the_limit_goes_to_the_rest_of_the_row():
    registered = np.array([[0.1, 0.2, 0.7], [0.1, 0.3, 0.6], [0.1, 0.2, 0.7]])
    shares = np.array([[0.6, 0.3, 0.1], [1.0, 0.0, 0.0], [0.2, 0.4, 0.4]])
    # First row: 0.6 becomes 0.2. The others share 0.8 as three to one, and the 0.6 of the first of them becomes 0.4.
    # Second row: 1 becomes 0.2. The others hold nothing and share 0.8 like the registered cars. Third row: at the limit.
    expected = np.array([[0.2, 0.4, 0.4], [0.2, 0.8 / 3, 1.6 / 3], [0.2, 0.4, 0.4]])
    assert limit_shares(shares, registered, 2.0) == pytest.approx(expected)


@pytest.mark.parametrize("limit", [0.9, math.inf, math.nan])
def test_an_unusable_limit_stops_the_run(limit):
    with pytest.raises(ValueError, match="fleet_registered_proportions_max_ratio"):
        limit_or_none(True, limit)
    assert limit_or_none(False, limit) is None


def test_ages_follow_the_survey_within_the_limit_and_add_up_to_the_kba_ages():
    cars = {("suv", "petrol"): np.array([600.0, 300, 90, 10, 0, 0, 0]),
            ("wohnmobile", "petrol"): np.array([50.0, 30, 10, 5, 3, 1, 1])}
    kba_ages = {"petrol": sum(cars.values()) / 1100}
    # The survey has only SUVs. Poor households have older ones, some of them from years without any registered SUV.
    survey = {"very_low": (10, 20, 30, 20, 10, 5, 5), "low": (30, 30, 20, 10, 5, 3, 2), "medium": (40, 30, 15, 10, 3, 1, 1),
              "high": (50, 30, 10, 7, 1, 1, 1), "very_high": (70, 20, 5, 5, 0, 0, 0)}
    effect = AgeIncomeModel._from_dataframe(pd.DataFrame(
        [("suv", status, band, share / 100, 100.0) for status, shares in survey.items() for band, share in zip(AGES, shares)],
        columns=["segment", "status", "age_band", "share", "base_weighted"]))
    statuses = pd.DataFrame(0.2, index=["suv", "wohnmobile"], columns=ft.STATUS_LABELS)
    ages = RegisteredAges(cars, kba_ages, effect, statuses, 2.0)

    drawn = {(segment, status): ages.tilt(segment, status, "petrol") * kba_ages["petrol"]
             for segment, _ in cars for status in ft.STATUS_LABELS}
    germany = sum(0.2 * cars[segment, "petrol"].sum() * shares for (segment, _), shares in drawn.items()) / 1100
    assert germany == pytest.approx(kba_ages["petrol"], abs=1e-5)
    for (segment, status), shares in drawn.items():
        registered = cars[segment, "petrol"] / cars[segment, "petrol"].sum()
        assert shares.sum() == pytest.approx(1) and (shares <= 2 * registered + 1e-9).all(), (segment, status)
    assert drawn["suv", "very_low"][0] < 0.5 < 0.7 < drawn["suv", "very_high"][0]
    # No survey cell: the ages of the registered motorhomes, not those of all petrol cars, which are SUVs here.
    assert drawn["wohnmobile", "medium"][4:].sum() > 0.03

    # Without registered ages the effect of the survey is left.
    assert ages.tilt("suv", "low", "hydrogen") == pytest.approx(effect.age_tilt("suv", "low"))
    report = ages.log_draw("[test]")
    assert (report["own_survey_cell"], report["registered_ages_of_the_segment"], report["without_registered_ages"]) == (5, 5, 1)


def test_a_draw_near_the_registered_ages():
    settings = {"household_margins": True, "euro_by_registration_year": True}
    sampler = fs.FleetSampler.from_data_path(DATA_PATH, **settings)
    report = {}
    cars, _, summary = fs.sample_fleet(make_fleet_cars(1000), DATA_PATH, random_seed=3, sampler=sampler, **settings,
                                       powertrain_first=True, max_ratio_to_registered=LIMIT, report=report)
    assert not summary["any_flagged"]
    # Every car but the few of hydrogen or an unknown drive type has registered ages, the motorhomes those of their segment.
    ages = report["ages"]
    assert ages["registered_ages_of_the_segment"] == cars.segment.eq("wohnmobile").sum() > 100
    assert ages["own_survey_cell"] + ages["registered_ages_of_the_segment"] + ages["without_registered_ages"] == len(cars)
    assert ages["without_registered_ages"] <= cars.powertrain.isin(["hydrogen", "other"]).sum() < 0.01 * len(cars)
    # Two in five of the registered diesel motorhomes are younger than five years, and one in seven of all diesel cars.
    motorhomes = cars[cars.segment.eq("wohnmobile") & cars.powertrain.eq("diesel")]
    assert motorhomes.age_band.eq("under_5").mean() > 0.25


@_needs_local_types
def test_the_committed_ages_are_those_of_the_local_vehicle_types():
    # Reads the whole type catalogue, about 20 seconds.
    from scripts.build_kba_segment_age import segment_ages

    committed = ft.load_segment_age(DATA_PATH).reset_index(drop=True)  # with one decimal
    pd.testing.assert_frame_equal(segment_ages(DATA_PATH), committed, rtol=0, atol=0.051)
