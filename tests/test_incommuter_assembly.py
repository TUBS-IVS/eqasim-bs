"""Test the in-commuter assembly builder (all frames + PT boarding)."""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.synthesis.incommuters import (  # noqa: E402
    _agent_times, _workplace_ags8, build_incommuter_frames)
from braunschweig.data.cordon.gate_entry import gate_entry_time_s  # noqa: E402
from braunschweig.data.cordon.plans import extract_commute_times  # noqa: E402
from tests import incommuter_home_choice_fixture as home_choice  # noqa: E402
from tests.incommuter_donor_fixture import with_donor_household  # noqa: E402


def _inputs():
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


def test_build_incommuter_frames_schema_and_counts():
    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    rng = np.random.default_rng(7)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.01,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.9, "pt": 0.1}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0)
    # 1000 inbound * 0.01 = 10 agents -> 10 persons, 20 trips, 30 activities/locations.
    assert len(frames["persons"]) == 10
    assert len(frames["trips"]) == 20
    assert len(frames["activities"]) == 30
    assert len(frames["locations"]) == 30
    assert frames["persons"]["person_id"].min() >= 100
    assert frames["households"]["household_id"].min() >= 40
    # home stays "home" pre-cut (the cutter converts the gate home to "outside"); work
    # is "work". 2 home + 1 work per agent.
    assert (frames["activities"]["purpose"] == "home").sum() == 20
    assert (frames["activities"]["purpose"] == "work").sum() == 10
    # work activities carry a unique in-commuter work facility id
    work_locs = frames["locations"][frames["locations"]["activity_index"] == 1]
    assert work_locs["location_id"].str.startswith("ic_work_").all()
    # per-agent validation record: one row per in-commuter, with entry_kind + direction + mode.
    # B5: the validation frame now uses entry_kind/entry_x/entry_y instead of gate_x/gate_y.
    val = frames["validation"]
    assert len(val) == 10
    expected_cols = {"ars5", "direction", "mode", "gate_id", "entry_kind",
                     "entry_x", "entry_y"}
    assert expected_cols <= set(val.columns), \
        f"validation frame missing columns; got {list(val.columns)}"
    assert (val["direction"] == "ein").all()
    assert set(val["mode"]) <= {"car", "pt"}
    persons = frames["persons"]
    for col in ["person_id", "household_id", "age", "sex", "employed",
                "car_availability", "bicycle_availability", "has_license",
                "has_pt_subscription", "household_income", "high_income",
                "is_urban_resident", "pt_subscription_type", "hts_id",
                "hts_household_id", "census_person_id", "census_household_id",
                "subpopulation"]:
        assert col in persons.columns, col
    assert (persons["is_urban_resident"] == False).all()
    assert (persons["subpopulation"] == "incommuter").all()


def test_reporting_days_keep_every_job_but_only_build_traffic_for_visitors():
    from braunschweig.synthesis.regular_locations.stage import _incommuter_rows

    gates, assignment, flows, work, persons, trips = _inputs()
    ref = pd.DataFrame([{"land": "03", "distance_class": "25_50", "onsite": .5, "home": .2,
                         "home_visit": .1, "free": .2, "elsewhere": 0., "elsewhere_visit": 0.,
                         "regional_weight": 1.}])
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=.01, gates=gates, assignment=assignment,
        zgb_work=work, mode_reference={">=10": {"car": 1., "pt": 0.}}, band_edges=(10,),
        hts_persons=persons, hts_trips=trips, person_col="person_id", n_residents=100,
        n_resident_households=40, rng=np.random.default_rng(7), day_seed=7, day_reference=ref)
    days = frames["employment_days"]
    register = _incommuter_rows(days, days, resident_ids=[])
    assert register.work_regular_location_id.notna().sum() == 10
    assert register.work_day_location_id.notna().sum() == 6
    visits = set(days.loc[days.workplace_visit, "person_id"])
    for frame in ("persons", "trips", "activities", "households", "locations"):
        assert set(frames[frame].person_id) == visits
    assert set(frames["vehicles"].owner_id) == visits
    assert len(frames["validation"]) == 6 and len(frames["stock_validation"]) == 10
    assert frames["day_quota_audit"].target.equals(frames["day_quota_audit"].assigned)


def test_incommuter_persons_log_cites_never_pt_constant_and_adr(caplog):
    """Drift pin for issue #329's controller ruling: braunschweig.synthesis must not
    import from braunschweig.popsim (the one-way layering
    braunschweig.popsim.sources.entd_attributes relies on), so the pt_subscription_type
    log line in incommuters._build_persons spells out the 'never_pt' literal instead of
    importing PT_TICKET_NEVER. Importing the constant HERE, in the test, is fine (tests
    are not part of the layering) and gives drift protection without the production
    import: if PT_TICKET_NEVER's value ever changes, this test catches the stale literal.
    """
    import logging

    from braunschweig.popsim.attributes import PT_TICKET_NEVER

    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    rng = np.random.default_rng(7)
    with caplog.at_level(logging.INFO, logger="braunschweig.synthesis.incommuters"):
        build_incommuter_frames(
            flows=flows, zgb_kreise={"03101"}, sampling_rate=0.01,
            gates=gates, assignment=assignment, zgb_work=zgb_work,
            mode_reference={">=10": {"car": 0.9, "pt": 0.1}}, band_edges=(10,),
            hts_persons=hp, hts_trips=ht, person_col="person_id",
            n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0)
    joined = " ".join(r.message for r in caplog.records)
    assert "pt_subscription_type" in joined
    assert f"'{PT_TICKET_NEVER}'" in joined, (
        "log literal has drifted from braunschweig.popsim.attributes.PT_TICKET_NEVER "
        "-- update the hard-coded string in incommuters._build_persons to match")
    assert "ADR-0099" in joined


def test_walk_and_bike_are_never_assigned_to_incommuters():
    # Even a walk/bike-dominated reference (e.g. a short gate->work distance) must yield
    # only car/pt for cross-cordon commuters -- walk/bike over the cordon are unrealistic.
    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    rng = np.random.default_rng(3)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.05,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"walk": 0.7, "bike": 0.2, "car": 0.08, "pt": 0.02}},
        band_edges=(10,), hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0)
    assert set(frames["trips"]["mode"]) <= {"car", "pt"}
    assert set(frames["validation"]["mode"]) <= {"car", "pt"}


def test_pt_agents_board_at_pt_entry_stop():
    # B5: pt_entry_stops now requires the new schema [source_ars5, stop_id, x, y, reach, ewz].
    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    pt_stops = pd.DataFrame({
        "source_ars5": ["03241"],
        "stop_id": ["stopA"],
        "x": [604000.0],
        "y": [5841000.0],
        "reach": ["direct"],
        "ewz": [50000.0],
    })
    rng = np.random.default_rng(1)
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.005,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=rng, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops)
    assert (frames["trips"]["mode"] == "pt").all()
    # home (outside) location is the PT station, not the road gate (605000, 5840000)
    home_loc = frames["locations"][frames["locations"]["activity_index"] == 0].iloc[0]
    assert abs(home_loc.geometry.x - 604000.0) < 1e-6
    assert abs(home_loc.geometry.y - 5841000.0) < 1e-6
    # validation must record entry_kind="rail_station" and coords at the rail station.
    val = frames["validation"]
    assert (val["entry_kind"] == "rail_station").all(), \
        "PT agents must have entry_kind=='rail_station'"
    # Every in-commuter -- including these pt-only agents -- now owns a car_passenger
    # vehicle: car_passenger is a network-routed mode the in-loop discrete mode choice can
    # assign to any agent, so it must be routable (previously pt agents owned no vehicle,
    # which crashed MATSim routing once mode choice picked car_passenger). pt agents own
    # ONLY car_passenger (no car).
    veh = frames["vehicles"]
    n_agents = frames["persons"]["person_id"].nunique()
    assert len(veh) == n_agents, "one car_passenger vehicle per pt in-commuter"
    assert (veh["mode"] == "car_passenger").all(), \
        "pt-only in-commuters own only car_passenger vehicles"
    assert set(veh["owner_id"]) == set(frames["persons"]["person_id"])


def _agent_times_reference(donors, hts_trips, person_col, dist_km, speed_kmh, detour_factor):
    """Original per-agent implementation, kept as the equivalence oracle."""
    by_person = {pid: sub for pid, sub in hts_trips.groupby(person_col)}
    arrive_work, depart_work, arrive_home = [], [], []
    for _, donor in donors.iterrows():
        _dh, aw, dw, ah = extract_commute_times(by_person[donor[person_col]])
        arrive_work.append(aw); depart_work.append(dw); arrive_home.append(ah)
    arrive_work = np.array(arrive_work, dtype=float)
    depart_work = np.array(depart_work, dtype=float)
    arrive_home = np.array(arrive_home, dtype=float)
    depart_home = np.array([gate_entry_time_s(aw, dkm, speed_kmh, detour_factor)
                            for aw, dkm in zip(arrive_work, dist_km)], dtype=float)
    return arrive_work, depart_work, depart_home, arrive_home


def test_agent_times_memoised_matches_per_agent_recomputation():
    # Three distinct donors with different Home->Work->Home timings; the agent table
    # samples them WITH duplicates (donor 2 used three times, donor 1 twice) so the
    # memoised path must reproduce each agent's times from its donor exactly.
    hts_trips = pd.DataFrame([
        (1, "home", "work", 7.0 * 3600, 7.5 * 3600),
        (1, "work", "home", 16.0 * 3600, 16.5 * 3600),
        (2, "home", "work", 6.0 * 3600, 7.0 * 3600),
        (2, "work", "home", 17.0 * 3600, 18.0 * 3600),
        (3, "home", "work", 8.0 * 3600, 8.25 * 3600),
        (3, "work", "home", 15.0 * 3600, 15.25 * 3600),
    ], columns=["person_id", "preceding_purpose", "following_purpose",
                "departure_time", "arrival_time"])
    # Sampled-with-replacement donor order (duplicates on purpose).
    donor_ids = [2, 1, 2, 3, 1, 2]
    donors = pd.DataFrame({"person_id": donor_ids})
    # One distance per agent (drives the vectorised gate_entry_time_s); include 0.0
    # to exercise the max(0, ...) clamp boundary identically in both paths.
    dist_km = np.array([5.0, 12.3, 0.0, 40.0, 2.5, 100.0])
    speed_kmh, detour_factor = 30.0, 1.3

    # home_to_gate = 0 (the car case: home == gate) -> identical to the original
    # gate->work-only reference, so the memoisation equivalence still holds.
    out = _agent_times(donors, hts_trips, "person_id", dist_km,
                       np.zeros_like(dist_km), speed_kmh, detour_factor)
    ref = _agent_times_reference(donors, hts_trips, "person_id", dist_km, speed_kmh, detour_factor)
    for got, expected in zip(out, ref):
        np.testing.assert_array_equal(got, expected)


def test_agent_times_outside_access_shifts_departure_earlier():
    # A non-zero home->gate access (PT boarding stop away from the gate) must move
    # the home departure earlier by exactly the access travel time, while the work
    # arrival/departure are unchanged. With home_to_gate = 0 it equals the car case.
    hts_trips = pd.DataFrame([
        (1, "home", "work", 6.0 * 3600, 8.0 * 3600),
        (1, "work", "home", 17.0 * 3600, 18.0 * 3600),
    ], columns=["person_id", "preceding_purpose", "following_purpose",
                "departure_time", "arrival_time"])
    donors = pd.DataFrame({"person_id": [1, 1]})
    dist_km = np.array([5.0, 5.0])           # inside gate->work
    home_to_gate = np.array([0.0, 4.0])      # agent 0: car (home==gate); agent 1: PT access
    speed_kmh, detour_factor = 30.0, 1.3

    aw, dw, dh, ah = _agent_times(donors, hts_trips, "person_id", dist_km,
                                  home_to_gate, speed_kmh, detour_factor)
    # Work arrival unchanged by the access change.
    assert np.allclose(aw, 8.0 * 3600)
    # The 4 km access (agent 1) shifts departure earlier by 4*1.3/30*3600 s vs agent 0.
    access_s = 4.0 * detour_factor / speed_kmh * 3600.0
    assert np.isclose(dh[0] - dh[1], access_s)


def test_agent_times_raises_on_non_positive_speed():
    hts_trips = pd.DataFrame([
        (1, "home", "work", 7.0 * 3600, 8.0 * 3600),
        (1, "work", "home", 17.0 * 3600, 18.0 * 3600),
    ], columns=["person_id", "preceding_purpose", "following_purpose",
                "departure_time", "arrival_time"])
    donors = pd.DataFrame({"person_id": [1, 1]})
    try:
        _agent_times(donors, hts_trips, "person_id", np.array([1.0, 2.0]),
                     np.array([0.0, 0.0]), 0.0, 1.3)
        assert False, "expected ValueError for speed_kmh <= 0"
    except ValueError:
        pass


def test_per_bundesland_reference_lowers_pt_for_nds_origins():
    # National reference has high PT (0.6); the NDS per-Bundesland reference has low PT
    # (0.05). All origins are NDS ("03..."), so the ON path must realise a clearly lower
    # PT share than the OFF (national) path on the same agents and seed. A PT entry
    # station is supplied for the source Kreis (03241) so the drawn PT modes survive the
    # station-placement step (otherwise all PT would be reassigned to car and the
    # reference effect would be masked by the missing-station fallback).
    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    pt_stops = pd.DataFrame({
        "source_ars5": ["03241"], "stop_id": ["stopN"],
        "x": [604500.0], "y": [5840500.0], "reach": ["direct"], "ewz": [40000.0],
    })
    national = {">=10": {"car": 0.4, "pt": 0.6}}
    by_bl = {"Niedersachsen": {">=10": {"car": 0.95, "pt": 0.05}}}
    kwargs = dict(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=1.0,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference=national, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, gate_speed_kmh=30.0,
        pt_entry_stops=pt_stops)

    off = build_incommuter_frames(rng=np.random.default_rng(5), **kwargs)
    on = build_incommuter_frames(
        rng=np.random.default_rng(5), mode_reference_by_bundesland=by_bl, **kwargs)

    pt_off = (off["validation"]["mode"] == "pt").mean()
    pt_on = (on["validation"]["mode"] == "pt").mean()
    # Sanity: the OFF (national, pt=0.6) path must realise a substantial PT share, so the
    # comparison is meaningful and not both-zero.
    assert pt_off > 0.4, f"national reference should realise high PT, got {pt_off}"
    assert pt_on < pt_off, f"expected lower PT with NDS reference (on={pt_on}, off={pt_off})"


def test_per_bundesland_off_path_is_byte_identical():
    # mode_reference_by_bundesland=None must reproduce the pre-change frames exactly.
    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    kwargs = dict(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.5,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"car": 0.7, "pt": 0.3}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, gate_speed_kmh=30.0)
    baseline = build_incommuter_frames(rng=np.random.default_rng(9), **kwargs)
    explicit_none = build_incommuter_frames(
        rng=np.random.default_rng(9), mode_reference_by_bundesland=None, **kwargs)
    pd.testing.assert_frame_equal(
        baseline["validation"].reset_index(drop=True),
        explicit_none["validation"].reset_index(drop=True))


def test_per_bundesland_falls_back_to_national_for_unmapped_land():
    # An origin Bundesland absent from the per-Bundesland dict falls back to national.
    # Here NDS is NOT in by_bl, so all agents must use the national (pt-only) reference.
    gates, assignment, flows, zgb_work, hp, ht = _inputs()
    frames = build_incommuter_frames(
        flows=flows, zgb_kreise={"03101"}, sampling_rate=0.2,
        gates=gates, assignment=assignment, zgb_work=zgb_work,
        mode_reference={">=10": {"pt": 1.0}}, band_edges=(10,),
        hts_persons=hp, hts_trips=ht, person_col="person_id",
        n_residents=100, n_resident_households=40, rng=np.random.default_rng(2),
        mode_reference_by_bundesland={"Bayern": {">=10": {"car": 1.0}}})
    # No pt_entry_stops -> pt agents reassign to car, so check the target-share frame
    # (pre-placement) reflects the national pt=1.0 reference the fallback selected.
    mt = frames["mode_target"]
    pt_target = float(mt.loc[mt["mode"] == "pt", "share_pct_target"].iloc[0])
    assert pt_target > 99.0, f"national fallback (pt=1.0) not applied, got {pt_target}"


# -- home and entry gate of external employees drawn from the workplace (ADR-0261) -------------------------------------

#: Digests of ``incommuter_home_choice_fixture.real_home_case`` computed with the module of commit 8ece795fa, before the
#: switch existed. The pinned base frames of tests/test_incommuters.py have no real homes, the path the switch changes.
_REAL_HOME_DIGESTS = {
    "activities": "1791612ff4617b24", "day_bound": "a51168e471e2f11e", "day_quota_audit": "40090b2cbc9c3ffe",
    "donor_draw": "2b9a87848c8738af", "employment_days": "54c63250adc31a4b", "households": "640836a6a29b85c4",
    "locations": "e12740789a0315f3", "mode_target": "76eea0fb6f5d9096", "od_target": "8f836c4816d8d2b2",
    "persons": "9bbb4887d15a747b", "stock_validation": "014d61a56d87ba01", "trips": "a66def439ec45592",
    "validation": "014d61a56d87ba01", "vehicle_types": "766c6a31ce62a1fc", "vehicles": "3f201ee6f92601e2"}


def _on(tmp_path, **kwargs):
    return dict(origin_weights=home_choice.weights(tmp_path), home_random_seed=11, **kwargs)


def _km(a, b):
    return np.hypot(*(a - b).T) / 1000.0


def test_home_choice_off_is_byte_identical(monkeypatch):
    from functools import partial
    from tests import test_incommuters as base

    # The seed and the gate parameters alone switch nothing on.
    monkeypatch.setattr(base, "build_incommuter_frames", partial(
        build_incommuter_frames, origin_weights=None, gate_beta=-0.3, gate_capacity_exponent=2.0, home_random_seed=1))
    cases = base._straight_line_cases()
    for name, frames in cases.items():
        assert base._frames_digest(base._without_plan_columns(frames)) == base._BASE_COMMIT_DIGESTS[name], name
    off = home_choice.real_home_case(origin_weights=None, home_random_seed=1)
    assert base._frames_digest(off) == _REAL_HOME_DIGESTS
    if sys.platform == "win32":     # the pinned frames themselves hold on the platform they were written on
        base.test_the_straight_line_model_reproduces_the_base_commit_frames_exactly(cases)


def test_the_direct_way_has_no_effect_without_network_times_or_without_real_homes():
    from tests import test_incommuters as base

    # Real homes, rule of thumb (gate_time_model straight_line_speed passes no lookup): the frames pinned below.
    frames = home_choice.real_home_case(direct_home_work_time_enabled=True)
    assert base._frames_digest(frames) == _REAL_HOME_DIGESTS
    # No real homes, rule of thumb.
    frames = base._gt_frames({">=10": {"pt": 0.5, "car": 0.5}}, direct_home_work_time_enabled=True)
    assert base._frames_digest(base._without_plan_columns(frames)) == base._BASE_COMMIT_DIGESTS["mixed"]


def test_home_choice_off_leaves_the_main_generator_where_it_was(tmp_path):
    # Switched on, the homes no longer come from the main generator, so its next draw differs; a second generator
    # consumed with the switch off would show here too.
    states = []
    for kwargs in ({}, dict(home_random_seed=99), _on(tmp_path)):
        rng = np.random.default_rng(5)
        home_choice.frames(rng=rng, **kwargs)
        states.append(rng.bit_generator.state["state"]["state"])
    assert states[0] == states[1] != states[2]


def test_home_choice_moves_homes_towards_work(tmp_path):
    off, on = home_choice.frames(), home_choice.frames(**_on(tmp_path))
    km = [_km(home_choice.points(r, 0), home_choice.points(r, 1))[(r["validation"]["ars5"] == "03241").to_numpy()]
          for r in (off, on)]
    assert km[0].mean() > 40.0 and km[1].mean() < 22.0      # 46 km and 16 km away; shares 0.9 of either
    for frames in (off, on):
        assert frames["validation"]["ars5"].value_counts().to_dict() == {"03241": 200, "09162": 40}
    pd.testing.assert_series_equal(off["persons"]["work_location_id"], on["persons"]["work_location_id"])
    # The person without a Gemeinde in the ring keeps the gate of its Kreis and starts there.
    far = (off["validation"]["ars5"] == "09162").to_numpy()
    pd.testing.assert_frame_equal(off["validation"][far], on["validation"][far])
    assert (on["validation"].loc[far, "entry_kind"] == "road_gate").all()
    # The home does not depend on the state of the main generator, only on its own seed and the workplaces.
    again = home_choice.frames(**_on(tmp_path))
    np.testing.assert_array_equal(home_choice.points(on, 0), home_choice.points(again, 0))
    other = home_choice.frames(**{**_on(tmp_path), "home_random_seed": 12})
    assert (home_choice.points(on, 0) != home_choice.points(other, 0)).any()


def test_the_gate_follows_the_home_and_the_report_counts_the_detours(tmp_path):
    # A flat slope, so that some persons do take the far gate and there are detours to count.
    off, on = home_choice.frames(), home_choice.frames(gate_beta=-0.05, **_on(tmp_path))
    real = (on["validation"]["ars5"] == "03241").to_numpy()
    share_direct = [(r["validation"].loc[real, "gate_id"] == "g_direct").mean() for r in (off, on)]
    assert share_direct[0] < 0.65 and share_direct[1] > 0.85
    home, work = home_choice.points(on, 0)[real], home_choice.points(on, 1)[real]
    gate = np.array([home_choice.GATES[g] for g in on["validation"].loc[real, "gate_id"]])
    detour = (_km(home, gate) + _km(gate, work)) / np.maximum(_km(home, work), 1.0)
    assert (detour > 1.5).any()
    report = on["home_choice"]
    assert set(report) == {"official", "fitted", "rule_only", "far", "detour_share_above_1_5"}
    assert report["detour_share_above_1_5"] == pytest.approx((detour > 1.5).mean())
    assert report["official"] + report["fitted"] == 200 and report["far"] == 40 and report["rule_only"] == 0
    assert "home_choice" not in off


def test_the_detour_share_is_null_without_a_driver_with_a_real_home(tmp_path):
    for frames in (home_choice.frames(modes={"pt": 1.0}, **_on(tmp_path)),
                   home_choice.frames(sampling_rate=1e-7, **_on(tmp_path))):
        assert frames["home_choice"]["detour_share_above_1_5"] is None
    assert frames["home_choice"] == {"official": 0, "fitted": 0, "rule_only": 0, "far": 0,
                                     "detour_share_above_1_5": None}


def test_realised_workplace_decides_after_the_pool_fallback(tmp_path):
    # 03103 has no workplace, so the draw falls back to the only workplace, in 03102 (12-digit key). The table sends
    # homes of 03102 to NEAR and homes of the requested 03103 to OUTER.
    frames = home_choice.frames(flows=(("03241", "03103", 500),), zgb_work=home_choice.workplaces(("031020000000",)),
                                **_on(tmp_path))
    assert (home_choice.points(frames, 0) == home_choice.NEAR).all()
    assert frames["home_choice"]["official"] == len(frames["persons"]) == 50


@pytest.mark.parametrize("work", [
    home_choice.workplaces(("0310200000",)),
    home_choice.workplaces(("03102000", "03102000"))])
def test_an_unknown_municipality_key_or_a_repeated_workplace_id_raises(tmp_path, work):
    with pytest.raises(ValueError, match="commune_id|location_id"):
        home_choice.frames(flows=(("03241", "03102", 500),), zgb_work=work, **_on(tmp_path))


def test_transit_person_keeps_the_station(tmp_path):
    off = home_choice.frames(modes={"pt": 1.0})
    on = home_choice.frames(modes={"pt": 1.0}, **_on(tmp_path))
    val, home = on["validation"], home_choice.points(on, 0)
    far = (val["ars5"] == "09162").to_numpy()
    assert (val["mode"] == "pt").all()
    # Without a real home: the station, its entry and the Kreis gate as with the switch off.
    assert (val.loc[far, "entry_kind"] == "rail_station").all()
    assert (home[far] == home_choice.STATIONS["09162"]).all()
    pd.testing.assert_frame_equal(off["validation"][far], val[far])
    # With a real home: the home replaces the station point, as before, and the gate follows the home.
    assert (val.loc[~far, "entry_kind"] == "real_origin").all()
    assert {tuple(p) for p in home[~far]} == {home_choice.NEAR, home_choice.OUTER}
    assert (val.loc[~far, "gate_id"] == "g_direct").mean() > 0.85


def test_every_later_step_sees_the_gate_drawn_from_the_home(tmp_path):
    frames = home_choice.frames(**_on(tmp_path))
    first = frames["trips"][frames["trips"]["trip_index"] == 0]
    home, work = home_choice.points(frames, 0), home_choice.points(frames, 1)
    gate = np.array([home_choice.GATES[g] for g in frames["validation"]["gate_id"]])
    # gate speed 30 km/h and the routed detour factor, the arguments' defaults
    travel_s = (_km(home, gate) + _km(gate, work)) * 1.3 / 30.0 * 3600.0
    np.testing.assert_allclose(first["departure_time"], np.maximum(8 * 3600.0 - travel_s, 0.0))


def test_a_region_smaller_than_the_table_draws_without_an_error(tmp_path):
    # Only 03101 in the region: 03102 becomes an external home Kreis without table rows, and OUTER (46 km from this
    # region) leaves the ring although the table lists it.
    region = box(600000, 5800000, 610000, 5805000)
    flows = (("03241", "03101", 1000), ("03102", "03101", 500))
    frames = home_choice.frames(flows=flows, zgb_kreise={"03101"}, zgb_polygon=region, **_on(tmp_path))
    assert frames["home_choice"]["rule_only"] == 50
    assert frames["home_choice"]["official"] == 100
    near = (frames["validation"]["ars5"] == "03241").to_numpy()
    assert (home_choice.points(frames, 0)[near] == home_choice.NEAR).all()
    # The whole region of the table with a polygon that does not fit it stays an error.
    with pytest.raises(ValueError, match="outside the ring"):
        home_choice.frames(flows=flows, zgb_polygon=region, **_on(tmp_path))


def test_a_region_without_any_table_row_uses_the_rule_only(tmp_path):
    work = home_choice.workplaces(("03101000",)).assign(commune_id="03999000")
    frames = home_choice.frames(flows=(("03241", "03999", 500),), zgb_kreise={"03999"}, zgb_work=work,
                                **_on(tmp_path))
    assert frames["home_choice"]["rule_only"] == 50


@pytest.mark.parametrize("missing", [dict(real_origin=False), dict(home_random_seed=None)])
def test_the_home_choice_needs_real_homes_and_its_own_seed(tmp_path, missing):
    with pytest.raises(ValueError, match="origin_weights"):
        home_choice.frames(**{**_on(tmp_path), **missing})


def test_the_municipality_key_of_a_landkreis_drops_the_association_block():
    # Keys of Landkreise: the digits 6 to 9 name the association and the last three the Gemeinde, both not zero, so a
    # wrong slice shows; the key of a kreisfreie Stadt (zeros only) would hide it.
    work = pd.DataFrame({"location_id": ["a", "b", "c"],
                         "commune_id": ["031510009009", "031545402008", "03151009"]})
    assert _workplace_ags8(["b", "a", "c", "a"], work).tolist() == ["03154008", "03151009", "03151009", "03151009"]


def test_workplace_keys_the_table_does_not_know_stop_the_stage(tmp_path):
    # A drifted key format: the workplaces exist, the table has no row for their Gemeinde.
    work = home_choice.workplaces(("03101000", "03102000")).assign(commune_id=["03101000", "031020009009"])
    flows = (("03241", "03101", 1000), ("03241", "03102", 1000), ("09162", "03101", 4000))
    with pytest.raises(RuntimeError, match="home_rule_only_max_share"):
        home_choice.frames(flows=flows, zgb_work=work, **_on(tmp_path))
    frames = home_choice.frames(flows=flows, zgb_work=work, home_rule_only_max_share=0.5, **_on(tmp_path))
    assert frames["home_choice"]["rule_only"] == 100


def test_a_region_cut_to_one_kreis_may_have_most_homes_in_its_former_neighbours(tmp_path):
    frames = home_choice.frames(flows=(("03241", "03101", 1000), ("03102", "03101", 3000)), zgb_kreise={"03101"},
                                **_on(tmp_path))
    assert (frames["home_choice"]["rule_only"], frames["home_choice"]["official"] > 0) == (300, True)
