import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.hsn_tsn import HsnTsnLookup, attach_hsn_tsn


def test_weak_matches_reweight_whole_compatible_records_without_shifting_legacy_rng():
    from braunschweig.synthesis.vehicles.power import PowerTargets

    variants = pd.DataFrame([
        ("VW", "0603", "LOW", "VW GOLF", 60, 82, 1200, "Benzin"),
        ("VW", "0603", "HI1", "VW GOLF", 110, 150, 1800, "Benzin"),
        ("VW", "0603", "HI2", "VW GOLF", 115, 156, 1900, "Benzin"),
        ("VW", "0603", "DS", "VW GOLF", 110, 150, 2100, "Diesel"),
    ], columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps",
                "displacement_ccm", "fuel"])
    lookup = HsnTsnLookup.from_frame(variants, {("VW", "golf"): "kompaktklasse"})
    cases = [
        ("VW", "VW UNKNOWN", "petrol", "kompaktklasse", "brand"),
        ("VW", "VW GOLF", "petrol", "kompaktklasse", "exact"),
        ("ABSENT", "ABSENT X", "petrol", "kompaktklasse", "segment"),
        ("VW", "VW GOLF", "hybrid", "kompaktklasse", "model"),
        ("VW", "VW UNKNOWN", "hybrid", "kompaktklasse", "brand"),
        ("ABSENT", "ABSENT X", "petrol", "kleinwagen", "global"),
    ]
    fleet = pd.DataFrame(cases * 300, columns=["brand", "model", "powertrain", "segment", "expected_tier"])
    fleet["household_id"] = fleet.index // 2
    fleet["vehicle_id"] = fleet.index.astype(str)
    fleet["type_id"] = "untouched_type"
    fleet["hbefa_tech"] = "untouched_technology"

    targets = PowerTargets({
        ("kompaktklasse", "petrol"): (0.85, 0.0, 0.10, 0.05, 0.0),
        ("kompaktklasse", "all"): (0.85, 0.0, 0.10, 0.05, 0.0),
        ("kleinwagen", "all"): (0.85, 0.0, 0.10, 0.05, 0.0),
    })
    off = attach_hsn_tsn(fleet, lookup=lookup, random_seed=1234)
    explicit_off = attach_hsn_tsn(fleet, lookup=lookup, random_seed=1234, power_targets=None)
    assert off.to_csv(index=False) == explicit_off.to_csv(index=False)
    on = attach_hsn_tsn(fleet, lookup=lookup, random_seed=1234, power_targets=targets)
    pd.testing.assert_frame_equal(on[fleet.columns], fleet)
    assert on["hsn_tsn_match_tier"].tolist() == fleet["expected_tier"].tolist()
    unchanged = fleet["expected_tier"].isin(["exact", "model"]) | fleet["powertrain"].eq("hybrid")
    pd.testing.assert_frame_equal(on.loc[unchanged, off.columns], off.loc[unchanged])
    assert on.loc[unchanged, "power_source"].unique().tolist() == [
        "hsn_tsn_exact", "hsn_tsn_model", "legacy_no_compatible_pool",
    ]

    conditioned = on.loc[~unchanged]
    assert set(conditioned.loc[conditioned["segment"].eq("kompaktklasse"), "power_source"]) == {
        "mid_segment_powertrain",
    }
    assert set(conditioned.loc[conditioned["segment"].eq("kleinwagen"), "power_source"]) == {"mid_segment"}
    counts = conditioned["tsn"].value_counts(normalize=True)
    assert 0.85 < counts["LOW"] < 0.94  # 0.85 / (0.85 + 0.10) on common support
    assert 0.40 < counts["HI1"] / (counts["HI1"] + counts["HI2"]) < 0.60
    assert set(conditioned[["hsn", "tsn", "engine_power_kw", "engine_power_ps",
                            "displacement_ccm", "fuel_detail"]].itertuples(index=False, name=None)) == {
        ("0603", "LOW", 60, 82, 1200, "Benzin"),
        ("0603", "HI1", 110, 150, 1800, "Benzin"),
        ("0603", "HI2", 115, 156, 1900, "Benzin"),
    }
    shuffled = attach_hsn_tsn(fleet.sample(frac=1, random_state=5), lookup=lookup,
                              random_seed=1234, power_targets=targets)
    pd.testing.assert_frame_equal(shuffled.loc[conditioned.index], conditioned)


def test_power_weights_leave_unsupported_candidate_mass_intact():
    from braunschweig.synthesis.vehicles.power import PowerTargets

    targets = PowerTargets({("kompaktklasse", "all"): (0.75, 0, 0.15, 0.10, 0)})
    result = targets.weights_for("kompaktklasse", "petrol", np.array([60, 80, 110]), np.ones(3, dtype=bool))
    assert result.target_coverage == pytest.approx(0.90)
    assert result.candidate_coverage == pytest.approx(2 / 3)
    assert result.uncovered_bins == (3,)
    assert np.diff(result.cumulative_weights, prepend=0) == pytest.approx([5 / 3, 1, 1 / 3])


def test_aggregate_uses_kw_ignores_sentinels_and_counts_independent_households(tmp_path):
    from scripts.build_mid_power import build

    # 42 independent households, each with a 60 and 110 kW car.
    rows = [(hh, slot, kw, ps, weight, 3, 1)
            for hh in range(1, 43)
            for slot, kw, ps, weight in [(1, 60, 82, 2), (2, 110, 150, 1)]]
    rows.extend([
        (1, 3, 999, 999, 1, 3, 1),
        (2, 3, 1101, 1101, 1, 3, 1),
        (3, 3, 2202, 2202, 1, 3, 1),
        (4, 3, 150, 150, 1, 3, 1),  # inconsistent kW and PS
        (5, 3, 150, 999, 1, 3, 1),
        (43, 1, 151, 205, 2, 3, 5),  # thin BEV bin
    ])
    path = tmp_path / "MiD2023_Autos.csv"
    pd.DataFrame(rows, columns=["H_ID", "A_ID", "A_KW", "A_PS", "A_GEW",
                                "seg_kba", "A_ANTRIEB"]).to_csv(path, index=False)

    histogram, audit = build(path)

    assert audit["rows"] == 90
    assert audit["valid_kw"] == 87
    assert audit["kw_exclusions"] == {
        "item_nonresponse": 1, "module_not_received": 1, "paper_questionnaire": 1, "other_invalid": 0,
    }
    assert audit["missing_or_invalid_ps"] == 1
    assert audit["inconsistent_kw_ps"] == 1
    assert set(histogram["powertrain"]) == {"all"}
    assert set(histogram["segment"]) == {"kompaktklasse"}
    assert histogram["share"].tolist() == pytest.approx([2 / 3, 1 / 3])
    assert set(histogram["vehicles"]) == {84}
    assert set(histogram["households"]) == {42}
    assert set(histogram["effective_households"]) == {42.0}
    assert set(histogram["effective_vehicles"]) == {75.6}
    assert set(histogram["p50_kw"]) == {60.0}
