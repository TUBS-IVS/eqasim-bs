"""Shared base assignment for the two independent #419 sensitivities.

The education replacement needs attendance. Base assignment does not, so share
it before education gravity. The shift exchange preserves each worker's distance
class and far side. The final state stage verifies the exact far set again.
"""

import os

import numpy as np

from braunschweig import constants, synpp_tokens
from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.data.verbindungen import work_od, zones
from braunschweig.locations.synthesis import external_day
from braunschweig.synthesis import escort_duty
from braunschweig.synthesis.commute_day import state
from synthesis.population.spatial.primary import locations as base

_HELPER_MODULES = (base, constants, reference, escort_duty, state, external_day, work_od, zones)
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.gravity.taz_margins",
                                 "braunschweig.data.bbsr.regiostar",
                                 "synthesis.population.spatial.primary.candidates")
EXTERNAL = "braunschweig.verbindungen.external_workplaces_by_home"
JOINT = "day_absence_joint_far_enabled"
VB_PATH = "braunschweig.verbindungen_path"


def configure(context):
    base.configure(context)
    context.stage("synthesis.population.enriched")
    context.config("random_seed")
    context.config("data_path")
    context.config("cds_detour_factor", constants.ROUTED_DETOUR_FACTOR)
    if context.config(EXTERNAL, False):
        if context.config("taz_work_location_choice"):
            raise ValueError("The external workplace experiment needs municipality destinations")
        context.config(VB_PATH, "verbindungen")
        context.stage("braunschweig.data.verbindungen.zones")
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
    if context.config(EXTERNAL):
        for name in (work_od.QZM_NAME, zones.SHAPE_ZIP):
            token[name] = synpp_tokens.file_sha256(os.path.join(context.config("data_path"),
                                                               context.config(VB_PATH), name))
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
    if context.config(EXTERNAL):
        cells, cell_commune = context.stage("braunschweig.data.verbindungen.zones")
        places = context.stage("synthesis.locations.work")
        folder = os.path.join(context.config("data_path"), context.config(VB_PATH))
        probabilities = external_day.read_weights(folder, cells, places)
        work, info = external_day.assign(
            work, context.stage("synthesis.population.enriched"),
            context.stage("synthesis.population.spatial.home.locations"), cells, cell_commune, places, probabilities,
            int(context.config("random_seed")), float(context.config("cds_detour_factor")))
        context.set_info("external_workplaces_by_home", info)
    result = {"locations": (work, education)}
    if context.config(JOINT):
        result["far_ids"] = far_commuters(context, work)
    return result
