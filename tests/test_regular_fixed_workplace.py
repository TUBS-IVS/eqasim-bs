"""Tests for the fixed-workplace state of residents (braunschweig.synthesis.regular_locations.fixed_workplace).

All MiD frames are hand-built: the raw MiD is scientific-use microdata and never enters a test.
"""
import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim.mid.csv_format import MID_PERSONS_FILE
from braunschweig.synthesis.regular_locations import fixed_workplace as fw

NOT_ASKED = fw.MID_MODULE_NOT_RECEIVED_CODE
MID_COLUMNS = ["H_ID", "P_ID", "P_TAET", "P_GEW", "P_ARB_ENTF", "P_ARB_VM2_G"]
#: MiD kernwo of a weekday (Monday to Friday) and of a Saturday.
WEEKDAY, SATURDAY = 2, 6


def _answers(rows, *, own_day=(), kernwo=None):
    """rows: (H_ID, P_ID, P_TAET, P_GEW, P_ARB_ENTF, P_ARB_VM2_G) -> classified MiD answers.

    ``own_day``: the (H_ID, P_ID) keys with an own-workplace leg; ``kernwo``: {key: code}, default a weekday.
    """
    persons = pd.DataFrame(rows, columns=MID_COLUMNS)
    persons["kernwo"] = [(kernwo or {}).get((h, p), WEEKDAY) for h, p in zip(persons["H_ID"], persons["P_ID"])]
    days = pd.DataFrame({"H_ID": [k[0] for k in own_day], "P_ID": [k[1] for k in own_day],
                         "own_workplace_day": [True] * len(own_day)})
    return fw.classify_mid_answers(persons, days)


def _persons(rows, columns=("person_id", "H_ID", "P_ID", "P_TAET"), own_day=()):
    """Residents; ``own_day``: the person ids whose model day holds a trip to the own workplace."""
    frame = pd.DataFrame(rows, columns=list(columns))
    frame["own_workplace_day"] = frame["person_id"].isin(list(own_day)).astype(bool)
    return frame


def _assign(persons, answers, *, random_seed=1, min_group_respondents=1):
    out = fw.assign_fixed_workplace(
        persons, answers, random_seed=random_seed, min_group_respondents=min_group_respondents
    )
    return out.set_index("person_id")


# Two answering donors of P_TAET 1 (one without a fixed workplace, one with a distance): the reference pool
# every small test below shares, so the shares are always defined.
BASE_DONORS = [(1, 1, 1, 1.0, 996, 1), (1, 2, 1, 1.0, 12.5, 0)]


def test_reported_996_means_no_fixed_workplace():
    out = _assign(_persons([(10, 1, 1, 1)]), _answers(BASE_DONORS))
    assert list(out.columns) == ["no_fixed_workplace", "fixed_workplace_evidence"]
    assert bool(out.loc[10, "no_fixed_workplace"]) is True
    assert out.loc[10, "fixed_workplace_evidence"] == "reported"


@pytest.mark.parametrize("distance_km", [0.0, 12.5, 200.0])
def test_reported_distance_means_fixed(distance_km):
    answers = _answers(BASE_DONORS + [(2, 1, 2, 1.0, distance_km, 0)])
    out = _assign(_persons([(11, 2, 1, 2)]), answers)
    assert bool(out.loc[11, "no_fixed_workplace"]) is False
    assert out.loc[11, "fixed_workplace_evidence"] == "reported"


def test_not_asked_person_takes_the_group_share():
    # P_TAET 1: every answering donor has no fixed workplace (share 1); P_TAET 2: every one reports a
    # distance (share 0). Not-asked and no-answer donors must take their own group's share, so the draw is
    # certain either way.
    answers = _answers([
        (1, 1, 1, 1.0, 996, 1), (1, 2, 1, 2.0, 996, 0), (1, 3, 1, 0.5, 996, 1),
        (2, 1, 2, 1.0, 3.0, 0), (2, 2, 2, 1.0, 40.0, 0), (2, 3, 2, 1.0, 7.0, 0),
        (3, 1, 1, 1.0, NOT_ASKED, 110), (3, 2, 2, 1.0, fw.MID_NOT_COLLECTED_PAPI_CODE, 202),
        (3, 3, 1, 1.0, fw.MID_NO_ANSWER_CODE, 0), (3, 4, 2, 1.0, fw.MID_PROXY_INTERVIEW_CODE, 206),
    ])
    persons = _persons([(1, 3, 1, 1), (2, 3, 2, 2), (3, 3, 3, 1), (4, 3, 4, 2)])
    out = _assign(persons, answers, min_group_respondents=3)
    assert out["no_fixed_workplace"].tolist() == [True, False, True, False]
    assert (out["fixed_workplace_evidence"] == "imputed").all()


def test_small_group_takes_the_overall_share():
    # P_TAET 1 has 30 answering donors, all without a fixed workplace; P_TAET 3 has ONE donor, who reports a
    # distance, but with weight 1e-6, so the overall share is 30 / (30 + 1e-6): a draw misses it with
    # probability 3e-8. A small group that wrongly kept its own share (0) would give "fixed" instead.
    donors = [(1, p, 1, 1.0, 996, 1) for p in range(1, 31)] + [(2, 1, 3, 1e-6, 5.0, 0)]
    not_asked = [(3, 1, 3, 1.0, NOT_ASKED, 110), (3, 2, 5, 1.0, NOT_ASKED, 110),
                 (3, 3, 99, 1.0, fw.MID_NO_ACTIVITY_INFO_CODE, 407)]
    answers = _answers(donors + not_asked)

    shares, overall = fw.no_fixed_workplace_shares(answers, min_group_respondents=30)
    shares = shares.set_index("P_TAET")
    assert overall == pytest.approx(30 / (30 + 1e-6))
    assert shares.loc[1, "share_source"] == "group"
    assert shares.loc[1, "respondents"] == 30
    assert shares.loc[3, "share_source"] == "all_employed_fallback"
    assert shares.loc[3, "respondents"] == 1
    assert shares.loc[3, "share"] == pytest.approx(overall)
    assert set(shares.index) == set(fw.EMPLOYED_TAET)

    persons = _persons([(1, 3, 1, 3), (2, 3, 2, 5), (3, 3, 3, 99), (4, 3, 1, np.nan)])
    out = _assign(persons, answers, min_group_respondents=30)
    assert out["no_fixed_workplace"].tolist() == [True, True, True, True]
    assert (out["fixed_workplace_evidence"] == "imputed").all()


def test_shares_are_weighted():
    answers = _answers([(1, 1, 1, 3.0, 996, 1), (1, 2, 1, 1.0, 8.0, 0), (1, 3, 1, 5.0, NOT_ASKED, 110)])
    shares, overall = fw.no_fixed_workplace_shares(answers, min_group_respondents=1)
    row = shares.set_index("P_TAET").loc[1]
    assert row["respondents"] == 2
    assert row["share"] == pytest.approx(0.75)
    assert row["share_source"] == "group"
    assert overall == pytest.approx(0.75)


ATTRIBUTE_COLUMNS = ("person_id", "H_ID", "P_ID", "P_TAET", "attribute_source_H_ID", "attribute_source_P_ID")


def test_attribute_donor_key_wins_over_own_ids():
    # Person 2 is a member-completion filler: its own (H_ID, P_ID) points at a donor WITH a distance, its
    # attribute donor (the mirror) has none; the attribute key wins. Person 3 has no attribute key and keeps
    # its own donor.
    answers = _answers(BASE_DONORS + [(2, 1, 1, 1.0, 996, 1)])
    persons = _persons([(1, 1, 2, 1, 1, 2), (2, 1, 2, 1, 2, 1), (3, 1, 1, 1, np.nan, np.nan)],
                       columns=ATTRIBUTE_COLUMNS)
    out = _assign(persons, answers)
    assert out["no_fixed_workplace"].tolist() == [False, True, True]
    assert (out["fixed_workplace_evidence"] == "reported").all()


def test_plan_donor_source_ids_are_ignored():
    # source_H_ID / source_P_ID is the PLAN donor after the diary / weekend rematch: here it points at a donor
    # without a fixed workplace, while the attribute donor reports a distance. The attribute donor decides.
    answers = _answers(BASE_DONORS)
    persons = _persons([(1, 1, 2, 1, 1, 2, 1, 1)],
                       columns=ATTRIBUTE_COLUMNS + ("source_H_ID", "source_P_ID"))
    out = _assign(persons, answers)
    assert bool(out.loc[1, "no_fixed_workplace"]) is False
    assert out.loc[1, "fixed_workplace_evidence"] == "reported"


def test_without_attribute_columns_own_ids_are_the_donor():
    # No attribute keys: the own (H_ID, P_ID) is the donor, even when source_* names another respondent.
    answers = _answers(BASE_DONORS)
    persons = _persons([(1, 1, 1, 1, 1, 2), (2, 1, 2, 1, 1, 1)],
                       columns=("person_id", "H_ID", "P_ID", "P_TAET", "source_H_ID", "source_P_ID"))
    out = _assign(persons, answers)
    assert out["no_fixed_workplace"].tolist() == [True, False]


def test_unknown_donor_raises():
    persons = _persons([(1, 1, 1, 1), (2, 7, 1, 1), (3, 7, 2, 1)])
    with pytest.raises(ValueError, match="2 "):
        _assign(persons, _answers(BASE_DONORS))


def test_duplicate_person_id_raises():
    with pytest.raises(ValueError, match="person_id"):
        _assign(_persons([(1, 1, 1, 1), (1, 1, 2, 1)]), _answers(BASE_DONORS))


@pytest.mark.parametrize("value", [500.0, -1.0, 997.0, np.nan])
def test_unknown_code_raises(value):
    with pytest.raises(ValueError, match="P_ARB_ENTF"):
        _answers(BASE_DONORS + [(2, 1, 1, 1.0, value, 0)])


def test_imputed_share_follows_the_group_share():
    # Group share 0.25 (one of four equally weighted donors without a fixed workplace). With 10,000 imputed
    # persons the standard error is sqrt(0.25 * 0.75 / 10,000) = 0.0043, so the band [0.23, 0.27] is
    # +-4.6 standard errors: a correct draw misses it with probability about 4e-6.
    answers = _answers([(1, 1, 1, 1.0, 996, 1), (1, 2, 1, 1.0, 2.0, 0), (1, 3, 1, 1.0, 9.0, 0),
                        (1, 4, 1, 1.0, 30.0, 0), (2, 1, 1, 1.0, NOT_ASKED, 110)])
    persons = _persons([(i, 2, 1, 1) for i in range(10_000)])
    out = _assign(persons, answers, random_seed=7, min_group_respondents=4)
    assert (out["fixed_workplace_evidence"] == "imputed").all()
    assert 0.23 <= out["no_fixed_workplace"].mean() <= 0.27


def _half_share_case():
    answers = _answers(BASE_DONORS + [(2, 1, 1, 1.0, NOT_ASKED, 110)])
    persons = _persons([(i, 2, 1, 1) for i in range(200)] + [(500, 1, 1, 1), (501, 1, 2, 1)])
    return persons, answers


def test_row_order_does_not_change_the_result():
    persons, answers = _half_share_case()
    reference = _assign(persons, answers, random_seed=3)
    shuffled = persons.sample(frac=1.0, random_state=11).reset_index(drop=True)
    result = _assign(shuffled, answers, random_seed=3)
    pd.testing.assert_frame_equal(result.sort_index(), reference.sort_index())
    assert 0 < reference["no_fixed_workplace"].iloc[:200].sum() < 200


def test_another_seed_changes_the_draw():
    persons, answers = _half_share_case()
    first = _assign(persons, answers, random_seed=3)
    second = _assign(persons, answers, random_seed=4)
    assert not first["no_fixed_workplace"].equals(second["no_fixed_workplace"])
    # Reported persons never depend on the seed.
    assert first.loc[[500, 501]].equals(second.loc[[500, 501]])


@pytest.mark.parametrize("separator", [",", ";"])
def test_loader_reads_the_columns(tmp_path, separator):
    table = pd.DataFrame(
        [(1, 1, 1, 1.2, 996, 1, 2, 40), (1, 2, 11, 0.8, NOT_ASKED, 404, 5, 12)],
        columns=MID_COLUMNS + ["kernwo", "HP_ALTER"],
    )
    table.to_csv(tmp_path / MID_PERSONS_FILE, sep=separator, index=False)
    loaded = fw.load_mid_person_answers(str(tmp_path))
    assert list(loaded.columns) == MID_COLUMNS + ["kernwo"]
    assert loaded["P_ARB_ENTF"].tolist() == [996, NOT_ASKED]

    table.drop(columns=["P_GEW"]).to_csv(tmp_path / MID_PERSONS_FILE, sep=separator, index=False)
    with pytest.raises(KeyError, match="P_GEW"):
        fw.load_mid_person_answers(str(tmp_path))
    with pytest.raises(FileNotFoundError):
        fw.load_mid_person_answers(str(tmp_path / "missing"))


@pytest.mark.parametrize("taet, warns", [(11, False), (2, True)])
def test_fallback_warning_counts_only_employed_codes(caplog, taet, warns):
    # Regression (100 % production check, 10 December 2026): non-employed residents (P_TAET 11) take the
    # overall share by design and must not trigger the fallback warning; an employed code (P_TAET 2) whose
    # group is too small to carry its own share must.
    donors = [(1, i, 1, 1.0, 996 if i % 2 else 5.0, 0) for i in range(1, 41)]
    donors += [(9, 1, 2, 1.0, 5.0, 0)]  # one answering P_TAET 2 donor: below the minimum of 30
    donors += [(9, 2, taet, 1.0, NOT_ASKED, 110)]
    persons = _persons([(i, 9, 2, taet) for i in range(1, 11)])
    with caplog.at_level("WARNING", logger=fw.logger.name):
        _assign(persons, _answers(donors), min_group_respondents=30)
    warnings = [r for r in caplog.records if r.name == fw.logger.name and r.levelno == logging.WARNING]
    assert len(warnings) == (1 if warns else 0)


# ----------------------------------------------------------------------------- P_TAET x own-workplace day


def test_imputation_takes_the_share_of_its_own_workplace_day_cell():
    # P_TAET 1, weekday donors: with an own-workplace leg all report a distance (share 0), without one all report
    # "no fixed workplace" (share 1). The weekend donors with an own-workplace leg all report 996: counted, they
    # would give the own-day cell a share of 3 / 5. Residents 1..200 have an own-workplace day, 201..400 none.
    weekday = [(1, 1, 1, 1.0, 5.0, 0), (1, 2, 1, 1.0, 9.0, 0), (2, 1, 1, 1.0, 996, 1), (2, 2, 1, 1.0, 996, 1)]
    weekend = [(3, p, 1, 1.0, 996, 1) for p in (1, 2, 3)]
    answers = _answers(weekday + weekend + [(4, 1, 1, 1.0, NOT_ASKED, 110)],
                       own_day=[(1, 1), (1, 2), (3, 1), (3, 2), (3, 3)],
                       kernwo={(3, 1): SATURDAY, (3, 2): SATURDAY, (3, 3): SATURDAY})
    persons = _persons([(i, 4, 1, 1) for i in range(1, 401)], own_day=range(1, 201))
    frame, summary = fw.assign_fixed_workplace_detailed(persons, answers, random_seed=5, min_group_respondents=2)
    frame = frame.set_index("person_id")
    assert not frame.loc[1:200, "no_fixed_workplace"].any()
    assert frame.loc[201:400, "no_fixed_workplace"].all()
    assert set(frame["imputation_share_source"]) == {"group_and_day"}
    cells = {(c["P_TAET"], c["own_workplace_day"]): c for c in summary["cells"]}
    assert cells[(1, True)] == {"P_TAET": 1, "own_workplace_day": True, "respondents": 2, "share": 0.0,
                                "share_source": "group_and_day"}
    assert cells[(1, False)] == {"P_TAET": 1, "own_workplace_day": False, "respondents": 2, "share": 1.0,
                                 "share_source": "group_and_day"}
    # The weekend donors are left out of every share: the overall share is the weekday donors' 2 of 4.
    assert summary["overall_share"] == pytest.approx(0.5)
    assert summary["answering_employed_weekday_donors"] == 4 and summary["answering_donors"] == 7


def test_fallback_chain_cell_then_code_then_overall():
    # min 2 respondents. P_TAET 1: two own-day donors (distance, weight 1e-9 each) and ONE other-day donor (996,
    # weight 1): the own-day cell keeps its share 0; the other-day cell (1 respondent) takes the P_TAET 1 share
    # 1 / (1 + 2e-9). P_TAET 2 has one donor (distance, weight 1e-9): both its cells take the overall share, which is
    # also ~1. Every draw below is certain up to ~2e-9.
    tiny = 1e-9
    answers = _answers([(1, 1, 1, tiny, 5.0, 0), (1, 2, 1, tiny, 7.0, 0), (1, 3, 1, 1.0, 996, 1),
                        (2, 1, 2, tiny, 3.0, 0), (9, 1, 1, 1.0, NOT_ASKED, 110)],
                       own_day=[(1, 1), (1, 2)])
    persons = _persons([(1, 9, 1, 1), (2, 9, 1, 1), (3, 9, 1, 2), (4, 9, 1, 11)], own_day=[1])
    frame, summary = fw.assign_fixed_workplace_detailed(persons, answers, random_seed=1, min_group_respondents=2)
    frame = frame.set_index("person_id")
    assert frame["imputation_share_source"].tolist() == ["group_and_day", "group", "overall", "overall"]
    assert frame["no_fixed_workplace"].tolist() == [False, True, True, True]
    assert frame["employed_code"].tolist() == [True, True, True, False]
    cells = {(c["P_TAET"], c["own_workplace_day"]): (c["respondents"], c["share_source"]) for c in summary["cells"]}
    assert cells[(1, True)] == (2, "group_and_day") and cells[(1, False)] == (1, "group")
    assert cells[(2, True)] == (0, "overall") and cells[(2, False)] == (1, "overall")
    assert len(cells) == 2 * len(fw.EMPLOYED_TAET)


def test_resident_own_workplace_day_must_be_a_bool_column():
    persons = _persons([(1, 1, 1, 1)]).astype({"own_workplace_day": object})
    persons.loc[0, "own_workplace_day"] = None
    with pytest.raises(ValueError, match="own_workplace_day"):
        _assign(persons, _answers(BASE_DONORS))
    with pytest.raises(KeyError, match="own_workplace_day"):
        _assign(_persons([(1, 1, 1, 1)]).drop(columns="own_workplace_day"), _answers(BASE_DONORS))


def test_trip_loader_marks_persons_with_an_own_workplace_leg(tmp_path):
    # Semicolon-separated as the German-locale delivery; person (1, 1) has an own-workplace leg (W_ZWECK 1) among
    # others, (1, 2) only a business trip (2) and a leg without answer (99), (2, 1) a leisure leg.
    legs = pd.DataFrame({"H_ID": [1, 1, 1, 1, 2], "P_ID": [1, 1, 2, 2, 1], "W_ID": [1, 2, 1, 2, 1],
                         "W_ZWECK": [3, 1, 2, 99, 7]})
    legs.to_csv(tmp_path / fw.MID_TRIPS_FILE, sep=";", index=False)
    days = fw.load_mid_own_workplace_days(str(tmp_path))
    assert days.to_dict("records") == [{"H_ID": 1, "P_ID": 1, "own_workplace_day": True},
                                       {"H_ID": 1, "P_ID": 2, "own_workplace_day": False},
                                       {"H_ID": 2, "P_ID": 1, "own_workplace_day": False}]
    legs.drop(columns="W_ZWECK").to_csv(tmp_path / fw.MID_TRIPS_FILE, sep=";", index=False)
    with pytest.raises(KeyError, match="W_ZWECK"):
        fw.load_mid_own_workplace_days(str(tmp_path))
    with pytest.raises(FileNotFoundError):
        fw.load_mid_own_workplace_days(str(tmp_path / "missing"))


@pytest.mark.parametrize("donors_with_own_day, warns", [(40, False), (0, True)])
def test_lost_day_stratification_warns(caplog, donors_with_own_day, warns):
    # Review finding: if no donor has an own-workplace leg (e.g. a recoded W_ZWECK in the trip table), every
    # own-day cell is empty and the residents fall to their P_TAET share; the stratification is gone, which
    # must warn. 80 answering P_TAET 1 donors, half of them with own-workplace legs in the normal case.
    donors = [(1, i, 1, 1.0, 996 if i % 4 == 0 else 5.0, 0) for i in range(1, 81)]
    donors += [(9, 1, 1, 1.0, NOT_ASKED, 110)]
    own_day = [(1, i) for i in range(1, donors_with_own_day + 1)]
    persons = _persons([(i, 9, 1, 1) for i in range(1, 11)], own_day=range(1, 11))
    with caplog.at_level("WARNING", logger=fw.logger.name):
        _assign(persons, _answers(donors, own_day=own_day), min_group_respondents=30)
    warnings = [r for r in caplog.records if r.name == fw.logger.name and r.levelno == logging.WARNING]
    assert len(warnings) == (1 if warns else 0)
