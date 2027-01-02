"""Cross-cordon in-commuter (Einpendler) synthesis helpers.

This module assembles injected in-commuter agents for the cross-cordon external-
demand feature. It composes the already-tested building blocks:

  - demand:        BA-Pendler OD -> per-agent (orig/dest Kreis) counts.
  - gate_assignment: population-gravity Kreis->gate volumes + per-agent gate draw.
  - mode_reference / plans: Mikrozensus fixed mode + resident-schema plan frames.
  - gate_entry:    network-entry time at the gate (work start - in-ZGB travel).

PT in-commuters board at a real rail STATION (Bahnhof) drawn from their source
Kreis's eligible entry stations via population+accessibility weighting (B2/B3/B4).
The station frame is produced by the ``braunschweig.data.cordon_pt_gates`` stage
(schema: ``[source_ars5, stop_id, x, y, reach, ewz]``) and consumed here.  Car
agents continue to board at their assigned road gate (unchanged).

The household of a worker in-commuter is its MiD donor's household, drawn by commute length and by
the income level of the origin Kreis (ADR-0191).

With the classes of ADR-0219 decision 14 a worker in-commuter has an early, late or ordinary day, and with the night
days (issue #709) also a night day that starts and ends at the workplace (Work -> Home -> Work); the rules of the
night day are in the docstring of :func:`build_incommuter_frames`, those of the classes and pools in
``braunschweig.synthesis.shift_days.incommuter_classes``. Readers of these frames take home and work by the activity
purpose, never by the position (``braunschweig.matsim.scenario.facilities.incommuter_facility_rows``).

Region-neutral; the synpp stage wires the data sources.
"""
from __future__ import annotations

import dataclasses
import logging
import math
import os

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point

from braunschweig import constants as _constants
from braunschweig import synpp_tokens
from braunschweig.constants import ROUTED_DETOUR_FACTOR
from braunschweig.data.cordon import demand as _demand
from braunschweig.data.cordon import donor_draw as _donor_draw
from braunschweig.data.cordon.demand import (
    expand_to_agents, make_incommuter_ids, select_inbound_flows)
from braunschweig.data.cordon import gate_assignment as _gate_assignment
from braunschweig.data.cordon import gate_times as _gate_choice
from braunschweig.data.cordon.gate_assignment import sample_gate_per_agent
# Home Gemeinde and entry gate of the employees from outside, drawn from the workplace (ADR-0261).
from braunschweig.data.cordon import incommuter_home_choice as _home_choice
from braunschweig.data.cordon import mode_balancer as _mode_balancer
from braunschweig.data.cordon.mode_balancer import balance_incommuter_modes, rebalance_with_timetable
from braunschweig.data.cordon import mode_reference as _mode_reference
# Free-flow gate->workplace time on the pre-cut car network (ADR-0217) and the gate entry links it starts from (ADR-0167).
from braunschweig.data.cordon import gate_facility_links as _gate_facility_links
from braunschweig.data.cordon import network_times as _network_times
from braunschweig.data.cordon.mode_reference import (
    MID_DISTANCE_EDGES, restrict_to_modes, route_distance_band)
from braunschweig.data.cordon import plans as _plans
from braunschweig.data.cordon.plans import (
    assign_fixed_mode, assign_fixed_mode_per_agent, build_incommuter_activities,
    build_incommuter_locations, build_incommuter_trips, extract_commute_times,
    impute_incommuter_times,
    redraw_times_within_bound, sample_donors, select_commuter_donors, straight_line_distance_km)
# Per-Bundesland in-commuter mode reference (#129): origin-Kreis ARS -> Bundesland.
# mikrozensus.reference imports only from cordon.mode_reference (no cycle with this module).
from braunschweig.data.mikrozensus import reference as _mikrozensus_reference
from braunschweig.data.mikrozensus.reference import bundesland_of_ars
# Timetable check of the pt days (#488) and the day-end rule it shares with the population writer.
from braunschweig.matsim.scenario import day_end_margin as _day_end_margin
from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS
from braunschweig.synthesis import incommuter_pt_connections as _pt_connections
from braunschweig.synthesis import external_worker_days as worker_days
from braunschweig.data.cordon import pt_reachability as _pt_reachability
# Early and late days of the commuters from outside like the residents at the same kind of place (issue #709, ADR-0219,
# decision 14): the resident shares, the joint allocation per workplace district and the donor pools by class.
from braunschweig.synthesis.shift_days import incommuter_classes as _incommuter_classes
from braunschweig.synthesis.shift_days import site_floors as _site_floors
# The night days of the commuters from outside (issue #709): the SrV morning-departure table and its draw, owned by the
# residents' night shift day (ADR-0219 decision 13).
from braunschweig.synthesis.shift_days import night_return as _night_return
# The limit on the ages of the cars, from the config keys of the residents' fleet (ADR-0300).
from braunschweig.synthesis.vehicles import registered_proportions as _registered_proportions

logger = logging.getLogger(__name__)

#: Work directory of the batch pt router under the stage's cache directory (employee and student stage alike).
INCOMMUTER_ROUTER_WORK_DIR = "incommuter_pt_router"
#: ADR-0196 decision 1: the router's work files hold the LAST call's tasks and results, their row order depends on
#: the Java threads' timing, so they are left out of the stage output hash.
_OUTPUT_HASH_EXCLUDE = (f"{INCOMMUTER_ROUTER_WORK_DIR}/router_*.csv",)

# Transit modes that count as regional rail for in-commuter boarding-stop selection; the
# definition and its rationale live with the rail entry-station logic in
# braunschweig.data.cordon.pt_reachability, re-exported here for this module's callers.
RAIL_LIKE_MODES = _pt_reachability.RAIL_LIKE_MODES

# Person attribute defaults for injected in-commuters: non-residents with minimal but
# VALID attributes so the MATSim writer + downstream logic accept them. Their commute
# mode is fixed by the eqasim "outside" tour (OutsideFilter), so car/PT availability
# only needs to be self-consistent with the chosen mode.
# NOTE: household_income / household_income_eur / high_income, household_size,
# consumption_units and the car attributes are NOT in this constant dict -- they come per
# agent from the MiD donor household (_build_persons, ADR-0191), the car attributes follow
# the fixed commute mode.
# The agent is the one simulated member of its donor household.
_INCOMMUTER_PERSON_DEFAULTS = dict(
    studies=False,
    socioprofessional_class=6, number_of_bicycles=0,
    bicycle_availability="all", license_type="ja", has_license=True,
    has_pt_subscription=False, pt_subscription_type="never_pt",
    is_bs_resident=False, is_urban_resident=False, age_range="higher_education",
    # In-commuters live outside the ZGB cordon, so the MiD-derived
    # ``housing_tenure`` completeness attribute (synthesise_housing_tenure,
    # braunschweig.synthesis.population.enriched) is not applicable to them.
    # Without an explicit default, ``concat_frame``'s reindex to the resident
    # columns fills NaN for this column, and the MATSim writer's ``str(NaN)``
    # then emits the literal string "nan" as the housingTenure attribute
    # value. "unknown" documents the gap explicitly instead.
    housing_tenure="unknown",
)


#: Re-draws of an in-commuter donor whose day ends after the simulated-day bound (#467); count, >= 0.
KEY_TIME_REDRAW_MAX_ATTEMPTS = "braunschweig.incommuters.time_redraw_max_attempts"
DEFAULT_TIME_REDRAW_MAX_ATTEMPTS = 20


def validate_time_redraw_max_attempts(value) -> int:
    """``KEY_TIME_REDRAW_MAX_ATTEMPTS`` as an int: an integral number >= 0 (0 = no re-draw), else ValueError.

    Matches the check of ``plans.redraw_times_within_bound`` (>= 0); a non-integral value is rejected, not truncated."""
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        as_float = float("nan")
    if isinstance(value, bool) or not np.isfinite(as_float) or as_float != int(as_float) or int(as_float) < 0:
        raise ValueError(f"{KEY_TIME_REDRAW_MAX_ATTEMPTS} must be an integer >= 0 (0 = no re-draw), got {value!r}")
    return int(as_float)

#: ASSUMPTION (#467): relative tolerance of the pt re-balancing after the timetable check; the in-commuter pt count is
#: pulled back until it is at least (1 - tolerance) times the balancer's Mikrozensus target. In [0, 1); not calibrated.
KEY_PT_SHARE_TOLERANCE = "braunschweig.incommuters.pt_share_tolerance"
DEFAULT_PT_SHARE_TOLERANCE = 0.01
#: Cap on the promotion rounds of the pt re-balancing after the timetable check (#467); count, >= 0 (0 disables it).
KEY_REBALANCE_MAX_ITERATIONS = "braunschweig.incommuters.rebalance_max_iterations"
DEFAULT_REBALANCE_MAX_ITERATIONS = 10

#: Donor columns the in-commuter household and the donor eligibility are read from: the four household columns
#: are set by ``braunschweig.data.hts.mid_donor.attach_donor_household``, the weight and the weekday flag by
#: ``braunschweig.data.hts.mid_donor.attach_donor_draw_attributes`` (ADR-0191).
DONOR_COLUMNS = ("household_income_eur", "economic_status", "household_size", "consumption_units",
                 "donor_weight", "weekday_reporting_day")

#: Smallest effective donor pool (Kish size) of the commute-distance window a worker in-commuter draws its MiD
#: donor from (ADR-0191, decision 4); > 0. The window around the agent's commute length grows until it is reached.
KEY_DONOR_MIN_EFFECTIVE_POOL = "braunschweig.incommuters.donor_min_effective_pool"
DEFAULT_DONOR_MIN_EFFECTIVE_POOL = 1000.0   # ASSUMPTION: owner decision 2026-11-11, not calibrated

#: Share of agents (percent) on the origin-Kreis-centre commute fallback above which a WARNING is logged.
#: ASSUMPTION: the 5 % warn rate of the other in-commuter fallbacks of this module, not calibrated.
AGENT_COMMUTE_FALLBACK_WARN_PERCENT = 5.0

#: Share of agents (a fraction) on the commute fallback above which :func:`build_incommuter_frames` raises when
#: the Gemeinden were supplied: the Kreis keys of the Gemeinden and of the agents then do not match.
#: ASSUMPTION: a raise bound, not a reference value.
AGENT_COMMUTE_FALLBACK_RAISE_SHARE = 0.5

#: Fewest agents for which the raise bounds on a fallback share (:data:`AGENT_COMMUTE_FALLBACK_RAISE_SHARE`,
#: ``donor_draw.KREIS_SCALE_FALLBACK_RAISE_SHARE`` and, for the direct way of the student in-commuters only,
#: :data:`KEY_GATE_TIME_MAX_FALLBACK_SHARE`, ADR-0289) apply. ASSUMPTION: below this a share is not a signal (one or
#: two agents of an edge Kreis can legitimately all fall back); the warning stays. Not a reference value.
FALLBACK_RAISE_MIN_AGENTS = 100

#: Share of the commuter donors excluded by :func:`_eligible_donors` (a fraction) above which a WARNING is logged.
#: ASSUMPTION: a warn bound, not a reference value.
DONOR_EXCLUDED_WARN_SHARE = 0.5


#: How the travel time of a driving in-commuter is estimated (ADR-0217). ``network_free_flow`` (default): free-flow
#: shortest-path times on the pre-cut car network (``braunschweig.data.cordon.network_times``), from the gate's start to
#: the workplace's link (inside part) and, for a real home in the ring, from the home's link to the gate's start
#: (outside part); ``straight_line_speed``: the former rule of thumb (straight line times the detour factor at
#: ``cordon_gate_speed_kmh``), which reproduces the frames before ADR-0217 exactly.
KEY_GATE_TIME_MODEL = "braunschweig.incommuters.gate_time_model"
GATE_TIME_MODEL_NETWORK = "network_free_flow"
GATE_TIME_MODEL_STRAIGHT_LINE = "straight_line_speed"
DEFAULT_GATE_TIME_MODEL = GATE_TIME_MODEL_NETWORK
#: A driver with a real home departs by the free-flow time of its direct way home -> workplace instead of the way over the
#: drawn gate, which the simulation does not route it over (ADR-0262). Acts only with ``network_free_flow`` and
#: ``cordon_incommuter_real_origin`` and is declared only then. Off: the two parts over the gate (ADR-0217).
KEY_DIRECT_HOME_WORK_TIME_ENABLED = "braunschweig.incommuters.direct_home_work_time_enabled"
DEFAULT_DIRECT_HOME_WORK_TIME_ENABLED = True
#: Multiplier on the whole free-flow network time, inside and outside part alike (> 0): both are free-flow times on
#: the same network. ASSUMPTION 1.0: free flow, no congestion; to be measured on the travel-time part of the
#: departure curves (ADR-0217).
KEY_GATE_TIME_FACTOR = "braunschweig.incommuters.gate_time_factor"
DEFAULT_GATE_TIME_FACTOR = 1.0
#: Time-of-day surcharge on the network time, on top of ``KEY_GATE_TIME_FACTOR``: 24 factors > 0, index = hour of the
#: work arrival being timed (``floor(arrival_s / 3600) mod 24``). Source, value, the peak windows (an ASSUMPTION) and
#: the weaknesses: ADR-0217. A list of 24 ones switches it off.
KEY_GATE_TIME_HOURLY_FACTORS = "braunschweig.incommuters.gate_time_hourly_factors"
_PEAK_TRAVEL_TIME_FACTOR = 1.197          # INRIX Germany Traffic Scorecard, Travel Time Tax 19.7 % (ADR-0217)
_PEAK_ARRIVAL_HOURS = (7, 8, 16, 17)      # ASSUMPTION: arrivals in [07:00, 09:00) and [16:00, 18:00) (ADR-0217)
DEFAULT_GATE_TIME_HOURLY_FACTORS = tuple(_PEAK_TRAVEL_TIME_FACTOR if hour in _PEAK_ARRIVAL_HOURS else 1.0
                                         for hour in range(24))
#: Largest distance (m) between a workplace and the car link it snaps to (ADR-0217); the gap is timed at the region
#: speed v_region. Farther -> rule of thumb for the inside part, counted. A real home has its own distance
#: (``KEY_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M``).
KEY_GATE_TIME_MAX_SNAP_DISTANCE_M = "braunschweig.incommuters.gate_time_max_snap_distance_m"
DEFAULT_GATE_TIME_MAX_SNAP_DISTANCE_M = 5000.0
#: Largest distance (m) between a real home and the car link it snaps to (ADR-0217): the ring of real origins reaches
#: beyond the enlarged network, and the simulation attaches such a home to its nearest link anyway; the gap is timed at
#: the ring speed v_ring. Farther -> the whole outside part on the rule of thumb, counted.
KEY_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M = "braunschweig.incommuters.gate_time_max_home_snap_distance_m"
DEFAULT_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M = 5000.0
#: Largest share of driving in-commuters without a network time (on the rule of thumb) before the stage raises; applied
#: separately to the inside and the outside part, and to the drivers with a real home without a direct time.
KEY_GATE_TIME_MAX_FALLBACK_SHARE = "braunschweig.incommuters.gate_time_max_fallback_share"
DEFAULT_GATE_TIME_MAX_FALLBACK_SHARE = 0.05
#: Largest share of gates (by gates) the entry link selection may leave unresolved (they start on both ends of their
#: own link) before the stage raises: a high share means the selection is broken, not the gates (ADR-0217).
KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE = "braunschweig.incommuters.gate_time_max_unresolved_gate_share"
DEFAULT_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE = 0.5
#: The facilities stage's switch for pinning the gate homes to the selected entry link (ADR-0167), read with the same
#: default as there (``braunschweig.matsim.scenario.facilities.configure``).
KEY_GATE_FACILITY_LINKS_ENABLED = "cordon_gate_facility_links_enabled"

#: Draw the home Gemeinde of an employee from outside from its workplace, and its entry gate from both
#: (``braunschweig.data.cordon.incommuter_home_choice``, ADR-0261). Needs ``cordon_incommuter_real_origin``. Off: the
#: home by population alone and the gate from the home Kreis, the frames as before the switch.
KEY_HOME_CHOICE_ENABLED = "braunschweig.incommuters.home_by_workplace_distance_enabled"
DEFAULT_HOME_CHOICE_ENABLED = True
#: The weight table of the home choice, relative to ``data_path`` (an absolute path is kept).
KEY_ORIGIN_WEIGHTS_PATH = "braunschweig.incommuters.origin_weights_path"
DEFAULT_ORIGIN_WEIGHTS_PATH = "braunschweig/pendler/incommuter_origin_weights_2024.csv"
#: Distance slope (per km, < 0) of the entry gate draw over the straight-line way home - gate - workplace. Fitted to the
#: fastest gate on the free-flow car network, not to observed gate counts (ADR-0261). Not the slope of the Kreis gates
#: (``cordon_gravity_beta`` of ``braunschweig.synthesis.cordon_gates``), which stays in use for agents without a home in
#: the ring.
KEY_HOME_GATE_WORK_SLOPE_PER_KM = "braunschweig.incommuters.home_gate_work_slope_per_km"
DEFAULT_HOME_GATE_WORK_SLOPE_PER_KM = -0.34
#: Second part of the seed of the home choice's own generator, beside the stage's random seed: the main generator
#: draws nothing for it, so switching it changes no draw made before the homes.
HOME_CHOICE_SEED_OFFSET = 260417
#: Own generator of the Gemeinde that stands for the home of a person from beyond the ring (ADR-0322).
FAR_HOME_SEED_OFFSET = 320829
#: Share of agents without a Gemeinde in the ring (a fraction) above which the gate line of the home choice is a
#: WARNING. ASSUMPTION: a warn bound (most homes should lie in the ring), not a reference value.
HOME_CHOICE_FAR_WARN_SHARE = 0.5
#: The way home - gate - workplace counts as a detour above this multiple of the direct way (report key
#: ``detour_share_above_1_5``), the direct way raised to the floor (km) so a home next to the workplace is no detour.
DETOUR_RATIO = 1.5
DETOUR_DIRECT_FLOOR_KM = 1.0

#: The stage's report file in ``context.path()`` (counts of the gate time fallback, CLAUDE.md fallback transparency).
REPORT_FILE = "incommuters_report.json"
#: The two stages the classes of the commuters from outside read (ADR-0219, decision 14), requested only with
#: ``incommuter_classes.KEY_ENABLED`` on.
RESIDENT_SHARES_STAGE = "braunschweig.synthesis.shift_days.resident_class_shares_stage"
WORKPLACE_PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
#: The kept gate-workplace pairs for ``scripts/check_gate_times_against_final_network.py`` (ADR-0217); ``gate_x`` and
#: ``gate_y`` let the check start a gate whose entry link the cut removed on the nearest remaining car link.
GATE_TIMES_FILE = "incommuter_gate_times.csv"

#: The holder of an in-commuter car is drawn before the car (:func:`build_incommuter_fleet`), and what it needs. Read only
#: where the cars come from the fleet (cordon on, ``vehicles_method: household``).
KEY_FLEET_HOLDER_FIRST = "fleet_holder_first_incommuters_enabled"
FLEET_HOLDER_FIRST_NEEDS = ("fleet_household_margins_enabled", "fleet_powertrain_first_enabled")

#: The residents' switch for cars that go with their use (#929). Here an in-commuter gets the kind of car that drives to work
#: over the length of the commute (:func:`_choose_candidates`). Read under the condition of ``KEY_FLEET_HOLDER_FIRST``.
KEY_FLEET_CAR_MATCHING = "fleet_car_matching_enabled"
#: Cars drawn per in-commuter, one of which is taken. ASSUMPTION: ten are enough. A finite number makes the effect a little
#: weaker than the full weight, because a kind of car that is not among the ten cannot be taken.
CAR_CANDIDATES = 10
_CAR_MATCHING_SPAWN_KEY = (929,)
#: Which district the workplace-based reports name (the ``gate_time`` counts and the ``shift_classes`` report): the
#: district of the drawn workplace, which differs from the requested destination district of the OD flow where the
#: workplace draw fell back to the whole-region pool. Both reports keep the requested district beside it.
DISTRICT_BASIS = "realised_workplace_district"
GATE_TIMES_COLUMNS = ["person_id", "gate_id", "entry_link_id", "start_rule", "entry_kind", "requested_district",
                      "realised_district", "work_x", "work_y", "snap_link_id", "final_entry_mode", "time_s", "reason",
                      "gate_x", "gate_y", "home_x", "home_y", "home_snap_link_id", "outside_time_s", "outside_reason",
                      "hourly_factor", "home_gap_m", "work_gap_m"]
#: More columns at the end while the direct way is on (ADR-0262): the unscaled network time home -> workplace and its
#: reason, empty without a real home, and the two access gaps timed with it, empty without a direct time. ``time_s``,
#: ``outside_time_s``, ``home_gap_m`` and ``work_gap_m`` stay those of the parts over the gate.
DIRECT_TIME_COLUMNS = ["direct_time_s", "direct_reason", "direct_home_gap_m", "direct_work_gap_m"]
#: Excess (s) of the direct network time over the two parts over the gate from which a driver counts as longer on the
#: direct way. ASSUMPTION: 1 s, above the rounding of two sums of link times and below any difference that matters.
DIRECT_LONGER_TOLERANCE_S = 1.0


def validate_home_gate_work_slope_per_km(value) -> float:
    """``KEY_HOME_GATE_WORK_SLOPE_PER_KM`` as a float: a finite number < 0 (a longer way is less likely), else
    ValueError."""
    try:
        slope = float(value)
    except (TypeError, ValueError):
        slope = float("nan")
    if isinstance(value, bool) or not np.isfinite(slope) or slope >= 0.0:
        raise ValueError(f"{KEY_HOME_GATE_WORK_SLOPE_PER_KM} must be a finite number < 0 (per km), got {value!r}")
    return slope


def validate_home_rule_only_max_share(value) -> float:
    """``incommuter_home_choice.KEY_RULE_ONLY_MAX_SHARE`` as a float: a share in (0, 1], else ValueError."""
    try:
        share = float(value)
    except (TypeError, ValueError):
        share = float("nan")
    if isinstance(value, bool) or not 0.0 < share <= 1.0:
        raise ValueError(f"{_home_choice.KEY_RULE_ONLY_MAX_SHARE} must be a share in (0, 1], got {value!r}")
    return share


def validate_gate_time_model(value) -> str:
    if value not in (GATE_TIME_MODEL_NETWORK, GATE_TIME_MODEL_STRAIGHT_LINE):
        raise ValueError(f"{KEY_GATE_TIME_MODEL} must be {GATE_TIME_MODEL_NETWORK!r} or "
                         f"{GATE_TIME_MODEL_STRAIGHT_LINE!r}, got {value!r}")
    return value


def validate_gate_time_factor(value) -> float:
    factor = float(value)
    if not (np.isfinite(factor) and factor > 0.0):
        raise ValueError(f"{KEY_GATE_TIME_FACTOR} must be a finite number > 0, got {value!r}")
    return factor


def validate_gate_time_hourly_factors(value) -> tuple:
    """``KEY_GATE_TIME_HOURLY_FACTORS`` as a tuple of 24 finite floats > 0, else ValueError naming the key."""
    try:
        factors = tuple(float(v) for v in value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{KEY_GATE_TIME_HOURLY_FACTORS} must be a list of 24 numbers > 0, got {value!r}") from error
    if len(factors) != 24 or not all(np.isfinite(f) and f > 0.0 for f in factors):
        raise ValueError(f"{KEY_GATE_TIME_HOURLY_FACTORS} must be a list of exactly 24 finite numbers > 0 (one per hour "
                         f"of the work arrival), got {len(factors)} entries: {value!r}")
    return factors


def hourly_factor_at(arrive_work_s, hourly_factors) -> np.ndarray:
    """The factor of the hour of each work arrival (``floor(s / 3600) mod 24``; 1.0 where the arrival is missing)."""
    arrive = np.asarray(arrive_work_s, dtype=float)
    table = np.asarray(hourly_factors, dtype=float)
    finite = np.isfinite(arrive)
    hour = np.zeros(arrive.shape, dtype=int)
    hour[finite] = np.mod(np.floor(arrive[finite] / 3600.0), 24).astype(int)
    return np.where(finite, table[hour], 1.0)


def check_gate_time_fallback(final_modes, reasons, max_fallback_share, *, among=None,
                             part="gate time", methods=("network", "rule of thumb")) -> dict:
    """Count the driving in-commuters (final entry mode ``car``; only those in the boolean mask ``among`` when given)
    with and without a network time, log the rate and raise above ``max_fallback_share`` (ADR-0217). ``part`` names
    the part in the log ("gate time" for gate -> workplace, "outside time" for real home -> gate), ``methods`` the
    primary and the fallback method in the log and, as ``n_<name>``, in the counts. No driving agent: no rate, no
    error. Returns the counts."""
    driving = np.asarray(final_modes) == "car"
    if among is not None:
        driving &= np.asarray(among, dtype=bool)
    reasons = np.asarray(reasons, dtype=object)[driving]
    n = int(driving.sum())
    n_network = int((reasons == _network_times.OK).sum())
    n_too_far = int((reasons == _network_times.SNAP_TOO_FAR).sum())
    n_unreachable = int((reasons == _network_times.UNREACHABLE).sum())
    n_fallback = n - n_network
    primary, fallback = methods
    counts = {"n_driving": n, "n_" + primary.replace(" ", "_"): n_network, "n_" + fallback.replace(" ", "_"): n_fallback,
              "n_snap_too_far": n_too_far, "n_unreachable": n_unreachable,
              "fallback_share": (n_fallback / n if n else None), "max_fallback_share": float(max_fallback_share)}
    if not n:
        logger.info("[incommuters] %s: no driving in-commuter, no rate", part)
        return counts
    message = (f"[incommuters] {part}: {primary} {n_network} of {n} ({100.0 * n_network / n:.1f} %), {fallback} "
               f"{n_fallback} ({100.0 * n_fallback / n:.1f} %): {n_too_far} too far from a car link, "
               f"{n_unreachable} not reachable")
    if n_fallback / n > float(max_fallback_share):
        raise RuntimeError(f"{message}; above the limit {KEY_GATE_TIME_MAX_FALLBACK_SHARE} = {max_fallback_share}: "
                           "the network search is broken (a wrong CRS, a gate link missing on the network, or homes "
                           "or workplaces off the car network)")
    (logger.warning if n_fallback else logger.info)(message)
    return counts


def validate_donor_min_effective_pool(value, key=KEY_DONOR_MIN_EFFECTIVE_POOL) -> float:
    """``key`` (default ``KEY_DONOR_MIN_EFFECTIVE_POOL``) as a float: a finite number > 0, else ValueError."""
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        as_float = float("nan")
    if isinstance(value, bool) or not np.isfinite(as_float) or as_float <= 0.0:
        raise ValueError(f"{key} must be a finite number > 0, got {value!r}")
    return as_float


def _require_donor_columns(hts_persons, *, needs_distance: bool = False,
                           distance_column: str = "commute_distance_km", extra_columns=()) -> None:
    """Raise ``ValueError`` when a column of :data:`DONOR_COLUMNS` (with ``needs_distance`` also
    ``distance_column``, and any of ``extra_columns``) is missing from the donor persons (ADR-0191)."""
    required = DONOR_COLUMNS + ((distance_column,) if needs_distance else ()) + tuple(extra_columns)
    missing = [c for c in required if c not in hts_persons.columns]
    if missing:
        raise ValueError(
            f"[incommuters] the donor persons lack {missing}; the in-commuter household comes from "
            f"the MiD donor household (braunschweig.data.hts.mid_donor.attach_donor_household and "
            f"attach_donor_draw_attributes, ADR-0191).")


def _check_commute_fallback(n, n_commute_fallback, commute_message) -> None:
    """Raise ``ValueError`` when most agents are on the commute fallback although the Gemeinden were supplied.

    Shared by the worker and the student in-commuter builder (ADR-0191), called once the agent commutes are
    measured and only when the Gemeinden were supplied: more than :data:`AGENT_COMMUTE_FALLBACK_RAISE_SHARE` of
    ``n`` agents on the fallback then means the Kreis keys of agents and Gemeinden do not match. From
    :data:`FALLBACK_RAISE_MIN_AGENTS` agents on; ``commute_message`` carries the primary/fallback rate.
    """
    if n >= FALLBACK_RAISE_MIN_AGENTS and n_commute_fallback / n > AGENT_COMMUTE_FALLBACK_RAISE_SHARE:
        raise ValueError(
            f"{commute_message}; above {100.0 * AGENT_COMMUTE_FALLBACK_RAISE_SHARE:.0f}% with the Gemeinden "
            f"supplied this is a broken Kreis key between the agents and the Gemeinden (ars5), not a few "
            f"Kreise without a Gemeinde.")


def _check_kreis_scale_fallback(n, report) -> None:
    """Raise ``ValueError`` when most agents have no INKAR scale although a scale table was supplied.

    Shared by the worker and the student in-commuter builder (ADR-0191), called with the sampler ``report`` once
    the donors are drawn and only when an INKAR table was supplied: more than
    ``donor_draw.KREIS_SCALE_FALLBACK_RAISE_SHARE`` of ``n`` agents without a Kreis scale
    (``report["n_without_kreis_scale"]``) means the Kreis keys of the INKAR frame and the origins do not match.
    From :data:`FALLBACK_RAISE_MIN_AGENTS` agents on.
    """
    if (n >= FALLBACK_RAISE_MIN_AGENTS
            and report["n_without_kreis_scale"] / n > _donor_draw.KREIS_SCALE_FALLBACK_RAISE_SHARE):
        raise ValueError(
            f"[incommuters] {report['n_without_kreis_scale']}/{n} agents have no INKAR scale for their origin "
            f"Kreis although a scale table was supplied, above "
            f"{100.0 * _donor_draw.KREIS_SCALE_FALLBACK_RAISE_SHARE:.0f}%: the Kreis key (ars5) of the INKAR frame "
            f"and of the in-commuter origins do not match.")


def _eligible_donors(commuter_donors, *, needs_distance: bool = False,
                     distance_column: str = "commute_distance_km"):
    """The commuter donors that can stand for an in-commuter household (ADR-0191, decision 3).

    Applied to the result of ``select_commuter_donors``, so the logged rates are over commuter donors (the student
    stage passes its student donors the same way, with ``distance_column="education_distance_km"``). Raises
    ``ValueError`` when a donor column is missing (:func:`_require_donor_columns`) or nobody is left. Excluded,
    each donor counted once under the first reason that applies: no household record (income, status, size or
    consumption units missing), a reporting day outside the model's weekday universe, a donor weight that is
    missing or not above 0, and with ``needs_distance`` a ``distance_column`` value that is not a finite number
    above 0 (no home-work or home-education leg). The count per reason and the primary share are logged; the log
    is a WARNING above :data:`DONOR_EXCLUDED_WARN_SHARE`.
    """
    hts_persons = commuter_donors
    _require_donor_columns(hts_persons, needs_distance=needs_distance, distance_column=distance_column)
    no_household = hts_persons[
        ["household_income_eur", "economic_status", "household_size", "consumption_units"]
    ].isna().any(axis=1)
    not_weekday = ~hts_persons["weekday_reporting_day"].fillna(False).astype(bool)
    weight = pd.to_numeric(hts_persons["donor_weight"], errors="coerce")
    no_weight = ~(weight > 0)
    if needs_distance:
        commute = pd.to_numeric(hts_persons[distance_column], errors="coerce")
        no_commute = ~(np.isfinite(commute) & (commute > 0))
    else:
        no_commute = pd.Series(False, index=hts_persons.index)
    reason_household = no_household
    reason_weekday = ~reason_household & not_weekday
    reason_weight = ~reason_household & ~reason_weekday & no_weight
    reason_commute = ~reason_household & ~reason_weekday & ~reason_weight & no_commute
    keep = ~(reason_household | reason_weekday | reason_weight | reason_commute)
    n, n_kept = len(hts_persons), int(keep.sum())
    excluded_share = (n - n_kept) / n if n else 0.0
    (logger.warning if excluded_share > DONOR_EXCLUDED_WARN_SHARE else logger.info)(
        "[incommuters] donor eligibility: primary %d/%d commuter donors (%.2f%%), excluded %d: "
        "%d without a household record, %d without a weekday reporting day, %d without a "
        "positive weight, %d without a commute distance", n_kept, n, 100.0 * n_kept / n if n else 0.0,
        n - n_kept, int(reason_household.sum()), int(reason_weekday.sum()), int(reason_weight.sum()),
        int(reason_commute.sum()))
    if n_kept == 0:
        raise ValueError(
            f"[incommuters] no eligible commuter donor: all {n} commuter donors are excluded (no household "
            f"record {int(reason_household.sum())}, no weekday reporting day {int(reason_weekday.sum())}, no "
            f"positive weight {int(reason_weight.sum())}, no commute distance {int(reason_commute.sum())}); "
            f"check the donor columns of braunschweig.data.hts.mid_donor.")
    return hts_persons[keep].reset_index(drop=True)


def _agent_commute_km(home_x, home_y, work_x, work_y, has_real_home, orig_ars, gemeinden, detour_factor):
    """Routed commute length (km) per agent, the length its MiD donor is matched on (ADR-0191, decision 4).

    The origin of an agent is its home where ``has_real_home`` (a real in-ring Gemeinde point); else the
    population-weighted mean (``ewz``) of the representative points of the Gemeinden of its origin Kreis
    (``gemeinden``: ``ars5``, ``ewz``, geometry in the metric CRS of the coordinates). FALLBACK: for an
    origin Kreis without Gemeinde rows, or without ``gemeinden``, the origin is the agent's own home point
    (road gate or station, a lower bound of the commute); those agents are counted. The commute is
    ``detour_factor`` times the straight-line distance origin -> work.

    Returns ``(commute_km, n_fallback)``; ``n_fallback`` counts only agents without a real home.
    """
    home_x = np.asarray(home_x, dtype=float)
    home_y = np.asarray(home_y, dtype=float)
    has_real_home = np.asarray(has_real_home, dtype=bool)
    origin_x, origin_y = home_x.copy(), home_y.copy()
    centre = {}
    if gemeinden is not None and len(gemeinden):
        points = gemeinden.geometry.representative_point()
        ewz = gemeinden["ewz"].to_numpy(dtype=float)
        px, py = points.x.to_numpy(dtype=float), points.y.to_numpy(dtype=float)
        # A Gemeinde without a finite representative point (empty geometry) or population is left out: a NaN
        # would poison the sum, a 0 coordinate would pull the Kreis centre towards the origin.
        usable = np.isfinite(px) & np.isfinite(py) & np.isfinite(ewz) & (ewz > 0)
        frame = pd.DataFrame({"ars5": gemeinden["ars5"].astype(str).to_numpy()[usable],
                              "wx": (ewz * px)[usable], "wy": (ewz * py)[usable], "ewz": ewz[usable]})
        frame = frame.groupby("ars5").sum()
        centre = dict(zip(frame.index, zip(frame["wx"] / frame["ewz"], frame["wy"] / frame["ewz"])))
    n_fallback = 0
    kreis = _incommuter_kreis_ags5(orig_ars)    # the key of the donor sampler
    for i in np.flatnonzero(~has_real_home):
        found = centre.get(kreis[i])
        if found is None:
            n_fallback += 1
        else:
            origin_x[i], origin_y[i] = found
    commute_km = float(detour_factor) * straight_line_distance_km(origin_x, origin_y, work_x, work_y)
    return commute_km, n_fallback


def direct_ride_stops(routes, stop_kreis, zgb_kreise):
    """Per source Kreis, the transit stops offering a one-seat ride into ZGB.

    A route gives a one-seat ride into the region if it serves at least one stop in
    a ZGB Kreis. Every NON-ZGB stop on such a route is an entry stop for its source
    Kreis -- a PT in-commuter from that Kreis can board there and reach ZGB without
    transferring. (Rail and bus are treated identically; the route mode is ignored
    here.)

    Args:
        routes: iterable of ``(mode, [stop_id, ...])`` transit routes (stop order).
        stop_kreis: mapping ``stop_id -> 5-digit Kreis ARS`` (None if unmapped).
        zgb_kreise: iterable of in-scope ZGB 5-digit Kreis ARS.

    Returns:
        dict ``{source_ars5: set(stop_id)}`` -- the entry stops per external Kreis.
    """
    zgb = {str(k) for k in zgb_kreise}
    entry: dict[str, set] = {}
    for _mode, stops in routes:
        kreise = [stop_kreis.get(s) for s in stops]
        if not any(k in zgb for k in kreise if k is not None):
            continue
        for stop_id, kreis in zip(stops, kreise):
            if kreis is not None and kreis not in zgb:
                entry.setdefault(kreis, set()).add(stop_id)
    return entry


def direct_ride_stop_stats(routes, stop_kreis, zgb_kreise, rail_like=RAIL_LIKE_MODES):
    """Per external entry stop, the connectivity it gets from ZGB-serving routes.

    A route is "ZGB-serving" if at least one of its stops maps to a ZGB Kreis (a
    one-seat, no-transfer ride into the region). For each ZGB-serving route, every
    NON-ZGB stop on it is an entry stop and receives:

      - ``n_zgb_routes`` += 1            -- the count of DISTINCT ZGB-serving routes
                                            passing through it, and
      - ``is_rail`` |= (mode in rail_like) -- whether ANY ZGB-serving route through it
                                            runs a regional-rail-like mode.

    These quantify how well-connected each one-seat entry stop is, so a PT in-commuter
    can prefer a regional-rail station / multi-line hub over a single low-frequency bus
    halt. (Legacy/debug helper: the production in-commuter PT path now places agents via
    ``braunschweig.data.cordon.pt_reachability``; this connectivity table is retained for
    ``scripts/extract_incommuter_pt_entry_stops.py`` and tests.) A stop appearing on the
    same physical line in
    several route variants is counted per route entry, matching the schedule's notion of
    distinct serving routes (frequency proxy).

    Args:
        routes: iterable of ``(mode, [stop_id, ...])`` transit routes (stop order).
        stop_kreis: mapping ``stop_id -> 5-digit Kreis ARS`` (None if unmapped).
        zgb_kreise: iterable of in-scope ZGB 5-digit Kreis ARS.
        rail_like: set of transport modes (lower-cased) treated as regional rail.

    Returns:
        dict ``{stop_id: {"n_zgb_routes": int, "is_rail": bool}}`` over entry stops.
    """
    zgb = {str(k) for k in zgb_kreise}
    rail = {str(m).strip().lower() for m in rail_like}
    stats: dict[str, dict] = {}
    for mode, stops in routes:
        kreise = [stop_kreis.get(s) for s in stops]
        if not any(k in zgb for k in kreise if k is not None):
            continue
        mode_is_rail = mode is not None and str(mode).strip().lower() in rail
        for stop_id, kreis in zip(stops, kreise):
            if kreis is not None and kreis not in zgb:
                stat = stats.setdefault(stop_id, {"n_zgb_routes": 0, "is_rail": False})
                stat["n_zgb_routes"] += 1
                stat["is_rail"] = stat["is_rail"] or mode_is_rail
    return stats


def build_pt_entry_stops(stops, routes, kreise, zgb_kreise):
    """PT entry stops per external source Kreis, as a tidy DataFrame.

    Maps each schedule stop to its Kreis by point-in-polygon against ``kreise``
    (GeoDataFrame [ars5, geometry]), then keeps the one-seat-to-ZGB entry stops via
    :func:`direct_ride_stops`.

    Args:
        stops: ``{stop_id: (x, y)}`` (from :func:`read_transit_stops_routes`).
        routes: list of ``(mode, [stop_id, ...])``.
        kreise: GeoDataFrame [ars5, geometry] (Kreis polygons, same CRS as stops).
        zgb_kreise: iterable of in-scope ZGB 5-digit Kreis ARS.

    Returns:
        DataFrame [source_ars5, stop_id, x, y, n_zgb_routes, is_rail], one row per
        external entry stop. ``n_zgb_routes`` is the number of distinct ZGB-serving
        routes through the stop and ``is_rail`` whether any of them is regional-rail-
        like (see :func:`direct_ride_stop_stats`); both quantify how well-connected the
        one-seat entry stop is so PT in-commuters can prefer rail / multi-line hubs.
    """
    ids = list(stops)
    pts = gpd.GeoDataFrame({"stop_id": ids},
                           geometry=[Point(stops[i]) for i in ids], crs=kreise.crs)
    joined = gpd.sjoin(pts, kreise[["ars5", "geometry"]], predicate="within", how="left")
    joined = joined.drop_duplicates(subset="stop_id")
    stop_kreis = dict(zip(joined["stop_id"], joined["ars5"]))
    entry = direct_ride_stops(routes, stop_kreis, zgb_kreise)
    stats = direct_ride_stop_stats(routes, stop_kreis, zgb_kreise)
    rows = []
    for ars5, stop_set in entry.items():
        for stop_id in stop_set:
            x, y = stops[stop_id]
            stat = stats.get(stop_id, {"n_zgb_routes": 0, "is_rail": False})
            rows.append((ars5, stop_id, x, y,
                         int(stat["n_zgb_routes"]), bool(stat["is_rail"])))
    return pd.DataFrame(
        rows, columns=["source_ars5", "stop_id", "x", "y", "n_zgb_routes", "is_rail"])


def assemble_incommuter_core_frames(person_ids, home_x, home_y, mid_x, mid_y,
                                    mid_location_ids, depart_home_s, arrive_mid_s,
                                    depart_mid_s, arrive_home_s, modes,
                                    crs, middle_purpose="work", *, repair_chronology=True):
    """Build the shared Home->MIDDLE->Home core frames (trips, activities,
    locations) for an in-commuter subpopulation. ``middle_purpose`` is "work" for
    SvB commuters and "education" for students. ``mid_location_ids`` are the unique
    per-agent middle-activity facility ids. Returns dict[trips, activities,
    locations]; ``trips['mode']`` is the per-agent mode repeated over the 2 legs."""
    # Complete any item-nonresponse in the donor timings BEFORE building trips + activities
    # so both frames share the same finite times -- a non-final activity without an end time
    # makes MATSim's PlanRouter abort ("undefined activity end time"). See impute_incommuter_times.
    depart_home_s, arrive_mid_s, depart_mid_s, arrive_home_s = impute_incommuter_times(
        depart_home_s, arrive_mid_s, depart_mid_s, arrive_home_s,
        middle_purpose=middle_purpose, repair_chronology=repair_chronology)
    trips = build_incommuter_trips(person_ids, depart_home_s, arrive_mid_s,
                                   depart_mid_s, arrive_home_s,
                                   middle_purpose=middle_purpose)
    trips["mode"] = np.repeat(np.asarray(modes), 2)
    activities = build_incommuter_activities(person_ids, depart_home_s, arrive_mid_s,
                                             depart_mid_s, arrive_home_s,
                                             middle_purpose=middle_purpose)
    locations = build_incommuter_locations(person_ids, home_x, home_y, mid_x, mid_y,
                                           mid_location_ids, crs)
    return {"trips": trips, "activities": activities, "locations": locations}


def build_incommuter_frames(flows, zgb_kreise, sampling_rate, gates, assignment,
                            zgb_work, mode_reference, hts_persons,
                            hts_trips, person_col, n_residents, n_resident_households,
                            rng, band_edges=MID_DISTANCE_EDGES, gate_speed_kmh=30.0,
                            detour_factor=ROUTED_DETOUR_FACTOR, pt_entry_stops=None,
                            commute_modes=("car", "pt"),
                            pt_transfer_penalty=0.5,
                            pt_gravity_beta=0.0,
                            inkar_income=None, data_path=None,
                            real_origin=False, gemeinden=None,
                            zgb_polygon=None, source_buffer_m=45000.0,
                            mode_balance=False,
                            mode_reference_by_bundesland=None,
                            repair_chronology=True,
                            pt_check=None,
                            time_bound_s=float(MAX_PLAN_TIME_SECONDS),
                            time_redraw_max_attempts=DEFAULT_TIME_REDRAW_MAX_ATTEMPTS,
                            pt_share_tolerance=DEFAULT_PT_SHARE_TOLERANCE,
                            rebalance_max_iterations=DEFAULT_REBALANCE_MAX_ITERATIONS,
                            donor_min_effective_pool=None,
                            gate_time_lookup=None, gate_time_factor=DEFAULT_GATE_TIME_FACTOR,
                            gate_time_max_fallback_share=DEFAULT_GATE_TIME_MAX_FALLBACK_SHARE,
                            gate_time_hourly_factors=None, home_gap_speed_kmh=None, work_gap_speed_kmh=None,
                            shift_days_enabled=False, resident_class_shares=None, workplace_places=None,
                            class_random_seed=None,
                            shift_donor_min_effective_pool=_incommuter_classes.DEFAULT_SHIFT_DONOR_MIN_EFFECTIVE_POOL,
                            shift_class_fallback_warn_share=_incommuter_classes.DEFAULT_FALLBACK_WARN_SHARE,
                            site_floor_shares=None, night_days_enabled=False, morning_departure_reference=None,
                            night_min_home_stay_s=_night_return.DEFAULT_MIN_HOME_STAY_S,
                            night_max_unplaced_share=_night_return.DEFAULT_MAX_UNPLACED_SHARE,
                            kba_bev_only=True, household_margins=False, powertrain_first=False,
                            euro_by_registration_year=False, max_ratio_to_registered=None,
                            holder_first=False, site_marque_share=None, area_age=False, car_matching=False,
                            day_reference=None, day_seed=None,
                            origin_weights=None, gate_beta=DEFAULT_HOME_GATE_WORK_SLOPE_PER_KM,
                            gate_capacity_exponent=1.0, home_random_seed=None,
                            home_rule_only_max_share=_home_choice.DEFAULT_RULE_ONLY_MAX_SHARE,
                            direct_home_work_time_enabled=False, national_gate_times=None, far_home_seed=None,
                            gate_time_choice_max_fallback_share=_gate_choice.DEFAULT_MAX_FALLBACK_SHARE):
    """Assemble every in-commuter frame.

    Returns a dict with keys persons, trips, activities, locations, vehicles,
    households, validation. Deterministic given ``rng``.

    Home activities are tagged ``outside`` (eqasim fixes their mode).  PT agents board
    at a real rail STATION drawn from their source Kreis's eligible stations (weighted
    by population+accessibility from :func:`~braunschweig.data.cordon.pt_reachability.weight_entry_stations`).
    Car agents board at the road gate (unchanged).

    If a PT agent's source Kreis has NO eligible rail station (the draw returns None),
    that agent is reassigned to ``"car"`` so it boards at its already-drawn road gate.
    This reassignment is done BEFORE trips/persons/vehicles are built, so ``mode``,
    ``car_availability``, and the vehicle list all reflect the final (post-reassignment)
    mode consistently.  The fallback rate is counted and logged (CLAUDE.md
    no-silent-fallback); a rate above 5 % triggers a WARNING prefix.

    ``pt_transfer_penalty`` is passed to
    :func:`~braunschweig.data.cordon.pt_reachability.weight_entry_stations` (default
    0.5): direct rail stations are preferred over one-transfer stations.

    ``pt_gravity_beta`` is the distance-decay slope (per km) passed to
    :func:`~braunschweig.data.cordon.pt_reachability.weight_entry_stations` (default
    0.0 = no gravity, backward-compatible).  The calling stage sets -0.05 (mirroring
    ``cordon_gravity_beta``) to prefer stations closer to ZGB.

    ``real_origin`` (default ``False``): when ``True``, agents whose origin Kreis has
    at least one Gemeinde representative point within ``zgb_polygon.buffer(source_buffer_m)``
    (the source-network ring) receive a real population-weighted home point drawn from
    those in-ring Gemeinden instead of the road gate / rail station.  The road gate
    drawn in step 1 is PRESERVED as the cordon-entry reference for timing (unless
    ``direct_home_work_time_enabled``) and the network entry point; only ``home_x/home_y`` and
    the validation ``entry_kind`` change.
    Far agents (no in-ring Gemeinde for their source Kreis) keep the existing gate-based
    or station-based placement unchanged.  When ``False`` (default) the function is
    byte-identical to the pre-4b behaviour: no additional rng draws are consumed and
    the result is identical for the same seed.

    ``gemeinden`` must be a GeoDataFrame ``[ars5, gem_ags, ewz, geometry]``
    (external Gemeinden with population, EPSG:25832).  Required when
    ``real_origin=True``.

    ``zgb_polygon`` must be the dissolved ZGB region polygon (EPSG:25832).
    Required when ``real_origin=True``.

    ``source_buffer_m``: source-network ring radius in metres (default 45000).
    A Gemeinde representative point is in-ring iff it lies within
    ``zgb_polygon.buffer(source_buffer_m)``.

    ``mode_balance`` (default ``False``): when ``True``, the Mikrozensus-drawn modes are
    passed through :func:`~braunschweig.data.cordon.mode_balancer.balance_incommuter_modes`
    BEFORE the PT station placement step.  The balancer enforces the hard constraint (every
    PT agent must have ``can_board_pt=True``) while conserving the global PT count by
    promoting an equal number of reachable car agents to PT.  This means a balanced PT
    agent is guaranteed to find a station in the subsequent draw (no more silent PT->car
    inside the station step).  When ``False`` (default), the legacy lossy behaviour is
    preserved: PT agents from rail-less Kreise are silently reassigned to car at the
    station draw step (byte-identical to the pre-balancer behaviour for the same seed).
    The balancer logs its stats (n_pt_target, n_forced, n_promoted, residual) and warns
    if the residual > 0 (rail access too scarce to fully restore the target).

    ``pt_check`` (default ``None``: no check, byte-identical): a
    :class:`~braunschweig.synthesis.incommuter_pt_connections.PtCheck`. Then, after the
    donor times are imputed, every day whose return arrival is after ``pt_check.bound_s``
    first moves earlier as a whole (the rule of the population writer's day-end margin,
    ``day_end_margin.late_day_shift_s``), and the pt days are checked against the
    timetable and resolved by ``incommuter_pt_connections.resolve_pt_days`` (#488): a
    shifted day keeps its durations; a far pt in-commuter (not a real in-ring origin)
    whose day no shift serves then tries up to ``pt_check.station_candidates - 1`` other
    stations of its source Kreis in weight order (#467) and boards at the first connected
    one; one without any connection drives and boards at its road gate (real in-ring
    origins keep their home), exactly like the pt in-commuters without a station above
    (the day-bound shift itself always runs, with or without a check). The frames then
    carry the report under ``pt_connection``.

    The effective day bound is ``time_bound_s``, or ``min(time_bound_s, pt_check.bound_s)`` when a check is given:
    the donor re-draw and the whole-day shift never use a later bound than the check, so a direct caller with a
    29 h ``PtCheck`` and the default 30 h ``time_bound_s`` still moves the 29-30 h days (the #488 trap). The frames
    always carry the re-draw and shift counts under ``day_bound`` (n, n_redrawn, n_attempts_max, n_unfit, bound_s,
    n_days_moved, n_still_late), with and without a check.

    With ``mode_balance`` AND ``pt_check`` the pt count is then pulled back towards the
    balancer's Mikrozensus target (#467, owner decision; global, not per Bundesland) by
    :func:`~braunschweig.data.cordon.mode_balancer.rebalance_with_timetable`: car
    in-commuters with ``can_board_pt`` that the check did not switch to car are drawn for a
    promotion attempt by pt propensity; a far agent draws an entry station (``sample_pt_station_per_agent``),
    an in-ring one keeps its home; the home departure follows the new access distance, and the
    day must pass the same chain WITHOUT the switch to car (connection_found, day_shifted,
    station_redrawn). Only a connected attempt becomes pt; an attempt without a connection stays car
    at its road gate and leaves the pool. Up to ``rebalance_max_iterations`` rounds, until the pt count is at least
    ``(1 - pt_share_tolerance)`` times the target. The frames carry the stats and the actions
    of the promotion attempts under ``pt_rebalance`` (kept apart from ``pt_connection``, whose
    rates are over the original pt days only).

    The donors (``hts_persons``) must carry :data:`DONOR_COLUMNS`: the household of an in-commuter
    is its donor household (ADR-0191); a missing column raises, there is no constant fallback.

    ``donor_min_effective_pool`` (default ``None``: no distance matching, every donor can be drawn; unit tests):
    the smallest effective size (Kish) of the commute-distance window an agent's donor is drawn from. Set, the
    donors must also carry ``commute_distance_km``. The donor is drawn by ``donor_draw.KreisDonorSampler``
    (MiD weight, commute window, tilt to the INKAR level of the origin Kreis, ``inkar_income``); the frames
    carry its report under ``donor_draw``. The agent commute is measured before the pt station re-draw and the
    re-balancing, so a later mode switch or station change does not change the donor.

    ``gate_time_lookup`` (default ``None``: the rule of thumb, byte-identical to the frames before ADR-0217): a
    :class:`~braunschweig.data.cordon.network_times.GateTimeLookup`. It is asked once, right after the workplace
    draw, for the free-flow time of every agent from its gate to its workplace (it draws no random number, so the
    gates and workplaces are the same with and without it). Every home departure of an agent who drives then uses
    ``gate_time_factor`` x that time for the part inside the region (:func:`home_departure_s` ``inside_time_s``): the
    first timing, the donor re-draws, and the switch from pt to car of the timetable check; an agent whose final
    entry mode is pt keeps the rule of thumb (a promotion to pt recomputes its departure under it). Where the lookup
    has no time (``snap_too_far``, ``unreachable``) the rule of thumb stands; the rate among the driving agents is
    logged and above ``gate_time_max_fallback_share`` raises (:func:`check_gate_time_fallback`). With ``real_origin``
    the lookup is also asked once, after the real-origin override, for the free-flow time from each real in-ring home
    to its gate (``evaluate_outside``); the same driving agents and branches then use ``gate_time_factor`` x that time
    for the home -> gate part (``outside_time_s``; one factor for both parts), with its own fallback count under the
    same limit. ``gate_time_hourly_factors`` (24 factors; default ``None``: no time-of-day surcharge) multiplies every
    network part by the factor of the hour of the work arrival being timed (:func:`home_departure_s`), at every call
    site. The frames then carry the per-agent pairs under ``gate_times`` (``GATE_TIMES_COLUMNS``, with the applied
    ``hourly_factor``) and the counts under ``gate_time`` (the outside part under ``gate_time["outside"]``, the factor
    table and the driving agents per factor value). ``home_gap_speed_kmh`` (required with a lookup and
    ``real_origin``): the ring speed v_ring at which the gap from a real home to its snap link is timed (times
    ``detour_factor``; neither ``gate_time_factor`` nor the surcharge apply to the gap). ``work_gap_speed_kmh``
    (required with a lookup): the region speed v_region at which the gap from a workplace to its snap link is timed,
    by the same rule; the kept pairs carry the gap as ``work_gap_m``.

    ``direct_home_work_time_enabled`` (default ``False``: the departures over the gate, identical to the frames before the
    switch; no effect without ``gate_time_lookup`` or ``real_origin``): an agent with a real in-ring home who drives
    departs by the network time of its direct way home -> workplace (``GateTimeLookup.evaluate_direct``, ADR-0262), with
    the same factor and hourly surcharge and both access gaps, at every call site above; a night day takes it for its
    morning trip too, which has the travel time of the evening trip. FALLBACK: without a direct time the two parts over
    the gate stand; the rate among the driving agents with a real home is logged, kept under ``gate_time["direct"]`` and
    above ``gate_time_max_fallback_share`` raises. The pairs then carry :data:`DIRECT_TIME_COLUMNS`. The counts of the two
    parts over the gate keep covering every driver, also those on the direct way. Gates, modes, the mode distance (gate ->
    workplace) and the agents who end on public transport are unchanged; no random number is drawn for it.

    The persons frame carries ``work_location_id``: the id of the agent's workplace in ``zgb_work`` (the link to its
    place and site); the MATSim facility of the agent keeps its own ``ic_work_<person_id>`` id.

    ``shift_days_enabled`` (default ``False``: one donor pool, no allocation; the frames differ from the frames before
    the switch only by ``work_location_id``): early and late days like the residents at the same kind of place
    (ADR-0219, decision 14). Then ``resident_class_shares`` (the frame of
    ``incommuter_classes.resident_class_shares``), ``workplace_places`` (the frame of the places stage, a row per
    workplace of ``zgb_work``) and ``class_random_seed`` are required, and the donor trips need ``to_own_workplace``.
    Each agent gets one class (early, late, other) from the joint allocation per realised workplace district
    (``incommuter_classes.allocate_incommuter_classes``) right after the workplace draw, and its donor is drawn from
    the pool of that class (``incommuter_classes.donor_pools``): one ``KreisDonorSampler`` per pool, ``other`` with
    ``donor_min_effective_pool``, ``early`` and ``late`` with ``shift_donor_min_effective_pool``. A re-drawn day keeps
    its class. An empty pool of an allocated class raises. The frames carry the report under ``shift_classes``: per
    realised workplace district (:data:`DISTRICT_BASIS`) and class the expectation, the allocated number, the number
    the drawn donors emit before any imputation (equal by the pool invariant, checked; a day without a finite work
    time is :data:`UNREADABLE_CLASS` and breaks it) and the number of the final plans (re-classified after every
    repair), the transitions between the last two, the priors, the donor pools, the window and whole-pool draws, the
    commute length of agents and drawn donors per class and the agents per requested and realised district. With the
    switch on and no agent in the sample the persons frame still carries an empty ``work_location_id`` and the report
    is written with zero counts.

    ``site_floor_shares`` (default ``None``; ``site_floors.site_floor_shares``, only read with ``shift_days_enabled``):
    the agents at a documented shift site take at least the floor share of the site as the share of ``early`` and of
    ``late`` (``incommuter_classes.expected_class_counts``; ADR-0225). The report then also holds ``floor_sites`` (per
    site and class: agents, expected by the residents' mix, expected with the floor, allocated, final) and
    ``site_floor_raise`` (the cells and agents the floor raises, per class) and ``site_floor_coverage`` (the agents at
    floor sites and the listed sites without an agent). Without it the frames are those of the residents' mix alone.

    ``night_days_enabled`` (default ``False``: the frames above, byte-identical to the frames before the switch; needs
    ``shift_days_enabled``): night days for commuters from outside (issue #709, owner's decision of 10 December 2026).
    The allocation and the donor pools take the class ``evening`` (``incommuter_classes``, whose module docstring
    owns the share and pool rules; the evening pool uses ``shift_donor_min_effective_pool``). A night agent's day has
    the residents' form of ADR-0219 decision 13 (``plans.build_incommuter_night_frames``): work until the morning
    departure, home, work from the evening arrival. The evening arrival is the donor's; the evening departure from home
    is that arrival minus the travel time of the four-time days (:func:`home_departure_s`: the network time for a
    driver where the lookup has one, the rule of thumb otherwise). The morning departure is drawn from
    ``morning_departure_reference`` (``night_return.load_reference``) by ``night_return.draw_departure``, cut so that
    the morning arrival (departure + the same travel time) plus ``night_min_home_stay_s`` lies at or before the
    evening departure; one generator per agent (``random_seed`` = ``class_random_seed`` +
    :data:`NIGHT_MORNING_SEED_OFFSET`, keyed by the person id). Both trips run between the same home point (the gate,
    station or real origin of the agent) and the workplace. FALLBACK: where no second of the table fits, the morning
    departure is the latest second that keeps the minimum stay (earlier than every SrV departure); counted, logged as a
    rate over the night agents (a warning from the first one) and above ``night_max_unplaced_share`` (the residents'
    ``morning_return_max_unplaced_share``) the stage stops; an evening departure before the minimum stay can be met at
    all raises. The four time arrays are trip-wise for a night day (home -> work in ``depart_home``/``arrive_work``),
    so the day-end shift and the timetable check read its first departure and last arrival from the morning and the
    evening trip; a night day takes no part in the station re-draw nor in the pt promotions of the re-balancing, and
    one switched to car is timed again (evening departure, then the morning draw). A night day the timetable check
    moves as a whole keeps its durations; the days it moves out of the evening window or out of the SrV departure
    range are counted (``night_days``) and logged as rates over the night agents. The time imputation runs on the
    other days only. The validation frame gains ``day_kind`` (``day``/``night``) and the report ``night_days``.

    ``origin_weights`` (default ``None``: the frames above, byte-identical to the frames before the switch; needs
    ``real_origin`` and ``home_random_seed``): an ``incommuter_home_choice.OriginWeights`` (ADR-0261). Then the home
    of an agent with a Gemeinde in the ring is drawn right after the workplace, from the Gemeinde of the realised
    workplace (:func:`_workplace_ags8`), and its entry gate from home and workplace with ``gate_beta`` (the slope per
    km of the way home - gate - workplace, :data:`KEY_HOME_GATE_WORK_SLOPE_PER_KM`) and ``gate_capacity_exponent``
    (the exponent of the gate stage). Every later step sees that gate. An agent without a Gemeinde in the ring keeps the
    gate drawn from its Kreis, with the slope of the gate stage (fallback), unless ``national_gate_times`` is given. More than ``home_rule_only_max_share``
    of the homes without rows of the weight table raise (``incommuter_home_choice.draw_homes``). Homes and gates come from
    their own generator; the Kreis gates and the workplaces are the same with and without. The frames carry the
    counts of ``incommuter_home_choice.draw_homes`` and ``detour_share_above_1_5`` (:func:`_detour_share`) under
    ``home_choice``; they cover all registered employees, also those the day rates later keep from travelling.

    ``national_gate_times`` (default ``None``; ``braunschweig.data.cordon.gate_times.GateTimes``, not the per-agent frame
    ``gate_times`` of the result): an agent without a Gemeinde in the ring takes the gate with the shortest car time there and
    back (ADR-0322). A Gemeinde of its Kreis, drawn by population from an own generator seeded with ``far_home_seed``,
    stands for its home and is used for nothing else. FALLBACK: the gate drawn from the Kreis, for an agent without a
    time or whose Kreis has no Gemeinde; above ``gate_time_choice_max_fallback_share`` the function raises. The counts
    are under ``gate_choice``.

    ``holder_first`` (default ``False``; no effect without ``data_path``), ``site_marque_share``, ``area_age`` and
    ``car_matching``: see :func:`build_incommuter_fleet`, which gets the realised workplace district, the commute length of the
    donor match and the site of the workplace. The length is also measured where the donors need none. ``site_marque_share``
    needs ``workplace_places``, which switches nothing else on. Only the cars, their types and the report ``fleet`` change;
    under ``holder_first.commute`` it counts the agents and those whose length is the fallback on the gate or station.
    """
    if origin_weights is not None and (not real_origin or home_random_seed is None):
        raise ValueError("build_incommuter_frames: origin_weights needs real_origin and home_random_seed (the homes are "
                         "drawn inside the ring, from their own generator)")
    if shift_days_enabled and (resident_class_shares is None or workplace_places is None or class_random_seed is None):
        raise ValueError("build_incommuter_frames: shift_days_enabled needs resident_class_shares, workplace_places "
                         "and class_random_seed")
    if holder_first and site_marque_share is not None and workplace_places is None:
        raise ValueError("build_incommuter_frames: site_marque_share needs workplace_places (the site of the workplaces)")
    night = bool(night_days_enabled)
    if night:
        if not shift_days_enabled:
            raise ValueError("build_incommuter_frames: night_days_enabled needs shift_days_enabled (the night class is "
                             "one of the classes of the commuters from outside)")
        if morning_departure_reference is None:
            raise ValueError("build_incommuter_frames: night_days_enabled needs morning_departure_reference "
                             "(night_return.load_reference)")
        morning_departure_reference = _night_return.check_reference(morning_departure_reference)
        night_min_home_stay_s, night_max_unplaced_share = validate_night_limits(night_min_home_stay_s,
                                                                                night_max_unplaced_share)
    if gate_time_lookup is not None:
        gate_time_factor = validate_gate_time_factor(gate_time_factor)
        if not (work_gap_speed_kmh is not None and work_gap_speed_kmh > 0):
            raise ValueError("build_incommuter_frames: work_gap_speed_kmh (the region speed v_region, km/h) must be > 0 "
                             "to time the access gap of workplaces with the network gate time")
    if gate_time_hourly_factors is not None:
        gate_time_hourly_factors = validate_gate_time_hourly_factors(gate_time_hourly_factors)
    if gate_time_lookup is not None and real_origin and not (home_gap_speed_kmh is not None and home_gap_speed_kmh > 0):
        raise ValueError("build_incommuter_frames: home_gap_speed_kmh (the ring speed v_ring, km/h) must be > 0 to time "
                         "the access gap of real homes with the network gate time")
    direct_way = bool(direct_home_work_time_enabled) and gate_time_lookup is not None and bool(real_origin)
    needs_distance = donor_min_effective_pool is not None
    _require_donor_columns(hts_persons, needs_distance=needs_distance)    # fail fast, before any work
    inbound = select_inbound_flows(flows, zgb_kreise, in_ring_kreise=set(assignment["ars5"]))
    # OD validation target for the per-run cordon analysis (#134): the full-population
    # BA inbound SvB flow per external source Kreis, direction "ein". Derived from the
    # SAME select_inbound_flows frame the agents are expanded from, so the downstream
    # realized-vs-target check (od_deviation_vs_target) is a consistency / coverage
    # check rather than an independent validation. Schema [ars5, direction, n_target].
    od_target = (
        inbound.groupby("orig_ars", as_index=False)["flow"].sum()
        .rename(columns={"orig_ars": "ars5", "flow": "n_target"})
    )
    od_target["direction"] = "ein"
    od_target = od_target[["ars5", "direction", "n_target"]]
    agents = expand_to_agents(inbound, sampling_rate)
    n = len(agents)
    if n == 0:
        frames = _empty_frames(zgb_work.crs, bound_s=time_bound_s)
        if gate_time_lookup is not None:
            # The network model is on: the header-only pairs file and zero counts (no rate), so the check against
            # the final network finds its input also for a sample without in-commuters (ADR-0217, decision 7).
            empty = pd.DataFrame({column: pd.Series(dtype=object) for column in
                                  GATE_TIMES_COLUMNS + (DIRECT_TIME_COLUMNS if direct_way else [])})
            no_agent = np.zeros(0, dtype=bool)
            frames["gate_time"] = _gate_time_counts(
                empty, np.zeros(0, dtype=object), no_agent, no_agent, np.zeros(0), gate_time_factor=gate_time_factor,
                gate_time_hourly_factors=gate_time_hourly_factors,
                gate_time_max_fallback_share=gate_time_max_fallback_share)
            frames["gate_times"] = empty
        if shift_days_enabled:
            # The enabled schema without agents: the documented workplace column (typed, zero rows) and a zero-count
            # report, so selecting the column works and the saved report tells an enabled empty run from a disabled
            # one.
            frames["persons"] = frames["persons"].assign(work_location_id=pd.Series(dtype=object))
            frames["shift_classes"] = _empty_shift_class_report(
                shift_class_fallback_warn_share, site_floor_shares=site_floor_shares,
                night_limits=(night_min_home_stay_s, night_max_unplaced_share) if night else None)
        if night:
            frames["validation"] = frames["validation"].assign(day_kind=pd.Series(dtype=object))
        if national_gate_times is not None:
            frames["gate_choice"] = _gate_choice.empty_counts()
        if origin_weights is not None:
            frames["home_choice"] = {"official": 0, "fitted": 0, "rule_only": 0, "far": 0,
                                     "detour_share_above_1_5": None}
        if day_reference is not None:
            worker_days.apply(frames, [], [], day_reference, day_seed)
        return frames

    ids = make_incommuter_ids(n, n_residents, n_resident_households)
    person_ids = ids["person_id"].to_numpy()
    orig_ars = agents["orig_ars"].to_numpy()

    # 1) gate per agent (gravity); home coords = gate point.
    gate_ids = sample_gate_per_agent(orig_ars, assignment, rng, weight_col="inbound")
    gate_geom = gates.set_index("gate_id").geometry
    gate_x = np.array([gate_geom[g].x for g in gate_ids], dtype=float)
    gate_y = np.array([gate_geom[g].y for g in gate_ids], dtype=float)

    # 2) workplace inside the destination ZGB Kreis (employment-weighted); the pool
    # location_id is discarded -- in-commuters get their own unique work facility id.
    # n_work_fallback: in-commuters that fell back to the whole-ZGB pool (logged).
    work_x, work_y, work_location_ids, _n_work_fallback = _sample_workplaces(
        agents["dest_ars"].to_numpy(), zgb_work, rng)
    requested_district = agents["dest_ars"].astype(str).to_numpy()
    realised_district = _realised_districts(work_location_ids, zgb_work)

    # 2') Home from the workplace, then the gate from both (ADR-0261), from their own generator. Before everything that
    # reads the gate (network time, mode distance, access way), so no later step sees the gate of the Kreis.
    home_choice = None
    if origin_weights is not None:
        home_rng = np.random.default_rng([int(home_random_seed), HOME_CHOICE_SEED_OFFSET])
        origin_x, origin_y, has_origin, home_choice = _home_choice.draw_homes(
            orig_ars, _workplace_ags8(work_location_ids, zgb_work), work_x, work_y, gemeinden, zgb_polygon,
            source_buffer_m, _weights_for_region(origin_weights, zgb_kreise, gemeinden, zgb_polygon, source_buffer_m),
            home_rng, max_rule_only_share=home_rule_only_max_share,
            # The table has no rows for homes inside its own region. A run on part of the region has such homes: the
            # Kreise it leaves out lie outside then, most of the in-commuters of a single Kreis live there.
            kreise_without_rows=frozenset(origin_weights.table["dest_ags"].str[:5]))
        gate_ids = np.asarray(gate_ids, dtype=object)
        gate_ids[has_origin] = _home_choice.draw_gates(
            origin_x[has_origin], origin_y[has_origin], work_x[has_origin], work_y[has_origin], gates, gate_beta,
            gate_capacity_exponent, home_rng)
        gate_x = np.array([gate_geom[g].x for g in gate_ids], dtype=float)
        gate_y = np.array([gate_geom[g].y for g in gate_ids], dtype=float)
        n_from_home = int(has_origin.sum())
        logger.log(
            logging.WARNING if (n - n_from_home) / n > HOME_CHOICE_FAR_WARN_SHARE else logging.INFO,
            "[braunschweig.incommuters] entry gate: from home and workplace (primary) %d/%d (%.1f%%), %s (no "
            "Gemeinde in the ring) %d (%.1f%%)", n_from_home, n, 100.0 * n_from_home / n,
            "from the home Kreis, fallback" if national_gate_times is None else "by travel time in the next step",
            n - n_from_home, 100.0 * (n - n_from_home) / n)

    # 2'') Gate of the persons from beyond the ring by travel time on the nationwide network (ADR-0322). The gate drawn from
    # the Kreis in step 1 stays for a person without a time. Own generator. The mode draw below reads the distance from the
    # gate, so it gives other persons the car, also in the ring.
    gate_choice = None
    if national_gate_times is not None:
        far = np.flatnonzero(~has_origin) if origin_weights is not None else np.flatnonzero(
            _far_from_ring(orig_ars, gemeinden, zgb_polygon if real_origin else None, source_buffer_m))
        gate_ids = np.asarray(gate_ids, dtype=object)
        # NaN for a home Kreis without a Gemeinde: such a person counts as a fallback in the rate and its limit.
        far_x, far_y, _known = _gate_choice.draw_homes_by_population(
            orig_ars[far], gemeinden, np.random.default_rng([int(far_home_seed), FAR_HOME_SEED_OFFSET]))
        gate_ids[far], gate_choice = _gate_choice.choose(
            national_gate_times, np.column_stack([far_x, far_y]), np.column_stack([work_x, work_y])[far],
            lambda rows: gate_ids[far[rows]], max_fallback_share=gate_time_choice_max_fallback_share,
            label="in-commuters from beyond the ring")
        gate_x = np.array([gate_geom[g].x for g in gate_ids], dtype=float)
        gate_y = np.array([gate_geom[g].y for g in gate_ids], dtype=float)

    # 2a) Free-flow network time gate -> workplace (ADR-0217), one call for all agents, no rng draw. ``inside_net_s``
    # is the in-region travel time a driving agent's home departure uses (NaN: no time, the rule of thumb stands; 3f
    # puts the direct way from a real home in its place).
    gate_time_details = None
    inside_net_s = None
    inside_gap_km = None
    if gate_time_lookup is not None:
        gate_time_details = gate_time_lookup.evaluate(np.asarray(gate_ids, dtype=object), work_x, work_y)
        inside_net_s = gate_time_factor * gate_time_details["time_s"].to_numpy(dtype=float)
        # The link -> workplace gap is timed at v_region where the network time is used (not scaled, not surcharged).
        inside_gap_km = np.where(np.isnan(inside_net_s), np.nan,
                                 gate_time_details["gap_m"].to_numpy(dtype=float) / 1000.0)

    # 3) fixed mode from the Mikrozensus reference by commute-distance band (gate->work).
    # Cross-cordon commuters realistically use only car or PT -- walk/bike over the
    # cordon are negligible, so the reference is restricted to ``commute_modes`` (the
    # dropped probability mass is redistributed proportionally; see restrict_to_modes).
    dist_km = straight_line_distance_km(gate_x, gate_y, work_x, work_y)
    restricted_national = restrict_to_modes(mode_reference, allowed=commute_modes)
    band_fn = lambda d: route_distance_band(d, detour_factor=detour_factor, edges=band_edges)

    # Per-agent restricted mode reference (#129).  Default (mode_reference_by_bundesland
    # is None): every agent uses the single national reference and the region-neutral
    # assign_fixed_mode is called -> byte-identical to the pre-#129 behaviour.  When a
    # per-Bundesland reference dict is supplied, each agent is assigned the restricted
    # reference of its origin Bundesland (first 2 ARS digits), falling back to the
    # national reference (observably, logged) for any Bundesland absent from the dict.
    if mode_reference_by_bundesland is None:
        restricted_reference = restricted_national
        agent_references = None
        modes_mikro = list(assign_fixed_mode(dist_km, restricted_reference, band_fn, rng))
    else:
        restricted_by_bl = {
            bl: restrict_to_modes(ref, allowed=commute_modes)
            for bl, ref in mode_reference_by_bundesland.items()
        }
        agent_bl = [bundesland_of_ars(a) for a in orig_ars]
        agent_references = [
            restricted_by_bl.get(bl, restricted_national) for bl in agent_bl
        ]
        n_fallback = sum(1 for bl in agent_bl if bl not in restricted_by_bl)
        if n:
            share = 100.0 * n_fallback / n
            level = "WARNING: " if share > 5.0 else ""
            print(
                f"[braunschweig.incommuters] {level}per-Bundesland mode reference: "
                f"primary {n - n_fallback}/{n} ({100.0 - share:.1f}%), "
                f"national fallback {n_fallback} ({share:.1f}%) in-commuters had no "
                f"per-Bundesland reference for their origin Land -> national blend. A "
                f"high rate means a systematic ARS-prefix vs Bundesland-name key "
                f"mismatch.",
                flush=True,
            )
        modes_mikro = list(assign_fixed_mode_per_agent(
            dist_km, agent_references, band_fn, rng))

    # 3a) Mode balancer (flag-gated, default OFF via mode_balance=False).
    # When ON: pass Mikrozensus modes through balance_incommuter_modes so the global PT
    # count is conserved under the rail-access constraint.  The balancer:
    #   - Forces PT agents whose source Kreis has no rail station to car (hard constraint).
    #   - Promotes an equal number of reachable car agents back to PT (conservation).
    # A balanced PT agent is guaranteed can_board_pt=True, so the station draw below
    # always finds a station (no more silent PT->car inside the station placement step).
    # When OFF: the legacy list is used directly (byte-identical for same seed).
    #
    # can_board_pt: True if the agent's source Kreis has >=1 station in pt_entry_stops.
    # pt_propensity: per-agent P(pt | distance band) from the restricted reference.
    #   For each agent, this is the pt probability in its distance band (0.0 if the band
    #   has no pt or if pt is not in commute_modes).  Used to weight which car agents
    #   are promoted (higher propensity -> more likely to be promoted to PT).
    if mode_balance:
        _has_stations_schema = (
            pt_entry_stops is not None
            and len(pt_entry_stops) > 0
            and "source_ars5" in pt_entry_stops.columns
        )
        if _has_stations_schema:
            # Kreise that have at least one eligible rail station.
            _rail_kreise = set(pt_entry_stops["source_ars5"].astype(str))
        else:
            _rail_kreise = set()

        # Per-agent reachability: True iff source Kreis has a station.
        can_board_pt = np.array([str(a) in _rail_kreise for a in orig_ars], dtype=bool)

        # Per-agent PT propensity: P(pt | distance band) from the agent's restricted
        # reference (per-Bundesland when active, else the single national reference).
        pt_propensity = np.array([
            (agent_references[i] if agent_references is not None
             else restricted_reference).get(band_fn(d), {}).get("pt", 0.0)
            for i, d in enumerate(dist_km)
        ], dtype=float)

        modes_balanced, _bal_stats = balance_incommuter_modes(
            modes_mikro, can_board_pt, pt_propensity, rng)

        # Log balancer stats (CLAUDE.md no-silent-fallback).
        _n = len(modes_balanced)
        print(
            f"[braunschweig.incommuters] mode balancer: "
            f"mikrozensus_target {_bal_stats['n_pt_target']}/{_n} PT "
            f"({100.0 * _bal_stats['n_pt_target'] / _n:.1f}%), "
            f"forced_to_car {_bal_stats['n_forced_car']}, "
            f"promoted {_bal_stats['n_promoted']}, "
            f"final_pt {_bal_stats['n_pt_final']}/{_n} "
            f"({100.0 * _bal_stats['n_pt_final'] / _n:.1f}%), "
            f"residual {_bal_stats['residual']}",
            flush=True,
        )
        if _bal_stats["residual"] > 0:
            print(
                f"[braunschweig.incommuters] WARNING: mode balancer residual "
                f"{_bal_stats['residual']} -- rail access too scarce to fully restore "
                f"the Mikrozensus PT target; realized PT count is "
                f"{_bal_stats['n_pt_final']} vs target {_bal_stats['n_pt_target']}. "
                f"Check cordon_pt_gates coverage for the source Kreise.",
                flush=True,
            )
        modes = list(modes_balanced)
    else:
        # Legacy path: use the Mikrozensus draw directly (byte-identical for same seed).
        modes = modes_mikro

    # 3b) PT agents board at a real rail STATION drawn from their source Kreis's eligible
    # stations (population+accessibility weighted).  This decouples PT boarding from road
    # gates: a PT in-commuter is placed at a Bahnhof, not a motorway interchange.
    #
    # The new schema from the cordon_pt_gates stage is [source_ars5, stop_id, x, y, reach, ewz].
    # Guard: if pt_entry_stops is None/empty or lacks the required columns (legacy/empty
    # frames), the whole PT group is treated as having no eligible stations -> all
    # reassigned to car (road-gate path) with a WARNING logged.
    home_x = np.array(gate_x, dtype=float).copy()
    home_y = np.array(gate_y, dtype=float).copy()

    _has_new_schema = (
        pt_entry_stops is not None
        and len(pt_entry_stops) > 0
        and "reach" in pt_entry_stops.columns
        and "ewz" in pt_entry_stops.columns
    )

    if _has_new_schema:
        sample_pt_station_per_agent = _pt_reachability.sample_pt_station_per_agent
        weighted = _pt_reachability.weight_entry_stations(pt_entry_stops, transfer_penalty=pt_transfer_penalty,
                                         beta=pt_gravity_beta)
        # Build a coordinate lookup: stop_id -> (x, y) from the full pt_entry_stops table.
        _stop_xy = dict(zip(pt_entry_stops["stop_id"], zip(
            pt_entry_stops["x"].astype(float), pt_entry_stops["y"].astype(float))))
    else:
        weighted = None

    # Collect PT agent indices to process.
    pt_indices = [i for i, m in enumerate(modes) if m == "pt"]
    n_pt = len(pt_indices)
    n_pt_at_station = 0   # primary: placed at a real rail station
    n_pt_to_car = 0       # fallback: reassigned to car (no station in source Kreis)
    # The drawn station per agent, for the station re-draw of the timetable check (#467): its alternatives exclude it.
    pt_station_ids = np.full(n, None, dtype=object)

    if n_pt > 0 and weighted is not None:
        pt_orig_ars = [orig_ars[i] for i in pt_indices]
        station_draws = sample_pt_station_per_agent(pt_orig_ars, weighted, rng)
        for list_pos, i in enumerate(pt_indices):
            stop_id = station_draws[list_pos]
            if stop_id is not None and stop_id in _stop_xy:
                # PRIMARY: place PT agent at the drawn rail station.
                sx, sy = _stop_xy[stop_id]
                home_x[i] = sx
                home_y[i] = sy
                pt_station_ids[i] = stop_id
                n_pt_at_station += 1
            else:
                # FALLBACK: source Kreis has no eligible rail station; reassign to car so
                # the agent boards at its already-drawn road gate.  The home coords already
                # hold gate_x/gate_y (from the copy above), so no coordinate change needed.
                modes[i] = "car"
                n_pt_to_car += 1
    elif n_pt > 0:
        # No eligible stations at all (None, empty, or legacy frame): reassign all PT to car.
        for i in pt_indices:
            modes[i] = "car"
        n_pt_to_car = n_pt

    # Log the PT placement split (CLAUDE.md no-silent-fallback).
    if n_pt > 0:
        fallback_share = 100.0 * n_pt_to_car / n_pt
        warn = "WARNING: " if fallback_share > 5.0 else ""
        if n_pt_to_car > 0:
            print(
                f"[braunschweig.incommuters] {warn}PT station placement: "
                f"primary (rail station) {n_pt_at_station}/{n_pt} "
                f"({100.0 * n_pt_at_station / n_pt:.1f}%), "
                f"fallback (reassigned to car) {n_pt_to_car}/{n_pt} "
                f"({fallback_share:.1f}%). A high fallback rate means many PT-demand "
                f"Kreise lack a reachable rail entry station -- check the cordon_pt_gates "
                f"stage and the cordon_pt_max_station_distance_km setting.",
                flush=True,
            )
        else:
            print(
                f"[braunschweig.incommuters] PT station placement: "
                f"all {n_pt}/{n_pt} PT agents placed at rail stations (fallback 0.0%).",
                flush=True,
            )

    # modes is now the FINAL mode list (post PT->car reassignment where needed).
    modes = np.asarray(modes)

    # 3d) Real in-ring origin override (flag-gated, default OFF).
    # When ON: agents whose source Kreis has at least one Gemeinde representative
    # point within the source-network ring (zgb_polygon.buffer(source_buffer_m))
    # get their home_x/home_y replaced by a real population-weighted Gemeinde
    # point drawn from those in-ring Gemeinden.  The road GATE drawn in step 1 (or 2')
    # is preserved (it is the cordon-entry reference for timing and network
    # entry).  Far agents keep their existing home_x/home_y unchanged.
    # IMPORTANT: this entire block is inside the ``if real_origin:`` branch so
    # the rng stream is UNCHANGED when the flag is OFF (byte-identical guarantee).
    is_in_ring = None  # None means flag is OFF; set to bool array when ON.
    if real_origin:
        if home_choice is not None:
            hx, hy, is_in_ring = origin_x, origin_y, has_origin      # drawn in step 2'
        else:
            hx, hy, is_in_ring = _homes_by_population(orig_ars, inbound, gemeinden, zgb_polygon, source_buffer_m, rng)
        # Override home coordinates for in-ring agents (both car and PT).
        home_x = np.where(is_in_ring, hx, home_x)
        home_y = np.where(is_in_ring, hy, home_y)
        # Log in-ring vs far split (CLAUDE.md no-silent-fallback).
        n_in_ring = int(is_in_ring.sum())
        n_far = int((~is_in_ring).sum())
        n_total = len(is_in_ring)
        print(
            f"[braunschweig.incommuters] real-origin override: "
            f"in-ring primary {n_in_ring}/{n_total} "
            f"({100.0 * n_in_ring / n_total:.1f}%), "
            f"far gate/station fallback {n_far} "
            f"({100.0 * n_far / n_total:.1f}%)",
            flush=True,
        )

    # 3c) OUTSIDE access distance home->gate: the non-simulated portion of the trip.
    # The agent enters the simulated network at the gate; the home->gate leg (0 for
    # car, where home == gate; the boarding-stop->gate access for PT) is teleported
    # at the gate speed. The inside gate->work leg (dist_km) is simulated by MATSim.
    home_to_gate_km = straight_line_distance_km(home_x, home_y, gate_x, gate_y)

    # 3e) Free-flow network time real home -> gate (ADR-0217, outside part), only for real in-ring origins and only
    # with the lookup; no rng draw. NaN for a gate entry (home == gate) or without a time (the rule of thumb stands).
    outside_details = None
    outside_net_s = None
    outside_gap_km = None
    if gate_time_lookup is not None and is_in_ring is not None:
        outside_details = pd.DataFrame({"time_s": np.full(n, np.nan), "reason": np.full(n, None, dtype=object),
                                        "snap_link_id": np.full(n, None, dtype=object), "gap_m": np.full(n, np.nan)})
        in_ring_positions = np.flatnonzero(is_in_ring)
        if len(in_ring_positions):
            found = gate_time_lookup.evaluate_outside(np.asarray(gate_ids, dtype=object)[in_ring_positions],
                                                      home_x[in_ring_positions], home_y[in_ring_positions])
            for column in ("time_s", "reason", "snap_link_id", "gap_m"):
                outside_details.loc[in_ring_positions, column] = found[column].to_numpy()
        outside_net_s = gate_time_factor * outside_details["time_s"].to_numpy(dtype=float)
        # The home -> link gap is timed at v_ring where the network time is used (not scaled, not surcharged).
        outside_gap_km = np.where(np.isnan(outside_net_s), np.nan,
                                  outside_details["gap_m"].to_numpy(dtype=float) / 1000.0)

    # 3f) The direct way real home -> workplace (ADR-0262); no rng draw. The simulation routes these agents from their
    # home, so where a direct time exists it replaces both parts over the gate: the inside part takes the whole way, the
    # outside part 0 s, and each keeps its own access gap. The gaps come from the direct search, because a part over the
    # gate without a time has none. Without a direct time both parts stay as they are (fallback, counted at the end).
    direct_details = None
    if direct_way:
        direct_details = pd.DataFrame({"time_s": np.full(n, np.nan), "reason": np.full(n, None, dtype=object),
                                       "home_gap_m": np.full(n, np.nan), "work_gap_m": np.full(n, np.nan)})
        if len(in_ring_positions):
            found = gate_time_lookup.evaluate_direct(home_x[in_ring_positions], home_y[in_ring_positions],
                                                     work_x[in_ring_positions], work_y[in_ring_positions])
            for column in direct_details.columns:
                direct_details.loc[in_ring_positions, column] = found[column].to_numpy()
        has_direct = (direct_details["reason"] == _network_times.OK).to_numpy()
        inside_net_s = np.where(has_direct, gate_time_factor * direct_details["time_s"].to_numpy(dtype=float), inside_net_s)
        outside_net_s = np.where(has_direct, 0.0, outside_net_s)
        inside_gap_km = np.where(has_direct, direct_details["work_gap_m"].to_numpy(dtype=float) / 1000.0, inside_gap_km)
        outside_gap_km = np.where(has_direct, direct_details["home_gap_m"].to_numpy(dtype=float) / 1000.0, outside_gap_km)

    # 4) timings from HTS donors. depart_home is seeded so that the outside access
    # (home->gate) plus the inside leg (gate->work) lands at the donor work arrival;
    # MATSim then re-times the simulated gate->work leg over the iterations.
    # A donor whose day ends after the bound (``time_bound_s``: the simulated day minus the day-end margin) is
    # re-drawn up to ``time_redraw_max_attempts`` times (#467); the persons follow the final donor.
    bound_s = float(time_bound_s) if pt_check is None else min(float(time_bound_s), float(pt_check.bound_s))
    dist_km_all, home_to_gate_km_all = np.asarray(dist_km, dtype=float), np.asarray(home_to_gate_km, dtype=float)
    # The donor of an agent is drawn per origin Kreis from the donors with a commute of a similar length, weighted
    # by the MiD person weight and tilted to the Kreis's INKAR income level (ADR-0191, decisions 3 to 5). The sampler
    # logs its own primary/fallback rates; only the agent commute fallback is logged here.
    kreis = _incommuter_kreis_ags5(orig_ars)
    distance_matching = donor_min_effective_pool is not None or day_reference is not None
    fleet_commute_km = None
    if distance_matching or (holder_first and data_path is not None):
        fleet_commute_km, n_commute_fallback = _agent_commute_km(
            home_x, home_y, work_x, work_y, np.zeros(n, dtype=bool) if is_in_ring is None else is_in_ring,
            orig_ars, gemeinden, detour_factor)
        commute_message = (f"[braunschweig.incommuters] agent commute for the "
                           f"{'donor match' if distance_matching else 'holder of the car'}: primary "
                           f"{n - n_commute_fallback}/{n} ({100.0 * (n - n_commute_fallback) / n:.1f}%), fallback "
                           f"{n_commute_fallback} ({100.0 * n_commute_fallback / n:.1f}%) on the own gate or station "
                           f"(no real home, no Gemeinde of the origin Kreis; a lower bound of the commute)")
        if gemeinden is not None:
            _check_commute_fallback(n, n_commute_fallback, commute_message)
        if 100.0 * n_commute_fallback / n > AGENT_COMMUTE_FALLBACK_WARN_PERCENT:
            logger.warning(commute_message)
        else:
            logger.info(commute_message)
    # Without distance matching the sampler does not read the commute, and the reports keep it empty.
    commute_km = fleet_commute_km if distance_matching else np.full(n, np.nan)
    pool = _eligible_donors(select_commuter_donors(hts_persons, hts_trips, person_col), needs_distance=needs_distance)
    scale_by_kreis = (None if inkar_income is None else
                      dict(zip(inkar_income["ars5"].astype(str), inkar_income["scale"].astype(float))))
    drawn_rounds = []
    # The night agents (class evening, night days on); all False otherwise, which leaves every step below as before.
    is_night = np.zeros(n, dtype=bool)
    if shift_days_enabled:
        # One class per agent (ADR-0219, decision 14), allocated once; the donor comes from the pool of that class,
        # also in every re-draw round.
        class_agents = _class_agents(person_ids, realised_district, work_location_ids, workplace_places)
        agent_classes = _incommuter_classes.allocate_incommuter_classes(
            class_agents, resident_class_shares, random_seed=int(class_random_seed),
            site_floor_shares=site_floor_shares, night=night)
        agent_class = agent_classes.to_numpy(dtype=object)
        is_night = agent_class == _incommuter_classes.NIGHT_CLASS
        pool = _incommuter_classes.donor_pools(pool, hts_trips, person_col, night=night)
        fallback_rates = _incommuter_classes.check_fallback_rates(
            agent_classes.attrs["counts"], pool.attrs["not_representable"], int(pool[person_col].nunique()),
            warn_share=shift_class_fallback_warn_share)
        sampler = _ClassDonorDraw(pool, agent_class, scale_by_kreis, donor_min_effective_pool,
                                  None if donor_min_effective_pool is None else shift_donor_min_effective_pool,
                                  classes=_incommuter_classes.incommuter_classes(night))

        def draw_donors(positions):
            rows = sampler.draw(positions, kreis[positions], commute_km[positions], rng, log=not drawn_rounds)
            drawn_rounds.append(len(positions))
            return pool.iloc[rows].reset_index(drop=True)

        def times_of(d, pos):
            return _plan_times(d, dist_km_all[pos], home_to_gate_km_all[pos], gate_speed_kmh, detour_factor,
                               night=is_night[pos] if night else None)
    else:
        sampler = _donor_draw.KreisDonorSampler(pool, scale_by_kreis, min_effective_pool=donor_min_effective_pool)

        def draw_donors(positions):
            # The first call draws every agent: its rates are logged once (and warned about); the re-draw rounds,
            # which draw only the late agents, stay silent.
            rows = sampler.draw(kreis[positions], commute_km[positions], rng, log=not drawn_rounds)
            drawn_rounds.append(len(positions))
            return pool.iloc[rows].reset_index(drop=True)

        def times_of(d, pos):
            return _agent_times(d, hts_trips, person_col, dist_km_all[pos], home_to_gate_km_all[pos],
                                gate_speed_kmh, detour_factor)

    # The donor days are timed by the rule of thumb here, for every agent: the imputation of 4a pools the outbound
    # durations of all agents, and a network time in that pool would change the imputed departures of agents who never
    # drive (review of PR #712). The re-draw judges a day by its return arrival only, which the departure rule does not
    # touch, so the donors are the same. The network time replaces the departure of the drivers after 4a.
    donors, (arrive_work, depart_work, depart_home, arrive_home), redraw_stats = redraw_times_within_bound(
        pool, n, rng, times_of,
        bound_s=bound_s, max_attempts=validate_time_redraw_max_attempts(time_redraw_max_attempts),
        draw=draw_donors)
    donor_report = sampler.report(kreis, commute_km)
    emitted_class = None
    if shift_days_enabled:
        # The pool invariant: the work arrival and departure the drawn donors emit, before any imputation or repair,
        # have the class of the agent's pool.
        emitted_class = _classes_of(arrive_work, depart_work)
        if is_night.any():
            # A night agent's plan carries the donor's evening arrival as an open stay at the end of the day.
            emitted_class[is_night] = _night_day_classes(np.asarray(arrive_work, dtype=float)[is_night])
        broken = emitted_class != agent_class
        if broken.any():
            raise RuntimeError(f"[incommuters] {int(broken.sum())} drawn donors emit a work day outside the class of "
                               "their pool; the donor pool invariant of incommuter_classes.donor_pools is broken")
    if scale_by_kreis is not None:
        _check_kreis_scale_fallback(n, donor_report)
    if inkar_income is None:
        logger.warning("[incommuters] no INKAR frame supplied: %d in-commuters are drawn without the "
                       "origin-Kreis income tilt", n)

    # 4a) Impute the missing donor times (assemble_incommuter_core_frames imputes the same way; on complete times
    # the second imputation changes nothing). A day that still ends after the bound moves earlier as a whole, as
    # the population writer would move it (always, not only with a timetable check): the last resort for days no
    # re-draw fitted. The timetable is then asked at the times that are finally written. Never drops an agent.
    donor_arrive_work = np.asarray(arrive_work, dtype=float)
    if is_night.any():
        # The night days carry their evening arrival only (the morning trip is built below): the imputation, which
        # pools durations over the days it gets, runs on the other days.
        day = ~is_night
        imputed = impute_incommuter_times(
            depart_home[day], arrive_work[day], depart_work[day], arrive_home[day], middle_purpose="work",
            repair_chronology=repair_chronology)
        depart_home, arrive_work, depart_work, arrive_home = (
            np.array(values, dtype=float) for values in (depart_home, arrive_work, depart_work, arrive_home))
        for full, part in zip((depart_home, arrive_work, depart_work, arrive_home), imputed):
            full[day] = part
    else:
        depart_home, arrive_work, depart_work, arrive_home = impute_incommuter_times(
            depart_home, arrive_work, depart_work, arrive_home, middle_purpose="work",
            repair_chronology=repair_chronology)
    # 4a') The network time (ADR-0217) of the agents who drive at this point, with a network time in at least one part:
    # their home departure is their own route before the (completed) work arrival, surcharged by the hour of that
    # arrival; a later switch to car recomputes it below. Every other departure stays as imputed above, which is the
    # departure without the network model. ``imputed_arrival`` marks the drivers whose donor had no work arrival.
    network_timed = np.zeros(n, dtype=bool)
    imputed_arrival = ~np.isfinite(donor_arrive_work)
    if inside_net_s is not None or outside_net_s is not None:
        for part_s in (inside_net_s, outside_net_s):
            if part_s is not None:
                network_timed |= ~np.isnan(np.asarray(part_s, dtype=float))
        network_timed &= modes == "car"
        depart_home = np.where(network_timed, home_departure_s(
            arrive_work, dist_km_all, home_to_gate_km_all, gate_speed_kmh, detour_factor,
            inside_time_s=inside_net_s, outside_time_s=outside_net_s, outside_gap_km=outside_gap_km,
            outside_gap_speed_kmh=home_gap_speed_kmh, inside_gap_km=inside_gap_km,
            inside_gap_speed_kmh=work_gap_speed_kmh, hourly_factors=gate_time_hourly_factors), depart_home)
    # The hourly factor each network time was timed with: the hour of the work arrival timed here; the switch to car
    # below re-times with the hour of its arrival (ADR-0217). 1.0 without a surcharge table.
    timed_hourly_factor = (np.ones(n) if gate_time_hourly_factors is None
                           else hourly_factor_at(arrive_work, gate_time_hourly_factors))
    # 4a'') The morning trip of the night days (issue #709), from the final evening departure of 4a'.
    morning_fits = np.ones(n, dtype=bool)
    n_mornings_retimed = 0
    timetable_moves = None
    if night:
        depart_work, arrive_home, morning_fits = _place_night_mornings(
            np.flatnonzero(is_night), person_ids, depart_home, arrive_work, depart_work, arrive_home, morning_fits,
            reference=morning_departure_reference, min_home_stay_s=night_min_home_stay_s,
            random_seed=int(class_random_seed))
    # The trip-wise arrays put a night day's first departure into depart_work and its last arrival into arrive_work.
    move_s, _late, _unresolved = _day_end_margin.late_day_shift_s(
        np.where(is_night, depart_work, depart_home), np.where(is_night, arrive_work, arrive_home), target_s=bound_s)
    depart_home, arrive_work, depart_work, arrive_home = (
        depart_home - move_s, arrive_work - move_s, depart_work - move_s, arrive_home - move_s)
    n_days_moved = int((move_s > 0).sum())
    n_still_late = int(_unresolved.sum())
    shift_message = (f"[braunschweig.incommuters] day bound {bound_s:.0f} s: "
                     f"{n_days_moved}/{n} days moved earlier as a whole "
                     f"({100.0 * n_days_moved / max(n, 1):.1f}%), {n_still_late} still late")
    if n_days_moved / max(n, 1) > 0.05 or n_still_late:
        logger.warning(shift_message)
    else:
        logger.info(shift_message)

    day_bound = dict(redraw_stats, bound_s=bound_s, n_days_moved=n_days_moved, n_still_late=n_still_late)

    # 4b) Timetable check of the pt days (#488). Only with a check, so the default path stays byte-identical.
    pt_report = None
    probe_calls = {"calls": 0, "tasks": 0}
    if pt_check is not None:
        # Router probe calls are counted (one call = one batch routed; tasks = routed trips) for the log and the
        # ``pt_rebalance`` report: a re-balancing round costs 1 + shift offsets + 1 station probe (ADR-0172).
        def counting_probe(tasks):
            probe_calls["calls"] += 1
            probe_calls["tasks"] += len(tasks)
            return pt_check.probe(tasks)

        # Station re-draw (#467): the other eligible stations of a far pt agent's source Kreis, in weight order, with
        # the home departure recomputed for each station's access distance. None when re-drawing is off (1 candidate)
        # or no station table exists; in-ring origins get none (their home is a Gemeinde point, not a station).
        station_candidates = None
        if weighted is not None and int(pt_check.station_candidates) > 1:
            # A night day tries no other station: a station changes both of its trips and its stay at home.
            pt_positions = np.flatnonzero((modes == "pt") & ~is_night)
            station_candidates = _station_candidates(
                positions=pt_positions, orig_ars=orig_ars, drawn_stop_ids=pt_station_ids, weighted=weighted,
                gate_xy=np.column_stack([gate_x, gate_y]), arrive_work_s=arrive_work, dist_km=dist_km,
                is_in_ring=is_in_ring, n_candidates=int(pt_check.station_candidates), speed_kmh=gate_speed_kmh,
                detour_factor=detour_factor)
        checked = _pt_connections.check_pt_days(
            pt_check, person_ids=person_ids, modes=modes, home_xy=np.column_stack([home_x, home_y]),
            mid_xy=np.column_stack([work_x, work_y]), depart_home_s=depart_home, arrive_mid_s=arrive_work,
            depart_mid_s=depart_work, arrive_home_s=arrive_home, probe=counting_probe,
            car_allowed=pt_check.car_allowed and "car" in commute_modes, station_candidates=station_candidates,
            report_extra={"n_days_moved_before_bound": n_days_moved}, night=is_night if night else None)
        resolution, modes, pt_report = checked.resolution, checked.modes, checked.report
        depart_home, arrive_work, depart_work, arrive_home = (
            checked.depart_home_s, checked.arrive_mid_s, checked.depart_mid_s, checked.arrive_home_s)
        if night:
            # A whole-day shift can move a night day's evening arrival out of the evening window or its morning
            # departure out of the SrV range: counted, not undone.
            timetable_moves = _night_days_moved_by_timetable(is_night, resolution.offsets_s, arrive_work, depart_work,
                                                             morning_departure_reference)
        to_car = resolution.actions == _pt_connections.ACTION_TO_CAR
        if to_car.any():
            # Board at the road gate like the pt in-commuters without a station; a real in-ring origin stays.
            at_gate = to_car if is_in_ring is None else to_car & ~is_in_ring
            home_x = np.where(at_gate, gate_x, home_x)
            home_y = np.where(at_gate, gate_y, home_y)
            # The home departure follows the new access distance, as _agent_times seeds it.
            new_access_km = straight_line_distance_km(home_x, home_y, gate_x, gate_y)
            depart_home = np.where(
                to_car, home_departure_s(arrive_work, dist_km, new_access_km, gate_speed_kmh, detour_factor,
                                         inside_time_s=inside_net_s, outside_time_s=outside_net_s,
                                         outside_gap_km=outside_gap_km, outside_gap_speed_kmh=home_gap_speed_kmh,
                                         inside_gap_km=inside_gap_km, inside_gap_speed_kmh=work_gap_speed_kmh,
                                         hourly_factors=gate_time_hourly_factors),
                depart_home)
            if gate_time_hourly_factors is not None:
                timed_hourly_factor = np.where(to_car, hourly_factor_at(arrive_work, gate_time_hourly_factors),
                                               timed_hourly_factor)
            if night and (to_car & is_night).any():
                # A night day now drives: its evening departure follows the car time, so its morning trip is timed
                # again (same generator, new limit).
                retimed = np.flatnonzero(to_car & is_night)
                depart_work, arrive_home, morning_fits = _place_night_mornings(
                    retimed, person_ids, depart_home, arrive_work, depart_work, arrive_home, morning_fits,
                    reference=morning_departure_reference, min_home_stay_s=night_min_home_stay_s,
                    random_seed=int(class_random_seed))
                n_mornings_retimed = int(len(retimed))
        redrawn = resolution.actions == _pt_connections.ACTION_STATION_REDRAWN
        if redrawn.any():
            # Board at the chosen station: home = station, home departure recomputed for its access distance (the
            # candidate carries it, computed with home_departure_s); the day is not shifted (offset 0).
            chosen = resolution.stations
            home_x = np.where(redrawn, [np.nan if s is None else s.x for s in chosen], home_x)
            home_y = np.where(redrawn, [np.nan if s is None else s.y for s in chosen], home_y)
            depart_home = np.where(redrawn, [np.nan if s is None else s.depart_home_s for s in chosen], depart_home)

    # 4c) Re-balancing of the pt count with timetable-connected agents (#467, owner decision). Only with the balancer
    # and a check, so every other path stays byte-identical (no rng draw).
    rebalance_report = None
    if pt_check is not None and mode_balance:
        promotion_actions = dict.fromkeys(
            (_pt_connections.ACTION_CONNECTION_FOUND, _pt_connections.ACTION_DAY_SHIFTED,
             _pt_connections.ACTION_STATION_REDRAWN, "unconnected"), 0)
        n_promotion_without_station = 0
        probe_rounds = []
        probe_calls_before_rebalance = (probe_calls["calls"], probe_calls["tasks"])
        connected_actions = (_pt_connections.ACTION_CONNECTION_FOUND, _pt_connections.ACTION_DAY_SHIFTED,
                             _pt_connections.ACTION_STATION_REDRAWN)

        def connect(indices):
            """Try the car agents at ``indices`` as pt (one promotion attempt each) and run the chain without the switch
            to car; write the placement and times of the connected ones into the final arrays, leave the others as car."""
            nonlocal n_promotion_without_station
            calls_before, tasks_before = probe_calls["calls"], probe_calls["tasks"]
            indices = np.asarray(indices, dtype=int)
            cand_x, cand_y, cand_stop = home_x.copy(), home_y.copy(), pt_station_ids.copy()
            placed = np.zeros(n, dtype=bool)
            placed[indices] = True
            far = indices if is_in_ring is None else indices[~is_in_ring[indices]]
            if len(far):
                draws = (sample_pt_station_per_agent([orig_ars[i] for i in far], weighted, rng)
                         if weighted is not None else [None] * len(far))
                for i, stop_id in zip(far, draws):
                    if stop_id is None or stop_id not in _stop_xy:
                        placed[i] = False      # no station to board at: stays car (counted as unconnected)
                        continue
                    cand_x[i], cand_y[i] = _stop_xy[stop_id]
                    cand_stop[i] = stop_id
            n_promotion_without_station += int(len(indices) - placed[indices].sum())
            positions = np.flatnonzero(placed)
            cand_depart_home = depart_home.copy()
            cand_depart_home[positions] = home_departure_s(
                arrive_work[positions], dist_km_all[positions],
                straight_line_distance_km(cand_x[positions], cand_y[positions], gate_x[positions], gate_y[positions]),
                gate_speed_kmh, detour_factor)
            candidates = None
            if weighted is not None and int(pt_check.station_candidates) > 1:
                candidates = _station_candidates(
                    positions=positions, orig_ars=orig_ars, drawn_stop_ids=cand_stop, weighted=weighted,
                    gate_xy=np.column_stack([gate_x, gate_y]), arrive_work_s=arrive_work, dist_km=dist_km,
                    is_in_ring=is_in_ring, n_candidates=int(pt_check.station_candidates), speed_kmh=gate_speed_kmh,
                    detour_factor=detour_factor)
            # car_allowed=False: an unconnected day ends as kept_no_connection, which here means "not promoted".
            attempt = _pt_connections.resolve_pt_days(
                person_ids=person_ids, is_pt=placed, home_xy=np.column_stack([cand_x, cand_y]),
                work_xy=np.column_stack([work_x, work_y]), depart_home_s=cand_depart_home,
                arrive_work_s=arrive_work, depart_work_s=depart_work, arrive_home_s=arrive_home,
                probe=counting_probe, shift_window_s=pt_check.shift_window_s, shift_step_s=pt_check.shift_step_s,
                bound_s=pt_check.bound_s, car_allowed=False, station_candidates=candidates,
                prefetch=pt_check.prefetch)
            connected = np.isin(attempt.actions[indices], connected_actions)
            round_calls = probe_calls["calls"] - calls_before
            round_tasks = probe_calls["tasks"] - tasks_before
            probe_rounds.append({"n_promoted": int(len(indices)), "router_probe_calls": round_calls,
                                 "router_probe_tasks": round_tasks})
            logger.info("[braunschweig.incommuters] pt re-balancing round %d: %d promotion attempts, %d router probe "
                        "calls (%d routed trips)", len(probe_rounds), len(indices), round_calls, round_tasks)
            for i, ok in zip(indices, connected):
                if not ok:
                    promotion_actions["unconnected"] += 1
                    continue
                action = attempt.actions[i]
                promotion_actions[action] += 1
                offset = attempt.offsets_s[i]
                home_x[i], home_y[i], pt_station_ids[i] = cand_x[i], cand_y[i], cand_stop[i]
                depart_home[i] = cand_depart_home[i] + offset
                arrive_work[i] += offset
                depart_work[i] += offset
                arrive_home[i] += offset
                if action == _pt_connections.ACTION_STATION_REDRAWN:
                    station = attempt.stations[i]
                    home_x[i], home_y[i], pt_station_ids[i] = station.x, station.y, station.stop_id
                    depart_home[i] = station.depart_home_s
            return connected

        modes, rebalance_stats = rebalance_with_timetable(
            modes, _bal_stats["n_pt_target"], can_board_pt, pt_propensity, connect, rng,
            # A night day takes no part in the promotions (a new station would change both trips and the home stay).
            excluded=(resolution.actions == _pt_connections.ACTION_TO_CAR) | is_night,
            tolerance=float(pt_share_tolerance), max_iterations=int(rebalance_max_iterations))
        rebalance_report = dict(rebalance_stats, promotion_actions=promotion_actions,
                                n_promotion_without_station=n_promotion_without_station,
                                n_router_probe_calls=probe_calls["calls"] - probe_calls_before_rebalance[0],
                                n_router_probe_tasks=probe_calls["tasks"] - probe_calls_before_rebalance[1],
                                router_probe_rounds=probe_rounds,
                                tolerance=float(pt_share_tolerance), max_iterations=int(rebalance_max_iterations))
        # The actions of the promotion attempts as rates over the attempts (CLAUDE.md fallback transparency; an attempt
        # without a connection or a station stays car); WARN when more than 5 % found no station to board at
        # (can_board_pt and the station weights disagree).
        n_attempts = rebalance_stats["n_promoted"]
        if n_attempts:
            no_station_share = n_promotion_without_station / n_attempts
            promotion_message = (
                "[braunschweig.incommuters] pt re-balancing: %d promotion attempts: %s; without a station %d (%.1f%%)"
                % (n_attempts, ", ".join("%s %d (%.1f%%)" % (action, count, 100.0 * count / n_attempts)
                                         for action, count in promotion_actions.items()),
                   n_promotion_without_station, 100.0 * no_station_share))
            promotion_message += "; router probe calls %d (%d routed trips)" % (
                rebalance_report["n_router_probe_calls"], rebalance_report["n_router_probe_tasks"])
            if no_station_share > _mode_balancer.UNCONNECTED_WARN_SHARE:
                logger.warning("%s -- promotion attempts of a Kreis with can_board_pt drew no entry station (those "
                               "agents stay car): check the cordon_pt_gates station weights", promotion_message)
            else:
                logger.info(promotion_message)

    # Home stays a normal "home" activity here. The eqasim scenario cutter converts
    # it to an "outside" activity (its location is at the gate / beyond the cordon),
    # which is the native point where outside activities are created -- creating them
    # pre-cut would leave RunPreparation's LinkAssignment without a facility.
    # Each in-commuter workplace gets a unique facility id so it never collides with a
    # resident work facility; the facilities-writer override registers it. Home keeps
    # the placeholder id (-1); the population writer references home_<household_id>,
    # which the facilities override also registers.
    night_report = None
    if night:
        night_report = _check_night_mornings(is_night, morning_fits, n_mornings_retimed,
                                             timetable_moves=timetable_moves,
                                             min_home_stay_s=night_min_home_stay_s,
                                             max_unplaced_share=night_max_unplaced_share)
    if is_night.any():
        core = _assemble_day_and_night_frames(
            person_ids, is_night, home_x, home_y, work_x, work_y, [f"ic_work_{int(pid)}" for pid in person_ids],
            depart_home, arrive_work, depart_work, arrive_home, modes, zgb_work.crs, repair_chronology)
    else:
        core = assemble_incommuter_core_frames(
            person_ids, home_x, home_y, work_x, work_y,
            [f"ic_work_{int(pid)}" for pid in person_ids],
            depart_home, arrive_work, depart_work, arrive_home, modes,
            zgb_work.crs, middle_purpose="work", repair_chronology=repair_chronology)
    trips, activities, locations = core["trips"], core["activities"], core["locations"]

    # The household income (EUR per month) of an agent is its donor household's, unscaled: the origin-Kreis
    # income level acts through the donor draw above (ADR-0191, decision 5).
    persons = _build_persons(ids, donors, person_col, modes)
    # The workplace of the agent in zgb_work: the link to its place and site (additive column, issue #709).
    persons["work_location_id"] = list(work_location_ids)
    households = _build_households(ids, donors, modes)
    # In-commuter cars are drawn from the German NDS fleet (Task F6) when a
    # ``data_path`` is supplied (the production stage); legacy callers / unit tests
    # that omit it keep the single default-car row so their behaviour is unchanged.
    fleet_report = {}
    if data_path is not None:
        vehicle_types, vehicles = build_incommuter_fleet(
            person_ids, modes, orig_ars, donors["economic_status"].to_numpy(),
            persons["age"].to_numpy(dtype=float), data_path, rng, kba_bev_only=kba_bev_only,
            household_margins=household_margins, powertrain_first=powertrain_first,
            euro_by_registration_year=euro_by_registration_year, max_ratio_to_registered=max_ratio_to_registered,
            report=fleet_report, holder_first=holder_first, work_districts=realised_district, commute_km=fleet_commute_km,
            work_sites=(_workplace_rows(work_location_ids, workplace_places)["site_id"].to_numpy()
                        if holder_first and site_marque_share is not None else None),
            site_marque_share=site_marque_share, area_age=area_age, car_matching=car_matching)
        if holder_first:
            # The rule of the holder reads the length of the way to work, so the report counts the fallback lengths.
            # Without a car the draw reports nothing, hence setdefault.
            fleet_report.setdefault("holder_first", {})["commute"] = {
                "agents": int(n), "from_the_gate_or_station": int(n_commute_fallback)}
    else:
        vehicle_types = pd.DataFrame(columns=["type_id", "length", "width", "mode",
                                              "hbefa_cat", "hbefa_tech", "hbefa_size",
                                              "hbefa_emission"])
        vehicles = _build_legacy_vehicles(person_ids, modes)
    # Every in-commuter -- like every resident (synthesis.vehicles.passengers.default) --
    # must own a car_passenger vehicle. car_passenger is a network-routed mode (eqasim
    # core NETWORK_MODES = [car, car_passenger, truck]) that the in-loop discrete mode
    # choice can assign to ANY agent regardless of car ownership; without the vehicle the
    # MATSim router aborts with "Could not retrieve vehicle id ... for mode car_passenger".
    # The car builders above emit only "car" (and only for car-mode agents), so the
    # car_passenger vehicle is added here for every in-commuter. The default_car_passenger
    # vehicle TYPE is already in the scenario type table (added by the resident passengers
    # stage and de-duplicated in braunschweig.matsim.scenario.vehicles), so only the
    # per-agent vehicles are emitted.
    vehicles = pd.concat([vehicles, _build_incommuter_passenger_vehicles(person_ids)],
                         ignore_index=True)
    # Per-agent validation record (one row per in-commuter): source Kreis, direction,
    # final mode (post PT->car reassignment), and the ACTUAL boarding point.
    #
    # entry_kind: "real_origin" for in-ring agents (real_origin=True flag, Task 4b);
    #             "rail_station" for PT agents placed at a rail station;
    #             "road_gate" for car agents (incl. PT agents reassigned to car).
    # entry_x/entry_y: the actual boarding point coordinates -- real origin for in-ring
    #                  (home_x/home_y after override), rail station for far PT, road gate
    #                  for far car.  gate_id is kept for traceability (the road gate the
    #                  agent is assigned to for both network entry and mode-fallback
    #                  purposes).  Task B6 will consume entry_x/entry_y/entry_kind.
    mode_arr = np.asarray(modes)

    if real_origin and is_in_ring is not None:
        # in-ring agents get "real_origin"; far agents get mode-based kind.
        _far_kind = np.where(mode_arr == "pt", "rail_station", "road_gate")
        entry_kind = np.where(is_in_ring, "real_origin", _far_kind)
        # entry coords: in-ring -> home_x/home_y (real origin); far PT -> home_x/home_y
        # (station); far car -> gate_x/gate_y.  Because home_x/home_y was already
        # overridden for in-ring agents and is still station/gate for far agents, we
        # can use home_x/home_y for PT/in-ring and gate_x/gate_y only for far car.
        _far_entry_x = np.where(mode_arr == "pt", home_x, gate_x)
        _far_entry_y = np.where(mode_arr == "pt", home_y, gate_y)
        entry_x = np.where(is_in_ring, home_x, _far_entry_x)
        entry_y = np.where(is_in_ring, home_y, _far_entry_y)
    else:
        entry_kind = np.where(mode_arr == "pt", "rail_station", "road_gate")
        # entry coords: for PT -> home_x/home_y (the station); for car -> gate_x/gate_y.
        entry_x = np.where(mode_arr == "pt", home_x, gate_x)
        entry_y = np.where(mode_arr == "pt", home_y, gate_y)

    validation = pd.DataFrame({
        "ars5": orig_ars, "direction": "ein", "mode": mode_arr,
        "entry_kind": entry_kind, "entry_x": entry_x, "entry_y": entry_y,
        "gate_id": gate_ids,
    })
    if night:
        validation["day_kind"] = np.where(is_night, "night", "day")

    # MiD/Mikrozensus target modal split for the "ein" direction:
    # aggregate P(pt) over the actual agent distance distribution from the
    # restricted reference (pre-balance, what the reference assigns on average).
    # This is the honest proxy -- the balancer conserves this count exactly when
    # the flexible pool suffices (residual == 0), so it is both the target and
    # the expected outcome. Expressed as a [direction, mode, share_pct_target]
    # frame consumed by write_cordon_validation's modal_split_deviation.
    _pt_target_shares = np.array([
        (agent_references[i] if agent_references is not None
         else restricted_reference).get(band_fn(d), {}).get("pt", 0.0)
        for i, d in enumerate(dist_km)
    ], dtype=float)
    _pt_target_share_pct = float(100.0 * _pt_target_shares.mean()) if n > 0 else 0.0
    _car_target_share_pct = 100.0 - _pt_target_share_pct
    mode_target = pd.DataFrame([
        ("ein", "pt",  _pt_target_share_pct),
        ("ein", "car", _car_target_share_pct),
    ], columns=["direction", "mode", "share_pct_target"])

    frames = dict(persons=persons, trips=trips, activities=activities,
                  locations=locations, vehicles=vehicles,
                  vehicle_types=vehicle_types, households=households,
                  validation=validation, mode_target=mode_target,
                  od_target=od_target)
    frames["day_bound"] = day_bound
    frames["donor_draw"] = donor_report
    if fleet_report:
        frames["fleet"] = fleet_report
    if shift_days_enabled:
        frames["shift_classes"] = _shift_class_report(
            agent_classes, emitted_class, activities, person_ids, realised_district, requested_district, pool, sampler,
            kreis, commute_km, donors,
            agent_site=class_agents["site_id"].to_numpy() if site_floor_shares is not None else None,
            is_night=is_night if night else None)
        frames["shift_classes"]["fallback_rates"] = fallback_rates
        if night_report is not None:
            frames["shift_classes"]["night_days"] = night_report
    if pt_report is not None:
        frames["pt_connection"] = pt_report
    if rebalance_report is not None:
        frames["pt_rebalance"] = rebalance_report
    if gate_time_details is not None:
        gate_points_by_id = gates.set_index("gate_id").geometry
        real_home = np.zeros(n, dtype=bool) if is_in_ring is None else np.asarray(is_in_ring, dtype=bool)
        if outside_details is None:
            outside_details = pd.DataFrame({"time_s": np.full(n, np.nan), "reason": np.full(n, None, dtype=object),
                                            "snap_link_id": np.full(n, None, dtype=object),
                                            "gap_m": np.full(n, np.nan)})
        gate_times = pd.DataFrame({
            "person_id": person_ids, "gate_id": gate_ids,
            "entry_link_id": gate_time_details["start_link_id"].to_numpy(),
            "start_rule": gate_time_details["start_rule"].to_numpy(),
            "entry_kind": (np.full(n, "gate", dtype=object) if is_in_ring is None
                           else np.where(is_in_ring, "real_origin", "gate")),
            "requested_district": requested_district,
            "realised_district": realised_district,
            "work_x": work_x, "work_y": work_y, "snap_link_id": gate_time_details["snap_link_id"].to_numpy(),
            "final_entry_mode": mode_arr, "time_s": gate_time_details["time_s"].to_numpy(dtype=float),
            "reason": gate_time_details["reason"].to_numpy(dtype=object),
            "gate_x": [gate_points_by_id[g].x for g in gate_ids], "gate_y": [gate_points_by_id[g].y for g in gate_ids],
            "home_x": np.where(real_home, home_x, np.nan), "home_y": np.where(real_home, home_y, np.nan),
            "home_snap_link_id": outside_details["snap_link_id"].to_numpy(dtype=object),
            "outside_time_s": outside_details["time_s"].to_numpy(dtype=float),
            "outside_reason": outside_details["reason"].to_numpy(dtype=object),
            "home_gap_m": np.where(outside_details["reason"].to_numpy(dtype=object) == _network_times.OK,
                                   outside_details["gap_m"].to_numpy(dtype=float), np.nan),
            "work_gap_m": np.where(gate_time_details["reason"].to_numpy(dtype=object) == _network_times.OK,
                                   gate_time_details["gap_m"].to_numpy(dtype=float), np.nan),
        }, columns=GATE_TIMES_COLUMNS)
        if direct_details is not None:
            for column, detail in zip(DIRECT_TIME_COLUMNS, ("time_s", "reason", "home_gap_m", "work_gap_m")):
                gate_times[column] = direct_details[detail].to_numpy()
            gate_times.loc[~has_direct, ["direct_home_gap_m", "direct_work_gap_m"]] = np.nan
        counts = _gate_time_counts(gate_times, mode_arr, real_home, imputed_arrival, timed_hourly_factor,
                                   gate_time_factor=gate_time_factor,
                                   gate_time_hourly_factors=gate_time_hourly_factors,
                                   gate_time_max_fallback_share=gate_time_max_fallback_share)
        frames["gate_times"] = gate_times
        frames["gate_time"] = counts
    if gate_choice is not None:
        frames["gate_choice"] = gate_choice
    if home_choice is not None:
        frames["home_choice"] = dict(home_choice, detour_share_above_1_5=_detour_share(
            (mode_arr == "car") & is_in_ring, home_x, home_y, gate_x, gate_y, work_x, work_y))
    if day_reference is not None:
        worker_days.apply(frames, commute_km, agent_class if shift_days_enabled else np.full(n, "other"),
                          day_reference, day_seed)
        visits = np.isin(person_ids, frames["persons"].person_id)
        pt_pct = float(100 * _pt_target_shares[visits].mean()) if visits.any() else np.nan
        frames["mode_target"]["share_pct_target"] = [pt_pct, 100 - pt_pct]
    return frames


def _gate_time_counts(gate_times, mode_arr, real_home, imputed_arrival, timed_hourly_factor, *, gate_time_factor,
                      gate_time_hourly_factors, gate_time_max_fallback_share) -> dict:
    """The ``gate_time`` report of the kept pairs (ADR-0217, decision 6): fallback counts of both parts (raising above
    ``gate_time_max_fallback_share``), gaps, hourly factors and start rules; with the direct way on
    (:data:`DIRECT_TIME_COLUMNS` in the pairs, ADR-0262) also its counts and its comparison with the way over the
    gate (:func:`_direct_against_gate`) under ``direct``. Both parts over the gate are counted for every driver as
    without it. Sets ``gate_times["hourly_factor"]`` in place. Works on zero rows (a sample without in-commuters: every
    count 0, no rate)."""
    n = len(gate_times)
    direct_way = "direct_reason" in gate_times.columns
    # The hourly factor applied: only for a driving agent whose departure was network-timed (a network time in at
    # least one part or on the direct way; its departure is its own route before the work arrival, imputed or not).
    surcharged = ((mode_arr == "car")
                  & np.logical_or.reduce([(gate_times[column] == _network_times.OK).to_numpy() for column in
                                          ["reason", "outside_reason"] + (["direct_reason"] if direct_way else [])]))
    gate_times["hourly_factor"] = np.where(surcharged, timed_hourly_factor, np.nan)
    # With the direct way on, a driver counted here may depart without the part over the gate: the label says so.
    unused = ", unused by drivers on the direct way" if direct_way else ""
    counts = check_gate_time_fallback(mode_arr, gate_times["reason"], gate_time_max_fallback_share,
                                      part="gate time" + unused)
    # Of the network-timed drivers, those whose donor had no work arrival: their arrival is imputed (4a), their
    # departure is their own route before it (4a'), not a pooled duration.
    counts["n_network_imputed_arrival"] = int((surcharged & imputed_arrival).sum())
    # The link -> workplace gaps timed under the rule, among the driving agents whose inside part used the network.
    work_gaps_m = gate_times.loc[(mode_arr == "car") & gate_times["work_gap_m"].notna().to_numpy(), "work_gap_m"]
    counts.update(n_work_gap=int(len(work_gaps_m)),
                  median_work_gap_m=float(work_gaps_m.median()) if len(work_gaps_m) else None,
                  max_work_gap_m=float(work_gaps_m.max()) if len(work_gaps_m) else None)
    if len(work_gaps_m):
        logger.info("[incommuters] inside time: %d driving in-commuters' workplaces reach their car link over a "
                    "gap timed at the region speed (median %.0f m, max %.0f m)", len(work_gaps_m),
                    work_gaps_m.median(), work_gaps_m.max())
    # The outside part (real home -> gate) among the driving real-origin agents: same limit, separate count.
    counts["outside"] = check_gate_time_fallback(
        mode_arr, gate_times["outside_reason"], gate_time_max_fallback_share, among=real_home,
        part="outside time (real home -> gate)" + unused)
    if direct_way:
        counts["direct"] = check_gate_time_fallback(
            mode_arr, gate_times["direct_reason"], gate_time_max_fallback_share, among=real_home,
            part="departure of drivers with a real home", methods=("direct way", "over the gate"))
        counts["direct"].update(_direct_against_gate(gate_times, (mode_arr == "car") & real_home))
    # The home -> link gaps timed under the rule, among the driving agents whose home part used the network.
    gaps_m = gate_times.loc[(mode_arr == "car") & gate_times["home_gap_m"].notna().to_numpy(), "home_gap_m"]
    counts["outside"].update(n_home_gap=int(len(gaps_m)),
                             median_home_gap_m=float(gaps_m.median()) if len(gaps_m) else None,
                             max_home_gap_m=float(gaps_m.max()) if len(gaps_m) else None)
    if len(gaps_m):
        logger.info("[incommuters] outside time: %d driving real-origin homes reach their car link over a gap "
                    "timed at the ring speed (median %.0f m, max %.0f m)", len(gaps_m), gaps_m.median(),
                    gaps_m.max())
    counts.update(
        # The pairs name the realised workplace district, as the shift class report does (DISTRICT_BASIS); the
        # requested destination district of the OD flow stays in the pairs file beside it.
        district_basis=DISTRICT_BASIS,
        n_realised_differs_from_requested=int(
            (gate_times["realised_district"].astype(str) != gate_times["requested_district"].astype(str)).sum()),
        factor=float(gate_time_factor),
        hourly_factors=list(gate_time_hourly_factors or [1.0] * 24),
        n_driving_by_hourly_factor={f"{value:g}": int(count) for value, count in
                                    gate_times["hourly_factor"].dropna().value_counts().sort_index().items()},
        n_agents_by_start_rule={k: int(v) for k, v in gate_times["start_rule"].value_counts().sort_index().items()},
        n_gates_by_start_rule={k: int(v) for k, v in gate_times.drop_duplicates("gate_id")["start_rule"]
                               .value_counts().sort_index().items()})
    n_both_agents = counts["n_agents_by_start_rule"].get(_network_times.BOTH_ENDS, 0)
    n_both_gates = counts["n_gates_by_start_rule"].get(_network_times.BOTH_ENDS, 0)
    n_used_gates = sum(counts["n_gates_by_start_rule"].values())
    (logger.warning if n_both_agents else logger.info)(
        "[incommuters] gate time start rules: entry link end %d of %d used gates, both ends of the gate's own link "
        "(no known inbound direction, the nearer node counts) %d gates (%.1f %%) and %d of %d agents (%.1f %%)",
        n_used_gates - n_both_gates, n_used_gates, n_both_gates, 100.0 * n_both_gates / max(n_used_gates, 1),
        n_both_agents, n, 100.0 * n_both_agents / max(n, 1))
    return counts


def _direct_against_gate(gate_times, drivers) -> dict:
    """The direct network time against the two parts over the gate (unscaled, without gaps) of the agents in the boolean
    mask ``drivers`` that have a time on both ways (ADR-0262). The share of direct times alone can stay 100 % when a
    search runs in the wrong direction or on wrong link times; this comparison can show it.

    A direct way cannot be longer than the way over a gate whose entry direction is known (start rule ``entry_end``):
    both parts meet in one node. From the first such driver the log is a WARNING. Under ``both_ends`` each part takes the
    nearer end of the gate's link, so together they skip that link, and the direct way over the very same road comes out
    longer by its travel time: those drivers are counted, but say nothing about the search."""
    direct_s, inside_s, outside_s = (gate_times[column].to_numpy(dtype=float)
                                     for column in ("direct_time_s", "time_s", "outside_time_s"))
    over_gate_s = outside_s + inside_s
    both = np.asarray(drivers, dtype=bool) & np.isfinite(direct_s) & np.isfinite(over_gate_s)
    longer = both & (direct_s - over_gate_s > DIRECT_LONGER_TOLERANCE_S)
    known = (gate_times["start_rule"] == _network_times.ENTRY_END).to_numpy()
    n, n_longer, n_known, n_known_longer = (int(mask.sum()) for mask in (both, longer, both & known, longer & known))
    result = {"n_timed_both_ways": n,
              "mean_direct_minutes": float(direct_s[both].mean() / 60.0) if n else None,
              "mean_over_gate_minutes": float(over_gate_s[both].mean() / 60.0) if n else None,
              "n_longer_than_over_gate": n_longer, "share_longer_than_over_gate": n_longer / n if n else None,
              "n_entry_end_timed_both_ways": n_known, "n_entry_end_longer_than_over_gate": n_known_longer}
    if not n:
        logger.info("[incommuters] direct way: no driver with a real home has a time on both ways, no comparison")
        return result
    message = (f"[incommuters] direct way of {n} drivers with a real home and a time on both ways: mean "
               f"{result['mean_direct_minutes']:.1f} min, over the gate {result['mean_over_gate_minutes']:.1f} min "
               f"(network time); longer than over the gate by more than {DIRECT_LONGER_TOLERANCE_S:g} s: {n_longer} "
               f"({100.0 * n_longer / n:.1f} %), of them {n_known_longer} of the {n_known} drivers at gates with a known "
               "entry direction")
    if n_known_longer:
        logger.warning("%s, where that is impossible: the direct search or the link times are broken", message)
    else:
        logger.info(message)
    return result


def _sample_workplaces(dest_ars, zgb_work, rng):
    """Sample an employment-weighted ZGB workplace per agent within its dest Kreis.

    PRIMARY method: sample within the agent's destination Kreis (commune_id[:5]).
    FALLBACK: if the dest Kreis has no workplaces (absent / ARS-format mismatch),
    sample from the whole-ZGB pool. The fallback rate is logged and returned so a
    high rate (which would mean a systematic Kreis-key mismatch, not a few empty
    cells) is visible rather than silent (CLAUDE.md "Fallback transparency").

    Returns ``(x, y, location_ids, n_fallback)``.
    """
    w = zgb_work[~zgb_work["commune_id"].astype(str).str.startswith("EXT")].copy()
    w["kreis"] = w["commune_id"].astype(str).str[:5]
    by_kreis = {k: sub for k, sub in w.groupby("kreis")}
    xs, ys, ids = [], [], []
    n_fallback = 0
    for dest in dest_ars:
        pool = by_kreis.get(str(dest))
        if pool is None:
            pool = w
            n_fallback += 1
        prob = pool["employees"].to_numpy(dtype=float)
        prob = prob / prob.sum() if prob.sum() > 0 else None
        row = pool.iloc[int(rng.choice(len(pool), p=prob))]
        xs.append(row.geometry.x); ys.append(row.geometry.y); ids.append(row["location_id"])
    n = len(ids)
    if n_fallback:
        share = 100.0 * n_fallback / n if n else 0.0
        level = "WARNING: " if share > 5.0 else ""
        print(
            f"[braunschweig.incommuters] {level}workplace Kreis fallback: "
            f"primary {n - n_fallback}/{n} ({100.0 - share:.1f}%), "
            f"fallback {n_fallback} ({share:.1f}%) in-commuters had no workplace in "
            f"their destination Kreis -> sampled from the whole-ZGB pool. A high rate "
            f"means a systematic dest_ars vs commune_id[:5] key mismatch.",
            flush=True,
        )
    return np.array(xs, dtype=float), np.array(ys, dtype=float), ids, n_fallback



def _homes_by_population(orig_ars, inbound, gemeinden, zgb_polygon, source_buffer_m, rng):
    """``(home_x, home_y, is_in_ring)`` of ``incommuter_origins.incommuter_origin_homes`` for the selected ``inbound``
    flows: the home Gemeinde by population alone, the workplace ignored."""
    from braunschweig.data.cordon.incommuter_origins import incommuter_origin_homes  # noqa: PLC0415
    # Per-Kreis inbound flow table [ars5, flow] from the selected inbound frame (already filtered to in-ring origins).
    inbound_by_kreis = (inbound.groupby("orig_ars", as_index=False)["flow"].sum()
                        .rename(columns={"orig_ars": "ars5"}))
    return incommuter_origin_homes(orig_ars, inbound_by_kreis, gemeinden, zgb_polygon, source_buffer_m, rng)


def _far_from_ring(orig_ars, gemeinden, zgb_polygon, source_buffer_m) -> np.ndarray:
    """True per person whose home Kreis has no Gemeinde within the ring; everybody without real homes (no polygon)."""
    if zgb_polygon is None:
        return np.ones(len(orig_ars), dtype=bool)
    near = gemeinden.geometry.representative_point().within(zgb_polygon.buffer(source_buffer_m))
    return ~pd.Series(orig_ars).astype(str).isin(set(gemeinden.loc[near.to_numpy(), "ars5"].astype(str))).to_numpy()


def _workplace_ags8(work_location_ids, zgb_work) -> np.ndarray:
    """The 8-digit Gemeinde key of every drawn workplace, from its ``commune_id`` in ``zgb_work`` (12-digit ARS or
    8-digit AGS; the ARS drops its four-digit association block). Read from the drawn row, so after the whole-region
    fallback of :func:`_sample_workplaces` the realised Gemeinde counts, not the requested one. Raises ``ValueError``
    for a key of any other length and for a ``location_id`` that names more than one workplace."""
    if zgb_work["location_id"].duplicated().any():
        raise ValueError("[incommuters] zgb_work lists a location_id more than once; the Gemeinde of a drawn workplace "
                         "would be ambiguous")
    commune = pd.Series(zgb_work["commune_id"].astype(str).to_numpy(), index=zgb_work["location_id"].to_numpy())
    keys = commune.loc[list(work_location_ids)]
    bad = sorted(set(keys[~keys.str.fullmatch(r"\d{8}|\d{12}")]))
    if bad:
        raise ValueError(f"[incommuters] commune_id of drawn workplaces must have 8 or 12 digits, got {bad[:5]}")
    return np.where(keys.str.len() == 12, keys.str[:5] + keys.str[9:12], keys).astype(object)


def _weights_for_region(weights, zgb_kreise, gemeinden, zgb_polygon, source_buffer_m):
    """The weight table of the home choice, cut to the region of this run.

    The table is built for the whole region. A run on some of its Kreise (``braunschweig.political_prefix``) has a
    smaller ring, so the table lists homes outside it, which ``incommuter_home_choice.draw_homes`` rightly refuses for
    the whole region (table and region would not belong together). For such a run only, the rows of workplaces outside
    the region and of homes outside its ring are dropped (counted, logged); the weights left keep their ratios. With
    every workplace Kreis of the table in the region the table is returned unchanged.
    """
    table = weights.table
    in_region = table["dest_ags"].str[:5].isin({str(k) for k in zgb_kreise}).to_numpy()
    if in_region.all():
        return weights
    outside = ~gemeinden.geometry.representative_point().within(zgb_polygon.buffer(source_buffer_m))
    off_ring = table["origin_ags"].isin(set(gemeinden.loc[outside, "gem_ags"].astype(str))).to_numpy()
    kept = table[in_region & ~off_ring]
    logger.warning("[incommuters] home choice: the region covers only some workplace Kreise of the weight table; %d of "
                   "%d rows used, %d dropped for a workplace outside the region, %d for a home outside its ring",
                   len(kept), len(table), int((~in_region).sum()), int((in_region & off_ring).sum()))
    return dataclasses.replace(weights, table=kept.reset_index(drop=True))


def _detour_share(members, home_x, home_y, gate_x, gate_y, work_x, work_y):
    """Share of the agents in the boolean mask ``members`` whose straight-line way home - gate - workplace is more than
    :data:`DETOUR_RATIO` times the direct way (at least :data:`DETOUR_DIRECT_FLOOR_KM`); ``None`` without members."""
    if not members.any():
        return None
    by_gate_km = (straight_line_distance_km(home_x, home_y, gate_x, gate_y)
                  + straight_line_distance_km(gate_x, gate_y, work_x, work_y))[members]
    direct_km = np.maximum(straight_line_distance_km(home_x, home_y, work_x, work_y)[members], DETOUR_DIRECT_FLOOR_KM)
    share = float((by_gate_km > DETOUR_RATIO * direct_km).mean())
    logger.info("[braunschweig.incommuters] way home - gate - workplace above %.1f times the direct way: %.1f%% of %d "
                "drivers with a real home", DETOUR_RATIO, 100.0 * share, int(members.sum()))
    return share


def home_departure_s(arrive_work, dist_km, home_to_gate_km, speed_kmh, detour_factor, inside_time_s=None,
                     outside_time_s=None, hourly_factors=None, outside_gap_km=None, outside_gap_speed_kmh=None,
                     inside_gap_km=None, inside_gap_speed_kmh=None):
    """Home departure (s) of an in-commuter: the work arrival minus the total teleported travel time.

    The travel time is (home->gate outside access ``home_to_gate_km``) + (gate->work inside estimate ``dist_km``),
    both straight-line km, times ``detour_factor`` at ``speed_kmh``; never before 0 s. For car ``home_to_gate_km``
    is 0 (home == gate); for pt it is the boarding-station->gate access, so the departure follows the actual home.
    MATSim re-times the simulated gate->work leg over the iterations.

    ``inside_time_s`` and ``outside_time_s`` (ADR-0217; ``None`` for both reproduces the rule of thumb exactly):
    where given and not NaN, the inside part (gate -> work) or the outside part (home -> gate) is that time in
    seconds (the scaled free-flow network time of a driving agent) instead of the rule's estimate from ``dist_km`` or
    ``home_to_gate_km``; a part without a time keeps the rule. Where neither part has a time, the original expression
    is used, so those agents stay bit-identical.

    ``hourly_factors`` (24 factors, ADR-0217; ``None``: none): every network part given is multiplied by the factor of
    the hour of ``arrive_work`` (:func:`hourly_factor_at`), the arrival this departure is computed for; rule parts are
    untouched.

    ``outside_gap_km`` (ADR-0217; ``None``: no gap): the straight-line distance from a real home to the car link it
    snapped to, which the outside network time does not cover. Where the outside network time is used, the gap is
    added as a free-flow access time: times ``detour_factor`` at ``outside_gap_speed_kmh`` (the ring speed v_ring,
    ``network_times.free_speed_kmh``), without the factor or the hourly surcharge. Required with a gap.
    ``inside_gap_km`` and ``inside_gap_speed_kmh`` (the region speed v_region): the same for the gap from the
    workplace's snap link to the workplace, added where the inside network time is used.

    A caller that times the direct way home -> workplace (ADR-0262) passes its whole time as ``inside_time_s`` and 0 as
    ``outside_time_s``, with both gaps.
    """
    if speed_kmh <= 0:
        raise ValueError("home_departure_s: speed_kmh must be > 0")
    rule_s = ((np.asarray(dist_km, dtype=float) + np.asarray(home_to_gate_km, dtype=float))
              * detour_factor) / speed_kmh * 3600.0
    if inside_time_s is None and outside_time_s is None:
        travel_s = rule_s
    else:
        hour_factor = (1.0 if hourly_factors is None
                       else hourly_factor_at(arrive_work, validate_gate_time_hourly_factors(hourly_factors)))

        def part(network_s, rule_part_s, gap_s=0.0):
            if network_s is None:
                return rule_part_s, np.zeros(np.shape(rule_part_s), dtype=bool)
            network_s = np.asarray(network_s, dtype=float)
            return np.where(np.isnan(network_s), rule_part_s, network_s * hour_factor + gap_s), ~np.isnan(network_s)

        def access_gap_s(gap_km, gap_speed_kmh, name):
            # The free-flow access time over the gap between a point and its snap link (ADR-0217); 0 where no gap.
            if gap_km is None:
                return 0.0
            if not (gap_speed_kmh is not None and gap_speed_kmh > 0):
                raise ValueError(f"home_departure_s: {name}_gap_speed_kmh must be > 0 when {name}_gap_km is given")
            return np.nan_to_num(np.asarray(gap_km, dtype=float), nan=0.0) * detour_factor / gap_speed_kmh * 3600.0

        inside_s, has_inside = part(inside_time_s, np.asarray(dist_km, dtype=float) * detour_factor / speed_kmh * 3600.0,
                                    access_gap_s(inside_gap_km, inside_gap_speed_kmh, "inside"))
        outside_s, has_outside = part(outside_time_s,
                                      np.asarray(home_to_gate_km, dtype=float) * detour_factor / speed_kmh * 3600.0,
                                      access_gap_s(outside_gap_km, outside_gap_speed_kmh, "outside"))
        travel_s = np.where(has_inside | has_outside, inside_s + outside_s, rule_s)
    return np.maximum(0.0, np.asarray(arrive_work, dtype=float) - travel_s)


def _station_candidates(*, positions, orig_ars, drawn_stop_ids, weighted, gate_xy, arrive_work_s, dist_km,
                        is_in_ring, n_candidates, speed_kmh, detour_factor):
    """Alternative entry stations per far pt agent for the station re-draw of the timetable check (#467).

    For each agent position: the eligible stations (positive weight) of its source Kreis in ``weighted`` (the output
    of ``weight_entry_stations``, columns ``source_ars5, stop_id, weight, x, y``) without its drawn station, in
    descending weight (ties by stop id, deterministic), at most ``n_candidates - 1``; each as a
    :class:`~braunschweig.synthesis.incommuter_pt_connections.StationCandidate` with the home departure recomputed by
    :func:`home_departure_s` for the station->gate access. Agents with a real in-ring origin (``is_in_ring``) and
    agents without another station get no entry. Pure (no rng).
    """
    n_alternatives = int(n_candidates) - 1
    if n_alternatives < 1:
        return {}
    eligible = weighted[weighted["weight"] > 0].assign(source_ars5=lambda df: df["source_ars5"].astype(str))
    eligible = (eligible.sort_values(["source_ars5", "weight", "stop_id"], ascending=[True, False, True],
                                     kind="mergesort")
                .drop_duplicates(["source_ars5", "stop_id"]))
    by_kreis = {ars5: list(zip(sub["stop_id"], sub["x"].astype(float), sub["y"].astype(float)))
                for ars5, sub in eligible.groupby("source_ars5", sort=False)}
    out = {}
    for i in positions:
        i = int(i)
        if is_in_ring is not None and bool(is_in_ring[i]):
            continue
        stations = [st for st in by_kreis.get(str(orig_ars[i]), []) if st[0] != drawn_stop_ids[i]][:n_alternatives]
        if not stations:
            continue
        sx = np.array([st[1] for st in stations])
        sy = np.array([st[2] for st in stations])
        access_km = straight_line_distance_km(sx, sy, np.full(len(sx), gate_xy[i, 0]), np.full(len(sy), gate_xy[i, 1]))
        depart = home_departure_s(np.full(len(sx), arrive_work_s[i]), np.full(len(sx), dist_km[i]), access_km,
                                  speed_kmh, detour_factor)
        out[i] = [_pt_connections.StationCandidate(str(st[0]), float(st[1]), float(st[2]), float(d))
                  for st, d in zip(stations, depart)]
    return out


def _agent_times(donors, hts_trips, person_col, dist_km, home_to_gate_km,
                 speed_kmh, detour_factor, inside_time_s=None, outside_time_s=None, hourly_factors=None,
                 outside_gap_km=None, outside_gap_speed_kmh=None, inside_gap_km=None, inside_gap_speed_kmh=None):
    """Per-agent (arrive_work, depart_work, depart_home, arrive_home) seconds.

    Donors are sampled WITH REPLACEMENT, so the same HTS person can back many
    agents. ``extract_commute_times`` is therefore memoised ONCE per unique donor
    id and mapped onto the agents -- the per-agent result is identical to calling
    it per agent (the function is a pure read of the donor's trips), but the work
    is done once per distinct donor instead of once per agent. The trip table is
    grouped only over the donors actually used.

    ``dist_km`` is the inside (gate->work) straight-line distance; ``home_to_gate_km``
    is the outside (home->gate) access distance (0 for car, where home == gate). The
    home departure is seeded so the total teleported access plus the (initially
    estimated) inside leg lands at the donor work arrival; MATSim re-times the
    simulated gate->work leg over the iterations. ``inside_time_s`` and ``outside_time_s`` are passed to
    :func:`home_departure_s` (ADR-0217).
    """
    donor_ids = donors[person_col].to_numpy()
    unique_ids = pd.unique(donor_ids)
    used = hts_trips[hts_trips[person_col].isin(unique_ids)]
    by_person = {pid: sub for pid, sub in used.groupby(person_col)}
    # Memoise the four commute times per UNIQUE donor id (same donor -> same times).
    times_by_id = {pid: extract_commute_times(by_person[pid]) for pid in unique_ids}
    arrive_work = np.array([times_by_id[pid][1] for pid in donor_ids], dtype=float)
    depart_work = np.array([times_by_id[pid][2] for pid in donor_ids], dtype=float)
    arrive_home = np.array([times_by_id[pid][3] for pid in donor_ids], dtype=float)
    # Home departure = work arrival minus the total teleported travel time (home_departure_s).
    if speed_kmh <= 0:
        raise ValueError("_agent_times: speed_kmh must be > 0")
    depart_home = home_departure_s(arrive_work, dist_km, home_to_gate_km, speed_kmh, detour_factor,
                                   inside_time_s=inside_time_s, outside_time_s=outside_time_s,
                                   hourly_factors=hourly_factors, outside_gap_km=outside_gap_km,
                                   outside_gap_speed_kmh=outside_gap_speed_kmh, inside_gap_km=inside_gap_km,
                                   inside_gap_speed_kmh=inside_gap_speed_kmh)
    return arrive_work, depart_work, depart_home, arrive_home


def _realised_districts(work_location_ids, zgb_work):
    """The district (``commune_id[:5]``) of every drawn workplace in ``zgb_work``. It differs from the requested
    destination district where the workplace draw fell back to the whole-region pool (:func:`_sample_workplaces`).
    The workplace-based results (the shift classes, the gate time pairs) name this district; the requested one is kept
    beside it for the OD accounting."""
    district_of = dict(zip(zgb_work["location_id"], zgb_work["commune_id"].astype(str).str[:5]))
    unknown = sorted({str(loc) for loc in work_location_ids if loc not in district_of})
    if unknown:
        raise ValueError(f"[incommuters] drawn workplace(s) {unknown[:5]} are not in zgb_work; the workplace draw "
                         "samples from zgb_work only")
    return np.array([district_of[loc] for loc in work_location_ids], dtype=object)


def _workplace_rows(work_location_ids, workplace_places):
    """The row of the places stage per agent. A workplace without one raises: the stage covers every work candidate, so a
    missing row is a broken join."""
    place = workplace_places.drop_duplicates("location_id").set_index("location_id")
    unknown = sorted(set(work_location_ids) - set(place.index), key=str)
    if unknown:
        raise ValueError(f"[incommuters] workplace(s) {unknown[:5]} of in-commuters have no row in "
                         f"{WORKPLACE_PLACES_STAGE}")
    return place.loc[list(work_location_ids)]


def _class_agents(person_ids, district, work_location_ids, workplace_places):
    """The agents frame of ``incommuter_classes.allocate_incommuter_classes``: ``agent_id, district, town,
    place_type`` (``None`` where the workplace has no place) and ``site_id`` (``places.NO_SITE`` at no site).
    ``district`` is the REALISED workplace district
    (:func:`_realised_districts`), so the allocation groups the agents where their town and prior come from. A
    workplace without a row in the places stage raises (:func:`_workplace_rows`)."""
    rows = _workplace_rows(work_location_ids, workplace_places)
    has_place = rows["has_place"].astype(bool).to_numpy()
    return pd.DataFrame({"agent_id": np.asarray(person_ids), "district": np.asarray(district).astype(str),
                         "town": rows["town"].astype(str).to_numpy(),
                         "place_type": np.where(has_place, rows["place_type"].astype(str).to_numpy(), None),
                         "site_id": rows["site_id"].to_numpy()})


class _ClassDonorDraw:
    """One donor sampler per class pool, a ``KreisDonorSampler`` each (ADR-0219, decision 14).

    ``donors`` carries ``pool`` (``incommuter_classes.donor_pools``); ``agent_class`` is the allocated class per agent
    position; ``classes`` the classes of the allocation (with the night days ``evening`` too). ``other`` uses
    ``min_pool_other``, every shift class (``early``, ``late``, ``evening``) uses ``min_pool_shift``. A pool without
    donors raises when at least one agent is allocated its class (without such agents nothing is drawn from it).
    """

    def __init__(self, donors, agent_class, scale_by_kreis, min_pool_other, min_pool_shift,
                 classes=_incommuter_classes.INCOMMUTER_CLASSES):
        self.agent_class = np.asarray(agent_class, dtype=object)
        self.classes = tuple(classes)
        self.rows, self.samplers = {}, {}
        pools = donors["pool"].to_numpy(dtype=object)
        for cls in self.classes:
            rows = np.flatnonzero(pools == cls)
            n_agents = int((self.agent_class == cls).sum())
            if not len(rows):
                if n_agents:
                    raise ValueError(f"[incommuters] the {cls} donor pool is empty, but {n_agents} in-commuters are "
                                     f"allocated the class {cls!r}; see the donor pools of "
                                     "incommuter_classes.donor_pools (pools and not representable donors are logged)")
                continue
            self.rows[cls] = rows
            self.samplers[cls] = _donor_draw.KreisDonorSampler(
                donors.iloc[rows].reset_index(drop=True), scale_by_kreis,
                min_effective_pool=min_pool_other if cls == "other" else min_pool_shift)

    def draw(self, positions, kreis, commute_km, rng, *, log=True):
        """Donor row positions for the agent ``positions``, each from the pool of its class (classes in fixed order)."""
        positions = np.asarray(positions, dtype=int)
        classes = self.agent_class[positions]
        out = np.empty(len(positions), dtype=int)
        for cls in self.classes:
            mask = classes == cls
            if mask.any():
                drawn = self.samplers[cls].draw(np.asarray(kreis)[mask], np.asarray(commute_km)[mask], rng, log=log)
                out[mask] = self.rows[cls][drawn]
        return out

    def class_reports(self, kreis, commute_km, mask=None):
        """The sampler report per class over the agents of that class (within ``mask``)."""
        mask = np.ones(len(self.agent_class), dtype=bool) if mask is None else mask
        return {cls: sampler.report(np.asarray(kreis)[mask & (self.agent_class == cls)],
                                    np.asarray(commute_km)[mask & (self.agent_class == cls)])
                for cls, sampler in self.samplers.items() if (mask & (self.agent_class == cls)).any()}

    def report(self, kreis, commute_km):
        """One report over all agents in the keys of ``KreisDonorSampler.report`` (counts summed over the classes)."""
        reports = list(self.class_reports(kreis, commute_km).values())
        merged = _donor_draw.empty_report()
        for report in reports:
            for key in ("n_agents", "n_without_kreis_scale", "n_target_not_reached", "n_whole_pool_window"):
                merged[key] += report[key]
            merged["tilted"] = merged["tilted"] or report["tilted"]
            merged["distance_matched"] = merged["distance_matched"] or report["distance_matched"]
        sizes = [r["min_effective_size"] for r in reports if r["min_effective_size"] is not None]
        ratios = [r["max_window_ratio"] for r in reports if r["max_window_ratio"] is not None]
        merged["min_effective_size"] = min(sizes) if sizes else None
        merged["max_window_ratio"] = max(ratios) if ratios else None
        return merged


def _plan_times(donors, dist_km, home_to_gate_km, speed_kmh, detour_factor, night=None):
    """Per-agent (arrive_work, depart_work, depart_home, arrive_home) seconds from the plan times of the donor pools
    (``incommuter_classes.PLAN_TIME_COLUMNS``); the home departure follows the rule of :func:`_agent_times`.

    ``night`` (per agent bool, ``None``: none): a night agent takes the evening arrival of its donor only; its work
    departure and return are NaN here (the morning trip is built later), so the day bound reads no return of it."""
    if speed_kmh <= 0:
        raise ValueError("_plan_times: speed_kmh must be > 0")
    arrive_work = donors["plan_arrive_work_s"].to_numpy(dtype=float)
    depart_work = donors["plan_depart_work_s"].to_numpy(dtype=float)
    arrive_home = donors["plan_arrive_home_s"].to_numpy(dtype=float)
    if night is not None:
        night = np.asarray(night, dtype=bool)
        depart_work = np.where(night, np.nan, depart_work)
        arrive_home = np.where(night, np.nan, arrive_home)
    depart_home = home_departure_s(arrive_work, dist_km, home_to_gate_km, speed_kmh, detour_factor)
    return arrive_work, depart_work, depart_home, arrive_home


#: The class :func:`_classes_of` gives a day without a finite work arrival or departure. ``classify_stay`` calls such
#: a day ``other``; counting it so would report an observed ordinary day where the class is unknown, and the pool
#: invariant in :func:`build_incommuter_frames` would not catch it. One owner with the class of the finished plans
#: (``incommuter_classes.plan_work_time_classes``).
UNREADABLE_CLASS = _incommuter_classes.UNREADABLE_CLASS


def _classes_of(arrive_s, depart_s):
    """``classify_stay`` of every work arrival and departure (seconds after midnight); :data:`UNREADABLE_CLASS`
    where either time is not finite."""
    from braunschweig.calibration.work_time_classes import classify_stay  # noqa: PLC0415
    return np.array([classify_stay(a / 60.0, d / 60.0) if np.isfinite(a) and np.isfinite(d) else UNREADABLE_CLASS
                     for a, d in zip(np.asarray(arrive_s, dtype=float), np.asarray(depart_s, dtype=float))],
                    dtype=object)


#: Added to the stage's random seed (``class_random_seed``) for the per-agent generators of the morning departures of
#: the night days (issue #709); its own stream beside the residents' ``night_return.SEED_OFFSET``.
NIGHT_MORNING_SEED_OFFSET = 91807


#: The least stay at home (s) a night day of a commuter from outside keeps between its morning arrival and its
#: evening departure, whatever ``morning_return_min_home_stay_s`` says: the night day needs the arrival strictly before
#: the departure, and the residents' key also accepts 0. Any configured stay of at least this value is used as given.
NIGHT_MIN_EFFECTIVE_HOME_STAY_S = 1.0


def validate_night_limits(min_home_stay_s, max_unplaced_share) -> tuple:
    """``(min_home_stay_s, max_unplaced_share)`` as floats: a finite stay >= 0 s and a finite share in [0, 1], else
    ``ValueError`` naming the residents' keys the stage reads them from (``night_return``). The same range as the
    residents' rule, which owns the keys. A night day of a commuter from outside needs its morning arrival strictly
    before its evening departure (``plans.build_incommuter_night_frames``), so :func:`_draw_night_mornings` keeps at
    least :data:`NIGHT_MIN_EFFECTIVE_HOME_STAY_S` at home; a stay of 1 s or more is used as given."""
    values = []
    for key, raw, upper in ((_night_return.KEY_MIN_HOME_STAY_S, min_home_stay_s, math.inf),
                            (_night_return.KEY_MAX_UNPLACED_SHARE, max_unplaced_share, 1.0)):
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = math.nan
        is_stay = upper != 1.0
        if not (math.isfinite(value) and 0.0 <= value <= upper):
            raise ValueError(f"[incommuters] {key} must be "
                             + ("a finite number of seconds >= 0" if is_stay else "a finite share in [0, 1]")
                             + f", got {raw!r}")
        values.append(value)
    return tuple(values)


def _night_day_classes(arrive_work_s):
    """The class the person rule (``work_time_classes.classify_persons``) gives a day whose last work stay starts at
    each of ``arrive_work_s`` and stays open to the end of the day: ``evening`` for an arrival in the evening window,
    ``other`` otherwise."""
    from braunschweig.calibration import work_time_classes as _work_time_classes  # noqa: PLC0415
    arrive = np.asarray(arrive_work_s, dtype=float)
    stays = pd.DataFrame({"agent": np.arange(len(arrive)), "arrival_min": arrive / 60.0,
                          "departure_min": np.nan, "terminal": True})
    by_rule = _work_time_classes.classify_persons(stays, ["agent"], log=False)
    found = dict(zip(by_rule["agent"], by_rule["work_time_class"]))
    if len(found) != len(arrive):
        raise RuntimeError(f"[incommuters] the person rule classified {len(found)} of {len(arrive)} night days; every "
                           "one has a work stay")
    return np.array([found[k] for k in range(len(arrive))], dtype=object)


def _place_night_mornings(positions, person_ids, depart_home, arrive_work, depart_work, arrive_home, fits, *,
                          reference, min_home_stay_s, random_seed):
    """The morning trip of the night days at ``positions``: ``(depart_work, arrive_home, fits)`` as new arrays.

    The travel time is the one of the evening trip (``arrive_work - depart_home``, trip-wise arrays). The departure
    is ``night_return.draw_departure`` from the SrV table ``reference`` under the limit ``depart_home - travel -
    min_home_stay_s`` (the residents' rule of ADR-0219 decision 13), with one generator per agent
    (``night_return.person_generator``, seeded by ``random_seed + NIGHT_MORNING_SEED_OFFSET`` and the person id);
    the arrival is departure + travel. FALLBACK (``fits`` False): no second of the table lies at or before the
    limit, so the departure is the latest whole second that keeps the minimum stay. Raises where even that second
    lies before 0 s (no night day fits the simulated day) or a travel time is not a finite number >= 0.
    """
    start_s, end_s = _night_return.bin_seconds(reference)
    share = reference["share"].to_numpy(dtype=float)
    depart_work, arrive_home, fits = (np.array(depart_work, dtype=float), np.array(arrive_home, dtype=float),
                                      np.array(fits, dtype=bool))
    for i in positions:
        travel_s = float(arrive_work[i]) - float(depart_home[i])
        if not (math.isfinite(travel_s) and travel_s >= 0.0):
            raise ValueError(f"[incommuters] the night day of in-commuter {person_ids[i]!r} has no valid evening travel "
                             f"time ({travel_s!r})")
        limit_s = float(depart_home[i]) - travel_s - max(float(min_home_stay_s), NIGHT_MIN_EFFECTIVE_HOME_STAY_S)
        departure = _night_return.draw_departure(
            limit_s, start_s, end_s, share,
            _night_return.person_generator(person_ids[i], int(random_seed) + NIGHT_MORNING_SEED_OFFSET))
        fits[i] = departure is not None
        if departure is None:
            departure = math.floor(limit_s)
            if departure < 0:
                raise ValueError(f"[incommuters] the night day of in-commuter {person_ids[i]!r} cannot fit the "
                                 f"simulated day: evening departure {depart_home[i]:.0f} s, travel {travel_s:.0f} s "
                                 f"each way and the minimum home stay {min_home_stay_s:.0f} s leave no morning "
                                 "departure at or after 0 s")
        depart_work[i] = float(departure)
        arrive_home[i] = float(departure) + travel_s
    return depart_work, arrive_home, fits


#: The counts of :func:`_night_days_moved_by_timetable` (zero without a timetable check).
_TIMETABLE_MOVE_KEYS = ("n_moved_by_timetable_check", "n_moved_out_of_evening_window",
                        "n_moved_out_of_morning_departure_range")


def _night_day_counts(n_night, n_no_fit, n_retimed, *, min_home_stay_s, max_unplaced_share,
                      timetable_moves=None) -> dict:
    """The ``night_days`` report: night agents, morning departures drawn from the table (primary) and fallbacks, the
    mornings re-timed after a switch to car, and the night days the timetable check moved
    (:func:`_night_days_moved_by_timetable`; zeros without a check)."""
    moves = dict.fromkeys(_TIMETABLE_MOVE_KEYS, 0) if timetable_moves is None else timetable_moves
    return {"n_night_agents": int(n_night), "n_morning_departure_drawn": int(n_night - n_no_fit),
            "n_no_departure_fits": int(n_no_fit),
            "no_departure_fits_share": (n_no_fit / n_night) if n_night else None,
            "n_mornings_retimed_after_switch_to_car": int(n_retimed),
            **{key: int(moves[key]) for key in _TIMETABLE_MOVE_KEYS},
            "min_home_stay_s": float(min_home_stay_s), "max_unplaced_share": float(max_unplaced_share)}


def _night_days_moved_by_timetable(is_night, offsets_s, arrive_work, depart_work, reference) -> dict:
    """The night days the timetable check moved as a whole (a ``day_shifted`` offset), and of them those whose evening
    arrival (``arrive_work``, trip-wise arrays) left the evening window (the person rule no longer calls the day
    ``evening``) and those whose morning departure (``depart_work``) left the range of the SrV morning-departure table
    ``reference``. Logged as rates over the night agents, a warning when a day left either; the class of the final
    plan is counted in the report as usual."""
    is_night = np.asarray(is_night, dtype=bool)
    moved = is_night & (np.asarray(offsets_s, dtype=float) != 0.0)
    positions = np.flatnonzero(moved)
    start_s, end_s = _night_return.bin_seconds(reference)
    depart = np.asarray(depart_work, dtype=float)[positions]
    out_evening = (_night_day_classes(np.asarray(arrive_work, dtype=float)[positions]) != _incommuter_classes.NIGHT_CLASS
                   if len(positions) else np.zeros(0, dtype=bool))
    out_morning = (depart < start_s[0]) | (depart > end_s[-1])
    counts = dict(zip(_TIMETABLE_MOVE_KEYS, (int(moved.sum()), int(out_evening.sum()), int(out_morning.sum()))))
    n_night = int(is_night.sum())

    def rate(count):
        return "%d (%.1f%%)" % (count, 100.0 * count / n_night if n_night else 0.0)

    message = ("[braunschweig.incommuters] night days moved as a whole by the timetable check: %s of %d night agents; "
               "of them out of the evening window %s, out of the SrV morning-departure range %s"
               % (rate(counts["n_moved_by_timetable_check"]), n_night, rate(counts["n_moved_out_of_evening_window"]),
                  rate(counts["n_moved_out_of_morning_departure_range"])))
    (logger.warning if counts["n_moved_out_of_evening_window"] or counts["n_moved_out_of_morning_departure_range"]
     else logger.info)(message)
    return counts


def _check_night_mornings(is_night, fits, n_retimed, *, min_home_stay_s, max_unplaced_share,
                          timetable_moves=None) -> dict:
    """The fallback rate of the morning departures over the night agents, logged (a warning from the first fallback)
    and raising above ``max_unplaced_share``; returns the ``night_days`` report (:func:`_night_day_counts`, with the
    counts of the timetable check ``timetable_moves``)."""
    n_night = int(np.asarray(is_night).sum())
    n_no_fit = int((np.asarray(is_night) & ~np.asarray(fits)).sum())
    counts = _night_day_counts(n_night, n_no_fit, n_retimed, min_home_stay_s=min_home_stay_s,
                               max_unplaced_share=max_unplaced_share, timetable_moves=timetable_moves)
    share = counts["no_departure_fits_share"] or 0.0
    message = ("[braunschweig.incommuters] night days: morning departure drawn from the SrV table for %d of %d night "
               "agents (%.1f%%), no fitting morning departure %d (%.1f%%; they depart at the latest second that keeps "
               "the minimum home stay of %.0f s); %d night days re-timed after a switch to car (%s=%.2f)"
               % (n_night - n_no_fit, n_night, 100.0 * (1.0 - share) if n_night else 0.0, n_no_fit, 100.0 * share,
                  min_home_stay_s, n_retimed, _night_return.KEY_MAX_UNPLACED_SHARE, max_unplaced_share))
    if share > max_unplaced_share:
        raise ValueError(message + ": above the limit; the evening departures leave too little time for the "
                         "morning-departure table, or the minimum home stay is too long")
    (logger.warning if n_no_fit else logger.info)(message)
    return counts


def _assemble_day_and_night_frames(person_ids, is_night, home_x, home_y, work_x, work_y, work_facility_ids,
                                   depart_home, arrive_work, depart_work, arrive_home, modes, crs, repair_chronology):
    """Trips, activities and locations of the day agents (:func:`assemble_incommuter_core_frames`, unchanged) and the
    night agents (``plans.build_incommuter_night_frames``; trip-wise arrays: the evening trip in ``depart_home`` /
    ``arrive_work``, the morning trip in ``depart_work`` / ``arrive_home``), concatenated and sorted by person and
    index."""
    person_ids, is_night, modes = np.asarray(person_ids), np.asarray(is_night, dtype=bool), np.asarray(modes)
    columns = [np.asarray(values) for values in (home_x, home_y, work_x, work_y, depart_home, arrive_work,
                                                 depart_work, arrive_home)]
    facility_ids = np.asarray(work_facility_ids, dtype=object)
    parts = []
    day = ~is_night
    if day.any():
        hx, hy, wx, wy, dh, aw, dw, ah = (values[day] for values in columns)
        parts.append(assemble_incommuter_core_frames(
            person_ids[day], hx, hy, wx, wy, list(facility_ids[day]), dh, aw, dw, ah, modes[day], crs,
            middle_purpose="work", repair_chronology=repair_chronology))
    hx, hy, wx, wy, dh, aw, dw, ah = (values[is_night] for values in columns)
    parts.append(_plans.build_incommuter_night_frames(
        person_ids[is_night], hx, hy, wx, wy, list(facility_ids[is_night]), depart_work_morning_s=dw,
        arrive_home_morning_s=ah, depart_home_evening_s=dh, arrive_work_evening_s=aw, modes=modes[is_night], crs=crs))
    trips = (pd.concat([part["trips"] for part in parts], ignore_index=True)
             .sort_values(["person_id", "trip_index"]).reset_index(drop=True))
    activities = (pd.concat([part["activities"] for part in parts], ignore_index=True)
                  .sort_values(["person_id", "activity_index"]).reset_index(drop=True))
    locations = (pd.concat([part["locations"] for part in parts], ignore_index=True)
                 .sort_values(["person_id", "activity_index"]).reset_index(drop=True))
    return {"trips": trips, "activities": activities,
            "locations": gpd.GeoDataFrame(locations, geometry="geometry", crs=crs)}


def _mean_or_none(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    return float(values.mean()) if len(values) else None


def _requested_and_realised(requested_district, realised_district) -> list:
    """Agents per (requested destination district, realised workplace district): the OD accounting beside the
    workplace-based report rows."""
    frame = pd.DataFrame({"requested_district": np.asarray(requested_district).astype(str),
                          "realised_district": np.asarray(realised_district).astype(str)})
    counts = frame.groupby(["requested_district", "realised_district"], sort=True).size()
    return [{"requested_district": req, "realised_district": real, "n_agents": int(count)}
            for (req, real), count in counts.items()]


def _floor_site_rows(agent_classes, final_class, agent_site, classes=_incommuter_classes.INCOMMUTER_CLASSES) -> list:
    """Per documented shift site (a site of the floor table with an agent) and class of ``classes``: ``n_agents``,
    ``expected_residents_mix`` (the residents' share alone), ``expected_with_floor`` (the expectation the allocation
    used), ``allocated`` and ``final`` (the class of the finished plan). A site without an agent has no row."""
    cells = agent_classes.attrs["cells"]
    at_site = cells[cells["floor_share_early"].notna()]
    allocated = agent_classes.to_numpy(dtype=object)
    shift_classes = [cls for cls in ("early", "late", _incommuter_classes.NIGHT_CLASS) if cls in classes]
    rows = []
    for site_id, frame in at_site.groupby("site_id", sort=True):
        at = np.asarray(agent_site) == site_id
        n = float(frame["n_agents"].sum())
        mix = {cls: float(frame[f"residents_expected_{cls}"].sum()) for cls in shift_classes}
        rest = n
        for cls in shift_classes:
            rest = rest - mix[cls]
        mix["other"] = max(rest, 0.0)
        for cls in classes:
            rows.append({"site_id": site_id, "class": cls, "n_agents": int(n),
                         "expected_residents_mix": mix[cls], "expected_with_floor": float(frame[f"expected_{cls}"].sum()),
                         "allocated": int((at & (allocated == cls)).sum()), "final": int((at & (final_class == cls)).sum())})
    return rows


def _shift_class_report(agent_classes, emitted_class, activities, person_ids, realised_district, requested_district,
                        pool, sampler, kreis, commute_km, donors, agent_site=None, is_night=None) -> dict:
    """The ``shift_classes`` report (ADR-0219, decision 14): four numbers per realised workplace district
    (:data:`DISTRICT_BASIS`) and class (expected, allocated, emitted by the drawn donors before any imputation, in the
    final plans), the transitions from the emitted to the final class, the priors, the fairness per cell size, the
    donor pools, the draws per district and class, and the agents per requested and realised district. With
    ``agent_site`` (the site of every agent, floor shares on) also ``floor_sites``, ``site_floor_coverage`` and
    ``site_floor_raise``
    (:func:`_floor_site_rows`, ``incommuter_classes.expected_class_counts``). ``is_night`` (the night agents, night
    days on; ``None`` off): the class ``evening`` in every table. The final class of every plan is read from its work
    activities by ``incommuter_classes.plan_work_time_classes`` (a night day's last work stay is open to the end of
    the day)."""
    classes = _incommuter_classes.incommuter_classes(is_night is not None)
    final_class = _incommuter_classes.plan_work_time_classes(activities, person_ids)
    allocated = agent_classes.to_numpy(dtype=object)
    district = np.asarray(realised_district).astype(str)
    expected = agent_classes.attrs["district_report"].set_index(["district", "class"])["expected"]
    cells = agent_classes.attrs["cells"]
    donor_km = donors["commute_distance_km"].to_numpy(dtype=float) if "commute_distance_km" in donors else None
    rows, transitions, by_district = [], {}, {}
    for name in sorted(set(district)):
        in_district = district == name
        for cls in classes:
            rows.append({"district": name, "class": cls, "expected": float(expected.get((name, cls), 0.0)),
                         "allocated": int((in_district & (allocated == cls)).sum()),
                         "emitted": int((in_district & (emitted_class == cls)).sum()),
                         "final": int((in_district & (final_class == cls)).sum())})
        moved = pd.Series(list(zip(emitted_class[in_district], final_class[in_district])))
        moved = moved[[a != b for a, b in moved]]
        if len(moved):
            transitions[name] = {f"{a}->{b}": int(count) for (a, b), count in moved.value_counts().sort_index().items()}
        district_cells = cells[cells["district"] == name]
        draws = {}
        for cls, report in sampler.class_reports(kreis, commute_km, mask=in_district).items():
            members = in_district & (allocated == cls)
            draws[cls] = {"n_agents": report["n_agents"], "n_whole_pool": report["n_whole_pool_window"],
                          "n_window": report["n_agents"] - report["n_whole_pool_window"],
                          "agents_commute_km_mean": _mean_or_none(np.asarray(commute_km)[members]),
                          "donors_commute_km_mean": None if donor_km is None else _mean_or_none(donor_km[members])}
        by_district[name] = {
            "n_agents": int(in_district.sum()),
            **{f"n_{prior}": int(district_cells.loc[district_cells["prior"] == prior, "n_agents"].sum())
               for prior in (_incommuter_classes.PRIOR_REGION, _incommuter_classes.PRIOR_NONE,
                             _incommuter_classes.PRIOR_NO_PLACE)},
            "donor_draw": draws}
    by_class = {}
    for cls, report in sampler.class_reports(kreis, commute_km).items():
        members = allocated == cls
        by_class[cls] = dict(report, agents_commute_km_mean=_mean_or_none(np.asarray(commute_km)[members]),
                             donors_commute_km_mean=None if donor_km is None else _mean_or_none(donor_km[members]))
    n = len(allocated)
    n_final_changed = int((emitted_class != final_class).sum())
    message = ("[braunschweig.incommuters] shift classes of %d in-commuters: allocated %s, final plans %s; class "
               "changed by the repairs of the day %d (%.1f%%); priors: region fallback %d, no prior %d, no place %d"
               % (n, {c: int((allocated == c).sum()) for c in classes}, {c: int((final_class == c).sum()) for c in classes},
                  n_final_changed, 100.0 * n_final_changed / max(n, 1), agent_classes.attrs["counts"]["n_region_fallback"],
                  agent_classes.attrs["counts"]["n_no_prior"], agent_classes.attrs["counts"]["n_no_place"]))
    (logger.warning if n_final_changed / max(n, 1) > 0.05 else logger.info)(message)
    report = {
        "district_basis": DISTRICT_BASIS,
        "by_district_and_class": rows,
        "transitions": transitions,
        "counts": dict(agent_classes.attrs["counts"]),
        "by_district": by_district,
        "agents_by_requested_and_realised_district": _requested_and_realised(requested_district, realised_district),
        "fairness_by_cell_size": _incommuter_classes.fairness_by_cell_size(cells),
        "donor_pools": dict(pool.attrs.get("pools", {})),
        "donors_not_representable": dict(pool.attrs.get("not_representable", {})),
        "donor_draw_by_class": by_class,
    }
    if agent_site is not None:
        report["floor_sites"] = _floor_site_rows(agent_classes, final_class, agent_site, classes)
        report["site_floor_raise"] = agent_classes.attrs["site_floor"]
        report["site_floor_coverage"] = agent_classes.attrs["site_floor_coverage"]
    return report


def _empty_shift_class_report(warn_share, site_floor_shares=None, night_limits=None) -> dict:
    """The ``shift_classes`` report of a run with the classes on and no in-commuter in the sample (an empty inbound
    selection, or positive flows rounded to zero at the sampling rate): the keys of :func:`_shift_class_report` with
    zero counts, so an enabled empty run is told apart from a disabled one. No donor pool is built (nothing is
    drawn), so the pools and reasons are 0. ``site_floor_shares`` (the floor table, when the floor shares are on) adds the empty
    ``floor_sites``, the zero counts of ``site_floor_raise`` and ``site_floor_coverage`` with every listed site
    without an agent. ``night_limits`` (``(min_home_stay_s, max_unplaced_share)`` with the night days on) adds the
    class ``evening`` and the zero ``night_days``."""
    night = night_limits is not None
    counts = {"n_agents": 0, **{f"n_{prior}": 0 for prior in (
        _incommuter_classes.PRIOR_CELL, _incommuter_classes.PRIOR_REGION, _incommuter_classes.PRIOR_NONE,
        _incommuter_classes.PRIOR_NO_PLACE)}}
    not_representable = {reason: 0 for reason in _incommuter_classes.REASONS}
    logger.info("[braunschweig.incommuters] shift classes on, but the sample holds no in-commuter: zero-count report")
    report = {
        "district_basis": DISTRICT_BASIS,
        "by_district_and_class": [],
        "transitions": {},
        "counts": counts,
        "by_district": {},
        "agents_by_requested_and_realised_district": [],
        "fairness_by_cell_size": [],
        "donor_pools": {cls: 0 for cls in _incommuter_classes.incommuter_classes(night)},
        "donors_not_representable": not_representable,
        "donor_draw_by_class": {},
        "fallback_rates": _incommuter_classes.check_fallback_rates(counts, not_representable, 0,
                                                                    warn_share=warn_share),
    }
    if site_floor_shares is not None:
        listed = sorted(set(site_floor_shares["site_id"].astype(str)))
        report["site_floor_coverage"] = {"n_agents": 0, "agents_at_floor_sites": 0, "listed_sites": len(listed),
                                         "listed_sites_with_agent": 0, "sites_without_agent": listed}
        report["floor_sites"] = []
        floor_classes = (_incommuter_classes.FLOOR_CLASSES_WITH_NIGHT if night else _incommuter_classes.FLOOR_CLASSES)
        report["site_floor_raise"] = {cls: {"cells_raised": 0, "cells_at_floor_sites": 0, "agents_raised": 0,
                                            "agents_at_floor_sites": 0} for cls in floor_classes}
    if night:
        report["night_days"] = _night_day_counts(0, 0, 0, min_home_stay_s=night_limits[0],
                                                 max_unplaced_share=night_limits[1])
    return report


def _build_persons(ids, donors, person_col, modes):
    """Persons frame for injected in-commuters with the resident attribute schema.

    Household income (EUR/month, rounded to whole EUR), household size and consumption units are
    the agent's donor household's (``donors`` is agent-aligned and eligible, see
    :func:`_eligible_donors`). The categorical ``household_income`` placeholder string (read by the
    legacy Bavaria writer) is set to the same value so the two stay consistent; ``high_income``
    follows the resident rule (:func:`_high_income`). Car attributes follow the fixed commute
    mode: a car-mode agent owns one car, a pt-mode agent none (ADR-0191).
    """
    from braunschweig.popsim.income import add_income_per_consumption_unit

    age = donors["age"].to_numpy() if "age" in donors.columns else 40
    sex = donors["sex"].to_numpy() if "sex" in donors.columns else "male"
    hts_id = donors[person_col].to_numpy() if person_col in donors.columns else -1
    income_eur = donors["household_income_eur"].to_numpy(dtype=float).round(0)
    is_car = np.asarray(modes) == "car"
    persons = pd.DataFrame({
        "person_id": ids["person_id"].to_numpy(),
        "household_id": ids["household_id"].to_numpy(),
        "census_person_id": ids["person_id"].to_numpy(),
        "census_household_id": ids["household_id"].to_numpy(),
        "hts_id": hts_id, "hts_household_id": -1,
        "age": age, "sex": sex, "employed": True,
        "subpopulation": "incommuter",
        "car_availability": np.where(is_car, "all", "none"),
        "number_of_cars": np.where(is_car, 1, 0).astype("int64"),
        "household_income_eur": income_eur,
        "household_income": [str(int(v)) for v in income_eur],
        "high_income": _high_income(income_eur),
        "household_size": donors["household_size"].to_numpy().astype("int64"),
        "consumption_units": donors["consumption_units"].to_numpy(dtype=float),
    })
    for key, value in _INCOMMUTER_PERSON_DEFAULTS.items():
        persons[key] = value
    persons = add_income_per_consumption_unit(persons)
    # The literal 'never_pt' below is braunschweig.popsim.attributes.PT_TICKET_NEVER,
    # spelled out rather than imported: braunschweig.synthesis has no MODULE-LEVEL import of
    # braunschweig.popsim.attributes (the one-way layering that
    # braunschweig.popsim.sources.entd_attributes relies on to import safely FROM
    # braunschweig.synthesis without a cycle). The function-level imports of
    # braunschweig.popsim.income in this module are no such import: they are hashed through
    # _DEFERRED_HELPER_MODULE_NAMES. If PT_TICKET_NEVER's value ever changes,
    # this literal must be updated to match.
    logger.info(
        "[incommuters] pt_subscription_type: %d in-commuter persons hard-coded to "
        "'never_pt' (control-external source; the 14+ resident Kreis control does not "
        "see them -- see ADR-0099 for the rationale, issue #329)", len(persons))
    return persons


def _high_income(income_eur):
    """``high_income`` by the resident rule: income >= ``HIGH_INCOME_THRESHOLD_EUR`` (EUR/month)."""
    from braunschweig.popsim.income import HIGH_INCOME_THRESHOLD_EUR

    return np.asarray(income_eur, dtype=float) >= HIGH_INCOME_THRESHOLD_EUR


def _build_households(ids, donors, modes):
    """One household record per injected in-commuter (only the commuter is simulated).

    The monthly household income (EUR) is the donor household's; the household
    ``car_availability`` follows the fixed commute mode like the person's (ADR-0191).
    """
    income_eur = donors["household_income_eur"].to_numpy(dtype=float).round(0)
    return pd.DataFrame({
        "household_id": ids["household_id"].to_numpy(),
        "person_id": ids["person_id"].to_numpy(),
        "census_household_id": ids["household_id"].to_numpy(),
        "household_income": [str(int(v)) for v in income_eur],
        "household_income_eur": income_eur,
        "high_income": _high_income(income_eur),
        "car_availability": np.where(np.asarray(modes) == "car", "all", "none"),
        "bicycle_availability": "all",
    })


def _incommuter_kreis_ags5(orig_ars):
    """Origin Kreis AGS-5 from the in-commuter origin ARS (first 5 digits).

    The per-Kreis KBA fleet tables hold all German districts (ADR-0081), so an out-of-ZGB
    origin Kreis normally has its own row. A Kreis without a row makes the fleet sampler fall
    back (observably, logged) to the national P(powertrain|segment).
    """
    return np.array([str(a)[:5] for a in orig_ars])


def build_incommuter_fleet(person_ids, modes, orig_ars, economic_status, ages, data_path, rng,
                           *, kba_bev_only=True, household_margins=False, powertrain_first=False,
                           euro_by_registration_year=False, max_ratio_to_registered=None, report=None,
                           holder_first=False, work_districts=None, commute_km=None, work_sites=None,
                           site_marque_share=None, area_age=False, car_matching=False):
    """Draw cross-cordon in-commuter cars from the German NDS fleet (Task F6).

    Replaces the legacy single hardcoded ``Gazole/euro6`` row: each car-mode
    in-commuter gets one vehicle drawn from the same KBA/HBEFA generative chain as
    residents (:func:`braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet`),
    using the economic status of the agent's MiD donor household (ADR-0191). The origin Gemeinde /
    RegioStaR raumtyp are outside the ZGB scope and unavailable, so the Gemeinde
    BEV tilt and the raumtyp-specific segment IPF fall back to the Kreis / national
    levels (the per-Kreis tables hold all German districts, ADR-0081) -- this is logged by the sampler (no-silent-fallback rule).

    Parameters
    ----------
    person_ids : per-agent in-commuter person ids (all modes).
    modes : per-agent fixed commute mode; only ``"car"`` agents get a vehicle.
    orig_ars : per-agent 5-digit origin Kreis ARS.
    economic_status : per-agent 5-class economic status of the donor household (all modes,
        agent-ordered).
    ages : per-agent owner age in years (all modes, agent-ordered; the donor-age
        constant-40 substitution of ``_build_persons`` is applied upstream — those
        cars land in the 40-49 holder-age class through that pre-existing fallback,
        kept visible by the tilt's per-batch rate log).
    data_path : the synpp ``data_path`` (parent of ``braunschweig/kba/...``).
    rng : the in-commuter :class:`numpy.random.Generator` (seed propagated to the
        fleet draw so the whole in-commuter synthesis stays reproducible).
    household_margins : draw drive type and Euro class from the household cars of the origin
        Kreis instead of all its registered cars (``sample_fleet``, ADR-0290). The stage passes
        ``fleet_household_margins_enabled``.
    powertrain_first : draw the drive type before the model series (``sample_fleet``, ADR-0291).
        The stage passes ``fleet_powertrain_first_enabled``.
    euro_by_registration_year : draw the Euro class from the registration years (``sample_fleet``, ADR-0299). The stage
        passes ``fleet_euro_by_registration_year_enabled``.
    max_ratio_to_registered : draw the ages of the registered cars (``sample_fleet``, ADR-0300). The stage passes
        ``fleet_registered_proportions_max_ratio``, or ``None`` without ``fleet_registered_proportions_enabled``.
    report : optional dict that receives the counts of the draw (``sample_fleet``). With ``holder_first`` it gets
        ``holder_first`` with ``draw``, ``marques``, ``draws`` (the counts of ``sample_fleet`` per holder) and ``tables``,
        and with ``area_age`` also ``area_age``.
    holder_first : draw whether a car is private, company or other before the car, by economic status, work town and length
        of the commute (``holder_first.draw_commuter_holders``, #917, which names the assumptions), and then private and
        company cars from tables of their own, as for residents (``holder_first.sample_per_holder``, ADR-0303). There is no
        term for the home and no fit of the level at run time, because no survey covers these commuters. Needs
        ``household_margins``. The stage passes ``fleet_holder_first_incommuters_enabled``. ``False``: one draw without a
        holder.
    work_districts : with ``holder_first``, the 5-digit district of the workplace per agent.
    commute_km : with ``holder_first``, the routed way to work in km per agent, needed for the agents with a car.
    work_sites : with ``site_marque_share``, the site of the workplace per agent (``site_id`` of the places stage).
    site_marque_share : with ``holder_first``, the share of the company cars of persons at a site of
        ``fleet_site_marques.csv`` that have one of its marques, in (0, 1] (``holder_first.marque_groups``; needs
        ``powertrain_first``), ``None`` without the marques. The stage passes ``fleet_site_marque_share``.
    area_age : with ``holder_first``, give company cars the lower ages of their holder within the cars of an origin Kreis,
        size, drive type and status (``age_assignment.apply_area_age``). The stage passes ``fleet_area_age_enabled``.
    car_matching : with ``holder_first``, draw :data:`CAR_CANDIDATES` cars per person, with the same holder and marques, and
        take one with the weight of its kind among the cars that drive to work over twice ``commute_km``
        (:func:`_choose_candidates`, #929). The holder of a person, the number of cars and the use of ``rng`` stay the same.
        The report gets ``car_matching``, and the counts of the draw and of the age step then describe the candidates
        (``counts_describe``). The stage passes ``fleet_car_matching_enabled``.

    Returns
    -------
    (df_vehicle_types, df_vehicles) :
        ``df_vehicle_types`` are the distinct HBEFA :class:`VehicleType` records of
        the drawn in-commuter cars (to be merged into the scenario type table);
        ``df_vehicles`` is one row per car-mode in-commuter with the legacy writer
        columns (``owner_id, mode, vehicle_id, type_id, critair, technology, age,
        euro``) plus the German per-vehicle spec columns the F6 writer emits
        (``segment, powertrain, euro_class, brand, model``) and, with ``holder_first``, ``holder_type`` and
        ``holder_source_level``.
    """
    from braunschweig.synthesis.vehicles import fleet_sampling_de as fleet

    person_ids = np.asarray(person_ids)
    modes = np.asarray(modes)
    orig_ars = np.asarray(orig_ars)
    economic_status = np.asarray(economic_status, dtype=object)
    ages = np.asarray(ages, dtype=float)
    if len(ages) != len(person_ids):
        raise ValueError(
            f"build_incommuter_fleet: ages ({len(ages)}) and person_ids "
            f"({len(person_ids)}) must be agent-aligned."
        )
    if car_matching and not holder_first:
        raise ValueError("build_incommuter_fleet: car_matching needs holder_first, because all candidates of a person have the "
                         "same holder")
    if holder_first:
        needed = {"work_districts": work_districts, "commute_km": commute_km,
                  **({} if site_marque_share is None else {"work_sites": work_sites})}
        unusable = [name for name, values in needed.items() if values is None or len(values) != len(person_ids)]
        if unusable:
            raise ValueError(f"build_incommuter_fleet: holder_first needs {unusable} with one value per agent "
                             f"({len(person_ids)})")
    holder_columns = ["holder_type", "holder_source_level"] if holder_first else []

    car_mask = modes == "car"
    car_person_ids = person_ids[car_mask]
    empty_types = pd.DataFrame(columns=["type_id", "length", "width", "mode",
                                        "hbefa_cat", "hbefa_tech", "hbefa_size",
                                        "hbefa_emission"])
    if len(car_person_ids) == 0:
        empty_vehicles = pd.DataFrame(columns=[
            "owner_id", "mode", "vehicle_id", "type_id", "critair", "technology",
            "age", "euro", "segment", "powertrain", "euro_class", "brand", "model", *holder_columns])
        return empty_types, empty_vehicles

    df_cars = pd.DataFrame({
        "economic_status": economic_status[car_mask],
        "kreis_ags5": _incommuter_kreis_ags5(orig_ars[car_mask]),
        # Origin Gemeinde + RegioStaR raumtyp are outside ZGB -> not available; the
        # sampler falls back to the Kreis / national levels (logged).
        "gemeinde": np.nan,
        "raumtyp": np.nan,
        "owner_age": ages[car_mask],
    })

    # Derive a deterministic integer seed from the in-commuter rng so the fleet
    # draw is reproducible and decoupled from the rng's mutable internal state.
    fleet_seed = int(rng.integers(0, 2**31 - 1))
    settings = dict(kba_bev_only=kba_bev_only, household_margins=household_margins, powertrain_first=powertrain_first,
                    euro_by_registration_year=euro_by_registration_year, max_ratio_to_registered=max_ratio_to_registered)
    # sample_fleet returns a 3-tuple (df_spec, df_types, validation_summary) under
    # consistency_v2 (default True) and the legacy 2-tuple otherwise; handle both
    # robustly (mirrors braunschweig.synthesis.vehicles.cars.household).
    #
    # population_label: with the all-Kreise 46251 tables (ADR-0081) an in-commuter
    # now finds its REAL home-Kreis fuel/euro mix, so this block is no longer
    # expected at ~100% national fallback -- the label keeps its fallback-rate log
    # distinguishable from the residents' one.
    population_label = "in-commuters (origin outside ZGB)"
    vehicle_ids = [f"{pid}:car" for pid in car_person_ids]
    if holder_first:
        df_cars = df_cars.assign(
            household_id=car_person_ids, car_slot=0, vehicle_id=vehicle_ids,
            work_district=np.asarray(work_districts)[car_mask], commute_km=np.asarray(commute_km)[car_mask])
        _fleet_result = _sample_fleet_per_holder(
            df_cars, data_path, fleet_seed, report={} if report is None else report,
            work_sites=None if site_marque_share is None else np.asarray(work_sites, dtype=object)[car_mask],
            site_marque_share=site_marque_share, area_age=area_age, car_matching=car_matching,
            population_label=population_label, **settings)
    else:
        _fleet_result = fleet.sample_fleet(
            df_cars, data_path, random_seed=fleet_seed, report=report, population_label=population_label, **settings)
    if len(_fleet_result) == 3:
        df_spec, df_vehicle_types, _ = _fleet_result
    else:
        df_spec, df_vehicle_types = _fleet_result

    df_vehicles = pd.DataFrame({
        "owner_id": car_person_ids,
        "mode": "car",
        "vehicle_id": vehicle_ids,
        "type_id": df_spec["type_id"].to_numpy(),
        # critair is empty for the German fleet (HBEFA attributes live on the type);
        # technology/age/euro mirror the resident household frame writer columns.
        "critair": "",
        "technology": df_spec["powertrain"].to_numpy(),
        "age": df_spec["age"].to_numpy(),
        "euro": df_spec["euro_class"].to_numpy(),
        "segment": df_spec["segment"].to_numpy(),
        "powertrain": df_spec["powertrain"].to_numpy(),
        "euro_class": df_spec["euro_class"].to_numpy(),
        "brand": df_spec["brand"].to_numpy(),
        "model": df_spec["model"].to_numpy(),
        **{column: df_spec[column].to_numpy() for column in holder_columns},
    })
    return df_vehicle_types, df_vehicles


def _sample_fleet_per_holder(df_cars, data_path, fleet_seed, *, report, work_sites, site_marque_share, area_age,
                             car_matching, population_label, **settings):
    """The cars of :func:`build_incommuter_fleet` with ``holder_first``: holder, marques of the work site, car, age.

    ``df_cars`` is the frame of the draw with ``household_id`` (the person, who has one car), ``car_slot``, ``vehicle_id``,
    ``work_district`` and ``commute_km``. Returns the cars in the same order and their types.

    With ``car_matching`` every car becomes :data:`CAR_CANDIDATES` rows after its holder and its marques are drawn, and one of
    them is taken at the end.
    """
    from braunschweig.data.kba import fleet_tables
    from braunschweig.synthesis.vehicles import age_assignment, holder, holder_first

    counts = report["holder_first"] = {}
    _, mid_holders, _ = holder.read_tables(data_path)
    df_cars, counts["draw"] = holder_first.draw_commuter_holders(
        df_cars, holder_first.read_rule(data_path), holder_first.read_commute_terms(data_path),
        holder.national_other_share(mid_holders), fleet_seed)
    marques_of = None
    if site_marque_share is not None:
        register = pd.DataFrame({"person_id": df_cars["household_id"], "work_site_id": work_sites})
        df_cars["marque_group"], marques_of, counts["marques"] = holder_first.marque_groups(
            df_cars.assign(owner_id=df_cars["household_id"]), register, fleet_tables.load_site_marques(data_path),
            site_marque_share, fleet_seed)
    if car_matching:
        day_km = 2 * df_cars["commute_km"].to_numpy(dtype=float)
        df_cars = _candidates(df_cars)
        population_label = f"{population_label}, {CAR_CANDIDATES} candidates per car"
        counts["counts_describe"] = f"draws: {CAR_CANDIDATES} candidates per car, one of which is taken; all others: cars"
    df_spec, df_vehicle_types = holder_first.sample_per_holder(
        df_cars, data_path, fleet_seed, marques_of, counts, log_label="incommuters.fleet", population_label=population_label,
        **settings)
    counts["tables"].append(holder_first.COMMUTE_TERMS_FILE)
    if area_age and car_matching:
        df_spec, report["area_age"] = _area_age_of_candidates(df_spec, data_path, fleet_seed)
    elif area_age:
        report["area_age"] = {}
        df_spec = age_assignment.apply_area_age(df_spec, data_path, fleet_seed, report=report["area_age"], expect_area=False)
    if car_matching:
        df_spec, report["car_matching"] = _choose_candidates(df_spec, day_km, data_path, fleet_seed)
        # In the order of the draw, as without the candidates; a type that only candidates left behind have goes.
        df_vehicle_types = df_vehicle_types[df_vehicle_types["type_id"].isin(df_spec["type_id"])].reset_index(drop=True)
    return df_spec, df_vehicle_types


def _candidates(df_cars):
    """:data:`CAR_CANDIDATES` rows per car, one after the other, each with a ``car_slot`` and ``vehicle_id`` of its own.

    The columns that only the draw of the holder needs are left out, because there are ten times the rows.
    """
    rows = df_cars.drop(columns=["work_district", "commute_km"])
    rows = rows.loc[rows.index.repeat(CAR_CANDIDATES)].reset_index(drop=True)
    rows["car_slot"] = np.tile(np.arange(CAR_CANDIDATES), len(df_cars))
    rows["vehicle_id"] = [f"{vehicle_id}:{slot}" for vehicle_id, slot in zip(rows["vehicle_id"], rows["car_slot"])]
    return rows


def _area_age_of_candidates(df_spec, data_path, fleet_seed):
    """The age step on the first candidate of every car, then on the second, and so on; returns the cars and the counts.

    The step exchanges ages between the cars of an origin Kreis, size, drive type and status. Many of these groups have one
    car only, which keeps its age. With all candidates at once such a car would exchange with its own candidates, and company
    cars would get younger than they are without the candidates.
    """
    from collections import Counter

    from braunschweig.synthesis.vehicles import age_assignment

    seeds = np.random.SeedSequence(fleet_seed, spawn_key=(*_CAR_MATCHING_SPAWN_KEY, 1)).generate_state(CAR_CANDIDATES)
    parts, counts, selected = [], Counter(), None
    for slot, seed in enumerate(seeds):
        of_slot = {}
        parts.append(age_assignment.apply_area_age(df_spec[df_spec["car_slot"].eq(slot)], data_path, int(seed), report=of_slot,
                                                   expect_area=False))
        selected = of_slot.pop("selected")
        counts.update(of_slot)
    return pd.concat(parts).loc[df_spec.index], {
        "counts_describe": f"{CAR_CANDIDATES} candidates per car, one of which is taken", "selected": selected, **counts}


def _choose_candidates(df_spec, day_km, data_path, fleet_seed):
    """Take one of the :data:`CAR_CANDIDATES` consecutive rows per car, more often the kinds that drive ``day_km`` to work.

    The probability of a candidate is proportional to the lift of its drive type, age and size for the distance of the day:
    how much more often this kind is among the cars driven to work over that distance than among all cars (MiD 2023,
    ``car_matching.read_work_lifts``). ``day_km`` has one value per car. ASSUMPTION: the car drives to work and back and
    nowhere else.

    ASSUMPTION: a motorhome is taken as often as it is among the candidates of its commuter, as in the draw without them. MiD has
    no motorhomes among its cars, so the lift of their size class says nothing about them. Its weight is therefore the mean lift
    of the other candidates, and without another candidate all weights are equal. The mean lifts of the report leave them out.

    The random numbers come from a generator of their own. Returns the chosen rows and the counts for the report. Raises
    ``ValueError`` if a candidate has no usable lift; there is no fallback to an unweighted choice.
    """
    from braunschweig.synthesis.vehicles import car_matching

    classes = car_matching.car_codes(df_spec)
    day_class = car_matching.work_day_codes(day_km)
    lifts = car_matching.read_work_lifts(data_path).set_index([*car_matching.CAR_CLASSES, "day_km_class"])["lift"]
    lift = lifts.reindex(pd.MultiIndex.from_arrays(
        [*(classes[name] for name in car_matching.CAR_CLASSES), np.repeat(day_class, CAR_CANDIDATES)])
    ).to_numpy(dtype=float).reshape(-1, CAR_CANDIDATES)
    unusable = ~(np.isfinite(lift) & (lift > 0))
    if unusable.any():
        raise ValueError(f"[incommuters] {unusable.sum()} of {lift.size} candidate cars have no lift above 0 in "
                         f"{car_matching.WORK_LIFTS_FILE}")

    motorhome = df_spec["segment"].eq(car_matching.MOTORHOME_SEGMENT).to_numpy(dtype=bool).reshape(lift.shape)
    others = (~motorhome).sum(axis=1)
    mean_of_others = np.where(others > 0, np.where(motorhome, 0.0, lift).sum(axis=1) / np.maximum(others, 1), 1.0)
    weight = np.where(motorhome, mean_of_others[:, None], lift)

    cars = np.arange(len(lift))
    limits = weight.cumsum(axis=1)
    rng = np.random.default_rng(np.random.SeedSequence(fleet_seed, spawn_key=_CAR_MATCHING_SPAWN_KEY))
    # The product can be rounded up to the last limit.
    choice = np.minimum((limits <= (rng.random(len(lift)) * limits[:, -1])[:, None]).sum(axis=1), CAR_CANDIDATES - 1)
    chosen = cars * CAR_CANDIDATES + choice

    def mean_or_none(lifts):
        return float(lifts.mean()) if len(lifts) else None

    chosen_lift, chosen_motorhome = lift[cars, choice], motorhome[cars, choice]

    def mean_lifts(of_class):
        return {"cars": int(of_class.sum()),
                "mean_lift_of_the_candidates": mean_or_none(lift[of_class[:, None] & ~motorhome]),
                "mean_lift_of_the_chosen": mean_or_none(chosen_lift[of_class & ~chosen_motorhome])}

    drive = classes["drive"].to_numpy()
    report = {"cars": len(lift), "candidates_per_car": CAR_CANDIDATES,
              "motorhomes": {"candidates": int(motorhome.sum()), "chosen": int(chosen_motorhome.sum())},
              "by_day_km_class": {name: mean_lifts(day_class == name) for name in car_matching.WORK_DAYS_FROM_KM},
              "share_by_drive": {name: {"candidates": float((drive == name).mean()),
                                        "chosen": float((drive[chosen] == name).mean())} for name in car_matching.DRIVES}}
    logger.info("[incommuters] cars by the length of the commute: %s", report)
    return df_spec.iloc[chosen].reset_index(drop=True), report


def _build_legacy_vehicles(person_ids, modes):
    """Legacy single-type in-commuter cars (no ``data_path`` supplied).

    Kept for legacy callers / unit tests that build in-commuter frames without a
    German fleet ``data_path``: one ``default_car`` per car-mode in-commuter with
    the four legacy attributes, exactly the pre-F6 behaviour (byte-identical).
    """
    owners = [pid for pid, m in zip(person_ids, modes) if m == "car"]
    return pd.DataFrame({
        "owner_id": owners,
        "mode": "car",
        "vehicle_id": [f"{pid}:car" for pid in owners],
        "type_id": "default_car",
        "critair": "Crit'air 1",
        "technology": "Gazole",
        "age": 0,
        "euro": 6,
    })


def _build_incommuter_passenger_vehicles(person_ids):
    """One ``car_passenger`` vehicle per in-commuter, mirroring
    ``synthesis.vehicles.passengers.default`` for residents.

    ``car_passenger`` is a network-routed mode (eqasim core
    ``NETWORK_MODES = [car, car_passenger, truck]``) that the in-loop discrete mode
    choice can assign to ANY agent regardless of car ownership. Without a
    ``car_passenger`` vehicle the MATSim router aborts with
    "Could not retrieve vehicle id from person ... for mode: car_passenger". The car
    builders emit only ``car`` (and only for car-mode agents), so every in-commuter is
    given a ``car_passenger`` vehicle here. The writer columns mirror
    :func:`_build_legacy_vehicles` / ``synthesis.vehicles.passengers.default`` exactly;
    the ``default_car_passenger`` type is contributed once by the resident passengers
    stage and de-duplicated downstream, so it is not re-emitted here.
    """
    person_ids = np.asarray(person_ids)
    return pd.DataFrame({
        "owner_id": person_ids,
        "mode": "car_passenger",
        "vehicle_id": [f"{pid}:car_passenger" for pid in person_ids],
        "type_id": "default_car_passenger",
        "critair": "Crit'air 1",
        "technology": "Gazole",
        "age": 0,
        "euro": 6,
    })


def _empty_frames(crs, bound_s=None):
    """Zero-row frames (the flag-OFF / no-agent path) so the merge is a perfect no-op.

    They carry the zero ``day_bound`` report too (``bound_s`` None when the stage is off), so the key is always
    present (ADR-0172); likewise ``donor_draw`` (the sampler report without agents).
    """
    return dict(
        day_bound=_plans.empty_day_bound(bound_s),
        donor_draw=_donor_draw.empty_report(),
        persons=pd.DataFrame(columns=["person_id"]),
        trips=pd.DataFrame(columns=["person_id"]),
        activities=pd.DataFrame(columns=["person_id"]),
        locations=gpd.GeoDataFrame({"person_id": []}, geometry=[], crs=crs),
        vehicles=pd.DataFrame(columns=["owner_id", "vehicle_id", "mode"]),
        vehicle_types=pd.DataFrame(columns=["type_id", "length", "width", "mode",
                                            "hbefa_cat", "hbefa_tech", "hbefa_size",
                                            "hbefa_emission"]),
        households=pd.DataFrame(columns=["household_id", "person_id"]),
        validation=pd.DataFrame(columns=["ars5", "direction", "mode", "entry_kind",
                                         "entry_x", "entry_y", "gate_id"]),
        mode_target=pd.DataFrame(columns=["direction", "mode", "share_pct_target"]),
        od_target=pd.DataFrame(columns=["ars5", "direction", "n_target"]))


#: Every module whose source decides a value of the in-commuter frames this stage returns.
#: synpp hashes only THIS module's source, so each of them could otherwise be edited while a
#: warm cache kept serving in-commuters built under the previous rule (#327 gate):
#: ``demand`` expands the OD flows into agents and mints their ids, ``gate_assignment`` picks
#: every agent's cordon gate, ``mode_balancer`` decides the realised mode split,
#: ``mode_reference`` owns the distance bands and the mode restriction, ``plans`` owns the
#: shared plan repairs, ``mikrozensus.reference`` maps an origin ARS to the Bundesland whose
#: mode reference is applied, and ``constants`` carries ``ROUTED_DETOUR_FACTOR``, with which
#: every straight-line distance here is converted.
_HELPER_MODULES = (_gate_choice, worker_days,
                   _home_choice, _plans, _constants, _demand, _donor_draw, _gate_assignment, _mode_balancer,
                   _mode_reference, _mikrozensus_reference, _pt_connections, _day_end_margin,
                   _pt_reachability, _network_times, _gate_facility_links, _incommuter_classes, _site_floors,
                   _night_return, _registered_proportions)

#: The same requirement for the four helpers reached through FUNCTION-LEVEL imports, hashed by
#: dotted NAME because no module object exists at this file's top level (``pt_reachability``,
#: which weights the entry stations, is a module-level helper above):
#: ``incommuter_origins`` places the origins, ``network`` owns the clip-signature check,
#: ``external_workplaces`` supplies the Gemeinden the destinations are drawn in, and
#: ``fleet_sampling_de`` draws the in-commuters' vehicles.
_DEFERRED_HELPER_MODULE_NAMES = (
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.data.cordon.incommuter_origins",
    "braunschweig.data.cordon.network",
    "braunschweig.data.external_workplaces",
    "braunschweig.synthesis.vehicles.fleet_sampling_de",
    # The holder of the in-commuters' cars, their draw per holder and their ages (#917), whose rounding is in
    # university_assignment.
    "braunschweig.synthesis.locations.university_assignment",
    "braunschweig.synthesis.vehicles.age_assignment",
    # The kinds of cars that drive to work over the length of the commute (#929).
    "braunschweig.synthesis.vehicles.car_matching",
    "braunschweig.synthesis.vehicles.holder",
    "braunschweig.synthesis.vehicles.holder_first",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.data.cordon.external_points",
    # The header reader of the weight table of the home choice (incommuter_home_choice, ADR-0261).
    "braunschweig.data.csv_header",
    # The stay rules and classes of the work-time classes (classify_stay), imported by incommuter_classes (ADR-0219).
    "braunschweig.calibration.work_time_classes",
    # The cut extent of the gate entry link selection (ADR-0167) used by the network gate time (ADR-0217), and the
    # portal id prefix gate_facility_links imports.
    "braunschweig.data.spatial.cordon",
    "braunschweig.synthesis.portal_trips.config_keys",
    "braunschweig.data.kba.feasible_fuels",
    "braunschweig.data.kba.fleet_tables",
    "braunschweig.data.kba.hsn_tsn",
    "braunschweig.ipf.joint_age_size",
    "braunschweig.synthesis.vehicles.age_income",
    "braunschweig.synthesis.vehicles.euro_phase_in",
    "braunschweig.synthesis.vehicles.fleet_validation",
    "braunschweig.synthesis.vehicles.hbefa",
    "braunschweig.synthesis.vehicles.model_given_powertrain",
    "braunschweig.synthesis.vehicles.power",
    "braunschweig.synthesis.vehicles.segment",
    "braunschweig.synthesis.vehicles.variant_power",
    "braunschweig.synthesis.vehicles.wohnmobile_age",
    # The timetable check of the pt days (#488, function-level imports of _pt_check): the batch pt router and
    # its connection rule, the schedule reader, the walk limit (plan_check) and the end of the simulated day
    # (plan_validation, with its own imports).
    "braunschweig.data.transit.connections",
    "braunschweig.data.transit.router_cache",
    "braunschweig.data.transit.schedule",
    "braunschweig.matsim.config_modules",
    "braunschweig.matsim.scenario.sumo_config",
    "braunschweig.matsim.simulation.mode_choice_reach",
    "braunschweig.matsim.simulation.model_parameters",
    "braunschweig.matsim.simulation.plan_check",
    "braunschweig.matsim.simulation.plan_check_limits",
    "braunschweig.popsim.plan_validation",
    # high_income by the resident 5000 EUR rule (_high_income, ADR-0191).
    "braunschweig.popsim.income",
    "braunschweig.popsim.closure_dwell",
    "data.hts.hts",
    # Declared stages this stage runs as libraries, and their imports (ADR-0194): the DAG edge covers their
    # output, not this code. The batch pt router of the timetable check starts through ``matsim.runtime.eqasim``.
    "matsim.runtime.eqasim",
    "matsim.runtime.git",
    "matsim.runtime.java",
    "matsim.runtime.maven",
    "matsim.runtime.process_watchdog",
)


#: Digest name in the token and config key of each table of the floor shares (the keys and defaults are owned by
#: ``site_floors``, shared with the workplace exchange).
_FLOOR_TABLE_KEYS = {"site_sectors_table": _site_floors.KEY_SITE_SECTORS_PATH,
                     "sector_shares_table": _site_floors.KEY_SECTOR_SHARES_PATH,
                     "site_shift_shares_table": _site_floors.KEY_SITE_SHIFT_SHARES_PATH}


def _site_floor_shares_on(context) -> bool:
    """Whether the floor shares apply: the classes of commuters from outside and the switch of the floor shares are
    both on (the keys are declared by :func:`configure` only while the classes are on)."""
    return bool(context.config(_incommuter_classes.KEY_ENABLED)) and bool(
        context.config(_incommuter_classes.KEY_SITE_FLOOR_SHARES_ENABLED))


def _night_days_on(context) -> bool:
    """Whether the night days apply: the classes of commuters from outside and the night switch are both on (the
    night key is declared by :func:`configure` only while the classes are on)."""
    return bool(context.config(_incommuter_classes.KEY_ENABLED)) and bool(
        context.config(_incommuter_classes.KEY_NIGHT_DAYS_ENABLED))


def _morning_reference_path(context) -> str:
    """The SrV morning-departure table of the night days: relative to ``data_path`` (an absolute path is kept), the
    key and default of the residents' night shift day (``night_return``)."""
    return os.path.join(str(context.config("data_path")), str(context.config(_night_return.KEY_REFERENCE_PATH)))


def _floor_table_paths(context) -> dict:
    """The three committed tables of the floor shares (an absolute path is kept by ``os.path.join``)."""
    data_path = str(context.config("data_path"))
    return {name: os.path.join(data_path, context.config(key)) for name, key in _FLOOR_TABLE_KEYS.items()}


def _read_site_floor_shares(paths: dict) -> pd.DataFrame:
    """``site_id, shift_class, floor_share`` of every site of the tables (``site_floors.site_floor_shares``).

    Raises ``FileNotFoundError`` naming a missing table (and the switch that turns the floor shares off) and
    ``ValueError`` from the readers and from ``site_floor_shares`` for a table they refuse or a site in both share
    tables. The workplace exchange additionally checks the sites against the pinned-sites table; a site the places
    do not carry has no agent here, so it changes nothing.
    """
    for name, path in paths.items():
        if not os.path.isfile(path):
            raise FileNotFoundError(f"[incommuters] the {name.replace('_', ' ')} of the floor shares is missing: {path} "
                                    f"(switch the floor shares off with "
                                    f"{_incommuter_classes.KEY_SITE_FLOOR_SHARES_ENABLED} false)")
    return _site_floors.site_floor_shares(
        _site_floors.read_site_sectors(paths["site_sectors_table"]),
        _site_floors.read_sector_shares(paths["sector_shares_table"]),
        _site_floors.read_site_shift_shares(paths["site_shift_shares_table"]))


def _home_choice_on(context) -> bool:
    """Whether the homes are drawn from the workplace (the switch is declared by :func:`configure` only with the
    cordon on)."""
    return bool(context.config("cordon_enabled")) and bool(context.config(KEY_HOME_CHOICE_ENABLED))


def _origin_weights_path(context) -> str:
    return os.path.join(str(context.config("data_path")), str(context.config(KEY_ORIGIN_WEIGHTS_PATH)))


def validate(context):
    """Include shared plan repairs and the VG250 archive in synpp's stage cache identity.

    A deferred module that fails to import raises rather than being skipped: skipping it
    would keep the stale cached in-commuters alive exactly when the helper is broken.

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it), plus
    ``files``: the content digest of the VG250-EW archive keyed by its dataset id ``vg250_ew``.
    ``execute`` loads the archive (``external_workplaces._load_gemeinden``) only on the real-origin
    path, i.e. with ``cordon_enabled`` AND ``cordon_incommuter_real_origin``; otherwise the archive
    is not touched (it may be absent) and the digest is ``None``. The real-origin key is declared
    by ``configure`` only while the cordon is on, hence the order of the reads.

    While the cordon, the classes and the floor shares are on, the site table, the division shares and the site
    shift shares enter ``files`` as text digests (the names of :data:`_FLOOR_TABLE_KEYS`) and are checked here
    (:func:`_read_site_floor_shares`: a missing or refused table stops the DAG build). With the floor shares off
    they are neither read nor digested.

    While the cordon, the classes and the night days are on, the SrV morning-departure table of the night days
    (``braunschweig.shift_days.morning_departure_reference_path``) enters ``files`` as the text digest
    ``morning_departure_reference``; a missing table stops the DAG build. With the night days off it is neither
    read nor digested.

    With the home choice on, its weight table (:data:`KEY_ORIGIN_WEIGHTS_PATH`) enters ``files`` as the text digest
    ``incommuter_origin_weights``; a missing or invalid table, or one built for another ring, stops the DAG build.
    With the switch off it is neither read nor digested.

    With the cordon on and ``vehicles_method`` ``household``, the tables that the fleet draw reads enter ``files`` under
    their file names (``fleet_tables.draw_paths``); a missing table of a fleet switch stops the DAG build and names its
    builder. The local type catalogue enters where it exists and decides the drive types, that is without
    ``fleet_powertrain_first_enabled``. With ``fleet_holder_first_incommuters_enabled`` also the tables per holder, the two
    rules of the company cars, the holder tables, and with their switches the ages per holder and the marques of the work
    sites enter. Both rules are read here, so a missing or unusable one stops the DAG build, too. The same holds for the table
    of the kinds of cars that drive to work (``car_matching.WORK_LIFTS_FILE``) with ``fleet_car_matching_enabled``.
    """
    reads_vg250 = bool(context.config("cordon_enabled")) and bool(
        context.config("cordon_incommuter_real_origin"))
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    token["files"] = {"vg250_ew": (synpp_tokens.input_file_sha256(
        os.path.join(context.config("data_path"), context.config("germany.population_path")),
        "VG250 archive") if reads_vg250 else None)}
    if context.config("cordon_enabled") and context.config(_pt_connections.KEY_ENABLED):
        from braunschweig.data.transit import connections  # noqa: PLC0415
        token["walking"] = connections.walk_token(context)
    if context.config("cordon_enabled") and context.config(KEY_GATE_TIME_MODEL) == GATE_TIME_MODEL_NETWORK:
        token["crossing_penalty_s"] = gate_time_crossing_penalty_s(context)
    if bool(context.config("cordon_enabled")) and _site_floor_shares_on(context):
        floor_paths = _floor_table_paths(context)
        _read_site_floor_shares(floor_paths)
        token["files"].update({name: synpp_tokens.text_file_sha256(path) for name, path in floor_paths.items()})
    if bool(context.config("cordon_enabled")) and _night_days_on(context):
        # The SrV morning-departure table of the night days, hashed by content as git stores it; missing: DAG error.
        path = _morning_reference_path(context)
        if not os.path.isfile(path):
            raise RuntimeError(f"[incommuters] morning-departure reference of the night days not found: {path} (set "
                               f"{_night_return.KEY_REFERENCE_PATH}, or switch the night days off with "
                               f"{_incommuter_classes.KEY_NIGHT_DAYS_ENABLED} false)")
        token["files"]["morning_departure_reference"] = synpp_tokens.text_file_sha256(path)
    if context.config("cordon_enabled") and context.config(worker_days.KEY_ENABLED):
        token["files"]["external_worker_days"] = synpp_tokens.text_file_sha256(
            os.path.join(context.config("data_path"), worker_days.REFERENCE))
        token["files"]["external_worker_days_srv"] = synpp_tokens.text_file_sha256(
            os.path.join(context.config("data_path"), worker_days.SRV_REFERENCE))
    if _home_choice_on(context):
        path = _origin_weights_path(context)
        if not os.path.isfile(path):
            raise RuntimeError(f"[incommuters] weight table of the home choice not found: {path} (set "
                               f"{KEY_ORIGIN_WEIGHTS_PATH}, or switch it off with {KEY_HOME_CHOICE_ENABLED} false)")
        table_buffer_m = _home_choice.load_weights(path).source_buffer_m
        if table_buffer_m != float(context.config("cordon_network_source_buffer_m")):
            raise ValueError(f"[incommuters] {path} was built for a ring of {table_buffer_m:.0f} m, but "
                             f"cordon_network_source_buffer_m is {context.config('cordon_network_source_buffer_m')}; "
                             f"rebuild the table, or set {KEY_HOME_CHOICE_ENABLED} false")
        token["files"]["incommuter_origin_weights"] = synpp_tokens.text_file_sha256(path)
    if context.config("cordon_enabled") and context.config("vehicles_method") == "household":
        from braunschweig.data.kba import fleet_tables, hsn_tsn

        powertrain_first = context.config("fleet_powertrain_first_enabled")
        holder_first_on = context.config(KEY_FLEET_HOLDER_FIRST)
        paths = fleet_tables.draw_paths(
            context.config("data_path"), household_margins=context.config("fleet_household_margins_enabled"),
            powertrain_first=powertrain_first, registered_ages=context.config("fleet_registered_proportions_enabled"),
            holder_first=holder_first_on)
        if holder_first_on:
            from braunschweig.synthesis.vehicles import age_assignment, holder, holder_first

            holder_first.read_rule(context.config("data_path"))
            holder_first.read_commute_terms(context.config("data_path"))
            paths.update(fleet_tables.existing_paths(context.config("data_path"), [
                holder_first.RULE_FILE, holder_first.COMMUTE_TERMS_FILE, *holder.HOLDER_FILES,
                *([age_assignment.TABLE] if context.config("fleet_area_age_enabled") else []),
                *([fleet_tables.SITE_MARQUES_TABLE] if context.config("fleet_site_marques_enabled") else [])]))
        if context.config(KEY_FLEET_CAR_MATCHING):
            from braunschweig.synthesis.vehicles import car_matching

            car_matching.read_work_lifts(context.config("data_path"))
            paths.update(fleet_tables.existing_paths(context.config("data_path"), [car_matching.WORK_LIFTS_FILE]))
        token["files"].update({name: synpp_tokens.text_file_sha256(path) for name, path in paths.items()})
        catalogue = os.path.join(context.config("data_path"), hsn_tsn.HSN_TSN_RELATIVE_PATH)
        if not powertrain_first and os.path.exists(catalogue):
            token["files"]["hsn_tsn_lookup"] = synpp_tokens.input_file_sha256(catalogue, "type catalogue")
    return token


def _configure_fleet_holder_first(context):
    """Read the switches of the holder and of the kind of the in-commuter cars, check what they need and request the places of
    the workplaces.

    Raises ``ValueError`` with both keys for a missing requirement, never falls back to the draw without a holder.
    """
    holder_first = context.config(KEY_FLEET_HOLDER_FIRST, True)
    if context.config(KEY_FLEET_CAR_MATCHING, True) and not holder_first:
        raise ValueError(f"{KEY_FLEET_CAR_MATCHING} needs {KEY_FLEET_HOLDER_FIRST}: true. Change it, or set "
                         f"{KEY_FLEET_CAR_MATCHING} to false.")
    if not holder_first:
        return
    for key in FLEET_HOLDER_FIRST_NEEDS:
        if not context.config(key):
            raise ValueError(f"{KEY_FLEET_HOLDER_FIRST} needs {key}: true. Change it, or set {KEY_FLEET_HOLDER_FIRST} to "
                             "false.")
    # The residents' switches (ADR-0303, ADR-0238).
    context.config("fleet_area_age_enabled", True)
    site_marques = context.config("fleet_site_marques_enabled", True)
    share = context.config("fleet_site_marque_share", 1.0)
    if site_marques:
        if not 0 < share <= 1:
            raise ValueError(f"fleet_site_marque_share is {share}, expected a value in (0, 1]")
        context.stage(WORKPLACE_PLACES_STAGE)


def configure(context):
    context.config("cordon_enabled", False)
    context.config("random_seed")
    if not context.config("cordon_enabled"):
        return
    context.config("cordon_incommuter_time_chronology", True)
    context.config(worker_days.KEY_ENABLED, False)
    context.config("data_path")
    context.config("sampling_rate")
    context.config("braunschweig.political_prefix")
    # The German NDS fleet draw for in-commuter cars (Task F6) is active only when
    # the resident fleet uses the household method; otherwise the in-commuter cars
    # keep the legacy single default-car row (OFF-equivalence).
    context.config("vehicles_method", "default")
    context.config("fleet_kba_bev_only_enabled", True)
    # The residents' switch: drive type and Euro class from the household cars of the origin Kreis (ADR-0290).
    context.config("fleet_household_margins_enabled", True)
    # The residents' switch: the drive type before the model series (ADR-0291).
    context.config("fleet_powertrain_first_enabled", True)
    # The residents' switches: Euro classes by registration year (ADR-0299), ages near the registered cars (ADR-0300).
    context.config("fleet_euro_by_registration_year_enabled", True)
    _registered_proportions.limit_or_none(
        context.config("fleet_registered_proportions_enabled", True),
        context.config("fleet_registered_proportions_max_ratio", _registered_proportions.DEFAULT_MAX_RATIO))
    if context.config("vehicles_method") == "household":
        _configure_fleet_holder_first(context)
    context.config("cordon_gate_speed_kmh", 30.0)
    # PT in-commuter boarding: accessibility multiplier for one-transfer rail stations.
    # direct stations weight 1.0; transfer stations weight ``cordon_pt_transfer_penalty``.
    # A lower value further de-emphasises transfer stations relative to direct ones.
    # Must be in (0, 1]; default 0.5 (transfer stations get half the weight of direct).
    context.config("cordon_pt_transfer_penalty", 0.5)
    # PT station distance-gravity: distance-decay slope (per km) applied as
    # exp(beta * dist_to_zgb_km) in weight_entry_stations.  Should be <= 0 (closer
    # stations preferred).  Default -0.05 mirrors ``cordon_gravity_beta`` (road cordon
    # gravity); set to 0.0 to disable (flat within-Kreis decay).
    # ASSUMPTION: -0.05/km is chosen to mirror the road cordon gravity and has no
    # committed calibration target in this repository.  Straight-line distance is a
    # proxy for travel time; actual routing is handled by the MATSim router after network
    # injection.  Re-calibrate against observed in-commuter PT boarding origins when data
    # are available.
    context.config("cordon_pt_gravity_beta", -0.05)
    # Real in-ring in-commuter origin placement (Task 4b).  When True, agents whose
    # source Kreis has at least one Gemeinde representative point within the source-
    # network ring receive a real population-weighted origin home point drawn from those
    # in-ring Gemeinden instead of the road gate / rail station.  Default True:
    # the feature is active by default so it is not silently skipped; set to False to
    # reproduce the pre-4b byte-identical behaviour (no additional rng draws consumed).
    context.config("cordon_incommuter_real_origin", True)
    # Home and entry gate from the workplace (ADR-0261). The gate draw has its own slope; the capacity exponent is that
    # of the gate stage (same key and default, owned by braunschweig.synthesis.cordon_gates).
    if context.config(KEY_HOME_CHOICE_ENABLED, DEFAULT_HOME_CHOICE_ENABLED):
        if not context.config("cordon_incommuter_real_origin"):
            raise ValueError(f"{KEY_HOME_CHOICE_ENABLED} needs cordon_incommuter_real_origin: true (it replaces the draw "
                             "of the real homes); without real homes set it to false, it is on by default")
        context.config(KEY_ORIGIN_WEIGHTS_PATH, DEFAULT_ORIGIN_WEIGHTS_PATH)
        validate_home_gate_work_slope_per_km(context.config(KEY_HOME_GATE_WORK_SLOPE_PER_KM,
                                                            DEFAULT_HOME_GATE_WORK_SLOPE_PER_KM))
        validate_home_rule_only_max_share(context.config(_home_choice.KEY_RULE_ONLY_MAX_SHARE,
                                                         _home_choice.DEFAULT_RULE_ONLY_MAX_SHARE))
        context.config("cordon_gravity_capacity_exponent", 1.0)
    # Mode balancer (Task B7).  When True, the Mikrozensus-drawn modes are passed through
    # balance_incommuter_modes before the PT station placement step so the global PT count
    # is conserved under the rail-access constraint (no net PT loss from rail-less Kreise).
    # Default True: the feature is active by default.  Set to False to reproduce the
    # legacy lossy PT->car reassignment (byte-identical for same rng seed).
    context.config("cordon_incommuter_mode_balance", True)
    # Per-Bundesland in-commuter mode reference (#129).  When True, each in-commuter
    # draws its commute mode from its origin Bundesland's Mikrozensus reference
    # (GENESIS 12251-0105/0106) instead of one national blend; origin Laender missing
    # from the margin CSVs fall back to the national reference (logged).  Default True:
    # the traceable regional reference is used by default.  Set to False to reproduce
    # the single-national-reference behaviour (byte-identical for the same seed).
    context.config("cordon_incommuter_mode_reference_by_bundesland", True)
    # Declared unconditionally (independent of real_origin) so execute() can verify the
    # pre-clipped osm/cordon ring was built with the configured source buffer
    # (verify_clip_signature) -- a stale clip would silently change the road extent.
    context.config("cordon_network_source_buffer_m", 45000.0)
    context.config("osm_path", "osm")
    context.config("data_path")
    # Donor re-draw until the day fits the bound (#467); the bound needs the day-end margin keys in any case.
    validate_time_redraw_max_attempts(context.config(KEY_TIME_REDRAW_MAX_ATTEMPTS, DEFAULT_TIME_REDRAW_MAX_ATTEMPTS))
    # Re-balancing of the in-commuter pt count after the timetable check (#467; active with the balancer and the check).
    pt_share_tolerance = context.config(KEY_PT_SHARE_TOLERANCE, DEFAULT_PT_SHARE_TOLERANCE)
    if not 0.0 <= float(pt_share_tolerance) < 1.0:
        raise ValueError(f"{KEY_PT_SHARE_TOLERANCE} must be in [0, 1) (relative), got {pt_share_tolerance}")
    rebalance_max_iterations = context.config(KEY_REBALANCE_MAX_ITERATIONS, DEFAULT_REBALANCE_MAX_ITERATIONS)
    if int(rebalance_max_iterations) < 0:
        raise ValueError(f"{KEY_REBALANCE_MAX_ITERATIONS} must be >= 0, got {rebalance_max_iterations}")
    # Smallest effective donor pool of the commute window of the donor draw (ADR-0191, decision 4).
    validate_donor_min_effective_pool(context.config(KEY_DONOR_MIN_EFFECTIVE_POOL, DEFAULT_DONOR_MIN_EFFECTIVE_POOL))
    # Early and late days like the residents at the same kind of place (ADR-0219, decision 14): the resident shares
    # and the places of the workplaces. Both stages lie downstream of the reporting-day trips, which request no
    # in-commuter stage (checked with `python -m braunschweig.documentation dag`).
    # The switch of the night days is declared whatever the classes say, so execute can log that it does not apply
    # without them (no silent ignore); its keys below are declared only with the classes on.
    night_days_on = context.config(_incommuter_classes.KEY_NIGHT_DAYS_ENABLED,
                                   _incommuter_classes.DEFAULT_NIGHT_DAYS_ENABLED)
    if context.config(_incommuter_classes.KEY_ENABLED, _incommuter_classes.DEFAULT_ENABLED):
        validate_donor_min_effective_pool(context.config(
            _incommuter_classes.KEY_SHIFT_DONOR_MIN_EFFECTIVE_POOL,
            _incommuter_classes.DEFAULT_SHIFT_DONOR_MIN_EFFECTIVE_POOL),
            key=_incommuter_classes.KEY_SHIFT_DONOR_MIN_EFFECTIVE_POOL)
        _incommuter_classes.validate_fallback_warn_share(context.config(
            _incommuter_classes.KEY_FALLBACK_WARN_SHARE, _incommuter_classes.DEFAULT_FALLBACK_WARN_SHARE))
        context.stage(RESIDENT_SHARES_STAGE)
        context.stage(WORKPLACE_PLACES_STAGE)
        # The floor share of the documented shift sites (ADR-0225): the tables and their keys of the workplace
        # exchange (same names, same defaults, owned by site_floors).
        context.config(_incommuter_classes.KEY_SITE_FLOOR_SHARES_ENABLED,
                       _incommuter_classes.DEFAULT_SITE_FLOOR_SHARES_ENABLED)
        context.config(_site_floors.KEY_SITE_SECTORS_PATH, _site_floors.DEFAULT_SITE_SECTORS_PATH)
        context.config(_site_floors.KEY_SECTOR_SHARES_PATH, _site_floors.DEFAULT_SECTOR_SHARES_PATH)
        context.config(_site_floors.KEY_SITE_SHIFT_SHARES_PATH, _site_floors.DEFAULT_SITE_SHIFT_SHARES_PATH)
        # The night days (issue #709): the minimum home stay, the limit on the night days without a fitting morning
        # departure and the SrV morning-departure table of the residents' night shift day (same keys and defaults,
        # owned by night_return).
        if night_days_on:
            validate_night_limits(
                context.config(_night_return.KEY_MIN_HOME_STAY_S, _night_return.DEFAULT_MIN_HOME_STAY_S),
                context.config(_night_return.KEY_MAX_UNPLACED_SHARE, _night_return.DEFAULT_MAX_UNPLACED_SHARE))
            context.config(_night_return.KEY_REFERENCE_PATH, _night_return.DEFAULT_REFERENCE_PATH)
    configure_gate_time(context)
    # Gate of the persons from beyond the ring (ADR-0322): by travel time on the nationwide network, or drawn from the Kreis.
    if (_gate_choice.validate_gate_choice(context.config(_gate_choice.KEY_GATE_CHOICE, _gate_choice.DEFAULT_GATE_CHOICE))
            == _gate_choice.TRAVEL_TIME):
        _gate_choice.validate_max_fallback_share(context.config(_gate_choice.KEY_MAX_FALLBACK_SHARE,
                                                                _gate_choice.DEFAULT_MAX_FALLBACK_SHARE))
        context.stage("braunschweig.data.cordon_gate_times")
    context.config(_day_end_margin.KEY_ENABLED, _day_end_margin.DEFAULT_ENABLED)
    context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S, _day_end_margin.DEFAULT_LAST_ARRIVAL_MARGIN_S)
    configure_pt_check(context)
    context.stage("braunschweig.synthesis.cordon_gates")
    context.stage("braunschweig.data.cordon_pt_gates")
    # External Gemeinden (ars5, ewz, geometry): the population centre of the origin Kreis is the origin of the agent
    # commute the donor is matched on (ADR-0191, decision 4), with or without the real-origin override.
    context.stage("braunschweig.data.cordon_gemeinden")
    context.stage("braunschweig.data.census.pendler")
    context.stage("braunschweig.locations.work")
    # Aliased name (config maps it to the popsim enriched_adapter or the IPF
    # braunschweig.synthesis.population.enriched). Depending on the hard-coded IPF
    # module bypassed the alias and dragged the eqasim HTS-matching subtree
    # (synthesis.population.matched) into popsim runs. Only the max resident
    # person_id / household_id are read (id collision avoidance), which both variants
    # provide, so the population-agnostic aliased dependency is correct.
    context.stage("synthesis.population.enriched")  # RAW, for n_residents
    context.stage("braunschweig.data.inkar.household_income")  # origin-Kreis income level
    # German MiD donor (not ENTD): in-commuter trip TIMING comes from German
    # behaviour. See braunschweig.data.hts.mid_donor and ADR-0191.
    context.stage("braunschweig.data.hts.mid_donor", alias="hts")
    if context.config("cordon_incommuter_real_origin"):
        # ZGB polygon for in-ring test + VG250 config for external Gemeinden loading.
        context.stage("data.spatial.municipalities")
        context.config("cordon_network_source_buffer_m", 45000.0)
        # Mirror the keys declared by braunschweig.data.external_workplaces.configure()
        # so _load_gemeinden(context) can resolve the VG250-EW archive path.
        context.config(
            "germany.population_path",
            "germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip")
        context.config(
            "germany.population_source",
            "vg250-ew_12-31.utm32s.gpkg.ebenen/vg250-ew_ebenen_1231/DE_VG250.gpkg")


def configure_gate_time(context):
    """Declare the gate time model (ADR-0217) and, for ``network_free_flow``, what :func:`_gate_time_lookup` reads:
    the pre-cut network of ``matsim.scenario.supply.processed`` (requested also with the pt connection check off) and
    the inputs of the gate entry link selection with the keys and defaults of the facilities stage (ADR-0167); with real
    homes also the switch of the direct way home -> workplace (ADR-0262), which changes nothing otherwise. The
    facilities stage itself is never requested: it requests these agents (a cycle)."""
    model = validate_gate_time_model(context.config(KEY_GATE_TIME_MODEL, DEFAULT_GATE_TIME_MODEL))
    if model != GATE_TIME_MODEL_NETWORK:
        return
    if context.config("cordon_incommuter_real_origin"):
        context.config(KEY_DIRECT_HOME_WORK_TIME_ENABLED, DEFAULT_DIRECT_HOME_WORK_TIME_ENABLED)
    validate_gate_time_factor(context.config(KEY_GATE_TIME_FACTOR, DEFAULT_GATE_TIME_FACTOR))
    validate_gate_time_hourly_factors(context.config(KEY_GATE_TIME_HOURLY_FACTORS,
                                                     list(DEFAULT_GATE_TIME_HOURLY_FACTORS)))
    max_snap_distance_m = context.config(KEY_GATE_TIME_MAX_SNAP_DISTANCE_M, DEFAULT_GATE_TIME_MAX_SNAP_DISTANCE_M)
    if not float(max_snap_distance_m) > 0.0:
        raise ValueError(f"{KEY_GATE_TIME_MAX_SNAP_DISTANCE_M} must be > 0 (m), got {max_snap_distance_m}")
    max_home_snap_distance_m = context.config(KEY_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M,
                                              DEFAULT_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M)
    if not float(max_home_snap_distance_m) > 0.0:
        raise ValueError(f"{KEY_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M} must be > 0 (m), got {max_home_snap_distance_m}")
    max_fallback_share = context.config(KEY_GATE_TIME_MAX_FALLBACK_SHARE, DEFAULT_GATE_TIME_MAX_FALLBACK_SHARE)
    if not 0.0 <= float(max_fallback_share) <= 1.0:
        raise ValueError(f"{KEY_GATE_TIME_MAX_FALLBACK_SHARE} must be in [0, 1], got {max_fallback_share}")
    max_unresolved = context.config(KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE, DEFAULT_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE)
    if not 0.0 <= float(max_unresolved) <= 1.0:
        raise ValueError(f"{KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE} must be in [0, 1], got {max_unresolved}")
    from braunschweig.matsim.scenario import sumo_config  # noqa: PLC0415
    from braunschweig.matsim.simulation import model_parameters  # noqa: PLC0415
    # Volatile: only the crossing penalty in the file counts here, and it enters validate() by its value.
    context.config(model_parameters.KEY_PATH, model_parameters.DEFAULT_PATH, volatile=True)
    # Here as well, because a run of the synthesis alone does not contain the preparation of the simulation.
    sumo_config.configure_one_junction_delay(context, gate_time_crossing_penalty_s(context))
    context.stage("matsim.scenario.supply.processed")
    # The region (union of the municipalities): the region and ring speeds of the workplace and home access gaps, and
    # the selection's extent.
    context.stage("data.spatial.municipalities")
    # The facilities stage pins the gate homes to the selected entry link only with this switch (same key and default
    # as there); off, no gate has a known inbound direction and every gate time starts under both ends.
    if context.config(KEY_GATE_FACILITY_LINKS_ENABLED, True):
        context.config("cordon_gate_facility_link_minimum_capacity_veh_per_h",
                       _gate_facility_links.DEFAULT_MINIMUM_CAPACITY_VEH_PER_H)
        context.config("cordon_gate_facility_link_maximum_distance_m", _gate_facility_links.DEFAULT_MAXIMUM_DISTANCE_M)
        context.config("cordon_network_buffer_fraction", 0.10)


def gate_time_crossing_penalty_s(context) -> float:
    """Seconds a car loses at a crossing, in the gate times as in the simulation (ADR-0320); part of the cache token of
    the stages that call :func:`configure_gate_time`, where the key of the file is volatile."""
    from braunschweig.matsim.simulation import model_parameters  # noqa: PLC0415

    return model_parameters.crossing_penalty_s(context.config(model_parameters.KEY_PATH))


def _gate_time_lookup(context, gates):
    """The :class:`~braunschweig.data.cordon.network_times.GateTimeLookup` on the pre-cut network (ADR-0217), or
    ``None`` for ``straight_line_speed``; and the report's description of its source (model, network file name and
    content digest, gates per start rule of the selection)."""
    model = context.config(KEY_GATE_TIME_MODEL)
    if model != GATE_TIME_MODEL_NETWORK:
        return None, {"model": model}
    from braunschweig.data.spatial.cordon import build_cordon_polygon, buffer_m_from_fraction  # noqa: PLC0415

    supply = context.stage("matsim.scenario.supply.processed")
    network_path = os.path.join(context.path("matsim.scenario.supply.processed"), supply["network_path"])
    # One parse serves the times and the gate entry link selection (selection_links: the selection's link schema).
    crossing_penalty_s = gate_time_crossing_penalty_s(context)
    node_xy, links = _network_times.read_car_link_times(network_path, crossing_penalty_s=crossing_penalty_s)
    region = context.stage("data.spatial.municipalities").geometry.union_all()
    # The region speed v_region for the access gap of workplaces, once per run from this network (ADR-0217). Every
    # driving agent has a workplace, so it is always computed with the network model.
    inside = _network_times.free_speed_kmh(node_xy, links, region, inside=True)
    logger.info("[incommuters] region speed for the workplace access gap: %.1f km/h over %d snap-candidate links "
                "(%.0f km) inside the region", inside["speed_kmh"], inside["n_links"], inside["length_km"])
    region_report = {"work_gap_speed": "computed", "work_gap_speed_kmh": inside["speed_kmh"],
                     "work_gap_speed_n_links": inside["n_links"], "work_gap_speed_length_km": inside["length_km"]}
    # The ring speed v_ring for the access gap of real homes, once per run from this network (ADR-0217).
    # Only real homes have a gap, so without real origins it is neither computed nor able to fail the stage.
    if context.config("cordon_incommuter_real_origin"):
        ring = _network_times.free_speed_kmh(node_xy, links, region, inside=False)
        logger.info("[incommuters] ring speed for the home access gap: %.1f km/h over %d snap-candidate links "
                    "(%.0f km) outside the region", ring["speed_kmh"], ring["n_links"], ring["length_km"])
        ring_report = {"home_gap_speed": "computed", "home_gap_speed_kmh": ring["speed_kmh"],
                       "home_gap_speed_n_links": ring["n_links"], "home_gap_speed_length_km": ring["length_km"]}
    else:
        ring_report = {"home_gap_speed": "not computed (cordon_incommuter_real_origin off: no real home, no gap)",
                       "home_gap_speed_kmh": None}
    if context.config(KEY_GATE_FACILITY_LINKS_ENABLED):
        # The entry link a vehicle really crosses into the cut extent on, exactly as the facilities stage selects it.
        df_muni = context.stage("data.spatial.municipalities")
        extent = build_cordon_polygon(
            df_muni, buffer_m_from_fraction(df_muni, float(context.config("cordon_network_buffer_fraction"))))
        selection = _gate_facility_links.select_gate_facility_links(
            gates, _network_times.selection_links(node_xy, links), extent,
            minimum_capacity_veh_per_h=float(context.config("cordon_gate_facility_link_minimum_capacity_veh_per_h")),
            maximum_distance_m=float(context.config("cordon_gate_facility_link_maximum_distance_m")))
        gate_links, start_rule = _network_times.gate_start_rules(gates, selection)
        unresolved = dict(check_unresolved_gates(selection,
                                                 float(context.config(KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE))),
                          gate_link_selection="on")
    else:
        # The facilities stage does not pin the gate homes to an entry link: no gate has a known inbound direction.
        gate_links, start_rule = _network_times.gate_start_rules(gates, None)
        logger.warning("[incommuters] gate time: %s is off, so every one of the %d gates starts on both ends of its "
                       "own link", KEY_GATE_FACILITY_LINKS_ENABLED, len(start_rule))
        unresolved = {"gate_link_selection": "off", "n_gates": len(start_rule)}
    max_snap_distance_m = float(context.config(KEY_GATE_TIME_MAX_SNAP_DISTANCE_M))
    # A gate whose own link is not a car link of this network starts on the car link nearest to its point (counted).
    lookup = _network_times.GateTimeLookup(
        node_xy, links, gate_links, start_rule=start_rule, max_snap_distance_m=max_snap_distance_m,
        max_home_snap_distance_m=float(context.config(KEY_GATE_TIME_MAX_HOME_SNAP_DISTANCE_M)),
        gate_points={g: (point.x, point.y) for g, point in zip(gates["gate_id"], gates.geometry)})
    starts = lookup.resolve_start_links()
    remapped = starts.loc[starts["remapped"], ["gate_id", "gate_link_id", "start_link_id"]]
    if len(remapped):
        logger.warning("[incommuters] gate time: %d of %d gates (%.1f %%) have no car link of their own on the network "
                       "and start on the nearest car link: %s", len(remapped), len(starts),
                       100.0 * len(remapped) / len(starts), remapped.to_dict("records"))
    source = {"model": model, "network_file": os.path.basename(network_path),
              "network_sha256": synpp_tokens.input_file_sha256(network_path, "pre-cut car network"),
              "n_network_nodes": int(len(node_xy)), "n_car_links": int(len(links)), **unresolved,
              "crossing_penalty_s": crossing_penalty_s,
              # The snap rule the check script reads back, so no second copy of these values exists.
              "max_snap_distance_m": max_snap_distance_m,
              "max_home_snap_distance_m": lookup.max_home_snap_distance_m,
              **region_report, **ring_report,
              "snap_excluded_highway_parts": list(lookup.snap_excluded_highway_parts),
              "n_gates_remapped": int(len(remapped)),
              "remapped_gates": [{k: str(v) for k, v in row.items()} for row in remapped.to_dict("records")]}
    return lookup, source


def check_unresolved_gates(selection, max_unresolved_share) -> dict:
    """Count the gates the entry link selection does not resolve (they run under ``both_ends``, ADR-0217), log the
    rate (WARN when any) and raise above ``max_unresolved_share`` (by gates): most gates unresolved means the
    selection is broken (a wrong extent or CRS), not that the gates lack an inward link. Returns the counts."""
    n_gates = int(len(selection))
    is_unresolved = (selection["status"] != _gate_facility_links.STATUS_LINKED).to_numpy()
    n_unresolved = int(is_unresolved.sum())
    share = n_unresolved / n_gates if n_gates else 0.0
    message = (f"[incommuters] gate time start: entry link resolved for {n_gates - n_unresolved} of {n_gates} gates, "
               f"unresolved (both ends of the gate's own link) {n_unresolved} ({100.0 * share:.1f} %)")
    if share > float(max_unresolved_share):
        raise RuntimeError(f"{message}; above the limit {KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE} = "
                           f"{max_unresolved_share}: the gate entry link selection is broken (a wrong municipalities "
                           "frame or extent, a wrong CRS, or a minimum capacity above the gate roads)")
    (logger.warning if n_unresolved else logger.info)(message)
    return {"n_gates": n_gates, "n_gates_unresolved": n_unresolved, "unresolved_gate_share": share,
            "max_unresolved_gate_share": float(max_unresolved_share),
            "unresolved_gates": [{"gate_id": str(g), "reason": str(r)} for g, r in
                                 zip(selection.loc[is_unresolved, "gate_id"], selection.loc[is_unresolved, "reason"])]}


def _write_gate_time_outputs(context, frames, source):
    """``incommuters_report.json`` (the gate time model, its source and fallback counts; with the classes of the
    commuters from outside also their report ``shift_classes``, ADR-0219; with the homes drawn from the workplace also
    ``home_choice``, ADR-0261; with the gates by travel time also ``gate_choice``, ADR-0322;
    with the settings of ADR-0290 and ADR-0291 also ``fleet``, the counts of the car draw) and,
    with the network model, ``incommuter_gate_times.csv`` (one row per agent) in ``context.path()`` (ADR-0217)."""
    import json  # noqa: PLC0415

    report = {"gate_time": dict(source, **frames.get("gate_time", {}))}
    if "employment_days" in frames:
        days = frames["employment_days"]
        counts = days.groupby(["land", "distance_class", "reference_land", "regional_weight", "day_state",
                               "protected_shift", "workplace_visit"]).size().rename("persons")
        counts.to_csv(os.path.join(context.path(), "external_worker_days.csv"))
        frames["day_quota_audit"].to_csv(os.path.join(context.path(), "external_worker_quota_check.csv"), index=False)
        survey = pd.read_csv(os.path.join(context.config("data_path"), worker_days.SRV_REFERENCE), comment="#")
        worker_days.compare_to_srv(days, survey).to_csv(
            os.path.join(context.path(), "external_worker_days_vs_srv.csv"), index=False)
        report["reporting_days"] = {"registered": len(days), "visiting": int(days.workplace_visit.sum()),
                                    "national_reference": int(days.reference_land.eq("DE").sum()),
                                    "shift_home_days": int((days.protected_shift & days.day_state.isin(worker_days.HOME)).sum()),
                                    "shift_and_routing_diagnostics_scope": "employment stock before day selection"}
    report.update({name: frames[name] for name in ("shift_classes", "home_choice", "gate_choice", "fleet") if name in frames})
    if "gate_times" in frames:
        frames["gate_times"].to_csv(os.path.join(context.path(), GATE_TIMES_FILE), index=False)
    with open(os.path.join(context.path(), REPORT_FILE), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)


def execute(context):
    crs = "EPSG:25832"
    if not context.config("cordon_enabled"):
        return _empty_frames(crs)

    # Guard: the pre-clipped osm/cordon ring must have been built with the configured
    # cordon_network_source_buffer_m, else data.osm.cleaned silently uses a stale road
    # extent. Warns if the ring predates the clip-signature guard; raises on a mismatch.
    import os as _os
    from braunschweig.data.cordon.network import verify_clip_signature
    verify_clip_signature(
        _os.path.join(context.config("data_path"), context.config("osm_path")),
        float(context.config("cordon_network_source_buffer_m")),
    )

    from braunschweig.data.mikrozensus.reference import (
        build_mode_reference_by_bundesland, load_commute_mode_by_distance,
        source_bundeslaender)

    gate_volume = context.stage("braunschweig.synthesis.cordon_gates")
    residents = context.stage("synthesis.population.enriched")
    _hts_households, hts_persons, hts_trips = context.stage("hts")
    rng = np.random.default_rng(int(context.config("random_seed")) + 100000)

    real_origin = bool(context.config("cordon_incommuter_real_origin"))
    mode_balance = bool(context.config("cordon_incommuter_mode_balance"))
    # The Gemeinden of the agent commute (ADR-0191, decision 4): always the cordon_gemeinden stage; the real-origin
    # override below replaces them by the frame with ``gem_ags`` it needs (same VG250 source and CRS).
    gemeinden_df = context.stage("braunschweig.data.cordon_gemeinden")
    zgb_polygon = None
    source_buffer_m = 45000.0

    if real_origin:
        from braunschweig.data.external_workplaces import _load_gemeinden  # noqa: PLC0415
        # Dissolve ZGB municipalities into a single polygon for the in-ring test.
        df_muni = context.stage("data.spatial.municipalities")
        zgb_polygon = df_muni.geometry.union_all()
        source_buffer_m = float(context.config("cordon_network_source_buffer_m"))
        # Reuse the canonical loader (includes gem_ags length/prefix assertions).
        gemeinden_raw = _load_gemeinden(context)
        gemeinden_df = gemeinden_raw.to_crs(crs)[["ars5", "gem_ags", "ewz", "geometry"]].copy()
        print(
            f"[braunschweig.incommuters] real-origin ON: "
            f"{len(gemeinden_df)} external Gemeinden loaded for in-ring origin draw "
            f"(source_buffer_m={source_buffer_m:.0f} m)",
            flush=True,
        )

    # Resolve the BA-Pendler flows once (reused for the OD-target frame inside
    # build_incommuter_frames and to derive the source Bundeslaender below).
    flows = context.stage("braunschweig.data.census.pendler")

    # Per-Bundesland mode reference (#129, default ON).  Build ONLY the references for
    # the Bundeslaender actually present among the in-commuter source Kreise (fewer IPF
    # fits); origin Laender without a reference fall back to national inside
    # build_incommuter_frames (logged).  When the flag is off, pass None so the mode
    # draw is byte-identical to the single-national-reference behaviour.
    if bool(context.config("cordon_incommuter_mode_reference_by_bundesland")):
        present_bundeslaender = source_bundeslaender(flows["orig_ars"])
        mode_reference_by_bundesland = build_mode_reference_by_bundesland(
            context.config("data_path"), bundeslaender=present_bundeslaender)
        print(
            f"[braunschweig.synthesis.incommuters] per-Bundesland mode reference ON: "
            f"built references for {len(mode_reference_by_bundesland)}/"
            f"{len(present_bundeslaender)} source Bundeslaender "
            f"{present_bundeslaender} (others -> national fallback)",
            flush=True,
        )
    else:
        mode_reference_by_bundesland = None

    gate_time_lookup, gate_time_source = _gate_time_lookup(context, gate_volume["gates"])
    shift_days_enabled = bool(context.config(_incommuter_classes.KEY_ENABLED))
    fleet_holder_first = context.config("vehicles_method") == "household" and bool(context.config(KEY_FLEET_HOLDER_FIRST))
    site_marques = fleet_holder_first and bool(context.config("fleet_site_marques_enabled"))
    reporting_days = bool(context.config(worker_days.KEY_ENABLED))
    site_floor_shares = (_read_site_floor_shares(_floor_table_paths(context))
                         if _site_floor_shares_on(context) else None)
    night_days_enabled = shift_days_enabled and _night_days_on(context)
    if not shift_days_enabled and bool(context.config(_incommuter_classes.KEY_NIGHT_DAYS_ENABLED)):
        logger.warning("[incommuters] %s is on but %s is off: the night days need the classes of the commuters from "
                       "outside, so no in-commuter gets a night day in this run",
                       _incommuter_classes.KEY_NIGHT_DAYS_ENABLED, _incommuter_classes.KEY_ENABLED)
    night_limits = (validate_night_limits(context.config(_night_return.KEY_MIN_HOME_STAY_S),
                                          context.config(_night_return.KEY_MAX_UNPLACED_SHARE))
                    if night_days_enabled else (_night_return.DEFAULT_MIN_HOME_STAY_S,
                                                _night_return.DEFAULT_MAX_UNPLACED_SHARE))
    # The keys of the home choice are declared only with its switch on.
    home_choice_options = ({} if not _home_choice_on(context) else dict(
        origin_weights=_home_choice.load_weights(_origin_weights_path(context)),
        gate_beta=validate_home_gate_work_slope_per_km(context.config(KEY_HOME_GATE_WORK_SLOPE_PER_KM)),
        gate_capacity_exponent=float(context.config("cordon_gravity_capacity_exponent")),
        home_random_seed=int(context.config("random_seed")),
        home_rule_only_max_share=validate_home_rule_only_max_share(
            context.config(_home_choice.KEY_RULE_ONLY_MAX_SHARE))))
    gate_choice_options = {}
    if context.config(_gate_choice.KEY_GATE_CHOICE) == _gate_choice.TRAVEL_TIME:
        gate_choice_options = dict(
            national_gate_times=context.stage("braunschweig.data.cordon_gate_times"),
            far_home_seed=int(context.config("random_seed")),
            gate_time_choice_max_fallback_share=float(context.config(_gate_choice.KEY_MAX_FALLBACK_SHARE)))
    frames = build_incommuter_frames(
        flows=flows,
        zgb_kreise={str(p) for p in context.config("braunschweig.political_prefix")},
        sampling_rate=float(context.config("sampling_rate")),
        gates=gate_volume["gates"], assignment=gate_volume["assignment"],
        zgb_work=context.stage("braunschweig.locations.work"),
        mode_reference=load_commute_mode_by_distance(context.config("data_path")),
        hts_persons=hts_persons, hts_trips=hts_trips, person_col="person_id",
        # Offsets are max+1, NOT count/nunique: resident person/household ids need not
        # be a contiguous [0, n) range, and any overlap would make injected ids
        # collide with residents -> interleaved (household_id, person_id) sort ->
        # a person ends up with zero activities (population writer assertion).
        n_residents=int(residents["person_id"].max()) + 1,
        n_resident_households=int(residents["household_id"].max()) + 1,
        rng=rng,
        gate_speed_kmh=float(context.config("cordon_gate_speed_kmh")),
        pt_entry_stops=context.stage("braunschweig.data.cordon_pt_gates"),
        pt_transfer_penalty=float(context.config("cordon_pt_transfer_penalty")),
        pt_gravity_beta=float(context.config("cordon_pt_gravity_beta")),
        inkar_income=context.stage("braunschweig.data.inkar.household_income"),
        # data_path drives the German NDS fleet draw for the in-commuter cars
        # (Task F6); only set it when the German fleet is active so OFF keeps the
        # legacy single default-car in-commuter rows.
        data_path=(context.config("data_path")
                   if context.config("vehicles_method") == "household"
                   else None),
        kba_bev_only=context.config("fleet_kba_bev_only_enabled"),
        household_margins=bool(context.config("fleet_household_margins_enabled")),
        powertrain_first=bool(context.config("fleet_powertrain_first_enabled")),
        euro_by_registration_year=bool(context.config("fleet_euro_by_registration_year_enabled")),
        max_ratio_to_registered=_registered_proportions.limit_or_none(
            context.config("fleet_registered_proportions_enabled"), context.config("fleet_registered_proportions_max_ratio")),
        holder_first=fleet_holder_first,
        site_marque_share=float(context.config("fleet_site_marque_share")) if site_marques else None,
        area_age=fleet_holder_first and bool(context.config("fleet_area_age_enabled")),
        car_matching=fleet_holder_first and bool(context.config(KEY_FLEET_CAR_MATCHING)),
        real_origin=real_origin,
        gemeinden=gemeinden_df,
        zgb_polygon=zgb_polygon,
        source_buffer_m=source_buffer_m,
        mode_balance=mode_balance,
        mode_reference_by_bundesland=mode_reference_by_bundesland,
        repair_chronology=context.config("cordon_incommuter_time_chronology"),
        pt_check=_pt_check(context) if context.config(_pt_connections.KEY_ENABLED) else None,
        time_bound_s=_time_bound_s(context),
        time_redraw_max_attempts=int(context.config(KEY_TIME_REDRAW_MAX_ATTEMPTS)),
        pt_share_tolerance=float(context.config(KEY_PT_SHARE_TOLERANCE)),
        rebalance_max_iterations=int(context.config(KEY_REBALANCE_MAX_ITERATIONS)),
        donor_min_effective_pool=validate_donor_min_effective_pool(context.config(KEY_DONOR_MIN_EFFECTIVE_POOL)),
        gate_time_lookup=gate_time_lookup,
        gate_time_factor=(validate_gate_time_factor(context.config(KEY_GATE_TIME_FACTOR))
                          if gate_time_lookup is not None else DEFAULT_GATE_TIME_FACTOR),
        gate_time_hourly_factors=(validate_gate_time_hourly_factors(context.config(KEY_GATE_TIME_HOURLY_FACTORS))
                                  if gate_time_lookup is not None else None),
        home_gap_speed_kmh=gate_time_source.get("home_gap_speed_kmh"),
        work_gap_speed_kmh=gate_time_source.get("work_gap_speed_kmh"),
        gate_time_max_fallback_share=(float(context.config(KEY_GATE_TIME_MAX_FALLBACK_SHARE))
                                      if gate_time_lookup is not None else DEFAULT_GATE_TIME_MAX_FALLBACK_SHARE),
        # Declared only with the network times and real homes (configure_gate_time).
        direct_home_work_time_enabled=(gate_time_lookup is not None and real_origin
                                       and bool(context.config(KEY_DIRECT_HOME_WORK_TIME_ENABLED))),
        shift_days_enabled=shift_days_enabled,
        resident_class_shares=context.stage(RESIDENT_SHARES_STAGE) if shift_days_enabled else None,
        workplace_places=context.stage(WORKPLACE_PLACES_STAGE) if shift_days_enabled or site_marques else None,
        day_reference=(pd.read_csv(os.path.join(context.config("data_path"), worker_days.REFERENCE),
                                   dtype={"land": str}) if reporting_days else None),
        day_seed=int(context.config("random_seed")) if reporting_days else None,
        class_random_seed=int(context.config("random_seed")) if shift_days_enabled else None,
        shift_donor_min_effective_pool=(validate_donor_min_effective_pool(
            context.config(_incommuter_classes.KEY_SHIFT_DONOR_MIN_EFFECTIVE_POOL),
            key=_incommuter_classes.KEY_SHIFT_DONOR_MIN_EFFECTIVE_POOL) if shift_days_enabled
            else _incommuter_classes.DEFAULT_SHIFT_DONOR_MIN_EFFECTIVE_POOL),
        shift_class_fallback_warn_share=(float(context.config(_incommuter_classes.KEY_FALLBACK_WARN_SHARE))
                                         if shift_days_enabled else _incommuter_classes.DEFAULT_FALLBACK_WARN_SHARE),
        site_floor_shares=site_floor_shares,
        night_days_enabled=night_days_enabled,
        morning_departure_reference=(_night_return.load_reference(_morning_reference_path(context))
                                     if night_days_enabled else None),
        night_min_home_stay_s=night_limits[0], night_max_unplaced_share=night_limits[1],
        **home_choice_options,
        **gate_choice_options,
    )
    _write_gate_time_outputs(context, frames, gate_time_source)
    print(f"[braunschweig.synthesis.incommuters] {len(frames['persons'])} in-commuters "
          f"injected ({(frames['trips'].get('mode', pd.Series(dtype=object)) == 'pt').sum() // 2} PT, rest car)")
    return frames


def _time_bound_s(context):
    """The latest allowed return arrival (s) of an in-commuter day: the end of the simulated day minus the day-end
    margin when it is enabled. One number for the donor re-draw (``time_bound_s``) and ``PtCheck.bound_s``."""
    bound_s = float(MAX_PLAN_TIME_SECONDS)
    if context.config(_day_end_margin.KEY_ENABLED):
        bound_s -= _day_end_margin.check_margin(context.config(_day_end_margin.KEY_LAST_ARRIVAL_MARGIN_S), bound_s)
    return bound_s


def configure_pt_check(context):
    """Declare what :func:`_pt_check` reads, for every in-commuter stage that checks its pt days (employees #488,
    students #528): the switch, the shift window and step, the warn share, the station candidates (validated; unused
    by the students), the batch pt router and its supply stages. The day-end margin keys of the shift bound
    (:func:`_time_bound_s`) are declared by each stage itself, because its donor re-draw needs them anyway."""
    # The batch pt router on the pre-cut network and schedule, as for the portal pt stays.
    if not context.config(_pt_connections.KEY_ENABLED, _pt_connections.DEFAULT_ENABLED):
        return
    _pt_connections.shift_offsets_s(
        float(context.config(_pt_connections.KEY_SHIFT_WINDOW_S, _pt_connections.DEFAULT_SHIFT_WINDOW_S)),
        float(context.config(_pt_connections.KEY_SHIFT_STEP_S, _pt_connections.DEFAULT_SHIFT_STEP_S)))
    context.config(_pt_connections.KEY_WARN_SHARE, _pt_connections.DEFAULT_WARN_SHARE)
    # Station re-draw before the switch to car (#467): entry stations tried in total per pt in-commuter.
    n_station_candidates = context.config(_pt_connections.KEY_STATION_CANDIDATES,
                                          _pt_connections.DEFAULT_STATION_CANDIDATES)
    _pt_connections.validate_station_candidates(n_station_candidates)
    from braunschweig.data.transit import connections as _connections  # noqa: PLC0415
    _connections.configure(context)
    context.stage("matsim.runtime.eqasim")
    context.stage("matsim.runtime.java")
    context.config("processes", volatile=True)
    context.config("matsim_threads", None, volatile=True)
    context.stage("matsim.scenario.supply.processed")
    context.stage("matsim.scenario.supply.gtfs")


def _pt_check(context):
    """The timetable check of the pt days (#488): the batch pt router of ``braunschweig.data.transit.connections``
    on the pre-cut network and schedule, its connection rule over all stops of the schedule (an in-commuter's home
    station may lie outside the cut extent), and the shift bound = end of the simulated day minus the day-end margin.
    """
    import functools
    import os
    from braunschweig.data.transit import connections  # noqa: PLC0415
    from braunschweig.data.transit.schedule import read_schedule  # noqa: PLC0415
    from braunschweig.matsim.simulation import plan_check  # noqa: PLC0415

    supply = context.stage("matsim.scenario.supply.processed")
    supply_dir = context.path("matsim.scenario.supply.processed")
    schedule_path = os.path.join(supply_dir, supply["schedule_path"])
    vehicles_path = os.path.join(context.path("matsim.scenario.supply.gtfs"),
                                 context.stage("matsim.scenario.supply.gtfs")["vehicles_path"])
    config_path = connections.write_router_config(
        os.path.join(context.path(), "incommuter_pt_router_config.xml"),
        network_path=os.path.join(supply_dir, supply["network_path"]), schedule_path=schedule_path,
        vehicles_path=vehicles_path, walk=connections.walk_teleportation(context))
    from braunschweig.data.transit.router_cache import PrefetchRouter  # noqa: PLC0415
    # ADR-0196: one router start per shift loop; the loop's rounds are answered from the prefetched superset.
    router = PrefetchRouter(functools.partial(
        connections.route_batch, context, config_path=config_path,
        threads=int(context.config("matsim_threads") or context.config("processes")),
        work_dir=os.path.join(context.path(), INCOMMUTER_ROUTER_WORK_DIR)), label="incommuter pt check")
    all_stop_ids = set(read_schedule(schedule_path).stops)
    walk_max_m = float(plan_check.DEFAULT_WALK_MAX_DISTANCE_M)

    latest_arrival_s = connections.latest_arrival_s(context)  # ADR-0185, #573; None when the check is off

    def probe(tasks):
        trips, legs = router(tasks)
        return connections.connection_mask(trips, legs, inside_stop_ids=all_stop_ids, walk_max_m=walk_max_m,
                                           task_ids=tasks["identifier"].astype(str),
                                           latest_arrival_s=latest_arrival_s, label="incommuter pt check")

    bound_s = _time_bound_s(context)
    return _pt_connections.PtCheck(
        probe=probe, shift_window_s=float(context.config(_pt_connections.KEY_SHIFT_WINDOW_S)),
        shift_step_s=float(context.config(_pt_connections.KEY_SHIFT_STEP_S)), bound_s=bound_s,
        warn_share=float(context.config(_pt_connections.KEY_WARN_SHARE)),
        station_candidates=int(context.config(_pt_connections.KEY_STATION_CANDIDATES)), prefetch=router.prefetched)
