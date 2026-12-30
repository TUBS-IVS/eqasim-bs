"""The switch ``fleet_registered_proportions_enabled``: the ages of the household cars stay near those of the cars registered in
Germany (ADR-0300).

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
from braunschweig.synthesis.vehicles.registered_proportions import RegisteredAges, limit_or_none, limit_shares, registered_cars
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


def test_a_segment_keeps_its_registered_ages_and_the_survey_orders_the_statuses():
    cars = {("suv", "petrol"): np.array([600.0, 300, 90, 10, 0, 0, 0]),
            ("wohnmobile", "petrol"): np.array([50.0, 30, 10, 5, 3, 1, 1])}
    kba_ages = {"petrol": sum(cars.values()) / 1100}
    # The survey has only SUVs, and older ones than the register, some of them from years without any registered SUV. Poor
    # households have the oldest.
    survey = {"very_low": (10, 20, 30, 20, 10, 5, 5), "low": (30, 30, 20, 10, 5, 3, 2), "medium": (40, 30, 15, 10, 3, 1, 1),
              "high": (50, 30, 10, 7, 1, 1, 1), "very_high": (70, 20, 5, 5, 0, 0, 0)}
    effect = AgeIncomeModel._from_dataframe(pd.DataFrame(
        [("suv", status, band, share / 100, 100.0) for status, shares in survey.items() for band, share in zip(AGES, shares)],
        columns=["segment", "status", "age_band", "share", "base_weighted"]))
    statuses = pd.DataFrame(0.2, index=["suv", "wohnmobile"], columns=ft.STATUS_LABELS)
    ages = RegisteredAges(cars, kba_ages, effect, statuses, 2.0)

    # Motorhomes have no survey cell of their own and take the effect of the status over all segments.
    for segment in ("suv", "wohnmobile"):
        registered = cars[segment, "petrol"] / cars[segment, "petrol"].sum()
        drawn = np.array([ages.tilt(segment, status, "petrol") * kba_ages["petrol"] for status in ft.STATUS_LABELS])
        assert drawn.mean(axis=0) == pytest.approx(registered, abs=1e-5), segment
        assert drawn.sum(axis=1) == pytest.approx(1) and (drawn <= 2 * registered + 1e-9).all(), segment
        assert (np.diff(drawn[:, 0]) > 0).all(), segment

    # Without registered ages the effect of the survey is left.
    assert ages.tilt("suv", "low", "hydrogen") == pytest.approx(effect.age_tilt("suv", "low"))
    report = ages.log_draw("[test]")
    assert (report["own_survey_cell"], report["effect_over_all_segments"], report["without_registered_ages"]) == (5, 5, 1)


def test_a_draw_near_the_registered_ages():
    settings = {"household_margins": True, "euro_by_registration_year": True}
    sampler = fs.FleetSampler.from_data_path(DATA_PATH, **settings)
    report = {}
    cars, _, summary = fs.sample_fleet(make_fleet_cars(1000), DATA_PATH, random_seed=3, sampler=sampler, **settings,
                                       powertrain_first=True, max_ratio_to_registered=LIMIT, report=report)
    assert not summary["any_flagged"]
    # Every car but the few of hydrogen or an unknown drive type has registered ages. The survey hardly has motorhomes.
    ages = report["ages"]
    assert ages["effect_over_all_segments"] == cars.segment.eq("wohnmobile").sum() > 100
    assert ages["own_survey_cell"] + ages["effect_over_all_segments"] + ages["without_registered_ages"] == len(cars)
    assert ages["without_registered_ages"] <= cars.powertrain.isin(["hydrogen", "other"]).sum() < 0.01 * len(cars)
    # Two in five of the registered diesel motorhomes are younger than five years, and one in seven of all diesel cars.
    motorhomes = cars[cars.segment.eq("wohnmobile") & cars.powertrain.eq("diesel")]
    assert motorhomes.age_band.eq("under_5").mean() > 0.25


def test_the_cars_without_a_segment_stay_a_group_of_vintage_cars(committed_fleet_sampler):
    """The KBA assigns 2.3 % of all cars to no segment, among them most cars of 30 years and more. Spread over the
    segments, they made every second Porsche 911 a vintage car."""
    old = {}
    for limit, keep in ((LIMIT, True), (LIMIT, False), (None, True)):  # without a limit there is no such group
        cars, _, summary = fs.sample_fleet(make_fleet_cars(2000), DATA_PATH, random_seed=5, sampler=committed_fleet_sampler,
                                           powertrain_first=True, max_ratio_to_registered=limit, keep_unassigned=keep)
        assert not summary["any_flagged"]  # neither the segments nor the drive types nor the ages of the KBA
        group = cars[cars.segment.eq(ft.UNASSIGNED_SEGMENT)]
        old[limit, keep] = cars.age_band.eq("30_plus").groupby(cars.segment.eq(ft.UNASSIGNED_SEGMENT)).mean()
        if limit is None or not keep:
            assert group.empty
            continue
        assert len(group) > 200 and set(group.model) == {ft.COLLECTIVE_ENTRY}
        assert set(group.powertrain) <= {"petrol", "diesel", "gas", "other"}  # hardly any type of an electrified car is known
    assert old[LIMIT, True][True] > 0.6
    assert old[LIMIT, True][False] < 0.7 * min(old[LIMIT, False][False], old[None, True][False])


def test_the_old_cars_of_the_kba_go_to_the_segments_only_without_the_group(committed_fleet_sampler):
    kba_ages = committed_fleet_sampler.age_given_powertrain
    with_group, without = (registered_cars(DATA_PATH, kba_ages, unassigned) for unassigned in (True, False))
    assert with_group.keys() - without.keys() == {(ft.UNASSIGNED_SEGMENT, drive) for drive in ("petrol", "diesel", "gas")}
    for cars in (with_group, without):
        petrol = sum(ages for (_, drive), ages in cars.items() if drive == "petrol")
        assert petrol / petrol.sum() == pytest.approx(kba_ages["petrol"], abs=1e-5)
    old = [cars["mittelklasse", "petrol"][-1] / cars["mittelklasse", "petrol"].sum() for cars in (with_group, without)]
    assert old[1] > 2 * old[0]


@_needs_local_types
def test_the_committed_ages_are_those_of_the_local_vehicle_types():
    # Reads the whole type catalogue, about 20 seconds.
    from scripts.build_kba_segment_age import segment_ages

    committed = ft.load_segment_age(DATA_PATH).reset_index(drop=True)  # with one decimal
    pd.testing.assert_frame_equal(segment_ages(DATA_PATH), committed, rtol=0, atol=0.051)
