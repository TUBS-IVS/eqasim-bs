"""Leisure and escort participation flags of kept immobile diaries (issue #848).

``diary_plan_match`` keeps a donor whose diary is 803 ("no diary") with ``mobil != 1``: zero trips
is the observed day, and the plan built from it is empty. The participation seed used to impute the
leisure and escort flags of such a source from the age band, so the controls asked for trips an
empty plan cannot contain. These tests pin the correction in both seed paths: it clears exactly
those flags after the draws, leaves the random stream of every other flag alone, and with the
switch off changes nothing.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from braunschweig.popsim import mid  # noqa: E402
from braunschweig.popsim import sources  # noqa: E402
from braunschweig.popsim.kreis_attribute_control import REGISTRY  # noqa: E402
from braunschweig.popsim.mid import participation  # noqa: E402

FLAGS = ("leisure_participation", "escort_participation")
ENTRIES = [next(e for e in REGISTRY if e.name == name) for name in FLAGS]
WEGE_HEADER = ("H_ID;P_ID;W_ID;W_ZWECK;hvm_imp;W_SZS;W_SZM;W_AZS;W_AZM;wegkm_imp;wegmin_imp1;"
               "W_RBW;W_SO1;HP_ALTER;W_FOLGETAG\n")


def _leg(h, p, w_id, purpose):
    return f"{h};{p};{w_id};{purpose};4;9;0;9;30;2.0;20;0;1;40;0\n"


# --------------------------------------------------------------------------------------------
# Completed-donor path (project_completed_seed): one donor class per row, all in age band 5.
# The only band-5 donors with a leisure/escort leg are E and F, so every imputed flag in the band
# is 1 whatever the random draw is; the contradiction is therefore deterministic.
#   A  803, mobil 0           kept immobile, own source              -> corrected
#   B  has trips, source = A  recipient of a kept immobile donor     -> corrected
#   C  803, mobil 1           mobile 803 (not kept)                  -> regular imputation
#   D  804, mobil 0           unknown mobility (not kept)            -> regular imputation
#   E  holiday diary with real leisure + escort legs                 -> regular path
#   F  ordinary diary with real leisure + escort legs                -> regular path
#   G  diary with a work leg only (age band 3)                       -> regular path, flags 0
#   H  803, mobil 0, holiday  kept immobile                          -> corrected
# --------------------------------------------------------------------------------------------
_DONORS = pd.DataFrame({
    "key": list("ABCDEFGH"),
    "anzwege1": [803, 3, 803, 804, 2, 2, 1, 803],
    "mobil": [0, 1, 1, 0, 1, 1, 1, 0],
    "feiertag": [0, 0, 0, 0, 1, 0, 0, 1],
    "alter_gr1": [5, 5, 5, 5, 5, 5, 3, 5],
    "source": list("AABCEFGH"),
})
CORRECTED = ["A", "B", "H"]


def _project_inputs(tmp_path):
    cols = sources.get_source("mid").seed_columns()
    keys = _DONORS["key"]
    households = pd.DataFrame({
        cols.household_id: "h" + keys, cols.household_weight: 1.0,
        "H_GR": 1, "H_MIETE": 1, "haustyp": 1, "RegioStaR7": 73})
    persons = pd.DataFrame({
        cols.person_household_id: "h" + keys, cols.person_id: "p" + keys,
        cols.person_weight: 1.0, cols.age: 40, cols.sex: 1,
        "anzwege1": _DONORS["anzwege1"], "alter_gr1": _DONORS["alter_gr1"],
        "mobil": _DONORS["mobil"], "feiertag": _DONORS["feiertag"],
        "source_H_ID": "h" + _DONORS["source"], "source_P_ID": "p" + _DONORS["source"]})
    legs = [("E", 7), ("E", 6), ("F", 7), ("F", 6), ("G", 1), ("B", 7)]
    (tmp_path / "MiD2023_Wege.csv").write_text(
        WEGE_HEADER + "".join(_leg("h" + k, "p" + k, 100 + i, z) for i, (k, z) in enumerate(legs)),
        encoding="utf-8")
    return cols, households, persons


def _project(tmp_path, **kwargs):
    cols, households, persons = _project_inputs(tmp_path)
    _, seed = mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=ENTRIES,
        kreis_seed_rng=np.random.RandomState(7), mid_dir=tmp_path, **kwargs)
    indexed = seed.set_index(cols.person_id)
    indexed.attrs.update(seed.attrs)  # set_index does not hand the counts on
    return indexed


def test_completed_donor_path_clears_only_kept_immobile_flags_and_keeps_the_stream(tmp_path):
    off = _project(tmp_path)
    on = _project(tmp_path, consistent_immobile_participation=True)
    corrected, rest = ["p" + k for k in CORRECTED], ["p" + k for k in "CDEFG"]
    # the defect on the unchanged path: an empty plan with positive flags (premise of the fix)
    assert (off.loc[corrected, list(FLAGS)] == 1).all().all()
    assert (on.loc[corrected, list(FLAGS)] == 0).all().all()
    # every other person, every flag and every other column: identical, so the draws of the other
    # flags were not disturbed; the mobile 803, 804, holiday and ordinary diaries keep their path
    pd.testing.assert_frame_equal(on.loc[rest], off.loc[rest])
    pd.testing.assert_frame_equal(on.drop(columns=list(FLAGS)), off.drop(columns=list(FLAGS)))
    assert on.loc[["pE", "pF"], list(FLAGS)].eq(1).all().all()
    assert on.loc["pG", list(FLAGS)].eq(0).all()


def test_off_path_is_identical_and_silent(tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        default = _project(tmp_path)
        explicit_off = _project(tmp_path, consistent_immobile_participation=False)
    pd.testing.assert_frame_equal(explicit_off, default)
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert "DISABLED" in caplog.text  # the state is visible, not silent


@pytest.mark.parametrize("path", ["project_completed_seed", "load_mid_seed"])
def test_both_seed_paths_write_the_counts_into_the_stage_report(tmp_path, path):
    """The counts of the correction reach census_filtered_report.json from whichever seed path ran;
    off, or with no leisure/escort control, the entry says so; on with counts gone raises."""
    import json
    from braunschweig.popsim import stage as popsim_stage
    if path == "project_completed_seed":
        seed = _project(tmp_path, consistent_immobile_participation=True)
        expected = {"n_persons": 8, "n_kept": 3}
    else:
        _write_mid(tmp_path)
        seed = _load(tmp_path, consistent_immobile_participation=True)
        expected = {"n_persons": 4, "n_kept": 1}
    counts = seed.attrs[participation.IMMOBILE_PARTICIPATION_COUNTS_ATTR]
    assert {k: counts[k] for k in expected} == expected
    assert counts["positives_before"] == {f: expected["n_kept"] for f in FLAGS}
    assert counts["positives_after"] == {f: 0 for f in FLAGS}
    assert counts["positives_on_zero_trip_days_after"] == {f: 0 for f in FLAGS}

    out_dir = tmp_path / "stage"
    out_dir.mkdir()
    context = type("_Context", (), {"path": lambda self: str(out_dir)})()
    report_file = out_dir / popsim_stage.CENSUS_FILTERED_REPORT_FILE
    report_file.write_text(json.dumps({"zgb_cell_filter": {"n": 1}}), encoding="utf-8")
    popsim_stage._write_immobile_participation_report(context, seed, ENTRIES, enabled=True)
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["zgb_cell_filter"] == {"n": 1}
    assert report["immobile_participation_correction"] == {"enabled": True, "applied": True, **counts}

    off = pd.DataFrame({"H_ID": [1]})
    popsim_stage._write_immobile_participation_report(context, off, ENTRIES, enabled=False)
    assert json.loads(report_file.read_text(encoding="utf-8"))["immobile_participation_correction"] == {
        "enabled": False, "applied": False}
    popsim_stage._write_immobile_participation_report(context, off, [], enabled=True)  # no leisure/escort control
    assert json.loads(report_file.read_text(encoding="utf-8"))["immobile_participation_correction"] == {
        "enabled": True, "applied": False}
    with pytest.raises(ValueError, match="counts missing"):  # on, control active, counts dropped
        popsim_stage._write_immobile_participation_report(context, off, ENTRIES, enabled=True)


# --- direct path (load_mid_seed): the person's own diary is the plan --------------------------


def _write_mid(tmp_path, with_mobil=True):
    (tmp_path / "MiD2023_Haushalte.csv").write_text(
        "H_ID;H_GEW;RegioStaR7;H_GR;H_MIETE;haustyp\n" + "".join(
            f"{h};1.0;71;1;1;1\n" for h in (1, 2, 3, 4)), encoding="utf-8")
    header = "P_ID;H_ID;P_GEW;HP_ALTER;HP_SEX;kernwo;anzwege1;alter_gr1" + (";mobil" if with_mobil else "")
    rows = [(11, 1, 803, 0), (12, 2, 2, 1), (13, 3, 2, 1), (14, 4, 803, 1)]
    (tmp_path / "MiD2023_Personen.csv").write_text(
        header + "\n" + "".join(
            f"{p};{h};1.0;40;1;1;{a};5" + (f";{m}" if with_mobil else "") + "\n"
            for p, h, a, m in rows), encoding="utf-8")
    (tmp_path / "MiD2023_Wege.csv").write_text(
        WEGE_HEADER + "".join(_leg(h, p, i, z) for i, (h, p, z) in enumerate(
            [(2, 12, 7), (2, 12, 6), (3, 13, 7), (3, 13, 6)])), encoding="utf-8")


def _load(tmp_path, **kwargs):
    _hh, persons, _report = mid.load_mid_seed(
        tmp_path, day_filter_values=(), kreis_control_entries=ENTRIES,
        kreis_seed_rng=np.random.RandomState(7), **kwargs)
    indexed = persons.set_index("P_ID")
    indexed.attrs.update(persons.attrs)
    return indexed


def test_direct_path_clears_the_kept_immobile_person_only(tmp_path):
    _write_mid(tmp_path)
    off = _load(tmp_path)
    on = _load(tmp_path, consistent_immobile_participation=True)
    assert (off.loc[11, list(FLAGS)] == 1).all()          # contradiction on the unchanged path
    assert (on.loc[11, list(FLAGS)] == 0).all()
    pd.testing.assert_frame_equal(on.drop(index=11), off.drop(index=11))  # mobile 803 (14) untouched
    assert (on.loc[14, list(FLAGS)] == 1).all()


def test_direct_path_off_does_not_need_the_mobility_column(tmp_path):
    _write_mid(tmp_path, with_mobil=False)
    assert "mobil" not in _load(tmp_path).columns
    with pytest.raises(KeyError, match="mobil"):
        _load(tmp_path, consistent_immobile_participation=True)


# --- fail-loud guards and the zero-trip-day check ---------------------------------------------


def _frame(**overrides):
    persons = pd.DataFrame({
        "H_ID": [1, 2], "P_ID": 1, "anzwege1": [803, 2], "mobil": [0, 1],
        "leisure_participation": [1, 1], "escort_participation": [1, 1]})
    legs = pd.DataFrame({"H_ID": [2, 2], "P_ID": 1, "W_ZWECK": [7, 6]})
    return persons.assign(**overrides), legs


def test_kept_immobile_class_follows_the_source_and_counts_missing_mobil_as_not_mobile():
    persons = pd.DataFrame({
        "H_ID": [1, 2, 3, 4], "P_ID": 1,
        "anzwege1": [803, 803, 2, 2], "mobil": [np.nan, 0, 1, 1],
        "source_H_ID": [1, 3, 3, 1], "source_P_ID": 1})
    # 1: 803 with unknown mobility is kept (mobil != 1); 2: own row 803/immobile but it executes a
    # mobile donor's plan; 3: ordinary diary; 4: recipient of the kept donor 1
    assert participation.kept_immobile_sources(persons).tolist() == [True, False, False, True]


def test_kept_immobile_donor_with_physical_trips_raises():
    persons, legs = _frame()
    with pytest.raises(ValueError, match="physical trips"):
        participation.correct_immobile_participation(
            persons, legs.assign(H_ID=1), enabled=True)


def test_zero_trip_day_check_sees_what_the_class_missed():
    persons, legs = _frame()
    assert participation.count_participation_on_zero_trip_days(persons, legs) == {
        "leisure_participation": 1, "escort_participation": 1}
    corrected = participation.correct_immobile_participation(persons, legs, enabled=True)
    assert participation.count_participation_on_zero_trip_days(corrected, legs) == {
        "leisure_participation": 0, "escort_participation": 0}
    # a day with zero trips (anzwege1 0, no leg) whose flag is positive is not a kept immobile 803:
    # the correction cannot fix it and must fail instead of passing it on
    with pytest.raises(ValueError, match="remain on zero-trip"):
        participation.correct_immobile_participation(
            persons.assign(anzwege1=[0, 2]), legs, enabled=True)
