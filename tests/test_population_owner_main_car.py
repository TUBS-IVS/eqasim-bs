"""The car that a person with several cars drives (#910).

The person attribute ``vehicles`` has one vehicle per mode. The household fleet marks in ``owner_main_car`` which car of an
owner that is (tests/test_fleet_holder_first_stage.py); here the regional writer runs on frames with and without the column.
"""
from __future__ import annotations

import gzip
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import pytest

import matsim.scenario.population as pop
from braunschweig.matsim.scenario import population as POP
from braunschweig.synthesis.vehicles.cars import household
from tests.test_incommuter_subpopulation import (
    STUDENT_ID, SVB_ID, _ConfigureRecorder, _ExecuteContext, _wrapper_stages)

SVB_CAR, STUDENT_CAR = (f'{{"car":"{person}:car"}}' for person in (SVB_ID, STUDENT_ID))


def _written_vehicles(tmp_path, main_car, sharing=False):
    """The attribute ``vehicles`` per person. The resident owns two cars; ``main_car`` ``None`` leaves the column out."""
    stages = _wrapper_stages()
    # As synthesis.vehicles.vehicles returns them: the passenger vehicles have no value.
    vehicles = pd.DataFrame({"owner_id": 1, "vehicle_id": ["1:car:0", "1:car:1", "1:car_passenger"],
                             "mode": ["car", "car", "car_passenger"]})
    if main_car is not None:
        vehicles["owner_main_car"] = pd.Series([*main_car, np.nan], dtype=object)
    stages["synthesis.vehicles.vehicles"] = (pd.DataFrame(), vehicles)
    config = {"cordon_enabled": True, "commute_day_state_enabled": False, "day_absence_enabled": False,
              "enable_urban_parking": False, "write_income_eur": False, "parking_zones_enabled": False,
              "remode_carless_car_legs": True, "household_vehicle_sharing_enabled": sharing}
    declared = _ConfigureRecorder(config)
    POP.configure(declared)
    POP.execute(_ExecuteContext(declared, stages, config, tmp_path))
    with gzip.open(tmp_path / "population.xml.gz", "rb") as stream:
        root = ElementTree.parse(stream).getroot()
    assert {leg.get("mode") for leg in root.iter("leg")} == {"car"}
    return {person.get("id"): person.find("./attributes/attribute[@name='vehicles']").text for person in root.iter("person")}


# With household sharing the wrapper leaves one vehicle per owner and mode before the writer sees them.
@pytest.mark.parametrize("sharing", [False, True])
@pytest.mark.parametrize("main_car, driven", [([False, True], "1:car:1"), ([True, False], "1:car:0")])
def test_the_population_names_the_main_car_and_in_commuters_keep_theirs(tmp_path, main_car, driven, sharing):
    assert household.OWNER_MAIN_CAR == pop.OWNER_MAIN_CAR_COLUMN == "owner_main_car"
    assert _written_vehicles(tmp_path, main_car, sharing) == {
        "1": f'{{"car":"{driven}","car_passenger":"1:car_passenger"}}', str(SVB_ID): SVB_CAR, str(STUDENT_ID): STUDENT_CAR}


def test_without_the_column_every_owned_car_is_listed_as_before(tmp_path):
    assert _written_vehicles(tmp_path, None) == {
        "1": '{"car":"1:car:0","car":"1:car:1","car_passenger":"1:car_passenger"}',
        str(SVB_ID): SVB_CAR, str(STUDENT_ID): STUDENT_CAR}


@pytest.mark.parametrize("main_car, message", [
    # The person would silently lose the car, and its car legs would become passenger legs.
    ([False, False], "no main car"),
    (["true", "false"], "owner_main_car"),
])
def test_an_unusable_main_car_raises(tmp_path, main_car, message):
    with pytest.raises(ValueError, match=message):
        _written_vehicles(tmp_path, main_car)
