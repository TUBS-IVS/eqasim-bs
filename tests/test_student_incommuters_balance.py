"""The student in-commuters from the origin-destination table T (issue #140, Phase 4, design B6).

What the ON path of ``braunschweig.synthesis.student_incommuters`` can get wrong: the balance (every site, every
origin Kreis and the total within one person of f_eff x sampling rate x T, no site without its outside rows), the
commute length T implies (a far origin must not be shortened to its gate point; the fallback counted), the home drawn
by its distance to the site and the length taken from it, the departure of the drivers by their direct way, the
effective day factor per day-absence mode, the stage wiring (inputs per switch state, the refusal, the residents'
placement left unread) and the byte-identical OFF path against the output of the code before the switch.
"""
from __future__ import annotations

import json
import logging
import os
import shutil

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.analysis.simwrapper import student_commuters
from braunschweig.constants import ROUTED_DETOUR_FACTOR
from braunschweig.data.education import student_flows_inputs as flows_inputs
from braunschweig.data.education import student_incommuter_counts as sic
from braunschweig.synthesis import incommuters
from braunschweig.synthesis import student_incommuters as si
from tests.test_student_incommuters_stage import _mocked_full_ctx, _patch_mocked_geodata

DATA = os.path.join("eqasim-data", "data")
T_PATH = os.path.join(DATA, "braunschweig", "schools", "student_od_table.csv")
ART_ACADEMY = "Hochsch. f. Bildende Künste Braunschweig | 03101000"
GOLDEN = os.path.join("tests", "fixtures", "student_incommuters_off_golden")
FLOWS_GOLDEN = os.path.join("tests", "fixtures", "student_incommuters_flows_golden")
GOLDEN_FRAMES = ("persons", "households", "trips", "activities", "locations", "vehicles")
TU = "TU Braunschweig | 03101000"


# ------------------------------------------------------------------------------------------------ the balance
@pytest.mark.parametrize("sampling_rate", [1.0, 0.1])
def test_balance_keeps_every_site_origin_and_total_within_one_person_on_t(sampling_rate):
    od = flows_inputs.load_od_table(T_PATH)
    seed = flows_inputs.outside_seed(od)
    f_eff = 0.32
    balance = sic.balance_incommuter_counts(seed, f_eff, sampling_rate, np.random.default_rng(7))

    assert list(balance.columns) == ["orig_ars5", "destination_id", "n"] and balance["n"].dtype == np.int64
    assert len(balance) == len(seed) and (balance["n"] >= 0).all()
    real = seed.assign(real=seed["seed"] * f_eff * sampling_rate)
    for key, column in (("orig_ars5", "home_ars5"), ("destination_id", "destination_id")):
        got = balance.groupby(key)["n"].sum()
        want = real.groupby(column)["real"].sum()
        assert (got.reindex(want.index) - want).abs().max() < 1.0, key
    assert abs(balance["n"].sum() - real["real"].sum()) < 1.0
    if sampling_rate == 1.0:
        # Every site of T gets its own outside rows, the art academy included (since Task 1b).
        sites_with_agents = set(balance.loc[balance["n"] > 0, "destination_id"])
        assert sites_with_agents == set(seed["destination_id"]) and ART_ACADEMY in sites_with_agents
    again = sic.balance_incommuter_counts(seed, f_eff, sampling_rate, np.random.default_rng(7))
    pd.testing.assert_frame_equal(balance, again)


def test_balance_refuses_a_factor_outside_the_unit_interval():
    seed = pd.DataFrame({"home_ars5": ["03402"], "destination_id": [TU], "seed": [10.0]})
    with pytest.raises(ValueError, match="f_eff"):
        sic.balance_incommuter_counts(seed, 0.0, 1.0, np.random.default_rng(0))


# ------------------------------------------------------------------------------------------------ commute length
_WEIGHTS = {"short": 1.0, "middle": 1.0, "long": 0.3, "max_commute_km": 100.0}


def _communes(*rows):
    return gpd.GeoDataFrame({"ars5": [r[0] for r in rows], "ewz": [r[1] for r in rows]},
                            geometry=[Point(r[2], 0.0) for r in rows], crs="EPSG:25832")


def test_a_far_origin_gets_the_length_of_its_communes_not_of_its_gate():
    """The populous commune beyond the maximum commute distance carries no weight; the drawn commune 90 km away
    gives the length, far beyond the gate point 10 km from the site."""
    gemeinden = _communes(("09999", 1_000.0, 90_000.0), ("09999", 1_000_000.0, 150_000.0))
    gate_km = 10.0
    lengths = [sic.commute_length_km("09999", (0.0, 0.0), gemeinden, _WEIGHTS, np.random.default_rng(s),
                                     od_distance_km=120.0) for s in range(5)]
    for routed_km, branch in lengths:
        assert branch == sic.COMMUTE_COMMUNE_CURVE
        assert routed_km == pytest.approx(90.0 * ROUTED_DETOUR_FACTOR)
        assert routed_km > gate_km * ROUTED_DETOUR_FACTOR


@pytest.mark.parametrize("gemeinden", [None, _communes(("09999", 1_000.0, 150_000.0)),
                                       _communes(("08888", 1_000.0, 50_000.0))])
def test_the_cell_distance_of_t_is_the_counted_fallback(gemeinden):
    routed_km, branch = sic.commute_length_km("09999", (0.0, 0.0), gemeinden, _WEIGHTS, np.random.default_rng(0),
                                              od_distance_km=120.0)
    assert branch == sic.COMMUTE_OD_CELL and routed_km == pytest.approx(120.0 * ROUTED_DETOUR_FACTOR)


# ------------------------------------------------------------------------------------------------ day factor
class _Ctx:
    def __init__(self, cfg):
        self._cfg = cfg

    def config(self, key):
        return self._cfg[key]


def _day_factor_cfg(day_absence, cells=True):
    return {"data_path": DATA, si.KEY_DAY_ABSENCE_ENABLED: day_absence, si.KEY_DAY_ABSENCE_STUDENT_CELLS: cells,
            si.KEY_LEVEL_TABLE_PATH: si.DEFAULT_LEVEL_TABLE_PATH,
            flows_inputs.KEY_HOME_AREA_KREISE: flows_inputs.default_home_area_kreise()}


def test_the_effective_day_factor_follows_the_away_shares_the_run_applies():
    srv_dir = os.path.join(DATA, "braunschweig", "srv")
    e = flows_inputs.education_leg_share(srv_dir)
    away = flows_inputs.away_share_by_area(srv_dir)
    f_off, mode_off = si.effective_day_factor_of_run(_Ctx(_day_factor_cfg(False)))
    f_cells, mode_cells = si.effective_day_factor_of_run(_Ctx(_day_factor_cfg(True)))
    assert (mode_off, mode_cells) == (flows_inputs.ABSENCE_MODE_OFF, flows_inputs.ABSENCE_MODE_CELLS)
    assert f_off == pytest.approx(e)
    assert e * (1 - max(away.values())) < f_cells < e * (1 - min(away.values()))
    with pytest.raises(ValueError, match=si.KEY_DAY_ABSENCE_STUDENT_CELLS):
        si.effective_day_factor_of_run(_Ctx(_day_factor_cfg(True, cells=False)))


# ------------------------------------------------------------------------------------------------ stage wiring
class _ConfigureContext:
    def __init__(self, overrides=None):
        self.overrides = overrides or {}
        self.stages = []
        self.keys = []

    def config(self, key, default=None, **kwargs):
        self.keys.append(key)
        return self.overrides.get(key, {"cordon_enabled": True}.get(key, default))

    def stage(self, name, **kwargs):
        self.stages.append(name)


def test_configure_declares_the_inputs_of_each_path_and_refuses_cells_off():
    on, off = _ConfigureContext(), _ConfigureContext({flows_inputs.KEY_FLOWS_ENABLED: False})
    si.configure(on)
    si.configure(off)
    placement = "synthesis.population.spatial.primary.locations"
    assert placement not in on.stages and placement in off.stages
    assert set(off.stages) - {placement} == set(on.stages)
    for key in (si.KEY_HOME_BY_SITE_DISTANCE, si.KEY_DIRECT_TIME, incommuters.KEY_GATE_TIME_MODEL):
        assert key in on.keys and key not in off.keys
    with pytest.raises(ValueError, match=si.KEY_DAY_ABSENCE_STUDENT_CELLS):
        si.configure(_ConfigureContext({si.KEY_DAY_ABSENCE_STUDENT_CELLS: False}))


@pytest.mark.parametrize("direct_time", [True, False])
def test_the_direct_time_requests_the_network_without_the_timetable_check(direct_time):
    from braunschweig.synthesis import incommuter_pt_connections

    context = _ConfigureContext({incommuter_pt_connections.KEY_ENABLED: False, si.KEY_DIRECT_TIME: direct_time})
    si.configure(context)
    assert ("matsim.scenario.supply.processed" in context.stages) is direct_time


def test_repeated_keys_match_their_owners():
    from braunschweig.data.schools import university_facilities
    from braunschweig.synthesis.day_absence import absence_stage

    assert (si.KEY_OD_TABLE_PATH, si.DEFAULT_OD_TABLE_PATH) == (
        university_facilities.KEY_OD_TABLE_PATH, university_facilities.DEFAULT_OD_TABLE_PATH)
    assert (si.KEY_DESTINATION_POINTS_PATH, si.DEFAULT_DESTINATION_POINTS_PATH) == (
        university_facilities.KEY_DESTINATION_POINTS_PATH, university_facilities.DEFAULT_DESTINATION_POINTS_PATH)
    assert (si.KEY_DAY_ABSENCE_ENABLED, si.DEFAULT_DAY_ABSENCE_ENABLED) == (
        absence_stage.KEY_ENABLED, absence_stage.DEFAULT_ENABLED)
    assert (si.KEY_DAY_ABSENCE_STUDENT_CELLS, si.DEFAULT_DAY_ABSENCE_STUDENT_CELLS) == (
        absence_stage.KEY_STUDENT_CELLS, absence_stage.DEFAULT_STUDENT_CELLS)


_SITE_POINT = (10_000.0, 500.0)
_TOY_T_HEADER = (
    "# Toy table T for the in-commuter stage test.\n"
    "# Weight rule: weight_rule=commune_curve, max_commute_km=100\n"
    "# Weights: short=1 middle=1 long=0.3\n")


#: Car network of the toy stage: per commune of ``_RING_COMMUNES`` in the ring one short link beside the home (300, 400
#: and 500 m away) and one long link to the campus link, 100 m north of the two buildings. A home starts at the nearer
#: end of its link; the building at x = 700 ends at c1, the one at x = 500 lies halfway and takes the faster end.
_HOME_LINKS = {
    "east": """
 <link id="e_home" from="e1" to="e0" length="1500" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
 <link id="e_way" from="e0" to="c1" length="36000" freespeed="30" capacity="1000" permlanes="1" modes="car"/>""",
    "north": """
 <link id="n_home" from="n1" to="n0" length="3000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
 <link id="n_way" from="n0" to="c1" length="45000" freespeed="25" capacity="1000" permlanes="1" modes="car"/>""",
    "west": """
 <link id="w_home" from="w1" to="w0" length="2000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
 <link id="w_way" from="w0" to="c0" length="45000" freespeed="30" capacity="1000" permlanes="1" modes="car"/>"""}


def _toy_network(*homes):
    return """<?xml version="1.0" encoding="UTF-8"?>
<network><nodes>
 <node id="c0" x="0" y="600"/><node id="c1" x="1000" y="600"/>
 <node id="e0" x="24500" y="800"/><node id="e1" x="26000" y="800"/>
 <node id="n0" x="9000" y="30900"/><node id="n1" x="12000" y="30900"/>
 <node id="w0" x="-33500" y="1000"/><node id="w1" x="-35500" y="1000"/>
</nodes><links>
 <link id="campus_east" from="c0" to="c1" length="1000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
 <link id="campus_west" from="c1" to="c0" length="1000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
""" + "".join(_HOME_LINKS[home] for home in homes) + "\n</links></network>"


def _patch_network(monkeypatch, tmp_path, *homes):
    """The stage's network times on :func:`_toy_network`, with 60 km/h in the ring and 40 km/h in the region."""
    from tests.test_incommuters import _gt_lookup

    lookup = _gt_lookup(tmp_path, network=_toy_network(*homes), max_home_snap_distance_m=5000.0)
    monkeypatch.setattr(incommuters, "_gate_time_lookup", lambda context, gates: (
        lookup, {"model": incommuters.GATE_TIME_MODEL_NETWORK, "home_gap_speed_kmh": 60.0, "work_gap_speed_kmh": 40.0}))


def _flows_ctx(monkeypatch, tmp_path, outside_heads=(("03402", 70.0, 1000.0),), header=_TOY_T_HEADER):
    """The mocked stage of ``tests/test_student_incommuters_stage.py`` with the flows on: the committed level, SrV and
    student mode tables, a toy T with the outside origins ``outside_heads`` (Kreis, distance in km, heads; by default
    only the mocked commune 70 km away, Kreis 03402), and the facilities of the ON path (two buildings of the TU). The
    residents' placement is removed: reading it fails. The stage directory (``context.path()``) is ``tmp_path/stage``.
    Every other key has the default ``configure`` declares, so the home and departure rules are on (ADR-0289), the
    latter on the toy network."""
    for relative in (si.DEFAULT_LEVEL_TABLE_PATH,
                     os.path.join("braunschweig", "srv", flows_inputs.PARAMETERS_TABLE),
                     os.path.join("braunschweig", "srv", flows_inputs.PARAMETERS_BY_AREA_TABLE),
                     os.path.join("braunschweig", "mid", "mid2023_student_education_distance_mode.csv")):
        os.makedirs(tmp_path / os.path.dirname(relative), exist_ok=True)
        shutil.copyfile(os.path.join(DATA, relative), tmp_path / relative)
    t = pd.DataFrame([{
        "home_ars5": home, "home_in_region": home == "03101", "destination_id": TU, "institution": "TU Braunschweig",
        "site_kreis_ars5": "03101", "scope": "local", "enrollment_persons": 1200, "distance_km": km,
        "coeff_short": 0, "coeff_middle": 0, "coeff_long": 0, "origin_persons_scaled": heads,
        "upper_bound_persons_scaled": heads, "weight": 1, "students_persons": heads, "movers_persons": 0,
        "cell_kind": "local" if home == "03101" else "commuter"} for home, km, heads in
        (("03101", 0.0, 200.0), *outside_heads)])
    os.makedirs(tmp_path / "braunschweig" / "schools", exist_ok=True)
    with open(tmp_path / si.DEFAULT_OD_TABLE_PATH, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(header)
        t.to_csv(handle, index=False)
    # The site point of T lies 9.5 km east of the buildings, so a length measured to a building differs from it.
    pd.DataFrame({"destination_id": [TU], "x": [_SITE_POINT[0]], "y": [_SITE_POINT[1]]}).to_csv(
        tmp_path / si.DEFAULT_DESTINATION_POINTS_PATH, index=False, encoding="utf-8")
    ctx = _mocked_full_ctx()
    _patch_mocked_geodata(monkeypatch, ctx)
    del ctx._stages["synthesis.population.spatial.primary.locations"]
    ctx._stages["braunschweig.data.schools.university_facilities"] = gpd.GeoDataFrame(
        {"location_id": ["uni_tu_0", "uni_tu_1"], "capacity": [900.0, 300.0], "destination_id": [TU, TU]},
        geometry=[Point(500, 500), Point(700, 500)], crs="EPSG:25832")
    ctx._cfg.update({"data_path": str(tmp_path), flows_inputs.KEY_FLOWS_ENABLED: True,
                     si.KEY_OD_TABLE_PATH: si.DEFAULT_OD_TABLE_PATH,
                     si.KEY_DESTINATION_POINTS_PATH: si.DEFAULT_DESTINATION_POINTS_PATH,
                     si.KEY_LEVEL_TABLE_PATH: si.DEFAULT_LEVEL_TABLE_PATH,
                     flows_inputs.KEY_HOME_AREA_KREISE: flows_inputs.default_home_area_kreise(),
                     si.KEY_DAY_ABSENCE_ENABLED: True, si.KEY_DAY_ABSENCE_STUDENT_CELLS: True,
                     si.KEY_MODE_BAND_MIN_PERSONS: si.DEFAULT_MODE_BAND_MIN_PERSONS,
                     si.KEY_COMMUTE_FALLBACK_WARN_SHARE: si.DEFAULT_COMMUTE_FALLBACK_WARN_SHARE,
                     si.KEY_HOME_BY_SITE_DISTANCE: si.DEFAULT_HOME_BY_SITE_DISTANCE})
    os.makedirs(tmp_path / "stage", exist_ok=True)
    ctx.path = lambda: str(tmp_path / "stage")
    _patch_network(monkeypatch, tmp_path, "east", "north", "west")
    _configure_as_synpp(ctx)
    return ctx


def _configure_as_synpp(ctx):
    """``configure`` on the values of ``ctx``, which take the declared defaults; returns the declared keys and stages."""
    keys, stages = set(), set()

    class _Declare:
        def config(self, key, default=None, **_options):
            keys.add(key)
            return ctx._cfg.setdefault(key, default)

        def stage(self, name, alias=None):
            stages.add(alias or name)

    si.configure(_Declare())
    return keys, stages


def _execute_as_synpp(ctx):
    """``configure``, then ``execute``, which may read declared keys and stages only (synpp's contract)."""
    keys, stages = _configure_as_synpp(ctx)

    class _Execute:
        path = staticmethod(ctx.path)

        def config(self, key):
            assert key in keys, f"{key} is read but not declared"
            return ctx._cfg[key]

        def stage(self, name):
            assert name in stages, f"{name} is read but not declared"
            return ctx.stage(name)

    return si.execute(_Execute())


#: ``[ars5, gem_ags, ewz, x, y]``: Kreis 03402 with three communes in the 45 km ring, 15, 30 and 44 km from the site
#: point, and Kreis 03403 with one commune outside the ring.
_RING_COMMUNES = (("03402", "03402001", 1_000.0, 25_000.0, 500.0), ("03402", "03402002", 20_000.0, 10_000.0, 30_500.0),
                  ("03402", "03402003", 60_000.0, -34_000.0, 500.0), ("03403", "03403001", 9_000.0, 50_000.0, 50_000.0))
#: Steeper weights than the toy T's: over 15 to 44 km the curve then separates the communes from population alone.
_RING_T_HEADER = _TOY_T_HEADER.replace("short=1 middle=1 long=0.3", "short=1 middle=0.3 long=0.1")


def _ring_flows_ctx(monkeypatch, tmp_path):
    """:func:`_flows_ctx` with the communes ``_RING_COMMUNES`` and three donors 20, 45 and 80 km from their education,
    so home, commute length, donor and mode differ between the students."""
    from tests.test_student_incommuters_stage import _student_donor_frame

    ctx = _flows_ctx(monkeypatch, tmp_path, outside_heads=(("03402", 35.0, 1000.0), ("03403", 64.0, 100.0)),
                     header=_RING_T_HEADER)
    ars5, gem_ags, ewz, x, y = zip(*_RING_COMMUNES)
    ctx._stages["_fake_gemeinden"] = gpd.GeoDataFrame(
        {"ars5": ars5, "gem_ags": gem_ags, "ewz": ewz}, geometry=gpd.points_from_xy(x, y), crs="EPSG:25832")
    _patch_mocked_geodata(monkeypatch, ctx)
    ctx._stages["braunschweig.data.inkar.household_income"] = pd.DataFrame(
        {"ars5": ["03402", "03403"], "scale": [1.0, 1.0]})
    donors = {10: (20.0, 32_000.0, 55_000.0), 11: (45.0, 36_000.0, 50_000.0), 12: (80.0, 39_000.0, 64_000.0)}
    ctx._stages["hts"] = (
        None,
        _student_donor_frame(*({"person_id": donor, "education_distance_km": km} for donor, (km, *_) in donors.items())),
        pd.DataFrame([{"person_id": donor, "departure_time": departure, "arrival_time": departure + 2_000.0,
                       "preceding_purpose": preceding, "following_purpose": following}
                      for donor, (_km, arrive_mid, depart_mid) in donors.items()
                      for departure, preceding, following in ((arrive_mid - 2_000.0, "home", "education"),
                                                              (depart_mid, "education", "home"))]))
    return ctx


def test_on_path_injects_the_balance_with_sites_buildings_and_the_length_t_implies(monkeypatch, tmp_path, caplog):
    ctx = _flows_ctx(monkeypatch, tmp_path)
    f_eff, _mode = si.effective_day_factor_of_run(ctx)
    with caplog.at_level(logging.INFO, logger=si.__name__):
        frames = si.execute(ctx)
    persons = frames["persons"]

    # Count: f_eff x sampling rate (0.5) x the 1000 outside heads, within one person; only the outside origin.
    assert abs(len(persons) - f_eff * 0.5 * 1000.0) < 1.0
    assert set(persons["orig_ars5"]) == {"03402"} and set(persons["dest_commune"]) == {"03101"}
    assert set(persons["destination_id"]) == {TU}
    # The education location is a building of the site, both drawn (capacity 900 : 300).
    assert set(persons["education_building_id"]) == {"uni_tu_0", "uni_tu_1"}
    locations = frames["locations"]
    campus = locations[locations["activity_index"] == 1].set_index("person_id").geometry
    assert set(zip(campus.x, campus.y)) == {(500.0, 500.0), (700.0, 500.0)}
    # The home is the gate (the commune lies outside the 45 km ring), the commute length the commune's 70 km.
    home = locations[locations["activity_index"] == 0].set_index("person_id").geometry
    home_km = np.hypot(home.x.to_numpy() - campus.x.to_numpy(), home.y.to_numpy() - campus.y.to_numpy()) / 1000.0
    assert (persons["commute_length_source"] == sic.COMMUTE_COMMUNE_CURVE).all()
    assert (persons["home_branch"] == si.HOME_BRANCH_GATE).all()
    # Measured from the only commune (50 km, 50 km) to T's site point, not to the building: 40 km east, 49.5 km north.
    site_km = np.hypot(50_000.0 - _SITE_POINT[0], 50_000.0 - _SITE_POINT[1]) / 1000.0
    np.testing.assert_allclose(persons["commute_length_km"].to_numpy(), site_km * ROUTED_DETOUR_FACTOR)
    assert (persons["commute_length_km"].to_numpy() > 10 * home_km * ROUTED_DETOUR_FACTOR).all()
    assert set(persons["car_availability"]) <= {"all", "none"}
    assert "gate fallback" in caplog.text and "03402" in caplog.text

    # The OD analysis runs on the ON frame.
    out = tmp_path / "simwrapper"
    student_commuters.write_outputs(persons, pd.Series(home_km), str(out))
    od = pd.read_csv(out / "student_commuter_od.csv", dtype={"from_ars5": str, "to_commune": str})
    assert od.to_dict("records") == [{"from_ars5": "03402", "to_commune": "03101", "value": len(persons)}]
    assert (out / "student_commute_distance.csv").is_file()


def test_a_commune_inside_the_ring_gives_the_in_ring_home_branch(monkeypatch, tmp_path):
    """The mocked commune moved 30 km from the site (inside the 45 km ring of the fixture): its agents take the
    population-weighted in-ring home point, not the gate (the gate case is the test above)."""
    ctx = _flows_ctx(monkeypatch, tmp_path)
    near = ctx._stages["_fake_gemeinden"].copy()
    near.geometry = [Point(10_000.0, 30_500.0)]
    ctx._stages["_fake_gemeinden"] = near
    _patch_mocked_geodata(monkeypatch, ctx)
    persons = si.execute(ctx)["persons"]
    assert len(persons) > 0
    assert (persons["home_branch"] == si.HOME_BRANCH_IN_RING).all()


def test_validate_requires_the_flows_tables_only_when_the_stage_injects(tmp_path):
    archive = tmp_path / "germany" / "vg250.zip"
    os.makedirs(archive.parent)
    archive.write_bytes(b"placeholder")
    values = {"data_path": str(tmp_path), "germany.population_path": "germany/vg250.zip", "cordon_enabled": True,
              "cordon_student_incommuters_enabled": None, "education_gravity_enabled": False,
              "braunschweig.incommuters.pt_connection_check.enabled": False,
              flows_inputs.KEY_FLOWS_ENABLED: True, si.KEY_OD_TABLE_PATH: si.DEFAULT_OD_TABLE_PATH,
              si.KEY_DESTINATION_POINTS_PATH: si.DEFAULT_DESTINATION_POINTS_PATH,
              si.KEY_LEVEL_TABLE_PATH: si.DEFAULT_LEVEL_TABLE_PATH, si.KEY_DIRECT_TIME: False}
    assert list(si.validate(_Ctx(values))["files"]) == ["vg250_ew"]   # the injection is skipped: no table needed
    with pytest.raises(RuntimeError, match=si.KEY_OD_TABLE_PATH):
        si.validate(_Ctx({**values, "education_gravity_enabled": True}))


def test_the_walking_values_of_the_connection_check_enter_the_cache_token(tmp_path):
    archive = tmp_path / "germany" / "vg250.zip"
    os.makedirs(archive.parent)
    archive.write_bytes(b"placeholder")
    values = {"data_path": str(tmp_path), "germany.population_path": "germany/vg250.zip", "cordon_enabled": True,
              "cordon_student_incommuters_enabled": None, "education_gravity_enabled": True,
              "braunschweig.incommuters.pt_connection_check.enabled": True, "model_parameters_path": None,
              flows_inputs.KEY_FLOWS_ENABLED: False}
    assert si.validate(_Ctx(values))["walking"] == {"speed_m_s": 1.25, "detour_factor": 1.3}
    assert "walking" not in si.validate(_Ctx({**values, "braunschweig.incommuters.pt_connection_check.enabled": False}))


def test_the_crossing_penalty_of_the_direct_way_enters_the_cache_token(tmp_path, monkeypatch):
    archive = tmp_path / "germany" / "vg250.zip"
    os.makedirs(archive.parent)
    archive.write_bytes(b"placeholder")
    monkeypatch.setattr(si, "_flows_table_paths", lambda context: {})
    values = {"data_path": str(tmp_path), "germany.population_path": "germany/vg250.zip", "cordon_enabled": True,
              "cordon_student_incommuters_enabled": None, "education_gravity_enabled": True,
              "braunschweig.incommuters.pt_connection_check.enabled": False, "model_parameters_path": None,
              "braunschweig.incommuters.gate_time_model": "network_free_flow",
              flows_inputs.KEY_FLOWS_ENABLED: True, si.KEY_DIRECT_TIME: True}
    assert si.validate(_Ctx(values))["crossing_penalty_s"] == 4.2
    assert "crossing_penalty_s" not in si.validate(_Ctx({**values, si.KEY_DIRECT_TIME: False}))


def test_validate_names_a_missing_destination_points_file(tmp_path):
    """Every other table of the ON path exists; only the destination-points file is absent: the run stops at DAG time
    and the message names that file."""
    archive = tmp_path / "germany" / "vg250.zip"
    os.makedirs(archive.parent)
    archive.write_bytes(b"placeholder")
    for relative in (si.DEFAULT_OD_TABLE_PATH, si.DEFAULT_LEVEL_TABLE_PATH,
                     os.path.join("braunschweig", "srv", flows_inputs.PARAMETERS_TABLE),
                     os.path.join("braunschweig", "srv", flows_inputs.PARAMETERS_BY_AREA_TABLE),
                     os.path.join("braunschweig", "mid", "mid2023_student_education_distance_mode.csv")):
        os.makedirs(tmp_path / os.path.dirname(relative), exist_ok=True)
        shutil.copyfile(os.path.join(DATA, relative), tmp_path / relative)
    values = {"data_path": str(tmp_path), "germany.population_path": "germany/vg250.zip", "cordon_enabled": True,
              "cordon_student_incommuters_enabled": None, "education_gravity_enabled": True,
              "braunschweig.incommuters.pt_connection_check.enabled": False,
              flows_inputs.KEY_FLOWS_ENABLED: True, si.KEY_OD_TABLE_PATH: si.DEFAULT_OD_TABLE_PATH,
              si.KEY_DESTINATION_POINTS_PATH: si.DEFAULT_DESTINATION_POINTS_PATH,
              si.KEY_LEVEL_TABLE_PATH: si.DEFAULT_LEVEL_TABLE_PATH, si.KEY_DIRECT_TIME: False}
    with pytest.raises(RuntimeError, match=si.KEY_DESTINATION_POINTS_PATH):
        si.validate(_Ctx(values))


def _normalised(frame):
    """Geometries as WKT and ``int32`` as ``int64`` (the platform's default integer under numpy 1.x)."""
    frame = pd.DataFrame(frame).copy()
    if "geometry" in frame.columns:
        frame["geometry"] = frame["geometry"].map(lambda g: g if g is None or isinstance(g, str) else g.wkt)
    return frame.astype({c: "int64" for c, t in frame.dtypes.items() if str(t) == "int32"})


def _assert_golden_frames(frames, directory):
    for name in GOLDEN_FRAMES:
        expected = pd.read_pickle(os.path.join(directory, f"{name}.pkl.gz"), compression="gzip")
        pd.testing.assert_frame_equal(_normalised(frames[name]), _normalised(expected), obj=name)


def test_flows_output_is_frame_equal_to_the_output_before_the_home_and_departure_rules(monkeypatch, tmp_path):
    """The flows on, homes by population alone, a separately drawn commute length and the flat departure speed (issue
    #875): the frames commit 29094a140 wrote on :func:`_ring_flows_ctx`, stored in ``tests/fixtures``."""
    ctx = _ring_flows_ctx(monkeypatch, tmp_path)
    ctx._cfg.update({si.KEY_HOME_BY_SITE_DISTANCE: False, si.KEY_DIRECT_TIME: False})
    frames = si.execute(ctx)
    persons = frames["persons"]
    # The fixture separates what the rules change: both home branches, all three donors, car and pt.
    assert set(persons["home_branch"]) == {si.HOME_BRANCH_IN_RING, si.HOME_BRANCH_GATE}
    assert set(persons["hts_id"]) == {10, 11, 12} and set(persons["car_availability"]) == {"all", "none"}
    _assert_golden_frames(frames, FLOWS_GOLDEN)
    with open(os.path.join(ctx.path(), si.REPORT_FILE), encoding="utf-8") as handle:
        assert set(json.load(handle)) == {"day_bound", "donor_draw", "home_branch", "commute_length_source"}   # neither rule ran


def _home_points(frames):
    locations = frames["locations"]
    home = locations[locations["activity_index"] == 0].set_index("person_id").geometry
    return home.loc[frames["persons"]["person_id"]]


def test_the_home_follows_the_site_and_gives_the_commute_length(monkeypatch, tmp_path):
    """The homes of the ring follow population x T's weight curve, and each length is the one of the agent's own home
    (not a second draw); the student of the far Kreis keeps the gate and the separate length; nobody moves between
    Kreise or sites; the report on disk accounts for everybody."""
    ctx = _ring_flows_ctx(monkeypatch, tmp_path)
    ctx._cfg["sampling_rate"] = 1.0
    ctx._cfg[si.KEY_HOME_BY_SITE_DISTANCE] = False
    without = si.execute(ctx)["persons"]
    ctx._cfg[si.KEY_HOME_BY_SITE_DISTANCE] = True
    frames = si.execute(ctx)
    persons, home = frames["persons"], _home_points(frames)
    pair = ["orig_ars5", "destination_id"]
    pd.testing.assert_series_equal(persons.groupby(pair).size(), without.groupby(pair).size())

    in_ring = (persons["orig_ars5"] == "03402").to_numpy()
    assert in_ring.any() and (~in_ring).any()
    assert (persons["home_branch"] == np.where(in_ring, si.HOME_BRANCH_IN_RING, si.HOME_BRANCH_GATE)).all()
    site_km = np.hypot(home.x.to_numpy() - _SITE_POINT[0], home.y.to_numpy() - _SITE_POINT[1]) / 1000.0
    length_km = persons["commute_length_km"].to_numpy()
    np.testing.assert_allclose(length_km[in_ring], ROUTED_DETOUR_FACTOR * site_km[in_ring], rtol=0, atol=1e-9)
    assert (persons["commute_length_source"][in_ring] == sic.COMMUTE_HOME_COMMUNE).all()

    # The far Kreis: the only gate (0, 0) as home, the length to its only commune (50 km, 50 km).
    assert set(zip(home.x[~in_ring], home.y[~in_ring])) == {(0.0, 0.0)}
    assert (persons["commute_length_source"][~in_ring] == sic.COMMUTE_COMMUNE_CURVE).all()
    far_km = np.hypot(50_000.0 - _SITE_POINT[0], 50_000.0 - _SITE_POINT[1]) / 1000.0
    np.testing.assert_allclose(length_km[~in_ring], ROUTED_DETOUR_FACTOR * far_km)

    # Population x curve by hand, weights 1/0.3/0.1 at the anchors 17.5, 37.5 and 75 km: 1 at 15 km,
    # 1 - 0.7 x 12.5/20 at 30 km, 0.3 - 0.2 x 6.5/37.5 at 44 km. Population alone would give 1.2, 24.7 and 74.1 %.
    weight = np.array([1_000.0 * 1.0, 20_000.0 * 0.5625, 60_000.0 * (0.3 - 0.2 * 6.5 / 37.5)])
    expected = weight / weight.sum()
    realised = np.array([np.isclose(site_km[in_ring], km).mean() for km in (15.0, 30.0, 44.0)])
    assert realised.sum() == pytest.approx(1.0)
    assert (np.abs(realised - expected) < 3 * np.sqrt(expected * (1 - expected) / in_ring.sum())).all()

    with open(os.path.join(ctx.path(), si.REPORT_FILE), encoding="utf-8") as handle:
        report = json.load(handle)
    assert set(report) == {"home_choice", "direct_time", "day_bound", "donor_draw", "home_branch", "commute_length_source"}
    assert report["home_branch"] == {si.HOME_BRANCH_IN_RING: in_ring.sum(), si.HOME_BRANCH_GATE: (~in_ring).sum()}
    assert report["day_bound"] == frames["day_bound"] and report["donor_draw"]["n_agents"] == len(persons)
    assert report["commute_length_source"] == {sic.COMMUTE_HOME_COMMUNE: in_ring.sum(),
                                               sic.COMMUTE_COMMUNE_CURVE: (~in_ring).sum()}
    counts = report["home_choice"]
    assert (counts["distance_rule"], counts["population_only"], counts["far"]) == (in_ring.sum(), 0, (~in_ring).sum())
    assert counts["weight_share_outside_ring"] == 0.0
    assert counts["mean_home_site_km"] == pytest.approx(site_km[in_ring].mean())


# ------------------------------------------------------------------------------------------------ the departure
#: By hand per home (x) and building (x): the free-flow seconds on the toy network, and the access gap of the home
#: (300, 400, 500 m x 1.3 at 60 km/h). The gap of both buildings: 100 m x 1.3 at 40 km/h.
_NETWORK_S = {(25_000.0, 500.0): 1200.0, (25_000.0, 700.0): 1200.0, (10_000.0, 500.0): 1800.0,
              (10_000.0, 700.0): 1800.0, (-34_000.0, 500.0): 1500.0, (-34_000.0, 700.0): 1600.0}
_HOME_GAP_S = {25_000.0: 23.4, 10_000.0: 31.2, -34_000.0: 39.0}
_CAMPUS_GAP_S = 11.7


def _outbound(frames):
    """One row per student: home and campus x, mode, home branch, donor, departure and arrival of the way to campus."""
    persons = frames["persons"].set_index("person_id")
    locations = frames["locations"]
    x = {index: rows.set_index("person_id").geometry.x for index, rows in locations.groupby("activity_index")}
    trips = frames["trips"]
    way = trips[trips["trip_index"] == 0].set_index("person_id")
    return pd.DataFrame({"home_x": x[0], "campus_x": x[1], "mode": way["mode"], "home_branch": persons["home_branch"],
                         "hts_id": persons["hts_id"], "departure": way["departure_time"],
                         "arrival": way["arrival_time"]})


def _direct_departure_by_hand(way, factor):
    """Arrival minus the direct way; the default surcharge 1.197 holds for arrivals from 7:00 to 9:00 (none of these
    donors arrives between 16:00 and 18:00)."""
    surcharge = np.where(way["arrival"].between(7 * 3600.0, 9 * 3600.0, inclusive="left"), 1.197, 1.0)
    network_s = np.array([_NETWORK_S[pair] for pair in zip(way["home_x"], way["campus_x"])])
    return way["arrival"] - factor * surcharge * network_s - way["home_x"].map(_HOME_GAP_S) - _CAMPUS_GAP_S


@pytest.mark.parametrize("home_by_site_distance, donor_without_arrival", [(True, False), (False, True)])
def test_drivers_from_the_ring_depart_by_their_direct_way(monkeypatch, tmp_path, home_by_site_distance,
                                                          donor_without_arrival):
    """With either home rule, and with a donor whose arrival is imputed: a driver from the ring departs its own way
    before the arrival, everybody else as with the switch off, and no other value of the day changes."""
    ctx = _ring_flows_ctx(monkeypatch, tmp_path)
    if donor_without_arrival:
        trips = ctx._stages["hts"][2]
        trips.loc[(trips["person_id"] == 11) & (trips["following_purpose"] == "education"), "arrival_time"] = np.nan
    ctx._cfg.update({si.KEY_HOME_BY_SITE_DISTANCE: home_by_site_distance, incommuters.KEY_GATE_TIME_FACTOR: 1.5})
    frames = _execute_as_synpp(ctx)
    with open(tmp_path / "stage" / si.REPORT_FILE, encoding="utf-8") as handle:
        written = json.load(handle)["direct_time"]
    ctx._cfg[si.KEY_DIRECT_TIME] = False
    without = _execute_as_synpp(ctx)
    assert "direct_time" not in without

    way, flat = _outbound(frames), _outbound(without)
    pd.testing.assert_frame_equal(way.drop(columns="departure"), flat.drop(columns="departure"))
    direct = (way["mode"] == "car") & (way["home_branch"] == si.HOME_BRANCH_IN_RING)
    assert direct.any() and (way["mode"] == "pt").any() and (way["home_branch"] == si.HOME_BRANCH_GATE).any()
    # Drivers from more than one home, with an arrival inside (donor 10) and outside (donor 11) the morning surcharge.
    assert way.loc[direct, "home_x"].nunique() >= 2 and {10, 11} <= set(way.loc[direct, "hts_id"])
    np.testing.assert_allclose(way.loc[direct, "departure"], _direct_departure_by_hand(way[direct], 1.5),
                               rtol=0, atol=1e-6)
    pd.testing.assert_series_equal(way.loc[~direct, "departure"], flat.loc[~direct, "departure"])
    for name in ("persons", "households", "locations", "vehicles"):
        pd.testing.assert_frame_equal(_normalised(frames[name]), _normalised(without[name]))

    report = frames["direct_time"]
    assert report == written
    assert (report["n_driving"], report["n_direct_way"], report["n_flat_speed"]) == (direct.sum(), direct.sum(), 0)
    assert (report["factor"], report["n_departure_at_0"]) == (1.5, 0)
    assert report["source"]["model"] == incommuters.GATE_TIME_MODEL_NETWORK
    assert report["mean_direct_minutes"] == pytest.approx((way["arrival"] - way["departure"])[direct].mean() / 60.0)
    if not donor_without_arrival:   # with the switch off, an imputed day has a pooled duration, not its own flat time
        assert report["mean_flat_minutes"] == pytest.approx((flat["arrival"] - flat["departure"])[direct].mean() / 60.0)


def _all_students_use(monkeypatch, mode):
    from braunschweig.data.cordon import plans

    monkeypatch.setattr(plans, "assign_fixed_mode", lambda km, *args: np.full(len(km), mode))


def _set_students(ctx, n):
    """The sampling rate at which the 1000 outside heads of Kreis 03402 give ``n`` students a day."""
    f_eff, _mode = si.effective_day_factor_of_run(ctx)
    ctx._cfg["sampling_rate"] = n / (f_eff * 1000.0)


def test_a_driver_far_from_a_car_link_keeps_the_flat_departure_and_is_counted(monkeypatch, tmp_path, caplog):
    """No car link near the western home: about half of the drivers are on the fallback, far above the limit, but the
    sample is small, so the run goes on with a WARNING."""
    ctx = _ring_flows_ctx(monkeypatch, tmp_path)
    _all_students_use(monkeypatch, "car")
    _set_students(ctx, 50)
    _patch_network(monkeypatch, tmp_path, "east", "north")
    with caplog.at_level(logging.INFO, logger="braunschweig"):
        frames = si.execute(ctx)
    ctx._cfg[si.KEY_DIRECT_TIME] = False
    way, flat = _outbound(frames), _outbound(si.execute(ctx))

    far = way["home_x"] == -34_000.0
    direct = ~far & (way["home_branch"] == si.HOME_BRANCH_IN_RING)
    assert far.any() and direct.any()
    pd.testing.assert_series_equal(way.loc[~direct, "departure"], flat.loc[~direct, "departure"])
    np.testing.assert_allclose(way.loc[direct, "departure"], _direct_departure_by_hand(way[direct], 1.0),
                               rtol=0, atol=1e-6)
    report = frames["direct_time"]
    assert (report["n_direct_way"], report["n_flat_speed"], report["n_snap_too_far"]) == (direct.sum(), far.sum(), far.sum())
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "direct way" in r.getMessage()]


@pytest.mark.parametrize("n, n_without, stops", [(5, 1, False), (100, 10, True)])
def test_the_fallback_limit_stops_the_run_only_from_100_drivers_on(monkeypatch, tmp_path, n, n_without, stops):
    from braunschweig.data.cordon import network_times

    ctx = _flows_ctx(monkeypatch, tmp_path)
    ctx._stages["_fake_gemeinden"].geometry = [Point(10_000.0, 30_500.0)]
    _all_students_use(monkeypatch, "car")
    _set_students(ctx, n)
    search = network_times.GateTimeLookup.evaluate_direct

    def lose_some(self, *points):
        found = search(self, *points)
        found.loc[:n_without - 1, ["time_s", "reason"]] = [np.nan, network_times.UNREACHABLE]
        return found

    monkeypatch.setattr(network_times.GateTimeLookup, "evaluate_direct", lose_some)
    if stops:
        with pytest.raises(RuntimeError, match=f"{n - n_without} of {n} .*{incommuters.KEY_GATE_TIME_MAX_FALLBACK_SHARE}"):
            si.execute(ctx)
    else:
        report = si.execute(ctx)["direct_time"]
        assert (report["n_driving"], report["n_flat_speed"], report["n_unreachable"]) == (n, n_without, n_without)
        # The report names the configured limit and that it did not act, not a limit nobody set.
        assert (report["max_fallback_share"], report["limit_applies"]) == (0.05, False)


def test_a_day_switched_to_the_car_by_the_timetable_check_departs_by_the_direct_way(monkeypatch, tmp_path):
    """No transit day finds a connection, so every student ends up in the car: the days are those of students who drove
    from the start."""
    from braunschweig.synthesis import incommuter_pt_connections as pt_connections

    ctx = _ring_flows_ctx(monkeypatch, tmp_path)
    _all_students_use(monkeypatch, "car")
    drivers = si.execute(ctx)
    ctx._cfg[pt_connections.KEY_ENABLED] = True
    _all_students_use(monkeypatch, "pt")
    monkeypatch.setattr(incommuters, "_pt_check", lambda context: pt_connections.PtCheck(
        probe=lambda tasks: pd.Series(False, index=tasks["identifier"].astype(str).to_numpy()),
        shift_window_s=7200.0, shift_step_s=1800.0, bound_s=29 * 3600.0))
    switched = si.execute(ctx)
    assert switched["pt_connection"]["actions"][pt_connections.ACTION_TO_CAR] == len(switched["persons"])
    with open(os.path.join(ctx.path(), si.REPORT_FILE), encoding="utf-8") as handle:
        assert json.load(handle)["pt_connection"] == switched["pt_connection"]
    pd.testing.assert_frame_equal(switched["trips"], drivers["trips"])
    assert switched["direct_time"] == drivers["direct_time"] and switched["direct_time"]["n_direct_way"] > 0


@pytest.mark.parametrize("setting", [{incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_STRAIGHT_LINE},
                                     {"cordon_incommuter_real_origin": False}])
def test_without_network_times_or_real_homes_the_direct_time_changes_nothing(monkeypatch, tmp_path, caplog, setting):
    ctx = _ring_flows_ctx(monkeypatch, tmp_path)
    monkeypatch.setattr(incommuters, "_gate_time_lookup", lambda *args: pytest.fail("the network must not be read"))
    # Only the keys configure declares under the setting, as in synpp.
    for key in [key for key in ctx._cfg if key.startswith("braunschweig.incommuters.gate_time")]:
        del ctx._cfg[key]
    ctx._cfg.update(setting)
    with caplog.at_level(logging.INFO, logger=si.__name__):
        frames = _execute_as_synpp(ctx)
    assert len([r for r in caplog.records if si.KEY_DIRECT_TIME in r.getMessage()]) == 1
    assert "direct_time" not in frames
    ctx._cfg[si.KEY_DIRECT_TIME] = False
    without = _execute_as_synpp(ctx)
    for name in GOLDEN_FRAMES:
        pd.testing.assert_frame_equal(_normalised(frames[name]), _normalised(without[name]), obj=name)


def test_off_path_output_is_frame_equal_to_the_pre_change_output(monkeypatch):
    """The OFF output on the mocked fixture of ``tests/test_student_incommuters_stage.py`` against the frames the
    code before the switch (commit 9f2441bd) wrote on the same fixture, stored in ``tests/fixtures``."""
    ctx = _mocked_full_ctx()
    _patch_mocked_geodata(monkeypatch, ctx)
    ctx._cfg[flows_inputs.KEY_FLOWS_ENABLED] = False
    frames = si.execute(ctx)

    _assert_golden_frames(frames, GOLDEN)
    assert frames["vehicle_types"].empty
    assert frames["day_bound"] == {"n": 498, "n_redrawn": 0, "n_attempts_max": 0, "n_unfit": 0, "bound_s": 104400.0,
                                   "n_days_moved": 0, "n_still_late": 0}
