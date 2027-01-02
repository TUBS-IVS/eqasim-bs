"""Road gate of the archived trips beyond the ring: recorded rule (smallest straight-line detour) against travel time (#829).

Calls ``build_portal_trips`` of this checkout on the cached inputs up to the point where the origin and the outside point of
every stay are known (before the rail gates, which need the router), joins mode and gate of the archived stays, checks that
the old rule reproduces the archived gates, and applies the choice by travel time to the same stays.

    python portal_gate_choice.py SOURCE_CACHE GATE_TIMES_VIEW OUT.csv.gz      (run from the repository root)
"""
import glob
import json
import logging
import os
import pickle
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.getcwd())
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
from braunschweig.data.cordon import gate_times as T  # noqa: E402
from braunschweig.data.spatial.cordon import build_cordon_polygon, buffer_m_from_fraction  # noqa: E402
from braunschweig.synthesis.portal_trips import config_keys as keys, gates as G, stage as P  # noqa: E402

cache, view, out = sys.argv[1:4]


def load(name):
    path, = glob.glob(os.path.join(cache, name + "__" + "?" * 32 + ".p"))
    with open(path, "rb") as handle:
        return pickle.load(handle)


class Captured(Exception):
    pass


def capture(stays, trips, modes, availability, origin_xy, point_xy, *_rest):
    raise Captured(stays, origin_xy, point_xy)


P._resolve_pt_stays = capture
# Settings of the rail gates: declared by the function, never used before the capture point.
NO_TIMETABLE = SimpleNamespace(stops=(), routes=())
SETTINGS = dict(n_candidates=5, max_extra_detour_m=10000.0, service_window_s=3600.0, shift_window_s=7200.0, shift_step_s=1800.0,
                min_stay_s=1800.0, no_connection_warn_share=1.0, shift_return_earlier=True,
                no_connection_last_resort="car_passenger", latest_arrival_s=None)
muni = load("data.spatial.municipalities")
gates, links = load("braunschweig.synthesis.cordon_gates")["gates"], load("braunschweig.data.cordon_network")
polygon = build_cordon_polygon(muni, buffer_m_from_fraction(muni, 0.10))
work, education = load("braunschweig.synthesis.shift_days.workplace_exchange_stage")
try:
    P.build_portal_trips(
        trips=load(P.TRIPS_STAGE), persons=load("braunschweig.popsim.enriched_adapter"), df_home=load("braunschweig.synthesis.locations.home_cell"),
        df_work=work, df_education=education, gates=gates, links=links,
        external_points=load("braunschweig.data.external_secondary_points"), schedule=NO_TIMETABLE, cut_schedule=NO_TIMETABLE,
        hub_stop_ids=set(), router=None, pt_gate_modes="all", gate_settings=SETTINGS, cordon_polygon=polygon,
        threshold_m=45000.0, tolerance=keys.DEFAULT_EXTERNAL_POINT_DISTANCE_TOLERANCE, warn_share=1.0, fallback_warn_share=1.0,
        seed=1234, soft_mode_max_distance_m={"walk": 5000.0, "bicycle": 30000.0})
except Captured as captured:
    stays, origin, point = captured.args
archived = load("braunschweig.synthesis.portal_trips.stage")["anchors"]
assert len(archived) == len(stays) and (archived["person_id"].to_numpy() == stays["person_id"].to_numpy()).all()
road = (archived["kind"] == "road").to_numpy()
origin, point, archived = origin[road], point[road], archived[road].reset_index(drop=True)
road_gates = G.gate_inside_points(gates, links, polygon)
ids, xy = road_gates["gate_id"].to_numpy(), np.column_stack([road_gates.geometry.x, road_gates.geometry.y])
old = ids[G._nearest_by_detour(origin, point, xy)]
with open(os.path.join(view, "result.p"), "rb") as handle:
    times = pickle.load(handle)
new, counts = T.choose(times, point, origin, lambda rows: old[rows], max_fallback_share=0.05, label="trips beyond the ring")
same = float((old == archived["gate_id"].to_numpy()).mean())
print("old rule reproduces the archived gate for %.4f of %d road stays" % (same, len(old)), json.dumps(counts))
frame = archived[["person_id", "activity_index", "mode"]].assign(
    gate_archived=archived["gate_id"], gate_straight_line=old, gate_travel_time=new, origin_x=origin[:, 0],
    origin_y=origin[:, 1], point_x=point[:, 0], point_y=point[:, 1])
frame.to_csv(out, index=False)
print("gate changes for %.3f of the stays" % np.mean(old != new))
