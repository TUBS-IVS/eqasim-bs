"""The central file with the numbers of the mode choice and the simulation (ADR-0318)."""
from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
import zipfile

import pytest
import yaml

from braunschweig.matsim import config_modules, initial_mode_choice as I
from braunschweig.matsim.scenario import sumo_config
from braunschweig.matsim.simulation import mode_choice_reach as R
from braunschweig.matsim.simulation import model_parameters as M
from braunschweig.matsim.simulation import plan_check as C, prepare
from matsim import output
from tests.test_freight_injection_wiring import RecordingContext
from tests.stage_context import PREPARED_DMC_MODULE, prepare_reach_defaults

PRODUCTION = "configs/model_parameters.yml"


def _config(path, *, walk="1.25", replanning="0.05", keep="0.95", threshold="0.001"):
    """A prepared config as the Java steps write it with the production values."""
    def module(name, *params, sets=""):
        rows = "".join(f'\t\t<param name="{key}" value="{value}" />\n' for key, value in params)
        return f'\t<module name="{name}">\n{rows}{sets}\t</module>\n'

    def group(kind, *params):
        rows = "".join(f'\t\t\t<param name="{key}" value="{value}" />\n' for key, value in params)
        return f'\t\t<parameterset type="{kind}" >\n{rows}\t\t</parameterset>\n'

    def mode(name, speed):
        return group("teleportedModeParameters", ("beelineDistanceFactor", "1.3"), ("mode", name),
                     ("teleportedModeSpeed", speed))

    def strategy(name, weight, subpopulation="null"):
        return group("strategysettings", ("strategyName", name), ("subpopulation", subpopulation), ("weight", weight))

    path.write_text('<?xml version="1.0" encoding="utf-8"?>\n<config>\n' + PREPARED_DMC_MODULE
                    + module("eqasim", ("crossingPenalty", "0.0"), ("modeParametersPath", "null"))
                    + module("eqasim:termination", ("horizon", "10"), ("minimumIterations", "0"), ("smoothing", "20"),
                             ("threshold", threshold))
                    + module("routing", sets=mode("bike", "3.1") + mode("walk", walk)
                             + mode("bicycle", "4.166666666666667"))
                    + module("replanning", sets=strategy("DiscreteModeChoice", replanning) + strategy("KeepLastSelected", keep)
                             + strategy("KeepLastSelected", "0.9", "incommuter"))
                    + "</config>\n", encoding="utf-8")
    return path


def _jar(path, support=M.JAR_SUPPORT):
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in support.items():
            archive.writestr(name, b"..." + content + b"...")
    return path


def _variant(tmp_path, change):
    document = yaml.safe_load((M.REPOSITORY / PRODUCTION).read_text(encoding="utf-8"))
    change(document)
    path = tmp_path / "variant.yml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return str(path)


def test_the_production_file_differs_from_the_jar_only_in_the_crossing_penalty():
    """These are the numbers of eqasim-java-bs at ADR-0318. Only the crossing penalty is 0 instead of 4.2 s, because the
    speeds of the production roads contain the delay at junctions (ADR-0321)."""
    parameters = M.load(PRODUCTION)
    assert parameters.mode_choice == {
        "betaCost_u_MU": -0.310998, "lambdaCostEuclideanDistance": -0.257501, "referenceEuclideanDistance_km": 4.4,
        "lambdaCostIncome": -0.8169, "referenceHouseholdIncome_MU": 3220.0, "betaAccessTime_u_min": -0.031239,
        "car.alpha_u": 0.4, "car.betaTravelTime_u_min": -0.042431, "car.constantParkingSearchPenalty_min": 0.0,
        "car.additionalAccessEgressWalkTime_min": 0.0, "carPassenger.alpha_u": -1.4,
        "carPassenger.betaInVehicleTravelTime_u_min": -0.069976, "carPassenger.betaDrivingPermit_u": -0.835542,
        "pt.alpha_u": 0.0, "pt.betaInVehicleTime_u_min": -0.025501, "pt.betaWaitingTime_u_min": -0.021801,
        "pt.betaLineSwitch_u": -0.417658, "braunschweigPt.betaDrivingPermit_u": -0.531426,
        "braunschweigPt.onlyBus_u": -1.416309, "bike.alpha_u": -0.5, "bike.betaTravelTime_u_min": -0.093485,
        "bike.betaAgeOver18_u_a": 0.0, "walk.alpha_u": 1.8, "walk.betaTravelTime_u_min": -0.162285}
    assert M.adapt_arguments(parameters) == [
        "--config:routing.teleportedModeParameters[mode=walk].teleportedModeSpeed", "1.25",
        "--config:routing.teleportedModeParameters[mode=walk].beelineDistanceFactor", "1.3",
        "--config:routing.teleportedModeParameters[mode=bicycle].teleportedModeSpeed", "4.166666666666667",
        "--config:routing.teleportedModeParameters[mode=bicycle].beelineDistanceFactor", "1.3",
        "--config:eqasim.crossingPenalty", "0.0",
        "--config:replanning.strategysettings[strategyName=DiscreteModeChoice].weight", "0.05",
        "--config:eqasim:termination.horizon", "10",
        "--config:eqasim:termination.smoothing", "20",
        "--config:eqasim:termination.threshold", "0.001",
        "--config:eqasim:termination.minimumIterations", "0",
        "--config:replanning.strategysettings[strategyName=KeepLastSelected].weight", "0.95"]


def test_the_base_configuration_uses_the_file_and_one_money_coefficient():
    base = yaml.safe_load((M.REPOSITORY / "configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
    assert base[M.KEY_PATH] == PRODUCTION
    beta = base.get("parking_option_price_beta_u_per_eur", prepare.PARKING_DEFAULTS["parking_option_price_beta_u_per_eur"])
    M.require_parking_coefficient(M.load(PRODUCTION), beta)
    with pytest.raises(ValueError, match="set it to 0.310998"):
        M.require_parking_coefficient(M.load(PRODUCTION), 0.3)


@pytest.mark.parametrize("change,message", [
    (lambda d: d["mode_choice"].pop("pt.betaLineSwitch_u"), "mode_choice.pt.betaLineSwitch_u is missing"),
    (lambda d: d["mode_choice"].update(typo=d["mode_choice"]["walk.alpha_u"]), "mode_choice.typo is unknown"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].update(value="1.8"), "must be a finite number"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].update(value=float("nan")), "must be a finite number"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].update(value=True), "must be a finite number"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].update(unit="minutes"), "has the unit 'minutes'"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].update(status="guess"), "unknown status 'guess'"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].update(source="nowhere"), "'nowhere', which is not defined"),
    (lambda d: d["mode_choice"]["walk.alpha_u"].pop("source"), "needs exactly"),
    (lambda d: d["mode_choice"]["referenceHouseholdIncome_MU"].update(value=0), "must be above 0"),
    (lambda d: d["simulation"]["walk_speed_km_h"].update(value=100), "must lie in"),
    (lambda d: d["simulation"]["termination_horizon_iterations"].update(value=11), "must be even"),
    (lambda d: d["simulation"]["termination_minimum_iterations"].update(value=1.5), "must be a whole number"),
    (lambda d: d["sources"].update(paris=" "), "source paris has no text"),
    (lambda d: d.pop("sources"), "expected exactly the blocks"),
])
def test_a_faulty_file_is_refused_with_the_name_of_the_value(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        M.load(_variant(tmp_path, change))


def test_a_repeated_name_and_a_missing_file_are_refused(tmp_path):
    text = (M.REPOSITORY / PRODUCTION).read_text(encoding="utf-8")
    line = next(row for row in text.splitlines() if row.startswith("  walk.alpha_u"))
    (tmp_path / "twice.yml").write_text(text.replace(line, line + "\n" + line), encoding="utf-8")
    with pytest.raises(ValueError, match="repeated names"):
        M.load(str(tmp_path / "twice.yml"))
    with pytest.raises(FileNotFoundError, match=M.KEY_PATH):
        M.load("configs/no_such_file.yml")


def test_apply_writes_every_mode_parameter_beside_the_config_and_names_the_file(tmp_path):
    config = _config(tmp_path / "x_config.xml")
    parameters = M.load(PRODUCTION)
    target = M.apply(config, "x_", parameters)
    assert target == tmp_path / "x_mode_parameters.yml"
    assert yaml.safe_load(target.read_text(encoding="utf-8")) == parameters.mode_choice
    assert config_modules.read_param(config, "eqasim", "modeParametersPath") == "x_mode_parameters.yml"


@pytest.mark.parametrize("fault", [{"walk": "1.2"}, {"replanning": "0.1"}, {"keep": "0.9"}, {"threshold": "0.002"}])
def test_apply_stops_before_any_edit_when_a_value_did_not_arrive(tmp_path, fault):
    config = _config(tmp_path / "config.xml", **fault)
    before = config.read_bytes()
    with pytest.raises(RuntimeError, match="does not hold the values"):
        M.apply(config, "x_", M.load(PRODUCTION))
    assert config.read_bytes() == before
    assert not (tmp_path / "x_mode_parameters.yml").exists()


def test_the_speed_model_of_berlin_and_the_crossing_penalty_exclude_each_other(tmp_path):
    sumo = {"road_network_builder": "sumo", "sumo_network_params": "berlin", M.KEY_PATH: None}  # None: 4.2 s
    with pytest.raises(ValueError, match="crossing_penalty_s to 0"):
        prepare.configure(RecordingContext(dict(sumo)))  # as the pipeline calls it
    for other in ({"sumo_network_params": "native"}, {"road_network_builder": "pt2matsim"}):
        prepare.configure(RecordingContext({**sumo, **other}))
        with pytest.raises(ValueError, match="crossing_penalty_s above 0"):
            prepare.configure(RecordingContext({**sumo, **other, M.KEY_PATH: PRODUCTION}))
    prepare.configure(RecordingContext({**sumo, M.KEY_PATH: PRODUCTION}))


def test_production_counts_the_delay_at_junctions_once(tmp_path):
    base = yaml.safe_load((M.REPOSITORY / "configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
    assert base["road_network_builder"] == "sumo" and M.crossing_penalty_s(base[M.KEY_PATH]) == 0.0
    sumo_config.configure_one_junction_delay(_Context(tmp_path, base), 0.0)


def test_the_crossing_penalty_comes_from_the_file_or_as_the_jar_has_it():
    assert M.crossing_penalty_s("configs/model_parameters.yml") == M.load("configs/model_parameters.yml").simulation[
        "crossing_penalty_s"]
    assert M.crossing_penalty_s(None) == 4.2


@pytest.mark.parametrize("name", list(M.JAR_SUPPORT))
def test_an_older_jar_is_refused_although_the_file_holds_its_values(tmp_path, name):
    M.require_support_in_jar(_jar(tmp_path / "new.jar"))
    with pytest.raises(RuntimeError, match=name):
        M.require_support_in_jar(_jar(tmp_path / "old.jar", {**M.JAR_SUPPORT, name: b"older"}))
    with pytest.raises(RuntimeError, match=name):
        M.require_support_in_jar(_jar(tmp_path / "other.jar", {k: v for k, v in M.JAR_SUPPORT.items() if k != name}))


class _Context:
    def __init__(self, directory, values):
        self._directory, self._values = directory, values

    def config(self, key, default=None, **kwargs):
        return self._values.get(key, default)

    def path(self, name=None):
        return str(self._directory)

    def stage(self, name, **kwargs):
        return "eqasim.jar"


def test_configure_checks_the_file_only_when_one_is_named(tmp_path):
    assert M.configure(_Context(tmp_path, {})) is None
    assert M.configure(_Context(tmp_path, {M.KEY_PATH: PRODUCTION})).path == M.REPOSITORY / PRODUCTION
    with pytest.raises(ValueError, match="does not reach"):
        M.configure(_Context(tmp_path, {M.KEY_PATH: PRODUCTION, "mode_choice": True}))
    with pytest.raises(ValueError, match=M.KEY_PATH):
        M.configure(_Context(tmp_path, {M.KEY_PATH: True}))


@pytest.mark.parametrize("enabled", [True, False])
def test_the_values_reach_the_config_step_and_the_initial_mode_choice(tmp_path, monkeypatch, enabled):
    config = _config(tmp_path / "config.xml")
    before = config.read_bytes()
    _jar(tmp_path / "eqasim.jar", M.JAR_SUPPORT if enabled else {})  # without a file the jar is not checked
    seen = {}

    def delegate(context, **options):
        seen["options"] = options
        return "config.xml"

    def initial(context, name, excluded, reach):
        seen["file"] = config_modules.read_param(config, "eqasim", "modeParametersPath")
        seen["exists"] = (tmp_path / "x_mode_parameters.yml").is_file()
        return {}

    monkeypatch.setattr(prepare.delegate, "execute", delegate)
    monkeypatch.setattr(prepare, "_attach_vrb_tariff_zones", lambda context: None)
    monkeypatch.setattr(prepare, "_summarise_final_schedule", lambda context: {})
    monkeypatch.setattr(prepare, "_write_vrb_fare_inputs", lambda context, result, summary: None)
    monkeypatch.setattr(I, "run", initial)
    monkeypatch.setattr(R, "require_border_vehicle_constraint", lambda jar_path: None)
    monkeypatch.setattr(prepare.road_dynamics, "apply", lambda *args: None)  # tested in test_road_dynamics.py
    values = {**prepare_reach_defaults(), prepare.VRB_FARES_KEY: True, C.KEY_ENABLED: False, I.KEY_ENABLED: True,
              "braunschweig.frozen_pt_walk_lift.enabled": False, "output_prefix": "x_",
              M.KEY_PATH: PRODUCTION if enabled else None}

    assert prepare.execute(_Context(tmp_path, values)) == "config.xml"
    if enabled:
        assert seen == {"options": {"adapt_config_arguments": M.adapt_arguments(M.load(PRODUCTION))},
                        "file": "x_mode_parameters.yml", "exists": True}
    else:
        assert seen == {"options": {}, "file": "null", "exists": False}
        assert config.read_bytes() == before


def test_an_older_jar_stops_the_stage_before_the_long_preparation(tmp_path, monkeypatch):
    _jar(tmp_path / "eqasim.jar", {name: b"older" for name in M.JAR_SUPPORT})
    monkeypatch.setattr(prepare.delegate, "execute", lambda context, **options: pytest.fail("the preparation started"))
    with pytest.raises(RuntimeError, match="older than ADR-0318"):
        prepare.execute(_Context(tmp_path, {**prepare_reach_defaults(), M.KEY_PATH: PRODUCTION}))


def test_the_archive_gets_the_file_that_the_config_names(tmp_path):
    source, target = tmp_path / "stage", tmp_path / "archive"
    source.mkdir()
    target.mkdir()
    config = _config(source / "x_config.xml")
    with pytest.raises(ValueError, match="names no mode parameter file"):
        output.copy_mode_parameters(config, target)
    M.apply(config, "x_", M.load(PRODUCTION))
    output.copy_mode_parameters(config, target)
    assert [path.name for path in target.iterdir()] == ["x_mode_parameters.yml"]


def test_a_changed_value_writes_the_scenario_again(tmp_path):
    path = tmp_path / "copy.yml"
    shutil.copy(M.REPOSITORY / PRODUCTION, path)
    values = {M.KEY_PATH: str(path), "data_path": str(tmp_path), prepare.delegate.LARGE_FACILITY_ACCESS_LOTS_KEY: "none.csv"}
    context = _Context(tmp_path, values)
    before = prepare.validate(context)
    path.write_text(path.read_text(encoding="utf-8").replace("value: 1.8", "value: 1.7"), encoding="utf-8")
    assert prepare.validate(context) != before
    values[M.KEY_PATH] = None
    assert M.KEY_PATH not in prepare.validate(context)["files"]


def test_the_road_replay_takes_the_file_from_the_archive(tmp_path):
    from scripts import osm_road_replay_prepare as replay

    archive = tmp_path / "archive"
    (archive / "matsim_output").mkdir(parents=True)
    values = {("eqasim", "sampleSize"): "1.0", ("eqasim", "modeParametersPath"): "null", ("global", "randomSeed"): "1234",
              ("global", "numberOfThreads"): "4", ("qsim", "numberOfThreads"): "2", ("qsim", "removeStuckVehicles"): "false",
              ("qsim", "stuckTime"): "10.0", ("qsim", "useLanes"): "false", ("qsim", "endTime"): "30:00:00",
              ("qsim", "notifyAboutStuckVehicles"): "false", ("network", "timeVariantNetwork"): "false",
              ("controller", "firstIteration"): "0", ("controller", "lastIteration"): "57",
              ("controller", "outputDirectory"): "out"}
    for key, name in replay.FILES.items():
        values[key] = name
        (archive / "matsim_output" / name).write_bytes(b"x")
    context = _Context(tmp_path, {"osm_replay_archive": str(archive), "osm_replay_arm": "control",
                                  "matsim_last_iteration": 0, "matsim_threads": 4, "matsim_qsim_threads": 2})

    def bind(named):
        values["eqasim", "modeParametersPath"] = named
        root = ET.Element("config")
        for group in sorted({group for group, _ in values}):
            module = ET.SubElement(root, "module", name=group)
            for (owner, key), value in values.items():
                if owner == group:
                    ET.SubElement(module, "param", name=key, value=value)
        ET.ElementTree(root).write(archive / "matsim_output" / "output_config.xml")
        config, sources = replay.bind(context)
        return replay.parameter(config, "eqasim", "modeParametersPath").get("value"), sources

    value, sources = bind("null")
    assert value == "null" and "eqasim.modeParametersPath" not in sources
    (archive / "x_mode_parameters.yml").write_text("walk.alpha_u: 1.8", encoding="utf-8")
    value, sources = bind("x_mode_parameters.yml")
    assert value == str((archive / "x_mode_parameters.yml").resolve())
    assert sources["eqasim.modeParametersPath"] == archive.resolve() / "x_mode_parameters.yml"
