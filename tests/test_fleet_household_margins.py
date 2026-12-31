"""The switch ``fleet_household_margins_enabled``: household cars and the cars of in-commuters draw drive type and
Euro class from the mix of household cars per district instead of the mix of all registered cars (#869, ADR-0290).

The expected values come from the committed tables; the pinned numbers were computed by hand from
``kba_gemeinde_private_bev.csv`` and ``kba_kreis_euro_household.csv``.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.population_validation import controls
from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis import incommuters
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from braunschweig.synthesis.vehicles import fleet_validation
from braunschweig.synthesis.vehicles.cars import household
from tests.fleet_frames import make_fleet_cars

REPO = Path(__file__).resolve().parents[1]
DATA_PATH = str(REPO / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
SWITCH = "fleet_household_margins_enabled"
FUEL_TABLE, EURO_TABLE = "kba_kreis_fuel_household.csv", "kba_kreis_euro_household.csv"
BUILDER = "scripts/build_household_fleet_margins.py"
#: Switch -> keyword of ``sample_fleet``, the tables that must exist with it and the script that writes them. The other
#: switches (test_fleet_powertrain_first.py, test_fleet_euro_by_registration_year.py, test_fleet_registered_proportions.py)
#: reach the draw the same way.
SWITCHES = {SWITCH: ("household_margins", (FUEL_TABLE, EURO_TABLE), BUILDER),
            "fleet_powertrain_first_enabled": ("powertrain_first", ft.MODEL_SERIES_TABLES, "build_kba_model_gas_hydrogen.py"),
            "fleet_euro_by_registration_year_enabled": ("euro_by_registration_year", (), None),
            "fleet_registered_proportions_enabled": ("max_ratio_to_registered", ft.REGISTERED_AGE_TABLES,
                                                     "build_kba_segment_age.py")}
DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
HANNOVER, WIESBADEN = "03241", "06414"


@pytest.fixture(scope="module")
def household_sampler():
    return fs.FleetSampler.from_data_path(DATA_PATH, household_margins=True)


def _table(name):
    return pd.read_csv(DERIVED / name, comment="#", dtype={"kreis_ags5": str})


def _copy_tables(target: Path) -> Path:
    """The committed fleet tables (never the whole data folder) without the two household tables."""
    derived = target / ft.KBA_SUBDIR
    shutil.copytree(DERIVED, derived, ignore=shutil.ignore_patterns(FUEL_TABLE, EURO_TABLE))
    lookup = DERIVED.parent / "hsn_tsn_lookup.csv"  # local only; the draw uses it where it exists
    if lookup.exists():
        shutil.copy(lookup, derived.parent / lookup.name)
    return derived


def _factor(model, drive_type, kreis, gemeinde):
    """The factor a municipality applies to the odds of ``drive_type`` against petrol, after the clip."""
    def odds(name):
        pmf = dict(zip(model.powertrains, model.powertrain_probabilities("kompaktklasse", kreis, name)))
        return pmf[drive_type] / pmf["petrol"]
    return odds(gemeinde) / odds(None)


@pytest.mark.parametrize("setting, table", [("household", FUEL_TABLE), ("registered", "kba_kreis_fuel.csv")])
def test_drive_type_margins_equal_the_table_of_the_setting(household_sampler, committed_fleet_sampler, setting, table):
    model = (household_sampler if setting == "household" else committed_fleet_sampler).powertrain_model
    segment_share = ft.load_segment_powertrain(DATA_PATH).set_index("segment").segment_share.reindex(model.segments)
    # Every district of Germany, because in-commuters draw from the row of their own. Hidden cells count as 0.
    counts = _table(table).set_index("kreis_ags5")[DRIVE_TYPES].fillna(0.0)
    assert len(counts) == 403 and counts.index.is_unique
    for kreis in counts.index:
        margin = pd.Series(segment_share.to_numpy() @ model.kreis_segment_powertrain[kreis], model.powertrains)
        expected = counts.loc[kreis] / counts.loc[kreis].sum()
        assert np.allclose(margin[DRIVE_TYPES], expected, atol=1e-6), kreis


def test_municipal_factors_average_to_one_in_every_district(household_sampler):
    model = household_sampler.powertrain_model
    private = _table("kba_gemeinde_private_bev.csv")
    checked = 0
    for kreis, rows in private.groupby("kreis_ags5"):
        if len(rows) == 1:
            continue
        for drive_type in ("bev", "phev"):
            weights, factors = [], []
            for row in rows.itertuples():
                share = model.gemeinde_private_electric_share[
                    kreis, fs.normalize_gemeinde_name(row.gemeinde)].get(drive_type)
                if share is not None:
                    weights.append(row.private_total)
                    factors.append(share / model.kreis_private_electric_share[kreis][drive_type])
            assert np.average(factors, weights=weights) == pytest.approx(1.0, abs=1e-9), (kreis, drive_type)
            checked += 1
    assert checked == 10  # five districts with several municipalities, two electric types


def test_municipal_factors_come_from_private_cars_and_hidden_values_stay_neutral(household_sampler):
    model = household_sampler.powertrain_model
    assert _factor(model, "bev", "03154", "Helmstedt, Stadt") == pytest.approx(0.776, abs=0.001)
    assert _factor(model, "bev", "03154", "Lehre") == pytest.approx(1.356, abs=0.001)
    # A published zero is a value and takes the lower bound of the clip.
    for gemeinde in ("DORSTADT", "ROKLUM"):
        assert _factor(model, "phev", "03158", gemeinde) == pytest.approx(fs.GEMEINDE_TILT_CLIP[0])
    private = _table("kba_gemeinde_private_bev.csv")
    several = private[private.groupby("kreis_ags5").kreis_ags5.transform("size").gt(1)]
    for drive_type, n_hidden in (("bev", 1), ("phev", 6)):
        hidden = several[several[f"private_{drive_type}"].isna()]
        assert len(hidden) == n_hidden
        for row in hidden.itertuples():
            assert _factor(model, drive_type, row.kreis_ags5, row.gemeinde) == pytest.approx(1.0)
        coverage = model.municipal_factor_coverage[drive_type]
        # Braunschweig, Salzgitter and Wolfsburg are the sole municipality of their district: no factor to take.
        assert (coverage.own, len(coverage.missing), coverage.not_applicable) == (110 - n_hidden, n_hidden, 3)
    assert not model.gemeinde_electric_composition  # the split is already in the two factors


def test_a_missing_private_table_falls_back_to_the_2026_series_with_a_warning(tmp_path, caplog):
    derived = _copy_tables(tmp_path)
    shutil.copy(DERIVED / FUEL_TABLE, derived)
    (derived / "kba_gemeinde_private_bev.csv").unlink()
    with caplog.at_level(logging.WARNING, logger=fs.logger.name):
        model = fs.PowertrainModel.from_data_path(
            str(tmp_path), list(ft.SEGMENT_LABELS), household_margins=True)
    assert fs.COMBINED_ELECTRIC_KEY in model.kreis_private_electric_share["03154"]
    assert any("kba_gemeinde_private_bev.csv" in record.getMessage() and "2026" in record.getMessage()
               for record in caplog.records)


def test_euro_classes_follow_the_household_table(household_sampler):
    euro = _table(EURO_TABLE).set_index(["kreis_ags5", "teil"])
    petrol = euro.loc[("03101", "all"), ["euro6d", "total"]] - euro.loc[("03101", "diesel"), ["euro6d", "total"]]
    margin = pd.Series(household_sampler.age_euro_joint_kreis[("03101", "petrol")].sum(axis=0), ft.EURO_CLASS_LABELS)
    assert margin["other"] == pytest.approx(0.026, abs=0.001)
    substage = household_sampler.euro6_substage
    p_6d = margin["euro6"] * substage.pmf_for("03101", "petrol")[substage.substages.index("euro6d")]
    assert p_6d == pytest.approx(petrol["euro6d"] / petrol["total"], abs=1e-4)


def _assert_bev_margin(cars):
    """Every district realises the battery-electric share of the household table within four standard errors."""
    counts = _table(FUEL_TABLE).set_index("kreis_ags5")
    for kreis, group in cars.groupby("kreis_ags5"):
        target = counts.loc[kreis, "bev"] / counts.loc[kreis, "total"]
        error = np.sqrt(target * (1.0 - target) / len(group))
        assert abs(group.powertrain.eq("bev").mean() - target) < 4.0 * error, kreis


def test_a_draw_of_residents_realises_the_battery_electric_margins(household_sampler, caplog):
    # 2000 cars per district (about 10 s): four standard errors are 1.2 to 1.8 percentage points. With fewer cars the
    # registered mix of Braunschweig, 2.3 points above the household mix, would pass as well.
    cars = make_fleet_cars(2000)
    private = _table("kba_gemeinde_private_bev.csv").groupby("kreis_ags5")
    rng = np.random.default_rng(3)
    cars["gemeinde"] = np.concatenate([
        rng.choice(rows.gemeinde, size=2000, p=rows.private_total / rows.private_total.sum())
        for rows in (private.get_group(kreis) for kreis in ft.ZGB_KREISE_AGS5)])
    report = {}
    with caplog.at_level(logging.INFO, logger=fs.logger.name):
        drawn, _, summary = fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=household_sampler,
                                            household_margins=True, population_label="residents", report=report)
    _assert_bev_margin(drawn)
    assert not any(dimension["flagged"] for dimension in summary["dimensions"].values())
    # One line per draw names the pair and the districts per source.
    lines = [record.getMessage() for record in caplog.records if FUEL_TABLE in record.getMessage()]
    assert len(lines) == 1
    assert "published_electric 7" in lines[0] and "postcode_and_pooled_split 1" in lines[0]
    assert "own_district 6" in lines[0] and "pooled_six_districts 2" in lines[0]
    # The report file of the stage gets the same counts.
    margins = report["margins"]
    assert margins["drive_type_by_source"] == {"published_electric": {"districts": 7, "cars": 14_000},
                                               "postcode_and_pooled_split": {"districts": 1, "cars": 2_000}}
    assert margins["euro_class_by_source"] == {"own_district": {"districts": 6, "cars": 12_000},
                                               "pooled_six_districts": {"districts": 2, "cars": 4_000}}
    assert {name: len(hidden) for name, hidden in margins["municipalities_without_an_own_factor"].items()} == {
        "bev": 1, "phev": 6}


def test_a_draw_of_in_commuters_realises_the_battery_electric_margin_of_their_district(monkeypatch):
    summaries = []
    validate = fleet_validation.validate_realised_margins

    def spy(*args, **kwargs):
        summaries.append(validate(*args, **kwargs))
        return summaries[-1]

    monkeypatch.setattr(fleet_validation, "validate_realised_margins", spy)
    models = []
    log_rate = fs.PowertrainModel.log_fallback_rate
    monkeypatch.setattr(fs.PowertrainModel, "log_fallback_rate",
                        lambda model, *args: (models.append(model), log_rate(model, *args))[1])
    # Enough to tell the household mix of Wolfsburg and Wiesbaden from the registered one, 5 percentage points above
    # it. The two shares of Hannover are too close for that; Wiesbaden is the outside district that shows it.
    n = 1000
    # Mixed ages: with one age for all, the separate holder-age check of motorhomes fails under either setting.
    ages = np.random.default_rng(1).integers(20, 80, size=10 * n).astype(float)
    origins = np.resize([HANNOVER, WIESBADEN, *ft.ZGB_KREISE_AGS5], 10 * n)
    _, vehicles = incommuters.build_incommuter_fleet(
        np.arange(10 * n), np.full(10 * n, "car"), origins, np.full(10 * n, "medium"), ages,
        DATA_PATH, np.random.default_rng(5), household_margins=True)
    _assert_bev_margin(vehicles.assign(kreis_ags5=origins))
    assert [summary["any_flagged"] for summary in summaries] == [False]
    # Every car took the drive type margin of its own district, none the national one.
    assert [model._kreis_fallback for model in models] == [0]
    assert models[0]._kreis_primary >= 10 * n


def test_off_draws_the_same_cars_with_and_without_the_household_tables(tmp_path, committed_fleet_sampler):
    _copy_tables(tmp_path)
    cars = make_fleet_cars(50)
    with_tables, types, _ = fs.sample_fleet(cars, DATA_PATH, random_seed=8, sampler=committed_fleet_sampler)
    without_tables, other_types, _ = fs.sample_fleet(cars, str(tmp_path), random_seed=8)
    pd.testing.assert_frame_equal(with_tables, without_tables, check_exact=True)
    pd.testing.assert_frame_equal(types, other_types, check_exact=True)


@pytest.mark.parametrize("missing", [FUEL_TABLE, EURO_TABLE])
def test_on_a_missing_household_table_raises_and_names_the_builder(tmp_path, missing):
    derived = _copy_tables(tmp_path)
    present = {FUEL_TABLE, EURO_TABLE} - {missing}
    shutil.copy(DERIVED / present.pop(), derived)
    readers = [lambda: fs.sample_fleet(make_fleet_cars(1), str(tmp_path), random_seed=8, household_margins=True)]
    if missing == EURO_TABLE:  # the draw stops at the first of the two readers; the second must not fall back either
        readers.append(lambda: fs.Euro6SubstageModel.from_data_path(str(tmp_path), household_margins=True))
    for read in readers:
        with pytest.raises(FileNotFoundError) as error:
            read()
        assert missing in str(error.value) and BUILDER in str(error.value)


def test_a_household_euro_table_without_the_euro_6_stages_raises_and_names_the_builder(tmp_path):
    # The builder always writes the stages. The registered table may lack them (test_fleet_tables_46251.py).
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    _table(EURO_TABLE).drop(columns=list(ft.EURO6_SUBSTAGE_COLUMNS)).to_csv(derived / EURO_TABLE, index=False)
    with pytest.raises(RuntimeError) as error:
        ft.load_kreis_euro(str(tmp_path), household=True)
    assert "euro6dtemp" in str(error.value) and BUILDER in str(error.value)


def test_a_sampler_of_the_other_setting_is_refused(household_sampler, committed_fleet_sampler):
    for sampler, name, settings in (
            (household_sampler, "household_margins", {}),
            (committed_fleet_sampler, "household_margins", {"household_margins": True}),
            (committed_fleet_sampler, "euro_by_registration_year", {"euro_by_registration_year": True})):
        with pytest.raises(ValueError, match=name):
            fs.sample_fleet(make_fleet_cars(1), DATA_PATH, random_seed=8, sampler=sampler, **settings)


class _Drawn(Exception):
    """Stops a stage at the fleet draw."""


def _run_stage(stage, tmp_path, monkeypatch, **config):
    if stage == "household":
        from tests.test_run_fleet_stage import _stub
        return household.execute(_stub(config, path=tmp_path))
    from tests.test_incommuter_stage_wiring import _execute
    # The draw per holder needs two of the switches; test_incommuter_holder_first.py covers it.
    return _execute(tmp_path, monkeypatch, enabled=False, vehicles_method="household",
                    fleet_holder_first_incommuters_enabled=False, fleet_car_matching_enabled=False, **config)


@pytest.mark.parametrize("on", SWITCHES)
@pytest.mark.parametrize("stage", ["household", "in-commuters"])
def test_both_stages_pass_each_switch_to_the_draw(tmp_path, monkeypatch, stage, on):
    received = []

    def draw(*_args, **kwargs):
        received.append({keyword: kwargs[keyword] for keyword, *_ in SWITCHES.values()})
        raise _Drawn

    monkeypatch.setattr(fs, "sample_fleet", draw)
    with pytest.raises(_Drawn):
        _run_stage(stage, tmp_path, monkeypatch, fleet_registered_proportions_max_ratio=3,
                   **{switch: switch == on for switch in SWITCHES})
    # The limit is a number, or None without its switch.
    expected = {keyword: switch == on for switch, (keyword, *_) in SWITCHES.items()}
    assert received == [{**expected, "max_ratio_to_registered": 3 if expected["max_ratio_to_registered"] else None}]


def _stage_context(stage, data_path, **config):
    """A configured context of the stage that reads its tables from ``data_path``."""
    from tests.test_incommuter_donor_consistency import ConfigContext
    if stage == "household":
        off = dict.fromkeys(["fleet_holder_enabled", "fleet_area_age_enabled", "fleet_hsn_tsn_attributes",
                             "fleet_home_parking_charging_enabled", "fleet_holder_first_enabled",
                             "fleet_site_marques_enabled", "fleet_car_matching_enabled"], False)
        context = ConfigContext({"data_path": str(data_path), "random_seed": 1, **off, **config})
        household.configure(context)
        return context
    from tests.test_incommuter_stage_wiring import _SWITCH, _context
    return _context(data_path, **{_SWITCH: False, "vehicles_method": "household",
                                  "fleet_holder_first_incommuters_enabled": False,
                                  "fleet_car_matching_enabled": False, **config})


@pytest.mark.parametrize("stage", ["household", "in-commuters"])
def test_an_unusable_limit_stops_the_build_of_the_stage_graph(tmp_path, stage):
    with pytest.raises(ValueError, match="fleet_registered_proportions_max_ratio"):
        _stage_context(stage, tmp_path, fleet_registered_proportions_max_ratio=0.5)


@pytest.mark.parametrize("on", [False, True])
def test_the_token_names_every_table_the_draw_reads(monkeypatch, on):
    # Builds two samplers (a few seconds): only a real draw shows what is read.
    opened, open_file = set(), open

    def spy(file, *args, **kwargs):
        opened.add(Path(str(file)).name)
        return open_file(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", spy)
    fs.sample_fleet(make_fleet_cars(1), DATA_PATH, random_seed=1, household_margins=on, powertrain_first=on,
                    euro_by_registration_year=on, max_ratio_to_registered=5.0 if on else None)
    declared = ft.draw_paths(DATA_PATH, household_margins=on, powertrain_first=on, registered_ages=on)
    assert opened & {path.name for path in DERIVED.iterdir()} == set(declared)


@pytest.mark.parametrize("switch", [switch for switch, (_, tables, _) in SWITCHES.items() if tables])
@pytest.mark.parametrize("stage, module", [("household", household), ("in-commuters", incommuters)])
def test_the_tables_of_a_switch_enter_the_token_only_with_it(tmp_path, monkeypatch, stage, module, switch):
    from braunschweig import synpp_tokens

    _, tables, builder = SWITCHES[switch]
    others_off = {other: False for other in SWITCHES if other != switch}
    monkeypatch.setattr(synpp_tokens, "input_file_sha256", lambda *_args: "archive")
    monkeypatch.setattr(synpp_tokens, "source_token", lambda *_args, **_kwargs: {"modules": {}})
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    for name in set(ft.DRAW_TABLES) & set(tables):  # the draw reads these with every setting
        shutil.copy(DERIVED / name, derived)
    tables = [name for name in tables if name not in ft.DRAW_TABLES]
    on = _stage_context(stage, tmp_path, **others_off)
    assert on.cfg[switch] is True  # a new feature is on by default
    off = [_stage_context(stage, tmp_path, **others_off, **{switch: False})]
    if stage == "in-commuters":  # the default vehicle method draws no fleet, so the tables are not read
        off.append(_stage_context(stage, tmp_path, vehicles_method="default"))
    without_tables = [module.validate(context) for context in off]
    with pytest.raises(FileNotFoundError, match=builder):
        module.validate(on)

    for name in tables:
        shutil.copy(DERIVED / name, derived)
    first = module.validate(on)
    for name in tables:
        with open(derived / name, "a", encoding="utf-8") as table:
            table.write("# changed\n")
        changed = module.validate(on)
        assert changed != first, name
        first = changed
    assert [module.validate(context) for context in off] == without_tables


def test_bev_share_target_is_the_household_table():
    target = controls.bev_share_target(DATA_PATH).pivot(index="geo_id", columns="category", values="target_share")
    counts = _table(FUEL_TABLE).set_index("kreis_ags5").loc[list(ft.ZGB_KREISE_AGS5)]
    assert sorted(target.index) == sorted(ft.ZGB_KREISE_AGS5)
    assert target["bev"].to_numpy() == pytest.approx((counts.bev / counts.total).reindex(target.index).to_numpy())
    assert (target.sum(axis=1) == 1.0).all()
