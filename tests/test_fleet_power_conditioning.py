from pathlib import Path
from shutil import copyfile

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


def test_regional_power_full_stock_guard(tmp_path):
    from braunschweig.synthesis.vehicles.power import (
        POWER_TARGETS_RELATIVE_PATH, REGIONAL_POWER_FILE, PowerTargets,
    )

    path = tmp_path / POWER_TARGETS_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text(
        "# mid2023-power-v1\nsegment,powertrain,bin_lower_kw,bin_upper_kw,share\n"
        "compact,all,95,130,0.8\ncompact,all,130,180,0.2\n"
        "compact,diesel,15,65,0.2\ncompact,diesel,95,130,0.8\n", encoding="utf-8")
    national = PowerTargets.from_data_path(tmp_path)
    with pytest.raises(FileNotFoundError, match=REGIONAL_POWER_FILE):
        PowerTargets.from_data_path(tmp_path, regional=True)
    source = Path(__file__).resolve().parents[1] / "eqasim-data/data" / POWER_TARGETS_RELATIVE_PATH.parent
    copyfile(source / REGIONAL_POWER_FILE, path.with_name(REGIONAL_POWER_FILE))
    regional = PowerTargets.from_data_path(tmp_path, regional=True)

    # 99 and 100 share a national bin. The 80 kW car has no national support.
    viable = np.ones(4, dtype=bool)
    kw = np.array([99, 100, 150, 80])
    weights = regional.weights_for("compact", "petrol", kw, viable)
    old = np.diff(weights.cumulative_weights, prepend=0)
    new = np.diff(weights.regional_cdf, prepend=0)
    assert new.sum() == pytest.approx(old[:3].sum())  # conditional on a supported draw
    assert (new[1] / new[0]) / (old[1] / old[0]) == pytest.approx((26 / 71) / (28 / 68))
    one_sided = regional.weights_for("compact", "petrol", np.array([100, 101, 150, 80]), viable)
    assert one_sided.regional_cdf is None
    assert regional.weights_for("absent", "petrol", kw, viable).regional_cdf is None

    variants = pd.DataFrame([
        ("VW", "0600", "P1", "VW POLO", 99, 135, 1200, "Benzin"),
        ("VW", "0603", "P4", "VW UP", 80, 109, 1100, "Benzin"),
        ("VW", "0603", "P2", "VW GOLF", 100, 136, 1400, "Benzin"),
        ("VW", "0603", "P3", "VW PASSAT", 150, 204, 1800, "Benzin"),
        ("VW", "0603", "D1", "VW TIGUAN", 150, 204, 2100, "Diesel"),
        ("BMW", "0005", "D2", "BMW X1", 99, 135, 1600, "Diesel"),
        ("BMW", "0005", "D3", "BMW X2", 100, 136, 1800, "Diesel"),
        ("BMW", "0005", "D4", "BMW X3", 60, 82, 1400, "Diesel"),
        ("Ford", "8566", "F1", "Ford FOCUS", 99, 135, 1600, "Diesel"),
        ("Ford", "8566", "F2", "Ford FIESTA", 150, 204, 0, "Elektro"),
    ], columns=["brand", "hsn", "tsn", "model", "power_kw", "power_ps", "displacement_ccm", "fuel"])
    lookup = HsnTsnLookup.from_frame(variants)
    fleet = pd.DataFrame([
        ("VW", "VW UNKNOWN", "petrol"), ("BMW", "BMW UNKNOWN", "diesel"),
        ("VW", "VW TIGUAN", "diesel"), ("VW", "VW PASSAT", "diesel"),
        ("FORD", "FORD UNKNOWN", "petrol"),
    ] * 200, columns=["brand", "model", "powertrain"])
    fleet = fleet.assign(segment="compact", vehicle_id=fleet.index, household_id=fleet.index // 2)
    fleet["powertrain"] = fleet["powertrain"].astype("string")
    fleet.index += 10

    def attach(cars, targets):
        return attach_hsn_tsn(cars, lookup=lookup, random_seed=1234, power_targets=targets)

    before = attach(fleet, national)
    report = {}
    after = attach_hsn_tsn(fleet, lookup=lookup, random_seed=1234, power_targets=regional, report=report)
    strong = before.hsn_tsn_match_tier.isin(["exact", "model"])
    diesel = fleet.powertrain.eq("diesel")
    mixed = fleet.brand.eq("FORD")
    assert before.loc[mixed, "power_source"].eq("legacy_no_compatible_pool").all()
    # The unsupported 80 kW row lies between the two sides of the contrast in the catalogue.
    assert before.tsn.eq("P4").equals(after.tsn.eq("P4"))
    fixed = strong | diesel | mixed | before.tsn.eq("P4")
    pd.testing.assert_frame_equal(after.loc[fixed], before.loc[fixed])
    retained = [*fleet, "hsn_tsn_match_tier", "power_source"]
    pd.testing.assert_frame_equal(after[retained], before[retained])

    # The diesel proposal helps the weak subset, but the strong matches already overshoot.
    weak = diesel & ~strong
    assert (before.loc[weak, "engine_power_kw"].ge(100).mean()
            < attach(fleet.loc[weak], regional).engine_power_kw.ge(100).mean()
            < 62 / 96 < before.loc[diesel, "engine_power_kw"].ge(100).mean())
    old_share = before.loc[~diesel, "engine_power_kw"].ge(100).mean()
    new_share = after.loc[~diesel, "engine_power_kw"].ge(100).mean()
    assert abs(new_share - 26 / 97) < abs(old_share - 26 / 97)
    changed = after.tsn.ne(before.tsn)
    assert report["regional"]["diesel"]["accepted"] is False
    assert report["regional"]["diesel"]["changed"] == 0
    assert report["regional"]["petrol"]["accepted"] is True
    assert report["regional"]["petrol"]["changed"] == changed.sum() > 0
    assert not after.loc[changed, "hsn_tsn_match_tier"].isin(["exact", "model"]).any()
    actual = after.loc[changed, ["hsn", "tsn", "engine_power_kw", "engine_power_ps",
                                 "displacement_ccm", "fuel_detail"]]
    source_fields = ["hsn", "tsn", "power_kw", "power_ps", "displacement_ccm", "fuel"]
    expected = variants.set_index("tsn", drop=False).loc[actual.tsn, source_fields]
    np.testing.assert_array_equal(actual.values, expected.values)

    # 62/96 of 792 is exactly 511.5. Seed 1234 proposes 99 -> 100 kW for car 86.
    tie = fleet.iloc[:792].assign(brand="BMW", model="BMW X2", powertrain="diesel")
    tie.loc[tie.vehicle_id < 281, "model"] = "BMW X3"
    tie.loc[tie.vehicle_id == 86, "model"] = "BMW UNKNOWN"
    pd.testing.assert_frame_equal(attach(tie, regional), attach(tie, national))


def test_plug_in_power_does_not_fit_reported_kw_even_via_segment_parent(tmp_path):
    from braunschweig.synthesis.vehicles.power import POWER_TARGETS_RELATIVE_PATH, REGIONAL_POWER_FILE, PowerTargets

    path = tmp_path / POWER_TARGETS_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text(
        "# mid2023-power-v1\nsegment,powertrain,bin_lower_kw,bin_upper_kw,share\n"
        "suv,all,15,65,0.2\nsuv,all,130,180,0.8\n"
        "suv,bev,15,65,0.1\nsuv,bev,130,180,0.9\n", encoding="utf-8")
    source = Path(__file__).resolve().parents[1] / "eqasim-data/data" / POWER_TARGETS_RELATIVE_PATH.parent
    copyfile(source / REGIONAL_POWER_FILE, path.with_name(REGIONAL_POWER_FILE))
    legacy = PowerTargets.from_data_path(tmp_path, regional=True)
    strict = PowerTargets.from_data_path(tmp_path, regional=True, separate_plug_in_power=True)
    assert set(strict.regional_rates) == {"petrol", "diesel"}
    for drive in ("bev", "phev", "petrol"):
        args = ("suv", drive, np.array([50, 150]), np.ones(2, dtype=bool))
        prior = legacy.weights_for(*args)
        assert prior.cumulative_weights is not None
        new = strict.weights_for(*args)
        if drive == "petrol":
            np.testing.assert_array_equal(new.cumulative_weights, prior.cumulative_weights)
            np.testing.assert_array_equal(new.regional_cdf, prior.regional_cdf)
        else:
            assert new.cumulative_weights is None and new.regional_cdf is None
            assert new.source == "catalogue_plug_in"


def test_plug_in_power_requires_exact_key_rating_and_drive(tmp_path, caplog):
    import logging
    from braunschweig.synthesis.vehicles.power import attach_plug_in_power

    path = tmp_path / "examples.csv"
    header = "hsn,tsn,powertrain,engine_power_kw,peak_power_kw,source_url\n"
    rows = "0001,AAA,bev,70,150,https://example.org/a\n2222,AAB,phev,150,230,https://example.org/b\n"
    path.write_text(header + rows, encoding="utf-8")
    cars = pd.DataFrame({
        "hsn": ["0001", "2222", "0001", "0001", "0001", "0001", "0001"],
        "tsn": ["AAA", "AAB", "AAA", "AAA", "AAA", "AAA", "AAA"],
        "powertrain": ["bev", "phev", "bev", "bev", "phev", "petrol", "bev"],
        "engine_power_kw": [70., 150., 70., 71., 70., 70., 70.],
        "hsn_tsn_match_tier": ["exact", "exact", "brand", "exact", "exact", "exact", "exact"],
    }, index=[20, 7, 9, 12, 4, 17, 0])
    before = cars.copy()
    with caplog.at_level(logging.INFO):
        result = attach_plug_in_power(cars, path)
    pd.testing.assert_frame_equal(result[before.columns], before)
    assert result.loc[[20, 7, 0], "peak_power_kw"].tolist() == [150., 230., 150.]
    assert result.loc[[20, 7], "engine_power_basis"].tolist() == ["rated", "combustion"]
    assert result.loc[7, "peak_power_source"] == "https://example.org/b"
    assert result.loc[[9, 12, 4, 17], "peak_power_kw"].isna().all()
    assert result.loc[[9, 12, 4, 17], "peak_power_source"].eq("").all()
    assert "bev covered=2/4" in caplog.text and "phev covered=1/2" in caplog.text
    for bad in (rows + rows, rows.replace("70,150", "70,40"), rows.replace("https://", "")):
        path.write_text(header + bad, encoding="utf-8")
        with pytest.raises(ValueError, match="plug-in"):
            attach_plug_in_power(before, path)


def test_committed_power_examples_cover_both_sides_of_threshold_and_omit_ambiguous_zoe():
    from braunschweig.synthesis.vehicles.power import (
        PLUG_IN_POWER_FILE, POWER_TARGETS_RELATIVE_PATH, attach_plug_in_power,
    )

    path = Path(__file__).resolve().parents[1] / "eqasim-data/data" / POWER_TARGETS_RELATIVE_PATH.parent
    cars = pd.DataFrame([
        ("0603", "CUA", "bev", 89, "exact"),     # ID.3 GTX
        ("3333", "BNZ", "bev", 31, "exact"),     # Twingo
        ("2222", "BQI", "phev", 150, "exact"),   # E 300 e
        ("3333", "AZX", "bev", 43, "exact"),     # Zoe R240 and R90 have different maxima.
        ("7593", "AUA", "phev", 110, "brand"),   # Leon key on a weak brand match
    ], columns=["hsn", "tsn", "powertrain", "engine_power_kw", "hsn_tsn_match_tier"])
    actual = attach_plug_in_power(cars, path / PLUG_IN_POWER_FILE)
    np.testing.assert_equal(actual.peak_power_kw.to_numpy(), [210, 60, 230, np.nan, np.nan])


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
