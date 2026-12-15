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
