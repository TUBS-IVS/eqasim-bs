"""Official fuels and same-rating Euro preferences on the strict engine path."""

import pandas as pd
import pytest

from braunschweig.data.kba.hsn_tsn import HsnTsnLookup, attach_hsn_tsn
from braunschweig.synthesis.vehicles import adac, model_age
from braunschweig.synthesis.vehicles.power import PowerTargets
from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets


def _catalogue(path, rows):
    root = path / "braunschweig/kba"
    (root / "derived").mkdir(parents=True)
    (root / "derived/kba_segment_model.csv").write_text("model,segment\nVW GOLF,compact\n")
    frame = pd.DataFrame(rows, columns=["tsn", "model", "fuel", "power_kw", "power_ps",
                                       "displacement_ccm"])
    frame.assign(brand="VW", hsn="0603").to_csv(root / "hsn_tsn_lookup.csv", index=False)


def _fleet(models, drive):
    cars = pd.DataFrame({"model": models, "powertrain": drive})
    return cars.assign(brand=cars.model.str.split().str[0], segment="compact", kreis_ags5="03101",
                       vehicle_id=cars.index.astype(str), household_id=cars.index,
                       age_band="under_5", euro_class="euro6", euro6_substage="not_applicable")


def _attach(cars, lookup, variants, *, regional_rates=None, **kwargs):
    targets = PowerTargets({("compact", "all"): (0, 0.5, 0.5, 0, 0)},
                           regional_rates=regional_rates or {},
                           separate_plug_in_power=True, separate_hybrid_power=True)
    return attach_hsn_tsn(cars, lookup=lookup, strict_matching=True, random_seed=1234,
                          power_targets=targets, variant_targets=variants, **kwargs)


def test_official_fuels_override_both_hybrid_inversions_and_quarantine_conflicts(tmp_path):
    hybrid, plug = "Benzin/Elektro", "Benzin/Elektro Plug-in"
    _catalogue(tmp_path, [
        ("HEV", "VW Golf", plug, 110, 150, 1400),
        ("PHE", "VW Golf", hybrid, 110, 150, 2000),
        ("BAD", "VW Golf", hybrid, 110, 150, 1400),
        ("MIX", "VW Golf", plug, 110, 150, 1400),
        ("TXT", "VW Golf PHEV", hybrid, 110, 150, 1400),
        ("LEG", "VW Polo", "Benzin", 90, 122, 1200),
    ])
    b26 = {("0603", "BAD", 110): "0008", ("0603", "HEV", 110): "0008",
           ("0603", "LEG", 90): "0015"}
    b29 = {("0603", "BAD", 110): {"0025": ("36AP",)},
           ("0603", "MIX", 110): {"0025": ("36AP",), "0026": ("36DG",)},
           ("0603", "HEV", 110): {"0008": ("36AP",)},
           ("0603", "PHE", 110): {"0026": ("36DG", "36AP")},
           ("0603", "LEG", 122): {"0002": ("36AP",)}}
    lookup = HsnTsnLookup.from_data_path(tmp_path, fuel_codes=b26, emissions=b29)
    assert lookup.original_fuels["0603", "HEV", 110] == plug
    assert lookup.original_fuels["0603", "PHE", 110] == hybrid
    assert set(lookup.fuel_conflicts) == {("0603", "MIX", 110), ("0603", "BAD", 110)}
    assert lookup._variants.set_index("tsn").fuel.to_dict() == {
        "HEV": hybrid, "PHE": "Diesel/Elektro Plug-in", "TXT": hybrid, "LEG": "Wasserstoff/Elektro"}

    cars = _fleet(["VW GOLF", "VW UNKNOWN", "OTHER", "OTHER"] * 2,
                  ["hybrid"] * 4 + ["phev"] * 4)
    cars.loc[[3, 7], "segment"] = "other"
    result = _attach(cars, lookup, VariantTargets({}, {}))
    assert result.hsn_tsn_match_tier.tolist() == ["exact", "brand", "segment", "global"] * 2
    assert result.tsn.tolist() == ["HEV"] * 4 + ["PHE"] * 4
    assert result.fuel_detail.tolist() == [hybrid] * 4 + ["Diesel/Elektro Plug-in"] * 4
    original = HsnTsnLookup.from_data_path(tmp_path, fuel_codes=b26)
    off = HsnTsnLookup.from_data_path(tmp_path, fuel_codes=b26, emissions=None)
    assert original._variants.fuel.tolist() == [hybrid, hybrid, hybrid, plug, hybrid, "Wasserstoff/Elektro"]
    assert _attach(cars, original, VariantTargets({}, {})).to_csv().encode() == (
        _attach(cars, off, VariantTargets({}, {}), supported_groups=None).to_csv().encode())


def test_catalogue_kw_and_fuel_are_distinct_from_ps_and_generic_gas(tmp_path):
    fuels = {"0001": ("petrol", "Benzin"), "0002": ("diesel", "Diesel"),
             "0004": ("bev", "Elektro"), "0005": ("gas", "Autogas"),
             "0006": ("gas", "Benzin/Autogas"), "0007": ("gas", "Benzin/Erdgas"),
             "0009": ("gas", "Erdgas"), "0010": ("hybrid", "Diesel/Elektro"),
             "0023": ("petrol", "Benzin/Alkohol")}
    rows = [(code[1:], "VW Model" + code, "Benzin/Elektro", 80, 109, 1200) for code in fuels]
    _catalogue(tmp_path, rows)
    b29 = {("0603", code[1:], 80): {code: ("36AP",)} for code in fuels}
    b29["0603", "001", 109] = {"0025": ("36DG",)}
    lookup = HsnTsnLookup.from_data_path(tmp_path, fuel_codes={}, emissions=b29)
    cars = _fleet([r[1] for r in rows], [drive for drive, _ in fuels.values()])
    result = _attach(cars, lookup, VariantTargets({}, {}))
    assert result.hsn_tsn_match_tier.eq("exact").all()
    assert result.fuel_detail.tolist() == [label for _, label in fuels.values()]
    assert result.tsn.tolist() == [code[1:] for code in fuels]


def test_monofuel_gas_remains_eligible_for_weak_power_conditioning(tmp_path):
    _catalogue(tmp_path, [
        ("LOW", "VW Golf", "Benzin/Erdgas", 90, 122, 1400),
        ("HI1", "VW Golf", "Benzin/Erdgas", 110, 150, 2000),
        ("HI2", "VW Golf", "Benzin/Erdgas", 120, 163, 2000),
    ])
    b29 = {("0603", tsn, kw): {"0009": ("36AP",)}
           for tsn, kw in [("LOW", 90), ("HI1", 110), ("HI2", 120)]}
    lookup = HsnTsnLookup.from_data_path(tmp_path, emissions=b29)
    cars = _fleet(["VW UNKNOWN", "OTHER"], "gas")
    result = _attach(cars, lookup, VariantTargets({}, {}))
    assert result.hsn_tsn_match_tier.tolist() == ["brand", "segment"]
    assert result.fuel_detail.eq("Erdgas").all()
    assert result.power_source.eq("mid_segment").all()


@pytest.mark.parametrize("drive,petrol,diesel", [("phev", "0025", "0026"), ("hybrid", "0008", "0010")])
def test_model_assignment_and_draw_use_both_dated_fuels_by_stock(tmp_path, drive, petrol, diesel):
    _catalogue(tmp_path, [
        ("PET", "VW Golf", "Benzin", 90, 122, 1400),
        ("DSL", "VW Golf", "Diesel", 110, 150, 2000),
        ("OLD", "VW Polo", "Benzin", 75, 102, 1200),
    ])
    periods = {("0603", "PET", 90): Period(100, 2010, 2014, "engine"),
               ("0603", "DSL", 110): Period(300, 2021, 2024, "assignment"),
               ("0603", "OLD", 75): Period(100, 2010, 2014, "engine")}
    b29 = {key: {code: ("36AP",)} for key, code in zip(periods, (petrol, diesel, petrol))}
    lookup = HsnTsnLookup.from_data_path(tmp_path, emissions=b29)
    cars = _fleet(["VW GOLF", "VW POLO"], drive)
    cars.loc[0, "age_band"] = "10_to_14"
    targets = VariantTargets(periods, {})
    matched = model_age.match_models(cars, targets, lookup, 1234)
    assert matched.model.tolist() == ["VW POLO", "VW GOLF"]
    assert _attach(matched, lookup, targets).tsn.tolist() == ["OLD", "DSL"]

    periods["0603", "PET", 90] = Period(100, 2020, 2024, "engine")
    fleet = _fleet(["VW GOLF"] * 256, drive)
    out = _attach(fleet, lookup, targets)
    assert out.tsn.eq("DSL").mean() == pytest.approx(0.75, abs=0.08)
    assert out.fuel_detail.str.startswith("Diesel/").equals(out.tsn.eq("DSL"))
    pd.testing.assert_frame_equal(out, _attach(fleet.iloc[::-1], lookup, targets).iloc[::-1])


def test_undated_family_keeps_legacy_fallback_without_inferring_fuel_mix_from_rows(tmp_path, caplog):
    _catalogue(tmp_path, [
        ("PET", "VW Golf", "Benzin/Elektro Plug-in", 90, 122, 1400),
        ("DSL", "VW Golf", "Diesel/Elektro Plug-in", 110, 150, 2000),
    ])
    fleet = _fleet(["VW GOLF"] * 8, "phev")
    variants = VariantTargets({("0603", "DSL", 110): Period(300, 2010, 2014, "engine")}, {})
    old = _attach(fleet, HsnTsnLookup.from_data_path(tmp_path), variants)
    mixed = _attach(fleet, HsnTsnLookup.from_data_path(tmp_path, emissions={}), variants)
    assert mixed.power_source.eq("hsn_tsn_exact_no_overlap").all()
    pd.testing.assert_frame_equal(mixed.drop(columns="power_source"), old.drop(columns="power_source"))
    assert "phev" in caplog.text and "undated=8" in caplog.text


def test_euro_conflict_moves_whole_dated_row_with_same_kw_and_stock_weights(tmp_path):
    _catalogue(tmp_path, [
        ("BAD", "VW Golf", "Diesel", 110, 150, 2000),
        ("ONE", "VW Golf", "Benzin", 110, 149, 1800),
        ("TWO", "VW Golf", "Diesel", 110, 150, 1900),
        ("OLD", "VW Golf", "Diesel", 110, 150, 2200),
        ("LOW", "VW Golf", "Diesel", 80, 109, 1600),
        ("OUT", "VW Polo", "Diesel", 110, 150, 1950),
        ("GAS", "VW Golf", "Benzin", 110, 150, 1450),
    ])
    one = ("0603", "ONE", 110)
    periods = {("0603", "BAD", 110): Period(180, 2020, 2024, "engine"),
               one: Period(30, 2015, 2019, "assignment"),
               ("0603", "TWO", 110): Period(15, 2020, 2024, "generation"),
               ("0603", "OLD", 110): Period(10000, 2010, 2014, "engine"),
               ("0603", "LOW", 80): Period(50, 2020, 2024, "engine"),
               ("0603", "OUT", 110): Period(10000, 2020, 2024, "engine"),
               ("0603", "GAS", 110): Period(10000, 2020, 2024, "engine")}
    lookup = HsnTsnLookup.from_data_path(tmp_path, emissions={one: {"0002": ("36AP",)}})
    page = dict(keys=["0603/ONE"], brand="VW", model="Golf", drive="diesel", rated=110,
                maximum=None, start="2021-01", end="2021-12", ccm=1800, accessed="2026-12-13",
                url="https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/vw/golf/i/123/",
                sha256="a" * 64)
    refs = adac.match_pages([page], lookup._variants, 2024, periods)
    assert refs.years == {one: {2021}}
    variants = VariantTargets(periods, {("compact", "diesel", "under_5"): (0, 0.5, 0.5, 0, 0)},
                              adac_years=refs.years)
    rates = {"diesel": (0.8, 0.5)}
    cars = _fleet(["VW GOLF"] * 400, "diesel").assign(euro6_substage="euro6d")
    old = _attach(cars, lookup, variants, regional_rates=rates)

    def support(key, band):
        assert type(key[2]) is int and band == "under_5"
        assert key[1] in {"BAD", "ONE", "TWO", "LOW"}
        return ("euro6ab",) if key[1] in {"BAD", "LOW"} else ("euro6dtemp", "euro6d")

    report = {}
    new = _attach(cars, lookup, variants, regional_rates=rates, supported_groups=support, report=report)
    moved = old.tsn.eq("BAD")
    assert moved.sum() > 200 and old.tsn.eq("LOW").any()
    assert report["euro_choices"]["replaced"] == moved.sum()
    assert sum(report["euro_choices"].values()) == len(cars)
    pd.testing.assert_frame_equal(new[~moved], old[~moved])
    pd.testing.assert_series_equal(new.engine_power_kw, old.engine_power_kw)
    # ONE contributes 30 / 6 = 5 cars through the ADAC year, TWO contributes 15.
    assert new[moved].tsn.eq("ONE").mean() == pytest.approx(0.25, abs=0.07)
    assert set(zip(new[moved].tsn, new[moved].engine_power_ps, new[moved].displacement_ccm,
                   new[moved].power_source)) == {
        ("ONE", 149, 1800, "mid_age_adac"), ("TWO", 150, 1900, "mid_age_generation")}
    reverse = _attach(cars.iloc[::-1], lookup, variants, regional_rates=rates, supported_groups=support)
    pd.testing.assert_frame_equal(new, reverse.iloc[::-1])


def test_weak_undated_and_electrified_draws_and_missing_evidence_are_frozen(tmp_path):
    _catalogue(tmp_path, [
        ("ICE", "VW Golf", "Benzin", 90, 122, 1400),
        ("ALT", "VW Golf", "Benzin", 90, 122, 1450),
        ("HYB", "VW Golf", "Benzin/Elektro", 90, 122, 1300),
        ("OLD", "VW Polo", "Benzin", 90, 122, 1200),
    ])
    lookup = HsnTsnLookup.from_data_path(tmp_path, emissions={})
    variants = VariantTargets({("0603", tsn, 90): Period(1, 2020, 2024, "engine")
                               for tsn in ("ICE", "ALT", "HYB")}, {})
    cars = _fleet(["VW UNKNOWN", "OTHER", "VW POLO", "VW GOLF", "VW GOLF"],
                  ["petrol"] * 3 + ["hybrid", "petrol"])
    cars.loc[:3, "age_band"] = "5_to_9"
    cars.loc[3, "age_band"] = "under_5"
    cars.loc[4, "euro_class"] = "euro5"
    old = _attach(cars, lookup, variants)
    assert old.hsn_tsn_match_tier.tolist() == ["brand", "segment", "exact", "exact", "exact"]
    calls = []

    def support(key, band):
        calls.append((key, band))
        return () if key[1] == old.tsn.iat[4] else ("euro5",)

    new = _attach(cars, lookup, variants, supported_groups=support)
    pd.testing.assert_frame_equal(new, old)
    assert calls == [(("0603", old.tsn.iat[4], 90), "under_5")]
