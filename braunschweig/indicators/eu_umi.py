"""Model-based values of the binding EU urban mobility indicators (Implementing Regulation (EU)
2026/1554, Annex) that a simulation can deliver: SU.1, SU.2 (synthetic fleet), HO.3 and AC.1.

The regulation lets SU.1 come from "a transport model"; HO.3 and AC.1 come from timetable data
(here the archived GTFS-based schedule); SU.2 is defined on the vehicle REGISTER, so the model value
(the synthetic fleet assigned to residents) is a plausibility counterpart, never a substitute.
Every definition choice the regulation leaves to the Member State (peak hours) or that the model
forces (stop identity) is a setting and stated in the catalogue.

* SU.1: trips per day of the residents by the five classes of the regulation, by main mode
  (``indicators_eu_su1_mode_classes`` maps model modes to classes; a mode not in the map raises).
* SU.2: fleet vehicles assigned to residents (``<person>:car:<n>``) by energy class x Euro class.
  Energy: petrol incl. HEV, diesel incl. HEV, PHEV, ZEV (BEV), other. Euro: 1-4, 5-6c, 6d, 7, plus
  the HBEFA classes the regulation does not name, kept apart (pre-Euro, 6d-temp, none).
  Ownership (natural or legal person) is not in the model.
* HO.3 / AC.1: access nodes = GTFS stop ids (the schedule splits a stop per network link as
  ``<gtfs stop id>.link:<link>``; the suffix is dropped). AC.1 counts an access node when at least
  one LINE has >= 4 departures at the node per hour of a peak window (all routes of a transitLine
  through the node summed: a MATSim transitRoute is a stop-pattern variant, the regulation's
  "route" is the line; GTFS stop points usually separate the two directions). Reported for "any"
  and for "all" configured windows, since the regulation's wording admits both readings.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

ENERGY_BY_TECHNOLOGY = {
    "petrol (4S)": "petrol_incl_hev",
    "petrol (hybrid)": "petrol_incl_hev",
    "diesel": "diesel_incl_hev",
    "plug-in hybrid petrol/electricity": "phev",
    "electricity": "zev",
}
_EURO = re.compile(r"Euro-(\d)([a-z-]*)", re.IGNORECASE)
AC1_MIN_DEPARTURES_PER_ROUTE_AND_HOUR = 4


def euro_class(concept: str) -> str:
    match = _EURO.search(concept or "")
    if match is None:
        return "none"
    number, suffix = int(match.group(1)), match.group(2).lower()
    if number == 0:
        return "pre_euro"
    if 1 <= number <= 4:
        return "euro_1_4"
    if number == 5 or (number == 6 and suffix in ("", "ab", "a", "b", "c")):
        return "euro_5_6c"
    if number == 6 and suffix == "d-temp":
        return "euro_6d_temp"
    if number == 6 and suffix == "d":
        return "euro_6d"
    if number == 7:
        return "euro_7"
    return "unclassified"


def su1_rows(person_frame: pd.DataFrame, mode_classes: dict, modes: list, scale: float, zone_systems: list) -> list:
    unmapped = sorted(set(modes) - set(mode_classes))
    if unmapped:
        raise ValueError(f"indicators_eu_su1_mode_classes does not map the modes {unmapped}")
    classes = sorted(set(mode_classes.values()))
    rows = []
    for system in zone_systems:
        grouped = person_frame.groupby(system)
        for zone_id, frame in grouped:
            if zone_id == "unassigned":
                continue
            for eu_class in classes:
                columns = [f"trips_{mode}" for mode in modes if mode_classes[mode] == eu_class]
                total = float(frame[columns].to_numpy().sum()) * scale
                rows.append({"indicator_id": "MB16", "qualifier": eu_class, "zone_system": system,
                             "zone_id": str(zone_id), "value": total, "unit": "trips per average working day (residents)"})
    return rows


def su2_rows(fleet: pd.DataFrame, resident_zones: pd.DataFrame, scale: float, zone_systems: list) -> tuple:
    """Rows of the fleet matrix and the counts of fleet cars without a resident owner."""
    cars = fleet[fleet["vehicle_id"].str.contains(":car:", regex=False)].copy()
    cars["person"] = cars["vehicle_id"].str.split(":car:", n=1, regex=False).str[0]
    owners = resident_zones.set_index("person")
    owned = cars[cars["person"].isin(owners.index)].copy()
    counts = {"fleet_cars": int(len(cars)), "fleet_cars_of_residents": int(len(owned))}
    owned["energy"] = owned["hbefa_technology"].map(ENERGY_BY_TECHNOLOGY).fillna("other")
    owned["euro"] = owned["hbefa_concept"].map(euro_class)
    rows = []
    for system in zone_systems:
        owned["zone"] = owned["person"].map(owners[system]).to_numpy()
        table = owned.groupby(["zone", "energy", "euro"]).size()
        for (zone_id, energy, euro), value in table.items():
            if zone_id == "unassigned":
                continue
            rows.append({"indicator_id": "CI13", "qualifier": f"{energy}/{euro}", "zone_system": system,
                         "zone_id": str(zone_id), "value": float(value) * scale, "unit": "vehicles (synthetic fleet)"})
    return rows, counts


def access_node_id(stop_id: str) -> str:
    return stop_id.split(".link:", 1)[0]


def ac1_rows(schedule: dict, peak_windows_s: list) -> tuple:
    """HO.3 and AC.1 rows for the study area, and the counts behind them."""
    if not peak_windows_s:
        raise ValueError("indicators_eu_ac1_peak_windows_seconds needs at least one [start, end) window")
    nodes = set(schedule["stops"]["stop_id"].map(access_node_id))
    per_window = [set() for _ in peak_windows_s]
    stops_without_offset = 0
    counts = {}  # (window index, line id, node) -> departures in the window
    for route in schedule["routes"].itertuples(index=False):
        departures = np.asarray(route.departure_times_s, dtype=float)
        for stop_id, offset in zip(route.stop_ids, route.stop_offsets_s):
            if offset is None:
                stops_without_offset += 1
                continue
            times = departures + offset
            for index, (start, end) in enumerate(peak_windows_s):
                key = (index, route.line_id, access_node_id(stop_id))
                counts[key] = counts.get(key, 0) + int(((times >= start) & (times < end)).sum())
    for (index, _line, node), value in counts.items():
        start, end = peak_windows_s[index]
        if value >= AC1_MIN_DEPARTURES_PER_ROUTE_AND_HOUR * ((end - start) / 3600.0):
            per_window[index].add(node)
    any_window = set().union(*per_window)
    all_windows = set.intersection(*per_window) if per_window else set()
    base = {"indicator_id": "TS05", "zone_system": "study_area", "zone_id": "study_area"}
    rows = [
        {**base, "qualifier": "HO.3_access_nodes", "value": float(len(nodes)), "unit": "access nodes"},
        {**base, "qualifier": "AC.1_any_peak_window", "value": float(len(any_window)), "unit": "access nodes"},
        {**base, "qualifier": "AC.1_all_peak_windows", "value": float(len(all_windows)), "unit": "access nodes"},
    ]
    return rows, {"access_nodes": len(nodes), "route_stops_without_offset": stops_without_offset}
