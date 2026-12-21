"""Urban-structure indicators (UCFL task MOB-03): density, diversity, design, transit access.

Two kinds:

* **Per resident** (aggregated like the behaviour metrics, so every breakdown, income included,
  works): transit access of the home, distance from home to the nearest opportunity of a type,
  function presence in the home's 1 km cell. A zone's value is the mean over its residents, i.e.
  population-weighted.
* **Per zone** (totals over an area): resident, workplace and activity density, land-use mix,
  intersection density, road lane-km per resident.

All distances are straight-line distances in the metric model CRS (EPSG:25832). The UN method of
SDG 11.2.1 measures walking distance along the street network; straight-line access therefore
OVERSTATES access (ASSUMPTION, recorded in the catalogue). The optional US07 qualifier ``network``
measures that walking distance on an OSM walk network (``walk_network``, off by default).

Opportunities are the archive's facilities by activity type: their count, not their floor space
or jobs, so the mix and proximity indicators weigh a small shop like a large one.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from braunschweig.indicators import zones as _zones
from braunschweig.indicators.eu_umi import access_node_id
from braunschweig.indicators.aggregate import Ratio

RAIL_MODES = ("rail",)
MOTORWAY_CLASSES = ("motorway", "motorway_link", "trunk", "trunk_link")


def stop_service(schedule: dict) -> pd.DataFrame:
    """Per access node (GTFS stop id; the schedule's per-link copies merged): mean coordinates,
    departures per day over all routes serving any copy, and whether a rail route serves it."""
    routes = schedule["routes"]
    rows = []
    for route in routes.itertuples(index=False):
        for node in {access_node_id(stop_id) for stop_id in route.stop_ids}:
            rows.append((node, route.n_departures, route.transport_mode in RAIL_MODES))
    served = pd.DataFrame(rows, columns=["stop_id", "departures", "rail"])
    served = served.groupby("stop_id").agg(departures_per_day=("departures", "sum"), rail=("rail", "max"))
    stops = schedule["stops"].assign(stop_id=schedule["stops"]["stop_id"].map(access_node_id))
    stops = stops.groupby("stop_id")[["x", "y"]].mean()
    return stops.join(served, how="inner").reset_index()


def transit_access(home_x, home_y, stops: pd.DataFrame, *, bus_distance_meters: float,
                   rail_distance_meters: float, min_departures_per_day: int) -> np.ndarray:
    """1 where the home lies within the access distance of a served stop, else 0.

    Bus, tram and other non-rail stops count within ``bus_distance_meters``, rail stops within
    ``rail_distance_meters``; a stop counts only with at least ``min_departures_per_day``.
    """
    points = np.column_stack([home_x, home_y])
    access = np.zeros(len(points), dtype=int)
    eligible = stops[stops["departures_per_day"] >= min_departures_per_day]
    for is_rail, distance in ((False, bus_distance_meters), (True, rail_distance_meters)):
        subset = eligible[eligible["rail"].astype(bool) == is_rail]
        if subset.empty:
            continue
        nearest, _ = cKDTree(subset[["x", "y"]].to_numpy()).query(points, k=1)
        access |= (nearest <= distance).astype(int)
    return access


def nearest_distance_meters(home_x, home_y, facilities: pd.DataFrame, activity_type: str) -> np.ndarray:
    subset = facilities[facilities["activity_type"] == activity_type]
    if subset.empty:
        raise ValueError(f"no facility of type {activity_type!r}; proximity cannot be computed")
    distance, _ = cKDTree(subset[["x", "y"]].to_numpy()).query(np.column_stack([home_x, home_y]), k=1)
    return distance


def function_presence_by_cell(facilities: pd.DataFrame, types: list) -> pd.Series:
    """Share of ``types`` present (at least one facility) per 1 km cell (0..1)."""
    cells = _zones.grid_cell_ids(facilities["x"], facilities["y"])
    present = pd.DataFrame({"cell": cells, "type": facilities["activity_type"].to_numpy()})
    present = present[present["type"].isin(types)].drop_duplicates()
    return present.groupby("cell").size() / float(len(types))


def jobs_within_radius(home_x, home_y, work_x, work_y, radius_meters: float, scale: float) -> np.ndarray:
    """Workers at their workplace within ``radius_meters`` (straight line) of every home, scaled.

    Computed on the 1 km grid in the model CRS to stay tractable for a 100 % population: workplaces
    are counted per cell, a home sees every cell whose centre lies within the radius of its own cell
    centre. The error is at most one cell diagonal (about 1.4 km) at the edge of the radius.
    """
    def cell_centres(x, y):
        return (np.floor(np.asarray(x) / 1000.0) * 1000.0 + 500.0, np.floor(np.asarray(y) / 1000.0) * 1000.0 + 500.0)

    wx, wy = cell_centres(work_x, work_y)
    work_cells = pd.DataFrame({"x": wx, "y": wy}).value_counts().rename("n").reset_index()
    hx, hy = cell_centres(home_x, home_y)
    home_cells = pd.DataFrame({"x": hx, "y": hy})
    unique = home_cells.drop_duplicates().reset_index(drop=True)
    tree = cKDTree(work_cells[["x", "y"]].to_numpy())
    neighbours = tree.query_ball_point(unique[["x", "y"]].to_numpy(), r=radius_meters)
    counts = work_cells["n"].to_numpy()
    unique["jobs"] = [float(counts[index].sum()) * scale for index in neighbours]
    return home_cells.merge(unique, on=["x", "y"], how="left")["jobs"].to_numpy()


def person_metrics(home: pd.DataFrame, stops: pd.DataFrame, facilities: pd.DataFrame, settings: dict,
                   workplaces: pd.DataFrame, scale: float) -> pd.DataFrame:
    frame = pd.DataFrame({"person": home["person"].to_numpy()})
    x, y = home["home_x"].to_numpy(), home["home_y"].to_numpy()
    frame["transit_access"] = transit_access(
        x, y, stops, bus_distance_meters=settings["pt_bus_access_meters"],
        rail_distance_meters=settings["pt_rail_access_meters"],
        min_departures_per_day=settings["pt_min_departures_per_day"])
    # Sensitivity: the straight-line radius shrunk by a detour factor approximates walking distance
    # along streets without the OSM extract. It is no bound of the network value (catalogue US07); the
    # walking distance itself is the optional qualifier network (walk_network).
    detour = settings["pt_detour_factor"]
    frame["transit_access_detour"] = transit_access(
        x, y, stops, bus_distance_meters=settings["pt_bus_access_meters"] / detour,
        rail_distance_meters=settings["pt_rail_access_meters"] / detour,
        min_departures_per_day=settings["pt_min_departures_per_day"])
    threshold = settings["proximity_threshold_meters"]
    for activity_type in settings["proximity_activity_types"]:
        distance = nearest_distance_meters(x, y, facilities, activity_type)
        frame[f"nearest_{activity_type}_m"] = distance
        frame[f"within_{activity_type}"] = (distance <= threshold).astype(int)
    frame["jobs_within_radius"] = jobs_within_radius(
        x, y, workplaces["coord_x"].to_numpy(), workplaces["coord_y"].to_numpy(),
        settings["jobs_radius_meters"], scale)
    presence = function_presence_by_cell(facilities, settings["mix_activity_types"])
    frame["home_cell_function_share"] = pd.Series(_zones.grid_cell_ids(x, y)).map(presence).fillna(0).to_numpy()
    return frame


def ratios(settings: dict, network: bool = False) -> list:
    """Per-resident ratios of this module; ``network`` adds the US07 walk-network qualifier
    (column ``transit_access_network``, ``walk_network.network_access``)."""
    result = [
        Ratio("US07", "", "transit_access", "residents", "%", 100.0),
        Ratio("US07", "detour", "transit_access_detour", "residents", "%", 100.0),
        *([Ratio("US07", "network", "transit_access_network", "residents", "%", 100.0)] if network else []),
        Ratio("US12", "", "jobs_within_radius", "residents", "workers at their workplace within the radius"),
        Ratio("US05", "", "home_cell_function_share", "residents", "%", 100.0),
    ]
    for activity_type in settings["proximity_activity_types"]:
        result.append(Ratio("US08", activity_type, f"nearest_{activity_type}_m", "residents", "m"))
        result.append(Ratio("US09", activity_type, f"within_{activity_type}", "residents", "%", 100.0))
    return result


def _entropy(counts: pd.Series, n_types: int) -> float:
    total = counts.sum()
    if total <= 0 or n_types < 2:
        return math.nan
    shares = counts[counts > 0] / total
    return float(-(shares * np.log(shares)).sum() / math.log(n_types))


def link_from_node_coordinates(links: pd.DataFrame) -> pd.DataFrame:
    """First vertex of each link geometry (``LINESTRING( x y, ...)``) = its from-node position."""
    first = links["geometry"].astype(str).str.extract(r"LINESTRING\s*\(\s*([-0-9.eE]+)\s+([-0-9.eE]+)")
    if first.isna().any(axis=None):
        bad = int(first.isna().any(axis=1).sum())
        raise ValueError(f"{bad} links have no readable LINESTRING geometry in output_links")
    return pd.DataFrame({"x": first[0].astype(float).to_numpy(), "y": first[1].astype(float).to_numpy()},
                        index=links.index)


def intersection_nodes(links: pd.DataFrame) -> tuple:
    """Nodes of the car network (motorways and trunk roads excluded) with three or more neighbours,
    and the count of such nodes without an outgoing car link (no position; reported, not placed)."""
    car = links[links["modes"].astype(str).str.split(",").apply(lambda modes: "car" in modes)]
    car = car[~car["osm:way:highway"].isin(MOTORWAY_CLASSES)]
    pairs = pd.concat([
        pd.DataFrame({"node": car["from_node"].astype(str), "neighbour": car["to_node"].astype(str)}),
        pd.DataFrame({"node": car["to_node"].astype(str), "neighbour": car["from_node"].astype(str)}),
    ]).drop_duplicates()
    degree = pairs.groupby("node").size()
    nodes = degree[degree >= 3].index
    coordinates = link_from_node_coordinates(car)
    positions = pd.DataFrame({"node": car["from_node"].astype(str).to_numpy(),
                              "x": coordinates["x"].to_numpy(), "y": coordinates["y"].to_numpy()})
    positions = positions.drop_duplicates("node").set_index("node")
    found = positions.reindex(nodes)
    without_position = int(found["x"].isna().sum())
    return found.dropna().reset_index(), without_position


def zone_totals(*, residents_zones: pd.DataFrame, workplaces_zones: pd.DataFrame, facility_zones: pd.DataFrame,
                node_zones: pd.DataFrame, lane_km_zones: pd.DataFrame, areas: dict, scale: float,
                mix_types: list, zone_systems: list) -> list:
    """Rows of the per-zone urban-structure totals (densities scaled to the full population).

    A zone without a land area (``zones.has_area``: the class outside every settlement unit) gets
    the area-free rows (US04 land-use mix, US10 lane-m per resident) but no density row.
    """
    rows = []
    for system in zone_systems:
        residents = residents_zones.groupby(system).size() * scale
        workplaces = workplaces_zones.groupby(system).size() * scale
        nodes = node_zones.groupby(system).size()
        lane_km = lane_km_zones.groupby(system)["lane_km"].sum()
        mix = facility_zones[facility_zones["activity_type"].isin(mix_types)]
        mix_counts = mix.groupby([system, "activity_type"]).size().unstack(fill_value=0)
        for zone_id in sorted(set(residents.index) | set(workplaces.index)):
            if zone_id == _zones.UNASSIGNED:
                continue
            has_area = _zones.has_area(str(zone_id))
            area = _zones.area_km2(system, str(zone_id), areas) if has_area else np.nan
            n_res, n_work = float(residents.get(zone_id, 0.0)), float(workplaces.get(zone_id, 0.0))
            base = {"zone_system": system, "zone_id": str(zone_id)}
            if has_area:
                rows.append({**base, "indicator_id": "US01", "qualifier": "", "value": n_res / area,
                             "unit": "residents per km2", "numerator": n_res, "denominator": area})
                rows.append({**base, "indicator_id": "US02", "qualifier": "", "value": n_work / area,
                             "unit": "workers at their workplace per km2", "numerator": n_work, "denominator": area})
                rows.append({**base, "indicator_id": "US03", "qualifier": "", "value": (n_res + n_work) / area,
                             "unit": "residents and workers per km2", "numerator": n_res + n_work, "denominator": area})
            counts = mix_counts.loc[zone_id] if zone_id in mix_counts.index else pd.Series(dtype=float)
            rows.append({**base, "indicator_id": "US04", "qualifier": "", "value": _entropy(counts, len(mix_types)),
                         "unit": "normalised entropy (0..1)", "numerator": float(counts.sum()),
                         "denominator": float(len(mix_types))})
            if has_area:
                n_nodes = float(nodes.get(zone_id, 0.0))
                rows.append({**base, "indicator_id": "US06", "qualifier": "", "value": n_nodes / area,
                             "unit": "intersections per km2", "numerator": n_nodes, "denominator": area})
            km = float(lane_km.get(zone_id, 0.0))
            rows.append({**base, "indicator_id": "US10", "qualifier": "",
                         "value": km * 1000.0 / n_res if n_res > 0 else np.nan,
                         "unit": "road lane-m per resident", "numerator": km * 1000.0, "denominator": n_res})
    return rows
