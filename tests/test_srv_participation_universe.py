"""Unit tests for the SrV 2023 at-home-or-mobile participation aggregates (issue #368).

Synthetic SrV-shaped frames only -- the raw scientific-use microdata is local-only and must
never be read by a test. The fixture weights are chosen so every asserted share is an exact
fraction that can be re-derived by hand from the docstring of :func:`_raw`, and deliberately so
that the three WRONG ways of computing a share (unweighted, a mean of the Kreis rates, and a
Kreis rate mistaken for the region rate) all give a DIFFERENT number from the right one -- a
fixture in which every weight is 1.0, or which has only one non-empty Kreis, would let an
unweighted or mean-of-rows implementation pass every assertion.
"""
import pandas as pd
import pytest

from braunschweig.calibration import srv_participation_universe as spu
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE
from scripts import extract_srv_participation_universe as extract


def _own_work_raw():
    households = pd.DataFrame({"HHNR": [1, 2, 3, 4], "AGS": [3101000] * 4})
    persons = pd.DataFrame({
        "HHNR": households["HHNR"], "PNR": 1, "V_ALTER": 40, "V_ERW": 10,
        "E_ANZ_WEGE": [2, 2, 1, 0], "GEWICHT_P_ZENSUS": 1., "MITTL_WERKTAG": 1,
    })
    legs = pd.DataFrame({"HHNR": [1, 1, 2, 2, 3], "PNR": 1,
                         "E_ZWECK_9": [1, 1, 1, 2, 2], "V_ZWECK": [1, 1, 1, 2, 2]})
    return persons, legs, households


def test_own_work_counts_people_and_retains_people_without_trips(monkeypatch):
    monkeypatch.setattr(spu, "MIN_DISCLOSURE_HOUSEHOLDS", 1, raising=False)
    table = spu.build_own_work_by_status_aggregate(*_own_work_raw())
    region = table.set_index(["code", "status"]).loc[("03ZGB", "part_time")]
    assert region[["p_own", "p_business_only", "p_broad"]].tolist() == [0.50, 0.25, 0.75]
    assert region["n_eligible"] == region["n_effective"] == 4
    assert table.set_index(["code", "status"]).loc[("03103", "part_time"), "source"] == "unsurveyed"


def _small_status_raw():
    """Visitors, immobile, business-only, absent and underage respondents in each status."""
    trips = [2] * 10 + [0] * 10 + [1] * 10 + [-7, 0]
    people = pd.DataFrame({
        "HHNR": range(2 * len(trips)), "PNR": 1, "V_ERW": [11] * len(trips) + [8] * len(trips),
        "V_ALTER": ([14] * (len(trips) - 1) + [13]) * 2, "E_ANZ_WEGE": trips * 2,
        "GEWICHT_P_ZENSUS": 1., "MITTL_WERKTAG": 1,
    })
    households = people[["HHNR"]].assign(AGS=3101000)
    visitors = people.loc[people.E_ANZ_WEGE.eq(2), ["HHNR", "PNR"]].assign(E_ZWECK_9=1, V_ZWECK=1)
    other = people.loc[people.E_ANZ_WEGE.eq(1), ["HHNR", "PNR"]].assign(E_ZWECK_9=2, V_ZWECK=2)
    return people, pd.concat([visitors, visitors, other], ignore_index=True), households


def test_small_status_pool_counts_people_before_absence():
    table = spu.build_own_work_by_status_aggregate(*_small_status_raw()).set_index("status")
    row = table.loc["other_employed"]
    assert (row.code, row.n_eligible, row.p_own) == ("03ZGB", 60, 1 / 3)
    assert table.loc[["marginal", "apprentice"], "p_own"].isna().all()


@pytest.mark.parametrize("case", ["missing_status", "zero_broad", "zero_own", "own_equals_broad"])
def test_small_status_pool_withholds_reconstructible_own_rates(case):
    people, legs, households = _small_status_raw()
    remove = {
        "missing_status": people.V_ERW.eq(8),
        "zero_broad": people.V_ERW.eq(11) & people.E_ANZ_WEGE.gt(0),
        "zero_own": people.E_ANZ_WEGE.eq(2),
        "own_equals_broad": people.E_ANZ_WEGE.eq(1),
    }[case]
    people = people.loc[~remove]
    legs = legs.loc[legs.HHNR.isin(people.HHNR)]
    table = spu.build_own_work_by_status_aggregate(people, legs, households).set_index("status")
    pool = table.loc["other_employed"]
    assert pool.source == "suppressed" and pd.isna(pool.p_own)
    assert table.loc[["marginal", "apprentice"], "p_own"].isna().all()


def test_small_status_pool_weights_people_once_instead_of_averaging_status_rates():
    plain, legs, households = _small_status_raw()
    adjusted = plain.copy()
    adjusted.loc[adjusted.V_ERW.eq(11) & adjusted.E_ANZ_WEGE.eq(2), "GEWICHT_P_ZENSUS"] = 3
    broad, _ = spu.build_work_by_employment_aggregate(adjusted, legs, households)
    both = extract._own_work_reference(plain, adjusted, legs, households, broad, plain_only=False)
    assert both.loc[both.status.isin(["marginal", "apprentice"]), "p_own"].isna().all()
    pooled = both.loc[both.status.eq("other_employed")].set_index("weight_variant")
    assert pooled.loc["school_corrected", ["p_own", "p_broad"]].tolist() == pytest.approx((.5, .75))
    assert pooled.loc["plain", ["p_own", "p_broad"]].tolist() == pytest.approx((1 / 3, 2 / 3))
    assert pooled.at["school_corrected", "n_effective"] == pytest.approx(80**2 / 140)


@pytest.mark.parametrize("trips", [2, 0, 1], ids=["own", "broad_complement", "broad_minus_own"])
def test_small_status_pool_checks_distinct_positive_households_across_statuses(trips):
    people, legs, households = _small_status_raw()
    # The two status groups share households. Nine positive-weight households
    # support this cell, despite eighteen positive-weight people.
    offset = people.V_ERW.eq(11).sum()
    for frame in (people, legs):
        frame.loc[frame.HHNR.ge(offset), "PNR"] = 2
        frame["HHNR"] %= offset
    unsupported = people.loc[people.E_ANZ_WEGE.eq(trips), "HHNR"].min()
    people.loc[people.HHNR.eq(unsupported), "GEWICHT_P_ZENSUS"] = 0
    table = spu.build_own_work_by_status_aggregate(people, legs, households).set_index("status")
    restricted = table.loc["other_employed"]
    assert restricted.source == "suppressed"
    assert restricted[["p_own", "p_business_only", "p_broad", "n_eligible", "n_effective"]].isna().all()


def test_own_work_rejects_changed_support_between_weight_variants():
    plain, legs, households = _small_status_raw()
    adjusted = plain.copy()
    adjusted.loc[plain.index[plain.E_ANZ_WEGE.eq(1)][0], "GEWICHT_P_ZENSUS"] = 0
    broad, _ = spu.build_work_by_employment_aggregate(adjusted, legs, households)
    with pytest.raises(ValueError, match="support"):
        extract._own_work_reference(plain, adjusted, legs, households, broad, plain_only=False)


def test_own_work_suppresses_cells_and_complements_by_household():
    table = spu.build_own_work_by_status_aggregate(*_own_work_raw())
    row = table.set_index(["code", "status"]).loc[("03101", "part_time")]
    assert row["source"] == "suppressed"
    assert row[["p_own", "n_eligible", "n_effective"]].isna().all()


def test_own_work_withholds_related_regional_bases_when_a_district_cell_is_suppressed(monkeypatch):
    persons, legs, households = _own_work_raw()
    monkeypatch.setattr(spu, "MIN_DISCLOSURE_HOUSEHOLDS", 2)
    copies = [(persons.assign(HHNR=persons["HHNR"] + 4 * i),
               legs.assign(HHNR=legs["HHNR"] + 4 * i),
               households.assign(HHNR=households["HHNR"] + 4 * i, AGS=3102000)) for i in [1, 2]]
    table = spu.build_own_work_by_status_aggregate(
        pd.concat([persons, *(p for p, _, _ in copies)], ignore_index=True),
        pd.concat([legs, *(l for _, l, _ in copies)], ignore_index=True),
        pd.concat([households.assign(AGS=[3101000, 3102000, 3102000, 3102000]),
                   *(h for _, _, h in copies)], ignore_index=True)).set_index(["code", "status"])
    assert table.loc[("03101", "part_time"), "source"] == "suppressed"
    assert table.loc[("03102", "part_time"), "n_eligible"] == 11
    assert pd.isna(table.loc[("03ZGB", "all_employed"), "n_eligible"])


@pytest.mark.parametrize("weight", [float("inf"), -1, "unknown"])
def test_own_work_rejects_corrupt_weight(weight):
    persons, legs, households = _own_work_raw()
    persons.loc[0, "GEWICHT_P_ZENSUS"] = weight
    with pytest.raises(ValueError, match="GEWICHT_P_ZENSUS"):
        spu.build_own_work_by_status_aggregate(persons, legs, households)


def test_own_work_must_be_contained_in_broad_work():
    persons, legs, households = _own_work_raw()
    legs.loc[:1, "E_ZWECK_9"] = 3
    with pytest.raises(ValueError, match="own.*broad"):
        spu.build_own_work_by_status_aggregate(persons, legs, households)


def _raw():
    """Three households in two Kreise, seven persons, four legs.

    ==========  =====  =====  ======  ======  =========================================
    pid         kreis    age  V_ERW   weight  day
    ==========  =====  =====  ======  ======  =========================================
    1_1         03101     40  9          1.0  work leg (E_ZWECK_9 1) -- employed, 14+
    1_2         03101     10  6          1.0  education leg (E_ZWECK_9 3) -- under 14
    2_1         03101     70  3          2.0  no leg -- not employed, 14+
    2_2         03101     16  8          1.0  work leg (E_ZWECK_9 2) -- apprentice, 14+
    3_1         03102     30  10         5.0  DROPPED: away from home all day (E_ANZ_WEGE -7)
    3_2         03102      8  6          3.0  education leg (E_ZWECK_9 4) -- under 14
    3_3         03102     50  9          6.0  no leg -- employed, 14+, does NOT work today
    ==========  =====  =====  ======  ======  =========================================

    Household 2 shares Braunschweig's AGS with household 1, so Kreis 03101 holds persons 1_1 to
    2_2 and Kreis 03102 holds 3_1 to 3_3.

    Derivable expectations (weights in brackets):

    * work universe (14+, at home): 03101 = 1_1 [1], 2_1 [2], 2_2 [1]; 03102 = 3_3 [6].
      employed_share 03101 = (1+1)/4 = 0.5, 03102 = 6/6 = 1.0, region = (1+1+6)/10 = **0.8**.
      A MEAN of the two Kreis rates would give 0.75 and an UNWEIGHTED region share 3/4 = 0.75.
    * p_work_employed 03101 = 2/2 = 1.0, 03102 = 0/6 = 0.0, region = (1+1)/8 = **0.25**.
      A mean of the Kreis rates would give 0.5 and an unweighted share 2/3 = 0.667.
    * education band 6-17: 03101 = 1_2 [1, education] and 2_2 [1, none] -> 0.5; 03102 = 3_2
      [3, education] -> 1.0; region = (1+3)/5 = **0.8**. A mean of the Kreis rates would give
      0.75 and an unweighted share 2/3 = 0.667.
    """
    households = pd.DataFrame({"HHNR": [1, 2, 3], "AGS": [3101000, 3101000, 3102000]})
    persons = pd.DataFrame({
        "HHNR": [1, 1, 2, 2, 3, 3, 3], "PNR": [1, 2, 1, 2, 1, 2, 3],
        "V_ALTER": [40, 10, 70, 16, 30, 8, 50], "V_ERW": [9, 6, 3, 8, 10, 6, 9],
        "E_ANZ_WEGE": [3, 2, 0, 2, -7, 2, 4],
        "GEWICHT_P_ZENSUS": [1.0, 1.0, 2.0, 1.0, 5.0, 3.0, 6.0],
        "MITTL_WERKTAG": [1] * 7})
    wege = pd.DataFrame({"HHNR": [1, 1, 2, 3], "PNR": [1, 2, 2, 2], "E_ZWECK_9": [1, 3, 2, 4]})
    return persons, wege, households


# --------------------------------------------------------------------------- universe
def test_universe_drops_away_persons_and_counts_them():
    persons, wege, households = _raw()
    out, excl = spu.prepare_universe_persons(persons, households)
    assert excl["away_from_home"] == 1 and "3_1" not in set(out["pid"])


def test_universe_columns_and_employed_flag():
    """The apprentice (V_ERW 8) is employed under decision Q5; V_ERW 3 and 6 are not."""
    persons, wege, households = _raw()
    out, _ = spu.prepare_universe_persons(persons, households)
    assert list(out.columns) == ["pid", "kreis", "weight", "age", "employed"]
    employed = out.set_index("pid")["employed"]
    assert bool(employed["1_1"]) and bool(employed["2_2"]) and bool(employed["3_3"])
    assert not bool(employed["2_1"]) and not bool(employed["1_2"])
    assert out.set_index("pid").loc["2_2", "kreis"] == "03101"
    assert out.set_index("pid").loc["3_3", "kreis"] == "03102"


def test_universe_counts_missing_weight_and_missing_kreis():
    persons, wege, households = _raw()
    persons.loc[0, "GEWICHT_P_ZENSUS"] = -9.0          # invalid weight -> excluded
    households.loc[2, "AGS"] = -10                     # sentinel AGS -> no Kreis for 3_2, 3_3
    out, excl = spu.prepare_universe_persons(persons, households)
    assert excl["missing_weight"] == 1 and "1_1" not in set(out["pid"])
    assert excl["missing_kreis"] == 2
    assert not {"3_2", "3_3"} & set(out["pid"])


def test_universe_raises_on_a_foreign_reporting_day():
    persons, wege, households = _raw()
    persons.loc[0, "MITTL_WERKTAG"] = 0
    with pytest.raises(ValueError, match="MITTL_WERKTAG"):
        spu.prepare_universe_persons(persons, households)


def test_universe_raises_on_an_unexpected_negative_trip_count():
    """A negative E_ANZ_WEGE other than -7 would be silently swallowed by 'E_ANZ_WEGE >= 0'."""
    persons, wege, households = _raw()
    persons.loc[2, "E_ANZ_WEGE"] = -10
    with pytest.raises(ValueError, match="E_ANZ_WEGE"):
        spu.prepare_universe_persons(persons, households)


@pytest.mark.parametrize("non_numeric", ["not stated", "n/a", "", "  ", "keine Angabe"])
def test_universe_raises_on_a_non_numeric_trip_count(non_numeric):
    """Controller ruling R16: a non-numeric E_ANZ_WEGE coerces to NaN, which passes both
    'NaN < 0' and 'NaN == -7' as False -- the person would stay in the universe with an unknown
    reporting-day state and appear in NO exclusion class. It must raise, not slip through.

    Parametrised over several shapes of "not a number" -- a word, an abbreviation, an empty
    cell, a whitespace-only cell and the German label a mis-delivered SrV export actually
    carries -- because the guard must key on the COERCION result, not on any particular text.
    The German literal is verbatim survey content and belongs here (the English-only rule
    governs identifiers, comments and messages, not the data a fixture imitates, #368 review),
    but it is only ONE of the values: a guard that matched that label rather than the NaN
    would pass on it and let every other non-numeric cell through, which the four
    English/empty cases are what catch.
    """
    persons, wege, households = _raw()
    persons["E_ANZ_WEGE"] = persons["E_ANZ_WEGE"].astype(object)
    persons.loc[2, "E_ANZ_WEGE"] = non_numeric
    with pytest.raises(ValueError, match="non-numeric E_ANZ_WEGE"):
        spu.prepare_universe_persons(persons, households)


def test_universe_raises_on_a_kreis_outside_zgb():
    persons, wege, households = _raw()
    households.loc[2, "AGS"] = 9162000                 # Munich: outside the surveyed region
    with pytest.raises(ValueError, match="ZGB"):
        spu.prepare_universe_persons(persons, households)


# --------------------------------------------------------------------------- work aggregate
def test_work_by_employment_conditional_rates_by_hand():
    persons, wege, households = _raw()
    df, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    k = df[df["code"] == "03101"].iloc[0]
    # 14+ in 03101: 1/1 (employed V_ERW 9, work leg), 2/1 (V_ERW 3 not employed, no work, w=2),
    # 2/2 (apprentice V_ERW 8 -> EMPLOYED by decision Q5, work leg E_ZWECK_9 2, w=1)
    assert k["n_unweighted"] == 3 and k["n_employed_unweighted"] == 2
    assert k["p_work_employed"] == pytest.approx(1.0) and k["p_work_nonemployed"] == pytest.approx(0.0)
    assert k["employed_share"] == pytest.approx(2.0 / 4.0)
    assert (df["level"] == "total").sum() == 1 and df.loc[df["level"] == "total", "code"].iloc[0] == "03ZGB"


def test_work_shares_are_weighted_and_pooled_over_persons():
    """The region row must be a WEIGHTED share pooled over persons, not an unweighted count and
    not a mean of the Kreis rates. The fixture is built so all three answers differ (see
    :func:`_raw`): employed_share 0.8 pooled vs 0.75 either wrong way, p_work_employed 0.25
    pooled vs 0.5 as a mean of Kreis rates vs 0.667 unweighted.
    """
    persons, wege, households = _raw()
    df, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    by_code = df.set_index("code")

    assert by_code.loc["03101", "employed_share"] == pytest.approx(2.0 / 4.0)
    assert by_code.loc["03102", "employed_share"] == pytest.approx(1.0)
    assert by_code.loc["03102", "n_unweighted"] == 1
    assert by_code.loc["03102", "p_work_employed"] == pytest.approx(0.0)
    assert pd.isna(by_code.loc["03102", "p_work_nonemployed"])   # no non-employed person there

    total = by_code.loc["03ZGB"]
    assert total["n_unweighted"] == 4 and total["n_employed_unweighted"] == 3
    assert total["employed_share"] == pytest.approx((1.0 + 1.0 + 6.0) / 10.0)      # 0.8
    assert total["employed_share"] != pytest.approx(0.75)                          # mean/unweighted
    assert total["p_work_employed"] == pytest.approx((1.0 + 1.0) / 8.0)            # 0.25
    assert total["p_work_employed"] != pytest.approx(0.5)                          # mean of rates
    assert total["p_work_employed"] != pytest.approx(2.0 / 3.0)                    # unweighted
    assert total["p_work_nonemployed"] == pytest.approx(0.0)


def test_work_by_employment_columns_and_universe_age_bound():
    persons, wege, households = _raw()
    df, diagnostics = spu.build_work_by_employment_aggregate(persons, wege, households)
    assert list(df.columns) == ["code", "level", "n_unweighted", "n_employed_unweighted",
                                "n_nonemployed_unweighted", "employed_share", "p_work_employed",
                                "p_work_nonemployed"]
    # Both Kreise have 14+ persons (03101: 1_1, 2_1, 2_2; 03102: 3_3 -- 3_1 was away), so the
    # region row pools 4 persons and the Kreis rows sum to it.
    total = df[df["level"] == "total"].iloc[0]
    assert total["n_unweighted"] == 4
    assert df.loc[df["level"] == "kreis", "n_unweighted"].sum() == 4
    assert diagnostics["away_from_home"] == 1
    assert diagnostics["n_below_min_age"] == 2          # 1_2 (age 10) and 3_2 (age 8)


def test_work_by_employment_nan_share_when_a_class_is_empty():
    """No employed person in a Kreis must give NaN, never a silent 0.0."""
    persons, wege, households = _raw()
    persons.loc[[0, 3], "V_ERW"] = 3                   # 1_1 and 2_2 become non-employed
    df, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    k = df[df["code"] == "03101"].iloc[0]
    assert k["n_employed_unweighted"] == 0
    assert pd.isna(k["p_work_employed"])
    assert k["p_work_nonemployed"] == pytest.approx(2.0 / 4.0)   # 1_1 (w=1) and 2_2 (w=1) work


# --------------------------------------------------------------------------- education aggregate
def test_education_by_age_bands_and_total():
    persons, wege, households = _raw()
    df, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    k617 = df[(df["code"] == "03101") & (df["band"] == "education_6_17")].iloc[0]
    assert k617["n_unweighted"] == 2 and k617["p_education"] == pytest.approx(0.5)   # 1/2 edu (w1), 2/2 no edu (w1)
    assert set(df["band"]) == {"education_0_5", "education_6_17", "education_18plus"}


def test_education_share_is_weighted_and_pooled_over_persons():
    """Same weighting/pooling proof as for the work table, on the column that carries four of
    the five committed education numbers: 03102's single 6-17 person carries weight 3.0, so the
    region 6-17 rate is 0.8 pooled, 0.75 as a mean of the Kreis rates and 0.667 unweighted.
    """
    persons, wege, households = _raw()
    df, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    band = df[df["band"] == "education_6_17"].set_index("code")

    assert band.loc["03101", "p_education"] == pytest.approx(0.5)
    assert band.loc["03102", "p_education"] == pytest.approx(1.0)
    assert band.loc["03102", "n_unweighted"] == 1

    total = band.loc[spu.REGION_CODE]
    assert total["n_unweighted"] == 3
    assert total["p_education"] == pytest.approx((1.0 + 3.0) / 5.0)     # 0.8
    assert total["p_education"] != pytest.approx(0.75)                  # mean of the Kreis rates
    assert total["p_education"] != pytest.approx(2.0 / 3.0)             # unweighted


def test_education_by_age_emits_empty_bands_with_nan():
    """No 0-5 person exists in the fixture: the band row is emitted with n=0 and a NaN share."""
    persons, wege, households = _raw()
    # The fixture geography, not the full ZGB default, so this stays a test about empty BANDS:
    # with the default the six Kreise the fixture has no person for would add zero rows of their
    # own and the count below would measure the geography instead.
    df, _ = spu.build_education_by_age_aggregate(persons, wege, households,
                                                 expected_kreise=("03101", "03102"))
    assert list(df.columns) == ["code", "level", "band", "n_unweighted", "p_education"]
    zero_to_five = df[df["band"] == "education_0_5"]
    assert len(zero_to_five) == 3                      # 03101, 03102 and the region total
    assert (zero_to_five["n_unweighted"] == 0).all() and zero_to_five["p_education"].isna().all()
    total_617 = df[(df["level"] == "total") & (df["band"] == "education_6_17")].iloc[0]
    assert total_617["code"] == spu.REGION_CODE and total_617["n_unweighted"] == 3


# --------------------------------------------------------------------------- invariants
def test_invariants_reject_a_kreis_sum_that_does_not_match_the_total():
    persons, wege, households = _raw()
    w, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    e, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    spu.check_invariants(w, e)
    with pytest.raises(ValueError, match="n_unweighted"):
        spu.check_invariants(w.assign(n_unweighted=w["n_unweighted"] + 1), e)


def test_invariants_reject_a_broken_education_band_total():
    persons, wege, households = _raw()
    w, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    e, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    broken = e.copy()
    mask = (broken["level"] == "total") & (broken["band"] == "education_6_17")
    broken.loc[mask, "n_unweighted"] = 99
    with pytest.raises(ValueError, match="n_unweighted"):
        spu.check_invariants(w, broken)


def test_invariants_reject_a_share_outside_the_unit_interval():
    persons, wege, households = _raw()
    w, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    e, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    with pytest.raises(ValueError, match="p_work_employed"):
        spu.check_invariants(w.assign(p_work_employed=1.5), e)


# --------------------------------------------------------------------------- row-set contract
def test_work_table_emits_a_zero_row_for_a_kreis_without_persons():
    """A Kreis with no person in the delivery is a ZERO row, never an absent one (issue #405).

    The row set is taken from the expected geography, not from the data, so a reader never has
    to know how many Kreise to expect: a Kreis that the delivery does not cover is visible as
    ``n_unweighted == 0`` with NaN (not 0.0) shares instead of as a table one row shorter. This
    is the convention the sibling builder
    :func:`braunschweig.calibration.srv_work_participation.build_srv_work_participation`
    already follows, and the one this module already applies to empty age BANDS.
    """
    persons, wege, households = _raw()
    df, _ = spu.build_work_by_employment_aggregate(
        persons, wege, households, expected_kreise=("03101", "03102", WOLFSBURG_KREIS))
    row = df[df["code"] == WOLFSBURG_KREIS].iloc[0]
    assert row["level"] == spu.LEVEL_KREIS
    assert row["n_unweighted"] == 0
    assert row["n_employed_unweighted"] == 0 and row["n_nonemployed_unweighted"] == 0
    assert all(pd.isna(row[column]) for column in spu.WORK_SHARE_COLUMNS)


def test_education_table_emits_zero_band_rows_for_a_kreis_without_persons():
    """Every band of an uncovered Kreis is emitted too -- a consumer reading one band must not
    have to discover that this Kreis is the one with no rows at all."""
    persons, wege, households = _raw()
    df, _ = spu.build_education_by_age_aggregate(
        persons, wege, households, expected_kreise=("03101", "03102", WOLFSBURG_KREIS))
    rows = df[df["code"] == WOLFSBURG_KREIS]
    assert set(rows["band"]) == {band for band, _, _ in spu.EDUCATION_AGE_BANDS}
    assert (rows["n_unweighted"] == 0).all()
    assert rows["p_education"].isna().all()


def test_zero_rows_preserve_every_invariant():
    """A zero row adds nothing to the Kreis sum, so the region row stays exactly the union of
    the Kreis rows -- the property the target builder relies on."""
    work, education = _fixture_tables(("03101", "03102", WOLFSBURG_KREIS))
    spu.check_invariants(work, education)


# --------------------------------------------------------------------------- Kreis coverage
def _fixture_tables(expected_kreise=("03101", "03102")):
    persons, wege, households = _raw()
    work, _ = spu.build_work_by_employment_aggregate(persons, wege, households,
                                                     expected_kreise=expected_kreise)
    education, _ = spu.build_education_by_age_aggregate(persons, wege, households,
                                                        expected_kreise=expected_kreise)
    return work, education


def test_kreis_coverage_accepts_the_fixture_geography():
    work, education = _fixture_tables()
    spu.check_kreis_coverage(work, education, expected_kreise=("03101", "03102"),
                             unsurveyed_kreise=())


def test_kreis_coverage_accepts_a_zero_row_for_the_unsurveyed_kreis():
    """Wolfsburg is not surveyed by SrV, so its ZERO row must never be an error."""
    work, education = _fixture_tables(("03101", "03102", WOLFSBURG_KREIS))
    spu.check_kreis_coverage(work, education,
                             expected_kreise=("03101", "03102", WOLFSBURG_KREIS))


def test_kreis_coverage_rejects_a_surveyed_kreis_that_collapsed_to_zero():
    """The detection power the old data-driven row set provided, restored at its new shape.

    When a Kreis with no person produced NO row, a lost Kreis showed up as a missing row. Now
    it shows up as a zero row, so coverage must reject a SURVEYED Kreis whose count is zero --
    otherwise a delivery that lost a Kreis would pass every check while shipping a hole.
    """
    work, education = _fixture_tables(("03101", "03102", WOLFSBURG_KREIS))
    work.loc[work["code"] == "03102", ["n_unweighted", "n_employed_unweighted",
                                       "n_nonemployed_unweighted"]] = 0
    with pytest.raises(ValueError, match="03102"):
        spu.check_kreis_coverage(work, education,
                                 expected_kreise=("03101", "03102", WOLFSBURG_KREIS))


def test_kreis_coverage_rejects_persons_for_an_unsurveyed_kreis():
    """A delivery that suddenly covers Wolfsburg must stop the extraction, not pass silently.

    Every downstream consumer carries a documented ASSUMPTION that Wolfsburg's rates are taken
    from the region total because SrV does not survey it. Real data for that Kreis makes the
    assumption stale while it keeps being applied -- the module's "the extraction raises, it
    never adapts" rule covers exactly this case.
    """
    work, education = _fixture_tables(("03101", "03102", WOLFSBURG_KREIS))
    work.loc[work["code"] == WOLFSBURG_KREIS, "n_unweighted"] = 7
    work.loc[work["code"] == WOLFSBURG_KREIS, "n_nonemployed_unweighted"] = 7
    with pytest.raises(ValueError, match=WOLFSBURG_KREIS):
        spu.check_kreis_coverage(work, education,
                                 expected_kreise=("03101", "03102", WOLFSBURG_KREIS))


def test_kreis_coverage_rejects_a_missing_surveyed_kreis():
    """The builders now always emit the full row set, but a hand-edited or externally produced
    table can still be short, so the presence check stays (fix round 1, item 2)."""
    work, education = _fixture_tables()
    spu.check_invariants(work, education)              # the invariants alone do NOT catch it
    with pytest.raises(ValueError, match="03153"):     # Goslar has no row in the fixture
        spu.check_kreis_coverage(work, education, expected_kreise=ZGB_KREISE)


def test_kreis_coverage_rejects_a_kreis_row_outside_the_expected_set():
    work, education = _fixture_tables()
    with pytest.raises(ValueError, match="03102"):
        spu.check_kreis_coverage(work, education, expected_kreise=("03101",),
                                 unsurveyed_kreise=())


# --------------------------------------------------------------------------- ADR-0117
def test_an_unreadable_employment_code_becomes_unknown_not_not_employed():
    """SrV codes a refusal / implausible answer as a NEGATIVE V_ERW.

    Before ADR-0117 such a person silently became "not employed", which put a non-answer into the
    DENOMINATOR of the employed share the work control is built from. The flag is now a nullable
    boolean and carries pd.NA instead, so no consumer can mistake the non-answer for an answer.
    The person STAYS in the universe: their education participation is perfectly readable, and
    the education control does not look at employment at all.
    """
    persons, _wege, households = _raw()
    persons.loc[0, "V_ERW"] = -10          # person 1_1: employed (V_ERW 9) -> unreadable
    out, _excl = spu.prepare_universe_persons(persons, households)
    assert "1_1" in set(out["pid"])                     # still in the universe
    flag = out.set_index("pid")["employed"]
    assert pd.isna(flag["1_1"])                         # ... but with no employment answer
    assert bool(flag["2_2"]) and not bool(flag["2_1"])  # the others are untouched


def test_the_work_control_drops_the_unknown_status_and_renormalises():
    persons, wege, households = _raw()
    base_table, _ = spu.build_work_by_employment_aggregate(persons, wege, households)
    base_region = base_table[base_table["level"] == spu.LEVEL_TOTAL].iloc[0]["employed_share"]
    # One extra 14+ person of the same Kreis whose employment code cannot be read, with a large
    # weight: counted as "not employed" it would drag the regional share down by a third.
    extra = persons.iloc[[0]].copy()
    extra["PNR"] = 9
    extra["V_ERW"] = -8
    extra["GEWICHT_P_ZENSUS"] = 50.0
    table, diagnostics = spu.build_work_by_employment_aggregate(
        pd.concat([persons, extra], ignore_index=True), wege, households)
    region = table[table["level"] == spu.LEVEL_TOTAL].iloc[0]["employed_share"]
    assert diagnostics["n_unknown_employment_status"] == 1
    assert region == pytest.approx(base_region)   # a non-answer moves the target by nothing


def test_the_education_control_keeps_a_person_with_an_unreadable_employment_code():
    """The narrow fix: the employment non-answer must not shrink the EDUCATION universe."""
    persons, wege, households = _raw()
    base, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    persons.loc[0, "V_ERW"] = -10
    after, _ = spu.build_education_by_age_aggregate(persons, wege, households)
    pd.testing.assert_frame_equal(base, after)
