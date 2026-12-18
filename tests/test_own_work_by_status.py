"""MiD own-workplace seed uses recipient status and the realised source diary."""

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import member_completion, mid, sources
from braunschweig.popsim.kreis_attribute_control import REGISTRY, STUDENT_EDUCATION_18_29_ROLE_ENTRY
from braunschweig.popsim.mid import participation


@pytest.mark.parametrize("exclude_rbw_legs", [True, False])
def test_recipient_status_and_realised_plan(exclude_rbw_legs):
    persons = pd.DataFrame(
        {
            "H_ID": [1, 2, 2, 3, 4, 5, 6, 6],
            "P_ID": [11, 12, 21, 13, 14, 15, 16, 17],
            "source_H_ID": [1, 1, 2, 3, 4, 5, 1, 1],
            "source_P_ID": [11, 11, 21, 13, 14, 15, 11, 11],
            "member_imputed": [False, True, False, False, False, False, False, False],
            "kernwo": [2, 2, 2, 2, 2, 2, 4, 4],
            "employment_status": [
                "vollzeit", "teilzeit", "vollzeit", "teilzeit",
                "nicht_erwerbstaetig", "teilzeit", "geringfuegig", "in_ausbildung",
            ],
        },
        index=[50, 20, 72, 10, 60, 30, 40, 90],
    )
    wege = pd.DataFrame(
        [
            (1, 11, 1, 0), (1, 11, 1, 0), (1, 11, 2, 0),
            (3, 13, 2, 0), (4, 14, 1, 0), (5, 15, 1, 1), (6, 17, 3, 0),
        ],
        columns=["H_ID", "P_ID", "W_ZWECK", "W_RBW"],
    )
    persons = participation.derive_work_by_employment_seed(
        persons, wege, exclude_rbw_legs=exclude_rbw_legs,
    )
    result = participation.derive_own_work_by_status_seed(
        persons, wege, exclude_rbw_legs=exclude_rbw_legs,
    )

    assert result["own_work_by_status"].tolist() == [
        "full_time_own", "part_time_own", "other", "other", "other",
        "other" if exclude_rbw_legs else "part_time_own", "marginal_core_own", "apprentice_own",
    ]
    pd.testing.assert_frame_equal(result.drop(columns="own_work_by_status"), persons)


@pytest.mark.parametrize(
    ("source_keys", "broad_label", "message"),
    [
        ({"source_H_ID": 1}, "employed_work", "plan source"),
        ({"source_H_ID": 1, "source_P_ID": 99}, "employed_work", "plan source"),
        ({}, "employed_nowork", "employed_work"),
    ],
)
def test_corrupt_source_or_broad_seed_raises(source_keys, broad_label, message):
    persons = pd.DataFrame({
        "H_ID": [1], "P_ID": [11], "employment_status": ["vollzeit"],
        "work_by_employment": [broad_label], **source_keys,
    })
    wege = pd.DataFrame({"H_ID": [1], "P_ID": [11], "W_ZWECK": [1]})

    with pytest.raises(ValueError, match=message):
        participation.derive_own_work_by_status_seed(persons, wege, exclude_rbw_legs=False)


@pytest.mark.parametrize("status", ["teilzeit", "geringfuegig", "in_ausbildung"])
def test_each_own_status_requires_broad_work(status):
    persons = pd.DataFrame({"H_ID": [1], "P_ID": [11], "employment_status": [status],
                            "work_by_employment": ["employed_nowork"]})
    wege = pd.DataFrame({"H_ID": [1], "P_ID": [11], "W_ZWECK": [1]})
    with pytest.raises(ValueError, match="employed_work"):
        participation.derive_own_work_by_status_seed(persons, wege, exclude_rbw_legs=False)


@pytest.fixture
def control_entries():
    entries = {entry.name: entry for entry in REGISTRY}
    return (entries["employment_status"], entries["work_by_employment"],
            STUDENT_EDUCATION_18_29_ROLE_ENTRY, entries["own_work_by_status"])


@pytest.mark.parametrize("exclude_rbw_legs", [True, False])
def test_both_seed_loaders_keep_the_same_marker(tmp_path, control_entries, exclude_rbw_legs):
    households = pd.DataFrame({
        "H_ID": range(1, 8), "H_GEW": 1.0, "RegioStaR7": 71,
        "H_GR": [2, 2, 1, 1, 1, 1, 1], "hhgr_gr": [2, 2, 1, 1, 1, 1, 1],
        "oek_status": 3, "H_MIETE": 1, "haustyp": 1,
    })
    persons = pd.DataFrame({
        "H_ID": [1, 1, 2, 3, 4, 5, 6, 7], "P_ID": [11, 12, 21, 31, 41, 51, 61, 71],
        "P_GEW": 1.0, "HP_ALTER": [40, 35, 35, 22, 22, 22, 22, 40], "HP_SEX": [1, 2, 2, 1, 1, 1, 1, 1],
        "kernwo": 1, "anzwege1": [1, 0, 0, 2, 1, 1, 0, 1], "alter_gr1": [5, 5, 5, 4, 4, 4, 4, 5],
        "P_BKAT": [1, 2, 2, 6, 6, 6, 6, 3], "P_TAET": [1, 2, 2, 8, 8, 8, 8, 6],
    })
    wege = pd.DataFrame({
        "H_ID": [1, 3, 3, 4, 5, 7], "P_ID": [11, 31, 31, 41, 51, 71], "W_ID": range(101, 107),
        "W_ZWECK": [1, 1, 3, 1, 3, 1], "W_RBW": [1, 0, 0, 0, 0, 0],
        "hvm_imp": 4, "W_SZS": [8, 8, 12, 8, 8, 8], "W_SZM": 0, "W_AZS": [8, 8, 12, 8, 8, 8],
        "W_AZM": 20, "wegkm_imp": 5.0, "wegmin_imp1": 20, "W_SO1": 1,
        "HP_ALTER": [40, 22, 22, 22, 22, 40], "W_FOLGETAG": 0,
    })
    for name, frame in (("Haushalte", households), ("Personen", persons), ("Wege", wege)):
        frame.to_csv(tmp_path / f"MiD2023_{name}.csv", index=False)
    completed_households, completed, _ = member_completion.complete_members(
        households, persons, rng=np.random.RandomState(1234),
    )
    columns = sources.get_source("mid").seed_columns()

    def load_seeds(entries):
        _, legacy, _ = mid.load_mid_seed(
            tmp_path, day_filter_values=(), complete_members=True,
            completion_rng=np.random.RandomState(1234), kreis_control_entries=entries,
            kreis_seed_rng=np.random.RandomState(1234), exclude_rbw_legs=exclude_rbw_legs,
        )
        _, projected = mid.project_completed_seed(
            completed_households, completed, columns, mid_dir=tmp_path,
            kreis_control_entries=entries, kreis_seed_rng=np.random.RandomState(1234),
            exclude_rbw_legs=exclude_rbw_legs,
        )
        return legacy, projected

    off_seeds = load_seeds(control_entries[:-1])
    on_seeds = load_seeds(control_entries)
    own_label = "other" if exclude_rbw_legs else "full_time_own"
    expected = ["other", "other", own_label, own_label,
                "apprentice_own", "apprentice_own", "other", "other", "marginal_edge_own"]
    labels = ["own_work_by_status", "student_education_18_29"]
    apprentice_profiles = [
        ("apprentice_own", "apprentice_edu"), ("apprentice_own", "apprentice_noedu"),
        ("other", "apprentice_edu"), ("other", "apprentice_noedu"),
    ]
    for off, on in zip(off_seeds, on_seeds):
        assert sorted(on["own_work_by_status"]) == sorted(expected)
        apprentices = on.set_index("P_ID").loc[[31, 41, 51, 61], labels]
        assert list(apprentices.itertuples(index=False, name=None)) == apprentice_profiles
        assert off.to_csv(index=False) == on.drop(columns="own_work_by_status").to_csv(index=False)
    legacy, projected = on_seeds
    keys_and_labels = ["H_ID", "P_ID", *labels]
    pd.testing.assert_frame_equal(legacy[keys_and_labels], projected[keys_and_labels])
    assert legacy.loc[legacy["member_imputed"], "own_work_by_status"].tolist() == [own_label]


def test_marginal_calendar_uses_the_same_diary_as_the_own_work_flag():
    persons = pd.DataFrame({
        "H_ID": [1, 2, 3, 4, 5], "P_ID": 1, "source_H_ID": [1, 2, 3, 4, 2],
        "source_P_ID": 1, "kernwo": [1, 2, 3, 2, 4], "employment_status": "geringfuegig",
        "work_by_employment": ["employed_work", "employed_nowork", "employed_nowork",
                               "employed_work", "employed_nowork"],
    })
    trips = pd.DataFrame({"H_ID": [1, 4], "P_ID": 1, "W_ZWECK": 1})
    classify = participation.derive_own_work_by_status_seed
    result = classify(persons, trips, exclude_rbw_legs=False)
    assert result.own_work_by_status.tolist() == [
        "marginal_edge_own", "marginal_core_other", "marginal_edge_other",
        "marginal_core_own", "marginal_core_other"]
    persons.loc[4, "source_H_ID"] = 5
    with pytest.raises(ValueError, match="kernwo"):
        classify(persons, trips, exclude_rbw_legs=False)


def test_weekday_split_labels_full_and_part_time_like_marginal_workers():
    """#419 rule b: the weekday variant splits full-time and part-time diaries by the plan
    source's kernwo; without it their labels stay unsplit and marginal labels never change."""
    persons = pd.DataFrame({
        "H_ID": [1, 2, 3, 4, 5, 6], "P_ID": 1, "source_H_ID": [1, 2, 3, 4, 2, 4],
        "source_P_ID": 1, "kernwo": [1, 2, 3, 2, 4, 2],
        "employment_status": ["vollzeit", "vollzeit", "teilzeit", "teilzeit", "geringfuegig", "in_ausbildung"],
        "work_by_employment": ["employed_work", "employed_nowork", "employed_nowork",
                               "employed_work", "employed_nowork", "employed_work"],
    })
    trips = pd.DataFrame({"H_ID": [1, 4], "P_ID": 1, "W_ZWECK": 1})
    classify = participation.derive_own_work_by_status_seed
    split = classify(persons, trips, exclude_rbw_legs=False, main_weekday_split=True).own_work_by_status
    plain = classify(persons, trips, exclude_rbw_legs=False).own_work_by_status
    assert split.tolist() == ["full_time_edge_own", "full_time_core_other", "part_time_edge_other",
                              "part_time_core_own", "marginal_core_other", "apprentice_own"]
    assert plain.tolist() == ["full_time_own", "other", "other", "part_time_own",
                              "marginal_core_other", "apprentice_own"]
    from braunschweig.popsim.kreis_attribute_control import OWN_WORK_APPRENTICE_WEEKDAY_STEMS
    with_apprentices = classify(persons, trips, exclude_rbw_legs=False,
                                main_weekday_split=OWN_WORK_APPRENTICE_WEEKDAY_STEMS).own_work_by_status
    assert with_apprentices.tolist() == [*split.tolist()[:5], "apprentice_core_own"]
