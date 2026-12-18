"""Base primary assignment with the far-commuter set of the #419 joint day absence.

The education replacement needs attendance. Base assignment does not, so share
it before education gravity. With ``day_absence_joint_far_enabled`` the far
commuters are drawn here, before the general day absence reserves their slots.
The shift exchange preserves each worker's distance class and far side. The
final state stage verifies the exact far set again.
"""

import os

import numpy as np

from braunschweig import constants, synpp_tokens
from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.synthesis import escort_duty
from braunschweig.synthesis.commute_day import state
from synthesis.population.spatial.primary import locations as base

_HELPER_MODULES = (base, constants, reference, escort_duty, state)
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.gravity.taz_margins",
                                 "braunschweig.data.bbsr.regiostar",
                                 "synthesis.population.spatial.primary.candidates")
JOINT = "day_absence_joint_far_enabled"


def configure(context):
    base.configure(context)
    context.stage("synthesis.population.enriched")
    context.config("random_seed")
    context.config("data_path")
    context.config("cds_detour_factor", constants.ROUTED_DETOUR_FACTOR)
    if not context.config(JOINT, False):
        return
    context.stage("synthesis.population.trips")
    context.config("commute_day_far_threshold_km", 200.0)
    context.config("commute_day_absent_share_far", 1.0)
    if not (context.config("commute_day_state_enabled", True)
            and context.config("commute_day_shift_home_targets_enabled", False)):
        raise ValueError("Joint far accounting requires the reporting-day and home-target stages")


def validate(context):
    token = synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    if context.config(JOINT):
        token["home_quota_reference"] = synpp_tokens.text_file_sha256(os.path.join(
            context.config("data_path"), "braunschweig", "mid", reference.WORKDAY_LOCATION_TABLE))
    return token


def far_commuters(context, workplaces):
    trips = context.stage("synthesis.population.trips")
    persons = context.stage("synthesis.population.enriched")
    homes = context.stage("synthesis.population.spatial.home.locations")
    workers = state.assigned_distance_class(workplaces, homes, persons[["person_id", "household_id"]],
                                             float(context.config("cds_detour_factor")))
    classes = state.donor_distance_class_from_trips(trips)
    workers = workers.merge(classes[["person_id", "donor_distance_class"]], on="person_id",
                            how="left", validate="1:1")
    table = reference.load_workday_location_table(os.path.join(context.config("data_path"), "braunschweig", "mid"))
    rng = np.random.RandomState(int(context.config("random_seed")) + state.COMMUTE_DAY_SEED_OFFSET)
    initial, _ = state.draw_states(
        workers, table, rng, far_threshold_km=float(context.config("commute_day_far_threshold_km")),
        absent_share_far=float(context.config("commute_day_absent_share_far")),
        escort_persons=escort_duty.escort_person_ids(trips))
    return initial.loc[initial.commute_day_state.eq("absent"), "person_id"].tolist()


def execute(context):
    work, education = base.execute(context)
    result = {"locations": (work, education)}
    if context.config(JOINT):
        result["far_ids"] = far_commuters(context, work)
    return result
