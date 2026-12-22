"""CLI entry point: PopulationSim-style control validation + quality assessment
+ geo-exploration export for one synthetic population (run output or synpp cache).

Usage (PowerShell, conda env eqasim):
    $env:PYTHONUTF8=1; python -m braunschweig.analysis.population_validation.run_population_validation `
        --run-output-dir eqasim-data/output_bs_25pct --label 25pct

Note: controls whose attribute column is absent from the chosen source are skipped
(logged as WARNING), not silently ignored. The eqasim run-output CSVs carry a
narrower person/household schema than the synpp cache; in particular `license_type`
may be absent from a run-output dir (the licence control then falls back to the
boolean `has_driving_license`), so that control validates only when one of the two
columns is present (e.g. when run against `--sim-cache` or a richer output). This is
expected and logged. The attributes `economic_status`, `housing_tenure` and income
are NOT validated as controls (no hard Kreis/Gemeinde target exists for them); they
are exported spatially via `geo_export` instead.
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd

from braunschweig.analysis import spatial
from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.analysis.population_validation import (
    control_validation as CV,
    controls as C,
    fleet_age_status as FAS,
    geo_export as GE,
    participation_fit as PF,
    population_source as PS,
    quality_assessment as QA,
    trip_coherence as TC,
    validation_chart as VC,
)

LOGGER = logging.getLogger("braunschweig.analysis.population_validation")
REPO_ROOT = spatial.REPO_ROOT
DATA_PATH = str(REPO_ROOT / "eqasim-data" / "data")
#: File of the student targets the popsim stage writes into its stage directory while a student
#: entry is active (owner: ``braunschweig.popsim.stage.STUDENT_TARGETS_FILE``). Restated, not
#: imported, so the stage package does not enter the import closure (and the source hash) of the
#: analysis stages that run this module; tests/test_run_population_validation.py pins it to the owner.
STUDENT_TARGETS_FILE = "student_kreis_targets.csv"
#: synpp cache directory of the popsim stage (``<stage module>__<hash>.cache``; the module is
#: ``braunschweig.popsim.stage``, pinned by the same test).
POPSIM_STAGE_CACHE_GLOB = "braunschweig.popsim.stage__*.cache"
#: The student entries that replace ``education_18plus`` (as in
#: ``popsim.input_consistency.kreis_pairs``); only their presence removes its universe-fit rows.
#: The persons columns the student fit reads (:func:`_student_participation_fit_report`); ``has_pt_subscription`` only
#: when the ticket entry is measured and the column exists. ``P_TAET`` comes from the population check table, so
#: tests/test_control_coverage.py checks that every one of them reaches the validator from a run output.
STUDENT_FIT_PERSON_COLUMNS = ("person_id", "household_id", "age", "P_TAET", "has_pt_subscription")
_STUDENT_EDUCATION_ENTRIES = frozenset({kac.STUDENT_EDUCATION_18_29, kac.STUDENT_EDUCATION_30PLUS})


def _attach_home_geometry_to_vehicles(vehicles, persons, home_geom):
    """Attach home geometry + ars5 + commune_id to each vehicle.

    The eqasim vehicles frame is keyed on ``owner_id`` (a person id), not
    ``household_id`` (only the household-fleet car rows carry household_id;
    passenger and legacy-fleet rows do not). We therefore route
    owner_id -> person_id -> household_id -> home geometry. Returns None and
    logs a WARNING if the vehicles frame has neither ``owner_id`` nor
    ``household_id`` (cannot be geolocated -> no silent fallback).
    """
    if "household_id" in vehicles.columns:
        return vehicles.merge(home_geom, on="household_id", how="left")
    if "owner_id" in vehicles.columns:
        person_hh = persons[["person_id", "household_id"]].drop_duplicates("person_id")
        linked = vehicles.merge(person_hh, left_on="owner_id", right_on="person_id", how="left")
        n_unlinked = int(linked["household_id"].isna().sum())
        if n_unlinked:
            LOGGER.warning(
                "vehicles: %d/%d vehicle(s) could not be linked to a household via "
                "owner_id->person_id; their geometry will be missing",
                n_unlinked, len(linked),
            )
        return linked.merge(home_geom, on="household_id", how="left")
    LOGGER.warning(
        "vehicles frame has neither 'household_id' nor 'owner_id'; the vehicles "
        "layer cannot be geolocated and is skipped")
    return None


def _parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-output-dir", default=None)
    ap.add_argument("--sim-cache", default=None)
    ap.add_argument("--prefix", default=None)
    ap.add_argument("--analysis-out", default=None)
    ap.add_argument("--label", default=None)
    ap.add_argument("--whisker", choices=["stdev", "rmse", "both"], default="both")
    ap.add_argument("--geo", dest="geo", action="store_true", default=True)
    ap.add_argument("--no-geo", dest="geo", action="store_false")
    # Issue #96 minor-employment plausibility guard: upper bound on the employed
    # share among under-15s, and whether exceeding it raises (hard gate) or warns.
    ap.add_argument("--minor-employment-max-rate", dest="minor_employment_max_rate",
                    type=float, default=C.DEFAULT_MINOR_EMPLOYMENT_MAX_RATE)
    ap.add_argument("--minor-employment-raise", dest="minor_employment_raise",
                    action="store_true", default=False)
    # Issue #256: pass through when the synthetic population was built with
    # escort_passive_education ON (the model's escort purpose is then
    # ACTIVE-only), so the trip-coherence W1/W12 escort references are adjusted
    # to the active-only pinned split instead of the both-sides MiD Begleitung
    # figures (see trip_coherence.apply_escort_active_adjustment /
    # w12_mean_length_target). Default False keeps the report byte-identical.
    ap.add_argument("--escort-passive-education", dest="escort_passive_education",
                    action="store_true", default=False)
    # Issue #372: pass through when the population was also built with
    # escort_passive_from_adult ON, so the W1 passive remainder is redistributed over the
    # purposes the pairing actually gives those legs (ausbildung, einkauf, freizeit,
    # heimweg, sonstiges) in the measured proportions of the pinned
    # mid2023_escort_w_zweck_split.csv, instead of all landing on ausbildung. Requires
    # --escort-passive-education (the flag that splits the passive side off Begleitung);
    # trip_coherence.w1_scored_target raises otherwise. Default False keeps the report
    # byte-identical.
    ap.add_argument("--escort-passive-from-adult", dest="escort_passive_from_adult",
                    action="store_true", default=False)
    # Student entries (A3 of the student design, ADR-0211): the long target table of the popsim
    # stage. Default: the file of the one popsim stage directory under --sim-cache
    # (_student_targets_path). Without it the
    # student fit is skipped with a WARNING and education_18plus stays in the universe fit.
    ap.add_argument("--student-targets", dest="student_targets", default=None)
    ns = ap.parse_args(argv)
    if (ns.run_output_dir is None) == (ns.sim_cache is None):
        ap.error("pass exactly ONE of --run-output-dir / --sim-cache")
    return ns


def popsim_stage_directories(cache_root, *, recursive: bool) -> list:
    """The popsim stage directories (:data:`POPSIM_STAGE_CACHE_GLOB`) under ``cache_root``, sorted.

    ``recursive``: search at any depth (a ``--sim-cache`` may be a parent of the cache), or only the
    direct children (the synpp working directory itself, whose stage directories are its children;
    a copied cache below it belongs to another run).
    """
    root = Path(cache_root)
    found = root.rglob(POPSIM_STAGE_CACHE_GLOB) if recursive else root.glob(POPSIM_STAGE_CACHE_GLOB)
    return sorted(p for p in found if p.is_dir())


def student_targets_candidate(stage_dirs) -> tuple[Path | None, str]:
    """The :data:`STUDENT_TARGETS_FILE` path of the ONE popsim stage directory of a cache.

    Returns ``(path, "")``, or ``(None, reason)`` when ``stage_dirs`` does not hold exactly one
    directory. The path is not checked for existence: the stage directory of a run without a
    student entry holds no such file.

    The file must belong to the run whose persons are validated. The cache holds one directory
    per popsim configuration, so with exactly one of them the persons can only come from that
    stage. With several, the file of any of them may be stale (an earlier configuration with
    student entries next to a newer one without), so none is chosen. A modification-time rule is
    not used: the stage writes the file BEFORE the later stages write the persons, and copying a
    cache without preserving times reorders the files.
    """
    stage_dirs = list(stage_dirs)
    if len(stage_dirs) != 1:
        return None, "%d popsim stage directories (%s): their %s cannot be matched to the validated persons" % (
            len(stage_dirs), [p.name for p in stage_dirs], STUDENT_TARGETS_FILE)
    return stage_dirs[0] / STUDENT_TARGETS_FILE, ""


def _student_targets_path(ns) -> Path | None:
    """The student targets file of the run: ``--student-targets`` when given, else the file of the
    ONE popsim stage directory under ``--sim-cache`` (:func:`student_targets_candidate`), else
    ``None``. Several stage directories are refused with a WARNING asking for ``--student-targets``.
    """
    if ns.student_targets is not None:
        return Path(ns.student_targets)
    if ns.sim_cache is None:
        return None
    stage_dirs = popsim_stage_directories(ns.sim_cache, recursive=True)
    path, reason = student_targets_candidate(stage_dirs)
    if len(stage_dirs) > 1:
        LOGGER.warning("%s under %s, so none is used; pass --student-targets <the stage file of this run>.",
                       reason, ns.sim_cache)
    return path


def _load_student_targets(ns) -> pd.DataFrame | None:
    """Read the student targets (:func:`_student_targets_path`); ``None`` with a WARNING when there
    are none (no student entry in the run, or not found), so the student fit is skipped loudly."""
    path = _student_targets_path(ns)
    if path is None or not path.is_file():
        LOGGER.warning(
            "No student targets (%s; pass --student-targets or a --sim-cache holding the popsim "
            "stage's %s): the student participation fit is skipped and education_18plus stays in "
            "the universe fit. Expected when the run has no student entry.",
            path if path is not None else "none given", STUDENT_TARGETS_FILE)
        return None
    LOGGER.info("Student targets: %s", path)
    targets = pd.read_csv(path, dtype={"ars5": str})
    # Checked once here, so a wrong or hand-made file loses only the student block (the caller logs
    # this error and drops the targets) and never reaches the universe block's ``control`` lookup.
    missing = [c for c in PF.STUDENT_TARGET_COLUMNS if c not in targets.columns]
    if missing:
        raise ValueError(f"student targets {path} lack column(s) {missing} (has {list(targets.columns)}); "
                         "the student fit and the education_18plus replacement are skipped")
    return targets


def _git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"],
                                       cwd=str(REPO_ROOT)).decode().strip()
    except Exception:
        return "unknown"


def _deviation_wide(long: pd.DataFrame, geography: str, id_name: str) -> pd.DataFrame:
    sub = long[long["geography"] == geography]
    if sub.empty:
        return pd.DataFrame(columns=[id_name])
    sub = sub.copy()
    sub["key"] = sub["control"] + "__" + sub["category"].astype(str) + "_delta_pp"
    wide = sub.pivot_table(index="geo_id", columns="key", values="delta_pp",
                           aggfunc="first").reset_index()
    return wide.rename(columns={"geo_id": id_name})


def _participation_fit_report(persons: pd.DataFrame, geo: pd.DataFrame,
                              trips: pd.DataFrame, data_path: str) -> pd.DataFrame:
    """Realised-vs-SrV participation fit per Kreis (issue #334 wiring).

    The SrV participation controls (#224 work / leisure / education, #227 escort)
    are input-only popsim seed columns: they steer the balancing but never reach
    the assembled population, so :func:`controls.build_registry` -- which
    validates columns of that population -- structurally cannot carry them.
    :mod:`participation_fit` measures them from the realised TRIPS instead, which
    is also the more meaningful signal (what the population does, not what the
    donor flag said). It existed and was unit-tested but was called by nothing,
    so no run ever produced its evidence; this helper is that call site.

    ``persons`` carries no Kreis of its own -- ``ars5`` comes from the ``geo``
    frame via ``household_id``, the same join
    :func:`controls.categorical_person_control` uses. Persons whose household has
    no geo row are DROPPED (``dropna``), never folded into some other Kreis (no
    silent fallback).

    HONESTY CAVEAT (reproduce wherever these numbers are reported) -- it differs by
    purpose since Plan B (issue #368, ADR-0109) retired two of the four all-persons
    controls, so labelling all four rows a "fit check" is no longer accurate:

    - ``leisure`` / ``escort``: their all-persons SrV controls still STEER the raking
      (``leisure_participation`` / ``escort_participation`` default "on"), so these rows
      are a FIT CHECK measuring convergence toward the target, not independent agreement
      with reality -- the same framing as ``independence="fit_check"`` for
      driving_license_type.
    - ``work`` / ``education``: the all-persons ``work_participation`` /
      ``education_participation`` controls default "off" since #368, so nothing steers
      these two rates directly any more and their comparison is a genuine, if weak, one.
      It is still NOT independent validation: the replacements that steer instead
      (``work_by_employment``, ``education_0_5`` / ``_6_17`` / ``_18plus``) are built from
      the SAME SrV aggregate and constrain the same trips inside their universes, so
      agreement here is largely inherited from that steering.

    Which case applies depends on the RUN's configuration, which this report cannot read;
    the split above states the defaults (``source_resolution._KREIS_CONTROL_DEFAULT``,
    ``configs/base_bs.yml``). See the :mod:`participation_fit` module docstring.

    Returns the ``ars5, purpose, realised_rate, target_rate, abs_error`` frame.
    """
    # day_absence_state (when the run has it) lets the mobility row use its target's universe,
    # the persons present on the reporting day (participation_fit.realised_participation).
    absence = [PF.DAY_ABSENCE_COLUMN] if PF.DAY_ABSENCE_COLUMN in persons.columns else []
    persons_kreis = persons[["person_id", "household_id", *absence]].merge(
        geo[["household_id", "ars5"]], on="household_id", how="left")
    persons_kreis = persons_kreis.dropna(subset=["ars5"])[["person_id", "ars5", *absence]]
    targets_dir = Path(data_path) / "braunschweig" / "targets"
    return PF.participation_fit(trips, persons_kreis, targets_dir)


def _participation_universe_fit_report(persons: pd.DataFrame, geo: pd.DataFrame,
                                       trips: pd.DataFrame, data_path: str) -> pd.DataFrame:
    """Realised-vs-target fit for the four participation-UNIVERSE controls (Plan B,
    issue #368): ``work_by_employment`` / ``education_0_5`` / ``education_6_17`` /
    ``education_18plus``.

    Mirrors :func:`_participation_fit_report` exactly (same ``ars5``-via-``geo`` join,
    same drop of persons whose household has no geo row), with the two EXTRA person
    attributes those controls' universes are defined over: ``employment_status`` and
    ``age``. Both are ordinary eqasim/BS person attributes and are expected on
    ``persons`` for any full synthetic population; a run-output source that lacks
    either raises ``KeyError`` naming it at the column selection immediately below
    (pandas' own missing-column error fires there first -- fix round 1, item 4:
    :func:`participation_fit.realised_universe_participation`'s own missing-column
    guard is never reached from THIS call site) rather than silently computing the
    wrong (undifferentiated) universe.

    HONESTY CAVEAT (reproduce wherever these numbers are reported): identical to
    :func:`_participation_fit_report` -- these targets STEER the raking, so this is a
    FIT CHECK measuring convergence toward the target, not independent agreement with
    reality. See the :mod:`participation_fit` module docstring.

    Returns the ``ars5, control, category, realised_share, n_persons, target_share,
    abs_error`` frame. ``n_persons`` is the size of that control's own universe in that
    Kreis: without it the headline "worst abs_error" cell logged below cannot be told
    apart from a cell measured over a handful of persons (final fix wave, item 2).
    """
    persons_kreis = persons[["person_id", "household_id", "employment_status", "age"]].merge(
        geo[["household_id", "ars5"]], on="household_id", how="left")
    persons_kreis = persons_kreis.dropna(subset=["ars5"])[
        ["person_id", "ars5", "employment_status", "age"]]
    targets_dir = Path(data_path) / "braunschweig" / "targets"
    return PF.universe_participation_fit(trips, persons_kreis, targets_dir)


def _student_participation_fit_report(persons: pd.DataFrame, geo: pd.DataFrame,
                                      trips: pd.DataFrame, student_targets: pd.DataFrame) -> pd.DataFrame:
    """Realised-vs-target fit of the student entries of the run (A3 of the student design,
    ADR-0211), which replace ``education_18plus``.

    Same ``ars5``-via-``geo`` join and drop of persons without a Kreis as
    :func:`_participation_universe_fit_report`; the persons need ``age``, ``P_TAET`` and, for the
    ticket entry, ``has_pt_subscription`` (a missing column raises ``KeyError`` here). HONESTY
    CAVEAT: these targets steer the raking, so this is a FIT CHECK, not independent validation.
    Returns the columns of :func:`participation_fit.student_participation_fit`.
    """
    columns = [c for c in STUDENT_FIT_PERSON_COLUMNS if c != "has_pt_subscription" or c in persons.columns]
    missing = [c for c in columns if c not in persons.columns]
    if missing:
        raise KeyError(f"student participation fit: the persons table lacks column(s) {missing} "
                       f"(has {list(persons.columns)}); the source must export them")
    persons_kreis = persons[columns].merge(geo[["household_id", "ars5"]], on="household_id", how="left")
    persons_kreis = persons_kreis.dropna(subset=["ars5"]).drop(columns="household_id")
    return PF.student_participation_fit(trips, persons_kreis, student_targets)


def _interpretation_markdown(quality: pd.DataFrame) -> str:
    if quality.empty:
        return "_No controls with a target were evaluated._"
    good = quality[quality["grade"].isin(["very good", "good"])].head(10)
    bad = quality[quality["grade"].isin(["acceptable", "needs improvement"])] \
        .sort_values("mean_abs_delta_pp", ascending=False)
    lines = ["### Where are we good", ""]
    for r in good.itertuples():
        lines.append(f"- **{r.control}** ({r.grade}, mean |delta| "
                     f"{r.mean_abs_delta_pp:.2f} pp, SRMSE {r.srmse:.3f})")
    lines += ["", "### What can be improved", ""]
    for r in bad.itertuples():
        lines.append(f"- **{r.control}** ({r.grade}, mean |delta| "
                     f"{r.mean_abs_delta_pp:.2f} pp, SRMSE {r.srmse:.3f})")
    lines += ["", "### Possible causes", ""]
    for r in bad.itertuples():
        if getattr(r, "cause_hint", ""):
            lines.append(f"- **{r.control}**: {r.cause_hint}")
    return "\n".join(lines)


def run(ns) -> dict:
    frames = PS.load_population(run_output_dir=ns.run_output_dir,
                               sim_cache=ns.sim_cache, prefix=ns.prefix)
    source_path = Path(frames.source_path)
    out = Path(ns.analysis_out) if ns.analysis_out else source_path / "analysis" / "population_validation"
    out.mkdir(parents=True, exist_ok=True)
    label = ns.label or frames.prefix.rstrip("_")

    kreise = spatial.load_kreise(frames.homes.crs)
    homes_geo = spatial.assign_geographies(frames.homes, kreise=kreise)
    geo = homes_geo[["household_id", "ars5", "commune_id"]].drop_duplicates("household_id")

    registry = C.build_registry(DATA_PATH)
    long = CV.evaluate_all(registry, frames, geo, DATA_PATH)
    summary = CV.summarize(long)
    quality = QA.assess(long)
    fam = QA.family_scores(quality)
    coverage = CV.control_coverage(registry, long, frames.persons)
    coverage_json = CV.coverage_report(coverage, len(frames.persons))
    CV.log_coverage(coverage_json, "population_validation")

    # Issue #96 regression guard: the written `employed` flag must be ~0 for
    # minors (age < 15). The employment control's age>=14 base hides employed
    # under-15s, so inspect frames.persons directly. This is a region-wide pass/
    # fail plausibility guard, conceptually distinct from the per-geo deviation
    # controls, so it is recorded in a DEDICATED minor_employment_guard.csv (plus
    # report.json / summary.md) rather than mixed into the per-geo controls_summary
    # / whisker charts. In raise mode it aborts here (before any file is written),
    # which is the intended hard-gate behaviour.
    minor_emp = C.check_minor_employment(
        frames.persons,
        max_rate=ns.minor_employment_max_rate,
        raise_on_exceed=ns.minor_employment_raise,
    )

    coverage.to_csv(out / "control_coverage.csv", index=False)
    long.to_csv(out / "controls_long.csv", index=False)
    summary.to_csv(out / "controls_summary.csv", index=False)
    quality.to_csv(out / "quality_summary.csv", index=False)
    fam.to_csv(out / "quality_by_family.csv", index=False)
    # Fit checks (targets that steer the synthesis) rolled up SEPARATELY from
    # genuinely independent references, so convergence is never reported as
    # validation (2026-07-12 audit; see Control.independence).
    QA.independence_scores(quality).to_csv(
        out / "quality_by_independence.csv", index=False)
    if minor_emp is not None:
        pd.DataFrame([{"control": "employment_minor_plausibility", **minor_emp}]).to_csv(
            out / "minor_employment_guard.csv", index=False)

    if ns.whisker in ("stdev", "both"):
        VC.dot_and_whisker(summary, out / "validation_chart_stdev.png", whisker="stdev")
    if ns.whisker in ("rmse", "both"):
        VC.dot_and_whisker(summary, out / "validation_chart_rmse.png", whisker="rmse")
    VC.quality_plot(quality, out / "quality_by_control.png")

    # Optimization step (2): trip-coherence check against MiD W1 (purpose) and
    # P36_1 (mobility), segmented by the matching anchors. Only runs when the
    # source carries donor activity chains (<prefix>trips.csv). A failure here is
    # logged loudly but does not abort the control validation above.
    trip_json = None
    if frames.trips is not None:
        try:
            # Merge household_size onto persons so the trip-coherence breakdown can
            # segment by it (it lives on the households frame, not on persons).
            persons_for_tc = frames.persons
            if ("household_size" not in persons_for_tc.columns
                    and "household_size" in frames.households.columns):
                persons_for_tc = persons_for_tc.merge(
                    frames.households[["household_id", "household_size"]],
                    on="household_id", how="left")
            tc = TC.build_trip_coherence_report(
                persons_for_tc, frames.trips, DATA_PATH,
                escort_passive_education=ns.escort_passive_education,
                escort_passive_from_adult=ns.escort_passive_from_adult)
            tc["mobility_by_segment"].to_csv(
                out / "trip_coherence_mobility_by_segment.csv", index=False)
            pur = tc["purpose"]
            pd.DataFrame({
                "purpose": list(pur["target"]),
                "realized_share": [pur["realized"].get(p) for p in pur["target"]],
                "target_share": [pur["target"][p] for p in pur["target"]],
                "abs_delta_pp": [pur["abs_delta_pp"][p] for p in pur["target"]],
            }).to_csv(out / "trip_coherence_purpose.csv", index=False)
            tc["work_participation_by_segment"].to_csv(
                out / "trip_coherence_work_participation.csv", index=False)
            tc["trips_per_person_by_segment"].to_csv(
                out / "trip_coherence_trips_per_person.csv", index=False)
            # W12 mean trip length per purpose: synthetic mean routed km
            # (detour-inflated straight-line) vs MiD W12 mittel_km, four scored
            # purposes. None when the trips frame carries no distance column.
            length = tc.get("length")
            if length is not None:
                pd.DataFrame(length).to_csv(
                    out / "trip_coherence_length.csv", index=False)
            trip_json = {
                "n_trips": tc["n_trips"],
                "mobility": tc["mobility"],
                "purpose": {k: v for k, v in pur.items()},
                "length": length,
                "differentiation": tc["differentiation"],
                "mobility_by_segment": tc["mobility_by_segment"].to_dict(orient="records"),
                "work_participation_by_segment":
                    tc["work_participation_by_segment"].to_dict(orient="records"),
                "trips_per_person_by_segment":
                    tc["trips_per_person_by_segment"].to_dict(orient="records"),
            }
            LOGGER.info(
                "Trip coherence: mobility %.1f%% (P36_1 %.1f%%, |d| %.1f pp); "
                "purpose SRMSE vs W1 %.3f",
                100 * tc["mobility"]["overall_rate"],
                100 * tc["mobility"]["target_rate"],
                100 * tc["mobility"]["abs_delta"], tc["purpose"]["srmse"])
            if length is not None:
                LOGGER.info(
                    "[trip-coherence] W12 mean trip length per purpose "
                    "(synthetic routed km vs MiD): %s",
                    ", ".join(f"{r['purpose']} {r['realised_km']:.1f}/"
                              f"{r['target_km']:.1f} (d {r['delta_km']:+.1f}km)"
                              for r in length))

            # P38.2 commute-distance bands per Kreis (additive validation):
            # band shares scored against the MiD per-Kreis distribution,
            # mittel_km carried descriptively only. Own try-block so a P38.2
            # failure never discards the W1/P36/W12 results above.
            try:
                if ("routed_distance" in frames.trips.columns
                        or "euclidean_distance" in frames.trips.columns):
                    persons_ars5 = persons_for_tc.merge(
                        geo[["household_id", "ars5"]],
                        on="household_id", how="left")
                    p38 = TC.p38_2_commute_coherence(
                        persons_ars5[["person_id", "ars5"]],
                        frames.trips, DATA_PATH)
                    p38.to_csv(
                        out / "trip_coherence_commute_bands.csv", index=False)
                    trip_json["commute_bands"] = p38.to_dict(orient="records")
                else:
                    LOGGER.info(
                        "P38.2 commute-band check skipped: trips carry neither "
                        "'routed_distance' nor 'euclidean_distance'.")
            except Exception:
                LOGGER.exception(
                    "P38.2 commute-band check failed; continuing without it.")
        except Exception:
            LOGGER.exception(
                "Trip-coherence check failed; continuing without it.")
            trip_json = None
    else:
        LOGGER.info(
            "No %strips.csv at the source; trip-coherence check skipped "
            "(it needs donor activity chains).", frames.prefix)

    # Per-Kreis SrV participation fit (issue #334). Deliberately its OWN
    # top-level block rather than a nested try inside the trip-coherence one:
    # the two analyses share only the trips frame, so an early trip-coherence
    # failure must not also discard the participation evidence. This is the call
    # site participation_fit.py never had -- without it the #224/#227
    # participation controls produce no routine fit report at all.
    participation_json = None
    if frames.trips is not None:
        try:
            participation = _participation_fit_report(
                frames.persons, geo, frames.trips, DATA_PATH)
            participation.to_csv(out / "participation_fit.csv", index=False)
            participation_json = participation.to_dict(orient="records")
            worst = participation.sort_values("abs_error", ascending=False).head(1)
            LOGGER.info(
                "Participation fit: %d (Kreis, purpose) cells, mean |error| %.2f pp, "
                "worst %s in %s at %.2f pp. FIT CHECK against the steering SrV targets "
                "for leisure/escort; work/education are no longer steered DIRECTLY (their "
                "all-persons controls default off since #368) but inherit the universe "
                "controls' SrV steering -- neither is independent validation "
                "(see _participation_fit_report).",
                len(participation), 100 * participation["abs_error"].mean(),
                worst["purpose"].iloc[0] if not worst.empty else "n/a",
                worst["ars5"].iloc[0] if not worst.empty else "n/a",
                100 * worst["abs_error"].iloc[0] if not worst.empty else float("nan"))
        except Exception:
            LOGGER.exception(
                "Participation fit failed; continuing without it.")
            participation_json = None
    else:
        LOGGER.info(
            "No %strips.csv at the source; participation fit skipped "
            "(it is derived from the realised trips).", frames.prefix)

    # Per-Kreis participation-UNIVERSE control fit (Plan B, issue #368):
    # work_by_employment / education_0_5 / education_6_17 / education_18plus.
    # Deliberately its OWN top-level try/except -- NOT nested inside the
    # purpose-participation block above -- so a source that lacks
    # 'employment_status' or 'age' (both required for these controls' universes
    # but not for the purpose-only participation_fit) fails only this block and
    # never discards the participation_fit evidence already produced.
    # Student entries (A3, ADR-0211): the student fit lists the entries of the stage's student
    # targets and is computed FIRST; when they include a student education entry, that entry
    # replaced education_18plus in the run, so its rows leave the universe fit below, but only when
    # the student fit that replaces them was computed.
    student_targets = None
    try:
        student_targets = _load_student_targets(ns)
    except Exception:
        LOGGER.exception("Reading the student targets failed; the student fit is skipped.")
    # Student entries (A3, ADR-0211): their OWN try block, so a source without P_TAET or a broken
    # targets file loses only this block's evidence.
    student_json = None
    if frames.trips is not None and student_targets is not None:
        try:
            # The status column P_TAET is not in persons.csv; the check table beside it holds it (issue #771).
            # Joined here only, so a table that does not belong to the persons costs this block and nothing else,
            # and the persons of the GeoPackage export stay as persons.csv has them.
            student_persons = PS.with_check_attributes(frames).persons
            student_fit = _student_participation_fit_report(
                student_persons, geo, frames.trips, student_targets)
            student_fit.to_csv(out / "student_participation_fit.csv", index=False)
            student_json = student_fit.to_dict(orient="records")
            if student_fit.empty:
                LOGGER.warning("Student participation fit produced NO (Kreis, control, category) "
                               "cells; check the 'age' and 'P_TAET' columns and the targets' Kreise.")
            else:
                worst = student_fit.sort_values("abs_error", ascending=False).head(1)
                LOGGER.info(
                    "Student participation fit (FIT CHECK against the steering targets, not "
                    "independent validation): %d (Kreis, control, category) cells, mean |error| "
                    "%.2f pp, worst %s/%s in %s at %.2f pp over %d person(s).",
                    len(student_fit), 100 * student_fit["abs_error"].mean(),
                    worst["control"].iloc[0], worst["category"].iloc[0], worst["ars5"].iloc[0],
                    100 * worst["abs_error"].iloc[0], int(worst["n_persons"].iloc[0]))
        except Exception:
            LOGGER.exception("Student participation fit failed; continuing without it.")
            student_json = None
    elif frames.trips is None:
        LOGGER.info("No %strips.csv at the source; student participation fit skipped "
                    "(it is derived from the realised trips).", frames.prefix)

    participation_universe_json = None
    # Rows of education_18plus left in the universe fit although the student entries replaced that
    # control in the run (the student fit could not be computed): they compare against a target that
    # did not steer this run. 0 when none (also when the run's student entries are unknown).
    education_18plus_kept_without_steering = 0
    if frames.trips is not None:
        try:
            participation_universe = _participation_universe_fit_report(
                frames.persons, geo, frames.trips, DATA_PATH)
            if student_targets is not None and set(student_targets["control"]) & _STUDENT_EDUCATION_ENTRIES:
                replaced = participation_universe["control"] == "education_18plus"
                if student_json:
                    LOGGER.info("Universe participation fit: %d education_18plus row(s) left out, the "
                                "student entries replace it (student_participation_fit.csv).",
                                int(replaced.sum()))
                    participation_universe = participation_universe[~replaced].reset_index(drop=True)
                else:
                    # The rows leave the report only for the fit that replaces them: without it the
                    # adults' education participation would have no row at all.
                    LOGGER.warning(
                        "Universe participation fit: %d education_18plus row(s) KEPT although the student "
                        "entries replaced that control in the run, because the student fit could not be "
                        "computed (see above); these rows compare against a target that did not steer "
                        "this run.", int(replaced.sum()))
                    education_18plus_kept_without_steering = int(replaced.sum())
            participation_universe.to_csv(out / "participation_universe_fit.csv", index=False)
            participation_universe_json = participation_universe.to_dict(orient="records")
            if participation_universe.empty:
                # Fix round 1, item 2: an all-non-numeric 'age' (or similarly broken
                # 'employment_status') column makes EVERY control's universe empty, so
                # realised_universe_participation already WARNs per control -- but the
                # summary below must not then log an uninformative "0 cells, mean |error|
                # nan pp" at INFO as though nothing were wrong.
                LOGGER.warning(
                    "Universe participation fit produced NO (Kreis, control, category) "
                    "cells; check whether the source's 'age'/'employment_status' columns "
                    "are present and hold recognised values (see the per-control WARNINGs "
                    "above, if any, for the specific cause).")
            else:
                worst = participation_universe.sort_values("abs_error", ascending=False).head(1)
                LOGGER.info(
                    "Universe participation fit (FIT CHECK against the steering targets, "
                    "not independent validation): %d (Kreis, control, category) cells, "
                    "mean |error| %.2f pp, worst %s/%s in %s at %.2f pp over %d person(s) "
                    "in that control's universe.",
                    len(participation_universe), 100 * participation_universe["abs_error"].mean(),
                    worst["control"].iloc[0], worst["category"].iloc[0], worst["ars5"].iloc[0],
                    100 * worst["abs_error"].iloc[0], int(worst["n_persons"].iloc[0]))
        except Exception:
            LOGGER.exception(
                "Universe participation fit failed; continuing without it.")
            participation_universe_json = None
            education_18plus_kept_without_steering = 0
    else:
        LOGGER.info(
            "No %strips.csv at the source; universe participation fit skipped "
            "(it is derived from the realised trips).", frames.prefix)

    # Feature B: vehicle age × economic-status validation panel.
    # Data-absent-safe: skips gracefully when vehicles is None or lacks columns.
    fleet_age_panel = FAS.build_panel(frames.vehicles, DATA_PATH)
    if not fleet_age_panel.empty:
        fleet_age_panel.to_csv(out / "fleet_age_status_panel.csv", index=False)

    # Fleet evaluation (Feature B + C): brand mix, powertrain, age×income, consistency.
    _fe_paths: dict = {}
    try:
        from braunschweig.analysis.population_validation import fleet_evaluation as FE
        _fe_paths = FE.build_fleet_evaluation(
            getattr(frames, "vehicles", None), out, DATA_PATH
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("fleet_evaluation skipped: %s", exc)

    geo_paths: dict = {}
    if ns.geo:
        home_geom = homes_geo[["household_id", "ars5", "commune_id", "geometry"]]
        persons_geo = frames.persons.merge(home_geom, on="household_id", how="left")
        persons_gdf = gpd.GeoDataFrame(persons_geo, geometry="geometry", crs=frames.homes.crs)
        households_geo = frames.households.merge(home_geom, on="household_id", how="left")
        households_gdf = gpd.GeoDataFrame(households_geo, geometry="geometry", crs=frames.homes.crs)
        vehicles_gdf = None
        if frames.vehicles is not None:
            # Export only the household FLEET vehicles to the explorer GPKG: the
            # eqasim per-person ROUTING vehicles (mode=='car', no fleet attributes)
            # would otherwise appear as ~49% nan rows in the vehicles layer.
            from braunschweig.analysis import fleet_filter as _ff
            fleet_veh = _ff.fleet_vehicles(frames.vehicles, context="geo_export")
            veh = _attach_home_geometry_to_vehicles(fleet_veh, frames.persons, home_geom)
            if veh is not None:
                vehicles_gdf = gpd.GeoDataFrame(veh, geometry="geometry", crs=frames.homes.crs)
        kreis_poly = kreise[["ars5", "geometry"]]
        gem_poly = spatial.load_gemeinden(frames.homes.crs)[["commune_id", "geometry"]]

        # Per-Kreis trip coherence (realised vs MiD W1/P36 + signed deltas), merged
        # onto the kreis_aggregat GPKG layer so the purpose/mobility gaps are
        # mappable next to the demographic deviations. Needs the home ars5 (on
        # persons_geo) and the donor trips; skipped loudly if either is absent.
        trip_coherence_kreis = None
        if frames.trips is not None:
            try:
                trip_coherence_kreis = TC.trip_coherence_by_kreis(
                    persons_geo[["person_id", "ars5"]], frames.trips, DATA_PATH)
                trip_coherence_kreis.to_csv(
                    out / "trip_coherence_by_kreis.csv", index=False)
            except Exception:
                LOGGER.exception(
                    "Per-Kreis trip coherence failed; GPKG kreis layer without it.")
                trip_coherence_kreis = None

        geo_paths = GE.write_geo_package(
            out_dir=out, persons=persons_gdf, households=households_gdf,
            vehicles=vehicles_gdf, gemeinde_poly=gem_poly, kreis_poly=kreis_poly,
            deviation_kreis=_deviation_wide(long, "kreis", "ars5"),
            deviation_gemeinde=_deviation_wide(long, "gemeinde", "commune_id"),
            trip_coherence_kreis=trip_coherence_kreis)

    report = {
        "label": label, "source_kind": frames.source_kind,
        "source_path": frames.source_path, "prefix": frames.prefix,
        "git_commit": _git_commit(),
        "n_persons": int(len(frames.persons)),
        "n_households": int(len(frames.households)),
        "n_vehicles": int(len(frames.vehicles)) if frames.vehicles is not None else 0,
        "control_coverage": coverage_json,
        "family_scores": fam.to_dict(orient="records"),
        "quality": quality.to_dict(orient="records"),
        "trip_coherence": trip_json,
        # Issue #334: FIT CHECK against the steering SrV targets for leisure/escort;
        # work/education are steered only indirectly since #368 -- neither is independent
        # validation. The per-purpose split is in _participation_fit_report's docstring.
        "participation_fit": participation_json,
        # Plan B, issue #368: FIT CHECK against the steering universe-control
        # targets (see _participation_universe_fit_report), not independent
        # validation.
        "participation_universe_fit": participation_universe_json,
        # A3 of the student design (ADR-0211): FIT CHECK of the student entries, which replace
        # education_18plus; None when the run has no student targets (logged as a WARNING).
        "student_participation_fit": student_json,
        # Count of education_18plus rows KEPT in participation_universe_fit although the student
        # entries replaced that control in the run (student fit not computed): those rows are not a
        # fit to a steering target. Exclude them from any mean over steered controls.
        "education_18plus_kept_without_steering": education_18plus_kept_without_steering,
        "geo_outputs": {k: str(v) for k, v in geo_paths.items()},
        "fleet_evaluation": _fe_paths,
        "minor_employment": minor_emp,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                     encoding="utf-8")

    md = [f"# Population validation - {label}", "",
          f"- Source: `{frames.source_path}` ({frames.source_kind})",
          f"- Git commit: `{report['git_commit']}`",
          f"- Persons: {report['n_persons']:,} | Households: {report['n_households']:,} "
          f"| Vehicles: {report['n_vehicles']:,}", "",
          *CV.coverage_markdown(coverage, len(frames.persons)),
          "## Headline quality by family", "",
          fam.to_string(index=False) if not fam.empty else "_no targets_", "",
          "## Interpretation", "", _interpretation_markdown(quality), ""]
    if minor_emp is not None:
        md += ["## Minor-employment plausibility (issue #96 guard)", "",
               f"- Employed share among under-{C.MINOR_MAX_AGE_YEARS + 1}s: "
               f"{100 * minor_emp['rate']:.2f}% "
               f"({minor_emp['n_employed']:,}/{minor_emp['n_minors']:,}), "
               f"bound {100 * minor_emp['max_rate']:.2f}% "
               f"-- {'EXCEEDED' if minor_emp['exceeded'] else 'ok'}", ""]
    if trip_json is not None:
        m = trip_json["mobility"]
        md += ["## Trip coherence (donor activity chains vs MiD)", "",
               f"- Mobility rate: {100 * m['overall_rate']:.1f}% "
               f"(MiD P36_1 {100 * m['target_rate']:.1f}%, "
               f"|delta| {100 * m['abs_delta']:.1f} pp)",
               f"- Purpose distribution SRMSE vs MiD W1 (4 scored purposes): "
               f"{trip_json['purpose']['srmse']:.3f}",
               f"- [KPI] work-trip participation gap employed - not-employed: "
               f"{trip_json['differentiation']['work_share_employed_gap_pp']:.1f} pp "
               f"(higher = matching gives employed persons commute diaries)", "",
               "Scored purpose shares (realised vs W1, re-normalised over the four "
               "unambiguous purposes):", ""]
        pur = trip_json["purpose"]
        for p in pur["target"]:
            md.append(f"  - {p}: {100 * pur['realized'].get(p, float('nan')):.1f}% vs "
                      f"{100 * pur['target'][p]:.1f}% "
                      f"(|delta| {pur['abs_delta_pp'][p]:.1f} pp)")
        length = trip_json.get("length")
        if length is not None:
            md += ["", "Mean trip length per purpose (synthetic routed km vs MiD "
                   "W12 mittel_km; synthetic straight-line x 1.3 detour factor, "
                   "four scored purposes work/education/shop/leisure):", ""]
            for r in length:
                md.append(f"  - {r['purpose']}: {r['realised_km']:.1f} km vs "
                          f"{r['target_km']:.1f} km "
                          f"(delta {r['delta_km']:+.1f} km, {100 * r['rel_delta']:+.1f}%)")
        md += ["", "_Modal split is not shown: the synthesis trips.csv carries no "
               "transport mode (written only by the MATSim mode-choice run), and "
               "donor-inherited modes would be French-biased - see step 3 (MiD "
               "donor) in the matching-optimization concept._", ""]
    (out / "summary.md").write_text("\n".join(md), encoding="utf-8")
    LOGGER.info("Wrote population validation to %s", out)
    return report


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s")
    run(_parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
