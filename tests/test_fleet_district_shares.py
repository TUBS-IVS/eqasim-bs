"""The switch ``fleet_district_shares_after_place_factors_enabled``: a district keeps its own drive types (#913).

Regression tests of the defect behind it. The factors of municipality and grid cell multiply the electric shares of a home,
which are then scaled to 1 again. Where the cells of a municipality differ much, this scaling takes more from the homes with
a high factor than the others gain. The rake of the draw aimed at the mean of these shares, so the district lost electric cars.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from tests.fleet_frames import make_fleet_cars

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
ELECTRIC = ["bev", "phev"]
#: Grid factors of the two kinds of homes, and how many of 22 cars stand at the first kind: their mean over the cars is 1.
HIGH, LOW, HIGH_OF_22 = 2.7, 0.5, 5
MEAN_SHARE = 0.1


@pytest.fixture(scope="module")
def sampler():
    """Company cars, which are electric more often than the others, so that the loss is well above the noise of a draw."""
    return fs.FleetSampler.from_data_path(DATA_PATH, household_margins=True, holder="company")


def _cars(district, municipality, n_cars):
    cars = make_fleet_cars(n_cars, kreise=[district]).assign(gemeinde=municipality, gemeinde_grid_mean=MEAN_SHARE)
    return cars.assign(grid_ev_share=np.where(cars.index % 22 < HIGH_OF_22, HIGH, LOW) * MEAN_SHARE)


def _draw(sampler, cars, monkeypatch, **settings):
    """Cars, electric share the rake of the one district had to reach, and the district's own share over the same segments."""
    targets, rake = [], fs._powertrain_rake_factors
    monkeypatch.setattr(fs, "_powertrain_rake_factors",
                        lambda pmfs, target, *args, **kwargs: targets.append(target) or rake(pmfs, target, *args, **kwargs))
    drawn, _, summary = fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=sampler, household_margins=True,
                                        holder="company", **{"powertrain_first": True, **settings})
    monkeypatch.undo()
    (target,), (district,) = targets, cars.kreis_ags5.unique()
    own = sum(share * _electric(sampler.powertrain_model.powertrain_probabilities(segment, district, None))
              for segment, share in summary["dimensions"]["segment"]["expected"].items())
    return drawn, sum(target[name] for name in ELECTRIC), own


def _electric(shares):
    return sum(shares[fs.POWERTRAINS.index(name)] for name in ELECTRIC)


def test_the_grid_factor_moves_electric_cars_inside_the_district_only(sampler, monkeypatch):
    cars = _cars("03103", "Wolfsburg", 22 * 250)  # about 5 s per draw: the loss has to be 4 times the noise
    high = cars.grid_ev_share.gt(MEAN_SHARE)
    noise = 4 * np.sqrt(0.2 * 0.8 / len(cars))

    drawn, target, own = _draw(sampler, cars, monkeypatch)
    lost = own - drawn.powertrain.isin(ELECTRIC).mean()
    assert own - target > noise and lost > noise, "the defect is not reproduced"

    drawn, target, own = _draw(sampler, cars, monkeypatch, district_shares_after_place_factors=True)
    electric = drawn.powertrain.isin(ELECTRIC)
    assert target == pytest.approx(own, abs=1e-9)
    assert electric.mean() == pytest.approx(own, abs=noise)
    assert electric[high].mean() > 2.5 * electric[~high].mean()


def test_the_factor_of_the_municipality_does_not_move_the_district_either(sampler, monkeypatch):
    # The town of Gifhorn has fewer electric private cars than its district.
    cars = _cars("03151", "Gifhorn", 44).drop(columns=["grid_ev_share", "gemeinde_grid_mean"])
    _, target, own = _draw(sampler, cars, monkeypatch)
    assert target < 0.95 * own
    _, target, own = _draw(sampler, cars, monkeypatch, district_shares_after_place_factors=True)
    assert target == pytest.approx(own, abs=1e-9)


def test_without_place_factors_the_argument_changes_nothing(sampler):
    cars = make_fleet_cars(100, kreise=["03103", "03151"])
    with_argument, without = (
        fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=sampler, household_margins=True, holder="company",
                        powertrain_first=True, **settings)[0]
        for settings in ({"district_shares_after_place_factors": True}, {}))
    pd.testing.assert_frame_equal(with_argument, without)


def test_the_argument_has_no_effect_with_the_series_drawn_first(sampler, caplog):
    cars = _cars("03103", "Wolfsburg", 44)
    settings = dict(random_seed=1, sampler=sampler, household_margins=True, holder="company")
    without = fs.sample_fleet(cars, DATA_PATH, **settings)[0]
    assert not caplog.records or "district_shares_after_place_factors" not in caplog.text
    caplog.clear()
    with caplog.at_level("INFO"):
        with_argument = fs.sample_fleet(cars, DATA_PATH, district_shares_after_place_factors=True, **settings)[0]
    pd.testing.assert_frame_equal(with_argument, without)
    assert caplog.text.count("district_shares_after_place_factors") == 1
