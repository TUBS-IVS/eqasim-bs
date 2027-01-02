"""The portal stages: declared keys, the OFF pass-through, the execute() wiring and the end-to-end chain
through the pure entry point ``build_portal_trips`` (eqasim-bs#442)."""
import json
import logging
import os

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

from braunschweig.data.cordon.gate_times import GateTimes
from braunschweig.data.transit.router_cache import PrefetchRouter
from braunschweig.data.transit.schedule import RouteInfo, Schedule
from braunschweig.synthesis.portal_trips import anchors as anchors_stage
from braunschweig.synthesis.portal_trips import classification
from braunschweig.synthesis.portal_trips import config_keys as keys
from braunschweig.synthesis.portal_trips import stage, trips_final
from braunschweig.synthesis.portal_trips.rewrite import PORTAL_LEG_COLUMN
from tests.pt_router_fake import FakeRouter

CRS = "EPSG:25832"


class _RecordingConfigureContext:
    def __init__(self, values=None):
        self.calls, self.stages, self._values = {}, [], values or {}

    def config(self, key, default=None, **kwargs):
        self.calls[key] = default
        return self._values.get(key, default)

    def stage(self, name, alias=None, **kwargs):
        self.stages.append(name)


def test_configure_declares_the_portal_keys_and_the_inputs():
    context = _RecordingConfigureContext({"cordon_enabled": True})
    stage.configure(context)
    for key in (keys.KEY_ENABLED, keys.KEY_MAX_ROUTABLE_DISTANCE_M, keys.KEY_EXTERNAL_POINT_DISTANCE_TOLERANCE,
                keys.KEY_MODE_SUBSTITUTION_WARN_SHARE, keys.KEY_FALLBACK_WARN_SHARE, "random_seed",
                "cordon_network_buffer_fraction", keys.KEY_PT_GATE_MODES, keys.KEY_GATE_SERVICE_WINDOW_S,
                keys.KEY_GATE_CANDIDATES, keys.KEY_SHIFT_WINDOW_S, keys.KEY_SHIFT_STEP_S, keys.KEY_MIN_STAY_S,
                keys.KEY_NO_CONNECTION_WARN_SHARE, "matsim_threads", "processes"):
        assert key in context.calls
    assert context.calls[keys.KEY_FALLBACK_WARN_SHARE] == keys.DEFAULT_FALLBACK_WARN_SHARE
    assert context.calls[keys.KEY_GATE_CANDIDATES] == keys.DEFAULT_GATE_CANDIDATES
    assert context.calls[keys.KEY_NO_CONNECTION_WARN_SHARE] == keys.DEFAULT_NO_CONNECTION_WARN_SHARE
    for name in (stage.TRIPS_STAGE, "synthesis.population.enriched", "synthesis.population.spatial.home.locations",
                 "synthesis.population.spatial.primary.locations", "braunschweig.synthesis.cordon_gates",
                 "braunschweig.data.cordon_network", "braunschweig.data.external_secondary_points",
                 "data.spatial.municipalities", "matsim.scenario.supply.processed",
                 "matsim.scenario.supply.gtfs", "matsim.runtime.eqasim", "matsim.runtime.java"):
        assert name in context.stages
    # The sampled frame lacks the availability columns the mode check needs.
    assert "synthesis.population.sampled" not in context.stages


def test_configure_declares_the_cut_timetable_stage():
    # #574: the pt gate check routes on the cut timetable, so its stage is an input of the portal stage.
    context = _RecordingConfigureContext({"cordon_enabled": True})
    stage.configure(context)
    assert "braunschweig.data.transit.cut_schedule" in context.stages


def test_configure_rejects_portal_on_without_the_cordon():
    with pytest.raises(ValueError, match="cordon_enabled"):
        stage.configure(_RecordingConfigureContext({"cordon_enabled": False}))


def test_configure_rejects_portal_on_with_the_entd_trip_source():
    """ADR-0183: the ENTD source runs no plan repair, so it has no is_synthetic_closure flag to read."""
    with pytest.raises(ValueError, match="is_synthetic_closure"):
        stage.configure(_RecordingConfigureContext({"cordon_enabled": True,
                                                    "braunschweig.population.popsim.source": "entd"}))


def test_configure_rejects_an_invalid_fallback_share():
    with pytest.raises(ValueError, match=keys.KEY_FALLBACK_WARN_SHARE.replace(".", r"\.")):
        stage.configure(_RecordingConfigureContext({"cordon_enabled": True, keys.KEY_FALLBACK_WARN_SHARE: 0.0}))


def test_configure_off_declares_only_the_flag_and_the_trips_stage():
    context = _RecordingConfigureContext({keys.KEY_ENABLED: False})
    stage.configure(context)
    assert context.stages == [stage.TRIPS_STAGE]
    assert set(context.calls) == {keys.KEY_ENABLED}


def test_thin_stages_return_the_two_frames_of_the_core_stage():
    payload = {"trips": pd.DataFrame({"person_id": [1]}), "anchors": pd.DataFrame({"person_id": []}), "report": {}}

    class _Context:
        def stage(self, name):
            assert name == "braunschweig.synthesis.portal_trips.stage"
            return payload

        def config(self, key):
            raise AssertionError(key)

    assert trips_final.execute(_Context()) is payload["trips"]
    assert anchors_stage.execute(_Context()) is payload["anchors"]


def test_thin_stages_declare_the_core_stage():
    for module in (trips_final, anchors_stage):
        context = _RecordingConfigureContext()
        module.configure(context)
        assert context.stages == ["braunschweig.synthesis.portal_trips.stage"]


def test_validate_token_is_a_stable_structured_token():
    on = _RecordingConfigureContext({keys.KEY_ENABLED: True})
    token = stage.validate(on)
    assert token == stage.validate(on)
    assert token["format"] == 2 and token["modules"]
    assert token["walking"] == {"speed_m_s": 1.25, "detour_factor": 1.3}
    assert "walking" not in stage.validate(_RecordingConfigureContext({keys.KEY_ENABLED: False}))


def test_execute_off_passes_the_trips_frame_through_unchanged():
    trips = pd.DataFrame({"person_id": [1]})

    class _Context:
        def config(self, key):
            assert key == keys.KEY_ENABLED
            return False

        def stage(self, name):
            assert name == stage.TRIPS_STAGE
            return trips

    result = stage.execute(_Context())
    assert result["trips"] is trips and len(result["anchors"]) == 0 and result["report"] == {"enabled": False}


# --------------------------------------------------------------------------------------------------
# Pure entry point
# --------------------------------------------------------------------------------------------------

GATE_SETTINGS = {"n_candidates": 5, "max_extra_detour_m": 10000.0, "service_window_s": 3600.0, "shift_window_s": 7200.0, "shift_step_s": 1800.0,
                 "min_stay_s": 1800.0, "no_connection_warn_share": 0.05, "latest_arrival_s": None}


def _router(connects=lambda identifier: True, calls=None):
    """A fake batch router with real-shape frames; a task connects when ``connects(identifier)``.

    Every leg boards and alights at hbf, a stop of the cut timetable (as the real router on the cut timetable
    does). A non-connecting task gets an access walk beyond the walk bound, so the real ``connection_mask`` (not
    the fake) rejects it.
    """
    def router(tasks):
        if calls is not None:
            calls.append(tasks.copy())
        ids = tasks["identifier"].tolist()
        trips = pd.DataFrame({"identifier": ids, "is_only_walk": 0,
                              "access_distance_km": [0.3 if connects(i) else 99.0 for i in ids],
                              "egress_distance_km": 0.3, "transfer_distance_km": 0.0,
                              "total_walk_distance_km": 0.6})
        legs = pd.DataFrame({"identifier": ids, "leg_index": 0, "access_stop_id": "hbf", "egress_stop_id": "hbf"})
        return trips, legs
    return router


def _cut_of(schedule, routes=None):
    """The cut timetable of the fixture's pre-cut ``schedule``: each route keeps its two inside stops."""
    routes = schedule.routes if routes is None else routes
    kept = [RouteInfo(r.line_id, r.route_id, r.mode, r.stop_ids[:2], r.departure_offsets_s[:2], r.departures_s)
            for r in routes]
    return Schedule({stop: schedule.stops[stop] for r in kept for stop in r.stop_ids}, kept)


def _fixture():
    extent = box(0.0, 0.0, 50000.0, 50000.0)  # cut extent 50 x 50 km
    persons = pd.DataFrame({"person_id": [1, 2], "household_id": [10, 20], "car_availability": ["all", "none"],
                            "has_license": [True, False], "bicycle_availability": ["all", "all"],
                            "car_passenger_availability": ["some", "none"]})
    homes = gpd.GeoDataFrame({"household_id": [10, 20]}, geometry=[Point(25000.0, 25000.0), Point(25000.0, 25000.0)],
                             crs=CRS)
    work = gpd.GeoDataFrame({"person_id": [1], "location_id": ["EXT1"]}, geometry=[Point(200000.0, 25000.0)], crs=CRS)
    education = gpd.GeoDataFrame({"person_id": [], "location_id": []}, geometry=[], crs=CRS)
    # Person 1: the work leg has no reported distance (the sampler never sees it, the assigned location
    # decides); the return leg reports the 175 km the donor travelled. Person 2: a far leisure trip.
    trips = pd.DataFrame({
        "person_id": [1, 1, 2, 2], "trip_index": [0, 1, 0, 1],
        "preceding_purpose": ["home", "work", "home", "leisure"], "following_purpose": ["work", "home", "leisure", "home"],
        "mode": ["car", "car", "car", "car"], "euclidean_distance": [np.nan, 175000.0, 120000.0, 120000.0],
        "departure_time": [7 * 3600.0, 16 * 3600.0, 9 * 3600.0, 18 * 3600.0],
        "arrival_time": [9 * 3600.0, 18 * 3600.0, 11 * 3600.0, 20 * 3600.0],
        "is_synthetic_closure": [False] * 4,
    })
    gates = gpd.GeoDataFrame({"link_id": ["L1", "L2"], "capacity": [6000.0, 6000.0], "road_class": ["motorway", "motorway"],
                              "gate_id": ["gate_e", "gate_w"]},
                             geometry=[Point(50000.0, 25000.0), Point(0.0, 25000.0)], crs=CRS)
    links = gpd.GeoDataFrame({"link_id": ["L1", "L2"], "capacity": [6000.0, 6000.0], "road_class": ["motorway", "motorway"]},
                             geometry=[LineString([(49000.0, 25000.0), (51000.0, 25000.0)]),
                                       LineString([(-1000.0, 25000.0), (1000.0, 25000.0)])], crs=CRS)
    external = gpd.GeoDataFrame({"commune_id": ["EXT1", "EXT2"], "ewz": [100.0, 100.0]},
                                geometry=[Point(200000.0, 25000.0), Point(-100000.0, 25000.0)], crs=CRS)
    # hbf (inside, at home) has one route east (towards EXT1) and one west (towards EXT2), both from the inside
    # stop 'centre'; both run every 15 min. The cut timetable keeps centre -> hbf of each, so hbf is their exit.
    stops = {"centre": (20000.0, 25000.0), "hbf": (25000.0, 25000.0), "far": (80000.0, 25000.0),
             "west": (-30000.0, 25000.0)}
    departures = tuple(float(t) for t in range(0, 86400, 900))
    schedule = Schedule(stops, [
        RouteInfo("L_east", "r_east", "rail", ("centre", "hbf", "far"), (0.0, 0.0, 600.0), departures),
        RouteInfo("L_west", "r_west", "rail", ("centre", "hbf", "west"), (0.0, 0.0, 600.0), departures)])
    return dict(trips=trips, persons=persons, df_home=homes, df_work=work, df_education=education, gates=gates,
                links=links, external_points=external, schedule=schedule, cut_schedule=_cut_of(schedule),
                hub_stop_ids=set(), router=_router(), pt_gate_modes="all",
                gate_settings=dict(GATE_SETTINGS), cordon_polygon=extent,
                threshold_m=45000.0, tolerance=0.2, warn_share=0.1, fallback_warn_share=0.1, seed=7)


def test_build_portal_trips_makes_the_far_worker_and_the_far_leisure_trip_portal_trips():
    fixture = _fixture()
    out = stage.build_portal_trips(**fixture)
    trips, anchors, report = out["trips"], out["anchors"], out["report"]
    assert trips[PORTAL_LEG_COLUMN].tolist() == [True, True, True, True]
    assert trips["following_purpose"].tolist() == ["outside", "home", "outside", "home"]
    assert anchors["gate_id"].tolist() == ["gate_e", "hbf"]            # east towards EXT1, the rail exit for person 2
    assert anchors["mode"].tolist() == ["car", "pt"]                   # person 2 has neither car nor passenger seat
    assert report["n_stays"] == 2 and report["n_mode_substituted"] == 1
    assert report["n_stays_by_kind"] == {"road": 1, "pt": 1}
    # person 1: origin = home (25000, 25000), gate_e inside end (49000, 25000), assigned work (200000, 25000):
    # outside 151000 m, return proxy = origin -> inside 24000 m, so share_out = 151000 / (151000 + 24000) of the
    # 2 h return (the donor reported distance of 175 km plays no part).
    expected_reentry = 16 * 3600.0 + (200000.0 - 49000.0) / 175000.0 * 7200.0
    assert trips.loc[1, "departure_time"] == pytest.approx(expected_reentry)
    # The stage's classification agrees with the module it replaces a second pass of.
    home_xy = classification.person_home_xy(fixture["persons"], fixture["df_home"])
    primary = classification.primary_xy(fixture["df_work"], fixture["df_education"])
    expected_portal = classification.classify_portal_legs(
        stage.rewrite.recompute_chain_columns(fixture["trips"]), home_xy, primary, fixture["threshold_m"])
    assert report["n_portal_legs"] == int(expected_portal.sum()) == 2


def test_build_portal_trips_classifies_the_work_leg_by_the_assigned_location_not_the_fallback():
    report = stage.build_portal_trips(**_fixture())["report"]
    # The only primary leg (person 1's work leg) has NaN reported distance, so it can only have become a
    # portal leg through the assigned-location join: the PRIMARY path ran.
    assert report["n_primary_legs"] == 1
    assert report["n_primary_legs_assigned"] == 1
    assert report["n_primary_legs_reported_distance_fallback"] == 0
    assert report["n_external_point_drawn"] == 1               # person 2 only; person 1 points at the work location
    assert report["n_external_band_miss"] == 0
    assert report["n_origin_proxied_by_home"] == 0             # both outbound legs leave home


def _bound_fixture():
    """The base fixture plus persons 3 and 4 whose far leisure legs the diary's displacement bound judges.

    Person 3: home -> leisure (reported 60 km) -> home (reported 5 km): the bound is 0 + 5 km, the leg is no
    portal leg any more. Person 4: the way home has no reported distance (the synthetic closure): no bound,
    the reported 60 km stays and the leg is a portal leg. Person 2 (120 km out, 120 km back): the bound
    (120 km) is not smaller than the reported distance, nothing changes.
    """
    fixture = _fixture()
    fixture["persons"] = pd.concat([fixture["persons"], pd.DataFrame({
        "person_id": [3, 4, 5], "household_id": [30, 40, 50], "car_availability": ["all"] * 3,
        "has_license": [True] * 3, "bicycle_availability": ["all"] * 3,
        "car_passenger_availability": ["some"] * 3})], ignore_index=True)
    fixture["df_home"] = gpd.GeoDataFrame({"household_id": [10, 20, 30, 40, 50]},
                                          geometry=[Point(25000.0, 25000.0)] * 5, crs=CRS)
    # Person 5: a short shop trip whose own reported distance is missing (a bound exists, nothing to tighten).
    extra = pd.DataFrame({
        "person_id": [3, 3, 4, 4, 5, 5], "trip_index": [0, 1, 0, 1, 0, 1],
        "preceding_purpose": ["home", "leisure", "home", "leisure", "home", "shop"],
        "following_purpose": ["leisure", "home", "leisure", "home", "shop", "home"], "mode": ["car"] * 6,
        "euclidean_distance": [60000.0, 5000.0, 60000.0, np.nan, np.nan, 3000.0],
        "departure_time": [9 * 3600.0, 18 * 3600.0, 9 * 3600.0, 18 * 3600.0, 9 * 3600.0, 12 * 3600.0],
        "arrival_time": [10 * 3600.0, 19 * 3600.0, 10 * 3600.0, 19 * 3600.0, 10 * 3600.0, 13 * 3600.0],
        "is_synthetic_closure": [False] * 6})
    fixture["trips"] = pd.concat([fixture["trips"], extra], ignore_index=True)
    return fixture


def test_build_portal_trips_counts_the_days_that_start_with_a_morning_return():
    """Night shift days (issue #709): counted, never changed; a frame without the flag counts none."""
    plain = stage.build_portal_trips(**_bound_fixture())
    assert plain["report"]["n_persons_with_morning_return"] == 0
    fixture = _bound_fixture()
    trips = fixture["trips"]
    trips["is_morning_return"] = (trips["person_id"] == 4) & (trips["trip_index"] == 0)
    flagged = stage.build_portal_trips(**fixture)
    assert flagged["report"]["n_persons_with_morning_return"] == 1
    assert flagged["report"]["n_nonprimary_legs_without_bound_morning_return_days"] == 1   # person 4's leisure leg
    assert flagged["trips"].drop(columns="is_morning_return").equals(plain["trips"])


def _night_day_fixture(outside_before_work=False):
    """Person 1 works a night shift whose synthetic return home was moved to the morning by the real rule
    (``night_return.place_closures_in_the_morning``): work -> home, home -> shop, shop -> home, home -> work.
    Person 2 has an ordinary day home -> work -> home. Both live at (1000, 25000) and work at (48900, 25000), inside
    the region and 47.9 km apart, beyond the 45 km threshold. ``outside_before_work``: person 1's shop lies 120 km
    away (an outside stay) and the day goes on from the shop straight to work: work -> home, home -> shop,
    shop -> work."""
    from braunschweig.synthesis.shift_days import night_return

    fixture = _fixture()
    fixture["persons"]["car_availability"] = "all"
    fixture["persons"]["has_license"] = True
    fixture["df_home"] = gpd.GeoDataFrame({"household_id": [10, 20]},
                                          geometry=[Point(1000.0, 25000.0), Point(1000.0, 25000.0)], crs=CRS)
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [1, 2], "location_id": ["w", "w"]},
                                          geometry=[Point(48900.0, 25000.0), Point(48900.0, 25000.0)], crs=CRS)
    # home -> shop at 10:00, shop -> home, home -> own workplace (arrives 21:40), synthetic return 22:40-23:10
    night = pd.DataFrame({
        "person_id": [1] * 4, "trip_index": [0, 1, 2, 3], "departure_time": [36000.0, 39600.0, 76200.0, 81600.0],
        "arrival_time": [36600.0, 40200.0, 78000.0, 83400.0],
        "preceding_purpose": ["home", "shop", "home", "work"], "following_purpose": ["shop", "home", "work", "home"],
        "to_own_workplace": [False, False, True, False], "is_synthetic_closure": [False, False, False, True],
        "followed_by_dropped_leg": [False] * 4,
        "time_imputed": [False] * 4,
        "mode": ["car"] * 4, "euclidean_distance": [3000.0, 3000.0, np.nan, np.nan]})
    if outside_before_work:  # drop shop -> home: the far shop stay is followed by the final work leg
        night = night[night.trip_index != 1].assign(trip_index=[0, 1, 2], euclidean_distance=[120000.0, np.nan,
                                                                                                np.nan])
        night["preceding_purpose"] = ["home", "shop", "work"]
    night["is_first_trip"], night["is_last_trip"] = night.trip_index.eq(0), night.trip_index.eq(night.trip_index.max())
    reference = pd.DataFrame({"bin_start_min": [360, 375], "bin_end_min": [375, 390], "share": [0.5, 0.5]})
    night, outcomes = night_return.place_closures_in_the_morning(night, pd.Index([1]), reference,
                                                                 min_home_stay_s=300.0, random_seed=1)
    assert outcomes.set_index("person_id")["outcome"].to_dict() == {1: "moved"}
    ordinary = pd.DataFrame({
        "person_id": [2, 2], "trip_index": [0, 1], "departure_time": [7 * 3600.0, 16 * 3600.0],
        "arrival_time": [8 * 3600.0, 17 * 3600.0], "preceding_purpose": ["home", "work"],
        "following_purpose": ["work", "home"], "to_own_workplace": [True, False], "is_synthetic_closure": [False] * 2,
        "mode": ["car"] * 2, "euclidean_distance": [np.nan, 47900.0], "is_morning_return": [False] * 2})
    fixture["trips"] = pd.concat([night, ordinary], ignore_index=True).drop(
        columns=["is_first_trip", "is_last_trip", "to_own_workplace", "followed_by_dropped_leg", "time_imputed"])
    return fixture


def _activity_xy(out, fixture, person_id):
    """The coordinates of every activity of ``person_id`` in the portal output: home and work at the person's home
    and assigned workplace, an ``outside`` activity at its gate anchor."""
    trips = out["trips"][out["trips"]["person_id"] == person_id].sort_values("trip_index")
    purposes = [trips["preceding_purpose"].iloc[0]] + trips["following_purpose"].tolist()
    home = fixture["df_home"].geometry.iloc[0]
    work = fixture["df_work"].set_index("person_id").geometry.loc[person_id]
    anchors = out["anchors"][out["anchors"]["person_id"] == person_id].set_index("activity_index").geometry
    xy = []
    for index, purpose in enumerate(purposes):
        point = {"home": home, "work": work}.get(purpose)
        point = anchors.loc[index] if purpose == "outside" else point
        xy.append((round(point.x), round(point.y)) if point is not None else None)
    return purposes, xy


def test_a_night_day_starts_and_ends_at_the_same_workplace_after_the_portal_stage(caplog):
    """Issue #709: the final work leg of a day with a moved morning return is not turned into an outside leg, so
    the first and the last activity are the same assigned workplace and the day can repeat. An ordinary day with
    the same commute still leaves the area (positive control)."""
    fixture = _night_day_fixture()
    with caplog.at_level(logging.INFO):
        out = stage.build_portal_trips(**fixture)
    purposes, xy = _activity_xy(out, fixture, 1)
    assert purposes == ["work", "home", "shop", "home", "work"]
    assert xy[0] == xy[-1] == (48900, 25000)
    ordinary_purposes, ordinary_xy = _activity_xy(out, fixture, 2)
    assert ordinary_purposes == ["home", "outside", "home"]
    # the gate's inside point: gate_w (1000, 25000) or gate_e (49000, 25000), not the workplace (48900, 25000)
    assert ordinary_xy[1] in {(1000, 25000), (49000, 25000)} and ordinary_xy[0] == ordinary_xy[-1] == (1000, 25000)
    assert set(out["anchors"]["person_id"]) == {2}                   # the night day has no gate activity
    report = out["report"]
    assert report["n_night_days_final_work_leg_kept_inside"] == 1 and report["n_persons_with_morning_return"] == 1
    assert report["n_stays"] == 1
    assert [r for r in caplog.records if "kept at the assigned workplace" in r.getMessage()]


def test_an_outside_stay_right_before_the_final_work_leg_of_a_night_day_returns_to_the_workplace():
    """Issue #709: the shop stay beyond the threshold right before the final work leg stays an outside stay, and the
    kept final work leg becomes its return leg, so the day still starts and ends at the same assigned workplace
    (the one-workplace rule for the first and the last activity) and the rule is counted once."""
    fixture = _night_day_fixture(outside_before_work=True)
    out = stage.build_portal_trips(**fixture)
    purposes, xy = _activity_xy(out, fixture, 1)
    assert purposes == ["work", "home", "outside", "work"]
    assert xy[0] == xy[-1] == (48900, 25000) and xy[1] == (1000, 25000)
    night_trips = out["trips"][out["trips"]["person_id"] == 1]
    assert len(night_trips) == 3                                          # no leg lost or added
    assert len(out["anchors"][out["anchors"]["person_id"] == 1]) == 1     # the shop's gate activity only
    report = out["report"]
    assert report["n_night_days_final_work_leg_kept_inside"] == 1 and report["n_persons_with_morning_return"] == 1
    assert report["n_stays"] == 2                                         # the shop stay and person 2's commute


def test_build_portal_trips_reports_the_displacement_bound_and_keeps_the_primary_path(caplog):
    with caplog.at_level(logging.INFO):
        out = stage.build_portal_trips(**_bound_fixture())
    report = out["report"]
    # Non-primary legs that can be bounded: the leisure legs of persons 2, 3 and 4 (person 1's legs are the
    # work leg, assigned location, and the way home).
    # (plus person 5's shop leg: own distance missing).
    assert report["n_nonprimary_legs"] == 4
    assert report["n_nonprimary_legs_bounded"] == 1                  # person 3 only
    assert report["n_portal_legs_lost_through_bound"] == 1           # person 3: reported 60 km > 45 km, bounded 5 km
    assert report["n_nonprimary_legs_without_bound"] == 1            # person 4: NaN way home (own distance known)
    assert report["n_nonprimary_legs_without_reported_distance"] == 1   # person 5: neither bounded nor unbounded
    # Portal legs: person 1 (work, assigned 175 km), person 2 (120 km), person 4 (60 km, unbounded) - not person 3.
    assert report["n_portal_legs"] == 3 and report["n_stays"] == 3
    assert out["trips"].loc[out["trips"]["person_id"] == 3, "following_purpose"].tolist() == ["leisure", "home"]
    records = [record for record in caplog.records if "displacement bound" in record.getMessage()]
    assert len(records) == 1 and records[0].levelno == logging.INFO
    message = records[0].getMessage()
    assert "bounded 1/4 (25.0%)" in message and "lose portal status through the bound 1" in message
    assert "without a usable bound 1/4 (25.0%" in message
    assert "without a reported distance 1/4 (25.0%" in message


def test_build_portal_trips_draws_the_external_point_at_the_bounded_distance():
    fixture = _fixture()
    # One person: a leisure leg reported at 120 km whose way home is 80 km (bound 80 km). The only external
    # commune lies 80 km east of the home, i.e. inside the 80 km band but outside the 120 km band: the point
    # is drawn in band only if the BOUNDED distance drives the draw.
    fixture["trips"] = pd.DataFrame({
        "person_id": [1, 1], "trip_index": [0, 1], "preceding_purpose": ["home", "leisure"],
        "following_purpose": ["leisure", "home"], "mode": ["car", "car"],
        "euclidean_distance": [120000.0, 80000.0], "departure_time": [9 * 3600.0, 18 * 3600.0],
        "arrival_time": [11 * 3600.0, 20 * 3600.0], "is_synthetic_closure": [False, False]})
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [], "location_id": []}, geometry=[], crs=CRS)
    fixture["external_points"] = gpd.GeoDataFrame({"commune_id": ["EXT3"], "ewz": [100.0]},
                                                  geometry=[Point(105000.0, 25000.0)], crs=CRS)
    report = stage.build_portal_trips(**fixture)["report"]
    assert report["n_stays"] == 1 and report["n_nonprimary_legs_bounded"] == 1
    assert report["n_external_point_drawn"] == 1 and report["n_external_band_miss"] == 0


def test_build_portal_trips_leaves_near_trips_untouched():
    fixture = _fixture()
    fixture["trips"]["euclidean_distance"] = [np.nan, np.nan, 10000.0, 10000.0]
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [1], "location_id": ["w"]}, geometry=[Point(30000.0, 25000.0)],
                                          crs=CRS)
    out = stage.build_portal_trips(**fixture)
    assert not out["trips"][PORTAL_LEG_COLUMN].any() and len(out["anchors"]) == 0
    assert out["report"]["n_stays"] == 0 and out["report"]["n_primary_legs_assigned"] == 1
    pd.testing.assert_frame_equal(out["trips"].drop(columns=[PORTAL_LEG_COLUMN]),
                                  fixture["trips"].pipe(stage.rewrite.recompute_chain_columns))


def test_build_portal_trips_does_not_require_a_trip_key_column():
    fixture = _fixture()
    assert "trip_key" not in fixture["trips"].columns
    assert "trip_key" not in stage.REQUIRED_TRIP_COLUMNS
    stage.build_portal_trips(**fixture)


def test_build_portal_trips_rejects_a_trips_frame_without_a_required_column():
    fixture = _fixture()
    fixture["trips"] = fixture["trips"].drop(columns=["euclidean_distance"])
    with pytest.raises(ValueError, match="euclidean_distance"):
        stage.build_portal_trips(**fixture)


def test_build_portal_trips_raises_when_every_primary_leg_used_the_reported_distance():
    fixture = _fixture()
    # No assigned work location at all: the join is "broken", the single work leg falls back to its
    # reported distance (120 km here so that it would still look plausible).
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [], "location_id": []}, geometry=[], crs=CRS)
    fixture["trips"].loc[0, "euclidean_distance"] = 120000.0
    with pytest.raises(ValueError, match="reported-distance fallback"):
        stage.build_portal_trips(**fixture)


def test_build_portal_trips_counts_a_partial_fallback_and_keeps_the_drawn_point_for_the_fallback_person(caplog):
    fixture = _fixture()
    # Person 3 works far away per the donor, but has no assigned work location (a fallback person).
    fixture["persons"] = pd.concat([fixture["persons"], pd.DataFrame({
        "person_id": [3], "household_id": [30], "car_availability": ["all"], "has_license": [True],
        "bicycle_availability": ["all"], "car_passenger_availability": ["some"]})], ignore_index=True)
    fixture["df_home"] = gpd.GeoDataFrame({"household_id": [10, 20, 30]},
                                          geometry=[Point(25000.0, 25000.0)] * 3, crs=CRS)
    extra = pd.DataFrame({
        "person_id": [3, 3], "trip_index": [0, 1], "preceding_purpose": ["home", "work"],
        "following_purpose": ["work", "home"], "mode": ["car", "car"], "euclidean_distance": [120000.0, 120000.0],
        "departure_time": [7 * 3600.0, 16 * 3600.0], "arrival_time": [9 * 3600.0, 18 * 3600.0],
        "is_synthetic_closure": [False, False]})
    fixture["trips"] = pd.concat([fixture["trips"], extra], ignore_index=True)
    with caplog.at_level(logging.INFO):
        out = stage.build_portal_trips(**fixture)
    report = out["report"]
    assert report["n_primary_legs"] == 2 and report["n_primary_legs_reported_distance_fallback"] == 1
    assert report["n_stays"] == 3
    # Person 3 keeps a DRAWN point (EXT2 is the only commune in the 96-144 km band around the home).
    assert report["n_external_point_drawn"] == 2
    assert any("reported-distance fallback 1 (50.0%" in message for message in caplog.messages)
    # 50 % exceeds the 10 % warning share, so the rate is surfaced as a WARNING.
    assert any(record.levelno == logging.WARNING and "reported-distance fallback" in record.getMessage()
               for record in caplog.records)


def test_build_portal_trips_warns_when_the_external_band_is_missed_too_often(caplog):
    fixture = _fixture()
    fixture["external_points"] = gpd.GeoDataFrame(
        {"commune_id": ["EXT1", "EXT2"], "ewz": [100.0, 100.0]},
        geometry=[Point(200000.0, 25000.0), Point(-200000.0, 25000.0)], crs=CRS)
    with caplog.at_level(logging.INFO):
        report = stage.build_portal_trips(**fixture)["report"]
    assert report["n_external_band_miss"] == 1 and report["n_external_point_drawn"] == 1
    assert any(record.levelno == logging.WARNING and "outside the distance band" in record.getMessage()
               for record in caplog.records)


def _force_degenerate_shares(monkeypatch):
    """Make the real timing functions flag every stay as degenerate, to exercise the report and log wiring."""
    real_outbound, real_reentry = stage._timing.outbound_arrivals, stage._timing.reentry_times

    def outbound(*args, **kwargs):
        result = real_outbound(*args, **kwargs)
        result["outbound_share_degenerate"] = True
        return result

    def reentry(*args, **kwargs):
        result = real_reentry(*args, **kwargs)
        result["share_degenerate"] = result["has_return"]
        return result

    monkeypatch.setattr(stage._timing, "outbound_arrivals", outbound)
    monkeypatch.setattr(stage._timing, "reentry_times", reentry)


def test_build_portal_trips_times_the_stays_by_the_synthetic_geometry_and_reports_the_shares():
    report = stage.build_portal_trips(**_fixture())["report"]
    # Neither the work leg (no reported distance) nor the 120 km leisure leg (125 km outside) needs a cap any more.
    assert report["n_return_share_degenerate"] == 0 and report["n_outbound_share_degenerate"] == 0
    assert "n_share_out_capped" not in report and "n_outbound_share_capped" not in report
    # person 1: share_out = 151000 / 175000; person 2: the rail exit sits at home (= the return proxy), so the
    # whole return leg is outside (share 1). Median of the two = their mean.
    assert report["return_share_out_median"] == pytest.approx((151000.0 / 175000.0 + 1.0) / 2.0)


def test_build_portal_trips_timing_ignores_the_reported_distance_of_the_return_leg():
    reference = stage.build_portal_trips(**_fixture())["trips"]
    for reported in (np.nan, 0.0, 1000.0):
        fixture = _fixture()
        fixture["trips"].loc[1, "euclidean_distance"] = reported      # person 1's return leg
        trips = stage.build_portal_trips(**fixture)["trips"]
        assert trips.loc[1, "departure_time"] == pytest.approx(reference.loc[1, "departure_time"])


def test_build_portal_trips_shortens_the_outbound_leg_to_the_inside_share():
    # Person 1's outbound (work) leg departs 07:00 and arrives 09:00 (7200 s) at the far workplace. Derivation:
    # origin = home (25000, 25000), gate_e inside end (49000, 25000), work (200000, 25000) ->
    # share_in = 24000 / (24000 + 151000) = 24 / 175, arrival = 25200 + 7200 * 24 / 175 s. Its reported distance is
    # NaN in the fixture and plays no part. Person 2's gate is the rail exit at home -> inside distance 0 ->
    # share 0 -> the leg arrives at its departure 09:00 (zero duration).
    out = stage.build_portal_trips(**_fixture())
    assert out["trips"].loc[0, "arrival_time"] == pytest.approx(25200.0 + 7200.0 * 24000.0 / 175000.0)
    assert out["trips"].loc[2, "arrival_time"] == 9 * 3600.0
    # plan times stay monotonic: every leg arrives after it departs and before the next one departs
    trips = out["trips"]
    assert (trips["arrival_time"] >= trips["departure_time"]).all()
    assert (trips["activity_duration"].dropna() >= 0).all()


def test_build_portal_trips_warns_when_the_share_splits_are_degenerate_too_often(monkeypatch, caplog):
    _force_degenerate_shares(monkeypatch)
    with caplog.at_level(logging.INFO):
        report = stage.build_portal_trips(**_fixture())["report"]
    assert report["n_return_share_degenerate"] == 2 and report["n_outbound_share_degenerate"] == 2
    for label in ("return share degenerate", "outbound share degenerate"):
        records = [record for record in caplog.records if label in record.getMessage()]
        assert len(records) == 1 and records[0].levelno == logging.WARNING     # 100 % above the 10 % warn share
        assert "2/2 (100.00%; warn above 10%)" in records[0].getMessage()
    caplog.clear()
    fixture = _fixture()
    fixture["fallback_warn_share"] = 1.0                                       # not exceeded: INFO only
    with caplog.at_level(logging.INFO):
        stage.build_portal_trips(**fixture)
    records = [record for record in caplog.records if "share degenerate" in record.getMessage()]
    assert len(records) == 2 and all(record.levelno == logging.INFO for record in records)


def test_build_portal_trips_logs_the_median_return_share(caplog):
    with caplog.at_level(logging.INFO):
        stage.build_portal_trips(**_fixture())
    records = [record for record in caplog.records if "return share degenerate" in record.getMessage()]
    assert len(records) == 1 and "0/2 (0.00%" in records[0].getMessage()
    assert "median share outside 0.93" in records[0].getMessage()


def test_build_portal_trips_warns_when_the_origin_is_proxied_by_home_too_often(caplog):
    fixture = _fixture()
    # Person 2 now leaves a shop (a secondary activity) for the far leisure trip: home stands in for it.
    extra = pd.DataFrame({
        "person_id": [2], "trip_index": [0], "preceding_purpose": ["home"], "following_purpose": ["shop"],
        "mode": ["car"], "euclidean_distance": [1000.0], "departure_time": [7 * 3600.0],
        "arrival_time": [7.5 * 3600.0], "is_synthetic_closure": [False]})
    trips = fixture["trips"].copy()
    trips.loc[trips["person_id"] == 2, "trip_index"] += 1
    trips.loc[(trips["person_id"] == 2) & (trips["trip_index"] == 1), "preceding_purpose"] = "shop"
    fixture["trips"] = pd.concat([trips, extra], ignore_index=True)
    with caplog.at_level(logging.INFO):
        report = stage.build_portal_trips(**fixture)["report"]
    assert report["n_origin_proxied_by_home"] == 1
    proxied = [record for record in caplog.records if "origin proxied by home" in record.getMessage()]
    assert len(proxied) == 1 and proxied[0].levelno == logging.WARNING
    assert "1/2 (50.00%" in proxied[0].getMessage()


def test_build_portal_trips_reports_missing_licences_and_unknown_donor_modes():
    fixture = _fixture()
    fixture["persons"].loc[0, "has_license"] = np.nan
    fixture["trips"].loc[2, "mode"] = "ride_hailing"
    report = stage.build_portal_trips(**fixture)["report"]
    assert report["n_stay_persons_missing_license"] == 1
    assert report["n_unknown_donor_mode"] == 1
    assert report["unknown_donor_modes"] == {"ride_hailing": 1}


# --------------------------------------------------------------------------------------------------
# Origin of the outbound leg
# --------------------------------------------------------------------------------------------------

def test_origin_is_the_assigned_primary_location_when_the_outbound_leg_leaves_work_or_education():
    trips = pd.DataFrame({
        "person_id": [1, 1, 2, 2, 3, 3, 4, 4, 5],
        "trip_index": [0, 1, 0, 1, 0, 1, 0, 1, 0],
        "preceding_purpose": ["home", "work", "home", "shop", "home", "work", "home", "education", "home"],
        "following_purpose": ["work", "leisure", "shop", "leisure", "work", "leisure", "education", "leisure", "leisure"]})
    stays = pd.DataFrame({"person_id": [1, 2, 3, 4, 5], "outbound_trip_index": [1, 1, 1, 1, 0],
                          "return_trip_index": [np.nan] * 5, "n_removed_legs": [0] * 5})
    home_xy = pd.DataFrame({"x": [0.0] * 5, "y": [0.0] * 5}, index=pd.Index([1, 2, 3, 4, 5], name="person_id"))
    primary = {"work": pd.DataFrame({"x": [1000.0, np.nan], "y": [2000.0, np.nan]},
                                    index=pd.Index([1, 3], name="person_id")),
               "education": pd.DataFrame({"x": [3000.0], "y": [4000.0]}, index=pd.Index([4], name="person_id"))}
    outbound_positions = stage._trip_row_positions(trips, stays["person_id"], stays["outbound_trip_index"])
    origins, n_proxied = stage._origin_xy_for_stays(trips, stays, home_xy, primary, outbound_positions)
    assert origins.tolist() == [[1000.0, 2000.0],    # leaves an assigned work location
                                [0.0, 0.0],          # leaves a shop: home proxy
                                [0.0, 0.0],          # leaves work without a finite location: home proxy
                                [3000.0, 4000.0],    # leaves an assigned education location
                                [0.0, 0.0]]          # leaves home: the true origin
    assert n_proxied == 2                            # shop and the work leg without a location


# --------------------------------------------------------------------------------------------------
# Timetable-aware gates and the no-connection chain (#465)
# --------------------------------------------------------------------------------------------------

def test_configure_rejects_invalid_timetable_gate_settings():
    with pytest.raises(ValueError, match=keys.KEY_GATE_CANDIDATES.replace(".", r"\.")):
        stage.configure(_RecordingConfigureContext({"cordon_enabled": True, keys.KEY_GATE_CANDIDATES: 0}))


def test_a_connected_pt_stay_takes_the_primary_path_without_a_warning(caplog):
    calls = []
    fixture = _fixture()
    fixture["router"] = _router(calls=calls)
    with caplog.at_level("INFO", logger=stage.logger.name):
        report = stage.build_portal_trips(**fixture)["report"]
    assert report["n_pt_stays"] == 1
    assert report["no_connection_actions"] == {"gate_found": 1}
    assert report["pt_gate_reasons"] == {"gate_found": 1}
    assert report["n_departure_shifted_s_median"] is None and report["n_kept_fallback_all_stops"] == 0
    assert calls, "the primary path must have asked the router"
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "without a timetable-aware gate" in r.getMessage()]
    assert any("primary path: gate_found 1" in r.getMessage() for r in caplog.records)


def test_the_572_counts_of_the_first_gate_choice_reach_the_report(monkeypatch):
    # Distinct non-zero counts on the first gate choice: the report must carry exactly these, not its zero defaults,
    # and must not swap them (the counts themselves are tested in test_portal_trips_gates).
    original = stage._gates.choose_pt_gates

    def with_counts(*args, **kwargs):
        frame = original(*args, **kwargs)
        frame.attrs.update({"n_gate_beyond_top_n": 2, "n_no_served_within_cap": 3})
        return frame

    monkeypatch.setattr(stage._gates, "choose_pt_gates", with_counts)
    fixture = _fixture()
    fixture["router"] = _router()
    report = stage.build_portal_trips(**fixture)["report"]
    assert (report["n_pt_gate_beyond_top_n"], report["n_pt_no_served_within_cap"]) == (2, 3)


def test_a_pt_stay_without_any_connection_is_kept_counted_and_warned(caplog):
    fixture = _fixture()
    fixture["router"] = _router(connects=lambda identifier: False)
    with caplog.at_level("INFO", logger=stage.logger.name):
        out = stage.build_portal_trips(**fixture)
    report = out["report"]
    assert report["no_connection_actions"] == {"kept_no_connection": 1}
    assert report["pt_gate_reasons"] == {"no_connection": 1}
    assert out["anchors"]["gate_id"].tolist() == ["gate_e", "hbf"]   # the kept stay takes its directional exit stop
    assert any(r.levelname == "WARNING" and "without a timetable-aware gate 1/1" in r.getMessage()
               for r in caplog.records)


@pytest.mark.parametrize("out, back, actions", [
    ({1, 2}, {1}, {"gate_found": 1, "tour_to_car_passenger_lift": 1}),
    ({1}, {1}, {"gate_found": 1, "tour_to_car_passenger_lift": 1}),
    ({1}, {1, None}, {"gate_found": 1, "tour_to_car_passenger_lift": 1}),
    ({1, 2}, set(), {"tour_to_car": 1, "tour_to_car_passenger_lift": 1}),
    ({2}, set(), {"tour_to_car": 1, "tour_to_car_passenger_lift": 1})],
    ids=["no way back", "no route", "no route, day ends outside", "nobody has a way back", "one way out is all"])
def test_the_last_pt_stays_without_a_route_go_on_to_a_car_or_a_lift(out, back, actions):
    # ``out`` and ``back``: the persons whose way out and way back have a route, at every departure. Only the first call, for
    # the ways out of every stay, can find a broken router. The ways back and both walks over the departure grid ask for
    # fewer stays; without any route these calls stopped the run (ADR-0196). Person 1 has a car, person 2 has none.
    fixture = _fixture()
    fixture["trips"]["mode"] = "pt"
    if None in back:
        fixture["trips"] = fixture["trips"].iloc[:3]             # the day of person 2 ends outside
    home_x = {25000.0: 1, 24000.0: 2}
    fixture["df_home"] = gpd.GeoDataFrame({"household_id": [10, 20]}, geometry=[Point(x, 20000.0) for x in home_x], crs=CRS)

    def answer(key):  # key = (origin x, origin y, destination x, destination y, departure)
        served = home_x[key[0]] in out if key[1] == 20000.0 else home_x[key[2]] in back
        return ("pt", 1, ["hbf", "hbf"]) if served else None

    fixture["router"] = PrefetchRouter(FakeRouter(["hbf"], answer=answer), label="test")
    fixture["gate_settings"].update(shift_return_earlier=True, no_connection_last_resort="car_passenger")
    report = stage.build_portal_trips(**fixture)["report"]
    assert report["no_connection_actions"] == actions


def test_a_timetable_without_any_way_out_is_a_broken_run():
    fixture = _fixture()
    fixture["router"] = PrefetchRouter(FakeRouter(["hbf"], answer=lambda key: None), label="test")
    with pytest.raises(ValueError, match="no trips row at all"):
        stage.build_portal_trips(**fixture)


def test_one_connected_and_one_tour_switched_pt_stay_are_counted_separately():
    fixture = _fixture()
    fixture["trips"]["mode"] = "pt"
    fixture["persons"]["car_availability"] = "all"
    fixture["persons"]["has_license"] = True
    fixture["router"] = _router(connects=lambda identifier: identifier.startswith("0:"))
    out = stage.build_portal_trips(**fixture)
    report = out["report"]
    assert report["n_pt_stays"] == 2
    assert report["no_connection_actions"] == {"gate_found": 1, "tour_to_car": 1}
    assert report["n_stays_by_kind"] == {"pt": 1, "road": 1}
    assert report["mode_substitution_reasons"] == {"no_pt_connection": 1}
    assert out["anchors"]["mode"].tolist() == ["pt", "car"]


def test_a_shifted_departure_is_reported_with_its_median_shift():
    fixture = _fixture()
    # No connection at the planned time, a connection once the outbound departure moved by one grid step.
    planned = 9 * 3600.0

    def router(tasks):
        out = tasks[tasks["identifier"].str.endswith(":out")]
        ok_ids = set(out.loc[out["departure_time"] > planned, "identifier"]) | \
            set(tasks.loc[tasks["identifier"].str.endswith(":ret"), "identifier"])
        return _router(connects=lambda i: i in ok_ids)(tasks)

    fixture["router"] = router
    report = stage.build_portal_trips(**fixture)["report"]
    assert report["no_connection_actions"] == {"departure_shifted": 1}
    assert report["n_departure_shifted_s_median"] == 1800.0


def test_a_stay_without_a_pt_stay_needs_no_router():
    fixture = _fixture()
    fixture["router"] = None
    fixture["trips"] = fixture["trips"][fixture["trips"]["person_id"] == 1]
    fixture["persons"] = fixture["persons"][fixture["persons"]["person_id"] == 1]
    report = stage.build_portal_trips(**fixture)["report"]
    assert report["n_pt_stays"] == 0 and report["no_connection_actions"] == {}


def test_a_kept_stay_without_a_directional_exit_stop_takes_the_all_stops_fallback_and_logs_it(caplog):
    fixture = _fixture()
    # Only the east route exists: person 2's point lies west, so no exit stop heads toward it.
    fixture["schedule"] = Schedule(fixture["schedule"].stops, fixture["schedule"].routes[:1])
    fixture["cut_schedule"] = _cut_of(fixture["schedule"])
    with caplog.at_level("INFO", logger=stage.logger.name):
        out = stage.build_portal_trips(**fixture)
    report = out["report"]
    assert report["pt_gate_reasons"] == {"no_gate_in_direction": 1}
    assert report["no_connection_actions"] == {"kept_no_connection": 1}
    assert report["n_kept_fallback_all_stops"] == 1
    assert out["anchors"]["gate_id"].tolist() == ["gate_e", "hbf"]
    assert any("all-stops fallback 1/1" in r.getMessage() for r in caplog.records)


def test_the_probe_shifts_the_arrivals_by_the_same_amount_as_the_departures():
    fixture = _fixture()
    return_tasks = []

    def router(tasks):
        # Return connects only when the (re-entry) departure lies beyond the planned one: 20:00 = the planned
        # return arrival, because the gate is at home (share 1). A shifted departure with an UNshifted arrival
        # would leave the re-entry at 72000 s and never connect.
        is_return = tasks["identifier"].str.endswith(":ret")
        return_tasks.extend(tasks.loc[is_return, "departure_time"].tolist())
        ok = (set(tasks.loc[is_return & (tasks["departure_time"] > 72000.0), "identifier"])
              | set(tasks.loc[~is_return, "identifier"]))
        return _router(connects=lambda i: i in ok)(tasks)

    fixture["router"] = router
    report = stage.build_portal_trips(**fixture)["report"]
    assert report["no_connection_actions"] == {"departure_shifted": 1}
    assert 72000.0 + 1800.0 in return_tasks
    assert report["n_departure_shifted_s_median"] == 1800.0


@pytest.mark.parametrize("name, value", [("no_connection_warn_share", 0.0), ("n_candidates", 0),
                                         ("shift_step_s", 0.0), ("min_stay_s", -1.0)])
def test_build_portal_trips_validates_the_gate_settings_of_a_direct_caller(name, value):
    fixture = _fixture()
    fixture["gate_settings"][name] = value
    with pytest.raises(ValueError, match=r"braunschweig\.portal\."):
        stage.build_portal_trips(**fixture)


# --------------------------------------------------------------------------------------------------
# execute() wiring
# --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gate_choice, gates", [("straight_line", ["gate_e", "hbf"]), ("travel_time", ["gate_w", "hbf"])])
def test_execute_routes_on_the_cut_timetable_and_reads_both_schedules(gate_choice, gates, tmp_path, monkeypatch):
    fixture = _fixture()
    schedule_dir = tmp_path / "supply"
    schedule_dir.mkdir()
    cut_dir = tmp_path / "cut"
    report_dir = tmp_path / "stage_cache"
    report_dir.mkdir()
    seen = {}
    pre_cut_path = os.path.join(str(schedule_dir), "schedule.xml.gz")
    cut_path = os.path.join(str(cut_dir), "cut_schedule.xml.gz")
    schedules = {pre_cut_path: fixture["schedule"], cut_path: fixture["cut_schedule"]}
    built = {}
    real_build = stage.build_portal_trips

    def spy_build(**kwargs):
        built.update(kwargs)
        return real_build(**kwargs)

    monkeypatch.setattr(stage, "build_portal_trips", spy_build)

    def fake_read_schedule(path):
        seen.setdefault("schedule_paths", []).append(path)
        return schedules[path]

    def fake_route_batch(context, tasks, **kwargs):
        seen["router_kwargs"] = kwargs
        trips, legs = fixture["router"](tasks)
        # the latest-arrival bound (ADR-0185) is on by default and needs the routed times
        return trips.assign(egress_travel_time_min=0.0), legs.assign(egress_time=40000.0)

    from braunschweig.data.transit import connections

    real_mask = connections.connection_mask
    mask_calls = []

    def spy_mask(trips, legs, **kwargs):
        mask_calls.append(kwargs)
        return real_mask(trips, legs, **kwargs)

    monkeypatch.setattr("braunschweig.data.transit.schedule.read_schedule", fake_read_schedule)
    monkeypatch.setattr("braunschweig.data.transit.connections.route_batch", fake_route_batch)
    monkeypatch.setattr(connections, "connection_mask", spy_mask)
    monkeypatch.setattr("braunschweig.data.spatial.cordon.buffer_m_from_fraction", lambda df, fraction: 123.0)
    monkeypatch.setattr("braunschweig.data.spatial.cordon.build_cordon_polygon",
                        lambda df, buffer_m: fixture["cordon_polygon"])
    stages = {
        stage.TRIPS_STAGE: fixture["trips"],
        "synthesis.population.enriched": fixture["persons"],
        "synthesis.population.spatial.home.locations": fixture["df_home"],
        "synthesis.population.spatial.primary.locations": (fixture["df_work"], fixture["df_education"]),
        "braunschweig.synthesis.cordon_gates": {"gates": fixture["gates"], "assignment": None},
        "braunschweig.data.cordon_network": fixture["links"],
        "braunschweig.data.external_secondary_points": fixture["external_points"],
        "data.spatial.municipalities": gpd.GeoDataFrame({"name": ["muni"]}, geometry=[Point(0.0, 0.0)], crs=CRS),
        "matsim.scenario.supply.processed": {"schedule_path": "schedule.xml.gz", "network_path": "network.xml.gz"},
        "matsim.scenario.supply.gtfs": {"schedule_path": "transit_schedule.xml.gz",
                                        "vehicles_path": "transit_vehicles.xml.gz"},
        # the Task 4 stage dict (#574); hbf is a configured hub here, so the chosen gate counts as a hub gate
        "braunschweig.data.transit.cut_schedule": {
            "schedule_path": "cut_schedule.xml.gz", "hub_stops_path": "hub_stops.csv",
            "kept_stop_ids": frozenset(fixture["cut_schedule"].stops), "hub_stop_ids": frozenset({"hbf"}),
            "n_stops_pre_cut": 4, "n_stops_kept": 2, "n_hub_stops": 1, "mode": "kept-stops"},
        # ADR-0322: every way over the western gate is the faster one
        "braunschweig.data.cordon_gate_times": GateTimes(
            ["gate_e", "gate_w"], np.ones(2), np.array([(25000.0, 25000.0), (200000.0, 25000.0)]),
            np.array([[900.0] * 2, [100.0] * 2]), np.array([[900.0] * 2, [100.0] * 2]), 1000.0),
    }
    values = {**_gate_values(), "cordon_gate_choice": gate_choice, "cordon_gate_time_max_fallback_share": 0.05}
    values.update({"matsim_threads": None, "processes": 3, "braunschweig.transit_connections.latest_arrival_check": True, "model_parameters_path": None,
                   "braunschweig.day_end_margin.enabled": True, "braunschweig.day_end_margin.last_arrival_margin_s": 3600.0})

    class _Context:
        def config(self, key):
            return values[key]

        def stage(self, name):
            return stages[name]

        def path(self, name=None):
            if name is None:
                return str(report_dir)
            return str({"matsim.scenario.supply.processed": schedule_dir,
                        "matsim.scenario.supply.gtfs": tmp_path / "gtfs",
                        "braunschweig.data.transit.cut_schedule": cut_dir}[name])

    context = _Context()
    out = stage.execute(context)
    # ADR-0185, #573: the portal gates hand the day-end limit of the connection rule and their label to it.
    expected_bound_s = connections.latest_arrival_s(context)
    assert expected_bound_s is not None and mask_calls
    assert {(k["latest_arrival_s"], k["label"]) for k in mask_calls} == {(expected_bound_s, "portal pt gates")}
    assert sorted(seen["schedule_paths"]) == sorted([pre_cut_path, cut_path])
    # #574: the gates read both timetables, and the check accepts exactly the stops of the cut one.
    assert built["schedule"] is fixture["schedule"] and built["cut_schedule"] is fixture["cut_schedule"]
    assert built["hub_stop_ids"] == {"hbf"}
    assert {k["inside_stop_ids"] == {"centre", "hbf"} for k in mask_calls} == {True}
    # The router runs on the CUT schedule, the pre-cut network and the gtfs vehicles with the volatile thread budget.
    assert seen["router_kwargs"]["threads"] == 3
    router_config = (report_dir / stage.ROUTER_CONFIG_NAME).read_text(encoding="utf-8")
    assert cut_path in router_config and pre_cut_path not in router_config
    assert os.path.join(str(schedule_dir), "network.xml.gz") in router_config
    assert os.path.join(str(tmp_path / "gtfs"), "transit_vehicles.xml.gz") in router_config
    assert out["report"]["enabled"] is True and out["report"]["n_stays"] == 2
    assert out["anchors"]["gate_id"].tolist() == gates
    assert {key: out["report"][key] for key in ("n_hub_gates_chosen", "n_stops_cut_timetable",
                                                 "n_routes_cut_timetable", "n_hub_stops")} == {
        "n_hub_gates_chosen": 1, "n_stops_cut_timetable": 2, "n_routes_cut_timetable": 2, "n_hub_stops": 1}
    # R34: the report is persisted in the stage directory for the A/B manifest.
    with open(report_dir / "portal_trips_report.json", encoding="utf-8") as handle:
        assert json.load(handle) == out["report"]


def _gate_values():
    return {keys.KEY_ENABLED: True, keys.KEY_GATE_MAX_EXTRA_DETOUR_M: 10000.0, keys.KEY_MAX_ROUTABLE_DISTANCE_M: 45000,
            keys.KEY_EXTERNAL_POINT_DISTANCE_TOLERANCE: 0.2, keys.KEY_MODE_SUBSTITUTION_WARN_SHARE: 0.1,
            keys.KEY_FALLBACK_WARN_SHARE: 0.1, "random_seed": 7, "cordon_network_buffer_fraction": 0.1,
            keys.KEY_PT_GATE_MODES: "all", keys.KEY_GATE_SERVICE_WINDOW_S: 3600.0, keys.KEY_GATE_CANDIDATES: 5,
            keys.KEY_SHIFT_WINDOW_S: 7200.0, keys.KEY_SHIFT_STEP_S: 1800.0, keys.KEY_MIN_STAY_S: 1800.0,
            keys.KEY_NO_CONNECTION_WARN_SHARE: 0.05, keys.KEY_SHIFT_RETURN_EARLIER: True,
            keys.KEY_NO_CONNECTION_LAST_RESORT: "car_passenger", keys.KEY_WALK_MAX_DISTANCE_M: 5000.0,
            keys.KEY_BICYCLE_MAX_DISTANCE_M: 30000.0,
            "cordon_gate_choice": "straight_line"}  # travel_time: test_gate_choice_wiring.py


def _execute_context_with_municipality_crs(tmp_path, monkeypatch, municipality_crs):
    """A stub execute context whose municipalities carry ``municipality_crs`` (all other frames EPSG:25832)."""
    fixture = _fixture()
    calls = []
    monkeypatch.setattr("braunschweig.data.transit.schedule.read_schedule",
                        lambda path: calls.append("read_schedule") or fixture["schedule"])
    monkeypatch.setattr("braunschweig.data.spatial.cordon.buffer_m_from_fraction",
                        lambda df, fraction: calls.append("buffer") or 123.0)
    monkeypatch.setattr("braunschweig.data.spatial.cordon.build_cordon_polygon",
                        lambda df, buffer_m: calls.append("build_cordon_polygon") or fixture["cordon_polygon"])
    stages = {
        stage.TRIPS_STAGE: fixture["trips"], "synthesis.population.enriched": fixture["persons"],
        "synthesis.population.spatial.home.locations": fixture["df_home"],
        "synthesis.population.spatial.primary.locations": (fixture["df_work"], fixture["df_education"]),
        "braunschweig.synthesis.cordon_gates": {"gates": fixture["gates"], "assignment": None},
        "braunschweig.data.cordon_network": fixture["links"],
        "braunschweig.data.external_secondary_points": fixture["external_points"],
        "data.spatial.municipalities": gpd.GeoDataFrame({"name": ["muni"]}, geometry=[Point(0.0, 0.0)],
                                                        crs=municipality_crs),
        "matsim.scenario.supply.processed": {"schedule_path": "schedule.xml.gz", "network_path": "network.xml.gz"},
        "matsim.scenario.supply.gtfs": {"vehicles_path": "transit_vehicles.xml.gz"},
    }
    values = _gate_values()
    values.update({"matsim_threads": None, "processes": 1})

    class _Context:
        def config(self, key):
            return values[key]

        def stage(self, name):
            return stages[name]

        def path(self, name=None):
            return str(tmp_path)

    return _Context(), calls


def test_execute_rejects_municipalities_in_another_crs_before_any_spatial_step(tmp_path, monkeypatch):
    context, calls = _execute_context_with_municipality_crs(tmp_path, monkeypatch, "EPSG:4326")
    with pytest.raises(ValueError, match=r"municipalities.*EPSG:4326.*EPSG:25832|EPSG:25832.*municipalities.*EPSG:4326"):
        stage.execute(context)
    assert calls == []                                    # the cordon polygon was never built
    assert not (tmp_path / "portal_trips_report.json").exists()


@pytest.mark.parametrize("frame_name", ["gates", "links", "external_points", "df_home"])
def test_build_portal_trips_rejects_a_frame_in_another_crs(frame_name):
    fixture = _fixture()
    fixture[frame_name] = fixture[frame_name].to_crs("EPSG:4326")
    with pytest.raises(ValueError) as error:
        stage.build_portal_trips(**fixture)
    message = str(error.value)
    assert frame_name in message and "EPSG:4326" in message and "EPSG:25832" in message


def test_build_portal_trips_rejects_a_frame_without_a_crs():
    fixture = _fixture()
    fixture["links"] = fixture["links"].set_crs(None, allow_override=True)
    with pytest.raises(ValueError, match="links.*None"):
        stage.build_portal_trips(**fixture)


def test_assert_consistent_crs_accepts_equal_crs_given_in_different_spellings():
    frames = {"a": gpd.GeoDataFrame(geometry=[], crs="EPSG:25832"), "b": gpd.GeoDataFrame(geometry=[], crs=25832)}
    stage.assert_consistent_crs(frames)


# --------------------------------------------------------------------------------------------------
# Walk / bicycle stays beyond the soft-mode distance (#465, ADR-0163)
# --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("soft_mode", ["walk", "bicycle"])
def test_a_far_soft_mode_stay_without_a_road_mode_becomes_pt_and_one_with_a_road_mode_is_left_to_outside_tour_modes(
        soft_mode):
    # Regression of person 343377 (#465 rerun): the donor walked 0.38 km to work, the assigned work location lies
    # 175 km away, and the person has neither car nor passenger seat. A soft-mode stay at a road gate leaves
    # outside_tour_modes (ADR-0145) no plausible road-class mode, so the stay must become pt here. Person 1 can
    # drive: its soft-mode stay stays at a road gate for the SrV-weighted draw of outside_tour_modes, counted.
    fixture = _fixture()
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [1, 2], "location_id": ["EXT1", "EXT1"]},
                                          geometry=[Point(200000.0, 25000.0), Point(200000.0, 25000.0)], crs=CRS)
    fixture["trips"]["following_purpose"] = ["work", "home", "work", "home"]
    fixture["trips"]["preceding_purpose"] = ["home", "work", "home", "work"]
    fixture["trips"]["mode"] = soft_mode
    fixture["trips"]["euclidean_distance"] = 376.9
    out = stage.build_portal_trips(**fixture)
    report, anchors = out["report"], out["anchors"]
    assert anchors["mode"].tolist() == [soft_mode, "pt"]
    assert out["trips"].loc[out["trips"]["person_id"] == 2, "mode"].tolist() == ["pt", "pt"]
    assert report["n_mode_substituted"] == 1
    assert report["mode_substitution_reasons"] == {"soft_mode_beyond_distance_no_road_mode": 1}
    assert report["n_soft_mode_stays_beyond_distance"] == 2 and report["n_soft_mode_stays_to_pt"] == 1
    assert report["n_soft_mode_stays_left_to_outside_tour_modes"] == 1


def test_a_portal_stay_whose_return_is_an_invented_closure_ends_the_day_outside():
    """#570: a closure trip invented by the plan validation is dropped; the day ends outside, no return gate."""
    fixture = _fixture()
    pt_only = {"car_availability": "none", "has_license": False, "car_passenger_availability": "none"}
    fixture["persons"] = pd.DataFrame([
        {"person_id": 1, "household_id": 10, "bicycle_availability": "all", **pt_only},        # A: closure return
        {"person_id": 2, "household_id": 20, "bicycle_availability": "all", **pt_only},        # B: genuine return
        {"person_id": 3, "household_id": 30, "bicycle_availability": "all", "car_availability": "all",
         "has_license": True, "car_passenger_availability": "some"}])                          # C: car, closure
    fixture["df_home"] = gpd.GeoDataFrame({"household_id": [10, 20, 30]}, geometry=[Point(25000.0, 25000.0)] * 3,
                                          crs=CRS)
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [], "location_id": []}, geometry=[], crs=CRS)
    rows = []
    for person_id, closure in [(1, True), (2, False), (3, True)]:
        rows.append(dict(person_id=person_id, trip_index=0, preceding_purpose="home", following_purpose="leisure",
                         euclidean_distance=120000.0, departure_time=9 * 3600.0, arrival_time=11 * 3600.0,
                         is_synthetic_closure=False))
        rows.append(dict(person_id=person_id, trip_index=1, preceding_purpose="leisure", following_purpose="home",
                         euclidean_distance=np.nan if closure else 120000.0, departure_time=18 * 3600.0,
                         arrival_time=20 * 3600.0, is_synthetic_closure=closure))
    fixture["trips"] = pd.DataFrame(rows).assign(mode="car")
    calls = []
    fixture["router"] = _router(calls=calls)

    out = stage.build_portal_trips(**fixture)
    trips, anchors, report = out["trips"], out["anchors"], out["report"]

    for person_id in (1, 3):  # A and C: the outbound leg is the whole day
        own = trips[trips["person_id"] == person_id]
        assert len(own) == 1
        assert own["following_purpose"].tolist() == ["outside"]
        assert own["is_last_trip"].tolist() == [True] and own[PORTAL_LEG_COLUMN].tolist() == [True]
        assert "home" not in own["following_purpose"].tolist()
    b = trips[trips["person_id"] == 2].sort_values("trip_index")
    assert len(b) == 2
    assert b["preceding_purpose"].iloc[1] == "outside" and b["following_purpose"].iloc[1] == "home"
    assert bool(b[PORTAL_LEG_COLUMN].iloc[1])

    # Router task index <i> = position among the pt stays in (person_id, trip_index) order: A -> 0, B -> 1
    # (C drives, so it has no pt stay).
    identifiers = pd.concat(calls)["identifier"].tolist() if calls else []
    assert not [i for i in identifiers if i.startswith("0:") and i.endswith(":ret")]
    assert [i for i in identifiers if i.startswith("1:") and i.endswith(":ret")]

    # The outside activity is the last activity of A and C: activity_index == trip count == 1.
    for person_id in (1, 3):
        assert anchors.loc[anchors["person_id"] == person_id, "activity_index"].tolist() == [1]

    assert report["n_stays_closure_return_dropped"] == 2
    assert report["n_stays_without_return"] == 2

    # The issue's effect: A keeps pt with a gate (no tour switch to car); A and B both find a gate.
    a = trips[trips["person_id"] == 1]
    assert a["mode"].tolist() == ["pt"]
    assert report["no_connection_actions"] == {"gate_found": 2}


@pytest.mark.parametrize("case", ["two_stays", "merged_stay"])
def test_closure_return_rule_on_multi_stay_and_merged_stay_days(case):
    """#570: only the stay whose return is the invented closure loses its return; earlier stays keep theirs."""
    fixture = _fixture()
    fixture["persons"] = pd.DataFrame([{"person_id": 1, "household_id": 10, "bicycle_availability": "all",
                                        "car_availability": "all", "has_license": True,
                                        "car_passenger_availability": "some"}])
    fixture["df_home"] = gpd.GeoDataFrame({"household_id": [10]}, geometry=[Point(25000.0, 25000.0)], crs=CRS)
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [], "location_id": []}, geometry=[], crs=CRS)
    h = 3600.0
    if case == "two_stays":
        legs = [("home", "leisure", 120000.0, 7, 8, False), ("leisure", "home", 120000.0, 12, 13, False),
                ("home", "leisure", 120000.0, 15, 16, False), ("leisure", "home", np.nan, 20, 21, True)]
    else:
        legs = [("home", "leisure", 120000.0, 7, 8, False), ("leisure", "shop", 100000.0, 12, 13, False),
                ("shop", "home", np.nan, 20, 21, True)]
    fixture["trips"] = pd.DataFrame([
        dict(person_id=1, trip_index=i, preceding_purpose=p, following_purpose=f, euclidean_distance=d,
             departure_time=t0 * h, arrival_time=t1 * h, is_synthetic_closure=c, mode="car")
        for i, (p, f, d, t0, t1, c) in enumerate(legs)])

    out = stage.build_portal_trips(**fixture)
    trips, anchors, report = out["trips"], out["anchors"], out["report"]
    trips = trips.sort_values("trip_index")
    assert report["n_stays_closure_return_dropped"] == 1
    if case == "two_stays":
        assert trips["following_purpose"].tolist() == ["outside", "home", "outside"]
        assert anchors["activity_index"].tolist() == [1, 3]
    else:
        assert trips["following_purpose"].tolist() == ["outside"]
        assert report["n_removed_legs"] == 1


@pytest.mark.parametrize("case, match", [
    ("flagged_return_not_last", r"not the person's last trip.*person_id 1"),
    ("missing_flag", r"1 trips have a missing is_synthetic_closure.*person_id 1")])
def test_inconsistent_closure_flags_fail_fast(case, match):
    fixture = _fixture()
    trips = fixture["trips"]
    if case == "missing_flag":
        trips["is_synthetic_closure"] = trips["is_synthetic_closure"].astype(object)
        trips.loc[0, "is_synthetic_closure"] = None
    else:
        # Person 1: a trailing home -> home leg after the stay's return, which is flagged although not last.
        extra = trips.iloc[[1]].assign(trip_index=2, departure_time=19 * 3600.0, arrival_time=19.5 * 3600.0,
                                       preceding_purpose="home", euclidean_distance=100.0)
        trips.loc[1, "is_synthetic_closure"] = True
        fixture["trips"] = pd.concat([trips, extra], ignore_index=True)
    with pytest.raises(ValueError, match=match):
        stage.build_portal_trips(**fixture)


def test_kept_open_far_stay_ends_outside_without_return():
    """A far stay whose day was kept open (no return trip at all, is_synthetic_closure False on every row)
    takes the existing stay-without-return path: the day ends outside, nothing raises."""
    fixture = _fixture()
    fixture["persons"] = fixture["persons"].iloc[[0]].assign(
        car_availability="none", has_license=False, car_passenger_availability="none")
    fixture["df_work"] = gpd.GeoDataFrame({"person_id": [], "location_id": []}, geometry=[], crs=CRS)
    fixture["trips"] = pd.DataFrame([dict(
        person_id=1, trip_index=0, preceding_purpose="home", following_purpose="leisure", mode="car",
        euclidean_distance=120000.0, departure_time=9 * 3600.0, arrival_time=11 * 3600.0,
        is_synthetic_closure=False)])

    out = stage.build_portal_trips(**fixture)
    own = out["trips"][out["trips"]["person_id"] == 1]

    assert len(own) == 1
    assert own["following_purpose"].tolist() == ["outside"]
    assert own["is_last_trip"].tolist() == [True] and own[PORTAL_LEG_COLUMN].tolist() == [True]
    assert out["report"]["n_stays_without_return"] == 1
    assert out["report"]["n_stays_closure_return_dropped"] == 0
