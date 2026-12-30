"""Who has a company car and who drives it, decided before the car is drawn (#910).

The rule is synthetic unless a test says otherwise: its terms are assumptions of the test, not survey results.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.special import expit, logit

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, STATUS_LABELS
from braunschweig.synthesis.regular_locations import roles
from braunschweig.synthesis.vehicles import holder_first
from braunschweig.synthesis.vehicles.cars import household as household_stage

DATA = Path(__file__).resolve().parents[1] / "eqasim-data/data"
SEED = 1234
GROUPS = ("wob", "bs", "sz", "other", "no_trip", "none")
SURVEYED = ("03101", "03102", "03151", "03153", "03154", "03157", "03158")
HOMES = (*SURVEYED, "03103")

RULE = holder_first.CompanyCarRule(
    intercept=-4.0,
    status=dict(zip(STATUS_LABELS, (-0.6, -0.4, 0.0, 0.5, 1.2))),
    group={"wob": 1.6, "bs": 1.2, "sz": 0.4, "other": 1.4, "no_trip": 1.5, "none": 0.0},
    home_district=dict(zip(SURVEYED, (0.3, -0.4, 0.1, -0.1, 0.0, -0.2, -0.1))),
    level_target=0.08,
    towns={"03103": "wob", "03101": "bs", "03102": "sz"},
    group_order=GROUPS,
    margins={key: [{key: name, "share": 0.08, "se": 0.01} for name in names] for key, names in
             {"group": GROUPS, "home_district": SURVEYED, "status": STATUS_LABELS}.items()},
)


# ------------------------------------------------------------------------------------------------ the rule file


def _committed_rule():
    return json.loads((DATA / KBA_SUBDIR / holder_first.RULE_FILE).read_text(encoding="utf-8"))


def test_the_committed_rule_is_read_as_written():
    rule, raw = holder_first.read_rule(DATA), _committed_rule()

    assert (rule.intercept, rule.level_target) == (raw["terms"]["intercept"], raw["level_target"]["share"])
    assert {key: getattr(rule, key) for key in ("status", "group", "home_district")} == {
        key: raw["terms"][key] for key in ("status", "group", "home_district")}
    assert (rule.towns, list(rule.group_order)) == (raw["definition"]["towns"], raw["definition"]["group_order"])
    assert rule.margins == raw["margins"]


@pytest.mark.parametrize("change, name", [
    (lambda raw: raw.pop("margins"), "margins"),
    (lambda raw: raw.update(calibration={}), "calibration"),
    (lambda raw: raw["terms"].update(household_cars={}), "household_cars"),
    (lambda raw: raw["terms"]["group"].pop("sz"), "sz"),
    (lambda raw: raw["terms"]["status"].pop("high"), "high"),
    (lambda raw: raw["terms"]["home_district"].update({"03151": None}), "03151"),
    (lambda raw: raw["margins"]["group"].pop(), "none"),
    (lambda raw: raw["margins"]["home_district"][0].pop("se"), "se"),
    (lambda raw: raw["level_target"].update(share=1.0), "share"),
    # Without a trip and without work comes last, else it would hide the groups after it.
    (lambda raw: raw["definition"]["group_order"].reverse(), "group_order"),
])
def test_a_rule_file_with_an_unknown_missing_or_unusable_field_raises(tmp_path, change, name):
    raw = _committed_rule()
    change(raw)
    path = tmp_path / KBA_SUBDIR / holder_first.RULE_FILE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match=name):
        holder_first.read_rule(tmp_path)


# ------------------------------------------------------------------------------------------------ workplace groups


def _register(rows):
    return pd.DataFrame(rows, columns=["person_id", "residence_group", "work_day_trip", "work_regular_zone_id"]).astype(
        {"work_day_trip": "string", "work_regular_zone_id": "string"})


#: The households of the survey test in ``test_build_srv_company_car_rule.py`` as the model has them: the same groups.
PERSONS = pd.DataFrame([
    (11, 1, True), (21, 2, True), (31, 3, True), (41, 4, True), (51, 5, True), (61, 6, True), (71, 7, False),
    (72, 7, False), (81, 8, True), (82, 8, True), (91, 9, True), (101, 10, False), (111, 11, True),
], columns=["person_id", "household_id", "employed"])
REGISTER = _register([
    (11, "resident", "own_workplace", "031030000000"),
    (21, "resident", "own_workplace", "3101000"),        # an 8-digit AGS that lost its leading zero
    (31, "resident", "own_workplace", "03102000"),
    (41, "resident", "own_workplace", "EXT15081290"),    # outside the region
    (51, "resident", "none", "031030000000"),            # stays home, the regular place is in Wolfsburg
    (61, "resident", "none", None),
    (71, "resident", "none", None),
    (72, "resident", "none", None),
    (81, "resident", "own_workplace", "03102000"),       # two towns in one household
    (82, "resident", "own_workplace", "03103000"),
    (91, "resident", "business_only", "03103000"),       # another place of business, not the own workplace
    (101, "resident", "own_workplace", "03101000"),      # a pensioner at the own workplace
    (111, "resident", "own_workplace", None),            # no known zone
    (900, "incommuter", "own_workplace", "03103000"),
])


def test_a_household_takes_the_first_town_of_the_trips_to_the_own_workplace():
    persons, register = PERSONS.sample(frac=1, random_state=1), REGISTER.sample(frac=1, random_state=2)
    person_class, group, counts = holder_first.work_classes(persons, register, RULE)

    assert group.to_dict() == {1: "wob", 2: "bs", 3: "sz", 4: "other", 5: "no_trip", 6: "no_trip", 7: "none", 8: "wob",
                               9: "no_trip", 10: "bs", 11: "other"}
    assert person_class.dropna().to_dict() == {
        11: "wob", 21: "bs", 31: "sz", 41: "other", 51: "no_trip", 61: "no_trip", 81: "sz", 82: "wob", 91: "no_trip",
        101: "bs", 111: "other"}
    assert set(person_class.index[person_class.isna()]) == {71, 72}
    assert counts == {
        "persons": 13, "register_residents_not_among_the_persons": 0,
        "own_workplace_trips": 8, "own_workplace_trips_without_zone": 1,
        "own_workplace_trips_of_persons_not_employed": 1,
        "persons_by_class": {"wob": 2, "bs": 2, "sz": 2, "other": 2, "no_trip": 3, "none": 2},
        "households_by_group": {"wob": 2, "bs": 2, "sz": 1, "other": 2, "no_trip": 3, "none": 1}}


@pytest.mark.parametrize("register, message", [
    (REGISTER[REGISTER.person_id != 61], "not a resident"),
    # The id of an in-commuter is not the row of a resident.
    (REGISTER.assign(residence_group=REGISTER.residence_group.where(REGISTER.person_id != 61, "incommuter")),
     "not a resident"),
    (pd.concat([REGISTER, REGISTER[REGISTER.person_id == 61]]), "duplicate"),
    (REGISTER.assign(work_day_trip=REGISTER.work_day_trip.replace("own_workplace", "own workplace")), "work_day_trip"),
    # A traffic zone does not start with the district.
    (REGISTER.assign(work_regular_zone_id=REGISTER.work_regular_zone_id.replace("03102000", "310201901")), "310201901"),
])
def test_a_register_that_cannot_give_the_town_raises(register, message):
    with pytest.raises(ValueError, match=message):
        holder_first.work_classes(PERSONS, register, RULE)


def test_the_labels_and_codes_of_the_register_are_the_ones_read_here():
    assert set(holder_first.DAY_TRIP_KINDS) == set(roles.DAY_TRIP_KINDS)
    assert holder_first.ADULT_AGE == household_stage.ADULT_AGE


# ------------------------------------------------------------------------------------------------ holder


def _household_cars(n, seed=0, homes=HOMES):
    """``n`` households with 1 to 3 cars, their group, and per car whether the survey covers the home municipality."""
    rng = np.random.default_rng(seed)
    households = pd.DataFrame({
        "household_id": np.arange(n) + 1, "economic_status": rng.choice(STATUS_LABELS, n),
        "kreis_ags5": rng.choice(homes, n), "group": rng.choice(GROUPS, n), "surveyed": rng.random(n) < 0.8})
    cars = households.loc[households.index.repeat(rng.integers(1, 4, n))].reset_index(drop=True)
    cars.insert(1, "car_slot", cars.groupby("household_id").cumcount())
    covered = cars.pop("surveyed") & cars.kreis_ags5.isin(SURVEYED)
    cars = cars.drop(columns="group")
    return cars, households.set_index("household_id")["group"], covered


def _holders(cars):
    return cars.set_index(["household_id", "car_slot"])[["holder_type", "holder_source_level"]].sort_index()


def test_one_shift_brings_the_covered_cars_to_the_survey_share_and_keeps_the_odds():
    cars = pd.DataFrame({"household_id": np.arange(1000), "car_slot": 0, "economic_status": list(STATUS_LABELS) * 200,
                         "kreis_ags5": ["03101"] * 500 + ["03103"] * 500})
    group = pd.Series(np.resize(GROUPS, 1000), index=cars.household_id)
    covered = cars.kreis_ags5.eq("03101")
    out, report = holder_first.draw_holders(cars, group, RULE, covered, 0.006, SEED)

    pd.testing.assert_frame_equal(out[cars.columns], cars)
    assert out.holder_source_level.tolist() == ["srv_rule"] * 500 + ["srv_rule_mean_district"] * 500
    level = report["level"]
    assert (level["target"], level["covered_cars"]) == (0.08, 500)
    assert level["expected_share_covered"] == pytest.approx(0.08, abs=1e-9)

    # The expected share from the terms and the reported shift alone, also for the cars the fit does not see.
    log_odds = (RULE.intercept + cars.economic_status.map(RULE.status) + cars.household_id.map(group).map(RULE.group)
                + np.where(covered, RULE.home_district["03101"], 0.0) + level["shift"])
    wolfsburg = report["by_home_district"]["03103"]
    assert wolfsburg["expected_share"] == pytest.approx(expit(log_odds[~covered]).mean(), abs=1e-9)
    assert (wolfsburg["cars"], wolfsburg["covered_cars"], wolfsburg["survey_share"]) == (500, 0, None)
    assert report["home_term"] == {"cars": 1000, "cars_without_district": 500, "by_district": {"03103": 500}}

    # Without terms every car has the target share, whatever its attributes.
    flat = replace(RULE, status=dict.fromkeys(STATUS_LABELS, 0.0), group=dict.fromkeys(GROUPS, 0.0),
                   home_district=dict.fromkeys(SURVEYED, 0.0))
    report = holder_first.draw_holders(cars, group, flat, covered, 0.006, SEED)[1]
    assert report["level"]["shift"] == pytest.approx(logit(0.08) + 4.0, abs=1e-9)
    assert [row["expected_share"] for row in report["by_group"].values()] == pytest.approx([0.08] * 6, abs=1e-9)


def test_the_sample_follows_the_committed_rule_and_the_report_counts_every_car():
    # An intercept far from the target needs a large level shift: cars outside the coverage drawn without it would show.
    rule = holder_first.read_rule(DATA)
    rule = replace(rule, intercept=rule.intercept - 1)
    cars, group, covered = _household_cars(30_000)
    # Many cars of other holders, so that company cars drawn from all cars and not from the rest would show.
    out, report = holder_first.draw_holders(cars, group, rule, covered, 0.3, SEED)

    drawn = out.holder_type.value_counts().to_dict()
    assert report["holders"]["sampled"] == drawn and set(drawn) == {"private", "company", "other"}
    n = len(cars)
    for name, expected in report["holders"]["expected"].items():
        assert abs(drawn[name] - expected) < 3 * np.sqrt(expected * (1 - expected / n)), name
    assert report["holders"]["expected"]["other"] == pytest.approx(0.3 * n)

    # Shares are company / (company + private), the cars of the survey.
    comparable = out[out.holder_type != "other"]
    company = comparable.holder_type.eq("company")
    by_group = company.groupby(comparable.household_id.map(group)).mean()
    for key, labels in (("by_group", GROUPS), ("by_home_district", sorted(HOMES))):
        rows = report[key]
        assert list(rows) == list(labels)
        assert sum(row["cars"] for row in rows.values()) == n
        assert sum(row["covered_cars"] for row in rows.values()) == covered.sum() == report["level"]["covered_cars"]
        for name, row in rows.items():
            for scope in ("", "_covered"):
                expected, sampled = row[f"expected_share{scope}"], row[f"sampled_share{scope}"]
                if name == "03103" and scope:
                    assert expected is sampled is None
                    continue
                cars_of_row = row["covered_cars" if scope else "cars"]
                assert abs(sampled - expected) < 4 * np.sqrt(expected * (1 - expected) / cars_of_row), (name, scope)
    assert {name: row["sampled_share"] for name, row in report["by_group"].items()} == pytest.approx(by_group.to_dict())
    survey = {row["group"]: (row["share"], row["se"]) for row in rule.margins["group"]}
    assert {name: (row["survey_share"], row["survey_se"]) for name, row in report["by_group"].items()} == survey
    json.dumps(report, allow_nan=False)


def test_a_holder_depends_on_the_household_and_the_slot_not_on_the_rows():
    cars, group, covered = _household_cars(4000)
    out, report = holder_first.draw_holders(cars, group, RULE, covered, 0.006, SEED)
    order = np.random.default_rng(3).permutation(len(cars))
    shuffled, again = holder_first.draw_holders(cars.iloc[order], group.sample(frac=1, random_state=4), RULE,
                                                covered.iloc[order], 0.006, SEED)
    pd.testing.assert_frame_equal(_holders(shuffled), _holders(out))
    assert (again["level"]["shift"], again["holders"]["sampled"]) == (report["level"]["shift"], report["holders"]["sampled"])
    assert not _holders(holder_first.draw_holders(cars, group, RULE, covered, 0.006, SEED + 1)[0]).equals(_holders(out))

    # A further household outside the survey changes nothing. One inside moves the common shift a little, and with it
    # only cars whose number lies between the old and the new probability: here none, in general all in one direction.
    for home, inside in (("03103", False), ("03101", True)):
        more = pd.concat([cars, cars.iloc[:1].assign(household_id=99_999, kreis_ags5=home, car_slot=0)])
        larger = holder_first.draw_holders(more, pd.concat([group, pd.Series({99_999: "none"})]), RULE,
                                           np.append(covered, inside), 0.006, SEED)[0]
        pd.testing.assert_frame_equal(_holders(larger[larger.household_id != 99_999]), _holders(out))


@pytest.mark.parametrize("change, message", [
    (lambda cars, group, covered: (pd.concat([cars, cars.iloc[:1]]), group, np.append(covered, True)), "slot"),
    (lambda cars, group, covered: (cars, group.iloc[1:], covered), "group"),
    (lambda cars, group, covered: (cars.assign(economic_status="unknown"), group, covered), "economic_status"),
    (lambda cars, group, covered: (cars.assign(kreis_ags5=cars.kreis_ags5.astype(int)), group, covered), "kreis_ags5"),
    (lambda cars, group, covered: (cars, group, covered & False), "covered"),
    # Coverage and homes in different row orders.
    (lambda cars, group, covered: (cars, group, covered.to_numpy()[::-1]), "covered"),
    (lambda cars, group, covered: (cars, group, covered.iloc[::-1]), "covered"),
])
def test_cars_the_rule_cannot_serve_raise(change, message):
    with pytest.raises(ValueError, match=message):
        cars, group, covered = change(*_household_cars(50))
        holder_first.draw_holders(cars, group, RULE, covered, 0.006, SEED)


# ------------------------------------------------------------------------------------------------ owners


def _persons(*rows):
    persons = pd.DataFrame(rows, columns=["person_id", "household_id", "age", "has_license", "employed", "class"])
    return persons.drop(columns="class"), persons.set_index("person_id")["class"]


def _todays_cars(persons, holders):
    """The cars of ``household -> holders`` with the owners of ``build_household_car_frame``."""
    homes = pd.DataFrame({"household_id": list(holders), "commune_id": "031010000000"})
    regiostar = pd.DataFrame({"commune_id": ["03101000"], "name": ["Braunschweig"], "regiostar7": [72]})
    cars = household_stage.build_household_car_frame(persons.assign(
        number_of_cars=persons.household_id.map({key: len(value) for key, value in holders.items()}),
        economic_status="medium"), homes, regiostar)
    cars["car_slot"] = cars.groupby("household_id").cumcount()
    cars["holder_type"] = [holders[household][slot] for household, slot in zip(cars.household_id, cars.car_slot)]
    return cars


def _owners(persons, person_class, holders, seed=SEED):
    cars = _todays_cars(persons, {1: holders})
    out, report = holder_first.assign_company_car_owners(cars, persons, person_class, RULE, seed)
    age = persons.set_index("person_id").age
    assert out.owner_age.tolist() == [float(age[owner]) for owner in out.owner_id]
    return out.owner_id.tolist(), report


def _count(company_cars, to_employed_licensed, no_candidate, more_cars, further):
    return {"company_cars": company_cars, "to_employed_licensed": to_employed_licensed,
            "fallback_no_candidate": no_candidate, "fallback_more_cars_than_candidates": more_cars,
            "company_cars_of_owners_with_a_further_car": further}


PENSIONER, SPOUSE = (1, 1, 70, True, False, None), (2, 1, 66, True, False, None)
WORKER = (3, 1, 40, True, True, "bs")


@pytest.mark.parametrize("persons, holders, owners, counts", [
    # The worker drives the company car, not the older pensioner who owns it today.
    ([PENSIONER, WORKER], ["company"], [3], _count(1, 1, 0, 0, 0)),
    # The holder owns one car, the other adult the two others.
    ([PENSIONER, WORKER], ["private", "company", "other"], [1, 3, 1], _count(1, 1, 0, 0, 0)),
    # Nobody employed: the owners of today, whichever slot the company car has.
    ([PENSIONER, SPOUSE], ["company"], [1], _count(1, 0, 1, 0, 0)),
    ([PENSIONER, SPOUSE], ["private", "company"], [1, 2], _count(1, 0, 1, 0, 0)),
    ([PENSIONER, SPOUSE], ["company", "private", "company"], [1, 1, 2], _count(2, 0, 2, 0, 1)),
    # Employed without a licence, and with one at 17, is nobody who can hold the car.
    ([PENSIONER, (4, 1, 45, False, True, "wob"), (5, 1, 17, True, True, "no_trip")], ["company"], [1],
     _count(1, 0, 1, 0, 0)),
    # No licensed adult at all: every car keeps today's owner, the oldest adult.
    ([(4, 1, 45, False, True, "wob"), (5, 1, 80, False, False, None)], ["company", "private"], [5, 5],
     _count(1, 0, 1, 0, 1)),
    # More company cars than workers: the second goes to the adult who has none.
    ([PENSIONER, WORKER], ["company", "company"], [3, 1], _count(2, 1, 0, 1, 0)),
    ([WORKER, (6, 1, 35, True, False, None), (7, 1, 30, True, False, None)], ["company", "private", "company"],
     [3, 6, 7], _count(2, 1, 0, 1, 0)),
    # One licensed adult owns all cars of the household.
    ([WORKER, (4, 1, 45, False, True, "wob")], ["company", "private"], [3, 3], _count(1, 1, 0, 0, 1)),
    ([WORKER], ["company", "company"], [3, 3], _count(2, 1, 0, 1, 2)),
])
def test_company_cars_go_to_the_workers_and_the_others_to_who_has_none(persons, holders, owners, counts):
    assert _owners(*_persons(*persons), holders) == (owners, counts)


def _population(n, seed=0):
    """Households with 1 to 5 persons (ties in age, minors with a licence, ages the frame lacks) and 1 to 3 cars."""
    rng = np.random.default_rng(seed)
    persons = pd.DataFrame({"household_id": np.repeat(np.arange(n) + 1, rng.integers(1, 6, n))})
    size = len(persons)
    persons.insert(0, "person_id", rng.permutation(size) + 10)
    persons["age"] = rng.choice([5, 17, 18, 25, 40, 40, 41, 63, 80], size)
    persons["has_license"] = rng.random(size) < 0.7
    persons["employed"] = persons.age.between(17, 63) & (rng.random(size) < 0.6)
    classes = pd.Series(rng.choice(GROUPS[:5], size), index=persons.person_id, dtype=object)
    classes = classes.where(persons.employed.to_numpy(), None)
    holders = {household: list(rng.choice(["private", "company", "other"], rng.integers(1, 4), p=[0.5, 0.45, 0.05]))
               for household in range(1, n + 1)}
    return persons, classes, _todays_cars(persons, holders)


def test_only_households_with_a_company_car_change_and_nobody_gets_a_second_car_too_early():
    persons, classes, cars = _population(1500)
    out, report = holder_first.assign_company_car_owners(cars, persons, classes, RULE, SEED)

    pd.testing.assert_frame_equal(out.drop(columns=["owner_id", "owner_age"]), cars.drop(columns=["owner_id", "owner_age"]))
    assert (out.owner_id.map(persons.set_index("person_id").household_id) == out.household_id).all()
    has_company_car = cars.holder_type.eq("company").groupby(cars.household_id).transform("any")
    pd.testing.assert_frame_equal(out[~has_company_car], cars[~has_company_car])
    assert not out.owner_id.equals(cars.owner_id)

    licensed = persons[persons.has_license & persons.age.ge(18)]
    candidates = licensed[licensed.employed]
    for household, rows in out[has_company_car].groupby("household_id"):
        adults, able = (set(frame.person_id[frame.household_id == household]) for frame in (licensed, candidates))
        company = rows.owner_id[rows.holder_type == "company"]
        assert len(set(company) & able) == min(len(company), len(able))
        if set(company) & set(rows.owner_id[rows.holder_type != "company"]) or company.duplicated().any():
            assert adults <= set(company), "a holder has a further car, another licensed adult no company car"
    assert report["company_cars"] == cars.holder_type.eq("company").sum() == sum(
        report[key] for key in ("to_employed_licensed", "fallback_no_candidate", "fallback_more_cars_than_candidates"))

    # The same owners from rows in another order.
    shuffled, again = holder_first.assign_company_car_owners(
        cars.sample(frac=1, random_state=1), persons.sample(frac=1, random_state=2), classes.sample(frac=1, random_state=3),
        RULE, SEED)
    pd.testing.assert_frame_equal(shuffled.sort_index(), out)
    assert again == report


def test_the_order_of_owners_without_a_worker_is_the_one_of_today():
    persons, classes, cars = _population(400, seed=5)
    persons, classes = persons.assign(employed=False), pd.Series(None, index=classes.index, dtype=object)
    for holder in ("company", "private"):
        same = cars.assign(holder_type=holder)
        out, report = holder_first.assign_company_car_owners(same, persons, classes, RULE, SEED)
        pd.testing.assert_frame_equal(out, same)
        assert report["fallback_no_candidate"] == report["company_cars"] == (len(cars) if holder == "company" else 0)


def test_owner_and_marques_are_drawn_apart_from_the_holder_and_the_owner_by_the_odds_of_the_work_town():
    # A company car has a low number in the draw of the holder. Used again, it would decide the other two draws.
    n = 8000
    persons = pd.DataFrame({"person_id": np.arange(2 * n), "household_id": np.repeat(np.arange(n), 2),
                            "age": np.tile([50, 40], n), "has_license": True, "employed": True})
    classes = pd.Series(np.tile(["sz", "wob"], n), index=persons.person_id)
    cars = _todays_cars(persons, {household: ["private"] for household in range(n)}).drop(columns="holder_type")
    drawn, _ = holder_first.draw_holders(cars, pd.Series("wob", index=range(n)), replace(RULE, level_target=0.5),
                                         np.ones(n, dtype=bool), 0.006, SEED)
    out, _ = holder_first.assign_company_car_owners(drawn, persons, classes, RULE, SEED)

    company = out[out.holder_type == "company"]
    share = company.owner_id.map(classes).eq("wob").mean()
    expected = np.exp(1.6) / (np.exp(1.6) + np.exp(0.4))
    assert len(company) > 3500
    assert abs(share - expected) < 3 * np.sqrt(expected * (1 - expected) / len(company))

    register = pd.DataFrame({"person_id": persons.person_id, "work_site_id": "plant"})
    group = holder_first.marque_groups(out, register, {"plant": ("VW",)}, 0.5, SEED)[0]
    assert abs(group[company.index].notna().mean() - 0.5) < 3 * np.sqrt(0.25 / len(company))


# ------------------------------------------------------------------------------------------------ marques


def test_company_cars_of_workers_at_a_listed_site_get_the_key_of_the_marques():
    sites = {"plant_a": ("VW", "AUDI"), "plant_b": ("VW", "AUDI"), "plant_c": ("MAN",)}
    n = 8000
    cars = pd.DataFrame({"household_id": np.arange(n), "car_slot": 0, "owner_id": np.arange(n) + 1,
                         "holder_type": np.tile(["company", "private"], n // 2)}, index=np.arange(n) + 7)
    register = pd.DataFrame({"person_id": np.arange(n) + 1, "work_site_id": pd.array(
        np.repeat(["plant_a", "plant_b", "somewhere", None], n // 4), dtype="string")}).sample(frac=1, random_state=1)
    listed = cars.holder_type.eq("company") & (cars.owner_id <= n // 2)

    group, marques_of, report = holder_first.marque_groups(cars, register, sites, 1.0, SEED)
    # Two sites with the same marques are one pool.
    assert group.index.equals(cars.index) and group.dropna().unique().tolist() == ["VW|AUDI"]
    assert (group.notna() == listed).all()
    assert marques_of == {"VW|AUDI": ("VW", "AUDI"), "MAN": ("MAN",)}
    assert report == {"company_cars": 4000, "company_cars_at_a_listed_site": 2000, "company_cars_with_a_group": 2000,
                      "by_site": {"plant_a": 1000, "plant_b": 1000, "plant_c": 0}}

    half, _, report = holder_first.marque_groups(cars, register, sites, 0.5, SEED)
    assert not (half.notna() & ~listed).any()
    assert abs(half.notna().sum() - 1000) < 3 * np.sqrt(2000 * 0.25)
    assert report["company_cars_with_a_group"] == half.notna().sum() == sum(report["by_site"].values())
    order = np.random.default_rng(2).permutation(n)
    pd.testing.assert_series_equal(
        holder_first.marque_groups(cars.iloc[order], register, sites, 0.5, SEED)[0].sort_index(), half)

    with pytest.raises(ValueError, match="register"):
        holder_first.marque_groups(cars, register[register.person_id != 1], sites, 1.0, SEED)
    with pytest.raises(ValueError, match="share"):
        holder_first.marque_groups(cars, register, sites, 0.0, SEED)
