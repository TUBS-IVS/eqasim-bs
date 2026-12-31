"""Marques of company cars by work site (#910): the table, the draw of the series and the step that matches series to ages.

Two defects would be silent. A restricted draw that takes another number of random numbers changes the age and the Euro
class of every later car. And pandas drops missing group keys, so the cars without a marque group could skip the matching.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.hsn_tsn import HsnTsnLookup, canonical_brand
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from braunschweig.synthesis.vehicles.model_age import match_models
from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain
from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets
from tests.fleet_frames import make_fleet_cars

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
MARQUES = ("VW", "AUDI", "SEAT", "SKODA", "PORSCHE")
#: Values of ``marque_group``: two pools of the same marques.
GROUPS = {"|".join(marques): marques for marques in (MARQUES, MARQUES[::-1])}
MAX_RATIO = 5.0  # as in configs/base_bs.yml


def _listed(cars):
    return cars.model.str.split(" ").str[0].isin(MARQUES)


@pytest.fixture(scope="module")
def drawn(committed_fleet_sampler):
    """5,000 cars of two districts without and with marques for every third car (a few seconds for both draws)."""
    cars = make_fleet_cars(2500, kreise=["03101", "03103"])
    cars["vehicle_id"] = [f"car_{i}" for i in range(len(cars))]
    grouped = cars.assign(marque_group=np.where(cars.index % 3 == 0, np.resize(list(GROUPS), len(cars)), None))
    settings = dict(random_seed=7, sampler=committed_fleet_sampler, powertrain_first=True, max_ratio_to_registered=MAX_RATIO)
    report = {}
    without = fs.sample_fleet(cars, DATA_PATH, **settings)[0]
    with_marques = fs.sample_fleet(grouped, DATA_PATH, marques_of=GROUPS, report=report, **settings)[0]
    return without, with_marques, report["model_series"]


def test_the_marques_change_only_the_series_of_the_cars_with_a_group(drawn):
    without, cars, counts = drawn
    grouped = cars.marque_group.notna()
    # Every random step after the series of a car, in its own row and in all later ones.
    others = without.columns.difference(["brand", "model"])
    pd.testing.assert_frame_equal(cars[others], without[others])
    pd.testing.assert_frame_equal(cars.loc[~grouped, without.columns], without[~grouped])
    fallback = grouped & ~_listed(cars)
    pd.testing.assert_frame_equal(cars.loc[fallback, without.columns], without[fallback])
    assert counts["cars_without_a_series_of_the_marques"] == fallback.sum()
    assert counts["cars_of_listed_marques"] == grouped.sum() - fallback.sum()
    assert fallback.sum() < 0.05 * grouped.sum()
    assert _listed(without[grouped]).mean() < 0.6  # so the marques did change the series of many cars


def test_the_marques_take_the_random_numbers_of_the_draw_without_them():
    series = ModelGivenPowertrain.from_data_path(DATA_PATH)
    stock = pd.DataFrame(series.registered(), columns=["segment", "powertrain", "model", "cars"])
    with_marque = set(stock[_listed(stock)].groupby(["segment", "powertrain"]).groups)
    fallbacks = 0
    for segment in ft.SEGMENT_LABELS:
        for powertrain in ft.POWERTRAIN_LABELS:
            free, bound = np.random.default_rng(5), np.random.default_rng(5)
            unrestricted = series.draw(free, segment, powertrain)
            brand, model = series.draw(bound, segment, powertrain, marques=MARQUES)
            assert bound.bit_generator.state == free.bit_generator.state, (segment, powertrain)
            if (segment, powertrain) in with_marque:
                assert brand in MARQUES and model.startswith(brand + " ")
            else:
                assert (brand, model) == unrestricted
                fallbacks += 1
                assert series.log_draw("[test]", with_marques=True)["cars_without_a_series_of_the_marques"] == fallbacks
    # Some of them have series of other marques only.
    assert set(stock.groupby(["segment", "powertrain"]).groups) - with_marque


def test_listed_marques_keep_their_national_weights():
    series = ModelGivenPowertrain.from_data_path(DATA_PATH)
    stock = pd.DataFrame(series.registered(), columns=["segment", "powertrain", "model", "cars"])
    stock = stock[stock.segment.eq("suv") & stock.powertrain.eq("diesel") & _listed(stock)].set_index("model").cars
    rng = np.random.default_rng(3)
    cars = pd.Series([series.draw(rng, "suv", "diesel", marques=MARQUES)[1] for _ in range(20_000)]).value_counts(normalize=True)
    assert set(cars.index) <= set(stock.index)
    pd.testing.assert_series_equal(cars.reindex(stock.index, fill_value=0.0), stock / stock.sum(), check_names=False,
                                   rtol=0, atol=0.015)


@pytest.mark.parametrize("group, settings, message", [
    ("vw_salzgitter", dict(marques_of={"vw_salzgitter": MARQUES}), "powertrain_first"),
    ("vw_salzgitter", dict(marques_of={"vw_salzgitter": MARQUES}, powertrain_first=True, model_brands=False), "powertrain_first"),
    ("vw_salzgitter", dict(powertrain_first=True), "vw_salzgitter"),
    ("vw_nowhere", dict(marques_of={"vw_salzgitter": MARQUES}, powertrain_first=True), "vw_nowhere"),
])
def test_a_group_that_the_draw_cannot_follow_stops_it(committed_fleet_sampler, group, settings, message):
    cars = make_fleet_cars(2, kreise=["03101"]).assign(marque_group=[None, group])
    with pytest.raises(ValueError, match=message):
        fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=committed_fleet_sampler, **settings)


def test_the_committed_table_lists_pinned_work_sites():
    sites = ft.load_site_marques(DATA_PATH)
    pinned = pd.read_csv(Path(DATA_PATH) / "braunschweig/svb/workplace_pinned_sites.csv", comment="#")
    assert set(sites) <= set(pinned.site_id)
    assert sites == {site: MARQUES for site in ("vw_wolfsburg_stammwerk", "vw_braunschweig", "vw_salzgitter")}


@pytest.mark.parametrize("rows, message", [
    (["site_a,VW,assumption,", "site_a,AUDI,assumption,"], "site_a"),
    (["site_a,VW,assumption,", "site_b,,assumption,"], "site_b"),
    (["site_a,VW||AUDI,assumption,"], "site_a"),
    (["site_a,VW|TRABBI,assumption,"], "TRABBI"),
    ([",VW,assumption,"], "site_id"),
])
def test_an_unusable_table_of_marques_stops_the_run(tmp_path, rows, message):
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    shutil.copy(DERIVED / ft.SEGMENT_MODEL_TABLE, derived)
    (derived / ft.SITE_MARQUES_TABLE).write_text("\n".join(["site_id,marques,basis,note", *rows]), encoding="utf-8")
    with pytest.raises(RuntimeError, match=message):
        ft.load_site_marques(str(tmp_path))


@pytest.fixture(scope="module")
def to_match(drawn):
    """2,000 of the drawn cars, a tenth of them with a group, and a type catalogue for their series.

    The real catalogue is local-only. Here every series has two types per drive type, with made-up years and numbers of cars. A
    series whose marque the catalogue does not know stays without a match, as in a run.
    """
    cars, grouped = drawn[1], drawn[1].marque_group.notna()
    cars = pd.concat([cars[grouped].iloc[:200], cars[~grouped].iloc[:1800]]).sort_index()
    fuel_of = {drive: fuel for fuel, drive in reversed(FUEL_STRING_TO_POWERTRAIN.items())}
    rng, types, periods = np.random.default_rng(11), [], {}
    for model, drive in sorted(set(zip(cars.model, cars.powertrain))):
        marque, _, name = model.partition(" ")
        if canonical_brand(marque) is None or drive not in fuel_of:
            continue
        for first_year in rng.integers(1990, 2021, size=2).tolist():
            code = np.base_repr(len(types), 36).zfill(3)
            types.append((canonical_brand(marque), "0603", code, f"{canonical_brand(marque)} {name}", 60, 82, 1000, fuel_of[drive]))
            periods["0603", code, 60] = Period(int(rng.integers(1, 1000)), first_year, first_year + 6, "engine")
    lookup = HsnTsnLookup.from_frame(pd.DataFrame(
        types, columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"]))
    return cars, lookup, periods


@pytest.mark.parametrize("max_ratio", [MAX_RATIO, None])
def test_the_matching_to_ages_keeps_the_marques_of_a_group(to_match, max_ratio):
    cars, lookup, periods = to_match
    targets, report = VariantTargets(periods, {}, max_ratio=max_ratio), {}
    result = match_models(cars, targets, lookup, 1234, report=report)
    grouped, moved = cars.marque_group.notna(), result.model.ne(cars.model)
    of_groups = report["marque_groups"]
    assert report["exact"] > 0.8 * len(cars)
    # Both kinds of cars take part. A listed marque stays a listed marque, but for the counted cars.
    assert moved[grouped].any() and moved[~grouped].any()
    assert (_listed(cars) & ~_listed(result))[grouped].sum() <= of_groups["to_all_marques"] < 0.2 * grouped.sum()
    # Segment and drive type limit the series of every car.
    pool = [cars.segment, cars.powertrain]
    own = {(*key, model) for *key, model in zip(*pool, cars.model)}
    assert {(*key, model) for *key, model in zip(*pool, result.model)} <= own
    pd.testing.assert_series_equal(result.brand, result.model.str.split(" ").str[0], check_names=False)
    # The order of the rows does not matter, not even for the group that comes first.
    pd.testing.assert_frame_equal(match_models(cars.iloc[::-1], targets, lookup, 1234).iloc[::-1], result)

    assert of_groups["cars"] == grouped.sum() and moved[grouped].sum() <= of_groups["moved"] < report["moved"]


@pytest.mark.parametrize("max_ratio", [MAX_RATIO, None])
def test_the_matching_without_any_group_is_the_one_without_the_column(to_match, max_ratio):
    cars, lookup, periods = to_match
    targets, reports = VariantTargets(periods, {}, max_ratio=max_ratio), ({}, {})
    bare = cars.drop(columns="marque_group")
    expected = match_models(bare, targets, lookup, 1234, report=reports[0])
    result = match_models(bare.assign(marque_group=None), targets, lookup, 1234, report=reports[1])
    pd.testing.assert_frame_equal(result.drop(columns="marque_group"), expected)
    assert reports[0] == reports[1] and reports[0]["moved"] > 0


@pytest.mark.parametrize("max_ratio", [MAX_RATIO, None])
def test_a_car_with_a_group_gets_a_series_registered_at_its_age(max_ratio):
    """The draw knows no age. It gave most young company cars a listed series that is no longer built."""
    # Cars in Germany: Golf 100 and Octavia 300 of 2020 to 2024, 600 and 200 of 2015 to 2019. Bora only of 2000 to 2004.
    catalogue = [("VW", "Bora", "BOR", 900, 2000), ("VW", "Golf", "GNE", 100, 2020), ("VW", "Golf", "GOL", 600, 2015),
                 ("Skoda", "Octavia", "ONE", 300, 2020), ("Skoda", "Octavia", "OOL", 200, 2015),
                 ("VW", "Touareg", "TOU", 5000, 2020),
                 ("Opel", "Astra", "ANE", 500, 2020), ("Opel", "Astra", "AMI", 500, 2000), ("Opel", "Astra", "AOL", 500, 1985)]
    lookup = HsnTsnLookup.from_frame(pd.DataFrame(
        [(brand, "0603", tsn, f"{brand} {name}", 60, 82, 1000, "Benzin") for brand, name, tsn, *_ in catalogue],
        columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"]))
    targets = VariantTargets({("0603", tsn, 60): Period(cars, start, start + 4, "engine") for _, _, tsn, cars, start in catalogue},
                             {}, max_ratio=max_ratio)
    blocks = [("VW BORA", "under_5", 80), ("VW GOLF", "under_5", 15), ("SKODA OCTAVIA", "under_5", 5), ("VW BORA", "5_to_9", 40),
              ("VW BORA", "30_plus", 1),  # no listed series has registered cars of this age
              ("OPEL ASTRA", "under_5", 1),  # a sports car, for which the listed marques have no series at all
              ("OPEL ASTRA", "20_to_24", 30), ("OPEL ASTRA", "under_5", 30), ("VW BORA", "20_to_24", 30),
              ("VW TOUAREG", "under_5", 9)]
    cars = pd.DataFrame([(model, age) for model, age, n in blocks for _ in range(n)], columns=["model", "age_band"])
    cars = cars.assign(vehicle_id=[f"car_{i}" for i in range(len(cars))], brand=cars.model.str.split(" ").str[0],
                       powertrain="petrol",
                       segment=np.where(cars.model.eq("VW TOUAREG"), "suv", "kompaktklasse"), kreis_ags5="03101",
                       powertrain_feasibility=[f"source_{i}" for i in range(len(cars))],
                       marque_group=np.where(cars.index < 142, "VW|SKODA", None))
    cars.loc[141, "segment"] = "sportwagen"
    report, stays, alone = {}, cars.index < 140, 140
    result = match_models(cars, targets, lookup, 1234, report=report)

    # The registered shares of each age, all of them whole numbers of cars. Bora keeps none of these cars, whatever was drawn.
    counts = result[stays].groupby(["age_band", "model"]).size().to_dict()
    assert counts == {("under_5", "VW GOLF"): 25, ("under_5", "SKODA OCTAVIA"): 75,
                      ("5_to_9", "VW GOLF"): 30, ("5_to_9", "SKODA OCTAVIA"): 10}
    # A car keeps its series where the numbers allow it, and everything else in any case.
    assert result.model[80:100].tolist() == cars.model[80:100].tolist()
    pd.testing.assert_series_equal(result.brand, result.model.str.split(" ").str[0], check_names=False)
    others = cars.columns.difference(["brand", "model"])
    pd.testing.assert_frame_equal(result.loc[stays, others], cars.loc[stays, others])
    # The other two are matched with the cars without a group, only the first of them because of its age.
    assert result.model[[alone, 141]].tolist() == ["OPEL ASTRA"] * 2 and report["unresolved"] == 0
    assert report["marque_groups"] == {"cars": 142, "moved": 121, "to_all_marques": 2, "to_all_marques_for_their_age": 1}

    # The cars without a group do not notice which series the cars that stay in their pool were drawn with.
    redrawn = cars.assign(model=cars.model.mask(stays, "VW GOLF"), brand=cars.brand.mask(stays, "VW"))
    pd.testing.assert_frame_equal(match_models(redrawn, targets, lookup, 1234)[~stays], result[~stays])
