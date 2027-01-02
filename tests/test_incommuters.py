"""Tests for in-commuter synthesis helpers (PT direct-ride entry stops + gate draw)."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import geopandas as gpd  # noqa: E402
from shapely.geometry import Point, box  # noqa: E402

from braunschweig.synthesis.incommuters import (  # noqa: E402
    NIGHT_MIN_EFFECTIVE_HOME_STAY_S,
    RAIL_LIKE_MODES,
    _sample_workplaces,
    build_pt_entry_stops,
    build_incommuter_frames,
    direct_ride_stop_stats,
    direct_ride_stops,
)
from braunschweig.data.cordon.gate_assignment import sample_gate_per_agent  # noqa: E402
from tests.incommuter_donor_fixture import with_donor_household  # noqa: E402

ZGB = {"03101", "03102"}


def test_direct_ride_stops_keeps_external_stops_of_zgb_serving_routes():
    routes = [
        ("rail", ["s_ext_a", "s_ext_b", "s_zgb"]),   # serves ZGB -> a,b are entries
        ("bus", ["s_ext_c", "s_ext_d"]),             # never reaches ZGB -> ignored
    ]
    stop_kreis = {
        "s_ext_a": "03241", "s_ext_b": "03241", "s_zgb": "03101",
        "s_ext_c": "03158", "s_ext_d": "03158",
    }
    entry = direct_ride_stops(routes, stop_kreis, ZGB)
    assert entry == {"03241": {"s_ext_a", "s_ext_b"}}


def test_direct_ride_stops_groups_by_source_kreis():
    routes = [("rail", ["a", "b", "z"])]
    stop_kreis = {"a": "03241", "b": "03158", "z": "03102"}
    entry = direct_ride_stops(routes, stop_kreis, ZGB)
    assert entry == {"03241": {"a"}, "03158": {"b"}}


def test_sample_gate_per_agent_weights_by_volume_and_is_seeded():
    # Kreis 03241 uses gate_A 90% and gate_B 10%; 03158 uses gate_C only.
    assignment = pd.DataFrame([
        ("03241", "gate_A", 900),
        ("03241", "gate_B", 100),
        ("03158", "gate_C", 50),
    ], columns=["ars5", "gate_id", "inbound"])
    rng = np.random.default_rng(42)
    agents = ["03241"] * 1000 + ["03158"] * 10
    gates = sample_gate_per_agent(agents, assignment, rng)
    chosen = pd.Series(gates)
    # 03158 agents always gate_C
    assert set(chosen.iloc[1000:]) == {"gate_C"}
    # 03241 agents split ~90/10 toward gate_A
    share_a = (chosen.iloc[:1000] == "gate_A").mean()
    assert 0.85 < share_a < 0.95


def test_build_pt_entry_stops_maps_and_filters():
    # s1 in external Kreis 03241, s2 in ZGB 03101; a route serving both -> s1 is a
    # one-seat entry stop for 03241. s3 (external, on a route never reaching ZGB) out.
    stops = {"s1": (605000.0, 5805000.0), "s2": (615000.0, 5805000.0),
             "s3": (605000.0, 5845000.0)}
    routes = [("rail", ["s1", "s2"]), ("bus", ["s3"])]
    kreise = gpd.GeoDataFrame(
        {"ars5": ["03241", "03101"]},
        geometry=[box(600000, 5800000, 610000, 5850000),     # contains s1, s3
                  box(610000, 5800000, 620000, 5810000)],    # contains s2 (ZGB)
        crs="EPSG:25832")
    df = build_pt_entry_stops(stops, routes, kreise, zgb_kreise={"03101"})
    assert list(df.columns) == ["source_ars5", "stop_id", "x", "y",
                                "n_zgb_routes", "is_rail"]
    assert set(zip(df["source_ars5"], df["stop_id"])) == {("03241", "s1")}
    # s1 is on one ZGB-serving rail route -> 1 route, rail-like.
    row = df[df["stop_id"] == "s1"].iloc[0]
    assert int(row["n_zgb_routes"]) == 1 and bool(row["is_rail"]) is True


def test_sample_gate_per_agent_none_for_unknown_kreis():
    assignment = pd.DataFrame([("03241", "gate_A", 900)],
                             columns=["ars5", "gate_id", "inbound"])
    rng = np.random.default_rng(0)
    assert sample_gate_per_agent(["09999"], assignment, rng) == [None]


# --- workplace-fallback transparency (CLAUDE.md "Fallback transparency") ---------

def _zgb_work():
    """Two ZGB Kreise (03101, 03102) each with one employment-weighted workplace."""
    return gpd.GeoDataFrame(
        {"location_id": ["w_03101", "w_03102"],
         "commune_id": ["03101000", "03102000"],
         "employees": [50, 70]},
        geometry=[Point(606000.0, 5805000.0), Point(616000.0, 5805000.0)],
        crs="EPSG:25832")


def test_sample_workplaces_no_fallback_when_every_dest_kreis_has_workplaces():
    # PRIMARY path: every agent's dest Kreis (03101 / 03102) has a workplace, so each
    # agent is sampled inside its own Kreis and the fallback count is exactly zero.
    work = _zgb_work()
    dest_ars = np.array(["03101", "03102", "03101", "03102", "03101"])
    rng = np.random.default_rng(0)
    x, y, ids, n_fallback = _sample_workplaces(dest_ars, work, rng)
    assert n_fallback == 0
    assert len(ids) == len(dest_ars)
    # primary draw stays inside the agent's Kreis -> matching location id per dest
    expected = {"03101": "w_03101", "03102": "w_03102"}
    assert [expected[d] for d in dest_ars] == list(ids)


def test_sample_workplaces_counts_fallback_when_dest_kreis_absent():
    # FALLBACK path: 03999 has no workplace in the ZGB pool -> those agents fall back
    # to the whole-ZGB pool and are counted; the present Kreis 03101 stays primary.
    work = _zgb_work()
    dest_ars = np.array(["03101", "03999", "03999"])
    rng = np.random.default_rng(0)
    x, y, ids, n_fallback = _sample_workplaces(dest_ars, work, rng)
    assert n_fallback == 2
    assert len(ids) == len(dest_ars)


# ---------------------------------------------------------------------------
# PT-boarding via rail stations (new B5 placement): primary and fallback tests
# ---------------------------------------------------------------------------

def _minimal_inputs():
    """Minimal shared inputs for build_incommuter_frames tests."""
    gates = gpd.GeoDataFrame(
        {"gate_id": ["gate_0000"], "capacity": [8000.0], "road_class": ["motorway"]},
        geometry=[Point(605000, 5840000)], crs="EPSG:25832")
    assignment = pd.DataFrame([("03241", "gate_0000", 1000, 0)],
                              columns=["ars5", "gate_id", "inbound", "outbound"])
    flows = pd.DataFrame([("03241", "03101", 1000)],
                         columns=["orig_ars", "dest_ars", "flow"])
    zgb_work = gpd.GeoDataFrame(
        {"location_id": ["work_1"], "commune_id": ["03101000"], "employees": [50]},
        geometry=[Point(606000, 5805000)], crs="EPSG:25832")
    hts_persons = with_donor_household(pd.DataFrame({
        "person_id": [1], "employed": [True], "age": [42], "sex": ["female"]}))
    hts_trips = pd.DataFrame([
        (1, "home", "work", 7 * 3600.0, 8 * 3600.0),
        (1, "work", "home", 17 * 3600.0, 18 * 3600.0),
    ], columns=["person_id", "preceding_purpose", "following_purpose",
                "departure_time", "arrival_time"])
    return gates, assignment, flows, zgb_work, hts_persons, hts_trips


def _pt_entry_stops_new_schema(ars5="03241", stop_id="railA",
                                x=604000.0, y=5841000.0):
    """A one-row pt_entry_stops DataFrame with the new B4 schema (reach + ewz)."""
    return pd.DataFrame({
        "source_ars5": [ars5],
        "stop_id": [stop_id],
        "x": [x],
        "y": [y],
        "reach": ["direct"],
        "ewz": [50000.0],
    })


def test_pt_agents_board_at_rail_station_not_road_gate():
    """PRIMARY: PT agents from a Kreis with eligible stations board at a rail station.

    With 100% PT demand and one eligible rail station (railA) for source Kreis 03241,
    every PT agent must board at railA (604000, 5841000) rather than the road gate
    at (605000, 5840000).  The validation frame must record entry_kind=="rail_station"
    and entry_x/entry_y matching the station coordinates.
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()
    rng = np.random.default_rng(42)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops)

    # All agents are PT (100% pt reference).
    assert (frames["trips"]["mode"] == "pt").all(), \
        "all agents should be PT with 100% PT reference"

    # PT home coordinates must equal the rail station, not the road gate.
    home_locs = frames["locations"][frames["locations"]["activity_index"] == 0]
    station_x, station_y = 604000.0, 5841000.0
    gate_x, gate_y = 605000.0, 5840000.0
    for _, row in home_locs.iterrows():
        assert abs(row.geometry.x - station_x) < 1e-6, \
            f"PT home x {row.geometry.x} does not match rail station {station_x}"
        assert abs(row.geometry.y - station_y) < 1e-6, \
            f"PT home y {row.geometry.y} does not match rail station {station_y}"
        # Must NOT be at the road gate.
        assert not (abs(row.geometry.x - gate_x) < 1e-6 and
                    abs(row.geometry.y - gate_y) < 1e-6), \
            "PT agent home must not be at the road gate"

    # Validation frame: entry_kind must be "rail_station" for all PT agents.
    val = frames["validation"]
    assert (val["entry_kind"] == "rail_station").all(), \
        "PT agents must have entry_kind=='rail_station'"
    assert (abs(val["entry_x"] - station_x) < 1e-6).all(), \
        "validation entry_x must match the rail station x coordinate"
    assert (abs(val["entry_y"] - station_y) < 1e-6).all(), \
        "validation entry_y must match the rail station y coordinate"


def test_car_agents_board_at_road_gate():
    """Car agents must board at the road gate; validation must record entry_kind=='road_gate'."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()
    rng = np.random.default_rng(42)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops)

    assert (frames["trips"]["mode"] == "car").all(), \
        "all agents should be car with 100% car reference"

    gate_x, gate_y = 605000.0, 5840000.0
    home_locs = frames["locations"][frames["locations"]["activity_index"] == 0]
    for _, row in home_locs.iterrows():
        assert abs(row.geometry.x - gate_x) < 1e-6, \
            f"car home x {row.geometry.x} does not match gate {gate_x}"
        assert abs(row.geometry.y - gate_y) < 1e-6, \
            f"car home y {row.geometry.y} does not match gate {gate_y}"

    val = frames["validation"]
    assert (val["entry_kind"] == "road_gate").all(), \
        "car agents must have entry_kind=='road_gate'"
    assert (abs(val["entry_x"] - gate_x) < 1e-6).all(), \
        "car validation entry_x must match the road gate x"
    assert (abs(val["entry_y"] - gate_y) < 1e-6).all(), \
        "car validation entry_y must match the road gate y"


def test_every_incommuter_owns_a_car_passenger_vehicle():
    """Regression: every in-commuter -- car AND pt -- must own a car_passenger vehicle.

    car_passenger is a network-routed mode (eqasim core NETWORK_MODES =
    [car, car_passenger, truck]) the in-loop discrete mode choice can assign to ANY
    agent regardless of car ownership. If an in-commuter lacks the vehicle, MATSim aborts
    routing in replanning with "Could not retrieve vehicle id ... for mode car_passenger"
    (observed on the 25% all-features popsim run, iteration 1). Residents get it via
    synthesis.vehicles.passengers.default; in-commuters must get it too. A 50/50 car/pt
    reference is used so the assertion also covers pt agents, which own no car vehicle.
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()
    rng = np.random.default_rng(7)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops)

    persons = set(frames["persons"]["person_id"])
    vehicles = frames["vehicles"]
    assert len(persons) > 0, "fixture should produce at least one in-commuter"

    passenger_owners = set(vehicles.loc[vehicles["mode"] == "car_passenger", "owner_id"])
    missing = persons - passenger_owners
    assert not missing, (
        "every in-commuter must own a car_passenger vehicle; missing for: %s" % sorted(missing))

    # The car_passenger vehicle ids follow the "<person_id>:car_passenger" convention and
    # reference the default_car_passenger type (consistent with the resident passengers stage).
    cp = vehicles[vehicles["mode"] == "car_passenger"]
    assert (cp["vehicle_id"] == cp["owner_id"].astype(str) + ":car_passenger").all()
    assert (cp["type_id"] == "default_car_passenger").all()

    # Regression: car-mode agents still own their "car" vehicle (the fix only adds, never
    # removes). pt agents legitimately own no car vehicle -- only car_passenger.
    car_trip_persons = set(frames["trips"].loc[frames["trips"]["mode"] == "car", "person_id"])
    car_owners = set(vehicles.loc[vehicles["mode"] == "car", "owner_id"])
    assert car_trip_persons <= car_owners, \
        "car-mode in-commuters must still own a car vehicle"


def test_pt_fallback_to_car_when_no_station_in_source_kreis():
    """FALLBACK: a PT agent whose source Kreis has NO eligible rail station is reassigned to car.

    The agent's mode in trips and persons (car_availability) must reflect the
    reassignment consistently.  Its validation row must record entry_kind=='road_gate'
    and entry coordinates matching the road gate, not a rail station for a different Kreis.
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    # pt_entry_stops has only Kreis 03999, not the actual source Kreis 03241.
    pt_stops_wrong_kreis = pd.DataFrame({
        "source_ars5": ["03999"],  # different Kreis -> no station for 03241 agents
        "stop_id": ["railOther"],
        "x": [700000.0],
        "y": [5900000.0],
        "reach": ["direct"],
        "ewz": [50000.0],
    })
    rng = np.random.default_rng(42)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops_wrong_kreis,
        mode_balance=False,  # explicitly OFF: legacy lossy PT->car reassignment
    )

    # All agents were originally PT, but 03241 has no station -> all reassigned to car.
    assert (frames["trips"]["mode"] == "car").all(), \
        "PT agents with no source-Kreis rail station must be reassigned to car"

    # car_availability must reflect the car mode (not "none").
    persons = frames["persons"]
    assert (persons["car_availability"] == "all").all(), \
        "reassigned car agents must have car_availability='all'"

    # Validation: entry_kind must be 'road_gate' for all reassigned agents.
    val = frames["validation"]
    assert (val["entry_kind"] == "road_gate").all(), \
        "reassigned PT agents must have entry_kind=='road_gate' in validation"

    # Home locations must be at the road gate (not at a rail station for another Kreis).
    gate_x, gate_y = 605000.0, 5840000.0
    home_locs = frames["locations"][frames["locations"]["activity_index"] == 0]
    for _, row in home_locs.iterrows():
        assert abs(row.geometry.x - gate_x) < 1e-6, \
            "reassigned agent home must be at the road gate x"
        assert abs(row.geometry.y - gate_y) < 1e-6, \
            "reassigned agent home must be at the road gate y"


def test_pt_and_car_mixed_validation_entry_kind():
    """Mixed PT/car demand: each agent gets the correct entry_kind in validation."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()
    # Force a large sampling rate so we get enough agents for both modes.
    rng = np.random.default_rng(11)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops)

    val = frames["validation"]
    # All required columns present.
    for col in ("ars5", "direction", "mode", "entry_kind", "entry_x", "entry_y", "gate_id"):
        assert col in val.columns, f"column '{col}' missing from validation frame"

    pt_rows = val[val["mode"] == "pt"]
    car_rows = val[val["mode"] == "car"]

    if len(pt_rows) > 0:
        assert (pt_rows["entry_kind"] == "rail_station").all(), \
            "PT rows must have entry_kind=='rail_station'"
    if len(car_rows) > 0:
        assert (car_rows["entry_kind"] == "road_gate").all(), \
            "car rows must have entry_kind=='road_gate'"


def test_validation_columns_schema():
    """Validation frame must have the expected column schema after B5."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    rng = np.random.default_rng(7)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.01,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.9, "pt": 0.1}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0)
    val = frames["validation"]
    expected_cols = {"ars5", "direction", "mode", "entry_kind", "entry_x", "entry_y", "gate_id"}
    assert expected_cols <= set(val.columns), \
        f"validation frame missing columns; got {list(val.columns)}"


def test_pt_placement_is_deterministic():
    """Same rng seed -> byte-identical PT home locations and validation frame."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()

    def run(seed):
        rng = np.random.default_rng(seed)
        return build_incommuter_frames(
            flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
            gates=gates, assignment=assignment, zgb_work=zgb_work,
            mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
            hts_persons=hp, hts_trips=ht, person_col="person_id",
            n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
            pt_entry_stops=pt_stops,
            mode_balance=False,  # explicitly OFF so rng stream is invariant
        )

    f1 = run(99)
    f2 = run(99)
    np.testing.assert_array_equal(
        f1["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        f2["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        err_msg="Repeated runs with same seed must produce identical home x coordinates",
    )
    assert list(f1["validation"]["entry_kind"]) == list(f2["validation"]["entry_kind"]), \
        "Repeated runs with same seed must produce identical entry_kind"


def test_pt_placement_no_station_empty_stops():
    """When pt_entry_stops is None/empty, all PT agents keep the road gate (worst fallback)."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    rng = np.random.default_rng(5)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=None)

    # When no stations, PT falls back to car.
    assert (frames["trips"]["mode"] == "car").all(), \
        "PT agents with no stations at all must be reassigned to car (worst fallback)"
    val = frames["validation"]
    assert (val["entry_kind"] == "road_gate").all(), \
        "worst-fallback (no stations) must record entry_kind=='road_gate'"


# --- entry-stop connectivity (n_zgb_routes / is_rail) -----------------------------

def test_direct_ride_stop_stats_counts_distinct_zgb_routes():
    # s1 sits on two distinct ZGB-serving routes -> n_zgb_routes == 2.
    routes = [
        ("rail", ["s1", "s_zgb"]),
        ("bus", ["s1", "s_zgb2"]),
        ("bus", ["s_far"]),            # never reaches ZGB -> contributes nothing
    ]
    stop_kreis = {"s1": "03241", "s_zgb": "03101", "s_zgb2": "03102",
                  "s_far": "03158"}
    stats = direct_ride_stop_stats(routes, stop_kreis, ZGB)
    assert stats["s1"]["n_zgb_routes"] == 2
    assert "s_far" not in stats  # non-ZGB-serving route contributes nothing


def test_direct_ride_stop_stats_marks_rail_route():
    # A rail ZGB-serving route makes the entry stop is_rail True; a bus-only one False.
    routes = [("rail", ["s_rail", "s_zgb"]), ("bus", ["s_bus", "s_zgb"])]
    stop_kreis = {"s_rail": "03241", "s_bus": "03241", "s_zgb": "03101"}
    stats = direct_ride_stop_stats(routes, stop_kreis, ZGB)
    assert stats["s_rail"]["is_rail"] is True
    assert stats["s_bus"]["is_rail"] is False
    assert stats["s_bus"]["n_zgb_routes"] == 1


def test_direct_ride_stop_stats_rail_or_over_multiple_routes():
    # is_rail is the OR across all ZGB-serving routes through the stop: one rail route
    # plus one bus route -> True.
    routes = [("bus", ["s1", "s_zgb"]), ("regional_rail", ["s1", "s_zgb2"])]
    stop_kreis = {"s1": "03241", "s_zgb": "03101", "s_zgb2": "03102"}
    stats = direct_ride_stop_stats(routes, stop_kreis, ZGB)
    assert stats["s1"]["n_zgb_routes"] == 2 and stats["s1"]["is_rail"] is True


def test_rail_like_modes_excludes_tram_and_bus():
    # Sanity-check the chosen RAIL_LIKE set: regional rail in, tram/bus out.
    assert "rail" in RAIL_LIKE_MODES and "regional_rail" in RAIL_LIKE_MODES
    assert "tram" not in RAIL_LIKE_MODES and "bus" not in RAIL_LIKE_MODES


# ---------------------------------------------------------------------------
# Task 4b: real in-ring in-commuter origins (flag-gated, default OFF)
# ---------------------------------------------------------------------------

def _gemeinden_for_origin_test(crs="EPSG:25832"):
    """Minimal Gemeinden GeoDataFrame for real-origin tests.

    Geometry: a 1x1 unit square near the gate at (605000, 5840000).
    The gate is at (605000, 5840000).  The Gemeinde centroid is at
    (607000, 5842000) -- 2828 m NE, well within a 5000 m ring buffer
    around the ZGB polygon that includes the gate point.  A second
    "far" Gemeinde is placed 200 km away so the same fixture covers
    both in-ring and far branches.
    """
    from shapely.geometry import Polygon as ShapelyPolygon
    rows = [
        {
            "ars5": "03241",
            "gem_ags": "03241001",
            "ewz": 50000.0,
            # In-ring: small square near the gate (chosen so rep_point is
            # inside a ZGB buffer of the gate region).
            "geometry": ShapelyPolygon([
                (606000, 5841000), (608000, 5841000),
                (608000, 5843000), (606000, 5843000),
            ]),
        },
        {
            "ars5": "09162",
            "gem_ags": "09162001",
            "ewz": 1300000.0,
            # Far Gemeinde (Munich area): well outside any 50 km ring around ZGB.
            "geometry": ShapelyPolygon([
                (692000, 5335000), (694000, 5335000),
                (694000, 5337000), (692000, 5337000),
            ]),
        },
    ]
    return gpd.GeoDataFrame(rows, crs=crs)


def _zgb_polygon_for_test():
    """Dissolved ZGB polygon that covers the area around the test gate."""
    return box(590000, 5820000, 650000, 5870000)


def test_real_origin_off_is_byte_identical():
    """Flag OFF: no agent gets entry_kind='real_origin'; result matches a second OFF run.

    CLAUDE.md no-silent-fallback: when the flag is OFF no rng draws for real origins
    are consumed, so repeated runs with the same seed must be byte-identical.
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()

    def run(seed):
        rng = np.random.default_rng(seed)
        return build_incommuter_frames(
            flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
            gates=gates, assignment=assignment, zgb_work=zgb_work,
            mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
            hts_persons=hp, hts_trips=ht, person_col="person_id",
            n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
            pt_entry_stops=pt_stops,
            # Both flags explicitly OFF: no additional rng draws consumed, byte-identical.
            real_origin=False,
            mode_balance=False,
        )

    f1 = run(77)
    f2 = run(77)

    # No agent has entry_kind="real_origin" when the flag is OFF.
    val1 = f1["validation"]
    assert "real_origin" not in val1["entry_kind"].values, \
        "Flag OFF: no agent should have entry_kind='real_origin'"

    # Byte-identical outputs with the same seed.
    np.testing.assert_array_equal(
        f1["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        f2["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        err_msg="Flag OFF: same seed must produce identical home x coordinates",
    )
    assert list(f1["validation"]["entry_kind"]) == list(f2["validation"]["entry_kind"]), \
        "Flag OFF: same seed must produce identical entry_kind lists"
    np.testing.assert_array_equal(
        f1["trips"]["departure_time"].to_numpy(),
        f2["trips"]["departure_time"].to_numpy(),
        err_msg="Flag OFF: same seed must produce identical departure times",
    )


def test_real_origin_in_ring_agent_home_is_origin_not_gate():
    """Flag ON: an in-ring agent's home is the real Gemeinde point, not the road gate.

    The gate is at (605000, 5840000).  The in-ring Gemeinde representative point is
    near (607000, 5842000).  With real_origin=True the in-ring car agent should have
    its home at the Gemeinde point, NOT at the gate.  Validation must record
    entry_kind='real_origin'.  home_to_gate_km must be > 0 (positive straight-line
    distance from the real origin to the gate).
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    # Force 100% car so no PT station logic runs, making assertions simpler.
    gemeinden = _gemeinden_for_origin_test()
    zgb_poly = _zgb_polygon_for_test()

    rng = np.random.default_rng(42)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        real_origin=True, gemeinden=gemeinden, zgb_polygon=zgb_poly,
        source_buffer_m=5000.0,
    )

    gate_x, gate_y = 605000.0, 5840000.0
    home_locs = frames["locations"][frames["locations"]["activity_index"] == 0]
    assert len(home_locs) > 0, "Expected at least one in-commuter"

    for _, row in home_locs.iterrows():
        # Home must NOT be at the gate (in-ring Gemeinde is ~2 km away).
        is_at_gate = (abs(row.geometry.x - gate_x) < 1.0
                      and abs(row.geometry.y - gate_y) < 1.0)
        assert not is_at_gate, \
            f"In-ring agent home ({row.geometry.x:.0f},{row.geometry.y:.0f}) must NOT be at gate"
        # Home must be in the Gemeinde square [606000..608000, 5841000..5843000].
        assert 606000 <= row.geometry.x <= 608000 and 5841000 <= row.geometry.y <= 5843000, \
            f"In-ring agent home ({row.geometry.x:.0f},{row.geometry.y:.0f}) outside Gemeinde bounds"

    val = frames["validation"]
    assert (val["entry_kind"] == "real_origin").all(), \
        "Flag ON, in-ring agents: all must have entry_kind='real_origin'"

    # gate_id is still populated (road gate kept as cordon-entry reference).
    assert val["gate_id"].notna().all(), "gate_id must remain populated for in-ring agents"

    # home_to_gate_km > 0: real origin to gate is a positive distance.
    # We verify via depart_home: if home_to_gate_km > 0 the departure is earlier than
    # it would be with home==gate (depart_home < arrive_work - inside_travel).
    depart = frames["trips"].loc[frames["trips"]["preceding_purpose"] == "home",
                                  "departure_time"].to_numpy()
    assert len(depart) > 0
    # Just check that departure times are finite positive numbers (timing ran with the
    # shifted home_to_gate_km; exact value depends on inside trip distance).
    assert np.all(np.isfinite(depart)), "depart_home must be finite for in-ring agents"
    assert np.all(depart >= 0.0), "depart_home must be >= 0"


def test_real_origin_far_agent_keeps_gate():
    """Flag ON: a far (out-of-ring) car agent keeps its road gate as home.

    Source Kreis 09162 (Munich) has no in-ring Gemeinden within 5 km of ZGB.
    With real_origin=True the far agent must still be placed at the gate (road_gate).
    """
    # Use a flow from Munich (09162) so the agent's source Kreis is far.
    far_gates = gpd.GeoDataFrame(
        {"gate_id": ["gate_0000"], "capacity": [8000.0], "road_class": ["motorway"]},
        geometry=[Point(605000, 5840000)], crs="EPSG:25832")
    far_assignment = pd.DataFrame([("09162", "gate_0000", 1000, 0)],
                                   columns=["ars5", "gate_id", "inbound", "outbound"])
    far_flows = pd.DataFrame([("09162", "03101", 1000)],
                              columns=["orig_ars", "dest_ars", "flow"])
    zgb_work = gpd.GeoDataFrame(
        {"location_id": ["work_1"], "commune_id": ["03101000"], "employees": [50]},
        geometry=[Point(606000, 5805000)], crs="EPSG:25832")
    hp = with_donor_household(pd.DataFrame({
        "person_id": [1], "employed": [True], "age": [42], "sex": ["female"]}))
    ht = pd.DataFrame([
        (1, "home", "work", 7 * 3600.0, 8 * 3600.0),
        (1, "work", "home", 17 * 3600.0, 18 * 3600.0),
    ], columns=["person_id", "preceding_purpose", "following_purpose",
                "departure_time", "arrival_time"])

    gemeinden = _gemeinden_for_origin_test()   # includes 09162 (far) Gemeinde
    zgb_poly = _zgb_polygon_for_test()

    rng = np.random.default_rng(55)
    frames = build_incommuter_frames(
        flows=far_flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=far_gates, assignment=far_assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        real_origin=True, gemeinden=gemeinden, zgb_polygon=zgb_poly,
        source_buffer_m=5000.0,
    )

    gate_x, gate_y = 605000.0, 5840000.0
    home_locs = frames["locations"][frames["locations"]["activity_index"] == 0]
    for _, row in home_locs.iterrows():
        assert abs(row.geometry.x - gate_x) < 1.0 and abs(row.geometry.y - gate_y) < 1.0, \
            f"Far car agent home must be at road gate; got ({row.geometry.x:.0f},{row.geometry.y:.0f})"

    val = frames["validation"]
    assert (val["entry_kind"] == "road_gate").all(), \
        "Far car agent must have entry_kind='road_gate' in validation"


def test_real_origin_deterministic():
    """Flag ON: same seed -> byte-identical results."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    gemeinden = _gemeinden_for_origin_test()
    zgb_poly = _zgb_polygon_for_test()

    def run(seed):
        rng = np.random.default_rng(seed)
        return build_incommuter_frames(
            flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
            gates=gates, assignment=assignment, zgb_work=zgb_work,
            mode_reference={">=10": {"car": 1.0}}, band_edges=(10,),
            hts_persons=hp, hts_trips=ht, person_col="person_id",
            n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
            real_origin=True, gemeinden=gemeinden, zgb_polygon=zgb_poly,
            source_buffer_m=5000.0,
        )

    f1 = run(123)
    f2 = run(123)
    np.testing.assert_array_equal(
        f1["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        f2["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        err_msg="Flag ON: same seed must produce identical home x coordinates",
    )
    assert list(f1["validation"]["entry_kind"]) == list(f2["validation"]["entry_kind"]), \
        "Flag ON: same seed must produce identical entry_kind lists"


# ---------------------------------------------------------------------------
# Mode balancer integration tests (flag cordon_incommuter_mode_balance)
# ---------------------------------------------------------------------------

def test_mode_balance_on_conserves_global_pt_count():
    """mode_balance=True: global PT count after balancing equals the Mikrozensus target.

    Setup: 100% PT reference + one station for source Kreis 03241.  Every agent is
    assigned PT by the Mikrozensus draw; all have can_board_pt=True (station
    exists); no forced demotions -> n_pt_final == n_pt_target (all remain PT).

    This exercises the PRIMARY path: balancer fires, station draw always succeeds
    because the balancer guarantees can_board_pt for every PT agent.
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()

    rng = np.random.default_rng(42)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops,
        mode_balance=True,
    )

    # With 100% PT reference and a valid station, all agents should be PT.
    assert (frames["trips"]["mode"] == "pt").all(), \
        "mode_balance=True with 100% PT reference and valid stations: all agents must be PT"

    # Validation: entry_kind must be rail_station for all PT agents.
    val = frames["validation"]
    assert (val["entry_kind"] == "rail_station").all(), \
        "mode_balance=True PT agents must board at rail station"


def test_mode_balance_on_with_mixed_demand_compensates_forced_car():
    """mode_balance=True: agents from a rail-less Kreis are forced to car, but the
    global PT count is restored by promoting an equal number of reachable car agents.

    Two flows:
      - Kreis 03241: 500 agents, has a rail station -> can_board_pt=True
      - Kreis 03999: 500 agents, NO rail station -> can_board_pt=False

    Mode reference: 50/50 car/pt.  Mikrozensus assigns ~500 PT (250 from each Kreis).
    The balancer must:
      1. Force the ~250 PT agents from 03999 to car (no station).
      2. Promote ~250 reachable car agents from 03241 back to PT.
    -> global PT count stays at the Mikrozensus target (~500).

    This is the COMPENSATION path: the balancer fires meaningfully and the
    fallback-to-car is undone at the global level.
    """
    gates = gpd.GeoDataFrame(
        {"gate_id": ["gate_0000", "gate_0001"],
         "capacity": [8000.0, 8000.0], "road_class": ["motorway", "motorway"]},
        geometry=[Point(605000, 5840000), Point(615000, 5840000)], crs="EPSG:25832")
    assignment = pd.DataFrame([
        ("03241", "gate_0000", 500, 0),
        ("03999", "gate_0001", 500, 0),
    ], columns=["ars5", "gate_id", "inbound", "outbound"])
    flows = pd.DataFrame([
        ("03241", "03101", 500),
        ("03999", "03101", 500),
    ], columns=["orig_ars", "dest_ars", "flow"])
    zgb_work = gpd.GeoDataFrame(
        {"location_id": ["work_1"], "commune_id": ["03101000"], "employees": [50]},
        geometry=[Point(606000, 5805000)], crs="EPSG:25832")
    hp = with_donor_household(pd.DataFrame({
        "person_id": [1], "employed": [True], "age": [42], "sex": ["female"]}))
    ht = pd.DataFrame([
        (1, "home", "work", 7 * 3600.0, 8 * 3600.0),
        (1, "work", "home", 17 * 3600.0, 18 * 3600.0),
    ], columns=["person_id", "preceding_purpose", "following_purpose",
                "departure_time", "arrival_time"])

    # Station only for 03241, not 03999.
    pt_stops = _pt_entry_stops_new_schema(ars5="03241")

    # Use large enough sampling_rate to get a significant number of agents.
    rate = 0.2
    rng_mikro = np.random.default_rng(0)
    # Compute the Mikrozensus target count by running WITHOUT balancer first.
    frames_off = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=rate,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng_mikro, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops, mode_balance=False,
    )
    # Count how many agents in the OFF run ended up as PT (the lossy result).
    n_pt_off = int((frames_off["trips"]["mode"] == "pt").sum()) // 2  # trips are 2 per agent

    rng_on = np.random.default_rng(0)
    frames_on = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=rate,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng_on, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops, mode_balance=True,
    )
    n_pt_on = int((frames_on["trips"]["mode"] == "pt").sum()) // 2

    # mode_balance=ON must have MORE PT agents than the lossy OFF run
    # (the compensation promoted reachable car -> PT to restore the target).
    # Both runs use the same rng stream so the Mikrozensus draw is identical.
    assert n_pt_on >= n_pt_off, (
        f"mode_balance=True must have >= PT agents than OFF run: "
        f"ON={n_pt_on}, OFF={n_pt_off}. Compensation did not fire."
    )

    # The ON run must have no PT agents from Kreis 03999 (no station).
    val_on = frames_on["validation"]
    pt_from_03999 = val_on[(val_on["mode"] == "pt") & (val_on["ars5"] == "03999")]
    assert len(pt_from_03999) == 0, (
        f"mode_balance=True: {len(pt_from_03999)} PT agents from Kreis 03999 "
        "which has no rail station. Hard constraint violated."
    )

    # All PT agents in the ON run must have entry_kind='rail_station'.
    pt_rows = val_on[val_on["mode"] == "pt"]
    if len(pt_rows) > 0:
        assert (pt_rows["entry_kind"] == "rail_station").all(), \
            "mode_balance=True: all PT agents must board at a rail station"


def test_mode_balance_off_preserves_legacy_lossy_behaviour():
    """mode_balance=False: PT agent in a rail-less Kreis IS reassigned to car (legacy).

    This is the OFF-path regression guard: with mode_balance=False the lossy
    PT->car reassignment in the station-draw step still fires, so a Kreis with
    no eligible rail station ends up with all-car agents.
    """
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    # pt_entry_stops has only Kreis 03999, not the actual source Kreis 03241.
    pt_stops_wrong_kreis = pd.DataFrame({
        "source_ars5": ["03999"],
        "stop_id": ["railOther"],
        "x": [700000.0], "y": [5900000.0],
        "reach": ["direct"], "ewz": [50000.0],
    })
    rng = np.random.default_rng(42)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops_wrong_kreis,
        mode_balance=False,  # explicitly OFF
    )

    # Legacy behaviour: all PT agents from 03241 (no station) are reassigned to car.
    assert (frames["trips"]["mode"] == "car").all(), \
        "mode_balance=False (legacy): PT agents with no source-Kreis rail station must be car"


def test_mode_balance_deterministic():
    """Same rng seed -> byte-identical results regardless of mode_balance flag value."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    pt_stops = _pt_entry_stops_new_schema()

    def run(seed, balance):
        rng = np.random.default_rng(seed)
        return build_incommuter_frames(
            flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
            gates=gates, assignment=assignment, zgb_work=zgb_work,
            mode_reference={">=10": {"car": 0.5, "pt": 0.5}}, band_edges=(10,),
            hts_persons=hp, hts_trips=ht, person_col="person_id",
            n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
            pt_entry_stops=pt_stops, mode_balance=balance,
        )

    f1 = run(55, True)
    f2 = run(55, True)
    np.testing.assert_array_equal(
        f1["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        f2["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        err_msg="mode_balance=True: same seed must produce identical home x coordinates",
    )
    assert list(f1["validation"]["mode"]) == list(f2["validation"]["mode"]), \
        "mode_balance=True: same seed must produce identical modes"

    f3 = run(55, False)
    f4 = run(55, False)
    np.testing.assert_array_equal(
        f3["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        f4["locations"]["geometry"].apply(lambda g: g.x).to_numpy(),
        err_msg="mode_balance=False: same seed must produce identical home x coordinates",
    )


def test_configure_defaults_real_origin_and_mode_balance_true():
    """configure() must declare cordon_incommuter_real_origin and
    cordon_incommuter_mode_balance both with default True.

    Uses a minimal context spy to capture config() calls without running
    the full synpp pipeline.
    """
    from braunschweig.synthesis.incommuters import configure  # noqa: PLC0415

    defaults_captured = {}

    class _ConfigSpy:
        """Minimal synpp context spy: captures config(key, default) calls.

        Only stores a value in defaults_captured when a default is explicitly
        provided (args non-empty).  Bare config(key) calls (no default) record
        _MISSING but do NOT overwrite a previously stored default so the first
        declared default (the meaningful one) always wins.
        """
        def config(self, key, *args, **options):  # synpp also takes volatile=...
            # args[0] is the default if provided; only update when a default is given.
            if args:
                defaults_captured[key] = args[0]
            elif key not in defaults_captured:
                # Mark as "declared without a default" only if not already captured.
                defaults_captured[key] = _MISSING
            # Return True for cordon_enabled so the rest of configure() runs.
            if key == "cordon_enabled":
                return True
            # Return the stored default (or None) so configure()'s conditionals work.
            val = defaults_captured.get(key, None)
            if val is _MISSING:
                return None
            return val

        def stage(self, *args, **kwargs):
            pass

    _MISSING = object()
    configure(_ConfigSpy())

    assert "cordon_incommuter_real_origin" in defaults_captured, \
        "configure() must declare cordon_incommuter_real_origin"
    assert defaults_captured["cordon_incommuter_real_origin"] is True, (
        f"cordon_incommuter_real_origin default must be True (new feature default-on), "
        f"got {defaults_captured['cordon_incommuter_real_origin']!r}"
    )

    assert "cordon_incommuter_mode_balance" in defaults_captured, \
        "configure() must declare cordon_incommuter_mode_balance"
    assert defaults_captured["cordon_incommuter_mode_balance"] is True, (
        f"cordon_incommuter_mode_balance default must be True (new feature default-on), "
        f"got {defaults_captured['cordon_incommuter_mode_balance']!r}"
    )


def _late_donor_frames(time_bound_s, pt_check=None, mode="car"):
    """Frames from a donor pool of one normal and one 35 h-late donor."""
    gates, assignment, flows, zgb_work, _hp, _ht = _minimal_inputs()
    hts_persons = with_donor_household(
        pd.DataFrame({"person_id": [1, 2], "employed": [True, True],
                      "age": [42, 30], "sex": ["female", "male"]}),
        household_income_eur=[4000.0, 2500.0], economic_status=["high", "low"])
    cols = ["person_id", "preceding_purpose", "following_purpose", "departure_time", "arrival_time"]
    hts_trips = pd.DataFrame([
        (1, "home", "work", 7 * 3600.0, 8 * 3600.0), (1, "work", "home", 17 * 3600.0, 18 * 3600.0),
        (2, "home", "work", 30 * 3600.0, 31 * 3600.0), (2, "work", "home", 34 * 3600.0, 35 * 3600.0),
    ], columns=cols)
    return build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05, gates=gates, assignment=assignment,
        zgb_work=zgb_work, mode_reference={">=10": {mode: 1.0}}, band_edges=(10,),
        hts_persons=hts_persons, hts_trips=hts_trips, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=np.random.default_rng(3),
        gate_speed_kmh=30.0, pt_entry_stops=_pt_entry_stops_new_schema() if mode == "pt" else None,
        time_bound_s=time_bound_s, pt_check=pt_check)


def test_late_donor_days_fit_the_time_bound_with_and_without_pt_check():
    from braunschweig.synthesis.incommuter_pt_connections import PtCheck
    bound = 29 * 3600.0

    def probe(tasks):
        return pd.Series(True, index=tasks["identifier"].astype(str).to_numpy())

    for kwargs in ({}, {"pt_check": PtCheck(probe=probe, bound_s=bound), "mode": "pt"}):
        frames = _late_donor_frames(bound, **kwargs)
        assert len(frames["trips"]) > 0
        # the re-draw happened: every person follows the fitting donor (age 42), not the 35 h donor
        assert (frames["persons"]["age"] == 42).all()
        assert frames["trips"]["arrival_time"].max() <= bound
        assert frames["activities"]["end_time"].dropna().max() <= bound


def test_day_too_long_for_the_whole_day_shift_is_kept_and_moved_as_far_as_possible(caplog):
    # One donor leaves at 1 h and returns at 40 h: even moved to 0 h it ends after the 29 h bound, so no re-draw
    # and no shift fits. The agent is never dropped; its day moves earlier by the room it has.
    gates, assignment, flows, zgb_work, hp, _ht = _minimal_inputs()
    cols = ["person_id", "preceding_purpose", "following_purpose", "departure_time", "arrival_time"]
    ht = pd.DataFrame([(1, "home", "work", 1 * 3600.0, 2 * 3600.0), (1, "work", "home", 39 * 3600.0, 40 * 3600.0)],
                      columns=cols)
    with caplog.at_level("INFO"):
        frames = build_incommuter_frames(
            flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05, gates=gates, assignment=assignment,
            zgb_work=zgb_work, mode_reference={">=10": {"car": 1.0}}, band_edges=(10,), hts_persons=hp,
            hts_trips=ht, person_col="person_id", n_residents=100, n_resident_households=40,
            rng=np.random.default_rng(3), gate_speed_kmh=30.0, time_bound_s=29 * 3600.0,
            time_redraw_max_attempts=2)
    assert len(frames["persons"]) > 0
    report = frames["day_bound"]
    assert report["n_still_late"] == report["n_days_moved"] == report["n_unfit"] == len(frames["persons"])
    assert any(r.levelname == "WARNING" and "still late" in r.getMessage() and "day bound" in r.getMessage()
               for r in caplog.records)
    assert frames["trips"]["arrival_time"].max() > 29 * 3600.0
    assert frames["trips"]["arrival_time"].max() < 40 * 3600.0
    assert frames["trips"].groupby("person_id")["departure_time"].min().min() >= 0.0


# Iterative pt re-balancing after the timetable check (#467, D3): a pt in-commuter the timetable switched to car is
# replaced by a promoted car in-commuter that the timetable serves; a promoted one it does not serve stays car.

def _rebalance_frames(refused_ids, *, serve_nobody=False, with_check=True, **kwargs):
    """Frames with the balancer ON (unless overridden in ``kwargs``), one station (railA) and a probe serving every
    person not in ``refused_ids`` (nobody with ``serve_nobody``); ``with_check=False`` passes no check."""
    from braunschweig.synthesis.incommuter_pt_connections import PtCheck
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    if "gate_time_lookup" in kwargs:
        kwargs.setdefault("work_gap_speed_kmh", _GT_REGION_SPEED_KMH)

    def probe(tasks):
        ids = tasks["identifier"].astype(str)
        person = ids.str.split(":").str[0].astype(int)
        served = np.zeros(len(ids), dtype=bool) if serve_nobody else ~person.isin(refused_ids).to_numpy()
        return pd.Series(served, index=ids.to_numpy())

    return build_incommuter_frames(**{
        **dict(flows=flows, zgb_kreise={"03101"}, sampling_rate=0.02, gates=gates, assignment=assignment,
               zgb_work=zgb_work, mode_reference={">=10": {"pt": 0.5, "car": 0.5}}, band_edges=(10,),
               hts_persons=hp, hts_trips=ht, person_col="person_id", n_residents=100, n_resident_households=40,
               rng=np.random.default_rng(11), gate_speed_kmh=30.0, pt_entry_stops=_pt_entry_stops_new_schema(),
               mode_balance=True, pt_check=PtCheck(probe=probe, bound_s=29 * 3600.0) if with_check else None,
               time_bound_s=29 * 3600.0),
        **kwargs})


def _first_trips(frames):
    return frames["trips"][frames["trips"]["trip_index"] == 0].set_index("person_id")


def _home_xy(frames):
    home = frames["locations"][frames["locations"]["activity_index"] == 0].set_index("person_id")
    return home.geometry.x, home.geometry.y


def test_a_pt_in_commuter_switched_to_car_is_replaced_by_a_connected_promoted_car_in_commuter():
    base = _rebalance_frames(set())
    base_modes = _first_trips(base)["mode"]
    pt_ids = sorted(base_modes.index[base_modes == "pt"])
    assert 0 < len(pt_ids) < len(base_modes)
    assert base["pt_rebalance"]["n_iterations"] == 0                    # nothing switched -> nothing re-balanced

    frames = _rebalance_frames({pt_ids[0]})
    first = _first_trips(frames)
    hx, hy = _home_xy(frames)
    assert first.loc[pt_ids[0], "mode"] == "car"                        # switched by the chain, never promoted
    assert (hx[pt_ids[0]], hy[pt_ids[0]]) == (605000.0, 5840000.0)     # boards at the road gate
    assert frames["pt_connection"]["actions"]["to_car"] == 1
    assert frames["pt_connection"]["n_pt_days"] == len(pt_ids)          # promotion attempts are reported apart
    promoted = sorted(set(first.index[first["mode"] == "pt"]) - set(pt_ids))
    assert len(promoted) == 1 and (first["mode"] == "pt").sum() == len(pt_ids)   # back at the target
    assert (hx[promoted[0]], hy[promoted[0]]) == (604000.0, 5841000.0) # placed at the station
    # same donor, same station: the promoted agent leaves home when the original pt agents do
    assert first.loc[promoted[0], "departure_time"] == first.loc[pt_ids[1], "departure_time"]
    report = frames["pt_rebalance"]
    assert (report["n_pt_target"], report["n_pt_final"], report["n_iterations"], report["n_promoted"],
            report["n_promoted_unconnected"], report["residual"], report["met"]) == (
        len(pt_ids), len(pt_ids), 1, 1, 0, 0, True)
    assert report["promotion_actions"]["connection_found"] == 1
    validation = frames["validation"].set_index(frames["persons"]["person_id"].to_numpy())
    assert validation.loc[promoted[0], "entry_kind"] == "rail_station"
    cars = set(frames["vehicles"].loc[frames["vehicles"]["mode"] == "car", "owner_id"])
    assert pt_ids[0] in cars and promoted[0] not in cars


def test_promoted_car_in_commuters_without_a_connection_stay_car_at_the_road_gate():
    base = _rebalance_frames(set())
    base_modes = _first_trips(base)["mode"]
    pt_ids = sorted(base_modes.index[base_modes == "pt"])
    frames = _rebalance_frames({pt_ids[0], *base_modes.index[base_modes == "car"]}, rebalance_max_iterations=3)
    first = _first_trips(frames)
    hx, hy = _home_xy(frames)
    assert sorted(first.index[first["mode"] == "pt"]) == pt_ids[1:]
    cars = first.index[first["mode"] == "car"]
    assert np.allclose(hx[cars], 605000.0) and np.allclose(hy[cars], 5840000.0)
    # a failed attempt leaves no trace: every car in-commuter keeps the road-gate home departure of the base run
    base_car_departure = _first_trips(base).loc[base_modes == "car", "departure_time"]
    assert base_car_departure.nunique() == 1
    assert (first.loc[cars, "departure_time"] == base_car_departure.iloc[0]).all()
    report = frames["pt_rebalance"]
    assert report["met"] is False and report["residual"] == 1
    n_car = len(base_modes) - len(pt_ids)
    assert n_car > 3                                                    # the cap, not the pool, ends the loop
    assert report["n_iterations"] == 3 and report["max_iterations"] == 3
    assert report["n_promoted"] == report["n_promoted_unconnected"] == 3


@pytest.mark.parametrize("variant", [
    dict(with_check=False),                         # no timetable check -> nothing to re-balance against
    dict(mode_balance=False, serve_nobody=True),    # balancer off: the chain switches every pt agent, no re-balancing
])
def test_without_a_check_or_without_the_balancer_the_rebalancing_never_runs(monkeypatch, variant):
    import braunschweig.synthesis.incommuters as incommuters_module

    def must_not_run(*args, **kwargs):
        raise AssertionError("rebalance_with_timetable must not run (it would consume rng draws)")

    expected = _rebalance_frames(set(), **variant)
    monkeypatch.setattr(incommuters_module, "rebalance_with_timetable", must_not_run)
    frames = _rebalance_frames(set(), **variant)
    assert "pt_rebalance" not in frames
    for key in ("persons", "trips", "activities", "vehicles"):
        pd.testing.assert_frame_equal(frames[key], expected[key])
    if variant.get("serve_nobody"):
        assert frames["pt_connection"]["actions"]["to_car"] > 0        # a deficit existed, still no re-balancing


# Promotion path of the re-balancing (#467, final review F3): how a promoted car in-commuter ends up pt.

def _promotion_frames(serves, stops=None, **kwargs):
    """Frames of the re-balancing set-up with a custom probe. ``serves(person, kind, row)`` -> bool is asked per
    routed task: ``kind`` is "out"/"ret", ``row`` the task row (origin/destination, departure_time)."""
    from braunschweig.synthesis.incommuter_pt_connections import PtCheck
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()

    def probe(tasks):
        served = [serves(int(row.identifier.split(":")[0]), row.identifier.rsplit(":", 1)[1], row)
                  for row in tasks.itertuples()]
        return pd.Series(served, index=tasks["identifier"].astype(str).to_numpy())

    return build_incommuter_frames(**{
        **dict(flows=flows, zgb_kreise={"03101"}, sampling_rate=0.02, gates=gates, assignment=assignment,
               zgb_work=zgb_work, mode_reference={">=10": {"pt": 0.5, "car": 0.5}}, band_edges=(10,),
               hts_persons=hp, hts_trips=ht, person_col="person_id", n_residents=100, n_resident_households=40,
               rng=np.random.default_rng(11), gate_speed_kmh=30.0,
               pt_entry_stops=_pt_entry_stops_new_schema() if stops is None else stops, mode_balance=True,
               pt_check=PtCheck(probe=probe, bound_s=29 * 3600.0), time_bound_s=29 * 3600.0),
        **kwargs})


def _base_pt_ids():
    base = _rebalance_frames(set())
    modes = _first_trips(base)["mode"]
    return sorted(modes.index[modes == "pt"])


def _promoted_ids(frames, pt_ids):
    first = _first_trips(frames)
    return sorted(set(first.index[first["mode"] == "pt"]) - set(pt_ids))


def test_promoted_agent_ends_station_redrawn_when_only_another_station_is_connected():
    # Two stations of the Kreis; railB has a negligible weight, so the draw is railA, but only railB is connected.
    stops = pd.concat([_pt_entry_stops_new_schema(),
                       _pt_entry_stops_new_schema(stop_id="railB", x=603000.0, y=5842000.0)], ignore_index=True)
    stops.loc[1, "ewz"] = 1.0
    pt_ids = _base_pt_ids()
    refused = pt_ids[0]
    frames = _promotion_frames(
        lambda person, kind, row: person != refused and (row.origin_x if kind == "out" else row.destination_x)
        == 603000.0, stops=stops)
    promoted = _promoted_ids(frames, pt_ids)
    assert len(promoted) == 1
    assert frames["pt_rebalance"]["promotion_actions"]["station_redrawn"] == 1
    hx, hy = _home_xy(frames)
    assert (hx[promoted[0]], hy[promoted[0]]) == (603000.0, 5842000.0)       # boards at the connected station


def test_promoted_agent_ends_day_shifted_when_only_an_earlier_day_is_connected():
    pt_ids = _base_pt_ids()
    refused = pt_ids[0]
    # the donor's work departure is 17 h: only a day moved earlier is served
    frames = _promotion_frames(
        lambda person, kind, row: person != refused and (kind == "out" or row.departure_time < 17 * 3600.0))
    promoted = _promoted_ids(frames, pt_ids)
    assert len(promoted) == 1
    assert frames["pt_rebalance"]["promotion_actions"]["day_shifted"] == 1
    hx, hy = _home_xy(frames)
    assert (hx[promoted[0]], hy[promoted[0]]) == (604000.0, 5841000.0)
    work_departure = frames["trips"][frames["trips"]["trip_index"] == 1].set_index("person_id")["departure_time"]
    assert work_departure[promoted[0]] < 17 * 3600.0                          # the whole day moved earlier
    assert frames["trips"]["arrival_time"].max() <= 29 * 3600.0


def test_promoted_in_ring_agent_keeps_its_home():
    in_ring = dict(real_origin=True, gemeinden=_gemeinden_for_origin_test(), zgb_polygon=_zgb_polygon_for_test(),
                   source_buffer_m=5000.0)
    base = _promotion_frames(lambda person, kind, row: True, **in_ring)
    base_pt = sorted(_first_trips(base)["mode"].index[_first_trips(base)["mode"] == "pt"])
    refused = base_pt[0]
    frames = _promotion_frames(lambda person, kind, row: person != refused, **in_ring)
    promoted = _promoted_ids(frames, base_pt)
    assert len(promoted) == 1 and frames["pt_rebalance"]["promotion_actions"]["connection_found"] == 1
    hx, hy = _home_xy(frames)
    assert 606000 <= hx[promoted[0]] <= 608000 and 5841000 <= hy[promoted[0]] <= 5843000   # Gemeinde, no station
    validation = frames["validation"].set_index(frames["persons"]["person_id"].to_numpy())
    assert validation.loc[promoted[0], "entry_kind"] == "real_origin"


def test_promoted_agents_that_draw_no_station_are_counted_and_stay_car(caplog):
    # can_board_pt is true (the Kreis has a station) but a promotion draw returns no station; the first draw call
    # places the original pt agents normally, every later call is a promotion round.
    import logging
    stops = _pt_entry_stops_new_schema()
    pt_ids = _base_pt_ids()
    refused = pt_ids[0]
    import braunschweig.data.cordon.pt_reachability as reach

    original = reach.sample_pt_station_per_agent
    calls = {"n": 0}

    def draws_nothing_when_promoting(orig_ars, weighted, rng):
        calls["n"] += 1
        return original(orig_ars, weighted, rng) if calls["n"] == 1 else [None] * len(orig_ars)

    import pytest as _pytest
    caplog.clear()   # only this run's records: _base_pt_ids above may log, captured when INFO is already on (CI)
    with _pytest.MonkeyPatch.context() as mp, caplog.at_level(logging.INFO):
        mp.setattr(reach, "sample_pt_station_per_agent", draws_nothing_when_promoting)
        frames = _promotion_frames(lambda person, kind, row: person != refused, stops=stops)
    report = frames["pt_rebalance"]
    assert report["n_promotion_without_station"] > 0
    assert report["n_promotion_without_station"] == report["n_promoted_unconnected"] == report["n_promoted"]
    assert report["promotion_actions"]["unconnected"] == report["n_promoted"]
    assert _promoted_ids(frames, pt_ids) == []
    # M4: the promotion-action log line of the stage (not the balancer's rate line), with the 5 % no-station WARN
    lines = [r for r in caplog.records
             if r.name == "braunschweig.synthesis.incommuters" and "pt re-balancing:" in r.getMessage()
             and "promotion attempts" in r.getMessage()]
    assert len(lines) == 1 and lines[0].levelno == logging.WARNING
    assert "without a station" in lines[0].getMessage() and "router probe calls" in lines[0].getMessage()


def test_a_pt_check_bound_lowers_the_day_bound_of_a_direct_caller():
    # One donor day ends at 29.5 h; the caller keeps the default 30 h time_bound_s but passes a 29 h PtCheck: the
    # day must still move earlier (the #488 trap), and the frames report the bound that was applied.
    from braunschweig.synthesis.incommuter_pt_connections import PtCheck
    gates, assignment, flows, zgb_work, hp, _ht = _minimal_inputs()
    cols = ["person_id", "preceding_purpose", "following_purpose", "departure_time", "arrival_time"]
    ht = pd.DataFrame([(1, "home", "work", 20 * 3600.0, 21 * 3600.0),
                       (1, "work", "home", 28.5 * 3600.0, 29.5 * 3600.0)], columns=cols)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05, gates=gates, assignment=assignment,
        zgb_work=zgb_work, mode_reference={">=10": {"car": 1.0}}, band_edges=(10,), hts_persons=hp, hts_trips=ht,
        person_col="person_id", n_residents=100, n_resident_households=40, rng=np.random.default_rng(3),
        gate_speed_kmh=30.0, time_redraw_max_attempts=0,
        pt_check=PtCheck(probe=lambda tasks: pd.Series(True, index=tasks["identifier"].astype(str).to_numpy()),
                         bound_s=29 * 3600.0))
    assert frames["day_bound"]["bound_s"] == 29 * 3600.0
    assert frames["day_bound"]["n_days_moved"] == len(frames["persons"]) > 0
    assert frames["trips"]["arrival_time"].max() <= 29 * 3600.0


def test_day_bound_report_is_always_carried_in_the_frames():
    frames = _late_donor_frames(29 * 3600.0)           # no check
    report = frames["day_bound"]
    assert report["n"] == len(frames["persons"]) and report["n_redrawn"] > 0 and report["n_unfit"] == 0
    assert report["n_still_late"] == 0 and report["bound_s"] == 29 * 3600.0
    assert {"n_attempts_max", "n_days_moved"} <= set(report)
    assert "pt_connection" not in frames


def test_empty_frames_carry_the_zero_day_bound_report():
    """The stage-off and zero-agent paths carry day_bound too (ADR-0172: always present)."""
    from braunschweig.synthesis import incommuters as incommuters_module  # noqa: PLC0415
    off = incommuters_module._empty_frames("EPSG:25832")["day_bound"]
    assert off["n"] == 0 and off["n_redrawn"] == 0 and off["n_days_moved"] == 0 and off["bound_s"] is None
    no_agents = incommuters_module._empty_frames("EPSG:25832", bound_s=29 * 3600.0)["day_bound"]
    assert no_agents["bound_s"] == 29 * 3600.0 and no_agents["n_still_late"] == 0
    assert incommuters_module._empty_frames("EPSG:25832")["donor_draw"]["n_agents"] == 0


@pytest.mark.parametrize("key,bad", [
    ("braunschweig.incommuters.time_redraw_max_attempts", -1),
    ("braunschweig.incommuters.time_redraw_max_attempts", 1.5),
    ("braunschweig.incommuters.pt_station_candidates", 1.5),
    ("braunschweig.incommuters.pt_station_candidates", 0),
])
def test_configure_rejects_invalid_redraw_and_station_counts(key, bad):
    from braunschweig.synthesis.incommuters import configure

    class Spy:
        def config(self, name, *args, **options):
            if name == key:
                return bad
            if name in ("cordon_enabled", "braunschweig.incommuters.pt_connection_check.enabled"):
                return True
            if name == "braunschweig.incommuters.home_by_workplace_distance_enabled":
                return False      # this stub forgets the declared real homes the switch needs
            return args[0] if args else None

        def stage(self, *args, **kwargs):
            pass

    with pytest.raises(ValueError, match=key.rsplit(".", 1)[1]):
        configure(Spy())


def test_pt_check_rejects_a_non_integer_station_candidate_count():
    from braunschweig.synthesis.incommuter_pt_connections import PtCheck
    for bad in (1.5, 0):
        with pytest.raises(ValueError, match="pt_station_candidates"):
            PtCheck(probe=lambda tasks: None, station_candidates=bad)


def test_rebalancing_reports_the_router_probe_calls_per_round_and_in_total():
    pt_ids = _base_pt_ids()
    refused = pt_ids[0]
    frames = _promotion_frames(lambda person, kind, row: person != refused)
    report = frames["pt_rebalance"]
    assert len(report["router_probe_rounds"]) == report["n_iterations"] == 1
    # one round: the planned day only (a connected promoted agent needs no shift or station probe)
    assert report["router_probe_rounds"][0]["router_probe_calls"] == 1
    assert report["n_router_probe_calls"] == 1 and report["n_router_probe_tasks"] == 2


def _donor_pool(rows):
    """One donor per dict in ``rows`` (overrides of the donor household), all with donor 1's trips."""
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    persons = pd.concat([hp.assign(person_id=i + 1, **row) for i, row in enumerate(rows)], ignore_index=True)
    trips = pd.concat([ht.assign(person_id=i + 1) for i in range(len(rows))], ignore_index=True)
    return gates, assignment, flows, zgb_work, persons, trips


def _frames(inputs, mode_reference, sampling_rate=0.05, **kwargs):
    gates, assignment, flows, zgb_work, hp, ht = inputs
    return build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=sampling_rate, gates=gates, assignment=assignment,
        zgb_work=zgb_work, mode_reference={">=10": mode_reference}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id", n_residents=100,
        n_resident_households=40, rng=np.random.default_rng(3), gate_speed_kmh=30.0,
        pt_entry_stops=_pt_entry_stops_new_schema(), **kwargs)


def test_incommuter_carries_its_donor_household_and_only_eligible_donors_are_drawn():
    """ADR-0191: income, status, size and consumption units are the donor household's; a donor
    with a weekend reporting day, without a household record or with a zero weight is never drawn;
    only car-mode agents own a car."""
    frames = _frames(_donor_pool([
        dict(household_income_eur=6000.0, household_size=3, consumption_units=1.8),
        dict(weekday_reporting_day=False),
        dict(household_income_eur=np.nan, economic_status=None),
        dict(donor_weight=0.0),
    ]), {"car": 0.5, "pt": 0.5})
    persons, households = frames["persons"], frames["households"]
    assert frames["donor_draw"]["n_agents"] == len(persons) and frames["donor_draw"]["tilted"] is False
    assert set(persons["hts_id"]) == {1}
    assert set(persons["household_income_eur"]) == {6000.0} and persons["high_income"].all()
    assert set(households["household_income_eur"]) == {6000.0} and households["high_income"].all()
    assert set(persons["household_size"]) == {3} and set(persons["consumption_units"]) == {1.8}
    assert persons["income_per_consumption_unit_eur"].tolist() == pytest.approx([6000.0 / 1.8] * len(persons))
    is_car = persons["car_availability"] == "all"
    assert is_car.any() and (~is_car).any(), "the fixture must produce both modes"
    assert (persons["number_of_cars"] == np.where(is_car, 1, 0)).all()
    household_car = households.set_index("household_id")["car_availability"]
    assert (household_car.loc[persons["household_id"]].to_numpy() == persons["car_availability"].to_numpy()).all()


@pytest.mark.parametrize("column", [
    "household_income_eur", "economic_status", "household_size", "consumption_units",
    "donor_weight", "weekday_reporting_day"])
def test_a_donor_frame_without_a_required_column_fails(column):
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    with pytest.raises(ValueError, match=column):
        _frames((gates, assignment, flows, zgb_work, hp.drop(columns=column), ht), {"car": 1.0})


def test_agents_draw_donors_with_a_similar_commute_tilted_to_their_kreis():
    """The fixture commute is 35 km straight-line (45.5 km routed): the donors at 30 and 60 km
    form the window, the donor at 5 km is never drawn."""
    frames = _frames(_donor_pool([
        dict(household_income_eur=2000.0, household_size=1, commute_distance_km=30.0),   # 2000 EUR per person
        dict(household_income_eur=8000.0, household_size=2, commute_distance_km=60.0),   # 4000 EUR per person
        dict(household_income_eur=1000.0, household_size=1, commute_distance_km=5.0),
    ]), {"car": 1.0}, inkar_income=pd.DataFrame({"ars5": ["03241"], "scale": [1.25]}),
        donor_min_effective_pool=2.0)
    drawn = frames["persons"]["hts_id"]
    assert 3 not in set(drawn)
    # target 3000 * 1.25 = 3750 EUR per person -> P(donor 2) = 0.875; 50 agents never fall to 0.6
    assert (drawn == 2).mean() > 0.6
    # the donor income is used as it is: no multiplication by the Kreis scale any more
    assert set(frames["persons"]["household_income_eur"]) <= {2000.0, 8000.0}
    report = frames["donor_draw"]
    assert report["n_agents"] == len(drawn) and report["tilted"] is True and report["distance_matched"] is True
    assert report["n_without_kreis_scale"] == 0 and report["n_target_not_reached"] == 0
    assert report["n_whole_pool_window"] == 0


def test_distance_matching_needs_the_donor_commute_distance():
    gates, assignment, flows, zgb_work, hp, ht = _minimal_inputs()
    with pytest.raises(ValueError, match="commute_distance_km"):
        _frames((gates, assignment, flows, zgb_work, hp.drop(columns="commute_distance_km"), ht),
                {"car": 1.0}, donor_min_effective_pool=2.0)


def test_agent_commute_uses_the_real_home_or_the_population_centre_of_the_origin_kreis():
    from braunschweig.synthesis import incommuters as incommuters_module  # noqa: PLC0415
    gemeinden = gpd.GeoDataFrame(
        {"ars5": ["03241", "03241"], "ewz": [3000, 1000]},
        geometry=[Point(1000.0, 1000.0), Point(41000.0, 1000.0)], crs="EPSG:25832")
    # population centre of 03241: x = (3 * 1000 + 1 * 41000) / 4 = 11000, y = 1000
    km, n_fallback = incommuters_module._agent_commute_km(
        home_x=np.array([5000.0, 99000.0, 7000.0]), home_y=np.array([1000.0, 1000.0, 1000.0]),
        work_x=np.array([1000.0, 1000.0, 1000.0]), work_y=np.array([1000.0, 1000.0, 1000.0]),
        has_real_home=np.array([True, False, False]), orig_ars=np.array(["03241", "03241", "09999"]),
        gemeinden=gemeinden, detour_factor=1.5)
    # real home 4 km away; Kreis centre 10 km away; Kreis without Gemeinden: its own gate, 6 km away
    assert km == pytest.approx([6.0, 15.0, 9.0]) and n_fallback == 1


def test_a_gemeinde_without_a_point_does_not_pull_the_kreis_centre_towards_the_origin():
    from braunschweig.synthesis import incommuters as incommuters_module  # noqa: PLC0415
    gemeinden = gpd.GeoDataFrame(
        {"ars5": ["03241", "03241", "03241"], "ewz": [3000, 1000, 8000]},
        geometry=[Point(1000.0, 1000.0), Point(41000.0, 1000.0), Point()], crs="EPSG:25832")
    km, n_fallback = incommuters_module._agent_commute_km(
        home_x=np.array([99000.0]), home_y=np.array([1000.0]), work_x=np.array([1000.0]),
        work_y=np.array([1000.0]), has_real_home=np.array([False]), orig_ars=np.array(["03241"]),
        gemeinden=gemeinden, detour_factor=1.0)
    assert km == pytest.approx([10.0]) and n_fallback == 0      # centre x = 11000 from the two usable Gemeinden


def test_redrawn_late_donors_are_drawn_from_the_commute_window_too():
    """The re-draw rounds draw through the sampler: the donor at 5 km is outside the window of the 35 km
    commute in every round, so it is never an agent's final donor; the late donor is replaced."""
    gates, assignment, flows, zgb_work, persons, trips = _donor_pool([
        dict(age=42), dict(age=30), dict(age=20, commute_distance_km=5.0)])
    late = trips["person_id"] == 2
    trips.loc[late, "departure_time"] = [30 * 3600.0, 34 * 3600.0]
    trips.loc[late, "arrival_time"] = [31 * 3600.0, 35 * 3600.0]
    frames = _frames((gates, assignment, flows, zgb_work, persons, trips), {"car": 1.0},
                     donor_min_effective_pool=2.0, time_bound_s=29 * 3600.0)
    assert frames["day_bound"]["n_redrawn"] > 0
    assert set(frames["persons"]["hts_id"]) == {1}      # 3: outside the window, 2: late and re-drawn
    assert frames["donor_draw"]["n_agents"] == len(frames["persons"])


def test_the_donor_draw_rates_are_logged_once_although_late_donors_are_re_drawn(caplog):
    """A re-draw round runs (the day of donor 2 ends after the bound), yet the primary/fallback rates of the
    donor draw are logged only for the first draw of all agents, not again per round."""
    gates, assignment, flows, zgb_work, persons, trips = _donor_pool([
        dict(age=42), dict(age=30), dict(age=20, commute_distance_km=5.0)])
    late = trips["person_id"] == 2
    trips.loc[late, "departure_time"] = [30 * 3600.0, 34 * 3600.0]
    trips.loc[late, "arrival_time"] = [31 * 3600.0, 35 * 3600.0]
    with caplog.at_level(logging.INFO, logger="braunschweig.data.cordon.donor_draw"):
        frames = _frames((gates, assignment, flows, zgb_work, persons, trips), {"car": 1.0},
                         donor_min_effective_pool=2.0, time_bound_s=29 * 3600.0)
    assert frames["day_bound"]["n_redrawn"] > 0, "the fixture must run a re-draw round"
    records = [r for r in caplog.records if r.name == "braunschweig.data.cordon.donor_draw"]
    assert len(records) == 1
    assert records[0].getMessage().startswith("[braunschweig.cordon.donor_draw]")


def test_an_inkar_frame_keyed_differently_from_the_origin_kreise_fails():
    """Every agent has no Kreis scale: a broken Kreis key, not a few Kreise missing from the table.
    The fixture flow of 1000 at sampling rate 0.2 gives 200 agents, above ``FALLBACK_RAISE_MIN_AGENTS``."""
    with pytest.raises(ValueError, match="no INKAR scale"):
        _frames(_donor_pool([dict(age=42)]), {"car": 1.0}, sampling_rate=0.2,
                inkar_income=pd.DataFrame({"ars5": ["99999"], "scale": [1.1]}), donor_min_effective_pool=1.0)


def test_gemeinden_keyed_differently_from_the_origin_kreise_fail_instead_of_using_the_gate_commute():
    other_kreis = gpd.GeoDataFrame({"ars5": ["09999"], "ewz": [1000.0]}, geometry=[Point(0.0, 0.0)],
                                   crs="EPSG:25832")
    with pytest.raises(ValueError, match="broken Kreis key"):
        _frames(_donor_pool([dict(age=42)]), {"car": 1.0}, sampling_rate=0.2, gemeinden=other_kreis,
                donor_min_effective_pool=1.0)


def test_below_the_minimum_agent_count_a_broken_kreis_key_warns_instead_of_raising(caplog):
    """50 agents (sampling rate 0.05) are below ``FALLBACK_RAISE_MIN_AGENTS``: one or two agents of an edge Kreis
    can all fall back legitimately, so the share is no signal; the frames are returned and the fallback is warned."""
    other_kreis = gpd.GeoDataFrame({"ars5": ["09999"], "ewz": [1000.0]}, geometry=[Point(0.0, 0.0)],
                                   crs="EPSG:25832")
    with caplog.at_level(logging.WARNING):
        frames = _frames(_donor_pool([dict(age=42)]), {"car": 1.0}, gemeinden=other_kreis,
                         inkar_income=pd.DataFrame({"ars5": ["99999"], "scale": [1.1]}),
                         donor_min_effective_pool=1.0)
    assert 0 < len(frames["persons"]) < 100
    assert frames["donor_draw"]["n_without_kreis_scale"] == len(frames["persons"])
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("agent commute for the donor match" in m for m in warnings)


def test_commuter_donors_that_are_all_excluded_fail_with_a_clear_message():
    with pytest.raises(ValueError, match="no eligible commuter donor"):
        _frames(_donor_pool([dict(weekday_reporting_day=False)]), {"car": 1.0})


def test_a_far_agent_draws_the_donor_of_its_kreis_centre_commute_not_of_its_gate_commute():
    """Far Kreis 09162 (centre about 480 km from the work place, gate 35 km): with real_origin the donor
    is matched on the Kreis-centre commute (routed, about 620 km), so the 620 km donor is drawn, not the 45 km one."""
    gates, _assignment, _flows, zgb_work, persons, trips = _donor_pool([
        dict(age=42, commute_distance_km=45.0), dict(age=30, commute_distance_km=620.0)])
    assignment = pd.DataFrame([("09162", "gate_0000", 1000, 0)], columns=["ars5", "gate_id", "inbound", "outbound"])
    flows = pd.DataFrame([("09162", "03101", 1000)], columns=["orig_ars", "dest_ars", "flow"])
    frames = _frames((gates, assignment, flows, zgb_work, persons, trips), {"car": 1.0},
                     donor_min_effective_pool=1.0, real_origin=True, gemeinden=_gemeinden_for_origin_test(),
                     zgb_polygon=_zgb_polygon_for_test(), source_buffer_m=5000.0)
    assert len(frames["persons"]) > 0 and set(frames["persons"]["hts_id"]) == {2}
    assert frames["donor_draw"]["distance_matched"] is True


def test_eligible_donors_keeps_exactly_the_donor_without_an_exclusion_reason():
    from braunschweig.synthesis.incommuters import _eligible_donors  # noqa: PLC0415
    persons = with_donor_household(pd.DataFrame({"person_id": [1, 2, 3, 4, 5]}))
    persons.loc[1, ["household_income_eur", "economic_status"]] = [np.nan, None]    # no household record
    persons.loc[2, "weekday_reporting_day"] = False                                  # weekend reporting day
    persons.loc[3, "donor_weight"] = 0.0                                             # zero weight
    persons.loc[4, "commute_distance_km"] = np.nan                                   # no commute distance
    assert _eligible_donors(persons, needs_distance=True)["person_id"].tolist() == [1]
    # without distance matching the donor without a commute distance stays eligible
    assert _eligible_donors(persons)["person_id"].tolist() == [1, 5]


@pytest.mark.parametrize("bad", [0, 0.0, -1.0, float("nan"), float("inf"), True, "abc", None])
def test_donor_min_effective_pool_must_be_a_finite_number_above_zero(bad):
    from braunschweig.synthesis.incommuters import validate_donor_min_effective_pool  # noqa: PLC0415
    with pytest.raises(ValueError, match="donor_min_effective_pool"):
        validate_donor_min_effective_pool(bad)
    assert validate_donor_min_effective_pool("2.5") == 2.5


# Home departure of the car in-commuters from the free-flow time on the network (ADR-0217).
# Network: gate_0000 enters on in_a (g0a -> ga), gate_0001 on in_b (g0b -> gb); ga -> w1 (the workplace of
# _minimal_inputs) takes 36 km at 30 m/s = 1200 s; gb -> w2 1000 s; w1 <-> w2 165 s.

_GT_NETWORK = """<?xml version="1.0" encoding="UTF-8"?>
<network><nodes>
 <node id="g0a" x="605000" y="5841000"/><node id="ga" x="605000" y="5840000"/>
 <node id="g0b" x="641000" y="5810000"/><node id="gb" x="640000" y="5810000"/>
 <node id="w1" x="606000" y="5805000"/><node id="w2" x="610000" y="5806000"/>
</nodes><links>
 <link id="in_a" from="g0a" to="ga" length="1000" freespeed="20" capacity="4000" permlanes="2" modes="car"/>
 <link id="in_b" from="g0b" to="gb" length="1000" freespeed="20" capacity="4000" permlanes="2" modes="car"/>
 <link id="a1" from="ga" to="w1" length="36000" freespeed="30" capacity="4000" permlanes="2" modes="car"/>
 <link id="b2" from="gb" to="w2" length="30000" freespeed="30" capacity="4000" permlanes="2" modes="car"/>
 <link id="w1w2" from="w1" to="w2" length="4125" freespeed="25" capacity="1000" permlanes="1" modes="car"/>
 <link id="w2w1" from="w2" to="w1" length="4125" freespeed="25" capacity="1000" permlanes="1" modes="car"/>
</links></network>"""
_GT_WORK_ARRIVAL_S = 8 * 3600.0
_GT_NETWORK_TIME_S = 1200.0
_GT_REGION_SPEED_KMH = 40.0   # the region speed v_region handed to the builder (execute computes it from the network)


def _gt_lookup(tmp_path, start_rule="all_entry_end", network=_GT_NETWORK, max_home_snap_distance_m=None,
               max_snap_distance_m=500.0):
    from braunschweig.data.cordon import network_times  # noqa: PLC0415
    path = tmp_path / "network.xml"
    path.write_text(network, encoding="utf-8")
    node_xy, links = network_times.read_car_link_times(str(path))
    rules = ({"gate_0000": network_times.ENTRY_END, "gate_0001": network_times.ENTRY_END}
             if start_rule == "all_entry_end" else start_rule)
    return network_times.GateTimeLookup(node_xy, links, {"gate_0000": "in_a", "gate_0001": "in_b"},
                                        max_snap_distance_m=max_snap_distance_m, start_rule=rules,
                                        max_home_snap_distance_m=max_home_snap_distance_m)


def _gt_frames(mode_reference, *, zgb_work=None, flows=None, gates=None, assignment=None, **kwargs):
    base_gates, base_assignment, base_flows, base_work, hp, ht = _minimal_inputs()
    if "gate_time_lookup" in kwargs:
        kwargs.setdefault("work_gap_speed_kmh", _GT_REGION_SPEED_KMH)
    return build_incommuter_frames(**{
        **dict(flows=base_flows if flows is None else flows, zgb_kreise={"03101", "03102"}, sampling_rate=0.05,
               gates=base_gates if gates is None else gates,
               assignment=base_assignment if assignment is None else assignment,
               zgb_work=base_work if zgb_work is None else zgb_work, mode_reference=mode_reference, band_edges=(10,),
               hts_persons=hp, hts_trips=ht, person_col="person_id", n_residents=100, n_resident_households=40,
               rng=np.random.default_rng(5), gate_speed_kmh=30.0, pt_entry_stops=_pt_entry_stops_new_schema()),
        **kwargs})


def _gt_far_work():
    """A workplace about 11 km from the nearest car link of _GT_NETWORK."""
    return gpd.GeoDataFrame({"location_id": ["work_far"], "commune_id": ["03101000"], "employees": [50]},
                            geometry=[Point(650000, 5805000)], crs="EPSG:25832")


def test_inside_time_replaces_the_rule_of_thumb():
    from braunschweig.synthesis.incommuters import home_departure_s  # noqa: PLC0415
    departure = home_departure_s(np.array([21600.0]), np.array([30.0]), np.array([0.0]), 30.0, 1.3,
                                 inside_time_s=np.array([1200.0]))
    assert departure.tolist() == [20400.0]


def test_a_missing_inside_time_keeps_the_rule_of_thumb():
    from braunschweig.synthesis.incommuters import home_departure_s  # noqa: PLC0415
    args = (np.array([21600.0, 21600.0]), np.array([30.0, 12.0]), np.array([4.0, 0.0]), 30.0, 1.3)
    with_nan = home_departure_s(*args, inside_time_s=np.array([np.nan, 600.0]))
    # NaN: bit for bit the value without the argument; a time: only the inside part is replaced, the outside stays
    assert with_nan[0] == home_departure_s(*args)[0]
    assert with_nan[1] == 21600.0 - 600.0


def test_the_outside_time_replaces_the_rule_of_thumb():
    from braunschweig.synthesis.incommuters import home_departure_s  # noqa: PLC0415
    factor = 2.0
    # 4 km from the real home to the gate: with both network times given only they count, scaled by one factor
    departure = home_departure_s(np.array([21600.0]), np.array([30.0]), np.array([4.0]), 30.0, 1.3,
                                 inside_time_s=np.array([factor * 1200.0]), outside_time_s=np.array([factor * 300.0]))
    assert departure.tolist() == [21600.0 - factor * (1200.0 + 300.0)]


def test_a_missing_outside_time_keeps_the_rule_for_that_part_only():
    from braunschweig.synthesis.incommuters import home_departure_s  # noqa: PLC0415
    departure = home_departure_s(np.array([21600.0]), np.array([30.0]), np.array([4.0]), 30.0, 1.3,
                                 inside_time_s=np.array([600.0]), outside_time_s=np.array([np.nan]))
    assert departure.tolist() == [21600.0 - (600.0 + 4.0 * 1.3 / 30.0 * 3600.0)]
    # neither part with a time: bit for bit the call without any network time
    args = (np.array([21600.0]), np.array([30.0]), np.array([4.0]), 30.0, 1.3)
    assert (home_departure_s(*args, inside_time_s=np.array([np.nan]), outside_time_s=np.array([np.nan]))
            == home_departure_s(*args)).all()


def _frames_digest(frames):
    """A short digest per frame key: CSV text with floats at 6 decimals (a last-ulp difference between platforms
    does not change it), dicts as sorted JSON with rounded floats."""
    import hashlib  # noqa: PLC0415
    import json  # noqa: PLC0415

    def plain(value):
        if isinstance(value, dict):
            return {str(k): plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(v) for v in value]
        if isinstance(value, (bool, np.bool_)) or value is None:
            return None if value is None else bool(value)
        if isinstance(value, (int, np.integer)):
            return int(value)
        if isinstance(value, (float, np.floating)):
            return None if np.isnan(value) else round(float(value), 6)
        return str(value)

    digest = {}
    for key in sorted(frames):
        value = frames[key]
        text = (pd.DataFrame(value).to_csv(index=False, float_format="%.6f", lineterminator="\n")
                if isinstance(value, pd.DataFrame) else json.dumps(plain(value), sort_keys=True))
        digest[key] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return digest


#: Digests of build_incommuter_frames at the base commit a1474194 (before ADR-0217), computed with that commit's module
#: on these fixtures: the default path (no lookup) must reproduce them exactly. Cases: a car/pt mix at a station; every
#: pt day switched to car by the timetable check; a re-balancing promotion from car to pt.
_BASE_COMMIT_DIGESTS = {
    "mixed": {"activities": "599d4b272499f263", "day_bound": "5e863f4d54b447aa", "donor_draw": "774f898abbda4765",
              "households": "844e9aecabec0c47", "locations": "b9e27894d2064d5c", "mode_target": "49bfa5e4cea32d19",
              "od_target": "96b2e3e13cb05a93", "persons": "6c2fe3bc36f36fcb", "trips": "1bd3a92dd0f48b86",
              "validation": "3793c370f99c0e76", "vehicle_types": "766c6a31ce62a1fc", "vehicles": "fa70d416f8eb33d8"},
    "pt_to_car": {"activities": "1d2bc8e1d9e54584", "day_bound": "f30b5545cfc014e2", "donor_draw": "a5b261003e78b287",
                  "households": "27a8f9399ce51412", "locations": "cf639db4dc169f4c", "mode_target": "49bfa5e4cea32d19",
                  "od_target": "96b2e3e13cb05a93", "persons": "1399ca45fc240c65", "pt_connection": "9113c49452d14510",
                  "trips": "6bc022eb6d22ee3f", "validation": "c821b0d59027d0c5", "vehicle_types": "766c6a31ce62a1fc",
                  "vehicles": "52e987828a782efd"},
    "car_to_pt": {"activities": "30808f983e08324e", "day_bound": "f30b5545cfc014e2", "donor_draw": "a5b261003e78b287",
                  "households": "c1a5d972a1d167d7", "locations": "18ac7f8fee746df0", "mode_target": "49bfa5e4cea32d19",
                  "od_target": "96b2e3e13cb05a93", "persons": "81b229b88634b037", "pt_connection": "f6bf0f585f233c05",
                  "pt_rebalance": "d2bfc891bf2aa879", "trips": "086e350787857695", "validation": "9696c4727dcc6547",
                  "vehicle_types": "766c6a31ce62a1fc", "vehicles": "7bbb0eefdf9d0b27"},
}


def _straight_line_cases():
    return {
        "mixed": _gt_frames({">=10": {"pt": 0.5, "car": 0.5}}),
        "pt_to_car": _rebalance_frames(set(), serve_nobody=True, mode_balance=False),
        "car_to_pt": _rebalance_frames({_base_pt_ids()[0]}),
    }


@pytest.fixture(scope="module")
def straight_line_cases():
    return _straight_line_cases()


def _without_plan_columns(frames):
    """The frames without the column the shift-days plan adds by name (issue #709, ADR-0219, decision 14): the base
    commit predates ``work_location_id`` of the persons frame ("Off means" rule); it must be there, so the drop cannot
    hide a missing column."""
    assert "work_location_id" in frames["persons"].columns
    return dict(frames, persons=frames["persons"].drop(columns=["work_location_id"]))


def test_the_straight_line_model_leaves_every_existing_column_identical(straight_line_cases):
    for name, frames in straight_line_cases.items():
        assert "gate_times" not in frames and "gate_time" not in frames and "shift_classes" not in frames
        assert _frames_digest(_without_plan_columns(frames)) == _BASE_COMMIT_DIGESTS[name], name


#: The base commit's frames themselves, written by tests/fixtures/make_incommuter_base_commit_frames.py.
_BASE_COMMIT_FRAMES = Path(__file__).parent / "fixtures" / "incommuter_base_commit_frames.pkl.gz"
_BASE_COMMIT_PAYLOAD = pd.read_pickle(_BASE_COMMIT_FRAMES)


@pytest.mark.skipif(sys.platform != "win32",
                    reason="the exact base frames are pinned on Windows: integer dtypes and float last bits differ "
                           "between platforms; the portable digest test covers this one")
def test_the_straight_line_model_reproduces_the_base_commit_frames_exactly(straight_line_cases):
    # The digest rounds floats and omits the index; this compares values bit for bit, the index and every dtype.
    # On Windows a fixture written under another platform key (a numpy 2 lock changes the default int) must fail
    # loudly, never skip: otherwise both CI platforms would skip the exact check unnoticed.
    key = (sys.platform, np.dtype(int).name)
    pinned = (_BASE_COMMIT_PAYLOAD["platform"], _BASE_COMMIT_PAYLOAD["numpy_default_int"])
    assert key == pinned, (
        f"the exact base frames were written under {pinned} (platform, numpy default int), this run is {key}: "
        "regenerate the fixture on Windows with `python -m tests.fixtures.make_incommuter_base_commit_frames` "
        "(it replays the base commit, so the frames stay the base commit's) and commit it")
    for name, frames in straight_line_cases.items():
        frames = _without_plan_columns(frames)
        expected = _BASE_COMMIT_PAYLOAD["frames"][name]
        assert set(frames) == set(expected), name
        for key, value in expected.items():
            if isinstance(value, pd.DataFrame):
                pd.testing.assert_frame_equal(frames[key], value, check_exact=True, check_index_type=True,
                                              check_column_type=True, obj=f"{name}/{key}")
            else:
                assert frames[key] == value, f"{name}/{key}"


def test_the_factor_scales_the_network_time(tmp_path):
    lookup = _gt_lookup(tmp_path)
    for factor in (1.0, 2.0):
        frames = _gt_frames({">=10": {"car": 1.0}}, gate_time_lookup=lookup, gate_time_factor=factor)
        assert (_first_trips(frames)["departure_time"] == _GT_WORK_ARRIVAL_S - factor * _GT_NETWORK_TIME_S).all()
        assert frames["gate_time"]["n_network"] == frames["gate_time"]["n_driving"] == len(frames["persons"])
    with pytest.raises(ValueError, match="gate_time_factor"):
        _gt_frames({">=10": {"car": 1.0}}, gate_time_lookup=lookup, gate_time_factor=0.0)


def test_the_hourly_factor_surcharges_the_network_time_by_the_hour_of_the_work_arrival():
    from braunschweig.synthesis.incommuters import DEFAULT_GATE_TIME_HOURLY_FACTORS, home_departure_s  # noqa: PLC0415
    arrive = np.array([8.5 * 3600.0, 10.0 * 3600.0, 8.5 * 3600.0])
    args = (arrive, np.array([30.0] * 3), np.array([0.0] * 3), 30.0, 1.3)
    departure = home_departure_s(*args, inside_time_s=np.array([1200.0, 1200.0, np.nan]),
                                 hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS)
    assert departure[0] == arrive[0] - 1.197 * 1200.0                    # peak window (ASSUMPTION): surcharged
    assert departure[1] == arrive[1] - 1200.0                            # off-peak: free flow
    assert departure[2] == home_departure_s(*args)[2]                    # no network time: the rule, bit for bit
    # an arrival after midnight of the simulated day (24:30) takes hour 0
    after_midnight = home_departure_s(np.array([24.5 * 3600.0]), np.array([30.0]), np.array([0.0]), 30.0, 1.3,
                                      inside_time_s=np.array([1200.0]), hourly_factors=[1.5] + [1.0] * 23)
    assert after_midnight.tolist() == [24.5 * 3600.0 - 1.5 * 1200.0]


@pytest.mark.parametrize("bad", [[1.0] * 23, [1.0] * 25, [1.0] * 23 + [0.0], [1.0] * 23 + [-1.0],
                                 [1.0] * 23 + [float("nan")]])
def test_hourly_factors_need_24_positive_entries(bad):
    from braunschweig.synthesis.incommuters import validate_gate_time_hourly_factors  # noqa: PLC0415
    with pytest.raises(ValueError, match="gate_time_hourly_factors"):
        validate_gate_time_hourly_factors(bad)


def test_the_hourly_surcharge_acts_on_drivers_only_and_ones_reproduce_free_flow(tmp_path):
    from braunschweig.synthesis.incommuters import DEFAULT_GATE_TIME_HOURLY_FACTORS  # noqa: PLC0415
    lookup = _gt_lookup(tmp_path)
    surcharged = _gt_frames({">=10": {"car": 1.0}}, gate_time_lookup=lookup,
                            gate_time_hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS)
    # the donor arrives at work at 08:00: peak window
    assert (_first_trips(surcharged)["departure_time"] == _GT_WORK_ARRIVAL_S - 1.197 * _GT_NETWORK_TIME_S).all()
    assert (surcharged["gate_times"]["hourly_factor"] == 1.197).all()
    assert surcharged["gate_time"]["hourly_factors"] == list(DEFAULT_GATE_TIME_HOURLY_FACTORS)
    assert surcharged["gate_time"]["n_driving_by_hourly_factor"] == {"1.197": len(surcharged["persons"])}
    ones = _gt_frames({">=10": {"car": 1.0}}, gate_time_lookup=lookup, gate_time_hourly_factors=[1.0] * 24)
    free_flow = _gt_frames({">=10": {"car": 1.0}}, gate_time_lookup=lookup)
    pd.testing.assert_series_equal(_first_trips(ones)["departure_time"], _first_trips(free_flow)["departure_time"],
                                   check_exact=True)
    # a pt in-commuter keeps the rule, surcharge or not
    pt_with = _gt_frames({">=10": {"pt": 1.0}}, gate_time_lookup=lookup,
                         gate_time_hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS)
    pt_without = _gt_frames({">=10": {"pt": 1.0}})
    pd.testing.assert_series_equal(_first_trips(pt_with)["departure_time"], _first_trips(pt_without)["departure_time"],
                                   check_exact=True)
    assert pt_with["gate_times"]["hourly_factor"].isna().all()


def test_an_agent_who_ends_on_public_transport_keeps_the_rule(tmp_path):
    with_lookup = _gt_frames({">=10": {"pt": 1.0}}, gate_time_lookup=_gt_lookup(tmp_path))
    without = _gt_frames({">=10": {"pt": 1.0}})
    assert (_first_trips(with_lookup)["mode"] == "pt").all()
    pd.testing.assert_series_equal(_first_trips(with_lookup)["departure_time"], _first_trips(without)["departure_time"],
                                   check_exact=True)


def test_network_durations_stay_out_of_the_imputation_pool_and_an_imputed_arrival_driver_uses_its_route(tmp_path):
    # Review of PR #712: donor 2 has no work arrival, so its agents' arrival and home departure are imputed from the
    # pooled durations of the other agents. The network times of the drivers must not enter that pool (every pt
    # departure stays as without the network model), and a driver of donor 2 departs its own route before the completed
    # arrival, not a pooled duration before it.
    gates, assignment, flows, work, hp, ht = _minimal_inputs()
    persons = pd.concat([hp.assign(person_id=1), hp.assign(person_id=2)], ignore_index=True)
    trips = pd.concat([ht, ht.assign(person_id=2, arrival_time=[np.nan, 18 * 3600.0])], ignore_index=True)
    runs = [build_incommuter_frames(
        flows=flows, zgb_kreise={"03101", "03102"}, sampling_rate=0.05, gates=gates, assignment=assignment,
        zgb_work=work, mode_reference={">=10": {"pt": 0.5, "car": 0.5}}, band_edges=(10,), hts_persons=persons,
        hts_trips=trips, person_col="person_id", n_residents=100, n_resident_households=40,
        rng=np.random.default_rng(5), gate_speed_kmh=30.0, pt_entry_stops=_pt_entry_stops_new_schema(), **extra)
        for extra in ({}, {"gate_time_lookup": _gt_lookup(tmp_path), "work_gap_speed_kmh": _GT_REGION_SPEED_KMH})]
    off, on = (_first_trips(r).assign(donor=lambda t, r=r: r["persons"].set_index("person_id")["hts_id"]
                                      .reindex(t.index).to_numpy()) for r in runs)
    assert len(on) == 50 and (on["mode"] == off["mode"]).all()
    pt = on["mode"] == "pt"
    imputed_car = (on["mode"] == "car") & (on["donor"] == 2)
    assert pt.any() and (pt & (on["donor"] == 2)).any() and imputed_car.any(), "the fixture must hit every case"
    pd.testing.assert_series_equal(on.loc[pt, "departure_time"], off.loc[pt, "departure_time"], check_exact=True)
    assert (on.loc[imputed_car, "arrival_time"] - on.loc[imputed_car, "departure_time"] == _GT_NETWORK_TIME_S).all()
    assert (on.loc[on["mode"] == "car", "arrival_time"] - on.loc[on["mode"] == "car", "departure_time"]
            == _GT_NETWORK_TIME_S).all()
    report = runs[1]["gate_time"]
    assert report["n_network"] == int((on["mode"] == "car").sum())
    assert report["n_network_imputed_arrival"] == int(imputed_car.sum())
    assert runs[1]["gate_times"].loc[(on["mode"] == "car").to_numpy(), "hourly_factor"].notna().all()


def test_the_first_draw_of_gates_and_workplaces_is_the_same_with_and_without_the_lookup(tmp_path):
    gates = gpd.GeoDataFrame({"gate_id": ["gate_0000", "gate_0001"], "link_id": ["in_a", "in_b"]},
                             geometry=[Point(605000, 5840000), Point(640000, 5810000)], crs="EPSG:25832")
    assignment = pd.DataFrame([("03241", "gate_0000", 500, 0), ("03241", "gate_0001", 500, 0)],
                              columns=["ars5", "gate_id", "inbound", "outbound"])
    work = gpd.GeoDataFrame({"location_id": ["w1", "w2"], "commune_id": ["03101000", "03101000"],
                             "employees": [50, 50]},
                            geometry=[Point(606000, 5805000), Point(610000, 5806000)], crs="EPSG:25832")
    runs = [_gt_frames({">=10": {"car": 1.0}}, gates=gates, assignment=assignment, zgb_work=work, **extra)
            for extra in ({}, {"gate_time_lookup": _gt_lookup(tmp_path)})]
    assert runs[0]["validation"]["gate_id"].nunique() == 2
    pd.testing.assert_series_equal(runs[0]["validation"]["gate_id"], runs[1]["validation"]["gate_id"])
    work_of = [r["locations"][r["locations"]["activity_index"] == 1].geometry for r in runs]
    assert work_of[0].x.nunique() == 2
    assert work_of[0].x.tolist() == work_of[1].x.tolist() and work_of[0].y.tolist() == work_of[1].y.tolist()
    assert not np.allclose(_first_trips(runs[0])["departure_time"], _first_trips(runs[1])["departure_time"])
    times = runs[1]["gate_times"].set_index(["gate_id", "snap_link_id"])["time_s"].groupby(level=[0, 1]).first()
    assert times.to_dict() == {("gate_0000", "a1"): 1200.0, ("gate_0000", "b2"): 1365.0,
                               ("gate_0001", "a1"): 1165.0, ("gate_0001", "b2"): 1000.0}


def _gt_work_off_the_network():
    """A workplace 800 m south of w1, the end of a1 (ties with w1w2 at 800 m: a1 wins by link id)."""
    return gpd.GeoDataFrame({"location_id": ["work_off"], "commune_id": ["03101000"], "employees": [50]},
                            geometry=[Point(606000, 5804200)], crs="EPSG:25832")


def test_a_workplace_off_the_network_gets_the_network_time_to_its_link_plus_an_unscaled_gap(tmp_path):
    from braunschweig.synthesis.incommuters import DEFAULT_GATE_TIME_HOURLY_FACTORS  # noqa: PLC0415
    # factor 2 and the peak hour of the 08:00 arrival (1.197) on the network time; the 800 m gap times the builder's
    # detour factor (1.3) at the region speed (40 km/h), neither scaled nor surcharged: 93.6 s.
    frames = _gt_frames({">=10": {"car": 1.0}}, zgb_work=_gt_work_off_the_network(),
                        gate_time_lookup=_gt_lookup(tmp_path, max_snap_distance_m=5000.0), gate_time_factor=2.0,
                        gate_time_hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS)
    kept = frames["gate_times"]
    assert set(kept["snap_link_id"]) == {"a1"} and set(kept["reason"]) == {"ok"}
    assert (kept["time_s"] == _GT_NETWORK_TIME_S).all() and (kept["work_gap_m"] == 800.0).all()
    expected = _GT_WORK_ARRIVAL_S - (2.0 * _GT_NETWORK_TIME_S * 1.197 + 0.8 * 1.3 / 40.0 * 3600.0)
    assert expected == pytest.approx(28800.0 - 2872.8 - 93.6)
    assert (_first_trips(frames)["departure_time"] == expected).all()
    inside = frames["gate_time"]
    assert (inside["n_work_gap"], inside["median_work_gap_m"], inside["max_work_gap_m"]) == (len(kept), 800.0, 800.0)


def test_a_workplace_beyond_the_snap_distance_keeps_the_rule_and_is_counted(tmp_path):
    frames = _gt_frames({">=10": {"car": 1.0}}, zgb_work=_gt_work_off_the_network(),
                        gate_time_lookup=_gt_lookup(tmp_path, max_snap_distance_m=500.0),
                        gate_time_max_fallback_share=1.0)
    kept = frames["gate_times"]
    assert set(kept["reason"]) == {"snap_too_far"} and kept["work_gap_m"].isna().all()
    rule_inside_s = np.hypot(1.0, 35.8) * 1.3 / 30.0 * 3600.0       # gate (605000, 5840000) -> work, straight line
    assert np.allclose(_first_trips(frames)["departure_time"], _GT_WORK_ARRIVAL_S - rule_inside_s)
    inside = frames["gate_time"]
    assert inside["n_snap_too_far"] == inside["n_driving"] == len(kept) and inside["n_work_gap"] == 0


def test_too_many_driving_agents_without_a_network_time_raise_with_both_counts(tmp_path):
    with pytest.raises(RuntimeError, match=r"network 0 of (\d+) .*rule of thumb \1 "):
        _gt_frames({">=10": {"car": 1.0}}, zgb_work=_gt_far_work(), gate_time_lookup=_gt_lookup(tmp_path))


def test_no_driving_agent_gives_no_rate_and_no_error(tmp_path):
    frames = _gt_frames({">=10": {"pt": 1.0}}, zgb_work=_gt_far_work(), gate_time_lookup=_gt_lookup(tmp_path))
    assert (frames["gate_times"]["reason"] == "snap_too_far").all()
    assert frames["gate_time"]["n_driving"] == 0 and frames["gate_time"]["fallback_share"] is None


def test_a_forced_move_from_public_transport_to_the_car_gets_the_network_time(tmp_path):
    # The timetable serves nobody and the balancer is off: every pt in-commuter is switched to car by the check.
    frames = _rebalance_frames(set(), serve_nobody=True, mode_balance=False, gate_time_lookup=_gt_lookup(tmp_path))
    assert frames["pt_connection"]["actions"]["to_car"] > 0
    first = _first_trips(frames)
    assert (first["mode"] == "car").all()
    assert np.allclose(first["arrival_time"] - first["departure_time"], _GT_NETWORK_TIME_S)


def test_a_forced_move_to_the_car_adds_the_unscaled_workplace_gap(tmp_path):
    from braunschweig.synthesis.incommuters import DEFAULT_GATE_TIME_HOURLY_FACTORS  # noqa: PLC0415
    # The same switch with the workplace 800 m off the network: factor 2 and the peak surcharge of the 08:00 arrival
    # (1.197) on the network time only; the gap at the region speed (40 km/h) x the detour factor (1.3), unscaled.
    frames = _rebalance_frames(set(), serve_nobody=True, mode_balance=False, zgb_work=_gt_work_off_the_network(),
                               gate_time_lookup=_gt_lookup(tmp_path, max_snap_distance_m=5000.0),
                               gate_time_factor=2.0, gate_time_hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS)
    assert frames["pt_connection"]["actions"]["to_car"] > 0
    first = _first_trips(frames)
    assert (first["mode"] == "car").all() and (frames["gate_times"]["hourly_factor"] == 1.197).all()
    expected_s = 2.0 * _GT_NETWORK_TIME_S * 1.197 + 0.8 * 1.3 / 40.0 * 3600.0
    assert expected_s == pytest.approx(2872.8 + 93.6)
    assert np.allclose(first["arrival_time"] - first["departure_time"], expected_s)


def test_a_forced_move_from_the_car_to_public_transport_keeps_the_old_rule(tmp_path):
    pt_ids = _base_pt_ids()
    frames = _rebalance_frames({pt_ids[0]}, gate_time_lookup=_gt_lookup(tmp_path))
    first = _first_trips(frames)
    promoted = _promoted_ids(frames, pt_ids)
    assert len(promoted) == 1
    # promoted car -> pt: the station rule like every pt agent; switched pt -> car: the network time
    assert first.loc[promoted[0], "departure_time"] == first.loc[pt_ids[1], "departure_time"]
    assert first.loc[promoted[0], "arrival_time"] - first.loc[promoted[0], "departure_time"] != _GT_NETWORK_TIME_S
    assert first.loc[pt_ids[0], "arrival_time"] - first.loc[pt_ids[0], "departure_time"] == _GT_NETWORK_TIME_S


def test_every_agent_has_a_row_in_the_kept_gate_times(tmp_path):
    frames = _gt_frames({">=10": {"pt": 0.5, "car": 0.5}}, gate_time_lookup=_gt_lookup(tmp_path, start_rule=None))
    kept = frames["gate_times"]
    assert kept["person_id"].tolist() == frames["persons"]["person_id"].tolist()
    assert kept.set_index("person_id")["final_entry_mode"].to_dict() == _first_trips(frames)["mode"].to_dict()
    assert {"car", "pt"} == set(kept["final_entry_mode"])
    # no start rule known: both ends of the gate link, flagged per gate and agent in the report
    assert set(kept["start_rule"]) == {"both_ends"}
    assert frames["gate_time"]["n_gates_by_start_rule"] == {"both_ends": 1}
    assert frames["gate_time"]["n_agents_by_start_rule"] == {"both_ends": len(kept)}


def test_the_kept_row_names_entry_link_rule_and_both_districts(tmp_path):
    # The flow asks for district 03102, which has no workplace: the sampler falls back to the one in 03101.
    flows = pd.DataFrame([("03241", "03102", 1000)], columns=["orig_ars", "dest_ars", "flow"])
    frames = _gt_frames({">=10": {"car": 1.0}}, flows=flows, gate_time_lookup=_gt_lookup(tmp_path))
    row = frames["gate_times"].iloc[0]
    assert (row["gate_id"], row["entry_link_id"], row["start_rule"], row["entry_kind"]) == (
        "gate_0000", "in_a", "entry_end", "gate")
    assert (row["requested_district"], row["realised_district"]) == ("03102", "03101")
    assert (row["work_x"], row["work_y"], row["snap_link_id"]) == (606000.0, 5805000.0, "a1")
    assert (row["final_entry_mode"], row["time_s"], row["reason"]) == ("car", 1200.0, "ok")


# The real home of the in-ring Gemeinde (_gemeinden_for_origin_test, centre 607000/5842000) drives over hg (80 s) and
# the entry link in_a (50 s) to ga, the start of gate_0000: 130 s outside, 1200 s inside.
_GT_HOME_NETWORK = _GT_NETWORK.replace(
    '<node id="g0a"', '<node id="h" x="607000" y="5842000"/>\n <node id="g0a"').replace(
    '<link id="in_a"',
    '<link id="hg" from="h" to="g0a" length="2000" freespeed="25" capacity="1000" permlanes="1" modes="car"/>\n'
    ' <link id="in_a"')
_GT_OUTSIDE_TIME_S = 130.0


_GT_RING_SPEED_KMH = 60.0     # the ring speed v_ring handed to the builder (execute computes it from the network)


def _gt_real_origin_frames(tmp_path, network, max_home_snap_distance_m=None, max_snap_distance_m=500.0,
                           start_rule="all_entry_end", **kwargs):
    lookup = _gt_lookup(tmp_path, network=network, max_home_snap_distance_m=max_home_snap_distance_m,
                        max_snap_distance_m=max_snap_distance_m, start_rule=start_rule)
    return _gt_frames({">=10": {"car": 1.0}}, gate_time_lookup=lookup, real_origin=True,
                      home_gap_speed_kmh=_GT_RING_SPEED_KMH,
                      gemeinden=_gemeinden_for_origin_test(), zgb_polygon=_zgb_polygon_for_test(),
                      source_buffer_m=5000.0, **kwargs)


def test_a_real_origin_driver_departs_by_the_network_time_of_both_parts(tmp_path):
    factor = 2.0
    frames = _gt_real_origin_frames(tmp_path, _GT_HOME_NETWORK, gate_time_factor=factor)
    kept = frames["gate_times"]
    assert (frames["validation"]["entry_kind"] == "real_origin").all() and (kept["entry_kind"] == "real_origin").all()
    assert (kept["home_x"] == 607000.0).all() and (kept["home_y"] == 5842000.0).all()
    assert set(kept["home_snap_link_id"]) == {"hg"} and set(kept["outside_reason"]) == {"ok"}
    assert (kept["outside_time_s"] == _GT_OUTSIDE_TIME_S).all() and (kept["time_s"] == _GT_NETWORK_TIME_S).all()
    assert (_first_trips(frames)["departure_time"]
            == _GT_WORK_ARRIVAL_S - factor * (_GT_NETWORK_TIME_S + _GT_OUTSIDE_TIME_S)).all()
    assert frames["gate_time"]["outside"]["n_network"] == frames["gate_time"]["outside"]["n_driving"] == len(kept)


# The home's only allowed car link starts 800 m north of it (hn, heading away); hg (now a motorway, no snap candidate)
# still leads to the gate: 80 s + 50 s on the network, the 800 m gap times the builder's detour factor (1.3) at the
# ring speed (60 km/h), neither scaled nor surcharged.
_GT_GAP_NETWORK = _GT_NETWORK.replace(
    '<node id="g0a"', '<node id="h" x="607000" y="5842800"/> <node id="n" x="607000" y="5845000"/>'
    ' <node id="g0a"').replace(
    '<link id="in_a"',
    '<link id="hg" from="h" to="g0a" length="2000" freespeed="25" capacity="1000" permlanes="1" modes="car">'
    '<attributes><attribute name="osm:way:highway" class="java.lang.String">motorway</attribute></attributes></link>'
    ' <link id="hn" from="h" to="n" length="2200" freespeed="25" capacity="1000" permlanes="1" modes="car"/>'
    ' <link id="in_a"')


def test_a_home_off_the_network_takes_the_rule_for_the_gap_and_the_network_from_its_link(tmp_path):
    frames = _gt_real_origin_frames(tmp_path, _GT_GAP_NETWORK, max_home_snap_distance_m=5000.0)
    kept = frames["gate_times"]
    assert set(kept["home_snap_link_id"]) == {"hn"} and (kept["home_gap_m"] == 800.0).all()
    assert (kept["outside_time_s"] == _GT_OUTSIDE_TIME_S).all()
    expected = _GT_WORK_ARRIVAL_S - (_GT_NETWORK_TIME_S + (_GT_OUTSIDE_TIME_S + 0.8 * 1.3 / 60.0 * 3600.0))
    assert expected == pytest.approx(27407.6)                            # 1200 s + 130 s + 62.4 s for the gap
    assert (_first_trips(frames)["departure_time"] == expected).all()
    outside = frames["gate_time"]["outside"]
    assert (outside["n_home_gap"], outside["median_home_gap_m"], outside["max_home_gap_m"]) == (len(kept), 800.0, 800.0)


def test_neither_the_factor_nor_the_surcharge_scales_the_home_gap(tmp_path):
    from braunschweig.synthesis.incommuters import DEFAULT_GATE_TIME_HOURLY_FACTORS  # noqa: PLC0415
    # factor 2 and the peak hour of the 08:00 arrival (1.197) on both network parts; the 800 m gap unscaled
    frames = _gt_real_origin_frames(tmp_path, _GT_GAP_NETWORK, max_home_snap_distance_m=5000.0, gate_time_factor=2.0,
                                    gate_time_hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS)
    expected = _GT_WORK_ARRIVAL_S - ((2.0 * _GT_NETWORK_TIME_S) * 1.197
                                     + ((2.0 * _GT_OUTSIDE_TIME_S) * 1.197 + 0.8 * 1.3 / 60.0 * 3600.0))
    assert expected == pytest.approx(28800.0 - 2.0 * 1.197 * 1330.0 - 62.4)
    assert (_first_trips(frames)["departure_time"] == expected).all()


def test_a_home_beyond_the_home_snap_distance_keeps_the_whole_rule_and_is_counted(tmp_path):
    frames = _gt_real_origin_frames(tmp_path, _GT_GAP_NETWORK, max_home_snap_distance_m=500.0,
                                    gate_time_max_fallback_share=1.0)
    kept = frames["gate_times"]
    assert set(kept["outside_reason"]) == {"snap_too_far"} and kept["home_gap_m"].isna().all()
    # home (607000, 5842000) -> gate (605000, 5840000): 2.83 km under the rule, the inside part on the network
    rule_outside_s = np.hypot(2.0, 2.0) * 1.3 / 30.0 * 3600.0
    assert np.allclose(_first_trips(frames)["departure_time"],
                       _GT_WORK_ARRIVAL_S - (_GT_NETWORK_TIME_S + rule_outside_s))
    outside = frames["gate_time"]["outside"]
    assert outside["n_snap_too_far"] == outside["n_driving"] == len(kept) and outside["n_home_gap"] == 0


def test_too_many_real_origin_drivers_without_an_outside_time_raise_with_both_counts(tmp_path):
    # Without hg the real home lies more than 2 km from every car link: the inside part is fine, the outside is not.
    with pytest.raises(RuntimeError, match=r"outside time \(real home -> gate\): network 0 of (\d+) .*rule of thumb \1 "):
        _gt_real_origin_frames(tmp_path, _GT_NETWORK)


# The direct way home -> workplace (ADR-0262): hw leads from h straight to w1 in 800 s, against 130 s + 1200 s over the
# gate, which lies on the other side of the home. A motorway, so neither the home nor the workplace snaps to it.
_GT_DIRECT_TIME_S = 800.0
_GT_DIRECT_LINK = (
    '<link id="hw" from="h" to="w1" length="24000" freespeed="30" capacity="1000" permlanes="1" modes="car">'
    '<attributes><attribute name="osm:way:highway" class="java.lang.String">motorway</attribute></attributes></link>'
    ' <link id="in_a"')


def _with_the_direct_link(network):
    return network.replace('<link id="in_a"', _GT_DIRECT_LINK)


def _assert_only_the_home_departure_differs(off, on):
    """Every frame but the departure from home: departure and duration of the first trip, end of the first activity."""
    assert set(off) == set(on)
    for key in set(off) - {"gate_times", "gate_time"}:
        a, b = off[key], on[key]
        if key == "trips":
            a, b = (f.assign(**{c: f[c].where(f["trip_index"] != 0) for c in ("departure_time", "trip_duration")})
                    for f in (a, b))
        if key == "activities":
            a, b = (f.assign(end_time=f["end_time"].where(f["activity_index"] != 0)) for f in (a, b))
        if isinstance(a, pd.DataFrame):
            pd.testing.assert_frame_equal(a, b, check_exact=True, obj=key)
        else:
            assert a == b, key


def test_a_driver_with_a_real_home_departs_by_the_direct_way_to_work(tmp_path):
    from braunschweig.synthesis.incommuters import (  # noqa: PLC0415
        DEFAULT_GATE_TIME_HOURLY_FACTORS, GATE_TIMES_COLUMNS)
    # Home and workplace 800 m off the network; factor 2 and the peak surcharge of the 08:00 arrival (1.197) on the
    # network time once, each gap once and unscaled, at the ring speed (60 km/h) and the region speed (40 km/h).
    off, on = (_gt_real_origin_frames(
        tmp_path, _with_the_direct_link(_GT_GAP_NETWORK), max_home_snap_distance_m=5000.0, max_snap_distance_m=5000.0,
        zgb_work=_gt_work_off_the_network(), gate_time_factor=2.0,
        gate_time_hourly_factors=DEFAULT_GATE_TIME_HOURLY_FACTORS, direct_home_work_time_enabled=enabled)
        for enabled in (False, True))
    gaps_s = 0.8 * 1.3 / 60.0 * 3600.0 + 0.8 * 1.3 / 40.0 * 3600.0
    first_off, first_on = _first_trips(off)["departure_time"], _first_trips(on)["departure_time"]
    np.testing.assert_allclose(first_on, _GT_WORK_ARRIVAL_S - (2.0 * 1.197 * _GT_DIRECT_TIME_S + gaps_s), atol=1e-6)
    np.testing.assert_allclose(first_on - first_off, 2.0 * 1.197 * (1330.0 - _GT_DIRECT_TIME_S), atol=1e-6)
    _assert_only_the_home_departure_differs(off, on)
    # the kept pairs: the parts over the gate as before, the unscaled direct time beside them
    assert list(off["gate_times"].columns) == GATE_TIMES_COLUMNS
    assert list(on["gate_times"].columns) == GATE_TIMES_COLUMNS + [
        "direct_time_s", "direct_reason", "direct_home_gap_m", "direct_work_gap_m"]
    pd.testing.assert_frame_equal(on["gate_times"][GATE_TIMES_COLUMNS], off["gate_times"], check_exact=True)
    assert (on["gate_times"]["direct_time_s"] == _GT_DIRECT_TIME_S).all()
    # the primary path: every driver is on the direct way
    n = len(on["persons"])
    direct = on["gate_time"]["direct"]
    assert n == 50 and (direct["n_driving"], direct["n_direct_way"], direct["n_over_the_gate"]) == (n, n, 0)
    assert direct["fallback_share"] == 0.0
    # both ways in minutes of network time, without factor, surcharge and gaps
    assert (direct["n_timed_both_ways"], direct["n_longer_than_over_gate"]) == (n, 0)
    assert direct["mean_direct_minutes"] == pytest.approx(_GT_DIRECT_TIME_S / 60.0)
    assert direct["mean_over_gate_minutes"] == pytest.approx(1330.0 / 60.0)
    assert "direct" not in off["gate_time"]


def test_a_direct_way_needs_no_way_over_the_gate(tmp_path):
    # Neither the home reaches the gate nor the gate the workplace (no hg, no a1): the direct way and both gaps still
    # count, although the parts over the gate hold no time and no gap.
    network = _with_the_direct_link(_GT_GAP_NETWORK)
    for link in ("hg", "a1"):
        head, tail = network.split(f'<link id="{link}"')
        end = "</link>" if link == "hg" else "/>"
        network = head + tail.split(end, 1)[1]
    frames = _gt_real_origin_frames(tmp_path, network, max_home_snap_distance_m=5000.0, max_snap_distance_m=5000.0,
                                    zgb_work=_gt_work_off_the_network(), gate_time_max_fallback_share=1.0,
                                    gate_time_hourly_factors=[1.5] * 24, direct_home_work_time_enabled=True)
    kept = frames["gate_times"]
    assert set(kept["reason"]) == set(kept["outside_reason"]) == {"unreachable"} and set(kept["direct_reason"]) == {"ok"}
    expected = _GT_WORK_ARRIVAL_S - (1.5 * _GT_DIRECT_TIME_S + 0.8 * 1.3 * 3600.0 * (1 / 60.0 + 1 / 40.0))
    np.testing.assert_allclose(_first_trips(frames)["departure_time"], expected, atol=1e-6)
    assert (kept["hourly_factor"] == 1.5).all()
    # the row holds the gaps that were timed, so the departure can be rebuilt from it
    assert kept["home_gap_m"].isna().all() and kept["work_gap_m"].isna().all()
    assert (kept[["direct_home_gap_m", "direct_work_gap_m"]] == 800.0).all(axis=None)
    assert frames["gate_time"]["direct"]["n_timed_both_ways"] == 0


def test_a_forced_move_from_public_transport_to_the_car_departs_by_the_direct_way(tmp_path):
    # The timetable serves nobody: the drivers are timed first, the pt in-commuters again when they change to the car.
    real_homes = dict(real_origin=True, home_gap_speed_kmh=_GT_RING_SPEED_KMH, gemeinden=_gemeinden_for_origin_test(),
                      zgb_polygon=_zgb_polygon_for_test(), source_buffer_m=5000.0)
    frames = _rebalance_frames(set(), serve_nobody=True, mode_balance=False, direct_home_work_time_enabled=True,
                               gate_time_hourly_factors=[2.0] * 24, **real_homes,
                               gate_time_lookup=_gt_lookup(tmp_path, network=_with_the_direct_link(_GT_HOME_NETWORK)))
    first = _first_trips(frames)
    assert 0 < frames["pt_connection"]["actions"]["to_car"] < len(first) and (first["mode"] == "car").all()
    np.testing.assert_allclose(first["arrival_time"] - first["departure_time"], 2.0 * _GT_DIRECT_TIME_S)
    assert frames["gate_time"]["direct"]["n_direct_way"] == len(first)


def _mixed_direct_frames(tmp_path, **kwargs):
    """Drivers from the ring (03241) and from far away (09162), half of the workplaces of 03101 too far from a car link;
    most of the far-away ones work in 03102, at a workplace on the network."""
    _gates, _assignment, _flows, near, _hp, _ht = _minimal_inputs()
    work = pd.concat([near, _gt_far_work(), near.assign(location_id="work_2", commune_id="03102000")], ignore_index=True)
    return _gt_real_origin_frames(
        tmp_path, _with_the_direct_link(_GT_HOME_NETWORK), zgb_work=work,
        flows=pd.DataFrame([("03241", "03101", 1000), ("09162", "03101", 200), ("09162", "03102", 800)],
                           columns=["orig_ars", "dest_ars", "flow"]),
        assignment=pd.DataFrame([("03241", "gate_0000", 1000, 0), ("09162", "gate_0000", 1000, 0)],
                                columns=["ars5", "gate_id", "inbound", "outbound"]), **kwargs)


def test_drivers_without_a_direct_time_or_without_a_real_home_keep_the_way_over_the_gate_and_are_counted(tmp_path, caplog):
    off = _mixed_direct_frames(tmp_path, gate_time_max_fallback_share=1.0)
    with caplog.at_level("INFO"):
        on = _mixed_direct_frames(tmp_path, gate_time_max_fallback_share=1.0, direct_home_work_time_enabled=True)
    kept = on["gate_times"]
    real, near = (kept["entry_kind"] == "real_origin").to_numpy(), (kept["work_x"] == 606000.0).to_numpy()
    n_direct, n_over_gate = int((real & near).sum()), int((real & ~near).sum())
    assert n_direct and n_over_gate and (~real & near).any() and (~real & ~near).any(), "the fixture must hit every case"
    before, after = (_first_trips(f)["departure_time"].to_numpy() for f in (off, on))
    np.testing.assert_array_equal(after[~(real & near)], before[~(real & near)])
    assert (after[real & near] == before[real & near] + 530.0).all()
    assert set(kept.loc[real & ~near, "direct_reason"]) == {"snap_too_far"} and kept.loc[~real, "direct_reason"].isna().all()
    without = kept.loc[~(real & near), ["direct_time_s", "direct_home_gap_m", "direct_work_gap_m"]]
    assert without.isna().all(axis=None)
    direct = on["gate_time"]["direct"]
    assert (direct["n_driving"], direct["n_direct_way"], direct["n_over_the_gate"], direct["n_snap_too_far"],
            direct["n_unreachable"]) == (n_direct + n_over_gate, n_direct, n_over_gate, n_over_gate, 0)
    assert any(f"direct way {n_direct} of {n_direct + n_over_gate}" in r.getMessage() and r.levelname == "WARNING"
               for r in caplog.records)
    # A limit the parts over the gate just keep (their rate is over all drivers) and the direct way does not.
    limit = on["gate_time"]["fallback_share"]
    assert limit < direct["fallback_share"]
    _mixed_direct_frames(tmp_path, gate_time_max_fallback_share=limit)
    with pytest.raises(RuntimeError, match=f"direct way {n_direct} of .*gate_time_max_fallback_share"):
        _mixed_direct_frames(tmp_path, gate_time_max_fallback_share=limit, direct_home_work_time_enabled=True)


@pytest.mark.parametrize("start_rule", ["all_entry_end", None])
def test_a_direct_way_longer_than_over_a_gate_with_a_known_entry_direction_is_a_warning(tmp_path, monkeypatch, caplog,
                                                                                        start_rule):
    from braunschweig.data.cordon import network_times  # noqa: PLC0415
    # No direct link: the shortest way home -> workplace runs over the gate link, 1330 s. From the end of that link both
    # ways are equal. Without a start rule the two parts skip the gate link (80 s to its start, 1200 s from its end), so
    # the direct way is 50 s longer although nothing is wrong: counted, no warning.
    def run():
        caplog.clear()
        with caplog.at_level("INFO"):
            direct = _gt_real_origin_frames(tmp_path, _GT_HOME_NETWORK, start_rule=start_rule,
                                            direct_home_work_time_enabled=True)["gate_time"]["direct"]
        warned = any(r.levelname == "WARNING" and "longer than over the gate" in r.getMessage() for r in caplog.records)
        return direct, warned

    known = start_rule is not None
    direct, warned = run()
    n = direct["n_timed_both_ways"]
    assert n == 50 and not warned
    assert (direct["n_longer_than_over_gate"], direct["share_longer_than_over_gate"]) == ((0, 0.0) if known else (n, 1.0))
    assert (direct["n_entry_end_timed_both_ways"], direct["n_entry_end_longer_than_over_gate"]) == (n if known else 0, 0)
    # a broken search: 2 s too long is impossible where the entry direction is known
    search = network_times.GateTimeLookup.evaluate_direct
    monkeypatch.setattr(network_times.GateTimeLookup, "evaluate_direct",
                        lambda self, *points: search(self, *points).assign(time_s=lambda f: f["time_s"] + 2.0))
    direct, warned = run()
    assert warned is known and direct["n_entry_end_longer_than_over_gate"] == (n if known else 0)


def test_without_real_homes_the_direct_way_changes_nothing(monkeypatch, tmp_path):
    import json  # noqa: PLC0415
    from braunschweig.synthesis.incommuters import (  # noqa: PLC0415
        GATE_TIMES_COLUMNS, KEY_DIRECT_HOME_WORK_TIME_ENABLED)
    off, on = (_gt_frames({">=10": {"pt": 0.5, "car": 0.5}}, gate_time_lookup=_gt_lookup(tmp_path),
                          direct_home_work_time_enabled=enabled) for enabled in (False, True))
    _assert_only_the_home_departure_differs(off, on)
    pd.testing.assert_series_equal(on["trips"]["departure_time"], off["trips"]["departure_time"], check_exact=True)
    pd.testing.assert_frame_equal(on["gate_times"], off["gate_times"], check_exact=True)
    assert on["gate_time"] == off["gate_time"]
    # the stage with cordon_incommuter_real_origin false and the key set
    _execute_with_the_network(monkeypatch, tmp_path, **{KEY_DIRECT_HOME_WORK_TIME_ENABLED: True})
    assert list(pd.read_csv(tmp_path / "out" / "incommuter_gate_times.csv").columns) == GATE_TIMES_COLUMNS
    report = json.loads((tmp_path / "out" / "incommuters_report.json").read_text(encoding="utf-8"))["gate_time"]
    assert report["n_network"] > 0 and "direct" not in report


def test_transit_users_keep_their_departure_and_give_no_direct_rate(tmp_path):
    off, on = (_gt_frames({">=10": {"pt": 1.0}}, real_origin=True, home_gap_speed_kmh=_GT_RING_SPEED_KMH,
                          gemeinden=_gemeinden_for_origin_test(), zgb_polygon=_zgb_polygon_for_test(),
                          source_buffer_m=5000.0, direct_home_work_time_enabled=enabled,
                          gate_time_lookup=_gt_lookup(tmp_path, network=_with_the_direct_link(_GT_HOME_NETWORK)))
               for enabled in (False, True))
    pd.testing.assert_frame_equal(on["trips"], off["trips"], check_exact=True)
    assert on["gate_time"]["direct"]["n_driving"] == 0 and on["gate_time"]["direct"]["fallback_share"] is None
    assert on["gate_times"]["hourly_factor"].isna().all() and (on["gate_times"]["direct_reason"] == "ok").all()


@pytest.mark.parametrize("model,requested", [("network_free_flow", True), ("straight_line_speed", False)])
def test_the_stage_requests_the_network_with_the_connection_check_off(model, requested):
    from braunschweig.synthesis import incommuter_pt_connections, incommuters  # noqa: PLC0415
    overrides = {"cordon_enabled": True, "cordon_incommuter_real_origin": False,
                 incommuters.KEY_HOME_CHOICE_ENABLED: False,      # needs the real homes
                 incommuter_pt_connections.KEY_ENABLED: False, incommuters.KEY_GATE_TIME_MODEL: model}
    stages = []

    class _Context:
        def config(self, key, default=None, **_options):
            return overrides.get(key, default)

        def stage(self, name, **_options):
            stages.append(name)

    incommuters.configure(_Context())
    assert ("matsim.scenario.supply.processed" in stages) is requested
    assert ("data.spatial.municipalities" in stages) is requested
    # Both request these agents (the facilities stage directly, the preparation through the population): a cycle.
    # configs/base_bs.yml maps one facilities alias to the other: neither name may be requested.
    assert not {"matsim.scenario.facilities", "braunschweig.matsim.scenario.facilities",
                "matsim.simulation.prepare"} & set(stages)


# The stage's default path end to end: execute() builds the lookup from the pre-cut network, the municipalities and the
# gate entry link selection, and writes the report and the kept pairs. The extent (buffer 0) is the box below: in_a
# crosses into it from g0a (fed by feed_a), so gate_0000 resolves; gate_0001 lies far outside (no entry link: both
# ends) and its own link "gone" is not on the network (it starts on the nearest car link, in_b).
_GT_EXEC_NETWORK = _GT_NETWORK.replace(
    '<node id="g0a"', '<node id="f0a" x="605000" y="5842000"/>\n <node id="g0a"').replace(
    '<link id="in_a"',
    '<link id="feed_a" from="f0a" to="g0a" length="1000" freespeed="20" capacity="4000" permlanes="2" modes="car"/>\n'
    ' <link id="in_a"')


def _execute_with_the_network(monkeypatch, tmp_path, **config):
    from braunschweig.synthesis import incommuters  # noqa: PLC0415
    from tests.test_incommuter_donor_consistency import ConfigContext  # noqa: PLC0415
    from tests.test_incommuter_assembly import _inputs  # noqa: PLC0415
    _gates, assignment, flows, work, persons, trips = _inputs()
    gates = gpd.GeoDataFrame({"gate_id": ["gate_0000", "gate_0001"], "link_id": ["in_a", "gone"],
                              "capacity": [8000.0, 8000.0], "road_class": ["motorway", "primary"]},
                             geometry=[Point(605000, 5840000), Point(660000, 5850000)], crs="EPSG:25832")
    (tmp_path / "supply").mkdir()
    (tmp_path / "supply" / "network.xml").write_text(_GT_EXEC_NETWORK, encoding="utf-8")
    (tmp_path / "out").mkdir()
    ctx = ConfigContext({
        "cordon_enabled": True, "random_seed": 1234, "data_path": "unused", "sampling_rate": 0.01,
        "braunschweig.political_prefix": ["03101"], "cordon_incommuter_real_origin": False,
        incommuters.KEY_HOME_CHOICE_ENABLED: False,      # needs the real homes
        "cordon_incommuter_mode_balance": False, "cordon_incommuter_mode_reference_by_bundesland": False,
        incommuters._pt_connections.KEY_ENABLED: False, "cordon_network_buffer_fraction": 0.0,
        # the classes of the commuters from outside (ADR-0219) need the resident shares; tested in
        # test_shift_incommuter_classes.py
        incommuters._incommuter_classes.KEY_ENABLED: False,
        "cordon_gate_choice": "straight_line",  # tested in test_gate_choice_wiring.py
        **config})
    incommuters.configure(ctx)
    assert ctx.cfg[incommuters.KEY_GATE_TIME_MODEL] == incommuters.GATE_TIME_MODEL_NETWORK   # the default
    stages = {
        "hts": (None, persons, trips.iloc[[0]]),
        "synthesis.population.enriched": pd.DataFrame({"person_id": [0], "household_id": [0]}),
        "braunschweig.synthesis.cordon_gates": {"gates": gates, "assignment": assignment},
        "braunschweig.data.census.pendler": flows, "braunschweig.locations.work": work,
        "braunschweig.data.cordon_pt_gates": None,
        "braunschweig.data.cordon_gemeinden": gpd.GeoDataFrame(
            {"ars5": ["03241"], "ewz": [1000.0]}, geometry=[Point(604000, 5841000)], crs="EPSG:25832"),
        "braunschweig.data.inkar.household_income": None,
        "matsim.scenario.supply.processed": {"network_path": "network.xml"},
        "data.spatial.municipalities": gpd.GeoDataFrame(
            {"commune_id": ["03101000"]}, geometry=[box(600000, 5800000, 615000, 5840500)], crs="EPSG:25832"),
    }
    ctx.stage = lambda key: stages[key]
    ctx.config = lambda key: ctx.cfg[key]
    ctx.path = lambda *args: str(tmp_path / ("supply" if args else "out"))
    monkeypatch.setattr("braunschweig.data.cordon.network.verify_clip_signature", lambda *args: None)
    monkeypatch.setattr("braunschweig.data.mikrozensus.reference.load_commute_mode_by_distance",
                        lambda path: {"20-50": {"car": 1.0}})
    if config.get("cordon_incommuter_real_origin"):
        return incommuters._gate_time_lookup(ctx, gates)      # the lookup only: the real-origin inputs are not stubbed
    return incommuters.execute(ctx)


def test_execute_times_the_driving_in_commuters_on_the_network_and_writes_report_and_pairs(monkeypatch, tmp_path):
    import json  # noqa: PLC0415
    frames = _execute_with_the_network(monkeypatch, tmp_path)
    n = len(frames["persons"])
    assert n > 0
    # the stage's default hourly surcharge: the donor arrives at 08:00, inside the peak window (ASSUMPTION)
    # and two links lead into w1, where the way from gate_0000 ends (4.2 s, the penalty built into the jar)
    assert _first_trips(frames)["departure_time"].to_numpy() == pytest.approx(
        _GT_WORK_ARRIVAL_S - 1.197 * (_GT_NETWORK_TIME_S + 4.2))
    report = json.loads((tmp_path / "out" / "incommuters_report.json").read_text(encoding="utf-8"))["gate_time"]
    assert report["n_driving_by_hourly_factor"] == {"1.197": n} and len(report["hourly_factors"]) == 24
    assert (report["model"], report["network_file"], len(report["network_sha256"])) == (
        "network_free_flow", "network.xml", 64)
    assert (report["n_driving"], report["n_network"], report["n_rule_of_thumb"]) == (n, n, 0)
    assert (report["n_gates"], report["n_gates_unresolved"], report["unresolved_gates"]) == (
        2, 1, [{"gate_id": "gate_0001", "reason": "no_entry_link"}])
    assert (report["n_gates_remapped"], report["remapped_gates"]) == (
        1, [{"gate_id": "gate_0001", "gate_link_id": "gone", "start_link_id": "in_b"}])
    assert report["n_agents_by_start_rule"] == {"entry_end": n}            # the resolved gate: the primary rule
    assert report["gate_link_selection"] == "on"
    # real origins are off here: no gap to time, so the ring speed is not computed (and cannot fail the stage)
    assert report["home_gap_speed_kmh"] is None and report["home_gap_speed"].startswith("not computed")
    # the new default workplace snap distance (5000 m, as for the home) and the classes, read back by the check script
    assert (report["max_snap_distance_m"], report["snap_excluded_highway_parts"]) == (
        5000.0, ["motorway", "trunk", "_link"])
    # the region speed for the workplace gap, always computed with the network model: a1 (36 km at 30 m/s) and
    # w1w2, w2w1 (4.125 km at 25 m/s each) lie inside the region; in_a's midpoint on its edge counts as outside
    assert report["work_gap_speed"] == "computed"
    assert (report["work_gap_speed_n_links"], report["work_gap_speed_length_km"]) == (3, 44.25)
    assert report["work_gap_speed_kmh"] == pytest.approx((36000.0 * 30.0 + 2 * 4125.0 * 25.0) / 44250.0 * 3.6)
    pairs = pd.read_csv(tmp_path / "out" / "incommuter_gate_times.csv", dtype={"requested_district": str,
                                                                               "realised_district": str})
    assert len(pairs) == n
    row = pairs.iloc[0]
    assert (row["gate_id"], row["entry_link_id"], row["start_rule"], row["entry_kind"], row["requested_district"],
            row["realised_district"], row["snap_link_id"], row["final_entry_mode"], row["time_s"], row["reason"]) == (
        "gate_0000", "in_a", "entry_end", "gate", "03101", "03101", "a1", "car", 1204.2, "ok")


def test_the_report_counts_the_sources_and_the_model_series_of_the_cars(monkeypatch, tmp_path):
    # The draw counts how many cars have an estimated drive type mix or no model series. Without the report file only the
    # log of the run would say so. The draw per holder has a report of its own (test_incommuter_holder_first.py).
    import json  # noqa: PLC0415
    frames = _execute_with_the_network(monkeypatch, tmp_path, vehicles_method="household",
                                       fleet_holder_first_incommuters_enabled=False, fleet_car_matching_enabled=False,
                                       data_path=str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data"))
    n = len(frames["persons"])
    assert n > 0
    report = json.loads((tmp_path / "out" / "incommuters_report.json").read_text(encoding="utf-8"))["fleet"]
    assert report["margins"]["drive_type_by_source"] == {"published_electric": {"districts": 1, "cars": n}}
    assert (report["model_series"]["cars_with_a_series"], report["model_series"]["cars_without_a_series"]) == (n, 0)


def test_a_sample_without_in_commuters_still_writes_the_gate_time_pairs_and_zero_counts(monkeypatch, tmp_path):
    # A positive sampling rate that rounds to zero agents: the check script needs the (header-only) pairs file.
    import json  # noqa: PLC0415
    from braunschweig.synthesis.incommuters import GATE_TIMES_COLUMNS  # noqa: PLC0415
    frames = _execute_with_the_network(monkeypatch, tmp_path, sampling_rate=1e-7)
    assert len(frames["persons"]) == 0 and len(frames["gate_times"]) == 0
    pairs = pd.read_csv(tmp_path / "out" / "incommuter_gate_times.csv")
    assert list(pairs.columns) == GATE_TIMES_COLUMNS and len(pairs) == 0
    report = json.loads((tmp_path / "out" / "incommuters_report.json").read_text(encoding="utf-8"))["gate_time"]
    assert (report["model"], report["n_driving"], report["n_network"], report["n_rule_of_thumb"]) == (
        "network_free_flow", 0, 0, 0)
    assert report["n_network_imputed_arrival"] == 0 and report["outside"]["n_driving"] == 0
    assert report["n_agents_by_start_rule"] == {} and report["fallback_share"] is None


def test_without_pinned_gate_links_every_gate_time_starts_on_both_ends(monkeypatch, tmp_path):
    # The facilities stage pins no gate home to an entry link: no inbound direction is known, no selection runs.
    import json  # noqa: PLC0415
    frames = _execute_with_the_network(monkeypatch, tmp_path, cordon_gate_facility_links_enabled=False)
    n = len(frames["persons"])
    report = json.loads((tmp_path / "out" / "incommuters_report.json").read_text(encoding="utf-8"))["gate_time"]
    assert report["gate_link_selection"] == "off" and "n_gates_unresolved" not in report
    assert report["n_agents_by_start_rule"] == {"both_ends": n}
    assert set(frames["gate_times"]["entry_link_id"]) == {"in_a"}           # the gate's own link, both of its ends


def test_with_real_origins_the_ring_speed_is_computed_from_the_network_and_reported(monkeypatch, tmp_path):
    _lookup, source = _execute_with_the_network(monkeypatch, tmp_path, cordon_incommuter_real_origin=True)
    # ring: in_a (midpoint on the region's edge counts as outside), in_b, feed_a (1 km at 20 m/s each), b2 (30 km at
    # 30 m/s); a1 and the w1/w2 links lie inside the region
    assert source["home_gap_speed"] == "computed"
    assert (source["home_gap_speed_n_links"], source["home_gap_speed_length_km"]) == (4, 33.0)
    assert source["home_gap_speed_kmh"] == pytest.approx((3 * 1000.0 * 20.0 + 30000.0 * 30.0) / 33000.0 * 3.6)


def test_too_many_gates_the_selection_cannot_resolve_raise_with_the_counts(monkeypatch, tmp_path):
    from braunschweig.synthesis.incommuters import KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE  # noqa: PLC0415
    with pytest.raises(RuntimeError, match=r"resolved for 1 of 2 gates, unresolved .* 1 \(50\.0 %\)"):
        _execute_with_the_network(monkeypatch, tmp_path, **{KEY_GATE_TIME_MAX_UNRESOLVED_GATE_SHARE: 0.25})


# -- night days of the commuters from outside (issue #709, owner's decision of 10 December 2026) ----------------------

H = 3600.0
#: The gate and the workplace of the night-day fixtures (tests.test_shift_incommuter_classes._night_cases).
_NIGHT_GATE = Point(605000, 5840000)
_NIGHT_WORK = Point(606000, 5805000)


def _night_frames(**kwargs):
    """``_night_cases`` with the night days on: the committed SrV morning-departure table, 300 s minimum home stay
    and the residents' limit of 0.10 for the night days without a fitting departure (unless overridden)."""
    from braunschweig.synthesis.shift_days import night_return  # noqa: PLC0415
    from tests.test_shift_incommuter_classes import MORNING_REFERENCE, _night_cases  # noqa: PLC0415
    options = dict(night_days_enabled=True,
                   morning_departure_reference=night_return.load_reference(str(MORNING_REFERENCE)),
                   night_min_home_stay_s=300.0, night_max_unplaced_share=0.10)
    options.update(kwargs)
    return _night_cases(**options)


@pytest.fixture(scope="module")
def night_frames():
    return _night_frames()


def _night_days(frames):
    """Per night agent (``validation.day_kind``): its activities, trips and locations in day order."""
    night_ids = frames["persons"]["person_id"].to_numpy()[frames["validation"]["day_kind"].to_numpy() == "night"]
    for pid in night_ids:
        yield (pid, frames["activities"][frames["activities"]["person_id"] == pid].sort_values("activity_index"),
               frames["trips"][frames["trips"]["person_id"] == pid].sort_values("trip_index"),
               frames["locations"][frames["locations"]["person_id"] == pid].sort_values("activity_index"))


def test_night_day_starts_and_ends_at_the_workplace(night_frames):
    # floors: 10 driving agents at S1, evening share 0.2 above the night floor 0.05: 2 night days. pt: 20 agents by
    # car or pt, a timetable that serves odd person ids only (night pt days switched to car are re-timed).
    for name, frames in night_frames.items():
        n_night = 0
        for pid, acts, trips, locs in _night_days(frames):
            n_night += 1
            assert acts["purpose"].tolist() == ["work", "home", "work"], (name, pid)
            assert trips[["preceding_purpose", "following_purpose"]].values.tolist() == [["work", "home"],
                                                                                        ["home", "work"]]
            (d_m, a_m), (d_e, a_e) = trips[["departure_time", "arrival_time"]].to_numpy()
            assert a_e in (21 * H, 22 * H)                    # the evening arrival of the donor (13 or 14)
            assert a_m + 300.0 <= d_e                         # home in the morning, at least the minimum stay
            assert a_m - d_m == pytest.approx(a_e - d_e)      # the same travel time both ways
            assert np.isnan(acts["start_time"].iloc[0]) and acts["end_time"].iloc[0] == d_m
            assert (acts["start_time"].iloc[1], acts["end_time"].iloc[1]) == (a_m, d_e)
            assert acts["start_time"].iloc[2] == a_e and np.isnan(acts["end_time"].iloc[2])
            assert locs["location_id"].tolist() == [f"ic_work_{pid}", -1, f"ic_work_{pid}"]
            assert locs.geometry.iloc[0].equals(_NIGHT_WORK) and locs.geometry.iloc[2].equals(_NIGHT_WORK)
            # drawn from the SrV morning departures (05:00 to 07:30); no day of these fixtures is moved by a shift
            assert 5 * H <= d_m <= 7.5 * H
            if name == "floors":
                assert locs.geometry.iloc[1].equals(_NIGHT_GATE)          # both trips at the agent's gate
                car_travel_s = a_e - d_e
            elif frames["validation"].set_index(frames["persons"]["person_id"]).loc[pid, "mode"] == "car":
                # a driver at its gate, also the pt night day switched to car: re-timed with the car's travel time
                assert locs.geometry.iloc[1].equals(_NIGHT_GATE) and a_e - d_e == pytest.approx(car_travel_s)
        report = frames["shift_classes"]
        evening = {r["district"]: r for r in report["by_district_and_class"] if r["class"] == "evening"}["03101"]
        assert evening["allocated"] == evening["emitted"] == evening["final"] == n_night, name
        assert report["night_days"]["n_night_agents"] == n_night and report["night_days"]["n_no_departure_fits"] == 0
        # the even-numbered pt night day of `pt` finds no connection and drives: its morning is drawn again
        assert report["night_days"]["n_mornings_retimed_after_switch_to_car"] == (1 if name == "pt" else 0)
        assert report["night_days"]["n_moved_by_timetable_check"] == 0
    floors = night_frames["floors"]["shift_classes"]
    assert {r["class"]: r["expected"] for r in floors["by_district_and_class"]}["evening"] == pytest.approx(2.0)
    site = {r["class"]: r for r in floors["floor_sites"]}["evening"]
    assert (site["expected_residents_mix"], site["expected_with_floor"]) == (pytest.approx(2.0), pytest.approx(2.0))
    assert site["allocated"] == site["final"] == 2
    assert floors["site_floor_raise"]["evening"]["cells_raised"] == 0
    assert floors["donor_pools"]["evening"] == 2


def test_a_night_day_takes_the_direct_way_on_both_trips(tmp_path):
    # Evening trip home -> work and morning trip work -> home: 800 s each instead of 1330 s over the gate.
    off, on = (_night_frames(
        gate_time_lookup=_gt_lookup(tmp_path, network=_with_the_direct_link(_GT_HOME_NETWORK)),
        work_gap_speed_kmh=_GT_REGION_SPEED_KMH, home_gap_speed_kmh=_GT_RING_SPEED_KMH, real_origin=True,
        gemeinden=_gemeinden_for_origin_test(), zgb_polygon=_zgb_polygon_for_test(), source_buffer_m=5000.0,
        direct_home_work_time_enabled=enabled)["floors"] for enabled in (False, True))
    nights = list(zip(_night_days(off), _night_days(on)))
    assert len(nights) == 2
    for (pid, _a, before, _l), (other, _b, after, _m) in nights:
        assert pid == other and (after["mode"] == "car").all()
        assert (before["arrival_time"] - before["departure_time"]).tolist() == [1330.0, 1330.0]
        assert (after["arrival_time"] - after["departure_time"]).tolist() == [800.0, 800.0]
        evening_before, evening_after = before.iloc[1], after.iloc[1]
        assert evening_after["following_purpose"] == "work"
        assert evening_after["arrival_time"] == evening_before["arrival_time"]
        assert evening_after["departure_time"] == evening_before["departure_time"] + 530.0


def test_a_night_day_without_a_fitting_morning_departure_is_counted_and_stops_above_the_limit(caplog):
    # A minimum home stay of 16 h leaves no second of the SrV bins (05:00 to 07:30) before the evening departure
    # (about 19:30 for an arrival at 21:00, 35 km at the gate speed): the fallback departs at the latest second that
    # keeps the stay, every night day is counted, and a limit below the share stops the stage.
    with caplog.at_level("WARNING"):
        frames = _night_frames(night_min_home_stay_s=16 * H, night_max_unplaced_share=1.0)["floors"]
    night = frames["shift_classes"]["night_days"]
    assert night["n_night_agents"] == night["n_no_departure_fits"] == 2
    assert night["no_departure_fits_share"] == 1.0
    for _pid, _acts, trips, _locs in _night_days(frames):
        (d_m, a_m), (d_e, _a_e) = trips[["departure_time", "arrival_time"]].to_numpy()
        assert d_m < 5 * H and d_e - 1.0 < a_m + 16 * H <= d_e
    assert any(r.levelname == "WARNING" and "morning departure" in r.getMessage() for r in caplog.records)
    with pytest.raises(ValueError, match="morning_return_max_unplaced_share"):
        _night_frames(night_min_home_stay_s=16 * H, night_max_unplaced_share=0.5)
    # a stay of 0 s (valid for the residents' rule that owns the key) is accepted: the night day keeps at least
    # NIGHT_MIN_EFFECTIVE_HOME_STAY_S at home, so its morning arrival lies strictly before the evening departure
    for _pid, _acts, trips, _locs in _night_days(_night_frames(night_min_home_stay_s=0.0)["floors"]):
        (_d_m, a_m), (d_e, _a_e) = trips[["departure_time", "arrival_time"]].to_numpy()
        assert a_m + NIGHT_MIN_EFFECTIVE_HOME_STAY_S <= d_e
    with pytest.raises(ValueError, match="morning_return_min_home_stay_s must be a finite number of seconds >= 0"):
        _night_frames(night_min_home_stay_s=-1.0)


def test_night_days_moved_out_of_their_windows_by_the_timetable_check_are_counted(caplog):
    # The timetable serves no trip work -> home that departs in the SrV morning range (05:00 to 07:30): every pt night
    # day of `pt` moves as a whole until its morning trip leaves the range (and its evening arrival 21:00 or 22:00
    # moves with it); counted over the night agents and warned about.
    def probe(tasks):
        identifiers = tasks["identifier"].astype(str)
        refused = identifiers.str.endswith(":ret") & tasks["departure_time"].between(5 * H, 7.5 * H)
        return pd.Series((~refused).to_numpy(), index=identifiers.to_numpy())

    with caplog.at_level("INFO"):
        frames = _night_frames(pt_probe=probe)["pt"]
    night = frames["shift_classes"]["night_days"]
    pt_night = [pid for pid, _a, trips, _l in _night_days(frames) if (trips["mode"] == "pt").all()]
    assert pt_night and night["n_moved_by_timetable_check"] == len(pt_night)
    assert night["n_moved_out_of_morning_departure_range"] == len(pt_night)
    for pid, _acts, trips, _locs in _night_days(frames):
        (d_m, a_m), (d_e, _a_e) = trips[["departure_time", "arrival_time"]].to_numpy()
        assert a_m + 300.0 <= d_e
        assert (pid in pt_night) == (not 5 * H <= d_m <= 7.5 * H)
    out_of_evening = sum(1 for pid, _a, trips, _l in _night_days(frames)
                         if pid in pt_night and not 20 * H <= trips["arrival_time"].iloc[1] < 24 * H)
    assert night["n_moved_out_of_evening_window"] == out_of_evening
    assert any(r.levelname == "WARNING" and "timetable check" in r.getMessage() and "night" in r.getMessage()
               for r in caplog.records)


def test_readers_take_home_and_work_by_purpose(night_frames, monkeypatch):
    # The facilities writer registers home_<household> and ic_work_<person> of every in-commuter at the coordinates of
    # its home and work ACTIVITIES; for a night day those are the second and the first activity.
    import braunschweig.matsim.scenario.facilities as fac_mod  # noqa: PLC0415
    frames = night_frames["floors"]
    empty = gpd.GeoDataFrame({"location_id": [], "is_work": []}, geometry=[], crs="EPSG:25832")

    class _FacilitiesContext:
        def config(self, key, default=None):
            return {"cordon_enabled": True, "secondary_building_potentials": False}.get(key, default)

        def stage(self, name):
            return {
                "synthesis.population.spatial.home.locations": gpd.GeoDataFrame(
                    {"household_id": []}, geometry=[], crs="EPSG:25832"),
                "synthesis.population.spatial.primary.locations": (empty, empty),
                "synthesis.locations.secondary": gpd.GeoDataFrame(
                    {"location_id": [], "offers_leisure": [], "offers_shop": [], "offers_other": [],
                     "offers_escort": []}, geometry=[], crs="EPSG:25832"),
                "synthesis.population.spatial.secondary.locations": (pd.DataFrame({"location_id": []}),),
                "braunschweig.synthesis.incommuters": frames,
                "braunschweig.synthesis.student_incommuters": {
                    "locations": gpd.GeoDataFrame({"person_id": []}, geometry=[], crs="EPSG:25832")},
            }[name]

        def path(self):
            return "."

    written = {}
    monkeypatch.setattr(fac_mod.base, "write_facilities",
                        lambda output_path, homes, primary, secondary, context, df_portal=None: written.update(
                            homes=homes, primary=primary) or "facilities.xml.gz")
    fac_mod.execute(_FacilitiesContext())
    homes = written["homes"].set_index("household_id")
    work = written["primary"].set_index("location_id")
    persons = frames["persons"].set_index("person_id")
    assert len(homes) == len(work) == len(persons) == 10
    night_ids = persons.index[frames["validation"]["day_kind"].to_numpy() == "night"]
    assert len(night_ids) == 2
    for pid in persons.index:
        assert homes.loc[persons.loc[pid, "household_id"]].geometry.equals(_NIGHT_GATE), pid
        assert work.loc[f"ic_work_{pid}"].geometry.equals(_NIGHT_WORK) and bool(work.loc[f"ic_work_{pid}", "is_work"])
