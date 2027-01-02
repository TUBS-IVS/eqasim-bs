"""Parking inputs of the prepared scenario (issue #249; design spec sections 3.6, 5.1, 5.4 and 5.5).

With ``parking_zones_enabled`` the preparation stage exports the tariff table of
``braunschweig.parking.zones_stage`` as the tariff model JSON next to ``<prefix>config.xml``, writes the
``braunschweigParking`` module that names this JSON by its bare file name, and lists both files in the parking
inputs report; ``matsim.output`` copies the listed files with the scenario. OFF declares no parking key but the
flag itself and no parking stage, leaves the prepared config byte-identical and writes no parking file.

The zones stage is faked: its tariff table is ``tests/fixtures/parking/parking_tariffs_fixture.csv`` read by the
production loader ``braunschweig.parking.zones.load_tariffs`` (the frame the real stage returns), which pins
arithmetic, not truth. The context double follows ``tests/test_vrb_zone_fares_prepare_wiring.py`` but is strict
in the execute phase, like synpp's ExecuteContext, so an execute-time read that configure() did not declare fails
here instead of in a real run (``tests/test_execute_context_config_contract.py``).
"""
from __future__ import annotations

import datetime
import gzip
import hashlib
import inspect
import json
import re
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import box

from braunschweig.matsim import config_modules
from braunschweig.matsim.simulation import plan_check, prepare
from braunschweig.parking import garages as parking_garages
from braunschweig.parking import zones as parking_zones
from matsim import output
from tests.stage_context import PREPARED_DMC_MODULE, PREPARED_ROAD_MODULES

REPO = Path(__file__).resolve().parents[1]
FIXTURE_DIRECTORY = REPO / "tests" / "fixtures" / "parking"
#: The fixture tariff table (spec 5.3 columns), the input of the faked zones stage.
FIXTURE_TARIFFS_PATH = FIXTURE_DIRECTORY / "parking_tariffs_fixture.csv"
#: The spec 5.4 model of the same table, built by the production export (scripts/export_parking_golden_cases.py).
FIXTURE_MODEL_PATH = FIXTURE_DIRECTORY / "parking_tariffs_fixture.json"
#: The fixture resident districts (spec Amendment C3), the districts layer of the faked zones stage.
FIXTURE_DISTRICTS_PATH = FIXTURE_DIRECTORY / "parking_resident_districts_fixture.geojson"
#: The fixture garages (spec Amendment E1), the garage layer of the faked zones stage.
FIXTURE_GARAGES_PATH = FIXTURE_DIRECTORY / "parking_garages_fixture.geojson"

PARKING_STAGE = "braunschweig.parking.zones_stage"
PREFIX = "bs_"
CONFIG_NAME = f"{PREFIX}config.xml"
TARIFFS_NAME = f"{PREFIX}parking_tariffs_2026-10-14.json"
REPORT_NAME = f"{PREFIX}parking_inputs_report.json"
#: The scenario files other than the config that matsim.output copies from the prepared stage.
SCENARIO_FILES = tuple(f"{PREFIX}{name}" for name in (
    "households.xml.gz", "population.xml.gz", "vehicles.xml.gz", "facilities.xml.gz", "network.xml.gz",
    "transit_schedule.xml.gz", "transit_vehicles.xml.gz"))

#: A prepared MATSim config as the Java preparation writes it: XML declaration, DOCTYPE and flat modules; its mode
#: choice module keeps the reach edit of execute() a no-op (#678, ``tests.stage_context.PREPARED_DMC_MODULE``).
PREPARED_CONFIG = ('<?xml version="1.0" encoding="utf-8"?>\n'
                   '<!DOCTYPE config SYSTEM "http://www.matsim.org/files/dtd/config_v2.dtd">\n'
                   '<config>\n'
                   '\t<module name="global">\n\t\t<param name="randomSeed" value="1234" />\n\t</module>\n'
                   '\t<module name="plans">\n\t\t<param name="inputPlansFile" value="bs_population.xml.gz" />\n'
                   '\t</module>\n'
                   + PREPARED_DMC_MODULE + PREPARED_ROAD_MODULES +
                   '</config>\n')


class _Context:
    """synpp context double: records what configure() declares, then serves only that to execute().

    Before ``executing`` is set it behaves like synpp's ConfigurationContext (an option resolves to the given
    value, else to its declared default); afterwards like its ExecuteContext: ``config`` takes the option alone
    and only for a declared option, and ``stage`` serves only declared stages.
    """

    def __init__(self, stage_path, values, paths=None):
        # The plan check (ADR-0146, #443) is the last step of execute() and reads qsim.endTime and the population file of the
        # written config, which these parking fixtures do not carry; it is tested in test_plan_check*.py and
        # test_prepare_plan_check_wiring.py (which also pins that it runs after the parking inputs), so it is off here.
        # The same for the standalone mode choice before iteration 0 (#542, ADR-0178), which runs the Java
        # runner on the written population these fixtures do not carry; tested in test_initial_mode_choice.py.
        # The same for the frozen pt walk lift (ADR-0189), which rewrites that population; tested in
        # test_frozen_pt_walk_lift.py and test_prepare_plan_check_wiring.py.
        # The road settings keep the generated values (#829); tested in test_road_dynamics.py.
        roads = prepare.road_dynamics
        self.values = {"osm_road_enrichment": False, roads.KEY_LINK_DYNAMICS: "FIFO",
                       roads.KEY_TRAFFIC_DYNAMICS: "queue", roads.KEY_SEPARATE_TRAVEL_TIMES: False,
                       plan_check.KEY_ENABLED: False, prepare.initial_mode_choice.KEY_ENABLED: False,
                       prepare.frozen_pt_walk_lift.KEY_ENABLED: False, **values}
        self.declared_config = {}
        self.declared_stages = []
        self.stages = {}
        self.paths = dict(paths or {})
        self.executing = False
        self._path = Path(stage_path)
        self._path.mkdir(parents=True, exist_ok=True)
        # execute() summarises the final schedule (departures per hour, #465) whatever the fare model does.
        if "output_prefix" in self.values:
            (self._path / "{}transit_schedule.xml.gz".format(self.values["output_prefix"])).write_bytes(
                gzip.compress(b"<transitSchedule><transitStops/></transitSchedule>"))

    def config(self, key, *default, **options):  # synpp's configure-time config also takes volatile=...
        if self.executing:
            if default or options:
                raise TypeError(f"ExecuteContext.config() takes the option alone; got more for {key!r}")
            if key not in self.declared_config:
                raise KeyError(f"Config option {key} is not requested")
            return self.declared_config[key]
        if key in self.values:
            self.declared_config[key] = self.values[key]
        elif default:
            self.declared_config[key] = default[0]
        else:
            self.declared_config.setdefault(key, None)
        return self.declared_config[key]

    def stage(self, name, **options):
        if not self.executing:
            self.declared_stages.append(name)
            return None
        if name not in self.declared_stages:
            raise KeyError(f"Stage {name} is not requested")
        return self.stages.get(name)

    def path(self, name=None):
        return str(self._path if name is None else self.paths[name])


def _fixture_tariffs() -> pd.DataFrame:
    """The fixture tariff table as the zones stage returns it: read by the production loader (typed, the
    identifier columns as text, e.g. 03102), so the export sees exactly the frame of a real release."""
    return parking_zones.load_tariffs(FIXTURE_TARIFFS_PATH)


def _zones_stage_result() -> dict:
    """The shape braunschweig.parking.zones_stage returns; the preparation reads the tariffs, the resident districts
    (read by the production loader, EPSG:25832, as the real stage returns them) and the sources."""
    tariffs = _fixture_tariffs()
    zones = gpd.GeoDataFrame({"zone_id": tariffs["zone_id"],
                              "geometry": [box(index, 0, index + 1, 1) for index in range(len(tariffs))]},
                             crs="EPSG:25832")
    sources = [{"source_id": "parking_tariffs_2026", "path": "braunschweig/parking/parking_tariffs_2026.csv",
                "sha256": hashlib.sha256(b"fixture tariff table").hexdigest()},
               {"source_id": "parking_zones_2026", "path": "braunschweig/parking/parking_zones_2026.geojson",
                "sha256": hashlib.sha256(b"fixture zone polygons").hexdigest()}]
    return {"zones": zones, "tariffs": tariffs, "workplace_shares": pd.DataFrame(),
            "coverage_register": pd.DataFrame(),
            "districts": parking_zones.load_resident_districts(FIXTURE_DISTRICTS_PATH),
            "garages": parking_garages.load_garages(FIXTURE_GARAGES_PATH, allow_legacy_columns=True), "sources": sources}


def _prepare_context(tmp_path, monkeypatch, **values):
    """A configured preparation context over a prepared config; the Java calls and the delegate are stubbed."""
    context = _Context(tmp_path / "prepare", {"output_prefix": PREFIX, "vrb_zone_fares_enabled": False,
                                              "cordon_enabled": False, "freight_enabled": False, **values})
    prepare.configure(context)
    context.executing = True
    context.stages["braunschweig.data.vrb.zones"] = gpd.GeoDataFrame(
        {"zone": ["1"], "geometry": [box(0, 0, 1, 1)]}, crs="EPSG:25832")
    context.stages[PARKING_STAGE] = _zones_stage_result()
    config = Path(context.path()) / CONFIG_NAME
    config.write_bytes(PREPARED_CONFIG.encode("utf-8"))
    monkeypatch.setattr(prepare.eqasim, "run", lambda ctx, command, arguments: None)
    monkeypatch.setattr(prepare.delegate, "execute", lambda ctx: CONFIG_NAME)
    return context, config


@pytest.mark.parametrize("values", [{}, {"parking_zones_enabled": False}], ids=["absent", "false"])
def test_off_declares_only_the_flag_and_leaves_the_prepared_config_byte_identical(
        tmp_path, monkeypatch, values):
    context, config = _prepare_context(tmp_path, monkeypatch, **values)
    assert context.declared_config[prepare.PARKING_KEY] is False
    # The flag is the ONLY parking key OFF declares -- not merely none of PARKING_DEFAULTS -- and no parking
    # stage is declared, so a key added later cannot leak into OFF configurations unnoticed.
    assert [key for key in context.declared_config if "parking" in key] == [prepare.PARKING_KEY]
    assert not [stage for stage in context.declared_stages if "parking" in stage]
    before = config.read_bytes()
    assert prepare.execute(context) == CONFIG_NAME
    assert config.read_bytes() == before
    assert not [path.name for path in config.parent.iterdir() if "parking" in path.name]


def test_on_declares_the_zones_stage_and_the_parking_parameters(tmp_path, monkeypatch):
    context, _ = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    assert PARKING_STAGE in context.declared_stages
    assert {key: context.declared_config[key] for key in prepare.PARKING_DEFAULTS} == {
        "parking_tariff_snapshot_date": "2026-10-14", "parking_terminal_stay_rule": "until_fee_end",
        "parking_minimum_stay_min": 15, "parking_garage_decay_m": 0.0, "parking_garage_decay_commute_m": None,
        "parking_garage_max_distance_m": 1000.0,
        "parking_garage_monthly_imputation": True, "parking_cost_utility_factor": 1.0,
        "parking_option_price_beta_u_per_eur": 0.310998}


@pytest.mark.parametrize("values, message", [
    ({"parking_terminal_stay_rule": "flat_8h"}, "parking_terminal_stay_rule"),
    # An unquoted YAML date arrives as datetime.date, not as the text the file name and the model carry.
    ({"parking_tariff_snapshot_date": datetime.date(2026, 9, 28)}, "parking_tariff_snapshot_date"),
    # The Java ParkingConfigGroup reads minimumStayMinutes as plain digits whose seconds fit a Java int; YAML `true`
    # arrives as a bool, which is an int in Python, and must not become a minimum of 1 min.
    ({"parking_minimum_stay_min": -1}, "parking_minimum_stay_min"),
    ({"parking_minimum_stay_min": 7.5}, "parking_minimum_stay_min"),
    ({"parking_minimum_stay_min": "15"}, "parking_minimum_stay_min"),
    ({"parking_minimum_stay_min": True}, "parking_minimum_stay_min"),
    ({"parking_minimum_stay_min": 35_791_395}, "parking_minimum_stay_min"),
    # Spec Amendment E6: the decay length is metres >= 0 (0 = garage options off), the maximum distance metres > 0
    ({"parking_garage_decay_m": -1.0}, "garage_decay_m must be a finite number of metres >= 0.*parking_garage_decay_m"),
    ({"parking_garage_decay_m": "400"}, "garage_decay_m must be a finite number"),
    ({"parking_garage_decay_m": float("nan")}, "garage_decay_m must be a finite number"),
    # spec Amendment H1: the commuter decay is metres >= 0, a number and no bool; it is required (never defaulted to lambda)
    # whenever the garage options are on
    ({"parking_garage_decay_commute_m": -1.0}, "garage_decay_commute_m must be a finite number of metres >= 0.*"
                                              "parking_garage_decay_commute_m"),
    ({"parking_garage_decay_commute_m": "250"}, "garage_decay_commute_m must be a finite number"),
    ({"parking_garage_decay_commute_m": float("nan")}, "garage_decay_commute_m must be a finite number"),
    ({"parking_garage_decay_commute_m": True}, "garage_decay_commute_m must be a finite number"),
    ({"parking_garage_decay_m": 400.0}, "garage_decay_commute_m is not given.*parking_garage_decay_commute_m"),
    ({"parking_garage_max_distance_m": 0.0}, "garage_max_distance_m must be a finite number of metres > 0"),
    ({"parking_garage_max_distance_m": True}, "garage_max_distance_m must be a finite number"),
    # spec Amendment F3: the imputation switch is a YAML boolean; the text "false" is truthy and must not keep it on silently
    ({"parking_garage_monthly_imputation": "false"}, "parking_garage_monthly_imputation must be true or false"),
    ({"parking_garage_monthly_imputation": 0}, "parking_garage_monthly_imputation must be true or false"),
    # spec v3 A2: the money coefficient of the option weights is a finite number >= 0, no bool and no text
    ({"parking_option_price_beta_u_per_eur": -0.1}, "option_price_beta_u_per_eur must be a finite number >= 0.*"
                                                    "parking_option_price_beta_u_per_eur"),
    ({"parking_option_price_beta_u_per_eur": float("nan")}, "option_price_beta_u_per_eur must be a finite number"),
    ({"parking_option_price_beta_u_per_eur": float("inf")}, "option_price_beta_u_per_eur must be a finite number"),
    ({"parking_option_price_beta_u_per_eur": True}, "option_price_beta_u_per_eur must be a finite number"),
    ({"parking_option_price_beta_u_per_eur": "0.31"}, "option_price_beta_u_per_eur must be a finite number"),
    ({"parking_option_price_beta_u_per_eur": None}, "option_price_beta_u_per_eur must be a finite number"),
], ids=["unsupported_terminal_stay_rule", "unquoted_yaml_date", "negative_minimum_stay", "fractional_minimum_stay",
        "text_minimum_stay", "boolean_minimum_stay", "minimum_stay_beyond_the_java_int_seconds", "negative_decay",
        "text_decay", "nan_decay", "negative_commute_decay", "text_commute_decay", "nan_commute_decay",
        "boolean_commute_decay", "commute_decay_missing_while_the_options_are_on", "zero_maximum_distance",
        "boolean_maximum_distance", "text_imputation", "numeric_imputation", "negative_option_price_beta",
        "nan_option_price_beta", "infinite_option_price_beta", "boolean_option_price_beta", "text_option_price_beta",
        "none_option_price_beta"])
def test_on_configure_rejects_a_parking_parameter_the_export_cannot_use(tmp_path, values, message):
    # Checked at configure time: the export itself runs only at the end of the preparation, hours later.
    context = _Context(tmp_path / "prepare", {"output_prefix": PREFIX, "cordon_enabled": False,
                                              "freight_enabled": False, "parking_zones_enabled": True, **values})
    with pytest.raises(ValueError, match=message):
        prepare.configure(context)


@pytest.mark.parametrize("snapshot_date, fix, wrong_fix", [
    (datetime.date(2026, 9, 28), "quote", None),
    ("2026-9-28", "YYYY-MM-DD", "quote"),
    ("28.09.2026", "YYYY-MM-DD", "quote"),
], ids=["unquoted_yaml_date", "quoted_but_unpadded", "quoted_but_german"])
def test_on_configure_names_the_fix_that_matches_the_bad_snapshot_date(tmp_path, snapshot_date, fix, wrong_fix):
    # An unquoted YAML date needs quotes; a quoted text in the wrong format already is quoted and needs the ISO
    # format instead, so telling its author to quote it would send them the wrong way.
    context = _Context(tmp_path / "prepare", {"output_prefix": PREFIX, "cordon_enabled": False,
                                              "freight_enabled": False, "parking_zones_enabled": True,
                                              "parking_tariff_snapshot_date": snapshot_date})
    with pytest.raises(ValueError, match="parking_tariff_snapshot_date") as error:
        prepare.configure(context)
    assert fix in str(error.value) and "'2026-10-14'" in str(error.value)
    if wrong_fix is not None:
        assert wrong_fix not in str(error.value)


def test_the_configure_check_uses_the_public_snapshot_date_validator(tmp_path, monkeypatch):
    # One validator for the configure-time check and the export: tariff_export.check_snapshot_date.
    calls = []
    real_check = prepare.tariff_export.check_snapshot_date
    monkeypatch.setattr(prepare.tariff_export, "check_snapshot_date",
                        lambda value: calls.append(value) or real_check(value))
    _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    assert calls == ["2026-10-14"]


def test_on_execute_exports_the_fixture_zones_as_the_tariff_model(tmp_path, monkeypatch):
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(context)
    model = json.loads((config.parent / TARIFFS_NAME).read_text(encoding="utf-8"))
    assert sorted(model["zones"]) == ["fx_bga_v2", "fx_bs_ia", "fx_bs_ia_v2", "fx_bs_ib", "fx_bs_ib_v2", "fx_campus",
                                      "fx_campus_tie_v2", "fx_campus_v2", "fx_capped_street_v2",
                                      "fx_ev_clip_v3", "fx_ev_expired_v3", "fx_ev_street_v3", "fx_frac",
                                      "fx_garage_window_v2", "fx_ia_nolong_v3", "fx_pe", "fx_res_a", "fx_res_garage_v2",
                                      "fx_res_nopermit_v2", "fx_sz", "fx_wob", "fx_wob_v2"]
    # Same fixture table, same production export: the cents and seconds of the committed fixture model.
    assert model["zones"] == json.loads(FIXTURE_MODEL_PATH.read_text(encoding="utf-8"))["zones"]
    # The districts of the release reach the model, so the Java plan check knows which district ids a plan may carry
    # (not an empty list: the preparation passes the layer of the zones stage on).
    assert [entry["district_id"] for entry in model["resident_districts"]] == [
        "fx_district_a", "fx_district_b", "fx_district_sz_a"]
    assert model["resident_districts"] == json.loads(FIXTURE_MODEL_PATH.read_text(encoding="utf-8"))["resident_districts"]
    assert model["sources"] == context.stages[PARKING_STAGE]["sources"]
    assert (model["schema_version"], model["tariff_snapshot_date"], model["terminal_stay_rule"]) == (
        5, "2026-10-14", "until_fee_end")
    # spec v3 A2: the configured money coefficient of the option weights reaches the model (the default of the stage)
    assert model["option_price_beta_u_per_eur"] == 0.310998
    # The garages of the release reach the model; the default decay is 0 (the garage options off), the default maximum
    # distance 1000 m (spec Amendment E6).
    fixture_model = json.loads(FIXTURE_MODEL_PATH.read_text(encoding="utf-8"))
    # The fixture geojson keeps a legacy layout without the max_stay_min column (the dataset has it since spec v3 B), so every
    # exported garage carries null here; the committed fixture model has the maximum of three fixture garages, which the golden
    # exporter sets from the sidecar tests/fixtures/parking/parking_garages_fixture_max_stay_min.json.
    assert all(entry["max_stay_min"] is None for entry in model["garages"])
    assert [{key: value for key, value in entry.items() if key != "max_stay_min"} for entry in model["garages"]] == [
        {key: value for key, value in entry.items() if key != "max_stay_min"} for entry in fixture_model["garages"]]
    assert len(model["garages"]) == 38
    assert (model["garage_decay_m"], model["garage_decay_commute_m"], model["garage_max_distance_m"]) == (0.0, 0.0, 1000.0)


def test_on_execute_writes_the_configured_garage_parameters_into_the_model_and_the_report(tmp_path, monkeypatch, capsys):
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True, parking_garage_decay_m=400.0,
                                       parking_garage_decay_commute_m=250.0, parking_garage_max_distance_m=800.0)
    prepare.execute(context)
    model = json.loads((config.parent / TARIFFS_NAME).read_text(encoding="utf-8"))
    assert (model["garage_decay_m"], model["garage_decay_commute_m"], model["garage_max_distance_m"]) == (
        400.0, 250.0, 800.0)
    report = json.loads((config.parent / REPORT_NAME).read_text(encoding="utf-8"))
    assert (report["garages_listed"], report["garages_priced"], report["garage_decay_m"],
            report["garage_decay_commute_m"], report["garage_max_distance_m"]) == (38, 38, 400.0, 250.0, 800.0)
    [line] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[parking]")]
    assert "garages priced 38 of 38 listed" in line and "garage options ON" in line
    assert "commuter decay length 250 m" in line


@pytest.mark.parametrize("beta", [0.0, 0.5, 2.0], ids=["v2_weights", "half", "double"])
def test_the_option_price_coefficient_is_written_into_the_model_the_report_and_the_log_line(
        tmp_path, monkeypatch, capsys, beta):
    # Spec v3 A2 (ASSUMPTION G1-d, ADR-0142 decision 2): the config key parking_option_price_beta_u_per_eur is the money coefficient
    # of the option weights; it travels in the TARIFF MODEL (not as a module parameter: it is part of the tariff
    # state the Java reader checks against betaCost_u_MU) and is recorded in the inputs report and the log line.
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True,
                                       parking_option_price_beta_u_per_eur=beta)
    prepare.execute(context)
    model = json.loads((config.parent / TARIFFS_NAME).read_text(encoding="utf-8"))
    assert model["option_price_beta_u_per_eur"] == beta
    report = json.loads((config.parent / REPORT_NAME).read_text(encoding="utf-8"))
    assert report["option_price_beta_u_per_eur"] == beta
    assert "option_price_beta_u_per_eur" not in config.read_bytes().decode("utf-8")
    [line] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[parking]")]
    assert f"option price coefficient {beta:g} per EUR" in line


def test_the_option_price_coefficient_default_is_the_magnitude_of_the_mode_choice_cost_coefficient(tmp_path, monkeypatch):
    # 0.310998 = |BraunschweigModeParameters.betaCost_u_MU| (eqasim-java-bs): ASSUMPTION G1-d, no income or distance term. The
    # Java startup check ParkingOptionPriceBetaCheck refuses a tariff model whose value differs by more than 1e-9.
    assert prepare.PARKING_DEFAULTS["parking_option_price_beta_u_per_eur"] == 0.310998
    context, _ = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    assert context.declared_config["parking_option_price_beta_u_per_eur"] == 0.310998


STALE_DECAY_WARNING = "decay lengths were calibrated with"


@pytest.mark.parametrize("values, run_beta", [
    ({"parking_garage_decay_m": 324.31, "parking_garage_decay_commute_m": 261.57,
      "parking_option_price_beta_u_per_eur": 0.0}, 0.0),
    ({"parking_garage_decay_m": 324.31, "parking_garage_decay_commute_m": 0.0,
      "parking_option_price_beta_u_per_eur": 0.5}, 0.5),
    ({"parking_garage_decay_m": 0.0, "parking_garage_decay_commute_m": 261.57,
      "parking_option_price_beta_u_per_eur": 0.5}, 0.5)],
    ids=["price_free_run", "other_beta_general_decay", "other_beta_commuter_decay"])
def test_a_decay_length_calibrated_at_another_beta_than_the_run_uses_warns(tmp_path, monkeypatch, caplog, values, run_beta):
    # ADR-0142 decision 2, spec v3 B5: the committed decay lengths were calibrated WITH the price term at the coefficient
    # PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR (the table states it, a test pins it); a run with garage options on and
    # another coefficient reproduces other garage shares than the calibrated ones, which the preparation says in the log.
    context, _ = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True, **values)
    with caplog.at_level("WARNING", logger=prepare.log.name):
        prepare.execute(context)
    [record] = [record for record in caplog.records if STALE_DECAY_WARNING in record.getMessage()]
    assert record.levelname == "WARNING"
    message = record.getMessage()
    assert f"parking_option_price_beta_u_per_eur {prepare.PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR:g}" in message
    assert f"this run uses {run_beta:g}" in message
    assert "parking_garage_decay_calibration_2026" in message and "calibrate_garage_decay.py" in message


@pytest.mark.parametrize("values", [
    {"parking_garage_decay_m": 324.31, "parking_garage_decay_commute_m": 261.57},
    {"parking_garage_decay_m": 324.31, "parking_garage_decay_commute_m": 261.57,
     "parking_option_price_beta_u_per_eur": 0.310998},
    {},
    {"parking_garage_decay_m": 0.0, "parking_garage_decay_commute_m": 0.0, "parking_option_price_beta_u_per_eur": 0.0},
    {"parking_garage_decay_m": 0.0, "parking_garage_decay_commute_m": 0.0}],
    ids=["default_beta", "calibrated_beta", "default_decays_zero", "options_off_beta_zero", "options_off"])
def test_no_decay_warning_at_the_calibrated_beta_or_without_garage_options(tmp_path, monkeypatch, caplog, values):
    context, _ = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True, **values)
    with caplog.at_level("WARNING", logger=prepare.log.name):
        prepare.execute(context)
    assert not [record for record in caplog.records if STALE_DECAY_WARNING in record.getMessage()]


def test_the_calibrated_beta_constant_is_the_default_of_the_run_and_the_stale_wording_is_gone():
    assert (prepare.PARKING_GARAGE_DECAY_CALIBRATED_BETA_U_PER_EUR
            == prepare.PARKING_DEFAULTS["parking_option_price_beta_u_per_eur"] == 0.310998)
    source = Path(prepare.__file__).read_text(encoding="utf-8")
    assert "stale until" not in source and "price-free weights" not in source


def test_a_commuter_decay_of_zero_is_written_and_named_in_the_log_line(tmp_path, monkeypatch, capsys):
    # 0 switches the garage options off for work and education only (ASSUMPTION G1-c); it is explicit in model and log
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True, parking_garage_decay_m=400.0,
                                       parking_garage_decay_commute_m=0.0)
    prepare.execute(context)
    model = json.loads((config.parent / TARIFFS_NAME).read_text(encoding="utf-8"))
    assert (model["garage_decay_m"], model["garage_decay_commute_m"]) == (400.0, 0.0)
    [line] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[parking]")]
    assert "commuter decay length 0 m (commuter garage options OFF)" in line


def test_garage_options_without_a_priced_garage_fail_instead_of_pricing_nothing(tmp_path, monkeypatch):
    context, _ = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True, parking_garage_decay_m=400.0,
                                  parking_garage_decay_commute_m=250.0)
    unpriced = context.stages[PARKING_STAGE]["garages"].iloc[0:0]
    context.stages[PARKING_STAGE]["garages"] = unpriced
    with pytest.raises(ValueError, match="no priced garage"):
        prepare.execute(context)


def test_on_execute_writes_the_parking_module_and_keeps_every_other_byte_of_the_config(tmp_path, monkeypatch):
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(context)
    assert config_modules.read_module(config, prepare.PARKING_MODULE) == {
        "enabled": "true", "tariffsPath": TARIFFS_NAME, "terminalStayRule": "until_fee_end",
        "minimumStayMinutes": "15"}
    text = config.read_bytes().decode("utf-8")
    assert text.startswith(PREPARED_CONFIG[:PREPARED_CONFIG.rindex("</config>")])
    assert text.endswith("\t</module>\n</config>\n")


@pytest.mark.parametrize("minimum_stay_min, text", [(0, "0"), (30, "30"), (35_791_394, "35791394")],
                         ids=["rule_off", "sensitivity_arm_30_min", "largest_value_java_accepts"])
def test_on_execute_writes_the_configured_minimum_stay_as_plain_digits(tmp_path, monkeypatch, minimum_stay_min, text):
    # 0 and 30 min are the sensitivity arms of rule L1 (ADR-0139); 35,791,394 min is the largest value whose seconds
    # fit a Java int. The Java side reads plain digits only, so the value travels without a sign or decimals.
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True,
                                       parking_minimum_stay_min=minimum_stay_min)
    prepare.execute(context)
    assert config_modules.read_module(config, prepare.PARKING_MODULE)["minimumStayMinutes"] == text
    report = json.loads((config.parent / REPORT_NAME).read_text(encoding="utf-8"))
    assert report["minimum_stay_min"] == minimum_stay_min


@pytest.mark.parametrize("factor, written", [(0.5, "0.5"), (2.0, "2.0"), (0.0, "0.0"), (10.0, "10.0"),
                                              (0.00001, "0.00001")],
                         ids=["half", "double", "zero_is_valid", "upper_bound", "plain_decimal_not_scientific"])
def test_cost_factor_is_written_to_the_parking_module_and_validated(tmp_path, monkeypatch, factor, written):
    # Spec v3 A3: the factor travels as the module parameter costFactor in plain decimal (the Java side reads it as a
    # Double in [0, 10]) and is recorded in the inputs report; ASSUMPTION CF: a sensitivity, never calibrated.
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True,
                                       parking_cost_utility_factor=factor)
    prepare.execute(context)
    assert config_modules.read_module(config, prepare.PARKING_MODULE) == {
        "enabled": "true", "tariffsPath": TARIFFS_NAME, "terminalStayRule": "until_fee_end",
        "minimumStayMinutes": "15", "costFactor": written}
    report = json.loads((config.parent / REPORT_NAME).read_text(encoding="utf-8"))
    assert report["parking_cost_utility_factor"] == factor


def test_the_default_cost_factor_leaves_the_module_as_v2_wrote_it(tmp_path, monkeypatch):
    # 1.0 writes no costFactor line (the Java default is 1.0), so the written config of every run without the
    # sensitivity stays byte-identical to the v2 config; an explicit 1.0 is the same run.
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True,
                                       parking_cost_utility_factor=1.0)
    prepare.execute(context)
    assert "costFactor" not in config.read_bytes().decode("utf-8")
    assert "parking_cost_utility_factor" in context.declared_config


def test_the_cost_factor_is_inert_when_the_zones_are_off(tmp_path, monkeypatch):
    # The factor scales the PARKING cost; without zones there is no parking input, no module and no costFactor, whatever
    # value a config carries, and the key is not even declared (so it cannot change a stage hash of an OFF run).
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=False,
                                       parking_cost_utility_factor=2.0)
    before = config.read_bytes()
    assert "parking_cost_utility_factor" not in context.declared_config
    assert prepare.execute(context) == CONFIG_NAME
    assert config.read_bytes() == before and b"costFactor" not in before
    assert not [path.name for path in config.parent.iterdir() if "parking" in path.name]


@pytest.mark.parametrize("value", [-1, -0.5, float("nan"), float("inf"), 10.5, "1.0", True, None],
                         ids=["negative_int", "negative", "nan", "infinite", "above_the_java_range", "text", "boolean",
                              "none"])
def test_a_cost_factor_outside_the_java_range_is_refused_at_configure_time(tmp_path, value):
    context = _Context(tmp_path / "prepare", {"output_prefix": PREFIX, "cordon_enabled": False,
                                              "freight_enabled": False, "parking_zones_enabled": True,
                                              "parking_cost_utility_factor": value})
    with pytest.raises(ValueError, match=r"parking_cost_utility_factor must be a finite number in \[0, 10\]"):
        prepare.configure(context)


def test_module_paths_are_relative_and_listed_in_report(tmp_path, monkeypatch):
    # Review focus 5 of the plan: a relocated scenario resolves tariffsPath next to its config, so the module
    # must name the file without a directory, and the report that matsim.output copies from must list it.
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(context)
    tariffs_path = config_modules.read_module(config, prepare.PARKING_MODULE)["tariffsPath"]
    assert tariffs_path == TARIFFS_NAME == Path(tariffs_path).name
    assert "/" not in tariffs_path and "\\" not in tariffs_path
    assert (config.parent / tariffs_path).is_file()
    report = json.loads((config.parent / REPORT_NAME).read_text(encoding="utf-8"))
    assert report["parking_input_files"] == [tariffs_path, REPORT_NAME]
    assert report == {"parking_input_files": [TARIFFS_NAME, REPORT_NAME], "zones": 22, "resident_districts": 3,
                      "zone_types": {"campus": 3, "resident_zone": 3, "street_paid": 16},
                      "terminal_stay_rule": "until_fee_end", "minimum_stay_min": 15,
                      "garages_listed": 38, "garages_priced": 38, "garage_decay_m": 0.0, "garage_decay_commute_m": 0.0,
                      "garage_max_distance_m": 1000.0, "option_price_beta_u_per_eur": 0.310998,
                      "garage_monthly_imputation": True, "parking_cost_utility_factor": 1.0,
                      "garage_monthly_products": parking_garages.monthly_summary(
                          context.stages[PARKING_STAGE]["garages"], imputation=True),
                      "sources": context.stages[PARKING_STAGE]["sources"]}


def test_on_execute_logs_the_zone_count_and_the_file_names_once(tmp_path, monkeypatch, capsys):
    context, _ = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(context)
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[parking]")]
    assert len(lines) == 1, lines
    assert "22 zones" in lines[0] and "3 resident districts" in lines[0], lines[0]
    assert TARIFFS_NAME in lines[0] and REPORT_NAME in lines[0], lines[0]


def test_a_second_execute_on_the_same_config_is_idempotent(tmp_path, monkeypatch):
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(context)
    written = {name: (config.parent / name).read_bytes() for name in (CONFIG_NAME, TARIFFS_NAME, REPORT_NAME)}
    prepare.execute(context)
    assert {name: (config.parent / name).read_bytes() for name in written} == written
    assert written[CONFIG_NAME].decode("utf-8").count(f'<module name="{prepare.PARKING_MODULE}">') == 1


def test_a_conflicting_parking_module_is_refused_and_no_report_is_written(tmp_path, monkeypatch):
    context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    config_modules.write_module(config, prepare.PARKING_MODULE, {
        "enabled": "true", "tariffsPath": "bs_parking_tariffs_2025-01-01.json", "terminalStayRule": "until_fee_end"})
    before = config.read_bytes()
    with pytest.raises(ValueError, match="conflicting braunschweigParking configuration"):
        prepare.execute(context)
    assert config.read_bytes() == before
    assert not (config.parent / REPORT_NAME).exists()


def test_parking_inputs_are_written_last_into_the_final_config(tmp_path, monkeypatch):
    # After the cordon cut, the freight injection and the VRB fare inputs: the module belongs in the config the
    # run reads, which the cut replaces and the freight injection rewrites.
    context = _Context(tmp_path / "prepare", {"output_prefix": PREFIX, "vrb_zone_fares_enabled": True,
                                              "cordon_enabled": True, "freight_enabled": True,
                                              "parking_zones_enabled": True})
    prepare.configure(context)
    context.executing = True
    context.stages[PARKING_STAGE] = _zones_stage_result()
    cut_config = f"{PREFIX}cut_config.xml"
    events = []

    def cut_to_cordon(ctx):
        events.append("cordon_cut")
        (Path(ctx.path()) / cut_config).write_bytes(PREPARED_CONFIG.encode("utf-8"))
        return cut_config

    write_parking_inputs = prepare._write_parking_inputs
    monkeypatch.setattr(prepare.delegate, "execute", lambda ctx: events.append("delegate") or CONFIG_NAME)
    monkeypatch.setattr(prepare, "_verify_gate_facility_links", lambda ctx: events.append("gate_links"))
    monkeypatch.setattr(prepare, "_attach_vrb_tariff_zones", lambda ctx: events.append("vrb_zones"))
    monkeypatch.setattr(prepare, "_cut_to_cordon", cut_to_cordon)
    monkeypatch.setattr(prepare, "_inject_freight", lambda ctx, name: events.append(("freight", name)) or 1)
    # The in-commuter strategy blocks (eqasim-bs#566) are tested in tests/test_incommuter_subpopulation.py.
    monkeypatch.setattr(prepare, "_add_incommuter_strategies",
                        lambda ctx, name: events.append(("incommuter_strategies", name)))
    monkeypatch.setattr(prepare, "_summarise_final_schedule", lambda ctx: {})
    monkeypatch.setattr(prepare, "_write_vrb_fare_inputs",
                        lambda ctx, name, summary: events.append(("vrb_inputs", name)))
    monkeypatch.setattr(prepare, "_write_parking_inputs",
                        lambda ctx, name: (events.append(("parking", name)), write_parking_inputs(ctx, name)))
    assert prepare.execute(context) == cut_config
    assert events == ["delegate", "gate_links", "vrb_zones", "cordon_cut", ("freight", cut_config),
                      ("incommuter_strategies", cut_config), ("vrb_inputs", cut_config), ("parking", cut_config)]
    module = config_modules.read_module(Path(context.path()) / cut_config, prepare.PARKING_MODULE)
    assert module["tariffsPath"] == TARIFFS_NAME


@pytest.mark.parametrize("module_name", ["braunschweig.parking.tariff_export", "braunschweig.matsim.config_modules",
                                         "braunschweig.parking.cost"])
def test_prepare_token_changes_when_a_module_that_shapes_the_parking_inputs_changes(tmp_path, monkeypatch,
                                                                                  module_name):
    # tariff_export builds and writes the model, config_modules writes the module, and cost.ZoneTariff decides
    # every zone entry of the model: an edit to any of them must invalidate a cached prepared scenario.
    before = prepare.validate(_TokenContext(tmp_path))
    getsource = inspect.getsource
    monkeypatch.setattr(inspect, "getsource", lambda obj: getsource(obj) + (
        "\nZ_PROBE = 1\n" if getattr(obj, "__name__", None) == module_name else ""))
    assert prepare.validate(_TokenContext(tmp_path)) != before


def test_prepare_token_holds_the_committed_fare_model_tables_by_file_name(tmp_path):
    from braunschweig.data.vrb import fare_model_export
    token = prepare.validate(_TokenContext(tmp_path))
    assert token["format"] == 2
    # The fare tables by file name, plus the lots release of the large-site access (absent here; ADR-0169).
    assert set(token["files"]) == ({Path(path).name for path in fare_model_export.committed_input_paths()}
                                   | {prepare.delegate.LARGE_FACILITY_ACCESS_LOTS_DATASET})
    assert token["files"][prepare.delegate.LARGE_FACILITY_ACCESS_LOTS_DATASET] == "absent"


class _TokenContext:
    """validate() reads the data path of the large-site access lots release (ADR-0169) from the stage context;
    with no file under ``data_path`` the token records it as "absent"."""

    def __init__(self, data_path):
        self.data_path = str(data_path)

    def config(self, key, default=None):
        values = {"data_path": self.data_path,
                  prepare.delegate.LARGE_FACILITY_ACCESS_LOTS_KEY: "braunschweig/parking/parking_lots_osm_2026.csv"}
        return values.get(key, default)


def _output_context(tmp_path, prepare_dir, **values):
    """A configured matsim.output context over ``prepare_dir``; the run, the jar and the archive are off."""
    out = tmp_path / "out"
    out.mkdir()
    for name in SCENARIO_FILES:
        (prepare_dir / name).write_bytes(b"scenario file stand-in")
    context = _Context(tmp_path / "output_stage", {"run_matsim": False, "write_jar": False, "output_path": str(out),
                                                   "output_prefix": PREFIX, "vrb_zone_fares_enabled": False,
                                                   **values},
                       paths={"matsim.simulation.prepare": prepare_dir})
    output.configure(context)
    context.executing = True
    context.stages["matsim.simulation.prepare"] = CONFIG_NAME
    return context, out


def test_output_copies_the_listed_parking_inputs_next_to_the_exported_config(tmp_path, monkeypatch):
    prepare_context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(prepare_context)
    context, out = _output_context(tmp_path, config.parent, parking_zones_enabled=True)
    output.execute(context)
    # The scenario files, the config and the two listed parking files; working files such as the transit zone
    # shapefile stay behind.
    assert sorted(path.name for path in out.iterdir()) == sorted(
        (*SCENARIO_FILES, CONFIG_NAME, TARIFFS_NAME, REPORT_NAME))
    for name in (TARIFFS_NAME, REPORT_NAME):
        assert (out / name).read_bytes() == (config.parent / name).read_bytes()
    # The exported scenario resolves its tariff model relative to its own config.
    tariffs_path = config_modules.read_module(out / CONFIG_NAME, prepare.PARKING_MODULE)["tariffsPath"]
    assert (out / tariffs_path).is_file()


@pytest.mark.parametrize("values", [{}, {"parking_zones_enabled": False}], ids=["absent", "false"])
def test_output_copies_no_parking_input_when_off(tmp_path, values):
    prepare_dir = tmp_path / "prepare"
    prepare_dir.mkdir()
    (prepare_dir / CONFIG_NAME).write_bytes(PREPARED_CONFIG.encode("utf-8"))
    context, out = _output_context(tmp_path, prepare_dir, **values)
    assert context.declared_config["parking_zones_enabled"] is False
    # The prepared stage holds no parking report: OFF must not look for one.
    output.execute(context)
    assert sorted(path.name for path in out.iterdir()) == sorted((*SCENARIO_FILES, CONFIG_NAME))


def test_copy_parking_inputs_fails_naming_a_missing_listed_file(tmp_path, monkeypatch):
    prepare_context, config = _prepare_context(tmp_path, monkeypatch, parking_zones_enabled=True)
    prepare.execute(prepare_context)
    (config.parent / TARIFFS_NAME).unlink()
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(FileNotFoundError, match=re.escape(TARIFFS_NAME)):
        output.copy_parking_inputs(config.parent, out, PREFIX)
    assert not list(out.iterdir())


def test_the_monthly_imputation_switch_reaches_the_export_the_model_register_the_report_and_the_log(
        tmp_path, monkeypatch, capsys):
    """Spec Amendment F3: with an imputed product in the release the default (true) exports it and lists ASSUMPTION P13; the
    sensitivity arm 'published only' (false) exports nothing for that garage and leaves the register as before."""
    results = {}
    for flag in (True, False):
        context, config = _prepare_context(tmp_path / str(flag), monkeypatch, parking_zones_enabled=True,
                                           parking_garage_monthly_imputation=flag)
        garages = context.stages[PARKING_STAGE]["garages"]
        index = garages.index[garages["monthly_eur"].isna() & garages["priced"] & (garages["facility_kind"] == "garage")][0]
        garages.loc[index, "monthly_imputed_eur"] = 107.48
        prepare.execute(context)
        model = json.loads((config.parent / TARIFFS_NAME).read_text(encoding="utf-8"))
        report = json.loads((config.parent / REPORT_NAME).read_text(encoding="utf-8"))
        results[flag] = (model, report, garages.loc[index, "garage_id"])
    on, off = results[True], results[False]
    imputed = {entry["garage_id"]: entry["monthly_cents"] for entry in on[0]["garages"]}[on[2]]
    assert imputed == 10748
    assert {entry["garage_id"]: entry["monthly_cents"] for entry in off[0]["garages"]}[off[2]] is None
    assert any(text.startswith("ASSUMPTION P13:") for text in on[0]["assumptions"])
    assert not any(text.startswith("ASSUMPTION P13:") for text in off[0]["assumptions"])
    assert on[1]["garage_monthly_imputation"] is True and off[1]["garage_monthly_imputation"] is False
    assert sum(entry["imputed"] for entry in on[1]["garage_monthly_products"].values()) == 1
    assert sum(entry["imputed"] for entry in off[1]["garage_monthly_products"].values()) == 0
    out = capsys.readouterr().out
    assert "parking_garage_monthly_imputation=True, ASSUMPTION P13" in out and "imputed 1" in out
    assert "parking_garage_monthly_imputation=False, ASSUMPTION P13" in out
