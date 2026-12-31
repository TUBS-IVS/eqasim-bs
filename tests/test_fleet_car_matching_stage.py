"""The household vehicle stage with the exchange of finished cars (``fleet_car_matching_enabled``, #929).

The population, the made-up type catalogue and the context are those of ``test_fleet_holder_first_stage``. The three stages of
the day are added, the kind of house alternates between the households, and every car has an engine of its own, so that a car
whose parts were separated shows. The step on Euro classes is on in every run.

Four runs of the stage of about 8 s each, almost all of it the draw from the committed fleet tables.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig import synpp_tokens
from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.synthesis.vehicles import car_matching as cm
from braunschweig.synthesis.vehicles.cars import household as hh
from tests.test_fleet_holder_first_stage import (  # noqa: F401  (type_catalogue is an autouse fixture)
    DATA_PATH, MARQUES_SWITCH, SETTINGS as FORMER_SETTINGS, _Context, _population, _two_cells, type_catalogue,
)

SWITCH, ROUNDS = "fleet_car_matching_enabled", "fleet_car_matching_rounds"
OFF = {SWITCH: False}
#: The exchange has its default.
SETTINGS = {**{key: value for key, value in FORMER_SETTINGS.items() if key != SWITCH}, "fleet_kba_emissions_enabled": True}
LOCATIONS, FINAL_DAY = "synthesis.population.spatial.locations", "synthesis.population.trips.final"
REPORTED_DAY = "braunschweig.synthesis.commute_day.trips_day_stage"
#: Straight line from home to the only place of the day in km -> the way there and back times the detour factor 1.3.
ONE_WAY_KM = {0: "none", 3: "10", 8: "25", 15: "50", 30: "100", 60: "more"}

#: Every column of the finished frame belongs to the place (household, person, home) or to the car. A new column has to be
#: entered here: one of the place may not exist before the exchange, or its name has to be in the frame before the draw.
OF_THE_PLACE = {"household_id", "owner_id", "vehicle_id", "mode", "economic_status", "kreis_ags5", "gemeinde", "raumtyp",
                "holder_type", "holder_source_level", hh.OWNER_MAIN_CAR,
                "home_parking_type", "home_charging_access", "main_charging_location"}
OF_THE_CAR = {
    "segment", "powertrain", "euro_class", "euro6_substage", "euro", "critair", "technology", "age", "age_band", "brand", "model",
    "brand_source", "powertrain_feasibility", "type_id", "hbefa_cat", "hbefa_tech", "hbefa_size", "hbefa_emission",
    "hbefa_proxy", "hbefa_target_tech", "hbefa_target_emission", "hbefa_target_proxy",
    "hsn", "tsn", "hsn_tsn_match_tier", "engine_power_kw", "engine_power_ps", "displacement_ccm", "displacement_source",
    "fuel_detail", "power_source", "peak_power_kw", "peak_power_source", "engine_power_basis", "euro_before_kba", "catalogue_fuel", "kba_fuel_source", "kba_fuel_code",
    "kba_period_source", "kba_emission_stages", "kba_emission_groups", "kba_emission_code", "kba_emission_status"}


@pytest.fixture(scope="module", autouse=True)
def engines(type_catalogue):  # noqa: F811
    """Type code and power of every car from its row; no type has a KBA code, so the step on Euro classes keeps the drawn one."""
    fuel_of = {drive: fuel for fuel, drive in reversed(FUEL_STRING_TO_POWERTRAIN.items())}

    def attach(cars, **_kwargs):
        row = np.arange(len(cars))
        return cars.assign(hsn="0603", tsn=[np.base_repr(i, 36).zfill(3) for i in row], engine_power_kw=40 + row % 200,
                           engine_power_ps=54 + row % 200, displacement_ccm=900 + row, fuel_detail=cars.powertrain.map(fuel_of).fillna(""),
                           hsn_tsn_match_tier="exact", power_source="catalogue_engine")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hh.hsn_tsn, "attach_hsn_tsn", attach)
        patch.setattr(hh.power, "attach_plug_in_power", lambda cars, *_args, **_kwargs: cars.assign(
            peak_power_kw=1000.0 + np.arange(len(cars)), peak_power_source="", engine_power_basis=""))
        patch.setattr(hh.vehicle_emissions, "read", lambda *_: {})
        patch.setattr(hh.vehicle_type_codes, "read", lambda *_: {})
        patch.setattr(hh.catalogue_additions.CatalogueAdditions, "with_registrations",
                      lambda additions, _codes, variants, _types: (additions, variants))
        yield


@pytest.fixture(scope="module")
def frames():
    """The population with a day: one place away from home at a distance of ``ONE_WAY_KM``, by employment with work there."""
    geopandas = pytest.importorskip("geopandas")
    result, rng = _population(), np.random.default_rng(17)
    persons = result["synthesis.population.sampled"]
    houses = np.array(["ein_zweifamilienhaus", "mehrfamilienhaus", "sonstiges", None], dtype=object)
    result["synthesis.population.sampled"] = persons.assign(building_type_3class=houses[persons.household_id % 4])

    n = len(persons)
    away_km = np.where(persons.employed, rng.choice([8, 30, 60], n, p=[0.3, 0.2, 0.5]), rng.choice([0, 3, 15], n))
    day = pd.DataFrame({"person_id": persons.person_id, "away_m": 1000.0 * away_km, "works": persons.employed})
    # Somebody from outside, whom no car belongs to.
    day.loc[n] = [999_999, 60_000.0, True]
    trips = day[day.away_m > 0]
    there, back = trips.assign(following_purpose=np.where(trips.works, "work", "shop")), trips.assign(following_purpose="home")
    reported = pd.concat([there, back]).rename(columns={"away_m": "euclidean_distance"})
    # Every tenth commuter crosses the border: the places end at a gate 5 km from home, the diary has the whole way.
    crosses = day.works & (day.person_id % 10 == 0)
    place = np.where(crosses, 5_000.0, day.away_m)
    # The place of every 25th person is missing, and the diary has no distance either: no day for the car.
    lost = (day.person_id % 25 == 0) & (day.away_m > 0)
    reported.loc[reported.person_id.isin(day.person_id[lost]), "euclidean_distance"] = np.nan
    points = pd.concat([day.assign(activity_index=0, x=0.0), day.assign(activity_index=1, x=np.where(lost, np.nan, place)),
                        day.assign(activity_index=2, x=0.0)])
    geometry = geopandas.points_from_xy(points.x.fillna(0.0) + 600_000, np.full(len(points), 5_790_000))
    locations = geopandas.GeoDataFrame(points[["person_id", "activity_index"]], geometry=geometry, crs="EPSG:25832")
    locations.loc[points.x.isna().to_numpy(), "geometry"] = None

    result[LOCATIONS] = locations.reset_index(drop=True)
    result[FINAL_DAY] = reported[["person_id"]].assign(portal_leg=reported.person_id.isin(day.person_id[crosses]))
    result[REPORTED_DAY] = reported.drop(columns="works").assign(
        to_own_workplace=reported.following_purpose.eq("work")).reset_index(drop=True)
    return result


@pytest.fixture(scope="module")
def day_of(frames):
    """Class of the day per person as the frames were made, and ``None`` for the persons without a distance."""
    persons = frames["synthesis.population.enriched"].set_index("person_id")
    length = frames[REPORTED_DAY].groupby("person_id").euclidean_distance.max().reindex(persons.index, fill_value=0.0)
    km = (length / 1000).round()
    classes = [None if np.isnan(value) else "none" if value == 0 else f"{'work' if works else 'home'}_{ONE_WAY_KM[int(value)]}"
               for value, works in zip(km, persons.employed)]
    return pd.Series(classes, index=persons.index)


def _run(frames, path, **config):
    """All cars with the routing cars, the types and the report of the stage."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ft, "load_ev_grid", lambda *_: _two_cells(frames["synthesis.population.spatial.home.locations"]))
        types, vehicles = hh.execute(_Context({**SETTINGS, **config}, frames, path))
    return vehicles, types, json.loads((path / "household_report.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def off(frames, tmp_path_factory):
    """The stage without the exchange: it calls nothing of it and needs none of the stages of the day."""
    def fail(*_args, **_kwargs):
        raise AssertionError("the switch is off")

    without_day = {name: frame for name, frame in frames.items() if name not in (LOCATIONS, FINAL_DAY, REPORTED_DAY)}
    with pytest.MonkeyPatch.context() as patch:
        for name in ("read_factors", "private_owners_by_day", "exchange", "car_codes", "day_codes"):
            patch.setattr(cm, name, fail)
        patch.setattr(hh.day_distance, "person_days", fail)
        return _run(without_day, tmp_path_factory.mktemp("off"), **OFF)


@pytest.fixture(scope="module")
def on(frames, tmp_path_factory):
    return _run(frames, tmp_path_factory.mktemp("on"))


def _fleet(run):
    vehicles = run[0]
    return vehicles[vehicles.type_id.ne("default_car")].reset_index(drop=True)


# ------------------------------------------------------------------------------------------------ configure


def test_only_the_active_switch_requests_the_day():
    on, off, no_fleet, no_parking = (_Context({**SETTINGS, **config}).stages for config in (
        {}, OFF, {"fleet_model_enabled": False}, {"fleet_home_parking_charging_enabled": False}))
    assert on - off == {LOCATIONS, FINAL_DAY, REPORTED_DAY} and off < on
    assert not no_fleet & {LOCATIONS, FINAL_DAY, REPORTED_DAY}
    assert no_parking == on  # the kind of house is needed without the parking, too


@pytest.mark.parametrize("change, keys", [
    ({"fleet_holder_first_enabled": False, MARQUES_SWITCH: False}, [SWITCH, "fleet_holder_first_enabled"]),
    ({ROUNDS: 0}, [ROUNDS]), ({ROUNDS: 2.5}, [ROUNDS]), ({ROUNDS: True}, [ROUNDS]),
])
def test_a_missing_requirement_stops_the_build_of_the_stage_graph(change, keys):
    with pytest.raises(ValueError) as error:
        _Context({**SETTINGS, **change})
    assert all(key in str(error.value) for key in keys)
    _Context({**SETTINGS, **change, "fleet_model_enabled": False})
    if ROUNDS in change:
        _Context({**SETTINGS, **change, **OFF})


# ------------------------------------------------------------------------------------------------ execute


def test_without_the_exchange_every_car_stays_where_it_was_drawn(off):
    cars, report = _fleet(off), off[2]
    assert "car_matching" not in report
    # Every car has the engine of its row, so none has moved.
    assert cars.displacement_ccm.tolist() == (900 + np.arange(len(cars))).tolist()


def test_whole_cars_change_places_inside_their_stratum_only(on, off, frames):
    before, after = _fleet(off), _fleet(on)
    assert set(after.columns) == set(before.columns) == OF_THE_PLACE | OF_THE_CAR, "place or car? See OF_THE_PLACE."
    fixed = ["household_id", "economic_status", "kreis_ags5", "gemeinde", "raumtyp", "holder_type", "holder_source_level"]
    pd.testing.assert_frame_equal(after[fixed], before[fixed])

    # The stratum from the inputs: the cell only where the draw used it, the marque group only for company cars at a site with
    # listed marques.
    homes = frames["synthesis.population.spatial.home.locations"]
    cell = hh.grid_ev_share_for_homes(homes, _two_cells(homes))
    site = frames[hh.REGISTER_STAGE]["register"].set_index("person_id").work_site_id
    marques_at = {site: "|".join(marques) for site, marques in ft.load_site_marques(DATA_PATH).items()}

    def with_stratum(cars):
        company = cars.holder_type.eq("company")
        return cars.assign(
            cell=cars.household_id.map(cell).where(cars.kreis_ags5.eq("03151")).fillna(-1.0),
            marques=cars.owner_id.map(site).map(marques_at).where(company).fillna(""))

    keys = ["gemeinde", "cell", "economic_status", "holder_type", "marques"]
    before, after = with_stratum(before), with_stratum(after)
    assert before.cell.nunique() == 3 and before.marques.nunique() == 2
    columns = [*keys, *sorted(OF_THE_CAR)]
    by_car = [cars[columns].sort_values([*keys, "displacement_ccm"], ignore_index=True) for cars in (before, after)]
    pd.testing.assert_frame_equal(*by_car)
    moved = before.displacement_ccm.ne(after.displacement_ccm)
    assert moved.mean() > 0.5

    motorhome = before.segment.eq("wohnmobile")
    assert motorhome.sum() > 5 and motorhome.equals(after.segment.eq("wohnmobile")) and not moved[motorhome].any()
    pd.testing.assert_frame_equal(on[1], off[1])


def test_the_places_keep_their_ids_owners_and_charging(on, off, frames, day_of):
    vehicles, _, report = on
    cars, persons = _fleet(on), frames["synthesis.population.enriched"].set_index("person_id")
    assert vehicles.vehicle_id.is_unique
    assert (vehicles.vehicle_id.str.split(":").str[0] == vehicles.owner_id.astype(str)).all()
    assert (cars.owner_id.map(persons.household_id) == cars.household_id).all()

    # Every person has one car for the mode car; the private car of a household goes to the member with the longest day.
    assert set(vehicles.owner_id) == set(persons.index)
    assert vehicles.owner_main_car.dtype == bool and (vehicles.groupby("owner_id").owner_main_car.sum() == 1).all()
    assert vehicles.owner_main_car[vehicles.type_id.eq("default_car")].all()
    owners_before = set(_fleet(off).owner_id)
    assert owners_before - set(cars.owner_id) and set(cars.owner_id) - owners_before
    company = cars.holder_type.eq("company")
    assert cars.owner_id[company].equals(_fleet(off).owner_id[company])
    assert company[cars.owner_main_car].sum() == cars.owner_id[company].nunique()
    km = day_of.map({name: rank for rank, name in enumerate(["none", "home_10", "home_25", "home_50", "home_100", "home_more"])}
                    | {f"work_{name}": rank for rank, name in enumerate(["10", "25", "50", "100", "more"], start=1)}).fillna(0)
    alone = ~cars.household_id.duplicated(keep=False) & ~company
    adults = persons[persons.has_license & (persons.age >= 18)]
    longest = km.reindex(adults.index).groupby(adults.household_id).max()
    of_adults = alone & cars.household_id.isin(longest.index)
    assert (cars.owner_id[of_adults].map(km) == cars.household_id[of_adults].map(longest)).all()
    not_driven = ~vehicles.owner_main_car
    assert report["holder_first"]["main_cars"]["cars_not_driven"] == not_driven.sum() > 0

    # Parking and charging come after the exchange and fit the car that stands there now.
    plug_in = cars.powertrain.isin(["bev", "phev"])
    assert plug_in.sum() > 20 and (cars.main_charging_location.ne("not_applicable") == plug_in).all()
    assert (cars.groupby("household_id").home_charging_access.nunique() == 1).all()

    # A routing car has the medians of the fleet, which the exchange leaves alone.
    routing = [run[0][run[0].type_id.eq("default_car")][sorted(OF_THE_CAR)].iloc[0] for run in (on, off)]
    pd.testing.assert_series_equal(*routing, check_names=False)


def test_the_report_counts_every_car_once(on, off, day_of, frames):
    cars, report = _fleet(on), on[2]["car_matching"]
    motorhome = cars.segment.eq("wohnmobile")
    factors = cm.read_factors(DATA_PATH)
    assert (report["strength"], report["rounds"]) == (factors.strength, 40)
    assert report["motorhomes_left_out"] == motorhome.sum()
    assert report["exchange"]["cars"] == (~motorhome).sum()
    assert 3 < report["strata"] < len(cars) and report["exchange"]["moved_share"] > 0.5
    assert report["owners"]["changed_owners"] > 0 and report["person_days"]["portal_leg_column_present"]
    changed = cars.owner_id.ne(_fleet(off).owner_id)
    assert report["motorhomes_with_another_owner"] == (changed & motorhome).sum() > 0
    small = report["cars_in_small_strata"]
    assert small["strata_under_cars"] == 10 and report["exchange"]["alone_in_stratum"] <= small["cars"] < (~motorhome).sum()
    assert small["cars"] > 0 and small["share"] == pytest.approx(small["cars"] / (~motorhome).sum())

    # A second car of its owner and a car whose owner has no distance count as a car without a trip.
    day = cars.owner_id.map(day_of).where(cars.owner_main_car, "none")[~motorhome]
    without = cars.owner_id.map(day_of).isna() & cars.owner_main_car & ~motorhome
    assert report["day_of_the_main_car"] == {"main_cars": (cars.owner_main_car & ~motorhome).sum(), "without_a_distance": without.sum()}
    assert without.sum() > 5
    assert report["cars_by_day"] == {name: int(day.fillna("none").eq(name).sum()) for name in cm.DAYS}
    house = frames["synthesis.population.sampled"].groupby("household_id").building_type_3class.first()
    of_car = cars.household_id[~motorhome].map(house)
    assert report["cars_by_house"] == {
        "one_two_family": of_car.eq("ein_zweifamilienhaus").sum(), "multi_family": of_car.eq("mehrfamilienhaus").sum(),
        "unknown": (~of_car.isin(["ein_zweifamilienhaus", "mehrfamilienhaus"])).sum()}


def test_the_factors_bring_the_cars_to_the_places_they_name(frames, off, day_of, tmp_path, monkeypatch):
    table = np.zeros((len(cm.DRIVES), len(cm.DAYS)))
    table[cm.DRIVES.index("diesel"), cm.DAYS.index("work_more")] = np.log(9)
    monkeypatch.setattr(cm, "read_factors", lambda *_: cm.Factors(log={("drive", "day"): table}, strength=1.0))
    # The rows of the inputs in another order: it must not decide on anything.
    shuffled = {name: frame.sample(frac=1, random_state=3) if isinstance(frame, pd.DataFrame) else frame
                for name, frame in frames.items()}
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    runs = _run(frames, tmp_path / "a"), _run(shuffled, tmp_path / "b")
    cars = _fleet(runs[0])
    pd.testing.assert_frame_equal(cars, _fleet(runs[1]))

    far = cars.owner_main_car & cars.owner_id.map(day_of).eq("work_more")
    before, after = (fleet.powertrain[far].eq("diesel").mean() for fleet in (_fleet(off), cars))
    assert far.sum() > 200 and after > before + 0.1
    assert cars.powertrain.eq("diesel").sum() == _fleet(off).powertrain.eq("diesel").sum()


# ------------------------------------------------------------------------------------------------ token


def test_the_token_follows_the_factors_only_while_the_switch_is_on(tmp_path, monkeypatch):
    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "local")
    monkeypatch.setattr(synpp_tokens, "source_token", lambda *_args, **_kwargs: {})
    derived = tmp_path / ft.KBA_SUBDIR
    shutil.copytree(Path(DATA_PATH) / ft.KBA_SUBDIR, derived)

    def inputs(**config):
        return hh.validate(_Context({**SETTINGS, "data_path": str(tmp_path), **config}))["fleet_inputs"]

    active, former = inputs(), inputs(**OFF)
    assert active.keys() - former.keys() == {cm.FACTORS_FILE}
    factors = derived / cm.FACTORS_FILE
    first, rest = factors.read_text(encoding="utf-8").split("\n", 1)
    header = json.loads(first.removeprefix("#"))
    factors.write_text(f"# {json.dumps({**header, 'strength': header['strength'] + 0.1})}\n{rest}", encoding="utf-8")
    assert inputs()[factors.name] != active[factors.name] and inputs(**OFF) == former

    factors.unlink()
    assert inputs(**OFF) == former
    with pytest.raises(FileNotFoundError, match="build_mid_car_household_factors.py"):
        inputs()
