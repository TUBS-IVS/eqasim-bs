"""synpp stage: plausible modes for the tours frozen at the cordon (eqasim-bs#453, ADR-0145).

Reads the reporting day after the portal rewrite (``synthesis.population.trips.final``), the realised activity
locations, the enriched persons and the municipalities; returns the trips frame with the re-moded tours.
With ``household_vehicle_sharing_enabled`` the drivers on these tours, and on tours too long for the mode choice, are
then limited to the cars of their household, and the car stays with its driver (``household_cars``, #846).
Aliased as ``synthesis.population.trips.simulated`` for the population writer and the synthesis output; the
chain solver keeps reading ``trips.final``, so there is no cycle. With the flag off the input frame is
returned as is (byte-identical OFF path, no counters, no warning). The computation is
``remode_outside_tours``, a pure function over frames.
"""
from __future__ import annotations

import collections
import hashlib
import json
import logging
import os

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.calibration import srv_mode_by_distance_band_table as _srv_table_module
from braunschweig.synthesis.outside_tour_modes import config_keys as _config_keys
from braunschweig.synthesis.outside_tour_modes import household_cars as _household_cars
from braunschweig.synthesis.outside_tour_modes import pt_connections as _pt_connections
from braunschweig.synthesis.outside_tour_modes import rule as _rule
from braunschweig.synthesis.outside_tour_modes import srv_table as _srv_table
from braunschweig.synthesis.outside_tour_modes import tours as _tours
from braunschweig.synthesis.outside_tour_modes.config_keys import (
    DEFAULT_ENABLED, DEFAULT_MIN_SHARE, DEFAULT_WARN_SHARE, FINAL_TRIPS_STAGE, KEY_ENABLED, KEY_MIN_SHARE,
    KEY_WARN_SHARE, LOCATIONS_STAGE, MUNICIPALITIES_STAGE, PERSONS_STAGE, REPORT_FILE_NAME, RNG_OFFSET,
    validate_settings)
from braunschweig.synthesis.outside_tour_modes.srv_table import ModeShareTable
from braunschweig.matsim.scenario import day_end_margin as _day_end_margin
from braunschweig.synthesis import incommuter_pt_connections as _incommuter_pt_connections
from braunschweig.synthesis.portal_trips import config_keys as _portal_config_keys
from braunschweig.synthesis.portal_trips import modes as _portal_modes
from braunschweig.synthesis.portal_trips import rewrite as _portal_rewrite
from braunschweig.synthesis.portal_trips.rewrite import PORTAL_LEG_COLUMN

logger = logging.getLogger(__name__)

_LOG_TAG = "[outside_tour_modes]"
SRV_SUBDIR = ("braunschweig", "srv")
REQUIRED_TRIP_COLUMNS = ("person_id", "trip_index", "preceding_purpose", "following_purpose", "mode")
#: The pre-cut supply the timetable check routes on (the prepare routing uses the same network and schedule).
SUPPLY_STAGE = "matsim.scenario.supply.processed"
GTFS_STAGE = "matsim.scenario.supply.gtfs"
#: Work files of the batch pt router in the stage directory.
ROUTER_CONFIG_NAME = "outside_tour_pt_router_config.xml"
ROUTER_WORK_DIR_NAME = "outside_tour_pt_router"
#: ADR-0196 decision 1: the router's work files hold the LAST call only and their row order depends on the Java
#: threads' timing, so they are left out of the stage output hash.
_OUTPUT_HASH_EXCLUDE = (f"{ROUTER_WORK_DIR_NAME}/router_*.csv",)

#: Own-package helpers and the shared modules whose source shapes this stage's output (hashed by validate()).
_HELPER_MODULES = (_config_keys, _rule, _srv_table, _tours, _srv_table_module, _portal_modes, _portal_rewrite,
                   _portal_config_keys, _pt_connections, _incommuter_pt_connections, _day_end_margin, _household_cars)
#: Cross-package modules imported inside execute() (hashed by dotted name).
# plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.popsim.mid_day_placement",
                                 "braunschweig.data.spatial.cordon", "braunschweig.data.transit.connections",
                                 "braunschweig.data.transit.router_cache",
                                 "braunschweig.data.transit.schedule", "braunschweig.matsim.simulation.plan_check",
                                 "braunschweig.popsim.plan_validation",
                                 # plan_check imports mode_choice_reach, which imports config_modules (#678), and its limits
                                 "braunschweig.matsim.simulation.mode_choice_reach", "braunschweig.matsim.config_modules",
                                 "braunschweig.matsim.simulation.plan_check_limits",
                                 # reached through the plan check's imports (the closure gate of ADR-0136)
                                 "braunschweig.popsim.closure_dwell", "data.hts.hts",
                                 # Declared stages this stage runs as libraries, and their imports (ADR-0194): the
                                 # DAG edge covers their output, not this code. The batch pt router of the
                                 # timetable check starts through ``matsim.runtime.eqasim``.
                                 "matsim.runtime.eqasim", "matsim.runtime.git", "matsim.runtime.java",
                                 "matsim.runtime.maven", "matsim.runtime.process_watchdog")


def validate(context):
    """synpp validation token: the structured source token of the helpers and, with the flag on, ``files``,
    the sha256 of the committed SrV table's bytes keyed by its file name.

    Same source mechanism as ``portal_trips.stage.validate``. The table is data, which no source hash sees: a
    regenerated ``srv2023_mode_by_distance_band.csv`` must recompute this stage (and everything downstream)
    instead of serving modes judged against the old table. synpp's ValidateContext only answers declared
    options, so ``data_path`` is read only when the flag is on (configure declares it only then).
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    if context.config(KEY_ENABLED):
        table_path = os.path.join(context.config("data_path"), *SRV_SUBDIR, _srv_table_module.TABLE_FILE_NAME)
        if not os.path.exists(table_path):
            raise FileNotFoundError(f"{_LOG_TAG} validate(): committed table {_srv_table_module.TABLE_FILE_NAME} "
                                    f"not found at {table_path}")
        with open(table_path, "rb") as handle:
            token["files"] = {_srv_table_module.TABLE_FILE_NAME: hashlib.sha256(handle.read()).hexdigest()}
    return token


def configure(context):
    enabled = context.config(KEY_ENABLED, DEFAULT_ENABLED)
    context.stage(FINAL_TRIPS_STAGE)
    if not enabled:
        # Looked up without declaring it: the disabled stage keeps its config keys and therefore its cache identity.
        if getattr(context, "base_config", {}).get(_config_keys.KEY_HOUSEHOLD_SHARING):
            logger.warning("%s %s is true but %s is false: the drivers on fixed tours are NOT limited to the cars "
                           "of their household", _LOG_TAG, _config_keys.KEY_HOUSEHOLD_SHARING, KEY_ENABLED)
        return
    if context.config(_config_keys.KEY_HOUSEHOLD_SHARING, _config_keys.DEFAULT_HOUSEHOLD_SHARING):
        from braunschweig.matsim.simulation import mode_choice_reach  # noqa: PLC0415
        mode_choice_reach.configure(context)
        context.config(_day_end_margin.KEY_ENABLED, _day_end_margin.DEFAULT_ENABLED)
        context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S, _day_end_margin.DEFAULT_LAST_ARRIVAL_MARGIN_S)
    contiguous = context.config(_config_keys.KEY_CONTIGUOUS_ACTIVE, _config_keys.DEFAULT_CONTIGUOUS_ACTIVE)
    if not isinstance(contiguous, bool):
        raise ValueError(f"{_config_keys.KEY_CONTIGUOUS_ACTIVE} must be a boolean")
    validate_settings(float(context.config(KEY_MIN_SHARE, DEFAULT_MIN_SHARE)),
                      float(context.config(KEY_WARN_SHARE, DEFAULT_WARN_SHARE)),
                      context.config(_config_keys.KEY_LAST_RESORT, _config_keys.DEFAULT_LAST_RESORT),
                      float(context.config(_config_keys.KEY_PT_NO_CONNECTION_WARN_SHARE,
                                           _config_keys.DEFAULT_PT_NO_CONNECTION_WARN_SHARE)))
    context.config("random_seed")
    context.config("data_path")
    # The cut extent IS the cordon: without one there is no outside tour to judge.
    if not context.config("cordon_enabled", False):
        raise ValueError(f"{KEY_ENABLED} is true but cordon_enabled is false: without a cut extent there is no "
                         "outside tour to judge; set the flag to false in this config")
    context.config("cordon_network_buffer_fraction", 0.10)
    context.stage(LOCATIONS_STAGE)
    context.stage(PERSONS_STAGE)
    context.stage(MUNICIPALITIES_STAGE)
    # Timetable check of the pt legs of outside tours (#465, ADR-0159): the batch pt router of
    # braunschweig.data.transit.connections on the pre-cut supply (the network and schedule the prepare routing uses).
    if context.config(_config_keys.KEY_PT_CHECK_ENABLED, _config_keys.DEFAULT_PT_CHECK_ENABLED):
        _incommuter_pt_connections.shift_offsets_s(
            float(context.config(_config_keys.KEY_PT_SHIFT_WINDOW_S, _config_keys.DEFAULT_PT_SHIFT_WINDOW_S)),
            float(context.config(_config_keys.KEY_PT_SHIFT_STEP_S, _config_keys.DEFAULT_PT_SHIFT_STEP_S)))
        context.config(_day_end_margin.KEY_ENABLED, _day_end_margin.DEFAULT_ENABLED)
        context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S, _day_end_margin.DEFAULT_LAST_ARRIVAL_MARGIN_S)
        from braunschweig.data.transit import connections  # noqa: PLC0415
        connections.configure(context)
        context.stage("matsim.runtime.eqasim")
        context.stage("matsim.runtime.java")
        # Execution details, not scientific config: the thread count must not devalidate cached stages.
        context.config("processes", volatile=True)
        context.config("matsim_threads", None, volatile=True)
        context.stage(SUPPLY_STAGE)
        context.stage(GTFS_STAGE)


def _probe_from(router, mask):
    """The probe of the timetable check: ``mask(*router(tasks), tasks)``.

    Only the FIRST call, which covers every checked pt leg, treats a batch in which no task gets a route as a
    broken router (``route_batch`` raises). The later calls probe the narrowed per-offset batches, often one or two
    tours, where no route at all is a normal outcome: those tasks count as not connected and the chain goes on to
    car, lift or keep (PR #505 review).
    """
    calls = {"n": 0}

    def probe(tasks):
        trips, legs = router(tasks, allow_no_route_at_all=calls["n"] > 0)
        calls["n"] += 1
        return mask(trips, legs, tasks)

    return probe


def _day_end_bound_s(context) -> tuple:
    """The latest last arrival of a day (s), and whether the population writer moves a day that ends later (ADR-0154)."""
    from braunschweig.popsim import plan_validation  # noqa: PLC0415

    bound_s = float(plan_validation.MAX_PLAN_TIME_SECONDS)
    if not context.config(_day_end_margin.KEY_ENABLED):
        return bound_s, False
    return bound_s - _day_end_margin.check_margin(context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S), bound_s), True


def _at_written_times(trips: pd.DataFrame, bound_s: float) -> pd.DataFrame:
    """``trips`` at the times the population writer gives them: a day that ends after ``bound_s`` moves earlier as a whole."""
    days = trips.groupby("person_id", sort=False)
    move_s, _late, _unresolved = _day_end_margin.late_day_shift_s(
        days["departure_time"].transform("min"), days["arrival_time"].transform("max"), target_s=bound_s)
    return trips.assign(departure_time=trips["departure_time"] - move_s, arrival_time=trips["arrival_time"] - move_s)


def _pt_check(context) -> _pt_connections.PtCheck:
    """The timetable check of ADR-0159: the batch pt router on the pre-cut network and schedule, its connection rule
    over ALL stops of the schedule (the destination of an outside tour lies outside the cut extent), the walk limit
    of the plan check, and the shift bound = end of the simulated day minus the day-end margin (ADR-0154)."""
    import functools  # noqa: PLC0415
    from braunschweig.data.transit import connections  # noqa: PLC0415
    from braunschweig.data.transit.schedule import read_schedule  # noqa: PLC0415
    from braunschweig.matsim.simulation import plan_check  # noqa: PLC0415

    supply = context.stage(SUPPLY_STAGE)
    supply_dir = context.path(SUPPLY_STAGE)
    schedule_path = os.path.join(supply_dir, supply["schedule_path"])
    vehicles_path = os.path.join(context.path(GTFS_STAGE), context.stage(GTFS_STAGE)["vehicles_path"])
    config_path = connections.write_router_config(
        os.path.join(context.path(), ROUTER_CONFIG_NAME), network_path=os.path.join(supply_dir, supply["network_path"]),
        schedule_path=schedule_path, vehicles_path=vehicles_path)
    from braunschweig.data.transit.router_cache import PrefetchRouter  # noqa: PLC0415
    # ADR-0196: one router start per shift loop; the loop's rounds are answered from the prefetched superset.
    router = PrefetchRouter(functools.partial(
        connections.route_batch, context, config_path=config_path,
        threads=int(context.config("matsim_threads") or context.config("processes")),
        work_dir=os.path.join(context.path(), ROUTER_WORK_DIR_NAME)), label="outside tour pt check")
    all_stop_ids = set(read_schedule(schedule_path).stops)
    walk_max_m = float(plan_check.DEFAULT_WALK_MAX_DISTANCE_M)

    latest_arrival_s = connections.latest_arrival_s(context)  # ADR-0185, #573; None when the check is off

    def mask(trips, legs, tasks):
        return connections.connection_mask(trips, legs, inside_stop_ids=all_stop_ids, walk_max_m=walk_max_m,
                                           task_ids=tasks["identifier"].astype(str),
                                           latest_arrival_s=latest_arrival_s, label="outside tour pt check")

    probe = _probe_from(router, mask)
    bound_s, day_end_shift = _day_end_bound_s(context)
    return _pt_connections.PtCheck(
        probe=probe, shift_window_s=float(context.config(_config_keys.KEY_PT_SHIFT_WINDOW_S)),
        shift_step_s=float(context.config(_config_keys.KEY_PT_SHIFT_STEP_S)), bound_s=bound_s,
        warn_share=float(context.config(_config_keys.KEY_PT_NO_CONNECTION_WARN_SHARE)),
        day_end_shift=day_end_shift,
        # the superset follows the first call, so it may hold no route at all like the narrowed rounds (PR #505)
        prefetch=functools.partial(router.prefetched, allow_no_route_at_all=True))


def _load_table(srv_dir) -> ModeShareTable:
    return ModeShareTable.from_directory(srv_dir)


def _json_default(value):
    """JSON encoder hook for numpy scalars and arrays in the report."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"{type(value).__name__} is not JSON serialisable")


def remode_outside_tours(*, trips: pd.DataFrame, locations, persons: pd.DataFrame, polygon, table: ModeShareTable,
                         min_share: float, warn_share: float, seed: int, municipalities_crs=None,
                         last_resort: str = _pt_connections.LAST_RESORT_KEEP,
                         pt_check: _pt_connections.PtCheck | None = None,
                         shared_cars_max_tour_length: int | None = None, municipality_polygon=None,
                         written_day_end_s: float | None = None) -> tuple:
    """The re-moded trips frame and the report (pure apart from the ``pt_check`` probe; see the module docstring).

    The returned frame keeps the input's row order, index and columns; only ``mode`` values of re-moded tours
    change, and with ``pt_check`` the modes and times of the outside tours and of the tours with a portal leg whose
    pt legs have no timetable connection (``pt_connections.resolve_pt_tours``, ADR-0159; the portal-tour extension,
    ADR-0187). The computation runs on a ``person_id,
    trip_index``-sorted view (stable sort) and writes back by index. ``municipalities_crs``, when given, must equal
    the CRS of ``locations`` (pyproj equality). ``last_resort`` (``keep`` in this function, the stage passes the
    configured value) decides what happens to a road-gate portal tour without an admissible mode and to a pt tour
    without a connection: ``car_passenger`` makes it a lift, ``keep`` keeps it. With a number,
    ``shared_cars_max_tour_length`` limits the drivers over the border, and those on tours with more trips than this, to
    the cars of their household after all other steps (``household_cars`` module; it needs ``household_id``,
    ``number_of_cars`` and ``age`` in ``persons``) and adds the report block ``household_cars``. It then needs
    ``municipality_polygon``, the municipalities without the buffer of ``polygon``. ``written_day_end_s`` (s): the
    population writer moves a day that ends later so that it ends then, and the cars are given out at these times;
    ``None``: it moves no day.
    """
    if last_resort not in _pt_connections.LAST_RESORTS:
        raise ValueError(f"{_LOG_TAG} invalid last_resort {last_resort!r}; allowed: {list(_pt_connections.LAST_RESORTS)}")
    missing = [column for column in REQUIRED_TRIP_COLUMNS if column not in trips.columns]
    if missing:
        raise ValueError(f"{_LOG_TAG} trips frame lacks the columns {missing}")
    if not trips.index.is_unique:
        raise ValueError(f"{_LOG_TAG} the trips frame index is not unique; modes could not be written back")
    # pyproj CRS equality (never a string or set comparison: the same EPSG code can print differently).
    if municipalities_crs is not None and locations.crs != municipalities_crs:
        raise ValueError(f"{_LOG_TAG} CRS mismatch: locations {locations.crs} versus municipalities "
                         f"{municipalities_crs}; both must be in the pipeline CRS")
    _rule.require_plain_mode_column(trips)
    table.assert_always_available_mode_plausible(min_share)
    ordered = trips.sort_values(["person_id", "trip_index"], kind="mergesort")
    tour_ids = _tours.home_based_tour_ids(ordered)
    endpoints = _tours.leg_endpoints(ordered, locations)
    leg_km = _tours.leg_distance_m(endpoints) / 1000.0
    dest_outside = _tours.destination_outside(endpoints, polygon)
    outside = _tours.outside_tour_flags(ordered, tour_ids, dest_outside)
    groups = _rule.purpose_groups(ordered)
    cells = _rule.leg_cells(groups, leg_km, table, mask=outside)
    implausible = _rule.implausible_legs(ordered, cells, min_share)
    # Availability is only needed for the persons that get a substitute; the per-person dict build is a Python
    # loop, so it is restricted to them (the result is identical to building it for everybody).
    affected_persons = ordered["person_id"].to_numpy()[outside & implausible]
    availability = _portal_modes.mode_availability(persons)
    allowed = _rule.allowed_modes(availability.loc[availability.index.isin(np.unique(affected_persons))])
    rng = np.random.RandomState(int(seed) + RNG_OFFSET)
    # A trips frame without the portal flag column is treated as having no portal legs; the report states which
    # case applied and the log warns when outside activities exist although the flag is absent.
    portal_column_present = PORTAL_LEG_COLUMN in ordered.columns
    portal_leg = (ordered[PORTAL_LEG_COLUMN].eq(True).to_numpy(dtype=bool) if portal_column_present
                  else np.zeros(len(ordered), dtype=bool))
    substitutes = _rule.tour_substitutes(ordered, tour_ids, outside, implausible, leg_km, cells, allowed, min_share,
                                         rng, portal_leg=portal_leg,
                                         lift_without_candidate=last_resort == _pt_connections.LAST_RESORT_LIFT)
    unchanged = substitutes[substitutes["unchanged_reason"] != ""]
    substitutes = substitutes[substitutes["unchanged_reason"] == ""]
    remoded, n_remoded, n_swept = _rule.apply_tour_modes(ordered, tour_ids, substitutes, implausible)
    donor_modes = ordered["mode"].astype(str)
    unknown_donor = outside & ~donor_modes.isin(_srv_table_module.MODES).to_numpy()
    # The timetable check below can make a lift of a pt leg at a rail gate. The gate stays a station.
    rail_gate_leg = portal_leg & remoded["mode"].eq(_rule.RAIL_GATE_MODE).to_numpy()
    pt_report = None
    if pt_check is not None:
        # After the re-moding, so a drawn pt substitute is checked too; tours with a portal leg are checked as well
        # (ADR-0187), with the per-leg portal flag deciding how an unserved tour is resolved.
        portal_tour = pd.Series(portal_leg).groupby([ordered["person_id"].to_numpy(), tour_ids]).transform("any")
        resolution = _pt_connections.resolve_pt_tours(
            trips=remoded, tour_ids=tour_ids, outside=outside, portal_tour=portal_tour.to_numpy(dtype=bool),
            endpoints=endpoints, availability=_portal_modes.mode_availability(persons), probe=pt_check.probe,
            shift_window_s=pt_check.shift_window_s, shift_step_s=pt_check.shift_step_s, bound_s=pt_check.bound_s,
            last_resort=last_resort, day_end_shift=pt_check.day_end_shift, portal_leg=portal_leg,
            prefetch=pt_check.prefetch)
        remoded = resolution.trips
        pt_report = resolution.report
        _pt_connections.log_report(pt_report, warn_share=pt_check.warn_share)
    household_report = None
    if shared_cars_max_tour_length is not None:
        # After the pt check (it may switch a tour to car and move times), before the post-condition on the final modes.
        drivers = _household_cars.driver_table(persons, availability)
        modes, household_report = _household_cars.limit_fixed_drivers(
            remoded if written_day_end_s is None else _at_written_times(remoded, written_day_end_s),
            tour_ids, outside, drivers, endpoints, _tours.origin_outside(endpoints, polygon), dest_outside, rail_gate_leg,
            _tours.outside_tour_flags(ordered, tour_ids, _tours.destination_outside(endpoints, municipality_polygon)),
            shared_cars_max_tour_length)
        remoded = remoded.assign(mode=modes)
    # Post-condition: outside legs whose FINAL mode (after the draw and the pt check) is still below min_share in
    # their cell (only the relaxed draws, the tours the draw could not make plausible everywhere, the tours the pt
    # check switched to a mode the cell rarely uses and the lifts for want of a household car can remain).
    implausible_after = _rule.implausible_legs(remoded, cells, min_share)
    out = trips.copy()
    out.loc[remoded.index, "mode"] = remoded["mode"]
    if pt_report is not None and (pt_report["actions"][_pt_connections.ACTION_TOUR_SHIFTED]
                                  or pt_report["n_persons_day_end_shifted"]):
        out.loc[remoded.index, "departure_time"] = remoded["departure_time"]
        out.loc[remoded.index, "arrival_time"] = remoded["arrival_time"]

    legs = pd.DataFrame({"person_id": ordered["person_id"].to_numpy(), "tour": tour_ids, "outside": outside,
                         "group": groups.to_numpy(), "km": leg_km})
    n_tours = int(len(legs[["person_id", "tour"]].drop_duplicates()))
    longest = (legs[legs["outside"]].sort_values("km", ascending=False, kind="mergesort")
               .drop_duplicates(["person_id", "tour"]))
    n_outside_tours = int(len(longest))
    matrix = collections.Counter(f"{row.donor_modes}->{row.substitute}" for row in substitutes.itertuples())
    removed_by_mode = collections.Counter(mode for removed in substitutes["removed_modes"]
                                          for mode in str(removed).split(",") if mode)
    n_relaxed = int(substitutes["relaxed_to_longest_leg"].sum())
    report = {
        "enabled": True, "min_share": float(min_share), "warn_share": float(warn_share),
        "n_persons": int(ordered["person_id"].nunique()), "n_legs": int(len(ordered)), "n_tours": n_tours,
        "n_outside_tours": n_outside_tours,
        "n_outside_tours_by_group": {str(k): int(v) for k, v in longest["group"].value_counts().items()},
        "n_outside_tours_remoded": int(len(substitutes)),
        "share_outside_tours_remoded": float(len(substitutes) / n_outside_tours) if n_outside_tours else 0.0,
        "substitution_matrix": dict(matrix), "n_legs_remoded": int(n_remoded), "n_legs_swept": int(n_swept),
        "n_portal_legs_as_all_group": int((groups.to_numpy() == _srv_table_module.ALL_GROUP).sum()),
        "n_draws_restricted_by_availability": int((substitutes["n_removed_by_availability"] > 0).sum()),
        "n_removed_by_availability_by_mode": dict(removed_by_mode),
        "n_outside_legs": int(outside.sum()),
        "n_draws_relaxed_to_longest_leg": n_relaxed,
        "share_draws_relaxed_to_longest_leg": float(n_relaxed / len(substitutes)) if len(substitutes) else 0.0,
        "n_outside_legs_implausible_after": int(implausible_after.sum()),
        "portal_leg_column_present": bool(portal_column_present),
        "n_portal_tours_remoded": int(substitutes["portal_tour"].sum()),
        "n_portal_tours_class_restricted": int((substitutes["portal_tour"]
                                                & (substitutes["n_removed_by_portal_class"] > 0)).sum()),
        "n_portal_tours_left_unchanged": int(len(unchanged)),
        "n_portal_tours_lifted": int(substitutes["lifted_without_availability"].sum()),
        "last_resort": last_resort,
        "pt_connection": pt_report,
        "portal_tours_left_unchanged_by_reason": {
            reason: int((unchanged["unchanged_reason"] == reason).sum()) for reason in _rule.UNCHANGED_REASONS},
        "share_portal_tours_left_unchanged": float(
            len(unchanged) / (len(unchanged) + int(substitutes["portal_tour"].sum()))) if len(unchanged) else 0.0,
        "n_unknown_donor_mode": int(unknown_donor.sum()),
        "unknown_donor_modes": {str(k): int(v) for k, v in donor_modes[unknown_donor].value_counts().items()},
        "cells_used": {str(k): int(v) for k, v in substitutes["cell"].value_counts().items()},
        # Night shift days (issue #709, ADR-0219): the moved return home is a one-trip tour of its own (work ->
        # home), the rest of the day a tour that ends at the workplace. No behaviour change; counted.
        "n_persons_with_morning_return": _morning_return_persons(ordered),
    }
    if household_report is not None:
        report["household_cars"] = household_report
    _log_report(report)
    return out, report


#: The flag of a night shift day's morning return (``braunschweig.synthesis.shift_days.night_return.MORNING_RETURN_COLUMN``,
#: written by the reporting-day stage); named here, not imported, so this stage's token does not cover that module.
_MORNING_RETURN_COLUMN = "is_morning_return"


def _morning_return_persons(trips: pd.DataFrame) -> int:
    """Persons whose day starts with a morning return; a frame without the column (switched off) has none."""
    if _MORNING_RETURN_COLUMN not in trips.columns:
        return 0
    return int(trips.loc[trips[_MORNING_RETURN_COLUMN].eq(True), "person_id"].nunique())


def _log_report(report: dict) -> None:
    share = report["share_outside_tours_remoded"]
    log = logger.warning if share > report["warn_share"] else logger.info
    log("%s outside tours re-moded %d/%d (%.2f%%; warn above %.0f%%) of %d tours, %d persons; legs re-moded %d, "
        "swept along %d; substitutions %s; cells %s", _LOG_TAG, report["n_outside_tours_remoded"],
        report["n_outside_tours"], 100.0 * share, 100.0 * report["warn_share"], report["n_tours"],
        report["n_persons"], report["n_legs_remoded"], report["n_legs_swept"], report["substitution_matrix"],
        report["cells_used"])
    logger.info("%s days that start with a morning return (night shift days, a one-trip tour work -> home "
                "first): %d persons", _LOG_TAG, report["n_persons_with_morning_return"])
    logger.info("%s outside tours by purpose group %s; portal legs judged in group all/top band %d; draws "
                "restricted by availability %d (removed by mode %s)", _LOG_TAG, report["n_outside_tours_by_group"],
                report["n_portal_legs_as_all_group"], report["n_draws_restricted_by_availability"],
                report["n_removed_by_availability_by_mode"])
    logger.info("%s portal tours re-moded %d (gate class restricted the candidates in %d); draws relaxed to the cell "
                "of the longest leg %d (%.2f%% of the draws)", _LOG_TAG, report["n_portal_tours_remoded"],
                report["n_portal_tours_class_restricted"], report["n_draws_relaxed_to_longest_leg"],
                100.0 * report["share_draws_relaxed_to_longest_leg"])
    if report["n_portal_tours_lifted"]:
        logger.warning("%s %d road-gate portal tours had no admissible mode and became a lift (car_passenger without "
                       "the passenger availability, last resort %s)", _LOG_TAG, report["n_portal_tours_lifted"],
                       report["last_resort"])
    if report["n_portal_tours_left_unchanged"]:
        logger.warning("%s %d portal tours left unchanged (%.2f%% of the portal tours with an implausible leg; the "
                       "gate class left no admissible mode or the tour has portal legs at both gate classes): %s",
                       _LOG_TAG, report["n_portal_tours_left_unchanged"],
                       100.0 * report["share_portal_tours_left_unchanged"],
                       report["portal_tours_left_unchanged_by_reason"])
    if report["n_outside_legs_implausible_after"]:
        logger.warning("%s %d of %d outside legs are still implausible after the draw (relaxed draws judged in the "
                       "cell of the longest leg only)", _LOG_TAG, report["n_outside_legs_implausible_after"],
                       report["n_outside_legs"])
    if report["n_unknown_donor_mode"]:
        logger.warning("%s %d outside legs carry a donor mode unknown to the SrV table (judged implausible and "
                       "re-moded): %s", _LOG_TAG, report["n_unknown_donor_mode"], report["unknown_donor_modes"])
    if not report["portal_leg_column_present"] and report["n_portal_legs_as_all_group"]:
        logger.warning("%s the trips frame has no %s column although %d legs touch an outside activity: the portal "
                       "gate class cannot be respected", _LOG_TAG, PORTAL_LEG_COLUMN,
                       report["n_portal_legs_as_all_group"])
    if "household_cars" in report:
        _log_household_cars(report["household_cars"], report["warn_share"])


def _log_household_cars(counts: dict, warn_share: float) -> None:
    """One line: the car tours that keep the car (primary) against those lifted, by the three reasons. A warning above
    ``warn_share`` of lifted tours: then the persons table probably has no licences, car availability or cars."""
    total, lifted = counts["fixed_car_tours"] + counts["near_border_car_tours"], counts["tours_lifted"]
    not_allowed, at_rail_gate = counts["tours_lifted_not_allowed_to_drive"], counts["tours_lifted_car_at_rail_gate"]
    logger.log(logging.WARNING if lifted > warn_share * total else logging.INFO,
               "%s household cars: car tours primary (car kept) %d/%d (%.1f%%; over the border %d, too long for the mode "
               "choice %d, near the border %d), lifted to car_passenger %d (%.1f%%): not allowed to drive (no licence, no "
               "car availability or under %d) %d tours of %d persons, car needed at a rail gate %d tours, no car of the "
               "household free %d tours; persons lifted %d, households %d (without a car %d). The car went along on %d "
               "trips of %d tours, because it was needed elsewhere", _LOG_TAG,
                total - lifted, total, 100.0 * (total - lifted) / total if total else 0.0,
                counts["fixed_car_tours"] - counts["long_car_tours"], counts["long_car_tours"],
                counts["near_border_car_tours"], lifted,
                100.0 * lifted / total if total else 0.0, _household_cars.MINIMUM_DRIVER_AGE, not_allowed,
                counts["persons_lifted_not_allowed_to_drive"], at_rail_gate, lifted - not_allowed - at_rail_gate,
                counts["persons_lifted"], counts["households_lifted"], counts["households_without_car"],
                counts["legs_driven_throughout"], counts["tours_driven_throughout"])


def _max_tour_length(context) -> int:
    """The longest tour (trips) both mode choices change, the one before iteration 0 and the one of the loop."""
    from braunschweig.matsim.simulation import mode_choice_reach  # noqa: PLC0415

    return min(mode_choice_reach.initial_settings(context).max_tour_length,
               mode_choice_reach.loop_settings(context).max_tour_length)


def execute(context):
    trips = context.stage(FINAL_TRIPS_STAGE)
    if not context.config(KEY_ENABLED):
        logger.info("%s disabled: trips.final passed through unchanged", _LOG_TAG)
        return trips
    from braunschweig.data.spatial.cordon import build_cordon_polygon, buffer_m_from_fraction

    municipalities = context.stage(MUNICIPALITIES_STAGE)
    locations = context.stage(LOCATIONS_STAGE)
    polygon = build_cordon_polygon(
        municipalities, buffer_m_from_fraction(municipalities, float(context.config("cordon_network_buffer_fraction"))))
    table = _load_table(os.path.join(context.config("data_path"), *SRV_SUBDIR))
    if context.config(_config_keys.KEY_CONTIGUOUS_ACTIVE):
        table = table.contiguous_active_modes(float(context.config(KEY_MIN_SHARE)))
    household_cars = {}
    if context.config(_config_keys.KEY_HOUSEHOLD_SHARING):
        bound_s, moved = _day_end_bound_s(context)
        household_cars = {"shared_cars_max_tour_length": _max_tour_length(context),
                          "municipality_polygon": build_cordon_polygon(municipalities, 0.0),
                          "written_day_end_s": bound_s if moved else None}
    out, report = remode_outside_tours(
        trips=trips, locations=locations, persons=context.stage(PERSONS_STAGE), polygon=polygon, table=table,
        min_share=float(context.config(KEY_MIN_SHARE)), warn_share=float(context.config(KEY_WARN_SHARE)),
        seed=int(context.config("random_seed")), municipalities_crs=municipalities.crs,
        last_resort=context.config(_config_keys.KEY_LAST_RESORT),
        pt_check=_pt_check(context) if context.config(_config_keys.KEY_PT_CHECK_ENABLED) else None, **household_cars)
    report_path = os.path.join(context.path(), REPORT_FILE_NAME)
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, default=_json_default)
    logger.info("%s report written to %s", _LOG_TAG, report_path)
    return out
