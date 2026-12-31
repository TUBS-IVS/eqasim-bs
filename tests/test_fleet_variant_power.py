"""Regression checks for age-dependent engine draws within strict family matches."""

import json
import logging
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.hsn_tsn import HsnTsnLookup, attach_hsn_tsn
from braunschweig.synthesis.vehicles.power import PowerTargets
from braunschweig.synthesis.vehicles.variant_power import VariantTargets, Period, fit_classes
from scripts.build_fleet_variant_power import build_periods, parse_dates, survey_targets, period_for


def test_assignment_dates_are_not_observed_production_periods():
    dates = parse_dates([
        "0603 ANY VOLKSWAGEN VW Golf 2008-07-12 M1 AA 0001 118 1390 2 1 5 2000",
        "0600 478 VOLKSWAGEN VW Golf 1976-01-01 01 0200 0001 81 1577 2 1 5 1200",
    ])
    assert dates == {("0603", "ANY", 118): 2008, ("0600", "478", 81): 1976}
    assert period_for("VW Golf VI 1.4 TSI", 118, 2007) == (2008, 2012, "engine")
    assert period_for("VW Golf VI 1.4 TSI Cabrio", 118, 2011) == (2011, 2015, "assignment")
    assert period_for("VW Golf IV 1.4", 55, 1999) == (1999, 2003, "generation")
    assert period_for("Example", 60, None) is None


def test_sparse_age_cells_use_pooled_age_support_only(tmp_path):
    cars = pd.DataFrame({
        "H_ID": np.arange(1, 102), "A_ID": 1, "A_KW": [60] * 50 + [110] * 51,
        "A_PS": [82] * 50 + [150] * 51, "A_ANTRIEB": 1, "seg_kba": 3,
        "A_GEW": [2] * 50 + [1] * 51, "A_BAUJ": [2022] * 50 + [2010] * 50 + [9999],
    })
    path = tmp_path / "autos.csv"
    cars.to_csv(path, index=False)
    targets = survey_targets(path)
    assert len(targets) == 1
    assert targets[0]["age_band"] == "all"
    assert targets[0]["shares"] == pytest.approx([2 / 3, 0, 1 / 3, 0, 0])


def test_drive_age_margin_pools_observations_before_suppressing_sparse_bins(tmp_path):
    # Neither segment alone has 30 households in the upper class.
    path = tmp_path / "autos.csv"
    pd.DataFrame({
        "H_ID": np.arange(1, 121), "A_ID": 1, "A_KW": ([60] * 40 + [110] * 20) * 2,
        "A_PS": ([82] * 40 + [150] * 20) * 2, "A_ANTRIEB": 1, "seg_kba": [2] * 60 + [3] * 60,
        "A_GEW": ([1] * 40 + [3] * 20) * 2, "A_BAUJ": 2011,
    }).to_csv(path, index=False)
    rows = survey_targets(path)
    assert len(rows) == 1
    assert (rows[0]["segment"], rows[0]["powertrain"], rows[0]["age_band"]) == (
        "all", "petrol", "10_to_14")
    assert rows[0]["shares"] == pytest.approx([0.4, 0, 0.6, 0, 0])
    # Combining the samples into a single supported segment releases a mean.
    # One additional car contributes to that mean but cannot release a class.
    cars = pd.read_csv(path)
    cars["seg_kba"] = 3
    cars.loc[len(cars)] = dict(H_ID=121, A_ID=1, A_KW=150, A_PS=204, A_ANTRIEB=1,
                               seg_kba=3, A_GEW=1, A_BAUJ=2011)
    cars.to_csv(path, index=False)
    segment, = [r for r in survey_targets(path) if r["segment"] != "all" and r["age_band"] != "all"]
    assert segment["mean_kw"] == pytest.approx((80 * 60 + 120 * 110 + 150) / 201)
    assert segment["shares"] == pytest.approx([0.4, 0, 0.6, 0, 0])


def test_missing_age_margins_require_rebuild_only_when_enabled(tmp_path):
    path = tmp_path / "targets.json"
    cell = dict(segment="minis", powertrain="petrol", age_band="under_5", shares=[0.6, 0.4, 0, 0, 0])
    data = {"schema": 2, "periods": [["0603", "AAA", 60, 200, 2020, 2024, "engine"]],
            "fuel_codes": [["0603", "EEE", 30, "0025"]], "targets": [cell]}
    path.write_text(json.dumps(data))
    legacy = VariantTargets.read(path, model_age=True)
    with pytest.raises(ValueError, match="build_fleet_variant_power"):
        VariantTargets.read(path, model_age=True, age_margins=True)
    data["targets"].append(dict(cell, segment="all"))
    cell["mean_kw"] = 65.0
    path.write_text(json.dumps(data))
    disabled = VariantTargets.read(path, model_age=True, age_margins=False)
    assert legacy == disabled
    new = VariantTargets.read(path, model_age=True, age_margins=True)
    assert new.age_margins == {("petrol", "under_5"): tuple(cell["shares"])}
    assert new.segment_means == {("minis", "petrol", "under_5"): 65.0}
    cell["mean_kw"] = float("nan")
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="mean"):
        VariantTargets.read(path, model_age=True, age_margins=True)


def test_catalogue_join_requires_matching_kw_and_unique_specs(tmp_path):
    path = tmp_path / "lookup.csv"
    path.write_text("hsn,tsn,model,power_kw,fuel,displacement_ccm\n"
                    "0603,AAA,Example,77,Benzin,1200\n"
                    "0603,AAB,Example,90,Benzin,1390\n"
                    "0603,AAC,Another,75,Benzin,1200\n"
                    "0603,AAC,Another,75,Diesel,1300\n")
    stock = {("0603", tsn): 80 for tsn in ("AAA", "AAB", "AAC")}
    dates = {("0603", "AAA", 77): 2018, ("0603", "AAB", 88): 2015, ("0603", "AAC", 75): 2009}
    periods, audit = build_periods(path, stock, dates)
    assert periods == [("0603", "AAA", 77, 80, 2018, 2022, "assignment")]
    assert audit["ambiguous_rows"] == 2 and audit["no_period_or_rating"] == 1


def test_prior_counts_overlapping_years_and_truncates_at_reference_year():
    pool = SimpleNamespace(hsn=["0603", "0603"], tsn=["AAA", "AAB"], power_kw=[60, 75])
    target = VariantTargets({
        ("0603", "AAA", 60): Period(100, 2016, 2020, "assignment"),
        ("0603", "AAB", 75): Period(100, 2022, 2026, "assignment"),
    }, {})
    assert target.prior(pool, "under_5")[0] == pytest.approx([1 / 6, 5 / 6])
    assert VariantTargets({}, {}).prior(pool, "under_5") == (None, "no_stock_period")


def test_class_adjustment_preserves_family_totals_and_unsupported_bins():
    weights = np.array([[0.7, 0.1, 0.2], [0., 0.6, 0.4]])
    adjusted = fit_classes(weights, np.array([3, 1]), np.array([0.4, 0.6, 0]))
    assert adjusted.sum(axis=1) == pytest.approx([1, 1])
    assert adjusted[:, 2] == pytest.approx(weights[:, 2])
    assert adjusted[1, 0] == 0
    assert np.array([3, 1]) @ adjusted == pytest.approx([1.2, 1.8, 1], abs=1e-5)


def test_empty_fixed_class_does_not_create_regional_support():
    # One low-only family, no other cars. Regional high power is infeasible.
    weights = np.array([[1., 0.], [1., 0.], [0., 1.]])
    with np.errstate(divide="raise", invalid="raise"):
        adjusted = fit_classes(weights, np.array([20, 0, 0]), np.array([0.6, 0.4]))
    np.testing.assert_array_equal(adjusted, weights)


def test_drive_age_margin_preserves_fixed_families_and_reweights_complete_variants():
    # 200 fixed high-power cars in a different segment must count towards
    # the 50% target. The remaining 800 can choose between two classes.
    periods = {("0603", code, kw): Period(stock, 2010, 2014, "assignment")
               for code, kw, stock in [("AAA", 70, 3), ("AAB", 80, 1),
                                       ("AAC", 110, 4), ("AAD", 140, 1)]}
    adjustable = SimpleNamespace(hsn=["0603"] * 3, tsn=["AAA", "AAB", "AAC"],
                                 power_kw=np.array([70, 80, 110]))
    fixed = SimpleNamespace(hsn=["0603"], tsn=["AAD"], power_kw=np.array([140]))
    band = "10_to_14"
    groups = {("x", "petrol", band): {1: (adjustable, list(range(800)))},
              ("y", "petrol", band): {2: (fixed, list(range(800, 1000)))}}
    records = [dict(household_id=i, vehicle_id=str(i), powertrain="petrol") for i in range(1000)]
    shares = {("x", "petrol", band): (0, 0.2, 0.8, 0, 0),
              ("y", "petrol", band): (0, 0, 0.1, 0.9, 0)}
    margins = {("petrol", band): (0, 0.5, 0.3, 0.2, 0)}

    def draws(targets):
        sources = [""] * len(records)
        selected = np.zeros(len(records))
        for i, pool, j, _ in targets.draws(groups, records, 1234, sources, {}):
            selected[i] = pool.power_kw[j]
        assert np.all(selected > 0)
        return selected

    baseline = draws(VariantTargets(periods, shares))
    assert np.mean(baseline >= 100) == pytest.approx(0.84, abs=0.04)
    balanced = draws(VariantTargets(periods, shares, age_margins=margins))
    assert np.mean(balanced >= 100) == pytest.approx(0.50, abs=0.04)
    assert np.mean(balanced[balanced < 100] == 70) == pytest.approx(0.75, abs=0.055)
    assert np.all(balanced[800:] == 140)
    # The segment starts at 102.5 kW. The full correction would undershoot
    # its own observed 95 kW. Stop at that mean within sampling error.
    guarded = draws(VariantTargets(periods, shares, age_margins=margins,
                                   segment_means={("x", "petrol", band): 95.0}))
    assert guarded[:800].mean() == pytest.approx(95, abs=1.6)
    assert np.all(guarded[800:] == 140)
    assert np.array_equal(baseline, draws(VariantTargets(periods, shares, age_margins={
        ("diesel", band): margins["petrol", band]})))


def test_regional_margin_counts_unchanged_high_power_cars_outside_the_exact_pool():
    band = "10_to_14"
    rates = {"petrol": (0.4, 0.5)}
    periods = {("0603", code, kw): Period(100, 2010, 2014, "engine")
               for code, kw in [("AAA", 70), ("AAB", 110)]}
    pool = SimpleNamespace(hsn=["0603"] * 2, tsn=["AAA", "AAB"], power_kw=np.array([70, 110]))
    groups = {("x", "petrol", band): {1: (pool, list(range(800)))}}
    records = [dict(household_id=i, vehicle_id=str(i), powertrain="petrol") for i in range(1000)]
    shares = (0, 0.5, 0.5, 0, 0)
    targets = VariantTargets(periods, {("x", "petrol", band): shares},
                             age_margins={("petrol", band): shares})
    pairs = list(targets.draws(groups, records, 1234, [""] * 1000, rates,
                               regional_kw=np.full(1000, 110)))
    assert len(pairs) == 800
    # 200 fixed cars already clear the threshold. Only 200 more are needed.
    assert sum(j == 1 for _, _, _, j in pairs) == pytest.approx(200, abs=34)

    # A stock-only segment is about to replace its provisional 70 kW draw
    # with a 110 kW engine. Its full contribution must already be counted.
    fixed = SimpleNamespace(hsn=["0603"], tsn=["AAB"], power_kw=np.array([110]))
    groups["camper", "petrol", band] = {2: (fixed, list(range(800, 1000)))}
    pairs = list(targets.draws(groups, records, 1234, [""] * 1000, rates,
                               regional_kw=np.full(1000, 70)))
    assert sum(j == 1 for i, _, _, j in pairs if i < 800) == pytest.approx(200, abs=34)
    assert all(j is None for i, _, _, j in pairs if i >= 800)


def test_age_and_stock_reweight_whole_records_without_changing_off_path(caplog):
    records = pd.DataFrame([
        ("VW", "0600", "478", "VW Golf I GTI", 81, 110, 1577, "Benzin"),
        ("VW", "0603", "ANY", "VW Golf VI 1.4 TSI", 118, 160, 1390, "Benzin"),
        ("VW", "0603", "NEW", "VW Golf VIII", 110, 150, 1500, "Benzin"),
        ("VW", "0603", "NEW", "VW Golf VIII", 110, 150, 1500, "Benzin"),
        ("VW", "0603", "LOW", "VW Golf VIII", 80, 109, 1000, "Benzin"),
        ("VW", "0603", "BAD", "VW Golf VIII", 90, 122, 1600, "Diesel"),
    ], columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps",
                "displacement_ccm", "fuel"])
    fleet = pd.DataFrame({
        "brand": "VW", "model": "VW GOLF", "powertrain": "petrol", "segment": "kompaktklasse",
        "age_band": ["under_5"] * 1000 + ["10_to_14", "30_plus", "20_to_24"],
        "household_id": np.arange(1003), "vehicle_id": np.arange(1003).astype(str),
    })
    args = dict(lookup=HsnTsnLookup.from_frame(records, {("VW", "golf"): "kompaktklasse"}),
                random_seed=1234, strict_matching=True,
                power_targets=PowerTargets({("kompaktklasse", "all"): (0, 0.5, 0.5, 0, 0)}))
    periods = {
        ("0600", "478", 81): Period(5000, 1976, 1982, "engine"),
        ("0603", "ANY", 118): Period(10000, 2008, 2012, "engine"),
        ("0603", "NEW", 110): Period(30, 2020, 2024, "assignment"),
        ("0603", "LOW", 80): Period(70, 2020, 2024, "assignment"),
    }
    off = attach_hsn_tsn(fleet, **args)
    assert off.to_csv(index=False) == attach_hsn_tsn(fleet, variant_targets=None, **args).to_csv(index=False)
    with caplog.at_level(logging.INFO):
        stock = attach_hsn_tsn(fleet, variant_targets=VariantTargets(periods, {}), **args)
    assert stock.iloc[:1000].tsn.eq("NEW").mean() == pytest.approx(0.30, abs=0.045)
    assert set(stock.iloc[:1000].tsn) == {"NEW", "LOW"}
    assert stock.iloc[1000:1002].tsn.tolist() == ["ANY", "478"]
    assert stock.iloc[-1].tsn == off.iloc[-1].tsn
    assert "no_overlap" in stock.iloc[-1].power_source and "no_overlap" in caplog.text
    targets = VariantTargets(periods, {("kompaktklasse", "petrol", "under_5"): (0, 0.2, 0.8, 0, 0)})
    on = attach_hsn_tsn(fleet, variant_targets=targets, **args)
    assert on.iloc[:1000].tsn.eq("NEW").mean() == pytest.approx(0.80, abs=0.045)
    assert on.loc[on.tsn.eq("NEW"), "displacement_ccm"].eq(1500).all()
    pd.testing.assert_frame_equal(on[fleet.columns], fleet)
    assert on.fuel_detail.eq("Benzin").all()
    assert on.hsn_tsn_match_tier.eq("exact").all()
    # A regional adjustment is allowed only on shared support and when the
    # complete petrol stock moves closer to A7.2.
    args["power_targets"] = PowerTargets(args["power_targets"].shares, {"petrol": (0.50, 0.80)})
    regional = attach_hsn_tsn(fleet, variant_targets=targets, **args)
    assert regional.iloc[:1000].tsn.eq("NEW").mean() == pytest.approx(0.50, abs=0.045)
    assert regional.iloc[1000:].tsn.tolist() == on.iloc[1000:].tsn.tolist()
    args["power_targets"] = PowerTargets(args["power_targets"].shares, {"petrol": (0.50, 0.30)})
    rejected = attach_hsn_tsn(fleet, variant_targets=targets, **args)
    pd.testing.assert_frame_equal(rejected, on)


def _petrol_engines(types, series, age_band, max_ratio, *, shares=None, margins=None, **options):
    """Engines for 2,000 cars per series. ``types``: (series, tsn, kW, cars in Germany, first and last year)."""
    catalogue = pd.DataFrame([("VW", "0603", tsn, f"VW {name}", kw, 1.36 * kw, 1400, "Benzin") for name, tsn, kw, *_ in types],
                             columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"])
    cars = pd.DataFrame({"model": np.repeat([f"VW {name.upper()}" for name in series], 2000)})
    cars = cars.assign(brand="VW", powertrain="petrol", segment="x", age_band=age_band, euro_class="euro5",
                       household_id=cars.index, vehicle_id=cars.index.astype(str))
    targets = VariantTargets(
        {("0603", tsn, kw): Period(stock, start, end, "engine") for _, tsn, kw, stock, start, end in types},
        {("x", "petrol", age_band): shares} if shares else {},
        age_margins={("petrol", age_band): margins} if margins else {}, max_ratio=max_ratio)
    report = {}
    cars = attach_hsn_tsn(cars, lookup=HsnTsnLookup.from_frame(catalogue), random_seed=1234, strict_matching=True,
                          power_targets=PowerTargets({("x", "all"): (0, 0.5, 0.5, 0, 0)}), variant_targets=targets,
                          report=report, **options)
    return cars, report


@pytest.mark.parametrize("max_ratio, rare, common", [(None, 0.091, 0.909), (5.0, 0.05, 0.95)])
def test_the_survey_lifts_a_rare_type_only_up_to_the_limit(max_ratio, rare, common):
    # Half of the cars shall have 110 kW, says the survey over all segments. One Golf in 100 has it and every second Polo.
    # Without a limit both get the same factor on their odds. With it the Golf stops at five in 100 and the Polo has the rest.
    types = [("Golf", "GLO", 60, 990, 2020, 2024), ("Golf", "GHI", 110, 10, 2020, 2024),
             ("Polo", "PLO", 60, 500, 2020, 2024), ("Polo", "PHI", 110, 500, 2020, 2024)]
    cars, _ = _petrol_engines(types, ["Golf", "Polo"], "under_5", max_ratio, shares=(0.7, 0, 0.3, 0, 0),
                              margins=(0.5, 0, 0.5, 0, 0))
    strong = cars.engine_power_kw.eq(110).groupby(cars.model).mean()
    assert strong["VW GOLF"] == pytest.approx(rare, abs=0.015)
    assert strong["VW POLO"] == pytest.approx(common, abs=0.015)


def test_with_a_limit_a_car_from_years_without_a_type_gets_the_nearest_types():
    # 2020 to 2024. ONE and TWO were sold until 2019, the most common type until 2008.
    types = [("Golf", "OLD", 55, 10000, 2005, 2008), ("Golf", "ONE", 60, 900, 2016, 2019), ("Golf", "TWO", 110, 100, 2018, 2019)]
    cars, report = _petrol_engines(types, ["Golf"], "under_5", 5.0)
    assert cars.tsn.value_counts(normalize=True).to_dict() == pytest.approx({"ONE": 0.9, "TWO": 0.1}, abs=0.03)
    assert cars.power_source.str.startswith("stock_nearest").all()
    before, report_before = _petrol_engines(types, ["Golf"], "under_5", None)
    assert before.tsn.nunique() == 3 and before.power_source.eq("hsn_tsn_exact_no_overlap").all()
    assert report["variants"]["fallback"] == report_before["variants"]["fallback"] == 2000


def test_with_a_limit_the_euro_class_does_not_lead_to_a_rare_type():
    # Every car is Euro 5, but the common type is Euro 6. The Euro 5 type has one car in 100.
    types = [("Golf", "SIX", 110, 990, 2020, 2024), ("Golf", "FIV", 110, 10, 2020, 2024)]
    classes = {"supported_groups": lambda key, band: ("euro6d",) if key[1] == "SIX" else ("euro5",)}
    cars, report = _petrol_engines(types, ["Golf"], "under_5", None, **classes)
    assert cars.tsn.eq("FIV").all() and "too_rare" not in report["euro_choices"]
    cars, report = _petrol_engines(types, ["Golf"], "under_5", 5.0, **classes)
    drawn = int(cars.tsn.eq("FIV").sum())
    assert 0 < drawn < 40
    assert report["euro_choices"] == dict(compatible=drawn, replaced=0, unresolved=0, no_alternative=0, too_rare=2000 - drawn)


def test_input_rejects_duplicate_stock_keys_and_bad_shares(tmp_path):
    path = tmp_path / "targets.json"
    row = ["0603", "ANY", 118, 200, 2008, 2012, "engine"]
    data = {"schema": 1, "periods": [row, row], "targets": []}
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="period"):
        VariantTargets.read(path)
    data.update(periods=[row], targets=[dict(segment="x", powertrain="petrol", age_band="all",
                                             shares=[0, 0, -1, 2, 0])])
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="shares"):
        VariantTargets.read(path)
