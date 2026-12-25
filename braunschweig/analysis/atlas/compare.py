"""Data of the modeller page "comparisons" (German only): every comparison of the run with a committed reference,
grouped by question, each with its ROLE.

Roles (ADR-0273 D6), from the output itself or the Data Registry, the more conservative one when unclear:
``model`` (no reference), ``fit`` (the model was built or calibrated on the reference, or a synthesis stage reads
it: agreement is expected, not evidence), ``partial`` (a stage reads the reference only in part, e.g. blended
with another source) or ``independent`` (no stage reads the reference). Deviations are shown as the analysis
wrote them; no pass/fail mark unless the rule is pre-registered by the analysis itself (the SrV distance rule of
``srv_distance_validation``, whose parameters its provenance records). Sources: the analysis suite's outputs in
the archive and, for the commute mode against MiD P12_1, a rerun of ``braunschweig.analysis.run_mid_validation``
with the simulated trips (its own run manifest); without that rerun the comparison is a named gap.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pandas as pd

from braunschweig.analysis import spatial as _spatial

LOGGER = logging.getLogger(__name__)

#: Plan-structure metrics of the SrV comparison shown on the page (segment ``all``).
PLAN_METRICS = ("trips_per_person", "mobility_rate", "trips_per_mobile_person", "tours_per_mobile",
                "participation_work", "participation_education", "participation_shop", "participation_leisure",
                "purpose_share_work", "purpose_share_education", "purpose_share_shop", "purpose_share_leisure",
                "purpose_share_other", "purpose_share_escort")
#: Region rows the analyses write beside the eight districts (kept apart, never mistaken for a district).
REGION_CODES = ("zgb", "03ZGB")
#: Metrics of the VerBindungen summary shown (the file's other rows are in the page CSV through this list only).
VERBINDUNGEN_METRICS = ("weighted_tvd", "band_emd", "intra_cell_share_model", "intra_cell_share_reference",
                        "margin_srmse", "margin_pearson_r", "n_origins_compared", "unassigned_person_share",
                        "censored_model_share")
_DISTANCE_GROUP = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+)|\+)\s*$")
#: Every archive table this page reads (digests in the provenance; a test compares the list with the files opened).
ARCHIVE_FILES = (
    "analysis/plan_structure_vs_srv/headline.csv", "analysis/departure_time_vs_srv/comparison.csv",
    "analysis/departure_time_vs_srv/emd.csv", "analysis/commute_day_state_phase_a/work_participation_by_kreis.csv",
    "analysis/mid_validation/commute_mean_vs_p13.csv", "analysis/mid_validation/commute_bands_vs_p13.csv",
    "analysis/mid_validation/license_vs_p17_1.csv", "analysis/mid_validation/employment_vs_p9.csv",
    "analysis/mid_validation/education_distance_vs_t43.csv", "analysis/srv_distance_validation/commute_by_kreis.csv",
    "analysis/srv_distance_validation/education_by_kreis_level.csv", "analysis/srv_distance_validation/decisions.json",
    "analysis/srv_distance_validation/provenance.json", "analysis/verbindungen/verbindungen_validation_summary.csv",
    "analysis/popsim_validation/quality_summary.csv", "analysis/population_validation/quality_summary.csv",
    "analysis/students_vs_srv/student_level_by_kreis.csv", "integerizer_quality/error_by_kreis.csv",
    "matsim_output/analysis/population/mode_share.csv")


def _csv(path: Path, **kwargs) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing from the run archive")
    return pd.read_csv(path, **kwargs)


def _kreis(code) -> str:
    return str(code).split(".")[0].zfill(5)


def _check_districts(codes, label: str) -> None:
    unknown = sorted(set(codes) - set(_spatial.ZGB8))
    if unknown:
        raise ValueError(f"{label}: rows {unknown} are not districts of the study area")


def _num(value, decimals: int):
    return None if value is None or pd.isna(value) else round(float(value), decimals)


def _count(value):
    return None if value is None or pd.isna(value) else int(value)


def plan_rows(analysis: Path) -> list:
    headline = _csv(analysis / "plan_structure_vs_srv" / "headline.csv")
    headline = headline[(headline["segment"] == "all") & headline["metric"].isin(PLAN_METRICS)]
    missing = sorted(set(PLAN_METRICS) - set(headline["metric"]))
    if missing or headline["metric"].duplicated().any():
        raise ValueError(f"plan_structure_vs_srv/headline.csv: metrics missing {missing} or duplicated in segment all")
    plan = [_plan_row(r.metric, float(r.model), float(r.srv), float(r.delta_pp)) for r in headline.itertuples()]
    order = {metric: index for index, metric in enumerate(PLAN_METRICS)}
    return sorted(plan, key=lambda row: order[row["metric"]])


def _is_share(metric: str) -> bool:
    return metric == "mobility_rate" or metric.startswith(("participation_", "purpose_share_", "share_"))


def _plan_row(metric: str, model: float, reference: float, delta: float) -> dict:
    """One plan-structure row rounded once, to exactly what the page shows."""
    if _is_share(metric):
        return {"metric": metric, "share": True, "model": round(model * 100, 1), "reference": round(reference * 100, 1),
                "delta": round(delta, 1)}
    return {"metric": metric, "share": False, "model": round(model, 2), "reference": round(reference, 2),
            "delta": round(delta, 2)}


def departures(analysis: Path) -> dict:
    table = _csv(analysis / "departure_time_vs_srv" / "comparison.csv")
    table = table[(table["segment"] == "all") & (table["purpose"] == "all") & (table["position"] == "all")]
    table = table.sort_values("bin_15min")
    emd = _csv(analysis / "departure_time_vs_srv" / "emd.csv")
    emd_all = emd[(emd["segment"] == "all") & (emd["purpose"] == "all") & (emd["position"] == "all")]
    if len(emd_all) != 1 or table.empty:
        raise ValueError("departure_time_vs_srv: expected one EMD row and a profile for segment/purpose/position all")
    return {"bins": table["bin_15min"].astype(int).tolist(),
            "model": [round(v * 100, 3) for v in table["share_model"]],
            "reference": [round(v * 100, 3) for v in table["share_srv_derounded"]],
            "emd": round(float(emd_all["emd_vs_derounded"].iloc[0]), 4)}


def by_kreis(analysis: Path, file: str, model_column: str, reference_column: str, delta_column: str) -> list:
    frame = _csv(analysis / "mid_validation" / file)
    frame["ars5"] = frame["ars5"].map(_kreis)
    _check_districts(frame["ars5"], f"mid_validation/{file}")
    # the deviation as the validation output wrote it, not recomputed on the page
    return [{"kreis": r.ars5, "model": round(float(getattr(r, model_column)), 1),
             "reference": round(float(getattr(r, reference_column)), 1),
             "delta": round(float(getattr(r, delta_column)), 1)} for r in frame.itertuples()]


def work_participation(analysis: Path) -> dict:
    """Share of employed persons with a work trip per district, synthesis against SrV 2023 (as the analysis wrote
    it); districts without an SrV value (Wolfsburg is not surveyed) are listed, not drawn."""
    frame = _csv(analysis / "commute_day_state_phase_a" / "work_participation_by_kreis.csv")
    frame["code"] = frame["code"].astype(str)
    districts = frame[~frame["code"].isin(REGION_CODES)].copy()
    districts["code"] = districts["code"].map(_kreis)
    _check_districts(districts["code"], "work_participation_by_kreis.csv")
    rows, without = [], []
    for r in districts.itertuples():
        if pd.isna(r.srv_share_work_trip):
            without.append(r.code)
            continue
        rows.append({"kreis": r.code, "model": round(float(r.share_work_trip) * 100, 1),
                     "reference": round(float(r.srv_share_work_trip) * 100, 1), "delta": round(float(r.delta_work_trip_pp), 1)})
    region = frame[frame["code"].isin(REGION_CODES)]
    whole = None
    if len(region) == 1:
        r = region.iloc[0]
        whole = {"model": round(float(r["share_work_trip"]) * 100, 1),
                 "reference": round(float(r["srv_share_work_trip"]) * 100, 1), "delta": round(float(r["delta_work_trip_pp"]), 1)}
    return {"rows": rows, "without_reference": without, "region": whole}


def commute_bands(analysis: Path) -> dict:
    """Commute distance bands per district, synthesis against MiD P13 (shares in % as the analysis wrote them)."""
    frame = _csv(analysis / "mid_validation" / "commute_bands_vs_p13.csv")
    frame["ars5"] = frame["ars5"].map(_kreis)
    _check_districts(frame["ars5"], "commute_bands_vs_p13.csv")
    bands = list(dict.fromkeys(frame["band"]))
    by_kreis_rows = {}
    for kreis, rows in frame.groupby("ars5", sort=True):
        if list(rows["band"]) != bands:
            raise ValueError(f"commute_bands_vs_p13.csv: district {kreis} has bands {list(rows['band'])}, expected {bands}")
        by_kreis_rows[kreis] = {"model": [round(float(v), 1) for v in rows["synthetic_pct"]],
                                "reference": [round(float(v), 1) for v in rows["mid_pct"]]}
    return {"bands": bands, "kreise": by_kreis_rows}


def srv_commute(analysis: Path) -> dict:
    """SrV commute distance per district (scope all): EMD against the noise floor and the classification of the
    analysis' pre-registered rule (parameters from its provenance), plus the decision it recorded."""
    folder = analysis / "srv_distance_validation"
    frame = _csv(folder / "commute_by_kreis.csv")
    frame = frame[frame["scope"] == "all"].copy()
    frame["code"] = frame["code"].astype(str)
    districts = frame[~frame["code"].isin(REGION_CODES)].copy()
    districts["code"] = districts["code"].map(_kreis)
    _check_districts(districts["code"], "srv_distance_validation/commute_by_kreis.csv")
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    provenance = json.loads((folder / "provenance.json").read_text(encoding="utf-8"))
    parameters = provenance.get("parameters", {})
    # a cell without a comparison carries no EMD (no_reference: no usable target, source none, also no noise
    # floor; no_model: a target but no model persons, the target's noise floor kept): a dash, never a number
    rows = [{"kreis": r.code, "emd": _num(r.emd, 3), "noise_floor": _num(r.noise_floor, 3),
             "classification": str(r.classification), "source": str(r.source),
             "n_reference": _count(r.n_reference_persons)}
            for r in districts.itertuples()]
    region = frame[frame["code"].isin(REGION_CODES)]
    whole = None
    if len(region) == 1:
        r = region.iloc[0]
        whole = {"emd": _num(r["emd"], 3), "noise_floor": _num(r["noise_floor"], 3),
                 "classification": str(r["classification"]), "n_reference": _count(r["n_reference_persons"])}
    decision = decisions.get("work", {}).get("all", {})
    # district codes zero-filled, the region cell named "region" (the page names it "whole area")
    gaps = ["region" if str(code) in REGION_CODES else _kreis(code) for code in decision.get("gap_codes", [])]
    _check_districts([g for g in gaps if g != "region"], "srv_distance_validation/decisions.json")
    return {"rows": rows, "region": whole, "emd_threshold": parameters.get("emd_threshold"),
            "min_persons": parameters.get("min_persons"), "build": decision.get("build"), "gap_codes": gaps}


def education_t43(analysis: Path) -> list:
    frame = _csv(analysis / "mid_validation" / "education_distance_vs_t43.csv")
    return [{"rs7": str(int(r.regiostar7)), "level": str(r.level), "pupils": int(r.n_pupils),
             "model": round(float(r.mean_synthetic_km), 2), "reference": round(float(r.target_km), 2),
             "delta": round(float(r.delta_km), 2)} for r in frame.itertuples()]


def education_srv(analysis: Path) -> list:
    """SrV education distance per school level: the region cell (EMD, noise floor, classification) and how many
    district cells the analysis classified as a gap."""
    frame = _csv(analysis / "srv_distance_validation" / "education_by_kreis_level.csv")
    frame["code"] = frame["code"].astype(str)
    rows = []
    for level, cells in frame.groupby("education_level", sort=False):
        region = cells[cells["code"].isin(REGION_CODES)]
        districts = cells[~cells["code"].isin(REGION_CODES)]
        if len(region) != 1:
            raise ValueError(f"education_by_kreis_level.csv: level {level} has {len(region)} region rows")
        r = region.iloc[0]
        rows.append({"level": str(level), "emd": _num(r["emd"], 3), "noise_floor": _num(r["noise_floor"], 3),
                     "classification": str(r["classification"]), "n_reference": _count(r["n_reference_persons"]),
                     "district_gaps": int((districts["classification"] == "gap").sum()), "districts": int(len(districts))})
    return rows


#: reference_role of the VerBindungen summary (the analysis writes fit when the OD was calibrated to it) -> page role
VERBINDUNGEN_ROLES = {"fit": "fit", "independent": "independent"}


def verbindungen(analysis: Path) -> dict:
    """Summary of the VerBindungen OD check; the role is the one its own ``reference_role`` row states."""
    path = analysis / "verbindungen" / "verbindungen_validation_summary.csv"
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing from the run archive")
    table = pd.read_csv(path, comment="#")
    values = dict(zip(table["metric"].astype(str), table["value"]))
    stated = str(values.get("reference_role", "")).strip().lower()
    if stated not in VERBINDUNGEN_ROLES:
        raise ValueError(f"{path}: reference_role {stated!r} is none of {sorted(VERBINDUNGEN_ROLES)}")
    role = VERBINDUNGEN_ROLES[stated]
    missing = [m for m in VERBINDUNGEN_METRICS if m not in values]
    if missing:
        raise ValueError(f"{path}: metrics {missing} are missing")
    # counts (n_*) are whole numbers; every other metric is a share, distance or coefficient shown with 3 decimals
    return {"role": role, "metrics": [{"metric": m, "value": round(float(values[m]), 0 if m.startswith("n_") else 3),
                                       "decimals": 0 if m.startswith("n_") else 3} for m in VERBINDUNGEN_METRICS]}


def _distance_group_bounds(label: str) -> tuple:
    match = _DISTANCE_GROUP.match(str(label))
    if not match:
        raise ValueError(f"mode_share.csv: distance group {label!r} is not 'a - b' or 'a+'")
    low = int(match.group(1))
    return low, int(match.group(2)) if match.group(2) else None


def mode_by_distance(archive: Path, views) -> dict:
    """Model only: main-mode shares of the residents' trips (empty subpopulation) per distance class of MATSim's
    trip analysis, in %, rounded once to the whole percent the bars show. Trips with the cordon pseudo-mode
    ``outside`` and modes outside the shown five are counted apart (``other``), never dropped."""
    frame = _csv(archive / "matsim_output" / "analysis" / "population" / "mode_share.csv")
    frame = frame[frame["subpopulation"].isna() | (frame["subpopulation"].astype(str).str.strip() == "")]
    count_column = next((c for c in frame.columns if c.lower().startswith("count")), None)
    if count_column is None or frame.empty:
        raise ValueError("mode_share.csv: no count column or no rows of the residents (empty subpopulation)")
    modes, percent = list(views["modes"]), views["decimals"]["percent"]
    groups = sorted(set(frame["dist_group"]), key=lambda g: _distance_group_bounds(g)[0])
    rows, outside_total = [], 0
    for group in groups:
        cells = frame[frame["dist_group"] == group].groupby("main_mode")[count_column].sum()
        outside = int(cells.get("outside", 0))
        outside_total += outside
        counted = {m: float(cells.get(m, 0.0)) for m in modes}
        other = float(cells.drop([m for m in [*modes, "outside"] if m in cells.index]).sum())
        total = sum(counted.values()) + other
        low, high = _distance_group_bounds(group)
        rows.append({"group": str(group), "low_m": low, "high_m": high, "trips": int(total),
                     "shares": {m: round(100.0 * v / total, percent) if total else 0.0
                                for m, v in {**counted, "other": other}.items()}})
    LOGGER.info("[atlas] mode by distance class: %d classes, %d residents' trips with the pseudo-mode outside counted "
                "apart", len(rows), outside_total)
    return {"rows": rows, "outside_trips": outside_total, "modes": modes}


def population_fit(analysis: Path) -> list:
    """Control fit of PopulationSim and of the population validation (SRMSE, mean absolute deviation)."""
    rows = []
    for source, folder in (("PopulationSim", "popsim_validation"), ("Population", "population_validation")):
        frame = _csv(analysis / folder / "quality_summary.csv")
        for r in frame.itertuples():
            rows.append({"source": source, "control": r.control, "family": r.family, "independence": r.independence,
                         "cells": int(r.n_cells), "srmse": round(float(r.srmse), 4),
                         "mean_abs_delta_pp": round(float(r.mean_abs_delta_pp), 2)})
    return rows


def integerizer(archive: Path) -> list:
    frame = _csv(archive / "integerizer_quality" / "error_by_kreis.csv")
    frame["kreis"] = frame["kreis"].map(_kreis)
    _check_districts(frame["kreis"], "integerizer_quality/error_by_kreis.csv")
    return [{"kreis": r.kreis, "mean_abs_error": round(float(r.mean_total_abs_error), 1), "cells": int(r.n_cells)}
            for r in frame.itertuples()]


def students(analysis: Path) -> dict:
    frame = _csv(analysis / "students_vs_srv" / "student_level_by_kreis.csv")
    frame["code"] = frame["code"].astype(str)
    districts = frame[~frame["code"].isin(REGION_CODES)].copy()
    districts["code"] = districts["code"].map(_kreis)
    _check_districts(districts["code"], "students_vs_srv/student_level_by_kreis.csv")
    rows, without = [], []
    for r in districts.itertuples():
        if pd.isna(r.srv_student_share_adults):
            without.append(r.code)
            continue
        rows.append({"kreis": r.code, "model": round(float(r.model_student_share_adults) * 100, 1),
                     "reference": round(float(r.srv_student_share_adults) * 100, 1),
                     "delta": round((float(r.model_student_share_adults) - float(r.srv_student_share_adults)) * 100, 1),
                     "difference_in_se": _num(r.difference_in_se_adults, 1)})
    return {"rows": rows, "without_reference": without}


def compare_page(archive: Path, views, mid_rerun: dict | None = None, mid_rerun_manifest: str | None = None) -> tuple:
    analysis = archive / "analysis"
    items = {
        # No stage reads the SrV plan-structure table, but the day-absence draw of the synthesis targets SrV absence
        # rates, which shape mobility rate, trips per person and participation: conservatively a calibration target.
        "plan": {"role": "fit", "rows": plan_rows(analysis)},
        # the first departure of a chain is calibrated, the rest is holdout: the mixed comparison counts as fit
        "departures": {"role": "fit", **departures(analysis)},
        # a synthesis stage (incommuters) reads the SrV work participation table: conservatively fit
        "work_participation": {"role": "fit", **work_participation(analysis)},
        # MiD P13 is registered as calibration target and validation reference: the conservative role
        "commute_km": {"role": "fit", "rows": by_kreis(analysis, "commute_mean_vs_p13.csv", "mean_synthetic_km",
                                                       "mean_mid_km", "delta_km")},
        "commute_bands": {"role": "fit", **commute_bands(analysis)},
        # SrV 2023 distance distributions are the calibration target of the commute distances (ADR-0102)
        "srv_commute": {"role": "fit", **srv_commute(analysis)},
        # MiD T43 is the target the education gravity slopes were calibrated to
        "education_t43": {"role": "fit", "rows": education_t43(analysis)},
        "education_srv": {"role": "fit", "rows": education_srv(analysis)},
        "verbindungen": verbindungen(analysis),
        "mode_by_distance": {"role": "model", **mode_by_distance(archive, views)},
        "licence_pct": {"role": "fit", "rows": by_kreis(analysis, "license_vs_p17_1.csv", "synthetic_pct", "mid_pct",
                                                        "delta_pp")},
        # popsim steers employment per district with a blended MiD P9 x SrV target (kreis_attribute_control)
        "employment_pct": {"role": "partial", "rows": by_kreis(analysis, "employment_vs_p9.csv", "synthetic_pct",
                                                               "mid_pct", "delta_pp")},
        "population": {"role": "fit", "rows": population_fit(analysis)},
        "integerizer": {"role": "fit", "rows": integerizer(archive)},
        # the SrV student aggregates are registered as a calibration target (Data Registry srv2023_student_reference)
        "students": {"role": "fit", **students(analysis)},
    }
    commute = (mid_rerun or {}).get("commute_vs_p12_1") or []
    if commute:
        # no stage reads MiD P12_1 (only the analysis); mode choice is not calibrated to an observed split (#23)
        items["commute_mode"] = {"role": "independent", "rows": commute, "manifest": mid_rerun_manifest}
    else:
        items["commute_mode"] = {"role": "independent", "rows": [], "manifest": None}
        LOGGER.info("[atlas] commute mode vs MiD P12_1: no rerun of run_mid_validation given; shown as a gap")
    groups = [
        {"id": "plans", "items": ["plan", "departures", "work_participation"]},
        {"id": "distances", "items": ["commute_km", "commute_bands", "srv_commute", "education_t43", "education_srv"]},
        {"id": "od", "items": ["verbindungen"]},
        {"id": "mode", "items": ["mode_by_distance", "commute_mode"]},
        {"id": "population", "items": ["licence_pct", "employment_pct", "population", "integerizer", "students"]},
    ]
    roles = {}
    for item_id, item in items.items():
        if item_id == "commute_mode" and not item["rows"]:
            continue
        roles[item["role"]] = roles.get(item["role"], 0) + 1
    page = {"id": "compare", "register": "pro", "groups": groups, "items": items, "roles": roles}
    return page, pd.DataFrame(page_table(items), columns=CSV_COLUMNS)


#: Columns of ``data/compare.csv``: one row per shown value (long format), so every comparison keeps all its values.
CSV_COLUMNS = ["comparison", "role", "key", "field", "value"]
#: Item entries that are not values of the comparison (its role and the manifest it came from).
_NOT_VALUES = ("role", "manifest")


def _row_key(row: dict) -> str:
    """Identity of one table row; composite where one column alone is ambiguous (settlement type x level,
    source x control)."""
    if "rs7" in row:
        return "/".join(str(row[c]) for c in ("rs7", "level") if c in row)
    if "control" in row:
        return "/".join(str(row[c]) for c in ("source", "control"))
    for column in ("kreis", "metric", "level", "mode", "group"):
        if row.get(column) is not None:
            return str(row[column])
    raise ValueError(f"comparison row without an identity column: {sorted(row)}")


def _flatten(prefix: str, value, out: list) -> None:
    if isinstance(value, dict):
        for name, inner in value.items():
            _flatten(f"{prefix}.{name}" if prefix else str(name), inner, out)
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            _flatten(f"{prefix}[{index}]", inner, out)
    else:
        out.append((prefix, value))


def page_table(items: dict) -> list:
    """Every value the comparisons page holds, as the page holds it (rounded once): table rows by their identity
    (``key``), the other entries of an item (summaries, region cells, decisions, bands) with an empty key and the
    path of the entry as ``field``. Nothing shown is left out of the CSV (ADR-0273 D2)."""
    table = []
    for item_id, item in items.items():
        for entry, value in item.items():
            if entry in _NOT_VALUES:
                continue
            if isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
                # a table (the item's rows, or e.g. the VerBindungen metrics): one key per row, the entry name
                # in front of the field when it is not the item's main table
                for row in value:
                    key, cells = _row_key(row), []
                    _flatten("" if entry == "rows" else entry, row, cells)
                    table.extend({"comparison": item_id, "role": item["role"], "key": key, "field": field,
                                  "value": cell} for field, cell in cells)
            else:
                cells = []
                _flatten(entry, value, cells)
                table.extend({"comparison": item_id, "role": item["role"], "key": "", "field": field, "value": cell}
                             for field, cell in cells)
    return table
