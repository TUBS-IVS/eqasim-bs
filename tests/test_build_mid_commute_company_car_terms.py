"""The odds of a company car on a far way to work, from MiD 2023 (#917): which trips count, terms, errors, and the region.

The synthetic surveys have known odds: every cell of status and length (and of workplace group and home district in the
region) holds a household with a company car and one with a private car, weighted with the probability of the cell and its
complement. The figures pinned for the restricted surveys are own evaluations of them. They guard the script; they validate
nothing.
"""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.special import expit

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
from scripts import build_mid_commute_company_car_terms as builder
from scripts import build_srv_company_car_rule as residents
from tests import test_build_srv_company_car_rule as region

DATA_PATH = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
#: The restricted MiD 2023 raw files; ``EQASIM_MID_SMOKE_DIR`` points to them outside the registry folder.
MID_DIR = Path(os.environ.get("EQASIM_MID_SMOKE_DIR") or DATA_PATH / "braunschweig" / "popsim" / "mid2023_raw")
MISSING_MID = [name for name in ("MiD2023_Wege.csv", "MiD2023_Autos.csv") if not (MID_DIR / name).is_file()]

STATUS = {1: "very_low", 2: "low", 3: "medium", 4: "high", 5: "very_high"}
INTERCEPT, STATUS_ODDS = -1.5, {1: -0.4, 2: -0.2, 3: 0.0, 4: 0.3, 5: 0.9}
#: Two ways per class of ``shape``, among them both sides of the limit of 75 km.
WAYS_KM = (0.5, 4.9, 5.0, 9.0, 10.0, 19.0, 20.0, 29.99, 30.0, 39.0, 40.0, 49.0, 50.0, 74.99, 75.0, 180.0)
FAR_ODDS = 1.2
#: ``kernwo`` of the four copies of every cell: Monday, twice Tuesday to Thursday, Friday.
DAYS = (1, 2, 2, 3)


def _far(km):
    return FAR_ODDS * (km >= 75)


def _trip(person, trip=1, *, purpose=1, start=1, km=10.0, role=1, car=1, day=2, rbw=0, status=3, weight=1.0, household=None):
    return {"HP_ID": person, "H_ID": household or person, "W_ID": trip, "W_GEW": weight, "W_RBW": rbw, "kernwo": day,
            "W_SO1": start if trip == 1 else 809, "W_ZWECK": purpose, "wegkm_imp": km, "pkw_fmf": role, "W_WAUTO": car,
            "oek_status": status}


def _car(household, holder=1, weight=1.0, car=1):
    return {"H_ID": household, "A_ID": car, "A_GEW": weight, "A_HALTER": holder}


def _write_national(folder, other_vehicles=0):
    """MiD files whose company odds factorise exactly into status and length, once per car and once per trip weight."""
    trips, cars, person = [], [], 0
    for day, status, km in itertools.product(DAYS, STATUS, WAYS_KM):
        by_car, by_trip = (expit(INTERCEPT + STATUS_ODDS[status] + scale * _far(km)) for scale in (1, 2))
        for holder, share, trip_share in ((2, by_car, by_trip), (1, 1 - by_car, 1 - by_trip)):
            person += 1
            trips.append(_trip(person, km=km, status=status, weight=trip_share, day=day))
            cars.append(_car(person, holder, share))
    # Company cars on far ways that must not count: a Sunday, and a way to work that does not start at home.
    for day, start, count in ((4, 1, 40), (2, 2, 40)):
        for _ in range(count):
            person += 1
            trips.append(_trip(person, km=90.0, day=day, start=start))
            cars.append(_car(person, holder=2))
    trips += [_trip(person + number, car=4) for number in range(1, other_vehicles + 1)]
    folder.mkdir()
    for name, rows in (("MiD2023_Wege.csv", trips), ("MiD2023_Autos.csv", cars)):
        # Every file in its own row order: trips and cars meet by their keys only.
        pd.DataFrame(rows).sample(frac=1.0, random_state=len(name)).to_csv(folder / name, index=False)
    return folder


def _write_region(folder):
    """SrV files with the odds of ``region`` and the same term of a far way as in the national survey."""
    households, persons, trips = [], [], []

    def add(home, status, group, km, odds, routed=True):
        for holder, share in ((2, expit(odds)), (1, 1 - expit(odds))):
            number = len(households) + 1
            households.append(region._household(number, home, status, region.HOME_WEIGHT[home] * share, [holder], [1]))
            persons.append({"HHNR": number, "PNR": 1, "V_ERW": 3 if group == "none" else 9})
            town = region.WORK_TRIP.get(group)
            # The routed length counts. A stated length counts only without one.
            ways = [(town or "03103000", 1 if town else 8, km if routed else 500.0, 1 if routed else 0, 1.0 if routed else km)]
            if group == "wob":
                # Another person: nearer to the same town, and a far way to a town that does not give the group.
                ways += [("03103000", 1, 2.0, 1, 2.0), ("03241001", 1, 300.0, 1, 300.0)]
            trips.extend({"HHNR": number, "PNR": person, "V_ZWECK": purpose, "V_ZIEL_AGS": ags, "GIS_LAENGE": gis,
                          "GIS_LAENGE_GUELTIG": valid, "V_LAENGE": stated}
                         for person, (ags, purpose, gis, valid, stated) in enumerate(ways, start=1))

    for number, (home, group, status) in enumerate(itertools.product(region.HOME, region.GROUP, region.STATUS)):
        odds = region.INTERCEPT + region.STATUS[status] + region.GROUP[group] + region.HOME[home]
        for km in (10.0, 50.0, 90.0) if group in region.WORK_TRIP else (90.0,):
            add(home, status, group, km, odds + (_far(km) if group in region.WORK_TRIP else 0.0), routed=number % 3 > 0)
    for _ in range(20):
        add("03101", 3, "bs", -5.0, 0.0, routed=False)    # a way without any length: 40 cars that must not count
    folder.mkdir()
    for name, rows in zip(region.SRV_FILES, (households, persons, trips)):
        pd.DataFrame(rows).sample(frac=1.0, random_state=len(name)).to_csv(
            folder / name, sep=";", decimal=",", encoding="cp1252", index=False)
    return folder


def _counts(node, path=""):
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        if isinstance(value, int) and not isinstance(value, bool):
            yield f"{path}/{key}", value
        yield from _counts(value, f"{path}/{key}")


def _assert_no_count_below_30(terms):
    """The surveys are restricted: no count of 1 to 29 persons or households is published or can be derived."""
    counts = {name: value for block in ("margins", "shape", "region", "audit") for name, value in _counts(terms[block], block)
              if name.endswith("/n_hh") or "/home_to_work/" in name or name.startswith("audit/region/")}
    assert len(counts) > 20 and not {name: value for name, value in counts.items() if 0 < value < 30}
    # The cars of a cell less its households are the households with several commuters. The effective number of households
    # without weights gives them, too.
    assert "n_cars" not in json.dumps(terms) and "n_eff_hh" not in terms["sensitivity"]["no_weight"]


def test_only_drives_from_home_to_the_own_workplace_on_a_weekday_count():
    trips = pd.DataFrame([
        _trip(1, day=1), _trip(1, 2, purpose=8, day=1), _trip(1, 3, day=1),    # to work twice, both times from home
        _trip(2, purpose=6), _trip(2, 2),                 # brings somebody on the way
        _trip(3, start=2),                                # the day starts elsewhere
        _trip(4, purpose=4), _trip(4, 2, purpose=8), _trip(4, 3),
        _trip(5, purpose=5), _trip(5, 2, purpose=9), _trip(5, 3),    # 9: the way back from the trip before
        _trip(6, purpose=2),                              # a business trip
        _trip(7, role=2),                                 # a passenger
        _trip(8, rbw=1),                                  # summary record of regular business trips
        _trip(9, day=4),                                  # weekend
        _trip(10, start=9, day=3),                        # start not known
    ]).sample(frac=1.0, random_state=1)

    drives = builder.drives_to_work(trips)

    found = drives.set_index(["HP_ID", "W_ID"])[["from_home", "weekday"]]
    assert found.apply(tuple, axis=1).to_dict() == {
        (1, 1): (True, True), (1, 3): (True, True), (2, 2): (False, True), (3, 1): (False, True), (4, 3): (True, True),
        (5, 3): (True, True), (9, 1): (True, False), (10, 1): (False, True)}
    with pytest.raises(ValueError, match="duplicate trip keys"):
        builder.drives_to_work(pd.concat([trips, trips.iloc[:1]]))


def test_a_person_counts_once_and_only_with_a_known_household_car_holder_and_status():
    drives = builder.drives_to_work(pd.DataFrame([
        _trip(1, km=12.0, car=2, weight=3.0, household=100), _trip(1, 2, purpose=8, household=100),
        _trip(1, 3, km=99.0, household=100),
        _trip(2, km=80.0, household=100),                 # another person of the household in its other car
        _trip(3, car=4), _trip(4, car=202), _trip(5, car=9), _trip(6), _trip(7), _trip(8), _trip(9, status=9)]))
    cars = pd.DataFrame([_car(100, holder=2, weight=0.5), _car(100, holder=1, weight=0.7, car=2),
                         _car(100, holder=2, weight=0.9, car=3), _car(3), _car(4), _car(5),
                         _car(6, holder=3), _car(7, holder=9), _car(8, holder=101), _car(9)])

    found, audit = builder.commute_cars(drives, cars)

    assert found.to_dict("records") == [
        {"hh": 100, "weight": 0.7, "trip_weight": 3.0, "company": 0, "status": "medium", "km": 12.0},
        {"hh": 100, "weight": 0.5, "trip_weight": 1.0, "company": 1, "status": "medium", "km": 80.0}]
    assert audit == {"persons": 9, "other_vehicle": 1, "car_not_asked_or_not_answered": 2, "household_car": 6,
                     "without_private_or_company_holder_or_status": 4, "retained": 2}
    # All cars of the household, also the one nobody drove to work, each with the longest way to work of the household.
    owned = builder.all_household_cars(found, cars)
    assert owned[["weight", "company", "km"]].to_dict("records") == [
        {"weight": 0.5, "company": 1, "km": 80.0}, {"weight": 0.7, "company": 0, "km": 80.0},
        {"weight": 0.9, "company": 1, "km": 80.0}]
    with pytest.raises(ValueError, match="1 trip.* car file does not have"):
        builder.commute_cars(drives, cars[cars["H_ID"] != 6])
    with pytest.raises(ValueError, match="wegkm_imp"):
        builder.commute_cars(drives.assign(wegkm_imp=0.0), cars)


def test_the_written_terms_return_known_odds(tmp_path):
    national, regional = _write_national(tmp_path / "mid"), _write_region(tmp_path / "srv")
    path = builder.build(national, regional, tmp_path / "out")

    assert path.name == "mid2023_company_car_commute_terms.json"
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["length_from_km"] == {"under_75_km": 0, "from_75_km": 75}
    assert written["audit"]["home_to_work"]["persons"] == len(DAYS) * len(STATUS) * len(WAYS_KM) * 2
    terms, far = written["terms"], pytest.approx({"under_75_km": 0.0, "from_75_km": FAR_ODDS}, abs=2e-6)
    assert terms["intercept"] == pytest.approx(INTERCEPT, abs=2e-6)
    assert terms["status"] == pytest.approx({STATUS[code]: value for code, value in STATUS_ODDS.items()}, abs=2e-6)
    assert terms["length"] == far
    assert {name: list(rules) for name, rules in written["holdout"].items()} == {
        "weight": ["status", "length"], "no_weight": ["status", "length"]}

    shape = pd.DataFrame(written["shape"]).set_index("from_km")
    assert list(shape.index) == [0, 5, 10, 20, 30, 40, 50, 75]
    for low, km in ((50, 50.0), (75, 75.0)):
        odds = INTERCEPT + _far(km) + np.array(list(STATUS_ODDS.values()))
        assert shape.loc[low, "share"] == pytest.approx(expit(odds).mean(), abs=2e-6)

    others = {name: row["length"] for name, row in written["sensitivity"].items()}
    assert others["trip_weight"]["from_75_km"] == pytest.approx(2 * FAR_ODDS, abs=2e-6)
    assert others["no_weight"]["from_75_km"] == pytest.approx(0.0, abs=2e-6)
    # One car per household here.
    assert others["all_household_cars"] == far
    assert written["sensitivity"]["all_household_cars"]["intercept"] == pytest.approx(INTERCEPT, abs=2e-6)
    # Both hold 40 more company cars on far ways than the terms of the model.
    assert min(others[name]["from_75_km"] for name in ("any_start", "every_day")) > FAR_ODDS + 0.5
    assert others["limits_40_and_75_km"]["from_40_km"] == pytest.approx(0.0, abs=2e-6)
    assert list(others["limits_20_and_50_km"]) == ["under_20_km", "from_20_km", "from_50_km"]
    # Kish: 16 households per status above 75 km, weighted with the probability of the cell and its complement.
    p = expit(INTERCEPT + 2 * FAR_ODDS + np.array(list(STATUS_ODDS.values())))
    effective = 40 ** 2 / (8 * (p ** 2 + (1 - p) ** 2).sum())
    assert written["sensitivity"]["trip_weight"]["n_eff_hh"]["from_75_km"] == pytest.approx(effective, abs=0.06)
    _assert_no_count_below_30(written)

    check = written["region"]
    assert check["length"] == far
    assert written["audit"]["region"]["cars_without_a_length_of_the_way"] == 40
    assert [row["from_km"] for row in check["shape"]] == [0, 40, 75]
    # The far term is the one of the region here, so with it as an offset the groups return to their known odds.
    cars, _ = builder.regional_cars(regional)
    without = residents.centre_home_district(residents.fit_terms(cars, residents.RULES["home_district"]), cars)
    centre = np.average(cars["home_district"].map(region.HOME), weights=cars["weight"])
    for name in ("wob", "bs", "sz", "other"):
        known = region.INTERCEPT + centre + region.GROUP[name]
        assert without["intercept"] + without["group"][name] + check["group_change"][name] == pytest.approx(known, abs=5e-6)
        assert check["group_change"][name] < -0.1


def test_the_standard_errors_have_households_as_clusters():
    rng = np.random.default_rng(3)
    households = pd.DataFrame({"hh": range(400), "weight": rng.uniform(0.2, 3.0, 400), "status": "medium",
                               "km": np.where(np.arange(400) < 250, 10.0, 90.0)})
    # Two cars per household, mostly of one holder, so that a household is worth less than two independent cars.
    households["company"] = (rng.random(400) < 0.3).astype(int)
    cars = pd.concat([households, households.assign(company=households["company"].where(rng.random(400) < 0.9, 0))],
                     ignore_index=True)

    terms, errors = builder.terms_and_errors(cars, builder.LENGTH_FROM_KM)

    near, far = (residents.company_share(cars[cars["km"] == km], "") for km in (10.0, 90.0))
    log_odds = [np.log(cell["share"] / (1 - cell["share"])) for cell in (near, far)]
    assert terms["intercept"] == pytest.approx(log_odds[0], abs=1e-4)
    assert terms["length"]["from_75_km"] == pytest.approx(log_odds[1] - log_odds[0], abs=1e-4)
    # With the length as the only term, the error of a log odds is that of the share over p (1 - p).
    error = [np.sqrt(400 / 399) * cell["se"] / (cell["share"] * (1 - cell["share"])) for cell in (near, far)]
    assert errors["intercept"] == pytest.approx(error[0], rel=1e-3)
    assert errors["length"]["from_75_km"] == pytest.approx(np.hypot(*error), rel=1e-3)


def test_a_class_without_support_and_a_small_count_raise(tmp_path):
    folder, regional = _write_national(tmp_path / "mid"), _write_region(tmp_path / "srv")
    trips = pd.read_csv(folder / "MiD2023_Wege.csv")
    trips[(trips["wegkm_imp"] < 75) | trips["HP_ID"].isin(trips["HP_ID"][trips["wegkm_imp"] >= 75].head(20))].to_csv(
        folder / "MiD2023_Wege.csv", index=False)
    with pytest.raises(ValueError, match="length from_75_km"):
        builder.build(folder, regional, tmp_path / "out")
    with pytest.raises(ValueError, match=r"counts below 30: \['other_vehicle'\]"):
        builder.build(_write_national(tmp_path / "mid2", other_vehicles=29), regional, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_the_committed_terms_are_complete_and_agree_with_the_survey_of_the_region():
    committed = json.loads((DATA_PATH / KBA_SUBDIR / builder.TERMS_FILE).read_text(encoding="utf-8"))

    assert committed["length_from_km"] == builder.LENGTH_FROM_KM
    for block in ("terms", "standard_errors"):
        assert list(committed[block]["length"]) == list(builder.LENGTH_FROM_KM)
        assert committed[block]["length"]["under_75_km"] == committed[block]["status"]["medium"] == 0
    _assert_no_count_below_30(committed)

    # What lets the model add the national term to the rule of the region. For all cars of a household both surveys give the
    # same term within two standard errors, in MiD they have the odds of the cars driven to work on nearer ways, and hardly
    # any far way is in the workplace groups of the regional rule already.
    regional, national = committed["region"], committed["sensitivity"]["all_household_cars"]
    error = np.hypot(regional["standard_errors"]["from_75_km"], national["standard_errors"]["from_75_km"])
    assert abs(regional["length"]["from_75_km"] - national["length"]["from_75_km"]) < 2 * error
    assert abs(national["intercept"] - committed["terms"]["intercept"]) < 0.1
    assert max(map(abs, regional["group_change"].values())) < 0.1


def test_every_builder_of_mid_tables_takes_the_option_of_the_data_record():
    """Record ``mid2023_b1`` tells the maintainer to call all of them with ``--mid-path``."""
    builders = sorted(DATA_PATH.parents[1].glob("scripts/build_mid_*.py"))
    assert builders and [path.name for path in builders if '"--mid-path"' not in path.read_text(encoding="utf-8")] == []


@pytest.mark.skipif(bool(MISSING_MID or region.MISSING_SRV),
                    reason=f"needs the raw surveys MiD 2023 and SrV 2023, missing: {MISSING_MID + region.MISSING_SRV}")
def test_the_terms_on_the_surveys_meet_the_committed_file_and_the_limit_is_the_highest_with_support(tmp_path):
    written = json.loads(builder.build(MID_DIR, region.SRV_DIR, tmp_path).read_text(encoding="utf-8"))
    assert written == json.loads((DATA_PATH / KBA_SUBDIR / builder.TERMS_FILE).read_text(encoding="utf-8"))

    drives = builder.drives_to_work(pd.read_csv(MID_DIR / "MiD2023_Wege.csv", usecols=builder.TRIP_COLUMNS))
    cars, _ = builder.commute_cars(drives[drives["from_home"] & drives["weekday"]],
                                   pd.read_csv(MID_DIR / "MiD2023_Autos.csv", usecols=builder.CAR_COLUMNS))
    with pytest.raises(ValueError, match="effective households"):
        residents.company_share(cars[cars["km"] >= 80], "from 80 km")
