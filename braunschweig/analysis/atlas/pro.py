"""Data of the two modeller pages (German only): "run and demand" and "network and defects".

Sources are run outputs of the archive (convergence tables, the analysis suite's validation outputs,
the stuck-agent summary), the indicator stage report and committed validation artifacts with a run
manifest (the BASt count comparison). Every comparison carries its ROLE as its own output states it:
``model`` (no reference), ``fit`` (the model was built or calibrated on the reference, agreement
is expected), ``partial`` (a stage reads the reference only in part, e.g. blended with another source)
or ``independent`` (no stage reads the reference). Deviations are shown as numbers; no
pass/fail mark is drawn unless the rule is committed (the BASt rule of #693 is pre-registered in its
run manifest). Convergence is labelled stability, never validation.
"""
from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

from braunschweig.analysis import spatial as _spatial
from braunschweig.analysis.atlas import inputs as _inputs

LOGGER = logging.getLogger(__name__)

#: Plan-structure metrics of the SrV comparison shown on the page (segment ``all``).
PLAN_METRICS = ("trips_per_person", "mobility_rate", "trips_per_mobile_person", "tours_per_mobile",
                "participation_work", "participation_education", "participation_shop", "participation_leisure",
                "purpose_share_work", "purpose_share_education", "purpose_share_shop", "purpose_share_leisure",
                "purpose_share_other", "purpose_share_escort")
#: Archive folders scanned for empty (header-only) tables by the health board.
SCAN_FOLDERS = ("matsim_output/analysis", "analysis", "simwrapper")


def read_config(path: Path) -> dict:
    """``{module: {param: value}}`` of a MATSim ``output_config.xml`` plus the replanning strategies."""
    root = ET.parse(path).getroot()
    modules, strategies = {}, []
    for module in root.findall("module"):
        name = module.get("name")
        modules[name] = {param.get("name"): param.get("value") for param in module.findall("param")}
        if name == "replanning":
            for parameterset in module.findall("parameterset"):
                if parameterset.get("type") == "strategysettings":
                    values = {p.get("name"): p.get("value") for p in parameterset.findall("param")}
                    strategies.append({"strategy": values.get("strategyName"), "weight": float(values.get("weight", 0)),
                                       "subpopulation": values.get("subpopulation")})
    return {"modules": modules, "strategies": strategies}


def _csv(path: Path, sep: str = ",") -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing from the run archive")
    return pd.read_csv(path, sep=sep)


def run_page(archive: Path, stage, run_record: dict, indicator_manifest: dict, views) -> tuple:
    matsim = archive / "matsim_output"
    config = read_config(matsim / "output_config.xml")
    modules = config["modules"]
    scores = _csv(matsim / "scorestats.csv", ";")
    modestats = _csv(matsim / "modestats.csv", ";")
    stuck = _csv(matsim / "stuck_analysis.csv", ";")
    stopwatch = _csv(matsim / "stopwatch.csv", ";")
    termination = _csv(matsim / "eqasim_termination.csv", ";")
    stuck_summary = json.loads((archive / "analysis" / "stuck" / "stuck_summary.json").read_text(encoding="utf-8"))
    # stopwatch.csv repeats the column name "iteration": the first is the iteration number, the last the
    # duration of the whole iteration (HH:MM:SS).
    iteration_seconds = pd.to_timedelta(stopwatch.iloc[:, -1].dropna()).dt.total_seconds()
    last_iteration = int(scores["iteration"].max())
    agents = {name: int(block["n_persons"]) for name, block in stuck_summary["by_subpopulation"].items()}
    termination_module = modules["eqasim:termination"]
    card = [
        {"key": "pro.card.run", "params": {"value": run_record["run_name"]}},
        {"key": "pro.card.sim_commit", "params": {"bs": run_record["commits"].get("eqasim-bs", "")[:8],
                                                  "java": (run_record["commits"].get("eqasim-java-bs") or "")[:8]}},
        {"key": "pro.card.indicator_run", "params": {"id": indicator_manifest["id"],
                                                     "commit": indicator_manifest["repository"]["commit"]}},
        {"key": "pro.card.scaling", "params": {"sample": modules["eqasim"]["sampleSize"],
                                               "flow": modules["qsim"]["flowCapacityFactor"],
                                               "storage": modules["qsim"]["storageCapacityFactor"]}},
        {"key": "pro.card.iterations", "params": {"ran": last_iteration, "max": modules["controller"]["lastIteration"]}},
        {"key": "pro.card.termination", "params": {"threshold": termination_module.get("threshold"),
                                                   "horizon": termination_module.get("horizon"),
                                                   "smoothing": termination_module.get("smoothing")}},
        {"key": "pro.card.pt_engine", "params": {"flag": modules["eqasim"].get("useScheduleBasedTransport")}},
        {"key": "pro.card.day_end", "params": {"value": modules["qsim"].get("endTime", "")}},
        {"key": "pro.card.runtime", "params": {"median": round(iteration_seconds.median() / 60),
                                               "last": round(iteration_seconds.iloc[-1] / 60)}},
        {"key": "pro.card.crs", "params": {"value": modules["global"].get("coordinateSystem", "")}},
    ]
    for row in card:
        row["label_key"] = row["key"] + "_label"
    strategies = [{**s, "subpopulation": "residents" if s["subpopulation"] in (None, "null") else s["subpopulation"]}
                  for s in config["strategies"]]
    missing_modes = [m for m in views["modes"] if m not in modestats.columns]
    if missing_modes:
        raise ValueError(f"modestats.csv has no column for the shown modes {missing_modes}")
    shown_modes = list(views["modes"])
    convergence = {
        "iterations": scores["iteration"].astype(int).tolist(),
        "score": [round(v, 2) for v in scores["avg_executed"].astype(float)],  # shown with 2 decimals
        "modes": {m: [round(v * 100, 1) for v in modestats[m].astype(float)] for m in shown_modes},  # % with 1 decimal
        "stuck": stuck["count"].astype(int).tolist(),
        "termination_rows": int(len(termination)),
        "termination_last_label": int(termination["iteration"].iloc[-1]),
    }
    page = {"id": "run", "register": "pro", "card": card, "agents": agents, "strategies": strategies,
            "residents_indicators": int(stage.report["counts"]["residents"]),
            "convergence": convergence, "comparisons": comparisons(archive, views),
            "ledger": ledger(stage, modestats, termination)}
    table = pd.DataFrame({"iteration": convergence["iterations"], "avg_executed_score": convergence["score"],
                          "stuck": convergence["stuck"], **{f"share_{m}_pct": v for m, v in convergence["modes"].items()}})
    return page, table


def comparisons(archive: Path, views) -> dict:
    """The validation outputs of the analysis suite in the archive, each with its role."""
    analysis = archive / "analysis"
    headline = _csv(analysis / "plan_structure_vs_srv" / "headline.csv")
    headline = headline[(headline["segment"] == "all") & headline["metric"].isin(PLAN_METRICS)]
    missing = sorted(set(PLAN_METRICS) - set(headline["metric"]))
    if missing or headline["metric"].duplicated().any():
        raise ValueError(f"plan_structure_vs_srv/headline.csv: metrics missing {missing} or duplicated in segment all")
    plan = [_plan_row(r.metric, float(r.model), float(r.srv), float(r.delta_pp)) for r in headline.itertuples()]
    order = {metric: index for index, metric in enumerate(PLAN_METRICS)}
    plan.sort(key=lambda row: order[row["metric"]])
    departures = _csv(analysis / "departure_time_vs_srv" / "comparison.csv")
    departures = departures[(departures["segment"] == "all") & (departures["purpose"] == "all")
                            & (departures["position"] == "all")].sort_values("bin_15min")
    emd = _csv(analysis / "departure_time_vs_srv" / "emd.csv")
    emd_all = emd[(emd["segment"] == "all") & (emd["purpose"] == "all") & (emd["position"] == "all")]
    if len(emd_all) != 1 or departures.empty:
        raise ValueError("departure_time_vs_srv: expected one EMD row and a profile for segment/purpose/position all")
    by_kreis = {}
    for name, file, model_column, reference_column, delta_column in (
            ("commute_km", "commute_mean_vs_p13.csv", "mean_synthetic_km", "mean_mid_km", "delta_km"),
            ("licence_pct", "license_vs_p17_1.csv", "synthetic_pct", "mid_pct", "delta_pp"),
            ("employment_pct", "employment_vs_p9.csv", "synthetic_pct", "mid_pct", "delta_pp")):
        frame = _csv(analysis / "mid_validation" / file, ",")
        frame["ars5"] = frame["ars5"].astype(str).str.zfill(5)
        unknown = sorted(set(frame["ars5"]) - set(_spatial.ZGB8))
        if unknown:
            raise ValueError(f"mid_validation/{file}: rows {unknown} are not districts of the study area")
        # the deviation as the validation output wrote it, not recomputed on the page
        by_kreis[name] = [{"kreis": r.ars5, "model": round(float(getattr(r, model_column)), 1),
                           "reference": round(float(getattr(r, reference_column)), 1),
                           "delta": round(float(getattr(r, delta_column)), 1)}
                          for r in frame.itertuples()]
    report = json.loads((analysis / "mid_validation" / "report.json").read_text(encoding="utf-8"))
    return {
        # No stage reads the SrV plan-structure table, but the day-absence draw of the synthesis targets SrV
        # absence rates, and mobility rate, trips per person and participation depend on it: conservatively
        # a calibration target (ADR-0271 D6).
        "plan": {"rows": plan, "role": "fit", "reference": "SrV 2023 (srv2023_plan_structure_reference.csv)",
                 "model_side": "synthesis_plans"},
        "departures": {"bins": departures["bin_15min"].astype(int).tolist(),
                       "model": [round(v * 100, 3) for v in departures["share_model"]],
                       "reference": [round(v * 100, 3) for v in departures["share_srv_derounded"]],
                       "emd": round(float(emd_all["emd_vs_derounded"].iloc[0]), 4),
                       "role": "fit", "model_side": "synthesis_plans"},
        "commute_km": {"rows": by_kreis["commute_km"], "role": "fit", "reference": "MiD 2023 P13",
                       "model_side": "synthesis_plans"},
        "licence_pct": {"rows": by_kreis["licence_pct"], "role": "fit", "reference": "MiD 2023 P17.1",
                        "model_side": "synthetic_population"},
        # popsim steers employment per district with a blended MiD P9 x SrV target (kreis_attribute_control);
        # the population validation records it as partially independent: so is the label here
        "employment_pct": {"rows": by_kreis["employment_pct"], "role": "partial", "reference": "MiD 2023 P9",
                           "model_side": "synthetic_population"},
        "commute_mode_empty": not report.get("mode_share_commute_vs_p12_1"),
    }


#: Plan metrics that are shares (shown in percent with one decimal, deviation in percentage points).
def _is_share(metric: str) -> bool:
    return metric == "mobility_rate" or metric.startswith(("participation_", "purpose_share_", "share_"))


def _plan_row(metric: str, model: float, reference: float, delta: float) -> dict:
    """One plan-structure row rounded once, to exactly what the page shows."""
    if _is_share(metric):
        return {"metric": metric, "share": True, "model": round(model * 100, 1), "reference": round(reference * 100, 1),
                "delta": round(delta, 1)}
    return {"metric": metric, "share": False, "model": round(model, 2), "reference": round(reference, 2),
            "delta": round(delta, 2)}


def ledger(stage, modestats: pd.DataFrame, termination: pd.DataFrame) -> list:
    """One quantity, several definitions: the car shares the same run reports, each with its scope."""
    return [
        {"key": "pro.ledger.mb03", "value": round(stage.value("MB03", "car"), 1)},
        {"key": "pro.ledger.modestats", "value": round(float(modestats["car"].iloc[-1]) * 100, 1)},
        {"key": "pro.ledger.termination", "value": round(float(termination["indicator:mode_share:car"].iloc[-1]) * 100, 1)},
    ]


def counts_page(count_manifest: dict, run_id: str, projector, repo_root: Path, stage, archive: Path) -> tuple:
    """BASt comparison of the committed count manifest, the health board and the population fit."""
    artifact = next((a for a in count_manifest.get("artifacts", []) if a.endswith(f"verdict_{run_id}.csv")), None)
    if artifact is None:
        raise ValueError(f"run manifest {count_manifest['id']} has no verdict artifact for {run_id}")
    verdict = pd.read_csv(repo_root / artifact)
    stations = pd.read_csv(repo_root / "eqasim-data" / "data" / "braunschweig" / "counts" / "bast_dz_2024_study_area.csv")
    stations = stations.set_index("DZ_Nr")
    # Stations without a count of the year get no verdict in the manifest; they are listed, not drawn.
    without_count = verdict[verdict["count_kfz"].isna()]
    verdict = verdict[verdict["count_kfz"].notna()]
    rows = []
    for r in verdict.itertuples():
        if r.DZ_Nr not in stations.index:
            raise ValueError(f"station {r.DZ_Nr} of the verdict is not in the committed station table")
        x, y = projector.xy(float(stations.at[r.DZ_Nr, "Koor_UTM32_E"]), float(stations.at[r.DZ_Nr, "Koor_UTM32_N"]))
        rows.append({"id": int(r.DZ_Nr), "name": r.DZ_Name, "road": r.road, "count": int(r.count_kfz),
                     "model": int(r.model_kfz), "relative_pct": float(r.relative_difference_pct), "sqv": float(r.sqv),
                     "passes": r.verdict == "pass", "x": x, "y": y,
                     "count_sv_share": float(r.count_sv_share_pct), "model_sv_share": float(r.model_sv_share_pct)})
    rows.sort(key=lambda row: (row["road"], row["relative_pct"]))
    page = {"id": "counts", "register": "pro", "manifest": count_manifest["id"], "stations": rows,
            "passes": sum(1 for row in rows if row["passes"]), "n": len(rows),
            "without_count": [f"{r.DZ_Name} ({int(r.DZ_Nr)})" for r in without_count.itertuples()],
            "health": health(stage, archive), "population": population_fit(archive)}
    return page, pd.DataFrame(rows)


def health(stage, archive: Path) -> dict:
    """Defect finder: empty tables, stuck agents, departures after midnight, fallbacks the stage reports."""
    # Header-only tables and missing folders are two findings, kept and counted apart.
    empty, missing_folders, checked = [], [], 0
    for folder in SCAN_FOLDERS:
        root = archive / folder
        if not root.is_dir():
            missing_folders.append(folder)
            continue
        for path in sorted(root.rglob("*.csv")) + sorted(root.rglob("*.csv.gz")):
            checked += 1
            if len(_inputs.head_lines(path)) < 2:
                empty.append({"path": path.relative_to(archive).as_posix(), "state": "header_only"})
    stuck_summary = json.loads((archive / "analysis" / "stuck" / "stuck_summary.json").read_text(encoding="utf-8"))
    stuck = [{"subpopulation": name, "persons": block["n_persons"], "stuck": block["n_stuck"],
              "share_pct": round(block["share_stuck"] * 100, 3), "by_mode": block["by_mode"]}
             for name, block in stuck_summary["by_subpopulation"].items()]
    suite = json.loads((archive / "analysis" / "analysis_suite_summary.json").read_text(encoding="utf-8"))
    counts = stage.report["counts"]
    stage_counts = [
        {"key": "pro.health.homes_activities", "value": counts["homes_from_activities"],
         "of": counts["residents"]},
        {"key": "pro.health.homes_plan", "value": counts["homes_from_plan_first_activity"], "of": counts["residents"]},
        {"key": "pro.health.homes_missing", "value": counts["residents_without_home"], "of": counts["residents"]},
        {"key": "pro.health.homes_outside", "value": counts["resident homes_outside_municipalities"],
         "of": counts["resident homes_total"]},
        {"key": "pro.health.links_outside", "value": counts["links_outside_municipalities"], "of": counts["links_total"]},
        {"key": "pro.health.workplaces_outside", "value": counts["workplaces_outside_municipalities"],
         "of": counts["workplaces_total"]},
        {"key": "pro.health.after_midnight", "value": counts["mb18_departures_after_24h"],
         "of": counts["mb18_resident_trips"]},
        {"key": "pro.health.low_sample", "value": stage.report["low_sample_rows"], "of": stage.report["rows"]},
    ]
    for row in stage_counts:
        row["share_pct"] = round(100.0 * row["value"] / row["of"], 2) if row["of"] else 0.0
    return {"checked_tables": checked, "empty": empty, "missing_folders": missing_folders, "stuck": stuck,
            "suite": {"ran": suite.get("ran", []), "skipped": suite.get("skipped", []), "failed": suite.get("failed", [])},
            "stage_counts": stage_counts, "coverage": len(stage.report["coverage"].get("produced", []))}


def population_fit(archive: Path) -> list:
    """Control fit of PopulationSim and of the population validation (SRMSE, mean absolute deviation)."""
    rows = []
    for source, folder in (("PopulationSim", "popsim_validation"), ("Population", "population_validation")):
        frame = _csv(archive / "analysis" / folder / "quality_summary.csv")
        for r in frame.itertuples():
            rows.append({"source": source, "control": r.control, "family": r.family, "independence": r.independence,
                         "cells": int(r.n_cells), "srmse": round(float(r.srmse), 4),
                         "mean_abs_delta_pp": round(float(r.mean_abs_delta_pp), 2)})
    return rows
