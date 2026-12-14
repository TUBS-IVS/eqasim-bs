import os

import numpy as np
import pandas as pd
import pytest
from braunschweig.synthesis import student_incommuters as si
from tests.incommuter_donor_fixture import DONOR_HOUSEHOLD, with_donor_household


class Ctx:
    """Minimal synpp-style context stub: config dict only (no stages needed for
    the guard tests)."""
    def __init__(self, cfg):
        self._cfg = cfg

    def config(self, key, default=si._SENTINEL, **kwargs):
        if key in self._cfg:
            return self._cfg[key]
        if default is si._SENTINEL:
            raise KeyError(key)
        return default


def test_build_student_persons_log_cites_never_pt_constant_and_adr(caplog):
    """Drift pin for issue #329's controller ruling: braunschweig.synthesis must not
    import from braunschweig.popsim (the one-way layering
    braunschweig.popsim.sources.entd_attributes relies on), so the pt_subscription_type
    log line in student_incommuters._build_student_persons spells out the 'never_pt'
    literal instead of importing PT_TICKET_NEVER. Importing the constant HERE, in the
    test, is fine (tests are not part of the layering) and gives drift protection
    without the production import: if PT_TICKET_NEVER's value ever changes, this test
    catches the stale literal.
    """
    import logging

    from braunschweig.popsim.attributes import PT_TICKET_NEVER

    ids = pd.DataFrame({"person_id": [100, 101], "household_id": [50, 51]})
    donors = with_donor_household(
        pd.DataFrame({"age": [20, 21], "sex": ["male", "female"], "person_id": [1, 2]}))
    modes = ["car", "pt"]
    with caplog.at_level(logging.INFO, logger="braunschweig.synthesis.student_incommuters"):
        si._build_student_persons(ids, donors, modes)
    joined = " ".join(r.message for r in caplog.records)
    assert "pt_subscription_type" in joined
    assert f"'{PT_TICKET_NEVER}'" in joined, (
        "log literal has drifted from braunschweig.popsim.attributes.PT_TICKET_NEVER "
        "-- update the hard-coded string in student_incommuters._build_student_persons "
        "to match")
    assert "ADR-0099" in joined


def test_disabled_when_cordon_off():
    frames = si.execute(Ctx({"cordon_enabled": False}))
    assert frames["persons"].empty
    # 2026-07-18 Task 5 review fix: the OFF/skip path must also register empty
    # vehicles/vehicle_types (byte-identical no-op for both
    # braunschweig.matsim.scenario.vehicles and .population).
    assert frames["vehicles"].empty
    assert list(frames["vehicles"].columns) == ["owner_id", "vehicle_id", "mode"]
    assert frames["vehicle_types"].empty


def test_skip_when_parent_off_and_flag_default():
    # education_gravity OFF + flag left at default (None) -> skip, empty frames.
    ctx = Ctx({"cordon_enabled": True, "education_gravity_enabled": False,
               "cordon_student_incommuters_enabled": None})
    frames = si.execute(ctx)
    assert frames["persons"].empty


def test_raise_when_flag_explicit_on_but_parent_off():
    ctx = Ctx({"cordon_enabled": True, "education_gravity_enabled": False,
               "cordon_student_incommuters_enabled": True})
    with pytest.raises(RuntimeError, match="education_gravity_enabled"):
        si.execute(ctx)


class _RecordingCtx(Ctx):
    """Context stub that records configure()'s stage() dependency declarations."""
    def __init__(self):
        super().__init__({})
        self.staged = []

    def config(self, key, default=si._SENTINEL, **kwargs):
        # configure() only needs SOME value per key; return the default when given,
        # else a harmless placeholder so no KeyError aborts the recording.
        if default is not si._SENTINEL:
            return default
        return {"cordon_enabled": True}.get(key, 0)

    def stage(self, descriptor, **kwargs):
        self.staged.append((descriptor, kwargs))


def test_configure_declares_hts_via_mid_donor():
    """Task 2: configure() must register the German MiD donor aliased to "hts"
    (not the legacy ENTD). Both SvB and student in-commuter stages use the German
    behaviour for trip timing. A bare context.stage("hts") is NOT a resolvable
    global alias and makes synpp raise a PipelineError at graph-build time. The
    mocked injection tests stub the "hts" stage directly, so only this
    configure-level check catches the regression."""
    ctx = _RecordingCtx()
    si.configure(ctx)
    assert ("braunschweig.data.hts.mid_donor", {"alias": "hts"}) in ctx.staged, ctx.staged
    # the old ENTD form must NOT be used
    assert ("data.hts.selected", {"alias": "hts"}) not in ctx.staged
    # the broken bare-alias form must NOT be used
    assert ("hts", {}) not in ctx.staged


def test_configure_declares_germany_population_keys():
    """Bug 2 (#222): configure() must declare germany.population_path and
    germany.population_source. _inject() calls external_workplaces._load_gemeinden,
    whose _vsi_path() reads both keys under synpp's ExecuteContext -- which raises
    ``PipelineError`` for a key that was not declared in configure(). Unlike the
    skip-gated real-data injection test below, this guard needs no data, so a
    data-less CI still catches a re-regression of the missing declaration."""
    requested: list[str] = []

    class _ConfigRecordingCtx(Ctx):
        def __init__(self):
            super().__init__({})

        def config(self, key, default=si._SENTINEL, **kwargs):
            requested.append(key)
            if default is not si._SENTINEL:
                return default
            return {"cordon_enabled": True}.get(key, 0)

        def stage(self, descriptor, **kwargs):
            pass

    si.configure(_ConfigRecordingCtx())
    assert "germany.population_path" in requested, requested
    assert "germany.population_source" in requested, requested


class FullCtx(Ctx):
    """Stage stub: config dict + a fixed stage-name -> return-value map."""
    def __init__(self, cfg, stages):
        super().__init__(cfg)
        self._stages = stages

    def stage(self, name):
        return self._stages[name]


def _full_ctx():
    import geopandas as gpd
    from shapely.geometry import Point, Polygon
    muni = gpd.GeoDataFrame(
        {"commune_id": ["031010000000"]},
        geometry=[Polygon([(0, 0), (1000, 0), (1000, 1000), (0, 1000)])],
        crs="EPSG:25832")
    facilities = gpd.GeoDataFrame(
        {"location_id": ["uni_loc_0"], "capacity": [1000.0]},
        geometry=[Point(500, 500)], crs="EPSG:25832")
    # synthesis.population.spatial.primary.locations returns a TUPLE
    # (df_work, df_education) -- see synthesis/population/spatial/locations.py.
    # student_incommuters._inject() consumes the EDUCATION frame ([1]); the work
    # frame is never read there, so it is an empty same-schema placeholder.
    resident_education = pd.DataFrame({
        "person_id": [1, 2], "commune_id": ["", ""],
        "location_id": ["uni_loc_0", "uni_loc_0"], "geometry": [None, None]})
    resident_work = resident_education.iloc[0:0].copy()
    hts_persons = with_donor_household(pd.DataFrame({
        "person_id": [10], "studies": [True], "employed": [False], "age": [22]}))
    hts_trips = pd.DataFrame({
        "person_id": [10, 10],
        "departure_time": [30000.0, 55000.0], "arrival_time": [32000.0, 57000.0],
        "preceding_purpose": ["home", "education"],
        "following_purpose": ["education", "home"]})
    residents = pd.DataFrame({"person_id": [0, 1, 2], "household_id": [0, 1, 2]})
    gates = gpd.GeoDataFrame(
        {"gate_id": ["gate_0000"]}, geometry=[Point(0, 0)], crs="EPSG:25832")
    stages = {
        "braunschweig.data.schools.university_facilities": facilities,
        "synthesis.population.spatial.primary.locations": (
            resident_work, resident_education),
        "data.spatial.municipalities": muni,
        "hts": (None, hts_persons, hts_trips),
        "braunschweig.synthesis.cordon_gates": {"gates": gates, "assignment": None},
        "synthesis.population.enriched": residents,
        # The origin Kreis of the mocked Gemeinde (_mocked_full_ctx) at the national mean income level.
        "braunschweig.data.inkar.household_income": pd.DataFrame({"ars5": ["03402"], "scale": [1.0]}),
    }
    cfg = {"cordon_enabled": True, "education_gravity_enabled": True,
           "cordon_student_incommuters_enabled": None,
           # The tests of this file cover the OFF path of the student flows (the residual count and the reverse
           # decay); the ON path is tested in tests/test_student_incommuters_balance.py.
           "braunschweig.students.flows_enabled": False,
           "student_incommuter_age_band": [18, 29],
           "education_university_slope": -0.1415,
           "education_university_max_radius_km": 150.0,
           "sampling_rate": 0.5, "random_seed": 1,
           "cordon_gate_speed_kmh": 30.0,
           "cordon_incommuter_time_chronology": True,
           # One donor of weight 1 reaches a Kish size of 1, so the commute window of these tests is never the
           # whole pool; test_a_student_pool_below_the_minimum_draws_from_the_whole_pool raises it.
           "braunschweig.student_incommuters.donor_min_effective_pool": 1.0,
           "braunschweig.incommuters.time_redraw_max_attempts": 20,
           "braunschweig.day_end_margin.enabled": True,
           "braunschweig.day_end_margin.last_arrival_margin_s": 3600.0,
           "cordon_network_source_buffer_m": 45000.0,
           # The timetable check of the pt days (#528) needs the batch pt router; the tests of it switch it on with
           # a stub probe (test_student_pt_days_*), every other test runs without it.
           "braunschweig.incommuters.pt_connection_check.enabled": False,
           "braunschweig.political_prefix": ["03101"],
           "data_path": "eqasim-data/data",
           # external_workplaces._vsi_path (via _inject -> _load_gemeinden) reads
           # these under the execute context; mirror the configure() declarations.
           "germany.population_path": "germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip",
           "germany.population_source":
               "vg250-ew_12-31.utm32s.gpkg.ebenen/vg250-ew_ebenen_1231/DE_VG250.gpkg"}
    return FullCtx(cfg, stages)


#: Both gitignored inputs this test reads, named INDIVIDUALLY so a skip says which one is
#: missing. The guard used to name only the DESTATIS table, but ``_inject`` also reaches the
#: VG250 archive through ``external_workplaces._load_gemeinden`` (the two ``germany.*`` keys
#: in ``_full_ctx`` above). A checkout that has the committed CSV but not the ~1 GB VG250
#: download -- the ordinary state of a fresh clone -- therefore FAILED here with
#: ``DataSourceError: ... DE_VG250.gpkg does not exist`` instead of skipping, and the failure
#: read as a code defect. The mocked sibling below is the one that runs anywhere.
_FULL_INJECTION_INPUTS = (
    "eqasim-data/data/braunschweig/12411-0018_de.csv",
    "eqasim-data/data/germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip",
)
_MISSING_FULL_INJECTION_INPUTS = tuple(
    path for path in _FULL_INJECTION_INPUTS if not os.path.exists(path))


@pytest.mark.skipif(
    bool(_MISSING_FULL_INJECTION_INPUTS),
    reason=f"needs committed/downloaded inputs, missing: {_MISSING_FULL_INJECTION_INPUTS}")
def test_injection_produces_education_incommuters():
    from braunschweig.data.external_workplaces import _load_gemeinden

    ctx = _full_ctx()
    # Use the same neutral test income scale for every possible real origin as for the mock.
    districts = _load_gemeinden(ctx)["ars5"].unique()
    ctx._stages["braunschweig.data.inkar.household_income"] = pd.DataFrame(
        {"ars5": districts, "scale": 1.0})
    frames = si.execute(ctx)
    assert frames["donor_draw"]["n_without_kreis_scale"] == 0
    # enrollment 1000*0.5 = 500, residents 2 -> 498 in-commuters.
    assert len(frames["persons"]) == 498
    assert (frames["activities"]["purpose"] == "education").any()
    assert frames["persons"]["person_id"].min() >= 3   # no collision with residents
    # 2026-07-18 Task 5 review fix: every agent owns a car_passenger vehicle,
    # and every car-mode agent additionally owns a car vehicle.
    assert (frames["vehicles"]["mode"] == "car_passenger").sum() == 498
    n_car_mode = (frames["persons"]["car_availability"] == "all").sum()
    assert (frames["vehicles"]["mode"] == "car").sum() == n_car_mode
    assert frames["vehicle_types"].empty  # legacy (non-German-fleet) vehicle builder


# ---------------------------------------------------------------------------
# Full-injection test with the two real-geodata calls mocked out (VG250 Gemeinden
# + DESTATIS 18-29 population), so it runs in ANY environment (unlike the
# skip-gated test above). Verifies the #140 Task 5 review vehicle fix end to
# end: _inject() must return a "vehicles" frame with one car_passenger vehicle
# per agent and one car vehicle per car-mode agent (Finding 2), reusing the SvB
# stage's legacy vehicle builders.
# ---------------------------------------------------------------------------

def _mocked_full_ctx():
    import geopandas as gpd
    from shapely.geometry import Point

    ctx = _full_ctx()
    # Origin Kreis "03402" lies outside the ZGB political prefix ["03101"], so it
    # is a valid external candidate. Only ars5/gem_ags/ewz/geometry are read by
    # student_incommuters._inject / incommuter_origin_homes.
    fake_gem = gpd.GeoDataFrame(
        {"ars5": ["03402"], "gem_ags": ["03402001"], "ewz": [5000.0]},
        geometry=[Point(50_000.0, 50_000.0)], crs="EPSG:25832")
    ctx._stages["_fake_gemeinden"] = fake_gem
    return ctx


def test_injection_with_mocked_geodata_returns_vehicles(monkeypatch):
    ctx = _mocked_full_ctx()
    fake_gem = ctx._stages["_fake_gemeinden"]

    monkeypatch.setattr(
        "braunschweig.data.external_workplaces._load_gemeinden",
        lambda context: fake_gem)
    monkeypatch.setattr(
        "braunschweig.data.education.student_origins.student_age_pop_by_kreis",
        lambda data_path, kreise, age_lower, age_upper: pd.Series({"03402": 100.0}))

    frames = si.execute(ctx)

    n = len(frames["persons"])
    assert n == 498  # same count-anchor arithmetic as the real-data test above
    assert frames["persons"]["person_id"].min() >= 3

    # Finding 2 (#140 Task 5 review): a car_passenger vehicle for every agent...
    vehicles = frames["vehicles"]
    assert (vehicles["mode"] == "car_passenger").sum() == n
    assert set(frames["persons"]["person_id"]) == set(
        vehicles.loc[vehicles["mode"] == "car_passenger", "owner_id"])
    # ... and a car vehicle for every car-mode agent, matching car_availability.
    n_car_mode = (frames["persons"]["car_availability"] == "all").sum()
    assert (vehicles["mode"] == "car").sum() == n_car_mode
    assert n_car_mode > 0  # sanity: the mocked mode reference actually yields car agents
    # No German-fleet HBEFA types are introduced by the legacy vehicle builder.
    assert frames["vehicle_types"].empty


def test_injection_attaches_orig_ars5_and_dest_commune(monkeypatch):
    """#140 Task 6 review fix: persons must carry orig_ars5/dest_commune so the
    downstream OD analysis (braunschweig.analysis.simwrapper.student_commuters)
    can actually run -- see student_incommuters._inject step 10a."""
    ctx = _mocked_full_ctx()
    fake_gem = ctx._stages["_fake_gemeinden"]
    monkeypatch.setattr(
        "braunschweig.data.external_workplaces._load_gemeinden",
        lambda context: fake_gem)
    monkeypatch.setattr(
        "braunschweig.data.education.student_origins.student_age_pop_by_kreis",
        lambda data_path, kreise, age_lower, age_upper: pd.Series({"03402": 100.0}))

    frames = si.execute(ctx)
    persons = frames["persons"]

    assert "orig_ars5" in persons.columns
    assert "dest_commune" in persons.columns
    assert not persons["orig_ars5"].isna().any()
    assert not persons["dest_commune"].isna().any()
    # Only one candidate origin Kreis ("03402", the mocked Gemeinde) and one
    # destination commune ("03101", the single local university facility in
    # the muni fixture) are configured, so every agent must resolve to that pair.
    assert set(persons["orig_ars5"]) == {"03402"}
    assert set(persons["dest_commune"]) == {"03101"}


def _patch_mocked_geodata(monkeypatch, ctx):
    fake_gem = ctx._stages["_fake_gemeinden"]
    monkeypatch.setattr(
        "braunschweig.data.external_workplaces._load_gemeinden", lambda context: fake_gem)
    monkeypatch.setattr(
        "braunschweig.data.education.student_origins.student_age_pop_by_kreis",
        lambda data_path, kreise, age_lower, age_upper: pd.Series({"03402": 100.0}))


def _with_late_donor(ctx, *, keep_fitting_donor):
    """Add HTS donor 11 whose return arrival lies after the simulated day; optionally drop the fitting donor 10."""
    from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS

    _hh, _persons, hts_trips = ctx._stages["hts"]
    ids = [10, 11] if keep_fitting_donor else [11]
    hts_persons = with_donor_household(pd.DataFrame({
        "person_id": ids, "studies": [True] * len(ids), "employed": [False] * len(ids),
        "age": [22] * len(ids)}))
    late = pd.DataFrame({
        "person_id": [11, 11],
        "departure_time": [30000.0, MAX_PLAN_TIME_SECONDS + 10000.0],
        "arrival_time": [32000.0, MAX_PLAN_TIME_SECONDS + 12000.0],
        "preceding_purpose": ["home", "education"],
        "following_purpose": ["education", "home"]})
    ctx._stages["hts"] = (None, hts_persons, pd.concat([hts_trips, late], ignore_index=True))


def test_student_days_are_bounded_to_the_simulated_day(monkeypatch, caplog):
    """#467 D4: half of the education donors return after the simulated day. Their agents are re-drawn onto
    the fitting donor, so every trip ends inside the bound and the persons follow the donor."""
    import logging

    from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS

    baseline_ctx = _mocked_full_ctx()
    _patch_mocked_geodata(monkeypatch, baseline_ctx)
    n_baseline = len(si.execute(baseline_ctx)["persons"])   # the same agent count without any late donor

    ctx = _mocked_full_ctx()
    _with_late_donor(ctx, keep_fitting_donor=True)
    with caplog.at_level(logging.INFO, logger="braunschweig"):
        frames = si.execute(ctx)

    bound_s = MAX_PLAN_TIME_SECONDS - 3600.0
    assert len(frames["persons"]) == n_baseline
    assert frames["trips"]["arrival_time"].max() <= bound_s
    assert frames["trips"]["departure_time"].max() <= bound_s
    assert set(frames["persons"]["hts_id"]) == {10}   # persons follow the fitting donor
    redraw_lines = [r.message for r in caplog.records if "redrawn" in r.message or "re-drawn" in r.message]
    assert redraw_lines, [r.message for r in caplog.records]
    report = frames["day_bound"]          # the re-draw and shift counts travel with the frames (F2)
    assert report["n"] == n_baseline and report["n_redrawn"] > 0 and report["n_unfit"] == 0
    assert report["n_still_late"] == 0 and report["bound_s"] == bound_s


def test_student_days_no_donor_fits_are_moved_as_a_whole(monkeypatch, caplog):
    """#467 D4 last resort: every donor ends after the bound, so no re-draw can fit. No agent is dropped; every
    day moves earlier as a whole to end by the bound and the moved share is logged as a WARN."""
    import logging

    from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS

    baseline_ctx = _mocked_full_ctx()
    _patch_mocked_geodata(monkeypatch, baseline_ctx)
    n_baseline = len(si.execute(baseline_ctx)["persons"])

    ctx = _mocked_full_ctx()
    _with_late_donor(ctx, keep_fitting_donor=False)
    # Only the late run's records count: the baseline run above also logs a shift line, which is captured when the
    # suite's logging configuration already records INFO (it does on CI, depending on test order).
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="braunschweig"):
        frames = si.execute(ctx)

    bound_s = MAX_PLAN_TIME_SECONDS - 3600.0
    assert len(frames["persons"]) == n_baseline   # nobody dropped
    trips = frames["trips"]
    assert trips["arrival_time"].max() <= bound_s
    # the donor's return arrival is moved earlier (it was MAX_PLAN_TIME_SECONDS + 12000 s)
    assert (trips["arrival_time"].max() < MAX_PLAN_TIME_SECONDS + 12000.0)
    shift_lines = [r for r in caplog.records if "days moved earlier as a whole" in r.message]
    assert len(shift_lines) == 1
    assert shift_lines[0].levelno == logging.WARNING
    assert f"{n_baseline}/{n_baseline} days moved" in shift_lines[0].message
    assert "0 still late" in shift_lines[0].message
    assert frames["day_bound"]["n_days_moved"] == n_baseline and frames["day_bound"]["n_unfit"] == n_baseline


def test_configure_declares_the_day_bound_and_pt_check_keys():
    # synpp raises for a key read in execute() that configure() did not declare: _pt_check reads the #488 keys and
    # the batch pt router needs the supply stages (#528).
    requested: list[str] = []

    class _Rec(_RecordingCtx):
        def config(self, key, default=si._SENTINEL, **kwargs):
            requested.append(key)
            return super().config(key, default, **kwargs)

    ctx = _Rec()
    si.configure(ctx)
    for key in ("braunschweig.incommuters.time_redraw_max_attempts",
                "braunschweig.day_end_margin.enabled",
                "braunschweig.day_end_margin.last_arrival_margin_s",
                "braunschweig.incommuters.pt_connection_check.enabled",
                "braunschweig.incommuters.pt_shift_window_s",
                "braunschweig.incommuters.pt_shift_step_s",
                "braunschweig.incommuters.pt_no_connection_warn_share",
                "braunschweig.incommuters.pt_station_candidates"):
        assert key in requested, requested
    staged = {descriptor for descriptor, _kwargs in ctx.staged}
    assert {"matsim.scenario.supply.processed", "matsim.scenario.supply.gtfs"} <= staged


@pytest.mark.parametrize("bad", [-1, 2.5])
def test_configure_rejects_an_invalid_redraw_attempt_count(bad):
    class _Bad(_RecordingCtx):
        def config(self, key, default=si._SENTINEL, **kwargs):
            if key == "braunschweig.incommuters.time_redraw_max_attempts":
                return bad
            return super().config(key, default, **kwargs)

    with pytest.raises(ValueError, match="time_redraw_max_attempts"):
        si.configure(_Bad())


def test_injection_seeds_distance_consistent_departure(monkeypatch):
    """#140 timing fix: the outbound home-departure seed must be derived from the
    synthetic home->campus distance at the gate speed (like the SvB _agent_times),
    NOT taken raw from the HTS donor trip. Proof: the implied outbound speed is the
    same constant (gate_speed / detour) for every agent, independent of the donor's
    own trip duration."""
    from braunschweig.constants import ROUTED_DETOUR_FACTOR
    from braunschweig.data.cordon.plans import straight_line_distance_km

    ctx = _mocked_full_ctx()
    fake_gem = ctx._stages["_fake_gemeinden"]
    monkeypatch.setattr(
        "braunschweig.data.external_workplaces._load_gemeinden",
        lambda context: fake_gem)
    monkeypatch.setattr(
        "braunschweig.data.education.student_origins.student_age_pop_by_kreis",
        lambda data_path, kreise, age_lower, age_upper: pd.Series({"03402": 100.0}))

    frames = si.execute(ctx)
    trips, loc = frames["trips"], frames["locations"]
    gate_speed_kmh = 30.0  # ctx default (cordon_gate_speed_kmh)

    # Per person: outbound leg (trip_index 0) duration vs the home->campus distance.
    home = loc[loc["activity_index"] == 0].set_index("person_id").geometry
    campus = loc[loc["activity_index"] == 1].set_index("person_id").geometry
    outbound = trips[trips["trip_index"] == 0].set_index("person_id")
    checked = 0
    for pid, leg in outbound.iterrows():
        dist_km = straight_line_distance_km(
            home[pid].x, home[pid].y, campus[pid].x, campus[pid].y)
        expected_s = dist_km * ROUTED_DETOUR_FACTOR / gate_speed_kmh * 3600.0
        actual_s = float(leg["arrival_time"] - leg["departure_time"])
        # depart_home is floored at 0, so only assert the equality where the seed
        # did not clip (arrive_mid - travel_s >= 0); clipping is a documented edge.
        if leg["departure_time"] > 0.0:
            assert abs(actual_s - expected_s) < 1.0, (pid, actual_s, expected_s)
            checked += 1
    assert checked > 0  # at least some agents exercised the distance-consistent seed


def test_injection_with_mocked_geodata_facilities_and_vehicles_wiring(monkeypatch):
    """Exercise the ACTUAL facilities.py / vehicles.py wiring (Findings 1+2) end
    to end against a real (mocked-geodata) student_incommuters output, using the
    same FullCtx stub style as tests/test_student_incommuter_merge.py."""
    import geopandas as gpd
    from shapely.geometry import Point

    import braunschweig.matsim.scenario.facilities as fac_mod
    import braunschweig.matsim.scenario.vehicles as veh_mod

    ctx = _mocked_full_ctx()
    fake_gem = ctx._stages["_fake_gemeinden"]
    monkeypatch.setattr(
        "braunschweig.data.external_workplaces._load_gemeinden",
        lambda context: fake_gem)
    monkeypatch.setattr(
        "braunschweig.data.education.student_origins.student_age_pop_by_kreis",
        lambda data_path, kreise, age_lower, age_upper: pd.Series({"03402": 100.0}))
    student_frames = si.execute(ctx)

    class FacilitiesCtx:
        def __init__(self, cfg, stages):
            self._cfg = cfg
            self._stages = stages

        def config(self, key, default=None):
            return self._cfg.get(key, default)

        def stage(self, name):
            return self._stages[name]

        def path(self):
            return "."

        def progress(self, total, label):
            import contextlib
            return contextlib.nullcontext(_Progress())

    class _Progress:
        def update(self):
            pass

    df_homes = gpd.GeoDataFrame({"household_id": []}, geometry=[], crs="EPSG:25832")
    df_primary = gpd.GeoDataFrame({"location_id": [], "is_work": []},
                                  geometry=[], crs="EPSG:25832")
    df_secondary = gpd.GeoDataFrame({"location_id": [], "offers_leisure": [],
                                     "offers_shop": [], "offers_other": [],
                                     "offers_escort": []},
                                    geometry=[], crs="EPSG:25832")
    df_realised = pd.DataFrame({"location_id": []})

    fac_ctx = FacilitiesCtx(
        cfg={"cordon_enabled": True, "secondary_building_potentials": False},
        stages={
            "synthesis.population.spatial.home.locations": df_homes,
            "synthesis.population.spatial.primary.locations": (
                gpd.GeoDataFrame({"location_id": [], "is_work": []}, geometry=[],
                                 crs="EPSG:25832"),
                gpd.GeoDataFrame({"location_id": [], "is_work": []}, geometry=[],
                                 crs="EPSG:25832")),
            "synthesis.locations.secondary": df_secondary,
            "synthesis.population.spatial.secondary.locations": (df_realised,),
            "braunschweig.synthesis.incommuters": {
                # Full (non-empty-schema) locations frame even with zero rows, so
                # the existing SvB block's "activity_index" filter does not choke
                # on a columns-less stub -- mirrors the SvB stage's actual
                # non-empty-agent schema (only the never-exercised zero-SvB-agent
                # _empty_frames path lacks "activity_index", a separate pre-
                # existing gap out of this fix's scope).
                "locations": gpd.GeoDataFrame(
                    {"person_id": [], "activity_index": [], "location_id": []},
                    geometry=[], crs="EPSG:25832"),
                "persons": pd.DataFrame({"person_id": [], "household_id": []}),
            },
            "braunschweig.synthesis.student_incommuters": student_frames,
        },
    )

    written = {}
    monkeypatch.setattr(
        fac_mod.base, "write_facilities",
        lambda output_path, homes, primary, secondary, context, df_portal=None: written.update(
            homes=homes, primary=primary) or "facilities.xml.gz")
    fac_mod.execute(fac_ctx)

    n = len(student_frames["persons"])
    edu_ids = {f"ic_edu_{int(pid)}" for pid in student_frames["persons"]["person_id"]}
    home_ids = {f"home_{int(hid)}" for hid in student_frames["persons"]["household_id"]}
    written_primary_ids = set(written["primary"]["location_id"].astype(str))
    written_home_ids = {
        f"home_{int(hid)}" for hid in written["homes"]["household_id"]}
    # Finding 1: every student education facility (ic_edu_<person_id>) and home
    # facility (home_<household_id>) is registered.
    assert edu_ids <= written_primary_ids
    assert home_ids <= written_home_ids
    edu_rows = written["primary"][written["primary"]["location_id"].astype(str).isin(edu_ids)]
    assert not edu_rows["is_work"].any()  # education, not work

    # Finding 2: vehicles.py merges the student stage's vehicles/vehicle_types.
    veh_ctx = FacilitiesCtx(
        cfg={"cordon_enabled": True},
        stages={
            "synthesis.vehicles.vehicles": (
                pd.DataFrame(columns=["type_id", "length", "width", "mode",
                                      "hbefa_cat", "hbefa_tech", "hbefa_size",
                                      "hbefa_emission"]),
                pd.DataFrame(columns=["owner_id", "vehicle_id", "mode"])),
            "braunschweig.synthesis.incommuters": {
                "vehicles": pd.DataFrame(columns=["owner_id", "vehicle_id", "mode"]),
                "vehicle_types": pd.DataFrame(columns=["type_id"]),
            },
            "braunschweig.synthesis.student_incommuters": student_frames,
        },
    )
    veh_written = {}
    monkeypatch.setattr(
        veh_mod.base, "write_vehicles",
        lambda output_path, types, vehicles, context: veh_written.update(
            vehicles=vehicles) or "vehicles.xml.gz")
    veh_mod.execute(veh_ctx)

    assert (veh_written["vehicles"]["mode"] == "car_passenger").sum() == n


def test_facilities_and_vehicles_off_path_registers_nothing_for_students(monkeypatch):
    """OFF/skip path (student_incommuters._empty_frames): facilities.py and
    vehicles.py must register/merge NOTHING for students -- a true no-op,
    keeping the resident + SvB-only output byte-identical."""
    import geopandas as gpd

    import braunschweig.matsim.scenario.facilities as fac_mod
    import braunschweig.matsim.scenario.vehicles as veh_mod

    empty_student_frames = si._empty_frames()

    class StubCtx:
        def __init__(self, cfg, stages):
            self._cfg = cfg
            self._stages = stages

        def config(self, key, default=None):
            return self._cfg.get(key, default)

        def stage(self, name):
            return self._stages[name]

        def path(self):
            return "."

    df_homes = gpd.GeoDataFrame({"household_id": []}, geometry=[], crs="EPSG:25832")
    df_primary_tuple = (
        gpd.GeoDataFrame({"location_id": [], "is_work": []}, geometry=[],
                         crs="EPSG:25832"),
        gpd.GeoDataFrame({"location_id": [], "is_work": []}, geometry=[],
                         crs="EPSG:25832"))
    df_secondary = gpd.GeoDataFrame({"location_id": [], "offers_leisure": [],
                                     "offers_shop": [], "offers_other": [],
                                     "offers_escort": []},
                                    geometry=[], crs="EPSG:25832")
    df_realised = pd.DataFrame({"location_id": []})

    fac_ctx = StubCtx(
        cfg={"cordon_enabled": True, "secondary_building_potentials": False},
        stages={
            "synthesis.population.spatial.home.locations": df_homes,
            "synthesis.population.spatial.primary.locations": df_primary_tuple,
            "synthesis.locations.secondary": df_secondary,
            "synthesis.population.spatial.secondary.locations": (df_realised,),
            "braunschweig.synthesis.incommuters": {
                "locations": gpd.GeoDataFrame(
                    {"person_id": [], "activity_index": [], "location_id": []},
                    geometry=[], crs="EPSG:25832"),
                "persons": pd.DataFrame({"person_id": [], "household_id": []}),
            },
            "braunschweig.synthesis.student_incommuters": empty_student_frames,
        },
    )
    written = {}
    monkeypatch.setattr(
        fac_mod.base, "write_facilities",
        lambda output_path, homes, primary, secondary, context, df_portal=None: written.update(
            homes=homes, primary=primary) or "facilities.xml.gz")
    fac_mod.execute(fac_ctx)
    assert len(written["homes"]) == 0
    assert len(written["primary"]) == 0

    veh_ctx = StubCtx(
        cfg={"cordon_enabled": True},
        stages={
            "synthesis.vehicles.vehicles": (
                pd.DataFrame(columns=["type_id"]),
                pd.DataFrame(columns=["owner_id", "vehicle_id", "mode"])),
            "braunschweig.synthesis.incommuters": {
                "vehicles": pd.DataFrame(columns=["owner_id", "vehicle_id", "mode"]),
                "vehicle_types": pd.DataFrame(columns=["type_id"]),
            },
            "braunschweig.synthesis.student_incommuters": empty_student_frames,
        },
    )
    veh_written = {}
    monkeypatch.setattr(
        veh_mod.base, "write_vehicles",
        lambda output_path, types, vehicles, context: veh_written.update(
            vehicles=vehicles) or "vehicles.xml.gz")
    veh_mod.execute(veh_ctx)
    assert len(veh_written["vehicles"]) == 0


def test_empty_frames_carry_the_zero_day_bound_report():
    """The off / zero-agent paths carry day_bound too, so frames["day_bound"] is always present (ADR-0172)."""
    report = si._empty_frames()["day_bound"]
    assert report["n"] == 0 and report["n_redrawn"] == 0 and report["n_days_moved"] == 0
    assert report["bound_s"] is None


# ---------------------------------------------------------------------------
# Timetable check of the student in-commuters' pt days (#528): the #488 chain of the employee in-commuters
# (braunschweig.synthesis.incommuter_pt_connections.resolve_pt_days), day shift first, then car. In the 25 %
# run of docs/runs/student-incommuter-pt-walks-2026-10-30.yml 10 of 100 pt students had a walk over 5 km.
# ---------------------------------------------------------------------------

_H = 3600.0


def _pt_student_ctx(monkeypatch, probe, seen=None):
    """The mocked student stage with every student on pt and the check on, probing with ``probe``."""
    from braunschweig.data.cordon import plans
    from braunschweig.synthesis import incommuter_pt_connections as pt_connections
    from braunschweig.synthesis import incommuters

    ctx = _mocked_full_ctx()
    _patch_mocked_geodata(monkeypatch, ctx)
    ctx._cfg["braunschweig.incommuters.pt_connection_check.enabled"] = True
    monkeypatch.setattr(plans, "assign_fixed_mode", lambda dist_km, *args: np.full(len(dist_km), "pt"))

    def recording_probe(tasks):
        if seen is not None:
            seen.append(tasks.copy())
        return probe(tasks)

    monkeypatch.setattr(incommuters, "_pt_check", lambda context: pt_connections.PtCheck(
        probe=recording_probe, shift_window_s=2 * _H, shift_step_s=0.5 * _H, bound_s=29 * _H))
    return ctx


def _served_between(first_s, last_s):
    def probe(tasks):
        served = tasks["departure_time"].between(first_s, last_s)
        return pd.Series(served.to_numpy(), index=tasks["identifier"].astype(str).to_numpy())
    return probe


def _served_by_person_class(tasks):
    """Every student's day is the same (one donor, one gate, one campus), so the outcome is set per person id:
    id % 3 == 0 is always served, == 1 only at departures in [05:00, 15:00], == 2 never."""
    person = tasks["identifier"].str.split(":").str[0].astype(int)
    served = (person % 3 == 0) | ((person % 3 == 1) & tasks["departure_time"].between(5 * _H, 15 * _H))
    return pd.Series(served.to_numpy(), index=tasks["identifier"].astype(str).to_numpy())


def test_student_pt_days_are_kept_shifted_or_switched_to_car_per_student(monkeypatch, caplog):
    # The donor arrives on campus at 32000 s and leaves at 55000 s (15:16:40). Class 1 has no return connection
    # after 15:00, so its whole day moves 30 min earlier; class 2 has none at all and drives from its home.
    import logging

    seen = []
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="braunschweig"):
        frames = si.execute(_pt_student_ctx(monkeypatch, _served_by_person_class, seen))

    persons = frames["persons"].set_index("person_id")
    person_class = persons.index.to_series() % 3
    n_class = person_class.value_counts()
    assert set(n_class.index) == {0, 1, 2}
    trips = frames["trips"]
    trips = trips.assign(person_class=trips["person_id"] % 3)
    by_class = {c: trips[trips["person_class"] == c] for c in (0, 1, 2)}
    out_0 = set(by_class[0].loc[by_class[0]["trip_index"] == 0, "departure_time"])
    assert len(out_0) == 1                                              # one donor, one gate: one seeded departure

    # connection_found (the primary path): pt, times untouched
    assert (by_class[0]["mode"] == "pt").all()
    assert set(by_class[0].loc[by_class[0]["trip_index"] == 1, "departure_time"]) == {55000.0}
    # day_shifted: pt, the WHOLE day 1800 s earlier, the time on campus kept
    assert (by_class[1]["mode"] == "pt").all()
    assert set(by_class[1].loc[by_class[1]["trip_index"] == 0, "departure_time"]) == {min(out_0) - 1800.0}
    assert set(by_class[1].loc[by_class[1]["trip_index"] == 1, "departure_time"]) == {55000.0 - 1800.0}
    education = frames["activities"][frames["activities"]["purpose"] == "education"]
    assert set(education["end_time"] - education["start_time"]) == {55000.0 - 32000.0}
    # to_car: car, times untouched, a car and car availability
    assert (by_class[2]["mode"] == "car").all()
    assert set(by_class[2].loc[by_class[2]["trip_index"] == 1, "departure_time"]) == {55000.0}
    assert (persons["car_availability"] == np.where(person_class == 2, "all", "none")).all()
    car_owners = set(frames["vehicles"].loc[frames["vehicles"]["mode"] == "car", "owner_id"])
    assert car_owners == set(person_class.index[person_class == 2])

    # the probe routes home -> campus and back from the written locations
    locations = frames["locations"]
    home = locations[locations["activity_index"] == 0].set_index("person_id").geometry
    campus = locations[locations["activity_index"] == 1].set_index("person_id").geometry
    first_call = seen[0]
    assert len(first_call) == 2 * len(persons)                          # both trips of every pt day, unshifted
    person = first_call["identifier"].str.split(":").str[0].astype(int).to_numpy()
    outbound = first_call["identifier"].str.endswith(":out").to_numpy()
    origin = np.where(outbound[:, None], np.column_stack([home.x[person], home.y[person]]),
                      np.column_stack([campus.x[person], campus.y[person]]))
    np.testing.assert_allclose(first_call[["origin_x", "origin_y"]].to_numpy(), origin)

    report = frames["pt_connection"]
    assert report["n_pt_days"] == len(persons)
    assert report["actions"]["connection_found"] == n_class[0]
    assert report["actions"]["day_shifted"] == n_class[1] and report["actions"]["to_car"] == n_class[2]
    # a third of the days drive: the fallback rate is logged as a WARNING of the student stage
    warnings = [r.getMessage() for r in caplog.records
                if r.levelno == logging.WARNING and r.name.endswith("incommuter_pt_connections")]
    assert any("pt student in-commuter days" in message for message in warnings), warnings


def test_student_pt_days_are_not_checked_when_the_check_is_off(monkeypatch):
    from braunschweig.synthesis import incommuters

    ctx = _pt_student_ctx(monkeypatch, _served_between(0.0, -1.0))
    ctx._cfg["braunschweig.incommuters.pt_connection_check.enabled"] = False
    monkeypatch.setattr(incommuters, "_pt_check", lambda context: pytest.fail("the router must not be built"))

    frames = si.execute(ctx)

    assert (frames["trips"]["mode"] == "pt").all() and "pt_connection" not in frames


def test_student_households_follow_the_mode():
    """ADR-0191: a pt student's household has no car (it was 'all' for every household)."""
    ids = pd.DataFrame({"person_id": [100, 101], "household_id": [50, 51]})
    donors = with_donor_household(pd.DataFrame({"person_id": [1, 2]}))
    households = si._build_student_households(ids, donors, ["car", "pt"])
    assert households.set_index("household_id")["car_availability"].to_dict() == {50: "all", 51: "none"}


# ---------------------------------------------------------------------------
# The student in-commuter carries the household of its MiD donor, drawn weighted from the adult student donors
# with a similar education distance and tilted to the income level of its origin Kreis (ADR-0191).
# ---------------------------------------------------------------------------

def _student_donor_frame(*rows):
    """One donor per row dict (``person_id`` required) over the household columns of the fixture."""
    return pd.DataFrame(
        [{**DONOR_HOUSEHOLD, "studies": True, "employed": False, "age": 22, **row} for row in rows])


def _student_stage_ctx(monkeypatch, donors, inkar=None, min_pool=None):
    """The mocked student stage with ``donors`` as the MiD persons (every donor with the trips of donor 10)."""
    ctx = _mocked_full_ctx()
    _patch_mocked_geodata(monkeypatch, ctx)
    _hh, _persons, trips = ctx._stages["hts"]
    donor_trips = pd.concat(
        [trips.assign(person_id=pid) for pid in donors["person_id"]], ignore_index=True)
    ctx._stages["hts"] = (None, donors, donor_trips)
    if inkar is not None:
        ctx._stages["braunschweig.data.inkar.household_income"] = inkar
    if min_pool is not None:
        ctx._cfg["braunschweig.student_incommuters.donor_min_effective_pool"] = min_pool
    return ctx


def test_student_carries_its_donor_household_and_only_eligible_adult_donors_are_drawn(monkeypatch):
    """Donor 1 is the only eligible one: 2 is a school child, 3 reports a weekend day, 4 has no household
    record, 5 has no weight, 6 has no education leg distance. Every student carries donor 1's household."""
    rows = [
        {"person_id": 1, "household_income_eur": 2400.0, "household_size": 2, "consumption_units": 1.5},
        {"person_id": 2, "age": 12},
        {"person_id": 3, "weekday_reporting_day": False},
        {"person_id": 4, "household_income_eur": np.nan},
        {"person_id": 5, "donor_weight": 0.0},
        {"person_id": 6, "education_distance_km": np.nan},
    ]
    frames = si.execute(_student_stage_ctx(monkeypatch, _student_donor_frame(*rows)))

    persons, households = frames["persons"], frames["households"]
    assert len(persons) > 0
    assert set(persons["hts_id"]) == {1}
    assert set(persons["household_income_eur"]) == {2400.0}
    assert set(persons["household_size"]) == {2}
    assert set(persons["consumption_units"]) == {1.5}
    assert persons["income_per_consumption_unit_eur"].to_numpy() == pytest.approx(1600.0)
    assert not persons["high_income"].any()
    assert set(households["household_income_eur"]) == {2400.0}
    merged = persons.merge(households, on="household_id", suffixes=("_person", "_household"))
    assert (merged["car_availability_person"] == merged["car_availability_household"]).all()
    assert frames["donor_draw"]["n_agents"] == len(persons)
    # the primary path: the one eligible donor reaches the fixture's minimum pool of 1.0, no whole-pool window
    assert frames["donor_draw"]["n_whole_pool_window"] == 0


def test_student_draw_is_tilted_to_the_origin_kreis(monkeypatch):
    """Income per person 1000 and 3000 (mean 2000); the INKAR scale 1.25 targets 2500, so the tilted weights
    give P(donor 2) = 0.75 against 0.5 untilted."""
    donors = _student_donor_frame(
        {"person_id": 1, "household_income_eur": 1000.0, "household_size": 1, "consumption_units": 1.0},
        {"person_id": 2, "household_income_eur": 3000.0, "household_size": 1, "consumption_units": 1.0})
    inkar = pd.DataFrame({"ars5": ["03402"], "scale": [1.25]})
    frames = si.execute(_student_stage_ctx(monkeypatch, donors, inkar=inkar, min_pool=2.0))

    persons = frames["persons"]
    n = len(persons)
    assert n >= 200                 # enough agents for the share to separate 0.75 from 0.5
    # The share of donor 2 is binomial(n, 0.75): its standard deviation is sqrt(0.75 * 0.25 / n). Four of them
    # below 0.75 (about 0.67 at the fixture's n) still lies far above the untilted 0.5.
    share = (persons["hts_id"] == 2).mean()
    assert share > 0.75 - 4 * np.sqrt(0.75 * 0.25 / n)
    assert share > 0.6
    report = frames["donor_draw"]
    assert report["tilted"] is True and report["n_target_not_reached"] == 0
    assert report["n_without_kreis_scale"] == 0


def test_an_inkar_frame_keyed_differently_from_the_origin_kreise_fails(monkeypatch):
    """Every student has no Kreis scale: a broken Kreis key, not a few Kreise missing from the table. The
    fixture's agent count (498) is above ``FALLBACK_RAISE_MIN_AGENTS``."""
    inkar = pd.DataFrame({"ars5": ["99999"], "scale": [1.1]})
    with pytest.raises(ValueError, match="no INKAR scale"):
        si.execute(_student_stage_ctx(monkeypatch, _student_donor_frame({"person_id": 1}), inkar=inkar))


def test_only_school_age_student_donors_fail_naming_the_age_bound(monkeypatch):
    donors = _student_donor_frame({"person_id": 1, "age": 12}, {"person_id": 2, "age": 16})
    with pytest.raises(ValueError, match=r"at least 18 years.*all 2 student donors"):
        si.execute(_student_stage_ctx(monkeypatch, donors))


def test_a_student_pool_below_the_minimum_draws_from_the_whole_pool(monkeypatch):
    donors = _student_donor_frame({"person_id": 1})
    frames = si.execute(_student_stage_ctx(monkeypatch, donors, min_pool=300.0))

    assert len(frames["persons"]) > 0
    assert frames["donor_draw"]["n_whole_pool_window"] == len(frames["persons"])


@pytest.mark.parametrize("column", [
    "household_income_eur", "economic_status", "household_size", "consumption_units", "donor_weight",
    "weekday_reporting_day", "education_distance_km", "age"])
def test_a_student_donor_frame_without_a_required_column_raises(monkeypatch, column):
    donors = _student_donor_frame({"person_id": 1}).drop(columns=[column])
    with pytest.raises(ValueError, match=column):
        si.execute(_student_stage_ctx(monkeypatch, donors))


def test_a_student_donor_frame_without_age_names_the_demographics_key(monkeypatch):
    """Without the MiD donor demographics the age is missing: the message names the config key to switch on."""
    from braunschweig.data.hts import mid_donor

    donors = _student_donor_frame({"person_id": 1}).drop(columns=["age"])
    with pytest.raises(ValueError, match=mid_donor.KEY_DEMOGRAPHICS):
        si.execute(_student_stage_ctx(monkeypatch, donors))


@pytest.mark.parametrize("n_children, level", [(9, "INFO"), (19, "WARNING")])
def test_student_donor_age_exclusion_logs_info_within_the_warn_bound_and_warning_above(
        caplog, n_children, level):
    """One adult next to 9 children excludes 90% (the bound itself), next to 19 children 95%."""
    import logging

    donors = _student_donor_frame(
        {"person_id": 0, "age": 22}, *[{"person_id": i, "age": 12} for i in range(1, n_children + 1)])
    with caplog.at_level(logging.DEBUG, logger="braunschweig.synthesis.student_incommuters"):
        si._adult_student_donors(donors, 18)
    assert {r.levelname for r in caplog.records} == {level}


def test_empty_frames_carry_the_empty_donor_draw_report():
    assert si._empty_frames()["donor_draw"]["n_agents"] == 0
