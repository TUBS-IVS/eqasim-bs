"""Data of the modeller pages "run" and "network and data quality" (German only).

Sources are run outputs of the archive (config, convergence and runtime tables, the stuck-agent outputs, the
SimWrapper export, the cordon analysis), the indicator stage report and committed validation artifacts with a
run manifest (the BASt count comparison). The comparisons with surveys are on the page "comparisons"
(``compare.py``). Convergence is labelled stability, never validation.

The definitions ledger sets the numbers one run reports for the same word next to each other, each with its
definition. Every row says how its definition is known: ``build`` (recomputed from the files at build time; a
statement that no longer holds stops the build: the residents, the stuck counts, the SimWrapper car share) or
``code`` (read in the producing code on 2026-12-18 and, for the termination indicator, recounted from the events;
recorded in the run manifest of the page build, not re-checked by the builder).
"""
from __future__ import annotations

import csv
import json
import logging
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

from braunschweig.analysis.atlas import inputs as _inputs
from braunschweig.analysis.atlas import views as _views
from braunschweig.indicators import archive_tables as _tables

LOGGER = logging.getLogger(__name__)

#: Archive folders scanned for empty (header-only) tables by the health board.
SCAN_FOLDERS = ("matsim_output/analysis", "analysis", "simwrapper")
#: Routing modules of a MATSim config (the name changed between MATSim versions).
_ROUTING_MODULES = ("routing", "planscalcroute")
_SECONDS_PER_HOUR = 3600.0
_KMH_PER_MS = 3.6
#: The MATSim application's stuck table labels its counts with these row names (first column).
MATSIM_STUCK_ROWS = ("Total mobile Agents", "Stuck Agents")
#: Tolerance (percentage points) when a ledger row's definition is recomputed from another file.
_LEDGER_TOLERANCE_PP = 0.01
#: Half a unit of the last decimal of the SQV in the verdict file: a station this close to the bound may be on either
#: side of it after rounding.
_SQV_ROUNDING = 0.0005
#: Every archive table the run and count pages read, beside the persons and links tables and the synthesis' metadata
#: file (digests in the provenance; a test compares the list with the files opened). The optional ones are absent in
#: archives without the SimWrapper export.
ARCHIVE_FILES = (
    "matsim_output/output_config.xml", "matsim_output/scorestats.csv", "matsim_output/modestats.csv",
    "matsim_output/stuck_analysis.csv", "matsim_output/stopwatch.csv", "matsim_output/eqasim_termination.csv",
    "matsim_output/traveldistancestats.csv", "matsim_output/analysis/population/stuck_agents.csv",
    "analysis/stuck/stuck_summary.json", "analysis/stuck/stuck_agents.csv", "analysis/cordon/gates.csv",
    "analysis/cordon/commuter_validation.csv", "analysis/analysis_suite_summary.json")
OPTIONAL_ARCHIVE_FILES = ("simwrapper/mode_share_final.csv", "simwrapper/overview_kpis.csv")


def read_config(path: Path) -> dict:
    """``{module: {param: value}}`` of a MATSim ``output_config.xml``, the replanning strategies and the
    teleported modes with their speed in km/h (``teleportedModeSpeed`` of the routing module)."""
    root = ET.parse(path).getroot()
    modules, strategies, teleported = {}, [], {}
    for module in root.findall("module"):
        name = module.get("name")
        modules[name] = {param.get("name"): param.get("value") for param in module.findall("param")}
        if name == "replanning":
            for parameterset in module.findall("parameterset"):
                if parameterset.get("type") == "strategysettings":
                    values = {p.get("name"): p.get("value") for p in parameterset.findall("param")}
                    strategies.append({"strategy": values.get("strategyName"), "weight": float(values.get("weight", 0)),
                                       "subpopulation": values.get("subpopulation")})
        if name in _ROUTING_MODULES:
            for parameterset in module.findall("parameterset"):
                if parameterset.get("type") == "teleportedModeParameters":
                    values = {p.get("name"): p.get("value") for p in parameterset.findall("param")}
                    speed = values.get("teleportedModeSpeed")
                    if values.get("mode") and speed not in (None, "null"):
                        teleported[values["mode"]] = float(speed) * _KMH_PER_MS
    return {"modules": modules, "strategies": strategies, "teleported_kmh": teleported}


def _csv(path: Path, sep: str = ",") -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing from the run archive")
    return pd.read_csv(path, sep=sep)


def _json(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing from the run archive")
    return json.loads(path.read_text(encoding="utf-8"))


def _meta_file(archive: Path) -> Path:
    files = sorted(Path(archive).glob("*_meta.json"))
    if len(files) != 1:
        raise ValueError(f"expected one *_meta.json in {archive}, found {[f.name for f in files]}")
    return files[0]


def archive_files(archive: Path) -> list:
    """Paths, relative to the archive, of every table the run and count pages read there."""
    return [*ARCHIVE_FILES, *[name for name in OPTIONAL_ARCHIVE_FILES if (Path(archive) / name).is_file()],
            _meta_file(archive).name]


def synthesis_meta(archive: Path) -> dict:
    """The fields of the synthesis' ``*_meta.json`` in the archive root, as written (exactly one file)."""
    path = _meta_file(archive)
    meta = json.loads(path.read_text(encoding="utf-8"))
    return {"file": path.name, "fields": [{"name": k, "value": str(v)} for k, v in meta.items()]}


def by_iteration(table: pd.DataFrame, column: str, iterations: list, name: str) -> pd.DataFrame:
    """The rows of one convergence table in the order of ``iterations`` (those of ``scorestats.csv``), matched by the
    iteration number. A table with other, missing or repeated iterations raises: a value would stand at the wrong
    iteration."""
    own = table[column].astype(int)
    if sorted(own) != sorted(iterations) or own.duplicated().any():
        raise ValueError(f"{name} holds {len(own)} rows for iterations {own.min()} to {own.max()}, scorestats.csv "
                         f"{len(iterations)} for {min(iterations)} to {max(iterations)}: the two do not name the same "
                         "iterations once each")
    return table.set_index(own).loc[iterations].reset_index(drop=True)


def runtime_per_iteration(stopwatch: pd.DataFrame) -> dict:
    """Minutes per iteration (whole iteration and mobsim) from ``stopwatch.csv``.

    The file repeats the column name ``iteration``: pandas reads the first as the iteration number and the
    last (``iteration.1``) as the duration of the whole iteration (HH:MM:SS); ``mobsim`` is the mobsim
    duration. An iteration without a duration is counted, not dropped silently."""
    total = pd.to_timedelta(stopwatch.iloc[:, -1], errors="coerce").dt.total_seconds() / 60.0
    mobsim = (pd.to_timedelta(stopwatch["mobsim"], errors="coerce").dt.total_seconds() / 60.0
              if "mobsim" in stopwatch.columns else pd.Series([math.nan] * len(stopwatch)))
    missing = int(total.isna().sum())
    if missing:
        LOGGER.warning("[atlas] stopwatch.csv: %d of %d iterations have no duration", missing, len(total))
    measured = missing < len(total)  # without any duration there is no median and no sum, not a run of 0 hours
    return {"iterations": stopwatch.iloc[:, 0].astype(int).tolist(),
            "total_min": [None if math.isnan(v) else round(v, 1) for v in total],
            "mobsim_min": [None if math.isnan(v) else round(v, 1) for v in mobsim],
            "missing": missing, "median_min": round(float(total.median()), 1) if measured else None,
            "sum_hours": round(float(total.sum()) / 60.0, 1) if measured else None}


def termination_by_mode(termination: pd.DataFrame, scores: pd.DataFrame, threshold: float) -> dict:
    """Last indicator and criterion value per tracked mode, the criterion against the threshold (stability), and
    the rows whose iteration label differs from the iteration of the same row in ``scorestats.csv`` (#772)."""
    modes = [c.split(":", 2)[2] for c in termination.columns if c.startswith("indicator:mode_share:")]
    last = termination.iloc[-1]
    per_mode = []
    for mode in modes:
        criterion = last.get(f"criterion:mode_share:{mode}")
        criterion = None if criterion is None or pd.isna(criterion) else float(criterion)
        per_mode.append({"mode": mode, "indicator_pct": round(float(last[f"indicator:mode_share:{mode}"]) * 100, 1),
                         "criterion": None if criterion is None else round(criterion, 6),
                         "below_threshold": criterion is not None and criterion < threshold})
    labels, iterations = termination["iteration"].astype(int).tolist(), scores["iteration"].astype(int).tolist()
    mismatched = sum(1 for a, b in zip(labels, iterations) if a != b) + abs(len(labels) - len(iterations))
    if mismatched:
        LOGGER.warning("[atlas] eqasim_termination.csv: %d rows carry another iteration label than scorestats.csv",
                       mismatched)
    return {"modes": per_mode, "threshold": threshold, "rows": len(labels), "mismatched_labels": mismatched,
            "last_label": labels[-1], "last_iteration": iterations[-1]}


def residents_ledger(matsim: Path, stage, stuck_summary: dict) -> dict:
    """The two resident counts of one run, recomputed from ``output_persons``.

    ``simulation``: persons without a subpopulation (the synthetic residents; ``stuck_summary.json`` counts
    them so). ``indicators``: those with ``isOutside`` false as well (``braunschweig.indicators.groups.
    resident_mask``). eqasim's PopulationCutter sets ``isOutside`` true for every person whose cut plan holds an
    ``outside`` activity, i.e. residents with a trip across the area border; the indicator stage leaves them
    out of every per-resident figure (a defect of its resident definition, reported on the run page)."""
    persons = pd.read_csv(matsim / _tables.PERSONS_FILE, sep=";", usecols=["person", "subpopulation", "isOutside"],
                          dtype=str, keep_default_na=False)
    no_subpopulation = persons["subpopulation"].str.strip() == ""
    inside = persons["isOutside"].str.lower() == "false"
    simulation, indicators = int(no_subpopulation.sum()), int((no_subpopulation & inside).sum())
    stated = int(stuck_summary["by_subpopulation"]["residents"]["n_persons"])
    if stated != simulation:
        raise ValueError(f"stuck_summary.json counts {stated} residents, output_persons holds {simulation} persons "
                         "without a subpopulation: the residents definition of the ledger no longer holds")
    if int(stage.report["counts"]["residents"]) != indicators:
        raise ValueError(f"the indicator stage counts {stage.report['counts']['residents']} residents, output_persons "
                         f"holds {indicators} without a subpopulation and with isOutside false")
    LOGGER.info("[atlas] residents: %d without a subpopulation, %d of them with isOutside false (indicator stage); "
                "%d residents with a trip across the area border are left out of the per-resident indicators",
                simulation, indicators, simulation - indicators)
    return {"simulation": simulation, "indicators": indicators, "excluded": simulation - indicators}


def _matsim_stuck_table(path: Path) -> dict:
    """The rows of the MATSim application's ``stuck_agents.csv`` (label, value, icon; no header)."""
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing from the run archive")
    with open(path, encoding="utf-8") as handle:
        rows = {row[0]: row[1] for row in csv.reader(handle) if len(row) >= 2}
    missing = [name for name in MATSIM_STUCK_ROWS if name not in rows]
    if missing:
        raise ValueError(f"{path} lacks the rows {missing}")
    return {name: int(float(rows[name])) for name in MATSIM_STUCK_ROWS}


def stuck_ledger(archive: Path, stuck_summary: dict, stuck_analysis: pd.DataFrame) -> dict:
    """The stuck counts of one run with what each counts, recomputed from the analysis suite's event table.

    ``events``: stuckAndAbort events of the final iteration (one per agent; ``stuck_summary.json`` and the last
    row of ``stuck_analysis.csv``). ``matsim``: the "Stuck Agents" row of the MATSim application's
    ``stuck_agents.csv``, which StuckAgentAnalysis fills with the number of DISTINCT LINKS of those events
    (``allStuckLinks.keySet().size()``; events without a link count as one link ``unknown``), not agents."""
    events = pd.read_csv(archive / "analysis" / "stuck" / "stuck_agents.csv", sep=";", dtype={"link": str})
    n_events, n_persons = len(events), int(events["person"].nunique())
    links = int(events["link"].fillna("unknown").astype(str).nunique())
    matsim = _matsim_stuck_table(archive / "matsim_output" / "analysis" / "population" / "stuck_agents.csv")
    if int(stuck_summary["n_stuck"]) != n_events:
        raise ValueError(f"stuck_summary.json counts {stuck_summary['n_stuck']} stuck events, its table {n_events}")
    if matsim["Stuck Agents"] != links:
        raise ValueError(f"MATSim's stuck_agents.csv reports {matsim['Stuck Agents']}, the stuck events lie on {links} "
                         "distinct links: the ledger's reading of that number no longer holds")
    last = int(stuck_analysis["count"].iloc[-1])
    return {"events": n_events, "persons": n_persons, "links": links, "matsim_stuck_row": matsim["Stuck Agents"],
            "matsim_mobile_agents": matsim["Total mobile Agents"], "stuck_analysis_last": last}


def car_share_ledger(archive: Path, stage, modestats: pd.DataFrame, termination: pd.DataFrame,
                     mid_rerun: dict | None, evidence: dict | None = None) -> list:
    """The car-driver shares the same run reports, each with its scope (rounded once to one decimal)."""
    last = modestats.iloc[-1]
    rows = [{"key": "pro.ledger.mb03", "value": round(stage.value("MB03", "car"), 1), "state": "defect_scope",
             "checked": "code"},
            {"key": "pro.ledger.modestats", "value": round(float(last["car"]) * 100, 1), "state": "ok", "checked": "code"}]
    final = archive / "simwrapper" / "mode_share_final.csv"
    if final.is_file():
        table = pd.read_csv(final)
        value = float(table.loc[table["mode"] == "car", "share_pct"].iloc[0])
        expected = 100.0 * float(last["car"]) / (1.0 - float(last.get("outside", 0.0)))
        if abs(value - expected) > _LEDGER_TOLERANCE_PP + 0.005:
            raise ValueError(f"simwrapper/mode_share_final.csv car {value} is not modestats without outside "
                             f"({expected:.3f}): the ledger's definition no longer holds")
        rows.append({"key": "pro.ledger.simwrapper", "value": round(value, 1), "state": "ok", "checked": "build"})
    else:
        # nothing to check without the file: no "recomputed by the build" beside "not present"
        rows.append({"key": "pro.ledger.simwrapper", "value": None, "state": "missing", "checked": None})
    rows.append({"key": "pro.ledger.termination",
                 "value": round(float(termination["indicator:mode_share:car"].iloc[-1]) * 100, 1), "state": "ok",
                 "checked": "events" if evidence and "termination_events" in evidence["checks"] else "code"})
    if mid_rerun and mid_rerun.get("mode_share_pct"):
        rows.append({"key": "pro.ledger.mid_rerun", "value": round(float(mid_rerun["mode_share_pct"]["car"]), 1),
                     "state": "ok", "checked": "code"})
    else:
        rows.append({"key": "pro.ledger.mid_rerun", "value": None, "state": "missing", "checked": None})
    return rows


def run_page(archive: Path, stage, run_record: dict, indicator_manifest: dict, views, mid_rerun: dict | None = None,
             residents: dict | None = None) -> tuple:
    matsim = archive / "matsim_output"
    config = read_config(matsim / "output_config.xml")
    modules = config["modules"]
    scores = _csv(matsim / "scorestats.csv", ";").sort_values("iteration", ignore_index=True)
    iterations = scores["iteration"].astype(int).tolist()
    modestats = by_iteration(_csv(matsim / "modestats.csv", ";"), "iteration", iterations, "modestats.csv")
    stuck = by_iteration(_csv(matsim / "stuck_analysis.csv", ";"), "iteration", iterations, "stuck_analysis.csv")
    stopwatch = _csv(matsim / "stopwatch.csv", ";")
    # its iteration labels are off by one (#772): read in file order, the mismatch is counted on the page
    termination = _csv(matsim / "eqasim_termination.csv", ";")
    distances = by_iteration(_csv(matsim / "traveldistancestats.csv", ";"), "ITERATION", iterations,
                             "traveldistancestats.csv")
    stuck_summary = _json(archive / "analysis" / "stuck" / "stuck_summary.json")
    runtime = runtime_per_iteration(stopwatch)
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
    ]
    for row in card:
        row["label_key"] = row["key"] + "_label"
    # the config of a run names the CRS of its coordinates, or not (#772): the mark stands only where it does not
    crs = modules["global"].get("coordinateSystem", "")
    card.append({"key": "pro.card.crs" if crs == views["projection"]["crs"] else "pro.card.crs_other",
                 "params": {"value": crs}, "label_key": "pro.card.crs_label"})
    strategies = [{**s, "subpopulation": "residents" if s["subpopulation"] in (None, "null") else s["subpopulation"]}
                  for s in config["strategies"]]
    missing_modes = [m for m in views["modes"] if m not in modestats.columns]
    if missing_modes:
        raise ValueError(f"modestats.csv has no column for the shown modes {missing_modes}")
    distance_column = next((c for c in distances.columns if "Trip distance" in c), None)
    if distance_column is None:
        raise ValueError(f"traveldistancestats.csv has no trip-distance column: {list(distances.columns)}")
    shown_modes = list(views["modes"])
    convergence = {
        "iterations": iterations,
        "score": [round(v, 2) for v in scores["avg_executed"].astype(float)],  # shown with 2 decimals
        "modes": {m: [round(v * 100, 1) for v in modestats[m].astype(float)] for m in shown_modes},  # % with 1 decimal
        "stuck": stuck["count"].astype(int).tolist(),
        "trip_km": [round(v / 1000.0, 2) for v in distances[distance_column].astype(float)],
    }
    threshold = float(termination_module.get("threshold"))
    # hand checks (bytecode, event recount) are named only for the run they were made on (views.yml ledger_evidence)
    evidence = next(({"manifest": e["manifest"], "checks": list(e["checks"])} for e in views.get("ledger_evidence") or []
                     if e["run_id"] == run_record["run_name"]), None)
    page = {"id": "run", "register": "pro", "card": card, "agents": agents, "strategies": strategies,
            "residents_indicators": int(stage.report["counts"]["residents"]),
            "synthesis": synthesis_meta(archive), "runtime": runtime, "convergence": convergence,
            "termination": termination_by_mode(termination, scores, threshold),
            "evidence": evidence,
            "ledger": {"residents": residents or residents_ledger(matsim, stage, stuck_summary),
                       "stuck": stuck_ledger(archive, stuck_summary, stuck),
                       "car": car_share_ledger(archive, stage, modestats, termination, mid_rerun, evidence),
                       "sample_size": float(modules["eqasim"]["sampleSize"])}}
    table = pd.DataFrame({"iteration": convergence["iterations"], "avg_executed_score": convergence["score"],
                          "stuck": convergence["stuck"], "mean_trip_km": convergence["trip_km"],
                          **{f"share_{m}_pct": v for m, v in convergence["modes"].items()}})
    runtime_table = pd.DataFrame({"iteration": runtime["iterations"], "iteration_minutes": runtime["total_min"],
                                  "mobsim_minutes": runtime["mobsim_min"]})
    table = table.merge(runtime_table, on="iteration", how="left")
    return page, table


def count_files(count_manifest: dict, run_id: str, views) -> list:
    """The two committed files of the count comparison, relative to the repository: the verdicts of this run (an
    artifact of the count manifest) and the station table of that manifest (``views.yml count_comparisons``)."""
    verdict = next((a for a in count_manifest.get("artifacts", []) if a.endswith(f"verdict_{run_id}.csv")), None)
    if verdict is None:
        raise ValueError(f"run manifest {count_manifest['id']} has no verdict artifact for {run_id}")
    return [verdict, _views.count_comparison(views, count_manifest["id"])["station_table"]]


def check_count_rule(verdict: pd.DataFrame, sqv_min: float, manifest_id: str) -> None:
    """Raise unless every verdict follows the rule the page names (pass when the SQV is at least ``sqv_min``).
    ``verdict``: the stations with a count; each needs an SQV and a verdict, or the rule was not applied to it."""
    sqv, passes = verdict["sqv"].astype(float), verdict["verdict"] == "pass"
    unjudged = verdict[sqv.isna() | ~verdict["verdict"].isin(("pass", "fail"))]
    if len(unjudged):
        raise ValueError(f"{manifest_id}: stations {unjudged['DZ_Nr'].tolist()[:5]} have a count but no SQV or no verdict")
    wrong = verdict[((sqv >= sqv_min) != passes) & ((sqv - sqv_min).abs() > _SQV_ROUNDING)]
    if len(wrong):
        raise ValueError(f"{manifest_id}: the verdicts of stations {wrong['DZ_Nr'].tolist()[:5]} do not follow the rule "
                         f"SQV >= {sqv_min} of views.yml count_comparisons; the page would name a wrong rule")


def counts_page(count_manifest: dict, run_id: str, projector, repo_root: Path, stage, archive: Path, views,
                sample_size: float) -> tuple:
    """BASt comparison of the committed count manifest, the cordon gates and the health board."""
    comparison = _views.count_comparison(views, count_manifest["id"])
    verdict_file, station_file = count_files(count_manifest, run_id, views)
    verdict = pd.read_csv(repo_root / verdict_file)
    stations = pd.read_csv(repo_root / station_file).set_index("DZ_Nr")
    # Stations without a count of the year get no verdict in the manifest; they are listed, not drawn.
    without_count = verdict[verdict["count_kfz"].isna()]
    verdict = verdict[verdict["count_kfz"].notna()]
    check_count_rule(verdict, comparison["sqv_min"], count_manifest["id"])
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
            "passes": sum(1 for row in rows if row["passes"]), "n": len(rows), "year": comparison["year"],
            "sqv_min": comparison["sqv_min"], "method_key": comparison["method_key"],
            "known_defects": _views.known_defects(views, run_id, "counts"),
            "without_count": [f"{r.DZ_Name} ({int(r.DZ_Nr)})" for r in without_count.itertuples()],
            "cordon": cordon(archive, projector, views["pro"]["cordon_top_gates"], sample_size),
            "health": health(stage, archive, views["pro"]["stuck_top_links"])}
    return page, pd.DataFrame(rows)


#: Entry kinds of gates.csv whose point IS a road gate: only those can be summed per gate. gates.csv groups agents by
#: entry point (cordon/validation.gate_flows) and keeps the first agent's gate_id per point, so the gate_id of a rail
#: station or a real origin outside does not name the gate of every agent there.
ROAD_GATE_KIND = "road_gate"


def cordon(archive: Path, projector, top: int, sample_size: float) -> dict:
    """In-commuters at the area border, at full-population scale (agents / sample size).

    * entries per road gate: the in-commuter agents entering at a road-gate point (``gates.csv``, direction ``ein``,
      kind ``road_gate``; one point per gate). Entries at rail stations, at real origins outside the area and rows
      without a gate_id cannot be put on one gate (the file groups by entry point and keeps the first agent's gate):
      they are counted apart, by kind. The BA gravity expectation per gate (``gate_volumes.csv``) distributes ALL
      in-commuters and is therefore not set against the road-gate entries;
    * the agents per origin district against the BA target (``commuter_validation.csv``, direction ``ein`` like the
      entries: ``n_scaled`` against ``n_target``; generated from that target, so agreement is built in). ``n_scaled``
      must be ``n`` / sample size.
      When the file carries ``workplace_visitors`` (reporting days on: ``n`` is the registered stock of external
      workers, the visitors are that day's agents), both are reported and labelled.
    """
    folder = archive / "analysis" / "cordon"
    entries = _csv(folder / "gates.csv")
    validation = _csv(folder / "commuter_validation.csv")
    scale = 1.0 / sample_size
    inbound = entries[entries["direction"] == "ein"]
    outbound_origins = int((validation["direction"] != "ein").sum())
    validation = validation[validation["direction"] == "ein"]
    has_gate = inbound["gate_id"].notna() & (inbound["gate_id"].astype(str).str.strip() != "")
    road = inbound[(inbound["entry_kind"] == ROAD_GATE_KIND) & has_gate]
    points = road.groupby("gate_id")[["entry_x", "entry_y"]].nunique()
    if (points > 1).any().any():
        raise ValueError("gates.csv: a road gate has more than one entry point; the per-gate sum would mix points")
    gates = []
    for gate_id, frame in sorted(road.groupby("gate_id"), key=lambda item: -item[1]["n"].sum()):
        x, y = projector.xy(float(frame["entry_x"].iloc[0]), float(frame["entry_y"].iloc[0]))
        gates.append({"gate": str(gate_id), "entries": int(round(float(frame["n"].sum()) * scale)), "x": x, "y": y})
    apart = inbound.drop(road.index)
    not_on_gate = {str(k): int(round(float(n) * scale)) for k, n in apart.groupby("entry_kind")["n"].sum().items()}
    without_gate_id = int(round(float(inbound.loc[~has_gate, "n"].sum()) * scale))
    total = float(inbound["n"].sum())
    by_mode = {m: round(100.0 * float(n) / total, 1) for m, n in inbound.groupby("mode")["n"].sum().items()} if total else {}
    by_kind = {k: int(round(float(n) * scale)) for k, n in inbound.groupby("entry_kind")["n"].sum().items()}
    if len(validation) and ((validation["n"] * scale - validation["n_scaled"]).abs() > 0.5).any():
        raise ValueError("commuter_validation.csv: n_scaled is not n / sample size; the file comes from another run")
    stock = "workplace_visitors" in validation.columns
    deviation = (validation["n_scaled"] - validation["n_target"]).abs()
    LOGGER.info("[atlas] cordon: %d in-commuter entries (scaled), %d at %d road gates, apart: %s, without gate_id %d; "
                "commuter_validation n is %s, %d rows of another direction left out", int(round(total * scale)),
                sum(g["entries"] for g in gates), len(gates), not_on_gate, without_gate_id,
                "the registered stock" if stock else "the agents", outbound_origins)
    return {"gates": gates, "top": top, "n_gates": len(gates), "entries_total": int(round(total * scale)),
            "road_gate_entries": sum(g["entries"] for g in gates), "not_on_gate": not_on_gate,
            "without_gate_id": without_gate_id, "mode_pct": by_mode, "entry_kinds": by_kind,
            "origins": int(len(validation)), "agents_scaled": int(validation["n_scaled"].sum()),
            "target": int(validation["n_target"].sum()), "max_abs_dev": int(deviation.max()) if len(validation) else 0,
            "stock": stock, "visitors_scaled": int(round(float(validation["workplace_visitors"].sum()) * scale))
            if stock else None, "sample_size": sample_size}


def health(stage, archive: Path, top_links: int) -> dict:
    """Defect finder: empty tables, blank KPI cells, stuck agents (by mode, hour, link), stage counts, coverage."""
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
    stuck_summary = _json(archive / "analysis" / "stuck" / "stuck_summary.json")
    stuck = [{"subpopulation": name, "persons": block["n_persons"], "stuck": block["n_stuck"],
              "share_pct": round(block["share_stuck"] * 100, 3), "by_mode": block["by_mode"]}
             for name, block in stuck_summary["by_subpopulation"].items()]
    events = pd.read_csv(archive / "analysis" / "stuck" / "stuck_agents.csv", sep=";", dtype={"link": str})
    hours = (events["time"].astype(float) // _SECONDS_PER_HOUR).astype(int)
    by_hour = {int(h): int(n) for h, n in hours.value_counts().sort_index().items()}
    links = events["link"].fillna("unknown").value_counts()
    by_link = [{"link": str(link), "stuck": int(n)} for link, n in links.head(top_links).items()]
    by_mode = {str(m): int(n) for m, n in events["leg_mode"].fillna("none").value_counts().items()}
    suite = _json(archive / "analysis" / "analysis_suite_summary.json")
    kpis = archive / "simwrapper" / "overview_kpis.csv"
    blank_kpis = None
    if kpis.is_file():
        table = pd.read_csv(kpis)
        blank_kpis = [str(m) for m, v in zip(table["metric"], table["value"]) if pd.isna(v)]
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
    coverage = stage.report["coverage"]
    by_status = {status: list(ids) for status, ids in (coverage.get("by_status") or {}).items()}
    return {"checked_tables": checked, "empty": empty, "missing_folders": missing_folders, "stuck": stuck,
            "stuck_by_hour": by_hour, "stuck_by_link": by_link, "stuck_links_total": int(len(links)),
            "stuck_by_mode": by_mode, "blank_kpis": blank_kpis,
            "suite": {"ran": suite.get("ran", []), "skipped": suite.get("skipped", []), "failed": suite.get("failed", [])},
            "stage_counts": stage_counts, "coverage": len(coverage.get("produced", [])), "coverage_by_status": by_status}
