"""Activate the matching eqasim household coordinator before either mode choice pass."""
import math
import zipfile
from decimal import Decimal

from braunschweig.matsim import config_modules

#: Pipeline key and default of the limit the Java config group reads as ``maxUnresolvedShare``.
KEY_MAX_UNRESOLVED_SHARE = "household_vehicle_max_unresolved_share"
DEFAULT_MAX_UNRESOLVED_SHARE = 0.001
_CONFIG_GROUP = "org/eqasim/braunschweig/household/HouseholdVehicleConfigGroup.class"

CLASSES = tuple(
    "org/eqasim/braunschweig/household/" + name + ".class" for name in (
        "HouseholdCoordinator", "HouseholdDayChoice", "HouseholdVehicleQSimModule",
        "HouseholdCarTripConstraint", "HouseholdVehicleConfigGroup",
    )
) + (
    "org/eqasim/core/standalone_mode_choice/StandaloneModeChoicePerformer$AfterChoice.class",
    "org/matsim/core/config/ConfigUtils.class",
)


def max_unresolved_share_text(value):
    """The limit as plain decimal text for the MATSim config; raise unless it is a number from 0 to 1."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{KEY_MAX_UNRESOLVED_SHARE} must be a number from 0 to 1, got {value!r}")
    return format(Decimal(repr(float(value))), "f")


def apply(path, jar, ev_pricing, max_unresolved_share):
    share = max_unresolved_share_text(max_unresolved_share)
    with zipfile.ZipFile(jar) as archive:
        missing = sorted(set(CLASSES) - set(archive.namelist()))
        if missing:
            raise RuntimeError(
                f"Household vehicle sharing requires a standalone eqasim-java-bs jar (-Pstandalone), missing {missing}")
        if b"maxUnresolvedShare" not in archive.read(_CONFIG_GROUP):
            raise RuntimeError(f"Household vehicle sharing requires an eqasim-java-bs jar whose household config group "
                               f"knows the parameter maxUnresolvedShare; {jar} is older")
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
    config_modules.write_module(path, "braunschweigHouseholdVehicles",
                                {"evPricing": str(ev_pricing).lower(), "maxUnresolvedShare": share})
    if "HouseholdCar" not in names:
        config_modules.set_param(path, module, "tripConstraints", ", ".join([*names, "HouseholdCar"]))
