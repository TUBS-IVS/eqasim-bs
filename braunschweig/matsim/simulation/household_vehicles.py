"""Activate the matching eqasim household coordinator before either mode choice pass."""
import zipfile

from braunschweig.matsim import config_modules

CLASSES = tuple(
    "org/eqasim/braunschweig/household/" + name + ".class" for name in (
        "HouseholdCoordinator", "HouseholdDayChoice", "HouseholdVehicleQSimModule",
        "HouseholdCarTripConstraint", "HouseholdVehicleConfigGroup",
    )
) + (
    "org/eqasim/core/standalone_mode_choice/StandaloneModeChoicePerformer$AfterChoice.class",
    "org/matsim/core/config/ConfigUtils.class",
)


def apply(path, jar, ev_pricing):
    with zipfile.ZipFile(jar) as archive:
        missing = sorted(set(CLASSES) - set(archive.namelist()))
    if missing:
        raise RuntimeError(
            f"Household vehicle sharing requires a standalone eqasim-java-bs jar (-Pstandalone), missing {missing}")
    module = "DiscreteModeChoice"
    tours = config_modules.read_param(path, module, "tourConstraints")
    trips = config_modules.read_param(path, module, "tripConstraints")
    if tours is None or trips is None:
        raise ValueError("Missing DiscreteModeChoice constraints for household vehicles")
    tour_names = [name.strip() for name in tours.split(",")]
    if (tour_names.count("FromTripBased") != 1
            or sum(tour_names.count(k) for k in ("VehicleContinuity", "BorderTourVehicleContinuity")) != 1):
        raise ValueError("Household vehicles require FromTripBased and one vehicle continuity constraint")
    names = [name.strip() for name in trips.split(",") if name.strip()]
    if names.count("HouseholdCar") > 1:
        raise ValueError("Duplicate HouseholdCar trip constraint")
    config_modules.write_module(path, "braunschweigHouseholdVehicles", {"evPricing": str(ev_pricing).lower()})
    if "HouseholdCar" not in names:
        config_modules.set_param(path, module, "tripConstraints", ", ".join([*names, "HouseholdCar"]))
