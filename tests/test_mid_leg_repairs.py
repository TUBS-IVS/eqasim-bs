"""Home-to-home trips that the MiD reading invented (issue #375).

Two defects are pinned here, both on the table every consumer reads (``load_mid_wege``):

* ``W_ZWECK`` 9 ("Rueckweg vom vorherigen Weg") leads back to where the PREVIOUS leg started, not
  home. Read as "home", a business errand from work became work -> business -> home -> home.
* The paper questionnaires (``MODE`` 3) carry return-home legs that infas inserted although the
  person was already home: exact copies (length and mode) of the preceding home leg.
"""
import ast
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import diary_facts, enriched_adapter, plan_validation, trips
from braunschweig.popsim.closure_dwell import ClosureDwellModel
from braunschweig.popsim.mid.donor import MID_WEGE_REQUIRED_COLS, load_mid_wege
from braunschweig.popsim.mid.participation import derive_trip_class_seed
from braunschweig.popsim.stage import config_keys
from matsim.scenario import population
from synthesis.output import select_person_output_columns

REPO = Path(__file__).resolve().parents[1]
RETURN, COPIES = {"return_legs_to_previous_origin": True}, {"drop_inserted_home_copies": True}
AWAY = {"infer_day_start_away": True, "day_start_away_before_hour": 4}
NIGHT = {"infer_day_start_from_night_shift": True}
STAGES = {"merge_home_stages": True, "home_stage_max_gap_minutes": 10}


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
    # straight back from home: to the place the way home had started from
    ([4, 8, 9, 8], [4, 8, 4, 8]),
    ([1, 2, 9, 8, 9, 8], [1, 2, 1, 8, 1, 8]),
    ([4, 9, 9, 8], [4, 9, 4, 8]),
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
    assert _codes(_load(tmp_path, [(4, 5.0), (9, 5.0), (7, 7.0)], so1=2, **RETURN)) == [4, 9, 7]
    # Straight after the arrival home that began the day it is a way out from the real home, to an unknown place.
    assert _codes(_load(tmp_path, [(8, 5.0), (9, 6.0), (8, 7.0), (9, 7.0)], so1=2, **RETURN)) == [8, 99, 8, 99]
    assert _codes(_load(tmp_path, [(9, 5.0), (9, 6.0), (8, 7.0)], so1=2, **RETURN)) == [9, 99, 8]
    # Back to the unrecorded start and from there to the place just left.
    assert _codes(_load(tmp_path, [(4, 5.0), (9, 5.0), (9, 5.0), (8, 7.0)], so1=2, **RETURN)) == [4, 9, 4, 8]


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
    assert facts["n_legs_removed"].tolist() == [len(legs) - len(kept_ids)]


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
    assert derive_trip_class_seed(persons, leg_repairs_active=True, **kwargs)["trip_class"].tolist() == [2]
    with pytest.raises(KeyError, match="src_n_legs_removed"):
        derive_trip_class_seed(persons.drop(columns="src_n_legs_removed"), leg_repairs_active=True, **kwargs)


def test_every_reader_of_the_trip_table_passes_the_repairs_on():
    """A reader without the repairs describes another day than the trip build. Scanned: every call of a function
    with a ``leg_repairs`` parameter, so forgetting to hand it on fails too, not only a bare load."""
    sources = {path: path.read_text(encoding="utf-8")
               for path in [*sorted((REPO / "braunschweig").rglob("*.py")), REPO / "scripts/calibrate_secondary_scorer.py"]}
    takes_repairs = {}                      # function name -> position of the parameter (None: ** or keyword-only)
    for source in sources.values():
        for node in ast.walk(ast.parse(source)) if "leg_repairs" in source else ():
            if isinstance(node, ast.FunctionDef):
                names = [argument.arg for argument in node.args.args]
                if "leg_repairs" in names:
                    takes_repairs[node.name] = names.index("leg_repairs")
                elif (node.args.kwarg and node.args.kwarg.arg == "leg_repairs") or "leg_repairs" in [
                        argument.arg for argument in node.args.kwonlyargs]:
                    takes_repairs[node.name] = None
    assert {"load_mid_wege", "load_donor", "_shared_mid_wege_loader"} <= set(takes_repairs)
    calls, bare = 0, []
    for path, source in sources.items():
        if not any(f"{name}(" in source for name in takes_repairs):
            continue                        # parsing every file would take half a minute
        tree = ast.parse(source)
        # A function of the same name defined in the file itself, without the parameter, is another one.
        own = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)
               and "leg_repairs" not in ast.unparse(node.args)}
        for node in ast.walk(tree):
            name = getattr(node.func, "attr", getattr(node.func, "id", "")) if isinstance(node, ast.Call) else ""
            if name not in takes_repairs or name in own:
                continue
            keywords, position = {keyword.arg for keyword in node.keywords}, takes_repairs[name]
            if name == "load_donor" and ("injected" in keywords or path.parent.name == "stage"):
                continue                    # another donor source; the PopulationSim stage discards these trips
            calls += 1
            if not {None, "leg_repairs"} & keywords and not (position is not None and len(node.args) > position):
                bare.append(f"{path.relative_to(REPO)}:{node.lineno} {name}")
    assert calls >= 12, "the scan no longer finds the known readers"
    assert not bare


class _Context:
    """The part of a synpp context the switches use; ``config`` serves both stages of a context."""

    def __init__(self, path, **values):
        self._path, self._values = path, {f"braunschweig.population.popsim.{key}": value for key, value in values.items()}

    def config(self, key, *default):
        return self._values.setdefault(key, *default)

    def path(self):
        return str(self._path)


def test_the_counts_of_every_repair_reach_the_stage_report(tmp_path):
    """One leg of each kind: the console log of a run is gone, its report file is not."""
    context = _Context(tmp_path, infer_day_start_away=True, infer_day_start_from_night_shift=True,
                       return_legs_to_previous_origin=True,
                       drop_inserted_home_copies=True, merge_home_stages=True, insert_missing_outbound_legs=True)
    config_keys.configure_mid_leg_repairs(context)
    diaries = [
        [(8, 5.0, 4, 60, 80)],                                                              # out at midnight
        [(1, 5.0, 4, 480, 500), (4, 2.0, 1, 720, 740), (9, 2.0, 1, 780, 800), (8, 5.0, 4, 960, 980)],
        [(4, 3.0, 4, 600, 620), (8, 3.0, 4, 700, 720), (8, 3.0, 4, 800, 820)],              # exact paper copy
        [(1, 5.0, 4, 480, 500), (8, 8.0, 5, 960, 990), (8, 1.0, 1, 992, 1004)],             # change of vehicle
        [(8, 1.5, 1, 1100, 1120)],                                                          # way out missing
        [(8, 1.5, 1, 250, 270), (4, 1.0, 1, 200, 210)],                                     # out of order: no room
        [(8, 9.0, 4, 345, 375), (1, 9.0, 4, 1260, 1305)],                                   # home from a night shift
    ]
    tables = []
    for household, legs in enumerate(diaries):
        _timed(tmp_path, legs, mode=3)
        tables.append(pd.read_csv(tmp_path / "MiD2023_Wege.csv").assign(H_ID=household))
    pd.concat(tables).to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    repaired = load_mid_wege(tmp_path, **config_keys.mid_leg_repair_options(context))
    report = json.loads((tmp_path / "mid_leg_repairs_report.json").read_text(encoding="utf-8"))
    assert report["legs_read"] == 16 and report["legs_returned"] == len(repaired) == 15
    assert report["options"]["home_stage_max_gap_minutes"] == 10
    counts = report["repairs"]
    assert counts["infer_day_start_from_night_shift"] == {"evening_work_last": 1, "morning_return_home": 1}
    assert counts["infer_day_start_away"] == {"diaries": 7, "began_abroad": 0, "night_arrival_home": 1}
    assert counts["return_legs_to_previous_origin"] == {
        "return_legs": 1, "led_to_a_recorded_place": 1, "led_home": 0, "unrecorded_origin": 0,
        "led_to_the_unrecorded_start": 0, "arrivals_dropped": 0}
    assert counts["drop_inserted_home_copies"] == {
        "paper_legs": 16, "already_home": 2, "untimed_dropped": 0, "copies_dropped": 1}
    assert counts["merge_home_stages"] == {"legs_merged": 2, "ways": 1}
    assert counts["insert_missing_outbound_legs"] == {"missing": 2, "inserted": 1, "left_as_reported": 1}


def test_the_switches_refuse_text_for_a_boolean(tmp_path):
    """``"off"`` and ``"false"`` are truthy: read as given they would switch the repair ON."""
    for text in ("off", "false"):
        with pytest.raises(ValueError, match="merge_home_stages"):
            config_keys.mid_leg_repair_options(_Context(
                tmp_path, **{**dict.fromkeys((key.rsplit(".", 1)[-1] for key in config_keys.MID_LEG_REPAIR_SWITCHES), False),
                             "merge_home_stages": text}))


def test_the_work_time_class_evaluation_reads_the_switches_of_its_yml_and_overrides():
    sys.path.append(str(REPO))
    from scripts.evaluate_work_time_class_runs import _ConfigView, _leg_repairs_of_runs
    keys = {f"braunschweig.population.popsim.{key}": value for key, value in (
        ("merge_home_stages", "off"), ("drop_inserted_home_copies", "on"), ("insert_missing_outbound_legs", "false"))}
    assert _leg_repairs_of_runs(_ConfigView(keys, {})) == {"drop_inserted_home_copies": True}
    whole_chain = {"braunschweig.population.popsim.insert_missing_outbound_legs": "on",
                   "braunschweig.population.popsim.time_imputation_mode": "whole_chain"}
    with pytest.raises(ValueError, match="whole_chain"):
        _leg_repairs_of_runs(_ConfigView(keys, whole_chain))


def test_inserting_ways_out_refuses_the_imputation_that_redraws_reported_times(tmp_path):
    whole_chain = dict(time_imputation_mode="whole_chain", mid_day_placement="clock_order")
    with pytest.raises(ValueError, match="whole_chain"):
        config_keys.configure_mid_leg_repairs(_Context(tmp_path, insert_missing_outbound_legs=True, **whole_chain))
    config_keys.configure_mid_leg_repairs(_Context(tmp_path, merge_home_stages=True, **whole_chain))


# ---- the home-to-home trips that remain after the two rules above -------------------------------

def _timed(tmp_path, legs, *, so1=1, so2=811, mode=4, **options):
    """Like ``_load`` with clock times. ``legs``: (W_ZWECK, km, hvm, departure, arrival) in minutes, None = no answer."""
    rows = []
    for number, (zweck, km, hvm, departure, arrival) in enumerate(legs, start=1):
        row = {column: 1 for column in MID_WEGE_REQUIRED_COLS}
        clock = [99] * 4 if departure is None else [departure // 60, departure % 60, arrival // 60 % 24, arrival % 60]
        row.update(H_ID=10, P_ID=1, W_ID=number, W_ZWECK=zweck, wegkm_imp=km, HP_ALTER=40, hvm_imp=hvm, W_RBW=2,
                   W_FOLGETAG=int((arrival or 0) >= 1440), W_SO1=so1 if number == 1 else 809, W_SO2=so2 if number == 1 else 809,
                   MODE=mode, wegmin_imp1=20 if departure is None else arrival - departure, W_ZWD=7704)
        row.update(zip(("W_SZS", "W_SZM", "W_AZS", "W_AZM"), clock))
        rows.append(row)
    pd.DataFrame(rows).to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    return load_mid_wege(tmp_path, **options).sort_values("W_ID").reset_index(drop=True)


@pytest.mark.parametrize("untimed", [1, 2])
def test_the_untimed_one_of_two_paper_home_legs_is_dropped(tmp_path, untimed):
    """The institute gave its inserted leg the clock times and the length of the way out; the respondent's own
    row has no times. Either order occurs, and the timed row carries the information."""
    legs = [(4, 3.0, 4, 600, 620), (8, 3.0, 4, 700, 720), (8, 3.0, 4, 700, 720)]
    legs[untimed] = (8, 8.0, 4, None, None)
    wege = _timed(tmp_path, legs, mode=3, **COPIES)
    assert wege[["W_ZWECK", "wegkm_imp", "W_SZS"]].values.tolist() == [[4, 3.0, 10], [8, 3.0, 11]]
    assert wege["n_legs_removed"].tolist() == [1, 1]
    assert len(_timed(tmp_path, legs, mode=4, **COPIES)) == 3, "nothing was inserted into online diaries"


@pytest.mark.parametrize("so1, so2, departure, away", [
    (1, 811, 90, True),       # comes home at half past one in the night
    (1, 811, 240, False),     # 04:00: an early trip of the day
    (810, 2, 700, True),      # the day began abroad (W_SO2)
    (810, 1, 700, False),
])
def test_a_day_that_starts_with_a_night_or_foreign_arrival_did_not_start_at_home(tmp_path, so1, so2, departure, away):
    wege = _timed(tmp_path, [(8, 5.0, 4, departure, departure + 20), (4, 2.0, 1, 900, 920), (8, 2.0, 1, 950, 970)],
                  so1=so1, so2=so2, **AWAY)
    kept = trips.legs_kept_by_the_trip_build(wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    assert kept["W_ZWECK"].tolist() == ([4, 8] if away else [8, 4, 8])


@pytest.mark.parametrize("first, last, away", [
    ((8, 9.0, 4, 345, 375), (1, 9.0, 4, 1260, 1305), True),      # home at 06:15, back on duty at 21:45
    ((9, 9.0, 4, 345, 375), (1, 9.0, 4, 1260, 1305), True),      # the same, written as "way back"
    ((8, 9.0, 4, 345, 375), (1, 9.0, 4, 1160, 1199), False),     # on duty before 20:00: no night shift
    ((8, 9.0, 4, 345, 375), (4, 9.0, 4, 1260, 1305), False),     # the day does not end at work
    ((8, 9.0, 4, 345, 375), (1, 9.0, 4, None, None), False),     # arrival at work unknown
    ((4, 9.0, 4, 345, 375), (1, 9.0, 4, 1260, 1305), False),     # the day does not begin with a way home
])
def test_a_night_worker_who_comes_home_in_the_morning_did_not_start_at_home(tmp_path, first, last, away):
    """Without the rule, rule 5 inserted a way out before the way home from the night shift: the person was at home
    during the shift, and the morning return of ADR-0219 found no time before that way out."""
    legs = [first, (6, 2.0, 4, 480, 490), (8, 2.0, 4, 500, 510), last]
    wege = _timed(tmp_path, legs, **AWAY, **NIGHT, **RETURN, insert_missing_outbound_legs=True)
    kept = trips.legs_kept_by_the_trip_build(wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    leads_home = first[0] in (8, 9)
    assert kept["W_ZWECK"].tolist() == [*([] if away else [99, first[0]] if leads_home else [4]), 6, 8, last[0]]
    # The switch alone decides: off, the invented way out is back.
    off = _timed(tmp_path, legs, **AWAY, **RETURN, insert_missing_outbound_legs=True)
    assert (off["W_ZWECK"].tolist()[0] == 99) == leads_home


def test_a_night_departure_to_an_activity_still_starts_at_home(tmp_path):
    assert _timed(tmp_path, [(1, 5.0, 4, 200, 220)], **AWAY)["W_SO1"].tolist() == [1]


def test_the_first_arrival_home_after_a_return_to_an_unrecorded_start_is_dropped(tmp_path):
    """The model starts every day at home, so [start elsewhere -> shop -> back -> home] would end home -> home."""
    legs = [(4, 2.0, 1, 600, 620), (9, 2.0, 1, 650, 670), (8, 30.0, 4, 900, 940), (7, 1.0, 1, 1000, 1010)]
    wege = _timed(tmp_path, legs, so1=2, **RETURN)
    assert wege["W_ZWECK"].tolist() == [4, 9, 7]
    assert wege["n_legs_removed"].tolist() == [1, 1, 1]


@pytest.mark.parametrize("mode", [3, 4])
def test_a_day_that_comes_home_from_elsewhere_and_goes_back_keeps_its_trips(tmp_path, mode):
    """Read as a second arrival home, the way back eight minutes later was merged or dropped as a copy, the arrival
    after it dropped, and the trip build drops the first leg: the day had no trip left."""
    legs = [(8, 5.0, 4, 580, 600), (9, 5.0, 4, 608, 628), (8, 5.0, 4, 880, 900)]
    wege = _timed(tmp_path, legs, so1=2, mode=mode, **AWAY, **RETURN, **COPIES, **STAGES,
                  insert_missing_outbound_legs=True)
    assert wege["W_ZWECK"].tolist() == [8, 99, 8]
    assert wege["W_SZS"].tolist() == [9, 10, 14]
    assert wege["n_legs_removed"].tolist() == [0, 0, 0]


def test_stages_of_one_way_home_become_one_trip(tmp_path):
    """MiD counts a change of vehicle as one trip: bus, five minutes of waiting, then the walk."""
    legs = [(1, 9.0, 4, 480, 500), (8, 8.0, 5, 1000, 1030), (8, 0.5, 1, 1035, 1042), (8, 0.2, 1, 1042, 1045),
            (7, 1.0, 1, 1100, 1110)]
    wege = _timed(tmp_path, legs, **STAGES)
    assert wege["W_ZWECK"].tolist() == [1, 8, 7]
    home = wege.iloc[1]
    assert (home.wegkm_imp, home.hvm_imp, home.wegmin_imp1) == (pytest.approx(8.7), 5, 45)
    assert (home.W_SZS * 60 + home.W_SZM, home.W_AZS * 60 + home.W_AZM) == (1000, 1045)
    assert wege["n_legs_removed"].tolist() == [2, 2, 2]


@pytest.mark.parametrize("second", [(8, 0.5, 1, 1041, 1050), (8, 0.5, 1, 1025, 1040), (8, 0.5, 1, None, None)])
def test_a_later_overlapping_or_untimed_home_leg_is_no_stage(tmp_path, second):
    legs = [(1, 9.0, 4, 480, 500), (8, 8.0, 5, 1000, 1030), second]
    assert len(_timed(tmp_path, legs, **STAGES)) == 3


def test_a_missing_way_out_is_inserted_with_unknown_purpose_and_time(tmp_path):
    legs = [(8, 4.0, 4, 600, 620), (1, 9.0, 4, 700, 720), (8, 9.0, 4, 1000, 1020), (8, 1.5, 1, 1100, 1120)]
    wege = _timed(tmp_path, legs, insert_missing_outbound_legs=True)
    assert wege["W_ZWECK"].tolist() == [99, 8, 1, 8, 99, 8]
    assert wege["W_ID"].tolist() == [1, 2, 3, 4, 5, 6]
    assert wege["wegkm_imp"].tolist() == [4.0, 4.0, 9.0, 9.0, 1.5, 1.5]
    assert wege["hvm_imp"].tolist() == [4, 4, 4, 4, 1, 1]
    assert wege.loc[[0, 4], ["W_SZS", "W_SZM", "W_AZS", "W_AZM"]].eq(99).all().all()
    assert wege["W_SO1"].tolist() == [1, 809, 809, 809, 809, 809]
    assert wege["n_legs_removed"].eq(-2).all()
    assert wege.loc[[0, 4], "W_ZWD"].eq(7705).all()


@pytest.mark.parametrize("legs", [
    [(4, 2.0, 1, 600, 620), (8, 2.0, 1, 640, 660), (8, 2.0, 1, 689, 709)],   # 29 min at home < 20 min way + 2 x 5 min
    [(8, 2.0, 1, 24, 44)],                                                   # the way out would lie before midnight
    [(4, 2.0, 1, 600, 620), (8, 2.0, 1, 640, 660), (8, 2.0, 1, 900, 920), (4, 2.0, 1, 860, 880)],  # disordered day
])
def test_no_way_out_is_invented_where_the_reported_times_leave_no_room(tmp_path, legs):
    wege = _timed(tmp_path, legs, insert_missing_outbound_legs=True)
    assert 99 not in wege["W_ZWECK"].tolist()


def test_the_inserted_way_out_reaches_the_trip_build_without_moving_a_reported_time(tmp_path):
    """End to end with the production time imputation: no home-to-home trip and every reported clock kept."""
    legs = [(1, 9.0, 4, 480, 500), (8, 9.0, 4, 960, 980), (8, 1.5, 1, 1100, 1120)]
    # A second, complete diary gives the time imputation observed stays to draw from.
    other = _timed(tmp_path, [(5, 2.0, 4, 540, 550), (8, 2.0, 4, 600, 610), (5, 2.0, 4, 700, 710), (8, 2.0, 4, 730, 740)])
    wege = _timed(tmp_path, legs, insert_missing_outbound_legs=True)
    wege = pd.concat([wege, other.assign(H_ID=11)], ignore_index=True)
    persons = pd.DataFrame({"person_id": [1, 2], "source_H_ID": [10, 11], "source_P_ID": [1, 1]})
    table, _report = trips.build_validated_trip_table(
        persons, wege, random_seed=1, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True,
        resample=True, time_imputation_mode="keep_readable", mid_day_placement="next_day_flag")
    table = table[table["person_id"] == 1].sort_values("trip_index")
    assert table["following_purpose"].tolist() == ["work", "home", "other", "home"]
    assert table["departure_time"].tolist()[:2] + table["departure_time"].tolist()[3:] == [480 * 60, 960 * 60, 1100 * 60]
    assert 980 * 60 < table["departure_time"].iloc[2] < table["arrival_time"].iloc[2] < 1100 * 60


def test_trip_count_seed_follows_every_repair(tmp_path):
    """2 reported legs, both home-to-home: with the two ways out the plan has 4 trips."""
    wege = _timed(tmp_path, [(8, 4.0, 4, 600, 620), (8, 1.5, 1, 1100, 1120)], insert_missing_outbound_legs=True)
    persons = pd.DataFrame({"H_ID": [10], "P_ID": [1], "source_H_ID": [10], "source_P_ID": [1],
                            "member_imputed": [False], "anzwege1": [2], "alter_gr1": [3]})
    persons = diary_facts.attach_plan_source_facts(persons, diary_facts.compute_diary_facts(wege))
    out = derive_trip_class_seed(persons, rng=np.random.RandomState(0), counts_closure=True, leg_repairs_active=True)
    assert out["trip_class"].tolist() == [2]


# ---- trips between two stays at the own work or school place (issue #901, ADR-0316) --------------

FIXED_STAGES = {"merge_work_and_school_stages": True, "work_school_stage_max_gap_minutes": 10}
WAY_HOME = {"recode_way_home_reported_as_work_or_school": True, "way_home_min_stay_minutes": 240}
BUSINESS = {"drop_business_legs_between_work_stays": True}


def _clock(wege, hour, minute):
    return (wege[hour] * 60 + wege[minute]).tolist()


@pytest.mark.parametrize("code", [1, 3, 11, 12])
def test_stages_of_one_way_to_work_or_school_become_one_trip(tmp_path, code):
    legs = [(code, 1.0, 1, 400, 412), (code, 20.0, 5, 418, 450), (8, 21.0, 5, 960, 1000)]
    wege = _timed(tmp_path, legs, **FIXED_STAGES)
    assert wege["W_ZWECK"].tolist() == [code, 8]
    way = wege.iloc[0]
    assert (way.wegkm_imp, way.hvm_imp, way.wegmin_imp1) == (pytest.approx(21.0), 5, 50)
    assert (way.W_SZS * 60 + way.W_SZM, way.W_AZS * 60 + way.W_AZM) == (400, 450)
    assert way.W_SO1 == 1 and wege["n_legs_removed"].tolist() == [1, 1]


@pytest.mark.parametrize("legs, kept", [
    ([(1, 1.0, 1, 400, 412), (1, 20.0, 5, 423, 450)], 2),          # eleven minutes: a stop of its own
    ([(1, 1.0, 1, 400, 412), (1, 20.0, 5, None, None)], 2),        # no clock time: nothing is guessed
    ([(12, 1.0, 1, 400, 412), (11, 2.0, 1, 415, 430)], 2),         # Kita, then school: two places
    ([(1, 1.0, 1, 400, 412), (2, 9.0, 4, 415, 430)], 2),           # a business trip that starts at once
    ([(2, 1.0, 4, 400, 412), (2, 9.0, 4, 415, 430)], 2),           # two business stops, same vehicle
    ([(2, 1.0, 1, 400, 412), (2, 90.0, 5, 415, 480)], 1),          # a business trip with a change of vehicle
])
def test_what_counts_as_a_stage_of_a_way_to_work_or_school(tmp_path, legs, kept):
    assert len(_timed(tmp_path, legs, **FIXED_STAGES)) == kept


@pytest.mark.parametrize("legs, so1, expected", [
    ([(1, 9.0, 4, 480, 500), (1, 9.0, 4, 960, 980)], 1, [1, 8]),
    ([(11, 1.0, 1, 480, 500), (11, 1.1, 1, 760, 780), (7, 3.0, 2, 900, 910), (8, 3.0, 2, 990, 1000)], 1, [11, 8, 7, 8]),
    ([(4, 2.0, 4, 400, 410), (8, 2.0, 4, 430, 440), (1, 9.0, 4, 480, 500), (1, 9.0, 4, 960, 980)], 1, [4, 8, 1, 8]),
    ([(1, 9.0, 4, 480, 500), (1, 9.0, 4, 700, 720)], 1, [1, 1]),                            # stay below four hours
    ([(1, 9.0, 4, 480, 500), (1, 4.0, 4, 960, 980)], 1, [1, 1]),                            # another length
    ([(1, 9.0, 4, 480, 500), (1, 9.0, 1, 960, 980)], 1, [1, 1]),                            # another mode
    ([(1, 9.0, 4, 480, 500), (1, 9.0, 4, 960, 980), (8, 9.0, 4, 990, 999)], 1, [1, 1, 8]),  # the way home follows
    ([(4, 2.0, 4, 400, 410), (1, 9.0, 4, 480, 500), (1, 9.0, 4, 960, 980)], 1, [4, 1, 1]),  # came from a shop
    ([(1, 9.0, 4, 480, 500), (1, 9.0, 4, 960, 980)], 2, [1, 1]),                            # the day began elsewhere
    ([(2, 9.0, 4, 480, 500), (2, 9.0, 4, 960, 980)], 1, [2, 2]),                            # business: rule of its own
])
def test_a_way_home_reported_as_a_way_to_work_or_school_leads_home(tmp_path, legs, so1, expected):
    assert _timed(tmp_path, legs, so1=so1, **WAY_HOME)["W_ZWECK"].tolist() == expected


@pytest.mark.parametrize("codes, expected, own", [
    ([1, 2, 1, 8], [1, 8], 2),             # the errand and the way back
    ([1, 2, 2, 2, 8], [1, 8], 3),          # a chain of customers
    ([2, 2, 8], [2, 8], 1),                # from home to two customers: the day stays a working day
    ([2, 1, 8], [1, 8], 1),                # a customer first: the day keeps its stay at the own workplace
    ([1, 4, 2, 8], [1, 4, 2, 8], 0),       # a stop in between: every trip has a length
    ([1, 1, 8], [1, 1, 8], 0),             # no business trip at either end
    ([1, 2, 8, 2, 1, 8], [1, 8, 1, 8], 2),
])
def test_business_trips_between_two_stays_at_work_leave_the_day(tmp_path, codes, expected, own):
    wege = _load(tmp_path, [(code, 5.0) for code in codes], shuffle=True, mode=4, **BUSINESS).sort_values("W_ID")
    assert wege["W_ZWECK"].tolist() == expected
    assert wege["n_legs_removed"].eq(own).all()
    assert wege["n_business_legs_removed"].eq(own).all()
    assert wege["business_km_removed"].tolist() == pytest.approx([5.0 * own] * len(expected))
    facts = diary_facts.compute_diary_facts(wege)
    assert facts["n_business_legs_removed"].tolist() == [own]


def test_the_dropped_business_trips_reach_the_person_outputs(tmp_path):
    """From the trip table through the plan-source facts to persons.csv and the MATSim person fields."""
    wege = _load(tmp_path, [(1, 5.0), (2, 7.0), (2, 9.0), (8, 5.0)], mode=4, **BUSINESS)
    persons = pd.DataFrame({"person_id": [0, 1], "household_id": [0, 1], "source_H_ID": [10, 11], "source_P_ID": [1, 1],
                            "source_person_id": [5, 6], "source_household_id": [3, 4]})
    out = enriched_adapter.run(diary_facts.attach_plan_source_facts(persons, diary_facts.compute_diary_facts(wege)))
    assert out["business_legs_count"].tolist() == [2, 0]
    assert out["business_distance_km"].tolist() == [16.0, 0.0]
    columns = ["business_legs_count", "business_distance_km"]
    assert select_person_output_columns(list(out.columns), "is_urban_resident")[-2:] == columns
    assert [field for field in population.effective_person_fields(out) if field in columns] == columns
    assert {column for column, *_ in population.RBW_PERSON_ATTRIBUTES} >= set(columns)
    # Without the rule no such column appears anywhere.
    plain = _load(tmp_path, [(1, 5.0), (8, 5.0)], mode=4, **RETURN)
    out = enriched_adapter.run(diary_facts.attach_plan_source_facts(persons, diary_facts.compute_diary_facts(plain)))
    assert not set(columns) & set(out.columns)


def test_a_business_round_record_is_not_touched_by_the_business_rule(tmp_path):
    wege = _load(tmp_path, [(1, 5.0), (8, 5.0), (2, 9.0, 4, 1), (2, 9.0, 4, 1)], **BUSINESS)
    assert len(wege) == 4 and wege["n_business_legs_removed"].eq(0).all()


def test_the_day_after_a_dropped_business_trip_past_midnight_keeps_its_times(tmp_path):
    """The dropped leg carried the next-day flag; the way home behind it is the one that now crosses."""
    legs = [(1, 9.0, 4, 900, 920), (2, 5.0, 4, 1430, 1450), (8, 9.0, 4, 1500, 1520)]
    wege = _timed(tmp_path, legs, **BUSINESS)
    wege["W_FOLGETAG"] = wege["W_FOLGETAG"].astype(int)
    assert wege["W_ZWECK"].tolist() == [1, 8] and wege["W_FOLGETAG"].tolist() == [0, 1]


def test_the_stay_at_work_spans_the_dropped_business_trip(tmp_path):
    legs = [(1, 9.0, 4, 340, 360), (2, 5.0, 4, 600, 620), (1, 5.0, 4, 680, 700), (8, 9.0, 4, 850, 870)]
    wege = _timed(tmp_path, legs, **BUSINESS)
    persons = pd.DataFrame({"person_id": [1], "source_H_ID": [10], "source_P_ID": [1]})
    table = trips.build_trip_table(persons, wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    assert table["following_purpose"].tolist() == ["work", "home"]
    assert table["to_own_workplace"].tolist() == [True, False]
    assert table["followed_by_dropped_leg"].tolist() == [False, False]
    assert table["activity_duration"].iloc[0] == (850 - 360) * 60


@pytest.mark.parametrize("legs, minutes", [
    ([(1, 9.0, 4, 480, 500), (2, 30.0, 4, 1020, 1080)], 580),
    ([(1, 9.0, 4, 480, 500), (2, 5.0, 4, 600, 620), (1, 5.0, 4, 700, 720)], 220),
    ([(1, 9.0, 4, 900, 920), (2, 5.0, 4, 1430, 1450)], 530),                      # past midnight
    ([(1, 9.0, 4, 480, 500), (2, 30.0, 4, None, None)], None),                    # no clock times: counted
    ([(1, 9.0, 4, 480, 500), (2, 5.0, 4, 600, 620), (2, 9.0, 4, None, None)], 120),   # the last readable arrival
    ([(1, 9.0, 4, 480, 500), (2, 5.0, 4, 470, 490)], None),                       # out of order: counted
])
def test_a_day_that_ends_with_a_business_trip_keeps_the_reported_end_of_work(tmp_path, legs, minutes):
    wege = _timed(tmp_path, legs, report_file=tmp_path / "report.json", **BUSINESS)
    assert len(wege) == 1
    assert wege["reported_stay_minutes"].fillna(-1).tolist() == [-1 if minutes is None else minutes]
    counts = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["repairs"]["drop_business_legs_between_work_stays"]
    assert (counts["days_ending_with_one"], counts["of_these_without_usable_clock_times"]) == (1, int(minutes is None))


@pytest.mark.parametrize("options", [{}, BUSINESS])
def test_nobody_goes_home_before_the_last_reported_business_trip_had_ended(tmp_path, options):
    """To work at 8:20, a business trip until 18:00, no way home reported: home from 19:00 (one hour of dwell)."""
    wege = _timed(tmp_path, [(1, 9.0, 4, 480, 500), (2, 30.0, 4, 1020, 1080)], **options)
    persons = pd.DataFrame({"person_id": [1], "source_H_ID": [10], "source_P_ID": [1]})
    table, _report = trips.build_validated_trip_table(
        persons, wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True, resample=False)
    home = table.sort_values("trip_index").iloc[-1]
    assert home["following_purpose"] == "home" and home["departure_time"] == 19 * 3600
    assert home["arrival_time"] - home["departure_time"] == (20 if options else 60) * 60


def test_a_late_business_trip_is_closed_from_stays_of_the_same_morning_that_lasted_longer(tmp_path):
    """Production dwell: the observed evening arrivals start a night shift and must not decide this way home."""
    wege = _timed(tmp_path, [(1, 9.0, 4, 480, 500), (2, 30.0, 4, 1200, 1230)], **BUSINESS)
    persons = pd.DataFrame({"person_id": [1], "source_H_ID": [10], "source_P_ID": [1]})
    hour = 3600.0
    for longer_stays, expected in ((30, 500 * 60 + 13 * hour), (29, 1230 * 60 + hour)):
        cells = {("work", 0): np.array([8 * hour] * 50 + [13 * hour] * longer_stays), ("work", 3): np.full(50, 9 * hour)}
        model = ClosureDwellModel(cells=cells, purpose_marginal={"work": np.concatenate(list(cells.values()))},
                                  rng=np.random.RandomState(0), min_obs=30)
        table = trips.build_trip_table(persons, wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
        home = plan_validation._append_return_home(table, hour, dwell_model=model).sort_values("departure_time").iloc[-1]
        assert home["following_purpose"] == "home" and home["departure_time"] == expected
        assert model.report["n_reported_stay"] == 1
        assert model.report["n_fallback_reported_stay"] == int(longer_stays < 30)


def test_a_joined_way_to_work_with_an_unreported_length_stays_unreported(tmp_path):
    legs = [(1, 1.0, 1, 400, 412), (1, 20.0, 5, 418, 450)]
    for second, expected in ((20.0, 21.0), (9999.0, 9999.0)):
        _timed(tmp_path, legs)
        table = pd.read_csv(tmp_path / "MiD2023_Wege.csv").assign(wegkm=[1.0, second])
        table.to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
        way = load_mid_wege(tmp_path, **FIXED_STAGES).iloc[0]
        assert (way["wegkm"], way["wegkm_imp"]) == (expected, 21.0)


def test_the_counts_of_the_work_and_school_rules_reach_the_report(tmp_path):
    context = _Context(tmp_path, **dict.fromkeys(
        ("merge_work_and_school_stages", "recode_way_home_reported_as_work_or_school",
         "drop_business_legs_between_work_stays"), True))
    config_keys.configure_mid_leg_repairs(context)
    diaries = [
        [(1, 1.0, 1, 400, 412), (1, 20.0, 5, 418, 450), (2, 4.0, 4, 600, 610), (1, 4.0, 4, 650, 660), (8, 21.0, 5, 960, 1000)],
        [(11, 1.0, 1, 480, 500), (11, 1.0, 1, 760, 780)],
        [(1, 9.0, 4, 480, 500), (1, 3.0, 1, 700, 720), (8, 9.0, 4, 960, 980)],                 # cause unknown: stays
        [(1, 9.0, 4, 480, 500), (1, 3.0, 1, None, None), (8, 9.0, 4, 960, 980)],               # no clock times: stays
    ]
    tables = []
    for household, legs in enumerate(diaries):
        _timed(tmp_path, legs)
        tables.append(pd.read_csv(tmp_path / "MiD2023_Wege.csv").assign(H_ID=household))
    pd.concat(tables).to_csv(tmp_path / "MiD2023_Wege.csv", index=False)
    load_mid_wege(tmp_path, **config_keys.mid_leg_repair_options(context))
    report = json.loads((tmp_path / "mid_leg_repairs_report.json").read_text(encoding="utf-8"))
    assert report["options"]["work_school_stage_max_gap_minutes"] == 10
    assert report["options"]["way_home_min_stay_minutes"] == 240
    assert report["repairs"]["merge_work_and_school_stages"] == {
        "legs_merged": 2, "ways": 1, "ways_work": 1, "ways_business": 0, "ways_education": 0}
    assert report["repairs"]["recode_way_home_reported_as_work_or_school"] == {
        "second_legs_after_such_a_stay": 1, "work": 0, "education": 1}
    assert report["repairs"]["drop_business_legs_between_work_stays"] == {
        "business_legs": 1, "between_work_stays": 2, "persons": 1, "kilometres": 8.0,
        "kept_leg_takes_own_workplace": 0, "days_ending_with_one": 0, "of_these_without_usable_clock_times": 0}
    assert report["legs_between_the_same_work_or_school_place"] == {
        "work_to_work": {"timed": 1, "untimed": 1}, "education_to_education": {"timed": 0, "untimed": 0}}
