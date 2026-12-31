"""Keep the archived population fixed across paired engine choices."""

import json
import logging
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.synthesis.vehicles import hbefa
from scripts import replay_fleet_variant_power as fleet
from scripts.replay_fleet_variant_power import home_codes, resident_cars, compare_cells, replay, validate_model_pair


def test_model_replay_refuses_to_replace_its_own_baseline(tmp_path):
    from types import SimpleNamespace

    baseline = tmp_path / "on.parquet"
    baseline.write_bytes(b"previous run")
    with pytest.raises(ValueError, match="baseline"):
        replay(SimpleNamespace(baseline=baseline, output=tmp_path))
    assert baseline.read_bytes() == b"previous run"


def test_model_replay_accepts_local_permutation_but_rejects_district_drift():
    cars = pd.DataFrame(dict(vehicle_id=list("abc"), household_id=[1, 1, 2],
                             kreis_ags5=["03101", "03101", "03102"], segment="small",
                             powertrain="petrol", age_band=["under_5", "30_plus", "30_plus"],
                             brand="VW", model=["Golf", "Polo", "Golf"]))
    validate_model_pair(cars, cars.assign(model=["Polo", "Golf", "Golf"]))
    with pytest.raises(AssertionError):
        validate_model_pair(cars, cars.assign(model=["Golf", "Golf", "Polo"]))


def test_model_replay_preserves_headlines_by_age_and_substages_across_ages():
    cars = pd.DataFrame(dict(vehicle_id=list("abc"), household_id=[1, 1, 2],
                             kreis_ags5="03101", segment="minis", powertrain="petrol",
                             age_band=["under_5", "5_to_9", "5_to_9"], brand="VW", model="Up",
                             economic_status="high", euro_class=["euro6", "euro6", "euro5"],
                             euro6_substage=["euro6d", "euro6ab", "not_applicable"]))
    validate_model_pair(cars, cars.assign(euro6_substage=["euro6ab", "euro6d", "not_applicable"]))
    with pytest.raises(AssertionError):
        validate_model_pair(cars, cars.assign(euro_class=["euro5", "euro6", "euro6"]))
    with pytest.raises(AssertionError):
        validate_model_pair(cars, cars.assign(euro6_substage=["euro6d", "euro6d", "not_applicable"]))


def _euro_cars(first="euro5", second="euro6ab", third="euro6d", fourth="euro6", drive="petrol"):
    labels = [first, second, third, fourth, "other", "euro4"]
    types = [hbefa.vehicle_type_for(drive, label, "minis").as_record() for label in labels]
    cars = pd.DataFrame(types).drop(columns=["length", "width"])
    cars = cars.assign(
        vehicle_id=list("abcdef"), household_id=range(6), owner_id=range(6), mode="car",
        economic_status="high", kreis_ags5="03101", gemeinde="A", raumtyp=71.0, segment="minis",
        powertrain=drive, brand="VW", model="Up", brand_source="model", powertrain_feasibility="ok",
        age_band=["10_to_14", "5_to_9", "under_5", "5_to_9", "10_to_14", "15_to_19"],
        age=[12, 7, 2, 7, 12, 17], holder_type="private", holder_source_level="area",
        home_parking_type="garage", home_charging_access="no", main_charging_location="none",
        engine_power_kw=80.0, engine_power_ps=109.0, displacement_ccm=1200.0, fuel_detail="Benzin",
        hsn="0603", tsn=[f"AA{i}" for i in range(6)], hsn_tsn_match_tier="exact",
        power_source=["mid_drive_age_assignment", "mid_drive_age_assignment", "mid_drive_age_engine",
                      "mid_drive_age_engine", "mid_drive_age_assignment", "hsn_tsn_exact_no_overlap"],
        peak_power_kw=float("nan"), peak_power_source="", engine_power_basis="",
        euro_before_kba=["euro5", "euro6ab", "euro6d", "euro6", "other", "euro4"],
        catalogue_fuel="Benzin", kba_fuel_source="sv221", kba_fuel_code="0001",
        kba_period_source=["assignment", "assignment", "engine", "engine", "assignment", ""],
        kba_emission_stages=["euro6c", "euro5", "euro6d", "euro6ab", "euro5", ""],
        kba_emission_groups=["euro6ab", "euro5", "euro6d", "euro6ab", "euro5", ""],
        kba_emission_code=["", "", "36AP", "", "", ""],
        kba_emission_status=["conflict", "conflict", "unique_code", "single_group", "conflict", "no_code"],
        hbefa_proxy="", technology=drive, critair="",
        euro_class=["euro6" if label.startswith("euro6") else label for label in labels],
        euro6_substage=[label if label in ("euro6ab", "euro6d") else "not_applicable" for label in labels],
    )
    cars["euro"] = cars.euro_class
    return cars


@pytest.fixture
def euro_pair():
    before = _euro_cars()
    after = _euro_cars("euro6ab", "euro5")
    after.loc[[0, 1], "kba_emission_status"] = "unique_code"
    after.loc[[0, 1], "kba_emission_code"] = ["36ZA", "35J0"]
    return before, after


def test_euro_pair_allows_only_supported_cross_age_moves(euro_pair):
    before, after = euro_pair
    with pytest.raises(AssertionError):
        validate_model_pair(before, after)
    before["household_id"] = before.household_id.astype(float)
    summary = fleet.validate_euro_pair(before.iloc[::-1], after)
    assert summary["residents"] == 6 and summary["covered"] == 5
    assert summary["conflicts_before"] == 3 and summary["conflicts_after"] == 1
    assert summary["improvements"] == summary["moved"] == 2
    assert summary["regressions"] == 0 and summary["unresolved"] == 1
    assert summary["by_period_source"]["assignment"]["improvements"] == 2
    assert summary["by_period_source"]["engine"]["covered"] == 2
    assert {(r["age_band"], r["euro_class"]): r["delta"] for r in summary["age_euro_delta"]} == {
        ("5_to_9", "euro5"): 1, ("5_to_9", "euro6"): -1,
        ("10_to_14", "euro5"): -1, ("10_to_14", "euro6"): 1,
    }
    json.dumps(summary)


@pytest.mark.parametrize("column, value", [
    ("engine_power_kw", 80.00001), ("peak_power_kw", 90.0), ("household_id", 1),
    ("owner_id", 2), ("home_parking_type", "street"), ("kba_period_source", "engine"),
    ("kba_emission_groups", ""), ("kba_emission_stages", "euro6ab"), ("euro_before_kba", "euro6d"),
    ("vehicle_id", "z"), ("vehicle_id", "b"), ("vehicle_id", None), ("type_id", "default_car"),
])
def test_euro_pair_rejects_changed_vehicles_and_lost_evidence(euro_pair, column, value):
    before, after = euro_pair
    after.loc[0, column] = value
    with pytest.raises(ValueError):
        fleet.validate_euro_pair(before, after)


def test_euro_pair_requires_complete_residents_and_known_evidence(euro_pair):
    before, after = euro_pair
    for arm in (before.drop(columns="owner_id"), before.assign(kba_emission_groups="euro6c"),
                before.assign(kba_emission_groups=""), before.assign(household_id=1.5)):
        with pytest.raises(ValueError):
            fleet.validate_euro_pair(arm, arm)
    with pytest.raises(ValueError):
        fleet.validate_euro_pair(before, after.iloc[:-1])
    with pytest.raises(ValueError):
        fleet.validate_euro_pair(before, after.drop(columns="home_charging_access"))


@pytest.mark.parametrize("changes", [
    {"kba_emission_status": "conflict", "kba_emission_code": ""},
    {"euro_class": "euro6d", "euro": "euro6d", "euro6_substage": "not_applicable"},
    {"kba_emission_groups": "euro5|euro6d"},
    {"kba_emission_groups": 6},
])
def test_euro_pair_checks_evidence_even_when_both_arms_agree(changes):
    cars = _euro_cars()
    for column, value in changes.items():
        cars.loc[2, column] = value
    with pytest.raises(ValueError):
        fleet.validate_euro_pair(cars, cars)


def test_euro_pair_rejects_swapped_codes_even_when_both_labels_improve(euro_pair):
    before, after = euro_pair
    after.loc[[0, 1], "kba_emission_code"] = ["35J0", "36ZA"]
    with pytest.raises(ValueError, match="code"):
        fleet.validate_euro_pair(before, after)


@pytest.mark.parametrize("stages, groups, status, code", [
    ("euro6d", "euro6d", "unique_code", "unknown"),
    ("euro6e", "euro6d", "unique_code", "36AP"),  # Same pooled group, wrong raw stage.
    ("euro6e", "euro6d", "unique_code", "36EB"),  # Excluded from the 2024 evidence.
    ("euro6d|euro6e", "euro6d", "unique_code", "36EA"),
    ("euro6d|euro6dtemp", "euro6d|euro6dtemp", "unique_code", "36AP"),
    ("euro6d|euro6dtemp", "euro6d|euro6dtemp", "single_group", ""),
    ("euro6d|euro6e", "euro6d", "multiple_groups", ""),
])
def test_euro_pair_rejects_impossible_codes_and_ambiguity(stages, groups, status, code):
    car = _euro_cars().iloc[[2]].copy()
    car.loc[2, ["kba_emission_stages", "kba_emission_groups", "kba_emission_status",
                "kba_emission_code"]] = [stages, groups, status, code]
    with pytest.raises(ValueError, match="status|code"):
        fleet.validate_euro_pair(car, car)


@pytest.mark.parametrize("drive, stages, groups, status, code", [
    ("petrol", "euro6e", "euro6d", "unique_code", "36EA"),
    ("petrol", "euro6d", "euro6d", "single_group", ""),  # Several codes may share one raw stage.
    ("petrol", "euro6d|euro6e", "euro6d", "single_group", ""),
    ("petrol", "euro6d|euro6dtemp", "euro6d|euro6dtemp", "multiple_groups", ""),
    ("hybrid", "euro6c", "euro6", "unique_code", "36ZA"),
    ("hybrid", "euro6ab|euro6d", "euro6", "single_group", ""),
])
def test_euro_pair_distinguishes_raw_stages_from_effective_groups(drive, stages, groups, status, code):
    car = _euro_cars(drive=drive).iloc[[3 if drive == "hybrid" else 2]].copy()
    car = car.assign(kba_emission_stages=stages, kba_emission_groups=groups,
                     kba_emission_status=status, kba_emission_code=code)
    assert fleet.validate_euro_pair(car, car)["conflicts_after"] == 0


def test_euro_pair_rejects_cross_stock_exchange_and_stale_types(euro_pair):
    before, after = euro_pair
    before.loc[0, "economic_status"] = after.loc[0, "economic_status"] = "low"
    with pytest.raises(ValueError, match="stock"):
        fleet.validate_euro_pair(before, after)
    after["economic_status"] = before["economic_status"] = "high"
    after["type_id"] = before.type_id
    with pytest.raises(ValueError, match="HBEFA"):
        fleet.validate_euro_pair(before, after)


def test_euro_pair_rejects_invalid_donor_even_with_net_gain():
    # Two conflicts disappear, but c gives up 6d and cannot accept 6ab.
    before = _euro_cars()
    after = _euro_cars("euro6d", "euro5", "euro6ab")
    for cars in (before, after):
        cars.loc[0, ["age_band", "age"]] = ["5_to_9", 7]
        cars.loc[0, ["kba_emission_groups", "kba_emission_stages"]] = "euro6d"
    after.loc[:2, "kba_emission_status"] = ["unique_code", "unique_code", "conflict"]
    after.loc[:2, "kba_emission_code"] = ["36AJ", "35J0", ""]
    with pytest.raises(ValueError, match="unsupported"):
        fleet.validate_euro_pair(before, after)


def test_euro_pair_freezes_unknown_substages_and_uncovered_cars(euro_pair):
    before, after = euro_pair
    for cars in (before, after):
        cars.loc[1, ["kba_emission_groups", "kba_emission_stages", "kba_emission_code"]] = ""
        cars.loc[1, "kba_emission_status"] = "expired"
    with pytest.raises(ValueError, match="frozen"):
        fleet.validate_euro_pair(before, after)

    before, after = _euro_cars(), _euro_cars("euro6", fourth="euro5")
    for cars in (before, after):
        cars.loc[3, ["kba_emission_groups", "kba_emission_stages"]] = "euro5|euro6ab"
        cars.loc[3, "kba_emission_status"] = "multiple_groups"
    after.loc[0, ["kba_emission_status", "kba_emission_code"]] = ["unique_code", "36ZA"]
    with pytest.raises(ValueError, match="frozen"):
        fleet.validate_euro_pair(before, after)


def test_euro_pair_never_scores_or_moves_other_drives():
    before = _euro_cars(drive="gas")
    after = _euro_cars("euro6ab", "euro5", drive="gas")
    after.loc[[0, 1], "kba_emission_status"] = "unique_code"
    after.loc[[0, 1], "kba_emission_code"] = ["36ZA", "35J0"]
    assert fleet.validate_euro_pair(before, before)["covered"] == 0
    with pytest.raises(ValueError, match="frozen"):
        fleet.validate_euro_pair(before, after)


@pytest.fixture
def variant_pair():
    # a keeps Euro 5 on a different key. b and c exchange labels, only b changes key.
    before = _euro_cars()
    after = _euro_cars(second="euro6d", third="euro6ab")
    for cars in (before, after):
        cars.loc[2, ["age_band", "age"]] = ["5_to_9", 7]
        cars.loc[2, ["kba_emission_stages", "kba_emission_groups"]] = ["euro6c|euro6d", "euro6ab|euro6d"]
        cars.loc[2, ["kba_emission_status", "kba_emission_code"]] = ["multiple_groups", ""]
    after.loc[0, ["hsn", "engine_power_ps", "displacement_ccm", "catalogue_fuel",
                  "kba_fuel_source"]] = ["1234", 108., 1199., "Petrol", "sv42+sv221"]
    after.loc[0, ["power_source", "kba_period_source"]] = ["mid_drive_age_engine", "engine"]
    after.loc[1, "tsn"] = "ABC"
    after.loc[:1, "kba_emission_stages"] = ["euro5", "euro6d"]
    after.loc[:1, "kba_emission_groups"] = ["euro5", "euro6d"]
    after.loc[:1, "kba_emission_code"] = ["35J0", "36AP"]
    after.loc[:1, "kba_emission_status"] = "unique_code"
    return before, after


@pytest.mark.parametrize("row, changes", [
    (0, {"engine_power_kw": 80.00001}), (0, {"kba_fuel_code": "0002"}),
    (0, {"fuel_detail": "Diesel"}), (0, {"power_source": "mid_pooled_engine"}),
    (0, {"power_source": "mid_drive_age_unknown"}), (0, {"kba_emission_code": "36ZA"}),
    (0, {"power_source": "mid_drive_age_assignment"}), (0, {"engine_power_ps": float("inf")}),
    (1, {"displacement_ccm": float("-inf")}),
    (0, {"kba_emission_groups": "", "kba_emission_stages": "", "kba_emission_status": "no_code",
         "kba_emission_code": ""}),
    (1, {"tsn": None}), (1, {"catalogue_fuel": ""}),
    (2, {"displacement_ccm": 1199.}), (2, {"kba_period_source": "generation"}),
    (2, {"kba_emission_groups": "euro6ab", "kba_emission_stages": "euro6ab",
         "kba_emission_status": "single_group"}),
    (3, {"hsn": "1234"}), (4, {"tsn": "XYZ"}), (5, {"tsn": "XYZ"}),
])
def test_variant_pair_protects_frozen_rows_and_key_specific_fields(variant_pair, row, changes):
    before, after = variant_pair
    for column, value in changes.items():
        after.loc[row, column] = value
    with pytest.raises(ValueError):
        fleet.validate_euro_pair(before, after, variants=True)


def test_joint_pair_preserves_power_classes_by_age_and_holder(variant_pair):
    before, after = variant_pair
    before.loc[1, "engine_power_kw"] = 110.
    after.loc[0, ["age_band", "age", "engine_power_kw", "power_source"]] = [
        "5_to_9", 7, 102., "joint_class_engine"]
    after.loc[1, ["age_band", "age", "engine_power_kw", "power_source"]] = [
        "10_to_14", 12, 82., "joint_class_assignment"]
    # A Euro 6d assignment cannot be moved back to 2010-2014.
    with pytest.raises(ValueError, match="year"):
        fleet.validate_euro_pair(before, after, joint=True)
    after.loc[1, ["kba_emission_code", "kba_emission_groups", "kba_emission_stages"]] = [
        "36ZA", "euro6ab", "euro6c"]
    after.loc[1, ["euro6_substage", "type_id", "hbefa_emission"]] = before.loc[
        1, ["euro6_substage", "type_id", "hbefa_emission"]]
    after.loc[2] = before.loc[2]
    result = fleet.validate_euro_pair(before, after, joint=True)
    assert result["age_changes"] == result["power_changes"] == 2
    for field in ("raumtyp", "holder_type"):
        left, right = before.copy(), after.copy()
        left.loc[1, field] = right.loc[1, field] = 73 if field == "raumtyp" else "company"
        with pytest.raises(ValueError, match="power class"):
            fleet.validate_euro_pair(left, right, joint=True)
    after.loc[0, "engine_power_kw"] = 99
    with pytest.raises(ValueError, match="power class"):
        fleet.validate_euro_pair(before, after, joint=True)


def test_variant_pair_checks_both_arms_and_period_quality(variant_pair):
    before, after = variant_pair
    with pytest.raises(ValueError):  # ADR-0247 still forbids key changes.
        fleet.validate_euro_pair(before, after)
    before.loc[0, ["kba_period_source", "power_source"]] = ["generation", "mid_drive_age_generation"]
    with pytest.raises(ValueError, match="period"):
        fleet.validate_euro_pair(before, after, variants=True)
    before.loc[0, ["kba_period_source", "power_source"]] = ["assignment", "mid_drive_age_assignment"]
    before.loc[0, "kba_emission_stages"] = "euro5"
    with pytest.raises(ValueError, match="groups"):
        fleet.validate_euro_pair(before, after, variants=True)


def test_variant_pair_preserves_adac_power_dates_within_assignment_period(variant_pair):
    before, after = variant_pair
    # An ADAC offering inside the assignment interval leaves the B29 source unchanged.
    before.loc[1, "power_source"] = "mid_drive_age_adac"
    assert before.loc[1, "kba_period_source"] == after.loc[1, "kba_period_source"] == "assignment"
    with pytest.raises(ValueError, match="power source"):
        fleet.validate_euro_pair(before, after, variants=True)


@pytest.mark.parametrize("period, suffix", [
    ("assignment", "adac"), ("assignment+adac", "adac"), ("adac", "adac"),
    ("generation", "generation"), ("engine", "engine"),
])
def test_variant_pair_checks_power_dates_even_in_off_arm(variant_pair, period, suffix):
    before, after = variant_pair
    after.loc[1, ["kba_period_source", "power_source"]] = [period, f"mid_drive_age_{suffix}"]
    fleet.validate_euro_pair(before, after, variants=True)
    after.loc[1, "power_source"] = "mid_drive_age_engine" if period == "assignment" else "mid_drive_age_assignment"
    with pytest.raises(ValueError, match="power source"):
        fleet.validate_euro_pair(after, after, variants=True)


def test_variant_pair_requires_the_exact_code_and_model_floor_in_one_year(euro_pair):
    before, after = euro_pair
    for cars in (before, after):
        cars.loc[0, "kba_emission_stages"] = "euro6ab"
    # 2014 is both the last year in the band and the first allowed model year.
    after.loc[0, "kba_emission_code"] = "36W0"
    fleet.validate_euro_pair(before, after, variants=True)
    after.loc[0, "kba_emission_code"] = "36Q0"  # Same stage, expires in 2013.
    with pytest.raises(ValueError, match="year"):
        fleet.validate_euro_pair(before, after, variants=True)
    # Unchanged credit and the historical comparison retain their original semantics.
    fleet.validate_euro_pair(after, after, variants=True)
    fleet.validate_euro_pair(before, after)


def test_variant_pair_checks_year_for_key_only_change(variant_pair):
    before, after = variant_pair
    for cars in (before, after):
        cars.loc[0, ["age_band", "age"]] = ["5_to_9", 7]
    after.loc[0, "kba_emission_code"] = "35A0"  # Expires before the 2015–2019 band.
    with pytest.raises(ValueError, match="year"):
        fleet.validate_euro_pair(before, after, variants=True)


def test_variant_pair_requires_a_dated_raw_stage_for_the_selected_label(variant_pair):
    before, after = variant_pair
    # Euro 5 is possible in 2015. Only 6e was reported for the selected 6d group, from 2023.
    after.loc[1, ["kba_emission_stages", "kba_emission_groups", "kba_emission_code",
                  "kba_emission_status"]] = ["euro5|euro6e", "euro5|euro6d", "", "multiple_groups"]
    with pytest.raises(ValueError, match="year"):
        fleet.validate_euro_pair(before, after, variants=True)


def test_variant_pair_requires_complete_keys_even_for_label_only_changes(variant_pair):
    before, after = variant_pair
    before["tsn"] = before.tsn.astype("string")
    after["tsn"] = after.tsn.astype("string")
    after.loc[2, "tsn"] = pd.NA
    with pytest.raises(ValueError, match="Incomplete"):
        fleet.validate_euro_pair(before, after, variants=True)


def test_variant_pair_rejects_new_conflict_on_previously_matching_key_only_partner(variant_pair):
    before, after = variant_pair
    before, after = before.loc[[0, 2]], after.loc[[0, 2]].copy()
    after.loc[2] = before.loc[2]
    summary = fleet.validate_euro_pair(before, after, variants=True)
    assert summary["key_changes"] == summary["improvements"] == 1 and summary["moved"] == 0
    after.loc[2, ["tsn", "kba_emission_stages", "kba_emission_groups", "kba_emission_status"]] = [
        "XYZ", "euro5", "euro5", "conflict"]
    with pytest.raises(ValueError, match="unsupported"):
        fleet.validate_euro_pair(before, after, variants=True)


@pytest.mark.parametrize("flags, enabled, variants", [
    (["--compare-euro"], True, False), (["--compare-euro", "--no-cross-age-euro"], False, False),
    ([], False, False), (["--compare-euro-variants"], True, True),
    (["--compare-euro-variants", "--no-euro-variant-exchange"], True, False),
])
def test_euro_replay_pairs_full_residents_and_keeps_writer_inputs_local(
        euro_pair, variant_pair, tmp_path, monkeypatch, caplog, flags, enabled, variants):
    variant_mode = "--compare-euro-variants" in flags
    before, after = variant_pair if variant_mode else euro_pair
    changed = variants if variant_mode else enabled
    if flags:  # Archived writer inputs include routing defaults. Earlier replay baselines restored int IDs.
        before["household_id"] = before.household_id.astype(float)
    baseline = tmp_path / "reviewed.parquet"
    (before.iloc[::-1] if flags else before).to_parquet(baseline, index=False)
    output = tmp_path / "run"
    if enabled:
        output.mkdir()  # Both pre-created empty directories and new paths are valid.
    (tmp_path / "test_meta.json").write_text('{"random_seed": 1234, "sampling_rate": 1}')
    mid = tmp_path / "survey.csv"
    pd.DataFrame(dict(H_ID=range(1, 121), A_ID=1, A_KW=80, A_PS=109, A_GEW=1, seg_kba=1,
                      A_ANTRIEB=1, BLAND=3, A_BAUJ=[2021, 2016, 2011, 2006] * 30)).to_csv(mid, index=False)
    homes = pd.DataFrame(dict(household_id=range(6), number_of_cars=1))
    default = before.iloc[:1].assign(vehicle_id="routing", type_id="default_car", household_id=float("nan"))
    types = pd.concat([before, default])[["type_id", "hbefa_emission"]]

    def population(export, config, reference):
        stages = dict.fromkeys(["synthesis.population.enriched", "synthesis.population.sampled",
                                "synthesis.population.spatial.home.zones", "synthesis.population.spatial.home.locations",
                                "braunschweig.data.bbsr.regiostar"])
        return fleet.ExportContext(config, stages), homes

    stage_report = {"cars": len(before)}

    def execute(context):
        assert context.config("fleet_euro_cross_age_enabled") is enabled
        assert context.config("fleet_euro_variant_exchange_enabled") is variants
        # The baselines predate ADR-0304: a replay that left the grid factor out in two cities would not be theirs.
        assert context.config("fleet_district_shares_after_place_factors_enabled") is False
        assert context.config("fleet_grid_tilt_skips_company_fleet_cities_enabled") is False
        (Path(context.path()) / "household_report.json").write_text(json.dumps(stage_report), encoding="utf-8")
        return types, pd.concat([after if changed else before, default], ignore_index=True)

    monkeypatch.setattr(fleet, "population", population)
    monkeypatch.setattr(fleet.household, "validate", lambda context: None)
    monkeypatch.setattr(fleet.household, "execute", execute)
    with caplog.at_level(logging.INFO):
        fleet.main(["--export", str(tmp_path), "--geo-root", str(tmp_path), "--regiostar", str(tmp_path),
                    "--mid-path", str(mid), "--baseline", str(baseline), "--output", str(output), *flags])

    assert json.loads((output / "household_report.json").read_text(encoding="utf-8")) == stage_report
    on = pd.read_parquet(output / "on.parquet")
    off = pd.read_parquet(output / "off.parquet")
    assert on.vehicle_id.tolist() == off.vehicle_id.tolist() == list("abcdef")
    for area in ("zgb", "braunschweig"):
        powers = pd.read_csv(output / f"{area}.csv")
        assert powers.before_kw.equals(powers.after_kw)
    if not flags:
        assert "owner_id" not in on and on.euro_class.equals(before.euro_class)
        assert not list(output.glob("*.pkl")) and not (output / "euro_comparison.json").exists()
        return
    expected = after if changed else before
    pd.testing.assert_frame_equal(off, before)
    pd.testing.assert_frame_equal(on, expected.astype({"household_id": float}))
    pd.testing.assert_frame_equal(pd.read_pickle(output / "full.pkl"),
                                  pd.concat([expected, default], ignore_index=True))
    pd.testing.assert_frame_equal(pd.read_pickle(output / "types.pkl"), types)
    summary = json.loads((output / "euro_comparison.json").read_text())
    assert summary["moved"] == summary["improvements"] == (2 if changed else 0)
    if variant_mode:
        assert summary["key_changes"] == (2 if variants else 0)
        assert summary["conflicts_before"] == 3 and summary["covered"] == 5
        assert summary["conflicts_after"] == (1 if variants else 3)
        assert summary["regressions"] == 0
        assert summary["by_period_source"]["assignment"]["key_changes"] == summary["key_changes"]
    assert "household.execute" in caplog.text


@pytest.mark.parametrize("mode", ["--compare-euro", "--compare-euro-variants"])
def test_euro_replay_requires_baseline_and_b29_before_reading_population(tmp_path, mode):
    args = [mode, "--output", str(tmp_path), "--mid-path", str(tmp_path),
            "--geo-root", str(tmp_path), "--regiostar", str(tmp_path), "--export", str(tmp_path)]
    with pytest.raises(ValueError, match="baseline"):
        fleet.main(args)
    baseline = tmp_path / "reviewed.parquet"
    _euro_cars().to_parquet(baseline)
    with pytest.raises(ValueError, match="B29"):
        fleet.main([*args, "--baseline", str(baseline), "--no-kba-emissions"])


@pytest.mark.parametrize("same_directory", [True, False])
def test_euro_replay_refuses_nonempty_output_before_loading_population(tmp_path, same_directory):
    baseline = tmp_path / "reviewed.parquet"
    _euro_cars().to_parquet(baseline)
    output = tmp_path if same_directory else tmp_path / "previous"
    output.mkdir(exist_ok=True)
    for name in (["full.pkl", "types.pkl"] if same_directory else ["notes.txt"]):
        (output / name).write_bytes(b"keep")
    originals = {p.name: p.read_bytes() for p in output.iterdir()}
    with pytest.raises(ValueError, match="empty"):
        fleet.main(["--compare-euro", "--baseline", str(baseline), "--output", str(output),
                    "--export", str(tmp_path), "--mid-path", str(tmp_path), "--geo-root", str(tmp_path),
                    "--regiostar", str(tmp_path)])
    assert {p.name: p.read_bytes() for p in output.iterdir()} == originals


@pytest.mark.parametrize("flags", [
    ["--compare-euro", "--report-only"], ["--compare-euro-variants", "--compare-euro"],
    ["--compare-euro-variants", "--no-cross-age-euro"], ["--compare-euro", "--no-euro-variant-exchange"],
])
def test_incompatible_euro_modes_are_rejected(tmp_path, flags):
    with pytest.raises(SystemExit) as exc:
        fleet.main([*flags, "--output", str(tmp_path), "--mid-path", str(tmp_path),
                    "--geo-root", str(tmp_path), "--regiostar", str(tmp_path), "--export", str(tmp_path)])
    assert exc.value.code == 2


def test_restore_original_municipality_across_boundary_geocoding_differences():
    homes = pd.DataFrame({"household_id": range(6), "number_of_cars": [1, 1, 1, 1, 1, 0],
                          "commune_id": ["03101000", "03101000", None, "03102000", "03102000", None]})
    cars = pd.DataFrame({"household_id": range(5), "kreis_ags5": [3101, 3101, 3101, 3102, 3102],
                         "gemeinde": ["A", "A", "A", "B", "B"]})
    codes = home_codes(homes, cars)
    assert codes.iloc[2] == "03101000"
    assert pd.isna(codes.iloc[5])
    cars.loc[2, "household_id"] = 1
    with pytest.raises(ValueError, match="counts"):
        home_codes(homes, cars)


def test_paired_population_excludes_routing_cars_and_preserves_every_household_count():
    homes = pd.DataFrame({"household_id": [1, 2], "number_of_cars": [2, 0]})
    frame = pd.DataFrame({"type_id": ["one", "two", "default_car"], "household_id": [1, 1, 1],
                          "vehicle_id": ["a", "b", "c"]})
    assert resident_cars(frame, homes).vehicle_id.tolist() == ["a", "b"]
    with pytest.raises(ValueError, match="counts"):
        resident_cars(frame.iloc[1:], homes)


def test_survey_comparison_weights_observations_and_suppresses_sparse_state_means():
    survey = pd.DataFrame({"H_ID": range(60), "BLAND": [3] * 10 + [5] * 50,
                           "A_KW": [80] * 30 + [110] * 30, "A_GEW": [2] * 30 + [1] * 30,
                           "powertrain": "petrol", "age_band": "under_5"})
    paired = pd.DataFrame({"powertrain": ["petrol", "petrol"], "age_band": "under_5",
                           "before_kw": [100, 110], "after_kw": [70, 110]})
    row = compare_cells(paired, survey).query("age_band == 'under_5'").iloc[0]
    assert row.de_kw == pytest.approx(90)
    assert row.de_high_pct == pytest.approx(100 / 3)
    assert pd.isna(row.ni_kw)
    assert row.before_high_pct == 100
    assert row.after_kw == pytest.approx(90)
    assert row.after_tv_pct == pytest.approx(100 / 6)


def test_survey_comparison_uses_each_arms_own_age_band():
    survey = pd.DataFrame(columns=["H_ID", "BLAND", "A_KW", "A_GEW", "powertrain", "age_band"])
    paired = pd.DataFrame({"powertrain": ["diesel", "diesel"], "age_band": ["5_to_9", "under_5"],
                           "before_age_band": ["under_5", "5_to_9"],
                           "before_kw": [105, 80], "after_kw": [81, 110]})
    row = compare_cells(paired, survey).query("age_band == 'under_5'").iloc[0]
    assert (row.before_kw, row.after_kw) == (105, 110)
