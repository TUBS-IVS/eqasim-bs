"""Per-run metric computation: eqasim/MATSim outputs + spatial breakdowns.

This module holds ``metrics_eqasim`` and ``metrics_matsim`` -- the two
functions that turn a run's eqasim CSV output and MATSim
``simulation_output/`` into the KPI dictionaries assembled by
``build_dashboard.assemble_run_record`` -- plus ``_find_sim_output`` and
``_detect_sample_rate``, moved verbatim from ``build_dashboard.py``.

``metrics_matsim`` calls a cluster of VG250/per-Kreis spatial helpers
(``_load_zgb_kreise``, ``metrics_time_of_day``, ``metrics_per_kreis``,
``metrics_od_matrix``) that live in the sibling module ``spatial_metrics.py``
(extracted from this module in a later split step, together with
``_ensure_vg250``/``_classify_points`` and the constants used exclusively by
that cluster: ``ZGB_ARS5``, ``VG250_ZIP``, ``VG250_CACHE``). ``REPO_ROOT`` and
``DASHBOARD_DIR`` moved with them, since building ``VG250_ZIP``/``VG250_CACHE``
was their only remaining use in this module.

``_safe_read_csv`` and ``_to_km_bands`` are imported from the sibling module
``mid_reference.py`` (their owner after an earlier split step); this module
never imports ``build_dashboard`` back.

``build_dashboard.py`` re-exports every name below so existing callers of
``build_dashboard.<name>`` keep working unchanged.

This module must not import ``build_dashboard`` -- that would create an
import cycle between the facade and this module.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from braunschweig.analysis.dashboard.mid_reference import _safe_read_csv
from braunschweig.analysis.dashboard.mid_reference import _to_km_bands
from braunschweig.analysis.dashboard.spatial_metrics import _load_zgb_kreise
from braunschweig.analysis.dashboard.spatial_metrics import metrics_od_matrix
from braunschweig.analysis.dashboard.spatial_metrics import metrics_per_kreis
from braunschweig.analysis.dashboard.spatial_metrics import metrics_time_of_day
from braunschweig.analysis.loop_trip_distances import LoopTripAlignmentError
from braunschweig.analysis.loop_trip_distances import apply_loop_trip_distances
from braunschweig.analysis.matsim_archive import EQASIM_TRIPS_FILE_NAMES
from braunschweig.analysis.matsim_archive import eqasim_trips_missing_reason
from braunschweig.analysis.matsim_archive import find_eqasim_trips_file

logger = logging.getLogger(__name__)

#: The companion of MATSim's traveldistancestats.csv that eqasim-java-bs writes (#679,
#: org.eqasim.braunschweig.analysis.LoopTripDistanceStatsListener): the same columns, with the zero-length loop trips
#: at their survey diary length.
LOOP_COUNTED_TRAVEL_DISTANCE_FILE = "traveldistancestats_loops_counted.csv"

#: ``status`` of the ``loop_trips`` block of ``metrics_matsim``: the loop-trip correction was applied; the run has no
#: loop table (switch ``secondary_loop_zero_displacement`` off, or an output from before the change; ``available``
#: False); the loop table exists but does not line up with the simulated trips, so nothing was corrected and the
#: block carries the counts and the ``caveat`` the HTML and SimWrapper dashboards show next to the km metrics.
LOOP_CORRECTION_APPLIED = "applied"
LOOP_CORRECTION_NO_LOOP_TABLE = "no_loop_table"
LOOP_CORRECTION_MISALIGNED = "misaligned"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _find_sim_output(cache_root: Path) -> Path | None:
    """Locate the MATSim simulation output under ``cache_root``.

    Accepts two layouts (#354): a directory that itself IS a simulation output
    -- e.g. the ``<output_path>/matsim_output`` archive written by
    ``matsim.output``, recognised by ``output_events.xml.gz`` or an eqasim trip
    table (``EQASIM_TRIPS_FILE_NAMES``) -- or the historical synpp cache root
    containing ``matsim.simulation.run__*.cache/simulation_output/``.
    """
    for sentinel in ("output_events.xml.gz",) + EQASIM_TRIPS_FILE_NAMES:
        if (cache_root / sentinel).exists():
            return cache_root
    for d in cache_root.glob("matsim.simulation.run__*.cache"):
        cand = d / "simulation_output"
        if cand.exists():
            return cand
    return None


# ---------------------------------------------------------------------------
# eqasim output metrics
# ---------------------------------------------------------------------------


def metrics_eqasim(output_dir: Path, sample_rate: float | None) -> dict[str, Any]:
    out: dict[str, Any] = {"available": False}

    persons_p = next(output_dir.glob("*_persons.csv"), None)
    trips_p = next(output_dir.glob("*_trips.csv"), None)
    hh_p = next(output_dir.glob("*_households.csv"), None)
    acts_p = next(output_dir.glob("*_activities.csv"), None)
    if persons_p is None or trips_p is None:
        return out

    persons = pd.read_csv(persons_p, sep=";")
    trips = pd.read_csv(trips_p, sep=";")

    out["available"] = True
    out["n_persons"] = int(len(persons))
    out["n_households"] = int(persons["household_id"].nunique())
    out["n_trips"] = int(len(trips))
    out["sample_rate"] = sample_rate
    if hh_p is not None:
        out["n_households"] = int(sum(1 for _ in open(hh_p, encoding="utf-8")) - 1)
    if acts_p is not None:
        out["n_activities"] = int(sum(1 for _ in open(acts_p, encoding="utf-8")) - 1)

    # demographics
    out["mean_age"] = float(persons["age"].mean())
    out["share_employed_pct"] = float(persons["employed"].mean() * 100)
    out["share_license_pct"] = float(persons["has_driving_license"].mean() * 100)
    out["share_pt_sub_pct"] = float(persons["has_pt_subscription"].mean() * 100)
    out["share_female_pct"] = float((persons["sex"] == "female").mean() * 100)
    out["share_urban_pct"] = float(persons["is_urban_resident"].mean() * 100)

    # trip purposes
    pur = trips["following_purpose"].value_counts(normalize=True) * 100
    out["trip_purpose_pct"] = {k: float(round(v, 2)) for k, v in pur.items()}

    # trips per person
    out["trips_per_person"] = float(round(len(trips) / max(len(persons), 1), 2))
    return out


# ---------------------------------------------------------------------------
# MATSim simulation_output metrics
# ---------------------------------------------------------------------------


def _mode_share_pct(trips: pd.DataFrame) -> dict[str, float]:
    """Mode share in percent (2 decimals) over ``trips``; empty dict for no trips."""
    share = trips["mode"].value_counts(normalize=True) * 100
    return {k: float(round(v, 2)) for k, v in share.items()}


def _commute_block(trips: pd.DataFrame) -> dict[str, Any] | None:
    """Commute KPIs of the trips whose destination purpose is ``work`` (needs a ``km`` column).

    Returns ``None`` when ``trips`` holds no work trip.
    """
    com = trips[trips["following_purpose"] == "work"]
    if not len(com):
        return None
    return {
        "n_trips": int(len(com)),
        "mean_km": float(round(com["km"].mean(), 2)),
        "median_km": float(round(com["km"].median(), 2)),
        "p95_km": float(round(com["km"].quantile(0.95), 2)),
        "dist_pct": _to_km_bands(com["km"].values),
        "mode_share_pct": _mode_share_pct(com),
    }


def metrics_matsim(sim_output: Path, stuck_summary_path: Path | None = None,
                   loop_trips: pd.DataFrame | None = None) -> dict[str, Any]:
    """MATSim-side run metrics of the output directory ``sim_output``.

    ``stuck_summary_path`` optionally names the ``stuck_summary.json`` the analysis suite already wrote
    (``<output_path>/analysis/stuck/``); it is reused for the ``stuck`` block when newer than the events file.

    ``loop_trips`` is the loop table of the synthesis trips file (``read_loop_trips``): the survey diary length of the
    zero-length loop trips (#679). It replaces their 0 m in the eqasim trip table's ``routed_distance`` (a path length,
    kind ``"path"``) before any km metric is computed; the correction report is the ``loop_trips`` block, whose
    ``status`` is one of ``LOOP_CORRECTION_APPLIED``, ``LOOP_CORRECTION_NO_LOOP_TABLE`` (``available: False``) and
    ``LOOP_CORRECTION_MISALIGNED`` (no trip corrected; counts and ``caveat`` in the block).
    """
    out: dict[str, Any] = {"available": False}
    if sim_output is None or not sim_output.exists():
        return out
    out["available"] = True

    # modestats — share per iteration
    ms = _safe_read_csv(sim_output / "modestats.csv", sep=";")
    if ms is not None and len(ms):
        modes = [c for c in ms.columns if c != "iteration"]
        # Exclude the cordon "outside" pseudo-mode and renormalise the per-iteration
        # shares over the real modes, so the reported modal split sums to 100% for
        # trips inside the study area. No-op when the cordon is off ("outside" absent).
        real_modes = [m for m in modes if m != "outside"]
        if "outside" in modes and real_modes:
            ms = ms.copy()
            row_sums = ms[real_modes].sum(axis=1).replace(0, 1.0)
            for m in real_modes:
                ms[m] = ms[m] / row_sums
            modes = real_modes
        last = ms.iloc[-1]
        first = ms.iloc[0]
        out["modes"] = modes
        out["mode_share_pct_iter0"] = {m: float(round(first[m] * 100, 2)) for m in modes}
        out["mode_share_pct_final"] = {m: float(round(last[m] * 100, 2)) for m in modes}
        out["mode_share_evolution"] = {
            "iterations": [int(x) for x in ms["iteration"].tolist()],
            **{m: [float(round(v * 100, 3)) for v in ms[m].tolist()] for m in modes},
        }
        out["last_iteration"] = int(last["iteration"])

    # scorestats — convergence
    ss = _safe_read_csv(sim_output / "scorestats.csv", sep=";")
    if ss is not None and len(ss):
        out["score_evolution"] = {
            "iterations": [int(x) for x in ss["iteration"].tolist()],
            "avg_executed": [float(round(v, 3)) for v in ss["avg_executed"].tolist()],
            "avg_best": [float(round(v, 3)) for v in ss["avg_best"].tolist()],
            "avg_worst": [float(round(v, 3)) for v in ss["avg_worst"].tolist()],
        }
        out["score_final"] = float(round(ss.iloc[-1]["avg_executed"], 3))

    # avg leg/trip distance evolution. MATSim's own traveldistancestats.csv counts the zero-length loop trips (#679)
    # with 0 m; eqasim-java-bs writes the same columns with their survey diary length next to it
    # (LOOP_COUNTED_TRAVEL_DISTANCE_FILE), which is used when the run has it; distance_evolution_source names the file.
    tds = _safe_read_csv(sim_output / LOOP_COUNTED_TRAVEL_DISTANCE_FILE, sep=";")
    source = LOOP_COUNTED_TRAVEL_DISTANCE_FILE
    if tds is None or not len(tds):
        tds = _safe_read_csv(sim_output / "traveldistancestats.csv", sep=";")
        source = "traveldistancestats.csv"
    if tds is not None and len(tds):
        cols = {c.strip().lower(): c for c in tds.columns}
        leg_col = cols.get("avg. average leg distance") or list(tds.columns)[1]
        trip_col = cols.get("avg. average trip distance") or list(tds.columns)[2]
        out["distance_evolution_source"] = source
        out["distance_evolution"] = {
            "iterations": [int(x) for x in tds["ITERATION"].tolist()],
            "avg_leg_km": [float(round(v / 1000, 3)) for v in tds[leg_col].tolist()],
            "avg_trip_km": [float(round(v / 1000, 3)) for v in tds[trip_col].tolist()],
        }
        out["avg_trip_km_final"] = float(round(tds.iloc[-1][trip_col] / 1000, 2))
        out["avg_leg_km_final"] = float(round(tds.iloc[-1][leg_col] / 1000, 2))

    # eqasim_trips — distance distribution + per-mode mean km, per-purpose mean km. The table feeds the
    # distance, time-of-day, per-Kreis, OD and quality blocks (and the SimWrapper tabs built on them):
    # its absence is named at WARNING and recorded, never an empty block that reads like a zero.
    trips_path = find_eqasim_trips_file(sim_output)
    et = None
    if trips_path is None:
        out["eqasim_trips_missing"] = eqasim_trips_missing_reason(sim_output)
    else:
        et = pd.read_csv(trips_path, sep=";")
        out["eqasim_trips_source"] = trips_path.name
        logger.info("[dashboard] read %d trips from %s", len(et), trips_path)
        if not len(et):
            out["eqasim_trips_missing"] = f"eqasim trip table {trips_path} holds no trips"
    if "eqasim_trips_missing" in out:
        logger.warning("[dashboard] %s -- distance, time-of-day, per-Kreis, OD and quality blocks skipped",
                       out["eqasim_trips_missing"])
    if et is not None and len(et):
        from braunschweig.analysis.freight_filter import drop_freight_agents
        et = drop_freight_agents(et, label="dashboard")
        et = et[et["routed_distance"].notna()].copy()
        # Drop cordon out-of-scope legs: "outside" is not a real transport mode but
        # the eqasim marker for the portion of a trip beyond the cordon (set by the
        # scenario cutter). Excluding it keeps the modal split / distance KPIs about
        # the real modes used inside the study area. No-op when the cordon is off.
        et = et[et["mode"] != "outside"].copy()
        et["km"] = et["routed_distance"].astype(float) / 1000.0
        # Loop trips are 0 m in the model; use their survey diary length for every km metric below.
        # When the loop table's trip indices do not line up with the simulated trips (the guard refuses to
        # overwrite real distances), the km metrics are reported WITHOUT the correction instead of losing the whole
        # run record (decided in PR #764 on the first production read; observed counts: run manifest
        # docs/runs/loop-key-alignment-prod100-cold-20261205-2026-12-10.yml; open cause: issue #774). That state is recorded with its counts and a caveat that both dashboards show next to the km
        # metrics and the MiD distance comparison built on them.
        try:
            et, out["loop_trips"] = apply_loop_trip_distances(
                et, loop_trips, key_columns=("person_id", "person_trip_id"), distance_column="km",
                distance_unit="km", metric_kind="path", crow_fly_column="euclidean_distance", crow_fly_unit="m")
            out["loop_trips"]["status"] = (LOOP_CORRECTION_APPLIED if out["loop_trips"]["available"]
                                           else LOOP_CORRECTION_NO_LOOP_TABLE)
        except LoopTripAlignmentError as exc:
            out["loop_trips"] = _misaligned_loop_block(exc)
            logger.warning("[dashboard] %s Guard: %s", out["loop_trips"]["caveat"], exc)

        # Cross-boundary trips (eqasim-bs#442): a portal stay of a resident or an in-commuter's home
        # is an "outside" activity. They are reported as an ADDITIVE category (``cross_boundary``) next
        # to an ``in_region`` view; every pre-#442 key below keeps its definition (all trips after the
        # pseudo-mode drop above), so the MiD comparisons built on ``commute`` do not change.
        missing_purpose_columns = [c for c in ("preceding_purpose", "following_purpose") if c not in et.columns]
        if missing_purpose_columns:
            logger.warning(
                "[dashboard] the eqasim trip table lacks %s -- cross_boundary and in_region blocks skipped "
                "(cross-boundary trips cannot be identified)", missing_purpose_columns)
        else:
            touches_outside = (et["preceding_purpose"] == "outside") | (et["following_purpose"] == "outside")
            cross = et[touches_outside]
            inside = et[~touches_outside]
            out["cross_boundary"] = {
                "n_trips": int(len(cross)),
                "share_pct": float(round(100.0 * len(cross) / max(len(et), 1), 2)),
                "mode_share_pct": _mode_share_pct(cross),
                "mean_km": float(round(cross["km"].mean(), 2)) if len(cross) else None,
            }
            out["in_region"] = {
                "n_trips": int(len(inside)),
                "mode_share_pct": _mode_share_pct(inside),
                "mean_trip_km": float(round(inside["km"].mean(), 2)) if len(inside) else None,
                "median_trip_km": float(round(inside["km"].median(), 2)) if len(inside) else None,
                "commute": _commute_block(inside),
            }
            logger.info(
                "[dashboard] cross-boundary trips (touch an outside activity): %d of %d (%.2f%%); "
                "in_region block uses the remaining %d",
                len(cross), len(et), out["cross_boundary"]["share_pct"], len(inside))

        # Overall distance distribution (all trips)
        out["all_trip_dist_pct"] = _to_km_bands(et["km"].values)
        out["mean_trip_km"] = float(round(et["km"].mean(), 2))
        out["median_trip_km"] = float(round(et["km"].median(), 2))

        # mode share by # trips (final iteration of MATSim, aggregated trips)
        sh = et["mode"].value_counts(normalize=True) * 100
        out["sim_trip_mode_share_pct"] = {k: float(round(v, 2)) for k, v in sh.items()}

        # Per-mode mean distance (km)
        per_mode_mean = et.groupby("mode")["km"].mean().round(2).to_dict()
        out["mean_km_by_mode"] = {k: float(v) for k, v in per_mode_mean.items()}

        # Per-mode distance distribution (for stacked chart)
        out["dist_pct_by_mode"] = {}
        for mode, sub in et.groupby("mode"):
            out["dist_pct_by_mode"][mode] = _to_km_bands(sub["km"].values)

        # Commute = trips with destination = work
        commute = _commute_block(et)
        if commute is not None:
            out["commute"] = commute

        # Per-purpose mean km
        out["mean_km_by_purpose"] = {
            k: float(round(v, 2))
            for k, v in et.groupby("following_purpose")["km"].mean().items()
        }

        # --- new feature blocks ----------------------------------------
        try:
            out["time_of_day"] = metrics_time_of_day(et)
        except Exception as exc:  # pragma: no cover - defensive
            out["time_of_day_error"] = str(exc)

        kreise = _load_zgb_kreise()
        if kreise is not None:
            try:
                out["per_kreis_sim"] = metrics_per_kreis(et, kreise)
            except Exception as exc:  # pragma: no cover
                out["per_kreis_sim_error"] = str(exc)
            try:
                out["od_matrix"] = metrics_od_matrix(et, kreise)
            except Exception as exc:  # pragma: no cover
                out["od_matrix_error"] = str(exc)
        else:
            out["per_kreis_sim_error"] = "VG250 not available"

    # Iteration timing from stopwatch (minutes per iter)
    sw = _safe_read_csv(sim_output / "stopwatch.csv", sep=";")
    if sw is not None and "iteration" in sw.columns:
        # Last column "iteration" is the duration HH:MM:SS
        last_col = list(sw.columns)[-1]
        durations = []
        for v in sw[last_col].astype(str):
            m = re.match(r"^(\d+):(\d+):(\d+)$", v)
            if m:
                h, mm, ss = (int(x) for x in m.groups())
                durations.append(h * 60 + mm + ss / 60.0)
        if durations:
            out["iter_minutes"] = [round(x, 2) for x in durations]
            out["mean_iter_minutes"] = float(round(np.mean(durations), 2))
            out["total_minutes"] = float(round(np.sum(durations), 1))

    # eqasim_termination presence -> early convergence
    out["terminated_early"] = (sim_output / "eqasim_termination.csv").exists()

    # Stuck agents of the final iteration (eqasim-bs#443, ADR-0146): an additive block, independent of the
    # modestats / eqasim_trips blocks above; its absence is named, never silently empty.
    out["stuck"] = _stuck_block(sim_output, stuck_summary_path)

    return out


def _stuck_block(sim_output: Path, stuck_summary_path: Path | None) -> dict[str, Any]:
    """The ``stuck`` block: the analysis suite's summary when it is fresh, else computed; never raises.

    A failure of the stuck analysis (a missing input, a persons file without ``subpopulation``, a truncated events
    file, ...) is logged at WARNING with the exception text and recorded as ``available: False`` with its reason,
    so the remaining metrics of the run are never lost to it.
    """
    from braunschweig.analysis import stuck_agents as _stuck
    try:
        precomputed = _stuck.reusable_stuck_summary(sim_output, stuck_summary_path)
        if precomputed is not None:
            logger.info("[dashboard] stuck block reused from %s (newer than output_events.xml.gz)",
                        stuck_summary_path)
            return precomputed
        logger.info("[dashboard] stuck block computed from the events of %s", sim_output)
        return _stuck.stuck_summary(sim_output)
    except Exception as exc:  # noqa: BLE001 - recorded with its reason; the other metrics must survive
        logger.warning("[dashboard] stuck block not available for %s: %s: %s", sim_output, type(exc).__name__, exc)
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _misaligned_loop_block(exc: LoopTripAlignmentError) -> dict[str, Any]:
    """The ``loop_trips`` block when the loop table does not line up with the simulated trips (nothing corrected).

    ``available`` stays True (the loop table exists; False means "no loop table"). ``uncorrected`` counts the true
    zero-length loop trips with a diary length that keep the model's 0 m, ``uncorrected_diary_km`` their summed diary
    length (km): a LOWER BOUND of what the km metrics lack, because the loop trips the misaligned rows stand for keep
    0 m too and cannot be located. ``misaligned_diary_km`` is the diary length (km) of those rows. ``caveat`` is the
    sentence the HTML and SimWrapper dashboards render.
    """
    caveat = (
        f"Loop-trip correction NOT applied: {exc.misaligned:,} of {exc.matched:,} matched loop-table trips have a "
        f"non-zero model distance (the loop table does not line up with the simulated trips), so at least "
        f"{exc.uncorrected:,} loop trips ({exc.uncorrected_diary_km:,.0f} km of survey diary length) count with the "
        f"model's 0 m in every km metric of the eqasim trip table (mean trip, commute and per-Kreis distances, "
        f"distance by mode and purpose) and in the MiD distance comparison built on them. The loop trips behind the "
        f"{exc.misaligned:,} misaligned rows ({exc.misaligned_diary_km:,.0f} km of diary length) keep 0 m as well "
        f"and are not in these figures.")
    return {
        "available": True,
        "status": LOOP_CORRECTION_MISALIGNED,
        "loop_table_trips": exc.loop_table_trips,
        "matched": exc.matched,
        "misaligned": exc.misaligned,
        "uncorrected": exc.uncorrected,
        "uncorrected_diary_km": round(exc.uncorrected_diary_km, 3),
        "misaligned_diary_km": round(exc.misaligned_diary_km, 3),
        "reason": str(exc),
        "caveat": caveat,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _detect_sample_rate(output_dir: Path) -> float | None:
    name = output_dir.name
    m = re.search(r"_(\d+)pct", name)
    if m:
        return int(m.group(1)) / 100.0
    if name.endswith("output_bs"):
        return 0.01
    return None
