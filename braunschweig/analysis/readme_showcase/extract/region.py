"""Tables of the whole region: totals, the pulse of the day, departures, commuter flows, cars, links, borders, presence per cell.

usage: python -I - <pipeline output directory> <file prefix> <VG250 zip>   (npz on standard output)

Residents only unless a name says otherwise. Coordinates are EPSG:25832 in metres, times are seconds of the simulated day.
"""

import csv
import gzip
import io
import json
import os
import sys
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd

DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
PURPOSES = ["home", "work", "education", "shop", "leisure", "escort", "other", "outside"]
GROUPS = {"home": 0, "work": 1, "education": 2}  # every other purpose inside the region: 3, out and about
STEP_S, BINS = 300, 360  # five-minute bins, 00:00 to 30:00
PRESENCE_CELL_M, CAR_CELL_M = 1000, 500
FIRST_HOUR, LAST_HOUR = 3, 26
FLOWS_KEPT = 400


def log(*values):
    print(*values, file=sys.stderr, flush=True)


def bins(times):
    """Nearest five-minute bin; open starts and ends fall on the first and last one."""
    return np.clip(times.replace([-np.inf, np.inf], [0, BINS * STEP_S]) / STEP_S, 0, BINS).round().astype(int).to_numpy()


def present(row, start, end, rows):
    """Number of intervals that cover each bin, per row."""
    change = np.zeros((rows, BINS + 1), np.int64)
    np.add.at(change, (row, start), 1)
    np.add.at(change, (row, np.maximum(start, end)), -1)
    return np.cumsum(change, 1)[:, :BINS]


def municipalities(vg250):
    with zipfile.ZipFile(vg250) as archive:
        package = next(name for name in archive.namelist() if name.endswith(".gpkg"))
    table = gpd.read_file(f"zip://{vg250}!{package}", layer="vg250_gem", columns=["AGS", "GEN", "GF"])
    if "UTM zone 32N" not in table.crs.to_wkt():
        raise ValueError(f"VG250 is expected in EPSG:25832, got {table.crs}")
    table = table[table.AGS.str[:5].isin(DISTRICTS) & (table.GF == 4)]  # GF 4: land area
    return table.set_crs(None, allow_override=True).dissolve("AGS", aggfunc="first").reset_index()


def borders(places):
    """Simplified outlines of the districts."""
    rings = []
    for outline in places.dissolve(places.AGS.str[:5]).geometry.simplify(120):
        rings += [np.asarray(part.exterior.coords) for part in getattr(outline, "geoms", [outline]) if part.area > 2e6]
    return {"kreis_xy": np.concatenate(rings).astype(np.float32), "kreis_start": np.cumsum([0] + [len(r) for r in rings])}


def presence(activities):
    """Residents per square kilometre, group and full hour from 03:00 to 02:00."""
    inside = activities[activities.purpose != "outside"]
    group = inside.purpose.map(GROUPS).fillna(3).astype(int).to_numpy()
    key = (inside.x // PRESENCE_CELL_M).astype(np.int64).to_numpy() * 100000 + (inside.y // PRESENCE_CELL_M).astype(
        np.int64
    ).to_numpy()
    cells, cell = np.unique(key, return_inverse=True)
    start, end = inside.start_time.to_numpy(), inside.end_time.to_numpy()
    people = np.zeros((4, len(cells), LAST_HOUR - FIRST_HOUR + 1), np.int32)
    for i, hour in enumerate(range(FIRST_HOUR, LAST_HOUR + 1)):
        here = (start <= hour * 3600) & (end > hour * 3600)
        np.add.at(people[:, :, i], (group[here], cell[here]), 1)
    return {"presence_cell": cells, "presence_n": people, "presence_size_m": PRESENCE_CELL_M}


def commuters(activities, places):
    """Persons per pair of home and work municipality."""

    def municipality(purpose):
        first = activities[activities.purpose == purpose].drop_duplicates("person_id").set_index("person_id")
        points = gpd.GeoDataFrame(first[["x", "y"]], geometry=gpd.points_from_xy(first.x, first.y))
        joined = gpd.sjoin(points, places[["AGS", "geometry"]], how="left", predicate="within")
        return joined[~joined.index.duplicated()].AGS

    pairs = pd.DataFrame({"home": municipality("home"), "work": municipality("work")}).dropna()
    flows = pairs[pairs.home != pairs.work].groupby(["home", "work"]).size().sort_values(ascending=False, kind="stable")
    return {
        "workers_with_both_places": len(pairs),
        "commuters_between_municipalities": int(flows.sum()),
        "flows": [[home, work, int(n)] for (home, work), n in flows.head(FLOWS_KEPT).items()],
    }


def cars(vehicle_path, home_path):
    """Household cars at home; vehicles without a household are placeholders of agents without a car of their own."""
    vehicles = pd.read_csv(
        vehicle_path,
        sep=";",
        usecols=["household_id", "mode", "powertrain", "kreis_ags5"],
        dtype={"kreis_ags5": str},
        low_memory=False,
    )
    household_cars = vehicles[(vehicles["mode"] == "car") & vehicles.household_id.notna()]
    homes = gpd.read_file(home_path)
    homes = pd.DataFrame({"household_id": homes.household_id, "x": homes.geometry.x, "y": homes.geometry.y}).drop_duplicates(
        "household_id"
    )
    placed = household_cars.merge(homes, on="household_id", how="inner")
    if len(placed) != len(household_cars):
        raise ValueError(f"{len(household_cars) - len(placed)} household cars have no home")
    electric = placed[placed.powertrain == "bev"]
    key = (electric.x // CAR_CELL_M).astype(np.int64) * 100000 + (electric.y // CAR_CELL_M).astype(np.int64)
    cell, count = np.unique(key, return_counts=True)
    facts = {
        "cars_by_powertrain": {k: int(n) for k, n in placed.powertrain.value_counts().items()},
        "cars_kreis": {k: {"n": len(g), "bev": int((g.powertrain == "bev").sum())} for k, g in placed.groupby("kreis_ags5")},
    }
    return facts, {"ev_cell": cell, "ev_n": count.astype(np.int32)}


def links(path):
    with gzip.open(path, "rt", newline="") as handle:
        rows = csv.reader(handle, delimiter=";")
        head = next(rows)
        at = {name: head.index(name) for name in ("link", "from_node", "to_node", "modes", "osm:way:highway", "geometry")}
        out = {k: [] for k in ("id", "fr", "to", "hw", "rail", "xy")}
        for row in rows:
            line = row[at["geometry"]]
            points = line[line.index("(") + 1 : line.rindex(")")].split(",")
            out["id"].append(row[at["link"]])
            out["fr"].append(row[at["from_node"]])
            out["to"].append(row[at["to_node"]])
            out["hw"].append(row[at["osm:way:highway"]])
            out["rail"].append("rail" in row[at["modes"]] or "tram" in row[at["modes"]])
            out["xy"].append([float(v) for i in (0, -1) for v in points[i].split()[:2]])
    types = {"rail": bool, "xy": np.float32}
    return {"l_" + k: np.array(v, types.get(k, str)) for k, v in out.items()}


def trips_inside(trips, persons):
    """Trips of the residents. The scenario cutter gives the way beyond the border the mode ``outside``; nobody simulates it."""
    trips = trips[trips.person_id.isin(persons)]
    beyond = trips["mode"] == "outside"
    log("trip records of residents", len(trips), "of them beyond the border and not counted", int(beyond.sum()))
    return trips[~beyond]


def main(output, prefix, vg250):
    simulation = os.path.join(output, "matsim_output")
    paths = {
        "persons": os.path.join(output, f"{prefix}_persons.csv"),
        "households": os.path.join(output, f"{prefix}_households.csv"),
        "vehicles": os.path.join(output, f"{prefix}_vehicles.csv"),
        "homes": os.path.join(output, f"{prefix}_homes.gpkg"),
        "activities": os.path.join(simulation, "eqasim_activities.csv.gz"),
        "trips": os.path.join(simulation, "eqasim_trips.csv.gz"),
        "links": os.path.join(simulation, "output_links.csv.gz"),
        "vg250": vg250,
    }
    missing = [p for p in paths.values() if not os.path.isfile(p)]
    if missing:
        raise FileNotFoundError(f"Missing inputs: {missing}")
    persons = pd.read_csv(paths["persons"], sep=";", usecols=["person_id"]).person_id.to_numpy()
    facts = {
        "persons": len(persons),
        "households": len(pd.read_csv(paths["households"], sep=";", usecols=["household_id"])),
        "pulse_names": PURPOSES,
        "pulse_step_s": STEP_S,
    }
    places = municipalities(vg250)
    facts["municipalities"] = len(places)
    centres = places.geometry.representative_point()
    facts["gem"] = [{"ags": a, "name": n, "x": round(p.x), "y": round(p.y)} for a, n, p in zip(places.AGS, places.GEN, centres)]
    arrays = borders(places)

    activities = pd.read_csv(paths["activities"], sep=";", usecols=["person_id", "purpose", "start_time", "end_time", "x", "y"])
    activities = activities[activities.person_id.isin(persons)]
    unknown = set(activities.purpose) - set(PURPOSES)
    if unknown:
        raise ValueError(f"Unknown activity purposes: {sorted(unknown)}")
    facts["residents_with_a_day"] = int(activities.person_id.nunique())
    purpose = activities.purpose.map(PURPOSES.index).to_numpy()
    arrays["pulse"] = present(purpose, bins(activities.start_time), bins(activities.end_time), len(PURPOSES))
    arrays.update(presence(activities))
    log("residents", facts["persons"], "at noon", dict(zip(PURPOSES, arrays["pulse"][:, 144].tolist())))

    trips = pd.read_csv(
        paths["trips"],
        sep=";",
        usecols=["person_id", "departure_time", "travel_time", "mode", "following_purpose", "routed_distance"],
    )
    trips = trips_inside(trips, persons)
    modes = sorted(trips["mode"].unique())
    facts.update(
        trips_residents=len(trips),
        mobile_residents=int(trips.person_id.nunique()),
        modes=modes,
        trip_km_residents=round(float(trips.routed_distance.sum() / 1000)),
    )
    departures = np.zeros((len(PURPOSES), BINS), np.int64)
    np.add.at(
        departures,
        (trips.following_purpose.map(PURPOSES.index).to_numpy(), np.clip(trips.departure_time // STEP_S, 0, BINS - 1).astype(int)),
        1,
    )
    arrays["departures"] = departures
    arrays["moving"] = present(
        trips["mode"].map(modes.index).to_numpy(),
        bins(trips.departure_time),
        bins(trips.departure_time + trips.travel_time),
        len(modes),
    )
    facts.update(commuters(activities, places))
    car_facts, car_cells = cars(paths["vehicles"], paths["homes"])
    facts.update(car_facts)
    arrays.update(car_cells)
    arrays.update(links(paths["links"]))
    facts["links"] = len(arrays["l_id"])
    log("trips", facts["trips_residents"], "largest flows", facts["flows"][:3], "cars", facts["cars_by_powertrain"])
    out = io.BytesIO()
    np.savez_compressed(
        out,
        facts=json.dumps(facts),
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in paths.values()]),
        **arrays,
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:4])
