"""Travel-behaviour indicators (UCFL task MOB-04) from the trips and legs of the residents.

All metrics are per resident and simulated day (the archive's final iteration, one average
working day). Definitions, units and literature sources: ``catalogue.yml``.

Notes that bound the meaning of the values:

* A trip's mode is MATSim's ``main_mode``. ``outside`` marks the part of a trip that leaves the
  modelled network; its distance and time are those of the modelled part only, so per-capita
  distances of residents who leave the area are lower bounds. The mode stays a category of its
  own in every modal split (never re-labelled).
* Person-km by mode use the LEG mode, so the walks to and from a stop or a parked car count as
  walking. The trip modal split by person-km would hide them.
* ``car_occupancy_proxy`` = (car + car_passenger person-km) / car person-km of the drivers among
  the residents. car_passenger trips are simulated independently of a driver (no joint trips), so
  this is a ratio of person-km, not an observed vehicle occupancy.
"""
from __future__ import annotations

import pandas as pd

from braunschweig.indicators.aggregate import Ratio

ACTIVE_LEG_MODES = ("walk", "bicycle")
NON_MOTORISED_MAIN_MODES = ("walk", "bicycle")
COMMUTE_PURPOSES = ("work", "education")
SPEED_LEG_MODES = ("walk", "bicycle", "car", "car_passenger", "pt")


def person_metrics(residents: pd.DataFrame, trips: pd.DataFrame, legs: pd.DataFrame, modes: list) -> pd.DataFrame:
    """One row per resident with the sums the behaviour ratios need.

    ``modes`` are the main and leg modes reported one by one; a mode outside the list still counts
    in the totals and is reported under the qualifier ``other``.
    """
    ids = residents["person"].astype(str)
    frame = pd.DataFrame({"person": ids.to_numpy()})
    frame["residents"] = 1
    own_trips = trips[trips["person"].isin(set(ids))]
    own_legs = legs[legs["person"].isin(set(ids))]

    by_person = own_trips.groupby("person")
    frame["trips"] = frame["person"].map(by_person.size()).fillna(0)
    frame["mobile"] = (frame["trips"] > 0).astype(int)
    frame["travel_time_min"] = frame["person"].map(by_person["trav_time_s"].sum() / 60.0).fillna(0)
    frame["trip_distance_km"] = frame["person"].map(by_person["traveled_distance"].sum() / 1000.0).fillna(0)

    main_mode = own_trips["main_mode"].where(own_trips["main_mode"].isin(modes), "other")
    for mode in [*modes, "other"]:
        selected = own_trips[main_mode == mode].groupby("person")
        frame[f"trips_{mode}"] = frame["person"].map(selected.size()).fillna(0)
        frame[f"trip_km_{mode}"] = frame["person"].map(selected["traveled_distance"].sum() / 1000.0).fillna(0)
    non_motorised = own_trips[own_trips["main_mode"].isin(NON_MOTORISED_MAIN_MODES)].groupby("person").size()
    frame["trips_non_motorised"] = frame["person"].map(non_motorised).fillna(0)

    commute = own_trips[(own_trips["start_activity_type"] == "home")
                        & own_trips["end_activity_type"].isin(COMMUTE_PURPOSES)].groupby("person")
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
        result.append(Ratio("MB13", mode, f"trip_km_{mode}", f"trips_{mode}", "km per trip"))
    for mode in SPEED_LEG_MODES:
        if mode in modes:
            result.append(Ratio("MB14", mode, f"pkm_{mode}", f"leg_hours_{mode}", "km/h"))
    return result
