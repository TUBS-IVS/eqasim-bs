"""Unit tests for the SrV escort-destination-weights derivation (issue #201)."""
import pathlib

import numpy as np
import pandas as pd
import pytest

from scripts.derive_escort_location_weights import (
    BHOL_CATEGORY,
    CATEGORY_ORDER,
    derive_weights,
    derive_distance_factors,
    weighted_median,
)


def _mini_srv_wege():
    # 8 escort legs (V_ZWECK == 12): 4x Kita(3), 1x Grundschule(4), 1x priv. Besuch(15),
    # 1x Sportstaette(17), 1x invalid BHOL (-8, not erhoben); 1 non-escort leg.
    return pd.DataFrame({
        "V_ZWECK":       [12, 12, 12, 12, 12, 12, 12, 12, 19],
        "V_ZWECK_BHOL":  [3, 3, 3, 3, 4, 15, 17, -8, -8],
        "E_ZWECK_OBHOL": [3, 3, 3, 3, 4, 15, 17, -8, 19],
        "GEWICHT_W_ZENSUS":     [1.0, 1.0, 1.0, 1.0, 2.0, 2.0, 2.0, 5.0, 1.0],
    })


def test_category_map_covers_all_bhol_codes():
    # Every documented V_ZWECK_BHOL code (SrV2023 Datenkodierung) must be mapped.
    documented = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16, 17, 18, 70}
    assert set(BHOL_CATEGORY) == documented


def test_derive_weights_shares_and_coverage():
    table, stats = derive_weights(_mini_srv_wege())
    assert list(table["category"]) == list(CATEGORY_ORDER)
    shares = dict(zip(table["category"], table["weight_share"]))
    # valid weight total = 4*1 + 2 + 2 + 2 = 10
    assert shares["edu_kindergarten"] == pytest.approx(0.4)
    assert shares["edu_school"] == pytest.approx(0.2)
    assert shares["residential"] == pytest.approx(0.2)
    assert shares["leisure"] == pytest.approx(0.2)
    assert shares["shop"] == 0.0 and shares["other"] == 0.0
    assert table["weight_share"].sum() == pytest.approx(1.0)
    assert stats["n_escort_legs"] == 8
    assert stats["n_valid"] == 7
    # weighted coverage = 10 / 15 (sum of valid escort weights / sum of all escort weights)
    assert stats["coverage_weighted"] == pytest.approx(10.0 / 15.0)
    # all 7 valid rows have E_ZWECK_OBHOL == V_ZWECK_BHOL
    assert stats["obhol_consistency_share"] == pytest.approx(1.0)


def test_derive_weights_raises_on_unmapped_code():
    df = _mini_srv_wege()
    df.loc[0, "V_ZWECK_BHOL"] = 12  # 12 is not a documented BHOL code
    with pytest.raises(ValueError, match="unmapped V_ZWECK_BHOL"):
        derive_weights(df)


def test_derive_weights_raises_when_no_valid_bhol():
    df = _mini_srv_wege()
    df["V_ZWECK_BHOL"] = -8
    with pytest.raises(ValueError, match="zero valid observations"):
        derive_weights(df)


def _length_frame():
    # DATA CONTRACT (verified on the raw file 2026-08-11): GIS_LAENGE_GUELTIG is
    # NOT a 0/1 flag -- it is the valid-only COPY of the GIS route length in km
    # (decimal comma in the raw CSV), with sentinel -7 where invalid. Validity is
    # therefore "value > 0" and the length is taken from this very column.
    # Fixture: 8 kindergarten legs at 1 km (weight 1) + 8 leisure legs at 4 km
    # (weight 2): total weight 24, half = 12; the cumulative weight reaches 12
    # inside the 4 km cluster -> overall weighted median = 4.0 exactly.
    n = 8
    return pd.DataFrame({
        "V_ZWECK": [12] * (2 * n),
        "V_ZWECK_BHOL": [3] * n + [13] * n,     # 3 -> edu_kindergarten, 13 -> leisure
        "E_ZWECK_OBHOL": [3] * n + [13] * n,
        "GEWICHT_W_ZENSUS": [1.0] * n + [2.0] * n,
        "GIS_LAENGE_GUELTIG": [1.0] * n + [4.0] * n,   # km values (already valid)
    })


def test_weighted_median_basic():
    assert weighted_median([1.0, 2.0, 10.0], [1.0, 1.0, 1.0]) == 2.0
    # weight mass pulls the median onto the heavy value
    assert weighted_median([1.0, 2.0, 10.0], [10.0, 1.0, 1.0]) == 1.0


def test_derive_distance_factors_ratios_and_min_obs():
    table, stats = derive_distance_factors(_length_frame(), min_obs=5)
    # gis_coverage_weighted sits right after n_legs_unweighted (M1, final review).
    assert list(table.columns) == [
        "category", "n_legs_unweighted", "gis_coverage_weighted",
        "weighted_median_km", "factor", "factor_applied",
    ]
    table = table.set_index("category")
    overall = stats["overall_weighted_median_km"]
    assert overall == pytest.approx(4.0)          # hand-computed above
    assert table.loc["edu_kindergarten", "factor"] == pytest.approx(0.25)   # 1.0 / 4.0
    assert table.loc["leisure", "factor"] == pytest.approx(1.0)             # 4.0 / 4.0
    # both n=8 >= min_obs=5 -> applied as-is
    assert table.loc["edu_kindergarten", "factor_applied"] == pytest.approx(0.25)
    # _length_frame() has no legs with a valid BHOL destination but an invalid
    # GIS length, so every present category's GIS-length subsample covers 100%
    # of its valid-BHOL legs.
    assert table.loc["edu_kindergarten", "gis_coverage_weighted"] == pytest.approx(1.0)
    assert table.loc["leisure", "gis_coverage_weighted"] == pytest.approx(1.0)
    # rows come out in CATEGORY_ORDER so a straight column copy into the
    # DEFAULT_ESCORT_DISTANCE_FACTORS constant is order-safe
    assert list(table.index) == list(CATEGORY_ORDER)


def test_derive_distance_factors_separates_thin_from_absent_categories():
    df = _length_frame()
    table, stats = derive_distance_factors(df, min_obs=10)   # both categories n=8 < 10
    assert (table["factor_applied"] == 1.0).all()
    # thin (0 < n < min_obs) vs absent (n == 0) are DIFFERENT signals:
    assert set(stats["neutralized_categories"]) == {"edu_kindergarten", "leisure"}
    assert set(stats["absent_categories"]) == {
        "edu_school", "edu_university", "other", "residential", "shop"}
    table = table.set_index("category")
    # Neutralized (thin, but present) categories still report their real
    # gis_coverage_weighted (1.0 here, same fixture as above).
    assert table.loc["edu_kindergarten", "gis_coverage_weighted"] == pytest.approx(1.0)
    # Absent categories (zero valid-BHOL legs at all -> 0/0) report NaN, same
    # as their weighted_median_km/factor -- never a silently-wrong 0.0.
    assert np.isnan(table.loc["shop", "gis_coverage_weighted"])


def test_derive_distance_factors_gis_coverage_weighted_distinguishes_partial_from_absent():
    # M1 (final review): a category can have valid-BHOL legs that are NOT all
    # GIS-length-valid -- gis_coverage_weighted must then read a real fraction
    # strictly between 0 and 1, not silently drop the invalid-length legs from
    # the denominator (which would inflate it back to 1.0 and hide the gap).
    df = _length_frame()
    extra_invalid_length = pd.DataFrame({
        "V_ZWECK": [12] * 3,
        "V_ZWECK_BHOL": [3] * 3,          # edu_kindergarten, same as the 8 valid ones
        "E_ZWECK_OBHOL": [3] * 3,
        "GEWICHT_W_ZENSUS": [1.0] * 3,
        "GIS_LAENGE_GUELTIG": [-7.0] * 3,  # sentinel: valid BHOL, invalid length
    })
    df = pd.concat([df, extra_invalid_length], ignore_index=True)
    table, stats = derive_distance_factors(df, min_obs=5)
    table = table.set_index("category")
    # unaffected: the 3 extra legs never enter "sub" (invalid length), so the
    # median/factor for edu_kindergarten are exactly as in the base fixture.
    assert table.loc["edu_kindergarten", "factor"] == pytest.approx(0.25)
    # kindergarten: 8 length-valid (weight 8) / 11 valid-BHOL (weight 11) = 8/11;
    # abs=1e-4 matches the derivation's own round(..., 4) precision.
    assert table.loc["edu_kindergarten", "gis_coverage_weighted"] == \
        pytest.approx(8.0 / 11.0, abs=1e-4)
    # leisure is untouched by the extra rows -> stays fully covered
    assert table.loc["leisure", "gis_coverage_weighted"] == pytest.approx(1.0)
    # shop has zero valid-BHOL legs in this fixture (absent, not partial) -> NaN
    assert np.isnan(table.loc["shop", "gis_coverage_weighted"])


def test_derive_distance_factors_raises_on_low_gis_coverage():
    df = _length_frame()
    df.loc[df.index[:12], "GIS_LAENGE_GUELTIG"] = -7.0       # sentinel: 4/16 valid = 25% < 50%
    with pytest.raises(ValueError, match="GIS length coverage"):
        derive_distance_factors(df, min_obs=5)


def test_derive_distance_factors_raises_on_implausible_units():
    df = _length_frame()
    df["GIS_LAENGE_GUELTIG"] = df["GIS_LAENGE_GUELTIG"] * 1000.0   # metres, not km
    with pytest.raises(ValueError, match="implausible"):
        derive_distance_factors(df, min_obs=5)


def test_derive_distance_factors_raises_on_unmapped_code():
    df = _length_frame()
    df.loc[0, "V_ZWECK_BHOL"] = 77  # 77 is not a documented BHOL code
    with pytest.raises(ValueError, match="unmapped V_ZWECK_BHOL"):
        derive_distance_factors(df, min_obs=5)


def test_compute_length_coherence_pass_and_fail(tmp_path):
    from scripts.derive_escort_location_weights import compute_length_coherence
    # identical band shapes -> L1 = 0, ratio = 1 -> PASS
    srv = _length_frame()
    mid = pd.DataFrame({
        "W_ZWECK": [6] * 16,
        "W_GEW": [1.0] * 8 + [2.0] * 8,
        "wegkm_imp": [1.0] * 8 + [4.0] * 8,
    })
    mid_path = tmp_path / "mid_wege.csv"
    mid.to_csv(mid_path, index=False)
    gate = compute_length_coherence(srv, mid_path)
    assert gate["passed"] is True
    assert gate["band_l1_pp"] == pytest.approx(0.0, abs=1e-9)
    assert gate["median_ratio"] == pytest.approx(1.0)
    # scale SrV lengths x10 -> median ratio 10 -> FAIL
    srv10 = srv.copy()
    srv10["GIS_LAENGE_GUELTIG"] = srv10["GIS_LAENGE_GUELTIG"] * 10.0
    gate_fail = compute_length_coherence(srv10, mid_path)
    assert gate_fail["passed"] is False


def test_main_returns_2_and_warns_on_gate_fail(tmp_path, caplog):
    # M3 (final review): a FAILed coherence gate must both log a WARNING (not
    # just print) and make main() return a non-zero exit code, so a CI/cron
    # invocation of the derivation script cannot silently "succeed" while
    # shipping factors the gate rejected.
    import logging
    from scripts.derive_escort_location_weights import main

    # SrV fixture (";"-separated, decimal-comma numeric fields -- mirrors the
    # real raw file's format, verified 2026-08-11) with an implausibly LONG
    # escort length (50 km, still inside the 0.1..100 km plausibility bound)
    # against a short MiD reference (2 km): median ratio 25 is far outside
    # [0.67, 1.5], guaranteeing a gate FAIL regardless of the band-L1 metric.
    header = "V_ZWECK;V_ZWECK_BHOL;E_ZWECK_OBHOL;GEWICHT_W_ZENSUS;GIS_LAENGE_GUELTIG"
    rows = ["12;3;3;1,0;50,0" for _ in range(10)]
    srv_path = tmp_path / "srv_wege.csv"
    srv_path.write_text("\n".join([header, *rows]), encoding="latin-1")

    mid = pd.DataFrame({
        "W_ZWECK": [6] * 10,
        "W_GEW": [1.0] * 10,
        "wegkm_imp": [2.0] * 10,
    })
    mid_path = tmp_path / "mid_wege.csv"
    mid.to_csv(mid_path, index=False)

    with caplog.at_level(logging.WARNING):
        exit_code = main([
            "--wege", str(srv_path),
            "--mid-wege-path", str(mid_path),
            "--out", str(tmp_path / "weights.csv"),
            "--distance-factors-output", str(tmp_path / "factors.csv"),
        ])
    assert exit_code == 2
    assert any("coherence gate FAILED" in record.message for record in caplog.records)


def _write_raw_escort_wege(path, kindergarten_zensus_weight):
    # Raw-file format with BOTH SrV trip weights, deliberately disagreeing:
    # kindergarten leg (1 km) GEWICHT_W 3 / GEWICHT_W_ZENSUS 1,
    # residential leg (4 km) GEWICHT_W 1 / GEWICHT_W_ZENSUS 3.
    header = "V_ZWECK;V_ZWECK_BHOL;E_ZWECK_OBHOL;GEWICHT_W;GEWICHT_W_ZENSUS;GIS_LAENGE_GUELTIG"
    rows = [f"12;3;3;3,0;{kindergarten_zensus_weight};1,0", "12;15;15;1,0;3,0;4,0"]
    path.write_text("\n".join([header, *rows]), encoding="cp1252")


def _write_mid_wege(path):
    pd.DataFrame({"W_ZWECK": [6, 6], "W_GEW": [1.0, 3.0], "wegkm_imp": [1.0, 4.0]}).to_csv(
        path, index=False)


def test_main_weights_by_zensus_expansion_weight(tmp_path):
    # ADR-0055: SrV aggregates use GEWICHT_W_ZENSUS. Hand-computed with it:
    # kindergarten share 1 / (1 + 3) = 0.25; overall weighted median 4 km (cumulative
    # weight 1 < half of 4 at 1 km), so the kindergarten length factor is 1 / 4 = 0.25.
    # GEWICHT_W would give a share of 0.75 and a factor of 1.0.
    from scripts.derive_escort_location_weights import main
    wege, mid = tmp_path / "wege.csv", tmp_path / "mid.csv"
    _write_raw_escort_wege(wege, "1,0")
    _write_mid_wege(mid)
    weights_path, factors_path = tmp_path / "weights.csv", tmp_path / "factors.csv"
    main(["--wege", str(wege), "--mid-wege-path", str(mid), "--out", str(weights_path),
          "--distance-factors-output", str(factors_path)])

    weights = pd.read_csv(weights_path, comment="#").set_index("category")
    assert weights.loc["edu_kindergarten", "weight_share"] == pytest.approx(0.25)
    factors = pd.read_csv(factors_path, comment="#").set_index("category")
    assert factors.loc["edu_kindergarten", "factor"] == pytest.approx(0.25)


def test_main_writes_the_school_split_beside_the_weights(tmp_path):
    # Issue #748: the edu_school legs (BHOL 4, 5, 7) split into primary (4) and other (5, 7)
    # schools, GEWICHT_W_ZENSUS-weighted. Hand-computed: school weight 1 + 2 + 3 + 4 = 10,
    # primary 3 / 10 = 0.3, other 7 / 10 = 0.7; the kindergarten (3) and university (6) legs and
    # the non-escort leg to a school do not count. Default output: beside --out, never the repo.
    from scripts.derive_escort_location_weights import main
    header = "V_ZWECK;V_ZWECK_BHOL;E_ZWECK_OBHOL;GEWICHT_W_ZENSUS;GIS_LAENGE_GUELTIG"
    rows = ["12;4;4;1,0;1,0", "12;4;4;2,0;1,0", "12;5;5;3,0;2,0", "12;7;7;4,0;2,0",
            "12;3;3;10,0;1,0", "12;6;6;5,0;3,0", "19;4;19;8,0;1,0"]
    wege, mid = tmp_path / "wege.csv", tmp_path / "mid.csv"
    wege.write_text("\n".join([header, *rows]), encoding="cp1252")
    _write_mid_wege(mid)
    main(["--wege", str(wege), "--mid-wege-path", str(mid), "--out", str(tmp_path / "weights.csv"),
          "--distance-factors-output", str(tmp_path / "factors.csv")])

    split = pd.read_csv(tmp_path / "srv2023_escort_school_level_shares.csv", comment="#",
                        dtype={"srv_bhol_codes": str})
    assert split["school_group"].tolist() == ["primary", "other"]
    assert split["weight_share"].tolist() == pytest.approx([0.3, 0.7])
    assert split["n_legs_unweighted"].tolist() == [2, 2]
    assert split["srv_bhol_codes"].tolist() == ["4", "5;7"]
    assert split["school_levels"].tolist() == ["grundschule", "sekundar_1;oberstufe;bbs"]


def test_committed_school_split_matches_the_destination_table_and_the_school_levels():
    """The committed split covers exactly the edu_school legs of the committed destination table,
    its groups partition the school levels of the facilities, and the stage reads it."""
    from braunschweig.data.schools.typing import SCHOOL_LEVELS
    from braunschweig.synthesis.locations.secondary_chainsolvers.candidates import (
        read_escort_school_level_shares,
    )
    from scripts.derive_escort_location_weights import SCHOOL_GROUP_BY_BHOL, SCHOOL_GROUP_LEVELS
    srv = pathlib.Path(__file__).resolve().parents[1] / "eqasim-data" / "data" / "braunschweig" / "srv"
    destinations = pd.read_csv(srv / "srv2023_escort_destination_types.csv", comment="#")
    split = pd.read_csv(srv / "srv2023_escort_school_level_shares.csv", comment="#")
    school_legs = int(destinations.set_index("category").loc["edu_school", "n_legs_unweighted"])
    assert int(split["n_legs_unweighted"].sum()) == school_legs
    assert split["weight_share"].sum() == pytest.approx(1.0, abs=1e-12)
    assert (split["weight_share"] > 0).all()

    assert set(SCHOOL_GROUP_BY_BHOL) == {c for c, cat in BHOL_CATEGORY.items() if cat == "edu_school"}
    shares = read_escort_school_level_shares(srv / "srv2023_escort_school_level_shares.csv")
    levels = [level for group in shares for level in group]
    assert sorted(levels) == sorted(SCHOOL_LEVELS)
    assert set(shares) == {tuple(levels) for levels in SCHOOL_GROUP_LEVELS.values()}


@pytest.mark.parametrize("bad_weight", ["0,0", ""])
def test_main_rejects_missing_or_non_positive_zensus_weight(tmp_path, bad_weight):
    from scripts.derive_escort_location_weights import main
    wege, mid = tmp_path / "wege.csv", tmp_path / "mid.csv"
    _write_raw_escort_wege(wege, bad_weight)
    _write_mid_wege(mid)
    with pytest.raises(ValueError, match="GEWICHT_W_ZENSUS"):
        main(["--wege", str(wege), "--mid-wege-path", str(mid),
              "--out", str(tmp_path / "w.csv"),
              "--distance-factors-output", str(tmp_path / "f.csv")])
