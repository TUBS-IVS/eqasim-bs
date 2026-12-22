"""Home-to-home trips that the MiD reading invented (issue #375).

Two defects are pinned here, both on the table every consumer reads (``load_mid_wege``):

* ``W_ZWECK`` 9 ("Rueckweg vom vorherigen Weg") leads back to where the PREVIOUS leg started, not
  home. Read as "home", a business errand from work became work -> business -> home -> home.
* The paper questionnaires (``MODE`` 3) carry return-home legs that infas inserted although the
  person was already home: exact copies (length and mode) of the preceding home leg.
"""
import ast
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import diary_facts, trips
from braunschweig.popsim.mid.donor import MID_WEGE_REQUIRED_COLS, load_mid_wege
from braunschweig.popsim.mid.participation import derive_trip_class_seed

REPO = Path(__file__).resolve().parents[1]
RETURN, COPIES = {"return_legs_to_previous_origin": True}, {"drop_inserted_home_copies": True}


def _load(tmp_path, legs, *, so1=1, mode=3, shuffle=False, **options):
    """Write one MiD person's diary as a delivery and load it. ``legs``: (W_ZWECK, km[, hvm[, W_RBW]])."""
    rows = []
    for number, (zweck, km, *rest) in enumerate(legs, start=1):
        row = {column: 1 for column in MID_WEGE_REQUIRED_COLS}
        row.update(H_ID=10, P_ID=1, W_ID=number, W_ZWECK=zweck, wegkm_imp=km, HP_ALTER=40, W_FOLGETAG=0,
                   hvm_imp=rest[0] if rest else 4, W_RBW=rest[1] if len(rest) > 1 else 2,
                   W_SO1=so1 if number == 1 else 701, W_SZS=6 + number, W_SZM=0, W_AZS=6 + number, W_AZM=20,
                   wegmin_imp1=20, MODE=mode)
        rows.append(row)
    frame = pd.DataFrame(rows)
    if shuffle:
        frame = frame.iloc[::-1]
    frame.to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    return load_mid_wege(tmp_path, **options)


def _codes(wege):
    return wege.sort_values("W_ID")["W_ZWECK"].tolist()


@pytest.mark.parametrize("codes, expected", [
    # work -> business -> back to work -> home: the observed pattern behind most cases
    ([1, 2, 9, 8], [1, 2, 1, 8]),
    # two returns in a row go back one place each
    ([1, 4, 7, 9, 9, 8], [1, 4, 7, 4, 1, 8]),
    # an origin that IS home stays the reported code (model: home)
    ([4, 9], [4, 9]),
    ([1, 8, 4, 9], [1, 8, 4, 9]),
])
def test_return_leg_leads_to_the_origin_of_the_previous_leg(tmp_path, codes, expected):
    wege = _load(tmp_path, [(code, 5.0 + i) for i, code in enumerate(codes)], shuffle=True, **RETURN)
    assert _codes(wege) == expected
    purposes = trips.map_purpose(wege.sort_values("W_ID"))["purpose"].tolist()
    assert not any(a == b == "home" for a, b in zip(["home"] + purposes, purposes))


def test_return_leg_ignores_business_round_records_and_an_unrecorded_start(tmp_path):
    # An rbW summary record is not a movement between places, so it is no origin to return from.
    assert _codes(_load(tmp_path, [(1, 5.0), (4, 2.0), (2, 9.0, 4, 1), (9, 2.0), (8, 5.0)], **RETURN)) == [1, 4, 2, 1, 8]
    # The day began elsewhere and the diary does not say where: the code stays, nothing is guessed.
    assert _codes(_load(tmp_path, [(4, 5.0), (9, 5.0), (8, 7.0)], so1=2, **RETURN)) == [4, 9, 8]


@pytest.mark.parametrize("legs, mode, kept_ids", [
    ([(4, 3.0), (8, 3.0), (8, 3.0), (7, 9.0), (8, 9.0)], 3, [1, 2, 4, 5]),   # one copy
    ([(4, 3.0), (8, 3.0), (8, 3.0), (8, 3.0)], 3, [1, 2]),                   # a copy of a copy
    ([(4, 3.0), (9, 3.0), (8, 3.0)], 3, [1, 2]),                             # home was reached with code 9
    ([(4, 3.0), (8, 3.0)], 3, [1, 2]),                                       # the ordinary way home, same length
    ([(1, 5.0), (2, 3.0), (9, 3.0), (8, 3.0)], 3, [1, 2, 3, 4]),             # code 9 led back to work, not home
    ([(4, 3.0), (8, 3.0), (8, 3.5)], 3, [1, 2, 3]),                          # another length: no exact copy
    ([(4, 3.0), (8, 3.0), (8, 3.0, 1)], 3, [1, 2, 3]),                       # another mode: no exact copy
    ([(4, 3.0), (8, 3.0), (8, 3.0)], 4, [1, 2, 3]),                          # online diaries had no insertion
])
def test_only_exact_paper_copies_are_dropped(tmp_path, legs, mode, kept_ids):
    wege = _load(tmp_path, legs, mode=mode, **RETURN, **COPIES)
    assert wege["W_ID"].tolist() == kept_ids
    facts = diary_facts.compute_diary_facts(wege)
    assert facts["n_dropped_home_copies"].tolist() == [len(legs) - len(kept_ids)]


def test_switches_off_leave_the_delivery_untouched(tmp_path):
    legs = [(1, 5.0), (2, 3.0), (9, 3.0), (8, 5.0), (8, 5.0)]
    wege = _load(tmp_path, legs)
    pd.testing.assert_frame_equal(wege, pd.read_csv(tmp_path / "MiD2023_Wege.csv"))
    assert list(diary_facts.compute_diary_facts(wege).columns) == list(diary_facts.FACT_COLUMNS)


def test_dropping_copies_needs_the_survey_mode(tmp_path):
    _load(tmp_path, [(4, 3.0), (8, 3.0)])
    frame = pd.read_csv(tmp_path / "MiD2023_Wege.csv").drop(columns="MODE")
    frame.to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    with pytest.raises(ValueError, match="MODE"):
        load_mid_wege(tmp_path, **COPIES)


def test_trip_count_seed_subtracts_the_dropped_copies(tmp_path):
    """5 reported legs, 2 of them copies: the plan has 3 trips, so the seed must say 3-4, not 5+."""
    wege = _load(tmp_path, [(4, 3.0), (8, 3.0), (8, 3.0), (8, 3.0), (8, 4.0)], **COPIES)
    persons = pd.DataFrame({"H_ID": [10], "P_ID": [1], "source_H_ID": [10], "source_P_ID": [1],
                            "member_imputed": [False], "anzwege1": [5], "alter_gr1": [3]})
    persons = diary_facts.attach_plan_source_facts(persons, diary_facts.compute_diary_facts(wege))
    kwargs = dict(rng=np.random.RandomState(0), counts_closure=True)
    assert derive_trip_class_seed(persons, **kwargs)["trip_class"].tolist() == [3]
    assert derive_trip_class_seed(persons, drop_inserted_home_copies=True, **kwargs)["trip_class"].tolist() == [2]
    with pytest.raises(KeyError, match="src_n_dropped_home_copies"):
        derive_trip_class_seed(persons.drop(columns="src_n_dropped_home_copies"), drop_inserted_home_copies=True, **kwargs)


def test_every_model_reader_of_the_trip_table_passes_the_switches():
    """A reader that loads the table without the switches describes another day than the trip build."""
    calls, bare = 0, []
    for path in sorted((REPO / "braunschweig").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "load_mid_wege(" not in source and "load_donor(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "load_mid_wege":
                calls += 1
                if not any(keyword.arg is None for keyword in node.keywords):
                    bare.append(f"{path.relative_to(REPO)}:{node.lineno}")
            # MidSource.load_donor returns the same trips; the PopulationSim stage discards them.
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "load_donor"
                    and path.parent.name != "stage"
                    and not {None, "leg_repairs", "injected"} & {keyword.arg for keyword in node.keywords}):
                bare.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert calls >= 8, "the scan no longer finds the known readers"
    assert not bare
