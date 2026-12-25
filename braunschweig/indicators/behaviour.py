"""Travel-behaviour indicators (UCFL task MOB-04) from the trips and legs of the residents.

All metrics are per resident and simulated day (the archive's final iteration, one average
working day). Definitions, units and literature sources: ``catalogue.yml``.

Notes that bound the meaning of the values:

* A plan that crosses the area border is cut there (eqasim PopulationCutter): each crossing becomes
  an ``outside`` activity, and between the point where a plan leaves the area and the one where it enters
  again lies a connector of mode ``outside``, a teleport of a few seconds. The time beyond the border is spent in
  the ``outside`` activities, not in the connector. One trip
  can so fill several rows of ``output_trips``. A row COUNTS as a trip when at least one of its ends
  is a real activity (:func:`counted_trips`). A row between two ``outside`` activities does not: it is a
  piece of a trip counted at its real end, or of a trip between two places beyond the border that
  passes through the area. A trip between two places inside that leaves and re-enters the area has two
  real ends in two rows and counts twice. Without a crossing every row counts.
* Distances and times add up every piece travelled in the modelled area, counted as a trip or not.
  The connector is no travel (a straight line between two crossing points) and enters neither, so
  per-capita distances and times of residents who leave the area are lower bounds.
* A trip's mode is MATSim's ``main_mode``. The few counted trips of mode ``outside`` (between the border and
  an activity in the area over links that lie outside it) stay a category of their own in every modal split (never re-labelled).
* Person-km by mode use the LEG mode, so the walks to and from a stop or a parked car count as
  walking. The trip modal split by person-km would hide them.
* ``car_occupancy_proxy`` = (car + car_passenger person-km) / car person-km of the drivers among
  the residents. car_passenger trips are simulated independently of a driver (no joint trips), so
  this is a ratio of person-km, not an observed vehicle occupancy.
"""
from __future__ import annotations

import pandas as pd

from braunschweig.indicators.aggregate import Ratio
from braunschweig.indicators.traffic_events import OUTSIDE_ACTIVITY_TYPE

#: Mode of the connector that fills the time beyond the border in a cut plan, see the module notes.
OUTSIDE_MODE = "outside"

ACTIVE_LEG_MODES = ("walk", "bicycle")
NON_MOTORISED_MAIN_MODES = ("walk", "bicycle")
COMMUTE_PURPOSES = ("work", "education")
SPEED_LEG_MODES = ("walk", "bicycle", "car", "car_passenger", "pt")


def counted_trips(trips: pd.DataFrame) -> pd.Series:
    """Mask of the rows that count as a trip: at least one end is a real activity (module notes)."""
    return ~((trips["start_activity_type"] == OUTSIDE_ACTIVITY_TYPE)
             & (trips["end_activity_type"] == OUTSIDE_ACTIVITY_TYPE))


def cut_trip_counts(trips: pd.DataFrame, legs: pd.DataFrame, resident_ids: set) -> dict:
    """What the rules for cut plans leave out of the residents' figures, for the stage report."""
    own_trips, own_legs = trips[trips["person"].isin(resident_ids)], legs[legs["person"].isin(resident_ids)]
    counted, connector = counted_trips(own_trips), own_trips["main_mode"] == OUTSIDE_MODE
    connector_legs = own_legs["mode"] == OUTSIDE_MODE
    return {
        "resident_trip_rows": int(len(own_trips)),
        "resident_trips_counted": int(counted.sum()),
        "resident_trip_pieces_between_crossings": int((~counted & ~connector).sum()),
        "resident_outside_connectors_not_counted": int((~counted & connector).sum()),
        "resident_trips_of_mode_outside_counted": int((counted & connector).sum()),
        "resident_outside_legs_without_distance": int(connector_legs.sum()),
        "resident_outside_legs_km_left_out": float(own_legs.loc[connector_legs, "distance"].sum() / 1000.0),
        "resident_outside_legs_hours_left_out": float(own_legs.loc[connector_legs, "trav_time_s"].sum() / 3600.0),
    }


def person_metrics(residents: pd.DataFrame, trips: pd.DataFrame, legs: pd.DataFrame, modes: list) -> pd.DataFrame:
    """One row per resident with the sums the behaviour ratios need.

    ``modes`` are the main and leg modes reported one by one; a mode outside the list still counts
    in the totals and is reported under the qualifier ``other``. Trips cut at the area border:
    module notes.
    """
    ids = residents["person"].astype(str)
    frame = pd.DataFrame({"person": ids.to_numpy()})
    frame["residents"] = 1
    trip_rows = trips[trips["person"].isin(set(ids))]
    own_trips = trip_rows[counted_trips(trip_rows)]
    travelled = trip_rows[trip_rows["main_mode"] != OUTSIDE_MODE]
    own_legs = legs[legs["person"].isin(set(ids)) & (legs["mode"] != OUTSIDE_MODE)]

    by_person = travelled.groupby("person")
    frame["trips"] = frame["person"].map(own_trips.groupby("person").size()).fillna(0)
    frame["mobile"] = (frame["trips"] > 0).astype(int)
    frame["travel_time_min"] = frame["person"].map(by_person["trav_time_s"].sum() / 60.0).fillna(0)
    frame["trip_distance_km"] = frame["person"].map(by_person["traveled_distance"].sum() / 1000.0).fillna(0)

    main_mode = own_trips["main_mode"].where(own_trips["main_mode"].isin(modes), "other")
    # Denominator of MB13:other: a ``modes`` list without ``outside`` puts its trips into "other", but they have no distance.
    with_distance = own_trips[(main_mode == "other") & (own_trips["main_mode"] != OUTSIDE_MODE)].groupby("person").size()
    frame["trips_other_with_distance"] = frame["person"].map(with_distance).fillna(0)
    travelled_mode = travelled["main_mode"].where(travelled["main_mode"].isin(modes), "other")
    for mode in [*modes, "other"]:
        frame[f"trips_{mode}"] = frame["person"].map(own_trips[main_mode == mode].groupby("person").size()).fillna(0)
        distance = travelled[travelled_mode == mode].groupby("person")["traveled_distance"].sum() / 1000.0
        frame[f"trip_km_{mode}"] = frame["person"].map(distance).fillna(0)
    non_motorised = own_trips[own_trips["main_mode"].isin(NON_MOTORISED_MAIN_MODES)].groupby("person").size()
    frame["trips_non_motorised"] = frame["person"].map(non_motorised).fillna(0)

    commute = travelled[(travelled["start_activity_type"] == "home")
                        & travelled["end_activity_type"].isin(COMMUTE_PURPOSES)].groupby("person")
    frame["commute_trips"] = frame["person"].map(commute.size()).fillna(0)
    frame["commute_time_min"] = frame["person"].map(commute["trav_time_s"].sum() / 60.0).fillna(0)

    leg_mode = own_legs["mode"].where(own_legs["mode"].isin(modes), "other")
    frame["pkm_total"] = frame["person"].map(own_legs.groupby("person")["distance"].sum() / 1000.0).fillna(0)
    for mode in [*modes, "other"]:
        selected = own_legs[leg_mode == mode].groupby("person")
        frame[f"pkm_{mode}"] = frame["person"].map(selected["distance"].sum() / 1000.0).fillna(0)
        frame[f"leg_hours_{mode}"] = frame["person"].map(selected["trav_time_s"].sum() / 3600.0).fillna(0)
    active = own_legs[own_legs["mode"].isin(ACTIVE_LEG_MODES)].groupby("person")["trav_time_s"].sum() / 60.0
    frame["active_min"] = frame["person"].map(active).fillna(0)

    frame["car_none"] = (residents["carAvailability"].astype(str) == "none").astype(int).to_numpy()
    frame["pt_period_ticket"] = (residents["hasPtSubscription"].astype(str).str.lower() == "true").astype(int).to_numpy()
    frame["pkm_car_and_passenger"] = frame.get("pkm_car", 0) + frame.get("pkm_car_passenger", 0)
    return frame


#: Zone systems of MB18. The 1 km grid is left out: hours x modes x cells would multiply the long table
#: by about twenty for cells that mostly hold a handful of trips per hour.
DEPARTURE_HOUR_ZONE_SYSTEMS = ("study_area", "kreis", "gemeinde", "regiostar7", "settlement_type")
DEPARTURE_HOUR_UNIT = "trips per hour and average working day (residents)"
#: The grid always covers the first 24 hours, so a day without late departures still has a full profile.
_MIN_LAST_HOUR = 23


def departure_hour_rows(trips: pd.DataFrame, resident_zones: pd.DataFrame, modes: list, scale: float,
                        zone_systems: list) -> tuple:
    """MB18: trips of the residents by departure hour and main mode, per home zone, scaled by ``scale``.

    ``trips`` are the rows that count as trips (:func:`counted_trips`) with ``person``, ``dep_time``
    (``HH:MM:SS``, hours may exceed 23) and ``main_mode``;
    ``resident_zones`` one row per resident with ``person`` and a column per zone system. A trip counts in
    the hour its departure falls into; hours after 24:00 stay their own bins (the simulated day runs past
    midnight). A main mode outside ``modes`` counts as ``other``. Every zone gets the full grid of hours
    (0 to the last hour with a departure, at least 23) x modes, zeros included, so a profile never has gaps.
    Returns the long-table rows and the counts for the stage report: the trips and the departures after 24:00 of the
    study-area rows, and apart from them the trips of residents whose home lies in no municipality (in no row).
    """
    placed = resident_zones["study_area"].astype(str) != "unassigned"
    outside_municipalities = trips["person"].astype(str).isin(set(resident_zones.loc[~placed, "person"].astype(str)))
    resident_zones = resident_zones[placed]
    persons = set(resident_zones["person"].astype(str))
    own = trips[trips["person"].astype(str).isin(persons)]
    seconds = pd.to_timedelta(own["dep_time"], errors="coerce").dt.total_seconds()
    invalid = seconds.isna() | (seconds < 0)
    if invalid.any():
        raise ValueError(f"MB18: {int(invalid.sum())} resident trips have no valid dep_time "
                         f"(e.g. {own.loc[invalid, 'dep_time'].head(3).tolist()})")
    hours = (seconds // 3600).astype(int).to_numpy()
    last_hour = max(_MIN_LAST_HOUR, int(hours.max()) if len(hours) else 0)
    frame = pd.DataFrame({"person": own["person"].astype(str).to_numpy(), "hour": hours,
                          "mode": own["main_mode"].where(own["main_mode"].isin(modes), "other").to_numpy()})
    frame = frame.merge(resident_zones.assign(person=resident_zones["person"].astype(str)), on="person", how="left")
    all_modes = [*modes, "other"]
    rows = []
    for system in [s for s in zone_systems if s in DEPARTURE_HOUR_ZONE_SYSTEMS]:
        zones = sorted(z for z in resident_zones[system].astype(str).unique() if z != "unassigned")
        counted = frame.groupby([frame[system].astype(str), "mode", "hour"]).size()
        grid = pd.MultiIndex.from_product([zones, all_modes, range(last_hour + 1)], names=["zone", "mode", "hour"])
        counted = counted.reindex(grid, fill_value=0)
        for (zone_id, mode, hour), count in counted.items():
            rows.append({"indicator_id": "MB18", "qualifier": f"{mode}/{hour:02d}", "zone_system": system,
                         "zone_id": zone_id, "value": float(count) * scale, "unit": DEPARTURE_HOUR_UNIT})
    counts = {"mb18_resident_trips": int(len(frame)), "mb18_departures_after_24h": int((hours >= 24).sum()),
              "mb18_last_hour": last_hour,
              "mb18_trips_of_residents_outside_municipalities": int(outside_municipalities.sum())}
    return rows, counts


def ratios(modes: list) -> list:
    """The behaviour ratios; ids and units match ``catalogue.yml``."""
    result = [
        Ratio("MB01", "", "trips", "residents", "trips per resident and average working day"),
        Ratio("MB02", "", "mobile", "residents", "%", 100.0),
        Ratio("MB05", "", "pkm_total", "residents", "person-km per resident and average working day"),
        Ratio("MB06", "", "travel_time_min", "residents", "minutes per resident and average working day"),
        Ratio("MB07", "", "active_min", "residents", "minutes per resident and average working day"),
        Ratio("MB08", "", "commute_time_min", "commute_trips", "minutes per trip"),
        Ratio("MB09", "", "trips_non_motorised", "trips", "%", 100.0),
        Ratio("MB10", "", "car_none", "residents", "%", 100.0),
        Ratio("MB11", "", "pt_period_ticket", "residents", "%", 100.0),
        Ratio("MB12", "", "pkm_car_and_passenger", "pkm_car", "person-km per driver-km"),
        Ratio("MB17", "", "pkm_car", "residents", "car driver km per resident and average working day"),
    ]
    for mode in [*modes, "other"]:
        result.append(Ratio("MB03", mode, f"trips_{mode}", "trips", "%", 100.0))
        result.append(Ratio("MB04", mode, f"pkm_{mode}", "pkm_total", "%", 100.0))
        if mode != OUTSIDE_MODE:  # the connector has no travelled distance, so no mean length either
            trips = "trips_other_with_distance" if mode == "other" else f"trips_{mode}"
            result.append(Ratio("MB13", mode, f"trip_km_{mode}", trips, "km per trip"))
    for mode in SPEED_LEG_MODES:
        if mode in modes:
            result.append(Ratio("MB14", mode, f"pkm_{mode}", f"leg_hours_{mode}", "km/h"))
    return result
