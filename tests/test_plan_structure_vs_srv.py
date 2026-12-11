"""Model side of the SrV 2023 plan-structure comparison (issue #369, Task 10).

Covers the pure helpers of ``braunschweig.analysis.plan_structure`` (harmonisation to the
SrV comparison schema, the long comparison table, the synthetic-closure rates) and the
``braunschweig.analysis.synthesis.plan_structure_vs_srv`` synpp stage.

The stage test uses the real COMMITTED reference table
(``eqasim-data/data/braunschweig/srv/srv2023_plan_structure_reference.csv``) rather than a
stub, so a schema drift between the committed file and the comparison code fails here and
not only on the run server; only the VG250 access (``spatial.assign_geographies``) is
monkeypatched, because a unit test must not depend on the gitignored VG250 archive.
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis import plan_structure as P
from braunschweig.analysis.synthesis import plan_structure_vs_srv as S
from braunschweig.calibration import srv_plan_structure as SRV
from braunschweig.synthesis.day_absence.absence import STATE_ABSENT_INDIVIDUAL, STATE_PRESENT

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(REPO_ROOT, "eqasim-data", "data")


# --------------------------------------------------------------------------- fixtures

def _model_persons():
    """Four synthetic persons: two in Braunschweig (03101), one in Salzgitter (03102) and
    one in Wolfsburg (03103), which SrV does not survey (model-only segment)."""
    return pd.DataFrame({
        "person_id": [1, 2, 3, 4],
        "household_id": [10, 20, 10, 30],
        "age": [40, 30, 10, 70],
        "sex": ["male", "female", "male", "female"],
        "employed": [True, False, False, False],
        "employment_status": ["employed", "unemployed", "student", "retired"],
    })


def _model_trips():
    """Six trips: three closed home->X->home days plus one person without any trip.

    Person 4 (Wolfsburg) is immobile -- the case the plan-structure fix is about (a donor
    without a diary leaves an empty plan). Person 1's return leg carries the synthetic
    home-closure flag.
    """
    rows = [
        # person_id, trip_index, departure_time, arrival_time, preceding, following, closure
        (1, 0, 8 * 3600.0, 8.5 * 3600.0, "home", "work", False),
        (1, 1, 17 * 3600.0, 17.5 * 3600.0, "work", "home", True),
        (2, 0, 9 * 3600.0, 9.25 * 3600.0, "home", "shop", False),
        (2, 1, 10 * 3600.0, 10.25 * 3600.0, "shop", "home", False),
        (3, 0, 7.5 * 3600.0, 8 * 3600.0, "home", "education", False),
        (3, 1, 13 * 3600.0, 13.5 * 3600.0, "education", "home", False),
    ]
    return pd.DataFrame(rows, columns=[
        "person_id", "trip_index", "departure_time", "arrival_time",
        "preceding_purpose", "following_purpose", "is_synthetic_closure"])


def _model_homes():
    """``assign_geographies`` output shape: one row per household_id carrying ars5."""
    return pd.DataFrame({"household_id": [10, 20, 30],
                         "ars5": ["03101", "03102", "03103"]})


def _model_homes_mostly_unmatched():
    """``assign_geographies`` output for a broken VG250 join: only one household resolves."""
    return pd.DataFrame({"household_id": [10, 20, 30],
                         "ars5": ["03101", None, None]})


def _absence_frame(absent_ids=()):
    """Absence-stage-shaped frame (issue #370): one row per person_id in ``_model_persons()``.

    Only the two columns :func:`braunschweig.synthesis.day_absence.absence.absent_person_ids`
    reads are needed here.
    """
    person_ids = _model_persons()["person_id"]
    state = [STATE_ABSENT_INDIVIDUAL if pid in absent_ids else STATE_PRESENT
            for pid in person_ids]
    return pd.DataFrame({"person_id": person_ids, "day_absence_state": state})


def _reference_two_rows(universe=SRV.UNIVERSE_AT_HOME_ZERO):
    """Minimal reference frame in the committed long format."""
    return pd.DataFrame({
        "universe": [universe, universe],
        "segment": ["all", "all"],
        "metric": ["mobility_rate", "trips_per_person"],
        "value": [0.8, 3.0],
        "n_unweighted": [100, 100],
    })


# --------------------------------------------------------------------------- harmonise_model

def test_harmonise_model_yields_the_srv_comparison_schema():
    persons, trips = P.harmonise_model(_model_persons(), _model_trips(), _model_homes())

    assert list(persons.columns) == SRV.HARMONISED_PERSON_COLUMNS
    assert list(trips.columns) == SRV.HARMONISED_TRIP_COLUMNS

    # Every synthetic person exists and starts the day at home -- the at_home_zero universe.
    assert (persons["weight"] == 1.0).all()
    assert (trips["weight"] == 1.0).all()
    assert not persons["away_from_home"].any()
    assert persons["reported_at_home"].all()

    by_pid = persons.set_index("pid")
    assert by_pid.loc[1, "kreis"] == "03101"
    assert by_pid.loc[4, "kreis"] == "03103"
    assert by_pid.loc[1, "group"] == "employed"
    assert by_pid.loc[3, "group"] == "school_age_6_17_not_employed"
    assert by_pid.loc[4, "group"] == "senior_65plus_not_employed"
    assert by_pid.loc[1, "age_band"] == "25-44"
    # The immobile person keeps a row with zero trips (never dropped).
    assert by_pid.loc[4, "n_trips"] == 0
    assert by_pid.loc[1, "n_trips"] == 2

    # Trip purposes come from following_purpose, origins from preceding_purpose; the
    # eqasim seconds become the SrV-side minutes.
    first = trips.iloc[0]
    assert first["pid"] == 1 and first["seq"] == 0
    assert first["purpose"] == "work" and first["prev_purpose"] == "home"
    assert first["dep_min"] == pytest.approx(480.0)
    assert first["arr_min"] == pytest.approx(510.0)


def test_harmonise_model_output_passes_through_the_srv_metric_code():
    """The harmonised frames must be accepted by the SrV metric functions unchanged."""
    persons, trips = P.harmonise_model(_model_persons(), _model_trips(), _model_homes())
    per = SRV.person_level(persons, trips)
    metrics = SRV.segment_metrics(per, trips, "all")

    assert metrics["n_persons_unweighted"] == 4
    assert metrics["mobility_rate"] == pytest.approx(0.75)      # 3 of 4 persons move
    assert metrics["trips_per_person"] == pytest.approx(1.5)    # 6 trips / 4 persons
    assert metrics["share_mobile_last_to_home"] == pytest.approx(1.0)
    assert metrics["purpose_share_home"] == pytest.approx(0.5)


def test_harmonise_model_maps_an_unmapped_purpose_to_unknown(caplog):
    trips = _model_trips()
    trips.loc[0, "following_purpose"] = "business"
    with caplog.at_level("WARNING"):
        _, harmonised = P.harmonise_model(_model_persons(), trips, _model_homes())
    assert harmonised.iloc[0]["purpose"] == SRV.UNKNOWN_PURPOSE
    assert any("business" in record.getMessage() for record in caplog.records)


def test_harmonise_model_keeps_a_person_without_a_home_kreis_and_logs_the_rate(caplog):
    """An unresolvable home Kreis leaves the person in the model frame with kreis = NaN.

    The person must NOT be dropped here (that would shrink the model side invisibly); the
    stage is what excludes it from the head-to-head universe, after guarding the rate.
    """
    with caplog.at_level("INFO"):
        persons, _ = P.harmonise_model(_model_persons(), _model_trips(),
                                       _model_homes_mostly_unmatched())
    assert len(persons) == 4
    by_pid = persons.set_index("pid")
    assert by_pid.loc[1, "kreis"] == "03101"
    assert pd.isna(by_pid.loc[2, "kreis"]) and pd.isna(by_pid.loc[4, "kreis"])
    messages = " ".join(record.getMessage() for record in caplog.records)
    # Households 20 and 30 do not resolve, so persons 2 and 4 have no Kreis.
    assert "resolved for 2/4 persons" in messages and "unresolved 2" in messages


def test_harmonise_model_raises_on_a_trip_without_a_person():
    trips = _model_trips()
    trips.loc[0, "person_id"] = 99
    with pytest.raises(ValueError, match="99"):
        P.harmonise_model(_model_persons(), trips, _model_homes())


def test_harmonise_model_marks_absent_persons_away_from_home():
    """issue #370: a person id in ``absent_person_ids`` is away_from_home / not reported_at_home.

    The default (``absent_person_ids=None``) must keep every person at home, reproducing the
    pre-#370 at_home_zero-only behaviour asserted by
    ``test_harmonise_model_yields_the_srv_comparison_schema``.
    """
    persons, _ = P.harmonise_model(_model_persons(), _model_trips(), _model_homes(),
                                   absent_person_ids={2})
    by_pid = persons.set_index("pid")
    assert bool(by_pid.loc[2, "away_from_home"]) is True
    assert bool(by_pid.loc[2, "reported_at_home"]) is False
    assert not by_pid.loc[[1, 3, 4], "away_from_home"].any()
    assert by_pid.loc[[1, 3, 4], "reported_at_home"].all()


# --------------------------------------------------------------------------- compare

def test_compare_scales_share_metrics_to_percentage_points_and_keeps_counts_plain():
    model_long = pd.DataFrame({
        "segment": ["all", "all", "all"],
        "metric": ["mobility_rate", "trips_per_person", "n_persons_unweighted"],
        "value": [1.0, 2.0, 3.0],
        "n_unweighted": [3, 3, 3],
    })
    comparison = P.compare(model_long, _reference_two_rows())

    assert list(comparison.columns) == P.COMPARISON_COLUMNS
    mobility = comparison[comparison["metric"] == "mobility_rate"].iloc[0]
    assert mobility["model"] == pytest.approx(1.0)
    assert mobility["srv"] == pytest.approx(0.8)
    assert mobility["delta_pp"] == pytest.approx(20.0)          # share -> percentage points
    assert mobility["n_srv"] == 100
    rate = comparison[comparison["metric"] == "trips_per_person"].iloc[0]
    assert rate["delta_pp"] == pytest.approx(-1.0)              # plain difference
    # The unit of every row is stated in the table: a count difference under the name delta_pp
    # was read as percentage points (postmortem prod100_cold_20261205).
    assert dict(zip(comparison["metric"], comparison["delta_unit"])) == {
        "mobility_rate": "pp", "trips_per_person": "abs", "n_persons_unweighted": "count"}


def test_compare_keeps_model_only_and_reference_only_rows_without_a_delta():
    model_long = pd.DataFrame({
        "segment": ["all", "kreis_03103"],
        "metric": ["mobility_rate", "mobility_rate"],
        "value": [1.0, 0.5],
        "n_unweighted": [3, 1],
    })
    reference = pd.concat([_reference_two_rows()], ignore_index=True)
    comparison = P.compare(model_long, reference)

    wolfsburg = comparison[comparison["segment"] == "kreis_03103"].iloc[0]
    assert wolfsburg["model"] == pytest.approx(0.5)
    assert np.isnan(wolfsburg["srv"]) and np.isnan(wolfsburg["delta_pp"])
    reference_only = comparison[comparison["metric"] == "trips_per_person"].iloc[0]
    assert np.isnan(reference_only["model"]) and np.isnan(reference_only["delta_pp"])


def test_compare_raises_when_the_reference_mixes_universes():
    model_long = pd.DataFrame({"segment": ["all"], "metric": ["mobility_rate"],
                               "value": [1.0], "n_unweighted": [3]})
    mixed = pd.concat([_reference_two_rows(SRV.UNIVERSE_AT_HOME_ZERO),
                       _reference_two_rows(SRV.UNIVERSE_AT_HOME_ONLY)], ignore_index=True)
    with pytest.raises(ValueError, match="universe"):
        P.compare(model_long, mixed)


# --------------------------------------------------------------------------- closure

def test_closure_metrics_counts_the_flagged_row():
    metrics = P.closure_metrics(_model_trips())

    assert metrics["closure_column_present"] is True
    assert metrics["n_trips"] == 6 and metrics["n_trips_synthetic_closure"] == 1
    assert metrics["share_trips_synthetic_closure"] == pytest.approx(1.0 / 6.0)
    # Persons WITH a trip are the denominator (same convention as trips_stage).
    assert metrics["n_persons"] == 3 and metrics["n_persons_closed"] == 1
    assert metrics["share_persons_closed"] == pytest.approx(1.0 / 3.0)
    # Three home trips, one of them synthesised.
    assert metrics["n_home_trips"] == 3
    assert metrics["share_home_trips_synthetic"] == pytest.approx(1.0 / 3.0)


def test_closure_metrics_reports_zero_and_flags_an_absent_column(caplog):
    trips = _model_trips().drop(columns=["is_synthetic_closure"])
    with caplog.at_level("WARNING"):
        metrics = P.closure_metrics(trips)
    assert metrics["closure_column_present"] is False
    assert metrics["share_trips_synthetic_closure"] == 0.0
    assert metrics["share_persons_closed"] == 0.0
    assert metrics["share_home_trips_synthetic"] == 0.0
    assert any("is_synthetic_closure" in record.getMessage() for record in caplog.records)


def test_closure_metrics_report_open_end_persons():
    trips = _model_trips()
    # Person 3 now keeps the day open: the last trip ends at "shop", not at home.
    trips.loc[trips["person_id"] == 3, "following_purpose"] = ["work", "shop"]
    metrics = P.closure_metrics(trips)

    # Mobile persons = persons with at least one trip (person 4 is immobile).
    assert metrics["n_persons_open_end"] == 1
    assert metrics["share_persons_open_end"] == pytest.approx(1.0 / 3.0)


def test_closure_metrics_open_end_uses_the_last_trip_by_trip_index_not_row_order():
    # Person 3: trip 0 ends at home, trip 1 ends at shop. The rows are shuffled so the
    # file-order last row is trip 0 (home); only a sort by trip_index finds the open end.
    trips = _model_trips()
    person3 = trips[trips["person_id"] == 3].copy()
    person3.loc[person3["trip_index"] == 0, "following_purpose"] = "home"
    person3.loc[person3["trip_index"] == 1, "following_purpose"] = "shop"
    shuffled = pd.concat([trips[trips["person_id"] != 3], person3.iloc[::-1]])
    metrics = P.closure_metrics(shuffled)

    assert metrics["n_persons_open_end"] == 1


def test_closure_metrics_open_end_requires_trip_index():
    trips = _model_trips().drop(columns=["trip_index"])
    with pytest.raises(KeyError, match="trip_index"):
        P.closure_metrics(trips)


def test_closure_metrics_open_end_raises_on_a_missing_last_following_purpose():
    trips = _model_trips()
    trips.loc[(trips["person_id"] == 3) & (trips["trip_index"] == 1),
              "following_purpose"] = None
    with pytest.raises(ValueError, match="1 person"):
        P.closure_metrics(trips)


# --------------------------------------------------------------------------- accepted deviations


def test_accepted_deviations_reports_the_three_closed_plan_consequences():
    comparison = pd.DataFrame({
        "segment": ["all"] * 3,
        "metric": ["share_mobile_last_to_home", "share_mobile_first_from_home",
                   "share_trips_1"],
        "model": [1.0, 1.0, 0.0],
        "srv": [0.9776, 0.9781, 0.0058],
        "delta_pp": [2.24, 2.19, -0.58],
        "n_srv": [18223] * 3,
    })
    deviations = P.accepted_deviations(comparison, open_ends_kept=False, night_shift_open_ends=False)

    assert list(deviations.columns) == P.ACCEPTED_DEVIATION_COLUMNS
    assert set(deviations["deviation"]) == {"open_end_days", "open_start_days",
                                            "single_trip_days"}
    open_end = deviations[deviations["deviation"] == "open_end_days"].iloc[0]
    assert open_end["model"] == pytest.approx(0.0)
    assert open_end["srv"] == pytest.approx(1.0 - 0.9776)
    assert open_end["note"] == P.ACCEPTED_DEVIATION_NOTE_CLOSED


@pytest.mark.parametrize("open_ends_kept", [False, True])
@pytest.mark.parametrize("night_shift_open_ends", [False, True])
def test_accepted_deviation_note_names_the_issue_not_an_adr_id_and_follows_the_open_ends(open_ends_kept,
                                                                                         night_shift_open_ends):
    """The ADR id lives ONLY in the stage record's ``decisions:`` list (one fact, one file); an
    inlined id (or a placeholder such as "ADR E") would be a second, always-wrong home for it.
    The note claims each source of open day ends only when the model view has it."""
    note = P.accepted_deviation_note(open_ends_kept, night_shift_open_ends=night_shift_open_ends)
    assert "ADR E" not in note and "ADR-0" not in note
    assert "issue #367" in note
    assert ("issue #694" in note) is open_ends_kept
    assert ("overnight" in note) is open_ends_kept
    assert ("issue #709" in note) is night_shift_open_ends
    assert ("night shift" in note) is night_shift_open_ends


def test_closure_metrics_tell_a_moved_night_day_from_a_retained_overnight_diary():
    """Person 7's day was moved by the real night-return rule (its synthetic return is now the first trip and the
    day ends at the own workplace); person 8 keeps an overnight diary open (no synthetic leg at all); person 9 is an
    ordinary closed day. The moved leg keeps the closure flag but closes no day end."""
    from braunschweig.synthesis.shift_days import night_return
    assert P.MORNING_RETURN_COLUMN == night_return.MORNING_RETURN_COLUMN
    night = pd.DataFrame({
        "person_id": [7] * 4, "trip_index": [0, 1, 2, 3],
        "departure_time": [36000.0, 39600.0, 76200.0, 81600.0], "arrival_time": [36600.0, 40200.0, 78000.0, 83400.0],
        "preceding_purpose": ["home", "shop", "home", "work"], "following_purpose": ["shop", "home", "work", "home"],
        "to_own_workplace": [False, False, True, False], "is_synthetic_closure": [False, False, False, True],
        "followed_by_dropped_leg": [False] * 4,
        "time_imputed": [False] * 4})
    night["is_first_trip"], night["is_last_trip"] = night.trip_index.eq(0), night.trip_index.eq(3)
    reference = pd.DataFrame({"bin_start_min": [360, 375], "bin_end_min": [375, 390], "share": [0.5, 0.5]})
    night, outcomes = night_return.place_closures_in_the_morning(night, pd.Index([7]), reference,
                                                                 min_home_stay_s=300.0, random_seed=1)
    assert outcomes.set_index("person_id")["outcome"].to_dict() == {7: "moved"}
    overnight = pd.DataFrame({
        "person_id": [8, 8], "trip_index": [0, 1], "departure_time": [8 * 3600.0, 22 * 3600.0],
        "arrival_time": [9 * 3600.0, 23 * 3600.0], "preceding_purpose": ["home", "work"],
        "following_purpose": ["work", "other"], "is_synthetic_closure": [False, False], "is_morning_return": [False] * 2})
    closed = pd.DataFrame({
        "person_id": [9, 9], "trip_index": [0, 1], "departure_time": [8 * 3600.0, 17 * 3600.0],
        "arrival_time": [9 * 3600.0, 18 * 3600.0], "preceding_purpose": ["home", "work"],
        "following_purpose": ["work", "home"], "is_synthetic_closure": [False, True], "is_morning_return": [False] * 2})
    trips = pd.concat([night, overnight, closed], ignore_index=True)

    metrics = P.closure_metrics(trips)
    assert (metrics["n_persons"], metrics["n_trips"]) == (3, 8)
    # Only person 9's closure is an end-of-day closure; person 7's moved leg is counted apart.
    assert (metrics["n_trips_synthetic_closure"], metrics["n_persons_closed"], metrics["n_home_trips_synthetic"]) \
        == (1, 1, 1)
    assert (metrics["n_trips_morning_return"], metrics["n_persons_morning_return"]) == (1, 1)
    assert metrics["share_trips_morning_return"] == pytest.approx(1.0 / 8.0)
    # Two open day ends, one from each source.
    assert metrics["n_persons_open_end"] == 2
    assert (metrics["n_persons_open_end_night_shift_day"], metrics["n_persons_open_end_overnight_diary"]) == (1, 1)
    assert metrics["share_persons_open_end_overnight_diary"] == pytest.approx(1.0 / 3.0)
    # The flags the comparison stage derives the deviation note from.
    only_night = P.closure_metrics(pd.concat([night, closed], ignore_index=True))
    assert (only_night["n_persons_open_end_night_shift_day"], only_night["n_persons_open_end_overnight_diary"]) \
        == (1, 0)


def test_closure_metrics_refuse_a_synthetic_leg_without_its_morning_flag():
    trips = _model_trips()
    trips["is_morning_return"] = pd.Series([False, None, False, False, False, False], dtype=object)
    with pytest.raises(ValueError, match="is_morning_return"):
        P.closure_metrics(trips)
    # A missing flag on a non-synthetic row is irrelevant (rows a later stage adds without the column).
    trips["is_morning_return"] = pd.Series([None, False, None, None, None, None], dtype=object)
    assert P.closure_metrics(trips)["n_trips_synthetic_closure"] == 1


# --------------------------------------------------------------------------- stage

class _ConfigureRecorder:
    """synpp ConfigurationContext stand-in: records declared stages and config defaults.

    ``config`` optionally carries a configured-value override per key (issue #370, Task 6): real
    synpp's ``ConfigurationContext.config(key, default)`` returns the CONFIGURED value when one
    is set, not the default, and ``plan_structure_vs_srv.configure`` branches its stage
    declarations on ``KEY_TRIPS_VIEW`` / ``KEY_DAY_ABSENCE_ENABLED`` -- a recorder that always
    returned the default could never exercise that branch.
    """

    def __init__(self, config=None):
        self.stages = []
        self.config_keys = {}
        self.volatile = set()
        self._config = dict(config) if config else {}

    def stage(self, name, alias=None, **kwargs):
        self.stages.append(name)

    def config(self, key, *args, **kwargs):
        # *args/**kwargs, not a fixed (key, default) pair: synpp also accepts
        # volatile=True for an operational option that must stay out of a stage's hash
        # (ADR-0126). A narrower signature raises TypeError from INSIDE the stage under
        # test the moment any declaration here gains a keyword, and that failure reads as
        # a stage defect rather than as a stale test double -- the shape
        # tests/test_chainsolvers_parallel.py::_RecordingContext already uses.
        default = args[0] if args else None
        value = self._config.get(key, default)
        self.config_keys[key] = value
        if kwargs.get("volatile"):
            self.volatile.add(key)
        return value


class _FakeContext:
    """synpp ExecuteContext stand-in (pattern of tests/test_completed_donor_stage.py).

    ``config`` deliberately takes the key ALONE: passing a default in ``execute`` is a
    runtime error in real synpp (tests/test_execute_context_config_contract.py), so the
    stand-in must not tolerate it either.
    """

    def __init__(self, stages, config, cache_path):
        self._stages = stages
        self._config = config
        self._cache_path = str(cache_path)
        self.info = {}

    def stage(self, name, alias=None):
        return self._stages[name]

    def config(self, key):
        return self._config[key]

    def path(self):
        return self._cache_path

    def set_info(self, key, value):
        self.info[key] = value


def _stage_context(tmp_path, data_path=DATA_PATH, subdir="analysis/plan_structure_vs_srv",
                   universe=SRV.UNIVERSE_AT_HOME_ZERO, absent_ids=()):
    """A stub execute() context, keyed by the LOCAL alias names ``configure`` declares.

    ``"trips"`` (not ``"synthesis.population.trips"``): ``configure`` aliases the reporting-day
    view to ``trips`` (issue #370, Task 6), and the real ``ExecuteContext.stage()`` resolves by
    that alias, not the underlying stage name. The absence-stage stub defaults to nobody absent,
    so a test that does not care about day-absence keeps the pre-#370 at_home_zero-only numbers.
    """
    return _FakeContext(
        stages={
            "synthesis.population.enriched": _model_persons(),
            "trips": _model_trips(),
            "synthesis.population.spatial.home.locations": _model_homes().assign(
                geometry=[None, None, None]),
            S.ABSENCE_STAGE: {"absence": _absence_frame(absent_ids)},
        },
        config={
            "output_path": str(tmp_path),
            "data_path": str(data_path),
            "sampling_rate": 1.0,
            S.KEY_SUBDIR: subdir,
            S.KEY_UNIVERSE: universe,
            S.KEY_MAX_UNMATCHED_HOME_SHARE: S.DEFAULT_MAX_UNMATCHED_HOME_SHARE,
            S.KEY_TRIPS_VIEW: S.DEFAULT_TRIPS_VIEW,
            S.KEY_DAY_ABSENCE_ENABLED: True,
            S.KEY_PORTAL_ENABLED: False,
        },
        cache_path=tmp_path / "cache",
    )


def test_validate_hashes_the_metric_helpers_and_the_spatial_module(tmp_path, monkeypatch):
    """The cache token must cover every module that shapes the comparison.

    synpp hashes only the stage module's own source; ``plan_structure`` and
    ``srv_plan_structure`` define the harmonisation and every metric,
    ``srv_distance_targets`` supplies the committed SrV reference bands and the Kreis set,
    ``provenance`` writes the provenance record the output is judged from, and
    ``braunschweig.analysis.spatial.assign_geographies`` decides every person's home Kreis and
    therefore the whole head-to-head universe.
    ``day_absence`` decides which persons the FINAL reporting-day view drops.

    ``srv_distance_targets`` and ``provenance`` joined the token in the #327 helper-hash
    re-audit, which found them imported at module level and unhashed.
    """
    from braunschweig import provenance
    from braunschweig.analysis import plan_structure, spatial
    from braunschweig.calibration import srv_distance_targets, srv_plan_structure
    from braunschweig.synthesis.day_absence import absence as day_absence
    from braunschweig.synthesis.portal_trips import config_keys as portal_config_keys

    assert set(S._HELPER_MODULES) == {
        plan_structure, srv_plan_structure, srv_distance_targets, provenance, day_absence, portal_config_keys}
    # spatial is this stage's own function-level import; the names after it are the rest of
    # its import closure, gated in tests/test_audit_synpp_helper_hash.py.
    assert S._DEFERRED_HELPER_MODULE_NAMES[0] == "braunschweig.analysis.spatial"

    # The VG250 archive part of the token is covered by tests/test_vg250_cache_tokens.py; point it at a
    # placeholder so this test does not depend on the gitignored archive of the checkout.
    archive = tmp_path / "vg250.zip"
    archive.write_bytes(b"placeholder")
    monkeypatch.setattr(spatial, "VG250_ZIP", archive)
    token = S.validate(None)
    assert token["format"] == 2
    assert token == S.validate(None)                       # deterministic
    # The token really depends on the deferred module's source, not only on the direct helpers:
    # it holds one digest per module of both tuples.
    import importlib
    deferred = [importlib.import_module(name) for name in S._DEFERRED_HELPER_MODULE_NAMES]
    assert deferred[0] is spatial
    assert set(token["modules"]) == {module.__name__ for module in (*S._HELPER_MODULES, *deferred)}


def test_configure_declares_every_stage_and_config_key_execute_reads():
    """Default parameters: the FINAL reporting-day view, with the day-absence stage attached.

    The portal layer is switched OFF here: with it on, the final view reads the pre-portal trips
    (tests/test_srv_comparisons_portal_view.py).
    """
    recorder = _ConfigureRecorder(config={S.KEY_PORTAL_ENABLED: False})
    S.configure(recorder)

    assert "synthesis.population.enriched" in recorder.stages
    assert "synthesis.population.trips.final" in recorder.stages
    assert "synthesis.population.trips" not in recorder.stages
    assert S.ABSENCE_STAGE in recorder.stages
    assert "synthesis.population.spatial.home.locations" in recorder.stages
    assert recorder.config_keys[S.KEY_SUBDIR] == S.DEFAULT_SUBDIR
    assert recorder.config_keys[S.KEY_UNIVERSE] == S.DEFAULT_UNIVERSE
    assert (recorder.config_keys[S.KEY_MAX_UNMATCHED_HOME_SHARE]
            == S.DEFAULT_MAX_UNMATCHED_HOME_SHARE)
    assert recorder.config_keys[S.KEY_TRIPS_VIEW] == S.DEFAULT_TRIPS_VIEW
    assert recorder.config_keys[S.KEY_DAY_ABSENCE_ENABLED] is True
    for key in ("output_path", "data_path", "sampling_rate"):
        assert key in recorder.config_keys


def test_configure_declares_the_final_view_by_default_and_the_pre_assignment_view_on_request():
    """issue #370, Task 6: ``plan_structure_trips_view`` picks the trips stage AND its alias."""
    rec = _ConfigureRecorder(config={S.KEY_PORTAL_ENABLED: False})
    S.configure(rec)
    assert "synthesis.population.trips.final" in rec.stages
    assert "synthesis.population.trips" not in rec.stages

    rec2 = _ConfigureRecorder(config={S.KEY_TRIPS_VIEW: "pre_assignment"})
    S.configure(rec2)
    assert "synthesis.population.trips" in rec2.stages
    assert "synthesis.population.trips.final" not in rec2.stages


def test_configure_declares_the_absence_stage_only_for_the_final_view_with_the_flag_on():
    """The absence stage is read only when BOTH the reporting-day view AND the flag are on.

    The pre-assignment view never carries the general-absence removal (Task 4's
    ``trips_day_stage`` already applies it before the ``.final`` alias is resolved), and
    ``day_absence_enabled=False`` must not pull the absence stage into the DAG for a run that
    never reads it.
    """
    rec_default = _ConfigureRecorder(config={S.KEY_PORTAL_ENABLED: False})
    S.configure(rec_default)
    assert S.ABSENCE_STAGE in rec_default.stages

    rec_pre_assignment = _ConfigureRecorder(config={S.KEY_TRIPS_VIEW: "pre_assignment"})
    S.configure(rec_pre_assignment)
    assert S.ABSENCE_STAGE not in rec_pre_assignment.stages

    rec_disabled = _ConfigureRecorder(config={S.KEY_DAY_ABSENCE_ENABLED: False})
    S.configure(rec_disabled)
    assert S.ABSENCE_STAGE not in rec_disabled.stages


def test_configure_raises_on_an_unknown_trips_view():
    rec = _ConfigureRecorder(config={S.KEY_TRIPS_VIEW: "no_such_view"})
    with pytest.raises(ValueError, match="no_such_view"):
        S.configure(rec)


def test_execute_writes_the_comparison_against_the_committed_reference(tmp_path, monkeypatch):
    from braunschweig.analysis import spatial

    reference_path = os.path.join(DATA_PATH, "braunschweig", "srv",
                                  SRV.PLAN_STRUCTURE_TABLE)
    assert os.path.exists(reference_path), \
        "the committed SrV plan-structure reference must be present for this test to mean anything"
    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())

    result = S.execute(_stage_context(tmp_path))

    out_dir = tmp_path / "analysis" / "plan_structure_vs_srv"
    for name in ("comparison.csv", "headline.csv", "by_kreis.csv", "closure.csv",
                 "accepted_deviations.csv", "summary.md", "provenance.json"):
        assert (out_dir / name).exists(), name

    comparison = pd.read_csv(out_dir / "comparison.csv")
    assert list(comparison.columns) == P.COMPARISON_COLUMNS
    headline = pd.read_csv(out_dir / "headline.csv")
    assert set(headline["segment"]) == {"all"}

    # Head-to-head universe: only the three persons living in the seven SrV Kreise.
    mobility = headline[headline["metric"] == "mobility_rate"].iloc[0]
    assert mobility["model"] == pytest.approx(1.0)
    assert mobility["srv"] == pytest.approx(0.843720, abs=1e-6)
    assert mobility["delta_pp"] == pytest.approx((1.0 - 0.843720) * 100.0, abs=1e-4)
    assert mobility["n_srv"] == 18223

    # Wolfsburg is not surveyed by SrV: model-only row, never a substituted zero.
    by_kreis = pd.read_csv(out_dir / "by_kreis.csv")
    wolfsburg = by_kreis[(by_kreis["segment"] == "kreis_03103")
                         & (by_kreis["metric"] == "mobility_rate")].iloc[0]
    assert wolfsburg["model"] == pytest.approx(0.0)      # the single Wolfsburg person is immobile
    assert np.isnan(wolfsburg["srv"]) and np.isnan(wolfsburg["delta_pp"])
    assert wolfsburg["delta_unit"] == "pp"               # the model-only rows state their unit too
    assert "kreis_03101" in set(by_kreis["segment"])

    closure = pd.read_csv(out_dir / "closure.csv")
    share = dict(zip(closure["metric"], closure["value"]))
    assert share["share_trips_synthetic_closure"] == pytest.approx(1.0 / 6.0)

    deviations = pd.read_csv(out_dir / "accepted_deviations.csv")
    assert set(deviations["deviation"]) == {"open_end_days", "open_start_days",
                                            "single_trip_days"}

    provenance = json.loads((out_dir / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["parameters"]["srv_universe"] == SRV.UNIVERSE_AT_HOME_ZERO
    assert provenance["inputs"]["reference_path"] == reference_path
    assert provenance["model"]["kreise_model_only"] == ["03103"]
    assert provenance["model"]["n_persons_in_scope"] == 3
    # issue #370, Task 6: nobody is absent in the default stub, so the reporting-day view
    # metadata is recorded but the away-from-home count is zero.
    assert provenance["parameters"]["trips_view"] == S.DEFAULT_TRIPS_VIEW
    assert provenance["parameters"]["day_absence_enabled"] is True
    assert provenance["model"]["n_persons_away_from_home"] == 0
    assert provenance["model"]["n_persons_excluded_away"] == 0
    summary = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert S.DEFAULT_TRIPS_VIEW in summary
    # No delta is printed without its unit: per row in the headline table (it mixes shares with
    # rates and hours), in the column head of the per-Kreis tables (one metric each). A bare
    # "delta" column let a plain difference read as percentage points.
    headline_section = summary.split("## Headline")[1].split("## Accepted deviations")[0]
    table = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in headline_section.splitlines() if line.startswith("|")]
    unit_column = table[0].index("delta_unit")
    units = {cells[0]: cells[unit_column] for cells in table[2:]}
    assert units["mobility_rate"] == "pp" and units["trips_per_person"] == "abs"
    kreis_section = summary.split("## By home Kreis")[1]
    assert "| segment | model | srv | delta (pp) | n_srv |" in kreis_section.split(
        "### trips_per_person")[0]
    assert "| segment | model | srv | delta (abs) | n_srv |" in kreis_section.split(
        "### trips_per_person")[1].split("###")[0]

    assert set(result) == {"comparison", "headline", "by_kreis", "closure",
                           "accepted_deviations"}


def test_execute_raises_when_the_committed_reference_is_missing(tmp_path):
    missing_data_path = tmp_path / "no_data"
    missing_data_path.mkdir()
    expected = os.path.join(str(missing_data_path), "braunschweig", "srv",
                            SRV.PLAN_STRUCTURE_TABLE)
    with pytest.raises(FileNotFoundError, match=SRV.PLAN_STRUCTURE_TABLE):
        S.execute(_stage_context(tmp_path, data_path=missing_data_path))
    assert not os.path.exists(expected)


def test_execute_raises_when_too_many_homes_have_no_kreis(tmp_path, monkeypatch):
    """A broken VG250 / household join must abort, not produce a well-formed report of NaNs."""
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes_mostly_unmatched())
    with pytest.raises(ValueError,
                       match=S.KEY_MAX_UNMATCHED_HOME_SHARE):
        S.execute(_stage_context(tmp_path))
    assert not (tmp_path / "analysis").exists(),         "the stage must abort before writing any report file"


def test_execute_excludes_a_person_without_a_home_kreis_from_the_head_to_head_universe(
        tmp_path, monkeypatch):
    """One unresolvable home stays under the guard threshold but leaves the 'all' segment.

    With the threshold raised for this test the run completes, and the excluded person must be
    visible in provenance.json (counted, not silently absorbed): the head-to-head 'all'
    segment covers 2 of the 4 persons -- the Wolfsburg one is out of scope and the
    Kreis-less one is unmatched.
    """
    from braunschweig.analysis import spatial

    monkeypatch.setattr(
        spatial, "assign_geographies",
        lambda homes, kreise=None: pd.DataFrame({"household_id": [10, 20, 30],
                                                 "ars5": ["03101", None, "03103"]}))
    context = _stage_context(tmp_path)
    context._config[S.KEY_MAX_UNMATCHED_HOME_SHARE] = 0.5
    S.execute(context)

    out_dir = tmp_path / "analysis" / "plan_structure_vs_srv"
    provenance = json.loads((out_dir / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["model"]["n_persons_total"] == 4
    assert provenance["model"]["n_persons_in_scope"] == 2      # persons 1 and 3, both in 03101
    assert provenance["model"]["n_persons_no_kreis"] == 1      # person 2, household 20
    assert provenance["model"]["share_persons_no_kreis"] == pytest.approx(0.25)
    assert provenance["model"]["n_persons_out_of_scope"] == 1  # person 4, Wolfsburg
    assert provenance["parameters"]["max_unmatched_home_share"] == 0.5

    headline = pd.read_csv(out_dir / "headline.csv")
    n_persons = headline[headline["metric"] == "n_persons_unweighted"].iloc[0]
    assert n_persons["model"] == 2


def test_execute_raises_on_an_unknown_universe(tmp_path):
    context = _stage_context(tmp_path)
    context._config[S.KEY_UNIVERSE] = "no_such_universe"
    with pytest.raises(ValueError, match="no_such_universe"):
        S.execute(context)


# --------------------------------------------------------------------------- day absence (#370)

def test_execute_excludes_absent_persons_from_the_model_side_under_at_home_only(
        tmp_path, monkeypatch):
    """universe=at_home_only removes away-from-home persons before SRV.person_level.

    Person 2 (Salzgitter, 03102, SrV-surveyed) is marked away by the absence-stage stub. Under
    ``at_home_only`` they must be dropped from the model side entirely -- never counted as a
    zero-trip present person -- and the exclusion must be visible in provenance.json (CLAUDE.md
    fallback transparency: an excluded population must be counted, not silently absorbed).
    Persons 1 and 3 (both 03101) remain the in-scope 'all' segment; person 4 (Wolfsburg) stays
    out of scope regardless of the absence draw.
    """
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())
    context = _stage_context(tmp_path, universe=SRV.UNIVERSE_AT_HOME_ONLY, absent_ids={2})
    S.execute(context)

    out_dir = tmp_path / "analysis" / "plan_structure_vs_srv"
    provenance = json.loads((out_dir / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["parameters"]["srv_universe"] == SRV.UNIVERSE_AT_HOME_ONLY
    assert provenance["model"]["n_persons_away_from_home"] == 1
    assert provenance["model"]["n_persons_excluded_away"] == 1
    assert provenance["model"]["n_persons_total"] == 3          # 4 minus the excluded person
    assert provenance["model"]["n_persons_in_scope"] == 2       # persons 1 and 3, both 03101
    assert provenance["model"]["n_persons_out_of_scope"] == 1   # person 4, Wolfsburg

    headline = pd.read_csv(out_dir / "headline.csv")
    n_persons = headline[headline["metric"] == "n_persons_unweighted"].iloc[0]
    assert n_persons["model"] == 2


def test_execute_counts_the_absent_person_as_zero_trip_under_at_home_zero(tmp_path, monkeypatch):
    """Deferred minor (final-review fix wave): universe=at_home_zero (the default) WITH a
    non-empty absence draw.

    Unlike ``at_home_only`` (the sibling test above), ``at_home_zero`` never EXCLUDES an
    away-from-home person -- they stay in the head-to-head universe and are counted as a
    ZERO-TRIP person, exactly as the module docstring's "Comparison universe" section states.
    ``harmonise_model`` itself never removes a trip row (only ``trips_day_stage`` does, upstream,
    in production); this fixture mirrors the reporting-day view directly by giving person 2 --
    the one marked absent -- zero trips, so the test exercises the ACTUAL zero-trip contribution
    to ``mobility_rate``, not merely the ``away_from_home`` flag.
    """
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())
    trips_without_person_2 = _model_trips()
    trips_without_person_2 = trips_without_person_2[
        trips_without_person_2["person_id"] != 2].reset_index(drop=True)
    context = _stage_context(tmp_path, absent_ids={2})
    context._stages["trips"] = trips_without_person_2

    S.execute(context)

    out_dir = tmp_path / "analysis" / "plan_structure_vs_srv"
    provenance = json.loads((out_dir / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["parameters"]["srv_universe"] == SRV.UNIVERSE_AT_HOME_ZERO
    assert provenance["model"]["n_persons_away_from_home"] == 1
    assert provenance["model"]["n_persons_excluded_away"] == 0
    assert provenance["model"]["n_persons_in_scope"] == 3   # person 2 stays IN the universe

    headline = pd.read_csv(out_dir / "headline.csv")
    mobility = headline[headline["metric"] == "mobility_rate"].iloc[0]
    # Persons 1 and 3 are mobile (2 trips each); person 2 is now the zero-trip absent person.
    assert mobility["model"] == pytest.approx(2.0 / 3.0)


def test_warns_when_at_home_zero_is_compared_without_the_absence_model(tmp_path, monkeypatch,
                                                                        caplog):
    """at_home_zero + day_absence_enabled=False: the model has no away-from-home state at all,
    while the reference universe counts an away person as a zero-trip person -- a WARNING must
    flag this universe mismatch (CLAUDE.md fallback transparency: never silently compare two
    different definitions of the reporting day)."""
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())
    context = _stage_context(tmp_path, universe=SRV.UNIVERSE_AT_HOME_ZERO)
    context._config[S.KEY_DAY_ABSENCE_ENABLED] = False
    with caplog.at_level("WARNING"):
        S.execute(context)
    assert any("universe" in record.getMessage() for record in caplog.records
              if record.levelname == "WARNING")


def test_does_not_warn_when_at_home_zero_is_compared_with_the_absence_model_on(
        tmp_path, monkeypatch, caplog):
    """The same universe pairing with the absence model ON must not raise the mismatch warning."""
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())
    context = _stage_context(tmp_path, universe=SRV.UNIVERSE_AT_HOME_ZERO)
    with caplog.at_level("WARNING"):
        S.execute(context)
    assert not any("universe" in record.getMessage() for record in caplog.records
                  if record.levelname == "WARNING")


def test_warns_on_at_home_zero_with_the_pre_assignment_view_even_with_the_flag_on(
        tmp_path, monkeypatch, caplog):
    """The pre_assignment view never carries the absence draw, regardless of the flag value.

    ``day_absence_enabled`` staying at its True default must not silence the universe-mismatch
    warning when the view itself never applies the draw (the flag alone does not mean the model
    side actually has away-from-home information).
    """
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())
    context = _stage_context(tmp_path, universe=SRV.UNIVERSE_AT_HOME_ZERO)
    context._config[S.KEY_TRIPS_VIEW] = "pre_assignment"
    with caplog.at_level("WARNING"):
        S.execute(context)
    assert any("universe" in record.getMessage() for record in caplog.records
              if record.levelname == "WARNING")


def test_summary_points_at_the_unbiased_fifteen_minute_comparison(tmp_path, monkeypatch):
    """issue #123: the dep_hour_share_* rows are biased at the hour boundary.

    They compare DE-ROUNDED model times with AS-REPORTED SrV times at hour resolution, so the
    survey's rounding spike sits exactly on a bucket edge. The summary must say so and name the
    stage that measures the same thing without that bias, otherwise a reader has no way to know
    the hour-level rows are not the best available comparison.
    """
    from braunschweig.analysis import spatial

    monkeypatch.setattr(spatial, "assign_geographies",
                        lambda homes, kreise=None: _model_homes())
    S.execute(_stage_context(tmp_path))
    summary = (tmp_path / "analysis" / "plan_structure_vs_srv"
              / "summary.md").read_text(encoding="utf-8")

    assert "hour boundary" in summary
    assert "analysis/departure_time_vs_srv/" in summary
    assert "dep_hour_share_*" in summary


def test_configure_recorder_accepts_synpps_volatile_keyword():
    """The recorder must tolerate ``config(key, default, volatile=True)``.

    synpp accepts ``volatile=True`` for an operational option that must stay OUT of a
    stage's hash (ADR-0126). A recorder with a fixed ``(key, default)`` signature raises
    ``TypeError`` from inside the stage's own ``configure()`` the moment any declaration
    gains that keyword, and the failure then reads as a stage defect rather than as a
    stale test double -- which is exactly how it presented when ADR-0126 landed
    (PR #416) and again on the next merge (PR #422). This pins the recorder's contract
    directly, so the drift cannot return silently even while THIS stage declares no
    volatile option yet.
    """
    recorder = _ConfigureRecorder()

    assert recorder.config("plain_key", "fallback") == "fallback"
    assert recorder.config("operational_key", 4, volatile=True) == 4

    assert recorder.config_keys["plain_key"] == "fallback"
    assert recorder.config_keys["operational_key"] == 4
    assert recorder.volatile == {"operational_key"}
