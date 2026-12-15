import pandas as pd
import pytest


def _report(days, *, mid=None, srv=None):
    from braunschweig.analysis.synthesis.home_office_report import summarise_days

    return summarise_days(
        days,
        {"mid": pd.DataFrame(mid), "srv": pd.DataFrame(srv)},
    )


def _days(n=200):
    days = pd.DataFrame(
        {
            "person_id": range(n),
            "hts_id": range(n),
            "kreis": "03101",
            "age_band": "20_29",
            "school_class": "with",
            "commute_day_state": "at_workplace",
            "day_absence_state": "present",
            "origin": "original",
            "srv_in_scope": True,
            "srv_class": "neither",
            "own_arrival": False,
            "mid_any_home": False,
            "mid_mixed": False,
            "conflict": False,
            "full_home_possible": False,
        }
    )
    for source in ("original", "effective"):
        days[f"{source}_H_ID"] = range(n)
        days[f"{source}_P_ID"] = 1
        days[f"{source}_P_STARB1"] = 2
        days[f"{source}_starb2"] = 409
        days[f"{source}_kernwo"] = 2
        days[f"{source}_ST_WOTAG"] = 3
        for letter in "ABCDEF":
            days[f"{source}_P_STARB2_{letter}"] = pd.NA
    return days


def _srv(plain=0.141772, corrected=0.127303, variant="plain"):
    return [
        {
            "weight_variant": weight_variant,
            "geography": "zgb",
            "age_band": "all",
            "school_class": "all",
            "measure": "full_home",
            "n_persons": 8016,
            "n_households": 5155,
            "kish_persons": 3140.38 if weight_variant == "school_corrected" else 3564.78,
            "weighted_base": 42.0,
            "share": share,
        }
        for weight_variant, share in ((variant, plain), ("school_corrected", corrected))
        if share is not None
    ]


def _overall(frame):
    return frame.query("age_band == 'all' and school_class == 'all'")


def test_report_has_no_personal_keys_and_reconciles():
    days = _days()
    days.loc[:99, "commute_day_state"] = pd.NA
    days.loc[:19, "day_absence_state"] = "absent_household"
    days.loc[150:169, "school_class"] = "other"
    days.loc[170:189, "age_band"] = "outside"
    days.loc[190:, "kreis"] = "03103"
    days.loc[190:, "srv_in_scope"] = False

    tables = _report(days)
    assert set(tables) == {"coverage", "survey_comparison", "conflicts", "behaviour"}
    for table in tables.values():
        assert not {"person_id", "hts_id", "H_ID", "P_ID", "original_H_ID"} & set(table)
    total = _overall(tables["coverage"]).set_index("population")
    assert total.loc["all_residents", [
        "n_employed", "n_commute_blank", "n_absent_among_blanks", "n_present_among_blanks",
    ]].tolist() == [200, 100, 20, 80]
    assert total.loc["srv_proxy", "n_employed"] == 190
    groups = tables["coverage"].query("population == 'all_residents' and level == 'age_school'")
    assert groups["n_employed"].sum() == 200
    assert groups.query("school_class == 'other'")["n_employed"].sum() == 20
    assert groups.query("age_band == 'outside'")["n_employed"].sum() == 20


def test_suppression_protects_small_residuals_and_repeated_donors():
    days = _days()
    days.loc[:2, "kreis"] = pd.NA
    days.loc[:2, "srv_in_scope"] = False
    days.loc[:9, "commute_day_state"] = pd.NA
    days.loc[:1, "day_absence_state"] = "absent_individual"
    days.loc[20:40, "effective_H_ID"] = 0
    days.loc[20:40, "conflict"] = True

    tables = _report(days)
    coverage = _overall(tables["coverage"]).set_index("population")
    assert coverage.loc["all_residents", "n_employed"] == 200
    assert pd.isna(coverage.loc["srv_proxy", "n_employed"])
    assert coverage.loc["all_residents", "n_commute_blank"] == 10
    assert pd.isna(coverage.loc["all_residents", "n_absent_among_blanks"])
    assert pd.isna(coverage.loc["all_residents", "n_present_among_blanks"])
    conflict = tables["conflicts"].query("population == 'all_residents' and measure == 'conflict'")
    assert conflict["count"].isna().all()
    assert conflict["suppressed"].all()


def test_nested_geographies_cannot_reveal_a_small_outcome_by_subtraction():
    days = _days()
    days.loc[170:, "kreis"] = "03103"
    days.loc[170:, "srv_in_scope"] = False
    days.loc[50:69, "conflict"] = True
    days.loc[170:171, "conflict"] = True

    tables = _report(days)
    conflicts = tables["conflicts"].set_index("population")
    assert conflicts.loc["all_residents", "count"] == 22
    assert pd.isna(conflicts.loc["srv_proxy", "count"])


def test_weight_sensitive_decision_is_inconclusive():
    days = _days()
    days.loc[:32, "srv_class"] = "full_home"
    days.loc[:32, "full_home_possible"] = True
    rows = _overall(_report(days, srv=_srv())["survey_comparison"])
    rows = rows.query("source == 'srv' and measure == 'full_home'").set_index("weight_variant")
    assert rows.loc["plain", "lower_share"] == pytest.approx(0.165)
    assert rows.loc["plain", "status"] == "pass"
    assert rows.loc["school_corrected", "status"] == "fail"
    assert rows.loc["combined", "status"] == "inconclusive"
    assert rows["pooled_share"].map(lambda value: value is None).all()


@pytest.mark.parametrize("travellers, repeated", [(19, False), (10, True), (10, False)])
def test_full_home_travel_protects_the_immobile_remainder(travellers, repeated):
    days = _days(100)
    days.loc[:19, "srv_class"] = "full_home"
    days.loc[:19, "full_home_possible"] = True
    days["travel_on_full_home_day"] = days.index < travellers
    if repeated:
        days.loc[10:19, "effective_H_ID"] = 10
    rows = _report(days)["behaviour"].query("measure == 'travel_on_full_home_day'")
    if travellers == 19 or repeated:
        assert rows.suppressed.all()
        assert rows[["count", "share", "n_denominator"]].isna().all().all()
    else:
        assert rows["count"].eq(10).all()


def test_arrival_details_cannot_reveal_a_single_portal_change_or_closure():
    days = _days(100)
    days.loc[:19, "srv_class"] = "own_trip"
    days.loc[:19, "own_arrival"] = True
    days["in_area_own_arrival"] = days.index < 19
    days["broad_work_arrival"] = days.index < 21
    rows = _report(days)["behaviour"]
    assert rows.query("measure == 'own_arrival'")["count"].eq(20).all()
    assert rows.query("measure in ['in_area_own_arrival', 'broad_work_arrival']").suppressed.all()


def test_p35_unresolved_counts_only_workers_lacking_a_location():
    days = _days(100)
    for source in ("original", "effective"):
        days.loc[:19, f"{source}_P_STARB1"] = 1
        days.loc[:19, f"{source}_P_STARB2_B"] = 1
    days.loc[20:29, "effective_P_STARB1"] = 1
    rows = _report(days)["survey_comparison"].query("source == 'mid' and table_id == 'P35'")
    assert rows.n_denominator.eq(20).all()
    assert rows.query("diary in ['original', 'effective_overlap']").n_unresolved.eq(0).all()
    assert rows.query("diary in ['effective', 'effective_respondents']").n_unresolved.eq(10).all()


def test_p35_exclusive_home_requires_explicit_negatives_elsewhere():
    days = _days(60)
    for source in ("original", "effective"):
        days[f"{source}_P_STARB1"] = 1
        days[f"{source}_P_STARB2_A"] = 1
        for letter in "BCDEF":
            days[f"{source}_P_STARB2_{letter}"] = 0
        days.loc[:19, f"{source}_P_STARB2_E"] = pd.NA
        days.loc[20:39, f"{source}_P_STARB2_E"] = 1
    rows = _report(days)["survey_comparison"].query("source == 'mid' and table_id == 'P35'")
    assert rows.query("measure == 'any_home'").n_numerator.eq(60).all()
    assert rows.query("measure == 'mixed'").n_numerator.eq(20).all()
    assert rows.query("measure == 'home_only'").n_numerator.eq(20).all()


def test_p35_nonresponse_enters_only_the_published_base():
    days = _days(100)
    for source in ("original", "effective"):
        days.loc[:49, f"{source}_P_STARB1"] = 1
        for letter in "ABCDEF":
            days.loc[:39, f"{source}_P_STARB2_{letter}"] = 0
        days.loc[:19, f"{source}_P_STARB2_A"] = 1
        days.loc[20:29, f"{source}_P_STARB2_E"] = 1
        days.loc[30:39, f"{source}_P_STARB2_F"] = 1
    mid = [{"table_id": "P35", "pdf_page": 194, "day_scope": "tue_thu",
            "population": "workers", "measure": "any_home", "share": 0.5,
            "mean_days": None, "n_unweighted": 40, "multiple_response": True, "role": "context"}]
    rows = _report(days, mid=mid)["survey_comparison"].query("source == 'mid' and table_id == 'P35'")
    assert rows.n_denominator.eq(30).all()
    assert rows.n_p35_including_nonresponse.eq(40).all()
    assert rows.query("diary == 'original'").n_unresolved.eq(20).all()
    assert rows.query("measure == 'other_place'").n_numerator.eq(10).all()
    assert rows.query("measure == 'home_only'").n_numerator.eq(20).all()
    home = rows.query("measure == 'any_home' and day_scope == 'tue_thu'")
    assert home.lower_share.eq(2 / 3).all()
    assert home.p35_share_including_nonresponse.eq(0.5).all()
    assert home.lower_difference_pp.iloc[0] == pytest.approx(-0.5)

    days.loc[31:39, "original_P_STARB2_F"] = 0
    rows = _report(days, mid=mid)["survey_comparison"].query(
        "source == 'mid' and table_id == 'P35' and diary == 'original'"
    )
    assert rows.n_denominator.eq(30).all()
    assert rows[["n_p35_including_nonresponse", "p35_share_including_nonresponse",
                 "lower_difference_pp", "upper_difference_pp"]].isna().all().all()


@pytest.mark.parametrize("where", ["valid", "published", "extra", "repeated_original"])
def test_p35_protects_the_remainder_inside_each_paired_denominator(where):
    days = _days(100)
    for source in ("original", "effective"):
        days.loc[:40, f"{source}_P_STARB1"] = 1
        for letter in "ABCDEF":
            days.loc[:40, f"{source}_P_STARB2_{letter}"] = 0
    days.loc[:19, "original_P_STARB2_A"] = 1
    days.loc[20:40, "original_P_STARB2_F"] = 1
    days.loc[:39, "effective_P_STARB2_A"] = 1
    days.loc[20:40, "effective_P_STARB2_B"] = 1
    if where == "valid":
        days.loc[20, ["original_P_STARB2_F", "original_P_STARB2_B"]] = [0, 1]
        days.loc[20, "effective_P_STARB2_A"] = 0
        days.loc[10:20, "effective_P_STARB2_B"] = 1
    if where in ("extra", "repeated_original"):
        days.loc[:19, "effective_P_STARB2_A"] = 0
        days.loc[:19, "effective_P_STARB2_B"] = 1
    if where == "repeated_original":
        days.loc[40, "effective_P_STARB2_A"] = 1
        days.loc[20:40, "original_H_ID"] = 20

    rows = _report(days)["survey_comparison"].query(
        "source == 'mid' and table_id == 'P35' and diary == 'effective_overlap'"
    )
    if where == "valid":
        assert rows.n_denominator.isna().all()
    else:
        assert rows.n_denominator.eq(20).all()
    assert rows[["n_p35_including_nonresponse", "p35_share_including_nonresponse"]].isna().all().all()


@pytest.mark.parametrize("positive, repeated", [(1, None), (19, None), (10, "original"), (10, "effective"), (10, None)])
@pytest.mark.parametrize("table", ["P34.3", "P35"])
def test_effective_minus_paired_protects_both_sides_and_both_households(table, positive, repeated):
    days = _days(100)
    if table == "P35":
        for source, stop in [("original", 40), ("effective", 60)]:
            days.loc[:stop - 1, f"{source}_P_STARB1"] = 1
            days.loc[:19, f"{source}_P_STARB2_A"] = 1
            days.loc[20:stop - 1, f"{source}_P_STARB2_B"] = 1
        days.loc[40:39 + positive, "effective_P_STARB2_A"] = 1
        days.loc[40:39 + positive, "effective_P_STARB2_B"] = 0
        measure = "any_home"
    else:
        days.loc[40:, "original_P_STARB1"] = 202
        days.loc[60:, "effective_P_STARB1"] = 202
        days.loc[:19, "effective_P_STARB1"] = 1
        days.loc[40:39 + positive, "effective_P_STARB1"] = 1
        measure = "worked"
    if repeated:
        days.loc[40:49, f"{repeated}_H_ID"] = 40

    mid = _report(days)["survey_comparison"].query("source == 'mid'")
    rows = mid.query("measure == @measure")
    paired = rows.query("diary == 'effective_overlap'")
    larger = rows.query("diary in ['effective', 'effective_respondents']")
    assert paired.n_denominator.eq(40).all() and paired.n_numerator.eq(20).all()
    if positive == 10 and not repeated:
        assert larger.n_numerator.eq(30).all()
    else:
        assert larger[["n_numerator", "n_denominator", "lower_share", "upper_share",
                       "n_p35_including_nonresponse", "p35_share_including_nonresponse"]].isna().all().all()
        if table == "P34.3" and positive == 1:
            locations = mid.query("diary in ['effective', 'effective_respondents'] and table_id == 'P35'")
            assert locations.n_unresolved.isna().all()  # Valid plus unresolved reveals the workers.


def test_p35_protects_one_extra_nonresponse_when_p34_reveals_total_workers():
    days = _days(100)
    for source, last in [("original", 58), ("effective", 59)]:
        days.loc[:last, f"{source}_P_STARB1"] = 1
        days.loc[:39, f"{source}_P_STARB2_A"] = 1
        days.loc[40:last, f"{source}_P_STARB2_F"] = 1
    rows = _report(days)["survey_comparison"].query("source == 'mid' and diary == 'effective_overlap'")
    places = rows.query("table_id == 'P35'")
    assert rows.query("measure == 'worked'").n_numerator.eq(60).all()
    assert places.n_denominator.eq(40).all()
    assert places[["n_unresolved", "n_p35_including_nonresponse"]].isna().all().all()


@pytest.mark.parametrize("outside_home", [1, 10])
def test_p35_original_nonresponse_can_leave_a_small_published_gap_only(outside_home):
    days = _days(100)
    for source in ("original", "effective"):
        days.loc[:39, f"{source}_P_STARB1"] = 1
        days.loc[:19, f"{source}_P_STARB2_A"] = 1
        days.loc[20:39, f"{source}_P_STARB2_B"] = 1
    days.loc[40:59, "original_P_STARB1"] = 1
    days.loc[40:59, "original_P_STARB2_F"] = 1
    days.loc[40:79, "effective_P_STARB1"] = 1
    days.loc[40:49, "effective_P_STARB2_A"] = 1
    days.loc[50:59, "effective_P_STARB2_B"] = 1
    days.loc[60:59 + outside_home, "effective_P_STARB2_A"] = 1
    days.loc[60 + outside_home:79, "effective_P_STARB2_B"] = 1

    rows = _report(days)["survey_comparison"].query("source == 'mid' and measure == 'any_home'")
    paired = rows.query("diary == 'effective_overlap'")
    larger = rows.query("diary in ['effective', 'effective_respondents']")
    assert paired.n_denominator.eq(40).all() and larger.n_denominator.eq(80).all()
    assert larger.n_numerator.eq(30 + outside_home).all()
    if outside_home == 1:
        # The effective numerator is the same with and without F.
        assert paired[["n_p35_including_nonresponse", "p35_share_including_nonresponse"]].isna().all().all()
    else:
        assert paired.n_p35_including_nonresponse.eq(60).all()
        assert paired.p35_share_including_nonresponse.eq(0.5).all()


def test_interview_coverage_uses_original_answers_and_protects_rare_modes():
    days = _days(100)
    days["original_MODE"] = [1] * 60 + [2] * 40
    days.loc[:19, "original_P_STARB1"] = 202
    days.loc[60:, "original_P_STARB1"] = 206
    mode = _report(days)["coverage"].query("level == 'interview_mode'").set_index("interview_mode")
    assert mode.n_employed.to_dict() == {"1": 60, "2": 40}
    assert mode.n_original_missing_work.to_dict() == {"1": 20, "2": 40}
    days.loc[92:, "original_MODE"] = 3
    assert _report(days)["coverage"].query("level == 'interview_mode'").empty


def test_unknown_days_and_missing_weight_variant_are_not_agreement():
    days = _days()
    days.loc[:19, "srv_class"] = "full_home"
    days.loc[20:49, "srv_class"] = "unknown"
    days.loc[:39, "full_home_possible"] = True
    rows = _overall(_report(days, srv=_srv(corrected=None))["survey_comparison"])
    rows = rows.query("source == 'srv' and measure == 'full_home'").set_index("weight_variant")
    assert rows.loc["plain", ["lower_share", "upper_share"]].tolist() == [0.1, 0.2]
    assert rows.loc["plain", "status"] == "inconclusive"
    assert rows.loc["school_corrected", "status"] == "missing_reference"
    assert rows.loc["combined", "status"] == "inconclusive"


def test_weight_variant_comes_from_provenance():
    days = _days()
    for weight in ("school_corrected", "unidentified"):
        rows = _report(days, srv=_srv(plain=0.23, corrected=None, variant=weight))["survey_comparison"]
        rows = _overall(rows).query("source == 'srv' and measure == 'full_home'").set_index("weight_variant")
        assert rows.loc["plain", "status"] == "missing_reference"
        assert rows.loc["combined", "status"] == "inconclusive"
        if weight == "school_corrected":
            assert rows.loc[weight, "reference_share"] == 0.23


def test_different_srv_samples_cannot_support_a_weight_sensitivity_decision():
    srv = _srv(plain=0.1, corrected=0.1)
    srv[1]["n_persons"] -= 1
    with pytest.raises(ValueError, match="different respondent bases"):
        _report(_days(), srv=srv)


def test_mechanism_separates_inherited_matches_and_transfers():
    days = _days()
    days["mechanism_eligible"] = days.index < 100
    days["distance_bin"] = "lt10"
    days["replacement_executed"] = False
    days.loc[:19, "commute_day_state"] = pd.NA
    days.loc[:19, "original_P_STARB1"] = 1
    days.loc[:19, "original_starb2"] = 1
    days.loc[20:39, "replacement_executed"] = True
    days.loc[100:129, "replacement_executed"] = True
    days.loc[180:, "distance_bin"] = pd.NA
    rows = _report(days)["behaviour"]
    mechanism = rows.query("measure == 'mechanism_home'").set_index(["population", "distance_bin"])
    assert mechanism.loc[("mid_comparable", "lt10"), [
        "n_denominator", "n_inherited", "n_matched", "count", "share",
    ]].tolist() == [100, 20, 20, 40, 0.4]
    assert mechanism.loc[("outside_reference", "lt10"), "n_matched"] == 30
    assert pd.isna(mechanism.loc[("outside_reference", "lt10"), "share"])
    assert mechanism.loc[("outside_reference", "no_usable_distance"), "n_denominator"] == 20


def test_source_repetition_and_weekday_are_audited_without_donor_keys():
    days = _days()
    days["effective_H_ID"] = days["effective_H_ID"] // 2
    days.loc[:19, "effective_ST_WOTAG"] = 2
    tables = _report(days)
    behaviour = tables["behaviour"]
    counts = behaviour.query("measure == 'diary_weekday' and diary == 'effective'").set_index("weekday")
    assert counts.loc[2, "count"] == 20
    assert counts.loc[3, "count"] == 180
    coverage = _overall(tables["coverage"]).set_index("population")
    total = coverage.loc["all_residents"]
    assert total["n_original_donor_households"] == 200
    assert total["n_effective_donor_households"] == 100
    assert total["effective_household_concentration"] == pytest.approx(0.01)


def test_mid_denominators_and_candidate_pairs_stay_distinct():
    days = _days()
    days.loc[:99, "original_P_STARB1"] = 1
    days.loc[180:, "original_P_STARB1"] = 9
    days.loc[:39, "original_P_STARB2_A"] = 1
    days.loc[20:79, "original_P_STARB2_B"] = 1
    days.loc[160:179, "original_kernwo"] = 1
    days.loc[160:179, "srv_in_scope"] = False
    days.loc[:59, "effective_P_STARB1"] = 1
    days.loc[:39, "effective_P_STARB2_A"] = 1
    days.loc[:59, "effective_kernwo"] = 1
    home_ref = {
        "table_id": "P35", "pdf_page": 194, "day_scope": "tue_thu",
        "population": "workers_with_location", "measure": "any_home", "share": 0.17,
        "mean_days": None, "n_unweighted": 499, "multiple_response": True, "role": "context",
    }
    mid = [
        home_ref,
        {**home_ref, "measure": "usual", "share": 0.81},
        {**home_ref, "table_id": "P14.2", "measure": "mean_days_per_week",
         "day_scope": "usual", "share": None, "mean_days": 2.7},
    ]
    rows = _overall(_report(days, mid=mid, srv=_srv())["survey_comparison"])
    original = rows.query("source == 'mid' and diary == 'original' and day_scope == 'tue_thu'")
    original = original.set_index("measure")
    assert original.loc["worked", ["n_numerator", "n_denominator"]].tolist() == [100, 160]
    assert original.loc["any_home", ["n_numerator", "n_denominator"]].tolist() == [40, 80]
    assert original.loc["usual_workplace", "reference_share"] == 0.81
    assert original.loc["usual_workplace", "reference_upper_share"] == pytest.approx(0.815)
    assert original.loc["mixed", "n_numerator"] == 20
    effective = rows.query(
        "source == 'mid' and diary == 'effective' and day_scope == 'tue_thu' and measure == 'any_home'"
    ).iloc[0]
    assert effective[["n_numerator", "n_denominator"]].tolist() == [40, 40]
    overlap = rows.query(
        "source == 'mid' and diary == 'effective_overlap' and day_scope == 'tue_thu' and measure == 'any_home'"
    ).iloc[0]
    assert overlap["n_denominator"] == 0
    pairs = rows.query("source == 'compatibility' and candidate == 'p35_home_vs_srv_full_home'")
    assert set(pairs["weight_variant"]) == {"plain", "school_corrected"}
    assert pairs["status"].eq("not_comparable").all()
    assert pairs["reference_n_persons"].eq(499).all()
    assert pairs["reference_kish_persons"].isna().all()
    weekly = rows.query("source == 'compatibility' and candidate == 'p14_frequency_vs_srv_weekly'")
    assert weekly["reference_mean_days"].eq(2.7).all()


def test_municipality_footprint_separate_from_seven_district_proxy():
    days = _days()
    days["srv_municipality"] = days.person_id.lt(140)
    result = _overall(_report(days, srv=_srv())["survey_comparison"])
    paired = result.query("source == 'srv' and measure == 'full_home' and weight_variant == 'combined'")
    assert paired.set_index("model_geography").n_denominator.to_dict() == {
        "surveyed_municipalities": 140, "seven_kreis_proxy": 200,
    }

def test_present_blanks_reconcile_both_before_and_after_chain_repair():
    days = _days(120)
    days["commute_day_state"] = pd.NA
    for source in ["original", "effective"]:
        days.loc[20:99, source + "_P_STARB1"] = 1
        for start, code in [(20, 1), (40, 2), (60, 3), (80, 99)]:
            days.loc[start:start + 19, source + "_starb2"] = code
        days.loc[100:, source + "_P_STARB1"] = 202
    days.loc[40:59, "effective_P_STARB1"] = 2
    coverage = _report(days)["coverage"]
    total = coverage.query("level == 'total' and population == 'all_residents'").iloc[0]
    for source in ["original", "effective"]:
        split = total.filter(like=f"present_blank_{source}_")
        assert len(split) == 6 and split.sum() == 120
    assert total["present_blank_original_usual"] == 20
    assert total["present_blank_effective_usual"] == 0
    assert total["present_blank_effective_did_not_work"] == 40
