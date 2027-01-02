import io, gzip
import collections
import itertools
import logging

import numpy as np
import pandas as pd

import matsim.writers as writers
from matsim.writers import backlog_iterator

logger = logging.getLogger(__name__)

#: Person attribute name and Java type per optional rbW column (see
#: OPTIONAL_PERSON_FIELDS). Written as a pair: a person whose plan source is unknown
#: has NEITHER value, so neither attribute is written for it. The second pair holds the business
#: trips between two stays at work that left the plan (ADR-0316).
RBW_PERSON_ATTRIBUTES = (
    ("rbw_legs_count", "rbwLegsCount", "java.lang.Integer", int),
    ("rbw_distance_km", "rbwDistanceKm", "java.lang.Double", float),
    ("business_legs_count", "businessLegsCount", "java.lang.Integer", int),
    ("business_distance_km", "businessDistanceKm", "java.lang.Double", float),
)

PASSENGER_AVAILABILITY_VALUES = frozenset(("none", "some", "all"))

#: Zone-based parking costs (issue #436, ADR-0139). Only the braunschweig.matsim.scenario.population
#: wrapper attaches the parking columns (through braunschweig.parking.attach); this writer only writes
#: them when the frames carry them. A pipeline that runs THIS stage (no alias to the wrapper) would
#: therefore write plans without a single parkingZone next to the tariff model and the
#: braunschweigParking module that the preparation writes -- a run pricing no stay -- so configure
#: rejects the flag instead.
KEY_PARKING_ZONES_ENABLED = "parking_zones_enabled"
#: The alias a run config needs for the zone-based parking costs.
PARKING_WRITER_ALIAS = "matsim.scenario.population: braunschweig.matsim.scenario.population"

# eqasim-bs#442 (portal trips): an activity of type PORTAL_GATE_ACTIVITY_TYPE gets the Boolean activity
# attribute PORTAL_GATE_ATTRIBUTE=true, an identification marker that tells a portal gate from an outside
# activity of the eqasim cutter (no Java code of the production configuration reads it, ADR-0141). This
# vendored module does not import braunschweig code, so the two names are literals;
# tests/test_population_writer_portal_gate.py pins them to braunschweig.synthesis.portal_trips.config_keys
# (PORTAL_GATE_ACTIVITY_ATTRIBUTE, OUTSIDE_PURPOSE).
PORTAL_GATE_ACTIVITY_TYPE = "outside"
PORTAL_GATE_ATTRIBUTE = "portalGate"

# eqasim-bs#679 (stroll rule): an activity whose optional column OUT_AND_BACK_STROLL_COLUMN is True gets the
# Boolean activity attribute OUT_AND_BACK_STROLL_ATTRIBUTE=true, which the Java stroll rule of the mode choice
# reads (the trip INTO the activity stays on walk/bicycle). Literals for the same reason as above;
# tests/test_population_stroll_attribute.py pins the column to
# braunschweig.synthesis.locations.secondary_chainsolvers.OUT_AND_BACK_STROLL_COLUMN.
OUT_AND_BACK_STROLL_COLUMN = "is_out_and_back_stroll"
OUT_AND_BACK_STROLL_ATTRIBUTE = "outAndBackStroll"

# eqasim-bs#679 (loop lengths for analyses): a stroll placed at the place it starts from (a loop) gets the
# Boolean activity attribute LOOP_STROLL_ATTRIBUTE=true, and an activity whose INCOMING trip that placement
# makes zero-length (the trip into a loop, or the trip out of it when it ends at the loop's place) gets that trip's survey
# diary length in km as LOOP_TRIP_DIARY_DISTANCE_ATTRIBUTE (java.lang.Double). No Java code reads them; they
# let analyses of the plans count the walked and cycled kilometres (docs/codebase/notes/leisure-loops.md).
# Literals for the same reason as above; tests/test_population_loop_attributes.py pins the columns to
# braunschweig.synthesis.commute_day.spatial_locations_day, which writes them.
LOOP_STROLL_COLUMN = "is_loop_stroll"
LOOP_STROLL_ATTRIBUTE = "loopStroll"
LOOP_TRIP_DIARY_DISTANCE_COLUMN = "loop_trip_diary_distance_km"
LOOP_TRIP_DIARY_DISTANCE_ATTRIBUTE = "loopTripDiaryDistanceKm"


def configure(context):
    """synpp configure of this stage: the writer's own declarations plus the parking-zone guard.

    synpp substitutes an alias for the stage name, so this function runs only in pipelines where
    this plain writer IS the ``matsim.scenario.population`` stage; the braunschweig wrapper calls
    :func:`declare_writer_inputs` instead and declares the flag itself.
    """
    declare_writer_inputs(context)
    if context.config(KEY_PARKING_ZONES_ENABLED, False):
        raise ValueError(
            "[population] %s is true, but this pipeline writes the MATSim plans with the plain "
            "matsim.scenario.population stage, which attaches no parking attribute: the preparation "
            "would write the parking tariff model and the braunschweigParking module, yet no "
            "activity would carry a parkingZone, so the run would price no parking stay. Alias the "
            "writer to the braunschweig wrapper that attaches the attributes (aliases: %s, wired as "
            "in configs/base_bs.yml or configs/fixtures/config_popsim_open_braunschweig.yml), or set "
            "%s: false."
            % (KEY_PARKING_ZONES_ENABLED, PARKING_WRITER_ALIAS, KEY_PARKING_ZONES_ENABLED))


def declare_writer_inputs(context):
    """Declare the stages and config keys the writer reads (shared with the braunschweig wrapper)."""
    context.stage("synthesis.population.enriched")

    context.stage("synthesis.population.activities")
    context.stage("synthesis.population.spatial.locations")

    context.stage("synthesis.population.trips")
    context.stage("synthesis.vehicles.vehicles")

    # Opt-in flag for the Bavaria "isParis" urban-parking code paths
    # (BavariaCarCostModel + munich.* utility shifts). When false (default),
    # neither the person-level nor the activity-level isParis attribute is
    # written, preserving pre-refactor behaviour (Decision D-5). When true,
    # the BS inner ring is emitted on activities and the resident flag on
    # persons, activating 3 EUR/h parking cost for non-residents to the
    # urban core.
    context.config("enable_urban_parking", False)

    # Braunschweig A2: write the realistic continuous monthly income (EUR) as a
    # numeric person attribute "householdIncomeEur" (java.lang.Double) in addition
    # to the legacy categorical "householdIncome" string. Default True (the
    # behaviour-driving income for Java mode choice); set False for byte-identical
    # pre-A2 output (the attribute is simply not written).
    context.config("write_income_eur", True)

    # Re-mode the initial-plan car-driver legs of carless persons to car_passenger
    # before writing (and thus before MATSim's pre-loop RunPopulationRouting). With
    # the household vehicle fleet a person in a 0-car household owns no "car"
    # vehicle, but its HTS-donor plan can still carry a car-driver leg -> MATSim
    # aborts routing with "Could not retrieve vehicle id ... for mode car". eqasim
    # treats car_availability as a MODE-CHOICE constraint (enforced in-loop by DMC),
    # so a carless person should not start as a car driver. ON: such legs are
    # written as car_passenger (the person owns a car_passenger vehicle), making the
    # initial plan routable and consistent with car_availability. Default False ->
    # byte-identical legacy output (needed only with the household fleet, where
    # carless persons lack a routing car). Region-neutral.
    context.config("remode_carless_car_legs", False)

# is_urban_resident: boolean flag set by the regional enricher (e.g.
# braunschweig.synthesis.population.enriched sets it from inside_braunschweig).
# Written into MATSim XML under the Java-expected attribute key "isParis"
# (the Bavaria fork inherited the IDF/Paris attribute name without renaming
# it; BavariaPredictorUtils.isParisResident reads exactly that key). Setting
# this flag enables the BavariaCarCostModel parking-cost exemption for urban
# residents.
#
# Activity-side isParis: in addition to the person flag above, every activity
# whose location lies within the BS inner-ring polygon (<= _URBAN_RADIUS_M of
# the BS Hbf in EPSG:25832) is tagged with isParis=true. This activates the
# Bavaria Java code paths in BavariaCarCostModel.hasParisDestination (3.0
# EUR/h parking cost for non-resident commuters into the urban core) and the
# munich.{car_u, bicycle_u, carPassenger_u} utility shifts in the Bicycle/
# Car/CarPassenger utility estimators. Note that the upstream Bavaria
# defaults for those utility coefficients are 0.0, so only the parking cost
# is currently behaviourally relevant; the utility hooks become active once
# the coefficients are calibrated.
_URBAN_HBF_E = 605170.0  # BS Hbf (EPSG:25832)
_URBAN_HBF_N = 5790274.0
_URBAN_RADIUS_M = 8000.0  # Inner ring 1 (cf. braunschweig/data/vrb/zones.py)

PERSON_FIELDS = [
    "person_id", "household_income", "car_availability", "bicycle_availability",
    "census_household_id", "census_person_id", "household_id",
    "has_license", "has_pt_subscription",
    "hts_id", "hts_household_id",
    "age", "employed", "sex",
    "high_income", "is_urban_resident",  # Bavaria added (urban-area resident, written as isParis)
    "pt_subscription_type",  # Braunschweig added (MiD P24.1 ticket category)
    "household_income_eur",  # Braunschweig added (INKAR-scaled continuous monthly income, EUR)
]

# Optional, ADDITIVE person field. ``housing_tenure`` (Braunschweig completeness
# attribute, MiD income x Wohnen; written as "housingTenure") is appended to the
# projected fields ONLY when the enrichment stage produced the column (flag
# synthesise_housing_tenure ON). When absent, PERSON_FIELDS is used unchanged so
# the output is byte-identical. Kept out of PERSON_FIELDS so the positional
# PERSON_FIELDS.index(...) lookups for the mandatory fields are unaffected.
OPTIONAL_PERSON_FIELDS = [
    "housing_tenure",  # Braunschweig completeness attribute (not consumed by the sim)
    # Braunschweig rbW plan-source facts (popsim_mid): the number of regular
    # work-related trips (regelmaessige berufliche Wege, MiD W_RBW) reported by the
    # plan donor and their total coded distance in km, copied to these column names
    # by braunschweig.popsim.enriched_adapter. Documentation attributes explaining
    # why a person's plan can be short or empty; not consumed by the simulation.
    "rbw_legs_count",
    "rbw_distance_km",
    "business_legs_count",  # business trips between two stays at work, same path and use (ADR-0316)
    "business_distance_km",
    "commute_day_state",  # Braunschweig reporting-day state (ADR-0104; written as commuteDayState)
    "day_absence_state",  # Braunschweig general day absence (ADR-0110; written as dayAbsenceState)
    # MiD passenger availability.  This is intentionally separate from the
    # driver-car attribute above: the Java capability entrypoint consumes it
    # only when the MiD feature produced the column.
    "car_passenger_availability",
    # Zone-based parking costs (issue #436): the resident parking zone containing the
    # person's home (written as residentParkingZone). Present only with parking_zones_enabled.
    "resident_parking_zone",
    # Resident parking districts (parking cost zones v2, spec Amendment C3): the district
    # containing the person's home (written as residentParkingDistrict). Present only with
    # parking_zones_enabled; a second layer, independent of the zone above.
    "resident_parking_district",
    # Parking cost zones v3 (spec A5, assumption E1): True for a person who owns a BEV/PHEV car (written as
    # parkingEvExempt, java.lang.Boolean, only where True). Present only with parking_zones_enabled and
    # parking_ev_exemption_enabled.
    "parking_ev_exempt",
    # Cost of a kilometre of the person's car, EUR per km (issue #930; written as drivingCostPerKm, java.lang.Double).
    # Present only with driving_cost_per_car_enabled, and then for every person.
    "driving_cost_eur_per_km",
    # Cross-cordon in-commuters (eqasim-bs#566): the MATSim subpopulation set by the synthesis
    # (incommuter / student_incommuter), written as the person attribute "subpopulation" that MATSim's
    # replanning and the plan check read. Present only when the in-commuter merge carries it; a missing
    # value writes no attribute, i.e. the default subpopulation of the residents.
    "subpopulation",
]


def effective_person_fields(df_persons):
    """Return PERSON_FIELDS plus any present OPTIONAL_PERSON_FIELDS (in order)."""
    return PERSON_FIELDS + [
        f for f in OPTIONAL_PERSON_FIELDS if f in df_persons.columns
    ]

ACTIVITY_FIELDS = [
    "person_id", "start_time", "end_time", "purpose", "geometry", "location_id"
]

# Optional, ADDITIVE activity fields of the zone-based parking costs (issue #436), attached by
# braunschweig.parking.attach through the braunschweig.matsim.scenario.population wrapper when
# parking_zones_enabled is on:
#   parking_zone -> "parkingZone" (java.lang.String): zone_id of the parking tariff table whose
#                   polygon contains the activity location; NaN outside every zone;
#   parking_free -> "parkingFree" (java.lang.Boolean): free parking at the work/education place,
#                   drawn once per person; a boolean for EVERY activity;
#   parking_district -> "parkingDistrict" (java.lang.String): district_id of the resident parking
#                   district layer (spec Amendment C3) whose polygon contains the activity
#                   location; NaN outside every district. A second layer, independent of
#                   parking_zone: an activity can lie in a district and in no zone and vice versa.
# A further optional activity field of the stroll rule (eqasim-bs#679), carried from the location frame by
# prepare_frames when the day-view location join produced it (secondary_loop_zero_displacement on):
#   is_out_and_back_stroll -> "outAndBackStroll" (java.lang.Boolean): written only where True; a boolean
#                   for EVERY activity, anything else raises.
#   is_loop_stroll -> "loopStroll" (java.lang.Boolean): written only where True; a boolean for EVERY
#                   activity, anything else raises.
#   loop_trip_diary_distance_km -> "loopTripDiaryDistanceKm" (java.lang.Double): written only where set;
#                   NaN means none, a value that is no positive finite number raises.
# Appended to the projected fields ONLY when present, exactly like OPTIONAL_PERSON_FIELDS, so the
# positional ACTIVITY_FIELDS.index(...) lookups are unaffected and frames without the columns are
# written byte-identically.
OPTIONAL_ACTIVITY_FIELDS = [
    "parking_zone",
    "parking_free",
    "parking_district",
    OUT_AND_BACK_STROLL_COLUMN,
    LOOP_STROLL_COLUMN,
    LOOP_TRIP_DIARY_DISTANCE_COLUMN,
]


def effective_activity_fields(df_activities):
    """Return ACTIVITY_FIELDS plus any present OPTIONAL_ACTIVITY_FIELDS (in order)."""
    return ACTIVITY_FIELDS + [
        f for f in OPTIONAL_ACTIVITY_FIELDS if f in df_activities.columns
    ]


def _is_missing_value(value):
    """True for None and the pandas/NumPy missing-value scalars (NaN, pd.NA, NaT)."""
    if value is None:
        return True
    missing = pd.isna(value)
    return isinstance(missing, (bool, np.bool_)) and bool(missing)


#: The text forms of a missing value -- str(np.nan), str(None), str(pd.NA) -- that a broken upstream
#: join or an astype(str) over missing zones leaves in an object column. None of them is a zone id.
_STRINGIFIED_MISSING_VALUES = frozenset(("nan", "None", "<NA>"))


def _parking_zone_id(column, value):
    """Return a present parking zone id, raising ValueError unless it is a non-empty string.

    The id must match a ``zone_id`` of the tariff table the Java cost model reads; a numeric
    value would be written as e.g. "5.0" and only fail at the first priced car trip, so it is
    rejected here instead. The same holds for the text forms of a missing value
    (``_STRINGIFIED_MISSING_VALUES``): outside every zone the value must stay missing, so that
    no attribute is written at all.
    """
    return _parking_id(column, value, "parking zone id string (a zone_id of the parking tariff table)",
                       "outside every zone", "zones")


def _parking_district_id(column, value):
    """Return a present resident parking district id, raising ValueError unless it is a non-empty string.

    The id must match a ``district_id`` of the resident district layer (spec Amendment C3); the Java cost
    model compares the activity's district with the district of the person's home, so a wrong id would
    silently exempt nobody (or the wrong persons). Numbers, empty text and the text forms of a missing value
    are rejected exactly as for zone ids: outside every district the value must stay missing.
    """
    return _parking_id(column, value, "resident parking district id string (a district_id of the resident "
                                      "district layer)", "outside every district", "districts")


def _parking_id(column, value, expected, outside, plural):
    if not isinstance(value, str) or value == "":
        raise ValueError(
            "Invalid %s %r; expected a non-empty %s or a missing value %s." % (column, value, expected, outside))
    if value in _STRINGIFIED_MISSING_VALUES:
        raise ValueError(
            "Invalid %s %r: the text form of a missing value, which a broken upstream join (or an "
            "astype(str) over missing %s) leaves behind; %s the value must stay "
            "missing (NaN/None) so that no attribute is written." % (column, value, plural, outside))
    return value


def _subpopulation(value):
    """Return a present MATSim subpopulation label, raising ValueError unless it is a non-empty string.

    A number or the text form of a missing value (``_STRINGIFIED_MISSING_VALUES``) is no label: MATSim would
    run the person in a subpopulation that no strategy block names. A resident's value stays missing, so that
    no attribute is written and MATSim puts the person in the default subpopulation.
    """
    if not isinstance(value, str) or value == "" or value in _STRINGIFIED_MISSING_VALUES:
        raise ValueError(
            "Invalid subpopulation %r; expected a non-empty label such as 'incommuter', or a missing value "
            "(NaN/None) for a person of the default subpopulation. A text form of a missing value comes from "
            "an astype(str) over missing labels upstream." % (value,))
    return value


def _is_free_parking(value):
    """Whether an activity's ``parking_free`` value is True; raises ValueError unless boolean.

    braunschweig.parking.attach.draw_parking_free assigns a boolean to EVERY activity, so a
    missing or non-boolean value means the row bypassed the draw -- writing it as "not free"
    would silently price that stay as paid, hence the error.
    """
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    raise ValueError(
        "Invalid parking_free %r; expected a boolean from the free-parking draw "
        "(braunschweig.parking.attach.draw_parking_free) for every activity." % (value,))


def _is_ev_exempt(value):
    """Whether a person's ``parking_ev_exempt`` value is True; raises ValueError unless boolean.

    braunschweig.parking.attach.attach_ev_exemption assigns a boolean to EVERY person, so a missing or
    non-boolean value means the row bypassed it -- writing it as "not exempt" would silently price an
    electric car's stay as paid, hence the error.
    """
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    raise ValueError(
        "Invalid parking_ev_exempt %r; expected a boolean from the EV exemption "
        "(braunschweig.parking.attach.attach_ev_exemption) for every person." % (value,))


def _is_out_and_back_stroll(value):
    """Whether an activity's ``is_out_and_back_stroll`` value is True; raises ValueError unless boolean.

    The day-view location join assigns a boolean to EVERY resident activity and the regional writer
    wrapper sets False on the injected agents' rows, so a missing or non-boolean value means a row
    bypassed both -- writing it as "no stroll" would silently free that trip from the stroll rule.
    """
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    raise ValueError(
        "Invalid %s %r; expected a boolean from the day-view location join "
        "(braunschweig.synthesis.commute_day.spatial_locations_day) for every activity."
        % (OUT_AND_BACK_STROLL_COLUMN, value))


def _is_loop_stroll(value):
    """Whether an activity's ``is_loop_stroll`` value is True; raises ValueError unless boolean.

    The day-view location join assigns a boolean to EVERY resident activity and the regional writer
    wrapper sets False on the injected agents' rows, so a missing or non-boolean value means a row
    bypassed both.
    """
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    raise ValueError(
        "Invalid %s %r; expected a boolean from the day-view location join "
        "(braunschweig.synthesis.commute_day.spatial_locations_day) for every activity."
        % (LOOP_STROLL_COLUMN, value))


def _loop_trip_diary_distance_km(value):
    """The diary length (km) to write for an activity, or None where there is none (NaN).

    A value that is neither missing nor a positive finite number cannot be a survey trip length
    (the secondary location stage reads them through the MiD length guard), so it raises.
    """
    if _is_missing_value(value):
        return None
    if (isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool)
            and np.isfinite(value) and value > 0):
        return float(value)
    raise ValueError(
        "Invalid %s %r; expected a positive diary length in km or NaN."
        % (LOOP_TRIP_DIARY_DISTANCE_COLUMN, value))


TRIP_FIELDS = [
    "person_id", "mode", "departure_time", "travel_time"
]

VEHICLE_FIELDS = [
    "owner_id", "vehicle_id", "mode"
]

# Optional boolean column of the vehicles (#910): whether a car is the one its owner drives. The household fleet
# (braunschweig.synthesis.vehicles.cars.household.OWNER_MAIN_CAR) sets it; tests/test_population_owner_main_car.py pins
# the two names equal.
OWNER_MAIN_CAR_COLUMN = "owner_main_car"

def add_person(writer, person, activities, trips, vehicles, enable_urban_parking = False,
               write_income_eur = False, person_fields = None,
               remode_carless_car_legs = False, id_attribute_types = None,
               rbw_omission_counter = None,
               passenger_availability_omission_counter = None,
               activity_fields = None,
               remode_counter = None,
               stroll_counter = None):
    # ``person_fields`` is the (possibly extended) field order of the ``person``
    # tuple. Defaults to PERSON_FIELDS so existing callers are unaffected; the
    # population writer passes effective_person_fields(df) so optional additive
    # attributes (e.g. housing_tenure) can be emitted only when present.
    if person_fields is None:
        person_fields = PERSON_FIELDS
    # ``activity_fields`` is the same for every activity tuple: ACTIVITY_FIELDS by default,
    # effective_activity_fields(df) from write_population, so the optional parking attributes
    # are read only when their columns are present. The optional fields come after
    # ACTIVITY_FIELDS, so the ACTIVITY_FIELDS.index(...) lookups below stay valid.
    if activity_fields is None:
        activity_fields = ACTIVITY_FIELDS
    parking_zone_index = (activity_fields.index("parking_zone")
                          if "parking_zone" in activity_fields else None)
    parking_free_index = (activity_fields.index("parking_free")
                          if "parking_free" in activity_fields else None)
    parking_district_index = (activity_fields.index("parking_district")
                              if "parking_district" in activity_fields else None)
    stroll_index = (activity_fields.index(OUT_AND_BACK_STROLL_COLUMN)
                    if OUT_AND_BACK_STROLL_COLUMN in activity_fields else None)
    loop_stroll_index = (activity_fields.index(LOOP_STROLL_COLUMN)
                         if LOOP_STROLL_COLUMN in activity_fields else None)
    loop_length_index = (activity_fields.index(LOOP_TRIP_DIARY_DISTANCE_COLUMN)
                         if LOOP_TRIP_DIARY_DISTANCE_COLUMN in activity_fields else None)
    # ``rbw_omission_counter`` is an optional collections.Counter owned by the caller
    # (write_population); it accumulates the persons whose rbW attributes had to be
    # omitted so the rate can be logged ONCE for the whole population.
    # ``remode_counter`` is the same kind of caller-owned Counter for the car -> car_passenger
    # re-mode shim below (keys car_legs, remoded_legs, remoded_portal_legs); eqasim-bs#442.

    def _id_type(column, value):
        # Java type for a census/hts id attribute. When the caller provides
        # ``id_attribute_types`` (decided ONCE per column from the pandas dtype,
        # see writers.column_java_type), use it -- this guarantees a single
        # consistent type per attribute across the whole file. Per-value fallback
        # only for legacy callers that pass bare tuples without frame context.
        if id_attribute_types is not None:
            return id_attribute_types[column]
        return writers.long_or_string_type(value)
    writer.start_person(person[person_fields.index("person_id")])

    writer.start_attributes()
    writer.add_attribute("householdId", "java.lang.Integer", person[PERSON_FIELDS.index("household_id")])
    writer.add_attribute("householdIncome", "java.lang.String", person[PERSON_FIELDS.index("household_income")]) # Bavaria updated
    # Braunschweig: the realistic continuous monthly income in EUR (INKAR-scaled MiD
    # H4 class midpoint, computed in braunschweig.synthesis.population.enriched). Gated
    # behind write_income_eur so the pre-A2 output stays byte-identical when off (the
    # categorical "householdIncome" string above remains the legacy placeholder). Read
    # in the Java mode-choice utility (BraunschweigPersonPredictor, Task A1).
    if write_income_eur:
        writer.add_attribute("householdIncomeEur", "java.lang.Double",
                             float(person[PERSON_FIELDS.index("household_income_eur")]))
    writer.add_attribute("highIncome", "java.lang.Boolean", person[PERSON_FIELDS.index("high_income")]) # Bavaria added
    # NOTE: Bavaria/IDF Java reads this under the legacy attribute key "isParis"
    # (BavariaPredictorUtils.isParisResident). Keep the key as-is per Decision
    # D-1c -- only the Python source column was renamed. Gated behind
    # enable_urban_parking to keep the pre-refactor behaviour bit-identical
    # when the flag is off (D-5).
    if enable_urban_parking:
        writer.add_attribute("isParis", "java.lang.Boolean", person[PERSON_FIELDS.index("is_urban_resident")])

    writer.add_attribute("carAvailability", "java.lang.String", person[PERSON_FIELDS.index("car_availability")])
    writer.add_attribute("bicycleAvailability", "java.lang.String", person[PERSON_FIELDS.index("bicycle_availability")])

    if "car_passenger_availability" in person_fields:
        passenger_availability = person[person_fields.index("car_passenger_availability")]
        missing = passenger_availability is None
        if not missing and not isinstance(passenger_availability, str):
            missing_value = pd.isna(passenger_availability)
            if isinstance(missing_value, (bool, np.bool_)):
                missing = bool(missing_value)
            else:
                raise ValueError(
                    "Invalid car_passenger_availability %r; expected one of %s."
                    % (passenger_availability, sorted(PASSENGER_AVAILABILITY_VALUES)))
        if missing:
            if passenger_availability_omission_counter is not None:
                passenger_availability_omission_counter["persons_without_passenger_availability"] += 1
        elif (not isinstance(passenger_availability, str)
              or passenger_availability not in PASSENGER_AVAILABILITY_VALUES):
            raise ValueError(
                "Invalid car_passenger_availability %r; expected one of %s."
                % (passenger_availability, sorted(PASSENGER_AVAILABILITY_VALUES)))
        else:
            writer.add_attribute("carPassengerAvailability", "java.lang.String", passenger_availability)

    _census_hh_id = person[PERSON_FIELDS.index("census_household_id")]
    writer.add_attribute("censusHouseholdId",
                         _id_type("census_household_id", _census_hh_id), _census_hh_id)
    _census_p_id = person[PERSON_FIELDS.index("census_person_id")]
    writer.add_attribute("censusPersonId",
                         _id_type("census_person_id", _census_p_id), _census_p_id)

    _hts_hh_id = person[PERSON_FIELDS.index("hts_household_id")]
    writer.add_attribute("htsHouseholdId",
                         _id_type("hts_household_id", _hts_hh_id), _hts_hh_id)
    _hts_p_id = person[PERSON_FIELDS.index("hts_id")]
    writer.add_attribute("htsPersonId",
                         _id_type("hts_id", _hts_p_id), _hts_p_id)

    writer.add_attribute("hasPtSubscription", "java.lang.Boolean", person[PERSON_FIELDS.index("has_pt_subscription")])
    writer.add_attribute("ptSubscriptionType", "java.lang.String", str(person[PERSON_FIELDS.index("pt_subscription_type")]))
    writer.add_attribute("hasLicense", "java.lang.String", writer.yes_no(person[PERSON_FIELDS.index("has_license")]))

    # Braunschweig completeness attribute: housing tenure {rent, own, other} from
    # the MiD income x Wohnen cross-tab (braunschweig.synthesis.population.enriched,
    # flag synthesise_housing_tenure). ADDITIVE: emitted only when the column is
    # present in the person tuple (i.e. the flag is ON), so the output is
    # byte-identical when off. NOT consumed by the simulation (documentation only).
    if "housing_tenure" in person_fields:
        _housing_tenure = person[person_fields.index("housing_tenure")]
        # Guard against a NaN/None value reaching the writer as the literal
        # string "nan"/"None": in-commuter rows injected via the cordon merge
        # (braunschweig.synthesis.incommuter_merge._base.concat_frame) are
        # reindexed onto the resident column set, and any resident-only
        # column an in-commuter frame does not set becomes NaN for those
        # rows. "unknown" documents the gap explicitly instead of leaking a
        # Python float-NaN stringification into the MATSim attribute.
        if _housing_tenure is None or pd.isna(_housing_tenure):
            _housing_tenure = "unknown"
        writer.add_attribute("housingTenure", "java.lang.String", str(_housing_tenure))

    # Braunschweig rbW plan-source facts: number and total coded distance of the
    # plan donor's regular work-related trips (regelmaessige berufliche Wege, MiD
    # W_RBW), attached by braunschweig.popsim.diary_facts and renamed by
    # braunschweig.popsim.enriched_adapter. ADDITIVE: emitted only when the columns
    # are in the person tuple (popsim_mid with the diary-facts attachment), so the
    # output is byte-identical otherwise. Documentation attributes -- they explain a
    # short or empty plan; they are not consumed by the simulation.
    #
    # A person WITHOUT a MiD plan source (e.g. an in-commuter injected by the cordon
    # merge, whose rows are reindexed onto the resident column set and become NaN)
    # has NO rbW information at all -- which is not the same as "zero rbW legs".
    # Writing 0 would mask that gap, so BOTH attributes are omitted for such a person
    # (MATSim person attributes are optional per person) and the omission is counted
    # in ``rbw_omission_counter`` so write_population can report the rate once.
    rbw_attributes = []
    rbw_source_missing = False
    for column, attribute, java_type, cast in RBW_PERSON_ATTRIBUTES:
        if column not in person_fields:
            continue
        value = person[person_fields.index(column)]
        if value is None or pd.isna(value):
            rbw_source_missing = True
            continue
        rbw_attributes.append((attribute, java_type, cast(value)))
    if rbw_source_missing:
        if rbw_omission_counter is not None:
            rbw_omission_counter["persons_without_rbw_facts"] += 1
    else:
        for attribute, java_type, value in rbw_attributes:
            writer.add_attribute(attribute, java_type, value)

    # Braunschweig reporting-day commute state {at_workplace, home, absent} drawn by
    # braunschweig.synthesis.commute_day.state_stage (ADR-0104, issue #244), merged into the
    # person frame by braunschweig.matsim.scenario.population. ADDITIVE and emitted only when
    # the column is present AND the person actually has a state: persons without an assigned
    # workplace (children, non-workers) and injected in-commuters carry NaN here, and an
    # absent state is written as NO attribute rather than as the string "nan"/"unknown", so a
    # Java consumer can distinguish "no workplace" from a drawn value. Output is byte-identical
    # when commute_day_state_enabled is off (the column is then never merged in).
    if "commute_day_state" in person_fields:
        _commute_day_state = person[person_fields.index("commute_day_state")]
        if _commute_day_state is not None and not pd.isna(_commute_day_state):
            writer.add_attribute("commuteDayState", "java.lang.String", str(_commute_day_state))

    # Braunschweig general day-absence state {present, absent_household, absent_individual}
    # drawn by braunschweig.synthesis.day_absence.absence_stage (ADR-0110, issue #370), merged
    # into the person frame by braunschweig.matsim.scenario.population. ADDITIVE and emitted
    # only when the column is present AND the person actually has a value: an injected
    # in-commuter (reindexed onto the resident column set, see the housing_tenure comment above)
    # carries NaN here and gets NO attribute rather than the literal string "nan"/"unknown".
    # Output is byte-identical when day_absence_enabled is off (the column is then never merged
    # in).
    if "day_absence_state" in person_fields:
        _day_absence_state = person[person_fields.index("day_absence_state")]
        if _day_absence_state is not None and not pd.isna(_day_absence_state):
            writer.add_attribute("dayAbsenceState", "java.lang.String", str(_day_absence_state))

    # Zone-based parking costs (issue #436): the resident parking zone (Bewohnerparkzone) that
    # contains the person's home, attached by braunschweig.parking.attach.attach_resident_zones
    # in the braunschweig.matsim.scenario.population wrapper; the Java cost model exempts the
    # person from that one zone's fees. ADDITIVE and emitted only when the column is present AND
    # the home lies in a resident zone: every other person -- most residents and every in-commuter
    # living outside the zones -- carries NaN and gets NO attribute rather than the literal string
    # "nan"/"None", because "resident of no zone" is itself the modelled state. Output is
    # byte-identical when parking_zones_enabled is off (the column is then never attached).
    if "resident_parking_zone" in person_fields:
        _resident_parking_zone = person[person_fields.index("resident_parking_zone")]
        if not _is_missing_value(_resident_parking_zone):
            writer.add_attribute("residentParkingZone", "java.lang.String",
                                 _parking_zone_id("resident_parking_zone", _resident_parking_zone))

    # Resident parking districts (parking cost zones v2, spec Amendment C3): the district containing the
    # person's home, attached by braunschweig.parking.attach.attach_resident_districts; the Java cost model
    # exempts the person's stays inside that very district (assumption R2). ADDITIVE and emitted only when
    # the column is present AND the home lies in a district: every other person carries NaN and gets NO
    # attribute, never "nan"/"None". Independent of residentParkingZone above. Byte-identical when
    # parking_zones_enabled is off (the column is then never attached).
    if "resident_parking_district" in person_fields:
        _resident_parking_district = person[person_fields.index("resident_parking_district")]
        if not _is_missing_value(_resident_parking_district):
            writer.add_attribute("residentParkingDistrict", "java.lang.String",
                                 _parking_district_id("resident_parking_district", _resident_parking_district))

    # Parking cost zones v3 (spec A5, assumption E1): the person owns a BEV/PHEV car, so a zone's EV exemption
    # (ev_free_minutes) applies to their street stays. Attached by braunschweig.parking.attach.attach_ev_exemption
    # for EVERY person; ADDITIVE and written only as "true" -- every other person gets NO attribute (the Java cost
    # model reads an absent attribute as not exempt). Byte-identical when parking_zones_enabled or
    # parking_ev_exemption_enabled is off (the column is then never attached).
    if "parking_ev_exempt" in person_fields:
        if _is_ev_exempt(person[person_fields.index("parking_ev_exempt")]):
            writer.add_attribute("parkingEvExempt", "java.lang.Boolean", "true")

    # Cost per kilometre of the own or the household's car (issue #930), attached by braunschweig.costs.attach for EVERY
    # person: the Java cost models refuse a person without it, so a missing or negative value stops the writer.
    if "driving_cost_eur_per_km" in person_fields:
        _driving_cost = float(person[person_fields.index("driving_cost_eur_per_km")])
        if not 0.0 <= _driving_cost <= 1.0:  # NaN fails both comparisons
            raise ValueError("person %s: driving_cost_eur_per_km must be from 0 to 1 EUR per km, got %s"
                             % (person[PERSON_FIELDS.index("person_id")], _driving_cost))
        writer.add_attribute("drivingCostPerKm", "java.lang.Double", _driving_cost)

    # MATSim subpopulation of a cross-cordon in-commuter (eqasim-bs#566), carried through the in-commuter
    # merge by braunschweig.matsim.scenario.population. ADDITIVE: read only when the column is present; a
    # resident carries NaN and gets NO attribute (the default subpopulation). Byte-identical without the column.
    if "subpopulation" in person_fields:
        _subpopulation_value = person[person_fields.index("subpopulation")]
        if not _is_missing_value(_subpopulation_value):
            writer.add_attribute("subpopulation", "java.lang.String", _subpopulation(_subpopulation_value))

    writer.add_attribute("age", "java.lang.Integer", person[PERSON_FIELDS.index("age")])
    writer.add_attribute("employed", "java.lang.String", person[PERSON_FIELDS.index("employed")])
    writer.add_attribute("sex", "java.lang.String", person[PERSON_FIELDS.index("sex")][0])

    writer.add_attribute("vehicles", "org.matsim.vehicles.PersonVehicles", "{{{content}}}".format(content = ",".join([
        "\"{mode}\":\"{id}\"".format(mode = v[VEHICLE_FIELDS.index("mode")], id = v[VEHICLE_FIELDS.index("vehicle_id")])
        for v in vehicles
    ])))

    writer.end_attributes()

    # Whether this person owns a routable "car" vehicle. With the household fleet
    # only the assigned car owner(s) of a car-owning household get a "car" vehicle;
    # carless persons AND non-owner members (carAvailability "all"/"some" but not
    # the assigned owner) own only "car_passenger". Such persons cannot route a
    # car-DRIVER leg, so the re-mode shim below depends on vehicle ownership, not on
    # car_availability.
    person_has_car_vehicle = any(
        v[VEHICLE_FIELDS.index("mode")] == "car" for v in vehicles)

    writer.start_plan(selected = True)

    for activity_index, (activity, trip) in enumerate(itertools.zip_longest(activities, trips)):
        start_time = activity[ACTIVITY_FIELDS.index("start_time")]
        end_time = activity[ACTIVITY_FIELDS.index("end_time")]
        location_id = activity[ACTIVITY_FIELDS.index("location_id")]
        geometry = activity[ACTIVITY_FIELDS.index("geometry")]

        if activity[ACTIVITY_FIELDS.index("purpose")] == "home":
            location_id = "home_%s" % person[PERSON_FIELDS.index("household_id")]

        location = writer.location(
            geometry.x, geometry.y,
            None if location_id == -1 else location_id
        )

        # All attributes of this activity go into ONE dict, so an activity carries at most one
        # <attributes> block; an activity without any attribute is passed ``None`` below and is
        # written as the bare element, exactly as before the parking attributes existed.
        activity_attributes = {}

        # Activity-level isParis: tag activities whose location lies within
        # the BS inner ring (<= _URBAN_RADIUS_M from BS Hbf). See module
        # docstring above for the rationale. Off by default (D-5).
        if enable_urban_parking:
            dx = geometry.x - _URBAN_HBF_E
            dy = geometry.y - _URBAN_HBF_N
            is_urban_activity = (dx * dx + dy * dy) <= (_URBAN_RADIUS_M * _URBAN_RADIUS_M)
            activity_attributes["isParis"] = (
                "java.lang.Boolean", "true" if is_urban_activity else "false")

        # Zone-based parking costs (issue #436), mutually exclusive with the ring above (the
        # wrapper rejects both flags at configure time). ADDITIVE: read only when the columns are
        # in the activity tuple (parking_zones_enabled on). A location outside every zone carries
        # NaN and gets NO parkingZone -- never the literal "nan"/"None", which the Java cost model
        # would reject as an unknown zone id -- because "no zone" is itself the modelled state
        # (parking is free outside every zone). parkingFree is written ONLY as "true": the Java
        # side reads an absent attribute as "not free", so a "false" on nearly every activity
        # would add bytes without information.
        if parking_zone_index is not None:
            parking_zone = activity[parking_zone_index]
            if not _is_missing_value(parking_zone):
                activity_attributes["parkingZone"] = (
                    "java.lang.String", _parking_zone_id("parking_zone", parking_zone))
        if parking_free_index is not None and _is_free_parking(activity[parking_free_index]):
            activity_attributes["parkingFree"] = ("java.lang.Boolean", "true")
        # The resident district (spec Amendment C3), a layer of its own: written whether or not the location
        # lies in a zone, and absent (not "nan") outside every district.
        if parking_district_index is not None:
            parking_district = activity[parking_district_index]
            if not _is_missing_value(parking_district):
                activity_attributes["parkingDistrict"] = (
                    "java.lang.String", _parking_district_id("parking_district", parking_district))

        # eqasim-bs#442: mark a portal gate (identification marker, see PORTAL_GATE_ATTRIBUTE). The attribute
        # is a real java.lang.Boolean (a String "true" would not be recognised on the Java side) and is
        # merged with the isParis attributes above. No-op for a population without "outside"
        # activities, whose output stays byte-identical.
        if activity[ACTIVITY_FIELDS.index("purpose")] == PORTAL_GATE_ACTIVITY_TYPE:
            activity_attributes = dict(activity_attributes or {})
            activity_attributes[PORTAL_GATE_ATTRIBUTE] = ("java.lang.Boolean", "true")

        # eqasim-bs#679: mark an out-and-back stroll for the Java stroll rule (see OUT_AND_BACK_STROLL_ATTRIBUTE).
        # Written only as "true": the Java side reads an absent attribute as "no out-and-back stroll". Without
        # the column (secondary_loop_zero_displacement off) nothing is read and the output is byte-identical.
        if stroll_index is not None and _is_out_and_back_stroll(activity[stroll_index]):
            activity_attributes[OUT_AND_BACK_STROLL_ATTRIBUTE] = ("java.lang.Boolean", "true")
            if stroll_counter is not None:
                stroll_counter["out_and_back_strolls"] += 1

        # eqasim-bs#679: the loop marker and the diary length of a trip the loop placement makes zero-length
        # (see LOOP_STROLL_ATTRIBUTE). Without the columns (the loop switch off) nothing is read.
        if loop_stroll_index is not None and _is_loop_stroll(activity[loop_stroll_index]):
            activity_attributes[LOOP_STROLL_ATTRIBUTE] = ("java.lang.Boolean", "true")
            if stroll_counter is not None:
                stroll_counter["loop_strolls"] += 1
        if loop_length_index is not None:
            diary_km = _loop_trip_diary_distance_km(activity[loop_length_index])
            if diary_km is not None:
                activity_attributes[LOOP_TRIP_DIARY_DISTANCE_ATTRIBUTE] = ("java.lang.Double", repr(diary_km))
                if stroll_counter is not None:
                    stroll_counter["loop_trip_diary_lengths"] += 1

        writer.add_activity(
            type = activity[ACTIVITY_FIELDS.index("purpose")],
            location = location,
            start_time = None if np.isnan(start_time) else start_time,
            end_time = None if np.isnan(end_time) else end_time,
            attributes = activity_attributes or None,
        )

        if not trip is None:
            mode = trip[TRIP_FIELDS.index("mode")]
            # A person who owns no "car" vehicle cannot drive: re-mode an initial
            # car-driver leg to car_passenger so the plan is routable with the
            # household fleet. This covers carless persons AND non-owner members of
            # car-owning households (carAvailability "all"/"some" but no assigned
            # car). car_availability stays enforced by the in-loop mode choice.
            # No-op unless the flag is on.
            if remode_counter is not None and remode_carless_car_legs and mode == "car":
                remode_counter["car_legs"] += 1
            if (remode_carless_car_legs and mode == "car"
                    and not person_has_car_vehicle):
                mode = "car_passenger"
                if remode_counter is not None:
                    # eqasim-bs#442: the leg between activity i and i + 1 touches a portal gate
                    # when either end is an "outside" activity.
                    remode_counter["remoded_legs"] += 1
                    ends = activities[activity_index:activity_index + 2]
                    if any(end[ACTIVITY_FIELDS.index("purpose")] == PORTAL_GATE_ACTIVITY_TYPE
                           for end in ends):
                        remode_counter["remoded_portal_legs"] += 1
            writer.add_leg(
                mode = mode,
                departure_time = trip[TRIP_FIELDS.index("departure_time")],
                travel_time = trip[TRIP_FIELDS.index("travel_time")]
            )

    writer.end_plan()
    writer.end_person()

def driven_vehicles(df_vehicles):
    """The vehicles without the cars that their owner does not drive (``owner_main_car`` false).

    The person attribute ``vehicles`` has one vehicle per mode, so of several cars it can name only one. A missing value
    counts as true: vehicles of another mode and the cars of in-commuters have none. Without the column the frame is
    returned as it is. The cars left out are still in the vehicles file. Raises for a value that is not a boolean, and for
    an owner without a main car, whose car legs would otherwise become passenger legs.
    """
    if OWNER_MAIN_CAR_COLUMN not in df_vehicles.columns:
        return df_vehicles
    is_main = df_vehicles[OWNER_MAIN_CAR_COLUMN]
    # A merge with frames that lack the column can turn the booleans into 0.0 and 1.0.
    invalid = is_main.notna() & ~is_main.isin([True, False])
    if invalid.any():
        raise ValueError("[population] %s of %d vehicle(s) is no boolean, e.g. %r"
                         % (OWNER_MAIN_CAR_COLUMN, int(invalid.sum()), is_main[invalid].iloc[0]))
    is_car = df_vehicles["mode"] == "car"
    left_out = is_car & is_main.isin([False])
    owners = df_vehicles.loc[left_out, "owner_id"]
    without_car = owners[~owners.isin(df_vehicles.loc[is_car & ~left_out, "owner_id"])].unique()
    if len(without_car) > 0:
        raise ValueError("[population] %d owner(s) of cars have no main car (%s), e.g. %r"
                         % (len(without_car), OWNER_MAIN_CAR_COLUMN, without_car[:5].tolist()))
    logger.info("[population] %d of %d cars are not in the attribute 'vehicles' of their %d owner(s), who drive "
                "another car", int(left_out.sum()), int(is_car.sum()), owners.nunique())
    return df_vehicles[~left_out]


def prepare_frames(df_persons, df_activities, df_locations, df_trips, df_vehicles):
    """Order + merge the raw synthesis frames into the writer's expected shape.

    Factored out of execute() so a regional override (e.g. the cross-cordon
    in-commuter injection) can concatenate injected agents into the raw frames and
    reuse the exact same preparation + writer. Behaviour-preserving.
    """
    df_persons = df_persons.sort_values(
        by = ["household_id", "person_id"])[effective_person_fields(df_persons)]
    df_activities = df_activities.sort_values(by = ["person_id", "activity_index"])
    # The stroll marker (eqasim-bs#679) is carried only when the location frame has it, so a
    # frame without it merges exactly the columns it did before.
    location_columns = ["person_id", "activity_index", "geometry", "location_id"]
    for column in (OUT_AND_BACK_STROLL_COLUMN, LOOP_STROLL_COLUMN, LOOP_TRIP_DIARY_DISTANCE_COLUMN):
        if column in df_locations.columns:
            location_columns.append(column)
    df_locations = df_locations[location_columns].sort_values(
            by = ["person_id", "activity_index"])
    df_activities = pd.merge(df_activities, df_locations, how = "left",
                             on = ["person_id", "activity_index"])
    df_trips = df_trips.copy()
    df_trips["travel_time"] = df_trips["arrival_time"] - df_trips["departure_time"]
    df_vehicles = driven_vehicles(df_vehicles).sort_values(by = ["owner_id"])
    return df_persons, df_activities, df_trips, df_vehicles


def write_population(output_path, df_persons, df_activities, df_trips, df_vehicles,
                    enable_urban_parking, context, write_income_eur = False):
    # Persons without a MiD plan source carry NaN in the rbW columns; add_person omits
    # their rbW attributes and counts them here, so the gap is reported once for the
    # whole population instead of disappearing silently (CLAUDE.md: no silent fallbacks).
    rbw_omission_counter = collections.Counter()
    passenger_availability_omission_counter = collections.Counter()
    remode_counter = collections.Counter()
    stroll_counter = collections.Counter()
    writes_rbw_attributes = any(
        column in df_persons.columns for column, _, _, _ in RBW_PERSON_ATTRIBUTES)
    writes_passenger_availability = "car_passenger_availability" in df_persons.columns

    # Fast pre-check before the (slow) writer opens: vehicles whose owner is not in the person
    # frame can never be consumed. The post-loop leftover check below stays: it also catches
    # vehicles that are out of owner order.
    orphan_owner_mask = ~df_vehicles["owner_id"].isin(df_persons["person_id"])
    if orphan_owner_mask.any():
        orphan_owner_ids = df_vehicles.loc[orphan_owner_mask, "owner_id"].drop_duplicates().head(5).tolist()
        raise ValueError(
            "[population] %d vehicle(s) are owned by persons missing from the person frame "
            "(first owner ids: %r): every vehicle must be owned by a person of the population. "
            "Check the vehicle fleet stage and the in-commuter merge."
            % (int(orphan_owner_mask.sum()), orphan_owner_ids))

    with gzip.open(output_path, 'wb+') as writer:
        with io.BufferedWriter(writer, buffer_size = 2 * 1024**3) as writer:
            writer = writers.PopulationWriter(writer)
            writer.start_population()

            # Additive optional activity fields (the parking attributes) are appended AFTER
            # ACTIVITY_FIELDS when present, the same way as the optional person fields below.
            activity_fields = effective_activity_fields(df_activities)
            activity_iterator = backlog_iterator(iter(df_activities[activity_fields].itertuples(index = False)))
            trip_iterator = backlog_iterator(iter(df_trips[TRIP_FIELDS].itertuples(index = False)))
            vehicle_iterator = backlog_iterator(iter(df_vehicles[VEHICLE_FIELDS].itertuples(index = False)))

            # The person tuple may carry additive optional fields (e.g.
            # housing_tenure) appended AFTER PERSON_FIELDS; use the actual column
            # order so add_person can index them. Mandatory-field indices are
            # unchanged because optional fields are appended at the end.
            person_fields = list(df_persons.columns)
            remode_carless_car_legs = bool(context.config("remode_carless_car_legs"))

            # Java type per id COLUMN, decided ONCE from the pandas dtype so the
            # whole file emits a single consistent type per attribute (mixed
            # Long/String within one attribute crashes Java readers; float
            # contamination raises here instead of producing unparseable '123.0').
            id_attribute_types = {
                column: writers.column_java_type(df_persons[column])
                for column in ("census_household_id", "census_person_id", "hts_household_id", "hts_id")
                if column in df_persons.columns
            }

            with context.progress(total = len(df_persons), label = "Writing population ...") as progress:
                for person in df_persons.itertuples(index = False):
                    person_id = person[person_fields.index("person_id")]

                    activities = []
                    trips = []
                    vehicles = []

                    # Track all activities for person
                    while activity_iterator.has_next():
                        activity = activity_iterator.next()

                        if not activity[ACTIVITY_FIELDS.index("person_id")] == person_id:
                            activity_iterator.previous()
                            break
                        else:
                            activities.append(activity)

                    assert len(activities) > 0

                    # Track all trips for person
                    while trip_iterator.has_next():
                        trip = trip_iterator.next()

                        if not trip[TRIP_FIELDS.index("person_id")] == person_id:
                            trip_iterator.previous()
                            break
                        else:
                            trips.append(trip)

                    assert len(trips) == len(activities) - 1

                    # Track all vehicles for person
                    while vehicle_iterator.has_next():
                        vehicle = vehicle_iterator.next()

                        if not vehicle[VEHICLE_FIELDS.index("owner_id")] == person_id:
                            vehicle_iterator.previous()
                            break
                        else:
                            vehicles.append(vehicle)

                    add_person(writer, person, activities, trips, vehicles,
                               enable_urban_parking, write_income_eur,
                               person_fields=person_fields,
                               remode_carless_car_legs=remode_carless_car_legs,
                               id_attribute_types=id_attribute_types,
                               rbw_omission_counter=rbw_omission_counter,
                               passenger_availability_omission_counter=
                               passenger_availability_omission_counter,
                               activity_fields=activity_fields,
                               remode_counter=remode_counter,
                               stroll_counter=stroll_counter)
                    progress.update()

            # A valid population consumes every vehicle (each person takes the vehicles it owns).
            # A leftover vehicle belongs to no written person: it would be dropped silently.
            if vehicle_iterator.has_next():
                orphan = vehicle_iterator.next()
                raise ValueError(
                    "[population] vehicle %r (owner_id %r) belongs to no written person: every "
                    "vehicle must be owned by a person of the population (and the vehicles must be "
                    "sorted by owner_id like the persons). Check the vehicle fleet stage and the "
                    "in-commuter merge for owners missing from the person frame."
                    % (orphan[VEHICLE_FIELDS.index("vehicle_id")],
                       orphan[VEHICLE_FIELDS.index("owner_id")]))

            writer.end_population()

    if writes_rbw_attributes:
        n_omitted = rbw_omission_counter["persons_without_rbw_facts"]
        n_persons = len(df_persons)
        logger.info("[population] rbw attributes omitted for %d/%d persons (%.2f%%) -- "
                    "persons without a MiD plan source",
                    n_omitted, n_persons, 100.0 * n_omitted / max(n_persons, 1))

    if writes_passenger_availability:
        n_omitted = passenger_availability_omission_counter[
            "persons_without_passenger_availability"]
        n_persons = len(df_persons)
        logger.info("[population] passenger availability omitted for %d/%d persons (%.2f%%) -- "
                    "persons without MiD passenger availability",
                    n_omitted, n_persons, 100.0 * n_omitted / max(n_persons, 1))

    if "subpopulation" in df_persons.columns:
        # eqasim-bs#566: one line per subpopulation, so a label lost on the way (all persons in the default
        # subpopulation) shows in the log instead of only in the replanning of the run.
        n_persons = len(df_persons)
        labels = df_persons["subpopulation"]
        n_default = int(labels.isna().sum())
        for label, n_label in sorted(labels.dropna().value_counts().items()):
            logger.info("[population] subpopulation %s %d/%d persons (%.2f%%)",
                        label, n_label, n_persons, 100.0 * n_label / max(n_persons, 1))
        logger.info("[population] default subpopulation (residents) %d/%d persons (%.2f%%)",
                    n_default, n_persons, 100.0 * n_default / max(n_persons, 1))

    if OUT_AND_BACK_STROLL_COLUMN in df_activities.columns:
        # eqasim-bs#679: 0 attributes on a population with strolls would mean the marker was lost on the way.
        n_activities = len(df_activities)
        n_strolls = stroll_counter["out_and_back_strolls"]
        # Zero with the column present (the loop switch on) almost certainly means the marker was lost
        # upstream, hence a warning.
        log = logger.info if n_strolls > 0 else logger.warning
        log("[population] %s written on %d/%d activities (%.2f%%)%s",
            OUT_AND_BACK_STROLL_ATTRIBUTE, n_strolls, n_activities,
            100.0 * n_strolls / max(n_activities, 1),
            "" if n_strolls > 0 else " -- none at all: check that the stroll marker reaches the writer")

    if LOOP_STROLL_COLUMN in df_activities.columns:
        n_activities = len(df_activities)
        n_loops = stroll_counter["loop_strolls"]
        n_lengths = stroll_counter["loop_trip_diary_lengths"]
        # Zero loop strolls with the column present (the loop switch on) almost certainly means the loop rows
        # were lost upstream, hence a warning.
        log = logger.info if n_loops > 0 else logger.warning
        log("[population] %s written on %d/%d activities, %s on %d%s", LOOP_STROLL_ATTRIBUTE, n_loops,
            n_activities, LOOP_TRIP_DIARY_DISTANCE_ATTRIBUTE, n_lengths,
            "" if n_loops > 0 else " -- no loop stroll at all: check that the loop rows reach the writer")

    if remode_carless_car_legs:
        # CLAUDE.md fallback transparency (eqasim-bs#442): the re-mode shim substitutes the
        # donor's car-driver leg for persons that own no "car" vehicle. A rate near 100 % would
        # mean the vehicle fleet does not reach the writer, not that everybody is carless.
        n_car_legs = remode_counter["car_legs"]
        n_remoded = remode_counter["remoded_legs"]
        logger.info("[population] re-moded car -> car_passenger: %d/%d car legs (%.1f%%), "
                    "of which %d portal legs (leg touching an '%s' activity)",
                    n_remoded, n_car_legs, 100.0 * n_remoded / max(n_car_legs, 1),
                    remode_counter["remoded_portal_legs"], PORTAL_GATE_ACTIVITY_TYPE)

    return "population.xml.gz"


def load_raw(context):
    """Raw synthesis frames the population writer consumes (persons, activities,
    locations, trips, vehicles). Factored out so a regional override can append
    injected agents before prepare_frames()."""
    return dict(
        persons = context.stage("synthesis.population.enriched"),
        activities = context.stage("synthesis.population.activities"),
        locations = context.stage("synthesis.population.spatial.locations"),
        trips = context.stage("synthesis.population.trips"),
        vehicles = context.stage("synthesis.vehicles.vehicles")[1],
    )


def execute(context):
    output_path = "%s/population.xml.gz" % context.path()
    enable_urban_parking = bool(context.config("enable_urban_parking"))
    write_income_eur = bool(context.config("write_income_eur"))
    raw = load_raw(context)
    df_persons, df_activities, df_trips, df_vehicles = prepare_frames(
        raw["persons"], raw["activities"], raw["locations"], raw["trips"], raw["vehicles"])
    return write_population(output_path, df_persons, df_activities, df_trips,
                           df_vehicles, enable_urban_parking, context,
                           write_income_eur=write_income_eur)
