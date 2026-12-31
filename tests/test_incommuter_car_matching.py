"""The cars of commuters from outside go with the length of their way to work (``fleet_car_matching_enabled``, #929).

The lifts of the statistical test are made up; it shows that the draw follows them and validates nothing. The commuters are
made up, too.
"""
from __future__ import annotations

import json
import shutil

import numpy as np
import pandas as pd
import pytest

from braunschweig import synpp_tokens
from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis import incommuters
from braunschweig.synthesis.vehicles import age_assignment, car_matching, holder, holder_first
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from tests.test_incommuter_holder_first import (
    DATA_PATH, DERIVED, HANNOVER, PLACES, SETTINGS, SITE, SITE_DISTRICT, SWITCH as HOLDER_FIRST, _Context, _Drawn)
from tests.test_incommuter_stage_wiring import _execute

SWITCH = "fleet_car_matching_enabled"
SEED = 8


@pytest.fixture(scope="module", autouse=True)
def shared_samplers():
    """One sampler per holder for the whole file: to build one takes longer than a draw, and it does not depend on the cars."""
    built, build = {}, fs.FleetSampler.from_data_path

    def once(*args, **kwargs):
        name = kwargs["holder"]
        if name not in built:
            built[name] = build(*args, **kwargs)
        return built[name]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(fs.FleetSampler, "from_data_path", once)
        yield


def _commuters(n):
    """Commuters of one district with 100 km to work, so 200 km a day. Some work at a site with listed marques."""
    rng = np.random.default_rng(3)
    work = rng.choice(["03101", SITE_DISTRICT], n)
    return {"person_ids": np.arange(n) + 50_000, "modes": np.full(n, "car"), "orig_ars": np.full(n, HANNOVER),
            "economic_status": rng.choice(["low", "medium", "high"], n), "ages": rng.integers(20, 66, n).astype(float),
            "commute_km": np.full(n, 100.0), "work_districts": work,
            "work_sites": np.where(work == SITE_DISTRICT, SITE, "")}


def _draw(commuters, **options):
    """The cars, the types, the report and the state of the shared generator after the draw."""
    report, rng = {}, np.random.default_rng(SEED)
    types, vehicles = incommuters.build_incommuter_fleet(
        **commuters, data_path=DATA_PATH, rng=rng, **SETTINGS, holder_first=True, site_marque_share=1.0, area_age=True,
        report=report, **options)
    return vehicles, types, report, rng.bit_generator.state


@pytest.fixture(scope="module")
def off_and_on():
    """The same commuters without and with the switch. A long day has the lift 3 for diesel cars and 1 for all others."""
    lifts = car_matching.read_work_lifts(DATA_PATH)
    long_diesel = lifts["drive"].eq("diesel") & lifts["day_km_class"].eq("150_plus")
    # 6,000 commuters, as many as the limits of the diesel share need: its standard error is then 0.6 percentage points.
    commuters = _commuters(6_000)
    apply_area_age, persons_of_a_step = age_assignment.apply_area_age, []

    def spy(cars, *args, **kwargs):
        persons_of_a_step.append(cars["household_id"])
        return apply_area_age(cars, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(car_matching, "read_work_lifts", lambda _path: lifts.assign(lift=np.where(long_diesel, 3.0, 1.0)))
        off = _draw(commuters)
        patch.setattr(age_assignment, "apply_area_age", spy)
        return off, _draw(commuters, car_matching=True), persons_of_a_step


def test_without_the_switch_every_commuter_has_the_car_of_the_draw_per_holder():
    commuters = _commuters(300)
    vehicles, types, report, state = _draw(commuters, car_matching=False)

    # The steps of the draw before the switch: one row per commuter and one integer of the shared generator.
    rng = np.random.default_rng(SEED)
    seed = int(rng.integers(0, 2**31 - 1))
    cars = pd.DataFrame({
        "household_id": commuters["person_ids"], "car_slot": 0, "vehicle_id": [f"{pid}:car" for pid in commuters["person_ids"]],
        "economic_status": commuters["economic_status"], "kreis_ags5": HANNOVER, "gemeinde": np.nan, "raumtyp": np.nan,
        "owner_age": commuters["ages"], "work_district": commuters["work_districts"], "commute_km": commuters["commute_km"]})
    _, mid_holders, _ = holder.read_tables(DATA_PATH)
    cars, _ = holder_first.draw_commuter_holders(cars, holder_first.read_rule(DATA_PATH), holder_first.read_commute_terms(
        DATA_PATH), holder.national_other_share(mid_holders), seed)
    register = pd.DataFrame({"person_id": cars["household_id"], "work_site_id": commuters["work_sites"]})
    cars["marque_group"], marques_of, _ = holder_first.marque_groups(
        cars.assign(owner_id=cars["household_id"]), register, ft.load_site_marques(DATA_PATH), 1.0, seed)
    drawn, drawn_types = holder_first.sample_per_holder(cars, DATA_PATH, seed, marques_of, {}, log_label="test",
                                                        population_label="test", **SETTINGS)
    drawn = age_assignment.apply_area_age(drawn, DATA_PATH, seed, expect_area=False)

    same = ["vehicle_id", "type_id", "age", "segment", "powertrain", "euro_class", "brand", "model", "holder_type",
            "holder_source_level"]
    pd.testing.assert_frame_equal(vehicles[same], drawn[same].reset_index(drop=True))
    pd.testing.assert_frame_equal(types, drawn_types)
    assert state == rng.bit_generator.state
    assert set(report) == {"holder_first", "area_age"} and report["area_age"]["cars"] == 300
    assert "counts_describe" not in report["holder_first"] and "counts_describe" not in report["area_age"]


def test_the_switch_changes_neither_the_holder_nor_the_number_of_cars_nor_the_shared_generator(off_and_on):
    (off, _, off_report, off_state), (on, types, report, state), _ = off_and_on
    assert state == off_state and list(on.columns) == list(off.columns)
    place = ["owner_id", "mode", "vehicle_id", "holder_type", "holder_source_level"]
    pd.testing.assert_frame_equal(on[place], off[place])
    assert set(on["type_id"]) == set(types["type_id"]) and types["type_id"].is_unique
    # Every candidate has the marques of its commuter's work site.
    at_site = on["owner_id"].isin(on["owner_id"][_commuters(len(on))["work_sites"] == SITE]) & on["holder_type"].eq("company")
    assert at_site.sum() > 50 and on["brand"][at_site].isin(ft.load_site_marques(DATA_PATH)[SITE]).mean() > 0.9

    # The report counts cars, and says where it counts candidates.
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    matching = report["car_matching"]
    assert (matching["cars"], matching["candidates_per_car"]) == (len(on), 10)
    assert {name: row["cars"] for name, row in matching["by_day_km_class"].items()} == {
        "under_50": 0, "50_to_100": 0, "100_to_150": 0, "150_plus": len(on)}
    assert matching["by_day_km_class"]["under_50"]["mean_lift_of_the_chosen"] is None
    drives = matching["share_by_drive"]
    assert drives["diesel"]["chosen"] == pytest.approx(on["powertrain"].eq("diesel").mean())
    motorhome = on["segment"].eq(car_matching.MOTORHOME_SEGMENT)
    assert matching["motorhomes"]["chosen"] == motorhome.sum() > 0
    long_day = matching["by_day_km_class"]["150_plus"]
    assert long_day["mean_lift_of_the_chosen"] == pytest.approx(1 + 2 * on["powertrain"][~motorhome].eq("diesel").mean())
    assert 1 < long_day["mean_lift_of_the_candidates"] < long_day["mean_lift_of_the_chosen"]
    assert report["holder_first"]["draw"] == off_report["holder_first"]["draw"]
    assert sum(counts["cars"] for counts in report["holder_first"]["draws"].values()) == 10 * len(on)
    for block in ("holder_first", "area_age"):
        assert "10 candidates per car" in report[block]["counts_describe"]


def test_the_candidates_of_a_person_do_not_exchange_their_ages(off_and_on):
    # Else a company car that is alone in its district, size, drive type and status would get the lower ages from its own
    # candidates: 0.7 years on average with 20,000 commuters from all districts, too many to show it here.
    persons_of_a_step = off_and_on[2]
    assert all(persons.is_unique for persons in persons_of_a_step)
    assert sum(map(len, persons_of_a_step)) == 10 * 6_000 == off_and_on[1][2]["area_age"]["cars"]


def test_a_kind_of_car_becomes_as_much_more_frequent_as_its_lift_asks(off_and_on):
    p, share = (cars["powertrain"].eq("diesel").mean() for cars, *_ in off_and_on[:2])
    expected = 3 * p / (1 + 2 * p)
    # Ten candidates make the effect a little weaker than the lift.
    assert p + 0.8 * (expected - p) < share < expected + 0.02


def test_a_motorhome_is_taken_as_often_as_it_is_among_the_candidates(monkeypatch):
    # The lifts say nothing about motorhomes, whose size class is the one that they favour here. The candidates are made up, so
    # that no sampler is needed: 0, 3 or 10 motorhomes among the ten, the others half small and half large.
    commuters = _commuters(9_000)
    motorhomes = np.tile([0, 3, 10], 3_000)

    def candidates(cars, _data_path, _seed, _marques_of, counts, **_settings):
        counts["tables"] = []
        slot = cars["car_slot"].to_numpy()
        segment = np.where(slot < np.repeat(motorhomes, 10), "wohnmobile", np.where(slot % 2 == 0, "suv", "minis"))
        return cars.assign(segment=segment, powertrain="petrol", age=3, euro_class="euro6", brand="", model="",
                           type_id="t"), pd.DataFrame({"type_id": ["t"]})

    lifts = car_matching.read_work_lifts(DATA_PATH)
    monkeypatch.setattr(car_matching, "read_work_lifts", lambda _path: lifts.assign(
        lift=np.where(lifts["size"].eq("larger"), 50.0, 1.0)))
    monkeypatch.setattr(holder_first, "sample_per_holder", candidates)
    report = {}
    _, cars = incommuters.build_incommuter_fleet(
        **commuters, data_path=DATA_PATH, rng=np.random.default_rng(SEED), **SETTINGS, holder_first=True, car_matching=True,
        report=report)
    motorhome = cars["segment"].eq("wohnmobile")
    share = motorhome.groupby(motorhomes).mean()
    assert share[0] == 0 and share[10] == 1
    assert abs(share[3] - 0.3) < 4 * np.sqrt(0.3 * 0.7 / 3_000)
    assert cars["segment"][~motorhome].eq("suv").mean() > 0.95  # the others follow their lifts
    assert report["car_matching"]["motorhomes"] == {"candidates": 39_000, "chosen": motorhome.sum()}


def test_the_draw_refuses_the_switch_without_a_holder():
    with pytest.raises(ValueError, match="car_matching needs holder_first"):
        incommuters.build_incommuter_fleet(**_commuters(2), data_path=DATA_PATH, rng=np.random.default_rng(1),
                                           car_matching=True)


# ------------------------------------------------------------------------------------------------ the stage


def test_the_stage_needs_the_holder_only_where_it_draws_german_cars():
    assert _Context().values[SWITCH] is True  # a new feature is on by default
    with pytest.raises(ValueError) as error:
        _Context(**{HOLDER_FIRST: False})
    assert SWITCH in str(error.value) and HOLDER_FIRST in str(error.value)
    _Context(**{HOLDER_FIRST: False, SWITCH: False})
    for elsewhere in ({"cordon_enabled": False}, {"vehicles_method": "default"}):
        assert SWITCH not in _Context(**{HOLDER_FIRST: False, **elsewhere}).declared


@pytest.mark.parametrize("on", [True, False])
def test_the_stage_passes_the_switch_to_the_draw(tmp_path, monkeypatch, on):
    received = {}

    def draw(*_args, **kwargs):
        received.update(kwargs)
        raise _Drawn

    monkeypatch.setattr(incommuters, "build_incommuter_fleet", draw)
    with pytest.raises(_Drawn):
        _execute(tmp_path, monkeypatch, enabled=False, vehicles_method="household", places=PLACES,
                 flows=[("03241", "03103", 2000)], **{SWITCH: on})
    assert received["car_matching"] is on


def test_the_token_names_the_lifts_only_with_the_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(synpp_tokens, "source_token", lambda *_args, **_kwargs: {})
    derived = tmp_path / ft.KBA_SUBDIR
    shutil.copytree(DERIVED, derived)

    def files(on):
        return incommuters.validate(_Context(data_path=str(tmp_path), **{SWITCH: on}))["files"]

    first = files(True)
    assert first.keys() - files(False).keys() == {car_matching.WORK_LIFTS_FILE}
    path = derived / car_matching.WORK_LIFTS_FILE
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([*lines[:-1], lines[-1].rsplit(",", 1)[0] + ",0.5"]) + "\n", encoding="utf-8")
    assert files(True)[path.name] != first[path.name]
    path.unlink()
    with pytest.raises(FileNotFoundError, match="build_mid_car_household_factors.py"):
        files(True)
    files(False)
