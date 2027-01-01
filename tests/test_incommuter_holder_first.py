"""The cars of commuters from outside the region with their holder drawn before the car (#917).

The expected company shares and drive types are computed from the committed tables. They show that the draw follows its
rules; no survey covers these commuters, so they validate nothing. Workplaces, sites and commutes are made up.
"""
from __future__ import annotations

import json
import logging
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig import synpp_tokens
from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis import incommuters
from braunschweig.synthesis.vehicles import age_assignment, holder_first
from tests import incommuter_home_choice_fixture as home_choice
from tests.test_incommuter_stage_wiring import _SWITCH as HOME_CHOICE_SWITCH
from tests.test_incommuter_stage_wiring import _execute

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
SWITCH = "fleet_holder_first_incommuters_enabled"
#: The choice of the kind of car by the commute has a test file of its own (test_incommuter_car_matching.py). It needs the
#: holder, so both are switched off together.
WITHOUT_CANDIDATES = {"fleet_car_matching_enabled": False}
OFF = {SWITCH: False, **WITHOUT_CANDIDATES}
RULE_FILE, TERMS_FILE = "srv2023_company_car_rule.json", "mid2023_company_car_commute_terms.json"
#: The settings of the production runs that reach the draw.
SETTINGS = {"household_margins": True, "powertrain_first": True, "euro_by_registration_year": True,
            "max_ratio_to_registered": 5.0}
HANNOVER, MUNICH, BOERDE = "03241", "09162", "15083"
SITE, SITE_DISTRICT = "vw_wolfsburg_stammwerk", "03103"
DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
STATUS = {"very_low": 0.05, "low": 0.1, "medium": 0.35, "high": 0.35, "very_high": 0.15}
#: The places of the workplaces of the home choice fixture, one of them at a listed site.
PLACES = pd.DataFrame({"location_id": ["w_03101", "w_03102"], "has_place": True, "place_type": "industry",
                       "is_shift_place": False, "town": ["03101000", "03102000"], "site_id": ["vw_braunschweig", ""]})


def _commuters(n):
    """Agents of all statuses, work towns and commute lengths. One in ten has no car, half of those in Wolfsburg are at the
    site. An agent without a car needs no length."""
    rng = np.random.default_rng(3)
    work = rng.choice(["03101", "03102", SITE_DISTRICT, "03151"], n)
    modes = rng.choice(["car", "pt"], n, p=[0.9, 0.1])
    # The limit of the length classes belongs to the longer class.
    commute_km = np.where(rng.random(n) < 0.05, 75.0, rng.uniform(1, 150, n))
    return pd.DataFrame({
        "person_ids": np.arange(n) + 50_000, "modes": modes,
        "orig_ars": rng.choice([HANNOVER, MUNICH, BOERDE], n, p=[0.7, 0.15, 0.15]),
        "economic_status": rng.choice(list(STATUS), n, p=list(STATUS.values())),
        "ages": rng.integers(20, 66, n).astype(float), "commute_km": np.where(modes == "car", commute_km, np.nan),
        "work_districts": work, "work_sites": np.where((work == SITE_DISTRICT) & (rng.random(n) < 0.5), SITE, "")})


def _draw(agents, *, share=1.0, area_age=True):
    """The cars with the attributes of their owners, the types and the report."""
    report = {}
    inputs = {name: agents[name].to_numpy() for name in agents}
    types, vehicles = incommuters.build_incommuter_fleet(
        **inputs, data_path=DATA_PATH, rng=np.random.default_rng(8), **SETTINGS, holder_first=True, site_marque_share=share,
        area_age=area_age, report=report)
    return vehicles.merge(agents, left_on="owner_id", right_on="person_ids", validate="one_to_one"), types, report


@pytest.fixture(scope="module")
def agents():
    # 27,000 cars. The drive types of company cars need them: about 3,000 are of Hannover.
    return _commuters(30_000)


@pytest.fixture(scope="module")
def drawn(agents):
    """The cars, the types, the report, the cars as the age step got them and the log levels of that step.

    A draw takes about ten seconds, most of it to build the sampler of each holder, so the tests share it.
    """
    before, levels, apply_area_age = [], [], age_assignment.apply_area_age
    handler = logging.Handler()
    handler.emit = lambda record: levels.append(record.levelname)

    def spy(cars, *args, **kwargs):
        before.append(cars)
        return apply_area_age(cars, *args, **kwargs)

    level = age_assignment.LOG.level
    age_assignment.LOG.addHandler(handler)
    age_assignment.LOG.setLevel(logging.INFO)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(age_assignment, "apply_area_age", spy)
            cars, types, report = _draw(agents)
    finally:
        age_assignment.LOG.removeHandler(handler)
        age_assignment.LOG.setLevel(level)
    return cars, types, report, before[0], levels


@pytest.fixture(scope="module")
def drawn_again(agents):
    """The cars and the report of a part of the agents in another order, without the marques and the age step."""
    return _draw(agents.sample(8_000, random_state=4), share=None, area_age=False)[::2]


# ------------------------------------------------------------------------------------------------ holder


def test_the_company_cars_follow_the_two_committed_rules(agents, drawn):
    cars, _, report, *_ = drawn
    rule = json.loads((DERIVED / RULE_FILE).read_text(encoding="utf-8"))["terms"]
    length_terms = json.loads((DERIVED / TERMS_FILE).read_text(encoding="utf-8"))["terms"]["length"]
    town = cars.work_districts.map({"03101": "bs", "03102": "sz", "03103": "wob"}).fillna("other")
    length = pd.Series(np.where(cars.commute_km >= 75, "from_75_km", "under_75_km"), index=cars.index)
    # The probability of a company car among private and company cars: the terms of status and work town of the residents'
    # rule and the term of the length, without a term for the home and without a shift of the level.
    q = np.array([1 / (1 + math.exp(-(rule["intercept"] + rule["status"][status] + rule["group"][group] + length_terms[km])))
                  for status, group, km in zip(cars.economic_status, town, length)])

    assert len(cars) == agents.modes.eq("car").sum() and set(cars.holder_type) == {"private", "company", "other"}
    comparable = cars.holder_type.ne("other")
    cells = pd.DataFrame({"q": q, "variance": q * (1 - q), "company": cars.holder_type.eq("company"), "town": town,
                          "length": length})[comparable].groupby(["town", "length"])
    assert len(cells) == 8
    for cell, rows in cells:
        assert abs(rows.company.mean() - rows.q.mean()) < 3 * math.sqrt(rows.variance.sum()) / len(rows), cell

    # `other` has the national share of MiD, whatever the car, and comes first.
    mid = pd.read_csv(DERIVED / "mid2023_holder.csv", comment="#")
    other = mid.loc[mid.level.eq("national"), "other"].item()
    assert abs((~comparable).mean() - other) < 3 * math.sqrt(other * (1 - other) / len(cars))

    draw = report["holder_first"]["draw"]
    assert draw["holders"]["sampled"] == cars.holder_type.value_counts().to_dict()
    assert draw["holders"]["expected"] == pytest.approx(
        {"private": (1 - other) * (1 - q).sum(), "company": (1 - other) * q.sum(), "other": other * len(cars)})
    for name, labels in (("by_group", town), ("by_length", length)):
        assert set(draw[name]) == set(labels)
        for label, row in draw[name].items():
            chosen = labels.eq(label)
            assert row == pytest.approx({"cars": chosen.sum(), "expected_share": q[chosen].mean(),
                                         "sampled_share": cars.holder_type[chosen & comparable].eq("company").mean()})
    assert TERMS_FILE in report["holder_first"]["tables"] and RULE_FILE in report["holder_first"]["tables"]
    assert set(cars.holder_source_level) == {"srv_rule_commute_length"}


def test_the_holder_of_a_person_depends_neither_on_the_order_nor_on_the_other_agents(drawn, drawn_again):
    again = drawn_again[0].set_index("owner_id").holder_type
    pd.testing.assert_series_equal(again, drawn[0].set_index("owner_id").holder_type.loc[again.index])


def test_an_empty_cell_of_the_report_has_no_share():
    rule, terms = holder_first.read_rule(DATA_PATH), holder_first.read_commute_terms(DATA_PATH)
    cars = pd.DataFrame({"household_id": [1], "car_slot": 0, "economic_status": "medium", "work_district": "03101",
                         "commute_km": 5.0})
    _, report = holder_first.draw_commuter_holders(cars, rule, terms, 0.0, 1)
    assert report["by_group"]["wob"] == report["by_length"]["from_75_km"] == {
        "cars": 0, "expected_share": None, "sampled_share": None}


@pytest.mark.parametrize("bad", [np.nan, np.inf, 0.0, -1.0])
def test_a_commute_without_a_length_raises(agents, bad):
    few = agents.head(200).copy()
    few.loc[few.index[few.modes.eq("car")][:2], "commute_km"] = bad
    with pytest.raises(ValueError, match="2 of .*commute"):
        _draw(few)


# ------------------------------------------------------------------------------------------------ cars of the holder


def test_private_and_company_cars_have_the_drive_types_of_their_tables(drawn):
    of_hannover = drawn[0][drawn[0].orig_ars.eq(HANNOVER)]
    private, household = (
        pd.read_csv(DERIVED / f"kba_kreis_fuel_{name}.csv", comment="#", dtype={"kreis_ags5": str})
        .set_index("kreis_ags5").loc[HANNOVER, DRIVE_TYPES].astype(float) for name in ("private", "household"))
    expected = {"private": private / private.sum(), "company": (household - private) / (household - private).sum()}
    for holder, shares in expected.items():
        drive = of_hannover.powertrain[of_hannover.holder_type.eq(holder)]
        # Four binomial standard errors and half a percentage point for the segments, which are drawn first.
        margin = 4 * np.sqrt(shares * (1 - shares) / len(drive)) + 0.005
        gap = (drive.value_counts(normalize=True).reindex(DRIVE_TYPES, fill_value=0.0) - shares).abs()
        assert (gap < margin).all(), f"{holder}: {gap.round(4).to_dict()} against {margin.round(4).to_dict()}"
        # The table of the other holder is far outside the margin.
        other = expected["company" if holder == "private" else "private"]
        assert (other - shares).abs()[["petrol", "bev"]].gt(2 * margin[["petrol", "bev"]]).all()


def test_only_company_cars_of_a_listed_site_have_its_marques(drawn, drawn_again):
    cars, _, report, *_ = drawn
    marques = ft.load_site_marques(DATA_PATH)[SITE]
    of_group, at_site, company = cars.brand.isin(marques), cars.work_sites.eq(SITE), cars.holder_type.eq("company")
    without_series = report["holder_first"]["draws"]["company"]["model_series"]["cars_without_a_series_of_the_marques"]
    assert (at_site & company).sum() > 500
    assert (at_site & company & ~of_group).sum() == without_series < 0.05 * (at_site & company).sum()
    counts = report["holder_first"]["marques"]
    assert counts["company_cars_with_a_group"] == counts["by_site"][SITE] == (at_site & company).sum()
    for free in (at_site & cars.holder_type.eq("private"), ~at_site & company):
        assert of_group[free].mean() < 0.7

    unrestricted, report = drawn_again
    assert "marques" not in report["holder_first"]
    company_at_site = unrestricted[unrestricted.work_sites.eq(SITE) & unrestricted.holder_type.eq("company")]
    assert len(company_at_site) > 100 and company_at_site.brand.isin(marques).mean() < 0.7


def test_a_share_of_the_marques_below_one_reaches_the_draw_of_the_groups(agents, monkeypatch):
    marque_groups, reports = holder_first.marque_groups, []

    def spy(*args):
        reports.append(marque_groups(*args)[2])
        raise _Drawn  # the groups are all that the share decides, so no sampler is built

    monkeypatch.setattr(holder_first, "marque_groups", spy)
    with pytest.raises(_Drawn):
        _draw(agents, share=0.5)
    at_site, with_group = (reports[0][name] for name in ("company_cars_at_a_listed_site", "company_cars_with_a_group"))
    assert at_site > 500 and abs(with_group - 0.5 * at_site) < 4 * math.sqrt(0.25 * at_site)


def test_the_age_step_moves_ages_between_the_holders_of_a_stock_without_a_warning(drawn, drawn_again):
    after, types, report, before, levels = drawn
    assert before.vehicle_id.tolist() == after.vehicle_id.tolist()
    kept = ["segment", "powertrain", "brand", "model", "holder_type"]
    pd.testing.assert_frame_equal(after[kept], before[kept].reset_index(drop=True))
    cells = ["kreis_ags5", "segment", "powertrain", "economic_status", "age", "euro_class"]
    pd.testing.assert_series_equal(after.rename(columns={"orig_ars": "kreis_ags5"}).value_counts(cells).sort_index(),
                                   before.value_counts(cells).sort_index())
    mean_age = [cars.groupby("holder_type").age.mean()["company"] for cars in (before, after)]
    assert mean_age[1] < mean_age[0] - 0.5
    assert set(after.type_id) <= set(types.type_id) and types.type_id.is_unique

    # The homes lie outside the region, so no car has an area. That is counted, but it is no warning.
    assert report["area_age"]["missing_area"] == report["area_age"]["cars"] == len(after)
    assert levels == ["INFO"]
    assert "area_age" not in drawn_again[1]


# ------------------------------------------------------------------------------------------------ the frames


@pytest.mark.parametrize("build, distances", [
    pytest.param(lambda **kwargs: home_choice.frames(modes={"car": 0.6, "pt": 0.4}, **kwargs), False, id="no-distance"),
    pytest.param(home_choice.real_home_case, True, id="reporting-days")])
def test_the_switch_changes_the_cars_only(build, distances):
    # Some seconds per case: both runs draw from the committed tables, and most of the time builds the samplers.
    states, results = [], []
    for options in ({}, dict(holder_first=True, workplace_places=PLACES, site_marque_share=1.0, area_age=True)):
        rng = np.random.default_rng(5)
        results.append(build(rng=rng, data_path=DATA_PATH, **SETTINGS, **options))
        states.append(rng.bit_generator.state)
    off, on = results
    assert states[0] == states[1] and off.keys() == on.keys()
    for name in off.keys() - {"vehicles", "vehicle_types", "fleet"}:
        if isinstance(off[name], pd.DataFrame):
            pd.testing.assert_frame_equal(on[name], off[name], obj=name)
        else:
            assert on[name] == off[name], name

    # The same vehicles in the same order, those of the mode car_passenger unchanged and without a holder.
    assert list(on["vehicles"].columns) == [*off["vehicles"].columns, "holder_type", "holder_source_level"]
    keys = ["owner_id", "mode", "vehicle_id"]
    pd.testing.assert_frame_equal(on["vehicles"][keys], off["vehicles"][keys])
    is_car = on["vehicles"]["mode"].eq("car")
    assert is_car.any() and on["vehicles"].holder_type.notna().equals(is_car)

    # Town, length and site of the draw are those of the agents: homes 21 km (NEAR), 60 km (OUTER) and several hundred km
    # (Munich) from the workplace, w_03101 at a site with listed marques.
    persons = on["persons"].set_index("person_id")
    cars = on["vehicles"][is_car].set_index("owner_id")
    json.dumps(on["fleet"])  # the stage writes it to its report file
    draw, marques = (on["fleet"]["holder_first"][name] for name in ("draw", "marques"))
    workplace = persons.work_location_id.loc[cars.index]
    assert draw["by_group"]["bs"]["cars"] == workplace.eq("w_03101").sum() > 0
    assert draw["by_group"]["sz"]["cars"] == workplace.eq("w_03102").sum() > 0
    home = pd.DataFrame(home_choice.points(on, 0), index=on["persons"].person_id).loc[cars.index]
    by_length = {name: row["cars"] for name, row in draw["by_length"].items()}
    near = (home == home_choice.NEAR).all(axis=1) | (home == home_choice.OUTER).all(axis=1)
    assert by_length == {"under_75_km": near.sum(), "from_75_km": (~near).sum()} and 0 < near.sum() < len(cars)
    company = cars[cars.holder_type.eq("company")]
    assert marques["company_cars_with_a_group"] == workplace[company.index].eq("w_03101").sum() > 0
    assert distances == ("employment_days" in on)

    # The report counts the agents whose length is the gate or station, also where no agent has a car. Here these are the
    # 40 agents from the Kreis without a Gemeinde. Without the switch it has no such entry.
    assert "holder_first" not in off.get("fleet", {})
    assert on["fleet"]["holder_first"]["commute"] == {"agents": len(persons), "from_the_gate_or_station": 0}
    no_car = home_choice.frames(modes={"pt": 1.0}, data_path=DATA_PATH, **SETTINGS, holder_first=True,
                                gemeinden=home_choice.gemeinden().query("ars5 != '09162'"))
    assert no_car["fleet"] == {"holder_first": {"commute": {"agents": 240, "from_the_gate_or_station": 40}}}


def test_the_marques_need_the_places_of_the_workplaces():
    with pytest.raises(ValueError, match="workplace_places"):
        home_choice.frames(data_path=DATA_PATH, **SETTINGS, holder_first=True, site_marque_share=1.0)


# ------------------------------------------------------------------------------------------------ configure and validate


class _Context:
    """Records what ``configure`` requests; afterwards only declared keys can be read, as in synpp."""

    def __init__(self, **config):
        self.values = {
            "cordon_enabled": True, "random_seed": 1, "data_path": DATA_PATH, "sampling_rate": 1.0,
            "vehicles_method": "household", "braunschweig.political_prefix": ["03101"],
            HOME_CHOICE_SWITCH: False, "cordon_incommuter_real_origin": False,
            incommuters._pt_connections.KEY_ENABLED: False, incommuters._incommuter_classes.KEY_ENABLED: False,
            incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_STRAIGHT_LINE, **config}
        self.declared, self.stages, self.configured = set(), set(), False
        incommuters.configure(self)
        self.configured = True

    def config(self, key, *default, **_options):
        assert key in self.declared or not self.configured, key
        self.declared.add(key)
        if default:
            self.values.setdefault(key, default[0])
        return self.values[key]

    def stage(self, name, **_options):
        self.stages.add(name)


def test_the_switch_requests_its_settings_and_the_places_only_where_it_acts():
    off, on, without_marques = _Context(**OFF), _Context(), _Context(fleet_site_marques_enabled=False)
    assert on.values[SWITCH] is True  # a new feature is on by default
    settings = {"fleet_site_marques_enabled", "fleet_site_marque_share", "fleet_area_age_enabled"}
    assert on.declared - off.declared == settings and not settings & off.declared
    assert on.stages - off.stages == {incommuters.WORKPLACE_PLACES_STAGE} and without_marques.stages == off.stages
    for elsewhere in ({"cordon_enabled": False}, {"vehicles_method": "default"}):
        assert SWITCH not in _Context(**elsewhere).declared


@pytest.mark.parametrize("change, keys", [
    ({"fleet_household_margins_enabled": False}, [SWITCH, "fleet_household_margins_enabled"]),
    ({"fleet_powertrain_first_enabled": False}, [SWITCH, "fleet_powertrain_first_enabled"]),
    ({"fleet_site_marque_share": 0.0}, ["fleet_site_marque_share"]),
    ({"fleet_site_marque_share": 1.5}, ["fleet_site_marque_share"])])
def test_a_missing_requirement_stops_the_build_of_the_stage_graph(change, keys):
    with pytest.raises(ValueError) as error:
        _Context(**change)
    assert all(key in str(error.value) for key in keys)
    _Context(**change, **OFF)


class _Drawn(Exception):
    """Stops the stage at the draw of the cars."""


@pytest.mark.parametrize("change, expected", [
    ({}, (True, 1.0, True)),
    ({"fleet_site_marque_share": 0.5, "fleet_area_age_enabled": False}, (True, 0.5, False)),
    ({"fleet_site_marques_enabled": False}, (True, None, True)),
    (OFF, (False, None, False))])
def test_the_stage_passes_the_settings_and_the_sites_to_the_draw(tmp_path, monkeypatch, change, expected):
    received = {}

    def draw(*_args, **kwargs):
        received.update(kwargs)
        raise _Drawn

    monkeypatch.setattr(incommuters, "build_incommuter_fleet", draw)
    with_sites = expected[1] is not None  # without the marques the stage must not ask for the places
    with pytest.raises(_Drawn):
        # No workplace of the fixture lies in the requested district (Wolfsburg), so they are drawn from the whole region.
        _execute(tmp_path, monkeypatch, enabled=False, vehicles_method="household", places=PLACES if with_sites else None,
                 flows=[("03241", "03103", 2000)], **change)
    assert tuple(received[name] for name in ("holder_first", "site_marque_share", "area_age")) == expected
    # The draw gets the district of the workplace, never the requested one; the listed site lies in Braunschweig.
    assert set(received["work_districts"]) == {"03101", "03102"}
    if with_sites:
        assert list(received["work_sites"] == "vw_braunschweig") == list(received["work_districts"] == "03101")
    else:
        assert received["work_sites"] is None


def test_the_token_names_the_tables_of_the_switch_only_while_it_is_active(tmp_path, monkeypatch):
    monkeypatch.setattr(synpp_tokens, "source_token", lambda *_args, **_kwargs: {})
    derived = tmp_path / ft.KBA_SUBDIR
    shutil.copytree(DERIVED, derived)

    def files(**config):
        return incommuters.validate(_Context(data_path=str(tmp_path), **{**WITHOUT_CANDIDATES, **config}))["files"]

    on, off = files(), files(**OFF)
    assert set(off) == {"vg250_ew", *ft.draw_paths(
        DATA_PATH, household_margins=True, powertrain_first=True, registered_ages=True)}
    assert on.keys() - off.keys() == {
        RULE_FILE, TERMS_FILE, "mid2023_holder.csv", "srv2023_holder.json", "mid2023_age_by_area_holder.csv",
        "fleet_site_marques.csv", "kba_kreis_fuel_private.csv", "kba_kreis_euro_private.csv",
        "mid2023_segment_by_holder.csv"}
    assert on.keys() - files(fleet_area_age_enabled=False).keys() == {"mid2023_age_by_area_holder.csv"}
    assert on.keys() - files(fleet_site_marques_enabled=False).keys() == {"fleet_site_marques.csv"}

    # A missing or unusable rule stops the build of the stage graph, and only with the switch.
    for name, builder in ((TERMS_FILE, "build_mid_commute_company_car_terms.py"),
                          (RULE_FILE, "build_srv_company_car_rule.py")):
        content = (derived / name).read_text(encoding="utf-8")
        (derived / name).write_text(json.dumps({**json.loads(content), "unknown": 1}), encoding="utf-8")
        with pytest.raises(ValueError, match=name):
            files()
        (derived / name).unlink()
        with pytest.raises(FileNotFoundError, match=builder):
            files()
        assert files(**OFF) == off
        (derived / name).write_text(content, encoding="utf-8")

    # A missing table names the script that writes it.
    for name, builder in (("mid2023_holder.csv", "build_mid_holder.py"), ("srv2023_holder.json", "build_mid_holder.py"),
                          ("mid2023_age_by_area_holder.csv", "build_mid_age_by_area_holder.py")):
        (derived / name).rename(derived / "absent")
        with pytest.raises(FileNotFoundError, match=builder):
            files()
        (derived / "absent").rename(derived / name)
    # The draw reads these, too; the stage does not require them before it runs.
    for name in ("mid2023_age_by_segment_status.csv", "mid2023_antrieb_by_status.csv"):
        with pytest.raises(FileNotFoundError, match="build_" + name.removesuffix(".csv").replace("mid2023", "mid")):
            ft.existing_paths(str(tmp_path / "empty"), [name])


# ------------------------------------------------------------------------------------------------ the terms of the length


def test_the_committed_terms_are_read_as_written():
    terms = holder_first.read_commute_terms(DATA_PATH)
    raw = json.loads((DERIVED / TERMS_FILE).read_text(encoding="utf-8"))
    assert (terms.from_km, terms.log_odds) == (raw["length_from_km"], raw["terms"]["length"])


@pytest.mark.parametrize("change, message", [
    pytest.param(lambda raw: raw.pop("audit"), "audit", id="missing-field"),
    pytest.param(lambda raw: raw.update(calibration={}), "calibration", id="unknown-field"),
    pytest.param(lambda raw: raw["length_from_km"].update(under_75_km=1), "under_75_km", id="first-limit-not-0"),
    pytest.param(lambda raw: raw["length_from_km"].update(from_75_km=0), "ascend", id="limits-not-ascending"),
    pytest.param(lambda raw: raw["length_from_km"].pop("from_75_km"), "from_75_km", id="limit-missing"),
    pytest.param(lambda raw: raw["terms"]["length"].pop("from_75_km"), "from_75_km", id="term-missing"),
    pytest.param(lambda raw: raw["terms"]["length"].update(under_75_km=0.1), "under_75_km", id="first-term-not-0"),
    pytest.param(lambda raw: raw["terms"]["length"].update(from_75_km=float("nan")), "from_75_km", id="term-nan"),
    pytest.param(lambda raw: raw["terms"]["length"].update(from_75_km="0.3"), "from_75_km", id="term-text"),
    pytest.param(lambda raw: raw["length_from_km"].update(from_75_km=float("inf")), "from_75_km", id="limit-infinite")])
def test_unusable_terms_raise(tmp_path, change, message):
    raw = json.loads((DERIVED / TERMS_FILE).read_text(encoding="utf-8"))
    change(raw)
    path = tmp_path / ft.KBA_SUBDIR / TERMS_FILE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        holder_first.read_commute_terms(tmp_path)
