"""Work-time classes on the plans against SrV (issue #709, round two, Part 4).

Covers the stage :mod:`braunschweig.analysis.synthesis.work_time_classes_vs_srv` on a 30-person
fixture run through ``execute()`` once per module (the switches on), against the REAL committed
SrV tables and the committed target (all tracked), plus the acceptance rule on hand-built tables.

The fixture, by person (home district; class PopulationSim counted; what happens to the day):

* 1-4 (03101, early): early days at the floor site ``vw_sz`` in Salzgitter; diaries ``h1``, ``h1``, ``h2``, ``h2``.
* 5 (03101, early): the trip build already gives an ordinary day (lost in the trip build).
* 6 (03101, early): early before the first-departure model, ordinary after its +3 h offset (lost in the model).
* 7 (03101, other): ordinary before the model, early after its -2 h offset (gained in the model).
* 8 (03101, late): late day at ``vw_sz``, replaced by a home-office day (a leisure donor day).
* 9 (03101, late): late day at ``vw_sz``, absent by the commute-day state.
* 10 (03101, other): absent by the general day absence.
* 11 (03101, other): business trips only (a work-purpose day without the own workplace).
* 12 (03101, other): leisure only.
* 13-16 (03102, late): late days at ``vw_sz``.
* 17-19 (03102, evening): evening days; 17 gets the morning return, 18 no departure fits, 19 works outside.
* 20 (03102, other): no trips at all.
* 21-22 (03102, other): ordinary days at an ordinary place in Salzgitter.
* 23-25 (03103, early) and 26-29 (03103, other): Wolfsburg residents (not surveyed by SrV), at work in Wolfsburg.
* 30 (03101, age 10): a pupil, outside the control's universe.
"""
from __future__ import annotations

import importlib
import inspect
import json
import os

import pandas as pd
import pytest

from braunschweig.analysis.synthesis import work_time_classes_vs_srv as W
from braunschweig.popsim.departure_time_model import OFFSET_COLUMN
from braunschweig.synthesis.shift_days import night_return
from braunschweig.synthesis.shift_days import workplace_exchange_stage as exchange_stage

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(REPO_ROOT, "eqasim-data", "data")
H = 3600.0

SZ_SITE, SZ_ORD, BS_ORD, WOB_SITE, WOB_ORD, EXT = "w_sz_site", "w_sz_ord", "w_bs_ord", "w_wob_site", "w_wob_ord", "w_ext"

# --------------------------------------------------------------------------- fixture

#: (departure h, arrival h, preceding, following, to_own_workplace, synthetic closure) per day kind, BEFORE the
#: first-departure model (the built trip table adds the person's offset).
DAYS = {
    "early": [(5.5, 6.0, "home", "work", True, False), (14.0, 14.5, "work", "home", False, False)],
    "late": [(13.5, 14.0, "home", "work", True, False), (22.0, 22.5, "work", "home", False, False)],
    "other": [(7.5, 8.0, "home", "work", True, False), (16.5, 17.0, "work", "home", False, False)],
    "evening": [(20.5, 21.0, "home", "work", True, False), (30.0, 30.5, "work", "home", False, True)],
    "business": [(8.0, 8.5, "home", "work", False, False), (12.0, 12.5, "work", "home", False, False)],
    "leisure": [(10.0, 10.5, "home", "leisure", False, False), (12.0, 12.5, "leisure", "home", False, False)],
    # early shifted 2 h later: an ordinary day (arrival 08:00) that a -2 h offset turns into an early one
    "early_plus_2h": [(7.5, 8.0, "home", "work", True, False), (16.0, 16.5, "work", "home", False, False)],
    "education": [(7.5, 7.8, "home", "education", False, False), (13.0, 13.3, "education", "home", False, False)],
}

#: person -> (home district, counted class, built day kind, offset s, workplace)
PERSONS = {
    1: ("03101", "early", "early", 0.0, SZ_SITE), 2: ("03101", "early", "early", 0.0, SZ_SITE),
    3: ("03101", "early", "early", 0.0, SZ_SITE), 4: ("03101", "early", "early", 0.0, SZ_SITE),
    5: ("03101", "early", "other", 0.0, BS_ORD),
    6: ("03101", "early", "early", 3 * H, BS_ORD),     # built times = early + 3 h -> ordinary
    7: ("03101", "other", "early_plus_2h", -2 * H, BS_ORD),  # ordinary before the model, built early
    8: ("03101", "late", "late", 0.0, SZ_SITE), 9: ("03101", "late", "late", 0.0, SZ_SITE),
    10: ("03101", "other", "other", 0.0, BS_ORD), 11: ("03101", "other", "business", 0.0, BS_ORD),
    12: ("03101", "other", "leisure", 0.0, None),
    13: ("03102", "late", "late", 0.0, SZ_SITE), 14: ("03102", "late", "late", 0.0, SZ_SITE),
    15: ("03102", "late", "late", 0.0, SZ_SITE), 16: ("03102", "late", "late", 0.0, SZ_SITE),
    17: ("03102", "evening", "evening", 0.0, SZ_SITE), 18: ("03102", "evening", "evening", 0.0, SZ_SITE),
    19: ("03102", "evening", "evening", 0.0, EXT),
    20: ("03102", "other", None, 0.0, None),
    21: ("03102", "other", "other", 0.0, SZ_ORD), 22: ("03102", "other", "other", 0.0, SZ_ORD),
    23: ("03103", "early", "early", 0.0, WOB_SITE), 24: ("03103", "early", "early", 0.0, WOB_SITE),
    25: ("03103", "early", "early", 0.0, WOB_SITE),
    26: ("03103", "other", "other", 0.0, WOB_ORD), 27: ("03103", "other", "other", 0.0, WOB_ORD),
    28: ("03103", "other", "other", 0.0, WOB_ORD), 29: ("03103", "other", "other", 0.0, WOB_ORD),
    30: ("03101", "other", "education", 0.0, None),
}
#: The donor diary (source_H_ID) each person executes; source_P_ID is 1 everywhere. Its MiD legs give the class
#: PopulationSim counted: 101-103 early, 201 late, 301 evening, 401 ordinary, 501 no leg, 601 a pupil's school day.
DIARY = {1: 101, 2: 101, 3: 102, 4: 102, 5: 103, 6: 103, 23: 103, 24: 103, 25: 103, 8: 201, 9: 201, 13: 201,
         14: 201, 15: 201, 16: 201, 17: 301, 18: 301, 19: 301, 20: 501, 30: 601}
OTHER_DIARY = 401
#: MiD legs per diary kind: (W_ZWECK, departure hour, departure minute, arrival hour, arrival minute); 1 = own
#: workplace, 8 = home, 3 = education.
WEGE = {"early": [(1, 5, 30, 6, 0), (8, 14, 0, 14, 30)], "late": [(1, 13, 30, 14, 0), (8, 22, 0, 22, 30)],
        "evening": [(1, 20, 30, 21, 0)], "other": [(1, 7, 30, 8, 0), (8, 16, 30, 17, 0)],
        "pupil": [(3, 7, 30, 7, 48), (8, 13, 0, 13, 18)]}
DIARY_KIND = {101: "early", 102: "early", 103: "early", 201: "late", 301: "evening", 401: "other", 601: "pupil"}


def _write_wege(directory):
    rows = []
    for diary, kind in DIARY_KIND.items():
        for index, (purpose, dep_h, dep_m, arr_h, arr_m) in enumerate(WEGE[kind], start=1):
            rows.append({"H_ID": diary, "P_ID": 1, "W_ID": index, "W_ZWECK": purpose, "hvm_imp": 4,
                         "W_SZS": dep_h, "W_SZM": dep_m, "W_AZS": arr_h, "W_AZM": arr_m, "wegkm_imp": 5.0,
                         "wegmin_imp1": 30, "W_RBW": 0, "W_SO1": 1, "HP_ALTER": 10 if kind == "pupil" else 40,
                         "W_FOLGETAG": 0})
    os.makedirs(directory, exist_ok=True)
    pd.DataFrame(rows).to_csv(os.path.join(directory, "MiD2023_Wege.csv"), index=False)


def _rows(pid, legs, offset=0.0, morning_column=False):
    rows = []
    for index, (dep, arr, prec, foll, own, closure, *rest) in enumerate(legs):
        row = {"person_id": pid, "trip_index": index, "departure_time": dep * H, "arrival_time": arr * H,
               "preceding_purpose": prec, "following_purpose": foll, "to_own_workplace": own,
               "is_synthetic_closure": closure, "followed_by_dropped_leg": False, "time_imputed": False,
               OFFSET_COLUMN: offset}
        if morning_column:
            row["is_morning_return"] = bool(rest[0]) if rest else False
        rows.append(row)
    return rows


def _built_trips():
    rows = []
    for pid, (_, _, kind, offset, _) in PERSONS.items():
        if kind is None:
            continue
        legs = [(dep + offset / H, arr + offset / H, *rest) for dep, arr, *rest in DAYS[kind]]
        rows += _rows(pid, legs, offset)
    return pd.DataFrame(rows)


def _day_trips(built):
    """The reporting day: 9 and 10 removed, 8 replaced by a leisure donor day, 17 with the morning return."""
    rows = []
    for pid, group in built.groupby("person_id", sort=True):
        if pid in (9, 10):
            continue
        if pid == 8:
            rows += _rows(8, DAYS["leisure"], morning_column=True)
            continue
        if pid == 17:
            rows += _rows(17, [(6.0, 6.5, "work", "home", False, True, True),
                               (20.5, 21.0, "home", "work", True, False, False)], morning_column=True)
            continue
        frame = group.copy()
        frame["is_morning_return"] = False
        rows += frame.to_dict("records")
    return pd.DataFrame(rows)


def _persons():
    """The enriched persons as the real population carries them: no seed-only work_time_class column."""
    return pd.DataFrame({"person_id": list(PERSONS), "household_id": [100 + pid for pid in PERSONS],
                         "age": [10 if pid == 30 else 40 for pid in PERSONS]})


def _sampled():
    """synthesis.population.sampled: the person's own donor key and the plan source it executes."""
    return pd.DataFrame({"person_id": list(PERSONS), "household_id": [100 + pid for pid in PERSONS],
                         "H_ID": [9000 + pid for pid in PERSONS], "P_ID": [1 for _ in PERSONS],
                         "source_H_ID": [DIARY.get(pid, OTHER_DIARY) for pid in PERSONS],
                         "source_P_ID": [1 for _ in PERSONS]})


def _places():
    return pd.DataFrame({
        "location_id": [SZ_SITE, SZ_ORD, BS_ORD, WOB_SITE, WOB_ORD, EXT],
        "has_place": [True, True, True, True, True, False],
        "place_type": ["production", "other", "other", "production", "other", "other"],
        "is_shift_place": [True, False, False, True, False, False],
        "town": ["03102000", "03102000", "03101000", "03103000", "03103000", "EXT_1"],
        "site_id": ["vw_sz", "", "", "vw_wob", "", ""]})


def _work():
    rows = [(pid, value[4]) for pid, value in PERSONS.items() if value[4] is not None]
    return pd.DataFrame({"person_id": [r[0] for r in rows], "location_id": [r[1] for r in rows]})


def _site_floors():
    rows = []
    for site, cls, share, floor, slots, reserved, paired, binding in (
            ("vw_sz", "early", 0.126, 2, 12, 2, 2, "none"), ("vw_sz", "late", 0.126, 2, 12, 2, 2, "none"),
            ("vw_sz", "evening", 0.025, 1, 12, 0, 0, "class_persons"),
            ("hospital_x", "early", 0.2, 3, 0, 0, 0, "slots")):
        rows.append({"grouping": "site", "id": site, "shift_class": cls, "persons_before": 4,
                     "persons_without_floors": 4, "persons_after": 4, "share_source": "division",
                     "wz_division": "29", "floor_share": share, "base_persons": 12, "floor_persons": floor,
                     "slots": slots, "reserved": reserved, "drawn": reserved, "paired": paired,
                     "shortfall": floor - reserved, "paired_shortfall": floor - paired, "binding": binding,
                     "floor_cut": False, "balanced_fill": 0.0})
    for town, cls, before, without, after in (("03102000", "early", 3, 3, 4), ("03102000", "late", 6, 6, 6),
                                              ("03102000", "evening", 2, 2, 2), ("03103000", "early", 3, 3, 3)):
        rows.append({"grouping": "town", "id": town, "shift_class": cls, "persons_before": before,
                     "persons_without_floors": without, "persons_after": after})
    return pd.DataFrame(rows, columns=exchange_stage.SITE_FLOOR_COLUMNS)


def _by_site():
    return pd.DataFrame([
        {"grouping": "town_place_type", "site_id": "", "town": "03102000", "place_type": "production",
         "reason": "", "work_time_class": "early", "persons_before": 3, "persons_after": 4},
        {"grouping": "town_place_type", "site_id": "", "town": "03102000", "place_type": "production",
         "reason": "", "work_time_class": "late", "persons_before": 6, "persons_after": 6}])


SHIFT_REPORT = {"district_basis": "realised_workplace_district", "by_district_and_class": [
    {"district": "03102", "class": "early", "expected": 1.0, "allocated": 1, "emitted": 1, "final": 1},
    {"district": "03102", "class": "late", "expected": 0.2, "allocated": 0, "emitted": 0, "final": 0},
    {"district": "03102", "class": "other", "expected": 2.8, "allocated": 3, "emitted": 3, "final": 3}]}


def _incommuters(night=False):
    """The in-commuter frames (persons and activities in the plan schema of the stage): 1001 early at the site, 1002 to
    1004 ordinary days; with ``night`` also 1005 at the site with a night day (work until 06:00, home, work from
    21:00; ADR-0232)."""
    persons = pd.DataFrame({"person_id": [1001, 1002, 1003, 1004] + ([1005] if night else []),
                            "work_location_id": [SZ_SITE, SZ_SITE, SZ_ORD, SZ_ORD] + ([SZ_SITE] if night else [])})
    starts = {1001: (6.0, 14.0), 1002: (8.0, 16.5), 1003: (8.0, 16.5), 1004: (8.0, 16.5)}
    nan = float("nan")
    rows = []
    for pid, (start, end) in starts.items():
        rows += [("home", nan, (start - 0.5) * H), ("work", start * H, end * H), ("home", (end + 0.5) * H, nan)]
    if night:
        rows += [("work", nan, 6.0 * H), ("home", 6.5 * H, 20.5 * H), ("work", 21.0 * H, nan)]
    ids = [pid for pid in persons["person_id"] for _ in range(3)]
    frame = pd.DataFrame(rows, columns=["purpose", "start_time", "end_time"])
    frame.insert(0, "person_id", ids)
    frame.insert(1, "activity_index", [0, 1, 2] * len(persons))
    frame["is_first"] = frame["activity_index"] == 0
    frame["is_last"] = frame["activity_index"] == 2
    return {"persons": persons, "activities": frame}


SWITCHES_ON = {
    W.KEY_COMMUTE_DAY_STATE_ENABLED: True, W.KEY_DAY_ABSENCE_ENABLED: True, W.KEY_MORNING_RETURN_ENABLED: True,
    W.KEY_EXCHANGE_ENABLED: True, W.KEY_SITE_FLOORS_ENABLED: True, W.KEY_INCOMMUTER_CLASSES_ENABLED: True,
    W.KEY_CORDON_ENABLED: True, W.KEY_KEEP_WORK_TIME_CLASS: True, W.KEY_WORK_TIME_CLASS_CONTROL: "on",
    W.KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED: True, W.KEY_INCOMMUTER_NIGHT_DAYS_ENABLED: True,
}


class _ConfigureContext:
    def __init__(self, config):
        self._config, self.stages, self.keys = config, [], {}

    def stage(self, name, alias=None, **kwargs):
        self.stages.append(name)

    def config(self, key, *args, **kwargs):
        value = self._config.get(key, args[0] if args else None)
        self.keys[key] = value
        return value


class _ExecuteContext:
    """synpp ExecuteContext stand-in: ``config`` takes the key alone, as real synpp does."""

    def __init__(self, stages, config, paths):
        self._stages, self._config, self._paths = stages, config, paths
        self.stages_read = set()

    def stage(self, name):
        self.stages_read.add(name)
        return self._stages[name]

    def config(self, key):
        return self._config[key]

    def path(self, name=None):
        return self._paths[name]


def _build(tmp_path, switches=None, *, drop=(), incommuters=None):
    """Write the stage inputs under ``tmp_path`` and return (configure context, execute context, output dir);
    ``incommuters`` replaces the frames of ``_incommuters()``."""
    config = {"output_path": str(tmp_path / "out"), "data_path": DATA_PATH, "sampling_rate": 1.0,
              W.KEY_SUBDIR: W.DEFAULT_SUBDIR, W.KEY_MID_DIR: str(tmp_path / "mid"), **SWITCHES_ON,
              **(switches or {})}
    _write_wege(config[W.KEY_MID_DIR])
    configure = _ConfigureContext(config)
    W.configure(configure)
    config = {**configure.keys, **config}
    built = _built_trips()
    day = _day_trips(built) if (config[W.KEY_COMMUTE_DAY_STATE_ENABLED] or config[W.KEY_DAY_ABSENCE_ENABLED]
                                or config[W.KEY_MORNING_RETURN_ENABLED]) else built
    paths = {None: str(tmp_path / "own")}
    for name in (W.DAY_TRIPS_STAGE, W.EXCHANGE_STAGE, W.INCOMMUTERS_STAGE):
        paths[name] = str(tmp_path / name)
        os.makedirs(paths[name], exist_ok=True)
    os.makedirs(paths[None], exist_ok=True)
    if config[W.KEY_MORNING_RETURN_ENABLED] and "outcomes" not in drop:
        pd.DataFrame({"person_id": [17, 18, 19], "outcome": [night_return.MOVED, night_return.NO_DEPARTURE_FITS,
                                                             night_return.WITHOUT_PLACE]}).to_csv(
            os.path.join(paths[W.DAY_TRIPS_STAGE], night_return.OUTCOME_FILE_NAME), index=False)
    if config[W.KEY_EXCHANGE_ENABLED]:
        _by_site().to_csv(os.path.join(paths[W.EXCHANGE_STAGE], exchange_stage.BY_SITE_NAME), index=False)
        if config[W.KEY_SITE_FLOORS_ENABLED] and "floors" not in drop:
            _site_floors().to_csv(os.path.join(paths[W.EXCHANGE_STAGE], exchange_stage.SITE_FLOORS_NAME),
                                  index=False)
    incommuter_report = {"gate_time": {}}
    if "shift_classes" not in drop:
        incommuter_report["shift_classes"] = SHIFT_REPORT
    with open(os.path.join(paths[W.INCOMMUTERS_STAGE], W.INCOMMUTER_REPORT_FILE), "w", encoding="utf-8") as handle:
        json.dump(incommuter_report, handle)
    stages = {
        W.ENRICHED_STAGE: _persons(), W.SAMPLED_STAGE: _sampled(), W.TRIPS_STAGE: built, W.DAY_TRIPS_STAGE: day,
        W.HOME_ZONES_STAGE: pd.DataFrame({"household_id": [100 + pid for pid in PERSONS],
                                          "departement_id": [value[0] for value in PERSONS.values()]}),
        W.WORKPLACES_STAGE: (_work(), pd.DataFrame({"person_id": []})), W.PLACES_STAGE: _places(),
        W.STATE_STAGE: {"states": pd.DataFrame({"person_id": [8, 9, 1], "commute_day_state": ["home", "absent",
                                                                                               "at_workplace"],
                                                "donor_id": ["d1", None, None]})},
        W.ABSENCE_STAGE: {"absence": pd.DataFrame({"person_id": list(PERSONS), "day_absence_state": [
            "absent_individual" if pid == 10 else "present" for pid in PERSONS]})},
        W.INCOMMUTERS_STAGE: _incommuters() if incommuters is None else incommuters,
    }
    return configure, _ExecuteContext(stages, config, paths), os.path.join(config["output_path"], W.DEFAULT_SUBDIR)


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """One stage run with every switch on, shared by the tests that read its outputs."""
    tmp_path = tmp_path_factory.mktemp("wtc")
    _, context, out_dir = _build(tmp_path)
    W.execute(context)
    read = {name: pd.read_csv(os.path.join(out_dir, name), comment="#", dtype={"home_ars5": str, "ars5": str,
                                                                              "district": str, "town": str,
                                                                              "id": str})
            for name in ("class_by_step.csv", "retention.csv", "by_home.csv", "by_destination.csv", "places.csv",
                         "diaries.csv", "night_days.csv", "from_outside.csv", "acceptance.csv")}
    read["summary"] = open(os.path.join(out_dir, "summary.md"), encoding="utf-8").read()
    read["places_text"] = open(os.path.join(out_dir, "places.csv"), encoding="utf-8").read()
    with open(os.path.join(context.path(), W.REPORT_NAME), encoding="utf-8") as handle:
        read["report"] = json.load(handle)
    return read


def _person(frame, pid):
    return frame.set_index("person_id").loc[pid]


# --------------------------------------------------------------------------- class per person and step

def test_the_class_as_counted_and_the_class_on_the_reporting_day_are_both_written(run):
    # The population carries no work_time_class column (it is seed-only): the class as counted is derived from the
    # MiD legs of the diary each person executes. Every counted class of the fixture equals PERSONS[...][1].
    assert "work_time_class" not in _persons().columns
    steps = run["class_by_step.csv"]
    assert len(steps) == len(PERSONS)
    assert steps.set_index("person_id")[W.COLUMN_COUNTED].to_dict() == {pid: value[1] for pid, value in PERSONS.items()}
    first = _person(steps, 1)
    assert (first[W.COLUMN_COUNTED], first[W.COLUMN_BEFORE], first[W.COLUMN_BUILT], first[W.COLUMN_DAY]) == (
        "early", "early", "early", "early")
    sixth = _person(steps, 6)
    assert (sixth[W.COLUMN_COUNTED], sixth[W.COLUMN_BEFORE], sixth[W.COLUMN_BUILT]) == ("early", "early", "other")
    night = _person(steps, 17)
    assert night[W.COLUMN_DAY] == "evening" and bool(night["morning_reporting_day"])
    assert bool(_person(steps, 30)["in_control_universe"]) is False


def test_a_missing_day_names_its_reason(run):
    steps = run["class_by_step.csv"]
    assert _person(steps, 8)[W.COLUMN_DAY] == W.HOME_OFFICE_DAY
    assert _person(steps, 9)[W.COLUMN_DAY] == W.COMMUTE_DAY_ABSENCE
    assert _person(steps, 10)[W.COLUMN_DAY] == W.GENERAL_ABSENCE
    without = _person(steps, 20)
    assert (without[W.COLUMN_BEFORE], without[W.COLUMN_BUILT], without[W.COLUMN_DAY]) == (W.NO_TRIPS,) * 3
    assert steps[W.COLUMN_DAY].notna().all()


def test_absent_persons_leave_the_model_denominator(run):
    home = run["by_home.csv"]
    braunschweig = home[home["ars5"] == "03101"].set_index("work_time_class")
    # Persons 1-7 and 11 have a work-purpose trip on the reporting day; 8 (home office), 9 (commute-day absence)
    # and 10 (general absence) are outside numerator and denominator; 12 (leisure) and 30 (pupil) have no work trip.
    assert int(braunschweig.loc["late", "n_base_reporting_day"]) == 8
    assert int(braunschweig.loc["late", "n_class_reporting_day"]) == 0
    assert braunschweig.loc["early", "share_reporting_day"] == pytest.approx(5 / 8)
    assert int(braunschweig.loc["late", "n_day_gone_" + W.HOME_OFFICE_DAY]) == 1
    assert int(braunschweig.loc["late", "n_day_gone_" + W.COMMUTE_DAY_ABSENCE]) == 1
    # PopulationSim level: all 12 persons aged 14+ of the district (1-12), both late persons counted.
    assert int(braunschweig.loc["late", "n_universe_popsim"]) == 12
    assert braunschweig.loc["late", "share_popsim"] == pytest.approx(2 / 12)
    late = run["retention.csv"].set_index(["work_time_class", "step"]).loc[("late", "reporting_day")]
    # 8 and 9 left the day: the four other late persons all keep the class, so nothing is charged as a loss.
    assert int(late["n_counted_base"]) == 4 and late["share_kept_from_start"] == pytest.approx(1.0)
    assert (int(late["n_day_removed_" + W.HOME_OFFICE_DAY]), int(late["n_day_removed_" + W.COMMUTE_DAY_ABSENCE]),
            int(late["n_day_removed_" + W.GENERAL_ABSENCE])) == (1, 1, 0)
    # The region row is SrV's region, the surveyed districts: the Wolfsburg residents 23-29 are not in its base
    # (03101: 1-7 and 11; 03102: 13-19, 21, 22), and it has no target.
    region = home[home["ars5"] == W.REGION_CODE].set_index("work_time_class")
    assert int(region.loc["early", "n_base_reporting_day"]) == 17
    assert pd.isna(region.loc["early", "file_target_share"])
    # No control fit on the file-level target: the solve rescales it (judged by evaluate_work_time_class_runs.py).
    assert "meets_target" not in home.columns
    assert home.loc[(home["ars5"] == "03101") & (home["work_time_class"] == "early"), "file_target_share"].iloc[0] > 0
    assert "surveyed" in region.loc["early", "model_universe"]


def test_a_loss_is_charged_to_the_step_that_caused_it(run):
    # Merged with test_retention_names_the_step_that_changed_the_class (one contract: the retention table).
    early = run["retention.csv"].set_index(["work_time_class", "step"]).loc["early"]
    # Counted early: 1-6 and 23-25. Person 5 is lost in the trip build, person 6 in the first-departure model,
    # person 7 is gained there; the reporting day changes no early day.
    assert early.loc["trip_build", "share_kept_through_step"] == pytest.approx(8 / 9)
    assert early.loc["first_departure_model", "share_kept_through_step"] == pytest.approx(7 / 8)
    assert int(early.loc["first_departure_model", "n_gained"]) == 1
    assert early.loc["first_departure_model", "share_kept_from_start"] == pytest.approx(7 / 9)
    assert early.loc["reporting_day", "share_kept_through_step"] == pytest.approx(1.0)
    assert early.loc["reporting_day", "share_kept_from_start"] == pytest.approx(7 / 9)


# --------------------------------------------------------------------------- destination, places, diaries

def test_destination_comparison_keeps_only_residents_of_the_surveyed_districts(run):
    destination = run["by_destination.csv"].set_index(["group", "work_time_class"])
    assert set(destination.index.get_level_values("group")) == {"wolfsburg", "salzgitter", "braunschweig",
                                                                 "other_zgb"}
    # The Wolfsburg residents 23-25 work in Wolfsburg but are not surveyed: the group holds nobody.
    assert int(destination.loc[("wolfsburg", "early"), "n_base_model"]) == 0
    salzgitter = destination.loc[("salzgitter", "early")]
    # At work at their own workplace in Salzgitter: 1-4, 13-18, 21, 22 (8 and 9 have no day).
    assert int(salzgitter["n_base_model"]) == 12 and salzgitter["share_model"] == pytest.approx(4 / 12)
    assert salzgitter["share_srv"] > 0 and salzgitter["ci95_low_srv"] <= salzgitter["share_srv"]
    # The exchange counts per town group stand in their own columns, with their own base, never as a share.
    assert int(salzgitter["exchange_persons_after"]) == 4
    assert "persons of the class with a place" in salzgitter["exchange_base"]
    # Person 19 goes to an external workplace: no place, outside the region; both written to the stage report.
    fallbacks = run["report"]["fallbacks"]
    assert (fallbacks["workplace_without_place"]["count"], fallbacks["destination_outside_region"]["count"]) == (1, 1)
    assert fallbacks["own_workplace_trip_without_workplace"]["count"] == 0


def _site_row(places, site, cls):
    rows = places[(places["grouping"] == "site") & (places["site_id"] == site) & (places["work_time_class"] == cls)]
    assert len(rows) == 1, (site, cls)
    return rows.iloc[0]


def test_a_small_place_is_listed_but_not_judged(run):
    site = _site_row(run["places.csv"], "vw_sz", "early")
    # 10 residents at work at the site, the town's early share 4/12: 3.3 expected early persons, below 5.
    assert site["expected_persons_class"] == pytest.approx(10 * 4 / 12)
    assert not bool(site["judged"])
    acceptance = run["acceptance.csv"]
    assert acceptance[(acceptance["point"] == "6") & acceptance["scope"].str.contains("vw_sz")].empty


def test_persons_at_work_and_persons_assigned_are_counted_apart(run):
    site = _site_row(run["places.csv"], "vw_sz", "late")
    assert int(site["n_residents_assigned"]) == 12      # 1-4, 8, 9, 13-18
    assert int(site["n_residents_at_work"]) == 10       # without 8 (home office) and 9 (absent)
    assert int(site["n_residents_at_work_class"]) == 4  # 13-16
    assert int(site["n_incommuters_at_work"]) == 2 and int(site["n_incommuters_at_work_class"]) == 0
    assert int(_site_row(run["places.csv"], "vw_sz", "early")["n_incommuters_at_work_class"]) == 1


def test_a_night_day_of_a_commuter_from_outside_counts_as_evening_without_a_fallback(tmp_path, caplog):
    # 1005 has the night day of a commuter from outside (ADR-0232): its first work activity has no start, its last no
    # end. Read by the in-commuter stage's rule it is an evening day, not an unreadable one; the day agents keep their
    # classes (1001 early, 1002 ordinary at the site).
    _, context, out_dir = _build(tmp_path, incommuters=_incommuters(night=True))
    with caplog.at_level("INFO"):
        W.execute(context)
    places = pd.read_csv(os.path.join(out_dir, "places.csv"), comment="#", dtype={"town": str, "id": str})
    counts = {cls: (int(_site_row(places, "vw_sz", cls)["n_incommuters_at_work"]),
                    int(_site_row(places, "vw_sz", cls)["n_incommuters_at_work_class"]))
              for cls in ("evening", "late", "early")}
    assert counts == {"evening": (3, 1), "late": (3, 0), "early": (3, 1)}
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "readable work stay" in r.getMessage()]
    frame, fallbacks = W.incommuters_at_work(_incommuters(night=True), _places())
    assert dict(zip(frame["person_id"], frame["work_time_class"])) == {
        1001: "early", 1002: "other", 1003: "other", 1004: "other", 1005: "evening"}
    assert fallbacks["unreadable_work_stay"]["count"] == 0


def test_a_floor_site_shows_floor_and_shortfall_beside_the_persons_at_work(run):
    early = _site_row(run["places.csv"], "vw_sz", "early")
    assert early["floor_share"] == pytest.approx(0.126) and int(early["floor_persons"]) == 2
    assert int(early["floor_shortfall"]) == 0 and int(early["n_residents_at_work_class"]) == 4
    evening = _site_row(run["places.csv"], "vw_sz", "evening")
    assert int(evening["floor_shortfall"]) == 1 and evening["floor_binding"] == "class_persons"
    # A floor site without anybody at work is still listed, with its floor.
    hospital = _site_row(run["places.csv"], "hospital_x", "early")
    assert int(hospital["n_residents_at_work"]) == 0 and int(hospital["floor_persons"]) == 3
    assert "ASSUMPTION" in run["places_text"].splitlines()[0]
    diaries = run["diaries.csv"]
    at_site = diaries[(diaries["grouping"] == "floor_site") & (diaries["id"] == "vw_sz")
                      & (diaries["work_time_class"] == "early")].iloc[0]
    assert (int(at_site["n_persons"]), int(at_site["n_diaries"])) == (4, 2)
    assert at_site["n_effective_diaries"] == pytest.approx(2.0)


# --------------------------------------------------------------------------- night days, commuters from outside

def test_night_days_are_split_by_reason(run):
    night = run["night_days.csv"]
    region = night[night["grouping"] == "region"].iloc[0]
    assert int(region["n_evening_days"]) == 3
    assert (int(region["n_" + night_return.MOVED]), int(region["n_" + night_return.NO_DEPARTURE_FITS]),
            int(region["n_" + night_return.WITHOUT_PLACE])) == (1, 1, 1)
    home = night[(night["grouping"] == "home_district") & (night["id"] == "03102")].iloc[0]
    outcomes = sum(int(home["n_" + name]) for name in night_return.OUTCOMES)
    assert outcomes == int(home["n_evening_days"]) == 3


def test_commuters_from_outside_are_compared_with_their_workplaces_resident_mix(run):
    outside = run["from_outside.csv"].set_index(["district", "work_time_class"])
    early = outside.loc[("03102", "early")]
    assert int(early["n_agents"]) == 4 and early["expected_share"] == pytest.approx(0.25)
    assert (int(early["allocated"]), int(early["emitted"]), int(early["final"])) == (1, 1, 1)
    assert early["final_share"] - early["expected_share"] == pytest.approx(0.0)
    assert early["bound"] == pytest.approx(max(0.01, 0.2 * 0.25))
    assert not bool(early["judged"])  # fewer than 200 commuters from outside


# --------------------------------------------------------------------------- switches and missing reports

def test_the_stage_runs_with_every_switch_off(tmp_path):
    off = {key: (False if isinstance(value, bool) else value) for key, value in SWITCHES_ON.items()}
    off[W.KEY_WORK_TIME_CLASS_CONTROL] = "off"
    configure, context, out_dir = _build(tmp_path, off)
    for stage in (W.STATE_STAGE, W.ABSENCE_STAGE, W.EXCHANGE_STAGE, W.INCOMMUTERS_STAGE):
        assert stage not in configure.stages
    W.execute(context)
    night = pd.read_csv(os.path.join(out_dir, "night_days.csv"))
    outside = pd.read_csv(os.path.join(out_dir, "from_outside.csv"))
    assert night.empty and outside.empty
    steps = pd.read_csv(os.path.join(out_dir, "class_by_step.csv"))
    assert _person(steps, 9)[W.COLUMN_DAY] == "late"  # nobody is removed with the day switches off
    summary = open(os.path.join(out_dir, "summary.md"), encoding="utf-8").read()
    assert W.KEY_KEEP_WORK_TIME_CLASS in summary and W.KEY_SITE_FLOORS_ENABLED in summary
    assert W.KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED + ": False" in summary
    assert W.KEY_INCOMMUTER_NIGHT_DAYS_ENABLED + ": False" in summary


@pytest.mark.parametrize("missing, switches, named", [
    ("outcomes", {}, night_return.OUTCOME_FILE_NAME),
    ("floors", {}, exchange_stage.SITE_FLOORS_NAME),
    ("shift_classes", {}, "shift_classes"),
])
def test_a_missing_report_of_a_feature_that_is_on_raises(tmp_path, missing, switches, named):
    _, context, _ = _build(tmp_path, switches, drop=(missing,))
    with pytest.raises((FileNotFoundError, KeyError, ValueError), match=named):
        W.execute(context)


def test_the_pinned_literals_are_their_owners_own():
    # The stage pins these as literals: importing their owners would put the trip build, the assignment and the
    # cordon into its token. A renamed key or file in an owner must fail here, not as a silently empty report.
    from braunschweig.synthesis import incommuters
    from braunschweig.synthesis.commute_day import plan_replacement, trips_day_stage
    from braunschweig.synthesis.shift_days import incommuter_classes
    assert W.INCOMMUTER_REPORT_FILE == incommuters.REPORT_FILE
    assert (W.EXCHANGE_BY_SITE_NAME, W.EXCHANGE_SITE_FLOORS_NAME, W.PLACES_STAGE) == (
        exchange_stage.BY_SITE_NAME, exchange_stage.SITE_FLOORS_NAME, exchange_stage.PLACES_STAGE)
    assert (W.KEY_EXCHANGE_ENABLED, W.KEY_SITE_FLOORS_ENABLED) == (exchange_stage.KEY_ENABLED,
                                                                   exchange_stage.KEY_SITE_FLOORS_ENABLED)
    assert (W.KEY_COMMUTE_DAY_STATE_ENABLED, W.DEFAULT_COMMUTE_DAY_STATE_ENABLED, W.KEY_DAY_ABSENCE_ENABLED,
            W.DEFAULT_DAY_ABSENCE_ENABLED, W.ABSENCE_STAGE) == (
        trips_day_stage.KEY_ENABLED, trips_day_stage.DEFAULT_ENABLED, trips_day_stage.KEY_DAY_ABSENCE_ENABLED,
        trips_day_stage.DEFAULT_DAY_ABSENCE_ENABLED, trips_day_stage.ABSENCE_STAGE)
    assert (W.KEY_INCOMMUTER_CLASSES_ENABLED, W.DEFAULT_INCOMMUTER_CLASSES_ENABLED) == (
        incommuter_classes.KEY_ENABLED, incommuter_classes.DEFAULT_ENABLED)
    assert (W.KEY_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED, W.DEFAULT_INCOMMUTER_SITE_FLOOR_SHARES_ENABLED) == (
        incommuter_classes.KEY_SITE_FLOOR_SHARES_ENABLED, incommuter_classes.DEFAULT_SITE_FLOOR_SHARES_ENABLED)
    assert (W.STATE_ABSENT, W.STATE_HOME, W.STATE_PRESENT_GENERAL) == (
        plan_replacement.STATE_ABSENT, plan_replacement.STATE_HOME, plan_replacement.STATE_PRESENT_GENERAL)
    # The columns and grouping values read from the two exchange reports.
    assert set(W.FLOOR_KEY_COLUMNS + W.FLOOR_COLUMNS) <= set(exchange_stage.SITE_FLOOR_COLUMNS)
    floor_source, by_site_source = (inspect.getsource(exchange_stage._site_floor_table),
                                    inspect.getsource(exchange_stage._by_site))
    assert '"grouping": "%s"' % W.FLOOR_GROUPING_SITE in floor_source
    assert '"grouping": "%s"' % W.FLOOR_GROUPING_TOWN in floor_source
    assert '("%s", ["town", "place_type"]' % W.BY_SITE_GROUPING_TOWN_PLACE_TYPE in by_site_source
    assert all('"%s"' % column in by_site_source for column in W.BY_SITE_COLUMNS)
    # The cordon switch with the in-commuter stage's own default.
    recorded = {}

    class _Recorder:
        def config(self, key, *args, **kwargs):
            if args:  # the declaration with its default; a later one-argument read must not overwrite it
                recorded[key] = args[0]
            return recorded.get(key)

        def stage(self, *args, **kwargs):
            pass

    incommuters.configure(_Recorder())
    assert recorded[W.KEY_CORDON_ENABLED] is W.DEFAULT_CORDON_ENABLED
    # The stages read by module path are stage modules.
    for name in (W.DAY_TRIPS_STAGE, W.STATE_STAGE, W.EXCHANGE_STAGE, W.INCOMMUTERS_STAGE, W.PLACES_STAGE,
                 W.ABSENCE_STAGE):
        module = importlib.import_module(name)
        assert callable(getattr(module, "execute", None)), name


def test_a_day_without_trips_keeps_the_class_other():
    # 10 persons counted other, 3 of them without trip rows: a day without trips IS class other, so nothing is lost;
    # the three are still counted apart.
    steps = pd.DataFrame({"person_id": range(10), "in_control_universe": True, "home_ars5": "03101",
                          W.COLUMN_COUNTED: "other", W.COLUMN_BEFORE: ["other"] * 7 + [W.NO_TRIPS] * 3,
                          W.COLUMN_BUILT: ["other"] * 7 + [W.NO_TRIPS] * 3,
                          W.COLUMN_DAY: ["other"] * 7 + [W.NO_TRIPS] * 3})
    table = W.retention(steps).set_index(["work_time_class", "step"])
    for step in ("trip_build", "first_departure_model", "reporting_day"):
        assert table.loc[("other", step), "share_kept_from_start"] == pytest.approx(1.0)
        assert table.loc[("other", step), "share_kept_through_step"] == pytest.approx(1.0)
    assert int(table.loc[("other", "trip_build"), "n_lost_no_trips"]) == 3


def test_the_json_reports_are_strict(tmp_path):
    # A share of an empty base is NaN; written as null, never as a bare NaN a strict reader rejects.
    path = W.write_json_report(str(tmp_path / "report.json"), {"empty": W.log_fallback("nothing", 0, 0)})
    with open(path, encoding="utf-8") as handle:
        parsed = json.loads(handle.read(), parse_constant=lambda name: pytest.fail("bare %s in the JSON" % name))
    assert parsed["empty"]["share"] is None


def test_persons_without_trip_rows_are_a_loss_of_the_trip_build():
    # 100 persons counted early; 15 have no row in either trip table. They are no removed day: a loss of the trip
    # build, so retention after the first-departure model is 0.85 and acceptance point 5 fails.
    steps = pd.DataFrame({"person_id": range(100), "in_control_universe": True, "home_ars5": "03101",
                          W.COLUMN_COUNTED: "early",
                          W.COLUMN_BEFORE: ["early"] * 85 + [W.NO_TRIPS] * 15,
                          W.COLUMN_BUILT: ["early"] * 85 + [W.NO_TRIPS] * 15,
                          W.COLUMN_DAY: ["early"] * 85 + [W.NO_TRIPS] * 15})
    table = W.retention(steps).set_index(["work_time_class", "step"])
    assert table.loc[("early", "first_departure_model"), "share_kept_from_start"] == pytest.approx(0.85)
    assert int(table.loc[("early", "trip_build"), "n_lost_no_trips"]) == 15
    acceptance = W.evaluate_acceptance(retention=table.reset_index(), places=pd.DataFrame(),
                                       night_days=pd.DataFrame(), from_outside=pd.DataFrame(),
                                       by_destination=pd.DataFrame(), class_by_step=pd.DataFrame())
    assert _point(acceptance, "5", "early")["passed"] is False
    # Points 6 to 8 still write a row each, not assessable.
    for point in ("6", "7", "8"):
        row = _point(acceptance, point)
        assert row["passed"] is None and row["note"].startswith(W.NOT_ASSESSABLE)


def test_a_plan_source_mismatch_with_the_wege_warns(caplog):
    # Nine of ten executed diaries have no MiD Wege row (their keys match no Wege key): each becomes 'other', and the
    # rate must warn, not pass silently. The fixture run (one of eight diaries without a row) stays below the bound.
    wege = pd.DataFrame([{"H_ID": 101, "P_ID": 1, "W_ID": index, "W_ZWECK": purpose, "W_SZS": dep_h, "W_SZM": dep_m,
                          "W_AZS": arr_h, "W_AZM": arr_m, "W_RBW": 0, "W_SO1": 1, "HP_ALTER": 40, "W_FOLGETAG": 0,
                          "wegmin_imp1": 30}
                         for index, (purpose, dep_h, dep_m, arr_h, arr_m) in enumerate(WEGE["early"], start=1)])
    persons = pd.DataFrame({"person_id": range(10), "H_ID": range(10), "P_ID": 1,
                            "source_H_ID": [101] + [900 + i for i in range(9)], "source_P_ID": 1})
    with caplog.at_level("WARNING", logger=W.LOGGER.name):
        classes, counts = W.counted_classes(persons, wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True,
                                            time_imputation_mode=None, mid_day_placement=None)
    assert counts["diaries_without_wege_row"]["count"] == 9 and counts["diaries_without_wege_row"]["above_warn_share"]
    assert any("without a MiD Wege row" in record.getMessage() for record in caplog.records
               if record.levelname == "WARNING")
    assert classes.tolist() == ["early"] + ["other"] * 9


def test_the_fixture_join_stays_below_the_wege_warning(run):
    entry = run["report"]["fallbacks"]["diaries_without_wege_row"]
    assert (entry["count"], entry["total"], entry["above_warn_share"]) == (1, 8, False)


def _place_people(rows):
    """Residents at work: (town, place_type, site_id, n persons, n early)."""
    records, pid = [], 0
    for town, place_type, site, n, n_early in rows:
        for index in range(n):
            records.append({"person_id": pid, "work_time_class": "early" if index < n_early else "other",
                            "location_id": "%s/%s/%s" % (town, place_type, site), "has_place": True,
                            "place_type": place_type, "is_shift_place": place_type != "other", "town": town,
                            "site_id": site})
            pid += 1
    at_work = pd.DataFrame(records)
    return at_work, at_work.drop(columns="work_time_class")


@pytest.mark.parametrize("town_ordinary_early, site_ordinary_early, passed", [(12, 8, True), (36, 20, False)])
def test_places_are_judged_against_their_comparison(town_ordinary_early, site_ordinary_early, passed):
    # Town T1: production 120 at work, 36 early (if 36 + 12 early: town share 0.2, 24 expected >= 20); ordinary 120.
    # Site S in town T2 has both kinds: 40 at shift buildings (16 early) against its own 40 ordinary ones (8 or 20
    # early: 8 or 20 expected at their rate, >= 5); T2 has 40 more ordinary persons (4 early), which the site row is
    # NOT compared with.
    at_work, assigned = _place_people([
        ("T1", "production", "", 120, 36 if passed else 24), ("T1", "other", "", 120, town_ordinary_early),
        ("T2", "production", "S", 40, 16), ("T2", "other", "S", 40, site_ordinary_early), ("T2", "other", "", 40, 4)])
    places = W.place_table(at_work, assigned)
    early = places[places["work_time_class"] == "early"]
    town = early[(early["grouping"] == "town_place_type") & (early["town"] == "T1")
                 & (early["place_type"] == "production")].iloc[0]
    assert bool(town["judged"]) and town["expected_persons_class"] >= W.MIN_EXPECTED_PERSONS_PLACE
    shift = early[early["grouping"] == "site_shift_buildings"].iloc[0]
    assert bool(shift["judged"]) and shift["comparison"] == W.COMPARE_SITE_ORDINARY
    assert shift["background_share_class"] == pytest.approx(site_ordinary_early / 40)
    assert shift["expected_persons_class"] == pytest.approx(site_ordinary_early)  # 40 at the comparison's rate
    whole = early[(early["grouping"] == "site") & (early["site_id"] == "S")].iloc[0]
    assert not bool(whole["judged"])
    acceptance = W.evaluate_acceptance(retention=pd.DataFrame(), places=places, night_days=pd.DataFrame(),
                                       from_outside=pd.DataFrame(), by_destination=pd.DataFrame(),
                                       class_by_step=pd.DataFrame())
    assert _point(acceptance, "6", "town:T1/production:early")["passed"] is passed
    assert _point(acceptance, "6", "site_shift_buildings:S:early")["passed"] is passed


# --------------------------------------------------------------------------- acceptance

def _retention_rows(share):
    return pd.DataFrame([{"work_time_class": cls, "step": "first_departure_model", "share_kept_from_start": share,
                          "n_counted": 100} for cls in ("early", "late", "evening")])


def _night(moved, unplaced):
    return pd.DataFrame([{"grouping": "region", "id": "region", "n_evening_days": moved + unplaced,
                          "n_moved": moved, "n_no_departure_fits": unplaced, "n_without_place": 0,
                          "n_open_by_overnight_rule": 0, "n_returned_after_midnight": 0}])


def _outside(final_share):
    return W.from_outside({"by_district_and_class": [
        {"district": "03103", "class": "late", "expected": 50.0, "allocated": 50, "emitted": 50,
         "final": int(round(1000 * final_share))},
        {"district": "03103", "class": "early", "expected": 50.0, "allocated": 50, "emitted": 50, "final": 50},
        {"district": "03103", "class": "other", "expected": 900.0, "allocated": 900, "emitted": 900,
         "final": 1000 - 50 - int(round(1000 * final_share))}]})


def _point(table, point, scope_part=""):
    rows = table[(table["point"] == point) & table["scope"].astype(str).str.contains(scope_part, regex=False)]
    assert len(rows) >= 1, (point, scope_part, table)
    return rows.iloc[0]


@pytest.mark.parametrize("retention_share, night_moved, late_share, passed", [
    (0.89, 89, 0.065, False),
    (0.91, 91, 0.059, True),
])
def test_acceptance_rows_follow_the_pre_registered_bounds(retention_share, night_moved, late_share, passed):
    table = W.evaluate_acceptance(
        retention=_retention_rows(retention_share), places=pd.DataFrame(), night_days=_night(night_moved,
                                                                                              100 - night_moved),
        from_outside=_outside(late_share), by_destination=pd.DataFrame(), class_by_step=pd.DataFrame())
    assert bool(_point(table, "5", "early")["passed"]) is passed
    assert bool(_point(table, "7")["passed"]) is passed
    late = _point(table, "8", "late")
    assert late["bound"] == pytest.approx(0.01)
    assert bool(late["passed"]) is passed
    assert set(W.ACCEPTANCE_COLUMNS) <= set(table.columns)


def test_a_class_changed_by_the_time_model_fails_the_zero_bound(run):
    row = _point(run["acceptance.csv"], W.POINT_TIME_MODEL)
    # Person 6 (early -> other) and person 7 (other -> early).
    assert (row["value"], row["bound"], bool(row["passed"])) == (2, 0, False)
    destination = run["acceptance.csv"][run["acceptance.csv"]["point"] == W.POINT_CROSS_CHECK]
    assert set(destination["scope"].str.split(":").str[0]) == {"wolfsburg", "salzgitter", "braunschweig",
                                                               "other_zgb"}
    judged = destination[destination["passed"].notna()]
    assert set(judged["scope"].str.split(":").str[0]) == {"salzgitter"}
    # Wolfsburg is judged but holds no model resident of the surveyed districts: not assessable, never failed.
    wolfsburg = destination[destination["scope"].str.startswith("wolfsburg")]
    assert wolfsburg["passed"].isna().all() and wolfsburg["note"].str.startswith(W.NOT_ASSESSABLE).all()
