"""Transport-system indicators from the network volumes, the transit schedule and the car fleet.

* Road vehicle-km (``TS01``) follow the territorial principle: every vehicle on a link of the
  zone counts, resident or not. ``vol_car`` / ``vol_truck`` of ``output_links`` are the daily
  link LEAVE events of the final iteration (MATSim ``VolumesAnalyzer``; on archive
  prod100_cold_20261205 they equal the leave counts on every link, run manifest
  indicators-ts06-ts04-prod100-cold-20261205-2026-12-18), so a trip's departure link
  counts and its arrival link does not (sample), scaled here by 1 / sample size. A link belongs to
  the zone of its first vertex.
* Transit vehicle-km offered (``TS02``): per route, departures times the summed length of its
  links. The schedule is the full timetable whatever the sample size, so it is not scaled.
* Congestion (``TS03``) is passed through from ``analysis/traffic`` of the archive, written by
  MATSim's ``TrafficAnalysis`` during the run; its definition is MATSim's, cited in the
  catalogue.
* Low-emission cars (``CI11``) and default cars (``CI12``): C1 counts each resident driver
  once per technology used in traffic, regardless of distance. Legacy archives retain
  the assigned-car proxy based on ``<person>:car:<n>`` and main-mode car trips.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from braunschweig.indicators import zones as _zones
from braunschweig.indicators.aggregate import Ratio
from braunschweig.indicators.vehicle_events import CarExecution, reconcile_c1_events


def road_vehicle_km(links: pd.DataFrame, link_zones: pd.DataFrame, scale: float, zone_systems: list) -> list:
    rows = []
    frame = pd.DataFrame({
        "road_class": links["osm:way:highway"].fillna("unknown").replace("", "unknown").astype(str).to_numpy(),
        "car": (links["vol_car"].astype(float) * links["length"].astype(float) / 1000.0 * scale).to_numpy(),
        "truck": (links["vol_truck"].astype(float) * links["length"].astype(float) / 1000.0 * scale).to_numpy(),
    })
    # Links outside the municipality union are outside the territory: no row for "unassigned",
    # as in every other zone total (their count is in the report as links_outside_municipalities).
    for system in zone_systems:
        frame["zone"] = link_zones[system].to_numpy()
        inside = frame[frame["zone"] != _zones.UNASSIGNED]
        for mode in ("car", "truck"):
            for zone_id, value in inside.groupby("zone")[mode].sum().items():
                rows.append({"indicator_id": "TS01", "qualifier": mode, "zone_system": system,
                             "zone_id": str(zone_id), "value": float(value), "unit": "vehicle-km per average working day"})
            if system == "study_area":
                for road_class, value in inside.groupby("road_class")[mode].sum().items():
                    rows.append({"indicator_id": "TS01", "qualifier": f"{mode}/{road_class}",
                                 "zone_system": system, "zone_id": _zones.STUDY_AREA_ID,
                                 "value": float(value), "unit": "vehicle-km per average working day"})
    return rows


def transit_vehicle_km(schedule: dict, links: pd.DataFrame) -> list:
    length_km = links.set_index("link")["length"].astype(float) / 1000.0
    routes = schedule["routes"]
    missing = {link for ids in routes["link_ids"] for link in ids} - set(length_km.index)
    if missing:
        raise ValueError(f"{len(missing)} links of transit routes are not in output_links, e.g. {sorted(missing)[:5]}")
    route_km = routes["link_ids"].apply(lambda ids: float(length_km.reindex(list(ids)).sum()))
    offered = (route_km * routes["n_departures"]).groupby(routes["transport_mode"]).sum()
    return [{"indicator_id": "TS02", "qualifier": str(mode), "zone_system": "study_area", "zone_id": "study_area",
             "value": float(value), "unit": "vehicle-km offered per average working day"} for mode, value in offered.items()]


def congestion_passthrough(archive_file) -> list:
    table = pd.read_csv(archive_file)
    expected = {"Road Type", "Congestion Index", "Avg. Speed [km/h]"}
    if not expected <= set(table.columns):
        raise ValueError(f"{archive_file} lacks {sorted(expected - set(table.columns))}")
    rows = []
    for road_type, index, speed in zip(table["Road Type"], table["Congestion Index"], table["Avg. Speed [km/h]"]):
        rows.append({"indicator_id": "TS03", "qualifier": f"congestion_index/{road_type}", "zone_system": "study_area",
                     "zone_id": "study_area", "value": float(index), "unit": "index (MATSim TrafficAnalysis)"})
        rows.append({"indicator_id": "TS03", "qualifier": f"avg_speed_kmh/{road_type}", "zone_system": "study_area",
                     "zone_id": "study_area", "value": float(speed), "unit": "km/h (MATSim TrafficAnalysis)"})
    return rows


def realized_fleet_person_metrics(person_ids: pd.Series, execution: CarExecution,
                                  low_emission_technologies: list) -> pd.DataFrame:
    """C1 driver shares. Someone using both a BEV and a PHEV enters both subgroups once."""
    legs = execution.legs
    drivers = legs.loc[legs.resident, ["person", "type_id", "hbefa_technology"]].copy()
    technology = drivers.pop("hbefa_technology")
    default = drivers.pop("type_id").eq("default_car")
    drivers["car_drivers"] = True
    drivers["car_drivers_fleet_vehicle"] = ~default
    drivers["car_drivers_default_vehicle"] = default
    drivers["car_drivers_low_emission"] = technology.isin(low_emission_technologies)
    drivers["car_drivers_bev"] = technology.eq("electricity")
    drivers["car_drivers_phev"] = technology.str.startswith("plug-in hybrid")
    flags = drivers.groupby("person").any().reindex(person_ids, fill_value=False)
    return flags.astype(int).rename_axis("person").reset_index()


def fleet_person_metrics(person_ids: pd.Series, car_legs: pd.Series, fleet: pd.DataFrame,
                         low_emission_technologies: list) -> pd.DataFrame:
    """Driver shares of an archive without C1 events: a driver is a person with at least one car leg."""
    cars = fleet[fleet["vehicle_id"].str.contains(":car:", regex=False)].copy()
    cars["person"] = cars["vehicle_id"].str.split(":car:", n=1, regex=False).str[0]
    cars = cars.drop_duplicates("person").set_index("person")
    frame = pd.DataFrame({"person": person_ids.to_numpy()})
    drives = (car_legs.to_numpy() > 0).astype(int)
    technology = frame["person"].map(cars["hbefa_technology"])
    has_fleet_vehicle = technology.notna().to_numpy()
    frame["car_drivers"] = drives
    frame["car_drivers_fleet_vehicle"] = drives * has_fleet_vehicle
    frame["car_drivers_default_vehicle"] = drives * (~has_fleet_vehicle)
    frame["car_drivers_low_emission"] = drives * technology.isin(low_emission_technologies).to_numpy().astype(int)
    frame["car_drivers_bev"] = drives * (technology == "electricity").to_numpy().astype(int)
    frame["car_drivers_phev"] = drives * technology.astype(str).str.startswith("plug-in hybrid").to_numpy().astype(int)
    return frame


def fleet_ratios() -> list:
    return [
        Ratio("CI11", "", "car_drivers_low_emission", "car_drivers_fleet_vehicle", "%", 100.0),
        Ratio("CI11", "bev", "car_drivers_bev", "car_drivers_fleet_vehicle", "%", 100.0),
        Ratio("CI11", "phev", "car_drivers_phev", "car_drivers_fleet_vehicle", "%", 100.0),
        Ratio("CI12", "", "car_drivers_default_vehicle", "car_drivers", "%", 100.0),
    ]


def assign_links(links: pd.DataFrame, coordinates: pd.DataFrame, assign) -> pd.DataFrame:
    """Zones of every link (by its first vertex), via ``assign(x, y)``."""
    return assign(coordinates["x"].to_numpy(), coordinates["y"].to_numpy())


def lane_km(links: pd.DataFrame) -> np.ndarray:
    """Lane-km of links open to cars (0 for the others); lanes below 1 count as 1."""
    is_car = links["modes"].astype(str).str.split(",").apply(lambda modes: "car" in modes).to_numpy()
    lanes = links["lanes"].astype(float).clip(lower=1.0).to_numpy()
    return np.where(is_car, links["length"].astype(float).to_numpy() / 1000.0 * lanes, 0.0)
