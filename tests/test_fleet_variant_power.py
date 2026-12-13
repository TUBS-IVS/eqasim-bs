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
