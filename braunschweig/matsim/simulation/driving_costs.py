"""Switch the driving cost per car on in the prepared MATSim config, before either mode choice pass (issue #930).

With the module ``braunschweigDrivingCosts`` the Java car cost models price a car trip with the person attribute
``drivingCostPerKm`` that the writer stages put into the plans (``braunschweig.costs.attach``, same pipeline switch).
"""
import math
import zipfile
from decimal import Decimal

from braunschweig.matsim import config_modules

#: Pipeline key and default of the utils added to the constant of the car (Java parameter ``carConstantShift_u``).
KEY_CAR_CONSTANT_SHIFT = "driving_cost_car_constant_shift_u"
DEFAULT_CAR_CONSTANT_SHIFT = 0.0
MODULE = "braunschweigDrivingCosts"

CLASSES = tuple(
    "org/eqasim/braunschweig/mode_choice/costs/" + name + ".class"
    for name in ("DrivingCost", "DrivingCostConfigGroup", "DrivingCostPopulationCheck")
)


def car_constant_shift_text(value):
    """The shift as plain decimal text for the MATSim config; raise unless it is a finite number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{KEY_CAR_CONSTANT_SHIFT} must be a finite number (utils), got {value!r}")
    return format(Decimal(repr(float(value))), "f")


def apply(path, jar, car_constant_shift_u):
    """Write the module into the config ``path``; raise before any edit when ``jar`` lacks the Java classes."""
    shift = car_constant_shift_text(car_constant_shift_u)
    with zipfile.ZipFile(jar) as archive:
        missing = sorted(set(CLASSES) - set(archive.namelist()))
    if missing:
        raise RuntimeError(f"The driving cost per car requires a standalone eqasim-java-bs jar (-Pstandalone) that "
                           f"knows it, {jar} is missing {missing}")
    config_modules.write_module(path, MODULE, {"enabled": "true", "carConstantShift_u": shift})
