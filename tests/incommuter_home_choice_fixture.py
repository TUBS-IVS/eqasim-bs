"""Inputs for the home choice of external employees in the in-commuter stage (EPSG:25832, metres).

Kreis 03241 has two Gemeinden inside the 45 km ring: NEAR (16 km north of workplace ``w_03101``, few people) and OUTER
(46 km north, most people), so population alone sends most homes to OUTER and the weight table to NEAR. Kreis 09162 has
no Gemeinde in the ring. ``g_direct`` lies between NEAR and the workplaces, ``g_detour`` far off that way; the Kreis
assignment gives both the same volume.
"""
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, box

from braunschweig.synthesis.incommuters import build_incommuter_frames
from tests.incommuter_donor_fixture import with_donor_household

REGION = box(600000, 5800000, 620000, 5815000)
NEAR, OUTER = (606000.0, 5821000.0), (606000.0, 5851000.0)
WORK = {"w_03101": (606000.0, 5805000.0), "w_03102": (616000.0, 5805000.0)}
GATES = {"g_direct": (606000.0, 5817000.0), "g_detour": (650000.0, 5830000.0)}
STATIONS = {"03241": (604000.0, 5841000.0), "09162": (690000.0, 5340000.0)}
GEMEINDE_AREA = [("03241", "03241001", 1000.0, NEAR), ("03241", "03241002", 9000.0, OUTER),
                 ("03102", "03102000", 5000.0, (616000.0, 5806000.0)),
                 ("09162", "09162000", 1.3e6, (693000.0, 5336000.0))]
#: Table text of the weight table; the parameters are those the reader needs, not the fitted ones.
TABLE_TEXT = """# exp_slope_per_km=0.05
# power_exponent=1.6
# floor_km=2
# source_buffer_m=45000
dest_ags,origin_ags,weight,source
03101000,03241001,0.9,official
03101000,03241002,0.1,fitted
03102000,03241001,1.0,official
03102000,03241002,0.0,fitted
03103000,03241001,0.0,fitted
03103000,03241002,1.0,official
"""


def gemeinden() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        [{"ars5": ars5, "gem_ags": ags, "ewz": ewz, "geometry": box(x - 1000, y - 1000, x + 1000, y + 1000)}
         for ars5, ags, ewz, (x, y) in GEMEINDE_AREA], geometry="geometry", crs="EPSG:25832")


def weights(tmp_path, text=TABLE_TEXT):
    from braunschweig.data.cordon.incommuter_home_choice import load_weights
    path = tmp_path / "weights.csv"
    path.write_text(text, encoding="utf-8")
    return load_weights(path)


def workplaces(commune_ids=("03101000", "03102000")) -> gpd.GeoDataFrame:
    """One workplace per entry, at the point of its Kreis."""
    ids = ["w_" + commune[:5] for commune in commune_ids]
    return gpd.GeoDataFrame({"location_id": ids, "commune_id": list(commune_ids), "employees": 50},
                            geometry=[Point(WORK[i]) for i in ids], crs="EPSG:25832")


def gates_and_assignment():
    gates = gpd.GeoDataFrame({"gate_id": list(GATES), "capacity": 8000.0, "road_class": "motorway"},
                             geometry=[Point(xy) for xy in GATES.values()], crs="EPSG:25832")
    assignment = pd.DataFrame([(ars5, gate, 500, 0) for ars5 in ("03241", "09162", "03102") for gate in GATES],
                              columns=["ars5", "gate_id", "inbound", "outbound"])
    return gates, assignment


def donors():
    persons = with_donor_household(pd.DataFrame({
        "person_id": [1], "employed": [True], "age": [42], "sex": ["female"]}))
    trips = pd.DataFrame([(1, "home", "work", 7 * 3600.0, 8 * 3600.0), (1, "work", "home", 17 * 3600.0, 18 * 3600.0)],
                         columns=["person_id", "preceding_purpose", "following_purpose", "departure_time",
                                  "arrival_time"])
    return persons, trips


def frames(flows=(("03241", "03101", 2000), ("09162", "03102", 400)), modes=None, seed=5, **kwargs):
    """``build_incommuter_frames`` with real homes; switched on by ``origin_weights`` and ``home_random_seed``."""
    gates, assignment = gates_and_assignment()
    persons, trips = donors()
    stations = pd.DataFrame([(ars5, "rail_" + ars5, x, y, "direct", 5e4) for ars5, (x, y) in STATIONS.items()],
                            columns=["source_ars5", "stop_id", "x", "y", "reach", "ewz"])
    return build_incommuter_frames(**{**dict(
        flows=pd.DataFrame(flows, columns=["orig_ars", "dest_ars", "flow"]), zgb_kreise={"03101", "03102", "03103"},
        sampling_rate=0.1, gates=gates, assignment=assignment, zgb_work=workplaces(),
        mode_reference={band: modes or {"car": 1.0} for band in ("<10", ">=10")}, band_edges=(10,),
        hts_persons=persons, hts_trips=trips, person_col="person_id", n_residents=100, n_resident_households=40,
        rng=np.random.default_rng(seed), pt_entry_stops=stations, real_origin=True, gemeinden=gemeinden(),
        zgb_polygon=REGION, source_buffer_m=45000.0), **kwargs})


def points(result, activity_index):
    """Coordinates (persons x 2) of one activity of every person: 0 home, 1 workplace."""
    rows = result["locations"][result["locations"]["activity_index"] == activity_index].set_index("person_id")
    geometry = rows.loc[result["persons"]["person_id"]].geometry
    return np.column_stack([geometry.x, geometry.y])


def everyone_visits() -> pd.DataFrame:
    """Day rates with every registered employee at the workplace, so the visitor frames keep every person."""
    from braunschweig.synthesis.external_worker_days import BANDS
    return pd.DataFrame([{"land": "DE", "distance_class": band, "onsite": 1.0, "home": 0.0, "home_visit": 0.0,
                          "free": 0.0, "elsewhere": 0.0, "elsewhere_visit": 0.0, "regional_weight": 0.0}
                         for band in BANDS])


def real_home_case(**kwargs):
    """Real homes by population, car and transit mixed, balanced modes and day rates: the path the switch changes."""
    return frames(**{**dict(modes={"car": 0.6, "pt": 0.4}, mode_balance=True, day_reference=everyone_visits(),
                            day_seed=7), **kwargs})
