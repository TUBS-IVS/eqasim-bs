"""End-to-end integration test for the German fleet stage (Task F7).

Exercises the flag-gated household vehicles stage on a tiny synthetic scenario:

  * the synpp stage ``braunschweig.synthesis.vehicles.cars.household`` ``configure``
    declares its dependencies and ``execute`` runs to completion via a stub context;
  * the produced ``(df_vehicle_types, df_vehicles)`` are valid -- distinct HBEFA
    types, every vehicle references a real type, the per-vehicle KBA spec columns
    are present, and the vehicle count per household equals ``number_of_cars``;
  * the frames write to a real MATSim ``vehicles.xml.gz`` with valid HBEFA engine
    attributes per type (the full stage -> sample_fleet -> writer path);
  * ``fleet_model_enabled:false`` reproduces the legacy one-car-per-person fleet
    (OFF-equivalence), as does ``vehicles_method:"default"`` (the upstream stage).
"""

from __future__ import annotations

import gzip
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "eqasim-data" / "data"
sys.path.insert(0, str(REPO))

import matsim.scenario.vehicles as writer  # noqa: E402
from braunschweig.data.kba import fleet_tables as ft  # noqa: E402
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs  # noqa: E402
from braunschweig.synthesis.vehicles import hbefa  # noqa: E402
from braunschweig.synthesis.vehicles.cars import household as hh  # noqa: E402

DATA_PATH = str(DATA)

# The hsn/tsn attach path reads the local-only (gitignored) HSN/TSN lookup;
# on a machine without the raw data drop those tests SKIP (they run on the
# data-carrying machines), everything else runs with the attach OFF.
_needs_hsn_tsn_lookup = pytest.mark.skipif(
    not (DATA / "braunschweig" / "kba" / "hsn_tsn_lookup.csv").exists(),
    reason="local-only raw data absent: braunschweig/kba/hsn_tsn_lookup.csv",
)
MATSIM_NS = "{http://www.matsim.org/files/dtd}"


# --------------------------------------------------------------------------- #
# synpp context stub (config + stage), plus the writer's path()/progress().
# --------------------------------------------------------------------------- #
class _Progress:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def update(self):
        pass


class _StubContext:
    def __init__(self, config, stages, path=None):
        self._config = config
        self._stages = stages
        self._path = str(path) if path is not None else None
        self.requested_configs = []
        self.requested_stages = []

    def config(self, key, default=...):
        self.requested_configs.append(key)
        if key in self._config:
            return self._config[key]
        if default is not ...:
            return default
        raise KeyError(f"missing config key: {key}")

    def stage(self, name, **kwargs):
        self.requested_stages.append(name)
        if name not in self._stages:
            raise KeyError(f"missing stage: {name}")
        return self._stages[name]

    def path(self):
        return self._path

    def progress(self, total=None, label=None):
        return _Progress()


# --------------------------------------------------------------------------- #
# Tiny synthetic scenario: a handful of households in two ZGB Kreise.
# --------------------------------------------------------------------------- #
def _persons():
    return pd.DataFrame.from_records([
        {"household_id": 1, "person_id": 101, "age": 45, "has_license": True,
         "number_of_cars": 2, "economic_status": "high"},
        {"household_id": 1, "person_id": 102, "age": 43, "has_license": True,
         "number_of_cars": 2, "economic_status": "high"},
        {"household_id": 2, "person_id": 201, "age": 30, "has_license": True,
         "number_of_cars": 0, "economic_status": "low"},
        {"household_id": 3, "person_id": 301, "age": 50, "has_license": True,
         "number_of_cars": 1, "economic_status": "very_high"},
        {"household_id": 4, "person_id": 401, "age": 38, "has_license": True,
         "number_of_cars": 1, "economic_status": "medium"},
    ])


def _homes():
    return pd.DataFrame.from_records([
        {"household_id": 1, "commune_id": "031010000000"},
        {"household_id": 2, "commune_id": "031020000000"},
        {"household_id": 3, "commune_id": "031530000000"},
        {"household_id": 4, "commune_id": "031010000000"},
    ])


def _regiostar():
    return pd.DataFrame.from_records([
        {"commune_id": "03101000", "name": "Braunschweig, Stadt", "regiostar7": 72},
        {"commune_id": "03102000", "name": "Salzgitter", "regiostar7": 73},
        {"commune_id": "03153000", "name": "Goslar", "regiostar7": 76},
    ])


def _home_locations():
    """Per-household home locations with geometry (EPSG:25832).

    ``configure()`` declares ``synthesis.population.spatial.home.locations``
    unconditionally (T9b: it enters the synpp cache key), so the stub context has
    to resolve it even for the Gemeinde-only calibration mode that never reads
    it at runtime. Coordinates are inside the ZGB bbox; the exact positions are
    irrelevant here -- the grid join itself is covered by
    ``tests/test_fleet_grid_tilt_wiring.py``.
    """
    geopandas = pytest.importorskip("geopandas")
    from shapely.geometry import Point

    homes = _homes()
    return geopandas.GeoDataFrame(
        homes,
        geometry=[Point(605000.0 + 100.0 * i, 5790000.0 + 100.0 * i)
                  for i in range(len(homes))],
        crs="EPSG:25832",
    )


def _stub(config_overrides=None, path=None):
    # Mimics the synpp context AFTER configure(): every config key the stage
    # registers (with its default) is resolvable by key alone in execute(), per
    # tests/test_execute_context_config_contract.py.
    config = {
        "data_path": DATA_PATH,
        "random_seed": 42,
        "hbefa_segment_size_map": None,
        "fleet_model_enabled": True,
        "fleet_model_brands": True,
        "fleet_hsn_tsn_attributes": True,
        # fleet_consistency_v2 (PR #12), fleet_age_income_coupling (PR #13) and
        # fleet_ev_income_tilt (Task B2) are read without a default in execute()
        # (configure() registers their defaults); the stub context does not carry
        # configure-time defaults, so the test must provide them.
        "fleet_consistency_v2": True,
        "fleet_age_income_coupling": True,
        "fleet_ev_income_tilt": True,
        # Task B4/B5 (euro6 substage) is likewise read without a default in
        # execute(); every single-argument context.config() key of execute() must
        # be present here (see tests/test_execute_context_config_contract.py).
        "fleet_euro6_substage": True,
        # Issue #315 (wohnmobile holder-age tilt) is likewise read without a
        # default in execute(); every single-argument context.config() key of
        # execute() must be present here (see
        # tests/test_execute_context_config_contract.py).
        "fleet_wohnmobile_age_tilt": True,
        "fleet_holder_enabled": True,
        "fleet_area_age_enabled": True,
        "fleet_variant_age_power_enabled": True,
        "fleet_model_age_matching_enabled": True,
        "fleet_adac_catalogue_enabled": True,
        "fleet_kba_emissions_enabled": True,
        "fleet_euro_cross_age_enabled": True,
        "fleet_euro_variant_exchange_enabled": True,
        "fleet_joint_age_power_euro_enabled": True,
        "fleet_hbefa_detail_enabled": True,
        "fleet_power_age_margins_enabled": True,
        "fleet_power_conditioning_enabled": True,
        "fleet_home_parking_charging_enabled": True,
        "fleet_regional_parking_charging_enabled": True,
        "fleet_regional_power_enabled": True,
        "fleet_strict_engine_matching_enabled": True,
        "fleet_kba_bev_only_enabled": True,
        "fleet_household_margins_enabled": True,
        "fleet_powertrain_first_enabled": True,
        "fleet_district_shares_after_place_factors_enabled": True,
        "fleet_grid_tilt_skips_company_fleet_cities_enabled": True,
        "fleet_euro_by_registration_year_enabled": True,
        "fleet_registered_proportions_enabled": True,
        "fleet_registered_proportions_max_ratio": 5,
        # The holder before the car has a test file of its own (test_fleet_holder_first_stage.py).
        "fleet_holder_first_enabled": False,
        "fleet_site_marques_enabled": False,
        "fleet_site_marque_share": 1.0,
        # So has the exchange of finished cars (test_fleet_car_matching_stage.py).
        "fleet_car_matching_enabled": False,
        "fleet_car_matching_rounds": 40,
        "fleet_district_parking_enabled": True,
        "fleet_socket_location_unknown_enabled": True,
        # Issue #317 (per-Gemeinde BEV:PHEV composition tilt) is likewise read
        # without a default in execute(). tests/test_execute_context_config_contract.py
        # ::test_every_fleet_stage_stub_covers_every_execute_config_key now derives this
        # requirement from the source, so a future key cannot be forgotten here again.
        "fleet_gemeinde_bev_composition_tilt": True,
        "fleet_electric_calibration": "kreis_mix_gemeinde_bev_tilt",
        "kba_fleet_paths": None,
    }
    config.update(config_overrides or {})
    stages = {
        "synthesis.population.enriched": _persons(),
        "synthesis.population.sampled": _persons().assign(
            building_type_3class=["ein_zweifamilienhaus", "ein_zweifamilienhaus",
                                  None, "mehrfamilienhaus", "sonstiges"]),
        "synthesis.population.spatial.home.zones": _homes(),
        "braunschweig.data.bbsr.regiostar": _regiostar(),
        "synthesis.population.spatial.home.locations": _home_locations(),
    }
    return _StubContext(config, stages, path=path)


# --------------------------------------------------------------------------- #
# 1. The stage configure + execute resolve end-to-end (ON / default).
# --------------------------------------------------------------------------- #
def _fresh_copies(frames):
    """Per-test copies, so no test can see another test's in-place edits."""
    return tuple(frame.copy() for frame in frames)


# One execute() per configuration: the stage run is dominated by loading the fleet
# tables (the scenario has five persons), and the tests below only read its output.
@pytest.fixture(scope="module")
def _default_run(tmp_path_factory):
    # This lookup includes the KBA fuel correction. The shared uncorrected
    # catalogue fixture would give a different set of eligible engines.
    path = tmp_path_factory.mktemp("household")
    frames = hh.execute(_stub(path=path))
    return frames, json.loads((path / "household_report.json").read_text(encoding="utf-8"))


@pytest.fixture
def default_run(_default_run):
    return _fresh_copies(_default_run[0])


@pytest.fixture(scope="module")
def _fleet_model_disabled_run():
    return hh.execute(_stub(config_overrides={"fleet_model_enabled": False}))


@pytest.fixture
def fleet_model_disabled_run(_fleet_model_disabled_run):
    return _fresh_copies(_fleet_model_disabled_run)


@pytest.fixture(scope="module")
def _hsn_tsn_off_run(tmp_path_factory):
    path = tmp_path_factory.mktemp("no_engines")
    frames = hh.execute(_stub({"fleet_hsn_tsn_attributes": False}, path=path))
    return frames, json.loads((path / "household_report.json").read_text(encoding="utf-8"))


@pytest.fixture
def hsn_tsn_off_run(_hsn_tsn_off_run):
    return _fresh_copies(_hsn_tsn_off_run[0])


def test_stage_configure_declares_dependencies():
    ctx = _stub()
    hh.configure(ctx)
    assert "synthesis.population.enriched" in ctx.requested_stages
    assert "synthesis.population.spatial.home.zones" in ctx.requested_stages
    assert "braunschweig.data.bbsr.regiostar" in ctx.requested_stages
    # T9b: declared unconditionally so the grid-tilt input is part of the cache key.
    assert "synthesis.population.spatial.home.locations" in ctx.requested_stages
    assert "data_path" in ctx.requested_configs
    assert "random_seed" in ctx.requested_configs
    assert "fleet_regional_power_enabled" in ctx.requested_configs
    assert "fleet_variant_age_power_enabled" in ctx.requested_configs
    assert "fleet_model_age_matching_enabled" in ctx.requested_configs
    assert "fleet_adac_catalogue_enabled" in ctx.requested_configs
    assert "fleet_kba_emissions_enabled" in ctx.requested_configs
    assert "fleet_euro_cross_age_enabled" in ctx.requested_configs
    assert "fleet_euro_variant_exchange_enabled" in ctx.requested_configs
    assert "fleet_joint_age_power_euro_enabled" in ctx.requested_configs
    assert "fleet_hbefa_detail_enabled" in ctx.requested_configs
    assert "fleet_power_age_margins_enabled" in ctx.requested_configs
    assert "fleet_strict_engine_matching_enabled" in ctx.requested_configs
    assert "fleet_kba_bev_only_enabled" in ctx.requested_configs
    assert "fleet_district_parking_enabled" in ctx.requested_configs
    assert "fleet_socket_location_unknown_enabled" in ctx.requested_configs
    assert "synthesis.population.sampled" in ctx.requested_stages


@pytest.fixture
def _synthetic_b29_fleet(monkeypatch):
    """Replace draws and catalogue I/O while keeping B29 and type building real."""
    segment = "kompaktklasse"
    labels = ["euro5", "euro6ab", "euro5", "euro6ab"]
    powers = [80, 81, 82, 83]
    tsns = ["AAA", "AAB", "AAC", "AAD"]
    keys = list(zip(["0001"] * 4, tsns, powers))
    years = [2014, 2015, 2013, 2013]
    targets = hh.variant_power.VariantTargets(
        shares={},
        fuel_codes=dict.fromkeys(keys, "0001"),
        periods={key: hh.variant_power.Period(1, year, year, "engine")
                 for key, year in zip(keys, years)},
    )
    codes = {key: {"0001": (code,)} for key, code in
             zip(keys, ["36W0", "35J0", "36W0", "36W0"])}
    # Neither remaining car can keep its current label with a different
    # variant. One needs a later 6ab key and the other must take its Euro 5.
    # A listing inside a proxy interval is reported only by power_source.
    # Taking AAG directly would lose this independent offering evidence.
    targets.periods[keys[2]] = hh.variant_power.Period(1, 2013, 2013, "assignment")
    targets.adac_years.update({keys[2]: {2013}, ("0001", "AAE", 82): {2014}})
    extra = [("AAE", 82, 2014, "36W0", "assignment"), ("AAF", 83, 2013, "35J0", "engine"),
             ("AAG", 82, 2013, "35J0", "assignment"), ("AAH", 84, 2013, "35J0", "engine")]
    for tsn, kw, year, code, source in extra:
        key = ("0001", tsn, kw)
        targets.periods[key] = hh.variant_power.Period(1, year, year, source)
        codes[key] = {"0001": (code,)}
    pool = hh.hsn_tsn.VariantPool(
        np.array(powers + [82, 83, 82, 84]), np.arange(100, 108), np.arange(1300, 1308, dtype=float),
        "Benzin", np.repeat("0001", 8), np.array(tsns + [row[0] for row in extra]))

    def sample_fleet(cars, *_args, **_kwargs):
        types = pd.DataFrame([hbefa.vehicle_type_for("petrol", label, segment).as_record()
                              for label in labels], index=cars.index)
        cars = cars.assign(
            kreis_ags5=["03101", "03101", "03153", "03153"], economic_status="high",
            segment=segment, powertrain="petrol", age=[12, 7, 12, 12],
            age_band=["10_to_14", "5_to_9", "10_to_14", "10_to_14"],
            euro_class=["euro5", "euro6", "euro5", "euro6"],
            euro6_substage=["not_applicable", "euro6ab", "not_applicable", "euro6ab"],
        )
        cars[hh.age_assignment.TYPE] = types[hh.age_assignment.TYPE]
        return cars, types.drop_duplicates("type_id")

    def attach_hsn_tsn(cars, **_kwargs):
        return cars.assign(hsn="0001", tsn=tsns, engine_power_kw=powers,
                           engine_power_ps=pool.power_ps[:4], displacement_ccm=pool.displacement[:4],
                           brand="VW", model="GOLF",
                           power_source=["mid_drive_age_" + targets.period_source(key, band)
                                         for key, band in zip(keys, cars.age_band)],
                           hsn_tsn_match_tier="exact", fuel_detail="Benzin")

    monkeypatch.setattr(hh.fleet, "sample_fleet", sample_fleet)
    monkeypatch.setattr(hh.power.PowerTargets, "from_data_path", lambda *a, **k: None)
    monkeypatch.setattr(hh.variant_power.VariantTargets, "read", lambda *a, **k: targets)
    monkeypatch.setattr(hh.vehicle_emissions, "read", lambda *a, **k: codes)
    type_codes = {keys[0][:2]: hh.vehicle_type_codes.TypeCode(2010, 1300)}
    monkeypatch.setattr(hh.vehicle_type_codes, "read", lambda *a, **k: type_codes)
    monkeypatch.setattr(hh.hsn_tsn.HsnTsnLookup, "from_data_path",
                        lambda *a, **k: SimpleNamespace(original_fuels={}, _strict_pool=lambda *args: (pool, "exact")))
    monkeypatch.setattr(hh.model_age, "match_models", lambda cars, *a, **kw: cars)
    monkeypatch.setattr(hh.hsn_tsn, "attach_hsn_tsn", attach_hsn_tsn)
    monkeypatch.setattr(hh.power, "attach_plug_in_power", lambda cars, *a, **k: cars)
    return {
        "fleet_holder_enabled": False,
        "fleet_area_age_enabled": False,
        "fleet_home_parking_charging_enabled": False,
        "fleet_adac_catalogue_enabled": False,
        # Every type has one registered car here, so with the limit all of them would be too rare to move to.
        "fleet_registered_proportions_enabled": False,
        "fleet_euro_by_registration_year_enabled": False,
    }


def test_stage_reports_dated_cross_age_exchange(tmp_path, _synthetic_b29_fleet):
    off_path = tmp_path / "off"
    off_path.mkdir()
    off = _stub({**_synthetic_b29_fleet, "fleet_euro_cross_age_enabled": False}, path=off_path)
    on = _stub({**_synthetic_b29_fleet, "fleet_euro_variant_exchange_enabled": False}, path=tmp_path)
    _, off_vehicles = hh.execute(off)
    on_types, on_vehicles = hh.execute(on)
    first_pass = {
        "cars": 4, "supported": 1, "frozen": 0, "conflicts": 3,
        "moved": 0, "rejected_stocks": 0, "unresolved": 3,
    }
    # Model and engine draws are stubbed. Only the real Euro step and the types added to the catalogue have counts.
    report = json.loads((off_path / "household_report.json").read_text(encoding="utf-8"))
    additions = report.pop("type_catalogue")
    assert report == {"cars": 4, "model_age": {}, "engines": {}, "euro_first_pass": first_pass}

    baseline = off_vehicles.loc[off_vehicles.type_id.ne("default_car")]
    result = on_vehicles.loc[on_vehicles.type_id.ne("default_car")]
    assert baseline.kba_emission_status.tolist() == ["conflict", "conflict", "conflict", "unique_code"]
    assert result.kba_emission_status.tolist() == ["unique_code", "unique_code", "conflict", "unique_code"]
    assert result.euro.tolist() == ["euro6", "euro5", "euro5", "euro6"]
    fixed = ["vehicle_id", "household_id", "age", "engine_power_kw", "kba_emission_groups", "euro_before_kba"]
    pd.testing.assert_frame_equal(baseline[fixed], result[fixed])
    assert set(on_vehicles.type_id) == set(on_types.type_id)
    assert json.loads((tmp_path / "household_report.json").read_text(encoding="utf-8")) == {
        "model_age": {}, "engines": {}, "euro_first_pass": first_pass, "type_catalogue": additions,
        "cars": 4, "covered": 4, "credited": 1, "credited_only": 1,
        "conflicts_before": 3, "conflicts_after": 1, "blocked": 1, "moved": 2,
        "frozen_generic_euro6": 0,
        "changes": [
            {"age_band": "10_to_14", "powertrain": "petrol", "from_group": "euro5",
             "to_group": "euro6ab", "cars": 1},
            {"age_band": "5_to_9", "powertrain": "petrol", "from_group": "euro6ab",
             "to_group": "euro5", "cars": 1},
        ],
    }

    output = tmp_path / "vehicles.xml.gz"
    writer.write_vehicles(str(output), on_types, on_vehicles, on)
    with gzip.open(output, "rb") as handle:
        root = ET.parse(handle).getroot()
    types = {row.get("id"): row.get("type") for row in root.findall(f"{MATSIM_NS}vehicle")}
    assert types == dict(zip(on_vehicles.vehicle_id, on_vehicles.type_id))


def test_hbefa_targets_follow_final_b29_without_changing_the_archive(tmp_path, _synthetic_b29_fleet):
    config = {**_synthetic_b29_fleet, "fleet_euro_variant_exchange_enabled": False}
    old_types, old = hh.execute(_stub({**config, "fleet_hbefa_detail_enabled": False}, path=tmp_path))
    types, cars = hh.execute(_stub(config, path=tmp_path))
    assert "hbefa_target_emission" not in old
    pd.testing.assert_frame_equal(cars[old.columns], old)
    pd.testing.assert_frame_equal(types, old_types)
    refined = cars.hbefa_target_emission.eq("PC petrol Euro-6ab only")
    assert refined.sum() == 2
    assert cars.loc[refined, "hbefa_emission"].eq("PC petrol Euro-6ab").all()
    assert cars.loc[cars.type_id.eq("default_car"), "hbefa_target_tech"].eq("").all()

    def xml_bytes(name, inventory, frame):
        output = tmp_path / f"{name}.xml.gz"
        writer.write_vehicles(str(output), inventory, frame, _stub(config, path=tmp_path))
        with gzip.open(output, "rb") as handle:
            return handle.read()

    assert xml_bytes("off", old_types, old) == xml_bytes("on", types, cars)


@pytest.mark.parametrize("field", ["power_ps", "displacement"])
def test_joint_exchange_rejects_incomplete_candidate(tmp_path, _synthetic_b29_fleet, field):
    lookup = hh.hsn_tsn.HsnTsnLookup.from_data_path(DATA_PATH)
    pool, _ = lookup._strict_pool("VW", "GOLF", "petrol", ["Benzin"], "kompaktklasse")
    getattr(pool, field)[4] = 0
    with pytest.raises(ValueError, match="Incomplete.*AAE"):
        hh.execute(_stub(_synthetic_b29_fleet, path=tmp_path))


def test_joint_exchange_reselects_both_dated_keys_at_fixed_power(tmp_path, _synthetic_b29_fleet):
    pool, _ = hh.hsn_tsn.HsnTsnLookup.from_data_path(DATA_PATH)._strict_pool()
    pool.displacement[4] = np.nan  # unknown, like that of the types from the lists of the KBA
    baseline = _stub({**_synthetic_b29_fleet, "fleet_euro_variant_exchange_enabled": False}, path=tmp_path)
    old_types, old = hh.execute(baseline)
    types, new = hh.execute(_stub(_synthetic_b29_fleet, path=tmp_path))
    pd.testing.assert_frame_equal(types, old_types)
    real = new[new.type_id.ne("default_car")]
    assert real.kba_emission_status.tolist() == ["unique_code"] * 4
    assert real.tsn.tolist() == ["AAA", "AAB", "AAE", "AAF"]
    assert real.power_source.iloc[2] == "mid_drive_age_adac"
    np.testing.assert_array_equal(real.displacement_ccm, [1300, 1301, np.nan, 1305])
    assert real.engine_power_ps.tolist() == [100, 101, 104, 105]
    assert real.kba_emission_code.tolist() == ["36W0", "35J0", "36W0", "35J0"]
    for field in ("vehicle_id", "age_band", "engine_power_kw", "euro_before_kba"):
        pd.testing.assert_series_equal(new[field], old[field])
    assert sorted(new.type_id) == sorted(old.type_id)
    pd.testing.assert_frame_equal(new[new.type_id.eq("default_car")], old[old.type_id.eq("default_car")])
    report = json.loads((tmp_path / "household_report.json").read_text(encoding="utf-8"))
    assert report["variant_exchange"] == {
        "conflicts_before": 1, "conflicts_after": 0, "keys_changed": 2, "labels_changed": 2,
    }
    assert report["joint_age_power_euro"]["changed"] == 0
    off_types, off = hh.execute(_stub({**_synthetic_b29_fleet, "fleet_joint_age_power_euro_enabled": False},
                                       path=tmp_path))
    pd.testing.assert_frame_equal(off, new)
    pd.testing.assert_frame_equal(off_types, types)
    assert "joint_age_power_euro" not in json.loads((tmp_path / "household_report.json").read_text())


def test_only_the_new_order_adds_to_the_type_catalogue(tmp_path, monkeypatch, _synthetic_b29_fleet):
    """The engine step gets the types from the lists of the KBA, with their cars, ratings, years and displacements, and later
    steps their years."""
    types = ft.load_vehicle_types(DATA_PATH)
    hsn, tsn = types[["hsn", "tsn"]].iloc[0]
    hh.vehicle_emissions.read()[hsn, tsn, 88] = {"0002": ("36W0",)}
    added, build = [], hh.hsn_tsn.HsnTsnLookup.from_data_path
    monkeypatch.setattr(hh.hsn_tsn.HsnTsnLookup, "from_data_path",
                        lambda *a, **k: added.append(k["additions"]) or build(*a, **k))
    dated, evidence = [], hh.emission_evidence.Evidence
    monkeypatch.setattr(hh.emission_evidence, "Evidence", lambda codes, targets, **k: (
        dated.append((hsn, tsn, 88) in targets.periods) or evidence(codes, targets, **k)))
    for first in (True, False):
        ctx = _stub({**_synthetic_b29_fleet, "fleet_powertrain_first_enabled": first}, path=tmp_path)
        _, vehicles = hh.execute(ctx)
        report = json.loads((tmp_path / "household_report.json").read_text(encoding="utf-8"))
        assert ("type_catalogue" in report) is ("displacement_source" in vehicles) is first
        if first:
            assert report["type_catalogue"]["cars_by_displacement_source"] == {"catalogue": 4}
            assert report["type_catalogue"]["types_of_the_kba_lists"]["with_rating"] == 1
            assert report["type_catalogue"]["year_of_added_types"]["types"] == {"sv42": 0, "younger": 1}
    assert added[1] is None
    assert list(added[0].rated_types.tsn) == [tsn]
    assert (hsn, tsn, 88) in added[0].periods and added[0].converted_share.any()
    assert added[0].type_codes is hh.vehicle_type_codes.read()
    assert dated == [True, False]


def test_the_engine_step_gets_the_limit_and_the_fuels_of_types_without_a_code(tmp_path, monkeypatch, _synthetic_b29_fleet):
    received, evidence = [], hh.emission_evidence.Evidence
    added, build = [], hh.hsn_tsn.HsnTsnLookup.from_data_path
    monkeypatch.setattr(hh.hsn_tsn.HsnTsnLookup, "from_data_path",
                        lambda *a, **k: added.append(k.get("additions")) or build(*a, **k))
    monkeypatch.setattr(hh.emission_evidence, "Evidence", lambda codes, targets, **k: (
        received.append((targets.max_ratio, k["catalogue_fuels"])) or evidence(codes, targets, **k)))
    fuels = build(DATA_PATH).original_fuels
    on = {"fleet_registered_proportions_enabled": True, "fleet_registered_proportions_max_ratio": 3,
          "fleet_euro_by_registration_year_enabled": True}
    for config in (on, {}):
        hh.execute(_stub({**_synthetic_b29_fleet, **config}, path=tmp_path))
    assert received == [(3, fuels), (None, None)]
    # Only a fleet that keeps the cars without a segment gets their types.
    assert [additions.vehicle_types.segment.eq(ft.UNASSIGNED_SEGMENT).any() for additions in added] == [True, False]


@pytest.mark.parametrize("bypass, draw, engines", [
    ("fleet_consistency_v2", (None, True), [None]),  # the older draw knows no limit, so the engine step has none either
    ("fleet_strict_engine_matching_enabled", (3, False), []),  # the older engine step knows no types without a segment
])
def test_the_draw_and_the_engine_step_agree_on_the_limit(tmp_path, monkeypatch, _synthetic_b29_fleet, bypass, draw, engines):
    drawn, matched, sample = [], [], hh.fleet.sample_fleet
    monkeypatch.setattr(hh.fleet, "sample_fleet", lambda *a, **k: (
        drawn.append((k["max_ratio_to_registered"], k["keep_unassigned"])) or sample(*a, **k)))
    monkeypatch.setattr(hh.model_age, "match_models", lambda cars, targets, *a, **k: matched.append(targets.max_ratio) or cars)
    hh.execute(_stub({**_synthetic_b29_fleet, "fleet_registered_proportions_enabled": True,
                      "fleet_registered_proportions_max_ratio": 3, bypass: False}, path=tmp_path))
    assert (drawn, matched) == ([draw], engines)


@pytest.mark.parametrize("bypass", ["fleet_kba_emissions_enabled", "fleet_consistency_v2",
                                   "fleet_strict_engine_matching_enabled"])
def test_stage_cross_age_switch_requires_active_b29(tmp_path, _synthetic_b29_fleet, bypass):
    ctx = _stub({**_synthetic_b29_fleet, bypass: False}, path=tmp_path)
    _, vehicles = hh.execute(ctx)
    assert "kba_emission_status" not in vehicles
    report = json.loads((tmp_path / "household_report.json").read_text(encoding="utf-8"))
    assert report.keys() == {"fleet_strict_engine_matching_enabled": {"cars", "engines"},
                             "fleet_consistency_v2": {"cars", "engines", "model_age"},
                             "fleet_kba_emissions_enabled": {"cars", "engines", "model_age", "type_catalogue"}}[bypass]


def test_residential_context_follows_household_and_keeps_unknowns():
    # The sampled population carries the same housing signal used by home placement.
    # A two-car household must not multiply rows or inherit a neighbour's class.
    sampled = _stub().stage("synthesis.population.sampled")
    cars = pd.DataFrame({"household_id": [3, 1, 4, 1, 2]}, index=[4, 0, 3, 9, 8])
    context = hh._residential_context(cars, sampled)
    assert context.index.equals(cars.index)
    assert context.iloc[:4].tolist() == [
        "mehrfamilienhaus", "ein_zweifamilienhaus", "sonstiges", "ein_zweifamilienhaus"]
    assert pd.isna(context.iloc[-1])
    sampled.loc[1, "building_type_3class"] = "mehrfamilienhaus"
    with pytest.raises(ValueError, match="building_type_3class"):
        hh._residential_context(cars, sampled)


def test_survey_report_without_engines_counts_cars_and_homes_separately(_hsn_tsn_off_run):
    (_, vehicles), report = _hsn_tsn_off_run
    real = vehicles.loc[vehicles.type_id.ne("default_car")]
    assert report.keys() == {"cars", "holder", "area_age", "home_parking", "margins", "model_series", "ages"}
    assert report["cars"] == report["holder"]["n"] == report["area_age"]["cars"] == len(real)
    assert report["model_series"]["cars_with_a_series"] == len(real)
    assert sum(report["ages"][source] for source in (
        "own_survey_cell", "effect_over_all_segments", "without_registered_ages")) == len(real)
    assert sum(source["cars"] for source in report["margins"]["drive_type_by_source"].values()) == len(real)
    assert report["holder"]["sampled"] == real.holder_type.value_counts().reindex(
        hh.holder.HOLDERS, fill_value=0).to_dict()
    assert 0 <= report["area_age"]["age_changed"] <= len(real)
    levels = report["home_parking"]
    assert sum(levels["mid2023_residential_parking.csv"].values()) == len(real)
    assert sum(levels["mid2023_home_charging.csv"].values()) == real.household_id.nunique()


@_needs_hsn_tsn_lookup
def test_report_includes_engine_choices_before_euro_exchange(_default_run):
    (_, vehicles), report = _default_run
    cars = len(vehicles.loc[vehicles.type_id.ne("default_car")])
    assert report["model_age"]["cars"] == report["euro_first_pass"]["cars"] == cars
    engines = report["engines"]
    assert sum(engines["tiers"].values()) == sum(engines["power_sources"].values()) == cars
    assert {"variants", "euro_choices", "regional"} <= engines.keys()
    first = report["euro_first_pass"]
    assert first["frozen"] + first["supported"] + first["unresolved"] == cars
    assert report["conflicts_before"] <= first["unresolved"]  # Cross-age only covers petrol and diesel.


def test_enrichment_uses_one_charging_answer_per_home(hsn_tsn_off_run):
    _, vehicles = hsn_tsn_off_run
    real = vehicles.loc[vehicles.type_id.ne("default_car")]
    assert real.groupby("household_id").home_charging_access.nunique().eq(1).all()
    assert vehicles.loc[vehicles.type_id.eq("default_car"), "home_parking_type"].eq("").all()
    assert not set(vehicles) & {"building_type_3class", "car_slot", "ags8"}
    token = hh.validate(_stub({"fleet_hsn_tsn_attributes": False}))
    assert "mid2023_power.csv" not in token["fleet_inputs"]
    assert "plug_in_power_examples.csv" not in token["fleet_inputs"]
    assert "mid2023_home_charging.csv" in token["fleet_inputs"]
    assert "mid2023_regional_parking_charging.csv" in token["fleet_inputs"]
    assert "mid2023_regional_power.csv" not in token["fleet_inputs"]
    assert "mid2023_regional_district_cars.csv" in token["fleet_inputs"]
    region = hh.validate(_stub({"fleet_hsn_tsn_attributes": False, "fleet_district_parking_enabled": False}))
    assert region["fleet_inputs"].keys() == token["fleet_inputs"].keys() - {"mid2023_regional_district_cars.csv"}
    prior = hh.validate(_stub({"fleet_hsn_tsn_attributes": False, "fleet_regional_parking_charging_enabled": False}))
    assert "mid2023_regional_parking_charging.csv" not in prior["fleet_inputs"]
    assert "mid2023_regional_district_cars.csv" not in prior["fleet_inputs"]
    assert "mid2023_home_charging.csv" in prior["fleet_inputs"]


def test_fleet_tokens_normalize_only_versioned_tables(tmp_path):
    ctx = _stub({"data_path": str(tmp_path)})
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    tracked = {
        *hh.holder.HOLDER_FILES, hh.age_assignment.TABLE, hh.power.PLUG_IN_POWER_FILE,
        hh.power.PLUG_IN_SUPPLEMENT, hh.power.REGIONAL_POWER_FILE,
        *hh.residential_parking.PARKING_FILES, hh.residential_parking.REGIONAL_FILE,
        hh.residential_parking.DISTRICT_FILE, *ft.HOUSEHOLD_MARGIN_TABLES, *ft.DRAW_TABLES, *ft.REGISTERED_AGE_TABLES,
        hh.catalogue_additions.TABLE, hh.catalogue_additions.DISPLACEMENT_TABLE, ft.VEHICLE_TYPES_TABLE,
    }
    local = [derived / name for name in (
        hh.power.POWER_TARGETS_RELATIVE_PATH.name, hh.variant_power.MODEL_TABLE,
        hh.adac.TABLE, hh.vehicle_emissions.TABLE, hh.vehicle_type_codes.TABLE)]
    local.append(tmp_path / hh.hsn_tsn.HSN_TSN_RELATIVE_PATH)

    def tokens(content):
        for path in [derived / name for name in tracked] + local:
            path.write_bytes(content)
        return hh.validate(ctx)["fleet_inputs"]

    lf = tokens(b"one\ntwo\n")
    crlf = tokens(b"one\r\ntwo\r\n")
    assert {name for name in lf if lf[name] == crlf[name]} == tracked
    assert {name for name in lf if lf[name] != crlf[name]} == {p.name for p in local}
    changed = tokens(b"one\nthree\n")
    assert all(lf[name] != changed[name] for name in lf)
    # The former order does not read the additions to the type catalogue.
    former = hh.validate(_stub({"data_path": str(tmp_path), "fleet_powertrain_first_enabled": False}))["fleet_inputs"]
    assert former == {name: changed[name] for name in changed if name not in {
        hh.catalogue_additions.TABLE, hh.catalogue_additions.DISPLACEMENT_TABLE, ft.VEHICLE_TYPES_TABLE,
        hh.vehicle_type_codes.TABLE}}
    # The electric shares of the grid cells belong to the setting that reads them.
    (derived / ft.EV_GRID_TABLE).write_bytes(b"one\n")
    assert hh.validate(ctx)["fleet_inputs"] == changed
    grid = {"data_path": str(tmp_path), "fleet_electric_calibration": "kreis_mix_gemeinde_grid_bev_tilt"}
    assert hh.validate(_stub(grid))["fleet_inputs"].keys() - changed.keys() == {ft.EV_GRID_TABLE}


def test_enrichment_off_uses_no_extra_inputs(tmp_path):
    ctx = _stub({
        "fleet_holder_enabled": False,
        "fleet_area_age_enabled": False,
        "fleet_power_conditioning_enabled": False,
        "fleet_home_parking_charging_enabled": False,
        "fleet_hsn_tsn_attributes": False,
        "fleet_household_margins_enabled": False,
        "fleet_powertrain_first_enabled": False,
        "fleet_registered_proportions_enabled": False,
    }, path=tmp_path)
    hh.configure(ctx)
    assert "synthesis.population.sampled" not in ctx.requested_stages
    assert hh.validate(ctx)["fleet_inputs"].keys() - {"hsn_tsn_lookup.csv"} == {*ft.DRAW_TABLES, *ft.REGISTERED_MARGIN_TABLES}
    assert "fleet_inputs" not in hh.validate(_stub({"fleet_model_enabled": False}))
    _, vehicles = hh.execute(ctx)
    assert "holder_type" not in vehicles
    assert "building_type_3class" not in vehicles


@_needs_hsn_tsn_lookup
def test_stage_execute_produces_valid_fleet(default_run):
    # Runs with the production default (fleet_hsn_tsn_attributes=True) so the
    # all-features path is what gets tested; skips only where the local-only
    # hsn_tsn_lookup.csv is absent.
    df_vehicle_types, df_vehicles = default_run
    assert "mid2023_regional_power.csv" in hh.validate(_stub())["fleet_inputs"]
    active = hh.validate(_stub())["fleet_inputs"]
    assert {"fleet_model_age.json", "plug_in_power_supplement.csv"} <= active.keys()
    assert "adac_catalogue.json" in active
    assert {"fleet_emissions.json", "fleet_type_codes.json"} <= active.keys()
    assert hh.validate(_stub({"fleet_euro_cross_age_enabled": False}))["fleet_inputs"] == active
    disabled = hh.validate(_stub({"fleet_kba_emissions_enabled": False}))["fleet_inputs"]
    assert disabled.keys() == active.keys() - {"fleet_emissions.json", "fleet_type_codes.json"}
    prior = hh.validate(_stub({"fleet_adac_catalogue_enabled": False}))["fleet_inputs"]
    assert prior.keys() == active.keys() - {"adac_catalogue.json"}
    legacy = hh.validate(_stub({"fleet_model_age_matching_enabled": False}))["fleet_inputs"]
    assert "fleet_variant_power.json" in legacy
    assert "fleet_model_age.json" not in legacy and "plug_in_power_supplement.csv" not in legacy
    assert "adac_catalogue.json" not in legacy
    assert "fleet_emissions.json" not in legacy
    assert "fleet_variant_power.json" not in hh.validate(
        _stub({"fleet_variant_age_power_enabled": False}))["fleet_inputs"]
    engine_inputs = hh.validate(_stub({"fleet_power_conditioning_enabled": False}))["fleet_inputs"]
    assert "fleet_variant_power.json" not in engine_inputs
    assert {"plug_in_power_examples.csv", "hsn_tsn_lookup.csv"} <= engine_inputs.keys()
    assert "plug_in_power_examples.csv" not in hh.validate(
        _stub({"fleet_strict_engine_matching_enabled": False}))["fleet_inputs"]
    placeholders = df_vehicles.loc[df_vehicles.type_id.eq("default_car")]
    assert len(placeholders) and placeholders.peak_power_kw.isna().all()
    assert placeholders.peak_power_source.eq("").all()
    assert placeholders.kba_emission_status.eq("").all()
    assert df_vehicles.loc[df_vehicles.type_id.ne("default_car"), "kba_emission_status"].ne("").all()
    assert "mid2023_regional_power.csv" not in hh.validate(
        _stub({"fleet_regional_power_enabled": False}))["fleet_inputs"]

    # 4 typed household cars (2 + 0 + 1 + 1) PLUS 1 routing default_car for the carless
    # non-owner member (hh2 person 201) added by _add_default_cars_for_non_owners = 5.
    assert len(df_vehicles) == 5
    # Distinct HBEFA types, every vehicle references a real one.
    assert df_vehicle_types["type_id"].is_unique
    assert set(df_vehicles["type_id"]).issubset(set(df_vehicle_types["type_id"]))
    # Per-vehicle KBA spec columns are present.
    for col in ("segment", "powertrain", "euro_class", "brand", "model",
                "technology", "age", "euro", "critair"):
        assert col in df_vehicles.columns
    # HBEFA type records carry the four engine attributes.
    for col in ("hbefa_cat", "hbefa_tech", "hbefa_size", "hbefa_emission"):
        assert col in df_vehicle_types.columns


# --------------------------------------------------------------------------- #
# 2. The produced frames write a valid MATSim vehicles file (stage -> writer).
# --------------------------------------------------------------------------- #
@_needs_hsn_tsn_lookup
@pytest.mark.parametrize("household_margins, seed", [(False, 5), (True, 12)])
def test_legacy_consistency_path_skips_b29_even_with_electric_cars(tmp_path, household_margins, seed):
    # Each seed draws an electric car with the tables of its setting. Two stage runs per setting (a few seconds
    # each) are the comparison itself.
    config = {"fleet_consistency_v2": False, "random_seed": seed,
              "fleet_household_margins_enabled": household_margins}
    ctx = _stub(config, path=tmp_path)
    assert "fleet_emissions.json" not in hh.validate(ctx)["fleet_inputs"]
    expected = hh.execute(_stub({**config, "fleet_kba_emissions_enabled": False}, path=tmp_path))
    actual = hh.execute(ctx)
    assert actual[1].powertrain.eq("bev").any()
    for before, after in zip(expected, actual):
        pd.testing.assert_frame_equal(before, after)


@_needs_hsn_tsn_lookup
def test_disabled_substage_keeps_b29_at_headline_resolution(tmp_path):
    _, vehicles = hh.execute(_stub({"fleet_euro6_substage": False}, path=tmp_path))
    cars = vehicles.loc[vehicles.type_id.ne("default_car")]
    assert cars.euro6_substage.eq(ft.EURO6_SUBSTAGE_NOT_APPLICABLE).all()
    assert not cars.kba_emission_groups.str.contains("euro6[a-z]").any()


@_needs_hsn_tsn_lookup
def test_stage_output_writes_valid_matsim_vehicles(tmp_path, default_run):
    # Production default (hsn/tsn ON); skips only without the local lookup.
    df_vehicle_types, df_vehicles = default_run

    # Add the dummy passenger type the real vehicles stage concatenates so the
    # written type table is complete (mirrors synthesis.vehicles.vehicles).
    write_ctx = _StubContext({}, {}, path=tmp_path)
    writer.write_vehicles(str(Path(tmp_path) / "vehicles.xml.gz"),
                          df_vehicle_types, df_vehicles, write_ctx)

    out = Path(tmp_path) / "vehicles.xml.gz"
    with gzip.open(out, "rb") as handle:
        root = ET.fromstring(handle.read().decode("utf-8"))

    types = root.findall(f"{MATSIM_NS}vehicleType")
    type_ids = {t.get("id") for t in types}
    assert len(types) == len(type_ids) == df_vehicle_types["type_id"].nunique()
    # Every type has valid HBEFA engine attributes.
    for t in types:
        engine = t.find(f"{MATSIM_NS}engineInformation")
        attrs = {a.get("name"): a.text
                 for a in engine.find(f"{MATSIM_NS}attributes").findall(f"{MATSIM_NS}attribute")}
        assert attrs["HbefaVehicleCategory"] == "PASSENGER_CAR"
        assert attrs["HbefaTechnology"]
        if t.get("id").startswith("car_"):
            from braunschweig.emissions.vehicle_types import resolve_vehicle_type

            resolution = resolve_vehicle_type(t.get("id"), attrs)
            assert not resolution.excluded
            assert resolution.keys.emissions_concept == attrs["HbefaEmissionsConcept"]
        # "average" is the eqasim-base default_car type (routing placeholder for carless
        # non-owners); the typed German fleet uses small/medium/large.
        assert attrs["HbefaSizeClass"] in ("small", "medium", "large", "average")
        assert attrs["HbefaEmissionsConcept"]
    # Every written vehicle references a defined type.
    vehicles = root.findall(f"{MATSIM_NS}vehicle")
    assert len(vehicles) == len(df_vehicles)
    for v in vehicles:
        assert v.get("type") in type_ids
        values = {a.get("name"): a.text for a in v.findall(f"{MATSIM_NS}attributes/{MATSIM_NS}attribute")}
        if v.get("type") == "default_car":
            assert "holder_type" not in values
        else:
            assert values["holder_type"] in {"private", "company", "other"}
            assert values["holder_source_level"]
            assert values["home_parking_type"]
            assert values["home_charging_access"] in {"station", "socket", "none", "planned"}


# --------------------------------------------------------------------------- #
# 3. OFF-equivalence: fleet_model_enabled:false -> legacy one-car-per-person.
# --------------------------------------------------------------------------- #
def test_fleet_model_disabled_reproduces_legacy(fleet_model_disabled_run):
    df_vehicle_types, df_vehicles = fleet_model_disabled_run

    # Legacy: one car per person, single default_car type, four legacy attributes.
    assert len(df_vehicles) == len(_persons())
    assert list(df_vehicle_types["type_id"]) == ["default_car"]
    assert (df_vehicles["type_id"] == "default_car").all()
    assert set(df_vehicles["vehicle_id"]) == {
        f"{pid}:car" for pid in _persons()["person_id"]}
    # No German spec columns are emitted on the OFF path.
    for col in ("segment", "powertrain", "brand", "model"):
        assert col not in df_vehicles.columns


def test_fleet_model_disabled_writes_single_type(tmp_path, fleet_model_disabled_run):
    df_vehicle_types, df_vehicles = fleet_model_disabled_run
    write_ctx = _StubContext({}, {}, path=tmp_path)
    writer.write_vehicles(str(Path(tmp_path) / "vehicles.xml.gz"),
                          df_vehicle_types, df_vehicles, write_ctx)
    with gzip.open(Path(tmp_path) / "vehicles.xml.gz", "rb") as handle:
        root = ET.fromstring(handle.read().decode("utf-8"))
    types = root.findall(f"{MATSIM_NS}vehicleType")
    assert [t.get("id") for t in types] == ["default_car"]


# --------------------------------------------------------------------------- #
# 4. fleet_model_brands:false drops the brand/model attributes (additive).
# --------------------------------------------------------------------------- #
def test_fleet_model_brands_disabled_drops_brand_model(tmp_path):
    ctx = _stub(config_overrides={"fleet_model_brands": False}, path=tmp_path)
    _, df_vehicles = hh.execute(ctx)
    # Brand/model columns are still present (schema-stable) but empty.
    assert (df_vehicles["brand"] == "").all()
    assert (df_vehicles["model"] == "").all()
    # The emissions-relevant chain is unaffected.
    assert df_vehicles["powertrain"].notna().all()
    assert df_vehicles["type_id"].notna().all()


# --------------------------------------------------------------------------- #
# 5. HSN/TSN engine attributes: ON adds the six engine columns, OFF omits them.
# --------------------------------------------------------------------------- #
HSN_TSN_COLUMNS = [
    "engine_power_kw", "engine_power_ps", "displacement_ccm",
    "fuel_detail", "hsn", "tsn", "engine_power_basis", "peak_power_kw", "peak_power_source",
]


@_needs_hsn_tsn_lookup
def test_hsn_tsn_attributes_on_adds_engine_columns(default_run):
    _, df_vehicles = default_run  # fleet_hsn_tsn_attributes defaults True
    for col in HSN_TSN_COLUMNS:
        assert col in df_vehicles.columns
    # Power is always populated (global-median fallback at worst).
    assert (df_vehicles["engine_power_kw"] > 0).all()


def test_hsn_tsn_attributes_off_omits_engine_columns(hsn_tsn_off_run):
    _, df_vehicles = hsn_tsn_off_run
    for col in HSN_TSN_COLUMNS:
        assert col not in df_vehicles.columns
    # The rest of the German spec is unaffected.
    assert "powertrain" in df_vehicles.columns
    assert "brand" in df_vehicles.columns


def test_hsn_tsn_attributes_off_writes_no_engine_attributes(tmp_path, hsn_tsn_off_run):
    """OFF -> the vehicles XML carries none of the engine attributes on any
    vehicle (the legacy + non-engine German attributes only)."""
    df_vehicle_types, df_vehicles = hsn_tsn_off_run
    write_ctx = _StubContext({}, {}, path=tmp_path)
    writer.write_vehicles(str(Path(tmp_path) / "vehicles.xml.gz"),
                          df_vehicle_types, df_vehicles, write_ctx)
    with gzip.open(Path(tmp_path) / "vehicles.xml.gz", "rb") as handle:
        root = ET.fromstring(handle.read().decode("utf-8"))
    for v in root.findall(f"{MATSIM_NS}vehicle"):
        attrs_node = v.find(f"{MATSIM_NS}attributes")
        names = ({a.get("name") for a in attrs_node.findall(f"{MATSIM_NS}attribute")}
                 if attrs_node is not None else set())
        assert not (set(HSN_TSN_COLUMNS) & names), (
            f"engine attributes leaked into the OFF XML: {set(HSN_TSN_COLUMNS) & names}")


@_needs_hsn_tsn_lookup
def test_hsn_tsn_attributes_on_writes_engine_attributes(tmp_path, default_run):
    """ON -> at least one vehicle carries the engine attributes in the XML."""
    df_vehicle_types, df_vehicles = default_run
    write_ctx = _StubContext({}, {}, path=tmp_path)
    writer.write_vehicles(str(Path(tmp_path) / "vehicles.xml.gz"),
                          df_vehicle_types, df_vehicles, write_ctx)
    with gzip.open(Path(tmp_path) / "vehicles.xml.gz", "rb") as handle:
        root = ET.fromstring(handle.read().decode("utf-8"))
    seen = set()
    for v in root.findall(f"{MATSIM_NS}vehicle"):
        attrs_node = v.find(f"{MATSIM_NS}attributes")
        if attrs_node is None:
            continue
        seen |= {a.get("name") for a in attrs_node.findall(f"{MATSIM_NS}attribute")}
    assert "engine_power_kw" in seen
    assert "displacement_ccm" in seen
    assert "hsn" in seen and "tsn" in seen


# --------------------------------------------------------------------------- #
# 6. F10: default_car routing rows carry the LEGACY vocab; typed fleet rows
# carry only the CANONICAL German-fleet vocab. Never change the default-row
# values (pre-existing output, accepted quirk -- see the docstring on
# _legacy_default_fleet / _add_default_cars_for_non_owners and the ADR).
# --------------------------------------------------------------------------- #
CANONICAL_TECHNOLOGY_VOCAB = set(fs.POWERTRAINS)
CANONICAL_EURO_VOCAB = set(ft.EURO_CLASS_LABELS) | {hbefa.ELECTRIC_EURO}


@_needs_hsn_tsn_lookup
def test_default_car_rows_identifiable_and_non_default_rows_use_canonical_vocab(default_run):
    """The typed household fleet and the eqasim-core routing placeholder
    (``default_car``) coexist in the same ``df_vehicles`` frame with two
    DIFFERENT vocabularies for technology/euro/euro_class:

      * NON-default rows (the differentiated German fleet) use the canonical
        vocab: ``technology`` in ``fs.POWERTRAINS`` and ``euro``/``euro_class``
        in ``ft.EURO_CLASS_LABELS`` plus the ``hbefa.ELECTRIC_EURO`` override.
      * default rows (``type_id == "default_car"``, the routing placeholder
        eqasim-core needs for every non-owner) keep the LEGACY vocab
        (``technology="Gazole"``, ``euro=6`` (int), ``critair="Crit'air 1"``)
        exactly as emitted by ``synthesis.vehicles.cars.default`` -- this is a
        pre-existing, byte-comparability-preserving quirk (F10), NOT a bug to
        silently mix into the German vocab.
    """
    _, df_vehicles = default_run

    is_default = df_vehicles["type_id"] == "default_car"
    assert is_default.any(), "fixture must include at least one routing default_car"
    assert (~is_default).any(), "fixture must include at least one typed fleet car"

    typed = df_vehicles[~is_default]
    assert set(typed["technology"].unique()) <= CANONICAL_TECHNOLOGY_VOCAB, (
        f"non-default technology values outside the canonical vocab: "
        f"{set(typed['technology'].unique()) - CANONICAL_TECHNOLOGY_VOCAB}")
    assert set(typed["euro"].unique()) <= CANONICAL_EURO_VOCAB, (
        f"non-default euro values outside the canonical vocab: "
        f"{set(typed['euro'].unique()) - CANONICAL_EURO_VOCAB}")
    assert set(typed["euro_class"].unique()) <= CANONICAL_EURO_VOCAB, (
        f"non-default euro_class values outside the canonical vocab: "
        f"{set(typed['euro_class'].unique()) - CANONICAL_EURO_VOCAB}")

    # The default rows are cleanly separable via type_id and keep their
    # documented legacy values (unchanged by F10 -- doc-only fix).
    default_rows = df_vehicles[is_default]
    assert (default_rows["technology"] == "Gazole").all()
    assert (default_rows["euro"] == 6).all()
    assert (default_rows["critair"] == "Crit'air 1").all()
