"""The household vehicle stage with the holder drawn before the car (``fleet_holder_first_enabled``, #910).

A synthetic population of 900 households in Braunschweig, Wolfsburg and Gifhorn with a register of regular work locations
runs through ``configure`` and ``execute`` with the committed fleet tables. Shares, sites and the type catalogue are made up.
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
from braunschweig.data.kba.hsn_tsn import HsnTsnLookup, canonical_brand
from braunschweig.synthesis.regular_locations import stage as register_stage
from braunschweig.synthesis.vehicles import holder_first
from braunschweig.synthesis.vehicles.cars import household as hh
from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain
from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
SWITCH, MARQUES_SWITCH = "fleet_holder_first_enabled", "fleet_site_marques_enabled"
OFF = {SWITCH: False, MARQUES_SWITCH: False}
DISTRICT_SHARES_SWITCH = "fleet_district_shares_after_place_factors_enabled"
CITIES_SWITCH = "fleet_grid_tilt_skips_company_fleet_cities_enabled"
#: The steps after the matching of series and ages need the local type catalogue. Everything else has its default.
#: The exchange of finished cars has a test file of its own (test_fleet_car_matching_stage.py).
SETTINGS = {"data_path": DATA_PATH, "random_seed": 1234, "fleet_adac_catalogue_enabled": False, "fleet_kba_emissions_enabled": False,
            "fleet_car_matching_enabled": False}
BRAUNSCHWEIG, WOLFSBURG, GIFHORN = "031010000000", "031030000000", "031510009009"
SITES = {BRAUNSCHWEIG: "vw_braunschweig", WOLFSBURG: "vw_wolfsburg_stammwerk"}


class _Context:
    """``configure`` records the defaults and the stages; ``execute`` may read only those, by key alone, as in synpp."""

    def __init__(self, config, frames=None, path=None):
        self._config, self._frames, self._path = dict(config), frames, path
        self.stages = set()
        self._configured = False
        hh.configure(self)
        self._configured = True

    def config(self, key, *default):
        if default:
            assert not self._configured, key
            self._config.setdefault(key, default[0])
        return self._config[key]

    def stage(self, name):
        if not self._configured:
            return self.stages.add(name)
        assert name in self.stages, name
        return self._frames[name].copy() if isinstance(self._frames[name], pd.DataFrame) else self._frames[name]

    def path(self):
        return str(self._path)


def _population(n_households=900):
    """The frames of the stages: 0 to 3 cars and 1 to 3 adults per household, some of them without a licence or without work."""
    geopandas = pytest.importorskip("geopandas")
    rng = np.random.default_rng(5)
    homes = pd.DataFrame({"household_id": np.arange(n_households) + 1,
                          "commune_id": np.resize([BRAUNSCHWEIG, WOLFSBURG, GIFHORN], n_households)})
    households = homes.assign(number_of_cars=rng.choice(4, n_households, p=[0.1, 0.4, 0.35, 0.15]),
                              economic_status=rng.choice(ft.STATUS_LABELS, n_households, p=[0.05, 0.1, 0.35, 0.35, 0.15]))
    persons = households.loc[households.index.repeat(rng.integers(1, 4, n_households))].drop(columns="commune_id")
    n = len(persons)
    persons = persons.assign(person_id=np.arange(n) + 1000, age=rng.integers(10, 90, n)).reset_index(drop=True)
    persons["has_license"] = (persons.age >= 18) & (rng.random(n) < 0.85)
    persons["employed"] = persons.age.between(18, 66) & (rng.random(n) < 0.8)
    persons["building_type_3class"] = "ein_zweifamilienhaus"

    town = pd.Series(rng.choice([BRAUNSCHWEIG, WOLFSBURG, GIFHORN], n, p=[0.35, 0.45, 0.2]))
    own_trip = persons.employed & (rng.random(n) < 0.7)
    register = pd.DataFrame({
        "person_id": persons.person_id, "residence_group": "resident",
        "work_day_trip": np.where(own_trip, "own_workplace", "none"),
        "work_regular_zone_id": town.where(persons.employed & (rng.random(n) < 0.95)),
        "work_site_id": town.map(SITES).where(persons.employed & (rng.random(n) < 0.7))})
    register.loc[n] = [999_999, "incommuter", "own_workplace", WOLFSBURG, SITES[WOLFSBURG]]
    return {
        "synthesis.population.enriched": persons.drop(columns="building_type_3class"),
        "synthesis.population.sampled": persons,
        "synthesis.population.spatial.home.zones": homes,
        "synthesis.population.spatial.home.locations": geopandas.GeoDataFrame(
            homes, geometry=geopandas.points_from_xy(605000 + 20 * homes.household_id, 5790000 + 20 * homes.household_id),
            crs="EPSG:25832"),
        "braunschweig.data.bbsr.regiostar": pd.DataFrame({
            "commune_id": ["03101000", "03103000", "03151009"],
            "name": ["Braunschweig, Stadt", "Wolfsburg, Stadt", "Gifhorn, Stadt"], "regiostar7": [72, 72, 73]}),
        hh.REGISTER_STAGE: {"register": register},
    }


@pytest.fixture(scope="module")
def frames():
    return _population()


@pytest.fixture(scope="module", autouse=True)
def type_catalogue():
    """Two types per series and drive type with made-up years, because the real catalogue is local-only.

    So the series are really matched to the ages. The engine step after it, which needs the catalogue as well, changes nothing.
    """
    fuel_of = {drive: fuel for fuel, drive in reversed(FUEL_STRING_TO_POWERTRAIN.items())}
    rng, types, periods = np.random.default_rng(11), [], {}
    stock = {(model, drive) for _, drive, model, _ in ModelGivenPowertrain.from_data_path(DATA_PATH).registered()}
    for model, drive in sorted(stock):
        marque, _, name = model.partition(" ")
        brand = canonical_brand(marque)
        if brand is None or drive not in fuel_of:
            continue
        for first_year in rng.integers(1990, 2021, size=2).tolist():
            code = np.base_repr(len(types), 36).zfill(3)
            types.append((brand, "0603", code, f"{brand} {name}", 60, 82, 1000, fuel_of[drive]))
            periods["0603", code, 60] = Period(int(rng.integers(1, 1000)), first_year, first_year + 6, "engine")
    lookup = HsnTsnLookup.from_frame(pd.DataFrame(
        types, columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"]))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hh.power.PowerTargets, "from_data_path", lambda *a, **k: None)
        patch.setattr(hh.variant_power.VariantTargets, "read", lambda *a, **k: VariantTargets(periods, {}))
        patch.setattr(hh.hsn_tsn.HsnTsnLookup, "from_data_path", lambda *a, **k: lookup)
        patch.setattr(hh.hsn_tsn, "attach_hsn_tsn", lambda cars, **k: cars.assign(
            hsn="0603", tsn="000", engine_power_kw=60, engine_power_ps=82, displacement_ccm=1000))
        patch.setattr(hh.power, "attach_plug_in_power", lambda cars, *a, **k: cars)
        yield


def _run_with_routing_cars(frames, path, **config):
    types, vehicles = hh.execute(_Context({**SETTINGS, **config}, frames, path))
    return vehicles, types, json.loads((path / "household_report.json").read_text(encoding="utf-8"))


def _run(frames, path, **config):
    """The cars of the fleet without the routing cars, the types and the report of the stage."""
    vehicles, types, report = _run_with_routing_cars(frames, path, **config)
    return vehicles[vehicles.type_id.ne("default_car")], types, report


@pytest.fixture(scope="module")
def active_with_routing_cars(frames, tmp_path_factory):
    return _run_with_routing_cars(frames, tmp_path_factory.mktemp("active"))


@pytest.fixture(scope="module")
def active(active_with_routing_cars):
    vehicles, types, report = active_with_routing_cars
    return vehicles[vehicles.type_id.ne("default_car")], types, report


# ------------------------------------------------------------------------------------------------ configure


def test_only_the_active_switch_requests_the_register():
    assert hh.REGISTER_STAGE == register_stage.__name__ and register_stage.KEY_ENABLED in hh.HOLDER_FIRST_NEEDS
    on, off, no_fleet = (_Context({**SETTINGS, **config}).stages for config in ({}, OFF, {"fleet_model_enabled": False}))
    assert on - off == {hh.REGISTER_STAGE} and off < on
    assert hh.REGISTER_STAGE not in no_fleet


@pytest.mark.parametrize("change, keys", [
    ({"fleet_holder_enabled": False}, [SWITCH, "fleet_holder_enabled"]),
    ({"fleet_household_margins_enabled": False}, [SWITCH, "fleet_household_margins_enabled"]),
    ({"fleet_powertrain_first_enabled": False}, [SWITCH, "fleet_powertrain_first_enabled"]),
    ({"fleet_consistency_v2": False}, [SWITCH, "fleet_consistency_v2"]),
    ({"fleet_model_brands": False}, [SWITCH, "fleet_model_brands"]),
    ({"braunschweig.regular_locations.enabled": False}, [SWITCH, "braunschweig.regular_locations.enabled"]),
    ({"taz_work_location_choice": True}, [SWITCH, "taz_work_location_choice"]),
    ({SWITCH: False}, [SWITCH, MARQUES_SWITCH]),
    ({"fleet_site_marque_share": 0.0}, ["fleet_site_marque_share"]),
    ({"fleet_site_marque_share": 1.5}, ["fleet_site_marque_share"]),
])
def test_a_missing_requirement_stops_the_build_of_the_stage_graph(change, keys):
    with pytest.raises(ValueError) as error:
        _Context({**SETTINGS, **change})
    assert all(key in str(error.value) for key in keys)


# ------------------------------------------------------------------------------------------------ execute


def test_the_holder_comes_before_the_car(active, frames, tmp_path):
    cars, types, report = active
    persons = frames["synthesis.population.enriched"].set_index("person_id")
    register = frames[hh.REGISTER_STAGE]["register"].set_index("person_id")
    company = cars[cars.holder_type.eq("company")]

    # No car and no id is lost or doubled, and the frame has the columns of the former order and the main car.
    former = _run(frames, tmp_path, **OFF)[0]
    assert cars.household_id.tolist() == former.household_id.tolist()
    assert list(cars.columns) == [*former.columns, hh.OWNER_MAIN_CAR]
    assert not {"car_slot", "owner_age", "ags8", "marque_group"} & set(cars.columns)
    assert cars.vehicle_id.is_unique
    assert (cars.vehicle_id.str.split(":").str[0] == cars.owner_id.astype(str)).all()
    assert (cars.owner_id.map(persons.household_id) == cars.household_id).all()
    assert set(cars.type_id) <= set(types.type_id) and types.type_id.is_unique

    # The company cars go to the licensed workers of the household.
    assert set(cars.holder_type) == {"private", "company", "other"} and len(company) > 60
    able = persons.has_license & persons.employed
    with_worker = company[company.household_id.isin(persons.household_id[able])]
    workers = able.groupby(persons.household_id).sum()
    enough = with_worker.groupby("household_id").vehicle_id.transform("size") <= with_worker.household_id.map(workers)
    assert enough.sum() > 40 and with_worker.owner_id[enough].map(able).all()

    # Each holder has the drive types of its own tables: in these districts company cars are electric several times as often.
    electric = cars.powertrain.isin(["bev", "phev"]).groupby(cars.holder_type).mean()
    assert electric["company"] > 3 * electric["private"]

    # The marque of the site is still there after the series were matched to the ages, but for the counted cars.
    marques = ft.load_site_marques(DATA_PATH)
    listed = company[company.owner_id.map(register.work_site_id).isin(marques)]
    assert len(listed) > 25
    without_series = report["holder_first"]["draws"]["company"]["model_series"]["cars_without_a_series_of_the_marques"]
    of_marque = [brand in marques[site] for brand, site in zip(listed.brand, listed.owner_id.map(register.work_site_id))]
    matched = report["model_age"]["marque_groups"]
    assert without_series <= len(listed) - sum(of_marque) <= without_series + matched["to_all_marques_for_their_age"] < 0.3 * len(listed)
    assert matched["cars"] == len(listed) and matched["moved"] > 0


def test_every_owner_has_one_main_car_the_first_company_car_or_else_the_first_car(active_with_routing_cars, frames):
    vehicles, _, report = active_with_routing_cars
    assert vehicles.owner_main_car.dtype == bool
    assert set(vehicles.owner_id) == set(frames["synthesis.population.enriched"].person_id)

    several = company_not_first = 0
    for _, cars in vehicles.groupby("owner_id"):
        # The number at the end of the id is the car's place among the cars of the owner.
        holders = cars.set_index("vehicle_id").holder_type.sort_index()
        company = holders.index[holders.eq("company")]
        assert cars.vehicle_id[cars.owner_main_car].tolist() == [(company if len(company) else holders.index)[0]]
        several += len(cars) > 1
        company_not_first += len(company) > 0 and company[0] != holders.index[0]
    assert company_not_first > 5
    assert vehicles.owner_main_car[vehicles.type_id.eq("default_car")].all()

    not_driven = vehicles[~vehicles.owner_main_car]
    assert report["holder_first"]["main_cars"] == {
        "owners_of_several_cars": several, "cars_not_driven": len(not_driven),
        "company_cars_not_driven": int(not_driven.holder_type.eq("company").sum())}


def test_the_report_counts_every_car_once(active):
    cars, _, report = active
    first, holders = report["holder_first"], cars.holder_type.value_counts().to_dict()
    assert first["draw"]["holders"]["sampled"] == holders
    draws = first["draws"]
    assert (draws["private"]["cars"], draws["company"]["cars"]) == (len(cars) - holders["company"], holders["company"])
    owners = first["owners"]
    assert owners["to_employed_licensed"] + owners["fallback_no_candidate"] + owners[
        "fallback_more_cars_than_candidates"] == holders["company"]
    assert first["marques"]["company_cars"] == holders["company"]
    for name, draw in draws.items():
        # Every fallback of the draw has its count. MiD codes no motorhomes, and all three districts have private figures.
        assert sum(row["cars"] for row in draw["margins"]["drive_type_by_source"].values()) == draw["cars"]
        without_ratio = draw["segments_without_a_size_ratio"]
        of_draw = cars[cars.holder_type.eq("company") == (name == "company")]
        assert "wohnmobile" in without_ratio["segments"]
        assert without_ratio["cars"] == of_draw.segment.isin(without_ratio["segments"]).sum()
        assert draw["cars_in_districts_without_private_figures"] == 0
    registration = report["holder"]["registration"]
    assert registration["estimated"] + registration["unestimated"] == len(cars)
    assert sum(cell["households"] for name, cell in report["holder"]["company_counts"].items()
               if name.startswith("mid")) == cars.household_id.nunique()
    assert holder_first.RULE_FILE in first["tables"] and ft.SITE_MARQUES_TABLE in first["tables"]


def test_a_high_share_of_missing_figures_is_a_warning(frames, tmp_path, monkeypatch, caplog):
    load_fuel, load_sizes = ft.load_kreis_fuel, ft.load_segment_by_holder

    def braunschweig_without_private_figures(*args, **kwargs):
        table = load_fuel(*args, **kwargs)
        if kwargs.get("holder") == "private":
            table.loc[table.kreis_ags5.eq(BRAUNSCHWEIG[:5]), "source"] = ft.SOURCE_REGISTERED
        return table

    monkeypatch.setattr(ft, "load_kreis_fuel", braunschweig_without_private_figures)
    monkeypatch.setattr(ft, "load_segment_by_holder", lambda *a: load_sizes(*a).assign(supported=lambda t: t.segment.eq("sportwagen")))
    _, _, report = _run(frames, tmp_path)
    for name, draw in report["holder_first"]["draws"].items():
        assert draw["cars_in_districts_without_private_figures"] > 0
        for count in ("segments_without_a_size_ratio", "cars_in_districts_without_private_figures"):
            tag = f"[vehicles.household.{name}.{count}]"
            assert [record.levelname for record in caplog.records if tag in record.getMessage()] == ["WARNING"], tag


def test_the_order_of_the_rows_changes_no_car(active, frames, tmp_path):
    register = frames[hh.REGISTER_STAGE]["register"]
    shuffled = {**frames, "synthesis.population.enriched": frames["synthesis.population.enriched"].sample(frac=1, random_state=3),
                hh.REGISTER_STAGE: {"register": register.sample(frac=1, random_state=4)}}
    pd.testing.assert_frame_equal(_run(shuffled, tmp_path)[0], active[0])


def test_the_marques_have_a_switch_of_their_own(active, frames, tmp_path):
    cars, _, report = _run(frames, tmp_path, **{MARQUES_SWITCH: False})
    assert "marques" not in report["holder_first"] and "marque_groups" not in report["model_age"]
    # Holder and owner do not depend on it, nor does the segment, which is drawn before the series.
    same = ["vehicle_id", "holder_type", "segment", "powertrain"]
    pd.testing.assert_frame_equal(cars[same], active[0][same])
    assert not cars.model.equals(active[0].model)


def test_the_former_order_does_not_use_the_new_module(frames, tmp_path, monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("the switch is off")

    for name in ("read_rule", "work_classes", "draw_holders", "assign_company_car_owners", "marque_groups"):
        monkeypatch.setattr(holder_first, name, fail)
    without_register = {name: frame for name, frame in frames.items() if name != hh.REGISTER_STAGE}
    former = {**OFF, DISTRICT_SHARES_SWITCH: False, CITIES_SWITCH: False}
    (cars, types, report), again = (_run(without_register, tmp_path, **former) for _ in range(2))
    pd.testing.assert_frame_equal(cars, again[0])
    pd.testing.assert_frame_equal(types, again[1])
    assert "holder_first" not in report


class _Drawn(Exception):
    """Ends the stage at its last draw."""


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("order, n_draws", [({}, 2), (OFF, 1)], ids=["holder first", "former order"])
def test_every_draw_gets_the_switch_of_the_district_shares(frames, tmp_path, monkeypatch, order, n_draws, on):
    received = []

    def draw(cars, *_args, **settings):
        received.append(settings["district_shares_after_place_factors"])
        if len(received) == n_draws:
            raise _Drawn
        return cars.assign(segment="suv"), pd.DataFrame({"type_id": ["suv"]}), {}

    monkeypatch.setattr(hh.fleet, "sample_fleet", draw)
    with pytest.raises(_Drawn):
        _run(frames, tmp_path, **order, **({} if on else {DISTRICT_SHARES_SWITCH: False}))  # on is the default
    assert received == [on] * n_draws


def _two_cells(homes):
    """An electric grid with 5 % electric cars in the west and 30 % in the east; the homes at both ends lie in no cell."""
    points = homes.to_crs("EPSG:3857").geometry
    west, middle, east = points.x.quantile([0.05, 0.5, 0.95])
    return pd.DataFrame({"cell_id": ["west", "east"], "ev_share": [0.05, 0.3], "minx": [west, middle], "maxx": [middle, east],
                         "miny": points.y.min() - 1, "maxy": points.y.max() + 1, "suppressed": False})


def _draws_with_a_grid(frames, path, **config):
    """The cars that reach the draws, the cars whose grid factor was counted as (primary, fallback), and the report."""
    received, counted, sample = [], [], hh.fleet.sample_fleet
    count = hh.fleet.PowertrainModel.log_fallback_rate

    def draw(cars, *args, **settings):
        received.append(cars.copy())
        return sample(cars, *args, **settings)

    def counts(model, *args):
        counted.append((model._grid_primary, model._grid_fallback))
        return count(model, *args)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ft, "load_ev_grid", lambda *_: _two_cells(frames["synthesis.population.spatial.home.locations"]))
        patch.setattr(hh.fleet, "sample_fleet", draw)
        patch.setattr(hh.fleet.PowertrainModel, "log_fallback_rate", counts)
        report = _run(frames, path, **config)[2]
    return pd.concat(received).sort_index(), tuple(np.sum(counted, axis=0)), report


def test_the_cities_of_company_fleets_get_no_grid_factor(frames, tmp_path):
    # Two runs of the stage (about 7 s each), because the counters of the factor exist only in a real draw.
    grid = ["grid_ev_share", "gemeinde_grid_mean"]
    off, counted_off, report_off = _draws_with_a_grid(frames, tmp_path, **{CITIES_SWITCH: False})
    on, counted_on, report_on = _draws_with_a_grid(frames, tmp_path)  # on is the default
    in_a_city = on.kreis_ags5.isin(["03101", "03103"])
    in_a_cell = off.grid_ev_share.notna()

    # The former state: cells with very different shares in every district, and homes outside the grid are a fallback.
    assert (off.groupby("kreis_ags5").grid_ev_share.nunique() == 2).all() and off.gemeinde_grid_mean.notna().all()
    assert counted_off == (in_a_cell.sum(), (~in_a_cell).sum()) and (~in_a_cell).sum() > 50
    assert "grid_factor_not_applied" not in report_off

    # No value reaches the draw for the two cities; the other district keeps its shares and its mean.
    assert on.loc[in_a_city, grid].notna().sum().tolist() == [0, 0]
    pd.testing.assert_frame_equal(on.loc[~in_a_city, grid].astype(float), off.loc[~in_a_city, grid])
    # They are counted apart, and neither as a car with the factor nor as a fallback of it.
    assert report_on["grid_factor_not_applied"] == on.kreis_ags5[in_a_city].value_counts().to_dict()
    assert counted_on == ((in_a_cell & ~in_a_city).sum(), (~in_a_cell & ~in_a_city).sum())


# ------------------------------------------------------------------------------------------------ token


def test_the_token_follows_the_tables_of_the_switch_only_while_it_is_active(tmp_path, monkeypatch):
    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "local")
    monkeypatch.setattr(synpp_tokens, "source_token", lambda *_args, **_kwargs: {})
    derived = tmp_path / ft.KBA_SUBDIR
    shutil.copytree(Path(DATA_PATH) / ft.KBA_SUBDIR, derived)

    def inputs(**config):
        return hh.validate(_Context({**SETTINGS, "data_path": str(tmp_path), **config}))["fleet_inputs"]

    active, without_marques, former = inputs(), inputs(**{MARQUES_SWITCH: False}), inputs(**OFF)
    assert active.keys() - without_marques.keys() == {ft.SITE_MARQUES_TABLE}
    assert without_marques.keys() - former.keys() == {
        holder_first.RULE_FILE, *ft.PRIVATE_MARGIN_TABLES, ft.SEGMENT_BY_HOLDER_TABLE}

    rule = derived / holder_first.RULE_FILE
    content = json.loads(rule.read_text(encoding="utf-8"))
    content["terms"]["intercept"] += 0.1
    rule.write_text(json.dumps(content), encoding="utf-8")
    assert inputs()[rule.name] != active[rule.name]
    assert inputs(**OFF) == former

    for name, builder in ((rule.name, "build_srv_company_car_rule.py"), (ft.PRIVATE_FUEL_TABLE, "build_household_fleet_margins.py"),
                          (ft.SITE_MARQUES_TABLE, "git restore")):
        (derived / name).rename(derived / "absent")
        with pytest.raises(FileNotFoundError, match=builder):
            inputs()
        (derived / "absent").rename(derived / name)
