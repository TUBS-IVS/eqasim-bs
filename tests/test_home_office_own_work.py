"""Own-workplace measurement on fixed resident cohorts."""

import pandas as pd
import pytest

from braunschweig.analysis.synthesis import home_office_archive as archive
from scripts import audit_home_office as cli


def _people():
    n = 60
    people = pd.DataFrame({
        "person_id": range(n), "age": 37, "employed": True,
        "employment_status": "teilzeit", "home_ags": "03101000", "kreis": "03101",
        "original_kernwo": 2, "original_weekday": 3,
        "day_absence_state": "present", "commute_day_state": None,
        "seed_own_arrival": False, "seed_business_trip": False,
        "original_household": range(n), "chain_household": range(n),
        "attribute_household": range(n), "effective_household": range(n),
    })
    return people


def _flags(people):
    trips = pd.DataFrame({
        "person_id": [*range(20), *range(20), *range(20, 40)],
        "trip_index": 0, "preceding_purpose": "home", "following_purpose": "work",
        "is_synthetic_closure": [False] * 20 + [True] * 20 + [False] * 20,
        "to_own_workplace": [False] * 20 + [True] * 40,
    })
    return archive.trip_flags(trips, people.person_id)


def test_own_work_counts_business_and_zero_trip_residents_on_fixed_bases():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work

    people = _people()
    people.loc[50:59, "employed"] = False
    before = _flags(people)
    report = summarise_own_work(people, before, before, before, ["03101000"])
    core = report.query("scope == 'srv_covered_core' and status == 'part_time'")
    pre = core.query("population == 'employment_status_14plus' and stage == 'pre_day'").iloc[0]
    legacy = core.query("population == 'employed_809' and stage == 'diary_change'").iloc[0]
    assert tuple(pre[["denominator", "own", "business_only", "neither"]]) == (60, 20, 20, 20)
    assert tuple(legacy[["denominator", "own", "business_only", "neither"]]) == (50, 20, 20, 10)
    assert pd.isna(pre.own_reference_share)
    assert set(report.loc[report.scope.eq("home_kreis"), "geography"]) == {
        "03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158", "unresolved",
    }


def test_small_stage_loss_cannot_be_inferred_on_repeated_households():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work

    people = _people()
    people.loc[20:29, ["day_absence_state", "chain_household"]] = ["absent_individual", 42]
    people.loc[30:39, "commute_day_state"] = "absent"
    before = _flags(people)
    after = before.assign(own_arrival=False)
    report = summarise_own_work(people, before, after, after, ["03101000"])
    rows = report.query(
        "scope == 'srv_covered_core' and population == 'employment_status_14plus' and status == 'part_time' "
        "and weight_variant != 'plain'"
    ).set_index("stage")
    assert rows.loc["pre_day", "own"] == 20
    assert rows.loc["diary_change", "own"] == 0
    assert rows.loc["after_long_distance_absence", "own"] == 0
    assert pd.isna(rows.loc["after_general_absence", "own"])


def test_small_stage_loss_cannot_be_recovered_from_other_population_or_scope():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work

    people = _people()
    before = _flags(people)
    after = before.copy()
    after.loc[20, "own_arrival"] = False
    references = pd.DataFrame([
        {"population": population, "status": "part_time", "weight_variant": weight,
         "n_persons": 60, "own_share": .4, "business_only_share": .3, "reference_state": "available"}
        for population in ("employment_status_14plus", "employed_809")
        for weight in ("plain", "school_corrected")
    ])
    report = summarise_own_work(people, before, after, after, ["03101000"], references)
    part = report.query("status == 'part_time'")
    assert 19 in part.query("stage == 'diary_change'").own.values
    assert 20 not in part.own.values
    withheld = part.query("stage == 'pre_day' and model_state != 'zero_sample'")
    assert withheld[["denominator", "own_share", "business_only_share", "neither_share",
                     "own_gap_pp", "business_only_gap_pp"]].isna().all().all()


@pytest.mark.parametrize(("monday", "business_only"), [(False, False), (True, False), (True, True)])
def test_core_suppression_extends_to_overlapping_diagnostics(monday, business_only):
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work

    people = _people()
    if business_only:
        people.loc[[0, *range(40, 49)], "employed"] = False
    else:
        people.loc[20, "employed"] = False
    flags = _flags(people)
    if monday:
        # A sizeable non-core group keeps the all-days and weekday cuts publishable
        # on their own, while the core subset can still be recovered from those cuts.
        extra = _people().assign(original_kernwo=1, original_weekday=1)
        people = pd.concat([people, extra.assign(person_id=extra.person_id + 60)], ignore_index=True)
        flags = pd.concat([flags, flags.assign(person_id=flags.person_id + 60)], ignore_index=True)

    report = summarise_own_work(people, flags, flags, flags, ["03101000"])
    stage = report.query("stage == 'pre_day' and status in ['employed', 'part_time']")
    anchor = stage.query("population == 'employed_809' and scope == 'srv_covered_core'")
    protected = stage.query("population == 'employment_status_14plus'")
    if business_only:
        assert anchor.business_only.eq(19).all()
        assert protected.query("scope == 'all_model_days'").own.eq(40).all()
        fields = ["business_only", "neither", "business_only_share", "neither_share"]
    else:
        assert anchor.own.eq(19).all()
        fields = ["denominator", "own", "business_only", "neither", "own_share",
                  "business_only_share", "neither_share"]
    assert protected[fields].isna().all().all()


def test_suppressed_core_status_also_withholds_diagnostic_status_totals():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work

    part = _people()
    full = _people().assign(employment_status="vollzeit")
    part.loc[20, "employed"] = False
    full.loc[20:29, "employed"] = False
    people = pd.concat([part, full.assign(person_id=full.person_id + 60)], ignore_index=True)
    flags = _flags(part)
    flags = pd.concat([flags, flags.assign(person_id=flags.person_id + 60)], ignore_index=True)

    report = summarise_own_work(people, flags, flags, flags, ["03101000"])
    rows = report.query("stage == 'pre_day' and population == 'employment_status_14plus'")
    core = rows.query("scope == 'srv_covered_core'")
    assert core.query("status == 'employed'").own.eq(40).all()
    assert core.query("status in ['part_time', 'full_time']").own.isna().all()
    assert rows.query("scope != 'srv_covered_core' and status == 'employed'").own.isna().all()


def test_opt_in_requires_survey_municipalities(tmp_path, capsys):
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--run-root", str(tmp_path), "--output", str(tmp_path / "out"), "--own-work-by-status"])
    assert "--own-work-by-status requires --srv-raw or --srv-reference" in capsys.readouterr().err


def test_archive_projection_uses_recipient_status_and_original_diary_day():
    residents = pd.DataFrame({
        "person_id": [2, 1], "employed": [False, True], "age": 34,
        "household_id": [9, 8], "hts_id": [51, 52], "chain_source_id": [52, 52],
        "day_absence_state": "present", "commute_day_state": [None, "home"],
    })
    attrs = pd.DataFrame({
        "person_id": [1, 2], "employment_status": ["vollzeit", "teilzeit"],
        "source_H_ID": [12, 11], "source_P_ID": 1, "attribute_source_H_ID": [12, 96],
    })
    source = pd.DataFrame({
        "source_person_id": [51, 52], "H_ID": [11, 12], "P_ID": 1,
        "kernwo": [2, 3], "ST_WOTAG": [3, 5], "raw_own": [False, True], "raw_business": False,
    })
    states = pd.DataFrame({"person_id": [1], "donor_id": [22]})
    replacements = pd.DataFrame({"HP_ID": [22], "H_ID": [54]})
    result = archive.own_work_people(
        attrs, residents, pd.Series({8: "03101", 9: "03101"}),
        pd.Series({8: "03101000", 9: "03101000"}), source, states, replacements,
    ).set_index("person_id")
    assert tuple(result.loc[2, ["employment_status", "original_kernwo", "seed_own_arrival"]]) == (
        "teilzeit", 2, False,
    )
    assert tuple(result.loc[2, ["original_household", "attribute_household", "chain_household",
                                "effective_household"]]) == (11, 96, 12, 12)
    assert result.loc[1, "effective_household"] == 54


def test_reporting_day_reference_keeps_valid_answers_and_prioritises_full_home():
    from braunschweig.analysis.synthesis.home_office_own_work import (
        LEGACY, STATUS_14PLUS, summarise_own_work_srv,
    )

    n = 60
    persons = pd.DataFrame({
        "HHNR": range(n), "PNR": 1, "V_ALTER": 40, "V_ERW": 10,
        "E_ANZ_WEGE": [2] * 40 + [0] * 10 + [-7] * 10,
        "MITTL_WERKTAG": 1, "STICHTAG_WTAG": 3,
        "kreis": "03101",
        "V_WOHNUNG_HO": [1] * 10 + [2] * 40 + [-8] * 10,
        "weight_plain": 1.0, "weight": [2.0] * 20 + [1.0] * 40,
    })
    trips = pd.DataFrame({"HHNR": range(40), "PNR": 1,
                          "V_ZWECK": [1] * 20 + [2] * 20, "E_ZWECK_9": [1] * 20 + [2] * 20})
    households = persons[["HHNR"]].assign(AGS="03101000")
    rows = summarise_own_work_srv(persons, trips, households).query("status == 'part_time'")
    rates = rows.set_index(["population", "weight_variant"])
    assert rates.loc[(STATUS_14PLUS, "plain"), "own_share"] == .4
    assert rates.loc[(STATUS_14PLUS, "school_corrected"), "own_share"] == pytest.approx(40 / 70)
    assert rates.loc[(LEGACY, "plain"), "own_share"] == .2


def _srv_fixture(status, own):
    persons = pd.DataFrame({
        "HHNR": range(len(status)), "PNR": 1, "V_ALTER": 40, "V_ERW": status,
        "E_ANZ_WEGE": 0, "MITTL_WERKTAG": 1, "STICHTAG_WTAG": 3,
        "V_WOHNUNG_HO": 2, "weight_plain": 1.0, "weight": 1.0,
    })
    persons.loc[own, "E_ANZ_WEGE"] = 1
    trips = persons.loc[own, ["HHNR", "PNR"]].assign(V_ZWECK=1, E_ZWECK_9=1)
    households = persons[["HHNR"]].assign(AGS="03101000")
    return persons, trips, households


def test_srv_status_margins_cannot_reveal_one_household():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    inputs = _srv_fixture([9] * 30 + [10] * 30 + [8], [*range(15), *range(30, 45)])
    result = summarise_own_work_srv(*inputs)
    for _, groups in result.groupby(["population", "weight_variant"]):
        samples = groups.set_index("status").n_persons
        assert samples[["employed", "full_time", "part_time"]].isna().any()
        if "apprentice" in samples:
            assert pd.isna(samples.loc["apprentice"])
    restricted = result.loc[result.reference_state.eq("suppressed")]
    assert restricted[["n_persons", "own_share", "business_only_share"]].isna().all().all()


@pytest.mark.parametrize("zero_column", ["weight_plain", "weight"])
def test_srv_zero_weight_households_cannot_support_own_work_rate(zero_column):
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    persons, trips, households = _srv_fixture([10] * 30, list(range(10)))
    persons.loc[:8, zero_column] = 0
    rows = summarise_own_work_srv(persons, trips, households).query("status == 'part_time'")
    assert rows.reference_state.eq("suppressed").all()
    assert rows[["n_persons", "own_share", "business_only_share"]].isna().all().all()


def test_status_day_keeps_unasked_apprentices_and_absentees():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([8] * 30 + [9] * 20 + [-8] * 10, [*range(10), *range(30, 40)])
    people.loc[:29, "V_WOHNUNG_HO"] = -8
    people.loc[20:29, "E_ANZ_WEGE"] = -7
    people.loc[30:39, "V_ALTER"] = 13
    people.loc[40:49, "STICHTAG_WTAG"] = 1
    people.loc[50:, "V_WOHNUNG_HO"] = -8
    people.loc[:9, "weight"] = 2.
    # A second own arrival and an education-only visit each leave the work indicator unchanged.
    trips = pd.concat([trips, trips.iloc[:1], pd.DataFrame(
        {"HHNR": range(10, 20), "PNR": 1, "V_ZWECK": 4, "E_ZWECK_9": 4})])
    people.loc[10:19, "E_ANZ_WEGE"] = 1
    result = summarise_own_work_srv(people, trips, households)
    assert not result.query("population == 'employed_809'").status.eq("apprentice").any()
    rows = result.query("status == 'apprentice'").set_index(["population", "weight_variant"])
    pre = rows.loc[("employment_status_14plus", "plain")]
    day = rows.loc[("employment_status_14plus_day", "plain")]
    assert pre.reference_state == "suppressed"
    assert pd.isna(pre.n_persons) and pd.isna(pre.own_share)
    assert (day.n_persons, day.own_share) == pytest.approx((30, 1 / 3))
    assert rows.loc[("employment_status_14plus_day", "school_corrected"), "own_share"] == .5
    assert result.query("population == 'employment_status_14plus_day' and status == 'employed'").n_persons.eq(30).all()


def test_supported_marginal_reference_keeps_legacy_full_home_precedence():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([11] * 40, list(range(20)))
    people.loc[:9, "V_WOHNUNG_HO"] = 1
    people.loc[30:, "E_ANZ_WEGE"] = -7
    rows = summarise_own_work_srv(people, trips, households).query("status == 'marginal'")
    assert rows.query("population == 'employed_809'").own_share.tolist() == [.25, .25]
    assert rows.query("population == 'employment_status_14plus_day'").own_share.tolist() == [.5, .5]


def test_pre_day_pool_protects_both_details_even_with_large_individual_samples():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([9, 10, 11, 8] * 40, list(range(80)))
    people.loc[people.V_ERW.eq(8), "V_WOHNUNG_HO"] = -8
    people.loc[120:, "E_ANZ_WEGE"] = -7
    rows = summarise_own_work_srv(people, trips, households)
    hidden = rows.query("population == 'employment_status_14plus' and status in ['marginal', 'apprentice']")
    assert len(hidden) == 4 and hidden.reference_state.eq("suppressed").all()
    assert hidden[["n_persons", "own_share", "business_only_share"]].isna().all().all()
    visible = rows.query("population == 'employment_status_14plus_day' and status != 'other_employed'")
    for _, group in visible.groupby("weight_variant"):
        assert group.reference_state.eq("available").all()
        assert group.loc[group.status.ne("employed"), "n_persons"].tolist() == [40] * 4
        assert group.loc[group.status.eq("employed"), "n_persons"].item() == 160


@pytest.mark.parametrize("difference", ["repeated", "zero_weight", "single"])
def test_overlapping_day_and_legacy_samples_protect_small_differences(difference):
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([10] * 50 + [9] * 40, [*range(20), *range(50, 70)])
    people.loc[40:49, "V_WOHNUNG_HO"] = -8
    if difference == "repeated":
        people.loc[40:49, "HHNR"] = 40
        people.loc[40:49, "PNR"] = range(1, 11)
    elif difference == "zero_weight":
        people.loc[40, "weight_plain"] = 0.
    else:
        people.loc[41:49, "V_WOHNUNG_HO"] = 2
    result = summarise_own_work_srv(people, trips, households)
    historical = result.query("population == 'employed_809' and status in ['part_time', 'full_time']")
    assert historical.reference_state.eq("suppressed").all()  # total must not recover the withheld detail
    assert historical[["n_persons", "own_share", "business_only_share"]].isna().all().all()
    # The independent #809 reporting-day partition already contains its overall
    # base. Withholding only legacy rows in the new table cannot protect this gap.
    matched = result.query("population == 'employment_status_14plus_day' and status == 'employed'")
    assert matched.n_persons.isna().all()
    assert result.query("population == 'employment_status_14plus_day' and status == 'part_time'").n_persons.isna().all()


def test_day_minus_apprentices_must_not_recover_a_small_legacy_gap():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([10] * 40 + [8] * 40, [*range(20), *range(40, 60)])
    people.loc[39:, "V_WOHNUNG_HO"] = -8
    people.loc[70:, "E_ANZ_WEGE"] = -7
    rows = summarise_own_work_srv(people, trips, households)
    day = rows.query("population == 'employment_status_14plus_day'").set_index("status")
    assert day.loc["part_time", "n_persons"].isna().all()
    assert (day.loc["employed", "n_persons"].isna().all()
            or day.loc["apprentice", "n_persons"].isna().all())


def test_small_absence_difference_blocks_day_even_with_large_individual_samples():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([8] * 40, list(range(20)))
    people["V_WOHNUNG_HO"] = -8
    people.loc[39, "E_ANZ_WEGE"] = -7
    rows = summarise_own_work_srv(people, trips, households)
    day = rows.query("population == 'employment_status_14plus_day' and status in ['apprentice', 'employed']")
    assert len(day) == 4 and day.reference_state.eq("suppressed").all()


def test_broad_pre_day_and_pooled_own_cannot_expose_one_small_business_remainder():
    from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

    people, trips, households = _srv_fixture([8] * 40 + [11] * 40, [*range(10), *range(40, 50)])
    people.loc[:39, "V_WOHNUNG_HO"] = -8
    people.loc[[*range(30, 40), *range(70, 80)], "E_ANZ_WEGE"] = -7
    business = [10, *range(50, 60)]
    people.loc[business, "E_ANZ_WEGE"] = 1
    trips = pd.concat([trips, people.loc[business, ["HHNR", "PNR"]].assign(V_ZWECK=2, E_ZWECK_9=2)])
    rows = summarise_own_work_srv(people, trips, households)
    small = rows.query("status in ['marginal', 'apprentice']")
    pre = small.query("population == 'employment_status_14plus'")
    assert pre.reference_state.eq("suppressed").all()
    assert pre[["n_persons", "own_share", "business_only_share"]].isna().all().all()
    day = small.query("population == 'employment_status_14plus_day'")
    assert day.own_share.tolist() == [.25] * 4
    assert day.business_only_share.isna().all()


def test_reference_join_keeps_model_keys_and_separates_three_denominators():
    from braunschweig.analysis.synthesis import home_office_own_work as w

    result = pd.DataFrame([
        dict(population=pop, scope=scope, stage=stage, status=status, own_share=.5, business_only_share=0.)
        for pop in (w.STATUS_14PLUS, w.LEGACY) for status in ("apprentice", "part_time")
        for stage in (w.PRE, w.DAY, "portal") for scope in (w.CORE, "all_model_days")
    ])
    refs = pd.DataFrame([
        dict(population=pop, status=status, weight_variant=variant, n_persons=denom, own_share=rate,
             reference_state="available", business_only_share=None)
        for pop, denom in [(w.STATUS_14PLUS, 30), ("employment_status_14plus_day", 50), (w.LEGACY, 40)]
        for status in ("apprentice", "part_time") if not (pop == w.LEGACY and status == "apprentice")
        for variant, rate in [("plain", .3), ("school_corrected", .4)]
    ])
    rows = w._attach_references(result, refs)
    matched = rows.query("scope == 'srv_covered_core' and population == 'employment_status_14plus'")
    assert matched.query("stage == 'pre_day'").reference_denominator.tolist() == [30] * 4
    day = matched.query("stage == 'diary_change'")
    assert day.reference_denominator.tolist() == [50] * 4
    assert day.query("weight_variant == 'plain'").own_gap_pp.tolist() == pytest.approx([20., 20.])
    assert day.query("weight_variant == 'school_corrected'").own_gap_pp.tolist() == pytest.approx([10., 10.])
    assert rows.query("stage == 'portal' or scope != 'srv_covered_core'").weight_variant.isna().all()
    old = rows.query("population == 'employed_809' and stage == 'diary_change' and scope == 'srv_covered_core'")
    assert old.query("status == 'part_time'").reference_denominator.tolist() == [40] * 2
    assert old.query("status == 'apprentice'").reference_state.eq("not_applicable").all()
    with pytest.raises(pd.errors.MergeError):
        w._attach_references(result, pd.concat([refs, refs.iloc[:1]]))


def test_missing_or_unasked_codes_do_not_become_a_status_or_negative_answer():
    from braunschweig.analysis.synthesis import home_office_own_work as w

    people, trips, households = _srv_fixture([9] * 40 + [-10] * 10 + [10] * 10, list(range(20)))
    people.loc[40:, "V_WOHNUNG_HO"] = -8
    people.loc[50:, "V_ALTER"] = -10
    rows = w.summarise_own_work_srv(people, trips, households)
    assert rows.attrs["unknown_codes"]["age"] == 10
    assert rows.attrs["unknown_codes"]["employment_14plus"] == 10
    assert rows.query("population == 'employment_status_14plus_day' and status == 'employed'").n_persons.eq(40).all()


def test_pre_day_broad_remainder_stays_hidden_even_if_day_bases_are_identical():
    from braunschweig.analysis.synthesis import home_office_own_work as w

    people, trips, households = _srv_fixture([11] * 40, list(range(20)))
    people.loc[20, "E_ANZ_WEGE"] = 1
    trips = pd.concat([trips, people.loc[[20], ["HHNR", "PNR"]].assign(V_ZWECK=2, E_ZWECK_9=2)])
    rows = w.summarise_own_work_srv(people, trips, households)
    assert rows.query("status in ['marginal', 'employed']").own_share.isna().all()


def test_apprentice_education_diagnostics_do_not_reveal_a_mixed_day():
    from braunschweig.analysis.synthesis import home_office_own_work as w

    people, trips, households = _srv_fixture([8] * 60, list(range(30)))
    people["V_WOHNUNG_HO"] = -8
    people["V_ALTER"] = 25
    people.loc[30:44, "weight"] = 2.
    education = [0, *range(30, 45)]
    people.loc[education, "E_ANZ_WEGE"] += 1
    trips = pd.concat([trips, people.loc[education, ["HHNR", "PNR"]].assign(V_ZWECK=4, E_ZWECK_9=4)])
    rows = w.summarise_own_work_srv(people, trips, households)
    audit = rows.attrs["apprentice_education"]
    assert audit["status_14plus"]["classes"] is None
    assert audit["status_18_29"]["education_share"] == pytest.approx({"plain": 16/60, "school_corrected": 31/75})


def test_education_role_comparison_keeps_all_four_classes_and_protects_small_disagreements():
    from braunschweig.analysis.synthesis import home_office_own_work as w

    people = _people().assign(age=20, employment_status="in_ausbildung", apprentice_role=True)
    day = _flags(people)
    day["education_arrival"] = day.person_id.between(10, 29)
    result = w.model_apprentice_education(people, day, ["03101000"])
    assert result["status_14plus"]["classes"] == {
        "work_only": 10, "education_only": 10, "both": 10, "neither": 30}
    assert result["role_18_29"]["education_share"] == pytest.approx({"model": 1 / 3})
    people.loc[22, "apprentice_role"] = False
    protected = w.model_apprentice_education(people, day, ["03101000"])
    assert protected["role_18_29"] is None
    people.loc[20:29, "effective_household"] = 22
    protected = w.model_apprentice_education(people, day, ["03101000"])
    assert protected["status_14plus"]["classes"] is None
