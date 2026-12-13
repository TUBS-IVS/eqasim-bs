"""Tests for exact/model tier variant-pool drawing (Task 4).

Verifies that the exact and model match tiers draw per-vehicle engine attributes
from a variant pool rather than returning the identical deterministic median
record for every vehicle. Within-group engine variance is thereby restored while
the pool median is preserved as the central value.
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import numpy as np
import pandas as pd
import pytest

H = pytest.importorskip("braunschweig.data.kba.hsn_tsn")


def _frame():
    # One brand+family+fuel group with 3 distinct power values -> median 100 kW.
    return pd.DataFrame({
        "brand": ["VW"] * 3,
        "hsn": ["0603"] * 3,
        "tsn": ["A", "B", "C"],
        "model": ["VW GOLF"] * 3,
        "power_ps": [110, 150, 190],
        "power_kw": [80, 100, 120],
        "displacement_ccm": [1400, 1600, 1800],
        "fuel": ["petrol"] * 3,
    })


def test_exact_model_tiers_are_pooled_not_median():
    lk = H.HsnTsnLookup.from_frame(_frame())
    assert "exact" in H._POOLED_TIERS and "model" in H._POOLED_TIERS
    pool = lk.get_model_pool("VW", "golf", "petrol")
    assert pool is not None and len(pool.power_kw) == 3
    # Pool median preserved as the old deterministic value.
    assert float(np.median(pool.power_kw)) == 100.0


def test_pool_draw_varies(monkeypatch):
    lk = H.HsnTsnLookup.from_frame(_frame())
    rng = np.random.default_rng(0)
    vals = {H._draw_record(lk.get_model_pool("VW", "golf", "petrol"), rng).power_kw
            for _ in range(50)}
    assert len(vals) > 1   # not a single clone


def _catalogue(rows):
    variants = pd.DataFrame(rows, columns=["brand", "model", "fuel", "tsn"])
    return H.HsnTsnLookup.from_frame(variants.assign(
        hsn="0001", power_kw=80 + variants.index, power_ps=109 + variants.index,
        displacement_ccm=np.where(variants.fuel.eq("Elektro"), 0, 1600),
    ))


def test_strict_matching_distinguishes_models_and_keeps_unrelated_draws():
    # Distinct KBA models can have identical first tokens. A new singleton
    # pool must not shift the random draws of the following cars.
    cases = [
        ("TESLA MODEL 3", "Tesla", "Tesla Model 3 Allrad"),
        ("TESLA MODEL Y", "Tesla", "Tesla Model Y"),
        ("TESLA MODEL X", "Tesla", "Tesla Model X Plaid"),
        ("TESLA MODEL S", "Tesla", "Tesla Model S"),
        ("SEAT BORN", "Cupra", "Cupra Born VZ"),
        ("SEAT TAVASCAN", "Cupra", "Cupra Tavascan"),
        ("SEAT MII", "Seat", "Seat M II Electric"),
        ("BMW I3", "BMW", "BMW I 3, I 3 S Elektro"),
        ("BMW IX", "BMW", "BMW I X X-drive 45"),
        ("KIA EV6", "Kia", "Kia EV 6 GT AWD"),
        ("KIA EV3", "Kia", "Kia EV 3"),
        ("VOLVO EX30", "Volvo", "Volvo EX 30"),
        ("VOLVO EX90", "Volvo", "Volvo EX 90 AWD"),
        ("HYUNDAI IONIQ", "Hyundai", "Hyundai Ioniq Electric"),
        ("HYUNDAI IONIQ5", "Hyundai", "Hyundai Ioniq 5 N"),
        ("BYD DOLPHIN", "BYD", "BYD Dolphin"),
        ("BYD DOLPHIN SURF", "BYD", "BYD Dolphin Surf"),
        ("VW ID. BUZZ", "VW", "VW ID.Buzz Pro"),
        ("SMART 1", "Smart", "Smart #1"),
        ("RENAULT R5", "Renault", "Renault 5 E-Tech Electric"),
    ]
    variants = [(b, m, "Elektro", str(i)) for i, (_, b, m) in enumerate(cases)]
    variants += [("BMW", "BMW IX 3 75 S-DRIVE", "Elektro", "IX3"),
                 ("VW", "VW ID.3 Pro", "Elektro", "P"),
                 ("VW", "VW ID.3 GTX", "Elektro", "G")]
    lookup = _catalogue(variants)
    cars = pd.DataFrame({"model": [name for name, _, _ in cases] + ["VW ID.3"] * 8})
    cars["brand"] = cars.model.str.split().str[0]
    cars["powertrain"] = "bev"
    off = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234)
    on = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=True)
    assert on.tsn.iloc[:len(cases)].tolist() == [str(i) for i in range(len(cases))]
    assert on.hsn_tsn_match_tier.eq("exact").all()
    pd.testing.assert_frame_equal(on.tail(8), off.tail(8))
    explicit_off = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=False)
    assert explicit_off.to_csv(index=False) == off.to_csv(index=False)


def test_strict_matching_uses_actual_fuel_and_does_not_promote_wrong_models():
    from braunschweig.synthesis.vehicles.power import PowerTargets

    plug = "Benzin/Elektro Plug-in"
    diesel_plug = "Diesel/Elektro Plug-in"
    lookup = _catalogue([
        ("Seat", "Seat Leon", plug, "LEO"),
        ("Cupra", "Cupra Formentor 1.5 TSI", plug, "FOR"),
        ("Mercedes-Benz", "Mercedes-Benz AMG GLE 53", plug, "GLE"),
        ("Mercedes-Benz", "Mercedes-Benz AMG GT 63", plug, "GT"),
        ("Mercedes-Benz", "Mercedes-Benz E 300", diesel_plug, "E"),
        ("Lynk-Co", "Lynk & Co 08 1.5 PHEV", plug, "08"),
        ("Lynk-Co", "Lynk & Co 01 1.5 Plug-in-Hybrid", plug, "01"),
        ("Audi", "Audi Q3 2.0", "Diesel", "TDI"),
        ("Audi", "Audi Q 3 1.5 TFSI E-Hybrid", plug, "Q3"),
        ("Audi", "Audi Q8", "Benzin/Elektro", "HEV"),
        ("VW", "VW Golf", "Benzin", "ICE"),
        ("VW", "VW Golf TGI", "Benzin/Erdgas", "CNG"),
        ("VW", "VW ID.3", "Elektro", "ID3"),
    ])
    cases = [
        ("SEAT FORMENTOR", "phev", "FOR", plug, "exact"),
        ("MERCEDES AMG GT", "phev", "GT", plug, "exact"),
        ("MERCEDES E-KLASSE", "phev", "E", diesel_plug, "exact"),
        ("LYNK & CO 01", "phev", "01", plug, "exact"),
        ("AUDI Q3", "phev", "Q3", plug, "exact"),
        ("AUDI Q8", "phev", "Q3", plug, "brand"),
        ("VW GOLF", "gas", "CNG", "Benzin/Erdgas", "exact"),
        ("VW GOLF", "bev", "ID3", "Elektro", "brand"),
        ("AUDI Q8", "bev", "ID3", "Elektro", "global"),
    ]
    cars = pd.DataFrame([(m.split()[0], m, p) for m, p, *_ in cases],
                        columns=["brand", "model", "powertrain"])
    cars = cars.assign(segment="suv", household_id=cars.index, vehicle_id=cars.index)
    targets = PowerTargets({("suv", "all"): (0, 1, 0, 0, 0)})
    out = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234,
                           strict_matching=True, power_targets=targets)
    assert list(zip(out.tsn, out.fuel_detail, out.hsn_tsn_match_tier)) == [
        (tsn, fuel, tier) for _, _, tsn, fuel, tier in cases
    ]
    assert out.power_source.eq("hsn_tsn_exact").equals(out.hsn_tsn_match_tier.eq("exact"))
    pd.testing.assert_frame_equal(out[cars.columns], cars)


def test_strict_matching_rejects_catalogue_without_compatible_fuel():
    lookup = _catalogue([("VW", "VW Golf", "Benzin/Elektro", "HEV")])
    cars = pd.DataFrame([{"brand": "VW", "model": "VW GOLF", "powertrain": "phev"}])
    with pytest.raises(ValueError, match="phev"):
        H.attach_hsn_tsn(cars, lookup=lookup, strict_matching=True)


def test_unclassified_drive_does_not_acquire_a_compatible_power_pool():
    from braunschweig.synthesis.vehicles.power import PowerTargets

    lookup = _catalogue([("VW", "VW Golf", "Benzin", "ICE")])
    cars = pd.DataFrame([{"brand": "VW", "model": "VW UNKNOWN", "powertrain": "other",
                          "vehicle_id": "v", "household_id": 1, "segment": "compact"}])
    targets = PowerTargets({("compact", "all"): (0, 1, 0, 0, 0)})
    out = H.attach_hsn_tsn(cars, lookup=lookup, strict_matching=True, power_targets=targets)
    assert out.power_source.tolist() == ["legacy_no_compatible_pool"]


def test_strict_matching_distinguishes_body_styles_and_historical_codes():
    plug = "Benzin/Elektro Plug-in"
    lookup = _catalogue([
        ("BMW", "BMW 700 CS", "Benzin", "700"),
        ("BMW", "BMW 730 I", "Benzin", "730"),
        ("Mercedes-Benz", "Mercedes-Benz E 300 E T", plug, "BQI"),
        ("Mercedes-Benz", "Mercedes-Benz E 200 Coupe", "Benzin", "COU"),
        ("Mercedes-Benz", "Mercedes-Benz E 200 T", "Benzin", "EST"),
        ("Land Rover", "Land Rover Discovery Sports P270E", plug, "AMP"),
        ("Land Rover", "Land Rover Discovery 2.0 TD Sport", "Diesel", "DSP"),
        ("Land Rover", "Land Rover Discovery 2.0 TD", "Diesel", "DIS"),
        ("Land Rover", "Land Rover Range Rover 4.4 TD Sport", "Diesel", "RRS"),
        ("Land Rover", "Land Rover Range Rover 4.4 TD", "Diesel", "RNG"),
        ("Land Rover", "Land Rover Range Rover Velar 2.0 D", "Diesel", "VEL"),
        ("Land Rover", "Land Rover Evoque P300 E", plug, "EVO"),
    ])
    cars = pd.DataFrame([
        ("BMW 7ER", "petrol"), ("MERCEDES E-KLASSE COUPE", "petrol"),
        ("LAND ROVER DISCOVERY SPORT", "diesel"), ("LAND ROVER DISCOVERY SPORT", "phev"),
        ("LAND ROVER RANGE ROVER", "diesel"), ("LAND ROVER RANGE ROVER SPORT", "diesel"),
        ("LAND ROVER RANGE ROVER VELAR", "diesel"), ("LAND ROVER RANGE ROVER EVOQUE", "phev"),
        ("MERCEDES E-KLASSE COUPE", "phev"), ("LAND ROVER DISCOVERY", "phev"),
    ], columns=["model", "powertrain"])
    cars["brand"] = cars.model.str.split().str[0]
    out = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=True)
    assert out.tsn.iloc[:8].tolist() == ["730", "COU", "DSP", "AMP", "RNG", "RRS", "VEL", "EVO"]
    assert out.hsn_tsn_match_tier.tolist() == ["exact"] * 8 + ["brand"] * 2


def test_strict_hybrid_pools_exclude_explicit_plug_ins_even_on_fallback():
    lookup = _catalogue([
        ("VW", "VW Golf VIII 1.4 TSI PHEV", "Benzin/Elektro", "CLB"),
        ("VW", "VW Golf VIII mild hybrid", "Benzin/Elektro", "MHE"),
        ("Kia", "Kia Sorento 1.6 T Plug-in-Hybrid", "Benzin/Elektro", "ABJ"),
    ])
    cars = pd.DataFrame({"model": ["VW GOLF", "VW UNKNOWN", "KIA SORENTO", "SONSTIGE"] * 6})
    cars["brand"] = cars.model.str.split().str[0]
    cars["powertrain"] = "hybrid"
    out = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=True)
    assert out.tsn.eq("MHE").all()
    assert out.hsn_tsn_match_tier.tolist() == ["exact", "brand", "global", "global"] * 6


def test_strict_family_keeps_both_compact_and_split_catalogue_spellings():
    lookup = _catalogue([
        ("BMW", "BMW I5 eDrive40", "Elektro", "OLD"),
        ("BMW", "BMW I 5 M60", "Elektro", "NEW"),
        ("BMW", "BMW I 7 xDrive60", "Elektro", "I7"),
    ])
    cars = pd.DataFrame([{"brand": "BMW", "model": "BMW I5", "powertrain": "bev"}] * 16)
    strict = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=True)
    assert set(strict.tsn) == {"OLD", "NEW"}


def test_strict_mixed_fallback_reports_the_drawn_variants_fuel():
    # The unclassified drive has no known fuel. Report the donor row's fuel
    # instead of copying the most frequent label of the mixed pool.
    lookup = _catalogue([
        ("VW", "VW Golf", "Benzin", "PET"),
        ("VW", "VW Passat", "Diesel", "DSL"),
    ])
    cars = pd.DataFrame([{"brand": "SONSTIGE", "model": "SONSTIGE", "powertrain": "other"}] * 8)
    prior = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234)
    strict = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=True)
    pd.testing.assert_series_equal(strict.tsn, prior.tsn)
    assert set(zip(strict.tsn, strict.fuel_detail)) == {("PET", "Benzin"), ("DSL", "Diesel")}


def test_strict_bmw_series_requires_three_digits_and_a_compatible_fuel():
    plug = "Benzin/Elektro Plug-in"
    lookup = _catalogue([
        ("BMW", "BMW 320 D", "Diesel", "320"),
        ("BMW", "BMW 530 E Touring", plug, "530"),
        ("BMW", "BMW 550 E X-drive", plug, "550"),
        ("BMW", "BMW X 3 30 E X-drive", plug, "X3"),
        ("BMW", "BMW I 3 Elektro", "Elektro", "I3"),
        ("BMW", "BMW 2002", "Benzin", "OLD"),
        ("BMW", "BMW 220 I", "Benzin", "220"),
    ])
    cars = pd.DataFrame([
        ("BMW 3ER", "diesel"), ("BMW X3", "phev"), ("BMW I3", "bev"),
        ("BMW 2ER", "petrol"), ("BMW 5ER", "phev"), ("BMW 3ER", "phev"),
    ], columns=["model", "powertrain"]).assign(brand="BMW")
    out = H.attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, strict_matching=True)
    assert out.hsn_tsn_match_tier.tolist() == ["exact"] * 5 + ["brand"]
    assert out.tsn.iloc[:4].tolist() == ["320", "X3", "I3", "220"]
    assert out.tsn.iloc[4] in {"530", "550"}
    assert out.fuel_detail.iloc[5] == plug
