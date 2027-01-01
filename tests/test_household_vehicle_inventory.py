"""Exercise the actual MATSim household references, including the last household."""
import gzip
import zipfile
from contextlib import nullcontext
from unittest.mock import Mock
from xml.etree import ElementTree

import pandas as pd
import pytest

from braunschweig.matsim.scenario import households


def _inputs():
    persons = pd.DataFrame({
        "person_id": [20, 10, 11], "household_id": [2, 1, 1], "number_of_cars": [0, 2, 2],
        "census_household_id": [42, 41, 41], "household_income": ["1000"] * 3,
        "high_income": [False] * 3, "car_availability": ["none", "all", "some"],
        "has_license": [False, True, True], "bicycle_availability": ["all"] * 3,
    })
    vehicles = pd.DataFrame({
        "owner_id": [10, 10, 11, 20, 20], "household_id": [1, 1, 1, 1, None],
        "mode": ["car"] * 4 + ["car_passenger"],
        "vehicle_id": ["10:car:0", "10:car:1", "11:car", "20:car", "20:passenger"],
        "type_id": ["petrol", "bev", "default_car", "default_car", "passenger"],
    })
    return persons, vehicles


def test_native_inventory_and_legacy_xml(tmp_path):
    persons, vehicles = _inputs()
    ctx = Mock()
    ctx.path.return_value = str(tmp_path)
    ctx.progress.return_value = nullcontext(Mock())
    ctx.stage.side_effect = {"synthesis.population.enriched": persons,
                             "synthesis.vehicles.vehicles": (None, vehicles)}.__getitem__
    config = {"cordon_enabled": False, "household_vehicle_sharing_enabled": True,
              "household_driver_preference_enabled": False}
    ctx.config.side_effect = config.__getitem__

    def read():
        with gzip.open(tmp_path / households.execute(ctx), "rb") as stream:
            return ElementTree.parse(stream).getroot()

    first, last = read()
    assert [v.get("refId") for v in first.findall("{*}vehicles/{*}vehicleDefinitionId")] == [
        "10:car:0", "10:car:1"]
    assert last.find("{*}vehicles") is None
    assert [child.tag.split("}")[-1] for child in first] == ["members", "vehicles", "attributes"]
    assert first.find(".//{*}attribute[@name='usualCarUsePair']") is None
    config["household_vehicle_sharing_enabled"] = False
    assert read().find(".//{*}vehicles") is None


@pytest.mark.parametrize("column,value", [
    ("vehicle_id", "10:car:0"), ("vehicle_id", None), ("type_id", "default_car"),
    ("owner_id", 20), ("household_id", 2),
])
def test_bad_car_references_fail_at_export(column, value):
    persons, vehicles = _inputs()
    vehicles.loc[1, column] = value
    with pytest.raises(ValueError):
        households.resident_inventory(persons, vehicles)


def test_sharing_requires_matching_jar_and_preserves_existing_constraints(tmp_path):
    from braunschweig.matsim.simulation import household_vehicles as sharing

    config = tmp_path / "config.xml"
    config.write_text(
        '<config>\n\t<module name="DiscreteModeChoice">\n'
        '\t\t<param name="tripConstraints" value="StrollNonMotorised" />\n'
        '\t\t<param name="tourConstraints" value="FromTripBased, VehicleContinuity" />\n'
        '\t</module>\n</config>\n')
    jar = tmp_path / "eqasim.jar"
    original = config.read_bytes()
    # The regular Maven verify jar has the regional classes but no bundled MATSim.
    with zipfile.ZipFile(jar, "w") as archive:
        for entry in sharing.CLASSES:
            if entry.startswith("org/eqasim/braunschweig/"):
                archive.writestr(entry, b"")
    with pytest.raises(RuntimeError, match="Household"):
        sharing.apply(config, jar, True, 0.001)
    assert config.read_bytes() == original
    # A jar from before the limit (all classes, but no such parameter) and a share outside 0 to 1 edit nothing.
    with zipfile.ZipFile(jar, "w") as archive:
        for entry in sharing.CLASSES:
            archive.writestr(entry, b"")
    with pytest.raises(RuntimeError, match="maxUnresolvedShare"):
        sharing.apply(config, jar, True, 0.001)
    with zipfile.ZipFile(jar, "w") as archive:
        for entry in sharing.CLASSES:
            archive.writestr(entry, b"maxUnresolvedShare")
    with pytest.raises(ValueError, match="household_vehicle_max_unresolved_share"):
        sharing.apply(config, jar, True, 1.5)
    assert config.read_bytes() == original
    sharing.apply(config, jar, True, 0.00001)
    first = config.read_bytes()
    sharing.apply(config, jar, True, 0.00001)
    assert config.read_bytes() == first
    assert b'StrollNonMotorised, HouseholdCar' in first
    assert b'FromTripBased, VehicleContinuity' in first
    assert b'braunschweigHouseholdVehicles' in first
    assert b'name="maxUnresolvedShare" value="0.00001"' in first


def test_restricted_comparison_reaches_only_the_verified_household(tmp_path, monkeypatch):
    from braunschweig.popsim import driver_preference

    persons, vehicles = _inputs()
    persons.loc[persons.household_id == 1, "number_of_cars"] = 1
    ctx = Mock()
    ctx.path.return_value = str(tmp_path)
    ctx.progress.return_value = nullcontext(Mock())
    ctx.stage.side_effect = {"synthesis.population.enriched": persons, "synthesis.population.sampled": persons,
                             "synthesis.vehicles.vehicles": (None, vehicles.drop(index=1))}.__getitem__
    config = {"cordon_enabled": False, "household_vehicle_sharing_enabled": True,
              "household_driver_preference_enabled": True}
    ctx.config.side_effect = config.__getitem__
    monkeypatch.setattr(driver_preference, "ranked_pairs", lambda sampled, enriched: {1: (11, 10)})
    with gzip.open(tmp_path / households.execute(ctx), "rb") as stream:
        first, last = ElementTree.parse(stream).getroot()
    assert first.find(".//{*}attribute[@name='usualCarUsePair']").text == "11,10"
    assert last.find(".//{*}attribute[@name='usualCarUsePair']") is None


def test_missing_licence_is_not_a_licence():
    persons, vehicles = _inputs()
    persons.loc[1, "has_license"] = None
    with pytest.raises(ValueError, match="has_license"):
        households.resident_inventory(persons, vehicles)
