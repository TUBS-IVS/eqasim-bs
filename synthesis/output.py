import shutil
import geopandas as gpd
import pandas as pd
import shapely.geometry as geo
import os, datetime, json
import sqlite3
import math
import numpy as np

# Optional fork attributes appended to the persons CSV when the synthesis produced
# them (license_type / economic_status from the Braunschweig enriched stage;
# employment_status -- MiD P_BKAT-derived P9 taxonomy, popsim_mid only -- from
# braunschweig.popsim.assembly.map_mid_person_attributes; commute_day_state -- the
# drawn reporting-day state at_workplace/home/absent, ADR-0104, merged in by
# braunschweig.synthesis.commute_day.output_day and empty for persons without an
# assigned workplace). When absent (feature OFF / non-MiD source) they are simply
# not appended, so the column set stays byte-identical to the legacy output.
# Appended AFTER the legacy columns so existing column positions never shift.
#
# rbw_legs_count / rbw_distance_km (popsim_mid only) are the donor's regular
# work-related trips (regelmaessige berufliche Wege, MiD W_RBW), copied from the
# plan-source diary facts by braunschweig.popsim.enriched_adapter. They document why
# a person's realised plan can be short or empty, so analyses can separate those
# persons from genuinely immobile ones. business_legs_count / business_distance_km are the
# business trips between two stays at work that left the plan (ADR-0316), same path.
#
# day_absence_state -- present/absent_household/absent_individual (issue #370, ADR-0110) -- is
# the general day-absence draw for EVERY enriched person, merged in by
# braunschweig.synthesis.commute_day.output_day from
# braunschweig.synthesis.day_absence.absence_stage. Independent of commute_day_state.
PERSON_OPTIONAL_OUTPUT_COLUMNS = ("license_type", "economic_status", "employment_status",
                                  "rbw_legs_count", "rbw_distance_km",
                                  "business_legs_count", "business_distance_km",
                                  "commute_day_state", "day_absence_state",
                                  "car_passenger_availability",
                                  "passenger_availability_source")


# eqasim-bs#679 (loop lengths for analyses): the loop columns of the Braunschweig day-view location join
# (braunschweig.synthesis.commute_day.spatial_locations_day, present only while
# secondary_loop_zero_displacement is on), appended to the trips CSV per trip with the values of the trip's
# DESTINATION activity: is_loop_stroll (the trip leads into a stroll placed where it starts) and
# loop_trip_diary_distance_km (the survey diary length of a trip that this placement makes zero-length,
# NaN otherwise). Without them the trips CSV keeps its column set byte-identically.
TRIP_LOOP_OUTPUT_COLUMNS = ("is_loop_stroll", "loop_trip_diary_distance_km")


def attach_trip_loop_columns(df_trips, df_locations):
    """``df_trips`` with :data:`TRIP_LOOP_OUTPUT_COLUMNS` from the trips' destination activities.

    ``df_trips`` carries ``person_id`` and ``following_activity_index`` (``prepare_trip_output_frame``),
    ``df_locations`` one row per located activity. Returns ``df_trips`` unchanged when the location
    frame has neither column; raises ValueError when it has only one, or when a trip's destination
    activity has no location row (its loop columns would be lost). The trip order is kept.
    """
    present = [column for column in TRIP_LOOP_OUTPUT_COLUMNS if column in df_locations.columns]
    if not present:
        return df_trips
    if len(present) != len(TRIP_LOOP_OUTPUT_COLUMNS):
        raise ValueError("The location frame carries only %s of the loop columns %s."
                         % (present, list(TRIP_LOOP_OUTPUT_COLUMNS)))
    destinations = df_locations[["person_id", "activity_index", *TRIP_LOOP_OUTPUT_COLUMNS]].rename(
        columns = { "activity_index": "following_activity_index" })
    merged = pd.merge(df_trips, destinations, how = "left",
                      on = ["person_id", "following_activity_index"], validate = "many_to_one")
    unlocated = merged["is_loop_stroll"].isna()
    if unlocated.any():
        raise ValueError(
            "%d trips have a destination activity without a location row, so their loop columns are "
            "unknown; first (person_id, trip_index): %s" % (
                int(unlocated.sum()),
                [(int(person_id), int(trip_index)) for person_id, trip_index in zip(
                    merged.loc[unlocated, "person_id"], merged.loc[unlocated, "trip_index"])][:5]))
    merged["is_loop_stroll"] = merged["is_loop_stroll"].astype(bool)
    return merged


def select_person_output_columns(available_columns, residency_col):
    """Ordered persons-CSV column list: the legacy columns + the residency flag,
    plus any present optional fork attribute (PERSON_OPTIONAL_OUTPUT_COLUMNS),
    appended last so the legacy order is preserved byte-identically."""
    available = set(available_columns)
    columns = [
        "person_id", "household_id",
        "age", "employed", "sex", "socioprofessional_class",
        "has_driving_license", "has_pt_subscription",
        "pt_subscription_type",
        "census_person_id", "hts_id",
        residency_col,
    ]
    for column in PERSON_OPTIONAL_OUTPUT_COLUMNS:
        if column in available:
            columns.append(column)
    return columns


def select_household_output_columns(available_columns):
    """Ordered households-CSV column list. Reproduces the legacy column set + the
    existing optional inserts (household_income_eur before high_income, hh_type
    after household_size) and appends ``housing_tenure`` when present. Byte-identical
    to the legacy output when the optional columns are absent."""
    available = set(available_columns)
    columns = [
        "household_id",
        "car_availability", "bicycle_availability",
        "number_of_cars", "number_of_bicycles",
        "income",
        "high_income", "household_size",
        "census_household_id",
    ]
    if "household_income_eur" in available:
        columns.insert(columns.index("high_income"), "household_income_eur")
    if "hh_type" in available:
        columns.insert(columns.index("household_size") + 1, "hh_type")
    if "housing_tenure" in available:
        columns.append("housing_tenure")
    return columns


def prepare_trip_output_frame(df_trips):
    """Trips frame in the column set and order of the trips output file (``<prefix>trips.csv``).

    Renames the chain flags, derives the preceding/following activity indices from ``trip_index`` and selects the
    ten output columns. Pure: the input frame is not modified. Factored out of ``execute`` unchanged so that
    ``braunschweig.synthesis.commute_day.output_day`` writes the pre-portal trips file (eqasim-bs#442) with exactly
    the same derivation instead of a second copy of it.
    """
    df_trips = df_trips.rename(
        columns = {
            "is_first_trip": "is_first",
            "is_last_trip": "is_last"
        }
    )

    df_trips["preceding_activity_index"] = df_trips["trip_index"]
    df_trips["following_activity_index"] = df_trips["trip_index"] + 1

    return df_trips[[
        "person_id", "trip_index",
        "preceding_activity_index", "following_activity_index",
        "departure_time", "arrival_time",
        "preceding_purpose", "following_purpose",
        "is_first", "is_last"
    ]]


def build_commute_frame(df_activities, destination_purpose = "work"):
    """Home -> destination line per person: the ``person_id`` + ``geometry`` frame of ``<prefix>commutes.gpkg``.

    ``df_activities`` carries one row per located activity (``person_id``, ``purpose``, ``geometry``). Each
    person's FIRST ``home`` activity and FIRST ``destination_purpose`` activity are paired (inner join, so a person
    without either is absent) and joined by a straight line. Factored out of ``execute`` unchanged (it is called
    with ``"work"`` there) so that ``braunschweig.synthesis.commute_day.output_day`` builds the pre-portal
    commutes file (eqasim-bs#442) with exactly the same selection and schema instead of a second copy of it.
    """
    df_commutes = pd.merge(
        df_activities[df_activities["purpose"] == "home"].drop_duplicates("person_id")[["person_id", "geometry"]].rename(columns = { "geometry": "home_geometry" }),
        df_activities[df_activities["purpose"] == destination_purpose].drop_duplicates("person_id")[["person_id", "geometry"]].rename(columns = { "geometry": "destination_geometry" })
    )

    df_commutes["geometry"] = [
        geo.LineString(od)
        for od in zip(df_commutes["home_geometry"], df_commutes["destination_geometry"])
    ]

    return df_commutes.drop(columns = ["home_geometry", "destination_geometry"])


def configure(context):
    context.stage("synthesis.population.enriched")

    context.stage("synthesis.population.activities")
    context.stage("synthesis.population.trips")

    context.stage("synthesis.vehicles.vehicles")

    context.stage("synthesis.population.spatial.locations")

    context.stage("documentation.meta_output")

    context.config("output_path")
    context.config("output_prefix", "ile_de_france_")
    context.config("output_formats", ["csv", "gpkg"])
    
    if context.config("mode_choice", False):
        context.stage("matsim.simulation.prepare")


def validate(context):
    output_path = context.config("output_path")

    if not os.path.isdir(output_path):
        raise RuntimeError("Output directory must exist: %s" % output_path)

def clean_gpkg(path):
    '''
    Make GPKG files time and OS independent.

    In GeoPackage metadata:
    - replace last_change date with a placeholder, and
    - round coordinates.

    This allow for comparison of output digests between runs and between OS.
    '''
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    for table_name, min_x, min_y, max_x, max_y in cur.execute(
        "SELECT table_name, min_x, min_y, max_x, max_y FROM gpkg_contents"
    ):
        cur.execute(
            "UPDATE gpkg_contents " +
            "SET last_change='2000-01-01T00:00:00Z', min_x=?, min_y=?, max_x=?, max_y=? " +
            "WHERE table_name=?",
            (math.floor(min_x), math.floor(min_y), math.ceil(max_x), math.ceil(max_y), table_name)
        )
    conn.commit()
    conn.close()

def execute(context):
    output_path = context.config("output_path")
    output_prefix = context.config("output_prefix")
    output_formats = context.config("output_formats")

    # Prepare persons
    df_persons = context.stage("synthesis.population.enriched").rename(
        columns = { "has_license": "has_driving_license" }
    )

    # Residency flag - region-neutral name "is_urban_resident".
    # The Bavaria/IDF Java code reads this under the legacy attribute key
    # "isParis" (BavariaPredictorUtils.isParisResident); see Decision D-1c.
    # Forks may emit either the new region-neutral column or one of the
    # historical ones (is_bs_resident, is_munich_resident); we coalesce here.
    candidates = [
        c for c in df_persons.columns
        if c == "is_urban_resident" or (c.startswith("is_") and c.endswith("_resident"))
    ]
    if "is_urban_resident" in candidates:
        df_persons = df_persons.rename(columns={})  # already named correctly
    elif candidates:
        # Prefer non-munich (fork-specific) flag if present, else fall back.
        non_munich = [c for c in candidates if c != "is_munich_resident"]
        src = non_munich[0] if non_munich else candidates[0]
        df_persons["is_urban_resident"] = df_persons[src].fillna(False).astype(bool)
    else:
        df_persons["is_urban_resident"] = False
    residency_col = "is_urban_resident"

    df_persons = df_persons[select_person_output_columns(df_persons.columns, residency_col)]
    if "csv" in output_formats:
        df_persons.to_csv("%s/%spersons.csv" % (output_path, output_prefix), sep = ";", index = None, lineterminator = "\n")
    if "parquet" in output_formats:
        df_persons.to_parquet("%s/%spersons.parquet" % (output_path, output_prefix))

    # Prepare activities
    df_activities = context.stage("synthesis.population.activities").rename(
        columns = { "trip_index": "following_trip_index" }
    )

    df_activities = pd.merge(
        df_activities, df_persons[["person_id", "household_id"]], on = "person_id")

    df_activities["preceding_trip_index"] = df_activities["following_trip_index"].shift(1)
    df_activities.loc[df_activities["is_first"], "preceding_trip_index"] = -1
    df_activities["preceding_trip_index"] = df_activities["preceding_trip_index"].astype(int)
    # Prepare spatial data sets
    df_all_locations = context.stage("synthesis.population.spatial.locations")
    df_locations = df_all_locations[[
        "person_id", "activity_index", "geometry"
    ]]

    df_activities = pd.merge(df_activities, df_locations[[
        "person_id", "activity_index", "geometry"
    ]], how = "left", on = ["person_id", "activity_index"])

    # Prepare spatial activities
    df_spatial = gpd.GeoDataFrame(df_activities[[
            "person_id", "household_id", "activity_index",
            "preceding_trip_index", "following_trip_index",
            "purpose", "start_time", "end_time",
            "is_first", "is_last", "geometry"
        ]], crs = df_locations.crs)
    df_spatial = df_spatial.astype({'purpose': 'str'})

    # Write activities
    df_activities = df_activities[[
        "person_id", "household_id", "activity_index",
        "preceding_trip_index", "following_trip_index",
        "purpose", "start_time", "end_time",
        "is_first", "is_last"
    ]]

    if "csv" in output_formats:
        df_activities.to_csv("%s/%sactivities.csv" % (output_path, output_prefix), sep = ";", index = None, lineterminator = "\n")
    if "parquet" in output_formats:
        df_activities.to_parquet("%s/%sactivities.parquet" % (output_path, output_prefix))

    # Prepare households
    df_households = context.stage("synthesis.population.enriched").rename(
        columns = { "household_income": "income" }
    ).drop_duplicates("household_id")

    df_households = pd.merge(df_households,df_activities[df_activities["purpose"] == "home"][["household_id"
        ]].drop_duplicates("household_id"),how="left")
    df_households = df_households[select_household_output_columns(df_households.columns)]
    if "csv" in output_formats:
        df_households.to_csv("%s/%shouseholds.csv" % (output_path, output_prefix), sep = ";", index = None, lineterminator = "\n")
    if "parquet" in output_formats:
        df_households.to_parquet("%s/%shouseholds.parquet" % (output_path, output_prefix))

    # Prepare trips
    df_trips = prepare_trip_output_frame(context.stage("synthesis.population.trips"))

    if context.config("mode_choice"):
        df_mode_choice = pd.read_csv(
            "{}/mode_choice/output_trips.csv".format(context.path("matsim.simulation.prepare"), output_prefix),
            delimiter = ";")

        df_mode_choice = df_mode_choice.rename(columns={"person_trip_id": "trip_index"})
        columns_to_keep = ["person_id", "trip_index"]
        columns_to_keep.extend([c for c in df_trips.columns if c not in df_mode_choice.columns])
        df_trips = df_trips[columns_to_keep]
        df_trips = pd.merge(df_trips, df_mode_choice, on = [
            "person_id", "trip_index"], how="left", validate = "one_to_one")

        shutil.copy("%s/mode_choice/output_pt_legs.csv" % (context.path("matsim.simulation.prepare")),
                    "%s/%spt_legs.csv" % (output_path, output_prefix))

        assert not np.any(df_trips["mode"].isna())                                 

    # eqasim-bs#679: the loop columns per trip, only where the location frame carries them.
    df_trips = attach_trip_loop_columns(df_trips, df_all_locations)

    if "csv" in output_formats:
        df_trips.to_csv("%s/%strips.csv" % (output_path, output_prefix), sep = ";", index = None, lineterminator = "\n")
    if "parquet" in output_formats:
        df_trips.to_parquet("%s/%strips.parquet" % (output_path, output_prefix))

    # Prepare vehicles
    df_vehicle_types, df_vehicles = context.stage("synthesis.vehicles.vehicles")

    if "csv" in output_formats:
        df_vehicle_types.to_csv("%s/%svehicle_types.csv" % (output_path, output_prefix), sep = ";", index = None, lineterminator = "\n")
        df_vehicles.to_csv("%s/%svehicles.csv" % (output_path, output_prefix), sep = ";", index = None, lineterminator = "\n")
    if "parquet" in output_formats:
        df_vehicle_types.to_parquet("%s/%svehicle_types.parquet" % (output_path, output_prefix))
        df_vehicles.to_parquet("%s/%svehicles.parquet" % (output_path, output_prefix))


    if "gpkg" in output_formats:
        path = "%s/%sactivities.gpkg" % (output_path, output_prefix)
        df_spatial.to_file(path, driver = "GPKG")
        clean_gpkg(path)
    if "geoparquet" in output_formats:
        path = "%s/%sactivities.geoparquet" % (output_path, output_prefix)
        df_spatial.to_parquet(path)

    # Write spatial homes
    df_spatial_homes = df_spatial[
        df_spatial["purpose"] == "home"
    ].drop_duplicates("household_id")[[
        "household_id", "geometry"
    ]]
    if "gpkg" in output_formats:
        path = "%s/%shomes.gpkg" % (output_path, output_prefix)
        df_spatial_homes.to_file(path, driver = "GPKG")
        clean_gpkg(path)
    if "geoparquet" in output_formats:
        path = "%s/%shomes.geoparquet" % (output_path, output_prefix)
        df_spatial_homes.to_parquet(path)

    # Write spatial commutes
    df_spatial = build_commute_frame(df_spatial)
    if "gpkg" in output_formats:
        path = "%s/%scommutes.gpkg" % (output_path, output_prefix)
        df_spatial.to_file(path, driver = "GPKG")
        clean_gpkg(path)
    if "geoparquet" in output_formats:
        path = "%s/%scommutes.geoparquet" % (output_path, output_prefix)
        df_spatial.to_parquet(path)

    # Write spatial trips
    df_spatial = pd.merge(df_trips, df_locations[[
        "person_id", "activity_index", "geometry"
    ]].rename(columns = {
        "activity_index": "preceding_activity_index",
        "geometry": "preceding_geometry"
    }), how = "left", on = ["person_id", "preceding_activity_index"])

    df_spatial = pd.merge(df_spatial, df_locations[[
        "person_id", "activity_index", "geometry"
    ]].rename(columns = {
        "activity_index": "following_activity_index",
        "geometry": "following_geometry"
    }), how = "left", on = ["person_id", "following_activity_index"])

    df_spatial["geometry"] = [
        geo.LineString(od)
        for od in zip(df_spatial["preceding_geometry"], df_spatial["following_geometry"])
    ]

    df_spatial = df_spatial.drop(columns = ["preceding_geometry", "following_geometry"])

    df_spatial = gpd.GeoDataFrame(df_spatial, crs = df_locations.crs)
    df_spatial["following_purpose"] = df_spatial["following_purpose"].astype(str)
    df_spatial["preceding_purpose"] = df_spatial["preceding_purpose"].astype(str)

    if "mode" in df_spatial:
        df_spatial["mode"] = df_spatial["mode"].astype(str)

    if "gpkg" in output_formats:
        path = "%s/%strips.gpkg" % (output_path, output_prefix)
        df_spatial.to_file(path, driver = "GPKG")
        clean_gpkg(path)
    if "geoparquet" in output_formats:
        path = "%s/%strips.geoparquet" % (output_path, output_prefix)
        df_spatial.to_parquet(path)
