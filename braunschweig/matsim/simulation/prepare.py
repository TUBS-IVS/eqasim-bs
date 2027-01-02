"""MATSim simulation preparation stage.

Origin: eqasim-bavaria @ b20fbe6, file ``bavaria/matsim/simulation/prepare.py``.
Moved to ``braunschweig.matsim.simulation.prepare`` in Phase 2.12 of the
eqasim-bs refactor.

The transit-zone source has been switched from MVG (Munich) to VRB
(Verkehrsverbund Region Braunschweig). ``braunschweig.data.vrb.zones``
mirrors the MVG stage's output schema (``GeoDataFrame[zone, geometry]``
in EPSG:25832, 400 m buffered MultiPoint per zone) so the downstream
Java consumer sees an identical input.

The Java tools called from this module are
``org.eqasim.braunschweig.scenario.AddTransitZoneInformation`` (region-neutral
point-in-polygon zone attribution against the supplied shapefile),
``org.eqasim.braunschweig.scenario.AddVrbTariffZoneInformation``,
``org.eqasim.braunschweig.scenario.RunInjectFreight`` and the eqasim core cutter
``org.eqasim.core.scenario.cutter.RunScenarioCutter`` (see ``eqasim.run`` calls below).
"""

import datetime
import decimal
import gzip
import json
import logging
import math
import shutil
import os.path
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import matsim.runtime.eqasim as eqasim
import matsim.simulation.prepare as delegate
from braunschweig import synpp_tokens
from braunschweig.costs import switch as cost_switch
from braunschweig.data.transit import cut_schedule, schedule as transit_schedule
from braunschweig.data.vrb import fare_config_xml, fare_model_export, line_scopes
from braunschweig.matsim import config_modules, initial_mode_choice
from braunschweig.matsim.scenario import (osm_lane_movements, osm_road_attributes, osm_road_conditions,
                                         osm_road_runtime, osm_road_source, sumo_config)
from braunschweig.matsim.simulation import (cordon_subpopulation, driving_costs, frozen_pt_walk_lift,
                                           household_vehicles, loop_mode_rule, mode_choice_reach, model_parameters,
                                           plan_check, road_dynamics)
from braunschweig.parking import tariff_export

log = logging.getLogger(__name__)

#: Upstream name of the gtfs supply stage; its result carries the ``next_day`` summary (eqasim-bs#465).
GTFS_STAGE = "matsim.scenario.supply.gtfs"

#: ``delegate`` performs the preparation itself; ``eqasim`` owns ``run()``, i.e. HOW the Java
#: classes below (AddTransitZoneInformation, RunScenarioCutter) are invoked and with which
#: arguments, so a change there changes the prepared scenario without touching this file
#: (#327 gate). The three ``braunschweig.data.vrb`` helpers write the VRB zone fare inputs
#: (ADR-0133), ``tariff_export`` and ``config_modules`` the parking inputs (issue #249); all are
#: hashed unconditionally, like the deferred cordon helpers below. ``plan_check`` runs the plan
#: feasibility check as the last step of ``execute`` (#443). ``initial_mode_choice`` runs eqasim's standalone
#: mode choice on the final population before iteration 0 (#542). ``cordon_subpopulation`` writes the in-commuters'
#: fixed-mode strategy blocks into the final config (eqasim-bs#566). ``cut_schedule`` owns the cut mode and hub keys
#: and the hub-name file that prepare passes to the cutter (#574). ``transit_schedule`` parses both cut timetables in
#: ``_verify_cut_timetable_matches_stage``, so its reader decides whether the two cuts count as equal.
#: ``loop_mode_rule`` selects the same-facility leisure trip constraint in the final config before the mode choice
#: (#679). ``driving_costs`` writes the module of the costs per car before that mode choice, and ``cost_switch`` holds
#: its switch (#930). ``model_parameters`` hands the central values of the mode choice and the simulation to Java (#23).
#: ``road_dynamics`` writes overtaking, queue growth and the travel times per mode (#829).
_HELPER_MODULES = (delegate, eqasim, fare_config_xml, fare_model_export, line_scopes, tariff_export,
                   config_modules, plan_check, frozen_pt_walk_lift, initial_mode_choice, cordon_subpopulation,
                   cut_schedule, transit_schedule, loop_mode_rule, household_vehicles, osm_lane_movements,
                   osm_road_attributes, osm_road_conditions, osm_road_runtime, osm_road_source, driving_costs, cost_switch,
                   model_parameters, road_dynamics, sumo_config)

#: A collapsed pt trip (its pt leg shortened by the cut) is walked when the kept stop sequence cannot serve it (eqasim
#: cutter, #574, ADR-0186). ASSUMPTION: a walked share above 5 % of one collapsed case is worth a warning; it is a
#: diagnostic threshold for the owner's review, not an accuracy target and not calibrated.
COLLAPSED_WALK_WARN_SHARE = 0.05
#: Metrics of ``<prefix>transit_cut_summary.csv`` the Java cutter writes in ``kept-stops`` mode, in file order.
TRANSIT_CUT_SUMMARY_METRICS = (
    "stops_kept_inside", "stops_kept_hub", "stops_kept_other_outside", "routes_kept", "routes_dropped",
    "pt_trips_with_crossings", "collapsed_inside_inside", "collapsed_inside_inside_walked", "collapsed_outside_origin",
    "collapsed_outside_origin_walked", "collapsed_outside_destination", "collapsed_outside_destination_walked",
    "collapsed_through", "collapsed_through_walked")
TRANSIT_CUT_COLLAPSED_CASES = ("inside_inside", "outside_origin", "outside_destination", "through")

#: ADR-0149: MATSim logs carry timestamps and the summary the Java wall time; a re-run must not change the digest.
_OUTPUT_HASH_EXCLUDE = ("mode_choice/*.log", "initial_mode_choice.json")

#: VRB zone fare model (ADR-0133). Flag-gated; absent/false keeps the legacy ring cost model.
VRB_FARES_KEY = "vrb_zone_fares_enabled"
#: Assumption parameters of the fare model, declared only when the flag is on (ADR-0133 D7/D8).
VRB_FARE_DEFAULTS = {
    "vrb_fare_snapshot_date": "2026-06-20",
    "vrb_fare_day_ticket_cap_enabled": True,
    "vrb_fare_unsupported_fallback_cents": 370,        # ASSUMPTION: price of a counted fallback outcome
    "vrb_fare_maximum_unsupported_share": 0.05,        # ASSUMPTION: diagnostic threshold, not an accuracy target
    "vrb_fare_external_local_single_cents": 370,       # ASSUMPTION: GVH one-zone single 2026 for every external operator
    "vrb_fare_rail_distance_factor": 1.0,              # ASSUMPTION: ridden stop distance -> tariff distance
    "vrb_fare_long_distance_single_cents": 2190,       # ASSUMPTION: DB Sparpreis entry price 2026, every ticket
    # The router adds that price to long-distance rides, converted with the mode choice's value of time (D6).
    "vrb_fare_long_distance_routing_surcharge_enabled": True,
    # ASSUMPTION: GTFS route ids become the schedule line ids (pt2matsim), so nearly every line must have a
    # scope row; a lower share means the ids diverged, not that a few lines are legitimately unknown.
    "vrb_fare_minimum_line_scope_coverage": 0.99,
    # ASSUMPTION: floor on the share of final-schedule stop facilities carrying a VRB zone. A broken attribution
    # (CRS mismatch, misread zone field) gives almost 0; the timetable legitimately reaches far beyond the VRB,
    # so this is a failure detector, not a coverage target. Revisit against the smoke's reported share.
    "vrb_fare_minimum_facility_zone_coverage": 0.10,
}
VRB_ZONE_TOOL = "org.eqasim.braunschweig.scenario.AddVrbTariffZoneInformation"

#: Zone-based parking costs (issue #249, design spec 3.6). Flag-gated; absent/false writes no parking input and
#: leaves the prepared config as it is.
PARKING_KEY = "parking_zones_enabled"
#: Parameters of the parking inputs (tariff model and braunschweigParking module), declared only when the flag is on
#: (spec 5.5).
PARKING_DEFAULTS = {
    # Tariff state the committed tariff table records; it names the tariff model file.
    "parking_tariff_snapshot_date": "2026-10-14",
    # ASSUMPTION T1: a terminal stay pays until the fee window of the arrival day ends (the only implemented rule).
    "parking_terminal_stay_rule": "until_fee_end",
    # ASSUMPTION L1 (ADR-0139): every priced car stay lasts at least this many minutes (the module parameter
    # minimumStayMinutes); 0 prices the stays as before L1.
    "parking_minimum_stay_min": 15,
    # ASSUMPTION G1 (spec Amendment E3, E5, E6): the decay length lambda in metres of the garage weights exp(-d / lambda),
    # calibrated by scripts/parking/calibrate_garage_decay.py; 0 switches the garage options off. The default is 0: a
    # value is set only together with its calibration table (configs/base_bs.yml, parking_garage_decay_m).
    "parking_garage_decay_m": 0.0,
    # ASSUMPTION G1-c (spec Amendment H1): the decay length lambda_c in metres of the garage weights of work and education
    # stays, calibrated by the same script on the SrV commuter share of the class bs_zentrum (configs/base_bs.yml,
    # parking_garage_decay_commute_m). None = not given: allowed only while parking_garage_decay_m is 0 (the garage options
    # are off altogether, the model then carries 0); it is never defaulted to lambda or to 0 while the garage options are on,
    # so the preparation fails when a run sets parking_garage_decay_m and forgets this key. 0 switches the garage options off
    # for work and education only.
    "parking_garage_decay_commute_m": None,
    # ASSUMPTION G2 (spec Amendment E2): the maximum straight-line distance in metres from a destination to a garage
    # option.
    "parking_garage_max_distance_m": 1000.0,
    # ASSUMPTION P13 (spec Amendment F3): a garage without a published monthly product uses the imputed product of its
    # municipality (median of the published products, computed by the curation) as the monthly product of work and education
    # stays; false is the sensitivity arm 'published only' (the zones_v2_published_monthly_only arm of the 25 % A/B).
    "parking_garage_monthly_imputation": True,
    # ASSUMPTION CF (spec v3 A3): the parking cost of a car trip is multiplied by this factor before it enters the car
    # utility (the module parameter costFactor). A sensitivity, never calibrated: no local price-response evidence
    # exists. 1.0 is the model and reproduces v2 bit for bit; the Java ParkingConfigGroup accepts [0, 10].
    "parking_cost_utility_factor": 1.0,
    # ASSUMPTION G1-d (spec v3 A2): the money coefficient of the parking option weights exp(-d / lambda - beta * c / 100) in
    # utility per EUR, written into the tariff model as option_price_beta_u_per_eur. The default is the MAGNITUDE of the car
    # cost coefficient of the mode choice, BraunschweigModeParameters.betaCost_u_MU = -0.310998 (eqasim-java-bs): one money
    # coefficient for the choice between parking options, without the income or distance elasticity of the person's whole
    # utility (no local evidence identifies a separate parking price coefficient). The Java startup check
    # ParkingOptionPriceBetaCheck refuses a tariff model whose value differs from the mode choice by more than 1e-9, 0
    # included (ADR-0142 decision 2): 0 gives the price-independent weights of v2 in the Python reference and its calibration
    # sensitivity, not in a MATSim run.
    "parking_option_price_beta_u_per_eur": 0.310998,
}
#: The option price coefficient (utility per EUR) the committed garage decay lengths ``parking_garage_decay_m`` and
#: ``parking_garage_decay_commute_m`` were CALIBRATED with (spec v3 B5, ASSUMPTION G1-d): the committed calibration table states it
#: (row ``option_price_beta_u_per_eur``) and tests/test_parking_garage_decay_config.py pins this constant to the table, to
#: ``PARKING_DEFAULTS`` and to every config. A run that uses another coefficient with garage options on reproduces other garage
#: shares than the calibrated ones; ``_warn_if_decay_lengths_were_calibrated_at_another_beta`` says so. Move it only together
#: with a new calibration table.
PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR = 0.310998
#: Range of parking_cost_utility_factor the Java ParkingConfigGroup accepts for the module parameter costFactor.
PARKING_COST_FACTOR_MINIMUM = 0.0
PARKING_COST_FACTOR_MAXIMUM = 10.0
#: The factor of the model: no module parameter is written for it (the Java default is the same value).
PARKING_COST_FACTOR_DEFAULT = 1.0
#: Largest parking_minimum_stay_min the Java ParkingConfigGroup accepts: the minimum in seconds must fit a Java int.
PARKING_MINIMUM_STAY_MAXIMUM_MIN = (2 ** 31 - 1) // 60
#: MATSim config module read by the Java ParkingConfigGroup (eqasim-java-bs, org.eqasim.braunschweig.parking).
PARKING_MODULE = "braunschweigParking"

#: Modules this stage runs without importing them itself, hashed by dotted NAME because they are
#: not module objects here. The two cordon helpers are FUNCTION-LEVEL imports inside
#: :func:`_cut_to_cordon`: ``spatial.cordon`` decides the cordon POLYGON and the buffer width and
#: ``cordon.extent`` writes the extent file the cutter is driven by, so both shape the cut
#: scenario. Under the default (cross-cordon off) they are never imported at run time, but a
#: token must not depend on a flag: hashing them unconditionally is what makes the cached
#: scenario of a cordon RUN trustworthy, and it costs nothing when the flag is off.
_DEFERRED_HELPER_MODULE_NAMES = (
    # Cap rules and road mode names also shape the conditional speeds.
    "braunschweig.matsim.scenario.network_speed_cap",
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    # ``tariff_export`` turns every tariff row into a ``cost.ZoneTariff`` and writes its fields as the zone
    # entry of the parking tariff model, so the dataclass decides the model's content and its validation; it
    # converts every priced garage into a ``cost.GarageTariff`` through ``parking.garages`` (the tier and band
    # parsers), which load ``parking.zones``.
    "braunschweig.parking.cost",
    "braunschweig.parking.garages",
    "braunschweig.parking.zones",
    "braunschweig.data.cordon.extent",
    "braunschweig.data.spatial.cordon",
    # _verify_gate_facility_links: decides whether the prepared gate facility links are accepted (ADR-0167).
    "braunschweig.data.cordon.gate_facility_links",
    "braunschweig.synthesis.portal_trips.config_keys",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.population.methods",
    "braunschweig.resources",
    "matsim.runtime.git",
    "matsim.runtime.java",
    "matsim.runtime.maven",
    "matsim.runtime.process_watchdog",
    # plan_check reads MAX_PLAN_TIME_SECONDS from braunschweig.popsim.plan_validation, whose own
    # imports (closure_dwell, data.hts.hts) are part of the check's import closure (#443).
    # plan_check and frozen_pt_walk_lift read the reach settings of the mode choice (#678).
    "braunschweig.matsim.simulation.mode_choice_reach",
    "braunschweig.matsim.simulation.plan_check_limits",  # the walk and bicycle limits plan_check re-exports
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.plan_validation",
    "data.hts.hts",
    # The routed day-end check (ADR-0160) of the delegate reads its keys, margin rule and router option from here.
    "braunschweig.matsim.scenario.day_end_margin",
    # Declared stages this stage runs as libraries, and their imports (ADR-0194): the DAG edge covers their
    # output, not this code. ``_inject_freight`` imports ``TRIP_COLUMNS`` from ``freight.trips``, which reads
    # the trips of ``freight.extraction``, which runs the jar of ``freight.extraction_tool``.
    "braunschweig.freight.trips",
    # Imported by freight.trips (the boundary links of the freight network, ADR-0281).
    "braunschweig.data.cordon.network",
    "braunschweig.freight.extraction",
    "braunschweig.freight.extraction_tool",
)


def validate(context):
    """Invalidate this wrapper when its delegated preparation helper changes.

    The structured source token of the helper modules (one semantic digest per module) plus ``files``, the
    LF-normalised sha256 of each committed fare-model table keyed by its file name. A deferred module that
    fails to import raises rather than being skipped: skipping it would keep a stale prepared scenario alive
    exactly when the helper is broken.
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    # The committed tariff tables are read at execute time by fare_model_export: a corrected price, matrix or
    # rail table must invalidate the prepared scenario. Hashed unconditionally (a token must not depend on a flag).
    # The parking inputs are not read here: they arrive through the declared braunschweig.parking.zones_stage,
    # whose own token hashes them and whose change synpp propagates to this stage.
    token["files"] = {Path(path).name: fare_model_export.content_sha256(path)
                      for path in fare_model_export.committed_input_paths()}
    # The parking-lot release of the large-site access (ADR-0169) is read by the delegate's execute(): a rebuilt
    # or corrected release must recompute the prepared scenario. The key and its data_path are declared by
    # delegate.configure in this stage's context; "absent" when the file is missing (execute() then names the key).
    lots_path = Path(context.config("data_path")) / context.config(delegate.LARGE_FACILITY_ACCESS_LOTS_KEY)
    token["files"][delegate.LARGE_FACILITY_ACCESS_LOTS_DATASET] = (
        tariff_export.content_sha256(lots_path) if lots_path.is_file() else "absent")
    # A changed value of the mode choice or the simulation must write the scenario again (ADR-0318).
    parameters_path = context.config(model_parameters.KEY_PATH)
    if parameters_path is not None:
        token["files"][model_parameters.KEY_PATH] = tariff_export.content_sha256(
            model_parameters.resolve(parameters_path))
    return token


#: The subpopulation of the injected freight agents; the value RunInjectFreight (eqasim-java-bs) writes.
FREIGHT_SUBPOPULATION = "freight"


def configure(context):
    delegate.configure(context)
    context.config("osm_road_enrichment", True)
    if context.config("osm_road_enrichment"):
        context.stage("matsim.scenario.supply.osm")
        context.stage("data.osm.cleaned")
        context.config("gtfs_date", "dayWithMostServices")
    # Read by _summarise_final_schedule for the next-day extension check (result only, no config key).
    context.stage(GTFS_STAGE)
    # VRB zone fare model (ADR-0133): official zone polygons instead of the legacy concentric rings.
    context.config(VRB_FARES_KEY, False)
    if context.config(VRB_FARES_KEY):
        context.stage("braunschweig.data.vrb.zone_polygons")
        context.stage("data.gtfs.cleaned")
        for key, default in VRB_FARE_DEFAULTS.items():
            context.config(key, default)
    else:
        context.stage("braunschweig.data.vrb.zones")

    # Cross-cordon feature (flag-gated, default off). When enabled, the prepared
    # full scenario is cut to the cordon (dissolved municipalities + a fractional
    # buffer) with eqasim's native RunScenarioCutter, turning every boundary-
    # crossing trip into an "outside" activity (DMC then keeps it fixed) and
    # cutting the (enlarged) network at the cordon so motorways become real
    # boundary links/gates. Because both matsim.simulation.run and matsim.output
    # consume this stage, the cut output flows downstream transparently -- no
    # changes to run.py / output.py are needed.
    context.config("cordon_enabled", False)
    if context.config("cordon_enabled"):
        context.config("cordon_network_buffer_fraction", 0.10)
        context.stage("data.spatial.municipalities")
        # The scenario cut and the portal check's cut timetable use ONE mode, hub list and extent (#574, ADR-0186);
        # the stage is declared here for the guard that compares the two cuts after the cutter.
        context.stage("braunschweig.data.transit.cut_schedule")
        context.config(cut_schedule.KEY_HUB_STOP_NAMES, cut_schedule.DEFAULT_HUB_STOP_NAMES)
        cut_schedule.validate_mode_and_hubs(
            context.config(cut_schedule.KEY_TRANSIT_CUT_MODE, cut_schedule.DEFAULT_TRANSIT_CUT_MODE),
            cut_schedule.hub_stop_names(context))
        # The in-commuters keep their synthesised mode: KeepLastSelected + ReRoute per in-commuter subpopulation
        # (eqasim-bs#566, ADR-0182); checked here so a bad weight fails before the synthesis runs.
        cordon_subpopulation.require_reroute_weight(context.config(
            cordon_subpopulation.KEY_REROUTE_WEIGHT, cordon_subpopulation.DEFAULT_REROUTE_WEIGHT))

    # Long-haul freight injection (german-wide-freight v3, Lu et al. 2022).
    # Default ON; requires the local-only v3 inputs (the data stage fails early
    # with the download command when they are missing). The trips stage (and the
    # extraction it depends on) is sampling-rate independent (cached); sampling
    # happens here in the hook and the Java injector just writes the CSV.
    context.config("freight_enabled", True)
    if context.config("freight_enabled"):
        context.stage("braunschweig.freight.trips")
        context.config("freight_sampling_rate", None)
        # ASSUMPTION: PCE 3.5 (common MATSim freight practice, e.g. the
        # matsim-duesseldorf freight vehicle type); max speed 80 km/h is the
        # statutory German HGV limit (StVO 3). Both configurable, not calibrated.
        context.config("freight_truck_pce", 3.5)
        context.config("freight_truck_max_velocity_kmh", 80.0)
        # Boundary endpoints (start of incoming/transit, end of outgoing/transit trips) are linked
        # explicitly instead of by MATSim's nearest-node snapping (issue #444, ADR-0144): the
        # closest car link of at least this capacity (veh/h, per hour of the network capacity
        # period) whose heading agrees with the trip direction, within this distance (m). The
        # injection fails when more than the fallback share of boundary endpoints finds no such
        # link. Defaults measured on the 100 % network (0.05 % fallback at 300 m), see the ADR.
        context.config("freight_boundary_link_minimum_capacity_veh_per_h", 1000.0)
        context.config("freight_boundary_link_maximum_distance_m", 300.0)
        context.config("freight_boundary_link_maximum_fallback_share", 0.05)
        context.config("random_seed")

    # Plan feasibility check on the written population (ADR-0146, #443): runs after the cut and the
    # freight injection and reports per subpopulation and frozen/in-region class; above the frozen-resident
    # defect share it logs at ERROR, or raises when fail_on_threshold is true (default false: the thresholds
    # are ASSUMPTIONS until the A/B of #443 calibrates them).
    context.config(plan_check.KEY_ENABLED, plan_check.DEFAULT_ENABLED)
    context.config(plan_check.KEY_WALK_MAX_DISTANCE_M, plan_check.DEFAULT_WALK_MAX_DISTANCE_M)
    context.config(plan_check.KEY_BICYCLE_MAX_DISTANCE_M, plan_check.DEFAULT_BICYCLE_MAX_DISTANCE_M)
    context.config(plan_check.KEY_LEG_MAX_DURATION_S, plan_check.DEFAULT_LEG_MAX_DURATION_S)
    context.config(plan_check.KEY_MAX_FROZEN_DEFECT_SHARE, plan_check.DEFAULT_MAX_FROZEN_DEFECT_SHARE)
    context.config(plan_check.KEY_MAX_FROZEN_PT_AS_WALK_SHARE, plan_check.DEFAULT_MAX_FROZEN_PT_AS_WALK_SHARE)
    context.config(plan_check.KEY_PT_AS_WALK_BOUND_MIN_DISTANCE_M, plan_check.DEFAULT_PT_AS_WALK_BOUND_MIN_DISTANCE_M)
    context.config(plan_check.KEY_NON_MONOTONIC_BOUND_MIN_LATENESS_S,
                   plan_check.DEFAULT_NON_MONOTONIC_BOUND_MIN_LATENESS_S)
    context.config(plan_check.KEY_FAIL_ON_THRESHOLD, plan_check.DEFAULT_FAIL_ON_THRESHOLD)
    context.config(frozen_pt_walk_lift.KEY_ENABLED, frozen_pt_walk_lift.DEFAULT_ENABLED)
    # Which trips the mode choice can change, and how the lift repairs the rest (#678): declared unconditionally,
    # because execute reads them whichever step is on.
    mode_choice_reach.configure(context)
    context.config(frozen_pt_walk_lift.KEY_ALL_MODES, frozen_pt_walk_lift.DEFAULT_ALL_MODES)
    context.config(frozen_pt_walk_lift.KEY_MAX_SHARE_OTHER_MODES, frozen_pt_walk_lift.DEFAULT_MAX_SHARE_OTHER_MODES)

    # Every agent chooses its modes once before iteration 0 (#542, ADR-0178): the helper declares its switch and
    # the Java options, and refuses the retired ADR-0155 weight key unconditionally, so a stale overlay fails even
    # with the feature off.
    initial_mode_choice.configure(context)
    # The values of the mode choice and the simulation from one file (ADR-0318), checked here.
    parameters = model_parameters.configure(context)
    _configure_one_crossing_delay(context)
    # Same-facility leisure trips only walk or bicycle in the mode choice (#679, ADR-0207); off declares only the key.
    loop_mode_rule.configure(context)
    # Overtaking of trucks, queue growth and travel times per mode in the MATSim run (#829, ADR-0319).
    road_dynamics.configure(context)
    if context.config("household_vehicle_sharing_enabled", False):
        context.config("parking_ev_exemption_enabled", True)
        # Only with sharing on: the off path requests nothing new and keeps its cache identity. Checked here so
        # that a value outside 0 to 1 fails before the pipeline runs.
        household_vehicles.max_unresolved_share_text(context.config(
            household_vehicles.KEY_MAX_UNRESOLVED_SHARE, household_vehicles.DEFAULT_MAX_UNRESOLVED_SHARE))

    # Cost of a car kilometre per car (#930), the switch of the writer stages: the shift of the car constant is declared
    # only when it is on and checked here so that a bad value fails before the pipeline runs.
    if cost_switch.configure_switch(context):
        driving_costs.car_constant_shift_text(context.config(
            driving_costs.KEY_CAR_CONSTANT_SHIFT, driving_costs.DEFAULT_CAR_CONSTANT_SHIFT))

    # Zone-based parking costs (issue #249): the tariff model JSON and the braunschweigParking module the Java
    # car cost model reads. OFF declares nothing else and writes nothing.
    context.config(PARKING_KEY, False)
    if context.config(PARKING_KEY):
        context.stage("braunschweig.parking.zones_stage")
        for key, default in PARKING_DEFAULTS.items():
            context.config(key, default)
        _check_parking_parameters(context.config("parking_tariff_snapshot_date"),
                                  context.config("parking_terminal_stay_rule"),
                                  context.config("parking_minimum_stay_min"),
                                  context.config("parking_garage_decay_m"),
                                  context.config("parking_garage_max_distance_m"),
                                  context.config("parking_garage_monthly_imputation"),
                                  context.config("parking_garage_decay_commute_m"),
                                  context.config("parking_cost_utility_factor"),
                                  context.config("parking_option_price_beta_u_per_eur"))
        if parameters is not None:
            model_parameters.require_parking_coefficient(
                parameters, context.config("parking_option_price_beta_u_per_eur"))


def _check_parking_parameters(snapshot_date, terminal_stay_rule, minimum_stay_min, garage_decay_m=0.0,
                              garage_max_distance_m=1000.0, garage_monthly_imputation=True, garage_decay_commute_m=None,
                              cost_factor=1.0, option_price_beta_u_per_eur=PARKING_DEFAULTS[
                                  "parking_option_price_beta_u_per_eur"]):
    """Reject a parking parameter the tariff export or the Java ParkingConfigGroup cannot use, at configure time.

    The export itself runs at the very end of the preparation, i.e. after the whole synthesis, and the Java side
    reads the module only when the run starts; a typo or an unquoted YAML date (which arrives as ``datetime.date``,
    not as text) must not surface only then. The date is checked by the validator the export uses,
    ``tariff_export.check_snapshot_date``, and the message names the fix that matches the mistake: quotes for a YAML
    date, the ISO format for text in another format. The minimum stay (L1) must be a whole number of minutes in
    ``[0, PARKING_MINIMUM_STAY_MAXIMUM_MIN]``, the range the Java side reads from plain digits; a bool is rejected
    although Python counts it as an int, so a YAML ``true`` never becomes a minimum of one minute. The garage decay
    length (G1; 0 = garage options off) and the commuter decay length (G1-c; 0 = their garage options off) must be finite
    numbers of metres >= 0 and the maximum garage distance (G2) a finite number of metres > 0, all numbers and no bool
    (``tariff_export.check_garage_parameters``); the commuter decay is required as soon as the decay length is above 0. The
    monthly imputation switch (ASSUMPTION P13) must be a YAML boolean: a text such as "false" would be truthy and silently keep
    the imputation on. The cost factor (ASSUMPTION CF) must be a finite number, no bool, in the Java range
    ``[PARKING_COST_FACTOR_MINIMUM, PARKING_COST_FACTOR_MAXIMUM]``. The money coefficient of the option weights (ASSUMPTION
    G1-d, spec v3 A2) must be a finite number >= 0, no bool (``tariff_export.check_option_price_beta``, the validator of ``cost``).
    """
    if terminal_stay_rule not in tariff_export.SUPPORTED_TERMINAL_STAY_RULES:
        raise ValueError(f"parking_terminal_stay_rule {terminal_stay_rule!r} is not implemented; supported: "
                         f"{list(tariff_export.SUPPORTED_TERMINAL_STAY_RULES)}")
    if (not isinstance(minimum_stay_min, int) or isinstance(minimum_stay_min, bool)
            or not 0 <= minimum_stay_min <= PARKING_MINIMUM_STAY_MAXIMUM_MIN):
        raise ValueError(f"parking_minimum_stay_min must be a whole number of minutes in "
                         f"[0, {PARKING_MINIMUM_STAY_MAXIMUM_MIN}] (rule L1, ADR-0139; 0 prices the stays as before "
                         f"L1), got {minimum_stay_min!r}")
    try:
        tariff_export.check_garage_parameters(garage_decay_m, garage_max_distance_m, garage_decay_commute_m)
    except ValueError as error:
        raise ValueError(f"{error} (config keys parking_garage_decay_m, parking_garage_decay_commute_m and "
                         "parking_garage_max_distance_m)") from error
    if not isinstance(garage_monthly_imputation, bool):
        raise ValueError(f"parking_garage_monthly_imputation must be true or false (a YAML boolean), got "
                         f"{garage_monthly_imputation!r}")
    if (isinstance(cost_factor, bool) or not isinstance(cost_factor, (int, float)) or not math.isfinite(cost_factor)
            or not PARKING_COST_FACTOR_MINIMUM <= cost_factor <= PARKING_COST_FACTOR_MAXIMUM):
        raise ValueError(f"parking_cost_utility_factor must be a finite number in [{PARKING_COST_FACTOR_MINIMUM:g}, "
                         f"{PARKING_COST_FACTOR_MAXIMUM:g}] (spec v3 A3, ASSUMPTION CF; 1.0 is the model), got "
                         f"{cost_factor!r}")
    try:
        tariff_export.check_option_price_beta(option_price_beta_u_per_eur)
    except ValueError as error:
        raise ValueError(f"{error} (config key parking_option_price_beta_u_per_eur, spec v3 A2, ASSUMPTION G1-d)") from error
    example = PARKING_DEFAULTS["parking_tariff_snapshot_date"]
    try:
        tariff_export.check_snapshot_date(snapshot_date)
    except ValueError as error:
        if isinstance(snapshot_date, datetime.date):  # datetime.datetime included
            fix = f"YAML read the unquoted value as a date; quote it, e.g. {example!r}"
        else:
            fix = f"use the ISO form, e.g. {example!r}"
        raise ValueError(f"parking_tariff_snapshot_date: {error}; {fix}") from error


def _configure_one_crossing_delay(context):
    """The delay at a junction has to be in the speeds of the network or in the crossing penalty, not in both and not in
    neither: the Berlin speed model of the SUMO roads lowers the speed of a link for it (ADR-0320, ADR-0321)."""
    penalty_s = model_parameters.crossing_penalty_s(context.config(model_parameters.KEY_PATH))
    in_speeds = (context.config(sumo_config.BUILDER_KEY, sumo_config.PT2MATSIM) == sumo_config.SUMO
                 and context.config(sumo_config.PARAMS_KEY, "berlin") == "berlin")
    if not in_speeds and penalty_s == 0.0:
        raise ValueError("the speeds of this road network do not contain the delay at junctions and crossing_penalty_s is 0: "
                         f"set crossing_penalty_s above 0 in a copy of the file that {model_parameters.KEY_PATH} names, or "
                         f"use {sumo_config.BUILDER_KEY}: sumo with {sumo_config.PARAMS_KEY}: berlin")
    if in_speeds and penalty_s > 0.0:
        raise ValueError(f"{sumo_config.PARAMS_KEY}: berlin already lowers the speeds for the delay at junctions, but every "
                         f"crossing also costs {penalty_s:g} s: set crossing_penalty_s to 0 in a copy of the file that "
                         f"{model_parameters.KEY_PATH} names, or use {sumo_config.PARAMS_KEY}: native")


def execute(context):
    parameters_path = context.config(model_parameters.KEY_PATH)
    parameters = None if parameters_path is None else model_parameters.load(parameters_path)
    options = {}
    if parameters is None:
        log.warning("[matsim.simulation.prepare] %s names no file, so the jar is not checked: one from before ADR-0320 plans "
                    "car trips without the crossing penalty, with which the commuters from outside depart",
                    model_parameters.KEY_PATH)
    else:
        model_parameters.require_support_in_jar(
            Path(context.path("matsim.runtime.eqasim")) / context.stage("matsim.runtime.eqasim"))
        # Before the plans are routed, because walking and cycling speeds are among the values.
        options["adapt_config_arguments"] = model_parameters.adapt_arguments(parameters)
    # Before the long preparation as well: an older jar would leave passengers and trucks at free-flow times (ADR-0319).
    if context.config(road_dynamics.KEY_SEPARATE_TRAVEL_TIMES):
        road_dynamics.require_support_in_jar(
            Path(context.path("matsim.runtime.eqasim")) / context.stage("matsim.runtime.eqasim"))
    roads = _OsmRoadPreparation(context) if context.config("osm_road_enrichment") else None
    if roads is not None:
        options.update(prepare_routing_config=roads.prepare_routing_config, clean_enriched_road_modes=True)
    result = delegate.execute(context, **options)

    # The facilities stage pins the cordon gate facilities to a link (#465, ADR-0167); fail when the eqasim jar's
    # FacilityPlacement replaced those links (an older jar does so silently). Before the cut: the cutter rewrites
    # the facilities file.
    if context.config("cordon_enabled"):
        _verify_gate_facility_links(context)

    if context.config(VRB_FARES_KEY):
        _attach_vrb_tariff_zones(context)
    else:
        df_zones = context.stage("braunschweig.data.vrb.zones")
        df_zones.to_file("{}/transit_zones.shp".format(context.path()))

        eqasim.run(context, "org.eqasim.braunschweig.scenario.AddTransitZoneInformation", [
            "--input-path", "{}transit_schedule.xml.gz".format(context.config("output_prefix")),
            "--output-path", "{}transit_schedule.xml.gz".format(context.config("output_prefix")),
            "--zones-path", "transit_zones.shp"
        ])

    # Cut the full scenario to the cordon (after the transit zones are attached, so
    # the cut transit schedule keeps them). Must be the last step: it rewrites the
    # prefixed scenario files in place with their cut versions.
    if context.config("cordon_enabled"):
        result = _cut_to_cordon(context, roads.routing_config) if roads else _cut_to_cordon(context)

    # Inject sampled freight agents LAST: after the cordon cut, so the eqasim
    # cutter never rewrites freight agents (they have no households/facilities and
    # their boundary trimming was already done by the extraction).
    injected_freight_trips = 0
    if context.config("freight_enabled"):
        injected_freight_trips = _inject_freight(context, result)

    if roads is not None:
        roads.write_final_inputs(result)

    # The in-commuters' fixed-mode strategy blocks (eqasim-bs#566) go into the FINAL config, after the cut and the
    # freight injection rewrote it and before the standalone mode choice and the plan check read it.
    if context.config("cordon_enabled"):
        _add_incommuter_strategies(context, result)

    # Summarise the FINAL schedule (after the cut and the freight injection) once, independent of the fare
    # model: the departures per hour document how far the schedule reaches into the next day.
    summary = _summarise_final_schedule(context)

    # The fare inputs refer to the FINAL schedule and config, so they are written after the cut
    # and the freight injection.
    if context.config(VRB_FARES_KEY):
        _write_vrb_fare_inputs(context, result, summary)

    # The parking module goes into the FINAL config too, and the tariff model next to it: written last.
    if context.config(PARKING_KEY):
        _write_parking_inputs(context, result)

    # The parameter file goes into the FINAL config, which the initial mode choice copies (ADR-0318).
    if parameters is not None:
        model_parameters.apply(Path(context.path()) / result, context.config("output_prefix"), parameters)

    # The reach settings of the mode choice loop go into the FINAL config (#678); the initial mode choice gets its
    # own copy of the config with its settings. A jar without the border tour vehicle constraint fails here, not
    # in the Java run: the initial setting counts only while the initial mode choice runs.
    loop_reach = mode_choice_reach.loop_settings(context)
    initial_reach = mode_choice_reach.initial_settings(context)
    initial_enabled = context.config(initial_mode_choice.KEY_ENABLED)
    if loop_reach.isolate_outside_trips or (initial_enabled and initial_reach.isolate_outside_trips):
        mode_choice_reach.require_border_vehicle_constraint(
            "%s/%s" % (context.path("matsim.runtime.eqasim"), context.stage("matsim.runtime.eqasim")))
    # The same-facility leisure trip constraint is selected in the FINAL config (#679, ADR-0207), so the standalone
    # mode choice below (its own config is a copy of the final one) and the MATSim loop both read it; off: the jar
    # is not opened and the config keeps its bytes. It edits tripConstraints, the reach settings edit the tour
    # settings, so the order between the two only keeps every jar check before every edit.
    # Overtaking, queue growth and travel times per mode go into the FINAL config (#829, ADR-0319): the initial mode
    # choice copies it and must see the same travel time bindings as the run.
    road_dynamics.apply(
        Path(context.path()) / result,
        context.config(road_dynamics.KEY_LINK_DYNAMICS),
        context.config(road_dynamics.KEY_TRAFFIC_DYNAMICS),
        context.config(road_dynamics.KEY_SEPARATE_TRAVEL_TIMES),
    )
    # The costs per car go into the FINAL config here (#930), so the initial mode choice, which copies it, uses them.
    if context.config(cost_switch.KEY_ENABLED):
        driving_costs.apply(
            Path(context.path()) / result,
            Path(context.path("matsim.runtime.eqasim")) / context.stage("matsim.runtime.eqasim"),
            context.config(driving_costs.KEY_CAR_CONSTANT_SHIFT),
        )
    if context.config("household_vehicle_sharing_enabled"):
        if not initial_enabled:
            raise ValueError("Household vehicle sharing requires initial mode choice")
        household_vehicles.apply(
            Path(context.path()) / result,
            Path(context.path("matsim.runtime.eqasim")) / context.stage("matsim.runtime.eqasim"),
            bool(context.config(PARKING_KEY) and context.config("parking_ev_exemption_enabled")),
            context.config(household_vehicles.KEY_MAX_UNRESOLVED_SHARE),
        )
    if loop_mode_rule.enabled(context):
        _select_loop_mode_rule(context, result)
    mode_choice_reach.apply(Path(context.path()) / result, loop_reach)  # after the jar check: a refusal edits nothing

    # The standalone mode choice runs on the FINAL population (after the cut, the freight injection and the
    # fare/parking inputs), free flow, before the plan check reads the result.
    if initial_enabled:
        initial_mode_choice.run(context, result,
                                _initial_mode_choice_excluded_subpopulations(context, injected_freight_trips),
                                reach=initial_reach)

    # Long pt-as-walk trips of frozen resident tours become car_passenger legs (eqasim-bs#575, ADR-0189): on the
    # FINAL population, before the check measures it.
    lift_report = None
    if context.config(frozen_pt_walk_lift.KEY_ENABLED):
        lift_report = frozen_pt_walk_lift.run(context, result)

    # The check reads the FINAL files (after the cut, the freight injection and the fare inputs).
    if context.config(plan_check.KEY_ENABLED):
        # The lift never raises on its bound; the check records its share and fails with every other exceeded share.
        if lift_report is None:
            plan_check.run(context, result)
        else:
            plan_check.run(context, result, lift_report=lift_report)

    return result


class _OsmRoadPreparation:
    """Use the same OSM proposals before routing and on the cut, freight-ready network."""

    def __init__(self, context):
        self.context = context
        self.directory = Path(context.path())
        self.prefix = context.config("output_prefix")
        osm_stage = "matsim.scenario.supply.osm"
        self.supply = Path(context.path(osm_stage))
        self.converted_path = self.supply / context.stage(osm_stage)
        report = json.loads((self.supply / "supply_osm_report.json").read_text(encoding="utf-8"))
        self.cap_kmh = report["car_max_freespeed_kmh"]
        self.sumo_crs = report["sumo"]["conversion"]["crs"] if report.get("road_network_builder") == "sumo" else None
        self.static_audit = self.supply / osm_road_attributes.STATIC_AUDIT_FILENAME
        self.osm_path = Path(context.path("data.osm.cleaned")) / "output.osm.gz"
        self.day = osm_road_runtime.service_date(context.config("gtfs_date"), context.stage(GTFS_STAGE))
        self.network = self.directory / f"{self.prefix}network.xml.gz"
        self.routing_config = None

    def _derive_conditions(self, source, config_path):
        end_time = plan_check.parse_time_s(config_modules.read_param(config_path, "qsim", "endTime"))
        if not math.isfinite(end_time) or end_time <= 0 or end_time != int(end_time):
            raise ValueError(f"{config_path}: expected a positive whole-second QSim end time, got {end_time}")
        bin_size = float(config_modules.read_param(config_path, "travelTimeCalculator", "travelTimeBinSize"))
        with gzip.open(self.static_audit, "rt", encoding="utf-8") as audit:
            rows = map(json.loads, audit)
            if self.day is None:
                unresolved = []
                for row in rows:
                    way = source.ways.get(row["source"]["osm_way_id"])
                    if way is None:
                        continue
                    for key, raw in way.tags.items():
                        if "conditional" in key.split(":"):
                            unresolved.append({"source": row["source"], "key": key, "clause": raw,
                                               "status": "unresolved_service_date"})
                log.warning("[osm road preparation] no resolved GTFS day for %d conditional tags", len(unresolved))
                return {"changes": [], "audit": unresolved,
                        "status_counts": {"unresolved_service_date": len(unresolved)}}
            conditions = osm_road_conditions.derive_road_conditions(
                source, rows, osm_road_attributes.read_class_defaults(self.supply / "config.xml"),
                service_date=self.day, end_time_s=int(end_time), router_bin_s=bin_size, cap_kmh=self.cap_kmh)
        return {**conditions, "service_date": self.day.isoformat(), "end_time_s": int(end_time),
                "router_bin_s": bin_size, "cap_kmh": self.cap_kmh}

    def _write_native(self, config_name, prefix, *, lanes=(), changes=()):
        arguments = osm_road_runtime.native_writer_arguments(self.directory, config_name, prefix,
                                                             lanes=lanes, changes=changes)
        if arguments:
            eqasim.run(self.context, "org.eqasim.braunschweig.scenario.RunWriteOsmRoadInputs", arguments)

    def _derive_proposals(self, config_name):
        source = osm_road_source.read_osm_source(self.osm_path)
        self.conditions = self._derive_conditions(source, self.directory / config_name)
        self.movements = osm_lane_movements.derive_lane_movements(source, self.converted_path, self.static_audit)

    def _bind(self, final):
        converted = osm_road_runtime.read_network_links(self.converted_path)
        index = osm_road_runtime.index_source_links(converted)
        ids, unbound = osm_road_runtime.rebind_links(converted, final)
        changes = osm_road_runtime.bind_speed_changes(self.conditions["changes"], index, ids)
        return index, ids, unbound, changes

    def prepare_routing_config(self, config_name):
        # MATSim cannot transform the SUMO network to the generated "Atlantis" placeholder.
        # Use the CRS verified during conversion for both the base config and any routing copy.
        if self.sumo_crs is not None:
            config_modules.set_param(self.directory / config_name, "global", "coordinateSystem", self.sumo_crs)
        self._derive_proposals(config_name)
        if not self.conditions["changes"]:
            return config_name
        rows = self._bind(osm_road_runtime.read_network_links(self.network))[-1]
        if not rows:
            return config_name
        self.routing_config = f"{self.prefix}road_routing_config.xml"
        shutil.copyfile(self.directory / config_name, self.directory / self.routing_config)
        self._write_native(self.routing_config, f"{self.prefix}uncut_", changes=rows)
        return self.routing_config

    def write_final_inputs(self, config_name):
        final = osm_road_runtime.read_network_links(self.network)
        index, ids, unbound, changes = self._bind(final)
        ambiguous = {link_id for link_id, reason in unbound.items() if reason == "ambiguous"}
        assignments = osm_road_runtime.lane_assignments(self.movements, index)
        schedule = self.directory / f"{self.prefix}transit_schedule.xml.gz"
        transit_successors = osm_road_runtime.read_transit_successors(schedule)
        modes = config_modules.read_param(self.directory / config_name, "qsim", "mainMode")
        lanes, binding = osm_road_runtime.bind_lane_rows(assignments, ids, final, transit_successors,
                                                       routed_modes=set(modes.split(",")), ambiguous=ambiguous)
        counts = Counter(binding.values())
        report_path = self.directory / f"{self.prefix}osm_road_runtime_report.json"
        report = {"movement_derivation": self.movements, "lane_binding": binding, "lane_binding_counts": dict(counts),
                  "source_binding_counts": {"bound": len(ids), **Counter(unbound.values())},
                  "condition_derivation": self.conditions, "bound_speed_changes": len(changes)}
        del final, index, ids, unbound, assignments
        self._write_native(config_name, self.prefix, lanes=lanes, changes=changes)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        applied = counts["applied"] + counts["applied_after_pruning"]
        log.log(logging.WARNING if applied < len(binding) or self.conditions.get("unresolved_link_share") else logging.INFO,
                "[osm road preparation] applied %d/%d lane proposals and %d/%d speed changes (see %s)",
                applied, len(binding), len(changes), len(self.conditions["changes"]), report_path.name)


def _initial_mode_choice_excluded_subpopulations(context, injected_freight_trips: int) -> tuple[str, ...]:
    """The subpopulations the standalone mode choice leaves unchanged: in-commuters and injected freight.

    The in-commuters have the fixed-mode strategies in the MATSim loop (ADR-0182), so they keep their synthesised mode
    before iteration 0 as well (eqasim-bs#566); without the cordon there are none. The freight agents keep their truck
    mode for the whole run (own strategies, ADR-0182) and their legs are a bare truck leg without a routing mode, which
    fails the outside constraint of the mode choice.

    Freight is excluded only when the injection actually wrote freight trips (``injected_freight_trips`` from its
    summary): the Java StandaloneModeChoicePerformer fails on an excluded subpopulation that matches nobody, so an
    enabled injection that sampled zero trips (a small sample) must not name it.
    """
    excluded = cordon_subpopulation.INCOMMUTER_SUBPOPULATIONS if context.config("cordon_enabled") else ()
    if injected_freight_trips > 0:
        excluded = excluded + (FREIGHT_SUBPOPULATION,)
    print("[initial_mode_choice] excluded subpopulations: %s (freight: %d injected trips)"
          % (", ".join(excluded) if excluded else "none", injected_freight_trips))
    return excluded


def _select_loop_mode_rule(context, config_name):
    """Refuse a jar without the same-facility leisure and stroll trip constraints, then select both in the prepared config (#679)."""
    # Resolved exactly as plan_check.run and matsim.runtime.eqasim.run do.
    jar_path = "%s/%s" % (context.path("matsim.runtime.eqasim"), context.stage("matsim.runtime.eqasim"))
    loop_mode_rule.require_constraint_in_jar(jar_path)
    config_path = Path(context.path()) / config_name
    changed = loop_mode_rule.apply(config_path)
    loop_mode_rule.write_report(Path(context.path()) / loop_mode_rule.REPORT_FILE_NAME, config_path, jar_path, changed)
    if changed is None:
        log.info("[loop mode rule] %s already selected in %s of %s: unchanged", ", ".join(loop_mode_rule.CONSTRAINT_NAMES),
                 loop_mode_rule.TRIP_CONSTRAINTS_PARAM, config_name)
    else:
        log.info("[loop mode rule] %s of %s: %r -> %r", loop_mode_rule.TRIP_CONSTRAINTS_PARAM, config_name, *changed)


def _add_incommuter_strategies(context, config_name):
    """Write the in-commuter subpopulations' fixed-mode strategy blocks into the prepared config (eqasim-bs#566)."""
    cordon_subpopulation.apply_to_config_file(
        Path(context.path()) / config_name,
        cordon_subpopulation.require_reroute_weight(context.config(cordon_subpopulation.KEY_REROUTE_WEIGHT)))


def _verify_gate_facility_links(context):
    from braunschweig.data.cordon.gate_facility_links import verify_preset_links_kept

    written = "%s/%s" % (context.path("matsim.scenario.facilities"), context.stage("matsim.scenario.facilities"))
    prepared = "%s/%sfacilities.xml.gz" % (context.path(), context.config("output_prefix"))
    verify_preset_links_kept(written, prepared)


def _attach_vrb_tariff_zones(context):
    """Write the official zones as a shapefile and attach vrbTariffZone to every stop facility."""
    zones = context.stage("braunschweig.data.vrb.zone_polygons")
    zones[["zone_id", "geometry"]].to_file("{}/vrb_tariff_zones.shp".format(context.path()))
    schedule = "{}transit_schedule.xml.gz".format(context.config("output_prefix"))
    eqasim.run(context, VRB_ZONE_TOOL, [
        "--input-path", schedule, "--output-path", schedule,
        "--zones-path", "vrb_tariff_zones.shp", "--report-path", "vrb_tariff_zone_report.json",
    ])


def _schedule_summary(schedule_path) -> dict:
    """Line ids, VRB zone counts of the stop facilities and departures per hour of a MATSim schedule, in one pass.

    Each finished stopFacility / departure / transitLine element is cleared after reading, so a large schedule
    is not kept in memory as a whole tree. ``departures_per_hour`` maps the hour of day (``departureTime`` //
    3600 s, may exceed 23 for next-day departures) to the departure count; ``max_departure_h`` is the latest
    departure time in hours (0.0 for a schedule without departures).
    """
    line_ids, facilities, zoned_by_zone = set(), 0, Counter()
    departures_per_hour, max_departure_s = Counter(), 0.0
    with gzip.open(schedule_path, "rb") as stream:
        for _, element in ET.iterparse(stream):
            if element.tag == "stopFacility":
                facilities += 1
                zone = next((attribute.text for attribute in element.iter("attribute")
                             if attribute.get("name") == "vrbTariffZone"), None)
                if zone is not None and zone.strip():
                    zoned_by_zone[zone.strip()] += 1
                element.clear()
            elif element.tag == "departure":
                departure_s = plan_check.parse_time_s(element.get("departureTime"))
                departures_per_hour[int(departure_s // 3600)] += 1
                max_departure_s = max(max_departure_s, departure_s)
                element.clear()
            elif element.tag == "transitLine":
                line_ids.add(element.get("id"))
                element.clear()
    return {"line_ids": line_ids, "facilities": facilities, "zoned_facilities": sum(zoned_by_zone.values()),
            "zoned_by_zone": dict(sorted(zoned_by_zone.items())),
            "departures_per_hour": dict(sorted(departures_per_hour.items())),
            "max_departure_h": max_departure_s / 3600.0}


def _summarise_final_schedule(context) -> dict:
    """Parse the final transit schedule once and print its departures per hour (also with VRB fares off).

    Fallback transparency: when the next-day extension was on (``next_day_hours`` > 0 in the result of the gtfs
    supply stage) but the final schedule has no departure after 24 h, the extension did not reach the schedule
    (nothing duplicated, or lost in the cordon cut): warned, never raised.
    """
    summary = _schedule_summary(Path(context.path()) / "{}transit_schedule.xml.gz".format(
        context.config("output_prefix")))
    print("[schedule] final schedule departures per hour %s, max departure %.1f h" % (
        dict(sorted(summary["departures_per_hour"].items())), summary["max_departure_h"]))
    next_day = (context.stage(GTFS_STAGE) or {}).get("next_day") or {}
    if next_day.get("next_day_hours", 0.0) > 0 and summary["max_departure_h"] <= 24.0:
        log.warning("[schedule] next_day_hours is %g but the final schedule has no departure after 24 h "
                    "(max departure %.1f h): the next-day extension is not in the schedule",
                    next_day["next_day_hours"], summary["max_departure_h"])
    return summary


def _write_vrb_fare_inputs(context, config_name, summary):
    """Line scopes, fare model, vrbFare config module and a coverage report for the enabled fare model.

    Coverage is counted on the FINAL schedule (after the cordon cut and freight injection), which is the one
    the run prices with; the zone tool's own counts are kept as ``pre_cut_zone_tool``. Two guards fail the
    stage: line scope coverage below ``vrb_fare_minimum_line_scope_coverage`` (the GTFS route ids and the
    schedule line ids diverged) and stop facility zone coverage below ``vrb_fare_minimum_facility_zone_coverage``
    (the zone attribution broke, which would silently turn every trip into external pricing).
    """
    root = Path(context.path())
    model_name, scopes_name, report_name = fare_config_xml.fare_input_file_names(
        context.config("output_prefix"), context.config("vrb_fare_snapshot_date"))
    scopes = line_scopes.build_line_scopes(Path(context.path("data.gtfs.cleaned")) / "output")
    line_scopes.write_line_scopes(scopes, root / scopes_name)
    model = fare_model_export.build_fare_model(
        snapshot_date=context.config("vrb_fare_snapshot_date"),
        assumptions={"external_local_single_cents": int(context.config("vrb_fare_external_local_single_cents")),
                     "rail_distance_factor": float(context.config("vrb_fare_rail_distance_factor")),
                     "long_distance_single_cents": int(context.config("vrb_fare_long_distance_single_cents")),
                     "unsupported_fallback_cents": int(context.config("vrb_fare_unsupported_fallback_cents"))})
    fare_model_export.write_fare_model(root / model_name, model)
    fare_config_xml.write_vrb_fare_module(root / config_name, {
        "enabled": "true", "fareModelPath": model_name, "lineScopesPath": scopes_name,
        "dayTicketCapEnabled": str(bool(context.config("vrb_fare_day_ticket_cap_enabled"))).lower(),
        "longDistanceRoutingSurchargeEnabled":
            str(bool(context.config("vrb_fare_long_distance_routing_surcharge_enabled"))).lower(),
        "maximumUnsupportedShare": repr(float(context.config("vrb_fare_maximum_unsupported_share"))),
    })
    zone_tool = json.loads((root / "vrb_tariff_zone_report.json").read_text(encoding="utf-8"))
    line_ids = summary["line_ids"]
    covered = line_ids & set(scopes["line_id"])
    line_coverage = len(covered) / max(len(line_ids), 1)
    facility_coverage = summary["zoned_facilities"] / max(summary["facilities"], 1)
    report = {"fare_input_files": [model_name, scopes_name, report_name],
              "facility_zone_coverage": facility_coverage, "facilities": summary["facilities"],
              "zoned_facilities": summary["zoned_facilities"], "zoned_facilities_by_zone": summary["zoned_by_zone"],
              "pre_cut_zone_tool": zone_tool, "schedule_lines": len(line_ids), "lines_with_scope": len(covered),
              "line_scope_coverage": line_coverage, "lines_without_scope": sorted(line_ids - covered)[:50]}
    (root / report_name).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("[vrb-fares] prepared inputs (final schedule): facilities zoned %d/%d (%.2f%%), lines with scope %d/%d "
          "(%.2f%%), boundary ties %d (zone tool)" % (
              summary["zoned_facilities"], summary["facilities"], 100 * facility_coverage, len(covered),
              len(line_ids), 100 * line_coverage, zone_tool["boundary_ties"]))
    minimum = float(context.config("vrb_fare_minimum_line_scope_coverage"))
    if line_coverage < minimum:
        raise RuntimeError("[vrb-fares] only %.2f%% of schedule lines have a tariff scope row (minimum %.2f%%); "
                           "first missing ids: %s" % (100 * line_coverage, 100 * minimum,
                                                      report["lines_without_scope"][:10]))
    minimum = float(context.config("vrb_fare_minimum_facility_zone_coverage"))
    if facility_coverage < minimum:
        raise RuntimeError("[vrb-fares] only %.2f%% of the final schedule's stop facilities carry a VRB zone "
                           "(minimum %.2f%%); check the CRS of the schedule and the zone polygons and the zone "
                           "field of the polygon layer" % (100 * facility_coverage, 100 * minimum))


def _warn_if_decay_lengths_were_calibrated_at_another_beta(garage_decay_m, garage_decay_commute_m,
                                                           option_price_beta_u_per_eur):
    """Warn when garage options act with an option price coefficient other than the one the decay lengths were calibrated with.

    The committed decay lengths (``parking_garage_decay_m``, ``parking_garage_decay_commute_m``) were calibrated with the
    price term at ``PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR`` (spec v3 B5; the calibration table
    ``parking_garage_decay_calibration_2026.csv`` states it and a test pins the constant to it). With garage options on (a decay
    length above 0) and another ``parking_option_price_beta_u_per_eur`` (0 included: the weights of v2) the realised garage
    shares differ from the calibrated ones. No warning at the calibrated coefficient or with the garage options off. Never
    raises.
    """
    options_on = garage_decay_m > 0 or (garage_decay_commute_m or 0) > 0
    if options_on and option_price_beta_u_per_eur != PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR:
        log.warning("[parking-garages] the garage decay lengths were calibrated with parking_option_price_beta_u_per_eur %g "
                    "(calibration record parking_garage_decay_calibration_2026, scripts/parking/calibrate_garage_decay.py) but "
                    "this run uses %g, so the garage shares they reproduce differ from the calibrated ones: recalibrate at "
                    "the beta of the run or restore the calibrated beta. Decay lengths: parking_garage_decay_m %g m, "
                    "parking_garage_decay_commute_m %s m.",
                    PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR, option_price_beta_u_per_eur, garage_decay_m,
                    "%g" % garage_decay_commute_m if garage_decay_commute_m is not None else "not given")


def _write_parking_inputs(context, config_name):
    """Tariff model, braunschweigParking config module and an inputs report for the zone-based parking costs.

    The tariff table of ``braunschweig.parking.zones_stage`` (spec 5.3: euros, decimal hours) becomes the tariff
    model JSON (spec 5.4: integer cents and seconds) next to ``config_name``; the model also lists the ids of the
    release's resident parking districts (spec Amendment C3), the ids a plan may carry. The module names that file
    without a directory, so the Java side resolves it relative to the config wherever the scenario is moved, and the
    report lists every file ``matsim.output`` must copy with the scenario: the model and the report itself.
    The minimum stay (rule L1) is a run parameter, not a tariff property: it travels as the module parameter
    ``minimumStayMinutes`` (plain digits, the form the Java side reads) and is recorded in the report, while the
    tariff model stays as it was. An identical module already in the config is kept, a conflicting one raises
    (``config_modules.write_module``); the report is written last, so it exists only when the files it lists do.
    """
    root = Path(context.path())
    prefix = context.config("output_prefix")
    snapshot_date = context.config("parking_tariff_snapshot_date")
    terminal_stay_rule = context.config("parking_terminal_stay_rule")
    minimum_stay_min = context.config("parking_minimum_stay_min")
    release = context.stage("braunschweig.parking.zones_stage")
    garage_decay_m = context.config("parking_garage_decay_m")
    garage_decay_commute_m = context.config("parking_garage_decay_commute_m")
    garage_max_distance_m = context.config("parking_garage_max_distance_m")
    garage_monthly_imputation = context.config("parking_garage_monthly_imputation")
    cost_factor = float(context.config("parking_cost_utility_factor"))
    option_price_beta_u_per_eur = float(context.config("parking_option_price_beta_u_per_eur"))
    _warn_if_decay_lengths_were_calibrated_at_another_beta(garage_decay_m, garage_decay_commute_m,
                                                           option_price_beta_u_per_eur)
    model = tariff_export.build_tariff_model(release["tariffs"], snapshot_date=snapshot_date,
                                             sources=release["sources"], terminal_stay_rule=terminal_stay_rule,
                                             resident_districts=release["districts"], garages=release["garages"],
                                             garage_decay_m=garage_decay_m, garage_decay_commute_m=garage_decay_commute_m,
                                             garage_max_distance_m=garage_max_distance_m,
                                             garage_monthly_imputation=garage_monthly_imputation,
                                             option_price_beta_u_per_eur=option_price_beta_u_per_eur)
    monthly_products = tariff_export.monthly_product_summary(release["garages"], garage_monthly_imputation)
    print("[parking-garages] monthly products of the exported garages (parking_garage_monthly_imputation=%s, "
          "ASSUMPTION P13): %s" % (garage_monthly_imputation, tariff_export.monthly_product_text(monthly_products)))
    tariffs_name = tariff_export.tariff_model_file_name(prefix, snapshot_date)
    report_name = tariff_export.inputs_report_name(prefix)
    tariff_export.write_tariff_model(root / tariffs_name, model)
    module_parameters = {"enabled": "true", "tariffsPath": tariffs_name, "terminalStayRule": terminal_stay_rule,
                         "minimumStayMinutes": str(int(minimum_stay_min))}
    if cost_factor != PARKING_COST_FACTOR_DEFAULT:
        # The model value 1.0 writes nothing: the Java default applies and the config stays byte-identical to v2.
        module_parameters["costFactor"] = format(decimal.Decimal(repr(cost_factor)), "f")
    config_modules.write_module(root / config_name, PARKING_MODULE, module_parameters)
    zone_types = dict(sorted(Counter(zone["zone_type"] for zone in model["zones"].values()).items()))
    report = {"parking_input_files": [tariffs_name, report_name], "zones": len(model["zones"]),
              "resident_districts": len(model["resident_districts"]), "zone_types": zone_types,
              "terminal_stay_rule": terminal_stay_rule, "minimum_stay_min": minimum_stay_min,
              "garages_listed": len(release["garages"]), "garages_priced": len(model["garages"]),
              "garage_decay_m": model["garage_decay_m"], "garage_decay_commute_m": model["garage_decay_commute_m"],
              "garage_max_distance_m": model["garage_max_distance_m"],
              "option_price_beta_u_per_eur": model["option_price_beta_u_per_eur"],
              "garage_monthly_imputation": garage_monthly_imputation, "parking_cost_utility_factor": cost_factor,
              "garage_monthly_products": monthly_products,
              "sources": model["sources"]}
    tariff_export.write_json_document(root / report_name, report)
    print("[parking] prepared inputs: %d zones (%s) and %d resident districts, terminal stay rule %s, minimum stay "
          "%d min, cost factor %g, option price coefficient %g per EUR; garages priced %d of %d listed, decay length %s m (%s), "
          "commuter decay length %s m (%s), maximum distance %s m; tariff model %s, "
          "module %s in %s, report %s" % (
              len(model["zones"]), ", ".join("%s %d" % item for item in zone_types.items()),
              len(model["resident_districts"]), terminal_stay_rule, minimum_stay_min, cost_factor,
              model["option_price_beta_u_per_eur"], len(model["garages"]),
              len(release["garages"]), model["garage_decay_m"],
              "garage options ON" if model["garage_decay_m"] > 0 else "garage options OFF",
              "%g" % model["garage_decay_commute_m"],
              "commuter garage options ON" if model["garage_decay_commute_m"] > 0 else "commuter garage options OFF",
              model["garage_max_distance_m"], tariffs_name, PARKING_MODULE, config_name, report_name))


def _cut_to_cordon(context, routing_config=None):
    """Cut the prepared scenario to the cordon extent with RunScenarioCutter.

    Builds the cordon polygon (dissolved in-scope municipalities + a fractional
    buffer) as a single-polygon GeoPackage, then runs eqasim's native cutter on the
    prepared config. The cutter writes the cut ``<prefix>*`` scenario files into the
    stage directory (overwriting the uncut inputs -- safe, as the cutter loads the
    whole scenario before writing) and we return the cut config filename so all
    downstream consumers see the cut scenario.
    """
    from braunschweig.data.spatial.cordon import cordon_polygon_from_fraction
    from braunschweig.data.cordon.extent import write_cordon_extent

    prefix = context.config("output_prefix")
    threads = context.config("matsim_threads") or context.config("processes")
    hub_names = cut_schedule.hub_stop_names(context)
    mode = cut_schedule.validate_mode_and_hubs(context.config(cut_schedule.KEY_TRANSIT_CUT_MODE), hub_names)

    df_muni = context.stage("data.spatial.municipalities")
    fraction = float(context.config("cordon_network_buffer_fraction"))
    # The same helper the cut-timetable stage calls: both cuts get an identical extent (#574).
    cordon = cordon_polygon_from_fraction(df_muni, fraction)
    write_cordon_extent("%s/cordon_extent.gpkg" % context.path(), cordon, crs=str(df_muni.crs))

    # The cutter loads the scenario relative to the config file's directory (the
    # stage path, the java cwd), so config-path / extent-path are given relative.
    # No --eqasim-configurator is passed: like every other prepare/run java call,
    # the cutter falls back to the eqasim jar's default configurator (the cutter's
    # option is "eqasim-configurator", not "...-class", and is unnecessary here).
    arguments = [
        "--config-path", routing_config or "%sconfig.xml" % prefix,
        "--output-path", context.path(),
        "--extent-path", "cordon_extent.gpkg",
        "--threads", threads,
        "--prefix", prefix,
        "--transit-cut-mode", mode,
    ]
    if context.config("osm_road_enrichment"):
        arguments += ["--clean-enriched-road-modes", "true"]
    if mode == "kept-stops":
        cut_schedule.write_hub_names("%s/%s" % (context.path(), cut_schedule.HUB_NAMES_FILE_NAME), hub_names)
        arguments += ["--transit-hub-stop-names-path", cut_schedule.HUB_NAMES_FILE_NAME]
    eqasim.run(context, "org.eqasim.core.scenario.cutter.RunScenarioCutter", arguments)

    cut_config = "%sconfig.xml" % prefix
    assert os.path.exists("%s/%s" % (context.path(), cut_config)), "cutter did not write the cut config"
    if routing_config is not None:
        # The cutter reroutes on the in-memory time-variant network. Its config writer carries
        # the uncut change-file reference forward, so clear it before freight reloads the files.
        cut_path = Path(context.path()) / cut_config
        config_modules.set_param(cut_path, "network", "timeVariantNetwork", "false")
        config_modules.set_param(cut_path, "network", "inputChangeEventsFile", "null")
    _verify_cut_timetable_matches_stage(context, prefix)
    if mode == "kept-stops":
        _read_transit_cut_summary(Path(context.path()) / ("%stransit_cut_summary.csv" % prefix))
    return cut_config


def _verify_cut_timetable_matches_stage(context, cut_config_prefix):
    """Fail when the scenario's cut timetable differs from the cut timetable the portal check routed on (#574, R11).

    Both come from the same Java cutter, mode, hubs and extent, so every ``(line_id, route_id)`` must keep the same
    stop sequence. A difference means the synthesis (portal pt gates) saw another timetable than the simulation runs.
    """
    cut_path = Path(context.path()) / ("%stransit_schedule.xml.gz" % cut_config_prefix)
    stage = "braunschweig.data.transit.cut_schedule"
    stage_path = Path(context.path(stage)) / context.stage(stage)["schedule_path"]
    prepared = {(r.line_id, r.route_id): tuple(r.stop_ids) for r in transit_schedule.read_schedule(str(cut_path)).routes}
    expected = {(r.line_id, r.route_id): tuple(r.stop_ids) for r in transit_schedule.read_schedule(str(stage_path)).routes}
    if prepared != expected:
        differing = sorted(key for key in set(prepared) | set(expected) if prepared.get(key) != expected.get(key))
        raise RuntimeError(
            "[cut-timetable] the scenario cut and the cut timetable of the portal check disagree: prepare's cut has "
            "%d routes, the stage's %d, %d routes differ (first: %s); the synthesis would route on another timetable "
            "than the simulation (#574)" % (len(prepared), len(expected), len(differing), differing[:5]))
    log.info("[cut-timetable] scenario cut and portal-check timetable agree: %d routes, %d stops", len(prepared),
             len({stop for stops in prepared.values() for stop in stops}))


def _read_transit_cut_summary(path) -> dict:
    """Read ``<prefix>transit_cut_summary.csv`` of the cutter (``kept-stops`` mode) and log its rates (#574, R12).

    The file is ``metric,value`` with exactly the metrics of ``TRANSIT_CUT_SUMMARY_METRICS`` and integer values;
    a wrong header, a missing, unknown or duplicate metric or a non-integer value raises ``ValueError``. Every
    count is logged as a rate; a walked share above ``COLLAPSED_WALK_WARN_SHARE`` of one collapsed case warns (the
    kept timetable then replaces many pt trips by walking).
    """
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "metric,value":
        raise ValueError("%s: the header must be exactly 'metric,value', got %r" % (path, lines[0] if lines else ""))
    values = {}
    duplicates = []
    for line in lines[1:]:
        if not line.strip():
            continue
        metric, _, text = line.partition(",")
        metric = metric.strip()
        try:
            value = int(text)
        except ValueError:
            raise ValueError("%s: the value of metric %r is not an integer: %r" % (path, metric, text)) from None
        if metric in values:
            duplicates.append(metric)
        values[metric] = value
    unknown = sorted(set(values) - set(TRANSIT_CUT_SUMMARY_METRICS))
    if unknown or duplicates:
        raise ValueError("%s: unknown metrics %s, duplicate metrics %s" % (path, unknown, sorted(set(duplicates))))
    missing = [metric for metric in TRANSIT_CUT_SUMMARY_METRICS if metric not in values]
    if missing:
        raise ValueError("%s lacks the metrics %s" % (path, missing))
    kept = values["stops_kept_inside"] + values["stops_kept_hub"] + values["stops_kept_other_outside"]
    routes = values["routes_kept"] + values["routes_dropped"]
    for label, metric in (("inside", "stops_kept_inside"), ("hub", "stops_kept_hub"),
                          ("other outside", "stops_kept_other_outside")):
        log.info("[cut-timetable] stops kept %s %d/%d (%.1f %%)", label, values[metric], kept,
                 100.0 * values[metric] / max(kept, 1))
    log.info("[cut-timetable] routes kept %d/%d (%.1f %%)", values["routes_kept"], routes,
             100.0 * values["routes_kept"] / max(routes, 1))
    crossings = values["pt_trips_with_crossings"]
    collapsed = sum(values["collapsed_" + case] for case in TRANSIT_CUT_COLLAPSED_CASES)
    log.info("[cut-timetable] collapsed trips %d/%d (%.1f %%) of the pt trips with crossings", collapsed, crossings,
             100.0 * collapsed / max(crossings, 1))
    for case in TRANSIT_CUT_COLLAPSED_CASES:
        total, walked = values["collapsed_" + case], values["collapsed_%s_walked" % case]
        share = walked / total if total else 0.0
        log.info("[cut-timetable] collapsed %s walked %d/%d (%.1f %%)", case, walked, total, 100.0 * share)
        if share > COLLAPSED_WALK_WARN_SHARE:
            log.warning("[cut-timetable] %.1f %% of the collapsed %s pt trips are walked (above %.1f %%, ASSUMPTION "
                        "threshold): the kept timetable may not serve them", 100.0 * share, case,
                        100.0 * COLLAPSED_WALK_WARN_SHARE)
    return values


def _inject_freight(context, config_name):
    """Sample the ZGB-relevant freight trips and inject them into the scenario.

    The trips stage returns the full ZGB-relevant trips DataFrame. Here we
    Bernoulli-sample it at the pipeline sampling rate (seeded -- required because
    the generated qsim flowCapacityFactor scales with the global sampling rate),
    write a flat ``freight_trips_sampled.csv``, and delegate the MATSim scenario
    surgery to org.eqasim.braunschweig.scenario.RunInjectFreight (rewrites
    population/vehicles/network/config in place). Per-category total vs sampled
    counts are logged (no-silent-fallback). Returns the number of injected trips from the injector's summary.
    """
    import numpy as np

    rate = context.config("freight_sampling_rate")
    if rate is None:
        rate = context.config("sampling_rate")
    rate = float(rate)

    df = context.stage("braunschweig.freight.trips")

    # Deterministic Bernoulli sample. Offset the seed so freight sampling is
    # independent of any other seeded draw in the pipeline.
    seed = int(context.config("random_seed")) + 81247
    rng = np.random.default_rng(seed)
    mask = rng.random(len(df)) < rate
    sampled = df.loc[mask]

    # Observability: total vs sampled per trip type (no silent thinning).
    totals = df["trip_type"].value_counts().to_dict()
    taken = sampled["trip_type"].value_counts().to_dict()
    for trip_type in sorted(totals):
        print("[freight.injection] trip type %s: total %d, sampled %d"
              % (trip_type, totals[trip_type], taken.get(trip_type, 0)))
    print("[freight.injection] sampled %d / %d trips at rate %s"
          % (len(sampled), len(df), rate))

    # Column order is the cross-language contract: the Java injector validates
    # the header verbatim against its EXPECTED_HEADER (RunInjectFreight.java).
    # TRIP_COLUMNS is the single source of truth, pinned by a regression test.
    from braunschweig.freight.trips import TRIP_COLUMNS

    csv_name = "freight_trips_sampled.csv"
    sampled[list(TRIP_COLUMNS)].to_csv("%s/%s" % (context.path(), csv_name), sep=";", index=False)

    summary_name = "freight_injection_summary.csv"
    boundary_summary_name = "freight_boundary_link_summary.csv"
    arguments = [
        "--config-path", config_name,
        "--freight-csv-path", csv_name,
        "--truck-pce", context.config("freight_truck_pce"),
        "--truck-max-velocity-kmh", context.config("freight_truck_max_velocity_kmh"),
        "--boundary-link-minimum-capacity-veh-per-h",
        context.config("freight_boundary_link_minimum_capacity_veh_per_h"),
        "--boundary-link-maximum-distance-m", context.config("freight_boundary_link_maximum_distance_m"),
        "--boundary-link-maximum-fallback-share", context.config("freight_boundary_link_maximum_fallback_share"),
        "--boundary-link-summary-path", boundary_summary_name,
        "--summary-path", summary_name,
    ]
    if context.config("osm_road_enrichment"):
        arguments += ["--respect-truck-access", "true"]
    eqasim.run(context, "org.eqasim.braunschweig.scenario.RunInjectFreight", arguments)

    for name, label in ((summary_name, "summary"), (boundary_summary_name, "boundary-link summary")):
        path = "%s/%s" % (context.path(), name)
        assert os.path.exists(path), "freight injection did not write its %s" % label
        with open(path, encoding="utf-8") as f:
            for line in f.read().strip().splitlines():
                print("[freight.injection] %s" % line)

    # No-silent-fallback rate of the boundary-link rule (ADR-0144); the Java injector already
    # failed if the share exceeds freight_boundary_link_maximum_fallback_share.
    import pandas as pd
    boundary = pd.read_csv("%s/%s" % (context.path(), boundary_summary_name), sep=";")
    selected = int(boundary["selected_link_endpoints"].sum())
    fallback = int(boundary["nearest_node_fallback_endpoints"].sum())
    total = selected + fallback
    print("[freight.injection] boundary links: selected %d / %d, nearest-node fallback %d (%.2f %%)"
          % (selected, total, fallback, 100.0 * fallback / total if total else 0.0))

    # The number of trips the injector actually wrote (its own summary, not the Python sample): the initial mode
    # choice names the freight subpopulation only when it has members. RunInjectFreight writes one row per trip type
    # and no total row (eqasim-java-bs, RunInjectFreight summary writer), so the column sum is the total.
    injected = pd.read_csv("%s/%s" % (context.path(), summary_name), sep=";")
    if "injected_trips" not in injected.columns:
        raise ValueError("[freight.injection] %s has no injected_trips column (columns: %s); the injector's summary "
                         "format changed" % (summary_name, list(injected.columns)))
    return int(injected["injected_trips"].sum())
