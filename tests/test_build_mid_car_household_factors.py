"""How kinds of cars go with households and their use, from MiD 2023 (#929): the selection, the factors, the lifts, the files.

The synthetic survey crosses every car class with every day class and balances the other traits, one car per household, so that
nothing depends on anything until a weight says so. ``certainty`` is how often the day of the person tells the use of the car:
below 1 the factors of the day are too weak for the kilometres of the cars, which is what the strength repairs.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
from braunschweig.synthesis.vehicles import car_matching as cm
from scripts import build_mid_car_household_factors as builder

DATA_PATH = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
FILES = ("MiD2023_Autos.csv", "MiD2023_Wege.csv", "MiD2023_Personen.csv")

DRIVE_CODE = {"petrol": 1, "diesel": 2, "hybrid": 3, "phev": 4, "bev": 5}
BUILD_YEAR = {"0_4": 2021, "5_9": 2015, "10_14": 2011, "15_19": 2006, "20_plus": 2000}
SEGMENT_CODE = {"small": 2, "compact": 3, "larger": 7, "van": 12}
DAY_KM = {"none": 0.0, "home_10": 8.0, "home_25": 20.0, "home_50": 40.0, "home_100": 80.0, "home_more": 160.0,
          "work_10": 8.0, "work_25": 20.0, "work_50": 40.0, "work_100": 80.0, "work_more": 160.0}
FAR = ("home_100", "home_more", "work_100", "work_more")


def _car(household, car=1, *, weight=1.0, weekday=2, holiday=0, km=10.0, drive=1, year=2015, segment=3, persons=1, cars=1,
         status=3, area=71, building=1, holder=1):
    return {"H_ID": household, "A_ID": car, "A_GEW": weight, "ST_WOTAG": weekday, "feiertag": holiday, "geskm": km,
            "A_ANTRIEB": drive, "A_BAUJ": year, "seg_kba": segment, "H_GR": persons, "H_ANZAUTO": cars, "oek_status": status,
            "RegioStaR7": area, "haustyp": building, "A_HALTER": holder}


def _trip(person, household, km, *, purpose=7, car=1, role=1, regular_business=0):
    return {"HP_ID": person, "H_ID": household, "W_RBW": regular_business, "W_ZWECK": purpose, "wegkm_imp": km, "W_WAUTO": car,
            "pkw_fmf": role}


def _person(person, household, *, licence=1, age=40):
    return {"HP_ID": person, "H_ID": household, "P_FS_PKW": licence, "HP_ALTER": age}


def _survey(weigh, certainty=1.0):
    """``cars``, ``trips`` and ``persons`` of 13,200 car and household kinds, once per use of the car (near and far).

    ``weigh(rows)`` gives the weight of a kind. ``rows`` has the labels of the classes and ``far``, the true use of the car.
    """
    others = [(house, persons, (house + persons) % 3) for house in range(3) for persons in range(4)]
    kinds = pd.DataFrame([(*car, day, *other) for car in itertools.product(cm.DRIVES, cm.AGES, cm.SIZES) for day in cm.DAYS
                          for other in others], columns=["drive", "age", "size", "day", "house", "persons", "cars"])
    rows = pd.concat([kinds.assign(far=far) for far in (True, False)], ignore_index=True)
    rows["weight"] = np.where(rows.day.isin(FAR) == rows.far, certainty, 1 - certainty) * weigh(rows)
    rows = rows[rows.weight > 0].reset_index(drop=True)
    number = np.arange(1, len(rows) + 1)
    rng = np.random.default_rng(5)
    day_km = rows.day.map(DAY_KM)
    # A certain day is the day of the car, with every second very far car below 150 km. Else the car has a use of its own.
    if certainty == 1:
        use = day_km.where(day_km < 160, np.where(number % 2, 120.0, 180.0))
    else:
        use = np.where(rows.far, rng.choice([80.0, 120.0, 180.0], len(rows)), 12.0)
    cars = pd.DataFrame({
        "H_ID": number, "A_ID": 1, "A_GEW": rows.weight, "ST_WOTAG": 1 + number % 5, "feiertag": 0, "geskm": use,
        "A_ANTRIEB": rows.drive.map(DRIVE_CODE), "A_BAUJ": rows.age.map(BUILD_YEAR), "seg_kba": rows["size"].map(SEGMENT_CODE),
        "H_GR": rows.persons + 1, "H_ANZAUTO": rows.cars + 1, "oek_status": rng.integers(1, 6, len(rows)),
        "RegioStaR7": rng.integers(71, 78, len(rows)), "haustyp": rows.house.map({0: 1, 1: 3, 2: 95}),
        "A_HALTER": np.array([1, 2, 101])[number % 3]})
    trips = pd.DataFrame({"HP_ID": number, "H_ID": number, "W_RBW": 0, "W_ZWECK": np.where(rows.day.str.startswith("work"), 1, 7),
                          "wegkm_imp": day_km, "W_WAUTO": 1, "pkw_fmf": 1})[day_km > 0]
    persons = pd.DataFrame({"HP_ID": number, "H_ID": number, "P_FS_PKW": 1, "HP_ALTER": 40})
    return cars, trips, persons


def _far_diesel(rows):
    """Diesel is three times as likely for ``work_more``, and nothing else depends on anything."""
    return np.where((rows.drive == "diesel") & (rows.day == "work_more"), 3.0, 1.0)


def _without(survey, drop, keep=0):
    """The survey without the cars of the mask, but for the first ``keep`` of them."""
    cars, trips, persons = survey
    return cars[~drop | (drop.cumsum() <= keep)], trips, persons


def _cells(factors):
    return factors.set_index(["car_attribute", "car_class", "trait", "trait_class"])["factor"]


@pytest.fixture(scope="module")
def far_diesel():
    return _survey(_far_diesel)


def test_a_car_gets_the_day_of_its_driver_or_of_the_licensed_adult_with_the_longest_day_left():
    cars = pd.DataFrame([
        _car(1, 1, cars=3), _car(1, 2, cars=3), _car(1, 3, cars=3),    # driven by 12, by nobody, by nobody
        _car(2, km=30.0),                                    # driven by somebody whose licence was not asked
        _car(3, 1, cars=2, km=0.0), _car(3, 2, cars=2, year=9999),    # the driver of the car without a build year has a car already
        _car(4), _car(5, building=4, persons=6),             # nobody may drive; a passenger only
        _car(10, weekday=6), _car(11, holiday=1), _car(12, km=9995.0), _car(13, year=2024), _car(14, drive=99),
        _car(15, segment=95), _car(16, area=99), _car(17, status=99)]).sample(frac=1.0, random_state=1)
    trips = pd.DataFrame([
        _trip(11, 1, 20.0, car=1), _trip(12, 1, 30.0, car=1, role=3, purpose=1), _trip(12, 1, 30.0, car=706, role=706),
        _trip(13, 1, 5.0, car=706, role=706), _trip(14, 1, 70.0, car=1, role=2),
        _trip(21, 2, 30.0, purpose=2), _trip(31, 3, 80.0, car=2), _trip(41, 4, 9.0, car=706, role=706),
        _trip(51, 5, 60.0, role=2, purpose=1), _trip(61, 99, 500.0),
        # Summary records of regular business trips: neither a longer day nor a day at work nor a driver.
        _trip(13, 1, 300.0, purpose=2, car=701, role=701, regular_business=1),
        _trip(11, 1, 150.0, purpose=1, car=2, regular_business=1)]).sample(frac=1.0, random_state=2)
    persons = pd.DataFrame([
        _person(11, 1), _person(12, 1), _person(13, 1), _person(14, 1, age=17), _person(21, 2, licence=206), _person(31, 3),
        _person(41, 4, licence=2), _person(51, 5), _person(61, 99)]).sample(frac=1.0, random_state=3)

    survey, audit, _ = builder.select_cars(cars, trips, persons)

    found = survey.set_index(["hh", "car"])
    assert found.day.to_dict() == {(1, 1): "work_100", (1, 2): "home_25", (1, 3): "home_10", (2, 1): "home_50", (3, 1): "none",
                                   (4, 1): "none", (5, 1): "work_100"}
    # Only a driver takes a car to work, and only a trip that ends at the workplace does.
    assert found.work_day.to_dict() == {key: "under_50" if key == (1, 1) else "other" for key in found.index}
    assert found.loc[(5, 1), ["house", "persons", "cars"]].tolist() == ["unknown", "4_plus", "1"]
    assert list(audit["cars"].values()) == [16, 15, 14, 13, 11, 10, 9, 8, 7]
    assert audit["person_of_the_car"] == {"driver": 2, "licensed_adult_without_a_car": 3, "nobody": 2}
    assert audit["cars_that_drove_without_a_recorded_driver"] == {"licensed_adult_without_a_car": 3, "nobody": 1}
    assert audit["regular_business_trips_left_out"] == {"records": 2, "of": 11}


def test_the_factor_of_the_one_dependency_is_found_and_all_others_are_one(far_diesel):
    factors, lifts, header, _ = builder.build(*far_diesel)

    cells = _cells(factors)
    assert 2.6 < cells.pop(("drive", "diesel", "day", "work_more")) < 3.4
    assert cells.between(0.9, 1.1).all() and len(cells) == 14 * 21 - 1
    assert header["fit"]["largest_gap"] < 0.001 and header["pooled"]["pools"] == []
    # Every drive type has 2,640 cars and diesel 480 more. Of the seven parts of a far day at work three are diesel.
    far = lifts[lifts.day_km_class == "150_plus"].set_index("drive").lift
    assert far["diesel"].between(3 / 7 / (3120 / 13680) * 0.93, 3 / 7 / (3120 / 13680) * 1.07).all()
    assert far["bev"].between(1 / 7 / (2640 / 13680) * 0.93, 1 / 7 / (2640 / 13680) * 1.07).all()
    assert len(lifts) == 400
    shares = header["work_lifts"]["drive_shares_by_day_km_class"]
    assert list(shares) == list(cm.WORK_DAYS_FROM_KM)
    assert shares["150_plus"] == pytest.approx({drive: 3 / 7 if drive == "diesel" else 1 / 7 for drive in cm.DRIVES}, abs=1e-4)


def test_what_the_area_explains_is_no_factor():
    """In a third of the cars, those of rural areas, diesel and long days are both eight times as likely, but not together."""
    cars, trips, persons = _survey(lambda rows: 1.0)
    row = cars.H_ID - 1
    rural = (row + row // 12) % 3 == 0    # in each combination of a car and a day, and in each class of the other traits
    far = cars.H_ID.isin(trips[trips.wegkm_imp >= 80].H_ID)
    cars = cars.assign(RegioStaR7=np.where(rural, 77, 71),
                       A_GEW=np.where(rural & cars.A_ANTRIEB.eq(2), 8.0, 1.0) * np.where(rural & far, 8.0, 1.0))

    factors, *_ = builder.build(cars, trips, persons)

    # Without the area diesel has (64 + 2) / 3 parts of the long days against (8 + 2) / 3: a factor of 22 / (10 / 3) ** 2 = 2.
    assert _cells(factors)["drive"].xs("day", level="trait").between(0.9, 1.1).all()


@pytest.mark.parametrize("column, code, name", [
    ("haustyp", 95, "house unknown"), ("H_GR", 2, "persons 2"), ("H_ANZAUTO", 3, "cars 3_plus")])
def test_a_thin_cell_of_the_household_is_refused_by_name(far_diesel, column, code, name):
    cars = far_diesel[0]
    thin = _without(far_diesel, cars.A_ANTRIEB.eq(5) & cars[column].eq(code), keep=29)
    with pytest.raises(ValueError, match=f"drive bev x {name}: 29 households"):
        builder.build(*thin)


def test_a_thin_day_shares_one_factor_with_the_next_shorter_day(far_diesel):
    cars, trips, _ = far_diesel
    km = cars.H_ID.map(trips.set_index("HP_ID").wegkm_imp)
    works = cars.H_ID.isin(trips[trips.W_ZWECK == 1].HP_ID)
    bev = cars.A_ANTRIEB.eq(5)

    factors, lifts, header, _ = builder.build(*_without(far_diesel, bev & works & km.eq(160), keep=29))

    cells = _cells(factors)
    shared = cells["drive", "bev", "day"][["work_100", "work_more"]]
    # 240 and 29 battery-electric cars where petrol has twice 240. Left alone the cells would have 1 and 0.12.
    assert shared.nunique() == 1 and shared.between(269 / 480 * 0.93, 269 / 480 * 1.07).all()
    assert {"car_attribute": "drive", "car_class": "bev", "trait": "day", "trait_classes": ["work_100", "work_more"]} in \
        header["pooled"]["pools"]
    published = factors[factors.car_class.eq("bev") & factors.trait_class.isin(["work_100", "work_more"])]
    assert (published.cars == 270).all() and (published.households == 270).all()
    # Cars driven to work: 29 battery-electric ones from 100 km on share with the 240 of 50 to 100 km. Petrol takes the rest,
    # so no column gives the thin cell away.
    shares = pd.DataFrame(header["work_lifts"]["drive_shares_by_day_km_class"])
    pooled = shares.loc["bev", ["50_to_100", "100_to_150", "150_plus"]]
    assert pooled.nunique() == 1 and pooled.iloc[0] == pytest.approx(269 / (3 * 480 + 240 + 3 * 240 + 269), abs=1e-4)
    assert shares.sum().to_numpy() == pytest.approx(1, abs=1e-9)
    assert shares.loc["diesel", "150_plus"] > shares.loc["hybrid", "150_plus"] > pooled.iloc[0]

    with pytest.raises(ValueError, match="drive bev x day work_10: 29 households"):
        builder.build(*_without(far_diesel, bev & works & km.eq(8), keep=29))


def test_the_share_of_diesel_by_holder_counts_the_known_holders_and_refuses_a_thin_cell(far_diesel):
    cars, trips, persons = far_diesel
    company_diesel = cars.A_HALTER.eq(2) & cars.A_ANTRIEB.eq(2)
    heavier = cars.assign(A_GEW=cars.A_GEW * np.where(company_diesel, 2.0, 1.0))

    work = builder.build(heavier, trips, persons)[2]["work_lifts"]

    # Diesel has three of seven parts of the far days at work, and twice the weight among the company cars.
    far = {holder: cells["150_plus"] for holder, cells in work["diesel_by_holder_and_day_km_class"].items()}
    assert {holder: cell["diesel_share"] for holder, cell in far.items()} == pytest.approx(
        {"private": 3 / 7, "company": 6 / 10}, abs=0.01)
    assert {cell["households"] for cell in far.values()} == {200}
    assert work["share_with_a_known_holder"] == pytest.approx(2 / 3, abs=0.03)

    works = cars.H_ID.isin(trips[trips.W_ZWECK == 1].HP_ID)
    thin = _without(far_diesel, company_diesel & works & cars.geskm.eq(180), keep=29)
    with pytest.raises(ValueError, match="diesel x holder company x work_day 150_plus: 29 households"):
        builder.build(*thin)


def test_a_car_class_the_survey_does_not_hold_gets_its_lift_from_the_factors(far_diesel):
    cars = far_diesel[0]
    old_small_bev = cars.A_ANTRIEB.eq(5) & cars.A_BAUJ.eq(2000) & cars.seg_kba.eq(2)
    _, lifts, header, _ = builder.build(*_without(far_diesel, old_small_bev))

    found = lifts[(lifts.day_km_class == "150_plus") & (lifts.drive == "bev")].set_index(["age", "size"]).lift
    assert abs(found["20_plus", "small"] / found["20_plus", "compact"] - 1) < 0.1
    assert header["work_lifts"]["car_classes_not_in_the_survey"] == 1


# ------------------------------------------------------------------------------------------------ strength and files


def _uses(rows):
    """Diesel, battery-electric and new cars are driven far, old ones are not."""
    odds = rows.drive.map({"diesel": 3.0, "bev": 2.0}).fillna(1.0) * rows.age.map({"0_4": 2.0, "20_plus": 0.5}).fillna(1.0)
    return np.where(rows.far, odds, 1.0)


def _write(folder, survey):
    folder.mkdir()
    for name, frame in zip(FILES, survey):
        frame.assign(unused="\xe4").to_csv(folder / name, index=False, encoding="latin-1")
    return folder


def _run(source, out, seed=3):
    # Eleven strengths are tried, some five seconds. A smaller population does not tell neighbouring strengths apart.
    return builder.write(source, out, seed=seed, populations=1, population_size=20_000)


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("factors")
    source = _write(folder / "mid", _survey(_uses, certainty=0.9))
    _run(source, folder / "data")
    return source, folder / "data"


def test_the_files_hold_the_strength_that_gives_the_kilometres_and_a_second_run_writes_the_same_bytes(written, tmp_path):
    source, data = written
    factors, lifts = cm.read_factors(data), cm.read_work_lifts(data)

    # A day that is right in 90 % of the cases weakens the link to the use of the car twice, in the factors and in the exchange:
    # 1 / (2 * 0.9 - 1) ** 2 = 1.6 for a weak link, more for a strong one.
    assert 1.6 <= factors.strength <= 2.2
    assert set(factors.log) == set(itertools.product(cm.CAR_CLASSES, cm.TRAIT_CLASSES))
    assert factors.log["drive", "day"][cm.DRIVES.index("diesel"), cm.DAYS.index("work_more")] > 0.4
    assert list(lifts.columns) == ["drive", "age", "size", "day_km_class", "lift"] and len(lifts) == 400

    _run(source, tmp_path)
    for name in (cm.FACTORS_FILE, cm.WORK_LIFTS_FILE):
        assert (tmp_path / KBA_SUBDIR / name).read_bytes() == (data / KBA_SUBDIR / name).read_bytes()


def test_a_strength_outside_the_limits_stops_the_script_before_it_writes(tmp_path):
    # The day is the use of the car: the factors are right as they are.
    source = _write(tmp_path / "mid", _survey(_uses, certainty=1.0))
    with pytest.raises(ValueError, match="strength 1.0 is outside 1.6 to 2.2") as stop:
        _run(source, tmp_path / "data")
    assert "diesel_to_petrol" in str(stop.value) and not (tmp_path / "data").exists()


@pytest.mark.parametrize("file, reader, change, message", [
    (cm.FACTORS_FILE, cm.read_factors, lambda lines: lines[:-1], "cars,3_plus"),
    (cm.FACTORS_FILE, cm.read_factors, lambda lines: lines[:-1] + [lines[-2]], "size,van,cars,2"),
    (cm.FACTORS_FILE, cm.read_factors, lambda lines: [lines[0].replace('"strength":', '"other":'), *lines[1:]], "strength"),
    (cm.WORK_LIFTS_FILE, cm.read_work_lifts, lambda lines: lines[:-1] + [lines[-1].rsplit(",", 1)[0] + ",0"], "lift"),
], ids=["missing cell", "double cell", "no strength", "lift of 0"])
def test_a_damaged_file_is_refused(written, tmp_path, file, reader, change, message):
    lines = (written[1] / KBA_SUBDIR / file).read_text(encoding="utf-8").splitlines()
    (tmp_path / KBA_SUBDIR).mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="build_mid_car_household_factors"):
        reader(tmp_path)
    (tmp_path / KBA_SUBDIR / file).write_text("\n".join(change(lines)) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        reader(tmp_path)


def test_the_committed_files_are_readable_supported_and_hold_the_best_strength():
    factors, lifts = cm.read_factors(DATA_PATH), cm.read_work_lifts(DATA_PATH)
    path = DATA_PATH / KBA_SUBDIR
    header, other = (json.loads((path / name).read_text(encoding="utf-8").splitlines()[0].lstrip("# "))
                     for name in (cm.FACTORS_FILE, cm.WORK_LIFTS_FILE))
    table = pd.read_csv(path / cm.FACTORS_FILE, comment="#")

    # The survey is restricted: no cell under 30 households, and no count from which one can be derived.
    assert (table.households >= 30).all() and (table[["cars", "households"]] % 10 == 0).all().all()
    assert set(header["sha256"]) == set(FILES) and header["sha256"] == other["sha256"]
    trial = pd.DataFrame(header["strength_trial"]["ratios"]).set_index("cars").loss.dropna()
    assert float(trial.astype(float).idxmin()) == factors.strength and 1.6 <= factors.strength <= 2.2
    shares = pd.DataFrame(other["drive_shares_by_day_km_class"])
    assert set(shares.index) == set(cm.DRIVES) and list(shares.columns) == list(cm.WORK_DAYS_FROM_KM)
    assert (shares > 0).all().all() and shares.sum().to_numpy() == pytest.approx(1, abs=1e-9)
    # A thin cell has the same share as the class it shares with.
    for pool in other["pooled"]["pools"]:
        if pool["car_attribute"] == "drive":
            assert shares.loc[pool["car_class"], pool["trait_classes"]].nunique() == 1
    by_holder = {holder: pd.DataFrame(cells).T for holder, cells in other["diesel_by_holder_and_day_km_class"].items()}
    assert set(by_holder) == {"private", "company"} and 0 < other["share_with_a_known_holder"] < 1
    for cells in by_holder.values():
        assert list(cells.index) == list(cm.WORK_DAYS_FROM_KM) and cells.diesel_share.between(0, 1, inclusive="neither").all()
        assert (cells.households >= 60).all() and (cells.households % 10 == 0).all()
    assert len(lifts) == 400
