"""Tests for the regular work role classification (issue #203).

Frames are built by hand: one person per behaviour, location ids like ``work_7``. The role is the
person-level fact "this resident has a regular work site", kept apart from the model day.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim.trips import OWN_WORKPLACE_COLUMN
from braunschweig.synthesis.regular_locations.roles import classify_work_roles

_LOGGER = "braunschweig.synthesis.regular_locations.roles"


def _persons(rows):
    """rows: (person_id, employed, P_TAET)."""
    return pd.DataFrame(rows, columns=["person_id", "employed", "P_TAET"])


def _trips(rows):
    """rows: (person_id, preceding_purpose, following_purpose, own_workplace)."""
    return pd.DataFrame(
        rows, columns=["person_id", "preceding_purpose", "following_purpose", OWN_WORKPLACE_COLUMN]
    ).astype({OWN_WORKPLACE_COLUMN: bool})


def _day_work(rows=()):
    return pd.DataFrame(list(rows), columns=["person_id", "location_id"])


def _fixed(rows):
    """rows: (person_id, no_fixed_workplace, evidence)."""
    return pd.DataFrame(rows, columns=["person_id", "no_fixed_workplace", "fixed_workplace_evidence"])


def _own_trip(pid):
    return (pid, "home", "work", True)


def _classify(persons, trips=None, day_work=None, fixed="fixed_all"):
    """Default: every person of ``persons`` has a reported fixed workplace unless a frame is given."""
    if trips is None:
        trips = _trips([])
    if day_work is None:
        day_work = _day_work()
    if isinstance(fixed, str):
        fixed = _fixed([(pid, False, "reported") for pid in persons["person_id"]])
    return classify_work_roles(persons, trips, day_work, fixed_workplace=fixed)


def _row(result, pid):
    return result.set_index("person_id").loc[pid]


def test_own_workplace_trip_fixes_the_day_location():
    result = _classify(
        _persons([("a", True, 1)]), _trips([_own_trip("a")]), _day_work([("a", "work_7")])
    )
    row = _row(result, "a")
    assert (row.work_role, row.work_role_source) == ("yes", "own_workplace_trip")
    assert row.work_day_trip == "own_workplace"
    assert row.work_day_location_id == "work_7"
    assert bool(row.work_fixed) and not bool(row.employment_status_conflict)
    assert not bool(row.work_supplement_eligible)
    assert str(result["work_day_location_id"].dtype) == "string"


def test_business_trip_only_is_a_visit_and_enters_the_supplement():
    result = _classify(
        _persons([("a", True, 1)]), _trips([("a", "home", "work", False)]), _day_work([("a", "work_7")])
    )
    row = _row(result, "a")
    assert row.work_role == "yes"
    assert row.work_day_trip == "business_only"
    assert not bool(row.work_fixed)
    assert row.work_day_location_id == "work_7"
    assert bool(row.work_supplement_eligible)


def test_employed_without_work_trip_is_eligible():
    result = _classify(_persons([("a", True, 1)]))
    row = _row(result, "a")
    assert (row.work_role, row.work_role_source, row.work_day_trip) == ("yes", "employment_status", "none")
    assert pd.isna(row.work_day_location_id)
    assert row.fixed_workplace_state == "fixed" and row.fixed_workplace_evidence == "reported"
    assert bool(row.work_supplement_eligible)


def test_student_with_own_workplace_trip_has_a_work_role_and_a_conflict_flag():
    result = _classify(
        _persons([("a", False, 10)]), _trips([_own_trip("a")]), _day_work([("a", "work_7")])
    )
    row = _row(result, "a")
    assert (row.work_role, row.work_role_source) == ("yes", "own_workplace_trip")
    assert bool(row.employment_status_conflict) and bool(row.work_fixed)


def test_employed_flag_against_activity_code_with_own_workplace_trip_is_a_conflict(caplog):
    persons = _persons([("a", True, 11), ("b", True, 1), ("c", False, 10)])
    trips = _trips([_own_trip("a"), _own_trip("b"), _own_trip("c")])
    day_work = _day_work([("a", "work_1"), ("b", "work_2"), ("c", "work_3")])
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        result = _classify(persons, trips, day_work)
    assert bool(_row(result, "a").employment_status_conflict)
    assert not bool(_row(result, "b").employment_status_conflict)
    assert bool(_row(result, "c").employment_status_conflict)
    assert "not employed with own-workplace trip 1" in caplog.text
    assert "(without own-workplace trip 0, with own-workplace trip 1)" in caplog.text


def test_trips_of_unknown_persons_are_counted_and_ignored(caplog):
    persons = _persons([("a", True, 1)])
    trips = _trips([("ghost", "home", "work", True), ("ghost", "work", "home", False), ("other", "home", "work", False)])
    reference = _classify(persons)
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        result = _classify(persons, trips)
    pd.testing.assert_frame_equal(result, reference)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "3 trip row(s) of 2 distinct person(s)" in warnings[0]


def test_not_employed_business_trip_has_no_role():
    result = _classify(
        _persons([("a", False, 11)]), _trips([("a", "work", "home", False)]), _day_work([("a", "work_7")])
    )
    row = _row(result, "a")
    assert (row.work_role, row.work_role_source) == ("no", "employment_status")
    assert row.work_day_trip == "business_only"
    assert row.work_day_location_id == "work_7"
    assert not bool(row.work_supplement_eligible) and not bool(row.employment_status_conflict)
    assert pd.isna(row.fixed_workplace_state) and pd.isna(row.fixed_workplace_evidence)


def test_imputed_status_is_labelled():
    result = _classify(_persons([("a", True, 99), ("b", False, np.nan)]))
    a, b = _row(result, "a"), _row(result, "b")
    assert (a.work_role, a.work_role_source) == ("yes", "employment_imputed")
    assert (b.work_role, b.work_role_source) == ("no", "employment_imputed")


@pytest.mark.parametrize(
    "taet, source", [(5, "employment_on_leave"), (7, "voluntary_service")]
)
def test_leave_and_voluntary_service_have_a_regular_role(taet, source):
    # P_TAET 5 (parental or care leave) and 7 (voluntary service): the MiD `erwerb` flag says not employed.
    row = _row(_classify(_persons([("a", False, taet)])), "a")
    assert (row.work_role, row.work_role_source) == ("yes", source)
    assert not bool(row.employment_status_conflict)
    assert bool(row.work_supplement_eligible)


def test_apprentice_has_a_work_role():
    row = _row(_classify(_persons([("a", True, 8)])), "a")
    assert (row.work_role, row.work_role_source) == ("yes", "employment_status")


def test_employed_flag_against_activity_code_is_a_visible_conflict():
    row = _row(_classify(_persons([("a", True, 11)])), "a")
    assert (row.work_role, row.work_role_source) == ("yes", "employment_status")
    assert bool(row.employment_status_conflict)


def test_no_fixed_workplace_keeps_the_role_without_a_site(caplog):
    persons = _persons([("rep", True, 1), ("imp", True, 1), ("own", True, 1)])
    fixed = _fixed([("rep", True, "reported"), ("imp", True, "imputed"), ("own", True, "reported")])
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        result = _classify(persons, _trips([_own_trip("own")]), _day_work([("own", "work_7")]), fixed)
    rep, imp, own = _row(result, "rep"), _row(result, "imp"), _row(result, "own")
    for row, evidence in ((rep, "reported"), (imp, "imputed")):
        assert row.work_role == "yes"
        assert row.fixed_workplace_state == "no_fixed_workplace"
        assert row.fixed_workplace_evidence == evidence
        assert not bool(row.work_supplement_eligible)
    # The own-workplace trip of the model day is the stronger evidence: still fixed, state shows the flag.
    assert bool(own.work_fixed) and own.fixed_workplace_state == "no_fixed_workplace"
    assert "own-workplace trip despite no fixed workplace 1" in caplog.text


def test_unobserved_fixed_workplace_warns(caplog):
    persons = _persons([("a", True, 1), ("b", True, 2), ("c", False, 11)])
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        result = classify_work_roles(persons, _trips([]), _day_work(), fixed_workplace=None)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "2" in warnings[0].getMessage() and "every employed person has a fixed workplace" in warnings[0].getMessage()
    a, c = _row(result, "a"), _row(result, "c")
    assert a.fixed_workplace_state == "not_observed" and pd.isna(a.fixed_workplace_evidence)
    assert bool(a.work_supplement_eligible)
    assert pd.isna(c.fixed_workplace_state)


def _bad_missing_column():
    return _persons([("a", True, 1)]).drop(columns=["P_TAET"]), _trips([]), _day_work(), None


def _bad_duplicate_person():
    return _persons([("a", True, 1), ("a", True, 1)]), _trips([]), _day_work(), None


def _bad_taet():
    return _persons([("a", True, 42)]), _trips([]), _day_work(), None


def _bad_own_trip_without_day_work():
    return _persons([("a", True, 1)]), _trips([_own_trip("a")]), _day_work(), None


def _bad_day_work_person_unknown():
    return _persons([("a", True, 1)]), _trips([]), _day_work([("ghost", "work_7")]), None


def _bad_non_bool_marker():
    trips = _trips([_own_trip("a")])
    trips[OWN_WORKPLACE_COLUMN] = trips[OWN_WORKPLACE_COLUMN].astype(object).replace({True: "yes"})
    return _persons([("a", True, 1)]), trips, _day_work([("a", "work_7")]), None


def _bad_role_yes_missing_from_fixed():
    persons = _persons([("a", True, 1), ("b", True, 1)])
    return persons, _trips([]), _day_work(), _fixed([("a", False, "reported")])


def _bad_evidence_label():
    return _persons([("a", True, 1)]), _trips([]), _day_work(), _fixed([("a", False, "guessed")])


def _bad_fixed_person_unknown():
    fixed = _fixed([("a", False, "reported"), ("ghost", False, "reported")])
    return _persons([("a", True, 1)]), _trips([]), _day_work(), fixed


def _bad_duplicate_fixed():
    fixed = _fixed([("a", False, "reported"), ("a", True, "reported")])
    return _persons([("a", True, 1)]), _trips([]), _day_work(), fixed


@pytest.mark.parametrize(
    "build, exception, match",
    [
        (_bad_missing_column, KeyError, "P_TAET"),
        (_bad_duplicate_person, ValueError, "duplicate"),
        (_bad_taet, ValueError, "42"),
        (_bad_own_trip_without_day_work, ValueError, "day_work"),
        (_bad_day_work_person_unknown, ValueError, "ghost"),
        (_bad_non_bool_marker, ValueError, OWN_WORKPLACE_COLUMN),
        (_bad_role_yes_missing_from_fixed, ValueError, "fixed_workplace"),
        (_bad_evidence_label, ValueError, "guessed"),
        (_bad_duplicate_fixed, ValueError, "duplicate"),
        (_bad_fixed_person_unknown, ValueError, "1 fixed_workplace row"),
    ],
)
def test_bad_inputs_raise(build, exception, match):
    persons, trips, day_work, fixed = build()
    with pytest.raises(exception, match=match):
        classify_work_roles(persons, trips, day_work, fixed_workplace=fixed)


def test_row_order_does_not_change_the_result():
    persons = _persons(
        [("a", True, 1), ("b", False, 10), ("c", False, 5), ("d", False, 11), ("e", True, 99), ("f", True, 1)]
    )
    trips = _trips([_own_trip("b"), ("d", "home", "work", False), ("f", "work", "home", False)])
    day_work = _day_work([("b", "work_1"), ("d", "work_2"), ("f", "work_3")])
    fixed = _fixed([(p, p == "e", "reported") for p in ("a", "b", "c", "e", "f")])
    ref = classify_work_roles(persons, trips, day_work, fixed_workplace=fixed)
    shuffled = classify_work_roles(
        persons.sample(frac=1, random_state=3), trips.sample(frac=1, random_state=4),
        day_work.sample(frac=1, random_state=5), fixed_workplace=fixed.sample(frac=1, random_state=6),
    )
    pd.testing.assert_frame_equal(
        shuffled.sort_values("person_id").reset_index(drop=True),
        ref.sort_values("person_id").reset_index(drop=True),
    )
