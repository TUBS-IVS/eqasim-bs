"""The switch ``fleet_powertrain_first_enabled``: the drive type of a car is drawn before its model series (ADR-0291).

Regression tests of the defect behind it. The series came first, from the national stock, which knows no place. A
series that exists only as a battery-electric car then fixed the drive type, so these series had the same share of the
cars everywhere, and differences between districts, municipalities and incomes arrived only in part.
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FeasibleFuels
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain
from tests.fleet_frames import make_fleet_cars

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
INDEX = {name: i for i, name in enumerate(fs.POWERTRAINS)}
COUNTED = ["petrol", "diesel", "hybrid", "phev", "bev"]  # drive types the KBA counts per model series

# Battery-electric share each place asks for. The last one lies below the national share of the electric-only series.
ASKED = {("03151", "MANY"): 0.40, ("03151", "FEW"): 0.10, ("03102", "HARDLY ANY"): 0.005}
CARS_PER_PLACE = 1000


@pytest.fixture(scope="module")
def drawn(committed_fleet_sampler):
    """The same cars drawn in both orders (about 3 s each: the smallest share needs 1000 cars per place)."""
    sampler = copy.copy(committed_fleet_sampler)
    sampler.powertrain_model = copy.copy(sampler.powertrain_model)

    def shares_of_the_place(_segment, kreis, gemeinde, **_grid):
        pmf, bev = np.zeros(len(fs.POWERTRAINS)), ASKED[kreis, gemeinde]
        pmf[INDEX["petrol"]], pmf[INDEX["diesel"]], pmf[INDEX["bev"]] = 0.7 * (1 - bev), 0.3 * (1 - bev), bev
        return pmf

    sampler.powertrain_model.powertrain_probabilities = shares_of_the_place
    cars = pd.concat([make_fleet_cars(CARS_PER_PLACE, kreise=[kreis]).assign(gemeinde=gemeinde)
                      for kreis, gemeinde in ASKED], ignore_index=True)
    return {first: fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=sampler, powertrain_first=first,
                                   ev_income_tilt=False, gemeinde_bev_composition_tilt=False)[0]
            for first in (True, False)}


def _share(cars, rows):
    return {place: rows[(cars.kreis_ags5 == place[0]) & (cars.gemeinde == place[1])].mean() for place in ASKED}


def _standard_error(share):
    return np.sqrt(share * (1 - share) / CARS_PER_PLACE)


def test_every_place_gets_the_electric_share_it_asks_for(drawn):
    realised = {first: _share(cars, cars.powertrain.eq("bev")) for first, cars in drawn.items()}
    for place, share in ASKED.items():
        assert abs(realised[True][place] - share) < 4 * _standard_error(share), place
    # The order before cannot get below the electric-only series, whatever the place asks for.
    lowest = min(ASKED, key=ASKED.get)
    assert realised[False][lowest] - ASKED[lowest] > 4 * _standard_error(ASKED[lowest])


def test_electric_only_series_are_as_frequent_as_the_place_is_electric(drawn):
    fuel = ft.load_model_fuel(DATA_PATH)
    electric_only = set(fuel.model[fuel.bev_share == 1.0])
    many, few, hardly_any = _share(drawn[True], drawn[True].model.isin(electric_only)).values()
    assert many > 2.5 * few and few > 5 * hardly_any  # asked for: 4 and 20 times as many
    many, few, hardly_any = _share(drawn[False], drawn[False].model.isin(electric_only)).values()
    assert max(many, few, hardly_any) < 2 * min(many, few, hardly_any)  # the order before: the same everywhere


def test_petrol_and_diesel_stay_typical_of_the_segment(drawn):
    # The shares of the place split petrol and diesel alike in every segment (0.7 to 0.3 here). In the national stock
    # diesel is 6 % of the petrol and diesel cars among superminis and 76 % among utilities.
    cars = drawn[True][drawn[True].powertrain.isin(["petrol", "diesel"])]
    diesel = cars.powertrain.eq("diesel").groupby(cars.segment).mean()
    assert diesel["kleinwagen"] < 0.15 and diesel["utilities"] > 0.6
    assert abs(cars.powertrain.eq("diesel").mean() - 0.3) < 4 * np.sqrt(0.3 * 0.7 / len(cars))


def _asked_and_given(sampler, cars, **settings):
    """Mean drive type shares of a new draw, before its last random step: what the places ask for in the segments drawn,
    and what the cars were drawn from after the rake of their district."""
    drawn, _, summary = fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=sampler, powertrain_first=True, **settings)
    place = copy.copy(sampler.powertrain_model)
    place.gemeinde_bev_composition_tilt = False
    asked = np.mean([place.powertrain_probabilities(*car) for car in zip(drawn.segment, drawn.kreis_ags5, drawn.gemeinde)],
                    axis=0)
    given = summary["dimensions"]["powertrain"]["expected"]
    return drawn, dict(zip(fs.POWERTRAINS, asked)), given


def test_the_rake_leaves_every_drive_type_at_the_level_its_places_ask_for(committed_fleet_sampler):
    # Rich households in a municipality with few plug-in hybrids among its electric cars: neither the income factor nor
    # this mix may move the level of the district. Nor may the segments: no mini is a plug-in hybrid, and a rake that
    # counts a car as a mini with the shares of its own segment makes up for plug-in hybrids that nobody lost.
    cars = make_fleet_cars(1000, kreise=["03153"]).assign(economic_status="very_high", gemeinde="Seesen")
    _, asked, given = _asked_and_given(committed_fleet_sampler, cars)
    for name, share in asked.items():
        # Standard error from the segments drawn here: 0.8 points for petrol and diesel, 0.01 points for the others.
        assert given[name] == pytest.approx(share, abs=0.032 if name in ("petrol", "diesel") else 0.0005), name


def test_the_rake_counts_the_cars_of_every_home(committed_fleet_sampler):
    # One municipality: 180 cars of poor households in a grid cell with 5 % battery-electric cars, 20 of rich ones in a
    # cell with 50 %. Half of the segments drawn are "sonstige" and drawn again, so the 90 % of that segment count nowhere.
    sampler = copy.copy(committed_fleet_sampler)
    sampler.powertrain_model, sampler.segment_model = copy.copy(sampler.powertrain_model), copy.copy(sampler.segment_model)
    chances = np.where(np.isin(sampler.segment_model.segments, ["suv", "sonstige"]), 0.5, 0.0)

    def shares_of_the_cell(segment, _kreis, _gemeinde, grid_ev_share, **_grid):
        pmf, bev = np.zeros(len(fs.POWERTRAINS)), 0.9 if segment == "sonstige" else grid_ev_share
        pmf[[INDEX["petrol"], INDEX["bev"]]] = 1 - bev, bev
        return pmf

    sampler.powertrain_model.powertrain_probabilities = shares_of_the_cell
    sampler.segment_model.segment_probabilities = lambda *_household: chances.copy()
    cars = make_fleet_cars(200, kreise=["03151"]).assign(gemeinde="Gifhorn", gemeinde_grid_mean=0.095)
    poor = cars.index < 180
    cars = cars.assign(economic_status=np.where(poor, "very_low", "very_high"), grid_ev_share=np.where(poor, 0.05, 0.5))
    summary = fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=sampler, powertrain_first=True)[2]
    # 0.9 * 5 % + 0.1 * 50 %, without noise: no share depends on the segment a car keeps.
    assert summary["dimensions"]["powertrain"]["expected"]["bev"] == pytest.approx(0.095, abs=1e-6)


def test_a_district_with_one_car_keeps_the_shares_of_the_segment(committed_fleet_sampler):
    # In-commuters come from many districts with a few cars each. Here 300 districts with one car, a supermini in four
    # of five cases and else a utility. 5 % of the superminis and 35 % of the utilities are to be battery-electric, and
    # 30 % of the others diesel.
    sampler = copy.copy(committed_fleet_sampler)
    sampler.powertrain_model, sampler.segment_model = copy.copy(sampler.powertrain_model), copy.copy(sampler.segment_model)
    electric, chances = {"kleinwagen": 0.05, "utilities": 0.35}, np.zeros(len(sampler.segment_model.segments))
    chances[[sampler.segment_model.segments.index(name) for name in electric]] = 0.8, 0.2

    def shares_of_the_segment(segment, *_place, **_grid):
        pmf, bev = np.zeros(len(fs.POWERTRAINS)), electric.get(segment, 0.0)
        pmf[[INDEX["petrol"], INDEX["diesel"], INDEX["bev"]]] = 0.7 * (1 - bev), 0.3 * (1 - bev), bev
        return pmf

    sampler.powertrain_model.powertrain_probabilities = shares_of_the_segment
    sampler.segment_model.segment_probabilities = lambda *_household: chances.copy()
    cars = make_fleet_cars(1, kreise=[f"{district:05d}" for district in range(300)])
    cars, asked, given = _asked_and_given(sampler, cars, ev_income_tilt=False, gemeinde_bev_composition_tilt=False)
    # A rake over the drawn segments gives every supermini and every utility the same diesel share.
    diesel = cars[cars.powertrain.ne("bev")].powertrain.eq("diesel").groupby(cars.segment).mean()
    assert diesel["utilities"] - diesel["kleinwagen"] > 0.5
    # A target from the drawn segment, against shares over both, would draw the electric segment electric far too often.
    assert given["bev"] == pytest.approx(asked["bev"], abs=0.01)
    assert given["diesel"] == pytest.approx(asked["diesel"], abs=4 * 0.3 / np.sqrt(len(cars)))


def test_a_car_only_gets_a_drive_type_registered_for_its_series(drawn):
    stock = ft.load_model_fuel(DATA_PATH).melt(["segment", "model"], [f"{name}_share" for name in COUNTED], "powertrain", "stock")
    stock["powertrain"] = stock.powertrain.str.removesuffix("_share")
    cars = drawn[True].merge(stock, on=["segment", "model", "powertrain"], how="left", validate="many_to_one")
    assert cars.brand.ne("").all()
    assert (cars.stock > 0).all()


def _tables():
    """One segment whose joint distribution is easy to work out by hand; 100, 60, 40 and 20 cars, 20 without a brand."""
    rows = [("GOLF", 100, 0.6, 0.4, 0.0), ("ID.3", 60, 0.0, 0.0, 1.0), ("PASSAT", 40, 0.1, 0.8, 0.1)]
    model = pd.DataFrame([dict(segment="kompaktklasse", model=f"VW {name}", count=float(count))
                          for name, count, *_ in rows] + [dict(segment="suv", model="NOBODY ONE", count=200.0)])
    fuel = pd.DataFrame([dict(segment="kompaktklasse", model=f"VW {name}", petrol_share=petrol, diesel_share=diesel,
                              bev_share=bev, phev_share=0.0, hybrid_share=0.0)
                         for name, _, petrol, diesel, bev in rows]
                        + [dict(segment="suv", model="NOBODY ONE", petrol_share=0.9, diesel_share=0.1, bev_share=0.0,
                                phev_share=0.0, hybrid_share=0.0)])
    return model, fuel


def _shares(series, segment, powertrain, cars=20000):
    rng = np.random.default_rng(3)
    return pd.Series([series.draw(rng, segment, powertrain)[1] for _ in range(cars)]).value_counts(normalize=True).to_dict()


def _catalogue(**fuels):
    return FeasibleFuels.from_frame(pd.DataFrame(
        [dict(brand="VW", model=f"VW {name.replace('ID3', 'ID.3')}", fuel=fuel) for name, rows in fuels.items() for fuel in rows]))


def test_series_follow_the_national_stock_of_segment_and_drive_type():
    series = ModelGivenPowertrain.from_tables(*_tables(), None)
    # Cars per series: petrol 60 + 4, diesel 40 + 32, battery-electric 60 + 4.
    assert _shares(series, "kompaktklasse", "petrol") == pytest.approx({"VW GOLF": 60 / 64, "VW PASSAT": 4 / 64}, abs=0.01)
    assert _shares(series, "kompaktklasse", "diesel") == pytest.approx({"VW GOLF": 40 / 72, "VW PASSAT": 32 / 72}, abs=0.015)
    assert _shares(series, "kompaktklasse", "bev") == pytest.approx({"VW ID.3": 60 / 64, "VW PASSAT": 4 / 64}, abs=0.01)
    # The KBA counts no gas cars per series; they are part of its petrol column. So never a series without petrol.
    assert _shares(series, "kompaktklasse", "gas") == pytest.approx({"VW GOLF": 60 / 64, "VW PASSAT": 4 / 64}, abs=0.01)


def test_the_segment_moves_petrol_and_diesel_and_nothing_else():
    series = ModelGivenPowertrain.from_tables(*_tables(), None)
    asked = np.array([0.6, 0.2, 0.05, 0.1, 0.0, 0.05, 0.0, 0.0])
    # Diesel to petrol: 72 to 64 cars in the segment, 92 to 244 in both segments. Odds asked for: 1 to 3.
    odds = (72 / 64) / (92 / 244) / 3
    given = series.condition("kompaktklasse", asked)
    assert given[INDEX["diesel"]] / given[INDEX["petrol"]] == pytest.approx(odds)
    assert given[INDEX["diesel"]] + given[INDEX["petrol"]] == pytest.approx(0.8)
    # No series of the segment is a hybrid, so that share has no car to go to; the others keep what was asked for.
    assert given[INDEX["hybrid"]] == 0.0
    assert given[[INDEX["gas"], INDEX["bev"]]] == pytest.approx([0.05, 0.1])
    # A segment without any series keeps the shares of the place, and its cars get no series.
    assert series.condition("minis", asked) == pytest.approx(asked)
    assert series.draw(np.random.default_rng(3), "minis", "petrol")[:2] == ("", "")


def test_the_type_catalogue_cuts_drive_types_but_no_cars_of_a_series():
    # No diesel Golf, an ID.3 that is on record with petrol only (another car of that name), nothing about NOBODY.
    catalogue = _catalogue(GOLF=["Benzin", "Benzin/Autogas"], ID3=["Benzin"], PASSAT=["Benzin", "Diesel", "Elektro"])
    series = ModelGivenPowertrain.from_tables(*_tables(), catalogue)
    assert _shares(series, "kompaktklasse", "petrol") == pytest.approx({"VW GOLF": 100 / 104, "VW PASSAT": 4 / 104}, abs=0.01)
    assert _shares(series, "kompaktklasse", "diesel") == {"VW PASSAT": 1.0}
    assert _shares(series, "kompaktklasse", "bev") == pytest.approx({"VW ID.3": 60 / 64, "VW PASSAT": 4 / 64}, abs=0.01)
    assert _shares(series, "kompaktklasse", "gas") == {"VW GOLF": 1.0}
    assert _shares(series, "suv", "diesel") == {"NOBODY ONE": 1.0}


def test_the_origin_column_tells_which_series_the_type_catalogue_knows(committed_fleet_sampler):
    # A catalogue with combustion cars of one brand: it knows nothing about other brands and contradicts VW ID.3 and the like.
    sampler = copy.copy(committed_fleet_sampler)
    sampler.feasible_fuels = _catalogue(GOLF=["Benzin", "Diesel"])
    cars = fs.sample_fleet(make_fleet_cars(100), DATA_PATH, random_seed=1, sampler=sampler, powertrain_first=True)[0]
    known = cars.brand.eq("VW") & cars.powertrain.ne("bev")
    assert known.any() and (cars.brand.eq("VW") & ~known).any()
    assert cars.powertrain_feasibility.eq("model_constrained").equals(known)


@pytest.mark.parametrize("defect, message", [
    (lambda model, fuel: (model, fuel[fuel.model != "VW GOLF"]), "VW GOLF"),
    (lambda model, fuel: (model, fuel.assign(diesel_share=fuel.diesel_share.where(fuel.model != "VW PASSAT", -0.1))), "VW PASSAT"),
    (lambda model, fuel: (model.assign(count=model["count"].where(model.model != "VW ID.3")), fuel), "VW ID.3"),
])
def test_a_series_without_usable_numbers_stops_the_draw(defect, message):
    with pytest.raises(ValueError, match=message):
        ModelGivenPowertrain.from_tables(*defect(*_tables()), None)


def test_a_missing_series_table_raises(tmp_path, committed_fleet_sampler):
    # Without the switch the draw does without the fuel table; with it there is no fallback to the order before.
    derived = tmp_path / ft.KBA_SUBDIR
    shutil.copytree(DERIVED, derived, ignore=shutil.ignore_patterns("kba_model_fuel.csv"))
    with pytest.raises(FileNotFoundError, match="kba_model_fuel.csv"):
        fs.sample_fleet(make_fleet_cars(1), str(tmp_path), random_seed=8, sampler=committed_fleet_sampler,
                        powertrain_first=True)
