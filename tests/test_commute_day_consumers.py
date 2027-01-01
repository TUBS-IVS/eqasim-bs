"""Tests for the reporting-day CONSUMERS of the commute-day-state model (Phase B Task 5, #244).

Task 4 built the reporting-day view (``synthesis.population.trips.final`` /
``...activities.final``) and the state draw; this task switches the four consumers that need
the FINISHED day onto that view, exports ``commute_day_state`` and adapts the two analysis
stages plus the cordon out-commuter expectation (ADR-0104 checks 1 and 3).

What is covered here, and why in this shape:

* **The two vendored-module overrides** (``spatial_locations_day``, ``output_day``) are driven
  with the vendored ``execute`` replaced by a recorder, so the assertion is exactly the
  contract the override owns -- WHICH frame the vendored code is handed under WHICH stage name
  -- without dragging a full location/iris/output fixture into a unit test. The vendored logic
  itself is unchanged and stays covered by its own tests.
* **The declarations** of the three modules that only swap a stage name
  (``secondary_chainsolvers``, ``braunschweig.matsim.scenario.population``,
  ``work_participation_by_kreis``) are checked STATICALLY on the source, the way
  ``tests/test_runtime_config_declares.py`` checks the runtime consumers: importing the
  chainsolvers package pulls in optional native dependencies, and a source-level guard catches
  a re-introduced pre-assignment read regardless of whether the module can be imported here.
* **The two new arithmetic paths** (the check-1 state-share table, the check-3 gate scaling)
  are tested as pure functions on synthetic frames.
* **The MATSim attribute** is asserted through the real ``add_person`` writer path.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.analysis import cordon_validation as CORDON  # noqa: E402
from braunschweig.analysis.population_validation import population_source as PS  # noqa: E402
from braunschweig.population import check_attributes as CHECK_ATTRIBUTES  # noqa: E402
from braunschweig.analysis.synthesis import work_participation_by_kreis as WP  # noqa: E402
from braunschweig.synthesis.commute_day import activities_day_stage as ACTIVITIES  # noqa: E402
from braunschweig.synthesis.commute_day import output_day as OUTPUT  # noqa: E402
from braunschweig.synthesis.commute_day import spatial_locations_day as LOCATIONS  # noqa: E402
from synthesis.output import select_person_output_columns  # noqa: E402

TRIPS_STAGE = "synthesis.population.trips"
ACTIVITIES_STAGE = "synthesis.population.activities"
ENRICHED_STAGE = "synthesis.population.enriched"
# The synthesis output reads the simulated day (trips.final with the outside-tour modes, ADR-0145).
DAY_TRIPS_STAGE = "synthesis.population.trips.simulated"
DAY_ACTIVITIES_STAGE = "synthesis.population.activities.final"
#: The synthesis output and the population writer read the activities of the SIMULATED trips (ADR-0159).
SIMULATED_ACTIVITIES_STAGE = "synthesis.population.activities.simulated"
STATE_STAGE = "braunschweig.synthesis.commute_day.state_stage"


# --------------------------------------------------------------------------- stub contexts

class _ConfigureRecorder:
    """Records what ``configure`` declares, with synpp's two-argument config() signature.

    ``config()`` also RETURNS the effective value, because a synpp ``configure`` may branch on
    an option it just declared (``context.config(key, default)`` followed by
    ``if context.config(key):`` -- the pattern the cordon block and the reporting-day block of
    ``braunschweig.matsim.scenario.population`` both use). The declared default is therefore
    remembered on the first call and returned by the later single-argument read, exactly as
    synpp's ``ConfigurationContext`` does; a recorder that returned ``None`` there would make
    every such branch look disabled.
    """

    def __init__(self, config=None):
        self.stages = []
        self.config_keys = {}
        self._config = config or {}

    def stage(self, name, **_kwargs):
        self.stages.append(name)

    def config(self, name, default=None):
        if name not in self.config_keys:
            self.config_keys[name] = default
        if name in self._config:
            return self._config[name]
        return self.config_keys[name]


class _StubContext:
    """synpp's ExecuteContext contract: ``stage(name)`` and SINGLE-argument ``config(name)``.

    Both accessors fail loudly on anything ``configure`` did not declare, so a shim that
    forwards an unknown stage name to the real context fails here instead of being silently
    answered.
    """

    def __init__(self, declared, stages=None, config=None):
        self._declared = declared
        self._stages = stages or {}
        self._config = config or {}

    def stage(self, name):
        assert name in self._declared.stages, f"stage '{name}' was not declared in configure()"
        assert name in self._stages, f"no stub output for stage '{name}'"
        return self._stages[name]

    def config(self, name):
        assert name in self._declared.config_keys, f"config '{name}' was not declared"
        return self._config[name]


def _recorder(module, config=None):
    recorder = _ConfigureRecorder(config=config)
    module.configure(recorder)
    return recorder


class _ExecuteRecorder:
    """Stands in for a vendored ``execute``; keeps the context it was handed."""

    def __init__(self, result=None):
        self.context = None
        self.result = result if result is not None else pd.DataFrame(
            {"person_id": [1], "activity_index": [0]})

    def __call__(self, context):
        self.context = context
        return self.result


# --------------------------------------------------------------------------- spatial locations

def test_spatial_locations_day_declares_the_reporting_day_activities():
    recorder = _recorder(LOCATIONS)
    assert DAY_ACTIVITIES_STAGE in recorder.stages
    assert ACTIVITIES_STAGE not in recorder.stages
    # The vendored stage's remaining dependencies must survive the substitution untouched.
    for name in ("synthesis.population.spatial.home.locations",
                 "synthesis.population.spatial.primary.locations",
                 "synthesis.population.spatial.secondary.locations",
                 "synthesis.population.sampled", "data.spatial.iris"):
        assert name in recorder.stages


def test_spatial_locations_day_hands_the_day_activities_to_the_vendored_stage(monkeypatch):
    day_activities = pd.DataFrame({"person_id": [1, 2], "activity_index": [0, 0],
                                   "purpose": ["home", "work"]})
    sampled = pd.DataFrame({"person_id": [1, 2], "household_id": [1, 2]})
    recorder = _recorder(LOCATIONS)
    # The out-and-back stroll switch (issue #679) is off: this test is about the activities substitution.
    context = _StubContext(recorder, stages={DAY_ACTIVITIES_STAGE: day_activities,
                                             "synthesis.population.sampled": sampled},
                           config={"secondary_loop_zero_displacement": False})

    execute_recorder = _ExecuteRecorder()
    monkeypatch.setattr(LOCATIONS.base, "execute", execute_recorder)
    LOCATIONS.execute(context)

    shim = execute_recorder.context
    assert shim.stage(ACTIVITIES_STAGE) is day_activities
    # Everything else is forwarded to the real context, which still answers its own stages...
    assert shim.stage("synthesis.population.sampled") is sampled
    # ... and still refuses what configure() did not declare.
    with pytest.raises(AssertionError):
        shim.stage("synthesis.population.trips")


# --------------------------------------------------------------------------- synthesis output

def _enriched_persons():
    """Three persons; only 1 and 3 are workers in the state frame below."""
    return pd.DataFrame({
        "person_id": [1, 2, 3],
        "household_id": [1, 1, 2],
        "age": [40, 8, 33],
        "employed": [True, False, True],
        "sex": ["male", "female", "female"],
        "socioprofessional_class": [1, 1, 1],
        "has_license": [True, False, True],
        "has_pt_subscription": [False, False, True],
        "pt_subscription_type": ["never_pt", "never_pt", "deutschlandticket"],
        "census_person_id": [11, 12, 13],
        "hts_id": [21, 22, 23],
        "is_urban_resident": [True, True, False],
    })


def _states(values=("at_workplace", "home")):
    return pd.DataFrame({"person_id": [1, 3], "commute_day_state": list(values),
                         "reason": ["kept", "redrawn"]})


def _absence(values=("present", "absent_household", "absent_individual")):
    """Absence-stage stub: EXACTLY one row per person (unlike ``_states``, which is worker-only --
    ``braunschweig.synthesis.day_absence.absence_stage`` draws a state for every enriched
    person, on both the enabled and the disabled path)."""
    return pd.DataFrame({"person_id": [1, 2, 3], "day_absence_state": list(values)})


def _output_context(output_path, enabled, states=None, absence_enabled=False, absence=None, persons=None,
                    check_table_enabled=False):
    recorder = _recorder(OUTPUT, config={"mode_choice": False})
    stages = {
        DAY_TRIPS_STAGE: pd.DataFrame({"person_id": [1], "trip_index": [0]}),
        SIMULATED_ACTIVITIES_STAGE: pd.DataFrame({"person_id": [1], "activity_index": [0]}),
        ENRICHED_STAGE: _enriched_persons() if persons is None else persons,
        STATE_STAGE: {"states": states if states is not None else _states()},
        OUTPUT.ABSENCE_STAGE: {"absence": absence if absence is not None else _absence()},
    }
    return _StubContext(recorder, stages=stages,
                        config={OUTPUT.KEY_ENABLED: enabled, "mode_choice": False,
                                OUTPUT.KEY_DAY_ABSENCE_ENABLED: absence_enabled,
                                # eqasim-bs#442: the portal layer is off here, so no pre-portal file is written
                                # (tests/test_pre_portal_trips_output.py covers the file).
                                OUTPUT._portal_config_keys.KEY_ENABLED: False,
                                # issue #203: the register is off here (test_on_adds_only_the_register_files covers it).
                                OUTPUT.KEY_REGULAR_LOCATIONS_ENABLED: False,
                                # issue #771: off unless a test asks for the check table.
                                OUTPUT._check_attributes.KEY_ENABLED: check_table_enabled,
                                "output_path": str(output_path), "output_prefix": _PREFIX})


def test_output_day_declares_the_reporting_day_view_and_the_state_stage():
    recorder = _recorder(OUTPUT, config={"mode_choice": False})
    assert DAY_TRIPS_STAGE in recorder.stages
    assert SIMULATED_ACTIVITIES_STAGE in recorder.stages
    assert STATE_STAGE in recorder.stages
    assert OUTPUT.ABSENCE_STAGE in recorder.stages
    assert TRIPS_STAGE not in recorder.stages
    assert ACTIVITIES_STAGE not in recorder.stages
    assert recorder.config_keys[OUTPUT.KEY_ENABLED] is True
    assert recorder.config_keys[OUTPUT.KEY_DAY_ABSENCE_ENABLED] is True
    assert recorder.config_keys[OUTPUT._check_attributes.KEY_ENABLED] is True
    # The vendored writer's own dependencies stay declared.
    for name in (ENRICHED_STAGE, "synthesis.vehicles.vehicles",
                 "synthesis.population.spatial.locations", "documentation.meta_output"):
        assert name in recorder.stages


def test_output_day_declares_no_stage_for_either_flag_off():
    recorder = _recorder(OUTPUT, config={"mode_choice": False, OUTPUT.KEY_ENABLED: False,
                                         OUTPUT.KEY_DAY_ABSENCE_ENABLED: False})
    assert STATE_STAGE not in recorder.stages
    assert OUTPUT.ABSENCE_STAGE not in recorder.stages


def test_output_day_off_hands_the_enriched_frame_through_untouched(monkeypatch, tmp_path):
    # Both flags off: the enriched frame reaches the vendored writer as the SAME object, with
    # neither optional column added.
    context = _output_context(tmp_path, enabled=False, absence_enabled=False)
    execute_recorder = _ExecuteRecorder(result=None)
    monkeypatch.setattr(OUTPUT.base, "execute", execute_recorder)
    OUTPUT.execute(context)

    persons = execute_recorder.context.stage(ENRICHED_STAGE)
    assert persons is context.stage(ENRICHED_STAGE)
    assert OUTPUT.STATE_COLUMN not in persons.columns
    assert OUTPUT.ABSENCE_STATE_COLUMN not in persons.columns
    # The vendored column selection therefore returns the legacy list -> byte-identical CSV.
    columns = select_person_output_columns(persons.columns, "is_urban_resident")
    assert OUTPUT.STATE_COLUMN not in columns
    assert OUTPUT.ABSENCE_STATE_COLUMN not in columns


def test_output_day_on_appends_the_state_column_last(monkeypatch, tmp_path):
    context = _output_context(tmp_path, enabled=True)
    execute_recorder = _ExecuteRecorder(result=None)
    monkeypatch.setattr(OUTPUT.base, "execute", execute_recorder)
    OUTPUT.execute(context)

    shim = execute_recorder.context
    persons = shim.stage(ENRICHED_STAGE)
    assert list(persons["person_id"]) == [1, 2, 3]
    assert list(persons[OUTPUT.STATE_COLUMN][:1]) == ["at_workplace"]
    # Person 2 is no worker: no state, written as an empty CSV field.
    assert pd.isna(persons[OUTPUT.STATE_COLUMN].iloc[1])
    columns = select_person_output_columns(persons.columns, "is_urban_resident")
    assert columns[-1] == OUTPUT.STATE_COLUMN
    # The day view reaches the vendored writer under the PRE-ASSIGNMENT names it reads.
    assert shim.stage(TRIPS_STAGE) is context.stage(DAY_TRIPS_STAGE)
    assert shim.stage(ACTIVITIES_STAGE) is context.stage(SIMULATED_ACTIVITIES_STAGE)


def test_output_day_on_appends_the_day_absence_state_column_last(monkeypatch, tmp_path):
    # Isolate the absence merge from the commute-day one (KEY_ENABLED off) to prove the two
    # flags are independent, exactly like braunschweig.synthesis.commute_day.trips_day_stage.
    context = _output_context(tmp_path, enabled=False, absence_enabled=True)
    execute_recorder = _ExecuteRecorder(result=None)
    monkeypatch.setattr(OUTPUT.base, "execute", execute_recorder)
    OUTPUT.execute(context)

    shim = execute_recorder.context
    persons = shim.stage(ENRICHED_STAGE)
    assert list(persons["person_id"]) == [1, 2, 3]
    assert list(persons[OUTPUT.ABSENCE_STATE_COLUMN]) == [
        "present", "absent_household", "absent_individual"]
    assert OUTPUT.STATE_COLUMN not in persons.columns
    columns = select_person_output_columns(persons.columns, "is_urban_resident")
    assert columns[-1] == OUTPUT.ABSENCE_STATE_COLUMN


def _check_columns():
    """Values for the six PopulationSim check columns of the three persons of ``_enriched_persons``."""
    return {"hh_type5": ["couple_children", "couple_children", "single"],
            "building_type_3class": ["multi_family", "multi_family", "single_family"],
            "P_TAET": [1, 4, 7], "bildung1": [3, 5, 2], "bildung2": [1, 2, 4],
            "RegionalSchlussel_ARS": ["031010000000"] * 3}


@pytest.mark.parametrize("enabled", [True, False])
def test_output_day_writes_the_check_table_only_when_enabled(monkeypatch, tmp_path, enabled):
    persons = _enriched_persons().assign(**_check_columns())
    persons_before = persons.copy()
    # Both state models off: the frame the vendored writer is handed is then the enriched frame itself.
    context = _output_context(tmp_path, enabled=False, persons=persons, check_table_enabled=enabled)
    execute_recorder = _ExecuteRecorder(result=None)
    monkeypatch.setattr(OUTPUT.base, "execute", execute_recorder)
    OUTPUT.execute(context)

    handed = execute_recorder.context.stage(ENRICHED_STAGE)
    assert handed is persons
    pd.testing.assert_frame_equal(handed, persons_before)  # the same frame, writing the table or not
    table_path = tmp_path / f"{_PREFIX}population_check_attributes.parquet"
    assert sorted(tmp_path.iterdir()) == ([table_path] if enabled else [])
    if enabled:
        table = pd.read_parquet(table_path)
        assert list(table["person_id"]) == [1, 2, 3]
        assert list(table["bildung1"]) == [3, 5, 2]


@pytest.mark.parametrize("case", ["switch_false", "no_check_column", "writer_fails", "switch_true"])
def test_output_day_never_leaves_a_check_table_of_an_earlier_run(monkeypatch, tmp_path, caplog, case):
    # Person and household ids of the synthesis are row positions (synthesis.population.sampled), so a table left
    # in a re-used output folder matches the next run's persons.csv by id and would attach the old run's
    # attributes without an error. The stage therefore deletes it first, whatever happens afterwards.
    leftover = tmp_path / f"{_PREFIX}population_check_attributes.parquet"
    pd.DataFrame({"person_id": [1, 2, 3], "household_id": [1, 1, 2], "bildung1": [9, 9, 9]}).to_parquet(
        leftover, index=False)
    other_run = tmp_path / "other_population_check_attributes.parquet"  # another prefix: not this run's file
    other_run.write_bytes(b"other")
    persons = _enriched_persons()
    if case != "no_check_column":
        persons = persons.assign(**_check_columns())
    context = _output_context(tmp_path, enabled=False, persons=persons, check_table_enabled=case != "switch_false")

    def writer_fails(_context):
        raise RuntimeError("the vendored writer failed after persons.csv")

    monkeypatch.setattr(OUTPUT.base, "execute", writer_fails if case == "writer_fails" else _ExecuteRecorder())
    with caplog.at_level(logging.INFO):
        if case == "writer_fails":
            with pytest.raises(RuntimeError):
                OUTPUT.execute(context)
        else:
            OUTPUT.execute(context)

    assert other_run.read_bytes() == b"other"
    assert any(leftover.name in record.getMessage() for record in caplog.records)
    if case == "switch_true":
        assert list(pd.read_parquet(leftover)["bildung1"]) == [3, 5, 2]  # the new run's values, not the old ones
    else:
        assert not leftover.exists()


def test_output_day_shim_forwards_an_unknown_name_to_the_real_context(monkeypatch, tmp_path):
    context = _output_context(tmp_path, enabled=True)
    execute_recorder = _ExecuteRecorder(result=None)
    monkeypatch.setattr(OUTPUT.base, "execute", execute_recorder)
    OUTPUT.execute(context)
    with pytest.raises(AssertionError):
        execute_recorder.context.stage("synthesis.vehicles.vehicles")


def test_attach_commute_day_state_raises_when_no_person_matches():
    persons = _enriched_persons()
    orphans = pd.DataFrame({"person_id": [901, 902],
                            "commute_day_state": ["home", "at_workplace"]})
    with pytest.raises(ValueError, match="broken person_id join"):
        OUTPUT.attach_commute_day_state(persons, orphans)


def test_attach_commute_day_state_refuses_an_existing_column():
    persons = _enriched_persons()
    persons["commute_day_state"] = "at_workplace"
    with pytest.raises(ValueError, match="already carries"):
        OUTPUT.attach_commute_day_state(persons, _states())


def test_attach_day_absence_state_raises_when_no_person_matches():
    persons = _enriched_persons()
    orphans = pd.DataFrame({"person_id": [901, 902, 903],
                            "day_absence_state": ["present", "absent_household",
                                                  "absent_individual"]})
    with pytest.raises(ValueError, match="broken person_id join"):
        OUTPUT.attach_day_absence_state(persons, orphans)


def test_attach_day_absence_state_refuses_an_existing_column():
    persons = _enriched_persons()
    persons["day_absence_state"] = "present"
    with pytest.raises(ValueError, match="already carries"):
        OUTPUT.attach_day_absence_state(persons, _absence())


def test_attach_day_absence_state_covers_every_person():
    """Unlike the worker-only commute state, EVERY enriched person carries an absence state."""
    persons = _enriched_persons()
    merged = OUTPUT.attach_day_absence_state(persons, _absence())
    assert merged[OUTPUT.ABSENCE_STATE_COLUMN].notna().all()
    assert list(merged[OUTPUT.ABSENCE_STATE_COLUMN]) == [
        "present", "absent_household", "absent_individual"]


# --------------------------------------------------------------------------- written files (frozen expectation)

_PREFIX = "bs_"
_PRE_PORTAL_TRIPS_STAGE = "braunschweig.synthesis.commute_day.trips_day_stage"
_PRIMARY_LOCATIONS_STAGE = "synthesis.population.spatial.primary.locations"
_HOME_LOCATIONS_STAGE = "synthesis.population.spatial.home.locations"
_REGULAR_KEY = "braunschweig.regular_locations.enabled"
_REGULAR_STAGE = "braunschweig.synthesis.regular_locations.stage"

#: sha256 of every file the synthesis output writes for the frame set of :func:`_writer_context` (csv format,
#: commute-day state, day absence and the portal layer on). Captured on 10 December 2026 BEFORE output_day learned
#: the regular-location register (issue #203), from the real vendored writer; a changed digest means today's files
#: changed, which the register switch must never cause.
_FROZEN_OUTPUT_SHA256 = {
    "bs_activities.csv": "67d58148ae2e69f7f2cdd5848bb43ded3c32bf7dcfd3a6ebae709d6390bc5a52",
    "bs_households.csv": "91c35355c8c7aa354901e4bb6400f32675bac810e017692a64f6fe6ac6b493a2",
    "bs_persons.csv": "e59cbfa16269b0f0093a1c1418706e68eaa87f6eef1bc7a5d6165c663ae5a2a1",
    "bs_trips.csv": "90b0fa0a8315474e9859ee7c129fe8818b2e448e5f8d3cd17e3874448ad89799",
    "bs_trips_pre_portal.csv": "90b0fa0a8315474e9859ee7c129fe8818b2e448e5f8d3cd17e3874448ad89799",
    "bs_vehicle_types.csv": "666c658c8f5c47decfc6c9f9b7c460518d3195d3f6159c0a8c11679edc0e8f9a",
    "bs_vehicles.csv": "97369003f23a6e75a225dfca7416eb8cdc5546823313bc3a71f43970d757fd32",
}


def _writer_frames():
    """The smallest frame set the REAL vendored writer accepts: two households, three persons, one work day."""
    from shapely.geometry import Point
    import geopandas as gpd

    persons = _enriched_persons().assign(
        car_availability=["all", "all", "none"], bicycle_availability=["all", "all", "some"],
        number_of_cars=[1, 1, 0], number_of_bicycles=[2, 2, 1], household_income=[3200.0, 3200.0, 1800.0],
        high_income=[False, False, False], household_size=[2, 2, 1], census_household_id=[101, 101, 102])
    trips = pd.DataFrame({
        "person_id": [1, 1, 3, 3], "trip_index": [0, 1, 0, 1],
        "departure_time": [25200.0, 59400.0, 30600.0, 43200.0], "arrival_time": [27000.0, 61200.0, 31500.0, 44100.0],
        "preceding_purpose": ["home", "work", "home", "shop"], "following_purpose": ["work", "home", "shop", "home"],
        "is_first_trip": [True, False, True, False], "is_last_trip": [False, True, False, True],
    })
    activities = pd.DataFrame({
        "person_id": [1, 1, 1, 2, 3, 3, 3], "activity_index": [0, 1, 2, 0, 0, 1, 2],
        "trip_index": [0, 1, -1, -1, 0, 1, -1],
        "purpose": ["home", "work", "home", "home", "home", "shop", "home"],
        "start_time": [np.nan, 27000.0, 61200.0, np.nan, np.nan, 31500.0, 44100.0],
        "end_time": [25200.0, 59400.0, np.nan, np.nan, 30600.0, 43200.0, np.nan],
        "is_first": [True, False, False, True, True, False, False],
        "is_last": [False, False, True, True, False, False, True],
    })
    home_1, home_2, work, shop = Point(604000, 5791000), Point(606500, 5792500), Point(605200, 5790100), \
        Point(606900, 5792000)
    locations = gpd.GeoDataFrame({
        "person_id": activities["person_id"], "activity_index": activities["activity_index"],
        "geometry": [home_1, work, home_1, home_1, home_2, shop, home_2]}, geometry="geometry", crs="EPSG:25832")
    vehicle_types = pd.DataFrame({"type_id": ["default_car"], "length": [7.5], "width": [1.0], "mode": ["car"]})
    vehicles = pd.DataFrame({"owner_id": [1, 3], "vehicle_id": ["1:car", "3:car"], "mode": ["car", "car"],
                             "type_id": ["default_car", "default_car"]})
    df_work = gpd.GeoDataFrame({"person_id": [1], "commune_id": ["03101000"], "location_id": ["work_7"],
                                "geometry": [work]}, geometry="geometry", crs="EPSG:25832")
    df_education = gpd.GeoDataFrame({"person_id": pd.Series([], dtype="int64"), "location_id": pd.Series([], dtype=object)},
                                    geometry=gpd.GeoSeries([], crs="EPSG:25832"), crs="EPSG:25832")
    homes = gpd.GeoDataFrame({"household_id": [1, 2], "geometry": [home_1, home_2]}, geometry="geometry",
                             crs="EPSG:25832")
    return {
        DAY_TRIPS_STAGE: trips,
        SIMULATED_ACTIVITIES_STAGE: activities,
        ENRICHED_STAGE: persons,
        STATE_STAGE: {"states": _states()},
        OUTPUT.ABSENCE_STAGE: {"absence": _absence()},
        "synthesis.population.spatial.locations": locations,
        "synthesis.vehicles.vehicles": (vehicle_types, vehicles),
        _PRE_PORTAL_TRIPS_STAGE: trips,
        _PRIMARY_LOCATIONS_STAGE: (df_work, df_education),
        _HOME_LOCATIONS_STAGE: homes,
    }


def _writer_context(tmp_path, regular_enabled, extra_stages=None, check_enabled=False):
    config = {"mode_choice": False, OUTPUT.KEY_ENABLED: True, OUTPUT.KEY_DAY_ABSENCE_ENABLED: True,
              OUTPUT._portal_config_keys.KEY_ENABLED: True, _REGULAR_KEY: regular_enabled,
              OUTPUT._check_attributes.KEY_ENABLED: check_enabled,
              "output_path": str(tmp_path), "output_prefix": _PREFIX, "output_formats": ["csv"]}
    recorder = _recorder(OUTPUT, config=config)
    stages = _writer_frames()
    stages.update(extra_stages or {})
    return _StubContext(recorder, stages=stages, config=config)


def _written_digests(directory):
    import hashlib

    # A directory is listed by name only: OFF must not create one, ON may add the report directory.
    return {path.name: "directory" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.iterdir())}


def test_off_writes_exactly_todays_files(tmp_path):
    # The real vendored writer, not a recorder: the contract is the set of files and their bytes.
    OUTPUT.execute(_writer_context(tmp_path, regular_enabled=False))
    assert _written_digests(tmp_path) == _FROZEN_OUTPUT_SHA256


def _register_stub():
    """A two-row register in the schema of the writer (one resident, one in-commuter)."""
    from braunschweig.synthesis.regular_locations import output as REGISTER

    row = {column: None for column in REGISTER.REGISTER_COLUMNS}
    row.update(employment_status_conflict=False, work_fixed=True, work_supplement_eligible=False)
    register = pd.DataFrame([dict(row, person_id=1, residence_group="resident", home_district="03101",
                                  work_resolution="building", work_assignment_source="fixed_day_location"),
                             dict(row, person_id=900, residence_group="incommuter", home_district="03154",
                                  work_resolution="building", work_assignment_source="incommuter")])
    balance = pd.DataFrame({"origin_id": ["03101000"], "destination_id": ["03103000"], "expected": [1.0], "fixed": [1],
                            "added": [0], "signed_difference": [0], "overfilled": [False], "unresolved": [0],
                            "unresolved_reason": [None]})
    return {"register": register, "balance": balance, "diagnostics": {"random_seed": 1234, "config": {}}}


def test_on_adds_only_the_register_files(tmp_path):
    OUTPUT.execute(_writer_context(tmp_path, regular_enabled=True, extra_stages={_REGULAR_STAGE: _register_stub()}))
    digests = _written_digests(tmp_path)
    register_files = {f"{_PREFIX}regular_locations.parquet", f"{_PREFIX}regular_locations.json"}
    report_directory = tmp_path / "analysis" / "regular_locations"
    # The reports live in their own directory (the analysis/verbindungen convention), so the files beside the
    # writer's own stay today's set plus the register pair.
    assert set(digests) == set(_FROZEN_OUTPUT_SHA256) | register_files | {"analysis"}
    assert {name: digests[name] for name in _FROZEN_OUTPUT_SHA256} == _FROZEN_OUTPUT_SHA256
    assert sorted(path.name for path in report_directory.iterdir()) == [
        "work_allocation_balance.csv", "work_by_site.csv", "work_coverage.csv"]
    assert f"Output prefix: {_PREFIX}" in (report_directory / "work_coverage.csv").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def check_table_run(tmp_path_factory):
    """One run of the real vendored writer with the check table on, persons carrying the six check columns."""
    directory = tmp_path_factory.mktemp("check_table_run")
    persons = _writer_frames()[ENRICHED_STAGE].assign(**_check_columns())
    OUTPUT.execute(_writer_context(directory, regular_enabled=False, check_enabled=True,
                                   extra_stages={ENRICHED_STAGE: persons}))
    return directory, persons


@pytest.fixture(scope="module")
def check_table_run_with_tenure(tmp_path_factory):
    """The same run with a household attribute ``housing_tenure`` on the enriched persons.

    A separate fixture: a persons frame with ``housing_tenure`` makes the household writer add that column to
    households.csv, which changes the frozen digest of ``bs_households.csv`` that the other fixture must keep.
    """
    directory = tmp_path_factory.mktemp("check_table_run_with_tenure")
    persons = _writer_frames()[ENRICHED_STAGE].assign(
        **_check_columns(), housing_tenure=["owner", "owner", "renter"])
    OUTPUT.execute(_writer_context(directory, regular_enabled=False, check_enabled=True,
                                   extra_stages={ENRICHED_STAGE: persons}))
    return directory, persons


def test_check_table_on_adds_only_its_file(check_table_run):
    # The table is the only new file; persons.csv (which has no column for the check attributes) and every other
    # file keep today's bytes (issue #771).
    digests = _written_digests(check_table_run[0])
    assert set(digests) == set(_FROZEN_OUTPUT_SHA256) | {f"{_PREFIX}population_check_attributes.parquet"}
    assert {name: digests[name] for name in _FROZEN_OUTPUT_SHA256} == _FROZEN_OUTPUT_SHA256


def test_the_check_columns_of_a_written_run_join_back_to_the_persons_by_person_id(check_table_run_with_tenure):
    # The whole path: the files the writer produced, read as population_source._read_dir reads them, then the join.
    directory, enriched = check_table_run_with_tenure
    frames = PS.PopulationFrames(
        pd.read_csv(directory / f"{_PREFIX}persons.csv", sep=";"),
        pd.read_csv(directory / f"{_PREFIX}households.csv", sep=";"), None, None, "run_output", str(directory), _PREFIX)

    joined = PS.with_check_attributes(frames).persons

    assert list(joined["person_id"]) == list(frames.persons["person_id"])
    source = enriched.set_index("person_id")
    for column in (*CHECK_ATTRIBUTES.CHECK_ATTRIBUTE_COLUMNS, *CHECK_ATTRIBUTES.HOUSEHOLD_CHECK_COLUMNS):
        assert list(joined[column]) == list(source.loc[joined["person_id"], column]), column


def test_off_declares_no_stage():
    on = _recorder(OUTPUT, config={"mode_choice": False})
    off = _recorder(OUTPUT, config={"mode_choice": False, _REGULAR_KEY: False})
    assert on.config_keys[_REGULAR_KEY] is True and _REGULAR_STAGE in on.stages
    assert _REGULAR_STAGE not in off.stages
    assert set(on.stages) - set(off.stages) == {_REGULAR_STAGE}
    # Only the switch is new; the stage's own keys are declared by the stage, never here.
    assert [key for key in off.config_keys if "regular_locations" in key] == [_REGULAR_KEY]
    assert set(on.config_keys) == set(off.config_keys)


# --------------------------------------------------------------------------- static declarations

#: Modules that only swap the trips stage name; checked on the SOURCE (see the module docstring).
_FINAL_TRIPS_CONSUMERS = (
    "braunschweig/synthesis/locations/secondary_chainsolvers/__init__.py",
    "braunschweig/analysis/synthesis/work_participation_by_kreis.py",
)

_PRE_ASSIGNMENT_READ = re.compile(r"""context\.stage\(\s*["']synthesis\.population\.trips["']""")


def test_population_writer_declares_the_simulated_day_trips_and_not_trips_final():
    """Configure-level check (ADR-0145): the writer's DAG edge goes to the simulated alias.

    The recording context sees every stage the writer's ``configure`` declares, so a regression that
    points the writer back at ``trips.final`` fails here without reading source text. The vendored
    ``configure`` still declares the pre-assignment ``synthesis.population.trips``; ``execute`` answers
    it with the simulated day through ``StageOverrideContext`` (covered further below).
    """
    from braunschweig.matsim.scenario import population as POP

    recorder = _ConfigureRecorder(config={"cordon_enabled": False})
    POP.configure(recorder)
    assert POP.DAY_TRIPS_STAGE == "synthesis.population.trips.simulated"
    assert "synthesis.population.trips.simulated" in recorder.stages
    assert "synthesis.population.trips.final" not in recorder.stages


@pytest.mark.parametrize("relative_path", _FINAL_TRIPS_CONSUMERS)
def test_consumer_reads_the_reporting_day_trips(relative_path):
    source = (REPO / relative_path).read_text(encoding="utf-8")
    assert "synthesis.population.trips.final" in source, (
        f"{relative_path} must read the reporting-day trips (ADR-0104)")
    assert not _PRE_ASSIGNMENT_READ.search(source), (
        f"{relative_path} still reads the PRE-ASSIGNMENT synthesis.population.trips; the "
        "finished day is what these stages need")


def test_matsim_population_declares_the_day_view_and_the_state_stage():
    from braunschweig.matsim.scenario import population as POP

    recorder = _ConfigureRecorder(config={"cordon_enabled": False})
    POP.configure(recorder)
    assert POP.DAY_TRIPS_STAGE in recorder.stages
    assert POP.DAY_ACTIVITIES_STAGE in recorder.stages
    assert POP.STATE_STAGE in recorder.stages
    assert POP.ABSENCE_STAGE in recorder.stages
    assert recorder.config_keys[POP.KEY_COMMUTE_DAY_STATE_ENABLED] is True
    assert recorder.config_keys[POP.KEY_DAY_ABSENCE_ENABLED] is True

    # OFF (every configs/fixtures/* config): the whole donor/state chain stays out of the DAG,
    # while the reporting-day aliases -- pass-throughs there -- are still declared.
    disabled = _ConfigureRecorder(config={"cordon_enabled": False,
                                          POP.KEY_COMMUTE_DAY_STATE_ENABLED: False,
                                          POP.KEY_DAY_ABSENCE_ENABLED: False})
    POP.configure(disabled)
    assert POP.STATE_STAGE not in disabled.stages
    assert POP.ABSENCE_STAGE not in disabled.stages
    assert POP.DAY_TRIPS_STAGE in disabled.stages


def test_pop_attach_day_absence_state_merges_and_logs_coverage(caplog):
    """Unlike the worker-only commute state, EVERY resident person carries an absence state."""
    from braunschweig.matsim.scenario import population as POP

    persons = _enriched_persons()
    with caplog.at_level("INFO"):
        merged = POP.attach_day_absence_state(persons, _absence())
    assert list(merged[POP.ABSENCE_STATE_COLUMN]) == [
        "present", "absent_household", "absent_individual"]
    assert "dayAbsenceState" in caplog.text
    assert "3/3" in caplog.text


def test_pop_attach_day_absence_state_raises_when_no_person_matches():
    from braunschweig.matsim.scenario import population as POP

    persons = _enriched_persons()
    orphans = pd.DataFrame({"person_id": [901, 902, 903],
                            "day_absence_state": ["present", "absent_household",
                                                  "absent_individual"]})
    with pytest.raises(ValueError, match="broken person_id join"):
        POP.attach_day_absence_state(persons, orphans)


def test_pop_attach_day_absence_state_refuses_an_existing_column():
    from braunschweig.matsim.scenario import population as POP

    persons = _enriched_persons()
    persons["day_absence_state"] = "present"
    with pytest.raises(ValueError, match="already carries"):
        POP.attach_day_absence_state(persons, _absence())


def test_matsim_population_validate_hashes_the_vendored_base_module():
    """Important finding 8 (final-review fix wave): the MATSim writer wrapper had NO validate()
    at all before this fix, so an edit to the vendored ``matsim.scenario.population`` writer left
    a stale cached ``plans.xml.gz`` in place. Same pin as ``test_overrides_hash_the_vendored_base_
    module`` for OUTPUT/LOCATIONS/ACTIVITIES, applied to the MATSim population wrapper."""
    from braunschweig.matsim.scenario import population as POP

    assert POP.base in POP._HELPER_MODULES, (
        "braunschweig.matsim.scenario.population must hash the vendored matsim.scenario."
        "population module in _HELPER_MODULES, otherwise an edit to the vendored writer leaves "
        "a stale cached plans.xml.gz")
    context = type("_Validate", (), {"config": lambda self, name: False})()  # costs per car off
    assert POP.validate(context) == POP.validate(context)
    assert POP.validate(context)["format"] == 2 and POP.base.__name__ in POP.validate(context)["modules"]


def test_matsim_population_load_raw_never_reads_the_pre_assignment_frames():
    """The reporting-day frames reach the vendored ``load_raw`` through the shim.

    Loading the pre-assignment trips/activities only to overwrite them would unpickle two
    full population-sized frames for nothing on a 100 % run, so the shim answers those two
    names directly; every other name still goes to the real context.
    """
    from braunschweig.matsim.scenario import population as POP

    requested = []

    class _RecordingContext:
        def stage(self, name, *_args, **_kwargs):
            requested.append(name)
            if name == "synthesis.vehicles.vehicles":
                return (None, "VEHICLES")
            return f"<{name}>"

    raw = POP.base.load_raw(POP.StageOverrideContext(_RecordingContext(), {
        POP.BASE_TRIPS_STAGE: "DAY_TRIPS",
        POP.BASE_ACTIVITIES_STAGE: "DAY_ACTIVITIES",
    }))
    assert raw["trips"] == "DAY_TRIPS"
    assert raw["activities"] == "DAY_ACTIVITIES"
    assert raw["persons"] == "<synthesis.population.enriched>"
    assert raw["vehicles"] == "VEHICLES"
    assert POP.BASE_TRIPS_STAGE not in requested
    assert POP.BASE_ACTIVITIES_STAGE not in requested


@pytest.mark.parametrize("state_value, state_column, attribute", [
    pytest.param("home", "commute_day_state", "commuteDayState", id="commute_day"),
    pytest.param("absent_household", "day_absence_state", "dayAbsenceState", id="day_absence"),
])
def test_matsim_writer_emits_a_state_attribute_only_for_persons_that_have_one(state_value, state_column, attribute):
    """Each optional state attribute is additive: absent column -> no attribute, NaN -> no attribute."""
    from matsim.scenario import population as pop

    df_off = pd.DataFrame({field: [0] for field in pop.PERSON_FIELDS})
    assert pop.effective_person_fields(df_off) == pop.PERSON_FIELDS

    df_on = df_off.copy()
    df_on[state_column] = state_value
    fields_on = pop.effective_person_fields(df_on)
    assert fields_on == pop.PERSON_FIELDS + [state_column]

    class _StubWriter:
        def __init__(self):
            self.attributes = {}

        def start_person(self, *args, **kwargs):
            pass

        def start_attributes(self):
            pass

        def end_attributes(self):
            pass

        def end_person(self, *args, **kwargs):
            pass

        def start_plan(self, *args, **kwargs):
            pass

        def end_plan(self, *args, **kwargs):
            pass

        def add_attribute(self, key, _type, value):
            self.attributes[key] = value

        def yes_no(self, value):
            return "yes" if value else "no"

        def location(self, *args, **kwargs):
            return None

        def add_activity(self, *args, **kwargs):
            pass

        def add_leg(self, *args, **kwargs):
            pass

    class _Geometry:
        x = 0.0
        y = 0.0

    def _person(fields, state=None):
        row = {field: 0 for field in fields}
        row.update(person_id=1, household_id=1, household_income="2600-3000", sex="female",
                   employed="yes", high_income=False, is_urban_resident=False,
                   has_pt_subscription=False, has_license=True,
                   pt_subscription_type="never_pt", household_income_eur=3000.0)
        if state_column in fields:
            row[state_column] = state
        return tuple(row[field] for field in fields)

    activity = {field: 0 for field in pop.ACTIVITY_FIELDS}
    activity.update(person_id=1, purpose="home", start_time=float("nan"),
                    end_time=float("nan"), location_id=-1, geometry=_Geometry())
    activity = tuple(activity[field] for field in pop.ACTIVITY_FIELDS)

    writer_on = _StubWriter()
    pop.add_person(writer_on, _person(fields_on, state_value), [activity], [], [],
                   person_fields=fields_on)
    assert writer_on.attributes.get(attribute) == state_value

    writer_nan = _StubWriter()
    pop.add_person(writer_nan, _person(fields_on, float("nan")), [activity], [], [],
                   person_fields=fields_on)
    assert attribute not in writer_nan.attributes

    writer_off = _StubWriter()
    pop.add_person(writer_off, _person(pop.PERSON_FIELDS), [activity], [], [],
                   person_fields=pop.PERSON_FIELDS)
    assert attribute not in writer_off.attributes


def test_overrides_hash_the_vendored_base_module():
    """Regression pin: the cache token must cover the VENDORED writer/join, not only the shim.

    synpp hashes a stage module's own source only. All three overrides are thin -- the frames
    they produce come from ``synthesis.output`` / ``synthesis.population.spatial.locations`` /
    ``synthesis.population.activities`` -- so an edit there (Task 5 itself edited
    ``synthesis/output.py``) would leave a stale cached output behind unless the vendored
    module is part of the token.
    """
    for module in (OUTPUT, LOCATIONS, ACTIVITIES):
        assert module.base in module._HELPER_MODULES, (
            f"{module.__name__} must hash its vendored base module {module.base.__name__} in "
            "_HELPER_MODULES, otherwise an edit to the vendored writer/join leaves a stale "
            "cached stage output")
        # validate() must actually fold those sources in, not just declare them.
        assert module.validate(None) == module.validate(None)
        assert module.base.__name__ in module.validate(None)["modules"]


# --------------------------------------------------------------------------- check 1 arithmetic
#
# The denominator is the point of these tests (fix round 1): ADR-0104 check 1 compares against
# SrV shares of EMPLOYED persons, so the model's state shares must divide by n_employed, NOT by
# the model's workers. The fixture below therefore has MORE employed persons than workers, so
# every share assertion here fails under the old worker-based denominator.

#: 8 employed persons in Kreis 03101, of which only 4 have an assigned workplace and therefore a
#: drawn state (2 at_workplace, 1 home, 1 absent); person 9 carries a state but is NOT employed.
_EMPLOYED_IDS = (1, 2, 3, 4, 5, 6, 7, 8)
_WORKER_STATES = {1: "at_workplace", 2: "at_workplace", 3: "home", 4: "absent"}


def _check_1_persons(employed_ids=_EMPLOYED_IDS, extra_not_employed=(9,)):
    person_ids = list(employed_ids) + list(extra_not_employed)
    return pd.DataFrame({
        "person_id": person_ids,
        "household_id": person_ids,
        "employed": [pid in set(employed_ids) for pid in person_ids],
    })


def _check_1_homes(persons, ars5="03101", overrides=None):
    overrides = overrides or {}
    return pd.DataFrame({
        "household_id": persons["household_id"],
        "ars5": [overrides.get(hid, ars5) for hid in persons["household_id"]],
    })


def _check_1_states(states=None):
    states = _WORKER_STATES if states is None else states
    return pd.DataFrame({"person_id": list(states),
                         "commute_day_state": list(states.values())})


def _participation_table(persons, homes, share_no_work_trip):
    """Compared-participation rows whose ``n_employed`` matches the fixture, per code.

    ``commute_day_state_shares`` cross-checks its recomputed denominator against this column,
    so the fixture builds it from the SAME employed-and-in-ZGB rule the stage uses.
    """
    employed = persons[persons["employed"]].merge(homes, on="household_id", how="left")
    employed = employed[employed["ars5"].isin(WP.ZGB_KREISE)]
    rows = []
    for code in WP.ZGB_KREISE + (WP.ZGB_ROW_CODE,):
        subset = employed if code == WP.ZGB_ROW_CODE else employed[employed["ars5"] == code]
        rows.append({
            "code": code, "n_employed": len(subset), "n_with_work_trip": 0,
            "share_work_trip": float("nan"), "share_no_work_trip": share_no_work_trip,
            "srv_n_persons": 1000, "srv_share_work_trip": 0.6511,
            "srv_share_home_office_day": 0.1418, "srv_share_neither": 0.2071,
            "delta_work_trip_pp": float("nan"),
        })
    return pd.DataFrame(rows, columns=list(WP.PARTICIPATION_COLUMNS))


def test_commute_day_state_shares_divides_by_the_employed_universe():
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    # Model: 35 % of the employed make no work trip; SrV remainder = 0.1418 + 0.2071 = 0.3489.
    participation = _participation_table(persons, homes, share_no_work_trip=0.35)

    stats = {}
    table = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation,
                                        stats=stats)
    assert list(table.columns) == list(WP.STATE_SHARE_COLUMNS)
    assert len(table) == len(WP.ZGB_KREISE) + 1

    kreis = table[table["code"] == "03101"].iloc[0]
    assert kreis["n_employed"] == 8            # the denominator
    assert kreis["n_workers"] == 4             # a count, never the denominator
    # 2/8, 1/8, 1/8 -- the worker-based denominator would give 0.5 / 0.25 / 0.25.
    assert kreis["share_at_workplace"] == pytest.approx(0.25)
    assert kreis["share_home"] == pytest.approx(0.125)
    assert kreis["share_absent"] == pytest.approx(0.125)
    # The employed remainder without an assigned workplace closes the partition.
    assert kreis[WP.NO_WORKPLACE_SHARE] == pytest.approx(0.5)
    assert (kreis["share_at_workplace"] + kreis["share_home"] + kreis["share_absent"]
            + kreis[WP.NO_WORKPLACE_SHARE]) == pytest.approx(1.0)

    # The zgb row is exactly the union of the Kreise -- here the same eight employed persons.
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["n_employed"] == 8 and zgb["n_workers"] == 4
    assert zgb["share_at_workplace"] == pytest.approx(0.25)
    assert zgb["delta_no_work_trip_pp"] == pytest.approx(100.0 * (0.35 - (0.1418 + 0.2071)))

    # Person 9 is in the population but NOT employed; here it carries no state at all, so both
    # residuals are empty. (Its own branch -- a not-employed person WITH a state -- is covered by
    # test_commute_day_state_shares_counts_not_employed_workers_without_raising.)
    assert stats["n_states"] == 4
    assert stats["n_workers_in_employed_universe"] == 4
    assert stats["n_states_outside_employed_universe"] == 0
    assert stats["n_workers_not_employed"] == 0

    # A Kreis without employed persons keeps NaN shares rather than a substituted zero.
    empty = table[table["code"] == "03102"].iloc[0]
    assert empty["n_employed"] == 0 and empty["n_workers"] == 0
    assert np.isnan(empty["share_home"]) and np.isnan(empty[WP.NO_WORKPLACE_SHARE])


def test_commute_day_state_shares_counts_not_employed_workers_without_raising():
    """Ruling R6 branch (b): a worker whose person EXISTS but is not flagged employed.

    That is a universe difference, not a join failure: it is counted (in ``stats`` and in the
    table's own ``n_workers_not_employed`` column), excluded from every employed-based share, and
    must NEVER raise -- not even at the DEFAULT bound, which the 20 %-outside fixture here would
    trip if the two causes were still conflated.
    """
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    states = _check_1_states({**_WORKER_STATES, 9: "at_workplace"})  # 9 is NOT employed
    stats = {}
    table = WP.commute_day_state_shares(states, persons, homes,
                                        _participation_table(persons, homes, 0.35), stats=stats)
    assert stats["n_states"] == 5
    assert stats["n_workers_in_employed_universe"] == 4
    assert stats["n_workers_not_employed"] == 1
    assert stats["share_workers_not_employed"] == pytest.approx(0.2)
    # The join-failure residual -- the only one that can raise -- is empty.
    assert stats["n_states_outside_employed_universe"] == 0
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["n_employed"] == 8 and zgb["n_workers"] == 4
    assert zgb["n_workers_not_employed"] == 1
    assert zgb["share_at_workplace"] == pytest.approx(0.25)
    # The count is per home Kreis and the zgb row is exactly their union.
    kreis = table[table["code"] == "03101"].iloc[0]
    assert kreis["n_workers_not_employed"] == 1
    assert table.loc[table["code"] == "03102", "n_workers_not_employed"].iloc[0] == 0
    # The check-1 section reports it rather than leaving the reader to infer the two cohorts.
    section = "\n".join(WP._state_shares_section(table))
    assert "n_workers_not_employed" in section and "UNIVERSE DIFFERENCE" in section


def test_commute_day_state_shares_warns_but_never_raises_on_many_not_employed(caplog):
    """Ruling R6: the not-employed rate is a warning even far above the 5 % warn bound."""
    persons = _check_1_persons(extra_not_employed=(9, 10))
    homes = _check_1_homes(persons)
    states = _check_1_states({1: "at_workplace", 9: "at_workplace", 10: "home"})
    with caplog.at_level("WARNING"):
        table = WP.commute_day_state_shares(states, persons, homes,
                                            _participation_table(persons, homes, 0.35))
    assert "NOT flagged employed" in caplog.text
    assert table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]["n_workers_not_employed"] == 2


def test_commute_day_state_shares_excludes_persons_outside_the_zgb():
    persons = _check_1_persons(employed_ids=(1, 2), extra_not_employed=())
    homes = _check_1_homes(persons, overrides={2: "09162"})
    states = _check_1_states({1: "at_workplace", 2: "home"})
    stats = {}
    # Person 2 lives outside the ZGB, so half the state frame is outside the universe here; the
    # bound is relaxed for the same reason as above.
    table = WP.commute_day_state_shares(states, persons, homes,
                                        _participation_table(persons, homes, 0.35),
                                        max_states_outside_employed_share=1.0, stats=stats)
    assert stats["n_outside_zgb"] == 1
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["n_employed"] == 1 and zgb["n_workers"] == 1
    assert zgb["share_at_workplace"] == pytest.approx(1.0)


def test_commute_day_state_shares_raises_when_the_denominator_disagrees():
    """The participation table and the state table must describe ONE universe."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    participation = _participation_table(persons, homes, 0.35)
    participation.loc[participation["code"] == "03101", "n_employed"] = 4  # the worker count
    with pytest.raises(ValueError, match="employed denominator disagrees"):
        WP.commute_day_state_shares(_check_1_states(), persons, homes, participation)


def test_commute_day_state_shares_raises_when_no_state_matches_an_employed_person():
    """A total join failure (id dtype drift) must NOT be reported as 0/0/0 + no_workplace 1.0."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    orphans = _check_1_states({901: "at_workplace", 902: "home", 903: "absent", 904: "home"})
    with pytest.raises(RuntimeError, match="broken person_id join"):
        WP.commute_day_state_shares(orphans, persons, homes,
                                    _participation_table(persons, homes, 0.35))


def test_commute_day_state_shares_raises_above_the_outside_universe_bound():
    """Ruling R6 branch (a): states whose person_id matches NO population row at all.

    Person ids 901-904 exist in no population frame, so they are a join failure and keep the
    fatal semantics -- unlike the not-employed persons of the test above.
    """
    # 8 employed persons; 4 matching states plus 4 that match nobody -> 50 % unresolvable.
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    states = _check_1_states({**_WORKER_STATES, 901: "home", 902: "home", 903: "home",
                              904: "home"})
    with pytest.raises(RuntimeError, match="resolve to no employed-universe row at all"):
        WP.commute_day_state_shares(states, persons, homes,
                                    _participation_table(persons, homes, 0.35))


def test_commute_day_state_shares_tolerates_a_one_percent_mismatch(caplog):
    """A 1 % residual stays below the default bound, is logged, and lands in ``stats``."""
    employed_ids = tuple(range(1, 101))
    persons = _check_1_persons(employed_ids=employed_ids, extra_not_employed=())
    homes = _check_1_homes(persons)
    drawn = {pid: "at_workplace" for pid in employed_ids[:99]}
    drawn[901] = "home"                                   # 1 of 100 matches nobody
    states = _check_1_states(drawn)

    stats = {}
    with caplog.at_level("INFO"):
        table = WP.commute_day_state_shares(states, persons, homes,
                                            _participation_table(persons, homes, 0.35),
                                            stats=stats)
    assert stats["n_states"] == 100
    assert stats["n_states_outside_employed_universe"] == 1
    assert stats["share_states_outside_employed_universe"] == pytest.approx(0.01)
    assert stats["n_workers_not_employed"] == 0
    assert "resolve to no employed-universe row at all" in caplog.text
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["n_employed"] == 100 and zgb["n_workers"] == 99
    assert zgb["share_at_workplace"] == pytest.approx(0.99)


def test_commute_day_state_shares_accepts_a_precomputed_employed_universe():
    """The stage computes the universe once per run and hands the same frame to both tables."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    employed = WP._employed_with_home_kreis(persons, homes)
    shared = WP.commute_day_state_shares(_check_1_states(), persons, homes,
                                         _participation_table(persons, homes, 0.35),
                                         employed=employed)
    recomputed = WP.commute_day_state_shares(_check_1_states(), persons, homes,
                                             _participation_table(persons, homes, 0.35))
    pd.testing.assert_frame_equal(shared, recomputed)
    # The shared frame must not be mutated by either call (the state column is added on a copy).
    assert WP.STATE_COLUMN not in employed.columns


# ------------------------------------------------------ general day absence (issue #370, Task 7)
#
# The general day-absence draw (braunschweig.synthesis.day_absence.absence_stage, ADR-0110) is a
# full-day, all-purpose absence and therefore takes precedence over the reporting-day commute
# state: a generally absent employed person makes no home->work trip today whatever the
# commute-day model drew for them (or failed to draw, if they have no assigned workplace at
# all). WP.apply_general_absence() performs the override; commute_day_state_shares() applies it
# to the whole employed universe BEFORE the per-Kreis shares are summed.

def test_apply_general_absence_overrides_only_the_generally_absent_persons(caplog):
    state_by_person = pd.Series(["at_workplace", "home", np.nan], index=[1, 2, 3])
    with caplog.at_level("INFO"):
        out = WP.apply_general_absence(state_by_person, {2, 3})
    assert out.loc[1] == "at_workplace"
    assert out.loc[2] == "absent"
    assert out.loc[3] == "absent"
    # Pure function: the input series is untouched.
    assert pd.isna(state_by_person.loc[3])
    # CLAUDE.md "Fallback transparency": the override is logged as a RATE, not a bare count.
    assert "2/3" in caplog.text
    assert "66.67%" in caplog.text


def test_commute_day_state_shares_folds_a_generally_absent_worker_into_absent():
    """Person 1 is drawn 'at_workplace' by the commute-day model but is generally absent all
    day -- the override must move exactly one person from at_workplace to absent, and report it
    in n_absent_general, while the four shares still sum to 1."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    participation = _participation_table(persons, homes, share_no_work_trip=0.35)

    baseline = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation)
    zgb_baseline = baseline[baseline["code"] == WP.ZGB_ROW_CODE].iloc[0]

    stats = {}
    table = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation,
                                        general_absent_person_ids={1}, stats=stats)
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["share_absent"] == pytest.approx(zgb_baseline["share_absent"] + 1.0 / 8.0)
    assert zgb["share_at_workplace"] == pytest.approx(
        zgb_baseline["share_at_workplace"] - 1.0 / 8.0)
    assert zgb["n_absent_general"] == 1
    assert stats["n_absent_general"] == 1
    kreis = table[table["code"] == "03101"].iloc[0]
    assert kreis["n_absent_general"] == 1
    assert (zgb["share_at_workplace"] + zgb["share_home"] + zgb["share_absent"]
            + zgb[WP.NO_WORKPLACE_SHARE]) == pytest.approx(1.0)


def test_commute_day_state_shares_counts_a_generally_absent_person_without_a_workplace_as_absent():
    """An employed person WITHOUT an assigned workplace (no drawn state at all) who is generally
    absent must count as 'absent', not fall into share_no_workplace."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    participation = _participation_table(persons, homes, share_no_work_trip=0.35)

    baseline = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation)
    zgb_baseline = baseline[baseline["code"] == WP.ZGB_ROW_CODE].iloc[0]

    # Person 5 is employed (_EMPLOYED_IDS) but carries no drawn state (absent from
    # _WORKER_STATES) -- the "no workplace" remainder -- and is generally absent all day.
    table = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation,
                                        general_absent_person_ids={5})
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["share_absent"] == pytest.approx(zgb_baseline["share_absent"] + 1.0 / 8.0)
    assert zgb[WP.NO_WORKPLACE_SHARE] == pytest.approx(
        zgb_baseline[WP.NO_WORKPLACE_SHARE] - 1.0 / 8.0)
    assert zgb["n_absent_general"] == 1
    # The override supplies a determined state where the model had none, so n_workers rises too.
    assert zgb["n_workers"] == zgb_baseline["n_workers"] + 1


def test_commute_day_state_shares_default_none_leaves_the_table_unchanged():
    """general_absent_person_ids=None (the default) is a strict no-op: every caller that
    predates issue #370 keeps its old output, including a zeroed n_absent_general column."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    participation = _participation_table(persons, homes, share_no_work_trip=0.35)
    without_kwarg = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation)
    with_none = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation,
                                            general_absent_person_ids=None)
    pd.testing.assert_frame_equal(without_kwarg, with_none)
    assert (without_kwarg["n_absent_general"] == 0).all()


def test_commute_day_state_shares_warns_when_the_general_absence_draw_matches_nobody(caplog):
    """CLAUDE.md 'Fallback transparency': a non-empty absence draw that overlaps NO employed
    person in this universe most likely signals a person_id join defect, not a real population
    fact, and must be logged loudly rather than silently reporting n_absent_general == 0."""
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    participation = _participation_table(persons, homes, share_no_work_trip=0.35)
    with caplog.at_level("WARNING"):
        table = WP.commute_day_state_shares(_check_1_states(), persons, homes, participation,
                                            general_absent_person_ids={901, 902})
    assert "join defect" in caplog.text.lower()
    zgb = table[table["code"] == WP.ZGB_ROW_CODE].iloc[0]
    assert zgb["n_absent_general"] == 0


def test_commute_day_state_shares_rejects_an_unknown_state():
    persons = _check_1_persons(employed_ids=(1,), extra_not_employed=())
    homes = _check_1_homes(persons)
    states = _check_1_states({1: "teleporting"})
    with pytest.raises(ValueError, match="unknown state"):
        WP.commute_day_state_shares(states, persons, homes,
                                    _participation_table(persons, homes, 0.35))


def test_commute_day_state_shares_rejects_a_duplicated_worker():
    persons = _check_1_persons(employed_ids=(1,), extra_not_employed=())
    homes = _check_1_homes(persons)
    states = pd.DataFrame({"person_id": [1, 1], "commute_day_state": ["home", "at_workplace"]})
    with pytest.raises(ValueError, match="EXACTLY one row per worker"):
        WP.commute_day_state_shares(states, persons, homes,
                                    _participation_table(persons, homes, 0.35))


def test_check_1_section_names_the_denominator_and_the_pre_registered_band():
    persons = _check_1_persons()
    homes = _check_1_homes(persons)
    table = WP.commute_day_state_shares(_check_1_states(), persons, homes,
                                        _participation_table(persons, homes, 0.35))

    section = "\n".join(WP._state_shares_section(table))
    assert "Check 1 (ADR-0104)" in section
    assert "+/- 3 pp on the regional aggregate only" in section
    assert "ASSUMPTION" in section
    assert "never gated" in section
    # The denominator must be stated, not left to be inferred.
    assert "DENOMINATOR" in section
    assert "share of EMPLOYED" in section
    assert "share of employed persons" in section
    assert "ZGB employed persons: 8" in section and "4 with an assigned workplace" in section
    assert "no_workplace" in section
    # 0.35 vs 0.3489 -> 0.11 pp, inside the pre-registered band.
    assert "within" in section
    # No section at all when the model produced no table (OFF path).
    assert WP._state_shares_section(None) == []


def test_check_1_verdict_uses_the_pre_registered_tolerance():
    assert WP.CHECK_1_TOLERANCE_PP == 3.0
    assert WP._check_1_verdict(2.9) == "within"
    assert WP._check_1_verdict(-3.0) == "within"
    assert WP._check_1_verdict(3.1) == "outside"
    assert WP._check_1_verdict(float("nan")) == "n/a"


# --------------------------------------------------------------------------- check 3 arithmetic

def _cordon_frames():
    states = pd.DataFrame({
        "person_id": [1, 2, 3, 4, 5],
        # Externals are persons 1-4 (3 at_workplace, 1 home); person 5 works internally.
        "commute_day_state": ["at_workplace", "at_workplace", "at_workplace", "home",
                              "home"],
    })
    work_locations = pd.DataFrame({"person_id": [1, 2, 3, 4, 5],
                                   "location_id": [101, 102, 103, 104, 105]})
    workplaces = pd.DataFrame({
        "location_id": [101, 102, 103, 104, 105],
        "commune_id": ["EXT03151000", "EXT03151000", "EXT03154000", "EXT03154000",
                       "03101000"],
    })
    return states, work_locations, workplaces


def test_external_at_workplace_share_counts_only_external_workers():
    states, work_locations, workplaces = _cordon_frames()
    stats = {}
    share = CORDON.external_at_workplace_share(states, work_locations, workplaces, stats=stats)
    assert share == pytest.approx(0.75)          # 3 of 4 external workers travel
    assert stats["n_external"] == 4
    assert stats["n_external_at_workplace"] == 3


def test_external_at_workplace_share_raises_without_a_single_external_worker():
    states, work_locations, workplaces = _cordon_frames()
    workplaces = workplaces.assign(commune_id="03101000")
    with pytest.raises(ValueError, match="external workplace"):
        CORDON.external_at_workplace_share(states, work_locations, workplaces)


def test_scaled_gate_volumes_scales_outbound_only_and_keeps_the_factor():
    assignment = pd.DataFrame({
        "ars5": ["03151", "03154", "03151"],
        "gate_id": ["g1", "g1", "g2"],
        "inbound": [100, 200, 50],
        "outbound": [400, 400, 100],
    })
    scaled = CORDON.scaled_gate_volumes(assignment, 0.75)
    assert list(scaled.columns) == list(CORDON.SCALED_GATE_COLUMNS)

    g1 = scaled[scaled["gate_id"] == "g1"].iloc[0]
    assert g1["inbound"] == 300           # inbound is NOT scaled
    assert g1["outbound"] == 800          # the register expectation is kept
    assert g1["outbound_at_workplace"] == 600
    assert g1["at_workplace_share_external"] == pytest.approx(0.75)
    g2 = scaled[scaled["gate_id"] == "g2"].iloc[0]
    assert g2["outbound_at_workplace"] == 75


def test_scaled_gate_volumes_rejects_a_share_outside_the_unit_interval():
    assignment = pd.DataFrame({"ars5": ["03151"], "gate_id": ["g1"],
                               "inbound": [10], "outbound": [10]})
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        CORDON.scaled_gate_volumes(assignment, 1.5)


def test_external_at_workplace_share_reports_both_join_drops():
    """Both sides of the inner join are counted, so a person_id defect cannot hide in it."""
    states, work_locations, workplaces = _cordon_frames()
    states = pd.concat([states, pd.DataFrame({"person_id": [77],
                                              "commute_day_state": ["home"]})],
                       ignore_index=True)                       # a state without a work row
    work_locations = pd.concat([work_locations,
                                pd.DataFrame({"person_id": [88], "location_id": [188]})],
                               ignore_index=True)               # a work row without a state
    stats = {}
    CORDON.external_at_workplace_share(states, work_locations, workplaces, stats=stats)
    assert stats["n_states_without_work_location"] == 1
    assert stats["n_work_locations_without_state"] == 1


def test_scaling_side_car_is_strict_json(tmp_path):
    """The counts behind the check-3 factor are persisted, not log-only, and parse strictly."""
    from braunschweig.analysis.json_output import write_json

    states, work_locations, workplaces = _cordon_frames()
    stats = {}
    share = CORDON.external_at_workplace_share(states, work_locations, workplaces, stats=stats)
    stats["unmeasurable"] = float("nan")                        # must survive as null
    path = write_json(str(tmp_path / CORDON.SCALING_JSON_NAME), stats)

    def _reject(constant):
        raise AssertionError(f"non-strict JSON constant {constant!r} in the side-car")

    payload = json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=_reject)
    assert payload["share"] == pytest.approx(share)
    assert payload["n_external"] == 4 and payload["n_external_at_workplace"] == 3
    assert payload["n_states_without_work_location"] == 0
    assert payload["unmeasurable"] is None


def test_cordon_validation_declares_the_state_stage_only_on_a_cordon_run():
    off = _ConfigureRecorder(config={"cordon_enabled": False})
    CORDON.configure(off)
    assert CORDON.STATE_STAGE not in off.stages

    on = _ConfigureRecorder(config={"cordon_enabled": True,
                                    CORDON.KEY_COMMUTE_DAY_STATE_ENABLED: True})
    CORDON.configure(on)
    assert CORDON.STATE_STAGE in on.stages
    assert "synthesis.population.spatial.primary.locations" in on.stages
    assert "braunschweig.locations.work" in on.stages

    disabled = _ConfigureRecorder(config={"cordon_enabled": True,
                                          CORDON.KEY_COMMUTE_DAY_STATE_ENABLED: False})
    CORDON.configure(disabled)
    assert CORDON.STATE_STAGE not in disabled.stages
