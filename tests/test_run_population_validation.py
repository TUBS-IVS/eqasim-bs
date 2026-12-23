import json
import logging

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon

from braunschweig.analysis.population_validation import run_population_validation as R
from braunschweig.analysis.population_validation import controls as C
from braunschweig.analysis.population_validation.population_source import PopulationFrames


def test_parser_requires_exactly_one_source():
    with pytest.raises(SystemExit):
        R._parse_args(["--prefix", "p_"])  # neither source
    with pytest.raises(SystemExit):
        R._parse_args(["--run-output-dir", "a", "--sim-cache", "b"])  # both


def test_parser_escort_passive_education_flag_defaults_off():
    # Issue #256: the flag threading the trip-coherence W1/W12 escort
    # references onto the active-only pinned split must default to False
    # (byte-identical behaviour) and be settable via --escort-passive-education.
    off = R._parse_args(["--run-output-dir", "a"])
    assert off.escort_passive_education is False
    on = R._parse_args(["--run-output-dir", "a", "--escort-passive-education"])
    assert on.escort_passive_education is True


def test_deviation_wide_frame_pivots_delta_pp():
    long = pd.DataFrame({
        "control": ["cars_per_hh"], "category": ["0"], "geography": ["kreis"],
        "geo_id": ["03101"], "delta_pp": [2.5],
    })
    wide = R._deviation_wide(long, geography="kreis", id_name="ars5")
    assert "cars_per_hh__0_delta_pp" in wide.columns
    assert wide.loc[0, "ars5"] == "03101"


def test_interpretation_sections_split_good_and_bad():
    quality = pd.DataFrame({
        "control": ["good_one", "bad_one"], "family": ["mid_person", "mid_household"],
        "grade": ["very good", "needs improvement"], "mean_abs_delta_pp": [0.2, 7.0],
        "srmse": [0.01, 0.3], "cause_hint": ["", "structural offset"],
    })
    md = R._interpretation_markdown(quality)
    assert "good_one" in md and "bad_one" in md
    assert "structural offset" in md


# ---------------------------------------------------------------------------
# _attach_home_geometry_to_vehicles
# ---------------------------------------------------------------------------

def _home_geom():
    return gpd.GeoDataFrame(
        {"household_id": [10], "ars5": ["03101"], "commune_id": ["03101000"]},
        geometry=[Point(605000, 5790000)], crs="EPSG:25832")


def test_attach_vehicle_geometry_via_owner_id():
    vehicles = pd.DataFrame({"vehicle_id": ["v1"], "owner_id": [1], "brand": ["VW"]})
    persons = pd.DataFrame({"person_id": [1], "household_id": [10]})
    out = R._attach_home_geometry_to_vehicles(vehicles, persons, _home_geom())
    assert out is not None
    assert out["ars5"].iloc[0] == "03101"
    assert out["geometry"].notna().all()


def test_attach_vehicle_geometry_via_household_id():
    vehicles = pd.DataFrame({"vehicle_id": ["v1"], "household_id": [10], "brand": ["VW"]})
    persons = pd.DataFrame({"person_id": [1], "household_id": [10]})
    out = R._attach_home_geometry_to_vehicles(vehicles, persons, _home_geom())
    assert out is not None
    assert out["geometry"].notna().all()


def test_attach_vehicle_geometry_no_key_returns_none():
    vehicles = pd.DataFrame({"vehicle_id": ["v1"], "brand": ["VW"]})
    persons = pd.DataFrame({"person_id": [1], "household_id": [10]})
    assert R._attach_home_geometry_to_vehicles(vehicles, persons, _home_geom()) is None


# ---------------------------------------------------------------------------
# End-to-end run() smoke test (monkeypatched: no heavy real spatial / IO)
# ---------------------------------------------------------------------------

def _e2e_frames():
    """A tiny hand-built PopulationFrames covering one kreis/gemeinde point.

    The persons frame carries a categorical control column ``sex`` so a single
    targeted control can exercise the full evaluate -> assess -> chart path.
    """
    persons = pd.DataFrame({
        "person_id": [1, 2, 3, 4],
        "household_id": [10, 10, 20, 20],
        "sex": ["male", "female", "male", "female"],
    })
    households = pd.DataFrame({
        "household_id": [10, 20],
        "household_size": [2, 2],
        "number_of_cars": [1, 0],
    })
    homes = gpd.GeoDataFrame(
        {"household_id": [10, 20]},
        geometry=[Point(605000, 5790000), Point(605100, 5790100)],
        crs="EPSG:25832")
    return PopulationFrames(persons, households, homes, None, "run_output", "x", "e2e_")


def _e2e_kreise():
    return gpd.GeoDataFrame(
        {"ars5": ["03101"], "kreis_name": ["SK Braunschweig"]},
        geometry=[Polygon([(600000, 5785000), (610000, 5785000),
                           (610000, 5795000), (600000, 5795000)])],
        crs="EPSG:25832")


def _e2e_gemeinden():
    return gpd.GeoDataFrame(
        {"commune_id": ["03101000"]},
        geometry=[Polygon([(600000, 5785000), (610000, 5785000),
                           (610000, 5795000), (600000, 5795000)])],
        crs="EPSG:25832")


def _e2e_assign_geographies(homes, kreise=None):
    """Stand-in for spatial.assign_geographies: attach the test kreis/gemeinde
    columns (+ NA RegioStaR) without reading VG250."""
    out = homes.copy()
    out["ars5"] = "03101"
    out["commune_id"] = "03101000"
    out["regiostar7"] = pd.NA
    out["rs7_label"] = pd.NA
    return out


def _e2e_sex_target(data_path):
    return pd.DataFrame({
        "geo_id": ["03101", "03101"],
        "category": ["male", "female"],
        "target_share": [0.5, 0.5],
    })


def _e2e_registry(data_path):
    return [C.categorical_person_control(
        "sex", "census", "kreis", "sex", ("male", "female"), _e2e_sex_target)]


def test_run_end_to_end_smoke(tmp_path, monkeypatch):
    """Exercise the full run() orchestration with all heavy real-data sources
    monkeypatched, and assert every output artefact is written and the report
    JSON is consistent with the fixture."""
    frames = _e2e_frames()

    monkeypatch.setattr(R.spatial, "load_kreise", lambda crs: _e2e_kreise())
    monkeypatch.setattr(R.spatial, "load_gemeinden", lambda crs: _e2e_gemeinden())
    monkeypatch.setattr(R.spatial, "assign_geographies", _e2e_assign_geographies)
    monkeypatch.setattr(R.C, "build_registry", _e2e_registry)
    monkeypatch.setattr(R.PS, "load_population",
                        lambda run_output_dir=None, sim_cache=None, prefix=None: frames)

    out = tmp_path / "analysis_out"
    ns = R._parse_args(["--run-output-dir", str(tmp_path), "--label", "e2e",
                        "--analysis-out", str(out)])
    report = R.run(ns)

    expected = [
        "controls_long.csv", "controls_summary.csv", "quality_summary.csv",
        "validation_chart_stdev.png", "validation_chart_rmse.png",
        "quality_by_control.png", "report.json", "summary.md",
        "population_explorer.gpkg",
    ]
    for name in expected:
        assert (out / name).exists(), f"missing output artefact: {name}"

    parsed = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert parsed["n_persons"] == len(frames.persons)
    assert report["n_persons"] == len(frames.persons)


# ---------------------------------------------------------------------------
# participation fit wiring (issue #334)
# ---------------------------------------------------------------------------
# The SrV participation controls (#224 work/leisure/education, #227 escort) are
# input-only popsim seed columns: they never reach the assembled population, so
# controls.build_registry structurally cannot validate them. participation_fit
# measures them from the realised TRIPS instead -- but it was called by nothing,
# so the controls shipped with no routine fit evidence. These tests pin the
# wiring, which is the whole defect.


def _participation_trips():
    """Person 1 makes an escort round-trip, person 3 a work round-trip;
    persons 2 and 4 are immobile."""
    return pd.DataFrame({
        "person_id": [1, 1, 3, 3],
        "preceding_purpose": ["home", "escort", "home", "work"],
        "following_purpose": ["escort", "home", "work", "home"],
    })


def test_participation_fit_report_joins_kreis_and_scores_every_purpose():
    persons = pd.DataFrame({"person_id": [1, 2, 3, 4],
                            "household_id": [10, 10, 20, 20]})
    geo = pd.DataFrame({"household_id": [10, 20], "ars5": ["03101", "03101"]})

    fit = R._participation_fit_report(persons, geo, _participation_trips(), R.DATA_PATH)

    assert set(fit.columns) == {"ars5", "purpose", "realised_rate", "n_persons",
                                 "target_rate", "abs_error"}
    # Every registered purpose plus the derived mobility pseudo-purpose.
    assert set(fit["purpose"]) == {"work", "leisure", "education", "escort", "mobility"}
    by_purpose = fit.set_index("purpose")
    # 1 of 4 persons has an escort trip; the ars5 came from the geo join, not
    # from the persons frame (which carries no kreis column at all).
    assert by_purpose.loc["escort", "realised_rate"] == pytest.approx(0.25)
    assert by_purpose.loc["work", "realised_rate"] == pytest.approx(0.25)
    assert by_purpose.loc["leisure", "realised_rate"] == pytest.approx(0.0)
    assert by_purpose.loc["mobility", "realised_rate"] == pytest.approx(0.5)
    # The escort target is the committed SrV 03101 row (0.0751), not invented here.
    assert by_purpose.loc["escort", "target_rate"] == pytest.approx(0.0751, abs=1e-9)


def test_participation_fit_report_passes_day_absence_state_to_the_mobility_row():
    """Primary path of the production report: day_absence_state must reach participation_fit, so the
    mobility row counts present persons only (its SrV trip-class target's universe) while the purpose
    rows keep every person. Person 4 is absent the whole day."""
    persons = pd.DataFrame({"person_id": [1, 2, 3, 4], "household_id": [10, 10, 20, 20],
                            "day_absence_state": ["present", "present", "present", "absent_household"]})
    geo = pd.DataFrame({"household_id": [10, 20], "ars5": ["03101", "03101"]})

    fit = R._participation_fit_report(persons, geo, _participation_trips(), R.DATA_PATH).set_index("purpose")

    assert fit.loc["mobility", "n_persons"] == 3
    assert fit.loc["mobility", "realised_rate"] == pytest.approx(2 / 3)
    assert fit.loc["escort", "n_persons"] == 4
    assert fit.loc["escort", "realised_rate"] == pytest.approx(0.25)


def test_participation_fit_report_drops_persons_without_a_kreis():
    """No silent fallback: a household with no geo row must not be counted into
    a Kreis it does not belong to."""
    persons = pd.DataFrame({"person_id": [1, 2], "household_id": [10, 99]})
    geo = pd.DataFrame({"household_id": [10], "ars5": ["03101"]})

    fit = R._participation_fit_report(persons, geo, _participation_trips(), R.DATA_PATH)

    # Only person 1 remains, and it has the escort trip -> rate 1.0, not 0.5.
    assert fit.set_index("purpose").loc["escort", "realised_rate"] == pytest.approx(1.0)


def test_run_writes_participation_fit_when_trips_are_present(tmp_path, monkeypatch):
    """The regression test for issue #334 itself: run() must INVOKE the analysis.

    Before the fix participation_fit.py was imported by nothing, so no run ever
    produced this artefact.
    """
    base = _e2e_frames()
    frames = PopulationFrames(base.persons, base.households, base.homes, None,
                              "run_output", "x", "e2e_", _participation_trips())

    monkeypatch.setattr(R.spatial, "load_kreise", lambda crs: _e2e_kreise())
    monkeypatch.setattr(R.spatial, "load_gemeinden", lambda crs: _e2e_gemeinden())
    monkeypatch.setattr(R.spatial, "assign_geographies", _e2e_assign_geographies)
    monkeypatch.setattr(R.C, "build_registry", _e2e_registry)
    monkeypatch.setattr(R.PS, "load_population",
                        lambda run_output_dir=None, sim_cache=None, prefix=None: frames)

    out = tmp_path / "analysis_out"
    ns = R._parse_args(["--run-output-dir", str(tmp_path), "--label", "pf",
                        "--analysis-out", str(out), "--no-geo"])
    R.run(ns)

    written = out / "participation_fit.csv"
    assert written.exists(), "run() did not produce participation_fit.csv"
    fit = pd.read_csv(written)
    assert set(fit["purpose"]) == {"work", "leisure", "education", "escort", "mobility"}


# ---------------------------------------------------------------------------
# participation-UNIVERSE fit wiring (Plan B, issue #368, Task 8)
# ---------------------------------------------------------------------------
# work_by_employment / education_0_5 / education_6_17 / education_18plus replace
# the all-persons work_participation / education_participation controls with
# controls defined over a SPECIFIC universe (age band, employment status). These
# tests pin _participation_universe_fit_report's wiring and, critically, that its
# OWN try block in run() cannot take down the (issue #334) participation_fit
# evidence -- see the module's own comment at that call site.


def _participation_universe_persons():
    """One employed, one non-employed 30-year-old in the same household/Kreis --
    both inside work_by_employment's own universe (age >= 14)."""
    return pd.DataFrame({
        "person_id": [1, 2],
        "household_id": [10, 10],
        "employment_status": ["vollzeit", "nicht_erwerbstaetig"],
        "age": [30, 30],
    })


def _participation_universe_trips():
    """Only person 1 (employed) makes a work round-trip; person 2 is immobile."""
    return pd.DataFrame({
        "person_id": [1, 1],
        "preceding_purpose": ["home", "work"],
        "following_purpose": ["work", "home"],
    })


def test_participation_universe_fit_report_joins_kreis_and_scores_work_by_employment():
    persons = _participation_universe_persons()
    geo = pd.DataFrame({"household_id": [10], "ars5": ["03101"]})

    fit = R._participation_universe_fit_report(
        persons, geo, _participation_universe_trips(), R.DATA_PATH)

    assert set(fit.columns) == {
        "ars5", "control", "category", "realised_share", "n_persons",
        "target_share", "abs_error"}
    by_cat = fit[fit["control"] == "work_by_employment"].set_index("category")
    # n_persons is the universe this Kreis's share was computed over (final fix wave,
    # item 2): both persons are 14+, so the work_by_employment universe holds 2.
    assert by_cat.loc["employed_work", "n_persons"] == 2
    # 1/2 employed+work, 1/2 non-employed+no-work; ars5 comes from the geo join,
    # not from the persons frame (which carries no kreis column at all).
    assert by_cat.loc["employed_work", "realised_share"] == pytest.approx(0.5)
    assert by_cat.loc["nonemployed_nowork", "realised_share"] == pytest.approx(0.5)
    # School-corrected 03101 row of target2026_work_by_employment_by_kreis.csv (ADR-0253).
    assert by_cat.loc["employed_work", "target_share"] == pytest.approx(0.3573, abs=1e-9)


def test_participation_universe_fit_report_drops_persons_without_a_kreis():
    """No silent fallback: a household with no geo row must not be counted into a
    Kreis it does not belong to (mirrors the purpose-only participation_fit test)."""
    persons = pd.concat([
        _participation_universe_persons(),
        pd.DataFrame({"person_id": [3], "household_id": [99],
                      "employment_status": ["vollzeit"], "age": [30]}),
    ], ignore_index=True)
    geo = pd.DataFrame({"household_id": [10], "ars5": ["03101"]})  # household 99 has no geo row

    fit = R._participation_universe_fit_report(
        persons, geo, _participation_universe_trips(), R.DATA_PATH)

    # Only the 2 persons with a Kreis remain (n=2 -> employed_work 0.5); person
    # 3 (employed, no trip) joining the universe would dilute it to 1/3 and add
    # an employed_nowork row instead of leaving it at 0.0 -- the fit's
    # ars5/target_share/abs_error columns carry no n_persons, so the share
    # itself is what proves the exclusion.
    by_cat = fit[fit["control"] == "work_by_employment"].set_index("category")
    assert by_cat.loc["employed_work", "realised_share"] == pytest.approx(0.5)
    assert by_cat.loc["employed_nowork", "realised_share"] == pytest.approx(0.0)


def test_run_participation_universe_fit_failure_does_not_affect_participation_fit(
        tmp_path, monkeypatch):
    """Own-try-block regression (Plan B, issue #368): the e2e fixture's persons frame
    carries no 'employment_status' / 'age', so _participation_universe_fit_report
    must fail -- but ONLY that block's evidence may be missing. participation_fit
    (a separate try block, issue #334) must still be produced from the SAME trips,
    proving one block's failure cannot take down the other."""
    base = _e2e_frames()
    frames = PopulationFrames(base.persons, base.households, base.homes, None,
                              "run_output", "x", "e2e_", _participation_trips())

    monkeypatch.setattr(R.spatial, "load_kreise", lambda crs: _e2e_kreise())
    monkeypatch.setattr(R.spatial, "load_gemeinden", lambda crs: _e2e_gemeinden())
    monkeypatch.setattr(R.spatial, "assign_geographies", _e2e_assign_geographies)
    monkeypatch.setattr(R.C, "build_registry", _e2e_registry)
    monkeypatch.setattr(R.PS, "load_population",
                        lambda run_output_dir=None, sim_cache=None, prefix=None: frames)

    out = tmp_path / "analysis_out"
    ns = R._parse_args(["--run-output-dir", str(tmp_path), "--label", "puf",
                        "--analysis-out", str(out), "--no-geo"])
    report = R.run(ns)

    assert (out / "participation_fit.csv").exists()
    assert report["participation_fit"] is not None
    assert not (out / "participation_universe_fit.csv").exists()
    assert report["participation_universe_fit"] is None


def test_run_warns_not_info_when_universe_fit_is_entirely_empty(tmp_path, monkeypatch, caplog):
    """Fix round 1, item 2(a)/(d): an all-non-numeric 'age' column makes EVERY
    control's universe empty. universe_participation_fit then SUCCEEDS (it is not an
    exception -- the own-try-block test above covers the exception path) but returns
    zero rows; run() must WARN, not silently log an uninformative INFO '0 cells, mean
    |error| nan pp' summary as though nothing were wrong."""
    base = _e2e_frames()
    persons = base.persons.assign(
        employment_status=["vollzeit", "nicht_erwerbstaetig", "vollzeit", "nicht_erwerbstaetig"],
        age=["bad", "bad", "bad", "bad"],  # non-numeric -> every universe comes out empty
    )
    frames = PopulationFrames(persons, base.households, base.homes, None,
                              "run_output", "x", "e2e_", _participation_universe_trips())

    monkeypatch.setattr(R.spatial, "load_kreise", lambda crs: _e2e_kreise())
    monkeypatch.setattr(R.spatial, "load_gemeinden", lambda crs: _e2e_gemeinden())
    monkeypatch.setattr(R.spatial, "assign_geographies", _e2e_assign_geographies)
    monkeypatch.setattr(R.C, "build_registry", _e2e_registry)
    monkeypatch.setattr(R.PS, "load_population",
                        lambda run_output_dir=None, sim_cache=None, prefix=None: frames)

    out = tmp_path / "analysis_out"
    ns = R._parse_args(["--run-output-dir", str(tmp_path), "--label", "empty-universe",
                        "--analysis-out", str(out), "--no-geo"])
    with caplog.at_level(logging.WARNING):
        report = R.run(ns)

    assert (out / "participation_universe_fit.csv").exists()
    assert report["participation_universe_fit"] == []
    assert any("NO (Kreis, control, category) cells" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# student entries (A3 of the student design, ADR-0211): the fit replaces education_18plus
# ---------------------------------------------------------------------------


def _student_run(tmp_path, monkeypatch, name, extra_args, *, drop_person_columns=(), source_path="x",
                 geo=False):
    base = _e2e_frames()
    persons = base.persons.assign(
        employment_status=["nicht_erwerbstaetig"] * 4, age=[20, 25, 40, 50],
        P_TAET=[10, 2, 10, 2], has_pt_subscription=[True, False, False, False])
    persons = persons.drop(columns=list(drop_person_columns))
    frames = PopulationFrames(persons, base.households, base.homes, None,
                              "run_output", source_path, "e2e_", _participation_universe_trips())
    monkeypatch.setattr(R.spatial, "load_kreise", lambda crs: _e2e_kreise())
    monkeypatch.setattr(R.spatial, "load_gemeinden", lambda crs: _e2e_gemeinden())
    monkeypatch.setattr(R.spatial, "assign_geographies", _e2e_assign_geographies)
    monkeypatch.setattr(R.C, "build_registry", _e2e_registry)
    monkeypatch.setattr(R.PS, "load_population",
                        lambda run_output_dir=None, sim_cache=None, prefix=None: frames)
    out = tmp_path / name
    report = R.run(R._parse_args(["--run-output-dir", str(tmp_path), "--label", name,
                                  "--analysis-out", str(out), *([] if geo else ["--no-geo"]), *extra_args]))
    return out, report


def test_run_lists_the_student_entries_in_place_of_education_18plus(tmp_path, monkeypatch, caplog):
    targets = tmp_path / "student_kreis_targets.csv"
    pd.DataFrame({"ars5": ["03101"] * 3, "control": ["student_education_30plus"] * 3,
                  "category": ["student", "other_edu", "other_noedu"],
                  "target_persons": [1, 0, 1], "universe_persons": [2, 2, 2],
                  "target_share": [0.5, 0.0, 0.5]}).to_csv(targets, index=False)

    out, report = _student_run(tmp_path, monkeypatch, "with", ["--student-targets", str(targets)])

    universe = pd.read_csv(out / "participation_universe_fit.csv", dtype={"ars5": str})
    assert "education_18plus" not in set(universe["control"])
    assert "work_by_employment" in set(universe["control"])
    student = pd.read_csv(out / "student_participation_fit.csv", dtype={"ars5": str})
    assert set(student["control"]) == {"student_education_30plus"}
    # persons aged 40 (student) and 50 (other, no leg): one each
    assert student.set_index("category")["realised_share"].to_dict() == pytest.approx(
        {"student": 0.5, "other_edu": 0.0, "other_noedu": 0.5})
    assert report["student_participation_fit"] == student.to_dict(orient="records")
    assert report["education_18plus_kept_without_steering"] == 0

    # The persons table of a run output carries no P_TAET (prod100_cold_20261205): the student fit
    # cannot be computed, so the education_18plus rows it would replace stay, with a WARNING.
    with caplog.at_level(logging.WARNING):
        out, report = _student_run(tmp_path, monkeypatch, "no_taet", ["--student-targets", str(targets)],
                                   drop_person_columns=["P_TAET"])
    assert report["student_participation_fit"] is None
    kept = pd.read_csv(out / "participation_universe_fit.csv")
    assert (kept["control"] == "education_18plus").sum() > 0
    # The kept rows are counted in the report, not only logged (they did not steer this run).
    assert report["education_18plus_kept_without_steering"] == (kept["control"] == "education_18plus").sum()
    assert any("education_18plus" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
    caplog.clear()

    # A targets file without the 'control' column loses only the student block: the universe fit is
    # still written (education_18plus kept, nothing known to have replaced it).
    broken = tmp_path / "broken_targets.csv"
    pd.DataFrame({"ars5": ["03101"], "category": ["student"], "target_share": [0.5]}).to_csv(broken, index=False)
    out, report = _student_run(tmp_path, monkeypatch, "broken", ["--student-targets", str(broken)])
    assert report["student_participation_fit"] is None
    assert report["participation_universe_fit"]
    assert "education_18plus" in set(pd.read_csv(out / "participation_universe_fit.csv")["control"])

    # Work-leg entry only: no student education entry replaced education_18plus, so it stays.
    work_targets = tmp_path / "work_only.csv"
    pd.DataFrame({"ars5": ["03101"] * 3, "control": ["student_work_leg"] * 3,
                  "category": ["student_work", "student_nowork", "not_student"],
                  "target_persons": [1, 0, 1], "universe_persons": [2, 2, 2],
                  "target_share": [0.5, 0.0, 0.5]}).to_csv(work_targets, index=False)
    out, report = _student_run(tmp_path, monkeypatch, "work", ["--student-targets", str(work_targets)])
    assert "education_18plus" in set(pd.read_csv(out / "participation_universe_fit.csv")["control"])
    student = pd.read_csv(out / "student_participation_fit.csv", dtype={"ars5": str})
    assert student.set_index("category")["realised_share"].to_dict() == pytest.approx(
        {"student_work": 0.5, "student_nowork": 0.0, "not_student": 0.5})

    # Without the file (a run-output source has no stage file to default to): skipped with a
    # WARNING, and education_18plus stays in the universe fit.
    with caplog.at_level(logging.WARNING):
        out, report = _student_run(tmp_path, monkeypatch, "without", [])
    assert report["student_participation_fit"] is None
    assert not (out / "student_participation_fit.csv").exists()
    assert "education_18plus" in set(pd.read_csv(out / "participation_universe_fit.csv")["control"])
    assert any("student" in r.message and r.levelno == logging.WARNING for r in caplog.records)


def test_student_fit_reads_the_status_from_the_check_table(tmp_path, monkeypatch):
    """A run output's persons.csv has no P_TAET; the check table beside it carries it, so the student fit is
    computed -- and the check column stays out of the persons that the GeoPackage export receives."""
    from braunschweig.population import check_attributes as check

    targets = tmp_path / "student_kreis_targets.csv"
    pd.DataFrame({"ars5": ["03101"] * 3, "control": ["student_education_30plus"] * 3,
                  "category": ["student", "other_edu", "other_noedu"],
                  "target_persons": [1, 0, 1], "universe_persons": [2, 2, 2],
                  "target_share": [0.5, 0.0, 0.5]}).to_csv(targets, index=False)
    check.write_check_table(_e2e_frames().persons.assign(P_TAET=[10, 2, 10, 2]), tmp_path, "e2e_")
    handed_over = {}
    monkeypatch.setattr(R.GE, "write_geo_package", lambda **kwargs: handed_over.update(kwargs) or {})

    out, report = _student_run(tmp_path, monkeypatch, "table", ["--student-targets", str(targets)],
                               drop_person_columns=["P_TAET"], source_path=str(tmp_path), geo=True)

    assert report["student_participation_fit"]
    assert (out / "student_participation_fit.csv").exists()
    exported = set(handed_over["persons"].columns)
    assert not exported & (set(check.CHECK_ATTRIBUTE_COLUMNS) | set(check.HOUSEHOLD_CHECK_COLUMNS))


def test_student_targets_default_is_the_stage_file_under_the_sim_cache(tmp_path, caplog):
    """The default is the file of the ONE popsim stage directory of the cache. A stale file of an
    earlier popsim configuration next to the stage directory of the validated persons (which holds
    none: its run had no student entry) is never picked; the user is asked for --student-targets."""
    from braunschweig.popsim import stage

    assert R.STUDENT_TARGETS_FILE == stage.STUDENT_TARGETS_FILE    # restated, pinned to the owner
    assert stage.__name__ == R.POPSIM_STAGE_CACHE_GLOB.split("__")[0]
    cache = tmp_path / "cache"
    old = cache / "braunschweig.popsim.stage__old.cache"
    old.mkdir(parents=True)
    ns = R._parse_args(["--sim-cache", str(cache)])
    assert R._student_targets_path(ns) == old / stage.STUDENT_TARGETS_FILE
    (old / stage.STUDENT_TARGETS_FILE).write_text("ars5\n", encoding="utf-8")

    new = cache / "braunschweig.popsim.stage__new.cache"
    new.mkdir()
    output = cache / "output.cache"
    output.mkdir()
    (output / "bs_persons.csv").write_text("person_id\n", encoding="utf-8")    # newer persons
    with caplog.at_level(logging.WARNING):
        assert R._student_targets_path(ns) is None
    assert any("--student-targets" in r.message for r in caplog.records)

    explicit = R._parse_args(["--sim-cache", str(cache), "--student-targets", str(tmp_path / "x.csv")])
    assert R._student_targets_path(explicit) == tmp_path / "x.csv"
