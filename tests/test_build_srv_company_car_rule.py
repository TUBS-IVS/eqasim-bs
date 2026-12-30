"""The rule for company cars from SrV 2023 (#910): workplace groups, the logit terms and their support.

The synthetic survey has known odds: every cell of status, group and home district holds one household with company
cars and one with private cars, weighted with the probability of the cell and its complement. The figures pinned for
the restricted survey are own evaluations of it. They guard the port; they validate nothing.
"""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.special import expit, logit

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
from scripts import build_srv_company_car_rule as builder

DATA_PATH = Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
#: The restricted SrV 2023 raw files; ``EQASIM_SRV_SMOKE_DIR`` points to them outside the registry folder.
SRV_DIR = Path(os.environ.get("EQASIM_SRV_SMOKE_DIR") or DATA_PATH / "braunschweig" / "srv" / "srv2023_raw")
SRV_FILES = ("SrV2023_Haushalte.csv", "SrV2023_Personen.csv", "SrV2023_Wege.csv")
MISSING_SRV = [name for name in SRV_FILES if not (SRV_DIR / name).is_file()]

INTERCEPT = -2.0
STATUS = {-7: 0.3, 1: -0.6, 2: -0.4, 3: 0.0, 4: 0.5, 5: 1.1}
GROUP = {"wob": 1.6, "bs": 1.3, "sz": 0.7, "other": 1.2, "no_trip": 1.5, "none": 0.0}
HOME = {"03101": 0.4, "03102": -0.7, "03151": 0.2, "03153": -0.1, "03154": 0.1, "03157": -0.3, "03158": 0.0}
HOME_WEIGHT = dict(zip(HOME, (1000.0, 1100.0, 1300.0, 1500.0, 1700.0, 1900.0, 2100.0)))
#: Two cars per household in one district, so that a mean over households would miss the mean over cars.
HOME_CARS = {home: 2 if home == "03101" else 1 for home in HOME}
STATUS_LABELS = {1: "very_low", 2: "low", 3: "medium", 4: "high", 5: "very_high"}
WORK_TRIP = {"wob": "03103000", "bs": "03101000", "sz": "03102000", "other": "03241001"}


def _household(number, home, status, weight, holders, registrations):
    slots = range(1, 4)
    padded = [*holders, -8, -8, -8], [*registrations, -8, -8, -8]
    return {"HHNR": number, "AGS": home + "000", "ST_CODE": 1, "REGIOSTAR7": 72, "GEWICHT_HH_ZENSUS": weight,
            "V_ANZ_PKW": len(holders), "V_ANZ_PKW_EANTRIEB": 0, "E_OEK_STATUS": status,
            "E_ANZ_PKW_DIENST": holders.count(2), "E_ANZ_PKW_PRIV": holders.count(1),
            **{f"V_PKWART{slot}": padded[0][slot - 1] for slot in slots},
            **{f"V_ZUL{slot}": padded[1][slot - 1] for slot in slots},
            **{f"V_ANTRIEB{slot}": 1 if slot <= len(holders) else -8 for slot in slots}}


def _write_known_odds(folder):
    """Survey files whose company odds factorise exactly into status, group and home district."""
    households, persons, trips = [], [], []
    for number, (home, group, status) in enumerate(itertools.product(HOME, GROUP, STATUS)):
        q = expit(INTERCEPT + STATUS[status] + GROUP[group] + HOME[home])
        for holder, share in ((2, q), (1, 1 - q)):
            hhnr = 10 * number + holder
            holders, registrations = [holder] * HOME_CARS[home], [1] * HOME_CARS[home]
            if holder == 1 and (group, status) == ("wob", 1):
                # A deregistered company car is no car of the rule. Seven households: a count to withhold.
                holders, registrations = [*holders, 2], [*registrations, 3]
            households.append(_household(hhnr, home, status, HOME_WEIGHT[home] * share, holders, registrations))
            persons.append({"HHNR": hhnr, "PNR": 1, "V_ERW": 3 if group == "none" else 9})
            work = WORK_TRIP.get(group)
            trips.append({"HHNR": hhnr, "PNR": 1, "V_ZWECK": 1 if work else 8, "V_ZIEL_AGS": work or "03103000"})
    folder.mkdir()
    for name, rows in zip(SRV_FILES, (households, persons, trips)):
        # Every file in its own row order: households, persons and trips meet by their number only.
        frame = pd.DataFrame(rows).sample(frac=1.0, random_state=len(name))
        frame.to_csv(folder / name, sep=";", decimal=",", encoding="cp1252", index=False)
    return folder


def _counts(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _counts(value, f"{path}/{key}")
    elif isinstance(node, list):
        for value in node:
            yield from _counts(value, path)
    elif isinstance(node, int) and not isinstance(node, bool):
        yield path, node


def test_the_written_rule_returns_known_odds_and_centres_the_home_district(tmp_path):
    path = builder.build(_write_known_odds(tmp_path / "raw"), tmp_path / "out")

    assert path.name == "srv2023_company_car_rule.json"
    rule = json.loads(path.read_text(encoding="utf-8"))
    assert rule["definition"] == {
        "employed_codes": [8, 9, 10, 11], "own_workplace_purpose": 1,
        "towns": {"03103": "wob", "03101": "bs", "03102": "sz"},
        "group_order": ["wob", "bs", "sz", "other", "no_trip", "none"]}

    terms = rule["terms"]
    assert set(terms) == {"intercept", "status", "group", "home_district"}
    odds = {**{f"status {STATUS_LABELS[code]}": value for code, value in STATUS.items() if code > 0},
            **{f"group {name}": value for name, value in GROUP.items()}}
    fitted = {f"{key} {name}": value for key in ("status", "group") for name, value in terms[key].items()}
    assert set(fitted) == set(odds) and fitted["status medium"] == fitted["group none"] == 0
    np.testing.assert_allclose(np.exp([fitted[name] for name in odds]), np.exp(list(odds.values())), rtol=1e-6)
    assert rule["audit"]["unknown_status"]["log_odds"] == pytest.approx(STATUS[-7], abs=1e-6)

    # The districts are centred over the cars; the intercept takes their mean, so no probability moves.
    car_weight = pd.Series({home: HOME_WEIGHT[home] * HOME_CARS[home] for home in HOME})
    centred = pd.Series(terms["home_district"])
    assert np.average(centred[car_weight.index], weights=car_weight) == pytest.approx(0, abs=1e-6)
    np.testing.assert_allclose(terms["intercept"] + centred[list(HOME)], INTERCEPT + pd.Series(HOME), atol=2e-6)

    probability = pd.Series({(home, group, status): expit(INTERCEPT + HOME[home] + GROUP[group] + STATUS[status])
                             for home, group, status in itertools.product(HOME, GROUP, STATUS)})
    level = rule["level_target"]
    weights = probability.index.get_level_values(0).map(car_weight)
    assert level["share"] == pytest.approx(np.average(probability, weights=weights), abs=1e-6)
    assert (level["n_hh"], level["n_cars"]) == (504, 576)
    assert [row["group"] for row in rule["margins"]["group"]] == rule["definition"]["group_order"]
    assert list(rule["holdout"]) == ["status", "employed", "group", "home_district"]

    # The survey is restricted: no count below 30 leaves it. The seven deregistered cars are withheld, not dropped.
    small = {name: count for name, count in _counts({key: rule[key] for key in ("level_target", "margins", "audit")})
             if 0 < count < 30}
    assert not small
    assert rule["audit"]["srv_cars"]["deregistered"] is None and rule["audit"]["srv_cars"]["excluded_rate"] is None


def test_workplace_groups_take_the_first_town_and_only_trips_to_the_own_workplace(caplog):
    persons = pd.DataFrame([(1, 1, 9), (2, 1, 9), (3, 1, 9), (4, 1, 10), (5, 1, 11), (6, 1, 8), (7, 1, 3), (7, 2, 12),
                            (8, 1, 9), (8, 2, 9), (9, 1, 9), (10, 1, 3), (11, 1, 9)], columns=["HHNR", "PNR", "V_ERW"])
    trips = pd.DataFrame([
        (1, 1, 1, "03103000"), (2, 1, 1, "3101000"), (3, 1, 1, "03102000"),
        (4, 1, 1, "09162000"),                          # outside the region
        (5, 1, 8, "03103000"),                          # shopping
        (8, 1, 1, "03102000"), (8, 2, 1, "03103000"),   # two towns
        (9, 1, 2, "03103000"),                          # another place of business, not the own workplace
        (10, 1, 1, "03101000"),                         # a pensioner at the own workplace
        (11, 1, 1, "-8"),                               # town not recorded
    ], columns=["HHNR", "PNR", "V_ZWECK", "V_ZIEL_AGS"])

    with caplog.at_level("INFO", logger=builder.LOG.name):
        groups = builder.workplace_groups(pd.Series(range(12, 0, -1)), persons, trips)

    assert groups.sort_index().to_dict() == {
        1: "wob", 2: "bs", 3: "sz", 4: "other", 5: "no_trip", 6: "no_trip", 7: "none", 8: "wob", 9: "no_trip",
        10: "bs", 11: "other", 12: "none"}
    assert "7/8" in caplog.text  # trips to the own workplace with a known town


def _supported_cars():
    cells = itertools.product(builder.GROUP_ORDER, builder.HOME_DISTRICTS, [*STATUS_LABELS.values(), "unknown"], (0, 1))
    cars = pd.DataFrame(cells, columns=["group", "home_district", "status", "company"])
    return cars.assign(hh=np.arange(len(cars)), weight=1.0)


@pytest.mark.parametrize("change, name", [
    # 84 households, but one weight leaves fewer than 30 effective ones.
    (lambda cars: cars.assign(weight=cars.weight.where(cars.index != cars.index[cars.group == "sz"][0], 100.0)),
     "group sz"),
    (lambda cars: cars[cars.home_district != "03154"], "home_district 03154"),
    (lambda cars: cars.assign(company=cars.company.where(cars.status != "very_low", 0)), "status very_low"),
])
def test_a_margin_without_support_raises_and_names_the_cell(change, name):
    cars = _supported_cars()
    assert {key: len(rows) for key, rows in builder.margins(cars).items()} == {
        "group": 6, "home_district": 7, "status": 6}
    with pytest.raises(ValueError, match=name):
        builder.margins(change(cars))


@pytest.mark.skipif(bool(MISSING_SRV), reason=f"needs the SrV 2023 raw survey, missing: {MISSING_SRV}")
def test_the_rule_on_srv_meets_the_evaluation_and_the_committed_file(tmp_path):
    rule = json.loads(builder.build(SRV_DIR, tmp_path).read_text(encoding="utf-8"))

    # The evaluation of 30 December 2026 kept the deregistered cars (11,682 cars in 7,430 households).
    level = rule["level_target"]
    assert 0.99 * 11682 < level["n_cars"] < 11682 and 0.99 * 7430 < level["n_hh"] < 7430
    pinned = {"group": {"none": 2.0, "no_trip": 11.2, "other": 8.7, "sz": 5.9, "bs": 9.7, "wob": 14.2},
              "home_district": {"03101": 10.0, "03102": 3.9, "03151": 9.1, "03153": 6.0, "03154": 8.0, "03157": 6.0,
                                "03158": 6.4}}
    for key, shares in pinned.items():
        realised = {row[key]: 100 * row["share"] for row in rule["margins"][key]}
        assert realised == pytest.approx(shares, abs=0.3), key
    assert {name: row["supported"] for name, row in rule["holdout"].items()} == {
        "status": True, "employed": True, "group": False, "home_district": False}

    committed = json.loads((DATA_PATH / KBA_SUBDIR / builder.RULE_FILE).read_text(encoding="utf-8"))
    assert rule == committed


@pytest.mark.skipif(bool(MISSING_SRV), reason=f"needs the SrV 2023 raw survey, missing: {MISSING_SRV}")
def test_the_odds_of_status_and_group_on_srv():
    # The evaluation of 30 December 2026 also had the number of cars as a term, which the rule leaves out. Its odds
    # therefore differ (for example 5.14 instead of 5.26 for a job in Wolfsburg).
    cars, _ = builder.rule_cars(*builder.read_survey(SRV_DIR))
    terms = builder.fit_terms(cars, ("status", "group"))
    odds = {name: np.exp(terms[key][name]) for key in ("status", "group") for name in terms[key]}
    pinned = {"very_low": 0.567, "low": 0.658, "high": 1.645, "very_high": 3.311, "sz": 2.297, "other": 3.904,
              "bs": 3.844, "no_trip": 4.813, "wob": 5.261}
    assert {name: odds[name] for name in pinned} == pytest.approx(pinned, abs=0.01)
