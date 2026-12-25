"""Base primary assignment with the far-commuter set of the #419 joint day absence.

The education replacement needs attendance. Base assignment does not, so share
it before education gravity. With ``day_absence_joint_far_enabled`` the far
commuters are drawn here, before the general day absence reserves their slots.
The shift exchange preserves each worker's distance class and far side. The
final state stage verifies the exact far set again. Both read the far
no-travel rule (``commute_day_far_no_travel_enabled``) through ``state``.

With ``braunschweig.verbindungen.external_workplaces_by_home`` (default off) the
external workers' destination Gemeinde is redrawn here from the VerBindungen
home-cell flows inside their BA Kreis (``external_destinations``), before the far
set is drawn, so the far set sees the final workplaces. The counts go to
``initial_primary_report.json`` in the stage folder.
"""

import json
import os

import numpy as np

from braunschweig import constants, synpp_tokens
from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.data.verbindungen import work_od, zones
from braunschweig.locations.synthesis import external_destinations
from braunschweig.synthesis import escort_duty
from braunschweig.synthesis.commute_day import state
from synthesis.population.spatial.primary import locations as base

_HELPER_MODULES = (base, constants, reference, escort_duty, state, external_destinations, work_od, zones)
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.gravity.taz_margins",
                                 "braunschweig.data.bbsr.regiostar",
                                 "synthesis.population.spatial.primary.candidates")
JOINT = "day_absence_joint_far_enabled"
#: Experimental switch (#419): external Gemeinde from the VerBindungen home-cell flows. Default off.
EXTERNAL = "braunschweig.verbindungen.external_workplaces_by_home"
VB_PATH = "braunschweig.verbindungen_path"
REPORT_NAME = "initial_primary_report.json"


def configure(context):
    base.configure(context)
    context.stage("synthesis.population.enriched")
    context.config("random_seed")
    context.config("data_path")
    context.config("cds_detour_factor", constants.ROUTED_DETOUR_FACTOR)
    external, joint = context.config(EXTERNAL, False), context.config(JOINT, False)
    if external or joint:
        # The far set (joint) and the far-crossing counts (external) use the state stage's threshold.
        context.config("commute_day_far_threshold_km", 200.0)
    if external:
        if context.config("taz_work_location_choice"):
            raise ValueError(f"{EXTERNAL} needs Gemeinde destinations: set taz_work_location_choice false")
        context.config(VB_PATH, "verbindungen")
        context.config(external_destinations.WARN_FALLBACK_SHARE_KEY, external_destinations.WARN_FALLBACK_SHARE)
        context.stage("braunschweig.data.verbindungen.zones")
        context.stage("synthesis.locations.work")
    state.configure_far_no_travel(context)
    if not joint:
        return
    context.stage("synthesis.population.trips")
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
            token[name] = synpp_tokens.input_file_sha256(
                os.path.join(context.config("data_path"), context.config(VB_PATH), name), f"VerBindungen file {name}")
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
        escort_persons=escort_duty.escort_person_ids(trips),
        far_no_travel_absent_share=state.far_no_travel_absent_share(context))
    return initial.loc[initial.commute_day_state.eq("absent"), "person_id"].tolist()


def external_workplaces(context, work):
    """Redraw the external workers' Gemeinde (see ``external_destinations``); return (work, counts)."""
    cells, cell_commune = context.stage("braunschweig.data.verbindungen.zones")
    places = context.stage("synthesis.locations.work")
    folder = os.path.join(context.config("data_path"), context.config(VB_PATH))
    probabilities, mass = external_destinations.read_weights(folder, cells, places)
    donor = context.stage("synthesis.population.spatial.commute_distance")["work"]
    donor = donor.drop_duplicates("person_id").set_index("person_id").commute_distance
    work, counts = external_destinations.assign(
        work, context.stage("synthesis.population.enriched"),
        context.stage("synthesis.population.spatial.home.locations"), cells, cell_commune, places, probabilities,
        donor, int(context.config("random_seed")), float(context.config("cds_detour_factor")),
        float(context.config("commute_day_far_threshold_km")),
        float(context.config(external_destinations.WARN_FALLBACK_SHARE_KEY)))
    return work, {**mass, **counts}


def execute(context):
    work, education = base.execute(context)
    report = {"external_workplaces_by_home": None}
    if context.config(EXTERNAL):
        work, report["external_workplaces_by_home"] = external_workplaces(context, work)
        context.set_info("external_workplaces_by_home", report["external_workplaces_by_home"])
    with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    result = {"locations": (work, education)}
    if context.config(JOINT):
        result["far_ids"] = far_commuters(context, work)
    return result
