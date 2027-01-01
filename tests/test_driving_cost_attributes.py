"""The cost per kilometre of the own car in the plans and of every car in the vehicles file (issue #930).

Both regional writer stages (``braunschweig.matsim.scenario.population`` and ``...vehicles``) run on one small synthetic
population; the expected costs are the hand calculations of ``tests/test_driving_costs.py`` on the committed table.
"""
from __future__ import annotations

import gzip
import shutil
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.costs import attach
from braunschweig.costs.driving_costs import TABLE_PATH
from braunschweig.matsim.scenario import population as POP
from braunschweig.matsim.scenario import vehicles as VEH
from tests.test_incommuter_subpopulation import (
    STUDENT_ID, SVB_ID, _ConfigureRecorder, _ExecuteContext, _one_day)

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
MATSIM_NS = "{http://www.matsim.org/files/dtd}"

BEV_HOME, PETROL_1498, PETROL_999, DIESEL = 0.1428, 0.1996, 0.1736, 0.1842
#: Mean of the residents' cars; the diesel car of the commuter from outside is not one of them.
RESIDENTS_MEAN = (BEV_HOME + PETROL_1498 + PETROL_999) / 3


def _vehicle(owner, vehicle_id, powertrain="", displacement_ccm=np.nan, main=True, mode="car", charging=""):
    return {"owner_id": owner, "vehicle_id": vehicle_id, "mode": mode,
            "type_id": "default_car_passenger" if mode == "car_passenger" else "default_car",
            "critair": "", "technology": "", "age": 0, "euro": 6, "powertrain": powertrain,
            "displacement_ccm": displacement_ccm, "fuel_detail": "", "holder_type": "private" if powertrain else "",
            "main_charging_location": charging, "owner_main_car": main}


#: Household 1: person 1 owns two cars (drives the electric one), person 2 has only a routing car and no licence.
#: Household 2: person 3 has a licence, but the household has no car. Household 3: person 4 owns one car.
RESIDENT_CARS = [
    _vehicle(1, "1:car:0", "petrol", 1498, main=False),
    _vehicle(1, "1:car:1", "bev", 0, charging="home_station"),
    _vehicle(1, "1:car_passenger", mode="car_passenger"),
    _vehicle(2, "2:car"),
    _vehicle(3, "3:car"),
    _vehicle(4, "4:car:0", "petrol", 999),
]


def _stages(resident_cars):
    days = [_one_day(person_id, home=Point(603250.0 + person_id, 5791250.0)) for person_id in (1, 2, 3, 4)]
    frames = {key: pd.concat([day[key] for day in days], ignore_index=True)
              for key in ("persons", "activities", "trips")}
    locations = pd.concat([day["locations"] for day in days], ignore_index=True)
    frames["persons"]["household_id"] = [1, 1, 2, 3]
    frames["persons"]["has_license"] = [True, False, True, True]
    frames["persons"]["car_availability"] = ["all", "all", "none", "all"]
    commuter, student = _one_day(SVB_ID, "incommuter"), _one_day(STUDENT_ID, "student_incommuter")
    commuter["vehicles"] = pd.DataFrame([_vehicle(SVB_ID, f"{SVB_ID}:car", "diesel")])
    student["vehicles"] = pd.DataFrame([_vehicle(STUDENT_ID, f"{STUDENT_ID}:car")])
    return {
        "synthesis.population.enriched": frames["persons"],
        "synthesis.population.spatial.locations": locations,
        "synthesis.vehicles.vehicles": (pd.DataFrame(), pd.DataFrame(resident_cars)),
        POP.DAY_TRIPS_STAGE: frames["trips"],
        POP.DAY_ACTIVITIES_STAGE: frames["activities"],
        "braunschweig.synthesis.incommuters": commuter,
        "braunschweig.synthesis.student_incommuters": student,
    }


def _config(enabled, **changes):
    config = {"cordon_enabled": True, "commute_day_state_enabled": False, "day_absence_enabled": False,
              "enable_urban_parking": False, "write_income_eur": False, "parking_zones_enabled": False,
              "remode_carless_car_legs": False, "household_vehicle_sharing_enabled": True,
              attach.KEY_ENABLED: enabled}
    if enabled:
        config.update(data_path=DATA_PATH, random_seed=1234)
    config.update(changes)
    return config


class _Context(_ExecuteContext):
    def set_info(self, name, value):
        self.info = {name: value}


def _run(stage, tmp_path, enabled, resident_cars=RESIDENT_CARS):
    """``(context, XML root, decompressed text)`` of one writer stage."""
    config = _config(enabled)
    declared = _ConfigureRecorder(config)
    stage.configure(declared)
    context = _Context(declared, _stages(resident_cars), config, tmp_path)
    output = stage.execute(context)
    with gzip.open(tmp_path / output, "rb") as stream:
        text = stream.read()
    return context, ElementTree.fromstring(text), text.decode("utf-8")


def _costs(elements, name):
    """``{id: value}`` of the attribute ``name``, which must be a java.lang.Double."""
    costs = {}
    for element_id, element in elements:
        for attribute in element.iter():
            if attribute.get("name") == name:
                assert attribute.get("class") == "java.lang.Double"
                costs[element_id] = float(attribute.text)
    return costs


def test_every_person_and_every_car_carries_the_cost_of_2025(tmp_path):
    population_context, population, _ = _run(POP, tmp_path, True)
    vehicles_context, vehicles, _ = _run(VEH, tmp_path, True)

    persons = _costs([(person.get("id"), person) for person in population.findall("person")], "drivingCostPerKm")
    cars = _costs([(car.get("id"), car) for car in vehicles.findall(f"{MATSIM_NS}vehicle")], "driving_cost_eur_per_km")

    assert persons == pytest.approx({
        "1": BEV_HOME,                          # the main car of two
        "2": (PETROL_1498 + BEV_HOME) / 2,      # no car of their own: the cars of the household
        "3": RESIDENTS_MEAN,                    # a household without cars
        "4": PETROL_999,
        str(SVB_ID): DIESEL,
        str(STUDENT_ID): RESIDENTS_MEAN,        # from outside without a fleet car
    }, abs=0.0005)
    # Routing cars and car_passenger vehicles have no cost.
    assert set(cars) == {"1:car:0", "1:car:1", "4:car:0", f"{SVB_ID}:car"}
    for person_id, car_id in (("1", "1:car:1"), ("4", "4:car:0"), (str(SVB_ID), f"{SVB_ID}:car")):
        assert persons[person_id] == cars[car_id]

    counts = population_context.info["driving_costs"]
    assert counts["persons"] == {
        "residents_who_may_choose_the_car": {"persons": 2, "own_car": 2, "household_mean": 0, "residents_mean": 0},
        "residents_who_may_drive": {"persons": 3, "own_car": 2, "household_mean": 0, "residents_mean": 1},
        "residents": {"persons": 4, "own_car": 2, "household_mean": 1, "residents_mean": 1},
        "from_outside": {"persons": 2, "own_car": 1, "household_mean": 0, "residents_mean": 1},
    }
    assert counts["cars"]["priced"] == 4
    assert vehicles_context.info["driving_costs"]["cars"] == counts["cars"]


def test_switched_off_neither_file_changes_and_nothing_is_requested(tmp_path):
    for stage in (POP, VEH):
        context, _, text = _run(stage, tmp_path, False)
        assert "drivingCostPerKm" not in text and "driving_cost" not in text
        assert not {attach.KEY_PARTS, attach.KEY_ENERGY_FACTOR} & set(context._declared.config_keys)
    declared = _ConfigureRecorder(_config(False))
    VEH.configure(declared)
    assert not {"data_path", "random_seed"} & set(declared.config_keys)


def test_a_fleet_without_drive_types_stops_instead_of_writing_zeros(tmp_path):
    legacy = [{key: value for key, value in car.items() if key != "powertrain"} for car in RESIDENT_CARS]
    for stage in (POP, VEH):
        with pytest.raises(ValueError, match="driving_cost_per_car_enabled.*vehicles_method"):
            _run(stage, tmp_path, True, legacy)


def test_a_fleet_car_without_a_drive_type_is_no_routing_car(tmp_path):
    """Its owner would get the mean of the household, and the log would count the car as a routing car."""
    cars = [dict(car, powertrain="", type_id="car_petrol_small") if car["vehicle_id"] == "1:car:1" else car
            for car in RESIDENT_CARS]
    for stage in (POP, VEH):
        with pytest.raises(ValueError, match="1:car:1"):
            _run(stage, tmp_path, True, cars)


@pytest.mark.parametrize("key, value", [(attach.KEY_ENABLED, "false"), (attach.KEY_PARTS, "fuel"),
                                        (attach.KEY_ENERGY_FACTOR, 0.0), (attach.KEY_ENERGY_FACTOR, True)])
@pytest.mark.parametrize("stage", [POP, VEH])
def test_an_invalid_setting_fails_in_configure(stage, key, value):
    with pytest.raises(ValueError, match=key):
        stage.configure(_ConfigureRecorder(_config(True, **{key: value})))


@pytest.mark.parametrize("stage", [POP, VEH])
def test_a_changed_table_changes_the_token_of_a_writer(stage, tmp_path):
    table = tmp_path / TABLE_PATH
    table.parent.mkdir(parents=True)
    shutil.copy(Path(DATA_PATH) / TABLE_PATH, table)

    def token(enabled):
        values = _config(enabled, data_path=str(tmp_path))
        return stage.validate(type("_Validate", (), {"config": lambda self, name: values[name]})())

    before = token(True)
    table.write_text(table.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert token(True) != before
    assert "files" not in token(False)
    assert {"braunschweig.costs.attach", "braunschweig.costs.driving_costs"} <= set(before["modules"])
