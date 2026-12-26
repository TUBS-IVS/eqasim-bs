"""Age-compatible model assignments in the household fleet."""

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.hsn_tsn import HsnTsnLookup
from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets


def test_reassign_after_final_age_preserves_district_model_packets(caplog):
    from braunschweig.synthesis.vehicles.model_age import match_models

    records = pd.DataFrame([
        ("VW", "0600", "OLD", "VW Golf I", 51, 69, 1600, "Diesel"),
        ("VW", "0603", "NEW", "VW Tiguan", 110, 150, 2000, "Diesel"),
        ("VW", "0603", "MID", "VW Passat", 90, 122, 2000, "Diesel"),
    ], columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"])
    lookup = HsnTsnLookup.from_frame(records)
    targets = VariantTargets({
        ("0600", "OLD", 51): Period(500, 1980, 1982, "engine"),
        ("0603", "NEW", 110): Period(30, 2020, 2024, "assignment"),
        ("0603", "MID", 90): Period(30, 2011, 2012, "generation"),
    }, {})
    fleet = pd.DataFrame({
        "vehicle_id": list("abcdefg"), "brand": "VW", "brand_source": list("1234567"),
        "powertrain_feasibility": list("ABCDEFG"), "powertrain": "diesel",
        "model": ["TIGUAN", "PASSAT", "GOLF", "GOLF", "TIGUAN", "GOLF", "UNKNOWN"],
        "segment": "example", "kreis_ags5": ["03101"] * 4 + ["03102", "03103", "03101"],
        "age_band": ["30_plus", "under_5", "10_to_14", "30_plus", "30_plus", "under_5", "30_plus"],
    }, index=[8, 2, 6, 9, 12, 14, 17])
    original = fleet.copy()
    with caplog.at_level(logging.INFO):
        result = match_models(fleet, targets, lookup, 1234)
    for col in ["model", "brand_source", "powertrain_feasibility"]:
        assert result[col].tolist() == fleet[col].iloc[[2, 0, 1, 3, 4, 5, 6]].tolist()
    pd.testing.assert_frame_equal(fleet, original)
    pd.testing.assert_frame_equal(result.iloc[:, 4:].drop(columns="model"), fleet.iloc[:, 4:].drop(columns="model"))
    pd.testing.assert_frame_equal(match_models(fleet.iloc[::-1], targets, lookup, 1234).iloc[::-1], result)
    assert "moved=3" in caplog.text and "unresolved=2" in caplog.text


def test_series_take_the_ages_of_their_registered_cars():
    from braunschweig.synthesis.vehicles.model_age import match_models

    # Cars in Germany of 2020 to 2024 and of 2015 to 2019: Golf 900 and 100, Polo 100 and 900, Up only new ones.
    types = [("Golf", "GNE", 900, 2020), ("Golf", "GOL", 100, 2015), ("Polo", "PNE", 100, 2020), ("Polo", "POL", 900, 2015),
             ("Up", "UNE", 500, 2020)]
    lookup = HsnTsnLookup.from_frame(pd.DataFrame(
        [("VW", "0603", tsn, f"VW {name}", 60, 82, 1000, "Benzin") for name, tsn, *_ in types],
        columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"]))
    periods = {("0603", tsn, 60): Period(stock, start, start + 4, "engine") for _, tsn, stock, start in types}
    # Every second car of every series is new, in a district with all series and in one with only the Golf.
    models = ["VW GOLF"] * 300 + ["VW POLO"] * 300 + ["VW UP"] * 100 + ["VW UNKNOWN"] * 10 + ["VW GOLF"] * 50
    fleet = pd.DataFrame({
        "vehicle_id": [f"car_{i}" for i in range(760)], "brand": "VW", "model": models, "brand_source": "kba_model",
        "powertrain_feasibility": "model_constrained", "powertrain": "petrol", "segment": "example",
        "kreis_ags5": ["03101"] * 710 + ["03102"] * 50, "age_band": ["under_5", "5_to_9"] * 380})
    report = {}
    result = match_models(fleet, VariantTargets(periods, {}, max_ratio=5.0), lookup, 1234, report=report)
    new = result[result.age_band.eq("under_5")].groupby(["kreis_ags5", "model"]).size()
    # The 350 new cars of the first district: all 100 Up, and x Golf with x (50 + x) = 81 (300 - x) (250 - x).
    assert new["03101", "VW UP"] == 100
    assert new["03101", "VW GOLF"] in (236, 237) and new["03101", "VW GOLF"] + new["03101", "VW POLO"] == 250
    assert new["03101", "VW UNKNOWN"] == 5 and new["03102", "VW GOLF"] == 25
    assert report["unresolved"] == 0 and report["exact"] == 750
    # The ages of the cars and the number of cars of every series in every district stay.
    pd.testing.assert_frame_equal(result.drop(columns="model"), fleet.drop(columns="model"))
    series = ["kreis_ags5", "model"]
    pd.testing.assert_series_equal(result.groupby(series).size(), fleet.groupby(series).size())
    backwards = match_models(fleet.iloc[::-1], VariantTargets(periods, {}, max_ratio=5.0), lookup, 1234)
    pd.testing.assert_frame_equal(backwards.iloc[::-1], result)


def test_transport_does_not_transfer_an_age_conflict_to_a_different_car():
    from braunschweig.synthesis.vehicles.model_age import _assign

    age = np.array([0, 1, 2, 2])
    masks = np.array([2, 2, 5, 4])
    np.testing.assert_array_equal(_assign(age, masks), age)


def test_transport_prefers_changing_labels_over_replacing_two_keys():
    from braunschweig.synthesis.vehicles.model_age import _assign

    # Keeping both labels would require two replacement keys. One is enough
    # if the first car takes the second label using its current key.
    current = np.array([0, 1])
    choices = np.array([3, 3])
    existing = np.array([2, 0])
    np.testing.assert_array_equal(_assign(current, choices, 2, preferred=existing), [1, 0])
    # No label exchange is necessary when a single replacement suffices.
    np.testing.assert_array_equal(_assign(current, choices, 2, preferred=np.array([0, 2])), current)


def test_fuel_evidence_uses_code_and_rating_and_is_optional(tmp_path):
    from scripts.build_fleet_variant_power import parse_dates

    fuels = {}
    parse_dates(["0603 BPH VW GOLF 2014-06-07 M1 AA 0025 110 1395 2 1 5 2000"], fuels)
    assert fuels == {("0603", "BPH", 110): "0025"}
    root = tmp_path / "braunschweig/kba"
    root.mkdir(parents=True)
    (root / "hsn_tsn_lookup.csv").write_text(
        "brand,hsn,tsn,model,power_kw,power_ps,displacement_ccm,fuel\n"
        "VW,0603,BPH,VW Golf VII 1.4 GTE Hybrid,110,150,1395,Benzin/Elektro\n"
        "VW,0603,AAA,VW Polo,111,151,1400,Benzin/Elektro\n")
    prior = HsnTsnLookup.from_data_path(tmp_path)
    assert prior._variants.fuel.tolist() == ["Benzin/Elektro"] * 2
    corrected = HsnTsnLookup.from_data_path(tmp_path, fuel_codes={**fuels, ("0603", "AAA", 110): "0025"})
    assert corrected._variants.fuel.tolist() == ["Benzin/Elektro Plug-in", "Benzin/Elektro"]
    with pytest.raises(ValueError, match="Conflicting"):
        parse_dates(["0603 BPH VW GOLF 2014-06-07 M1 AA 0008 110 1395 2 1 5 2000"], fuels)


def test_manufacturer_dates_do_not_extend_to_another_body_or_rating():
    from scripts.build_fleet_variant_power import reviewed_period

    assert reviewed_period("VW Golf VII Elektro", 100, 2016) == (2017, 2020, "engine")
    assert reviewed_period("VW Golf VII Elektro", 85, 2013) == (2014, 2016, "engine")
    assert reviewed_period("VW Golf VII 2.0 TDI Variant", 110, 2014) is None
    assert reviewed_period("Opel Corsa-D 1.3", 55, 2009) == (2009, 2014, "generation")
    assert reviewed_period("VW Polo III 1.4", 55, 2002) is None
    assert reviewed_period("VW Passat B7 2.0 TDI", 103, 2009) == (2010, 2014, "generation")


def test_basis_does_not_imply_documented_system_power(tmp_path):
    from braunschweig.synthesis.vehicles.power import attach_plug_in_power, PowerTargets

    path = tmp_path / "base.csv"
    path.write_text("hsn,tsn,powertrain,engine_power_kw,peak_power_kw,source_url\n"
                    "0603,BPH,phev,110,150,https://example.org/gte\n")
    frame = pd.DataFrame(dict(hsn="0603", tsn=["BPH", "NEW", "OLD", "ALT"],
                              powertrain=["phev", "bev", "hybrid", "petrol"],
                              engine_power_kw=[110, 89, 90, 85], hsn_tsn_match_tier="exact"))
    old = attach_plug_in_power(frame, path)
    disabled = attach_plug_in_power(frame, path, distinguish_hybrids=False, supplement=None)
    assert disabled.to_csv(index=False).encode() == old.to_csv(index=False).encode()
    assert old.engine_power_basis.tolist() == ["combustion", "", "", ""]
    new = attach_plug_in_power(frame, path, distinguish_hybrids=True)
    assert new.engine_power_basis.tolist() == ["combustion", "rated", "catalogue", ""]
    assert new.peak_power_kw.notna().tolist() == [True, False, False, False]
    weights = PowerTargets({("small", "all"): (0, 1, 0, 0, 0)}, separate_hybrid_power=True).weights_for(
        "small", "hybrid", np.array([80, 110]), np.ones(2, dtype=bool))
    assert weights.source == "catalogue_hybrid" and weights.cumulative_weights is None

    supplement = tmp_path / "extra.csv"
    supplement.write_text(path.read_text().splitlines()[0] + "\n"
                          "0603,OLD,hybrid,90,120,https://example.org/hybrid\n")
    enriched = attach_plug_in_power(frame, path, distinguish_hybrids=True, supplement=supplement)
    assert enriched.loc[2, "engine_power_basis"] == "combustion"
    assert enriched.loc[2, "peak_power_kw"] == 120
    with pytest.raises(ValueError, match="ambiguous"):
        attach_plug_in_power(frame, path, distinguish_hybrids=True, supplement=path)


def test_selected_maxima_and_ambiguous_keys_in_committed_supplement():
    from braunschweig.synthesis.vehicles import power

    root = Path(__file__).resolve().parents[1] / "eqasim-data/data/braunschweig/kba/derived"
    frame = pd.DataFrame([
        ("0603", "CNC", "phev", 110), ("0603", "CBP", "bev", 100),
        ("5013", "AOF", "hybrid", 112), ("1349", "AGH", "phev", 132),
        ("2228", "ABN", "hybrid", 116), ("0603", "CNC", "hybrid", 110),
    ], columns=["hsn", "tsn", "powertrain", "engine_power_kw"])
    frame["hsn_tsn_match_tier"] = "exact"
    result = power.attach_plug_in_power(frame, root / power.PLUG_IN_POWER_FILE,
                                        distinguish_hybrids=True, supplement=root / power.PLUG_IN_SUPPLEMENT)
    assert result.peak_power_kw.iloc[:3].tolist() == [180, 100, 135]
    assert result.peak_power_kw.iloc[3:].isna().all()
    assert result.peak_power_kw.notna().equals(result.peak_power_source.ne(""))
