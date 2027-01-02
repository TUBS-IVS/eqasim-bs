"""How vehicles share a road in the MATSim run: overtaking, queue growth and travel times per mode (#829, ADR-0319).

MATSim's defaults keep the order of entry on every link (``linkDynamics`` FIFO). With trucks of 80 km/h every car
behind a truck then drives 80 km/h, also on three lanes, and the router prefers any parallel road without trucks.
The settings are edited into the FINAL config, after the cordon cut and the freight injection rewrote it and before
the initial mode choice copies it.
"""
import logging
import zipfile

from braunschweig.matsim import config_modules

logger = logging.getLogger(__name__)
_LOG_TAG = "[road dynamics]"

#: ``PassingQ`` lets a faster vehicle leave a link before a slower one; flow and storage capacity stay binding.
#: SeepageQ is not offered: it needs a seep mode, and no two-wheelers are simulated on the road.
KEY_LINK_DYNAMICS = "matsim_qsim_link_dynamics"
DEFAULT_LINK_DYNAMICS = "PassingQ"
LINK_DYNAMICS = ("FIFO", "PassingQ")
#: ``kinematicWaves`` frees the space of a leaving vehicle with the backward speed of a real queue and limits the inflow
#: of a lane by the fundamental diagram; ``queue`` frees it at once.
KEY_TRAFFIC_DYNAMICS = "matsim_qsim_traffic_dynamics"
DEFAULT_TRAFFIC_DYNAMICS = "kinematicWaves"
TRAFFIC_DYNAMICS = ("queue", "kinematicWaves")
#: True: the router reads the link travel times of cars and trucks apart; false: one mean of both.
KEY_SEPARATE_TRAVEL_TIMES = "matsim_separate_travel_times"
DEFAULT_SEPARATE_TRAVEL_TIMES = True

#: Gives passengers the car travel times and trucks at least those; without it both see free flow where no vehicle of
#: their mode was measured.
TRAVEL_TIMES_MODULE_CLASS = "org/eqasim/braunschweig/travel_time/SeparateTravelTimesModule.class"


def _choice(value, key, options):
    if value not in options:
        raise ValueError(f"{key} must be one of {', '.join(options)}, got {value!r}")
    return value


def configure(context):
    """Declare the three keys and refuse an unknown value before the pipeline runs."""
    _choice(context.config(KEY_LINK_DYNAMICS, DEFAULT_LINK_DYNAMICS), KEY_LINK_DYNAMICS, LINK_DYNAMICS)
    _choice(context.config(KEY_TRAFFIC_DYNAMICS, DEFAULT_TRAFFIC_DYNAMICS), KEY_TRAFFIC_DYNAMICS, TRAFFIC_DYNAMICS)
    separate = context.config(KEY_SEPARATE_TRAVEL_TIMES, DEFAULT_SEPARATE_TRAVEL_TIMES)
    if not isinstance(separate, bool):
        raise ValueError(f"{KEY_SEPARATE_TRAVEL_TIMES} must be true or false, got {separate!r}")


def require_support_in_jar(jar):
    """Raise RuntimeError when ``jar`` lacks the Java module that separate travel times need."""
    with zipfile.ZipFile(jar) as archive:
        if TRAVEL_TIMES_MODULE_CLASS not in archive.namelist():
            raise RuntimeError(f"{KEY_SEPARATE_TRAVEL_TIMES} requires an eqasim-java-bs jar with "
                               f"{TRAVEL_TIMES_MODULE_CLASS}, otherwise car passengers travel at free flow: {jar}. "
                               "Update eqasim-java-bs and build it again")


def apply(path, link_dynamics, traffic_dynamics, separate_travel_times):
    """Edit the three settings into the config ``path``. The caller checks the jar before (``require_support_in_jar``)."""
    _choice(link_dynamics, KEY_LINK_DYNAMICS, LINK_DYNAMICS)
    _choice(traffic_dynamics, KEY_TRAFFIC_DYNAMICS, TRAFFIC_DYNAMICS)
    for module, name, value in (
            ("qsim", "linkDynamics", link_dynamics),
            ("qsim", "trafficDynamics", traffic_dynamics),
            ("travelTimeCalculator", "separateModes", "true" if separate_travel_times else "false")):
        previous = config_modules.set_param(path, module, name, value)
        logger.info("%s %s.%s = %s (generated value %s; ADR-0319)", _LOG_TAG, module, name, value, previous)
